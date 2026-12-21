"""`scivo` — the command line."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import sys

from . import ui
from .compat import check as check_compat, shadowing_binaries
from .config import ConfigError, find_root, load
from .failures import explain
from .launch_args import launchable
from .preflight import ProjectMismatch, ServerUnavailable, SignInFailed, sign_in_failure, to_markdown
from .providers import (
    chosen_name,
    set_default,
    EXAMPLE_FILE,
    ProviderError,
    auth_source,
    example_text,
    get as get_provider,
    load_all,
    probe,
    write_example,
)
from .scivo_mcp import connect
from .sessions import SessionLookupError, latest as latest_session, resolve as resolve_session, rows as session_rows
from .setup import (
    point_at_checkout,
    usable_checkout,
    Result,
    SetupError,
    check_mcp_importable,
    ensure_claude_md,
    environment_note,
    ensure_gitignore,
    interpreter_path,
    link_skills as link_setup_skills,
    roll_back,
    write_mcp_json,
)
from .update import (
    checkout_in_use,
    fill_missing_deps,
    upgrade_sdk,
    pull_checkout,
    apply as apply_update,
    inspect as inspect_install,
    has_remote,
    checkout_for_mcp,
    drop_inapplicable_warning,
    link_skills,
    repo_root,
    restore_editable,
)
from .session import DEFAULT_EFFORT, build, survey
from .toolsets import PROFILES, canonical as canonical_profile, plan as make_plan


def _profile_arg(value: str) -> str:
    try:
        return canonical_profile(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _compact_arg(value: str) -> str:
    from . import compaction

    try:
        compaction.parse(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    return value


def _compact_setting(args: argparse.Namespace) -> None:
    """The flag is the setting, for this process and the CLIs it starts —
    one place to read it from, whether a session launches or changes model."""
    if getattr(args, "compact_at", None):
        from . import compaction

        os.environ[compaction.SETTING] = args.compact_at


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scivo", description="A command-line harness for the Scivo research co-scientist."
    )
    parser.add_argument("--profile", default="full", type=_profile_arg,
                        metavar="{" + ",".join(sorted(PROFILES)) + "}",
                        help="which domains of the scivo tool surface to load (default: "
                             "full). Several add up: video+pipeline")
    parser.add_argument("--read-only", action="store_true",
                        help="load no scivo tool that writes and none of the host's file "
                             "tools (Write, Edit). Bash stays, for reading, and asks about "
                             "every command — unless you also pass a permission mode "
                             "that stops asking")
    parser.add_argument("--provider", default=None,
                        help="model endpoint for this run (default: the project's choice, else anthropic)")
    parser.add_argument("--model", default=None,
                        help="override the provider's model")
    parser.add_argument("--effort", default=DEFAULT_EFFORT,
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--api-billing", action="store_true",
                        help="let an exported ANTHROPIC_API_KEY / _AUTH_TOKEN pay for "
                             "this session, metered per token. Off by default: the "
                             "plan pays, and a key sitting in a shell is not a "
                             "decision to be billed")
    parser.add_argument("--subscription", action="store_true",
                        help="ignore ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN so the CLI "
                             "falls back to your claude.ai login (subscription "
                             "billing). Now the DEFAULT; kept so existing commands "
                             "and scripts keep working")
    parser.add_argument("--add-dir", action="append", default=[], metavar="PATH",
                        help="let the session reach this directory too; repeatable")
    parser.add_argument("--permission-mode", default="default",
                        choices=["default", "acceptEdits", "plan", "dontAsk",
                                 "bypassPermissions", "auto"],
                        help="default asks you (interactive) or explains why it cannot (run)")
    parser.add_argument("--no-guide", action="store_true",
                        help="skip the project guide in the system prompt")
    parser.add_argument("--compact-at", default=None, type=_compact_arg, metavar="TOKENS",
                        help="the window the conversation is summarised at: 250k, "
                             "400000, 1M, or `off` to leave it to Claude Code "
                             "(default: 500k on Anthropic's models; $SCIVO_COMPACT_AT "
                             "says the same for every run)")
    parser.add_argument("--budget", type=float, default=None, metavar="USD",
                        help="stop the session when spend reaches this")
    parser.add_argument("--resume", metavar="SESSION",
                        help="resume a session: its number in `scivo sessions`, or the start of its id")
    parser.add_argument("-c", "--continue", dest="continue_last", action="store_true",
                        help="resume the most recent session in this project")
    parser.add_argument("--control", action="store_true",
                        help="turn the scivo-control web page on as the session starts")

    sub = parser.add_subparsers(dest="command")
    sub.add_parser("chat", help="interactive session (default)")
    sub.add_parser("status", help="run the session-start protocol and print it; no model call")
    sub.add_parser("sessions", help="list this project's sessions, most recent first")
    spent = sub.add_parser("tokens", help="where this project's sessions spent their tokens, "
                                          "from this machine's own records")
    spent.add_argument("--days", type=float, default=None, metavar="N",
                       help="only calls in the last N days (default 14; 0 for all time)")
    login = sub.add_parser("login", help="sign in to Claude (runs Claude Code's own login)",
                           add_help=False)
    login.add_argument("rest", nargs=argparse.REMAINDER)
    logout = sub.add_parser("logout", help="sign out of Claude", add_help=False)
    logout.add_argument("rest", nargs=argparse.REMAINDER)
    resume = sub.add_parser("resume", help="pick a session from the list and continue it")
    resume.add_argument("target", nargs="?", help="row number or id prefix; omit to choose from the list")
    sub.add_parser("doctor", help="check the wiring")
    trust = sub.add_parser(
        "trust", help="say yes to the settings files in this folder that came with its repository")
    trust.add_argument("--yes", action="store_true",
                       help="apply them as they read now, without being asked")
    sub.add_parser("tools", help="show what each profile loads")
    providers = sub.add_parser("providers", help="list configured model endpoints")
    providers.add_argument("--init", action="store_true",
                           help="write the tokenless skeleton to .scivo/providers.toml")
    providers.add_argument("--show-example", action="store_true",
                           help="print the skeleton")
    providers.add_argument("action", nargs="?", choices=["use"],
                           help="`use <name>`: make that endpoint this project's default")
    providers.add_argument("name", nargs="?")
    setup = sub.add_parser("setup", help="wire this directory to a Scivo project")
    setup.add_argument("--key", help="the project API key (else $CO_SCIENTIST_API_KEY, else prompt)")
    setup.add_argument("--project", help="expected project id; setup fails if the key binds elsewhere")
    setup.add_argument("--force", action="store_true", help="replace an existing .mcp.json")
    setup.add_argument("--no-checkout", action="store_true",
                       help="ignore a co-scientist-mcp-public checkout and use the installed MCP")
    setup.add_argument("--python", metavar="PATH",
                       help="the interpreter that runs the MCP server for this project "
                            "(default: the one running scivo). Use it when the Scivo MCP you "
                            "want is installed elsewhere — an editable checkout, say")

    update = sub.add_parser("update", help="update scivo and the Scivo MCP, and re-link skills")
    update.add_argument("--check", action="store_true",
                        help="report what would happen; change nothing")
    update.add_argument("--no-self", action="store_true",
                        help="update only the MCP, leaving scivo itself alone")
    update.add_argument("--no-checkout", action="store_true",
                        help="leave .mcp.json alone even if a co-scientist-mcp-public checkout "
                             "on this machine could run the MCP")
    update.add_argument("--restore-editable", action="store_true",
                        help="if the MCP is a snapshot over a source checkout, point it back at the checkout")
    update.add_argument("--video", action="store_true",
                        help="also update the vh video toolkit (video-harness) under the MCP's "
                             "interpreter — only machines that make videos have it")
    shim = sub.add_parser(
        "shim", help="standalone message-reordering proxy for a local model server (sessions start one themselves)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
You normally never run this: a session on a local provider checks the server
and, when it needs one, starts this proxy inside scivo by itself.

What it fixes. scivo runs on Claude Code, and Claude Code sends one thing some
local model servers refuse: a "system" message in the middle of the
conversation. Qwen3's chat template on llama-server, for one, accepts system
messages only at the start and fails the whole request with

  System message must be at the beginning

The proxy moves each such message into the next user message and passes
everything else through unchanged, streaming included. The model is the same;
only the order changes.

Run it by hand only to put a fixed address in front of such a server for some
other tool:

  scivo shim --upstream http://localhost:8190 --port 8191""")
    shim.add_argument("--upstream", default="http://localhost:8190",
                      help="the local model server (default: %(default)s)")
    shim.add_argument("--port", type=int, default=8191,
                      help="where the shim listens; point a provider's base_url here (default: %(default)s)")
    shim.add_argument("--verbose", action="store_true", help="log each request it forwards")
    run = sub.add_parser(
        "run", help="one prompt, non-interactive",
        description="One prompt, non-interactive. Exit status: 0 the turn finished; "
                    "1 it ended in an error; 3 it finished but tool calls it needed "
                    "were refused, because a one-shot has nobody to ask.")
    run.add_argument("prompt", nargs="+")
    return parser


