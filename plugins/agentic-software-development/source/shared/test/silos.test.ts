// Run: bun --no-install shared/test/silos.test.ts
// The repo page's work-by-silo view (one silo per batch branch, its goal, progress and dossier tree), the profile switch that
// hides deferred items where a repo turns them off, and the "parked · waits for PRs to merge" state of a run.
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

const tmp = mkdtempSync(join(tmpdir(), "silos-"))
const profiles = join(tmp, "profiles")
mkdirSync(profiles)
process.env.ASD_PROFILES_DIR = profiles
delete process.env.ASD_PROFILE
delete process.env.CLAUDE_PLUGIN_ROOT

const fails: string[] = []
const check = (name: string, ok: boolean, detail = "") => ok || fails.push(name + (detail ? ` (${detail})` : ""))

const { PAGE } = await import("../questions/page.ts")
const { withProfile } = await import("../questions/runs.ts")

// ---- siloGroups: the pure grouping behind the cards
const src = PAGE.match(/function siloGroups\([\s\S]*?\n\}/)?.[0] ?? ""
check("page: siloGroups is a standalone function", !!src)
const siloGroups = new Function(src + "; return siloGroups")()
const live = (r: any) => !!r.runner && ["running", "testing", "waiting"].includes(r.runner.state)
const rr = {
  batchPattern: "feature/<name>", open: ["feature/search", "feature/empty"],
  stubs: [
    { branch: "feature/search", state: "accepting", members: [{ id: "W-3", noPr: false }, { id: "W-4", noPr: false }], dossiers: [{ id: "W-1", title: "Index" }] },
    { branch: "feature/empty", state: "accepting", members: [], dossiers: [] },
    { branch: "feature/old", state: "merged", members: [], dossiers: [{ id: "W-9", title: "Old" }] },
  ],
}
const runs = [
  { id: "W-1", title: "Search index", summary: "Users find anything. Second sentence.", status: "done", batch: "search", blockedBy: [] },
  { id: "W-3", title: "Search UI", status: "pr", batch: "search", blockedBy: ["W-1"] },
  { id: "W-4", title: "Search tools", status: "building", batch: "search", blockedBy: ["W-3"], runner: { state: "running" } },
  { id: "W-5", title: "Search ranking", status: "ready", batch: "search", blockedBy: ["W-3", "W-7"] },
  { id: "W-7", title: "Drop old table", status: "planned", batch: "drop-table", blockedBy: ["PR-12"], prBlockers: { "PR-12": "open" } },
  { id: "W-8", title: "Gone", status: "dropped", batch: "search", blockedBy: [] },
  { id: "W-9", title: "Old work", status: "done", batch: "old", blockedBy: [] },
]
const gs = siloGroups(runs, rr, live, (r: any) => (r.id === "W-7" ? 1 : 0))
const by = (b: string) => gs.find((g: any) => g.branch === b)
const search = by("feature/search")
check("silo: one per batch branch, the open stubs included even when empty", !!search && !!by("feature/drop-table") && !!by("feature/old") && by("feature/empty")?.empty === true, gs.map((g: any) => g.branch).join(","))
check("silo: a dropped dossier is left out", !search.rows.some((x: any) => x.id === "W-8"))
check("silo: name and goal come from the branch and the root dossier", search.name === "Search" && search.goal === "Search index" && search.why.startsWith("Users find anything."))
check("silo: the tree stacks each dossier under its same-silo blocker",
  JSON.stringify(search.rows.map((x: any) => x.id + ":" + x.depth)) === '["W-1:0","W-3:1","W-4:2","W-5:2"]', JSON.stringify(search.rows.map((x: any) => x.id + ":" + x.depth)))
check("silo: the buckets (merged into the stub, PR ready, building, ready)",
  JSON.stringify(search.count) === JSON.stringify({ merged: 1, pr: 1, building: 1, ready: 1 }), JSON.stringify(search.count))
