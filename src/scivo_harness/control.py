"""`/scivo-control` — drive this local session from a scivo web page.

The channel is `publish_page`, repurposed. A published page runs in the
dashboard's origin with a scoped `window.scivo` client that can read the
publication's `content` and write `responses`; the owner side reads `responses`
and writes `content` over MCP. That is a two-way Firestore channel with no new
server, so the page can exist before the dashboard grows a panel for it.

What the probes established, and how the layout follows from each:

- The page subscribes (`subscribeDoc`, measured at 54–94 ms from this side's
  write to the page's callback) to `content/head` and to the transcript chunks
  that can still change. This side cannot subscribe — it reaches Firestore only
  through MCP calls, which the server answers one at a time in ~60 ms — so it
  polls the response docs, fast while the session is busy and slower when idle.
- `list` on the page cannot filter by field, and `list_responses` on this side
  returns every response ever written without document ids. So neither side
  lists anything that grows: the transcript lives in fixed-size chunk docs
  addressed by id, and the page writes to three fixed response docs.
- Page `put` merges. A map field therefore accumulates keys across writes — the
  approvals doc relies on that — while an array is replaced whole, which is what
  the inbox relies on.

Scope is one person driving their own session. The dashboard signs the project
owner in to a `kind="control"` page from their own login and stamps every
response `reviewer: "owner"`; this side acts on nothing else. No passcode is
minted, so there is no code to forward — routing someone else's prompts through
this machine's Claude login is not something to do quietly.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re
import secrets
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from . import folder_trust, running
from .config import ScivoConfig
from .netlog import Tally
from .scivo_mcp import ScivoClient, connect

OWNER = "owner"
CHUNK = 20                 # events per log doc; keeps a doc well under Firestore's 1 MB
MAX_TEXT = 150_000         # one event's text, same reason
# Messages typed for a session that never read them, handed to the next one:
# how many are shown, and how much of each. The most recent are the ones kept.
UNREAD_MAX = 20
UNREAD_TEXT = 20_000
# Messages the session took from the page and has not started on, as the head
# lists them for the page's "waiting" bubbles: how many, and how much of each.
# The whole message is in the log; this is what a bubble shows of it.
QUEUED_MAX = 20
QUEUED_TEXT = 400
# A message another agent wrote into this session's chat through the connector
# (user, 2026-12-16; see `_take_agent_message`). `AGENT` is the `reviewer` its
# document carries: the rules let a page's token write only its own label, so
# "agent" is there only when the project's own credentials wrote it — the
# page cannot forge one, and an agent's document never reads as the owner's.
AGENT = "agent"
AGENT_TEXT = 4_000         # characters in one message
AGENT_NAME = 40            # … and in the name it gives, which is its own word
AGENT_PER_HOUR = 12        # messages taken in an hour; each one is a model turn
# One message from an agent, where the owner is not asked about every call
# (`/agents on`, `/agents noask`): this many tool calls and this long, then the
# turn is ended and the agent told. The time spent waiting for the owner's
# answer on a card is not counted. The owner asked for limits (2026-12-21);
# the first numbers, 100 calls and 20 minutes, were the harness's. A turn
# doing an implementation job reached the 20 minutes four seconds into its
# report (feedback e379d444bb6f), and the owner set the time: "60분으로
# 바꿔두자" (2026-12-22). The calls went up by the same factor, which is the
# harness's doing: that turn had made about 75 in its 20 minutes, so 100
# would have ended it at about 27 and the 60 would never have been reached.
AGENT_TURN_CALLS = 300
AGENT_TURN_SECONDS = 60 * 60
AGENT_STALE_MS = 15 * 60 * 1000    # older than this when it is read: not run
AGENT_REPLY = 20_000       # characters of the session's answer that go back
# The answer is the last thing the session said in the turn. What it said
# before that in the same turn goes back beside it, up to this much, nearest
# first kept: a report written in two pieces, or one followed by a tool call
# and a closing line, came back as its tail (feedback 1fde65ce1056).
AGENT_EARLIER = 40_000
# Where a reply is kept: a collection of the page that a session taking the
# page over does NOT clear. Until 2026-12-27 it was a document of `content`,
# and went with the log of the session that wrote it — an agent that came
# back for its answer after the session had been replaced found nothing.
REPLIES = "replies"
CLEARED_AT_START = ("content", "responses", "media")
# How long an answer is kept, and how many a page keeps. The owner approved
# keeping them through a change of session ("추천대로", 2026-12-27); the two
# numbers are the harness's.
REPLY_KEEP_MS = 7 * 24 * 3600 * 1000
REPLY_KEEP = 30
REPLY_OVER = frozenset({"answered", "stopped", "cancelled", "refused", "not_read"})
REPLY_FIELDS = ("doc", "mid", "sid", "state", "from", "at", "text", "why", "earlier",
                "before", "closed_by")
_MID = re.compile(r"[A-Za-z0-9_-]{1,64}")
# What a tool's name looks like, for the one place a name leaves the log: the
# head says which tool a waiting approval is about. Anything else that reached
# that argument is left off the head, not copied to it.
TOOL_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,160}")
AGENTS_FILE = Path(".scivo") / "agents.json"
# On an event the page draws as the model's words and the model did not say:
# a line the harness printed (`Control.note`). Read by `is_own_line`.
OWN_LINE = "harness"
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml"}
# A video is not shrunk into the conversation's document the way a picture is
# — that document holds one megabyte. It is uploaded under the session's page
# (`put_page_media`) and the reply is rewritten to say where it is; the page
# asks its host for a URL to stream it from. These are the kinds a browser's
# own player takes, and the size at which a mistake is stopped.
VIDEO_TYPES = frozenset({".mp4", ".m4v", ".webm", ".mov"})
MAX_VIDEO_BYTES = 300 * 1024 * 1024
VIDEO_UPLOAD_TIMEOUT = 900.0
# What the reply says in place of the local path: an image reference whose
# address begins with `#`, which the page turns into a note or a player and
# anything else renders as an image that is not there.
VIDEO_PENDING = "#scivo-video-pending:"
VIDEO_READY = "#scivo-video:"
# A picture that had to be reduced for the conversation's document is also
# stored at the size it was made, where a video goes, and its reference gains
# a title the page reads: this marker, the path, and the picture's size —
# `![field](data:… "scivo-original:media/ab12.jpg 4000x3000")`. Pressed, the
# picture is shown from the copy and then from the file (user, 2026-12-10:
# zoomed in, "이미지가 화질이 떨어져보이던데"). A page from before this shows the
# copy as it always did. Every kind that is ever reduced is one
# `put_page_media` takes (an SVG is not reduced), and the limit is its limit.
ORIGINAL = "scivo-original:"
MAX_ORIGINAL_BYTES = 40 * 1024 * 1024
# Steps tried in order until one fits the cap. A single 1400 px pass was the
# whole ladder, so anything that did not fit after it was dropped.
SHRINK_LADDER = ((1400, 85), (1100, 80), (900, 75), (700, 70))
# Further steps, taken only when the image has to fit what is LEFT of a
# document rather than the per-image cap. Not part of the ladder above: with
# these in it, a half-transparent photograph found a 500 px PNG that "fit" and
# kept its alpha at a third of the size, where flattening it at 1400 px is the
# better picture.
TIGHT_RUNGS = ((500, 65), (360, 60))
MAX_IMG_DIMENSION = SHRINK_LADDER[0][0]
# Per image, after downscale. Base64 inflates by a third and the result is
# written inside a transcript chunk document, which Firestore caps at 1 MB —
# so this has to leave room for that expansion and for the other events in the
# same document. 800 KB did not: 800 KB of image is 1.07 MB of base64.
MAX_IMG_BYTES = 500_000
MAX_INLINE_BYTES = 1_500_000 # per assistant message
# What ONE transcript chunk document may weigh, serialized. Firestore refuses a
# document over 1,048,576 bytes, and the caps above are per image and per
# message while the thing with the limit is the DOCUMENT: twenty events that
# share it. Two pictures in one reply — each under its own cap — made a
# 1.2 MB chunk that could never be written; it was retried for the rest of the
# session, everything else in it never reached the page, and the writer's
# backoff, which only resets when nothing is waiting, pinned every later
# update to a 30-second cadence (review 2026-11-10, reproduced). Under the
# limit by a margin, because JSON bytes only approximate Firestore's count.
CHUNK_DOC_BUDGET = 900_000
# When the inbox is READ rather than listened to, "new" means a `seq` above
# the highest taken in — and `seq` is the browser's clock. A phone a minute
# behind the desktop writes a message that is "older" than one already seen,
# and it was never returned: sent, shown as sending, lost. So the read asks
# from this far BELOW the highest, and the ids already taken in keep that
# from delivering anything twice. A device more than this far out still
# loses; the listener, which counts for itself, never does.
SEQ_SKEW_MS = 10 * 60 * 1000
_DATA_IMG = None           # compiled lazily, once
_PIL_MISSING_NOTED = False
_MD_IMG = None             # compiled lazily, once


def _inline_local_images(text: str, project_root: Path,
                         extra_roots: tuple[str, ...] = (),
                         room: int | None = None,
                         reduced: list[dict[str, Any]] | None = None) -> str:
    """Rewrite `![alt](local/path.png)` to a data URI so the page can show it.

    The page runs on an https origin and cannot fetch file:// paths, so
    without this a screenshot the model referenced was just a broken image
    icon. Cap per image and per message so a big render cannot break the doc.

    `extra_roots` is the session's `--add-dir` list. A render pipeline writes
    outside the project — a ComfyUI output directory, a scratch dir — and
    those paths were refused, so the one image somebody actually wanted to see
    was the one that stayed a broken reference. The containment rule itself
    stays: these are directories the USER named on the command line, not paths
    taken from model text.

    `room` is how many bytes of data URI this text may gain — what is left in
    the document it will be written into. Each image is shrunk to fit what
    remains, so a second picture arrives smaller rather than not at all; one
    that cannot be made to fit keeps its plain reference and says why.

    A picture that already fits goes in as its own bytes. It used to be
    re-encoded whatever its size: a 102 KB screenshot saved as PNG came out a
    215 KB JPEG with its text blurred, and a small animation came out still.

    `reduced` collects the ones that did NOT go in as their own bytes —
    `{reference, path, name, size, pixels}` — for the caller to store at full
    size (`Control._stage_originals`).
    """
    global _MD_IMG
    if _MD_IMG is None:
        import re
        _MD_IMG = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
    if "![" not in text:
        return text
    import base64
    added = 0
    spent = 0
    roots = []
    for candidate in (project_root, *extra_roots):
        try:
            roots.append(Path(candidate).expanduser().resolve())
        except (OSError, ValueError):
            continue

    def sub(match):
        nonlocal added, spent
        alt, ref = match.group(1), match.group(2).strip()
        if "://" in ref or ref.startswith("data:") or ref.startswith("#"):
            return match.group(0)
        try:
            path = Path(ref).expanduser()
            if not path.is_absolute():
                path = project_root / path
            path = path.resolve()
        except (OSError, ValueError):
            return match.group(0)
        # Only files under the project or a directory the user added. The
        # reference is model text, and the upload it triggers goes through no
        # approval — an injected `![x](../../.ssh/id_rsa.png)` would otherwise
        # ship any image on the machine to the page.
        if not any(_within(path, root) for root in roots):
            return match.group(0)
        if not path.is_file():
            return match.group(0)
        mime = IMAGE_TYPES.get(path.suffix.lower())
        if mime is None:
            return match.group(0)
        try:
            data = path.read_bytes()
        except OSError:
            return match.group(0)
        original = len(data)
        cap = MAX_IMG_BYTES
        if room is not None:
            # Base64 is 4 bytes for every 3; 120 is the markdown around it.
            cap = min(cap, max(0, (room - spent - 120) * 3 // 4))
        note, raw = None, data
        if original > cap:
            data, mime, note = _shrink_for_web(data, mime, path.suffix.lower(), cap)
        if len(data) > cap or added + len(data) > MAX_INLINE_BYTES:
            hint = "" if note is None else f" — {note}"
            if cap < MAX_IMG_BYTES and len(data) <= MAX_IMG_BYTES:
                # It would have fitted on its own: say what took the room, or
                # this reads as the image being too big, which it is not.
                hint += (" — this stretch of the conversation already holds "
                         "as much as one page document can; ask for it again "
                         "to see it")
            return (f"{match.group(0)}\n\n_[{path.name}: {original // 1024} KB — "
                    f"not inlined for the web view{hint}]_")
        added += len(data)
        caption = f"{alt}" if alt else path.name
        uri = f"![{caption}](data:{mime};base64,{base64.b64encode(data).decode('ascii')})"
        spent += len(uri)
        if reduced is not None and data is not raw:
            reduced.append({"reference": uri, "path": path, "name": path.name,
                            "size": original, "pixels": _pixels_as_shown(path)})
        return uri

    return _MD_IMG.sub(sub, text)


def _pixels_as_shown(path: Path) -> tuple[int, int] | None:
    """Width and height as a browser shows the file: a photograph taken with
    the phone on its side is stored lying down, with a note of which way is up."""
    try:
        from PIL import Image
        with Image.open(path) as img:
            w, h = img.size
            return (h, w) if img.getexif().get(0x0112) in (5, 6, 7, 8) else (w, h)
    except Exception:  # noqa: BLE001 — a size nobody could read is a size not said
        return None


def _stage_local_videos(text: str, project_root: Path, extra_roots: tuple[str, ...],
                        token) -> tuple[str, list[dict[str, Any]]]:
    """Find `![alt](local.mp4)` and put an "uploading" marker in its place.

    Returns the text and what to upload: `{marker, path, original, name,
    caption, size}` for each reference, in order. The rule for which files may
    go is the one for pictures: under the project or a directory the user
    added with `--add-dir`, after links are resolved. The reference is model
    text and the upload asks nobody — a path outside those is left as it was
    written. A file over the limit keeps its reference and says so.
    """
    global _MD_IMG
    if _MD_IMG is None:
        import re
        _MD_IMG = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
    if "![" not in text:
        return text, []
    roots = []
    for candidate in (project_root, *extra_roots):
        try:
            roots.append(Path(candidate).expanduser().resolve())
        except (OSError, ValueError):
            continue
    staged: list[dict[str, Any]] = []

    def sub(match):
        alt, ref = match.group(1), match.group(2).strip()
        if "://" in ref or ref.startswith("data:") or ref.startswith("#"):
            return match.group(0)
        try:
            path = Path(ref).expanduser()
            if not path.is_absolute():
                path = project_root / path
            path = path.resolve()
        except (OSError, ValueError):
            return match.group(0)
        if path.suffix.lower() not in VIDEO_TYPES:
            return match.group(0)
        if not any(_within(path, root) for root in roots) or not path.is_file():
            return match.group(0)
        try:
            size = path.stat().st_size
        except OSError:
            return match.group(0)
        if size > MAX_VIDEO_BYTES:
            return (f"{match.group(0)}\n\n_[{path.name}: {_megabytes(size)} — not shown in the "
                    f"web view: over the {_megabytes(MAX_VIDEO_BYTES)} limit for one video]_")
        marker = f"{VIDEO_PENDING}{token()}"
        caption = alt or path.name
        staged.append({"marker": marker, "path": path, "original": match.group(0),
                       "name": path.name, "caption": caption, "size": size})
        return f"![{caption}]({marker})"

    return _MD_IMG.sub(sub, text), staged


def _megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):.0f} MB" if size >= 1024 * 1024 else f"{max(1, round(size / 1024))} KB"


_MEDIA_PATH = None         # compiled lazily, once


def _media_path(answer: Any) -> str | None:
    """The place `put_page_media` says the file is, if it is one a page may ask for."""
    global _MEDIA_PATH
    if _MEDIA_PATH is None:
        import re
        _MEDIA_PATH = re.compile(r"media/[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
    path = answer.get("path") if isinstance(answer, dict) else None
    return path if isinstance(path, str) and _MEDIA_PATH.fullmatch(path) else None


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _shrink_for_web(data: bytes, mime: str, suffix: str,
                    cap: int = MAX_IMG_BYTES) -> tuple[bytes, str, str | None]:
    """Downscale a big image so it fits the chat, using Pillow when installed.

    A camera-sized JPG blew past every cap and came back to the user as a
    "not inlined" note. Pillow is not required, but if it is around we resize
    to a web-friendly width and re-encode; without it, big images stay big
    and skip inlining, with a note saying how to enable it.

    Two things decide whether it fits, and both used to be wrong for the same
    picture — a photograph saved as PNG (user, 2026-10-10, 1,638 KB shown as
    "not inlined"):

    - **The output format follows the image, not the filename.** Re-encoding a
      photograph as PNG because its name ends in `.png` kept it at 1.4 MB;
      the same picture as JPEG is 295 KB. PNG is kept only when the image
      actually carries transparency, which is the thing JPEG cannot do.
    - **One pass is not an answer.** If 1400 px still does not fit, step down
      and try again instead of giving up.

    `cap` is what "fits" means for this call. The default is the per-image
    ceiling; a caller writing into a document that is already partly full
    passes what is left of it.
    """
    global _PIL_MISSING_NOTED
    if mime == "image/svg+xml":
        return data, mime, None
    if len(data) <= cap and cap < MAX_IMG_BYTES:
        return data, mime, None      # already fits the room there is
    try:
        from PIL import Image
        import io as _io
    except ImportError:
        if not _PIL_MISSING_NOTED:
            _PIL_MISSING_NOTED = True
            return data, mime, "install Pillow to auto-downscale"
        return data, mime, None
    try:
        img = Image.open(_io.BytesIO(data))
        img.load()
        # The copy is re-encoded without the camera's note of which way is up,
        # so it is turned here: a photograph taken sideways lay on its side.
        from PIL import ImageOps
        img = ImageOps.exif_transpose(img)
        # Transparency is the only reason to pay PNG's size for a photograph.
        keeps_alpha = (img.mode in ("RGBA", "LA")
                       or (img.mode == "P" and "transparency" in img.info))
        best: bytes | None = None
        best_mime = mime

        def encode(dimension: int, quality: int, alpha: bool) -> tuple[bytes, str]:
            frame = img
            w, h = img.size
            if max(w, h) > dimension:
                scale = dimension / max(w, h)
                frame = img.resize((max(1, int(w * scale)), max(1, int(h * scale))),
                                   Image.LANCZOS)
            buf = _io.BytesIO()
            if alpha:
                frame.save(buf, "PNG", optimize=True)
                return buf.getvalue(), "image/png"
            flat = frame
            if frame.mode in ("RGBA", "LA", "P"):
                # Transparency onto white: a chat bubble has a light background
                # and a picture that shows beats one that does not.
                flat = Image.new("RGB", frame.size, (255, 255, 255))
                rgba = frame.convert("RGBA")
                flat.paste(rgba, mask=rgba.split()[-1])
            flat.convert("RGB").save(buf, "JPEG", quality=quality,
                                     optimize=True, progressive=True)
            return buf.getvalue(), "image/jpeg"

        # Transparency first when the image has it; then, only if nothing fit,
        # the same ladder flattened onto white.
        passes = (True, False) if keeps_alpha else (False,)
        for alpha in passes:
            ladder = SHRINK_LADDER if cap >= MAX_IMG_BYTES else SHRINK_LADDER + TIGHT_RUNGS
            for dimension, quality in ladder:
                candidate, out_mime = encode(dimension, quality, alpha)
                if best is None or len(candidate) < len(best):
                    best, best_mime = candidate, out_mime
                if len(candidate) <= cap:
                    return candidate, out_mime, None
    except Exception:  # noqa: BLE001 - a corrupt or exotic image should not break the turn
        return data, mime, None
    # Nothing fit. Hand back whichever is smaller; the caller decides what to
    # say about it.
    if best is not None and len(best) < len(data):
        return best, best_mime, None
    return data, mime, None


DEAF_AFTER = 3             # failed reads of the inbox in a row before the head says so
FLUSH_EVERY = 0.03         # seconds; streaming deltas coalesce into one write
POLL_ACTIVE = 0.15         # seconds between reads of web input while the session is busy
POLL_IDLE = 0.5            # … and once it has been quiet for ACTIVE_WINDOW
ACTIVE_WINDOW = 60.0       # seconds of quiet before polling slows down
# How often the inbox is read, by how long NOTHING has happened in the session.
#
# It used to stop at the second rung: half a second, for as long as the
# process lived. Measured on 2026-11-10 (Cloud Monitoring, 24 h): 34.1 million
# Firestore reads a day, and 22 control pages live — their median uptime a
# WEEK, the oldest 41 days — each asking twice a second whether anyone had
# typed. A poll is six billed reads (the publication, four fixed documents
# whether or not they exist, and a query that is charged one read for
# returning nothing), so an idle session cost a million reads a day to learn
# nothing. Cost has to follow use, and what an unattended session uses is
# none.
#
# The price of the lower rungs is latency on the FIRST web message after a
# long quiet: up to the interval. Typing in the terminal is activity and
# resets it at once; someone opening the page announces themselves (see
# VIEWER_FLOOR) so the wait is spent while they are still reading; and the
# page is told the interval, so "sending…" can say what it is waiting for.
POLL_LADDER = (
    (0.0, POLL_ACTIVE),
    (ACTIVE_WINDOW, POLL_IDLE),
    (600.0, 2.0),
    (3600.0, 15.0),
)
# While an approval or a question is waiting, never slower than this. It used
# to be the FASTEST state — 0.15 s for as long as the card sat there — so a
# card left overnight was the most expensive thing a session could do: forty
# reads a second, waiting for a person.
PENDING_FLOOR = 5.0
# Someone has the page open and is using it (the page says so, see `viewer`
# in the control document): not slower than this, so their message is not the
# thing that pays the wait. Not POLL_ACTIVE — a tab left open would otherwise
# hold a session at full cadence, which is the bill this ladder exists to stop.
VIEWER_FLOOR = 1.0
VIEWER_WINDOW = 90.0       # seconds a viewer's last sign of life counts for


# ── being told, instead of asking ───────────────────────────────────────────
# The ladder above makes asking cheaper. This makes it unnecessary: an MCP
# from 2026-11-10 on has `wait_for_responses`, which holds a Firestore
# listener open and answers when the page WRITES — billed for the documents
# that change, nothing while none do, and delivered in a tenth of a second
# rather than at the next tick. Measured through the real server: a write
# reached this side in 67 ms, and an idle wait read nothing.
LISTEN_WAIT = 25.0         # seconds one call is held open
# While the listener is delivering, the inbox is still READ this often. Not
# for speed — as the check on the listener itself: a stream can stop without
# raising anywhere, and a listener that is trusted because it is quiet is the
# failure this project keeps finding. Ten minutes is 144 reads of six a day.
RECONCILE_EVERY = 600.0
# A healthy listener answers at least once per LISTEN_WAIT. Past this without
# an answer it is not healthy, whatever it last said.
LISTEN_STALE = LISTEN_WAIT + 30.0
# How many times the reconcile read may find something the listener never
# delivered before the listener is no longer believed.
LISTEN_MISSES_ALLOWED = 1


def _is_unknown_tool(error: Any) -> bool:
    """The server saying it has no such tool — and nothing else. "publication
    not found" also arrives as a tool error; reading that as "no such tool"
    would switch the listener off for good over a page that was unpublished."""
    return str(error or "").lstrip().lower().startswith("unknown tool")


def poll_interval(quiet: float, *, pending: bool = False, viewer: bool = False) -> float:
    """Seconds until the next read of the inbox."""
    interval = POLL_LADDER[0][1]
    for after, seconds in POLL_LADDER:
        if quiet >= after:
            interval = seconds
    if pending:
        interval = min(interval, PENDING_FLOOR)
    if viewer:
        interval = min(interval, VIEWER_FLOOR)
    return interval
BEAT_EVERY = 5.0           # seconds; the page shows "disconnected" past a few misses
# …while someone can see it. The heartbeat exists so a session that DIED
# (killed, the machine gone — it cannot say goodbye) stops looking alive, and
# five seconds is how fast a person watching should find out. Nobody is
# watching a session that has sat idle for a week, and it was writing 17,280
# heartbeats a day regardless: 22 sessions, 420,000 writes a day, and each
# one a billed read for every browser tab subscribed to the head (measured
# 2026-11-10). Unwatched and idle, it now beats this often — and the head
# says which, so the dashboard judges "connected" against the interval the
# session is actually keeping rather than one it has stopped keeping.
BEAT_IDLE = 300.0
# Every call the page makes is bounded. `_call` holds `self._lock`, so one that
# never returns used to hold it forever: the writer stopped flushing, the
# poller stopped reading, the heartbeat stopped — the page froze solid while
# the terminal carried on as if nothing were wrong (user, 2026-11-08: "scivo
# 웹채팅에서는 멈춰있고 cmd에서는 [정상]"). A hang is now an error, which is a
# thing that can be reported, instead of silence.
CALL_TIMEOUT = 45.0
# How long the page may be behind before the terminal is told. Longer than a
# couple of write cycles, so an ordinary burst does not raise it.
STUCK_AFTER = 60.0
STATE_FILE = Path(".scivo") / "control.json"

# ── one session drives a page at a time ─────────────────────────────────────
# A project has ONE control page, and nothing stopped a second session in the
# same project from starting on it: it deleted the first session's transcript
# ("clear previous sessions" — the first was not previous, it was running),
# and from then on the two took turns writing the head, so the page showed
# one conversation, then the other, every few seconds (review 2026-11-10,
# reproduced). The session that owns the page now says so in a small document
# of its own, and a newcomer reads it before touching anything.
LEASE_COLLECTION = "lease"          # readable in one cheap call; `content` is not
LEASE_DOC = "owner"
LEASE_EVERY = 60.0                  # seconds between renewals while nothing asks
LEASE_ANSWER_WAIT = 4.0             # how long a holder is given to answer "are you there?"


def _last_heard(lease: dict) -> str:
    """`; it was last heard from 10 h 12 min before this` — or nothing."""
    try:
        seconds = max(0, int((_now_ms() - int(lease["at"])) / 1000))
    except (KeyError, TypeError, ValueError):
        return ""
    if seconds < 90:
        span = f"{seconds} s"
    elif seconds < 5400:
        span = f"{seconds // 60} min"
    else:
        span = f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"
    return f"; it was last heard from {span} before this"


class PageInUse(RuntimeError):
    """Another live session is driving this project's page."""


