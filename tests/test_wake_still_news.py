"""A finished run is offered only while it is still news to the session.

The notice for a run is made by the watch, on its own clock, and waits at the
prompt as an offer — "pick it up?". In one session (feedback 5eac21d1d14e, the
times are from that session's own log) the notice was made five seconds before
the model's own `wait_for_run` came back with the same news; the offer went up
when that turn ended, at 02:12, and its owner said yes at 08:08. The turn that
yes started told the model to "pick the work back up" on a run it had finished
with six hours earlier. It happened again the same morning, on a run the model
had corrected three times while the card stood.

Three things are held here:
  - before an offer is made, the MCP is asked which of the runs this session
    has still not been told about (`run_notices`, no watermark), and a run it
    has read for itself is dropped — no card, no turn;
  - the same question is asked again when the owner says yes, because a card
    can stand for hours;
  - what is still offered after a long wait says how long, and how many turns
    ran here meanwhile.

"Could not ask" is not "already read": the notes stand.
"""
from __future__ import annotations

import asyncio
import time
import types
from contextlib import asynccontextmanager
from unittest import mock

import pytest

from scivo_harness import repl as repl_module
from scivo_harness import scivo_mcp
from scivo_harness.repl import WAKE_OLD, Repl, _ago
from tests.test_task_wakeup import FakeLine, FakePage, _input, _note, _repl


class Mcp:
    """`run_notices` as the MCP answers it: the closed runs of this session
    that nothing has told it about."""

    def __init__(self, untold=("run_1",), ok=True, raises=None, first=..., slow=0.0,
                 on_call=None):
        self.untold = list(untold)
        self.ok, self.raises, self.first, self.slow = ok, raises, first, slow
        self.on_call = on_call
        self.calls: list[tuple[str, dict]] = []

    async def call(self, tool, **arguments):
        self.calls.append((tool, arguments))
        if self.on_call is not None:
            self.on_call()
        if self.slow:
            await asyncio.sleep(self.slow)
        if self.raises is not None:
            raise self.raises
        first = ({"closed": [{"run_key": key} for key in self.untold], "still_open": 0}
                 if self.first is ... else self.first)
        # A refusal that still carries a body: what decides is `ok`, and a
        # refused call's empty list is not "nothing is untold".
        return scivo_mcp.ToolOutcome(ok=self.ok, items=[first],
                                     error=None if self.ok else "pipe closed")


def _session(mcp: Mcp, monkeypatch, line: FakeLine | None = None, page: FakePage | None = None,
             notify: str = "ask"):
    """A session at its prompt. With a page, the page's connection is the one
    asked; without, the session opens its own — `opened` counts those."""
    stub = _repl(line or FakeLine(answers=["y"]), notify=notify)
    stub._run_notes = {}
    stub._turns_ended = 0
    stub._NEWS_WAIT = Repl._NEWS_WAIT
    stub._on_run_closed = Repl._on_run_closed.__get__(stub)
    stub.opened = []

    @asynccontextmanager
    async def connect(config):
        stub.opened.append(config)
        yield mcp

    monkeypatch.setattr(scivo_mcp, "connect", connect)
    if page is not None:
        page._client = mcp
        stub.control = page
    return stub


def _run(stub, run_key="run_1", slug="p", analysis="asm", **over):
    """The watch announcing a finished run."""
    stub._on_run_closed({"slug": slug, "analysis": analysis, "run_key": run_key,
                         "host": "b200", "command": "train.py", "exit_code": 0,
                         "log_path": f"analysis/{analysis}/run.log", **over})


def _said(stub) -> str:
    return " | ".join(repl_module.ANSI.sub("", str(line)) for line in stub.said)


# ── before the offer ───────────────────────────────────────────────────────

def test_a_run_the_session_has_read_for_itself_is_not_offered(monkeypatch, capsys):
    # The model's own `wait_for_run` answered: the MCP no longer lists it.
    stub = _session(Mcp(untold=[]), monkeypatch, FakeLine(answers=["그 다음은?"]))
    _run(stub)
    assert _input(stub) == ("그 다음은?", "terminal")
    # One prompt, the ordinary one — never the question.
    assert stub.line.asked == 1 and "pick it up" not in stub.line.prompts[0]
    assert not stub._wake.is_set() and stub._wake_notes == []
    # And it says why nothing was asked, rather than the notice just vanishing.
    assert "run run_1 finished — already read by this session" in _said(stub)


