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
deferred items) and which reader this is; `compose_payloads.py --kind reviewer --set LENS=plan` writes all four (`--set READER=second` for the second reader). A dossier planned before the v9 flow
may omit them; the reviewer then runs the eight buildability checks only.

`LENS: defects | reuse | journey | whole` — the review passes, after the suite
is green. A **pass** is one reviewer that reads the change with a focus: the
question sets that `QUESTION_SETS` names. The profile's `review.depth` chooses
the passes (`review_shards.LAYOUTS` for each shard, `ACROSS` for the whole
change). `standard` is one `defects` pass on each shard, then `reuse` once and
`journey` once per listed journey (at most four) over the whole change, or one
`whole` pass for both when the change is one shard. `deep` is `defects`,
`architecture`, `simplicity` and `surface` on each shard. Spawn every pass in one
round, with `tests` when it is due, so they run concurrently.
`compose_payloads.py --set LENS=<pass> --review-base <baseline> --review-shard
<shards.json>:<n>` fills `QUESTION_SETS`, `BRIEF`, `DOSSIER` (a copy without
`## Build log`), `DIFF`, `SCOPE`, `SIGNALS`, `CONTEXT_MAP` (one file for every
pass, built by `review_context.py` and reused while the scope files are
unchanged) and the inputs of a pass over the whole change:

```
LENS: defects
QUESTION_SETS: correctness security performance
BRIEF: |
  <what the change is for: the start of the dossier's problem and approach, and
   its journeys>
DOSSIER: /abs/path/repo-W-014/.agent-staging/W-014.review-copy.md
DIFF: /abs/path/repo-W-014/.agent-staging/W-014.review.s1.diff
WORKTREE_DIR: /abs/path/repo-W-014
SCOPE: |
  Shard 1 (plan b172ba) of the blast radius, a location list, never the diff:
    src/flush.py :: lines 40-88, 120-131 (changed)
    src/reload.py (new file)
    src/store.py :: Store.write_batch (direct caller, unchanged)
  Change requests must stay inside it.
CONTRACT: |
  <the dossier's `## Contract` section, verbatim — the authority on what the code must do>
RUN_EVIDENCE: |
  <the newest test run's output; it is green>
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
  # ocr delegate rule, narrowed to the sets of this pass. `none` when nothing resolved.
  #### Performance
  - Recomputing inside a loop a value that is invariant across iterations
  - Building a full list where a generator would avoid holding everything
SIGNALS: |
  <the marker lines of this shard, below; round 1 only>
CONTEXT_MAP: /abs/path/repo-W-014/.agent-staging/review-context/W-014.md
CONTEXT_DOCS: /abs/path/repo-W-014/docs/adr/0003-session-store.md
ARBITRATIONS: |
  - user ruled 2026-08-10: keep the retry inside flush(); do not extract it
    (overrides CR-reuse-2 from round 1)
