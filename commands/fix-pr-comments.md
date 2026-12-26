---
description: >-
  Address the unresolved review threads on a dossier's open pull request, and
  the owner's findings files (`--findings`): triage each one, bot findings
  included (fix, reply with a reason, or escalate), fix the kept ones through
  the implementer and reviewer flow, reply and resolve on each thread, and close
  each finding in a report. Never resolves a thread it did not fix or answer,
  never force-pushes, never merges.
argument-hint: "<PR number or dossier ID> [dossier ID] [--findings <path> …]"
---

# /fix-pr-comments — answer the review threads and findings on an open pull request

`$ARGUMENTS` is the pull request number or the dossier ID, optionally followed
by the dossier ID, and `--findings` with one or more files. With a number and no
ID, take the ID from the PR's head branch name; with an ID, take the number from
the dossier's `pr:`. Refuse when the PR is not open
(`gh pr view <n> --json state,headRefName,baseRefName,url`), or when no dossier
matches: the fix flow composes its payloads from the dossier.

A **thread** is a review thread of the PR. A **finding** is one entry of a
`--findings` file. A run covers the unresolved threads and, with `--findings`,
every finding.

`${PLUGIN_ROOT}` is this plugin's checkout; under Claude Code take it from
`${CLAUDE_PLUGIN_ROOT}`. The repository's own rules file and `AGENTS.md`
outrank this file's defaults. This is Phase 9's "review comments are new
work" (`references/work-on/phase-9.md`, step 5), run on request.

Ask the owner only through `scripts/ask_owner.py`, under
`references/owner-questions.md` "The ask policy": design, product or real
uncertainty only, each ask passing `--kind`.

`<R>` is the main checkout, `<WT>` this run's worktree, `<DOSSIER>` the
dossier file in `<WT>`, `<S>` is `${PLUGIN_ROOT}/scripts`.

**Two PRs under `delivery.tests_pr: stacked`.** A dossier has a functional PR
(`pr:`) and a tests PR (`tests_pr:`, base = the functional branch). The run takes
either number and covers **both**: fetch the threads of each (Step 1 once per PR),
triage them together, and fix each in the branch that owns it: a thread on a test
file (`TESTISH` path) is a commit on the tests branch, any other a commit on the
functional branch. After a functional fix, merge the functional branch into the
tests branch (`git merge`, never a rebase) so the tests PR keeps holding it, then
push both with a plain push. Reply on, and resolve, each thread on the PR it came
from. A tests-branch fix never adds a test file to the functional branch.

## Step 1 — Fetch the unresolved threads and list the findings

`gh pr view` does not show whether a thread is resolved; use GraphQL:

```bash
gh api graphql -F owner='{owner}' -F repo='{repo}' -F pr=<n> -f query='
query($owner: String!, $repo: String!, $pr: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $pr) {
      reviewThreads(first: 100) {
        nodes { id isResolved isOutdated path line
          comments(first: 20) { nodes { author { login __typename } body url } } }
      }
    }
  }
}' --jq '.data.repository.pullRequest.reviewThreads.nodes[] | select(.isResolved == false)'
```

No unresolved thread and no `--findings`: say so and stop. Keep each thread's
`id`: the reply and the resolve need it.

**Findings files** are free-form markdown; a good one gives each finding an id, a
`path:line` or a screen name, what is wrong and what is expected. Read each file
whole. Make Step 3's worktree, then write one list,
`<WT>/.agent-staging/findings/<ID>-<yyyymmdd-hhmm>.list.md`, one row for each
finding, each cell on one line and a `|` in it written `\|`:

```
| id | location | finding | triage |
|---|---|---|---|
| D1 | src/flush.py:41 | a second flush drops the batch; both must be written | fix |
```

The id is the file's own (`D1`, `CR-3`), prefixed with a short tag of its file
when two files reuse ids; a finding with none is `F-<n>`, numbered in file order.
`location` is a `path:line`, or the screen name until triage finds the line. Step
2 fills `triage`. A list of these files that is already there is kept, ids
included. Name a file that holds no finding in the report; when none holds one,
write no list and skip Step 6.

## Step 2 — Triage each thread and finding

Read the whole thread, not only its first comment. A thread opened by a bot
(`author.__typename` is `Bot`: Aikido and other security or code-scanning
bots) is triaged like any other, on the same evidence bar: open the code it
points to and decide whether the finding is real. Each thread gets one
verdict:

- **Fix** — the comment asks for a change inside this PR's scope that changes
  no product behaviour and no external contract. The usual case.
- **Reply with a reason** — a question, a comment the code already answers,
  an outdated thread (`isOutdated`) whose point no longer applies, or a
  request that is wrong. The reply cites the evidence (`path:line`, a test, a
  commit). An approval or acknowledgement with nothing to do gets no verdict
  and stays as it is. A **bot false positive** is this verdict: the reply
  names why the finding does not apply, with `path:line` evidence (the input
  is validated at `<site>`, the path is a constant, the sink is not
  reachable). A bot finding that is real (a vulnerable dependency this PR
  added, a missing authorization check, an unsafe path) is a **fix**, however
  the bot phrased it.
