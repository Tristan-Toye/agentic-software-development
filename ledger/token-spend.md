# Token-spend ledger

Every change made to cut what the pipeline spends on model tokens, why it was
made, what it should do, and how to check that it did. A hypothesis here is a
claim about a number `scripts/token_report.py` prints. Results are measured,
never estimated; an estimate is marked as one.

## How to measure

```bash
# one window, printed and saved
python3 scripts/token_report.py --since <start> --until <end> --json ledger/metrics/<date>_<name>.json
# the same, compared with an earlier snapshot
python3 scripts/token_report.py --since <start> --compare ledger/metrics/<earlier>.json
```

The report reads the opencode store (`~/.local/share/opencode/opencode.db`,
read-only) and the plugin logs (`phase-checkpoint/phase-checkpoint.log`,
`context-guard/context-guard.log` under `~/.local/share/opencode/`). Credits use
the Z.ai coding-plan multipliers per 10,000 tokens: glm-5.3 input 6.9, cached
input 1.7, output 24; glm-5.3-flash 2.3 / 0.56 / 8; reasoning counts as output.
An orchestrator run is a top-level `work-on` session of 50 steps or more.

Saved snapshots:

| File | Window | What it is |
|---|---|---|
| `metrics/2026-09-21_baseline-before-pr86.json` | 2026-09-21 → 2026-09-28 19:29:50 (cutoff) | Baseline: 3 runs (W-067, W-072, W-086) |
| `metrics/2026-09-28_after-pr86-to-92.json` | cutoff → 2026-10-04 23:59 | After PRs #86–#92: 4 runs (W-069, W-073, W-091, W-095 inquiry), run in parallel |
| `metrics/2026-10-14_budget-per-dossier.json` | 2026-09-14 → 2026-10-14 09:30 UTC | `budget_report.py`: every dossier on both hosts as a share of each plan's week |
| `metrics/2026-10-14_budget-per-dossier-with-quality.json` | the same window | the same, plus build-log quality per dossier and the seat's week calibrated from the usage log ($1,067): superseded: its quality numbers stopped at the first `## ` inside the build log (a pasted change request), so most read 0 |
| `metrics/2026-10-17_baseline-quality-corrected.json` | the same window | the same runs with the build log read to the end of the file, and the seat's week recalibrated ($1,163): **the baseline for the next eval**; compare with `budget_report.py --since <start> --whole --compare` this file |
| `metrics/2026-12-20_checkpoint-before-c139.json` | 2026-12-08 → 2026-12-19 17:50:43 +01:00 | `phase_model_cost.py --summary` (C-161): the phase runs of every pipeline command before C-139, with no dossier id. **The baseline for the next comparison**: see *Next measurement* |

## Results so far (baseline → after #86–#92)

| Metric | Before | After | Change |
|---|---|---|---|
| Credits per orchestrator run | 28,739 | 26,619 | −7% |
| Steps per orchestrator run | 700 | 904 | **+29%** |
| Credits per orchestrator step | 40.8 | 29.5 | −28% |
| Orchestrator average context | 214k | 153k | −28% |
| Orchestrator peak context (mean of runs) | 367k | 348k | −5% |
| Subagent credits per run | 8,706 | 3,616 | −58% |
| First-step context, `work-on` | 71.0k | 32.9k | −54% |
| First-step context, subagents | 41–48k | 12–26k | −45 to −70% |
| `sed`/`cat`/`head`/`tail` reads per run | 313 | 453 | +45% |
| Raw `limactl … cargo test` per run | 19 | 19 | 0% |

Orchestrator carried context by kind, after: reasoning 34.9%, read output
24.3%, bash output 14.8%, bash input 7.2%, task input 4.4% (from `carried` in
the after snapshot).

Reading: every step got cheaper, but runs took more steps, so a run cost only
7% less. The orchestrator is 86% of all spend. Four runs in parallel spent
123k credits in three days against a 60k weekly cap.

## Budget per dossier across hosts

`scripts/budget_report.py` prices one dossier (a `W-<n>` id, resumes and
subagents included) on each host and divides it by each plan's week. Plan
prices and quotas live in `ledger/plans.json`, the one place to edit them.

```bash
python3 scripts/budget_report.py --since <start> --until <end> --json ledger/metrics/<date>_budget-per-dossier.json \
  [--compare ledger/metrics/2026-10-14_budget-per-dossier.json]
```

- **opencode (GLM coding plan)**: credits per request from the store, at half
  rate outside Mon–Fri 06:00–10:00 UTC (the off-peak rate; the Sept 24–26 week
  is consistent with it: 125.8k credits at the standard rate exhausted the 60k
  Pro week). Shares use these billed credits.
- **Claude Code (claude.ai seat)**: transcripts priced at API rates per model.
  The seat's week in API dollars is calibrated from `~/.claude/usage-log.jsonl`
  (the status-line sampler logs the account's weekly %) once the log spans a
  rise of 5 points or more; until then `week_usd` in `plans.json`: **≥ $1,010**,
  the local spend since the reset ($414) over the 41% shown at 2026-10-14 08:53
  UTC. Use outside Claude Code also counts toward the %, so this is a lower
  bound and each Claude share an upper bound.
- A run with fewer than 300 requests (an inquiry, or a run in progress) is
  listed but left out of the medians.
- **Quality per dossier** comes from its `## Build log`: returns, flagged returns,
  arbitrations, defects, corrections and re-spawns, `GAP:`s and `CONTRACT-CHANGE:`s
  (negated mentions such as "no `GAP:`" excluded), distinct change requests, workflow
  runs, and the `## Work packages` row count to normalise by. A build writes its log in
  its own worktree, so the copy with the longest log across the repo's worktrees is read.
  Only logs in the current format (one `RETURNED` line per return) enter the medians;
  older prose logs would count as zero. These are indicators to compare runs by, not
  exact tallies.
- A Claude dossier counts every transcript under its session directory: the main one,
  `subagents/`, and a workflow run's agent transcripts, each API response once.
- **opencode on the openai profile** (`opencode-openai`): OpenAI's own
  published Codex credit rates per model (`plans.json` → `codex`). OpenAI
  publishes no credit allowance per plan, so a seat's week is measured once:
  run one dossier, read the weekly % on chatgpt.com/codex/settings/usage before
  and after, and set `week_credits` = the dossier's credits / (% used / 100).
  From then on every openai run gets a share like the other hosts.

Result, 2026-10-14 snapshot (`metrics/2026-10-14_budget-per-dossier.json`):

| | Runs | Per dossier (median) | Share of a week (median) | Dossiers / week | Tokens in / dossier | Avg request |
|---|---|---|---|---|---|---|
| opencode, GLM-5.3, all full runs Sept 17 → Oct 14 | 15 | 12.7k credits | Lite 127%, Pro 21.2%, **Max 9.1%** | Pro 4.7, **Max 11.0** | 140M | 139k |
| opencode with context-guard (W-092, W-104, unfinished) | 2 | 10.5k–12.7k | Pro 17.5–21.2%, **Max 7.5–9.1%** | Max 11–13 | 95–123M | **75–80k** |
| Claude Code, Opus 5.5 orchestrator + Sonnet 5.5 subagents | 15 | $89 API-equivalent | **Team Premium (Max 5x) ≤ 8.8%** | **≥ 11.4** | 281M | **328k** |

Reading: the GLM Max plan ($168/month) and the Claude seat ($125/month, Max 5x
tier) hold about the same number of dossiers a week, ~11. They get there
differently: the seat's week is worth ~2–3x more tokens (≥ ~3.5B against
~1.3–1.7B), but a Claude Code dossier carries ~4x the context per request
(328k against 75–80k with context-guard, since Opus 5.5 with the 1M window
only auto-compacts at ~967k) and so uses ~2–3x the tokens. The orchestrator is
89–98% of a Claude dossier's cost. Codex Pro ($200) publishes no token
allowance; measure it with `/status` before and after one dossier.

## Changes

Each entry: what changed, the evidence it answered, the hypothesis as a
measurable claim, how to verify, and the result.

### C-001 — Phase-boundary context reset (PR #86)

- **Change**: `opencode/plugins/phase-checkpoint.ts` — the orchestrator calls
  `phase_checkpoint` at each phase end; later requests drop every earlier step
  and keep the task plus the phase summaries.
- **Why**: baseline runs grew to 441k tokens and never compacted; steps past
  number 400 cost 39% of a week.
- **Hypothesis**: orchestrator average context −40 to −50%; credits per run −35
  to −50%.
- **Verify**: `runs.*.avg_ctx_k`, `runs.*.credits`, `runs.*.checkpoints`.
- **Result**: partly confirmed. Cuts work (326k → 36k at a cut). Average
  context −28%, credits per run −7%: context grows back inside long phases
  (Phase 4 and Phase 6 cost 47k of 106k), and steps per run rose 29%.
  Phases 0–1 were never checkpointed in 3 of 4 runs.

### C-002 — Split `work-on.md`, `payloads.md`, `formats.md` (PR #86)

- **Change**: the 118 KB command became a 17 KB core plus one file per phase;
  payloads and formats became one file per reader.
- **Why**: the fixed prompt (29k tokens) rode on every one of ~2,100 steps.
- **Hypothesis**: `work-on` first-step context below 40k.
- **Verify**: `agents.work-on.first_step_ctx_k`.
- **Result**: confirmed — 71.0k → 32.9k.

### C-003 — Subagent tool and skill diet; Twipe DevKit scoped; opencode-mem off (PR #86)

- **Change**: subagents deny envsitter, worktree, ctx (read-only agents) tools
  and all skills but `standards`; Twipe DevKit tools and skills only in the
  default agent; opencode-mem removed.
- **Why**: 27 unused tools and a 64-skill catalogue rode on every subagent step.
- **Hypothesis**: subagent first-step context below 30k; subagent credits per
  run −40%.
- **Verify**: `agents.<subagent>.first_step_ctx_k`, subagent credits per run.
- **Result**: confirmed — 41–48k → 12–26k; 8,706 → 3,616 credits per run (−58%).

### C-004 — DCP `compress` off (PR #86)

- **Change**: `opencode/dcp.jsonc` — `compress.permission: deny`.
- **Why**: 212 model-called compressions cost ~11k credits for an ~8k-token
  drop that grew back in 5–10 steps.
- **Hypothesis**: no `compress` calls; no rise in average context from it.
- **Verify**: no tool part named `compress` in the window (`tools`).
- **Result**: confirmed — no `compress` call after the cutoff.

### C-005 — Tool output cap 20 KB (PR #86)

- **Change**: `tool_output.max_bytes` 50 KB → 20 KB.
- **Why**: single test logs and case lists entered context at ~12k tokens.
- **Hypothesis**: fewer large outputs; no more than +10% read steps.
- **Verify**: `tools.read calls`, `bypass:sed/cat/head/tail reads` per run.
- **Result**: side effect larger than expected — paging reads per run +45%.
  The cap without a structural read tool turned one read into several steps.
  C-103 answers it.

### C-006 — Mechanical scripts (PR #86)

- **Change**: `dossier_edit`, `prepare_wave`, `compose_payloads`, `git_state`,
  `run_tests`, `wait_ci`, `run_gates`.
- **Why**: ~25% of orchestrator steps were deterministic rituals.
- **Hypothesis**: each script used; raw equivalents fall.
- **Verify**: `tools.script:*`, `tools.bypass:*`.
- **Result**: adopted (dossier_edit 220, run_tests 88, prepare_wave 70,
  compose_payloads 57, wait_ci 32 calls) but raw `limactl … cargo test` stayed at
  19 per run: `run_tests.py` could not run detached and printed a command that
  expanded `$HOME` in the wrong shell. C-102 and C-105 answer it.

### C-007 — Runaway guards (PR #86, #90)

- **Change**: subagent `steps` limits, `doom_loop: deny`, bounded context7 rule;
  Claude Code `maxTurns` and a repeat-guard hook.
- **Why**: two runaway sessions cost 9.7k credits.
- **Hypothesis**: no subagent session above its step limit.
- **Verify**: steps per subagent session (not yet in `token_report.py`; the
  per-agent max context is a proxy).
- **Result**: no runaway session in the after window (largest implementer
  context 177k, against 463k before).

### C-101 — Batched masking of old tool output and reasoning (this PR)

- **Change**: `opencode/plugins/context-guard.ts` — once a request passes
  `trigger_tokens` (100k), tool outputs older than the newest 10 steps and
  reasoning older than the newest 20 steps become short stubs in the outgoing
  request; the masked set only moves at the next trigger, so the provider
  cache holds between moves. Phase files, subagent returns and checkpoints are
  never masked. Config: `shared/context-guard.yaml`.
- **Why**: carried context after C-001 was 34.9% reasoning, 24.3% read output,
  14.8% bash output. A replay of the four runs (masking after 10 steps)
  estimated −33% carried context for tool outputs alone and −62% with
  reasoning (estimate; the fixed prompt is excluded).
- **Hypothesis**: orchestrator average context −35 to −50% and credits per
  step −30 to −45% against the after-#86 snapshot; steps per run rise by less
  than 10% (re-fetching a masked output costs a step).
- **Verify**: `runs.*.avg_ctx_k`, `runs.*.credits_per_step`, `runs.*.mask_moves`
  > 0, `carried.reasoning` and `carried.read output` lower, `runs.*.steps`.
- **Risk to watch**: reasoning masking may cost coherence (Z.ai asks for
  earlier thinking to be returned). If steps per run rise by more than 10% or
  a run repeats work, set `keep_reasoning_steps: 0` and compare again.
- **Result** (interim, from `ledger/metrics/2026-10-14_after-pr105-plugins-interim.json` (W-092 through Phase 7, W-104 still in Phase 5/6; window from the plugin link 2026-10-12T07:53:23Z), compared with `2026-10-12_after-pr105-no-plugins.json`): orchestrator average context 231.5k → 86k (−63%),
  max 362k → 138k, credits per step 45.8 → 18.5 (−60%) — beyond the hypothesis.
  Steps per run 777 (Sept 28: 904). But the guard moved the watermark 154 and
  89 times: once the unmaskable part passed the trigger, on every step, and ~35
  cache misses per run followed a move; the cache hit fell 97.6% → 95.1%. See
  C-108. Logged after-sizes of `~0k` were a counting bug (all masked chars, not
  the new ones), fixed with C-108.

### C-102 — Read guard (this PR)

- **Change**: `context-guard.ts` refuses, for `work-on`: a whole read of a
  dossier, a whole read of a file over 20 KB, a plain `cat` of such a file,
  and `cargo test` through `limactl` without `run_tests.py`. The refusal names
  the tool to use.
- **Why**: whole dossier reads continued against the written rule; raw VM test
  commands stayed at 19 per run.
- **Hypothesis**: `bypass:whole-file read > 20 KB`, `bypass:whole dossier read`
  and `bypass:raw limactl cargo test` near 0; refusals below 20 per run.
