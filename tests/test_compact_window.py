"""Where a session's conversation is summarised, and who decides.

Claude Code compacts a conversation when it nears a window — near 960k in
the sessions measured at first, near 365k later, by its own choice. Two
sessions' own calls, replayed under other windows (2026-12-12): against
400k, a 300k window used 12–13% less and compacted 1.6 times as often; 250k
16% less, 2.4 times as often; 200k no less than 250k, 4.5 times as often —
below 250k the summaries cost what the shorter context saves. 300k was the
default until 2026-12-20, when the owner chose 500k for fewer summaries:
replayed again that day, 500k used 13–14% more than 400k (29% more than
300k) and compacted less than half as often as 300k. A number that can be
changed.
"""
from __future__ import annotations

import pytest

from scivo_harness import compaction
from scivo_harness.compaction import DEFAULT, SETTING, VAR, for_session, parse
from scivo_harness.providers import Provider, ProviderError, prepare


@pytest.fixture(autouse=True)
def _a_shell_that_says_nothing(monkeypatch):
    # Set first, so that what a test writes itself is undone afterwards too.
    for name in (SETTING, VAR):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


# ── the number ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, tokens", [
    ("300000", 300_000), ("300k", 300_000), ("250K", 250_000), ("1m", 1_000_000),
    ("0.5M", 500_000), ("262,144", 262_144), (" 400k ", 400_000), ("100000", 100_000),
])
def test_a_window_is_read_as_tokens(text, tokens):
    assert parse(text) == tokens


@pytest.mark.parametrize("text", ["off", "OFF", "auto", "default"])
def test_off_hands_the_choice_back_to_claude_code(text):
    assert parse(text) is None


def test_a_bare_small_number_is_refused_not_guessed():
    """`/autocompact 200` means 200,000 in Claude Code and the variable's
    `200` means 200 tokens. Neither reading is taken here."""
    with pytest.raises(ValueError) as said:
        parse("200")
    assert "200k" in str(said.value) and "100,000" in str(said.value)


def test_the_hint_is_only_offered_where_it_is_what_was_meant():
    for text in ("0", "99k"):
        with pytest.raises(ValueError) as said:
            parse(text)
        assert "meant" not in str(said.value)


@pytest.mark.parametrize("text", ["99999", "99k", "abc", "", "k", "-300k", "3e5", "0"])
def test_what_is_not_a_window_is_refused(text):
    with pytest.raises(ValueError):
        parse(text)


# ── who decides ──────────────────────────────────────────────────────────────

def test_a_session_on_anthropic_gets_the_default_and_nothing_is_said():
    env, note = for_session(False, {})
    assert env == {VAR: str(DEFAULT)} and DEFAULT == 500_000
    # A line on every start is a line nobody reads.
    assert note is None


def test_the_value_is_a_plain_number():
    """A suffix (`300k`) is read only from CLI 2.1.304; the bundled CLI can
    be older, and an unreadable value is IGNORED there, with a warning."""
    env, _ = for_session(False, {SETTING: "250k"})
    assert env[VAR] == "250000" and env[VAR].isdigit()


def test_the_setting_changes_it_and_says_so():
    env, note = for_session(False, {SETTING: "250k"})
    assert env == {VAR: "250000"}
    assert "250k" in note and SETTING in note


def test_the_setting_outranks_a_variable_already_in_the_shell():
    env, note = for_session(False, {SETTING: "1m", VAR: "500000"})
    assert env == {VAR: "1000000"}
    assert "1M" in note


def test_off_sets_nothing_and_says_whose_choice_it_now_is():
    env, note = for_session(False, {SETTING: "off"})
    assert env == {}
    assert "Claude Code" in note


def test_off_names_the_window_that_then_applies():
    _, note = for_session(False, {SETTING: "off", VAR: "500000"})
    assert "500000" in note
    assert "500000" not in for_session(False, {SETTING: "off"})[1]


def test_a_window_the_user_exported_themselves_stands():
    env, note = for_session(False, {VAR: "500000"})
    assert env == {}
    assert VAR in note and "500000" in note


def test_a_blank_variable_is_not_a_choice():
    assert for_session(False, {VAR: "  ", SETTING: ""}) == ({VAR: str(DEFAULT)}, None)
    assert for_session(False, {SETTING: "   "}) == ({VAR: str(DEFAULT)}, None)


def test_a_local_server_keeps_the_window_it_reported():
    """Its window comes from the server's own /props; 300k there would be
    a number about another model."""
    assert for_session(True, {}) == ({}, None)


def test_a_setting_that_is_not_applied_is_said_not_dropped():
    env, note = for_session(True, {SETTING: "250k"})
    assert env == {}
    assert SETTING in note and "not applied" in note and "providers.toml" in note


