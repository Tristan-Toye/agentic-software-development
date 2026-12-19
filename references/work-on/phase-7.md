<!-- /work-on, Phase 7. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Contract, Build log -->

## Phase 7 — The review cycle: the code lenses, concurrently

### Rules that hold in this phase

- **The green suite is the invariant during review.** Every change request is
  behaviour-preserving under it; a red test after a fix means the fix was
  wrong, never that the test was. (Phase 7)

- **Reviewers reply; you write.** They have no write tools. Each change
  request becomes one `## Build log` ledger line; the full document travels
  only in the fix implementer's payload, byte-for-byte.

- **You detect review conflicts; you rule the low-impact ones, the owner the rest.** You are the only party
  who sees every lens.

**Spawning and workflows.** The rules for spawning an agent and for the two plugin
workflows are in `phase-4-conditional.md`: `ref_section` with `phase-4-conditional` and the headings
"Spawning under Claude Code" and "Under Claude Code — two workflows".

**Delegation and its size gates** are in `phase-2.md`: `ref_section` with `phase-2`
and the headings "Delegation — mechanical work only, evidence never verdicts" and "The gate table".

Compute the **blast radius**. The file list comes from
`ocr delegate preview --format json --repo X --from <baseline> --to HEAD`, not
from a hand-rolled `git diff --name-only`: it returns `reviewable_files` and,
just as important, `excluded_files` with the reason each was dropped. Narrow
`reviewable_files` to the functions and regions the change touched, plus their
direct callers. When it holds more than five files, delegate the listing to
`blast-radius-scout` — it runs the same `preview`, returns the location list
marked `changed` or `caller`, one hop deep, and reports `EXCLUDED:` — then
validate it against your own `git diff --stat <baseline>..HEAD` and narrow it
before it becomes `SCOPE`. Log the gate decision either way. Pass `SCOPE`
as a **location list, never the diff**, so the reviewers stay blind to the
history. `correctness` is the one lens that sees the change: its payload names
the diff as a file (`DIFF`, written by `--review-base`), and it files defects
only, each proven red before anyone fixes it.

**Stale names.** When the change removed or renamed a constant, type or function, run
`python3 ${PLUGIN_ROOT}/scripts/stale_names.py --root X --base <baseline>`: it lists the comments and
`.md` lines that still name a removed definition (LRN-0069); reword each onto what holds the value now.

**Mark the signals, once per sweep.** Run `python3 ${PLUGIN_ROOT}/scripts/review_signals.py
--root X --base <baseline> --log <live dossier>`, which appends its three summary lines
(`FAILURE-SIGNALS:`, `LOG-SIGNALS:`, `SECURITY-TRIGGERS:`) to `## Build log` as they print. Compose the architecture payload
with `--review-base <baseline>`: `SIGNALS` is then filled by the same script, as
current-state locations, and you never retype it. A check round carries no `SIGNALS`.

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
<baseline>` runs `review_context.py` for the first lens and reuses its file for
the others and for later rounds while the scope files are unchanged: one file
of pointers (diagrams, product-model sections, learned rules, earlier review
rulings, surviving mutants, measured facts) that every code lens gets as
`CONTEXT_MAP`. Log its summary line once: `python3
${PLUGIN_ROOT}/scripts/review_context.py --root X --dossier <live dossier>
--base <baseline> --log`. A part it could not compute says `skipped` with the
reason; that never blocks the round.

Spawn the round's lenses — the four code lenses (`style`, `architecture`,
`performance`, `correctness`), plus `tests` when it is due
(below), plus `ux` when the change touches GUI paths (below), plus `proof` when the proof phase took captures (`ref_section` with
`phase-proofs` and the heading "Phase 7 — the proof lens") — in **one message**
so they run concurrently. Under Claude Code the `phase7-review` workflow call
takes the code lenses only, at most six; the `proof` lens is always its own
spawn in the same message, beside the workflow call, and the round table counts
it. There is no chain,
no short-circuit, and no restart: they review the same green state and return
their change requests together. Each payload's `CONTRACT` is the dossier's
`## Contract` (`compose_payloads.py` reads it; never `--contract-paths`, whose
files hold the merged code now). Each spawn prompt is the
payload itself, pasted (`compose_payloads.py --emit-prompt <final>`).
A field built from several documents (`ARBITRATIONS`, `PRIOR_CRS`) is either one
`--excerpt FILE:A-B ... --excerpt-field FIELD` (FILE under `<X>`, relative or
absolute; one outside `<X>` is refused) or a `--set 'FIELD=# FILE:A-B' ...`
value whose first line of each slice is a `# FILE:A-B` header, so the lens can
cite the file and lines of every pasted slice. Quote the value; the command
runs the same under bash and zsh.

