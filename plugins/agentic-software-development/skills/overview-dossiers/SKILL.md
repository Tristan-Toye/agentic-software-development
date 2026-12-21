---
name: overview-dossiers
description: "The status of every dossier, in chat: reads the YAML front matter of .discovery/dossiers/*.md and reports what is ready, in flight, blocked or waiting on a merge, plus pipeline health signals. Read-only toward pipeline state; only produces the generated HTML overview the dashboard embeds."
---

Read and follow `../../source/commands/overview-dossiers.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
