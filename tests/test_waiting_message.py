"""A message typed on the page while the session is busy waits, is shown as
waiting, and can be taken back.

User, 2026-12-15: "메세지를 입력했을때, 대기중인 메세지는 대기용 메세지를
풍선으로 띄우고 x 를 둬서 취소할 수 있게도 하자." Until then a message sent
mid-turn was drawn as an ordinary one where it was typed, with a status line
saying "queued", and there was no way to withdraw it: the correction to a
message already sent was a second message.

What the session keeps for this: every message it took from the page and has
not started on (`WebBox`), each with the id of the document it came in, and
the event it is shown by.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from scivo_harness import control as C
from scivo_harness.control import OWNER, Control, WebBox


class Nobody:
    """A client that is there (the page is up) and is never asked."""


def make(root=None) -> Control:
    c = Control(config=types.SimpleNamespace(root=root), project_name="p",
                project_id="pid", model="m", sid="s1")
    c.link, c._client = C.Link("pub", "url"), Nobody()
    return c


def inbox(mid: str, text: str, seq: int = 1, **more) -> dict:
    return {"doc": "inbox", "id": mid, "seq": seq, "text": text,
            "reviewer": OWNER, "sid": "s1", **more}


def cancel(mid: str, seq: int = 9) -> dict:
    """What the page writes over a message it takes back (a merge: the text
    is emptied, the pictures too)."""
    return inbox(mid, "", seq, images=[], cancelled=True)


def users(c: Control) -> list[dict]:
    return [e for e in c.events if e["kind"] == "user"]


# ── the box ─────────────────────────────────────────────────────────────────

def test_the_box_hands_out_in_the_order_it_was_given():
    async def main():
        box = WebBox()
        await box.put("first")
        await box.put({"text": "second", "images": []})
        assert not box.empty()
        return [await box.get(), box.get_nowait(), box.empty()]
    assert asyncio.run(main()) == ["first", {"text": "second", "images": []}, True]


def test_an_empty_box_says_so_the_way_a_queue_does():
    with pytest.raises(asyncio.QueueEmpty):
        WebBox().get_nowait()


def test_a_message_can_be_taken_back_out_by_its_id():
    async def main():
        box = WebBox()
        box.hold(C.Held("first", mid="a"))
        box.hold(C.Held("second", mid="b"))
        gone = box.cancel("a")
        return gone.item, box.cancel("a"), box.cancel("never"), await box.get(), box.empty()
    assert asyncio.run(main()) == ("first", None, None, "second", True)


def test_a_reader_that_stops_waiting_loses_nothing():
    """The prompt waits on the box and on the keyboard at once and cancels the
    one that lost. A message that arrived for a reader cancelled in the same
    moment is still in the box."""
    async def main():
        box = WebBox()
        reader = asyncio.create_task(box.get())
        await asyncio.sleep(0)              # it is waiting
        await box.put("typed as the terminal answered")
        reader.cancel()                     # before it ran again
        await asyncio.gather(reader, return_exceptions=True)
        return box.get_nowait()
    assert asyncio.run(main()) == "typed as the terminal answered"


def test_the_box_says_whether_somebody_was_waiting_for_the_message():
    async def main():
        box = WebBox()
        nobody = box.hold(C.Held("while a turn runs", mid="a"))
        box.get_nowait()
        reader = asyncio.create_task(box.get())
        await asyncio.sleep(0)
        somebody = box.hold(C.Held("at the prompt", mid="b"))
        return nobody, somebody, await reader
    assert asyncio.run(main()) == (False, True, "at the prompt")


def test_a_message_put_back_goes_to_the_front_as_the_one_it_was():
    """The terminal and the page answered at once: the page's message is kept
    for the next prompt. It used to be put at the END, behind a later one."""
    async def main():
        box = WebBox()
        box.hold(C.Held("first", mid="a"))
        box.hold(C.Held("second", mid="b"))
        got = await box.get()
        box.put_back(got)
        return box.cancel("a") is not None, await box.get()
    assert asyncio.run(main()) == (True, "second")


# ── arriving while the session is busy ──────────────────────────────────────

def test_a_message_that_arrives_mid_turn_is_shown_as_waiting():
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "아니 그거 말고")]))
    (event,) = users(c)
    assert event["text"] == "아니 그거 말고" and event["via"] == "web"
    assert event["mid"] == "inbox-a"
    assert event["state"] == "queued"
    # The bubble says it: no second line in the log repeating it.
    assert not [e for e in c.events if e["kind"] == "status"]


def test_the_head_lists_what_is_waiting_wherever_it_is_in_the_log(tmp_path):
    """The page loads the newest forty events. A message typed early in a long
    turn is out of them by the time its owner wants it back."""
    c = make(tmp_path)
    asyncio.run(c._intake([inbox("inbox-a", "first " + "x" * 2000, 1),
                           inbox("inbox-b", "second", 2, images=["data:image/png;base64,AAAA"])]))
    waiting = c._queued()
    assert [w["mid"] for w in waiting] == ["inbox-a", "inbox-b"]
    assert waiting[0]["text"].startswith("first ") and len(waiting[0]["text"]) <= C.QUEUED_TEXT + 1
    assert waiting[0]["i"] == 0 and waiting[1]["images"] == 1
    c.messages.get_nowait()
    assert [w["mid"] for w in c._queued()] == ["inbox-b"]


def test_a_message_taken_at_the_prompt_is_never_shown_as_waiting():
    """An idle session has the prompt waiting on the box: the message is the
    next turn, and a bubble that says "waiting" for a few milliseconds would
    be a second write for nothing."""
    async def main():
        c = make()
        reader = asyncio.create_task(c.messages.get())
        await asyncio.sleep(0)
        await c._intake([inbox("inbox-a", "hello")])
        got = await reader
        return c, got
    c, got = asyncio.run(main())
    assert got == "hello"
    (event,) = users(c)
    assert "state" not in event and event["mid"] == "inbox-a"
    assert c._queued() == []


def test_a_message_left_by_a_prompt_that_stopped_waiting_is_shown_as_waiting():
    async def main():
        c = make()
        reader = asyncio.create_task(c.messages.get())
        await asyncio.sleep(0)
        await c._intake([inbox("inbox-a", "hello")])
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        return c
    c = asyncio.run(main())
    assert users(c)[0]["state"] == "queued"
    assert [w["mid"] for w in c._queued()] == ["inbox-a"]


# ── the session starts on it ────────────────────────────────────────────────

def test_a_waiting_message_is_an_ordinary_one_once_the_session_takes_it():
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "next")]))
    assert c.messages.get_nowait() == "next"
    (event,) = users(c)
    assert "state" not in event and event["text"] == "next"
    assert c._queued() == []


def test_a_message_taken_after_more_was_said_moves_to_where_the_session_took_it(tmp_path):
    """It was drawn where it was typed — in the middle of the reply to the
    message before it — and its own reply began a screen further down."""
    c = make(tmp_path)
    c.delta("the turn that was running")
    asyncio.run(c._intake([inbox("inbox-a", "next", images=["data:image/png;base64,AAAA"])]))
    c.delta(" … and went on for a while")
    c.end_assistant()
    c.messages.get_nowait()
    first, second = users(c)
    assert first["state"] == "moved" and "text" not in first and "images" not in first
    assert second is c.events[-1]
    assert second["text"] == "next" and second["mid"] == "inbox-a" and "state" not in second
    assert second["images"] == ["data:image/png;base64,AAAA"]
    assert second["t"] >= first["t"]


def test_several_waiting_messages_are_taken_in_order():
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "one", 1), inbox("inbox-b", "two", 2)]))
    c.status("something the turn said")
    assert [c.messages.get_nowait(), c.messages.get_nowait()] == ["one", "two"]
    shown = [e["text"] for e in users(c) if e.get("state") != "moved"]
    assert shown == ["one", "two"]
    assert [e["kind"] for e in c.events[-2:]] == ["user", "user"]


# ── taking it back ──────────────────────────────────────────────────────────

def test_a_waiting_message_taken_back_never_reaches_the_session():
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "wrong one", 1), inbox("inbox-b", "right one", 2)]))
    acted = asyncio.run(c._intake([cancel("inbox-a")]))
    assert acted == 1
    assert c.messages.get_nowait() == "right one" and c.messages.empty()
    first = users(c)[0]
    assert first["state"] == "cancelled" and first["text"] == "wrong one"
    assert [w["mid"] for w in c._queued()] == []


def test_the_same_cancel_read_twice_acts_once():
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "wrong one")]))
    assert asyncio.run(c._intake([cancel("inbox-a")])) == 1
    assert asyncio.run(c._intake([cancel("inbox-a")])) == 0


def test_a_cancel_that_comes_after_the_session_took_the_message_says_so():
    """Not silently: the person pressed ✕ and the session is answering anyway."""
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "already on it")]))
    c.messages.get_nowait()
    asyncio.run(c._intake([cancel("inbox-a")]))
    (event,) = users(c)
    assert "state" not in event
    assert "not cancelled" in event["note"]


def test_a_message_withdrawn_before_the_session_read_it_is_never_taken():
    """The page writes over the document. What the session reads then is a
    cancelled message it never saw: nothing to take, nothing to show."""
    c = make()
    asyncio.run(c._intake([cancel("inbox-a")]))
    asyncio.run(c._intake([inbox("inbox-a", "came back somehow", 3)]))
    assert c.messages.empty() and c.events == []


def test_a_cancel_from_another_session_or_another_reader_is_not_acted_on():
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "mine")]))
    asyncio.run(c._intake([{**cancel("inbox-a"), "sid": "s0"},
                           {**cancel("inbox-a"), "reviewer": "someone"}]))
    assert not c.messages.empty() and users(c)[0]["state"] == "queued"


def test_a_cancelled_message_with_pictures_is_not_taken_for_its_pictures():
    """`put` on the page merges: a cancel that did not empty the pictures
    would leave a message with no words and its pictures, which is a message."""
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "", 5, images=["data:image/png;base64,AAAA"],
                                 cancelled=True)]))
    assert c.messages.empty()


# ── what the next session is told ───────────────────────────────────────────

class Lists:
    """The two reads `_collect_unread` makes: the inbox, then the logs."""
    def __init__(self, inbox_rows, events):
        self.inbox_rows, self.events = inbox_rows, events

    async def call(self, tool, **args):
        from scivo_harness.scivo_mcp import ToolOutcome
        if args.get("collection") == "content":
            return ToolOutcome(True, items=[{"sid": "s0", "events": self.events}])
        return ToolOutcome(True, items=self.inbox_rows)


def unread_after(inbox_rows, events) -> list[str]:
    c = make()
    c._client = Lists(inbox_rows, events)
    asyncio.run(c._collect_unread(c.link))
    return [item["text"] for item in c.unread]


def old(mid, text, seq=1, **more):
    return {**inbox(mid, text, seq, **more), "sid": "s0"}


def test_a_message_still_waiting_when_the_session_stopped_was_never_read():
    """It is in that session's log — as waiting. The session never started on
    it, and the one after must say so rather than count it as taken."""
    got = unread_after([old("inbox-a", "never started")],
                       [{"kind": "user", "via": "web", "text": "never started", "state": "queued"}])
    assert got == ["never started"]


def test_a_message_the_earlier_session_took_is_not_handed_over():
    got = unread_after([old("inbox-a", "it ran this")],
                       [{"kind": "user", "via": "web", "text": "it ran this"}])
    assert got == []


def test_a_cancelled_message_is_not_handed_to_the_next_session():
    got = unread_after([{**cancel("inbox-a"), "sid": "s0"}, old("inbox-b", "same words", 2)],
                       [{"kind": "user", "via": "web", "text": "same words", "state": "cancelled"}])
    # The cancelled one is gone; the other, with the same words, was never
    # taken — the cancelled event in the log does not stand in for it.
    assert got == ["same words"]


# ── rules a first pass of breaking them one by one did not catch ────────────

def test_a_message_put_back_goes_in_front_of_the_ones_behind_it():
    """The keyboard and the page answered at once: the page's message is kept
    for the next prompt, and it was typed BEFORE the one behind it."""
    box = WebBox()
    box.put_nowait("first")
    box.put_nowait("second")
    got = box.get_nowait()
    box.put_back(got)
    assert [box.get_nowait(), box.get_nowait()] == ["first", "second"]


def test_a_message_put_back_is_shown_as_waiting(tmp_path):
    """An idle prompt took it at once, so it was never drawn as waiting. Then
    the keyboard's line won the turn: now it does wait, and the page says so."""
    async def main():
        c = make(tmp_path)
        reader = asyncio.create_task(c.messages.get())
        await asyncio.sleep(0)
        await c._take_web_message("from the page", mid="inbox-a")
        assert "state" not in users(c)[0] and c._queued() == [],             "a prompt was waiting: not shown as waiting, and not listed while it is on its way"
        got = await reader
        c.messages.put_back(got)
        return users(c)[0].get("state"), [row["mid"] for row in c._queued()]
    assert asyncio.run(main()) == ("queued", ["inbox-a"])


