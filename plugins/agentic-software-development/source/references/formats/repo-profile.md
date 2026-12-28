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
- **A running process reads the profile through the code on disk.** A runner
  can live for days. When a plugin update changes `scripts/repo_profile.py` or
  `config/profile-defaults.json` in that time, the loader of that process asks
  a new interpreter for the profile. A key that the update added is then not an
  unknown key for a run in flight. A profile that does not validate is still an
  error.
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
| `languages` | `"auto"` or a list of `rust`, `python`, `csharp`, `typescript` | Language detection: visual review, code navigation, stub materialising. A list replaces detection. The read guard sends raw reads of `.ts`/`.js` files to the navigation tools only when the list names `typescript`. A list that names `typescript` also makes `run_tests.py` add Vitest's JSON reporter to a Vitest command. |
| `branches.base` | `"development"` | The branch a build forks from and a PR targets when the delivery section does not say otherwise. Plan and research PRs (`merge_docs_prs.py`), the mainline of `/fix-deferred` and the dashboard read it through `scripts/branches.py`. |
| `branches.release` | `"production"`, or `null` | The release branch, when there is one. |
| `contract_docs` | `persistent`, `strip_before_push` | `strip_before_push`: the contract's doc comments exist during the build (blind agents and arbitration read them), and `scripts/strip_contract_docs.py` removes them before the first push, together with the `promise:` citation comments (`//`, `#` or `/* */`, whole line or after code; TypeScript/JavaScript, Go, Java, Kotlin, C#, Rust, Python, Ruby) of the files the build added. Use it for a repository that allows no doc comments. See "Contract docs that are stripped before the push" below. |
| `features.adr` | `true` | Phase 8a. The format comes from `adr.format`. |
| `features.visual_review` | `true` | The Phase 3 visual review (`vr_prepare.py`). |
| `features.architecture_diagrams` | `true` | The Phase 9 diagram gate and the `/stub` map refresh. `false` also removes the `arch_find` tool from a lean runner session. |
| `features.learned_rules` | `true` | Phase 8b. |
| `features.product_model` | `true` | The `/plan` product model (`product_model.path`). |
| `features.time_logging` | `true` | The time-logging gate (`references/time-logging.md`). |
| `features.deferred` | `true` | The deferred report after a build. |
| `features.product_summary` | `true` | The runner's product summary after a build. |
| `features.proofs` | `false` | The proof phase (`references/work-on/phase-proofs.md`): integration-test and GUI proofs, checked, attached to the PR and the ticket. |
| `features.stress_test` | `false` | `/work-on` Phase 6b: scenarios run through the real entry points after a green Phase 6. |
| `features.closeout_review` | `false` | The closeout review after Phase 7: one review by a reviewer of another model family. Needs `closeout_review.command`. |
| `closeout_review.command` | `null` | The command that runs the closeout reviewer (prompt on standard input, findings on standard output). |
| `contract_lint.tag_shape` | `null` | A regular expression every kept contract tag line must match, under `contract_docs: strip_before_push` (#873). `null`: the built-in shape, one whole line `// @external-contract <topic>: <text>` or `// @invariant <text>` (`#` in Python) with a one-token topic. `validate_pipeline.py --pre-fanout` checks the `@external-contract` and `@invariant` tags of the contract's code blocks against it and names the line and the shape. Set it to the repository's own comment-lint shape. |
| `contract_lint.layer_rules` | `[]` | The repository's import and layer lint rules, as `{"paths": <glob>, "forbid": <regex>, "rule": <text>}`: a file the contract creates under `paths` may not hold a line matching `forbid`. `validate_pipeline.py --pre-fanout` checks each contract code block, and the stub file when `--worktree` holds it, so a layer violation fails Phase 3 before any agent runs (#854). Copy the rules from the repository's knowledge file for lint rules. |
| `adr.format` | `asd`, `envoy-bin-adr` | `asd`: `references/formats/adr.md`. `envoy-bin-adr`: the repository's `bin/adr` tool and its format (`references/formats/adr.md`, "The repository's own ADR tool"); `validate_pipeline.py` checks the ADRs a branch adds in that format. |
| `adr.dir` | `"docs/adr"` | Where ADRs live. |
| `product_model.path` | `"docs/product/model.md"` | The product model `/plan` reads. |
| `tracker.kind` | `jira`, `linear`, `none` | The ticket system of Phase 1, Phase 9 and `/plan`. `linear` goes through `scripts/tracker.py` (`check`, `get`, `comment`, `attach`, `create`); `jira` keeps the Atlassian tools; `none` skips the ticket steps. The dossier keeps the key in `ticket:` (`jira:` in an older dossier). |
| `tracker.via` | `api`, `mcp` | How a `linear` tracker is reached. `api`: `scripts/tracker.py` with the token of `tracker.token_file` or the keychain item `asd-linear`. `mcp`: the session's Linear MCP tools (`mcp__linear-server__*`), no token; `tracker.py` exits 3 and names the MCP call for each action, and proof uploads go through `proof_run.py uploads` and `attach --ticket-urls` (`references/work-on/phase-proofs.md`). |
| `tracker.require_issue` | `false` | `true`: a build does not start without a ticket: `/plan` and `/work-on` ask the owner when none is given (A create one, B give a key, C continue without, logged `TICKET: none — owner waived`); interactive sessions ask with `AskUserQuestion` and create only after A, a runner raises an owner question card and never creates. |
| `tracker.team` | `null` | The team key, such as `ENG`. |
| `tracker.token_file` | `null` | A file that holds the API token. The token is read at call time, never put in the environment, a command line or a log. |
| `nav.structural` | `true` | The code-navigation tools that need no doc comments: `code_outline`, `code_find`, `code_callers`, `code_search`, `code_grep`, `code_replace`, and `code_item` in `full`, `signature`, `members` and `api` mode. `false` removes them from the tool list, and `code_nav.py` refuses them (exit 3). |
| `nav.contract` | `everywhere`, `surface`, `off` | Contract and doc reads (`code_item` in `contract` or `doc` mode). `surface`: only for the symbols on the contract surface of the dossier being built, because nothing else carries a contract; elsewhere the answer is `no contract here: …; read the code`. `off`: the two modes leave the tool list. |
| `nav.enforce` | `redirect`, `surface`, `off` | When the read guard sends a raw read of a source file (a `sed -n` window, a wide or repeated Read window, a whole read of a large file) to the navigation tools. `surface`: only for files on the contract surface, and to `code_item` mode `contract`. `off`: never. Markdown and dossier reads keep their refusals in every mode. `redirect` is valid with `nav.contract: surface` or `off`: every file the engine parses is guarded, and the refusals and rewrites name only the calls that need no doc comment (`code_outline`, `code_item` with `@N-M`, `code_grep`). |
| `nav.subagents` | `off`, `trial`, `on` | Whether the read-only sub-agents of the navigation trial (`nav_subagents` in `shared/context-guard.yaml`, default `reviewer` and `code-scout`) get the read guard's refusals for source code: a whole or windowed `Read` and a content `Grep` are refused with the exact navigation call. `off` (default): no refusal, as before. `on`: every spawn of those agents gets them. `trial`: half of the spawns get them, chosen by a hash of the agent ID, so that `scripts/nav_trial_report.py` can compare the two halves. The same refused call sent again passes once. The key has an effect only when `nav.enforce` is not `off`; the combination is not an error. |
| `delivery.flows` | `null` or `{"stub": bool, "kanban": bool, "branched_work": bool}` | Which flows the repository allows (`branched_work` is not a flow of its own: it changes how the stub flow builds and merges, see the next row). It wins over the dashboard switch (`delivery_flows.py`, `classify_delivery.py`, `auto_work.py`, the dashboard, which shows "set by profile" and refuses the toggle). `null` keeps the dashboard switch (`~/.agentic/delivery-flows.json`). |
| `delivery.flows.branched_work` | `true` | The branched-work flow (default off: every behaviour below is today's, unchanged). A dossier builds as soon as everything it needs sits on ONE branch: 1:1 on a done blocker that has an open PR, it builds on that blocker's head and its PR goes into that branch (`stub_target.py --dossier`, `stack: <branch>`); with several unmerged blockers it waits until they are merged into one common branch (`stub_target.py --blockers` exits 4 until they are). When the base merges, the PRs stacked on it are retargeted and the base is merged into them (`merge_dossier.py --restack`; a merge, never a rebase, never a force-push). Every merged PR is a trigger (the dashboard's merge detector runs the restack, stamps `<repo>.merged.wake` so waiting runners look at once, and gives auto work a look now). Humans merge the dossier PRs and the integration PR: no auto-merge of those (eager merge, docs PRs, the merge queue's non-button sources, `land_stub.py`); the owner's Merge button stays. The `/stub` run's own PRs into the feature branch (fix rounds, syncs, map refresh, preflight repairs) only repair the integration, so the run still merges them itself (`stub_own_merge.py`, `stub_sync_pr.py`). `/stub` starts only when every open PR whose base is the feature branch is merged, no dossier of the batch is still to be built, and no live `/plan` run targets it; it verifies first and opens the integration PR at its END (`merge_dossier.py --open-stub-pr`). A dossier that appears while the integration PR is open joins it (its PR goes into the feature branch, the integration PR grows, a live `/stub` run is stopped through the runner's `stop` and re-runs when the conditions hold again), and `/plan` says "joins the open stub". Needs `delivery.flows.stub` on. |
| `delivery.merge_method` | `merge` | How the merge queue merges a dossier's pull request into its stub or batch branch, and a stack or batch PR: `merge` (a merge commit), `squash` or `rebase`. Set it to what the repository's GitHub settings allow; a repository that allows only squash refuses a merge commit. `merge_dossier.py --method` overrides it for one call. |
| `delivery.tests_pr` | `inline`, `stacked` | Where a build's test files go. `inline`, the default: in the dossier's one PR, as before. `stacked`: `/work-on` Phase 9 opens two PRs. The functional PR has no test files (a test file that already existed on the base and was modified stays at its base version, never deleted), and `pnpm check` and knip stay green on its branch. The tests PR has the functional branch as its base, is titled `test(<scope>): tests for #N`, carries the same review label (`owner review` or `fast review`, never `full review`), and its description gives the test lines and the ratio to `plan.max_test_ratio`; the functional PR's description says `Tests: #M (stacked on this PR)`. The dossier records it as `tests_pr:`. The tests PR merges into the functional branch before the functional PR merges (`merge_dossier.py`, `/after-merge`); a PR stacked on a functional PR is stacked on its tests branch. `scripts/split_tests_pr.py` does the split. |
| `delivery.evidence` | `log`, `signed` | What counts as proof of a local gate run on the final head. `log`, the default: the `GATES: run` line that `run_gates.py --build-log` writes. `signed`: the line counts only with an `EVIDENCE:` line that `scripts/evidence.py` accepts, and the PR description carries both lines under `## Local verdict`. Use `signed` where CI gives no verdict for a pull request (a PR into a stub branch). Run `evidence.py keygen` once on each machine. |
| `delivery.host` | `github`, `bitbucket` | The git host of pull requests and CI. Every script reaches it through `scripts/git_host.py`, which speaks one vocabulary (the subset of the `gh` command line the pipeline uses, listed in that file's header). `github`: the call goes to `gh` unchanged. `bitbucket`: it is translated to the Bitbucket Cloud REST API and answered in gh's shapes; workspace and repository come from the `origin` remote; CI is Bitbucket Pipelines (a run is a pipeline, a check is a step). A session runs `python3 ${PLUGIN_ROOT}/scripts/git_host.py pr …` where a text says `gh pr …`; the profile summary says so at session start. What Bitbucket cannot do (`gh api`, `gh stack`, `pr reopen`, `pr merge --auto`) exits 2 with `not supported on bitbucket: …`, never a silent fallback. The merge refusals of every session cover `git_host.py pr merge` as they cover `gh pr merge`. |
| `delivery.token_file` | `null` | Bitbucket only: the file that holds the API token (scopes: read and write on repository, pull request and pipeline). Read at call time, never put in the environment, a command line or a log. `null`: the environment variable `BITBUCKET_TOKEN`. |
| `delivery.token_var` | `null` | Bitbucket only: when set, `delivery.token_file` is a `KEY=value` file and this is the key that holds the token. `null`: the whole file is the token. |
| `delivery.stub` | `{branch, target, verify, unbatched}` | How a batch is integrated: the integration branch pattern (`<date>` is today, `<name>` the batch name, `batch-<date>` without one), its target and how it is verified. `stack-suite`: the full stack suite in the VM, the `local-stack` receipt, `land_stub.py` may merge. `proofs`: on the batch head, the local stack, the full suite for the affected code and every member's saved proofs (`proof_run.py`); one bundle goes to each member's ticket and to the batch PR, which stays a draft until then and is then marked ready (never merged). `ci`: CI on the head is the only proof. A dossier can name its batch in front matter (`batch: <name>`). When the pattern holds `<name>`, the dossier then uses `feature/<name>` and no other branch: `/work-on` builds on it (cut from `origin/<target>` and pushed when it does not exist), `/plan` cuts the contract worktree from it, the merge queue and eager merge merge into it, and the dashboard lists the dossier under it. Several batches run in parallel in one repository, and one batch's integration never makes another wait. `unbatched` (`shared`, the default, or `own`) says where a dossier without `batch:` goes. `shared`: the newest unnamed batch branch (`feature/batch-<date>`). `own`, for a repository whose every dossier ships through a feature branch of its own: the dossier is a batch of its own, named after the slug of its file name (`.discovery/dossiers/W-001-organization-specific-impact-types.md` is batch `organization-specific-impact-types`, branch `feature/organization-specific-impact-types`), so it is built on, merged into and listed under that branch; `batch:` still wins, which is how sibling tickets share one branch. The one derivation is `branches.dossier_batch`. Either way a dossier without `batch:` never uses a named batch's branch (under `own` it has its own); the merge queue refuses its PR on a named batch's branch and never moves it there by itself. The rule lives in `stub_target.py` (`--dossier`, `--name`). Read by `stub_target.py`, `merge_dossier.py`, `land_stub.py`, `/stub` and the dashboard. |
| `tests.round_scope` | `affected`, `full` | What a fix round (`/work-on` Phase 6 and 7, `/fix-deferred`) and a base merge (a mid-build sync, a stacked build, `/resolve-merge`) test. `affected`: the red-proof tests of the round's fixes, the affected tests of the touched files (`affected_literals.py importers`) and the compile, lint and format gates; `run_gates.py --round` then holds back every gate with no `[paths:]` of its own that is a test gate or holds a test command (a scoped `cargo test -p x` and a mixed `cargo clippy && cargo test` too); it runs when `--round-tests` names it or in a full run. A script the loader cannot read (`pnpm check:ci`) runs every round unless it is marked `[kind: test]`. `full`: also the full tests of the packages the round changed. |
| `tests.full_suite` | `once`, `every_round` | How often a build runs the full suite. `once`: CI's run on the pushed head when CI runs the suite (`SUITE-RUNNER: ci`), with no local full run; deferred to `/stub` when the PR lands on a stub or feature branch (`SUITE-RUNNER: stub`); else (`local`) one run on the final head (`/work-on` Phase 9). `every_round`: a full run when the new tests are first green and a runner verdict on each fixed head. |
| `tests.flake_loop` | `off`, `final_head` | `flake_loop.py`: repeated, throttled runs of the test files that carry a flake-risk marker. `off`: it runs nothing and logs `FLAKE-LOOP: skipped — disabled by repo profile (tests.flake_loop)`. `final_head`: once, on the final head (`/work-on` Phase 9). |
| `gates.autofix` | `null` | The repository's formatter in write mode, with `{files}` for the files (`pnpm exec prettier --write --ignore-unknown {files}`). It is the autofix command of every gates file that has no `autofix:` line: `gate_commit.py` and `merge_packages.py` format their files with it, and the round check the changed test files. A line in a gates file wins. A formatter, not a linter's fix mode. |
| `plan.max_test_ratio` | `1.5` | Test lines per production line of one change. The test authors write the fewest tests that cover each promised behaviour and acceptance criterion (`sub-agents/unit-test-author.md`, "Test budget"); the `tests` lens flags redundancy; `split_tests_pr.py` prints the real ratio beside it. It is a target for the writers: no gate reads it. |
| `plan.split_lines` | `6000`, or `null` | Added production lines above which `/plan` proposes a split into slices along user journeys, as a `CONFIRM` row the owner may answer `keep whole — <reason>` (`references/plan/phase-3.md`, "Scope"). `plan_gates.py` checks the `Size:` estimate against it. `null`: no limit. |
| `review.frame_reviewers` | `[]` | Handles (tracker or host) of the repository's code reviewers who approve a plan's product-shaped frame before the dossier becomes `ready`: a new product concept, a new page or route, a new user-visible state, or a new cross-cutting mechanism (`references/plan/phase-8.md`, "The reviewer frame gate"). `[]` keeps today's behaviour: only the owner approves. Read by `/plan` Phase 8. |
| `review.depth` | `"standard"` | The review passes of `/work-on` Phase 7 (`review_shards.LAYOUTS` and `ACROSS`). `standard`: `defects` (the question sets `correctness`, `security`, `performance`) on each shard, then `reuse` (`architecture`, `simplicity`) and one `journey` pass per journey (`journey`, `ux`, at most four) over the whole change, or one `whole` pass for both on a one-shard change. `deep`: four reviewers on each shard, `defects`, `architecture`, `simplicity` and `surface` (`style`, `performance`, `ux`). Every reviewer may report outside its sets. Choose `deep` where a missed design problem costs more than the added tokens. |
| `review.shard_lines`, `review.shard_files` | `1500`, `25` | The size of one review shard in `/work-on` Phase 7: the added lines and the files one reviewer reads in one pass. `review_shards.py` splits a larger change by directory, and each pass of `review.depth` runs once per shard, so the review grows with the change. Lower them when the passes report `UNREACHED` locations; raise them only with a model that reads more in one pass. |
| `review.function_lines` | `100` | The body lines (no blank line, no comment) one function may have. `fact_gate.py` holds a change that writes a longer function, or that makes a function already over the limit longer by more than a fifth of it (kind `long-function`, measured by `rf_observables.py`). It measures only what the change wrote, so the limit needs no baseline of old code. Lower it to the length your reviewers already ask for; an exception is one `FACT-RULED:` line that the PR description lists. |
| `review.judged` | `race-condition`, `work-amplification` | The kinds of review finding that the owner rules no script can tell: `[{"family": "<name>", "reason": "<why>"}]`, with a family name of `review_categories.py families` or a ledger slug. Phase 8c asks for a check, or a tracker issue, for every kind that the review finds in a second run; a kind listed here owes neither. Only the owner writes this list: a build-log line never states a judgement, because the agent that wants to finish is the one who would write it. The default holds two families: a script cannot tell a race from an interleaving that is safe, and it cannot see that two calls read the same data. The plan review asks about both before code exists (`One reader`, `Writes that can meet`), and the reviewer asks again on the code. A profile that sets this key replaces the default, and `[]` makes both families due again. |
| `auto_work.mode` | `full`, `handoff` | What automatic work (`auto_work.py`, the dashboard's switch) does. `full`, the default: the whole cycle, ending with the scripted stub merge (`land_stub.py`) whose merge starts the next cycle. `handoff`, for a repository where a person merges into the target: plan, `/work-on`, then per batch (stub or feature branch) Integrate and `/stub`, and it stops with the batch's PR ready for the owner to merge. No "Fix all deferred" and no held-fix rounds (open deferred items stay open for the owner); `auto_work.py --enable` does not turn `land_stub.py` on, and `land_all` skips the repository; merged non-code PRs go only into the batch's own branch, never into `branches.base`; a finished dossier still merges into its own batch branch (eager merge). Batches are independent, and new dossiers are pulled every tick instead of at a stub merge. See "Automatic work" in `references/owner-questions.md`. Read by `auto_work.py`, `land_stub.py` and the dashboard. |
| `auto_work.plan_blocked` | bool, default `true` | Whether automatic work (either mode) starts a `/plan` for each tracker ticket key in the `blocks:` of a built dossier (`pr` or `done`, no live run) that has no dossier yet and no `/plan` run of its own, once per key ever (`<repo>.plan-blocked.json`). `false` turns it off; a `W-` dossier id in `blocks:` is never planned this way. Read by `auto_work.py` (`plan_blocked_step`). |
| `auto_work.followups` | `auto`, `approve` | Whether automatic work plans a follow-up dossier (a `FOLLOW-UP-DOSSIER:` marker or an owner-ruled deferred item) on its own. `auto`, the default: as soon as it is logged, once triage sends it to `plan`. `approve`: never without the owner: for each such item `followup_step` posts one owner question (A plan it as a dossier, B drop it) and starts nothing until it is answered; A starts the plan run, B records the item as declined in `<repo>.follow-ups.json` and logs `FOLLOW-UP-DROPPED: <key> — owner declined` in the parent dossier. Read by `auto_work.py` (`followup_step`). |
| `delivery.kanban` | `{target, verify}` | How a direct PR is targeted and verified. `ci`: CI is the only proof. `proofs`: the dossier's own proof phase is a proof beside CI. |
| `worktree.create`, `worktree.remove` | `null` | The repository's own worktree commands, for every build worktree (`scripts/worktree_cmd.py`). They run in the main checkout. `{path}` (the path the pipeline asks for), `{name}` (its last part, `<repo>-<ID>`, always in lower case: `envoy-w-055`, never `envoy-W-055`, because a worktree name becomes a host name and, on a case-insensitive disk, both spellings are one file), `{branch}` and `{main}` are filled in, shell-quoted. A new branch is cut at the pipeline's start point first. The command may put the worktree elsewhere: the helper finds it by its branch. `null` means plain `git worktree add` and `remove`. |
| `worktree.create_package` | `null` | The command for an implementer's package worktree (`scripts/worktree_cmd.py add --kind package`), same fields. `null` uses `worktree.create`. Set it when the repository command does work a package does not need, such as a database per worktree. |
| `commits.subject` | `key-prefix`, `conventional` | `KEY-1: summary`, or `type(scope): summary` with the key in the PR body only. Read by `compose_payloads.py` (the implementer's `COMMIT_SUBJECT`), `plan_mechanics.py` (the contract and plan commits, the plan PR title) and `fix_deferred_prep.py`. |
| `guardrails.blocked_commands` | `[]` | Glob patterns of commands that no agent of the pipeline runs. `scripts/hooks/bash_guard.py` refuses a Bash call when one stage of it matches, in any repository with a profile file: after wrappers (`env`, `time`), a `./` or leading directories, `pnpm\|npm\|yarn run` and `pnpm -C <dir>` are taken off, and `bash -c '<text>'` is judged too. A broken profile blocks nothing. |
| `proofs.stack.up` | `null` | The command that starts the local stack (run in the background in its own process group, from the checkout). |
| `proofs.stack.url` | `null` | A command that prints the stack's base URL; the stack is ready when that URL answers. |
| `proofs.stack.down` | `null` | A command that stops the stack. The process group `up` started is stopped in any case. |
| `proofs.stack.ready_timeout` | `600` | Seconds `up` waits for the URL to answer. |
| `proofs.stack.register` | `null` | A command (run from the checkout) that re-registers the stack's route, for example its HTTPS proxy site, which a sibling stack leasing the same ports or a worktree removal can delete after `up` logged success. `capture` runs it right before each capture, then probes the `url` (insecure TLS accepted, 5 s timeout); an unreachable URL stops the capture at once with `PROOF-CAPTURE: blocked — <url> unreachable after re-register: <error>` instead of waiting out `ready_timeout`. |
| `proofs.stack.seed_source` | `null` | A command that prints the name of the data the stack was seeded from. |
| `proofs.stack.allowed_dumps` | `[]` | The seed data a proof may run on. When set, `up` stops a stack whose `seed_source` names other data. |
| `proofs.stack.seed_paths` | `[]` | Globs of the files that hold the seed or demo data. `capture --since` retakes every flow when one changed. With the list empty it retakes the affected flows only and notes that it cannot see a seed change; `--retake-all` covers that case. |
| `proofs.stack.reset` | `null` | A command that puts the data of the stack back to its seed. `capture` runs it before it runs a flow again after a page reload. Then it does the `allowed_dumps` check again and takes a new login URL. With no command, the flow runs again on the saved data, and the `PROOF-VERIFY` line says so. |
| `proofs.login` | `null` | A command that prints a one-use login URL and stays alive until it is used. The URL is a credential: only the driver's environment holds it. |
| `proofs.integration_tests` | `null` | The integration-test command; `{tests}` is replaced by the test files (the criteria's owners by default). |
| `proofs.gui.paths` | `[]` | Globs. A dossier whose owned or changed paths match one is a GUI dossier, and so is one with a criterion tagged `env: gui`. |
| `proofs.gui.viewports` | desktop 1440×900, mobile 390×844 | `[{name, width, height}]`: each GUI flow is captured at each one. |
| `proofs.gui.playwright_from` | `"."` | The directory, relative to the checkout, whose `node_modules` hold Playwright. |
| `proofs.waived_page_errors` | `[]` | The owner's rulings on uncaught page errors that are known issues outside a change, as `{"match": str, "reason": str}`. `verify` turns a page error whose message contains `match` into a warning (`waived page error ... : <reason>`). The bundle keeps the error, and the attached proof section names each waiver with its reason. Every other page error still fails the bundle. Remove an entry once its fix is on the base branch. |
| `proofs.forbid_text` | `[]` | Text no capture may show: the real name or e-mail of the account that signs in, a customer's name, or the shape of a raw id. Each entry is a plain string or a `/regular expression/`, matched ignoring case against the page text of every screenshot; `verify` fails the bundle and names the entry by its number. Video frames are not read. |
| `proofs.hide_selectors` | `[]` | CSS selectors of things no capture shows, for example a floating chat button. The dev-server overlays of Next.js are always hidden. A flow's `hide` list adds to it for that flow. |
| `proofs.pin_storage` | `{}` | `localStorage` keys and values set in every context before its first navigation, so that the before and after bundles have the same layout. Values are strings. |
| `proofs.pin_cookies` | `{}` | The same for UI state the app keeps in cookies, as `{name: value}`, set for the stack's URL (for example `{"sidebar_state": "false"}`). |
| `proofs.data_check` | `block`, `warn` | The severity of a customer-data finding of the `proof` lens. `warn` for a stack that runs on demo data only. |
| `proofs.attach` | `pr-inline` (default), `ticket-links`, `commit:<dir>` | How the PR shows the captures: uploaded to the PR with `gh pr edit --attach` so they render inline (falls back to `ticket-links` when gh has no `--attach`), links to the ticket attachments, or the captures committed under `<dir>` on the branch. |
| `proofs.vrt.local_check` | `null` | A cheap local visual-test check (for example, every story carries its tag). The full visual-regression suite runs in CI only. |
| `proofs.vrt.ci_check` | `null` | A glob of the CI check that runs the visual-regression suite. |
| `proofs.vrt.comment_marker` | `null` | The text that marks CI's visual-regression comment on the PR; its first link is the report. |
| `standards` | `{}` | Role to a list of repository files that bind that role, in addition to the plugin's standards. Roles: `orchestrator`, `plan`, `implementer`, `unit-test-author`, `integration-test-author`, `reviewer` (every lens), `reviewer:<lens>`, `document-drafter`. `compose_payloads.py` passes them as the role's `REPO_STANDARDS` field (a staged copy for a test author). A repository standard wins over a pack and the plugin core on the same point; it loosens a core security or isolation rule only through an ADR or an arbitration. |
| `packs.enable` | `[]` | Technology packs (`skills/standards/packs/`) to load although no manifest declares them. The pack's `diff:` globs still apply. |
| `packs.disable` | `[]` | Packs never to load, also when a manifest declares them. |
| `packs.override` | `{}` | Pack to a list of repository files that replace it: the pack does not load, and the files join `REPO_STANDARDS` of each role the pack would reach. Replaced whole, never merged. |
| `glossary` | `null` | The repository's glossary file (`formats/glossary.md`). It fills `VOCABULARY` for the test authors (a staged copy), the implementer and the reviewer pass that answers the `style` questions. A file that does not exist is a warning (composer, session start, `check`), never a refusal. With no glossary file, the unit test author gets `none`. |
| `repo_skills` | `load` | `off` switches the repository's own Claude Code skills (`.claude/skills/*/SKILL.md`) off in every runner session, through `skillOverrides` in `--settings`. Use it when the plugin's standards carry the instructions and the repository's facts live in `knowledge`. An interactive session the owner starts is not touched. |
| `mcp_servers_off` | `[]` | A list of MCP server names that this repository's pipeline never calls, for example `["meetings", "notes"]`. Every runner session denies them (`deniedMcpServers` in `--settings`), so their tool names and instructions leave the prompt: about 1.7k tokens for each server that has long instructions. The switch applies with the lean runner session on or off. An entry that starts with `plugin:` is refused (the plugin's own servers are needed). With `tracker.via` `mcp`, an entry that contains `tracker.kind` is refused (the tracker's server is needed). An interactive session the owner starts is not touched. |
| `command_runs` | `session` | Where an interactive `/plan`, `/work-on` or `/fix-deferred` runs. `session` runs it in the session the owner typed it in. `runner` hands it to the dashboard's background runner (`scripts/handoff.py`, the command's first action) and the session ends its turn; every owner card then comes through the dashboard. `--here` in the arguments, or `ASD_HANDOFF=0`, runs one command in the session anyway. A runner session never hands off. |
| `knowledge` | `null` | The directory of the repository's knowledge files (`formats/repo-knowledge.md`): facts about this repository, apart from the instructions. Each area file loads for the roles and the change paths its front matter names, as the role's `REPO_KNOWLEDGE` field (a staged copy for a test author). With `features.learned_rules`, Phase 8b writes the build's repository lessons there instead of a rules file. |

A key in this table that no script reads yet is a declared switch. The phase
that owns the step still honours it, by the rule above.

## Gates and CI

The profile does not list gates; each build and each stub holds its own
gates file (`run_gates.py`). One rule binds every list: the local gates cover
every quality check CI runs (lint, type-aware lint, format, docs, checkers).
`run_gates.py <gates file> --ci-coverage <workflow files>` checks it and
prints a `CI-GAP:` line per CI check no local gate runs (exit 5). `/stub`
runs it in Step 3b and marks the stub PR ready only with no gap. A repository
whose own gate list or script wrapper names the CI checks should keep it in
step with its workflows, for example a `lint:types` script that CI runs as
`lint:types:changed` needs its own gate.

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
| Phase 2 to the end of Phase 5 | The contract commit, the fan-out, the merges. Every gate run (`run_gates.py`) skips the lint gates (`SKIP <gate> — deferred`) and prints `CONTRACT-DOCS: present`. Lint would only report the docs. | In the stubs and in the merged files. |
| Before the first push | `strip_contract_docs.py --root X --dossier <ID>`, then the round check (`run_gates.py --round`), whose lint gates run for the first time (`CONTRACT-DOCS: none in the tree`), then a commit `strip contract docs` through the hooks, then the push. Log `CONTRACT-DOCS: stripped <N> comment(s) on <sha>`. | Removed from the tree, and the `promise:` citation lines of the build's test files with them. |
| Every gate run after the strip | The lint gates run as written. A comment an implementer added anywhere fails them, as the repository's CI would. | None. |
| After the strip | Arbitration, fix rounds, review, the PR. The contract comes from the dossier's `## Contract` section, and a ruling quotes it. Payloads take it as they already do after the merge: from that section, or a test author's from the contract commit (`compose_payloads.py --contract-ref`). A row-3 contract fix goes into the dossier and the payloads, never into a file by hand; `restore_contract_docs.py` then writes it into the working tree. | In the dossier, in the commits before the strip, and in restored working trees. |

The first push is in Phase 6 under the `ci` and `stub` suite runners (the push
that opens the draft PR), and in Phase 9 under `local`. Each later push is
guarded, so a fix that adds a doc comment again cannot ship it:

- **The Bash guard** (`scripts/hooks/bash_guard.py`) refuses an agent's `git
  push` while the committed head adds a contract doc comment. It needs no
  `.discovery/`.
- **`gate_commit.py --push`** and **`fix_deferred_pr.py`** refuse the push
  the same way, before they call git.
- All three call `strip_contract_docs.push_refusal`, and all three fail open:
  an error blocks a push only from a restored worktree.
- The push is compared with the branch the build forked from: the nearest of
  `origin/<branches.base>` and the batch branches on origin. Comments that a
  batch branch already holds never block a build on it.

The other scripts that push (`merge_dossier.py`, `ci_recover.py`,
`stub_sync_pr.py`, `map_refresh_pr.py`, `land_stub.py`) push merges or
records of branches that were already guarded, so they are not changed.

A later round has the comments in its working tree: `restore_contract_docs.py
--root <worktree> --dossier <ID>` writes each one from `## Contract` above its
member where it is now, and prints `NOT-RESTORED` for one it cannot place. It
sets a required git filter that only restored worktrees run (local
configuration, `info/attributes`, two files in the worktree's git directory; no
tracked file), so `git add` stores a restored worktree's files without the
contract comments, and `git status` stays quiet. Every other byte is stored as
it is: an edited comment, another added doc comment or a `promise:` citation is
for lint and `strip_contract_docs.py` to refuse. A file the filter cannot read
with certainty is stored unchanged. When the plugin has moved,
`git add` fails and names the restore command that repairs it. Run it again after a merge, a rebase or a contract
amendment. `run_gates.py` takes the comments out while it runs; when a commit
hook refuses them, run `strip_contract_docs.py`, commit, then restore again,
and never bypass the hook. `--remove` takes the contract comments and the filter away (`LEFT` names a file
that keeps another doc comment), and
removing the last restored worktree with `remove_worktree.py` drops the filter.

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
  "features": { "visual_review": false, "architecture_diagrams": false, "learned_rules": true,
                "time_logging": false, "proofs": true },
  "adr": { "format": "envoy-bin-adr", "dir": "docs/adrs" },
  "product_model": { "path": "GLOSSARY.md" },
  "tracker": { "kind": "linear", "via": "mcp", "require_issue": true, "team": "ENG" },
  "nav": { "contract": "surface", "enforce": "surface" },
  "delivery": { "flows": { "stub": true, "kanban": true },
                "stub": { "branch": "feature/<name>", "target": "main", "verify": "proofs" },
                "kanban": { "target": "main", "verify": "proofs" } },
  "worktree": { "create": "bin/create-worktree.sh {name} {branch}", "remove": "bin/remove-worktree.sh {name} --keep-branch --force" },
  "commits": { "subject": "conventional" },
  "guardrails": { "blocked_commands": ["pnpm db:dump-from-prod*", "bin/dump-prod-org*", "bin/prod-db-ro*"] },
  "proofs": { "stack": { "up": "pnpm docker && pnpm dev", "url": "bin/worktree-browser --print-url",
                         "allowed_dumps": ["envoy-demo"] },
              "login": "pnpm local:login --print-url",
              "integration_tests": "pnpm test:db {tests}",
              "gui": { "paths": ["apps/web/app/**/*.tsx", "apps/web/components/**/*.tsx", "apps/web/hooks/**/*.ts", "apps/web/**/*.css", "packages/ui/**/*.tsx"], "playwright_from": "apps/web" },
              "data_check": "warn", "attach": "pr-inline",
              "vrt": { "local_check": "pnpm storybook:check-vrt-tags", "ci_check": "*Visual Regression*",
                       "comment_marker": "<!-- reg-comment -->" } },
  "packs": { "enable": ["authz"] },
  "glossary": "GLOSSARY.md",
  "knowledge": "docs/agent-knowledge",
  "repo_skills": "off",
  "mcp_servers_off": ["meetings", "notes"]
}
```

The plugin's packs carry the instructions, so the example names no
repository skill under `standards` and overrides no pack. What is true about
the repository (its routes, limits, commands and local conventions) lives in
`knowledge`, apart from the instructions. `packs.override` is for a repository
whose own instruction file must replace a pack whole; on a point where a
repository file and a pack disagree, the repository wins.
