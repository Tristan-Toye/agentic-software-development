---
description: >-
  Fix a finished dossier's deferred issues (all, or the selected D-items) in
  one stacked pull request. Small single-package items are implemented
  directly, test first, through the implementer and reviewer flow with no new
  dossier; only items that deserve their own dossier, no longer apply or are
  not worth fixing go to the owner, and dossier items get one concurrent /plan
  each. Started from the dashboard's Deferred tab or `run_dossier.py`.
argument-hint: "<dossier ID, e.g. W-117> [D-1,D-3,...]"
---

# /fix-deferred — fix what the run deferred, in one stacked PR

`$ARGUMENTS` is the dossier ID, optionally followed by a comma-separated list
of D-ids: the items the owner selected. With a list, only those items are in
scope; every other item stays as it is. Refuse when it names no dossier, when
the dossier has no deferred record (`.discovery/deferred/<ID>.yaml`) and its
`## Build log` holds no `DEFERRED:` ledger either (an older run), or when a
listed D-id is not in the record: there is nothing to fix.

The dossier's own copy is on its build branch once `/work-on` removed the
worktree (`git show <branch>:.discovery/dossiers/<file>`); the checked-out
branch has the pre-build copy until the pull request merges.
`${PLUGIN_ROOT}` is this plugin's checkout; under Claude Code take it from
`${CLAUDE_PLUGIN_ROOT}`. The repository's own rules file and `AGENTS.md`
outrank this file's defaults.

Every script this flow uses is in the table under "The commands": call them
exactly as written there and never run `--help` on one (196 `--help` calls in
23 recorded runs cost more than the work they preceded).

