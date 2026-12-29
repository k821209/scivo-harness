"""Assembling the agent session from the project's own state."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

import warnings

from claude_agent_sdk import ClaudeAgentOptions
from claude_agent_sdk.types import CanUseToolShadowedWarning

from . import guardrails, prompt, toolsets
from .config import ScivoConfig
from .providers import Endpoint, Provider, get as get_provider, prepare
from .preflight import Briefing, gather
from .scivo_mcp import connect
from .toolsets import PREFIX, ToolPlan

# What `/model` can switch to: alias -> (model id, generation). An alias names
# the CURRENT best of its tier, so the ids it replaced are listed too rather
# than being reachable only by someone who remembers them — `/model` with no
# argument prints this as a numbered menu. Probed live on 2026-11-02: all seven
# answer on a subscription credential; claude-fable-5-2 added and probed
# 2026-11-10; claude-opus-5-6 and claude-sonnet-5-6 added and probed
# 2026-12-30 (one request each through the bundled CLI 2.1.358, which reported
# a 1,000,000-token window for both). It is a MENU, not a gate: repl resolves any `claude-*` id, listed
# here or not, so a model released tomorrow is usable the day it ships — but
# the CLI only knows a new model's context window from its own table, so a new
# id here goes with an SDK floor whose bundled CLI lists it (pyproject.toml).
# Below that the CLI says "doesn't recognize the model" and assumes 200k.
CLAUDE_CATALOG: dict[str, tuple[str, str]] = {
    "opus":       ("claude-opus-5-6",   "current"),
    "sonnet":     ("claude-sonnet-5-6", "current"),
    "haiku":      ("claude-haiku-5-5",  "current"),
    "fable":      ("claude-fable-5-2",  "current"),
    "opus-5-5":   ("claude-opus-5-5",   "previous"),
    "sonnet-5-5": ("claude-sonnet-5-5", "previous"),
    "opus-5":     ("claude-opus-5",     "previous"),
    "sonnet-5":   ("claude-sonnet-5",   "previous"),
    "fable-5-1":  ("claude-fable-5-1",  "previous"),
    "haiku-4-5":  ("claude-haiku-4-5",  "previous"),
}
CLAUDE_MODELS = {alias: model for alias, (model, _) in CLAUDE_CATALOG.items()}

# Derived, so "the newest Opus" is written down once.
DEFAULT_MODEL = CLAUDE_MODELS["opus"]
DEFAULT_EFFORT = "high"


def session_client_id() -> str:
    """One identity for every MCP this session starts, in the environment.

    The MCP minted its own per PROCESS, and this session starts two of them:
    the one the model calls tools through, and the one the run watcher opens
    for itself. Two pids, two ids — so `run_notices`, which filters by the
    caller's id, saw none of the runs the session had recorded, found nothing
    open and stopped on the first poll. In silence, by design, while a finished
    job waited an hour and a half to be noticed (feedback f7c878a2b9c6).

    Put in OUR environment as well as the CLI's, because `config.child_env()`
    hands our environment to the watcher's connection: both paths then read the
    same value. An id already set wins, so a host that pins one keeps it.
    """
    import os
    import secrets
    import socket

    return os.environ.setdefault(
        "SCIVO_CLIENT_ID", f"{socket.gethostname()}-{secrets.token_hex(4)}")

# Host tools the research work actually uses. Everything else the preset offers
# stays available; these are the ones that never need a permission prompt.
AUTO_APPROVED_HOST_TOOLS = ["Read", "Glob", "Grep", "TodoWrite", "WebSearch", "WebFetch"]

# A local model gets the whole prompt on every request, uncached and with no
# deferred tool loading: Claude Code only defers tool schemas for Anthropic's
# own models. Measured on qwen-test, the full session was 377 KB (~100k tokens):
# 285 KB of tool schemas (272 tools) and 89 KB of system prompt, 71 KB of it the
# project guide. A 27B model spends minutes on that before its first token, so
# a local session carries a working core instead.
LOCAL_HOST_TOOLS = ["Read", "Write", "Edit", "Bash", "Glob", "Grep", "TodoWrite", "WebFetch",
                    "Skill", "AskUserQuestion", "Monitor"]
LOCAL_SCIVO_TOOLS = (
    "whoami", "list_papers", "get_paper_state", "get_manuscript", "list_sections",
    "get_section", "add_section", "update_section", "list_references",
    "search_references", "add_reference_by_doi", "list_figures", "get_figure",
    "list_tables", "get_table", "list_paper_comments", "count_open_user_comments",
    "list_analyses", "get_analysis", "list_todos", "add_todo", "update_todo",
    "get_project_memory", "append_project_memory", "update_project_memory",
    "log_activity", "report_feedback",
    # Every tool a guardrail message sends the model to. A block that says "use
    # submit_remote_job" in a session without it is a dead end.
    *toolsets.PRESCRIBED,
    # And every tool the briefing sends it to — the same dead end otherwise.
    *toolsets.BRIEFED,
)

# Everything else comes in by domain, and only when asked for: `--profile
# video` on a local model loads the 16 video tools on top of the core, because
# a session that cannot call `add_video` cannot do the video work at all. The
# paper domain is left out — it is 115 tools, and its everyday half is already
# in the core list above.
#
# A domain over the limit is left out WHOLE, and that has to be said
# (`ToolPlan.left_out`): `analysis` grew to 62 and went quietly, while every
# message here went on offering `/profile analysis` (2026-11-15).
LOCAL_DOMAIN_LIMIT = 60

# The guide is tens of kilobytes. Anything this short is some other answer.
GUIDE_FLOOR = 5000


@dataclass
class Session:
    options: ClaudeAgentOptions
    briefing: Briefing
    plan: ToolPlan
    rails: guardrails.Guardrails
    config: ScivoConfig
    provider: Provider
    model: str
    approver: Any = None
    endpoint: Any = None
    # The Claude-shaped options, kept so a switch back from a local model
    # restores the guide and the full tool surface.
    full_options: Any = None
    lean_append: str = ""
    scivo_tools: tuple[str, ...] = ()
    resumed: str | None = None
    lean_tools: int | None = None
    # Things the person has to be told once the session is up — on the page
    # as well as the terminal (a provider guessed at resume, for one).
    notes: list = field(default_factory=list)
    # `project_guide()` verbatim, kept because a profile switch has to rebuild
    # the system prompt: the append names the profile and its tool counts, so
    # leaving it alone would tell the model it is running a kit it is not
    # (and `/profile none` has to drop the guide entirely).
    guide: str | None = None

    def kit(self, plan: ToolPlan | None = None, provider: Provider | None = None) -> ToolPlan:
        """What is loaded — or would be, for another plan or provider."""
        return kit_plan(plan or self.plan, self.scivo_tools,
                        (provider or self.provider).lean_profile)

    def options_for(self, provider: Provider, **changes: Any) -> ClaudeAgentOptions:
        """Options for `provider`: the full session, or the lean one for a small model.

        Built from `full_options`, which is the CLAUDE-shaped snapshot taken at
        launch — so every caller must pass whatever is provider-specific
        (`env`, `model`) explicitly. For changing the tool surface without
        changing where the request goes, use `options_rekitted`.
        """
        if "env" in changes:
            # A provider switch hands over the ENDPOINT's environment. Taken as
            # the whole environment, it dropped the session's own: after
            # `/model <local>` the hook file no longer saw SCIVO_HARNESS, so
            # every backgrounded ssh was refused twice, by two layers with two
            # sets of rules (771 + 358 refusals in one msja turn), and the run
            # watcher's client id was gone as well.
            changes["env"] = {**session_env(), **(changes["env"] or {})}
        base = replace(self.full_options, **changes)
        if not provider.lean_profile:
            return base
        return lean(base, self.lean_append, self.scivo_tools, self.plan.profile)

    def options_rekitted(self, plan: ToolPlan, *, full_append: str,
                         lean_append: str, resume: str | None) -> ClaudeAgentOptions:
        """A new tool surface on the options THIS session is running.

        Not `options_for`: that rebuilds from `full_options`, the Claude-shaped
        snapshot taken at launch, and `/model` deliberately leaves it alone
        when it switches to a local endpoint (it is what a switch BACK
        restores). Rebuilding a profile from it therefore dropped
        `ANTHROPIC_BASE_URL` and the local model, and the session silently
        went back to Claude — reported as "모델이 클로드로 돌아가는 현상도
        있는거 같음. 분명 로컬을 쓰고 있었는데" (user, 2026-11-08). The
        endpoint and the model are not this operation's business, so they are
        carried over untouched by building on `self.options`.
        """
        base = replace(
            self.options,
            system_prompt={"type": "preset", "preset": "claude_code",
                           "append": full_append},
            allowed_tools=plan.auto_approved + AUTO_APPROVED_HOST_TOOLS,
            disallowed_tools=plan.disallowed,
            resume=resume,
            continue_conversation=False,
        )
        if not self.provider.lean_profile:
            return base
        # The lean append for the NEW plan, not `self.lean_append`: that one
        # was built at launch and names the profile this session has just
        # stopped running.
        return lean(base, lean_append, self.scivo_tools, plan.profile)


def _local_kit(scivo_tools: tuple[str, ...], profile: str
               ) -> tuple[set[str], tuple[tuple[str, int], ...]]:
    """The scivo tools a local session carries — the core, plus each asked-for
    domain that fits — and the asked-for domains that did not fit."""
    keep = set(LOCAL_SCIVO_TOOLS) & set(scivo_tools)
    # By domain and by part of a domain: a profile asks for either
    # (`paper`, or `paper/figures`), and each is measured as what it is.
    sizes: dict[str, list[str]] = {}
    for name in scivo_tools:
        domain, group = toolsets._domain_of(name), toolsets.group_of(name)
        sizes.setdefault(domain, []).append(name)
        if group != domain:
            sizes.setdefault(group, []).append(name)
    # `full` asks for nothing here: it is the default, and a default that
    # loaded every domain small enough would be 100 schemas on every request
    # of every local session. So it is the core alone, and `full+video` is the
    # core and the video tools — on a Claude model the same name is everything.
    asked = [part for part in toolsets.parts(profile) if part != "full"]
    wanted = tuple(dict.fromkeys(d for part in asked for d in toolsets.PROFILES[part]))
    left_out = []
    for domain in wanted:
        members = sizes.get(domain, [])
        if len(members) <= LOCAL_DOMAIN_LIMIT:
            keep.update(members)
        else:
            left_out.append((domain, len(members)))
    # What the profile borrows from another domain (generate_image for the
    # keyframes) — a lean video session without it cannot do step 3.
    keep.update(n for n in scivo_tools if set(toolsets.ALSO.get(n, ())) & set(wanted))
    return keep, tuple(left_out)


def local_kit(scivo_tools: tuple[str, ...], profile: str) -> set[str]:
    return _local_kit(tuple(scivo_tools), profile)[0]


def _local_kept(scivo_tools: tuple[str, ...], profile: str, read_only: bool) -> set[str]:
    """What a local session on `profile` would carry: the profile's plan and
    the local kit, both — the plan is what takes the writers out of a
    read-only session and the harness's own tools out of every one."""
    planned = toolsets.plan(list(scivo_tools), profile, read_only=read_only)
    return set(planned.kept) & local_kit(scivo_tools, profile)


