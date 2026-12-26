<!-- /work-on, Phase 7, triggered parts. phase-7.md names each trigger; read the
     one section with ref_section, never the whole file. -->

# /work-on Phase 7 — triggered parts

Parts of the Phase 7 review cycle that apply only when their case arises. `phase-7.md` names each trigger.

### Rule on every exclusion before you spawn

**Rule on every exclusion before you spawn.** A file outside every shard is a
file no pass reads. `review_shards.py` leaves out tests (Phase 6 referees
them), lockfiles (the dependency audit reads them), documents, binary files
and generated files: defaults for a repository whose product is code. It
prints each left-out file that no other step reads under `not sharded`, and
the `--out` file lists all of them under `left_out_files`.

- **Read every printed line.** A file that is part of what this change
  delivers belongs in a shard: a prompt or a rule in a `.md` file, an `.svg`
  drawn by hand, a generated file edited by hand.
- **Pull such a file in with the script.** Run `review_shards.py` again with
  one `--add '<glob>'` per path and the same `--out` and `--log`. The newest
  `REVIEW-SHARDS:` line is the plan.
- **Never put a left-out file into `SCOPE` with `--scope-add`.** The coverage
  count reads the plan, so a path outside the plan has no pass on the
  record.

### A lens that died mid-pass has reviewed nothing

**A lens that died mid-pass has reviewed nothing.** Its partial text reads
like a verdict — "this looks solid so far" — and is not one: a lens that
stopped before three of its five locations has reviewed neither. **A lens that
ran out of steps says so**: every reply ends with an `UNREACHED:` line
(`sub-agents/reviewer.md`, Output). Each return writes its own `REVIEW-LENS:`
line by script, and `review_shards.py --coverage` counts those lines: you
write none, and a partial return is never a `PASS`. What each line asks of
you:

- **`died`, `unread`, `base-moved`, or no line: spawn that lens again on the
  whole shard**, with the same payload.
- **`incomplete`, or `CHANGES-REQUIRED` with unreached locations: keep its CRs
  and compose one rest pass.** Add `--scope-rest --set 'SCOPE=<the return's
  unreached locations, one per line>'` to the shard's compose command. Label
  it `r1 <lens> s<n> rest`.
- **A return that names no unreached location gets the whole shard again.**
- **A rest pass that again leaves locations gets one more rest pass**, on its
  own unreached list.

### Prove each DEFECT before anyone fixes it