const w5 = search.rows.find((x: any) => x.id === "W-5")
check("silo: a blocker in another silo is a wait chip naming that silo", JSON.stringify(w5.waits) === JSON.stringify([{ id: "W-7", silo: "Drop table", pr: "" }]), JSON.stringify(w5.waits))
const w7 = by("feature/drop-table").rows[0]
check("silo: a PR blocker is a wait with its state", w7.waits.length === 1 && w7.waits[0].id === "PR-12" && w7.waits[0].pr === "open")
check("silo: a merged dossier is no longer a wait", siloGroups([{ ...runs[3], blockedBy: ["W-9"] }, runs[6]], rr, live, () => 0).find((g: any) => g.branch === "feature/search").rows[0].waits.length === 0)
check("silo: a fully merged silo with no stub PR is delivered", by("feature/old").done === true && search.done === false)
check("silo: questions first, then live work, then not started, delivered and empty last",
  gs[0].branch === "feature/drop-table" && gs[1].branch === "feature/search" && gs[gs.length - 1].rank === 4, gs.map((g: any) => g.branch + ":" + g.rank).join(","))
check("silo: a run parked on blocker PRs counts as parked, not building",
  siloGroups([{ ...runs[2], runner: { state: "waiting", waitingFor: "pr" } }], rr, live, () => 0).find((g: any) => g.branch === "feature/search").count.waiting === 1)
check("silo: no batch at all is its own silo", siloGroups([{ id: "W-2", title: "x", status: "ready", batch: "", blockedBy: [] }], { batchPattern: "", open: [], stubs: [] }, live, () => 0)[0].name === "Not in a batch")

{
  // Each row carries its open PRs: the one into the stub (with its draft state), any other open PR it owns (a stacked one),
  // and a live run's own open PR; a merged dossier or a closed PR none.
  const rr2 = { ...rr, prs: { "W-3": [{ number: 30, url: "https://x/pull/30", draft: false }, { number: 31, url: "https://x/pull/31", draft: true }], "W-5": [{ number: 52, url: "https://x/pull/52", draft: false }] },
    stubs: [{ ...rr.stubs[0], members: [{ id: "W-3", noPr: false, pr: { number: 31, url: "https://x/pull/31", draft: true } }, { id: "W-4", noPr: true }] }, ...rr.stubs.slice(1)] }
  const rows = siloGroups([runs[0], runs[1], { ...runs[2], pr: { number: 44, url: "https://x/pull/44", state: "OPEN", draft: false } }, { ...runs[3], pr: { number: 50, url: "https://x/pull/50", state: "MERGED" } }], rr2, live, () => 0)
    .find((g: any) => g.branch === "feature/search").rows
  const nums = (id: string) => rows.find((x: any) => x.id === id).prs.map((p: any) => p.number + (p.draft ? "d" : "")).join(",")
  check("silo pr: the stub PR and a stacked PR, by number, with draft state", nums("W-3") === "30,31d", nums("W-3"))
  check("silo pr: a live run's own open PR", nums("W-4") === "44", nums("W-4"))
  check("silo pr: a stacked PR of a dossier not on the stub; a closed run PR is left out", nums("W-5") === "52", nums("W-5"))
  check("silo pr: no PR for a merged dossier", nums("W-1") === "")
  const btn = PAGE.match(/function prOpenBtn\([\s\S]*?\n\}/)?.[0] ?? ""
  check("silo pr: the row button opens the PR and says draft or ready", btn.includes("'data-act': 'open-url'") && btn.includes("GH_MARK") && btn.includes("'#' + p.number") && btn.includes("'draft' : 'ready'") && PAGE.includes("act === 'open-url'"))
}
{
  // dossierOpenPrs: every open PR a dossier owns, whatever its base; plan/ heads never count.
  const { dossierOpenPrs } = await import("../questions/stubs.ts")
  const m = dossierOpenPrs([{ id: "W-40", pr: "[https://x/pull/4243]", branch: "feat/eng-845-x" }, { id: "W-41" }], [
    { number: 4243, headRefName: "feat/eng-845-x", baseRefName: "feat/eng-839-tests", url: "https://x/pull/4243", isDraft: false },
    { number: 4300, headRefName: "feat/w-41-thing", baseRefName: "feature/a", url: "https://x/pull/4300", isDraft: true },
    { number: 4301, headRefName: "plan/w-41", baseRefName: "main", url: "https://x/pull/4301" },
  ])
  check("dossierOpenPrs: a stacked PR is the dossier's; the id in the head counts; plan heads do not",
    JSON.stringify(m) === JSON.stringify({ "W-40": [{ number: 4243, url: "https://x/pull/4243", draft: false }], "W-41": [{ number: 4300, url: "https://x/pull/4300", draft: true }] }), JSON.stringify(m))
}
// ---- the PR-wait chip text
const wfp = PAGE.match(/const waitsForPrs = [^\n]*/)?.[0] ?? ""
const pl = PAGE.match(/const prList = [^\n]*/)?.[0] ?? ""
const f = new Function(wfp + "\n" + pl + "; return [waitsForPrs, prList]")()
check("pr wait: only a waiting runner with waitingFor pr", f[0]({ state: "waiting", waitingFor: "pr" }) === true && f[0]({ state: "waiting", waitingFor: "stub" }) === false && f[0](null) === false)
check("pr wait: the chip names the PRs", f[1]([4198, 4245]) === "#4198, #4245" && f[1]([]) === "its blocker PRs")