Progress posts itself (the plugin's hook). Ask the owner only through
`scripts/ask_owner.py`, as `references/owner-questions.md` says ("The ask policy": design, product or
real uncertainty only, each ask passing `--kind`, never an approval), and never
pick an option of a question you asked. A bug or deferred item is fixed through
the normal flow without asking, unless the fix would change product behaviour
or a contract. Call `phase_checkpoint` at each step below, named
`Fix-deferred — Step <n> — <title>` (`Fix-deferred — Step 2 — Triage`): the
dashboard's Fix deferred issues tab groups the run by these numbers.

## Hand-off to the runner — before anything else

Your first action, before time logging and before you read anything else: run

```bash
python3 ${PLUGIN_ROOT}/scripts/handoff.py --command fix-deferred --root "$PWD" -- <the command's arguments, verbatim>
```

- `HANDED-OFF: <run key> ...` (exit 0): the profile says `command_runs: runner`, and the
  dashboard's background runner now runs this command. Tell the owner that one line and
  where to follow it (the dashboard's Runs and Questions), then end the turn. Do nothing
  more for this command in this session: no investigation, no questions, no edits.
- `RUN-HERE: <why>` (exit 10): go on below in this session. If the arguments held
  `--here`, drop it from them.
- `HANDOFF-FAILED: <why>` (exit 2): tell the owner the line and end the turn. Do not run
  the command here instead; a second run of the same dossier would race the first.

## The commands

`<R>` is the repository's main checkout (the working directory; a run never
edits it), `<WT>` the worktree `fix_deferred_prep.py` prints (the deferred
record is written there, copied in from `<R>` when absent, and goes out with
the branch), `<ID>` the dossier ID, `<DOSSIER>` the
dossier file it names (`.discovery/dossiers/<ID>-*.md` in `<WT>`), `<S>` is
`${PLUGIN_ROOT}/scripts`.

| Work | One call |
|---|---|
| Triage, stacked branch and worktree, change requests, payloads (Steps 1 to 3) | `python3 <S>/fix_deferred_prep.py --root <R> --dossier <ID> [--items D-1,D-3] [--direct D-4] [--report <path>] [--test-command '<cmd>'] [--assign D-n=<package>] [--env-script <file>]` |
| Ask the owner about one `ask` item | `python3 <S>/ask_owner.py ask --root <R> --dossier <ID> --kind design --question $'<decision?>\n**Recommendation:** A — <why>\n- <context>' --option 'A|<label>|<consequence>' --option 'B|…|…' --option 'C|…|…' --recommend A --blocks '<what waits>' --build-log <DOSSIER>` (prints the question id) |
| Wait for the answer, only when nothing else can proceed | `python3 <S>/ask_owner.py wait <question id> --build-log <DOSSIER>` |
| Log a line to the dossier's `## Build log` | `python3 <S>/dossier_edit.py log <DOSSIER> '- DEFERRED-RULING: D-n — <ruling>' '- …'` |
| Read the record | `python3 <S>/build_records.py deferred show <ID> --root <R>` |
| Set an item's state (only when no script above does it) | `python3 <S>/build_records.py deferred set <ID> D-n --state fixing\|fixed\|dossier\|wontfix [--note <sha>] --root <WT> --log <DOSSIER>` |
| Check a change-request document | `python3 <S>/check_crs.py <CRS file>` (drop a demoted one: `--drop CR-2 --out <file>`) |
| Merge the fix packages (Step 4) | `python3 <S>/merge_packages.py --dossier <ID> --worktree <WT> --wave-args <WT>/.agent-staging/payloads/fix-wave.json` |
| Record a review finding this run fixes (Step 5) | `python3 <S>/build_records.py deferred add <ID> --root <WT> --log <DOSSIER> --title '<claim>' --kind <kind> --loc <path:line> --evidence '<text>' --fix '<text>'` |
| Run the proving tests and the touched packages, once | `python3 <S>/run_tests.py --log <WT>/.agent-staging/fix-tests.log --cwd <WT> [--vm <name> --workdir <WT> --env-script <file>] -- <one command naming every proving test and package>`; a run over 10 minutes: add `--detach`, then `python3 <S>/run_tests.py --wait <WT>/.agent-staging/fix-tests.log` |
| Run the round check | `python3 <S>/run_gates.py <gates file> --root <WT> --round --affected-since <fork sha> [--round-tests a,b] [--env-script <file>] [--build-log <DOSSIER>]` (never the full list: the PR's CI is the full verification; gates file: the dossier's `GATES:` line, else `.discovery/analysis/gates-<ID>.txt`) |
| Revert a fix that did not hold | `python3 <S>/safe_revert.py --repo <WT> <path> [<path> …]` (uncommitted), or `git -C <WT> revert --no-edit <sha>` (committed) |
| The worktree's state after the wave | `python3 <S>/git_state.py <WT> --base <base>` |
| Open the PR, close the records, remove the worktree (Step 6) | `python3 <S>/fix_deferred_pr.py --root <R> --dossier <ID> --test 'D-1=<test>' [--test …] --suite '<summary>' --gates '<summary>' [--fixed D-1=<sha>] [--to-dossier D-3] [--dropped D-5] [--dry-run]` |
| Reseal a declared check the PR inherits red (never ask the owner) | `python3 <S>/ci_recover.py prevent --worktree <WT>` before the push when a fix adds a required name; `python3 <S>/ci_recover.py recover --pr <N> --worktree <dossier-branch WT> --branch <dossier branch>` when the only red check is the one the repo declares in `.agentic/ci-recover.json` |
| Wait for the PR's CI and read its failures | `python3 <S>/wait_ci.py --pr <N>` (`--rerun-failed` once for a flaky job; `--log <DOSSIER>` records the run) |
| Plan an item routed to its own dossier (Step 7) | `python3 <S>/run_dossier.py <ID> --root <R> --command plan --items D-n` |

## Steps 1 to 3 — The items, the triage and the stacked branch

Call `phase_checkpoint` for `Fix-deferred — Step 1 — The items`, `Fix-deferred
— Step 2 — Triage` and `Fix-deferred — Step 3 — The stacked branch` (one call
each, as the work below passes them: the dashboard groups by these numbers).

One call does all three; read nothing by hand first:

```bash
python3 ${PLUGIN_ROOT}/scripts/fix_deferred_prep.py --root <R> --dossier <ID> [--items D-1,D-3] --test-command '<cmd>'
```

It reads the record (`.discovery/deferred/<ID>.yaml`), triages, makes the
stacked branch and worktree, logs the lines the dashboard reads
(`DEFERRED-FIX: branch …`, one `DEFERRED-TRIAGE: D-n → direct — …` per direct
item), writes the change-request document and routes it to payloads. Boundary,
blast radius, confidence and effort come from the `/deferred` report when the
runner stored one (`~/.agentic/runs/<repo>.<ID>.deferred.md`, read-only,
`--report <path>` overrides it) and from the record's own fields for an item the
report does not cover; its first line says which (`REPORT: …`). The log lines are
committed through `gate_commit.py` (signed when the repository signs, hooks never
bypassed): a `LOG-COMMIT REFUSED` line means a hook refused, the lines stay
uncommitted in the worktree, and you report it instead of retrying with a bypass.
Pass
`--test-command` unless the dossier's `GATES:` line names the gates file (the
payload's `TEST_COMMAND`); it refuses when there is no record, no dossier or an
unknown D-id: then there is nothing to fix (a run older than the record keeps a
`DEFERRED:` ledger in `## Build log`: `dossier_edit.py section <dossier> 'Build
log' --all`, and the same triage below applies by hand).

**The triage is the script's.** The default is a **direct fix in the stacked
PR**, never asked about: the owner chose to fix these items. The script flags
`ask` only for an item that

- changes an **external contract** (a public signature, documented promise,
  route, schema, event, config key or CLI that other code or people consume),
- has effort `L`, or
- **no longer applies**: the `path:line` it names is gone.

Before any of that, the script settles what is not the owner's to rule on:

- `DROPPED: D-n` — not product code: its evidence points only at
  `.discovery/` or `.agent-staging/` files, or is only a pipeline check's
  output (`validate_pipeline.py`, `check_docs.py`, …). The record says
  `wontfix`; never ask about it. Such an item belonged in the /deferred
  report's footer.
- `COVERED: D-n — W-m (status) cites <ID> D-n` — another dossier already
  carries it. The record says `dossier`; never ask about it.
- `CHECK: D-n — <signals> — otherwise <direct|ask: reason>` — development
  (the base branch, `branches.py get base`; the line names it) changed the anchored lines since the stack base forked from it, or another
  dossier's `anchors:` name the same file (`anchors <path:line>` within 15
  lines; `anchors the same file, <path:line>` elsewhere in it, its nearest
  line: another caller of the same defect is common). Read that commit or
  that dossier's problem section first. Already fixed on development:
  `build_records.py deferred set <ID> D-n --state fixed --note "fixed on development by <PR or sha>" --root <WT>`,
  log `DEFERRED-DROPPED: D-n — fixed on development by <PR or sha>`. Carried
  by that dossier: `deferred set <ID> D-n --state dossier --note "covered by W-m"`,
  log `DEFERRED-TRIAGE: D-n → dossier — covered by W-m`. Neither: treat it
  as the `otherwise` verdict says (a `direct` one is a re-run with
  `--items D-n --direct D-n`). No owner question for the first two.

