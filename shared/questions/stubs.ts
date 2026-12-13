// Weekly stubs per repo and the per-repo open-work report. Contract: references/owner-questions.md (Dashboard).
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs"
import { homedir } from "node:os"
import { mkdir, readdir, stat, writeFile } from "node:fs/promises"
import { join } from "node:path"
import { fileSig, IO_CONCURRENCY, mapLimit, readText } from "./asyncio.ts"
import { offThread } from "./scanpool.ts"
import type { Question } from "./store.ts"
import { readRunner, readViewCache, runnerActive, writeViewCacheAsync } from "./runstore.ts"
import { batchBranches, dossierBatch } from "./batch.ts"
import { emitChange } from "./events.ts"
import { answeredBy, baseName, buildLog, getRuns, repoLabel, candidateRoots, listTranscripts, mainOf, parseFrontMatter, pickDossiers, runnerOf, withBranchCopies, questionInRepo, sh, shOrNull, worktreesOf, type Pr, type QA } from "./runs.ts"
// The git host door (GitHub or Bitbucket, from the repository profile): scripts/git_host.py hands the call to gh on GitHub.
const GIT_HOST = ["python3", join(import.meta.dir, "..", "..", "scripts", "git_host.py")]

export type StubDossier = { id: string; title: string; status: string; repo: string; via: "merged"; answered: QA[] }
/** A dossier's open PR into its stub: the dashboard links it and shows whether it is a draft. */
export type MemberPr = { number: number; url: string; draft: boolean }
/** An in-progress dossier shown under a stub; `noPr` = no PR yet, parked on the accepting stub; `pr` = its open PR into the stub. */
export type StubMember = { id: string; noPr: boolean; pr?: MemberPr }
export type Stub = {
  branch: string; cut: string; state: "accepting" | "integrating" | "merged"; stage: string
  refAge: string; pr: Pr | null; dossiers: StubDossier[]; members: StubMember[]
  /** Set per request by the server from the integration and run files, which move faster than the scan. */
  canIntegrate?: boolean
}
export type RepoStubs = {
  repo: string; label: string; main: string; stubs: Stub[]; open: string[]; outside: OutsideDossier[]; batchPattern: string; unbatched: "shared" | "own"
  /** Every open PR each dossier owns, whatever its base (stacked PRs included), by number: the PR buttons of the silo rows. */
  prs?: Record<string, MemberPr[]>
}
/** A dossier's open PRs that target no open stub (development, a release, or a stack on such a PR). */
export type OutsidePr = { number: number; url: string; base: string; mergeable?: string; draft?: boolean }
export type OutsideDossier = { id: string; prs: OutsidePr[] }
/** Any open PR of the repo, as `gh pr list --json` gives it. */
export type OpenPr = { number: number; headRefName: string; baseRefName: string; url: string; mergeable?: string; isDraft?: boolean }
/** The stubs that are not merged (accepting or integrating), newest first. */
export function openStubs(stubs: Stub[]): Stub[] {
  return stubs.filter((s) => s.state !== "merged").sort((a, b) => b.cut.localeCompare(a.cut) || b.refAge.localeCompare(a.refAge) || b.branch.localeCompare(a.branch))
}
/** An open PR whose base is a stub branch. */
export type BasePr = { number: number; headRefName: string; url?: string; isDraft?: boolean }
/** Whether open PR `p` is dossier `d`'s: its `pr:` number, its `branch:` field as the head, or its id in the head name (any case). */
const ownsHead = (d: { id: string; pr?: string; branch?: string }, p: { number: number; headRefName: string }): boolean =>
  prFieldNumbers(d.pr).includes(p.number) || (!!d.branch && p.headRefName === d.branch.trim().replace(/^origin\//, "")) ||
  new RegExp(`(^|[^A-Za-z0-9])${d.id.replace(/[^\w-]/g, "")}(?![\w])`, "i").test(p.headRefName)
/**
 * Which in-progress dossiers belong under which open stub. A dossier belongs to a stub when an open PR into
 * that stub is its own (the `pr:` number, its `branch:` field, or its id in the head branch); `plan/...` heads never count. A dossier
 * in building/review, or with a live runner (queued, running, waiting or paused: a follow-up `/fix-deferred` or
 * `/plan` on a done dossier counts), and no open PR into any open stub yet goes under the accepting stub (the
 * newest open stub with no PR into development; else the newest open stub) with `noPr`, until its new PR into the
 * stub exists. A `pr:` field does not keep it off: a done dossier's `pr:` is its old, merged build PR; only an open
 * PR into an open stub places it, and the loop above has then already placed it. A halted runner (stopped or
 * failed) takes a PR-less dossier off; a done dossier with no live runner appears only through its open PR into
 * the stub; ready, planned and dropped dossiers never appear (unless live). Returns branch -> members; stubs with none are omitted.
 */
export function stubMembers(
  stubs: { branch: string; cut: string; refAge?: string; state: Stub["state"]; pr: unknown | null }[],
  dossiers: { id: string; status: string; pr?: string; branch?: string; live?: boolean; halted?: boolean; batch?: string }[],
  prsByBase: Record<string, BasePr[]>,
  batchPattern?: string,
): Record<string, StubMember[]> {
  const out: Record<string, StubMember[]> = {}
  const open = openStubs(stubs.map((s) => ({ ...s, refAge: s.refAge ?? "", stage: "", dossiers: [], members: [], pr: s.pr as Pr | null })))
  const add = (b: string, m: StubMember) => { (out[b] ??= []); if (!out[b].some((x) => x.id === m.id)) out[b].push(m) }
  const eligible = dossiers.filter((d) => ["building", "review", "pr"].includes(d.status) || d.live === true)
  // A finished build stays under its stub while its PR into the stub is open.
  const withPr = dossiers.filter((d) => ["building", "review", "pr", "done"].includes(d.status) || d.live === true)
  const placed = new Set<string>()
  for (const b of open.map((s) => s.branch)) {
    for (const p of prsByBase[b] ?? []) {
      if (/^plan\//.test(p.headRefName)) continue
      // Head branches name the id in any case: feat/w-130-… is W-130's.
      const hit = withPr.find((d) => ownsHead(d, p))
      if (hit) { add(b, { id: hit.id, noPr: false, ...(p.url ? { pr: { number: p.number, url: p.url, draft: p.isDraft === true } } : {}) }); placed.add(hit.id) }
    }
  }
  const acceptingFor = (d: { batch?: string }) => acceptingStubFor(open, d.batch ?? "", batchPattern ?? "")
  for (const d of eligible) {
    const acc = acceptingFor(d)
    if (!acc || placed.has(d.id)) continue
    // Without a PR a dossier belongs to the stub only while work on it is under way:
    // a runner that was stopped or failed takes it off until it resumes.
    if (d.live || (!d.halted && (d.status === "building" || d.status === "review"))) add(acc.branch, { id: d.id, noPr: true })
  }
  return out
}
/**
 * The open PRs that belong to a dossier (its `pr:` number, its `branch:` field, or its id in the head branch; `plan/` heads never count)
 * but do not go into an open stub: a PR into development or a release branch from before stubs existed, and any PR
 * stacked on one (its base is the head of an outside PR; it takes that PR's dossier). A PR whose base chain reaches
 * an open stub is on that stub, not outside. Returns one entry per dossier, PRs by number.
 */
export function outsideStubPrs(
  openStubBranches: string[],
  dossiers: { id: string; status: string; pr?: string; branch?: string; live?: boolean }[],
  prs: OpenPr[],
): OutsideDossier[] {
  const stubSet = new Set(openStubBranches)
  const withPr = dossiers.filter((d) => ["building", "review", "pr", "done"].includes(d.status) || d.live === true)
  const byHead = new Map(prs.map((p) => [p.headRefName, p]))
  const match = (p: OpenPr) => withPr.find((d) => ownsHead(d, p))?.id
  const onStub = (p: OpenPr, seen: Set<number>): boolean => {
    if (stubSet.has(p.baseRefName)) return true
    const parent = byHead.get(p.baseRefName)
    if (!parent || seen.has(parent.number)) return false
    return onStub(parent, new Set([...seen, p.number]))
  }
  const owner = (p: OpenPr, seen: Set<number>): string | undefined => {
    const own = match(p)
    if (own) return own
    const parent = byHead.get(p.baseRefName)
    return parent && !seen.has(parent.number) ? owner(parent, new Set([...seen, p.number])) : undefined
  }
  const out = new Map<string, OutsidePr[]>()
  for (const p of prs) {
    if (/^plan\//.test(p.headRefName) || onStub(p, new Set([p.number]))) continue
    const id = owner(p, new Set([p.number]))
    if (!id) continue
    const l = out.get(id) ?? []
    l.push({ number: p.number, url: p.url, base: p.baseRefName, ...(p.mergeable ? { mergeable: p.mergeable } : {}), ...(p.isDraft ? { draft: true } : {}) })
    out.set(id, l)
  }
  return [...out].map(([id, l]) => ({ id, prs: l.sort((a, b) => a.number - b.number) })).sort((a, b) => a.id.localeCompare(b.id))
}
/**
 * Every open PR that belongs to a dossier (its `pr:` number, its `branch:` field as the head, or its id in the head; `plan/` heads
 * never count), whatever its base: into a stub, into development, or stacked on another PR. Dossier id -> PRs by number.
 */
export function dossierOpenPrs(dossiers: { id: string; pr?: string; branch?: string }[], prs: OpenPr[]): Record<string, MemberPr[]> {
  const out: Record<string, MemberPr[]> = {}
  for (const p of prs) {
    if (/^plan\//.test(p.headRefName) || !p.url) continue
    const d = dossiers.find((x) => ownsHead(x, p))
    if (d) (out[d.id] ??= []).push({ number: p.number, url: p.url, draft: p.isDraft === true })
  }
  for (const l of Object.values(out)) l.sort((a, b) => a.number - b.number)
  return out
}
export type StubsView = { scannedAt: string; repos: RepoStubs[]; openWork: { repo: string; updated: string }[]; refreshing?: boolean }

// ---- pure parsers ----
/** The PR number a first-parent merge subject stands for, or null. */
export function prNumberOf(subject: string): number | null {
  const m = subject.match(/^Merge pull request #(\d+)\b/) ?? subject.match(/\(#(\d+)\)\s*$/) ?? subject.match(/^Merge .*#(\d+)\b/)
  return m ? Number(m[1]) : null
}
/** The number in a dossier's `pr:` field (`123`, `#123`, a PR URL), or null. */
export function prFieldNumber(v: string | undefined): number | null {
  const all = prFieldNumbers(v)
  return all.length ? all[all.length - 1] : null
}
/** Every PR number a `pr:` field names: a URL or number, or a list `[url1, url2]` (the newest is last). */
export function prFieldNumbers(v: string | undefined): number[] {
  return (v ?? "").replace(/^\[|\]$/g, "").split(",").map((x) => x.trim().match(/(\d+)\s*$/)).filter((m): m is RegExpMatchArray => !!m).map((m) => Number(m[1]))
}
/** Dossier ids for merge subjects: each subject's PR number looked up in `prToDossier`. */
export function dossiersOnMerges(subjects: string[], prToDossier: Map<number, string>, known?: Set<string>): string[] {
  const ids: string[] = []
  for (const s of subjects) {
    // A plan merged into the stub is not an implementation on it.
    if (/\bfrom \S+?\/plan\//.test(s)) continue
    const n = prNumberOf(s)
    let id = n === null ? undefined : prToDossier.get(n)
    // A fix or plan branch names its dossier: "Merge pull request #404 from o/fix/W-122-stub…".
    if (!id && known) id = (s.match(/\bfrom \S+?\/(\S+)/)?.[1].match(/\b[A-Z][A-Z0-9]*-\d+\b/g) ?? []).find((k) => known.has(k))
    if (id && !ids.includes(id)) ids.push(id)
  }
  return ids
}
/** The last `## Step N — name` / `## Round …` / `### Round …` heading of a stub record, or "". */
export function stubStage(text: string): string {
  let last = ""
  for (const m of text.matchAll(/^#{2,3}\s+((?:Step\s+\d+|Round\b).*?)\s*$/gm)) last = m[1]
  return last
}
/**
 * The stub's state from its newest PR into the target. A PR closed without merging (`CLOSED`: superseded or abandoned,
 * e.g. #4031 closed for #4143) is `closed`: the dashboard hides that branch and takes no work into it. A later PR
 * for the same branch is newer, so a re-opened integration shows again.
 */
export function stubState(pr: { state: string } | null): Stub["state"] | "closed" {
  if (!pr) return "accepting"
  const s = pr.state.toUpperCase()
  return s === "MERGED" ? "merged" : s === "OPEN" ? "integrating" : s === "CLOSED" ? "closed" : "accepting"
}
export const stubDate = (branch: string): string => branch.match(/\d{4}-\d{2}-\d{2}/)?.[0] ?? ""
export function summarizeChecks(rollup: any[]): { green: number; red: number; pending: number } {
  let green = 0, red = 0, pending = 0
  for (const k of rollup ?? []) {
    const v = String(k.conclusion || k.state || k.status || "").toUpperCase()
    if (["SUCCESS", "NEUTRAL", "SKIPPED"].includes(v)) green++
    else if (["FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"].includes(v)) red++
    else pending++
  }
  return { green, red, pending }
}

// ---- git / gh, cached 2 min ----
const TTL = 120_000
const memo = new Map<string, { at: number; v: any }>()
async function cached<T>(key: string, fn: () => Promise<T>): Promise<T> {
  const c = memo.get(key)
  if (c && Date.now() - c.at < TTL) return c.v
  const v = await fn()
  memo.set(key, { at: Date.now(), v })
  return v
}
const noGit = () => process.env.ASD_STUBS_NO_GIT === "1"
const noGh = () => process.env.ASD_RUNS_NO_GH === "1"

async function gh(main: string, args: string[]): Promise<any[] | null> {
  if (noGh()) return null
  try { const j = JSON.parse(await sh([...GIT_HOST, ...args], main, 10_000)); return Array.isArray(j) ? j : null } catch { return null }
}
/**
 * Refresh the stub, release and development remote-tracking refs of a main checkout, at most every
 * `ASD_STUB_FETCH_SECS` (default 180; 0 turns it off), so a merge into a stub reaches the card without any other
 * fetch. Only `refs/remotes/origin/...` move: no branch, worktree or index is touched. Auto gc is off for the call.
 * A moved ref drops the cached merge lists, so the next scan reads them again.
 */
export { batchBranches, dossierBatch } from "./batch.ts"
/**
 * Whether `branch` belongs to the batch `name` under the profile's batch pattern: `feature/<name>` is `feature/x`, and a
 * later cut of the same batch (after its PR merged) is `feature/x-2`. False when the pattern has no `<name>`.
 * The rule of scripts/stub_target.py (`in_batch`).
 */
// No template literals or dollar-brace: the dashboard page inlines this function (page.ts) into its raw template.
export function inBatch(pattern: string, name: string, branch: string): boolean {
  if (!name || !pattern.includes("<name>")) return false
  const base = pattern.replace("<date>", "").replace("<name>", name)
  if (branch === base) return true
  return branch.startsWith(base + "-") && /^\d+$/.test(branch.slice(base.length + 1))
}
/**
 * The open stub that work of batch `batch` parks under: with a batch and a `<name>` pattern, the accepting branch of that
 * batch only (none when the batch has no open branch); otherwise the accepting branch (the first open stub with no PR,
 * else the first open stub). `open` is in openStubs order. The dashboard page inlines it, so the same rules as inBatch.
 */
export function acceptingStubFor<S extends { branch: string; pr: unknown }>(open: S[], batch: string, pattern: string): S | undefined {
  if (!batch || !pattern.includes("<name>")) return open.find((s) => s.pr === null) ?? open[0]
  const own = open.filter((s) => inBatch(pattern, batch, s.branch))
  return own.find((s) => s.pr === null) ?? own[0]
}
/**
 * The open stub a numbered /plan run sits on before its dossier file exists. A brief with no batch under
 * `delivery.stub.unbatched: own` gets its own branch (`feature/<slug>`) when it builds, so it sits on no open stub yet;
 * otherwise acceptingStubFor. The dashboard page inlines it.
 */
export function planStubFor<S extends { branch: string; pr: unknown }>(open: S[], batch: string, pattern: string, unbatched: string): S | undefined {
  if (!batch && unbatched === "own" && pattern.includes("<name>")) return undefined
  return acceptingStubFor(open, batch, pattern)
}
/** The batch a free-form /plan brief names (`batch: <name>` anywhere in it), else "": a seed run's batch before its dossier exists. */
export function briefBatch(brief: string): string {
  const m = brief.match(/\bbatch:\s*([A-Za-z0-9_-]+)/)
  return m && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(m[1]) ? m[1] : ""
}
const lastFetch = new Map<string, number>()
export async function fetchStubRefs(main: string, now = Date.now()): Promise<boolean> {
  const every = Number(process.env.ASD_STUB_FETCH_SECS ?? 180) * 1000
  if (!every || noGit() || now - (lastFetch.get(main) ?? 0) < every) return false
  lastFetch.set(main, now)
  const before = await sh(["git", "-C", main, "for-each-ref", "--format=%(objectname)", "refs/remotes/origin"], undefined, 5000)
  const { prefix, target } = batchBranches(main)
  await sh(["git", "-C", main, "-c", "gc.auto=0", "fetch", "--quiet", "--prune", "--no-tags", "origin",
    ...new Set([`+refs/heads/${prefix}*:refs/remotes/origin/${prefix}*`, "+refs/heads/stub/*:refs/remotes/origin/stub/*"]), "+refs/heads/release/*:refs/remotes/origin/release/*",
    `+refs/heads/${target}:refs/remotes/origin/${target}`], undefined, 60_000)
  const after = await sh(["git", "-C", main, "for-each-ref", "--format=%(objectname)", "refs/remotes/origin"], undefined, 5000)
  if (before === after) return false
  for (const k of [...memo.keys()]) if (k.startsWith(`mg:${main}:`) || k.startsWith(`rd:${main}:`) || k.startsWith(`ls:${main}`)) memo.delete(k)
  return true
}
/**
 * The stub and release branches on origin. A failed `ls-remote` (a timeout, an SSH or network hiccup) is not "no
 * stubs": it falls back to the refs the last fetch left under `refs/remotes/origin` (the fetch prunes, so a deleted
 * stub is gone there too), and the failure is not cached. Before, one failed call emptied every stub card of the
 * repository for the cache's two minutes, and the open dossier PRs into the stub showed as outside any stub.
 */
export async function stubBranches(main: string): Promise<string[]> {
  const c = memo.get(`ls:${main}`)
  if (c && Date.now() - c.at < TTL) return c.v
  const { prefix } = batchBranches(main)
  const pats = [...new Set([`${prefix}*`, "stub/*", "release/*"])]
  const out = await shOrNull(["git", "-C", main, "ls-remote", "--heads", "origin", ...pats], undefined, 10_000)
  if (out === null) {
    const local = await sh(["git", "-C", main, "for-each-ref", "--format=%(refname:lstrip=3)", ...pats.map((p) => "refs/remotes/origin/" + p.replace(/\/?\*$/, ""))], undefined, 5000)
    return local.split("\n").filter(Boolean)
  }
  const v = out.split("\n").map((l) => l.split("\t")[1]?.replace(/^refs\/heads\//, "")).filter((b): b is string => !!b)
  memo.set(`ls:${main}`, { at: Date.now(), v })
  return v
}
async function prInto(main: string, branch: string): Promise<Pr | null> {
  return cached(`pr:${main}:${branch}`, async () => {
    const l = await gh(main, ["pr", "list", "--head", branch, "--base", batchBranches(main).target, "--state", "all", "--json", "number,state,url,isDraft,statusCheckRollup"])
    const j = l?.sort((a, b) => b.number - a.number)[0]
    return j ? { number: j.number, url: j.url, state: j.state, draft: j.isDraft === true, ...summarizeChecks(j.statusCheckRollup) } : null
  })
}
async function prsBase(main: string, branch: string): Promise<BasePr[]> {
  return cached(`base:${main}:${branch}`, async () => {
    const l = await gh(main, ["pr", "list", "--base", branch, "--state", "open", "--json", "number,headRefName,url,isDraft"])
    return (l ?? []).map((x) => ({ number: Number(x.number), headRefName: String(x.headRefName ?? ""), url: String(x.url ?? ""), isDraft: x.isDraft === true }))
  })
}
/** Every open PR of the repo, in one call (not one per dossier). */
async function openPrs(main: string): Promise<OpenPr[]> {
  return cached(`open:${main}`, async () => {
    const l = await gh(main, ["pr", "list", "--state", "open", "--limit", "200", "--json", "number,headRefName,baseRefName,url,mergeable,isDraft"])
    return (l ?? []).map((x) => ({ number: Number(x.number), headRefName: String(x.headRefName ?? ""), baseRefName: String(x.baseRefName ?? ""), url: String(x.url ?? ""), mergeable: x.mergeable ? String(x.mergeable) : undefined, isDraft: x.isDraft === true }))
  })
}
async function mergeSubjects(main: string, branch: string): Promise<string[]> {
  return (await sh(["git", "-C", main, "log", "--merges", "--first-parent", "--format=%s", `origin/${batchBranches(main).target}..origin/${branch}`], undefined, 10_000)).split("\n").filter(Boolean)
}
async function refDate(main: string, branch: string): Promise<string> {
  return (await sh(["git", "-C", main, "log", "-1", "--format=%cI", `origin/${branch}`], undefined, 5000)).trim()
}
/** The stub's record file: `stub-<date>.md` for `stub/<date>`, `stub-<date>-<branch slug>.md` for any branch. */
export function recordFile(main: string, branch: string): string | null {
  const dir = join(main, ".discovery", "analysis")
  const date = stubDate(branch), slug = branch.replace(/\//g, "-")
  try {
    const f = readdirSync(dir).filter((n) => n.startsWith("stub-") && n.endsWith(".md") &&
      (n.endsWith(`-${slug}.md`) || (branch.startsWith("stub/") && date !== "" && n === `stub-${date}.md`))).sort().pop()
    return f ? join(dir, f) : null
  } catch { return null }
}
export function recordStage(main: string, branch: string): string {
  const f = recordFile(main, branch)
  try { return f ? stubStage(readFileSync(f, "utf8")) : "" } catch { return "" }
}
const recordDate = (f: string | null) => (f ? f.match(/stub-(\d{4}-\d{2}-\d{2})/)?.[1] ?? "" : "")

// ---- assemble ----
type Doc = ReturnType<typeof pickDossiers>[number]
export async function buildStubs(questions: Question[], now = Date.now()): Promise<StubsView> {
  return (await buildStubsWithRoots(questions, now)).view
}
/** The view plus the worktrees of each main checkout it scanned, so the rescan need not list the roots again. */
export async function buildStubsWithRoots(questions: Question[], now = Date.now()): Promise<{ view: StubsView; groups: [string, string[]][] }> {
  const roots = await candidateRoots(questions, listTranscripts())
  const byMain = new Map<string, string[]>()
  for (const wt of roots) {
    const m = await mainOf(wt)
    byMain.set(m, [...(byMain.get(m) ?? []), wt])
  }
  const repos: RepoStubs[] = []
  for (const [main, wts] of byMain) {
    const ans = answeredBy(questions, (q) => questionInRepo(q, baseName(main), main))
    if (noGit() || !existsSync(join(main, ".git"))) continue
    await fetchStubRefs(main)
    const docs: Doc[] = await withBranchCopies(main, pickDossiers(wts, main))
    const byId = new Map(docs.map((d) => [d.front.id!, d]))
    const prToDossier = new Map<number, string>()
    for (const d of docs) for (const n of prFieldNumbers(d.front.pr)) prToDossier.set(n, d.front.id!)
    const mk = (id: string, via: StubDossier["via"]): StubDossier => {
      const d = byId.get(id)
      return { id, title: d?.front.title ?? "", status: d?.front.status ?? "", repo: baseName(main), via, answered: ans.get(id) ?? [] }
    }
    const stubs: Stub[] = []
    // A stub is a `stub/*` branch (the profile's batch prefix), or another branch /stub integrated (it has a record file).
    const { prefix } = batchBranches(main)
    for (const branch of (await stubBranches(main)).filter((b) => b.startsWith("stub/") || b.startsWith(prefix) || recordFile(main, b) !== null)) {
      const [pr, subjects, date] = await Promise.all([prInto(main, branch), cached(`mg:${main}:${branch}`, () => mergeSubjects(main, branch)), cached(`rd:${main}:${branch}`, () => refDate(main, branch))])
      const ids = dossiersOnMerges(subjects, prToDossier, new Set(byId.keys()))
      const dossiers = ids.map((id) => mk(id, "merged"))
      const state = stubState(pr)
      if (state === "closed") continue
      stubs.push({
        branch, cut: stubDate(branch) || recordDate(recordFile(main, branch)) || date.slice(0, 10), state, stage: state === "integrating" ? recordStage(main, branch) : "",
        refAge: date, pr, dossiers, members: [],
      })
    }
    const dinfo = docs.map((d) => ({ id: d.front.id!, status: d.front.status ?? "", pr: d.front.pr, branch: d.front.branch, batch: dossierBatch(d.front.batch, d.file, batchBranches(main).unbatched), live: runnerActive(runnerOf(baseName(main), d.front.id!, buildLog(d.text)).runner), halted: ["stopped", "failed"].includes(runnerOf(baseName(main), d.front.id!, buildLog(d.text)).runner?.state ?? "") }))
    if (stubs.length) {
      const prsByBase: Record<string, BasePr[]> = {}
      for (const s of openStubs(stubs)) prsByBase[s.branch] = await prsBase(main, s.branch)
      const mem = stubMembers(stubs, dinfo, prsByBase, batchBranches(main).pattern)
      for (const s of stubs) s.members = mem[s.branch] ?? []
    }
    const all = await openPrs(main)
    const outside = outsideStubPrs(openStubs(stubs).map((s) => s.branch), dinfo, all)
    const prs = dossierOpenPrs(dinfo, all)
    if (stubs.length || outside.length) { const sorted = stubs.sort((a, b) => b.cut.localeCompare(a.cut) || b.branch.localeCompare(a.branch)); repos.push({ repo: baseName(main), label: repoLabel(main), main, stubs: sorted, open: openStubs(sorted).map((s) => s.branch), outside, batchPattern: batchBranches(main).pattern, unbatched: batchBranches(main).unbatched, prs }) }
  }
  repos.sort((a, b) => a.repo.localeCompare(b.repo))
  return { view: { scannedAt: new Date(now).toISOString(), repos, openWork: [] }, groups: [...byMain] }
}

// ---- open work ----
export const openWorkDir = (): string => process.env.ASD_OPEN_WORK_DIR || join(homedir(), ".agentic", "open-work")
const pluginRoot = join(import.meta.dir, "..", "..")
const GEN = join(pluginRoot, "scripts", "generate_open_work.py")
const lastRun = new Map<string, { at: number; sig: string; inflight: boolean }>()
export const safeRepo = (r: string): boolean => /^[\w.-]+$/.test(r)

/** Dossier set + mtimes of every worktree of a repo. */
export function dossierSignature(wts: string[]): string {
  const parts: string[] = []
  for (const wt of wts) {
    const dir = join(wt, ".discovery", "dossiers")
    try { for (const n of readdirSync(dir).sort()) parts.push(`${wt}/${n}:${statSync(join(dir, n)).mtimeMs}`) } catch { /* none */ }
  }
  return parts.join("|")
}
/** dossierSignature without blocking the event loop. */
export async function dossierSignatureAsync(wts: string[]): Promise<string> {
  const parts: string[] = []
  for (const wt of wts) {
    const dir = join(wt, ".discovery", "dossiers")
    let names: string[] = []
    try { names = (await readdir(dir)).sort() } catch { continue }
    const sigs = await mapLimit(names, IO_CONCURRENCY, async (n) => { try { return (await stat(join(dir, n))).mtimeMs } catch { return null } })
    names.forEach((n, i) => { if (sigs[i] !== null) parts.push(`${wt}/${n}:${sigs[i]}`) })
  }
  return parts.join("|")
}
async function runGen(root: string, out: string, embed: boolean, linkBase = "", controlsFile = ""): Promise<boolean> {
  try {
    const p = Bun.spawn(["python3", GEN, "--root", root, "--worktrees", "--out", out, "--quiet", ...(embed ? ["--embed", "--simplify-default"] : []), ...(linkBase ? ["--link-base", linkBase] : []), ...(controlsFile ? ["--run-controls", controlsFile] : [])], { stdout: "ignore", stderr: "ignore", stdin: "ignore" })
    const t = setTimeout(() => p.kill(), 120_000)
    const code = await p.exited
    clearTimeout(t)
    return code === 0
  } catch { return false }
}
/** Regenerate `<out>/<repo>.html` when the dossiers changed, at most once per 30 s per repo. `--embed` is dropped when the script rejects it. */
export async function refreshOpenWork(repo: string, root: string, wts: string[], now = Date.now(), controls: Record<string, string> = {}, refsSig = ""): Promise<void> {
  const out = join(openWorkDir(), `${repo}.html`)
  // The ▶ in the report follows the runner state, so a run that stops or starts regenerates it.
  const sig = (await dossierSignatureAsync(wts)) + "#" + JSON.stringify(controls) + "#" + refsSig
  const st = lastRun.get(repo)
  if (st && (st.inflight || (st.sig === sig && (await fileSig(out)) !== null) || now - st.at < 30_000)) return
  await mkdir(openWorkDir(), { recursive: true })
  const rec = { at: now, sig, inflight: true }
  lastRun.set(repo, rec)
  const cf = join(openWorkDir(), `${repo}.controls.json`)
  await writeFile(cf, JSON.stringify(controls))
  try { if (!(await runGen(root, out, true, `/repo/${repo}`, cf))) await runGen(root, out, false) } finally { rec.inflight = false; rec.at = Date.now() }
}

// A restart serves the last view from disk at once; the first scan replaces it (readViewCache).
let cachedView: StubsView = readViewCache<StubsView>("stubs") ?? { scannedAt: "", repos: [], openWork: [] }
let inflight: Promise<void> | null = null
let lastScan = 0
let lastSig = ""
/** Whether a scan has finished in this process: until then the view is the one read from disk at start. */
let scannedLive = false
async function rescan(questions: Question[]): Promise<void> {
  const { view, groups } = await offThread("stubs", questions, () => buildStubsWithRoots(questions))
  const byMain = new Map<string, string[]>(groups)
  const openWork: StubsView["openWork"] = []
  for (const [main, wts] of byMain) {
    const repo = baseName(main)
    if (!safeRepo(repo)) continue
    const root = (await fileSig(join(main, ".discovery"))) !== null ? join(main, ".discovery") : join(wts[0], ".discovery")
    const runs = (await getRuns(() => questions)).runs.filter((r) => r.repo === repo)
    const controls: Record<string, string> = {}
    for (const r of runs) {
      if (r.controls.start.show && r.controls.start.ok) controls[r.id] = "start"
      else if (r.controls.resume.show && r.controls.resume.ok) controls[r.id] = "resume"
    }
    // A finished build's copy lives on its branch (the report overlays it), so a moved ref regenerates the report too.
    const refs = await sh(["git", "-C", main, "for-each-ref", "--format=%(objectname)", "refs/heads", "refs/remotes/origin"], undefined, 5000)
    await refreshOpenWork(repo, root, wts, Date.now(), controls, String(Bun.hash(refs)))
    try { openWork.push({ repo, updated: new Date((await stat(join(openWorkDir(), `${repo}.html`))).mtimeMs).toISOString() }) } catch { /* not generated */ }
  }
  const next = { ...view, openWork: openWork.sort((a, b) => a.repo.localeCompare(b.repo)) }
  const sig = JSON.stringify([next.repos.map((r) => [r.repo, r.stubs.map((s) => [s.branch, s.state, s.stage, s.pr, s.dossiers.map((d) => d.id), s.members])]), next.openWork])
  cachedView = next
  scannedLive = true
  void writeViewCacheAsync("stubs", next)
  if (sig !== lastSig) { lastSig = sig; emitChange("stubs") }
  emitChange("scan")
}
/** A run started or resumed from the dashboard: the next scan runs at once and regenerates the report, so a reload shows no stale ▶. */
export function refreshAfterControl(repo: string): void {
  lastRun.delete(repo)
  lastScan = 0
}
/** Cached view; a rescan starts in the background when older than 30 s. Answered Q&A is refreshed on every call. */
export async function getStubs(questions: () => Question[], opts: { fresh?: boolean } = {}): Promise<StubsView> {
  const start = () => { lastScan = Date.now(); inflight = rescan(questions()).catch(() => { lastScan = 0 }).finally(() => { inflight = null }) }
  if (!inflight && Date.now() - lastScan > 30_000) start()
  if (inflight && (!cachedView.scannedAt || (opts.fresh && !scannedLive))) await inflight
  if (opts.fresh && !scannedLive) { if (!inflight) start(); await inflight }
  const qs = questions()
  return { ...cachedView, refreshing: !scannedLive || inflight !== null, repos: cachedView.repos.map((r) => { const ans = answeredBy(qs, (q) => questionInRepo(q, r.repo, r.main)); return { ...r, stubs: r.stubs.map((s) => ({ ...s, dossiers: s.dossiers.map((d) => ({ ...d, answered: ans.get(d.id) ?? [] })) })) } }) }
}
/** The generated report for a repo; generated on demand when missing. */
export async function openWorkHtml(repo: string, questions: Question[]): Promise<string | null> {
  if (!safeRepo(repo)) return null
  const f = join(openWorkDir(), `${repo}.html`)
  if ((await fileSig(f)) === null) await getStubs(() => questions)
  return readText(f)
}
