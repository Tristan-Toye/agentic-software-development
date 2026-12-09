## reviewer

`LENS: plan` — before any code exists:

```
LENS: plan
DOSSIER: /abs/path/repo/.discovery/dossiers/W-014-flush-coalescing.md
          # from round 2 on, a copy without `## Build log` at a path outside
          # .discovery/ — a Read with no limit returns the whole file
WORKTREE_DIR: /abs/path/repo            # ${RUN_ROOT}: the main checkout in
          # local mode, the plan worktree (/abs/path/repo-plan-KEY) in
          # committed mode — both fields point into the same tree
CRITERIA: |
  <the acceptance criteria, verbatim>
STANDARDS: ${PLUGIN_ROOT}/skills/standards/engineering-standards.md
PACKS: |
  <only when a technology pack applies: one absolute path per pack, written by
   compose_payloads.py (skills/standards/packs/README.md)>
REPO_STANDARDS: |
  <only when the profile's `standards` names files for this role: one absolute
   path per file>
REPO_KNOWLEDGE: |
  <only when the profile's `knowledge` has area files for this role and change
   (in fix mode and for every lens: the CR and review footprint paths count):
   the `# Repository knowledge for the <role>` section with the text of each
   file inlined, lint-rules files first (references/formats/repo-knowledge.md);
   a file past the inline byte share is listed by path in that section.
   Read the section before you act: a repository rule there outranks style taste>
CONTEXT_DOCS: /abs/path/repo/docs/adr/0003-session-store.md
PRODUCT_MODEL: /abs/path/repo/docs/product/model.md   # or `none`
ADR_INDEX: /abs/path/repo/docs/adr/index.md
RELATED_DOSSIERS: |            # from `plan_flow.py overlap`, or `none`
  /abs/path/repo/.discovery/dossiers/W-009-flush-metrics.md
READER: first                  # `second` for the independent second reader
ROUND: 1
```

The four product fields come from `/plan` Phase 7: the product model, the ADR
index, the dossiers that overlap this one (in flight, done, and the sources of
deferred items) and which reader this is. A dossier planned before the v9 flow
may omit them; the reviewer then runs the eight buildability checks only.

`LENS: style | architecture | performance | correctness` — after the suite is
green. Spawn them in one message, with `tests` when it is due, so they run
concurrently. `compose_payloads.py --review-base <baseline>` fills `DOSSIER`
(a copy without `## Build log`), `CONTEXT_MAP` (one file for every lens, built
by `review_context.py` and reused while the scope files are unchanged) and,
for `correctness` only, `DIFF`:

```
LENS: performance
DOSSIER: /abs/path/repo-W-014/.agent-staging/W-014.review-copy.md
          # DIFF: /abs/path/repo-W-014/.agent-staging/W-014.review.diff
          # — `LENS: correctness` only; no other lens is given the change
WORKTREE_DIR: /abs/path/repo-W-014
SCOPE: |
  Blast radius — a location list, never the diff:
    src/flush.py :: FlushQueue.flush, FlushQueue._drain (changed)
    src/reload.py :: on_reload (changed)
    src/store.py :: Store.write_batch (direct caller, unchanged)
  Change requests must stay inside it.
CONTRACT: |
  <the dossier's `## Contract` section, verbatim — the authority on what the code must do>
RUN_EVIDENCE: |
  <the full test run output; it is green>
CRITERIA: |
  <the acceptance criteria, for context>
STANDARDS: ${PLUGIN_ROOT}/skills/standards/engineering-standards.md
PACKS: |
  <only when a technology pack applies: one absolute path per pack, written by
   compose_payloads.py (skills/standards/packs/README.md)>
REPO_STANDARDS: |
  <only when the profile's `standards` names files for this role: one absolute
   path per file>
REPO_KNOWLEDGE: |
  <only when the profile's `knowledge` has area files for this role and change
   (in fix mode and for every lens: the CR and review footprint paths count):
   the `# Repository knowledge for the <role>` section with the text of each
   file inlined, lint-rules files first (references/formats/repo-knowledge.md);
   a file past the inline byte share is listed by path in that section.
   Read the section before you act: a repository rule there outranks style taste>
