"""The briefing's memory: where it is cut is said, and what was moved to the
archive is listed one line an entry.

A briefing carries the first 6,000 characters of the memory and notes are
appended at the end, so on a long memory the part left out was the newest —
and the only sign of it was "[11688 chars total]" after the last word."""
from __future__ import annotations

import asyncio
import types

from scivo_harness import preflight
from scivo_harness.scivo_mcp import ToolOutcome


def _section(markdown: str) -> str:
    return markdown.split("## Project memory", 1)[1].split("\n## ", 1)[0]


def _brief(**fields) -> preflight.Briefing:
    return preflight.Briefing(identity={"project_id": "p"}, **fields)


def _entry(n: int, **more) -> dict:
    return {"id": f"2026-12-{n:02d}-abcdef12", "archived_at": f"2026-12-{n:02d}T00:00:00Z",
            "title": f"Title {n}", "summary": f"What entry {n} holds.", "chars": 1200, **more}


# ── the cut ─────────────────────────────────────────────────────────────────

def test_a_memory_that_fits_is_whole_and_nothing_is_said_about_a_cut():
    text = "a" * preflight.MEMORY_BUDGET
    section = _section(preflight.to_markdown(_brief(memory=text)))
    assert text in section
    assert "Cut here" not in section and "…" not in section


def test_a_longer_memory_says_where_it_was_cut_and_that_the_newest_is_missing():
    text = "a" * preflight.MEMORY_BUDGET + "NEWEST-NOTE"
    section = _section(preflight.to_markdown(_brief(memory=text)))
    assert "a" * preflight.MEMORY_BUDGET in section
    assert "NEWEST-NOTE" not in section
    assert "Cut here" in section
    assert "first 6,000 of 6,011 characters" in section
    assert "NEWEST" in section and "`get_project_memory()`" in section


def test_the_cut_points_at_the_archive_only_when_the_mcp_has_one():
    text = "a" * (preflight.MEMORY_BUDGET + 1)
    older = _section(preflight.to_markdown(_brief(memory=text)))
    assert "archive" not in older
    newer = _section(preflight.to_markdown(_brief(memory=text, memory_archive=[])))
    assert "`archive_project_memory`" in newer
    assert "show" in newer        # the user sees what would move before it does


def test_the_cut_is_where_the_mcp_says_a_briefing_ends():
    section = _section(preflight.to_markdown(_brief(memory="b" * 150, memory_budget=100)))
    assert "b" * 100 in section and "b" * 101 not in section
    assert "first 100 of 150 characters" in section


def test_an_empty_memory_still_says_it_is_empty():
    assert "_empty — nothing durable recorded yet._" in _section(preflight.to_markdown(_brief()))


def test_a_memory_of_blank_lines_is_empty_too():
    assert "_empty — nothing durable recorded yet._" in _section(preflight.to_markdown(_brief(memory=" \n\n ")))


# ── the archive index ───────────────────────────────────────────────────────

def test_archived_entries_are_listed_one_line_each():
    section = _section(preflight.to_markdown(_brief(memory="m", memory_archive=[_entry(2), _entry(1)])))
    assert "### Memory archive" in section and "(2)" in section
    assert "- `2026-12-02-abcdef12` **Title 2** — What entry 2 holds." in section
    assert "- `2026-12-01-abcdef12` **Title 1** — What entry 1 holds." in section
    assert section.index("Title 2") < section.index("Title 1")
    assert "`read_memory_archive(entry_id)`" in section


def test_no_archive_heading_when_nothing_was_archived_or_the_mcp_did_not_say():
    for archive in ([], None):
        assert "Memory archive" not in preflight.to_markdown(_brief(memory="m", memory_archive=archive))


def test_an_archive_is_listed_even_when_the_memory_is_empty():
    section = _section(preflight.to_markdown(_brief(memory_archive=[_entry(1)])))
    assert "Title 1" in section


def test_entries_beyond_the_ones_shown_are_counted_and_pointed_at():
    n = preflight.ARCHIVE_SHOWN + 4
    entries = [_entry(i % 28 + 1, title=f"T{i:03d}") for i in range(n)]
    section = _section(preflight.to_markdown(_brief(memory="m", memory_archive=entries)))
    assert section.count("\n- `2026-") == preflight.ARCHIVE_SHOWN
    assert f"T{preflight.ARCHIVE_SHOWN - 1:03d}" in section
    assert f"T{preflight.ARCHIVE_SHOWN:03d}" not in section
    assert "…and 4 older entries not shown" in section and "`list_memory_archive()`" in section
    assert f"({n})" in section


def test_one_entry_beyond_the_ones_shown_is_one_entry():
    entries = [_entry(i % 28 + 1) for i in range(preflight.ARCHIVE_SHOWN + 1)]
    section = _section(preflight.to_markdown(_brief(memory="m", memory_archive=entries)))
    assert "…and 1 older entry not shown" in section


def test_an_archive_that_fits_claims_nothing_is_missing():
    entries = [_entry(i % 28 + 1) for i in range(preflight.ARCHIVE_SHOWN)]
    section = _section(preflight.to_markdown(_brief(memory="m", memory_archive=entries)))
    assert "older" not in section and "list_memory_archive" not in section


def test_a_summary_longer_than_a_line_is_cut_and_says_so():
    long = _entry(1, summary="s" * 500)
    section = _section(preflight.to_markdown(_brief(memory="m", memory_archive=[long])))
    assert "s" * preflight.ARCHIVE_LINE in section and "s" * (preflight.ARCHIVE_LINE + 1) not in section
    assert "[500 chars total]" in section


def test_an_entry_in_a_shape_nobody_planned_for_is_still_listed():
    section = _section(preflight.to_markdown(_brief(memory="m", memory_archive=[{"id": "x"}, "odd"])))
    assert "- `x`" in section and "- `?`" in section


# ── what the survey reads from the MCP's reply ──────────────────────────────

class _Client:
    def __init__(self, memory):
        self.memory = memory

    async def call(self, name, **arguments):
        if name == "whoami":
            return ToolOutcome(True, items=[{"project_id": "p", "project_name": "P"}])
        if name == "get_project_memory":
            return ToolOutcome(True, items=[self.memory])
        return ToolOutcome(True, items=[])


def _gather(memory) -> preflight.Briefing:
    return asyncio.run(preflight.gather(_Client(memory), types.SimpleNamespace(expected_project_id="p")))


def test_the_survey_takes_the_archive_and_the_cut_from_the_reply():
    brief = _gather({"content": "notes", "briefing_chars": 4000, "archive": [_entry(1)]})
    assert brief.memory == "notes"
    assert brief.memory_budget == 4000
    assert brief.memory_archive == [_entry(1)]


def test_an_mcp_from_before_the_archive_leaves_both_as_they_were():
    brief = _gather({"content": "notes"})
    assert brief.memory_budget == preflight.MEMORY_BUDGET
    assert brief.memory_archive is None


def test_a_cut_that_is_not_a_positive_number_is_not_believed():
    for odd in (0, -5, "6000", None, True):
        assert _gather({"content": "n", "briefing_chars": odd}).memory_budget == preflight.MEMORY_BUDGET


def test_an_archive_that_is_not_a_list_is_not_reported_as_empty():
    assert _gather({"content": "n", "archive": "unreadable"}).memory_archive is None