- **Verify**: `tools.bypass:*`, `plugin_events.context-guard:refused`.
- **Result** (interim, from `ledger/metrics/2026-10-14_after-pr105-plugins-interim.json` (W-092 through Phase 7, W-104 still in Phase 5/6; window from the plugin link 2026-10-12T07:53:23Z), compared with `2026-10-12_after-pr105-no-plugins.json`): 19 refusals in the two runs; 8 refused whole reads of
  `phase-4.md` (32.7 KB), the file the orchestrator is told to read whole, and
  4 refused commands that only named `limactl … cargo test` in an argument
  (`compose_payloads.py` with a TEST_COMMAND). Each cost a retry step. Fixed by
  C-110.

### C-103 — Code and document navigation tools (this PR)

- **Change**: `scripts/code_nav.py` plus `opencode/plugins/code-nav.ts` —
  `code_outline`, `code_item` (whole item, contract, doc or signature),
  `code_find`, `doc_section`, `code_replace` for Rust, Python and markdown.
- **Why**: Rust reads and `sed` paging were ~1.9M chars in four runs; grep
  lookup chains 10% of credits; `RULES.md` and `learned-rules.md` read whole.
- **Hypothesis**: paging reads per run −50%; `read output` share of carried
  context −30%; steps per run −10 to −20%.
- **Verify**: `tools.tool:code_*` > 0, `tools.bypass:sed/cat/head/tail reads`,
  `carried.read output`, `runs.*.steps`.
- **Result** (interim, from `ledger/metrics/2026-10-14_after-pr105-plugins-interim.json` (W-092 through Phase 7, W-104 still in Phase 5/6; window from the plugin link 2026-10-12T07:53:23Z), compared with `2026-10-12_after-pr105-no-plugins.json`): low adoption — 36 calls in two runs (`code_item` 20,
  `doc_section` 11, `code_find` 3, `code_outline` 2) against ~180 shell file
  reads (`sed -n`/`cat`/`head` on a file) and ~540 `grep`/`rg` calls. Not
  changed yet; the step count, not the read size, is now the cost driver.

### C-104 — Checkpoints inside long phases (this PR)

- **Change**: `references/work-on/phase-4.md` and `phase-6.md` — a checkpoint
  after each wave and each arbitration round, when the build log holds the
  round's outcome.
- **Why**: Phases 4 and 6 grew back to 300–450k tokens over 170–340 steps.
- **Hypothesis**: more than 10 checkpoints per run; peak context −30%.
- **Verify**: `runs.*.checkpoints`, `runs.*.max_ctx_k`.
- **Result** (interim, from `ledger/metrics/2026-10-14_after-pr105-plugins-interim.json` (W-092 through Phase 7, W-104 still in Phase 5/6; window from the plugin link 2026-10-12T07:53:23Z), compared with `2026-10-12_after-pr105-no-plugins.json`): 8 and 7 checkpoints (hypothesis: more than 10); peak
  context −62%. Phases without a named round grew long: W-092's Phase 6 ran 224
  steps, W-104 is 281 steps past its last checkpoint. See C-109.

### C-105 — Mechanical batch (this PR)

- **Change**: `run_tests.py --detach/--wait/--digest/--repeat/--test` and the
  `$HOME` fix; `wait_ci.py --branch/--idle-first/--job-log/--rerun-failed`;
  `gate_commit.py`; `verify_return.py`; `prepare_wave.py --lint-only/--wait-slot`
  and payload hashes; `compose_payloads.py` duplicate-CRITERIA fix,
  `--refresh-contract`, `--failures-from`, `--excerpt`; `dossier_edit.py
  remove/set list/replace-section`.
- **Why**: the deterministic-work inventory of the four runs: return checks
  5.8k credits, hand-run admission and lint 7.2k, raw CI log fetches 3k,
  hand-run VM tests 3.6k (estimates from the inventory).
- **Hypothesis**: steps per run −10%; `script:gate_commit`,
  `script:verify_return` used; raw `gh run`/`spawn_admission` calls fall.
- **Verify**: `tools.script:*`, `runs.*.steps`.
- **Result**: —

### C-106 — Spawn by payload file (this PR)

- **Change**: under opencode the orchestrator spawns with `PAYLOAD_FILE: <path>`
  and the agent reads its linted payload itself, instead of retyping it.
- **Why**: 1.77M chars of spawn prompts were retyped as output tokens (×24
  cost) and then carried; task input was 4.4% of carried context.
- **Hypothesis**: `carried.task input` below 1.5%.
- **Verify**: `carried.task input`.
- **Result**: —

### C-107 — Flash `scribe` and `code-scout` subagents (this PR)

- **Change**: `sub-agents/scribe.md` (dossier and document prose edits from an
  instruction; never tests, docstrings or code) and `sub-agents/code-scout.md`
  (read-only lookups returning `path:line` rows), both on glm-5.3-flash.
- **Why**: lookup chains cost 10% of credits; dossier prose edits ran on the
  orchestrator's model and context.
- **Hypothesis**: orchestrator `bash grep/rg` per run −40%; scribe and scout
  credits below 10% of the orchestrator credits they replace.
- **Verify**: `tools.bash grep/rg`, `agents.scribe`, `agents.code-scout`.
- **Result**: —

### C-108 — Batched mask moves, old inputs masked, a lower trigger

- **Change**: `context-guard.ts` — a move must free `min_gain_tokens` (4k) and
  the next move waits until the request has regrown `regrow_tokens` (10k) past
  the size the last move (or a check that found too little) left; a check that
  finds nothing worth freeing logs `floor`. Past the watermark the long inputs
  of `bash`, `task`, `write` and `edit` keep their first 300 chars. The trigger
  drops from 100k to 70k. The mask log line now counts only what a move adds.
- **Why**: C-101's trigger rule moved the watermark on every step once the part
  it cannot mask (old call inputs, subagent returns, phase files, the newest
  steps, the system prompt) passed 100k — 154 moves in W-104. In W-104's open
  segment the masked region still held ~34k tokens of bash inputs, 14k of task
  prompts and 7.5k of write content.
- **How it was tuned**: `opencode/plugins/test/replay-guard.ts` replays a recorded
  session through context-guard with its checkpoint cuts, feeding back the
  simulated request size. The old plugin replayed to 160 moves on W-104 (154
  recorded), so the replay is faithful on cadence. Cost model: request size ×
  cache-read rate + re-billed tokens at the fresh-input premium (glm-5.3).

  | W-104 (838 steps) | moves | breaks >20k | re-billed | avg request | ~credits |
  |---|---|---|---|---|---|
  | old (C-101) | 130 | 17 | 546k | 83k | 12.1k |
  | new, inputs not masked | 47 | 26 | 744k | 80k | 11.8k |
  | **new (70k / 10k / 4k)** | 48 | 23 | 646k | 73k | **10.7k** |

  W-092: 10.3k → 9.3k. A 100k trigger with a 30k regrow made fewer moves but
  carried more (14.2k on W-104): batching alone does not pay; masking inputs
  and an earlier trigger do.
- **Hypothesis**: orchestrator credits per run −8 to −12% at equal steps;
  average context 86k → 70–75k; mask moves per run under 60; cache hit back
  above 96%.
- **Verify**: `runs.*.avg_ctx_k`, `runs.*.mask_moves`, `runs.*.cache_hit_pct`,
  `runs.*.uncached_credits`, `plugin_events.context-guard:floor`.
- **Result**: —

### C-109 — Stage checkpoints and a reminder after 80 calls

- **Change**: `phase_checkpoint` closes a phase or a stage inside one (a wave,
  a test or review round, an investigation) once its outcome is in the build
  log, named `Phase <N> — <stage>`; the tool text no longer forbids it "to save
  space". After 80 tool calls without a checkpoint (and every 80 after) a
  `work-on` tool result carries a reminder (`OPENCODE_PHASE_CHECKPOINT_NUDGE_CALLS`).
  `phase-7.md` gains a checkpoint per review round; the work-on core states the
  stage rule. After a stage cut the summary says to re-read only the section of
  the phase file it needs.
- **Why**: masking cannot remove what the orchestrator must keep; only a cut
  does. The runs went 224 and 281 steps without one, and the tool's own text
  ("never to save space") kept the orchestrator from cutting.
- **Hypothesis**: 12 or more checkpoints per run; no stretch over 120 steps
  without one; max context under 110k.
- **Verify**: `runs.*.checkpoints`, `runs.*.max_ctx_k`, `plugin_events.phase-checkpoint:nudge`.
- **Result**: —

### C-110 — Read guard: phase files allowed, `limactl` only as the command run

- **Change**: the read guard never refuses a file in `protect_paths` (the phase
  files and the work-on core). The VM-test rule matches `limactl shell` only at
  the start of a command or after a separator, `then`, `do`, `exec` or `time`.
- **Why**: 12 of the 19 recorded refusals were wrong (C-102 result), each a
  wasted step and a chunked re-read.
- **Hypothesis**: no refusal of a phase file or of a command that only names
  `limactl`; fewer reads of `phase-4.md` per run (16 in W-104).
- **Verify**: `plugin_events.context-guard:refused`, the refused lines in
  `context-guard.log`.
- **Result**: —

### C-111 — The report separates file reads from output trims, and prices cache misses

- **Change**: `token_report.py` counts `bypass:sed/cat/head/tail file reads` (the
  command reads a file) apart from `output trims (| head/tail)`, and adds
  `uncached_credits` and `cache_hit_pct` per run (and to `--compare`; older
  snapshots show `n/a`).
- **Why**: the old count (914) mixed 742 output trims with 173 real file reads,
  and cache breaks had no number of their own.
- **Result**: n/a (measurement).

### C-112 — Claude Code: the read guard, as a PreToolUse hook

- **Change**: `shared/read-guard.ts` is the one read guard (C-102, C-110 rules and
  messages unchanged), and `shared/claude/pre-tool-use.ts` runs it for `Read` and
  `Bash` in the main session of a `/work-on` run (no `agent_id`; detected once per
  session from the transcript head, cached under
  `~/.local/share/agentic-software-development/claude/<session>.json`). A refusal is
  the documented PreToolUse deny with the reason. Config: `shared/context-guard.yaml`,
  the same file opencode reads. Each refusal is a `refused` line in `claude-hooks.log`.
- **Why**: the Claude orchestrator averages 328k tokens per request against 75-80k on
  opencode, and whole reads of dossiers and large files stay in its context until
  compaction. Only opencode refused them.
- **Hypothesis**: no whole read of a dossier or of a file over 20 KB in a Claude run;
  with C-113 to C-115, the Claude median `avg_request_k` goes 328k → ≤150k and the
  median share of the seat's week per dossier goes 8.8% → ≤5%.
- **Verify**: `python3 scripts/budget_report.py` (`avg_request_k`, share of the seat's
  week per dossier, Claude runs); `grep -c ' refused ' claude-hooks.log`.
- **Result**: —

### C-113 — Claude Code: checkpoints are recorded, and restored after compaction

- **Change**: `phase_checkpoint` is an MCP tool of the plugin
  (`mcp__plugin_agentic-software-development_nav__phase_checkpoint`, served by
  `shared/claude/mcp.ts`). Claude Code cannot be cut, so the call records: it is the
  tool call in the transcript. `shared/claude/session-start.ts` (SessionStart,
  matcher `compact`) reads every call back from the transcript, streaming, and injects
  the original task and the checkpoint summaries (`shared/checkpoint.ts`, the text
  opencode injects after a cut). `shared/claude/post-tool-use.ts` counts the
  orchestrator's tool calls since its last checkpoint and adds the reminder every 80
  (`PHASE_CHECKPOINT_NUDGE_CALLS`; 0 = off). `work-on.md` no longer tells Claude Code to
  skip the call.
- **Why**: compaction was the only thing that shrank the Claude orchestrator's context,
  it fires mid-stage, and its summary kept what the model chose to keep. A checkpoint
  made at a stage boundary is the hand-off that compaction then preserves verbatim.
- **Hypothesis**: 12 or more `phase_checkpoint` calls per Claude run; every compaction
  after the first checkpoint is followed by a `restored` line; Claude median
  `avg_request_k` ≤150k (with C-112, C-114, C-115).
- **Verify**: `claude-hooks.log` counts of `recorded`, `nudge` and `restored`;
  `python3 scripts/budget_report.py`.
- **Result**: —

### C-114 — Claude Code: the code tools

- **Change**: `code_outline`, `code_item`, `code_find`, `doc_section` and
  `code_replace` are served to Claude Code by the same MCP server, from the same
  definitions as opencode's (`shared/tools.ts`). `code-scout` is granted the four
  read-only ones.
- **Why**: the Claude orchestrator had to page large files with `sed -n`, whole reads
  and grep chains, which the work-on core already told it not to; the tools did not
  exist for it.
- **Hypothesis**: fewer whole-file reads and `sed`/`cat` file reads per Claude run;
  Claude median `avg_request_k` ≤150k (with C-112, C-113, C-115).
- **Verify**: `python3 scripts/token_report.py` tool counts for `code_*` in Claude
  sessions (names carry the `mcp__plugin_agentic-software-development_nav__` prefix);
  `python3 scripts/budget_report.py`.
- **Result**: —

### C-115 — Claude Code: `autoCompactWindow` 200000 in the dossier repo

- **Change**: the repo that runs dossiers sets `autoCompactWindow: 200000` in its
  project settings (added by hand, not by this plugin). Claude Code has no hook that
  rewrites history, so masking (C-101) is not mirrored; this caps what the orchestrator
  carries instead, and C-113 makes each compaction lossless for the checkpoints.
- **Why**: the Claude orchestrator's context grew to 328k on average per request before
  the host compacted.
- **Hypothesis**: the Claude median `avg_request_k` goes 328k → ≤150k, and the median
  share of the seat's week per dossier goes 8.8% → ≤5%, together with C-112 to C-114.
