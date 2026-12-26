<!-- /work-on, Phase 7. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Contract, Build log -->

## Phase 7 — The review cycle: the passes, concurrently

### Rules that hold in this phase

- **The green suite is the invariant during review.** Every change request is
  behaviour-preserving under it; a red test after a fix means the fix was
  wrong, never that the test was. (Phase 7)

- **Reviewers reply; you write.** They have no write tools. Each change
  request becomes one `## Build log` ledger line. Each kept `CR-n` section
  goes to the fix implementer as the reviewer wrote it. A script writes each
  objection to the build log, and no implementer gets one.

- **You detect review conflicts; you rule the low-impact ones, the owner the rest.** You are the only party
  who sees every return.

- **A script says when the review is complete, never your reading of the
  returns.** `review_shards.py --coverage` counts the passes. `fact_gate.py`
  holds the measured facts, the `NOTICED:` lines and the objections. The PR
  gate runs both again, so a line you write cannot stand in for either.

- **After a mid-run sync, `<baseline>` is the `<sha>` of the newest `SYNC:
  merged <target>@<sha>` line**, else the dossier's `baseline_commit`: from
  `baseline_commit` the range also holds the files the target merged in. The
  scripts given the dossier or `--review-base` move the base themselves;
  `stale_names.py` and a typed `git diff` need the `<sha>`.