ROUND: 1
```

**A pass that asks the `architecture` questions checks the config before it
asks for a rename or a move.**
A test, build or lint config can depend on a path: a vitest alias, a
module-name regex, a lint glob, a knip entry. The pass greps these files for a
pattern that matches the old path. A rename or move change request names the
grep that the pass ran. The name is necessary when a config pattern treats the
old path and the new path differently: it matches one and not the other. The
pass then files no change request and no `NOTICED:` line, and gives the config
line in the notes of its return.

**`--review-shard <shards.json>:<n>`** (the file `review_shards.py --out` wrote)
names the pass: shard `<n>` for `defects` and the `deep` passes, pass number
`<n>` of the plan's `across` list for `reuse`, `journey` and `whole`.
`compose_payloads.py` then writes `SCOPE` and `QUESTION_SETS` itself, and
refuses `--set SCOPE` and `--set QUESTION_SETS`.

- The first line of `SCOPE` names the shard (or the pass over the whole change)
  and the plan id. `review_shards.py` reads both from the payload when it counts
  the return of the pass.
- `QUESTION_SETS` holds the sets the plan names for this pass (`shards[].passes`,
  `across[].sets`). `security` is among them only where a place
  `SECURITY-TRIGGERS` names is held, `ux` only where a GUI file is. A pass must
  answer each set, and it may report what it sees outside them
  (`references/reviewer-lenses/code.md`).
- A pass over the whole change also gets `JOURNEY`, `SCENARIO` and `PAGE_TEXTS`
  (`journey`, `whole`: the saved page texts of the after bundle) or `REUSE` and
  `SIBLINGS` (`reuse`, `whole`: a diff of what sibling dossiers' branches add).
  Its `SCOPE` points at the map in `CONTEXT_MAP` instead of listing locations.
- `--scope-add '<location>'` adds one direct-caller line. A file the shard
  plan left out is pulled in with `review_shards.py --add`, never here.
- `--scope-rest --set 'SCOPE=<the unreached locations, one per line>'`
  composes the one rest pass of a pass whose part-read return is in the build
  log.
- `DIFF` is the shard's own diff, `<id>.review.s<n>.diff`, or the whole
  change's, `<id>.review.<pass><n>.diff`. Every pass gets one: a reviewer that
  sees only the state cannot tell what this change wrote. `SIGNALS` mark only
  the files of the pass. `CONTEXT_MAP` is one file for the whole change.
- The `tests` lens takes no shard.
- A shard of a delta file (`review_shards.py --delta`, after a merge or for new
  commits) is composed the same way, for `LENS=defects` only. `SCOPE` names why
  each file is in it, and `DIFF` holds what each side had and what the merge
  kept, or what the new commits changed.
- Without `--review-shard` (a fix with a hand-written `SCOPE`, a side
  command) the composer writes the sets of the pass that are due on every
  change, and `--set QUESTION_SETS='<sets>'` names others.

Every pass carries `SIGNALS` in round 1, filled by `compose_payloads.py
--review-base <baseline>` (`review_signals.py`): marked locations, never a
diff. The block holds the three summary lines and the marked lines. With
`--review-shard` the marked lines and the `SECURITY-TRIGGERS` line are the
shard's own: a shard with no trigger place reads `SECURITY-TRIGGERS: none in
this shard (elsewhere in the change: auth 3)`, and its `defects` pass gets no
`security` set. A check round (`ROUND` above 1 with `PRIOR_CRS`) carries no
`SIGNALS`.

```
SIGNALS: |
  FAILURE-SIGNALS: 2 markers in 1 files (cause-dropped 1, swallow 1)
  LOG-SIGNALS: none in 3 files
  SECURITY-TRIGGERS: secrets 1 (deploy/secrets/seed.sh)
  Marked lines (current state, a reason to look, never a verdict):
    src/cloud/gcp.rs:151  failure/cause-dropped  .map_err(|_| credential_file_error(path, "cannot be read"))?;
    src/cloud/selection.rs:288  failure/swallow  Err(_) => CloudEnvFile::default(),