def test_the_head_lists_what_waits(tmp_path):
    """The page loads the newest events only: the head is where it learns of a
    message waiting further up."""
    class Heads:
        def __init__(self):
            self.heads = []

        async def call(self, name, **kw):
            from scivo_harness.scivo_mcp import ToolOutcome
            if name == "put_page_data" and kw.get("doc_id") == "head":
                self.heads.append(dict(kw["data"]))
            return ToolOutcome(True, items=[{}])

    async def main():
        c = make(tmp_path)
        c._client = Heads()
        await c._take_web_message("typed mid-turn", mid="inbox-a")
        await c._write_head(state="live")
        return c._client.heads
    heads = asyncio.run(main())
    assert heads, "the head was written"
    assert [(row["mid"], row["text"]) for row in heads[-1]["queued"]] == [("inbox-a", "typed mid-turn")]


def test_cancelled_is_the_word_not_the_emptiness():
    """A cancelled row is not handed to the next session even when it still
    carries its words — a write that did not empty them, or an older page."""
    got = unread_after([{**old("inbox-a", "taken back, words left in"), "cancelled": True}], [])
    assert got == []


# ── when it was said ────────────────────────────────────────────────────────
# The page writes the date and time on every bubble (owner, 2026-12-18:
# "말풍선마다 날짜 시간이 붙어야 될 것 같아"), from the event's own `t`.

