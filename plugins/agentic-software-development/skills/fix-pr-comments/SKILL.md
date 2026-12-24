---
name: fix-pr-comments
description: "Address the unresolved review threads on a dossier's open pull request, and the owner's findings files (`--findings`): triage each one, bot findings included (fix, reply with a reason, or escalate), fix the kept ones through the implementer and reviewer flow, reply and resolve on each thread, and close each finding in a report. Never resolves a thread it did not fix or answer, never force-pushes, never merges."
---

Read and follow `../../source/commands/fix-pr-comments.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
