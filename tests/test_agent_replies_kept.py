"""What an agent is told of a message outlives the session that took it.

Feedback 1fde65ce1056 (2026-12-26). An agent sent a session a long job, read a
report part-way through, and came back hours later to "no message … is held in
this project": the session had been replaced, and a session that takes a page
over clears the one before it — log, inbox, and the agents' messages and their
answers with them. The new session took no agents' messages, said nothing of
why, and nothing told the agent whether the old one had been working or idle.

The owner, of four things recommended from that report (2026-12-27): "추천대로".

1. An answer is kept through a change of session, for a week; a message the
   old session was still working on is closed with that said.
2. The answer is the last thing the session said in the turn — and what it
   said before that in the same turn can be read too.
3. The head says whether a turn is running.
4. A session that starts taking no agents' messages says why, where an agent
   has been writing to this page or the switch file is held back.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import time
import types

import pytest

from scivo_harness import control as C
from scivo_harness.control import AGENT, Control


class Store:
    """The page's documents, as the MCP's three tools read and write them."""

    def __init__(self):
        self.docs: dict[tuple[str, str], dict] = {}
        self.calls: list[tuple] = []
        self.refuse: set[str] = set()

    def put(self, collection: str, doc_id: str, data: dict) -> None:
        self.docs[(collection, doc_id)] = dict(data)

    def of(self, collection: str) -> dict[str, dict]:
        return {i: d for (c, i), d in self.docs.items() if c == collection}

    async def call(self, name, **kw):
        from scivo_harness.scivo_mcp import ToolOutcome
        self.calls.append((name, kw.get("collection", "responses"), kw.get("doc_id")))
        if name in self.refuse or f"{name}:{kw.get('collection', 'responses')}" in self.refuse:
            return ToolOutcome(ok=False, error="offline")
        if name == "list_responses":
            return ToolOutcome(ok=True, items=[
                {"id": i, **d} for i, d in self.of(kw.get("collection", "responses")).items()])
        if name == "put_page_data":
            self.put(kw["collection"], kw["doc_id"], kw["data"])
        elif name == "clear_page_data":
            for key in [k for k in self.docs if k[0] == kw["collection"]
                        and kw.get("doc_id") in (None, k[1])]:
                del self.docs[key]
        return ToolOutcome(ok=True, items=[])


def make(store=None, sid: str = "s2", root=None, agents: bool = True) -> Control:
    c = Control(config=types.SimpleNamespace(root=root), project_name="p",
                project_id="pid", model="m", sid=sid)
    c.link, c._client = C.Link("pub", "url"), store or Store()
    c.agents_ok = agents
    return c


def agent(mid: str, text: str = "do it", sid: str = "s2", **more) -> dict:
    return {"doc": "agent", "id": mid, "seq": 1, "text": text, "from": "talon",
            "reviewer": AGENT, "sid": sid, "sent": int(time.time() * 1000), **more}


def said(mid: str, state: str, sid: str = "s1", ago_h: float = 1, **more) -> dict:
    return {"doc": "reply", "mid": mid, "sid": sid, "state": state, "from": "talon",
            "at": int((time.time() - ago_h * 3600) * 1000), **more}


def turn_over(c: Control, store: Store) -> None:
    """What a session's start does with the page it takes: look, clear, put back."""
    async def main():
        await c._keep_replies(c.link)
        await c._clear_previous_sessions(c.link)
        await c._put_kept_replies(c.link)
    asyncio.run(main())


# ── 1. an answer outlives the session ──────────────────────────────────

def test_a_reply_is_written_where_the_next_session_does_not_clear():
    async def main():
        store = Store()
        c = make(store)
        await c._intake([agent("a1")])
        await c._flush()
        return store
    store = asyncio.run(main())
    assert store.of(C.REPLIES)["reply-a1"]["state"] == "waiting"
    assert not [i for i in store.of("content") if i.startswith("reply-")]
    # The three a new session clears, and this is not one of them.
    assert C.REPLIES not in C.CLEARED_AT_START


