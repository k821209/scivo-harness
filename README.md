# scivo-harness

A command-line harness for the Scivo research co-scientist, built on the
[Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview).

```bash
scivo setup --key csk_…    # wire this directory to a Scivo project
scivo                      # interactive session
scivo status               # the session-start protocol, printed. No model call, no cost
scivo doctor               # check the wiring
scivo tools                # what each tool profile loads
scivo run "..."            # one prompt, non-interactive
scivo providers            # configured model endpoints
scivo doctor               # the wiring, and what pays for a session
scivo --api-billing        # let an exported API key pay (metered); off by default
/doctor                    # the same billing answer from inside a session
scivo update               # update scivo + the MCP, re-link skills
scivo update --video       # …and the vh video toolkit, on a machine that has it
/update                    # from inside a session: leave, update, come back into it
                           #   (same session, control page, permission mode and model as you left it)
scivo sessions             # this project's sessions, newest first, with their titles
scivo resume [N | id]      # continue one: its number above, or the start of its id
scivo -c                   # continue the most recent session
```

Sessions are named by the number `scivo sessions` shows or by the first few
characters of the id. `/session` inside a session prints its id, and leaving
prints the command that resumes it.

Resuming prints the last two exchanges of the conversation it is joining, so
you can see which one you got. They are printed the way the live session
printed them — your lines at the prompt, replies flush-left with their own line
breaks — and anything too long to show is cut by lines, with a count of what
was left out. (They used to be squashed into one dim run-on line each and cut
at 240 characters, which turned a conversation into a log file.) It comes back
on the model that session was using — a conversation held with a local model does not resume on Claude.
`--provider` or `--model` overrides that.

Inside a session, `/scivo-control` drives it from a web page — see below.

## Why this exists

A Scivo project already works under a general coding agent: an MCP server, 28
skills, and a `CLAUDE.md` that asks the agent to follow a protocol. The protocol
is the problem. `project_guide` states it as a numbered list and then says, in
several places, that it is the step most often skipped — because a request to a
model is not a property of the session.

This harness makes four of those things structural instead.

**The session-start protocol runs before the first token.** `preflight.py`
speaks MCP directly — `whoami`, project memory, the playbook, decisions, every
paper's open comments and triage and requirement violations and citation
findings, the servers registry, datasets, open to-dos — and the results go into
the system prompt as facts. The model does not decide whether to look. A
project-id mismatch between `CLAUDE.md` and `.mcp.json` stops the session rather
than producing a warning nobody reads.

**Rules that were prose become hooks.** Each one in `guardrails.py` corresponds
to a failure the guide documents as having actually happened:

| Rule | Action |
|---|---|
| `ssh … nohup` — a remote job with no run record | denied, with `submit_remote_job` named |
| the same, with `# setup` (or `# manual`) on the first line, or `# allow-untracked` anywhere | held for the user: it runs only on a yes, and the question says there will be no run record |
| `pgrep -f` / `pkill -f` over ssh — the pattern matches the ssh line carrying it | denied, with the bracketed-pattern fix |
| a memory write containing an IP, GPU model, core count or conda env | held for the user — machines belong in the servers registry |
| the second analysis-shaped shell command in a session | a reminder that this is where provenance is lost |
| the same MCP tool called with the same arguments three times in one turn | denied, with the result it returned handed back; three refusals in one turn, of any calls, stop the turn |
| the same Bash command printing the same output three times in one turn, nothing new run in between | the fourth is denied, with the output handed back — a `tail log` whose output moves is watching a job and is left alone |
| the same Bash command five times in one turn, its output changing | nudged to `Monitor` with an until-loop for polling |

**The tool surface is pruned — for correctness, not for context.** The scivo
server exposes 234 tools. `--profile` drops whole domains, so they are absent
from the model's tool list rather than merely denied:

| profile | domains it carries |
|---|---|
| `full` | paper, materials, analysis, pipeline, deck, video |
| `paper` | paper, materials, analysis, pipeline |
| `writing` | paper, materials |
| `analysis` | analysis, pipeline |
| `deck` | deck, materials |
| `video` | video, materials |
| `pipeline` | pipeline |
| `manuscript`, `figures`, `references`, `review`, `export`, `study` | one part of the paper domain each |
| `materials` | materials |
| `project` | the project-level tools alone (decisions, discussion, feedback, the guide) |
| `none` | nothing of this server |
| `--read-only` | any of the above, minus every writing tool |

Profiles add up: `--profile video+pipeline`, or `/profile +pipeline` in a
session to add one beside what is loaded (the conversation continues, and
`/update` comes back on it). `/tools <word>` finds a tool by name and says
whether it is loaded and which profile loads it.

`materials` is its own domain: uploading a reference image, a clip, a
briefing document is what materials are for, so a video or a deck session
carries them. The video profile no longer drags in the paper tools you do
not need to upload a video. `generate_image` is filed under paper but the
video and deck profiles borrow it: a chunk's keyframes are made with it
before the chunk is generated.

Measured, so the claim is not guesswork: the prefix costs **33,188 tokens at
`full` and 31,263 at `analysis`** — dropping 142 tools saves about 1,900, not the
28,800 their raw schemas weigh. The CLI already defers MCP tool schemas behind
its own tool search, so pruning is not a context lever. What it buys is a
smaller wrong-tool surface, and `--read-only` buys a guarantee: a session that
cannot write is one that cannot claim to have written.

A tool matching no known domain is kept, so a tool added upstream is never
dropped silently.

**There is no other bug channel.** "개발자한테 보내줘" can only mean
`report_feedback`, because nothing else is wired in. A report meant for Scivo
once went to Anthropic and the user found out only when it never appeared in the
Feedback tab.

## A finished background job gets picked up

A `Monitor`, or a background task the model started, finishes while the prompt
sits empty. The notification is printed the moment the CLI delivers it — and
since 2026-11-03 it is also **offered**, so the model can pick the work back up
instead of waiting to be asked:

```
  task b51wc35va completed
  pick it up? [y/N, or say what you want instead]
```

One prompt does both jobs. A bare yes (`y`, `ok`, `ㄱㄱ`, `확인`) starts the
turn; any other words become the turn instead — the notification is already in
the conversation, so there is nothing to repeat; an empty line declines.
Whatever was half-typed when the task finished arrives as the offer's default
rather than being lost with the cancelled prompt, and several notifications at
once are one offer, not one each.

**On the scivo-control page the offer is a question card**, with the same two
choices and the same freedom to type something else instead; the terminal is
not asked while the page is up, so there is nothing to walk back to.

**Only this session's own tasks are offered**, and "own" means this session
watched the task START — a `TaskUpdatedMessage` saying running or queued.
Anything else is printed with what it claims and left alone. A notification
that says "pick the work back up" about a task this session never started is an
instruction to invent a result, and four of them arrived before any check
existed.

A completion for a FOREGROUND call is not an offer either, however much it is
this session's own: its result came back inside the turn, so "carry on with it"
is a loop. Five such notices arrived naming this session's own tool
descriptions verbatim. A real background task writes an output file; a
foreground call does not, and that is the line.

The notice's own `session_id` is not the test, though it looked like one: a
completion naming a task that exists nowhere on this machine arrived carrying
THIS session's id and was announced as its own work (2026-11-04). A field that
says what you want to hear is not a filter. When a notice is refused, the line
says why, so a feature that goes quiet does it out loud.

```
/notify ask            print it and ask — the default
/notify always         start the turn without asking
/notify off            print it and wait for me to say something
```

`SCIVO_NOTIFY=off|ask|always` starts every session that way. `ask` is the
default deliberately: a turn spends tokens and may call tools, and that is
worth choosing rather than inheriting. With `SCIVO_PROMPT_STYLE=simple` a
notification landing while the prompt is already open waits for the next Enter
— a thread reading stdin cannot be withdrawn.

## A finished remote job comes back on its own

`submit_remote_job` returns, the job runs for eleven minutes on a compute
server, and the row is closed when it ends — by the job's own self-report, by a
poll, or by the stale sweep. The session used to learn none of that: the only
ways to find out were to block on `wait_for_run` or to keep asking, and an
agent that had asked a minute earlier told its user a finished job was still
running.

Each run now records the MCP client that created it (the MCP process is the
session), and the harness follows its own runs with `run_notices` — starting
when a run-creating tool is actually called, stopping the moment nothing of
its own is open, and holding nothing while it waits. A close arrives like a
finished background task: printed at once, then offered, with `exit_code` and
the log path. An `exit_code` of -2 says so loudly, because it means only that
the process is gone and nothing recorded whether it worked.

