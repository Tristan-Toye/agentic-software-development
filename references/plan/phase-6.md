<!-- /plan, Phase 6. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: Contract, Acceptance criteria -->

## Phase 6 — The contract pre-check

Build the payload with one call, then spawn `contract-reviewer` on it, the
same review `/work-on` Phase 3 runs before its fan-out
(`references/payloads/contract-reviewer.md`).

First lint the documentation comments of the stubs. Fix each finding, or
accept it knowingly, before the spawn. Log `DOC-LINT: <N> finding(s), <M>
fixed`. The lint misses some cases; the reviewer stays the check of record.

```bash
python3 ${PLUGIN_ROOT}/scripts/lint_stub_docs.py --root ../<repo>-<ID>-contract --paths <stub files, comma list>
```

Then build the payload:

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py review-payload --root ${RUN_ROOT} \
  --dossier W-NNN --worktree ../<repo>-<ID>-contract --paths <stub files, comma list> \
  [--base-templates <path:lines>]
```

It writes `WORKTREE_DIR`, `CONTRACT_PATHS`, `CRITERIA` (the acceptance
criteria the stubs must carry, verbatim), `CRITERIA_NOT_FOR_STUBS` (id and owner of the ones an integration test or the stack owns), `CHECKLIST_RULES` (the observability checklist from
`references/formats/dossier.md`, verbatim, as a staged file the reviewer reads whole, so the prompt you paste stays short) and the optional `BASE_TEMPLATES` to
`.agent-staging/plan-W-NNN/contract-reviewer-payload.md`, lints it with
`check_payload.py` and prints `lint=ok` or the lint failures. The one thing you
add is `--base-templates`, for any base class outside the contract that a stub
extends: that is a judgement, and the reviewer cannot see it otherwise. Pass
the file to the spawn. The reviewer sees only the stubs and the criteria —
never the dossier or your own checklist — so a thin contract is caught before
anything is built on it.

Diff its checklist against yours. Every disagreement is a contract defect:

On a session that does not rule alone (the rule in your system prompt), send the
ruling on each objection below to the referee first, and log it as
`CONTRACT-RULING: <site> — <ruling>`.

- **`DEFECT:`** → fix the contract, amend the stubs (Phase 5, "When the
  contract changes later"), re-run the Phase 5 `check`.
- **`AMBIGUITY:`** that the dossier already settles → cite where, and log
  `AMBIGUITY-SETTLED site=<path>::<member> — <reading>, settled by <section>`.
- **`AMBIGUITY:`** that is yours to settle (two readings, one right answer by
  the code or an ADR) → fix the documentation comment, log it.
- **`AMBIGUITY:`** that is a **product choice** (both readings are acceptable
  products) → it is an owner question. Do not ask now: add it to
  `${RUN_ROOT}/.agent-staging/plan-<key>/final-card.md` as its own `### <site>`
  block with both readings
  verbatim, the consequence of each and your recommendation. Phase 8 puts the
  whole list to the owner as one card. Continue with your recommended reading
  meanwhile, and mark it in the comment's build-log line
  (`AMBIGUITY-OWNER site=<path>::<member> — pending the final card`).

One re-review round at most, on the changed members only (build the payload
again with `--paths` set to those stubs). Then close the review in one call:

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py review-close --root ${RUN_ROOT} \
  --dossier W-NNN --contract-commit <contract_commit the review read> \
  --worktree ../<repo>-<ID>-contract
```

It records `contract_review`, stores a hash per contract member
(`plan_flow.py hashes --write`) and removes the contract worktree; the branch
stays.

The hashes (`.discovery/contract-review/W-NNN.json`) let `/work-on` re-review
only what changed: when the build changes the contract, `hashes --diff` names
the changed members and the members that use them, and every other member
keeps this verdict. In committed mode the file goes in the plan PR with the
dossier.