- **Escalate to the owner** — the fix would change product behaviour or an
  external contract, or the comment conflicts with the dossier's contract.
  One `ask_owner.py ask --root <R> --dossier <ID> --kind product --question $'<decision?>\n**Recommendation:** A — <why>\n- <context>' --option 'A|<label>|<consequence>' --option 'B|…|…' --recommend A --blocks '<thread url>'`
  per thread. The thread waits for the ruling, then becomes a fix or a reply.
  A fix that the owner ruled in moves the contract: Step 4 amends the contract
  before any code changes.

A finding is not held to that bar: the owner has already decided. Its `triage`
in the list is `fix`, and it is built as written, also when it changes product
behaviour, a contract member or an acceptance criterion. The exceptions:

- `answer` — it asks for no change, or what it expects already holds; the
  closure report cites the `path:line`.
- `escalate` — two findings contradict each other, or it cannot be carried out
  as written. The question says why, with `path:line`, and `--blocks` names the
  finding ids.

## Step 3 — A fresh worktree on the PR's head

Never reopen the worktree that produced the PR. `git fetch origin
<head branch>`, then `git worktree add ../<repo>-<ID>-pr<n> <head branch>`
from `<R>`. One that an earlier start of this run left is reused. Record the head
sha as `<fork>`.
Then run `python3 <S>/restore_contract_docs.py --root <WT> --dossier <ID>`, so this round's agents read each contract in the code; it does nothing under `contract_docs: persistent`, and a non-zero exit stops the round.

## Step 4 — Fix the kept threads

