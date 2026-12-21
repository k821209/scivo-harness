"""The session-start protocol, executed before the first token.

`project_guide` states the protocol as a numbered list and then says, more than
once, that it is the step most often skipped. It is skipped because it is a
request to a model rather than a property of the session. Here it is neither
optional nor a judgement: the harness calls the tools itself, and the model
starts the conversation already holding the answers.

Nothing here costs a model token — `scivo status` runs the same code.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from .config import ScivoConfig
from .scivo_mcp import ScivoClient, ToolOutcome

MEMORY_BUDGET = 6000  # chars; memory is a curated digest, not a log
ARCHIVE_SHOWN = 30    # entries of the memory archive's index, newest first
ARCHIVE_LINE = 220    # chars of one entry's summary
NOTE_BUDGET = 400
# A server this project has no working directory or dataset on gets the first
# line of its notes; one it does gets them to NOTE_BUDGET. The registry is the
# whole ACCOUNT's, and thirteen machines' notes came to 6 KB on a project that
# computes on none of them (review 2026-11-11).
NOTE_ELSEWHERE = 160
VIOLATION_BUDGET = 280
# A to-do is a line of work, and some are written as a page of findings. The
# start of it says what it is; `list_todos()` has the rest, and the cut says so.
TODO_BUDGET = 600
# How many of each list the briefing carries. A cut is always SAID, with the
# call that returns the rest: the briefing also tells the model not to repeat
# the session-start calls, so a list cut in silence is a list the model
# believes it has read whole. Thirty decisions came through as twelve with
# "re-opening one of these is the most expensive thing you can do" under
# them, and nothing to say eighteen more were settled (review 2026-11-10).
DECISIONS_SHOWN = 12
TODOS_SHOWN = 15


class ProjectMismatch(RuntimeError):
    """`.mcp.json` and `CLAUDE.md` came from two different dashboard projects."""


class ServerUnavailable(RuntimeError):
    """The MCP server did not answer at all — a bad key, an import error, a
    wrong interpreter. Not a mismatch: the re-download guidance for that
    case pointed the wrong way here."""


class SignInFailed(ServerUnavailable):
    """The MCP program is up and answered that it could not sign in.

    Since MCP v0.1.20261222.post3 the program answers its host before it has
    signed in, so a refused key is no longer a program that never came up: it
    is the text of each tool call's error. Its own sentence is the message —
    "did not start" and "did not answer" are both untrue of it."""


SIGN_IN_MARK = "Scivo is not signed in"


def sign_in_failure(error: str | None) -> str | None:
    """The MCP program's own account of a failed sign-in, out of a tool error.

    None when the error is anything else. The text before the mark is the
    library's wrapper ("Error executing tool whoami: "), not the program's."""
    text = error or ""
    at = text.find(SIGN_IN_MARK)
    return text[at:].strip() if at >= 0 else None


@dataclass
class PaperBrief:
    slug: str
    title: str = ""
    status: str = ""
    journal: str = ""
    open_comments: int = 0
    triage: dict[str, Any] = field(default_factory=dict)
    requirement_violations: list[Any] = field(default_factory=list)
    requirements_configured: bool = False
    findings: list[Any] = field(default_factory=list)

    @property
    def needs_attention(self) -> bool:
        return bool(
            self.open_comments
            or self.requirement_violations
            or self.findings
            or self.triage.get("ai_open")
            or self.triage.get("rejected_without_rationale")
        )


@dataclass
class Briefing:
    identity: dict[str, Any] = field(default_factory=dict)
    memory: str = ""
    # Where the memory is cut. The MCP says how much a briefing carries
    # (`briefing_chars`), so the number is in one place; an install that does
    # not say leaves this one.
    memory_budget: int = MEMORY_BUDGET
    # The index of what was moved out of the memory. None: the MCP did not
    # say — an install from before the archive existed — which is not "empty".
    memory_archive: list[Any] | None = None
    skills: str = ""
    decisions: list[Any] = field(default_factory=list)
    papers: list[PaperBrief] = field(default_factory=list)
    servers: list[Any] = field(default_factory=list)
    # Aliases that are registered and switched off: not machines to use, and
    # not "unregistered" either.
    servers_off: list[str] = field(default_factory=list)
    datasets: list[Any] = field(default_factory=list)
    todos: list[Any] = field(default_factory=list)
    # Open questions on study documents, split by who asked: a reader's
    # question is work waiting for this session, the agent's own is work
    # waiting for the reader. One number would have the session nag itself.
    study_questions: dict[str, Any] = field(default_factory=dict)
    # Aliases this project has a working directory on. None: the bindings
    # could not be read — which is not "none", and is rendered as not knowing.
    bound_servers: set[str] | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def project_id(self) -> str:
        return str(self.identity.get("project_id", "?"))

    @property
    def project_name(self) -> str:
        return str(self.identity.get("project_name") or self.project_id)

    @property
    def attention(self) -> list[PaperBrief]:
        return [p for p in self.papers if p.needs_attention]


def _clip(text: Any, limit: int) -> str:
    text = "" if text is None else str(text)
    return text if len(text) <= limit else text[:limit].rstrip() + f" …[{len(text)} chars total]"


def _violation(violation: Any, slug: str, said: dict[str, str]) -> str:
    """One requirement that is not met, as a sentence — once.

    `check_requirements` runs per paper, and some of its checks are about the
    PROJECT (a to-do left open for days). Those came back identical under
    every paper, and were printed as the raw record each time: one 1.2 KB
    to-do text, three times in one briefing, counting the to-do list itself.
    The second paper now points at the first. Nothing is dropped — a shape
    this does not recognise is printed as it came, clipped.
    """
    if isinstance(violation, dict) and (violation.get("message") or violation.get("label")):
        label = str(violation.get("label") or violation.get("name") or "requirement")
        message = str(violation.get("message") or "")
        key = f"{violation.get('name')}\x00{message}"
        if key in said and said[key] != slug:
            return f"{label}: the same as under `{said[key]}` (a project-wide check)."
        said.setdefault(key, slug)
        return f"{label}: {_clip(message, VIOLATION_BUDGET)}" if message else label
    return _clip(violation, VIOLATION_BUDGET)


def _doc_content(outcome: ToolOutcome) -> str:
    """get_project_memory / get_project_skills return {content, updated_at, ...}."""
    value = outcome.first
    if isinstance(value, dict):
        return str(value.get("content") or "")
    return str(value or "")


async def gather(client: ScivoClient, config: ScivoConfig) -> Briefing:
    brief = Briefing()

    who = await client.call("whoami")
    if not who:
        said = sign_in_failure(who.error)
        if said:
            raise SignInFailed(said)
        from . import scivo_mcp as _mcp
        tail = _mcp.last_stderr()
        raise ServerUnavailable(
            f"whoami failed — the MCP server did not answer: {who.error}"
            + ("\n  server stderr:\n    " + "\n    ".join(tail.splitlines()[-8:]) if tail else "")
        )
    brief.identity = who.first or {}

    expected = config.expected_project_id
    actual = brief.project_id
    if expected and expected != actual:
        raise ProjectMismatch(
            f"CLAUDE.md names project {expected} but {config.source} is bound to {actual}.\n"
            "The two files were made for different dashboard projects. "
            "Run the install line from the right project's Setup tab again, here."
        )

    # Project-wide context: one round trip each, all independent.
    (memory, skills, decisions, servers, datasets, todos, papers,
     questions, workdirs) = await asyncio.gather(
        client.call("get_project_memory"),
        client.call("get_project_skills"),
        client.call("list_decisions"),
        # Every entry, so that the ones switched off can be NAMED: the default
        # list leaves them out, and a machine missing from the briefing was
        # reported to a user as not registered (feedback 877d7bf59165).
        client.call("list_servers", active_only=False),
        client.call("list_datasets"),
        client.call("list_todos"),
        client.call("list_papers", summary=True),
        # One call for the whole project. A question a reader left on a study
        # is the one kind of waiting work that lives nowhere near a paper, so
        # nothing else in this briefing would have shown it.
        client.call("count_open_study_questions"),
        # Which of the account's servers THIS project computes on.
        client.call("list_project_workdirs"),
    )
    brief.memory = _doc_content(memory)
    said = memory.first if isinstance(memory.first, dict) else {}
    budget = said.get("briefing_chars")
    if type(budget) is int and budget > 0:
        brief.memory_budget = budget
    if isinstance(said.get("archive"), list):
        brief.memory_archive = said["archive"]
    brief.skills = _doc_content(skills)
    brief.decisions = decisions.items
    brief.servers = [s for s in servers.items if _get(s, "active", True) is not False]
    brief.servers_off = sorted(str(_get(s, "alias")) for s in servers.items
                               if _get(s, "active", True) is False and _get(s, "alias"))
    brief.datasets = datasets.items
    brief.todos = [t for t in todos.items if str(_get(t, "status", "")) != "done"]
    if workdirs:
        brief.bound_servers = {str(_get(w, "server_alias")) for w in workdirs.items
                               if _get(w, "server_alias")}
    else:
        # Not fatal, and not "no bindings": every note is then shown in full.
        brief.errors.append(f"list_project_workdirs: {workdirs.error}")
    counts = questions.first if questions else None
    brief.study_questions = counts if isinstance(counts, dict) else {}

    for name, outcome in [
        ("get_project_memory", memory), ("get_project_skills", skills),
        ("list_decisions", decisions), ("list_servers", servers),
        ("list_datasets", datasets), ("list_todos", todos), ("list_papers", papers),
    ]:
        if not outcome:
            brief.errors.append(f"{name}: {outcome.error}")

    brief.papers = await asyncio.gather(*(_paper(client, p) for p in papers.items))
    for paper in brief.papers:
        brief.errors.extend(getattr(paper, "_errors", []))
    return brief


def _get(record: Any, key: str, default: Any = None) -> Any:
    return record.get(key, default) if isinstance(record, dict) else default


async def _paper(client: ScivoClient, record: Any) -> PaperBrief:
    slug = str(_get(record, "slug", record))
    paper = PaperBrief(
        slug=slug,
        title=str(_get(record, "title", "") or ""),
        status=str(_get(record, "status", "") or ""),
        journal=str(_get(record, "journal", "") or ""),
    )
    comments, triage, reqs, findings = await asyncio.gather(
        client.call("count_open_user_comments", slug=slug),
        client.call("review_triage_summary", slug=slug),
        client.call("check_requirements", slug=slug),
        client.call("list_verification_findings", slug=slug),
    )
    errors = []
    if comments:
        value = comments.first
        paper.open_comments = value if isinstance(value, int) else _get(value, "open", 0) or 0
    else:
        errors.append(f"count_open_user_comments({slug}): {comments.error}")
    # Each failure is named: an empty triage, "no requirements captured" or
    # no findings used to be indistinguishable from a clean paper.
    if triage:
        paper.triage = triage.first if isinstance(triage.first, dict) else {}
    else:
        errors.append(f"review_triage_summary({slug}): {triage.error}")
    if reqs:
        value = reqs.first if isinstance(reqs.first, dict) else {}
        paper.requirements_configured = bool(value.get("configured"))
        paper.requirement_violations = value.get("violations") or []
    else:
        errors.append(f"check_requirements({slug}): {reqs.error}")
    if findings:
        paper.findings = findings.items
    else:
        paper.findings = []
        errors.append(f"list_verification_findings({slug}): {findings.error}")
    paper._errors = errors  # type: ignore[attr-defined]
    return paper


# ---------------------------------------------------------------- rendering


def machine_missing(identity: dict[str, Any]) -> tuple[list[dict], list[dict], str]:
    """(missing, unknown, error) out of whoami's `machine` — three empties when
    the MCP is too old to say, which is "not told", not "nothing missing"."""
    machine = identity.get("machine")
    if not isinstance(machine, dict):
        return [], [], ""
    if machine.get("missing") is None:
        return [], [], str(machine.get("error") or "the check did not run")
    rows = lambda key: [r for r in (machine.get(key) or []) if isinstance(r, dict)]  # noqa: E731
    return rows("missing"), rows("unknown"), ""


def machine_section(identity: dict[str, Any]) -> list[str]:
    """What this machine cannot do, said before the work starts.

    The MCP found these out only at the moment of use: a deck was written to
    the last slide before anyone learned no preview could render, and the
    development machine itself had no pandoc with no session ever told
    (2026-11-14). Nothing is written when nothing is missing.
    """
    missing, unknown, error = machine_missing(identity)
    if error:
        return ["", "## This machine", "",
                f"_The MCP could not check which programs this machine has ({error}). Whether "
                "exports and previews work here is not known — find out before promising one._"]
    if not missing and not unknown:
        return []
    out = ["", "## This machine", "",
           "Programs a feature needs that are NOT here. You cannot install system packages. "
           "Before work that needs one, tell the user what is missing, what it stops and the "
           "install line; do not start and fail, and do not switch to another method on your own.",
           ""]
    for row in missing:
        out.append(f"- **{row.get('what')}** — {row.get('needed', 'needed')} for "
                   f"{row.get('group')}: {row.get('why')}. Install: `{row.get('install')}`")
    for row in unknown:
        out.append(f"- _could not be checked:_ {row.get('what')} — {row.get('why')}")
    return out


def memory_section(brief: Briefing) -> list[str]:
    """The memory, with the place it was cut said in words, and the archive's
    index under it. Notes are appended at the end of the memory, so a cut
    leaves out the newest — which a count of characters after the last word
    did not tell anyone."""
    out = ["", "## Project memory", ""]
    text, budget = brief.memory, brief.memory_budget
    if not text.strip():
        out.append("_empty — nothing durable recorded yet._")
    elif len(text) <= budget:
        out.append(text)
    else:
        move = ("" if brief.memory_archive is None else
                ", and offer to move what is no longer current to the archive "
                "(`archive_project_memory`) — show the user what you would move "
                "before moving it")
        out += [text[:budget].rstrip() + " …", "",
                f"_**Cut here: the first {budget:,} of {len(text):,} characters.** "
                "Notes are appended at the end, so what is missing is the NEWEST. "
                f"Call `get_project_memory()` before relying on the memory{move}._"]
    entries = brief.memory_archive or []
    if entries:
        out += ["", f"### Memory archive — moved out of the memory, not deleted ({len(entries)})", "",
                "One line an entry; `read_memory_archive(entry_id)` for its text. Read "
                "these before concluding the project never looked at something.", ""]
        for entry in entries[:ARCHIVE_SHOWN]:
            out.append(f"- `{_get(entry, 'id') or '?'}` **{_get(entry, 'title') or ''}** — "
                       f"{_clip(_get(entry, 'summary') or '', ARCHIVE_LINE)}")
        if len(entries) > ARCHIVE_SHOWN:
            out.append(f"- …and {len(entries) - ARCHIVE_SHOWN} older entr"
                       f"{'y' if len(entries) - ARCHIVE_SHOWN == 1 else 'ies'} not shown — "
                       "`list_memory_archive()`.")
    return out


def pipelines_section(identity: dict[str, Any]) -> list[str]:
    """The account's registered pipelines, one line each, from whoami's
    `pipelines` — in the briefing so that they are in front of the model for
    the whole conversation, the way a skill's description is.

    Measured before this existed (2026-11-26): 31 pipelines on the account,
    and across 40 session logs a pipeline tool was called in 3 of 628 turns —
    each time because the user had said the word. Of 95 turns that launched a
    job, none looked first. A registry nobody is shown is opened by nobody.

    Three states that must not read alike: nothing registered, a registry that
    could not be read, and an MCP too old to report one.
    """
    out = ["", "## Pipelines (registered on the account — read like the skill list)", ""]
    index = identity.get("pipelines")
    if index is None:
        return out + ["_not reported: this MCP build predates the index. `list_pipelines()` "
                      "has them; an absent list here is not \"none registered\"._"]
    if index.get("error") or index.get("count") is None:
        return out + [f"_could not be read ({index.get('error') or 'no count'}) — "
                      "`list_pipelines()` before concluding there is none._"]
    rows = index.get("pipelines") or []
    if not rows:
        return out + ["_none registered._"]
    out.append(
        "When a request is something one of these produces, `get_pipeline(name)` "
        "BEFORE running or writing anything — it is the procedure: steps, formats, "
        "parameters and what went wrong before. Its reply starts with `paths`: read "
        "`paths.note` first — it names the files the steps point at that are MISSING "
        "on this machine, and the ones nobody looked for. Then pass `pipeline=name` "
        "to the run tool so the run says which version made it.")
    out.append("")
    for row in rows:
        version = (f" · v{_get(row, 'latest_version')}" if _get(row, "latest_version")
                   else " · no version registered")
        here = " · run in this project" if _get(row, "used_here") else ""
        out.append(f"- `{_get(row, 'name', '?')}` — "
                   f"{_clip(_get(row, 'for') or '(no description)', 140)}{version}{here}")
    more = index.get("also_registered") or []
    if more:
        out.append("- also registered: " + ", ".join(f"`{name}`" for name in more))
    return out


def to_markdown(brief: Briefing) -> str:
    """The briefing as it is appended to the system prompt."""
    out: list[str] = [
        "# Session briefing (gathered by the harness before this conversation started)",
        "",
        "These are the session-start calls from the project guide, already made. "
        "Do not repeat them; call a tool again only when you need a value this "
        "briefing does not carry, or after something you did changed it.",
        "",
        f"**Project** `{brief.project_name}` · id `{brief.project_id}` · "
        f"guide {brief.identity.get('guide_version', '?')}",
    ]
    if brief.identity.get("install_warning"):
        out.append(f"**Install warning from the MCP — tell the user before anything else:** "
                   f"{brief.identity['install_warning']}")
    if brief.identity.get("context_warning"):
        out.append(f"**Context file out of date — tell the user:** "
                   f"{brief.identity['context_warning']}")
    if brief.identity.get("previous_session"):
        # The transcript cannot show this: a harness whose loop has stopped
        # writes nothing, so "every turn finished" is all a resumed session
        # finds when it is asked what happened.
        out.append("**The session before this one did not end normally — this is the answer if "
                   "the user asks what happened or why it stopped; the transcript does not show "
                   f"it:** {brief.identity['previous_session']}")
    if brief.identity.get("stale_process"):
        out.append(
            "**Stale process — tell the user before anything else:** the MCP this session calls "
            "is not the code on disk"
            + (f" ({brief.identity['stale_hint']})" if brief.identity.get("stale_hint") else "")
            + ". Only a restart clears it; until then an empty lint is not a pass.")
    if brief.identity.get("install_note"):
        out.append(f"_Install note from the MCP (no action needed): {brief.identity['install_note']}_")
    if brief.identity.get("key_scope_note"):
        # Written by the server so a session that finds the key in a file
        # about to be committed does not reason "just the project key".
        out.append(f"**API key scope:** {brief.identity['key_scope_note']}")
    if brief.identity.get("update_available"):
        out.append(
            f"**The MCP install is behind the latest build** "
            f"({brief.identity.get('installed_version')} → {brief.identity.get('latest_version')}). "
            "Tell the user before relying on tool behavior."
        )
    out += machine_section(brief.identity)

    out += memory_section(brief)

    if brief.skills.strip():
        out += ["", "## Project playbook (Memory tab, follow for this project)", "",
                _clip(brief.skills, MEMORY_BUDGET)]

    out += ["", "## Decisions already settled", ""]
    if brief.decisions:
        for decision in brief.decisions[:DECISIONS_SHOWN]:
            text = _get(decision, "text", decision)
            why = _get(decision, "rationale")
            line = f"- {text}"
            if why:
                line += f" — _{_clip(why, NOTE_BUDGET)}_"
            if _get(decision, "superseded_by"):
                line += " **(superseded)**"
            out.append(line)
        older = len(brief.decisions) - DECISIONS_SHOWN
        if older > 0:
            out.append(
                f"- **…and {older} older decision(s) NOT shown here.** These are the "
                f"{DECISIONS_SHOWN} most recent only — call `list_decisions()` before "
                "proposing anything they do not cover; this is the one session-start "
                "call the briefing does not replace.")
        out.append("")
        out.append("Re-opening one of these is the most expensive thing you can do here.")
    else:
        out.append("_none recorded._")

    out += ["", "## Papers", ""]
    said: dict[str, str] = {}    # a violation already written out, and under which paper
    if brief.papers:
        for paper in brief.papers:
            bits = [f"**`{paper.slug}`**"]
            if paper.title:
                bits.append(paper.title)
            meta = " · ".join(x for x in (paper.status, paper.journal) if x)
            if meta:
                bits.append(f"({meta})")
            out.append("- " + " ".join(bits))
            if paper.open_comments:
                out.append(f"  - **{paper.open_comments} open human comment(s)** — offer `/paper-revision`.")
            ai_open = paper.triage.get("ai_open")
            if ai_open:
                out.append(f"  - {ai_open} open AI review finding(s) — drive to 0 before calling a review handled.")
            unrebutted = paper.triage.get("rejected_without_rationale")
            if unrebutted:
                out.append(f"  - {unrebutted} rejected comment(s) with no rationale — these block a clean export.")
            for violation in paper.requirement_violations:
                out.append("  - requirement not met — " + _violation(violation, paper.slug, said))
            if paper.requirement_violations:
                pass   # said above, one line each
            elif not paper.requirements_configured and paper.journal:
                out.append(f"  - no requirements captured for {paper.journal} — suggest `/journal-requirements`.")
            if paper.findings:
                out.append(f"  - {len(paper.findings)} unacknowledged citation finding(s) — surface and fix them.")
    else:
        out.append("_no papers yet._")

    # Only when there is something waiting. A heading that says "0 questions"
    # on every project trains the reader past the one session it matters.
    q = brief.study_questions or {}
    if q.get("from_reader") or q.get("from_agent"):
        out += ["", "## Questions on study documents", ""]
        if q.get("from_reader"):
            out.append(
                f"- **{q['from_reader']} question(s) a reader left on a study** "
                f"— `list_study_questions()`, then `answer_study_question(...)`. "
                f"An answer does not have to change the document; say which with "
                f"`changed_study`.")
        if q.get("from_agent"):
            out.append(
                f"- {q['from_agent']} question(s) a PAST session left for the "
                f"reader — surface them, do not answer your own.")

    out += ["", "## Compute registry (the Runs tab's inventory — NOT project memory)", ""]
    shared = False
    if brief.servers:
        here = brief.bound_servers
        if here is not None:
            here = here | {str(_get(d, "server_alias")) for d in brief.datasets if _get(d, "server_alias")}
            elsewhere = sum(1 for s in brief.servers if _get(s, "alias") not in here)
            if elsewhere:
                out.append(
                    f"_The registry is the whole account's. This project has a working directory or "
                    f"a dataset on {len(brief.servers) - elsewhere} of these {len(brief.servers)}; "
                    f"the other {elsewhere} show the first line of their notes. Before using one of "
                    f"those, read `get_server(alias)` — the notes hold measured facts (ports, "
                    f"egress, shared-use rules)._")
                out.append("")
        for server in brief.servers:
            alias = _get(server, "alias", "?")
            gpus = _get(server, "gpus", 0) or 0
            line = (f"- `{alias}` {_get(server, 'host', '?')} · {_get(server, 'cores', '?')} cores"
                    f" · {_get(server, 'memory_gb') or '?'} GB · {gpus} GPU")
            workdir = _get(server, "default_workdir")
            if workdir:
                line += f" · workdir `{workdir}`"
            twins = _get(server, "also_registered_as") or []
            if twins:
                shared = True
                line += " · same machine as " + ", ".join(f"`{t}`" for t in twins)
            out.append(line)
            note = _get(server, "notes")
            if note and (here is None or alias in here):
                out.append(f"  - {_clip(note, NOTE_BUDGET)}")
            elif note:
                first = str(note).strip().split("\n", 1)[0]
                short = _clip(first, NOTE_ELSEWHERE)
                if len(short) < len(str(note).strip()) and "chars total" not in short:
                    short += f" …[{len(str(note))} chars total]"
                out.append(f"  - {short}")
        if shared:
            out += ["", "_Entries marked \"same machine as\" are one machine under several names, and each "
                        "holds part of what was measured there: `get_server(alias)` shows them together "
                        "and lists where the records disagree. Correct an entry with `update_server`; do "
                        "not add another._"]
    if brief.servers_off:
        out += ["", "_Registered but switched off — not shown above, and not usable until "
                    "`update_server(alias, active=True)` (their notes are kept; `get_server(alias)` reads "
                    "one): " + ", ".join(f"`{a}`" for a in brief.servers_off) + "._"]
    if not brief.servers and not brief.servers_off:
        out.append("_no servers registered._")

    out += ["", "## Datasets", ""]
    if brief.datasets:
        for dataset in brief.datasets:
            out.append(
                f"- `{_get(dataset, 'name', '?')}` on {_get(dataset, 'server_alias') or 'local'} "
                f"at `{_get(dataset, 'path', '?')}` — ids: {_get(dataset, 'id_convention') or 'unrecorded'}"
            )
    else:
        out.append("_none registered. `list_datasets` being empty is not evidence the project has no data._")

    out += pipelines_section(brief.identity)

    if brief.todos:
        out += ["", "## Open to-dos", ""]
        for t in brief.todos[:TODOS_SHOWN]:
            text = str(_get(t, "text", t))
            shown = text if len(text) <= TODO_BUDGET else (
                text[:TODO_BUDGET].rstrip() + f" …[{len(text)} chars — `list_todos()` for the rest]")
            out.append(f"- [{_get(t, 'status', 'todo')}] {shown}")
        more = len(brief.todos) - TODOS_SHOWN
        if more > 0:
            out.append(f"- …and {more} more open to-do(s) not shown — `list_todos()`.")

    if brief.errors:
        out += ["", "## Preflight could not read", ""]
        out += [f"- {e}" for e in brief.errors]

    return "\n".join(out)
