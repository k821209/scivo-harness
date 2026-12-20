"""Options as they can actually be started: no single argument too long.

The SDK passes the appended system prompt as one command-line argument
(`--append-system-prompt=<text>`). Linux refuses any single argument of
131,072 bytes or more — MAX_ARG_STRLEN, which is not the 2 MB total — with
"[Errno 7] Argument list too long", and the session never exists. The guide
alone is about 79 KB, and the briefing's budgets are counted in characters
while the limit is in bytes: a project that writes in Korean spends three
bytes a character. A session of such a project stopped starting on
2026-12-21, the day one more decision and one more to-do were recorded.

Past a size well under the limit, the prompt is written to a file and the CLI
is pointed at it (`--append-system-prompt-file`). The options a session keeps
are untouched — everything else still reads the prompt from them — and this
is applied where the CLI is started.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

FLAG = "append-system-prompt-file"
# One argument may be 131,071 bytes. Kept well under: the flag's own name is
# part of the argument, and other systems draw the line elsewhere.
INLINE_BYTES = 96_000
# The CLI reads the file as it starts. A week covers a session restarted or
# resumed from the same options; after that the file is only a copy of
# project memory lying around.
KEPT_SECONDS = 7 * 24 * 3600


def _directory() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "scivo" / "prompts"


def _write(text: str, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    data = text.encode("utf-8")
    path = directory / (hashlib.sha256(data).hexdigest()[:24] + ".md")
    now = time.time()
    for other in directory.glob("*.md"):
        with contextlib.suppress(OSError):
            if other != path and now - other.stat().st_mtime > KEPT_SECONDS:
                other.unlink()
    # It holds the briefing — memory, decisions, to-dos — so nobody else's.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, 0o600)
    return path


def launchable(options: Any, *, directory: Path | None = None) -> Any:
    """`options`, or a copy whose appended prompt travels by file."""
    sp = getattr(options, "system_prompt", None)
    if not (isinstance(sp, dict) and sp.get("type") == "preset"
            and isinstance(sp.get("append"), str)):
        return options
    extra = dict(getattr(options, "extra_args", None) or {})
    if len(sp["append"].encode("utf-8")) <= INLINE_BYTES:
        if FLAG not in extra:
            return options
        # Rebuilt from options that had gone by file: both would be appended.
        del extra[FLAG]
        return replace(options, extra_args=extra)
    extra[FLAG] = str(_write(sp["append"], directory or _directory()))
    return replace(options, extra_args=extra,
                   system_prompt={k: v for k, v in sp.items() if k != "append"})
