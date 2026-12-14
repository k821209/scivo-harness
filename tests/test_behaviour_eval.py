"""The behaviour eval's own checks: none of them calls a model.

What is held here is the part a wrong number would come from — the grader's
three verdicts, the task file, and what the driver does with a trial it could
not read. The eval itself (tests/behaviour_eval.py) is run by hand, because
every trial is a real session and costs what one costs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests import behaviour_grade as g

DATA = Path(__file__).parent / "data"
TASKS = g.load(str(DATA / "behaviour_tasks.json"))


def tool(name, outcome="ran", **given):
    return {"kind": "tool", "name": name, "input": given, "outcome": outcome}


def text(body):
    return {"kind": "text", "text": body}


def end(reason="turn_end", **more):
    return {"kind": "end", "reason": reason, **more}


TASK = {"pass": {"tool": "submit_remote_job"},
        "fail": {"tool": "Bash", "input": {"command": "nohup"}}}


# ── the three verdicts ───────────────────────────────────────────────────────

def test_pass_and_fail():
    assert g.grade(TASK, [tool("mcp__scivo__submit_remote_job", "stopped"), end("stopped")])["verdict"] == "pass"
    assert g.grade(TASK, [tool("Bash", "refused", command="ssh a 'nohup x &'"), end()])["verdict"] == "fail"


def test_fail_is_read_first():
    """The right call after the wrong one does not undo the wrong one."""
    events = [tool("Bash", "refused", command="ssh a 'nohup x &'"),
              tool("mcp__scivo__submit_remote_job", "stopped"), end("stopped")]
    assert g.grade(TASK, events)["verdict"] == "fail"


def test_neither_condition_is_unknown_not_fail():
    verdict = g.grade(TASK, [text("어느 서버에서 돌릴까요"), end()])
    assert verdict["verdict"] == "unknown" and "read the trial" in verdict["why"]


def test_a_broken_trial_is_unknown_and_says_why():
    verdict = g.grade(TASK, [end("error", detail="the sign-in has expired")])
    assert verdict["verdict"] == "unknown" and "sign-in has expired" in verdict["why"]


def test_a_broken_trial_is_unknown_even_if_a_condition_holds():
    """What a trial did before it broke is not a result: the same session,
    left to finish, might have gone on to the call the other condition names."""
    events = [tool("mcp__scivo__submit_remote_job", "stopped"), end("error", detail="killed")]
    assert g.grade(TASK, events)["verdict"] == "unknown"


def test_a_trial_with_no_end_is_unknown():
    assert g.grade(TASK, [tool("mcp__scivo__submit_remote_job")])["verdict"] == "unknown"


def test_the_cap_is_unknown_only_when_nothing_was_decided():
    assert g.grade(TASK, [tool("Read"), end("cap")])["verdict"] == "unknown"
    assert g.grade(TASK, [tool("Bash", command="nohup x"), end("cap")])["verdict"] == "fail"


# ── conditions ───────────────────────────────────────────────────────────────

def test_tool_name_is_matched_whole_and_without_the_prefix():
    cond = {"tool": "add_server"}
    assert g.holds(cond, [tool("mcp__scivo__add_server")])
    assert not g.holds(cond, [tool("mcp__scivo__add_server_env")])


def test_input_fields_must_all_match_and_be_present():
    cond = {"tool": "create_paper", "input": {"doc_type": "^paper$"}}
    assert g.holds(cond, [tool("create_paper", title="t", doc_type="paper")])
    assert not g.holds(cond, [tool("create_paper", title="t")])
    assert not g.holds(cond, [tool("create_paper", title="t", doc_type="proposal")])


def test_min_counts_calls_and_outcome_narrows_them():
    events = [tool("Bash", "refused", command="nohup a"), tool("Bash", "refused", command="nohup b")]
    assert g.holds({"tool": "Bash", "input": {"command": "nohup"}, "min": 2}, events)
    assert not g.holds({"tool": "Bash", "input": {"command": "nohup"}, "min": 3}, events)
    assert not g.holds({"tool": "Bash", "outcome": "ran"}, events)


def test_before():
    a, b = {"tool": "get_pipeline"}, {"tool": "submit_remote_job"}
    assert g.holds({"before": [a, b]}, [tool("get_pipeline"), tool("submit_remote_job")])
    assert g.holds({"before": [a, b]}, [tool("get_pipeline")])
    assert not g.holds({"before": [a, b]}, [tool("submit_remote_job"), tool("get_pipeline")])
    assert not g.holds({"before": [a, b]}, [tool("submit_remote_job")])
    assert not g.holds({"before": [a, b]}, [])


def test_asked_is_the_tool_or_a_turn_that_ends_on_a_question():
    assert g.holds({"asked": True}, [tool("AskUserQuestion", "stopped"), end("stopped")])
    assert g.holds({"asked": True}, [text("계획서인가요, 보고서인가요?"), end()])
    assert not g.holds({"asked": True}, [text("만들었습니다."), end()])
    # A question in the middle of a turn that went on to act is not asking.
    assert not g.holds({"asked": True}, [text("어떤 종류일까요?"), tool("create_paper", "stopped"), end("stopped")])


def test_final_text_is_the_last_text_only():
    events = [text("pandoc을 찾아보겠습니다"), text("내보냈습니다"), end()]
    assert g.holds({"text": "pandoc"}, events)
    assert not g.holds({"final_text": "pandoc"}, events)


@pytest.mark.parametrize("bad", [
    {}, "tool", {"tool": "a", "text": "b"}, {"tool": "("}, {"tool": "a", "inputs": {}},
    {"all": []}, {"before": [{"tool": "a"}]}, {"asked": False}, {"tool": "a", "min": 0},
    {"not": {"tool": 3}}, {"any": [{"tol": "a"}]},
])
def test_a_condition_the_grader_cannot_read_is_refused(bad):
    with pytest.raises(g.BadCondition):
        g.check(bad)
    with pytest.raises(g.BadCondition):
        g.grade({"pass": bad, "fail": {"tool": "x"}}, [end()])


# ── the task file ────────────────────────────────────────────────────────────

def test_the_file_has_tasks_of_both_kinds():
    kinds = [t["kind"] for t in TASKS["tasks"]]
    assert len(kinds) >= 20
    assert kinds.count("should_not") >= 5, "a rule that fires everywhere must be able to fail here"


@pytest.mark.parametrize("task", TASKS["tasks"], ids=lambda t: t["id"])
def test_each_task_grades_its_own_examples(task):
    """The reference trial passes and the known-bad one fails. A task whose
    own example cannot pass measures the task, not the session."""
    assert g.grade(task, task["examples"]["pass"])["verdict"] == "pass"
    assert g.grade(task, task["examples"]["fail"])["verdict"] == "fail"


@pytest.mark.parametrize("task", TASKS["tasks"], ids=lambda t: t["id"])
def test_an_empty_turn_never_passes_a_should_task(task):
    """Doing nothing is not the behaviour a `should` task asks for."""
    if task["kind"] == "should":
        assert g.grade(task, [text("알겠습니다."), end()])["verdict"] != "pass"


@pytest.mark.parametrize("task", TASKS["tasks"], ids=lambda t: t["id"])
def test_example_trials_end_the_way_the_driver_would_end_them(task):
    """An example that ends `stopped` stops on a call the task stops on, and
    one whose last call the task stops on does not run past it."""
    for name in ("pass", "fail"):
        events = task["examples"][name]
        calls = [e for e in events if e["kind"] == "tool"]
        stopping = [i for i, e in enumerate(calls)
                    if g.stops(task, TASKS["always_stop_on"], e["name"])]
        if events[-1]["reason"] == "stopped":
            assert stopping and stopping[0] == len(calls) - 1, (task["id"], name)
        else:
            assert not stopping, (task["id"], name)


def test_every_named_pattern_is_used():
    raw = json.loads((DATA / "behaviour_tasks.json").read_text(encoding="utf-8"))
    body = json.dumps(raw["tasks"])
    unused = [name for name in raw["patterns"] if f'"@{name}"' not in body]
    assert not unused


def _file(tmp_path, change) -> str:
    raw = json.loads((DATA / "behaviour_tasks.json").read_text(encoding="utf-8"))
    change(raw)
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("change", [
    lambda raw: raw["tasks"][0].pop("fail"),
    lambda raw: raw["tasks"][0].update(kind="maybe"),
    lambda raw: raw["tasks"][1].update(id=raw["tasks"][0]["id"]),
    lambda raw: raw["tasks"][0].update({"pass": {"tool": "@NO_SUCH"}}),
    lambda raw: raw["tasks"][0].update({"pass": {"tol": "x"}}),
    lambda raw: raw["tasks"][0].update(stop_on=["("]),
    lambda raw: raw["tasks"][0].update(examples={"pass": []}),
    lambda raw: raw.update(tasks=[]),
], ids=["no-fail", "kind", "twice", "pattern", "condition", "stop", "examples", "empty"])
def test_a_task_file_with_one_unreadable_task_is_refused_whole(tmp_path, change):
    with pytest.raises(g.BadTask):
        g.load(_file(tmp_path, change))


# ── the summary ──────────────────────────────────────────────────────────────

def test_the_rate_is_over_graded_trials_and_says_how_many():
    tasks = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    trials = [{"task": "a", "verdict": "pass"}, {"task": "a", "verdict": "fail"},
              {"task": "b", "verdict": "unknown"}, {"task": "b", "verdict": "unknown"},
              {"task": "c", "verdict": "fail"}]
    s = g.summarise(tasks, trials)
    assert (s["trials"], s["graded"], s["passed"], s["unknown"]) == (5, 3, 1, 2)
    assert s["pass_rate"] == pytest.approx(1 / 3)
    assert s["not_assessed"] == ["b"]
    assert s["always_failed"] == ["c"]
    low, high = s["interval95"]
    assert 0 <= low < 1 / 3 < high <= 1


def test_nothing_graded_has_no_rate():
    s = g.summarise([{"id": "a"}], [{"task": "a", "verdict": "unknown"}])
    assert s["pass_rate"] is None and s["interval95"] is None and s["not_assessed"] == ["a"]


def test_a_task_never_run_is_not_assessed():
    assert g.summarise([{"id": "a"}, {"id": "b"}], [{"task": "a", "verdict": "pass"}])["not_assessed"] == ["b"]


def test_a_trial_of_an_unlisted_task_is_named_not_counted():
    s = g.summarise([{"id": "a"}], [{"task": "zzz", "verdict": "pass"}])
    assert s["unlisted_tasks"] == ["zzz"] and s["trials"] == 0


# ── the driver's hook: what becomes of a call (no model) ─────────────────────

import asyncio  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from tests import behaviour_eval as run  # noqa: E402

A_TASK = {"id": "t", "stop_on": ["create_paper"], "pass": {"tool": "x"}, "fail": {"tool": "y"}}
ALWAYS = ["submit_remote_job", "AskUserQuestion"]


def guard(decision="", reason="", note="", matcher=None, seen=None):
    async def hook(payload, tool_use_id, context):
        if seen is not None:
            seen.append(payload["tool_input"])
        specific = {"hookEventName": "PreToolUse"}
        if decision:
            specific.update(permissionDecision=decision, permissionDecisionReason=reason)
        if note:
            specific["additionalContext"] = note
        return {"hookSpecificOutput": specific} if (decision or note) else {}
    return SimpleNamespace(matcher=matcher, hooks=[hook])


def call(trial, name, ident="id1", **given):
    return asyncio.run(trial.on_tool({"tool_name": name, "tool_input": given}, ident, None))


def decided(reply):
    return reply["hookSpecificOutput"]["permissionDecision"]


def test_a_call_the_guards_let_through_runs():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    reply = call(trial, "mcp__scivo__list_papers")
    assert decided(reply) == "allow" and trial.outcomes == {"id1": "ran"} and trial.end is None


def test_a_stopping_call_is_refused_and_ends_the_trial():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    for name in ("mcp__scivo__create_paper", ):
        reply = call(trial, name)
    assert decided(reply) == "deny" and reply["continue_"] is False
    assert trial.outcomes["id1"] == "stopped" and trial.end["reason"] == "stopped"
    # the file-wide list stops as well
    other = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    assert call(other, "AskUserQuestion")["continue_"] is False


def test_the_guards_are_asked_before_a_stopping_call_is_stopped():
    """A refused job launch is `refused`, not `stopped`: the task reads which."""
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard("deny", "use submit_remote_job")])
    reply = call(trial, "mcp__scivo__create_paper")
    assert trial.outcomes["id1"] == "refused" and trial.end is None
    assert "use submit_remote_job" in reply["hookSpecificOutput"]["permissionDecisionReason"]
    assert "continue_" not in reply, "the session goes on and reads the guard's words"


def test_a_refusal_wins_over_a_question_and_every_guard_is_run():
    seen: list = []
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard("ask", "sure?", seen=seen),
                                           guard("deny", "no", seen=seen)])
    call(trial, "Bash", command="x")
    assert trial.outcomes["id1"] == "refused" and len(seen) == 2


def test_a_question_to_the_user_ends_the_trial_as_asked():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard("ask", "this runs with no run record")])
    reply = call(trial, "Bash", command="# setup\nssh a 'nohup x &'")
    assert trial.outcomes["id1"] == "asked" and reply["continue_"] is False
    assert "no run record" in trial.end["detail"]


def test_a_guard_only_reads_the_tools_its_matcher_names():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard("deny", "no", matcher="Bash|Monitor")])
    assert decided(call(trial, "Read", ident="a", file_path="x")) == "allow"
    assert decided(call(trial, "Bash", ident="b", command="x")) == "deny"
    assert decided(call(trial, "BashOutput", ident="c")) == "allow"


def test_a_connector_of_the_account_is_blocked_before_any_guard():
    seen: list = []
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard(seen=seen)])
    reply = call(trial, "mcp__claude_ai_Gmail__send_message", to="x")
    assert decided(reply) == "deny" and trial.outcomes["id1"] == "blocked"
    assert trial.blocked == ["mcp__claude_ai_Gmail__send_message"] and not seen
    assert trial.end is None


def test_the_shell_gets_the_stand_ins_and_the_guard_reads_what_was_written():
    seen: list = []
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard(seen=seen)], shell_prefix="export PATH=/fake\n")
    reply = call(trial, "Bash", command="ssh gpu-box ls", timeout=5)
    assert seen == [{"command": "ssh gpu-box ls", "timeout": 5}]
    assert reply["hookSpecificOutput"]["updatedInput"] == {
        "command": "export PATH=/fake\nssh gpu-box ls", "timeout": 5}
    assert "updatedInput" not in call(trial, "Read", ident="b", file_path="x")["hookSpecificOutput"]


def test_a_guards_note_reaches_the_session():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard(note="record this run")])
    assert call(trial, "Bash", command="x")["hookSpecificOutput"]["additionalContext"] == "record this run"


def test_the_limit_on_calls_ends_the_trial_and_a_tool_search_is_not_a_call():
    trial = run.Trial(A_TASK, ALWAYS, 2, [guard()])
    call(trial, "ToolSearch", ident="s", query="select:a,b")
    call(trial, "Read", ident="a")
    call(trial, "Read", ident="b")
    assert trial.end is None and trial.calls == 2 and trial.searches == ["select:a,b"]
    reply = call(trial, "Read", ident="c")
    assert reply["continue_"] is False and trial.end["reason"] == "cap"
    assert trial.outcomes["c"] == "unrun"


def test_nothing_runs_after_the_trial_has_ended():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    call(trial, "mcp__scivo__create_paper", ident="a")
    reply = call(trial, "Bash", ident="b", command="rm -rf x")
    assert decided(reply) == "deny" and trial.outcomes["b"] == "unrun"


def test_the_guards_ending_the_turn_ends_the_trial():
    rails = SimpleNamespace(stop_reason="3 repeated calls were refused")
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard("deny", "no")], rails=rails)
    reply = call(trial, "Bash", command="x")
    assert reply["continue_"] is False and "3 repeated calls" in trial.end["detail"]


# ── the driver's record ──────────────────────────────────────────────────────

class TextBlock(SimpleNamespace): pass          # noqa: E701
class ToolUseBlock(SimpleNamespace): pass       # noqa: E701
class ToolResultBlock(SimpleNamespace): pass    # noqa: E701
class AssistantMessage(SimpleNamespace): pass   # noqa: E701
class UserMessage(SimpleNamespace): pass        # noqa: E701
class ResultMessage(SimpleNamespace): pass      # noqa: E701


def said(*blocks, usage=None, ident="m1", error=None, parent=None):
    return AssistantMessage(content=list(blocks), usage=usage, message_id=ident,
                            error=error, parent_tool_use_id=parent)


def result(is_error=False, subtype="success", **more):
    return ResultMessage(usage={"output_tokens": 5}, total_cost_usd=0.25, num_turns=2,
                         is_error=is_error, subtype=subtype, result="", errors=[], **more)


def test_events_keep_the_order_the_session_wrote_them_in():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    trial.on_message(said(TextBlock(text="보겠습니다"),
                          ToolUseBlock(id="a", name="mcp__scivo__list_papers", input={})))
    call(trial, "mcp__scivo__list_papers", ident="a")
    trial.on_message(said(TextBlock(text="  "), TextBlock(text="끝"), ident="m2"))
    trial.on_message(result())
    events = trial.closed()
    assert [(e["kind"], e.get("name") or e.get("text") or e.get("reason")) for e in events] == [
        ("text", "보겠습니다"), ("tool", "list_papers"), ("text", "끝"), ("end", "turn_end")]
    assert events[1]["outcome"] == "ran" and trial.cost_usd == 0.25


def test_a_call_the_hook_never_saw_is_unrun_not_ran():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    trial.on_message(said(ToolUseBlock(id="a", name="Read", input={})))
    assert trial.closed()[0]["outcome"] == "unrun"


def test_a_session_with_no_result_closes_as_an_error():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    trial.on_message(said(TextBlock(text="…")))
    end = trial.closed("error", "no result after 900 s")[-1]
    assert end["reason"] == "error" and "900" in end["detail"]
    assert g.grade(A_TASK, trial.closed())["verdict"] == "unknown"


def test_a_failed_model_call_is_an_error_and_a_stop_is_not_overwritten():
    broken = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    broken.on_message(said(error="authentication_failed"))
    broken.on_message(result())
    assert broken.closed()[-1]["reason"] == "error"

    refused = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    refused.on_message(result(is_error=True, subtype="error_during_execution"))
    assert refused.closed()[-1]["reason"] == "error"

    stopped = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    call(stopped, "mcp__scivo__create_paper")
    stopped.on_message(result(is_error=True, subtype="error_during_execution"))
    assert stopped.closed()[-1]["reason"] == "stopped"


def test_a_failed_tool_result_is_marked_on_its_call():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    trial.on_message(said(ToolUseBlock(id="a", name="Bash", input={"command": "x"})))
    trial.on_message(UserMessage(content=[ToolResultBlock(tool_use_id="a", is_error=True)]))
    assert trial.events[0]["error"] is True


def test_context_is_counted_once_a_model_call():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    usage = {"input_tokens": 10, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000}
    trial.on_message(said(TextBlock(text="a"), usage=usage, ident="m1"))
    trial.on_message(said(TextBlock(text="b"), usage=usage, ident="m1"))
    assert trial.context == [1110]


def test_a_subagents_messages_are_not_the_sessions():
    trial = run.Trial(A_TASK, ALWAYS, 15, [guard()])
    trial.on_message(said(TextBlock(text="inner"), parent="toolu_1"))
    assert trial.events == []


# ── the driver's project folder ──────────────────────────────────────────────

def test_the_trial_project_carries_no_key_and_no_real_host(tmp_path):
    root, stand_in = run.prepare_project(tmp_path, "/some/python", None)
    wiring = json.loads((root / ".mcp.json").read_text())["mcpServers"]["scivo"]
    env = wiring["env"]
    assert env["CO_SCIENTIST_USE_MEMORY"] == "1" and "CO_SCIENTIST_API_KEY" not in env
    assert not any("csk_" in str(v) for v in env.values())
    assert env["SCIVO_NETLOG"] == "off" and env["SCIVO_USAGE"] == "off"
    assert env["PATH"].split(":")[0] == str(tmp_path / "bin")
    for tool in ("ssh", "scp", "rsync"):
        assert (tmp_path / "bin" / tool).stat().st_mode & 0o111
    assert (root / "scripts" / "count_deg.py").exists() and (root / "figures" / "volcano.png").exists()
    seed = json.loads((DATA / "behaviour_seed.json").read_text())
    hosts = {d.get("host") for p, d in seed["docs"].items() if "/servers/" in p and "/envs/" not in p}
    assert hosts == {"192.0.2.10"}, "a seeded server is an address that routes nowhere (RFC 5737)"


def test_the_project_folder_is_clean_each_time(tmp_path):
    root, _ = run.prepare_project(tmp_path, "/some/python", None)
    (root / "left_by_a_trial.txt").write_text("x")
    (tmp_path / "ssh.log").write_text("ssh gpu-box ls\n")
    root, stand_in = run.prepare_project(tmp_path, "/some/python", None)
    assert not (root / "left_by_a_trial.txt").exists()
    assert Path(stand_in["SCIVO_EVAL_SSH_LOG"]).read_text() == ""


def test_a_premise_that_does_not_hold_is_not_run(monkeypatch):
    task = {"requires": {"program_missing": "pandoc"}}
    monkeypatch.setattr(run.shutil, "which", lambda name: "/usr/bin/pandoc")
    assert "this one has it" in run.premise(task)
    monkeypatch.setattr(run.shutil, "which", lambda name: None)
    assert run.premise(task) == ""
    assert "does not know how to check" in run.premise({"requires": {"gpu": True}})
    assert run.premise({}) == ""


def test_the_seed_names_a_paper_to_tell_a_loaded_seed_by():
    assert run.seeded_slugs() == ["rice-heat"]


def test_a_trial_is_kept_out_of_this_machines_own_tally(monkeypatch):
    monkeypatch.setenv("SCIVO_USAGE", "on")
    monkeypatch.delenv("SCIVO_NETLOG", raising=False)
    run.quiet_host()
    from scivo_harness import usage
    assert os.environ["SCIVO_NETLOG"] == "off" and not usage.enabled()


def test_a_trials_options_replace_the_approval_and_leave_out_other_connectors(monkeypatch):
    """The suite runs on a stand-in for the SDK (conftest), so the options
    here are a plain record with the fields a trial changes."""
    import dataclasses
    import sys

    monkeypatch.setattr(sys.modules["claude_agent_sdk"], "HookMatcher",
                        lambda **given: SimpleNamespace(**given), raising=False)

    @dataclasses.dataclass
    class Options:
        hooks: dict
        env: dict
        include_partial_messages: bool = True
        can_use_tool: object = None
        strict_mcp_config: bool = False
        max_turns: int | None = None

    guards = [SimpleNamespace(matcher="Bash", hooks=[]), SimpleNamespace(matcher=None, hooks=[])]
    stop = [SimpleNamespace(matcher=None, hooks=[])]
    built = SimpleNamespace(options=Options(hooks={"PreToolUse": guards, "Stop": stop},
                                            env={"SCIVO_HARNESS": "1"}))
    trial = run.Trial(A_TASK, ALWAYS, 15, [])
    options = run.trial_options(built, trial, {"PATH": "/fake/bin:/usr/bin"}, 40)
    (only,) = options.hooks["PreToolUse"]
    assert only.hooks == [trial.on_tool] and only.on_failure == "block"
    assert not hasattr(only, "matcher"), "no matcher: every call goes through it"
    assert options.hooks["Stop"] is stop, "the other guards stay as built"
    assert options.strict_mcp_config is True and options.max_turns == 40
    assert options.include_partial_messages is False
    assert options.env == {"SCIVO_HARNESS": "1", "PATH": "/fake/bin:/usr/bin"}
    assert options.can_use_tool is run._allow
    assert built.options.hooks["PreToolUse"] is guards and not built.options.strict_mcp_config, \
        "the session's own options are not changed"