- **Verify**: `python3 scripts/budget_report.py` (Claude median `avg_request_k`, median
  share of the seat's week per dossier); the number of `restored` lines in
  `claude-hooks.log` against compactions.
- **Result**: —

### C-116 — Claude Code: Phase 4 wave as one workflow call

- **Change**: `workflows/phase4-wave.js`, run once per wave through the `Workflow` tool
  (`agentic-software-development:phase4-wave`). The orchestrator still composes and lints
  every payload and admits the wave; the workflow spawns each pasted payload as its plugin
  agent, runs `verify_return.py --print-line` per return through a `haiku` low-effort
  agent, and returns `{label, verdict, flags, returned_line, report_excerpt, report_path}`
  per agent. `verify_return.py` gained `--print-line`; `work-on.md` and `phase-4.md` carry
  the rule, marked "Under Claude Code".
- **Why**: each spawn and each `verify_return.py` call was an orchestrator step that
  re-read its whole context, and every full report then sat in that context until
  compaction. The orchestrator is 89–98% of a Claude dossier's cost.
- **Hypothesis**: orchestrator requests during a Phase 4 wave fall from about three per
  agent (spawn, verify, log) to about five per wave; Claude median `avg_request_k` falls
  by at least 40k against the pre-1.9.0 dossiers (with C-117 to C-119); median share of
  the seat's week per dossier falls by at least a quarter.
- **Verify**: `python3 scripts/budget_report.py` (Claude `avg_request_k`, share per
  dossier); orchestrator request count between the Phase 3 and Phase 4 checkpoints in a
  Claude session transcript, before and after; the number of `WORKFLOW: phase4-wave`
  build-log lines.
- **Result**: —

### C-117 — Claude Code: Phase 7 review lenses as one workflow call

- **Change**: `workflows/phase7-review.js` (`agentic-software-development:phase7-review`).
  The three code lenses run concurrently through `reviewer` with a schema; each returns
  `{verdict, crs[{id, ledger_id, severity, location, claim}], answers, notes}` and a cheap
  agent keeps the verbatim document under `reportDir`. The orchestrator writes the ledger
  from the compact result and reads a document only to compose the fix payload.
- **Why**: three full reviewer reports landed in the orchestrator's context and were
  re-read on every step of the review and fix rounds.
- **Hypothesis**: orchestrator requests in Phase 7 round 1 fall to about four (call,
  ledger, fix payload, fix spawn) from about ten; Claude median `avg_request_k` falls
  with C-116; no CR is lost (ledger line count equals the CR headings in the kept
  documents).
- **Verify**: `budget_report.py` as above; request count between the Phase 6 and Phase 7
  checkpoints; `WORKFLOW: phase7-review` lines against ledger lines in the dossier.
- **Result**: —

### C-118 — Claude Code: resume with `SendMessage` instead of re-spawn

- **Change**: `phase-4.md` ("Under Claude Code, resume instead of re-spawn") with pointers
  in phase 5, 6 and 7: a correction, `DELIVERY_CHANGE`, `GAP:` fix, coverage gap or fix
  round goes back to the original agent's ID carrying only the correction; a full payload
  only when the ID is unknown or the contract changed. IDs are written into the `SPAWNED:`
  and `RETURNED` build-log lines, which the compaction hook restores.
- **Why**: a re-spawn repeats the whole payload as orchestrator output and starts the
  agent's prompt cache cold; a resume keeps both.
- **Hypothesis**: orchestrator output tokens per correction round fall from the full
  payload (several thousand) to the correction (under 500); the share of correction
  rounds served by resume is at least half where an ID is known.
- **Verify**: count of `SendMessage` against `Agent` calls after the first wave in Claude
  transcripts; `budget_report.py` Claude cost per dossier; `SPAWNED:` lines carrying an
  agent ID.
- **Result**: —

### C-119 — Claude Code: compaction mid-wave restores the in-flight state

- **Change**: `shared/claude/session-start.ts` also restores every `Agent`/`Task` spawn
  and `Workflow` launch since the last `phase_checkpoint` (label, agent or run ID, result
  arrived or not) and the last 40 lines of the dossier's `## Build log`, at most 6k
  characters, fail open (`shared/claude/common.ts`: `readInFlight`, `buildLogTail`).
- **Why**: a compaction inside a wave kept the summaries of finished stages and lost the
  spawns in flight, so the orchestrator re-spawned work that was still running or
  re-read the dossier to find out where it was.
- **Hypothesis**: no re-spawn of an agent whose result had not arrived follows a
  compaction; steps between a `restored` line and the next ruling fall by at least two.
- **Verify**: `claude-hooks.log` `restored` lines (they now state the number in flight);
  `Agent` calls in the ten requests after a compaction that name a label listed as in
  flight; `budget_report.py`.
- **Result**: —

### C-130 — Tool diet: plugin and MCP tools no pipeline agent calls are denied globally

- **Change**: `opencode/opencode.jsonc` `permission` denies `envsitter_*`,
  `EnterWorktree`, `ExitWorktree` and context-mode's seven tools nobody calls
  (`ctx_index`, `ctx_fetch_and_index`, `ctx_stats`, `ctx_doctor`, `ctx_upgrade`,
  `ctx_purge`, `ctx_insight`); `agent.build` (the one
  built-in agent this config leaves enabled) re-allows them. Context7 (~1k) stays allowed: the rule is to check a third-party library's
  current docs before using it. `ctx_execute`,
  `ctx_batch_execute`, `ctx_execute_file` and `ctx_search` stay: in 2026-10-01..14 the
  orchestrator, the implementers and the integration author called them ~700 times.
- **Why**: opencode drops a tool from the request when its permission is a blanket
  `deny`, so a schema is paid on every request otherwise. Offline measure
  (`GET /experimental/tool`, 3.6 characters per token): context-mode's 11 tools ~7.5k tokens
  (the four kept ~4.6k), envsitter's 15 ~1.4k, the worktree pair ~0.4k. The Twipe DevKit server (~60 tools) was already denied
  for these agents (C-003); it could not be listed offline.
- **Hypothesis**: first-step context of `implementer` 24.4k → ≤17k, of
  `integration-test-author` 19.5k → ≤16k; `work-on` and `dossier` by the same ~4.8k
  (with C-131: 36.7k → ≤26k).
- **Verify**: `agents.<agent>.first_step_ctx_k`; `opencode debug agent <name>` lists the
  tools as disabled.
- **Not done**: denying all of `ctx_*` for `work-on` and the implementers (another ~4.6k a
  request). The global `AGENTS.md` tells every agent to route through it, and opencode has
  no per-agent instructions, so that is a behaviour experiment: run one dossier with it and
  compare steps and credits before adopting it.
- **Result**: —

### C-131 — `work-on` and `dossier` load only the skills they call

- **Change**: `agent.work-on` and `agent.dossier` in `opencode.jsonc` open their `skill` map
  with `"*": deny`, then allow `time-logging` (and `resolving-merge-conflicts` for `work-on`).
  `work-on` also denies `webfetch`, `websearch` and `todowrite`.
- **Why**: the skill tool lists every allowed skill's name and description: 28 skills ~5k
  tokens on each request. The store shows `work-on` calling `time-logging` 5 times and
  `resolving-merge-conflicts` once, `dossier` `time-logging` 3 times; no pipeline agent
  called `webfetch` or `websearch`.
- **Hypothesis**: `work-on` and `dossier` first-step context −5k on top of C-130
  (36.7k → ≤26k).
- **Verify**: `agents.work-on.first_step_ctx_k` and `agents.dossier.first_step_ctx_k`.
- **Result**: —

### C-132 — Sub-agent diet: no question, todo, skill, task or web tools

- **Change**: every `sub-agents/*.md` denies `question`, `todowrite` and `skill` (the old
  `skill: standards: allow` named a skill that is called `engineering-standards`, so it
  allowed nothing); the implementer also denies `task`, `webfetch` and `websearch`;
  `reviewer`, `contract-reviewer` and `blast-radius-scout`, which are read-only, deny
  `code_replace`.
- **Why**: the `task` schema lists every agent (~2.1k tokens) and the implementer never spawns
  one; sub-agents called `todowrite` 100 times, each an extra request that re-sends the context.
- **Hypothesis**: first-step context −2.3k for every sub-agent (implementer −4k more for
  `task`/web); steps per implementer run −3%.
- **Verify**: `agents.<sub-agent>.first_step_ctx_k` and `.steps`; `tools.tool:todowrite` = 0
  for sub-agents.
- **Result**: —

### C-133 — A tool-diet check in `check_permission_maps.py`

- **Change**: `scripts/check_permission_maps.py` (item 7 of its header, `tool_diet_findings`,
  `diet_scan`) reads `opencode.jsonc`'s global `permission`, each agent's frontmatter and
  `agent.<name>.permission`, and fails when a pipeline agent no longer denies a tool in
  `PIPELINE_DENIES` (plus `SUBAGENT_DENIES`, `ORCHESTRATOR_DENIES`), or when
  `work-on` or `dossier` has a skill map that does not open with `"*": deny`. Seven new
  `--selftest` cases.
- **Why**: a dropped deny shows up as ~10k more tokens per request, and only in a run.
- **Hypothesis**: none about spend; it keeps C-130 to C-132 from regressing.
- **Verify**: `python3 scripts/check_permission_maps.py` and `--selftest` pass.
- **Result**: —

### C-134 — Starter evals for the Claude plugin

- **Change**: `evals/` — three `claude plugin eval` cases on haiku, two runs each, free graders
  only (regex, tool_used): `work-on-refuses-unready`, `spawn-guard-refuses-pointer`,
  `work-on-checkpoints-phase-boundary` (the last mocks the `nav` MCP server's
  `phase_checkpoint`).
- **Why**: these promises hold only in prompts and a hook; a rewrite can drop one without any
  test failing.
- **Hypothesis**: none about spend; a run costs a few cents and scores 1.0 with the plugin and
  lower without it.
- **Verify**: `claude plugin eval . --scaffold --trust-plugin --max-cost-usd 1`.
- **Result**: not run yet.

### C-135 — One coverage-complete verdict; targeted flake investigation

- **Change**: Phase 2 chooses CI or local execution by actual required
  coverage and records a separate full-suite command. Phase 6 records the
  tested commit, baseline, full log and skipped coverage, removes mandatory
  whole-suite repetitions and retains targeted flake investigation. Phases 7
  and 9 reuse valid evidence and verify fixes against their identified risk.
- **Why**: partial CI cannot replace a required service and host suite, and
  repeating the whole suite unconditionally consumes time without a specific
  risk to investigate. The owner approved this policy on 2026-10-16.
- **Hypothesis**: fewer duplicate suite runs per integrated candidate; no
  measured speedup claimed.
- **Verify**: generated plugin freshness, documentation references and pipeline
  validator self-tests pass; inspect the next run for complete local evidence
  and absence of unconditional whole-suite repetitions.
- **Result**: pending workflow use; no production run measured yet.

### C-136 — Gate receipts, one logged test run per implementer, worktree seed hook, the 18-issue sweep (1.18.0–1.19.0)

- **Change**: PR #201 (1.18.0, merged 2026-11-02T10:05+01:00): `run_gates.py`
  reuses a green run on the same tree through a receipt, so Phase 6 no longer
  re-runs gates Phase 2 or the fix round already passed; `compose_payloads.py`
  routes implementer test commands through `run_tests.py --log`, so a suite runs
  once per change and the output is grepped, not re-run; Phase 4 runs the
  target's `.worktree-setup.sh` (config-harness W-123 D6 seeds `target/` by
  clone). PR #205 (1.19.0, merged 2026-11-02T10:22+01:00): 18 graduation
  issues; the cost-relevant ones remove re-spawns (#184 import line, #193 full
  hashes, #194/#200 composer fixes, #198 unit CORRECTION field).
- **Why**: the 2026-11-02 transcript analysis counted 297 test commands over
  the 1.17.0 runs, 120 by implementers; 26% of implementer runs and 13% of
  orchestrator runs repeated the same suite with no edit between, and the
  fix-mode gates ran twice.
- **Hypothesis**: fewer test and gate commands per dossier (target: no
  same-tree repeats), fewer refused or repeated spawns, and a lower Claude
  share of the week per dossier than the checkpoint below.
- **Checkpoint (before)**: `ledger/metrics/2026-11-02_checkpoint-before-1.19.0.json`,
  window 2026-10-29T00:00+01:00 → 2026-11-02T10:22:32+01:00 (plugin 1.17.0),
  seat week $1,024 API-equivalent.
  - Claude Code: 5 runs (3 full); median $113.37 per dossier, 11.1% of the
    seat's week (~9 dossiers/week), 298.6 Mtok in, average request 247k,
    orchestrator 97–99% of cost; quality medians: returns 20.5, corrections 9,
    change requests 7.5, workflow runs 9.5.
  - opencode (GLM): 3 runs; median 15,168 credits, Pro 25.3%, Max 10.8% of a
    week, average request 98k.
- **Verify**: after the next full Claude runs on 1.19.0:

  ```bash
  python3 scripts/budget_report.py --since 2026-11-02T10:22:32+01:00 \
    --json ledger/metrics/<date>_after-1.19.0.json \
    --compare ledger/metrics/2026-11-02_checkpoint-before-1.19.0.json
  ```

  and count `REUSED … gates` lines and same-suite repeats in the transcripts.
- **Result**: pending.

### C-137 — Claude Code: correction, fix and drafting rounds as one workflow call; change requests routed by script (1.20.0)

- **Change**: `compose_payloads.py --crs` routes each kept change request to the
  work package owning its `Location`, writes one linted `MODE: fix` payload per
  package and the `phase4-wave` args; only `UNROUTED` lines need a ruling.
  `phase4-wave` now also runs Phase 5/6 correction rounds of two or more agents
  and the Phase 8 ADR drafts (`verify_return.py --uncommitted`), and runs
  implementers sharing a worktree one after another.
- **Why**: each resume, spawn and verify was an orchestrator turn re-reading its
  whole context; the C-136 checkpoint has change requests at 7.5 and corrections
  at 9 per dossier, each handled one agent at a time.
- **Hypothesis**: fewer orchestrator requests per dossier in Phases 5–8; lower
  Claude share of the seat's week than C-136, with C-136's changes.
- **Verify**: the C-136 command; count `WORKFLOW:` lines per phase in the build logs.
- **Result**: pending.

### C-138 — The runner, owner questions and the dashboard (1.21.0–1.23.0): checkpoint before the first runner builds

- **Change**: PRs #211–#213, merged 2026-11-03T11:00:41+01:00.
  - `run_dossier.py` (`work-on W-…`) runs `/work-on` headless, one
    `claude -p` process per stage. This is the hard cut between phases:
    each stage starts with only the checkpoints as hand-off.
  - Owner questions are asked without blocking. The runner, not the model,
    waits on the answer.
  - The PostToolUse and SubagentStop hooks post progress at no token cost.
  - The dashboard and the per-repo Slack channels.
  - `autoCompactWindow: 200000` is now global (`~/.claude/settings.json`,
    2026-11-02), not only config-harness.
  - C-137's workflow batches for Phases 5–8 and the change-request routing
    (1.20.0) land in the same window.
- **Why**: the C-136 checkpoint put the Claude orchestrator at 97–99% of a
  dossier's cost with an average request of 247k. Every orchestrator turn
  re-reads its whole context, and a run carried every earlier stage until
  compaction.
- **Hypothesis**:
  - Under the runner, the average request is ≤100k and falls back at every
    stage start.
  - The Claude share of the seat's week per dossier is below C-136's 11.1%.
  - Waiting on the owner costs no requests.
  - Quality is no worse: defects and arbitrations at or below the medians
    below, and change requests no higher.
- **Checkpoint (before)**: `ledger/metrics/2026-11-03_checkpoint-before-runner.json`.
  - Window: 2026-11-02T10:22:32+01:00 to the merge. It holds one full run,
    W-005: plugins 1.12.0, 1.16.0, 1.17.0 and 1.20.0 mixed; $69.03, 6.0% of
    the seat's week, average request 99k, 1,224 requests; quality returns
    26, corrections 5, change requests 10, arbitrations 1, defects 0.
  - Seat week: $1,157.
  - Compare it with C-136 (`2026-11-02_checkpoint-before-1.19.0.json`):
    median $113, 11.1%, average request 247k.
- **Verify**: after the first full runs on 1.23.0:

  ```bash
  python3 scripts/budget_report.py --since 2026-11-03T11:00:41+01:00 \
    --json ledger/metrics/<date>_after-runner.json \
    --compare ledger/metrics/2026-11-03_checkpoint-before-runner.json
  ```

  Then:
  - Tell runner runs from interactive ones by `~/.agentic/runs/*.runner.json`:
    a dossier key with a runner state ran under the runner.
  - Count the stages per run in `<key>.checkpoints.json`.
  - Count the owner questions per run in `~/.agentic/questions/<key>.Q*.jsonl`.
  - Check the time a run spent `waiting` in `<key>.jsonl`, which should cost
    no requests.
- **Result**: pending.

### C-139 — Digests for log output with no known format; tag counts of a checklist

- **Change**: `run_gates.py` and `run_tests.py` clean a log before they print
  its digest (colour codes stripped, blank lines dropped, a run of identical
  lines collapsed to one with `(xN)`), and `run_gates.py` prints `log: <path>`.
  For output with no recognised test format, `run_tests.py` prints the first
  lines that match an error pattern, and the last lines only when none match.
  `build_records.py` prints the tag counts of a checklist
  (`N line(s): a [IT], b [UT], c untagged`).
- **Why**: on one host (December 2026, 12,105 `/work-on` orchestrator
  requests), 2,041 turns asked a recurring question about pipeline state, a
  log or the dossier with `grep`, `tail` and `wc`: $97 at list prices. The
  digests existed for the known formats; these are the gaps.
- **Hypothesis**: fewer shell reads of a log after a red gate or suite. The
  gain is small: the pool is a long tail of different questions.
- **Verify**: `bookkeeping_requests.py` before and after; count the shell
  reads that follow a `run_gates.py` or `run_tests.py` call.
- **Result**: pending.

### C-140 — `compose_payloads.py`: usage on a bad call, a short `--help`, one line for each payload

- **Change**: a call with a missing or unknown argument prints the usage of
  its mode; `--help` fits one screen; each written payload prints
  `wrote <path> kind=<kind> fill: …`. The phase documents name the exact call.
- **Why**: 97 turns in the C-139 window ran `compose_payloads.py --help` and
  paid for the whole help text each time; 394 turns composed and sealed
  payloads.
- **Hypothesis**: the `--help` turns of this script go to near 0.
- **Verify**: count the Bash calls that hold `compose_payloads.py --help` in
  each `/work-on` session.
- **Result**: pending.

### C-141 — Proof uploads in one batch

- **Change**: `proof_run.py put-uploads --manifest <file>` sends every
  prepared upload in one call. The proof phase and `tracker.py` say: all
  prepare calls in one message, one `put-uploads` call, all create calls in
  one message.
- **Why**: 202 turns in the C-139 window uploaded proof files one at a time,
  three turns for each file (prepare, `curl`, create).
- **Hypothesis**: about 3 turns per dossier for the proof upload, for any
  number of files.
- **Verify**: count the upload turns per dossier
  (`prepare_attachment_upload`, `curl -X PUT`, `put-uploads`).
- **Result**: pending.

### C-142 — Independent calls in one message; repository questions to `code-scout`

- **Change**: the runner's appended rules, `/work-on` and `/plan` say: calls
  that do not depend on each other go in one message; commands that must run
  in order go in one Bash call joined with `&&`; a repository question that
  needs more than two reads goes to the `code-scout` agent.
- **Why**: each message sends the whole context again. In the C-139 window
  6.4% of 17,577 orchestrator responses held more than one tool call; 3,122
  read turns followed a read turn ($151, plus $55 in `/plan`); `code-scout`
  ran 7 times against 4,856 shell reads.
- **Hypothesis**: the share of orchestrator responses with more than one tool
  call rises, and the read turns that follow a read turn fall.
- **Verify**: `measure_orchestrator_phases.py` for the requests per dossier;
  the share of responses with more than one `tool_use` block.
- **Result**: pending.

### C-143 — A model for single phases (off by default); a measure for the model experiment

- **Change**: `run_dossier.py --phase-models work-on:4=<model>,…` (or
  `ASD_RUNNER_PHASE_MODELS`) gives the sessions of the named phases another
  model; every other phase keeps the run's model. It is off by default, a
  resumed session keeps its model, and a forbidden model is refused.
  `ledger/optimisations/scripts/phase_model_cost.py` prints, for each dossier,
  the cost at list prices by phase, role and model, and the build-log lines
  that show rework.
- **Why**: most orchestrator requests are mechanical (the classifier of
  `bookkeeping_requests.py`: 29% only run pipeline scripts, 64% are other
  mechanical calls, 2.4% carry a decision text or an edit), and each one pays
  the price of the model that makes the decisions. Baseline on one host,
  `/work-on`, 68 dossiers, 2026-12-08 to 2026-12-18: $3,730 at list prices,
  of which the orchestrator $2,436 (65%) and the sub-agents $1,294.
  Orchestrator dollars by phase: 0 and 1 $48, 2 $170, 3 $131, 4 $501, 5 $187,
  6 $662, 7 $383, 8 $107, 9 $196, no checkpoint $53.
- **Hypothesis**: a model at half the price saves at most half of a phase's
  orchestrator cost: Phases 4 and 9 at most $348 (9% of the total), every
  phase at most $1,218 (33%). The saving is real only when rework does not
  rise: one more correction round costs sub-agent waves and orchestrator
  turns. The earlier ruling that Phases 3, 5, 6 and 8 need the large model is
  a prior, not a measurement.
- **Verify**: three arms, at least three dossiers of similar size in each
  (the `SIZE: built` line gives the size). Arm A: every phase on the default
  model. Arm B: `work-on:4` and `work-on:9` on the smaller model. Arm C:
  `ASD_RUNNER_MODEL` set to the smaller model. For each arm run
  `phase_model_cost.py --dossier <ID> --root <repo>` and compare: dollars per
  dossier and per 1,000 production lines; the ARBITRATION, FIX, QUESTION and
  red-run counts; the findings the Phase 7 review kept; the owner's findings
  on the pull request. Arm B or C replaces arm A when its cost is lower and
  no quality count is worse. A fourth arm, with a referee for the rulings, is
  C-145.
- **Result**: pending; no arm has run.

### C-144 — One model policy; a guard for sessions the runner did not start

- **Change**: `scripts/model_policy.py` is the one place that names the
  default model and the forbidden one; the runner and the spawn guard read
  it. `scripts/hooks/model_guard.py` (PreToolUse) denies the pipeline's own
  calls (its scripts, its agents, the start of a command) in a `/plan`,
  `/work-on`, `/fix-deferred` or `/stub` session whose newest reply came from
  the forbidden model. Every other call and session passes; the guard fails
  open; `ASD_MODEL_GUARD=0` turns it off.
- **Why**: the runner pins the model of the sessions it starts, and the spawn
  guard covers the sub-agents. A session that another client starts runs on
  that client's model. On Fable each token costs twice the default model's
  price (input $8 against $4, output $40 against $20 per million).
- **Hypothesis**: no pipeline request on the forbidden model. In the newest
  400 transcripts of one host, none of the 357 pipeline sessions ran on it;
  the guard keeps it so.
- **Verify**: `phase_model_cost.py --since <date>` shows no row with the
  forbidden model.
- **Result**: pending.

### C-145 — A referee on the default model for the rulings of a session on another model

- **Change**: `sub-agents/referee.md` (the default model as an exact id,
  read-only) takes ruling questions and returns one `VERDICT <n>:` line for
  each, from the evidence it reads itself. `scripts/hooks/referee_guard.py`
  (PreToolUse) refuses a build-log write that carries a ruling line, in a
  pipeline session whose newest reply came from a model other than the
  default one, until the session's referee spawns returned as many verdicts
  as the session wrote ruling lines. A session on the default model is never
  touched. The guard fails open; `ASD_REFEREE=0` turns it off. The guard
  counts; it does not compare the text of a ruling with its verdict, and it
  does not see a decision that the driver never writes as a ruling line.
  `ledger/optimisations/scripts/rulings_by_phase.py` counts the ruling lines
  by phase with the guard's own reader.
- **Why**: C-143 gives single phases a smaller model. That saves little,
  because the rulings are in the phases that cost the most. On the C-143
  baseline the orchestrator wrote 1,521 ruling lines in 765 writes, in 60 of
  the 68 dossiers: Phase 6 40%, Phase 4 27%, Phase 7 12%, Phase 3 8%,
  Phase 5 5%. Phases 3 to 7 hold 92% of the ruling lines and 76% of the
  orchestrator dollars ($1,863 of $2,436). With the default model in Phases 3
  to 7 only, the saving is at most $287 (8% of the total). With the default
  model in Phases 4, 6 and 7 only, it is at most $445 (12%), and 21% of the
  ruling lines move to the smaller model.
- **Hypothesis**: a smaller model drives every phase and the referee rules.
  The orchestrator costs at most $1,218 less (C-143). The referee adds 765
  spawns when the rulings of one write go in one spawn, and 1,521 when each
  ruling goes alone. At about $0.20 for each spawn that is $150 to $300, plus
  one exchange of the driver for each spawn ($40 to $80). The net saving is
  $830 to $1,020, 22% to 27% of the total, when the smaller model needs no
  more turns for the mechanical work and the rework counts do not rise. The
  $0.20 is an estimate, not a measurement.
- **Verify**: arm D of the C-143 experiment: `ASD_RUNNER_MODEL` set to the
  smaller model, with the guard on. Arm C is the same run with
  `ASD_REFEREE=0`. Compare the C-143 counts. For arm D also read: the dollars
  of the `referee` rows of `phase_model_cost.py`; the number of refusals of
  the guard (each one is a ruling that the driver made alone first); each
  verdict beside the ruling line that followed it. The triage lines of the
  Phase 7 review are not ruling kinds: read them by hand in each arm.
- **Result**: pending; no arm has run.

### C-146 — The referee setup is the default for a fresh `/work-on`; one switch for each repository

- **Change**: a fresh `/work-on` starts on `REFEREED_MODEL`
  (`scripts/model_policy.py`) when the build-model switch of its repository
  is on, and the switch is on by default (`run_dossier.py` `initial_model`).
  The dashboard shows the switch as "Build model" and writes
  `~/.agentic/build-model.json`. `--model` and `ASD_RUNNER_MODEL` win over
  the switch. An unfinished run keeps the model it started on. The runner
  tells a session that the guard covers the referee rule at its start, in
  the words of the guard (`referee_guard.py` `rule_text`).
- **Why**: C-145 needed an environment variable on the runner, and the
  dashboard starts its runs with no such variable. The owner chose the
  referee setup as the default before the C-143 experiment gave a result.
  Without the rule at the start, each session of a refereed run spends one
  refused call to learn the rule.
- **Hypothesis**: as C-145: a `/work-on` costs 22% to 27% less, when the
  smaller model needs no more turns for the mechanical work and the rework
  counts do not rise. The number is an estimate, not a measurement.
- **Verify**: the first runs under the switch are arm D of the C-143
  experiment: compare them with the baseline as C-145 says. For an arm on
  the default model in the same week, turn the switch off for one
  repository.
- **Result**: pending; no run has started under the switch.

### C-147 — A verdict pipe runs in the form that keeps the verdict, in place of a refusal

- **Change**: `scripts/hooks/bash_guard.py` does not refuse a pipeline in the
  plain shape `VERDICT | FILTER [| ...]`. It returns the call with a changed
  command (`updatedInput`, and no permission decision): the verdict stage
  writes its whole output to a file from `mktemp`, the filters read that
  file, one line gives the stage's own status and the file's path, and the
  call ends with that status. A command in another shape keeps the refusal;
  the guard's docstring lists the shapes. `ASD_VERDICT_REWRITE=0` refuses the
  plain shape too. `shared/claude/progress.ts` reads a suite run or a gate
  run in the changed form.
- **Why**: in the ten days of telemetry to 2026-12-18 the guard refused 2,073
  verdict pipes (orchestrator 1,440, sub-agents 633). Each refusal costs one
  more request that carries the whole prompt; those requests cost about $70
  at list prices. The refusal told the agent to run the command again with
  its output in a file. The hook now writes that form itself.
- **Hypothesis**: the changed form covers 1,631 of the 2,073 refused commands
  (79%: orchestrator 1,128, sub-agents 503), so about $55 less for each ten
  days at the same volume. A command with a substitution, a group, an
  or-list, or `&&` after the pipeline keeps the refusal.
- **Verify**: in the transcripts, count the tool results that hold
  `[verdict guard] exit=` (changed) and the refusals that start with
  `verdict guard:` (kept). Three live runs on Claude Code 2.1.339 in
  permission mode `auto` ran the changed command with no denial, and each
  call ended with the status of the verdict stage.
- **Result**: pending.

### C-148 — The navigation engine addresses by line, searches body text and shows the exposed interface

- **Change**: `scripts/code_nav.py` has `lines FILE RANGE...`, the `@N-M`
  form of `item` and `section`, `grep` (grep's own arguments; each match
  carries the item that encloses it) and `item FILE '*' --mode api`. The nav
  MCP server has the `code_grep` tool and the `api` mode.
- **Why**: in the ten days of telemetry to 2026-12-18 the read guard refused
  3,657 Bash reads and 620 `Read` calls of the orchestrator. Only 10.7% of
  the calls after a refusal went to a navigation tool. The tools could not
  address a line range, search bodies, or show an interface in a repository
  with no documentation comments.
- **Hypothesis**: the session prefix grows by about 150 tokens (one tool
  definition, one enum value, two sentences). The saving comes with C-152,
  which sends a refused read to these commands.
- **Verify**: with C-152.
- **Result**: pending.

### C-149 — A review fact from the version history: the files that usually change together

- **Change**: `scripts/rf_cochange.py` lists the files that usually changed
  in the same commit as a file of the change and are not in the change. Its
  rows join the context map that each Phase 7 pass gets (at most 15 rows, 12
  in the map). The planner reads the same rows with `--files`.
- **Why**: a static producer cannot find a forgotten sibling that no import
  links. The version history can.
- **Hypothesis**: no model tokens for the producer: one `git log` call and
  one count (859 commits of this repository in less than a second). A pass
  reads a few more lines.
- **Verify**: count the Phase 7 findings that name a file from a co-change
  row.
- **Result**: pending.

### C-150 — Phases 5 to 8 of a fresh `/plan` run on the refereed model

- **Change**: under the build-model switch of C-146, a fresh `/plan` runs
  Phases 5 to 8 on the refereed model. Phases 0 to 4 stay on the default
  model. One table in `scripts/model_policy.py` (`REFEREED_DEFAULTS`) holds
  the defaults. A run in flight keeps its models. The log kinds
  `CONTRACT-RULING` and `CR-RULING` need a referee verdict, as every ruling
  does. The model guard does not read a compaction summary as a command.
- **Why**: in the ten days to 2026-12-18 the `/plan` orchestrator cost
  $2,385 at list prices. Phases 5 to 8 were $1,529 of it (64%): Phase 5
  $314, Phase 6 $303, Phase 7 $669, Phase 8 $243. Their decisions are
  rulings on findings, and the referee on the default model makes those.
- **Hypothesis**: about half the cost of these four phases at the same
  volume, less the referee calls.
- **Verify**: `phase_model_cost.py` (C-143) for the same four phases after a
  few runs, and the count of referee calls for each run.
- **Result**: pending.

### C-151 — A script composes the reviewer payloads

- **Change**: `scripts/compose_payloads.py` composes the payload of the plan
  reviewer (`/plan` Phase 7), the payload of the contract reviewer
  (`/work-on` Phase 3) and two fields of each Phase 7 pass (`RUN_EVIDENCE`,
  `ARBITRATIONS`). Long blocks are staged as files. The orchestrator pastes
  short fields only.
- **Why**: the orchestrator typed these payloads, or pasted them from a file
  that it had to read first. In the ten days to 2026-12-18 a `/plan` Phase 7
  response that spawns reviewers had 10,546 output tokens on average (314
  spawns in 134 sessions). A reviewer spawn costs about 5,000 output tokens
  of payload.
- **Hypothesis**: for each spawn about 3,000 output tokens less for a
  contract reviewer, 1,500 to 3,000 for a plan reviewer and 500 to 2,000 for
  a Phase 7 pass.
- **Verify**: the output tokens of the responses that spawn these agents,
  before and after.
- **Result**: pending.

### C-152 — The read guard serves a shell lookup through the navigation engine

- **Change**: `shared/read-guard.ts` changes a pure lookup command (`sed -n
  'A,Bp'`, `head`, `tail`, `cat`, a content `grep`, also after `cd` and
  before a safe filter) to the engine call of C-148 in the same turn
  (`updatedInput`, and no permission decision). The original command is the
  fallback in the same group. A `Read` window and a content `Grep` cannot
  become another tool: the guard refuses them and names the one exact call
  (`@N-M`, `code_grep`). It refuses a whole `Read` of a navigated file above
  `nav_small_bytes` (4,000). `nav.enforce: redirect` works with
  `nav.contract: surface`, so a repository with no documentation comments is
  guarded too. `chain_hint` (3) gives one hint at the third response in a
  row that only looks things up.
- **Why**: see C-148. After a refusal the next call was another Bash reader
  in 40% of the cases and a whole `Read` in 23%. Each refusal costs one
  orchestrator request, about $0.05.
- **Hypothesis**: a replay of the 3,658 refused Bash calls serves 1,480
  (40.5%) with no refusal: about $78 less for each ten days at the same
  volume, and the answer names the enclosing item. A variable in the path,
  another redirection or another program in the command keeps the refusal.
- **Verify**: the count of guard refusals for each run, and the share of
  refusals that a navigation call follows.
- **Result**: pending.

### C-153 — Lean runner prefix, part 2: account skills, unused MCP servers, unused agent types

- **Change**: the lean session of `scripts/run_dossier.py` sets
  `syncClaudeAiSkills` to false and disallows the built-in agent types
  `Explore`, `Plan` and `statusline-setup`. When the repository profile
  turns `features.architecture_diagrams` off, it disallows the `arch_find`
  tool. The new profile key `mcp_servers_off` denies the named MCP servers
  (`deniedMcpServers`). Opt-outs: `ASD_RUNNER_LEAN_SKILLS=0` and
  `ASD_RUNNER_LEAN_AGENTS=0`.
- **Why**: in the ten days to 2026-12-18 the first prompt of a runner
  session had a median of 40,691 tokens (`/plan`) and 42,683 (`/work-on`),
  and a session made 33 and 51 model calls (medians). Each call reads this
  fixed block again. No runner session used these four parts.
- **Hypothesis**: one-turn sessions on the small model (Claude Code 2.1.339,
  an account with three MCP servers and synced skills): 34,388 prompt tokens
  before, 26,448 after (-7,940, 23%). By part: skills -3,585, two denied
  servers -3,464, agent types -375, `arch_find` -516.
- **Verify**: the median size of the first prompt of the runner sessions,
  before and after (cache read, cache creation and input of the first
  response).
- **Result**: pending.

### C-154 — A run in flight reads the profile through the code on disk

- **Change**: `scripts/repo_profile.py` records at import the stamp
  (modification time and size) of its own file and of
  `config/profile-defaults.json`. When a later `load()` finds a different
  stamp, it asks a new interpreter for the profile and keeps that answer
  while the files stay unchanged. A process that is not stale adds two
  `os.stat` calls and starts no interpreter.
- **Why**: a runner lives for days and imports the loader once. The loader
  reads the defaults file from disk at each call, but the schema stays in
  memory. After a plugin update that added a profile key, each `load()` of
  a run in flight failed with `unknown key`. The runner then used the
  default of each switch until the run ended: the repository's own skills
  came back into each later session, the denied MCP servers and the
  `arch_find` tool of C-153 too, and a wait did not wake on a merge.
- **Hypothesis**: the savings of the profile switches hold for a run that
  is in flight when the plugin is updated. Not measured in tokens.
- **Verify**: `repo_profile.py --selftest`: a copy of the loader that is
  older than the code on disk returns a key that the update added, and
  refuses a profile that the code on disk refuses.
- **Result**: the selftest passes; no measurement of runs is planned.

### C-155 — A shell lookup that names its file through a variable is served

- **Change**: the rewrite of C-152 reads a variable that the command itself
  sets once, earlier, as its own `NAME=value` command with a plain value, and
  `$HOME`. The engine gets the resolved file. The assignment and the original
  text stay as written, and the fallback after `||` is the original. The
  refusal path judges the same resolved words. Every other form of a
  variable keeps the result it had.
- **Why**: in ten days the guard refused 3,658 shell lookups of the
  orchestrator. The rewrite of C-152 serves 1,480 of them. Of the 2,178 that
  it leaves, 462 name the file through a variable
  (`WT=... && sed -n 'A,Bp' "$WT/file"`). Each refused lookup costs one more
  model call.
- **Hypothesis**: most of the 462 are served in the same turn.
- **Verify**: `shared/test/read-guard-vars.test.ts` runs each served form and
  compares its output with the engine's output for the literal path; the
  forms that the rule does not cover stay as they were. On twelve days of
  recorded commands with a `$` in an argument (17,771), the rewrite served 10
  before and 701 after. Both are a floor: many of the files no longer exist.
- **Result**: pending. Count the `served` and `refused` lines of shell
  lookups in the hook log after ten days.

### C-156 — The sub-agent navigation trial

- **Change**: the profile key `nav.subagents` (`off`, `trial`, `on`; default
  `off`) and the config key `nav_subagents` (default `reviewer` and
  `code-scout`). For those agents, inside a pipeline session, a whole `Read`
  and a windowed `Read` of an enforced source file above `nav_small_bytes`,
  and a content `Grep`, are refused with the exact navigation call. Under
  `trial` only the spawns whose agent ID hashes to the arm `nav` get the
  refusals. The same refused call sent again passes once. The hook logs each
  refusal and each escape. `scripts/nav_trial_report.py` judges the trial.
- **Why**: in ten days the `reviewer` made 935 spawns with 7,586 whole Reads,
  7,274 windowed Reads and 9,131 Greps against 876 navigation-tool calls,
  although it holds the navigation tools and its instructions prefer them.
  Whole Reads of source files above 4,000 bytes by sub-agents were about
  12.3 million prompt tokens. A refusal has a cost too: a refused call is one
  more model call unless another call of the same message passed. The net
  effect is not known.
- **Hypothesis**: none. The trial decides.
- **Verify**: `python3 scripts/nav_trial_report.py --since <the time the
  profile was set to trial>`. It needs 200 `reviewer` spawns in each arm. It
  compares list-price dollars and findings inside blocks: the reviewers of
  one session that read the same diff in the same round. Before the trial,
  on 857 `reviewer` spawns of ten days, the two arms differed by +$0.025 for
  each spawn with a 90% interval from -$0.021 to +$0.073 (79 blocks with both
  arms). So ten days of data show a difference of about 9% of the cost of a
  spawn, and of about 14% of its findings. The verdict is `keep`,
  `turn off`, `undecided` (the difference is inside the noise) or
  `not enough data`.
- **Result**: pending.

### C-157 — The instruction for a follow-up and for a CI result travels with the message

- **Change**: two parts of the runner rules moved into the messages that the
  runner sends. An `OWNER FOLLOWUP` message now ends with the instruction on
  how to answer it, with the real question id. A `CI RESULT` line for `red`,
  `timeout`, `vacuous` or `never-started` ends with the instruction for its
  own result, and `green` has none. The rules only say that the message says
  what to do. The rules are 1,266 characters shorter (12,550 to 11,284),
  about 320 tokens.
- **Why**: the rules are in the prefix of every model call of every runner
  session: about 1,770 sessions in ten days, with a median of 33 to 51 calls
  each. Most sessions get no follow-up and no red result, but all of them
  carried the instructions for both.
- **Hypothesis**: about 320 prompt tokens fewer in every call of a runner
  session, about 20 million in ten days, nearly all of them cache reads. The
  runner does the same on each event, because the same words arrive with the
  event, as the newest text in the context.
- **Verify**: the selftest of `scripts/run_dossier.py` checks that the rules
  no longer hold the moved sentences and are at least 1,200 characters
  shorter, that a follow-up message holds the instruction after the owner's
  text with the real id, and that each result line holds the instruction of
  its own result only.
- **Result**: the length is measured (1,266 characters). The behaviour is
  pending: after ten days, count the follow-ups that a session answered
  without a reply in the question's chat, and the pull requests on which a
  session waited more than twice after a timeout.

### C-158 — A merge conflict names the incoming changes that cause it

- **Change**: `scripts/bisect_changes.py conflicts` lists, for each file
  that conflicts when a base is merged, the incoming changes that take part
  in the conflict. It tries the merge with one incoming change after the
  other, in memory, and keeps a change when the conflict of the file
  changes with it. `/resolve-merge` Step 2 runs it while the merge is
  pending and reads the diff of each named change. The working tree, the
  index, the refs and the object store stay as they are.
- **Why**: a conflict is resolved well when the intent of both sides is
  known. The session searched for the incoming change with `git log`,
  `git show` and `git blame` on the path, and a base that is some weeks
  ahead has more than a hundred incoming changes. In twelve days 32
  command results held a `CONFLICT (` line: 14 in `/resolve-merge`, 15 in
  `/work-on` and 3 in `/stub`.
- **Hypothesis**: no token number is claimed. One command names the
  changes, where the session ran several history commands for each file,
  and the resolution reads the change that made the conflict.
- **Verify**: the selftest builds repositories with a content conflict, two
  changes on one region, a modify/delete conflict, a rename, a merge commit
  as the incoming change and a probe bound, and it checks that a run during
  a pending merge leaves the repository untouched. On two pending merges of
  a large repository: 11 conflicted files against 177 incoming changes gave
  6 named changes in 17 probes and 10 seconds; 10 files against 163
  incoming changes gave 19 named changes in 42 probes and 26 seconds.
- **Result**: pending. After ten days, count the `git log`, `git show` and
  `git blame` commands between a `CONFLICT (` result and the merge commit
  in `/resolve-merge` sessions, against the same count before this change,
  and the share of those sessions that ran the script.

### C-159 — The test selection answers in seconds

- **Change**: the two slow paths of `scripts/affected_literals.py` are
  gone, and the output is the same byte for byte. `importers` compared each
  alias import with the stem of every tracked file; a suffix index, built
  once for a run, answers it with a lookup (`scripts/mutation_run.py` uses
  the same import graph). The default mode compiled one expression for each
  token and searched every line of every test file with it; one pass over a
  file now looks up the text after each quote in the set of tokens.
- **Why**: in twelve days of sessions, 40 `importers` calls had a median of
  117.5 seconds (90th percentile 208, longest 602), and 11 of them passed
  the 120-second limit of the shell tool, so the session waited for a
  background task and spent one more model call on it. The 127 calls of the
  default mode had a median of 5.6 seconds, but a 90th percentile of 208.7
  and a longest of 601. The selection rule itself stays. A wider rule was
  measured on 186 changes of a repository with 3,285 test files: the files
  that import a changed file directly are a median of 23, and all files
  that reach it through imports are a median of 1,622, about half of the
  suite, and 100 or fewer for only 30% of the changes.
- **Hypothesis**: no token number is claimed, except one model call for
  each call that passed the limit. A test round waits seconds for its
  selection where it waited minutes.
- **Verify**: each selftest keeps the loop it replaced as the reference and
  compares the two on fixed and on generated inputs. On a repository of
  about 10,500 tracked source files and 3,200 test files: `importers` for a
  change of 10 commits went from 183 to 6 seconds, and for 40 commits from
  209 to 10 seconds, with the same output; the default mode for a change of
  one commit (581 tokens) went from 207 to 1.1 seconds, with the same 2,736
  lines of output. For 10 commits (2,556 tokens) the old sweep did not end
  in 600 seconds and the new one takes 1.5 seconds.
- **Result**: measured as above. After ten days, read the duration of both
  modes from the session records; no call passes the limit when the change
  holds.

### C-160 — The rollout switch is gone: one driver removed, one driver live

- **Change**: the driver rollout switch is removed, with every part of it:
  the `ASD_DRIVER_<NAME>` variables, the mode file `~/.agentic/drivers.json`
  and its quota of `shadow` runs, `scripts/driver_modes.py`, the two rollout
  reports (`driver_shadow_report.py`, `driver_ab_report.py`), the runbook,
  the `shadow` path of `scripts/driver_common.py` (the throwaway worktree,
  the mode in the digest line and in the evidence file) and the quota code
  of the runner. A driver script now always runs. Each of the two drivers
  that were still in `shadow` got a decision.
  `scripts/pre_fanout_check.py` is removed, with its paragraph in Phase 3.
  `scripts/strength_gate_prep.py` is the plain procedure of Phase 5
  (**Strength gate in one call**): its call is the red-run, and the hand run
  of the new tests is gone. Its reading of a Vitest run was repaired first.
  It runs the tests through `run_tests.py --vitest-json on` and judges each
  test from the JSON results of the test runner: failed at the stub, at an
  assertion, for a setup reason or for an unknown reason; passed; skipped.
  It names the files that failed to load and the named files with no
  result. New flags: `--base REF` (a passed or skipped test that did not
  change since the commit before the test commits is a fact, not a
  candidate; on a Vitest run the change is read from the lines of the test
  itself), `--report` several times or as a folder (default
  `<worktree>/.agent-staging/reports`; a member is covered when any report
  names it) and `--skip-banner REGEX`. The digest gives the counts first,
  points to the evidence file for a long list, and joins the setup failures
  of one file that have the same failure line in one `RED-RUN-SETUP` line.
  A missing checklist file is a finding, and the red-run still runs. The
  reviews of the live script gave these rules. On a Vitest run the class
  `assert` comes from the name of the error and the start of its message,
  never from its stack, so a schema error that lists `"expected": "string"` is
  a setup failure. For the other runners `expected` and `actual` count with a
  capital, before a colon or, for `expected`, at the start of a line: inside a
  line they are the words of a parser. No recorded run of another runner
  exists, so only the selftest checks that rule. The failed tests with no
  failure text share one finding, and a run that holds one is not clean. A
  JavaScript or TypeScript file that a `--test-path` names itself is reported
  when it has no result. Under a named folder only a file with the name of a
  test file or a test call in it is, so helpers and snapshots are not. A
  `--test-path` that does not exist is a finding. The red-run findings come
  first, because the digest shows ten. The log path has its own step line,
  because a step line is cut at 200 characters.
- **Why**: a mode that does not end is a cost with no decision. In `shadow`
  the session did the step by hand and then ran the script once more, and
  the phase text carried a paragraph for three modes. The evidence for the
  two decisions follows. No pipeline run called `pre_fanout_check.py` in 14
  days. A replay on two live build worktrees ran cleanly, but its findings
  were the `DEFECT` lines of the validator, which the plain procedure
  already gets from `validate_pipeline.py --dossier` and `--pre-fanout`. Its
  frozen-count step matched 0 of 88 dossiers. Its criterion-owner step
  flagged 11 of 88, each one a false positive or a case the validator
  already reports. The plain text of Phase 5 already started from the lines
  of `strength_gate_prep.py`, so that script was in use, but on a Vitest run
  it read the log text and was wrong. One recorded run said `57 red` (all
  `unknown`), `0 passed` and `55 unjudged` when 103 tests failed and 55
  passed. Another said `199 unjudged`. With one report read, it called 24 of
  27 checklist members absent.
- **Hypothesis**: no token number is claimed for the removal itself (one
  paragraph less in Phase 3 and in Phase 5, and no second run after a hand
  step). For Phase 5 of `/work-on` the claim is a few orchestrator responses
  less for each dossier: one call replaces the hand red-run and the reading
  of its log. The number to compare is the Phase 5 line of the checkpoint
  (C-161): for each phase run a median of 60 orchestrator responses and
  $2.97 for the orchestrator alone ($3.25 with its sub-agents).
- **Verify**: every selftest and the four repository checks pass. On 63
  recorded red-runs of a TypeScript repository (the JSON results that
  `run_tests.py` saved) the new judgement gives the same counts as a direct
  count of the JSON in all 63: 6,779 test results, of which 3,136 passed,
  2,870 failed at the stub, 392 failed at an assertion, 218 failed for a
  setup reason and 163 were skipped, and 15 files that failed to load. The
  rule for the class `assert` was chosen on these 3,480 failures: against
  the first rule it moves three schema errors to the class `setup` and
  changes no other test. The
  largest recording (459 results in 18 files) was replayed through the whole
  script with a stand-in for the test runner. One real run with the test
  command of the repository on two unit test files read the JSON results and
  counted 7 passed tests as unchanged since the base.
- **Result**: measured as above. The Phase 5 number comes from the
  comparison of C-161.

### C-161 — A checkpoint with exact windows for the next comparison

- **Change**: `ledger/optimisations/scripts/phase_model_cost.py` measures a
  window that starts and ends at a time. `--since` and `--until` take a date
  or an ISO 8601 time with an offset, and the window applies to the time of
  each response. The unit is the phase run: all responses of one command,
  one run and one phase, over every session file and sub-agent file. A phase
  run counts only when all its dated responses are inside the window. A
  phase run that the window cuts is left out and counted apart, with its
  dollars inside the window. `--lookback DAYS` (default 14) also reads the
  files that last changed before `--since`: they hold the start of a phase
  run that `--since` cuts. `--summary FILE` writes the numbers with no
  dossier id, path or session id: totals, tokens, roles and models, and for
  each phase and for the complete runs the median and the quartiles.
  `--compare FILE` prints the change against such a file and marks a line
  with fewer than 5 runs. A `/plan` session that the runner starts from a
  brief file takes the name of that file as its run, and the deferred items
  after a dossier id are part of the run key. The command must open the
  first message of a session. A summary holds only names that say nothing
  about a repository: a phase is a number with at most one letter, `open`
  or `other`, and a model id that is not of the form `claude-...` is written
  `other`. Each command has a fixed last phase (9 for `/work-on`, 8 for
  `/plan`, 9 for `/stub`, 7 for `/fix-deferred`), which defines a complete
  run. The window in the summary also holds the exact times of its bounds.
  `--compare` prints each line for all roles and for the orchestrator alone,
  and says first when the two sides do not have the same prices or the same
  last phase, or hold responses of a model with no price. The checkpoint is
  `ledger/metrics/2026-12-20_checkpoint-before-c139.json`.
- **Why**: C-139 to C-159 went live in nine pulls of the checkout that the
  sessions load, from 2026-12-19T17:50:43+01:00 to 23:46:57. A window before
  them must end at that minute, and a window by file date cannot. A phase
  that runs across the boundary would also count in part on each side. The
  run key was wrong for the `/plan` sessions that the runner starts from a
  brief: 480 sessions of the baseline days had the first word of one
  sentence as their key and counted as one run of $1,211.
- **Hypothesis**: none. This is the measure.
- **Verify**: the selftest holds the window rule, the cut, the lookback, the
  run key, the last phase of each command, the names that a summary may hold,
  the summary and the comparison. On the baseline window the orchestrator
  total of the tool (86,704 responses, $4,814.13 at list prices, the cut phase
  runs left out) is within 0.2% of a census of the same days that another
  script made (86,801 responses, $4,823).
- **Result**: the baseline, from 2026-12-08 to 2026-12-19T17:50:43+01:00, at
  list prices, measured on 2026-12-20 at 12:01. `/work-on`: 66 dossiers, 559
  phase runs (7 cut, with $46.48 inside), 89,788 responses, $3,680.66
  (orchestrator $2,397.57, sub-agents $1,283.08). Its 55 complete runs have a
  median of $56.60 (quartiles $44.31 and $80.44) and 1,343 responses. `/plan`:
  103 runs, 887 phase runs (1 cut), 51,915 responses, $2,707.05. Its 85
  complete runs have a median of $29.09 (quartiles $23.40 and $36.31) and 563
  responses. A later measurement of the same window can give less: a phase run
  that was open at the end of the window and goes on later becomes a cut one.
  Between two measurements on 2026-12-20, one Phase 6 run of $10.21 did. The
  saved file is the baseline. For each phase run (median dollars; median
  responses, with the responses of the orchestrator alone in brackets):

  | Phase | `/work-on` runs | dollars | responses | `/plan` runs | dollars | responses |
  |---|---|---|---|---|---|---|
  | 0 | 6 | 0.61 | 15.5 (15.5) | 103 | 0.32 | 6 (6) |
  | 1 | 61 | 0.65 | 16 (16) | 101 | 0.69 | 15 (15) |
  | 2 | 59 | 2.77 | 61 (61) | 99 | 2.03 | 63 (39) |
  | 3 | 58 | 2.67 | 44 (34.5) | 97 | 1.35 | 24 (24) |
  | 4 | 58 | 19.11 | 485 (141) | 95 | 3.89 | 53 (53) |
  | 5 | 58 | 3.25 | 70 (60) | 91 | 3.16 | 72 (66) |
  | 6 | 57 | 12.95 | 291 (212) | 86 | 4.17 | 62 (48.5) |
  | 7 | 57 | 9.75 | 274 (107) | 84 | 10.25 | 196.5 (118) |
  | 8 | 57 | 2.00 | 47 (36) | 85 | 2.13 | 47 (46) |
  | 9 | 57 | 3.17 | 67 (64) | | | |

### C-162 — After a merge the review covers the delta, and the review documents are kept

- **Change**: after a merge of the base, the target or an upstream change's
  head, the review covers the delta of the merge only: the conflicted files,
  the files both sides changed since the merge base to different content, and
  the direct callers and callees of the merged-in side's changed members in the change's own
  files, and the files edited by hand in the merge commit.
  `review_shards.py --delta <merge>` finds all but the callers and callees, takes
  those as `--hop` locations, splits the delta by the shard limits and writes
  `REVIEW-DELTA:`. One `defects` pass reads each shard, with each side's diff
  and what the merge kept. `--delta A..B` scopes new work after the sweep the
  same way. The sweep is not planned again: `--coverage` holds
  it as it is, asks the delta's passes, and with `--root` (the PR gate passes
  it) names a merge that has no delta line. `remove_worktree.py` copies
  `.agent-staging/reviews/` to the main checkout's untracked
  `.discovery/reviews/<ID>/` before it removes a tree, and `--keep-reviews`
  does the same at the end of each review round.
