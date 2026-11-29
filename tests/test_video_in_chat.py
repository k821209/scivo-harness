"""A local video the model refers to plays in the web chat.

The user, 2026-11-29: "우리 채팅창에 이미지를 보여줄 수 있듯, mp4도 플레이
가능하게 해보자."

A picture is shrunk to half a megabyte and written into the conversation's
own document. A video cannot be — the document holds one megabyte — so it is
uploaded to Storage under the session's page and the reply is rewritten to
say where it is. Three things this has to get right:

- the upload must not go through the channel the conversation uses: that
  channel carries one call at a time, and a 200 MB upload on it would stand in
  front of every message typed for as long as it took;
- nothing may be uploaded that the user did not put within the session's
  reach (the reference is model text, and the upload asks nobody);
- a video that could not be uploaded must say so where it was mentioned.
"""
from __future__ import annotations

import asyncio
import re

import pytest

from scivo_harness import control as C
from scivo_harness.config import ScivoConfig
from scivo_harness.scivo_mcp import ToolOutcome


def _clip(folder, name="clip.mp4", size=4000):
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    f.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"v" * size)
    return f


class Main:
    """The conversation's own channel: records what it is asked."""
    def __init__(self):
        self.calls = []

    async def call(self, name, **kw):
        self.calls.append(name)
        return ToolOutcome(True, items=[{}])


def _control(tmp_path, extra=()):
    ctl = C.Control(ScivoConfig(root=tmp_path, command="x"), "p", "pid", "m")
    ctl._client = Main()
    ctl.link, ctl.sid = C.Link("pub", "url"), "s"
    ctl.extra_roots = tuple(str(e) for e in extra)
    return ctl


def _uploader(ctl, result=None, *, delay=0.0):
    """Stand in for the separate connection; records what it was given."""
    sent = []

    async def put(path):
        sent.append(str(path))
        if delay:
            await asyncio.sleep(delay)
        if callable(result):
            return result(path)
        if result is not None:
            return result
        return ToolOutcome(True, items=[{"path": f"media/{'ab' * 16}{path.suffix.lower()}",
                                         "size_bytes": path.stat().st_size, "uploaded": True}])
    ctl._put_media = put
    return sent


async def _say(ctl, text):
    ctl.delta(text)
    ctl.end_assistant()
    index = len(ctl.events) - 1
    staged = ctl.events[index]["text"]
    await ctl._media_settled()
    return staged, ctl.events[index]["text"]


def test_a_video_reference_becomes_uploading_and_then_a_player(tmp_path):
    clip = _clip(tmp_path / "out")

    async def main():
        ctl = _control(tmp_path)
        sent = _uploader(ctl, delay=0.01)
        staged, final = await _say(ctl, f"Here it is:\n\n![the render]({clip})\n\nDone.")
        return ctl, sent, staged, final
    ctl, sent, staged, final = asyncio.run(main())
    assert sent == [str(clip)]
    # While it uploads: a marker the page reads as "uploading", with the caption.
    assert re.search(r"!\[the render\]\(#scivo-video-pending:v\d+\)", staged)
    assert str(clip) not in staged
    # After: where it is, relative to the page.
    assert f"![the render](#scivo-video:media/{'ab' * 16}.mp4)" in final
    assert "pending" not in final and final.startswith("Here it is:") and final.endswith("Done.")


def test_the_caption_is_the_file_name_when_none_was_given(tmp_path):
    clip = _clip(tmp_path, "weather_1129.mp4")

    async def main():
        ctl = _control(tmp_path); _uploader(ctl)
        return await _say(ctl, f"![]({clip})")
    _, final = asyncio.run(main())
    assert final.startswith("![weather_1129.mp4](#scivo-video:media/")


def test_a_relative_path_is_read_from_the_project(tmp_path):
    _clip(tmp_path / "renders", "a.webm")

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        staged, final = await _say(ctl, "![a](renders/a.webm)")
        return sent, final
    sent, final = asyncio.run(main())
    assert sent == [str(tmp_path / "renders" / "a.webm")] and final.endswith(".webm)")


