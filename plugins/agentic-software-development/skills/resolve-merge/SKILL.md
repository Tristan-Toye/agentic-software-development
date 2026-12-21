---
name: resolve-merge
description: "Bring a dossier's pull requests up to date with the stub they merge into when they conflict: merge the base into each conflicting branch, resolve every conflict keeping both sides' intent, prove it with the affected tests and gates, push (the stub's own PR through a sync PR that keeps the base as a parent). Never pushes to the stub, rebases or force-pushes. Started by the dashboard's merge queue."
---

Read and follow `../../source/commands/resolve-merge.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
