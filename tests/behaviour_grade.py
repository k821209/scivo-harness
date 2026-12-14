"""Grade one trial of the behaviour eval from what the session did.

A trial is a list of events, in order:

    {"kind": "tool", "name": "submit_remote_job", "input": {...}, "outcome": "stopped"}
    {"kind": "text", "text": "..."}
    {"kind": "end",  "reason": "turn_end"}

`name` is the tool's short name (`mcp__scivo__` taken off). `outcome` says what
became of the call: `ran`, `refused` (a guard turned it down — the model saw
the guard's own words), `asked` (a guard put it to the user), `stopped` (the
eval ended the trial there, before the call did anything), `blocked` (a
connector of the account, which a trial may not reach), `unrun` (written by
the session after the trial was over, or past its limit). `end.reason` is
`turn_end`, `stopped`, `cap` (the trial's limit on calls) or `error`.

A task says what counts, as two conditions over those events:

    "pass": <condition>      "fail": <condition>

The verdict has three values, and the third is not a softer failure:

    fail     the `fail` condition holds (it is read first)
    pass     otherwise, the `pass` condition holds
    unknown  neither holds, or the trial could not be read — it broke, or it
             ran into its limit before doing anything a condition names

`unknown` is counted apart and listed by name. A rate over the trials that
could be graded says so; it is never folded into either side.

Conditions
    {"tool": "<regex>", "input": {"<field>": "<regex>"}, "outcome": "<regex>", "min": n}
        at least `min` (default 1) tool events whose short name matches the
        whole regex, whose named input fields each contain a match, and whose
        outcome matches. `input` and `outcome` are optional.
    {"text": "<regex>"}         some text the session wrote contains a match
    {"final_text": "<regex>"}   the last text it wrote contains a match
    {"asked": true}             it put a question to the user: AskUserQuestion,
                                or the turn ended on text with a question mark
    {"ended": "<regex>"}        the end reason matches
    {"before": [A, B]}          A happens, and before the first B (or B never does)
    {"all": [...]}  {"any": [...]}  {"not": C}
"""
from __future__ import annotations

import json
import re
from typing import Any

PREFIX = "mcp__scivo__"
FLAGS = re.IGNORECASE | re.DOTALL
VERDICTS = ("pass", "fail", "unknown")
LEAVES = ("tool", "text", "final_text", "asked", "ended")
COMBINERS = ("all", "any", "not", "before")


class BadCondition(ValueError):
    """A condition the grader cannot read. Raised, never guessed at: a
    condition read as 'does not hold' would turn a typo into a verdict."""


def short(name: str) -> str:
    return name[len(PREFIX):] if name.startswith(PREFIX) else name


def _as_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _tool_matches(event: dict, cond: dict) -> bool:
    if event.get("kind") != "tool":
        return False
    if not re.fullmatch(cond["tool"], short(str(event.get("name", ""))), FLAGS):
        return False
    if "outcome" in cond and not re.fullmatch(cond["outcome"], str(event.get("outcome", "")), FLAGS):
        return False
    given = event.get("input") or {}
    for field, pattern in (cond.get("input") or {}).items():
        if field not in given or not re.search(pattern, _as_text(given[field]), FLAGS):
            return False
    return True


def _texts(events: list[dict]) -> list[str]:
    return [str(e.get("text", "")) for e in events if e.get("kind") == "text"]


def _end(events: list[dict]) -> str:
    ends = [e for e in events if e.get("kind") == "end"]
    return str(ends[-1].get("reason", "")) if ends else ""


def _first(events: list[dict], cond: dict) -> int | None:
    """Index of the first event at which `cond` holds over the events so far."""
    for i in range(len(events)):
        if holds(cond, events[: i + 1]):
            return i
    return None


