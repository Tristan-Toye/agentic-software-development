---
description: >-
  Address the unresolved review threads on a dossier's open pull request:
  triage each thread, bot findings (Aikido, code scanning) included (fix,
  reply with a reason, or escalate to the owner),
  fix the kept threads through the implementer and reviewer flow with one
  commit per thread, reply on each thread with the commit, and resolve it.
  Never resolves a thread it did not fix or answer, never force-pushes,
  never merges.
argument-hint: "<PR number, e.g. 431> [dossier ID, e.g. W-128]"
---

# /fix-pr-comments — answer the review threads on an open pull request

`$ARGUMENTS` is the pull request number, optionally followed by the dossier
ID. Without an ID, take it from the PR's head branch name. Refuse when the PR
is not open (`gh pr view <n> --json state,headRefName,baseRefName,url`), or
when no dossier matches: the fix flow composes its payloads from the dossier.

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

## Step 1 — Fetch the unresolved threads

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

No unresolved thread: say so and stop. Keep each thread's `id`: the reply
and the resolve need it.

## Step 2 — Triage each thread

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

## Step 3 — A fresh worktree on the PR's head

Never reopen the worktree that produced the PR. `git fetch origin
<head branch>`, then `git worktree add ../<repo>-<ID>-pr<n> <head branch>`
from `<R>`. Record the head sha as `<fork>`.

## Step 4 — Fix the kept threads

1. Write one change request per kept thread in one document under
   `<WT>/.agent-staging/`, in the fields `check_crs.py` checks. The
   `Observed` field quotes the comment and names its URL. Run
   `python3 <S>/check_crs.py <CRS file>`; a demoted request goes back to
   Step 2 as a reply or an escalation.
2. Compose one implementer fix payload per owning package:
   `python3 <S>/compose_payloads.py --kind implementer --set MODE=fix --dossier <DOSSIER> --root <WT> --out <WT>/.agent-staging/payloads/pr-wave.json --crs <CRS file> --group-conflicts --package-worktrees`.
   An `UNROUTED:` line needs your ruling and a re-run with `--assign`.
3. Call the `phase4-wave` workflow once with that args file. Each implementer
   writes a failing test where the comment names a defect, fixes it, and makes
   **one commit per thread**.
4. Merge the packages:
   `python3 <S>/merge_packages.py --dossier <ID> --worktree <WT> --wave-args <WT>/.agent-staging/payloads/pr-wave.json`.
5. Prove the batch once:
   `python3 <S>/run_gates.py <gates file> --root <WT> --round --affected-since <fork>`,
   plus one `run_tests.py` call over the proving tests.
6. A reviewer lens re-checks the diff `<fork>..HEAD`:
   `compose_payloads.py --kind reviewer --review-base <fork>` per lens (`style`,
   and `architecture` when a fix crossed a package), then the `phase7-review`
   workflow once. A change request goes back through this step; one that
   returns after its fix is an escalation, never a loop.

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

Remove the worktree with
`python3 <S>/remove_worktree.py --root <R> <WT>`.

## Step 6 — Report

The threads fixed (with commit sha), answered, escalated and left as they
were; the CI result; the PR URL. Under the runner, end with `RUNNER: DONE`,
or `RUNNER: WAITING <ids>` while an escalation is open.

## Rules

- Never resolve a thread you did not fix or answer. Never resolve a bot
  thread without a reply that cites the code.
- Never force-push, amend or rebase a published commit.
- Never merge, close or approve the pull request.
- Never widen a fix past its thread. Name what you notice on the way in the
  report; do not change it.