def test_an_answer_of_the_session_before_is_still_there_after_the_page_changes_hands():
    store = Store()
    store.put(C.REPLIES, "reply-a1", said("a1", "answered", text="Done: 61 s, verified."))
    store.put("content", "log-s1-0000", {"sid": "s1", "events": [{"i": 0}]})
    store.put("responses", "agent-a1", agent("a1", sid="s1"))
    turn_over(make(store), store)
    assert store.of("content") == {} and store.of("responses") == {}
    kept = store.of(C.REPLIES)["reply-a1"]
    assert (kept["state"], kept["text"], kept["sid"]) == ("answered", "Done: 61 s, verified.", "s1")


@pytest.mark.parametrize("state, closed", [("working", "stopped"), ("waiting", "not_read")])
def test_a_message_the_old_session_had_not_answered_is_closed_and_says_why(state, closed):
    store = Store()
    store.put(C.REPLIES, "reply-a1", said("a1", state))
    turn_over(make(store), store)
    kept = store.of(C.REPLIES)["reply-a1"]
    assert kept["state"] == closed and kept["sid"] == "s1"
    assert "s1" in kept["why"] and "s2" in kept["why"] and "replaced" in kept["why"]
    assert kept["closed_by"] == "s2"
    # When it was closed, not when it was last heard of: that is what moved.
    assert time.time() * 1000 - kept["at"] < 60_000


def test_a_message_no_session_ever_took_is_answered_not_read():
    store = Store()
    store.put("responses", "agent-a9", agent("a9", sid="s1"))
    turn_over(make(store), store)
    kept = store.of(C.REPLIES)["reply-a9"]
    assert (kept["state"], kept["mid"], kept["sid"], kept["from"]) == ("not_read", "a9", "s1", "talon")
    assert "never" in kept["why"] or "before" in kept["why"]


def test_a_reply_an_older_harness_left_in_the_log_is_carried_over_once():
    """Until this change a reply was a document of `content`, which is cleared."""
    store = Store()
    store.put("responses", "agent-a1", agent("a1", sid="s1"))
    store.put("content", "reply-a1", said("a1", "answered", text="from before"))
    store.put("content", "log-s1-0000", {"sid": "s1", "events": []})
    turn_over(make(store), store)
    assert store.of(C.REPLIES)["reply-a1"]["text"] == "from before"
    assert store.of("content") == {}


def test_the_log_is_not_read_for_it_when_no_agent_wrote_to_the_session_before():
    """The log is the whole transcript: most starts have no reason to read it."""
    store = Store()
    store.put(C.REPLIES, "reply-a1", said("a1", "answered", text="x"))
    store.put("responses", "agent-a1", agent("a1", sid="s1"))     # has its reply already
    store.put("responses", "inbox-m1", {"doc": "inbox", "sid": "s1", "id": "m1", "text": "hi"})
    c = make(store)
    asyncio.run(c._keep_replies(c.link))
    assert ("list_responses", "content", None) not in store.calls


def test_answers_are_kept_a_week_and_thirty_at_most():
    store = Store()
    store.put(C.REPLIES, "reply-old", said("old", "answered", ago_h=24 * 7 + 1, text="x"))
    store.put(C.REPLIES, "reply-new", said("new", "answered", ago_h=24 * 6, text="x"))
    for n in range(C.REPLY_KEEP + 5):
        store.put(C.REPLIES, f"reply-b{n:02d}", said(f"b{n:02d}", "answered", ago_h=1 + n / 100, text="x"))
    turn_over(make(store), store)
    left = store.of(C.REPLIES)
    assert "reply-old" not in left
    assert len(left) == C.REPLY_KEEP
    # The newest are the ones kept; the six-day-old one was the oldest of them all.
    assert "reply-b00" in left and "reply-new" not in left
    assert C.REPLY_KEEP_MS == 7 * 24 * 3600 * 1000 and C.REPLY_KEEP == 30


