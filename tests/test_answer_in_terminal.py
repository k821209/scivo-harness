"""A question on the web page can be read, and answered, in the terminal too.

The user, 2026-11-29: "askquestion 일때는 터미널에서는 처리도 안되는듯?"

With the page on, the terminal printed one dim line — "question — waiting for
your answer on the scivo-control page…" — and neither the question nor its
choices. It could not answer either, for a reason that was sound: reading a
line means a thread blocked in `input()`, which cannot be withdrawn when the
answer arrives from the page and then swallows the next line typed.

The key watcher is already reading every key of the turn, for Esc. It collects
the line itself, so there is nothing to withdraw: a caller that stops waiting
stops collecting.
"""
from __future__ import annotations

import asyncio
import re

import pytest

from scivo_harness import control as C
from scivo_harness import interrupts, permissions, ui
from scivo_harness.config import ScivoConfig
from scivo_harness.interrupts import KeyWatcher

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _watcher(interrupted=None):
    w = KeyWatcher(lambda: interrupted.append(1) if interrupted is not None else None)
    w._fd = 99                       # as if a terminal were attached; nothing is read from it here
    return w


def _run(main):
    """Run it, and fail — not hang — when the answer that should come never does."""
    return asyncio.run(asyncio.wait_for(main, timeout=3))


async def _soon(fn, delay=0.01):
    await asyncio.sleep(delay)
    fn()


# ── the watcher collects a line ─────────────────────────────────────────────

def test_keys_typed_while_a_line_is_asked_are_that_line(capsys):
    async def main():
        w = _watcher()
        asyncio.ensure_future(_soon(lambda: (w._feed(b"1"), w._feed(b"2"), w._feed(b"\r"))))
        return w, await w.line("  a number: ")
    w, got = _run(main())
    assert got == "12" and w.typed_ahead == ""
    out = capsys.readouterr().out
    assert out.startswith("  a number: ") and "12" in out and out.endswith("\n")     # echoed by hand


def test_keys_typed_at_any_other_time_wait_for_the_next_prompt_as_before():
    w = _watcher()
    w._feed(b"half a thought")
    assert w.typed_ahead == "half a thought"


def test_backspace_and_ctrl_u_edit_the_line(capsys):
    async def main():
        w = _watcher()
        asyncio.ensure_future(_soon(lambda: [w._feed(k) for k in (b"13", b"\x7f", b"2", b"\x15", b"3\n")]))
        return await w.line("> ")
    assert _run(main()) == "3"
    assert "\r\x1b[K> 1" in capsys.readouterr().out            # the line was drawn again, shorter


def test_a_hangul_syllable_split_across_two_reads_arrives_whole():
    raw = "네 좋아요".encode()

    async def main():
        w = _watcher()
        asyncio.ensure_future(_soon(lambda: [w._feed(raw[:2]), w._feed(raw[2:7]), w._feed(raw[7:]), w._feed(b"\r")]))
        return await w.line("> ")
    assert _run(main()) == "네 좋아요"


def test_esc_alone_still_stops_the_turn_and_is_not_an_answer():
    hit = []

    async def main():
        w = _watcher(hit)
        task = asyncio.ensure_future(w.line("> "))
        await asyncio.sleep(0.01)
        w._feed(b"\x1b")
        w._feed(b"\x1b[A")              # an arrow key: neither
        await asyncio.sleep(0.01)
        done = task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return done
    assert _run(main()) is False and hit == [1]


def test_a_line_nobody_waits_for_any_more_is_taken_off_the_screen(capsys):
    async def main():
        w = _watcher()
        task = asyncio.ensure_future(w.line("  a number: "))
        await asyncio.sleep(0.01)
        w._feed(b"2")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        w._feed(b"next thing")
        return w
    w = _run(main())
    assert capsys.readouterr().out.endswith("\r\x1b[K")
    assert w.typed_ahead == "next thing"            # and the keyboard is the next prompt's again


