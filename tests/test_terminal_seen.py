"""A line typed at the session's own terminal is someone who has read what is above it.

The dashboard's chat list marks a session whose last event is later than the
last time anyone looked at it (the user, 2026-12-06: "챗목록에서 내가 확인안한
업뎃이 표시되게 하자"). What it can see of "looked at" is a browser having the
page open. A session driven from its terminal all afternoon was never open in
a browser, so every one of those would read as unseen. The head says when a
line was last typed at the terminal (`terminal_at`); the list takes that as
seen up to then.
"""
from __future__ import annotations

import asyncio
import time

from scivo_harness import control as C
from scivo_harness.config import ScivoConfig
from scivo_harness.scivo_mcp import ToolOutcome


class Heads:
    def __init__(self):
        self.heads: list[dict] = []

    async def call(self, name, **kw):
        if name == "put_page_data" and kw.get("doc_id") == "head":
            self.heads.append(dict(kw["data"]))
        return ToolOutcome(True, items=[{}])


def _control(tmp_path):
    ctl = C.Control(ScivoConfig(root=tmp_path, command="x"), "p", "pid", "m")
    ctl._client = Heads()
    ctl.link = C.Link("pub", "url")
    ctl.sid = "s"
    return ctl


def _head(ctl):
    asyncio.run(ctl._write_head("idle"))
    return ctl._client.heads[-1]


def test_a_line_typed_at_the_terminal_is_on_the_head_with_its_time(tmp_path):
    ctl = _control(tmp_path)
    before = int(time.time() * 1000)
    ctl.user("진행 상황 알려줘", "terminal")
    head = _head(ctl)
    assert before <= head["terminal_at"] <= int(time.time() * 1000)
    # The same clock, and the same moment, as the event it made.
    assert head["terminal_at"] == head["last_event_at"]


def test_a_message_from_the_web_is_not_someone_at_the_terminal(tmp_path):
    ctl = _control(tmp_path)
    ctl.user("from the phone", "web")
    assert _head(ctl)["terminal_at"] is None


def test_what_the_session_does_afterwards_does_not_move_it(tmp_path):
    ctl = _control(tmp_path)
    ctl.user("go", "terminal")
    typed = _head(ctl)["terminal_at"]
    time.sleep(0.01)
    ctl.delta("working on it")
    ctl.end_assistant()
    ctl.user("a task woke the session", "task")
    head = _head(ctl)
    assert head["terminal_at"] == typed
    assert head["last_event_at"] > typed


def test_nothing_typed_is_nothing_claimed(tmp_path):
    assert _head(_control(tmp_path))["terminal_at"] is None
