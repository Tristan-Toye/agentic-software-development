# agentic-software-development — a contract-first build pipeline

Four commands, four agents, two file kinds.

```
/plan  <description>   →  a buildable dossier (a PR, when dossiers are committed)
/work-on <ID>          →  a PR, and the ADRs the build earned
/overview-dossiers     →  what is going on
/deferred              →  what the run noticed and did not tackle
/fix-deferred          →  fix those in one stacked PR, or seed a dossier
/pattern-sweep         →  bad habits that are spreading, as /plan proposals (interactive only)
/quick-fix             →  one small bug, one commit on its owning PR or one PR, no dossier (/plan's first gate; UI fixes need Playwright proofs)
/research <question>   →  a decision document: known, researched, options, recommendation (interactive only)
```

## The idea

The orchestrator writes the **contract** first: the signatures and the
documentation comments, with no bodies. That one artifact is what lets three
kinds of agent work at the same time without seeing each other's output:

```
                 ┌─────────────────────────────────────────────┐
                 │  ORCHESTRATOR (the session, strongest model)│
                 │  contract · git · merges · test runs ·      │
                 │  arbitration · Jira · Tempo · ADRs · PR     │
                 └─────────────────────────────────────────────┘
                                     │
              ┌──────────────────────┼──────────────────────┐
              │                      │                      │
     unit-test-author      integration-test-author      implementer × N
     reads the staging     reads the dossier            own worktree
     area + tests only     sees stubs, never a body     never sees a test
              │                      │                      │
              └──────────── merge into the base ────────────┘
                                     │
              stub red-run · run the tests · arbitrate failures
                        (the contract is the referee)
                 scan flake risk; repeat affected tests when needed
                                     │
        measured facts that need an answer (fact_gate.py) · scope shards
                                     │
              ┌──────────────────────┼──────────────────────┐
   reviewer:style · reviewer:architecture · reviewer:performance · reviewer:correctness
                  (+ reviewer:security when the change reaches a security category,
                     reviewer:tests when the new tests carry flake risk,
                     reviewer:ux when the change touches GUI paths)
              └────── all concurrently, once per scope shard ───────┘
                                     │
                        extract ADRs · open the PR
```

**Blindness is structural, never a promise.** `unit-test-author` reads and
writes inside a permission map that denies everything outside the staging
area and the test families, so it cannot open an implementation even if it
wanted to — the tool call is refused. Its payload plus that map are its
entire world. `integration-test-author` finds only stubs on the
base branch. Each `implementer` works in a worktree forked before any test
exists. Nobody is asked to resist temptation.

**The contract is the referee.** When a test and an implementation disagree,
the documentation comment decides which one is wrong — and if it is ambiguous
enough to justify both readings, the *orchestrator* was wrong and fixes the
contract. The rule is mechanical, so a failing test cannot be resolved by
whichever side is easier to change.

## Setting up on a new host

One command takes a fresh macOS or Linux machine from a clone to a working
plugin, dashboard and runner. Nothing here needs a file from another machine.
`~/.agentic/` (run history, questions) starts empty and fills itself.

```sh
git clone <this repository> && cd agentic-software-development
python3 scripts/setup_host.py --repo <main checkout of a target repository>
python3 scripts/setup_host.py doctor --repo <the same path>
```

The command is safe to repeat: each step first checks, and a step that is
already done prints `ok` and changes nothing. `doctor` runs only the checks,
writes nothing, and exits 1 when a step is missing. `--only <step>` runs one
step. `--repo` repeats for several target repositories.

### What you do yourself, before the command

The setup never starts a login and never calls `sudo`. These three are yours:

| You do | Why |
|---|---|
| Install Claude Code and log in once (`claude`) | everything; the runner starts `claude -p` for each stage |
| Install `git`, `curl`, `python3` (3.11 or later) and the GitHub CLI `gh` | the setup names each one that is absent and stops |
| `gh auth login` | branches, pull requests, CI results |

On macOS the setup installs bun with Homebrew, so Homebrew must be there.

### What the command does

| Step | Does | `doctor` says `missing` when |
|---|---|---|
| `tools` | Installs `bun`: on macOS `brew install oven-sh/bun/bun`; on Linux the release pinned in `config/host-tools.json`, downloaded over HTTPS, its sha256 compared with the pinned one before it is unpacked, placed under `~/.local/share/asd/tools/bun/<version>/` and linked as `~/.local/bin/bun`. Installs the `gh` extension `stack`. No remote script is piped into a shell. | a tool is absent, `gh` is not logged in, or the extension is absent |
| `plugin` | `claude plugin marketplace add <source>` and `claude plugin install agentic-software-development@agentic-software-development --scope user`. The source is the GitHub repository of the clone's `origin`; `--marketplace` gives another one (a path or a git URL). | the marketplace is absent, or no enabled install reaches each `--repo`: an install at user scope does, an install for another project does not |
| `rules` | Copies `config/claude/CLAUDE.md` (the global rules: pull first, look up library documentation, use the language server, the sub-agent model policy) to `~/.claude/CLAUDE.md`. An existing file is never changed. | `~/.claude/CLAUDE.md` is absent |
| `dashboard` | Installs the service that keeps `shared/questions/server.ts` running: on macOS the LaunchAgent `dev.tristan.asd-questions`, on Linux the systemd user unit `asd-questions.service`. `--slack-user <Slack member id>` is optional. | the service file is absent, or nothing answers on port 7317 |
| `repos` | Adds each `--repo` to `~/.agentic/active-repos.json`. | a `--repo` is not in the file |
| `accounts` | Writes `~/.agentic/accounts.json` with the one login `main` when the file is absent. | the file is absent |
| `telemetry` | With `--otel` only: the service that keeps `scripts/otel_receiver.py` running (LaunchAgent `dev.tristan.asd-otel` or systemd user unit `asd-otel.service`, port 4318). | with `--otel`: the service file is absent or the port is silent |

The global rules file ends with `@RTK.md`. `rtk` and its `RTK.md` are not
installed here: a target repository that uses `rtk` installs it (for NightWatch
its setup step `claude` does). Without `RTK.md` the line does nothing.

The manifest sets no version: the commit is the version, so every merge into
`production` is an update, and `claude plugin update` takes it. The install
brings the commands, the agents, the skills, the hooks (`hooks/hooks.json`) and
the two MCP servers (`nav` and `runs`, both started with `bun`). Start a new
Claude Code session afterwards. No `npm install`, no `pip install`, no build
step.

A target repository can need more (a VM, docker, its own tools). That is the
target's setup, not this one: for NightWatch it is the section "Setting up a
development host" of that repository's `README.md`, also one command with a
`doctor` mode. Run that one first when the target installs `gh` or `bun` itself.

### The dashboard

It is one bun process. It listens on `http://127.0.0.1:7317`
(`ASD_QUESTIONS_PORT` changes the port) and keeps its state under `~/.agentic/`.

| | macOS | Linux |
|---|---|---|
| Status | `launchctl print gui/$(id -u)/dev.tristan.asd-questions` | `systemctl --user status asd-questions.service` |
| Log | `~/Library/Logs/asd-questions.log` | `journalctl --user -u asd-questions.service` |
| Remove | `bash scripts/install_questions_agent.sh --uninstall` | the same command |

On Linux a user unit stops when you log out unless lingering is on. To keep the
dashboard running on a machine nobody is logged in to, run
`sudo loginctl enable-linger $USER` once yourself; the setup never does.

Slack is optional. Without the two macOS keychain items `asd-slack-bot` and
`asd-slack-app` the log says `slack disabled` and the dashboard works as
before. On Linux three things are absent today: Slack (the tokens are read
from the macOS keychain), desktop notifications (`osascript`) and keep-awake
(`caffeinate`). Nothing else depends on them.

### More than one Claude login

One login needs nothing more: the runner uses `~/.claude`. For a second login
that the runner switches to at a usage limit:

```sh
bash scripts/setup_claude_account.sh <name>     # makes ~/.claude-<name>, shares settings, plugins and hooks by symlink
CLAUDE_CONFIG_DIR=~/.claude-<name> claude       # then /login in that session
bash scripts/setup_claude_account.sh --list
```

### Optional parts

- **Per-repository files.** None is required. A target repository can carry
  `.agentic/stack-repair.json`, `.agentic/stub-preflight.json`,
  `.agentic/stubs.json`, `.agentic/reclaim.sh` and `.agentic/ci-recover.json`;
  the table under "Reference" says what each one does.
- **Automatic work** is off by default: `python3 scripts/auto_work.py --status --root <repo>`.

### Check that it works

`python3 scripts/setup_host.py doctor --repo <path>` must exit 0. For the parts
it does not cover:

```sh
python3 scripts/check_docs.py                        # the manifest and the flow documents
python3 scripts/check_command_lines.py               # the script command lines in the texts
python3 scripts/run_dossier.py --selftest            # the runner
bun --no-install shared/test/mcp.test.ts             # the MCP server under bun
```

Then, in a Claude Code session inside a target repository, `/overview-dossiers`
must answer, and the tools named `mcp__plugin_agentic-software-development_nav__*`
must be listed.

### Moving bun to a new version

Change `version` and both `sha256` values in `config/host-tools.json` from the
release's `SHASUMS256.txt`. The setup refuses an archive whose sum differs.

## The commands

