"""A waiting message can be handed to the turn that is running ("Send now").

User, 2026-12-30: a message typed during a turn waited for the turn to end,
where other harnesses put it into the conversation between the model's steps.
Asked which to have, the answer was the button: the default stays the queue —
a second task typed while the first runs must not be mixed into it — and one
press on a waiting bubble sends that message into the running turn.

What that rests on was measured the same day (CLI 2.1.358, three trials on the
small model): a prompt written during a turn is read with the next tool result
and answered by that turn, whose result names both prompts; with no tool call
left the turn ends without it and the CLI answers it as the next turn, at
once; and a turn stopped after it was written is followed by a turn on it.
"""
from __future__ import annotations

import asyncio
import types

import pytest

import scivo_harness.repl as repl_mod
from scivo_harness import control as C
from scivo_harness.control import AGENT, OWNER, Control
from scivo_harness.pump import MessagePump
from scivo_harness.repl import Repl, _prompts_answered


class Nobody:
    """A client that is there (the page is up) and is never asked."""


def make() -> Control:
    c = Control(config=types.SimpleNamespace(root=None), project_name="p",
                project_id="pid", model="m", sid="s1")
    c.link, c._client = C.Link("pub", "url"), Nobody()
    return c


def inbox(mid: str, text: str, seq: int = 1, **more) -> dict:
    return {"doc": "inbox", "id": mid, "seq": seq, "text": text,
            "reviewer": OWNER, "sid": "s1", **more}


def now(mid: str, seq: int = 50, **more) -> dict:
    """What the page writes when "Send now" is pressed on a waiting bubble."""
    return {"doc": "now", "id": "now-" + mid, "mid": mid, "seq": seq,
            "reviewer": OWNER, "sid": "s1", **more}


def users(c: Control) -> list[dict]:
    return [e for e in c.events if e["kind"] == "user"]


def taking(c: Control, answer: str = "") -> list:
    """A session side that takes whatever it is handed, as the real one does:
    the message leaves the box and is written again as an ordinary one."""
    handed: list = []

    async def on_now(held):
        handed.append(held)
        if not answer:
            c.messages.cancel(held.mid)
            c.now_taken(held)
        return answer

    c.on_now = on_now
    return handed


# ── the session's side of the page's request ────────────────────────────────

def test_a_waiting_message_is_handed_to_the_turn_that_is_running():
    c = make()
    handed = taking(c)
    c.waiting = True
    asyncio.run(c._intake([inbox("inbox-a", "아니 그거 말고 표로")]))
    assert users(c)[0]["state"] == "queued"
    acted = asyncio.run(c._intake([now("inbox-a")]))
    assert acted == 1
    assert [h.mid for h in handed] == ["inbox-a"]
    assert c.messages.empty()
    (event,) = [e for e in users(c) if e.get("state") != "moved"]
    assert event["text"] == "아니 그거 말고 표로"
    assert event.get("now") is True and "state" not in event


def test_the_same_request_read_twice_acts_once():
    c = make()
    handed = taking(c)
    c.waiting = True
    asyncio.run(c._intake([inbox("inbox-a", "one")]))
    assert asyncio.run(c._intake([now("inbox-a")])) == 1
    assert asyncio.run(c._intake([now("inbox-a")])) == 0
    assert len(handed) == 1


def test_a_request_raises_the_mark_a_polling_session_reads_from():
    c = make()
    taking(c)
    c.waiting = True
    asyncio.run(c._intake([inbox("inbox-a", "one", seq=10), now("inbox-a", seq=77)]))
    assert c._inbox_watermark == 77


@pytest.mark.parametrize("setup, word", [
    (lambda c: setattr(c, "waiting", False), "no turn is running"),
    (lambda c: setattr(c, "now_ok", False), "started by an agent's message"),
    (lambda c: setattr(c, "on_now", None), "cannot hand a message"),
])
def test_what_is_not_handed_over_stays_next_in_line_and_says_why(setup, word):
    c = make()
    handed = taking(c)
    c.waiting = True
    asyncio.run(c._intake([inbox("inbox-a", "one")]))
    setup(c)
    asyncio.run(c._intake([now("inbox-a")]))
    assert handed == []
    assert [h.mid for h in c.messages.waiting()] == ["inbox-a"]
    (event,) = users(c)
    assert event["state"] == "queued"
    assert word in event["note"] and "waits its turn" in event["note"]


def test_the_sessions_own_refusal_is_the_reason_given():
    c = make()
    taking(c, answer="a line that starts with / is a command")
    c.waiting = True
    asyncio.run(c._intake([inbox("inbox-a", "/update")]))
    asyncio.run(c._intake([now("inbox-a")]))
    assert [h.mid for h in c.messages.waiting()] == ["inbox-a"]
    assert "is a command" in users(c)[0]["note"]


def test_a_refused_request_can_be_made_again():
    c = make()
    handed = taking(c)
    asyncio.run(c._intake([inbox("inbox-a", "one")]))     # held: a card is up, say
    asyncio.run(c._intake([now("inbox-a", seq=50)]))      # no turn is running
    assert handed == []
    c.waiting = True
    assert asyncio.run(c._intake([now("inbox-a", seq=60)])) == 1
    assert [h.mid for h in handed] == ["inbox-a"]


