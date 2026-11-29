"""A model that is not Anthropic's is not sent to Anthropic.

2026-11-29, on the screen of a session that had just been pointed at a local
server:

    [claude-code:unrecognized_model] {"model":"gpu8192","query_source":"sdk"}
    ! stop_sequence: There's an issue with the selected model (gpu8192). …
    (1 turns · claude.ai · on your plan)
    context 5%  (46,780 of 1,000,000 tokens)

`gpu8192` is the name of an entry in that project's providers.toml. The footer
is the harness's own account of where the turn went: claude.ai, a million
tokens of window. So the session held a provider with no endpoint and a model
that only a local server answers to, started the turn, and left Claude Code to
say — thirteen seconds later, in words that name neither the file nor the
missing line — that there was an issue with the model.

Not established: which of the two ways below that session got there. The file
is on a machine this was not written on.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from scivo_harness import providers as P
from scivo_harness.providers import Provider, ProviderError
from scivo_harness.repl import ANSI, Repl

ANTHROPIC = Provider(name="anthropic")
NO_URL = Provider(name="gpu8192", model="gpu8192", source="/proj/.scivo/providers.toml")
LOCAL = Provider(name="gpu8192", base_url="http://127.0.0.1:8192", model="gpu8192")


# ── the judgement ───────────────────────────────────────────────────────────

def test_an_entry_with_no_base_url_and_a_local_model_goes_nowhere_it_can_be_answered():
    why = P.misrouted(NO_URL, "gpu8192")
    assert why and "no `base_url`" in why
    assert "gpu8192" in why and "/proj/.scivo/providers.toml" in why     # which entry, in which file
    assert "Anthropic" in why


def test_the_same_entry_with_its_base_url_is_fine():
    assert P.misrouted(LOCAL, "gpu8192") is None
    assert P.misrouted(LOCAL, "anything-the-server-calls-it") is None


@pytest.mark.parametrize("model", [
    "claude-opus-5-5", "claude-fable-5-2", "opus", "sonnet", "haiku", "fable", "opus-5",
    "opus[1m]", "sonnet[1m]", "claude-opus-5-5[1m]", "opusplan", "default",
    "us.anthropic.claude-opus-5-5-v1:0", "anthropic.claude-sonnet-5-5",
])
def test_claudes_own_models_and_aliases_pass_on_the_builtin_provider(model):
    assert P.misrouted(ANTHROPIC, model) is None
    # …and on a preset that only names one: `[fast] model = "haiku"`.
    assert P.misrouted(Provider(name="fast", model=model, source="x"), model) is None


def test_a_provider_name_given_as_a_model_is_named_as_that(monkeypatch):
    monkeypatch.setattr(P, "load_all", lambda: {"anthropic": ANTHROPIC, "gpu8192": LOCAL})
    why = P.misrouted(ANTHROPIC, "gpu8192")
    assert why and "is a provider" in why
    assert "--provider gpu8192" in why and "/model gpu8192" in why


def test_an_unknown_name_on_the_builtin_provider_is_not_judged(monkeypatch):
    # It may be an id this file has not heard of. Refusing a session over a
    # guess is worse than the late error this exists to replace.
    monkeypatch.setattr(P, "load_all", lambda: {"anthropic": ANTHROPIC})
    assert P.misrouted(ANTHROPIC, "something-new-2027") is None


def test_an_entry_that_routes_through_its_own_env_table_is_left_alone():
    bedrock = Provider(name="bedrock", model="arn:aws:bedrock:eu:1:inference-profile/x",
                       env={"CLAUDE_CODE_USE_BEDROCK": "1"}, source="x")
    assert P.misrouted(bedrock, bedrock.model) is None
    gateway = Provider(name="gw", model="qwen", env={"ANTHROPIC_BASE_URL": "http://gw"}, source="x")
    assert P.misrouted(gateway, "qwen") is None


def test_with_api_billing_the_shell_decides_where_it_goes_so_nothing_is_judged(monkeypatch):
    monkeypatch.setattr(P, "load_all", lambda: {"anthropic": ANTHROPIC, "gpu8192": LOCAL})
    assert P.misrouted(ANTHROPIC, "gpu8192", api_billing=True) is None
    assert P.misrouted(NO_URL, "gpu8192", api_billing=True) is None


def test_no_model_is_nothing_to_judge():
    assert P.misrouted(NO_URL, None) is None


# ── at the start of a session ───────────────────────────────────────────────

def test_a_session_does_not_start_on_it(tmp_path, monkeypatch):
    from scivo_harness import session as S
    from scivo_harness.config import ScivoConfig

    async def never(*a, **k):
        raise AssertionError("the session went on to start")
    monkeypatch.setattr(S, "survey", never)
    with pytest.raises(ProviderError, match="no `base_url`"):
        asyncio.run(S.build(ScivoConfig(root=tmp_path, command="x"), provider=NO_URL))
    monkeypatch.setattr(P, "load_all", lambda: {"anthropic": ANTHROPIC, "gpu8192": LOCAL})
    with pytest.raises(ProviderError, match="is a provider"):
        asyncio.run(S.build(ScivoConfig(root=tmp_path, command="x"), provider=ANTHROPIC, model="gpu8192"))


def test_with_api_billing_the_session_goes_on_to_start(tmp_path, monkeypatch):
    from scivo_harness import session as S
    from scivo_harness.config import ScivoConfig

    class Started(Exception):
        pass

    async def started(*a, **k):
        raise Started
    monkeypatch.setattr(S, "survey", started)
    with pytest.raises(Started):
        asyncio.run(S.build(ScivoConfig(root=tmp_path, command="x"), provider=NO_URL, api_billing=True))


# ── at /model ───────────────────────────────────────────────────────────────

def _stub():
    said: list[str] = []
    swapped: list = []

    async def swap(options):
        swapped.append(options)

    stub = types.SimpleNamespace(
        session=types.SimpleNamespace(model="claude-opus-5-5", provider=ANTHROPIC),
        client=types.SimpleNamespace(), control=None, session_id=None, said=said, swapped=swapped)
    stub._say = said.append
    stub._swap_client = swap
    stub._model_rows = Repl._model_rows.__get__(stub)
    return stub


def test_the_switch_is_refused_before_anything_is_swapped(monkeypatch):
    monkeypatch.setattr(P, "load_all", lambda: {"anthropic": ANTHROPIC, "gpu8192": NO_URL})
    stub = _stub()
    asyncio.run(Repl._model(stub, "gpu8192"))
    screen = ANSI.sub("", "\n".join(stub.said))
    assert "no `base_url`" in screen and "/proj/.scivo/providers.toml" in screen
    assert "still on anthropic (claude-opus-5-5)" in screen
    assert stub.swapped == []
    assert stub.session.model == "claude-opus-5-5" and stub.session.provider is ANTHROPIC


# ── where entries are read ──────────────────────────────────────────────────

def test_the_listing_marks_an_entry_that_cannot_work(tmp_path, monkeypatch, capsys):
    from scivo_harness import cli
    # The slip this is most likely to be: the address written after the
    # entry's own `env` heading, where TOML gives it to that table.
    toml = tmp_path / "providers.toml"
    toml.write_text('[gpu8192]\nmodel = "gpu8192"\n[gpu8192.env]\nFOO = "1"\nbase_url = "http://127.0.0.1:8192"\n'
                    '[gpu8191]\nmodel = "gpu8191"\nbase_url = "http://127.0.0.1:8191"\n')
    monkeypatch.setenv("SCIVO_PROVIDERS", str(toml))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["providers"]) == 0
    screen = ANSI.sub("", capsys.readouterr().out)
    lines = screen.splitlines()
    marked = [l for l in lines if l.strip().startswith("!")]
    assert len(marked) == 1 and "provider 'gpu8192'" in marked[0] and "no `base_url`" in marked[0]
    assert "belongs to that table" in marked[0]


def test_doctor_says_it_for_the_provider_in_use(tmp_path, monkeypatch, capsys):
    from scivo_harness import cli
    toml = tmp_path / "providers.toml"
    toml.write_text('[gpu8192]\nmodel = "gpu8192"\n')
    monkeypatch.setenv("SCIVO_PROVIDERS", str(toml))
    (tmp_path / ".mcp.json").write_text('{"mcpServers": {"scivo": {"command": "x", "env": {"CO_SCIENTIST_PROJECT_ID": "p"}}}}')
    monkeypatch.chdir(tmp_path)
    # Doctor goes on to ask the Claude CLI about the login; the lines this is
    # about are printed before that, and the test has no CLI.
    class Reached(Exception):
        pass

    def stop():
        raise Reached
    monkeypatch.setattr(cli, "_login_state", stop)
    with pytest.raises(Reached):
        cli.main(["--provider", "gpu8192", "doctor"])
    screen = ANSI.sub("", capsys.readouterr().out)
    assert "provider    gpu8192 → api.anthropic.com" in screen
    assert "model       provider 'gpu8192'" in screen and "no `base_url`" in screen