```

`LENS: tests` — in round 1 only, when the build added or changed a test file
and Phase 6 logged a `FLAKY` test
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
them). `compose_payloads.py --kind reviewer --set LENS=proof` fills `CRITERIA`,
`SCENARIO` (the dossier's `## Proof scenario`, when it has one) and `DATA_CHECK`
(the profile's `proofs.data_check`); `CAPTURES` and `BEFORE` come with `--set`:

```
LENS: proof
WORKTREE_DIR: /abs/path/repo-W-014
CRITERIA: |
  <the acceptance criteria, verbatim>
CAPTURES: /abs/path/repo/.discovery/proofs/W-014/after/manifest.json
SCENARIO: |                   # when the dossier has `## Proof scenario`
  <that section, verbatim>
BEFORE: /abs/path/repo/.discovery/proofs/W-014/before/manifest.json   # when a before bundle exists
DATA_CHECK: block              # or `warn`, from proofs.data_check
STANDARDS: ${PLUGIN_ROOT}/skills/standards/engineering-standards.md
ROUND: 1
```

In a `/fix-pr-comments` round over findings files, the `defects` pass also takes
`--set FINDINGS=<list file>`: the path of the findings list, on which it returns
one verdict for each row triaged `fix` (`reviewer-lenses/code.md`).

On a check round, add `PRIOR_CRS` with the **own** change requests of that pass
from the previous round, never those of another pass, and say what the fix
changed. The reviewer answers `CR-n: resolved` or `CR-n: not resolved — <what is
still wrong>`, and returns beyond that only a defect on lines the fix changed.

```
PRIOR_CRS: |
  CR-1: replace the linear scan in _drain with a set membership check
        (fix: src/flush.py, new ItemIndex lookup)
  CR-2: hoist the serialiser construction out of the per-item loop
```

**In a check round, `UNREACHED` covers only the footprint of the prior change
requests.** The reviewer does not list a round-1 `SCOPE` file outside that
footprint as unreached: the file is not part of the round.

## Field rules that matter

- **`LENS_DOC` is mechanical**: `compose_payloads.py` writes `${PLUGIN_ROOT}/references/reviewer-lenses/code.md` for a pass and `<LENS>.md` for `plan`, `tests` and `proof`. The reviewer's prompt carries no lens text. A pass reads `code.md` and the file of each set in `QUESTION_SETS` (`reviewer-lenses/<set>.md`), so a spawn pays only for its own questions.
- **`QUESTION_SETS` is mechanical and required for a pass.** `check_payload.py` refuses a pass without it and a set that has no file.

- **`SCOPE` is a location list, never a diff.** The change goes in the `DIFF`
  file. `SCOPE` bounds where a change request may point.
- **A reviewer gets the change and never its history.** No commit message, no
  build log, no implementer note: they say what somebody intended, and the
  reviewer judges what a reader and a caller get.
- **`RULES` is rule text, never `ocr` output verbatim.** `ocr delegate rule`
  resolves one combined checklist per path — correctness, security,
  performance, maintainability, tests in a single block. Pasting that block
  into every pass hands each pass every other pass's questions, and both file
  the same request. **The orchestrator narrows it by question set before it
  is a payload field**, and a rule that belongs to no set is dropped, not
  distributed. It is a checklist, not a licence: a finding it prompts must
  still meet the bar with the evidence its question set asks for, and it loses to
  `STANDARDS`, `PACKS`, `REPO_STANDARDS`, `CONTEXT_DOCS` and `ARBITRATIONS`
  whenever they disagree. `RULES: none` is a valid field and the right one
  when nothing resolved or `ocr` was unavailable — the field stays present so
  a reviewer can tell "no rules" from "forgotten".
- **`CONTRACT` comes from the dossier's `## Contract`, never from the contract
  files.** After the merge the files hold the implementation, so a CONTRACT
  filled from them hands the reviewer the code under the field that is its
  authority on behaviour, and it can no longer report "the code does not do
  what the contract says". `compose_payloads.py --kind reviewer` reads the
  section itself, refuses an empty one, and refuses `--contract-paths`.
- **`RUN_EVIDENCE` is green when a pass sees it.** A reviewer never runs
  anything and never needs to check the suite's claim. `--run-evidence-from LOG`
  writes it from the digest of the run's log and refuses a log with a failure.
- **Every reply ends with `UNREACHED:`** — `none`, or the `SCOPE` locations the
  reviewer did not read in full. A `PASS` that is not `UNREACHED: none` is
  `incomplete`, never a pass (`references/work-on/phase-7.md`). Every `SCOPE`
  location the reviewer did not read itself is listed; a note saying "not read"
  beside `UNREACHED: none` is a malformed return, flagged incomplete.
- **`ARBITRATIONS` accumulates across rounds** and goes into every later spawn,
  so no reviewer re-litigates a question the user already settled.
  `--arbitrations-from-log` writes it from the ruling lines of the build log.