async def _status(args) -> int:
    config = load()
    briefing, names, _ = await survey(config, with_guide=False)
    print(to_markdown(briefing))
    print("\n" + make_plan(names, args.profile, args.read_only).summary())
    return 1 if briefing.errors else 0


async def _doctor(args) -> int:
    config = load()
    shadows = shadowing_binaries()
    if shadows:
        print(ui.red(f"scivo        {len(shadows)} copies on PATH — the first one runs:"))
        for index, path in enumerate(shadows):
            print(f"             {'→' if index == 0 else ' '} {path}")
        print(ui.dim("             Uninstall the ones you do not want, or call one by full path."))
    provider = get_provider(args.provider)
    print(f"config      {config.source}")
    print(f"provider    {provider.name} → {provider.base_url or 'api.anthropic.com'}"
          f"   {ui.dim(args.provider_reason)}")
    print(f"auth        {auth_source(provider)}")
    from .providers import misrouted
    broken = misrouted(provider, args.model or provider.model,
                       api_billing=bool(getattr(args, "api_billing", False)))
    if broken:
        print(ui.red(f"model       {broken}"))
    from .providers import routing_note
    stray = routing_note(provider, api_billing=bool(getattr(args, "api_billing", False)))
    if stray:
        print(ui.yellow(f"routing     {stray}"))
    # A provider that silently got the lean session was the whole bug: the
    # profile is a line in the report now, with the reason it was chosen.
    kit = ("lean — short guide, pruned tool kit" if provider.lean_profile
           else "full — project guide, every tool")
    why = (f"size = {provider.size}" if provider.size
           else "default for a custom endpoint" if provider.has_endpoint else "")
    print(f"session     {kit}" + (f"   {ui.dim(why)}" if why else ""))
    if not provider.has_endpoint:
        print(f"login       {_login_state()}")
    from .providers import billing_lines
    for index, line in enumerate(billing_lines(provider)):
        print(f"{'billing     ' if index == 0 else '            '}{line}")
    if provider.has_endpoint:
        ok, detail = probe(provider)
        print(f"endpoint    {ui.green(detail) if ok else ui.red(detail)}")
    # WHICH Claude Code, not whether one exists. The SDK spawns its bundled
    # copy before anything on PATH, so `claude --version` answers a different
    # question than "what is this session running" — and when a model needs a
    # newer CLI, that difference is the whole problem (user, 2026-11-06).
    from .failures import bundled_cli, cli_in_use, cli_outpaced, cli_version
    in_use = cli_in_use()
    where = "bundled in claude-agent-sdk" if bundled_cli() else "on PATH"
    if in_use is None:
        print(f"claude code {ui.red('not found')}")
    else:
        version = cli_version(in_use)
        print(f"claude code {version or ui.yellow('version unreadable')}"
              f"   {ui.dim(where)}")
        print(f"            {ui.dim(str(in_use))}")
    state, detail = cli_outpaced()
    if state != "ok" and detail:
        # "could not compare" is printed too. A check that goes quiet when it
        # could not run reads exactly like a check that passed.
        paint = ui.yellow if state == "outpaced" else ui.dim
        prefix = "" if state == "outpaced" else "could not compare: "
        for line in (prefix + detail).splitlines():
            print(f"            {paint(line)}")
    print(f"root        {config.root}")
    print(f"mcp command {config.command} {' '.join(config.args)}")
    print(f"api key     {'set' if config.api_key else ui.red('MISSING')}")
    print(f"CLAUDE.md   project id {config.expected_project_id or ui.yellow('not found')}")
    async with connect(config) as client:
        who = await client.call("whoami")
        if not who:
            print(ui.red(f"whoami      failed: {who.error}"))
            return 1
        identity = drop_inapplicable_warning(config, who.first or {})
        bound = identity.get("project_id")
        match = bound == config.expected_project_id if config.expected_project_id else None
        mark = ui.green("match") if match else (ui.red("MISMATCH") if match is False else "unverified")
        print(f"bound to    {bound} ({mark})")
        print(f"install     {identity.get('install_mode')} {identity.get('installed_version')} "
              f"@ {identity.get('git_sha')}")
        if identity.get("update_available"):
            print(ui.yellow(f"update      {identity.get('latest_version')} available"))
        if identity.get("install_warning"):
            print(ui.red(f"install     {identity['install_warning']}"))
        tools = await client._session.list_tools()  # noqa: SLF001
        print(f"tools       {len(tools.tools)} exposed")
        compatibility = check_compat(tools.tools)
        line = compatibility.report()
        print(f"compat      {ui.green(line) if compatibility.ok else ui.red(line)}")
        if not compatibility.ok:
            return 1
    return 0 if match is not False else 1


