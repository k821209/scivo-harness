"""`scivo tokens` — where a session's tokens went, from its own record.

"세션들이 토큰을 많이 먹는거 같은데 효율 분석을 좀 해야겟다" (2026-12-12).
The counts exist only in the file Claude Code keeps on the machine a session
ran on, so the analysis could be done for the sessions on one machine and not
for the nineteen others. This is that analysis as a command.
"""
from __future__ import annotations

import datetime
import json

import pytest

from scivo_harness import tokens

T0 = datetime.datetime(2026, 12, 10, 9, 0, tzinfo=datetime.timezone.utc)
SECRET = "the-sentence-nobody-may-see"


def at(minutes: float) -> str:
    return (T0 + datetime.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def said(minutes, mid, *, read=0, w1h=0, w5m=None, inp=2, out=10, tools=(), side=False,
         model="claude-opus-5-5", flat=None):
    usage = {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": read}
    if flat is not None:
        usage["cache_creation_input_tokens"] = flat
    else:
        usage["cache_creation"] = {"ephemeral_1h_input_tokens": w1h,
                                   "ephemeral_5m_input_tokens": w5m or 0}
    content = [{"type": "text", "text": SECRET}]
    for tool in tools:
        name, query = tool if isinstance(tool, tuple) else (tool, None)
        content.append({"type": "tool_use", "name": name,
                        "input": {"query": query, "command": SECRET}})
    return {"type": "assistant", "timestamp": at(minutes), "isSidechain": side,
            "message": {"id": mid, "model": model, "usage": usage, "content": content}}


def typed(minutes, **more):
    return {"type": "user", "timestamp": at(minutes),
            "message": {"content": SECRET}, **more}


def result(minutes):
    return {"type": "user", "timestamp": at(minutes),
            "message": {"content": [{"type": "tool_result", "content": SECRET}]}}


def compacted(minutes):
    return {"type": "system", "subtype": "compact_boundary", "timestamp": at(minutes)}


def write(tmp_path, rows, name="s.jsonl"):
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n[1, 2]\n")
    return path


# ── reading ──────────────────────────────────────────────────────────────────

def test_a_response_written_twice_is_one_call_with_its_last_output(tmp_path):
    calls, _ = tokens.parse(write(tmp_path, [
        typed(0),
        said(1, "a", read=1000, w1h=50, out=3, tools=["Bash"]),
        said(1, "a", read=1000, w1h=50, out=40, tools=["Read"]),
    ]))
    assert len(calls) == 1
    assert calls[0]["out"] == 40 and calls[0]["read"] == 1000 and calls[0]["w1h"] == 50
    assert calls[0]["tools"] == ["Bash", "Read"]


def test_what_is_not_a_model_call_is_not_counted(tmp_path):
    calls, _ = tokens.parse(write(tmp_path, [
        said(1, "x", model="<synthetic>"),
        {"type": "assistant", "timestamp": at(2), "message": {"id": "y", "content": []}},
    ]))
    assert calls == []


def test_a_prompt_is_something_a_person_typed(tmp_path):
    calls, _ = tokens.parse(write(tmp_path, [
        typed(0), said(1, "a"), result(2), said(3, "b"),
        typed(4, isMeta=True), said(5, "c"),
        typed(6, isSidechain=True), said(7, "d"),
        typed(8), said(9, "e"),
    ]))
    assert [c["turn"] for c in calls] == [1, 1, 1, 1, 2]


def test_a_cache_write_with_no_lifetime_given_is_the_short_one(tmp_path):
    calls, _ = tokens.parse(write(tmp_path, [said(1, "a", flat=700)]))
    assert calls[0]["w5m"] == 700 and calls[0]["w1h"] == 0


def test_one_unit_is_one_uncached_input_token():
    call = {"inp": 1, "out": 1, "read": 10, "w1h": 1, "w5m": 4}
    assert tokens.units(call) == pytest.approx(1 + 5 + 1 + 2 + 5)
    assert tokens.context(call) == 16


def test_the_tools_a_search_names_are_read_and_a_keyword_search_names_none(tmp_path):
    calls, _ = tokens.parse(write(tmp_path, [
        said(1, "a", tools=[("ToolSearch", "select:mcp__scivo__a, mcp__scivo__b")]),
        said(2, "b", tools=[("ToolSearch", "notebook jupyter")]),
    ]))
    assert calls[0]["asked"] == [["mcp__scivo__a", "mcp__scivo__b"]]
    assert calls[1]["asked"] == [[]]


# ── measuring ────────────────────────────────────────────────────────────────

def session():
    """Two prompts; a compaction inside the second; one subagent call."""
    rows = [typed(0), said(1, "c0", w1h=100_000, out=100)]          # the first write
    rows += [said(2 + i, f"a{i}", read=100_000 + 1000 * i, w1h=1000, out=100, tools=["Bash"])
             for i in range(20)]
    rows += [typed(30),
             said(31, "s1", read=300_000, out=20, tools=[("ToolSearch", "select:x")]),
             said(32, "s2", read=300_000, out=20,
                  tools=[("ToolSearch", "select:y,z"), "Bash"]),
             compacted(33),
             said(34, "p1", read=10_000, w1h=100_000, out=50),         # written again, soon
             said(35, "sub", read=5_000, out=10, side=True),
             said(120, "p2", read=0, w1h=110_000, out=50)]             # and after a pause
    return rows


def test_the_numbers_of_a_session(tmp_path):
    calls, compacts = tokens.parse(write(tmp_path, session()))
    m = tokens.measure(calls, compacts)
    assert m["calls"] == 25 and m["prompts"] == 2 and m["days"] == 1
    assert m["models"] == ["claude-opus-5-5"]
    assert m["units"] == pytest.approx(sum(tokens.units(c) for c in calls if not c["side"]))
    assert m["subagent_units"] == pytest.approx(5_000 * 0.1 + 2 + 50)
    assert sum(m["share"].values()) == pytest.approx(1.0)
    assert m["context"]["largest"] == 300_002 and m["context"]["smallest"] == 100_002
    assert m["compactions"] == {"n": 1, "before": 300_002, "after": 110_002}
    # The first write of a session, and the one after 85 minutes, are the
    # cache's lifetime; the one right after the compaction is not.
    assert m["rewritten"]["paused"][0] == 2 and m["rewritten"]["soon"][0] == 1
    assert m["rewritten"]["soon"][1] == pytest.approx(200_000 / m["units"])
    assert m["per_prompt"]["most"] == 21
    assert m["per_prompt"]["heavy_prompts"] == 0.5 and m["per_prompt"]["heavy_calls"] == 21 / 25


def test_a_search_costs_a_call_only_when_it_was_all_the_call_did(tmp_path):
    calls, compacts = tokens.parse(write(tmp_path, session()))
    searches = tokens.measure(calls, compacts)["searches"]
    assert searches["n"] == 2 and searches["alone"] == 1
    assert searches["one_tool"] == 1 and searches["by_name"] == 2 and searches["named"] == 1.5
    total = sum(tokens.units(c) for c in calls if not c["side"])
    assert searches["share"] == pytest.approx((300_000 * 0.1 + 2 + 100) / total)


def test_only_what_happened_since_is_measured(tmp_path):
    calls, compacts = tokens.parse(write(tmp_path, session()))
    late = tokens.measure(calls, compacts, since=(T0 + datetime.timedelta(minutes=100)).timestamp())
    assert late["calls"] == 1 and late["compactions"]["n"] == 0 and late["subagent_units"] == 0
    assert tokens.measure(calls, compacts, since=(T0 + datetime.timedelta(days=1)).timestamp()) is None


# ── saying ───────────────────────────────────────────────────────────────────

NOW = (T0 + datetime.timedelta(hours=3)).timestamp()


def test_the_report_says_the_numbers_and_never_what_was_said(tmp_path):
    path = write(tmp_path, session() * 1 + [said(121 + i, f"z{i}", read=120_000) for i in range(10)])
    text = "\n".join(tokens.report([("abc12345", path)], days=14, now=NOW))
    assert "== abc12345 — 12-10 to 12-10 — claude-opus-5-5" in text
    assert "35 calls · 2 prompts" in text
    assert "compactions: 1 (one every 35 calls) · context before: median 300k · after: median 110k" in text
    assert "tool searches: 2 · 2.0 per compaction · calls that only searched: 1" in text
    assert "searches for one tool: 1 of 2" in text
    assert "Bash" in text and "several tools at once" in text
    assert "not a bill" in text
    assert SECRET not in text


def test_a_session_too_short_to_say_anything_is_counted_not_shown(tmp_path):
    short = write(tmp_path, [typed(0)] + [said(1 + i, f"a{i}", read=1000) for i in range(tokens.FEW_CALLS - 1)], "short.jsonl")
    enough = write(tmp_path, [typed(0)] + [said(1 + i, f"a{i}", read=1000) for i in range(tokens.FEW_CALLS)], "enough.jsonl")
    lines = tokens.report([("short", short), ("enough", enough)], days=14, now=NOW)
    text = "\n".join(lines)
    assert "== enough" in text and "== short" not in text
    assert f"1 with fewer than {tokens.FEW_CALLS} calls in the last 14 days not shown" in text


def test_a_record_that_is_not_here_is_said(tmp_path):
    text = "\n".join(tokens.report([("gone1234", None), ("lost5678", tmp_path / "nope.jsonl")],
                                   days=14, now=NOW))
    assert "no session here made" in text
    assert "2 whose record could not be read on this machine (gone1234, lost5678)" in text


def test_a_session_with_nothing_in_the_time_asked_is_said(tmp_path):
    path = write(tmp_path, session())
    text = "\n".join(tokens.report([("old", path)], days=14,
                                   now=(T0 + datetime.timedelta(days=30)).timestamp()))
    assert "1 with no call in the last 14 days" in text and "== old" not in text


def test_all_time_is_asked_with_zero_days(tmp_path):
    path = write(tmp_path, session() + [said(121 + i, f"z{i}", read=120_000) for i in range(10)])
    text = "\n".join(tokens.report([("old", path)], days=0,
                                   now=(T0 + datetime.timedelta(days=300)).timestamp()))
    assert "== old" in text


def test_a_session_with_no_compaction_and_no_search_says_so(tmp_path):
    path = write(tmp_path, [typed(0)] + [said(1 + i, f"a{i}", read=1000) for i in range(40)])
    text = "\n".join(tokens.report([("plain", path)], days=14, now=NOW))
    assert "compactions: none in this time" in text and "tool searches: none" in text


# ── the two commands ─────────────────────────────────────────────────────────

def test_the_session_one_is_in_is_shown_however_short(tmp_path):
    path = write(tmp_path, [typed(0), said(1, "a", read=1000, tools=["Bash"])])
    text = "\n".join(tokens.of_session("abcdef0123456789", lambda sid: path))
    assert "== abcdef01" in text and "1 calls · 1 prompts" in text
    assert "not shown" not in text


def test_before_the_first_reply_there_is_nothing_to_read():
    assert "no id yet" in tokens.of_session(None, lambda sid: 1 / 0)[0]


def test_a_session_whose_record_is_elsewhere_says_so():
    text = "\n".join(tokens.of_session("abcdef0123456789", lambda sid: None))
    assert "could not be read on this machine (abcdef01)" in text


def test_slash_tokens_prints_this_sessions_numbers(tmp_path, monkeypatch, capsys):
    import types

    from scivo_harness import sessions
    from scivo_harness.repl import LOCAL_COMMANDS, Repl

    assert "/tokens" in LOCAL_COMMANDS
    path = write(tmp_path, [typed(0), said(1, "a", read=1000, tools=["Bash"])])
    monkeypatch.setattr(sessions, "transcript_path",
                        lambda sid: path if sid == "abcdef0123456789" else None)
    assert Repl._local(types.SimpleNamespace(session_id="abcdef0123456789"), "/tokens") is True
    out = capsys.readouterr().out
    assert "== abcdef01" in out and "Bash" in out and SECRET not in out


def test_scivo_tokens_reads_every_session_of_the_project(tmp_path, monkeypatch, capsys):
    import types

    from scivo_harness import cli, sessions

    long = write(tmp_path, [typed(0)] + [said(1 + i, f"a{i}", read=1000) for i in range(40)], "long.jsonl")
    rows = [types.SimpleNamespace(session_id="aaaaaaaa-1"), types.SimpleNamespace(session_id="bbbbbbbb-2")]
    asked = {}

    def listed(root, limit=20):
        asked["limit"] = limit
        return rows

    monkeypatch.setattr(cli, "load", lambda: types.SimpleNamespace(root=tmp_path))
    monkeypatch.setattr(cli, "session_rows", listed)
    monkeypatch.setattr(sessions, "transcript_path",
                        lambda sid: long if sid.startswith("a") else None)
    monkeypatch.setattr(tokens.time, "time", lambda: NOW)
    monkeypatch.delenv("SCIVO_COMPACT_AT", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_AUTO_COMPACT_WINDOW", raising=False)
    assert cli.main(["tokens"]) == 0
    out = capsys.readouterr().out
    # Not the twenty most recent: all of them.
    assert asked["limit"] is None
    assert "== aaaaaaaa" in out and "could not be read on this machine (bbbbbbbb)" in out
    assert "300k window" in out
    # The default is fourteen days, and the flag changes it.
    monkeypatch.setattr(tokens.time, "time", lambda: NOW + 20 * 86400)
    assert cli.main(["tokens"]) == 0
    assert "== aaaaaaaa" not in capsys.readouterr().out
    assert cli.main(["tokens", "--days", "0"]) == 0
    assert "== aaaaaaaa" in capsys.readouterr().out


def test_scivo_tokens_says_when_there_is_no_session_here(tmp_path, monkeypatch, capsys):
    import types

    from scivo_harness import cli

    monkeypatch.setattr(cli, "load", lambda: types.SimpleNamespace(root=tmp_path))
    monkeypatch.setattr(cli, "session_rows", lambda root, limit=20: [])
    assert cli.main(["tokens"]) == 1
    assert "No sessions recorded" in capsys.readouterr().out


# ── cases each rule above is there for ───────────────────────────────────────

def test_a_search_written_with_a_stray_comma_names_only_tools(tmp_path):
    calls, _ = tokens.parse(write(tmp_path, [said(1, "a", tools=[("ToolSearch", "select:a,,b,")])]))
    assert calls[0]["asked"] == [["a", "b"]]


def test_only_a_compaction_is_a_compaction(tmp_path):
    rows = session()
    rows.insert(5, {"type": "system", "subtype": "informational", "timestamp": at(3)})
    calls, compacts = tokens.parse(write(tmp_path, rows))
    assert len(compacts) == 1


def test_a_small_call_written_whole_is_not_a_context_written_again(tmp_path):
    calls, compacts = tokens.parse(write(tmp_path, session() + [said(200, "tiny", w1h=5_000)]))
    rewritten = tokens.measure(calls, compacts)["rewritten"]
    assert rewritten["paused"][0] == 2 and rewritten["soon"][0] == 1


def test_a_keyword_search_is_a_search_that_names_no_tool(tmp_path):
    rows = session() + [said(200, "kw", read=1000, tools=[("ToolSearch", "notebook jupyter")])]
    calls, compacts = tokens.parse(write(tmp_path, rows))
    searches = tokens.measure(calls, compacts)["searches"]
    assert searches["n"] == 3 and searches["by_name"] == 2 and searches["named"] == 1.5


def test_the_session_one_is_in_is_shown_from_its_start_however_long_ago(tmp_path):
    long_ago = -60 * 24 * 200
    path = write(tmp_path, [typed(long_ago), said(long_ago + 1, "a", read=1000)])
    text = "\n".join(tokens.of_session("abcdef0123456789", lambda sid: path))
    assert "== abcdef01" in text


def test_what_subagents_used_is_said_apart_and_only_when_there_was_any(tmp_path):
    with_one = write(tmp_path, session() + [said(121 + i, f"z{i}", read=120_000) for i in range(10)])
    assert "subagents 0.0M more" in "\n".join(tokens.report([("s", with_one)], days=14, now=NOW))
    without = write(tmp_path, [typed(0)] + [said(1 + i, f"a{i}", read=1000) for i in range(40)], "n.jsonl")
    assert "subagents" not in "\n".join(tokens.report([("s", without)], days=14, now=NOW))
