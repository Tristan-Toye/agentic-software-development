// Owner-questions server: store, API, page and the Slack envelope handlers (no network, no Slack).
// Run: bun --no-install shared/test/questions-server.test.ts
import { mkdtempSync, existsSync, readdirSync, mkdirSync, readFileSync, writeFileSync, appendFileSync, rmSync, realpathSync, utimesSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { appendOwner, cut, parseQuestion, readAll, writeSidecar, idForThread, AnsweredError } from "../questions/store.ts"
import { channelNameFor, interpretEnvelope, isDuplicate, runSocket, questionBlocks, replyKind } from "../questions/slack.ts"
import { remindersDue } from "../questions/server.ts"
import { undecidedDeferred, parseFrontMatter, lastPhase, stagePhase, lastLine, buildLog, pickDossiers, pickDossiersByRepo, questionRepo, viewFor, tailTranscript, transcriptCwd, loadPhaseNames, phaseNameOf, isRunning, answeredBy, repoLabel, parseDeferred, readDeferredRecord, deferredSince, parseReportTable, withReport, withBranchCopies, isBuildBranch, readDossier, activityOf, toolLabel, linkPlannedItems, deferredSources, withOwnerRulings, ownerRulingsFile } from "../questions/runs.ts"
import { prNumberOf, prFieldNumber, prFieldNumbers, dossiersOnMerges, stubStage, stubState, recordFile, openStubs, stubMembers, inBatch, dossierBatch, acceptingStubFor, planStubFor, briefBatch, outsideStubPrs, fetchStubRefs, stubBranches } from "../questions/stubs.ts"
import { slackMessageFor, pendingSlack } from "../questions/runslack.ts"
import { canIntegrate, integrationPhase, integrationStopped, markIntegrating, readIntegrate, readUpdates, readRunner, summaryOf, renderMarkdown, readConversation, readBlocks, checkRule, runnerActive } from "../questions/runstore.ts"
import { blockedTarget } from "../claude/permission-denied.ts"
import { mergeSpawns, inTimeline } from "../questions/timeline.ts"
import { nextMerges, dossierOfPr, freshMerges, readMergedPrs, writeMergedPrs, touchMergeWake, mergeWakeFile } from "../questions/merges.ts"
import { agentCounts, runStatusText, statusBlocks, openerBlocks } from "../questions/runstatus.ts"
import { mergeTimeline, parseRecord, logEntries, classify, groupByPhase, nowPanel, splitSections, commandStep } from "../questions/timeline.ts"
import { blockedByOf, controlsFor, isPrBlocker, prBlockerStatus, resolveTicketBlockers, runTarget } from "../questions/controls.ts"
import { readAccounts, setAccountRepos } from "../questions/accounts.ts"
import { execFileSync } from "node:child_process"
import { planningRuns, planningRunsAsync } from "../questions/planning.ts"
import { branchedWork, flowsOf, flowViews, setFlow } from "../questions/deliveryflows.ts"
import { trustOf } from "../questions/trustreport.ts"
import { argvFor, autoWorkMode, autoWorkOn, buildFacts, eagerMergeOn, factsOn, markMerged, readAutoState, viewsFor } from "../questions/autowork.ts"

let failed = 0
function check(name: string, ok: boolean, detail = ""): void {
  if (!ok) failed++
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : ` ${detail}`}`)
}

{
  const log = ["DEFERRED: 3 — sources: own reads", "- D-1 bug Retry ignores 429 — src/a.rs:40 — high — out of scope", "- D-2 ssot Two timeouts — src/b.rs:9 — low — later",
    "- D-3 architecture Split the planner — src/p.rs:1 — medium — too big", "- D-1 bug duplicate line wins nothing — x — y — z",
    "DEFERRED-TRIAGE: D-3 → dossier — crosses the planner contract; seed: /plan W-1 D-3", "DEFERRED-TRIAGE: D-1 → direct — honour Retry-After",
    "DEFERRED-FIX: PR https://github.com/o/r/pull/9 — fixed 1, to dossier 1", "DEFERRED-FIXED: D-1 abc1234"].join("\n")
  const pd = parseDeferred(log)
  check("deferred: ledger items, first line per id, states and the stacked PR",
    pd.items.length === 3 && pd.items[0].title === "Retry ignores 429" && pd.items[0].loc === "src/a.rs:40" && pd.items[0].state === "fixed" && pd.items[0].note === "abc1234"
    && pd.items[1].state === "open" && pd.items[2].state === "dossier" && pd.pr === "https://github.com/o/r/pull/9", JSON.stringify(pd))
  const dl = (tail: string[]) => parseDeferred(["- D-1 bug a — f:1 — low — x", "- D-2 bug b — f:2 — low — y", "- D-3 bug c — f:3 — low — z",
    "DEFERRED-TRIAGE: D-1 → direct — fix a", "DEFERRED-TRIAGE: D-2 → direct — fix b", "DEFERRED-TRIAGE: D-3 → direct — fix c", ...tail].join("\n")).items.map((i) => `${i.id}:${i.state}:${i.note}`).join(" ")
  check("deferred: a commits summary closes each item it names with its sha",
    dl(["- DEFERRED-FIX: commits — D-2 817cf9b5, D-1 545dfe3f + b582af0f (bench stub)"]) === "D-1:fixed:545dfe3f+b582af0f D-2:fixed:817cf9b5 D-3:fixing:fix c", dl(["- DEFERRED-FIX: commits — D-2 817cf9b5, D-1 545dfe3f + b582af0f (bench stub)"]))
  check("deferred: a PR line whose fixed count covers every item still being fixed closes them in that PR; a short count does not",
    dl(["- DEFERRED-FIX: PR https://github.com/o/r/pull/9 — fixed 3, to dossier 0"]).split(/ (?=D-)/).every((x) => x.endsWith(":fixed:in PR #9"))
    && dl(["- DEFERRED-FIX: PR https://github.com/o/r/pull/9 — fixed 2, to dossier 0"]).includes("D-3:fixing"), dl(["- DEFERRED-FIX: PR https://github.com/o/r/pull/9 — fixed 3"]))
  check("phase: a phase named mid-sentence is not progress; a line-start marker is", lastPhase("- OWNER-RULING: draft PR at Phase 6 yes\n- Phase 2 closed: contract committed\nnotes about Phase 7") === "2" && lastPhase("PHASE 9: synced") === "9")
check("phase: the newest stage line wins", stagePhase([{ kind: "update", text: "Phase 6 soon" }, { kind: "stage", stage: "Phase 2 — contract", text: "x" }, { kind: "stage", stage: "Phase 1 — gates", text: "y" }]) === "2")
{
  const st = (stage: string) => ({ kind: "stage", stage, text: "" }), start = (cmd: string) => ({ kind: "runner", stage: "0", text: `start /${cmd} W-1 in /r` })
  check("phase: a re-plan's stages after a build are not build phases (W-013: /plan Phase 8 read as /work-on Phase 8)",
    stagePhase([start("work-on"), st("Phase 8 — plan: report"), start("plan"), st("Phase 2 — contract"), start("work-on")]) === null)
  check("phase: only the latest /work-on run counts; another command's stages are skipped",
    stagePhase([st("Phase 3 — Fix-deferred — Step 2"), start("fix-deferred"), st("Phase 9 — PR"), start("work-on")]) === "9"
    && stagePhase([st("Phase 4 — wave 1"), start("work-on"), st("Phase 9 — PR"), start("work-on")]) === "4")
  check("phase: a restarted /work-on run with no stage yet shows the phase its earlier run reached; a log with no start line keeps its newest stage; nothing recorded is empty",
    stagePhase([start("work-on"), st("Phase 6 — tests"), start("work-on")]) === "6" && stagePhase([start("work-on"), start("fix-deferred")]) === ""
    && stagePhase([st("Phase 5 — x")]) === "5" && stagePhase([]) === "")
}
{
  const rep = "## Deferred issues — W-9\n\n| ID | Kind | Title | Risk | Origin | Contract | Effort |\n|---|---|---|---|---|---|---|\n| D-1 | latent-bug | Make `x` cover links | medium | new | external | M |\n| D-3 | ssot | Fix doc | low | old | none | S |\n\n| other | table |\n|---|---|\n| D-9 | x |\n"
  const t = parseReportTable(rep)
  check("deferred report: the summary table by its header names", t.size === 2 && t.get("D-1")?.contract === "external" && t.get("D-1")?.effort === "M" && t.get("D-1")?.title === "Make x cover links" && t.get("D-3")?.risk === "low")
  const wr = withReport(parseDeferred("- D-1 bug a — f:1 — low — x\n- D-2 friction b — f:2 — low — y").items, rep)
  check("deferred report: ledger items gain contract and effort; the rest is not product code", wr[0].contract === "external" && wr[0].inReport === true && wr[1].inReport === false && withReport(wr, "")[1].inReport === false)
}
{
  const led = parseDeferred("- D-1 bug a — f:1 — low: x — y — contract: external — effort: M\n- D-2 friction b — f:2 — medium — z — contract: internal: the pool seam — effort: s (minutes)\n- D-3 style c — f:3 — low — w").items
  check("deferred: ledger lines carry contract and effort, kept out of the why", led[0].contract === "external" && led[0].effort === "M" && led[0].why === "y" && led[0].risk === "low: x" && led[1].contract === "internal" && led[1].effort === "S" && led[1].why === "z" && led[2].contract === undefined && led[2].effort === undefined)
  const rep2 = "| ID | Kind | Title | Risk | Origin | Contract | Effort |\n|---|---|---|---|---|---|---|\n| D-1 | bug | a | low | new | none | S |\n"
  const wr2 = withReport(led, rep2)
  check("deferred: the report supersedes the ledger's contract and effort; items it lacks keep theirs", wr2[0].contract === "none" && wr2[0].effort === "S" && wr2[1].contract === "internal" && wr2[1].effort === "S" && wr2[1].inReport === false)
}
{
  // The structured record is the source of the items; the log still layers events; no record falls back to the log.
  const dir = mkdtempSync(join(tmpdir(), "defrec-"))
  mkdirSync(join(dir, "dossiers"), { recursive: true }); mkdirSync(join(dir, "deferred"), { recursive: true })
  const dossier = join(dir, "dossiers", "W-7.md")
  writeFileSync(join(dir, "deferred", "W-7.yaml"), JSON.stringify({ items: [
    { id: "D-1", evidence: "a.py:4 ignores 429", fix: "back off", boundary: "none", blast_radius: "one package", state: "open", note: "effort: M" },
    { id: "D-2", evidence: "b.py:9 dup", fix: "share it", boundary: "internal: seam", blast_radius: "wide", state: "wontfix" }], sources: ["own reads"] }))
  const rec = readDeferredRecord(dossier, "W-7")
  check("deferred record: items map evidence, fix, boundary, blast radius, effort and state", rec !== null && rec.length === 2 && rec[0].title === "a.py:4 ignores 429" && rec[0].why === "back off" && rec[0].risk === "one package" && rec[0].contract === "none" && rec[0].effort === "M" && rec[1].state === "deprecated" && rec[1].contract === "internal")
  const layered = parseDeferred("- D-1 bug stale ledger line — f:1 — low — x\n- DEFERRED-FIXED: D-1 abc1234", rec)
  check("deferred record: the record wins over a ledger line, and log events still apply", layered.items.length === 2 && layered.items[0].title === "a.py:4 ignores 429" && layered.items[0].state === "fixed" && layered.items[0].note === "abc1234")
  check("deferred record: no record is null, and the log parse is the fallback", readDeferredRecord(join(dir, "dossiers", "W-8.md"), "W-8") === null && parseDeferred("- D-1 bug a — f:1 — low — x", null).items.length === 1)
  writeFileSync(join(dir, "deferred", "W-9.yaml"), JSON.stringify({ items: [], sources: ["own reads"] }))
  {
    const tri = parseDeferred(["- D-5 flake C.21 fails under load — f:1 — low — x", "- DEFERRED-TRIAGE: D-5 → direct — remove the timing dependence",
      "- DEFERRED-ASKED: D-5 repo.W-162.Q2", "- DEFERRED-RULING: D-5 — owner chose C, leave open (no timing dependence found)",
      "- DEFERRED-FIX: PR https://github.com/o/r/pull/614 — fixed 8, to dossier 0"].join("\n"), null).items[0]
    check("deferred: a leave-open ruling after a direct triage drops the item, the ruling its reason", tri.state === "deprecated" && /leave open/.test(tri.ruling ?? "") && /leave open/.test(tri.note), tri)
  }
  check("deferred record: items [] is an empty list, not a fallback", readDeferredRecord(join(dir, "dossiers", "W-9.md"), "W-9")?.length === 0)
  // The dossier read from a branch or another worktree: the record in the main checkout still counts (W-174, W-119).
  const mainCo = mkdtempSync(join(tmpdir(), "drmain-")); mkdirSync(join(mainCo, ".discovery", "deferred"), { recursive: true })
  writeFileSync(join(mainCo, ".discovery", "deferred", "W-7.yaml"), JSON.stringify({ items: [{ id: "D-1", evidence: "e", fix: "f", boundary: "none", blast_radius: "low", state: "fixed" }, { id: "D-3", evidence: "e3", fix: "f3", boundary: "none", blast_radius: "low", state: "open" }], sources: [] }))
  const viaGit = readDeferredRecord(`git:${mainCo}::fix/W-7-deferred::.discovery/dossiers/W-7.md`, "W-7", mainCo)
  check("deferred record: a git: dossier path reads the main checkout's record", viaGit?.length === 2 && viaGit[0].state === "fixed" && viaGit[1].id === "D-3")
  check("deferred record: a worktree without a record falls back to the main checkout's", readDeferredRecord(join(mainCo, "elsewhere", "dossiers", "W-7.md"), "W-7", mainCo)?.length === 2)
  utimesSync(join(dir, "deferred", "W-7.yaml"), new Date(1e12), new Date(1e12))
  const both = readDeferredRecord(dossier, "W-7", mainCo)
  check("deferred record: with a copy in both places the newer one wins", both?.length === 2 && both[1].id === "D-3")
  rmSync(mainCo, { recursive: true, force: true })
  rmSync(dir, { recursive: true, force: true })
}
{
  const ah = mkdtempSync(join(tmpdir(), "acct-"))
  mkdirSync(join(ah, "u")); mkdirSync(join(ah, "m"))
  writeFileSync(join(ah, "accounts.json"), JSON.stringify({ accounts: [{ name: "a", dir: join(ah, "m") }, { name: "b", dir: join(ah, "x") }] }))
  writeFileSync(join(ah, "m", ".claude.json"), JSON.stringify({ oauthAccount: { emailAddress: "a@x.test", organizationName: "Org A" } }))
  const now = Date.parse("2026-11-04T12:00:00Z")
  writeFileSync(join(ah, "state.json"), JSON.stringify({ a: { limited_until: now / 1000 + 3600 } }))
  writeFileSync(join(ah, "u", "b.json"), JSON.stringify({ ts: "2026-11-04T11:59:00Z", windows: { five_hour: { used_percentage: 9, resets_at: now / 1000 + 600, status: "allowed" }, seven_day: { used_percentage: 40, resets_at: now / 1000 - 60, status: "allowed" } } }))
  const env0 = { a: process.env.ASD_ACCOUNTS, s: process.env.ASD_ACCOUNT_STATE, u: process.env.ASD_USAGE_DIR }
  process.env.ASD_ACCOUNTS = join(ah, "accounts.json"); process.env.ASD_ACCOUNT_STATE = join(ah, "state.json"); process.env.ASD_USAGE_DIR = join(ah, "u")
  const acs = readAccounts([{ key: "r.W-1", account: "b" }, { key: "r.W-2", account: "a" }], now)
  check("accounts: login, limit, next account, windows (a passed reset is unknown), runs per account",
    acs.length === 2 && acs[0].email === "a@x.test" && acs[0].limitedUntil !== "" && !acs[0].next && acs[1].next && acs[1].fiveHour?.usedPct === 9 && acs[1].week?.usedPct === null && acs[1].week?.status === "reset" && acs[0].fiveHour === null && acs[1].runs.join() === "r.W-1" && acs[0].runs.join() === "r.W-2", JSON.stringify(acs))
  writeFileSync(join(ah, "state.json"), "{}")
  writeFileSync(join(ah, "accounts.json"), JSON.stringify({ accounts: [{ name: "a", dir: join(ah, "m"), repos: ["alpha", " beta "] }, { name: "b", dir: join(ah, "x"), repos: [] }, { name: "c", dir: join(ah, "y"), repos: "gamma" }] }))
  const rs = readAccounts([], now)
  check("accounts: repos is read (a list or one name; an empty list is none), and next is an open account, not the first reserved one",
    rs[0].repos?.join() === "alpha,beta" && rs[1].repos === undefined && rs[2].repos?.join() === "gamma" && !rs[0].next && rs[1].next && !rs[2].next, JSON.stringify(rs))
  writeFileSync(join(ah, "accounts.json"), JSON.stringify({ accounts: [{ name: "a", dir: join(ah, "m"), repos: ["alpha"] }] }))
  check("accounts: with every account reserved, next is still the first usable one", readAccounts([], now)[0].next === true)
  const regFile = join(ah, "accounts.json")
  writeFileSync(regFile, JSON.stringify({ note: "kept", accounts: [{ name: "a", dir: join(ah, "m"), email: "a@x.test", repos: ["alpha"] }, { name: "b", dir: join(ah, "x") }] }))
  const set1 = setAccountRepos("b", [" beta ", "gamma", "beta", ""], regFile), after1 = JSON.parse(readFileSync(regFile, "utf8"))
  check("accounts: setAccountRepos reserves one account (trimmed, once each) and keeps every other key of the file",
    "ok" in set1 && set1.repos.join() === "beta,gamma" && after1.accounts[1].repos.join() === "beta,gamma" && after1.note === "kept" && after1.accounts[0].email === "a@x.test" && after1.accounts[0].repos.join() === "alpha" && readAccounts([], now)[1].repos?.join() === "beta,gamma", JSON.stringify(after1))
  const set2 = setAccountRepos("a", [], regFile)
  check("accounts: an empty list removes the reservation", "ok" in set2 && !("repos" in JSON.parse(readFileSync(regFile, "utf8")).accounts[0]) && readAccounts([], now)[0].repos === undefined)
  const before = readFileSync(regFile, "utf8")
  const refusals = [setAccountRepos("zzz", ["alpha"], regFile), setAccountRepos("a", ["../etc"], regFile), setAccountRepos("a", ["a b"], regFile), setAccountRepos("a", "alpha", regFile), setAccountRepos("a", [1], regFile), setAccountRepos("a", ["alpha"], join(ah, "none.json"))]
  check("accounts: an unknown account, a name that is no repository name, a non-list and a missing file are refused, and nothing is written",
    refusals.every((r) => "error" in r) && refusals.map((r) => ("error" in r ? r.status : 0)).join() === "404,400,400,400,400,404" && readFileSync(regFile, "utf8") === before && !existsSync(join(ah, "none.json")), JSON.stringify(refusals))
  for (const [k, v] of [["ASD_ACCOUNTS", env0.a], ["ASD_ACCOUNT_STATE", env0.s], ["ASD_USAGE_DIR", env0.u]] as const) { if (v === undefined) delete process.env[k]; else process.env[k] = v }
  rmSync(ah, { recursive: true, force: true })
}
{
  const U2 = (ts: string, kind: string, text: string, extra: object = {}) => ({ ts, kind, text, ...extra }) as any
  const ups = [U2("2026-11-04T09:20:00Z", "stage", "triage done", { stage: "Fix-deferred — reusing Phase 7 fix machinery" }), U2("2026-11-04T09:16:00Z", "update", "Started fixing W-1's deferred issues."),
    U2("2026-11-04T09:15:07Z", "runner", "start /fix-deferred W-1 in /r"), U2("2026-11-04T07:24:24Z", "stage", "PR ready", { stage: "Phase 9 — PR" }), U2("2026-11-04T07:00:00Z", "stage", "x", { stage: "Phase 8 — ADRs" })]
  const secs = splitSections(mergeTimeline({ updates: ups, questions: [] }))
  const impl = groupByPhase(secs[0].entries), fd = groupByPhase(secs[1].entries, "Started")
  check("timeline: a fix-deferred run is a tab of its own; the dossier's phases stay in Implement dossier", secs.length === 2 && secs[0].label === "Implement dossier" && secs[1].cmd === "fix-deferred" && secs[1].label === "Fix deferred issues"
    && impl.map((x) => x.label).join("|") === "Phase 9|Phase 8" && fd.map((x) => x.label).join("|") === "Step 4 — Fix, test first|Started" && fd[1].items.some((i: any) => i.entry?.text === "Started fixing W-1's deferred issues."), JSON.stringify([impl.map((x) => x.label), fd.map((x) => x.label)]))
  const secs2 = splitSections(mergeTimeline({ updates: [U2("2026-11-04T10:00:00Z", "stage", "y", { stage: "Phase 9 — PR again" }), U2("2026-11-04T09:59:00Z", "runner", "start /work-on W-1 in /r"), ...ups], questions: [] }))
  check("timeline: a /work-on run after a fix-deferred run goes back to Implement dossier", groupByPhase(secs2[0].entries)[0].label.startsWith("Phase 9") && secs2[1].entries.every((e) => e.cmd === "fix-deferred"), JSON.stringify(groupByPhase(secs2[0].entries).map((x) => x.label)))
  check("timeline: fix-deferred steps by number, else by their words", commandStep("fix-deferred", "Fix-deferred — Step 3 — The stacked branch")?.n === 3 && commandStep("fix-deferred", "Phase 7 — Fix-deferred: review fixed, waiting on Q22")?.n === 5
    && commandStep("fix-deferred", "Phase 2 — Fix-deferred — Triage")?.n === 2 && commandStep("fix-deferred", "Phase 6 — Fix-deferred — The pull request")?.n === 6 && commandStep("fix-deferred", "Phase 7 — Fix-deferred: triage and payloads")?.n === 2 && commandStep("work-on", "x") === null)
  const ups3 = [U2("2026-11-04T12:00:00Z", "runner", "start /fix-deferred W-1 in /r"), ...ups]
  check("timeline: a restarted fix-deferred run carries on in its tab", splitSections(mergeTimeline({ updates: ups3, questions: [] })).length === 2)
}
{
  const bd = mkdtempSync(join(tmpdir(), "blk-"))
  const L = (o: any) => JSON.stringify({ kind: "update", auto: true, ...o })
  writeFileSync(join(bd, "r.W-1.jsonl"), [L({ ts: "1", event: "blocked", tool: "Bash", target: "ssh vm rebuild", reason: "[Shared infra]", tool_use_id: "t1" }), L({ ts: "2", event: "blocked", tool: "Bash", target: "ssh vm rebuild", reason: "again", tool_use_id: "t2" }),
    L({ ts: "3", event: "blocked", tool: "Bash", target: "cat secret", reason: "x", tool_use_id: "t3" }), L({ ts: "4", event: "block-ruling", tool_use_id: "t3", scope: "deny", target: "cat secret" }), JSON.stringify({ ts: "5", kind: "update", text: "note" })].join("\n") + "\n")
  const bks = readBlocks("r.W-1", bd)
  check("blocks: unruled refusals, newest first, one per target; a ruled one is gone", bks.length === 1 && bks[0].id === "t2" && bks[0].reason === "again")
  appendFileSync(join(bd, "r.W-1.jsonl"), L({ ts: "6", event: "block-ruling", tool_use_id: "t2", scope: "always", target: "ssh vm rebuild" }) + "\n")
  check("blocks: an always-allow ruling clears every refusal of that target", readBlocks("r.W-1", bd).length === 0)
  // A refusal from an earlier stage process is not open: the runner's (python) line format, with spaces.
  writeFileSync(join(bd, "r.W-2.jsonl"), [L({ ts: "1", event: "blocked", tool: "Bash", target: "docker compose build", reason: "x", tool_use_id: "s1" }),
    JSON.stringify({ ts: "2", kind: "runner", text: "stage 6 start", stage: "6" }, null, 1).replace(/\n\s*/g, " "),
    L({ ts: "3", event: "blocked", tool: "Bash", target: "ssh vm", reason: "y", tool_use_id: "s2" })].join("\n") + "\n")
  const b2 = readBlocks("r.W-2", bd)
  check("blocks: only the current stage process's refusals are open", b2.length === 1 && b2[0].id === "s2", JSON.stringify(b2))
  appendFileSync(join(bd, "r.W-2.jsonl"), JSON.stringify({ ts: "4", kind: "runner", text: "start /fix-deferred W-2 in /r" }) + "\n")
  check("blocks: a restarted run starts with none", readBlocks("r.W-2", bd).length === 0)
  writeFileSync(join(bd, "r.W-3.jsonl"), L({ ts: "1", event: "blocked", tool: "Bash", target: "rtk read x", reason: "Classifier unavailable", tool_use_id: "c1" }) + "\n")
  check("blocks: a refusal because the classifier was unavailable is no blocker", readBlocks("r.W-3", bd).length === 0)
  rmSync(bd, { recursive: true, force: true })
  check("blocks: a rule must be narrow", checkRule("Bash(ssh vm-test *)") === "" && checkRule("Bash(*)") !== "" && checkRule("Bash(python3 *)") !== "" && checkRule("Bash(python3 scripts/x.py --y)") === "" && checkRule("ssh x") !== "" && checkRule("Read(/etc/x)") === "")
  check("blocks: the hook records the exact command, a path, else the input", blockedTarget("Bash", { command: "ssh vm x" }) === "ssh vm x" && blockedTarget("Write", { file_path: "/a/b" }) === "/a/b" && blockedTarget("X", { a: 1 }) === '{"a":1}')
}
check("branches: a build branch names the id in any case; plan, stub and trunk branches never do", isBuildBranch("feat/w-130-x", "W-130") && isBuildBranch("origin/feat/W-128-a", "W-128") && isBuildBranch("fix/W-12-deferred", "W-12") && !isBuildBranch("feat/W-1300-x", "W-130") && !isBuildBranch("plan/W-130-x", "W-130") && !isBuildBranch("origin/stub/W-130", "W-130") && !isBuildBranch("development", "W-130"))
{
  const g = mkdtempSync(join(tmpdir(), "brc-"))
  const git = (...a: string[]) => execFileSync("git", ["-C", g, "-c", "user.email=t@x.invalid", "-c", "user.name=t", ...a], { stdio: "pipe" })
  mkdirSync(join(g, ".discovery", "dossiers"), { recursive: true })
  const f = join(g, ".discovery", "dossiers", "W-5-x.md")
  writeFileSync(f, "---\nid: W-5\nstatus: ready\n---\n# W-5\n")
  git("init", "-q", "-b", "development"); git("add", "-A"); git("commit", "-q", "-m", "base")
  git("checkout", "-q", "-b", "feat/w-5-x")
  writeFileSync(f, "---\nid: W-5\nstatus: done\npr: 7\n---\n# W-5\n## Build log\n- one\n- two\n- D-1 bug a — f:1 — low — x\n")
  git("commit", "-q", "-am", "done"); git("checkout", "-q", "development")
  const picked = await withBranchCopies(g, pickDossiers([g]))
  check("branches: a finished build's branch copy replaces the checkout's older one", picked.length === 1 && picked[0].front.status === "done" && picked[0].branch === "feat/w-5-x" && picked[0].file.startsWith("git:") && readDossier(picked[0].file).includes("status: done") && readDossier(f).includes("status: ready"))
  rmSync(g, { recursive: true, force: true })
}
check("branches: a declared branch: field makes a name without the id the build branch, with or without origin/", isBuildBranch("docs/harness2-ingest", "W-199", "docs/harness2-ingest") && isBuildBranch("origin/docs/harness2-ingest", "W-199", "docs/harness2-ingest") && isBuildBranch("docs/harness2-ingest", "W-199", "origin/docs/harness2-ingest") && !isBuildBranch("docs/other", "W-199", "docs/harness2-ingest") && !isBuildBranch("docs/harness2-ingest", "W-199") && !isBuildBranch("stub/x", "W-199", "stub/x") && isBuildBranch("feat/w-199-x", "W-199", "docs/harness2-ingest"))
{
  const g = mkdtempSync(join(tmpdir(), "brd-"))
  const git = (...a: string[]) => execFileSync("git", ["-C", g, "-c", "user.email=t@x.invalid", "-c", "user.name=t", ...a], { stdio: "pipe" })
  mkdirSync(join(g, ".discovery", "dossiers"), { recursive: true })
  const f = join(g, ".discovery", "dossiers", "W-199-x.md")
  writeFileSync(f, "---\nid: W-199\nstatus: ready\nbranch: docs/harness2-ingest\npr: null\n---\n# W-199\n")
  git("init", "-q", "-b", "development"); git("add", "-A"); git("commit", "-q", "-m", "base")
  git("checkout", "-q", "-b", "docs/harness2-ingest")
  writeFileSync(f, "---\nid: W-199\nstatus: done\nbranch: docs/harness2-ingest\npr: https://github.com/o/r/pull/597\n---\n# W-199\n## Build log\n- one\n- two\n")
  git("commit", "-q", "-am", "done"); git("checkout", "-q", "development")
  const picked = await withBranchCopies(g, pickDossiers([g]))
  check("branches: a dossier's declared branch: (no id in the name) supplies its finished copy", picked.length === 1 && picked[0].front.status === "done" && picked[0].branch === "docs/harness2-ingest" && picked[0].front.branch === "docs/harness2-ingest")
  rmSync(g, { recursive: true, force: true })
}
{
  const cd = mkdtempSync(join(tmpdir(), "conv-"))
  const L = (o: any) => JSON.stringify(o)
  writeFileSync(join(cd, "r.W-1.jsonl"), [L({ ts: "2026-11-04T07:24:24Z", kind: "update", text: "W-1 is done; PR ready." }), L({ ts: "2026-11-04T07:24:25Z", kind: "update", auto: true, text: "log: x" }), L({ ts: "2026-11-04T07:24:32Z", kind: "runner", text: "stage 9 end" }), L({ ts: "2026-11-04T07:26:06Z", kind: "update", text: "Deferred report ready" }), L({ ts: "2026-11-04T07:26:30Z", kind: "runner", text: "done" })].join("\n") + "\n")
  const c0 = readConversation("r.W-1", true, cd)
  check("conversation: an older run's reply is the agent's last note before its last stage end", c0.result?.text === "W-1 is done; PR ready." && c0.chat.length === 0 && !c0.busy && readConversation("r.W-1", false, cd).result === null)
  appendFileSync(join(cd, "r.W-1.jsonl"), [L({ ts: "2026-11-04T08:00:00Z", kind: "result", text: "All done.", command: "work-on" }), L({ ts: "2026-11-04T07:59:00Z", kind: "chat", from: "owner", text: "old" }), L({ ts: "2026-11-04T08:01:00Z", kind: "chat", from: "owner", text: "why?" }), L({ ts: "2026-11-04T08:02:00Z", kind: "chat", from: "agent", text: "because" })].join("\n") + "\n")
  writeFileSync(join(cd, "r.W-1.chat.json"), JSON.stringify({ state: "thinking", pid: 4242 }))
  const c1 = readConversation("r.W-1", true, cd, (pid) => pid === 4242)
  check("conversation: the result line wins, chat after it in order, busy while the chat pid lives", c1.result?.text === "All done." && c1.chat.map((x) => x.from + ":" + x.text).join() === "owner:why?,agent:because" && c1.busy && !readConversation("r.W-1", true, cd, () => false).busy)
  check("conversation: chat and result lines stay out of the update stream", readUpdates("r.W-1", cd).every((u) => u.kind !== ("chat" as any)) && readUpdates("r.W-1", cd).length === 5)
  rmSync(cd, { recursive: true, force: true })
}
{
  const pd = parseDeferred("- D-1 bug a — f:1 — low — x\n- D-2 bug b — f:2 — low — y\n- D-3 bug c — f:3 — low — z\n- DEFERRED-FIX: branch fix/W-1-deferred on feat/w-1 @ abc\n- DEFERRED-TRIAGE: D-1 → direct — extract it\n- DEFERRED-TRIAGE: D-2 → direct — rename\n- DEFERRED-FIXED: D-2 1234567\n- DEFERRED-FIX: PR https://x/pull/429 — fixed 1, to dossier 0")
  check("deferred: a direct triage is being fixed until its FIXED line; the fix branch and PR are read", pd.items[0].state === "fixing" && pd.items[0].note === "extract it" && pd.items[1].state === "fixed" && pd.items[2].state === "open" && pd.branch === "fix/W-1-deferred" && pd.pr === "https://x/pull/429")
}
{
  const pr = parseDeferred("- D-2 gap a — f:1 — low — x\n- D-9 perf b — f:2 — low — y\n- D-4 bug c — f:3 — low — z\n- QUESTION: r.W-1.Q6 — D-2 dossier, fix here or leave open\n- QUESTION: r.W-1.Q13 — D-9 dossier, fix here or leave open\n- DEFERRED-ASKED: D-4 r.W-1.Q20\n- OWNER-RULING (2026-11-04): r.W-1.Q6 — D-2 stays open\n- OWNER-RULING (2026-11-04): r.W-1.Q13 — D-9 measure it now and come back to the owner").items
  check("deferred: questions and rulings — dropped by the owner, worked on after another ruling, asked and waiting", pr[0].state === "deprecated" && pr[0].note.includes("stays open") && pr[0].question === "r.W-1.Q6" && pr[1].state === "fixing" && pr[1].note.includes("measure it now") && pr[2].question === "r.W-1.Q20" && pr[2].state === "open")
}
check("deferred: dropped items are deprecated, a dossier link names the new dossier", (() => { const x = parseDeferred("- D-1 bug a — f:1 — low — x\n- D-2 bug b — f:2 — low — y\nDEFERRED-DROPPED: D-1 — code removed\nDEFERRED-DOSSIER: D-2 → W-150").items; return x[0].state === "deprecated" && x[0].note === "code removed" && x[1].state === "dossier" && x[1].dossier === "W-150" })())
check("deferred: old dossiers are ignored unless the runner ran them", !deferredSince("2026-10-20", null) && deferredSince("2026-11-03", null) && deferredSince("2026-10-01", { state: "done" }))
check("deferred: an item marked RESOLVED in place is closed", parseDeferred("- D-1 RESOLVED: renumbered — x").items[0].state === "fixed")
  const c = (status: string, open: number, state?: string) => controlsFor({ status, blockedBy: [], runner: state ? ({ state } as any) : null, deferredOpen: open }, () => "done")["fix-deferred"].show
  const cr = (status: string, state: string, command: string) => controlsFor({ status, blockedBy: [], runner: { state, command } as any }, () => "done")
  check("controls: a planned dossier whose /work-on run failed (sent back) offers Start (plan), not Resume",
    cr("planned", "failed", "work-on").start.show && cr("planned", "failed", "work-on").start.command === "plan" && !cr("planned", "failed", "work-on").resume.show)
  check("controls: a failed run of the same flow still offers Resume, not Start",
    !cr("planned", "failed", "plan").start.show && cr("planned", "failed", "plan").resume.show && !cr("ready", "failed", "work-on").start.show && cr("ready", "failed", "work-on").resume.show)
  check("deferred: Fix all shows on pr/done with open items and no live runner", c("done", 2) && c("pr", 1) && !c("done", 0) && !c("building", 2) && !c("done", 2, "running") && c("done", 2, "done"))
  const sm = (t: string) => slackMessageFor({ ts: "t", kind: "runner", text: t } as any, { repo: "r", id: "W-1", title: "x", link: "L" })
  check("deferred: the run thread gets the deferred count, not a zero", (sm("deferred report: 3 issue(s)")?.text ?? "").startsWith("📋 3 deferred issues") && sm("deferred report: 0 issue(s)") === null)
}
check("replies: typed text is always a follow-up; the question stays open", replyKind("why A?").kind === "followup" && replyKind(" go with B ").kind === "followup" && replyKind(" go with B ").text === "go with B")
{
  {
    const J = (o: any) => JSON.stringify(o)
    const qc = parseQuestion("r.W-1.Q9", [J({ ts: "1", from: "agent", kind: "question", text: "Which?", options: [{ key: "A", label: "one", consequence: "c" }, { key: "B", label: "two", consequence: "c" }] }),
      J({ ts: "2", from: "owner", kind: "followup", text: "go for D instead" }),
      J({ ts: "3", from: "agent", kind: "reply", text: "You mean D: keep the overlap.", options: [{ key: "D", label: "Confirm: keep the overlap", consequence: "no wait" }, { key: "A", label: "dup", consequence: "x" }] })].join("\n"))
    const qr = parseQuestion("r.W-1.Q10", [J({ ts: "1", from: "agent", kind: "question", text: "Which?", recommendation: "A", options: [{ key: "A", label: "one", consequence: "c" }, { key: "D", label: "four", consequence: "c" }] }),
      J({ ts: "2", from: "agent", kind: "reply", text: "Measured: D is better.", recommend: "D" })].join("\n"))
    check("question chat: a reply moves the recommendation", qr!.recommendation === "D")
    check("question chat: a reply's option becomes a button; the question stays open until one is pressed", qc!.state === "open" && qc!.options.map((o) => o.key).join() === "A,B,D" && qc!.options[2].label === "Confirm: keep the overlap")
  }
  const qa = parseQuestion("r.W-1.Q1", [JSON.stringify({ ts: "1", from: "agent", kind: "question", text: "Which?" }), JSON.stringify({ ts: "2", from: "owner", kind: "followup", text: "use B" }), JSON.stringify({ ts: "3", from: "agent", kind: "answer", accepted: true, text: "I will use B.", owner_text: "use B" })].join("\n"))
  const qo = parseQuestion("r.W-1.Q2", [JSON.stringify({ ts: "1", from: "agent", kind: "question", text: "Which?" }), JSON.stringify({ ts: "2", from: "owner", kind: "followup", text: "use B" }), JSON.stringify({ ts: "3", from: "agent", kind: "answer", text: "not accepted" })].join("\n"))
  check("store: a typed message the agent accepted closes the question; an agent line without accepted does not", qa?.state === "answered" && qa.answer?.text === "I will use B." && qo?.state === "open")
  const qr = parseQuestion("r.W-1.Q3", [JSON.stringify({ ts: "1", from: "agent", kind: "question", text: "The run of W-1 failed at stage 2: x", topic: "run-failure" }), JSON.stringify({ ts: "2", from: "runner", kind: "answer", accepted: true, option: "B", via: "merge-queue", text: "Closed automatically: W-1 was merged; the failed run is no longer needed" })].join("\n"))
  check("store: the merge queue's automatic answer (from runner, accepted) counts as answered, and the topic is read", qr?.state === "answered" && qr.answer?.from === "runner" && qr.topic === "run-failure")
}
check("slack: channel names from repo names", channelNameFor("config-harness") === "config-harness" && channelNameFor("Documents/Twipe/repos") === "documents-twipe-repos" && channelNameFor("A__b.c") === "a__b-c" && channelNameFor("x".repeat(100)).length === 79)
{
  const env = (channel_type: string, thread: boolean) => ({ type: "events_api", envelope_id: "e", payload: { event: { type: "message", channel_type, channel: "C1", user: "U1", text: "why?", ts: "2", ...(thread ? { thread_ts: "1" } : {}) } } })
  const look = (c: string, t: string) => (c === "C1" && t === "1" ? "r.W-1.Q1" : null)
  check("slack: a thread reply in a repo channel is a follow-up", (interpretEnvelope(env("group", true), look, "U1").action as any).kind === "followup")
  check("slack: other talk in a repo channel is ignored, a stray DM gets the pointer", interpretEnvelope(env("group", false), look, "U1").action.type === "none" && interpretEnvelope(env("im", false), look, "U1").action.type === "pointer")
}

{
  const m = 60 * 1000
  const due = [0, 29, 30, 89, 90, 209, 210, 330].map((x) => remindersDue(x * m))
  check("reminders at 30 min, +1 h, then every 2 h", JSON.stringify(due) === JSON.stringify([0, 0, 1, 1, 2, 2, 3, 4]), JSON.stringify(due))
}

const dir = mkdtempSync(join(tmpdir(), "asd-oq-"))
const qLine = {
  ts: "2026-11-02T10:00:00Z", from: "agent", kind: "question", text: "Which store?", dossier: "W-1", repo: "demo", root: "/tmp/demo",
  options: [{ key: "A", label: "sqlite", consequence: "fast" }, { key: "B", label: "files", consequence: "simple" }], recommendation: "B", blocks: "the writer",
}
// Hand-written fixture whose name differs from any id in its content.
writeFileSync(join(dir, "hand.written.Q9.jsonl"), JSON.stringify(qLine) + "\nnot json\n" + JSON.stringify({ ts: "2026-11-02T10:05:00Z", from: "owner", kind: "followup", text: "why?", via: "cli" }) + "\n")

// store
const q = parseQuestion("x", readFileSync(join(dir, "hand.written.Q9.jsonl"), "utf8"))!
check("store: parses a question and skips a torn line", q.lines.length === 2 && q.options.length === 2 && q.repo === "demo")
check("store: open until an answer", q.state === "open" && q.answer === null)
check("store: id comes from the file name", readAll(dir)[0].id === "hand.written.Q9")
check("store: cut at 3500", cut("x".repeat(4000)).length === 3506 && cut("x".repeat(3500)).length === 3500)
const a1 = appendOwner(dir, "hand.written.Q9", { kind: "answer", text: "B it is", option: "B", via: "page" })
check("store: answer makes it answered", a1.state === "answered" && a1.answer?.option === "B" && a1.answer?.via === "page")
let blocked = false
try { appendOwner(dir, "hand.written.Q9", { kind: "answer", text: "other", option: "A", via: "page" }) } catch (e) { blocked = e instanceof AnsweredError }
check("store: a second answer is refused", blocked)
appendFileSync(join(dir, "hand.written.Q9.jsonl"), JSON.stringify({ ts: "z", from: "owner", kind: "answer", text: "late", option: "A", via: "cli" }) + "\n")
check("store: the first answer stays final", readAll(dir)[0].answer?.text === "B it is")
writeSidecar(dir, "hand.written.Q9", { channel: "D1", ts: "111.222" })
check("store: sidecar maps a thread to the id", idForThread(dir, "D1", "111.222") === "hand.written.Q9" && idForThread(dir, "D1", "9") === null)

// Slack envelopes
const lookup = (c: string, t: string) => (c === "D1" && t === "111.222" ? "hand.written.Q9" : null)
const ev = (e: object) => ({ envelope_id: "E1", type: "events_api", payload: { event: { type: "message", channel_type: "im", channel: "D1", ts: "5.1", user: "U1", ...e } } })
check("slack: hello is acked", JSON.stringify(interpretEnvelope({ type: "hello" }, lookup).ack) === "null")
let r = interpretEnvelope({ envelope_id: "E0", type: "disconnect" }, lookup)
check("slack: disconnect acks and reconnects", r.ack?.envelope_id === "E0" && r.action.type === "reconnect")
r = interpretEnvelope(ev({ text: "what about cost?", thread_ts: "111.222" }), lookup)
check("slack: thread reply is a follow-up", r.ack?.envelope_id === "E1" && r.action.type === "owner" && r.action.kind === "followup" && r.action.id === "hand.written.Q9")
r = interpretEnvelope(ev({ text: "Answer: go with A", thread_ts: "111.222" }), lookup)
check("slack: a typed reply, even with answer: in front, stays a follow-up", r.action.type === "owner" && r.action.kind === "followup" && r.action.text === "Answer: go with A" && !r.action.option)
r = interpretEnvelope(ev({ text: "hello" }), lookup)
check("slack: DM outside a thread gets a pointer", r.action.type === "pointer")
r = interpretEnvelope(ev({ text: "x", thread_ts: "999.9" }), lookup)
check("slack: reply in an unknown thread gets a pointer", r.action.type === "pointer")
check("slack: bot messages are ignored", interpretEnvelope(ev({ text: "x", bot_id: "B1", thread_ts: "111.222" }), lookup).action.type === "none")
check("slack: subtyped messages are ignored", interpretEnvelope(ev({ text: "x", subtype: "message_changed", thread_ts: "111.222" }), lookup).action.type === "none")
check("slack: other users are ignored when an owner is set", interpretEnvelope(ev({ text: "x", user: "U2", thread_ts: "111.222" }), lookup, "U1").action.type === "none")
r = interpretEnvelope({ envelope_id: "E2", type: "interactive", payload: { type: "block_actions", user: { id: "U1" }, channel: { id: "D1" }, actions: [{ value: "hand.written.Q9|A" }] } }, lookup)
check("slack: button press is an answer with that option", r.ack?.envelope_id === "E2" && r.action.type === "owner" && r.action.kind === "answer" && r.action.option === "A" && r.action.id === "hand.written.Q9")
// Slack status on demand
r = interpretEnvelope(ev({ text: "status" }), lookup)
check("slack: status in the DM asks for every running dossier", r.action.type === "status" && !(r.action as any).id && (r.action as any).ts === "5.1")
r = interpretEnvelope(ev({ text: "Status w-128" }), lookup)
check("slack: status W-128 names the dossier", r.action.type === "status" && (r.action as any).id === "W-128")
r = interpretEnvelope({ envelope_id: "E9", type: "events_api", payload: { event: { type: "message", channel_type: "group", channel: "G1", ts: "7.1", thread_ts: "6.1", user: "U1", text: "update" } } }, lookup)
check("slack: status in a run thread keeps the thread", r.action.type === "status" && (r.action as any).threadTs === "6.1")
r = interpretEnvelope(ev({ text: "status", thread_ts: "111.222" }), lookup)
check("slack: status inside a question thread stays a follow-up", r.action.type === "owner")
r = interpretEnvelope(ev({ text: "what is the status of the build?" }), lookup)
check("slack: a sentence mentioning status is not the command", r.action.type === "pointer")
// The DM agent: with it on, every DM outside a question's thread is a question for the agent
{
  const on = { dmAgent: true }
  let a = interpretEnvelope(ev({ text: "status" }), lookup, "U1", on)
  check("dm agent: status in the DM goes to the agent", a.action.type === "ask" && (a.action as any).ts === "5.1" && !(a.action as any).threadTs && (a.action as any).text === "status")
  a = interpretEnvelope(ev({ text: "and W-134?", thread_ts: "4.0" }), lookup, "U1", on)
  check("dm agent: a reply in a non-question thread continues that thread", a.action.type === "ask" && (a.action as any).threadTs === "4.0")
  a = interpretEnvelope(ev({ text: "use B", thread_ts: "111.222" }), lookup, "", on)
  check("dm agent: a reply in a question's thread still answers the question", a.action.type === "owner")
  a = interpretEnvelope({ envelope_id: "E9", type: "events_api", payload: { event: { type: "message", channel_type: "group", channel: "G1", ts: "7.1", user: "U1", text: "status" } } }, lookup, "", on)
  check("dm agent: status in a repo channel stays the status command", a.action.type === "status")
  // Owner gate: the agent edits and pushes, so only the owner's plain new messages reach it.
  const gate = (e: object, owner = "U1") => interpretEnvelope(ev(e), lookup, owner, on)
  check("owner gate: the owner's message is an ask carrying the user", (gate({ text: "fix it" }).action as any).user === "U1")
  let g = gate({ text: "fix it", user: "U2" })
  check("owner gate: another user is ignored and the reason says so", g.action.type === "none" && /not the owner/.test(g.ignored ?? ""))
  g = gate({ text: "fix it", user: undefined })
  check("owner gate: a message with no user is ignored", g.action.type === "none" && !!g.ignored)
  g = gate({ text: "fix it", bot_id: "B1" })
  check("owner gate: a bot message is ignored", g.action.type === "none" && g.ignored === "bot message")
  g = gate({ subtype: "message_changed", text: "edited" })
  check("owner gate: an edit is ignored", g.action.type === "none" && /message_changed/.test(g.ignored ?? ""))
  g = gate({ subtype: "bot_message", text: "x" })
  check("owner gate: any subtype is ignored", g.action.type === "none")
  g = gate({ text: "fix it" }, "")
  check("owner gate: with no owner configured nothing starts the agent", g.action.type === "none" && !!g.ignored)
  g = interpretEnvelope({ envelope_id: "E5", type: "interactive", payload: { type: "block_actions", user: { id: "U2" }, channel: { id: "D1" }, actions: [{ value: "Q9|A" }] } }, lookup, "U1", on)
  check("owner gate: a button pressed by another user is ignored", g.action.type === "none" && !!g.ignored)
}
r = interpretEnvelope({ envelope_id: "E3", type: "interactive", payload: { type: "block_actions", user: { id: "U1" }, channel: { id: "G1" }, container: { message_ts: "8.1" }, message: { ts: "8.1", blocks: [{ type: "section", text: { text: "*Status — config-harness*" } }] }, actions: [{ action_id: "run_status", value: "config-harness|" }] } }, lookup)
check("slack: Refresh on a status message refreshes it in place, with its scope", r.action.type === "status" && (r.action as any).refresh === true && (r.action as any).repo === "config-harness" && !(r.action as any).id)
r = interpretEnvelope({ envelope_id: "E4", type: "interactive", payload: { type: "block_actions", user: { id: "U1" }, channel: { id: "G1" }, container: { message_ts: "6.1" }, message: { ts: "6.1", blocks: [{ type: "section", text: { text: "▶ config-harness · W-1" } }] }, actions: [{ action_id: "run_status", value: "config-harness|W-1" }] } }, lookup)
check("slack: Status on a thread opener answers in a new message for that run", r.action.type === "status" && (r.action as any).refresh === false && (r.action as any).id === "W-1")
{
  const T = (m: number) => new Date(Date.parse("2026-11-03T18:00:00Z") + m * 60000).toISOString()
  const ups: any[] = [
    { ts: T(0), kind: "runner", text: "stage 4 start" },
    { ts: T(1), kind: "update", auto: true, event: "spawn", status: "running", agent_id: "a1", text: "implementer P1" },
    { ts: T(1), kind: "update", auto: true, event: "spawn", status: "running", agent_id: "a2", text: "implementer P2" },
    { ts: T(1), kind: "update", auto: true, event: "spawn", status: "running", agent_id: "a3", text: "test author" },
    { ts: T(5), kind: "update", auto: true, event: "spawn-done", status: "done", agent_id: "a1", text: "done" },
    { ts: T(6), kind: "update", auto: true, event: "spawn-done", status: "gap", agent_id: "a3", text: "gap" },
    { ts: T(7), kind: "update", text: "Wave one is out.\n\nMore detail later." },
  ].reverse()
  const a = agentCounts(ups)
  check("status: agents of the current stage, running and finished", a.running === 1 && a.done === 2 && a.flagged === 1, JSON.stringify(a))
  const run = { repo: "config-harness", id: "W-1", title: "A <title>", state: "running", phase: "4", phaseName: "Fan-out", account: "b", started: T(0), context: 63000, questions: [{ id: "Q1", text: "Pick one" }], updates: ups, link: "http://x/r" }
  const t = runStatusText(run, Date.parse(T(30)))
  check("status: one run's text", t.includes("in progress · Phase 4 · Fan-out · account b") && t.includes("1 running, 2 finished (1 with a gap") && t.includes("Wave one is out.") && !t.includes("More detail") && t.includes("context 63k") && t.includes("❓ *Q1* Pick one") && t.includes("A &lt;title&gt;") && t.includes("⚠ quiet"), t)
  check("status: a testing run reads as testing with its slot released", /testing/.test(runStatusText({ ...run, state: "testing" }, Date.parse(T(30)))))
  check("status: a CI wait reads waiting on CI, not queued for the stub",
    runStatusText({ ...run, state: "waiting", waitingFor: "ci" }, Date.parse(T(30))).includes("waiting on CI")
    && !runStatusText({ ...run, state: "waiting", waitingFor: "ci" }, Date.parse(T(30))).includes("waiting for the stub"))
  check("status: a queued run held by the load gate shows the readings", runStatusText({ ...run, state: "queued", heldReason: "machine load (load 14.2/core, memory pressure 82%)" }, Date.parse(T(30))).includes("held: machine load (load 14.2/core, memory pressure 82%)") && runStatusText({ ...run, state: "queued" }, Date.parse(T(30))).includes("waiting for a run slot"))
  check("status: a run held for the stub reads queued, not waiting for you", runStatusText({ ...run, state: "waiting", waitingFor: "stub" }, Date.parse(T(30))).includes("queued · waiting for the stub") && runStatusText({ ...run, state: "waiting" }, Date.parse(T(30))).includes("waiting for you"))
  const sb = statusBlocks([run], { repo: "config-harness" }, Date.parse(T(30)))
  check("status: blocks carry a heading, the run and a Refresh button with the scope", sb.blocks[0].text.text.startsWith("*Status — config-harness*") && sb.blocks.at(-1).elements[0].value === "config-harness|" && sb.text.includes("W-1 running"))
  check("status: nothing running says so", JSON.stringify(statusBlocks([], {}, 0).blocks).includes("No dossier is running."))
  check("status: the thread opener has a Status button for its run", openerBlocks("▶ x", "r", "W-2")[1].elements[0].value === "r|W-2")
}
const blocks = questionBlocks(readAll(dir)[0], 7317)
check("slack: blocks are section, actions (one button per option), context", blocks.map((b: any) => b.type).join() === "section,actions,context" && blocks[1].elements.length === 2 && blocks[1].elements[0].value === "hand.written.Q9|A")

// runs: fixtures (dossiers in two checkouts, one transcript)
const rdir = mkdtempSync(join(tmpdir(), "asd-oq-runs-"))
const dossier = (status: string, log: string) => `---\nid: W-7\ntitle: "Seven"\nstatus: ${status}\njira: W-7\nupdated: 2026-11-02\n---\n# W-7\n\n## Build log\n${log}`
const repoA = join(rdir, "repoA"), repoB = join(rdir, "repoB")
for (const r of [repoA, repoB]) mkdirSync(join(r, ".discovery", "dossiers"), { recursive: true })
writeFileSync(join(repoA, ".discovery", "dossiers", "W-7-seven.md"), dossier("ready", "- started\n"))
writeFileSync(join(repoB, ".discovery", "dossiers", "W-7-seven.md"), dossier("building", "- Phase 3 contract\n- PHASE 4a fan-out\n- Phase 4 wave one returned\n\n"))
writeFileSync(join(repoA, ".discovery", "dossiers", "W-8-eight.md"), "---\nid: W-8\ntitle: Eight\nstatus: planned\n---\nno log\n")
const fm = parseFrontMatter(dossier("building", "x\n"))
check("runs: front matter scalars", fm.id === "W-7" && fm.title === "Seven" && fm.status === "building" && fm.jira === "W-7" && fm.updated === "2026-11-02")
check("runs: the ticket: field reads beside the old jira:", parseFrontMatter("---\nid: W-9\nticket: ENG-12\n---\n").ticket === "ENG-12")
check("runs: last phase match wins, else empty", lastPhase("- Phase 1 closed\nPHASE 4a: wave\nPhase 4 done") === "4" && lastPhase("nothing") === "")
check("runs: last non-empty line, 160 chars", lastLine(buildLog(dossier("x", "- a\n- " + "z".repeat(200) + "\n\n"))).length === 160 && lastLine(buildLog(dossier("x", "- a\n- b\n\n"))) === "b")
check("runs: a wrapped last entry is joined, a trailing fence skipped", lastLine(buildLog(dossier("x", "- a\n- Phase 6 closed: suite\n  green on abc\n"))) === "Phase 6 closed: suite green on abc" && lastLine(buildLog(dossier("x", "- a\n### Round 1\n```text\nCR-1\n```\n"))) === "Round 1")
const picked = pickDossiers([repoA, repoB])
const w7 = picked.find((d) => d.front.id === "W-7")!
check("runs: longest build log wins and records its worktree", picked.length === 2 && w7.worktree === repoB && w7.front.status === "building")
{ // A stale worktree holds another dossier that once had the id W-7 (before a renumber): with the main checkout named, its longer log never wins.
  const sdir = mkdtempSync(join(tmpdir(), "asd-oq-slug-")), mainCo = join(sdir, "main"), staleWt = join(sdir, "stale")
  for (const r of [mainCo, staleWt]) mkdirSync(join(r, ".discovery", "dossiers"), { recursive: true })
  writeFileSync(join(mainCo, ".discovery", "dossiers", "W-7-seven.md"), dossier("ready", "- started\n"))
  writeFileSync(join(staleWt, ".discovery", "dossiers", "W-7-other-plan.md"), dossier("ready", "- a\n- b\n- c\n- d\n- e\n- f\n"))
  const withMain = pickDossiers([mainCo, staleWt], mainCo).find((d) => d.front.id === "W-7")!
  const without = pickDossiers([mainCo, staleWt]).find((d) => d.front.id === "W-7")!
  check("runs: a same-id copy under another file name than the main checkout's never wins", withMain.worktree === mainCo && withMain.file.endsWith("W-7-seven.md") && without.worktree === staleWt)
  rmSync(sdir, { recursive: true, force: true })
}
const projects = join(rdir, "projects"), pdir = join(projects, "-x-repoB")
mkdirSync(pdir, { recursive: true })
const tl = (o: object) => JSON.stringify(o) + "\n"
const asst = (id: string, inp: number, cr: number, cc: number) => tl({ type: "assistant", timestamp: "2026-11-02T10:00:00Z", message: { id, role: "assistant", usage: { input_tokens: inp, cache_read_input_tokens: cr, cache_creation_input_tokens: cc, output_tokens: 5 } } })
const tpath = join(pdir, "s1.jsonl")
writeFileSync(tpath, tl({ type: "user", cwd: join(repoB, "sub"), message: {} }) + asst("m1", 1, 100, 10) + tl({ type: "user", message: {} }) + asst("m2", 3, 140000, 3000) + asst("m2", 3, 140000, 3000) + "{torn")
const tt = tailTranscript(tpath)
check("runs: transcript tail gives context size and request count", tt.context === 143003 && tt.requests === 2 && tt.exact, JSON.stringify(tt))
check("runs: transcript cwd read from the head", transcriptCwd(tpath) === join(repoB, "sub"))
writeFileSync(join(pdir, "big.jsonl"), tl({ type: "user", cwd: "/elsewhere" }) + "x".repeat(600 * 1024) + "\n" + asst("m9", 1, 2, 3))
const big = tailTranscript(join(pdir, "big.jsonl"))
check("runs: a large file is read from its tail only", big.context === 6 && big.requests === 1 && !big.exact, JSON.stringify(big))

// phase names, running filter, answered linking
const pn = loadPhaseNames(join(import.meta.dir, "..", "..", "references", "work-on"))
check("runs: phase names come from the first heading of phase-<n>.md", pn["4"] === "Fan out: concurrent and blind" && pn["0"]?.startsWith("Select") && phaseNameOf(pn, "4a") === pn["4"] && phaseNameOf(pn, "plan") === "Plan" && phaseNameOf(pn, "") === "", JSON.stringify(pn).slice(0, 200))
check("runs: running filter is building, review, pr", ["building", "review", "pr"].every(isRunning) && !["planned", "ready", "done", "dropped"].some(isRunning))
const aq = (id: string, dossier: string, state: "open" | "answered") => ({ id, state, repo: "r", dossier, root: "", text: "Which?", options: [], recommendation: "", blocks: "", ts: "t0", answer: state === "answered" ? { ts: "t1", from: "owner", kind: "answer", text: "A it is", option: "A" } : null, lines: [] }) as any
const ab = answeredBy([aq("r.W-7.Q1", "W-7", "answered"), aq("r.W-7.Q2", "W-7", "open"), aq("r.W-9.Q1", "W-9", "answered")])
check("runs: an answered question links to its dossier, open ones are not listed", ab.get("W-7")?.length === 1 && ab.get("W-7")![0].id === "r.W-7.Q1" && ab.get("W-7")![0].answer === "A it is" && ab.get("W-9")?.length === 1)

// stubs: pure parsers
check("stubs: merge subject to PR number", prNumberOf("Merge pull request #41 from org/feat-x") === 41 && prNumberOf("feat: thing (#42)") === 42 && prNumberOf("Merge branch 'x'") === null)
check("stubs: pr field forms", prFieldNumber("https://github.com/o/r/pull/7") === 7 && prFieldNumber("#8") === 8 && prFieldNumber("") === null && prFieldNumber(undefined) === null)
check("stubs: a pr list names every number, newest last", prFieldNumber("[https://g/o/r/pull/5, https://g/o/r/pull/55]") === 55 && JSON.stringify(prFieldNumbers("[#5, https://g/o/r/pull/55]")) === "[5,55]" && prFieldNumbers("").length === 0)
{
  const bl = parseFrontMatter("---\nid: W-13\npr:\n  - https://github.com/o/r/pull/55\nblocked_by:\n  - W-1\n  - 'W-2'\nstatus: done\n---\nx\n")
  check("runs: a block list reads as its inline form", bl.pr === "[https://github.com/o/r/pull/55]" && bl.blocked_by === "[W-1, W-2]" && bl.status === "done")
  // W-013: a done dossier whose `pr:` is a block list stays under its stub through its open PR, head branch without the id.
  const mb = stubMembers([{ branch: "stub/b", cut: "2026-11-10", state: "accepting", pr: null }], [{ id: "W-13", status: "done", pr: bl.pr }], { "stub/b": [{ number: 55, headRefName: "feat/LABS-135-x" }] })
  check("stubs: a block-list pr places a done dossier under its stub", JSON.stringify(mb["stub/b"]) === JSON.stringify([{ id: "W-13", noPr: false }]))
}
check("stubs: merges map to dossiers via pr:", JSON.stringify(dossiersOnMerges(["Merge pull request #41 from a/b", "x (#42)", "Merge pull request #99 from c/d", "Merge pull request #41 again"], new Map([[41, "W-1"], [42, "W-2"]]))) === '["W-1","W-2"]')
check("stubs: a merged plan is not an implemented dossier", JSON.stringify(dossiersOnMerges(["Merge pull request #392 from o/plan/W-123-stub-prune", "Merge pull request #405 from o/feat/W-127-x"], new Map([[392, "W-123"], [405, "W-127"]]))) === '["W-127"]')
check("stubs: a fix branch in the merge subject names its dossier", JSON.stringify(dossiersOnMerges(["Merge pull request #404 from o/fix/W-122-stub2026-11-01-census", "Merge pull request #7 from o/feat/X-9"], new Map(), new Set(["W-122"]))) === '["W-122"]')
{
  const m = mkdtempSync(join(tmpdir(), "asd-oq-rec-")); mkdirSync(join(m, ".discovery", "analysis"), { recursive: true })
  writeFileSync(join(m, ".discovery", "analysis", "stub-2026-11-01-release-W-1-2.md"), "# r\n## Step 5 — full run\n")
  writeFileSync(join(m, ".discovery", "analysis", "stub-2026-10-31.md"), "# r\n")
  check("stubs: record file by branch slug, or by date for stub/*", (recordFile(m, "release/W-1-2") ?? "").endsWith("stub-2026-11-01-release-W-1-2.md") && (recordFile(m, "stub/2026-10-31") ?? "").endsWith("stub-2026-10-31.md") && recordFile(m, "release/other") === null)
}
const rec = "# Stub 2026-11-02\n## Step 1 - cut\nx\n## Step 2 \u2014 merge dossiers\n### Round 1\nfoo\n## Notes\n"
check("stubs: stage is the last Step or Round heading", stubStage(rec) === "Round 1" && stubStage("## Step 1 \u2014 a\n## Step 2 \u2014 b\n") === "Step 2 \u2014 b" && stubStage("nothing") === "")
check("stubs: state from the PR", stubState(null) === "accepting" && stubState({ state: "OPEN" }) === "integrating" && stubState({ state: "MERGED" }) === "merged" && stubState({ state: "CLOSED" }) === "closed" && stubState({ state: "DRAFT?" }) === "accepting")

// run store: updates, runner liveness, summary, markdown
const udir = mkdtempSync(join(tmpdir(), "asd-oq-upd-"))
writeFileSync(join(udir, "repoB.W-7.jsonl"), [{ ts: "1", kind: "runner", text: "started" }, "torn{", { ts: "2", kind: "stage", text: "wave", stage: "4" }, { ts: "3", kind: "bogus", text: "x" }, { ts: "4", kind: "update", text: "suite green" }].map((x) => typeof x === "string" ? x : JSON.stringify(x)).join("\n") + "\n")
const ups = readUpdates("repoB.W-7", udir)
check("runstore: updates newest first, torn and unknown kinds skipped", ups.map((u) => u.text).join() === "suite green,wave,started" && ups[1].stage === "4")
check("runstore: no file means no updates", readUpdates("nope.X-1", udir).length === 0)
writeFileSync(join(udir, "repoB.W-7.runner.json"), JSON.stringify({ pid: 4242, started: "s", state: "running", stage: "4" }))
check("runstore: a live pid keeps running, a dead pid reads as stopped", readRunner("repoB.W-7", udir, () => true)?.state === "running" && readRunner("repoB.W-7", udir, () => false)?.state === "stopped" && readRunner("none.X", udir) === null)
writeFileSync(join(udir, "repoB.W-7.runner.json"), JSON.stringify({ pid: 4242, started: "s", state: "testing", stage: "4" }))
check("runstore: testing (slot released) is live: a live pid keeps it, a dead pid reads as stopped, and the run is active",
  readRunner("repoB.W-7", udir, () => true)?.state === "testing" && readRunner("repoB.W-7", udir, () => false)?.state === "stopped" && runnerActive(readRunner("repoB.W-7", udir, () => true)))
writeFileSync(join(udir, "repoB.W-7.runner.json"), JSON.stringify({ pid: 4242, state: "done" }))
check("runstore: a finished state is kept whatever the pid", readRunner("repoB.W-7", udir, () => false)?.state === "done")
check("integrate: an open stub offers it, and an integration in progress does not", canIntegrate("accepting", null, null) && !canIntegrate("accepting", { state: "merging" }, null) && !canIntegrate("integrating", { state: "merging" }, null) && !canIntegrate("integrating", { state: "stub" }, null))
check("integrate: a failed integration offers it again, a merged stub never", canIntegrate("integrating", { state: "failed" }, null) && canIntegrate("integrating", { state: "failed" }, { state: "failed" }) && !canIntegrate("merged", { state: "failed" }, null))
check("integrate: not while the stub's run is live", !canIntegrate("integrating", { state: "failed" }, { state: "running" }) && !canIntegrate("accepting", null, { state: "waiting" }))
writeFileSync(join(udir, "repoB.stub-a.integrate.json"), JSON.stringify({ state: "merging", pid: 12345 }))
check("integrate: a merging integration whose process is gone reads as failed", readIntegrate("repoB.stub-a", udir, () => false)?.state === "failed" && readIntegrate("repoB.stub-a", udir, () => true)?.state === "merging" && readIntegrate("repoB.none", udir) === null)
check("integrate: stopped when the merges failed or /stub ended early; not while it works, and not when /stub is done", integrationStopped({ state: "failed" }, null) && integrationStopped({ state: "stub" }, { state: "stopped" }) && integrationStopped({ state: "stub" }, { state: "failed" }) && !integrationStopped({ state: "merging" }, null) && !integrationStopped({ state: "stub" }, { state: "running" }) && !integrationStopped({ state: "stub" }, { state: "done" }) && !integrationStopped(null, null))
writeFileSync(join(udir, "repoB.stub-b.integrate.json"), JSON.stringify({ state: "failed", error: "red", finished: ["W-1"] }))
markIntegrating("repoB.stub-b", { pid: process.pid, root: "/r", branch: "stub/b" }, udir)
{
  const m = readIntegrate("repoB.stub-b", udir, () => true)
  check("integrate: a press reads as merging at once, clears the error and keeps what an earlier start picked", m?.state === "merging" && m?.error === "" && (m as any)?.finished?.[0] === "W-1" && !canIntegrate("integrating", m, null))
}
writeFileSync(join(udir, "repoB.W-70.runner.json"), JSON.stringify({ state: "waiting", pid: 1, questions: [] }))
writeFileSync(join(udir, "repoB.W-71.runner.json"), JSON.stringify({ state: "waiting", pid: 1, questions: ["repoB.W-71.Q1"] }))
writeFileSync(join(udir, "repoB.W-74.runner.json"), JSON.stringify({ state: "queued", pid: 1, held_reason: "machine load (load 14.2/core, memory pressure 82%)" }))
writeFileSync(join(udir, "repoB.W-75.runner.json"), JSON.stringify({ state: "queued", pid: 1 }))
check("runstore: a queued run held by the load gate carries the reason; a plain queued one does not", readRunner("repoB.W-74", udir, () => true)?.heldReason === "machine load (load 14.2/core, memory pressure 82%)" && readRunner("repoB.W-75", udir, () => true)?.heldReason === undefined)
check("runstore: a run waiting with no question waits for the stub; with one, for the owner", readRunner("repoB.W-70", udir, () => true)?.waitingFor === "stub" && readRunner("repoB.W-71", udir, () => true)?.waitingFor === undefined && readRunner("repoB.W-70", udir, () => false)?.waitingFor === undefined)
writeFileSync(join(udir, "repoB.W-72.runner.json"), JSON.stringify({ state: "waiting", pid: 1, questions: [], ci: [97], waiting_for: "ci" }))
writeFileSync(join(udir, "repoB.W-73.runner.json"), JSON.stringify({ state: "waiting", pid: 1, questions: [], ci: [97] }))
writeFileSync(join(udir, "repoB.W-74.runner.json"), JSON.stringify({ state: "waiting", pid: 1, questions: [], waiting_for: "login" }))
writeFileSync(join(udir, "repoB.W-75.runner.json"), JSON.stringify({ state: "waiting", pid: 1, questions: [], waiting_for: "stub" }))
check("runstore: a CI wait is not the stub's (recorded, or a pre-field runner with CI PRs), nor a sign-in wait",
  readRunner("repoB.W-72", udir, () => true)?.waitingFor === "ci" && readRunner("repoB.W-73", udir, () => true)?.waitingFor === "ci"
  && readRunner("repoB.W-74", udir, () => true)?.waitingFor === "login" && readRunner("repoB.W-75", udir, () => true)?.waitingFor === "stub")
check("integrate: the label follows the phase", integrationPhase({ state: "merging" }, null) === "merging dossiers into stub" && integrationPhase({ state: "merging" }, { state: "done" }) === "merging dossiers into stub" && integrationPhase({ state: "stub" }, { state: "running" }) === "validating stub" && integrationPhase({ state: "stub" }, { state: "waiting" }) === "validating stub" && integrationPhase({ state: "stub" }, { state: "done" }) === "validation finished · your merge" && integrationPhase({ state: "failed" }, null) === "integration stopped" && integrationPhase({ state: "stub" }, { state: "failed" }) === "integration stopped" && integrationPhase(null, { state: "running" }) === "validating stub" && integrationPhase(null, null) === "integrating")
check("runstore: summary prefers the Problem section, caps at 300", summaryOf("---\nid: A\n---\n# A\nIntro line.\n\n## Problem\nThe cache\nis stale. More.\n\n## Approach\nx") === "The cache is stale. More." && summaryOf("---\nid: A\n---\n# T\n\nFirst para\nwraps.\n\nSecond.") === "First para wraps." && summaryOf("# T\n" + "z".repeat(400)).length === 300)
check("runstore: markdown is escaped", renderMarkdown("# H <b>\n\n- a `c<d>`\n\n```\n<script>x</script>\n```\n| a | b |").includes("&lt;b&gt;") && !renderMarkdown("<script>alert(1)</script>").includes("<script>") && renderMarkdown("- a\n- b").includes("<li>b</li>"))
{
  const h = renderMarkdown("See [#431](https://github.com/o/r/pull/431) [x](javascript:alert(1))\n\n| Item | Outcome |\n|---|---|\n| D-1 | `a\\|b` **fixed** |\n\n- top\n  - nested\n1. one")
  check("runstore: pipe tables become tables, http links become links, nested lists nest", h.includes("<th>Outcome</th>") && h.includes("<td><code>a|b</code> <strong>fixed</strong></td>")
    && h.includes('<a href="https://github.com/o/r/pull/431" target="_blank" rel="noopener">#431</a>') && !h.includes('href="javascript') && h.includes("<li>top<ul><li>nested</li></ul></li>") && h.includes("<ol><li>one</li></ol>"))
  check("runstore: a pipe block without a separator row stays preformatted", renderMarkdown("| a |\n| b |").startsWith("<pre>"))
}
check("controls: a dossier a plan run minted resumes and stops under its source", runTarget("r", "W-155", "r.W-145.plan-D-1").dossier === "W-145" && runTarget("r", "W-155", "r.W-145.plan-D-1").stop === "W-145.plan-D-1"
  && runTarget("r", "W-1", "r.W-1").dossier === "W-1" && runTarget("r", "W-1", "r.W-1").stop === "W-1" && runTarget("r", "W-1").dossier === "W-1")
check("controls: Start on a minted dossier builds that dossier, never its source", runTarget("r", "W-147", "r.W-130.plan-D-1", "start").dossier === "W-147"
  && runTarget("r", "W-147", "r.W-130.plan-D-1", "resume").dossier === "W-130" && runTarget("r", "W-147", "r.W-130.plan-D-1", "stop").stop === "W-130.plan-D-1")
check("controls: a quick-fix run of /plan's gate resumes as its input and stops under its whole key",
  runTarget("r", "seed-x.quick-fix", "r.seed-x.quick-fix").dossier === "seed-x" && runTarget("r", "seed-x.quick-fix", "r.seed-x.quick-fix").stop === "seed-x.quick-fix"
  && runTarget("r", "W-3", "r.W-3.quick-fix-D-2", "resume").dossier === "W-3")
{
  const it = (id: string, extra: object = {}) => ({ id, state: "open", ...extra }) as any
  const items = [it("D-1"), it("D-2", { question: "q.Q1" }), it("D-3", { question: "q.Q2" }), it("D-4", { state: "deprecated" }), it("D-5", { state: "fixing" })]
  const open = new Set(["q.Q2"])
  check("deferred: with no fix run every open item counts, a dropped one does not", undecidedDeferred(items, false, open) === 3)
  check("deferred: during a fix run only items with a question still open count", undecidedDeferred(items, true, open) === 1)
}

// timeline: merge, order and phase boundaries (pure)
{
  const U = (ts: string, kind: string, text: string, extra: object = {}) => ({ ts, kind, text, ...extra }) as any
  // readUpdates returns newest first
  const ups = [U("2026-11-02T10:05:00Z", "update", "suite green"), U("2026-11-02T10:04:00Z", "stage", "wave one", { stage: "Phase 4a fan-out" }), U("2026-11-02T10:03:00Z", "update", "auto note", { auto: true }), U("2026-11-02T10:02:00Z", "stage", "contract", { stage: "Phase 3" }), U("2026-11-02T10:01:00Z", "runner", "started")]
  const tq: any = { id: "r.W-7.Q1", state: "answered", repo: "r", dossier: "W-7", root: "", text: "Which?", options: [], recommendation: "", blocks: "", ts: "2026-11-02T10:02:30Z", answer: null, lines: [
    { ts: "2026-11-02T10:02:30Z", from: "agent", kind: "question", text: "Which?" }, { ts: "2026-11-02T10:03:30Z", from: "owner", kind: "followup", text: "why?" }, { ts: "2026-11-02T10:04:30Z", from: "owner", kind: "answer", text: "A it is", option: "A" }] }
  const tl = mergeTimeline({ updates: ups, questions: [tq], names: { "3": "Contract", "4": "Fan out" }, view: "all" })
  check("timeline: newest first, questions and thread at their own timestamps, boundaries at phase changes", tl.map((e) => e.type === "boundary" ? "B:" + e.label : e.type + ":" + e.text).join("|") ===
    ["update:suite green", "answer:A it is", "stage:wave one", "B:Phase 4 — Fan out", "message:why?", "update:auto note", "question:Which?", "stage:contract", "B:Phase 3 — Contract", "runner:started"].join("|"), tl.map((e) => e.type + ":" + (e.label ?? e.text)).join("|"))
  check("timeline: auto lines are flagged and a 4a after 4 is no new boundary", tl.find((e) => e.text === "auto note")?.auto === true && tl.filter((e) => e.type === "boundary").length === 2 &&
    mergeTimeline({ updates: [U("3", "stage", "b", { stage: "Phase 4a" }), U("2", "stage", "a", { stage: "PHASE 4" })], questions: [] }).filter((e) => e.type === "boundary").length === 1)
  const lg = logEntries("## Build log\n- Phase 3 contract\n  wrapped\n- second\n```text\nx\n```\n")
  check("timeline: build-log lines parse, and the timeline never falls back to them", JSON.stringify(lg) === '["Phase 3 contract wrapped","second"]' && mergeTimeline({ updates: [], questions: [] }).length === 0 && mergeTimeline({ updates: ups, questions: [] }).every((e) => e.type !== "log"))
  const re = parseRecord("# Stub\n## Step 1 — cut (2026-11-01)\nbranch cut\n### Round 1 (2026-11-02)\nfoo\n## Notes\nbar\n", "2026-10-31")
  check("timeline: a stub record gives one entry per heading, Step headings as boundaries, undated by position", re.length === 3 && re[0].type === "boundary" && re[0].ts === "2026-11-01" && re[1].type === "entry" && re[1].ts === "2026-11-02" && re[2].ts === "2026-11-02" && re[2].text === "bar" && parseRecord("## A\nx", "2026-10-31")[0].ts === "2026-10-31")
  const stub = mergeTimeline({ updates: [], questions: [], extra: re })
  check("timeline: the stub timeline is newest first", stub[0].label === "Notes" && stub[stub.length - 1].type === "boundary")
}

// classification, grouping, Now panel (pure)
{
  const U = (ts: string, kind: string, text: string, extra: object = {}) => ({ ts, kind, text, ...extra }) as any
  const E = (e: object) => ({ ts: "", text: "", ...e }) as any
  const k = (kind: string, text: string, auto = false) => classify(E({ type: kind, text, auto: auto || undefined })).kind
  check("classify: runner lines", k("runner", "start /work-on W-1 in /r") === "start" && k("runner", "waiting on Q1") === "waiting" && k("runner", "answered Q1") === "answered" && k("runner", "failed: boom") === "failed" && k("runner", "done") === "done" && k("runner", "stopped") === "stopped" && k("runner", "stage 3 start") === "info")
  check("classify: update lines, auto key events still stand out", k("update", "run_tests: suite green (42 passed)", true) === "suite-green" && k("update", "run_tests: 3 tests failed", true) === "suite-red" && k("update", "run_gates: gates passed", true) === "gate" && k("update", "PR #12 opened", true) === "pr" && k("update", "workflow started: review", true) === "workflow" && k("update", "dossier_edit log line", true) === "routine" && k("update", "wave one returned") === "note")
  const ev = (text: string, event: string) => classify(E({ type: "update", text, auto: true, event } as any)).kind
  check("classify: an agent note is prose, never a suite, gate or PR event", k("update", "The repository gates never had one clean full pass: one gate failed, then passed alone after a test fixture rebuild.") === "note" && k("update", "W-128 is done and its PR is ready for your review.") === "done" && k("update", "the PR was opened") === "note")
{
  const J = (o: any) => JSON.stringify(o)
  const A = (ts: string, blocks: any[]) => J({ type: "assistant", timestamp: ts, message: { content: blocks } })
  const U = (ts: string, content: any) => J({ type: "user", timestamp: ts, message: { content } })
  const bash = (id: string, description: string, bg = false) => ({ type: "tool_use", id, name: "Bash", input: { command: "x", description, ...(bg ? { run_in_background: true } : {}) } })
  const res = (id: string, text: string) => ({ type: "tool_result", tool_use_id: id, content: text })
  const lines = [
    A("2026-11-04T18:53:22Z", [bash("t1", "Run the VM suite", true)]), U("2026-11-04T18:53:25Z", [res("t1", "Command running in background with ID: b1. Output is being written to: /x")]),
    A("2026-11-04T18:53:30Z", [{ type: "tool_use", id: "t2", name: "Workflow", input: { name: "agentic-software-development:phase4-wave" } }]), U("2026-11-04T18:53:31Z", [res("t2", "Workflow launched in background. Task ID: w1")]),
    U("2026-11-04T19:00:00Z", "<task-notification>\n<task-id>w1</task-id>\n<tool-use-id>t2</tool-use-id>\n</task-notification>"),
    A("2026-11-04T19:01:00Z", [bash("t3", "Read the digest")]),
  ]
  const a = activityOf(lines)
  check("activity: the call in flight, the background work still unnotified", a.doing === "Read the digest" && a.doingSince === "2026-11-04T19:01:00Z" && a.background.length === 1 && a.background[0].label === "Run the VM suite" && a.lastTs === "2026-11-04T19:01:00Z", J(a))
  const b = activityOf([...lines, U("2026-11-04T19:01:05Z", [res("t3", "ok")])])
  check("activity: a finished call leaves only the background wait", b.doing === "" && b.background.length === 1, J(b))
  check("activity: tool labels", toolLabel("Skill", { skill: "p:phase7-review" }) === "skill phase7-review" && toolLabel("Agent", { subagent_type: "p:implementer" }) === "agent implementer" && toolLabel("Workflow", { name: "p:phase4-wave" }) === "workflow p:phase4-wave")
}
check("timeline: a step line and a counted suite result are on the timeline; a bare suite line is not", inTimeline({ type: "update", auto: true, event: "step", text: "Running tests", ts: "" } as any) && inTimeline({ type: "update", auto: true, event: "suite", text: "suite: passed 3  failed 0", ts: "" } as any) && !inTimeline({ type: "update", auto: true, event: "suite", text: "suite started", ts: "" } as any))
{
  const P = (number: number, headRefName: string) => ({ number, headRefName, mergedAt: "2026-11-05T09:00:00Z", base: "stub/2026-11-03" })
  const ds = [{ id: "W-128", pr: "427" }, { id: "W-130" }, { id: "W-141" }]
  check("merges: a PR is its dossier's by pr: number or by the id in its head branch; a plan head is none", dossierOfPr(P(427, "x"), ds) === "W-128" && dossierOfPr(P(429, "fix/W-128-deferred"), ds) === "W-128" && dossierOfPr(P(1, "feat/w-130-thing"), ds) === "W-130" && dossierOfPr(P(2, "plan/W-130"), ds) === undefined)
  check("merges: a /stub fix round is the stub run's, never a dossier's after-merge (it still works in that worktree)",
    dossierOfPr(P(703, "fix/W-128-stub2026-11-18-6"), ds) === undefined && dossierOfPr(P(704, "fix/W-128-stub2026-11-18-2-12"), ds) === undefined
    && dossierOfPr(P(705, "fix/W-128-stub-cleanup"), ds) === "W-128"
    && nextMerges({}, [P(703, "fix/W-128-stub2026-11-18-6")], ds, () => false, "t").start.length === 0)
  const first = nextMerges(null, [P(427, "feat/w-128-a")], ds, () => false, "t0")
  check("merges: the first look only records a baseline", first.start.length === 0 && first.seen["427"].state === "baseline")
  const second = nextMerges(first.seen, [P(427, "feat/w-128-a"), P(429, "fix/W-128-deferred"), P(431, "fix/W-141-deferred"), P(432, "feat/w-141-b")], ds, (id) => id === "W-141", "t1")
  check("merges: a new merge starts one run per dossier; a busy dossier waits", JSON.stringify(second.start) === JSON.stringify([{ id: "W-128", prs: [429] }]) && second.seen["429"].state === "started" && second.seen["431"].state === "pending" && second.seen["432"].state === "pending", JSON.stringify(second))
  const third = nextMerges(second.seen, [], ds, () => false, "t2")
  check("merges: once free, the waiting dossier gets all its PRs in one run, and a started PR never starts again", JSON.stringify(third.start) === JSON.stringify([{ id: "W-141", prs: [431, 432] }]))
}
{
  // The dashboard's own fetch: a merge pushed to the stub reaches origin/stub/* in the main checkout; nothing else moves.
  const gd = mkdtempSync(join(tmpdir(), "fetch-"))
  const g = (cwd: string, ...a: string[]) => Bun.spawnSync(["git", "-C", cwd, "-c", "user.email=t@t", "-c", "user.name=t", ...a], { stdout: "pipe", stderr: "pipe" }).stdout.toString().trim()
  Bun.spawnSync(["git", "init", "-q", "--bare", "-b", "development", join(gd, "origin.git")])
  Bun.spawnSync(["git", "clone", "-q", join(gd, "origin.git"), join(gd, "pusher")])
  const P = join(gd, "pusher")
  g(P, "commit", "-q", "--allow-empty", "-m", "base"); g(P, "push", "-q", "origin", "HEAD:development", "HEAD:stub/2026-11-03")
  Bun.spawnSync(["git", "clone", "-q", join(gd, "origin.git"), join(gd, "main")])
  const M = join(gd, "main")
  const head0 = g(M, "rev-parse", "HEAD")
  g(P, "commit", "-q", "--allow-empty", "-m", "Merge pull request #7 from o/feat/w-7"); g(P, "push", "-q", "origin", "HEAD:stub/2026-11-03")
  const moved = await fetchStubRefs(M, 1e15)
  check("fetch: a merge pushed to the stub reaches origin/stub/* in the main checkout", moved && g(M, "log", "-1", "--format=%s", "origin/stub/2026-11-03") === "Merge pull request #7 from o/feat/w-7")
  check("fetch: the checked-out branch does not move", g(M, "rev-parse", "HEAD") === head0)
  check("fetch: at most once per interval", (await fetchStubRefs(M, 1e15 + 1000)) === false)
  check("stub list: read from origin", JSON.stringify(await stubBranches(M)) === JSON.stringify(["stub/2026-11-03"]))
  // origin unreachable: ls-remote fails. The card must not vanish: the fetched refs stand in, and the failure is not cached.
  const M2 = join(gd, "main2")
  Bun.spawnSync(["git", "clone", "-q", join(gd, "origin.git"), M2])
  g(M2, "remote", "set-url", "origin", join(gd, "gone.git"))
  check("stub list: a failed ls-remote falls back to the fetched origin/stub/* refs", JSON.stringify(await stubBranches(M2)) === JSON.stringify(["stub/2026-11-03"]))
  g(M2, "remote", "set-url", "origin", join(gd, "origin.git"))
  g(P, "push", "-q", "origin", "HEAD:stub/2026-11-10")
  check("stub list: the failure was not cached; the next call reads origin again", (await stubBranches(M2)).includes("stub/2026-11-10"))
  rmSync(gd, { recursive: true, force: true })
}
{
  // An item ruled to its own dossier links to the dossier /plan made from it, from that dossier's DEFERRED-SOURCE;
  // the same issue in another dossier follows its seed; a live /plan run shows as planning.
  const led = (id: string, extra: string) => parseDeferred(`DEFERRED:\n- D-1 bug a — x.rs:1 — r — w\n- D-7 bug b — y.rs:2 — r — w\n${extra}`)
  const mk = (id: string, items: any[]) => ({ repo: "r", id, deferred: { items } }) as any
  const w128 = mk("W-128", led("W-128", "- DEFERRED-TRIAGE: D-1 → dossier — design; seed: /plan W-128 D-1\n").items)
  const w130 = mk("W-130", led("W-130", "- DEFERRED-TRIAGE: D-7 → dossier — same as W-128 D-1; seed: /plan W-128 D-1\n").items)
  const late = parseDeferred("DEFERRED:\n- D-1 bug a — x.rs:1 — r — w\n- DEFERRED-TRIAGE: D-11 → dossier — a wake port across processes; seed: /plan W-141 D-11\n")
  check("deferred: an item triaged without a ledger line is still an item, routed, with its seed", late.items.length === 2 && late.items[1].id === "D-11" && late.items[1].state === "dossier" && late.items[1].title === "a wake port across processes" && late.items[1].seed?.src === "W-141", JSON.stringify(late.items[1]))
  check("plan link: DEFERRED-SOURCE lines are read", JSON.stringify(deferredSources("x\n- DEFERRED-SOURCE: W-128 D-1\n")) === JSON.stringify([{ src: "W-128", item: "D-1" }]))
  linkPlannedItems([w128, w130], new Map(), (k) => (k === "r.W-128.plan-D-1" ? "running" : undefined))
  check("plan link: a live /plan run shows on the item and on the same issue elsewhere", w128.deferred.items[0].planning === "running" && w130.deferred.items[1].planning === "running" && w130.deferred.items[1].seed.src === "W-128")
  linkPlannedItems([w128, w130], new Map([["r/W-128/D-1", "W-150"]]), () => "done")
  check("plan link: once planned, both items link to the one new dossier", w128.deferred.items[0].dossier === "W-150" && w130.deferred.items[1].dossier === "W-150")
}
{
  const { limitSuperseded } = await import("../questions/accounts.ts")
  check("accounts: a limit marked before an open reading no longer shows", limitSuperseded({ marked: "2026-11-06T08:53:41Z" }, { ts: "2026-11-06T11:01:17Z", windows: { five_hour: { used_percentage: 2, status: "allowed" }, seven_day: { used_percentage: 0, status: "allowed" } } })
    && !limitSuperseded({ marked: "2026-11-06T08:53:41Z" }, { ts: "2026-11-06T08:00:00Z", windows: { five_hour: { used_percentage: 2, status: "allowed" } } }))
}
{
  // Leave open on the dashboard is a drop: an open item ends dropped (deprecated), Reopen undoes it; a fixed item is untouched.
  const od = mkdtempSync(join(tmpdir(), "owner-"))
  const led = parseDeferred("DEFERRED:\n- D-1 bug a — x.rs:1 — r — w\n- D-2 bug b — y.rs:2 — r — w\n- D-3 bug c — z.rs:3 — r — w\n- DEFERRED-FIXED: D-1 abc\n")
  const base = { items: led.items, pr: "", report: false, branch: "" } as any
  writeFileSync(ownerRulingsFile("r.W-1", od), JSON.stringify({ "D-2": { drop: true }, "D-1": { drop: true }, "D-3": { keepOpen: true } }))
  const dropped = withOwnerRulings(base, "r.W-1", od)
  check("drop: an open item ends dropped with a reason; a fixed one is untouched", dropped.items[1].state === "deprecated" && dropped.items[1].ownerKept === true && !!dropped.items[1].note && dropped.items[0].state === "fixed")
  check("drop: an older keepOpen ruling already on disk reads as dropped too", dropped.items[2].state === "deprecated")
  check("drop: dropped items are not counted or swept in by Fix all", undecidedDeferred(dropped.items, false, new Set()) === 0)
  writeFileSync(ownerRulingsFile("r.W-1", od), JSON.stringify({ "D-2": { drop: false } }))
  check("drop: reopen undoes it", withOwnerRulings(base, "r.W-1", od).items[1].state === "open")
}
  check("classify: a hook suite line goes by its failed count", ev("suite: passed 31  failed 0  ignored 0  (cargo)", "suite") === "suite-green" && ev("suite: passed 2  failed 41  ignored 0  (dotnet)", "suite") === "suite-red" && ev("suite run finished", "suite") === "routine" && ev("gates: 7 passed", "gates") === "gate" && ev("PR opened: https://x/pull/1", "pr") === "pr")
  check("classify: key flags and routine flags", classify(E({ type: "stage", text: "x" })).key && classify(E({ type: "question", text: "x" })).key && !classify(E({ type: "update", text: "x", auto: true })).key && classify(E({ type: "update", text: "x", auto: true })).routine && !classify(E({ type: "update", text: "x" })).routine)
  const ups = [
    U("2026-11-02T10:30:00Z", "update", "r1", { auto: true }), U("2026-11-02T10:29:00Z", "update", "r2", { auto: true }), U("2026-11-02T10:28:00Z", "update", "r3", { auto: true }), U("2026-11-02T10:27:00Z", "update", "run_tests: suite green", { auto: true }),
    U("2026-11-02T10:20:00Z", "stage", "wave: all three returned\nmore", { stage: "Phase 4" }), U("2026-11-02T10:10:00Z", "stage", "contract committed", { stage: "Phase 3" }), U("2026-11-02T10:05:00Z", "update", "single routine", { auto: true }), U("2026-11-02T10:01:00Z", "runner", "start /work-on W-7 in /r"),
  ]
  const tq: any = { id: "r.W-7.Q1", state: "answered", repo: "r", dossier: "W-7", root: "", text: "Which?", options: [], recommendation: "", blocks: "", ts: "2026-11-02T10:12:00Z", answer: null, lines: [
    { ts: "2026-11-02T10:12:00Z", from: "agent", kind: "question", text: "Which?" }, { ts: "2026-11-02T10:25:00Z", from: "owner", kind: "answer", text: "A", option: "A" }] }
  const entries = mergeTimeline({ updates: ups, questions: [tq], names: { "3": "Contract", "4": "Fan out" }, view: "all" })
  const groups = groupByPhase(entries)
  check("group: phases newest first, only the first is current", groups.map((g) => g.label).join("|") === "Phase 4 — Fan out|Phase 3 — Contract|Setup" && groups[0].current && !groups[1].current && !groups[2].current, groups.map((g) => g.label).join("|"))
  check("group: summary is the first line of the checkpoint, counts per phase", groups[0].summary === "wave: all three returned" && groups[1].summary === "contract committed" && groups[1].counts.questions === 1 && groups[0].counts.updates === 5, JSON.stringify(groups.map((g) => [g.summary, g.counts])))
  check("group: a question and its answer belong to the phase of the question", groups[1].items.some((i) => i.kind === "question") && groups[1].items.some((i) => i.kind === "answered") && !groups[0].items.some((i) => i.kind === "answered"))
  check("group: runs of routine lines collapse into +N, a lone one stays, key events stay out", groups[0].items.map((i) => i.kind).join("|") === "more|suite-green|stage" && (groups[0].items[0] as any).entries.length === 3 && groups[2].items.some((i) => i.kind === "routine" || i.kind === "more"), groups[0].items.map((i) => i.kind).join("|"))
  check("group: finished phases carry a duration, the oldest line of a phase is last", groups[1].durationMs === 10 * 60_000 && groups[0].items[groups[0].items.length - 1].kind === "stage", String(groups[1].durationMs))
  const np = nowPanel(entries, groups, { runner: "running", waiting: ["r.W-7.Q2"], fallbackPhase: "4" })
  check("now: phase, step, since, newest meaningful update (not routine), runner, waiting", np.phase.startsWith("Phase 4") && np.step === 4 && np.since === "2026-11-02T10:20:00Z" && np.doing?.text === "run_tests: suite green" && np.doing.kind === "suite-green" && np.runner === "running" && np.waiting[0] === "r.W-7.Q2", JSON.stringify(np))
  const ne = nowPanel([], [], { fallbackPhase: "plan" })
  check("now: an empty run has no groups and no current update", groupByPhase([]).length === 0 && ne.doing === null && ne.phase === "" && ne.step === null)
  const sg = groupByPhase(mergeTimeline({ updates: [U("2026-11-02T11:00:00Z", "update", "stub step done")], questions: [], extra: parseRecord("## Step 1 — cut (2026-11-01)\nbranch cut\n## Step 2 — integrate (2026-11-02)\nfirst\n", "2026-10-31").map((e) => ({ ...e, text: "" })), unit: "Step" }), "Before the first step")
  check("group: a stub groups by Step headings", sg.map((g) => g.label).join("|") === "Step 2 — integrate (2026-11-02)|Step 1 — cut (2026-11-01)" && sg[0].items.some((i) => i.kind !== "more" && i.entry.text === "stub step done"), sg.map((g) => g.label).join("|"))
}

// repos: ids are unique only inside one repo
{
  const t = mkdtempSync(join(tmpdir(), "asd-oq-two-"))
  for (const r of ["alpha", "beta"]) {
    mkdirSync(join(t, r, ".discovery", "dossiers"), { recursive: true })
    writeFileSync(join(t, r, ".discovery", "dossiers", "W-001-x.md"), `---\nid: W-001\ntitle: ${r} one\nstatus: ready\n---\n# W-001\n`)
  }
  const picked2 = await pickDossiersByRepo([join(t, "alpha"), join(t, "beta")], async (wt) => wt)
  check("repos: two repos sharing a dossier id both keep it", picked2.length === 2 && picked2.map((d) => d.front.title).sort().join("|") === "alpha one|beta one" && picked2.every((d) => d.main === d.worktree))
  const runsX = [{ repo: "alpha", id: "W-001", main: "/a", worktree: "/a" }, { repo: "beta", id: "W-001", main: "/b", worktree: "/b-W-001" }, { repo: "beta", id: "W-002", main: "/b", worktree: "/b" }]
  const qq = (repo: string, root: string, dossier = "W-001") => ({ repo, root, dossier })
  check("repos: a question belongs to the repo that named it or whose checkout holds its root", questionRepo(qq("alpha", ""), runsX) === "alpha" && questionRepo(qq("zzz", "/b-W-001/src"), runsX) === "beta" && questionRepo(qq("zzz", ""), runsX) === undefined && questionRepo(qq("zzz", "", "W-002"), runsX) === "beta")
  // W-021: podcast's question arrived before its run of W-021 did; only the other repo had a W-021 then.
  const runsY = [{ repo: "alpha", id: "W-021", main: "/a", worktree: "/a" }, { repo: "beta", id: "W-002", main: "/b", worktree: "/b" }]
  check("repos: a question's own known repo wins over another repo's only run of the same dossier id", questionRepo(qq("beta", "/b", "W-021"), runsY) === "beta" && questionRepo(qq("zzz", "", "W-021"), runsY) === "alpha")
  rmSync(t, { recursive: true, force: true })
  check("view: done shows the dossier, running or with updates the run, otherwise the dossier", viewFor("done", false, 5) === "dossier" && viewFor("building", false, 0) === "run" && viewFor("ready", true, 0) === "run" && viewFor("ready", false, 2) === "run" && viewFor("ready", false, 0) === "dossier" && viewFor("planned", false, 1) === "run")
  const mkStub = (branch: string, state: string, cut: string) => ({ branch, cut, state, stage: "", refAge: cut, pr: null, dossiers: [] }) as any
  {
    const st = [{ branch: "stub/2026-10-24", cut: "2026-10-24", state: "integrating" as const, pr: {} }, { branch: "stub/2026-10-31", cut: "2026-10-31", state: "accepting" as const, pr: null }, { branch: "stub/2026-09-01", cut: "2026-09-01", state: "merged" as const, pr: {} }]
    const ds = [{ id: "W-1", status: "building", pr: "#41" }, { id: "W-2", status: "review", pr: "" }, { id: "W-3", status: "building" }, { id: "W-4", status: "ready" }, { id: "W-5", status: "planned", live: false }, { id: "W-6", status: "building", pr: "" }]
    const m = stubMembers(st, ds, { "stub/2026-10-24": [{ number: 41, headRefName: "feat/x" }, { number: 50, headRefName: "plan/W-6-plan" }, { number: 51, headRefName: "feat/W-2-thing" }, { number: 52, headRefName: "feat/W-4-r" }], "stub/2026-10-31": [] })
    check("stubMembers: a PR into the stub places its dossier (pr: field or id in head)", m["stub/2026-10-24"]?.map((x) => x.id).sort().join() === "W-1,W-2" && m["stub/2026-10-24"].every((x) => !x.noPr))
    {
      const mb = stubMembers([{ branch: "stub/2026-11-18", cut: "2026-11-18", state: "accepting" as const, pr: null }], [{ id: "W-199", status: "done", pr: "null", branch: "docs/harness2-ingest" }, { id: "W-200", status: "done", pr: "null" }], { "stub/2026-11-18": [{ number: 597, headRefName: "docs/harness2-ingest" }] })
      check("stubMembers: a PR whose head is the dossier's branch: field places it (and only it)", mb["stub/2026-11-18"]?.map((x) => x.id + ":" + x.noPr).join() === "W-199:false")
      const ob = outsideStubPrs(["stub/2026-11-18"], [{ id: "W-199", status: "done", pr: "null", branch: "docs/harness2-ingest" }], [{ number: 598, headRefName: "docs/harness2-ingest", baseRefName: "development", url: "u" }])
      check("outsideStubPrs: a PR into development whose head is the dossier's branch: field is that dossier's", ob.length === 1 && ob[0].id === "W-199")
    }
    check("stubMembers: building without a PR goes under the accepting stub with noPr", m["stub/2026-10-31"]?.map((x) => x.id + ":" + x.noPr).sort().join() === "W-3:true,W-6:true")
    check("stubMembers: plan merges never count and ready/planned never appear", !JSON.stringify(m).includes("W-4") && !JSON.stringify(m).includes("W-5") && !m["stub/2026-10-24"].some((x) => x.id === "W-6") && !m["stub/2026-09-01"])
    {
      const pr = (number: number, head: string, base: string, mergeable = "MERGEABLE") => ({ number, headRefName: head, baseRefName: base, url: "https://x/pull/" + number, mergeable })
      const o = outsideStubPrs(["stub/2026-11-15"], [{ id: "W-017", status: "done", pr: "https://github.com/o/r/pull/31" }, { id: "W-020", status: "done", pr: "#40" }],
        [pr(31, "feat/W-017-podcast", "development", "CONFLICTING"), pr(36, "fix/W-017-deferred", "feat/W-017-podcast"), pr(41, "feat/W-020-x", "stub/2026-11-15"), pr(42, "feat/other", "feat/W-020-x"), pr(43, "plan/W-017-p", "development")])
      check("outsideStubPrs: a done dossier's PR into development and the PR stacked on it are listed outside", o.length === 1 && o[0].id === "W-017" && o[0].prs.map((x) => x.number + ">" + x.base + ":" + x.mergeable).join() === "31>development:CONFLICTING,36>feat/W-017-podcast:MERGEABLE")
      check("outsideStubPrs: a PR into an open stub, a PR stacked on it, and plan PRs are not outside", !JSON.stringify(o).includes("W-020") && !o[0].prs.some((x) => [41, 42, 43].includes(x.number)))
      check("outsideStubPrs: a PR into a merged (not open) stub branch is outside; no open PRs gives none", outsideStubPrs([], [{ id: "W-1", status: "done", pr: "#5" }], [pr(5, "feat/a", "stub/old")])[0]?.prs[0]?.number === 5 && outsideStubPrs(["stub/a"], [], []).length === 0)
    }
    const m2 = stubMembers([{ branch: "stub/a", cut: "2026-01-01", state: "integrating", pr: {} }], [{ id: "W-9", status: "ready", live: true }], {})
    check("stubMembers: with no accepting stub the newest open stub takes it; a live runner counts", m2["stub/a"]?.[0]?.id === "W-9" && m2["stub/a"][0].noPr)
    {
      const sx = [{ branch: "stub/x", cut: "2026-11-07", state: "accepting" as const, pr: null }]
      const mx = stubMembers(sx, [{ id: "W-130", status: "done", pr: "#426", live: true }, { id: "W-131", status: "done", pr: "#427" }, { id: "W-132", status: "done", pr: "#430", live: true }], { "stub/x": [{ number: 430, headRefName: "fix/deferred-x" }] })
      check("stubMembers: a done dossier with a live follow-up run and a merged old pr goes under the accepting stub with noPr", mx["stub/x"]?.some((x) => x.id === "W-130" && x.noPr === true))
      check("stubMembers: a done dossier with no live runner stays off the stub", !JSON.stringify(mx).includes("W-131"))
      check("stubMembers: a live done dossier whose pr is an open PR into the stub is placed once, noPr false", mx["stub/x"]?.filter((x) => x.id === "W-132").length === 1 && mx["stub/x"].find((x) => x.id === "W-132")?.noPr === false)
    }
    check("stubMembers: no open stub, no members", Object.keys(stubMembers([{ branch: "stub/z", cut: "2026-01-01", state: "merged", pr: {} }], [{ id: "W-3", status: "building" }], {})).length === 0)
  }
    {
      // Batches in parallel: `batch: X` parks a dossier under the accepting branch of its own batch only.
      const pat = "feature/<name>"
      const sb = [{ branch: "feature/alpha", cut: "2026-11-01", state: "accepting" as const, pr: null }, { branch: "feature/beta", cut: "2026-11-02", state: "accepting" as const, pr: null }, { branch: "feature/alpha-0", cut: "2026-10-01", state: "merged" as const, pr: {} }]
      const mb = stubMembers(sb, [{ id: "W-1", status: "building", batch: "alpha" }, { id: "W-2", status: "building", batch: "beta" }, { id: "W-3", status: "building" }, { id: "W-4", status: "building", batch: "gamma" }], {}, pat)
      check("stubMembers: two batches at once, each batched dossier is under its own batch's branch", mb["feature/alpha"]?.map((x) => x.id).join() === "W-1" && mb["feature/beta"]?.some((x) => x.id === "W-2") === true && !mb["feature/alpha"]?.some((x) => x.id === "W-2"), JSON.stringify(mb))
      check("stubMembers: no batch goes under the accepting branch as before; a batch with no branch yet is not shown", mb["feature/beta"]?.some((x) => x.id === "W-3" && x.noPr) === true && !JSON.stringify(mb).includes("W-4"), JSON.stringify(mb))
      const nb = stubMembers(sb, [{ id: "W-1", status: "building", batch: "alpha" }], {})
      check("stubMembers: without the batch pattern, `batch:` is ignored (one accepting branch)", nb["feature/beta"]?.[0]?.id === "W-1", JSON.stringify(nb))
      const nx = stubMembers([{ branch: "feature/alpha", cut: "2026-11-01", state: "integrating" as const, pr: {} }, { branch: "feature/alpha-2", cut: "2026-11-02", state: "accepting" as const, pr: null }], [{ id: "W-1", status: "building", batch: "alpha" }], {}, pat)
      check("stubMembers: a later cut of the batch (feature/alpha-2) is the batch's accepting branch", nx["feature/alpha-2"]?.[0]?.id === "W-1" && !nx["feature/alpha"], JSON.stringify(nx))
      check("inBatch: feature/alpha and feature/alpha-2 are batch alpha, feature/alpha-beta and feature/beta are not; a date pattern has no batch",
        inBatch(pat, "alpha", "feature/alpha") && inBatch(pat, "alpha", "feature/alpha-2") && !inBatch(pat, "alpha", "feature/alpha-beta") && !inBatch(pat, "alpha", "feature/beta") && !inBatch("stub/<date>", "alpha", "stub/2026-11-03"))
      {
        // A numbered /plan run (no dossier file yet) parks by the batch its brief names, like a dossier with `batch:`.
        const ob = [{ branch: "feature/outlook", pr: null }, { branch: "feature/rfq-last-mile", pr: { number: 4028 } }]
        check("acceptingStubFor: a batch parks under its own batch's branch, even when another branch is newer and accepting",
          acceptingStubFor(ob, "rfq-last-mile", pat)?.branch === "feature/rfq-last-mile", JSON.stringify(acceptingStubFor(ob, "rfq-last-mile", pat)))
        check("acceptingStubFor: no batch, or no batch pattern, falls back to the accepting branch; a batch with no open branch has none",
          acceptingStubFor(ob, "", pat)?.branch === "feature/outlook" && acceptingStubFor(ob, "rfq-last-mile", "stub/<date>")?.branch === "feature/outlook" && acceptingStubFor(ob, "gamma", pat) === undefined)
        check("briefBatch: the brief's `batch: <name>`, anywhere in it; none or a malformed name is no batch",
          briefBatch("Slice 3 of the lifecycle. batch: rfq-last-mile. Part of Rik's plan") === "rfq-last-mile" && briefBatch("# Title\n\nbatch: global-search\n") === "global-search"
          && briefBatch("no batch here") === "" && briefBatch("batch: Bad_Name") === "" && briefBatch("the batch:rfq-last-mile") === "rfq-last-mile")
        check("planStubFor: with unbatched own, a plan run that names no batch gets its own branch later, so it sits on no open stub yet",
          planStubFor(ob, "", pat, "own") === undefined && planStubFor(ob, "rfq-last-mile", pat, "own")?.branch === "feature/rfq-last-mile" && planStubFor(ob, "", pat, "shared")?.branch === "feature/outlook")
        const page = readFileSync(join(import.meta.dir, "..", "questions", "page.ts"), "utf8")
        check("page: a numbered /plan run is placed by its batch, not on the newest open stub", page.includes("planStubFor(") && !page.includes("os0.branch === s.branch"))
      }
      const f = ".discovery/dossiers/W-001-organization-specific-impact-types.md"
      check("dossierBatch: shared keeps no batch as none, own derives it from the file name, `batch:` wins either way",
        dossierBatch(undefined, f, "shared") === "" && dossierBatch(undefined, f, "own") === "organization-specific-impact-types"
        && dossierBatch("rfq-last-mile  # parent", f, "own") === "rfq-last-mile" && dossierBatch("Bad_Name", f, "own") === "" && dossierBatch(undefined, "W-001.md", "own") === "")
      const own = stubMembers([{ branch: "feature/organization-specific-impact-types", cut: "2026-11-01", state: "accepting" as const, pr: null }, { branch: "feature/other", cut: "2026-11-02", state: "accepting" as const, pr: null }],
        [{ id: "W-1", status: "building", batch: dossierBatch(undefined, f, "own") }], {}, pat)
      check("stubMembers: a dossier on its own batch parks under its own feature branch only", own["feature/organization-specific-impact-types"]?.[0]?.id === "W-1" && !own["feature/other"], JSON.stringify(own))
    }
  const os = openStubs([mkStub("stub/2026-10-24", "merged", "2026-10-24"), mkStub("stub/2026-10-31", "accepting", "2026-10-31"), mkStub("release/W-115", "integrating", "2026-10-29")])
  check("stubs: every stub that is not merged is open, newest first", os.map((x) => x.branch).join("|") === "stub/2026-10-31|release/W-115")
}

// Slack progress thread: which lines become messages (pure, no network)
{
  const o = { repo: "demo", id: "W-7", title: "Seven", link: "http://127.0.0.1:1/repo/demo/W-7" }
  const U = (kind: string, text: string, extra: object = {}) => ({ ts: "t", kind, text, ...extra }) as any
  const m = (u: any) => slackMessageFor(u, o)
  check("slack run: the first start line opens the thread with repo, id and title", m(U("runner", "start /work-on W-7 in /r"))?.role === "open" && m(U("runner", "start /work-on W-7 in /r"))!.text.startsWith("▶ demo · W-7 — Seven") && m(U("runner", "start /work-on W-7 in /r"))!.text.includes(o.link))
  check("slack run: stage done, waiting, answered, failed and done reply", m(U("stage", "contract committed", { stage: "Phase 3" }))?.role === "reply" && m(U("runner", "waiting on Q1", { state: "waiting" }))?.text.includes("Waiting on you") === true && m(U("runner", "answered Q1"))?.role === "reply" && m(U("runner", "failed: boom", { state: "failed" }))?.role === "reply" && m(U("runner", "done", { state: "done" }))?.text.includes("Done") === true)
  check("slack run: auto routine lines and plain notes never post", m(U("update", "suite green", { auto: true })) === null && m(U("stage", "x", { auto: true })) === null && m(U("update", "a note")) === null && m(U("runner", "stage 3 start")) === null)
  const chrono = [U("update", "early", {}), U("runner", "waiting on Q0"), U("runner", "start /work-on W-7"), U("update", "r", { auto: true }), U("stage", "contract", { stage: "Phase 3" }), U("runner", "start /work-on W-7 (resume)"), U("runner", "done", { state: "done" })]
  const p = pendingSlack(chrono, 0, false, o)
  check("slack run: a thread starts at its opener, a resume does not open a second one", p.upto === 7 && p.msgs.map((x) => x.role).join("|") === "open|reply|reply" && pendingSlack(chrono, 5, true, o).msgs.length === 1 && pendingSlack(chrono, 7, true, o).msgs.length === 0, p.msgs.map((x) => x.role).join("|"))
}
// controls: eligibility
{
  const st = (m: Record<string, string>) => (id: string) => m[id]
  const run = (status: string, blockedBy: string[], runner: any = null) => ({ status, blockedBy, runner })
  const rn = (state: string, root = "/r") => ({ state, stage: "", pid: 1, started: "", root }) as any
  {
    // A /plan started from a free-text seed claims W-218 mid-run while its dossier reads planned: no Start, the card names that run.
    const fx = join(import.meta.dir, "fixtures", "planning-runs")
    const pl = planningRuns("r", fx)
    check("planning: live seed / plan-D runs name their claimed ids; finished, stopped and work-on runs do not (same fixture as planning_runs.py --selftest)",
      Object.keys(pl).sort().join() === "K-13,W-035,W-218,W-219,W-220" && pl["W-035"].key === "r.seed-minted" && pl["W-218"].key === "r.seed-webhook-rate-limit" && pl["K-13"].key === "r.K-2.plan-D-1" && pl["W-218"].state === "running" && pl["K-13"].state === "queued", JSON.stringify(pl))
    check("planning: the async read (used per request, no sync fs) returns the same claims, twice (cached)", JSON.stringify(await planningRunsAsync("r", fx)) === JSON.stringify(pl) && JSON.stringify(await planningRunsAsync("r", fx)) === JSON.stringify(pl))
    const live = controlsFor({ status: "planned", blockedBy: [], runner: null, planning: pl["W-218"] }, st({}))
    check("planning: a planned dossier claimed by a live seed run offers no Start or Resume", !live.start.show && !live.resume.show)
    const dup = controlsFor({ status: "planned", blockedBy: [], runner: { state: "running", command: "plan" } as any, planning: pl["W-218"] }, st({}))
    check("planning: claimed by a live seed run AND its own duplicate runner active: Stop shown, Start and Resume hidden", dup.stop.show && !dup.start.show && !dup.resume.show)
    check("planning: the seed run finished or dead, Start (plan) is back", controlsFor({ status: "planned", blockedBy: [], runner: null, planning: null }, st({})).start.show && !planningRuns("r", fx)["W-77"] && !planningRuns("r", fx)["W-78"])
    // An empty dossier file a seed created is its claim before the run names the id (podcast W-037/W-038, 2026-11-25).
    const ptmp = mkdtempSync(join(tmpdir(), "asd-ph-")), pruns = join(ptmp, "runs"), proot = join(ptmp, "repo"), pdd = join(proot, ".discovery", "dossiers")
    mkdirSync(pruns, { recursive: true }); mkdirSync(pdd, { recursive: true })
    const seedRec = (slug: string, state = "running") => writeFileSync(join(pruns, `q.seed-${slug}.runner.json`), JSON.stringify({ command: "plan", state, root: proot, started: "2020-01-01T00:00:00Z" }))
    for (const slug of ["alb-edge-hardening", "audio-studio-frontend", "cognito-oidc-provider"]) seedRec(slug)
    for (const [n, b] of [["W-037-cognito-oidc-provider.md", ""], ["W-038-audio-studio-frontend-live-api.md", ""], ["W-039-unrelated-thing.md", ""], ["W-036-done.md", "---\nstatus: ready\n---\n"]]) writeFileSync(join(pdd, n), b)
    writeFileSync(join(pruns, "q.seed-alb-edge-hardening.jsonl"), JSON.stringify({ kind: "stage", text: "Dossier id W-040 minted locally (claim_id gave W-014)" }) + "\n")
    const ph = planningRuns("q", pruns)
    check("planning: an empty dossier file goes to the seed whose slug it carries, none with several seeds and no slug; 'minted' claims (same cases as planning_runs.py)",
      JSON.stringify(Object.fromEntries(Object.entries(ph).map(([k, v]) => [k, v.key]).sort())) === JSON.stringify({ "W-037": "q.seed-cognito-oidc-provider", "W-038": "q.seed-audio-studio-frontend", "W-040": "q.seed-alb-edge-hardening" }), JSON.stringify(ph))
    check("planning: the async read gives the same placeholder claims", JSON.stringify(await planningRunsAsync("q", pruns)) === JSON.stringify(ph))
    seedRec("alb-edge-hardening", "done"); seedRec("audio-studio-frontend", "done")
    check("planning: one live planning run owns an empty file it could have made; an older file is no claim",
      planningRuns("q", pruns)["W-039"]?.key === "q.seed-cognito-oidc-provider" && (utimesSync(join(pdd, "W-039-unrelated-thing.md"), 1e9, 1e9), !planningRuns("q", pruns)["W-039"]))
    writeFileSync(join(pdd, "W-041-rfq-outcome.md"), "---\nid: W-041\nstatus: planned\n---\n\n## Build log\n\n- QUESTION: Q1 ticket (q.seed-cognito-oidc-provider.Q1) — new ticket\n")
    writeFileSync(join(pdd, "W-042-other.md"), "---\nid: W-042\n---\n- QUESTION: Q1 (q.seed-cognito-oidc-provider-two.Q1)\n")
    const bl = planningRuns("q", pruns)
    check("planning: a dossier whose Build log names a live seed run's own question is its claim (envoy W-009); a longer key is not (same case as planning_runs.py)",
      bl["W-041"]?.key === "q.seed-cognito-oidc-provider" && !bl["W-042"], JSON.stringify(bl))
    check("planning: the async read gives the same build-log claims", (await planningRunsAsync("q", pruns))["W-041"]?.key === "q.seed-cognito-oidc-provider")
    // A /plan keyed by a ticket (envoy ENG-799, 2026-12-08): the dossier whose front matter names the ticket is its claim.
    writeFileSync(join(pdd, "W-050-approver-routing.md"), "---\nid: W-050\nstatus: planned\nticket: ENG-799\n---\n\nticket: ENG-800 in the body is no link\n")
    writeFileSync(join(pdd, "W-051-labels.md"), "---\nid: W-051\nstatus: planned\nticket: \"ENG-800\"\n---\n")
    const tRun = (key: string, state = "running", root = proot) =>
      writeFileSync(join(pruns, `q.${key}.runner.json`), JSON.stringify({ command: "plan", state, root, started: "2020-01-01T00:00:00Z" }))
    tRun("ENG-799")
    const tk = planningRuns("q", pruns)
    check("planning: a live ticket-keyed /plan claims the dossier whose front matter names its ticket (envoy W-016)",
      tk["W-050"]?.key === "q.ENG-799" && !tk["W-051"], JSON.stringify(tk))
    check("planning: the async read gives the same ticket claim", (await planningRunsAsync("q", pruns))["W-050"]?.key === "q.ENG-799")
    tRun("ENG-799", "done"); tRun("W-050"); tRun("W-051", "running", "")
    const tk2 = planningRuns("q", pruns)
    check("planning: a finished ticket run frees the dossier; a run keyed by a dossier's own id, or with no root, is no ticket run",
      !tk2["W-050"] && !tk2["W-051"], JSON.stringify(tk2))
    rmSync(ptmp, { recursive: true, force: true })
  }
  check("controls: a ticket key in blocked_by resolves to its dossier; an unplanned one stays and keeps blocking", (() => {
    const bb = resolveTicketBlockers(blockedByOf("[ENG-783, ENG-900, W-3]"), (k) => (k === "ENG-783" ? "W-9" : undefined))
    const done = controlsFor({ status: "ready", blockedBy: bb, runner: null }, (id) => (id === "W-9" || id === "W-3" ? "done" : undefined))
    const met = controlsFor({ status: "ready", blockedBy: ["W-9"], runner: null }, () => "done")
    return JSON.stringify(bb) === '["W-9","ENG-900","W-3"]' && !done.start.ok && done.start.reason === "blocked by ENG-900" && met.start.ok
  })())
  check("controls: PR-<n> in blocked_by is its own kind: never resolved as a ticket key, merged or stackable frees, closed or unknown blocks", (() => {
    const bb = resolveTicketBlockers(blockedByOf("[PR-4165, PR-4166, ENG-1]"), (k) => (k === "PR-4165" || k === "ENG-1" ? "W-9" : undefined))
    const idOfNoPr = resolveTicketBlockers(blockedByOf("[PR-4165]"), (k) => (isPrBlocker(k) ? undefined : "W-9"))
    const st = (m: Record<string, string>) => (id: string) => m[id]
    const free = controlsFor({ status: "ready", blockedBy: ["PR-4165", "PR-4166"], runner: null }, st({ "PR-4165": prBlockerStatus({ state: "MERGED" }, false)!, "PR-4166": prBlockerStatus({ state: "OPEN" }, true)! }))
    const closed = controlsFor({ status: "ready", blockedBy: ["PR-4165", "PR-4166"], runner: null }, st({ "PR-4165": prBlockerStatus({ state: "MERGED" }, false)!, "PR-4166": prBlockerStatus({ state: "CLOSED" }, true)! }))
    const unknown = controlsFor({ status: "ready", blockedBy: ["PR-4180"], runner: null }, st({ "PR-4180": prBlockerStatus(null, true) as any }))
    return JSON.stringify(blockedByOf("[PR-4165, W-1]")) === '["PR-4165","W-1"]' && bb.includes("PR-4165") === false && JSON.stringify(idOfNoPr) === '["PR-4165"]'
      && isPrBlocker("PR-4165") && !isPrBlocker("ENG-1") && !isPrBlocker("W-12")
      && prBlockerStatus({ state: "MERGED" }, false) === "done" && prBlockerStatus({ state: "OPEN" }, true) === "done" && prBlockerStatus({ state: "OPEN" }, false) === "open"
      && prBlockerStatus({ state: "CLOSED" }, true) === "closed" && prBlockerStatus(null, true) === undefined
      && free.start.ok && !closed.start.ok && closed.start.reason === "blocked by PR-4166 (closed, not merged)" && !unknown.start.ok && unknown.start.reason === "blocked by PR-4180"
  })())
  check("controls: blocked_by ids are read from a list value", JSON.stringify(blockedByOf("[W-1, W-22]")) === '["W-1","W-22"]' && blockedByOf("[]").length === 0 && blockedByOf(undefined).length === 0)
  check("controls: start needs ready and every blocker done", controlsFor(run("ready", []), st({})).start.ok && controlsFor(run("ready", ["W-1"]), st({ "W-1": "done" })).start.ok && !controlsFor(run("ready", ["W-1"]), st({ "W-1": "building" })).start.ok && controlsFor(run("ready", ["W-1", "W-2"]), st({ "W-1": "done" })).start.reason === "blocked by W-2" && !controlsFor(run("building", []), st({})).start.show)
  check("controls: a planned dossier's Start plans it, a ready one's builds it; resume reruns the flow that stopped", controlsFor(run("planned", []), st({})).start.show && controlsFor(run("planned", []), st({})).start.command === "plan" && controlsFor(run("planned", ["W-9"]), st({ "W-9": "building" })).start.ok
    && controlsFor(run("ready", []), st({})).start.command === "work-on" && controlsFor(run("planned", [], { ...rn("stopped"), command: "plan" } as any), st({})).resume.command === "plan")
  check("controls: resume for a stopped or failed runner of a dossier that is not done", controlsFor(run("building", [], rn("stopped")), st({})).resume.show && controlsFor(run("ready", [], rn("failed")), st({})).resume.ok && !controlsFor(run("done", [], rn("stopped")), st({})).resume.show && !controlsFor(run("building", [], rn("running")), st({})).resume.show && !controlsFor(run("building", [], rn("stopped", "")), st({})).resume.ok && !controlsFor(run("ready", [], rn("failed")), st({})).start.show)
  check("controls: stop for a running or waiting runner only", controlsFor(run("building", [], rn("waiting")), st({})).stop.show && controlsFor(run("building", [], rn("running")), st({})).stop.show && !controlsFor(run("building", [], rn("stopped")), st({})).stop.show && !controlsFor(run("ready", []), st({})).stop.show)
}
check("stubs: no open-PR inclusion left in the code", !readFileSync(join(import.meta.dir, "..", "questions", "stubs.ts"), "utf8").includes("openPrsTargeting"))

// stubs: a real git fixture (bare origin + clone) with a stub branch, a merge and a record
const git = (cwd: string, ...a: string[]) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", ...a], { cwd, stdio: "pipe" }).toString()
const origin = join(rdir, "origin.git"), repoC = join(rdir, "repoC")
mkdirSync(origin); git(origin, "init", "--bare", "-b", "development")
git(rdir, "clone", origin, repoC)
git(repoC, "checkout", "-b", "development"); writeFileSync(join(repoC, "a.txt"), "a"); git(repoC, "add", "."); git(repoC, "commit", "-m", "init"); git(repoC, "push", "origin", "development")
git(repoC, "checkout", "-b", "stub/2026-11-02"); git(repoC, "push", "origin", "stub/2026-11-02")
git(repoC, "checkout", "-b", "feat/w9"); writeFileSync(join(repoC, "b.txt"), "b"); git(repoC, "add", "."); git(repoC, "commit", "-m", "work")
git(repoC, "checkout", "stub/2026-11-02"); git(repoC, "merge", "--no-ff", "feat/w9", "-m", "Merge pull request #12 from o/feat-w9"); git(repoC, "push", "origin", "stub/2026-11-02")
git(repoC, "fetch", "origin")
mkdirSync(join(repoC, ".discovery", "dossiers"), { recursive: true }); mkdirSync(join(repoC, ".discovery", "analysis"), { recursive: true })
writeFileSync(join(repoC, ".discovery", "dossiers", "W-9-nine.md"), "---\nid: W-9\ntitle: Nine\nstatus: done\npr: https://x/pull/12\n---\n# W-9\n\n## Problem\nNine is broken.\n")
writeFileSync(join(repoC, ".discovery", "dossiers", "W-10-ten.md"), "---\nid: W-10\ntitle: Ten\nstatus: ready\n---\n# W-10\n\nTen paragraph.\n")
writeFileSync(join(repoC, ".discovery", "analysis", "stub-2026-11-02-x.md"), rec)
writeFileSync(join(repoC, ".discovery", "dossiers", "W-11-eleven.md"), "---\nid: W-11\ntitle: Eleven\nstatus: ready\nblocked_by: [W-9]\n---\n# W-11\n\nEleven paragraph.\n")
writeFileSync(join(repoC, ".discovery", "dossiers", "W-12-twelve.md"), "---\nid: W-12\ntitle: Twelve\nstatus: ready\nblocked_by: [W-9, W-10]\n---\n# W-12\n")
writeFileSync(join(repoC, ".discovery", "dossiers", "W-13-thirteen.md"), "---\nid: W-13\ntitle: Thirteen\nstatus: building\n---\n# W-13\n\n## Build log\n- Phase 3 x\n")
writeFileSync(join(repoC, ".discovery", "dossiers", "W-14-fourteen.md"), "---\nid: W-14\ntitle: Fourteen\nstatus: review\npr: https://x/pull/13\n---\n# W-14\n")
writeFileSync(join(repoC, ".discovery", "analysis", "stub-2026-11-02.md"), rec)
const recordedRoot = join(rdir, "recorded-root")
const argvLog = join(rdir, "argv.log"), fakeRunner = join(rdir, "fake_runner.py")
writeFileSync(fakeRunner, "import os, sys\nopen(os.environ['ASD_FAKE_ARGV'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\nprint('fake runner ok, pid 4242')\n")
// views: Timeline vs Activity, spawn rows, legacy lines, non-git repo label (pure)
{
  const A = (ts: string, text: string, extra: object = {}) => ({ ts, kind: "update", text, auto: true, ...extra }) as any
  const N = (ts: string, text: string, kind = "update") => ({ ts, kind, text }) as any
  const ups = [ // newest first, as the store returns them
    A("2026-11-02T10:12:00Z", "other thing", { event: "other" }), A("2026-11-02T10:11:00Z", "tool crashed and failed", { event: "other" }),
    A("2026-11-02T10:10:00Z", "x: orphan", { event: "spawn-done", agent_id: "zz", status: "done" }),
    A("2026-11-02T10:09:00Z", "workflow started: build — 3 agents", { event: "workflow" }),
    A("2026-11-02T10:08:00Z", "PR 12 opened", { event: "pr" }), A("2026-11-02T10:07:30Z", "gates: green", { event: "gates" }), A("2026-11-02T10:07:00Z", "suite: 10 passed", { event: "suite" }),
    A("2026-11-02T10:06:00Z", "no id agent: lone", { event: "spawn", status: "done" }),
    A("2026-11-02T10:05:30Z", "implementer: pkg b", { event: "spawn-done", agent_id: "b", status: "contract-change" }),
    A("2026-11-02T10:05:00Z", "unit-test-author: pkg a", { event: "spawn-done", agent_id: "a", status: "gap" }),
    A("2026-11-02T10:04:00Z", "implementer: pkg b", { event: "spawn", agent_id: "b", status: "running" }),
    A("2026-11-02T10:03:30Z", "reviewer: never finished", { event: "spawn", agent_id: "c", status: "running" }),
    A("2026-11-02T10:03:00Z", "unit-test-author: pkg a", { event: "spawn", agent_id: "a", status: "running" }),
    A("2026-11-02T10:02:00Z", "log: wrote section", { event: "log" }), N("2026-11-02T10:01:30Z", "agent note"), N("2026-11-02T10:01:00Z", "runner: started", "runner"),
    N("2026-11-02T10:00:00Z", "wave", "stage")]
  const tl = mergeTimeline({ updates: ups, questions: [] }), ac = mergeTimeline({ updates: ups, questions: [], view: "activity" })
  const texts = (es: any[]) => es.filter((e) => e.type !== "boundary").map((e) => e.text)
  check("views: Timeline is for people — notes, PRs and one line per spawn; no commands, checkpoints or runner bookkeeping",
    ["agent note", "PR 12 opened"].every((t) => texts(tl).includes(t)) && texts(tl).filter((t) => t.includes(": pkg")).length === 2 &&
    !texts(tl).some((t) => ["log: wrote section", "other thing", "x: orphan", "runner: started", "wave", "suite: 10 passed", "gates: green", "workflow started: build — 3 agents", "tool crashed and failed"].includes(t)), JSON.stringify(texts(tl)))
  check("views: Activity is every automatic line, raw (log, other, spawn and spawn-done), and no notes", texts(ac).length === 14 && texts(ac).includes("log: wrote section") && texts(ac).includes("other thing") && texts(ac).filter((t) => t.includes("pkg")).length === 4 && !texts(ac).includes("agent note"), JSON.stringify(texts(ac)))
  const sp = (id: string) => tl.find((e) => e.event === "spawn" && e.agentId === id)!
  check("spawn: merged with its spawn-done: status from the done line, duration from both timestamps", sp("a").status === "gap" && sp("a").durationMs === 120_000 && sp("b").status === "contract-change" && sp("b").durationMs === 90_000)
  check("spawn: no done line keeps its own status, no duration", sp("c").status === "running" && sp("c").durationMs === undefined)
  check("spawn: no agent_id keeps its own status", tl.find((e) => e.text === "no id agent: lone")?.status === "done" && mergeSpawns([...ups].reverse()).length === ups.length - 2)
  const legacy = [A("2026-11-02T11:05:00Z", "spawned reviewer: old"), A("2026-11-02T11:04:00Z", "workflow x started"), A("2026-11-02T11:03:00Z", "PR 3 opened"), A("2026-11-02T11:02:00Z", "gates: ok"), A("2026-11-02T11:01:00Z", "suite: ok"), A("2026-11-02T11:00:00Z", "log: old"), A("2026-11-02T10:59:00Z", "something")]
  const lt = mergeTimeline({ updates: legacy, questions: [] }), la = mergeTimeline({ updates: legacy, questions: [], view: "activity" })
  check("legacy: lines without event are classified by prefix", JSON.stringify(lt.map((e) => e.event)) === JSON.stringify(["spawn", "pr"]) && lt[0].status === undefined && lt[0].text === "reviewer: old" && la.length === 7 && la[6].event === "other" && la[1].event === "workflow")
  check("groups: Timeline is not collapsed, Activity collapses routine runs", groupByPhase(tl, "Setup", false).every((g) => g.items.every((i) => i.kind !== "more")) && groupByPhase(ac).some((g) => g.items.some((i) => i.kind === "more")))
  const home = mkdtempSync(join(tmpdir(), "asd-oq-home-")); mkdirSync(join(home, "Twipe", "repos", ".discovery", "dossiers"), { recursive: true }); mkdirSync(join(home, "git", ".git"), { recursive: true })
  check("repo label: a non-git root shows its path under the home dir; a git repo its basename", repoLabel(join(home, "Twipe", "repos"), home) === "Twipe/repos" && repoLabel(join(home, "git"), home) === "git" && repoLabel("/elsewhere/x", home) === "x")
  rmSync(home, { recursive: true, force: true })
}

const odir = mkdtempSync(join(tmpdir(), "asd-oq-ow-")), runsDir = mkdtempSync(join(tmpdir(), "asd-oq-rd-"))
writeFileSync(join(runsDir, "repoC.W-10.runner.json"), JSON.stringify({ pid: process.pid, state: "waiting", stage: "3", started: "s" }))
writeFileSync(join(runsDir, "repoC.W-13.runner.json"), JSON.stringify({ pid: 2 ** 22 + 77, state: "running", stage: "3", started: "s", root: recordedRoot }))
writeFileSync(join(runsDir, "repoC.W-10.runner.log"), Array.from({ length: 300 }, (_, i) => "line " + (i + 1)).join("\n") + "\n")
writeFileSync(join(runsDir, "repoB.W-7.jsonl"), [{ ts: "2026-11-02T10:00:00Z", kind: "stage", text: "contract", stage: "Phase 3" }, { ts: "2026-11-02T10:05:00Z", kind: "stage", text: "wave", stage: "Phase 4" }, { ts: "2026-11-02T10:06:00Z", kind: "update", text: "tiny" }].map((x) => JSON.stringify(x)).join("\n") + "\n")
writeFileSync(join(runsDir, "repoA.W-8.jsonl"), JSON.stringify({ ts: "2026-11-02T09:00:00Z", kind: "update", text: "planning started" }) + "\n")
writeFileSync(join(runsDir, "repoC.stub-2026-11-02.jsonl"), JSON.stringify({ ts: "2026-11-02T11:00:00Z", kind: "update", text: "stub step done" }) + "\n")
writeFileSync(join(runsDir, "repoC.W-10.jsonl"), JSON.stringify({ ts: "2026-11-02T10:00:00Z", kind: "update", text: "ten started" }) + "\n")
// Two live seed /plan runs: one already numbered its dossier (its question carries W-219), one not yet.
writeFileSync(join(runsDir, "repoC.seed-one-owner.runner.json"), JSON.stringify({ pid: process.pid, state: "waiting", stage: "2", started: "s", command: "plan", questions: ["repoC.W-219.Q6"] }))
writeFileSync(join(runsDir, "repoC.seed-one-owner.seed.md"), "One migration owner for the stack\n")
writeFileSync(join(runsDir, "repoC.seed-fresh.runner.json"), JSON.stringify({ pid: process.pid, state: "running", stage: "1", started: "s", command: "plan" }))

// server over HTTP
const sdir = mkdtempSync(join(tmpdir(), "asd-oq-srv-"))
writeFileSync(join(sdir, "demo.W-2.Q1.jsonl"), JSON.stringify(qLine) + "\n")
const blockLog = join(mkdtempSync(join(tmpdir(), "blocklog-")), "blocks.jsonl")
// A fake `claude -p` for the dashboard chat: it logs its argv and answers with what it was asked.
const cdir = mkdtempSync(join(tmpdir(), "chat-"))
const fakeClaude = join(cdir, "claude.sh")
writeFileSync(fakeClaude, `#!/bin/sh\necho "$*" >> ${cdir}/argv\nq=$(cat)\nprintf '{"result":"**echo:** %s"}\\n' "$q"\n`, { mode: 0o755 })
const proc = Bun.spawn(["/opt/homebrew/bin/bun", "--no-install", join(import.meta.dir, "..", "questions", "server.ts")], {
  env: { ...process.env, ASD_QUESTIONS_DIR: sdir, ASD_QUESTIONS_PORT: "0", ASD_QUESTIONS_NO_NOTIFY: "1", ASD_DISK_WATCH: "0", ASD_QUESTIONS_NO_SLACK: "1", ASD_SLACK_USER: "", ASD_RUNS_ROOTS: `${repoA}:${repoB}:${repoC}`, ASD_OPEN_WORK_DIR: odir, ASD_RUNS_DIR: runsDir, ASD_CLAUDE_PROJECTS: projects, ASD_RUNS_NO_GH: "1", ASD_RUNNER_BIN: fakeRunner, ASD_FAKE_ARGV: argvLog, ASD_BLOCK_LOG: blockLog, ASD_CLAUDE_BIN: fakeClaude, ASD_CHAT_DIR: join(cdir, "chats"), ASD_DM_AGENT_FILE: join(cdir, "dm-agent.json"), ASD_DELIVERY_FLOWS: join(cdir, "flows.json"), ASD_BUILD_MODEL_FILE: join(cdir, "build-model.json"), ASD_ACTIVE_REPOS_FILE: join(cdir, "no-active-repos.json") },
  stdout: "pipe", stderr: "pipe",
})
const reader = proc.stdout.getReader()
let out = ""
while (!/listening http:\/\/127\.0\.0\.1:(\d+)/.test(out)) {
  const { value, done } = await reader.read()
  if (done) break
  out += new TextDecoder().decode(value)
}
const base = out.match(/listening (http:\/\/127\.0\.0\.1:\d+)/)?.[1] ?? ""
const post = (id: string, body: unknown) => fetch(`${base}/api/questions/${id}/messages`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
try {
  check("server: started", base !== "", out)
  const page = await fetch(base + "/")
  const html = await page.text()
  check("server: page is served", page.status === 200 && html.includes("Owner questions") && html.includes("color-scheme:dark") && !/<script[^>]+src=/.test(html))
  const list: any[] = await (await fetch(`${base}/api/questions?state=open`)).json()
  check("server: GET open lists the question", list.length === 1 && list[0].id === "demo.W-2.Q1" && list[0].state === "open")
  check("server: GET one question", (await (await fetch(`${base}/api/questions/demo.W-2.Q1`)).json() as any).dossier === "W-1")
  check("server: unknown id is 404", (await fetch(`${base}/api/questions/nope`)).status === 404)
  check("server: bad kind is 400", (await post("demo.W-2.Q1", { kind: "reply", text: "x" })).status === 400)
  check("server: unknown option is 400", (await post("demo.W-2.Q1", { kind: "answer", option: "Z" })).status === 400)
  const f = await post("demo.W-2.Q1", { kind: "followup", text: "details?" })
  check("server: follow-up appended with via page", f.status === 201 && JSON.parse(readFileSync(join(sdir, "demo.W-2.Q1.jsonl"), "utf8").trim().split("\n").pop()!).via === "page")
  const a = await post("demo.W-2.Q1", { kind: "answer", option: "A", text: "sqlite" })
  check("server: first answer accepted", a.status === 201 && ((await a.json()) as any).state === "answered")
  check("server: second answer is 409", (await post("demo.W-2.Q1", { kind: "answer", option: "B", text: "files" })).status === 409)
  check("server: answered drops out of state=open", ((await (await fetch(`${base}/api/questions?state=open`)).json()) as any[]).length === 0)
  const rv: any = await (await fetch(`${base}/api/runs`)).json()
  const r7 = rv.runs?.find((r: any) => r.id === "W-7" && r.repo === "repoB")
  const pOne = rv.plans?.find((p: any) => p.key === "repoC.seed-one-owner"), pFresh = rv.plans?.find((p: any) => p.key === "repoC.seed-fresh")
  check("server: a seed /plan that numbered its dossier carries the id (row reads \"W-219 (seed: one-owner)\"); one that has not, none",
    pOne?.claimed === "W-219" && pOne.title === "One migration owner for the stack" && pFresh && !pFresh.claimed, JSON.stringify(rv.plans))
  check("server: /api/runs lists dossiers from the injected roots", rv.runs?.length === 9 && r7?.status === "building" && r7.phase === "4" && r7.repo === "repoB", JSON.stringify(rv).slice(0, 300))
  check("server: /api/runs session activity and context", r7?.session.state === "active" && r7.session.context === 143003 && r7.session.requests === 2 && r7.pr === null, JSON.stringify(r7?.session))
  check("server: /api/runs carries the open-question link", rv.runs.every((r: any) => Array.isArray(r.questions)) && typeof rv.scannedAt === "string")
  check("table rows: the status chip on the right of a working row is blue (.sright>.chip.fixing after the grey .sright>.chip rule)", html.indexOf(".sright>.chip.fixing{color:var(--acc)}") > html.indexOf(".sright>.chip{background:none") && !html.includes("stagelbl"), "")
  check("server: page has the Runs view and no external resources", html.includes("Open questions") && html.includes("/api/runs") && html.includes("/api/stubs") && !/https?:\/\//.test(html))
  const qo = html.match(/function queueOpen\(\) \{[^\n]*\}/)?.[0] ?? ""
  const order = qo ? new Function("S", qo + "; return queueOpen().map(q => q.id)")({ q: [{ id: "c", state: "open", ts: "2026-11-02T10:03:00Z" }, { id: "a", state: "open", ts: "2026-11-02T10:01:00Z" }, { id: "x", state: "answered", ts: "2026-11-02T10:00:00Z" }, { id: "b", state: "open", ts: "2026-11-02T10:02:00Z" }] }) : []
  check("home: the open questions are a queue, oldest first, and no longer a card", JSON.stringify(order) === '["a","b","c"]' && !html.includes("home:questions") && html.includes("No open questions.") && html.includes("waiting "), JSON.stringify(order))
  {
    // The "held by open deferred" chip: only where open items do hold eager merge; handoff mode (auto_work.mode) holds nothing.
    const hb = html.match(/function heldByDeferred\(r\) \{[\s\S]*?\n\}/)?.[0] ?? ""
    const held = (mode: string | null, r: any) => new Function("S", hb + "; return heldByDeferred")({ auto: mode ? { r: { repo: "r", mode } } : {} })(r)
    const pr = { repo: "r", id: "W-1", status: "pr", deferredOpen: 2 }
    check("held chip: open deferred items hold a built dossier in full mode and with no auto-work state",
      !!hb && held("full", pr) === true && held(null, pr) === true && held("full", { ...pr, status: "done" }) === true, hb)
    check("held chip: handoff mode never shows a dossier as held by deferred items", held("handoff", pr) === false)
    check("held chip: no open items, or not built yet, is not held", held("full", { ...pr, deferredOpen: 0 }) === false && held("full", { ...pr, status: "building" }) === false)
  }
  {
    // The account card's repo choice: one toggle per known or already reserved repo, pressed for the account's own.
    const src = html.slice(html.indexOf("function acctRepoChoices"), html.indexOf("async function acctRepoToggle"))
    const fh = (tag: string, a: any, kids: any[]) => ({ tag, a: a || {}, kids: (kids || []).filter((k) => k != null) })
    const flat = (n: any): any[] => (n == null || typeof n === "string" ? [] : [n, ...(n.kids || []).flatMap(flat)])
    const text = (n: any): string => (n == null ? "" : typeof n === "string" ? n : (n.kids || []).map(text).join(""))
    const mk = (S: any, names: string[]) => new Function("h", "S", "repoNames", src + "; return { acctRepoChoices, acctReposEdit }")(fh, S, () => names)
    const as = [{ name: "a", repos: ["alpha", "later"] }, { name: "b" }]
    const S: any = { acctBusy: null, acctErr: null }
    const ui = mk(S, ["beta", "alpha", "Docs/x"])
    check("account repos: the choices are the known repos and every reserved name, sorted, without a name accounts.json cannot hold",
      ui.acctRepoChoices(as).join() === "alpha,beta,later")
    const btns = (n: any) => flat(n).filter((x) => x.tag === "button")
    const ea = btns(ui.acctReposEdit(as[0], as)), eb = btns(ui.acctReposEdit(as[1], as))
    check("account repos: one toggle per choice, pressed for the account's own repos, each naming its account and repo",
      ea.map((x) => x.a["data-repo"] + ":" + x.a["aria-pressed"]).join() === "alpha:true,beta:false,later:true" && eb.every((x) => x.a["aria-pressed"] === "false" && x.a["data-name"] === "b" && x.a["data-act"] === "acct-repo"))
    S.acctBusy = "a"; S.acctErr = { name: "a", text: "refused" }
    const busy = ui.acctReposEdit(as[0], as)
    check("account repos: while a change is being saved the toggles are disabled, and a refusal is shown on that card only",
      btns(busy).every((x) => x.a.disabled === true) && text(busy).includes("refused") && !text(ui.acctReposEdit(as[1], as)).includes("refused"))
    const all = [{ name: "a", repos: ["alpha"] }, { name: "b", repos: ["beta"] }]
    check("account repos: with every account reserved the card says a run of another repo is refused",
      text(ui.acctReposEdit(all[0], all)).includes("Every account is reserved") && !text(ui.acctReposEdit(as[0], as)).includes("Every account is reserved"))
  }
  {
    // The activity chip: a live runner shows the blue "fixing" chip in every list and header, whatever the static status says.
    const cut = (from: string, to: string) => html.slice(html.indexOf(from), html.indexOf(to))
    const src = cut("const RUNNER_LIVE", "function itemMode") + cut("const MERGE_STEP", "function mergeCtl") + cut("const isLive","/* One dossier on a stub card")
    const mk = (h: any, S: any) => new Function("h", "S", "chip", "openQs", "hrefItem", "laneChip", "findRun", src + "; return { activityChip, subItem }")(h, S, (t: string, k: string) => ({ tag: "chip", cls: "static", text: t }), () => [], () => "#", () => null, () => null)
    const text = (n: any): string => (n == null ? "" : typeof n === "string" ? n : (n.kids || []).map(text).join(""))
    const fh = (tag: string, a: any, kids: any[]) => ({ tag, cls: a && a.class, kids: (kids || []).filter((k) => k != null), text: "" })
    const find = (n: any, cls: string): any => (n == null || typeof n === "string" ? null : n.cls && n.cls.split(" ").includes(cls) ? n : (n.kids || []).map((k: any) => find(k, cls)).find(Boolean) || null)
    const done = (rn: any) => ({ repo: "r", id: "W-1", title: "T", status: "done", phase: "9", deferredOpen: 2, runner: rn, updates: [] })
    const S: any = { runs: [], q: [] }
    const { activityChip, subItem } = mk(fh, S)
    const fix = activityChip(done({ state: "running", command: "fix-deferred" }))
    check("activity chip: a done dossier with a live /fix-deferred reads 'fixing deferred items' in blue", fix.cls === "chip fixing" && text(fix) === "fixing deferred items", JSON.stringify(fix))
    const q = activityChip(done({ state: "queued", command: "fix-deferred" }))
    check("activity chip: a queued runner is the queued chip", q.cls === "chip queued" && text(q) === "fixing deferred items · queued for a slot", text(q))
    const w = activityChip(done({ state: "waiting", command: "product-summary" }))
    check("activity chip: waiting is warn, product-summary has its own words", w.cls === "chip warn" && text(w) === "writing the product summary · waiting for you", text(w))
    check("activity chip: no runner or a finished runner gives no chip (the static status stays)", activityChip(done(null)) === null && activityChip(done({ state: "done", command: "work-on" })) === null)
    check("activity chip: an unknown command falls back to its name; the merge queue's step wins", text(activityChip(done({ state: "running", command: "zzz" }))) === "zzz" && text(activityChip({ ...done(null), merge: { state: "fixing" } })) === "merge queue · preparing the merge")
    S.runs = [done({ state: "running", command: "fix-deferred" })]
    const live = subItem("r", "W-1", false, false)
    check("activity chip: the stub tree's In progress row shows it instead of the static stage chip", !!find(live, "fixing") && text(live).includes("fixing deferred items"), text(live))
    S.runs = [done(null)]
    check("activity chip: with no runner that row keeps its static chip", !find(subItem("r", "W-1", false, false), "fixing"))
    // Every list and header builds its dossier chips through it.
    const users = ["function stubRow", "function runningView", "function subItem", "function header(", "const dfd = ", "outs.map(o =>", "x.repo || repo, x.id"].map((m) => { const i = html.indexOf(m); return i < 0 ? false : html.slice(i, i + 6000).includes("activityChip(") })
    check("activity chip: stub rows, running list, tree rows, deferred-on-merged rows, outside rows, dossier header and the stub's dossier list use it", users.every(Boolean) && !html.includes("const CMD = {"), JSON.stringify(users))
  }
  const mdSrc = html.slice(html.indexOf("function mdInline"), html.indexOf("function qCard"))
  const fakeH = (tag: string, _a: unknown, kids: any[]) => { const e: any = { tag, kids: [...(kids || [])] }; e.appendChild = (k: any) => e.kids.push(k); return e }
  const md = (t: string) => new Function("h", "document", mdSrc + "; return mdLite")(fakeH, { createTextNode: (x: string) => x })(t)
  const flat = (n: any): string => typeof n === "string" ? n : n.tag === "br" ? "|" : `<${n.tag}>${n.kids.map(flat).join("")}</${n.tag}>`
  const q1 = md("**Frame: x**\n\n**Intent.** Two\nlines.\n\n**Scope.**\n- In: a `b`\n- Out: c\n1. one\n2. two\n\n---\n\n# Q2\nend").map(flat).join("")
  check("question card: light markdown keeps paragraphs, bold, line breaks, lists, rules and headings, no raw **",
    q1 === "<p><strong>Frame: x</strong></p><p><strong>Intent.</strong> Two|lines.</p><p><strong>Scope.</strong></p><ul><li>In: a <code>b</code></li><li>Out: c</li></ul><ol><li>one</li><li>two</li></ol><hr></hr><h4>Q2</h4><p>end</p>", q1)
  const tb = md("**Checks**\n\n| Stage | Check |\n|---|---|\n| Selection | judge `x` |\n| Script | rules |\nafter").map(flat).join("")
  check("question card: a pipe table renders as a table",
    tb === "<p><strong>Checks</strong></p><table><thead><tr><th>Stage</th><th>Check</th></tr></thead><tbody><tr><td>Selection</td><td>judge <code>x</code></td></tr><tr><td>Script</td><td>rules</td></tr></tbody></table><p>after</p>", tb)
  const op = md("Q1 (DR-1): closed by default. a) keep (recommended) b) allow every address c) rate-limit only").map(flat).join("")
  check("question card: inline a) b) c) choices become one bullet each",
    op === "<p>Q1 (DR-1): closed by default.</p><ul><li>a) keep (recommended)</li><li>b) allow every address</li><li>c) rate-limit only</li></ul>", op)
  const ol = md("- Q2: pick one a) x b) y").map(flat).join("")
  check("question card: choices inside a list item nest under it", ol === "<ul><li>Q2: pick one<ul><li>a) x</li><li>b) y</li></ul></li></ul>", ol)
  check("question card: a lone b) or a) alone is not split", md("see note b) here").map(flat).join("") === "<p>see note b) here</p>" && md("only a) one").map(flat).join("") === "<p>only a) one</p>")
  check("question card: text is never parsed as HTML", md("<b>x</b> & y").map(flat).join("") === "<p><b>x</b> & y</p>" && !mdSrc.includes("innerHTML"))
  const body = (t: string) => new Function("h", "document", mdSrc + "; return qBody")(fakeH, { createTextNode: (x: string) => x })(t)
  const qb = body("Plan it as framed?\n**Recommendation:** A — in scope.\n- one\n**Details**\n- scope\n- unknowns").map(flat).join("")
  check("question card: the first line is the heading and everything after a Details line is folded",
    qb === "<div>Plan it as framed?</div><div><span>Recommendation</span>A — in scope.</div><ul><li>one</li></ul><details><summary>Details</summary><div><ul><li>scope</li><li>unknowns</li></ul></div></details>", qb)
  const qp = body("Confirm these 2 one-way choices as recommended?\n**Recommendation:** A — both follow the model.\nQ0 (FRAME): Plan it as framed? a) go (recommended) b) change\n- **Scope:** in x\nQ1 (DR-1): the key is the issue id. a) keep (recommended) b) a uuid\n**Details**\nmore").map(flat).join("")
  check("question card: each part of a batched card is a block with its number and row, its lines and choices inside",
    qp === "<div>Confirm these 2 one-way choices as recommended?</div><div><span>Recommendation</span>A — both follow the model.</div>"
      + "<div><div><span>Q0</span><span>FRAME</span></div><div><p>Plan it as framed?</p><ul><li>a) go (recommended)</li><li>b) change</li></ul><ul><li><strong>Scope:</strong> in x</li></ul></div></div>"
      + "<div><div><span>Q1</span><span>DR-1</span></div><div><p>the key is the issue id.</p><ul><li>a) keep (recommended)</li><li>b) a uuid</li></ul></div></div>"
      + "<details><summary>Details</summary><div><p>more</p></div></details>", qp)
  const ctx = (q: any) => new Function("h", "document", mdSrc + "; return qContext")(fakeH, { createTextNode: (x: string) => x })(q)
  const cx = ctx({ id: "r.W-1.Q3", context: [{ term: "Export stream", text: "The feed a publisher reads." }, { term: "Edition", text: "One day's issue." }] })
  check("question card: the product context is a box opened from the card, one entry per term; none without context",
    flat(cx) === "<details><summary>Context · 2</summary><div><div>Product context</div><div><div>Export stream</div><div><p>The feed a publisher reads.</p></div></div><div><div>Edition</div><div><p>One day's issue.</p></div></div></div></details>"
      && ctx({ id: "x", context: [] }) === null && ctx({ id: "x" }) === null && html.includes("qContext(q), q.qkind"), flat(cx))
  const sd = questionBlocks({ id: "r.W-1.Q2", repo: "r", dossier: "W-1", text: "Go?\n**Recommendation:** A — x y z\n**Details**\nsecret-length evidence", options: [], lines: [] } as any, 7317)[0].text.text
  check("slack: the folded Details stay on the dashboard", sd.includes("_Details: on the dashboard._") && !sd.includes("secret-length evidence"), sd)
  const sq = questionBlocks({ id: "r.W-1.Q1", repo: "r", dossier: "W-1", text: "**Frame.** a <b>\n# Q2\n---\nz", options: [], lines: [] } as any, 7317)[0].text.text
  check("slack: question markdown becomes mrkdwn (single-star bold, heading bold, a rule), still escaped", sq.includes("*Frame.* a &lt;b&gt;\n*Q2*\n────────\nz") && !sq.includes("**"), sq)
  const r10 = rv.runs.find((r: any) => r.id === "W-10"), r9 = rv.runs.find((r: any) => r.id === "W-9")
  check("server: a ready dossier with a waiting runner is running, with its updates and summary", r10?.running === true && r10.runner?.state === "waiting" && r10.updates[0]?.text === "ten started" && r10.summary === "Ten paragraph." && r7.running === true && r9.running === false && r9.repo === "repoC", JSON.stringify(r10).slice(0, 300))
  check("server: stage carries the phase name", r7.phaseName === pn["4"])
  const fp = (body: unknown) => fetch(`${base}/api/delivery-flows`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
  const f0: any = await (await fetch(`${base}/api/delivery-flows`)).json()
  check("server: GET /api/delivery-flows lists the repos, stub on and kanban off by default", f0.repos?.length >= 2 && f0.repos.every((v: any) => v.stub === true && v.kanban === false), JSON.stringify(f0))
  const f1 = await fp({ repo: "repoB", flow: "kanban", on: true })
  const f2: any = await (await fetch(`${base}/api/delivery-flows`)).json()
  check("server: POST turns kanban on for that repo only", f1.status === 200 && f2.repos.find((v: any) => v.repo === "repoB").kanban === true && f2.repos.filter((v: any) => v.kanban).length === 1, JSON.stringify(f2))
  const f3 = await fp({ repo: "repoA", flow: "stub", on: false })
  check("server: the last flow off is 409 with a message; an unknown repo is 404", f3.status === 409 && /at least one flow/.test(((await f3.json()) as any).error) && (await fp({ repo: "nope", flow: "stub", on: true })).status === 404)
  check("server: a foreign origin is refused", (await fetch(`${base}/api/delivery-flows`, { method: "POST", headers: { "content-type": "application/json", origin: "http://evil.example" }, body: JSON.stringify({ repo: "repoA", flow: "kanban", on: true }) })).status === 403)
  const bp = (body: unknown, origin?: string) => fetch(`${base}/api/build-model`, { method: "POST", headers: { "content-type": "application/json", ...(origin ? { origin } : {}) }, body: JSON.stringify(body) })
  const b0: any = await (await fetch(`${base}/api/build-model`)).json()
  check("server: GET /api/build-model lists the repos with the referee on by default and the two model ids", b0.repos?.length >= 2 && b0.repos.every((v: any) => v.referee === true && /^(?:claude-|opus$|sonnet$|haiku$)/.test(v.driver) && /^(?:claude-|opus$|sonnet$|haiku$)/.test(v.judge) && v.driver !== v.judge), JSON.stringify(b0))
  const b1 = await bp({ repo: "repoB", on: false })
  const b2: any = await (await fetch(`${base}/api/build-model`)).json()
  check("server: POST turns the referee off for that repo only, in the file the runner reads", b1.status === 200 && b2.repos.find((v: any) => v.repo === "repoB").referee === false && b2.repos.filter((v: any) => !v.referee).length === 1
    && JSON.parse(readFileSync(join(cdir, "build-model.json"), "utf8")).repoB.referee === false, JSON.stringify(b2))
  check("server: POST turns it on again", (await bp({ repo: "repoB", on: true })).status === 200 && ((await (await fetch(`${base}/api/build-model`)).json()) as any).repos.every((v: any) => v.referee === true))
  check("server: a build-model POST with no boolean is 400, an unknown repo is 404, a foreign origin is 403",
    (await bp({ repo: "repoA" })).status === 400 && (await bp({ repo: "nope", on: false })).status === 404 && (await bp({ repo: "repoA", on: false }, "http://evil.example")).status === 403)
  check("server: answered questions link to their dossier in /api/runs", rv.runs.find((r: any) => r.id === "W-1") === undefined)
  const sv: any = await (await fetch(`${base}/api/stubs`)).json()
  const c = sv.repos?.find((x: any) => x.repo === "repoC")?.stubs?.[0]
  check("server: /api/stubs lists the stub with its dossier, state and stage", c?.branch === "stub/2026-11-02" && c.state === "accepting" && c.dossiers.length === 1 && c.dossiers[0].id === "W-9" && c.dossiers[0].status === "done" && !!c.refAge, JSON.stringify(sv).slice(0, 400))
  const ow = await fetch(`${base}/open-work/repoC`)
  check("server: /open-work/<repo> serves the generated report", ow.status === 200 && (await ow.text()).length > 100 && sv.openWork?.some((o: any) => o.repo === "repoC"))
  check("server: stubs list only dossiers merged on them", c.dossiers.every((d: any) => d.via === "merged") && !c.dossiers.some((d: any) => d.id === "W-14"))
  const r11 = rv.runs.find((r: any) => r.id === "W-11"), r12 = rv.runs.find((r: any) => r.id === "W-12"), r13 = rv.runs.find((r: any) => r.id === "W-13")
  check("server: /api/runs carries the controls", r11.controls.start.ok && realpathSync(r11.main) === realpathSync(repoC), JSON.stringify(r11.controls))
  check("server: a blocker that is not done blocks Start", r12.controls.start.show && !r12.controls.start.ok && r12.controls.start.reason === "blocked by W-10" && r10.controls.stop.show && r13.runner.state === "stopped" && r13.controls.resume.ok, JSON.stringify([r12.controls, r13.runner]))
  check("server: two repos sharing W-7 both appear, each with its own status", rv.runs.filter((r: any) => r.id === "W-7").map((r: any) => r.repo + ":" + r.status).sort().join("|") === "repoA:ready|repoB:building")
  const owr = await (await fetch(`${base}/open-work/repoC`)).text()
  check("server: the repo page's report is generated with --link-base /repo/<repo>", owr.includes('"link_base": "/repo/repoC"') && owr.includes('data-embed="1"'))
  check("server: /api/stubs carries members per stub", sv.repos.find((x: any) => x.repo === "repoC")?.stubs.every((x: any) => Array.isArray(x.members)) === true)
  {
    const stubOf = async () => (await (await fetch(`${base}/api/stubs`)).json()).repos.find((x: any) => x.repo === "repoC").stubs[0]
    const s0 = await stubOf(), ifile = join(runsDir, `repoC.${s0.branch.replace(/\//g, "-")}.integrate.json`)
    const offered = s0.canIntegrate
    writeFileSync(ifile, JSON.stringify({ state: "merging", pid: process.pid }))
    const during = (await stubOf()).canIntegrate
    rmSync(ifile)
    check("server: /api/stubs offers Integrate from the integration file at once, without a rescan", s0.state === "accepting" && offered === true && during === false, JSON.stringify({ state: s0.state, offered, during }))
    // a press while an integrate of the stub is running starts no second one and leaves its pid alone
    writeFileSync(ifile, JSON.stringify({ state: "merging", pid: process.pid, marker: "held" }))
    const again: any = await (await fetch(`${base}/api/stub/control`, { method: "POST", body: JSON.stringify({ repo: "repoC", branch: s0.branch, action: "integrate" }) })).json()
    const kept = JSON.parse(readFileSync(ifile, "utf8"))
    rmSync(ifile)
    check("server: Integrate while one runs starts no second integrate", again.already === true && kept.pid === process.pid && kept.marker === "held", JSON.stringify({ again, kept }))
  }
  const rpage = await (await fetch(`${base}/repo/repoC`)).text()
  check("server: every step of the merge queue that needs no owner has its own label", ["fixing: 'merge queue", "rerunning: 'merge queue", "resolving: 'merge queue"].every((x) => rpage.includes(x)))
  check("server: the repo page is two columns (report left, work by silo right, sticky, stacked under 1000px)", rpage.includes("grid-template-columns:minmax(0,1fr) 360px") && rpage.includes("position:sticky") && rpage.includes("max-width:1000px") && rpage.includes("function sideColumn") && rpage.includes("function siloGroups") && rpage.includes("Merged branches") && !rpage.includes("function liveCard") && !rpage.includes("function stubCard") && !rpage.includes("'Stubs', stubs.length"))
  const gr = await fetch(`${base}/repo/repoC/graph`, { redirect: "manual" })
  check("server: /repo/<r>/graph redirects to the repo page", gr.status === 302 && gr.headers.get("location") === "/repo/repoC")
  check("server: the dossier route chooses dossier or run view", rv.runs.find((r: any) => r.id === "W-9").view === "dossier" && rv.runs.find((r: any) => r.id === "W-11").view === "dossier" && rv.runs.find((r: any) => r.id === "W-13").view === "run" && rv.runs.find((r: any) => r.id === "W-10").view === "run" && r7.view === "run")
  check("server: /api/stubs lists the open (not merged) stubs per repo", sv.repos.find((x: any) => x.repo === "repoC")?.open?.includes("stub/2026-11-02") === true)
  const tj7: any = await (await fetch(`${base}/api/timeline/repoB/W-7`)).json()
  check("server: /api/timeline carries phase groups, the Now panel and the build log apart", tj7.groups?.[0]?.current === true && tj7.groups[0].label.startsWith("Phase 4") && tj7.now.phase.startsWith("Phase 4") && tj7.now.step === 4 && Array.isArray(tj7.log) && tj7.empty === false, JSON.stringify(tj7.now))
  const tj13: any = await (await fetch(`${base}/api/timeline/repoC/W-13`)).json()
  check("server: a run without updates has an empty timeline, not its build log", tj13.empty === true && tj13.entries.length === 0 && tj13.groups.length === 0 && tj13.log.length > 0, JSON.stringify(tj13.entries).slice(0, 200))
  for (const p of ["/questions", "/repo/repoC", "/repo/repoC/W-9", "/repo/repoC/W-9/dossier", "/repo/repoC/stub/stub/2026-11-02"]) {
    const pr = await fetch(base + p); const t = await pr.text()
    check("server: page route " + p + " is served", pr.status === 200 && t.includes("Owner questions") && t.includes("EventSource") && !/https?:\/\//.test(t))
  }
  const ev = await fetch(`${base}/api/timeline/repoB/W-7`), tj: any = await ev.json()
  check("server: /api/timeline merges updates with phase boundaries, newest first", ev.status === 200 && tj.planning === false && tj.entries.map((e: any) => e.type === "boundary" ? "B:" + e.label : e.text).join("|") === "tiny|B:Phase 4 \u2014 " + pn["4"] + "|B:Phase 3 \u2014 " + pn["3"], JSON.stringify(tj.entries))
  const pj: any = await (await fetch(`${base}/api/timeline/repoA/W-8`)).json()
  check("server: a planned dossier with updates is a planning timeline", pj.planning === true && pj.entries[0].text === "planning started")
  const dj: any = await (await fetch(`${base}/api/dossier/repoC/W-9`)).json()
  check("server: /api/dossier renders the markdown", dj.html.includes("<h2>Problem</h2>") && !dj.html.includes("id: W-9") && dj.run.id === "W-9")
  const sj: any = await (await fetch(`${base}/api/stub?repo=repoC&branch=${encodeURIComponent("stub/2026-11-02")}`)).json()
  check("server: /api/stub timeline from the record and the stub updates, newest first", sj.hasRecord === true && sj.entries[0].text === "stub step done" && sj.entries.some((e: any) => e.type === "boundary" && e.label.startsWith("Step 2")) && sj.stub.branch === "stub/2026-11-02", JSON.stringify(sj.entries).slice(0, 400))
  check("server: unknown stub is 404", (await fetch(`${base}/api/stub?repo=repoC&branch=nope`)).status === 404)
  const lg = await fetch(`${base}/api/runs/repoC/W-10/log`), lt = await lg.text()
  check("server: runner log is the last 200 lines", lg.status === 200 && lt.includes("line 300") && !lt.includes("line 100\n") && lt.split("\n").length <= 202 && (await fetch(`${base}/api/runs/repoC/W-11/log`)).status === 404)
  const ctl = (p: string, headers: Record<string, string> = {}) => fetch(`${base}/api/runs/${p}`, { method: "POST", headers })
  const s1 = await ctl("repoC/W-11/start")
  const s1j: any = await s1.json()
  check("server: Start runs the runner with the repo's main checkout and returns its line", s1.status === 200 && s1j.ok === true && s1j.output.includes("fake runner ok"), JSON.stringify(s1j))
  check("server: Start is refused when blocked, when not ready, with a foreign origin, and by GET", (await ctl("repoC/W-12/start")).status === 409 && (await ctl("repoC/W-9/start")).status === 409 && (await ctl("repoC/W-11/start", { origin: "http://evil.example" })).status === 403 && (await fetch(`${base}/api/runs/repoC/W-11/start`)).status === 405 && (await ctl("repoC/NOPE/start")).status === 404)
  const s2 = await ctl("repoC/W-13/resume"), s3 = await ctl("repoC/W-10/stop")
  check("server: Resume and Stop succeed; Resume of a running dossier does not", s2.status === 200 && s3.status === 200 && (await ctl("repoC/W-10/resume")).status === 409 && (await ctl("repoC/W-11/stop")).status === 409)
  const argv = readFileSync(argvLog, "utf8").trim().split("\n")
  check("server: the runner got the right argv for start, resume (recorded root) and stop", argv.length === 3 && argv[0] === "W-11 --root " + realpathSync(repoC) + " --command work-on" && argv[1] === "W-13 --root " + recordedRoot + " --command work-on" && argv[2] === "stop W-10 --root " + realpathSync(repoC), JSON.stringify(argv))
  {
    const prio = (p: string, body: unknown, headers: Record<string, string> = {}) => fetch(`${base}/api/runs/${p}/priority`, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(body) })
    const on = await prio("repoC/W-11", { on: true, reason: "customer outage" }), off = await prio("repoC/W-11", { on: false })
    const last = readFileSync(argvLog, "utf8").trim().split("\n").slice(-2)
    check("server: priority hands --on (with the reason) and --off to the runner with the main checkout",
      on.status === 200 && off.status === 200 && last[0] === "priority W-11 --root " + realpathSync(repoC) + " --on --reason customer outage" && last[1] === "priority W-11 --root " + realpathSync(repoC) + " --off", JSON.stringify(last))
    check("server: priority needs a boolean on, a known dossier, the page's origin and POST",
      (await prio("repoC/W-11", { on: "yes" })).status === 400 && (await prio("repoC/NOPE", { on: true })).status === 404
      && (await prio("repoC/W-11", { on: true }, { origin: "http://evil.example" })).status === 403 && (await fetch(`${base}/api/runs/repoC/W-11/priority`)).status === 405)
    writeFileSync(join(runsDir, "repoC.W-11.priority.json"), JSON.stringify({ since: "2026-12-22T10:00:00Z", reason: "customer outage" }))
    const rv: any = await (await fetch(`${base}/api/runs`)).json()
    const w11 = (rv.runs ?? []).find((r: any) => r.repo === "repoC" && r.id === "W-11")
    check("server: the run record carries the priority mark, read fresh", w11?.priority?.reason === "customer outage" && w11.priority.since === "2026-12-22T10:00:00Z", JSON.stringify(w11?.priority))
    rmSync(join(runsDir, "repoC.W-11.priority.json"))
  }
  {
    writeFileSync(join(runsDir, "repoC.W-9.runner.json"), JSON.stringify({ pid: 1, state: "done", stage: 9, root: recordedRoot, started: "2026-11-04T07:00:00Z" }))
    writeFileSync(join(runsDir, "repoC.W-9.jsonl"), JSON.stringify({ ts: "2026-11-04T08:00:00Z", kind: "result", text: "**All done.**", command: "work-on" }) + "\n")
    const tj: any = await (await fetch(`${base}/api/timeline/repoC/W-9`)).json()
    check("server: a finished run's timeline carries its reply, rendered, and offers the chat", tj.conv?.result?.text === "**All done.**" && tj.conv.result.html.includes("<strong>All done.</strong>") && tj.conv.canChat === true, JSON.stringify(tj.conv))
    const say = (p: string, body: unknown) => fetch(`${base}/api/runs/${p}/chat`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
    const c1 = await say("repoC/W-9", { text: "why?" })
    check("server: chat hands the message to the runner with the run's recorded root; empty text is refused", c1.status === 200 && readFileSync(argvLog, "utf8").trim().split("\n").pop() === "chat W-9 --root " + recordedRoot + " --text why?" && (await say("repoC/W-9", { text: " " })).status === 400 && (await say("repoC/NOPE", { text: "x" })).status === 404)
    writeFileSync(join(runsDir, "repoC.W-9.summary.md"), "**In one line:** nine works.\n")
    const tj2: any = await (await fetch(`${base}/api/timeline/repoC/W-9`)).json()
    check("server: the product summary is rendered into the timeline payload", tj2.summary?.html.includes("<strong>In one line:</strong>") === true, JSON.stringify(tj2.summary))
    const sm = (p: string) => fetch(`${base}/api/runs/${p}/summary`, { method: "POST" })
    const sm1 = await sm("repoC/W-9")
    check("server: Write product summary starts the runner for a built dossier, never for one not built", sm1.status === 200 && (await sm("repoC/W-10")).status === 409)
    const fx = await fetch(`${base}/api/runs/repoC/W-9/fix-deferred`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ items: ["D-1"] }) })
    check("server: fix selected is refused for a dossier with no open deferred items", fx.status === 409)
    appendFileSync(join(runsDir, "repoC.W-9.jsonl"), JSON.stringify({ ts: "2026-11-04T08:10:00Z", kind: "update", auto: true, event: "blocked", tool: "Bash", target: "ssh vm-test rebuild fake-llm", reason: "[Shared infrastructure]", tool_use_id: "toolu_9" }) + "\n")
    const bt: any = await (await fetch(`${base}/api/timeline/repoC/W-9`)).json()
    const rule = (b: unknown) => fetch(`${base}/api/runs/repoC/W-9/blocks/toolu_9`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(b) })
    const r0 = await rule({ action: "once" })
    check("server: a block the agent has not asked about is not shown; Allow once needs the agent's open question", (bt.blocks ?? []).length === 0 && bt.blockQuestion === "" && r0.status === 409 && (await rule({ action: "always", rule: "Bash(*)" })).status === 400)
    writeFileSync(join(sdir, "repoC.W-9.Q7.jsonl"), JSON.stringify({ ts: "2026-11-04T08:11:00Z", from: "agent", kind: "question", text: "May I rebuild the fixture?", repo: "repoC", dossier: "W-9", root: realpathSync(repoC), options: [{ key: "A", label: "yes" }, { key: "B", label: "no" }], recommendation: "A", blocks: "x" }) + "\n")
    const bt2: any = await (await fetch(`${base}/api/timeline/repoC/W-9`)).json()
    check("server: with the agent's question open, the block shows and the ruling goes to it", bt2.blocks?.[0]?.target === "ssh vm-test rebuild fake-llm" && bt2.blockQuestion !== "", JSON.stringify([bt2.blocks, bt2.blockQuestion]))
    const r1 = await rule({ action: "always", rule: "Bash(ssh vm-test *)" })
    const cfg = JSON.parse(readFileSync(join(realpathSync(repoC), ".claude", "settings.local.json"), "utf8"))
    const qa = readFileSync(join(sdir, "repoC.W-9.Q7.jsonl"), "utf8")
    const bl = readFileSync(blockLog, "utf8").trim().split("\n").map((l) => JSON.parse(l))
    check("server: a ruling lands in the block log with its scope and rule", bl.some((o: any) => o.event === "block-ruling" && o.run === "repoC.W-9" && o.scope === "always" && o.rule === "Bash(ssh vm-test *)" && o.target === "ssh vm-test rebuild fake-llm"))
    check("server: Always allow saves the narrow rule, answers the open question naming the command, and clears the block",
      r1.status === 200 && cfg.permissions?.allow?.includes("Bash(ssh vm-test *)") && qa.includes("ssh vm-test rebuild fake-llm") && qa.includes('"kind":"answer"') && ((await (await fetch(`${base}/api/timeline/repoC/W-9`)).json()) as any).blocks.length === 0, await r1.text().catch(() => ""))
  }
  {
    const sse = await fetch(`${base}/api/events`), rd = sse.body!.getReader(), dec = new TextDecoder()
    const readUntil = async (re: RegExp, ms: number): Promise<string> => {
      let got = ""
      const end = Date.now() + ms
      while (Date.now() < end && !re.test(got)) {
        const r = await Promise.race([rd.read(), new Promise<any>((res) => setTimeout(() => res({ timeout: true }), end - Date.now()))])
        if (r.timeout || r.done) break
        got += dec.decode(r.value)
      }
      return got
    }
    const first = await readUntil(/connected/, 10000)
    writeFileSync(join(sdir, "demo.W-3.Q1.jsonl"), JSON.stringify({ ...qLine, dossier: "W-3" }) + "\n")
    // A background scan may announce itself first; wait for the event that names the questions store.
    const second = await readUntil(/event: changed\ndata: [^\n]*questions[^\n]*\n\n/, 15000)
    check("server: /api/events streams and emits changed on a store change", sse.headers.get("content-type")?.includes("text/event-stream") === true && first.includes("connected") && second.includes("event: changed") && second.includes("questions"), first + second)
    writeFileSync(join(runsDir, "repoC.W-10.jsonl"), JSON.stringify({ ts: "2026-11-02T12:00:00Z", kind: "update", text: "more" }) + "\n", { flag: "a" })
    check("server: a run update emits runs", (await readUntil(/runs/, 5000)).includes("runs"))
    await rd.cancel()
  }
  check("server: unsafe or unknown open-work repo is 404", (await fetch(`${base}/open-work/nope`)).status === 404)
  const dp = await fetch(`${base}/dossier/repoC/W-9`)
  const dh = await dp.text()
  check("server: /dossier/<repo>/<id> renders read-only HTML", dp.status === 200 && dh.includes("Nine is broken.") && dh.includes("<h2>Problem</h2>") && (await fetch(`${base}/dossier/repoC/NOPE`)).status === 404 && (await fetch(`${base}/dossier/repoC/W-9`, { headers: { host: "evil.example" } })).status === 403)
  // ---- the dashboard chat: the DM agent with the page as its channel ----
  const waitChat = async (id: string, n: number) => {
    for (let i = 0; i < 100; i++) {
      const c = await (await fetch(`${base}/api/chat/${id}`)).json() as any
      if (c.messages?.length >= n && !c.messages.some((m: any) => m.pending)) return c
      await Bun.sleep(50)
    }
    return null
  }
  check("server: /chat serves the page", (await fetch(`${base}/chat`)).status === 200 && (await fetch(`${base}/chat/abc123def`)).status === 200)
  const c1 = await (await fetch(`${base}/api/chat`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text: "how is W-1?" }) })).json() as any
  const conv1 = c1.id ? await waitChat(c1.id, 2) : null
  check("server: chat: a new message starts a conversation and the agent's answer lands in it",
    !!conv1 && conv1.title === "how is W-1?" && conv1.messages[0].from === "owner" && conv1.messages[1].from === "agent" && conv1.messages[1].text.includes("echo:") && conv1.messages[1].html.includes("<strong>"))
  await fetch(`${base}/api/chat`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text: "and W-2?", id: c1.id }) })
  const conv2 = await waitChat(c1.id, 4)
  const cargv = readFileSync(join(cdir, "argv"), "utf8").trim().split("\n")
  check("server: chat: a message in a conversation resumes its session, like a DM thread reply",
    !!conv2 && conv2.messages.length === 4 && cargv.length === 2 && cargv[0].includes("--session-id") && cargv[1].includes("--resume") && cargv[0].split("--session-id ")[1].split(" ")[0] === cargv[1].split("--resume ")[1].split(" ")[0])
  const lst = await (await fetch(`${base}/api/chat`)).json() as any
  check("server: chat: the list shows the conversation with its turns", lst.enabled === true && lst.chats.length === 1 && lst.chats[0].turns === 2)
  const bad1 = await fetch(`${base}/api/chat`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text: "x", id: "../etc" }) })
  const bad2 = await fetch(`${base}/api/chat`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text: "x", id: "nosuchchat1" }) })
  const bad3 = await fetch(`${base}/api/chat`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text: "  " }) })
  check("server: chat: a bad id, an unknown conversation and an empty message are refused", bad1.status === 400 && bad2.status === 404 && bad3.status === 400)
  const bad = await fetch(`${base}/api/questions`, { headers: { host: "evil.example" } })
  check("server: foreign Host header refused", bad.status === 403)
} finally {
  proc.kill()
  rmSync(dir, { recursive: true, force: true })
  rmSync(sdir, { recursive: true, force: true })
  rmSync(rdir, { recursive: true, force: true })
  rmSync(odir, { recursive: true, force: true })
  rmSync(runsDir, { recursive: true, force: true })
  rmSync(udir, { recursive: true, force: true })
  rmSync(cdir, { recursive: true, force: true })
}
{
  const msg = (envelope_id: string, ts: string, retry = 0) => ({ type: "events_api", envelope_id, retry_attempt: retry, payload: { event_id: "Ev" + envelope_id, event: { type: "message", channel_type: "im", channel: "D1", user: "U1", text: "hi", ts } } })
  const btn = (trigger_id: string, action_id = "a1") => ({ type: "interactive", envelope_id: "x" + trigger_id, payload: { type: "block_actions", trigger_id, container: { message_ts: "9.1" }, actions: [{ action_id, value: "r.W-1.Q1|A" }] } })
  const seen = new Map<string, number>()
  check("dedupe: a first sighting is not a duplicate", !isDuplicate(msg("e1", "100.1"), seen, 1000))
  check("dedupe: the same channel:ts with another envelope_id and retry_attempt is a duplicate", isDuplicate(msg("e2", "100.1", 2), seen, 2000))
  check("dedupe: a different ts is not", !isDuplicate(msg("e3", "100.2"), seen, 2000))
  check("dedupe: an entry expires after 10 minutes", !isDuplicate(msg("e4", "100.1"), seen, 1000 + 10 * 60 * 1000) && seen.size === 2)
  check("dedupe: hello has no key and is never a duplicate", !isDuplicate({ type: "hello" }, seen, 1) && !isDuplicate({ type: "hello" }, seen, 1))
  const s2 = new Map<string, number>()
  check("dedupe: a button press repeated with the same trigger_id is a duplicate", !isDuplicate(btn("t1"), s2, 1) && isDuplicate(btn("t1"), s2, 2))
  check("dedupe: another action_id or trigger_id is not", !isDuplicate(btn("t1", "a2"), s2, 3) && !isDuplicate(btn("t2"), s2, 3))
  const s3 = new Map<string, number>()
  for (let i = 0; i < 2100; i++) isDuplicate(msg("m" + i, "1." + i), s3, 5)
  check("dedupe: at most 2000 entries, oldest dropped", s3.size === 2000 && !s3.has("D1:1.0") && s3.has("D1:1.2099"))
}
{
  class FakeWS {
    static all: FakeWS[] = []
    sent: string[] = []
    closed = 0
    onmessage: ((e: any) => any) | null = null
    onclose: (() => void) | null = null
    onerror: (() => void) | null = null
    constructor(public url: string) { FakeWS.all.push(this) }
    send(d: string) { this.sent.push(d) }
    close() { this.closed++ }
  }
  const actions: string[] = []
  const logs: string[] = []
  let opens = 0
  let stop = false
  const same = (id: string, retry: number) => JSON.stringify({ type: "events_api", envelope_id: id, retry_attempt: retry, payload: { event: { type: "message", channel_type: "im", channel: "D1", user: "U1", text: "hello", ts: "5.5" } } })
  const done = runSocket("xapp", { onAction: (a) => { actions.push(a.type) }, lookup: () => null, ownerUser: "U1", dmAgent: true, log: (m) => logs.push(m) }, {
    api: (async () => ({ url: "wss://fake/" + ++opens })) as any,
    WebSocket: FakeWS as any,
    sleep: async () => { await Bun.sleep(5) },
    stopped: () => stop,
    idleMs: 60000,
  })
  await Bun.sleep(30)
  const oldWs = FakeWS.all[0]
  await oldWs.onmessage!({ data: same("e1", 0) })
  oldWs.onerror!()
  check("socket: the old socket is closed after an error", oldWs.closed >= 1 && oldWs.onmessage === null)
  await Bun.sleep(60)
  const newWs = FakeWS.all[1]
  await newWs.onmessage!({ data: same("e2", 1) })
  oldWs.onclose?.()
  stop = true
  newWs.onclose!()
  await done
  check("socket: the same message on an old then a new socket runs onAction once", actions.length === 1 && FakeWS.all.length === 2, JSON.stringify({ actions, n: FakeWS.all.length }))
  check("socket: both envelopes are acked, one duplicate is logged", oldWs.sent[0] === '{"envelope_id":"e1"}' && newWs.sent[0] === '{"envelope_id":"e2"}' && logs.filter((l) => l.startsWith("slack duplicate")).length === 1)
  check("socket: the envelope log line carries the ids", logs.some((l) => l.includes("envelope_id=e2") && l.includes("ts=5.5") && l.includes("retry_attempt=1")))
}

