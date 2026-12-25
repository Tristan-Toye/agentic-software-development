# Owner questions

How a run asks the owner a question it cannot settle itself, keeps working,
and waits only when it is blocked. The owner answers from a local page or from
a thread in the repo's Slack channel, and can ask follow-ups first.

Only the orchestrator asks. A sub-agent returns `GAP:` or `CONTRACT-CHANGE:`,
and the orchestrator decides whether that needs the owner. A run never picks
an option of a question it has asked itself, however long it waits. What
it may settle without asking is in "The ask policy" below.

## Parts

- `scripts/ask_owner.py`: the CLI the orchestrator runs: `ask`, `reply`,
  `wait`, `list`, `show`. It reads and writes the store directly, so it works
  with the server down; the server then only adds the notifications.
- `shared/questions/server.ts`: one Bun process, no dependencies. It watches
  the store, notifies (macOS notification, the repo's Slack channel), serves the page on
  `http://127.0.0.1:7317`, and appends the owner's messages from the page and
  from Slack.
- `scripts/install_questions_agent.sh`: installs the service that starts the
  server at login and keeps it running: on macOS the LaunchAgent
  `dev.tristan.asd-questions`, on Linux the systemd user unit
  `asd-questions.service`. `scripts/setup_host.py` calls it.

## The store

One directory, `$ASD_QUESTIONS_DIR` (default `~/.agentic/questions`). One file
per question, `<id>.jsonl`, one JSON object per line, append-only. Every
writer appends one whole line with a single `O_APPEND` write of under 4 KB
(longer text is cut at 3,500 characters with ` [cut]`), so concurrent writers
never interleave.

The id is `<repo>.<dossier>.Q<n>`: `<repo>` is the basename of the repository
root, `<dossier>` the dossier id, `<n>` one more than the highest existing `n`
for that repo and dossier. Example: `config-harness.W-123.Q2`.

Line fields:

| field | on | meaning |
|---|---|---|
| `ts` | every line | ISO 8601 UTC |
| `from` | every line | `agent` or `owner` |
| `kind` | every line | `question` (first line only), `reply` (agent), `followup` or `answer` (owner), or `answer` with `accepted: true` (agent, below) |
| `text` | every line | the message |
| `dossier`, `repo`, `root` | `question` | dossier id, repo basename, repository root path |
| `options` | `question` | list of `{"key": "A", "label": "...", "consequence": "..."}`, 2 to 4 |
| `recommendation` | `question` | an option key, or empty |
| `blocks` | `question` | what cannot proceed until it is answered |
| `option` | `answer` | the chosen key, or empty for a free-text answer |
| `via` | owner lines | `page`, `slack` or `cli` |

A question is **open** until it has an `answer` line, then **answered**. The
first `answer` line is final; later lines are ignored by every reader.

Sidecar `<id>.slack.json` (server only): `{"channel": "...", "ts": "..."}` of
the question's Slack message, the thread every later message goes to.

## The CLI

    ask_owner.py ask --root R --dossier ID --question TEXT
                     --option "A|label|consequence" [--option ...]
                     [--recommend A] --blocks TEXT        # prints the id
                     [--kind design|product|uncertainty]  # every ask passes one
    ask_owner.py reply ID --text TEXT
    ask_owner.py wait ID [--timeout SECONDS]               # default: no timeout
    ask_owner.py list [--open] [--dossier ID]
    ask_owner.py show ID
    ask_owner.py --selftest

`wait` returns on the first owner line after the last agent line, polling the
file every 2 s:

- `ANSWER ID [option A]: <text>`, exit 0;
- `FOLLOWUP ID: <text>`, exit 10: answer it with `reply`, then `wait` again;
- `TIMEOUT ID`, exit 3.

It prints at most 40 lines.

## Asking, in a run

### The ask policy

This is the single source for every runner-driven command (`/work-on` and
its phases, `/plan`, `/stub`, `/fix-deferred`, `/resolve-merge`,
`/after-merge`); each of their files points here and repeats none of it.
The owner wants runs to work on their own, and most of the hours a run spent
blocked were the owner's answer time, much of it on questions that did not
need asking.

**Ask only** (1) a design question, (2) a product question (what the feature
should do), or (3) a real uncertainty: the dossier, the contract, the repo
and the rules do not settle it, and a wrong pick is costly to reverse. Every
`ask_owner.py ask` passes `--kind design`, `--kind product` or `--kind
uncertainty` to say which; a question that fits none of them is not asked.

The visual review of a change (`/work-on` Phase 3, the diagram step) is one product question, `--kind product --topic visual-review` (the marker the dashboard canvas requires): does this picture of the change match what the feature should do? The run waits for the answer.

`/plan` asks at most three product questions per plan, each one card on the dashboard and in an interactive run alike, each `--kind product` with its topic: `--topic plan-frame` (Phase 1: go, change or no-go on the frame; the product-model draft, when the plan bootstrapped one, is a second `plan-frame` card of its own), `--topic plan-confirm` (Phase 3: every CONFIRM row of the decision register on one batched card) and `--topic plan-final` (Phase 8: the product ambiguities, review questions, open BLOCKING findings, new concept overlaps and product-rule proposals; in committed mode it also carries the publish consent, "Option A also pushes `plan/<KEY>` and the contract branch and opens the plan PR", and with nothing else to ask it is one short publish question; otherwise skipped). These three are the owner's rulings on one-way doors, not approvals, so the approval lint below does not apply to them; format, anchor and validator problems never reach any of them.

**Never ask for approval.** No "approve the plan" or "approve all six
revisions", no "may I push, open the draft PR or mark it ready" (the standing
authority below grants them), no "retry or stop" after a transient failure
(the runner retries), no confirmation of a plan drift that changes nothing
about what the feature does. Do the step and log it.

**A reversible ruling goes with the recommendation.** A plan revision for
which a recommended reading exists and whose impact is low (it changes no
behaviour the dossier promises and no public contract another dossier
depends on): take the recommended reading, write it into the dossier, log
`PROVISIONAL-RULING: <what>, <why>, <how to reverse>` in `## Build log`, and
list every provisional ruling in a "Rulings to review" section of the PR
description, so the owner can overrule it after the fact. A high-impact or
product-level revision still goes to the owner.

**Contract-review ambiguities are the run's to rule**, whatever the
reviewer's `IMPACT:` mark: settle each by a dossier citation, or rule it
provisionally the same way (`/work-on` Phase 3). `IMPACT: high` means a
blind test author observes the difference, not that the owner must pick.
Only a reading that changes what the product does for someone outside the
code (a user-visible behaviour; an event, API, file or stored format another
system or team consumes; a cost, security or data-retention choice), with no
dossier sentence deciding it, goes to the owner. Never ask the owner to
confirm a list of readings already ruled.

**A moving upstream head is no question.** Never ask whether a blocker's branch
is green or final, or whether to hold for it: build on its current head, log it
and finish (`/work-on` Phase 0).

**Merge conflicts:** resolve them, keeping both sides' intent, and prove the
result with the tests and gates, as `/resolve-merge` does. Ask only when the
two intents conflict at product level.

**Bugs found along the way** (deferred items, `/fix-deferred` items, failures
in arbitration): fix them through the normal flow without asking. Ask only
when the fix would change product behaviour or a contract.

**Budget exhaustion** where one more correction round is the recommendation:
take that round once, log it, and ask only if it fails too.

**Timing is unchanged:** ask as early as possible, keep working on what does
not depend on the answer, and block only when nothing else can proceed.

### What is worth asking

The owner's attention is the scarcest thing in the pipeline: a question
stops the run and frees its slot until it is answered. Within that policy, ask
only what needs the owner's judgement:

- **Technical, architectural or product design:** two defensible designs, a
  trade-off the dossier does not settle, a scope or behaviour change, a
  contract ambiguity the plan leaves open whose readings differ in what the
  product does for someone outside the code (see the ask policy above).
