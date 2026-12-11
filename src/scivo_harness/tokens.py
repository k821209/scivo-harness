"""Where a session's tokens went — read on the machine the session ran on.

    scivo tokens              this project's sessions here, last 14 days
    scivo tokens --days 3
    /tokens                   the session you are in

No count of tokens leaves the machine a session runs on. The web page's log
carries turns and a dollar figure that is 0 on a subscription, so the only
record is the file Claude Code keeps beside the conversation
(`<config dir>/projects/<project>/<session>.jsonl`), and a session on another
machine has to be measured there — which is what this command is for.

What is read from that file: each response's `usage`, its time, the NAMES of
the tools it called, and the tool names inside a `ToolSearch` query. Never
what was said, and nothing is sent anywhere.

One unit is one uncached input token. A token read from the prompt cache
counts 0.1, one written to the 1-hour cache 2, to the 5-minute cache 1.25, an
output token 5 — the ratios of the published prices. It is not a bill: a
subscription meters by its own rule. Checked once against Claude Code's own
running total in the same file: cache reads agreed to 0.4%.
"""
from __future__ import annotations

import collections
import datetime as _dt
import json
import statistics
import time
from pathlib import Path

UNIT = {"inp": 1.0, "out": 5.0, "read": 0.1, "w1h": 2.0, "w5m": 1.25}
# Below this a session's shares are noise; it is counted and said, not shown.
FEW_CALLS = 30
DAYS = 14
HEAVY_PROMPT = 20
SEARCH = "ToolSearch"


def _stamp(text: object) -> float | None:
    try:
        return _dt.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _asked(query: object) -> list[str]:
    """The tools a ToolSearch names. A keyword search names none."""
    text = str(query or "")
    if not text.startswith("select:"):
        return []
    return [name.strip() for name in text[len("select:"):].split(",") if name.strip()]


def parse(path: Path) -> tuple[list[dict], list[float]]:
    """-> (calls in order, compaction times). A call is one API response,
    counted once by its message id however many lines it was written as."""
    calls: dict[str, dict] = {}
    order: list[str] = []
    compacts: list[float] = []
    turn = 0
    with open(path, errors="replace") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            kind, when = row.get("type"), _stamp(row.get("timestamp") or "")
            if kind == "system" and row.get("subtype") == "compact_boundary":
                if when:
                    compacts.append(when)
            elif kind == "user":
                content = (row.get("message") or {}).get("content")
                result = isinstance(content, list) and any(
                    isinstance(block, dict) and block.get("type") == "tool_result"
                    for block in content)
                if not result and not row.get("isSidechain") and not row.get("isMeta"):
                    turn += 1
            elif kind == "assistant":
                message = row.get("message") or {}
                usage = message.get("usage") or {}
                key = message.get("id") or row.get("uuid")
                uses = [block for block in message.get("content") or []
                        if isinstance(block, dict) and block.get("type") == "tool_use"]
                if key not in calls:
                    if not usage or message.get("model") == "<synthetic>" or not when:
                        continue
                    made = usage.get("cache_creation") or {}
                    w1h = made.get("ephemeral_1h_input_tokens") or 0
                    w5m = made.get("ephemeral_5m_input_tokens") or 0
                    if not made:
                        w5m = usage.get("cache_creation_input_tokens") or 0
                    calls[key] = {"model": message.get("model"), "when": when, "turn": turn,
                                  "side": bool(row.get("isSidechain")),
                                  "inp": usage.get("input_tokens") or 0, "out": 0,
                                  "read": usage.get("cache_read_input_tokens") or 0,
                                  "w1h": w1h, "w5m": w5m, "tools": [], "asked": []}
                    order.append(key)
                call = calls[key]
                # A streamed response is written more than once; the last line
                # has the whole output count.
                call["out"] = max(call["out"], usage.get("output_tokens") or 0)
                for block in uses:
                    call["tools"].append(str(block.get("name")))
                    if block.get("name") == SEARCH:
                        call["asked"].append(_asked((block.get("input") or {}).get("query")))
    return [calls[key] for key in order], compacts


def context(call: dict) -> int:
    return call["inp"] + call["read"] + call["w1h"] + call["w5m"]


def units(call: dict) -> float:
    return sum(call[kind] * weight for kind, weight in UNIT.items())


def _written(call: dict) -> float:
    return call["w1h"] * UNIT["w1h"] + call["w5m"] * UNIT["w5m"]