- **Why**: a merge changes the diff, so the shard plan got another id and the
  whole sweep was owed again, although the merged-in code had been reviewed
  where it was built. In one measured run a finished review was repeated in
  full after a merge: 46 passes over 279 files in 2h10, then a fix round of 4
  hours. The review documents were lost with the worktree, so nobody could
  learn from them.
- **Hypothesis**: a run that merges an upstream head after its sweep spends a
  few `defects` passes on the merge in place of a second sweep. No token
  number is claimed.
- **Verify**: the selftests build a repository with a conflicted file, a file
  both sides changed, a file of each side alone, a squash-landed stacked
  upstream and a commit range, and check the delta, the
  coverage with and without the delta's return, an empty delta, the refused
  second plan, and the copy of the documents.
- **Result**: pending. Over the next runs that merge an upstream head after
  the sweep, count the review passes after the merge (`REVIEW-LENS:` lines)
  and the active time of Phase 9, against the runs that did so before this
  change.

### C-163 — Copied blocks and unused exports are held before the review

- **Change**: the fact gate runs three more measured facts before the review
  sweep. `new-clone` is a block of 8 or more normalised lines that the change
  wrote and that another file holds (`rf_duplicates.py`, moved blocks and
  declarative lists left out). `unused-export` is a new export that no other
  file reads (`rf_exports.py`; entry files, barrels and what the dead-export
  configuration keeps are not reported). `sibling-name` is a new export whose
  name the branch of an in-flight sibling dossier adds too. The context map
  lists the open items as `Known items`, and the reviewer does not report them
  again. `FACT-KINDS:` marks the kinds a run's first gate knew, so a run in
  review at the deploy is not held for the new ones.
