---
name: quick-fix
description: "Fix one small, well-understood bug in one pull request with no dossier: gate (one work package, no contract or migration change, about 5 production files or fewer), reproduce with a failing test first, root cause with file:line, fix in its own worktree, prove, one review round, PR with cause, evidence and tests. Refuses and points to /plan when it is not small. Never merges."
---

Read and follow `../../source/skills/quick-fix/SKILL.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
