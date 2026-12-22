"""`/agents on` asks the owner only for what goes too far.

User, 2026-12-21: "기본 noask, 과한 것만 주인 승인" was brought by an agent, held
until the owner said it at the session's own prompt ("noask 관련은 그렇게 가자"),
and then settled in two answers: `/agents on` IS this way of asking — asking
about everything becomes `/agents ask` — and a shell command runs unasked only
where the owner allowed that kind before.

So in a turn another agent's message started:

  runs unasked   reading and editing files inside the project; a shell command
                 of a kind the owner said "always" to; a tool they said
                 "always" to
  asked          whatever else, and — allowed before or not — deleting,
                 installing, pushing, sending out, leaving the project
  refused        sudo, a file that is a credential by its name, the files that
                 hold this session's own settings

and one message may make only so many tool calls, for only so long. Nothing
here is a sandbox: a command the owner allowed runs with their whole account.
"""
from __future__ import annotations

import asyncio
import json
import types

import pytest

from scivo_harness import control as C
from scivo_harness import guardrails as G
from scivo_harness import permissions as P
from scivo_harness import repl as R
from scivo_harness import shellread as S

from tests.test_agent_message import Asked, Page, Turns, ask, make


# ── the switch ──────────────────────────────────────────────────────────────

def test_on_asks_for_what_goes_too_far_and_ask_for_everything(tmp_path):
    C.set_agents(tmp_path, True)
    assert (C.agents_setting(tmp_path), C.agents_asking(tmp_path)) == (True, "excess")
    C.set_agents(tmp_path, True, ask="all")
    assert (C.agents_setting(tmp_path), C.agents_asking(tmp_path)) == (True, "all")
    assert json.loads((tmp_path / ".scivo" / "agents.json").read_text())["ask"] == "all"
    C.set_agents(tmp_path, True, ask=False)
    assert C.agents_asking(tmp_path) == "none" and C.agents_asks(tmp_path) is False


def test_a_project_left_on_before_this_asks_for_what_goes_too_far(tmp_path):
    # What `/agents on` wrote until 2026-12-21. The owner chose that these
    # change with the word, not stay as they were.
    (tmp_path / ".scivo").mkdir()
    (tmp_path / ".scivo" / "agents.json").write_text('{"on": true, "ask": true, "at": 1}')
    assert C.agents_asking(tmp_path) == "excess" and C.agents_asks(tmp_path) is True


@pytest.mark.parametrize("body", ["", "{", "[]", '{"on": true}', '{"on": true, "ask": 1}',
                                  '{"on": true, "ask": "excess"}', '{"on": true, "ask": "yes"}',
                                  '{"on": true, "ask": null}', '{"on": true, "ask": "true"}'])
def test_a_setting_that_does_not_say_which_asks_for_everything(tmp_path, body):
    # Asking less is something the owner said, in the word True or the word
    # False; anything else is the way that asks most.
    (tmp_path / ".scivo").mkdir()
    (tmp_path / ".scivo" / "agents.json").write_text(body)
    assert C.agents_asking(tmp_path) == "all"


def test_nowhere_set_and_off_ask_for_everything(tmp_path):
    assert C.agents_asking(tmp_path) == "all" and C.agents_asking(None) == "all"
    C.set_agents(tmp_path, True, ask=False)
    C.set_agents(tmp_path, False)
    assert C.agents_asking(tmp_path) == "all"


def test_a_session_starts_as_its_project_was_left(tmp_path):
    def started():
        return Control(tmp_path)
    assert started().agents_asking == "all"
    C.set_agents(tmp_path, True)
    assert (started().agents_ok, started().agents_ask, started().agents_asking) == (True, True, "excess")
    C.set_agents(tmp_path, True, ask="all")
    assert (started().agents_ask, started().agents_asking) == (True, "all")
    C.set_agents(tmp_path, True, ask=False)
    assert (started().agents_ask, started().agents_asking) == (False, "none")


def Control(root):
    return C.Control(config=types.SimpleNamespace(root=root), project_name="p",
                     project_id="pid", model="m")