- **Issues:** a blocker you cannot fix inside the dossier's scope, a failure
  you cannot attribute, evidence that the dossier is wrong or obsolete, a
  conflict between the findings of two review passes.
- **Actions outside the run's standing authority** (below): merging, a push
  to a protected branch, a force-push or history rewrite, a ticket create or
  transition, deleting anything not the run's own, finalizing time logs,
  anything touching a repository the owner does not own.

Never ask for what the run already has authority for, or what the plan
already settled. Do it, record it in `## Build log` with the usual line, and
name it in the run's summary, where the owner sees it without being stopped.
**A run started by the runner (dashboard Start, `run_dossier.py`) carries
standing authority for:**

- the worktrees the command creates, and removing them when done;
- pushing the dossier's own branch, and opening or updating its draft PR
  into the base or the accepting stub (`SUITE-RUNNER: … push and draft PR:
  yes`, with the source `runner start`);
- one more correction round when a budget runs out and that round is the
  recommendation, taken once and logged;
- the readings, defaults and choices the dossier already records (its
  contract, its criteria, its rulings): carry them out, never re-confirm
  them. Only a reading the dossier leaves open is a question;
- a graduation issue in the plugin repository (`agentic-software-development`,
  the owner's): open it and record its number;
- a repository rule written from this build (Phase 8b): commit it on the
  dossier's branch; the owner ratifies it by reviewing and merging the PR.

**Every run, runner or manual, has standing authority for the build's own
ticket** (the dossier's `ticket:`): its one comment when the PR opens, and
the proof files attached to it (`tracker.py comment`, `tracker.py attach`,
`proof_run.py attach`). Never ask for these. Creating a ticket and moving one
to another state stay questions.

**A red CI check outside the change is never a question.** The session
decides it by this policy and records it (the full text is in
`references/work-on/phase-9.md`, step 4):

- It re-runs the failed jobs itself (`gh run rerun <id> --failed`, or
  `wait_ci.py --rerun-failed`), at most **2 re-runs per head**.
- A test that fails outside the files the change touched and passes locally is
  a **suspected flake**: record `CI: red <check> — suspected flake: <evidence>`
  in `## Build log` and the PR description, or as a deferred item. Do not ask.
- When the budget is used up and the failure still lies outside the change,
  the session ends its CI wait with that failure noted (`CI: red <check> —
  not this change, 2 re-runs used`). It does not ask; the stub integration
  (`/stub`) owns cross-dossier red.
- Only a red check inside the change's own files stays a fix-it item.

Example of what must not be asked (W-197.Q8, 2026-11): "PR 670 fails one
unrelated-looking CI test; re-run it or leave it?" after the session had seen
it fail twice, outside the change's files, passing locally.

**An approval that only a metadata field invalidated is never a question.**
A diagram approval is keyed on the diagram's content without its pure metadata
(the commit it was drawn on, code links such as a renamed migration file, line numbers); only the visible content (participants, messages, labels, order, kinds) invalidates it. When only those
moved, the approval carries: record `approval carried: metadata only
(<fields>)`. Example of what must not be asked (W-118.Q7, 2026-11): "Do you
re-approve the repository index build sequence diagram, unchanged since your
Phase 3 approval?"

A batch question ("approve these 6 readings", "may I push and open the
draft PR", "may I open the issue", "retry or stop") is a sign the answer is already given:
check the dossier and this list before asking. Under a terminal run without
the runner, the gates of the command still ask, once, at its start.

### The card layout

Every card follows one layout, bottom line up front: the owner reads the
first two lines on a phone and can answer from them.

```text
<the decision, one line, ending in ?>
**Recommendation:** <key> — <why, in one line>
- <context: at most 6 bullets — the evidence, what each option costs, which one is hard to reverse>
**Details**
<scope, unknowns, overlap, the long evidence>
```

- **The decision comes first**, as the question the owner answers. Not a
  title, not the background: a reader who stops after line one knows what is
  being asked.
- **The recommendation is right under it**, with its reason in one line.
  Every `--recommend` needs that line.
- **One decision per card.** A second decision (a `Q2`, a product-model
  draft to approve beside a frame) is its own card. Only the batched
  `plan-confirm` and `plan-final` cards hold several parts (`Q1`, `Q2`, …,
  one line each) by design, and only they skip the context limits below.
- **Context is short:** at most 6 bullets and 1,500 characters before
  `**Details**`. Each option's consequence says what happens and what it
  costs; mark the one that is hard to reverse (one-way).
- **Everything else goes under a `**Details**` line.** The dashboard folds
  it, and Slack shows only the front with a pointer to the dashboard.
- A plain decision card needs its recommendation and at least one context
  bullet in the body; a one-line question alone is not enough there.

### Product context: in the pop-up, not in the question

The owner has not read the code and does not remember every feature by its
name. What a thing in the question **is** (the feature, the resource, the user
it serves) does not go into the question text: give it as
`--context "TERM|what it is and what it does for the user"`, one per product
thing the card names, at most 12, one or two sentences each. The dashboard
shows a **Context** button on the card that opens them in a box; the question
stays the decision. Use the product model's term and meaning when it has one.
A `plan-confirm` card from a run is refused without at least one `--context`:
give one for every product thing its parts name.

On the dashboard the first message is laid out for reading: the decision as
the heading, the recommendation set apart under it, and on a batched card each
part (`Q1 (DR-1): …` and the lines under it, up to the next part) as a block of
its own with its number and register row. So start each part on its own line
with `Qn (<row>):`, and put its choices on that line or under it as
`a) … b) …`.

`ask_owner.py ask` checks the layout in a run the runner started and refuses a
card that does not follow it (exit 2, `REFUSED:` with what is wrong and the
layout); reword it and ask again. A plain card (no `--topic`) is also refused
without a recommendation (`--recommend` or a `**Recommendation:**` line) and
without at least one context bullet: the why, what each option costs and the
recommendation go in the question's body, never in a later `reply` (the card
would show a one-line question and the substance in a follow-up box). An agent
`reply` within five minutes of asking, before the owner wrote, prints a
warning to that effect. A `run-failure` card is a report the
runner writes and is exempt; `ASD_ASK_LINT=0` turns the check off together
with the approval lint.

### Steps

1. Ask as soon as the question is known, in the card layout above, with every
   option's consequence and your recommendation, then go on with whatever does not depend on it.
2. Record `QUESTION: <id> — <question>` in the dossier's build log.
3. When nothing else can proceed, wait. Run
   `ask_owner.py wait <id>` as a background command and end the turn: the
   harness wakes you when it exits, and no request is made while you wait.
4. On `FOLLOWUP`, answer with `reply` (facts, not a new recommendation unless
   asked), then wait again. Under the runner a follow-up wakes the run **at
   once, without a run slot**: the owner is reading the card and waits for the
   reply. That turn is for the reply only (no other work, no sub-agent, no
   background command) and ends with `RUNNER: WAITING` on the same ids. The
   run takes a slot again, through the queue, when the owner picks an option.
5. On `ANSWER`, record `OWNER-RULING (<date>): <id> — <ruling>` in the build
   log, then continue. When the ruling is "its own dossier" (a follow-up),
   also log `FOLLOW-UP-DOSSIER: <key> — <one-line summary>; seed: <the description>`
   in the same step: the runner plans it (a D-item keeps `DEFERRED-TRIAGE: D-n → dossier`).
   With `auto_work.followups: approve` in the repository profile the marker only proposes a dossier: automatic work asks the owner, and only the owner's approval starts the plan run (`references/formats/repo-profile.md`).

## The server

- **Watch:** it reads the store at start and on every change (`fs.watch`, plus
  a 10 s rescan).
- **New question:**
  - a macOS notification (`osascript`), titled with the repo and dossier;
  - a Slack message in the repo's channel: the question, `blocks`, each option as a button and as a
    line with its consequence, the recommendation, and a link to the page.
- **New agent reply:** posted into the question's Slack thread.
- **Reminder:** an open question whose last line is an agent line is notified
  again 30 min after that line, then 1 h later, then every 2 h. A new agent
  line restarts the schedule; a server restart sends no backlog.
- **Page** `GET /`: a dashboard (see Dashboard): the repo cards, then the queue of
  open questions, then running dossiers, this week's stub, stubs and open work.
  - **Accounts** (home): one card per registered login (`~/.agentic/accounts.json`)
    with its email and plan, "next runs use this" on the account the next
    stage starts on, a "blocked until …" chip while the runner has it marked limited, the
    5-hour and weekly meters with their reset times (`~/.agentic/usage/`), and
    how many live runs use it. **↻ Check usage** POSTs `/api/accounts/refresh`,
    which runs `run_dossier.py usage` in the background. Each card shows the
    repos the account is reserved for ("only a, b", or "every repo");
    **change** opens one toggle per known or already reserved repo, and a
    toggle POSTs `/api/accounts/repos` (`{name, repos}`), which writes the
    entry's `repos` in `accounts.json` (an empty list removes it). The change
    applies from the next account choice of the runner.
  - **Accounts:** a limit the runner recorded no longer shows once a later
    reading says the account's windows are open (`limitSuperseded`; the
    runner's `pick_account` uses the same rule). Two accounts logged in with
    the same email are flagged "same login as …": they share one set of limits.
  - **Running now** (home): every live run across repos (running, waiting,
    paused) with its step, account, sub-agents at work this stage, context and
    last activity; the header counts runs, working runs and sub-agents. A
    `/plan` run counts like a build: a dossier being planned is live (Running
    now, the stub card's In progress, its timeline), including one `/plan` is
    writing from a deferred item (its run `<repo>.<src>.plan-<D-n>`, found
    through the dossier's `DEFERRED-SOURCE` line, `runnerOf`). Before that
    dossier exists, the run shows as "Planning: <item>" linked to the source.
  - **Start runs the next flow:** **Plan** on a planned dossier (`/plan <ID>`,
    `run_dossier.py <ID> --command plan`), **Start** on a ready one
    (`/work-on`); **Resume** reruns the flow that stopped, with its items.
  - Each open question is a **chat until a button closes it**: the question,
  then the owner's typed messages and the agent's replies in order ("Waiting
  for the agent's reply…" while the owner spoke last), then the buttons, then a
  text box with one **Send** button. Typed text is always a follow-up and the
  question stays open. The agent answers it in the chat, and when it reads as
  an answer or an instruction it adds that reading as a button
  (`ask_owner.py reply <id> --text … --option "D|Confirm: <reading>|<what
  happens>"`). **Only a button closes a question**, so every question ends with
  one press; the agent never closes one itself. When its recommendation
  changes, the agent moves it (`ask_owner.py reply <id> --text … --recommend
  <key>`), and the page highlights the new key. (`ask_owner.py accept`, and an
  `answer` with `accepted: true` from older runs, still count as an answer.)
  Slack thread replies follow the same rule (`replyKind`).
  - It refreshes every 5 s, patching the DOM so a half-written text box and
    the scroll position survive.
- **The runs MCP server** (`shared/claude/runs-mcp.ts`, registered in the
  plugin's `.mcp.json` as `runs`): the dashboard for agents. It is a thin
  client of this HTTP API (port `ASD_QUESTIONS_PORT`, default 7317), with no
  state or rules of its own, so the page, Slack and agents always agree. Read:
  `runs_overview`, `run_detail`, `deferred`, `stubs`, `stub_detail`, `questions`, `question`,
  `runner_log`. Act, exactly as the page's buttons: `answer_question`,
  `reply_question`, `message_run`, `run_control` (start, resume, stop,
  fix-deferred), `set_priority` (a dossier whose runs skip the slot queue and
  the cap; references/runner.md, "Priority dossiers"), `plan_item`,
  `merge_preview`, `merge`, `block_ruling`, `write_summary`,
  `refresh_usage`. A dashboard that is down is reported as
  such. **Only sessions in this plugin's own repository** (any worktree of
  it; `ASD_RUNS_MCP_REPOS` widens the list) get the tools: elsewhere,
  runner stages and implementers included, `tools/list` is empty and a call
  is refused. Test: `shared/test/runs-mcp.test.ts`.
- **API:**
  - `GET /api/questions?state=open|all`
  - `GET /api/questions/<id>`
  - `GET /api/runs`: all dossiers with stage, session, PR, updates, runner
    state and answered Q&A as JSON, plus `disk` (the last disk reading, see
    `references/runner.md`, "Disk space"); `GET /api/stubs`: stubs per repo and the
    open-work repos; `GET /open-work/<repo>`; `GET /dossier/<repo>/<ID>`
  - `POST /api/questions/<id>/messages` with `{"kind": "followup"|"answer", "text": "...", "option": "A"}`.

  The server writes the owner line with `via: page` and mirrors it into the
  Slack thread.
- **Binding:** it binds 127.0.0.1 only.
- **Slack:** Socket Mode, over the server's own outgoing WebSocket.
  - **Credentials:**
    - the bot token comes from the keychain item `asd-slack-bot`;
    - the app token comes from `asd-slack-app`;
    - the owner's member ID is `$ASD_SLACK_USER`.
  - **Channels:** one private channel per repo, named after the repo
    (lower case, other characters as `-`; `<name>-pipeline` when the name is
    someone else's channel). The server creates it on first use, invites the
    owner, and posts that repo's questions and run threads there. The app
    needs the bot scopes `groups:write`, `groups:read`, `groups:history`,
    `channels:read` and the event `message.groups` for this. Without them it
    falls back to the DM and logs why once per repo.

    Without the tokens or the member ID the server runs without Slack and logs
    that once.
  - **What counts as what:**
    - a button press is an `answer` with that option;
    - every thread reply is a `followup` (the agent answers it and, when it
      reads as an answer, adds a button for it, as on the page);
    - a DM outside a question's thread goes to the **DM agent** (below);
      other messages in a repo channel are left alone;
    - `status`, `update` or `?` alone (or `status W-128`) in a repo channel or
      a run thread asks for a run status (below). With the DM agent off
      (`ASD_DM_AGENT=0`) it works in the DM too, and other DMs get a pointer.
  - **After an answer:** the question message is updated to show the answer,
    and gets a ✅ reaction.
  - **Connection:** the server reconnects on a `disconnect` envelope, a
    closed or errored socket, or, when `ASD_SLACK_IDLE_MS` is set, a socket
    silent that long (off by default: Slack sends no app-level heartbeat),
    with backoff. Exactly one socket is live: the old one is
    closed before a new one opens. Each envelope is acked first thing.
  - **Duplicates:** Slack redelivers on reconnects. A message
    (`channel:ts`) or button press (`message_ts:action_id:trigger_id`) seen in
    the last 10 minutes (2000 kept) is acked and dropped, logged as
    `slack duplicate`.
  - **Log:** every dashboard log line starts with an ISO UTC time.

## Dashboard

`shared/questions/runs.ts`, `stubs.ts`, `runstore.ts`, `timeline.ts`,
`controls.ts` and `events.ts`, rescanned every 30 s and cached; the page is
one card-based single-page app with deep links. The last runs and stubs views
are also kept in `~/.agentic/view-cache/` (`ASD_VIEW_CACHE_DIR`), so a
restarted server answers at once from them while its first scan runs.

- **Sources:**
  - candidate roots: the `cwd` of the newest transcript in each
    `~/.claude/projects/*/`, every `root` of a question, and `roots` in an
    optional `~/.agentic/repos.json`; each checkout's worktrees; only dirs
    with `.discovery/dossiers/*.md` count; per dossier id the copy with the
    longest `## Build log` wins;
  - transcripts whose `cwd` is the worktree or below (last 256 KB): session
    state, context size, request count;
  - `gh pr view` per running dossier (2 min cache, 10 s timeout);
  - phase names: the first heading of `references/work-on/phase-<n>.md`;
  - run updates `$ASD_RUNS_DIR/<repo>.<ID>.jsonl` (lines may carry
    `auto: true`) and runner state `<repo>.<ID>.runner.json`
    (`references/runner.md`; a dead pid reads as stopped), re-read on every
    request;
  - stubs: per repo main checkout `git ls-remote --heads origin 'stub/*'
    'release/*'`; per branch `gh pr list --head <b> --base development`.
    **A stub shows only the dossiers implemented on it**: the first-parent
    merges `origin/development..origin/<b>` of the local refs (the dashboard
    fetches the `stub/*`, `release/*` and `development` remote-tracking refs
    of each main checkout itself, every `ASD_STUB_FETCH_SECS`, default 180,
    0 = off; nothing else moves), mapped by PR
    number to the PR numbers taken from the URLs in the dossiers' `pr:` field (or by a fix-branch name). An open PR
    into the stub does not count. State: `accepting`, `integrating` (stage =
    last `## Step N`/`Round` heading of `.discovery/analysis/stub-*.md`),
    `merged`. Cached 2 min, failures omitted;
  - open work: `scripts/generate_open_work.py` (see the code), served at
    `/open-work/<repo>`;
  - **the Merge button** (stub card rows in "PR open · waiting for your merge",
    and the dossier header): `GET /api/runs/<repo>/<ID>/merge` is the dry run
    the confirm shows ("would merge #427, #429 into stub/… as one stack");
    `POST` puts the dossier in its repository's **merge queue**
    (`merge_dossier.py --enqueue`, `<repo>.merge-queue.json`, first in, first
    out; `{cancel: true}` leaves it). One worker per repository works the queue
    to the end, one dossier at a time: it waits for the dossier's own run, asks
    GitHub whether its PRs conflict, and if they do starts the dossier's agent
    on `/resolve-merge` (merge the stub into each branch, keep both sides,
    check no hunk was lost, prove it, push; never rebase or force-push) and
    waits for it; then merges by script, then runs `/after-merge` to its end,
    then takes the next. While the head waits on its agent (a `/resolve-merge`
    run queued for a run slot, or its own run), the worker does not idle: it
    goes on behind it and merges the later dossiers that are mergeable right
    now (clean, up to date, checks green, no agent needed), keeping the head at
    position 1 to be retried when its run ends. Nothing is merged ahead of a PR
    it is based on, a stack that needs an agent too (or checks still running)
    keeps its place, and a non-code PR keeps its order (`ASD_MERGE_AHEAD=0`
    turns this off, `ASD_MERGE_AHEAD_EVERY` is the seconds between passes, 60).
    A dossier that still conflicts, or whose run fails,
    is marked failed with why and the queue goes on. Chips: in the merge queue
    · #n, merge waits for its run, resolving merge conflicts, merging…, merged
    · cleaning up. No agent merges: the script finds every open PR whose head
    names the id, refuses unless they are one chain whose bottom goes into an
    open stub, none is a draft and no run of the dossier is live, links them
    (`gh stack link`), merges the stack (`gh stack merge <top> --yes --merge`,
    all or nothing; one PR: `gh pr merge --merge`), checks each is MERGED,
    marks them started for the detector and starts `/after-merge`. State:
    `<key>.merge.json` (merging, merged, failed and why);
  - **Integrate a stub** (the open stub's card and its page): **Integrate**
    runs `merge_dossier.py --integrate <stub>` in the background. First it
    opens the stub's PR into development, which **closes the stub at once**:
    the next build cuts or takes the next stub. Part 1: every
    finished dossier on the stub at that moment (a ready PR, no live run; the
    merge queue lets only these into a closed stub) goes through the
    merge queue, first in first out, conflicts to its own agent, cleanup after
    each. Part 2, once all merged: `/stub` on the runner (key
    `<repo>.<stub slug>`: the full stack run, the audit, the stub's PR into
    development). A dossier still in flight (a draft PR or a live run) is left
    out; once the stub is in development, the merge queue moves its PR to the
    accepting stub (one that already holds the integrated batch; it cuts
    `stub/<today>` from development when none exists, `stub/<today>-2` when a
    stub of that name already merged) and merges it there. That includes a PR
    GitHub moved to development when the merged stub's branch was deleted on
    merge (its timeline names the old stub); with automatic work on, every such
    leftover is moved once right after the stub merges (`merge_dossier.py
    --carry-over`). Before that it waits, so its PR never carries the old batch. The stub page
    shows the run like a dossier's: state, Stop, Resume /stub, the Now panel,
    and its timeline with a "Merge the finished dossiers" section, then the
    /stub steps. The whole stub card opens that page. An integration that
    failed offers **Integrate** again on the card and the page; nothing offers
    it while the merges or the /stub run are going.
  - **Scripted merge of the stub** (off until `land_stub.py --enable --root R`,
    per repository): `merge_dossier.py --revive` looks at a stub whose integration
    reached /stub, and `land_stub.py` merges its PR into development when the run
    ended done and every check holds on the current head: GitHub's merge state
    `CLEAN`, all checks and the `local-stack` receipt green, the result block
    `/stub` writes with no gap, unresolved item or `ATTENTION:` line, no open
    question, no open PR of this integration into the stub, no change to a guarded
    path. Otherwise the PR stays the owner's, and the stub page and timeline say why.
  - **Automatic work** (a toggle per repository, off by default; `auto_work.py`).
    One switch, on the repository's page and as `auto_work.py --enable --root R`
    (`--disable` turns it off). It is one switch with the scripted stub merge
    above, not two: a cycle ends with that merge, so `--enable` turns
    `land_stub.py` on for the repository too (`land_stub.py --enable` alone still
    works for a repository that wants only the merge). A cycle: the stub's PR
    into development merging (or **Start cycle now**) snapshots the frontier once,
    the dossiers `ready` with every `blocked_by` done (to /work-on) and the
    `planned` ones with every `blocked_by` done (to /plan, then /work-on; a plan that
    ended done without making the dossier `ready` is run again, after a tick or two
    for a late status write, as "plan round n", until it reads `ready`; while that /plan's plan PR is still open the member only waits
    for it to merge, with no pause and no question, and a plan PR closed unmerged is planned again), plus
    every dossier already in flight (`building` or `review`, a live run, or `pr`
    or `done` with deferred items still open: its run is waited for, then it gets Fix all
    deferred, so integrate never runs past it; such a blocker is not `done` for its
    dependents, which start the cycle after); only that snapshot is worked, what becomes eligible later waits for the next
    start. Every member starts through `run_dossier.py`, so the slot cap, the
    `queued` state, the account routing and the owner questions apply unchanged.
    A member whose build finished (status `pr` or `done`) gets "Fix all
    deferred" exactly as the Deferred button sends it (every open item;
    one the owner ruled "leave open" is dropped, so it is no longer open). When every member is finished (its fix run done
    and no open item left), the non-code PRs are merged as "Merge all" does and
    awaited, then the stub is integrated (the Integrate button), then
    `land_stub.py` merges the stub PR; that merge starts the next cycle. A stub PR the
    owner merged by hand counts as well: the server sees it on GitHub (the facts'
    `mergedStubs`) and writes `merged` into the stub's integrate file, so every reader agrees. Owner
    questions and diagram reviews are only waited for, never answered, skipped or
    timed out. A run that ends `failed` or `stopped`, never shows up (a run `queued` for a slot counts as shown;
    one with no trace after the grace is started once more, recorded as `retried`,
    and only a retry that also shows nothing pauses), a
    non-code PR that cannot merge, a failed integration or a failed /stub run
    is a pause with its reason on the page. A pause holds one batch, not everything (the owner's ruling:
    one failed batch must not stop unrelated work): a failure that belongs to a batch (a member's, or a docs, Integrate or
    /stub step of a handoff) holds that batch only, kept in `paused_batches` of the state file; the other batches' members,
    handoffs and starts go on. A failure that belongs to no batch (a member with no batch, a full-mode docs, Integrate or
    /stub step) still pauses the whole cycle (state `paused`), as does a `paused` stored by an earlier version. The page lists
    each held batch with its reason and its own **Resume batch** button; **Resume** (no batch) lifts the cycle-wide pause. A /work-on that ends done
    with the dossier not at `pr` or `done` should not happen: its own agent is asked once
    per launch (`run_dossier.py chat`; state "asked the agent why it stopped at <status>",
    no pause), and only if the status still is not `pr`/`done` after its reply (first 200
    characters in the reason), or after `ASD_AUTO_WORK_ASK_WAIT` seconds (default 1800) with
    no reply, or when the chat cannot start, does the cycle (or the member's batch) pause; nothing retries by
    itself, **Resume** (or `--resume`, `--resume --batch B` for a batch) goes on. Turning it off starts nothing new
    and never stops a live run. The decisions come from the script, not an agent,
    on the page's 2-minute interval: the server hands it the facts on stdin
    (`--tick --facts -`). State: `~/.agentic/runs/<repo>.auto-work.json`
    (`cycle`, `step`, `phase`, `started`, `stub`, `paused`, `paused_batches`, `members` with `stage`,
    `state`, `error` and `batch`), written atomically; routes `GET`/`POST /api/autowork`
    (`enable`, `disable`, `start-now`, `resume`; `resume` takes an optional `batch`). Env: `ASD_AUTO_WORK_BIN`,
    `ASD_AUTO_WORK_GRACE`.
    **Blocked tickets** (`auto_work.plan_blocked`, default on): a built dossier's `blocks:` ticket keys with no dossier and no
    `/plan` run of their own each get one `/plan` through the runner (see "Automatic work" in `references/runner.md`); in both modes.
    **Mode** (`auto_work.mode` of the repository profile, `references/formats/repo-profile.md`; the repo page says it
    next to the switch). `full`, the default, is everything above. `handoff` (a repository where a person merges into
    the target) stops at the stub's PR:
    - **No fixing of deferred items.** No "Fix all deferred", no held-fix rounds; open items stay open for the owner. A
      member is finished when its build is (`pr` or `done`, no live run of it), whatever its open items, and such a
      dossier is not adopted for them either. Eager merge still puts a finished dossier (open items or not) on its own
      stub or feature branch: that is integration, not delivery.
    - **No automatic merge into the target.** `--enable` writes only `auto_work` (never the scripted merge's
      `enabled`), `land_stub.py --enable` refuses, `land_all` skips the repository even if its switch was set, and `land`
      records `skipped`.
    - **Non-code PRs** are merged only into the batch's own stub/feature branch (`merge_docs_prs.py merge --into
      <branch>`, before that batch's Integrate); a PR into the base branch is never queued.
    - **Per batch.** A batch is a stub or feature branch: `batch:` of the dossiers sharing one, or with
      `delivery.stub.unbatched: own` one batch per dossier. When every member of a batch is finished and nothing else of
      it is in flight (a sibling building, in review, with a live run, or eligible to start; a sibling still blocked by
      something unbuilt is not waited for), that batch's Integrate (`merge_dossier.py --integrate <branch>`) starts, which
      leads to its /stub run, which verifies and marks the PR ready. The batch then waits for the owner. Batches are
      independent: one slow batch, or one waiting for its owner's merge, never holds another's Integrate or /stub. The owner's
      merge of the PR (the facts' `mergedStubs`, which writes `merged` into the integrate file) is the end of that batch's
      work; its members leave the state. A pause (a failed run, Integrate or /stub) holds that batch only, as above; the others go on.
      Every tick also adopts an orphan batch: a named batch whose dossiers were all finished and merged into its branch
      before auto work came on, with no handoff record and no merged stub PR, is handed off the same way (docs, Integrate,
      /stub, wait). Where its Integrate or /stub run is already going or done it is only recorded as waiting, never started again.
    - **No cycle.** There is no START at a stub merge: the frontier (`ready`/`planned` with every blocker `done`, plus
      dossiers in flight) is pulled on every tick, like the kanban pull, so a newly eligible dossier never waits for an
      unrelated batch's human merge. Members, a `handoff` record per batch branch (`phase`: docs, integrate, waiting)
      and `done_batches` are kept in the state file; **Start cycle now** has nothing to start.
    Owner questions, pauses, the slot cap, queueing and retries are the same in both modes.
  - **Eager merge** (a switch per repository, on by default; `auto_work.py`).
    `auto_work.py --eager-merge on --root R` (`off` turns it off; `--status` shows
    it). It is its own switch, kept in the same file as automatic work, and works
    with automatic work on or off. When it is on, a dossier is put on the open stub
    through the merge queue (`merge_dossier.py ID --enqueue`, what the Merge button
    does) as soon as it is finished: its build is done (`pr` or `done`), no run of it
    is live (so its fix-deferred run is over) and no open deferred item is left
    (dismissed, fixed and converted ones do not count; one the owner ruled to stay
    open does not either). It needs an open pull request into an open stub. The
    stub grows during the week, and Integrate has little left to merge before /stub.
    A dossier with a `<repo>.<dossier>.merge.json` record (queued, running, waiting,
    merged, failed or cancelled) is not put on again, with these exceptions: a failed
    merge is retried by itself when the failure was transient (CI still running or
    timed out, a gh or network error; at most twice per head of the stack) or when a
    later run of the dossier started after the record and has finished (one timeline
    line says so). A cancelled one, and a failure that needs a human (a conflict, red
    checks, spent resolve-merge attempts), wait for the owner. Non-code PRs are not touched. Integrate only merges the dossiers that
    still have an open PR into the stub, so it skips what is already merged. The
    server sends a switched-on repository's facts on the 2-minute tick for either
    switch. Off, nothing of this runs.
  - **One merge queue for both kinds of PR** (`merge_dossier.py`): a
    dossier's stack into its stub, and a plan or docs PR into development
    (`--enqueue-pr`). FIFO per repository, one worker. Each item goes through
    the same steps, cheapest first: GitHub's mergeability asked again while it
    says UNKNOWN; a dossier id or ADR number the base already holds renumbered
    on the branch by script (`--finalize-ids` for ADRs), pushed; red checks
    re-run once; then the dossier's agent (`/resolve-merge`, a fresh run under
    the dossier's key) for a content conflict or a check still red; then the
    script merges. The agent's push can turn up the next failure, so one attempt
    gets up to three agent rounds. A migration whose number the base or the stack
    already has goes to the agent too, before any check is waited for: a fresh
    database could not migrate, and CI without a database cannot see it. A stack
    also runs `/after-merge`; a non-code PR does not, and
    nothing in it touches a stub. An item that still cannot merge is marked
    failed with why, and the queue goes on.
    **A merged dossier's failure questions close by themselves:** the moment
    the queue (or the Merge button) records a dossier as `merged`,
    `merge_dossier.py` closes its still-open "The run of X failed at stage N"
    questions (asked with `--topic run-failure`; older ones are found by that
    text) with an answer from `runner`, option B, "Closed automatically: X was
    merged; the failed run is no longer needed". The dashboard counts it as
    answered and Slack marks it so. A question a live run still waits on
    (runner.json: live pid, the question in its `questions`), an answered one
    and every design or product question are left alone.
  - **Non-code PRs** (repo page, under the stubs): every
    open `plan/*` or `docs/*` PR into `development` or into an open stub (a
    `stub/*` still on origin whose PR into `development` has not merged; each
    row shows its `base`; a PR into a merged or deleted stub or a feature
    branch is left out), each with why it can or cannot merge now
    (`scripts/merge_docs_prs.py
    list`): code files in it, a draft, a conflict, red or running checks, or a
    dossier id that another open PR, `development` or its own stub already has (two
    concurrent plans can mint one number; renumber the later one with
    `validate_pipeline.py --finalize-ids`). **Merge all** puts every open
    non-draft one in the merge queue above, oldest first; each row shows its
    queue step (`GET`/`POST /api/repo/<repo>/doc-prs[/merge]`). Non-code PRs
    waiting in a row go through as one batch: one `plan/queue-batch-*` PR, one
    CI run, one merge. A member that conflicts or a batch that stays red goes
    one PR at a time (`ASD_MERGE_BATCH=0` always does). An outage or a GitHub
    5xx is waited out for as long as it lasts, and a queue whose worker died (a
    logout, a reboot) restarts within two minutes of the dashboard running.
  - **the merge detector** (`merges.ts`): every 2 min, `gh pr list --base <stub>
    --state merged` per open stub. A PR merged since the last look, mapped to
    its dossier by the PR number in `pr:` (taken from its URL) or the id in its head branch, starts
    `run_dossier.py <ID> --command after-merge --items <PRs>` once (sonnet);
    a dossier with a live runner waits for the next poll. A `/stub` run's own
    fix round (`fix/<ID>-stub<date>-<n>`) starts nothing: the stub run still
    works in that worktree and cleans it itself. The first look only
    records a baseline in `<repo>.merges.json`. Only a main checkout counts
    (a worktree is skipped). `ASD_MERGE_DETECTOR=0` turns it off.
- **Pages (all deep links):**
  - `/` Home: one card per repo (the badge: dossiers in progress or on the
    oldest open stub, each once; open questions; that stub's state), and directly under them the **queue of
    open questions** across all repos, oldest waiting first. Each is a compact
    card: repo and dossier chips (the dossier chip links to the dossier), the
    question, how long it has waited, what it blocks, and the answer controls
    inline (options with consequences, the recommendation highlighted, the
    follow-up box). With none it shows one muted line "No open questions."
    There is no Open questions card. Header with Slack status and the last
    update;
  - **Repo label:** a root that is not a git checkout (it only holds
    `.discovery/dossiers`, like `~/Documents/Twipe/repos`) is labelled by its
    path relative to the home directory ("Twipe/repos") wherever a repo name
    is shown. The basename stays the identity in routes and keys;
  - `GET /questions`: the same queue at full width, every open question with options and consequences, the
    recommendation highlighted, thread, follow-up and answer, each linking to
    its dossier (`GET /questions#q=<id>` scrolls to one; old `/#<id>` links
    redirect);
  - `/repo/<repo>`: under the repo's **open questions** (inline answer
    controls, shown only when any are open), two full-width sections, one
    under the other: first the **stubs**, then **Open work**, the
    complete open-work report in a same-origin iframe sized to its content (no
    inner scrollbar; re-sized on load, on content change and on report
    refresh). It is generated with `--embed --link-base /repo/<repo>
    --simplify-default`. Embedded, the report drops the suggested next
    action, the count tiles and the pipeline bar, and draws the dependency
    graph left to right as one layered drawing: each independent flow laid
    out alone and stacked, a dossier with no dependency link at all as a chip
    in an "Independent" row above it, no Start boxes, a root placed next to
    its first dependent, edges orthogonal with rounded corners in per-source
    lanes between the columns (edges from one dossier share a trunk), and on
    hover the whole chain before and after a dossier lit while the rest
    dims. Only the done frontier is drawn: no edge between two finished
    dossiers, a finished prerequisite dropped when a newer finished one
    already implies it, so done work is one thin layer in front of the open
    graph; the Simplify toggle is hidden. The dashboard is always dark. A
    drawing wider than the column scrolls inside its panel. A ready dossier
    whose blockers are all done carries a ▶ (graph box, Independent chip,
    flight-plan row): two clicks POST `/api/runs/<repo>/<ID>/start`, which
    re-checks eligibility and starts `run_dossier.py` in the background. The
    server passes each dossier's live control (`--run-controls`), so a dossier
    whose run stopped or failed shows ↻ (resume) instead, and the report is
    regenerated when a runner starts or stops. The
    silo section also lists, under "Deferred on merged work", the dossiers with
    open deferred issues that no active silo card shows; a dossier on a card
    shows its deferred count on its row instead. A repository whose profile sets
    `features.deferred: false` shows no deferred items, counts or Fix deferred
    anywhere (`runs.ts` `withProfile` empties them). A dossier's
    page shows its **Deferred issues**, parsed from the ledger in its build log
    (`- D-n <kind> <title> — <path:line> — <risk> — <why> — contract: <c> — effort: <e>`;
    the report's summary table supersedes the line's contract and effort, and
    lines from before the two fields existed show them only from the report). Each item reads
    "fixed in stacked PR" (`DEFERRED-FIXED:`), "→ dossier W-…"
    (`DEFERRED-DOSSIER: D-n → <ID>`, written by `/plan`), "own dossier · not
    planned yet" with **Plan it** (starts `run_dossier.py <ID> --command plan
    --items D-n`: a `/plan <ID> D-n` session of its own, `<repo>.<ID>.plan-D-n`)
    and a Copy button for the command (`DEFERRED-TRIAGE: D-n → dossier`: routed,
    no dossier written yet), "being planned" while that run is live, then "→
    dossier W-…" from the new dossier's `DEFERRED-SOURCE: <ID> D-n` line; an item
    that is the same issue as another dossier's (its seed, or `DEFERRED-SAME`)
    follows that one, "deprecated" (`DEFERRED-DROPPED:`) or
    "not tackled". The timeline is one tab per run: **Implement dossier** (the `/work-on`
    phases) and one per later run (**Fix deferred issues**, **After the
    merge**), grouped by that command's own steps (`Step <n>` in the
    checkpoint name, else its words); the Now panel follows the newest. Every dossier page is a stack of collapsible panes (native
    `<details>`; open or closed is remembered per viewer in localStorage, and works without storage) under a sticky status header, with
    a **Needs you now** strip on top that answers open questions in place and a section rail with state badges: Dossier summary and
    the open decisions start open; history, answered questions and the timeline start closed. The dossier markdown is one pane per
    H2. The repo-wide **Standing rulings** live on the repo page (`/repo/<repo>#rulings`), last on the page and folded; the dossier page keeps a one-line link, which opens it.
    Each pane shows when it has content. Each
    item has a Plan button that copies `/plan <ID> D-n` (ledgers of dossiers last
    updated before 2026-11-03 and never run by the runner are ignored,
    `ASD_DEFERRED_SINCE`), the runner's full
    report is linked at `/deferred/<repo>/<ID>`, and the header has **Fix all
    deferred** on a `pr` or `done` dossier with open items: two clicks start
    `run_dossier.py <ID> --command fix-deferred` in the background. The
    Deferred tab lists one card per item (ID, kind, state, title, location,
    risk, contract and effort from the report's summary table, the reason it
    was deferred); a card still to tackle is selected by clicking it, and a
    sticky bar above the cards has Select all and the selection count. **Fix selected (n)**, two
    clicks, POSTs `{items: [...]}` to `/api/runs/<repo>/<ID>/fix-deferred`,
    which starts `--command fix-deferred --items D-1,D-3`: only those items,
    one stacked PR through the implementer and review flow; an item that looks
    too big for it is put to the owner as a question (own dossier, fix here
    anyway, or drop it). **A later run on a finished dossier** (`/fix-deferred`) opens its own
    timeline section, "Fix deferred issues", at the runner's `start` line,
    and its steps stay inside it; while it runs the header reads "Fixing
    deferred issues", the page opens on the timeline, and the dossier's row on
    its stub card carries a live "fixing deferred" chip. **Deferred fix progress** (dossier page, under the last reply): once
    `/fix-deferred` has run or runs, a bar and one row per item: fixed (with
    the stacked PR), being fixed (`DEFERRED-TRIAGE: D-n → direct` without its
    `DEFERRED-FIXED:`), own dossier, dropped; the stacked PR or the
    fix branch (`DEFERRED-FIX:`), the questions it waits on, and its latest
    note while live. The Deferred tab's cards carry the same states.
    **Blocked by the safety check** (top of the dossier page): every call auto
    mode refused in the current stage process that is not ruled on yet
    (`readBlocks`), with the exact command and the reason. A refusal from an
    earlier process (before the latest `stage N start`, restart or resume) is
    not open: nobody waits on it any more, and a stage that still needs the
    call hits it again. **Allow once** and **Deny** answer the agent's newest open
    question with a ruling that names the exact command; **Always allow in this
    repo** saves the rule in the box (default `Bash(<command>)`, widen it to a
    prefix; `checkRule` refuses `Bash(*)` and whole interpreters) to the repo's
    `.claude/settings.local.json` `permissions.allow`, then answers the same
    way. While the run is live it also leaves `<key>.restart`: when the ruling
    reaches the runner, it restarts the stage (a new process loads the rule)
    and hands the answer over with the checkpoints, instead of sending it into
    the old process. A stage that ends first clears the request. Each
    ruling is a `block-ruling` update. POST
    `/api/runs/<repo>/<ID>/blocks/<tool_use_id>` `{action: once|always|deny, rule}`.
    **The product summary** (`<key>.summary.md`, written by the runner after
    Phase 9) sits above the dossier on its Dossier tab; a built dossier without
    one offers **Write product summary**, which POSTs
    `/api/runs/<repo>/<ID>/summary` and runs `run_dossier.py summary <ID>` in
    the background. **A finished run's last reply** is the first thing
    on the dossier page (the runner's `result` line; for older runs the agent's
    last note before its final stage ended), with the owner's chat under it: a
    message POSTs to `/api/runs/<repo>/<ID>/chat`, which runs
    `run_dossier.py chat <ID> --text …`, resuming that session on its account;
    the reply appears as it lands. **A finished build's dossier** is read from
    its build branch (the id in the branch name, any case, or the dossier's `branch:` front-matter field; local or `origin/`)
    when that copy's build log is longer, since `/work-on` removes the worktree
    and the checked-out branch has the pre-build copy until the PR merges; the
    open-work report overlays the same copy. A done dossier stays under its
    stub while its PR into the stub is open. A click on a dossier
    navigates the top window to `/repo/<repo>/<ID>`. **Work by silo**
    (above Open work, `siloGroups` and `siloCard` in page.ts): one card per silo, the batch its dossiers build
    (`batch:` front matter, else with `delivery.stub.unbatched: own` the file slug; `runs.ts` `withProfile` puts it on
    each run as `batch`). A dossier belongs to the open stub that lists it, else to its batch's branch, so a batch
    with no branch cut yet is a silo too. A card shows the silo's name (the branch without its prefix), the branch,
    the stub's state chip, step, PR + CI dot and Integrate where the stub has them, "no branch yet" where none is cut,
    a question badge, **Builds towards:** the title and first summary sentence of its root dossier (the one no
    other dossier of the silo stacks under), a progress bar (merged, PR ready, building, parked, stopped
    mid-build, ready to build, planned) and the dossiers as a tree: a dossier blocked by one of the same silo
    sits indented under it; any other blocker not yet done is a "waits for W-n · <other silo>" or "waits for #n"
    chip on its row. Each open PR a dossier owns (its PR into the stub, a PR stacked on another branch, a live
    run's own open PR; `dossierOpenPrs` in stubs.ts, `prs` on each repo in `/api/stubs`) is a
    button on its row: the GitHub mark and "#n", green when ready for review, grey and dashed with a DRAFT badge when a draft that opens the PR in a new tab; a built dossier whose PR is
    PRs are all still drafts reads "built · PR still a draft", not "PR ready". Silos with an open question come first, then live work, then PRs and integrations, then
    work not started; empty open branches and delivered silos (every dossier merged, no stub PR left) fold
    below. A sub-item opens that dossier's view, the silo name opens the stub view. A collapsed
    "Merged branches" list closes the section. `/repo/<repo>/graph` redirects here.
    **Which in-progress dossiers sit under a stub** (`stubMembers`): one whose
    open PR targets that stub branch (`gh pr list --base <branch> --state open
    --json number,headRefName,url,isDraft`, cached 2 min, 10 s timeout; matched by the
    dossier's `pr:` PR numbers (taken from its URLs), its `branch:` field as the head, or its id in the head branch, repo-scoped;
    `plan/...` heads never count); plus a dossier in `building`/`review` (or
    with a live runner) that has no PR yet, under the **accepting** stub (the
    newest open stub with no PR into development, else the newest open stub).
    Ready and planned dossiers never appear under a stub. The data is
    `members` on each stub in `/api/stubs` (a member placed by its PR carries `pr: {number, url, draft}`);
  - `/repo/<repo>/<ID>`: not started or done shows the full dossier with its
    answered questions; in progress, or with any run updates (not done), shows
    the **run view**. Both headers carry **Start** (ready, every `blocked_by`
    done; else "blocked by ..."), **Resume** (runner stopped or failed, not
    done) and **Stop** (running or waiting) with the two-step confirm.
    `/repo/<repo>/<ID>/dossier` forces the dossier. The run view has three
    views of one run (tabs; **Timeline** opens by default):
    - **Timeline** (default): a **Now** panel (**Waiting on you** first, with
      the answer controls, then the phase, time in it, the newest note and the
      runner state), then the run grouped by phase, newest phase first. It
      shows only what a person wants to read: the agent's own notes (markdown,
      rendered: bullets and tables), its questions with their threads and
      answer controls, one line per spawned agent with its status chip and
      duration, a pull request opened or merged, and a stage that failed or a
      run that stopped or finished. No commands, gates or suite lines, build-
      log copies, checkpoint text, or runner bookkeeping such as "waiting on
      Q-1" (the question itself is shown). With nothing to show it says "No
      updates yet";
    - **Build log**: the dossier's `## Build log` lines. A `planned` dossier
      whose updates file has lines labels the timeline "Planning";
  - `/repo/<repo>/stub/<branch>`: header (cut, state, step, PR + CI,
    implemented dossiers as cards) with the same split: **Timeline**
    (Now panel and the filtered updates and questions grouped by the `## Step
    N` headings of the record file `stub-*.md`, under key `<repo>.<branch with
    / as ->`) and **Record** (each `##`/`###` heading of the record file as an entry,
    dated by `(YYYY-MM-DD)` in it else by position).
  - An id is unique only within a repo: dossiers are picked per main checkout,
    and every lookup (runs, questions, stubs) is scoped by repo.
- **Run controls** (POST, same Host/Origin checks; the button turns into
  "Confirm ..." first, never a browser dialog). The command's one-line output
  or error is shown on the card, with a link to the runner log:
  - `POST /api/runs/<repo>/<ID>/start`: status `ready` and every id in
    `blocked_by` is `done` (else "blocked by W-..."); runs
    `python3 <plugin root>/scripts/run_dossier.py <ID> --root <main checkout>`;
  - `POST .../resume`: not done, runner `stopped` or `failed`; same command
    with `--root` = the `root` recorded in `<key>.runner.json`;
  - `POST .../stop`: runner running or waiting; `run_dossier.py stop <ID>
    --root <root>`;
  - `GET /api/runs/<repo>/<ID>/log`: the last 200 lines of `<key>.runner.log`.
- **Live updates:** `GET /api/events` is a Server-Sent Events stream that
  watches the questions dir and `$ASD_RUNS_DIR` and sends
  `event: changed` with `{"what": [...]}` (`questions`, `runs`, `stubs`,
  `scan`) on a change and after each background rescan. The page re-fetches
  only what changed and patches the DOM, so scroll, open expanders and typed
  text stay; a 60 s poll runs only while the stream is down.
- **Slack progress thread** (server side, from the updates store; off with
  `ASD_RUN_SLACK=0`): the first `runner` start line of a run opens one message in the repo's channel
  message "▶ <repo> · <ID> — <title>"; each stage-done, waiting, answered,
  failed and done line becomes a reply in that thread with a link to the run
  view; `auto` lines never post. The thread ts and the lines already seen are
  kept in `$ASD_RUNS_DIR/<key>.slack.json`; a restart posts no backlog.
  The thread opener carries a **Status** button for that run.
- **Status on demand** (`runstatus.ts`): `status` in a repo channel lists
  that repo's running, waiting and paused dossiers; in a run thread, that
  run; in the DM, every running dossier; `status W-128` names one. The reply
  goes in a thread under the asking message. Per run: state, phase, account,
  age; sub-agents of the current stage (running, finished, finished with a
  gap or contract change); a wait for agent slots; last activity (⚠ quiet
  after 20 min) and context size; the agent's last human note; open
  questions. A **↻ Refresh** button rewrites the message in place with the
  same scope. No Slack app change is needed: the message and interactivity
  events are the ones questions already use.
- **The DM agent** (`dmagent.ts`, on unless `ASD_DM_AGENT=0`): a top-level
  DM starts a `claude -p` session (`ASD_DM_AGENT_MODEL`, default `opus`) on
  the account the next stage would use, with `references/dm-agent.md` as its
  appended prompt, as capable as a manual Claude Code session: it can edit,
  commit, push and open PRs (never merge, force-push or touch secrets, per
  its prompt). No tool allowlist: it runs in Claude Code's `auto` permission
  mode (`--permission-mode auto`, override `ASD_DM_AGENT_PERMISSION_MODE`),
  where a classifier approves or blocks each action. **Hard block:** both
  the DM agent and the dashboard chat (one `askAgent`) run with
  `ASD_AGENT_SURFACE=dm|chat` and a `--settings` PreToolUse hook
  (`shared/claude/hard-block.ts`) that refuses merging a PR (`gh pr merge`,
  `gh api` merge calls, a push to production, development, main or master),
  force and mirror pushes, and secret paths (`.runtime.env`, `.env`,
  `deploy/secrets`, keys, `~/.ssh`, `~/.aws`, gh and Claude credentials, the
  keychain); the owner does those steps. `ASD_HARD_BLOCK=1` enables the same
  for any session; runner sessions are not affected. Details and the exact
  lists: `references/dm-agent.md` ("The hard block"). Working directory: the
  main checkout of the repo the message names (its directory name, the
  longest match), else the plugin root; stored with the session, because a
  resume must start from the same cwd. The repos' main checkouts and
  `~/.agentic` are added dirs. **Owner only:** a message acts only when its
  Slack user id equals `ASD_SLACK_USER`; bots, other users, messages with no
  user, edits and every other subtype are ignored and logged
  (`slack ignored: <why>`), and with no owner configured nothing starts the
  agent (checked in `interpretEnvelope` and again before `askAgent`). A reply
  in that message's thread resumes the same session (`--resume`); turns in
  one thread run one at a time, different threads run concurrently.
  **Progress:** the run streams (`--output-format stream-json --verbose`);
  the "_Looking into it…_" reply is updated at most every 20 s with the
  elapsed time, the turn count and the last tool, then replaced by the final
  answer. Timeout `ASD_DM_AGENT_TIMEOUT_MS` (60 min): the turn is killed,
  the reply says so, and the session is kept, so a reply in the thread
  resumes it. Sessions per thread: `~/.agentic/dm-agent.json`
  (`ASD_DM_AGENT_FILE`). The prompt references the docs rather than
  restating them; a stub's progress comes from the MCP tool `stub_detail`.
- **The dashboard chat** (`pagechat.ts`, the page `GET /chat`, the header's "Ask the
  agent"): the same agent as the DM, with the dashboard as its channel. A new
  conversation is a new session, like a top-level DM; a message in a
  conversation resumes its session, like a thread reply, and its turns run one
  at a time. The pending "The agent is answering…" line is replaced by the
  rendered answer; the page follows over the event stream (`chat`).
  Cmd/Ctrl+Enter sends. One file per conversation in `~/.agentic/chat/<id>.json`
  (`ASD_CHAT_DIR`); its session sits in the DM agent's store under
  `page:<id>`. API: `GET /api/chat` (`{enabled, chats}`), `GET /api/chat/<id>`
  (messages with rendered `html`), `POST /api/chat {text, id?}` → `{ok, id}`
  (503 when `ASD_DM_AGENT=0`, 404 for an unknown conversation).
- **Other API:** `GET /api/runs`, `/api/stubs`, `/api/questions`,
  `/api/timeline/<repo>/<ID>` (entries, `groups`, `now`, `log`), `/api/dossier/<repo>/<ID>`,
  `/api/stub?repo=&branch=`, and `GET /dossier/<repo>/<ID>` (read-only,
  escaped HTML).
- **Env overrides:** `ASD_RUNS_ROOTS`, `ASD_CLAUDE_PROJECTS`,
  `ASD_RUNS_NO_GH=1`, `ASD_STUBS_NO_GIT=1`, `ASD_RUNS_DIR`,
  `ASD_OPEN_WORK_DIR`, `ASD_RUNNER_BIN` (replaces the runner script path).
### Event-loop watchdog

`shared/questions/lagwatch.ts` and `lagworker.ts`. The main thread beats to a
Worker every second; the Worker keeps its own clock and SIGKILLs the server
(launchd's KeepAlive starts a fresh one) when the main thread has **stopped**,
not when it is merely slow:

- **Hard limit:** no beat for 300 s (`ASD_LAG_LIMIT_MS`). A thread that is slow
  but still beats between its stalls (a saturated machine, a long scan) is only
  logged (`event loop was blocked for N s`), never killed.
- **Startup grace:** no kill during the first 300 s after start
  (`ASD_LAG_GRACE_MS`, 0 turns it off). The first rescan is the heaviest work,
  and killing it only restarted it (the 2026-11-26 crash loop).
- `lagVerdict(lastBeat, now, limitMs, startedAt, graceMs)` is the pure decision.
  `ASD_LAG_WATCH=0` turns the watchdog off.
- The reason it exists is unchanged (2026-11-12, a feedback loop left the server
  permanently unresponsive): a server silent for the hard limit is killed.
- The main thread stays short on purpose: the runs and stubs rescans run on the
  scan worker (`scanpool.ts`), the pid liveness reads are cached for 3 s, the
  question-to-run linking is indexed by dossier id (not a scan of every run per
  question), and the chat list is read async.
- The question list does not re-read the folder (about 1300 files) on each call:
  the **open-question index** `<questions dir>/open-index.json`,
  `{ "v": 1, "open": [ids], "closed": [ids] }`, tells the server which questions
  are open. A list call does one folder listing, one stat of the index and a read
  of the open questions only (`readOpenAsync`); answered questions are kept in
  memory without a stat (the first answer is final) and read once, lazily, by the
  views that need them (`readAllAsync`: history, a run's Q&A, linkQuestions).
  Writers update the index under `open-index.lock` (create-exclusive, stale after
  10 s; temp file plus rename): `appendOwner` in `store.ts`, and `ask_owner.py`
  (`ask`, `accept`) and `auto_work.py` (pause question, close) in their own
  processes through `index_note`. The index is a hint, never the truth: the
  folder listing is. An id the index does not list (a writer that bypassed it, a
  file written by hand) is read and classified at once; a missing or corrupt
  index is rebuilt from a full read; a background sweep every 60 s re-reads every
  answered question (a line added after the answer, a wrong entry). A missed
  note therefore never hides an open question. The runs MCP server writes
  nothing: it goes through the HTTP API.
- The small JSON reads on request paths (accounts, delivery flows, the auto-work
  switch and state) are async and cached by file size and mtime
  (`readJsonAsync`); an unreadable file reads as the defaults and is never
  overwritten. The earlier idea of keeping a question list for a fixed time
  (`ASD_QUESTION_LIST_KEEP_MS`) was dropped; nothing keeps a list by time.