def kit_plan(plan: ToolPlan, scivo_tools: tuple[str, ...], lean_profile: bool) -> ToolPlan:
    """The plan as it is actually in force.

    For a Claude model that is the profile's plan. For a local one it is that
    plan cut down to `local_kit` — and everything that reports a count or
    names what is loaded has to read THIS. The banner said "profile full:
    261/262 scivo tools" to a local session carrying 37, the prompt told the
    model the same, and `/profile full`, typed to get MORE tools, took the
    video tools away while saying 261 (msja session, 2026-11-13: five rounds
    of calls to tools that were not there, each answered "No such tool").

    It also says where everything ELSE is. Being told "40/262" answers how
    much is missing and not how to get any of it: the same session, asked for
    `list_pipelines` two days later, read the MCP's source for 26 turns to
    learn that the tool existed and nothing here loaded it. So the absent
    tools are filed under the profile that adds them (`offers`), the domains
    this profile asked for and did not get are named (`left_out`), and what
    no profile reaches on this model is counted (`unreachable`) — all three
    measured from this server's tool list, never written down.
    """
    if not lean_profile or plan.lean:
        return plan
    scivo_tools = tuple(scivo_tools)
    keep, left_out = _local_kit(scivo_tools, plan.profile)
    kept = [name for name in plan.kept if name in keep]
    carried = set(kept)
    offers, unreachable = _elsewhere(scivo_tools, plan, carried)
    return replace(
        plan,
        kept=kept,
        dropped=[name for name in scivo_tools if name not in carried],
        read_only=[name for name in plan.read_only if name in carried],
        lean=True,
        left_out=left_out,
        offers=offers,
        unreachable=unreachable,
    )


