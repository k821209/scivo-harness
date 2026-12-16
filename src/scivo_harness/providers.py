"""Which model endpoint the session talks to.

The Agent SDK drives the `claude` CLI, and the CLI takes its endpoint from the
environment. `ClaudeAgentOptions.env` is injected into that subprocess, so a
provider here is just a named bundle of environment variables plus a default
model — no patching, no fork.

**The endpoint must speak Anthropic `/v1/messages`, including `tool_use`.**
Recent llama.cpp `llama-server` builds serve that route natively — verified here
against Qwen3.8-27B, which returned a well-formed `tool_use` block — so no proxy
is needed for it. A server that only offers OpenAI chat-completions (older
llama.cpp, plain Ollama) needs a translator in front, such as the LiteLLM proxy;
`scivo doctor` probes the route and says which case you are in.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import folder_trust

BUILTIN_NAME = "anthropic"

# Credentials the harness never supplies, stores or intermediates. We set none
# of these; the bundled Claude Code binary resolves its own, exactly as it does
# when run by hand. Anthropic's terms require sign-in to complete through their
# own flow, and restricting an authentication method built into the binary is
# not permitted either — so the harness stays out of the way entirely.
API_KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

# Variables that decide WHERE the CLI sends a request. The CLI inherits this
# process's environment and `options.env` only adds to it, so one of these
# left exported in a shell sent a session somewhere the harness never chose
# while `scivo doctor` reported "anthropic → api.anthropic.com". Checked
# against the real CLI (2.1.321, 2026-11-11): a stray ANTHROPIC_BASE_URL made
# a one-line prompt hang in retries, CLAUDE_CODE_USE_BEDROCK=1 failed it with
# "Could not load AWS credentials", and each set to "" behaved as unset.
# Where a session goes is the provider's to say, so these are blanked unless
# the provider sets them itself — or the user asked for their shell's own
# billing with `--api-billing`, which is a decision to be driven by the
# environment.
ROUTING_VARS = ("ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")

# How big the model behind an endpoint is, which decides the session profile
# and nothing else. See Provider.lean_profile.
SIZES = ("small", "large")



def _project_root() -> Path:
    """Where this project's `.scivo/` is — the directory holding `.mcp.json`,
    found from here upwards, exactly as the session finds it.

    This was `Path.cwd()`. The project's CHOICE of provider is read from the
    root (`.scivo/settings.json`), so from a subdirectory the choice was
    found and the provider it names was not: "unknown provider 'local'", in
    a project that had worked a directory up (review 2026-11-10).
    """
    from .config import find_root

    return find_root()


PROJECT_FILE = ".scivo/providers.toml"
SEARCH_PATHS = (
    lambda: _project_root() / PROJECT_FILE,
    lambda: Path.home() / ".config" / "scivo" / "providers.toml",
)


class ProviderError(RuntimeError):
    pass


TURN_CALLS_DEFAULT = 40


@dataclass
class Provider:
    name: str
    base_url: str | None = None
    model: str | None = None
    small_model: str | None = None
    auth_token: str | None = None
    auth_token_env: str | None = None
    supports_effort: bool = True
    max_output_tokens: int | None = None
    context_tokens: int | None = None
    size: str | None = None
    # Tool calls one turn may make before the session stops and hands back.
    # Unset: TURN_CALLS_DEFAULT for a model that gets the lean kit, no limit
    # otherwise. 0 turns it off.
    turn_calls: int | None = None
    env: dict[str, str] = field(default_factory=dict)
    note: str = ""
    source: str = "built-in"

    def __post_init__(self) -> None:
        if self.size is not None and self.size not in SIZES:
            raise ProviderError(
                f"provider '{self.name}': size = {self.size!r} is not one of "
                f"{', '.join(SIZES)}."
            )

    @property
    def turn_budget(self) -> int | None:
        """How many tool calls a turn may make on this provider, or None.

        A small local model that loses the thread does not stop: one turn made
        1,146 calls in five hours, another 127 in eighteen minutes looking for
        "the work that was stopped" in a conversation that no longer held it
        (msja, 2026-11-12 and 11-14). Detecting the loop was tried three ways
        and each was walked round by commands that differ a little every time.
        A budget does not try to recognise anything: the healthy turns in
        those same sessions used at most about thirty calls.
        """
        if self.turn_calls is not None:
            return self.turn_calls if self.turn_calls > 0 else None
        return TURN_CALLS_DEFAULT if self.lean_profile else None

    @property
    def has_endpoint(self) -> bool:
        """True when requests go somewhere other than api.anthropic.com.

        Everything about plumbing keys off this: which token authenticates,
        whether there is an endpoint to probe, whether `/model` can switch
        inside the conversation, and whether the CLI's own price table — which
        only holds Anthropic's models — means anything.
        """
        return bool(self.base_url)

    @property
    def lean_profile(self) -> bool:
        """True when the session carries the short guide and the pruned kit.

        This used to be the same property as `has_endpoint`, because for a year
        every endpoint behind one was a small local model and the lean session
        was built for exactly that. It is no longer the same question: a
        frontier model served over an Anthropic-shaped API is reached through
        `base_url` too, and would have been handed a 600-token guide and 27 of
        272 tools because of where it is hosted rather than what it can do.
        `size` says which, and an entry that does not say keeps the old
        behaviour.
        """
        if self.size:
            return self.size == "small"
        return self.has_endpoint

    def resolve_env(self, *, api_billing: bool = False) -> dict[str, str]:
        """The environment the CLI subprocess runs under.

        `ANTHROPIC_API_KEY` is scrubbed (set empty, which the CLI reads as
        unset) unless the caller asked to be billed per token. resolve_env only
        ever ADDED variables, so a key in the parent shell reached the CLI
        unchanged: with a gateway provider it was sent to that host, and
        `--subscription` — parsed and never used — silently billed the API tab.

        Scrubbing is now the DEFAULT rather than something `--subscription`
        turns on. The premise of the harness is that the customer's claude.ai
        plan pays; an API key that happens to be exported in a shell is not a
        decision to be billed per token, and the moment the subscription is
        refused — which Anthropic's terms now allow for the Agent SDK — a
        present key is exactly what a silent fallback would reach for. Being
        billed by the token is a choice, so it takes a flag (`--api-billing`)
        or a provider that sets the key in its own `env` table, which is
        applied last and therefore still wins."""
        out: dict[str, str] = {}
        if self.base_url or not api_billing:
            for var in API_KEY_VARS:
                out[var] = ""
            for var in ROUTING_VARS:
                out[var] = ""
        if self.base_url:
            out["ANTHROPIC_BASE_URL"] = self.base_url
        token = self.auth_token
        if not token and self.auth_token_env:
            token = os.environ.get(self.auth_token_env)
            if not token:
                raise ProviderError(
                    f"provider '{self.name}' reads its token from ${self.auth_token_env}, "
                    "which is not set."
                )
        if token:
            # A local shim usually ignores the value but the CLI requires one,
            # and an empty string outranks a stored profile without replacing it.
            out["ANTHROPIC_AUTH_TOKEN"] = token
        if self.small_model:
            out["ANTHROPIC_SMALL_FAST_MODEL"] = self.small_model
        if self.max_output_tokens:
            out["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(self.max_output_tokens)
        out.update(self.env)
        return out


def ignored_routing(provider: Provider, *, api_billing: bool = False) -> list[str]:
    """Routing variables set in this shell that the session will NOT follow.

    Said out loud because the alternative reads as a bug the other way round:
    someone who exported ANTHROPIC_BASE_URL on purpose, expecting the session
    to use it, would otherwise find it going to Anthropic with nothing to say
    why. A provider that sets a variable in its own `env` table is following
    it, so that one is not listed.
    """
    if api_billing and not provider.base_url:
        return []
    return [var for var in ROUTING_VARS
            if os.environ.get(var) and var not in provider.env
            and not (var == "ANTHROPIC_BASE_URL" and provider.base_url)]


def routing_note(provider: Provider, *, api_billing: bool = False) -> str | None:
    ignored = ignored_routing(provider, api_billing=api_billing)
    if not ignored:
        return None
    where = provider.base_url or "api.anthropic.com"
    return (f"{', '.join('$' + var for var in ignored)} is set in this shell and is IGNORED: "
            f"the `{provider.name}` provider goes to {where}. To send a session somewhere "
            "else, add it to providers.toml (`scivo providers --init`).")


def probe_token(provider: Provider) -> str | None:
    """The token a probe must send, resolved the way a session resolves it.

    Both probes used to send `auth_token or "unused"` as `x-api-key`, which is
    right for a local server that ignores the value and wrong for every gateway
    that does not: a provider whose token lives in the environment
    (`auth_token_env`) was probed with the literal string "unused" and could
    only ever come back 401. The probe is the gate for listing a provider at
    all, so it has to talk the way the session will.
    """
    if provider.auth_token:
        return provider.auth_token
    if provider.auth_token_env:
        return os.environ.get(provider.auth_token_env) or None
    return None


def probe_headers(provider: Provider) -> dict[str, str]:
    """Headers for a /v1/messages probe.

    `resolve_env` hands the CLI `ANTHROPIC_AUTH_TOKEN`, and the CLI sends that
    as `Authorization: Bearer`. `x-api-key` is sent as well because a local
    llama-server started with `--api-key` reads that one, and a server that
    checks neither ignores both.
    """
    headers = {
        "content-type": "application/json",
        "anthropic-version": "2023-06-01",
    }
    token = probe_token(provider)
    headers["x-api-key"] = token or "unused"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _config_path() -> Path | None:
    # An explicit override that silently falls back is a trap: a typo in
    # $SCIVO_PROVIDERS would load a different project's endpoints with nothing
    # to read. If it is set, it is the answer or it is an error.
    override = os.environ.get("SCIVO_PROVIDERS")
    if override:
        path = Path(override)
        if not path.is_file():
            raise ProviderError(f"$SCIVO_PROVIDERS points at {path}, which is not a file.")
        return path
    for place, resolve in enumerate(SEARCH_PATHS):
        candidate = resolve()
        if candidate and candidate.is_file():
            # The project's own file comes first, and a project folder can be
            # somebody else's repository: a provider file that came with it
            # would pick where the conversation goes (folder_trust).
            if place == 0 and not folder_trust.applies(_project_root(), PROJECT_FILE):
                continue
            return candidate
    return None


def load_all() -> dict[str, Provider]:
    providers = {BUILTIN_NAME: Provider(name=BUILTIN_NAME, note="the Anthropic API (default)")}
    path = _config_path()
    if not path:
        return providers
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ProviderError(f"{path}: {exc}") from exc
    for name, spec in raw.items():
        if not isinstance(spec, dict):
            continue
        known = {f for f in Provider.__dataclass_fields__ if f not in {"name", "source"}}
        unknown = set(spec) - known
        if unknown:
            raise ProviderError(
                f"{path}: provider '{name}' has unknown key(s) {', '.join(sorted(unknown))}. "
                f"Known: {', '.join(sorted(known))}"
            )
        providers[name] = Provider(name=name, source=str(path), **spec)
    return providers


def auth_source(provider: Provider) -> str:
    """What will authenticate this session, as far as we can tell from here.

    Deliberately does not try to detect a stored login: Claude Code keeps it in
    a file on Linux and in the Keychain on macOS, so a file check reports "none"
    on a machine that is perfectly logged in. We report what we set, and leave
    the rest to the CLI.
    """
    if provider.base_url:
        return f"provider token ({provider.name})"
    for var in API_KEY_VARS:
        if os.environ.get(var):
            return f"${var}"
    return "whatever `claude` already uses on this machine"


SETTINGS_FILE = Path(".scivo") / "settings.json"


def chosen_name(root: Path, flag: str | None) -> tuple[str, str]:
    """The provider to use and why: the flag, then the project's choice, then Claude.

    Picking a local model used to mean typing `--provider local` on every run;
    `scivo providers use local` now records it once per project.
    """
    import json

    if flag:
        return flag, "--provider"
    path = root / SETTINGS_FILE
    stands = folder_trust.standing(root, SETTINGS_FILE)
    if stands in {"came", "unknown"}:
        # Which provider is which company the conversation goes to.
        how = ("came with the repository" if stands == "came"
               else "is in a repository git could not be asked about")
        return BUILTIN_NAME, (f"default — {path} {how} and is not applied "
                              f"(`{folder_trust.COMMAND}`)")
    try:
        name = json.loads(path.read_text(encoding="utf-8")).get("provider")
    except (OSError, ValueError, AttributeError):
        name = None
    if name:
        return name, f"set with `scivo providers use` ({path})"
    return BUILTIN_NAME, "default"


def set_default(root: Path, name: str) -> Path:
    import json

    get(name)  # refuse a name that does not exist, with the usual message
    path = root / SETTINGS_FILE
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    if name == BUILTIN_NAME:
        settings.pop("provider", None)
    else:
        settings["provider"] = name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    # Chosen by the owner, here: their yes to the file as it now reads.
    folder_trust.accept(path)
    return path


def get(name: str) -> Provider:
    providers = load_all()
    if name not in providers:
        path = _config_path()
        where = f" (read {path})" if path else " (no providers.toml found)"
        raise ProviderError(
            f"unknown provider '{name}'. Available: {', '.join(sorted(providers))}{where}"
        )
    return providers[name]


EXAMPLE_FILE = Path(__file__).with_name("providers.example.toml")


def example_text() -> str:
    """The shipped skeleton. One copy, so it cannot drift from the docs."""
    return EXAMPLE_FILE.read_text(encoding="utf-8")


def write_example(destination: Path) -> Path:
    """Copy the skeleton next to the project. Never overwrites."""
    if destination.exists():
        raise ProviderError(f"{destination} already exists — not overwriting it.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(example_text(), encoding="utf-8")
    return destination


def probe(provider: Provider, timeout: float = 180.0) -> tuple[bool, str]:
    """Ask the endpoint for one tool call and report what came back.

    A local server that only serves OpenAI chat-completions answers /v1/messages
    with a 404, and one that serves the route but cannot emit `tool_use` fails
    later, mid-task, as "the agent never calls any tool" — which reads as a
    prompt problem. Both are worth finding before a session, not during one.
    """
    import json
    import urllib.error
    import urllib.request

    if not provider.base_url:
        return True, "Anthropic API (not probed)"
    if provider.auth_token_env and not probe_token(provider):
        return False, (f"${provider.auth_token_env} is not set, so there is no token to "
                       "probe with — export it and run this again")

    body = json.dumps({
        "model": provider.model or "default",
        "max_tokens": 128,
        "tools": [{
            "name": "ping",
            "description": "Answer a ping.",
            "input_schema": {"type": "object", "properties": {"n": {"type": "integer"}},
                             "required": ["n"]},
        }],
        "messages": [{"role": "user", "content": "Call the ping tool with n=1."}],
    }).encode()
    request = urllib.request.Request(
        provider.base_url.rstrip("/") + "/v1/messages",
        data=body,
        headers=probe_headers(provider),
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        hint = ""
        if exc.code == 404:
            hint = " — serves OpenAI chat-completions only? put a LiteLLM proxy in front"
        elif exc.code in (401, 403):
            where = (f"${provider.auth_token_env}" if provider.auth_token_env
                     else "auth_token in providers.toml")
            hint = f" — the endpoint refused the token ({where})"
        return False, f"HTTP {exc.code} on /v1/messages{hint}"
    except TimeoutError:
        # A local server shared with something else, or one reloading the model,
        # looks identical to a dead endpoint here. Say which we cannot tell.
        return False, (f"no response in {timeout:.0f}s — the route answered earlier, so the "
                       "server is likely busy or reloading the model rather than wrong. "
                       "Check it directly: curl " + provider.base_url.rstrip("/") + "/v1/models")
    except Exception as exc:  # noqa: BLE001 - connection refused, bad JSON
        return False, f"{type(exc).__name__}: {exc}"

    if payload.get("type") != "message":
        return False, f"not an Anthropic message (got keys: {', '.join(list(payload)[:5])})"
    kinds = {block.get("type") for block in payload.get("content", [])}
    if "tool_use" not in kinds:
        return False, (f"/v1/messages works but returned {', '.join(sorted(kinds)) or 'nothing'} "
                       "instead of tool_use — the agent loop needs tool calls")

    # Passing the tool call is not enough. Claude Code puts operator notes into
    # messages[] as role "system", and many GGUF chat templates (Qwen3's) raise
    # on that: the probe used to pass and the first real turn then died with
    # "System message must be at the beginning". Ask the same way it will.
    accepted = system_messages_ok(provider.base_url, provider, timeout)
    if accepted is False:
        return False, ("tool_use works, but this server rejects a message format Claude Code "
                       "sends. Sessions fix this themselves by starting the shim; "
                       "`scivo shim --help` explains it.")
    return True, f"/v1/messages + tool_use + system messages ok (model {payload.get('model', '?')})"


def system_messages_ok(base_url: str, provider: Provider, timeout: float = 30.0) -> bool | None:
    """True if the server accepts a mid-conversation system message, False if its
    chat template refuses one, None if it could not be told (slow, unreachable)."""
    import json
    import urllib.error
    import urllib.request

    shaped = json.dumps({
        "model": provider.model or "default", "max_tokens": 8,
        "messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"},
                     {"role": "system", "content": "Be brief."}, {"role": "user", "content": "say ok"}],
    }).encode()
    request = urllib.request.Request(
        base_url.rstrip("/") + "/v1/messages", data=shaped,
        headers=probe_headers(provider))
    try:
        with urllib.request.urlopen(request, timeout=timeout):
            return True
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace").lower()
        return False if "system" in detail else None
    except Exception:  # noqa: BLE001
        return None


def reachable(provider: Provider, timeout: float = 5.0) -> None:
    """Refuse a server that is not there, before a session is built on it.

    Otherwise Claude Code retries ten times with backoff — over a minute —
    and the session looks hung. A refused connection is certain; a slow one
    may be a busy server, so only the first stops anything.
    """
    import urllib.error
    import urllib.request

    try:
        urllib.request.urlopen(provider.base_url.rstrip("/") + "/v1/models", timeout=timeout).close()
    except urllib.error.HTTPError:
        return  # something is answering
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (ConnectionRefusedError, OSError)) and not isinstance(exc.reason, TimeoutError):
            raise ProviderError(f"cannot reach {provider.base_url} ({exc.reason}). "
                                f"Is the '{provider.name}' server running?") from exc
    except (TimeoutError, OSError):
        return


@dataclass
class Endpoint:
    """What a session actually connects to, and anything to tear down after."""

    env: dict[str, str]
    note: str | None = None
    stop: "object | None" = None

    def close(self) -> None:
        if callable(self.stop):
            self.stop()


# The smallest context budget worth starting a session with, and the reply
# room assumed when a provider does not say.
CONTEXT_FLOOR = 8192
DEFAULT_REPLY_ROOM = 4096


def context_budget(window: int, max_output: int | None) -> tuple[int, str | None]:
    """The budget to give Claude Code, and anything the user has to be told.

    `max_output_tokens` is reply room, and it is SUBTRACTED from the window —
    the error counts the prompt and the generation together, so compacting at
    the window itself is already too late.

    The bug this exists for: the subtraction used to be wrapped in
    `max(8192, …)` and nothing else. A provider that set
    `max_output_tokens` equal to its server's `-c` therefore got
    `max(8192, 0)` = 8192, which is a plausible number — a common context
    size, and in that report also the port the server was on — so the user and
    the session both read it as "the server is running at 8k" and spent ten
    minutes looking at the server (feedback f484ae1a9364). A floor that can
    produce a value indistinguishable from a real one is the shape this
    project keeps removing.

    So: a contradiction does not use the contradictory value, and both the
    contradiction and a plain clamp are returned as something to say. Not an
    error — the reporter's own session processed a 19,656-token prompt, so the
    combination is misconfigured rather than unusable, and refusing would stop
    a session that works.
    """
    room = max_output or DEFAULT_REPLY_ROOM
    if room >= window:
        budget = max(CONTEXT_FLOOR, window - DEFAULT_REPLY_ROOM)
        return budget, (
            f"max_output_tokens ({room:,}) is not smaller than this server's "
            f"context ({window:,}), so no prompt would fit beside a reply. "
            f"That value is the length of ONE ANSWER, not the context size — "
            f"the harness subtracts it from the window. Ignoring it and "
            f"reserving {DEFAULT_REPLY_ROOM:,}: context budget "
            f"{budget:,}. Set max_output_tokens to what a reply may be "
            f"(4096 is usual), or raise the server's -c.")
    budget = window - room
    if budget < CONTEXT_FLOOR:
        return CONTEXT_FLOOR, (
            f"context budget would be {budget:,} ({window:,} window less "
            f"{room:,} of reply room), below the {CONTEXT_FLOOR:,} floor — "
            f"using the floor. A turn may not fit; lower max_output_tokens or "
            f"use a server with a larger context.")
    return budget, None


def context_window(provider: Provider, timeout: float = 5.0) -> int | None:
    """The server's real context size, from its own /props.

    Claude Code does not know a local model, so it assumes a window, compacts
    against that, and the assumption was larger than this server: a session
    grew past 131,072 tokens and every further turn came back as
    "400 request exceeds the available context size". llama.cpp reports the
    number it was started with, so ask instead of assuming.
    """
    if provider.context_tokens:
        return provider.context_tokens
    if not provider.base_url:
        return None
    import json as _json
    import urllib.request

    def ask(path: str):
        try:
            with urllib.request.urlopen(provider.base_url.rstrip("/") + path, timeout=timeout) as response:
                return _json.loads(response.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001 - any failure just means "do not claim to know"
            return None

    # A slot's own n_ctx first: `--parallel N` splits the server's context
    # between N slots, and a session gets one slot, not the whole thing.
    slots = ask("/slots")
    if isinstance(slots, list):
        sizes = [s.get("n_ctx") for s in slots if isinstance(s, dict) and isinstance(s.get("n_ctx"), int)]
        if sizes:
            return min(size for size in sizes if size > 0)
    props = ask("/props") or {}
    for value in (props.get("n_ctx"),
                  (props.get("default_generation_settings") or {}).get("n_ctx")):
        if isinstance(value, int) and value > 0:
            return value
    return None


def prepare(provider: Provider, timeout: float = 30.0, *, api_billing: bool = False) -> Endpoint:
    """What a session connects to, with the window its conversation is
    compacted at (`compaction`) — here, because a launch and a `/model`
    switch both come through here and nothing else starts a CLI."""
    from . import compaction

    endpoint = _connect(provider, timeout, api_billing=api_billing)
    try:
        extra, said = compaction.for_session(
            provider.has_endpoint, {**os.environ, **endpoint.env})
    except ValueError as exc:
        raise ProviderError(f"{compaction.SETTING}: {exc}") from None
    endpoint.env.update(extra)
    if said:
        endpoint.note = f"{endpoint.note} {said}" if endpoint.note else said
    return endpoint


def _connect(provider: Provider, timeout: float = 30.0, *, api_billing: bool = False) -> Endpoint:
    """Resolve a provider into environment for Claude Code, fixing what can be fixed.

    A local server whose chat template rejects mid-conversation system messages
    used to need `scivo shim` running in a second terminal and a separate
    provider pointing at it. Choosing `local` without that failed as a string of
    silent retries. Now the check runs here, and when the template refuses, the
    shim starts inside this process and the session is pointed at it.
    """
    env = provider.resolve_env(api_billing=api_billing)
    if not provider.base_url:
        # Printed at session start, which is where someone who exported the
        # variable on purpose will be looking when it does not take effect.
        return Endpoint(env, note=routing_note(provider, api_billing=api_billing))
    reachable(provider)
    window = context_window(provider)
    budget_note: str | None = None
    if window:
        budget, budget_note = context_budget(window, provider.max_output_tokens)
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(budget)
    stray = routing_note(provider, api_billing=api_billing)
    if stray:
        budget_note = f"{budget_note} {stray}" if budget_note else stray
    verdict = system_messages_ok(provider.base_url, provider, timeout)
    if verdict is not False:
        # The budget note rides out on the endpoint, which the session prints
        # at startup — the one place the user is already looking.
        return Endpoint(env, note=budget_note)

    from .shim import start_background

    url, stop = start_background(provider.base_url)
    env = {**env, "ANTHROPIC_BASE_URL": url}
    through = system_messages_ok(url, provider, timeout)
    note = ("this server's chat template refuses a message format Claude Code sends; "
            f"scivo is reordering it in-process ({url} → {provider.base_url}). "
            "`scivo shim --help` explains.")
    if through is False:
        note += " It still refuses after reordering — check the server."
    return Endpoint(env, note, stop)

# Names Claude Code itself turns into a model. Kept short on purpose: this is
# only consulted to avoid refusing something that IS Anthropic's.
_CLI_ALIASES = frozenset({"default", "best", "opus", "sonnet", "haiku", "fable", "opusplan"})


def _anthropic_would_know(model: str) -> bool:
    name = model.strip().lower().split("[", 1)[0]          # `opus[1m]`
    if "claude" in name or name in _CLI_ALIASES:
        return True
    from .session import CLAUDE_MODELS                     # the harness's own aliases
    return name in CLAUDE_MODELS


def misrouted(provider: Provider, model: str | None, *, api_billing: bool = False) -> str | None:
    """Why this model cannot be asked of this provider, or None.

    A provider without `base_url` sends its turns to Anthropic. Two ways a
    model that only a local server answers to ends up on one, both seen as the
    same thing from the chair: thirteen seconds of "working", then Claude
    Code's "There's an issue with the selected model (gpu8192)" over a footer
    reading "claude.ai · on your plan" (user, 2026-11-29). Neither names the
    file or the line that is missing, so this does, before the turn.

    Only what is certain is refused. A name this file has never heard of, on
    the built-in provider, may be a model newer than this file; an entry that
    routes through its own `env` table, or a session told to follow the
    shell's (`--api-billing`), goes where that says and is not judged here.
    """
    if not model or provider.has_endpoint or api_billing:
        return None
    if any(provider.env.get(var) for var in ROUTING_VARS):
        return None
    if _anthropic_would_know(model):
        return None
    if provider.name != BUILTIN_NAME:
        where = f" in {provider.source}" if provider.source and provider.source != "built-in" else ""
        return (f"provider '{provider.name}'{where} has no `base_url`, so its turns would go to "
                f"Anthropic — which has no model called {model!r}. Add the server's address to "
                f"that entry (base_url = \"http://127.0.0.1:<port>\"); a key written under a "
                f"`[{provider.name}.env]` heading belongs to that table, not to the entry.")
    try:
        configured = load_all()
    except ProviderError:
        return None
    if model in configured:
        return (f"{model!r} is a provider, not a model: `--model` names a model of the provider "
                f"in use, which is Anthropic here. Start on it with `--provider {model}`, or "
                f"switch inside a session with `/model {model}`.")
    return None


def providers_for_model(model: str) -> list[str]:
    """Every configured provider that serves this model name.

    More than one is ordinary, not a corner case: a local server is usually
    registered with the model name `local`, and so is the next one. The name
    of a model does not say which machine it is on.
    """
    if model.startswith("claude-"):
        return [BUILTIN_NAME]
    return [name for name, provider in load_all().items()
            if provider.model == model or provider.small_model == model]


def provider_for_model(model: str) -> str | None:
    """Which configured provider serves this model name, if any — the first
    when several do; ask `providers_for_model` when that matters."""
    found = providers_for_model(model)
    return found[0] if found else None


# What a Pro/Max credential may and may not be used for, and how a session
# identifies itself. All three are facts, not inference:
#
#   · The Agent SDK sets `CLAUDE_CODE_ENTRYPOINT=sdk-py` on the CLI it spawns
#     (claude_agent_sdk/_internal/transport/subprocess_cli.py), so a harness
#     session is identifiable as SDK usage at the source rather than passing
#     for an interactive one.
#   · Anthropic began rejecting subscription OAuth tokens outside Claude Code
#     at the API layer on 2026-01-09, with one message:
#     "This credential is only authorized for use with Claude Code and cannot
#     be used for other API requests."
#   · Its service terms gained an "Authentication and credential use" section
#     on 2026-02-19 saying Free/Pro/Max OAuth tokens may not be used with
#     third-party tools OR the Agent SDK.
#
# The harness runs the official CLI through the SDK, which is why it works at
# all; whether that stays true is Anthropic's call, and the point of reporting
# it is that the day it changes, the session says why instead of just failing.
CREDENTIAL_REFUSAL = "only authorized for use with Claude Code"
SDK_ENTRYPOINT = "sdk-py"


def credential_state() -> dict:
    """What `claude auth status` says, or {} when it cannot be read."""
    import json
    import subprocess

    from .failures import claude_binary

    try:
        done = subprocess.run([claude_binary(), "auth", "status"],
                              capture_output=True, text=True, timeout=30)
        return json.loads(done.stdout)
    except Exception:  # noqa: BLE001 - a report that cannot be made is empty
        return {}


def billing_lines(provider: Provider) -> list[str]:
    """How this session's inference is paid for, as lines to print.

    Short when nothing is in question — an API key or a local endpoint is
    simply what it is. Longer only for the combination that Anthropic's terms
    address: a claude.ai subscription driven through the Agent SDK.
    """
    import os

    if provider.base_url:
        # A gateway that carries a real token bills someone; saying only that
        # Anthropic is not involved leaves out who is.
        charged = ("; what it charges is on that account"
                   if provider.auth_token_env else "")
        return [f"{provider.name} endpoint — no Anthropic subscription involved{charged}"]
    for var in API_KEY_VARS:
        if os.environ.get(var):
            return [f"${var} — metered per token on that account, not a plan"]

    state = credential_state()
    if not state:
        return ["could not read `claude auth status`"]
    if not state.get("loggedIn"):
        return ["not signed in"]
    method = state.get("authMethod")
    plan = state.get("subscriptionType") or "?"
    api_provider = state.get("apiProvider") or "?"
    head = f"{method} login · {plan} · apiProvider={api_provider}"
    if method != "claude.ai":
        return [head]
    return [
        head,
        f"sessions identify as CLAUDE_CODE_ENTRYPOINT={SDK_ENTRYPOINT} (the Agent SDK sets it)",
        "Anthropic's terms (2026-02-19) bar Pro/Max OAuth tokens in third-party "
        "tools and the Agent SDK; API-layer enforcement began 2026-01-09.",
        "Working right now means this path is not being refused — if it starts, "
        f'the error says "{CREDENTIAL_REFUSAL}".',
        "If it does: Scivo itself is unaffected. The MCP and the skills run in "
        "Claude Code directly on the same plan — the harness is one host of "
        "four. `--api-billing` is the other route and is metered per token, so "
        "it is never taken on its own.",
    ]