- **A merge or a fix round never owes a new sweep** (below, "A round after
  the first"). The coverage of the passes already returned stands.

**Spawning and workflows.** The rules for spawning an agent and for the two plugin
workflows are in `phase-4-conditional.md`: `ref_section` with `phase-4-conditional` and the headings
"Spawning under Claude Code" and "Under Claude Code — two workflows".

**Delegation and its size gates** are in `phase-2.md`: `ref_section` with `phase-2`
and the headings "Delegation — mechanical work only, evidence never verdicts" and "The gate table".

**Shard the scope, once per sweep.** Run `python3
${PLUGIN_ROOT}/scripts/review_shards.py --root X --base <baseline> --out
<X>/.agent-staging/reviews/shards.json --log <live dossier>`. It splits the
changed files into shards of at most 25 files and 1,500 added lines (the
profile's `review.shard_files` and `review.shard_lines`), names the passes due
on each shard, and appends the plan to `## Build log` as one `REVIEW-SHARDS:`
line. A reviewer reads once and has a fixed number of steps, so one spawn reads
one shard; a change within the limits is one shard, composed the same way. This
plan is the one file list of the review: never make a second one by hand.

**A pass is one reviewer with a focus**, a list of question sets. The
profile's `review.depth` names the layout. `standard`, the default, is one
`defects` pass per shard (`correctness`, `security`, `performance`) and, because
a copy, a second source or a broken journey crosses shards, passes over the
whole change: `reuse` (`architecture`, `simplicity`) and one `journey` pass
(`journey`, `ux`) per journey of `## Proof scenario`, at most four; a change of
one shard gets one `whole` pass for both. `deep` is `defects`, `architecture`,
`simplicity` and `surface` on each shard. The tables are
`review_shards.LAYOUTS` and `ACROSS`: never name a pass or a set that they do
not hold.

**The blast radius of a shard is its files plus their direct callers.**
`compose_payloads.py --review-base <baseline> --review-shard
<shards.json>:<n>` writes the shard's files into `SCOPE`, each with the lines
the change wrote, and narrows `SIGNALS` and `DIFF` to them; a `SCOPE` typed by
hand is refused. Add the direct callers of the members the shard changed, one
hop, with one `--scope-add '<path:line> (caller)'` each, the same list on
every pass of the shard. `blast-radius-scout` lists them for a shard of more
than five files (one spawn per shard, all in one message); below that, run
`code_callers` on the changed, exported members yourself. Log the gate
decision either way. `SCOPE` is a **location list**. Every pass also gets what
it reviews as a file (`DIFF`), what the change is for (`BRIEF`) and the dossier
without its build log (`DOSSIER`); `--review-base` writes all three. A pass over
the whole change takes no `--scope-add`. No reviewer reads `git log`, the build
log or another reviewer's result.

**Stale names.** When the change removed or renamed a constant, type or function, run
`python3 ${PLUGIN_ROOT}/scripts/stale_names.py --root X --base <baseline>`: it lists the comments and
`.md` lines that still name a removed definition (LRN-0069); reword each onto what holds the value now.

**Mark the signals, once per sweep.** Run `python3 ${PLUGIN_ROOT}/scripts/review_signals.py
--root X --base <baseline> --log <live dossier>`, which appends its three summary lines
(`FAILURE-SIGNALS:`, `LOG-SIGNALS:`, `SECURITY-TRIGGERS:`) to `## Build log` as they print. Compose every pass
payload with `--review-base <baseline>`: `SIGNALS` is then filled by the same script, as
current-state locations in the payload's shard, and you never retype it. A check round carries no `SIGNALS`.

**Audit the dependencies when a lockfile changed.** When
`SECURITY-TRIGGERS:` (above) lists the `deps` category for a lockfile
(`pnpm-lock.yaml`, `package-lock.json`, `yarn.lock`, `Cargo.lock`,
`poetry.lock`, `uv.lock`, `go.sum`), run the repository's own audit
command (`pnpm audit --json`, `npm audit --json`, `cargo audit --json`,
`pip-audit -f json`, `govulncheck`; the one its CI or `AGENTS.md` names) on
the head and on a checkout of the baseline, and compare the advisory IDs.
Log `DEP-AUDIT: new <n> — <id> <package>@<version> <severity>; …` for the
advisories only the head has, or `DEP-AUDIT: none new (<n> already on the
base)`; `DEP-AUDIT: skipped — <reason>` when the tool or the network is
missing. A new advisory at high or critical severity on a package this change
added or bumped is a blocker: move to a version without it, or drop the
package; the PR description names every new advisory it ships. An advisory
the base already has is not this change's, and goes to the PR description's
one-line note only. The audit never blocks on the base's advisories.

**Build the context map, once per sweep.** `compose_payloads.py --review-base
<baseline>` runs `review_context.py` for the first pass and reuses its file for
the others and for later rounds while the scope files are unchanged: one file
of pointers (diagrams, product-model sections, learned rules, earlier review
rulings, surviving mutants, measured facts) that every pass gets as
`CONTEXT_MAP`, with the map of the whole change: each shard, its files, and
per file the added lines and the members added or changed. Log its summary line once: `python3
${PLUGIN_ROOT}/scripts/review_context.py --root X --dossier <live dossier>
--base <baseline> --log`. A part it could not compute says `skipped` with the
reason; that never blocks the round.
Its measured facts include `rf_cochange.py`: the files that usually change with a
changed file and did not, a reason to look and never a verdict.
They include `rf_duplicates.py`: copied blocks, and, in TypeScript, JavaScript, Python,
Rust and C#, repeated expressions and object literals on the lines this change wrote. The
repeats are a second group with their own line limit, most places this change wrote first. The
check does not find a rule that code states inline although a predicate already
answers it (`isAllowedPair`): that stays the reviewer's judgement.

**Answer the measured facts, once per sweep and again at the exit.** Run
`python3 ${PLUGIN_ROOT}/scripts/fact_gate.py --root X --base <baseline>
--dossier <live dossier> --crs <X>/.agent-staging/reviews/r1_facts.md --log`.
It measures, on the lines this change wrote, what a reviewer would otherwise
have to notice (a rule switched off, a value list or a function that now
exists twice, a copied block, an export nothing reads, a dependency nothing
imports, a dropped result, a function past the length limit of the profile's
`review.function_lines`, a new name that a sibling dossier's branch adds too).
Run it before the first pass is composed; the context map lists its open measured
facts as known items, so no pass spends its read on them. It reads every
`NOTICED:` line that names a file of the change (a line number more than three
lines from every hunk, at every commit of the change, is pre-existing: `PRIOR`,
not blocking), every `OBJECTION:` line a review pass filed, and every ledger line whose triage set a request aside.
It compares each member of `## Contract` with the code, because a signature
that changed after the merge is a contract change nobody recorded.
Before the first
run, log each problem in this change's code that you saw in Phases 4 to 6
and have not logged (`NOTICED: <path:line> — <kind> — <issue>`): its fix then
joins this round's fix spawn, never a late one. Exit 1 means an item is open:

- **An open measured fact is a blocker of this round.** The `--crs` document
  joins the fix round's `--crs` list beside the review documents; its `r1
  facts:` ledger lines are already written.
- **An open `noticed` item is triaged like a change request** (below). For
  each blocker, run the command again with `--fix-noticed '<key>'` (the key as
  its `OPEN` line prints it): the script adds the item to the `--crs` document
  and writes its ledger line. After the fix commit, once you have seen that it
  fixes the item, run `noticed_log.py --root <X> --dossier <dossier>
  --noticed-fixed '<key>' --commit <sha>`: it writes the `NOTICED-FIXED:` line in
  the words of the commit's subject. It refuses a commit that does not change the
  file the key names; when the fix is in another file, write the line yourself:
  `NOTICED-FIXED: <path:line> — <commit> <what changed>`.
- **Rule an item only when no change is the right answer**: the code is
  right as it is, the owner accepted it, or a tracked follow-up owns it. One
  line each: `FACT-RULED: <kind> <key> — <tag>: <reason>`. The script prints the key, and refuses a tag that is not for the
  kind or a reason that does not name what the tag needs.
- **An open `sibling-name` item is yours to answer**, as no fix spawn sees
  their branch: rename when the two are different things; when they are the
  same, reuse theirs, ruled `follow-up` with their dossier id until it is in.
- **An open `objection` item has its own answers** (below, "Answer every
  objection before the fix round").
- **An open `set-aside` item is a request you classed `follow-up` or
  `escalate` and did not log.** Its answer is the `NOTICED:` line that names
  its id (below, "Triage every accepted CR").
- **An open `contract-drift` item is a member whose signature the code does
  not carry.** Find the commit that moved it. When a ruling of yours or an
  amended objection asked for the change, the code is right: run `python3
  ${PLUGIN_ROOT}/scripts/rf_contract_drift.py --root X --dossier <live
  dossier> --amend --log <live dossier>`. It writes the code's signature into
  `## Contract`, keeps the documentation, and logs `CONTRACT-AMEND:`. When
  nothing asked for the change, the contract is right: the fix round changes
  the code back. Update the documentation of an amended member yourself when
  the change moved what the member promises: the script cannot read a
  promise.

The PR gate runs the same script on the final head, and no profile switch
turns it off.

Spawn the round's reviewers in **one message** so they run concurrently:

- **The passes of the `REVIEW-SHARDS:` line**: each pass under `passes` on
  every shard, and each pass under `across` once over the whole change
  (`journey:<k>` is k passes, numbered 1 to k). Compose each one with
  `compose_payloads.py --set LENS=<pass> --review-base <baseline>
  --review-shard <shards.json>:<n>`, `<n>` the shard number, or the pass number
  over the whole change. The composer writes the question sets of the pass into
  the payload (`QUESTION_SETS`), with `security` and `ux` only where the plan
  names them: at a `SECURITY-TRIGGERS` place, at a GUI path. The script
  decides; you never type a set, and you log no `not due` line for either.
  The full call: `python3 "${PLUGIN_ROOT}/scripts/compose_payloads.py" --kind reviewer --dossier <live dossier> --root <X> --host claude --out <X>/.agent-staging/payloads/<id>.md --set LENS=<pass> --review-base <baseline> --review-shard <shards.json>:<n>`. Add `--run-evidence-from <the green run's run_tests.py log>` (it writes `RUN_EVIDENCE` from the digest and refuses a log that holds a failure) and `--arbitrations-from-log` (it writes `ARBITRATIONS` from the `ARBITRATION:`, `OWNER-RULING` and `PROVISIONAL-RULING` lines of `## Build log`, or `none`). What stays yours is `RULES` and `CONTEXT_DOCS` (`--set`). Compose the passes of the round with one `--batch` call and `--log` (`phase-4.md`, one line per pass, a batch file per round; `--review-base` is shared): each `ready` line gives the `payloadSha256`. A round of several workflow calls (below) has one batch file for each call. A bad call prints its own usage; never run `--help`.
- **`tests` once, when it is due** (below). It is not sharded.
- **`proof` once, when the proof phase took captures** (`ref_section` with
  `phase-proofs` and the heading "Phase 7 — the proof lens").

Under Claude Code each shard is one `phase7-review` workflow call with that
shard's passes, the passes over the whole change are one more call (with one
shard, all go in one call), and every call goes in the same message; `tests`
goes in the call of shard 1. Compose the payloads of one call from one batch file and pass its `.manifest` to the
call (`phase-7-conditional.md`, "Under Claude Code, send the round through the workflow, once"). The `proof` lens is always its own
spawn in the same message, beside the workflow calls, and the round table counts
it. There is no chain,
no short-circuit, and no restart: they review the same green state and return
their findings together. The workflow writes one `REVIEW-LENS:` line
per return to `## Build log`, and one `OBJECTION:` line per objection. On a
host with no workflow, run `python3
${PLUGIN_ROOT}/scripts/review_shards.py --lens-line <the payload final> --verdict <PASS|CHANGES-REQUIRED|incomplete|died> --requests <n> --unreached <k> --document <the return's document> --log <live dossier>`
for each return: the script reads the pass, the round and the shard from the
payload, and the objections from the document (leave `--document` out for a
`PASS`). Never type either line. Each payload's `CONTRACT` is the dossier's
`## Contract` (`compose_payloads.py` reads it; never `--contract-paths`, whose
files hold the merged code now). Each spawn prompt is the
payload itself, pasted (`compose_payloads.py --emit-prompt <final>`).
A field built from several documents (`ARBITRATIONS`, `PRIOR_CRS`) is either one
`--excerpt FILE:A-B ... --excerpt-field FIELD` (FILE under `<X>`, relative or
absolute; one outside `<X>` is refused) or a `--set 'FIELD=# FILE:A-B' ...`
value whose first line of each slice is a `# FILE:A-B` header, so the reviewer can
cite the file and lines of every pasted slice. Quote the value; the command
runs the same under bash and zsh.

Detail: `ref_section` with `phase-7-conditional` and the heading "Under Claude Code, send the round through the workflow, once". (every review round under Claude Code.)

Detail: `ref_section` with `phase-7-conditional` and the heading "Resolve RULES once, narrow it by question set, and the evidence bars". (before the first reviewer spawns.)

### Triggered parts — read the section only when its trigger fires

`ref_section` with `phase-7-conditional` and the heading:

- `review_shards.py` printed files under `not sharded`: "Rule on every exclusion before you spawn".
- A reviewer lens that died, returned a partial text or left locations unread: "A lens that died mid-pass has reviewed nothing".
- A change request of kind `DEFECT`: "Prove each DEFECT before anyone fixes it".
  Under `contract_docs: strip_before_push` the proof payload quotes the dossier's
  `## Contract`, and the payload lint accepts that quote (`--worktree <X>`).
- A change request against a test path: "Check who may apply each CR before you route it".
- A check round, or a fix that goes back to an agent that holds the context: "A fix or check round goes to the agent that holds the context".
- A fix implementer returned: "Check the fix footprint against the CR footprints".
- A check round (round 2 or 3): "On a check round, honour one asymmetry".

**Apply the change requests:**

- Collect every return. Record each one as a
  **one-line-per-CR ledger**, appended to `## Build log` — one line per change request, in this form (`<lens>` is the return's `lens`: the pass, or `tests`):

  ```
  - r1 <lens>: CR-<lens>-<n> <one-line requirement> — <path:line> [cat: <slug>] — accepted <blocker|follow-up|escalate> | demoted (<missing evidence>)
  ```

  `<slug>` names the kind of finding. Use the family name when
  `python3 ${PLUGIN_ROOT}/scripts/review_categories.py families` lists one for it
  (`duplication`, `long-function`, `swallowed-error`). Otherwise write a short lower-case
  kebab-case name (the CR's `Rule`, reduced: `bare-except`, `unchecked-index`). `phase-8.md` (8c)
  counts the findings by family, over every dossier of the repository.

  Never paste a reviewer document into the dossier — a document has its own
  headings, and the dossier body has six fixed sections. The kept `CR-n` and
  `DEFECT-n` sections are the **fix implementer's payload**: pass them there
  as the reviewer wrote them, unparaphrased and unsoftened — they are the
  reviewer's work order, not yours to edit. The dossier records the ledger;
  the payload carries the transcript.
- **Rule once per place.** `review_groups.py --root <X> --round <N> --dossier <live dossier>`
  lists the round's requests, proposed as groups of one place across the passes
  and shards. Two problems can lie at one place, so read each member's claim.
  Rule with one command, which writes the ledger line and, for a follow-up or an
  escalation, the `NOTICED:` line of each request it rules:
  `review_groups.py --root <X> --round <N> --dossier <live dossier> --rule <id> --as <blocker|follow-up|escalate> --cat <slug>`
  (`--as demoted --why "<what is absent>"`). It rules `<id>` alone; name the
  members of its group that are the same problem with `--members <id>[=<slug>],...`.
  A `DEFECT` has its own command, after its proof, and an `OBJECTION` is answered
  on its own.
- **Drop what does not meet the bar, and demote non-conforming CRs.** A
  request of a pass that does not meet the bar (`sub-agents/reviewer.md`, "The
  bar: what a pass returns") is dropped, because each kept one costs a fix:
  `demoted (below the bar: <what is absent>)`. The fields are checked by script
  (`missing`, or `check_crs.py`), `Siblings` included; you never overrule a
  reviewer because you disagree with a CR that meets the bar and carries its
  evidence: a disagreement about design or product goes to the owner like any
  other conflict. The
  fix implementer gets the document without the demoted sections and without any
  `OBJECTION-n` (`phase-7-conditional` says which command writes it).
- **Detect conflicts first.** You are the only party that sees every return,
  so a request of one pass that undoes a request of the other is yours to catch. A conflict
  with a recommended side and a low impact (no behaviour or contract changes)
  is yours: take the recommendation, record it in `## Build log` as an
  arbitration, and log `PROVISIONAL-RULING:` for it. A conflict that changes
  behaviour or a contract is a design question for the owner: present both
  sides with your recommendation (`--kind design`), keep working on what does
  not depend on it, and record the ruling as an arbitration. Pass every accumulated arbitration into later spawns so no
  reviewer re-litigates a settled question.
- **Triage every accepted CR into one class**, on its ledger line, before the
  fix round:
  - **blocker**: every accepted CR that does not need the owner and is not
    about unchanged code. The round's one fix wave fixes it. Only blockers
    reach the fix doc.
  - **follow-up**: real, in code this change did not write, and it belongs
    to another owner, bug class or hardening track. No fix now: `--rule` writes
    its `NOTICED:` line, and the PR description lists it under
    `## Known issues`. On lines the change wrote, or with no line number,
    `fact_gate.py` holds it open until a `FACT-RULED: noticed <path:line> —
    follow-up: <id>` line names what tracks it: a tracker key or a URL. Where
    the profile keeps
    the deferred report (`features.deferred: true`), the `D-<n>` that
    `build_records.py deferred add` prints also counts. The script refuses an
    id that tracks nothing. The CR is closed.
  - **A CR on lines this change added or changed is a blocker or an
    escalation, never a follow-up.** The change that wrote a problem fixes
    it; `fact_gate.py` refuses a `follow-up` for a defect there.
  - **escalate**: the CR needs the owner: the fix cannot keep the contract (a new public member, a
    changed promise, a storage, protocol, security or migration decision).
    It is an objection that the reviewer filed as a CR. Stop the loop for
    that CR; `--rule` writes its `NOTICED:` line. A
    contract that is only silent, with a low-impact fix, is your row-3
    arbitration and a contract amendment; anything more goes to the owner as
    one question (`--kind design`). Keep fixing what does not depend on it.
    The `NOTICED:` line closes with the amendment's commit (`NOTICED-FIXED:`)
    or with the ruling (`FACT-RULED: noticed <path:line> — owner-accepted:
    <DR-n>`).
  - **`fact_gate.py` holds a `follow-up` or an `escalate` that no `NOTICED:`
    line names** (kind `set-aside`). The ledger line alone tracks nothing.
- **Answer every objection before the fix round.** An `OBJECTION-n` is a
  finding whose fix moves a contract member, a behaviour or a test, so no
  implementer may apply it. The result lists each one (`objections`), and
  the round's script writes its `OBJECTION:` line to `## Build log`. When
  `objections_logged` is false, put each `objections[].line` in the round
  checkpoint's `log` as it stands. `fact_gate.py` holds the pull request on
  each one until it has one of these answers:
  - **Amend.** The objection is right and the amendment is yours: it removes
    or tightens a member that this change added, and no owner decision fixed
    the present form. Amend `## Contract` (`phase-7-conditional`, "A contract
    amendment after the merge is made member by member"). Have the tests of the
    amended members written first (`unit-test-author`;
    `integration-test-author` for a criterion). Then send the change through
    the fix round. After the fix commit, log `OBJECTION-AMENDED: <id> —
    <commit> <what changed> [cat: <slug>]`.
  - **Rule.** The present form is right, or it is not this change's to move:
    `FACT-RULED: objection <id> — <tag>: <reason>`. `not-a-defect` names the
    `path:line` that shows the present form is right: the reader the reviewer
    did not find, the caller that needs the member. `owner-accepted` names
    the `DR-<n>` or the `OWNER-RULING` id. `follow-up` names a tracker key,
    and is for a `should-fix` objection only. `third-party` names the code
    that is not ours.
  - **Ask the owner** (`--kind design`): one question with both forms and
    your recommendation. Ask when the objection is `blocking` and you would
    not amend, when the amendment changes what a user gets, or when an owner
    decision fixed the present form. Keep working on what does not depend on
    it. The answer is then the amendment, or the `owner-accepted` ruling.

  An objection with `missing` fields is still held: answer it the same way.
  The PR description lists every kept objection under `## Kept exceptions`,
  with what the reviewer wrote (`fact_gate.py --pr-section` prints it).
Detail: `ref_section` with `phase-7-conditional` and the heading "Spawn the implementer in MODE: fix with the merged change requests". (routing, payloads and the fix-round limits.)
Detail: `ref_section` with `phase-7-conditional` and the heading "One fix spawn per package per round, with the place to start". (every fix round: one spawn per package, the CR excerpts.)

- **Run the ROUND CHECK (Phase 2) on the fixed head before you push**, with the
  tests that "A round after the first" (below) names. A red gate is answered by
  a change, never by a line that explains it away. Under `contract_docs:
  strip_before_push` the round check also runs every gate marked `[deferred:
  strip]` (#836): a lint rule that refuses prose comments checks the fix agents'
  work here, not first in CI.
- Under `ci`, then push the fix commit and read CI's run. Any test that turns
  red means the fix was not behaviour-preserving: return it to the
  implementer, never patch the test.
- **Check rounds append to the same ledger.** One line per answer:
  `- r<k> <lens>: CR-<lens>-<n> resolved | not resolved (<what is still wrong>)`.
  A defect that a check round returns gets a fresh ledger line, like round 1.

**Keep the base worktree still.** From a lens launch until its return, never
move the checkout of the base worktree `X` (no `checkout`, no detach, no
`reset`) while any lens or agent reads it. Record `git -C <X> rev-parse HEAD`
and its branch at the launch. A step that needs another commit (a proof
re-capture of the base state, a probe of the stub tip) runs in a separate
throwaway worktree. Under the workflow, pass `baseRoot`, `baseHead` and
`baseBranch` on each lens: a return whose base worktree moved is `incomplete`
with `base_moved: true`, its build-log line says `base-moved`, and you re-run
that lens whole on its shard.

### A round after the first

The fix round after the sweep, and every round after it, touches only what its
commits changed, because the rest already has its verdict. Every command and
phase that runs a later round follows this section.

- **Tests:** the selection the round's commits affect: the red-proof tests of
  its fixes and the affected tests of the files it touched (the importer graph,
  `phase-6`), widened to the whole packages changed under `tests.round_scope:
  full`: `run_gates.py <gates file> --root <X> --round --affected-since <sha of
  the last round's head> --build-log <live dossier>`, and `run_tests.py` for the
  named tests. A base merge takes the same selection for the files it touched.
  The profile's `tests.full_suite: every_round` is the one exception, because the
  repository asked for it: each fixed head also gets the full suite's verdict
  from the runner `SUITE-RUNNER:` names (`phase-6`).
  A test file the round added or changed is scanned with `flake_risk.py --log
  <live dossier> <files>`, and a marker is handled as `phase-6-conditional`,
  "Investigate flake risk before mutation checks and review", says.
- **Captures:** `proof_run.py capture --root <X> --dossier <ID> --phase after
  --since`.
- **Review:** check passes on the footprint of the requests fixed, never a new
  sweep, and never `tests`: the compose call of "Spawn the round's reviewers"
  (above, with its `--review-base <baseline>`) with `--set LENS=<pass> --set
  ROUND=<k> --set PRIOR_CRS=<its requests> --set SCOPE=<their footprint>` and
  without `--review-shard`. `PRIOR_CRS` says what each fix changed, because the
  pass judges those lines only. Code no request asked for (a merge, a new commit, a surplus
  fix path) gets a scoped review of those locations only (`phase-9`, step 1;
  `review_shards.py --delta <from>..<to>`, called as `phase-9` shows).
- **Fact gate:** on the files the round changed: `fact_gate.py --root <X> --base
  <sha of the last round's head> --dossier <live dossier> --round <k> --crs
  <X>/.agent-staging/reviews/r<k>_facts.md --log`.
- **Full test run:** one, on the final head before the pull request
  (`phase-9`, step 2: `SUITE-COMMAND` with `run_tests.py`, or the run
  `SUITE-RUNNER:` names).

### The round setup

| Round | Spawns | Who | Answers |
|---|---|---|---|
| **1 — sweep** | **1 per shard** and the passes over the whole change (4 per shard with `review.depth: deep`), **+1** `tests` when due, **+1** `proof` when proofs took captures (a separate spawn), concurrent | the passes of the plan | Fresh subject matter, **one read**. |
| rest | 0–k, concurrent | a pass that left locations unread | those locations only (`--scope-rest`), once |
| proof | 0–k | `unit-test-author`, one per `DEFECT` | a failing test, `--expect red`, before the fix |
| amend | 0–k | `unit-test-author` or `integration-test-author`, one per amended contract surface | the tests of the amended contract, before the fix |
| fix | 1 per package | `implementer MODE: fix` | the merged open CRs, the open measured facts, proven defects, amended contract members, any arbitration |
| — | 0 | you | the round's tests, and CI under `ci`, on the fixed head; red means the fix was not behaviour-preserving |
| **2 — check** | **0–k**, concurrent | **only the passes with an open CR**, never `tests` | own CRs: resolved / not resolved |
| fix | 1 per package | `implementer MODE: fix` | what is still open |
| **3 — check** | **0–k**, concurrent | only the passes still open | same |
| stop | — | — | escalate with the round history |

**A pass with every CR resolved and no new defect is done, and you never
re-spawn it.** A clean sweep costs 1 spawn per shard and 1 per pass over the
whole change (4 per shard in the deep layout), and 1 for `tests` when due. One
pass filing, fixed and confirmed costs 2 more. Re-spawning a satisfied pass buys
nothing — it has no question left to answer, and its one read is already spent.

**Checkpoint after each round.** When a round's CRs are ruled, its fixes have
returned and been verified, and the round's ledger lines are written,
first keep its
documents (`python3 ${PLUGIN_ROOT}/scripts/remove_worktree.py --root <main checkout> <X> --keep-reviews`), then
call `phase_checkpoint` with `Phase 7 — round <n>`, `dossier`, the ledger lines you typed as `log`, the
round's owner note as `note`, and the hand-off: the head
SHA, the open CRs per pass with their ledger ids, the open objections with
their ids, the rounds spent against the
budget, and which passes the next round re-spawns. The next round reads the
CRs from the ledger, not from this round's transcript.

**Exit condition, three parts:**

- Every pass is at zero open CRs, and each `tests` CR has passed its repeat
  (`phase-7-conditional`, "Check who may apply each CR"). A follow-up or an escalation leaves the
  ledger with its `NOTICED:` line, which the fact gate then holds.
- `python3 ${PLUGIN_ROOT}/scripts/review_shards.py --coverage <live dossier> --root <X>`
  exits 0: every pass the plan names returned a verdict
  with nothing unread,
  and every merge since the sweep has its delta on record and reviewed.
  Each `OPEN` line names a spawn that is still due, never a line for you to
  write.
- `fact_gate.py` (the command above) exits 0 on the head the last fix round
  left: no measured fact, no `NOTICED:` line, no objection and no request
  set aside is open. After a fix round it takes the files the round changed
  ("A round after the first"); the PR gate runs it over the whole change.
**Budget: 2 fix rounds.** A CR still open after the second is never patched a
third time by default. Re-triage each one explicitly, one ledger line each:
`- r<k> <lens>: CR-<lens>-<n> retriaged <blocker|follow-up|escalate> — <why>`
(`follow-up` only for a problem in code this change did not write).
In that line `<k>` is the round that filed the request. A request retriaged `follow-up` or `escalate` needs its `NOTICED:` line: `noticed_log.py
--root <X> --dossier <dossier> --no-fix-now <CR id> --round <N> [--kind <kind>]` writes it,
`<N>` being the round that filed the request.
Take one more fix round only when every CR in it is still a blocker and the
round is your recommendation; log it. If that round fails too, put the round
history and the unresolved tensions to the owner as one question (`--kind
uncertainty`).

**The reviewers know they read once** — their prompt says so, and this budget
is why. A reviewer that expects another sweep holds findings back, and
there is no sweep to hold them for.

### Closeout review — a second model family, once

**Optional, behind `features.closeout_review` (default `false`).** When the
switch is off, log `CLOSEOUT: skipped — disabled by repo profile
(features.closeout_review)`. The profile refuses the switch without a
`closeout_review.command`. Never put a reviewer command in a payload or a
script: the profile names it.

Every reviewer comes from one model family, so they share its blind spots. A
reviewer from another family reads the same change with different ones. Run
it once, when the exit condition holds, on the final head, before Phase 8.

- **Input.** Write `.agent-staging/closeout/prompt.md`: the intended behaviour
  (the dossier's problem, one paragraph), the dossier's `## Contract`, and the
  diff from the baseline to the final head. Send tracked source only, never a
  credential or an environment file. Tell the reviewer that it sees only the
  diff, so an absent caller or import is not a finding.
- **The ask.** Report only defects that break behaviour, the contract or a
  safety boundary; no style. One line per finding, `FINDING: <path:line> —
  <issue> — <the input or sequence that shows it>`, or the line `NO FINDINGS`.
- **Run.** From `X`, pipe the prompt into `closeout_review.command` on standard
  input and write its standard output to `.agent-staging/closeout/reply.txt`.
  Change nothing in `X` while it runs: an edit makes the review stale. A run
  with no result after 10 minutes is stuck: stop its child process and run it
  once more.
- **Parse.** Read only the `FINDING:` lines and `NO FINDINGS`. A reply with
  neither, or a second failed run, is `CLOSEOUT: failed — <reason>`; that
  never blocks the build.

The reply is advice, not a verdict. Check each finding against the real code
first, reject what does not meet the bar, then triage it with the CR classes
above (`follow-up` only for code this change did not write). One ledger line per finding:
`- closeout: CL-<n> <issue> — <path:line> — <blocker|follow-up|escalate> |
rejected (<one-line reason>)`. Blockers go to one fix round, as above, and
the round check and that round's tests close it. Do not run the reviewer a
second time.
