"""A session that beats but cannot read what is typed to it says so on the page.

2026-11-29, spark-a404 ("a404 세션들이 다 라이브로 뜨는데 실제로는 안됨"): after a
local model server was relaunched on that machine, its sessions' reads of
their inboxes failed while some of their heartbeat writes still got through.
Six of them logged "the page cannot reach this session's inbox" — so each
knew — and every one of them went on showing as live: the dot reads the
heartbeat, and the heartbeat is a write.
"""
from __future__ import annotations

import asyncio
import time

from scivo_harness import control as C
from scivo_harness.scivo_mcp import ToolOutcome
from scivo_harness.config import ScivoConfig


class Flaky:
    """An MCP whose inbox reads fail while `down`, and which records what the
    head was written as."""
    def __init__(self):
        self.down, self.heads, self.reads = True, [], 0

    async def call(self, name, **kw):
        if name == "list_responses":
            self.reads += 1
            if self.down == "raises":
                raise ConnectionError("the network is away")
            return ToolOutcome(False, error="timed out after 45s") if self.down else ToolOutcome(True, items=[])
        if name == "put_page_data" and kw.get("doc_id") == "head":
            self.heads.append(dict(kw["data"]))
        return ToolOutcome(True, items=[{}])


def _control(tmp_path, client):
    ctl = C.Control(ScivoConfig(root=tmp_path, command="x"), "p", "pid", "m")
    ctl._client = client
    ctl.link, ctl.sid = C.Link("pub", "url"), "s"
    ctl._listen_supported = False
    ctl._last_activity = time.monotonic()
    return ctl


async def _until(condition, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        await asyncio.sleep(0.01)
    return False


def _statuses(ctl):
    return [e["text"] for e in ctl.events if e.get("kind") == "status"]


def _fast(monkeypatch):
    monkeypatch.setattr(C, "POLL_LADDER", ((0.0, 0.01),))
    real_sleep = asyncio.sleep
    monkeypatch.setattr(C.asyncio, "sleep", lambda s: real_sleep(min(s, 0.01)))


def test_three_failed_reads_and_the_head_says_since_when(tmp_path, monkeypatch):
    _fast(monkeypatch)

    async def main():
        client = Flaky(); ctl = _control(tmp_path, client)
        before = C._now_ms()
        task = asyncio.create_task(ctl._poller())
        assert await _until(lambda: ctl._deaf_since is not None)
        await ctl._write_head("live")
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
        return client, ctl, before
    client, ctl, before = asyncio.run(main())
    assert before <= client.heads[-1]["deaf_since"] <= C._now_ms()
    assert sum("cannot reach this session's inbox" in s for s in _statuses(ctl)) == 1
    assert client.reads >= 3


def test_two_failed_reads_are_not_yet_deafness(tmp_path, monkeypatch):
    _fast(monkeypatch)

    async def main():
        client = Flaky(); ctl = _control(tmp_path, client)
        original = client.call

        async def twice(name, **kw):
            out = await original(name, **kw)
            if name == "list_responses" and client.reads >= 2:
                client.down = False
            return out
        client.call = twice
        task = asyncio.create_task(ctl._poller())
        assert await _until(lambda: client.reads >= 4)
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
        return ctl
    ctl = asyncio.run(main())
    assert ctl._deaf_since is None and _statuses(ctl) == []


def test_a_read_that_raises_counts_like_one_that_is_refused(tmp_path, monkeypatch):
    _fast(monkeypatch)

    async def main():
        client = Flaky(); client.down = "raises"; ctl = _control(tmp_path, client)
        task = asyncio.create_task(ctl._poller())
        got = await _until(lambda: ctl._deaf_since is not None)
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
        return got
    assert asyncio.run(main()) is True


def test_when_reads_work_again_the_head_is_cleared_and_the_log_says_how_long(tmp_path, monkeypatch):
    _fast(monkeypatch)

    async def main():
        client = Flaky(); ctl = _control(tmp_path, client)
        task = asyncio.create_task(ctl._poller())
        assert await _until(lambda: ctl._deaf_since is not None)
        ctl._deaf_since -= 4 * 60_000                      # it had been four minutes
        client.down = False
        assert await _until(lambda: ctl._deaf_since is None)
        await ctl._write_head("live")
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
        return client, ctl
    client, ctl = asyncio.run(main())
    assert client.heads[-1]["deaf_since"] is None
    said = _statuses(ctl)
    assert len(said) == 2 and "arriving again" in said[1] and "4 min" in said[1]


def test_the_head_is_rewritten_when_it_changes_not_at_the_next_heartbeat(tmp_path, monkeypatch):
    # An idle session beats every five minutes. "It cannot hear you" must not
    # wait that long to be said, nor "it can again".
    monkeypatch.setattr(C, "FLUSH_EVERY", 0.0)

    async def main():
        client = Flaky(); client.down = False; ctl = _control(tmp_path, client)
        ctl.status("something was said")                # so the status line below opens no new chunk
        await ctl._flush(); await ctl._write_head("live")
        task = asyncio.create_task(ctl._writer())
        await asyncio.sleep(0.1)                           # quiet: no beat is due for 5 s
        n = len(client.heads)
        assert n == 1 and client.heads[-1]["deaf_since"] is None
        ctl._set_deaf(True)
        assert await _until(lambda: len(client.heads) > n and client.heads[-1]["deaf_since"] is not None)
        n = len(client.heads)
        ctl._set_deaf(False)
        assert await _until(lambda: len(client.heads) > n and client.heads[-1]["deaf_since"] is None)
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
    asyncio.run(main())