def test_an_agents_message_is_never_joined_to_a_turn(tmp_path):
    c = make()
    handed = taking(c)
    c.waiting = True
    c.agents_ok = True
    c._take_agent_message({"doc": AGENT, "id": "m-1", "seq": 5, "text": "do this",
                           "from": "someone", "sent": C._now_ms(), "reviewer": AGENT, "sid": "s1"})
    assert [h.mid for h in c.messages.waiting()] == ["m-1"], "the agent's message was not taken in"
    asyncio.run(c._intake([now("m-1")]))
    assert handed == []
    assert [h.mid for h in c.messages.waiting()] == ["m-1"]


def test_a_request_for_a_message_that_already_left_says_nothing():
    c = make()
    handed = taking(c)
    c.waiting = True
    asyncio.run(c._intake([now("inbox-gone")]))
    assert handed == [] and c.events == []


def test_a_request_from_another_session_or_another_reader_is_not_acted_on():
    c = make()
    handed = taking(c)
    c.waiting = True
    asyncio.run(c._intake([inbox("inbox-a", "one")]))
    asyncio.run(c._intake([now("inbox-a", sid="s0"), now("inbox-a", reviewer="guest")]))
    assert handed == []


def test_the_head_offers_it_only_where_it_can_work():
    c = make()
    assert c.takes_now() is False                  # no turn, nobody to hand it to
    taking(c)
    assert c.takes_now() is False                  # no turn
    c.waiting = True
    assert c.takes_now() is True
    c.now_ok = False                               # an agent's turn
    assert c.takes_now() is False


def test_the_head_row_of_a_waiting_message_carries_why_it_was_not_sent():
    c = make()
    taking(c)
    asyncio.run(c._intake([inbox("inbox-a", "one")]))
    asyncio.run(c._intake([now("inbox-a")]))       # no turn is running
    (row,) = c._queued()
    assert "no turn is running" in row["note"]


# ── the session loop: writing it in, and reading the turn to its real end ───

def test_a_result_names_the_prompts_its_turn_took_in():
    r = types.SimpleNamespace(user_message_uuid="a", user_message_uuids=["a", "b"])
    assert _prompts_answered(r) == {"a", "b"}
    assert _prompts_answered(types.SimpleNamespace(user_message_uuid="a")) == {"a"}
    # An older CLI, or a turn that was stopped: nothing is claimed.
    assert _prompts_answered(types.SimpleNamespace()) == set()
    assert _prompts_answered(types.SimpleNamespace(user_message_uuids=None,
                                                   user_message_uuid=None)) == set()


def _hand_stub(agent: str = ""):
    c = make()
    c.waiting = True
    written: list = []

    async def query(prompt):
        async for message in prompt:
            written.append(message)

    stub = types.SimpleNamespace(
        control=c, client=types.SimpleNamespace(query=query), said=[], _now_open=set(),
        session=types.SimpleNamespace(rails=types.SimpleNamespace(agent=agent)))
    stub._say = stub.said.append
    stub._hand_now = Repl._hand_now.__get__(stub)
    c.on_now = stub._hand_now
    return stub, c, written


def test_the_message_is_written_to_the_cli_with_an_id_and_leaves_the_box():
    stub, c, written = _hand_stub()
    asyncio.run(c._intake([inbox("inbox-a", "표 말고 그림으로")]))
    asyncio.run(c._intake([now("inbox-a")]))
    (message,) = written
    assert message["type"] == "user"
    assert message["message"] == {"role": "user", "content": "표 말고 그림으로"}
    assert message["uuid"] and stub._now_open == {message["uuid"]}
    assert c.messages.empty()
    assert any("sent into this turn" in line for line in stub.said)


def test_a_command_is_not_sent_into_a_turn():
    stub, c, written = _hand_stub()
    asyncio.run(c._intake([inbox("inbox-a", "  /update")]))
    asyncio.run(c._intake([now("inbox-a")]))
    assert written == [] and stub._now_open == set()
    assert [h.mid for h in c.messages.waiting()] == ["inbox-a"]
    assert "command" in users(c)[0]["note"]


def test_the_owners_message_is_not_sent_into_an_agents_turn():
    stub, c, written = _hand_stub(agent="someone")
    asyncio.run(c._intake([inbox("inbox-a", "one")]))
    asyncio.run(c._intake([now("inbox-a")]))
    assert written == [] and [h.mid for h in c.messages.waiting()] == ["inbox-a"]
    assert "agent" in users(c)[0]["note"]


def test_a_write_that_fails_puts_the_message_back_at_the_front():
    stub, c, written = _hand_stub()

    async def broken(prompt):
        raise ConnectionError("gone")

    stub.client.query = broken
    asyncio.run(c._intake([inbox("inbox-a", "one", seq=1), inbox("inbox-b", "two", seq=2)]))
    asyncio.run(c._intake([now("inbox-b")]))
    assert [h.mid for h in c.messages.waiting()] == ["inbox-b", "inbox-a"]
    assert stub._now_open == set()
    notes = {e["mid"]: e.get("note", "") for e in users(c)}
    assert "could not be written" in notes["inbox-b"]


