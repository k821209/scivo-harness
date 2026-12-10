"""A picture in the web chat can be opened at the size it was made.

The user, 2026-12-10, after zooming into a picture in the chat: "이미지가
화질이 떨어져보이던데 원 이미지가 화질이 낮은건가". It was not the image. What
the conversation holds is a copy that fits its document — at most 1400 px on
the long side and half a megabyte — and that copy is all the page had to show,
however far it was zoomed.

Two things were wrong, and they are separate:

- a picture that ALREADY fitted was re-encoded anyway. A 102 KB screenshot
  saved as PNG came out a 215 KB JPEG: larger, and its text blurred;
- a picture that had to be reduced had no way back to the file.

So a picture that fits goes in as its own bytes, and one that was reduced is
also uploaded where a video goes; the reference then says where, and the page
asks for it when the picture is opened large.
"""
from __future__ import annotations

import asyncio
import base64
import io
import re

import pytest

from scivo_harness import control as C
from scivo_harness.config import ScivoConfig
from scivo_harness.scivo_mcp import ToolOutcome

PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402


class Main:
    def __init__(self):
        self.calls = []

    async def call(self, name, **kw):
        self.calls.append(name)
        return ToolOutcome(True, items=[{}])


def _control(tmp_path, extra=(), linked=True):
    ctl = C.Control(ScivoConfig(root=tmp_path, command="x"), "p", "pid", "m")
    ctl._client = Main()
    ctl.sid = "s"
    ctl.link = C.Link("pub", "url") if linked else None
    ctl.extra_roots = tuple(str(e) for e in extra)
    return ctl


def _uploader(ctl, result=None):
    sent = []

    async def put(path):
        sent.append(str(path))
        await asyncio.sleep(0.01)
        if callable(result):
            return result(path)
        if result is not None:
            return result
        return ToolOutcome(True, items=[{"path": f"media/{'cd' * 16}{path.suffix.lower()}", "uploaded": True}])
    ctl._put_media = put
    return sent


async def _say(ctl, text):
    ctl.delta(text)
    ctl.end_assistant()
    index = len(ctl.events) - 1
    first = ctl.events[index]["text"]
    await ctl._media_settled()
    return first, ctl.events[index]["text"]


