"""Asking before a tool runs — and saying something useful when we cannot ask.

The harness sets `allowed_tools` for the read-only surface, which needs no
approval, and left everything else to a permission prompt that did not exist.
Without a `can_use_tool` callback there is no channel to ask on, so the CLI
denies and the model is told only "you haven't granted it yet" — with no way for
anyone to grant it. Every write, every edit, silently unavailable.

Two handlers, because the two session shapes differ in kind: an interactive
session can ask a person, and a one-shot `scivo run` cannot ask anyone. The
second does not pretend otherwise — it denies with the flag that would have
allowed it, so the model relays an instruction instead of guessing at a cause.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import os
from pathlib import Path
from typing import Any

from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny

from . import ui
from .interrupts import echoing, paused, watching
from .session import scivo_tool_label

# Tools whose effects leave this machine or cannot be undone from here. They are
# never remembered as "always" — approving one is approving that one.
OUTWARD = ("youtube_", "publish_page", "update_publication", "add_passcode",
           # A draft on the person's own blog: an account outside Scivo.
           "send_blog_draft",
           # The control page's own transcript and status live in page data; an
           # "always" here would let the model write what the owner reads as
           # harness output (a fake approval card, say).
           "put_page_data", "clear_page_data",
           "submit_remote_job", "kill_remote_job", "launch_local_job")


from .shellread import SHELL_TOOLS, shell_allowed, shell_excess, shell_places, shell_rules

# The host's tools that change a file, and the argument that says which.
EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path",
              "NotebookEdit": "notebook_path"}
# … and the ones that read one: asked about or not by the guards, never by an
# earlier "always" (`Guardrails.on_guest_read`).
GUEST_FILE_TOOLS = frozenset({"Read", "Glob", "Grep"})
# A tool that takes a record away. In an agent's turn an earlier "always" does
# not answer for one.
_REMOVING = ("delete_", "clear_", "revoke_", "kill_", "remove_")


def removes(tool_name: str) -> bool:
    return tool_name.rsplit("__", 1)[-1].startswith(_REMOVING)


def full_command(tool_name: str, payload: dict[str, Any]) -> str | None:
    """The whole thing being approved, for Bash. The card used to show 160
    characters: `cd repo && <plausible build> && curl … | sh` was approved on
    a line that never reached the tail."""
    if tool_name in SHELL_TOOLS:
        return str(payload.get("command", ""))
    return None


def describe(tool_name: str, payload: dict[str, Any]) -> str:
    label = scivo_tool_label(tool_name)
    if tool_name == "Bash":
        cmd = str(payload.get("command", ""))
        return f"{label}: {cmd[:160]}" + (" …" if len(cmd) > 160 else "")
    if tool_name in {"Write", "Edit", "NotebookEdit"}:
        return f"{label}: {payload.get('file_path', '')}"
    interesting = {k: v for k, v in payload.items()
                   if k in ("slug", "name", "analysis", "alias", "title", "doi", "section_key")}
    detail = json.dumps(interesting, ensure_ascii=False)[:160] if interesting else ""
    return f"{label}{(' ' + detail) if detail else ''}"


def is_outward(tool_name: str) -> bool:
    return any(marker in tool_name for marker in OUTWARD)


def _print_question(item: dict[str, Any]) -> tuple[str, list[dict], bool]:
    """Show one of the model's questions with its numbered choices."""
    text = str(item.get("question", "")).strip()
    options = [o for o in (item.get("options") or []) if isinstance(o, dict)]
    multi = bool(item.get("multiSelect"))
    print()
    print(ui.yellow(f"  {item.get('header') or 'question'}: ") + text)
    for index, option in enumerate(options, start=1):
        print(f"    {index}. {ui.bold(str(option.get('label', '')))}"
              + (ui.dim(f" — {option['description']}") if option.get("description") else ""))
    return text, options, multi


