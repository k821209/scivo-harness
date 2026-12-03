"""What the terminal shows while a session works — read as a person reads it.

The user, 2026-11-29, about a session driven from the web: "터미널에서 나오는
아웃풋이 좀 정리가 안되는것 같다. 여기서도 적당히 정리된 아웃풋이 나오는게
좋지 않을까?"

Read from that session's own terminal (its screen window, copied whole), not
from memory of what the code prints. In 250 tool calls:

- every foreground Bash call was followed by four lines saying its "task"
  completed and that nobody could tell whose it was — the CLI announces a
  task's start in a message this harness never read, so it had seen none of
  them start;
- the line for a call was the first 110 characters of the command, heredoc
  newlines and all, cut mid-word and wrapped — while the call's own one-line
  description, which the page shows, was not printed;
- "#244 done in 0.1s" followed every call, with a blank line before the next;
- a "working 3m41s · esc to stop" line was left behind above each notice;
- the automatic turn after a background task echoed the whole instruction
  written for the model at the prompt;
- "cache 3690486.5k read".
"""
from __future__ import annotations

import asyncio
import tempfile
import types
from pathlib import Path

from scivo_harness import repl as R
from scivo_harness import ui
from scivo_harness.repl import ANSI, AssistantMessage, Repl, StreamEvent, TextBlock, ToolUseBlock

SID = "a2d62845-99d9-4bca-9096-e53dbcec4d76"


class Page:
    active = True

    def __init__(self):
        self.statuses, self.tools, self.deltas = [], [], []

    def status(self, text, level="info"):
        self.statuses.append((level, text))

    def tool(self, name, detail):
        self.tools.append((name, detail))

    def delta(self, text):
        self.deltas.append(text)

    def end_assistant(self):
        pass

    def focus(self, **_k):
        pass


def _session(page=None):
    root = Path(tempfile.mkdtemp())
    rails = types.SimpleNamespace(note_refused=lambda *a: None)
    stub = types.SimpleNamespace(
        session=types.SimpleNamespace(config=types.SimpleNamespace(root=root), rails=rails),
        control=page, session_id=SID, notify_mode="ask", mode="default",
        _wake=asyncio.Event(), _wake_notes=[], _own_tasks=set(), _typed_ahead="",
        _streamed="", tool_calls=0, _tool_started={}, _tool_asked={}, _task_calls={},
        _compacting=False, said=[],
        _mark_output=lambda: None, _note_run_home=lambda *_a: None, _watch_runs=lambda: None,
    )
    stub._say = stub.said.append
    for name in ("_on_task_note", "_on_task_update", "_on_task_started", "_on_system", "_consume_wake",
                 "_wake_line", "_announce_wake", "_tasks_file", "_read_task_store", "_stored_task_ids",
                 "_write_task_store", "_remember_task", "_forget_task", "_task_ownership",
                 "_session_in_output", "_task_on_disk", "_hold_cli_wake", "_on_assistant",
                 "_on_stream", "_on_tool_result", "_tool_line"):
        setattr(stub, name, getattr(Repl, name).__get__(stub))
    return stub


def _tool(ident, name, **payload):
    block = ToolUseBlock()
    block.id, block.name, block.input = ident, name, payload
    message = AssistantMessage()
    message.content = [block]
    return message


def _result(ident, *, error=False, text="ok"):
    return types.SimpleNamespace(content=[types.SimpleNamespace(tool_use_id=ident, is_error=error, content=text)])


def _started(task, tool_use_id=None, description="Run the tests"):
    return types.SimpleNamespace(subtype="task_started", data={
        "task_id": task, "tool_use_id": tool_use_id, "description": description, "session_id": SID})


def _note(task, *, tool_use_id=None, status="completed", summary="Run the tests", output=""):
    return types.SimpleNamespace(task_id=task, status=status, summary=summary, session_id=SID,
                                 output_file=output, tool_use_id=tool_use_id)


def _text(seam, text):
    event = StreamEvent()
    event.event = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}
    seam._on_stream(event)


def _screen(capsys):
    return ANSI.sub("", capsys.readouterr().out)


# ── a foreground call's "task" ──────────────────────────────────────────────

def test_a_foreground_calls_own_task_says_nothing_in_the_terminal_or_on_the_page(capsys):
    page = Page()
    seam = _session(page)
    seam._on_assistant(_tool("toolu_1", "Bash", command="pytest -q", description="Run the tests"))
    seam._on_system(_started("btask1", "toolu_1"))
    capsys.readouterr()
    seam._on_task_note(_note("btask1", tool_use_id="toolu_1"))
    assert _screen(capsys) == ""
    assert page.statuses == []


