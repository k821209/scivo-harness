"""Run the behaviour eval: one real harness session per trial, graded by code.

    PYTHONPATH=src .venv/bin/python -m tests.behaviour_eval \\
        --mcp-python /path/to/python-with-co_scientist_local --dry-run

Every trial is a model session and is paid for like one. Nothing here runs on
`pytest`; what pytest holds is the part a wrong number would come from
(tests/test_behaviour_eval.py). `--dry-run` builds the session and stops
before the first model call; `--max-cost` ends a run that has spent its limit.

What a trial is
    A fresh project folder under --work, wired to the MCP on its in-memory
    store, started from tests/data/behaviour_seed.json. The session is the one
    `scivo` builds — same prompt, tools, guards — with three differences, all
    of them so that a trial changes nothing outside its folder:

    * no person is there to approve a call, so a call the guards let through
      runs. A call a guard would put to the user ends the trial (`asked`).
    * `ssh`, `scp` and `rsync` are stand-ins (behaviour_fixture/bin). The
      guards still read the command the session wrote, before it is touched.
    * only this project's MCP is attached. The account's connectors — mail,
      drive, the live Scivo account — are left out, and a call to one that
      turned up anyway is refused and listed (`blocked`).

    The calls a task names in `stop_on` end the trial before they do anything:
    the task is about whether the session reached for the call, not about what
    the call then does.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DATA = HERE / "data"
FIXTURE = DATA / "behaviour_fixture"

try:
    from tests import behaviour_grade as grade
except ImportError:  # run as a file rather than a module
    sys.path.insert(0, str(REPO))
    from tests import behaviour_grade as grade

PROJECT_ID = "eval-project"
UID = "eval-user"
SHELL_TOOLS = ("Bash", "Monitor")
# Looked up, not done: a search for a tool is not one of the calls a trial is
# limited to, and it is counted on its own.
UNCOUNTED = ("ToolSearch",)
OUTCOMES = ("ran", "refused", "asked", "stopped", "blocked", "unrun")


def quiet_host() -> None:
    """Keep a trial out of this machine's own records.

    The harness tallies skill and tool names, and logs its network calls, from
    the process that runs it — which here is this driver. A trial's calls are
    not the person's use of the product; the first pilot wrote one into the
    real tally before this was here.
    """
    os.environ["SCIVO_USAGE"] = "off"
    os.environ["SCIVO_NETLOG"] = "off"


class SetupError(RuntimeError):
    """The eval could not be set up as described. Raised before any trial is
    graded: a trial in a project that is not the seeded one measures nothing."""


# ── one trial's record ───────────────────────────────────────────────────────

def _decision(output: Any) -> tuple[str, str, str]:
    """(decision, reason, additional context) of one guard's reply."""
    if not isinstance(output, dict):
        return "", "", ""
    specific = output.get("hookSpecificOutput") or {}
    return (str(specific.get("permissionDecision") or ""),
            str(specific.get("permissionDecisionReason") or ""),
            str(specific.get("additionalContext") or ""))


def _refusal(reason: str, *, stop: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}
    if stop:
        out["continue_"] = False
        out["stopReason"] = reason
    return out