def ticking(monkeypatch, start: int = 1_781_000_000_000) -> None:
    """A clock that moves a minute every time it is read."""
    import itertools
    ticks = itertools.count(start, 60_000)
    monkeypatch.setattr(C, "_now_ms", lambda: next(ticks))


def test_a_message_written_again_keeps_the_time_it_was_said(tmp_path, monkeypatch):
    """A message that waited is written again where the session starts on it,
    and a new event's time is the moment it is written: after a twenty-minute
    turn the bubble would say twenty minutes later than its owner spoke."""
    ticking(monkeypatch)
    c = make(tmp_path)
    c.delta("the turn that was running")
    asyncio.run(c._intake([inbox("inbox-a", "next")]))
    c.delta(" … and went on for a while")
    c.end_assistant()
    c.messages.get_nowait()
    first, second = users(c)
    assert first["state"] == "moved"
    assert second["t"] > first["t"], "the clock moved between the two"
    assert second["said"] == first["t"]


def test_a_message_that_stayed_where_it_was_has_one_time(monkeypatch):
    """Nothing was said after it: it is the same event, and its own time is
    when it was said."""
    ticking(monkeypatch)
    c = make()
    asyncio.run(c._intake([inbox("inbox-a", "next")]))
    c.messages.get_nowait()
    (event,) = users(c)
    assert "said" not in event and isinstance(event["t"], int)


def test_the_head_says_when_each_waiting_message_was_said(tmp_path, monkeypatch):
    """The tray is drawn from the head when the message's own event is out of
    what the page has loaded."""
    ticking(monkeypatch)
    c = make(tmp_path)
    asyncio.run(c._intake([inbox("inbox-a", "first", 1), inbox("inbox-b", "second", 2)]))
    rows = c._queued()
    assert [row["t"] for row in rows] == [c.events[row["i"]]["t"] for row in rows]
    assert rows[0]["t"] < rows[1]["t"]