- **Why**: of 309 findings that owner reviews made on seven finished changes,
  41% could have been found by a script. The largest groups were copies of
  code that already exists (22) and exports nothing uses (15). A reviewer
  reads one slice of the diff, so a copy in another slice or outside the diff
  is invisible to it.
- **Hypothesis**: the owner's review of a finished change finds fewer copies
  and dead exports, and reviewer passes return fewer requests about them. No
  token number is claimed.
- **Verify**: selftests for each kind (a hit, a near miss below the threshold,
  an excluded file, a ruling, a code change, a moved block, a run in flight).
  Against 60 merged commits of a large TypeScript repository the clone check
  raised 10 items, all judged real by a reader, and the export check raised
  none after its fixes. The uncached gate takes 21 to 35 s on such a
  repository, against 12 to 27 s before.
- **Result**: pending. Count the `duplication` and `dead-code` findings of the
  owner reviews on the next finished changes against the 71 of the seven
  measured ones.

### C-164 — The owner's findings are a fix round with a verdict per finding

- **Change**: `/fix-pr-comments <ID> --findings <file>…` takes the owner's
  findings files as a fix round. Each finding is one row and is built as
  written, with a failing test first where it names a defect; a changed
  contract member or criterion is amended in the same round
  (`CONTRACT-AMEND:`). One `defects` review reads the fix diff with the
  findings list and returns `closed`, `not closed` or `fix wrong` for each
  finding; a bad verdict goes back once, then to the owner.
  `findings_closure.py` checks the closure report (one row for each finding, a
  test, a verdict) and copies it to the main checkout's untracked
  `.discovery/reviews/<ID>/owner/`. The runner takes
  `--command fix-pr-comments --findings`, and the dashboard chat on a finished
  run points a work request to the command.