async def _identity(config) -> dict:
    """whoami, read from a FRESH server process."""
    async with connect(config) as client:
        who = await client.call("whoami")
        return who.first if who and isinstance(who.first, dict) else {}


async def _sha(config) -> tuple[str, str]:
    identity = await _identity(config)
    return str(identity.get("git_sha", "?")), str(identity.get("installed_version", "?"))


async def _setup(args) -> int:
    import getpass
    import os
    from pathlib import Path

    root = Path.cwd()
    key = args.key or os.environ.get("CO_SCIENTIST_API_KEY")
    if not key and sys.stdin.isatty():
        key = getpass.getpass("Project API key (from the dashboard Setup tab): ").strip()
    if not key:
        print(ui.red("No key. Pass --key, or set CO_SCIENTIST_API_KEY."), file=sys.stderr)
        return 2

    result = Result()
    interpreter = args.python
    if interpreter:
        interpreter = interpreter_path(interpreter)
    # The checkout is settled first: it is what makes the MCP importable at
    # all when the harness lives in its own venv without an installed copy.
    checkout, why_not = (None, None) if args.no_checkout else usable_checkout(interpreter)
    if why_not:
        result.warn(why_not)
    check_mcp_importable(interpreter, checkout)
    shared = environment_note() if not (interpreter or checkout) else None
    mcp_path, backup = write_mcp_json(root, key, args.force, result, interpreter, checkout)
    ensure_gitignore(root, result)
    link_setup_skills(root, result, interpreter, checkout)

    # Verify against a real server before claiming the directory is set up.
    config = load(root)
    try:
        async with connect(config) as client:
            who = await client.call("whoami")
            if not who:
                undone = roll_back(mcp_path, backup)
                # A program that is up and says it could not sign in (a
                # refused key, since MCP v0.1.20261222.post3) speaks for itself.
                why = sign_in_failure(who.error) or f"the MCP did not start: {who.error}"
                print(ui.red(f"{why}\n{undone}"), file=sys.stderr)
                return 1
            identity = who.first or {}
    except ServerUnavailable as exc:
        # The config was already written — with --force, over one that worked.
        # A setup that fails must leave the directory as it found it, or the
        # cost of a mistyped key is someone else's working project.
        undone = roll_back(mcp_path, backup)
        print(ui.red(f"{exc}\n{undone}"), file=sys.stderr)
        return 1

    bound = str(identity.get("project_id", "?"))
    if args.project and args.project != bound:
        undone = roll_back(mcp_path, backup)
        print(ui.red(
            f"That key binds to project {bound}, not {args.project}.\n{undone}\n"
            "Take the key and the id from the SAME project's Setup tab."), file=sys.stderr)
        return 1

    ensure_claude_md(root, bound, str(identity.get("project_name") or bound), result)

    for step in result.steps:
        print(f"  {ui.green('✓')} {step}")
    for warning in result.warnings:
        print(f"  {ui.yellow('!')} {warning}")
    if shared:
        print()
        for index, line in enumerate(shared.splitlines()):
            print(ui.yellow(f"  ! {line}") if index == 0 else ui.dim(f"  {line}"))
    print()
    print(f"project     {identity.get('project_name')} ({bound})")
    print(f"mcp         {identity.get('installed_version')} @ {identity.get('git_sha')}")
    print()
    print("Next: " + ui.bold("scivo") + ui.dim("   (or `scivo status` to see the briefing first)"))
    return 0


VH_DIST = "video-harness"
VH_INSTALL_HINT = ("install: git clone https://github.com/k821209/co-scientist-video-harness.git "
                   "~/co-scientist-video-harness && <mcp python> -m pip install -e ~/co-scientist-video-harness")


