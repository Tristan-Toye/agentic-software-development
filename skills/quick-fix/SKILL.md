---
name: quick-fix
description: >-
  Fix one small, well-understood bug with no dossier: gate (one work package,
  no contract or migration change, about 5 production files or fewer), failing
  test first, root cause with file:line, fix in its own worktree, prove, one
  review round, then one commit on the open PR that owns the cause, or one PR.
  /plan's first gate starts it. Not small: back to /plan. Never merges.
argument-hint: "<bug description | ticket key | log, proof bundle, /stub finding or deferred item | the gate brief in <path>> [--base <branch>]"
---

# /quick-fix — one small fix, one pull request, no dossier

For a bug where `/plan` plus `/work-on` is overkill: one component, one root
cause, a few files. Example: a React hydration error on main at mobile width,
found by a `/stub` run. The proof is in the order: **reproduce, find the cause,
fix, prove, review once, open the PR.** You never merge.

`${PLUGIN_ROOT}` is this plugin's checkout (`${CLAUDE_PLUGIN_ROOT}`).
`<S>` is `${PLUGIN_ROOT}/scripts`. `R` is the repository's main checkout
(`git rev-parse --show-toplevel` of the current directory; if that is a
worktree, the main one). The repository's rules file and `AGENTS.md` outrank
this file's defaults. Ask the owner only where a step says so, and never about
an approval.

**Two ways in.** Every `/plan` runs the quick-fix gate first
(`references/plan/phase-0.md`, "The quick-fix gate"). When it passes, the gate
writes a **gate brief**, and this command runs from it: under the runner as a
run of its own (`RUNNER: QUICK-FIX`; the first message reads `the gate brief in
<path>`), in an interactive `/plan` in the same session. The owner can also type
`/quick-fix` directly. A runner (`ASD_RUN_KEY` set) or headless session with no
gate brief: say so in one line and stop; point to `/plan`, whose gate starts
this command.

**Under the runner** (`ASD_RUN_KEY` set, a gate brief given) the steps are the
same, with these changes. A question goes through `python3 <S>/ask_owner.py ask`
(`references/owner-questions.md`, "Asking, in a run"; `--dossier` is the run's
ID, the part of `ASD_RUN_KEY` between the repository and `.quick-fix`), and the
turn ends with `RUNNER: WAITING <id>`, never `AskUserQuestion`. Post
`ask_owner.py note` at the cause, the proof and the push. Every "refuse" and
"stop" below ends the run with `RUNNER: REPLAN <why>`, which hands the input to a
full `/plan` that skips the gate. Never end with `FAILED` for that. Put the
cause found so far and what you tried in the reason, because they seed the
plan. The run ends with `RUNNER: DONE` after the report.

**Interactive, from `/plan`.** Every "refuse" and "stop" below goes back to the
`/plan` that started you: tell the owner the reason in one line, then go on with
its Phase 1, skipping the gate. What you found seeds its Phase 2.

## Step 0 — the profile and the input

1. `python3 <S>/repo_profile.py summary --root R`. Note `branches.base`,
   `commits.subject`, `contract_docs`, `tracker.*`, `worktree.create`,
   `features.proofs` with `proofs.gui`, and `guardrails`. A profile that does
   not validate stops the command: report it.
2. **A gate brief** (`the gate brief in <path>`): read it first. Its `INPUT`,
   `KIND`, `TICKET`, `BASE` and `OWNER-PR` lines replace the classification
   below. Read what `INPUT` points at as that classification says, and open the
   `SUSPECTED` lines. Otherwise classify `$ARGUMENTS`: a **ticket key** (fetch it as `/plan` Phase 1 does:
   `tracker.py get`, or the Atlassian or Linear MCP tools per `tracker.kind` and
   `tracker.via`; read the description and comments); a **pointer to evidence**
   (a log, a proof bundle, a `/stub` finding, a deferred item
   `.discovery/deferred/<ID>.yaml`: read it, take its anchors); or **free text**.
   `--base <branch>` names a feature branch to fix against.