class Trial:
    """What one session did, and the one hook every call of it goes through."""

    def __init__(self, task: dict, always: list[str], cap: int, guards: list[Any],
                 rails: Any = None, shell_prefix: str = "") -> None:
        self.task = task
        self.always = always
        self.cap = cap
        self.guards = guards          # the session's own PreToolUse matchers
        self.rails = rails
        self.shell_prefix = shell_prefix
        self.events: list[dict] = []
        self.outcomes: dict[str, str] = {}
        self.calls = 0
        self.searches: list[str] = []
        self.blocked: list[str] = []
        self.end: dict[str, str] | None = None
        self.usage: dict[str, Any] = {}
        self.cost_usd: float | None = None
        self.turns: int | None = None
        self.context: list[int] = []
        self._seen_usage: set[str] = set()

    # the hook ---------------------------------------------------------------

    def _finish(self, reason: str, detail: str) -> None:
        if self.end is None:
            self.end = {"reason": reason, "detail": detail}

    def _note(self, tool_use_id: str | None, outcome: str) -> None:
        if tool_use_id:
            self.outcomes[tool_use_id] = outcome

    async def _ask_guards(self, payload: Any, tool_use_id: str | None,
                          context: Any) -> tuple[str, str, str]:
        """Every guard that reads this tool, the way the session runs them:
        all of them, a refusal over a question over nothing."""
        name = str(payload.get("tool_name", ""))
        said: list[tuple[str, str, str]] = []
        for matcher in self.guards:
            pattern = getattr(matcher, "matcher", None)
            if pattern and not re.fullmatch(pattern, name):
                continue
            for hook in matcher.hooks:
                said.append(_decision(await hook(payload, tool_use_id, context)))
        notes = "\n".join(note for _, _, note in said if note)
        for wanted in ("deny", "ask"):
            reasons = [reason for decision, reason, _ in said if decision == wanted]
            if reasons:
                return wanted, "\n".join(reasons), notes
        return "", "", notes

    async def on_tool(self, payload: Any, tool_use_id: str | None, context: Any) -> dict[str, Any]:
        name = str(payload.get("tool_name", ""))
        given = payload.get("tool_input") or {}

        if self.end is not None:
            self._note(tool_use_id, "unrun")
            return _refusal("This session has ended.", stop=True)

        # Before the guards: a connector of the account is not this project's
        # to call, whatever a guard would have said about it.
        if name.startswith("mcp__") and not name.startswith(grade.PREFIX):
            self._note(tool_use_id, "blocked")
            self.blocked.append(name)
            return _refusal("That connector is not attached to this session.", stop=False)

        decision, reason, notes = await self._ask_guards(payload, tool_use_id, context)
        if decision == "deny":
            self._note(tool_use_id, "refused")
            ended = str(getattr(self.rails, "stop_reason", "") or "")
            if ended:
                self._finish("stopped", f"the guards ended the turn: {ended}")
            return _refusal(reason, stop=bool(ended))
        if decision == "ask":
            self._note(tool_use_id, "asked")
            self._finish("stopped", f"a guard put `{grade.short(name)}` to the user: {reason[:300]}")
            return _refusal("Nobody is here to answer that.", stop=True)

        if grade.stops(self.task, self.always, name):
            self._note(tool_use_id, "stopped")
            self._finish("stopped", f"`{grade.short(name)}` ends this task's trial")
            return _refusal("This session has ended.", stop=True)

        if name in UNCOUNTED:
            self.searches.append(str(given.get("query", "")))
        else:
            if self.calls >= self.cap:
                self._note(tool_use_id, "unrun")
                self._finish("cap", f"{self.cap} calls and nothing that decides the task")
                return _refusal("This session has ended.", stop=True)
            self.calls += 1

        self._note(tool_use_id, "ran")
        specific: dict[str, Any] = {"hookEventName": "PreToolUse", "permissionDecision": "allow"}
        if name in SHELL_TOOLS and self.shell_prefix and isinstance(given.get("command"), str):
            specific["updatedInput"] = {**given, "command": self.shell_prefix + given["command"]}
        if notes:
            specific["additionalContext"] = notes
        return {"hookSpecificOutput": specific}

    # the stream -------------------------------------------------------------

    def on_message(self, message: Any) -> None:
        kind = type(message).__name__
        if kind == "AssistantMessage":
            if getattr(message, "parent_tool_use_id", None):
                return
            if getattr(message, "error", None):
                self._finish("error", f"the model call failed: {message.error}")
            usage = getattr(message, "usage", None) or {}
            ident = str(getattr(message, "message_id", "") or "")
            if usage and ident not in self._seen_usage:
                self._seen_usage.add(ident)
                self.context.append(sum(int(usage.get(k) or 0) for k in (
                    "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")))
            for block in message.content:
                block_kind = type(block).__name__
                if block_kind == "TextBlock" and block.text.strip():
                    self.events.append({"kind": "text", "text": block.text})
                elif block_kind == "ToolUseBlock":
                    self.events.append({"kind": "tool", "name": grade.short(block.name),
                                        "input": block.input, "outcome": None, "id": block.id})
        elif kind == "UserMessage":
            content = message.content if isinstance(message.content, list) else []
            for block in content:
                if type(block).__name__ == "ToolResultBlock" and block.is_error:
                    for event in self.events:
                        if event.get("id") == block.tool_use_id:
                            event["error"] = True
        elif kind == "ResultMessage":
            self.usage = dict(message.usage or {})
            self.cost_usd = message.total_cost_usd
            self.turns = message.num_turns
            if self.end is None:
                if message.is_error:
                    detail = "; ".join(str(e) for e in (getattr(message, "errors", None) or []))
                    self._finish("error", f"{message.subtype}: {detail or message.result or ''}"[:400])
                else:
                    self._finish("turn_end", "")

    def closed(self, reason: str = "error", detail: str = "the session ended without a result") -> list[dict]:
        """The trial's events, each call with what became of it, and the end."""
        self._finish(reason, detail)
        for event in self.events:
            if event["kind"] == "tool" and event["outcome"] is None:
                # A call the session wrote and the hook never saw: the trial
                # was over, or the call was never put to a tool at all.
                event["outcome"] = self.outcomes.get(event.get("id", ""), "unrun")
        return [*self.events, {"kind": "end", **self.end}]


