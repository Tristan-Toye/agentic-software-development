---
name: open-code-review-delegate
description: "Delegation mode for open-code-review (OCR): OCR does only file selection and rule resolution; the host agent performs the review itself instead of OCR calling an LLM endpoint. license: Apache-2.0 compatibility: > Requires the `ocr` CLI installed (via `npm install -g @alibaba-group/open-code-review` or GitHub release binary). Does NOT require a configured LLM endpoint \u2014 delegation mode is LLM-free on the OCR side. metadata: author: alibaba homepage: https://github.com/alibaba/open-code-review version: \"1.0.0\""
---

Read and follow `../../source/skills/open-code-review-delegate/SKILL.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
