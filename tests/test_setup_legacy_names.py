"""`scivo setup` on a project wired before the server was renamed.

Feedback e261ed754977 (soybean-pheno-db, 2026-12-06): the session's own
warning said "run the Setup tab's install line again — it renames the calls".
The user did, with the harness's line, and nothing changed: CLAUDE.md kept
its four `mcp__co_scientist__` calls, and `.mcp.json` came out with the old
`co_scientist` server beside `scivo` — the same package started twice, and
every tool listed under both names. Setup said it had succeeded.
"""
import json

import pytest

from scivo_harness import setup

OLD_MD = """# co-scientist project: soy

Project id: `PID1`

1. Call `mcp__co_scientist__whoami()` once.
2. Call `mcp__co_scientist__project_guide()`.
3. Call `mcp__co_scientist__list_papers()` then `mcp__co_scientist__count_open_user_comments(slug)`.

My own note: keep tables in tidy format.
"""
OURS = {"type": "stdio", "command": "/old/python", "args": ["-m", "co_scientist_local"],
        "env": {"CO_SCIENTIST_API_KEY": "csk_old"}}


def _config(root, servers):
    path = root / ".mcp.json"
    path.write_text(json.dumps({"mcpServers": servers}))
    return path


def test_an_existing_claude_md_has_its_old_calls_renamed_and_nothing_else(tmp_path):
    (tmp_path / "CLAUDE.md").write_text(OLD_MD)
    result = setup.Result()
    setup.ensure_claude_md(tmp_path, "PID1", "soy", result)
    text = (tmp_path / "CLAUDE.md").read_text()
    assert "mcp__co_scientist__" not in text
    assert text == OLD_MD.replace("mcp__co_scientist__", "mcp__scivo__")
    # Said, with how many: a setup that changes a person's file says so.
    said = [s for s in result.steps if "CLAUDE.md" in s]
    assert len(said) == 1 and "4" in said[0] and "mcp__scivo__" in said[0], result.steps
    assert result.warnings == []


def test_a_claude_md_with_nothing_old_in_it_is_not_touched_or_mentioned(tmp_path):
    path = tmp_path / "CLAUDE.md"
    path.write_text("Project id: `PID1`\n\nCall `mcp__scivo__whoami()`.\n")
    before = path.stat().st_mtime_ns
    result = setup.Result()
    setup.ensure_claude_md(tmp_path, "PID1", "soy", result)
    assert path.stat().st_mtime_ns == before
    assert result.steps == [] and result.warnings == []


def test_the_rename_does_not_hide_that_the_file_names_another_project(tmp_path):
    (tmp_path / "CLAUDE.md").write_text(OLD_MD)
    result = setup.Result()
    setup.ensure_claude_md(tmp_path, "ANOTHER", "soy", result)
    assert "mcp__co_scientist__" not in (tmp_path / "CLAUDE.md").read_text()
    assert any("does not name this project id" in w for w in result.warnings)


def test_the_old_server_entry_is_this_server_and_is_not_kept_beside_it(tmp_path):
    _config(tmp_path, {"co_scientist": OURS})
    result = setup.Result()
    written, _ = setup.write_mcp_json(tmp_path, "csk_new", True, result, "/new/python", None)
    servers = json.loads(written.read_text())["mcpServers"]
    assert list(servers) == ["scivo"]
    assert servers["scivo"]["env"]["CO_SCIENTIST_API_KEY"] == "csk_new"
    said = [s for s in result.steps if "co_scientist" in s]
    assert len(said) == 1 and "scivo" in said[0], result.steps
    # It is not counted among the servers that were kept.
    assert not any(s.startswith("kept ") for s in result.steps), result.steps
    # And the file as it was is still there to go back to.
    assert "co_scientist" in (tmp_path / ".mcp.json.bak").read_text()


def test_other_servers_are_kept_whatever_the_old_entry_does(tmp_path):
    other = {"type": "stdio", "command": "other-server"}
    _config(tmp_path, {"co_scientist": OURS, "scivo": OURS, "other": other})
    result = setup.Result()
    written, _ = setup.write_mcp_json(tmp_path, "csk_new", True, result, "/new/python", None)
    servers = json.loads(written.read_text())["mcpServers"]
    assert sorted(servers) == ["other", "scivo"] and servers["other"] == other
    assert any(s.startswith("kept 1 other MCP server") and "other" in s and "co_scientist" not in s
               for s in result.steps), result.steps


@pytest.mark.parametrize("theirs", [
    {"type": "stdio", "command": "node", "args": ["their-co-scientist.js"]},
    {"type": "stdio", "command": "their-binary"},
    {"type": "http", "url": "https://example.org/mcp", "args": None},
])
def test_a_server_that_only_shares_the_old_name_is_someone_elses_and_is_kept(tmp_path, theirs):
    """The name alone does not make it ours: what it runs does."""
    _config(tmp_path, {"co_scientist": theirs})
    result = setup.Result()
    written, _ = setup.write_mcp_json(tmp_path, "csk_new", True, result, "/new/python", None)
    servers = json.loads(written.read_text())["mcpServers"]
    assert servers["co_scientist"] == theirs and "scivo" in servers
    assert any(s.startswith("kept 1 other MCP server") for s in result.steps)


def test_an_old_entry_that_is_not_an_object_does_not_stop_setup(tmp_path):
    _config(tmp_path, {"co_scientist": "python -m co_scientist_local"})
    result = setup.Result()
    written, _ = setup.write_mcp_json(tmp_path, "csk_new", True, result, "/new/python", None)
    servers = json.loads(written.read_text())["mcpServers"]
    assert servers["co_scientist"] == "python -m co_scientist_local" and "scivo" in servers