Read only the `ask` lines of its output. For each, judge whether the script's
reason holds (a `no longer applies` line is a fact; an `external` or `L` line is
yours to confirm in one look at the item). An `ask` item you judge fine to fix
here joins the direct items, no question. Ask the owner only about an item you
would **not** fix here (it deserves its own dossier, it no longer applies, or it
is not worth fixing: the cost or the risk of the change outweighs what it
buys), one `ask_owner.py ask` per item, all together, before Step 4. The
question argues the case in plain sentences: what the item is, and why you
would not fix it in this stacked PR (the contract it crosses, its blast radius,
its effort, what is still unknown, or why it no longer matters). The options
are:

- `A` — your recommendation: its own dossier (log
  `DEFERRED-TRIAGE: D-n → dossier — <reason>; seed: /plan <ID> D-n`), or
  drop it (log `DEFERRED-DROPPED: D-n — <why>`);
- `B` — fix it in this stacked PR anyway: it joins the direct items, and the
  pull request body names any contract it changes;

There is no option to leave an item open: a deferred item is fixed, planned
as its own dossier, or dropped, never kept open past this stub. A ruling that
amounts to "not now" or "later" is a drop: log `DEFERRED-DROPPED: D-n — <the
ruling>` like the drop path in `A`.

Log each question as `DEFERRED-ASKED: D-n <question id>`, and the owner's
ruling once it arrives as `DEFERRED-RULING: D-n — <the ruling in a few words>`
(then the `DEFERRED-TRIAGE:`/`DEFERRED-DROPPED:` line it leads to, if any), so
the dashboard shows where each item stands. A ruling `B` is one more
`fix_deferred_prep.py --root <R> --dossier <ID> --items D-n --direct D-n --test-command '<cmd>'`:
it reuses the branch and worktree (never recreates them), logs only what is
new, and composes that item's payload for one more wave of Step 4.