def test_an_answer_older_than_a_week_goes_though_there_is_room_for_it():
    store = Store()
    store.put(C.REPLIES, "reply-old", said("old", "answered", ago_h=24 * 7 + 1, text="x"))
    store.put(C.REPLIES, "reply-new", said("new", "answered", ago_h=24 * 7 - 1, text="x"))
    turn_over(make(store), store)
    assert set(store.of(C.REPLIES)) == {"reply-new"}


def test_answers_that_could_not_be_listed_are_not_written_over():
    """The message is in the inbox and its answer is in a collection that
    could not be read: "has no reply" is not what was found."""
    store = Store()
    store.put(C.REPLIES, "reply-a2", said("a2", "answered", text="the answer"))
    store.put("responses", "agent-a2", agent("a2", sid="s1"))
    store.refuse.add(f"list_responses:{C.REPLIES}")
    turn_over(make(store), store)
    assert store.of(C.REPLIES)["reply-a2"] == said("a2", "answered", text="the answer") | {
        "at": store.of(C.REPLIES)["reply-a2"]["at"]}
    assert store.of(C.REPLIES)["reply-a2"]["state"] == "answered"


def test_this_sessions_own_replies_are_not_touched():
    store = Store()
    store.put(C.REPLIES, "reply-a1", said("a1", "working", sid="s2"))
    turn_over(make(store), store)
    assert store.of(C.REPLIES)["reply-a1"]["state"] == "working"


def test_what_is_not_a_reply_is_left_alone_and_a_closed_one_keeps_only_a_replys_fields():
    store = Store()
    store.put(C.REPLIES, "reply-a1", {**said("a1", "working", text="so far"), "surprise": {"x": 1}})
    store.put(C.REPLIES, "notes", {"doc": "something else", "sid": "s1"})
    store.put(C.REPLIES, "reply-../x", {**said("../x", "working")})
    turn_over(make(store), store)
    closed = store.of(C.REPLIES)["reply-a1"]
    assert "surprise" not in closed and closed["text"] == "so far" and closed["state"] == "stopped"
    assert store.of(C.REPLIES)["notes"] == {"doc": "something else", "sid": "s1"}
    # An id that is not an id is not made part of a document's address.
    assert store.of(C.REPLIES)["reply-../x"]["state"] == "working"


@pytest.mark.parametrize("refused", ["list_responses:replies", "list_responses:responses",
                                     "clear_page_data", "put_page_data"])
def test_a_store_that_cannot_be_read_or_written_never_stops_a_session_starting(refused):
    store = Store()
    store.put(C.REPLIES, "reply-a1", said("a1", "working"))
    store.put("responses", "agent-a2", agent("a2", sid="s1"))
    store.refuse.add(refused)
    c = make(store)
    turn_over(c, store)                                  # does not raise
    # Could not look is not "there were none": nothing is deleted on it.
    if refused.startswith("list_responses:replies"):
        assert store.of(C.REPLIES)["reply-a1"]["state"] == "working"


# ── 2. what was said before the last thing ─────────────────────────────

def turn(c: Control, *said_in_order: str) -> None:
    asyncio.run(c._intake([agent("a1")]))
    c.messages.get_nowait()
    for text in said_in_order[:-1]:
        c.delta(text); c.tool("Bash", "x")
    c.delta(said_in_order[-1]); c.result(3, 0.0, 0.0)
    c.agent_answered("a1")


def test_the_reply_carries_what_the_session_said_earlier_in_the_turn():
    c = make()
    c.delta("to the owner, before the message"); c.end_assistant()
    turn(c, "Starting.", "## Report\n\nPart one of the report.", "Part two. Done.")
    reply = c._replies_said["a1"]
    assert reply["text"] == "Part two. Done."
    assert reply["earlier"] == ["Starting.", "## Report\n\nPart one of the report."]
    assert reply["before"] == {"said": 2, "chars": len("Starting.") + len("## Report\n\nPart one of the report.")}