def test_a_setting_nobody_can_read_stops_the_start():
    with pytest.raises(ValueError):
        for_session(False, {SETTING: "200"})


# ── where it reaches the CLI ─────────────────────────────────────────────────

def test_the_environment_claude_code_starts_with_carries_it():
    endpoint = prepare(Provider(name="anthropic"))
    assert endpoint.env[VAR] == "500000"
    assert endpoint.note is None


def test_the_setting_reaches_it_and_the_start_says_so(monkeypatch):
    monkeypatch.setenv(SETTING, "250k")
    endpoint = prepare(Provider(name="anthropic"))
    assert endpoint.env[VAR] == "250000"
    assert "250k" in endpoint.note


def test_a_provider_table_that_names_a_window_keeps_it():
    endpoint = prepare(Provider(name="bedrock", env={VAR: "600000"}))
    assert endpoint.env[VAR] == "600000"
    assert "600000" in endpoint.note


def test_the_table_is_what_the_cli_gets_so_it_is_what_is_reported(monkeypatch):
    """The provider's table is laid over the shell when the CLI starts."""
    monkeypatch.setenv(VAR, "500000")
    endpoint = prepare(Provider(name="bedrock", env={VAR: "600000"}))
    assert "600000" in endpoint.note and "500000" not in endpoint.note


def test_a_note_about_the_shell_is_not_lost_behind_this_one(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://somewhere")
    monkeypatch.setenv(SETTING, "250k")
    note = prepare(Provider(name="anthropic")).note
    assert "IGNORED" in note and "250k" in note


def test_a_bad_setting_is_an_error_a_person_can_read(monkeypatch):
    monkeypatch.setenv(SETTING, "200")
    with pytest.raises(ProviderError) as said:
        prepare(Provider(name="anthropic"))
    assert SETTING in str(said.value) and "200k" in str(said.value)


def test_a_server_of_its_own_is_left_alone(monkeypatch):
    from scivo_harness import providers
    from scivo_harness.providers import Endpoint

    monkeypatch.setenv(SETTING, "250k")
    monkeypatch.setattr(providers, "_connect",
                        lambda provider, timeout, api_billing: Endpoint(
                            {"ANTHROPIC_BASE_URL": "http://x"}, note="reordering"))
    endpoint = prepare(Provider(name="local", base_url="http://x", auth_token="t"))
    assert VAR not in endpoint.env
    assert endpoint.note.startswith("reordering") and "not applied" in endpoint.note


# ── the flag ─────────────────────────────────────────────────────────────────

def test_the_flag_is_the_setting(monkeypatch):
    from scivo_harness import cli

    args = cli._parser().parse_args(["--compact-at", "250k"])
    cli._compact_setting(args)
    import os
    assert os.environ[SETTING] == "250k"


def test_the_command_line_applies_it_before_anything_starts(capsys):
    from scivo_harness import cli

    assert cli.main(["--compact-at", "250k", "providers", "--show-example"]) == 0
    import os
    assert os.environ[SETTING] == "250k"


def test_without_the_flag_the_shell_is_left_as_it_was(monkeypatch):
    from scivo_harness import cli

    monkeypatch.setenv(SETTING, "400k")
    cli._compact_setting(cli._parser().parse_args([]))
    import os
    assert os.environ[SETTING] == "400k"


def test_a_flag_nobody_can_read_is_refused_at_the_command_line(capsys):
    from scivo_harness import cli

    with pytest.raises(SystemExit):
        cli._parser().parse_args(["--compact-at", "200"])
    assert "200k" in capsys.readouterr().err


def test_how_a_window_is_written_back():
    assert compaction.short(300_000) == "300k"
    assert compaction.short(1_000_000) == "1M"
    assert compaction.short(262_144) == "262,144"


# ── what a report says is in force ───────────────────────────────────────────

def test_a_report_names_the_window_a_new_session_would_get():
    assert "500k window" in compaction.in_force({})
    assert "250k window" in compaction.in_force({SETTING: "250k"})
    assert "700k window" in compaction.in_force({VAR: "700000"})
    assert "1M window" in compaction.in_force({SETTING: "1m", VAR: "700000"})


def test_it_says_when_the_choice_is_claude_codes():
    said = compaction.in_force({SETTING: "off"})
    assert "left to Claude Code" in said and "off" in said
    # Off, and a window of the person's own: that window is what applies.
    assert "500k window" in compaction.in_force({SETTING: "off", VAR: "500000"})


def test_a_value_only_claude_code_reads_is_shown_as_written():
    assert "400k window" in compaction.in_force({VAR: "400k"})


def test_a_setting_nobody_can_read_is_said_in_the_report_too():
    said = compaction.in_force({SETTING: "200"})
    assert "cannot be read" in said and "200k" in said
