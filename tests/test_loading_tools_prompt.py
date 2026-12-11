"""A session is told to load its tools in groups.

Most scivo tools are named to a Claude model and not loaded; `ToolSearch`
loads one by name, and each search is a whole call that re-reads the
conversation. Counted over one research session (2026-12-12): 88 searches, 34
of them for a single tool, 8% of what the session used — and of the 178 times
a tool was asked for again, 175 came after a compaction, which drops every
loaded tool. Loading the most-called tools from the start was measured too,
and costs more than it saves (their definitions are read on every call, and a
search disappears only when every tool it names is among them).
"""
from __future__ import annotations

from dataclasses import replace

from scivo_harness import preflight, prompt, toolsets

NAMES = ["whoami", "get_section", "update_section", "replace_in_section", "add_todo"]
BRIEF = preflight.Briefing(identity={"project_id": "p"})


def test_a_claude_session_is_told_to_name_them_together():
    text = prompt.build(BRIEF, toolsets.plan(NAMES, profile="full"), guide="# guide")
    assert "## Loading tools" in text
    note = text.split("## Loading tools", 1)[1].split("\n---\n", 1)[0]
    assert "select:" in note and "one query" in note
    # Why, so the rule can be weighed and not just obeyed.
    assert "re-reads" in note and "summar" in note


def test_a_local_model_is_not_told_about_a_tool_it_does_not_have():
    """It gets every tool it has in full, and no ToolSearch."""
    lean = replace(toolsets.plan(NAMES, profile="full"), lean=True)
    assert "ToolSearch" not in prompt.build(BRIEF, lean, guide=None)


def test_a_session_with_no_scivo_tools_has_nothing_to_load():
    none = toolsets.plan(NAMES, profile="none")
    assert not none.kept
    assert "## Loading tools" not in prompt.build(BRIEF, none, guide=None)


def test_it_sits_before_the_briefing_where_the_prompt_does_not_change():
    """The briefing differs every session; what is in front of it is read
    from the cache."""
    text = prompt.build(BRIEF, toolsets.plan(NAMES, profile="full"), guide="# guide")
    assert text.index("## Loading tools") < text.index(preflight.to_markdown(BRIEF)[:40])