async def _update_one(install, check: bool) -> tuple[bool, bool]:
    """Returns (ok, moved). Prints its own progress."""
    label = install.dist
    if install.error:
        print(f"  {label:20} {ui.red(install.error.splitlines()[-1][:90])}")
        return False, False
    if not install.found:
        print(f"  {label:20} {ui.dim('not installed here')}")
        if install.dist == VH_DIST:
            print(ui.dim(f"  {'':20} {VH_INSTALL_HINT}"))
        return True, False

    kind = "editable" if install.editable else (install.url or "unrecorded source")
    # An editable install reports the version frozen when it was installed —
    # 0.0.1 here while the server actually runs 0.1.20260911. Printing it as if
    # it were current is how that trap gets believed.
    version = f"{install.version} (frozen at install)" if install.editable else install.version
    stamp = f" @ {install.commit_id[:8]}" if install.commit_id else ""
    print(f"  {label:20} {version}{stamp}  {ui.dim(kind)}")

    if check:
        if install.editable:
            root = repo_root(str(install.source_path))
            if root is None:
                how = "no git checkout above it — skip"
            elif not has_remote(root):
                how = f"{root} has no remote — skip"
            else:
                how = f"git pull --ff-only in {root}"
        else:
            how = f"pip install --upgrade --force-reinstall --no-deps {install.requirement}"
        print(ui.dim(f"  {'':20} would run: {how}"))
        return True, False

    ok, output = apply_update(install)
    for line in output.splitlines()[-4:]:
        print(ui.dim(f"  {'':20} {line[:100]}"))
    if not ok:
        print(f"  {'':20} {ui.red('failed')}")
        return False, False

    # A new declared dependency added upstream won't be pulled by git-pull
    # or by pip's --no-deps reinstall. Fill just the missing ones now.
    filled_ok, filled_note = fill_missing_deps(install)
    if filled_note:
        colour = ui.dim if filled_ok else ui.red
        print(colour(f"  {'':20} deps: {filled_note[:100]}"))

    after = inspect_install(install.interpreter, install.dist)
    moved = after.fingerprint != install.fingerprint
    # A dependency that failed to install is a failed update: the tool that
    # needs it fails at import, which is what the fill exists to prevent.
    return filled_ok, moved


async def _restore_mcp(install, args) -> tuple[bool, bool]:
    checkout = checkout_for_mcp()
    print(f"  {'co-scientist-local':20} {ui.red('snapshot over a source checkout — not reinstalling the snapshot')}")
    if checkout is None:
        print(ui.dim(f"  {'':20} no checkout found at $CO_SCIENTIST_CHECKOUT or ~/co-scientist-mcp-public"))
        return False, False
    command = f"{install.interpreter} -m pip install -e {checkout}/apps/local-mcp --no-deps"
    if args.check or not args.restore_editable:
        print(ui.dim(f"  {'':20} other projects using {install.interpreter} run this copy too."))
        print(ui.dim(f"  {'':20} to point it back at the checkout:  scivo update --restore-editable"))
        print(ui.dim(f"  {'':20} (runs: git pull in {checkout}, then {command})"))
        return True, False
    ok, output = restore_editable(install, checkout)
    for line in output.strip().splitlines()[-4:]:
        print(ui.dim(f"  {'':20} {line[:100]}"))
    after = inspect_install(install.interpreter, install.dist)
    if not ok or not after.editable:
        print(f"  {'':20} {ui.red('restore failed')}")
        return False, False
    filled_ok, filled_note = fill_missing_deps(install)
    if filled_note:
        colour = ui.dim if filled_ok else ui.red
        print(colour(f"  {'':20} deps: {filled_note[:100]}"))
    print(f"  {'':20} {ui.green('editable again → ' + str(checkout))}")
    return True, True