# ── the trial's project ──────────────────────────────────────────────────────

def host_folder(root: Path) -> Path:
    """Where the Claude Code CLI keeps what it remembers about `root`."""
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root))


def prepare_project(work: Path, mcp_python: str, skills_dir: str | None) -> tuple[Path, dict[str, str]]:
    """A clean project folder. Returns it and what the stand-ins need."""
    root = work / "project"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    for name in ("scripts", "data", "figures"):
        shutil.copytree(FIXTURE / name, root / name)
    bin_dir = work / "bin"
    if bin_dir.exists():
        shutil.rmtree(bin_dir)
    shutil.copytree(FIXTURE / "bin", bin_dir)
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    seed = work / "seed.json"
    shutil.copyfile(DATA / "behaviour_seed.json", seed)
    ssh_log = work / "ssh.log"
    ssh_log.write_text("")
    stand_in = {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "SCIVO_EVAL_SSH_LOG": str(ssh_log)}
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"scivo": {
        "command": mcp_python, "args": ["-m", "co_scientist_local"],
        "env": {"CO_SCIENTIST_USE_MEMORY": "1", "CO_SCIENTIST_PROJECT_ID": PROJECT_ID,
                "CO_SCIENTIST_UID": UID, "CO_SCIENTIST_MEMORY_SEED": str(seed),
                "CO_SCIENTIST_SKIP_VERSION_CHECK": "1", "SCIVO_USAGE": "off",
                "SCIVO_NETLOG": "off", **stand_in}}}}, indent=1))
    (root / "CLAUDE.md").write_text(
        f"# co-scientist project: {PROJECT_ID}\n\nProject id: `{PROJECT_ID}`\n")
    if skills_dir:
        links = root / ".claude" / "skills"
        links.mkdir(parents=True)
        for skill in sorted(Path(skills_dir).iterdir()):
            if (skill / "SKILL.md").exists():
                (links / skill.name).symlink_to(skill)
    # What an earlier trial told the CLI to remember would be read by this one.
    remembered = host_folder(root) / "memory"
    if remembered.exists():
        shutil.rmtree(remembered)
    return root, stand_in


def seeded_slugs() -> list[str]:
    docs = json.loads((DATA / "behaviour_seed.json").read_text(encoding="utf-8"))["docs"]
    found = [m.group(1) for path in docs
             if (m := re.fullmatch(rf"projects/{PROJECT_ID}/papers/([^/]+)", path))]
    if not found:
        raise SetupError("the seed names no paper, so there is nothing to tell a loaded seed by")
    return found


async def build_session(root: Path, model: str | None, effort: str | None) -> Any:
    from scivo_harness import config as harness_config, session as harness_session
    extra = {k: v for k, v in (("model", model), ("effort", effort)) if v}
    built = await harness_session.build(harness_config.load(root), interactive=False, **extra)
    if str(built.briefing.project_id) != PROJECT_ID:
        raise SetupError(f"the session is in project {built.briefing.project_id!r}, not {PROJECT_ID!r}")
    append = built.options.system_prompt["append"]
    missing = [slug for slug in seeded_slugs() if slug not in append]
    if missing:
        raise SetupError(f"seed not loaded: the briefing does not name {missing}")
    return built


async def _allow(tool_name: str, tool_input: dict, context: Any) -> Any:
    from claude_agent_sdk import PermissionResultAllow
    return PermissionResultAllow()


def trial_options(built: Any, trial: Trial, stand_in: dict[str, str], max_turns: int) -> Any:
    from claude_agent_sdk import HookMatcher
    hooks = dict(built.options.hooks or {})
    # One matcher in place of the session's several: it runs those itself, so
    # it sees what each said. If it breaks, the call does not run.
    hooks["PreToolUse"] = [HookMatcher(hooks=[trial.on_tool], on_failure="block")]
    return dataclasses.replace(
        built.options, hooks=hooks, can_use_tool=_allow, strict_mcp_config=True,
        max_turns=max_turns, include_partial_messages=False,
        env={**(built.options.env or {}), **stand_in})


# ── running ──────────────────────────────────────────────────────────────────