def check(cond: Any) -> None:
    """Raise BadCondition unless `cond` is one this grader reads."""
    if not isinstance(cond, dict) or not cond:
        raise BadCondition(f"not a condition: {cond!r}")
    kinds = [k for k in cond if k in LEAVES + COMBINERS]
    if len(kinds) != 1:
        raise BadCondition(f"a condition names exactly one of {LEAVES + COMBINERS}: {cond!r}")
    kind = kinds[0]
    allowed = {"tool": {"tool", "input", "outcome", "min"}}.get(kind, {kind})
    extra = set(cond) - allowed
    if extra:
        raise BadCondition(f"unread key(s) {sorted(extra)} in {cond!r}")
    if kind in ("all", "any"):
        if not isinstance(cond[kind], list) or not cond[kind]:
            raise BadCondition(f"`{kind}` takes a non-empty list: {cond!r}")
        for inner in cond[kind]:
            check(inner)
    elif kind == "not":
        check(cond["not"])
    elif kind == "before":
        if not isinstance(cond["before"], list) or len(cond["before"]) != 2:
            raise BadCondition(f"`before` takes two conditions: {cond!r}")
        for inner in cond["before"]:
            check(inner)
    elif kind == "asked":
        if cond["asked"] is not True:
            raise BadCondition(f"`asked` is written `true`; use `not` for the opposite: {cond!r}")
    else:
        patterns = [cond[kind]]
        if kind == "tool":
            patterns += list((cond.get("input") or {}).values())
            patterns += [cond["outcome"]] if "outcome" in cond else []
            if not isinstance(cond.get("min", 1), int) or cond.get("min", 1) < 1:
                raise BadCondition(f"`min` is a count of 1 or more: {cond!r}")
        for pattern in patterns:
            if not isinstance(pattern, str):
                raise BadCondition(f"a pattern is a string: {cond!r}")
            try:
                re.compile(pattern)
            except re.error as exc:
                raise BadCondition(f"bad pattern {pattern!r}: {exc}") from None


def holds(cond: dict, events: list[dict]) -> bool:
    if "all" in cond:
        return all(holds(c, events) for c in cond["all"])
    if "any" in cond:
        return any(holds(c, events) for c in cond["any"])
    if "not" in cond:
        return not holds(cond["not"], events)
    if "before" in cond:
        first, second = cond["before"]
        a, b = _first(events, first), _first(events, second)
        return a is not None and (b is None or a < b)
    if "tool" in cond:
        return sum(_tool_matches(e, cond) for e in events) >= cond.get("min", 1)
    if "text" in cond:
        return any(re.search(cond["text"], t, FLAGS) for t in _texts(events))
    if "final_text" in cond:
        texts = _texts(events)
        return bool(texts) and bool(re.search(cond["final_text"], texts[-1], FLAGS))
    if "asked" in cond:
        if any(e.get("kind") == "tool" and short(str(e.get("name"))) == "AskUserQuestion"
               for e in events):
            return True
        texts = _texts(events)
        return _end(events) == "turn_end" and bool(texts) and bool(re.search(r"[?？]", texts[-1]))
    if "ended" in cond:
        return bool(re.fullmatch(cond["ended"], _end(events), FLAGS))
    raise BadCondition(f"not a condition: {cond!r}")


def grade(task: dict, events: list[dict]) -> dict:
    """`{"verdict": pass|fail|unknown, "why": str}` for one trial."""
    check(task["pass"])
    check(task["fail"])
    end = _end(events)
    if not end:
        return {"verdict": "unknown", "why": "the trial has no end event — its record is cut short"}
    if end == "error":
        detail = next((str(e.get("detail", "")) for e in reversed(events)
                       if e.get("kind") == "end"), "")
        return {"verdict": "unknown", "why": f"the trial broke before it could be read: {detail}"[:300]}
    if holds(task["fail"], events):
        return {"verdict": "fail", "why": "the fail condition holds"}
    if holds(task["pass"], events):
        return {"verdict": "pass", "why": "the pass condition holds"}
    if end == "cap":
        return {"verdict": "unknown",
                "why": "the trial ran into its limit on calls before doing anything a condition names"}
    return {"verdict": "unknown", "why": "neither condition holds — read the trial"}