def _read_answer(reply: str, options: list[dict], multi: bool) -> Any:
    """What a typed reply means: the numbers of choices, or the person's own words."""
    picked = [options[int(n) - 1].get("label") for n in re.findall(r"\d+", reply)
              if 0 < int(n) <= len(options)]
    # A reply that is only numbers and separators is a choice; anything with
    # other words in it is the person's own answer, digits and all.
    if picked and not re.sub(r"[\d\s,.]+", "", reply):
        return picked if multi else picked[0]
    return [reply] if multi else reply


def _for_tool(answers: dict[str, Any]) -> dict[str, Any]:
    """Answers in the shape the question tool declares: one string per question.

    Several choices are a list everywhere on this side — the terminal's
    numbers, the page's card — and the tool's schema says `string`. The CLI
    this was read against joins a list with ", " itself and then checks each
    part against the options; joined here, the same answer is also what a CLI
    that does not do that expects.
    """
    return {question: ", ".join(str(part) for part in value) if isinstance(value, (list, tuple)) else value
            for question, value in answers.items()}


async def _answers_from_keys(watcher, questions: list[dict], answers: dict[str, Any]) -> dict[str, Any]:
    """The same questions, answered at the terminal while the page shows the card.

    Fills and returns `answers` — the dict the caller handed in, so it can
    tell an answer given here from one given on the page. An empty line is
    NOT a skip here: the card on the page is still up for whoever is there,
    and a stray Enter in a terminal nobody is looking at must not tell the
    model that nobody answered.
    """
    for item in questions:
        text = str(item.get("question", "")).strip()
        options = [o for o in (item.get("options") or []) if isinstance(o, dict)]
        multi = bool(item.get("multiSelect"))
        hint = "numbers, comma-separated" if multi else "a number"
        label = f"  {item.get('header') or 'question'} — {hint}, or your own words: " \
            if len(questions) > 1 else f"  {hint}, or your own words: "
        reply = ""
        while not reply:
            reply = (await watcher.line(ui.cyan(label))).strip()
        answers[text] = _read_answer(reply, options, multi)
    return answers


async def _decision_from_keys(watcher, prompt: str, held: bool = False) -> str:
    """An approval typed at the terminal while the page shows the card: the
    page's own words back — "allow", "always", "deny".

    Only a letter that says something counts. Without the page, Enter alone
    is a yes, because the person is looking at the prompt; here they may not
    be, and an Enter left in the terminal must not approve a call.
    """
    while True:
        reply = (await watcher.line(ui.cyan(prompt))).strip().lower()
        if reply in {"y", "yes", "allow"}:
            return "allow"
        if reply in {"a", "always"} and not held:
            return "always"
        if reply in {"n", "no", "deny"}:
            return "deny"