def test_with_no_keyboard_it_never_answers_instead_of_answering_nothing():
    async def main():
        w = KeyWatcher(lambda: None)                # not a terminal: no fd
        task = asyncio.ensure_future(w.line("> "))
        await asyncio.sleep(0.03)
        done = task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return done
    assert _run(main()) is False


def test_watching_is_the_watcher_only_while_it_reads(monkeypatch):
    w = _watcher()
    monkeypatch.setattr(interrupts, "_ACTIVE", w)
    assert interrupts.watching() is w
    w._suspended = True
    assert interrupts.watching() is None
    monkeypatch.setattr(interrupts, "_ACTIVE", None)
    assert interrupts.watching() is None


# ── what a typed reply means ────────────────────────────────────────────────

OPTIONS = [{"label": "Paper A"}, {"label": "Paper B"}, {"label": "Neither"}]


def test_numbers_are_choices_and_words_are_the_persons_own():
    assert permissions._read_answer("2", OPTIONS, False) == "Paper B"
    assert permissions._read_answer("1, 3", OPTIONS, True) == ["Paper A", "Neither"]
    assert permissions._read_answer("둘 다 아니고 새로 쓰자", OPTIONS, False) == "둘 다 아니고 새로 쓰자"
    assert permissions._read_answer("own words", OPTIONS, True) == ["own words"]


def test_a_sentence_with_a_number_in_it_is_not_a_choice():
    # "Use 2 workers" used to come back as the second option.
    assert permissions._read_answer("Use 2 workers", OPTIONS, False) == "Use 2 workers"
    assert permissions._read_answer("9", OPTIONS, False) == "9"          # no such choice: their words


# ── the card on the page, and the terminal ──────────────────────────────────

PAYLOAD = {"questions": [{"question": "Which paper?", "header": "Paper", "multiSelect": False,
                          "options": [{"label": "Paper A", "description": "the rice one"},
                                      {"label": "Paper B", "description": ""}]}]}


def _control(tmp_path):
    ctl = C.Control(ScivoConfig(root=tmp_path, command="x"), "p", "pid", "m")
    ctl._client = object()
    ctl.link, ctl.sid = C.Link("pub", "url"), "s"
    return ctl


def _card(ctl):
    return next(e for e in ctl.events if e["kind"] == "question")


def test_an_answer_typed_first_answers_the_card(tmp_path):
    async def main():
        ctl = _control(tmp_path)

        async def typed():
            await asyncio.sleep(0.01)
            return {"Which paper?": "Paper B"}
        got = await ctl.ask_question(PAYLOAD, local=typed())
        return ctl, got
    ctl, got = _run(main())
    assert got == {"Which paper?": "Paper B"}
    card = _card(ctl)
    assert card["state"] == "answered" and card["answers"] == got
    assert card["note"] == "answered in the terminal: Paper B"
    assert ctl._questions_pending == {}


def test_an_answer_on_the_page_first_stops_the_terminal_asking(tmp_path):
    async def main():
        ctl = _control(tmp_path)
        cancelled = []

        async def typed():
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise

        async def page():
            await asyncio.sleep(0.01)
            next(iter(ctl._questions_pending.values())).future.set_result({"Which paper?": "Paper A"})
        asyncio.ensure_future(page())
        got = await ctl.ask_question(PAYLOAD, local=typed())
        # Read HERE: when the loop closes, everything still running is
        # cancelled anyway, and that would pass for having been stopped.
        return ctl, got, list(cancelled)
    ctl, got, cancelled = _run(main())
    assert got == {"Which paper?": "Paper A"} and cancelled == [True]
    assert "note" not in _card(ctl)


def test_nothing_typed_is_not_an_answer_the_card_stays_up(tmp_path):
    async def main():
        ctl = _control(tmp_path)

        async def typed():
            return {}

        async def page():
            await asyncio.sleep(0.03)
            next(iter(ctl._questions_pending.values())).future.set_result({"Which paper?": "Paper A"})
        asyncio.ensure_future(page())
        return await ctl.ask_question(PAYLOAD, local=typed())
    assert _run(main()) == {"Which paper?": "Paper A"}