Go on with the direct items while the questions are open; under the runner,
end the turn with `RUNNER: WAITING <ids>` only when nothing else can proceed.

**Under the runner, Steps 1 to 3 are one stage and Step 4 starts the next.**
After the `Step 3` checkpoint (naming the direct items, the open question ids
and any `UNROUTED:` ruling still owed), end the turn with
`RUNNER: STAGE-DONE Step 3`. Step 4 then starts in a new session that needs only
the run's resume block (the Step 3 checkpoint's summary, which the checkpoint
writes to `.discovery/resume/<run key>.md`) and the files the prep wrote, not
the triage output. In the
recorded runs no stage ended here, so Step 4 began with the triage still in
context: a median 62K tokens in PE against 34K for a new session, and every
Step 4 session that reached the split point had started that way.
The output also gives `UNROUTED: <id> <path> — <why>` when a change request has
no single owning package: rule on those lines only, then re-run
`fix_deferred_prep.py` with `--assign D-n=<package>` (the row in the table; the
prep composes again, you never hand-write an assignment for a later wave).
`GROUPED: <packages> — <path>` lines are information: packages that named the
same file became one package.

## Step 4 — Fix, test first, packages in parallel

Call `phase_checkpoint` for `Fix-deferred — Step 4 — Fix, test first`.

First run `python3 <S>/restore_contract_docs.py --root <WT> --dossier <ID>`, and again with each package worktree `<WT>-<PKG>` as `--root`, so its agents read each contract in the code; a non-zero exit stops the round.

This is /work-on's Phase 4 to 6 machinery without its contract and blind test
authors: two or more fix packages run concurrently in a worktree each and are
merged mechanically, and the merged batch proved once. No phase
file is read:

1. `check_crs.py` on the document: `fix_deferred_prep.py` ran it and printed the
   summary. A `demote` line is a change request missing a field: drop it with
   `--drop` and treat the item as a dossier seed only if it cannot be fixed
   without it.
