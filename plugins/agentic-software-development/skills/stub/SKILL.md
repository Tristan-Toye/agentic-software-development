---
name: stub
description: "Integrate one weekly release stub into development: open its pull request, wait for green CI, run the one full stack suite in the VM and post its receipt as the local-stack check, audit every dossier on the stub, attribute any failure to its dossier and fix it through the implementer and reviewer flow until green. Merging the stub PR is the user's, or land_stub.py's where the user turned that on."
---

Read and follow `../../source/primary-agents/stub.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