Detail: `ref_section` with `phase-7-conditional` and the heading "Under Claude Code, send the round through the workflow, once". (every review round under Claude Code.)

Detail: `ref_section` with `phase-7-conditional` and the heading "Resolve RULES once, narrow it four ways, and the evidence bars". (before the first lens spawns.)

### Triggered parts — read the section only when its trigger fires

`ref_section` with `phase-7-conditional` and the heading:

- `ocr delegate preview` returns excluded files: "Rule on every exclusion before you spawn".
- A reviewer lens that died or returned a partial text: "A lens that died mid-pass has reviewed nothing".
- A change request of kind `DEFECT`: "Prove each DEFECT before anyone fixes it".
- A change request against a test path: "Check who may apply each CR before you route it".
- A check round, or a fix that goes back to an agent that holds the context: "A fix or check round goes to the agent that holds the context".
- A fix implementer returned: "Check the fix footprint against the CR footprints".
- A check round (round 2 or 3): "On a check round, honour one asymmetry".

**Apply the change requests:**

- Collect every lens's reply. Record each reply as a
  **one-line-per-CR ledger**, appended to `## Build log` through the round's checkpoint `log` — one line per change request, in this form:

  ```
  - r1 <lens>: CR-<lens>-<n> <one-line requirement> — <path:line> [cat: <slug>] — accepted <blocker|follow-up|escalate> | demoted (<missing evidence>)
  ```

  `<slug>` is a short lower-case kebab-case name for the kind of finding (the CR's `Rule`,
  reduced: `bare-except`, `unchecked-index`); reuse a slug already in this repo's ledgers
  (`grep -rhoE '\[cat: [^]]+' .discovery/dossiers`). Phase 8c counts it.

  Never paste a reviewer document into the dossier — a document has its own
  headings, and the dossier body has six fixed sections. The full document is
  the **fix implementer's payload**: pass it there byte-for-byte, unparaphrased
  and unsoftened — it is the reviewer's work order, not yours to edit. The
  dossier records the ledger; the payload carries the transcript.
- **Demote non-conforming CRs — by the fields, never the merits.** The fields
  are checked by script (`missing`, or `check_crs.py`), `Siblings` included; you
  never overrule a reviewer because you disagree with a CR that carries its
  evidence — a disagreement about design or product goes to the owner like any other conflict. The
  fix implementer gets the document without the demoted sections:
  `check_crs.py <document> --drop <ids> --out <fix doc>`, every kept byte as
  the reviewer wrote it.
- **Detect conflicts first.** You are the only party that sees every lens,
  so a performance request that undoes a style request is yours to catch. A conflict
  with a recommended side and a low impact (no behaviour or contract changes)
  is yours: take the recommendation, record it in `## Build log` as an
  arbitration, and log `PROVISIONAL-RULING:` for it. A conflict that changes
  behaviour or a contract is a design question for the owner: present both
  sides with your recommendation (`--kind design`), keep working on what does
  not depend on it, and record the ruling as an arbitration. Pass every accumulated arbitration into later spawns so no
  reviewer re-litigates a settled question.
- **Triage every accepted CR into one class**, on its ledger line, before the
  fix round:
  - **blocker**: this change breaks the invariant the CR names, inside this
    dossier's packages, and a fix keeps the contract. This round fixes it.
    Only blockers reach the fix doc: `--drop` the other classes too.
  - **follow-up**: real, but it belongs to another owner, bug class or
    hardening track. No fix now: log `NOTICED: <path:line> — <kind> — <CR
    id> <issue>`, and Phase 9 makes it a deferred item. The CR is closed.
  - **escalate**: the CR shows that the plan or the contract is wrong (a new
    public member, a changed promise, a storage, protocol, security or
    migration decision). Stop the loop for that CR. A contract that is only
    silent, with a low-impact fix, is your row-3 arbitration and a contract
    amendment; anything more goes to the owner as one question (`--kind
    design`). Keep fixing what does not depend on it.
Detail: `ref_section` with `phase-7-conditional` and the heading "Spawn the implementer in MODE: fix with the merged change requests". (routing, payloads and the fix-round limits.)
Detail: `ref_section` with `phase-7-conditional` and the heading "One fix spawn per package per round, with the place to start". (every fix round: one spawn per package, the CR excerpts.)
Detail: `ref_section` with `phase-7-conditional` and the heading "The style lens may start early, beside the Phase 6 suite run". (the cheap lens runs with Phase 6.)

