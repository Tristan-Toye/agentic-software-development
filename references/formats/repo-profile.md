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
```

## Keys

| Key | Values (default first) | Read by |
|---|---|---|
| `languages` | `"auto"` or a list of `rust`, `python`, `csharp`, `typescript` | Language detection: visual review, code navigation, stub materialising. A list replaces detection. The read guard sends raw reads of `.ts`/`.js` files to the navigation tools only when the list names `typescript`. |
| `branches.base` | `"development"` | The branch a build forks from and a PR targets when the delivery section does not say otherwise. |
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
| `adr.format` | `asd`, `envoy-bin-adr` | `asd`: `references/formats/adr.md`. `envoy-bin-adr`: the repository's `bin/adr` tool and its format (`references/formats/adr.md`, "The repository's own ADR tool"); `validate_pipeline.py` checks the ADRs a branch adds in that format. |
| `adr.dir` | `"docs/adr"` | Where ADRs live. |
| `product_model.path` | `"docs/product/model.md"` | The product model `/plan` reads. |
| `tracker.kind` | `jira`, `linear`, `none` | The ticket system of Phase 1, Phase 9 and `/plan`. `linear` goes through `scripts/tracker.py` (`check`, `get`, `comment`, `attach`, `create`); `jira` keeps the Atlassian tools; `none` skips the ticket steps. The dossier keeps the key in `ticket:` (`jira:` in an older dossier). |
| `tracker.require_issue` | `false` | `true`: a build does not start without a ticket. |
| `tracker.team` | `null` | The team key, such as `ENG`. |
| `tracker.token_file` | `null` | A file that holds the API token. The token is read at call time, never put in the environment, a command line or a log. |
| `nav.structural` | `true` | The code-navigation tools that need no doc comments: `code_outline`, `code_find`, `code_callers`, `code_search`, `code_replace`, and `code_item` in `full`, `signature` and `members` mode. `false` removes them from the tool list, and `code_nav.py` refuses them (exit 3). |
| `nav.contract` | `everywhere`, `surface`, `off` | Contract and doc reads (`code_item` in `contract` or `doc` mode). `surface`: only for the symbols on the contract surface of the dossier being built, because nothing else carries a contract; elsewhere the answer is `no contract here: …; read the code`. `off`: the two modes leave the tool list. |
| `nav.enforce` | `redirect`, `surface`, `off` | When the read guard sends a raw read of a source file (a `sed -n` window, a wide or repeated Read window, a whole read of a large file) to the navigation tools. `surface`: only for files on the contract surface, and to `code_item` mode `contract`. `off`: never. Markdown and dossier reads keep their refusals in every mode. |
| `delivery.flows` | `null` or `{"stub": bool, "kanban": bool}` | Which flows the repository allows. `null` keeps the dashboard switch (`~/.agentic/delivery-flows.json`). |
| `delivery.stub` | `{branch, target, verify}` | How a batch is integrated: the integration branch pattern, its target and how it is verified (`stack-suite`, `proofs`, `ci`). |
| `delivery.kanban` | `{target, verify}` | How a direct PR is targeted and verified (`ci`, `proofs`). |
| `worktree.create`, `worktree.remove` | `null` | The repository's own worktree commands. `{path}` and `{branch}` are filled in. `null` means plain `git worktree add` and `remove`. |
| `commits.subject` | `key-prefix`, `conventional` | `KEY-1: summary`, or `type(scope): summary` with the key in the PR body only. Read by `compose_payloads.py` (the implementer's `COMMIT_SUBJECT`), `plan_mechanics.py` (the contract and plan commits, the plan PR title) and `fix_deferred_prep.py`. |
| `guardrails.blocked_commands` | `[]` | Command patterns that no agent of the pipeline runs (refused by the Bash guard). |
| `standards` | `{}` | Role to a list of repository files that bind that role, in addition to the plugin's standards. Roles: `orchestrator`, `plan`, `implementer`, `unit-test-author`, `integration-test-author`, `reviewer`, `reviewer:<lens>`, `document-drafter`. A repository standard wins over a plugin standard on the same point. |

A key in this table that no script reads yet is a declared switch. The phase
that owns the step still honours it, by the rule above.

## The contract surface

`nav.contract: surface` and `nav.enforce: surface` ask
`scripts/contract_surface.py` whether a file or a member is on the contract
surface:

```bash
python3 ${PLUGIN_ROOT}/scripts/contract_surface.py --root <X> [--dossier <ID>] [--declared]
python3 ${PLUGIN_ROOT}/scripts/contract_surface.py on --path <file> [--symbol <name>]
```

- **Members.** Each `### <path>` code block under the dossier's `## Contract`
  names one file and its members. A member is on the surface when the file in
  the checkout has it with a doc comment. A file is on the surface when one
  of its members is. So the surface is empty before Phase 2 writes the stubs,
  and empty again after `contract_docs: strip_before_push` removes the docs.
  `--declared` prints what the dossier declares, with no file check.
- **The dossier.** First hit wins, the same in a runner session and a manual
  session: `--dossier`; `ASD_DOSSIER=<ID>` (set it by hand when the rules
  below cannot find the dossier); `ASD_RUN_KEY` (the runner sets
  `<repo>.<ID>` in every stage); then the build worktree: the one ID its
  staged payloads name, else the one ID in its branch name that has a dossier
  file. No dossier gives an empty surface. The dossier is read from the
  checkout first (the worktree copy is the live one), then from the main
  checkout.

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
  "worktree": { "create": "bin/create-worktree.sh {path} {branch}", "remove": "bin/remove-worktree.sh {path}" },
  "commits": { "subject": "conventional" },
  "guardrails": { "blocked_commands": ["pnpm db:dump-from-prod*", "bin/dump-prod-org*", "bin/prod-db-ro*"] },
  "standards": { "implementer": ["AGENTS.md"] }
}
```