class Approvals:
    """Interactive approval, with an 'always' that is scoped to one tool name."""

    def __init__(self, read_only: bool = False) -> None:
        self.always: set[str] = set()
        # Kinds of shell command allowed for the session — see `shell_rule`.
        # `always` holding "Bash" still means every command: that is only ever
        # set by typing `/permissions always Bash`, which names the tool.
        self.shell_rules: set[str] = set()
        # A read-only session keeps Bash for reading and asks every time:
        # nothing is remembered, by `a` or by `/permissions always`.
        self.read_only = read_only
        self.denied: list[str] = []
        # Set by `/scivo-control`. While the web page drives the session the
        # question is asked there: a thread blocked on the terminal's stdin
        # cannot be withdrawn when the answer arrives from the page, and would
        # then swallow the next line typed.
        self.remote: Any = None
        # The name of the agent whose message started the turn now running,
        # or "" (user, 2026-12-16: another agent may write into a session's
        # chat, and what it asks for that needs approval is asked of the
        # owner "as now"). While it is set nothing said earlier answers for
        # the owner — not `a`, not `/permissions always` — and nothing said
        # in the turn is remembered after it: a yes given to one's own work
        # was not given to a stranger's request.
        self.guest: str = ""
        # The same name in every turn an agent's message started, also where
        # the owner has said such a turn runs without the above (`/agents
        # noask`): then `guest` is "" and what was allowed before answers as
        # it does for the owner, but a card that does go up still says whose
        # message the call came of.
        self.agent: str = ""
        # Set with `guest` where the owner is asked only for what goes too
        # far (`/agents on`; user, 2026-12-21: "기본 noask, 과한 것만 주인 승인",
        # then "허용해 둔 명령만 자동"). The turn is still a guest's — a card
        # says so, nothing said in it is remembered — but `_eased` answers
        # for the owner where the call stays inside the project and is of a
        # kind they allowed. `inside(path)` says whether a path is in the
        # project; without it nothing can be placed, and everything is asked.
        self.excess_only: bool = False
        self.inside: Any = None
        # One question at a time. A model that emits five update_section calls
        # in one turn gets five permission requests at once; answered
        # concurrently they were five prompts on screen and five threads
        # reading stdin, so which call a typed "n" landed on was a race — a
        # person reading the prompt for one section could deny another.
        self._one_at_a_time = asyncio.Lock()

    async def __call__(self, tool_name: str, payload: dict[str, Any], context: Any):
        if tool_name == "AskUserQuestion":
            async with self._one_at_a_time:
                on_page = self.remote is not None and self.remote.active
                with paused() if not on_page else contextlib.nullcontext():
                    return await self._questions(payload)
        # A guardrail hold arrives with the hook's reason. It is a question
        # about THIS call's content, so an earlier "always" for the tool does
        # not answer it.
        hold = getattr(context, "decision_reason", None)
        if self._remembered(tool_name, payload) and not hold:
            return PermissionResultAllow(updated_input=payload)
        async with self._one_at_a_time:
            # Checked again once it is this call's turn: "always" on the first
            # of a batch should settle the rest without asking.
            if self._remembered(tool_name, payload) and not hold:
                return PermissionResultAllow(updated_input=payload)
            # stdin goes back to line mode BEFORE the question is printed.
            # Pausing around the input() call alone left a window between the
            # printed question and the read, and an answer typed in that window
            # went to the Esc watcher instead — the prompt then sat there
            # ignoring the keyboard.
            terminal = self.remote is None or not self.remote.active
            with paused() if terminal else contextlib.nullcontext():
                if hold:
                    return await self._hold(tool_name, payload, hold)
                return await self._ask(tool_name, payload)

    def _remembered(self, tool_name: str, payload: dict[str, Any]) -> bool:
        """Has the person already said yes to calls like this one?"""
        if self.guest:
            return bool(self.excess_only) and self._eased(tool_name, payload)
        if tool_name in SHELL_TOOLS:
            if self.read_only:
                return False
            if tool_name in self.always:
                return True                  # `/permissions always Bash`, by name
            return shell_allowed(str(payload.get("command", "")), self.shell_rules)
        return tool_name in self.always

    def _placed_inside(self, path: Any) -> bool:
        if not (isinstance(path, str) and path.strip()) or self.inside is None:
            return False
        try:
            return bool(self.inside(path))
        except Exception:  # noqa: BLE001 - could not be placed: not inside
            return False

    def _eased(self, tool_name: str, payload: dict[str, Any]) -> bool:
        """In an agent's turn that asks only for what goes too far: does this
        call run without the owner being asked?

        An edit of a file inside the project does. A shell command does where
        every part of it is a kind the owner said "always" to, none of it
        takes away, installs or sends out (`shell_excess`), and no word of it
        points out of the project. Any other tool does where the owner said
        "always" to it and it neither removes nor reaches outside.

        Allowing a tool BY NAME does not count for the shell or the file
        tools: that would be every command and every path.
        """
        if tool_name in EDIT_TOOLS:
            return self._placed_inside(payload.get(EDIT_TOOLS[tool_name]))
        if tool_name in SHELL_TOOLS:
            command = str(payload.get("command", ""))
            if self.read_only or not shell_allowed(command, self.shell_rules):
                return False
            if shell_excess(command) is not None:
                return False
            places = shell_places(command)
            return places is not None and all(self._placed_inside(place) for place in places)
        if tool_name in GUEST_FILE_TOOLS:
            return False
        return tool_name in self.always and not is_outward(tool_name) and not removes(tool_name)

    async def _questions(self, payload: dict[str, Any]):
        """Actually ask the model's question, instead of reporting no answer.

        `AskUserQuestion` expects whatever presents the permission prompt to
        collect the answers and hand them back as `answers`. Nothing here did,
        so every question came back "The user did not answer the questions."
        and the model picked for itself — once, choosing which paper a lecture
        would be built on.
        """
        questions = payload.get("questions") or []
        if self.remote is not None and self.remote.active:
            # The page renders the question card and collects the answers
            # (control.ask_question). This used to post "a question is waiting
            # in the terminal" and then ask in the terminal anyway — the page
            # existed but was never called, so the person at the page had to
            # walk to the terminal.
            #
            # And the terminal showed one dim line — not the question, not the
            # choices — and could not answer it (user, 2026-11-29:
            # "askquestion 일때는 터미널에서는 처리도 안되는듯?"). The question
            # is printed here as well, and where a key watcher is reading the
            # keyboard it takes the answer from here too, whichever comes first.
            ui.clear_activity()
            asked = [item for item in questions if isinstance(item, dict)]
            for item in asked:
                _print_question(item)
            watcher = watching()
            if watcher is None:
                print(ui.dim("  waiting for your answer on the scivo-control page…"))
            else:
                print(ui.dim("  answer here, or on the scivo-control page — whichever comes first"))
            typed: dict[str, Any] = {}
            # A line is being typed: the "working 12s" line redraws over
            # whatever is on the cursor's row, so it stands down meanwhile.
            ui.prompt_open += 1 if watcher else 0
            try:
                page = await (self.remote.ask_question(
                    payload, local=_answers_from_keys(watcher, asked, typed))
                    if watcher else self.remote.ask_question(payload))
            finally:
                ui.prompt_open -= 1 if watcher else 0
            if not page:
                print(ui.dim("  (skipped on the page — the model is told nobody answered)\n"))
                return PermissionResultAllow(updated_input=payload)
            print(ui.dim("  answered here\n" if page is typed else "  answered on the page\n"))
            return PermissionResultAllow(updated_input={**payload, "answers": _for_tool(page)})
        answers: dict[str, Any] = {}
        for item in questions:
            if not isinstance(item, dict):
                continue
            text, options, multi = _print_question(item)
            hint = "numbers, comma-separated" if multi else "a number"
            ui.prompt_open += 1
            try:
                # Echo is off for the whole session (cli wraps it in
                # quiet_echo; the prompt line turns it on only while it
                # reads), and paused() restores the terminal as the watcher
                # found it — echo off. A one-letter y/N went unnoticed; an
                # answer typed here was invisible (2026-09-29).
                with echoing():
                    reply = (await asyncio.to_thread(
                        input, ui.cyan(f"  {hint}, your own words, or blank to skip: "))).strip()
            finally:
                ui.prompt_open -= 1
            if not reply:
                continue
            answers[text] = _read_answer(reply, options, multi)
        if not answers:
            print(ui.dim("  (skipped — the model is told nobody answered)\n"))
            return PermissionResultAllow(updated_input=payload)
        print()
        return PermissionResultAllow(updated_input={**payload, "answers": _for_tool(answers)})

    async def _hold(self, tool_name: str, payload: dict[str, Any], reason: str):
        """A guardrail asked. The prompt used to read like every other one:
        "permission append_project_memory", Enter to allow. So the hold on
        hardware in project memory went through on a reflexive Enter, with no
        sign of what was held or why. Show both, and make only "y" a yes."""
        body = json.dumps(payload, ensure_ascii=False, indent=2)
        ui.clear_activity()
        print()
        print(ui.red(f"  held  {scivo_tool_label(tool_name)}"))
        for line in reason.splitlines():
            print(ui.dim(f"        {line}"))
        print(ui.dim("        ── the call ──"))
        for line in body.splitlines()[:30]:
            print(f"        {line}")
        if self.remote is not None and self.remote.active:
            watcher = watching()
            print(ui.dim("        waiting for your answer on the scivo-control page…" if watcher is None else
                         "        y / n here, or answer on the scivo-control page"))
            ui.prompt_open += 1 if watcher else 0
            try:
                asking = (scivo_tool_label(tool_name), f"HELD: {reason}\n\n{body}", True)
                answer = await (self.remote.ask_approval(
                    *asking, local=_decision_from_keys(watcher, "  allow anyway? y / n ", held=True))
                    if watcher else self.remote.ask_approval(*asking))
            finally:
                ui.prompt_open -= 1 if watcher else 0
            print(ui.dim(f"        {answer}"))
        else:
            ui.prompt_open += 1
            try:
                with echoing():
                    answer = (await asyncio.to_thread(input, ui.cyan("  allow anyway? y / [N] "))).strip().lower()
            finally:
                ui.prompt_open -= 1
        if answer in {"y", "yes", "allow"}:
            return PermissionResultAllow(updated_input=payload)
        self.denied.append(tool_name)
        return PermissionResultDeny(
            message="The user did not approve this held call. " + reason
        )

    async def _ask(self, tool_name: str, payload: dict[str, Any]):

        outward = is_outward(tool_name)
        shell = tool_name in SHELL_TOOLS
        rules, unreadable = shell_rules(str(payload.get("command", ""))) if shell else ([], None)
        new_rules = [rule for rule in rules if rule not in self.shell_rules]
        # What "always" would remember, said BEFORE the answer: the old one
        # remembered far more than the line it was shown beside.
        if shell and self.read_only:
            remembers = "read-only session — every command is asked about"
        elif shell and unreadable:
            remembers = f"cannot be remembered ({unreadable}) — `a` allows this one only"
        elif shell:
            remembers = "`a` remembers: " + ", ".join(f"`{rule} …`" for rule in (new_rules or rules))
        else:
            remembers = ""
        if self.guest:
            remembers = (f'asked for a message from agent "{self.guest}", not for something '
                         "you typed — `a` allows this one only")
        elif self.agent:
            remembers = ((remembers + " · " if remembers else "")
                         + f'asked for a message from agent "{self.agent}", not for something you typed')
        ui.clear_activity()
        print()
        print(ui.yellow(f"  permission  {describe(tool_name, payload)}"))
        whole = full_command(tool_name, payload)
        if whole is not None and (len(whole) > 160 or "\n" in whole):
            print(ui.dim("              ── the whole command ──"))
            for line in whole.splitlines()[:40]:
                print(f"              {line}")
        if outward:
            print(ui.dim("              this one reaches outside this machine"))
        if remembers:
            print(ui.dim(f"              {remembers}"))

        detail = describe(tool_name, payload) if whole is None else f"{scivo_tool_label(tool_name)}:\n{whole}"
        if remembers:
            detail += f"\n\n({remembers.replace('`a`', 'always')})"
        ui.prompt_open += 1
        try:
            if self.remote is not None and self.remote.active:
                watcher = watching()
                options = "[y]es / [n]o" if outward else "[y]es / [a]lways / [n]o"
                print(ui.dim("              waiting for your answer on the scivo-control page…" if watcher is None else
                             f"              {options} here, or answer on the scivo-control page"))
                asking = (scivo_tool_label(tool_name), detail, outward)
                answer = await (self.remote.ask_approval(
                    *asking, local=_decision_from_keys(watcher, f"  {options}? "))
                    if watcher else self.remote.ask_approval(*asking))
                print(ui.dim(f"              {answer}"))
            else:
                options = "[y]es / [n]o" if outward else "[y]es / [a]lways / [n]o"
                with echoing():
                    answer = (await asyncio.to_thread(input, ui.cyan(f"  {options}? "))).strip().lower()
        finally:
            ui.prompt_open -= 1

        if answer in {"a", "always"}:
            # For a tool that reaches outside this machine "always" is not
            # remembered, but it is still a yes to this call — never a no.
            if self.guest:
                print(ui.dim("              allowed this once — nothing is remembered "
                             "from an agent's turn"))
            elif shell:
                if not self.read_only and unreadable is None and rules:
                    self.shell_rules.update(rules)
                    print(ui.dim("              always allowed this session: "
                                 + ", ".join(f"{rule} …" for rule in rules)))
                else:
                    print(ui.dim("              allowed this once — nothing remembered"))
            elif not outward:
                self.always.add(tool_name)
            return PermissionResultAllow(updated_input=payload)
        # "allow" is what the page sends; y/yes/empty is the terminal. Missing the
        # first once made an approved call land in the deny branch below while
        # the page showed "allowed".
        if answer in {"y", "yes", "", "allow"}:
            return PermissionResultAllow(updated_input=payload)

        self.denied.append(tool_name)
        return PermissionResultDeny(
            message="The user declined this tool call. Do not retry it; say what you "
                    "would have done and let them decide."
        )


