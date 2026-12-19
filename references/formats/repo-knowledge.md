# Repository knowledge

The pipeline gives its agents two different things, and keeps them apart:

| | What | Where | Field |
|---|---|---|---|
| **Instructions** | How to work: the craft, for any repository. | The plugin: `skills/standards/` (the core and the technology packs). A repository adds its own binding rules through the profile's `standards`. | `STANDARDS`, `PACKS`, `REPO_STANDARDS` |
| **Knowledge** | What is true about this repository: where things live, names, commands, limits, local conventions. | The repository: the directory the profile's `knowledge` names (for example `docs/agent-knowledge/`). | `REPO_KNOWLEDGE` |

A line that is true for every repository is an instruction and belongs in the
plugin. A line that names a file, a route, a table, an environment variable, a
command or a limit of this repository is knowledge. A local convention ("use
`withOrgScope()` for a tenant query") is knowledge too: it is a fact about the
code that exists here.

## The directory

One Markdown file per area, roughly one area per part of the codebase, plus an
optional `README.md` index that is never loaded. A profile `knowledge` key whose directory is
absent from the build tree (removed on the target, or a stacked base that predates it) means no
knowledge: `compose_payloads.py` prints one `WARN:` line naming the key and composes with no
`REPO_KNOWLEDGE`.

```markdown
---
area: background-jobs
summary: The job engine, its route and limits, the cron that owns repair sweeps.
paths:
  - "apps/web/lib/jobs/**"
roles: [implementer, plan, integration-test-author, reviewer:correctness]
---

# Background jobs

- **Route limit.** The job route runs at most 800 seconds; a function sets
  `maxRuntime: "180s"`. Source: `apps/web/lib/jobs/client.ts`.
- **One repair cron.** Hourly repair sweeps go in the function on
  `JOB_REPAIR_CRON`; do not add a second hourly cron. Source:
  `apps/web/lib/jobs/functions/repair.ts`.
```

- `area` — the file name without `.md`.
- `summary` — one line, for the index and `--standards-for`.
- `paths` — globs relative to the repository root. The file loads only when a
  path of the change's scope (the owned paths of the work packages, the
  contract paths, the test paths) matches one. Leave the key out for a file
  that applies to every change, such as an overview of commands and
  environments.
- `prose_comments` — optional. `refused` when the repository's lint refuses prose comments
  (for example only `@invariant` and `@external-contract` pass). Put it in the lint-rules file. It
  holds for the whole repository, whatever `paths` and `roles` say. `compose_payloads.py` then
  adds `COMMENT_RULE` to the unit-test-author, integration-test-author and fix-mode implementer
  payloads, and a test author's `CITATION` asks for no comment. Leave the key out when comments
  are allowed. The key is required when an area documents such a lint (a bullet on
  `restrict-comments` that admits only some comment kinds): without it no payload carries
  `COMMENT_RULE`, and `compose_payloads.py` prints a `WARN:` naming the file and the key when
  the body names `restrict-comments`, `no prose comments` or `prose code comments`.
- `roles` — the roles that get the file: `implementer`, `plan`,
  `unit-test-author`, `integration-test-author`, `reviewer` (every lens), or
  `reviewer:<lens>`. The orchestrator reads every file that applies.

`compose_payloads.py` fills `REPO_KNOWLEDGE` with a `# Repository knowledge for
the <role>` section that holds the text of the files that apply, lint-rules
files first. A file that does not fit the payload's byte share is listed by
path in that section. A test author reads only `.agent-staging/`, so it gets
the same section as one staged copy.
`compose_payloads.py --standards-for ROLE` lists them for a hand-written
payload.

## Rules for the text

- **Facts, each with its source.** One bullet per fact, ending with
  `Source: <path>`: the file that proves it. A fact with no source in the code
  (a decision, an outside limit) names its ADR, ticket or the owner's ruling.
- **Verified, not copied.** A fact is checked against the code before it is
  written. A fact that cannot be checked stays out.
- **No craft.** Advice that a competent engineer, the plugin core or a pack
  already gives is not knowledge. Delete it rather than restate it.
- **Short.** 15 to 80 lines per file. One fact in one file; link, do not copy.
  The glossary stays in the glossary.
- **No restating the code.** Write what a reader cannot infer from the
  implementation in a minute: the reason, the trap, the unwritten rule, the
  limit that lives outside the repository. A fact that opening its `Source:`
  file shows at once is not knowledge. Every extra line goes stale and costs
  every later reader.
- **Fewer, denser files.** Add a fact to the area file whose `paths:` cover it;
  a new file needs an area no existing file covers. One short document beats
  many: when two files cover one area, merge them. This holds for every
  document the pipeline writes into a repository (knowledge files, the
  product model, a rules file), not for ADRs, which are records.
- **Plain language.** ASD-STE100 style (`references/writing-for-agents.md`):
  one term per concept, active voice, short sentences.

## Precedence

Knowledge ranks with `REPO_STANDARDS`: on the same point it wins over a pack and
the plugin core, and it loses to an ADR (`CONTEXT_DOCS`) and an arbitration. A
fact never loosens a core security or isolation rule.

## Keeping it true

The code is the truth; a knowledge file is a cache of it.

- **An agent that finds a fact the code contradicts** follows the code and
  reports one line: `KNOWLEDGE-STALE: <file> <fact> — <what the code shows>`.
- **Phase 8b** corrects each reported fact on the build's branch, and writes
  the build's repository lessons into the area file they belong to (a new area
  file when none fits). Both ride the PR for review, under
  `## Pending ratification`. See `references/work-on/phase-8.md`.
- A craft lesson is never written here. It goes to the plugin as a graduation
  issue.