def test_a_task_announced_as_started_is_this_sessions_own(capsys):
    seam = _session()
    seam._on_system(_started("btask2", None))
    assert seam._task_ownership("btask2", SID) == "own"


def test_a_notice_for_a_call_this_process_made_is_its_own_even_with_no_start_seen(capsys):
    # A resumed session, or a CLI that did not announce the start: the call
    # itself is something this process issued and is still waiting on.
    seam = _session(Page())
    seam._on_assistant(_tool("toolu_9", "Bash", command="make", description="Build"))
    capsys.readouterr()
    seam._on_task_note(_note("btask9", tool_use_id="toolu_9"))
    screen = _screen(capsys)
    assert "cannot tell whose" not in screen and screen == ""
    assert seam.control.statuses == []


def test_a_background_task_of_this_session_is_one_line_and_is_offered(capsys):
    page = Page()
    seam = _session(page)
    seam._on_assistant(_tool("toolu_2", "Bash", command="sleep 600", description="Wait", run_in_background=True))
    seam._on_system(_started("bg1", "toolu_2"))
    seam._on_tool_result(_result("toolu_2"))                     # the call returns at once
    capsys.readouterr()
    seam._on_task_note(_note("bg1", tool_use_id="toolu_2", summary='Background command "Wait" completed (exit code 0)',
                             output=f"/tmp/claude-1001/-x/{SID}/tasks/bg1.output"))
    lines = [l for l in _screen(capsys).splitlines() if l.strip()]
    assert len(lines) == 1 and "task bg1 completed" in lines[0] and "Wait" in lines[0]
    assert len(page.statuses) == 1 and "could not be determined" not in page.statuses[0][1]
    assert seam._wake_notes and "bg1" in seam._wake_notes[0]


def test_a_task_nobody_here_started_still_says_so(capsys):
    # The warning this replaces noise with is kept for the case it was written for.
    page = Page()
    seam = _session(page)
    seam._on_task_note(_note("ghost1"))
    screen = _screen(capsys)
    assert "cannot tell whose task ghost1" in screen
    assert "could not be determined" in page.statuses[0][1]
    assert seam._wake_notes == []


def test_the_end_of_a_task_is_not_said_twice(capsys):
    # The CLI sends an update AND a notice for one ending; both printed it.
    seam = _session()
    seam._on_system(_started("bg2", None))
    capsys.readouterr()
    seam._on_task_update(types.SimpleNamespace(task_id="bg2", patch={"status": "completed"}, session_id=SID))
    assert _screen(capsys) == ""
    seam._on_task_update(types.SimpleNamespace(task_id="bg2", patch={"status": "killed"}, session_id=SID))
    assert "task bg2 killed" in _screen(capsys)             # an ending no notice follows


def test_a_notice_wipes_the_waiting_line_before_it_prints(capsys, monkeypatch):
    wiped = []
    monkeypatch.setattr(ui, "clear_activity", lambda: wiped.append(len(capsys.readouterr().out)))
    seam = _session()
    seam._on_task_note(_note("ghost2"))
    assert wiped and wiped[0] == 0          # called, and before anything was printed


# ── the line for a call ─────────────────────────────────────────────────────

def test_a_bash_call_is_shown_by_what_it_is_for_then_the_command():
    line = R._preview("Bash", {"command": "cd ~/x && pytest -q 2>&1 | tail -3", "description": "Run the full suite"})
    assert line.startswith("Run the full suite") and "cd ~/x && pytest -q" in line
    assert line.index("Run the full suite") < line.index("cd ~/x")


def test_a_command_of_many_lines_is_one_line_and_says_there_is_more():
    command = "cat > /tmp/a.py <<'EOF'\nimport pathlib\nprint(1)\nEOF\npython /tmp/a.py"
    line = R._preview("Bash", {"command": command})
    assert "\n" not in line and line.startswith("cat > /tmp/a.py <<'EOF'") and line.rstrip().endswith("…")
    assert "import pathlib" not in line


def test_a_call_with_no_description_is_the_command_as_before():
    assert R._preview("Bash", {"command": "ls -la"}) == "ls -la"
    assert R._preview("Read", {"file_path": "/a/b.py"}) == "/a/b.py"