{
  // Automatic work: the switch, the facts the script is given, the state the page shows, the toggle route's action names.
  const dir = mkdtempSync(join(tmpdir(), "aw-"))
  const sw = join(dir, "switch.json")
  check("auto work: off when the file is missing or the repo is not in it", !autoWorkOn("r", sw))
  writeFileSync(sw, JSON.stringify({ r: { enabled: true }, on: { auto_work: true, enabled: true } }))
  check("auto work: only auto_work turns it on (the scripted stub merge alone does not)", !autoWorkOn("r", sw) && autoWorkOn("on", sw))
  writeFileSync(sw, JSON.stringify({ e: { eager_merge: true }, on: { auto_work: true, enabled: true }, off: { eager_merge: false } }))
  check("eager merge: its own switch, on unless turned off; it sends the repository's facts to the script with auto work off, and does not turn auto work on",
    eagerMergeOn("e", sw) && !autoWorkOn("e", sw) && factsOn("e", sw) && factsOn("on", sw) && !eagerMergeOn("off", sw) && !factsOn("off", sw, join(dir, "no-flows.json")) && eagerMergeOn("none", sw) && factsOn("none", sw))
  writeFileSync(join(dir, "kflows.json"), JSON.stringify({ off: { stub: true, kanban: true } }))
  check("kanban: a repository with only its kanban flow on still sends its facts (the kanban pull runs on that switch alone)",
    factsOn("off", sw, join(dir, "kflows.json")) && !factsOn("off", sw, join(dir, "no-flows.json")) && !eagerMergeOn("off", sw) && !autoWorkOn("off", sw))
  writeFileSync(sw, JSON.stringify({ r: { enabled: true }, on: { auto_work: true, enabled: true } }))
  const run = (repo: string, id: string, status: string, extra: any = {}) => ({ repo, root: "/x/" + repo, id, status, blockedBy: [], runner: null, deferred: { items: [] }, ...extra })
  const facts = buildFacts(
    [run("on", "A", "ready"), run("on", "B", "pr", { blockedBy: ["A"], runner: { state: "done", command: "work-on", pid: 7, started: "t" }, deferred: { items: [{ id: "D-1", state: "deprecated" }, { id: "D-2", state: "open" }] } }), run("off", "C", "ready")],
    [{ repo: "on", main: "/x/on", stubs: [{ branch: "stub/1", state: "accepting", canIntegrate: true }, { branch: "stub/0", state: "merged" }] }, { repo: "off", main: "/x/off", stubs: [] }],
    (r) => r === "on")
  check("auto work: facts hold only the repositories that are switched on", Object.keys(facts.repos).join() === "on")
  check("auto work: facts carry status, blockers, the runner's launch fingerprint and every deferred item with its state",
    facts.repos.on.root === "/x/on" && facts.repos.on.runs.length === 2 && facts.repos.on.runs[1].blockedBy[0] === "A" && facts.repos.on.runs[1].runner.pid === 7
    && facts.repos.on.runs[1].deferred[0].state === "deprecated" && facts.repos.on.runs[1].deferred[1].state === "open", JSON.stringify(facts))
  const pf = buildFacts([run("on", "W-20", "ready", { blockedBy: ["PR-4165", "PR-4166"], prBlockers: { "PR-4165": "done", "PR-4166": "closed" } }), run("on", "W-22", "planned", { blockedBy: ["PR-4180"], prBlockers: { "PR-4180": "done" } }), run("on", "A", "ready")], [], (r) => r === "on")
  check("auto work: facts carry the states of the PR-<n> blockers per repository (auto_work.py frees a dependant on `done` only)",
    JSON.stringify(pf.repos.on.prBlockers) === '{"PR-4165":"done","PR-4166":"closed","PR-4180":"done"}' && pf.repos.on.runs[0].blockedBy.join() === "PR-4165,PR-4166" && !("prBlockers" in pf.repos.on.runs[0]), JSON.stringify(pf.repos.on))
  check("auto work: facts list the open stubs only, with whether they can be integrated", facts.repos.on.stubs.length === 1 && facts.repos.on.stubs[0].canIntegrate === true)
  const hand = buildFacts([run("on", "A", "ready")], [{ repo: "on", main: "/x/on", stubs: [{ branch: "stub/1", state: "accepting" }, { branch: "stub/0", state: "merged" }] }], (r) => r === "on")
  check("auto work: facts name the stubs GitHub shows merged, so a hand merge starts the next cycle", hand.repos.on.mergedStubs.join() === "stub/0" && hand.repos.on.stubs.length === 1, JSON.stringify(hand))
  writeFileSync(join(dir, "on.stub-0.integrate.json"), JSON.stringify({ state: "stub", branch: "stub/0", root: "/x/on", ts: "old" }))
  check("auto work: a stub merged by hand gets merged in its integrate file, once; a missing file is left alone",
    markMerged("on.stub-0", dir) && JSON.parse(readFileSync(join(dir, "on.stub-0.integrate.json"), "utf8")).state === "merged" && JSON.parse(readFileSync(join(dir, "on.stub-0.integrate.json"), "utf8")).branch === "stub/0"
    && !markMerged("on.stub-0", dir) && !markMerged("on.stub-9", dir))
  check("auto work: no repository switched on gives empty facts (nothing is spawned)", Object.keys(buildFacts([run("off", "C", "ready")], [], () => false).repos).length === 0)
  writeFileSync(join(dir, "on.auto-work.json"), JSON.stringify({ cycle: 2, step: "work", phase: "paused", stub: "stub/1", paused: { reason: "A failed", kind: "member", member: "A", action: "relaunch", at: "t" }, members: [{ id: "A", stage: "build", state: "failed", error: "A failed", rounds: 2 }], note: "" }))
  const st = readAutoState("on", dir)
  check("auto work: the state file is read as the page shows it", !!st && st.cycle === 2 && st.paused?.reason === "A failed" && st.members[0].state === "failed" && st.members[0].rounds === 2 && st.phase === "paused", JSON.stringify(st))
  writeFileSync(join(dir, "land.auto-work.json"), JSON.stringify({ cycle: 2, step: "land", phase: "landing", stub: "stub/1", integrate: { branch: "stub/2" }, members: [] }))
  check("auto work: the state names the stub being integrated, apart from the one the cycle started after", readAutoState("land", dir)?.integrating === "stub/2" && readAutoState("land", dir)?.stub === "stub/1" && st?.integrating === "")
  check("auto work: a missing or torn state file reads as no state", readAutoState("none", dir) === null && (writeFileSync(join(dir, "bad.auto-work.json"), "{not json"), readAutoState("bad", dir) === null))
  const views = viewsFor([run("on", "A", "ready"), run("on", "B", "ready"), run("off", "C", "ready")], (r) => r === "on", (r) => readAutoState(r, dir))
  check("auto work: one view per repository with its switch and state", views.length === 2 && views[0].on && views[0].state?.cycle === 2 && !views[1].on && views[1].state === null)
  writeFileSync(join(dir, "pb.auto-work.json"), JSON.stringify({ cycle: 1, step: "work", phase: "building", paused: null, paused_batches: { alpha: { reason: "W-1 failed", kind: "member", member: "W-1", action: "relaunch", at: "t", batch: "alpha", scope: "batch" }, "feature/beta": { reason: "Integrate of feature/beta failed", kind: "integrate", member: "", action: "relaunch", at: "t", batch: "feature/beta" } }, members: [] }))
  const pbs = readAutoState("pb", dir)
  check("auto work: a state with held batches reads one pause per batch, and no cycle-wide pause", !!pbs && pbs.paused === null && pbs.pausedBatches.map((p) => p.batch).join() === "alpha,feature/beta" && pbs.pausedBatches[1].kind === "integrate", JSON.stringify(pbs))
  check("auto work: a state file from before batch pauses has none", st?.pausedBatches.length === 0 && st?.paused?.batch === "")
  check("auto work: Resume names a batch only for resume; without one it is the cycle-wide resume",
    argvFor("resume", "/r", "feature/beta")?.slice(-3).join(" ") === "--root /r --batch=feature/beta" && argvFor("resume", "/r")?.join(" ").includes("--batch") === false && argvFor("enable", "/r", "x")?.join(" ").includes("--batch") === false)
  check("auto work: the route's actions are the four buttons and nothing else", argvFor("enable", "/r")?.slice(-3).join(" ") === "--enable --root /r" && argvFor("resume", "/r") !== null && argvFor("start-now", "/r") !== null && argvFor("disable", "/r") !== null && argvFor("rm -rf", "/r") === null)
  const fl = join(dir, "flows.json"), prev = process.env.ASD_DELIVERY_FLOWS
  process.env.ASD_DELIVERY_FLOWS = fl
  check("flows: a missing file or repo is stub on, kanban off; ASD_DELIVERY_FLOWS names the file", JSON.stringify(flowsOf("r")) === '{"stub":true,"kanban":false}' && !existsSync(fl))
  const k = setFlow("r", "kanban", true)
  check("flows: turning kanban on writes only that repo, stub stays on", k.ok && JSON.stringify(flowsOf("r")) === '{"stub":true,"kanban":true}' && Object.keys(JSON.parse(readFileSync(fl, "utf8"))).join() === "r" && flowsOf("other").kanban === false)
  check("flows: stub off with kanban on is kanban only", setFlow("r", "stub", false).ok && JSON.stringify(flowsOf("r")) === '{"stub":false,"kanban":true}')
  const bad = setFlow("r", "kanban", false)
  check("flows: turning the last flow off is refused and the file is unchanged", !bad.ok && /at least one flow/.test(bad.error!) && JSON.stringify(flowsOf("r")) === '{"stub":false,"kanban":true}')
  check("flows: both off in the file reads as stub on; an unknown flow is refused", (writeFileSync(fl, JSON.stringify({ r: { stub: false, kanban: false }, keep: { stub: true, kanban: true } })), flowsOf("r").stub && !flowsOf("r").kanban) && !setFlow("r", "x", true).ok)
  setFlow("r", "kanban", true)
  check("flows: other repos' entries survive a write, no tmp file stays", JSON.parse(readFileSync(fl, "utf8")).keep.kanban === true && readdirSync(dir).every((n) => !n.endsWith(".tmp")) && flowViews(["r", "z"]).length === 2)
  writeFileSync(fl, "{torn")
  check("flows: an unreadable file reads as the defaults and is never overwritten", flowsOf("r").stub && !setFlow("r", "kanban", true).ok && readFileSync(fl, "utf8") === "{torn")
  {
    // The repository profile's delivery.flows wins over the file: the view says so and a toggle is refused.
    const pd = mkdtempSync(join(tmpdir(), "flowprof-")), proot = join(pd, "envoy"), pp = join(pd, "p.json"), pn = join(pd, "n.json"), prevP = process.env.ASD_PROFILE, prevD = process.env.ASD_PROFILES_DIR
    delete process.env.ASD_PROFILE
    process.env.ASD_PROFILES_DIR = join(pd, "none")
    Bun.spawnSync(["git", "init", "-q", "-b", "main", proot])
    writeFileSync(fl, JSON.stringify({ envoy: { stub: true, kanban: false } }))
    const plain = flowViews([{ repo: "envoy", root: proot }])[0]
    writeFileSync(pp, JSON.stringify({ delivery: { flows: { stub: true, kanban: true } } }))
    process.env.ASD_PROFILE = pp
    const v = flowViews([{ repo: "envoy", root: proot }])[0], refused = setFlow("envoy", "kanban", false, fl, proot)
    check("flows: without delivery.flows the file decides (source file)", plain.source === "file" && plain.kanban === false)
    check("flows: the profile's delivery.flows wins, the view says set by profile", v.source === "profile" && v.stub && v.kanban, JSON.stringify(v))
    check("flows: a toggle for a profile-set repository is refused and the file is untouched", !refused.ok && /repository profile/.test(refused.error!) && JSON.parse(readFileSync(fl, "utf8")).envoy.kanban === false)
    writeFileSync(pn, JSON.stringify({ delivery: { flows: null } }))
    process.env.ASD_PROFILE = pn
    const nul = flowViews([{ repo: "envoy", root: proot }])[0]
    check("flows: delivery.flows null keeps the file", nul.source === "file" && nul.kanban === false, JSON.stringify(nul))
    if (prevP === undefined) delete process.env.ASD_PROFILE; else process.env.ASD_PROFILE = prevP
    if (prevD === undefined) delete process.env.ASD_PROFILES_DIR; else process.env.ASD_PROFILES_DIR = prevD
    writeFileSync(fl, "{torn")
  }
  {
    // auto_work.mode (profile): hand-off stops at the stub's PR; the view says the mode, the state lists the batches handed off.
    const hd = mkdtempSync(join(tmpdir(), "hoprof-")), hroot = join(hd, "envoy"), hp = join(hd, "p.json"), prevP = process.env.ASD_PROFILE, prevD = process.env.ASD_PROFILES_DIR
    process.env.ASD_PROFILES_DIR = join(hd, "none")
    Bun.spawnSync(["git", "init", "-q", "-b", "main", hroot])
    delete process.env.ASD_PROFILE
    const dflt = autoWorkMode(hroot)
    writeFileSync(hp, JSON.stringify({ auto_work: { mode: "handoff" } }))
    process.env.ASD_PROFILE = hp
    const hv = viewsFor([run("envoy", "A", "ready")], () => true, () => null)[0]
    check("auto work: the mode is full without a setting and handoff when the profile says so", dflt === "full" && autoWorkMode(hroot) === "handoff" && hv.mode === "handoff", JSON.stringify([dflt, hv]))
    writeFileSync(join(hd, "envoy.auto-work.json"), JSON.stringify({ cycle: 1, step: "work", phase: "handed off", members: [], handoff: { "feature/a": { phase: "waiting", members: ["W-1"], note: "handed off: the PR of feature/a is ready for you to merge" } } }))
    const hs = readAutoState("envoy", hd)
    check("auto work: the state lists each batch handed off", hs?.handoffs.length === 1 && hs.handoffs[0].branch === "feature/a" && hs.handoffs[0].members[0] === "W-1" && /ready for you/.test(hs.handoffs[0].note) && st?.handoffs.length === 0, JSON.stringify(hs))
    if (prevP === undefined) delete process.env.ASD_PROFILE; else process.env.ASD_PROFILE = prevP
    if (prevD === undefined) delete process.env.ASD_PROFILES_DIR; else process.env.ASD_PROFILES_DIR = prevD
  }
  if (prev === undefined) delete process.env.ASD_DELIVERY_FLOWS; else process.env.ASD_DELIVERY_FLOWS = prev
  {
    const td = mkdtempSync(join(tmpdir(), "trust-")), now = Date.parse("2026-11-26T12:00:00Z")
    writeFileSync(join(td, "r.json"), JSON.stringify({ last_run: "2026-11-20T12:00:00Z", stubs: 3, prs: 40, flagged: 5 }))
    writeFileSync(join(td, "old.json"), JSON.stringify({ last_run: "2026-11-01T00:00:00Z", stubs: 1, prs: 2, flagged: 0 }))
    writeFileSync(join(td, "torn.json"), "{torn")
    const t = trustOf("r", now, td), o = trustOf("old", now, td)
    check("trust: a recent run shows its age and flagged count, no alarm", t.daysAgo === 6 && t.flagged === 5 && !t.alarm)
    check("trust: older than 14 days alarms; never run and unreadable alarm", o.alarm && o.daysAgo === 25 && trustOf("none", now, td).alarm && trustOf("none", now, td).daysAgo === null && trustOf("torn", now, td).alarm)
    rmSync(td, { recursive: true, force: true })
  }
  rmSync(dir, { recursive: true, force: true })
}
{
  // Branched-work (delivery.flows.branched_work): Rule B, every merged PR is a trigger; Rule C/the flag, read like scripts/branches.py.
  const td = mkdtempSync(join(tmpdir(), "bw-"))
  const M = (number: number, base: string, at: string) => ({ number, headRefName: `feat/w-${number}`, mergedAt: at, base })
  const f1 = freshMerges(null, [M(5, "feature/a", "2026-12-01T10:00:00Z")])
  check("branched-work merges: the first look only records, nothing is fresh", f1.fresh.length === 0 && f1.seen.join() === "5")
  const f2 = freshMerges(f1.seen, [M(5, "feature/a", "2026-12-01T10:00:00Z"), M(7, "feature/a", "2026-12-02T10:00:00Z"), M(6, "main", "2026-12-01T12:00:00Z")])
  check("branched-work merges: a merge into any base is fresh once, oldest first; one already seen is not", f2.fresh.map((p) => p.number).join() === "6,7" && freshMerges(f2.seen, [M(6, "main", "x"), M(7, "feature/a", "y")]).fresh.length === 0, JSON.stringify(f2))
  writeMergedPrs("bwrepo", [1, 2, 3], td)
  check("branched-work merges: the seen numbers round-trip; a repo never looked at reads null", readMergedPrs("bwrepo", td)?.join() === "1,2,3" && readMergedPrs("nobody", td) === null)
  touchMergeWake("bwrepo", td)
  check("branched-work merges: the wake stamp is written for the waiting runners", existsSync(mergeWakeFile("bwrepo", td)))
  const profOn = join(td, "on.json"), profOff = join(td, "off.json")
  writeFileSync(profOn, JSON.stringify({ delivery: { flows: { stub: true, branched_work: true } } }))
  writeFileSync(profOff, JSON.stringify({ delivery: { flows: { stub: true } } }))
  const saved = process.env.ASD_PROFILE
  try {
    process.env.ASD_PROFILE = profOn
    const on = branchedWork(td)
    process.env.ASD_PROFILE = profOff
    const off = branchedWork(td)
    check("branched-work flag: on only when the profile says delivery.flows.branched_work: true; off without it or without a root", on === true && off === false && branchedWork(undefined) === false, `${on} ${off}`)
  } finally { if (saved === undefined) delete process.env.ASD_PROFILE; else process.env.ASD_PROFILE = saved }
  rmSync(td, { recursive: true, force: true })
}
console.log(failed ? `FAIL (${failed})` : "PASS (all cases)")
process.exit(failed ? 1 : 0)