def _elsewhere(scivo_tools: tuple[str, ...], plan: ToolPlan, carried: set[str]
               ) -> tuple[tuple[tuple[str, tuple[str, ...]], ...], tuple[str, ...]]:
    """Each absent tool under the smallest profile that would add it.

    Smallest, because the answer is a command the user types: `list_pipelines`
    is in `pipeline` (11 tools) and in `analysis` (61), and sending a local
    model to the second costs fifty schemas on every request for one call.
    """
    if not plan.kept:
        return (), ()       # an empty profile offers nothing by adding to it
    here = set(toolsets.parts(plan.profile))
    adds: list[tuple[int, str, set[str]]] = []
    for name, domains in toolsets.PROFILES.items():
        if name in here or name == "full" or not domains:
            continue
        gained = _local_kept(scivo_tools, name, plan.read_only_session) - carried
        if gained:
            adds.append((len(gained), len(domains), name, gained))
    # Fewest tools first; then the profile that asks for least (`materials`
    # before `writing`, which adds the same eleven here and names a domain it
    # cannot load); then PROFILES' order.
    adds.sort(key=lambda row: row[:2])
    filed: set[str] = set()
    offers = []
    for _, _, name, gained in adds:
        fresh = gained - filed
        if fresh:
            offers.append((name, tuple(n for n in scivo_tools if n in fresh)))
            filed |= fresh
    # What a read-only session lacks because it is read-only is not "out of
    # reach on this model", and the prompt says why those are absent already.
    absent = [n for n in scivo_tools
              if n not in carried and n not in filed and n not in toolsets.HARNESS_ONLY
              and not (plan.read_only_session and not toolsets.is_read_only(n))]
    return tuple(offers), tuple(absent)


