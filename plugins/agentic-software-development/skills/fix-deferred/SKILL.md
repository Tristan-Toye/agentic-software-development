---
name: fix-deferred
description: "Fix a finished dossier's deferred issues (all, or the selected D-items) in one stacked pull request. Small single-package items are implemented directly, test first, through the implementer and reviewer flow with no new dossier; only items that deserve their own dossier, no longer apply or are not worth fixing go to the owner, and dossier items get one concurrent /plan each. Started from the dashboard's Deferred tab or `run_dossier.py`."
---

Read and follow `../../source/commands/fix-deferred.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