RULES: |
  # ocr delegate rule, narrowed to this lens. `none` when nothing resolved.
  #### Performance
  - Recomputing inside a loop a value that is invariant across iterations
  - Building a full list where a generator would avoid holding everything
CONTEXT_MAP: /abs/path/repo-W-014/.agent-staging/review-context/W-014.md
CONTEXT_DOCS: /abs/path/repo-W-014/docs/adr/0003-session-store.md
ARBITRATIONS: |
  - user ruled 2026-08-10: keep the retry inside flush(); do not extract it
    (overrides architecture CR-2 from round 1)
ROUND: 2
```

`LENS: architecture` also carries `SIGNALS`, filled by `compose_payloads.py
--review-base <baseline>` (`review_signals.py`): marked locations, never a diff.

```
SIGNALS: |
  FAILURE-SIGNALS: 2 markers in 1 files (cause-dropped 1, swallow 1)
  LOG-SIGNALS: none in 3 files
  SECURITY-TRIGGERS: secrets 1 (deploy/secrets/seed.sh)
  Marked lines (current state, a reason to look, never a verdict):
    src/cloud/gcp.rs:151  failure/cause-dropped  .map_err(|_| credential_file_error(path, "cannot be read"))?;
    src/cloud/selection.rs:288  failure/swallow  Err(_) => CloudEnvFile::default(),
```

`LENS: tests` — in the same message, only when Phase 6 logged a `FLAKY` test
or `FLAKE-RISK:` found a marker in this build's test files. Its `SCOPE` is the
test files and their marked lines, not the blast radius, and `RUN_EVIDENCE`
carries the `STABILITY:` line:

```
LENS: tests
WORKTREE_DIR: /abs/path/repo-W-014
SCOPE: |
  Test files this build added or changed, with the risk scan's marks:
    tests/flush_test.rs :: flush_three_parallel_calls_each_item_written_once
      tests/flush_test.rs:41  sleep  thread::sleep(Duration::from_millis(50));
      tests/flush_test.rs:44  wall-clock  assert!(t.elapsed() < Duration::from_millis(200));
    tests/reload_flow_test.rs :: reload_drains_queue (FLAKY 1/3 in STABILITY)
  Change requests must stay inside these test files.
CONTRACT: |
  <the dossier's `## Contract` section, verbatim>
RUN_EVIDENCE: |
  STABILITY: 3 runs on 4f1c2e9 — FLAKY reload_drains_queue (failed 1/3)
  <the full green run's output>
CRITERIA: |
  <the acceptance criteria, for context>
STANDARDS: ${PLUGIN_ROOT}/skills/standards/engineering-standards.md
PACKS: |
  <only when a technology pack applies: one absolute path per pack, written by
   compose_payloads.py (skills/standards/packs/README.md)>
REPO_STANDARDS: |
  <only when the profile's `standards` names files for this role: one absolute
   path per file>
REPO_KNOWLEDGE: |
  <only when the profile's `knowledge` has area files for this role and change
   (in fix mode and for every lens: the CR and review footprint paths count):
   the `# Repository knowledge for the <role>` section with the text of each
   file inlined, lint-rules files first (references/formats/repo-knowledge.md);
   a file past the inline byte share is listed by path in that section.
   Read the section before you act: a repository rule there outranks style taste>
RULES: none
CONTEXT_DOCS: none
ARBITRATIONS: |
  none
ROUND: 1
```

`LENS: proof` — only in a repository whose profile turns `features.proofs`
on, once the after bundle passed its checks (`references/work-on/phase-proofs.md`).
It gets the captures and the criteria and nothing of the code: no `SCOPE`, no
`CONTRACT`, no `RUN_EVIDENCE`, no `DIFF` (`check_payload.py` refuses each of
them). `compose_payloads.py --kind reviewer --set LENS=proof` fills `CRITERIA`
and `DATA_CHECK` (the profile's `proofs.data_check`); `CAPTURES` and `BEFORE`
come with `--set`:

```
LENS: proof
WORKTREE_DIR: /abs/path/repo-W-014
CRITERIA: |
  <the acceptance criteria, verbatim>