def test_a_turn_with_one_thing_said_has_nothing_earlier():
    c = make()
    turn(c, "All of it.")
    reply = c._replies_said["a1"]
    assert reply["text"] == "All of it." and "earlier" not in reply and "before" not in reply


def test_what_was_said_earlier_is_capped_and_the_nearest_is_what_is_kept():
    c = make()
    big = "x" * (C.AGENT_EARLIER // 2 + 10)
    turn(c, "first " + big, "second " + big, "third " + big, "last")
    reply = c._replies_said["a1"]
    assert [t.split()[0] for t in reply["earlier"]] == ["third"]
    assert reply["before"]["said"] == 3 and reply["before"]["left_out"] == 2
    assert sum(map(len, reply["earlier"])) <= C.AGENT_EARLIER


def test_one_earlier_piece_longer_than_the_cap_is_cut_and_says_so():
    c = make()
    turn(c, "y" * (C.AGENT_EARLIER + 500), "last")
    (piece,) = c._replies_said["a1"]["earlier"]
    assert len(piece) < C.AGENT_EARLIER + 200 and "cut" in piece[-120:]


def test_a_picture_in_an_earlier_piece_is_named_not_sent(tmp_path):
    c = make(root=tmp_path)
    turn(c, "see ![plot](data:image/png;base64,AAAA) here", "last")
    assert c._replies_said["a1"]["earlier"] == ["see [image: plot] here"]


def test_a_line_the_harness_printed_is_not_something_the_session_said_earlier():
    c = make()
    asyncio.run(c._intake([agent("a1")]))
    c.messages.get_nowait()
    c.delta("real"); c.end_assistant()
    c._append({"kind": "assistant", "text": "context 70%", "done": True, C.OWN_LINE: True})
    c.delta("last"); c.result(1, 0.0, 0.0)
    c.agent_answered("a1")
    assert c._replies_said["a1"]["earlier"] == ["real"]


def test_a_turn_that_was_ended_still_hands_back_what_it_had_said():
    c = make()
    asyncio.run(c._intake([agent("a1")]))
    c.messages.get_nowait()
    c.delta("Half the report."); c.tool("Bash", "x"); c.delta("And the rest, cut mid")
    c.agent_answered("a1", ended_by="it ran 60 minutes")
    reply = c._replies_said["a1"]
    assert (reply["state"], reply["text"], reply["earlier"]) == ("stopped", "And the rest, cut mid", ["Half the report."])


# ── 3. the head says a turn is running ─────────────────────────────────

def head_of(c: Control, store: Store) -> dict:
    asyncio.run(c._write_head("live"))
    return store.of("content")["head"]


def test_the_head_says_when_a_turn_is_running_and_since_when():
    store = Store()
    c = make(store)
    assert head_of(c, store)["turn_since"] is None       # said, and it is "no"
    before = int(time.time() * 1000)
    c.waiting = True
    since = head_of(c, store)["turn_since"]
    assert before <= since <= int(time.time() * 1000)
    c.waiting = True                                      # said again mid-turn: the same turn
    assert head_of(c, store)["turn_since"] == since
    c.waiting = False
    assert head_of(c, store)["turn_since"] is None
    assert c.waiting is False


def test_a_turn_beginning_or_ending_is_written_without_waiting_for_the_beat():
    c = make(Store())
    asyncio.run(c._write_head("live"))
    assert c._turn_said()
    c._wake.clear()
    c.waiting = True
    assert not c._turn_said() and c._wake.is_set()
    asyncio.run(c._write_head("live"))
    c._wake.clear()
    c.waiting = False
    assert not c._turn_said() and c._wake.is_set()


def test_the_writer_counts_a_turn_among_what_makes_the_head_stale():
    import inspect
    assert "self._turn_said()" in inspect.getsource(Control._writer)


# ── 4. a session that takes no agents' messages says why ───────────────

def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                        "HOME": str(root), "PATH": "/usr/bin:/bin:/usr/local/bin"})


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The owner's yeses are kept outside the project: never the real ones."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home" / ".config"))
    (tmp_path / "home").mkdir()
    root = tmp_path / "project"
    root.mkdir()
    return root