def session_env() -> dict[str, str]:
    """What every Claude Code process of this session is started with,
    whichever endpoint it talks to.

    MCP_DISCOVERY_CACHE: the CLI caches a server's tool list on disk and it
    can outlive an MCP update: after `git pull` the server had new parameters
    and the session still saw the old schema. Off means every start discovers.
    SCIVO_HARNESS: a project wired for Claude Code carries the ssh provenance
    guard as a file hook (.claude/settings.local.json), and this session reads
    that file too. The guard stands down when it sees this — the rules are
    enforced here, in process (guardrails), and one command refused twice in
    two wordings helps nobody.
    """
    return {"MCP_DISCOVERY_CACHE": "false", "SCIVO_HARNESS": "1",
            "SCIVO_CLIENT_ID": session_client_id()}


def lean(options: ClaudeAgentOptions, append: str, scivo_tools: tuple[str, ...],
         profile: str = "full") -> ClaudeAgentOptions:
    keep = local_kit(scivo_tools, profile)
    dropped = [PREFIX + n for n in scivo_tools if n not in keep]
    return replace(
        options,
        tools=list(LOCAL_HOST_TOOLS),
        system_prompt={"type": "preset", "preset": "claude_code", "append": append},
        disallowed_tools=sorted(set(options.disallowed_tools) | set(dropped)),
    )