1. **A fix that moves the contract is an amendment first.** A thread that the
   owner ruled into a fix, or a finding, may change a contract member or a
   behaviour that the dossier promises. Before any code changes: amend
   `## Contract` and each acceptance criterion that the change makes stale, log
   `CONTRACT-AMEND: <members and criteria>`, and have the tests of the amended members written, as
   `/work-on` does for an amended objection
   (`references/work-on/phase-7.md`, "Answer every objection before the fix
   round"). The implementer then builds against the amended contract, and the
   review of item 7 reads the fix against it.
2. Write one change request per kept thread and finding in one document under
   `<WT>/.agent-staging/`, in the fields `check_crs.py` checks. The
   `Observed` field quotes the comment and names its URL, or quotes the finding
   and names its id. Each carries a `Commit` line: a thread has `its own commit`;
   a finding has `one commit for all findings of this package, its message naming
   their ids`. A finding that is a defect in behaviour, where a test can show it,
   also has a `Tests:` line with the test file, and `Required` asks for that test
   to fail first. Run
   `python3 <S>/check_crs.py <CRS file>`; a demoted request goes back to
   Step 2 as a reply or an escalation. A finding's request is never demoted
   away: fill the field it misses.
3. Compose one implementer fix payload per owning package:
   `python3 <S>/compose_payloads.py --kind implementer --set MODE=fix --dossier <DOSSIER> --root <WT> --out <WT>/.agent-staging/payloads/pr-wave.json --crs <CRS file> --group-conflicts --package-worktrees`.
   An `UNROUTED:` line needs your ruling and a re-run with `--assign`. Two or
   more packages with no path in common get one worktree each and run
   concurrently; one package works in `<WT>`, and a `SEQUENTIAL:` line says
   why more than one does.
4. Call the `phase4-wave` workflow once with `args`
   `{ "manifest": "<that args file>", "root": "<WT>", "pluginRoot": "<${PLUGIN_ROOT}, absolute>", "dossier": "<the dossier, absolute>" }`: one implementer
   per package takes all of its threads and findings. Each implementer writes a
   failing test where a comment or finding names a defect, fixes it, and makes
   **one commit per thread** and one for the package's findings.
5. Merge the packages:
   `python3 <S>/merge_packages.py --dossier <ID> --worktree <WT> --wave-args <WT>/.agent-staging/payloads/pr-wave.json`.
6. Prove the batch once:
   `python3 <S>/run_gates.py <gates file> --root <WT> --round --affected-since <fork>`,
   plus one `run_tests.py` call over the proving tests. A failure that no
   package showed alone is two fixes meeting: a change request, back through
   step 3.
7. Two review passes read the diff `<fork>..HEAD`: compose one payload for
   `defects` and one for `reuse` with
   `compose_payloads.py --kind reviewer --set LENS=<pass> --review-base <fork>`,
   both from one `--batch` file of this round's own (`references/work-on/phase-4.md`), then call the `phase7-review`
   workflow once with `args`
   `{ "manifest": "<batch file>.manifest", "root": "<WT>", "pluginRoot": "<${PLUGIN_ROOT}, absolute>" }`. A fix is new code: `defects`
   reads it against the contract and the criteria, `reuse` against the code that
   exists. A change request goes back through this step (those of a
   group of `review_groups.py --root <WT> --round <N>` that are the same problem as
   one request that names each id), its later
   rounds as `references/work-on/phase-7.md`, "A round after the first", says;
   one that returns after its fix is an escalation, never a loop. An
   `OBJECTION-n` is answered as Phase 7 answers one.

   With findings, the `defects` payload also takes
   `--set FINDINGS=<list file>` and `--set SCOPE=<the files of
   git diff --name-only <fork>..HEAD>`, and its result holds a `findings` verdict
   for each `fix` row: `closed`, `not closed` or `fix wrong`. A `not closed` or
   `fix wrong` goes back through this step once, with the reviewer's reason in
   its change request. The same finding a second time is one
   `ask_owner.py ask` as in Step 2, never a third fix: its report row is
   `escalated: <question id>` and keeps that verdict, so Step 6 stays open: end
   the turn waiting on the question (Step 7).

   When the owner rules on an escalated finding, carry the ruling out and run
   Step 6 again. A ruling for a change goes through this step from item 1. A
   ruling to keep the code or drop the finding makes its row `answered: <ruling>
   (<question id>)` with verdict `-`.
8. Hold the batch on the fact gate:
   `python3 <S>/fact_gate.py --root <WT> --base <fork> --dossier <DOSSIER>`.
   Exit 1 means an item is open: a measured fact on the lines the fixes wrote
   (a rule switched off, a copied function, a dropped result), a `NOTICED:`
   line, an objection of item 7, or a contract member whose signature the code
   does not carry. Answer each as `references/work-on/phase-7.md` says
   ("Answer the measured facts"). A `contract-drift` item that an earlier run
   left is answered here too: one `rf_contract_drift.py --amend` call writes
   them all.

## Step 5 — Push, reply, resolve

Push with a plain `git push`. Never force-push: the reviewer's comments
anchor on the published commits. Wait for CI with
`python3 <S>/wait_ci.py --pr <n> --log <DOSSIER>`; a red check from a fix
goes back to Step 4.

Then, per thread:

- **Fixed**: reply with the commit sha and one line on the change, then
  resolve the thread.
- **Answered**: reply with the reason. Resolve it only when the reply settles
  the point with evidence (outdated, already fixed in `<sha>`); a
  disagreement stays open for the reviewer. A bot thread answered as a false
  positive is resolved with its reply: no person is waiting on it, and an
  unanswered bot thread reads as an ignored finding.
- **Escalated and still open**: no reply and no resolve.

```bash
gh api graphql -F id=<thread id> -F body='<reply>' -f query='
mutation($id: ID!, $body: String!) {
  addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $id, body: $body}) { comment { url } }
}'
gh api graphql -F id=<thread id> -f query='
mutation($id: ID!) { resolveReviewThread(input: {threadId: $id}) { thread { isResolved } } }'
```

## Step 6 — Close the findings

Only with `--findings`.

1. **Screenshots.** When the profile turns `features.proofs` on and a fix changed
   a file of a screen, capture again only the flows that show a changed screen:
   copy those flows of `<R>/.discovery/proofs/<ID>/steps.json` to
   `steps.findings.json` beside it, run
   `python3 <S>/proof_run.py capture --root <WT> --dossier <ID> --phase after --steps <that file> --out <R>/.discovery/proofs/<ID>/findings`
   and `python3 <S>/proof_run.py verify --root <WT> --dossier <ID> --bundle <that folder>`,
   and name the folder in the report of Step 7. This does not update the PR's
   `## Proofs` section: say in that report that its images of those screens are
   the old ones.
2. **Closure report.** Beside the list, as `<same name>.closure.md`, one row for
   each finding of the list:

   ```
   | id | outcome | test | verdict |
   |---|---|---|---|
   | D1 | fixed 1a2b3c4 | tests/test_flush.py::test_second_flush | closed |
   ```

   `outcome` is `fixed <commit>`, `answered: <reason>` or `escalated: <question
   id>`; `test` names the test that shows the finding, or `none: <why>`;
   `verdict` is the reviewer's, `-` for a row with no fix.
3. **Check it.**
   `python3 <S>/findings_closure.py --list <list> --report <report> --root <R> --dossier <ID>`
   copies both files to `<R>/.discovery/reviews/<ID>/owner/` and exits 1 while a
   finding is open. The run is not done before it exits 0.

## Step 7 — Report

Remove the worktree with
`python3 <S>/remove_worktree.py --root <R> <WT>`; keep it while Step 6 is open.

The threads fixed (with commit sha), answered, escalated and left as they
were; the findings by outcome and the closure report's path; the CI result; the
PR URL. Under the runner, end with `RUNNER: DONE`, or `RUNNER: WAITING <ids>`
while an escalation is open.

## Rules

- Never resolve a thread you did not fix or answer. Never resolve a bot
  thread without a reply that cites the code.
- Never force-push, amend or rebase a published commit.
- Never merge, close or approve the pull request.
- Never widen a fix past its thread or finding. Name what you notice on the way in the
  report; do not change it.
