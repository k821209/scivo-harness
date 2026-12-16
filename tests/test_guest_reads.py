"""In a turn another agent started, reading outside the project is asked about.

`Read`, `Glob` and `Grep` are approved without a prompt (`session.
AUTO_APPROVED_HOST_TOOLS`), so they never reach the approver: in the owner's
own turn that is the point. In a turn started by a message from an agent on
the connector it is a way out — that agent holds a key to the project's
records, not to this machine, and the reply to its message goes back to it. A
question about `~/.ssh/config` would be answered with nobody asked.

So for the length of such a turn (`Guardrails.guest`) a read that leaves the
project, or one of a file that is named like a credential, is an ASK: the
owner is shown it, as for anything else in that turn. Inside the project it
runs as always.
"""
from __future__ import annotations

import asyncio

import pytest

from scivo_harness import guardrails
from scivo_harness.guardrails import Guardrails


def _decision(rails, tool, **args):
    out = asyncio.run(rails.on_guest_read({"tool_name": tool, "tool_input": args}, None, None))
    spec = out.get("hookSpecificOutput") or {}
    return spec.get("permissionDecision"), spec.get("permissionDecisionReason", "")


@pytest.fixture
def rails(tmp_path):
    (tmp_path / "project" / "data").mkdir(parents=True)
    (tmp_path / "renders").mkdir()
    made = Guardrails(root=tmp_path / "project", extra_roots=[str(tmp_path / "renders")])
    made.guest = "talon"
    return made


OUTSIDE = [("Read", {"file_path": "~/.ssh/config"}), ("Read", {"file_path": "/etc/passwd"}),
           ("Read", {"file_path": "../elsewhere/notes.md"}),
           ("Read", {"file_path": "data/../../escape.txt"}),
           ("Grep", {"pattern": "token", "path": "~"}), ("Grep", {"pattern": "x", "path": "/etc"}),
           ("Glob", {"pattern": "*.pem", "path": "/home"}),
           ("Glob", {"pattern": "/etc/**/*.conf"}), ("Glob", {"pattern": "~/.ssh/*"}),
           ("Glob", {"pattern": "../*/secrets*"})]


@pytest.mark.parametrize("tool,args", OUTSIDE)
def test_outside_the_project_is_asked_of_the_owner(rails, tool, args):
    decision, reason = _decision(rails, tool, **args)
    assert decision == "ask", (tool, args)
    assert '"talon"' in reason and "outside this project" in reason


@pytest.mark.parametrize("tool,args", OUTSIDE)
def test_the_owners_own_turn_is_as_it_was(rails, tool, args):
    rails.guest = ""
    assert _decision(rails, tool, **args)[0] is None, (tool, args)


def test_inside_the_project_is_read_as_always(rails, tmp_path):
    for tool, args in (("Read", {"file_path": "data/table.csv"}),
                       ("Read", {"file_path": str(tmp_path / "project" / "README.md")}),
                       ("Grep", {"pattern": "x"}), ("Grep", {"pattern": "x", "path": "data"}),
                       ("Glob", {"pattern": "**/*.py"}), ("Glob", {"pattern": "*.md", "path": "."}),
                       ("Read", {"file_path": str(tmp_path / "renders" / "a.png")})):
        assert _decision(rails, tool, **args)[0] is None, (tool, args)


def test_a_symlink_out_of_the_project_is_outside(rails, tmp_path):
    away = tmp_path / "away"
    away.mkdir()
    (tmp_path / "project" / "link").symlink_to(away)
    assert _decision(rails, "Read", file_path="link/notes.md")[0] == "ask"


@pytest.mark.parametrize("name", [".mcp.json", ".env", ".env.local", "deploy.pem", "server.key",
                                  "id_ed25519", "id_rsa.pub", ".netrc", "credentials.json",
                                  ".codex/config.toml", "config/secrets.yaml"])
def test_a_file_named_like_a_credential_is_asked_about_inside_too(rails, name):
    decision, reason = _decision(rails, "Read", file_path=name)
    assert decision == "ask", name
    assert "credential" in reason and '"talon"' in reason


def test_an_ordinary_name_that_contains_such_a_word_is_not(rails):
    for name in ("data/keynote.md", "environment.yml", "notes/secretary.txt", "src/tokenizer.py"):
        assert _decision(rails, "Read", file_path=name)[0] is None, name


def test_only_the_tools_that_read_files(rails):
    """The others reach the approver by themselves, or read no file."""
    for tool in ("Bash", "Write", "WebFetch", "mcp__scivo__get_manuscript"):
        assert _decision(rails, tool, file_path="/etc/passwd", path="/etc")[0] is None, tool


def test_a_path_that_cannot_be_placed_is_not_called_inside(rails):
    assert _decision(rails, "Read", file_path="\0bad")[0] == "ask"


def test_a_read_with_no_path_at_all_is_asked_about(rails):
    """`Read` with nothing to read is refused by the tool; what this must not
    do is call it inside the project on the strength of having seen nothing."""
    assert _decision(rails, "Read")[0] == "ask"
    assert _decision(rails, "Read", file_path=12)[0] == "ask"


def test_a_session_that_does_not_know_its_project_asks_for_every_read(tmp_path):
    """No root to compare with: nothing can be called inside."""
    bare = Guardrails()
    bare.guest = "talon"
    assert _decision(bare, "Read", file_path="README.md")[0] == "ask"
    assert _decision(bare, "Grep", pattern="x")[0] == "ask"


def test_it_is_held_not_refused_and_it_is_on_the_list(rails):
    decision, _ = _decision(rails, "Read", file_path="/etc/passwd")
    assert decision == "ask"
    assert any("agent" in line and "Read" in line for line in rails.blocked)


def test_every_tool_that_runs_unasked_and_reads_a_file_is_covered():
    """Derived, not listed twice: a host tool added to the unasked list is
    either one this guard reads or one named here as reading no local file."""
    from scivo_harness.session import AUTO_APPROVED_HOST_TOOLS

    reads_no_file = {"TodoWrite", "WebSearch", "WebFetch"}
    assert set(AUTO_APPROVED_HOST_TOOLS) - reads_no_file == set(guardrails.GUEST_READ_TOOLS)


def test_the_guard_is_wired_to_those_tools(monkeypatch):
    seen = []
    monkeypatch.setattr(guardrails, "HookMatcher",
                        lambda matcher=None, hooks=None: seen.append((matcher, hooks)) or (matcher, hooks))
    guardrails.build(Guardrails())
    wired = [matcher for matcher, hooks in seen
             if any(getattr(h, "__name__", "") == "on_guest_read" for h in hooks or [])]
    assert len(wired) == 1
    assert set(str(wired[0]).split("|")) == set(guardrails.GUEST_READ_TOOLS)
