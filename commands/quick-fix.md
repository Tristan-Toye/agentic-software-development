---
description: >-
  Fix one small, well-understood bug in one pull request with no dossier: gate,
  failing test first, root cause with file:line, fix in its own worktree,
  proof, one review round, PR with cause, evidence and tests; a UI fix needs
  Playwright before/after proofs. Refuses and points to /plan when it is not
  small. Interactive only; never merges.
argument-hint: "<bug description | ticket key | log, proof bundle, /stub finding or deferred item> [--base <branch>]"
---

# /quick-fix — one small fix, one pull request

Follow [skills/quick-fix/SKILL.md](../skills/quick-fix/SKILL.md) exactly, for
the argument `$ARGUMENTS`. It refuses in a runner or headless session and when
the fix is not small (it then points to `/plan`).