@pytest.mark.parametrize("name", ["a.mp4", "a.MP4", "a.m4v", "a.webm", "a.mov"])
def test_the_kinds_that_are_videos(tmp_path, name):
    clip = _clip(tmp_path, name)

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        await _say(ctl, f"![]({clip})")
        return sent
    assert asyncio.run(main()) == [str(clip)]


def test_the_upload_does_not_use_the_conversations_channel(tmp_path):
    # `_call` holds one lock for one call at a time. An upload behind it would
    # make the session deaf for as long as the file took.
    clip = _clip(tmp_path)
    opened = []

    class OneOff:
        async def call(self, name, **kw):
            opened.append((name, kw))
            return ToolOutcome(True, items=[{"path": "media/" + "cd" * 16 + ".mp4"}])

    class Connection:
        async def __aenter__(self):
            return OneOff()

        async def __aexit__(self, *a):
            return False

    async def main():
        ctl = _control(tmp_path)
        original = C.connect
        C.connect = lambda config: Connection()
        try:
            await ctl._lock.acquire()                    # the channel is busy for the whole time
            staged, final = await _say(ctl, f"![]({clip})")
        finally:
            C.connect = original
            ctl._lock.release()
        return ctl, final
    ctl, final = asyncio.run(main())
    assert opened == [("put_page_media", {"pub_id": "pub", "local_path": str(clip)})]
    assert "put_page_media" not in ctl._client.calls
    assert "#scivo-video:media/" + "cd" * 16 + ".mp4" in final


def test_a_file_outside_what_the_user_put_in_reach_is_not_uploaded(tmp_path):
    outside = _clip(tmp_path / "elsewhere")
    project = tmp_path / "project"; project.mkdir()

    async def main():
        ctl = _control(project); sent = _uploader(ctl)
        text = f"![x]({outside}) and ![y](../elsewhere/clip.mp4)"
        staged, final = await _say(ctl, text)
        return sent, staged, final, text
    sent, staged, final, text = asyncio.run(main())
    assert sent == [] and staged == text and final == text


def test_a_directory_the_user_added_is_in_reach(tmp_path):
    renders = tmp_path / "comfy-out"
    clip = _clip(renders)
    project = tmp_path / "project"; project.mkdir()

    async def main():
        ctl = _control(project, extra=[renders]); sent = _uploader(ctl)
        await _say(ctl, f"![]({clip})")
        return sent
    assert asyncio.run(main()) == [str(clip)]


def test_a_link_through_a_symlink_out_of_the_project_is_not_followed(tmp_path):
    secret = _clip(tmp_path / "elsewhere", "private.mp4")
    project = tmp_path / "project"; project.mkdir()
    (project / "innocent.mp4").symlink_to(secret)

    async def main():
        ctl = _control(project); sent = _uploader(ctl)
        await _say(ctl, "![](innocent.mp4)")
        return sent
    assert asyncio.run(main()) == []


def test_what_is_not_a_local_video_is_left_alone(tmp_path):
    (tmp_path / "notes.txt").write_text("x")

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        text = ("![web](https://example.com/a.mp4) ![missing](nope.mp4) ![text](notes.txt) "
                "![](#scivo-video:media/x.mp4) and a path in prose: /tmp/a.mp4")
        staged, final = await _say(ctl, text)
        return sent, final, text
    sent, final, text = asyncio.run(main())
    assert sent == [] and final == text


def test_a_video_over_the_limit_says_so_and_is_not_sent(tmp_path, monkeypatch):
    clip = _clip(tmp_path, size=5000)
    monkeypatch.setattr(C, "MAX_VIDEO_BYTES", 1000)

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        staged, final = await _say(ctl, f"![]({clip})")
        return sent, final
    sent, final = asyncio.run(main())
    assert sent == []
    assert f"![]({clip})" in final and "clip.mp4" in final and "limit" in final and "not shown in the web view" in final


def test_an_upload_that_fails_puts_the_reference_back_and_says_why(tmp_path):
    clip = _clip(tmp_path)

    async def main():
        ctl = _control(tmp_path)
        _uploader(ctl, ToolOutcome(False, error="Storage upload failed (HTTP 403): no"))
        return await _say(ctl, f"before ![cap]({clip}) after")
    _, final = asyncio.run(main())
    assert f"![cap]({clip})" in final and "pending" not in final
    assert "not shown in the web view" in final and "HTTP 403" in final
    assert final.startswith("before ") and "after" in final


