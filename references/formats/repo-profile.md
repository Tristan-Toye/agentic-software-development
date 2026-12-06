# The repository profile

One JSON file per repository that switches the pipeline's features on and off
and names the repository's own conventions. Every command, hook, script and
the dashboard read it through one loader, so a manual session and a runner
session in the same repository take the same steps.

- **Loader:** `scripts/repo_profile.py` (Python, the source of truth) and
  `shared/profile.ts` (bun; it runs the Python loader and caches the result).
- **Defaults:** `config/profile-defaults.json`. That file is the pipeline's
  behaviour without a profile, so a repository with no profile file runs as
  before.
- **In front of every session:** the SessionStart hook
  `shared/claude/profile-context.ts` puts the settings that differ from the
  defaults into the session's context at startup, resume, clear and
  compaction. A profile that does not load is shown as an error, and the
  commands refuse to start until it is fixed.

## Where the file lives

First hit wins:

| | Path | Use it when |
|---|---|---|
| 1 | `ASD_PROFILE=<path>` | A test or a one-off run. |
| 2 | `<main checkout>/.agentic/profile.json` | The repository keeps its pipeline config beside its code. |
| 3 | `~/.agentic/profiles/<repo>.json` | The pipeline stays on this machine and the repository holds no trace of it. `ASD_PROFILES_DIR` replaces the directory. |

`<repo>` and `<main checkout>` come from `git rev-parse --git-common-dir`, so
every worktree of a repository reads the same profile, wherever the worktree
is.

## Rules

- **Deep merge over the defaults.** A profile names only what differs.
  `standards` is replaced whole, never merged.
- **An unknown key or a bad value is an error.** The pipeline never falls back
  to the defaults in silence. For example, a profile that says "strip the
  contract docs" and is ignored would ship the docs.
- **A step a switch turns off is recorded, never run.** The record is
  `skipped — disabled by repo profile (<key>)`, in the place the step would
  write its own record (a front-matter field, a build-log line, a report).
- **Keys starting with `$`, and `comment`, are ignored**, so a profile can
  carry its own notes.

```bash
python3 ${PLUGIN_ROOT}/scripts/repo_profile.py where            # the file in force, or `defaults`
python3 ${PLUGIN_ROOT}/scripts/repo_profile.py check            # validate; one line per problem
python3 ${PLUGIN_ROOT}/scripts/repo_profile.py get features.adr # one value, JSON
python3 ${PLUGIN_ROOT}/scripts/repo_profile.py summary          # what the session start shows
python3 ${PLUGIN_ROOT}/scripts/branches.py show                 # the branches and delivery methods in force
```

Scripts never read `branches.*` or `delivery.*` themselves: they ask
`scripts/branches.py` (base, release, the batch branch and its prefix, the
targets, the verify methods). Every build worktree is made and removed
through `scripts/worktree_cmd.py`.

## Keys