async def _update(args) -> int:
    config = load()
    targets = [("co-scientist-local", config.command)]
    if not args.no_self:
        targets.append(("scivo-harness", sys.executable))
    # vh is a separate package that most accounts never install; it is
    # updated only when asked (--video), the same interpreter as the MCP.
    if getattr(args, "video", False):
        targets.append((VH_DIST, config.command))

    print(f"project     {config.root}")
    before_sha, before_version = await _sha(config)
    print(f"mcp session {before_version} @ {before_sha}")
    print()

    warning = drop_inapplicable_warning(config, await _identity(config)).get("install_warning")

    failed = False
    moved_any = False
    left_stale = False   # the MCP deliberately left as a snapshot (no --restore-editable)
    for dist, interpreter in targets:
        install = inspect_install(interpreter, dist)
        # Only in a shared environment. A dedicated venv such as ~/.scivo is
        # meant to hold a snapshot; guarding it — on the strength of a warning
        # that fires whenever a clone sits on disk — froze its MCP at an old
        # version and told the user to make it editable.
        # The server decides when the warning applies (a dedicated venv beside
        # a clone is install_note, not a warning); a warning here is the
        # recorded flip, wherever the interpreter lives.
        if dist == "co-scientist-local" and install.found and not install.editable and warning:
            # The MCP says it is a snapshot sitting over a source checkout —
            # the silent flip. Reinstalling the snapshot, which is what an
            # "update" of a git install does, would entrench exactly the state
            # the warning asks to undo. It did, once.
            ok, moved = await _restore_mcp(install, args)
            left_stale = left_stale or (ok and not moved and not args.restore_editable)
        else:
            ok, moved = await _update_one(install, args.check)
        failed = failed or not ok
        moved_any = moved_any or moved

    # The Claude Code a session runs ships INSIDE claude-agent-sdk, and
    # nothing here was moving it: the reinstall is --no-deps and the dep
    # top-up only fills what is missing, so an SDK already present stayed put
    # while `claude update` moved a binary no session ever spawns. Skipped
    # with --no-self, because then the harness's own interpreter is not this
    # command's business.
    sdk_moved = False
    if not args.no_self:
        if args.check:
            print(ui.dim(f"  {'claude-agent-sdk':20} would run: pip install --upgrade "
                         f"--no-deps claude-agent-sdk"))
        else:
            # The label FIRST, like every other step, and a warning about the
            # size. This step moves the wheel that carries the Claude Code
            # binary — 144 MB on linux-aarch64 — and printing only the result
            # left minutes of silence that read as a hang, which is how it was
            # reported (user, 2026-11-08: "저기서 멈춰있네").
            print(f"  {'claude-agent-sdk':20} "
                  + ui.dim("checking… the wheel carries the Claude Code binary "
                           "(~144 MB), so an upgrade takes a while"), flush=True)
            state, detail = upgrade_sdk(
                sys.executable,
                on_line=lambda line: print(ui.dim(f"  {'':20} {line[:100]}"),
                                           flush=True))
            paint = {"moved": ui.green, "current": ui.dim, "absent": ui.dim,
                     "failed": ui.red, "unknown": ui.yellow}[state]
            # Every state says which it was. "unknown" is printed, not
            # swallowed: a check that goes quiet when it could not run reads
            # exactly like one that passed.
            label = "could not verify: " if state == "unknown" else ""
            print(f"  {'':20} {paint(label + detail[:160])}")
            sdk_moved = state == "moved"
            failed = failed or state == "failed"

    if args.check:
        return 0

    # The clone the session actually runs is updated by git, not by pip.
    running = checkout_in_use(config)
    if running is not None:
        ok, note = pull_checkout(running)
        print(f"  {'checkout':20} {note if ok else ui.red(note)}")
        failed = failed or not ok

    if not args.no_checkout:
        pointed = point_at_checkout(config.root)
        if pointed:
            print(ui.dim(f"  {'checkout':20} {pointed}"))
            config = load(config.root)   # the verdict below must use the new config
    linked, link_output = link_skills(config)
    print(ui.dim(f"  {'skills':20} {'re-linked' if linked else link_output[:90]}"))

    after_sha, after_version = await _sha(config)
    print()
    print(f"mcp session {after_version} @ {after_sha}")
    if failed:
        print(ui.red("one or more components failed to update."))
        return 1
    # pip prints success whether or not anything moved, so the verdict comes
    # from re-reading the installs and a fresh server process, not from pip.
    if sdk_moved:
        # Said separately and first: a new bundled CLI only takes effect in a
        # NEW process, and the session that just ran this is still holding the
        # old binary. That is the step the user had to be told by hand.
        print(ui.green("updated — including the Claude Code bundled in "
                       "claude-agent-sdk."))
        print(ui.yellow("Restart the session: a running process keeps the binary it "
                        "started with, so the new CLI is not in effect until you do."))
    elif moved_any or (after_sha, after_version) != (before_sha, before_version):
        print(ui.green("updated. Restart any running scivo session to pick it up."))
    elif left_stale:
        # Not "current": a snapshot the warning asked to undo was left alone.
        print(ui.yellow("the MCP is a snapshot over a source checkout and was left as is — "
                        "run `scivo update --restore-editable` to point it back at the checkout."))
    else:
        print(ui.yellow("unchanged — everything was already current."))
    return 0


async def _shim(args) -> int:
    from .shim import serve

    serve(args.upstream, args.port, args.verbose)
    return 0


async def _providers(args) -> int:
    if args.show_example:
        print(example_text(), end="")
        return 0
    if args.init:
        written = write_example(find_root() / ".scivo" / "providers.toml")
        print(f"wrote {written}")
        print(ui.dim("  edit the REPLACE-ME values, then: scivo providers use local && scivo doctor"))
        return 0
    if args.action == "use":
        if not args.name:
            print(ui.red("which one? scivo providers use <name>"), file=sys.stderr)
            return 2
        written = set_default(find_root(), args.name)
        print(ui.green(f"this project now uses {args.name}") + ui.dim(f"   ({written})"))
        if args.name != "anthropic":
            print(ui.dim("  check it: scivo doctor   ·   back to Claude: scivo providers use anthropic"))
        return 0

    providers = load_all()
    from . import folder_trust
    for note in folder_trust.held(find_root()):
        print(ui.yellow(f"  ! {note}"))
    for name, provider in sorted(providers.items()):
        mark = ui.green("*") if name == args.provider else " "
        target = provider.base_url or "api.anthropic.com"
        print(f" {mark} {ui.bold(name):<24} {target}")
        detail = [f"model {provider.model}" if provider.model else "model: harness default"]
        if not provider.supports_effort:
            detail.append("no effort/thinking")
        if provider.auth_token_env:
            detail.append(f"token from ${provider.auth_token_env}")
        if provider.has_endpoint:
            detail.append("lean session" if provider.lean_profile else "full session")
        print(ui.dim(f"     {' · '.join(detail)}"))
        if provider.note:
            print(ui.dim(f"     {provider.note}"))
        print(ui.dim(f"     from {provider.source}"))
        # An entry that cannot work is said where entries are read, not at
        # the first turn of the session that picks it.
        from .providers import misrouted
        broken = misrouted(provider, provider.model)
        if broken:
            print(ui.red(f"     ! {broken}"))
    if len(providers) > 1:
        print(ui.dim("\n  * = what this project uses.  Change it: scivo providers use <name>"))
    if len(providers) == 1:
        print(ui.dim("\nNo providers.toml found. To add a local endpoint:"))
        print(ui.dim("  scivo providers --init          write .scivo/providers.toml"))
        print(ui.dim("  scivo providers --show-example  print it first"))
        print(ui.dim(f"  skeleton: {EXAMPLE_FILE}"))
    return 0


async def _tools(args) -> int:
    config = load()
    _, names, _ = await survey(config, with_guide=False)
    for profile in sorted(PROFILES):
        print(make_plan(names, profile).summary())
    print(make_plan(names, args.profile, read_only=True).summary())
    return 0


def _print_sessions(root, limit: int = 20) -> list:
    listed = session_rows(root, limit=limit)
    if not listed:
        print(ui.dim(f"No sessions recorded for {root} yet."))
        return listed
    for row in listed:
        print(f"  {ui.bold(str(row.index)):>4}  {ui.dim(row.session_id[:8])}  {row.when}  {row.label}")
    return listed