- **Prove each `DEFECT` before anyone fixes it.** A defect claims the code
  breaks a `CONTRACT` promise no test pins, so the proof is that test. Per
  defect (`defects`, or `check_crs.py`'s `prove` lines), re-spawn
  `unit-test-author` with the contract member, the defect's `Contract`, `Input`
  and `Expected` lines, and nothing about the implementation; then run
  `run_tests.py --test <name> --expect red` on the current head. `PROOF: red`
  → log `- r<n> <lens>: DEFECT-<lens>-<k> proven — <test> red on <sha>`, commit
  the test, and the fix implementer's `FAILURES` names it; the fix round is
  done when `--expect green` holds on the fixed head. `PROOF FAILED` (the test
  passes) → the defect is not real: log `not proven`, drop the section from
  the fix document, keep the test (it pins a promise). `PROOF REFUSED` (it never
  ran) is no verdict: fix the test, never the defect. A defect is never fixed
  unproven, and a reviewer's word is not proof.
- **A defect proof after the strip.** Under the profile's `contract_docs:
  strip_before_push` the stubs hold no contract doc lines. The proof payload
  quotes the dossier's `## Contract`, and `check_payload.py --worktree <X>`
  accepts that quote. A quote that is in neither the stubs nor that section is
  refused. Never skip the proof because the stubs lost their doc comments.
- **A defect whose promise is in the dossier, not the contract**
  (its `Contract` line cites `DOSSIER` and a heading): the contract was silent.
  When an acceptance criterion states the promise, the proof is an integration
  test (`integration-test-author`, same red-first run). When only the problem,
  approach or non-goals state it, rule first whether the contract is
  incomplete: a low-impact gap you rule and log as `PROVISIONAL-RULING:`, a
  behaviour or contract change goes to the owner (`--kind design`). No fix
  before the ruling and the red test.

### Check who may apply each CR before you route it

- **Check who may apply each CR before you route it.** A test CR that
  re-spawns an author after the merge composes its `CONTRACT` from the
  dossier's `## Contract` (`--dossier` on compose or `--refresh-contract`),
  never from the contract files, which hold implementation bodies now. The fix
  implementer owns source and never a test. **You never apply a test CR yourself either**
  — you referee tests, so you must never author them; a test diff is always
  a test agent's work. A CR against a test path routes by what it touches:

  - **Every CR on a unit-test file goes back to `unit-test-author`** — the
    cosmetic ones and the assertion-touching ones alike. Re-spawn it with the
    CR folded into its payload, by the Phase 4 mechanic: it reads the file (its `Read` reaches the
    test families) and rewrites it whole, with the CR's tests named. Pass the finding and
    the constraints, and nothing about the implementation. A one-line CR
    costs a one-line edit; verify it regardless with
    `check_harness_edit.py --diff ORIGINAL MODIFIED` over what came back —
    exit 0 proves a non-assertion CR stayed non-assertion.
  - **CRs on an integration-test file** go back to `integration-test-author`,
    which can already read the file; no maintainer needed.
  - **A `tests` CR is proven against the risk it identified.** After the
    author returns, repeat the affected test or reproducing group under the
    relevant conditions (Phase 6), recording command and outcomes. For a
    static finding, verify the mechanism and run the affected tests. Resolve
    observed flips only after the reproduction passes every run. That repeat
    closes the CR, because reading the test again cannot show what it does
    under load. A
    `PRODUCT-RACE:` note from the `tests` lens is not a CR: it is a Phase 6 row-6 arbitration, ruled
    on its mechanism before any CR is routed. A `FLAKE-EXEMPT:` note is neither
    of these. Add it as a row of the repo's `.flake-risk-exempt.md` (create the
    file with the table header `flake_risk.py` documents) in the commit that
    carries the round's fixes. Copy the mechanism verbatim: the row is the
    ruling, and the script refuses a row that has no reason.

  Record the routing on the CR's ledger line. A conforming CR that no
  available agent may apply is a routing question: take the recommended routing and log it (the owner only if every routing changes a contract), never a
  demotion — demotion is for missing evidence only, never the merits.

### A fix or check round goes to the agent that holds the context