def test_a_run_the_session_has_not_been_told_about_is_offered(monkeypatch, capsys):
    stub = _session(Mcp(untold=["run_1"]), monkeypatch)
    _run(stub)
    line, via = _input(stub)
    assert via == "task" and "run run_1 in p/asm finished" in line
    assert "pick it up?" in stub.line.prompts[0]
    assert "already read" not in _said(stub)


def test_only_the_runs_already_read_are_dropped(monkeypatch, capsys):
    stub = _session(Mcp(untold=["run_2"]), monkeypatch)
    _run(stub, "run_1")
    _run(stub, "run_2")
    line, via = _input(stub)
    assert via == "task"
    assert "run_2" in line and "run_1" not in line
    assert "run run_1 finished — already read" in _said(stub)


def test_what_was_typed_ahead_is_kept_when_nothing_is_offered(monkeypatch, capsys):
    # Typed while the model was replying; the notice then turns out to be old
    # news. The line is still there in the prompt that follows.
    stub = _session(Mcp(untold=[]), monkeypatch, FakeLine(answers=["그리고 배포까지"]))
    stub._typed_ahead = "그리고 "
    _run(stub)
    assert _input(stub) == ("그리고 배포까지", "terminal")
    assert stub.line.defaults == ["그리고 "]


def test_always_mode_starts_no_turn_on_a_run_already_read(monkeypatch, capsys):
    stub = _session(Mcp(untold=[]), monkeypatch, FakeLine(answers=["typed"]), notify="always")
    stub._announce_wake = Repl._announce_wake.__get__(stub)
    _run(stub)
    assert _input(stub) == ("typed", "terminal")


def test_a_notice_landing_while_the_prompt_is_open_is_checked_too(monkeypatch, capsys):
    # The race, not the notice that was already waiting: the prompt is open
    # when the watch speaks, and the run was read in the turn before.
    stub = _session(Mcp(untold=[]), monkeypatch)
    stub.line = FakeLine(answers=[None, "typed after"], typed="반쯤 ",
                         on_ask=lambda: _run(stub))
    assert _input(stub) == ("typed after", "terminal")
    assert all("pick it up" not in prompt for prompt in stub.line.prompts)
    # The half-typed line opens the prompt that follows.
    assert stub.line.defaults[1] == "반쯤 "


# ── a task of the CLI's is not a run ───────────────────────────────────────

def test_a_cli_task_is_offered_without_asking_anything(monkeypatch):
    # Nothing can say whether a background shell's notice was read.
    mcp = Mcp(untold=[])
    stub = _session(mcp, monkeypatch)
    _note(stub)
    line, via = _input(stub)
    assert via == "task" and "b51wc35va" in line
    assert mcp.calls == [] and stub.opened == []


def test_a_cli_task_stays_when_the_run_beside_it_is_dropped(monkeypatch, capsys):
    stub = _session(Mcp(untold=[]), monkeypatch)
    _note(stub)
    _run(stub)
    line, via = _input(stub)
    assert via == "task"
    assert "b51wc35va" in line and "run_1" not in line


# ── could not ask is not "already read" ────────────────────────────────────

@pytest.mark.parametrize("mcp", [
    Mcp(raises=RuntimeError("no server")),
    Mcp(untold=[], ok=False),
    Mcp(first={"now": "2026-12-16T00:00:00Z"}),          # an answer with no list
    Mcp(first="not a record"),
    Mcp(first={"closed": None}),
], ids=["raises", "refused", "no-closed-key", "not-a-dict", "closed-is-null"])
def test_a_question_that_was_not_answered_leaves_the_offer_standing(mcp, monkeypatch, capsys):
    stub = _session(mcp, monkeypatch)
    _run(stub)
    line, via = _input(stub)
    assert via == "task" and "run_1" in line
    assert "already read" not in _said(stub)


@pytest.mark.parametrize("on_page", [False, True], ids=["own-connection", "page-connection"])
def test_an_mcp_that_does_not_answer_in_time_leaves_the_offer_standing(on_page, monkeypatch,
                                                                       capsys):
    page = FakePage(Repl._PICK_UP) if on_page else None
    stub = _session(Mcp(untold=[], slow=5.0), monkeypatch,
                    FakeLine(answers=[] if on_page else ["y"]), page=page)
    stub._NEWS_WAIT = 0.05
    _run(stub)
    line, via = _input(stub)
    assert via == "task" and "run_1" in line