- **Run the ROUND CHECK (Phase 2) on the fixed head before you push**:
  `run_gates.py --build-log <live dossier> --round --affected-since <sha of the
  last round's head>` (compile, lint, format, `[kind: check]` gates, the gates the
  changed paths touch, and the tests the round changed), then the full tests of
  the packages that round changed. No full gates run on the final head: the PR's
  CI is the full verification, and a red CI job is compared with the base's CI
  only when it is doubtful the change caused it, else that one gate runs locally.
  only when it is doubtful the change caused it, else that one gate runs locally.
  Under `contract_docs: strip_before_push` the round check also runs every gate
  marked `[deferred: strip]` (#836): a lint rule that refuses prose comments
  checks the fix agents' work here, not first in CI.
- Get the runner's verdict on the fixed head (Phase 6: under `ci`, push the
  fix commit and read CI's run; under `local`, run it). Any test that turns
  red means the fix was not behaviour-preserving: return it to the
  implementer, never patch the test.
- **Check rounds append to the same ledger.** One line per answer:
  `- r<k> <lens>: CR-<lens>-<n> resolved | not resolved (<what is still wrong>)`.
  A structural follow-up CR gets a fresh ledger line, like round 1.
**Keep the base worktree still.** From a lens launch until its return, never
move the checkout of the base worktree `X` (no `checkout`, no detach, no
`reset`) while any lens or agent reads it. Record `git -C <X> rev-parse HEAD`
and its branch at the launch. A step that needs another commit (a proof
re-capture of the base state, a probe of the stub tip) runs in a separate
throwaway worktree. Under the workflow, pass `baseRoot`, `baseHead` and
`baseBranch` on each lens: a return whose base worktree moved is `incomplete`
with `base_moved: true`, and you re-run that lens whole.

### The round setup

| Round | Spawns | Who | Answers |
|---|---|---|---|
| **1 — sweep** | **4–6** code lenses, **+1** `proof` when proofs took captures (a separate spawn, up to 7), concurrent | the four code lenses, plus `tests` when due and `ux` for a GUI change | Fresh subject matter, full `SCOPE`, **one pass**. |
| proof | 0–k | `unit-test-author`, one per `DEFECT` | a failing test, `--expect red`, before the fix |
| fix | 1 | `implementer MODE: fix` | the merged open CRs, proven defects, any arbitration |
| — | 0 | you | the runner's verdict on the fixed head; red means the fix was not behaviour-preserving |
| **2 — check** | **0–6**, concurrent | **only lenses with an open CR** | own CRs: resolved / not resolved |
| fix | 1 | `implementer MODE: fix` | what is still open |
| **3 — check** | **0–6**, concurrent | only lenses still open | same |
| stop | — | — | escalate with the round history |

**A lens with every CR resolved and no structural follow-up is done, and you
never re-spawn it.** A clean run costs 4 spawns (5 with `tests`
or `ux` due, 6 with both); one lens filing, fixed and confirmed costs 6 (7 or 8 with
one or both due); the worst case is 14 (four lenses open in rounds 1 to 3, two
fix rounds), 17 with `tests` or `ux` open every round, and 20 with both. Re-spawning a satisfied lens buys
nothing — it has no question left to answer, and its one pass is already spent.

**Checkpoint after each round.** When a round's CRs are ruled, its fixes have
returned and been verified, and the round's ledger lines are written,
call `phase_checkpoint` with `Phase 7 — round <n>`, `dossier`, the ledger lines as `log`, the
round's owner note as `note`, and the hand-off: the head
SHA, the open CRs per lens with their ledger ids, the rounds spent against the
budget, and which lenses the next round re-spawns. The next round reads the
CRs from the ledger, not from this round's transcript.

**Exit condition:** every lens at zero open CRs. A follow-up closes with its
`NOTICED:` line, an escalation with its ruling.
**Budget: 2 fix rounds.** A CR still open after the second is never patched a
third time by default. Re-triage each one explicitly, one ledger line each:
`- r<k> <lens>: CR-<lens>-<n> retriaged <blocker|follow-up|escalate> — <why>`.
Take one more fix round only when every CR in it is still a blocker and the
round is your recommendation; log it. If that round fails too, put the round
history and the unresolved tensions to the owner as one question (`--kind
uncertainty`).

**The reviewers know there is one pass** — their prompt says so, and this budget
is why. A reviewer that expects another sweep holds back marginal findings, and
there is no sweep to hold them for.

### Closeout review — a second model family, once

**Optional, behind `features.closeout_review` (default `false`).** When the
switch is off, log `CLOSEOUT: skipped — disabled by repo profile
(features.closeout_review)`. The profile refuses the switch without a
`closeout_review.command`. Never put a reviewer command in a payload or a
script: the profile names it.

Every lens comes from one model family, so the lenses share its blind spots. A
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
first, then triage it with the CR classes above; reject a speculative risk, an
unrealistic edge case or style. One ledger line per finding:
`- closeout: CL-<n> <issue> — <path:line> — <blocker|follow-up|escalate> |
rejected (<one-line reason>)`. Blockers go to one fix round, as above, and
the round check and the runner's verdict close it. Do not run the reviewer a
second time.