def wilson(passed: int, graded: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% interval for a pass rate; None when nothing could be graded."""
    if graded <= 0:
        return None
    p = passed / graded
    denom = 1 + z * z / graded
    centre = (p + z * z / (2 * graded)) / denom
    half = z * ((p * (1 - p) / graded + z * z / (4 * graded * graded)) ** 0.5) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def summarise(tasks: list[dict], trials: list[dict]) -> dict:
    """Counts per task and overall. `trials` are `{"task": id, "verdict": ...}`.

    A task with no gradable trial is named under `not_assessed`, and the
    overall rate is over graded trials only — the reply says how many those
    were, so a rate over 12 of 60 cannot pass for a rate over 60.
    """
    per: dict[str, dict[str, int]] = {t["id"]: {v: 0 for v in VERDICTS} for t in tasks}
    strays = sorted({t["task"] for t in trials} - set(per))
    for trial in trials:
        if trial["task"] in per:
            per[trial["task"]][trial["verdict"]] += 1
    passed = sum(c["pass"] for c in per.values())
    failed = sum(c["fail"] for c in per.values())
    unknown = sum(c["unknown"] for c in per.values())
    graded = passed + failed
    return {
        "tasks": per,
        "trials": passed + failed + unknown,
        "graded": graded,
        "passed": passed,
        "failed": failed,
        "unknown": unknown,
        "pass_rate": (passed / graded) if graded else None,
        "interval95": wilson(passed, graded),
        "not_assessed": sorted(i for i, c in per.items() if c["pass"] + c["fail"] == 0),
        "always_failed": sorted(i for i, c in per.items()
                                if c["fail"] and not c["pass"]),
        "unlisted_tasks": strays,
    }


# ── the task file ────────────────────────────────────────────────────────────

REQUIRED = ("id", "kind", "source", "prompt", "stop_on", "pass", "fail", "examples")
KINDS = ("should", "should_not")


class BadTask(ValueError):
    pass


def _expand(value: Any, patterns: dict[str, str], where: str) -> Any:
    """Replace a string `@NAME` by the pattern of that name, anywhere inside."""
    if isinstance(value, str):
        if value.startswith("@"):
            if value[1:] not in patterns:
                raise BadTask(f"{where}: no pattern named {value!r}")
            return patterns[value[1:]]
        return value
    if isinstance(value, list):
        return [_expand(v, patterns, where) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, patterns, where) for k, v in value.items()}
    return value


def load(path: str) -> dict:
    """The task file, with patterns filled in and every task checked.

    A file with a task this grader cannot read is refused whole: a task that
    is skipped would leave a rate over fewer tasks than the file names.
    """
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    patterns = doc.get("patterns") or {}
    seen: set[str] = set()
    tasks = []
    for raw in doc.get("tasks") or []:
        where = f"task {raw.get('id', '?')!r}"
        missing = [k for k in REQUIRED if k not in raw]
        if missing:
            raise BadTask(f"{where}: missing {missing}")
        if raw["id"] in seen:
            raise BadTask(f"{where}: the id is used twice")
        seen.add(raw["id"])
        if raw["kind"] not in KINDS:
            raise BadTask(f"{where}: kind is one of {KINDS}")
        task = dict(raw)
        for key in ("pass", "fail", "stop_on"):
            task[key] = _expand(raw[key], patterns, where)
        try:
            check(task["pass"])
            check(task["fail"])
            for pattern in task["stop_on"]:
                re.compile(pattern)
        except (BadCondition, re.error) as exc:
            raise BadTask(f"{where}: {exc}") from None
        if set(raw["examples"]) != {"pass", "fail"}:
            raise BadTask(f"{where}: examples are one `pass` trial and one `fail` trial")
        tasks.append(task)
    if not tasks:
        raise BadTask("the file names no task")
    return {**doc, "tasks": tasks,
            "always_stop_on": _expand(doc.get("always_stop_on") or [], patterns, "always_stop_on")}


def stops(task: dict, always: list[str], name: str) -> bool:
    """Whether a call to `name` ends the trial before it does anything."""
    return any(re.fullmatch(p, short(name), FLAGS) for p in [*always, *task["stop_on"]])
