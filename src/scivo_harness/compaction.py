"""Where a session's conversation is summarised, and who decides.

Every call re-reads the whole conversation, so the size it is allowed to reach
before Claude Code compacts it is most of what a long session costs. Claude
Code's own choice depends on its version and on what it is told at run time:
the two sessions measured below compacted near 960k at first and near 365k
later, without anything here having changed.

Measured on two sessions' own calls, replayed under other windows
(2026-12-12, one unit = one uncached input token, the searches for tools that
each compaction brings back counted in):

    window   against 400k    a compaction every
    1M       +81% … +91%     ~350 calls
    500k     +13% … +14%     ~155 calls      (replayed 2026-12-20, two sessions)
    400k     —               ~110 calls
    300k     −12% … −13%     ~65 calls
    250k     −16%            ~45 calls
    200k     −12% … −17%     ~23 calls

Asked through the SDK before a first turn, CLI 2.1.321 and 2.1.337 both
answer `autoCompactThreshold` 967,000 with nothing set and 267,000 with the
variable at 300000 — so the variable holds on both, whatever the default is.
(The threshold is the window less 33,000: 467,000 at the default.)

After a compaction about 110k is back at once (the prompt, the tools, the
summary, the files it re-attaches), so a 200k window leaves under 60k to work
in: the summaries cost what the shorter context saves, and a summary is where
detail is lost. 300k is where most of the saving is had for the fewest extra
summaries, and it was the default from 2026-12-12. What a compaction costs in
the quality of the work was NOT measured — only how often one falls in the
middle of a prompt — and on 2026-12-20 the owner judged that cost too high
("too much is lost") and chose 500k. Replayed that day on two sessions: 500k
uses about 29% more than 300k and compacts less than half as often (24
against 58, and 10 against 22). The number can still be changed:

    scivo --compact-at 250k        this run
    SCIVO_COMPACT_AT=250k          every run from this shell
    SCIVO_COMPACT_AT=off           leave it to Claude Code

It is not applied to a provider with an endpoint of its own. A local server's
window is the one it reports (`providers.context_window`), and a number chosen
for Anthropic's models says nothing about it.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

# Claude Code's variable. It outranks `/autocompact`, `--autocompact` and the
# `autoCompactWindow` setting, and the window is capped at the model's own.
VAR = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
SETTING = "SCIVO_COMPACT_AT"
DEFAULT = 500_000
# Below this Claude Code does not take the value as written.
MINIMUM = 100_000
_LEAVE = ("off", "auto", "default")
_NUMBER = re.compile(r"(\d+(?:\.\d+)?)([km]?)")


def short(tokens: int) -> str:
    if tokens % 1_000_000 == 0:
        return f"{tokens // 1_000_000}M"
    if tokens % 1000 == 0:
        return f"{tokens // 1000}k"
    return f"{tokens:,}"


def parse(text: str) -> int | None:
    """A window in tokens, or None for "leave it to Claude Code".

    Raises ValueError, in words for the person who typed it, for anything
    else. A bare `200` is refused rather than read: Claude Code's own command
    takes it as 200,000 and its variable as 200 tokens.
    """
    cleaned = str(text).strip().lower().replace(",", "")
    if cleaned in _LEAVE:
        return None
    match = _NUMBER.fullmatch(cleaned)
    if not match:
        raise ValueError(
            f"{text!r} is not a compaction window. Write a number of tokens "
            f"({DEFAULT}, 300k, 1M) or `off` to leave it to Claude Code.")
    tokens = int(float(match[1]) * {"": 1, "k": 1000, "m": 1_000_000}[match[2]])
    if tokens < MINIMUM:
        meant = f" If you meant {cleaned}k, write {cleaned}k." if not match[2] and tokens else ""
        raise ValueError(
            f"a compaction window of {tokens:,} tokens is below {MINIMUM:,}, the "
            f"smallest Claude Code takes.{meant}")
    return tokens


def for_session(has_endpoint: bool, environ: Mapping[str, str]) -> tuple[dict[str, str], str | None]:
    """What to add to the CLI's environment, and what the person is told.

    `environ` is what the CLI would start with otherwise: the shell, and the
    provider's own `env` table over it. Nothing is said about the default — a
    line on every start is a line nobody reads — and everything else is.
    """
    setting = (environ.get(SETTING) or "").strip()
    theirs = (environ.get(VAR) or "").strip()
    if has_endpoint:
        if not setting:
            return {}, None
        return {}, (f"{SETTING}={setting} is not applied to a provider with its own "
                    f"endpoint — its window is the one the server reports. To set one "
                    f"anyway, put {VAR} in the provider's env table in providers.toml.")
    if setting:
        tokens = parse(setting)
        if tokens is None:
            return {}, (f"compaction is left to Claude Code ({SETTING}={setting})"
                        + (f" — your {VAR}={theirs} applies" if theirs else ""))
        return {VAR: str(tokens)}, f"compacts at a {short(tokens)} window ({SETTING})"
    if theirs:
        return {}, (f"compaction window {theirs}, from {VAR} — scivo's own "
                    f"default ({short(DEFAULT)}) is not applied over it")
    return {VAR: str(DEFAULT)}, None


def in_force(environ: Mapping[str, str]) -> str:
    """One line for a report: the window a new session here would start with."""
    try:
        extra, _ = for_session(False, environ)
    except ValueError as exc:
        return f"{SETTING} cannot be read, so a session would not start: {exc}"
    value = extra.get(VAR) or (environ.get(VAR) or "").strip()
    if not value:
        return (f"a new session's compaction is left to Claude Code ({SETTING}="
                f"{(environ.get(SETTING) or '').strip()})")
    shown = short(int(value)) if value.isdigit() else value
    return (f"a new session on Anthropic's models compacts at a {shown} window — "
            f"`scivo --compact-at N` or ${SETTING} changes it, `off` leaves it to Claude Code")