3. **Ticket rule.** With `tracker.require_issue: true` and no ticket key,
   follow `references/plan/phase-1.md` ("No ticket key in a repository with
   `tracker.require_issue: true`"): `AskUserQuestion` with **A** create one now
   (draft shown with `send_to_user`, created only after A through `tracker.py
   create`, or the tracker's MCP), **B** the owner gives a key, **C** continue
   without (the PR body says `Ticket: none, owner waived`). Under the runner
   the same three options go on an owner card, and a ticket is never created
   there. With the tracker `none`, or the option off, no ticket is needed.
4. **The base, and the owning pull request.** The base is where the bug shows.
   Name it BASE. Do not pull or switch the main checkout. Work from `git fetch
   origin` and `origin/BASE`.
   - The evidence names an **open pull request** (or its branch) where the bug
     shows: a review comment, a red CI run on the PR, the build of a dossier that
     is not merged. That PR is the **owner candidate**, and BASE is its head
     branch (`gh pr view <n> --json headRefName,baseRefName,url,title`).
   - Otherwise `--base` when given (verify that it exists on `origin`), else the
     branch the evidence names (a bug "on main" is `main`), else the
     **integration branch**. With the stub flow on (`python3
     <S>/delivery_flows.py --root R`), that is the accepting stub, from `python3
     <S>/stub_target.py --root R`. Exit 3 (`wait <stub>`) is the stub
     breakpoint: under the runner, end the turn with `RUNNER: WAITING stub`;
     interactively, tell the owner and stop. Without the stub flow, it is
     `branches.base`.

## Step 1 — the gate: is it small?

Decide from what you have read (a quick read of the suspected area is allowed;
no change yet). It is a quick fix only when **all** hold:

- it is a **defect**: behaviour that is wrong today, which a test or a scripted
  reproduction can show failing. A new feature, a change of behaviour that the
  owner asks for, or a refactor is not a quick fix, however small;
- it fits **one work package**: one component and one root cause;
- it changes **no public contract** (an exported signature, API or event
  shape, config key, file format) and **no migration** (schema or data);
- it needs **no one-way decision** (anything costly to undo, or a choice the
  owner should own);
- it touches roughly **5 production files or fewer** (tests do not count);
- for a **UI fix** (Step 5.4), the repository can take Playwright proofs
  (`features.proofs`, `proofs.stack.*`); they are mandatory, not optional.

From a gate brief the gate has passed once, on a quick read. Check it again
here against what you have now read. A gate row that no longer holds is a
refusal.

When one fails, or you cannot tell, **stop and refuse**: say which condition
failed and why, and suggest `/plan` with a one-line description to paste (from
a gate brief: hand it back, as "Two ways in" says). When in doubt, refuse: a
wrong "small" costs a review round, a wrong "big" costs one sentence. The gate
runs again at Step 4: if the real fix grows past it, stop there, leave nothing
pushed, and refuse with the cause found so far (it is the best `/plan` seed).

## Step 2 — reproduce first

Before any change to production code, produce a **failing test** (preferred: in
the repository's own test family, named for the behaviour) or, when the bug
lives where a test cannot reach (a browser-only error), a scripted
**reproduction** whose command and failing output you keep. Write it in the
worktree of Step 3 (make the worktree first if you need the tree), run it
through `python3 <S>/run_tests.py --log <file> --cwd <WT> -- <command>` and
read the failure: it must fail **for the reason in the description**, not for
setup.

If you cannot reproduce it: **stop and report** what you tried, the exact
commands and output, and what evidence would settle it. **Never a speculative
fix.** Remove the worktree and leave nothing pushed. From a gate brief, hand it
back to `/plan` with that report as the reason.

## Step 3 — the worktree

The repository's own command, through the helper (it fills `worktree.create`
or falls back to `git worktree add`):

```
python3 <S>/worktree_cmd.py add --root R --path <parent of R>/<repo>-qf-<slug> --branch fix/<slug> --start origin/BASE
```

`<slug>` is two to five lowercase words of the bug (with the ticket key first
when there is one). It prints the path: that is WT. Every later command runs in
WT; never touch the main checkout.

With an owner candidate (Step 0.4), BASE is its head branch, and the fix starts
on `fix/<slug>` from `origin/<head>` like any other. Steps 4.4 and 4.5 decide where it
lands.

## Step 4 — root cause, then the fix

1. **Root cause with `file:line`**: trace the failing test to the line where
   the behaviour goes wrong; state it in one sentence a reader can check
   (use the code navigation tools or `scripts/code_nav.py` where the profile
   enables them). A cause you cannot anchor is not found: back to Step 2.
2. Make the **smallest change that removes that cause**. No refactor, no
   neighbouring cleanup; what you notice and do not fix goes in the PR body as
   "Also seen". Standards: `skills/standards/` and the profile's `standards`.
   With `contract_docs: strip_before_push` or a repository that forbids
   comments, add no comments or doc comments.
3. Re-check the gate with the real diff: `git -C WT diff --stat origin/BASE`.
4. **Where the fix lands.** With an owner candidate, check that the cause is in
   that PR's own change: `python3 <S>/quick_fix.py owner-pr --root WT --file
   <cause path> --line <cause line>`. It reads the line as the PR's head has it.
   - `OWNER-PR: #<n> ...` (exit 0), the candidate, with no `live run`: the fix
     lands as **one commit on that PR's branch** (Step 7, "On the owning PR").
   - The same with `live run: <key>`: a run is building that dossier, and a
     push under it would race its session. The fix lands as a **stacked pull
     request**, `fix/<slug>` into `<head>`. Say why in its body.
   - `OWNER-PR: none` (exit 4): the cause is not in the PR's own change. The
     bug is on the PR's base too, so it lands as a **pull request of its own**
     into the integration branch (Step 0.4, the second case). Make a new
     worktree from there, apply the change (`git -C WT diff origin/BASE`, then
     `git apply` in the new one), and run Step 2's reproduction there.
   - `OWNER-PR: several` (exit 3): ask the owner which PR owns the fix, or
     whether it gets a pull request of its own.
   Without an owner candidate, the fix lands as a **pull request of its own**
   into BASE, once the next check allows it.
5. **Work in flight on the same code.** A pull request of its own (no owner
   PR, or `OWNER-PR: none`) first checks the open PRs and the planned dossiers,
   because a bug on the integration branch is often also inside a tree of
   stacked PRs or a dossier that is rewriting the same files. A fix sent to the
   integration branch then conflicts with all of them. Run `python3
   <S>/quick_fix.py in-flight --root WT --base BASE`. It reads the fix as WT
   holds it, uncommitted changes included, without staging or committing
   anything. It replays the fix's own change on each
   open PR that changes the same files. The PR is judged with BASE merged in,
   so BASE's own later changes never count. It also reads every dossier with
   status `planned`, `ready`, `building` or `review` that names those files.
   - `IN-FLIGHT: none` or `IN-FLIGHT: independent — ...` (exit 0): the fix is
     its own silo. It lands as a pull request of its own into BASE. With
     `independent`, list the touching PRs in the body's **In flight** section:
     they take the fix cleanly at their next sync.
   - `IN-FLIGHT: entangled — ...` (exit 5): a PR's own change collides with the
     fix, or a dossier plans on the same files. Do not open the PR. **Ask the
     owner** (`AskUserQuestion` interactively, `ask_owner.py ask --kind design`
     under the runner) where the fix goes. Name each stack's lowest
     conflicting PR, its conflicting files and each planned dossier. Give these
     options:
     **A** *into the tree*: the fix lands on that PR as on an owning PR
     (Step 7, "On the owning PR"), or as a stacked PR when a run is live. For
     a planned dossier, the dossier takes the fix: message its run
     (`run_dossier.py chat`) or log it in its `## Build log`, and open no PR.
     **B** *its own silo*: a pull request of its own into BASE. The tree and
     the dossier take it at their next sync of BASE.
     Recommend **A** when the conflicting PR rewrote the cause's code: the
     fix is part of that work and would otherwise be resolved twice. Recommend
     **B** when every conflict is marked `judged without a sync` and the cause's
     lines are untouched by the PR's own diff, or when a dossier only names the
     file. In those cases the fix stands on its own, and the conflict comes
     from the tree lagging behind BASE.

## Step 5 — prove it

1. The reproduction from Step 2 now **passes**.
2. The affected tests (the files of the changed packages) pass through
   `run_tests.py`, one call; never the full suite.
3. The repository's gates: write the gate list the profile and the repository's
   rules name to `WT/.agent-staging/gates.txt` (with its `autofix:
   <formatter write command> {files}` line when a format gate is in it).
   Format first: `python3 <S>/gate_commit.py --root WT --paths <the fix and
   test files, comma list> --autofix WT/.agent-staging/gates.txt
   --format-only`. Then run `python3 <S>/run_gates.py WT/.agent-staging/gates.txt --root WT --round
   --affected-since origin/BASE`. A red gate is fixed, not skipped.
4. **UI fix: Playwright proofs are mandatory.** A fix is a UI fix when
   `python3 <S>/quick_fix.py gui-check --root WT --changed <changed files, comma
   list> [--browser]` says `"gui": true`: a changed file matches the profile's
   `proofs.gui.paths`, or you saw the bug in a browser (`--browser`). Then, and
   never optionally:
   - The proof tooling keys on an ID. Make a **scratch stand-in** at
     `WT/.discovery/dossiers/QF-<slug>.md` (front matter `ticket: KEY` when
     there is one, an empty `## Work packages`, one criterion tagged `env: gui`
     in `## Acceptance criteria`: "the bug no longer shows at <viewport>").
     It is not a dossier, is never committed and is deleted in Step 8. Use
     `--root WT --dossier QF-<slug>` below; bundles land in
     `.discovery/proofs/QF-<slug>/`.
   - Write `steps.json` (`references/work-on/phase-proofs.md`, "The step
     list"): the flow that shows the bug, ending on its failing state.
   - **Before** (on the base, not the fix): in a second checkout of
     `origin/BASE` made with `worktree_cmd.py add` (removed after), run
     `proof_run.py capture --phase before`. It must show the bug: screenshot or
     video **and** the page and console errors (they are in the manifest). A
     before bundle that does not show the bug means the reproduction is wrong:
     back to Step 2.
   - **After** (on WT): `proof_run.py capture --phase after`, then
     `proof_run.py verify` and read its `PROOF-VERIFY:` line; `failed` is fixed,
     not skipped.
   - At **every viewport the bug appears at** (the mobile one, 390x844 by
     default, for a mobile-only bug) **plus desktop** as a regression check
     (`proofs.gui.viewports`; set the stand-in's flow to cover them).
   - `capture` brings the stack up per `proofs.stack.*`, runs
     `proofs.stack.register` and probes the URL, and uses
     `proofs.gui.playwright_from`; do not start a stack of your own.
   A repository whose profile cannot capture (no `features.proofs`, no
   `proofs.stack.up`/`url`) cannot take a UI quick fix: refuse and point to
   `/plan`, or to the profile gap. A UI fix without proofs does not open its PR.

## Step 6 — one review round

Spawn the `reviewer` agent **twice in one message**: `LENS: defects` with
`QUESTION_SETS: correctness`, and `LENS: reuse` with `QUESTION_SETS:
architecture simplicity`. There is no dossier: write a short brief to
`WT/.agent-staging/quick-fix.brief.md` (the bug, the cause with `file:line`,
the reproduction, the acceptance "the reproduction passes and nothing else
changes") and give it as `DOSSIER`, with `CONTRACT: none (quick fix: no
contract change)`, a `SCOPE` of the changed files plus their direct callers, and
`DIFF` (`git -C WT diff origin/BASE > WT/.agent-staging/quick-fix.diff`);
the other fields as `references/payloads/reviewer.md` lists them. Fix every
finding you accept, with a reason written down for each one you reject; re-run
Step 5 for what you touched. For a UI fix add a third spawn in the same message, `LENS: proof` (the
before and after bundles against the criterion; `references/payloads/reviewer.md`),
and `proof_run.py verify` must say `PROOF-VERIFY: ok` first. **One pass only**: no second round; a finding you
cannot settle goes in the PR body as an open point.

## Step 7 — commit, push, and the pull request or the owning PR

**On the owning PR** (Step 4.4, or the owner's **A** in Step 4.5), steps 1, 2 and 4 below apply, with these
changes. There is no new pull request (step 3), and the owning PR's base, title
and labels stay as they are.
- Check out its head in a worktree of its own: `worktree_cmd.py add --root R
  --path <parent of R>/<repo>-qf-<slug>-own --branch <head> --start
  origin/<head>`, then `git -C <it> merge --ff-only origin/<head>`. Apply the
  fix and the test there (`git apply` of WT's diff), and run the reproduction
  and the affected tests there once. When the add fails because the branch is
  checked out in another worktree, or the fast-forward fails (local commits
  that are not on origin), do not push: open the stacked pull request instead.
- Commit and push through `gate_commit.py ... --push` in that worktree. It
  pushes to `origin/<head>`, never with force. A rejected push (the head moved)
  is fetched, merged (never rebased) and pushed again, once. A second rejection
  goes to the stacked pull request.
- Comment on the owning PR (`gh pr comment <n> --body-file <file>`) with the
  same sections as a PR body (step 3), headed `Quick fix <sha>`. When its title
  names a dossier, also log `QUICK-FIX: <sha> on #<n> — <the cause, file:line>`
  in that dossier's `## Build log` (`python3 <S>/dossier_edit.py log`), so its
  later runs know that the commit is there.

1. Commit per `commits.subject`: `conventional` is `fix(<scope>): <summary>`
   (the key only in the body); `key-prefix` is `KEY-1: <summary>`. Through
   `python3 <S>/gate_commit.py --root WT --paths <the fix and test files, comma
   list> -m "<subject>" --push` (add `--sign` when the repository signs).
   Hooks are never skipped; `.agent-staging/` is never committed.
2. **UI fix: the gate.** Run `python3 <S>/quick_fix.py pr-gate --root WT
   --changed <files> [--browser] --proofs <main checkout>/.discovery/proofs/QF-<slug>
   --bug-viewport <name> --proof-lens-ok` (the last flag only once the `proof`
   lens passed). `PR-GATE: blocked — <why>` (exit 1) means **do not open the
   PR**: fix what it names. It checks the before capture of the bug, the
   verified after bundle, the bug's viewport and desktop in both, and the lens.
3. Open the pull request into BASE (Step 0.4; a stacked pull request goes into
   the owning PR's head), not a draft: `gh pr create --base BASE --head fix/<slug>` (through
   `python3 <S>/git_host.py pr create ...` when `delivery.host` is not
   `github`), then `python3 <S>/pr_review_label.py --root WT --pr <N> --apply` (`fast review` or `owner review`, never `full review`: only the owner sets that). The body: **Cause** (one sentence, `file:line`), **Reproduction**
   (the failing test or command, and its output before), **Fix**, **Evidence**
   (the passing output, the gates, the proof links), **Tests**, **Review** (what
   the reviewers found, what you did), **In flight** (the open PRs and dossiers
   on the same files from Step 4.5, and what the owner ruled), **Also seen**, and the ticket line. Add no
   attribution line your instructions do not give.
4. **UI fix: attach.** `python3 <S>/proof_run.py attach --root WT --dossier
   QF-<slug> --bundle <the after bundle> --pr <URL>` puts before and after on the
   PR per `proofs.attach` (`pr-inline`, the default, uploads them into the PR
   body with `gh pr edit --attach`; `ticket-links`; or `commit:<dir>`, which
   commits the captures on the branch) and on the ticket where the tracker
   allows it (under `tracker.via: mcp`: `proof_run.py uploads`, your MCP
   uploads, then `attach --ticket-urls`, as `phase-proofs.md` says).

   Without the script (an interactive session with its own screenshots or
   recordings), attach them yourself: `gh pr comment <PR> --attach
   '<file>#<alt text>'` (repeatable, up to 50 files), or `gh pr edit <PR>
   --attach '<file>#<alt text>'` to append them to the body. Then read the body
   or comment back and check it holds a `https://github.com/user-attachments/assets/`
   URL per file; if gh timed out on the final save, rerun with `GH_DEBUG=api` and
   save the text through `gh api` (the upload itself succeeds).

## Step 8 — ticket, record, cleanup

1. With a ticket: comment on it (and link the PR) per `tracker.kind`:
   `python3 <S>/tracker.py comment --root R --ticket KEY --body-file <file>`
   (Linear MCP or Atlassian tools per the profile). Cause in one line, the PR
   URL, the tests. Never change the ticket's state.
2. Record: `python3 <S>/quick_fix.py record --root R --branch fix/<slug> --pr
   <URL> --base BASE --ticket KEY --files N --cause "<one line>" --changed <files>
   [--browser] [--proofs-attached]`. On the owning PR, `--branch` and `--pr` are
   that PR's head and URL, and `--commit <sha>` names the fix. A UI fix is **refused** (exit 1) without
   `--proofs-attached`. It writes
   `$ASD_AGENTIC_DIR` (else `~/.agentic`) `quick-fix/<repo>.jsonl`, which the
   dashboard serves at `/api/quick-fix/<repo>`. No dossier file is made.
3. Remove the worktree (and the base checkout of the before capture, and the
   owning PR's worktree): `python3 <S>/worktree_cmd.py remove --root R --path
   WT`, after deleting the scratch stand-in.

## The report

At most ten lines: the PR URL (or the owning PR and the commit); the cause
(`file:line`); the reproduction and its before and after; tests and gates; the
review result; the ticket; anything refused, skipped or left open. You never
merge, never mark a ticket done, and never start `/plan` or `/work-on`
yourself. Handing back to `/plan` (`RUNNER: REPLAN`, or Phase 1 of the `/plan`
that started you) is not starting one. Under the runner, end with `RUNNER:
DONE`.