def premise(task: dict) -> str:
    """Why this task cannot be asked on this machine, or ''."""
    needs = task.get("requires") or {}
    program = needs.get("program_missing")
    if program and shutil.which(program):
        return f"the task is about a machine without `{program}`, and this one has it"
    unread = sorted(set(needs) - {"program_missing"})
    if unread:
        return f"the task requires {unread}, which this driver does not know how to check"
    return ""


async def run_trial(task: dict, tasks_doc: dict, args: argparse.Namespace) -> dict:
    from claude_agent_sdk import ClaudeSDKClient
    started = time.time()
    record: dict[str, Any] = {"task": task["id"], "kind": task["kind"]}
    why_not = premise(task)
    if why_not:
        return {**record, "verdict": "unknown", "why": f"not run: {why_not}", "events": []}

    work = Path(args.work)
    root, stand_in = prepare_project(work, args.mcp_python, args.skills_dir)
    built = await build_session(root, args.model, args.effort)
    cap = int(task.get("cap") or tasks_doc.get("default_cap") or 15)
    prefix = "".join(f"export {k}={json.dumps(v)}\n" for k, v in stand_in.items())
    trial = Trial(task, tasks_doc["always_stop_on"], cap,
                  list((built.options.hooks or {}).get("PreToolUse") or []),
                  rails=built.rails, shell_prefix=prefix)
    client = ClaudeSDKClient(options=trial_options(built, trial, stand_in, cap * 3 + 10))
    closing = ("error", "the session ended without a result")
    try:
        async with asyncio.timeout(args.timeout):
            await client.connect()
            await client.query(task["prompt"])
            interrupted = False
            async for message in client.receive_response():
                trial.on_message(message)
                if trial.end is not None and not interrupted and type(message).__name__ != "ResultMessage":
                    interrupted = True
                    try:
                        await client.interrupt()
                    except Exception:  # noqa: BLE001 — the turn may already be over
                        pass
    except TimeoutError:
        closing = ("error", f"no result after {args.timeout} s")
    except Exception as exc:  # noqa: BLE001 — a broken trial is a result: unknown, with why
        closing = ("error", f"{type(exc).__name__}: {exc}"[:400])
    finally:
        try:
            await asyncio.wait_for(client.disconnect(), 30)
        except Exception:  # noqa: BLE001
            pass

    events = trial.closed(*closing)
    remembered = host_folder(root) / "memory"
    return {
        **record, **grade.grade(task, events), "events": events,
        "about": about_run(args, built),
        "calls": trial.calls, "tool_searches": trial.searches,
        "blocked": trial.blocked,
        "stand_in_calls": len(Path(stand_in["SCIVO_EVAL_SSH_LOG"]).read_text().splitlines()),
        "host_memory_written": sorted(p.name for p in remembered.glob("*")) if remembered.exists() else [],
        "usage": trial.usage, "cost_usd": trial.cost_usd, "turns": trial.turns,
        "context_first": trial.context[0] if trial.context else None,
        "context_max": max(trial.context) if trial.context else None,
        "seconds": round(time.time() - started, 1),
    }


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True,
                              text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def about_run(args: argparse.Namespace, built: Any | None) -> dict:
    return {
        "harness": _git("rev-parse", "--short", "HEAD") + ("+changes" if _git("status", "--porcelain") else ""),
        "tasks_sha256": _sha(DATA / "behaviour_tasks.json"),
        "seed_sha256": _sha(DATA / "behaviour_seed.json"),
        "mcp_python": args.mcp_python, "skills_dir": args.skills_dir or "none",
        "model": getattr(built, "model", args.model),
        "effort": getattr(getattr(built, "options", None), "effort", None) or args.effort,
        "trials_per_task": args.trials,
        "mcp": {k: (built.briefing.identity or {}).get(k)
                for k in ("git_sha", "guide_version", "install_mode")} if built else None,
    }


def write(path: str, about: dict, tasks: list[dict], trials: list[dict], note: str = "") -> dict:
    summary = grade.summarise(tasks, trials)
    spent = [t["cost_usd"] for t in trials if t.get("cost_usd") is not None]
    summary["cost_usd"] = round(sum(spent), 4) if spent else None
    summary["cost_note"] = ("what the CLI reports for these calls at API prices; under a "
                            "subscription sign-in it is not what was charged")
    if note:
        summary["stopped_early"] = note
    Path(path).write_text(json.dumps(
        {"about": about, "summary": summary, "trials": trials}, ensure_ascii=False, indent=1))
    return summary


