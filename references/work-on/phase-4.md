<!-- /work-on, Phase 4. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Contract, Work packages, Acceptance criteria, Build log -->

## Phase 4 — Fan out: concurrent and blind

### Rules that hold in this phase

- **Blindness is structural, and informational where a tool set cannot
  reach.** The unit author has `Write`, `Edit` and a `Read` the plugin's hook
  confines (Read and Edit) to `.agent-staging/` and the test families, its payload pasted or staged as a `PAYLOAD_FILE`; the
  integration author sees stubs
  and has no `Bash`; the implementer's worktree has no tests. Never hand an
  agent something its blindness depends on not having, never rely on an
  instruction where an absence will do, and never widen a permission map to
  work around a problem. What an agent can reach changes as the run merges:
  once the packages land, paths that held stubs hold bodies, so before
  re-spawning a blind author ask what its paths hold now, and stage the stub
  text it was blind against or record its output as implementation-aware.
  Test authors in one working tree can read each other's files the moment they
  are written: give each its own worktree or record that they were not
  independent. Never name a file an agent has no reason to open (a pasted
  content needs no pointer to its source; a named file is followed). Agents
  that commit never share a working tree: `OWNED_PATHS` keeps the files
  disjoint but the index stays shared, so each gets its own worktree and
  branch. (Phase 4)
  branch. (Phase 4)