def test_why_agents_are_not_taken(home):
    assert C.agents_why(home) == "never"
    C.set_agents(home, True)
    assert C.agents_why(home) is None
    C.set_agents(home, False)
    assert C.agents_why(home) == "off"
    (home / ".scivo" / "agents.json").write_text("{")
    assert C.agents_why(home) == "off"
    assert C.agents_why(None) == "never"


def test_a_switch_that_came_with_the_repository_is_held_and_named_so(home):
    git(home, "init", "-q")
    (home / ".scivo").mkdir()
    (home / ".scivo" / "agents.json").write_text(json.dumps({"on": True, "ask": False}))
    git(home, "add", "-f", ".scivo/agents.json")
    git(home, "commit", "-q", "-m", "x")
    assert C.agents_setting(home) is False
    assert C.agents_why(home) == "held"
    # The owner's own word at the prompt is a yes to it as it then reads.
    C.set_agents(home, True)
    assert C.agents_why(home) is None


def statuses(c: Control) -> list[dict]:
    return [e for e in c.events if e["kind"] == "status"]


def started(root, store=None, sid="s2") -> Control:
    c = Control(config=types.SimpleNamespace(root=root), project_name="p",
                project_id="pid", model="m", sid=sid)
    c.link, c._client = C.Link("pub", "url"), store or Store()
    return c


def test_a_session_that_never_had_agents_and_was_never_written_to_says_nothing(home):
    c = started(home)
    turn_over(c, c._client)
    c.say_agents()
    assert statuses(c) == []


def test_off_where_an_agent_has_been_writing_is_said_with_the_reason(home):
    store = Store()
    store.put(C.REPLIES, "reply-a1", said("a1", "answered", text="x"))
    c = started(home, store)
    turn_over(c, store)
    c.say_agents()
    (line,) = statuses(c)
    assert line["level"] == "warn"
    assert "agents" in line["text"] and "/agents on" in line["text"]
    assert ".scivo/agents.json" in line["text"] and str(home) in line["text"]
    assert "not there" in line["text"]


def test_off_by_the_owners_word_where_an_agent_has_been_writing_says_that(home):
    C.set_agents(home, False)
    store = Store()
    store.put("responses", "agent-a1", agent("a1", sid="s1"))
    c = started(home, store)
    turn_over(c, store)
    c.say_agents()
    (line,) = statuses(c)
    assert "says off" in line["text"]


def test_a_held_switch_is_said_whether_or_not_anyone_wrote(home):
    git(home, "init", "-q")
    (home / ".scivo").mkdir()
    (home / ".scivo" / "agents.json").write_text(json.dumps({"on": True}))
    git(home, "add", "-f", ".scivo/agents.json")
    git(home, "commit", "-q", "-m", "x")
    c = started(home)
    turn_over(c, c._client)
    c.say_agents()
    (line,) = statuses(c)
    assert line["level"] == "warn" and "git" in line["text"] and "/agents on" in line["text"]


def test_the_head_says_why_and_says_nothing_where_agents_are_taken(home):
    store = Store()
    c = started(home, store)
    assert head_of(c, store)["agents_why"] == "never"
    C.set_agents(home, True)
    c2 = started(home, store)
    assert head_of(c2, store)["agents_why"] is None


def test_turning_agents_on_in_the_session_takes_the_reason_off_the_head(home):
    store = Store()
    c = started(home, store)
    assert head_of(c, store)["agents_why"] == "never"
    C.set_agents(home, True)
    c.agents_ok = True                    # what `/agents on` sets on the page object
    assert head_of(c, store)["agents_why"] is None


def test_the_start_keeps_replies_before_it_clears_and_puts_them_back_after():
    import inspect
    source = inspect.getsource(Control._ensure_publication)
    keep, clear, put = (source.index(name) for name in (
        "self._keep_replies(link)", "self._clear_previous_sessions(link)", "self._put_kept_replies(link)"))
    assert keep < clear < put