async def survey(config: ScivoConfig, *, with_guide: bool) -> tuple[Briefing, list[str], str | None]:
    """One MCP connection: the briefing, the tool list, and optionally the guide.

    The agent gets its own connection to the same server; this one is the
    harness's, and it closes before the conversation starts.
    """
    async with connect(config) as client:
        briefing = await gather(client, config)
        from .update import drop_inapplicable_warning

        briefing.identity = drop_inapplicable_warning(config, briefing.identity)
        tools = await client._session.list_tools()  # noqa: SLF001 - our own wrapper
        names = [tool.name for tool in tools.tools]
        guide = None
        if with_guide:
            # `briefed`: the calls the guide's session-start section lists
            # are the ones `gather` has just made, so the guide is asked to
            # say what their results mean rather than to list them again.
            # An MCP from before 2026-11-11 does not know the argument and
            # refuses it; that one is asked the old way, and `prompt.build`
            # sees the protocol in the text and frames it as before.
            outcome = await client.call("project_guide", briefed=True)
            if not outcome:
                outcome = await client.call("project_guide")
            text = outcome.first if outcome and isinstance(outcome.first, str) else None
            if text and len(text) >= GUIDE_FLOOR:
                guide = text
            elif text:
                # Something came back and it is not a guide. Said, rather
                # than put in the prompt under "the authoritative conventions".
                briefing.errors.append(
                    f"project_guide returned {len(text)} characters, which is not the guide: "
                    f"{text[:160]!r}")
            elif not outcome:
                briefing.errors.append(f"project_guide: {outcome.error}")
        return briefing, names, guide