CAPTURES: /abs/path/repo/.discovery/proofs/W-014/after/manifest.json
BEFORE: /abs/path/repo/.discovery/proofs/W-014/before/manifest.json   # when a before bundle exists
DATA_CHECK: block              # or `warn`, from proofs.data_check
STANDARDS: ${PLUGIN_ROOT}/skills/standards/engineering-standards.md
ROUND: 1
```

On a re-review, add `PRIOR_CRS` with that lens's **own** change requests from the
previous round — never another lens's. The reviewer answers `CR-n: resolved` or
`CR-n: not resolved — <what is still wrong>`, and opens no new subject.

```
PRIOR_CRS: |
  CR-1: replace the linear scan in _drain with a set membership check
  CR-2: hoist the serialiser construction out of the per-item loop
```

**Mark a structural request as such.** `LENS: architecture` and
`LENS: performance` may review the new structure their own accepted request
created, inside that request's footprint, one level deep — because applying a
structural change request produces code no lens has ever seen. `LENS: style`
never gets that permission: a rename cannot create new structure. Say which
requests were structural and what the fix added, so the reviewer knows what it
may look at:

```
PRIOR_CRS: |
  CR-1: [structural — the fix added ItemIndex, a new dict-backed lookup type in
         src/flush.py] replace the linear scan in _drain with a set membership
         check
  CR-2: [local] hoist the serialiser construction out of the per-item loop
```

## Field rules that matter

- **`LENS_DOC` is mechanical**: `compose_payloads.py` writes `${PLUGIN_ROOT}/references/reviewer-lenses/<LENS>.md`. The reviewer's prompt carries no lens text; it reads that one file, so a spawn pays only for its own lens.

- **`SCOPE` is a location list, never a diff.** Passing a diff breaks the
  reviewer's blindness, and blindness is the whole reason its verdict is worth
  anything.
- **`RULES` is rule text, never `ocr` output verbatim.** `ocr delegate rule`
  resolves one combined checklist per path — correctness, security,
  performance, maintainability, tests in a single block. Pasting that block
  into every lens hands each lens every other lens's question, and the
  duplicate CRs that follow are exactly what the `LENS` field exists to
  prevent. **The orchestrator narrows it per lens before it is a payload
  field**, and a rule that belongs to no lens is dropped, not distributed.
  It is a checklist, not a licence: a rule still becomes a CR only with that
  lens's evidence, and it loses to `STANDARDS`, `PACKS`, `REPO_STANDARDS`,
  `CONTEXT_DOCS` and `ARBITRATIONS` whenever they disagree. `RULES: none` is a valid field and
  the right one when nothing resolved or `ocr` was unavailable — the field
  stays present so a lens can tell "no rules" from "forgotten".
- **`CONTRACT` comes from the dossier's `## Contract`, never from the contract
  files.** After the merge the files hold the implementation, so a CONTRACT
  filled from them hands the lens the code under the field that is its
  authority on behaviour, and it can no longer report "the code does not do
  what the contract says". `compose_payloads.py --kind reviewer` reads the
  section itself, refuses an empty one, and refuses `--contract-paths`.
- **`RUN_EVIDENCE` is green when a code lens sees it.** A reviewer never runs
  anything and never needs to check the suite's claim.
- **Every reply ends with `UNREACHED:`** — `none`, or the `SCOPE` locations the
  lens did not read in full. A `PASS` that is not `UNREACHED: none` is
  `incomplete`, never a pass (`references/work-on/phase-7.md`). Every `SCOPE`
  location the lens did not read itself is listed; a note saying "not read"
  beside `UNREACHED: none` is a malformed return, flagged incomplete.
- **`ARBITRATIONS` accumulates across rounds** and goes into every later spawn,
  so no reviewer re-litigates a question the user already settled.