`/notify off` silences the offer for runs as well as tasks. Following costs one
MCP call every 30 seconds, and only while one of this session's runs is open.

## A compaction leaves something behind

When the conversation is compacted, the detail is gone for good and Claude
Code's own summary lives only in this machine's transcript. Before that
happens, the session is asked to write a handoff to Scivo —
`log_activity(title="session handoff — …")`, ten lines of facts: what shipped,
what is still open with the id that finds it again, and the one thing to read
first. It lands on the project's Activity tab, so it is visible in the
dashboard, searchable per project, and reachable from another machine. That is
what it adds; the transcript keeps everything else.

```
/handoff               write one now
SCIVO_HANDOFF=off      stop asking before a compaction
```

It is asked for, not scraped. The summary itself is reachable only as an
untyped `user` message beginning "This session is being continued…", and a
string match on a private format is how an archive quietly stops filling. The
hook prints a line when it fires, so "the hook never ran" and "it ran and was
ignored" stay different problems.

## Switching models, inside a session

```
/model                 the numbered menu: every Claude model and every provider
/model 3               pick the third line of that menu
/model sonnet          by name — the conversation continues
/model claude-opus-5   by exact id, listed or not (a model released today works)
/model local           a provider from providers.toml — starts a new conversation
```

`/model ` also completes the names at the prompt, so the choices are there
without printing the menu first.

Claude models change in place. The same session, with its history, carries on
under the new model. A different provider cannot: the endpoint belongs to the
Claude Code process, so switching restarts it, and scivo says it is starting a
new conversation rather than trying to carry Claude's history onto a local
server. `scivo providers use <name>` makes a provider this project's default.
Local turns show "local model" instead of a price — Claude Code prices even
models it does not know. A claude.ai subscription shows "claude.ai · on your
plan" for the same reason: the CLI's per-turn dollar figure is what an
equivalent API call would cost, and that is not what the plan is billed for.
The dollar figure only appears when the session is API-billed —
`ANTHROPIC_API_KEY` in the environment, or a gateway provider with its own
token.

## When the typed line looks wrong

Inside GNU screen the input line can draw one column off: the cursor eats a
character and the completion menu lands on the text. Only the drawing is
wrong — what you typed still runs. Observed in screen 4.09.01 at ko_KR.utf8,
and not in the macOS Terminal with the same build, so it is the terminal
rather than the harness. If it happens:

```bash
SCIVO_PROMPT_STYLE=list scivo     # completions listed below the line, no floating menu
SCIVO_PROMPT_STYLE=simple scivo   # plain input(): nothing is redrawn at all
```

Everything else works the same; `scivo status` lists the commands the menu
would have offered. Put the one that behaves in your shell profile.

## Permissions, inside a session

By default each tool that changes something asks first: `[y]es / [a]lways /
[n]o` in the terminal, or buttons on the `/scivo-control` page. When a model
fires several calls at once, the questions come one at a time, and answering `a`
on the first settles the rest. You can change this without restarting:

```
/permissions                         show the mode and what is always allowed
/permissions always update_section   stop asking for one tool, this session
/permissions always -update_section  ask for it again
/permissions auto                    a classifier approves or refuses each call
/permissions acceptEdits             file edits run; everything else asks
/permissions plan                    read and plan only
/permissions default                 back to asking
/dangerously-skip-permissions        ask for nothing        (… off to ask again)
```

While asking is off, the prompt reads `scivo[skip]›`, and it shows `[auto]`,
`[edits]` or `[plan]` for the other modes, so you can always see that you are
not in the default. `--permission-mode` sets the same thing at launch.

Two things do not change with the mode:

- **The guardrails still apply.** A raw `ssh … nohup` and a remote `pkill -f`
  are blocked even under `/dangerously-skip-permissions`. They are hooks that
  run before any permission decision.
- **Tools that reach outside the machine are approved one call at a time.** This
  covers YouTube uploads, `publish_page` and remote jobs. `always` refuses them.
  The one way to stop asking about them is `/dangerously-skip-permissions`,
  which says so when you turn it on.

Every session is launched with bypass made *available*, via the CLI's
`--allow-dangerously-skip-permissions`, but not turned on. Without that the CLI
refuses to switch to it mid-session.

## Reading the tool lines

Each tool call is numbered and stamped when it starts, and closed when it
returns:

```
  #7 21:45:27  Bash  ssh node2 'docker exec comfyui-h3 …
  #7 done in 94.2s
  #8 21:47:01  Bash  ssh node2 'docker exec comfyui-h3 …
```

Four identical `ssh` lines in a row used to give no way to tell a call still
running from one the model had reissued. An open number is a call still in
flight. A `blocked after` line (yellow) is a soft refusal the model can
rephrase — a Claude Code policy like `sleep N` chained to a command, or a
permission you declined — and `failed after` (red) is a real error.

When nothing has printed for two seconds, a line keeps count:

```
  ⠹ working 47s  ·  esc to stop
```

It appears while the model thinks and while a slow tool runs, and the next
real output wipes it — so a quiet session is never ambiguous between working
and hung.

## When the model asks you something

Claude Code's question tool expects whatever shows permission prompts to
collect the answers. Nothing here did, so every question came back to the
model as "The user did not answer the questions" and it decided alone — once,
which paper a lecture would be built on. Now the question is asked:

```
  논문 선택: 어느 논문으로 발표를 준비할까요?
    1. A. Meconopsis — SRA 공개데이터라 재현 가능
    2. B. Fagopyrum — 그림이 적음
  a number, your own words, or blank to skip:
```

Type a number, several numbers for a multi-choice question, or your own words
— an answer that is not one of the options is passed through as written.
Blank skips, and the model is told nobody answered. In `scivo run` the tool is
refused with instructions to put the question in its answer instead.

While `/scivo-control` is on, the question is a card on the page AND is
printed in the terminal, choices and all; whichever answers first — a number
or your own words here, or the card — is the answer, and the card then says
it was answered in the terminal. A permission works the same way (`y`, `a`,
`n` here, or the card). Enter alone does nothing in that state: the person
who can see the question may be at the page, and a stray key in a terminal
nobody is watching must not skip it or approve a call.

## Context, inside a session

```
/context      what fills the window right now, by category
/compact      summarise the conversation and carry on with a shorter one
/clear        start a fresh conversation, when the old one no longer fits
```

**Esc stops the turn that is running** — in the terminal, and on the page,
where the Stop button does the same. Keys pressed during a turn are not lost:
they open the next prompt already typed.

Every turn ends with the percentage used, and the line turns yellow as the
auto-compact threshold approaches. Compacting sends the whole conversation to
the model, so a conversation already past the window cannot be compacted out of
it — `/clear` is the way out, and the old conversation stays in
`scivo sessions`.


## Where a session's tokens go

Every call re-reads the whole conversation, so how large it may grow before it
is summarised is most of what a long session uses. scivo starts Claude Code
with a 500k window on Anthropic's models (`CLAUDE_CODE_AUTO_COMPACT_WINDOW`),
which compacts at about 467k.

```
scivo --compact-at 250k      this run: 400000, 1M … or `off` to leave it to Claude Code
SCIVO_COMPACT_AT=250k        every run from this shell
/context                     the threshold in force, inside a session
```

Why 500k: a summary is where detail is lost, and that loss is the one thing
the measurements below do not count. Two sessions' own calls were replayed
under other windows (2026-12-12). Against a 400k window, 300k used 12–13% less
and compacted 1.6 times as often; 250k 16% less and 2.4 times as often; 200k
no less than 250k, 4.5 times as often; 1M 81–91% more. After a compaction
about 110k comes straight back (the prompt, the tools, the summary), so below
250k the summaries cost what the shorter context saves. 300k was the default
until 2026-12-20; replayed again that day, 500k uses about 29% more than 300k
and compacts less than half as often. `scivo --compact-at 300k` is the earlier
default. A window you exported yourself is left alone,
a provider with its own endpoint keeps the window its server reports, and
anything other than the default is said when the session starts.

```
scivo tokens                 this project's sessions on this machine, last 14 days
scivo tokens --days 3        (0 for all time)
/tokens                      the session you are in
```

The counts exist only in the file Claude Code keeps beside each conversation,
on the machine the session ran on; the web page's log carries turns and a
dollar figure that is 0 on a subscription. So a session is measured where it
ran. The report gives calls, prompts, use by kind (cache read, cache write,
output), context sizes, compactions and the context before and after them,
whole-context rewrites after a pause, calls per prompt, tool searches, and
what calls were for — numbers and tool names, never what was said. One unit is
one uncached input token; the weights are the ratios of the published prices,
not a bill.