def test_a_notice_that_arrives_while_the_question_is_out_is_kept(monkeypatch, capsys):
    # The run was read; a background shell finishes while the MCP is being
    # asked. That second notice is not thrown away with the first.
    mcp = Mcp(untold=[])
    stub = _session(mcp, monkeypatch)
    mcp.on_call = lambda: _note(stub) if len(mcp.calls) == 1 else None
    _run(stub)
    line, via = _input(stub)
    assert via == "task"
    assert "b51wc35va" in line and "run_1" not in line


def test_the_prompt_is_not_held_for_long(monkeypatch):
    # The question is asked with the owner waiting for a prompt.
    assert Repl._NEWS_WAIT <= 15


# ── what is asked, and of whom ─────────────────────────────────────────────

def test_the_question_names_the_analyses_and_carries_no_watermark(monkeypatch, capsys):
    # `since` would hide a run that closed before the watermark and was never
    # told; without `analyses` the MCP reads every run of the project.
    mcp = Mcp(untold=["run_1", "run_9"])
    stub = _session(mcp, monkeypatch)
    _run(stub, "run_1", slug="p", analysis="asm")
    _run(stub, "run_9", slug="p", analysis="asm")
    _run(stub, "run_3", slug="q", analysis="call")
    _input(stub)
    tool, arguments = mcp.calls[0]
    assert tool == "run_notices"
    assert arguments == {"analyses": [["p", "asm"], ["q", "call"]]}


def test_the_pages_connection_is_asked_when_there_is_a_page(monkeypatch, capsys):
    # A server process of its own for one question is ~120 MB and seconds.
    mcp = Mcp(untold=["run_1"])
    stub = _session(mcp, monkeypatch, FakeLine(answers=[]), page=FakePage(Repl._PICK_UP))
    _run(stub)
    line, via = _input(stub)
    assert via == "task" and "run_1" in line
    assert mcp.calls and stub.opened == []


def test_a_page_that_is_not_up_is_not_asked_through(monkeypatch, capsys):
    mcp = Mcp(untold=["run_1"])
    stub = _session(mcp, monkeypatch, page=FakePage(active=False))
    stub.control._client = None
    _run(stub)
    assert _input(stub)[1] == "task"
    assert len(stub.opened) >= 1 and stub.opened[0] is stub.session.config


def test_a_run_with_no_home_is_left_alone(monkeypatch, capsys):
    # A notice without its paper or analysis cannot be asked about.
    mcp = Mcp(untold=[])
    stub = _session(mcp, monkeypatch)
    _run(stub, slug=None)
    line, via = _input(stub)
    assert via == "task" and "run_1" in line and mcp.calls == []


# ── the yes that comes late ────────────────────────────────────────────────

class Clock:
    """`time` as the session reads it, with a hand to move."""

    def __init__(self):
        self.ahead = 0.0

    def monotonic(self):
        return time.monotonic() + self.ahead

    def __getattr__(self, name):
        return getattr(time, name)


class StandingCard(FakePage):
    """A card that stands while the session goes on working: `meanwhile` runs
    between the question and the owner's answer."""

    def __init__(self, answer, meanwhile):
        super().__init__(answer)
        self.meanwhile = meanwhile

    async def ask_question(self, payload, set_aside: str = ""):
        self.meanwhile()
        return await super().ask_question(payload, set_aside)


def _late(monkeypatch, mcp, *, hours=0.0, seconds=0.0, read=(), turns=0, answer=Repl._PICK_UP,
          line: FakeLine | None = None):
    clock = Clock()
    monkeypatch.setattr(repl_module, "time", clock)

    def meanwhile():
        clock.ahead += hours * 3600 + seconds
        for key in read:
            mcp.untold.remove(key)
        stub._turns_ended += turns

    stub = _session(mcp, monkeypatch, line or FakeLine(answers=[]),
                    page=StandingCard(answer, meanwhile))
    return stub


def test_a_yes_to_a_run_read_while_the_card_stood_starts_no_turn(monkeypatch, capsys):
    # Untold when the card went up; the model then read it, three times.
    stub = _late(monkeypatch, Mcp(untold=["run_1"]), hours=5, seconds=58 * 60,
                 read=["run_1"], turns=4, line=FakeLine(answers=[None, "다음 실험"]))
    _run(stub)
    assert _input(stub) == ("다음 실험", "terminal")
    assert len(stub.control.asked) == 1
    said = _said(stub)
    assert "nothing left to pick up" in said and "5 h 58 min ago" in said
    assert "read by this session since" in said


def test_a_late_yes_says_how_long_ago_and_what_ran_meanwhile(monkeypatch, capsys):
    stub = _late(monkeypatch, Mcp(untold=["run_1"]), hours=5, seconds=58 * 60, turns=3)
    _run(stub)
    line, via = _input(stub)
    assert via == "task" and "run_1" in line
    assert "This is not new" in line
    assert "offered to the owner 5 h 58 min ago" in line
    assert "; 3 turns ran here in between" in line
    assert "before doing any of it again" in line


