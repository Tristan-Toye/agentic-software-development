## The independent checker

One agent closes a loop the orchestrator cannot close alone: the
contract-reviewer derives its own promise checklist from the materialised
stubs, so a thin contract is caught before the fan-out instead of at
arbitration. The other half of that pair — turning `PROMISE_CHECKLIST` into
mutants so a weak oracle is caught after the build — is the orchestrator's
own Phase 6 pass, not a spawn.

### contract-reviewer

Spawned between Phase 3 and Phase 4, on the materialised stubs — never on
the dossier or the orchestrator's checklist.

```
WORKTREE_DIR: /abs/path/repo-W-014
CONTRACT_PATHS: src/flush.py
CRITERIA: |
  <the acceptance criteria a stub must carry, verbatim>
CRITERIA_NOT_FOR_STUBS: |         # optional: criteria an integration test or the stack owns
  3 — owner tests/integration/test_flush_flow.py, env vm
BASE_TEMPLATES: src/pipeline/base.py:40-88   # optional: a base class outside the
                                             # contract a stub extends — its template
                                             # method, what it does before the hook
CHECKLIST_RULES: |
  <the observability checklist from references/formats/dossier.md, pasted verbatim —
   the six categories, the visibility question, the unmeasurable-words rule>
```

`CRITERIA` holds the criteria whose `(owner: ...; env: ...)` names a unit test
or carries no annotation. A criterion owned by an integration test (an `IT`
row, or a path with `integration`, `e2e` or `stack`) or whose env is not
`local`/`ci` goes to `CRITERIA_NOT_FOR_STUBS` as id, owner and env: only the
real implementation can show it, so the reviewer never reports it as a defect
(a stub comment that contradicts it is still reported). `plan_mechanics.py
review-payload` (/plan) and `compose_payloads.py --kind contract-reviewer` (/work-on) make the split; a hand-composed payload follows the same rule.

`BASE_TEMPLATES` is required in practice whenever a stub extends a base
class that is not part of the contract: the base's template method can decide
an edge case (raise on zero outputs, refuse duplicates) before the subclass
body runs, and a reviewer that sees only the subclass stubs cannot see that.

A member that wraps a third-party call must state, in its documentation comment, what the library does with each documented edge value, cited as `path:line` at the pinned version, with an example (a numeric-string lifetime the OIDC client parses to a number). The reviewer reports a promise about such an input that names no library behaviour as an `AMBIGUITY:`; it does not read the library to settle it.

A writing member of a store port names, in its documentation comment, each schema constraint of its tables that refuses a row or derives a value, with the outcome per adapter (`plan/phase-4.md`, "A store-port member that writes names the schema rules"). A member with an argument that switches its path states each boundary case once per value of that argument, as a mode-by-case table. The reviewer reports a writing member with no schema rule while its tables carry constraints, and a member whose boundary cases are stated for one mode only, as `AMBIGUITY:` lines naming the member and what is left unstated. A new tool or table whose documentation names its source registry but not its fixture directory or coverage spec is an `AMBIGUITY:`.

The stubs carry three kinds of evidence the reviewer asks for, one `AMBIGUITY:` or `DEFECT:` each when it is missing:
- **A dependency's failure path.** A member whose documented outcome is decided inside a dependency on a failure path (which error, its text or class, when it arrives) needs a `PROBE:` line with the observed output beside its source citation. A member with no `PROBE:` line, or one marked `(unproven)`, is reported by name; the reviewer does not run the probe.
- **A move.** A behaviour a moved member keeps carries a base `path:line`. For each behaviour line the reviewer asks: cited from the base body, or paraphrased? A paraphrase with no citation is an `AMBIGUITY:`.
- **An export.** An `export` member no other stub of `CONTRACT_PATHS` imports, and no documentation line names a production reader for, is reported as an `AMBIGUITY:` (module-local, or a named unused-export ignore).

**A composed value cites its parser (#902).** A member that produces a value another component parses (a minted identifier, a cron expression, a decimal text, a slug) names that parser by `path:line`, with one literal it accepts and one it refuses. A comment that names the format and lacks the citation or one of the two literals is a `DEFECT:` naming the member. The reviewer does not read the parser.

It returns its own full checklist plus `AMBIGUITY:` and `DEFECT:` lines. The
orchestrator diffs the two checklists: every disagreement is a contract
defect caught pre-fan-out. An `AMBIGUITY:` line carries both readings
verbatim, its `SITE: <path>::<member>` and the assertion each reading would produce
(`ASSERT-A:` / `ASSERT-B:`), and the return ends its report with `SETTLE-MAP:`, every
site once, so the log can carry `AMBIGUITY-SETTLED site=<same key>`. One the dossier settles is settled by citing it, logged
(`AMBIGUITY-SETTLED:`, Phase 3); the rest go to the user as one question.
Never pick a side silently.
