<!-- /work-on, Phase 0. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: none -->

## Phase 0 — Select the dossier and route the run

**Repository profile — first, before the gates.** The session start shows
the repository profile when the repository has one (`formats/repo-profile.md`).
When it did not show and you are unsure, run
`python3 ${PLUGIN_ROOT}/scripts/repo_profile.py summary`. A profile that does
not load stops the run: show the user the error. Every switch it sets binds
this run over any phase text that assumes the default, and a step it turns
off is recorded `skipped — disabled by repo profile (<key>)`, never run.

**Gates — before anything else.** Follow
`${PLUGIN_ROOT}/references/time-logging.md` for the time-logging gate.
This command creates worktrees by design, so state that plainly and get the
user's yes before Phase 2. Where the target has CI that covers the required full suite, this
command also **pushes the base branch and opens a draft PR at Phase 6**, so
that CI is the suite runner and no verdict costs a local run beside it
(Phase 2 decides it): state that in the same breath and get the yes for it
here, so no agent is ever spawned into a run that will stall on a question
with a merged tree waiting. Only you handle these gates, never a sub-agent. Under the runner the standing authority (`references/owner-questions.md`) is that yes, so ask nothing.

**Mode — settled once, right after the gates.** Run
`python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --mode` in this checkout
(`formats/README.md` § "Two modes for `.discovery/`"). `mode: conflict` (exit 1)
stops the run — show the user what it printed. `mode: local`: the
dossier is untracked, lives only in this checkout, and every write below
goes to it by absolute path. `mode: committed`: the dossier is a
tracked file, so **the live copy is the one inside `X`** from the moment `X`
exists; this checkout's copy is never written (it changes only when a PR
merges), and the build record ships in the PR. Committed mode adds one rule
to every phase that touches git: **commit the dossier on `X` before `X`
merges or pushes** — a dirty tracked dossier blocks a merge that touches it,
and an unpushed record dies with the worktree. Add it by name, never with
`git add -A`. State the mode in one line.

`$ARGUMENTS` names a dossier ID, or is empty. It can add
`plan-branch=plan/<KEY>`: the runner requeued this build after a re-plan
whose plan PR has not merged yet (committed mode). The live dossier before `X`
exists is then the copy on that branch — read only its front matter, never the file whole:
`git fetch origin <branch> && git show origin/<branch>:.discovery/dossiers/<file> | head -40`
and route on it (it reads `ready`; this checkout's copy still reads
`planned`). Phase 2 stacks the build on that plan. Log
`PLAN-STACK: <branch> — plan PR open, build stacked on it`. Empty → read the front matter of
every `.discovery/dossiers/*.md`, and take the first with `status: ready` whose
`blocked_by` entries are all `done`. State your pick and continue. In committed mode this checkout's copies show
only what has merged, so list the worktrees first (`git worktree list`): a
`../<repo>-<ID>` present means that dossier is in flight and its live front
matter is in that worktree, not here. Route on the live copy. Run
`python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --all` once: two files
sharing one ID is a plan collision that landed — stop and say which; the
later one renumbers in its own PR with `--finalize-ids`.

**Route on `status`** — this command is resumable:

| `status` | What this run does |
|---|---|
| `ready` | The full build, from Phase 1. |
| `building` | Resume: find which packages have merged from git, not from the log — `git -C <X> branch --merged HEAD` lists the package branches already merged into `X`, `git -C <X> branch --no-merged HEAD` with `git worktree list` the rest — and continue the fan-out from the rest. The log still holds the rulings and agent IDs. |
| `review` | Resume at Phase 6 — get the suite's verdict on the current head first, from the runner `SUITE-RUNNER:` names (CI's run on the pushed head, or a local run), and never trust a log line over the actual run. |
| `pr` | Ask the user for the PR URL, then finish Phase 9: record it and remove the worktree. |
| `done` | Ask what the user wants. A follow-up on finished work — PR review comments, a second pass — starts a **fresh worktree**, either as a new run on this dossier or as a new dossier. Never reopen the worktree that produced the PR. |
| `dropped` | Stop and say so. |
| `planned` | Refuse. Run `/plan W-NNN` first — the plan review has not passed. |

`/work-on` never writes `ready` and never re-plans. If the plan turns out to be
wrong once you are in the code, that is a finding for the review cycle or
grounds to send the dossier back to `/plan` with a note: set `status: planned`
and append a `RETURNED-TO-PLAN: <note>` line to `## Build log`, so the
returning `/plan` run finds the note and no later `/work-on` run resumes a
dossier whose plan was found wrong — never a reason to silently re-plan
inline.

**A blocker is met only when it is merged into the base — a `ready` dossier
with `blocked_by`, before any worktree or fan-out.** `done` says the blocker
was built, not that its change is in the code this build forks from. Take the
base the build forks from (the accepting stub: `stub_target.py --root <repo>
--dry-run`; else `origin/development`; a dossier with `batch: X` in a profile
whose batch pattern holds `<name>` has its own base, `feature/X`: add
`--dossier <ID>`), `git fetch` it, and run:

```bash
python3 ${PLUGIN_ROOT}/scripts/stub_target.py --root <this checkout> --blockers <ID> --base <base ref>
```

With `delivery.flows.branched_work: true` the same call also prints `stack: <branch>` (exit 0) when every unmerged
blocker is a done dossier with an open PR and one branch holds them all (a 1:1 blocker is that blocker's head): fork
from `origin/<branch>` and open this build's PR into `<branch>`, not into the base; `stub_target.py --root <repo>
--dossier <ID>` returns the same branch. Without a common branch it prints `stack: none` and exits 4: wait until
the blockers are merged into one branch.

**The head you fork from need not be final.** When it prints `stack: <branch>`,
do not wait for that branch to stop moving and do not ask the owner about it:
log one line per blocker taken, `BLOCKER-HEAD: <id> <branch>@<sha>` (the sha from
`git rev-parse origin/<branch>`), build, and open the pull request. A later head
arrives by the delivery update path: Phase 9's sync merges this branch again,
`/resolve-merge` merges it on a conflict, and the restack after the blocker
merges brings its final head.

**Where a question about an upstream is still asked** (it failed, was dropped or
its PR was closed unmerged) and its branch is still on origin, the first,
recommended option is to continue on its current head, named `<branch>@<sha>`.

A `blocked_by` entry `PR-<n>` is a pull request of this repository (`gh pr view <n>`): `met` when merged into
the base, `built, not merged (<head>)` when open (its head is a stack candidate exactly like a done dossier's open PR; merged into
a branch that is not merged yet: that branch), `closed, not merged` when closed unmerged (never met, exit 4: tell the owner),
`not done (missing)` when gh cannot find it.

It prints `<id>: met | not done (<status>) | built, not merged (<branch>) | closed, not merged` per
blocker and exits 4 while any is not `met`; it checks the blocker's branch head
with `git merge-base --is-ancestor <head> <base>` (for a dossier with `batch: X`
the base is `feature/X`, so a blocker of the same batch is met once its head is
in that branch; a deleted branch reads as
merged; a squash-merged blocker whose head is not in the base needs its PR state
checked by hand). On `built, not merged` with no `stack:` line start nothing — no
worktree, no agent —
and report it with the three options: **wait** for the blocker's PR to merge,
**merge its branch** into the build (the build's PR then carries the blocker's
commits until the blocker's own PR merges), or **re-plan without the
dependency**. Under the runner end the turn with the question; log
`BLOCKER-UNMERGED: <id> <branch> not in <base>`.

**On a wait** (the owner's answer, or a `wait` ruling already in the Build log
on a resume), the run parks; it never ends failed. Log `OWNER-RULING: wait for
<PRs>` once, then end the turn with `RUNNER: WAITING merged:<n>[,merged:<n>..]`,
one entry per unmerged blocker's open PR (the PR of the head
`stub_target.py --blockers` printed). The runner polls them with no tokens
spent, the dashboard shows "waiting for PR n to merge", and `PR RESULT <n>:
merged|closed ..` comes back into this session. On `merged`, run the blocker
check again: a PR merged into a branch that is itself not in the base is still
unmerged, so wait the same way on the PR of the branch that now carries it.
When every blocker is `met`, go on with Phase 0 from the contract refresh. On
`closed` (not merged), ask the owner: a closed blocker is a scope question,
never a wait. Interactively, tell the user the PRs to merge and stop.

**Refresh the contract target — a `ready` dossier with `flow: 2`, before the
claim.** The code may have moved since `/plan` checked it. Run, in this checkout (a
`plan-branch=` build: pass the path of the copy you read from that branch,
written to a scratch file, in place of the ID):

```bash
git fetch origin <target>
python3 ${PLUGIN_ROOT}/scripts/plan_flow.py refresh --root <this checkout> \
  --dossier W-NNN --ref origin/<target>
```

- `refresh: clean`, or `refresh: no baseline_commit` → continue.
- `anchor gone …` or `anchor moved? …` lines with exit 0 → the contract
  target holds; log them as `REFRESH: <lines>` and re-check those anchors in
  Phase 1.
- **Exit 3, `contract target changed <path>: <members>`** → code the contract
  names changed after the plan, so the plan is stale: do not build it. Set
  `status: planned`, append `RETURNED-TO-PLAN: contract target changed —
  <the lines>` to `## Build log`, and stop. Under the runner end with
  `RUNNER: REPLAN contract target changed — <paths>`: the runner starts the
  re-plan itself. Interactively, tell the user to run `/plan W-NNN`.

The refresh runs only on a `ready` dossier with `flow: 2` in its front matter
(a fresh build planned by the v9 flow). A dossier without `flow: 2` skips it
and builds as before; a resume (`building`, `review`) is past it.

**Claim it.** Write `updated` and set `status: building` now, before any other
write. Check `worktree` and `branch` in the front matter: if they are already
set and the paths exist, this is a resume, so never delete or force-recreate
one. In committed mode the claim is `X` itself: you cannot write this
checkout's copy, so the `building` write lands in `X`'s copy the moment
Phase 2 makes it, and an existing `../<repo>-<ID>` is the resume signal
whatever this checkout's front matter says.