def _photo(folder, name="photo.jpg", size=(4000, 3000), fmt="JPEG", **save):
    """Grain over a gradient, enlarged: megabytes as a file, like a camera's."""
    import random
    random.seed(7)
    small = Image.new("RGB", (size[0] // 4, size[1] // 4))
    px = small.load()
    for y in range(small.height):
        for x in range(small.width):
            px[x, y] = (min(255, 60 + x * 180 // small.width + random.randint(-25, 25)) % 256,
                        (80 + y * 150 // small.height + random.randint(-25, 25)) % 256,
                        (150 + random.randint(-25, 25)) % 256)
    img = small.resize(size, Image.NEAREST)
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    img.save(f, fmt, **({"quality": 95} if fmt == "JPEG" else {}), **save)
    return f


def _screenshot(folder, name="shot.png"):
    img = Image.new("RGB", (900, 600), "white")
    d = ImageDraw.Draw(img)
    for y in range(10, 590, 14):
        d.text((10, y), "The quick brown fox 0123456789 gates 14/14 " * 3, fill=(20, 20, 20))
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    img.save(f, "PNG", optimize=True)
    return f


def _inlined(text):
    """(mime, bytes, title) of each picture written into the text."""
    return [(m.group(1), base64.b64decode(m.group(2)), m.group(3))
            for m in re.finditer(r'!\[[^\]]*\]\(data:([^;]+);base64,([A-Za-z0-9+/=]+)(?: "([^"]*)")?\)', text)]


# ── a picture that fits is not touched ───────────────────────────────────────

def test_a_picture_that_already_fits_goes_in_as_its_own_bytes(tmp_path):
    shot = _screenshot(tmp_path)
    assert shot.stat().st_size < C.MAX_IMG_BYTES // 2

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        return sent, await _say(ctl, f"![the screen]({shot})")
    sent, (first, final) = asyncio.run(main())
    [(mime, data, title)] = _inlined(final)
    assert mime == "image/png" and data == shot.read_bytes()      # was a larger, lossy JPEG
    assert title is None and sent == [] and first == final        # nothing to go back to: it IS the file


def test_a_small_animation_keeps_moving(tmp_path):
    frames = [Image.new("P", (120, 80), i) for i in (0, 1, 2)]
    gif = tmp_path / "spin.gif"
    frames[0].save(gif, "GIF", save_all=True, append_images=frames[1:], duration=80, loop=0)

    async def main():
        ctl = _control(tmp_path); _uploader(ctl)
        return (await _say(ctl, f"![]({gif})"))[1]
    [(mime, data, _)] = _inlined(asyncio.run(main()))
    assert mime == "image/gif" and data == gif.read_bytes()


# ── one that had to be reduced can be opened at full size ────────────────────

def test_a_reduced_picture_is_shown_at_once_and_then_says_where_the_file_is(tmp_path):
    photo = _photo(tmp_path / "out")
    assert photo.stat().st_size > C.MAX_IMG_BYTES

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        return sent, await _say(ctl, f"Here:\n\n![the field]({photo})\n\nDone.")
    sent, (first, final) = asyncio.run(main())
    # At once: the copy, as before — the picture does not wait for an upload.
    [(mime, data, title)] = _inlined(first)
    assert mime == "image/jpeg" and len(data) <= C.MAX_IMG_BYTES and title is None
    assert max(Image.open(io.BytesIO(data)).size) == C.MAX_IMG_DIMENSION
    # Then: the same copy, and where the file is, with the size it has.
    assert sent == [str(photo)]
    [(_, again, title)] = _inlined(final)
    assert again == data
    assert title == f"{C.ORIGINAL}media/{'cd' * 16}.jpg 4000x3000"
    assert final.startswith("Here:") and final.endswith("Done.") and "![the field](data:" in final


def test_the_reference_the_page_reads_is_one_a_page_may_ask_for(tmp_path):
    # What follows the marker goes to `scivo.mediaUrl`: a path under media/, and nothing else.
    photo = _photo(tmp_path)

    async def main():
        ctl = _control(tmp_path)
        _uploader(ctl, ToolOutcome(True, items=[{"path": "../../secrets/key.png"}]))
        return (await _say(ctl, f"![]({photo})"))[1]
    final = asyncio.run(main())
    [(_, _, title)] = _inlined(final)
    assert title is None and C.ORIGINAL not in final
    assert "full size not available" in final


def test_the_same_picture_twice_is_uploaded_once(tmp_path):
    photo = _photo(tmp_path)

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        return sent, (await _say(ctl, f"![a]({photo})\n\nand again\n\n![b]({photo})"))[1]
    sent, final = asyncio.run(main())
    assert sent == [str(photo)]
    assert [t for _, _, t in _inlined(final)] == [f"{C.ORIGINAL}media/{'cd' * 16}.jpg 4000x3000"] * 2


def test_the_same_picture_under_the_same_caption_twice(tmp_path):
    # A soft picture: over the cap as a file, small as a copy — so the second
    # copy has the same room as the first and the two references are one string.
    soft = Image.effect_noise((375, 250), 30).convert("RGB").resize((3000, 2000), Image.BICUBIC)
    photo = tmp_path / "soft.png"; soft.save(photo, "PNG")
    assert photo.stat().st_size > C.MAX_IMG_BYTES

    async def main(result=None):
        ctl = _control(tmp_path); _uploader(ctl, result)
        return await _say(ctl, f"![x]({photo})\n\nand again\n\n![x]({photo})")
    first, final = asyncio.run(main())
    one, two = _inlined(first)
    assert one == two                                           # the case: one string, twice
    assert [t for _, _, t in _inlined(final)] == [f"{C.ORIGINAL}media/{'cd' * 16}.png 3000x2000"] * 2
    # With no file to be had, each says so under itself — once.
    _, final = asyncio.run(main(ToolOutcome(False, error="storage said no")))
    assert final.count("full size not available") == 2 and len(_inlined(final)) == 2
    assert "]_\n\n_[" not in final


def test_a_size_nobody_could_read_is_a_size_not_said(tmp_path, monkeypatch):
    photo = _photo(tmp_path)
    monkeypatch.setattr(C, "_pixels_as_shown", lambda path: None)

    async def main():
        ctl = _control(tmp_path); _uploader(ctl)
        return (await _say(ctl, f"![]({photo})"))[1]
    [(_, _, title)] = _inlined(asyncio.run(main()))
    assert title == f"{C.ORIGINAL}media/{'cd' * 16}.jpg"


def test_a_photograph_taken_sideways_is_upright_in_the_copy_and_measured_as_shown(tmp_path):
    # A phone writes the sensor's rows and a note saying which way is up. The
    # copy was re-encoded without the note: the picture lay on its side in the
    # chat, and would have turned when the file replaced it.
    exif = Image.Exif(); exif[0x0112] = 6                    # rotate 90° clockwise to show
    photo = _photo(tmp_path, "sideways.jpg", exif=exif)      # stored 4000 wide, shown 3000 wide

    async def main():
        ctl = _control(tmp_path); _uploader(ctl)
        return (await _say(ctl, f"![]({photo})"))[1]
    [(_, data, title)] = _inlined(asyncio.run(main()))
    w, h = Image.open(io.BytesIO(data)).size
    assert h > w and h == C.MAX_IMG_DIMENSION
    assert title.endswith(" 3000x4000")


def test_a_large_animation_is_a_still_in_the_conversation_and_moves_when_opened(tmp_path):
    import random
    random.seed(3)
    frames = [Image.frombytes("L", (700, 500), bytes(random.getrandbits(8) for _ in range(700 * 500))) for _ in range(4)]
    gif = tmp_path / "big.gif"
    frames[0].save(gif, "GIF", save_all=True, append_images=frames[1:], duration=80, loop=0)
    assert gif.stat().st_size > C.MAX_IMG_BYTES

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        return sent, (await _say(ctl, f"![]({gif})"))[1]
    sent, final = asyncio.run(main())
    [(mime, _, title)] = _inlined(final)
    assert mime == "image/jpeg" and sent == [str(gif)] and title.startswith(f"{C.ORIGINAL}media/") and ".gif " in title


# ── when the file cannot be had, the copy stays and the reason is said ───────

def test_an_upload_that_fails_leaves_the_copy_and_says_why(tmp_path):
    photo = _photo(tmp_path)

    async def main():
        ctl = _control(tmp_path)
        _uploader(ctl, ToolOutcome(False, error="PermissionDenied: storage said no"))
        return await _say(ctl, f"![]({photo})")
    first, final = asyncio.run(main())
    assert [d for _, d, _ in _inlined(final)] == [d for _, d, _ in _inlined(first)]
    assert _inlined(final)[0][2] is None
    assert "photo.jpg: shown reduced — full size not available in the web view: PermissionDenied: storage said no" in final


@pytest.mark.parametrize("error", [
    "photo.jpg: a page plays .m4v, .mov, .mp4, .webm — not .jpg",            # an MCP from before pictures
    "Unknown tool: put_page_media",                                           # … and from before video
])
def test_an_mcp_older_than_this_is_named_as_the_reason(tmp_path, error):
    photo = _photo(tmp_path)

    async def main():
        ctl = _control(tmp_path); _uploader(ctl, ToolOutcome(False, error=error))
        return (await _say(ctl, f"![]({photo})"))[1]
    final = asyncio.run(main())
    assert "older than full-size pictures in the chat — update it (/update) and restart the session" in final
    assert "a page plays" not in final


def test_a_picture_over_the_limit_is_not_sent_and_says_so(tmp_path, monkeypatch):
    photo = _photo(tmp_path)
    monkeypatch.setattr(C, "MAX_ORIGINAL_BYTES", photo.stat().st_size - 1)

    async def main():
        ctl = _control(tmp_path); sent = _uploader(ctl)
        return sent, (await _say(ctl, f"![]({photo})"))[1]
    sent, final = asyncio.run(main())
    assert sent == [] and len(_inlined(final)) == 1 and _inlined(final)[0][2] is None
    assert re.search(r"photo\.jpg: shown reduced — full size not available in the web view: the file is \d+ (KB|MB), over the", final)


def test_with_no_page_nothing_is_uploaded_and_nothing_is_said(tmp_path):
    photo = _photo(tmp_path)

    async def main():
        ctl = _control(tmp_path, linked=False); sent = _uploader(ctl)
        return sent, await _say(ctl, f"![]({photo})")
    sent, (first, final) = asyncio.run(main())
    assert sent == [] and first == final and "full size" not in final


def test_a_picture_outside_what_the_user_put_in_reach_is_neither_shown_nor_sent(tmp_path):
    # The reference is model text, and the upload asks nobody.
    photo = _photo(tmp_path / "elsewhere")
    project = tmp_path / "project"; project.mkdir()

    async def main():
        ctl = _control(project); sent = _uploader(ctl)
        return sent, (await _say(ctl, f"![]({photo})"))[1]
    sent, final = asyncio.run(main())
    assert sent == [] and final == f"![]({photo})"


def test_one_added_with_add_dir_is_sent(tmp_path):
    photo = _photo(tmp_path / "renders")
    project = tmp_path / "project"; project.mkdir()

    async def main():
        ctl = _control(project, extra=[tmp_path / "renders"]); sent = _uploader(ctl)
        await _say(ctl, f"![]({photo})")
        return sent
    assert asyncio.run(main()) == [str(photo)]


def test_a_picture_cut_to_fit_the_document_takes_its_note_of_the_file_with_it(tmp_path):
    # The last word on a chunk's size cuts the largest picture out of the text;
    # what it leaves must not be half a reference.
    photo = _photo(tmp_path)

    async def main():
        ctl = _control(tmp_path); _uploader(ctl)
        _, final = await _say(ctl, f"before\n\n![the field]({photo})\n\nafter")
        assert C.ORIGINAL in final
        ctl.events[0]["text"] = final + "\n\n" + "x" * C.CHUNK_DOC_BUDGET       # the document is now over
        ctl._fit_chunk(0)
        return ctl.events[0]["text"]
    text = asyncio.run(main())
    assert "data:image" not in text and C.ORIGINAL not in text and '")' not in text
    assert "_[the field: not shown on the web view" in text


# ── the pieces ───────────────────────────────────────────────────────────────

def test_what_the_model_is_sent_is_still_reduced_to_the_same_bound(tmp_path):
    # The same routine prepares a pasted picture for the model, where a long
    # page capture that "fits" in bytes can be over what the API takes on a side.
    from scivo_harness import attachments
    tall = Image.new("RGB", (800, 9000), "white")
    buf = io.BytesIO(); tall.save(buf, "PNG", optimize=True)
    assert len(buf.getvalue()) < C.MAX_IMG_BYTES
    out, _ = attachments.shrink(buf.getvalue(), "image/png")
    assert max(Image.open(io.BytesIO(out)).size) <= C.MAX_IMG_DIMENSION


def test_the_limit_is_the_one_the_store_has():
    # put_page_media refuses a picture over 40 MB; asking it for more is an
    # upload that is read, hashed and then refused.
    assert C.MAX_ORIGINAL_BYTES == 40 * 1024 * 1024