# Where the page file leaves room for its own id (see `page_id`).
PAGE_MARK = "__SCIVO_PAGE__"


def page_source() -> str:
    """The page as it is on disk."""
    return resources.files("scivo_harness").joinpath("control_page.html").read_text(encoding="utf-8")


def page_id(source: str) -> str:
    """Which page this is: of its bytes, so any change to the page changes it."""
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]


def page_html() -> str:
    """The page as it is published: the file, knowing its own id.

    The dashboard reads a page's HTML once, when a tab opens it. A session
    that restarts on a newer harness publishes a newer page under the same
    address, and a tab already open went on running the old one for as long
    as it stayed open. The head names the page the session published
    (`page`); the page compares that with the id written here.
    """
    source = page_source()
    return source.replace(PAGE_MARK, page_id(source))


def agents_setting(root: Any) -> bool:
    """Whether this project's sessions take messages from other agents.

    Off unless the file says `{"on": true}` — a file that is missing, cannot
    be read or says anything else is a no: this decides who may start a turn
    in a session that holds a shell."""
    try:
        # A switch that came with a repository is nobody's word on this machine.
        if not folder_trust.applies(root, AGENTS_FILE):
            return False
        said = json.loads((Path(root) / AGENTS_FILE).read_text())
    except Exception:  # noqa: BLE001
        return False
    return isinstance(said, dict) and said.get("on") is True


def agents_why(root: Any) -> str | None:
    """Why this project's sessions take no agents' messages, in one word; None
    where they do.

    "never" — there is no switch file; "off" — it is the owner's and does not
    say on; "held" — git tracks it and nobody on this machine said yes to it
    as it reads now, so it is not applied; "unknown" — it is inside a
    repository and git could not be asked. The last two are a switch its
    owner may believe is on (feedback 1fde65ce1056: a session started taking
    nothing, on a project left at `/agents noask`, and said nothing)."""
    if root is None:
        return "never"
    try:
        where = folder_trust.standing(root, AGENTS_FILE)
    except Exception:  # noqa: BLE001
        return "off"
    if where == "absent":
        return "never"
    if where in ("came", "unknown"):
        return "held" if where == "came" else "unknown"
    return None if agents_setting(root) else "off"


def agents_asks(root: Any) -> bool:
    """Whether the owner is asked before an agent's message is acted on.

    Yes, unless the file says `{"on": true, "ask": false}` in those words
    (`/agents noask`). A file that is missing, cannot be read, is off, or
    says anything else about asking is a yes: not asking is something the
    owner said, never something that was left unsaid."""
    try:
        if not folder_trust.applies(root, AGENTS_FILE):
            return True
        said = json.loads((Path(root) / AGENTS_FILE).read_text())
    except Exception:  # noqa: BLE001
        return True
    return not (isinstance(said, dict) and said.get("on") is True and said.get("ask") is False)


def agents_asking(root: Any) -> str:
    """How much the owner is asked in a turn another agent's message started:
    "all", "excess" or "none".

    `{"on": true, "ask": true}` is "excess" — what `/agents on` writes, and
    what it wrote before 2026-12-21 when it meant asking about everything
    (the owner chose that those projects change with the word). The word
    False is "none" (`/agents noask`). Everything else — `"all"` as `/agents
    ask` writes it, a file that is off, missing, unreadable, or says anything
    else — is "all": asking less is something the owner said."""
    try:
        if not folder_trust.applies(root, AGENTS_FILE):
            return "all"
        said = json.loads((Path(root) / AGENTS_FILE).read_text())
    except Exception:  # noqa: BLE001
        return "all"
    if not (isinstance(said, dict) and said.get("on") is True):
        return "all"
    return "none" if said.get("ask") is False else "excess" if said.get("ask") is True else "all"


def set_agents(root: Any, on: bool, ask: Any = True) -> None:
    """Keep the switch in the project folder, so it is this project's on this
    machine and a restarted session starts as the last one was left. `ask` is
    True (asked for what goes too far), "all" (asked for everything) or False
    (not asked). Off is never "not asking": turned on again later, it asks."""
    path = Path(root) / AGENTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = True if not on else False if ask is False else "all" if ask == "all" else True
    path.write_text(json.dumps({"on": bool(on), "ask": kept, "at": _now_ms()}))
    # Set at the session's prompt by its owner: their yes to these words, and
    # to no others — a file git tracks is read only as it was last set here.
    folder_trust.accept(path)


def _said_earlier(pieces: list[str]) -> tuple[list[str], dict | None]:
    """(what goes back of the things a session said before its last in a
    turn, and how much there was): the nearest to the answer are kept, whole,
    up to `AGENT_EARLIER` characters; where even the nearest is longer than
    that, its start is kept and it says it was cut."""
    if not pieces:
        return [], None
    kept: list[str] = []
    room = AGENT_EARLIER
    for piece in reversed(pieces):
        if len(piece) > room:
            if not kept:
                kept.append(piece[:AGENT_EARLIER]
                            + f"\n\n…[cut: this was longer than {AGENT_EARLIER} characters]")
            break
        kept.append(piece)
        room -= len(piece)
    kept.reverse()
    before = {"said": len(pieces), "chars": sum(map(len, pieces))}
    if len(kept) < len(pieces):
        before["left_out"] = len(pieces) - len(kept)
    return kept, before


_NOT_A_NAME = None         # compiled lazily, once
_DATA_PICTURE = None


def agent_name(given: Any) -> str:
    """The name an agent gave, cut down to a name. It is what the agent says
    of itself — a label on a bubble, never a reason to trust the message —
    and it is printed inside the note the model reads, so nothing that could
    close a quote or start a line survives."""
    global _NOT_A_NAME
    if _NOT_A_NAME is None:
        _NOT_A_NAME = re.compile(r"[^\w .\-]+")
    name = " ".join(_NOT_A_NAME.sub(" ", str(given or "")).split())[:AGENT_NAME].strip()
    return name or "an agent"


def _is_ms(value: Any) -> bool:
    """A time in milliseconds, as a writer's clock gave it."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def is_own_line(event: Any) -> bool:
    """An event that is the harness's own line and not something the session
    (the model) said — the context line, a local command's output."""
    return isinstance(event, dict) and event.get(OWN_LINE) is True


def is_agents(item: Any) -> bool:
    """A message in the box that an agent sent, as against one the owner typed."""
    return isinstance(item, dict) and bool(item.get("agent"))


@dataclass
class Held:
    """One message from the page that the session has not started on."""
    item: Any                      # what the prompt is handed: the text, or {text, images}
    mid: str = ""                  # the id of the inbox document it came in
    index: int | None = None       # its event in the log, where it has one
    shown: bool = False            # the page has been told it is waiting