- **Why**: findings of the owner's review went into the chat of the finished
  run, which has a 30-minute limit and no review step. On one measured change
  the owner's second look made 46 findings, of which 27 were fixes that were
  wrong and 2 were regressions.
- **Hypothesis**: the owner's second look at a change finds few wrong fixes,
  because each fix had a test and a verdict before the owner saw it. The round
  costs one review pass more than the chat did.
- **Verify**: selftests of `findings_closure.py` (ids in several shapes, a
  missing row, a row twice, a gap in the numbering, a bad verdict that a
  ruling closes) and of the runner (the findings are stored with the run, a
  resume passes the same files, a new round does not inherit an unfinished
  one, a live runner refuses a second start). A normal review round returns
  `findings: []` and behaves as before.
- **Result**: pending. On the next changes that get an owner review, count the
  findings of the second look that name a fix of the first: 29 of 46 on the
  measured change.

### C-165 — A test file's own faults go back to its author before the tests meet the code

- **Change**: `check_test_return.py` checks a test author's return in Phase 4,
  against the stubs. It runs the compile, lint and format gates on the
  author's files and each new test once. A load error, a time-out, a missing
  fixture or a test that passes against a stub goes back to the author with
  the error text; a failure on the stub's placeholder or on an assertion is
  the wanted red. Such a fault is no arbitration: no referee, no ruling line,
  one `TEST-FAULT:` line after two returns. The `phase4-wave` workflow passes
  single-file gates for each item. A changed contract member lists the test
  files that name it, and their authors get the amendment in one batch. The
  author stays blind: the tree holds stubs only when the check runs.
- **Why**: of 281 test failures that Phase 6 arbitrated over 65 dossiers, 33%
  were faults of the test's own set-up (fixtures, mocks, imports, data
  builders), and 53 more ruling lines were test files that failed lint, types
  or format. Each cost an arbitration turn after the merge, when the author's
  context was gone.
- **Hypothesis**: the share of Phase 6 arbitrations that are test set-up
  faults falls well below a third, and Phase 6 active time falls with it (a
  median of 60 minutes a run in the window from 2026-12-21).
- **Verify**: the selftest covers 26 cases: a stub failure, an import error, a
  missing fixture, a pass against a stub, a skip, parametrised tests, a test
  whose name is a prefix of another, a time-out and a run that did not start.
  One manual run against a real pytest project behaved the same way.
- **Result**: pending. Classify the `ARBITRATION` lines of the next runs the
  way the 281 were classified.

### C-166 — /plan searches for helpers to reuse, lists access routes, proposes a split and writes a proof scenario

- **Change**: four additions to `/plan`. (1) A reuse search for small shared
  helpers (formatters, label maps, filter and pager shapes, error builders,
  permission checks, test data builders) in the repository and on the
  branches of sibling dossiers in flight; the result is a `REUSE:` line, and a
  new helper needs `none found`. (2) Under R-TRUST, each resource the change
  creates or exposes lists every route that reaches it (page, API route,
  server action, chat or agent tool, file route, export, CLI, background job),
  and each route gets a criterion that names the permission. (3) A size
  estimate above the profile's `plan.split_lines` (default 6000, `null` off)
  needs a `SPLIT:` row that proposes a split along user journeys; the owner
  may rule `keep whole` with a reason. (4) `## Proof scenario` for a change
  whose criteria a screen shows: the demo data, the values every screen must
  show for each entity, the journeys, the states and the phone-width screens.
  The plan lens checks all four, and `plan_gates.py` checks the size rule and
  the scenario for dossiers created from 2026-12-27 on.