def test_a_late_yes_with_one_turn_and_with_none(monkeypatch, capsys):
    one = _late(monkeypatch, Mcp(untold=["run_1"]), hours=1, turns=1)
    _run(one)
    assert "; 1 turn ran here in between." in _input(one)[0]
    none = _late(monkeypatch, Mcp(untold=["run_1"]), hours=1)
    _run(none)
    assert "no turn ran here in between" in _input(none)[0]


def test_a_prompt_yes_says_nothing_about_age(monkeypatch, capsys):
    stub = _late(monkeypatch, Mcp(untold=["run_1"]), seconds=WAKE_OLD - 1, turns=1)
    _run(stub)
    line, via = _input(stub)
    assert via == "task" and "This is not new" not in line and "ago" not in line


def test_the_age_is_said_from_two_minutes(monkeypatch, capsys):
    assert WAKE_OLD == 120.0
    stub = _late(monkeypatch, Mcp(untold=["run_1"]), seconds=WAKE_OLD + 1)
    _run(stub)
    assert "offered to the owner 2 min ago" in _input(stub)[0]


def test_only_the_turns_since_the_offer_are_counted(monkeypatch, capsys):
    stub = _late(monkeypatch, Mcp(untold=["run_1"]), hours=1, turns=2)
    stub._turns_ended = 40                       # a long session before the card
    _run(stub)
    # With its separator: "42 turns ran" holds "2 turns ran".
    assert "; 2 turns ran here in between" in _input(stub)[0]


def test_a_late_yes_to_a_cli_task_is_aged_and_kept(monkeypatch):
    # Whether a background shell's notice was read cannot be asked, so it is
    # never dropped — but it is no longer handed over as if it were new.
    mcp = Mcp(untold=[])
    stub = _late(monkeypatch, mcp, hours=6)
    _note(stub)
    line, via = _input(stub)
    assert via == "task" and "b51wc35va" in line
    assert "offered to the owner 6 h 0 min ago" in line
    assert mcp.calls == []


def test_a_late_yes_when_the_question_could_not_be_asked_still_starts_the_turn(monkeypatch, capsys):
    mcp = Mcp(untold=["run_1"])
    stub = _late(monkeypatch, mcp, hours=2)
    stub.control.meanwhile = lambda inner=stub.control.meanwhile: (
        inner(), setattr(mcp, "raises", RuntimeError("gone")))
    _run(stub)
    line, via = _input(stub)
    assert via == "task" and "run_1" in line and "2 h 0 min ago" in line


def test_not_now_asks_nothing_more(monkeypatch, capsys):
    mcp = Mcp(untold=["run_1"])
    stub = _late(monkeypatch, mcp, hours=3, answer=Repl._NOT_NOW)
    _run(stub)
    assert _input(stub) == ("", "terminal")
    assert len(mcp.calls) == 1                   # before the card, not after it


# ── the two small parts ────────────────────────────────────────────────────

@pytest.mark.parametrize("seconds, said", [
    (0, "0 s"), (40, "40 s"), (59.9, "59 s"), (60, "1 min"), (12 * 60 + 30, "12 min"),
    (3599, "59 min"), (3600, "1 h 0 min"), (5 * 3600 + 58 * 60 + 12, "5 h 58 min"),
    (-3, "0 s"),
])
def test_a_wait_as_a_person_says_it(seconds, said):
    assert _ago(seconds) == said


def test_every_turn_that_ends_is_counted():
    session = mock.MagicMock()
    session._turns_ended = 2
    session.turns, session.cost = 0, 0.0
    message = types.SimpleNamespace(
        session_id="s", num_turns=1, total_cost_usd=0.0, is_error=False, stop_reason=None,
        result="", usage={}, duration_ms=0, duration_api_ms=0, model_usage=None)
    try:
        Repl._on_result(session, message)
    except Exception:  # noqa: BLE001 — the count comes before the accounting
        pass
    assert session._turns_ended == 3


def test_a_run_notice_is_remembered_with_where_it_came_from(monkeypatch, capsys):
    stub = _session(Mcp(), monkeypatch)
    _run(stub, "run_7", slug="paper", analysis="stagea")
    (note, about), = stub._run_notes.items()
    assert note == stub._wake_notes[0]
    assert about == {"slug": "paper", "analysis": "stagea", "run_key": "run_7"}


