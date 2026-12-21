---
name: pattern-sweep
description: "Interactive sweep of one repository for bad habits that agents copy and spread (swallowed errors, unwrap in production paths, sleeps in tests, copied helpers, magic numbers, TODO clusters, duplicated config parsing, mixed error types, dead flags, over-long files, one module doing X two ways). Ends with a ranked recommendation of /plan items, never starts /plan, and records the run so the dashboard shows when it last ran. Interactive sessions only."
---

Read and follow `../../source/skills/pattern-sweep/SKILL.md` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
