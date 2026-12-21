---
name: after-merge
description: "Cleanup after the owner merged a dossier's pull request into its stub: settle the dossier's record, clean the stale local branches and worktrees, update still-open PRs against the stub where mechanical. State work only: never merges, never edits a merged PR, resolves a conflict itself and asks only on a product-level one. Started by the dashboard's merge detector."
---

Read and follow `../../source/commands/after-merge.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