A session is also told to load its tools in groups: a `ToolSearch` is a whole
call, every loaded tool is dropped again at a compaction, and in one research
session 34 of 88 searches fetched a single tool. `scivo tokens` shows whether
that is followed (searches per compaction, tools named per search). Marking
the most-called tools to load from the start was measured and costs more than
it saves, so it is not done.

## Driving a session from the web — `/scivo-control`

Inside a running `scivo`, type `/scivo-control`. It prints a link, and the
page also appears in a dock in the dashboard. Open it on any device you are
signed in on, and the same local session is driven
from there: send messages, watch replies stream in, answer tool approvals with
buttons, and press **Stop** to interrupt a turn. The terminal keeps working at
the same time, and anything typed there shows up on the page too.
`/scivo-control off` unpublishes the page, and so does leaving `scivo`.

```
scivo› /scivo-control

  scivo-control on
  open      https://co-scientist-5af1a.web.app/p/<project>/<pub>
            open it from the dashboard's dock, or this link while signed in
            it opens for you and nobody else — no code to type or forward
```

Leaving the page on a phone and coming back re-opens the live subscriptions
and re-reads the session's heartbeat, so a suspended tab does not come back
reading "disconnected" on a session that is running fine.

A message sent while a turn is running is shown at once, over the message
box, as waiting — it used to sit as "sending…" for as long as the turn took,
which reads as a lost message (see "Messages sent while a turn is running").
When the page opens it posts the last few exchanges of the session, so a page
opened mid-conversation — or after `scivo -c` — shows what it is joining
rather than an empty log.

**Everything still runs on your machine.** The page is only a window onto it:
the tools, the shell and the files are local, and so is the Claude login.

**Local images render.** A `![](path/to/screenshot.png)` in the model's
reply is inlined as a data URI on the way to the page (downscaled to fit
500 KB each, 1.5 MB per message; what still does not fit is left with a size
note). The page runs on an https origin and cannot fetch file:// paths, so
without this a shot the model referenced was just a broken-image icon.

**Local videos play.** The same line with a video — `![](path/to/clip.mp4)`,
also .m4v, .webm, .mov, up to 300 MB a file — is uploaded to the project's
storage under the session's page and played where it was written: the reply
says "uploading video" until it is there, and says why if it could not be
shown. It needs the Scivo MCP at v0.1.20261129 or later. The upload runs on a
connection of its own, so the session goes on reading what is typed; the
videos of a session are removed when the next session starts on the page, so
one worth keeping goes to Materials. Both follow one rule about which files
may go: under the project, or a directory given with `--add-dir`.

**The page renders what the model writes.** Markdown comes out with tables,
code highlighting and Korean text, and slash commands complete from a menu
just as they do in the terminal. An `html` code block also gets a live preview.
That preview sits in a `sandbox=""` iframe, so scripts are off and it has no
origin. A lone `~` stays a tilde, because in research text it means
"approximately"; strikethrough needs `~~`.

**It is for one person driving their own session.** The page is published as
`kind="control"`, and the dashboard signs the project owner in from their own
login, stamping every response `reviewer: "owner"` — the only label this side
acts on. Page code cannot forge it; the server puts it there. No passcode is
minted, so there is nothing to type and nothing to forward: anyone else
opening the link has no way in. Codes issued by earlier versions are revoked
the next time `/scivo-control` starts.

Which also means: whoever is signed in to the dashboard on that device can
type into a shell on your machine, on your Claude account. Sign out on a
device you share.

**The page runs in the dashboard's origin, and it can send the agent
instructions.** That combination is why model output is never trusted as
markup. All markdown goes through DOMPurify with `style`, form and embedding
elements removed. HTML is shown only inside the sandboxed preview, and this code
creates that iframe after sanitizing, so model output cannot edit the sandbox
attribute. Without those two steps, a prompt injection that got script onto the
page could write a message the agent would then carry out.

**How it works.** No new server is involved. It uses `publish_page`: the page
reads a head doc and fixed-size transcript chunks, and writes to three fixed
response docs (inbox, approvals, control). The harness reads and writes those
over MCP.

The page **subscribes** to the head and to every transcript chunk that can still
change. It also subscribes one chunk ahead, before that chunk exists, so the
first event of a new chunk arrives without waiting on the head. The harness
cannot subscribe, because it reaches Firestore only through MCP calls, and the
server answers those one at a time in about 60 ms. So it polls the response
docs: every 0.15 s while the session is busy, every 0.5 s after a minute of
quiet. Measured on the live dashboard, median of five runs each:

| | before (polling both ways) | now |
|---|---|---|
| web send → terminal receives | 546 ms | 195 ms |
| web send → confirmed on the page | 1806 ms | 424 ms |
| typed in the terminal → on the page | 959 ms | 187 ms |

A message sent from the page also shows immediately, dimmed, and is replaced
once the session takes it. What remains on the web → terminal path is the
poll interval plus one MCP call. Removing that would need a subscription on the
harness side.

## When a session stops answering

**First look for a card.** A session that has asked something on the page —
a finished run to pick up, a tool to approve, a question from the model — is
waiting for the answer. Until 2026-11-19 it read nothing else while it waited:
a "run … finished — pick it up?" card went up at 23:19, and nine hours later
its owner's `/update` and "진행확인", typed into the box under it, got silence.
The terminal drew no prompt. The card was 78 events up a log of 310, on a page
that loads the last forty. That was the "frozen session" of two mornings
running (CRE_genemodel), and the session was never frozen.

Now a bar over the message box says the session is waiting and goes to the
card, wherever it is in the log; the page loads that card even when it is far
back. And the pick-it-up card is one way to answer, not the only one: a
message typed in the box, or a line typed at the terminal (which now has its
prompt), takes the card down and is acted on.


A session that stops leaves a record, and the next session in the project says
what it was — on the terminal, on the page, and to the model, so "what
happened?" has an answer. The transcript cannot give one: a session whose own
loop has stopped writes nothing, and a hung session and an idle one are the
same file.

```
! The session before this one (pid 3595341, started 11-18 08:43 UTC) was ended
  from outside at 11-18 08:43 UTC by SIGHUP — its terminal went away: the window
  was closed, or the connection that held it (ssh from a machine that slept or
  lost its network) was dropped. A session that has to outlive its terminal is
  started inside tmux or screen.
```

Three ends are told apart: a signal (the terminal going away, a `kill`); the
loop stopping while the process lives, with where the main thread was standing
— `sys.stdout.write(…)` when the terminal had stopped taking output (Ctrl-S, a
frozen window); and a process that is simply gone. The record is
`.scivo/pulse/<pid>.json` in the project: times, a process id, source
positions. It is removed when a session ends as it should.

**A terminal that stops reading no longer stops a session that has a page.**
A terminal nobody reads takes about 8 KB and then every print waits — in the
session's own loop, so the heartbeat, the inbox and the turn waited with it,
and one long reply was enough. Now, when the loop has stood for 30 seconds on a
terminal that takes no output (paused with Ctrl-S, a frozen window) and a
control page is up, the session lets go of the terminal and carries on for the
page; the page says so. When the terminal reads again it gets its output back,
with one line saying from when to when it showed nothing. What was printed in
between is on the page and in the transcript. Without a page nothing changes:
a paused terminal pauses the session, as it always did.

**A session still dies with the terminal it was started in.** Close the ssh
window, or let the laptop that holds it sleep, and the session is hung up with
the connection (SIGHUP) — the page then shows no heartbeat and a message typed
there is read by nobody. Start it inside `tmux` or `screen` on the machine that
runs it.

**Inside GNU screen, two ordinary things stop a window's program** (measured,
screen 4.09, 2026-11-18 — the session in the report above was running in one):

- **Scrollback.** `Ctrl-A [` (or `Ctrl-A Esc`) to read back up the window
  stops the program at its next few kilobytes of output, and it stays stopped
  until copy mode is left (`q`). Scroll up to read last night's reply, close
  the laptop, and the session is stopped until someone comes back.
- **An attached terminal that stops reading** — the ssh client that was showing
  the screen has gone quiet. With `defnonblock 5`, which Debian and Ubuntu put
  in `/etc/screenrc`, the program stops for about five seconds and then carries
  on. With `nonblock` off it stops for as long as the dead terminal stays
  attached. `grep nonblock /etc/screenrc ~/.screenrc` says which you have;
  `defnonblock 5` in `~/.screenrc` sets it.

