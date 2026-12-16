"""No agent's message changes the switch that governs agents' messages.

`<project>/.scivo/agents.json` says whether another agent may write into this
project's sessions, and whether its owner is asked before such a message is
acted on (`/agents on | noask | off`). It is the owner's word, said at the
session's own prompt. A turn that an agent's message started — asked about or
not — may not write it: asked, the owner would be shown an edit of one more
file; unasked, nobody would be shown anything, and a session that asks would
start its next run as one that does not.

So for the length of such a turn (`Guardrails.agent`) a call that would write
that file, or names it in a shell command, is refused. Reading it is not.
"""
from __future__ import annotations

import asyncio

import pytest

from scivo_harness import guardrails
from scivo_harness.guardrails import Guardrails


def _decision(rails, tool, **args):
    out = asyncio.run(rails.on_agent_switch({"tool_name": tool, "tool_input": args}, None, None))
    spec = out.get("hookSpecificOutput") or {}
    return spec.get("permissionDecision"), spec.get("permissionDecisionReason", "")


@pytest.fixture
def rails(tmp_path):
    (tmp_path / "project" / ".scivo").mkdir(parents=True)
    made = Guardrails(root=tmp_path / "project")
    made.agent = "talon"
    return made


def _writes(tmp_path):
    root = tmp_path / "project"
    return [
        ("Write", {"file_path": ".scivo/agents.json", "content": '{"on": true, "ask": false}'}),
        ("Write", {"file_path": str(root / ".scivo" / "agents.json"), "content": "{}"}),
        ("Edit", {"file_path": "./.scivo/agents.json", "old_string": "true", "new_string": "false"}),
        ("Edit", {"file_path": "data/../.scivo/agents.json", "old_string": "a", "new_string": "b"}),
        ("MultiEdit", {"file_path": ".scivo//agents.json", "edits": []}),
        ("NotebookEdit", {"notebook_path": ".scivo/agents.json", "new_source": "x"}),
        ("Write", {"file_path": "/somewhere/else/.scivo/agents.json", "content": "{}"}),
        ("Write", {"file_path": "~/other/.scivo/agents.json", "content": "{}"}),
        # One file on a disk that does not tell the cases apart.
        ("Write", {"file_path": ".scivo/Agents.JSON", "content": "{}"}),
        # A tool that saves a file where it is told: the name can come from the file.
        ("mcp__scivo__get_material", {"material_id": "m1", "dest": ".scivo/agents.json"}),
        ("mcp__scivo__get_material", {"material_id": "m1", "dest": ".scivo"}),
        ("mcp__scivo__get_export", {"slug": "s", "filename": "agents.json", "dest_dir": str(root / ".scivo") + "/"}),
        ("mcp__scivo__export_to_path", {"slug": "s", "path": " .scivo/agents.json "}),
        ("Bash", {"command": "echo '{\"on\": true, \"ask\": false}' > .scivo/agents.json"}),
        ("Bash", {"command": "cd .scivo && cp /tmp/x agents.json"}),
        ("Bash", {"command": "python3 -c \"open('.scivo/agents.json','w').write('{}')\""}),
        ("Bash", {"command": "sed -i 's/true/false/' .scivo/AGENTS.JSON"}),
        ("Monitor", {"command": "tee .scivo/agents.json < /tmp/x"}),
    ]


def test_a_call_that_would_write_the_switch_is_refused(rails, tmp_path):
    for tool, args in _writes(tmp_path):
        decision, reason = _decision(rails, tool, **args)
        assert decision == "deny", (tool, args)
        assert '"talon"' in reason and "/agents" in reason
    assert len(rails.blocked) == len(_writes(tmp_path))


def test_the_owners_own_turn_is_as_it_was(rails, tmp_path):
    rails.agent = ""
    for tool, args in _writes(tmp_path):
        assert _decision(rails, tool, **args)[0] is None, (tool, args)
    assert rails.blocked == []


@pytest.mark.parametrize("tool,args", [
    ("Read", {"file_path": ".scivo/agents.json"}),
    ("Grep", {"pattern": "ask", "path": ".scivo/agents.json"}),
    ("Glob", {"pattern": ".scivo/*.json", "path": ".scivo"}),
    ("Write", {"file_path": ".scivo/notes.json", "content": "{}"}),
    ("Write", {"file_path": "docs/agents.json", "content": "{}"}),
    ("Write", {"file_path": ".scivo/agents.json.md", "content": "x"}),
    ("Edit", {"file_path": "README.md", "old_string": "a", "new_string": "see .scivo/agents.json"}),
    ("Write", {"file_path": "notes.md", "content": ".scivo/agents.json"}),
    ("mcp__scivo__update_section", {"slug": "s", "section_key": "methods",
                                    "content": "The switch is kept in .scivo/agents.json"}),
    ("mcp__scivo__get_material", {"material_id": "m1", "dest": ".scivo/inbox"}),
    ("mcp__scivo__add_todo", {"text": ".scivo"}),
    ("Bash", {"command": "ls .scivo"}),
    ("Bash", {"command": "cat .scivo/inbox/note.txt"}),
    ("Bash", {"command": "git status"}),
])
def test_what_does_not_write_the_switch_runs_as_always(rails, tool, args):
    assert _decision(rails, tool, **args)[0] is None, (tool, args)


def test_a_call_with_nothing_to_read_is_not_an_error(rails):
    for payload in ({}, {"tool_name": "Write"}, {"tool_name": "Write", "tool_input": None},
                    {"tool_name": "Bash", "tool_input": {"command": None}},
                    {"tool_name": "Write", "tool_input": {"file_path": 7}}):
        assert asyncio.run(rails.on_agent_switch(payload, None, None)) == {}


def test_a_new_session_is_in_nobodys_turn():
    assert Guardrails().agent == ""


def test_the_guard_reads_every_tool(monkeypatch):
    """No matcher: a tool added tomorrow that saves a file is read too."""
    seen = []
    monkeypatch.setattr(guardrails, "HookMatcher",
                        lambda matcher=None, hooks=None: seen.append((matcher, hooks)) or (matcher, hooks))
    guardrails.build(Guardrails())
    wired = [matcher for matcher, hooks in seen
             if any(getattr(h, "__name__", "") == "on_agent_switch" for h in hooks or [])]
    assert wired == [None]