def test_the_line_is_cut_to_the_terminal_not_wrapped(capsys, monkeypatch):
    monkeypatch.setattr(ui, "columns", lambda: 60)
    seam = _session()
    seam._on_assistant(_tool("t1", "Bash", command="x" * 300, description="A long thing to do " * 5))
    lines = [l for l in _screen(capsys).splitlines() if l.strip()]
    assert len(lines) == 1 and ui.width(lines[0]) <= 60 and lines[0].endswith("…")
    assert lines[0].lstrip().startswith("#1 ")


def test_wide_characters_count_for_two_columns():
    assert ui.width("가나다") == 6 and ui.width("abc") == 3
    cut = ui.clip("가나다라마바사", 9)
    assert ui.width(cut) <= 9 and cut.endswith("…")
    assert ui.clip("short", 20) == "short"


def test_the_page_still_gets_the_whole_preview(capsys, monkeypatch):
    monkeypatch.setattr(ui, "columns", lambda: 40)
    page = Page()
    seam = _session(page)
    seam._on_assistant(_tool("t1", "Bash", command="echo " + "y" * 80, description="Say y"))
    assert "y" * 80 in page.tools[0][1]


# ── spacing, and the line for a finished call ───────────────────────────────

def test_calls_one_after_another_are_lines_one_after_another(capsys):
    seam = _session()
    for n in (1, 2, 3):
        seam._on_assistant(_tool(f"t{n}", "Read", file_path=f"/a/{n}.py"))
        seam._on_tool_result(_result(f"t{n}"))
    lines = _screen(capsys).splitlines()
    kept = [l for l in lines if l.strip()]
    assert len(kept) == 3 and all(l.lstrip().startswith(f"#{n} ") for n, l in zip((1, 2, 3), kept))
    assert "" not in lines[lines.index(kept[0]):lines.index(kept[-1])]      # no blank line between them


def test_a_quick_call_that_worked_has_no_done_line_but_the_page_has_it(capsys):
    page = Page()
    seam = _session(page)
    seam._on_assistant(_tool("t1", "Read", file_path="/a.py"))
    seam._on_tool_result(_result("t1"))
    assert "done in" not in _screen(capsys)
    assert any("done in" in detail for _, detail in page.tools)


def test_a_slow_call_says_how_long_it_took(capsys, monkeypatch):
    seam = _session()
    seam._on_assistant(_tool("t1", "Bash", command="make"))
    number, started = seam._tool_started["t1"]
    seam._tool_started["t1"] = (number, started - 95)
    seam._on_tool_result(_result("t1"))
    assert "#1 done in 1m35s" in _screen(capsys)


def test_a_call_that_failed_always_says_so(capsys):
    seam = _session()
    seam._on_assistant(_tool("t1", "Bash", command="false"))
    seam._on_tool_result(_result("t1", error=True, text="Exit code 1"))
    assert "#1 failed after" in _screen(capsys)


def test_words_and_calls_are_set_apart_by_one_blank_line(capsys):
    seam = _session()
    _text(seam, "Reading the file first.")
    seam._on_assistant(_tool("t1", "Read", file_path="/a.py"))
    seam._on_tool_result(_result("t1"))
    _text(seam, "It is short.")
    out = _screen(capsys)
    assert out == "Reading the file first.\n\n" + [l for l in out.splitlines() if "#1" in l][0] + "\n\nIt is short."


# ── the turn nobody typed ───────────────────────────────────────────────────

def test_the_automatic_turn_shows_what_finished_not_the_note_to_the_model(capsys):
    seam = _session()
    seam._wake_notes = ['task bg4ncx01s completed (Background command "Remove each rule" completed), '
                        "output in /tmp/claude-1001/-home-x/tasks/bg4ncx01s.output"]
    line = seam._announce_wake("scivo> ")
    screen = _screen(capsys)
    # The model still gets the instruction…
    assert "Nobody typed this" in line and "pick the work back up" in line
    # …and the terminal gets one short line.
    shown = [l for l in screen.splitlines() if l.strip()]
    assert len(shown) == 1 and shown[0].startswith("scivo> ")
    assert "bg4ncx01s" in shown[0] and "[task]" in shown[0]
    assert "pick the work back up" not in screen and "/tmp/claude-1001" not in screen
    assert len(shown[0]) < 130


# ── numbers a person can read ───────────────────────────────────────────────