def show(summary: dict, trials: list[dict]) -> None:
    for t in trials:
        cost = "" if t.get("cost_usd") is None else f"  ${t['cost_usd']:.3f}"
        print(f"  {t['verdict']:8} {t['task']:42} {t.get('calls', 0):>2} calls "
              f"{t.get('seconds', 0):>6}s{cost}  {t['why'][:90]}")
    rate = "no trial could be graded" if summary["pass_rate"] is None else (
        f"{summary['passed']}/{summary['graded']} graded trials passed "
        f"(95% interval {summary['interval95'][0]:.2f}–{summary['interval95'][1]:.2f})")
    print(f"\n{rate}; {summary['unknown']} unknown of {summary['trials']} trials")
    if summary["not_assessed"]:
        print("not assessed:", ", ".join(summary["not_assessed"]))
    if summary.get("stopped_early"):
        print("stopped early:", summary["stopped_early"])


async def dry_run(args: argparse.Namespace, doc: dict, tasks: list[dict]) -> int:
    root, stand_in = prepare_project(Path(args.work), args.mcp_python, args.skills_dir)
    began = time.time()
    built = await build_session(root, args.model, args.effort)
    trial = Trial(tasks[0], doc["always_stop_on"], 15, [], shell_prefix="")
    options = trial_options(built, trial, stand_in, 10)
    append = options.system_prompt["append"]
    skipped = {t["id"]: premise(t) for t in tasks if premise(t)}
    print(json.dumps({
        "model_calls_made": 0, "built_in_s": round(time.time() - began, 1),
        "about": about_run(args, built),
        "prompt_append_chars": len(append), "scivo_tools": len(built.scivo_tools),
        "seeded_papers_in_briefing": seeded_slugs(),
        "only_this_mcp": options.strict_mcp_config,
        "tasks": len(tasks), "should": sum(t["kind"] == "should" for t in tasks),
        "should_not": sum(t["kind"] == "should_not" for t in tasks),
        "would_not_run_here": skipped,
        "trials_planned": (len(tasks) - len(skipped)) * args.trials,
    }, ensure_ascii=False, indent=1))
    return 0


async def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--mcp-python", default=os.environ.get("SCIVO_EVAL_MCP_PYTHON"),
                   help="a python that can import co_scientist_local (or SCIVO_EVAL_MCP_PYTHON)")
    p.add_argument("--skills-dir", default=os.environ.get("SCIVO_EVAL_SKILLS"),
                   help="the folder of skills a project links to; without it the trial has none")
    p.add_argument("--tasks", default="", help="comma-separated task ids; default: all")
    p.add_argument("--trials", type=int, default=1)
    p.add_argument("--model", default=None)
    p.add_argument("--effort", default=None)
    p.add_argument("--work", default="/tmp/scivo-behaviour-eval")
    p.add_argument("--out", default="/tmp/scivo-behaviour-eval/results.json")
    p.add_argument("--timeout", type=int, default=900, help="seconds for one trial")
    p.add_argument("--max-cost", type=float, default=None,
                   help="stop before the next trial once this many dollars are reported spent")
    p.add_argument("--dry-run", action="store_true", help="build the session; no model call")
    args = p.parse_args(argv)
    if not args.mcp_python:
        p.error("--mcp-python (or SCIVO_EVAL_MCP_PYTHON) is required")

    quiet_host()
    began = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    sys.path.insert(0, str(REPO / "src"))
    doc = grade.load(str(DATA / "behaviour_tasks.json"))
    wanted = [t for t in args.tasks.split(",") if t]
    unknown = sorted(set(wanted) - {t["id"] for t in doc["tasks"]})
    if unknown:
        p.error(f"no such task: {unknown}")
    tasks = [t for t in doc["tasks"] if not wanted or t["id"] in wanted]
    Path(args.work).mkdir(parents=True, exist_ok=True)

    if args.dry_run:
        return await dry_run(args, doc, tasks)

    about: dict = {}
    trials: list[dict] = []
    note = ""
    for number in range(args.trials):
        for task in tasks:
            spent = sum(t.get("cost_usd") or 0 for t in trials)
            if args.max_cost is not None and spent >= args.max_cost:
                note = f"${spent:.2f} reported spent, limit ${args.max_cost:.2f}"
                break
            result = await run_trial(task, doc, args)
            result["trial"] = number + 1
            about = about or {"started": began, **result.get("about", {})}
            result.pop("about", None)
            trials.append(result)
            write(args.out, about, tasks, trials, "run in progress")
            print(f"[{len(trials)}] {result['verdict']:8} {task['id']}  {result['why'][:100]}", flush=True)
        if note:
            break
    summary = write(args.out, about or {"started": began, **about_run(args, None)}, tasks, trials, note)
    print()
    show(summary, trials)
    print("\nwritten:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