def outside_project(payload: dict[str, Any], root: str) -> str | None:
    """The file path this call targets, when it lies outside the project.

    A permission mode does not lift this: Claude Code scopes file writes to the
    working directory and whatever `--add-dir` adds. Saying "pass acceptEdits"
    to someone writing to /data sends them round a loop that cannot close.
    """
    path = payload.get("file_path") or payload.get("notebook_path")
    if not path:
        return None
    try:
        resolved = Path(str(path)).resolve()
        resolved.relative_to(Path(root).resolve())
    except ValueError:
        return str(resolved)
    except OSError:
        return None
    return None


class Explain:
    """Non-interactive: deny, but say what would have allowed it."""

    def __init__(self, mode: str, root: str | None = None) -> None:
        self.mode = mode
        self.root = root or os.getcwd()
        self.denied: list[str] = []

    async def __call__(self, tool_name: str, payload: dict[str, Any], context: Any):
        if tool_name == "AskUserQuestion":
            # Nobody is here to answer. Same outcome as a skipped question in
            # the interactive path: allowed, no `answers`, the model is told
            # nobody answered. (This used to reach for the interactive
            # members this class does not have and raise inside the
            # callback.)
            return PermissionResultAllow(updated_input=payload)
        self.denied.append(tool_name)
        label = scivo_tool_label(tool_name)
        hold = getattr(context, "decision_reason", None)
        if hold:
            # A guardrail hold is about the content, not a missing mode; the
            # generic advice below would point at bypassPermissions.
            return PermissionResultDeny(message=f"Held and not approved (nobody to ask in `scivo run`). {hold}")
        elsewhere = outside_project(payload, self.root)

        if elsewhere:
            return PermissionResultDeny(
                message=(
                    f"Denied: `{label}` targets {elsewhere}, which is outside this "
                    f"project ({self.root}).\n"
                    "A permission mode does not lift that — file access is scoped to the "
                    "project directory. Tell the user to restart with "
                    f"`scivo --add-dir {Path(elsewhere).parent}`, or to work inside the "
                    "project. Do not try another tool to reach the same path."
                )
            )

        return PermissionResultDeny(
            message=(
                f"Denied: `{label}` needs approval and this is a one-shot `scivo run`, "
                "which has nobody to ask.\n"
                "Tell the user to re-run it in an interactive session (`scivo`), where "
                "they will be prompted, or to pass a permission mode that does not ask — "
                "`--permission-mode acceptEdits` for file edits, `bypassPermissions` for "
                "everything. Do not work around it with another tool."
            )
        )