def _result(*answers: str):
    r = repl_mod.ResultMessage()
    r.user_message_uuid = answers[0] if answers else None
    r.user_message_uuids = list(answers)
    return r


async def _run_turn(monkeypatch, feed_plan):
    """One real `_turn` over a real pump. `feed_plan(stub, feed)` is called
    when the turn's own prompt is written, and says what the CLI answers."""
    feed: asyncio.Queue = asyncio.Queue()

    class Source:
        def __aiter__(self):
            return self

        async def __anext__(self):
            return await feed.get()

    pump = MessagePump(Source(), lambda m: None)
    await pump.start()
    results: list = []
    stub = types.SimpleNamespace(
        pump=pump, control=None, attachments=[], said=[], _stopping=False, _last_output=0.0,
        _typed_ahead="", _now_open=set(), skills=(),
        session=types.SimpleNamespace(rails=types.SimpleNamespace(new_turn=lambda: None, looping=None)))
    stub._say = stub.said.append
    stub._heartbeat = lambda: asyncio.sleep(3600)
    stub._context = lambda client, brief: asyncio.sleep(0)
    stub._on_result = results.append
    stub._clear_activity = lambda: None
    stub._turn = Repl._turn.__get__(stub)

    async def query(line):
        await feed_plan(stub, feed)

    client = types.SimpleNamespace(query=query, interrupt=lambda: asyncio.sleep(0))
    await asyncio.wait_for(stub._turn(client, "the turn's own prompt"), 10)
    return stub, results


def test_a_turn_that_answered_the_message_in_it_ends_at_its_one_result(monkeypatch):
    async def plan(stub, feed):
        stub._now_open.add("sent-now")
        feed.put_nowait(_result("first", "sent-now"))

    stub, results = asyncio.run(_run_turn(monkeypatch, plan))
    assert len(results) == 1 and stub._now_open == set()
    assert not any("answered next" in line for line in stub.said)


def test_a_turn_that_ended_without_it_is_read_on_to_the_turn_that_answers_it(monkeypatch):
    async def plan(stub, feed):
        stub._now_open.add("sent-now")
        feed.put_nowait(_result("first"))            # no tool call was left to read it at
        feed.put_nowait(_result("sent-now"))         # the CLI's own next turn

    stub, results = asyncio.run(_run_turn(monkeypatch, plan))
    assert len(results) == 2 and stub._now_open == set()
    assert any("answered next" in line for line in stub.said)


def test_a_stopped_turn_names_nothing_and_the_message_is_still_waited_for(monkeypatch):
    async def plan(stub, feed):
        stub._now_open.add("sent-now")
        feed.put_nowait(_result())                   # stopped: it names no prompt
        feed.put_nowait(_result("sent-now"))

    stub, results = asyncio.run(_run_turn(monkeypatch, plan))
    assert len(results) == 2


def test_an_ordinary_turn_still_ends_at_its_first_result(monkeypatch):
    async def plan(stub, feed):
        feed.put_nowait(_result("first"))

    stub, results = asyncio.run(_run_turn(monkeypatch, plan))
    assert len(results) == 1


def test_a_cli_that_never_answers_the_message_does_not_hold_the_turn_for_ever(monkeypatch):
    monkeypatch.setattr(repl_mod, "NOW_OWED_SILENCE", 0.2)

    async def plan(stub, feed):
        stub._now_open.add("sent-now")
        feed.put_nowait(_result("first"))

    stub, results = asyncio.run(_run_turn(monkeypatch, plan))
    assert len(results) == 1 and stub._now_open == set()
    assert any("no answer" in line for line in stub.said)


def test_a_write_that_failed_after_the_turn_ended_lets_the_turn_go(monkeypatch):
    async def plan(stub, feed):
        stub._now_open.add("sent-now")
        feed.put_nowait(_result("first"))

        async def fail_later():
            await asyncio.sleep(0.3)
            stub._now_open.discard("sent-now")       # what `_hand_now` does when the write raises
        asyncio.get_running_loop().create_task(fail_later())

    stub, results = asyncio.run(_run_turn(monkeypatch, plan))
    assert len(results) == 1
    assert not any("no answer" in line for line in stub.said)


# ── the page ────────────────────────────────────────────────────────────────

def test_the_page_writes_the_request_beside_the_message_not_over_it():
    from pathlib import Path

    page = (Path(C.__file__).parent / "control_page.html").read_text()
    assert 'C.put("responses", "now-" + mid, { doc: "now", sid: S.sid, mid, seq: Date.now() })' in page
    # Offered from what the head says, and never on an agent's message.
    assert "head.takes_now === true" in page
    assert "if (!row.agent) {" in page


def test_a_message_that_left_for_its_own_turn_meanwhile_is_not_written_twice():
    from scivo_harness.control import Held

    stub, c, written = _hand_stub()
    gone = Held("이미 다음 턴으로 간 메시지", "inbox-z")      # not in the box any more
    assert asyncio.run(stub._hand_now(gone)) == ""
    assert written == [] and stub._now_open == set()