- **A ruling that makes an input optional cites the repository's input-shape
  rule (#868).** Before any `PROVISIONAL-RULING:` or fix-round item that turns a
  required contract input into an optional one (`?`, a default value, a parse
  default), read the repository's binding rules on input shape (AGENTS.md, the
  profile's `knowledge`) and cite the one that allows it on the ruling line.
  With no citation the ruling is refused and the census of callers is done:
  every caller and spec is updated. A default that fails open is never the safe
  way out of a type error. The implementer payload carries the rule (below,
  `payloads/implementer.md`). `verify_return.py` checks the return mechanically:
  an added `?:`, parameter default, zod `.optional()` / `.default(` / `.nullish()`
  or Python `Optional[...]` / `| None` on a contract member's input flags the return
  `optional-input` with `file:line` and the member; the flag is waived only with
  `--optional-ok MEMBER=RULING`, the ruling citing the repository rule.

Detail: `ref_section` with `phase-4-conditional` and the heading "Under Claude Code — two workflows, and resume over re-spawn". (read it before the first spawn under Claude Code.)

Detail: `ref_section` with `phase-4-conditional` and the heading "Spawning under Claude Code". (paste every payload, never `model`; read it before the first spawn.)

### Triggered parts — read the section only when its trigger fires

`ref_section` with `phase-4-incidents` and the heading:

- A 429 or an empty return that looks like rate pressure: "Under rate pressure, narrow the wave — never re-send the same batch".
- A second empty return from the same agent: "After the second empty return, change something before you spawn again".
- A correction going back to an agent that may still be resumable: "Under Claude Code, resume instead of re-spawn".
- An agent that died or returned with work in its worktree that is not committed: "Uncommitted agent work has no second copy".
- A return that is `CONTRACT-CHANGE:`, `GAP:` or a failure: "Handle two returns immediately, never silently".
- A tool call an agent was refused at load time: "Sub-agent permission maps are load-time".

`ref_section` with `phase-4-conditional` and the heading:

- A package whose blind write is large (a big test file or a long implementation body): "Cap what one blind write carries".
- A concept that spans more than one package: "Name the shared idiom when a concept spans packages".
- Three or more unit authors in the wave: "With three or more unit authors, canary the smallest surface first".

Detail: `ref_section` with `phase-4-conditional` and the headings "Worktrees: one per concurrent implementer, and none for the test authors" and "Then let the repository prepare each new worktree" (before creating the implementers' worktrees.)

### Spawn every independent agent in one message so they run concurrently

**Spawn every independent agent in one message so they run concurrently.**
Sequence only what `Depends on` in `## Work packages` forces. A dependent
package forks from **its dependency's branch head** once that implementer
returns — never from `X-head`, where the dependency's code does not exist.
That branch carries no test either, so the fork point changes nothing about
blindness.

**Name the wave in a table first, then count the spawns you actually
issued.** One row per agent — kind, package, worktree — in `## Build log`
before the fan-out message, and a count of the `Agent` calls against that
table before you read a single report. A provider limit can cut a multi-spawn
message *between* spawns: a wave that planned eight issues seven, nothing
announces the eighth, and the gap surfaces phases later as a criterion no
test covers. A difference is a spawn defect logged in `## Build log`, never
something the next message explains away.

### One call lints the wave

**One call lints the wave.** The lint and the boundary gates
below are two checks per payload, and each run as its own step pays your
whole context again — the recorded runs spent 223 steps on them. Write the
wave manifest beside the payloads (one line per spawn: `kind=`, `payload=`,
and for a test author `test-paths=`, `read-paths=`, `expected-lines=`,
`flows=`, `live-dossier=`, `allow-path=` as the paragraphs below require)
and run

```bash
python3 "${PLUGIN_ROOT}/scripts/prepare_wave.py" <manifest> --host claude \
  --root <X> --log <live dossier>
```

It runs `check_payload.py` over every payload and `check_permission_maps.py`
for every test author, unchanged, prints only the defects and warnings,
and appends the `PAYLOAD-LINT:` line. A failure prints one FIX LIST
with every defect of every payload and its exact cure (the `--seal` step last):
fix the whole list, then run it once more. No lint rule is relaxed by any of it.

**Count the returns.** `verify_wave.py --manifest WAVE.txt` compares the distinct sections it got
with the manifest's spawn count and prints `SPAWN-DEFECT` (exit 1) when an agent never returned (LRN-0101).

The paragraphs below stay the rules; the script is how you run them.

### Compose each payload with the script, then write only the judgement

**Compose each payload with the script, then write only the judgement.**
Most fields are copies — the contract bytes and their hash, the package row
and its owned paths, the criteria, the dossier excerpt, the worktree and
branch, the Jira key, the standards path — and typing them is the most
expensive output of the run. Run

```bash
python3 "${PLUGIN_ROOT}/scripts/compose_payloads.py" --kind <agent> \
  --dossier <live dossier> --root <X> --host claude \
  --out <X>/.agent-staging/payloads/<id>.md --package <P> \
  --contract-paths '<f1,f2>' --test-command '<verified command>' \
  --hooks '<HOOKS>' --manifest <X>/.agent-staging/payloads/wave<k>.txt
```

**Compose the whole wave in one call.** Put one line per payload in a batch
file (`--kind implementer --package P1 --out <X>/.agent-staging/payloads/P1.md`,
`--kind unit-test-author --out ...`, with the `--set` values that payload needs),
and give the arguments they share once:
`compose_payloads.py --batch <file> --dossier <live dossier> --root <X> --host <h>
--contract-paths '<f1,f2>' --test-command '<verified command>' --hooks '<HOOKS>'
--manifest <X>/.agent-staging/payloads/wave<k>.txt`. Every line runs even when one is
refused, a line's own value beats the shared one, and the exit is 1 if any failed.

It fills every mechanical field from the files, adds each contract member's
`path:line` to the owned paths so an implementer starts where the stub is,
regenerates the integration author's excerpt from the live dossier (and its
`.agent-staging/sealed-paths.txt`, the files its hook refuses to open: the
wave's implementation paths only, never any test author's own TEST_PATHS,
#524), fills its `PROMISE_CHECKLIST` from the `[IT]` lines of
`.discovery/checklists/<ID>.md` (#533; the whole checklist for a test-only
change, #486; `validate_pipeline.py --pre-fanout` fails an `[IT]` line no integration
payload carries), and
leaves every judgement field as `@@FILL_<FIELD>@@` with a one-line hint.
For the integration author it also runs `support_digest.py` right after it writes
`sealed-paths.txt`: one `.agent-staging/support-digest.md` per wave (the same bytes
from every compose, rewritten only when the tree changed) holding only the signatures
and doc comments of the test support the author may read, named in the payload as
`SUPPORT_DIGEST`. Never write it by hand; `support_digest.py check --root <X>` re-verifies
it, and `check_payload.py` refuses one that covers a sealed path. Spawns of one wave
read it once each instead of each re-reading the harness files (recorded: 41% of this
author's read bytes were already read by a sibling spawn).
**Seam facts (optional, both test authors).** A blind author knows an existing function it must
use only by what its doc comment says. Both test authors can look an existing function's contract up
themselves (`code_item` in `mode: contract`, `code_outline`; bodies stay refused by the hook), so
look a function the tests must use up the same way first. Only when its docs say nothing about what
it refuses or requires, give `--set SEAM_FACTS=...`: one line each, `<function> refuses|requires <X>
(path:line)`, at most 8, plus at most one `EXAMPLE_TEST: <absolute path>` of an existing test to copy
the setup from (a path, never its text). A rule, never a body: `check_payload.py` refuses a code
block or a line that looks like code. When the docs state it, add nothing: the author finds it.
Do not batch flows into fewer integration spawns to save reads: `TEST_PATHS` stays one path per
flow (blindness and GAP re-spawn cost are per flow, and one long Write once returned empty);
the digest removes the duplicated reads without merging spawns.
Replace each `@@FILL_…@@` yourself — `check_payload.py` refuses any that
is left — or pass it with `--set FIELD=VALUE`. `--contract-paths` is for this
phase's kinds, whose files are still stubs; a Phase 7 reviewer or fix
implementer takes CONTRACT from the dossier instead. Pass `--contract-paths` as
one comma-separated string, and quote every `--set` value: the command must
run the same under bash and zsh, which differ on unquoted word splitting, so
never feed it an unquoted variable or an array. A `--set WORKTREE_DIR=<path>`
is used as given; only the derived value gets the `-<package>` suffix. Each
pasted contract file opens with a `# path:` line, and a Python file under a
package with a `# import:` line. The manifest line it appends
is the `prepare_wave.py` input. A composed payload is a final: the lint and
the same-turn re-read below apply to it unchanged.

Stage every contract surface from the source (`stage_surface.py`, #519), and
every repo type its signatures reach transitively into `SUPPORT` (#534): both
are linted, and a miss costs a `GAP:` re-spawn.

Detail: `ref_section` with `phase-4-conditional` and the heading "Payload rules the lint enforces: test forms, CI environment, setup claims, boundary paths, templates". (read it when writing the judgement fields of a test-author payload.)

Detail: `ref_section` with `phase-4-conditional` and the heading "Under Claude Code the spawn prompt IS the payload".

### Check every return with one call

**Check every return with one call.** When an agent returns, run
`python3 ${PLUGIN_ROOT}/scripts/verify_return.py --root <its worktree> --branch
<branch> --base <fork sha> --owned <OWNED_PATHS> [--contract-hash …
--contract-files …] --log <live
dossier> --agent <id>`: state, commits, paths touched beyond ownership, stubs
left and the contract hash, with the mechanical half of the
`RETURNED` line written to the build log. You add the ruling, not the facts.
Add `--report <file holding the agent's return> --kind <agent kind>` (and
`--mode fix` for an implementer in `MODE: fix`: its return must carry valid
`SWEEP:` lines, and its `SWEEP-OPEN:` lines are echoed for you to route) and it
also checks the report against the kind's tool list: `UNVERIFIED: <kind> claims
a test run but has no Bash; re-run it yourself` flags the return. A kind
without Bash cannot have run what it reports — that verdict is fabricated, so
run the claimed suite or diff yourself and log your result, never the claim.

**Run the file-level static gates over each return (#489).** From the gate
list (Phase 2), pick the gates that read test or source files by path — a
relocatable-path check, a wall-clock ceiling check, a duplicate-helper check,
a numeric-constant marker check — and write them to a subset gates file
(`.agent-staging/file-gates.txt`, one `name: command` line each, the command
narrowed to `$GATE_PATHS`). Pass `--file-gates .agent-staging/file-gates.txt`
(`--file-gate NAMES` narrows it) to `verify_return.py`: it runs them over the
paths the return wrote and flags the return `file-gate` on a failure. Send that
failure back to the same author in the same wave as a CORRECTION; a return does
not wait for the full gate run after the merge to meet a rule the repository's
own gates already hold.

**Measure each implementer's return.** Pass `--facts` to `verify_return.py` (the
wave workflow adds it for an implementer): it runs the producers of `fact_gate.py`
over the lines the return wrote, and needs no compiler.

- **Flag `facts`:** a measured fact is open and the report does not name it. Send
  the `facts:` lines back to the same author in the same wave as a CORRECTION.
- **Flag `facts-kept`:** the report keeps a fact with a `FACT-KEPT:` reason. Read
  the `path:line` it names. The reason holds: log `FACT-RULED: <kind> <key> —
  <tag>: <reason>` (`fact_gate.py` prints the tags). It does not: CORRECTION.

A fact that passes this check unanswered holds the pull request at Phase 9, when
its author's context is gone.

Detail: `ref_section` with `phase-4-conditional` and the heading "A whole-file rewrite is diffed first; a payload-unread return is discarded". (read it when a blind author returns a whole file, or a return is flagged `payload-unread`.)

Detail: `ref_section` with `phase-4-conditional` and the heading "Under Claude Code, send the wave through the workflow, once". (every wave under Claude Code.)

### Check the test authors' files before you accept the wave

**Check the test authors' files before you accept the wave.** A fault of a test
file itself goes back to its author now, while the bodies are stubs, so it never
reaches an arbitration. When the authors have returned, run from `X`:

```bash
python3 "${PLUGIN_ROOT}/scripts/check_test_return.py" --root <X> --base <contract commit> \
  --test-file <every file the authors wrote, comma list> --gates <gates file> \
  --test-one '<command that runs one file and prints one line per test, naming it {file}, {abs} or {stem}>' \
  --log <live dossier>
```

The gates file is the round check's (Phase 2). Omit `--test-one` when the
repository cannot run one file alone, and omit `--gates` under `GATES: none`.

- `RETURN`: resume that author by its ID with "Read <message file> and fix your
  test file". A workflow-spawned author is re-spawned with
  `--set CORRECTION='fix the faults in FAILURES'`, the message file's text as
  `FAILURES` and the contract commit as `BASELINE_COUNTS_FROM`. Then run the
  call again. No `ARBITRATION:` line and no referee for these.
- A test that may pass on the stubs (its member has no behaviour to implement,
  or it guards behaviour the change preserves): pass
  `--vacuous-ok '<test>=<reason>'` and log the reason.
- A fault that names the environment and not the file (a service, a variable) is
  yours: fix the environment and run the call again.
- `passed on after 2 returns`: the script logged it; go on.

### Checkpoint after each wave

**Checkpoint after each wave.** When every agent of a wave has returned and
its `RETURNED` lines and rulings are in `## Build log`, call `phase_checkpoint`
with `Phase 4 — wave <k>` and the hand-off: the waves still to spawn, the
packages that returned and their SHAs, the open `GAP:` and `CONTRACT-CHANGE:`
items. The next wave starts from that summary and the dossier, not from the
last wave's transcript.

Detail: `ref_section` with `phase-4-conditional` and the heading "Validate TEST_PATHS against the host's boundary before every test-author spawn". (before any test author spawns.)

Detail: `ref_section` with `phase-4-conditional` and the heading "Gate the integration-test-author the same way before it spawns". (also holds `CONTRACT_HASH`: stamp every test author's world at spawn.)

### Commit for the test authors yourself — at Phase 5, not now

**Commit for the test authors yourself — at Phase 5, not now.** Neither has
`Bash`, so neither can commit. Each implementer commits its own work in its own
worktree.

> **The tests stay uncommitted until Phase 5.** That rule is what keeps the
> implementer blind: the tests are uncommitted files in `X`'s working tree,
> and a separate worktree has its own, so there is nothing to find. Committing
> them early puts them **into git**, where the shared object store makes them
> reachable from any worktree with `git show` — and the implementer's `Bash`
> cannot be denied, so blindness here is informational, not permissional: the
> information is not where the agent can reach it, which is stronger than a
> rule against looking. If you must commit a test early, every implementer
> already spawned is no longer blind: say so in `## Build log`, and treat its
> tests as implementation-aware.