2. `compose_payloads.py --crs --group-conflicts --package-worktrees` (the prep
   ran it) routed each item to the work package owning its path and wrote one
   `MODE: fix` payload per package, linted, plus the `phase4-wave` args file
   `<WT>/.agent-staging/payloads/fix-wave.json`. **A fix package owns every path
   its CRs name and every proving-test path** (each CR's `Tests:` line), across
   projects. Packages whose CRs name the same file are **grouped into one
   package** (a `GROUPED:` line says which); nothing for you to merge by hand. A
   CR no package owns is an `UNROUTED:` line (above). Two or more packages get a
   worktree `<WT>-<PKG>` each on its own branch (`fix/<ID>-deferred-<pkg>`), forked
   from `<WT>`'s head; one package works in `<WT>`, and a `SEQUENTIAL:` line says
   why more than one does. A payload's `TEST_COMMAND` is cheap: the proving test
   plus compile, lint and the tests of its own package
   (`run_gates.py --round --round-kinds compile,lint --affected-since <fork>`), never
   the full gates. The fix payload is never composed or edited by hand, and never
   passes through your prompt.
3. Call the `phase4-wave` workflow **once**, with `args`
   `{ "manifest": "<that JSON file>", "root": "<WT>", "pluginRoot": "<${PLUGIN_ROOT}, absolute>", "dossier": "<the dossier, absolute>" }` (type no item):
   one implementer per package; the
   spawn guard checks every payload before the launch and `verify_return.py`
   checks every return, so there is nothing to verify by hand. A returned
   implementer's `TOUCHED_BEYOND` path is ruled on by you: never another
   package's owned paths. Never run anything that edits a package worktree
   beside the wave.

   **Rule from the workflow's compact result, never from the files behind it.**
   Never read `fix-wave.json` or a payload back: the prep wrote and linted them,
   and the workflow takes the array as it is. Never `cat` an agent's report
   (`.agent-staging/reports/FIX-*.txt`): the compact result carries the verdict,
   the `RETURNED:` line and an excerpt with every `GAP:` and `CONTRACT-CHANGE:`
   line. Open a report (`report_path`) only for an item whose verdict is not
   `clean`, and then only the part you need (`sed -n` around the line, never the
   whole file). The same holds for `run_tests.py` and `run_gates.py`: read their
   digest, and open the log only where it says `truncated`. In the recorded runs
   these read-backs were about a fifth of everything Step 4 read into context.
4. **Merge the packages** from `<WT>`, one call:

   ```bash
   python3 ${PLUGIN_ROOT}/scripts/merge_packages.py \
     --dossier <ID> --worktree <WT> --wave-args <WT>/.agent-staging/payloads/fix-wave.json
   ```

   It merges each package branch into `<WT>`'s branch, checking each diff
   against the package's owned paths first (the wave file carries them,
   including the proving-test paths), and removes the package worktrees; it has
   nothing to merge when every implementer worked in `<WT>`. A path
   outside the owned ones or a conflict stops with exit 2: you take over (read
   the printed paths, rule, never widen a package silently). A second wave (a
   held-back item, a ruling `B`) is a new `fix_deferred_prep.py` call, a new
   `phase4-wave` call and a new merge.

Each implementer first writes a focused test that fails on the defect (in the
test path it owns), then fixes it, so every item ends with its own proving test
and its own commit (`git_state.py` lists them; the return names each item's
test). It runs only that test, compile, lint and the tests of its own package; **the
round check runs once, below**.

**Prove the merged batch once, after the merge** (never item by item: the
recorded runs spent 146 `run_gates` and 93 `run_tests` calls on per-item
proving). The dossier's `SUITE-COMMAND` and `SUITE:` lines say its suite mode:

- **`stub`** (the integrated suite is deferred to `/stub`): ONE `run_tests.py`
  call whose command runs every item's proving test plus the tests of the
  packages the fixes touched (`--vm` with the dossier's env script when they
  need the VM; `--detach` then `--wait` for a run over 10 minutes), and the
  pull request's CI through `wait_ci.py` (Step 6). Never run the full workspace
  or the `--stack` suite here: that is `/stub`'s job on the release stub. A
  service-backed test may hold the stack lease for its own run, through
  `run_tests.py`.
- **`ci`**: the same one focused local run, and CI is the verdict.
- **`local`**: the same one focused local run. The full `SUITE-COMMAND`
  (`run_tests.py`) runs once, on the final head before Step 6; a failure is
  handled like a red batch below. Under the profile's `tests.full_suite:
  every_round` it is this run instead.

Then ONE `run_gates.py` call, the **round check** (`--round --affected-since
<fork sha>`, `--round-tests` for the new or affected test gates), in `<WT>`:
compile, lint and format, the `[kind: check]` gates, the feature-axis compiles
and the gates whose own files changed. The full gates are never run here; the
pull request's CI is the full verification. When every new test is green, run
the mutation check, then review (under `tests.full_suite: every_round`, and not
under `stub`, run the full service-free suite once first). Later rounds follow
`references/work-on/phase-7.md`, "A round after the first". A red CI job is compared with the
base's CI only when it is doubtful the change caused it; else run that one gate
locally. Every test and gate
run goes through these two scripts, never a script of your own: their result
lines are how the owner's timeline shows the suite. Those runs are also the
evidence Step 5's reviewers get. When the batch is red, read the failure digest
(it names each failing test with its first assertion and `file:line`; open the
log only where it says `truncated`), find which item's change broke it, and
send only that item through one more wave (Step 4.3, with that item's change
request). A suite that stays red after one fix round for an item turns that
item into a dossier seed: revert its commits with `safe_revert.py` (or `git
revert`), log `DEFERRED-TRIAGE: D-n → dossier — fix did not hold`, pass it to
Step 6 as `--to-dossier`, run the batch once more for the rest, and go on.

## Step 5 — Review

Call `phase_checkpoint` for `Fix-deferred — Step 5 — Review`.

Run one review round with the passes `defects` and `reuse`, scoped to
this branch's diff (`<fork>..HEAD` of `<WT>`). A fix is new code: `defects`
reads it against the contract and the criteria, `reuse` against the code that
exists. Compose each pass's payload with
`compose_payloads.py --kind reviewer --set LENS=<pass> --review-base <fork>`
(the same call /work-on's Phase 7 makes), both from one `--batch` file of this round's own
(`references/work-on/phase-4.md`), then call the `phase7-review` workflow **once** with `args`
`{ "manifest": "<batch file>.manifest", "root": "<WT>", "pluginRoot": "<${PLUGIN_ROOT}, absolute>" }`. The script makes one
object per pass; typed by hand, `args` is an array of them, exactly:

```
{ "lens": "defects | reuse", "label": "r1 reuse", "round": 1,
  "payloadPath": "<the linted reviewer final, absolute, under <WT>/.agent-staging/>",
  "payloadSha256": "<its hash>", "reportDir": "<WT>/.agent-staging/reviews" }