| Command | Does | Spawns |
|---|---|---|
| **`/plan <anything>`** | A Jira key, a stack trace, a paragraph of intent → an investigated dossier: the problem with anchored evidence, the approach, the contract, disjoint work packages, falsifiable criteria. Writes `status: ready`. In a repo that commits `.discovery/`, it works in a `plan/<KEY>` worktree and ends with a PR. | 1 (`reviewer`, `LENS: plan`) |
| **`/work-on <ID>`** | Materialises the contract as real code, fans out blind and concurrent, merges, arbitrates every test failure, investigates flake risk with focused repetitions when needed, reviews every shard of the change with a `defects` pass and the whole change with `reuse` and `journey` passes, concurrently (four passes per shard with `review.depth: deep`; one more reviewer when the new tests carry flake risk), holds the pull request on every measured fact that has no answer, extracts the ADRs, opens the PR, removes the worktree. Resumable at every phase. | 3 + N, then 1 per shard and up to 5 over the whole change |
| **`/stub [branch]`** | The weekly integration: opens the release stub's PR into `development`, waits out CI, runs the one full stack suite in the VM and posts its `local-stack` receipt, audits every dossier on the stub against its own criteria, then attributes any failure to a dossier and fixes it through the implementer/reviewer flow, round after round until the full stack run is green. Merging the stub PR stays the user's, unless they turn on `land_stub.py` for the repository: a script, never an agent, then merges it when every check holds. | fix rounds: 1 implementer + 1 (`reviewer`) each |
| **`/owner [priority\|normal] [IDs \| batch <name>]`** | Interactive only. One session owns those dossiers: it answers the runners' owner questions with the recommended option, escalates what is yours, reviews each finished feature as a whole (code and screenshots, parallel read-only sub-agents on pinned SHAs), sends rulings files back and keeps a hand-off file. Two modes, switched by typing one word, no restart: **priority** (`priority owner`: watches continuously, names interim upstream heads, reviews early, side-branch fixes, integration prep) and **normal** (`owner`). The mode is kept in `~/.agentic/owner/`; it is not the run scheduling priority (`run_dossier.py priority`), which changes only when you ask. Never merges. Playbook: `references/owner-agent.md`. | read-only reviewers |
| **`/overview-dossiers`** | Status of every dossier from front matter alone, plus the pipeline health signals worth acting on. Read-only toward pipeline state; also renders `.discovery/analysis/open-work.html`, a self-contained page the pipeline dashboard embeds and refreshes; `--worktrees` overlays the live copies from sibling worktrees when `.discovery/` is committed. | 0 |
| **`/deferred`** | The deferred-issues report for a finished change: every product-code issue the session knew about and did not tackle, with an ID, evidence and a proposed fix. Recall, not audit; `/plan D-n` seeds a dossier from a line. | 0 |
| **`/fix-deferred <ID>`** | Fixes a finished dossier's deferred issues in one stacked PR: direct, test-first fixes through the implementer and reviewer flow for items that stay inside one package and carry no contract change, a `/plan <ID> D-n` seed for every item that deserves its own dossier. Started from the dashboard's "Fix all deferred" button or `work-on <ID> --command fix-deferred`. |
| **`/fix-pr-comments <PR \| ID> [--findings <path> …]`** | After a PR is open: fetches its unresolved review threads, fixes each kept one through the implementer and reviewer flow with one commit per thread, replies with the commit and resolves the thread. This is the way to send the findings of your own review of a finished run: `--findings` takes markdown files (per finding an id, a `path:line` or screen name, what is wrong, what is expected), fixes them per work package, has the review give a verdict on each and closes each in a report under `.discovery/reviews/<ID>/owner/`. On the runner: `run_dossier.py <ID> --command fix-pr-comments --findings <path>`. Never merges. | 1 implementer + 1 (`reviewer`) per round |
| **`/pattern-sweep [repo]`** | Interactive only (refuses in a runner or headless session). Sweeps one repository for bad habits agents copy (swallowed errors, `unwrap` in production paths, sleeps in tests, copied helpers, magic numbers, TODO clusters, duplicated config parsing, mixed error types, dead flags, long files, drift), counts occurrences, spread and recency, and prints a ranked list of proposed `/plan` items with evidence, fix shape and size. Never starts `/plan`. Records the run; the dashboard's repo page shows when it last ran (alarm when never or over 30 days). Skill: `skills/pattern-sweep/`. | 0 |
| **`/quick-fix <bug \| ticket \| evidence> [--base BR]`** | Every `/plan` runs its gate first (Phase 0): when the input passes, `/plan` writes a gate brief and stops, and `/quick-fix` makes the fix from it. Under the runner that is a run of its own (`RUNNER: QUICK-FIX`), and a fix that turns out not to be small goes back to a full `/plan` (`RUNNER: REPLAN`). Typed by hand it is interactive only. One small, well-understood bug, no dossier: refuses and points to `/plan` unless it fits one work package, changes no contract or migration, has no one-way decision and touches about 5 production files or fewer. Reproduces with a failing test first (cannot reproduce: stops, no speculative fix), roots the cause at `file:line`, fixes in its own worktree from where the bug shows (an open PR's head, `--base`, or the integration branch), lands as one commit on the open PR whose own change holds the cause (`quick_fix.py owner-pr`; a stacked PR when a live run builds it), else as its own PR once `quick_fix.py in-flight` finds no open PR stack or planned dossier on the same files that the fix collides with (when it does, the owner decides: into that work, or its own silo), proves it (`run_tests.py`, `run_gates.py`), one review round of two `reviewer` passes (`defects` and `reuse`), commits per `commits.subject`, opens the PR with cause, evidence and tests, comments on the ticket (the `require_issue` ask-or-create rule applies), removes the worktree. A UI fix (a changed path matches `proofs.gui.paths`, or the bug is seen in a browser) must carry Playwright before and after proofs at the bug's viewport and desktop, verified (`PROOF-VERIFY`) and passed by the `proof` lens; `quick_fix.py pr-gate` blocks the PR without them. Never merges. Leaves a record line (`quick-fix/<repo>.jsonl`, `GET /api/quick-fix/<repo>`). Skill: `skills/quick-fix/`. | 2-3 |
| **`/research <ticket \| file \| question> [--quick\|--deep]`** | Interactive only (refuses in a runner or headless session; never handed to the runner). Agrees a brief with the owner (question, constraints `C<n>`, sub-questions with a perspective and lanes: papers, vendors, web; depth and budget), sends one `source-reader` per sub-question x lane in parallel, runs a gap check between rounds, and writes `.discovery/research/R-<n>-<slug>/research.md`: what is known, what was researched, findings with a source and a confidence label each, every option (MADR style), an optional comparison and vendor matrix, the recommendation with a line per constraint, open questions and linked sources. Papers are read in full from legal open-access PDFs converted to Markdown. With a ticket, the accepted document is attached to it with a summary comment; `/plan <KEY>` finds it at intake. Format: `references/formats/research.md`. Skill: `skills/research/`. | 0 |

## The agents

| Agent | Tools | Why it exists |
|---|---|---|
| `implementer` | Read, Grep, Glob, Bash, Edit, Write | Fills bodies against the contract. Never changes a signature — returns `CONTRACT-CHANGE:` and stops. |
| `unit-test-author` | Read, Write, Edit — permission-scoped to `.agent-staging/` and the test families | A test written by someone who has seen the implementation re-derives the expected value the way the code does, and then it can never disagree with the code. |
| `integration-test-author` | Read, Grep, Glob, Write | A flow test needs intent, so it reads the dossier. It still cannot read a body. |
| `reviewer` | Read, Grep, Glob | One agent, told its work by `LENS`: `plan` (a dossier before code), a **pass** over product code, `tests` (test stability under load, only when due) and `proof`. A pass is one reviewer with a focus, the question sets `QUESTION_SETS` names: on each scope shard `defects` answers `correctness`, `performance` and `security` (only at a security trigger); over the whole change `reuse` answers `architecture` and `simplicity`, and each `journey` pass `journey` and `ux` (only with a GUI path), or one `whole` pass both on a one-shard change; `review.depth: deep` runs `defects`, `architecture`, `simplicity` and `surface` on each shard. Every pass gets the diff and the feature's brief, and returns only what meets the bar. A finding has one of three forms: `CR-n` (the fix keeps the contract and the behaviour), `DEFECT-n` (the code breaks a contract promise) and `OBJECTION-n` (the fix must move a contract member, a behaviour or a test). Shards hold at most 25 files and 1,500 added lines (`review_shards.py`), and a script counts the returns: a pass that did not finish holds the pull request. No write tools at all, so it cannot change what it reviews; every reply names the scope it did not reach. |

Three **support agents** (flash, size-gated) carry mechanical work off the
orchestrator's context. Each returns a guidance doc — pointers, verbatim
quotes, neutral flags — and never a verdict; the orchestrator investigates
every flag and keeps every judgement:

| Agent | Tools | Carries |
|---|---|---|
| `stub-materialiser` | Read, Grep, Glob, Bash, Write | The contract verbatim into compiling stubs, past four members. |
| `blast-radius-scout` | Read, Grep, Glob, Bash | The direct callers of the members one review shard changed, as a location list, for a shard of more than five files. The shard's file list is `review_shards.py`'s, never the scout's. |
| `document-drafter` | Read, Grep, Glob, Write | ADR and PR drafts from decisions already made, self-scrubbed. |
| `diagram-author` | Read, Grep, Glob, Bash (vr scripts), Write — scoped to `.discovery/visual-review/` | Names and groups the facts of a change into the three review views (L0, L1, L2) at the end of Phase 3, plus a draft of every new c1/c4 architecture diagram; marks what no stub proves `inferred`. |
| `scribe` | Read, Edit, Write — scoped to `.discovery/`, `docs/`, `.agent-staging/` | Prose edits to a dossier or a document from the facts and rulings it is handed. Never tests, docstrings or code. |
| `code-scout` | Read, Grep, Glob, the code-navigation tools | Lookup chains — where a symbol is, what calls it — answered as `path:line` rows, never file contents. |
| `source-reader` | Read, Grep, Glob, Write (notes under `.discovery/research/`), Bash (`research_tools.py` only), WebSearch, WebFetch | `/research`'s worker: one sub-question in one lane (papers, vendors, web), sources read in full, an evidence notes file of quoted claims with anchors, URLs and confidence. Sonnet. |

One **independent checker** runs on every build, with no size gate:

| Agent | Tools | Carries |
|---|---|---|
| `contract-reviewer` | Read, Glob | Its **own** promise checklist, derived from the materialised stubs alone. Every disagreement with the orchestrator's is a contract defect caught before the fan-out. |

One **referee** runs only in a session that a model other than the default
one drives. A fresh `/work-on`, and Phases 5 to 8 of a fresh `/plan`, are such
sessions by default (the build-model switch, `references/runner.md`):

| Agent | Tools | Carries |
|---|---|---|
| `referee` | Read, Grep, Glob, the code-navigation tools | The rulings of that session: one `VERDICT` line for each question, from the evidence it reads itself. It runs on the orchestrator's default model, named as an exact id. |

Two checks that were once agents are now the orchestrator's own passes: the
**coverage index** (one line per checklist line, assertions quoted) and the
**mutation check** (one mutant per checklist line on the primary surface).
Both were delegated in fewer than one build in five, and the orchestrator ran
them itself in every other — the spawn was the unused path, never the check.

### open-code-review, for the per-path review rules

`ocr` ([open-code-review](https://github.com/alibaba/open-code-review)) is an
**optional** dependency, used in delegation mode only: it resolves rules and
calls no model, so no LLM endpoint is configured for it.

| Step | Command | Who runs it |
|---|---|---|
| The per-path review checklists | `ocr delegate rule --format json` | the orchestrator, at Phase 7 |

It deliberately stops there. **The `reviewer` never runs `ocr`**, and the file
list of a review is never `ocr`'s: `review_shards.py` makes it, names every
file it left out, and the coverage count is held to it. The rules reach a
pass as the `RULES` payload field, already narrowed to its question sets by
the orchestrator, because `ocr` resolves one combined checklist per path and
every pass given the same checklist files the same CR.

**`RULES` ranks last**, below `ARBITRATIONS`, `CONTEXT_DOCS`,
`REPO_STANDARDS`, `PACKS` and `STANDARDS`. It knows the file's language and
nothing about the repo.

Without `ocr` installed the pipeline runs unchanged: `RULES: none` goes to
every pass.

```bash
npm install -g @alibaba-group/open-code-review   # needs v1.9.0+ for --format
```

## The files

```
.discovery/                      # local by default; a repo may commit it
└── dossiers/<ID>-<slug>.md      # front matter = machine state (/overview-dossiers
                                 #   reads only this). Body = problem,
                                 #   approach, contract, packages, criteria,
                                 #   build log. Kept after the build.
docs/adr/                        # committed — ships with the PR
├── index.md                     # ID | status | title — the only file a
│                                #   future agent scans. Derived; CI commits
│                                #   it on the target branch, branches never
└── NNNN-<slug>.md               # extracted by /work-on, selectively
```

**`.discovery/` has two modes**, decided by one check at the top of every
command: `scripts/validate_pipeline.py --mode`. Untracked (the default)
means local working state that never lands in a commit. Tracked means the
repository reviews its plans: `/plan` writes the dossier in its own
`plan/<KEY>` worktree and ends with a PR, `/work-on` keeps the live copy in
its base worktree and ships the build record inside the build PR, and the
main checkout's copy changes only when a PR merges. `references/formats/README.md`
§ "Two modes" holds the full table; the overview HTML, the PR draft and the
deferred ledger stay local in both.

ADRs are **extracted, not generated**. Zero is a correct outcome for a defect
fixed as specified. An ADR per dossier means a template got filled instead of a
decision getting recorded.

Rules that outgrow one repo **graduate**: `/work-on` Phase 8b asks whether a
ratified rule stops at this repo; a rule that does not becomes a plugin change
as its own work item, so the next repo starts with the lesson.

Both file kinds use **ASD-STE100** (Simplified Technical English) — one term per
concept, active voice, simple tenses, 25-word sentences. Prose an agent reads one
time and gets right.

## Layered standards

What binds the code comes in three layers, and each payload carries them in
its own field: the plugin **core** (`STANDARDS`:
`skills/standards/engineering-standards.md`, with the design principles and
the reviewer's question sets), the **technology packs** that the repository's manifests
and the change's paths select (`PACKS`: `skills/standards/packs/`), and the
**repository's own standards** that its profile names per role
(`REPO_STANDARDS`). A blind test author gets its slice as staged copies. On a
point where two layers disagree the repository wins; a core security or
isolation rule loosens only through an ADR or an arbitration. The pack format
and the full order: `skills/standards/packs/README.md`.

Instructions and facts stay apart. The standards say how to work, for any
repository. What is true about one repository (where things live, its routes,
limits, commands and local conventions) lives in that repository's
**knowledge** files, a directory the profile names, and reaches each role as
`REPO_KNOWLEDGE`: only the area files whose paths the change touches. Phase 8b
writes a build's repository lessons there and corrects the facts agents report
stale. The format: `references/formats/repo-knowledge.md`.

## The repository profile

A repository that differs from the defaults says so in **one** file, read by
every command, hook, script and the dashboard through `scripts/repo_profile.py`
(and `shared/profile.ts`, which runs it). The defaults are
`config/profile-defaults.json`, so a repository without a profile runs as
before. The file is either `<repo>/.agentic/profile.json` or, to keep the
repository free of pipeline files, `~/.agentic/profiles/<repo>.json`.

A SessionStart hook puts the profile in front of every main session, at
startup and after a compaction. A manual session and a runner session
therefore take the same steps. A step the profile turns off is recorded as
`skipped — disabled by repo profile (<key>)`; a profile that does not load
stops the command. The keys and an example are in
`references/formats/repo-profile.md`.

### Code navigation

The `code_*` tools read Rust, Python, C#, TypeScript and JavaScript (`.ts`
`.tsx` `.mts` `.cts` `.js` `.jsx` `.mjs` `.cjs`). TypeScript and JavaScript are
read by a built-in scanner; the doc comment of TypeScript is JSDoc (`/** */`).
`code_callers` asks `typescript-language-server` (on `PATH`; started in the
repository root, one server per call) for their call sites and uses: rows
`exact`. The attempt is bounded by a deadline (60 s) and a memory cap on the
server and its tsserver (6144 MB, `CODE_NAV_TSLS_MAX_MB`; rust-analyzer 4096
MB, `CODE_NAV_RA_MAX_MB`), and the processes are killed when the call ends.
The server searches only the TypeScript projects it loaded, so files without an
`exact` row are still searched by name, rows `inferred`. When the server is
absent, fails, times out or goes over the cap, `code_callers` says why and
answers by name search alone. `CODE_NAV_NO_TSLS=1` turns the server off.

Language server sessions are limited across every process on the machine: one
TypeScript session (`CODE_NAV_TSLS_SLOTS`) and two rust-analyzer sessions
(`CODE_NAV_RA_SLOTS`) at once. A call that gets no slot within 10 s
(`CODE_NAV_TSLS_SLOT_WAIT`, `CODE_NAV_RA_SLOT_WAIT`) says it is busy and
answers by name search. The whole-repo builds (`vr_extract`, `vr_refresh`) take
the same rust-analyzer slots but wait up to 600 s (`VR_RA_SLOT_WAIT`) and have
no memory cap unless `VR_RA_MAX_MB` sets one.

The profile splits the tools into two groups:

| Group | Tools | Key |
|---|---|---|
| Structural: they need no doc comments | `code_outline`, `code_find`, `code_callers`, `code_search`, `code_grep`, `code_replace`, `code_item` in `full`, `signature`, `members` and `api` mode | `nav.structural` (`true`) |
| Contract | `code_item` in `contract` and `doc` mode | `nav.contract`: `everywhere` (default), `surface`, `off` |

`surface` is for a repository with no doc comments: during a build, only the
members on the contract surface of the dossier carry one
(`scripts/contract_surface.py`). Outside the surface, a contract read returns
`no contract here: …; read the code`. When the build strips the docs, the
surface is empty and only the structural tools are left. `nav.enforce` does
the same for the read guard: `redirect` (default) sends a raw read of a
source file to the tools, `surface` only for a file on the contract surface
(to `code_item` mode `contract`), `off` never. `redirect` with `contract:
surface` guards every file the engine parses and names only the calls that need
no doc comment. `code_nav.py` applies the same
switches (exit 3), so the script fallback and the tools give the same answer.
One key changes the build itself: `contract_docs: strip_before_push`. The
contract's doc comments still exist during the build, for the blind agents and
for arbitration. `scripts/strip_contract_docs.py` removes them, and the
`promise:` citation comments the test authors added to the build's files (whole
line or after code, in TypeScript/JavaScript, Go, Java, Kotlin, C#, Rust, Python and Ruby),
before the first push, and the Bash guard, `gate_commit.py --push` and
`fix_deferred_pr.py` refuse a push that still carries them. The strip then checks the tree: a contract member whose doc block is still on disk is printed `LEFT` and the exit is 1, and `run_gates.py` auto mode reads the same check, so a stripped tree runs lint strict. After the strip,
the dossier's `## Contract` section is the contract. While the docs exist the
lint gates are deferred: they run on the stripped tree before the push, and in
CI.

**Proofs.** With `features.proofs` on, `/work-on` proves a change on the
repository's own local stack before the PR: it captures the GUI flows of the
criteria on the base (Phase 2) and on the green head (Phase 6), at desktop and
mobile widths, with a video for timing-dependent behaviour; it runs the
integration tests that own the criteria; a `proof` reviewer lens checks the
captures against the criteria and for customer data; and the proofs go to the
PR's `## Proofs` section and to the ticket (Phase 9). Every command is a
`proofs.*` profile key, run by `scripts/proof_run.py`, and the captures come
from a saved step list (`.discovery/proofs/<ID>/steps.json`) that the generic
Playwright driver `scripts/proof_driver.mjs` runs, so a batch branch can replay
them. The stages are in `references/work-on/phase-proofs.md`. The Bash guard
refuses every command `guardrails.blocked_commands` names, in every session.

The branches and the delivery method come from the profile too:
`scripts/branches.py` names the base and release branches, the batch (stub)
branch, the targets and how each flow is verified (`stack-suite`, `proofs`,
`ci`), and `scripts/worktree_cmd.py` makes every build worktree with the
repository's own command when it has one.


## The Claude Code surface

The pipeline runs under Claude Code, the only host. Claude Code loads the agent
and command files through the path fields in `.claude-plugin/plugin.json`. Those
files are edited directly; no build step writes them.

The manifest sets no `version`. Claude Code then takes the commit SHA as the
plugin's version, so every merge into `production` is an update for
`claude plugin update`, and no pull request edits a version line that the next
one conflicts with. `check_docs.py` fails a manifest that sets one, that lists
no card for a file in `sub-agents/`, or that lists a file that is gone.

| Claude Code loads | From |
|---|---|
| commands | `commands/` and `primary-agents/` (`/owner`, `/plan`, `/stub`, `/work-on`) |
| agents | `sub-agents/` (one file per agent, listed by file in the manifest) |
| skills | `skills/` |
| marketplace | `.claude-plugin/marketplace.json` — the repo hosts itself |

```
/plugin marketplace add <path or git URL of this repo>
/plugin install agentic-software-development@agentic-software-development
```

An agent card carries the front matter Claude Code reads (`name`,
`description`, `tools`, `model`, `effort`, `maxTurns`) and one more key,
`permission:`. Claude Code ignores `permission:`. It is the blindness data:
`check_permission_maps.py` validates it against the `tools:` list, and the
shared tests hold the plugin hooks' read boundary to it.

```yaml
tools: Write
model: haiku
effort: low
maxTurns: 40
permission:
  read:
    "*": deny
    "tests/*": allow
```

### What Claude Code cannot express

Claude Code grants or withholds a whole tool. Agent front matter has no
per-path and no per-command scope. The cards make that gap loud instead of
silent, and `check_permission_maps.py` holds them to it:

- A permission entry that denies `*` is a blindness boundary. The check
  **refuses** a `tools:` list that grants that tool. `unit-test-author` has no
  tool that reads outside its paths except the hook-confined `Read`.
- An agent that still needs the tool records the widening in the card's header
  comment (`#   Read — <reason>`, under "Runs wider than the permission map, on
  purpose") and states it in its closing paragraph, so nothing runs wider than
  its permission map without saying so. A widening with no reason is refused.
- A narrowing inside an otherwise-allowed tool — `implementer` denying
  `git push` — cannot survive. The card carries a comment that names the loss.
  Put a `Bash(git push *)` deny rule in the project `settings.json` when the
  repo needs that guarantee back.

Every agent ends with a paragraph that names its real tool list, so body prose
about permission maps cannot mislead the agent that reads it.
`check_permission_maps.py` fails when that paragraph and the `tools:` line
disagree.

### Runaway guards under Claude Code

A runaway agent stops two ways:

- **A turn cap per agent.** Each agent card sets Claude Code `maxTurns`.
  At the cap Claude Code stops the subagent and marks its output partial.
- **A repeat guard.** `hooks/hooks.json` runs `scripts/hooks/repeat_guard.py`
  before every tool call: the 4th identical call in a row in one session is
  denied with a reason the model reads, and any different call resets the
  count. `ASD_REPEAT_GUARD_LIMIT` sets the allowed run (default 3; 0 turns it
  off). The hook fails open — bad input or state allows the call.
- **A fixer guard.** `hooks/hooks.json` runs `scripts/hooks/fixer_guard.py`
  before every Bash call: a `typos --write-changes`, `taplo fmt` or `--fix`
  run that NAMES a path under `.discovery/` is denied (the `_typos.toml`
  exclusion guards traversal only, so a named record is corrupted anyway)
  unless it passes `--force-exclude`. `ASD_FIXER_GUARD=0` turns it off; it
  fails open.
- **No kill by process name.** `shared/claude/bash-rules.ts` denies `pkill`,
  `killall` and a `kill` whose PIDs come from `pgrep`, `pidof` or `ps | grep`
  (substitution, pipe, input redirection, `xargs`, or a variable set on the same
  line): such a kill
  also stops the identical process of another worktree. `kill <pid>`, `kill $!`,
  a search by parent (`-P <pid>`), a PID file
  (`-F`), signal 0 and a lone `pgrep` pass. It applies
  to every agent, the main session included, in a repository that holds
  `.discovery/` (or a linked worktree of one). `ASD_BASH_RULES=0` turns it off.
- **A Bash guard.** `hooks/hooks.json` runs `scripts/hooks/bash_guard.py`
  before every Bash call, in a repository that holds `.discovery/` only, and
  denies four shapes the learned rules name: a
  verdict tool (`cargo test`, `pytest`, `bun test`, the plugin's gates) piped
  through `head`/`tail`/`grep` (LRN-0112); `git checkout --`/`restore`/`clean -f`
  over a path with uncommitted work (LRN-0022); a `>` redirect onto an existing
  secret-named file such as `.env` or `*.pem` (LRN-0044); a `git checkout`/`switch`
  without `-C` when the repo has several checkouts (LRN-0165). Each refusal
  names the form that passes. One shape is not refused: a verdict pipe in the
  plain form `VERDICT | FILTER`. The hook changes that command (`updatedInput`,
  with no permission decision, so the permission rules still judge it): the
  verdict's whole output goes to a temporary file, the filter reads that file,
  and the call ends with the verdict's own status and one line that names the
  file. `ASD_VERDICT_REWRITE=0` refuses that shape too. `ASD_BASH_GUARD=0`
  turns the guard off; it fails open.
- **A model guard.** `hooks/hooks.json` runs `scripts/hooks/model_guard.py`
  before Bash, Skill and spawn calls. The runner pins the model of the sessions
  it starts; a session started another way (a desktop client's thread, a
  terminal) takes the model that client has selected. In a `/plan`, `/work-on`,
  `/fix-deferred` or `/stub` session whose newest reply came from a forbidden
  model (Fable), the guard denies the pipeline's own calls: a plugin script, a
  plugin agent, the Skill call that starts one of those commands. The reason
  tells the session to stop and tells the owner to switch the model. Every
  other call passes, and so does every session that ran none of those
  commands. `scripts/model_policy.py` states the pinned model and the
  forbidden pattern once, for the runner, the spawn guard and this guard.
  `ASD_MODEL_GUARD=0` turns it off; it fails open.
- **A referee guard.** `hooks/hooks.json` runs
  `scripts/hooks/referee_guard.py` before Bash and `phase_checkpoint` calls.
  The orchestrator writes each decision to the build log as a line of a
  ruling kind (`ARBITRATION`, `GAP-RULING`, `PROVISIONAL-RULING` and the other
  kinds the script names). In a `/plan`, `/work-on`, `/fix-deferred` or
  `/stub` session whose newest reply came from a model other than the default
  one, such a line needs a verdict of the `referee` agent. The guard counts
  the `VERDICT` lines that the session's referee spawns returned against the
  ruling lines the session wrote, and the refusal tells the session how to
  ask. A session on the default model is never touched. `ASD_REFEREE=0` turns
  it off; it fails open.

- **A hard block for the owner's agent.** `hooks/hooks.json` runs
  `shared/claude/hard-block.ts` before file tools and Bash. It does nothing
  unless `ASD_AGENT_SURFACE` is `dm` or `chat` (set by the Slack DM agent and
  the dashboard chat, which also pass the same hook with `--settings`) or
  `ASD_HARD_BLOCK=1` (any session, e.g. `ASD_HARD_BLOCK=1 claude`). Then it
  refuses merging a PR, force and protected-branch pushes, and secret paths;
  see `references/dm-agent.md`. Runner sessions are unaffected. It fails
  open on input it cannot parse, and logs that.

- **A no-polling guard.** `hooks/hooks.json` runs `shared/claude/no-poll.ts`
  before Bash. In a sub-agent listed in `no_poll_agents` of
  `shared/context-guard.yaml` (default `implementer`, `stub-materialiser`;
  the plugin prefix is optional) it refuses `run_in_background`, a `sleep` in a
  `while`/`until`/`for` loop or a bare `sleep` above `no_poll_sleep_max`
  seconds (default 5), `watch`, `tail -f`, a trailing `&`, and a
  `while`/`until` loop that re-checks a process, file or log; the message
  points at one foreground call or the blocking `run_tests.py --wait`. Ordinary
  foreground commands and `timeout` wrappers pass; the orchestrator, the main
  session and other agents are never checked (the hook input has no `agent_id`
  there). `ASD_NO_POLL=0` turns it off. The rules live in `shared/no-poll.ts`. It fails open.

- **The `bash:` rules of the agent cards.** Claude Code cannot scope Bash in an
  agent file, so `hooks/hooks.json` runs `shared/claude/bash-rules.ts` before
  Bash. In a sub-agent listed in `bash_rules_agents` of
  `shared/context-guard.yaml` (default `implementer`, `stub-materialiser`) it
  reads the `permission: bash:` map of the agent's own card
  (`sub-agents/<agent>.md`) at call time and refuses a command the map denies:
  the longest matching pattern wins, a deny wins a tie, `*` is any run of
  characters. Compound commands are split (`&&`, `;`, `|`, newlines), and
  `$(...)`, backticks, subshells and `bash -c '...'` are looked into; env
  assignments, `command`/`env`/`time` wrappers, a path on the binary and git's
  `-C dir` / `-c k=v` options are stepped over. The message names the rule and
  the card and says the step belongs to the orchestrator. A card whose `bash:`
  map cannot be parsed refuses every Bash call of that agent; the main session,
  other agents and cards without a map are never checked. It does not see
  aliases, scripts that call git themselves or `eval "$var"`.
  `ASD_BASH_RULES=0` turns it off. The rules live in `shared/bash-rules.ts`.

### Spawns the auto mode classifier can judge

In auto mode Claude Code classifies the task a spawn delegates from the spawn
prompt alone; it never sees a file the prompt points at. A spawn
prompt of the form `PAYLOAD_FILE: <path>`, "read it whole; every field binds you" — hands
authority to content the classifier cannot see, and in the recorded Claude
Code runs (2026-10-05..10) about one such spawn in five was denied as
`[Auto-Mode Bypass]` or `[Data Exfiltration]`, while the identical prompt
passed on another try. So the payload is pasted:

- **The rule.** It closes every command that spawns
  (`primary-agents/plan.md`, `stub.md`): a one-line task statement, then
  the linted final's fields verbatim; files the payload names stay paths;
  staged files live under `<worktree>/.agent-staging/`, never a scratchpad;
  no secret in a prompt. Each agent says its payload arrives
  pasted. A spawn the classifier still denies goes to the user, never
  re-worded to get past it.
- **The check.** `hooks/hooks.json` runs `scripts/hooks/spawn_guard.py`
  before every `Agent` call to one of this plugin's agents and denies, with
  the fix as the reason, a pointer prompt (a payload file named and no
  `FIELD:` line of its own), a path in a Claude Code scratchpad, an
  unexpanded `@@TOKEN@@`, a `--no-verify` instruction, or a
  secret-shaped value. It never allows anything — what it lets through still
  goes to the classifier. Replayed over the 127 recorded spawns it refuses 20
  of the 22 the classifier denied; the other 2 were pasted payloads.
  `ASD_SPAWN_GUARD=0` turns it off; it fails open.
- **Your settings.** The classifier reads `autoMode.environment` from
  `~/.claude/settings.json` (never a plugin or project file). One line naming
  this plugin's spawns and the `.agent-staging/` payloads as the intended
  design gives it the context the prompt cannot.

## Trust report

`scripts/trust_report.py --root <repo>` measures how far the dossier PRs the agents built can be trusted once they merged. For every PR merged into a `stub/*` branch it counts (a) the stub fixes `/stub` attributed to the dossier (the `fix/<ID>-stub<date>-<round>` PRs, and attributions written in the stub's record), (b) reverts of its commits, plus later fix commits that removed the same lines within 14 days (a heuristic, labelled as one), and (c) bug-kind deferred items that say they were found after the merge. Each dossier gets a score and an ok, watch or FLAG; the output is Markdown per stub with totals and a trend, or JSON with `--json`. It only reads the checkout (`git log`, `gh pr list`).

Run it after each stub lands, once the stub PR is merged. Every run writes `~/.agentic/trust-report/<repo>.json`, and the repo page of the dashboard shows "Trust report: last run N days ago" with the flagged count, in alarm style when the last run is older than 14 days or there is none.

## Token spend

A `/work-on` orchestrator re-sends its whole context on every step, so what it
carries is what it costs. Each mechanism has one source of truth, run by bun,
and a thin Claude Code adapter:

| Mechanism | One source | Claude Code adapter |
|---|---|---|
| Config | `shared/context-guard.yaml`, loaded by `shared/config.ts` | `shared/claude/*.ts` (same file) |
| Read guard — a Bash lookup of a source or Markdown file (`sed -n 'A,Bp'`, `head`, `tail`, `cat`, a content `grep`; a pipe only into `head`, `tail`, `cut -c` or a grep filter; no other redirect; a variable only when the command sets it once, earlier, to a plain value) runs through the navigation engine in the same turn (`code_nav.py lines`, `outline`, `grep`); a whole read of a dossier or of a large file (never a phase file), a `Read` window, a content `Grep` and VM test runs that bypass `run_tests.py` are refused with the one call to use instead (`code_item` or `doc_section` with `@N-M`, `code_grep`) | `shared/read-guard.ts` | `shared/claude/pre-tool-use.ts`, PreToolUse `Read\|Grep\|Bash`, a deny or a changed command (`updatedInput`), for the `/work-on` main session; the changed command also for the plugin's sub-agents in such a session. The navigation trial adds the refusals of a whole or windowed source `Read` and a content `Grep` for the sub-agents of `nav_subagents` (`reviewer`, `code-scout`) when the profile key `nav.subagents` is `on`, or `trial` and the agent ID hashes to arm `nav` (the other half reads as before); the same refused call sent again passes once; `shared/claude/nav-trial.ts` holds it and `scripts/nav_trial_report.py` judges it |
| Checkpoints — the orchestrator closes a phase or a stage (a wave, a test or review round, an investigation) with `phase_checkpoint`; after 80 tool calls without one a result reminds it | `shared/checkpoint.ts` | the MCP tool records (the call is the record); `post-tool-use.ts` counts and reminds; `session-start.ts` (matcher `compact`) restores the task and the summaries from the transcript after a compaction, plus the spawns and workflow runs in flight since the last checkpoint (with their agent and run IDs) and the last 40 lines of the dossier's `## Build log` |
| Code tools — `code_outline`, `code_item`, `code_find`, `code_callers` (the call sites of a function: rust-analyzer for Rust and typescript-language-server for TypeScript and JavaScript, within a time limit and a memory cap, else, and for every other language, a name search whose rows are marked `inferred`; a member used without call parentheses lists every use in code, in every language: a C# property or event, a Rust field, variant, const or static, a Python `@property`, class attribute or module constant, a TypeScript or JavaScript property, getter or const; rust-analyzer references answer first, the name search matches `x.f`, `S { f, .. }`, `Enum::Variant`, `nameof(P)`, `{ p }` destructuring and the like; the declaration, comments and strings are never listed), `code_search` (keywords over item names and doc comments, never bodies), `code_grep` (text search: one row per match with the item or section that holds it), `code_item` mode `api` (the exported or public items of a file as signatures, no doc comments needed), `@N` and `@N-M` in place of a symbol or heading (the lines N to M, or the item or section that holds line N), `doc_section`, `ref_section` (a plugin reference by short name and heading), `code_replace`, so a read returns the item, not the file. The repository profile chooses which tools a repository gets (`nav.*`, see [Code navigation](#code-navigation)) | `shared/tools.ts`, wrapping `scripts/code_nav.py` | `shared/claude/mcp.ts`, a stdio MCP server registered by `.mcp.json`; tools are named `mcp__plugin_agentic-software-development_nav__<tool>` |
| Runs tools — `runs_overview`, `run_detail`, `stubs`, `questions`, `answer_question`, `message_run`, `run_control`, `merge` and more: the dashboard's state and buttons for any agent | the dashboard's HTTP API (`shared/questions/server.ts`) | `shared/claude/runs-mcp.ts`, registered by `.mcp.json` as `runs`; tools are named `mcp__plugin_agentic-software-development_runs__<tool>` |

The `shared/` modules need bun and no npm packages; the Claude hooks and the MCP
server are guarded, so a machine without bun runs the plugin as before. Every
hook fails open (exit 0, no output). Hook events — `refused`, `nudge`,
`recorded`, `restored` — are one line each in
`~/.local/share/agentic-software-development/claude/claude-hooks.log`.
Tests: `bun --no-install shared/test/<name>.test.ts` (shared modules, the hooks, the MCP server, the workflows).

**Owner questions.** A run that needs a ruling asks it through
`scripts/ask_owner.py`, goes on with what is not blocked, and waits in the
background only when nothing else can proceed. The owner answers on
`http://127.0.0.1:7317` or in a Slack DM thread; the local server
(`shared/questions/server.ts`) sends the notifications. `scripts/setup_host.py` installs it as a service
("Setting up on a new host"). The contract is
`references/owner-questions.md`. `scripts/run_dossier.py` runs a dossier headless, one process per stage, waits on those questions without spending tokens, and writes the run's updates; see `references/runner.md`.

**Claude Code only: two dynamic workflows** (`workflows/`, run through the
`Workflow` tool as `agentic-software-development:phase4-wave` and
`agentic-software-development:phase7-review`). `/work-on` still composes, lints
and lints every payload; it then calls the workflow once per wave or review
round, which spawns the agents, verifies each return with `verify_return.py`
through a cheap agent, and returns one compact object per agent, so the
orchestrator's context holds a result line and an excerpt instead of every full
report. `phase4-wave` also takes a Phase 5/6 correction round of two or more
agents, the Phase 7 fix round (`compose_payloads.py --crs` routes each change
request to the package that owns its location and writes the args), and the
Phase 8 ADR drafts; implementers that share a worktree run one after another.
A single-agent correction resumes the original agent with `SendMessage` to the
agent ID the build log holds.

What Claude Code cannot do:

- **Mask history.** Claude Code has no hook that rewrites the conversation
  history. Set `autoCompactWindow: 200000` in the project settings of the repo
  that runs dossiers instead.
- **Cut on a checkpoint.** The model cannot trigger compaction, so
  `phase_checkpoint` cannot drop earlier steps. The checkpoint is recorded, and
  compaction keeps it.

The read guard is tuned in `shared/context-guard.yaml`. `nav_rewrite: false` or
`ASD_NAV_REWRITE=0` turns the serving of Bash lookups off, and `nav_read_windows`
sets how many `Read` windows of one file pass before the first refusal.

**Plugin evals.** `evals/` holds three starter cases for `claude plugin eval`
(`/work-on` refuses an unready dossier, the spawn hook refuses a payload-file
pointer, the orchestrator calls `phase_checkpoint` at a phase boundary). They
call the model, so nothing runs them by default: `claude plugin eval . --scaffold
--trust-plugin --max-cost-usd 1`. `--scaffold` runs each case's `fixture.sh`,
which only writes a dossier into the empty workspace.

Every change, the evidence behind it, its hypothesis and its measured result
are in `ledger/token-spend.md`.

## Reference

| File | Holds |
|---|---|
| `references/formats/` | Both file formats, the evidence labels, the ASD-STE100 subset. Read `README.md` first. |
| `references/payloads/` | One spawn skeleton per agent, and the field rules that matter. Read `README.md` first. |
| `references/work-on/` | `/work-on`'s instructions, one file per phase. `primary-agents/work-on.md` holds what is true in every phase and points at each file; the orchestrator reads a phase file when the phase starts. |
| `references/time-logging.md` | The Tempo contract: one session per run, orchestrator only. |
| `skills/quick-fix/` | The `/quick-fix` skill: the gate, reproduce-first flow, UI proof rule and PR format of a dossier-less small fix. |
| `scripts/quick_fix.py` | `/quick-fix`'s helper: `owner-pr` (the open PR whose own change holds the cause line, and whether a live run builds it), `in-flight` (replays the fix on every open PR that changes the same files, each synced with the base in memory, and reads the planned dossiers on them: none, independent or entangled), `gui-check` (is it a UI fix), `pr-gate` (blocks a UI fix's PR without verified before and after proofs), `record` (appends `$ASD_AGENTIC_DIR` or `~/.agentic`, `quick-fix/<repo>.jsonl`; refuses a UI fix without attached proofs), `list`. `--selftest`. |
| `skills/pattern-sweep/` | The `/pattern-sweep` skill: the interactive bad-habit sweep and its recommendation format. |
| `scripts/owner_tools.py` | `/owner`'s tools: `mode` (show or set `priority owner` or `owner`), `track` (the owned dossiers or batch, the hand-off file), `status`, `answer` (posts to the dashboard's question API and writes the `OWNER-RULING:` line; a visual review needs `--user-approved`), `watch [--guard]` (one line per new question, reply, finished run or answered message; the guard restarts its own watcher), `send` (`run_dossier.py chat` with a long `ASD_CHAT_TIMEOUT`, retried while the session is busy), `mark on\|off` (run scheduling priority, separate from the mode). `--selftest` uses temp dirs and a fake API. |
| `scripts/pattern_sweep.py` | `/pattern-sweep`'s helper: `scan --root R` (read-only regex counts per language: patterns, spread, recent files, long files, copied blocks, as JSON), `record --root R --items N` (writes `$ASD_AGENTIC_DIR` or `~/.agentic`, `pattern-sweep/<repo>.json`: `last_run`, `items`, `summary`; the dashboard's repo page reads it through `GET /api/pattern-sweep/<repo>`). `--selftest` uses temp dirs only. |
| `skills/research/` | The `/research` skill: the brief, the reader rounds, the gap check, the document and the ticket attachment. |
| `scripts/research_tools.py` | `/research`'s helper: `papers` (Semantic Scholar, arXiv and OpenAlex search, merged), `pdf-url` (legal open-access PDF locations: arXiv, Semantic Scholar, OpenAlex, Unpaywall with `ASD_UNPAYWALL_EMAIL`, Europe PMC), `fetch` (checks the PDF header and a size cap), `convert` (PDF to Markdown with page markers: marker, docling, pymupdf4llm, pypdf or macOS PDFKit, the first installed), `setup [--quality]` (a research venv under `~/.agentic` with pymupdf4llm, plus marker), `init`, `find` (research by ticket or `related:`; `/plan` intake uses it), `check` (the format) and `links` (dead source URLs). Generic User-Agent; no personal data sent. `--selftest` runs against a fake API on localhost. |
| `skills/standards/` | The engineering standards. They bind generation and review symmetrically. |
| `scripts/validate_pipeline.py` | Front matter, section set, **path disjointness**, contract shape, criterion falsifiability, anchors, ASD-STE100, and two dossiers sharing one ID. `--pre-fanout` also refuses a contract-commit placeholder body in a file no package owns, refuses a checksum manifest line, mirror copy or byte-identity test of a file a package changes when no package owns it (also checked on `planned` and `ready` dossiers; `PIN-OK:` log line clears a false positive), and warns on an empty-placeholder contract constant whose doc names members; the file check reads every commit of the contract. It also measures the contract's files for a list of values written a second time and for a rule switched off (`fact_gate.py`'s two producers that need no body; a `FACT-RULED:` line answers an item). `--pr-gate` writes the size it measured to the build log (`SIZE: built <n> production lines (estimate <n>)`), a record that `plan_gates.py size` reads; no check reads a size against a number. `--mode` settles which of the two `.discovery/` modes a checkout is in; `--finalize-ids` renumbers the ADRs, LRNs and dossiers a concurrent branch landed first. `--env-script` and `--path-prepend` reach `run_tests.py` for a local run as well as a `--vm` run, so a tool they put on PATH resolves under `--throttle nice`. `--selftest` checks the checker. |
| `scripts/tracker.py` | The ticket system the profile names (`tracker.kind`). `linear`: the Linear GraphQL API — `check` (an auth probe), `get` (key, title, URL, state, description), `comment`, `attach` (a file upload; an image or a video is embedded in a comment, any other file is an attachment) and `create` (asks nothing; the caller gets the owner's yes first). The token comes from `tracker.token_file`, else the keychain item `asd-linear`, at call time, and never reaches output, the environment or a command line. `jira` and `none` exit 3: Jira stays with the Atlassian tools in the prose. `--selftest` runs against a fake API on localhost. |
| `scripts/claim_id.py` | Claims the next dossier (`--kind W`) or ADR (`--kind ADR`) number from the repository's central ID ledger: branch `asd/ids` on the remote, one line per claim, appended by a push without force, so a concurrent claim is rejected and retries with the next number. The next number is above the ledger and every number in any remote branch's tree (open plan PRs included). Never touches the working tree. `--peek` claims nothing. `--selftest` checks the claimer. |
| `scripts/plan_flow.py` | The `/plan` v9 checks: `pins` (version pins and limits per file, with their ADR, and the checksum manifests, mirror copies and byte-identity tests that cover each file), `register` (the `## Decisions` shape, the seven mandatory rows, the CONFIRM cap, a checked premise per CONFIRM row, no compatibility trigger while the product model says `launch: pre-launch`; `--card` lints the staged register before the CONFIRM card, `--ready` needs every ruling), `second-reader` (whether Phase 7 adds a second reviewer), `overlap` (dossiers and deferred items on the same files or concepts), `hashes` (per-member contract hashes for a partial contract re-review) and `refresh` (exit 3 when a contract target changed since `baseline_commit`; also run at `/work-on` Phase 0 on `flow: 2` dossiers). `--selftest` checks it. |
| `scripts/affected_literals.py` | Phase 2's sweep of pre-existing tests the contract breaks: `--dossier` lists every test that spells a literal the contract changes, with its owning package (`AFFECTED_TESTS:`); `factory-mocks --module PATH --member NAME` lists every spec that factory-mocks a module (`vi.mock`, `jest.mock` with a factory, `mock.patch` with a spec) without the new member, as `CENSUS:` rows; `importers --changed FILE ...` (or `--base REF`) is Phase 6's affected-test selection: every spec that imports a changed file, directly or through one re-export, with the reason per spec (`AFFECTED_SPECS:`). `--selftest` checks it. |
| `scripts/plan_mechanics.py` | The mechanical steps of `/plan` Phases 5, 6 and 8, one call each with a compact result: `check` (validator + register, `MECHANICAL-FAIL:` after the fourth failing round), `contract-open`, `contract-commit`, `review-payload` (splits the criteria: those an integration test or the stack owns go to `CRITERIA_NOT_FOR_STUBS`), `review-close`, `refresh`, `card`, `ready` and `publish` (needs `--yes`). `--selftest` checks it. |
| `scripts/auto_work.py` | Automatic work, per repository, off by default: from a stub's merge to the next stub's merge, the ready (and planned) dossiers are built, their deferred items fixed, the non-code PRs merged and the stub integrated and merged. A deterministic script driven from the dashboard; owner questions still wait for you. With `auto_work.mode: handoff` in the repository profile it instead pulls the frontier every tick, integrates and runs `/stub` per batch, never fixes deferred items or merges into the target, and stops at the stub's PR for you to merge. `--enable/--disable/--start-now/--resume/--selftest`. |
| `scripts/check_docs.py` | The flow documents' cross-references: section numbers and titles, command names, plugin paths, phase references. Catches the dangling pointer an agent would otherwise follow into nothing. `--selftest` checks the checker. |
| `scripts/check_command_lines.py` | Every script command line in the instruction texts, checked against the script's own `argparse` parser: the script, the subcommand, each flag and, for a whole command, the required arguments. `check_command_lines.allow` names what it cannot judge, each with a reason. Runs in CI. `--selftest` checks the checker. |
| `scripts/flow_coverage.py` | Which runtime entry points (Rust: `main`, axum routes, `run(.., shutdown)`, `register_*(&mut ToolRegistry)`, `serve_*_requests`) have no `docs/architecture/seq-*.json` diagram. `--repo R [--json]` (in a git work tree only tracked and untracked-not-ignored files are scanned, so a gitignored folder of cloned code is not counted), `--changed BASE` (exit 1 on an uncovered, non-exempt entry in changed files), `--selftest`. |
| `scripts/vr_data.py` | The data model, derived: replays the SQL migrations (tables, columns, primary and foreign keys, row-level-security flags) and scans the SQL string literals of product Rust code for which module reads and writes each table. `build --repo R [--name NAME] [--out-dir docs/architecture]` writes `data-model.json` (view `data`, Mermaid `erDiagram`) and the generated `table-ownership.md`; `check` exits 1 on drift and ends with `run: vr_data.py build ...` (the same arguments; `--hint CMD` replaces it); the repository name is `--name`, else the basename of the `origin` remote URL, else the tool refuses (the checkout folder name and HEAD are never used); `owners --max-crates N --max-modules M [--allow FILE]` exits 1 on a table with more writers than allowed (the single-owner gate); `--strict` fails on a DDL statement it could not read; `--selftest`. |
| `scripts/vr_process.py` | The process view, derived: every binary target (`cargo metadata`), the workspace crates it links (the resolve graph, no compile), the services it connects to (a signal table over the code the binary reaches, extendable in `process-view.config.json`) and the compose services that run it. `build` / `check` (drift) / `--selftest`; `--reach closure\|module\|all` (default `closure`: the module closure, then a name-based call graph from the binary's `fn main` over the fns of those files, so an edge appears only when the signal lies in a fn the binary reaches, in item-level code of a file it reaches, or in a `use` that reached code uses; edge notes say `reach: function`; no `fn main` falls back to `module`, edge `inferred`; `module` is the module closure alone; `all` is every file of the linked crates, `inferred`); `--name NAME` is `meta.repo` (default: the basename of the `origin` remote URL; never the folder name; with neither the tool refuses). The view records `meta.link_source` (`cargo` or `cargo-toml`); `check` with a different mode says "built with cargo, checked without" (or the reverse) and exits 2, not drift. Drift ends with `run: vr_process.py build ...` (`--hint CMD` replaces it). The call graph is by name, so two fns that share a name, a call through a trait object or a macro can still give a false edge; edges carry their evidence line. |
| `scripts/vr_state.py` | State machines, derived: lifecycle enums (`*Status`, `*State`, `*Phase`, `*Stage`) paired with SQL check constraints, and the transitions the SQL literals perform (`update .. set col = 'to' .. where col = 'from'`). Reports MISMATCH (enum and constraint disagree), UNGUARDED (a state set with no state condition) and columns set from a bound value (no edge is guessed). `build` writes `state-machines.json` (view `state`, Mermaid `stateDiagram`); `check`; `--name NAME` is the repository name in the title and `meta.repo` (default: the basename of the `origin` remote URL; never the folder name; with neither the tool refuses; also on `vr_data.py` and `vr_process.py`); every status write carries a `guard` (`in-statement`, `cte`, `helper-conjunct` (a helper fn or const adds a `status = '..'` conjunct to the statement), `locked-read` (a `select .. for update` of the column earlier in the same fn or in a helper it calls, depth 3, by name within the crate), `none`; summary line "status writes by guard") and `--guard-aware` lists as UNGUARDED only the writes with guard `none`; drift ends with `run: vr_state.py build ...` (`--hint CMD`); `--selftest`. |
| `scripts/type_coverage.py` | The sibling of `flow_coverage.py` for class diagrams: which public traits and heavy types (tier A, weight = impl blocks + public methods) appear in no `docs/architecture/c4-classes-*.json`. Report per crate, `--suggest` the nearest diagram, `--changed BASE` (exit 1 on a new undrawn tier-A type), `--ratchet` against the baseline in `docs/architecture/type-coverage.json` (`--write-baseline`), `--strict` (file-anchored matches only), `--backfill-evidence` (writes path-only `source` evidence into class nodes that name a type and carry none, from the type index and the prose anchors of the rendered `.md`, so `--strict` matches), `--hint CMD` (the `run:` line of a failing gate), `--selftest`. |
| `scripts/check_permission_maps.py` | Sub-agent permission maps: allow-list shape, read-to-edit symmetry, and pre-spawn `TEST_PATHS` validation against the host's boundary (`--host`) — the frontmatter tool list is read first, so a read path for a tool list with no `Read` is refused, an existing `TEST_PATHS` target for a `Write`-only author warns delete-first, and a tool list that disagrees with a map is a defect in the agent file; the size and one-path-per-flow gates for both test authors (`--expected-lines`, `--flows`). `--selftest` checks the checker. |
| `scripts/vr_preview_all.py` | The full diagram set (every stage-3 part, each content or `none — reason`) of a dossier already past stage 3, regenerated as a preview only under `.discovery/visual-review/<ID>/preview-all/`; no model, `review.json` untouched; the dashboard shows it as "All diagrams (preview)" with a comment box per part. `--selftest`. |
| `scripts/check_payload.py` | A spawn payload before it ships: field names per agent kind (missing and misnamed), absolute paths that exist, no unexpanded `${PLUGIN_ROOT}` or `@@TOKEN@@` template placeholder, no credential literal, a `TEST_COMMAND` verb that matches the script's shebang, a `DOSSIER` that is the run's live copy, no path handed to an agent whose tool list grants no `Read` — in a field or in prose (`--host claude`) — no read an agent cannot bound, an integration excerpt equal to the live dossier (`--live-dossier`), a warning on a whole-value checklist line with no assertion-form tag, and a warning on a numeric budget beside a `*budget*` spec. A Next.js `(group)` or `[param]` route path is one path, checked by its tail; `@/` specifiers are skipped; `.venv` and `venv` are never scanned. The SUPPORT closure is per symbol: it follows a type only through its own declaration, never an import or an unused export. `--selftest` checks the checker. |
| `scripts/check_harness_edit.py` | The row-4 boundary at Phase 6: exit 0 harness-only, exit 1 assertion-bearing — a hoisted expected value the assertion reads included — exit 2 unknown, ruled conservatively. `--selftest` checks the checker. |
| `scripts/safe_revert.py` | The only way the orchestrator reverts or deletes a path an agent may hold uncommitted: copies it outside the repository first, prints where, refuses a copy target inside the repository. `--selftest` checks the checker. |
| `scripts/dossier_edit.py` | A dossier write without a dossier read: append to `## Build log`, set or extend a front matter field, print one section with line numbers, `sync-contract` (rebuild `## Contract` from the files and check it member by member). `--selftest` checks the checker. |
| `scripts/prepare_wave.py` | One call per fan-out wave: every payload lint and boundary gate through the scripts that own them, only the defects printed, then the `PAYLOAD-LINT:` line. `--selftest` checks the checker. |
| `scripts/compose_payloads.py` | A spawn payload with every mechanical field filled from the dossier and the contract files (a `MODE: fix` implementer's TEST_COMMAND from the run's gates file; an implementer's `--test-command` wrapped in `run_tests.py --log` so it runs once), and every judgement field left as a `@@FILL_<FIELD>@@` placeholder the lint refuses. `--selftest` checks the checker. |
| `scripts/git_state.py` | A worktree's state in one bounded call: branch, HEAD, ahead/behind, status counts and paths, diff stat, in-progress merge. `--selftest` checks the checker. |
| `scripts/run_tests.py` | Runs a suite (optionally inside a Lima VM, whose runner it stops when the wrapper is interrupted or terminated) with the whole output in a log, and prints the summed counts and each failure, bounded; cargo, nextest, pytest, dotnet test and TAP parsers, plus a suite-aggregator parser (`<suite> PASS|FAIL (exit N)|SKIP: …` lines and an `N passed, N failed, N skipped` summary, as a repository's `run_all_tests.sh` prints) that pulls each failing suite's section out of the aggregator's full log, lists every SKIP, and names the slowest steps from its `.durations.tsv`. `--repeat N` supports targeted flake investigations: it names each test that failed in some runs but not all. Whole-suite repetitions are not mandatory. `--expect red|green` proves a named test fails before a fix and passes after it (a test that never ran is no proof). `--selftest` checks the checker. |
| `scripts/check_test_return.py` | A test author's files, checked alone before the wave is accepted: the lint, format and type gates that name the file, and one run of the file on the stubs (placeholder or assertion red is wanted; a load or set-up fault, or a pass, goes back to the author, at most twice). `--selftest` checks the checker. |
| `scripts/strength_gate_prep.py` | Phase 5's test-strength gate in one call: scope, promise coverage against the test authors' reports, weak-pattern flags and the stub red-run judged one test at a time. Each failed test's failure text is classed `stub`, `assert`, `setup` or `unknown` (`--stub-marker TEXT` names a repo's own placeholder); a `setup` test prints `RED-RUN-SETUP: <test> — <line>` and is a finding, because its red proves nothing about the stub. `--selftest` checks the checker. |
| `scripts/review_ledger.py` | The reviewers' memory, read from every dossier's `## Build log`: one record per change request, defect or objection with its pass, location, category and how it ended (resolved, demoted, overruled, proven, deferred), plus the bugs that escaped review (post-merge, CI, deferred bugs). `for-paths` prints the earlier rulings on a set of files for the Phase 7 context map; a record expires when its file is gone or mostly rewritten. `summary` gives the acted-on rate per pass and category. |
| `scripts/review_bench.py` | The replay benchmark for a change to the review: `build` freezes past dossiers at the commit the round-1 review saw, with what a good review should find (accepted and proven findings, escaped bugs) and should not refile (demoted and overruled ones); `score` matches a new review's findings against a case; `report` totals recall, refiles and escapes found per pass. |
| `scripts/stub_preflight.py` | The cheap checks and repairs before an expensive test run, in one call: migration numbers, the repository's generated files, the consumer census and the configured build commands. Per-repository steps come from `<root>/.agentic/stub-preflight.json` or `config/stub-preflight.json`. With `--repair` it renumbers and regenerates in the working tree; it never commits. `/stub` Step 3a runs it on the merged head; `/work-on` runs it after the contract commit and after the Phase 9 sync. Prints one `PREFLIGHT: <step> <state>` line per step. |
| `scripts/migration_numbers.py` | `check` finds numbered migrations that share a number, sit at or below the base's highest, or leave a hole. `repair` renumbers the files the base does not have, keeps their order, and rewrites the old file names in tracked text files (`--apply`). It refuses (exit 3) when two files that share a number touch the same SQL object. |
| `scripts/whole_value_census.py` | `--member PRODUCER` lists every whole-value assertion (`toEqual`, `toStrictEqual`, inline snapshot, `assert_eq!`, `assert x == ...`) in the test cases that spell a producer of a returned type the contract widens, one `CENSUS:` row per assertion and a `SAME-TEST` row for a test with several, so a correction names them all. `--selftest` checks it. |
| `scripts/mutation_run.py` | Phase 6's mutation runner: reads the orchestrator's mutant table (JSON: id, surface, checklist member, file, exact find/replace, member, optional specs), takes each row's specs from the importer graph (`affected_literals.py`) filtered to those naming the member, refuses a row whose listed specs do not import the file or whose find text is not unique, runs the baseline once (red = exit 2), applies one mutant at a time with a byte-exact revert and a clean-tree proof, and logs `MUTATION:` lines (`KILLED`, `SURVIVED at file:line`, `NO-IMPORTER`, `UNREACHED` under `--max`). `--selftest` checks it. |
| `scripts/consumer_census.py` | The files that still spell a name a change removed (a declaration deleted, an SQL column or table dropped or renamed), by one pass over the tree, with the owning work package or `UNOWNED`; and the test files that call a shared test helper the change touched (`RUN`). `--per-merge` takes each merge of a stub alone. Rows to read, not verdicts. |
| `scripts/flake_risk.py` | The lines in test files that make a test likely to flake under load — a sleep, a sub-second bound, a wall-clock read, threads or tasks, shared state, a fixed port or path, unseeded randomness. It skips the stable forms (a sleep under a deadline, a joined spawn, a lower bound, a unit-mutex lock). It reads the repo's `.flake-risk-exempt.md` for lines a review ruled harmless, each with its mechanism. Decides whether the Phase 7 `tests` lens is due, and gives it its scope. `--selftest` checks the checker. |
| `scripts/isolate_failures.py` | Runs before a suite failure is attributed to a dossier: reruns each failing spec file alone on the branch (green: `flake`), then alone on the base ref (red there too: `pre-existing`, with a `TICKET-SUGGESTED:` line); only red-on-branch, green-on-base is `attribute`. The baseline runs in a detached worktree (or `--base-root`) and is cached per base SHA, through `run_tests.py`. `--selftest` checks the checker. |
| `scripts/bisect_changes.py` | `conflicts` names the incoming changes behind a merge conflict, before you resolve it: for each conflicted file, the first-parent commits of the base that take part in it (the conflict types or the text of the conflict regions change at them), and your own commits that touch the file. It merges in memory with `git merge-tree` (probes bounded by `--max-probes`), so it never touches the index, the working tree or a ref and is safe while a merge is pending; `/resolve-merge` Step 2 runs it. `--selftest` checks the checker. |
| `scripts/flake_loop.py` | Repeats the tests in the files that carry a flake-risk marker (20 times; 5 for the stack tier), through `run_tests.py`, with the test process throttled instead of the machine loaded (`systemd-run` CPU quota on Linux, else `nice`; the probe runs inside the VM with `--vm`). Shuffles with a `{seed}` placeholder, prints `passed/total` per test and one `FLAKE-LOOP:` line (`--log` appends it to the Build log). No marker, no run. A test that fails once goes back to its author. A repeat that exits non-zero with no per-test line is a whole-run failure: it prints `RUN-FAILED` with its exit status and last lines, keeps its log, counts toward no test, and shows in `WHOLE-RUN-FAILURES: n of m` (exit 1: run again). `--selftest` checks the checker. Off unless the repo profile sets `tests.flake_loop: final_head`. |
| `scripts/review_signals.py` | The build's added lines a Phase 7 pass should look at: swallowed errors, dropped causes, calls with no timeout, unbounded retries, log lines an operator cannot act on or that name a secret, and the security categories (secrets, auth, CI, infra, dependencies, migrations, exec, SQL) the change reaches, after the repo's `.review-triggers.md`. Fills the `SIGNALS` of every pass (`compose_payloads.py --review-base`); a security category in a scope shard is what puts the `security` set in that shard's `defects` pass. `change_base` gives every producer the same start of the change (the newest `SYNC: merged` commit, so the target's merged files are not reviewed). `--selftest` checks the checker. |
| `scripts/review_context.py` | The context map every Phase 7 pass gets as `CONTEXT_MAP`: one file of pointers for the review scope (architecture diagrams, product-model sections, learned rules tagged for Phase 7, earlier review rulings, surviving mutants, review-packet facts, measured facts). Built once per sweep by `compose_payloads.py --review-base`, reused while the scope files are unchanged; a part that cannot run says `skipped` and never blocks. |
| `scripts/rf_observables.py` | Style observables of the functions a change touched: body length against the file's own median and p90, nesting depth, parameter count, branch count. For the `style` questions. A new function over the profile's `review.function_lines` (default 100), and one the change made longer past it, is a `gated` row: `fact_gate.py` holds it as `long-function`. Reads Rust, Python, C#, TypeScript and JavaScript with `code_nav.py`'s parsers. |
| `scripts/rf_contract_drift.py` | Each member of the dossier's `## Contract` against the same member in the code: identical, documentation drift, signature drift, missing. The comparison ignores what a formatter changes (line wraps, member separators, a leading `\|`) and the placeholder body of a stub. After the merge, `fact_gate.py` holds a member with signature drift and a missing member as `contract-drift`. `--amend` writes the code's signature of each such member into the dossier, keeps the contract's documentation and never writes a function body; it prints the `CONTRACT-AMEND:` line (`--log` appends it). `--selftest` checks the checker. |
| `scripts/rf_duplicates.py` | Blocks a change added that already exist elsewhere in the repository (normalised lines, no model), and, as a second group with its own `--max`, the repeated expressions and object literals it wrote (TypeScript, JavaScript, Python, Rust and C#). A rule restated inline instead of a call to its predicate is the reviewer's judgement. For the `architecture` and `simplicity` questions. A block of 8 or more lines the change wrote whole that another file holds is a `gated` row: `fact_gate.py` holds it as `new-clone`. |
| `scripts/rf_coverage.py` | The changed lines no test executed, read from the coverage file the last test run left (LCOV or Cobertura; `ASD_COVERAGE_FILE` names it). Never runs a test; with no file it says where it looked, and the context-map summary logs `coverage: no data found`. For the `correctness` questions. |
| `scripts/rf_lint.py` | Linter findings on the changed lines, grouped by question set (correctness, perf, complexity, style): ruff by default, clippy and `dotnet format` on request. |
| `scripts/rf_suppressions.py` | What a change added to silence a check: a lint or type suppression comment (with or without a reason), a type escape, a skipped test, a rule switched off or an ignore entry added in a tool's configuration. One that was there before is not reported. |
| `scripts/rf_value_sets.py` | A list of three or more values the change wrote that the repository already holds (an array beside a union type, a schema beside a database enum, a second package), and a route path or header name it wrote as a literal in two files. Compared as sets, no model. |
| `scripts/rf_cochange.py` | The files that usually changed together with a file of this change (history, up to 3,000 commits; a commit of more than 30 files is skipped) and are not in it: support at least 3, confidence at least 0.5. `--files` takes a planned change with no diff. A row is a reason to look, never a verdict: `fact_gate.py` does not hold it. |
| `scripts/rf_exports.py` | The new exports that no other file names (TypeScript, JavaScript, Python), and those whose name an in-flight sibling dossier's branch adds too. Reports nothing for an entry file, a barrel, a dynamic import target or what the dead-export configuration keeps. `fact_gate.py` holds them as `unused-export` and `sibling-name`. |
| `scripts/rf_twins.py` | A function the change wrote that the repository already has: the same body, or the same name in another file with most of the body. Finds the five-line helper that `rf_duplicates.py`'s 8-line window passes. |
| `scripts/rf_dependencies.py` | The dependencies a change added to a manifest, and each one that nothing in its package imports. |
| `scripts/rf_error_paths.py` | The `catch` handlers that drop the error they caught, in the TypeScript and JavaScript that a change wrote: the `failure/swallow` markers of `review_signals.py`, one item per function. A handler that only checks input is left out (a short `try` around `JSON.parse`, `new URL` and the like; a default on a body read). `fact_gate.py` holds each item as `swallowed-error`. |
| `scripts/fact_gate.py` | Holds a change until every measured fact that needs an answer has one. Kinds: `suppression`, `value-set`, `unused-dep`, `twin`, `swallowed-error`, `long-function`, `new-clone`, `unused-export` (from the `rf_*.py` producers), `sibling-name` (a new export whose name a sibling dossier's branch adds too), `noticed` (a `NOTICED:` build-log line that names a file of the change), `objection` (a reviewer's `OBJECTION:` line: the fix must move the contract, a behaviour or a test), `set-aside` (a change request classed `follow-up` or `escalate` that no `NOTICED:` line tracks) and `contract-drift` (after the merge: a contract member whose signature the code does not carry). An answer is a change to the code, a `FACT-RULED: <kind> <key> — <tag>: <reason>` line (a `follow-up` tag names a tracker key, a dossier id, a deferred id or a URL), `NOTICED-FIXED:`, `OBJECTION-AMENDED:`, or for `contract-drift` the amended contract. `--crs` writes the open facts as change requests for the Phase 7 fix round; `--pr-section` prints the `## Kept exceptions` and `## Known issues` the PR description carries; `--self` is the implementer's own check before it reports (the payload's `SELF_CHECK`); `validate_pipeline.py --pr-gate` and `--pre-fanout` call it. No profile switch turns it off. `--selftest` checks the checker. |
| `scripts/review_shards.py` | Splits a change into review shards one reviewer can read whole (by directory; the profile's `review.shard_files`, default 25, and `review.shard_lines`, default 1500) and names the passes of each shard and over the whole change with their question sets (`LAYOUTS` and `ACROSS`, chosen by the profile's `review.depth`: the one place that says who asks what); every changed file is in a shard or on a left-out line with its reason. `--log` writes the plan line `REVIEW-SHARDS:`; `--lens-line` writes one `REVIEW-LENS:` line per returned pass; `--coverage` refuses a build whose log does not hold a clean return of every pass the sweep's plan names. After a merge, `--delta` scopes one `defects` review to the merge (conflicted files, files both sides changed to different content, hand edits in the merge commit, callers and callees in the change's own files), and `--delta A..B` scopes one to new commits; the sweep is never planned again. `--selftest` checks the checker. |
| `scripts/review_categories.py` | Counts the runs a kind of review finding appeared in, by family (a fixed list maps the free-text `[cat: <slug>]` of the ledger to one name), over every dossier of the repository. `report` prints each family of this run as `GATED` (a check holds it), `JUDGED` (the owner's `review.judged`), `ROUTED`, `FIRST` or `DUE`; a `DUE` family needs a route line, `added <path>` or `tracked <tracker key or URL>`, and the PR gate refuses the build without it. `--selftest` checks the checker. |
| `scripts/plan_gates.py` | The plan-time and PR-time rules that read structure: the state sources, the frame review, the split rule, the proof scenario, the gates run on the final head, the review coverage, the measured facts and the recurring findings. `size --root R --estimate N` gives the planner the expected built size: the estimate times the median of built over estimated size of the repository's finished changes (from five on). Only the estimate is held to a rule (`plan.split_lines`); the built size is a record. `--selftest` checks the checker. |
| `scripts/review_packet.py` | The reviewer's data packet, six JSON files per dossier under `.discovery/review-packet/<ID>/`: `contract-diff` (signature changes, ERR/WARN/INFO, a cannot-confirm tier and a not-caught list), `criteria-evidence` (per criterion: tests, results, hunks, link provenance, covered/partial/no-evidence), `reading-order` (contract, riskiest package, the rest, a not-listed count), `coupling-delta` (new and removed dependencies, cycles, layer breaks) `invariants` (each anchored or `speculative`) and `migration-lint` (fixed MIG rules over the migrations a change adds or edits, each a rule id at path:line). Run by `/work-on` Phase 9; a producer that cannot run writes `skipped` and never blocks. `--selftest` checks the checker. |
| `scripts/check_crs.py` | A reviewer's change-request document by its fields (Siblings included): `ok` or `demote (missing: ...)` per CR, the `DEFECT` sections to prove, the `OBJECTION` sections to answer, and `--drop` to hand the fix implementer the document without the demoted or unproven sections; an objection never reaches the fix document. `--selftest` checks the checker. |
| `scripts/fix_deferred_prep.py` | `/fix-deferred` Steps 1 to 3 in one call: reads the deferred record, triages each item (`direct` unless its boundary is an external contract, its effort is `L` or its `path:line` is gone: then `ask`, with the reason; boundary and effort come from the `/deferred` report `~/.agentic/runs/<repo>.<ID>.deferred.md` (read-only, `--report PATH`) with the record as fallback), creates `fix/<ID>-deferred` and its worktree (stacked on the dossier's PR head, or on the stub once merged; never recreated on a re-run), logs `DEFERRED-FIX` and `DEFERRED-TRIAGE` and commits the log through `gate_commit.py` (never `--no-verify`; a refusing hook is reported), writes the change-request document and runs `check_crs.py` and `compose_payloads.py --crs`. `--selftest` checks it in a temporary repository. |
| `scripts/fix_deferred_pr.py` | `/fix-deferred` Step 6 in one call: pushes, `gh stack link --open --base …` (never without `--base`), sets title and body, closes each item in the record, logs `DEFERRED-FIXED` / `DEFERRED-FIX: PR` and commits that log through `gate_commit.py` (a refusing hook keeps the worktree and is reported), removes the worktree. `--dry-run` changes nothing. `--selftest` checks it with a local remote and a fake `gh`. |
| `scripts/ci_recover.py` | Clears a red check that only a repo's own command fixes (the sealed secrets backup lacking a new required name) without asking the owner: `prevent` reseals and commits before the push, `recover` does it on the dossier branch when every red check is a declared one, then pushes. The repo declares it in `.agentic/ci-recover.json`. `--selftest` checks the checker. |
| `scripts/wait_ci.py` | Waits for a PR's checks without output, then prints each check and a bounded digest of every failed job's log. Exits 4 for a green on a superseded head, 5 for a conflicting PR (checks will never start) and 9 when no check ran (every check skipped: the logged line ends `; no check ran: not a verdict`, and the verdict comes from a local run). `--selftest` checks the checker. |
| `scripts/build_slots.py` | Host-wide build slots: `run_gates.py` and every host `run_tests.py` run hold one of N lock files under `~/.agentic/locks/build-slots` while they build, so concurrent `/work-on` runs in `testing` never start more than N builds together (N = `$ASD_BUILD_SLOTS`, default a quarter of the CPUs; 0 turns it off). A killed run frees its slot; a command run under a slot never waits for a second one. `--status` shows who holds each slot; `--selftest` checks the checker. |
| `scripts/run_gates.py` | Runs a list of gate commands, one log per gate, and prints one line per gate plus the failing lines, bounded; exits 3 when a merge, rebase, cherry-pick or bisect is in progress; `--from-workflow FILE...` derives the gates file from a CI workflow's `run:` steps. A green full run leaves a receipt for that gates file and working tree (the dossiers excluded); the next run on the same tree prints `REUSED` and runs nothing (`--fresh` forces it, `--receipt` only checks). A run holds one host build slot (`build_slots.py`) while its gates run. `--selftest` checks the checker. `--affected-since REV` runs only the gates a changed path touches (explicit `skipped: no changed paths` lines, per-gate receipts, every gate when a path maps to none); `--compile-lint-only` is the contract commit; `--round` is the round check (compile, lint, format and `[kind: check]` gates, script gates of unknown kind, the affected gates, the `--round-tests` test gates); no flag is the full list, which only `/stub` runs locally. `--build-log DOSSIER` appends `GATES: run <green|red> on <head> — <counts>; <scope>`: the PR gate needs the newest such line to be green, on the final source tree, over the whole change. |
| `scripts/evidence.py` | Signs the build-log line of a local verdict with the key of this machine (`ssh-keygen -Y sign`), and checks such a line: `keygen`, `sign TEXT`, `verify LINE`. `run_gates.py` and `run_tests.py` call it when they log a green run. With `delivery.evidence: signed` the PR gate takes a local gate run only with a good signature. The key is a file the user can read: the signature stops a typed line, not a process that reads the key on purpose. Exit 0 good, 1 a bad signature, 2 usage or no key. |
| `scripts/code_nav.py` | Structural reads and edits for Rust, Python, C#, TypeScript, JavaScript and markdown: an outline with line ranges, one item (whole, contract, doc or signature), where a symbol is defined, its call sites (and every use of a field, variant, constant, property or accessor), one markdown section by heading or id, and a replace of one item. Exposed as the `code_*` and `doc_section` tools by the plugin's MCP server. `--selftest` checks the checker. |
| `scripts/contract_surface.py` | The contract surface of the dossier being built: the files and members its `## Contract` names that carry a doc comment now. The navigation tools and the read guard read it when the profile says `nav.contract: surface` or `nav.enforce: surface`. `--selftest` checks it. |
| `scripts/tftest_runs.py` | Terraform `.tftest.hcl` judged one run block at a time: a scratch module copy per run (shared mock_provider/variables kept), `terraform init -backend=false` + `test`, one `PASS\|FAIL <run name>` line each — because `terraform test` skips every run after a failed `expect_failures` run. `--selftest` checks the checker. |
| `scripts/materialise_stubs.py` | Compiling stubs from a signature-only contract, deterministically, for C# and Rust: every contract line byte-for-byte, the repo's placeholder body (`<root>/.agentic/stubs.json` or `--placeholder` / `--hold-line`) per member that needs one, `### Definitions` placed, the mechanical diff run in-process; an existing target is edited in place member by member (docs and signature from the contract, existing body kept); a member it cannot stub is a `GAP:` line (exit 3). `--verify` writes nothing and runs the signature/doc diff, the definitions check and the build check on stubs already in place, for every route — the no-agent route beside `stub-materialiser`. `--selftest` checks the checker. |
| `scripts/merge_guard.py` | Fails a merge whose conflict resolution lost lines: per file, line multisets of base, both sides and the result. A line both sides kept that is missing is `lost` (always a defect); a line only one side had with no version left is `gone` (passes only with `Dropped: <path> — <why>` in the merge message); a renumbered or combined line is `replaced` (passes). Checks the pending merge, or `--commit <sha>`. `--selftest` checks the checker. |
| `scripts/stub_sync_pr.py` | Lands a stub's development sync in one call (the stub's branch rule refuses a direct push): pushes HEAD to `sync/<stub>-<date>` without force, opens or reuses the pull request into the stub, turns on auto-merge with a merge commit and waits for its CI. Safe to rerun; last line `SYNC-PR: #<n> <url> auto-merge=<on\|off> ci=<...>`. `--selftest` runs on a temp repo with a fake `gh`. |
| `scripts/gate_commit.py` | Gates, stage only the named paths, commit (signed when asked), push when asked; `--forbid-id` refuses a commit that names the dossier id (scanning `git ls-files` of a directory, never gitignored files); `--scrub-dossier ID` (with `--push`, or alone as `--scrub-check`) refuses a push whose branch diff or commit messages carry a `W-NNN` id of the dossier, its front matter or its Decisions; a path that exists literally is literal even with `[ ]` (Next.js `[orgSlug]`); a repeated `-m` is subject then body; at most 12 lines out. `--selftest` checks the checker. |
| `scripts/footprint_paths.py` | The one parser for a `path:line` footprint: `[ ] ( )` are literal path characters (Next.js `app/(app)/[orgSlug]/page.tsx:177`). Used by `compose_payloads.py` (CR routing, owned paths, excerpts) and `gate_commit.py` (literal pathspecs). `--selftest` checks the checker. |
| `scripts/verify_return.py` | One call after a subagent returns: worktree state, its commits, paths touched beyond ownership, stubs left (Rust, C#, TypeScript and JavaScript), the contract hash and the slot release, with the mechanical half of the build-log line; `--report F --kind K --mode fix` also refuses a fix-mode implementer return with no valid `SWEEP:` line and echoes its `SWEEP-OPEN:` lines. `--facts` measures the return with `fact_gate.py`'s fast producers and flags it `facts` (a fact the report does not name) or `facts-kept` (a `FACT-KEPT:` line the orchestrator rules). `--selftest` checks the checker. |
| `scripts/ask_owner.py` | Owner questions from a run: `ask` (with `--context "TERM\|what it is"` for the pop-up on the card), `reply`, `wait`, `list`, `show` against the store in `~/.agentic/questions`. Works with the server down. See `references/owner-questions.md`. |
| `scripts/pr_review_label.py` | Puts `fast review` (at most 150 changed lines, no risky path) or `owner review` on a finished dossier's open PR that has no review label yet; never `full review`, which only the owner sets. `--apply` sets it, `--same-as N --pr M` gives a stacked tests PR its functional PR's label, `--selftest`. The runner calls it after every finished command, next to `pr_draft_state.py`. |
| `scripts/proof_checks.py` | The checks `proof_run.py verify` runs on the captures as one set: forbidden text, each flow's expected text, identical images, and agreement with the dossier's `## Proof scenario`. |
| `scripts/proof_run.py` | The proof phase, from the profile's `proofs.*` commands: `applies` (does it apply; is it a GUI dossier), `stack up\|down\|url\|status`, `capture --phase before\|after` (the saved step list through `proof_driver.mjs`, per viewport), `itest`, `verify` (PNG widths, `ffprobe` and an `ffmpeg` decode of each video, page errors, the integration run), `vrt` (the local tag check, or CI's visual-regression check and comment), `replay` on another checkout, `attach` (ticket upload through `tracker.py`, the PR's `## Proofs` section) and `skip`. See `references/work-on/phase-proofs.md`. |
| `scripts/disk_guard.py` | Keeps the disk from filling: `status` shows free space and the build output nobody uses, `reclaim` removes it (idle worktrees first, a queued, waiting or paused run's own worktree before the main checkout, never a running run's own worktree). `reclaim` also prunes a Docker VM engine (Colima profile, Lima instance) that is low on its own disk: dangling images, then build cache, never a tagged image, volume or container. `sweep` runs each repo's `.agentic/reclaim.sh` hourly for finished runs' worktrees (a VM's build directories). The runner and the dashboard call it. See `references/runner.md` ("Disk space"). |
| `scripts/handoff.py` | The first action of an interactive `/plan`, `/work-on` and `/fix-deferred`: with the profile's `command_runs: runner` it starts the command through `run_dossier.py` in the background and the session ends its turn. |
| `scripts/run_dossier.py` | The dossier runner: one headless `claude` process per stage of `/work-on`, owner questions awaited through `ask_owner.py wait`, `status` and `stop`, updates in `~/.agentic/runs`. See `references/runner.md`. |
| `scripts/setup_claude_account.sh` | Adds a second Claude login in its own `CLAUDE_CONFIG_DIR` (settings, plugins and hooks shared by symlink) and registers it in `~/.agentic/accounts.json`, so the runner switches accounts when one hits its usage limit. `--repos a,b` (or `--reserve NAME a,b` later) reserves the account for those repositories: only their runs use it. |
| `scripts/setup_host.py` | One command that sets this plugin up on a macOS or Linux host, safe to repeat: steps `tools`, `plugin`, `rules`, `dashboard`, `repos`, `accounts`, `telemetry` ("Setting up on a new host"); `doctor` only checks, `--only STEP` runs one, `--selftest`. The pinned bun release is `config/host-tools.json`; the global rules template is `config/claude/CLAUDE.md`. |
| `scripts/install_questions_agent.sh` | Installs or removes (`--uninstall`) the service that runs `shared/questions/server.ts`: the LaunchAgent `dev.tristan.asd-questions` on macOS, the systemd user unit `asd-questions.service` on Linux; `--slack-user U…` is optional, `--dry-run` prints the plist or the unit. |
| `scripts/otel_receiver.py` | A local OpenTelemetry receiver for runner sessions: `serve` accepts Claude Code's events (OTLP `http/json`, port 4318) and appends one JSON line each to `~/.agentic/telemetry/<run key>.jsonl`; `report <run key>` prints tokens, cost, requests and errors per agent; `env <run key>` prints the variables a session needs. The runner turns the export on when the receiver answers. Standard library only; `--selftest` checks it. See `references/runner.md`, "Telemetry". |
| `scripts/install_otel_agent.sh` | Installs or removes (`--uninstall`) the service that runs `scripts/otel_receiver.py serve`: the LaunchAgent `dev.tristan.asd-otel` on macOS, the systemd user unit `asd-otel.service` on Linux; `--port N`, `--dry-run` prints the plist or the unit. |
| `scripts/trust_report.py` | How far a dossier PR can be trusted after it merged into a weekly stub: per stub and dossier, the fixes `/stub` attributed to it, the reverts (explicit, plus a labelled same-lines fix-up heuristic) and the bugs found after the merge, with a score, totals and a trend. Writes `~/.agentic/trust-report/<repo>.json`, which the dashboard shows as "Trust report: last run N days ago". Run it after each stub lands. `--selftest` checks the checker. |
| `scripts/nav_trial_report.py` | Judges the sub-agent navigation trial (`nav.subagents: trial`). It reads the recorded sub-agent transcripts and the hook log, computes the arm of each `reviewer` and `code-scout` spawn from its agent id, and prints the two arms side by side: cost, how the spawn read, refusals and escapes, what a refusal bought, findings, and the verdict of the decision rule (`keep`, `turn off`, `undecided` or `not enough data`). The rule compares list-price dollars and findings inside blocks (the reviewers of one session that read the same diff in the same round); with fewer than `--min-blocks` such blocks it uses the unpaired numbers and says so. It prints counts and means only, never session text. Run `python3 scripts/nav_trial_report.py --since <time the trial began>`. `--selftest` checks the checker. |

## Why the validator matters more than it looks

Three agents write to one repository concurrently. Two work packages that own
the same path corrupt a merge, and the loser's tests then fail for a reason
nobody can diagnose. `validate_pipeline.py` proves disjointness **before** the
fan-out, which is the one failure mode in this design that is expensive and
silent.

```
python3 scripts/validate_pipeline.py --dossier W-014
python3 scripts/validate_pipeline.py --all
python3 scripts/validate_pipeline.py --write-index
python3 scripts/validate_pipeline.py --finalize-ids --base origin/development
python3 scripts/validate_pipeline.py --selftest
```

Branches never commit `docs/adr/index.md` (regenerate to validate, then
`git restore`); `--finalize-ids`, run after the sync merge, renumbers the
IDs a concurrent branch landed first.

## Gates

Both DevKit gates apply, and only the top-level session handles them — never a
sub-agent:

1. **Time logging** — offered at the top of every command, including read-only
   ones. Never logged silently. One Tempo session covers the run.
2. **Worktree** — `/work-on` creates worktrees by design, so it says so and gets
   an explicit yes first. `/plan` does the same when `.discovery/` is
   committed, and asks once more before it pushes the plan branch and opens
   its PR.
3. **Choose the suite runner by coverage** — CI supplies the integrated
   verdict only when it covers the required suite. Repository policy or
   partial CI can require a full local command, while CI's partial gates
   remain useful. Record `SUITE-RUNNER:`, the full `SUITE-COMMAND` and required
   coverage in Phase 2; `validate_pipeline.py --pre-fanout` requires the
   runner line. When CI is the runner, `/work-on` gets authorization at the
   worktree gate to push and open a draft PR at Phase 6. Keep the tested
   commit, baseline, full log and omissions for the verdict. Reuse it until
   relevant inputs change; flake investigations repeat affected tests only
   when needed.

Nothing external happens without an explicit yes: no Jira create, no Jira
transition, no PR, no push to a protected branch. No force-push, no history
rewrite, and the pipeline never merges a PR — merging is the user's.

## Codex installation

The Codex distribution workflow builds the plugin from the tracked Claude manifest,
skill and command cards, and MCP definitions. Pull requests test it in a clean
Codex home. Successful production builds publish a standalone marketplace on
`codex-dist`. The plugin includes the source cards for reference. It does not
run Claude hooks, enforce Claude model choices, or replace the Claude workflow runner.

With Python 3.11+, Git, Bun and the Codex CLI on PATH, run the following from this checkout.

```sh
python3 scripts/setup_codex.py --sync
# Optional on macOS, checks for a new distribution every five minutes at login and thereafter
python3 scripts/setup_codex.py --install-agent
# Opt a trusted checkout into either or both servers
python3 scripts/setup_codex.py --project /path/to/checkout --servers nav runs
```

The installer manages `$CODEX_HOME/asd-marketplace` (default `~/.codex/asd-marketplace`).
It leaves both servers off globally. Project settings go in a marked section
of the checkout's `.codex/config.toml` and contain local absolute paths.
Keep these settings local. The runs server can control the local dashboard,
including merges. Only enable it in trusted projects. Restart Codex to reload changes.
The LaunchAgent logs to `~/Library/Logs/dev.tristan.asd-codex-sync.log`.
Run the installer again after changing the installer script itself.