class WebBox:
    """What the page sent and the session has not started on.

    It was an `asyncio.Queue`, and it answers the calls the session made on
    one — `get`, `get_nowait`, `put`, `empty` — so the prompt reads it as
    before. A queue cannot give a message back, and that is the call this adds
    (user, 2026-12-15: a message typed while a turn runs is shown as waiting,
    with a way to cancel it): `cancel(mid)` takes one out by the id of the
    document it came in, for as long as it has not left for a turn.

    Two things are said to whoever owns the box, because the page shows them:
    `on_take(held)` as a message leaves for a turn, and `on_strand(held)` when
    a message is in the box and nobody is waiting to take it — so a message an
    idle prompt takes at once is never drawn as "waiting".
    """

    def __init__(self) -> None:
        self._held: list[Held] = []
        self._waiters: list[asyncio.Future] = []
        self._last: Held | None = None
        self.on_take = None
        self.on_strand = None

    def empty(self) -> bool:
        return not self._held

    def waiting(self) -> list[Held]:
        """What is in the box, oldest first."""
        return list(self._held)

    def peek(self) -> Any:
        """The next message, left where it is. None when there is none."""
        return self._held[0].item if self._held else None

    def _wake_one(self) -> bool:
        while self._waiters:
            waiter = self._waiters.pop(0)
            if not waiter.done():
                waiter.set_result(None)
                return True
        return False

    def hold(self, held: Held, front: bool = False) -> bool:
        """Put a message in. True when a prompt was waiting for one — it is
        that prompt's next turn, not a message that waits."""
        if front:
            self._held.insert(0, held)
        else:
            self._held.append(held)
        return self._wake_one()

    def put_nowait(self, item: Any) -> None:
        self.hold(Held(item))

    async def put(self, item: Any) -> None:
        self.hold(Held(item))

    def put_back(self, item: Any) -> None:
        """Return the message just taken, as the one it was and at the front.

        The prompt waits on the keyboard and on this box at once; when both
        answer, the page's message is kept for the next prompt. Put at the
        end it went behind a later message, and as a new entry it could no
        longer be cancelled or shown as waiting.
        """
        last, self._last = self._last, None
        held = last if last is not None and last.item is item else Held(item)
        if not self.hold(held, front=True):
            self._strand()

    def _leave(self, held: Held) -> Any:
        self._last = held
        if self.on_take is not None:
            self.on_take(held)
        return held.item

    def _strand(self) -> None:
        if self.on_strand is not None:
            for held in list(self._held):
                if not held.shown:
                    self.on_strand(held)

    def get_nowait(self) -> Any:
        if not self._held:
            raise asyncio.QueueEmpty
        return self._leave(self._held.pop(0))

    async def get(self) -> Any:
        while not self._held:
            waiter = asyncio.get_running_loop().create_future()
            self._waiters.append(waiter)
            try:
                await waiter
            except BaseException:
                waiter.cancel()
                with contextlib.suppress(ValueError):
                    self._waiters.remove(waiter)
                # Woken for a message and stopped before taking it: the next
                # reader gets the wake-up, and where there is none the
                # message is one that waits, and is said to be.
                if self._held and not self._wake_one():
                    self._strand()
                raise
        return self._leave(self._held.pop(0))

    def cancel(self, mid: str) -> Held | None:
        """Take the message that came in document `mid` back out, if it is
        still here. None when it is not — it left for a turn, or never came."""
        for at, held in enumerate(self._held):
            if mid and held.mid == mid:
                return self._held.pop(at)
        return None


def merge_web_messages(items: list) -> Any:
    """Fold everything the page sent while a turn was running into one message.

    The queue hands out one message per prompt, so a second line typed while
    the session was busy waited for the turn AFTER the one it was queued for —
    and the second line is usually the correction to the first ("아니지 …")
    (user, 2026-10-10). Sent together, they read as what they are: one thought,
    revised.

    Text joins with a blank line between sends; images accumulate. A single
    item is returned unchanged, so the common path is untouched.
    """
    if len(items) <= 1:
        return items[0] if items else ""
    texts: list[str] = []
    images: list = []
    for item in items:
        if isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            images.extend(item.get("images") or [])
        else:
            text = str(item or "").strip()
        if text:
            texts.append(text)
    joined = "\n\n".join(texts)
    if images:
        return {"text": joined, "images": images}
    return joined


def _net_kind(name: str, arguments: dict) -> str:
    """What a call on this channel was FOR, in the network log's 20 characters.
    Never the document's content, and never a session or publication id."""
    if name == "put_page_data":
        doc = str(arguments.get("doc_id") or "")
        if doc.startswith("log-"):
            return "page-chunk"
        if doc.startswith("commands-"):
            return "page-commands"
        return "page-" + (doc or "put")[:14]
    return {"list_responses": "page-read", "wait_for_responses": "page-listen",
            "clear_page_data": "page-clear", "update_publication": "page-publish",
            "publish_page": "page-publish"}.get(name, "page-" + name[:14])


def _rejects_since_seq(error: Any) -> bool:
    """Did this failure come from the server not knowing the argument?"""
    text = str(error or "").lower()
    return "since_seq" in text and any(
        marker in text for marker in
        ("unexpected", "unknown", "extra", "not permitted", "validation", "invalid"))


