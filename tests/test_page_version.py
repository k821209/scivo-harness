"""An open tab finds out that the page it holds is not the one the session published.

The dashboard reads the page's HTML once, when the tab opens it. A session
that restarts on a newer harness publishes a newer page under the same
address, and a tab already open went on running the old one for as long as
it stayed open — on a phone, days. The user, 2026-12-05, three days after a
fix to the box you type in had shipped: "이거 그림 붙이는거 여전히 채팅창이
구석으로 밀리는데". The session's published page had the fix (read back and
rendered in Chrome with the same picture); the tab did not.

So the page carries an id of its own bytes, the head says which page the
session published, and the page compares (tests/browser/stale_page.spec.mjs
is the browser's half).
"""
from __future__ import annotations

import asyncio
import hashlib
import re

from scivo_harness import control as C
from scivo_harness.config import ScivoConfig
from scivo_harness.scivo_mcp import ToolOutcome


def test_the_file_has_one_place_for_its_id_and_the_published_page_has_the_id_there():
    source = C.page_source()
    assert source.count(C.PAGE_MARK) == 1
    html = C.page_html()
    assert C.PAGE_MARK not in html
    assert html == source.replace(C.PAGE_MARK, C.page_id(source))


def test_the_id_is_of_the_files_bytes_so_any_change_to_the_page_changes_it():
    source = C.page_source()
    assert C.page_id(source) == hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
    assert C.page_id(source + " ") != C.page_id(source)


def test_the_page_knows_itself_only_by_the_shape_of_an_id():
    """The file as it is on disk — what every browser test loads — holds the
    mark, not an id, and must not compare itself with anything."""
    assert re.fullmatch(r"[0-9a-f]{12}", C.page_id(C.page_source()))
    assert not re.fullmatch(r"[0-9a-f]{12}", C.PAGE_MARK)
    assert "/^[0-9a-f]{12}$/.test(PAGE_ID)" in C.page_source()


class Client:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def call(self, name, **kw):
        self.calls.append((name, dict(kw)))
        if name == "publish_page":
            return ToolOutcome(True, items=[{"pub_id": "pub", "url": "https://x/pv/p/pub"}])
        return ToolOutcome(True, items=[{}])

    def last(self, name):
        return [kw for n, kw in self.calls if n == name][-1]


def _control(tmp_path):
    ctl = C.Control(ScivoConfig(root=tmp_path, command="x"), "p", "pid", "m")
    ctl._client = Client()
    ctl.sid = "s"
    return ctl


def test_the_head_names_the_page_this_session_published(tmp_path):
    ctl = _control(tmp_path)

    async def main():
        ctl.link = await ctl._ensure_publication()
        await ctl._write_head("idle")
    asyncio.run(main())
    html = ctl._client.last("publish_page")["html"]
    head = ctl._client.last("put_page_data")["data"]
    assert re.fullmatch(r"[0-9a-f]{12}", head["page"])
    assert f'"{head["page"]}"' in html


def test_it_is_the_page_that_was_published_not_the_file_as_it_is_now(tmp_path, monkeypatch):
    """`scivo update` replaces the file under a running session. The head
    must go on naming what that session actually sent."""
    ctl = _control(tmp_path)

    async def main():
        ctl.link = await ctl._ensure_publication()
        sent = ctl._client.last("publish_page")["html"]
        monkeypatch.setattr(C, "page_source", lambda: "<p>a newer file " + C.PAGE_MARK + "</p>")
        await ctl._write_head("idle")
        return sent
    sent = asyncio.run(main())
    head = ctl._client.last("put_page_data")["data"]
    assert f'"{head["page"]}"' in sent


def test_a_session_that_published_nothing_names_no_page(tmp_path):
    ctl = _control(tmp_path)
    ctl.link = C.Link("pub", "url")
    asyncio.run(ctl._write_head("idle"))
    assert ctl._client.last("put_page_data")["data"]["page"] is None