tmux does neither: its copy mode leaves the program running (measured, 3.3a).
With a control page up the harness now gets out of both by itself, as above;
without one, these are the two things to look for when a session in a screen
"froze".

## Model endpoints

The Agent SDK drives the `claude` CLI, and the CLI reads its endpoint from the
environment, which `ClaudeAgentOptions.env` controls. So a provider is a named
bundle of environment variables — no fork, no patch.

```bash
scivo providers --init          # writes .scivo/providers.toml from the skeleton
scivo providers --show-example  # print the skeleton first
scivo --provider local doctor   # probes the endpoint before you rely on it
scivo --provider local
```

```toml
[local]
base_url  = "http://localhost:8190"
model     = "Qwen3.8-27B-fast"
small_model = "Qwen3.8-27B-fast"   # the CLI's own small calls go here too
auth_token = "unused"              # local servers ignore it; the CLI needs a value
supports_effort = false            # effort/thinking are Anthropic-model features
size = "small"                     # the lean session; see below
max_output_tokens = 8192
```

`.scivo/` is gitignored, because `providers.toml` can carry a token. The
tokenless skeleton lives in the package
(`src/scivo_harness/providers.example.toml`) as the only copy, so it cannot
drift from these docs; `--init` writes it out. For a real secret use
`auth_token_env` and keep the value in the environment.

`size` is `small` or `large`, and decides one thing: which session the provider
gets. A small model gets the lean one — short guide, pruned tool kit, described
below. Saying nothing means `small` whenever `base_url` is set, which was true
of every endpoint this supported: for a year "behind a base_url" and "a small
model" were the same fact, and one property answered both questions. They are
not the same fact once a frontier model is served over an Anthropic-shaped API,
and the old answer would have handed it a 600-token guide and 27 of 272 tools
because of where it is hosted rather than what it can do. So a service-hosted
frontier model sets `size = "large"` and gets the session Claude gets.
`scivo doctor` and `scivo providers` both print which profile a provider got,
and why — a silent demotion is the failure this is here to prevent.

Config is read from `$SCIVO_PROVIDERS`, then `./.scivo/providers.toml`, then
`~/.config/scivo/providers.toml`. A `$SCIVO_PROVIDERS` that does not exist is an
error, not a fallback — a typo there would otherwise load another project's
endpoints with nothing to read.

### A settings file that came with a repository

Four files in a project folder decide what a session runs and where its turns
go: `.mcp.json` (a program that is started), `.scivo/providers.toml` (the
endpoint and the token sent to it), `.scivo/settings.json` (which provider is
the default) and `.scivo/agents.json` (whether another agent's message starts a
turn, and whether its tool calls ask). A file you made is applied as before. A
file **git tracks** came with the repository — somebody else may have written
it — and is not applied until you say yes:

```bash
scivo trust          # lists each such file and what it would set, then asks
scivo trust --yes    # the same without the question, for a script
```

The yes is for that file as it reads now (its path and SHA-256, kept in
`~/.config/scivo/trusted.json`, outside the project), so a `git pull` that
changes the file asks again. Until then the session says at its start which
files it did not apply; a held `.mcp.json` stops the start, because there is no
session without it. A file in a repository that git could not be asked about
(no `git` on the machine, a damaged index) is held as well and says so — "could
not ask" is not "yours". Setting something yourself (`scivo providers use
<name>`, `/agents on`) is a yes to what you set.

Not covered: `.claude/settings.json`, `.claude/skills/` and `CLAUDE.md`. Those
belong to the Claude Code convention, load through the SDK's own project
setting source, and are tracked in ordinary projects on purpose — a hook in a
cloned repository's `.claude/settings.json` is still read. Open a repository
you did not write the way you would run its code.

The endpoint must serve Anthropic `/v1/messages` **including `tool_use`** — an
agent loop is tool calls. Recent llama.cpp `llama-server` does this natively
(verified here against Qwen3.8-27B); a server offering only OpenAI
chat-completions needs a translator such as the LiteLLM proxy in front.
`doctor` sends a tool-call request and then a request with a system message
in the middle of the conversation, which is how Claude Code actually talks. It
tells you which case you are in rather than letting it surface mid-task. It
authenticates the way the session will, with the provider's own token: a
`Bearer` header from `auth_token`/`auth_token_env` and the same value as
`x-api-key` for a local server started with `--api-key`. A provider whose
`auth_token_env` is not set is told that, before anything is sent — the probe
used to send the literal string "unused" for it and report the 401 that came
back as if the endpoint were wrong.

### Local model, start to finish

```bash
scivo providers --init                 # writes .scivo/providers.toml; set model to what /v1/models reports
scivo --provider local doctor          # probes the endpoint the way a session will use it
scivo --provider local                 # if doctor is happy
```

Some local chat templates (Qwen3's on llama-server) refuse a message format
Claude Code sends. A session detects that when it connects and fixes it
in-process, with one line saying so, so there is nothing to set up.
`scivo shim --help` explains what it does. A server that is not running is
refused before the session starts, instead of retrying for a minute.

scivo asks a local server for its context window (`/props`) and passes it to
the CLI, which does not know the model and would otherwise guess: a session
that grew past the window failed every turn with "request exceeds the available
context size" instead of compacting. Set `context_tokens` in providers.toml for
a server that reports none.

A session on a small model carries a smaller kit than a Claude one: no project guide in
the prompt, the core file and shell tools, and ~36 scivo tools for reading and
editing a paper, its todos and memory, and running jobs on registered servers.
`--profile video`, `deck`, `analysis` or `pipeline` loads that domain's tools on
top, which is how a local session gets `add_video` or the deck tools, and
`/profile +pipeline` adds one beside another. A domain is loaded whole or not
at all: over 60 tools it is left out, and the banner, `/tools` and the prompt
say so by name. `paper` is 114 and stays pruned whole, its everyday half
already being in the core — the rest loads in parts: `/profile +figures`,
`+references`, `+review`, `+export`, `+study`, `+manuscript`. `+project` adds
the project-level tools the local core leaves out. `full` on a local model is
the core alone. `/tools` lists what each profile would add here, counted from
the server's own tool list; the model's prompt carries the same list (names
for a short group, the words in the names for a long one), so asked for a
tool it does not have it answers with the command instead of looking for it.
A local server has no deferred
tool loading, and whether it re-reads the whole prompt on every request depends
on its prompt cache: llama-server reuses a slot's prefix when the prompt starts
the same way (prompt caching is on by default; `--cache-reuse 256` also
salvages a partially changed one), vLLM needs `--enable-prefix-caching`. The
full session is about 100k tokens (a 27B model sat for minutes before its
first word); the lean one is about 14k. When the shim is in the path, the
turn line says `7 calls · first byte 0.4–1.1s`: a first byte under a second
on every call means the prefix was reused; one that takes as long as reading
the prompt means it was not. `/model opus` restores everything.

## What the remote-job guard reads

It blocks `ssh … nohup/setsid/&` because a job launched that way leaves no run
record. It reads the command the shell will RUN, not the file contents the
command writes: a heredoc body is stripped first, so
`cat > notes.rs <<'EOF' … ssh … EOF` passes even when the file discusses remote
work. Any project whose prose mentions ssh used to trip on this, and the way
round it was the Write tool, which improves provenance not at all (2026-10-10).

One exception, because it is the opposite case: a heredoc fed to ssh
(`ssh host bash <<EOF … EOF`) IS the remote command, so its body is still read.
Quoted arguments are never stripped either — `ssh gpu "nohup train &"` keeps
the part worth catching inside the quotes.

And it reads the line as commands, not as text (2026-11-19). `ssh` counts only
where it stands as a word of its own in a command — not inside a `grep`
pattern, a commit message, a string in a script, or a prompt for another
program — and what follows that word is what is checked. Replayed over 13,964
real shell commands from the maintainer's sessions, the old whole-line pattern
had stopped 22; 7 of those were about the words, not a launch, and now pass.
The 15 real ones are still stopped and nothing new is. A line it cannot read
(an unclosed quote) is judged by the old pattern, never passed.

A script handed to another language is not read for the shell's `&`
(2026-12-17). `ssh host 'python - <<EOF … EOF'` — a read of a few seconds —
was stopped as a job left running when the script held `a & b`, which is
Python's "and". When the remote line names python, perl, ruby, node, R or
julia, and names nothing that takes its input as commands (a shell, `xargs`,
`su`, `at`, a job scheduler, another ssh), a `&` inside the heredoc is that
language's. Three things are still read there: `nohup`, `setsid`, `disown`
and a detached `screen` or `tmux`; a command string that ends in `&`
(`os.system("train.sh > log &")`); and everything on the remote line outside
the script. What this lets through: a script that starts a child process of
its own without any of those — `subprocess.Popen([...])` — which the guard
never could see. Two launches that had always got through were found while
writing the scenarios and are now stopped: a heredoc fed to
`ssh host 'prep; sh'` (the `;` inside the quotes was read as the end of the
command) and one fed to `autossh`.

### Measuring the guard

`tests/data/guard_scenarios.json` holds 70 shell commands with what the guard
should do with each and why it matters: 39 that must be stopped, 17 that would
be stopped for nothing, 14 of ordinary work. `tests/test_guard_scenarios.py`
replays them and fails on a bypass or a redundant stop.

```
python tests/guard_eval.py <commit> [<commit> …]

                                    working tree       8f6ac93