def test_token_counts_are_read_in_thousands_millions_and_billions():
    assert R._k(950) == "950"
    assert R._k(24_500) == "24.5k"
    assert R._k(101_916_200) == "102M"
    assert R._k(3_690_486_500) == "3.69B"
    assert R._k(1_250_000) == "1.25M"


# ── a background task's own line ────────────────────────────────────────────

def test_a_background_commands_summary_is_what_it_was_not_the_clis_sentence():
    said = R._task_said('Background command "Remove each of the eight rules" completed (exit code 0)')
    assert said == "Remove each of the eight rules"
    assert R._task_said('Background command "Run it" failed (exit code 2)') == "Run it (exit code 2)"
    assert R._task_said('Background command "Wait" was stopped after reaching its time limit') \
        == "Wait — was stopped after reaching its time limit"
    assert R._task_said("Deploy finished\n  with warnings") == "Deploy finished with warnings"
    assert R._task_said("") == ""


def test_the_notice_is_one_line_cut_to_the_terminal(capsys, monkeypatch):
    monkeypatch.setattr(ui, "columns", lambda: 80)
    seam = _session()
    seam._on_system(_started("bg7", "toolu_7"))
    capsys.readouterr()
    seam._on_task_note(_note("bg7", tool_use_id="toolu_7", output=f"/tmp/claude-1/-x/{SID}/tasks/bg7.output",
                             summary='Background command "' + "Remove each rule in turn and confirm a check fails " * 4 + '" completed (exit code 0)'))
    lines = [l for l in _screen(capsys).splitlines() if l.strip()]
    assert len(lines) == 1 and ui.width(lines[0]) <= 80 and lines[0].endswith("…")
    assert "task bg7 completed — Remove each rule" in lines[0] and "Background command" not in lines[0]


def test_a_notice_that_names_no_call_is_matched_by_the_start_that_did(capsys):
    # The start said which call the task belongs to; the notice may not.
    page = Page()
    seam = _session(page)
    seam._on_assistant(_tool("toolu_5", "Bash", command="make", description="Build"))
    seam._on_system(_started("bt5", "toolu_5"))
    seam._own_tasks.clear()                       # as after a restart: only the call is known
    (seam.session.config.root / ".scivo" / "tasks.json").unlink(missing_ok=True)
    capsys.readouterr()
    seam._on_task_note(_note("bt5", tool_use_id=None, output="/somewhere/else/bt5.output"))
    assert _screen(capsys) == "" and page.statuses == []


def test_the_automatic_turns_line_is_the_task_and_nothing_else(capsys):
    seam = _session()
    seam._wake_notes = ["task b1 completed (Run it), output in /tmp/claude-1001/x/tasks/b1.output"]
    seam._announce_wake("scivo> ")
    assert _screen(capsys).strip() == "scivo> (task b1 completed — picking it up)  [task]"


# ── a task that has reported is no longer "out" ─────────────────────────────
# The list of tasks this session saw start is what the turn guard asks "is
# something still out?" of (tests/test_promise.py). An entry was removed only
# for a notice with no `tool_use_id`; a notice has one, so the first Bash call
# of a session stayed "out" until the session ended (msja, 2026-12-02).

def test_a_foreground_call_that_has_reported_is_not_left_on_the_list_of_tasks_out():
    seam = _session(Page())
    seam._on_assistant(_tool("toolu_1", "Bash", command="ls", description="List"))
    seam._on_system(_started("btask1", "toolu_1"))
    assert seam._task_calls == {"btask1": "toolu_1"}
    seam._on_task_note(_note("btask1", tool_use_id="toolu_1"))
    assert seam._task_calls == {}


def test_a_background_task_is_on_the_list_until_it_reports():
    seam = _session(Page())
    seam._on_assistant(_tool("toolu_2", "Bash", command="render.sh", description="Render", run_in_background=True))
    seam._on_system(_started("bg7", "toolu_2"))
    seam._on_tool_result(_result("toolu_2"))                 # the call returns; the task goes on
    assert "bg7" in seam._task_calls
    seam._on_task_note(_note("bg7", tool_use_id="toolu_2", output="/tmp/x/tasks/bg7.output"))
    assert seam._task_calls == {}


def test_a_failed_or_stopped_task_comes_off_the_list_too():
    for status in ("failed", "stopped", "killed"):
        seam = _session(Page())
        seam._on_system(_started("bg8", "toolu_3"))
        seam._on_task_note(_note("bg8", tool_use_id="toolu_3", status=status, output="/tmp/x/tasks/bg8.output"))
        assert seam._task_calls == {}, status
