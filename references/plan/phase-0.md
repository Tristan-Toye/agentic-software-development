<!-- /plan, Phase 0. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: none -->

## Phase 0 — Mode: is `.discovery/` committed?

**Repository profile — first, before the gates.** The session start shows
the repository profile when the repository has one (`formats/repo-profile.md`).
When it did not show and you are unsure, run
`python3 ${PLUGIN_ROOT}/scripts/repo_profile.py summary`. A profile that does
not load stops the run: show the user the error. Every switch it sets binds
this run over any phase text that assumes the default, and a step it turns
off is recorded `skipped — disabled by repo profile (<key>)`, never run.

Right after the time-logging hand-off, before you read `$ARGUMENTS`, settle
the one fact that decides where this run writes. Run it in the checkout
`/plan` was started from (`formats/README.md` § "Two modes for `.discovery/`"):

```bash
python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --root . --mode
```

Its first line is the answer — `mode: local`, `mode: committed` or
`mode: conflict` — and the lines after it are the checks that mode relies on.

- **`local`** (the default) — `.discovery/` is untracked working state. Keep
  the **gitignore guarantee**: check that git ignores `.discovery/`, and when
  it does not, add it to `.git/info/exclude`, never to the tracked
  `.gitignore` (`--mode` warns when it is not ignored). The
  dossier never lands in a commit, and the run works in this checkout.
- **`committed`** — the repository tracks its dossiers, so a dossier is a
  reviewable change like any other. The run writes the dossier in **its own
  worktree on a `plan/` branch** (made at the end of Phase 1) and ends by
  opening a PR with it (Phase 8). `--mode` warns for each of the three paths
  that stay local in either mode — `.discovery/analysis/`,
  `.discovery/pr-draft-*.md`, `.discovery/deferred-ledger.md` — when
  `.gitignore` does not cover it. Add the missing patterns to `.gitignore`
  inside the plan worktree once it exists, so the plan PR carries them.
- **`conflict`** (exit 1) — tracked files under `.discovery/` while
  `.gitignore` also ignores a new dossier: a repository in two minds, where
  the dossier would vanish from its PR. Stop and show the user the
  conflicting `.gitignore` line; never pick a side yourself (a real uncertainty, `--kind uncertainty`).

State the mode in one line before Phase 1. Every later phase names
`${RUN_ROOT}`: **the checkout `/plan` was started from in local mode, the plan
worktree in committed mode.** Every relative path from Phase 2 on resolves
against `${RUN_ROOT}`, and every payload path is its absolute expansion.
Then make the first checkpoint, `Phase 0 — plan: mode`, so the learned rules
for `plan` reach you before intake (`primary-agents/plan.md`, "Checkpoint each
phase").

### Resuming: a fresh phase session

Under the runner each phase runs in a session of its own: the session ends at the
phase's checkpoint and the next phase starts fresh. When the message after the
command starts `RUNNER HAND-OFF` and holds a `RESUME PACK for /plan phase <N>`,
you are that fresh session, and the pack replaces everything this file and the
dossier would otherwise make you read:

1. **Skip the mode check.** The Phase 0 checkpoint in the pack states the mode
   and `${RUN_ROOT}`; use them as written. Do not run `validate_pipeline.py --mode`
   again, and do not make the Phase 0 checkpoint again.
2. **Read only the pack and the phase doc.** The pack holds the last
   checkpoint summaries, the dossier sections this phase needs, the paths of the
   findings, register and frame files, and the owner's answers since the last
   checkpoint. Then read `references/plan/phase-<N>.md` whole, once, at the path
   the pack gives. Never read the whole dossier, another phase's doc, or
   the investigation again.
3. **Open more only on a named need**: a section the pack left out
   (`dossier_edit.py section <dossier> '<heading>'`), the findings file when the
   phase works from it (Phase 3 on: it holds conclusions), the register file in
   Phases 4-5.
4. Carry on from the `NEXT:` line. Your first `phase_checkpoint` returns the
   learned rules for `plan`: open the ones that bear with `doc_section`.

A start with no pack (the runner's plain hand-off, or `/plan` run by hand) goes
through Phase 0 as above and reads the phase file of the phase it resumes in.
