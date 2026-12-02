"""The briefing tells the model what the server said, including the notes."""
from __future__ import annotations

from scivo_harness import preflight, sessions


def test_the_briefing_carries_the_key_scope_and_install_notes():
    brief = preflight.Briefing()
    brief.identity = {"project_id": "p", "guide_version": "g",
                      "key_scope": "account", "key_scope_note": "reaches the whole account",
                      "install_note": "runs its own copy, nothing to restore"}
    text = preflight.to_markdown(brief)
    assert "reaches the whole account" in text
    assert "nothing to restore" in text


def test_transcript_discovery_honours_the_relocated_config_dir(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"; proj = cfg / "projects" / "-home-u-works-x"; proj.mkdir(parents=True)
    (proj / "abc123.jsonl").write_text("{}\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    assert sessions.transcript_path("abc123") == proj / "abc123.jsonl"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.setenv("HOME", str(tmp_path / "nohome"))
    assert sessions.transcript_path("abc123") is None


# ── questions on study documents ────────────────────────────────────────────
# A question a reader left on a study is the one kind of waiting work that
# lives nowhere near a paper, so nothing else in this briefing would show it
# (user, 2026-10-29). Split by who asked: a reader's question waits on this
# session, the session's own waits on the reader.

def test_a_readers_question_reaches_the_briefing():
    from scivo_harness.preflight import Briefing, to_markdown
    brief = Briefing(identity={"project_id": "p", "project_name": "P"})
    brief.study_questions = {"from_reader": 2, "from_agent": 0, "total": 2}
    out = to_markdown(brief)
    assert "## Questions on study documents" in out
    assert "2 question(s) a reader left on a study" in out
    assert "answer_study_question" in out
    assert "changed_study" in out


def test_the_sessions_own_question_is_not_handed_back_to_it_to_answer():
    from scivo_harness.preflight import Briefing, to_markdown
    brief = Briefing(identity={"project_id": "p"})
    brief.study_questions = {"from_reader": 0, "from_agent": 1, "total": 1}
    out = to_markdown(brief)
    assert "left for the\nreader" in out or "left for the reader" in out
    assert "do not answer your own" in out


def test_no_heading_when_nothing_is_waiting():
    """A "0 questions" heading on every project trains the reader past the one
    session it matters."""
    from scivo_harness.preflight import Briefing, to_markdown
    brief = Briefing(identity={"project_id": "p"})
    brief.study_questions = {"from_reader": 0, "from_agent": 0, "total": 0}
    assert "Questions on study documents" not in to_markdown(brief)
    brief.study_questions = {}
    assert "Questions on study documents" not in to_markdown(brief)


# ── a list that is cut says so ──────────────────────────────────────────────
# The briefing tells the model not to repeat the session-start calls, so a
# list cut in silence is a list it believes it has read whole. Thirty
# decisions came through as twelve, with "re-opening one of these is the most
# expensive thing you can do" under them (review 2026-11-10).

def _section(markdown: str, heading: str) -> str:
    return markdown.split(heading, 1)[1].split("\n## ", 1)[0]


def test_decisions_beyond_the_ones_shown_are_counted_and_pointed_at():
    brief = preflight.Briefing(identity={"project_id": "p"})
    brief.decisions = [{"text": f"settled {i}"} for i in range(30)]
    section = _section(preflight.to_markdown(brief), "## Decisions already settled")
    assert section.count("- settled ") == preflight.DECISIONS_SHOWN
    assert f"{30 - preflight.DECISIONS_SHOWN} older decision(s) NOT shown" in section
    assert "`list_decisions()`" in section


def test_todos_beyond_the_ones_shown_are_counted_and_pointed_at():
    brief = preflight.Briefing(identity={"project_id": "p"})
    brief.todos = [{"text": f"do {i}", "status": "open"} for i in range(40)]
    section = _section(preflight.to_markdown(brief), "## Open to-dos")
    assert section.count("] do ") == preflight.TODOS_SHOWN
    assert f"{40 - preflight.TODOS_SHOWN} more open to-do(s)" in section
    assert "`list_todos()`" in section


def test_a_list_that_fits_claims_nothing_is_missing():
    """The other direction. A note that appears on every briefing is one the
    reader learns to skip, on the one project where it is true."""
    brief = preflight.Briefing(identity={"project_id": "p"})
    brief.decisions = [{"text": f"settled {i}"} for i in range(preflight.DECISIONS_SHOWN)]
    brief.todos = [{"text": f"do {i}", "status": "open"} for i in range(preflight.TODOS_SHOWN)]
    markdown = preflight.to_markdown(brief)
    assert "NOT shown" not in markdown and "not shown" not in markdown


# ── what the briefing repeats, and what it carries for nobody ───────────────
# Measured 2026-11-11 on a real project: one 1.2 KB to-do text three times
# (once under each of two papers as a raw record, once in the to-do list), and
# 6 KB of notes for thirteen servers on a project bound to none of them.

PROMISE = {"name": "open_promises", "label": "Work promised in a to-do and still open",
           "kind": "promise", "ok": False, "stale": [{"text": "x" * 900}],
           "message": "1 to-do(s) open for 3+ days — measure max RSS. Nothing has run since."}


def _two_papers(violations_a, violations_b):
    from scivo_harness.preflight import Briefing, PaperBrief
    brief = Briefing(identity={"project_id": "p"})
    brief.papers = [PaperBrief(slug="a", requirement_violations=violations_a),
                    PaperBrief(slug="b", requirement_violations=violations_b)]
    return brief


def test_a_project_wide_violation_is_written_out_once():
    out = preflight.to_markdown(_two_papers([PROMISE], [PROMISE]))
    assert out.count("measure max RSS") == 1
    assert "the same as under `a`" in out
    # The record behind it is not dumped: the sentence is what the model needs.
    assert "xxxxxxxx" not in out and "'kind'" not in out


def test_a_violation_of_one_paper_is_not_mistaken_for_the_other_papers():
    over = lambda n: {"name": "abstract_words", "label": "Abstract length",  # noqa: E731
                      "message": f"abstract {n}/150 words"}
    out = preflight.to_markdown(_two_papers([over(178)], [over(201)]))
    assert "abstract 178/150 words" in out and "abstract 201/150 words" in out
    assert "the same as under" not in out


def test_a_violation_in_a_shape_nobody_planned_for_is_still_shown():
    out = preflight.to_markdown(_two_papers(["figures 9/6"], [{"limit": 6, "actual": 9}]))
    assert "figures 9/6" in out
    assert "'actual': 9" in out


def _servers(bound):
    from scivo_harness.preflight import Briefing
    brief = Briefing(identity={"project_id": "p"})
    brief.servers = [
        {"alias": "here", "host": "h1", "cores": 8, "notes": "port 2244.\n" + "shared machine. " * 30},
        {"alias": "there", "host": "h2", "cores": 64, "notes": "EBI egress 43 B/s — do not download here.\n" + "more. " * 100},
    ]
    brief.bound_servers = bound
    return brief


def test_a_server_this_project_does_not_use_shows_the_first_line_of_its_notes():
    out = preflight.to_markdown(_servers({"here"}))
    assert "shared machine. shared machine." in out            # bound: the notes
    assert "EBI egress 43 B/s — do not download here." in out  # elsewhere: the first line
    assert "more. more." not in out
    assert "chars total" in out and "get_server(alias)" in out
    assert "on 1 of these 2" in out


def test_a_dataset_on_a_server_counts_as_using_it():
    brief = _servers(set())
    brief.datasets = [{"name": "d", "server_alias": "there", "path": "/x"}]
    assert "more. more." in preflight.to_markdown(brief)


def test_bindings_that_could_not_be_read_hide_nothing():
    """Unknown is not "none": every note is shown, as before."""
    out = preflight.to_markdown(_servers(None))
    assert "shared machine. shared machine." in out and "more. more." in out
    assert "get_server(alias)" not in out


def test_a_long_todo_is_cut_and_says_where_the_rest_is():
    from scivo_harness.preflight import Briefing, TODO_BUDGET, to_markdown
    brief = Briefing(identity={"project_id": "p"})
    brief.todos = [{"status": "open", "text": "Review findings. " + "detail " * 400},
                   {"status": "open", "text": "measure max RSS"}]
    out = to_markdown(brief)
    assert "Review findings." in out and "measure max RSS" in out
    assert out.count("detail") < TODO_BUDGET // 7 + 2
    assert "chars — `list_todos()` for the rest" in out
    assert out.count("list_todos()") == 1          # the short one claims nothing is missing


# ── what this machine cannot do, said before the work starts ────────────────

PANDOC = {"what": "pandoc", "group": "export (export_to_path)", "needed": "required",
          "why": "every .docx/.pdf/.tex export of a paper",
          "install": "sudo apt install -y pandoc"}
RSYNC = {"what": "rsync", "group": "remote jobs (submit_remote_job)", "needed": "recommended",
         "why": "copying a script between machines", "install": "sudo apt install -y rsync"}
FONT = {"what": "a Korean font", "group": "presentations", "needed": "required",
        "why": "NOT CHECKED: fc-list is not on PATH", "install": "sudo apt install -y fonts-noto-cjk"}


def _briefing(machine):
    from scivo_harness.preflight import Briefing
    identity = {"project_id": "p", "guide_version": "g"}
    if machine is not ...:
        identity["machine"] = machine
    return Briefing(identity=identity)


def test_a_missing_program_is_in_the_briefing_with_its_install_line():
    from scivo_harness.preflight import to_markdown
    said = to_markdown(_briefing({"checked": 8, "missing": [PANDOC, RSYNC], "unknown": [FONT]}))
    assert "## This machine" in said
    assert "**pandoc** — required for export (export_to_path)" in said
    assert "`sudo apt install -y pandoc`" in said and "**rsync** — recommended" in said
    assert "_could not be checked:_ a Korean font" in said
    assert "You cannot install system packages" in said
    assert said.index("## This machine") < said.index("## Project memory")


def test_a_machine_with_everything_adds_nothing():
    from scivo_harness.preflight import to_markdown
    assert "## This machine" not in to_markdown(_briefing({"checked": 8, "missing": [], "unknown": []}))


def test_an_mcp_too_old_to_say_is_not_reported_as_complete_or_as_broken():
    from scivo_harness.preflight import machine_missing, to_markdown
    assert "## This machine" not in to_markdown(_briefing(...))
    assert machine_missing({}) == ([], [], "")


def test_a_check_that_did_not_run_is_said_not_passed_over():
    from scivo_harness.preflight import to_markdown
    said = to_markdown(_briefing({"checked": 0, "missing": None, "error": "RuntimeError: boom"}))
    assert "## This machine" in said and "could not check" in said and "boom" in said
    assert "is not known" in said


def test_the_banner_tells_the_person_what_to_install():
    import re
    from scivo_harness import ui
    lines = ui.attention(_briefing({"checked": 8, "missing": [PANDOC, RSYNC], "unknown": []}))
    text = re.sub(r"\x1b\[[0-9;]*m", "", "\n".join(lines))
    assert "pandoc is not on this machine" in text and "sudo apt install -y pandoc" in text
    assert "rsync" not in text                      # recommended: in the briefing, not the banner
    failed = ui.attention(_briefing({"checked": 0, "missing": None, "error": "boom"}))
    assert any("could not check this machine" in line for line in failed)



# ── a context file that still calls the server's old tools ───────────────────

def test_a_stale_context_file_reaches_the_model_and_the_person():
    """A harness session runs no session-start hook, and its own briefing
    replaces the protocol in CLAUDE.md — but the file is still loaded, still
    says "call mcp__co_…__whoami()", and nothing here said it was out of date
    (co-scientists-web feedback e76efd026a3b). whoami carries the line."""
    from scivo_harness import ui
    from scivo_harness.preflight import Briefing, to_markdown
    line = "/w/aivo/CLAUDE.md (4 calls) still names the server's old tools"
    brief = Briefing(identity={"project_id": "p", "project_name": "P", "context_warning": line})
    assert f"**Context file out of date — tell the user:** {line}" in to_markdown(brief)
    assert any(line in row for row in ui.attention(brief))
    quiet = Briefing(identity={"project_id": "p", "project_name": "P"})
    assert "Context file out of date" not in to_markdown(quiet)
    assert not any("old tools" in row for row in ui.attention(quiet))


# ── the pipelines a session starts out knowing about ─────────────────────────
# 2026-11-26: 31 pipelines registered, and across 40 session logs a pipeline
# tool was called in 3 of 628 turns — each time because the user had said the
# word. Of 95 turns that launched a job, none looked first.

PIPES = "## Pipelines"


def _with_pipelines(index):
    identity = {"project_id": "p", "guide_version": "g"}
    if index is not ...:
        identity["pipelines"] = index
    return preflight.to_markdown(preflight.Briefing(identity=identity))


def test_registered_pipelines_are_in_the_briefing_one_line_each():
    text = _with_pipelines({"count": 3, "also_registered": [], "pipelines": [
        {"name": "rnaseq", "for": "Bulk RNA-seq to TPM.", "latest_version": "3.14.0", "used_here": "2026-11-20T00:00:00Z"},
        {"name": "sanger-id", "for": "Sanger reads to a species call.", "latest_version": "2.2.0", "used_here": None},
        {"name": "draft", "for": "", "latest_version": None, "used_here": None}]})
    section = _section(text, PIPES)
    assert "- `rnaseq` — Bulk RNA-seq to TPM. · v3.14.0 · run in this project" in section
    assert "- `sanger-id` — Sanger reads to a species call. · v2.2.0\n" in section + "\n"
    assert "- `draft` — (no description) · no version registered" in section
    # … with what to do about them, since a list alone is a list
    assert "`get_pipeline(name)`" in section and "`pipeline=name`" in section


def test_the_pipelines_section_comes_before_the_todos_and_is_always_there():
    brief = preflight.Briefing(identity={"project_id": "p", "guide_version": "g",
                                         "pipelines": {"count": 0, "pipelines": [], "also_registered": []}})
    brief.todos = [{"text": "something", "status": "open"}]
    text = preflight.to_markdown(brief)
    assert text.index(PIPES) < text.index("## Open to-dos")
    assert "_none registered._" in _section(text, PIPES)


def test_pipelines_past_the_ones_spelled_out_are_still_named():
    text = _with_pipelines({"count": 3, "pipelines": [{"name": "a", "for": "does a", "latest_version": "1", "used_here": None}],
                            "also_registered": ["b", "c"]})
    assert "- also registered: `b`, `c`" in _section(text, PIPES)


def test_none_registered_unreadable_and_not_reported_do_not_read_alike():
    none = _section(_with_pipelines({"count": 0, "pipelines": [], "also_registered": []}), PIPES)
    unread = _section(_with_pipelines({"count": None, "error": "could not read the registry: boom"}), PIPES)
    old = _section(_with_pipelines(...), PIPES)
    assert "_none registered._" in none
    assert "could not be read" in unread and "boom" in unread and "none registered" not in unread
    assert "predates the index" in old and "`list_pipelines()`" in old
    assert len({none, unread, old}) == 3


def test_a_long_description_does_not_take_the_briefing_over():
    text = _with_pipelines({"count": 1, "also_registered": [], "pipelines": [
        {"name": "a", "for": "x" * 2000, "latest_version": "1", "used_here": None}]})
    line = next(l for l in _section(text, PIPES).splitlines() if l.startswith("- `a`"))
    assert len(line) < 260


# ─── entries that are switched off, and entries that are one machine ─────────
# Feedback 877d7bf59165 (2026-12-02): a session told its user that node3 "is
# not registered" because the registry in its briefing did not list it. It was
# registered and switched off, and the list is of switched-on entries only.
# "Not there" and "switched off" looked the same.

def _registry(rows):
    brief = preflight.Briefing(identity={"project_id": "p"})
    brief.servers = [r for r in rows if r.get("active", True)]
    brief.servers_off = [r["alias"] for r in rows if not r.get("active", True)]
    brief.bound_servers = None
    return preflight.to_markdown(brief)


def test_the_briefing_names_the_entries_that_are_switched_off():
    out = _registry([{"alias": "a", "host": "10.0.0.1", "cores": 8},
                     {"alias": "node3", "host": "node3", "active": False},
                     {"alias": "gm-setup", "host": "1.2.3.4", "active": False}])
    line = next(l for l in out.splitlines() if "switched off" in l)
    assert "`node3`" in line and "`gm-setup`" in line and "`a`" not in line
    assert "update_server" in line and "active=True" in line
    assert "- `node3`" not in out                       # not listed as a machine to use


def test_no_line_about_switched_off_entries_when_there_are_none():
    assert "switched off" not in _registry([{"alias": "a", "host": "10.0.0.1", "cores": 8}])


def test_only_switched_off_entries_is_not_an_empty_registry():
    out = _registry([{"alias": "node3", "host": "node3", "active": False}])
    assert "no servers registered" not in out and "`node3`" in out


def test_rows_that_are_one_machine_say_so():
    out = _registry([{"alias": "deevo-219", "host": "deevo-219", "cores": 24, "gpus": 1,
                      "also_registered_as": ["deevo219"]},
                     {"alias": "deevo219", "host": "203.255.11.219", "cores": 24, "gpus": 0,
                      "also_registered_as": ["deevo-219"]}])
    row = next(l for l in out.splitlines() if l.startswith("- `deevo219`"))
    assert "same machine as `deevo-219`" in row
    assert "get_server" in out and "disagree" in out


class _RegistryClient:
    """The MCP as far as the survey needs it: every call answers empty, and
    `list_servers` answers the way the real one does for its argument."""
    ROWS = [{"alias": "a", "host": "10.0.0.1", "cores": 8, "active": True},
            {"alias": "node3", "host": "node3", "cores": 40, "active": False}]

    def __init__(self):
        self.calls = []

    async def call(self, name, **arguments):
        from scivo_harness.scivo_mcp import ToolOutcome
        self.calls.append((name, arguments))
        if name == "whoami":
            return ToolOutcome(True, items=[{"project_id": "p", "project_name": "P"}])
        if name == "list_servers":
            rows = self.ROWS if arguments.get("active_only") is False else [r for r in self.ROWS if r["active"]]
            return ToolOutcome(True, items=rows)
        return ToolOutcome(True, items=[])


def test_the_survey_asks_for_every_entry_and_keeps_the_two_kinds_apart():
    import asyncio, types
    client = _RegistryClient()
    brief = asyncio.run(preflight.gather(client, types.SimpleNamespace(expected_project_id="p")))
    assert ("list_servers", {"active_only": False}) in client.calls
    assert [s["alias"] for s in brief.servers] == ["a"]
    assert brief.servers_off == ["node3"]
    out = preflight.to_markdown(brief)
    assert "- `a` 10.0.0.1" in out and "- `node3`" not in out and "switched off" in out