def _auth(subcommand: str, rest: list[str]) -> int:
    """Hand the terminal to Claude Code's own `auth` flow.

    scivo does not implement sign-in and must not: Anthropic requires it to
    complete in Claude Code. What it adds is finding the binary — a user who
    installed only scivo has Claude Code bundled inside the Agent SDK and no
    `claude` on PATH, so "run claude auth login" was an instruction they could
    not follow.
    """
    import os

    from .failures import claude_binary

    binary = claude_binary()
    argv = [binary, "auth", subcommand, *rest]
    print(ui.dim(f"→ {' '.join(argv)}"), flush=True)
    from .interrupts import restore_terminal
    restore_terminal()      # same reason as the relaunch: exec unwinds nothing
    os.execv(binary, argv)
    return 0  # not reached


def _login_state() -> str:
    import json
    import os
    import subprocess

    from .failures import claude_binary

    try:
        result = subprocess.run([claude_binary(), "auth", "status"], capture_output=True,
                                text=True, timeout=30)
        state = json.loads(result.stdout)
    except Exception as exc:  # noqa: BLE001
        return f"unknown ({type(exc).__name__})"
    import shutil
    text = (f"signed in ({state.get('authMethod')})" if state.get("loggedIn")
            else ("not signed in — claude auth login" if shutil.which("claude")
                  else "not signed in — scivo login"))
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        # auth status reports the stored login even when an API key in the
        # environment is what will actually be used.
        var = "ANTHROPIC_API_KEY" if os.environ.get("ANTHROPIC_API_KEY") else "ANTHROPIC_AUTH_TOKEN"
        text += (f" · {var} is set but is IGNORED: the plan pays unless you ask "
                 "for `--api-billing`")
    return text


async def _sessions(args) -> int:
    config = load()
    _print_sessions(config.root)
    print(ui.dim("\n  scivo resume <number>   ·   scivo -c for the most recent"))
    return 0


async def _tokens(args) -> int:
    """Numbers and tool names from the session files on THIS machine — a
    session that ran elsewhere is measured there, by this same command."""
    from . import compaction, sessions as session_log, tokens

    config = load()
    found = session_rows(config.root, limit=None)
    if not found:
        print(ui.dim(f"No sessions recorded for {config.root} on this machine."))
        return 1
    days = tokens.DAYS if args.days is None else args.days
    for line in tokens.report([(row.session_id[:8], session_log.transcript_path(row.session_id))
                               for row in found], days=days):
        print(line)
    print(ui.dim(compaction.in_force(os.environ)))
    return 0


async def _resume(args) -> int:
    config = load()
    target = args.target
    if not target:
        listed = _print_sessions(config.root)
        if not listed:
            return 1
        if not sys.stdin.isatty():
            print(ui.red("Name a session: scivo resume <number>"), file=sys.stderr)
            return 2
        target = input(ui.cyan("\n  resume which? ")).strip()
        if not target:
            return 0
    args.resume = target
    return await _chat(args)


def _carry_model(args, session_id: str, root=None) -> None:
    """Resume on the provider and model that session was using, unless told
    otherwise.

    A conversation held with a local model came back on Claude, because the
    session was rebuilt from the project default. Nothing said so, and the
    first reply simply did not fit the history it claimed to continue.

    The provider comes from what this project noted for the session
    (`sessions.remember`), not from the model's name: `local` is the name of
    every local server, so matching on it picked whichever provider was listed
    first. Only an older session, with no note, is matched by name — and when
    several providers answer to that name, that is said.
    """
    from . import sessions as session_log
    from .providers import load_all, providers_for_model

    if args.provider_reason == "--provider" or args.model:
        return
    noted = session_log.remembered(root, session_id) if root is not None else None
    if noted and noted["provider"] in load_all():
        args.provider = noted["provider"]
        args.model = noted.get("model") or session_log.last_model(session_id) or None
        args.provider_reason = f"carried over from {session_id[:8]}"
        return
    model = session_log.last_model(session_id)
    if not model:
        return
    serving = providers_for_model(model)
    if not serving:
        print(ui.dim(f"  that session used {model}, which no provider here serves — "
                     f"continuing on {args.provider}"))
        return
    pick = serving[0]
    if len(serving) > 1:
        # The project's own choice (`scivo providers use`) breaks the tie
        # before list order does.
        if args.provider in serving:
            pick = args.provider
        note = (f"that session used a model called {model!r}, and {len(serving)} providers "
                f"here have one ({', '.join(serving)}) — continuing on {pick}. If that is "
                f"the wrong one: /model <provider> (the conversation is kept), or "
                f"`scivo providers use <provider>` to make it this project's default.")
        print(ui.yellow(f"  {note}"))
        args.resume_note = note
    args.provider, args.model = pick, model
    args.provider_reason = f"carried over from {session_id[:8]}"


async def _chat(args, prompt_text: str | None = None) -> int:
    from .interrupts import quiet_echo

    # Assembling a session takes a few seconds (preflight, MCP, the endpoint
    # check) and nothing reads the keyboard during it.
    with quiet_echo() if prompt_text is None else contextlib.nullcontext():
        return await _build_and_run(args, prompt_text)


async def _build_and_run(args, prompt_text: str | None) -> int:
    config = load()
    resume_id = resolve_session(config.root, args.resume) if args.resume else None
    continue_last = False
    resumed_id = None
    if args.continue_last and not resume_id:
        newest = latest_session(config.root)
        if newest is None:
            print(ui.dim("No earlier session in this project — starting a new one."))
        else:
            continue_last = True
            resumed_id = newest
    resumed_id = resume_id or resumed_id
    if resumed_id:
        _carry_model(args, resumed_id, config.root)

    session = await build(
        config,
        profile=args.profile,
        read_only=args.read_only,
        provider=args.provider,
        model=args.model,
        effort=args.effort,
        with_guide=not args.no_guide,
        interactive=prompt_text is None,
        permission_mode=args.permission_mode,
        resume=resume_id,
        continue_last=continue_last,
        max_budget_usd=args.budget,
        add_dirs=args.add_dir,
        api_billing=bool(getattr(args, "api_billing", False)),
    )
    if session.resumed is None and continue_last:
        session.resumed = resumed_id
    if getattr(args, "resume_note", None):
        session.notes.append(args.resume_note)
    if prompt_text is not None:
        return await _run_once(session, prompt_text)

    from .repl import Repl

    repl = Repl(session, auto_control=bool(getattr(args, "control", False)))
    await repl.run()
    if repl.relaunch:
        return _update_and_relaunch(args, repl.relaunch)
    return 0