- **Why**: of 309 owner findings on seven finished changes, 37% needed code
  outside the diff and 15% needed the product intent. Their families:
  duplication of an existing helper (45), a resource reachable through a
  second route without its permission check, screens whose figures disagree
  (32), and one change of 46 review passes whose fix round took four hours.
  None of these can be repaired cheaply after the build; all are decided at
  plan time.
- **Hypothesis**: owner reviews find fewer duplicated helpers, access gaps and
  screens that disagree, and no single change needs more than about ten
  review shards. `/plan` costs a few more turns for each dossier.
- **Verify**: selftests of `plan_gates.py` (a size above and below the limit,
  `null`, a `keep whole` ruling, a missing scenario for a package that owns a
  screen file, a dossier older than the cut-over date), `repo_profile.py` and
  `validate_pipeline.py`. On 125 existing dossiers the validator gives the
  same output as before, line for line.
- **Result**: pending. Compare the size of dossiers planned from 2026-12-27 on
  and the families of their owner findings with the seven measured changes.

### C-167 — The captures are checked as a set, and a later round retakes only the affected flows

- **Change**: the proof driver saves the page text beside each screenshot, and
  `proof_checks.py` reads the whole set: a flow's `expect` and `forbid` texts
  and the profile's `proofs.forbid_text` (held), an after image identical to
  its before unless the flow says `unchanged` (held), two flows with the same
  image and disagreement with the dossier's `## Proof scenario` (warnings).
  `capture --since [REV]` retakes only the flows whose screens the commits
  since REV touched; a changed shared screen file that matches no flow, a
  changed file under `proofs.stack.seed_paths` or `--retake-all` retakes
  everything. A capture keeps the integration-test record of the same head.
  The proof lens gets the scenario and reads the set against it, with a
  finding kind `inconsistent`. A bundle written before this change gets none
  of the new checks.
- **Why**: 24% of 309 owner findings needed the running application, and the
  largest family there was screens that contradict each other or show debris:
  one order with two totals, an internal id as visible text, a before image
  equal to its after. Each capture was judged alone, so nothing compared
  them. Every fix round retook every flow.
- **Hypothesis**: owner reviews find fewer inconsistent screens, and a fix
  round that touches one screen retakes one flow. No token number is claimed.
- **Verify**: selftests of `proof_checks.py` and `proof_run.py` (each check
  with a hit and a healthy page: a column header, `1.234,50`, a list of
  several entities; an old bundle; `--since` with a shared file, a newer REV,
  a missing head, a capture that fails half-way), also with the real
  Playwright driver against a static page. No capture of a real application
  was run.
- **Result**: pending. Count the `proof-inconsistency` findings of the next
  owner reviews against 32 in the measured ones, and the flows retaken in
  each later round.

### C-168 — No wait on a moving upstream head, and an early resume after an outage

- **Change**: (1) A dependent change does not ask or wait for an upstream's
  head to be final. It uses the upstream's current pushed head, logs
  `BLOCKER-HEAD: <id> <branch>@<sha>`, finishes and opens its pull request; a
  later change of the upstream is merged by the existing update path and only
  the delta of that merge is reviewed (C-162). Where a question about an
  upstream is still asked (it failed, was dropped or was closed unmerged), the
  first option is to continue on its current head. When a dependent may start
  is unchanged. (2) During a pause for a network error the runner probes the
  API host with a TCP connect every 30 seconds (`ASD_RUNNER_NET_PROBE`). The
  back-off ladder stays the schedule; the pause ends early only when the probe
  failed and then succeeds. No probe for a cloud provider's endpoint, a base
  URL from a settings file or a refused sign-in. (3) The keep-alive turn of a
  waiting run stops after 16 hours, not 24.
- **Why**: (1) Three dependent runs each asked the owner whether the upstream
  was final and waited 6 to 12 hours, 28 hours in all, while the upstream's
  branch kept moving through the owner's review rounds. No text asked that
  question; the sessions made it up, so a rule now forbids it. (2) Outages
  cost about 10 hours in four days: after a long outage the ladder's last
  step resumes a run up to 15 minutes late. (3) A keep-alive turn reads the
  cached context at a tenth of the input price; without it the resuming turn
  writes the context again at twice the input price, the cost of about
  nineteen keep-alive turns, which is sixteen hours of them.
- **Hypothesis**: no run waits on a question about an upstream's head, and a
  run resumes within a minute of the network's return.
- **Verify**: selftests of the runner: a reachable host with repeated server
  errors follows the ladder, an unreachable then reachable host resumes at the
  first success, the retry limit still ends the run, a refused sign-in is
  unchanged, and the keep-alive stops at the cap. No run changes state when
  this lands.
- **Result**: pending. In the run records, count the owner questions about an
  upstream head and the `waiting` time behind them, and the `paused` time per
  run (a median of 0 and a p75 of 1.6 hours in the window from 2026-12-21).

### C-169 — Whole-change review passes, and one bar for what a reviewer returns

- **Change**: (1) In the standard layout each shard keeps one pass,
  `defects` (correctness, security, performance, and the repository's written
  rules that were addressed to style). The per-shard `design` pass and the
  `style` set leave the layout. Two kinds of pass read the whole change: one
  `reuse` pass (architecture, simplicity; it gets the dossier's `REUSE:` lines,
  the known items and a bounded diff of sibling branches) and one `journey`
  pass for each journey of the dossier's proof scenario, four at most, grouped
  beyond that (it follows one journey through every layer and gets the access
  routes, the scenario and the saved page texts of its captures). A dossier
  without a scenario gets one pass over its acceptance criteria; a one-shard
  change gets `defects` and one `whole` pass. The deep layout is unchanged. A
  plan line of the old shape is judged by the passes it names. (2) Every code
  pass gets a bounded feature brief (`BRIEF`: problem, approach, journeys), and
  the context map lists the whole change: shard, file, added lines, changed
  members. (3) One bar says what a pass may return: a defect with the input or
  state named (a screen that says something false or gives no feedback is
  one), a gap against the contract or a criterion, an access or security
  problem with the route or the attacker's step named, a breach of a rule the
  repository wrote down with file and sentence cited, or a copy of existing
  code with both places named. Nothing else is filed. A check round returns
  its verdicts and defects on the lines a fix changed. Phase 7 fixes a request
  that meets the bar in the round's one fix wave and drops one that does not
  with a `demoted (below the bar: …)` line; `follow-up` remains for unchanged
  code only. (4) The tests lens runs in round 1 only, when the build added or
  changed a test file and a flake marker exists. (5) One section, "A round
  after the first", states what a later round may touch (the affected tests,
  `capture --since`, check passes on the footprint of the requests fixed, the
  fact gate on the changed files, one full test run before the pull request),
  and the phase and command texts point to it.
- **Why**: Round 1 raised 537 change requests, 396 of them from the `design`
  pass; reviewers rated about 93% of their own requests as should-fix and
  nearly all were fixed, at up to four hours a fix round, and 21% of what an
  owner's review found afterwards were fixes that were wrong. That owner's
  review still found 309 items on seven finished changes, and what a checker
  needed to find them was code outside the diff (37%), the running application
  (24%) and the product intent (15%); the diff alone was enough for 22%. A
  pass that sees one slice under one angle cannot find a second route to a
  resource, a helper that exists elsewhere or two screens that disagree.
- **Hypothesis**: round-1 requests fall by more than half, a change needs at
  most two review rounds, and the owner's findings of the kinds "existing
  code written again", "reached without its check" and "screens disagree"
  fall. Passes: 2 to 2 for one shard, 10 to 9 for five shards with three
  journeys, 46 to 27 for 23 shards.
- **Verify**: selftests of the shard planner, the payload composer and the
  payload lint. Driven end to end through the real scripts without spawning a
  reviewer: one shard, five shards with three journeys, 23 shards with six,
  no scenario, no `REUSE:` lines, a check round, a delta review, the deep
  layout and a findings round all compose, lint and pass coverage, and a
  missing whole-change pass fails coverage. Old and new coverage agree on
  20,000 synthetic logs of the old shape and at four points of a round in
  flight. `BRIEF` is about 7,300 characters, the change map 10,000 to 19,000,
  `REUSE` at most 20,000 and the sibling diff at most 200,000.
- **Result**: pending. Per run, count the round-1 requests by pass, the
  `demoted (below the bar` lines, the review rounds, and Phase 7 active time
  (a median of 178 minutes in the window from 2026-12-21); in the owner's
  review of a finished change, count the findings by what a checker needed.

### C-170 — Contract comments in the working tree of every later round, and a list of known items for the owner's review

- **Change**: (1) Under `contract_docs: strip_before_push`,
  `restore_contract_docs.py` writes each contract comment back above its
  member in the working tree, from the dossier's `## Contract` (the one copy
  that holds later amendments), and installs a git clean filter for that
  worktree only (`includeIf gitdir:`, one long-running filter process). What
  `git add` stores is the file without its contract comments, so the comments
  are in no commit, `git status` stays clean, and the repository's other
  worktrees are untouched. The filter removes a comment only when its form and
  its words are the contract's; any other text is stored byte for byte. The
  gates run on the committed form, and the push guard
  (`strip_contract_docs.py --check`) still refuses a head that holds a
  contract comment. The restore runs after the strip in `/work-on`, at the
  start of `/fix-pr-comments`, `/resolve-merge` and `/fix-deferred`, and in
  each package worktree; `remove_worktree.py` takes the filter away. Nothing
  changes under `contract_docs: persistent`. (2) `remove_worktree.py
  --keep-reviews` writes `known-items.md` beside the kept review documents: one
  row for each item the run raised (change request, noticed issue, measured
  fact, objection) with its place and its state (`fixed <sha>`, `ruled:
  <reason>`, `dropped`, `open`). The owner's review of a run starts when the
  run's own review has closed, and each of its reviewers reads that list and
  reports a listed item only when it is open or its fix is wrong.
- **Why**: (1) After the strip, the test author of a later round, the fix
  implementer and the reviewer had no contract in the code, and the
  navigation tools answered nothing for a member's contract. Over 65 dossiers
  about 1,000 ruling lines argued about what a contract meant, and a third of
  the arbitrated test failures were disagreements the contract comment
  settles. (2) 27% of what an owner's review found on finished changes were
  items the run had already raised and not yet fixed: the review ran while
  the run was still fixing, and it had no list of what was known.
- **Hypothesis**: fewer rulings about the meaning of a contract in later
  rounds, no contract comment in any pushed commit, and no owner finding that
  repeats a listed item.
- **Verify**: selftests on scratch repositories: the working tree holds the
  comments and `git status` is clean; commits made by `add -A`, `commit -a`, a
  path commit, stash and pop, a merge with and without conflict, a rebase, a
  cherry-pick, a branch switch, a second worktree, a new file and a renamed
  file hold no contract comment; a second restore changes nothing; removal
  leaves the tree and the configuration as they were; a missing filter script
  fails `git add` with the repair named. A byte-exactness test of 103 cases
  (0 bytes to 60 MB, CRLF, byte-order mark, NUL bytes, invalid UTF-8, binary
  files with a source extension, strings and templates that hold comment
  markers, 500 generated files, 3,000 files in one add, the filter killed
  mid-stream) stores exactly the input minus the contract comments. Adding
  2,000 changed files takes 0.30 s with the filter on against 0.25 s.
- **Result**: pending. Count the `RULING:` lines about a contract's meaning
  per later round, run `strip_contract_docs.py --check` on the pushed heads,
  and in an owner's review count the findings that repeat a row of
  `known-items.md`.

### C-171 — Fix agents of one wave run concurrently, and the fact gate runs its producers at once

- **Change**: (1) A fix wave with two or more packages whose files are
  disjoint gives each package its own package worktree, forked from the head
  of the build worktree, runs the implementers concurrently and merges them
  with the Phase 4 merge step (`merge_packages.py --wave-args`, `--no-ff`, so
  each fix commit keeps its hash); the round's tests and gates then run once
  on the merged head, and a failure that no package showed alone gets one more
  fix implementer there. The wave stays sequential in the build worktree, with
  a `SEQUENTIAL:` line that says why, for one package, for uncommitted work in
  the build worktree, and for a package worktree that cannot be created or
  reused safely (uncommitted work, a diverged or other branch, a detached
  head). Used by the Phase 7 fix rounds and `/fix-pr-comments`;
  `/fix-deferred` keeps its own package worktrees. (2) `fact_gate.py` starts
  its independent producers as concurrent processes, seven at most and never
  more than the CPU count, and collects their results in the fixed order. Its
  output files and its cache are written atomically, and a signal ends the
  producers and what they started.
- **Why**: Inside Phases 6, 7 and 9 of the five longest runs since
  2026-12-21, 44% of the measured time was waiting for sub-agents and 18% was
  fix and test-author waves: the fix implementers of a wave ran one after
  another because they shared one worktree. In 16 waves with 89 implementers
  the time beyond each wave's longest agent was 1,042 minutes, 11.5% of the
  measured time and the upper bound of what concurrency saves. The fact gate
  took 291 minutes in those runs, a median of 2 minutes a call, with its
  producers in sequence. The same measurement did not support four other
  cuts, which are not built: the mutation check (2.4%, and it never ran again
  after Phase 6), bookkeeping turns (0.7%), reruns of green tests with no
  write between (0.4%), and end-of-run extras (already after the pull
  request).
- **Hypothesis**: a fix wave lasts about as long as its longest agent, and a
  fact-gate call takes less than half the time.
- **Verify**: selftests of the gate, the composer and the merge step. Fact
  gate on scratch clones of real diffs: the same exit code, stdout, stderr,
  `--out` file and dossier lines as a sequential run; 103 to 118 seconds
  before, 41 to 42 after, and 55 to 149 before against 16 to 59 after on a
  busier machine; Ctrl-C, SIGTERM and SIGHUP leave no process and no
  temporary file. Fix waves on scratch repositories through the real scripts:
  an edit outside a package's files stops the merge with exit 2 and names the
  path; a reused worktree with uncommitted work, a diverged branch, a
  detached head, a registration without its directory and uncommitted work in
  the build worktree each end in the sequential path or a clean worktree,
  never in a fix on an older base.
- **Result**: pending. Per run, compare the wall time of each fix wave with
  its longest agent, count the `SEQUENTIAL:` lines by reason, and time the
  fact-gate calls. Open: two package worktrees can run tests against one
  database or port where the target's package worktrees do not isolate them,
  as in Phase 4.

### C-172 — A review pass whose SCOPE was staged counts for its shard

- **Change**: `review_shards.payload_pass` reads the shard number and the
  plan id of a reviewer payload from the staged file when `SCOPE` was too
  large for the payload and `compose_payloads.py` moved it to a file. The
  staged path is absolute whatever `--root` was given. `phase-9` says how the
  workflow calls of the review after a merge are made: one call per delta
  shard, its item carrying `shard`.