```

(Typed by hand, `pluginRoot` is an arg of the `phase4-wave` items only: a `phase7-review` item needs
none, and never a pasted payload.) The workflow keeps each verbatim document in
`reportDir` and returns one structured object per pass: read those, not the
documents. An `OBJECTION-n` is answered as Phase 7 answers one
(`references/work-on/phase-7.md`, "Answer every objection before the fix
round").

Every change request is fixed in this run and lands in this stacked pull
request: a review finding never becomes an open deferred item that holds the
merge and starts another run (the owner's ruling). `review_groups.py --root
<WT> --round <N>` lists the round's requests, proposed as groups of one place:
for each problem (one request, or those of a group that are the same problem):

1. Record it as an item of the deferred list, so the record and the pull
   request body account for it, and mark it `fixing` at once:

   ```bash
   python3 ${PLUGIN_ROOT}/scripts/build_records.py deferred add <ID> --root <WT> --log <DOSSIER> \
     --title '<the CR claim>' --kind <bug|latent-bug|architecture|performance|duplication|ssot|security> --loc '<path:line>' \
     --evidence '<the CR evidence>' --fix '<its Required line>' \
     --boundary '<contract boundary>' --blast-radius '<blast radius>' --source 'fix-deferred review'
   python3 ${PLUGIN_ROOT}/scripts/build_records.py deferred set <ID> D-n --state fixing --root <WT> --log <DOSSIER>
   ```

2. Triage it the way Step 2 triages an item: a direct fix (the usual case),
   or, only when it truly needs one, an owner question or its own dossier
   (`--to-dossier` in Step 6). Never "later".
3. All direct fixes of the round go back through Step 4 together: one wave,
   one merge, test first, then the tests of a later round
   (`references/work-on/phase-7.md`, "A round after the first").

Then run the next review round (`"round": 2`, …) as `phase-7.md`, "A round
after the first", says: check passes on the footprint of the requests fixed.
Repeat until a round returns no change request. A change request that a later round raises
again after its fix was merged did not converge: ask the owner about that one
(Step 2's question form), and never loop on it. Each item fixed here goes to
Step 6 like any direct item (`--fixed D-n=<sha>`), and the pull request body
counts the review rounds and the items they added.

Then hold the branch on the fact gate:
`python3 ${PLUGIN_ROOT}/scripts/fact_gate.py --root <WT> --base <fork> --dossier <DOSSIER>`.
Exit 1 means an item is open: a measured fact on the lines the fixes wrote, a
`NOTICED:` line, an objection of this review, or a contract member whose
signature the code does not carry. Answer each as
`references/work-on/phase-7.md` says ("Answer the measured facts"). A fix that
moved a contract member on purpose is an amendment:
`rf_contract_drift.py --root <WT> --dossier <DOSSIER> --amend --log <DOSSIER>`
writes the signature, and you update the documentation of that member when the
fix moved what it promises.

## Step 6 — The pull request

Call `phase_checkpoint` for `Fix-deferred — Step 6 — The pull request`.

Under the profile's `contract_docs: strip_before_push`, the script refuses
the push while the branch head adds a contract doc comment: run
`strip_contract_docs.py --root <WT> --dossier <ID>`, commit through the hooks,
and call the script again.

One script call pushes the branch, opens the pull request as **a GitHub stack**
with the dossier's own pull request (never as a loose PR), sets its title and
body, closes the items in the record, logs, and removes the worktree:

```bash
python3 ${PLUGIN_ROOT}/scripts/fix_deferred_pr.py --root <R> --dossier <ID> \
  --test 'D-1=<proving test>' --test 'D-3=<proving test>' \
  --suite '<the suite mode and the batch result>' --gates '<the gates result>' \
  [--fixed D-1=<sha>,D-3=<sha>] [--to-dossier D-2] [--dropped D-5]