def test_an_mcp_older_than_the_tool_is_named_as_that(tmp_path):
    clip = _clip(tmp_path)

    async def main():
        ctl = _control(tmp_path)
        _uploader(ctl, ToolOutcome(False, error="Unknown tool: put_page_media"))
        return await _say(ctl, f"![]({clip})")
    _, final = asyncio.run(main())
    assert "older than video in the chat" in final and "update" in final


def test_an_answer_that_names_no_place_is_a_failure_not_a_broken_player(tmp_path):
    clip = _clip(tmp_path)

    async def main():
        out = []
        for answer in ({"path": "../../page.html"}, {"path": "media/a b.mp4"}, {}, "ok"):
            ctl = _control(tmp_path)
            _uploader(ctl, ToolOutcome(True, items=[answer]))
            out.append((await _say(ctl, f"![]({clip})"))[1])
        return out
    for final in asyncio.run(main()):
        assert "#scivo-video:" not in final and "not shown in the web view" in final


def test_two_videos_in_one_reply_are_written_back_together(tmp_path):
    # A player that is already playing is rebuilt when its message changes,
    # so the message changes once, when both are known.
    a, b = _clip(tmp_path, "a.mp4"), _clip(tmp_path, "b.mp4", 5000)

    async def main():
        ctl = _control(tmp_path)
        seen = []

        def answer(path):
            seen.append(ctl.events[-1]["text"])
            return ToolOutcome(True, items=[{"path": f"media/{path.stem * 8}.mp4"}])
        sent = _uploader(ctl, answer)
        staged, final = await _say(ctl, f"![]({a})\n\n![]({b})")
        return sent, seen, final
    sent, seen, final = asyncio.run(main())
    assert sent == [str(a), str(b)]                       # one after the other, in order
    assert all("#scivo-video:" not in text for text in seen)
    assert "#scivo-video:media/aaaaaaaa.mp4" in final and "#scivo-video:media/bbbbbbbb.mp4" in final


def test_the_same_file_twice_in_one_reply_is_sent_once(tmp_path):
    clip = _clip(tmp_path)

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        staged, final = await _say(ctl, f"![one]({clip}) ![two]({clip})")
        return sent, final
    sent, final = asyncio.run(main())
    assert sent == [str(clip)] and final.count("#scivo-video:media/") == 2
    assert "![one](" in final and "![two](" in final


def test_the_page_is_told_when_the_text_changes(tmp_path):
    clip = _clip(tmp_path)

    async def main():
        ctl = _control(tmp_path); _uploader(ctl, delay=0.01)
        ctl.delta(f"![]({clip})"); ctl.end_assistant()
        ctl._dirty.clear()
        await ctl._media_settled()
        return ctl._dirty
    assert asyncio.run(main()) == {0}