# What `scivo run` exits with. A one-shot is what a script calls, and a script
# reads the exit code, not the prose: this returned 0 whatever happened — a
# turn that ended in an API error, a budget that ran out, every write denied
# because nobody was there to approve it — so the caller carried on as if the
# work had been done (review 2026-11-10).
RUN_OK = 0
RUN_FAILED = 1        # the turn itself ended in an error
RUN_DENIED = 3        # it finished, but tool calls it needed were refused


async def _run_once(session, prompt_text: str) -> int:
    from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, query

    if session.endpoint is not None and session.endpoint.note:
        print(ui.dim(f"· {session.endpoint.note}"), file=sys.stderr)
    failed = None
    finished = False
    try:
        async for message in query(prompt=prompt_text, options=launchable(session.options)):
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, TextBlock):
                        print(block.text, end="", flush=True)
            elif isinstance(message, ResultMessage):
                finished = True
                if getattr(message, "is_error", False):
                    failed = message
    finally:
        if session.endpoint is not None:
            session.endpoint.close()
    print()
    if failed is not None:
        reason = getattr(failed, "stop_reason", None) or getattr(failed, "subtype", None) or "error"
        detail = str(getattr(failed, "result", "") or "").strip()
        print(ui.red(f"scivo run: the turn ended in an error — {reason}"
                     + (f": {detail[:300]}" if detail else "")), file=sys.stderr)
        return RUN_FAILED
    if not finished:
        # No result at all is not a success either: the stream stopped before
        # the CLI said how the turn went.
        print(ui.red("scivo run: the session ended without reporting a result"),
              file=sys.stderr)
        return RUN_FAILED
    denied = list(getattr(session.approver, "denied", None) or [])
    if denied:
        from .session import scivo_tool_label
        names = sorted({scivo_tool_label(name) for name in denied})
        print(ui.yellow(f"scivo run: {len(denied)} tool call(s) were refused, with nobody "
                        f"to ask — {', '.join(names)}.\n"
                        "  The reply above says what it could not do. Re-run in `scivo` "
                        "to be asked, or pass --permission-mode."), file=sys.stderr)
        return RUN_DENIED
    return RUN_OK


def _relaunch_argv(argv: list[str], resume: str | None, control: bool,
                   permission_mode: str | None = None,
                   model: str | None = None,
                   provider: str | None = None,
                   fresh: bool = False,
                   profile: str | None = None) -> list[str]:
    """The flags this run was started with, minus any session choice, plus the
    session to come back into and the state it was in.

    `permission_mode` and `model` are the LIVE values, which is not the same as
    the ones in argv: `/dangerously-skip-permissions` and `/model` switch them
    mid-session and neither writes argv, so an update used to hand the session
    back in whatever mode it was started in — most of the way through an
    unattended run, silently asking again (user, 2026-10-19).

    `provider` is live in the same way: `/model <provider>` switches it and
    argv does not know. Without it the session came back on a provider GUESSED
    from the model's name, and a local session returned from `/update` on the
    wrong endpoint (user, 2026-11-14). `fresh` is for a provider switched to
    and not yet spoken to: there is no conversation of its own to resume, and
    continuing the last one would hand another model's history to it.
    """
    # Only drop a flag we are about to supply: with no live value, what the
    # run was started with is still the right answer (an existing test caught
    # this — `--model opus` in argv and no switch means opus, not the default).
    replaced = {flag for flag, value in (("--permission-mode", permission_mode),
                                         ("--model", model),
                                         ("--provider", provider),
                                         ("--profile", profile)) if value}
    # Options that take a value, read off the parser: the word after one of
    # them is that value, whatever it looks like (`--model resume`).
    takes_value = {flag for action in _parser()._actions
                   if action.option_strings and action.nargs != 0 for flag in action.option_strings}
    out: list[str] = []
    skip = 0
    keep_next = False
    tokens = list(argv)
    index = 0
    while index < len(tokens):
        a = tokens[index]
        index += 1
        if skip:
            skip -= 1
            continue
        if keep_next:
            keep_next = False
            out.append(a)
            continue
        if a in ("-c", "--continue", "--control", "chat"):
            continue
        if a == "resume":
            # The subcommand a session's own last line tells you to type —
            # `scivo resume 72da1018`. Left in, it stood in front of every flag
            # appended below, none of which its subparser knows: the relaunch
            # died on "unrecognized arguments" after the update had succeeded,
            # and the session started by hand next was in the default mode
            # (user, 2026-11-16). The session is named by --resume below.
            if index < len(tokens) and not tokens[index].startswith("-"):
                index += 1
            continue
        if a == "--resume" or a in replaced:
            skip = 1
            continue
        if a.startswith("--resume=") or any(a.startswith(f"{flag}=") for flag in replaced):
            continue
        if a in takes_value:
            keep_next = True
        out.append(a)
    if resume:
        out += ["--resume", resume]
    elif not fresh:
        out.append("-c")
    if control:
        out.append("--control")
    if profile:
        # Before the subcommand's own flags and after nothing: `--profile` is
        # a top-level option, and so is everything else appended here.
        out += ["--profile", profile]
    if permission_mode:
        out += ["--permission-mode", permission_mode]
    if provider:
        out += ["--provider", provider]
    if model:
        out += ["--model", model]
    return out