def test_an_approval_typed_first_decides_the_card(tmp_path):
    async def main():
        ctl = _control(tmp_path)

        async def typed():
            return "deny"
        got = await ctl.ask_approval("Bash", "rm -rf build", False, local=typed())
        return ctl, got
    ctl, got = _run(main())
    assert got == "deny"
    assert next(e for e in ctl.events if e["kind"] == "approval")["state"] == "deny"


# ── the whole path: Approvals, with the page on ─────────────────────────────

class Remote:
    """A page that is on. Answers when told to, through the real `_page_or_local`."""
    active = True

    def __init__(self):
        self.future = None
        self.asked = []

    async def ask_question(self, payload, set_aside="", local=None):
        self.asked.append(payload)
        self.future = asyncio.get_running_loop().create_future()
        answer, _ = await C.Control._page_or_local(self, self.future, local)
        return answer

    async def ask_approval(self, tool, detail, outward, local=None):
        self.asked.append((tool, detail))
        self.future = asyncio.get_running_loop().create_future()
        answer, _ = await C.Control._page_or_local(self, self.future, local)
        return answer


def _approvals(monkeypatch, watcher):
    monkeypatch.setattr(permissions, "watching", lambda: watcher)
    a = permissions.Approvals()
    a.remote = Remote()
    return a


def test_the_terminal_shows_the_question_and_its_choices_while_the_page_has_the_card(monkeypatch, capsys):
    async def main():
        w = _watcher()
        a = _approvals(monkeypatch, w)
        asyncio.ensure_future(_soon(lambda: w._feed(b"1\r"), 0.02))
        return await a("AskUserQuestion", PAYLOAD, None)
    result = _run(main())
    screen = ANSI.sub("", capsys.readouterr().out)
    assert "Paper: Which paper?" in screen
    assert "1. Paper A — the rice one" in screen and "2. Paper B" in screen
    assert "answer here, or on the scivo-control page" in screen and "answered here" in screen
    assert result.updated_input["answers"] == {"Which paper?": "Paper A"}


def test_answered_on_the_page_says_so_and_leaves_no_half_asked_line(monkeypatch, capsys):
    async def main():
        w = _watcher()
        a = _approvals(monkeypatch, w)
        asyncio.ensure_future(_soon(lambda: a.remote.future.set_result({"Which paper?": "Paper B"}), 0.02))
        result = await a("AskUserQuestion", PAYLOAD, None)
        return w, result
    w, result = _run(main())
    out = capsys.readouterr().out
    assert result.updated_input["answers"] == {"Which paper?": "Paper B"}
    assert "answered on the page" in out and "\r\x1b[K" in out
    assert w._asking is None


def test_enter_alone_in_the_terminal_does_not_skip_a_card_someone_may_be_reading(monkeypatch, capsys):
    async def main():
        w = _watcher()
        a = _approvals(monkeypatch, w)

        async def keys():
            await asyncio.sleep(0.01)
            w._feed(b"\r"); await asyncio.sleep(0.01)
            w._feed(b"\r"); await asyncio.sleep(0.01)
            still = not a.remote.future.done()
            w._feed(b"2\r")
            return still
        k = asyncio.ensure_future(keys())
        result = await a("AskUserQuestion", PAYLOAD, None)
        return await k, result
    still, result = _run(main())
    assert still is True
    assert result.updated_input["answers"] == {"Which paper?": "Paper B"}


def test_with_no_keyboard_the_question_is_still_shown_and_the_page_answers(monkeypatch, capsys):
    async def main():
        a = _approvals(monkeypatch, None)
        asyncio.ensure_future(_soon(lambda: a.remote.future.set_result({"Which paper?": "Paper A"}), 0.02))
        return await a("AskUserQuestion", PAYLOAD, None)
    result = _run(main())
    screen = ANSI.sub("", capsys.readouterr().out)
    assert "Which paper?" in screen and "1. Paper A" in screen
    assert "waiting for your answer on the scivo-control page" in screen
    assert result.updated_input["answers"] == {"Which paper?": "Paper A"}