stopped (refused or asked)                    39            53
must-stop let through                          0             2
stopped for nothing                            0            14
differs from the label                         0            18
tokens of refusal text                      7848         10792
```

(With the 56 commands the corpus held until 2026-12-17, the same commit read
41 stopped, 0 let through, 9 for nothing: the two it lets through and five of
the fourteen are among the heredoc lines added that day.)

A guard is easy to make stricter and easy to make quieter; the table is how to
see which a change did. Add the command that surprised you to the corpus
first, with its label, then change the guard. The method is from
affaan-m/ECC's GateGuard evaluation (MIT). It measures what the guard decides,
not whether deciding it changes what the model does next.

## Messages sent while a turn is running

The page accepts them. Everything waiting goes in TOGETHER on the next prompt,
joined by a blank line, with any images accumulated. One message per turn was
the old behaviour, which meant a second line waited for the turn after the one
it was queued for — and the second line is usually the correction to the first
("아니지 …"), so it arrived a turn too late to be one (user, 2026-10-10).

A message that waits is not drawn in the conversation. It is a bubble over the
message box — "waiting — the session reads it when this turn ends" — with ✕ to
take it back (user, 2026-12-15; until then it went into the log as if it had
been said, followed by a status line, "queued — the session is busy with the
previous turn", and could not be withdrawn). The same tray holds a message
that has been sent and not read yet.

- **How the page knows.** The session's event for the message carries `mid`,
  the id of the inbox document it came in, and `state: "queued"` while nobody
  is at the prompt to take it. The head document lists them too (`queued`:
  `mid`, `i`, the first 400 characters, a count of pictures), because the page
  loads the newest forty events only and a message typed early in a long turn
  is out of them by the time its owner wants it back. A message an idle prompt
  takes at once is never marked.
- **✕ writes over the same inbox document** — `cancelled: true`, no words, no
  pictures, a new `seq` — rather than a second document beside it, so there is
  no order of two writes to lose. A session that has not read the message
  never reads one; a session that holds it drops it and marks the event
  `state: "cancelled"` (the conversation keeps it, struck through); a session
  that has already started on it cannot unsay it and puts a `note` on the
  event saying so, which the page shows under the message. Only the owner's
  cancel for this session is acted on, once.
- **Where the message goes when the session starts on it.** If nothing was
  said since, its event simply stops being `queued`. If the running turn went
  on after it, the event becomes a mark (`state: "moved"`, no words) and the
  message is appended again at the end — drawn where it was typed, it sat in
  the middle of the reply to the message before it.
- **A session that dies with messages waiting** hands them to the next one as
  unread; a cancelled one is not handed over.

The box these wait in is `WebBox` (`control.py`): the calls of an
`asyncio.Queue` the prompt already made, plus `cancel(mid)` and `put_back`.
`tests/test_waiting_message.py` covers the session side;
`tests/browser/queued.spec.mjs` the page, down to a 280 px screen.

**Send now.** A waiting bubble of the owner's also carries a "Send now" button
while a turn is running: it hands that one message to the turn in progress
instead of waiting for it to end (user, 2026-12-30). The queue stays the
default on purpose — a second task typed while the first runs must not be
mixed into it — so this is one press on one message, for a correction to the
work in hand.

- **What it does to the turn** (measured 2026-12-30, bundled CLI 2.1.358,
  three trials on the small model). A prompt written while a turn runs is read
  by the model with its next tool result and answered in that turn — one
  result, naming both prompts. With no tool call left, the turn ends without
  it and the CLI answers it as the next turn, at once. A turn stopped after it
  was written is followed by a turn on it — so "Send now" and then Stop is a
  redirect. It never interrupts text being written or a tool that is running.
- **How it travels.** The page writes a document of its own, `now-<mid>`
  (`doc: "now"`, `mid`, `seq`), beside the message's — the message is left as
  written, so a session that stops before taking it has lost nothing. The
  session takes the message out of the box, writes it to the CLI with an id
  (`uuid`), and its event becomes an ordinary one marked `now: true`.
  `_turn` does not end at a result that leaves such an id unanswered: it
  reads on to the turn that answers it, and gives up after 20 s of a CLI that
  says nothing.
- **Where it is not offered, and what the session refuses.** The head says
  `takes_now` — true only while a turn is running that is not an agent's — and
  the page shows the button from that. An agent's message is a turn of its
  own; the owner's words are never joined to a turn an agent's message
  started (they would be answered to the agent); a line that starts with `/`
  is a command the session runs itself. What is refused stays next in line
  with a `note` saying why, and can be pressed again.
- **What it costs.** Once sent it cannot be taken back with ✕, and it shares
  the running turn's answer rather than getting one of its own.

`tests/test_send_now.py` covers the session side;
`tests/browser/send_now.spec.mjs` the page at 420 and 280 px. Not yet seen in
a real session with a person pressing it.

## A message from another agent — `/agents`

An agent on the Scivo connector (the Claude app, or any client holding the
project's key) can write into the chat of a session that is LIVE, and read the
answer back (user, 2026-12-16: "MCP를 통해서 다른 에이전트가 특정 프로젝트의
채팅룸에 직접 얘기를 할 수 있도록" — "액티브한 채팅룸에만", and of the ways a
session could take such a message: "에이전트 말로 표시"). It is off until the
owner says `/agents on` in the session; `/agents off` ends it, and `/agents`
alone says which. The switch is kept in `<project>/.scivo/agents.json`, so it
is this project's on this machine, and a restarted session starts as the last
one was left. A file that is missing or cannot be read is "off". How much the
owner is asked in such a turn is said with the word that turns it on:

| word | the owner is asked | `agents.json` |
|---|---|---|
| `/agents on` | only for what goes too far — see "Asked for what goes too far" below (since 2026-12-21) | `"ask": true` |
| `/agents ask` | about everything that needs approval — what `on` meant until 2026-12-21 | `"ask": "all"` |
| `/agents noask` | about nothing their own message would not be asked — see "Not asking" below | `"ask": false` |

Everything from here to those two sections describes `/agents ask`: the way
that asks most, and the base the other two take from.

This session holds a shell and a key that reaches the account, and the name on
an agent's message is that agent's own word. So the message is kept apart from
what the owner typed at every step:

- **Its own document.** The connector writes `responses/agent-<id>`
  (`doc: "agent"`, `reviewer: "agent"`), never an inbox document. A harness
  from before this takes no notice of it; this one takes it only for its own
  `sid`, and only while the switch is on. One written under another
  `reviewer`, or an inbox document that claims to be an agent's, is not read
  as one.
- **Its own turn.** It waits in the same box as the owner's messages and is
  never joined to them — joined, the owner's words would be answered to the
  agent and the agent's read with the owner's standing. Two agents' messages
  are two turns.
- **Never a command.** The model is handed the message inside a note saying
  whose it is and that it is not the user's instruction (`repl.agent_frame`).
  `/update`, `!rm …` and the rest are words in a message, not lines the
  session runs.
- **Nothing is pre-approved.** For the length of the turn the approver holds
  the agent's name: what the owner allowed "always" earlier does not answer
  for it, the card says the request comes from an agent's message, and
  "always" on that card is a yes to that one call. A session in a mode that
  asks for nothing (`acceptEdits`, `auto`, `bypassPermissions`, `dontAsk`) is
  put in `default` for the turn and put back after; if it cannot be, the turn
  is not run.
- **Reads that leave the project are asked about.** `Read`, `Glob` and `Grep`
  run with no prompt and never reach the approver, so a guard reads them in an
  agent's turn (`Guardrails.on_guest_read`): a path outside the project (and
  the directories added with `--add-dir`), or a file named like a credential
  (`.mcp.json`, `.env`, `*.pem`, `id_ed25519` …), is an ask.
- **Limits.** 4,000 characters a message, 12 messages an hour a session —
  each one taken is a model turn on the owner's plan, and two agents answering
  each other have no end. A message read more than 15 minutes after it was
  sent (`sent`, the connector's clock) is not run: a session that could not
  read its inbox catches up on what its owner typed, not on an agent's
  question from then. A refused message is not counted.

On the page it is a bubble labelled `agent · <name>`, dashed, never `you · …`.
While it waits it is in the tray over the message box with the same ✕ as a
typed message, and the header says `connected · open to agents` for as long as
the switch is on.

What the agent reads back is `replies/reply-<id>`, rewritten as the message
moves: `waiting` → `working` → `answered` (with the session's last message of
that turn, up to 20,000 characters, an inline picture replaced by its name),
or `stopped` (the turn ended early or said nothing), `cancelled` (the owner's
✕), `refused` (with the reason) or `not_read` (the session closed first). What
the session said earlier in the same turn goes beside it (`earlier`, up to
40,000 characters, the nearest to the answer kept): the answer is only the
last thing said, and a report written in two pieces came back as its tail.

A reply outlives the session that wrote it. `replies` is the one collection of
the page a session taking it over does not clear: it keeps the answers of the
sessions before it for a week (the newest thirty), closes a message the old
session was still working on as `stopped` and one it never started as
`not_read`, each saying it was replaced, and removes the rest. A message is
still not handed to the next session — the agent sends again if it wants to.

The head says two more things for an agent that is waiting: `turn_since`, when
the turn that is running began (none: no turn), and `agents_why`, one word for
why no agent's message is taken — `never`, `off`, or `held` / `unknown` for a
switch file that git tracks and nobody on this machine accepted. In those two
cases, and when a session starts with agents off on a page an agent has been
writing to, the session says so in its log once.

Two things an agent could not see from that are said on the head, which is all
of a session the connector reads (2026-12-17, from an agent's report that
`working` did not tell the model working from the owner not having answered
an approval, and that how full the session was reached it only as a line
leaked into a reply):

- **Which card is waiting, and since when.** Each entry of the head's
  `waiting` list carries the card's own time (`t`), and an approval carries
  the tool's name (`tool`). The name only: what the tool was called with stays
  in the log, and a value that does not look like a name
  (`control.TOOL_NAME`) is left off the head, not copied to it.
- **How full the context was.** `context: {percent, tokens, limit, at}` is
  what the session measured at the end of its last turn — the line it prints
  — and when. It is `null` until a turn has ended, and stays as it was when
  the endpoint cannot say: a failed measure is not a measure of zero, and not
  a new time on an old number. During a turn it is behind.

`tests/test_head_for_agents.py`.

**What this does not close.** Inside the project a read runs as always, so an
agent can ask about any file there and be answered — that is what the feature
is for. A `Grep` or `Glob` over a project directory is not stopped by a
credential file being in it. The read-only Scivo tools run unasked as in any
turn; the agent's key already reaches those records. Everything else rests on
the model reading the note at the top of the message.

### Asked for what goes too far — `/agents on`

User, 2026-12-21. An agent brought it as the owner's decision ("기본 noask, 과한
것만 주인 승인": asking about every write kills a coding loop between agents —
74 seconds a round with an approval in it — and trains the owner to press yes);
the session held it until the owner said it at its own prompt ("noask 관련은
그렇게 가자"), and two answers settled the form: **`/agents on` is this way**,
with asking about everything moved to `/agents ask`, and **a shell command runs
unasked only where the owner allowed that kind before**. A project left at
`/agents on` under the old meaning changes with the word, and its next session
says so once on its page.

The turn is still a guest's in every way but one — its own turn, shown as the
agent's, a session in a mode that asks for nothing put in the one that asks,
reads that leave the project asked about, nothing said on a card remembered.
The one difference is `Approvals._eased`, which answers for the owner when:

| | runs with the owner not asked |
|---|---|
| a file edit (`Edit`, `Write`, `MultiEdit`, `NotebookEdit`) | the file is inside the project (or a directory the user added) |
| a shell command | every part of the line is a kind the owner said `always` to, none of it goes too far (`shellread.shell_excess`), and no word of it points out of the project (`shellread.shell_places`) |
| any other tool | the owner said `always` to it, and it neither removes a record nor reaches outside |

**Asked every time, allowed before or not:** taking something away (`rm`, `git
clean`, a `delete_*` tool), installing or removing packages, `git push` and
whatever else sends or fetches (`curl`, `ssh`, `gh`, a deploy), the tools that
reach outside this machine, and any path outside the project. Allowing the
shell or a file tool BY NAME (`/permissions always Bash`) does not count in
such a turn: that would be every command and every path.

**Refused, with nobody asked** (`Guardrails.on_agent_forbidden`): a command run
as another user (`sudo`, `su`, `doas`), a file that is a credential by its
name — read or written, by a tool or named in a shell line — and the files
that hold this session's own settings (`.scivo/settings.json`,
`providers.toml`, `agents.json`, `.claude/settings*.json`, `~/.config/scivo`).

**Limits** (also in a `noask` turn — wherever not every call is put to the
owner): one message may make `AGENT_TURN_CALLS` (300) tool calls and run
`AGENT_TURN_SECONDS` (60 minutes), then the turn is ended and the agent told
which limit it was, with what the session had written by then. At three
quarters of the time the model is told, once, to write its reply. Time in
which a card is up for the owner is not counted. A model with a smaller limit
of its own keeps it.

**What this is not.** It is not a sandbox. A command the owner allowed runs
with their whole account: a test the agent has just edited can delete, post or
read `~/.ssh` once it runs, and none of the rules above sees that — they read
the call, not what the program does. That is why a shell command is unasked
only where the owner allowed its kind (the alternative, every command inside
the folder unasked, was put to them and declined). Also not seen: a file
reached through a variable, a glob or a script written earlier; a `Grep` over
a folder that has a credential file in it; and a rule in Claude Code's own
settings (`permissions.allow`), which the CLI applies before this is asked.
The words are kept in `shellread.py`; a kind of command missing from them is
unasked where the owner allowed it.

It is said where the owner looks: `/agents on` prints what it opens, the
header reads `connected · open to agents, asking you only for what goes too
far`, each such turn starts with a line in the terminal, and the head carries
`agents_asking` (`"all"`, `"excess"`, `"none"`) beside `agents_ask`.
`tests/test_agents_excess.py`.

### Not asking — `/agents noask`

User, 2026-12-16, on the above: "기본은 승인을 기반하는 게 좋은데 승인 없이 하는
설정도 넣어 두는 게 좋겠다." So not asking is something the owner says in so
many words: `/agents noask` writes `{"on": true, "ask": false}`, and only that
reads as "do not ask" — a file that is off, or says anything else about `ask`,
asks. `/agents on` and `/agents ask` go back to asking, and `/agents off` then
`on` never comes back as `noask`. (What `on` itself asks for changed on
2026-12-21 — the section above.)

In a `noask` session an agent's turn has **the standing of the owner's own
typed message, and no more**: the session's permission mode is left as it is,
what the owner allowed "always" answers, "always" on a card is remembered, and
the read guard is off. So a session in `default` still puts up the cards it
would put up for its owner — nothing is special-cased for agents — and one in
`bypassPermissions` or `auto` asks for nothing. There is no mode in which an
agent's message is allowed what the owner's own would be asked about.

What does not change with it: the message is still its own document and its
own turn, still shown as `agent · <name>`, still never a command, still within
the limits above. The note the model reads says the session acts unasked and
that this is permission, not a reason (`agent_frame(…, asks=False)`), and a
card that does go up says whose message the call came of.

And one thing holds in EVERY agent's turn, asked about or not: **it cannot
change the switch.** `Guardrails.on_agent_switch` refuses a call that would
write `.scivo/agents.json` — a write tool on that path, any tool given that
file or its folder as a place to save to, a shell command that names the file
— for as long as the turn is marked as an agent's (`agent`, set beside
`guest`). Otherwise one message could turn a session that asks into one that
does not, for every session after it. Not seen: a shell command that reaches
the file without naming it.

It is said where the owner looks: `/agents noask` prints what it opens, the
header reads `connected · open to agents, not asking you`, each such turn
starts with a line in the terminal, a session that starts in a project left at
`noask` says so on its page, and the head carries `agents_ask: false` so the
connector can tell the sender.

**What `noask` opens.** Whoever holds the project's key — or whatever can steer
an agent that holds it, such as an instruction planted in a document that
agent reads — can have the session act on this machine with nobody watching,
up to what the session's own mode allows. In `bypassPermissions` that is a
shell. The 12-an-hour limit and the note at the top of the message are what is
left.

`tests/test_agent_message.py` covers the session side, `tests/
test_guest_reads.py` the read guard, `tests/test_agent_switch.py` the guard on
the switch, `tests/browser/agent.spec.mjs` the page.

## Images in the web view

An image pasted or produced in a session is inlined into the transcript as
base64, so it has to be small enough to sit inside a Firestore document (1 MB)
with room for the third that base64 adds. A picture that already fits goes in
as its own bytes. One that does not is reduced, when Pillow is installed: it
steps 1400 → 1100 → 900 → 700 px until the result is under 500 KB.

A reduced picture can still be opened at the size it was made. The file (PNG,
JPEG, WebP or GIF, up to 40 MB) is uploaded under the session's page, where a
video goes, and the reference gains a title saying where it is; pressed, the
picture is shown from the copy at once and from the file when it has loaded.
If the file could not be stored, a line under the picture says why.

The output format follows the image, not the filename. A photograph is JPEG
even when it is named `.png` — re-encoding one as PNG keeps it at 1.4 MB where
JPEG is 295 KB, which is why photos saved as PNG used to come back as
"[… KB — not inlined for the web view]" while the same picture as JPEG
appeared (user, 2026-10-10). PNG is kept only for an image that actually
carries transparency, and if even that cannot be made to fit, the picture is
flattened onto white rather than dropped.

Without Pillow nothing is resized and a large image is not inlined, with a
note saying so once.

## Known limitations of a small local model

Both of these were measured against a 27B model on a local llama-server. They
say nothing about a frontier model served over an API — that is a different
model class, and the honest reading is "unmeasured", not "fine".

- **A failing command gets retried forever.** A Qwen session spent ten hours on
  `ssh node2 'docker cp …'` every 7.8 seconds — 949 SSH connections into
  another machine on the LAN in three hours, each failing with the same
  message — and nothing stopped it: Bash is never denied by the repeat rule,
  and that rule's counters are cleared every turn, so a loop that retries once
  per turn never reaches the limit. Identical failures are now counted across
  turns in a 15-minute window, and the fourth attempt is denied with the error
  text. A failure that CHANGES is progress and resets nothing; a success clears
  the count; an interrupt is not a failure. (2026-10-10)

- **A refusal gets walked around.** A local model collecting a three-part
  briefing asked the same queries dozens of times: refused on the third
  identical call, it moved to the next query, was refused there, and came
  back. No single call reached the count that ends a turn, and Bash was not
  counted at all. Refusals now add up across calls (three end the turn), the
  same command with the same output is refused on the fourth run, and a
  refusal hands back what the call returned and says it is not a temporary
  error. Checked with a cloud model only; against a local model this is
  untested. (2026-11-12)

- **A refused call gets made again, for hours.** One turn made three ssh
  commands 1,114 times in five hours, through three compactions. Each was
  refused before it ran — by the hook file and by the guard in process — and a
  refused call has no result and no failure, so no counter moved. Four things
  were wrong at once, and all four are fixed: a call refused the same way
  three times ends the turn on the fourth try, and eight refusals of anything
  in one turn end it too; the tools a refusal names (`submit_remote_job` and
  what a launched job needs) are loaded in every profile, where `video`,
  `deck` and `writing` had none of them; `/model <local>` no longer drops the
  session's own environment, which had woken the hook file up beside the
  in-process guard; and a local session is shown and told the kit it has
  (`full` is the core alone there — it had said 261 tools while carrying 37).
  Stopping was checked in a real session with a cloud model; against a local
  model it is untested. (2026-11-13)

- **A turn that does not end.** "Continue the work that was stopped" reached a
  model in a conversation that no longer held the work, and it searched for it
  — 127 calls in eighteen minutes, the last forty a cycle of the same six
  reads, each command typed a little differently so no repeat rule counted
  them. A turn on a local model now has a budget of tool calls (40; the
  model is told at 30, refused at 40, and the turn is ended if it calls three
  more times): `turn_calls` in the provider's settings changes it, 0 turns it
  off, and a Claude model has none. The conversation was gone because putting
  the provider right with `/model` started a new one; a switch to the model a
  conversation was held with now keeps it. Watched with a cloud model given a
  budget of six; not run on a local one. (2026-11-14)

- **Empty results get retried.** A Qwen session that gets `[]` from a lookup
  tends to call it again with the query rephrased, several times, until the
  repeat-call breaker stops it; Claude reads the empty result as "not there".
  The short-form guide now says an empty result is an answer; the breaker is
  the backstop. (2026-10-07)

### A turn that ends on a promise is held

To a small local model a sentence to the user is the end of the turn. In two
sessions, of 195 assistant messages none carried words and a tool call
together, and of 43 turns one made a call after it had spoken (reported
2026-12-02). So "잠시만 기다려줘, 바로 확인해 볼게!" is followed by nothing: no
check, no later message, until the user types "진행 확인". Telling the model to
"say it, then do it" asks for the one thing it does not do.

So the end of a turn is read (a `Stop` hook). When the session is on a
provider that gets the lean session, the last thing said is a promise to do
something or a request to wait, and nothing is still out that would bring the
session back (a background task, a recorded run being followed), the turn is
not allowed to end there: the model is told that nothing will keep the
promise, and to do one of three things — make the tool call now, ask the user
for what it is waiting on, or say what stopped it. The terminal and the page
show one line, `held the turn: it was ending on a promise …`.

- A turn that ends by ASKING is left alone, and so is an offer that waits for
  the user ("say go and I'll set that up", "원하면 해줄게"): holding those
  would push the model to do what it had just asked permission for.
- At most twice a turn. A turn another guard is already ending is not held.
- Not for Claude models or a provider marked `size = "large"`: they do speak
  and act in one message, and their "I'll report when it finishes" is kept by
  the wake-ups above.
- The promise is recognised by its wording (Korean and English), which will
  miss phrasings nobody listed. What it does not catch: a turn that ran tools
  and then misreports what they did.

```
SCIVO_PROMISE_GUARD=off   let such a turn end
```

## Design notes

- **Start from the host's prompt, not from scratch.** The system prompt is
  `{"type": "preset", "preset": "claude_code", "append": …}`; the append half is
  assembled conditionally — a section about papers is noise in a project with
  none.
- **The status line after each turn shows the cache** — `cache 24.5k read ·
  0 new` means the guide came from the prompt cache; a large `new` on a turn
  that changed nothing means the prefix was invalidated (a profile switch,
  an MCP update). Local models get a short-form guide (`prompt.LOCAL_GUIDE`,
  ~600 tokens) in place of the 25k-token one.
- **Prefix order is cache order.** Charter and guide (stable) first, the
  per-session briefing last.
- **The 28 skills load unmodified.** `setting_sources` + `skills="all"` read the
  project's `.claude/` exactly as Claude Code does.
- **The briefing is a structured brief, not compaction.** For long work, a fresh
  session that starts from `scivo status` beats a compacted one.

## Layout

| file | |
|---|---|
| `config.py` | reads the same `.mcp.json` the Setup tab writes |
| `scivo_mcp.py` | direct MCP client; every call returns an outcome, never raises |
| `preflight.py` | the session-start protocol + the briefing it renders |
| `toolsets.py` | tool profiles |
| `guardrails.py` | the hooks |
| `prompt.py` | system prompt assembly |
| `session.py` | `ClaudeAgentOptions` |
| `repl.py` / `ui.py` / `cli.py` | the terminal |

## Install

**Install it into its own virtualenv.** The Scivo MCP comes with it as a
dependency, and the Agent SDK bundles the Claude Code binary, so this is
everything:

Needs **Python 3.11 or newer** (`python3 --version`). Ubuntu 22.04 ships 3.10,
so install a newer Python there first.

```bash
python3 -m venv ~/.scivo
~/.scivo/bin/pip install "scivo-harness @ git+https://github.com/k821209/scivo-harness.git"
mkdir -p ~/.local/bin && ln -sf ~/.scivo/bin/scivo ~/.local/bin/scivo
```

If `scivo` is then "command not found", `~/.local/bin` is not on your PATH yet.
On Ubuntu, `~/.profile` adds it only when the directory already existed at
login, so a new terminal fixes it. On macOS it is never added, so put this in
`~/.zshrc`:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

Then, in each project:

```bash
cd /path/to/your/project
scivo setup --key csk_… --project <project id>
```

**Why its own virtualenv, and not just `pip install`.** The first person to
install this ran a bare `pip`, which resolved to a conda environment that was
not the active one — `CONDA_DEFAULT_ENV` said `base` while PATH put an env's
`bin` first. Two things followed, both silent, both reported by pip as success:
a second `scivo` appeared ahead of theirs on PATH, and `co-scientist-local`,
pulled in from git as a dependency, replaced the **editable** install that every
project on that machine was running. A dedicated virtualenv has neither failure
available to it. `scivo setup` says so when it finds itself somewhere shared,
and `scivo doctor` reports a second `scivo` on PATH.

`setup` writes `.mcp.json` (mode 600), adds it to `.gitignore`, links the
skills, and then **connects and checks** that the key binds to the project you
named — a mismatch fails here rather than surfacing as a confusing warning in
some later session. It refuses to overwrite an existing `.mcp.json` without
`--force`, and if verification fails after `--force` it puts the old one back
rather than leaving you with a `.bak`.

It does not search for a Python that can import the MCP. The dashboard's shell
script spends twenty lines on that, because it writes `python3` into
`.mcp.json` and PATH resolves differently under another shell or conda
environment — "it worked yesterday", with nothing to read. Here the MCP is a
dependency of the harness, so the interpreter is the one running `setup`.

## Signing in — three ways

scivo never handles credentials. It stores none and sets none, and Claude Code
resolves them the way it does when run by hand. Pick one:

```bash
claude auth login               # a Claude subscription (Pro, Max, Team)
claude auth login --console     # an Anthropic Console account, billed by API usage
export ANTHROPIC_API_KEY=sk-ant-…   # or an API key in the environment
```

Sign-in happens in Claude Code, which is where Anthropic requires it to
happen, and scivo reads whatever Claude Code stored. If `claude` is not on
your PATH — an install of scivo alone has Claude Code bundled inside the Agent
SDK and nothing on PATH — `scivo login` is the same command run against that
bundled binary, and `scivo doctor` prints the path it resolves. `claude auth
logout` (or `scivo logout`) signs out. `scivo doctor` shows whether you are signed in. An
`ANTHROPIC_API_KEY` in the environment wins over a stored login (Claude Code's
default; a key present is read as explicit consent to be billed there), and
`doctor` says so when both are set. Pass `scivo --subscription` for a single
run, or `unset ANTHROPIC_API_KEY` in the shell, to fall back to the claude.ai
login without touching the key on disk.

The third way needs no Claude account at all: a local model. See
[Model endpoints](#model-endpoints).

## If you keep a co-scientist-mcp-public checkout

`scivo setup` finds it (at `~/co-scientist-mcp-public`, or wherever
`$CO_SCIENTIST_CHECKOUT` points) and writes a `.mcp.json` that runs the MCP
from it, so `git pull` in the clone updates every project and no pip step has
to be remembered. It checks first that the checkout actually starts under that
interpreter, and falls back to the installed copy — saying why — when it does
not. `scivo update` does the same repair for a project set up earlier.

`scivo update` also runs `git pull` in that clone, because the clone is what
the session runs: updating only the pip copy left every session on the old
code while the MCP kept reporting a newer version available.

`--no-checkout` on either command uses the installed copy instead;
`scivo setup --python PATH` names a different interpreter to run the MCP.

## Updating

```bash
scivo update            # scivo, the MCP, and the skills
scivo update --check    # say what would happen; change nothing
```

It asks each interpreter how its distribution was installed, because the two
kinds fail differently and both are documented as having bitten someone: `pip
install --upgrade` on an editable install is a no-op that prints success, and a
git URL whose version did not change reads as "already satisfied". So it runs
`git pull` for one and `--force-reinstall` for the other, then re-reads the
version, the `git_sha` from a fresh server process, and the commit pip recorded.
pip's own output is not evidence that anything moved.

## A second backend (Codex) — parked, measured

Not started. Written down because it will probably be wanted, and because the
numbers are easy to get wrong from the outside (2026-10-09).

**What this harness borrows today.** The Claude Agent SDK bundles the `claude`
binary, spawns it and drives it, so everything Claude Code is comes along: the
agent loop, the built-in tools, permissions, hooks, the MCP client, skills,
subagents, session storage, compaction. This harness adds the Scivo MCP server,
per-profile toolsets and orders, hook-based guardrails, the approval callback,
attachments, setup/update, and the web chat at `/scivo-control`.

**The OpenAI equivalent exists and is the same move.** `@openai/codex-sdk`
(TypeScript) and a Python SDK in `openai/codex` spawn the codex CLI and exchange
JSONL events over stdin/stdout; threads persist in `~/.codex/sessions` and resume.
So Codex's harness is lent out the way Claude Code's is.

**But the layers do not line up one-to-one:**

| what this harness uses | Claude | OpenAI |
|---|---|---|
| the whole harness | Agent SDK | Codex SDK |
| per-call approve/deny | `can_use_tool` | app-server JSON-RPC (`execCommandApproval`, `applyPatchApproval`) |
| policy hooks | `hooks` | none — sandbox mode + approval policy instead |
| skills | `skills="all"` | none — `AGENTS.md` only |

The Codex SDK's first-class options are `workingDirectory`, `env`, `baseUrl`,
`outputSchema`, `skipGitRepoCheck` and `config`/`configOverrides` (raw TOML).
Sandbox, approval policy, model and MCP servers all arrive as config, and there
is no per-tool-call callback and no hook protocol. Keeping the approval
experience this harness has means speaking app-server directly, not the SDK.

**Why it is not a `--provider` flag.** That axis is Anthropic-protocol only: a
local model works because it answers the Anthropic Messages API at
`ANTHROPIC_BASE_URL`, and even then `shim.py` exists for chat templates that
reject mid-conversation system messages. Codex is a different protocol, so it is
a second backend, not another endpoint.

**Measured coupling.** 75 lines across 7 of 24 modules touch SDK types:
`repl.py` 40 (of 1,106), `permissions.py` 16, `session.py` 7, `guardrails.py` 5,
`cli.py` 3, `sessions.py` 2, `failures.py` 2. The other 18 modules — the control
page, update, preflight, setup, shim, prompt/orders, interrupts, toolsets, the
MCP server, attachments — do not import the SDK and would be reused as they are.

**The cheap preparation, if this is ever picked up.** The cost is not the port,
it is the extraction: `repl.py` holds the loop, the rendering and the SDK's
message types together. Define an internal event model (text, thinking,
tool_use, tool_result, result, usage) and move rendering onto it; a Codex
adapter then becomes additive instead of a rewrite, and `repl.py` gets easier to
read whether or not the adapter is ever written.

**Worth knowing before deciding.** A Codex user does not need this harness to
use Scivo: the MCP server is vendor-neutral and the Codex path shipped in
September 2026 (`mcp__scivo__*` tools, `AGENTS.md` for context). Branching the
harness buys them the control page, the orders and the approval UI — not access.

## Not done yet

- Streaming is block-level on the fallback path; partial deltas are used when
  the CLI emits them.
- No token/cost telemetry beyond the per-turn line.
- A profile switch (`/profile`) restarts the CLI process under the session;
  the conversation is resumed, the prompt cache is not.
- A local kit has no ceiling of its own: every profile added with `+` is
  more schemas on every request, and nothing stops a session from adding
  them all.
- Guardrail coverage is four rules. The guide documents more that could be hooks.

## License

MIT — see [LICENSE](LICENSE).

The Claude Agent SDK it builds on, and the Claude Code binary that SDK bundles,
are Anthropic's and carry their own terms: use is governed by Anthropic's
[Commercial Terms of Service](https://www.anthropic.com/legal/commercial-terms),
including when it powers something you make available to others. Two conditions
this harness is built to respect — it does not use the Claude Code name or
imitate its interface, and it neither supplies, stores nor intermediates
anyone's credentials: sign-in happens in Claude Code itself, which is where
Anthropic requires it to happen.

## Testing

`pytest tests` — a small suite that stubs the Agent SDK where needed. The
build was exercised with one-off scratch scripts (a pty + `pyte` screen for
the REPL, a mock SSE server, Playwright with a stubbed `window.scivo` for the
control page); pieces of that get codified here as they are touched.

The control page has a browser drive: `node tests/browser/control_page.spec.mjs`
(Playwright + a local Chrome, run from a directory with `playwright` installed)
opens `control_page.html` with a stubbed `window.scivo`, pushes a head and a
transcript chunk with an approval and a question, clicks through them, sends a
message, opens the slash menu, fails a write on purpose, presses Stop, ends the
session, and prints what the page did — `"errors": []` at the end is the pass.