- **Why**: A check of the sessions active in the hours after C-162 to C-171
  went live found one run in which six returns of a review after a merge
  wrote `REVIEW-LENS:` lines with no shard. Their payloads were large enough
  for `SCOPE` to be staged, the line was built from the inline block only, and
  `--coverage` did not count them: it read 2 of 10. The session rewrote lines
  by hand and ran passes again, and reached 10 of 10 about 40 minutes after
  the first check. The same run had one `phase7-review` call refused for two
  items of one lens without a shard. Both code paths are older than C-162;
  the large payloads of a delta review reach them (no staged `SCOPE` in the
  three days before, at least three in the hours after). The same check found
  no traceback of a changed script, no hook refusal that names a new field or
  command, and no session that reported a text contradicting another.
- **Hypothesis**: no return of a pass with a staged `SCOPE` is left out of the
  coverage, and no pass runs twice for that reason.
- **Verify**: selftests of `review_shards.py` and `compose_payloads.py` (the
  real staging step, then the line). On a payload with a staged `SCOPE`,
  `--lens-line` wrote `r4 defects` before and `r4 defects s3@<plan>` after.
- **Result**: pending. Count the `REVIEW-LENS:` lines with no shard in rounds
  whose plan has shards, and the passes run again on a shard that already had
  a return.

### C-173 — Command lines in the texts are checked against the scripts' parsers

- **Change**: New `scripts/check_command_lines.py`, run in the `validate`
  job: it finds every plugin-script command line in the instruction texts
  and checks it against the parser the script builds (the script exists, the
  subcommand exists, each flag exists, flag and positional choices hold, and
  on a whole command the required arguments are present). It loads each
  script only up to `parse_args`, under an audit hook that refuses writes,
  sockets and processes. Lines it cannot judge sit in
  `check_command_lines.allow` with a reason; a stale entry fails. The older
  flag check in `check_docs.py` is removed, so the check has one owner. Six
  wrong command lines in the texts are corrected. Four scripts accept the
  form the sessions kept typing: `build_records.py checklist write` reads
  stdin by default and takes the dossier as a path, `flake_risk.py` takes
  `--root` and `--base`, `affected_literals.py importers` takes bare files,
  `dossier_edit.py replace` means `replace-section`.
- **Why**: In 16 runs the orchestrators made 430 `--help` calls and 74 calls
  that failed on usage (about 63 minutes). `checklist write` failed in 8 of
  the 16 runs because `phase-3` showed it without the required `--from-file`;
  `flake_risk.py` was called with `--root --base`, which it did not have (4
  failures, 557 s).
- **Hypothesis**: usage failures of plugin scripts per run fall to near zero
  and `--help` calls fall, because the texts state command lines that run.
- **Verify**: the lint passes on the tree (1512 command lines) and reports the
  six errors on the tree before the change; four wrong lines added to a copy
  of a text are each reported; selftests of the six changed scripts.
- **Result**: pending. Count usage failures and `--help` calls per script and
  per run in the next set of runs, against 74 and 430 in 16 runs.

### C-174 — Commits and merges are formatted by the scripts

- **Change**: `gate_commit.py` applies the gates file's `autofix:` command to
  the files of the commit before the gates run, and `merge_packages.py` to the
  owned files a merge brought in (it amends the merge commit with hooks off,
  and only while HEAD is still that commit). The command comes from the gates
  file, else from the new profile key `gates.autofix`. Only the files handed
  to the command are written or staged; a change seen elsewhere is reported
  and left as it is. A test file changed in more than layout prints
  `AUTOFIX-REWROTE-TEST:`. A contract commit is never formatted. The command
  runs in batches, in its own process group, under a timeout. New options:
  `gate_commit.py --autofix FILE` and `--format-only`, `merge_packages.py
  --gates FILE`. A gates file with a format gate and no command from either
  place gets a warning. The texts no longer tell a model to run the formatter.
- **Why**: In 16 runs the formatter was run by hand 142 times (about 63
  minutes), mostly after a commit or a merge was refused for layout only. The
  `autofix:` line ran only on test files in the round check, and a session
  wrote it into about one gates file in three.
- **Hypothesis**: where the profile key is set, hand formatter runs and
  layout-only refusals fall to near zero, with no change to what is committed
  other than layout.
- **Verify**: selftests of `gate_commit.py`, `merge_packages.py`,
  `run_gates.py`, `driver_common.py`, `repo_profile.py` in temporary
  repositories: a slow command with a second writer (the second writer's edits
  stay), a commit landing during the command (it is not amended), a hook that
  stages everything (nothing foreign enters the merge commit), 3000 files, a
  file name that starts with a dash, a command that outlives its timeout.
- **Result**: pending. Count hand formatter calls, layout-only gate failures,
  and the `AUTOFIX:`, `AUTOFIX: warning` and `AUTOFIX-REWROTE-TEST:` lines in
  the next runs.

### C-175 — One composing call seals, lints and hashes a wave

- **Change**: A `compose_payloads.py` call now seals the payloads it writes,
  runs the payload lint and the wave checks on them (the functions of
  `prepare_wave.py`, not a copy), records the hashes and writes the manifest
  (`<batch file>.manifest`, or `<out>.manifest` for one payload). It prints
  one line per payload: `ready kind=… sha256=… payload=…`, or `pending … fill:
  A,B` while fields are open, or `pending … needs: worktree <path>` when only
  the package worktree is missing. A failure prints one `FIX LIST` with every
  defect of every payload, its section and its repair. `--finish MANIFEST`
  seals and lints payloads whose fields were written afterwards. A batch file
  can carry field values. Two defects with one harmless repair are repaired
  (a relative path with one meaning, a sentinel that is no longer last); every
  isolation lint still fails. The texts show the one batch call per wave, and
  a correction or a later round gets its own batch file and manifest. The
  `GATES:` line is read through `driver_common.dossier_gates_file`.
- **Why**: In 16 runs, sealing was its own call 155 times (38 minutes), the
  hash was typed with `shasum` 125 times, 23 of 673 composing calls used
  `--batch`, and 134 of 974 composing calls failed a lint and were repeated.
- **Hypothesis**: separate `--seal` and `shasum` calls fall to near zero, most
  waves are composed with one batch call, and fewer composing calls are
  repeated after a lint failure.
- **Verify**: selftests of `compose_payloads.py` on real waves: the printed
  hash equals the file's and the one the spawn guard computes; a drifted
  integration excerpt is refused through the printed `--finish` command; a
  dossier handed to a blind author still fails with no `ready` line; a
  repeated `--out` is refused; an old-style sequence (compose, write fields,
  `--seal`, `prepare_wave.py`) still runs.
- **Result**: pending. Count `--seal` calls, `shasum` calls on payloads, the
  share of composing calls with `--batch` or `--finish`, and composing calls
  repeated within a wave, against the counts above.

### C-176 — Returns are read from a saved file, and workflow arguments come from the manifest

- **Change**: The SubagentStop hook saves each sub-agent's return in a
  directory of the machine outside every checkout, under a name made from the
  payload path; the read guards of the blind agents refuse that directory. The
  verify and keep wrappers of `phase4-wave.js` and `phase7-review.js` hand
  `verify_return.py` and `verify_wave.py` that file instead of pasting the
  text. A saved file is used only when its length and hash equal the text the
  workflow holds; otherwise the text is pasted as before and the result
  carries the warning `return-not-saved`. Both workflows also accept `args` of
  the form `{manifest, root, pluginRoot}`: one small-model agent runs
  `prepare_wave.py --emit-args`, which lints the manifest, runs the wave
  checks and derives every item; the workflow recomputes a length and hash
  over the relayed items and refuses a mismatch after one retry. The spawn
  guard reads the payloads from the manifest and refuses a manifest it cannot
  read. The explicit `args` forms keep working. The texts require a new
  manifest for every launch and every round.
- **Why**: In 16 runs, 251 wrapper agents pasted returns into heredocs (about
  1.0M output tokens, about 90 minutes), and the orchestrators typed workflow
  arguments by hand in 272 calls (557k characters) and searched their own
  transcripts for earlier arguments in 116 more.
- **Hypothesis**: the output of wrapper agents and the orchestrator output
  spent on workflow arguments fall sharply, the transcript searches for
  arguments stop, and no verdict of a verify step changes.
- **Verify**: the tests of the hook, the guards and both workflows under a
  stubbed runtime with the real scripts' output; selftests of
  `verify_return.py`, `verify_wave.py`, `prepare_wave.py` and the spawn guard;
  the hook's extraction compared with the returns of past transcripts; one
  real launches of both workflows in both argument forms on a small
  repository (verdicts as expected, both relays matched on the first try,
  kept documents equal to the returns).
- **Result**: pending. Count launches with `manifest`, argument characters per
  launch, `return-not-saved` warnings, `args relay` mismatch lines and refused
  launches in the next runs. In the real launches the shell pre-check of
  the session refused the keeper's heredoc of header lines and the fallback
  wrote the documents; that path is not counted as `return-not-saved`, so
  read the first review round of a runner for it.

### C-177 — Scripts write the noticed and proof-review lines, and a round's requests are listed by place

- **Change**: `verify_return.py --log-noticed` writes the `NOTICED:` lines of
  a return to the Build log when the launch carries the dossier, and the
  SubagentStop hook writes the `PROOF-REVIEW:` lines of a proof reviewer
  through `proof_run.py review-log`. The new `noticed_log.py` writes a
  `NOTICED:` line for a change request that is not fixed now and a
  `NOTICED-FIXED:` line for a named commit; it refuses a commit that is not
  in the change or does not change exactly the file the line names, and an id
  without its round. The new `review_groups.py` lists a round's change
  requests as proposed groups (same file, start line at most 8 lines after
  the group's first member), rules one request per command and further
  members only when the command names them, writes one ledger line and one
  `NOTICED:` line per request, and writes the round-1 fix document from the
  rulings. Ruling lines and `NOTICED:` lines carry the round, and the gate
  reads the round. Every writer of the dossier takes the append lock. The
  duplicate guard skips a line only when its place and whole text are equal.
- **Why**: In 16 runs the orchestrators typed about 350 of these lines by
  hand (170 `NOTICED:`, 101 `PROOF-REVIEW:`, 83 `NOTICED-FIXED:`), and the
  passes of a round overlap: 276 fixed review items were 167 distinct
  problems, each ruled on its own.
- **Hypothesis**: hand-typed `NOTICED:` and `PROOF-REVIEW:` lines fall to near
  zero where the launch carries the dossier; `NOTICED-FIXED:` lines come from
  one command; ruling commands per round fall by up to a quarter; no wrong
  line is written by a script.
- **Verify**: selftests of `noticed_log.py`, `review_groups.py`,
  `dossier_edit.py`, `fact_gate.py`, `verify_return.py`, `verify_wave.py`,
  `proof_run.py` and `check_crs.py`; tests of the hook and of
  `phase4-wave.js`; the grouping rule measured on 124 hand-judged requests of
  11 recorded rounds (46 of 56 duplicate pairs proposed together, 3 pairs of
  different problems proposed together, widest group 7 lines, at most 32
  rulings saved); an independent review that ran each command on wrong
  commits, repeated ids across rounds and different problems at one place.
- **Result**: pending. Count hand-typed lines, duplicate lines, ruling
  commands per round, proposed groups the orchestrator split, and lines a
  script wrote that were wrong or missing (target zero). Reviewer calls of
  the two fix commands pass no dossier yet, so their lines are still typed.

## Next measurement

The comparison is between two windows of
`ledger/optimisations/scripts/phase_model_cost.py` (C-161). A date is local
midnight.

| Window | From | To | What it holds |
|---|---|---|---|
| Before | 2026-12-08 | 2026-12-19T17:50:43+01:00 | The pipeline before C-139. Saved: `ledger/metrics/2026-12-20_checkpoint-before-c139.json` |
| Transition | 2026-12-19T17:50:43+01:00 | 2026-12-21 | Ten pulls of the checkout that the sessions load: nine on 2026-12-19 (C-139 to C-159) and one on 2026-12-20 (C-160, C-161). In neither window |
| After C-161 | 2026-12-21 | 2026-12-24T12:04:07+01:00 | C-139 to C-161 live. Saved: `ledger/metrics/2026-12-24_checkpoint-before-c162.json` |
| Transition | 2026-12-24T12:04:07+01:00 | 2026-12-25 | The pulls of C-162 to C-171 on 2026-12-24. In neither window |
| After C-171 | 2026-12-25 | open | C-162 to C-171 live |

```bash
python3 ledger/optimisations/scripts/phase_model_cost.py --since 2026-12-25 --no-dossiers \
  --summary ledger/metrics/<date>_after-c171.json \
  --compare ledger/metrics/2026-12-24_checkpoint-before-c162.json
```

The saved file of 2026-12-24 is the baseline for C-162 to C-171, and the saved
file of 2026-12-20 stays the baseline for C-139 to C-161 (compare the two
saved files for those). The window of the 2026-12-24 file is 3.5 days long, so
its complete runs are the ones that ended quickly: compare the phases, and
Phase 7 first, since C-162 to C-171 act on the review, its fix rounds and the
rounds after it. The time numbers of those entries (active minutes per phase,
review rounds, requests per round, the wall time of a fix wave) are not in
this tool's output: each entry's **Result** names the count to take from the
run records.

Run it when the after window holds 20 complete runs of a command or more:
about a week at the rate of the baseline. The tool marks a line with fewer
than 5 runs. Read these rules with the output:

- The saved file is the baseline. Do not measure the before window again in
  its place: a phase run that was open at the end of the window and goes on
  later becomes a cut one, so a later measurement of the same window gives
  less.
- Compare the medians of a phase run and of a complete run, not the totals.
  The two windows do not hold the same dossiers.
- A window shorter than a run is long holds mostly the runs that end
  quickly. Compare the phases first. Compare the complete runs only when the
  after window is about as long as the before window (11.7 days), or say
  that its median is too low.
- Read the lines of the orchestrator alone first: most changes of C-139 to
  C-160 act on the responses of the orchestrator.
- The comparison says first when the two sides do not have the same prices
  or the same last phase, or hold responses of a model with no price.
  Explain such a line before a number is credited to a change.
- The model of a phase changed in this period (C-144, C-146, C-150). Read
  `by_model` of both summaries before a dollar number is credited to another
  change. The responses for each phase run do not depend on the price.
- A phase run that a window cuts is in neither number. A dossier that began
  before 2026-12-21 is not a complete run of the after window.
- A runner process that started before the last pull keeps the runner code
  that it loaded until it exits. Twelve were alive at that pull. The
  sessions that such a process starts load the files on disk.
- Quality is not in these numbers. Add `--root <repository>` and leave out
  `--no-dossiers` for the rework lines of each build log.

Fill the **Result** of C-139 to C-160 from the comparison of the two saved files, and of C-162 to C-171 from the new window.

### Earlier note (opencode host, October 2026)

After the next runs, from the time the C-108–C-111 merge is pulled into the
checkout opencode loads (restart opencode first):

```bash
python3 scripts/token_report.py --since <pull time> --json ledger/metrics/<date>_after-c108.json \
  --compare ledger/metrics/2026-10-14_after-pr105-plugins-interim.json
```

Fill the **Result** of C-108–C-110 from that output, and the final results of
C-101–C-107 once W-092 and W-104 have finished (re-run the interim window with
`--until <pull time>`). Overall so far: credits per orchestrator run 26.6k
(Sept 28) → 14.4k (interim, runs unfinished).