def _for(call: dict) -> str:
    if not call["tools"]:
        return "no tool"
    return call["tools"][0] if len(call["tools"]) == 1 else "several tools at once"


def measure(calls: list[dict], compacts: list[float], since: float = 0.0) -> dict | None:
    """The numbers of one session from `since` on, or None when it made no
    call of its own in that time. Subagents' calls are counted apart."""
    mine = [c for c in calls if not c["side"] and c["when"] >= since]
    if not mine:
        return None
    total = sum(units(c) for c in mine)
    share = lambda value: value / total if total else 0.0                      # noqa: E731
    sizes = sorted(context(c) for c in mine)
    per_prompt = sorted(collections.Counter(c["turn"] for c in mine).values())
    heavy = [n for n in per_prompt if n >= HEAVY_PROMPT]

    # A call that writes most of its context instead of reading it: the
    # cache had gone. After an hour's pause that is the cache's lifetime;
    # sooner, something changed the front of the prompt.
    paused = soon = 0.0
    n_paused = n_soon = 0
    previous = None
    for call in mine:
        size = context(call)
        if size > 30_000 and call["w1h"] + call["w5m"] > 0.5 * size:
            if previous is None or call["when"] - previous["when"] >= 3600:
                paused, n_paused = paused + _written(call), n_paused + 1
            else:
                soon, n_soon = soon + _written(call), n_soon + 1
        previous = call

    inside = [t for t in compacts if t >= since]
    before = [context(c) for t in inside
              for c in [max((c for c in mine if c["when"] <= t), key=lambda c: c["when"],
                            default=None)] if c]
    after = [context(c) for t in inside
             for c in [min((c for c in mine if c["when"] > t), key=lambda c: c["when"],
                           default=None)] if c]

    searches = [c for c in mine if c["asked"]]
    # Only a call that did nothing else would not have been made.
    alone = [c for c in searches if all(name == SEARCH for name in c["tools"])]
    named = [len(names) for c in searches for names in c["asked"] if names]

    cost: collections.Counter = collections.Counter()
    count: collections.Counter = collections.Counter()
    for call in mine:
        cost[_for(call)] += units(call)
        count[_for(call)] += 1

    return {
        "calls": len(mine),
        "prompts": len(per_prompt),
        "days": len({_dt.datetime.fromtimestamp(c["when"]).date() for c in mine}),
        "first": mine[0]["when"], "last": mine[-1]["when"],
        "models": sorted({str(c["model"]) for c in mine}),
        "units": total,
        "subagent_units": sum(units(c) for c in calls if c["side"] and c["when"] >= since),
        "share": {"read": share(sum(c["read"] * UNIT["read"] for c in mine)),
                  "write": share(sum(_written(c) for c in mine)),
                  "out": share(sum(c["out"] * UNIT["out"] for c in mine)),
                  "inp": share(sum(c["inp"] for c in mine))},
        "context": {"median": sizes[len(sizes) // 2], "p90": sizes[int(len(sizes) * 0.9)],
                    "largest": sizes[-1], "smallest": sizes[0]},
        "compactions": {"n": len(inside),
                        "before": statistics.median(before) if before else None,
                        "after": statistics.median(after) if after else None},
        "rewritten": {"paused": (n_paused, share(paused)), "soon": (n_soon, share(soon))},
        "per_prompt": {"median": per_prompt[len(per_prompt) // 2],
                       "p90": per_prompt[int(len(per_prompt) * 0.9)], "most": per_prompt[-1],
                       "heavy_prompts": len(heavy) / len(per_prompt),
                       "heavy_calls": sum(heavy) / len(mine)},
        "searches": {"n": len(searches), "alone": len(alone),
                     "share": share(sum(units(c) for c in alone)),
                     "one_tool": sum(1 for n in named if n == 1),
                     "by_name": len(named),
                     "named": statistics.median(named) if named else None},
        "what": [(label, share(value), count[label]) for label, value in cost.most_common(8)],
    }


def _k(tokens: float | None) -> str:
    return "?" if tokens is None else f"{tokens / 1000:.0f}k"


def _pct(part: float) -> str:
    return f"{100 * part:.0f}%"


def render(label: str, m: dict) -> list[str]:
    day = lambda when: _dt.datetime.fromtimestamp(when).strftime("%m-%d")        # noqa: E731
    million = m["units"] / 1e6
    lines = [
        f"== {label} — {day(m['first'])} to {day(m['last'])} — {', '.join(m['models'])}",
        f"   {m['calls']:,} calls · {m['prompts']} prompts · {m['days']} active days · "
        f"{million:.1f}M units ({million / m['days']:.1f}M a day, "
        f"{million / m['prompts']:.2f}M a prompt)"
        + (f" · subagents {m['subagent_units'] / 1e6:.1f}M more" if m["subagent_units"] else ""),
        f"   by kind: cache read {_pct(m['share']['read'])} · cache write "
        f"{_pct(m['share']['write'])} · output {_pct(m['share']['out'])} · uncached input "
        f"{_pct(m['share']['inp'])}",
        f"   context at a call: median {_k(m['context']['median'])} · p90 "
        f"{_k(m['context']['p90'])} · largest {_k(m['context']['largest'])} · smallest "
        f"{_k(m['context']['smallest'])}",
    ]
    compactions = m["compactions"]
    if compactions["n"]:
        lines.append(
            f"   compactions: {compactions['n']} (one every "
            f"{m['calls'] / compactions['n']:.0f} calls) · context before: median "
            f"{_k(compactions['before'])} · after: median {_k(compactions['after'])}")
    else:
        lines.append("   compactions: none in this time")
    (n_paused, paused), (n_soon, soon) = m["rewritten"]["paused"], m["rewritten"]["soon"]
    lines.append(f"   whole context written again: after a pause of an hour or more "
                 f"{n_paused}× = {_pct(paused)} · within the hour {n_soon}× = {_pct(soon)}")
    per = m["per_prompt"]
    lines.append(f"   calls per prompt: median {per['median']} · p90 {per['p90']} · most "
                 f"{per['most']}; prompts of {HEAVY_PROMPT} calls or more: "
                 f"{_pct(per['heavy_prompts'])} of prompts, {_pct(per['heavy_calls'])} of calls")
    searches = m["searches"]
    if searches["n"]:
        each = (f" · {searches['n'] / compactions['n']:.1f} per compaction"
                if compactions["n"] else "")
        lines.append(
            f"   tool searches: {searches['n']}{each} · calls that only searched: "
            f"{searches['alone']} = {_pct(searches['share'])} of use · tools named per "
            f"search: median {searches['named'] or 0:g} · searches for one tool: "
            f"{searches['one_tool']} of {searches['by_name']}")
    else:
        lines.append("   tool searches: none")
    lines.append("   what a call was for (share of use): "
                 + " · ".join(f"{name} {_pct(part)} ({n}×)" for name, part, n in m["what"]))
    return lines


def of_session(session_id: str | None, transcript) -> list[str]:
    """The session one is in, however short: it was asked about by name."""
    if not session_id:
        return ["no id yet — it is assigned with the first reply"]
    return report([(session_id[:8], transcript(session_id))], days=0, few=1)


def report(sessions: list[tuple[str, Path | None]], days: float = DAYS,
           now: float | None = None, few: int = FEW_CALLS) -> list[str]:
    """Lines for these sessions: (label, transcript path or None).

    A session that cannot be read, or is too short to say anything about, is
    counted and named as such — a list that only shows what it could measure
    reads as "that was all there was".
    """
    since = (now if now is not None else time.time()) - days * 86400 if days else 0.0
    lines: list[str] = []
    unread: list[str] = []
    short = quiet = 0
    for label, path in sessions:
        try:
            if path is None:
                raise OSError("no transcript")
            calls, compacts = parse(path)
        except OSError:
            unread.append(label)
            continue
        measured = measure(calls, compacts, since)
        if measured is None:
            quiet += 1
        elif measured["calls"] < few:
            short += 1
        else:
            lines += render(label, measured) + [""]
    span = f"the last {days:g} days" if days else "all time"
    if not lines:
        lines.append(f"no session here made {few} call{'s' if few > 1 else ''} or more in {span}.")
    tail = []
    if short:
        tail.append(f"{short} with fewer than {few} calls in {span} not shown")
    if quiet:
        tail.append(f"{quiet} with no call in {span}")
    if unread:
        tail.append(f"{len(unread)} whose record could not be read on this machine "
                    f"({', '.join(unread[:5])}{'…' if len(unread) > 5 else ''})")
    if tail:
        lines.append("sessions: " + " · ".join(tail))
    lines.append("one unit = one uncached input token; cache read 0.1, cache write 2 "
                 "(1 h) or 1.25 (5 min), output 5 — price ratios, not a bill.")
    return lines