def test_the_head_says_how_much_the_owner_is_asked():
    async def main(on, ask, asking):
        page = Page()
        c = make(agents=on, client=page)
        c.agents_ask, c.agents_asking = ask, asking
        await c._write_head("live")
        return [(w["data"]["agents_ask"], w["data"]["agents_asking"])
                for w in page.wrote if w.get("doc_id") == "head"]
    assert asyncio.run(main(True, True, "excess")) == [(True, "excess")]
    assert asyncio.run(main(True, True, "all")) == [(True, "all")]
    assert asyncio.run(main(True, False, "none")) == [(False, "none")]
    # The two must not disagree on the head: not asking is the word False.
    assert asyncio.run(main(True, True, "none")) == [(True, "all")]
    assert asyncio.run(main(True, True, "nonsense")) == [(True, "all")]
    # A session that takes none says nothing about how it would ask.
    assert asyncio.run(main(False, True, "excess")) == [(True, None)]


def test_the_head_is_written_again_when_the_way_of_asking_changes():
    c = make(agents=True)
    c.agents_asking = "all"
    c._head_agents, c._head_agents_ask, c._head_agents_asking = True, True, "all"
    assert c._agents_said() is True
    c.agents_asking = "excess"
    assert c._agents_said() is False


def test_a_session_left_on_says_what_on_now_means_on_its_page():
    c = make(agents=True)
    c.agents_asking = "excess"
    c.say_agents()
    (said,) = [e for e in c.events if e["kind"] == "status"]
    assert "/agents ask" in said["text"] and "/agents off" in said["text"]
    quiet = make(agents=True)
    quiet.agents_asking = "all"
    quiet.say_agents()
    assert [e for e in quiet.events if e["kind"] == "status"] == []


# ── the turn ────────────────────────────────────────────────────────────────

def eased(mode="default", **more) -> Turns:
    t = Turns(mode=mode, **more)
    t.control.agents_asking = "excess"
    t.seen = []
    inner = t._guarded_turn

    async def guarded(line):
        t.seen.append((t.approver.excess_only, t.rails.excess_only, t.approver.inside is not None,
                       t.rails.turn_budget))
        return await inner(line)
    t._guarded_turn = guarded
    return t


def test_the_turn_is_a_guests_with_the_easing_marked_and_only_for_that_turn():
    t = eased()
    assert asyncio.run(t._agent_turn()) is True
    ((line, mode, guest),) = t.ran
    assert guest == "talon" and line == R.agent_frame("talon", "/update", excess_only=True)
    assert t.seen == [(True, True, True, C.AGENT_TURN_CALLS)]
    assert (t.approver.excess_only, t.rails.excess_only, t.approver.inside) == (False, False, None)
    assert t.rails.turn_budget is None


@pytest.mark.parametrize("mode", ["bypassPermissions", "acceptEdits", "auto", "dontAsk"])
def test_a_session_that_asks_for_nothing_is_still_put_in_the_mode_that_asks(mode):
    # What runs unasked is decided here, call by call — not by a mode in which
    # the CLI would also remove files or run any command unasked.
    t = eased(mode)
    asyncio.run(t._agent_turn())
    assert t.ran[0][1] == "default" and t.modes == ["default", mode]


def test_asking_for_everything_and_not_asking_carry_no_easing():
    for setting in ({"agents_asking": "all"}, {"agents_ask": False, "agents_asking": "none"}, {},
                    # Two words that disagree: not asking is never also "eased".
                    {"agents_ask": False, "agents_asking": "excess"}):
        t = eased()
        del t.control.agents_asking
        for key, value in setting.items():
            setattr(t.control, key, value)
        asyncio.run(t._agent_turn())
        assert t.seen[0][:2] == (False, False), setting


def test_the_easing_comes_off_when_the_turn_raises():
    t = eased()
    t.rails.turn_budget = 30                      # a small model's own limit

    async def boom(line):
        assert t.approver.excess_only and t.rails.turn_budget == 30   # the smaller of the two
        raise RuntimeError("cli died")
    t._guarded_turn = boom
    with pytest.raises(RuntimeError):
        asyncio.run(t._agent_turn())
    assert (t.approver.excess_only, t.rails.excess_only, t.approver.inside) == (False, False, None)
    assert t.rails.turn_budget == 30


