"""Terminal rendering. Deliberately small: a line protocol, not a TUI."""

from __future__ import annotations

import os
import sys

_NO_COLOR = bool(os.environ.get("NO_COLOR")) or not sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return text if _NO_COLOR else f"\033[{code}m{text}\033[0m"


def dim(text: str) -> str:
    return _c("2", text)


def bold(text: str) -> str:
    return _c("1", text)


def cyan(text: str) -> str:
    return _c("36", text)


def green(text: str) -> str:
    return _c("32", text)


def yellow(text: str) -> str:
    return _c("33", text)


def red(text: str) -> str:
    return _c("31", text)


def columns() -> int:
    """How wide the terminal is, or 100 when it will not say."""
    import shutil

    return max(40, shutil.get_terminal_size((100, 24)).columns)


def width(text: str) -> int:
    """Columns a string takes: a Hangul syllable or a CJK character takes two."""
    import unicodedata

    return sum(0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1
               for ch in text)


def clip(text: str, cols: int) -> str:
    """`text` cut to fit `cols` columns, ending in … when anything was cut.

    A line the terminal wraps is two lines to read and one to have written; a
    line for a tool call is a label, and a label is cut, not wrapped.
    """
    if width(text) <= cols:
        return text
    import unicodedata

    out, used = [], 0
    for ch in text:
        w = 0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if used + w > cols - 1:
            break
        out.append(ch)
        used += w
    return "".join(out).rstrip() + "…"


def banner(name: str, project_id: str, plan_summary: str, model: str) -> str:
    return "\n".join([
        bold(f"scivo · {name}"),
        dim(f"  project {project_id} · {model} · {plan_summary}"),
        dim("  /help for commands, /exit to leave"),
    ])


def attention(briefing) -> list[str]:
    """The lines a researcher needs before typing anything."""
    lines = []
    # The MCP moves almost daily, so this fires often — which is the point. The
    # briefing already tells the model; the person running the session is the
    # one who can do something about it.
    identity = briefing.identity
    # The MCP detects its own editable install being replaced by a snapshot —
    # the silent flip that hit this machine — and says so here. It is the
    # server's verdict, taken from the interpreter that actually runs it.
    warning = identity.get("install_warning")
    if warning:
        for index, line in enumerate(str(warning).splitlines()):
            lines.append(red(f"  ! {line}") if index == 0 else dim(f"    {line}"))
    # A CLAUDE.md that still calls the server's old tool names: the session is
    # told what to call instead; the person is the one who can fix the file.
    stale_context = identity.get("context_warning")
    if stale_context:
        lines.append(yellow(f"  ! {stale_context}"))
    if identity.get("update_available"):
        lines.append(yellow(
            f"  ! MCP {identity.get('latest_version')} available "
            f"(running {identity.get('installed_version')}) — `scivo update`"))
    # What this machine cannot do. Only the person can install a program, so
    # they are told here, once, with the line to paste — not by a failed
    # export in the middle of the work.
    from .preflight import machine_missing
    missing, _unknown, error = machine_missing(identity)
    for row in missing:
        if row.get("needed") != "required":
            continue
        lines.append(yellow(f"  ! {row.get('what')} is not on this machine — {row.get('group')} "
                            "will not work here"))
        lines.append(dim(f"    {row.get('install')}"))
    if error:
        lines.append(yellow(f"  ! could not check this machine's programs ({error})"))
    for paper in briefing.attention:
        bits = []
        if paper.open_comments:
            bits.append(f"{paper.open_comments} open comment(s)")
        if paper.triage.get("ai_open"):
            bits.append(f"{paper.triage['ai_open']} AI finding(s)")
        if paper.triage.get("rejected_without_rationale"):
            bits.append(f"{paper.triage['rejected_without_rationale']} unrebutted rejection(s)")
        if paper.requirement_violations:
            bits.append(f"{len(paper.requirement_violations)} requirement violation(s)")
        if paper.findings:
            bits.append(f"{len(paper.findings)} citation finding(s)")
        lines.append(yellow(f"  ! {paper.slug}: " + ", ".join(bits)))
    for error in briefing.errors:
        lines.append(red(f"  ! preflight: {error}"))
    return lines


# Set by the REPL while a turn runs: anything that prints during a turn calls
# this first, so the "still working" line is wiped rather than written over.
def clear_activity() -> None:
    return None


# > 0 while a permission/question prompt is waiting for input. The REPL's
# "working" spinner redrew `\r\033[K` over the prompt and over what was being
# typed into it every 0.4 s once output was 2 s stale.
prompt_open = 0