def test_the_waiting_line_stands_down_while_a_line_is_typed(monkeypatch):
    seen = []

    async def main():
        w = _watcher()
        a = _approvals(monkeypatch, w)

        async def keys():
            await asyncio.sleep(0.01)
            seen.append(ui.prompt_open)
            w._feed(b"1\r")
        asyncio.ensure_future(keys())
        before = ui.prompt_open
        await a("AskUserQuestion", PAYLOAD, None)
        return before
    before = _run(main())
    assert seen == [before + 1] and ui.prompt_open == before


@pytest.mark.parametrize("keys,expected", [(b"y\r", True), (b"n\r", False), (b"a\r", True)])
def test_a_permission_can_be_answered_in_the_terminal_too(monkeypatch, capsys, keys, expected):
    async def main():
        w = _watcher()
        a = _approvals(monkeypatch, w)
        asyncio.ensure_future(_soon(lambda: w._feed(keys), 0.02))
        return a, await a("Write", {"file_path": "/x/a.txt", "content": "hi"}, None)
    a, result = _run(main())
    screen = ANSI.sub("", capsys.readouterr().out)
    assert "here, or answer on the scivo-control page" in screen
    assert (type(result).__name__ == "PermissionResultAllow") is expected
    assert ("Write" in a.always) is (keys == b"a\r")


def test_enter_alone_does_not_approve_a_call_when_the_page_is_on(monkeypatch):
    async def main():
        w = _watcher()
        a = _approvals(monkeypatch, w)

        async def keys():
            await asyncio.sleep(0.01)
            w._feed(b"\r"); await asyncio.sleep(0.02)
            still = not a.remote.future.done()
            w._feed(b"n\r")
            return still
        k = asyncio.ensure_future(keys())
        result = await a("Write", {"file_path": "/x/a.txt", "content": "hi"}, None)
        return await k, result
    still, result = _run(main())
    assert still is True and type(result).__name__ == "PermissionResultDeny"


# ── several answers to one question ─────────────────────────────────────────
#
# The user, 2026-11-29: "askquestion 에서 복수 선택 기능이 지원 안되는거 같네?"
# On the page it was not: every option answered on the first tap (see
# tests/browser/multiselect.spec.mjs). This is the other end — what the tool
# is handed when several were chosen.

MULTI = {"questions": [{"question": "Which checks?", "header": "Checks", "multiSelect": True,
                        "options": [{"label": "Lint"}, {"label": "Unit tests"}, {"label": "Browser tests"}]}]}


def test_several_choices_from_the_page_reach_the_tool_as_one_string(monkeypatch, capsys):
    async def main():
        a = _approvals(monkeypatch, None)
        asyncio.ensure_future(_soon(lambda: a.remote.future.set_result({"Which checks?": ["Lint", "Browser tests"]}), 0.02))
        return await a("AskUserQuestion", MULTI, None)
    result = _run(main())
    # The tool's schema says string; its own CLI joins a list this way.
    assert result.updated_input["answers"] == {"Which checks?": "Lint, Browser tests"}


def test_several_numbers_typed_in_the_terminal_do_too(monkeypatch, capsys):
    async def main():
        w = _watcher()
        a = _approvals(monkeypatch, w)
        asyncio.ensure_future(_soon(lambda: w._feed(b"1, 3\r"), 0.02))
        return await a("AskUserQuestion", MULTI, None)
    result = _run(main())
    assert result.updated_input["answers"] == {"Which checks?": "Lint, Browser tests"}
    assert "numbers, comma-separated" in ANSI.sub("", capsys.readouterr().out)


def test_a_single_answer_is_handed_over_as_it_was():
    assert permissions._for_tool({"Q": "A", "R": ["x"], "S": ["a", "b"]}) == {"Q": "A", "R": "x", "S": "a, b"}