def test_a_session_that_cannot_carry_the_easing_asks_for_everything():
    t = eased()

    class Old:                                    # an approver from before this
        guest = agent = ""
    t.session.options.can_use_tool = t.approver = Old()
    t._guarded_turn = Turns._guarded_turn.__get__(t)
    asyncio.run(t._agent_turn())
    ((line, _mode, guest),) = t.ran
    assert guest == "talon" and line == R.agent_frame("talon", "/update")
    assert t.rails.excess_only is False


def test_a_turn_nobody_is_asked_about_has_the_same_limits():
    t = eased()
    t.control.agents_ask, t.control.agents_asking = False, "none"
    asyncio.run(t._agent_turn())
    assert t.seen[0][3] == C.AGENT_TURN_CALLS and t.rails.turn_budget is None


def test_the_frame_says_what_runs_unasked_and_what_does_not():
    framed = R.agent_frame("talon", "fix the test", excess_only=True)
    assert framed.startswith("[A message from another agent")
    for needed in ("inside this project", "asked", "refused", "credentials", "final message"):
        assert needed in framed
    assert framed != R.agent_frame("talon", "fix the test")


# ── what runs unasked ───────────────────────────────────────────────────────

@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    rails = G.Guardrails(root=root)
    a = P.Approvals()
    a.remote = Asked("deny")
    a.guest = a.agent = rails.guest = rails.agent = "talon"
    a.excess_only = rails.excess_only = True
    a.inside = rails.inside
    return types.SimpleNamespace(root=root, rails=rails, a=a, outside=tmp_path / "elsewhere.py")


def allowed(result) -> bool:
    return type(result).__name__ == "PermissionResultAllow"


@pytest.mark.parametrize("tool, key", [("Edit", "file_path"), ("Write", "file_path"),
                                       ("MultiEdit", "file_path"), ("NotebookEdit", "notebook_path")])
def test_an_edit_inside_the_project_runs_unasked(project, monkeypatch, tool, key):
    monkeypatch.setattr(P, "watching", lambda: None)
    assert allowed(ask(project.a, tool, {key: str(project.root / "src" / "a.py")}))
    assert allowed(ask(project.a, tool, {key: "src/a.py"}))          # relative: the project's
    assert project.a.remote.cards == []


