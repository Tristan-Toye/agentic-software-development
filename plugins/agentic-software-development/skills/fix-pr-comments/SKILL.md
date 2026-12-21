---
name: fix-pr-comments
description: "Address the unresolved review threads on a dossier's open pull request: triage each thread, bot findings (Aikido, code scanning) included (fix, reply with a reason, or escalate to the owner), fix the kept threads through the implementer and reviewer flow with one commit per thread, reply on each thread with the commit, and resolve it. Never resolves a thread it did not fix or answer, never force-pushes, never merges."
---

Read and follow `../../source/commands/fix-pr-comments.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
