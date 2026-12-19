<!-- /work-on, Phase 3. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Contract, Work packages, Acceptance criteria, Build log -->

## Phase 3 — Mechanical check before the fan-out

### The contract-reviewer has no size gate, and its skip must be auditable

**`contract-reviewer` has no size gate, and its skip must still be
auditable** (the why is in Phase 3). Record exactly one of these in the
dossier front matter before the fan-out, every run:

```
dossier_edit.py set <dossier> 'contract_review=<contract commit SHA the review read>'
dossier_edit.py set <dossier> 'contract_review=skipped — <reason>'
```

The SHA is the contract commit the reviewer's stubs came from. If the contract
changes afterwards the SHA is stale, and `scripts/validate_pipeline.py
--dossier <ID> --pre-fanout` refuses until the review runs again and the new
SHA is recorded. It also refuses without the `hooks:` field (Phase 2), the
`PAYLOAD-LINT:` line (Phase 4), and
the `CENSUS:` and `CHECKLIST-IDS:` lines (Phase 3). A
skip stays possible; a *silent* skip does not.

**Settle commits do not make the review stale.** A settle is one doc-comment
edit with no second review round (Phase 3, "Settling the contract-reviewer's
return"). The check accepts a contract commit later than `contract_review:`
when every changed line between the two is a comment, a blank line or a
docstring line and the build log holds an `AMBIGUITY-SETTLED site=` or
`PROVISIONAL-RULING site=` line. Keep `contract_review:` at the sha the
reviewer read; never move it to a settle commit. Any change to code in between
is still stale. `contract_paths` reads the path of a a `### New:` or `### Changed:` heading without its label and without a trailing
parenthetical.

**Every stub body has an owner.**
`--pre-fanout` lists each placeholder body (`unimplemented!`, `todo!`,
`NotImplementedError`, `throw new Error('not implemented')`, and the
placeholder of `.agentic/stubs.json`) that the contract writes. It refuses one
in a file no package's owned paths contain; for this it reads every commit of
the contract, in the files that `## Contract` names. The refusal names file
and member: no implementer would fill a body nobody owns, and a package minted
after the fan-out starts leaves every dependent package written against the
stub. Add the file to a package, or remove the stub, before the fan-out. A
body in an owned file needs no line in the package text: `verify_return.py`
counts the placeholder bodies that an implementer leaves in its owned files
(`STUBS_LEFT`) and flags the return.

**The contract copies no value list and switches off no rule.**
`--pre-fanout` measures the files that `## Contract` names, with two producers
of `fact_gate.py`: a list of values that a contract file writes and another
place already holds (a union type beside the array it repeats), and a lint or
type rule that a contract file switches off. Every package builds on the
contract, so a copy made here is in all of them. Fix the contract in its own
commit (import the list, or derive the type from it), or log `FACT-RULED:
<kind> <key> — <tag>: <reason>`; the same line answers the item at the PR gate.

**Every byte-identity pin of a changed file has an owner (#736).**
`--pre-fanout` reads the files the packages own (and the contract's files)
with the scan of `plan_flow.py pins`. It refuses a checksum manifest line
(`SHA256SUMS`, `*.sha256`, `checksums*`), a tracked copy with the same bytes
or a byte-identity test of such a file when no package owns the manifest, copy
or test. It is a defect, not a warning: the dossier claims to edit the file,
so the line, copy or test is stale once the edit lands, and CI fails after
the merge. The same check runs on a `planned` or `ready` dossier in
`validate_pipeline.py --dossier`. Add the pin to the package that edits the
file, or log `PIN-OK: <pin path> — <why it stays valid>` where the scan
misjudged (a test that names the file without comparing its bytes).

**The contract lint runs before anything spawns (#851, #854, #855, #862, #873).**
`validate_pipeline.py --dossier <ID> --pre-fanout` refuses, one DEFECT per line, with
the contract line in the message:

- an object type literal of two or more members that two places of the contract
  repeat (declare one exported `type` alias);
- an `export const x: PgTable` or `: InngestFunction` annotation (declare it by
  its initializer);
- under `contract_docs: strip_before_push`, a doc comment that keeps an export
  alive with `@internal` or `@public` next to prose (the strip removes it; the
  keep-alive is a line in the dead-export configuration, owned by a package);
- under `strip_before_push`, an `@external-contract` or `@invariant` tag that
  breaks the allowed shape (`// @external-contract <topic>: <text>`, one whole
  line, a one-token topic) or the profile's `contract_lint.tag_shape`;
- the layer gate: a contract block, or its stub file in `--worktree`, with a line
  that a profile `contract_lint.layer_rules` entry forbids (the repository's import
  and layer lint, copied from its knowledge file). It runs on the contract
  commit while the contract docs are still in the files, so a transaction-opening
  writer in a layer the lint forbids fails here, not at the Phase 6 gate.

### Rules that hold in this phase

- **Owned paths are disjoint**, checked mechanically before the fan-out. A
  conflict between two packages is a defect in the package table. Every
  implementer report ends with `TOUCHED_BEYOND`; a path outside `OWNED_PATHS`
  it did not list is an implementer defect, and two are never accepted
  however justified: another package's owned paths, and the contract files.
  (Phase 3, Phase 5)

- **The checks check the author.** You write the contract, derive the
  checklist and arbitrate the failures, so each is verified by a pass that did
  not come from the same place: `contract-reviewer` on the stubs alone before
  the fan-out, the mutation check on the checklist after green (a survivor is
  a weak oracle, routed like a `GAP:`). A test author's world is stamped with
  `CONTRACT_HASH` at spawn, and a contract that changed underneath it is
  invalidated on the hash, without judgment. (Phase 3, Phase 6)

Run `python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --dossier <ID>`.
It checks the work packages' owned paths are **disjoint**, the `## Contract`
section carries documentation comments and no bodies, and every criterion names
a concrete observable and carries its `(owner: <test path>; env: <where it
runs>)` annotation.

Fix every DEFECT before you spawn anything. Overlapping owned paths are the one
failure mode in this design that corrupts work silently: two agents write the
same file on two branches, one merge wins, and the loser's tests then fail for a
reason nobody can diagnose.

**Lint the criteria first.** `python3 ${PLUGIN_ROOT}/scripts/lint_criteria.py
<dossier>` checks these defects of the dossier itself: an example input or
number in a criterion that contradicts the comparison it sits beside, a timing
criterion with no clock start and stop, and a count with no environment. Fix
each in the dossier (`dossier_edit.py`) before you map owners; a blind author
cannot repair a criterion that disagrees with itself. Log `CRITERIA-LINT: <N>
finding(s), <M> fixed`. The script costs no agent turn. It also flags three more
shapes: a criterion that says it `passes` or `works` and names no input value or negative case
(`no-discriminating-input`), a "per case" criterion that lists no cases (`per-case-undefined`),
and, as a warning only, a refusal text quoted in `## Contract` that no criterion names
(`refusal-text-uncovered`).

**Then map every acceptance criterion to the test file that will own it**, and
write the map into `## Build log` before you spawn. A criterion with no owner
is a spawn defect, not a Phase 5 finding: both Phase 5 diffs (the unit
author's map against `PROMISE_CHECKLIST`, the integration author's against the
*criteria*) run after the fan-out, where the cheapest fix is already a
re-spawn, and a criterion the integration author disclaims and the contract
under-specifies is checked by neither. `/plan` wrote each criterion's
`(owner: …; env: …)` annotation from the package table it built; re-check it
against the table you are spawning from, and treat the **env** half as a hard
flag: a criterion whose env names services this machine cannot provide — a
live database, a deployed host — is a `/plan`-shaped defect. Fix it now: name
the substitute environment in the criterion (the VM, the container, the CI
job), or send the dossier back to `/plan` with a note.

**Derive `unit-test-author`'s promise checklist mechanically, now — not by
hand at Phase 5.** The observability pass you already owe every documented
member (`references/formats/dossier.md` § "The observability checklist") is the
derivation: keep its output. One line per member per category the docstring
actually states — return meaning, named error, order, empty case, invalid
case, concurrency semantics, and the derive-set each assertion shape needs —
becomes `PROMISE_CHECKLIST`. Write it as the artefact
`python3 scripts/build_records.py checklist write <dossier>` (one
`member — category: promise` line per promise, from stdin; it lands in
`.discovery/checklists/<ID>.md`) before you spawn; the gate checks that the
file exists and covers the contract's members, and its failure names the
missing IDs. The write prints the line count per `[IT]`, `[UT]` and untagged: do not count tags with `grep` or `wc`. Each line quotes the doc comment it
derives from as `doc: "<verbatim phrase>"`: copy the phrase from the stub, do
not reword it, and name in the line's strong form only values and types that
the quote or a criterion names. `check_payload.py` refuses a quote that is not
in the stub's comments (a reworded or invented promise), and warns on a bare
line beside a quoted one. Pass it verbatim in the unit author's
payload beside `CONTRACT`. A promise missing from a test traces to a thin
checklist: a Phase 3 defect to fix in the checklist and the contract
together, never a reason to ask a blind agent to re-read what its payload
never named. A line whose expected outcome is negative (refused, `None`,
`Ok(None)`, no event) carries an `input:` that passes every other guard the
contract documents on that path, so a mutant that deletes or weakens the one
guard under test turns that test red. `check_payload.py` warns on a negative
line with no `input:` before the fan-out.

Detail: `ref_section` with `phase-3-conditional` and the heading "A leaves-state-unchanged promise is before-equals-after, never an absolute value". (when the contract says calling a member leaves the caller's state (traps, options, umask, cwd, environment) as it was.)

**Match the checklist's ids to the repo's own coverage script, before
deriving it.** When the target repo owns a promise-coverage script, read its
promise-line regex first and derive `PROMISE_CHECKLIST`'s ids in that
grammar, not a free-form one. Log `CHECKLIST-IDS: <script> parsed <N>/<N>
lines`, or `CHECKLIST-IDS: none — no coverage script`, into `## Build log`
before you spawn; `validate_pipeline.py --pre-fanout` requires the line and
refuses a `parsed 0/` result — that means the ids don't match the grammar,
so re-derive them in it, never fall back to a Phase 5 manual diff.

Detail: `ref_section` with `phase-3-conditional` and the heading "Grep for census pins the contract shifts, and log CENSUS". (when the contract adds a migration, a table or a counted file, moves code or a file, changes a string identifier's shape, or tightens a value (a validated member, a required constructor parameter, a defaults entry: census its producers), or flips an always-on behaviour to opt-in (census the codes it emits and the expected-defaults dumps, log `CENSUS-EMITTED:`); otherwise log `CENSUS: none — <what was grepped>`, which `--pre-fanout` requires every run.)

**After the contract commit, regenerate what the repository derives from it.**
`python3 ${PLUGIN_ROOT}/scripts/stub_preflight.py --root <X> --base <baseline_commit> --dossier <dossier> --log <dossier> --skip build --repair`
runs the repository's generated-file checks and repairs (an inventory, a
diagram anchor, an index), checks the migration numbers, and lists the files
that still spell a name the contract removed: each `DROPPED … owner: UNOWNED`
row is a `CENSUS:` row you have not written yet. Commit a repair as its own
commit on the contract. A repository with no entry in
`config/stub-preflight.json` still gets the last check.

**Every prose promise in `## Contract` maps to a criterion.** Each sentence of
the contract's prose (outside code blocks) that promises observable behaviour
of a binary, a wiring step, an environment variable, a router mount or a
deployment input names a token: an ALL_CAPS env var, a route path in backticks, a `bin/x` path or
"the `x` binary". Some acceptance criterion must contain that same token; a
promise with none is a pre-fan-out gap — add the criterion before you
spawn, or state in the build log why none is needed. Log `PROSE-PROMISES: <N>, <M> without a criterion` into `## Build
log`; `validate_pipeline.py --pre-fanout` runs the same check on the dossier
and lists each uncovered token as a WARNING; it does not block the fan-out.

**A frozen count or oracle carries its derivation command beside the
number.** Write `12 tables (grep -c 'CREATE TABLE' migrations/*.sql)`, never a
bare `12`. Where the command and the frozen number disagree, the mechanism
wins: record an erratum in `## Build log` and fix the number; no test is bent
to match a stale total. An oracle never derives ground truth by running the
subject afterwards, because it then asserts whatever the subject does; it must
be constructible without invoking the subject.

**Test the binding of a contract constant, never its literal.** A checklist
line whose oracle is a literal equal to a contract constant (`CHECKS ==
["record"]`) is refused: no package owns the constant and the stub already
holds the value, so the line passes against the stub and proves nothing. Write
the line against what the value does (the names a run reports equal the list).
`--pre-fanout` warns on a contract constant with an empty placeholder whose doc
comment names members; write it at its final value (Phase 2).

**Eight diffs over the checklist, before anything spawns:**

1. **Slice it per surface, and make the slices add up.** Each unit author gets
   exactly the lines its surface can observe — but every line lands with
   exactly one author, and the slices reassembled must equal the whole. A line
   nobody owns is a promise no test will assert. Enumerate every contract
   surface, integration ones as much as unit ones (a surface handed prose
   contributes no lines), with the criteria as an input and never the source;
   a promise that needs a real service still gets a line naming the mechanism
   that induces it, or an accepted gap with its reason. A line whose rule has
   no subject on an author's surface is dropped for that author or says so on
   the line: a blind author cannot tell a promise that does not apply from one
   it failed to cover.
2. **Diff it against the acceptance criteria.** Every criterion must trace to
   at least one checklist line *at least as strong as the criterion*. A
   checklist line that cites a criterion while observing less than it passes
   the Phase 5 coverage gate and ships an unobserved criterion — the most
   expensive defect this gate can hide, because everything reports green.
3. **Audit the seams it names.** Every member a checklist line exercises must
   appear in the contract with its **visibility stated** — `pub`, `public`,
   exported. A blind author compiles against the contract text alone; a seam
   with unstated visibility is a compile error it cannot resolve, and a
   guaranteed `GAP:` return or row-3 arbitration.
4. **Diff it against the tests that already exist.** On a surface that already
   has a test file, grep the tree for a test that observes each line; where
   one does, cite the line on that test in place, drop it from the new
   author's slice, and name in the payload the test names it must not reuse.
   A blind author told to cover a promise an existing test owns writes a
   second test for it — the recorded case duplicated half a file under three
   identical names and passed the coverage gate throughout, because the gate
   asks whether a line has an owner and cannot ask whether it has two.
5. **Stage every non-contract surface it names.** Collect the types a line's
   assertion must construct or call that live outside the contract files — a
   repo grant, an id type, a port helper, a credential constructor — and
   stage their signature surface under `.agent-staging/contract-support/` in
   `X` at fan-out, named in the payload as `SUPPORT_PATHS`
   (`references/payloads/unit-test-author.md`). A blind author cannot invent `RepoGrant::mint`
   from a docstring that names it: the recorded run paid three `GAP:` round
   trips before the surface was staged mid-flight. `check_payload.py` warns
   when a checklist line names a type found in neither `CONTRACT` nor
   `SUPPORT_PATHS`.
6. **Check the derive-sets.** Every bound a checklist line names — `Debug`
   for `expect_err`, `PartialEq` for equality, `Clone` for a second move —
   is on the stub's type, or `FIXTURES` names the house idiom to use instead.
   The stub's derives compile without any of them, so nothing but this diff
   catches it before the Phase 5 commit fails to compile a blind author's
   file (`references/formats/dossier.md` § "The observability checklist").
7. **Tag every line that states the whole result.** A line whose text
   states the whole value — "gives exactly", "gives `[A, B]`", a full list
   — carries `[whole-value]` and is asserted as one equality over the whole
   value; a line that states membership only carries `[member]` and is
   asserted on the whole element (`references/formats/dossier.md` § "The
   observability checklist"). An untagged whole-result line reads as
   description to a blind author, which then writes a length check plus an
   `any(...)` — green on the correct body, and found only by the Phase 6
   mutation check: six survivors from three authors in one recorded build,
   every one on such a line, three delete-first rewrite rounds to fix.
   `check_payload.py` warns on an untagged "exactly" line.

When the change alters a property of the bytes a system stores, sends or
receives (size, encoding, compressibility, alignment), find every existing
fixture whose assertion rests on that property before the fan-out and re-derive
its inputs; where a payload tells an author to copy such a fixture, write the
re-derived requirement into it, since the author cannot discover it.

Detail: `ref_section` with `phase-3-conditional` and the heading "Tag the lines that hold over a whole domain as properties (Eight diffs, item 8)". (when `PROPERTY_LIBRARY` names a library; with none, tag nothing.)

Detail: `ref_section` with `phase-3-conditional` and the heading "A contract the plan already reviewed: re-review only what changed". (when `.discovery/contract-review/<ID>.json` exists beside the live dossier.)

**The independent contract review — spawn `contract-reviewer` now, before the
fan-out.** You wrote the contract and derived the checklist; a defect in
either is invisible to you for the same reason. `contract-reviewer` never
sees the dossier, the plan, or your checklist — its payload is the
materialised contract files (`CONTRACT_PATHS`), the acceptance criteria
verbatim, and the observability-checklist rules (`CHECKLIST_RULES`), and it
derives its **own** `PROMISE_CHECKLIST` from the stubs alone. `CRITERIA` holds only the
criteria a stub must carry; one owned by an integration test or the stack goes
in `CRITERIA_NOT_FOR_STUBS` (id and owner), which the reviewer never reports as a defect. **When a stub
extends a base class that is not in the contract, stage that base's template
method in `BASE_TEMPLATES`** (`path:start-end`, the template method and what
it runs before the hook): the reviewer checks every edge promise on the
subclass against it. One build promised an empty output map for zero formats
and single handling of duplicate targets, but the sealed base raised and
refused first; two arbitrations, two re-spawns and the last arbitration round
paid for it.

Compose the payload with one call and lint it; never type it:

```bash
python3 "${PLUGIN_ROOT}/scripts/compose_payloads.py" --kind contract-reviewer --dossier <live dossier> --root <X> \
  --host claude --stage-blocks --out <X>/.agent-staging/payloads/CR.md --contract-paths '<stub files, relative to X>' \
  [--set BASE_TEMPLATES=<path:A-B>]
python3 "${PLUGIN_ROOT}/scripts/check_payload.py" <X>/.agent-staging/payloads/CR.md --kind contract-reviewer --host claude --worktree <X>
```

The script splits the criteria (`CRITERIA` and `CRITERIA_NOT_FOR_STUBS`) and
writes the checklist rules; `BASE_TEMPLATES` is the one field you add. Spawn
with a one-line task statement and the file's fields verbatim; the staged
checklist stays a path. When it
returns, diff its checklist against yours line by line:

Detail: `ref_section` with `phase-3-conditional` and the heading "Settling the contract-reviewer's return: disagreements, AMBIGUITY and DEFECT lines". (when it returns; settle each `AMBIGUITY:` yourself, fix each `DEFECT:`, and fix the contract and checklist together on any disagreement.)

This review runs on every build; it is the counterweight to self-refereeing,
and it is cheap next to one blind re-spawn.

**Run the repository's own text gates over the materialised contract, now.**
Every check that reads source text — lint, spelling, policy-value checks —
runs in CI over your contract files eventually. Run them here, over `X`,
before the fan-out: a gate that first fails after the merge fails with no
test output naming the cause, and you pay a full review round to find what a
ten-second check would have said.

**Decide the test files themselves, not just their owners — no test author can
add one.** An author writes exactly the paths you name and nothing else:
`unit-test-author` reads only what its permission map admits — nothing at
all under Claude Code — so it cannot
see that the one file you gave it is becoming a thousand lines over four
unrelated classes, and `integration-test-author` owns only the paths you
named. The split you hand out is the split you get. Plan it before you spawn:

- **One test file per contract surface** — per class, per module, per protocol —
  and one `unit-test-author` per surface to own it. Two surfaces pointed at one
  path produce a file carrying tests for unrelated types, and that file is
  expensive twice over: nobody can read it, and a `GAP:` on one surface re-spawns
  an author that rewrites the other surface's tests along with its own.
- **A surface that needs more than one file must be given more than one path.**
  A wide error enum, a table-driven case set, fixtures worth isolating on their
  own — name every path up front in that author's payload. Three named paths
  produce three files; one named path produces one long file, and the author had
  no way to know you wanted otherwise.
- **Keep every blind-authored file small — one flow, one surface, or a few
  criteria.** A blind author composes with no formatter and no compiler, in
  messages that race the runtime's stream timeout as they grow; the smaller
  the file, the sooner it lands and the less one `GAP:`, vacuous test, or
  row-3 re-spawn throws away.

Size is your call to make here because it is the only place it can be made. The
same holds for `integration-test-author`: split by flow, not by dossier, when a
dossier describes more than one.

The unit test author never sees the criteria — its payload and its read map
are its whole world. So a criterion that states a scale the contract does not
(a count, a size, a concurrency level) must travel into that author's payload
as an explicit strength requirement — in `FIXTURES` or `TEST_FRAMEWORK`,
phrased as a property of the contract surface, never as a criterion number —
or the contract itself must be fixed to state the scale.

**The visual review — the last step of Phase 3, before any Phase 4 spawn; every
build, no size gate.** The owner sees what the change does to the system
before an implementer starts. It is its own step: the `contract-reviewer`
payload holds no diagram file and no dossier text from this step.

1. Mark the dossier: `dossier_edit.py set <dossier> 'visual_review=required'`
   (this switches the gate on for this dossier). Then run `python3 scripts/vr_prepare.py <repo> <ID> --base <baseline_commit> --head X`
   (`X` = the contract commit). It writes `.discovery/visual-review/<ID>/work/`
   and prints a compact JSON summary.
   - **Exit 3, `"status": "unsupported"`:** the review reads Rust (Cargo), Python and C#, and the repo
     has no `Cargo.toml`, `.cs` or `.py` file (for example Go or TypeScript only). A known limit, not an error: log `VISUAL-REVIEW: skipped — unsupported repository (<the JSON's reason>)`
     as a build-log line, run `dossier_edit.py set <dossier> 'visual_review=skipped — <reason>'`,
     (`skipped-<kind> — <reason>` is accepted as the same record; `dossier_edit.py unset <dossier> visual_review` removes the switch),
     and go on to Phase 4 without asking the owner. Steps 2 to 5 do not run. Phase 9
     authors the seq graph by hand (its "No visual review" source).
   - **Any other non-zero exit** stops the step: log
     `VISUAL-REVIEW: skipped-error — <step the JSON names>` as a build-log
     line, report it, and stop; never invent the facts by hand. The gate refuses
     `skipped-error`: if the owner says go on without diagrams, record
     `VISUAL-REVIEW: skipped — <reason>` and set the switch to `skipped — <reason>`.

Detail: `ref_section` with `phase-3-conditional` and the heading "Visual review, steps 2 to 6: author, validate, intent, owner question, record". (only when step 1 did not exit 3, so the repository is supported; the fan-out waits for `VISUAL-REVIEW: approved`.)

**Driver (`ASD_DRIVER_PRE_FANOUT_CHECK` is `on` or `shadow`).** The exact command, run from the build worktree X (`<ID>` is the bare dossier ID, e.g. `W-014`; the driver finds `.discovery/dossiers/<ID>-*.md` in the main checkout or X, and when both have it, reads the copy with the longer build log, the live one): `python3 "${PLUGIN_ROOT}/scripts/pre_fanout_check.py" --dossier <ID> --worktree <X> [--gates <gates file>]`. It runs the pre-fan-out mechanics (validation, receipts, criteria owner/env map, census grep, frozen counts, gates, slices vs checklist; `--gates` runs only the lint, format, check and kindless (policy) gates over the stub contract, never compile or test gates; a run past 600 s is a finding, never exit 2) and prints evidence only; you rule on it. Exit 2 means a surprise: do the step by hand. In `shadow`, do the manual steps exactly as today, then run the driver once afterwards with the same command (no `--log`) and ignore its output for every decision; it saves evidence to `.git/asd-drivers/driver-shadow/` for the rollout report. A call with missing flags only records a surprise and tells the rollout nothing, so copy the command whole. Unset or `off` means ignore this paragraph.
