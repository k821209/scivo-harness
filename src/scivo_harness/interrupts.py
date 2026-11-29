"""Esc stops the turn that is running.

Ctrl-C already did, but it is the key people press to leave a program, so it
was the one thing nobody tried on a turn they only wanted to stop. Esc is what
Claude Code itself uses, and a local model that has decided to call the same
tool eleven times gives you plenty of time to reach for it.

While a turn runs nothing is reading stdin, so the keys pressed during it sit
in the terminal buffer and land in the next prompt. This reads them instead:
Esc interrupts, and anything else is handed back so the next prompt opens with
it already typed, which is where the person thought it was going.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from typing import Callable, Iterator

_ACTIVE: "KeyWatcher | None" = None


def watching() -> "KeyWatcher | None":
    """The watcher reading the keyboard for the turn in progress, if there is one."""
    watcher = _ACTIVE
    return watcher if watcher is not None and watcher.reads_keys else None


@contextlib.contextmanager
def paused() -> Iterator[None]:
    """Give stdin back to whoever wants to read a line.

    The watcher holds the terminal in cbreak mode and reads every byte, so a
    permission prompt asked in the middle of a turn — which is when they are
    all asked — got no input at all: the answer was being eaten one character
    at a time by the thing watching for Esc.
    """
    watcher = _ACTIVE
    if watcher is None:
        yield
        return
    watcher.suspend()
    try:
        yield
    finally:
        watcher.resume()


def restore_terminal() -> bool:
    """Put the terminal back into a state a shell prompt can use.

    Absolute, not a snapshot — and that is the point. `quiet_echo()` holds ECHO
    off for the whole session and restores whatever it found; `os.execv`
    replaces the process without unwinding a single `with`, so that restore
    never runs, and the NEW process then saves the already-quiet terminal as
    its baseline and faithfully restores ECHO-off when the user finally leaves.
    One `/update` relaunch therefore left every later exit handing back a shell
    that types invisibly (user, 2026-11-08: "글이 안써지는게 아니라 숨겨짐").

    Returns True if it had to change something — so a caller can say so rather
    than fixing a terminal silently.
    """
    if not sys.stdin.isatty():
        return False
    try:
        import termios
    except Exception:  # noqa: BLE001 - not a termios platform
        return False
    try:
        fd = sys.stdin.fileno()
        now = termios.tcgetattr(fd)
        wanted = list(now)
        wanted[3] |= termios.ECHO | termios.ICANON      # lflag
        if wanted[3] == now[3]:
            return False
        termios.tcsetattr(fd, termios.TCSADRAIN, wanted)
        return True
    except Exception:  # noqa: BLE001 - a terminal we cannot change still works
        return False


@contextlib.contextmanager
def quiet_echo() -> "Iterator[None]":
    """Stop the terminal echoing keys that nothing is reading yet.

    Between the moment scivo starts and the moment the prompt opens — and again
    between a turn's last line and the next prompt — nothing reads stdin, so
    the terminal echoed each key where the cursor happened to be: a lone "/"
    printed into the middle of the banner, and then dropped when the prompt
    redrew. Echo off means the keys wait in the terminal's own buffer and the
    prompt shows them when it opens, which is where they were going.
    """
    fd = None
    saved = None
    try:
        if sys.stdin.isatty():
            import termios

            fd = sys.stdin.fileno()
            saved = termios.tcgetattr(fd)
            quiet = termios.tcgetattr(fd)
            quiet[3] &= ~termios.ECHO      # lflag
            termios.tcsetattr(fd, termios.TCSADRAIN, quiet)
    except Exception:  # noqa: BLE001 - a terminal we cannot change still works
        fd, saved = None, None
    try:
        yield
    finally:
        if fd is not None and saved is not None:
            import contextlib as _contextlib
            import termios

            with _contextlib.suppress(Exception):
                termios.tcsetattr(fd, termios.TCSADRAIN, saved)


@contextlib.contextmanager
def echoing() -> "Iterator[None]":
    """Echo back on for a plain `input()`, which has nothing else to show it."""
    fd = None
    before = None
    try:
        if sys.stdin.isatty():
            import termios

            fd = sys.stdin.fileno()
            before = termios.tcgetattr(fd)
            loud = termios.tcgetattr(fd)
            loud[3] |= termios.ECHO
            termios.tcsetattr(fd, termios.TCSANOW, loud)
    except Exception:  # noqa: BLE001
        fd, before = None, None
    try:
        yield
    finally:
        if fd is not None and before is not None:
            import contextlib as _contextlib
            import termios

            with _contextlib.suppress(Exception):
                termios.tcsetattr(fd, termios.TCSADRAIN, before)


class KeyWatcher:
    """Raw-mode stdin for the duration of a turn. A no-op off a terminal."""

    def __init__(self, on_interrupt: Callable[[], None]) -> None:
        self._on_interrupt = on_interrupt
        self._fd: int | None = None
        self._saved = None
        self.typed_ahead = ""
        self.interrupted = False
        self._suspended = False
        # A line being asked for DURING the turn (see `line`): the future it
        # resolves, what is typed so far, and the words in front of it.
        self._asking: "asyncio.Future[str] | None" = None
        self._line = ""
        self._line_prompt = ""
        import codecs
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def __enter__(self) -> "KeyWatcher":
        global _ACTIVE

        try:
            if not sys.stdin.isatty():
                return self
            import termios
            import tty

            self._fd = sys.stdin.fileno()
            self._saved = termios.tcgetattr(self._fd)
            tty.setcbreak(self._fd)
            asyncio.get_running_loop().add_reader(self._fd, self._read)
            _ACTIVE = self
        except Exception:  # noqa: BLE001 - a terminal we cannot put in raw mode still works
            self._restore()
        return self

    def __exit__(self, *exception: object) -> None:
        global _ACTIVE

        if _ACTIVE is self:
            _ACTIVE = None
        self._restore()

    def suspend(self) -> None:
        """Stop reading stdin, and put the terminal back in line mode."""
        if self._fd is None or self._suspended:
            return
        self._suspended = True
        import contextlib as _contextlib
        import termios

        with _contextlib.suppress(Exception):
            asyncio.get_running_loop().remove_reader(self._fd)
        if self._saved is not None:
            with _contextlib.suppress(Exception):
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._saved)

    def resume(self) -> None:
        if self._fd is None or not self._suspended:
            return
        self._suspended = False
        import contextlib as _contextlib
        import tty

        with _contextlib.suppress(Exception):
            tty.setcbreak(self._fd)
            asyncio.get_running_loop().add_reader(self._fd, self._read)

    def _restore(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            asyncio.get_running_loop().remove_reader(fd)
        except Exception:  # noqa: BLE001
            pass
        if self._saved is not None:
            import contextlib
            import termios

            with contextlib.suppress(Exception):
                termios.tcsetattr(fd, termios.TCSADRAIN, self._saved)
            self._saved = None

    @property
    def reads_keys(self) -> bool:
        """Is this watcher actually reading the keyboard right now?"""
        return self._fd is not None and not self._suspended

    async def line(self, prompt: str) -> str:
        """One line typed at the terminal, read WITHOUT taking stdin away.

        A question asked on the web page could not be answered in the
        terminal at all: reading a line there meant a thread blocked in
        `input()`, which cannot be withdrawn when the answer arrives from the
        page and would then swallow the next line typed. This watcher is
        already reading every key for Esc, so it collects the line itself —
        and a caller that stops waiting (cancels this) just stops collecting.

        Echoed by hand: the terminal's own echo is off for the session.
        """
        if not self.reads_keys:
            await asyncio.Event().wait()          # nobody at a keyboard: never answers
        self._asking = asyncio.get_running_loop().create_future()
        self._line, self._line_prompt = "", prompt
        sys.stdout.write(prompt)
        sys.stdout.flush()
        try:
            return await self._asking
        except asyncio.CancelledError:
            # Answered elsewhere: take the half-asked line off the screen.
            sys.stdout.write("\r\033[K")
            sys.stdout.flush()
            raise
        finally:
            self._asking = None
            self._line = ""

    def _redraw(self) -> None:
        sys.stdout.write("\r\033[K" + self._line_prompt + self._line)
        sys.stdout.flush()

    def _take(self, text: str) -> None:
        """Keys for the line being asked."""
        for ch in text:
            if self._asking is None or self._asking.done():
                self.typed_ahead += ch
            elif ch in "\r\n":
                sys.stdout.write("\n")
                sys.stdout.flush()
                self._asking.set_result(self._line)
            elif ch in "\x7f\x08":
                self._line = self._line[:-1]
                self._redraw()
            elif ch == "\x15":                    # Ctrl-U
                self._line = ""
                self._redraw()
            elif ch >= " ":
                self._line += ch
                sys.stdout.write(ch)
                sys.stdout.flush()

    def _read(self) -> None:
        try:
            data = os.read(self._fd, 1024) if self._fd is not None else b""
        except OSError:
            return
        self._feed(data)

    def _feed(self, data: bytes) -> None:
        if not data:
            return
        # A bare Esc is the stop. Esc followed by anything is an arrow key or
        # another escape sequence, which is someone editing, not stopping.
        if data == b"\x1b":
            if not self.interrupted:
                self.interrupted = True
                self._on_interrupt()
            return
        if data.startswith(b"\x1b"):
            return
        # Incremental: a Hangul syllable is three bytes and a read can end
        # between them.
        text = self._decoder.decode(data)
        if self._asking is not None:
            self._take(text)
        else:
            self.typed_ahead += text