async def build(
    config: ScivoConfig,
    *,
    profile: str = "full",
    read_only: bool = False,
    provider: str | Provider = "anthropic",
    model: str | None = None,
    effort: str = DEFAULT_EFFORT,
    with_guide: bool = True,
    interactive: bool = True,
    permission_mode: str = "default",
    resume: str | None = None,
    continue_last: bool = False,
    max_budget_usd: float | None = None,
    add_dirs: list[str] | None = None,
    api_billing: bool = False,
) -> Session:
    chosen = provider if isinstance(provider, Provider) else get_provider(provider)
    model = model or chosen.model or DEFAULT_MODEL
    # Before anything is started: a model only a local server answers to, on
    # a provider that goes to Anthropic, fails at the first turn in words
    # that do not say why.
    from .providers import ProviderError, misrouted
    why = misrouted(chosen, model, api_billing=api_billing)
    if why:
        raise ProviderError(why)

    briefing, tool_names, guide = await survey(config, with_guide=with_guide)
    # What the session before this one left, if it did not end: read here so
    # it is in the model's briefing as well as on the screen. A one-shot run
    # does not take it — the record is handed over once, and to a person.
    before = ""
    if interactive:
        from . import pulse
        before = pulse.describe(pulse.left_behind(config.root))
        if before:
            briefing.identity["previous_session"] = before
    import asyncio

    endpoint: Endpoint = await asyncio.to_thread(
        lambda: prepare(chosen, api_billing=api_billing))
    plan = toolsets.plan(tool_names, profile=profile, read_only=read_only)
    rails = guardrails.Guardrails(root=config.root, extra_roots=add_dirs or [])
    rails.project_id = str(briefing.project_id or "")

    # Without a callback there is no channel to ask on, so anything outside
    # `allowed_tools` is denied with a message nobody can act on. An explicit
    # mode means the user has already decided, so we stay out of the way.
    from .permissions import Approvals, Explain

    # Always installed, whatever mode the session starts in: the mode can now
    # change mid-session, and a session switched back to "default" with no
    # callback would deny everything with a message nobody can act on.
    approver = (Approvals(read_only=read_only) if interactive
                else Explain(permission_mode, str(config.root)))

    mcp_server: dict[str, Any] = {
        "type": "stdio",
        "command": config.command,
        "args": config.args,
        "env": config.env,
    }

    # The SDK warns that `allowed_tools` auto-approves before the callback runs.
    # That is the design: the read-only surface needs no approval, and asking
    # about `list_papers` would train people to answer yes without reading.
    warnings.filterwarnings("ignore", category=CanUseToolShadowedWarning)

    options = ClaudeAgentOptions(
        system_prompt={
            "type": "preset",
            "preset": "claude_code",
            "append": prompt.build(briefing, plan, guide=guide),
        },
        mcp_servers={"scivo": mcp_server},
        allowed_tools=plan.auto_approved + AUTO_APPROVED_HOST_TOOLS,
        disallowed_tools=plan.disallowed,
        hooks=guardrails.build(rails),
        setting_sources=["user", "project", "local"],
        skills="all",
        permission_mode=permission_mode,
        can_use_tool=approver,
        model=model,
        # A local model behind a shim has no effort parameter; sending one is
        # a 400 from some proxies and silently ignored by others.
        effort=effort if chosen.supports_effort else None,
        # Claude Code keeps an MCP discovery cache (tool list + schemas) that
        # can outlive an MCP update: after `git pull` the server had new
        # parameters and the session still saw the old schema. The CLI reads
        # this switch from its environment; off means every start discovers.
        # The session's own variables are in `session_env`, with why.
        env={**session_env(), **endpoint.env},
        cwd=str(config.root),
        add_dirs=list(add_dirs or []),
        # Makes bypassPermissions *available* without turning it on, so
        # `/dangerously-skip-permissions` can switch to it mid-session. Without
        # it the CLI refuses: "the session was not launched with
        # --dangerously-skip-permissions". Nothing is bypassed until chosen.
        extra_args={"allow-dangerously-skip-permissions": None},
        resume=resume,
        continue_conversation=continue_last and not resume,
        max_budget_usd=max_budget_usd,
        include_partial_messages=True,
        # One stdio message can carry a whole image: a rendered slide read back
        # for checking is a few MB of base64, and the SDK's 1 MB default killed
        # the turn with "JSON message exceeded maximum buffer size". Deck and
        # figure work does that routinely.
        max_buffer_size=64 * 1024 * 1024,
    )
    session = Session(options=options, briefing=briefing, plan=plan, rails=rails,
                      config=config, provider=chosen, model=model, approver=approver,
                      endpoint=endpoint, full_options=options,
                      # The lean prompt describes the lean kit, not the plan
                      # it was cut from.
                      lean_append=prompt.build(
                          briefing, kit_plan(plan, tuple(tool_names), True), guide=None),
                      guide=guide,
                      scivo_tools=tuple(tool_names), resumed=resume)
    if before:
        session.notes.append(before)
    # A settings file that came with the repository and was held back: said
    # where the owner is looking, since the session they get is not the one
    # the folder asked for.
    from . import folder_trust
    session.notes.extend(folder_trust.held(config.root))
    session.options = session.options_for(chosen)
    if chosen.lean_profile:
        session.lean_tools = len(session.kit().kept)
    rails.loaded = set(session.kit().kept)
    rails.turn_budget = chosen.turn_budget
    rails.promise_guard = guardrails.promise_guard_for(chosen)
    return session


def scivo_tool_label(name: str) -> str:
    return name[len(PREFIX):] if name.startswith(PREFIX) else name