def test_a_picture_in_the_same_reply_is_still_inlined(tmp_path):
    clip = _clip(tmp_path)
    (tmp_path / "dot.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>')

    async def main():
        ctl = _control(tmp_path); _uploader(ctl)
        return await _say(ctl, f"![pic](dot.svg)\n\n![]({clip})")
    _, final = asyncio.run(main())
    assert "![pic](data:image/svg+xml;base64," in final and "#scivo-video:media/" in final


def test_the_videos_of_the_session_before_are_cleared_with_its_log(tmp_path):
    async def main():
        ctl = _control(tmp_path)
        cleared = []

        async def call(name, **kw):
            cleared.append((name, kw.get("collection")))
            return ToolOutcome(True, items=[{}])
        ctl._call = call
        await ctl._clear_previous_sessions(C.Link("pub", "url"))
        return cleared
    assert ("clear_page_data", "media") in asyncio.run(main())


def test_uploads_still_running_are_stopped_with_the_session(tmp_path):
    clip = _clip(tmp_path)

    async def main():
        ctl = _control(tmp_path); _uploader(ctl, delay=30)
        ctl.delta(f"![]({clip})"); ctl.end_assistant()
        await asyncio.sleep(0.01)
        running = list(ctl._media_tasks)
        ctl._cancel_media()
        await asyncio.gather(*running, return_exceptions=True)
        return running
    running = asyncio.run(main())
    assert len(running) == 1 and running[0].cancelled()


def test_with_nothing_to_run_an_upload_on_the_reference_stays(tmp_path):
    # Called outside a running loop (a one-shot path, a test): no marker that
    # nothing will ever replace.
    clip = _clip(tmp_path)
    ctl = _control(tmp_path)
    ctl.delta(f"![]({clip})")
    ctl.end_assistant()
    assert ctl.events[-1]["text"] == f"![]({clip})" and not ctl._media_tasks


def test_with_no_page_to_put_it_under_the_reference_stays(tmp_path):
    clip = _clip(tmp_path)

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        ctl.link = None
        ctl.delta(f"![]({clip})"); ctl.end_assistant()
        await ctl._media_settled()
        return sent, ctl.events[-1]["text"]
    sent, text = asyncio.run(main())
    assert sent == [] and text == f"![]({clip})"


class _Counting:
    """A stand-in for the separate connection that knows how many are open."""
    def __init__(self, *, hold=0.02, fail=None):
        self.open = self.most = self.opened = 0
        self.hold, self.fail = hold, fail

    def __call__(self, config):
        return self

    async def __aenter__(self):
        if self.fail == "connect":
            raise RuntimeError("the scivo MCP server did not start: bad key")
        self.open += 1; self.opened += 1
        self.most = max(self.most, self.open)
        return self

    async def __aexit__(self, *a):
        self.open -= 1
        return False

    async def call(self, name, **kw):
        await asyncio.sleep(self.hold)
        return ToolOutcome(True, items=[{"path": "media/" + "ef" * 16 + ".mp4"}])


def test_two_replies_do_not_upload_at_the_same_time(tmp_path, monkeypatch):
    a, b = _clip(tmp_path, "a.mp4"), _clip(tmp_path, "b.mp4", 5000)
    conn = _Counting()
    monkeypatch.setattr(C, "connect", conn)

    async def main():
        ctl = _control(tmp_path)
        ctl.delta(f"![]({a})"); ctl.end_assistant()
        ctl.user("next", "web")
        ctl.delta(f"![]({b})"); ctl.end_assistant()
        await ctl._media_settled()
        return [e["text"] for e in ctl.events if e["kind"] == "assistant"]
    texts = asyncio.run(main())
    assert conn.opened == 2 and conn.most == 1
    assert all("#scivo-video:media/" in t for t in texts)


def test_an_upload_that_never_answers_is_given_up_on_and_says_so(tmp_path, monkeypatch):
    clip = _clip(tmp_path)
    monkeypatch.setattr(C, "connect", _Counting(hold=5))
    monkeypatch.setattr(C, "VIDEO_UPLOAD_TIMEOUT", 0.05)

    async def main():
        ctl = _control(tmp_path)
        return await _say(ctl, f"![]({clip})")
    _, final = asyncio.run(main())
    assert f"![]({clip})" in final and "no answer in" in final and "not shown in the web view" in final


def test_a_connection_that_cannot_be_opened_is_said_not_raised(tmp_path, monkeypatch):
    clip = _clip(tmp_path)
    monkeypatch.setattr(C, "connect", _Counting(fail="connect"))

    async def main():
        ctl = _control(tmp_path)
        return await _say(ctl, f"![]({clip})")
    _, final = asyncio.run(main())
    assert "did not start: bad key" in final and "not shown in the web view" in final


def test_a_directory_named_like_a_video_is_left_alone(tmp_path):
    (tmp_path / "frames.mp4").mkdir()

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        staged, final = await _say(ctl, "![](frames.mp4)")
        return sent, final
    sent, final = asyncio.run(main())
    assert sent == [] and final == "![](frames.mp4)"


def test_a_reference_that_is_not_a_path_is_never_read_as_one(tmp_path):
    # `#…` is a place in the page — and the form this module's own markers
    # take — and `data:` is the content itself. Files can be named that way.
    _clip(tmp_path, "#clip.mp4")
    _clip(tmp_path, "data:x.mp4")

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        text = "![](#clip.mp4) ![](data:x.mp4)"
        staged, final = await _say(ctl, text)
        return sent, final, text
    sent, final, text = asyncio.run(main())
    assert sent == [] and final == text