def _is_time(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class Link:
    pub_id: str
    url: str

    def to_json(self) -> dict[str, str]:
        return {"pub_id": self.pub_id, "url": self.url}


@dataclass
class _Approval:
    rid: str
    index: int
    future: asyncio.Future


@dataclass
class _Question:
    rid: str
    index: int
    future: asyncio.Future


@dataclass
class Control:
    """The live channel. Created by `/scivo-control`, closed by `off` or exit."""

    config: ScivoConfig
    project_name: str
    project_id: str
    model: str
    # The session's `--add-dir` directories: image references under them inline
    # as well as ones under the project.
    extra_roots: tuple[str, ...] = ()

    link: Link | None = None
    sid: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    messages: WebBox = field(default_factory=WebBox)
    interrupt_requested: asyncio.Event = field(default_factory=asyncio.Event)
    errors: list[str] = field(default_factory=list)

    _client: ScivoClient | None = None
    _stack: AsyncExitStack | None = None
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _dirty: set[int] = field(default_factory=set)
    _rev: int = 0
    _wake: asyncio.Event = field(default_factory=asyncio.Event)
    # When a flush last got everything through. None until the first one: a
    # page that never wrote and a page that stopped writing are not the same
    # state and must not read the same.
    _last_flush: float | None = None
    _stuck_said: bool = False
    # Where the session is editing right now, for the dashboard to draw a
    # caret on. Written through the writer loop rather than as its own task:
    # that loop is already bounded and backed off, and a caret is not worth a
    # second path to the network.
    _focus: dict[str, Any] | None = None
    _focus_dirty: bool = False
    _tasks: list[asyncio.Task] = field(default_factory=list)
    # Videos being uploaded for the page: one task per reply that named any,
    # one upload at a time across them, each on a connection of its own.
    _media_tasks: set = field(default_factory=set)
    _media_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _video_seq: int = 0
    _assistant: int | None = None
    _approvals: dict[str, _Approval] = field(default_factory=dict)
    _questions_pending: dict[str, _Question] = field(default_factory=dict)
    _inbox_seen: int = 0
    _inbox_ids: set = field(default_factory=set)
    # Inbox documents the page withdrew (✕ on a waiting message), by id: a
    # cancel is acted on once, and a message cancelled before this session
    # read it is never taken afterwards.
    _cancelled_ids: set = field(default_factory=set)
    # Waiting messages the page asked to hand to the turn that is running
    # ("Send now" on a waiting bubble; user, 2026-12-30), by the id of the
    # message: acted on once. `on_now(held)` is the session's side of it —
    # it answers "" when it took the message, or why it did not — and
    # `now_ok` is set by the session as each turn begins: False for a turn
    # another agent's message started, which the owner's words never join.
    _now_ids: set = field(default_factory=set)
    on_now: Any = None
    now_ok: bool = True
    # Whether another agent may write into this chat (`/agents on`; kept in
    # the project folder, read when the object is made). The messages taken
    # in and not yet answered, by id; when each was taken, for the hourly
    # limit; and what has been said back about each — `_replies` is what is
    # still to be written to the page's store, `_replies_said` the last word.
    agents_ok: bool = False
    # Whether the owner is asked before an agent's message is acted on. Only
    # the word False is "no" (`/agents noask`); see `agents_unasked`.
    agents_ask: bool = True
    # How much they are asked: "all", "excess" (`/agents on`) or "none". Kept
    # beside `agents_ask` — the word older readers of the head know — and
    # never allowed to say less than it does (`_asking`).
    agents_asking: str = "all"
    _agent_open: dict = field(default_factory=dict)
    _agent_times: list = field(default_factory=list)
    _replies: dict = field(default_factory=dict)
    _replies_said: dict = field(default_factory=dict)
    _head_agents: bool | None = None
    _head_agents_ask: bool | None = None
    _head_agents_asking: str | None = None
    # How full the model's context was when the session last measured it —
    # `{percent, tokens, limit, at}`, set by the REPL at the end of a turn —
    # or None for a session that has measured nothing yet. On the head for an
    # agent on the connector, which reads nothing else of a session and wants
    # to know before it sends a long message (feedback 957c377c3685).
    context: dict | None = None
    _head_context: dict | None = None
    # The highest `seq` already taken in. Sent with every poll so the server
    # returns the documents it rewrites in place plus only NEW messages: this
    # poll used to fetch every message of the session, twice a second, to
    # discover nothing — 99 documents a tick on a long-running session, and
    # 98% of the project's Firestore bill (user, 2026-10-10). The conversation
    # is not in those documents; they are a delivery queue and this side
    # already holds what it has taken in.
    _inbox_watermark: int = 0
    # Every scivo tool refuses arguments it does not know, so an MCP older
    # than `since_seq` would fail EVERY poll and the inbox would go silent.
    # Detected once, from the first failure, and never sent again.
    _since_seq_supported: bool = True
    _interrupt_seen: int = 0
    # The page's own "someone is here" mark, and when (on OUR clock) it last
    # changed. Compared for change, never against the wall clock: it is
    # stamped by a browser, and a phone whose clock is a minute out must not
    # read as absent — or as permanently present.
    _viewer_mark: Any = None
    _viewer_at: float = 0.0
    # When a line was last typed at this session's terminal (see `user`).
    _terminal_at: int | None = None
    _poll_s: float = POLL_ACTIVE
    # Set when something happens HERE while the poller is in one of its long
    # sleeps, so a session that has just woken — a line typed in the terminal,
    # an approval card posted — is not deaf to the page for the rest of a
    # fifteen-second nap it began while idle.
    _poll_wake: asyncio.Event = field(default_factory=asyncio.Event)
    # The listener: whether this MCP has one, where we are in its stream, and
    # when it last answered. `_listen_trusted` goes False for the rest of the
    # session if the reconcile read keeps finding what it never delivered.
    _listen_supported: bool = True
    _listen_trusted: bool = True
    _listen_cursor: str = ""
    _listen_at: float = 0.0
    _listen_misses: int = 0
    _listen_why: str = ""
    _started: int = 0
    # When the turn that is running began, or None: `waiting`, which the REPL
    # sets, reads and writes this.
    _turn_since: int | None = None
    _head_turn: int | None = None
    _head_takes_now: bool = False
    # Why agents' messages are not taken, as read when the session started.
    _agents_why: str | None = None
    _head_agents_why: str | None = None
    # Replies of earlier sessions to write back after the page is cleared, and
    # whether an agent has been writing to this page at all.
    _kept_replies: list = field(default_factory=list)
    _agents_wrote: bool = False
    _head_chunks: int = -1
    # What the head last told the page about our own rhythm. A change in
    # either is written at once: a head still promising a beat every five
    # seconds, from a session that has gone to five minutes, reads as dead.
    _head_beat_every: float = BEAT_EVERY
    _head_waiting: list = field(default_factory=list)
    _head_queued: list = field(default_factory=list)
    _head_hint: bool = False
    # Since when (wall clock, ms) this session has been unable to read what
    # is typed to it, or None. It goes in the head because the heartbeat is a
    # WRITE: on 2026-11-29 six sessions on one machine could not read their
    # inboxes, each said so in its own log, and every one of them stayed
    # "live" on every screen for as long as a beat still got through.
    _deaf_since: int | None = None
    _head_deaf: int | None = None
    # The lease: when it was last renewed, and whether something (a viewer, a
    # newcomer asking "are you there?") wants it renewed now.
    _lease_at: float = 0.0
    _lease_due: bool = False
    _claim_note: str = ""
    # What was typed on the page for an earlier session and never taken by
    # it: `{text, at, images?}`, oldest first. `unread_known` is False when
    # the earlier session's log could not be read, so "never taken" could
    # not be checked and every message of its inbox is listed.
    unread: list = field(default_factory=list)
    unread_known: bool = True
    _unread_left_out: int = 0
    # This channel's own calls, in the shared network log (see netlog.py).
    _net: Tally = field(default_factory=Tally)
    # Set when another session took the page: this one has stopped writing to
    # it and says so, instead of fighting over the head.
    taken_by: str = ""
    _last_activity: float = 0.0

    @property
    def active(self) -> bool:
        return self._client is not None

    # ------------------------------------------------------------ lifecycle

    async def start(self, take: bool = False) -> Link:
        """Publish (or reuse) the page and start driving it.

        `take` is the person saying "this session, not the one that has it":
        without it a page another live session is driving is left alone and
        `PageInUse` says who has it.
        """
        if self.active and self.link:
            return self.link
        self._stack = AsyncExitStack()
        self._client = await self._stack.enter_async_context(connect(self.config))
        self.sid = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        self.taken_by = ""
        try:
            self.link = await self._ensure_publication(take=take)
        except BaseException:
            # Nothing was started, so nothing may be left looking started: a
            # Control that failed here used to stay `active` with no tasks and
            # an MCP process nobody would close.
            stack, self._stack, self._client = self._stack, None, None
            await stack.aclose()
            raise
        self._started = _now_ms()
        self.events.clear()
        self._dirty.clear()
        self._assistant = None
        self._inbox_seen = 0
        self._inbox_ids = set()
        self._cancelled_ids = set()
        self._now_ids = set()
        # A message still in the box from before this page: it is still the
        # next turn, and the log it was shown in is the one cleared above.
        for held in self.messages.waiting():
            held.index, held.shown = None, False
        self._inbox_watermark = 0
        self._since_seq_supported = True
        self._interrupt_seen = 0
        self._viewer_mark = None
        self._viewer_at = 0.0
        self._listen_supported = True
        self._listen_trusted = True
        self._listen_cursor = ""
        self._listen_at = 0.0
        self._listen_misses = 0
        self._listen_why = ""
        self._last_activity = time.monotonic()     # a session that just started is not idle
        self.interrupt_requested.clear()
        await self._write_lease()
        await self._write_head(state="live")
        self._tasks = [
            asyncio.create_task(self._writer(), name="scivo-control-writer"),
            asyncio.create_task(self._poller(), name="scivo-control-poller"),
            asyncio.create_task(self._listener(), name="scivo-control-listener"),
        ]
        self.status("connected — this session is now driven from here as well as the terminal")
        self.say_agents()
        self.post_unread()
        return self.link

    async def put_commands(self, commands: list[dict[str, str]]) -> None:
        """The slash commands the page offers in its menu, once per session."""
        await self._call("put_page_data", pub_id=self.link.pub_id, collection="content",
                         doc_id=f"commands-{self.sid}", data={"sid": self.sid, "list": commands})

    def focus(self, slug: str, section: str, block_id: str | None,
              tool: str) -> None:
        """Say which paragraph the session is working on.

        The dashboard's Paper tab draws a marker on it — the one thing another
        editor had that ours did not: you could see where the agent was
        (user, 2026-11-09). Carries `at` so the reader can decide it is stale
        rather than needing a second write to clear it; a session that dies
        mid-edit would never send that clear.
        """
        if not self.active or not slug:
            return
        self._focus = {"doc": "focus", "sid": self.sid, "slug": slug,
                       "section": section or "", "block_id": block_id or "",
                       "tool": tool, "at": _now_ms()}
        self._focus_dirty = True
        self._wake.set()

    def note(self, markdown: str) -> None:
        """A line of the harness's own, shown on the page as rendered markdown:
        the output of a local command, the context line after a turn, what a
        setting was changed to.

        It is drawn as the model's words are (`kind: assistant`) and marked as
        not being them (`OWN_LINE`), because one reader has to tell the two
        apart: `agent_answered` sends an agent the last thing the SESSION said,
        and the context line is printed after it."""
        if self.active:
            self.end_assistant()
            self._append({"kind": "assistant", "text": markdown, "done": True, OWN_LINE: True})

    async def stop(self) -> None:
        if not self.active:
            return
        self.status("disconnected — the terminal has taken the session back", level="warn")
        for pending in self._approvals.values():
            if not pending.future.done():
                pending.future.set_result("deny")
        for pending in self._questions_pending.values():
            if not pending.future.done():
                pending.future.set_result(None)
        for mid in list(self._agent_open):
            self._agent_open.pop(mid)
            self._reply(mid, "not_read", why="the session closed before it answered this")
        try:
            await self._flush()
            await self._write_head(state="ended")
            # Given up on the way out, so the next session — the same one after
            # `/update`, usually — is not made to wait for it to run out.
            await self._call("clear_page_data", pub_id=self.link.pub_id,
                             collection=LEASE_COLLECTION, doc_id=LEASE_DOC)
            await self._call("update_publication", pub_id=self.link.pub_id, active=False)
        finally:
            with contextlib.suppress(Exception):
                self._net.flush()
            self._cancel_media()
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks = []
            if self._stack:
                await self._stack.aclose()
            self._client = None
            self._stack = None

    # ------------------------------------------------------------- the lease

    async def _read_lease(self, pub_id: str) -> dict | None:
        outcome = await self._call("list_responses", pub_id=pub_id, collection=LEASE_COLLECTION)
        if not outcome.ok:
            return None
        for row in outcome.items:
            if isinstance(row, dict) and row.get("id") == LEASE_DOC and row.get("sid"):
                return row
        return None

    async def _write_lease(self) -> None:
        import os
        import socket

        self._lease_at = time.monotonic()
        self._lease_due = False
        await self._call("put_page_data", pub_id=self.link.pub_id,
                         collection=LEASE_COLLECTION, doc_id=LEASE_DOC,
                         data={"sid": self.sid, "at": _now_ms(), "every": LEASE_EVERY,
                               "host": socket.gethostname(), "pid": os.getpid(),
                               "listening": self.listening, "project": self.project_name})

    async def _holder_alive(self, pub_id: str, lease: dict) -> tuple[bool, str]:
        """Is the session named in this lease still there? (verdict, why).

        Three questions, cheapest and surest first. The lease's own age: one
        long past its renewal is nobody's. This machine's process table, when
        the holder is on this machine: that answer is certain either way. And
        for a holder elsewhere, ASKING — the same mark the page writes when
        someone opens it, which a live session answers by renewing at once.
        """
        import os
        import socket

        age = (_now_ms() - int(lease.get("at") or 0)) / 1000
        every = float(lease.get("every") or LEASE_EVERY)
        if age > every * 2.5:
            return False, f"its lease ran out ({age:.0f}s old, renewed every {every:.0f}s)"
        if lease.get("host") == socket.gethostname() and lease.get("pid") == os.getpid():
            # This very process, before it re-executed itself (`/update` keeps
            # the pid). It gives the lease up on the way out; if that write
            # was lost, its own leftover must not lock it out of its page.
            return False, "it was this process before it restarted"
        if lease.get("host") == socket.gethostname() and lease.get("pid"):
            try:
                os.kill(int(lease["pid"]), 0)
            except ProcessLookupError:
                return False, f"its process ({lease['pid']}) is gone"
            except (PermissionError, ValueError, OverflowError):
                pass                         # exists, or unreadable: ask it instead
            else:
                return True, f"process {lease['pid']} on this machine"
        before = lease.get("at")
        # Its own document, not the holder's `control`: this write REPLACES
        # what is there, and that one carries the Stop counter a reloaded tab
        # resumes from. `seq` so a holder reading on a timer is handed it too.
        await self._call("put_page_data", pub_id=pub_id, collection="responses", doc_id="ping",
                         data={"doc": "control", "sid": lease["sid"], "reviewer": OWNER,
                               "viewer": _now_ms(), "seq": _now_ms()})
        deadline = time.monotonic() + LEASE_ANSWER_WAIT
        while time.monotonic() < deadline:
            await asyncio.sleep(1.0)
            again = await self._read_lease(pub_id)
            if again is None or again.get("sid") != lease["sid"]:
                return False, "it gave the page up"
            if again.get("at") != before:
                return True, "it answered"
        if lease.get("listening"):
            return False, (f"it was listening for the page and did not answer in "
                           f"{LEASE_ANSWER_WAIT:.0f}s")
        return True, (f"it did not answer in {LEASE_ANSWER_WAIT:.0f}s, but it reads the page on "
                      f"a timer and renewed its lease {age:.0f}s ago — it may still be there")

    async def _claim(self, link: Link, take: bool) -> dict | None:
        """Refuse a page someone else is driving. Returns the lease that was
        displaced, if there was one, so its holder can be told."""
        lease = await self._read_lease(link.pub_id)
        if lease is None or lease.get("sid") == self.sid:
            return None
        alive, why = await self._holder_alive(link.pub_id, lease)
        if alive and not take:
            where = lease.get("host") or "another machine"
            raise PageInUse(
                f"another session is driving this project's page — {lease['sid']} on {where} "
                f"({why}).\n  Two sessions on one page take turns overwriting it, so this one "
                "has left it alone.\n  `/scivo-control take` moves the page to THIS session; "
                "the other keeps running in its terminal and is told.")
        # When it last renewed its hold is the last time its loop is KNOWN to
        # have turned, and after a restart nothing else on the server says it:
        # the earlier session's head and log are cleared below.
        self._claim_note = (f"took the page over from {lease['sid']}"
                            + (f" on {lease['host']}" if lease.get("host") else "")
                            + ("" if alive else f" — {why}")
                            + _last_heard(lease))
        return lease

    async def _tell_displaced(self, link: Link, lease: dict) -> None:
        """Leave word for the session this one replaced. It reads its inbox
        like any other message; if it is gone, nobody reads this and the next
        start clears it."""
        await self._call("put_page_data", pub_id=link.pub_id, collection="responses",
                         doc_id="takeover",
                         data={"doc": "takeover", "sid": lease["sid"], "by": self.sid,
                               "reviewer": OWNER, "seq": _now_ms()})

    async def _yield_page(self, by: str) -> None:
        """Another session took the page: stop writing to it, and say so here.

        Not `stop()`: that marks the page ended and unpublishes it, which
        would be this session shutting down a page that is now someone
        else's.
        """
        if not self.active:
            return
        self.taken_by = by
        print(f"\n  [scivo-control] another session in this project ({by}) took the web page.\n"
              "  This session carries on here in the terminal and no longer writes to the page.\n"
              "  `/scivo-control take` brings it back.\n", flush=True)
        for pending in self._approvals.values():
            if not pending.future.done():
                pending.future.set_result("deny")
        for pending in self._questions_pending.values():
            if not pending.future.done():
                pending.future.set_result(None)
        self._cancel_media()
        current = asyncio.current_task()
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            if task is not current:
                task.cancel()
        await asyncio.gather(*(t for t in tasks if t is not current), return_exceptions=True)
        stack, self._stack, self._client = self._stack, None, None
        if stack is not None:
            await stack.aclose()

    async def _ensure_publication(self, take: bool = False) -> Link:
        """Reuse this project's control page if it still exists, else publish one.

        No passcode is issued. The dashboard signs the owner in to a
        `kind="control"` page from their own session — they are already logged
        in to reach the dock — and stamps `reviewer: "owner"`, which is the
        label every response here is checked against. `require_passcode` stays
        True with no codes minted, so the page opens for the owner and for
        nobody else: a visitor with the link has no code to present and none
        exists to be forwarded.
        """
        state_path = self.config.root / STATE_FILE
        stored: dict[str, Any] = {}
        if state_path.is_file():
            try:
                stored = json.loads(state_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                stored = {}

        source = page_source()
        html = source.replace(PAGE_MARK, page_id(source))
        # What THIS session sent, kept for the head: the file can be replaced
        # under a running session, and the head must go on naming the page
        # that is actually published.
        self.page = page_id(source)
        if stored.get("pub_id") and stored.get("url"):
            outcome = None
            for attempt in range(3):   # a transient failure used to orphan the live page
                outcome = await self._call("update_publication", pub_id=stored["pub_id"],
                                           html=html, active=True, require_passcode=True,
                                           kind="control")
                if outcome.ok:
                    break
                await asyncio.sleep(0.5 * (attempt + 1))
            if outcome is not None and outcome.ok:
                link = Link(stored["pub_id"], stored["url"])
                # BEFORE anything of an earlier session is cleared: "earlier"
                # was assumed, and the session being cleared was sometimes
                # still running.
                displaced = await self._claim(link, take)
                if stored.get("passcode"):
                    await self._retire_passcodes(link, state_path)
                # BEFORE the clear, which takes the inbox with it: what was
                # typed at a session that had stopped is the one thing in
                # there nobody has seen yet.
                await self._collect_unread(link)
                # And the answers agents were given by earlier sessions: kept,
                # where the log they sat beside is not.
                await self._keep_replies(link)
                await self._clear_previous_sessions(link)
                await self._put_kept_replies(link)
                if displaced is not None:
                    await self._tell_displaced(link, displaced)
                return link
            # Publishing anew: close the old page first, or it stays active
            # with a stale head the owner may still have open.
            try:
                await self._call("update_publication", pub_id=stored["pub_id"], active=False)
            except Exception:  # noqa: BLE001
                pass

        published = await self._call(
            "publish_page",
            title=f"scivo-control · {self.project_name}",
            description="Drive a local scivo session from the web. Owner only.",
            html=html,
            require_passcode=True,
            # The dashboard knows this kind: it docks the page in the project's
            # corner and keeps it out of the Published list, where a link that
            # drives someone's terminal does not belong.
            kind="control",
        )
        if not published.ok or not isinstance(published.first, dict):
            raise RuntimeError(f"could not publish the control page: {published.error}")
        pub = published.first
        link = Link(pub["pub_id"], pub["url"])
        self._remember(link, state_path)
        return link

    def _remember(self, link: Link, state_path: Path) -> None:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(link.to_json(), indent=2) + "\n", encoding="utf-8")
        state_path.chmod(0o600)

    async def _collect_unread(self, link: Link) -> None:
        """Find the messages typed on the page that no session ever took.

        A message is a document in the page's inbox, stamped with the id of
        the session it was typed at. A session that takes one writes it into
        its own log; it does not mark the document. So "never taken" is: in
        the inbox under an earlier session's id, and not in that session's
        log. The log is read only when there is such a message to place —
        it is the whole transcript, and most starts have nothing to look for.
        """
        self.unread, self.unread_known, self._unread_left_out = [], True, 0
        try:
            listed = await self._call("list_responses", pub_id=link.pub_id)
            rows = sorted(
                (d for d in (listed.items if listed.ok else []) if isinstance(d, dict)
                 and d.get("doc") == "inbox" and "msgs" not in d
                 and d.get("reviewer") == OWNER and d.get("sid") and d.get("sid") != self.sid
                 and not d.get("cancelled")
                 and (str(d.get("text", "")).strip() or d.get("images"))),
                key=lambda d: (int(d.get("seq") or 0), str(d.get("id") or "")))
            if not rows:
                return
            logged = await self._call("list_responses", pub_id=link.pub_id, collection="content")
            taken: dict[tuple[str, str], int] = {}
            if logged.ok:
                for doc in logged.items:
                    if not isinstance(doc, dict) or not isinstance(doc.get("events"), list):
                        continue
                    for event in doc["events"]:
                        # In the log and never started on: still waiting when
                        # the session stopped, or taken back. Neither is a
                        # message that session read.
                        if isinstance(event, dict) and event.get("kind") == "user" \
                                and event.get("via") == "web" \
                                and event.get("state") not in {"queued", "cancelled", "moved"}:
                            key = (str(doc.get("sid") or ""), str(event.get("text") or ""))
                            taken[key] = taken.get(key, 0) + 1
            else:
                # Could not look. Not the same as "none were taken", and not
                # a reason to drop them: all are kept, and it is said.
                self.unread_known = False
            kept = []
            for row in rows:
                key = (str(row.get("sid")), str(row.get("text") or ""))
                if taken.get(key):
                    taken[key] -= 1
                    continue
                text = str(row.get("text") or "")
                item: dict[str, Any] = {
                    "text": text if len(text) <= UNREAD_TEXT else text[:UNREAD_TEXT] + "…",
                    "at": int(row.get("seq") or 0)}
                if row.get("images"):
                    item["images"] = len(row["images"])
                kept.append(item)
            self._unread_left_out = max(0, len(kept) - UNREAD_MAX)
            self.unread = kept[-UNREAD_MAX:]
        except Exception:  # noqa: BLE001 — never the reason a session fails to start
            self.unread = []

    def post_unread(self) -> None:
        """Put them on the page, where they were typed. Shown, not run: hours
        may have passed, and a message that left on its own would be one
        nobody chose to send."""
        if not self.active or not self.unread:
            return
        count = len(self.unread) + self._unread_left_out
        lead = (f"{count} message(s) typed here for the session before this one were never read"
                " — it had stopped. Nothing below was run; send again what still applies."
                if self.unread_known else
                f"{count} message(s) were typed here for the session before this one. Whether it "
                "read them could not be checked. Nothing below has been run by this session.")
        event: dict[str, Any] = {
            "kind": "unread", "level": "warn", "known": self.unread_known,
            "items": self.unread,
            # For a tab still running an older page, which draws a kind it
            # does not know as plain text.
            "text": lead + "\n" + "\n".join(f"• {item['text'][:500]}" for item in self.unread)}
        if self._unread_left_out:
            event["left_out"] = self._unread_left_out
        self.end_assistant()
        self._append(event)

    async def _clear_previous_sessions(self, link: Link) -> None:
        """Drop the transcript chunks, command lists and responses of earlier
        sessions on this page. Nothing ever deleted them, so a reused page
        accumulated every past session's `log-<sid>-NNNN` forever. Best
        effort: an MCP older than 2026-09-17 has no clear_page_data, and the
        session runs fine without the tidy-up (the page keys on the sid)."""
        # "media" last: the videos an earlier session uploaded go with its
        # log (the records, and with an MCP that has `put_page_media`, the
        # files), and an MCP that refuses the name has still done the rest.
        for collection in CLEARED_AT_START:
            try:
                await self._call("clear_page_data", pub_id=link.pub_id, collection=collection)
            except Exception:  # noqa: BLE001
                return

    async def _keep_replies(self, link: Link) -> None:
        """What earlier sessions on this page told agents is kept through the
        change of session; what they had not finished is closed, saying so.

        A reply is `replies/reply-<id>`, which the clear below leaves alone.
        Three things are done to the ones of earlier sessions: one still
        "waiting" or "working" is closed — nobody is left to move it; one
        older than a week, or beyond the newest thirty, is removed; and a
        message that has no reply here is given one. That last is a message
        no session ever saw, or one a harness from before 2026-12-27 answered
        in the log — so the log is read for it, and only then: it is the
        whole transcript, and most starts have nothing to look for in it.

        Never the reason a session fails to start, and a store that could not
        be read is not "there were none": nothing is removed on it."""
        self._kept_replies, self._agents_wrote = [], False
        try:
            listed = await self._call("list_responses", pub_id=link.pub_id, collection=REPLIES)
            if not listed.ok:
                return
            now = _now_ms()
            found: dict[str, dict] = {}
            for doc in listed.items:
                if (isinstance(doc, dict) and doc.get("doc") == "reply"
                        and isinstance(doc.get("mid"), str) and _MID.fullmatch(doc["mid"])
                        and doc.get("sid") and doc.get("sid") != self.sid):
                    found[doc["mid"]] = {"here": True, "doc": doc}
            sent = await self._call("list_responses", pub_id=link.pub_id)
            unanswered: dict[str, dict] = {}
            for doc in (sent.items if sent.ok else []):
                if (isinstance(doc, dict) and doc.get("doc") == AGENT
                        and isinstance(doc.get("id"), str) and _MID.fullmatch(doc["id"])
                        and doc.get("sid") and doc.get("sid") != self.sid
                        and doc["id"] not in found):
                    unanswered[doc["id"]] = doc
            if unanswered:
                logged = await self._call("list_responses", pub_id=link.pub_id,
                                          collection="content")
                for doc in (logged.items if logged.ok else []):
                    if (isinstance(doc, dict) and doc.get("doc") == "reply"
                            and doc.get("mid") in unanswered and doc.get("sid") != self.sid):
                        found[doc["mid"]] = {"here": False, "doc": doc}
                        del unanswered[doc["mid"]]
                for mid, doc in unanswered.items():
                    found[mid] = {"here": False, "doc": {
                        "doc": "reply", "mid": mid, "sid": str(doc["sid"]), "state": "sent",
                        "from": agent_name(doc.get("from")),
                        "at": doc["sent"] if _is_time(doc.get("sent")) else now}}
            rows = []
            for mid, held in found.items():
                doc = {k: held["doc"][k] for k in REPLY_FIELDS if k in held["doc"]}
                write = not held["here"]
                if doc.get("state") not in REPLY_OVER:
                    old = doc.get("sid")
                    if doc.get("state") == "working":
                        doc["state"] = "stopped"
                        doc["why"] = (
                            f"the session this was sent to ({old}) was replaced by another "
                            f"({self.sid}) while it was working on it. What it did is in the "
                            "project, not in this reply, and the new session is a different "
                            "conversation: ask it what was done, or send the message again.")
                    else:
                        doc["state"] = "not_read"
                        doc["why"] = (
                            f"the session this was sent to ({old}) was replaced by another "
                            f"({self.sid}) before it started on this message, so it was never "
                            "read. Send it again if it still matters.")
                    doc["at"], doc["closed_by"], write = now, self.sid, True
                at = doc["at"] if _is_time(doc.get("at")) else 0
                rows.append((at, mid, doc, write, held["here"]))
            rows.sort(key=lambda row: row[0], reverse=True)
            for n, (at, mid, doc, write, here) in enumerate(rows):
                if n >= REPLY_KEEP or now - at > REPLY_KEEP_MS:
                    if here:
                        await self._call("clear_page_data", pub_id=link.pub_id,
                                         collection=REPLIES, doc_id=f"reply-{mid}")
                    continue
                self._agents_wrote = True
                if write:
                    self._kept_replies.append(doc)
        except Exception:  # noqa: BLE001 — never the reason a session fails to start
            self._kept_replies = []

    async def _put_kept_replies(self, link: Link) -> None:
        """After the clear: the replies `_keep_replies` closed or carried
        over. One that cannot be written is said in the page's errors and
        does not stop the start."""
        kept, self._kept_replies = self._kept_replies, []
        for doc in kept:
            try:
                outcome = await self._call("put_page_data", pub_id=link.pub_id,
                                           collection=REPLIES, doc_id=f"reply-{doc['mid']}",
                                           data=doc)
                if not outcome.ok:
                    self.errors.append(f"reply {doc['mid']} (kept): {outcome.error}")
            except Exception as exc:  # noqa: BLE001
                self.errors.append(f"reply {doc.get('mid')} (kept): {exc}")

    async def _retire_passcodes(self, link: Link, state_path: Path) -> None:
        """Clear the codes issued before the dashboard could sign the owner in.

        A code that still exists is a code that can be forwarded, and this page
        drives a shell. Nothing needs it now, so nothing should keep it.
        """
        listed = await self._call("list_passcodes", pub_id=link.pub_id)
        for item in listed.items if listed.ok else []:
            code_id = item.get("code_id") if isinstance(item, dict) else None
            if code_id:
                await self._call("revoke_passcode", pub_id=link.pub_id, code_id=code_id)
        self._remember(link, state_path)

    async def _call(self, name: str, **arguments: Any):
        from .scivo_mcp import ToolOutcome
        started = time.monotonic()
        try:
            async with self._lock:
                outcome = await asyncio.wait_for(
                    self._client.call(name, **arguments), timeout=CALL_TIMEOUT)
        except asyncio.TimeoutError:
            note = f"{name}: no answer in {CALL_TIMEOUT:.0f}s"
            self.errors.append(note)
            outcome = ToolOutcome(ok=False, error=note)
        self._tally(_net_kind(name, arguments), (time.monotonic() - started) * 1000,
                    bool(outcome.ok))
        return outcome

    def _tally(self, kind: str, ms: float, ok: bool, note: str = "") -> None:
        """Into the network log, and never in the way: a log line that raised
        from inside `_call` would take the writer or the reader down with it."""
        try:
            self._net.add(kind, ms, ok, note)
        except Exception:  # noqa: BLE001
            pass

    def health(self) -> dict:
        """What the page's own machinery is doing — for a human to read.

        `errors` had six writers and no readers: a page that stopped updating
        said nothing anywhere, and the session it belongs to could not be asked
        why. This is the reader.
        """
        return {
            "active": self.active,
            "pending_chunks": len(self._dirty),
            "events": len(self.events),
            "errors": len(self.errors),
            "last_error": self.errors[-1] if self.errors else None,
            "last_flush_ago": (None if self._last_flush is None
                               else round(time.monotonic() - self._last_flush, 1)),
            # How the page's messages reach this side, and if not by being
            # told, why not — the difference is the whole Firestore bill.
            "inbox": "listening" if self.listening else f"read every {self._poll_s:g}s",
            "inbox_why": "" if self.listening else self._listen_why,
        }

    @property
    def listening(self) -> bool:
        """True while the listener is answering AND still believed."""
        return (self._listen_supported and self._listen_trusted and self._listen_at > 0
                and time.monotonic() - self._listen_at < LISTEN_STALE)

    # ------------------------------------------------------- outbound events

    def _append(self, event: dict[str, Any]) -> int:
        index = len(self.events)
        event = {"i": index, "t": _now_ms(), **event}
        if isinstance(event.get("text"), str) and len(event["text"]) > MAX_TEXT:
            event["text"] = event["text"][:MAX_TEXT] + "\n\n…[truncated for the web view]"
        self.events.append(event)
        self._touch(index)
        return index

    def _touch(self, index: int) -> None:
        self._dirty.add(index // CHUNK)
        self._last_activity = time.monotonic()
        self._wake.set()
        if self._poll_s > POLL_IDLE:
            # Only out of a long sleep: at the short intervals the next read
            # is at most half a second away, and every streamed delta comes
            # through here.
            self._poll_wake.set()

    def user(self, text: str, via: str, images: list[str] | None = None) -> int | None:
        """Show what was typed. Returns where in the log, or None when there
        is no page to show it on."""
        if self.active:
            self.end_assistant()
            event: dict[str, Any] = {"kind": "user", "text": text, "via": via}
            if images:
                event["images"] = images     # data URLs, already small
            at = self._append(event)
            if via == "terminal":
                # Someone at the session's own keyboard has read what is above
                # the line they typed. The dashboard's chat list takes this as
                # "seen up to here" — a session driven from its terminal is
                # never open in a browser, and would otherwise always read as
                # having something unseen. The event's own time: one clock.
                self._terminal_at = self.events[at].get("t")
            return at
        return None

    # ----------------------------------------- messages that wait their turn

    def __post_init__(self) -> None:
        self.messages.on_take = self._web_taken
        self.messages.on_strand = self._web_waits
        root = getattr(self.config, "root", None)
        self.agents_ok = agents_setting(root)
        self.agents_ask = agents_asks(root)
        self.agents_asking = agents_asking(root)
        self._agents_why = agents_why(root)

    @property
    def waiting(self) -> bool:
        """Set by the REPL: True while a turn is running, so a message
        arriving now is queued rather than answered. The head says since
        when (`turn_since`): an agent that wrote to this session could not
        tell a long render from a session doing nothing (feedback
        1fde65ce1056), and a turn that begins or ends is written at once."""
        return self._turn_since is not None

    @waiting.setter
    def waiting(self, on: bool) -> None:
        if on:
            if self._turn_since is None:
                self._turn_since = _now_ms()
        else:
            self._turn_since = None
        self._wake.set()

    def _turn_said(self) -> bool:
        return self._turn_since == self._head_turn

    @property
    def _why_off(self) -> str | None:
        """The one word the head gives for agents' messages not being taken.
        As read at the start; a session turned off at its own prompt since
        is "off", and one turned on says nothing."""
        return None if self.agents_ok else (self._agents_why or "off")

    @property
    def agents_unasked(self) -> bool:
        """An agent's message is acted on here with its owner not asked."""
        return bool(self.agents_ok) and self.agents_ask is False

    @property
    def _asking(self) -> str | None:
        """What the head says about how much the owner is asked: None where no
        agent's message is taken, "none" only where `agents_ask` is the word
        False, "excess" only where it was set in that word, else "all"."""
        if not self.agents_ok:
            return None
        if self.agents_unasked:
            return "none"
        return "excess" if self.agents_asking == "excess" else "all"

    def _agents_said(self) -> bool:
        """Does the head on the page say what the session now holds about
        agents? The connector reads it there before it writes."""
        return (bool(self.agents_ok) == self._head_agents
                and (not self.agents_unasked) == self._head_agents_ask
                and self._asking == self._head_agents_asking
                and self._why_off == self._head_agents_why)

    def say_agents(self) -> None:
        """Said once when the page comes up in a project left at
        `/agents noask`: the setting outlives the session that made it, and
        this one would otherwise act on a stranger's word with nothing on
        screen saying it might."""
        if self.agents_unasked:
            self.status("agents: on, and their messages are acted on without asking you "
                        "(`/agents noask`, kept from an earlier session). `/agents on` goes "
                        "back to asking, `/agents off` shuts them out.", level="warn")
        elif self._asking == "excess":
            # Also what a project left at `/agents on` before 2026-12-21 now
            # is: said once, so the changed word is not found out by surprise.
            self.status("agents: on — in a turn an agent's message starts, reading and editing "
                        "files in this project and commands of a kind you allowed run without "
                        "asking you; deleting, installing, pushing, sending out and leaving "
                        "the project are asked. `/agents ask` asks about everything, "
                        "`/agents off` shuts them out.")
        elif not self.agents_ok:
            # Off is the ordinary state and is not announced. Two cases are:
            # a switch its owner may believe is on, and a page an agent has
            # been writing to — its next message is refused, and the owner
            # would otherwise learn of it from the agent.
            why = self._why_off
            file = f"`{AGENTS_FILE}` in {getattr(self.config, 'root', None)}"
            again = "`/agents on` (or `noask`) here"
            if why == "held":
                self.status(f"agents: off — {file} is in this project's git repository and "
                            "nobody on this machine has said yes to it as it reads now, so it "
                            f"is not applied and no agent's message is taken. {again} sets it, "
                            "and is that yes.", level="warn")
            elif why == "unknown":
                self.status(f"agents: off — git could not be asked whether {file} came with "
                            "the repository, so it is not applied and no agent's message is "
                            f"taken. {again} sets it.", level="warn")
            elif self._agents_wrote:
                self.status("agents: off in this session, though an agent has been writing to "
                            f"this project's session page — {file} "
                            + ("is not there. Was this session started in another folder than "
                               "the one before it? " if why == "never" else "says off. ")
                            + f"{again} takes their messages again; until then each is refused "
                            "and its sender is told.", level="warn")

    def _web_waits(self, held: Held) -> None:
        """Nobody is at the prompt to take this message: the page draws it as
        waiting, with a way to take it back, until a turn starts on it."""
        if is_agents(held.item) and held.mid in self._agent_open:
            self._reply(held.mid, "waiting")
        if held.index is None or not self.active or held.index >= len(self.events):
            return
        self.events[held.index]["state"] = "queued"
        held.shown = True
        self._touch(held.index)

    def _web_taken(self, held: Held) -> None:
        """The prompt has it: from here it is an ordinary message.

        One that waited was drawn off the log, over the message box. Where it
        goes back is where the session STARTS on it. When nothing was said
        since, that is where it already is. When the running turn went on
        after it, its event stays as a mark that says "moved" and the message
        is written again at the end — drawn where it was typed, it sat in the
        middle of the reply to the message before it, a screen above its own.
        """
        if is_agents(held.item) and held.mid in self._agent_open:
            self._reply(held.mid, "working")
        if not held.shown or held.index is None or not self.active \
                or held.index >= len(self.events):
            return
        held.shown = False
        event = self.events[held.index]
        if held.index == len(self.events) - 1:
            event.pop("state", None)
            self._touch(held.index)
            return
        again = {k: v for k, v in event.items() if k not in {"i", "t", "state"}}
        # The page writes a time on every bubble, and the new event's own is
        # the moment the session started on it: this is when it was said.
        if isinstance(event.get("t"), int):
            again["said"] = event["t"]
        for key in [k for k in event if k not in {"i", "t", "kind", "via", "mid"}]:
            del event[key]
        event["state"] = "moved"
        self._touch(held.index)
        self.end_assistant()
        held.index = self._append(again)

    def _queued(self) -> list[dict[str, Any]]:
        """The messages drawn as waiting, oldest first, for the head.

        In the head for the reason the waiting cards are: the page loads the
        newest events only, and a message typed early in a long turn is out of
        them by the time its owner wants it back.
        """
        rows: list[dict[str, Any]] = []
        # `getattr`, as for the cards: a channel that was never started.
        box = getattr(self, "messages", None)
        for held in (box.waiting() if box is not None else []):
            if not held.shown or not held.mid:
                continue
            item = held.item
            text = str(item.get("text") or "") if isinstance(item, dict) else str(item or "")
            row: dict[str, Any] = {
                "mid": held.mid, "i": held.index,
                "text": text if len(text) <= QUEUED_TEXT else text[:QUEUED_TEXT] + "…"}
            if isinstance(item, dict) and item.get("images"):
                row["images"] = len(item["images"])
            if is_agents(item):
                row["agent"] = item["agent"]
            # When it was said, for a bubble drawn from this row alone.
            if isinstance(held.index, int) and 0 <= held.index < len(self.events) \
                    and isinstance(self.events[held.index].get("t"), int):
                row["t"] = self.events[held.index]["t"]
            # Why it was not sent into the running turn, where that was asked.
            if isinstance(held.index, int) and 0 <= held.index < len(self.events) \
                    and self.events[held.index].get("note"):
                row["note"] = str(self.events[held.index]["note"])
            rows.append(row)
        return rows[:QUEUED_MAX]

    def takes_now(self) -> bool:
        """Whether a waiting message could be handed to a turn right now: one
        is running, it is not an agent's, and the session has a way to do it.
        In the head, so the page offers the button only where it can work."""
        return bool(self.waiting and self.now_ok and self.on_now is not None)

    async def _hand_over_now(self, mid: str) -> None:
        """The page asked that a waiting message go to the turn that is running.

        Measured on 2026-12-30 (CLI 2.1.358): a prompt written while a turn
        runs is read by the model with the next tool result and answered in
        that turn; with no tool call left it is the next turn, at once; and a
        turn stopped after it was written is followed by a turn on it. So this
        is a way to correct the work in hand, not to line up a second task —
        which is why it is a button on one message and not what Enter does.

        Whatever is not handed over stays where it is, next in line, and its
        bubble says why. Already gone to a turn: there is nothing to say.
        """
        held = next((h for h in self.messages.waiting() if h.mid == mid), None)
        if held is None:
            return
        if is_agents(held.item):
            why = "an agent's message is a turn of its own"
        elif not self.waiting:
            why = "no turn is running"
        elif not self.now_ok:
            why = "the turn that is running was started by an agent's message, and yours is not joined to it"
        elif self.on_now is None:
            why = "this session cannot hand a message to a running turn"
        else:
            try:
                why = await self.on_now(held)
            except Exception as exc:  # noqa: BLE001 — the message must not be lost to this
                why = f"{type(exc).__name__}: {exc}"
        if not why:
            return
        # Asked again later, it is tried again: only a message that went is done with.
        self._now_ids.discard(mid)
        if held.index is not None and self.active and held.index < len(self.events):
            self.events[held.index]["note"] = f"not sent now — {why}. It waits its turn."
            self._touch(held.index)

    def now_taken(self, held: Held) -> None:
        """A waiting message left for the turn that is running: from here it
        is an ordinary message, written where the turn has got to, and marked
        as one that was handed over."""
        self._web_taken(held)
        if held.index is not None and self.active and held.index < len(self.events):
            self.events[held.index]["now"] = True
            self._touch(held.index)

    def _cancel_web_message(self, mid: str) -> None:
        """The page took a message back (✕ on its waiting bubble).

        Still in the box: it leaves, and its event says it was cancelled.
        Already with a turn: it cannot be unsaid, and the event says that —
        the person pressed ✕ and the session answers anyway, which with no
        word would read as the button doing nothing.
        """
        held = self.messages.cancel(mid)
        if held is not None:
            if held.index is not None and self.active and held.index < len(self.events):
                self.events[held.index]["state"] = "cancelled"
                self._touch(held.index)
            if self._agent_open.pop(mid, None) is not None:
                self._reply(mid, "cancelled", why="the owner of the session took the "
                            "message back before the session read it")
            return
        for index in range(len(self.events) - 1, -1, -1):
            event = self.events[index]
            if event.get("kind") == "user" and event.get("mid") == mid \
                    and event.get("state") != "moved":
                event["note"] = ("not cancelled — the session had already "
                                 "started on this message")
                self._touch(index)
                return

    # ------------------------------------------- a message from another agent

    def _take_agent_message(self, doc: dict) -> None:
        """Another agent wrote into this chat through the connector.

        User, 2026-12-16: an agent on the connector may speak to a project's
        live session, and of the ways the session could take it the one
        chosen was "as an agent's": shown apart from what the owner typed and
        read as a peer's message, not an instruction. This session holds a
        shell and a key that reaches the account, and the name on the message
        is the agent's own word — so the message waits in the same box as the
        owner's, is drawn the same way while it waits (the owner can take it
        back), and is otherwise kept apart: a turn of its own (`repl`), with
        nothing pre-approved in it (`permissions`).

        Refused, with the reason written where the agent reads it: while the
        owner has not turned this on, an empty or overlong message, one read
        long after it was sent (or that does not say when it was), and more
        than `AGENT_PER_HOUR` in an hour — each one taken is a model turn the
        owner pays for, and two agents answering each other have no end.
        """
        mid = str(doc["id"])
        name = agent_name(doc.get("from"))
        text = str(doc.get("text") or "").strip()
        why = ""
        if not self.agents_ok:
            why = ("this session does not take messages from agents — its owner turns "
                   "that on in the session with /agents on")
        elif not text:
            why = "the message was empty"
        elif len(text) > AGENT_TEXT:
            why = f"a message is at most {AGENT_TEXT} characters, and this one is {len(text)}"
        elif not _is_ms(doc.get("sent")):
            why = "the message does not say when it was sent"
        elif _now_ms() - doc["sent"] > AGENT_STALE_MS:
            # A session that could not read for a while catches up on what
            # its owner typed. An agent's question from then is a turn nobody
            # is waiting for any more.
            why = (f"it was sent {(_now_ms() - doc['sent']) // 60_000} minutes before this "
                   f"session read it, and one older than {AGENT_STALE_MS // 60_000} minutes "
                   "is not run — send it again if it still stands")
        else:
            now = time.monotonic()
            self._agent_times = [t for t in self._agent_times if now - t < 3600]
            if len(self._agent_times) >= AGENT_PER_HOUR:
                why = (f"this session takes {AGENT_PER_HOUR} messages from agents in an "
                       "hour, and it has")
            else:
                self._agent_times.append(now)
        if why:
            self._reply(mid, "refused", why=why, name=name)
            self.status(f"a message from agent \"{name}\" was not taken in: {why}", level="warn")
            return
        self._last_activity = time.monotonic()
        index = None
        if self.active:
            self.end_assistant()
            index = self._append({"kind": "user", "text": text, "via": AGENT,
                                  "from": name, "mid": mid})
        held = Held({"text": text, "agent": name, "mid": mid}, mid, index)
        self._agent_open[mid] = held
        self._reply(mid, "waiting", name=name)
        self._hold_web(held)

    def _reply(self, mid: str, state: str, text: str = "", why: str = "",
               name: str = "", earlier: list | None = None,
               said_before: dict | None = None) -> None:
        """What the agent that sent `mid` reads back (`read_session_reply`):
        one document beside the log, rewritten as the message moves — waiting,
        working, then answered / stopped / cancelled / refused / not_read. It
        goes out with the writer's next flush, and is kept until it has."""
        before = self._replies_said.get(mid) or {}
        said: dict[str, Any] = {"doc": "reply", "mid": mid, "sid": self.sid, "state": state,
                                "from": name or before.get("from") or "", "at": _now_ms()}
        if text:
            said["text"] = text
        if why:
            said["why"] = why
        if earlier:
            said["earlier"] = earlier
        if said_before:
            said["before"] = said_before
        self._replies_said[mid] = said
        self._replies[mid] = said
        self._wake.set()

    def agent_answered(self, mid: str, error: str | None = None,
                       ended_by: str | None = None) -> None:
        """The turn an agent's message started is over: its answer goes back.

        The answer is the last thing the session said after it started on the
        message — and nothing from before, which was said to the owner. What
        the harness printed around the turn is not something the session said
        (`is_own_line`): "context 70%  (210,555 of 300,000 tokens)" comes
        after every answer, and went back in place of two of them (feedback
        f53a86a70def, 2026-12-16). A picture the page shows inline is named,
        not sent. `error` is for a turn that never ran.

        `ended_by` is the harness's own sentence for a turn it ended — the
        time or the call limit for one agent's message, the loop breaker.
        Without it the agent read `why: the turn ended early (tool_use)`, the
        model's last stop reason, over a report cut mid-word, and took the
        reply for one that had been captured badly (feedback e379d444bb6f).
        The session goes on after such a turn, and the reply says so: `done`
        is about this message, not about the session."""
        held = self._agent_open.pop(mid, None)
        if held is None:
            return
        self.end_assistant()
        spoken, failed = [], error
        start = held.index + 1 if held.index is not None else len(self.events)
        for event in self.events[start:]:
            if (event.get("kind") == "assistant" and not is_own_line(event)
                    and str(event.get("text") or "").strip()):
                spoken.append(str(event["text"]))
            elif event.get("kind") == "result" and event.get("error") and not failed:
                failed = f"the turn ended early ({event['error']})"
        global _DATA_PICTURE
        if _DATA_PICTURE is None:
            _DATA_PICTURE = re.compile(r"!\[([^\]]*)\]\((?:data:|#scivo-)[^)]*\)")
        spoken = [_DATA_PICTURE.sub(
            lambda m: f"[image: {m.group(1)}]" if m.group(1) else "[image]", piece).strip()
            for piece in spoken]
        text = spoken[-1] if spoken else ""
        # The answer is the last of them. The others are what the session said
        # on the way — and, where a report was written in pieces or followed
        # by one more tool call, the part of the answer that came first.
        earlier, before = _said_earlier([piece for piece in spoken[:-1] if piece])
        more = {"earlier": earlier, "said_before": before}
        if len(text) > AGENT_REPLY:
            text = text[:AGENT_REPLY] + f"\n\n…[cut: the reply was longer than {AGENT_REPLY} characters]"
        # What an agent can do about a turn that was cut: nothing is lost in
        # the session, which still holds the work, so asking again gets it.
        rest = ("the session is still running and holds what it did: send another message "
                "to have it report or go on")
        if ended_by:
            cut = ("The text is what it had written when it was ended, and may be cut "
                   "mid-sentence" if text else "It had written nothing for you by then")
            self._reply(mid, "stopped", text=text, **more,
                        why=f"the harness ended the turn: {ended_by}. {cut}; {rest}.")
        elif failed:
            cut_note = (f" — the text is what had been written by then and may be cut; {rest}"
                        if not error else "")
            self._reply(mid, "stopped", text=text, why=failed + cut_note, **more)
        elif not text:
            self._reply(mid, "stopped", text=text, **more,
                        why="the turn ended without the session saying anything")
        else:
            self._reply(mid, "answered", text=text, **more)

    def delta(self, text: str) -> None:
        if not self.active or not text:
            return
        if self._assistant is None:
            self._assistant = self._append({"kind": "assistant", "text": "", "done": False})
        event = self.events[self._assistant]
        if len(event["text"]) < MAX_TEXT:
            event["text"] += text
        self._touch(self._assistant)

    def end_assistant(self) -> None:
        if self._assistant is not None:
            event = self.events[self._assistant]
            reduced: list[dict[str, Any]] = []
            event["text"] = _inline_local_images(
                event["text"], self.config.root, self.extra_roots,
                room=CHUNK_DOC_BUDGET - self._chunk_bytes(self._assistant // CHUNK),
                reduced=reduced)
            self._stage_videos(self._assistant)
            self._stage_originals(self._assistant, reduced)
            event["done"] = True
            self._touch(self._assistant)
            self._assistant = None

    # ------------------------------------------------------------------ video

    def _video_token(self) -> str:
        self._video_seq += 1
        return f"v{self._video_seq}"

    def _stage_videos(self, index: int) -> None:
        """Start uploading the local videos a finished reply refers to."""
        if self.link is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return                      # nothing to run an upload on: the reference stays
        event = self.events[index]
        text, staged = _stage_local_videos(event["text"], self.config.root, self.extra_roots,
                                           self._video_token)
        event["text"] = text
        if not staged:
            return
        task = loop.create_task(self._upload_videos(index, staged), name="scivo-control-video")
        self._media_tasks.add(task)
        task.add_done_callback(self._media_tasks.discard)

    async def _upload_videos(self, index: int, staged: list[dict[str, Any]]) -> None:
        """Upload each, then write the reply once with where they all are.

        Once, because the page rebuilds a message when its text changes, and a
        player that had started would start again for every later video."""
        done: dict[str, Any] = {}             # path -> outcome: one upload per file
        swaps: list[tuple[str, str]] = []
        for item in staged:
            key = str(item["path"])
            if key not in done:
                done[key] = await self._put_media(item["path"])
            outcome = done[key]
            where = _media_path(outcome.first) if outcome.ok else None
            if where:
                swaps.append((f"![{item['caption']}]({item['marker']})",
                              f"![{item['caption']}]({VIDEO_READY}{where})"))
                continue
            why = outcome.error or "the upload answered without saying where the file is"
            if "put_page_media" in why and "nknown tool" in why:
                why = ("the Scivo MCP installed here is older than video in the chat — "
                       "update it (/update) and restart the session")
            swaps.append((f"![{item['caption']}]({item['marker']})",
                          f"{item['original']}\n\n_[{item['name']}: {_megabytes(item['size'])} — "
                          f"not shown in the web view: {why}]_"))
        event = self.events[index]
        text = event["text"]
        for pending, settled in swaps:
            text = text.replace(pending, settled, 1)
        event["text"] = text
        self._touch(index)

    def _stage_originals(self, index: int, reduced: list[dict[str, Any]]) -> None:
        """Start storing, at full size, the pictures a finished reply shows reduced."""
        if self.link is None or not reduced:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return                      # nothing to run an upload on: the copy is what there is
        task = loop.create_task(self._upload_originals(index, reduced), name="scivo-control-picture")
        self._media_tasks.add(task)
        task.add_done_callback(self._media_tasks.discard)

    async def _upload_originals(self, index: int, reduced: list[dict[str, Any]]) -> None:
        """Upload each, then write the reply once with where they are.

        The copy is already on the page and stays whatever happens here: a
        reference that gains a title on success, or a line under it saying why
        the file could not be had."""
        done: dict[str, Any] = {}             # path -> outcome: one upload per file
        swaps: list[tuple[str, str]] = []
        for item in reduced:
            reference, key = item["reference"], str(item["path"])
            why = None
            if item["size"] > MAX_ORIGINAL_BYTES:
                why = (f"the file is {_megabytes(item['size'])}, over the "
                       f"{_megabytes(MAX_ORIGINAL_BYTES)} limit for one picture")
            else:
                if key not in done:
                    done[key] = await self._put_media(item["path"])
                outcome = done[key]
                where = _media_path(outcome.first) if outcome.ok else None
                if where:
                    size = "" if item["pixels"] is None else " {}x{}".format(*item["pixels"])
                    swaps.append((reference, f'{reference[:-1]} "{ORIGINAL}{where}{size}")'))
                    continue
                why = outcome.error or "the upload answered without saying where the file is"
                if ("put_page_media" in why and "nknown tool" in why) or (
                        "a page plays" in why and "shows" not in why):
                    why = ("the Scivo MCP installed here is older than full-size pictures in "
                           "the chat — update it (/update) and restart the session")
            swaps.append((reference, f"{reference}\n\n_[{item['name']}: shown reduced — full size "
                                     f"not available in the web view: {why}]_"))
        event = self.events[index]
        text = event["text"]
        # The same picture under the same caption twice can be one reference
        # string twice. That is one swap, made wherever the string is — taken
        # twice, the reason for having no file would be written under itself.
        for was, now in dict.fromkeys(swaps):
            text = text.replace(was, now)
        event["text"] = text
        self._touch(index)

    async def _put_media(self, path: Path):
        """Send one file to the page's storage, on a connection of its own.

        NOT through `_call`: that channel carries one call at a time — the
        log, the heartbeat, the read of what was typed — and a 200 MB upload
        on it would stand in front of all three for as long as it took, which
        from the page is a session that has stopped listening."""
        from .scivo_mcp import ToolOutcome
        async with self._media_lock:
            try:
                async with connect(self.config) as client:
                    return await asyncio.wait_for(
                        client.call("put_page_media", pub_id=self.link.pub_id,
                                    local_path=str(path)),
                        timeout=VIDEO_UPLOAD_TIMEOUT)
            except asyncio.TimeoutError:
                return ToolOutcome(False, error=f"no answer in {VIDEO_UPLOAD_TIMEOUT / 60:.0f} min")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — said on the page, where the video was
                return ToolOutcome(False, error=f"{type(exc).__name__}: {exc}")

    async def _media_settled(self) -> None:
        """Wait for the uploads now running (for a test, or an orderly close)."""
        while self._media_tasks:
            await asyncio.gather(*list(self._media_tasks), return_exceptions=True)

    def _cancel_media(self) -> None:
        for task in list(self._media_tasks):
            task.cancel()

    def tool(self, name: str, detail: str) -> None:
        if self.active:
            self.end_assistant()
            self._append({"kind": "tool", "name": name, "detail": detail})

    def result(self, turns: int, cost: float, total: float, error: str | None = None) -> None:
        if self.active:
            self.end_assistant()
            self._append({"kind": "result", "turns": turns, "cost": round(cost, 4),
                          "total": round(total, 4), "error": error})

    def status(self, text: str, level: str = "info") -> None:
        if self.active:
            self.end_assistant()
            self._append({"kind": "status", "text": text, "level": level})

    async def _page_or_local(self, future: asyncio.Future, local) -> tuple[Any, bool]:
        """Whichever answers first: the page (`future`) or the terminal.

        `local` is an awaitable for the same answer typed at the terminal, or
        None. An empty answer from it is not an answer — the card stays up.
        Returns the answer and whether it came from the terminal; the one
        that lost is cancelled.
        """
        if local is None:
            return await future, False
        typed = asyncio.ensure_future(local)
        try:
            await asyncio.wait({future, typed}, return_when=asyncio.FIRST_COMPLETED)
            if typed.done() and not typed.cancelled() and typed.exception() is None and typed.result():
                return typed.result(), True
            return await future, False
        finally:
            if not typed.done():
                typed.cancel()
                await asyncio.gather(typed, return_exceptions=True)

    async def ask_question(self, payload: dict[str, Any], set_aside: str = "",
                           local=None) -> dict[str, Any] | None:
        """Post the model's questions on the page and wait for the owner's answers.

        Returned as `{question_text: label_or_text}` or `{question_text: [labels]}`
        for multi-select, matching what Claude Code's AskUserQuestion tool checks
        against the option set. `None` means the page skipped it — the caller
        tells the model nobody answered.

        A caller that stops waiting (cancels this) takes the card down with
        it: left as "pending" it would go on asking for an answer nobody is
        listening for. `set_aside` is what the card then says.
        """
        self.end_assistant()
        rid = secrets.token_hex(6)
        # Deep-copy just enough that the page can render it without exposing
        # the harness's own dict to Firestore's non-JSON quirks.
        questions = [
            {"question": str(q.get("question", "")), "header": str(q.get("header", "")),
             "multiSelect": bool(q.get("multiSelect")),
             "options": [{"label": str(o.get("label", "")),
                          "description": str(o.get("description") or "")}
                         for o in (q.get("options") or []) if isinstance(o, dict)]}
            for q in (payload.get("questions") or []) if isinstance(q, dict)
        ]
        index = self._append({"kind": "question", "rid": rid, "questions": questions,
                              "state": "pending"})
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._questions_pending[rid] = _Question(rid, index, future)
        here = False
        try:
            answers, here = await self._page_or_local(future, local)
        except asyncio.CancelledError:
            self.events[index]["state"] = "skipped"
            self.events[index]["answers"] = None
            if set_aside:
                self.events[index]["note"] = set_aside
            self._touch(index)
            raise
        finally:
            self._questions_pending.pop(rid, None)
        self.events[index]["state"] = "answered" if answers else "skipped"
        self.events[index]["answers"] = answers
        if here:
            # The page shows the card as answered; this says by whom.
            self.events[index]["note"] = "answered in the terminal: " + "; ".join(
                ", ".join(map(str, v)) if isinstance(v, list) else str(v) for v in answers.values())[:300]
        self._touch(index)
        return answers

    def _name_answers(self, pending: "_Question", answered: dict) -> dict:
        """Index-keyed answers from the page → `{question_text: value}`.

        `AskUserQuestion` checks answers against the option set by question
        text, so the text has to come back — but it must not travel as a map
        KEY: those become a Firestore property path, capped at 1500 bytes, and
        a long question made every click fail to send. The questions are on the
        event this card was posted from, so the mapping is free here.

        A key that is not an index passes through unchanged: a browser tab
        loaded before this change still sends question text, and an answer that
        arrives is worth more than a tidy shape.
        """
        try:
            questions = self.events[pending.index].get("questions") or []
        except (IndexError, KeyError, TypeError, AttributeError):
            questions = []
        out: dict = {}
        for key, value in answered.items():
            text = None
            if isinstance(key, str) and key.isdigit():
                position = int(key)
                if 0 <= position < len(questions):
                    text = str(questions[position].get("question") or "") or None
            out[text or key] = value
        return out

    async def ask_approval(self, tool: str, detail: str, outward: bool, local=None) -> str:
        """Post an approval card and wait for the owner's decision — on the
        page, or typed at the terminal (`local`), whichever comes first."""
        self.end_assistant()
        rid = secrets.token_hex(6)
        index = self._append({"kind": "approval", "rid": rid, "tool": tool, "detail": detail,
                              "outward": outward, "state": "pending"})
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._approvals[rid] = _Approval(rid, index, future)
        try:
            decision, _ = await self._page_or_local(future, local)
        finally:
            self._approvals.pop(rid, None)
        if outward and decision == "always":
            decision = "allow"  # never remembered for tools that reach outside
        self.events[index]["state"] = decision
        self._touch(index)
        return decision

    # ------------------------------------------------------------- the loops

    async def _write_head(self, state: str) -> None:
        self._rev += 1
        self._head_chunks = (len(self.events) - 1) // CHUNK if self.events else -1
        beat_every = self._beat_every()
        self._head_beat_every = beat_every
        self._head_hint = self._poll_s >= 2
        self._head_waiting = self._waiting()
        self._head_queued = self._queued()
        self._head_deaf = self._deaf_since
        self._head_agents = bool(self.agents_ok)
        self._head_agents_ask = not self.agents_unasked
        self._head_agents_asking = self._asking
        self._head_agents_why = self._why_off
        self._head_turn = self._turn_since
        self._head_takes_now = self.takes_now()
        self._head_context = dict(self.context) if isinstance(self.context, dict) else None
        await self._call("put_page_data", pub_id=self.link.pub_id, collection="content",
                         doc_id="head", data={
                             "sid": self.sid, "rev": self._rev, "state": state,
                             "events": len(self.events), "chunk": CHUNK,
                             "beat": _now_ms(), "started": self._started,
                             # Seconds until the next beat is due, so a reader
                             # knows how long silence is still normal.
                             "beat_every": beat_every,
                             # WHEN THIS CONVERSATION LAST HAD ANYTHING IN IT,
                             # which is not what `beat` says. `beat` is the
                             # heartbeat loop's own clock: it moves every few
                             # seconds for as long as the process lives, so a
                             # session idle since September and one being typed
                             # into right now carry beats seconds apart, and a
                             # list sorted by it cannot tell them apart (user,
                             # 2026-11-08: "소팅은 안되네"). The last event's
                             # timestamp is the thing a person means by "the
                             # most recent conversation".
                             "last_event_at": (self.events[-1].get("t")
                                               if self.events else None),
                             "terminal_at": self._terminal_at,
                             "project": self.project_name, "project_id": self.project_id,
                             "model": self.model,
                             # What this PROCESS is running — the harness
                             # commit it loaded and the MCP build it started
                             # with (see running.py). The operator's usage
                             # watch lists these, so "did the update take?"
                             # is read off a screen instead of off uptimes.
                             "harness": running.HARNESS or None,
                             # Which page this session published, so a tab
                             # holding an older one can tell (`page_html`).
                             "page": getattr(self, "page", None),
                             "mcp": getattr(self, "mcp_version", None),
                             # How long a message typed on the page may wait
                             # before this side reads it, so the page can say
                             # so instead of showing "sending…" at a session
                             # that is deliberately asleep.
                             "poll_s": self._poll_s,
                             # The cards that are waiting for an answer, by
                             # where they are in the log. The page loads only
                             # the newest events, and a session waiting on a
                             # card answers nothing else: one that had scrolled
                             # out of what the page loads was a session that
                             # looked frozen and could not be unfrozen from
                             # the screen in front of its owner.
                             "waiting": self._head_waiting,
                             # The messages typed on the page that the session
                             # has not started on. Here for the same reason:
                             # the page draws each as a bubble that can be
                             # cancelled, and one typed early in a long turn
                             # is not among the events the page loads.
                             "queued": self._head_queued,
                             # Whether another agent may write into this chat
                             # (`/agents on`). The connector reads it before
                             # it writes: off, or a session too old to say,
                             # and nothing is sent.
                             "agents": self._head_agents,
                             # False: an agent's message is acted on with
                             # the owner not asked (`/agents noask`). The
                             # connector tells the sender, and the page says
                             # it in the header.
                             "agents_ask": self._head_agents_ask,
                             # "all" | "excess" | "none", or None where no
                             # agent's message is taken: how much the owner
                             # is asked in a turn an agent starts. "excess"
                             # is `/agents on` — edits inside the project and
                             # commands allowed before run unasked.
                             "agents_asking": self._head_agents_asking,
                             # One word for why none is taken — "never",
                             # "off", "held" (the switch came with the
                             # repository and was not accepted here),
                             # "unknown" — or None where they are.
                             "agents_why": self._head_agents_why,
                             # When the turn that is running began, or None
                             # for no turn. A head without the key is a
                             # harness that does not say.
                             "turn_since": self._head_turn,
                             # True while a waiting message can be handed to
                             # the turn that is running ("Send now"). False
                             # in a turn an agent's message started.
                             "takes_now": self._head_takes_now,
                             # How full the context was at the end of
                             # the last turn, and when that was. None: not
                             # measured — which a reader must not take for
                             # empty.
                             "context": self._head_context,
                             # Not None: this session's reads of its inbox
                             # are failing, since then. A reader that sees a
                             # fresh beat beside this must not call the
                             # session live — it is talking and cannot hear.
                             "deaf_since": self._head_deaf,
                         })

    def _set_deaf(self, deaf: bool) -> None:
        """Say that the inbox stopped being readable, or that it is again.

        Once each way, in the log and in the head — and the head is written
        now, not at the next beat: an idle session beats every five minutes.
        (The status line wakes the writer, which sees the head is behind.)
        """
        if deaf == (self._deaf_since is not None):
            return
        if deaf:
            self._deaf_since = _now_ms()
            self.status("the page cannot reach this session's inbox — messages from "
                        "the web are not arriving", level="error")
        else:
            minutes = max(1, round((_now_ms() - self._deaf_since) / 60_000))
            self._deaf_since = None
            self.status(f"messages from the web are arriving again — the inbox could "
                        f"not be read for about {minutes} min; anything typed in that "
                        f"time is read now")

    def _waiting(self) -> list[dict[str, Any]]:
        """Every card still waiting for the owner, oldest first.

        Each says since when (`t`, the card's own time in the log), and an
        approval names the tool it is about: an agent whose message started
        this turn reads the head through the connector, and "working" did not
        tell it the model from an owner who has not answered yet (feedback
        957c377c3685). The NAME only — what the tool was called with stays in
        the log, which the connector does not read.
        """
        # `getattr`: a channel that has never posted a card has nothing here.
        cards = [self._card(card.index, "approval")
                 for card in getattr(self, "_approvals", {}).values() if not card.future.done()]
        cards += [self._card(card.index, "question")
                  for card in getattr(self, "_questions_pending", {}).values() if not card.future.done()]
        return sorted(cards, key=lambda card: card["i"])

    def _card(self, index: int, kind: str) -> dict[str, Any]:
        card: dict[str, Any] = {"i": index, "kind": kind}
        try:
            event = self.events[index]
        except (IndexError, TypeError):
            return card
        if isinstance(event.get("t"), int):
            card["t"] = event["t"]
        tool = event.get("tool")
        if kind == "approval" and isinstance(tool, str) and TOOL_NAME.fullmatch(tool):
            card["tool"] = tool
        return card

    def _beat_every(self) -> float:
        """How often the head should beat right now.

        Fast while someone is using the page, or while anything is happening
        in the session (a turn running prints, and the Connect list sorts by
        what it last saw); slow otherwise.
        """
        now = time.monotonic()
        watched = self._viewer_at > 0 and now - self._viewer_at < VIEWER_WINDOW
        busy = now - self._last_activity < ACTIVE_WINDOW
        return BEAT_EVERY if (watched or busy) else BEAT_IDLE

    async def _flush(self) -> bool:
        if not self._dirty and not self._focus_dirty and not self._replies:
            return False
        for mid, said in list(self._replies.items()):
            outcome = await self._call("put_page_data", pub_id=self.link.pub_id,
                                       collection=REPLIES, doc_id=f"reply-{mid}", data=said)
            if outcome.ok:
                # Only if nothing newer was said about it while this was out.
                if self._replies.get(mid) is said:
                    del self._replies[mid]
            else:
                self.errors.append(f"reply {mid}: {outcome.error}")
        if self._focus_dirty and self._focus is not None:
            # Before the chunks: the marker is only useful while the edit is
            # happening, and a burst of deltas must not put it behind them.
            self._focus_dirty = False
            outcome = await self._call("put_page_data", pub_id=self.link.pub_id,
                                       collection="content", doc_id="focus",
                                       data=self._focus)
            if not outcome.ok:
                self.errors.append(f"focus: {outcome.error}")
        chunks, self._dirty = sorted(self._dirty), set()
        for k in chunks:
            self._fit_chunk(k)
            outcome = await self._call(
                "put_page_data", pub_id=self.link.pub_id, collection="content",
                doc_id=f"log-{self.sid}-{k:04d}",
                data=self._chunk_doc(k),
            )
            if not outcome.ok:
                self.errors.append(f"write chunk {k}: {outcome.error}")
                self._dirty.add(k)  # try again next round
        if not self._dirty:
            self._last_flush = time.monotonic()
        return True

    def _chunk_doc(self, k: int) -> dict[str, Any]:
        return {"sid": self.sid, "k": k, "events": self.events[k * CHUNK:(k + 1) * CHUNK]}

    def _chunk_bytes(self, k: int) -> int:
        return len(json.dumps(self._chunk_doc(k), ensure_ascii=False).encode("utf-8"))

    def _fit_chunk(self, k: int) -> list[str]:
        """Make chunk `k` writable, whatever went into it. Returns what it cut.

        The invariant that was missing: a chunk handed to the network is under
        the document limit, ALWAYS. Inlining leaves room (`end_assistant`),
        but room is spent by whatever comes next into the same twenty events —
        a long reply, a picture pasted from the page — so the last word is
        here, at the one place every chunk passes through.

        Largest picture first, because one picture is what usually tips it and
        its reference text stays behind; then the longest text. Everything cut
        says so IN the event, since a page that silently shows less than the
        terminal did is the failure this file keeps having.
        """
        global _DATA_IMG
        if _DATA_IMG is None:
            import re
            _DATA_IMG = re.compile(r"!\[([^\]]*)\]\(data:image/[^)]+\)")
        cut: list[str] = []
        for _ in range(4 * CHUNK):                 # every step shrinks; bounded anyway
            over = self._chunk_bytes(k) - CHUNK_DOC_BUDGET
            if over <= 0:
                break
            events = self.events[k * CHUNK:(k + 1) * CHUNK]
            pictures = [(len(m.group(0)), event, m)
                        for event in events if isinstance(event.get("text"), str)
                        for m in _DATA_IMG.finditer(event["text"])]
            pasted = [(len(url), event, url) for event in events
                      for url in (event.get("images") or []) if isinstance(url, str)]
            if pictures and (not pasted or max(pictures)[0] >= max(pasted)[0]):
                size, event, m = max(pictures, key=lambda item: item[0])
                name = m.group(1) or "image"
                event["text"] = (event["text"][:m.start()]
                                 + f"_[{name}: not shown on the web view — this stretch "
                                   f"of the conversation outgrew one page document "
                                   f"({size // 1024} KB cut); ask for it again to see it]_"
                                 + event["text"][m.end():])
                cut.append(f"picture {name} ({size // 1024} KB)")
            elif pasted:
                size, event, url = max(pasted, key=lambda item: item[0])
                event["images"] = [u for u in event["images"] if u is not url]
                event["text"] = (str(event.get("text") or "")
                                 + f"\n\n_[a pasted image is not shown here "
                                   f"({size // 1024} KB) — the session still received it]_")
                cut.append(f"pasted image ({size // 1024} KB)")
            else:
                texts = [(len(event["text"].encode("utf-8")), event) for event in events
                         if isinstance(event.get("text"), str)]
                if not texts:
                    break                           # nothing here we know how to cut
                size, event = max(texts, key=lambda item: item[0])
                keep = max(0, size - over - 200)
                clipped = event["text"].encode("utf-8")[:keep].decode("utf-8", "ignore")
                event["text"] = clipped + "\n\n…[truncated for the web view]"
                cut.append(f"text ({(size - keep) // 1024} KB)")
        if cut:
            self.errors.append(f"chunk {k} was over one page document; cut: " + ", ".join(cut))
        return cut

    def _say_if_stuck(self) -> None:
        """Tell the TERMINAL when the page stops keeping up, once per spell.

        The terminal is the surface that still works when this one does not, so
        it is where the complaint belongs. Printed on the way in and on the way
        out: a warning with no all-clear trains people to ignore it.
        """
        stuck = bool(self._dirty) and (
            self._last_flush is None
            or time.monotonic() - self._last_flush > STUCK_AFTER)
        if stuck and not self._stuck_said:
            self._stuck_said = True
            last = self.errors[-1] if self.errors else "no error reported"
            print(f"\n  [scivo-control] the web page is not keeping up — "
                  f"{len(self._dirty)} chunk(s) waiting. Last: {last}\n"
                  f"  The terminal is unaffected. `/scivo-control` shows the "
                  f"detail; `/scivo-control off` then on republishes it.\n",
                  flush=True)
        elif self._stuck_said and not stuck:
            self._stuck_said = False
            print("\n  [scivo-control] the web page caught up.\n", flush=True)

    async def _writer(self) -> None:
        """Flush dirty chunks and keep the head's heartbeat alive.

        Wrapped in try/except so a transient MCP hiccup (a dropped stdio
        stream during a chunk write) does not leave the writer dead while
        deltas keep piling into `_dirty` and never reach the page.
        """
        last_beat = time.monotonic()
        stalls = 0
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._beat_every())
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            await asyncio.sleep(FLUSH_EVERY)  # let a burst of deltas coalesce
            failed = False
            try:
                await self._flush()
            except Exception as exc:  # noqa: BLE001
                self.errors.append(f"flush: {type(exc).__name__}: {exc}")
                failed = True
            # A flush that left work behind has not got through either, even
            # though it raised nothing — that is what a refused or timed-out
            # chunk write looks like now that `_call` is bounded.
            stalls = (stalls + 1) if (failed or self._dirty or self._replies) else 0
            if stalls:
                # Doubling, capped at half a minute. The link being away is
                # precisely when retrying at full cadence costs the most, and
                # a session can have ten of these loops open beside it.
                await asyncio.sleep(min(30.0, 0.5 * 2 ** min(stalls, 8)))
            self._say_if_stuck()
            # Drain anything that arrived while we were flushing, without
            # waiting again — otherwise the tail of a burst waits a full cycle.
            if self._dirty:
                self._wake.set()
            # The page subscribes to the chunks themselves, so the head only has
            # to move when a new chunk begins — that is how the page learns to
            # listen to it — or when the heartbeat is due. Writing it on every
            # flush doubled the calls on a server that answers one at a time.
            chunks_now = (len(self.events) - 1) // CHUNK if self.events else -1
            beat_every = self._beat_every()
            if (chunks_now != self._head_chunks
                    or time.monotonic() - last_beat >= beat_every
                    # Our rhythm changed, either way: slower must be said
                    # before the old promise runs out, faster is someone who
                    # has just arrived and is looking at the dot.
                    or beat_every != self._head_beat_every
                    or (self._poll_s >= 2) != self._head_hint
                    # A card went up or came down: the page's "waiting for
                    # your answer" bar reads this, and must not sit there for
                    # five minutes after the answer.
                    or self._waiting() != getattr(self, "_head_waiting", [])
                    # A message began to wait, was taken, or was taken back.
                    or self._queued() != getattr(self, "_head_queued", [])
                    # Agents were let in, or shut out: the connector reads it.
                    or not self._agents_said()
                    # A turn began or ended: an agent waiting on this
                    # session reads it here.
                    or not self._turn_said()
                    # The context was measured again — at the end of
                    # a turn, which is when the beat goes slow.
                    or self.context != getattr(self, "_head_context", None)
                    # Deaf, or no longer: said when it happens.
                    or self._deaf_since != self._head_deaf
                    or self._lease_due):
                try:
                    await self._write_head(state="live")
                    # With the beat rather than on a timer of its own, and not
                    # with every beat: one renewal a minute keeps the lease,
                    # and a question gets its answer at once.
                    if self._lease_due or time.monotonic() - self._lease_at >= LEASE_EVERY:
                        await self._write_lease()
                except Exception as exc:  # noqa: BLE001
                    self.errors.append(f"head: {type(exc).__name__}: {exc}")
                last_beat = time.monotonic()

    async def _take_web_message(self, text: str, images: list[str] | None = None,
                                mid: str = "") -> None:
        self._last_activity = time.monotonic()
        # Echo it here rather than when the session gets round to it: a
        # message sent while a turn is running sat as "sending…" on the page
        # for as long as the turn took, which reads as a lost message.
        urls = [u for u in (images or []) if isinstance(u, str) and u.startswith("data:image/")]
        at = self.user(text, "web", urls or None)
        index = at if isinstance(at, int) else None
        if index is not None and mid:
            # Which inbox document this is, so the page can tell its own
            # "sending…" bubble has arrived — by id, not by the words.
            self.events[index]["mid"] = mid
        if not urls:
            self._hold_web(Held(text, mid, index))
            return
        from . import attachments
        paths: list[Path] = []
        for i, u in enumerate(urls):
            decoded = attachments.decode_data_url(u)
            if decoded:
                paths.append(attachments.save_inbound(self.config.root, decoded[0], decoded[1], f"web{i}"))
        self._hold_web(Held({"text": text, "images": paths}, mid, index))

    def _hold_web(self, held: Held) -> None:
        """Into the box. With a prompt waiting it is that prompt's next turn;
        otherwise it waits — a turn is running, or a card is up — and the page
        is told so. (The log used to get a "queued — the session is busy"
        line; the waiting bubble says it now, and can be taken back.)"""
        if not self.messages.hold(held):
            self._web_waits(held)

    async def _intake(self, items: list) -> int:
        """Route what the page wrote: web messages, approvals, answers, Stop.

        Returns how many things it ACTED on — a message taken in, a card
        answered, a Stop. Zero for documents already dealt with, which is what
        lets one path (the reconcile read) check the other (the listener):
        anything it still finds to act on is something that was not delivered.
        """
        acted = 0
        # One document per web message (page ≥ 2026-09-28), taken in clock
        # order and deduplicated by id, so two tabs never race a counter.
        # `list_responses` stamps every row with `id` = its document id, so a
        # legacy one-list inbox arrives as id="inbox" and looked like a new-
        # style message with no text — dropped, and the page sat on
        # "sending…" (수요조사, 2026-09-30: a tab still running the old page).
        # The shape, not the id, tells the two apart: the old page writes
        # `msgs`, the new one `text`/`images`.
        fresh = sorted(
            (d for d in items if isinstance(d, dict) and d.get("doc") == "inbox"
             and "msgs" not in d
             and d.get("id") and d.get("reviewer") == OWNER and d.get("sid") == self.sid
             and d["id"] not in self._inbox_ids
             and d["id"] not in self._cancelled_ids and not d.get("cancelled")
             and (str(d.get("text", "")).strip() or d.get("images"))),
            key=lambda d: (d.get("seq") or 0, d["id"]))
        for d in fresh:
            self._inbox_ids.add(d["id"])
            await self._take_web_message(str(d.get("text") or ""), d.get("images"),
                                         mid=str(d["id"]))
            acted += 1
        # What another agent sent through the connector: its own kind of
        # document under its own `reviewer`, so nothing an agent writes is
        # ever read by the lines above as something the owner typed.
        for d in sorted(
                (d for d in items if isinstance(d, dict) and d.get("doc") == AGENT
                 and d.get("reviewer") == AGENT and d.get("id") and d.get("sid") == self.sid
                 and d["id"] not in self._inbox_ids),
                key=lambda d: (d.get("seq") or 0, str(d["id"]))):
            self._inbox_ids.add(d["id"])
            self._take_agent_message(d)
            acted += 1
        # A message the page took back: the same document, written over with
        # `cancelled` (and a new `seq`, so a read by seq finds it again).
        # After the messages above — a message and its cancel read in one go
        # is a message taken in and then taken back, in that order.
        for d in items:
            if (isinstance(d, dict) and d.get("doc") == "inbox" and d.get("cancelled")
                    and d.get("id") and d.get("reviewer") == OWNER
                    and d.get("sid") == self.sid
                    and d["id"] not in self._cancelled_ids):
                self._cancelled_ids.add(d["id"])
                self._cancel_web_message(str(d["id"]))
                acted += 1
        # Raised from every inbox doc this tick, taken in or not — a message
        # skipped for being another session's, or empty, must not be fetched
        # again for the rest of the session.
        for d in items:
            if isinstance(d, dict) and d.get("doc") in ("inbox", AGENT, "now"):
                try:
                    self._inbox_watermark = max(self._inbox_watermark, int(d.get("seq") or 0))
                except (TypeError, ValueError):
                    pass
        for doc in items:
            if not isinstance(doc, dict):
                continue
            # The label is stamped by the server from the passcode, not
            # taken from the page, so this is the one check that cannot be
            # spoofed from page code.
            if doc.get("reviewer") != OWNER or doc.get("sid") != self.sid:
                continue
            kind = doc.get("doc")
            if kind == "inbox" and isinstance(doc.get("msgs"), list):
                # The pre-2026-09-28 page: one numbered list per tab.
                for message in sorted(doc.get("msgs") or [], key=lambda m: m.get("seq", 0)):
                    seq = int(message.get("seq", 0))
                    if seq > self._inbox_seen and str(message.get("text", "")).strip():
                        self._inbox_seen = seq
                        await self._take_web_message(str(message["text"]))
                        acted += 1
            elif kind == "now":
                # "Send now" on a waiting bubble: its own document, so the
                # message's own is left as it was written — what a session
                # that stopped never took is found again by its text.
                mid = str(doc.get("mid") or "")
                if mid and mid not in self._now_ids:
                    self._now_ids.add(mid)
                    await self._hand_over_now(mid)
                    acted += 1
            elif kind == "approvals":
                for rid, decision in (doc.get("decisions") or {}).items():
                    pending = self._approvals.get(rid)
                    if pending and not pending.future.done() and decision in {"allow", "always", "deny"}:
                        pending.future.set_result(decision)
                        acted += 1
            elif kind == "questions":
                for rid, answered in (doc.get("answers") or {}).items():
                    pending = self._questions_pending.get(rid)
                    if not (pending and not pending.future.done()):
                        continue
                    # The page sends {question_index: label_or_text}, or `None`
                    # on skip. Indices, because these keys become a Firestore
                    # property path and a path is capped at 1500 bytes — keyed
                    # by question text, a long question made every click fail
                    # to send. The tool wants them keyed by text, and the
                    # questions are on the event we posted, so map them here.
                    if answered in (None, {}):
                        pending.future.set_result(None)
                        acted += 1
                    elif isinstance(answered, dict):
                        pending.future.set_result(
                            self._name_answers(pending, answered))
                        acted += 1
            elif kind == "takeover":
                by = str(doc.get("by") or "")
                if by and by != self.sid and not self.taken_by:
                    self.taken_by = by
                    acted += 1
                    # Not awaited: this runs inside one of the tasks that
                    # yielding cancels.
                    asyncio.get_running_loop().create_task(self._yield_page(by))
            elif kind == "control":
                seq = int(doc.get("interrupt") or 0)
                if seq > self._interrupt_seen:
                    self._interrupt_seen = seq
                    self.interrupt_requested.set()
                    acted += 1
                mark = doc.get("viewer")
                if mark is not None and mark != self._viewer_mark:
                    self._viewer_mark = mark
                    self._viewer_at = time.monotonic()
                    # Someone arrived — a person at the page, or another
                    # session asking whether this one is still here. Beat now,
                    # and renew the lease, which is what answers the second.
                    self._lease_due = True
                    self._wake.set()
        return acted

    def _next_poll(self) -> float:
        """The interval to wait now, from what this session is doing."""
        now = time.monotonic()
        pending = (any(not a.future.done() for a in self._approvals.values())
                   or any(not q.future.done() for q in self._questions_pending.values()))
        viewer = self._viewer_at > 0 and now - self._viewer_at < VIEWER_WINDOW
        if self.listening:
            # The page is told nothing waits (0): a message is delivered as it
            # is written. The READ still happens, slowly, as the check.
            self._poll_s = 0.0
            return RECONCILE_EVERY
        # Kept for the head, which the page reads on the next heartbeat. Not
        # written now: it is a hint, and a write per change of cadence would
        # be traffic spent announcing that traffic had stopped.
        self._poll_s = poll_interval(now - self._last_activity,
                                     pending=pending, viewer=viewer)
        return self._poll_s

    def _listener_lost(self, why: str) -> None:
        """Stop believing the listener NOW, and wake the reader that has been
        sleeping ten minutes at a time on its word."""
        was = self.listening
        self._listen_at = 0.0
        self._listen_why = why
        self._poll_wake.set()
        if was:
            self.errors.append(f"listener: {why} — reading the inbox on a timer meanwhile")

    async def _listener(self) -> None:
        """Be told when the page writes. Ends only if this MCP cannot do it.

        Runs beside `_poller`, never instead of it: the reader is what the
        session falls back to the moment this stops answering, and what
        checks this while it does.
        """
        failures = 0
        while True:
            try:
                # Not through `_call`: that holds the lock every other call
                # here waits on, and this one is MEANT to stay open. The
                # server answers other calls while it waits.
                outcome = await asyncio.wait_for(
                    self._client.call("wait_for_responses", pub_id=self.link.pub_id,
                                      cursor=self._listen_cursor, timeout_s=LISTEN_WAIT),
                    timeout=LISTEN_WAIT + 20.0)
            except asyncio.TimeoutError:
                outcome = None
                why = f"no answer in {LISTEN_WAIT + 20:.0f}s"
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                outcome = None
                why = f"{type(exc).__name__}: {exc}"
            else:
                why = "" if outcome.ok else str(outcome.error)
            if outcome is not None and not outcome.ok and _is_unknown_tool(outcome.error):
                # An MCP from before 2026-11-10. Not an error to retry: said
                # once, where a person will see it, and the timer carries on.
                self._listen_supported = False
                self._listen_why = ("this Scivo MCP has no wait_for_responses "
                                    "(before 2026-11-10) — `scivo update` adds it")
                self._poll_wake.set()
                print(f"\n  [scivo-control] {self._listen_why}.\n"
                      "  Until then the page's messages are read on a timer, which "
                      "is slower after a quiet spell and is billed per read.\n",
                      flush=True)
                return
            reply = outcome.first if outcome is not None and outcome.ok else None
            # Its duration is how long it WAITED, which is its job — so it is
            # never "slow"; what the log wants is how often it came back and
            # whether it failed.
            self._tally("page-listen", 0, isinstance(reply, dict) and bool(reply.get("listening")),
                        note="" if isinstance(reply, dict) else (why or "no reply"))
            if not isinstance(reply, dict) or not reply.get("listening"):
                # `listening: false` is the server saying its stream is not
                # delivering: an empty answer from it means nothing. Asking
                # again makes a new stream; until one answers, the timer reads.
                self._listener_lost(why or str((reply or {}).get("why") or "not listening"))
                failures += 1
                await asyncio.sleep(min(60.0, 1.0 * 2 ** min(failures, 6)))
                continue
            failures = 0
            self._listen_cursor = str(reply.get("cursor") or "")
            regained = not self.listening and self._listen_trusted
            self._listen_at = time.monotonic()
            self._listen_why = ""
            if regained:
                self._poll_wake.set()       # the reader can go back to its slow check
            rows = reply.get("rows") or []
            if rows:
                await self._intake(rows)

    async def _wait_for_next_poll(self, last: float) -> None:
        """Sleep until the next read is due — re-deciding if this side wakes.

        The interval is decided when the sleep starts, and a long one would
        then outlast the idleness it was chosen for. `_touch` sets
        `_poll_wake`; each time it does, the due time is worked out again
        from what the session is doing NOW, against when it last read.
        """
        while True:
            remaining = last + self._next_poll() - time.monotonic()
            if remaining <= 0:
                return
            self._poll_wake.clear()
            try:
                await asyncio.wait_for(self._poll_wake.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                return

    async def _poller(self) -> None:
        failures = 0
        last = time.monotonic()
        while True:
            await self._wait_for_next_poll(last)
            last = time.monotonic()
            # Guarded like _writer: one transport error here used to end the
            # task, and nothing awaited it — the heartbeat kept saying "live"
            # while messages, approvals and Stop were ignored for the rest of
            # the session and a pending approval deadlocked every later prompt.
            try:
                if self._since_seq_supported:
                    outcome = await self._call(
                        "list_responses", pub_id=self.link.pub_id,
                        since_seq=max(0, self._inbox_watermark - SEQ_SKEW_MS))
                    if not outcome.ok and _rejects_since_seq(outcome.error):
                        # An older MCP: fall back for the rest of the session
                        # rather than let the inbox go silent. Polling is then
                        # as expensive as it was before, and still correct.
                        self._since_seq_supported = False
                        self.errors.append(
                            "list_responses has no since_seq (MCP predates 2026-10-10) — "
                            "polling falls back to reading the whole inbox")
                        outcome = await self._call("list_responses", pub_id=self.link.pub_id)
                else:
                    outcome = await self._call("list_responses", pub_id=self.link.pub_id)
            except Exception as exc:  # noqa: BLE001
                failures += 1
                self.errors.append(f"poll: {type(exc).__name__}: {exc}")
                if failures == DEAF_AFTER:
                    self._set_deaf(True)
                # Doubling, capped: a network that is away stays away for
                # minutes, and eleven of these loops at a fixed half-second
                # was traffic spent on nothing during the one event where the
                # link is already in trouble.
                await asyncio.sleep(min(30.0, 0.5 * 2 ** failures))
                continue
            if not outcome.ok:
                # Counted and backed off, exactly like an exception. A refused
                # outcome used to fall through to `continue` with neither, and
                # bounding `_call` at 45s made that the COMMON path during an
                # outage: every session kept polling at full cadence and
                # nothing ever said the inbox was unreachable.
                failures += 1
                self.errors.append(f"poll: {outcome.error}")
                if failures == DEAF_AFTER:
                    self._set_deaf(True)
                await asyncio.sleep(min(30.0, 0.5 * 2 ** failures))
                continue
            failures = 0
            self._set_deaf(False)
            told = self.listening
            acted = await self._intake(outcome.items)
            if told and acted:
                # The listener said it was delivering, and this read found
                # something it had not delivered. Once can be a write landing
                # in the same instant as the read; twice is a listener that
                # cannot be the only thing between the page and the session.
                self._listen_misses += 1
                self.errors.append(
                    f"listener: the reconcile read found {acted} thing(s) it had not "
                    f"delivered (time {self._listen_misses})")
                if self._listen_misses > LISTEN_MISSES_ALLOWED:
                    self._listen_trusted = False
                    self._listen_why = ("the listener missed changes the timer found — "
                                        "not relied on for the rest of this session")
                    self._poll_wake.set()
                    print(f"\n  [scivo-control] {self._listen_why}. "
                          "Messages still arrive; they are read on a timer.\n", flush=True)