```

Run it once with `--dry-run` only when you doubt an input. Without `--fixed`,
every direct item counts as fixed at the branch head; give each item's own
commit sha when you have it. It does what this step always required:

- the link is `gh stack link --open --base <the dossier PR's base> <dossier PR
  number> fix/<ID>-deferred` (bottom to top; `--open` marks them ready, because
  the merge queue refuses a stack with a draft in it), **never without
  `--base`**: without it, linking moves the dossier's PR to the repository's
  default branch, so a code PR would skip the stub. When the dossier's PR is
  already merged there is no stack to join: it opens the PR against the base
  from Step 3. Under the profile's `delivery.tests_pr: stacked` the dossier has
  an open tests PR (`tests_pr:`) on top of its PR: the fix branch stacks on the
  **tests branch** (Step 3 forks from it) and the link is `... <dossier PR
  number> <tests PR number> fix/<ID>-deferred`;
- the title is `fix(<ID>): deferred issues D-…`; the body has one row per item
  (D-ID, kind, title, `fixed (<sha>)` or `→ dossier (/plan <ID> D-n)`), each
  fixed item's proving test, and the gates and suite summary; the owner's
  Merge button merges the whole stack at once (`gh stack merge`);
- `build_records.py deferred set` for every item (`fixed` with the sha,
  `dossier`, `wontfix`; `fixing` was set at the triage), the build log lines
  `DEFERRED-FIXED: D-n <sha>` and `DEFERRED-FIX: PR <url> — fixed <n>, to
  dossier <m>`;
- the worktree is removed once the pull request URL is in hand.

**A run that fixed nothing in code** (every selected item is only `wontfix`,
routed to `dossier`, or found already fixed) opens no fix PR, and its record
change sits in a commit on `fix/<ID>-deferred`, whose PR may be merged: nobody
would push it. Call the script with `--record-only` instead (no `--test`, no
`--suite`, no `--gates`; `--fixed D-n=<where it is already fixed>`):

```bash
python3 ${PLUGIN_ROOT}/scripts/fix_deferred_pr.py --root <R> --dossier <ID> --record-only \
  [--fixed D-1='fixed on development in <sha>'] [--to-dossier D-2] [--dropped D-5]
