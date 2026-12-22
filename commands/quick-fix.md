---
description: >-
  Fix one small, well-understood bug with no dossier: gate, failing test
  first, root cause with file:line, fix in its own worktree, proof, one review
  round, then one commit on the open PR that owns the cause, or one PR with
  cause, evidence and tests; a UI fix needs Playwright before/after proofs.
  /plan's first gate starts it. Refuses and points to /plan when it is not
  small. Never merges.
argument-hint: "<bug description | ticket key | log, proof bundle, /stub finding or deferred item | the gate brief in <path>> [--base <branch>]"
---

# /quick-fix — one small fix, one pull request

Follow [skills/quick-fix/SKILL.md](../skills/quick-fix/SKILL.md) exactly, for
the argument `$ARGUMENTS`. In a runner or headless session it runs only from
`/plan`'s gate brief, and refuses otherwise. It refuses when the fix is not
small: from a gate brief it hands the input back to a full `/plan`, and
otherwise it points to `/plan`.