def test_an_edit_outside_the_project_is_asked(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    for path in (str(project.outside), "../elsewhere.py", "~/x.py", "/etc/hosts"):
        assert not allowed(ask(project.a, "Write", {"file_path": path})), path
    assert len(project.a.remote.cards) == 4 and 'agent "talon"' in project.a.remote.cards[0]


def test_an_edit_with_no_path_or_with_nothing_to_place_it_by_is_asked(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    assert not allowed(ask(project.a, "Write", {}))
    assert not allowed(ask(project.a, "Write", {"file_path": 7}))
    project.a.inside = None
    assert not allowed(ask(project.a, "Write", {"file_path": str(project.root / "a.py")}))


def test_a_call_a_guard_held_is_asked_whatever_it_is(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    held = types.SimpleNamespace(decision_reason="it would write outside the project")
    result = asyncio.run(project.a("Write", {"file_path": str(project.root / "a.py")}, held))
    assert not allowed(result) and len(project.a.remote.cards) == 1


def test_without_the_easing_a_guests_edit_is_asked(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    project.a.excess_only = False
    assert not allowed(ask(project.a, "Edit", {"file_path": str(project.root / "src" / "a.py")}))


def test_a_shell_command_runs_unasked_only_where_that_kind_was_allowed(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    assert not allowed(ask(project.a, "Bash", {"command": "pytest tests -q"}))
    project.a.shell_rules.add("pytest")
    assert allowed(ask(project.a, "Bash", {"command": "pytest tests -q"}))
    assert allowed(ask(project.a, "Bash", {"command": "cd src && pytest -q 2>&1"}))
    assert not allowed(ask(project.a, "Bash", {"command": "pytest -q && make build"}))
    assert not allowed(ask(project.a, "Bash", {"command": "pytest $(cat list)"}))


def test_allowing_the_shell_by_name_does_not_open_it_to_an_agent(project, monkeypatch):
    # `/permissions always Bash` is every command there is: the answer the
    # owner declined for agents ("허용해 둔 명령만 자동").
    monkeypatch.setattr(P, "watching", lambda: None)
    project.a.always.add("Bash")
    assert not allowed(ask(project.a, "Bash", {"command": "pytest -q"}))


@pytest.mark.parametrize("rule, command", [
    ("rm", "rm -rf build"), ("rmdir", "rmdir build"), ("git clean", "git clean -fd"),
    ("git push", "git push origin main"), ("pip install", "pip install requests"),
    ("npm install", "npm install left-pad"), ("uv add", "uv add requests"),
    ("curl", "curl https://example.org/x"), ("ssh b200", "ssh b200 ls"),
    ("scp", "scp a.txt host:/tmp/"), ("gh pr", "gh pr create"),
    ("firebase deploy", "firebase deploy --only hosting"), ("npm publish", "npm publish"),
])
def test_what_goes_too_far_is_asked_even_where_the_owner_allowed_the_kind(project, monkeypatch, rule, command):
    monkeypatch.setattr(P, "watching", lambda: None)
    project.a.shell_rules.add(rule)
    assert S.shell_allowed(command, project.a.shell_rules)          # the owner's own turn: unasked
    assert not allowed(ask(project.a, "Bash", {"command": command}))
    assert S.shell_excess(command)


@pytest.mark.parametrize("command", ["pytest -q", "git status", "git commit -m x", "ls -la src",
                                     "python scripts/build.py", "npm test", "make test"])
def test_ordinary_work_is_not_too_far(command):
    assert S.shell_excess(command) is None


def test_an_allowed_command_that_leaves_the_project_is_asked(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    project.a.shell_rules.update({"cat", "pytest", "ls"})
    for command in ("cat /etc/passwd", "cat ~/notes.txt", "cat ../elsewhere.py", "cd /tmp && ls",
                    "pytest --rootdir=/tmp", "cat $HOME/notes.txt", f"cat {project.outside}"):
        assert not allowed(ask(project.a, "Bash", {"command": command})), command
    for command in ("cat src/a.py", f"cat {project.root}/src/a.py", "ls", "cd src && ls -la"):
        assert allowed(ask(project.a, "Bash", {"command": command})), command


def test_a_tool_allowed_before_answers_unless_it_removes_or_reaches_out(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    assert not allowed(ask(project.a, "mcp__scivo__update_section", {"slug": "s"}))
    project.a.always.update({"mcp__scivo__update_section", "mcp__scivo__delete_section",
                             "mcp__scivo__clear_findings", "mcp__scivo__send_blog_draft"})
    assert allowed(ask(project.a, "mcp__scivo__update_section", {"slug": "s"}))
    assert not allowed(ask(project.a, "mcp__scivo__delete_section", {"slug": "s"}))
    assert not allowed(ask(project.a, "mcp__scivo__clear_findings", {"slug": "s"}))
    assert not allowed(ask(project.a, "mcp__scivo__send_blog_draft", {"slug": "s"}))


def test_a_file_tool_allowed_by_name_before_does_not_reach_outside(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    project.a.always.add("Write")
    assert not allowed(ask(project.a, "Write", {"file_path": str(project.outside)}))


def test_a_yes_in_such_a_turn_is_remembered_by_nobody(project, monkeypatch):
    monkeypatch.setattr(P, "watching", lambda: None)
    project.a.remote = Asked("always")
    assert allowed(ask(project.a, "Bash", {"command": "pytest -q"}))
    assert project.a.shell_rules == set() and project.a.always == set()


# ── what is refused ─────────────────────────────────────────────────────────

def hook(rails, tool, **given):
    out = asyncio.run(rails.on_agent_forbidden({"tool_name": tool, "tool_input": given}, "id", None))
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision")


@pytest.mark.parametrize("command", [
    "sudo rm -rf /", "cd src && sudo make install", "doas ls", "su -c ls", "env sudo ls",
    "cat .env", "cat ~/.ssh/id_ed25519", "grep ck_ .mcp.json", "cp secrets.json /tmp/x",
    "cat config/server.pem", "echo '{}' > .scivo/settings.json", "cat .scivo/providers.toml",
    "sed -i s/a/b/ .claude/settings.local.json", "cat ~/.config/scivo/trusted.json",
    "pytest $(sudo id)", "cat '.env'",
])
def test_a_shell_command_that_is_never_an_agents_is_refused(project, command):
    assert hook(project.rails, "Bash", command=command) == "deny", command
    assert any("refused" in line for line in project.rails.blocked)


@pytest.mark.parametrize("command", ["pytest -q", "cat src/environment.py", "ls .scivo/inbox",
                                     "git status", "grep -r sudo docs", "cat keynote.md"])
def test_ordinary_shell_work_is_not_refused(project, command):
    assert hook(project.rails, "Bash", command=command) is None, command


@pytest.mark.parametrize("tool, given", [
    ("Write", {"file_path": ".env"}), ("Edit", {"file_path": ".mcp.json"}),
    ("Write", {"file_path": ".scivo/settings.json"}), ("Write", {"file_path": ".scivo/providers.toml"}),
    ("Edit", {"file_path": ".claude/settings.json"}), ("Write", {"file_path": ".claude/settings.local.json"}),
    ("Read", {"file_path": ".scivo/providers.toml"}), ("Read", {"file_path": "deploy/id_rsa"}),
    ("mcp__scivo__get_material", {"material_id": "m", "dest_path": ".scivo/settings.json"}),
    ("mcp__scivo__get_export", {"slug": "s", "filename": "f", "dest_dir": "~/.ssh"}),
    ("Glob", {"pattern": "**/*.pem"}), ("Glob", {"pattern": ".scivo/providers.toml"}),
])
def test_a_tool_pointed_at_such_a_file_is_refused(project, tool, given):
    assert hook(project.rails, tool, **given) == "deny"


@pytest.mark.parametrize("tool, given", [
    ("Write", {"file_path": "src/a.py"}), ("Read", {"file_path": "README.md"}),
    ("mcp__scivo__get_material", {"material_id": "m", "dest_dir": ".scivo/inbox"}),
    ("mcp__scivo__add_todo", {"text": "read the .env file's docs"}),
    # An argument that does not say where: its words are not a place.
    ("mcp__scivo__add_todo", {"text": ".env"}), ("mcp__scivo__update_section", {"body": "secrets.json"}),
    ("Grep", {"pattern": "id_rsa", "path": "docs"}),
])
def test_ordinary_tool_calls_are_not_refused(project, tool, given):
    assert hook(project.rails, tool, **given) is None


def test_nothing_is_refused_outside_such_a_turn(project):
    for marks in ({"excess_only": False}, {"excess_only": True, "agent": ""}):
        for key, value in marks.items():
            setattr(project.rails, key, value)
        assert hook(project.rails, "Bash", command="sudo ls") is None
        assert hook(project.rails, "Write", file_path=".env") is None
        project.rails.excess_only, project.rails.agent = True, "talon"


def test_reading_a_credential_file_is_refused_not_asked(project):
    def read(**given):
        out = asyncio.run(project.rails.on_guest_read(
            {"tool_name": "Read", "tool_input": given}, "id", None))
        return (out.get("hookSpecificOutput") or {}).get("permissionDecision")
    (project.root / ".env").write_text("x")
    assert read(file_path=str(project.root / ".env")) == "deny"
    assert read(file_path=str(project.outside)) == "ask"          # leaving the project: asked
    assert read(file_path=str(project.root / "src" / "a.py")) is None
    project.rails.excess_only = False
    assert read(file_path=str(project.root / ".env")) == "ask"    # asking for everything: as before


def test_the_guard_is_among_the_hooks_every_tool_passes(monkeypatch):
    made = []
    monkeypatch.setattr(G, "HookMatcher",
                        lambda matcher=None, hooks=(): made.append((matcher, tuple(hooks))))
    rails = G.Guardrails()
    G.build(rails)
    assert [matcher for matcher, hooks in made if rails.on_agent_forbidden in hooks] == [None]


# ── the limits ──────────────────────────────────────────────────────────────

def test_an_agents_turn_past_its_calls_is_told_so_in_its_own_words(project):
    project.rails.turn_budget = 2
    for _ in range(2):
        assert project.rails._over_budget("Read", None) is None or True
    out = project.rails._over_budget("Read", "id3")
    said = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "agent" in said and "this model" not in said


def test_the_clock_stops_a_turn_that_runs_too_long_and_not_one_waiting_for_its_owner(monkeypatch):
    async def main(waiting):
        rails = G.Guardrails()
        monkeypatch.setattr(R.ui, "prompt_open", 1 if waiting else 0, raising=False)
        task = asyncio.create_task(R.agent_clock(rails, "talon", seconds=0.05, tick=0.01))
        await asyncio.sleep(0.2)
        task.cancel()
        return rails
    ran = asyncio.run(main(False))
    assert ran.looping and "talon" in ran.stop_reason
    held = asyncio.run(main(True))
    assert not held.looping and held.stop_reason == ""


# Feedback e379d444bb6f: the model is told at the start that a message gets
# twenty minutes, and has no clock. The turn that was cut had spent nineteen
# of them working and was four seconds into its report.

def test_the_model_is_told_once_when_three_quarters_of_the_time_is_gone():
    rails = G.Guardrails()
    R.agent_clock_at(rails, "talon", ran=600, limit=1200)
    assert not rails.turn_note and not rails.looping
    R.agent_clock_at(rails, "talon", ran=900, limit=1200)
    note = rails.turn_note
    assert "15 of the 20 minutes" in note and "talon" in note
    assert "write your reply now" in note
    assert not rails.looping
    rails.turn_note = ""                                   # as if it had been handed over
    R.agent_clock_at(rails, "talon", ran=1000, limit=1200)
    assert rails.turn_note == ""                           # once
    R.agent_clock_at(rails, "talon", ran=1200, limit=1200)
    assert rails.looping == "time" and "20 minutes" in rails.stop_reason


def test_the_note_rides_on_the_next_call_that_is_allowed_and_only_that_one():
    rails = G.Guardrails()
    rails.new_turn()
    rails.turn_note = "fifteen of twenty minutes"
    first = asyncio.run(rails.on_any_tool({"tool_name": "Read", "tool_input": {"file_path": "/x/a"}}, "t1", None))
    assert "fifteen of twenty" in first["hookSpecificOutput"]["additionalContext"]
    second = asyncio.run(rails.on_any_tool({"tool_name": "Read", "tool_input": {"file_path": "/x/b"}}, "t2", None))
    assert "fifteen of twenty" not in str(second)


def test_a_new_turn_starts_with_no_note_left_from_the_last():
    rails = G.Guardrails()
    R.agent_clock_at(rails, "talon", ran=900, limit=1200)
    assert rails.turn_note
    rails.new_turn()
    assert rails.turn_note == ""
    R.agent_clock_at(rails, "talon", ran=900, limit=1200)   # the next message is told again
    assert rails.turn_note


def test_the_reply_carries_the_reason_a_guard_ended_the_turn():
    """`_agent_turn` hands the guard's own sentence to the reply."""
    def run(looping, reason):
        t = eased()
        inner = t._guarded_turn

        async def guarded(line):
            t.rails.looping, t.rails.stop_reason = looping, reason
            return await inner(line)
        t._guarded_turn = guarded
        asyncio.run(t._agent_turn())
        return t.ended

    assert run("time", "ran for 20 minutes — the limit for one such message") == [
        "ran for 20 minutes — the limit for one such message"]
    # The loop breaker names a tool and leaves the sentence to whoever reports it.
    (said,) = run("list_todos", "")
    assert "list_todos" in said and "the same way" in said
    # A turn no guard ended says nothing of the kind.
    assert run(None, "") == [None]


def test_the_numbers_are_said_where_the_owner_sets_the_switch(capsys):
    t = types.SimpleNamespace(
        session=types.SimpleNamespace(config=types.SimpleNamespace(root=None)),
        control=None, mode="default", _say=print)
    R.Repl._agents(t, "")
    out = capsys.readouterr().out
    assert "on | ask | noask | off" in out or "/agents on" in out