| Key | Values (default first) | Read by |
|---|---|---|
| `languages` | `"auto"` or a list of `rust`, `python`, `csharp`, `typescript` | Language detection: visual review, code navigation, stub materialising. A list replaces detection. |
| `branches.base` | `"development"` | The branch a build forks from and a PR targets when the delivery section does not say otherwise. Plan and research PRs (`merge_docs_prs.py`), the mainline of `/fix-deferred` and the dashboard read it through `scripts/branches.py`. |
| `branches.release` | `"production"`, or `null` | The release branch, when there is one. |
| `contract_docs` | `persistent`, `strip_before_push` | `strip_before_push`: the contract's doc comments exist during the build (blind agents and arbitration read them), and they are removed before the branch is pushed. Use it for a repository that allows no doc comments. |
| `features.adr` | `true` | Phase 8a. The format comes from `adr.format`. |
| `features.visual_review` | `true` | The Phase 3 visual review (`vr_prepare.py`). |
| `features.architecture_diagrams` | `true` | The Phase 9 diagram gate and the `/stub` map refresh. |
| `features.learned_rules` | `true` | Phase 8b. |
| `features.product_model` | `true` | The `/plan` product model (`product_model.path`). |
| `features.time_logging` | `true` | The time-logging gate (`references/time-logging.md`). |
| `features.deferred` | `true` | The deferred report after a build. |
| `features.product_summary` | `true` | The runner's product summary after a build. |
| `features.proofs` | `false` | The proof phase: integration-test and GUI proofs, attached to the PR and the ticket. |
| `adr.format` | `asd`, `envoy-bin-adr` | `asd`: `references/formats/adr.md`. `envoy-bin-adr`: the repository's `bin/adr` tool and its format. |
| `adr.dir` | `"docs/adr"` | Where ADRs live. |
| `product_model.path` | `"docs/product/model.md"` | The product model `/plan` reads. |
| `tracker.kind` | `jira`, `linear`, `none` | The ticket system of Phase 1, Phase 9 and `/plan`. |
| `tracker.require_issue` | `false` | `true`: a build does not start without a ticket. |
| `tracker.team` | `null` | The team key, such as `ENG`. |
| `tracker.token_file` | `null` | A file that holds the API token. The token is read at call time, never put in the environment, a command line or a log. |
| `nav.structural` | `true` | The code-navigation tools that need no doc comments: outline, find, callers, search, signature. |
| `nav.contract` | `everywhere`, `surface`, `off` | Contract and doc reads (`code_item` in `contract` or `doc` mode). `surface`: only for the symbols on the dossier's contract surface, because nothing else carries a contract. |
| `nav.enforce` | `redirect`, `surface`, `off` | When the read guard sends a raw file read to the navigation tools. `surface`: only for files on the contract surface. |
| `delivery.flows` | `null` or `{"stub": bool, "kanban": bool}` | Which flows the repository allows. It wins over the dashboard switch (`delivery_flows.py`, `classify_delivery.py`, `auto_work.py`, the dashboard, which shows "set by profile" and refuses the toggle). `null` keeps the dashboard switch (`~/.agentic/delivery-flows.json`). |
| `delivery.stub` | `{branch, target, verify}` | How a batch is integrated: the integration branch pattern (`<date>` is today, `<name>` the batch name, `batch-<date>` without one), its target and how it is verified. `stack-suite`: the full stack suite in the VM, the `local-stack` receipt, `land_stub.py` may merge. `proofs`: on the batch head, the local stack, the full suite for the affected code and every member's saved proofs (`proof_run.py`); one bundle goes to each member's ticket and to the batch PR, which stays a draft until then and is then marked ready (never merged). `ci`: CI on the head is the only proof. Read by `stub_target.py`, `merge_dossier.py`, `land_stub.py`, `/stub` and the dashboard. |
| `delivery.kanban` | `{target, verify}` | How a direct PR is targeted and verified. `ci`: CI is the only proof. `proofs`: the dossier's own proof phase is a proof beside CI. |
| `worktree.create`, `worktree.remove` | `null` | The repository's own worktree commands, for every build worktree (`scripts/worktree_cmd.py`). They run in the main checkout. `{path}` (the path the pipeline asks for), `{name}` (its last part, `<repo>-<ID>`), `{branch}` and `{main}` are filled in, shell-quoted. A new branch is cut at the pipeline's start point first. The command may put the worktree elsewhere: the helper finds it by its branch. `null` means plain `git worktree add` and `remove`. |
| `commits.subject` | `key-prefix`, `conventional` | `KEY-1: summary`, or `type(scope): summary`. |
| `guardrails.blocked_commands` | `[]` | Command patterns that no agent of the pipeline runs (refused by the Bash guard). |
| `standards` | `{}` | Role to a list of repository files that bind that role, in addition to the plugin's standards. Roles: `orchestrator`, `plan`, `implementer`, `unit-test-author`, `integration-test-author`, `reviewer`, `reviewer:<lens>`, `document-drafter`. A repository standard wins over a plugin standard on the same point. |

A key in this table that no script reads yet is a declared switch. The phase
that owns the step still honours it, by the rule above.

## Example: a TypeScript repository with no doc comments, kept local

`~/.agentic/profiles/envoy.json`:

```json
{
  "comment": "Envoy: TS/Next.js monorepo, main + merge queue, Linear ENG, no code comments",
  "languages": ["typescript"],
  "branches": { "base": "main", "release": null },
  "contract_docs": "strip_before_push",
  "features": { "visual_review": false, "architecture_diagrams": false, "learned_rules": false,
                "time_logging": false, "proofs": true },
  "adr": { "format": "envoy-bin-adr", "dir": "docs/adrs" },
  "product_model": { "path": "GLOSSARY.md" },
  "tracker": { "kind": "linear", "require_issue": true, "team": "ENG",
               "token_file": "~/.t3/userdata/secrets/issue-tracker-bGluZWFy-token.bin" },
  "nav": { "contract": "surface", "enforce": "surface" },
  "delivery": { "flows": { "stub": true, "kanban": true },
                "stub": { "branch": "feature/<name>", "target": "main", "verify": "proofs" },
                "kanban": { "target": "main", "verify": "proofs" } },
  "worktree": { "create": "bin/create-worktree.sh {name} {branch}", "remove": "bin/remove-worktree.sh {name} --keep-branch --force" },
  "commits": { "subject": "conventional" },
  "guardrails": { "blocked_commands": ["pnpm db:dump-from-prod*", "bin/dump-prod-org*", "bin/prod-db-ro*"] },
  "standards": { "implementer": ["AGENTS.md"] }
}
```