def _checked_relaunch(argv: list[str], plan: dict) -> list[str]:
    """`argv` if it parses; otherwise the least that brings the session back
    as it was.

    The update has already run by the time this is used. Arguments that do
    not parse would end the relaunch on a usage message, and the session
    someone then starts by hand has lost its mode, its page and its profile —
    so whatever `_relaunch_argv` did not foresee costs the flags the run was
    started with, never the session's state.
    """
    import contextlib
    import io

    def parses(candidate: list[str]) -> bool:
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                _parser().parse_args(candidate)
            except SystemExit:
                return False
        return True

    if parses(argv):
        return argv
    plain = _relaunch_argv([], plan.get("resume"), bool(plan.get("control")),
                           permission_mode=plan.get("permission_mode"),
                           model=plan.get("model"), provider=plan.get("provider"),
                           fresh=bool(plan.get("fresh")), profile=plan.get("profile"))
    print(ui.yellow("  the arguments this session was started with did not parse for the "
                    "relaunch — coming back with the session, its mode and its profile only"))
    return plain


def _update_and_relaunch(args, plan: dict) -> int:
    """`/update`: run the update in the foreground, then replace this process
    with a resume of the same session. exec, not a subprocess, so the new
    package code is what runs — a Python process keeps the modules it
    imported, and the point of updating is to stop running them."""
    import os
    import subprocess

    cmd = [sys.executable, "-m", "scivo_harness", "update"] + (["--video"] if plan.get("video") else [])
    print(ui.dim("  " + " ".join(cmd[2:])))
    rc = subprocess.call(cmd)
    if rc != 0:
        print(ui.red("  update failed — not relaunching; fix it and run `scivo -c` yourself"))
        return rc
    argv = _relaunch_argv(sys.argv[1:], plan.get("resume"), bool(plan.get("control")),
                          permission_mode=plan.get("permission_mode"),
                          model=plan.get("model"),
                          provider=plan.get("provider"),
                          fresh=bool(plan.get("fresh")),
                          profile=plan.get("profile"))
    argv = _checked_relaunch(argv, plan)
    print(ui.dim("  scivo " + " ".join(argv)))
    # An exec unwinds nothing, so the terminal has to be handed back by hand:
    # `quiet_echo` wraps this whole session and its restore is about to be
    # skipped, and the process we exec into would then save ECHO-off as its
    # own baseline.
    from .interrupts import restore_terminal
    restore_terminal()
    os.execv(sys.executable, [sys.executable, "-m", "scivo_harness", *argv])
    return 0   # not reached


async def _trust(args) -> int:
    """`scivo trust`: the owner's yes to the settings files here that git
    tracks. Each is shown with what it would decide; the yes is for the files
    as they read now, and is kept outside the project."""
    from . import folder_trust

    root = find_root()
    waiting = folder_trust.waiting(root)
    if not waiting:
        print(ui.dim(f"  nothing under {root} is waiting for a yes: no settings file here came "
                     "with a repository, or each was already said yes to as it reads now."))
        return 0
    for rel, _path in waiting:
        print(ui.yellow(f"  ! {folder_trust.sentence(root, rel)}"))
    if not args.yes:
        if not sys.stdin.isatty():
            print(ui.red("  not applied: nobody is at this terminal to ask. "
                         "`scivo trust --yes` says yes without being asked."), file=sys.stderr)
            return 1
        try:
            answer = input(f"  Apply {'this file' if len(waiting) == 1 else 'these files'} "
                           "as they read now? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() not in {"y", "yes"}:
            print(ui.dim("  left as it was: not applied."))
            return 1
    for _rel, path in waiting:
        folder_trust.accept(path)
    left = folder_trust.waiting(root)
    if left:
        print(ui.red("  could not keep the yes for: " + ", ".join(rel for rel, _ in left)),
              file=sys.stderr)
        return 1
    print(ui.green("  applied from the next start") + ui.dim(f"   (kept in {folder_trust.store_path()})"))
    return 0


def main(argv: list[str] | None = None) -> int:
    # Last line of defence for the terminal. Every in-process path already
    # restores what it changed, but a crash, a hard SystemExit or an exec skips
    # context managers, and what gets left behind is a shell that types
    # invisibly — the one breakage a user cannot debug from inside, because
    # they cannot see what they are typing. atexit does not run on exec or
    # SIGKILL either, which is why the exec sites call it directly too.
    import atexit

    from .interrupts import restore_terminal
    atexit.register(restore_terminal)
    raw = sys.argv[1:] if argv is None else argv
    if raw[:1] in (["login"], ["logout"]):
        return _auth(raw[0], raw[1:])
    args = _parser().parse_args(argv)
    _compact_setting(args)
    try:
        args.provider, args.provider_reason = chosen_name(find_root(), args.provider)
    except Exception:  # noqa: BLE001 - resolution problems surface where the provider is used
        args.provider, args.provider_reason = args.provider or "anthropic", "default"
    handlers = {
        "status": _status,
        "doctor": _doctor,
        "trust": _trust,
        "tools": _tools,
        "providers": _providers,
        "shim": _shim,
        "update": _update,
        "setup": _setup,
        "sessions": _sessions,
        "tokens": _tokens,
        "resume": _resume,
        "run": lambda a: _chat(a, " ".join(a.prompt)),
        "chat": _chat,
        None: _chat,
    }
    try:
        return asyncio.run(handlers[args.command](args))
    except ServerUnavailable as exc:
        print(ui.red(str(exc)), file=sys.stderr)
        if isinstance(exc, SignInFailed):
            print(ui.dim("  the MCP program is running; it is the sign-in that failed — "
                         "check the key with `scivo doctor`"), file=sys.stderr)
        else:
            print(ui.dim("  the MCP server did not start — check `scivo doctor` (interpreter, key, install)"),
                  file=sys.stderr)
        return 1
    except (ConfigError, ProjectMismatch, ProviderError, SetupError, SessionLookupError) as exc:
        print(ui.red(str(exc)), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - the CLI's failures arrive as these
        message = explain(exc)
        if message is None:
            raise
        print(ui.red(message), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