# ── a finished run the model was never handed (feedback 56d06fefe210) ─────────
#
# A task's notification is in the conversation whatever happens to its offer,
# so "any other words become the turn, which carries the notification just the
# same" was true of tasks. A finished RUN is printed by the harness and is
# nowhere the model reads. chung-fusili, 2026-12-21, from that session's own
# log: the notice for a run was made at 14:34:20 and no turn ever carried it —
# the owner typed something else, and the model went on not knowing. The user:
# "왜 알림이 안옴?"

def _aside(stub) -> str:
    async def go():
        return await asyncio.wait_for(Repl._owed_aside(stub), 2.0)
    return asyncio.run(go())


def _owing(mcp, monkeypatch, line):
    stub = _session(mcp, monkeypatch, line)
    stub._runs_owed = []
    stub._watch_gone = ""
    return stub


def test_typing_something_else_at_the_offer_leaves_the_run_owed_to_the_model(monkeypatch, capsys):
    stub = _owing(Mcp(untold=["run_1"]), monkeypatch, FakeLine(answers=["다른 얘기"]))
    _run(stub)
    assert _input(stub) == ("다른 얘기", "terminal")       # their words are the turn
    assert len(stub._runs_owed) == 1 and "run run_1 in p/asm finished" in stub._runs_owed[0]
    aside = _aside(stub)
    assert aside.startswith("[scivo] Not typed by the user")
    assert "run run_1 in p/asm finished, exit 0" in aside and "analysis/asm/run.log" in aside
    # Information, not an order to carry on with what was waiting.
    assert "not a new request" in aside and "ask before starting work that was waiting" in aside
    # Said once.
    assert stub._runs_owed == [] and _aside(stub) == ""


def test_declining_the_offer_leaves_it_owed_too(monkeypatch, capsys):
    stub = _owing(Mcp(untold=["run_1"]), monkeypatch, FakeLine(answers=[""]))
    _run(stub)
    assert _input(stub) == ("", "terminal")                 # "not now": no turn
    assert "run_1" in _aside(stub)                          # but the next turn says it finished


def test_saying_yes_hands_it_over_and_nothing_is_owed(monkeypatch, capsys):
    stub = _owing(Mcp(untold=["run_1"]), monkeypatch, FakeLine(answers=["y"]))
    _run(stub)
    line, via = _input(stub)
    assert via == "task" and "run_1" in line
    assert stub._runs_owed == [] and _aside(stub) == ""


def test_a_run_the_session_read_for_itself_meanwhile_is_not_said_again(monkeypatch, capsys):
    mcp = Mcp(untold=["run_1"])
    stub = _owing(mcp, monkeypatch, FakeLine(answers=["다른 얘기"]))
    _run(stub)
    _input(stub)
    mcp.untold = []                                         # its own wait_for_run answered since
    assert _aside(stub) == ""
    assert "already read by this session" in _said(stub)


def test_a_tasks_notification_is_not_owed_it_is_already_in_the_conversation(monkeypatch, capsys):
    stub = _owing(Mcp(), monkeypatch, FakeLine(answers=["다른 얘기"]))
    _note(stub, "b51wc35va", summary="Build the index")
    assert stub._wake_notes, "the task's note is waiting for a turn"
    _input(stub)                                            # the offer; they type something else
    assert stub._runs_owed == [] and _aside(stub) == ""


def test_a_watch_that_gave_up_is_said_to_the_model_once(monkeypatch, capsys):
    stub = _owing(Mcp(), monkeypatch, FakeLine())
    stub._watch_gone = "the MCP stopped answering"
    aside = _aside(stub)
    assert "stopped watching this session's runs (the MCP stopped answering)" in aside
    assert "`wait_for_run`" in aside
    assert _aside(stub) == ""


def test_the_aside_goes_on_the_turn_after_the_page_has_shown_the_persons_own_line():
    """Read from the loop itself: the page shows what the person typed, and
    what the harness adds comes after that and before the turn is sent."""
    import inspect
    loop = inspect.getsource(Repl._run)
    shown = loop.rindex("self.control.user(line, via)")
    added = loop.index("aside = await self._owed_aside()")
    sent = loop.rindex("await self._guarded_turn(line)")
    assert shown < added < sent
    assert 'line = f"{line}\\n\\n{aside}"' in loop


def test_the_card_no_longer_says_the_model_was_not_told():
    import inspect
    card = inspect.getsource(Repl._offer_on_page)
    assert "was not handed to the model" not in card
    assert "a finished run is mentioned to the" in card
