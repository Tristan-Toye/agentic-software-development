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
| `languages` | `"auto"` or a list of `rust`, `python`, `csharp`, `typescript` | Language detection: visual review, code navigation, stub materialising. A list replaces detection. A list that names `typescript` also makes `run_tests.py` add Vitest's JSON reporter to a Vitest command. |
| `branches.base` | `"development"` | The branch a build forks from and a PR targets when the delivery section does not say otherwise. |
| `branches.release` | `"production"`, or `null` | The release branch, when there is one. |
| `contract_docs` | `persistent`, `strip_before_push` | `strip_before_push`: the contract's doc comments exist during the build (blind agents and arbitration read them), and `scripts/strip_contract_docs.py` removes them before the first push. Use it for a repository that allows no doc comments. See "Contract docs that are stripped before the push" below. |
| `contract_docs_lint_allow` | `[]`, or a list of lint rule ids | Under `strip_before_push`: the lint rules that forbid the contract's doc comments (Envoy: `["envoy/restrict-comments"]`). `run_gates.py` allows them in the lint gates while the tree holds contract docs, and never after the strip. |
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
| `delivery.flows` | `null` or `{"stub": bool, "kanban": bool}` | Which flows the repository allows. `null` keeps the dashboard switch (`~/.agentic/delivery-flows.json`). |
| `delivery.stub` | `{branch, target, verify}` | How a batch is integrated: the integration branch pattern, its target and how it is verified (`stack-suite`, `proofs`, `ci`). |
| `delivery.kanban` | `{target, verify}` | How a direct PR is targeted and verified (`ci`, `proofs`). |
| `worktree.create`, `worktree.remove` | `null` | The repository's own worktree commands. `{path}` and `{branch}` are filled in. `null` means plain `git worktree add` and `remove`. |
| `commits.subject` | `key-prefix`, `conventional` | `KEY-1: summary`, or `type(scope): summary`. |
| `guardrails.blocked_commands` | `[]` | Command patterns that no agent of the pipeline runs (refused by the Bash guard). |
| `standards` | `{}` | Role to a list of repository files that bind that role, in addition to the plugin's standards. Roles: `orchestrator`, `plan`, `implementer`, `unit-test-author`, `integration-test-author`, `reviewer`, `reviewer:<lens>`, `document-drafter`. A repository standard wins over a plugin standard on the same point. |

A key in this table that no script reads yet is a declared switch. The phase
that owns the step still honours it, by the rule above.

## Contract docs that are stripped before the push

`contract_docs: strip_before_push` is for a repository whose lint forbids doc
comments. The contract-first build still needs them: the blind test authors
and the implementers read the stubs' doc comments, and Phase 6 arbitrates with
them. So the docs exist during the build, and nothing that is pushed carries
them. The dossier's `## Contract` section is the permanent copy of the
contract.

The life of the docs in one build:

| When | What runs | The docs |
|---|---|---|
| Phase 2 to the end of Phase 5 | The contract commit, the fan-out, the merges. Every gate run (`run_gates.py`) allows the `contract_docs_lint_allow` rules in the lint gates and prints `CONTRACT-DOCS: present`. | In the stubs and in the merged files. |
| Before the first push | `strip_contract_docs.py --root X --dossier <ID>`, then the round check (`run_gates.py --round`), whose lint gates now run with no allowance (`CONTRACT-DOCS: none in the tree`), then a commit `strip contract docs` through the hooks, then the push. Log `CONTRACT-DOCS: stripped <N> comment(s) on <sha>`. | Removed from the tree. |
| Every gate run after the strip | The lint gates run with no allowance. A comment an implementer added anywhere fails them, as the repository's CI would. | None. |
| After the strip | Arbitration, fix rounds, review, the PR. The contract comes from the dossier's `## Contract` section, and a ruling quotes it. Payloads take it as they already do after the merge: from that section, or a test author's from the contract commit (`compose_payloads.py --contract-ref`). A row-3 contract fix goes into the dossier and the payloads, never into a file. | Only in the dossier, and in the commits before the strip. |

The first push is in Phase 6 under the `ci` and `stub` suite runners (the push
that opens the draft PR), and in Phase 9 under `local`. Each later push is
guarded, so a fix that adds a doc comment again cannot ship it:

- **The Bash guard** (`scripts/hooks/bash_guard.py`) refuses an agent's `git
  push` while the committed head adds a contract doc comment. It needs no
  `.discovery/`.
- **`gate_commit.py --push`** and **`fix_deferred_pr.py`** refuse the push
  the same way, before they call git.
- All three call `strip_contract_docs.push_refusal`, and all three fail open:
  an error never blocks a push.

The other scripts that push (`merge_dossier.py`, `ci_recover.py`,
`stub_sync_pr.py`, `map_refresh_pr.py`, `land_stub.py`) push merges or
records of branches that were already guarded, so they are not changed.

What the strip removes: a doc comment that the diff from the base adds, on a
symbol of the contract surface (`contract_surface.py`, or the dossier's
`## Contract` blocks when that script is not installed). A comment that was on
the base is never touched. It keeps lint directives, a JSDoc that is only
`@public` or `@internal`, and `@invariant` and `@external-contract` tags, which
it rewrites to the single-line form the lint allows (`// @invariant <text>`).
`--check` reads the committed head and exits 1 when it still adds one; a
second strip removes nothing.

A run that pushes with no dossier (a repair, a hand edit) is checked against
every file the branch changes. The commits before the strip still hold the
docs. A squash merge drops them from the target branch; a merge commit keeps
them in its history.

## Example: a TypeScript repository with no doc comments, kept local

`~/.agentic/profiles/envoy.json`:

```json
{
  "comment": "Envoy: TS/Next.js monorepo, main + merge queue, Linear ENG, no code comments",
  "languages": ["typescript"],
  "branches": { "base": "main", "release": null },
  "contract_docs": "strip_before_push",
  "contract_docs_lint_allow": ["envoy/restrict-comments"],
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