```

It cuts `docs/<ID>-deferred-record` fresh from the base of Step 3 (never a
branch whose PR is merged), commits only the `.discovery/` record and build log
lines, pushes, opens a small PR against that base and removes both worktrees.
The branch starts with `docs/` because some repositories accept only such
heads. Without `--record-only` the script refuses a run with no fixed item.
Run `wait_ci.py --pr <N>` on it as below; a run that did open a code PR never
uses it, the record rides in that PR.

Under `stub` and `ci` mode, wait for the PR's CI with `wait_ci.py --pr <N>`
after it (the number is in the printed URL): green ends the step; a red job
is read through its digest and goes back through Step 4 once. Exit 9 (no check
ran: a workflow that triggers only for another base branch reports its jobs as
skipped) is no verdict: run the full gates list once on the head
(`run_gates.py <gates file> --root <WT>`), and never log that CI run as green.
A red job that is the
repo's declared recovery, inherited from the dossier branch (sealed backup lacking a
name the dossier made required), is not Step 4 work and not an owner question:
`ci_recover.py recover` reseals on the dossier branch and pushes; wait again.

A red test that the dossier's own PR fails too, and that no fix in this stack
caused, is also inherited and also not an owner question. Typically a stub merge
outdated a pin, such as a count or a list. The merge queue waits for green checks
on **every** PR of the stack, not only on its top, so a fix on the deferred
branch alone leaves the stack unmergeable. When the fix is mechanical (it
changes no behaviour and no contract), commit it on the dossier branch in the
dossier's worktree with hooks on, push, and wait for CI on both PRs. Log
`DEFERRED-INHERITED: <test> — fixed on <dossier branch> <sha> (<cause>)`. Ask
the owner only when the fix would change behaviour or a contract.

## Step 7 — Plan the items routed to their own dossier

An owner-ruled `DEFERRED-TRIAGE: D-n → dossier` is also picked up by the
runner's auto-work tick when this step did not plan it (references/runner.md,
Follow-up dossiers); any other follow-up that needs its own dossier is logged
as `FOLLOW-UP-DOSSIER: <key> — <summary>; seed: <description>`, never free text. With `auto_work.followups: approve` in the repository profile the marker only proposes a dossier: automatic work asks the owner, and only the owner's approval starts the plan run (`references/formats/repo-profile.md`).

Call `phase_checkpoint` for `Fix-deferred — Step 7 — Plan the routed items`.

Every item logged `DEFERRED-TRIAGE: D-n → dossier` (the owner ruled it, or a
fix that did not hold) gets its dossier planned now, not left as a seed. One
`/plan` run per item, all at once, each a session of its own under the
runner (`/plan` spawns its own reviewer and scouts, which a sub-agent cannot):

```bash
python3 ${PLUGIN_ROOT}/scripts/run_dossier.py <ID> --root <repo> --command plan --items D-n
```

Each runs `/plan <ID> D-n` in the background under `<repo>.<ID>.plan-D-n`,
mints its own dossier id (atomically, so concurrent planners never collide),
asks the owner through `ask_owner.py`, and writes
`DEFERRED-SOURCE: <ID> D-n` in the new dossier's build log, which links the
item to it on the dashboard. Before starting them:

- Skip an item that already has its dossier: a `DEFERRED-DOSSIER: D-n →`
  line here, or a dossier whose build log names `DEFERRED-SOURCE: <ID> D-n`.
- An item that is the same issue as another dossier's item (its seed names
  `/plan <other> D-m`) is planned once, from that source; log
  `DEFERRED-SAME: D-n = <other> D-m` here, and the dashboard follows the link.
- Log `DEFERRED-PLANNING: D-n → <repo>.<ID>.plan-D-n` for each run started.

The planners are separate runs: this one does not wait for them. Under the
runner, end with `RUNNER: DONE`.

## Rules

- Never widen a fix past its item. What you notice on the way becomes a new
  `NOTICED:` line, not a change.
- Never change an external contract to make a fix fit, unless the owner
  ruled `B` for that item; then the pull request names the change.
- Never fix an item outside the owner's list when a list was given.
- The dossier's own pull request is never edited, rebased or merged by this
  command. The stacked pull request is the only thing it opens, and the
  owner merges it. When that pull request conflicts (it is the stacked one's
  parent, so GitHub starts no CI on the child), the runner starts the
  resolve-merge run for it and waits; do not resolve it, and do not ask the
  owner how to bring it up to date: wait for the CI verdict, and on a
  `never-started` naming the parent end with `RUNNER: FAILED CI not started
  on PR <n>: its parent PR still conflicts`.
- Packages run concurrently, each in its own worktree; packages that name the
  same file are one package. The implementer runs its proving test, compile, lint
  and its package's tests only; the round check runs once, in Step 4's batch.
- Prove the merged branch once, after the merge: one `run_tests.py` call and one
  `run_gates.py --round` call per batch, never one per item. A script prints what it
  decided: read its output, do not re-derive it with `cat`, `grep` or `--help`.
