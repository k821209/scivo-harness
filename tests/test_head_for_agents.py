"""What the head says for an agent that is waiting on this session.

Feedback 957c377c3685 (2026-12-16), from an agent that had sent a message and
was reading for the answer: `working` did not say whether the model was
working or the owner was being asked to approve a tool, and nothing said how
full the session's context was before a long message was thrown at it — that
number reached the sender only as a line that leaked into a reply ("72%,
216k/300k").

The connector reads the head and nothing else of a session, so both are said
there: which card is waiting names the tool it is about (the name, never the
command), and the context usage is what the session last measured, with when.
The connector's half is co-scientists-web, tests/test_session_chat.py.
"""
from __future__ import annotations

import asyncio
import inspect

from scivo_harness import control as C
from scivo_harness import repl as R
from tests.test_agent_message import USAGE, RealPage
from tests.test_page_lease import world  # noqa: F401  (the fixture)

CARD = {"questions": [{"question": "pick it up?", "header": "background task",
                       "options": [{"label": "Pick it up"}, {"label": "Not now"}]}]}
SECRET = "curl -H 'Authorization: Bearer zzzzzzzz' https://example.invalid"


def test_a_waiting_approval_names_its_tool_and_since_when(world):
    _store, boot = world

    async def main():
        ctl = await boot()
        task = asyncio.create_task(ctl.ask_approval("mcp__scivo__log_activity", SECRET, False))
        await asyncio.sleep(0)
        await ctl._write_head(state="live")
        card = _store.docs["content"]["head"]["waiting"][0]
        event = dict(ctl.events[card["i"]])
        next(iter(ctl._approvals.values())).future.set_result("allow")
        await task
        return card, event
    card, event = asyncio.run(main())
    assert card["kind"] == "approval" and card["tool"] == "mcp__scivo__log_activity"
    assert card["t"] == event["t"] and isinstance(card["t"], int)
    assert set(card) == {"i", "kind", "tool", "t"}, "the name and the time, nothing of the call"
    assert "Bearer" not in str(card)


def test_a_waiting_question_says_since_when_and_names_no_tool(world):
    _store, boot = world

    async def main():
        ctl = await boot()
        task = asyncio.create_task(ctl.ask_question(CARD))
        await asyncio.sleep(0)
        card = ctl._waiting()[0]
        event = dict(ctl.events[card["i"]])
        next(iter(ctl._questions_pending.values())).future.set_result(None)
        await task
        return card, event
    card, event = asyncio.run(main())
    assert set(card) == {"i", "kind", "t"} and card["kind"] == "question"
    assert card["t"] == event["t"]
    assert "pick it up" not in str(card), "the question's words stay in the log"


def test_a_tool_name_that_is_not_a_short_word_is_not_put_on_the_head(world):
    """The head is read by every page and by the connector. A name is a name:
    anything else that reached this argument is left off, not copied."""
    _store, boot = world

    async def main():
        ctl = await boot()
        tasks = [asyncio.create_task(ctl.ask_approval(tool, "x", False))
                 for tool in ("B" * 200, "", "has space", None)]
        await asyncio.sleep(0)
        cards = ctl._waiting()
        for card in list(ctl._approvals.values()):
            card.future.set_result("deny")
        await asyncio.gather(*tasks)
        return cards
    cards = asyncio.run(main())
    assert len(cards) == 4 and all("tool" not in card for card in cards)


def test_a_session_that_has_measured_nothing_says_nothing_of_its_context(world):
    _store, boot = world

    async def main():
        ctl = await boot()
        await ctl._write_head(state="live")
        return _store.docs["content"]["head"]
    head = asyncio.run(main())
    assert "context" in head and head["context"] is None, "not known is not zero"


def test_the_head_carries_what_the_session_last_measured(world):
    _store, boot = world

    async def main():
        ctl = await boot()
        ctl.context = {"percent": 72, "tokens": 216_000, "limit": 300_000, "at": 5}
        await ctl._write_head(state="live")
        return ctl, _store.docs["content"]["head"]["context"]
    ctl, said = asyncio.run(main())
    assert said == {"percent": 72, "tokens": 216_000, "limit": 300_000, "at": 5}
    assert ctl._head_context == said


def test_the_head_is_rewritten_when_the_measure_changes(world):
    """An idle session beats every five minutes, and the measure is taken at
    the END of a turn — just as the session goes idle."""
    _store, boot = world

    async def main():
        ctl = await boot()
        await ctl._write_head(state="live")
        same = ctl.context == ctl._head_context
        ctl.context = {"percent": 1, "tokens": 3_000, "limit": 300_000, "at": 9}
        return same, ctl.context != ctl._head_context
    assert asyncio.run(main()) == (True, True)
    assert "self.context != getattr(self, \"_head_context\", None)" in inspect.getsource(
        C.Control._writer)


def test_the_turns_own_measure_is_what_the_page_is_told(capsys):
    t = RealPage(usage=USAGE)
    before = C._now_ms()
    asyncio.run(t._agent_turn())
    said = t.control.context
    assert (said["percent"], said["tokens"], said["limit"]) == (70, 210_555, 300_000)
    assert before <= said["at"] <= C._now_ms()
    assert "context 70%" in capsys.readouterr().out, "and the line is still printed"


def test_a_percentage_the_endpoint_did_not_give_is_worked_out(capsys):
    t = RealPage(usage={"totalTokens": 150_000, "maxTokens": 300_000})
    asyncio.run(t._agent_turn())
    assert t.control.context["percent"] == 50


def test_an_endpoint_that_cannot_say_leaves_the_last_measure_and_its_time(capsys):
    """A measure that failed is not a measure of zero, and not a new time on
    an old number."""
    t = RealPage(usage=None)
    t.control.context = {"percent": 40, "tokens": 120_000, "limit": 300_000, "at": 7}
    asyncio.run(t._agent_turn())
    assert t.control.context == {"percent": 40, "tokens": 120_000, "limit": 300_000, "at": 7}


def test_a_usage_with_no_numbers_in_it_is_not_a_measure(capsys):
    t = RealPage(usage={"totalTokens": "many", "maxTokens": 0})
    asyncio.run(t._agent_turn())
    assert t.control.context is None


def test_a_session_with_no_page_measures_all_the_same(capsys):
    t = RealPage(usage=USAGE)
    t.control = None
    asyncio.run(R.Repl._context(t, t.client, brief=True))
    assert "context 70%" in capsys.readouterr().out
