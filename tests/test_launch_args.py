"""The appended system prompt must reach the CLI however long it is.

The SDK hands it over as ONE command-line argument, and Linux refuses a single
argument of 131,072 bytes or more (MAX_ARG_STRLEN) whatever the total allows:
"[Errno 7] Argument list too long", before the session exists. The guide is
about 79 KB and the briefing's budgets are counted in characters, so a project
whose memory, decisions and to-dos are in Korean (three bytes a character)
crossed it on 2026-12-21 and could not start a session at all.
"""
from __future__ import annotations

import os
import re
import stat
import time
from pathlib import Path

from dataclasses import dataclass, field
from typing import Any

from scivo_harness import launch_args

SRC = Path(__file__).resolve().parents[1] / "src" / "scivo_harness"


@dataclass
class ClaudeAgentOptions:
    """The two fields this touches. The tests run against a stand-in SDK, so
    the real command line is checked apart from them (see the commit)."""
    system_prompt: Any = None
    extra_args: dict = field(default_factory=dict)
    model: str | None = "kept"


def _options(append, **more):
    return ClaudeAgentOptions(
        system_prompt={"type": "preset", "preset": "claude_code", "append": append},
        extra_args={"allow-dangerously-skip-permissions": None}, **more)


def test_a_short_prompt_is_handed_over_as_it_always_was(tmp_path):
    options = _options("short")
    assert launch_args.launchable(options, directory=tmp_path) is options
    assert list(tmp_path.iterdir()) == []


def test_a_long_prompt_goes_by_file_and_no_argument_is_too_long(tmp_path):
    append = "가" * 60_000                  # 180,000 bytes, 60,000 characters
    options = _options(append)
    out = launch_args.launchable(options, directory=tmp_path)
    assert out.model == "kept" and launch_args.INLINE_BYTES < 131_072 - 64
    path = Path(out.extra_args["append-system-prompt-file"])
    assert path.read_text(encoding="utf-8") == append
    # the preset stays, and what was already asked for stays
    assert out.system_prompt == {"type": "preset", "preset": "claude_code"}
    assert "allow-dangerously-skip-permissions" in out.extra_args
    # the options it was made from still say what the prompt is
    assert options.system_prompt["append"] == append
    assert "append-system-prompt-file" not in options.extra_args


def test_the_measure_is_bytes_not_characters(tmp_path):
    # 40,000 characters: fine as ASCII, too long as Korean.
    assert launch_args.launchable(_options("a" * 40_000), directory=tmp_path).system_prompt.get("append")
    assert "append" not in launch_args.launchable(_options("가" * 40_000), directory=tmp_path).system_prompt


def test_the_file_holds_project_memory_so_only_its_owner_reads_it(tmp_path):
    out = launch_args.launchable(_options("가" * 60_000), directory=tmp_path / "prompts")
    path = Path(out.extra_args["append-system-prompt-file"])
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_the_same_prompt_is_one_file_and_old_ones_are_cleared(tmp_path):
    first = launch_args.launchable(_options("가" * 60_000), directory=tmp_path)
    again = launch_args.launchable(_options("가" * 60_000), directory=tmp_path)
    assert first.extra_args == again.extra_args and len(list(tmp_path.iterdir())) == 1
    old = Path(first.extra_args["append-system-prompt-file"])
    stale = time.time() - launch_args.KEPT_SECONDS - 60
    os.utime(old, (stale, stale))
    other = launch_args.launchable(_options("나" * 60_000), directory=tmp_path)
    assert not old.exists() and Path(other.extra_args["append-system-prompt-file"]).exists()


def test_a_switch_back_to_a_short_prompt_drops_the_file(tmp_path):
    # /model and /profile rebuild options from the ones in use.
    long = launch_args.launchable(_options("가" * 60_000), directory=tmp_path)
    short = launch_args.launchable(
        ClaudeAgentOptions(system_prompt={"type": "preset", "preset": "claude_code", "append": "short"},
                           extra_args=dict(long.extra_args)), directory=tmp_path)
    assert "append-system-prompt-file" not in short.extra_args
    assert short.system_prompt["append"] == "short"


def test_other_kinds_of_prompt_are_left_alone(tmp_path):
    for sp in (None, "plain text", {"type": "preset", "preset": "claude_code"}):
        options = ClaudeAgentOptions(system_prompt=sp)
        assert launch_args.launchable(options, directory=tmp_path) is options


def test_every_place_that_starts_the_cli_goes_through_it():
    starts = []
    for path in SRC.glob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"ClaudeSDKClient\(options=|\bquery\(prompt=", line):
                starts.append((path.name, n, line.strip()))
    assert len(starts) >= 3
    assert [s for s in starts if "launchable(" not in s[2]] == []