- **Under Claude Code, a fix or check round goes to the agent that holds the
  context** — the original reviewer for its own check round, the original
  author for a test CR, a fix implementer you spawned yourself (one the workflow
  spawned is re-routed, below) —
  by `SendMessage` to its agent ID with only the new CRs or the `PRIOR_CRS`
  answers, per `phase-4.md` ("Under Claude Code, resume instead of
  re-spawn"). Reviewers a workflow spawned have no ID in its result, and an
  id scavenged from the workflow's transcript directory is refused all the
  same: a check round re-spawns them with the full payload, by the workflow
  again. A fix round after a contract change is a full re-spawn.

### One fix spawn per package per round, with the place to start

**A round's change requests are one fix spawn per work package, never one
per change request or per pass.** Collect every kept CR of the round from all
the returns first, rule the conflicts, then compose once: `compose_payloads.py
--crs` routes each CR to the package owning its `Location` and writes one
payload per package carrying all of them. A package with no open CR gets no
spawn. When a Phase 6 correction for the same package is still open, it goes
in the same spawn (its `FAILURES`, the review's `CRS`), never a spawn of
its own beside it. Each payload also carries `CR_EXCERPTS`, written by the
composer from the tree: the lines now at each CR's `Location`, so the
implementer opens the spot instead of searching for it. The excerpt is
mechanical and never replaces `CRS`, which stays the reviewer's bytes.

### Check the fix footprint against the CR footprints

- **Check the fix footprint against the CR footprints.** After the fix
  implementer returns, diff what it touched against the union of the CRs it
  was given: a path inside `SCOPE` that no CR named is surplus work, and
  surplus work has had no review. Do not forbid it outright and do not merge
  it blind — spawn **one scoped review**: a single `reviewer`, `LENS:
  defects`, over just the surplus locations, named as locations (`--set
  'SCOPE=…'`, no `--review-shard`), one read, same evidence bar.
  Log the surplus paths and the scoped review on the ledger.
- **The paths that a contract amendment's fix touched are surplus in the
  same way.** No CR named them, and the amended code is new. They get the
  same scoped review.

### On a check round, honour one asymmetry

**On a check round, honour one asymmetry:**

- A check round asks one thing of a pass: is each of its own requests
  resolved. Beyond those verdicts it returns only a defect on lines the fix
  changed, so say in `PRIOR_CRS` what the fix changed for each request
  (`references/payloads/reviewer.md`). `tests` has no check round.

### Under Claude Code, send the round through the workflow, once

**Under Claude Code, send the round through the workflow, once.** Compose and
lint the round's payloads as above, then call the `Workflow` tool with
`name: "agentic-software-development:phase7-review"` and `args`, an array with
one object per pass. The sweep is one call per shard and one for the passes
over the whole change, all in the same message; a check round is one call.

**Pass the manifest, not the items.** Each call has its own batch file (`phase-4.md`); pass `args`, with the manifest the
composing call wrote for it, as
`{ "manifest": "<batch file>.manifest", "root": "<X>", "dossier": "<the live dossier>", "pluginRoot": "<${PLUGIN_ROOT}, absolute>" }`.
The workflow runs `prepare_wave.py --emit-args` itself, which lints the manifest and makes every item from its
payload: lens, round, shard, `rest`, label, hash, `reportDir`, the base of `X` and the `footprint` of a check round.
It leaves the `proof` lens out. A call launched again for some of its passes gets its own batch file. The items it makes have the shape below; write them by hand only when the script
refuses and the refusal is not yours to fix.

```
{ "lens": "defects | reuse | journey | whole | architecture | simplicity | surface | tests",
  "label": "r1 defects s2",
  "payloadPath": "<the linted reviewer final, absolute, under <X>/.agent-staging/>",
  "payloadSha256": "<its hash>", "round": 1, "shard": 2,
  "reportDir": "<X>/.agent-staging/reviews", "pluginRoot": "<${PLUGIN_ROOT}, absolute>",
  "dossier": "<the live dossier, absolute>",
  "footprint": [ "<a check round only: the list of the `footprint:` line>" ],
  "baseRoot": "<X>", "baseHead": "<git -C X rev-parse HEAD at the launch>", "baseBranch": "<X's branch>" }
```

A call takes at most seven items: the passes of one shard or those over the
whole change, and `tests` in the call of shard 1. Never put the `proof` lens
in it: spawn that one beside the call (`phase-proofs`, "Phase 7 — the proof
lens"). `baseRoot`, `baseHead` and `baseBranch` (with `pluginRoot`) record the
base worktree at the launch; the round's script call checks it at the return,
and a lens whose base worktree moved comes back `incomplete` with
`base_moved: true`. Never move that checkout while the round runs.

- **`shard` is the shard, or the pass number over the whole change, the
  payload was composed for.** It sets the ledger
  ids: shard 1 keeps `CR-<lens>-<n>`, and from shard 2 on they are
  `CR-<lens>-<shard*100+n>`. The `tests` item has no `shard`. An objection's
  id also names the round from round 2 on (`OBJECTION-defects-r2-1`), so a
  later round never repeats an id that the gate already holds.
- **`"rest": true` goes on a rest pass** (a payload composed with
  `--scope-rest`): its ledger ids start 50 higher, so they never repeat the
  first pass's.
- **`dossier` makes the round's script write the build-log lines of every
  return**: its `REVIEW-LENS:` line, each `NOTICED:` line and each
  `OBJECTION:` line. Always pass it.
- **A check round's item carries the `shard` and `rest` of the pass whose CRs
  it answers**, so `answers[].ledger_id` is the id on the ledger. Its payload
  is composed without `--review-shard`: its `SCOPE` is the footprint of those
  CRs, so its return counts for no shard.
- **A check round's item carries `footprint`**: the locations those CRs name
  (`Location`, `Siblings`, the files a structural fix added). Write them all in
  `SCOPE` or `PRIOR_CRS`. `compose_payloads.py` then prints a `footprint:` line.
  Paste its list into the item, and never build the list yourself. The workflow
  puts an unreached row in a file outside them in `out_of_round`. Such a row does
  not make the lens `incomplete` and gets no rest pass. A row stays in
  `unreached` when it names no slash-separated file with an extension. Without
  `footprint`, every unreached row counts, and `notes` says so.

Pass `args` as a JSON value, never as quoted text. A JSON-encoded string of the
array is parsed; a string that does not parse, or parses to something other
than an array, is refused with "args is a string; pass the object".

`pluginRoot` is what lets the round's documents be written by one script call
(`scripts/verify_wave.py`) in one cheap spawn for the whole round; without it
each document costs its own spawn.

Each reviewer reads its final itself, as in Phase 4's workflow wave: never put
a payload into `args` or a script, and never write or copy a workflow script.

The reviewers run concurrently, each returns its findings as a
structured object, and a cheap agent keeps each verbatim document in
`reportDir`. The call returns a run ID at once (log `WORKFLOW: phase7-review
r<n> run <runId>`); the result arrives as the run's completion, one object per
pass:

```
{ "label": "r1 defects s2", "lens": "defects", "round": 1,
  "verdict": "PASS | CHANGES-REQUIRED | incomplete | unread | died",
  "crs": [ { "id": "CR-1", "ledger_id": "CR-defects-201",
             "severity": "blocking | should-fix", "location": "path:line",
             "claim": "<the heading's one-line requirement>", "missing": [] } ],
  "defects": [ { "id": "DEFECT-1", "ledger_id": "DEFECT-defects-201",
                 "location": "path:line", "input": "…", "missing": [] } ],
  "objections": [ { "id": "OBJECTION-1", "ledger_id": "OBJECTION-defects-201",
                    "location": "path:line", "severity": "blocking | should-fix",
                    "claim": "…", "proposed": "…", "moves": "…", "missing": [],
                    "line": "<the build-log line>" } ],
  "objections_logged": true,
  "sets": [ { "name": "architecture", "checked": "…", "result": "clean | <ids> | NOTICED" } ],
  "answers": [ { "id": "CR-1", "ledger_id": "CR-design-201",
                 "status": "resolved | not-resolved", "detail": "…" } ],
  "unreached": [ "<a SCOPE location the reviewer did not read in full>" ],
  "out_of_round": [ "<check round: an unreached row outside the footprint>" ],
  "notes": "…", "document_path": "<the verbatim document, empty on PASS>",
  "noticed": [ { "location": "path:line", "kind": "…", "issue": "…", "line": "<the build-log line>" } ],
  "noticed_logged": true, "lens_logged": true, "lens_command": "" }
```

**The script writes the build-log lines of a return, never you.** When
`lens_logged` is false, run `lens_command` as it stands: it writes that
return's `REVIEW-LENS:` line. When `noticed_logged` is false and `noticed` has
entries, put each `noticed[].line` in the round checkpoint's `log`. When
`objections_logged` is false and `objections` has entries, put each
`objections[].line` there too. A
`NOTICED:` line holds the pull request until it is answered when it names a
place that the change wrote, or a file that the gate cannot find (`phase-7`,
"Answer the measured facts"). Every `OBJECTION:` line holds it too. The `REVIEW-LENS:` line names the objections of its
return, and `fact_gate.py` holds each id it names: an objection whose line
you did not log is still open.

**`sets` is what each pass checked, per question set.** Read it before you
rule a pass done. A set of the pass's `QUESTION_SETS` that `sets` does not
name was not answered: spawn that pass again on its shard with the same
payload, once.

`review_groups.py --rule` writes the `## Build log` ledger line of each change
request (`phase-7`, "Rule once per place"); on a check round you write one per
entry of `answers`. **Demotion is the script's**: a CR whose `missing` is
non-empty is `demoted (<missing>)`, one with an empty `missing` is `accepted`, and
you never read the document to decide either.
Read a CR's section of `document_path` only to check a CR whose evidence you
cannot judge from its claim. The document is read once more,
when you compose the fix implementer's payload: `review_groups.py --fix-doc`
writes the sections to fix from the ledger
(compose from that file: never retype or edit it). A `died` or `unread` lens
has reviewed nothing: call the workflow again with that lens alone and the
same payload; it is never `PASS`. An `incomplete` lens replied `PASS` with
locations in `unreached`: the workflow never reports that as a pass, and
neither do you. Call the workflow again with that lens alone on a rest pass
over the `unreached` locations ("A lens that died mid-pass has reviewed
nothing"). A `CHANGES-REQUIRED` with a non-empty `unreached` keeps
its CRs and gets the same rest pass. **A note that says a location was "not read" / "not opened" beside an empty `unreached` flags the lens `incomplete` too (a malformed return), and `UNREACHED: none (<note>)` reads as none: only path-like tokens count as locations.** **The workflow fills `unreached`
from the reviewer's own text, not only from the structured field** (#399): every
`UNREACHED:` line of the document and of the notes (inline or as bullets) joins the
list, and the return's `notes` then starts with `[unreached filled from the
reviewer's text...]`. So a lens whose document names unreached locations never comes
back `PASS` with `unreached: []`; it gets the rest pass over those locations. A check round calls the
workflow with only the lens passes that have an open CR, each payload carrying its
`PRIOR_CRS`.

1. `reviewer` `LENS: defects`, on each shard — the sets `correctness` (does
   the change do what the dossier asked, on every input), `performance`
   (complexity, work amplification, allocation, blocking) and, where the plan
   names it, `security`: input at the trust boundary, authentication,
   authorisation and tenancy, secrets, abuse limits, injection, data exposure,
   and whether a failed check refuses. It answers every trigger category of its
   shard on the record.
2. `reviewer` `LENS: reuse` and `LENS: journey`, over the whole change, or
   `LENS: whole` for both on a change of one shard — `reuse` asks
   `architecture` (boundaries, dependency direction, duplicated knowledge) and
   `simplicity` (what exists twice); `journey` asks `journey` (each step, each
   route's permission, each boundary between layers) and, where the plan names
   it, `ux`. In the deep layout `architecture`, `simplicity` and `surface`
   (`style`, `performance`, `ux`) read each shard instead.
3. `reviewer` `LENS: tests` — **in round 1 only, and only when it is due**:
   the build added or changed a test file, and Phase 6 logged a `FLAKY` test or
   `FLAKE-RISK:` found a marker there. Its `SCOPE` is those test files, each
   with its marked lines and the names of any test that flipped, and its
   `RUN_EVIDENCE` carries the `STABILITY:` line. It reviews whether each test
   observes its promise reliably under load — never coverage, never what is
   asserted. When it is not due, log `TESTS-LENS: not due — FLAKE-RISK none, no
   observed flake`.

**The `ux` set is due where a shard holds a path of the profile's
`proofs.gui.paths`.** In a repository whose profile names none, a criterion
tagged `env: gui` makes it due at a screen's file (`.tsx`, `.jsx`, `.vue`,
`.svelte`, `.html`, `.css`, `.scss`). When the proof phase took captures, a
`journey` or `whole` payload gets the saved page texts by itself
(`PAGE_TEXTS`, matched on the journey id in each flow's name); pass the after
bundle as `--set CAPTURES=<after bundle>/manifest.json` on the pass that holds
`ux`, so it opens the screenshots. The set asks whether a user learns what
happened, whether what the screen says is true, and whether it adds a second
surface where one exists.

### Resolve RULES once, narrow it by question set, and the evidence bars

**Resolve `RULES` once, then narrow it by question set.** Run
`ocr delegate rule --format json <the files of the shard plan>` — it returns per-path
review checklists, grouped so files sharing a rule appear once. A shard's
payloads carry the groups that name one of its files, and a pass over the whole
change carries all of them. This is
deterministic rule resolution, not a review: it calls no model, and the rules
are keyed on file type alone, so they carry nothing about what changed and
cost the reviewers no blindness.

**The narrowing is yours and it is not optional.** `ocr` returns one combined
checklist per path — correctness, security, performance, maintainability,
tests in a single block. Split the resolved text by question set before it
becomes a payload field, and give each pass the items of its sets
(`shards[].passes` of the plan names them): correctness, error-handling,
contract, concurrency-safety and security items go with `correctness` and
`security`; coupling and boundary items with `architecture`; readability,
naming and documentation items with `style`; complexity and allocation items
with `performance`. Drop what belongs to no
set — test-coverage rules in particular, because you referee tests and no
reviewer authors them. Rules on test determinism and isolation go to `tests` when
it is due, and are dropped when it is not. Pass `RULES: none` when nothing resolved or `ocr` is
absent; never leave the field out, and never paste the ungrouped block.

`RULES` ranks below `STANDARDS`, `CONTEXT_DOCS` and `ARBITRATIONS`: it knows
the file's language and nothing about this repo. A reviewer that sets a rule
aside for one of those says so in its notes.

**Each question set carries its own evidence bar** (`references/reviewer-lenses/`): performance
states the input scale that makes the cost matter, correctness states the
broken promise and a concrete input, style states the observable
reading cost, ux states what the screen says falsely or leaves unanswered, architecture states what goes wrong or the written rule broken, security states the caller, the input and what that caller gets, simplicity states both places of one fact. A CR
without the evidence of its set is a note, not a change request — **a matched
`RULES` item is not evidence and never substitutes for it.**

**The green suite is the invariant.** Every change request must be
behaviour-preserving under it. A change request that needs a test changed to
pass is out of bounds as a CR. A reviewer that thinks the *behaviour*, a
contract member or the approach is wrong files an `OBJECTION-n` — the
contract owns behaviour, the contract is yours, and the fact gate holds the
objection until you answer it (`phase-7`, "Answer every objection before the
fix round"). The `tests` lens is the one lens whose CRs change test
files, and its bound is the same in kind: each CR keeps what the test asserts
and changes only how reliably it observes it.

### Spawn the implementer in MODE: fix with the merged change requests

Spawn the `implementer` in `MODE: fix` with the merged change requests.
The fix round is mechanical, never composed by
hand. In round 1, `review_groups.py --root <X> --round 1 --dossier <live> --fix-doc
<X>/.agent-staging/reviews/r1_fix.md` writes the review requests the ledger rules
blockers; when it says there is none, there is no fix document. It holds no
measured fact and no noticed item, so pass `r1_facts.md` to `--crs` beside it. In
a check round, which answers earlier requests, it is `check_crs.py <document>
--drop <ids> --out <fix doc>` per return. Then
`compose_payloads.py --kind implementer --dossier <live> --root <X> --host claude
--crs <fix doc>[,<fix doc>...] --out <X>/.agent-staging/payloads/fix-wave.json
--test-command <cmd> --hooks <text> --group-conflicts --package-worktrees` routes each CR to the work package owning
its `Location`, writes and lints one `MODE: fix` payload per package carrying
exactly its CRs, and writes the `phase4-wave` args. A CR no package owns, or
two own, prints `UNROUTED: <id> <path> — <why>` and nothing is written: rule
on those lines only, then re-run with `--assign <id>=<package>`. **A fix
package owns every path its CRs name**, across projects: its row's
`OWNED_PATHS` plus each `Location` path the row does not cover, so an
implementer never has to return half a CR as unowned. A `Siblings` entry is a
search note, never ownership (#490, #620), and neither is a path named in the
remedy prose; `check_payload.py` refuses a glob in `OWNED_PATHS`. The
fix packages stay disjoint, as Phase 4's are: packages whose CRs name one
path are joined into one (a `GROUPED:` line says which). Commit any
uncommitted work in `X` before this call, since a package worktree forks
from `X`'s head. Then call
`phase4-wave` **once** with that JSON file's array as `args`. Never type that array: pass the file, as
`{ "manifest": "<that JSON file>", "root": "<X>", "pluginRoot": "<${PLUGIN_ROOT}, absolute>" }` plus the `dossier` key. The spawn guard
checks every file before the launch and `verify_return.py` checks every return,
so a fix payload never passes through the prompt. A fix return flagged `facts`
or `facts-kept` wrote a new measured fact: answer it as Phase 4 does, with a
CORRECTION or a `FACT-RULED:` line, before the check round. A workflow-spawned fix
implementer has no ID to resume, so a second fix round routes its CRs the
same way and calls `phase4-wave` again.

Two or more fix packages with no path in common get one worktree each and run
concurrently, since the wave then lasts as long as its longest agent.
Otherwise they work in `X`, one after another inside the workflow; a
`SEQUENTIAL:` line of the composer says why, and it goes into the build log.
A fix implementer sees the tests, since
blindness has done its job and keeping them green is the point. Nothing else
edits `X` while one works there: a CR routed to a test author runs before or
after the wave, never beside it, and your own harness fix is committed first
(Phase 6), so the payload needs no carve-out. After the wave, merge, before
anything reads the fixed head:

```bash
python3 "${PLUGIN_ROOT}/scripts/merge_packages.py" --worktree <X> --dossier <ID> \
  --wave-args <X>/.agent-staging/payloads/fix-wave.json --log <live dossier>
```

It merges each package worktree's branch with the Phase 5 scope check, removes
that worktree, and has nothing to merge when every implementer worked in `X`;
exit 2 is ruled as at Phase 5. The round's tests and gates then run once, on
the merged head. A failure that no package showed alone is two fixes meeting:
fix it in `X` with one more `MODE: fix` implementer, composed as Phase 6 does
(`--failures-from <log>`). A session that resumes before the merge composes the
wave again: a package worktree is reused when it is clean and can take `X`'s
head, and otherwise stays as it is while its package runs in `X`.

`VERIFY_EMBEDDED` applies in fix mode
exactly as at the fan-out: a CR that touches an embedded program still gets
the extract-and-parse line in the payload — `bash -n` stayed green through
the recorded escape. Its `TOUCHED_BEYOND` section applies in fix
mode exactly as at the merge (Phase 5): rule on every listed path, and two
hard limits hold — never another package's owned paths, never the contract
files.

### A contract amendment after the merge is made member by member (#535)

`dossier_edit.py sync-contract` refuses once the build log has a `- MERGE` line:
the merged files hold private members and implementation detail that must never
enter `## Contract`. From that line on `fact_gate.py` holds the two together
(kind `contract-drift`): a member whose signature the code does not carry, or
that the code does not have, is an open item.

- **A member whose signature changed in the code.** Run `python3
  ${PLUGIN_ROOT}/scripts/rf_contract_drift.py --root X --dossier <live dossier>
  --amend --log <live dossier>`. It writes the code's signature for each
  member the contract already names, keeps the contract's documentation, puts
  `{ … }` for the body of a function, and logs `CONTRACT-AMEND: <member
  list>`. It prints `LEFT` for a member it cannot write, with the reason.
- **A member to add or remove, a `LEFT` member, or documentation that states
  a promise the change moved.** Edit the `## Contract` block with
  `replace-section '## Contract'`: public members (signatures and
  documentation comments) only. Log `CONTRACT-AMEND: <member list>`.

Re-run the contract review on each member the amendment added or changed. A
removed member needs none.
When the amendment answers an objection, the tests of the amended members are
written before the fix (`phase-7`, "Answer every objection before the fix
round").