// ---- a /plan run parked on blocker PRs is not "waiting for you"
const prn = PAGE.match(/function planRn\(p\) \{[^\n]*\}/)?.[0] ?? ""
const planRn = new Function(prn + "; return planRn")()
const pw = planRn({ state: "waiting", waitingFor: "pr", mergePrs: [4417] })
check("plan wait: a plan run carries its runner's wait into the activity chip", !!prn && f[0](pw) === true && f[1](pw.mergePrs) === "#4417")
check("plan wait: only a plan waiting with no reason ranks as needing you", PAGE.includes("'data-rank': String(p.state === 'waiting' && !p.waitingFor ? 0 :"))
check("plan wait: a plan whose dossier exists leaves the Planning section for its silo row", PAGE.includes("!(p.claimed && (planStubOf(repo, p) || findRun(repo, p.claimed)))") && PAGE.includes("else if (planOfRun(r)) right.push("))

// ---- withProfile: deferred items hidden where the profile turns them off
const main = join(tmp, "repo")
mkdirSync(main)
Bun.spawnSync(["git", "init", "-q", main])
const base = { main, root: main, file: join(main, ".discovery/dossiers/W-1-search-index.md"), batchFm: "", deferred: { items: [{ id: "D-1" }], pr: "1", report: true, branch: "b" } as any, deferredOpen: 1, controls: { "fix-deferred": { show: true, ok: true, reason: "" } } as any }
let w = withProfile(base)
check("profile: deferred items shown by default", w.deferred.items.length === 1 && w.deferredOpen === 1 && w.controls["fix-deferred"].show === true)
check("profile: batch from the file name only with unbatched own (default shared)", w.batch === "")
// A new profiles folder: the profile facts are kept a few seconds per repository and profiles folder (batch.ts).
const profiles2 = join(tmp, "profiles2")
mkdirSync(profiles2)
process.env.ASD_PROFILES_DIR = profiles2
writeFileSync(join(profiles2, "repo.json"), JSON.stringify({ features: { deferred: false }, delivery: { stub: { unbatched: "own" } } }))
w = withProfile(base)
check("profile: features.deferred false hides the items, the count and the Fix deferred control",
  w.deferred.items.length === 0 && w.deferredOpen === 0 && w.controls["fix-deferred"].show === false && w.deferred.report === false, JSON.stringify(w.deferred))
check("profile: unbatched own derives the batch from the file name", w.batch === "search-index", w.batch)
check("profile: a batch: line wins", withProfile({ ...base, batchFm: "rfq-last-mile" }).batch === "rfq-last-mile")

for (const x of fails) console.log(`FAIL  ${x}`)
console.log(fails.length ? `silos: ${fails.length} failure(s)` : "silos: ok")
process.exit(fails.length ? 1 : 0)
