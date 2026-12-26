// Owner-questions server. Run: bun --no-install shared/questions/server.ts
// Contract: references/owner-questions.md
import { planningRunsAsync } from "./planning.ts"
import { appendFileSync, existsSync, mkdirSync, openSync, readdirSync, statSync, watch, writeFileSync } from "node:fs"
import { AnsweredError, appendOwner, idForThread, readAll, readAllAsync, readOpenAsync, readQuestion, readQuestionAsync, readSidecarAsync, readSidecar, storeDir, writeSidecar, type Line, type Question } from "./store.ts"
import { PAGE } from "./page.ts"
import { addRuling, readRulings, removeRuling } from "./rulings.ts"
import { sweepOf } from "./patternsweep.ts"
import { quickFixesOf } from "./quickfix.ts"
import { buildLog, getRuns, scannedRuns, ownerRulingsFile, PHASE_NAMES, questionRepo, readDossier, readDossierAsync, shRun, undecidedDeferred, type Run } from "./runs.ts"
import { batchBranches, briefBatch, getStubs, openWorkHtml, recordFile, refreshAfterControl } from "./stubs.ts"
import { canIntegrate, checkRule, dossierPage, integrationPhase, integrationStopped, markIntegrating, readBlocks, readConversation, readIntegrate, readRunner, readRunnerAsync, readUpdates, readUpdatesAsync, readUpdatesSig, renderMarkdown, readViewCache, runnerActive, runsDir, writeViewCache } from "./runstore.ts"
import { changeGen, emitChange, subscribe } from "./events.ts"
import { groupByPhase, logEntries, mergeTimeline, nowPanel, parseRecord, splitSections } from "./timeline.ts"
import { runRunner, runTarget, runnerScript } from "./controls.ts"
import { failPending, markPending, PENDING_TTL_MS, stubResumePending } from "./pending.ts"
import { readFileSync } from "node:fs"
import { readdir } from "node:fs/promises"
import { readText } from "./asyncio.ts"
import { join } from "node:path"
import { pendingSlack, readRunThreadAsync, runSlackEnabled, runsWatchIgnored, threadChanged, writeRunThread } from "./runslack.ts"
import { startLagWatch } from "./lagwatch.ts"
import { archStemOf, previewStemOf, collapsedView, hasVisualReview, visualReview, vrDir } from "./vrlayout.ts"
import { hasPacket, packetCache, packetDir, packetSignature, readPacket } from "./packet.ts"
import { makeVrCache, vrSignature } from "./vrcache.ts"
import { PREVIEW_ALL_DIR, readParts, readPreviewComments, writePreviewComment } from "./vrparts.ts"
import type { Note } from "./vrreview.ts"
import { approveAll, buildAnswer, diagramsOf, dossierIntent, MAX_BODY, MAX_FEEDBACK_BODY, ReviewError, isReviewQuestion, readReview, reviewOptions, reviewState, setVerdict, submitFeedback } from "./vrreview.ts"
import { collapsedDiagram, DiagramError, mapStatus, openDiagram } from "./vrmap.ts"
import { askAgent, type DmDeps } from "./dmagent.ts"
import { listChatsAsync, readChat, say } from "./pagechat.ts"
import { awakeDeps, checkAwakeAsync, releaseAwake } from "./awake.ts"
import { slotsReading } from "./slots.ts"
import { checkDisk, diskDeps, diskReading, sweepDisk } from "./disk.ts"
import { checkDirtyMains, dirtyMainReading } from "./mainlock.ts"
import { api, apiGet, channelNameFor, keychainAsync, pageLink, POINTER_TEXT, questionBlocks, runSocket, type OwnerAction } from "./slack.ts"
import { agentCounts, openerBlocks, statusBlocks, type StatusRun } from "./runstatus.ts"
import { readAccounts, readAccountsAsync, setAccountRepos, usageDir } from "./accounts.ts"
import { freshMerges, mergeDetectorEnabled, nextMerges, readMergedPrs, readMergeSeen, touchMergeWake, writeMergedPrs, writeMergeSeen, type MergedPr } from "./merges.ts"
import { forgetPrBlockers, sh } from "./runs.ts"
import { enableScanWorker } from "./scanpool.ts"
import { branchedWork, flowsFile, flowViewsAsync, setFlow } from "./deliveryflows.ts"
import { buildModelViewsAsync, setReferee } from "./buildmodel.ts"
import { trustViews } from "./trustreport.ts"
import { argvFor, buildFacts, factsOnAsync, markMerged, runAutoWork, tickAutoWork, viewsFor, viewsForAsync } from "./autowork.ts"
import { logBlock } from "../claude/permission-denied.ts"
// The git host door (GitHub or Bitbucket, from the repository profile): scripts/git_host.py hands the call to gh on GitHub.
const GIT_HOST = ["python3", join(import.meta.dir, "..", "..", "scripts", "git_host.py")]

const DIR = storeDir()
const MIN = 60 * 1000
/** Reminders due after `elapsedMs` of waiting: at 30 min, at 1 h 30 (1 h later), then every 2 h. */
export function remindersDue(elapsedMs: number): number {
  if (elapsedMs < 30 * MIN) return 0
  if (elapsedMs < 90 * MIN) return 1
  return 2 + Math.floor((elapsedMs - 90 * MIN) / (120 * MIN))
}
let PORT = 0
const log = (m: string) => console.log(`[asd-questions] ${m}`)

/** Prefix every line the dashboard logs with an ISO UTC time, once, centrally. */
let stamped = false
export function stampConsole(): void {
  if (stamped) return
  stamped = true
  for (const k of ["log", "error"] as const) {
    const orig = console[k].bind(console)
    console[k] = (...a: unknown[]) => orig(new Date().toISOString(), ...a)
  }
}
let socketStarted = false

/** Show a macOS notification; the text goes through argv so no AppleScript escaping can break out. */
export function notify(title: string, subtitle: string, body: string): void {
  if (process.env.ASD_QUESTIONS_NO_NOTIFY === "1") return
  const flat = (s: string) => s.replace(/\s+/g, " ").slice(0, 200)
  const script = 'on run argv\ndisplay notification (item 3 of argv) with title (item 1 of argv) subtitle (item 2 of argv)\nend run'
  try {
    const proc = Bun.spawn(["osascript", "-e", script, flat(title), flat(subtitle), flat(body)], { stdout: "ignore", stderr: "pipe" })
    proc.exited.then(async (code) => {
      if (code !== 0) log(`notification failed: osascript exit ${code}: ${(await new Response(proc.stderr).text()).trim().slice(0, 300)}`)
      else log(`notified: ${flat(title)}`)
    })
  } catch (e) {
    log(`notification failed: ${(e as Error).message}`)
  }
}

// ---- Slack state ----
let botToken = ""
let slackChannel = ""
const owner = process.env.ASD_SLACK_USER ?? ""

async function dmChannel(): Promise<string> {
  if (!slackChannel) slackChannel = (await api("conversations.open", botToken, { users: owner })).channel.id
  return slackChannel
}
const slackOn = () => botToken !== ""

/* One private channel per repo, named after it, created on first use with the
   owner invited; everything about that repo (questions, run threads) goes
   there. A workspace without the channel scopes falls back to the DM. */
const repoChannels = new Map<string, string>()
async function findChannel(name: string): Promise<{ id: string; member: boolean } | null> {
  let cursor = ""
  for (let page = 0; page < 20; page++) {
    const r = await apiGet("conversations.list", botToken, { types: "private_channel,public_channel", exclude_archived: "true", limit: "999", ...(cursor ? { cursor } : {}) })
    const c = (r.channels ?? []).find((x: any) => x.name === name)
    if (c) return { id: c.id, member: !!c.is_member }
    cursor = r.response_metadata?.next_cursor ?? ""
    if (!cursor) return null
  }
  return null
}
async function repoChannel(repo: string): Promise<string> {
  const hit = repoChannels.get(repo)
  if (hit) return hit
  try {
    const base = channelNameFor(repo)
    let id = ""
    for (const name of [base, `${base}-pipeline`.slice(0, 79)]) {
      const found = await findChannel(name)
      if (found?.member) { id = found.id; break }
      if (found) continue                       // the name is someone else's channel: try the next
      try { id = (await api("conversations.create", botToken, { name, is_private: true })).channel.id; log(`slack channel #${name} created for ${repo}`); break }
      catch (e) { if (!/name_taken/.test(String(e))) throw e }
    }
    if (!id) throw new Error("no channel name left")
    if (owner) await api("conversations.invite", botToken, { channel: id, users: owner }).catch((e) => {
      if (!/already_in_channel|cant_invite_self/.test(String(e))) throw e
    })
    repoChannels.set(repo, id)
    return id
  } catch (e) {
    log(`slack repo channel for ${repo} unavailable (${(e as Error).message}); using the DM`)
    return dmChannel()
  }
}

async function slackPostQuestion(q: Question): Promise<void> {
  const channel = await repoChannel(q.repo)
  const r = await api("chat.postMessage", botToken, {
    channel,
    text: `${q.repo} · ${q.dossier}: ${q.text}`,
    blocks: questionBlocks(q, PORT),
  })
  writeSidecar(DIR, q.id, { channel: r.channel ?? channel, ts: r.ts })
}
async function slackThread(id: string, text: string): Promise<void> {
  const s = readSidecar(DIR, id)
  if (!s) return
  await api("chat.postMessage", botToken, { channel: s.channel, thread_ts: s.ts, text })
}
async function slackMarkAnswered(q: Question): Promise<void> {
  const s = readSidecar(DIR, q.id)
  if (!s) return
  await api("chat.update", botToken, { channel: s.channel, ts: s.ts, text: `${q.repo} · ${q.dossier}: answered`, blocks: questionBlocks(q, PORT, true) })
  await api("reactions.add", botToken, { channel: s.channel, timestamp: s.ts, name: "white_check_mark" }).catch((e) => {
    if (!/already_reacted/.test(String(e))) throw e
  })
}

// ---- Watch + notify ----
// `since`: ts of the agent line the reminders count from; `reminders`: how many were sent for it.
type Seen = { n: number; since: string; reminders: number; marked: boolean }
const seen = new Map<string, Seen>()
let scanning = false
let again = false

async function safe(p: Promise<unknown>, what: string): Promise<void> {
  try {
    await p
  } catch (e) {
    log(`${what}: ${(e as Error).message}`)
  }
}

export async function scan(): Promise<void> {
  if (scanning) return void (again = true)
  scanning = true
  try {
    // The open questions, plus the ones seen open that are not any more: their closing line still has to reach Slack.
    // An answered question never seen open needs nothing (it would only be marked), so no answered file is re-read here.
    const openNow = await readOpenAsync(DIR)
    const openIds = new Set(openNow.map((q) => q.id))
    const closing = (await Promise.all([...seen].filter(([id, s]) => !s.marked && !openIds.has(id)).map(([id]) => readQuestionAsync(DIR, id)))).filter((q): q is Question => q !== null)
    for (const q of [...openNow, ...closing]) {
      const s = seen.get(q.id)
      if (!s) {
        const side = await readSidecarAsync(DIR, q.id)
        const last = q.lines[q.lines.length - 1]
        // A question already posted before this start is caught up without a burst of reminders.
        const caughtUp = side && last.from === "agent" ? remindersDue(Date.now() - Date.parse(last.ts)) : 0
        seen.set(q.id, { n: q.lines.length, since: last.ts, reminders: caughtUp, marked: q.state === "answered" })
        if (q.state === "open" && !side) {
          notify(`${q.repo} · ${q.dossier}`, q.id, q.text)
          if (slackOn()) await safe(slackPostQuestion(q), "slack post question")
        }
        continue
      }
      const fresh = q.lines.slice(s.n)
      s.n = q.lines.length
      for (const l of fresh) {
        if (l.from === "agent" && l.kind === "reply" && slackOn()) await safe(slackThread(q.id, l.text), "slack reply")
        // A line about one diagram element, and the batch answer of a visual review, stay on the page (VR-04): Slack gets the question text only.
        else if (l.from === "owner" && l.via !== "slack" && !l.anchor && l.review !== true && slackOn()) {
          await safe(slackThread(q.id, `*Owner (${l.via ?? "cli"}) ${l.kind}${l.option ? ` ${l.option}` : ""}:* ${l.text}`), "slack mirror")
        }
      }
      if (q.state === "answered" && !s.marked) {
        s.marked = true
        if (slackOn()) await safe(slackMarkAnswered(q), "slack mark answered")
      }
      if (q.state === "open") {
        const last = q.lines[q.lines.length - 1]
        const now = Date.now()
        if (last.from !== "agent") continue
        if (last.ts !== s.since) { s.since = last.ts; s.reminders = 0 }
        if (remindersDue(now - Date.parse(last.ts)) > s.reminders) {
          s.reminders = remindersDue(now - Date.parse(last.ts))
          notify(`Still waiting: ${q.repo} · ${q.dossier}`, q.id, q.text)
          if (slackOn()) await safe(slackThread(q.id, `Reminder: still waiting for your answer. ${pageLink(PORT, q.id)}`), "slack reminder")
        }
      }
    }
  } finally {
    scanning = false
    if (again) {
      again = false
      await scan()
    }
  }
}

// ---- Slack progress thread per run ----
const runSeen = new Map<string, number>()
/** Signature (size:mtime) of each run log as of the last tick that left nothing pending to post. */
const runQuiet = new Map<string, string | null>()
let scanningRuns = false
/** The agent's own notes are markdown (bullets, tables): render them for the timeline. */
function withHtml<T extends { type: string; auto?: boolean; text: string; html?: string }>(es: T[]): T[] {
  for (const e of es) if (e.type === "update" && (!e.auto || (e as any).event === "step") && e.text) e.html = renderMarkdown(e.text)
  return es
}
const SERVER_START = Date.now()
/** Post the new lines of each run's updates store into its Slack thread; the first start line opens the thread. */
export async function scanRunThreads(): Promise<void> {
  if (!slackOn() || !runSlackEnabled() || scanningRuns) return
  scanningRuns = true
  try {
    for (const r of await allRuns()) {
      const key = `${r.repo}.${r.id}`
      // stat is cheaper than read: a log unchanged since a tick that left nothing to post has nothing new.
      const log = await readUpdatesSig(key, runsDir())
      if (runQuiet.get(key) === log.sig && !log.changed && runSeen.has(key)) continue
      const chrono = [...log.all].reverse()
      if (!chrono.length) continue
      const side = await readRunThreadAsync(runsDir(), key)
      // A run first seen without a thread: one that began before this server
      // started is caught up silently (no backlog after a restart); one that
      // began since is new and gets its thread from its first line.
      if (!runSeen.has(key)) {
        const began = Date.parse(String(chrono[0]?.ts ?? ""))
        const old = !side && !(began >= SERVER_START - 60_000)
        runSeen.set(key, side?.seen ?? (old ? chrono.length : 0))
        if (old) { runQuiet.set(key, log.sig); continue }
      }
      const link = `http://127.0.0.1:${PORT}/repo/${encodeURIComponent(r.repo)}/${encodeURIComponent(r.id)}`
      const { upto, msgs } = pendingSlack(chrono, runSeen.get(key)!, !!side, { repo: r.repo, id: r.id, title: r.title, link })
      let thread = side
      for (const m of msgs) {
        try {
          if (m.role === "open") {
            const res = await api("chat.postMessage", botToken, { channel: await repoChannel(r.repo), text: m.text, blocks: openerBlocks(m.text, r.repo, r.id) })
            thread = { channel: res.channel ?? slackChannel, ts: res.ts }
          } else if (thread) await api("chat.postMessage", botToken, { channel: thread.channel, thread_ts: thread.ts, text: m.text })
        } catch (e) { log(`slack run thread: ${(e as Error).message}`) }
      }
      runSeen.set(key, upto)
      if (msgs.length === 0 && !!thread === !!side) runQuiet.set(key, log.sig)
      else runQuiet.delete(key)
      if (thread && threadChanged(side, thread, upto)) writeRunThread(runsDir(), key, { ...thread, seen: upto })
    }
  } finally { scanningRuns = false }
}

// ---- Slack status on demand ----
/* `status` (or `status W-128`) in a repo channel lists that repo's running
   dossiers; in a run thread, that run; in the DM, every running dossier.
   The Status and Refresh buttons carry their scope and refresh in place. */
const channelRepo = new Map<string, string>()
async function repoOfChannel(channel: string, repos: string[]): Promise<string> {
  for (const [repo, id] of repoChannels) if (id === channel) return repo
  if (channelRepo.has(channel)) return channelRepo.get(channel)!
  let repo = ""
  try {
    const name = (await apiGet("conversations.info", botToken, { channel })).channel?.name ?? ""
    repo = repos.find((r) => [channelNameFor(r), `${channelNameFor(r)}-pipeline`.slice(0, 79)].includes(name)) ?? ""
  } catch { /* a DM, or no scope: no repo */ }
  channelRepo.set(channel, repo)
  return repo
}
function statusRun(r: Run): StatusRun {
  const key = `${r.repo}.${r.id}`
  const questions = r.questions.map((id) => ({ id, text: readQuestion(DIR, id)?.text ?? "" }))
  return {
    ...(r.runner?.waitingFor ? { waitingFor: r.runner.waitingFor } : {}),
    ...(r.runner?.heldReason ? { heldReason: r.runner.heldReason } : {}),
    ...(r.runner?.mergePrs?.length ? { mergePrs: r.runner.mergePrs } : {}),
    repo: r.repo, id: r.id, title: r.title, state: r.runner?.state ?? (r.running ? "running" : ""),
    phase: r.phase, phaseName: r.phaseName, account: r.runner?.account, started: r.runner?.started,
    resumesAt: r.runner?.resumesAt, context: r.session?.context || undefined, questions,
    updates: readUpdates(key, runsDir(), 3000),
    link: `http://127.0.0.1:${PORT}/repo/${encodeURIComponent(r.repo)}/${encodeURIComponent(r.id)}`,
  }
}
async function postStatus(a: Extract<OwnerAction, { type: "status" }>): Promise<void> {
  const runs = await allRuns()
  const repos = [...new Set(runs.map((r) => r.repo))]
  let repo = a.repo ?? ""
  let id = a.id ?? ""
  if (!id && a.threadTs) {
    const hit = runs.find((r) => { const t = readRunThread(runsDir(), `${r.repo}.${r.id}`); return t?.channel === a.channel && t.ts === a.threadTs })
    if (hit) { repo = hit.repo; id = hit.id }
  }
  if (!repo) repo = await repoOfChannel(a.channel, repos)
  const live = (r: Run) => !!r.runner && ["running", "testing", "waiting", "paused", "queued"].includes(r.runner.state)
  const picked = runs.filter((r) => (!repo || r.repo === repo) && (id ? r.id === id : live(r)))
  const { text, blocks } = statusBlocks(picked.map(statusRun), { repo: repo || undefined, id: id || undefined }, Date.now())
  if (a.refresh && a.ts) {
    // Refresh updates its own message; the Status button on a thread opener answers in that thread.
    await api("chat.update", botToken, { channel: a.channel, ts: a.ts, text, blocks })
    return
  }
  await api("chat.postMessage", botToken, { channel: a.channel, thread_ts: a.threadTs ?? a.ts, text, blocks })
}

// ---- Slack DM agent (dmagent.ts) ----
const DM_AGENT = process.env.ASD_DM_AGENT !== "0"
const dmDeps: DmDeps = {
  post: async (channel, threadTs, text) => (await api("chat.postMessage", botToken, { channel, thread_ts: threadTs, text })).ts,
  update: async (channel, ts, text) => { await api("chat.update", botToken, { channel, ts, text }) },
  configDir: () => (readAccounts([]).find((a) => a.next) ?? readAccounts([])[0])?.dir ?? process.env.CLAUDE_CONFIG_DIR ?? join(process.env.HOME || "", ".claude"),
  addDirs: async () => [...new Set((await allRuns()).map((r) => r.main).filter(Boolean))],
  log,
}
const { post: _p, update: _u, ...chatBase } = dmDeps

// ---- Slack inbound ----
async function onSlackAction(a: OwnerAction): Promise<void> {
  if (a.type === "status") {
    await postStatus(a)
    return
  }
  if (a.type === "ask") {
    // Second owner check (the first is in interpretEnvelope): the agent can edit and push, so only the owner starts it.
    if (!owner || a.user !== owner) { log(`dm agent: refused a message from ${a.user ?? "-"} (not the owner)`); return }
    void askAgent(a, dmDeps)
    return
  }
  if (a.type === "pointer") {
    await api("chat.postMessage", botToken, { channel: a.channel, thread_ts: a.threadTs, text: POINTER_TEXT })
    return
  }
  if (a.type !== "owner") return
  const q = readQuestion(DIR, a.id)
  if (!q) return
  let text = a.text
  if (a.option) {
    const o = q.options.find((x) => x.key === a.option)
    if (!o) return
    text = o.label
  }
  try {
    appendOwner(DIR, a.id, { kind: a.kind, text, option: a.option, via: "slack" })
  } catch (e) {
    if (e instanceof AnsweredError && a.threadTs && a.channel) {
      await api("chat.postMessage", botToken, { channel: a.channel, thread_ts: a.threadTs, text: "Already answered; the first answer is final." })
    }
    return
  }
  await scan()
}

// ---- HTTP ----
const json = (body: unknown, status = 200) => Response.json(body, { status })
const html = (body: string) => new Response(body, { headers: { "content-type": "text/html; charset=utf-8" } })
/** getRuns/getStubs take a sync question list; read it async first so the handler never blocks on the disk. */
/**
 * `fresh` is for a caller that acts on the view (run control, merge, routing, the automatic tick): it waits for the
 * first scan of this process, so after a restart it never acts on the view read back from disk. Reads for display
 * take the disk copy at once.
 */
const getRunsA = async (fresh = false) => { const qs = await readAllAsync(DIR); return getRuns(() => qs, { fresh }) }
const getStubsA = async (fresh = false) => { const qs = await readAllAsync(DIR); return getStubs(() => qs, { fresh }) }
const scannedRunsA = async (): Promise<Run[]> => { const qs = await readAllAsync(DIR); return scannedRuns(() => qs) }
const allRuns = async (fresh = false): Promise<Run[]> => (await getRunsA(fresh)).runs
/** A run to act on: always from a live scan (see getRunsA). */
const findRun = async (repo: string, id: string): Promise<Run | undefined> => (await allRuns(true)).find((r) => r.repo === repo && r.id === id)

/** The repo roots of a repo's runs (runner root, worktree, main checkout), main first. */
async function repoRoots(repo: string): Promise<string[]> {
  const runs = (await allRuns()).filter((r) => r.repo === repo)
  return [...new Set(runs.flatMap((r) => [r.main, r.runner?.root, r.worktree]).filter((x): x is string => !!x))]
}
/**
 * The dossier's repo root that holds its visual-review folder, the way the dossier routes find it. The name check lives
 * here for every visual-review route: a plain name, no leading dot, and a real run with that id (so no path is built from
 * anything else).
 */
async function vrFind(dossier: string, repo: string, anyRoot = false): Promise<{ ok: true; root: string; dossier: string; repo: string; runs: Run[] } | { ok: false; status: number; error: string }> {
  if (!/^[\w.-]+$/.test(dossier) || dossier.startsWith(".") || (repo && !/^[\w.-]+$/.test(repo))) return { ok: false, status: 400, error: "dossier (and repo) must be plain names" }
  // The lookup reads the runs of the last scan (scannedRuns): building the live view of every run costs seconds under load and
  // waits for the first scan of the process, and the routes only need where the dossier lives. A miss (unknown dossier, or no
  // root with a review) is retried once on a forced live view, so a run started since the last scan is still found; the
  // review files themselves are always read from disk by the route.
  const lookup = (all: Run[]) => {
    const runs = all.filter((r) => r.id === dossier && (!repo || r.repo === repo))
    const roots = [...new Set(runs.flatMap((r) => [r.worktree, r.runner?.root, r.main]).filter((x): x is string => !!x))]
    // Feedback on the dossier text needs no diagrams: without a visual review it goes to the first root the dossier runs in.
    return { runs, roots, root: roots.find((r) => hasVisualReview(r, dossier)) ?? (anyRoot ? roots[0] : undefined) }
  }
  let { runs, roots, root } = lookup(await scannedRunsA())
  if (!root) ({ runs, roots, root } = lookup(await allRuns(true)))
  if (!runs.length) return { ok: false, status: 404, error: "no such dossier" + (repo ? " in " + repo : "") }
  if (!root) return { ok: false, status: 404, error: "no visual review for " + dossier + ": none of l0/l1/l2.json exists under .discovery/visual-review/" + dossier + " in " + roots.join(", ") }
  // Without a repo, the repo is the one of the run whose root holds the review (not just the first run found).
  const own = runs.find((r) => [r.worktree, r.runner?.root, r.main].includes(root)) ?? runs[0]
  return { ok: true, root, dossier, repo: repo || own.repo, runs }
}
// The computed review of a dossier (every view validated and laid out) and each collapsed view, kept per dossier revision: the key is the
// directory plus the size and mtime of its graph files (vrSignature), so a request repeats no ELK run until a file changes.
const vrReviewCache = makeVrCache<Awaited<ReturnType<typeof visualReview>>>()
const vrCollapsedCache = makeVrCache<Awaited<ReturnType<typeof collapsedView>>>()
export const vrCacheStats = () => ({ review: vrReviewCache.stats(), collapsed: vrCollapsedCache.stats() })
export const clearVrCaches = () => { vrReviewCache.clear(); vrCollapsedCache.clear() }
/** The `diagrams` field of a run's detail: the paths of l0/l1/l2 and the review counts; null with no visual review. */
function vrDiagrams(run: Run) {
  for (const root of [run.worktree, run.runner?.root, run.main]) { const d = root ? diagramsOf(root, run.id) : null; if (d) return d }
  return null
}
/** The `feedback` field of a run's detail: the asset notes and viewed marks of review.json (no diagrams needed); empty when none. */
function vrFeedback(run: Run): { notes: Note[]; viewed: string[] } {
  for (const root of [run.worktree, run.runner?.root, run.main]) {
    const r = root ? readReview(vrDir(root, run.id), run.id) : null
    if (r && (r.notes?.length || r.viewed?.length)) return { notes: r.notes ?? [], viewed: r.viewed ?? [] }
  }
  return { notes: [], viewed: [] }
}
/** The open product question of the visual review for this dossier (its options are Approved and Changes requested), or undefined. */
async function vrQuestion(dossier: string, repo: string, runs: Run[]): Promise<Question | undefined> {
  return (await readOpenAsync(DIR)).find((q) => q.state === "open" && q.dossier === dossier && isReviewQuestion(q) && questionRepo(q, runs) === repo)
}

/**
 * The /api/runs body. Every open tab asks for it on every change event, and one build reads every run's live store
 * (seconds on a loaded machine), so concurrent requests share one build: a request joins the build in flight, or one
 * finished under 2 s ago, unless a change was announced since it started (changeGen), which starts a new one.
 */
let runsMemo: { gen: number; at: number; done: boolean; p: Promise<Record<string, unknown>> } | null = null
function runsView(): Promise<Record<string, unknown>> {
  const g = changeGen()
  const m = runsMemo
  if (m && m.gen === g && (!m.done || Date.now() - m.at < 2_000)) return m.p
  const next = { gen: g, at: Date.now(), done: false, p: buildRunsView() }
  runsMemo = next
  next.p.then(() => { next.done = true; next.at = Date.now() }, () => { if (runsMemo === next) runsMemo = null })
  return next.p
}
async function buildRunsView(): Promise<Record<string, unknown>> {
  // Live runs carry their agent counts (this stage); the accounts carry their windows and which runs use them.
  const v = await getRunsA()
  const open = await readOpenAsync(DIR)
  const openQs = new Set(open.map((q) => q.id))
  // A refusal counts as a blocker only while the run has an open question a ruling can answer.
  const asking = new Set(open.map((q) => `${questionRepo(q, v.runs)}.${q.dossier}`))
  const active = new Map(await Promise.all(v.runs.filter((r) => runnerActive(r.runner)).map(async (r) => [`${r.repo}.${r.id}`, await readUpdatesAsync(`${r.repo}.${r.id}`, runsDir(), 3000)] as const)))
  const runs0 = v.runs.map((r) => (runnerActive(r.runner) ? { ...r, agents: agentCounts(active.get(`${r.repo}.${r.id}`) ?? []), blocked: asking.has(`${r.repo}.${r.id}`) ? readBlocks(`${r.repo}.${r.id}`).length : 0 } : r))
  const listed = new Set(await readdir(runsDir()).catch(() => [] as string[]))
  const merged = await Promise.all(runs0.map(async (r) => { const m = await mergeState(`${r.repo}.${r.id}`, listed); return m ? { ...r, merge: m } : r }))
  const runs = merged
    .map((r) => ({ ...r, deferredUndecided: undecidedDeferred(r.deferred.items, r.runner?.command === "fix-deferred" && runnerActive(r.runner), openQs) }))
  const plans = await planRuns(runs)
  const accounts = await readAccountsAsync([...runs.filter((r) => runnerActive(r.runner)).map((r) => ({ key: r.runKey || `${r.repo}.${r.id}`, account: r.runner?.account })), ...plans.map((p) => ({ key: p.key, account: p.account }))])
  return { ...v, runs, plans, accounts, disk: diskReading(), dirtyMain: dirtyMainReading(), slots: slotsReading(), usageBusy: usageInflight, slack: slackOn(), pageId: PAGE_ID }
}

/** Server-Sent Events: a `changed` event with the kinds that changed; a comment heartbeat keeps the stream open. */
function events(req: Request): Response {
  let un = () => {}
  let hb: ReturnType<typeof setInterval> | undefined
  const enc = new TextEncoder()
  const stream = new ReadableStream({
    start(c) {
      const send = (t: string) => { try { c.enqueue(enc.encode(t)) } catch { /* closed */ } }
      send("retry: 3000\n: connected\n\n")
      un = subscribe((what) => send(`event: changed\ndata: ${JSON.stringify({ what })}\n\n`))
      hb = setInterval(() => send(": hb\n\n"), 15_000)
      req.signal.addEventListener("abort", () => { un(); clearInterval(hb) })
    },
    cancel() { un(); clearInterval(hb) },
  })
  return new Response(stream, { headers: { "content-type": "text/event-stream", "cache-control": "no-cache", connection: "keep-alive" } })
}

/** The last 200 lines of a run's `<key>.runner.log`, or null. */
function runnerLog(repo: string, id: string): string | null {
  try { return readFileSync(join(runsDir(), `${repo}.${id}.runner.log`), "utf8").split("\n").slice(-201).join("\n") } catch { return null }
}
const inflightControl = new Set<string>()
// After a pressed button's window closes the page must hear about it: one change event when the marker times out.
const expireWatch = (): void => { setTimeout(() => emitChange("runs"), PENDING_TTL_MS + 500).unref?.() }
/** The page's version: an open tab reloads when the server it talks to serves a different page. */
const PAGE_ID = String(Bun.hash(PAGE))
const summaryInflight = new Set<string>()
let usageInflight = false

export async function handle(req: Request): Promise<Response> {
  const url = new URL(req.url)
  const host = req.headers.get("host") ?? ""
  if (!/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(host)) return json({ error: "bad host" }, 403)
  const path = url.pathname
  const gr = path.match(/^\/repo\/([\w.-]+)\/graph$/)
  if (req.method === "GET" && gr) return new Response(null, { status: 302, headers: { location: `/repo/${gr[1]}` } })
  if (req.method === "GET" && (path === "/" || path === "/questions" || /^\/chat(\/[a-z0-9]+)?$/.test(path) || /^\/repo\/[\w.-]+(\/.*)?$/.test(path))) return html(PAGE)
  // The dashboard chat (pagechat.ts): the Slack DM agent, with this page as its channel.
  if (req.method === "GET" && path === "/api/chat") return json({ enabled: DM_AGENT, chats: await listChatsAsync() })
  const cg = path.match(/^\/api\/chat\/([a-z0-9]{6,40})$/)
  if (req.method === "GET" && cg) {
    const c = readChat(cg[1])
    return c ? json({ ...c, messages: c.messages.map((m) => ({ ...m, html: renderMarkdown(m.text) })) }) : json({ error: "no such conversation" }, 404)
  }
  if (req.method === "POST" && path === "/api/chat") {
    if (!DM_AGENT) return json({ error: "the agent is off (ASD_DM_AGENT=0)" }, 503)
    const b = (await req.json().catch(() => ({}))) as { text?: unknown; id?: unknown }
    const text = typeof b.text === "string" ? b.text.trim() : ""
    if (!text) return json({ error: "empty message" }, 400)
    if (b.id !== undefined && (typeof b.id !== "string" || !/^[a-z0-9]{6,40}$/.test(b.id))) return json({ error: "bad conversation id" }, 400)
    try {
      const r = await say(text.slice(0, 20_000), b.id as string | undefined, chatBase, () => emitChange("chat"))
      return json({ ok: true, id: r.id })
    } catch (e) { return json({ error: (e as Error).message }, 404) }
  }
  if (req.method === "GET" && path === "/api/events") return events(req)
  if (req.method === "GET" && path === "/api/runs") return json(await runsView())
  // The review packet (packet.ts): the JSON files of scripts/review_packet.py under .discovery/review-packet/<ID>/, read-only. The id is a
  // plain name of a real run (the same check as the visual-review routes), so no path comes from anything else; an absent file is absent.
  if (req.method === "GET" && path === "/api/review-packet") {
    const dossier = url.searchParams.get("dossier") ?? "", repo = url.searchParams.get("repo") ?? ""
    if (!/^[\w.-]+$/.test(dossier) || dossier.startsWith(".") || (repo && !/^[\w.-]+$/.test(repo))) return json({ error: "dossier (and repo) must be plain names" }, 400)
    const runs = (await allRuns(true)).filter((r) => r.id === dossier && (!repo || r.repo === repo))
    if (!runs.length) return json({ error: "no such dossier" + (repo ? " in " + repo : "") }, 404)
    const root = [...new Set(runs.flatMap((r) => [r.worktree, r.runner?.root, r.main]).filter((x): x is string => !!x))].find((r) => hasPacket(r, dossier))
    if (!root) return json({ error: "no review packet for " + dossier }, 404)
    const dir = packetDir(root, dossier)
    try { return json(await packetCache.get(dir, packetSignature(dir), async () => readPacket(root, dossier))) } catch (e) { return json({ error: "review packet failed: " + (e as Error).message }, 500) }
  }
  // Visual review (VR-03): the change graph l0/l1/l2.json of a dossier, laid out by ELK on the server. The dossier's repo
  // roots are those of its runs (worktree, runner root, main checkout), the way the dossier routes find it.
  if (req.method === "GET" && path === "/api/visual-review") {
    const f = await vrFind(url.searchParams.get("dossier") ?? "", url.searchParams.get("repo") ?? "")
    if (!f.ok) return json({ error: f.error }, f.status)
    // `set=preview-all`: the separate "All diagrams (preview)" view (vr_preview_all.py): its own directory, never an approval
    // (no review state, no approval controls), with the comment boxes of every part.
    if (url.searchParams.get("set") === "preview-all") {
      const pdir = join(vrDir(f.root, f.dossier), PREVIEW_ALL_DIR)
      try { return json({ ...(await vrReviewCache.get(pdir, vrSignature(pdir), () => visualReview(pdir, f.dossier))), review: null, previewAll: true, parts: readParts(pdir), comments: readPreviewComments(pdir) }) } catch (e) { return json({ error: "preview failed: " + (e as Error).message }, 500) }
    }
    const dir = vrDir(f.root, f.dossier)
    try { return json({ ...(await vrReviewCache.get(dir, vrSignature(dir), () => visualReview(dir, f.dossier))), review: reviewState(dir, f.dossier), intent: dossierIntent(f.root, dir, f.dossier), parts: readParts(dir), hasPreviewAll: existsSync(join(dir, PREVIEW_ALL_DIR, "parts.json")) }) } catch (e) { return json({ error: "visual review failed: " + (e as Error).message }, 500) }
  }
  // A comment on one part of the preview (kept beside the preview, not in review.json: a preview is never an approval).
  if (path === "/api/visual-review/preview-comment") {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const raw = await req.text()
    if (raw.length > MAX_FEEDBACK_BODY) return json({ error: "body is larger than " + MAX_FEEDBACK_BODY + " bytes" }, 413)
    let b: any
    try { b = JSON.parse(raw) } catch { return json({ error: "body must be JSON" }, 400) }
    if (!b || typeof b !== "object" || Array.isArray(b)) return json({ error: "body must be a JSON object" }, 400)
    const f = await vrFind(typeof b.dossier === "string" ? b.dossier : "", typeof b.repo === "string" ? b.repo : "")
    if (!f.ok) return json({ error: f.error }, f.status)
    try { return json({ ok: true, comments: writePreviewComment(join(vrDir(f.root, f.dossier), PREVIEW_ALL_DIR), b.part, b.comment) }) } catch (e) { return json({ error: (e as Error).message }, 400) }
  }

  // The same view with some groups collapsed to one box: the collapsed graph and its layout (the page only draws it).
  if (req.method === "GET" && path === "/api/visual-review/layout" && url.searchParams.has("path")) {
    // A committed diagram of a repo (the product map), folded the same way: `repo` + `path` instead of `dossier` + `view`.
    const repo = url.searchParams.get("repo") ?? ""
    if (!/^[\w.-]+$/.test(repo)) return json({ error: "repo must be a plain name" }, 400)
    const root = (await repoRoots(repo))[0]
    if (!root) return json({ error: "no such repo" }, 404)
    const ids = (url.searchParams.get("collapsed") ?? "").split(",").filter(Boolean)
    if (ids.some((i) => i.length > 200)) return json({ error: "collapsed ids are too long" }, 400)
    try { return json(await collapsedDiagram(root, url.searchParams.get("path") ?? "", (await mapStatus(repo, root)).diagrams, ids)) } catch (e) { return json({ error: "collapsed layout failed: " + (e as Error).message }, 400) }
  }
  if (req.method === "GET" && path === "/api/visual-review/layout") {
    const f = await vrFind(url.searchParams.get("dossier") ?? "", url.searchParams.get("repo") ?? "")
    if (!f.ok) return json({ error: f.error }, f.status)
    const ids = (url.searchParams.get("collapsed") ?? "").split(",").filter(Boolean)
    if (ids.some((i) => i.length > 200)) return json({ error: "collapsed ids are too long" }, 400)
    try { return json(await vrCollapsedCache.get(vrDir(f.root, f.dossier) + "|" + (url.searchParams.get("view") ?? "") + "|" + ids.join(","), vrSignature(vrDir(f.root, f.dossier)), () => collapsedView(vrDir(f.root, f.dossier), url.searchParams.get("view") ?? "", ids))) } catch (e) { return json({ error: "collapsed layout failed: " + (e as Error).message }, 400) }
  }
  // VR-04: one verdict on one element (saved to review.json), the answer text built from all of them, and the question it answers.
  if (path === "/api/visual-review/review") {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const raw = await req.text()
    if (raw.length > MAX_BODY) return json({ error: "body is larger than " + MAX_BODY + " bytes" }, 413)
    let b: any
    try { b = JSON.parse(raw) } catch { return json({ error: "body must be JSON" }, 400) }
    if (!b || typeof b !== "object" || Array.isArray(b)) return json({ error: "body must be a JSON object" }, 400)
    const f = await vrFind(typeof b.dossier === "string" ? b.dossier : "", typeof b.repo === "string" ? b.repo : "")
    if (!f.ok) return json({ error: f.error }, f.status)
    const dir = vrDir(f.root, f.dossier)
    try {
      const r = setVerdict(dir, f.dossier, b)
      // A Question with a comment goes to the agent as a follow-up that carries the anchor; the question stays open.
      let followup = false
      const q = r.followup ? await vrQuestion(f.dossier, f.repo, f.runs) : undefined
      if (r.followup && q) {
        try { appendOwner(DIR, q.id, { kind: "followup", text: "Element " + r.followup.anchor.element + " (" + r.followup.anchor.diagram + "): " + r.followup.text, via: "page", anchor: r.followup.anchor }); followup = true; void scan() } catch { /* the question was answered meanwhile: the verdict is still saved */ }
      }
      return json({ ok: true, review: r.state, followup })
    } catch (e) {
      if (e instanceof ReviewError) return json({ error: e.message }, e.status)
      return json({ error: (e as Error).message }, 500)
    }
  }
  // Unified feedback control: the one "Send review" submit of the page. Notes on the summary, dossier sections, ADRs, deferred
  // items and panes, and the viewed marks, go to review.json (no diagrams needed); the ones the agent must act on go to it as follow-ups.
  if (path === "/api/visual-review/feedback") {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const raw = await req.text()
    if (raw.length > MAX_FEEDBACK_BODY) return json({ error: "body is larger than " + MAX_FEEDBACK_BODY + " bytes" }, 413)
    let b: any
    try { b = JSON.parse(raw) } catch { return json({ error: "body must be JSON" }, 400) }
    if (!b || typeof b !== "object" || Array.isArray(b)) return json({ error: "body must be a JSON object" }, 400)
    const f = await vrFind(typeof b.dossier === "string" ? b.dossier : "", typeof b.repo === "string" ? b.repo : "", true)
    if (!f.ok) return json({ error: f.error }, f.status)
    try {
      const r = submitFeedback(vrDir(f.root, f.dossier), f.dossier, b)
      let sent = 0
      const q = r.followups.length ? await vrQuestion(f.dossier, f.repo, f.runs) : undefined
      if (q) for (const n of r.followups) {
        const i = n.anchor.indexOf(":"), anchor = { diagram: i < 0 ? n.anchor : n.anchor.slice(0, i), element: i < 0 ? n.anchor : n.anchor.slice(i + 1) }
        try { appendOwner(DIR, q.id, { kind: "followup", text: (n.blocking ? "Blocking " : "") + n.verdict + " on " + n.anchor + (n.comment ? ": " + n.comment : ""), via: "page", anchor }); sent++ } catch { /* the question was answered meanwhile: the note is still saved */ }
      }
      if (sent) void scan()
      return json({ ok: true, review: r.state, followups: sent })
    } catch (e) {
      if (e instanceof ReviewError) return json({ error: e.message }, e.status)
      return json({ error: (e as Error).message }, 500)
    }
  }
  // One click: every element of every diagram OK, then the review question answered Approved, rebuilt from review.json
  // like any review answer. Refused (nothing written) when there is no open review question to answer.
  if (path === "/api/visual-review/approve-all") {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const raw = await req.text()
    if (raw.length > MAX_BODY) return json({ error: "body is larger than " + MAX_BODY + " bytes" }, 413)
    let b: any
    try { b = JSON.parse(raw) } catch { return json({ error: "body must be JSON" }, 400) }
    if (!b || typeof b !== "object" || Array.isArray(b)) return json({ error: "body must be a JSON object" }, 400)
    const f = await vrFind(typeof b.dossier === "string" ? b.dossier : "", typeof b.repo === "string" ? b.repo : "")
    if (!f.ok) return json({ error: f.error }, f.status)
    const q = await vrQuestion(f.dossier, f.repo, f.runs)
    const keys = q ? reviewOptions(q.options) : null
    if (!q || !keys) return json({ error: "no open visual-review question for " + f.dossier }, 409)
    try {
      const st = approveAll(vrDir(f.root, f.dossier), f.dossier, b.hashes)
      const a = buildAnswer(st, f.dossier)
      if (a.option !== "A") return json({ error: "the review does not read as approved: " + st.summary.text, review: st }, 409)
      const after = appendOwner(DIR, q.id, { kind: "answer", text: a.text, option: keys.A, via: "page", review: true })
      void scan()
      return json({ ok: true, review: st, question: after }, 201)
    } catch (e) {
      if (e instanceof ReviewError) return json({ error: e.message }, e.status)
      if (e instanceof AnsweredError) return json({ error: "already answered" }, 409)
      return json({ error: (e as Error).message }, 500)
    }
  }
  if (req.method === "GET" && path === "/api/visual-review/answer") {
    const f = await vrFind(url.searchParams.get("dossier") ?? "", url.searchParams.get("repo") ?? "")
    if (!f.ok) return json({ error: f.error }, f.status)
    const q = await vrQuestion(f.dossier, f.repo, f.runs)
    const st = reviewState(vrDir(f.root, f.dossier), f.dossier)
    const a = buildAnswer(st, f.dossier)
    const keys = q ? reviewOptions(q.options) : null
    return json({ question: q?.id ?? "", option: keys ? keys[a.option] : "", choice: a.option, text: a.text, summary: st.summary, canSend: !!q && !!keys && st.summary.checked > 0 })
  }
  // VR-06: the committed product map of a repo, whether it is stale (vr_map.py check, cached on the map's mtime), and its committed diagrams.
  if (req.method === "GET" && path === "/api/visual-review/map") {
    const repo = url.searchParams.get("repo") ?? ""
    if (!/^[\w.-]+$/.test(repo)) return json({ error: "repo must be a plain name" }, 400)
    const root = (await repoRoots(repo))[0]
    if (!root) return json({ error: "no such repo" }, 404)
    return json(await mapStatus(repo, root))
  }
  if (req.method === "GET" && path === "/api/visual-review/diagram") {
    const repo = url.searchParams.get("repo") ?? "", rel = url.searchParams.get("path") ?? ""
    if (!/^[\w.-]+$/.test(repo)) return json({ error: "repo must be a plain name" }, 400)
    const root = (await repoRoots(repo))[0]
    if (!root) return json({ error: "no such repo" }, 404)
    try { return json(await openDiagram(root, rel, (await mapStatus(repo, root)).diagrams)) } catch (e) { return json({ error: (e as Error).message }, e instanceof DiagramError ? e.status : 404) }
  }
  // The vendored ELK worker, from the dashboard's own origin (nothing is fetched from a CDN).
  if (req.method === "GET" && path === "/vendor/elk/elk-worker.min.js") {
    return new Response(Bun.file(new URL("./vendor/elk/elk-worker.min.js", import.meta.url)), { headers: { "content-type": "text/javascript; charset=utf-8", "cache-control": "public, max-age=86400" } })
  }
  // The owner reserves an account for repos (or opens it again) from its card: accounts.json `repos`.
  if (path === "/api/accounts/repos") {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const b = (await req.json().catch(() => ({}))) as { name?: unknown; repos?: unknown }
    if (typeof b.name !== "string" || !b.name) return json({ error: "name is required" }, 400)
    const done = setAccountRepos(b.name, b.repos)
    if ("error" in done) return json({ error: done.error }, done.status)
    emitChange("runs")
    return json(done)
  }
  if (path === "/api/accounts/refresh") {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    if (usageInflight) return json({ error: "already checking" }, 409)
    usageInflight = true
    // One tiny haiku call per account reads its windows; the page refreshes when the files land.
    void runRunner(["usage"], 5 * 60_000).finally(() => { usageInflight = false; emitChange("runs") })
    emitChange("runs")
    return json({ ok: true, output: "checking the accounts" })
  }
  if (req.method === "GET" && path === "/api/stubs") {
    const view = await getStubsA()
    return json({ ...view, repos: view.repos.map((r) => ({ ...r, stubs: r.stubs.map((s) => {
      const key = `${r.repo}.${s.branch.replace(/\//g, "-")}`
      const integrate = readIntegrate(key), runner = readRunner(key)
      const stopped = s.state === "integrating" && integrationStopped(integrate, runner)
      return { ...s, canIntegrate: canIntegrate(s.state, integrate, runner), stopped, stoppedWhy: stopped ? integrate?.error ?? "" : "", ...(s.state === "integrating" ? { phase: integrationPhase(integrate, runner) } : {}) }
    }) })) })
  }
  const ow = path.match(/^\/open-work\/([\w.-]+)$/)
  if (req.method === "GET" && ow) {
    const html = await openWorkHtml(ow[1], await readAllAsync(DIR))
    return html === null ? json({ error: "no open-work report for that repo" }, 404) : new Response(html, { headers: { "content-type": "text/html; charset=utf-8" } })
  }
  const tl = path.match(/^\/api\/timeline\/([\w.-]+)\/([\w.-]+)$/)
  if (req.method === "GET" && tl) {
    const runs = await allRuns()
    const run = runs.find((r) => r.repo === tl[1] && r.id === tl[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    let log: string[] = []
    try { log = logEntries(buildLog(await readDossierAsync(run.file))) } catch { /* unreadable */ }
    const updates = await readUpdatesAsync(run.runKey || `${run.repo}.${run.id}`, runsDir(), 1000)
    const questions = (await readAllAsync(DIR)).filter((q) => q.dossier === run.id && questionRepo(q, runs) === run.repo)
    const entries = withHtml(mergeTimeline({ updates, questions, names: PHASE_NAMES }))
    // One tab per run section: Implement dossier (the /work-on phases), then each later command (its own steps).
    const sections = splitSections(entries).map((x) => ({ cmd: x.cmd, label: x.label, lastTs: x.lastTs, groups: groupByPhase(x.entries, x.cmd ? "Started" : "Setup", false) }))
    const groups = sections[0].groups
    const activity: unknown[] = []
    // The Now panel follows the section the run is in now (the newest one).
    const latest = sections.reduce((a, b) => (b.lastTs > a.lastTs ? b : a), sections[0])
    const now = nowPanel(entries, latest.groups, { runner: run.runner?.state, waiting: questions.filter((q) => q.state === "open").map((q) => q.id), fallbackPhase: run.phase === "plan" ? "" : run.phase })
    let html = ""
    try { html = renderMarkdown((await readDossierAsync(run.file)).replace(/^---\n[\s\S]*?\n---\n?/, "")) } catch { /* unreadable */ }
    let summary: { html: string; ts: string } | null = null
    try {
      const sp = join(runsDir(), `${run.repo}.${run.id}.summary.md`)
      summary = { html: renderMarkdown(readFileSync(sp, "utf8")), ts: new Date(statSync(sp).mtimeMs).toISOString() }
    } catch { /* none yet */ }
    const c = readConversation(`${run.repo}.${run.id}`, run.runner?.state === "done")
    const conv = { ...c, result: c.result ? { ...c.result, html: renderMarkdown(c.result.text) } : null, chat: c.chat.map((l) => ({ ...l, html: renderMarkdown(l.text) })), canChat: !!c.result && !runnerActive(run.runner) }
    const openQ = questions.filter((q) => q.state === "open").sort((a, b) => b.ts.localeCompare(a.ts))[0]?.id ?? ""
    // A refusal is only a blocker while the agent waits on the owner (an open question a ruling can answer); otherwise it did without the call.
    const blocks = openQ ? readBlocks(`${run.repo}.${run.id}`) : []
    return json({ run, html, entries, groups, sections, activeSection: latest.cmd, activity, now, log, conv, summary, blocks, rulings: readRulings(run.repo), blockQuestion: openQ, diagrams: vrDiagrams(run), feedback: vrFeedback(run), summaryBusy: summaryInflight.has(`${run.repo}.${run.id}`), empty: entries.length === 0, planning: run.status === "planned" && updates.length > 0, phaseNames: PHASE_NAMES })
  }
  const dd = path.match(/^\/api\/dossier\/([\w.-]+)\/([\w.-]+)$/)
  if (req.method === "GET" && dd) {
    const run = await findRun(dd[1], dd[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    try { return json({ run, html: renderMarkdown((await readDossierAsync(run.file)).replace(/^---\n[\s\S]*?\n---\n?/, "")) }) } catch { return json({ error: "dossier unreadable" }, 404) }
  }
  if (req.method === "GET" && path === "/api/stub") {
    const repo = url.searchParams.get("repo") ?? "", branch = url.searchParams.get("branch") ?? ""
    const rs = (await getStubsA()).repos.find((r) => r.repo === repo)
    const stub = rs?.stubs.find((s) => s.branch === branch)
    if (!rs || !stub) return json({ error: "no such stub" }, 404)
    const slug = branch.replace(/\//g, "-"), key = `${repo}.${slug}`
    const file = recordFile(rs.main, branch)
    let record = ""
    try { record = file ? readFileSync(file, "utf8") : "" } catch { /* unreadable */ }
    const questions = (await readAllAsync(DIR)).filter((q) => q.dossier === slug || q.dossier === branch || `${q.repo}.${q.dossier}` === key)
    const recordEntries = parseRecord(record, stub.cut)
    const upd = await readUpdatesAsync(key, runsDir(), 1000)
    const extra = recordEntries.filter((e) => e.type === "boundary").map((e) => ({ ...e, text: "" }))
    const entries = withHtml(mergeTimeline({ updates: upd, questions, extra, unit: "Step" }))
    const groups = groupByPhase(entries, "Before the first step", false)
    const activity: unknown[] = []
    const runner = readRunner(key)
    const pending = stubResumePending(repo, slug, runner)
    const now = nowPanel(entries, groups, { runner: runner?.state ?? "", waiting: questions.filter((q) => q.state === "open").map((q) => q.id), fallbackPhase: "" })
    const integrate = readIntegrate(key)
    let land: any = null
    try { land = JSON.parse(readFileSync(join(runsDir(), `${key}.land.json`), "utf8")) } catch { /* the scripted merge has not looked at it */ }
    return json({ repo, stub, key, entries, groups, activity, now, runner, integrate, pending, land, record: recordEntries, empty: entries.every((e) => e.type === "boundary"), hasRecord: !!file })
  }
  // Integrate a stub: its finished dossiers through the merge queue (FIFO), then /stub on the runner; and Stop/Resume of
  // that /stub run. POST {repo, branch, action: integrate|stop|resume}.
  const ps = path.match(/^\/api\/pattern-sweep\/([\w.-]+)$/)
  if (req.method === "GET" && ps) return json(sweepOf(ps[1]))
  const qf = path.match(/^\/api\/quick-fix\/([\w.-]+)$/)
  if (req.method === "GET" && qf) return json({ repo: qf[1], fixes: quickFixesOf(qf[1]) })
  if (req.method === "GET" && path === "/api/autowork") return json({ repos: (await viewsForAsync((await getRunsA()).runs)) })
  if (req.method === "POST" && path === "/api/autowork") {
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const b = await req.json().catch(() => ({})) as { repo?: string; action?: string; batch?: string }
    const v = (await viewsForAsync((await getRunsA(true)).runs)).find((x) => x.repo === b.repo)
    const argv = v ? argvFor(String(b.action), v.root, typeof b.batch === "string" ? b.batch.slice(0, 300) : "") : null
    if (!v || !argv) return json({ error: "no such repository, or the action is not enable, disable, start-now or resume" }, v ? 400 : 404)
    const r = await runAutoWork(argv)
    emitChange("runs")
    return json({ ok: r.ok, output: r.output }, r.ok ? 200 : 409)
  }
  if (req.method === "GET" && path === "/api/trust-report") return json({ repos: trustViews((await viewsForAsync((await getRunsA()).runs)).map((v) => v.repo)) })
  if (req.method === "GET" && path === "/api/delivery-flows") return json({ repos: await flowViewsAsync((await viewsForAsync((await getRunsA()).runs)).map((v) => ({ repo: v.repo, root: v.root }))) })
  if (req.method === "POST" && path === "/api/delivery-flows") {
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const b = await req.json().catch(() => ({})) as { repo?: string; flow?: string; on?: boolean }
    const fv = (await viewsForAsync((await getRunsA(true)).runs)).find((x) => x.repo === b.repo)
    if (!fv) return json({ error: "no such repository" }, 404)
    const r = setFlow(String(b.repo), String(b.flow), b.on === true, flowsFile(), fv.root)
    if (r.ok) emitChange("runs")
    return json(r, r.ok ? 200 : 409)
  }
  if (req.method === "GET" && path === "/api/build-model") return json({ repos: await buildModelViewsAsync((await viewsForAsync((await getRunsA()).runs)).map((v) => v.repo)) })
  if (req.method === "POST" && path === "/api/build-model") {
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const b = await req.json().catch(() => ({})) as { repo?: string; on?: boolean }
    if (typeof b.on !== "boolean") return json({ error: "`on` is true or false" }, 400)
    if (!(await viewsForAsync((await getRunsA(true)).runs)).some((x) => x.repo === b.repo)) return json({ error: "no such repository" }, 404)
    const r = setReferee(String(b.repo), b.on)
    if (r.ok) emitChange("runs")
    return json(r, r.ok ? 200 : 409)
  }
  if (req.method === "POST" && path === "/api/stub/control") {
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const b = await req.json().catch(() => ({})) as { repo?: string; branch?: string; action?: string; force?: boolean }
    const rs = (await getStubsA(true)).repos.find((r) => r.repo === b.repo)
    const stub = rs?.stubs.find((x) => x.branch === b.branch)
    const pre = rs ? batchBranches(rs.main).prefix : "stub/"
    if (!rs || !stub || !(/^(stub|release)\/[\w.-]+$/.test(stub.branch) || (stub.branch.startsWith(pre) && /^[\w.-]+$/.test(stub.branch.slice(pre.length))))) return json({ error: "no such stub" }, 404)
    const slug = stub.branch.replace(/\//g, "-")
    if (b.action === "integrate") {
      // One integrate per stub: a press while one runs (readIntegrate reads "merging" only for a live pid) starts nothing. The
      // script holds the same lock (`<key>.integrate.lock`) for the race this cannot see, and a second process exits at once.
      if (readIntegrate(`${rs.repo}.${slug}`)?.state === "merging") return json({ ok: true, already: true })
      const fd = openSync(join(runsDir(), `${rs.repo}.${slug}.integrate.log`), "a")
      // `force` is the owner's override of the pending-work and open-PR holds (delivery.flows.branched_work; merge_dossier.py --override-pending)
      const proc = Bun.spawn(["python3", mergeScript(), "--integrate", stub.branch, "--root", rs.main, ...(b.force === true ? ["--override-pending"] : [])], { stdout: fd, stderr: fd, stdin: "ignore" })
      proc.unref()
      markIntegrating(`${rs.repo}.${slug}`, { pid: proc.pid, root: rs.main, branch: stub.branch })   // so the button goes with this response
      emitChange("stubs")
      return json({ ok: true })
    }
    if (b.action === "stop" || b.action === "resume") {
      if (b.action === "resume") { markPending(rs.repo, slug, "resume"); expireWatch() }
      const r = await runRunner(b.action === "stop" ? ["stop", slug, "--root", rs.main] : [slug, "--root", rs.main, "--command", "stub", "--items", stub.branch])
      if (!r.ok && b.action === "resume") failPending(rs.repo, slug, "resume", r.output)
      emitChange("stubs")
      return json({ ok: r.ok, output: r.output }, r.ok ? 200 : 409)
    }
    return json({ error: "action is integrate, stop or resume" }, 400)
  }
  const rl = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/log$/)
  if (req.method === "GET" && rl) {
    const t = runnerLog(rl[1], rl[2])
    return t === null ? json({ error: "no runner log" }, 404) : new Response(t, { headers: { "content-type": "text/plain; charset=utf-8" } })
  }
  const bl = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/blocks\/([\w.-]+)$/)
  if (bl) {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const run = await findRun(bl[1], bl[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    const key = `${run.repo}.${run.id}`
    const b = readBlocks(key, runsDir(), 50).find((x) => x.id === bl[3])
    if (!b) return json({ error: "no such block, or it was ruled on already" }, 404)
    const body = await req.json().catch(() => ({})) as { action?: unknown; rule?: unknown; restart?: unknown }
    const action = String(body.action ?? "")
    if (!["once", "always", "deny"].includes(action)) return json({ error: "action is once, always or deny" }, 400)
    // The agent hears the ruling through its open question: an option-style answer, which the classifier reads as the
    // owner's own words naming the exact action.
    const rs = await allRuns()
    const qs = (await readOpenAsync(DIR)).filter((q) => q.dossier === run.id && questionRepo(q, rs) === run.repo && q.state === "open").sort((a, c) => c.ts.localeCompare(a.ts))
    const q = qs[0]
    const what = b.tool === "Bash" ? `this exact command: \`${b.target}\`` : `${b.tool} on \`${b.target}\``
    let rule = ""
    if (action === "always") {
      rule = typeof body.rule === "string" && body.rule.trim() ? body.rule.trim() : `${b.tool}(${b.target})`
      const bad = checkRule(rule)
      if (bad) return json({ error: bad }, 400)
      // The ruling is the owner's, standing for the repo: kept in ~/.agentic/rulings so every later session of the repo gets it.
      const kept = addRuling(run.repo, { rule, by: typeof (body as any).by === "string" && (body as any).by ? (body as any).by : "owner (dashboard)", question: q?.id ?? "", run: key, tool: b.tool, target: b.target })
      if (kept) return json({ error: kept }, 400)
      const f = join(run.main, ".claude", "settings.local.json")
      let cfg: any = {}
      try { cfg = JSON.parse(readFileSync(f, "utf8")) } catch { cfg = {} }
      cfg.permissions = cfg.permissions ?? {}
      const allow: string[] = Array.isArray(cfg.permissions.allow) ? cfg.permissions.allow : []
      if (!allow.includes(rule)) allow.push(rule)
      cfg.permissions.allow = allow
      mkdirSync(join(run.main, ".claude"), { recursive: true })
      writeFileSync(f, JSON.stringify(cfg, null, 2) + "\n")
      // A rule only reaches a new process: ask the runner to restart the stage when this ruling arrives (safe point).
      if (runnerActive(run.runner) && body.restart !== false) writeFileSync(join(runsDir(), `${key}.restart`), rule + "\n")
    }
    if (!q && action !== "always") return json({ error: "the agent has not asked about it yet; it asks when it cannot go on, or use Always allow" }, 409)
    const text = action === "deny"
      ? `Denied: do not run ${what}. Carry on without it, and say in the pull request what that leaves unverified.`
      : `Approved${action === "always" ? ", and saved as a standing rule for this repo (" + rule + ")" : ", once"}: you may run ${what}. The safety check blocked it as: ${b.reason || "no reason given"}. I accept that risk for this ${action === "always" ? "command and the ones the rule covers" : "one command"}.`
    if (q) appendOwner(DIR, q.id, { kind: "answer", text, option: "", via: "page" })
    logBlock({ ts: new Date().toISOString().replace(/\.\d+Z$/, "Z"), event: "block-ruling", run: key, tool: b.tool, target: b.target, tool_use_id: b.id, scope: action, rule: rule || undefined })
    appendFileSync(join(runsDir(), `${key}.jsonl`), JSON.stringify({ ts: new Date().toISOString().replace(/\.\d+Z$/, "Z"), kind: "update", auto: true, event: "block-ruling", tool_use_id: b.id, target: b.target, scope: action, rule, text: `block ruled: ${action}${rule ? " (" + rule + ")" : ""}` }) + "\n")
    emitChange("runs"); emitChange("questions")
    const restarting = action === "always" && runnerActive(run.runner) && body.restart !== false
    return json({ ok: true, output: (action === "always" ? `saved ${rule} to ${run.repo}'s .claude/settings.local.json; ${restarting ? (q ? "the stage restarts now with your answer, so the rule applies" : "the stage restarts with the rule once the agent asks and you answer") : "it applies from the next stage"}` : `sent to the agent`) + (q ? ` · answered ${q.id}` : " · no open question to answer") })
  }
  const rg = path.match(/^\/api\/rulings\/([\w.-]+)$/)
  if (rg && req.method === "GET") return json({ repo: rg[1], rules: readRulings(rg[1]) })
  if (rg && req.method === "DELETE") {
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const body = await req.json().catch(() => ({})) as { rule?: unknown }
    const rule = typeof body.rule === "string" ? body.rule : ""
    if (!rule || !removeRuling(rg[1], rule)) return json({ error: "no such ruling" }, 404)
    // The repo's own settings.local.json got the rule at the time it was saved: take it out there too.
    for (const r of await allRuns()) {
      if (r.repo !== rg[1]) continue
      const f = join(r.main, ".claude", "settings.local.json")
      try { const cfg = JSON.parse(readFileSync(f, "utf8")); if (Array.isArray(cfg.permissions?.allow)) { cfg.permissions.allow = cfg.permissions.allow.filter((x: string) => x !== rule); writeFileSync(f, JSON.stringify(cfg, null, 2) + "\n") } } catch { /* none */ }
      break
    }
    emitChange("runs")
    return json({ ok: true, output: `removed ${rule}; sessions started from now on no longer get it` })
  }
  const sm = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/summary$/)
  if (sm) {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const run = await findRun(sm[1], sm[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    if (!["done", "pr", "review"].includes(run.status)) return json({ error: "nothing is built yet" }, 409)
    if (runnerActive(run.runner)) return json({ error: "the run is still going; it writes the summary when it is done" }, 409)
    const key = `${run.repo}.${run.id}`
    if (summaryInflight.has(key)) return json({ error: "the summary is already being written" }, 409)
    summaryInflight.add(key)
    // A minute or two of model time: run it in the background, the page refreshes when the file lands.
    void runRunner(["summary", run.id, "--root", run.runner?.root || run.main], 15 * 60_000).finally(() => { summaryInflight.delete(key); emitChange("runs") })
    emitChange("runs")
    return json({ ok: true, output: "writing the product summary" })
  }
  // Priority: the dossier's runs skip the slot queue and the cap (scripts/run_dossier.py `priority`). Body {on: bool, reason?}.
  const pz = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/priority$/)
  if (pz) {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const run = await findRun(pz[1], pz[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    const body = await req.json().catch(() => ({})) as { on?: unknown; reason?: unknown }
    if (typeof body.on !== "boolean") return json({ error: "on must be true or false" }, 400)
    const reason = typeof body.reason === "string" ? body.reason.trim().slice(0, 300) : ""
    const r = await runRunner(["priority", run.id, "--root", run.main, ...(body.on ? ["--on", ...(reason ? ["--reason", reason] : [])] : ["--off"])])
    emitChange("runs")
    return json({ ok: r.ok, output: r.output }, r.ok ? 200 : 500)
  }
  const ch = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/chat$/)
  if (ch) {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const run = await findRun(ch[1], ch[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    // A live run gets the message through its runner (run_dossier.py chat queues it); a finished one resumes its session.
    const body = await req.json().catch(() => ({})) as { text?: unknown }
    const text = typeof body.text === "string" ? body.text.trim() : ""
    if (!text || text.length > 8000) return json({ error: "write a message (at most 8000 characters)" }, 400)
    const r = await runRunner(["chat", run.id, "--root", run.runner?.root || run.main, "--text", text])
    emitChange("runs")
    return json({ ok: r.ok, output: r.output }, r.ok ? 200 : 409)
  }
  // Merge: all of a dossier's open PRs into its stub as one GitHub stack (scripts/merge_dossier.py, no agent), then
  // the /after-merge cleanup. GET is the dry run the confirm button shows; POST starts it in the background.
  const mg = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/merge$/)
  if (mg && (req.method === "GET" || req.method === "POST")) {
    const origin = req.headers.get("origin")
    if (req.method === "POST" && origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const run = await findRun(mg[1], mg[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    const m = await mergeState(`${run.repo}.${run.id}`)
    const args = ["python3", mergeScript(), run.id, "--root", run.main]
    const body = req.method === "POST" ? await req.json().catch(() => ({})) as { cancel?: unknown } : {}
    // Cancel: leave the queue (refused for the dossier being merged now).
    if (req.method === "POST" && body.cancel === true) {
      const r = await shRun([...args, "--unqueue"], undefined, MERGE_CALL_MS)
      emitChange("runs")
      return json({ ok: r.code === 0, text: r.stdout.trim().replace(/^merge_dossier:\s*/, "") }, r.code === 0 ? 200 : 409)
    }
    if (req.method === "POST" && m && ["queued", "waiting", "resolving", "merging", "cleanup"].includes(m.state)) return json({ error: `already in the merge queue (${m.state})` }, 409)
    if (req.method === "GET") {
      const r = await shRun([...args, "--dry-run"], undefined, MERGE_CALL_MS)
      const line = (r.stdout || r.stderr).trim().split("\n").pop()?.replace(/^merge_dossier:\s*/, "") ?? ""
      return json({ ok: r.code === 0, text: line })
    }
    // Merge: join the repository's merge queue (first in, first out); its worker resolves conflicts through the
    // dossier's agent, merges by script and runs the cleanup, one dossier at a time.
    const r = await shRun([...args, "--enqueue"], undefined, MERGE_CALL_MS)
    emitChange("runs")
    return json({ ok: r.code === 0, text: (r.stdout || r.stderr).trim().replace(/^merge_dossier:\s*/, "") }, r.code === 0 ? 200 : 500)
  }
  // Non-code PRs into development or an open stub (plan/*, docs/*): the list with why each can or cannot merge, and "Merge all"
  // (scripts/merge_docs_prs.py, in the background; no agent merges). The list is cached a minute: it asks gh per PR.
  const dp = path.match(/^\/api\/repo\/([\w.-]+)\/doc-prs(\/merge)?$/)
  if (dp) {
    const repo = dp[1]
    const main = (await allRuns()).find((r) => r.repo === repo)?.main
    if (!main) return json({ error: "no such repo" }, 404)
    const stateFile = join(runsDir(), `${repo}.docmerge.json`)
    let st: any = {}
    try { st = JSON.parse(readFileSync(stateFile, "utf8")) } catch { /* never merged */ }
    const merging = !!st.pid && (() => { try { process.kill(Number(st.pid), 0); return true } catch { return false } })()
    let log = ""
    try { log = readFileSync(join(runsDir(), `${repo}.docmerge.log`), "utf8").trim().split("\n").slice(-12).join("\n") } catch { /* none */ }
    if (req.method === "POST" && dp[2]) {
      const origin = req.headers.get("origin")
      if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
      if (merging) return json({ error: "already merging" }, 409)
      const fd = openSync(join(runsDir(), `${repo}.docmerge.log`), "w")
      const proc = Bun.spawn(["python3", join(import.meta.dir, "..", "..", "scripts", "merge_docs_prs.py"), "merge", "--root", main], { stdout: fd, stderr: fd, stdin: "ignore" })
      writeFileSync(stateFile, JSON.stringify({ pid: proc.pid, started: new Date().toISOString() }))
      proc.exited.then(() => { emitChange("runs"); return refreshDocPrs(repo, main) }).then(() => { emitChange("runs"); emitChange("docprs") }, () => {})
      return json({ ok: true })
    }
    if (req.method !== "GET") return json({ error: "method not allowed" }, 405)
    // Served from memory, else from the disk copy of the last list (stale: true), and refreshed in the background: after
    // a restart the first call used to run the whole `gh` list (seconds per repo) in front of every other request.
    const fresh = url.searchParams.has("fresh")
    let c = docPrsCache.get(repo)
    if (!c) { const d = readViewCache<any>(`docprs-${repo}`); if (d) { c = { at: 0, v: d }; docPrsCache.set(repo, c) } }
    if (!c || fresh) { c = { at: Date.now(), v: await refreshDocPrs(repo, main) } }
    else if (Date.now() - c.at >= 60_000) void refreshDocPrs(repo, main).then(() => emitChange("docprs"), () => {})   // the page reloads the list when the refresh lands
    const prs = c.v
    return json({ ...prs, merging, log, stale: c.at === 0 })
  }
  // Drop / Reopen: the owner's own ruling on an open deferred item (leaving it open is dropping it), kept beside the run (withOwnerRulings).
  const lo = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/deferred-drop$/)
  if (lo && req.method === "POST") {
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const run = await findRun(lo[1], lo[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    const body = await req.json().catch(() => ({})) as { item?: unknown; drop?: unknown }
    const item = typeof body.item === "string" ? body.item : ""
    const it = run.deferred.items.find((i) => i.id === item)
    const drop = body.drop !== false
    if (!it || (drop ? it.state !== "open" : !(it.state === "deprecated" && it.ownerKept))) return json({ error: drop ? "only an open item can be dropped" : "only an item dropped on the dashboard can be reopened" }, 409)
    const f = ownerRulingsFile(`${run.repo}.${run.id}`)
    let o: Record<string, unknown> = {}
    try { o = JSON.parse(readFileSync(f, "utf8")) } catch { /* first ruling */ }
    o[item] = { drop, ts: new Date().toISOString() }
    writeFileSync(f, JSON.stringify(o, null, 1))
    appendFileSync(join(runsDir(), `${run.repo}.${run.id}.jsonl`), JSON.stringify({ ts: new Date().toISOString().replace(/\.\d+Z$/, "Z"), kind: "update", text: `${item} ${drop ? "dropped (left open = dropped)" : "reopened"} by the owner on the dashboard` }) + "\n")
    emitChange("runs")
    return json({ ok: true })
  }
  // Plan it: one item ruled to its own dossier gets a /plan run of its own (`<repo>.<ID>.plan-<D>`), beside any run of the source.
  const pi = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/plan-item$/)
  if (pi && req.method === "POST") {
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const run = await findRun(pi[1], pi[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    const body = await req.json().catch(() => ({})) as { item?: unknown }
    const item = typeof body.item === "string" ? body.item : ""
    const it = run.deferred.items.find((i) => i.id === item)
    if (!it || it.state !== "dossier" || it.dossier) return json({ error: "only an item ruled to its own dossier, not planned yet" }, 409)
    if (it.planning && ["running", "testing", "waiting", "paused", "queued"].includes(it.planning)) return json({ error: "it is being planned" }, 409)
    markPending(run.repo, run.id, `plan:${item}`); expireWatch()
    const r = await runRunner([run.id, "--root", run.main, "--command", "plan", "--items", item])
    if (!r.ok) failPending(run.repo, run.id, `plan:${item}`, r.output)
    emitChange("runs")
    return json({ ok: r.ok, output: r.output }, r.ok ? 200 : 409)
  }
  const rc = path.match(/^\/api\/runs\/([\w.-]+)\/([\w.-]+)\/(start|resume|stop|fix-deferred)$/)
  if (rc) {
    if (req.method !== "POST") return json({ error: "method not allowed" }, 405)
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    const [, repo, id, action] = rc
    const run = await findRun(repo, id)
    if (!run) return json({ error: "no such dossier" }, 404)
    const ctl = run.controls[action as "start" | "resume" | "stop" | "fix-deferred"]
    if (!ctl.show) return json({ error: `${action} is not available for this dossier` }, 409)
    if (!ctl.ok) return json({ error: ctl.reason }, 409)
    const root = action === "start" || action === "fix-deferred" ? run.main : (run.runner?.root || run.main)
    // "Fix selected": the D-ids the owner ticked, each an item still to tackle; none = every open item.
    let items: string[] = []
    if (action === "fix-deferred") {
      const body = await req.json().catch(() => ({})) as { items?: unknown }
      items = Array.isArray(body.items) ? [...new Set(body.items.filter((x): x is string => typeof x === "string"))] : []
      const ok = new Set(run.deferred.items.filter((i) => i.state === "open").map((i) => i.id))
      const bad = items.filter((i) => !ok.has(i))
      if (bad.length) return json({ error: `not an item to fix: ${bad.join(", ")}` }, 400)
      // "Fix all deferred" means every open item except the ones the owner dropped (already not open): name them explicitly,
      // so the run never sweeps a dropped item in. (Ticking one by hand still fixes it.)
      if (!items.length) {
        items = run.deferred.items.filter((i) => i.state === "open").map((i) => i.id)
        if (!items.length) return json({ error: "nothing to fix: no open item is left" }, 409)
      }
    }
    const key = `${repo}.${id}`
    if (inflightControl.has(key)) return json({ error: "another control is running for this dossier" }, 409)
    inflightControl.add(key)
    try {
      // Start runs the dossier's next flow (plan or work-on); Resume runs the flow that stopped, with its items.
      const flow = action === "start" ? [`--command`, ctl.command || "work-on"]
        : action === "resume" ? ["--command", ctl.command || "work-on", ...(run.runner?.items ? ["--items", run.runner.items] : [])] : []
      const target = runTarget(repo, id, run.runKey, action)
      // The marker goes down before the spawn: from here the button is hidden for every tab until the run shows up.
      if (action !== "stop") { markPending(repo, id, action); expireWatch() }
      const r = await runRunner(action === "stop" ? ["stop", target.stop, "--root", root] : action === "fix-deferred" ? [id, "--root", root, "--command", "fix-deferred", ...(items.length ? ["--items", items.join(",")] : [])] : [target.dossier, "--root", root, ...flow])
      if (!r.ok && action !== "stop") failPending(repo, id, action, r.output)
      if (r.ok) { refreshAfterControl(repo); void getStubsA() }
      emitChange("runs")
      return json({ ok: r.ok, output: r.output }, r.ok ? 200 : 500)
    } finally { inflightControl.delete(key) }
  }
  const dr = path.match(/^\/deferred\/([\w.-]+)\/([\w.-]+)$/)
  if (req.method === "GET" && dr) {
    try { return new Response(dossierPage(`${dr[2]} — deferred issues`, dr[1], readFileSync(join(runsDir(), `${dr[1]}.${dr[2]}.deferred.md`), "utf8")), { headers: { "content-type": "text/html; charset=utf-8" } }) }
    catch { return json({ error: "no deferred report for this dossier" }, 404) }
  }
  const ds = path.match(/^\/dossier\/([\w.-]+)\/([\w.-]+)$/)
  if (req.method === "GET" && ds) {
    const run = (await getRunsA(true)).runs.find((r) => r.repo === ds[1] && r.id === ds[2])
    if (!run) return json({ error: "no such dossier" }, 404)
    try { return new Response(dossierPage(run.id, run.repo, await readDossierAsync(run.file)), { headers: { "content-type": "text/html; charset=utf-8" } }) } catch { return json({ error: "dossier unreadable" }, 404) }
  }
  if (req.method === "GET" && path === "/api/questions") {
    const all = url.searchParams.get("state") === "open" ? await readOpenAsync(DIR) : await readAllAsync(DIR)
    return json(all)
  }
  const m = path.match(/^\/api\/questions\/([\w.-]+)(\/messages)?$/)
  if (!m) return json({ error: "not found" }, 404)
  const q = readQuestion(DIR, m[1])
  if (!q) return json({ error: "no such question" }, 404)
  if (req.method === "GET" && !m[2]) return json(q)
  if (req.method === "POST" && m[2]) {
    const origin = req.headers.get("origin")
    if (origin && origin !== `http://${host}`) return json({ error: "bad origin" }, 403)
    let b: any
    try {
      b = await req.json()
    } catch {
      return json({ error: "body must be JSON" }, 400)
    }
    const kind = b?.kind
    if (kind !== "followup" && kind !== "answer") return json({ error: "kind must be followup or answer" }, 400)
    let option = typeof b.option === "string" ? b.option : ""
    if (option && !q.options.some((o) => o.key === option)) return json({ error: "unknown option" }, 400)
    if (kind === "followup" && option) return json({ error: "a follow-up has no option" }, 400)
    let text = typeof b.text === "string" ? b.text.trim() : ""
    if (!text && option) text = q.options.find((o) => o.key === option)!.label
    if (!text) return json({ error: "text is required" }, 400)
    // VR-04: a follow-up may be about one diagram element; the answer of a visual review is marked `review`.
    let anchor: { diagram: string; element: string; graph_hash?: string } | undefined
    if (b.anchor !== undefined) {
      const a = b.anchor
      const ok = a && typeof a === "object" && (["L0", "L2", "decision"].includes(a.diagram) || archStemOf(a.diagram) !== null || previewStemOf(a.diagram) !== null) && typeof a.element === "string" && a.element.length > 0 && a.element.length <= 200 && (a.graph_hash === undefined || (typeof a.graph_hash === "string" && a.graph_hash.length <= 64))
      if (!ok || kind !== "followup") return json({ error: "anchor must be {diagram: L0|L2|decision|seqpreview:<stem>|arch:<stem>, element, graph_hash?} on a follow-up" }, 400)
      anchor = { diagram: a.diagram, element: a.element, ...(a.graph_hash ? { graph_hash: a.graph_hash } : {}) }
    }
    // A visual-review answer is only accepted on the dossier's visual-review question, and its option and text are rebuilt
    // here from review.json, so the client cannot send an answer the verdicts do not support.
    // The question card's own Approved button on the visual-review question is the one-click approval: every element
    // is marked OK in review.json first (Phase 9 promotes only what review.json approves), so it is never a bare "A".
    const vrKeys = kind === "answer" && b.review !== true && isReviewQuestion(q) && q.dossier ? reviewOptions(q.options) : null
    const approveAllNow = !!vrKeys && option === vrKeys.A
    const review = (kind === "answer" && b.review === true) || approveAllNow
    if (approveAllNow) {
      const runs = (await allRuns(true)).filter((r) => r.id === q.dossier)
      const f = await vrFind(q.dossier, questionRepo(q, runs) ?? "")
      if (!f.ok) return json({ error: f.error }, f.status)
      try {
        const st = approveAll(vrDir(f.root, f.dossier), f.dossier)
        const a = buildAnswer(st, f.dossier)
        if (a.option !== "A") return json({ error: "the review does not read as approved: " + st.summary.text }, 409)
        text = a.text
      } catch (e) {
        if (e instanceof ReviewError) return json({ error: e.message }, e.status)
        throw e
      }
    } else if (review) {
      const keys = reviewOptions(q.options)
      if (!keys || !isReviewQuestion(q) || !q.dossier) return json({ error: "not a visual-review question" }, 400)
      const runs = (await allRuns(true)).filter((r) => r.id === q.dossier)
      const f = await vrFind(q.dossier, questionRepo(q, runs) ?? "")
      if (!f.ok) return json({ error: f.error }, f.status)
      const st = reviewState(vrDir(f.root, f.dossier), f.dossier)
      if (st.summary.checked === 0) return json({ error: "no verdicts yet" }, 409)
      const a = buildAnswer(st, f.dossier)
      option = keys[a.option]
      text = a.text
    }
    try {
      const after = appendOwner(DIR, q.id, { kind, text, option, via: "page", anchor, review })
      void scan()
      return json(after, 201)
    } catch (e) {
      if (e instanceof AnsweredError) return json({ error: "already answered" }, 409)
      return json({ error: (e as Error).message }, 500)
    }
  }
  return json({ error: "method not allowed" }, 405)
}

/**
 * Live /plan runs of a deferred item whose dossier is not written yet (`<repo>.<src>.plan-<D-n>.runner.json` with no
 * dossier carrying its key): Running now shows them, linked to the source dossier, until the new dossier takes over.
 */
/** What a waiting /plan run waits for, as the dossier runs carry it: a blocker-PR or CI wait is not a wait for the owner. */
function planWait(rn: { state: string; waitingFor?: string; mergePrs?: number[] }): { waitingFor?: string; mergePrs?: number[] } {
  return rn.state === "waiting" && rn.waitingFor ? { waitingFor: rn.waitingFor, ...(rn.mergePrs?.length ? { mergePrs: rn.mergePrs } : {}) } : {}
}
async function planRuns(runs: Run[]): Promise<{ key: string; repo: string; src: string; item: string; claimed?: string; batch: string; title: string; state: string; started: string; account?: string; stage: string; last: string; lastTs: string; waitingFor?: string; mergePrs?: number[] }[]> {
  const taken = new Set(runs.map((r) => r.runKey).filter(Boolean))
  let names: string[] = []
  try { names = (await readdir(runsDir())).filter((n) => /\.(plan-D-\d+|seed-[a-z0-9-]+)\.runner\.json$/.test(n)) } catch { return [] }
  const out = []
  for (const n of names) {
    const key = n.replace(/\.runner\.json$/, "")
    if (taken.has(key)) continue
    // A free-form /plan (`run_dossier.py --seed`): no source dossier; the title is the brief's first line.
    const sm = key.match(/^(.+)\.(seed-[a-z0-9-]+)$/)
    if (sm) {
      const rn = await readRunnerAsync(key)
      if (!rn || !runnerActive(rn)) continue
      const brief = await readText(join(runsDir(), `${key}.seed.md`))
      const first = brief === null ? "" : (brief.split("\n").find((l) => l.trim()) ?? "").replace(/^#+\s*/, "").slice(0, 140)
      const ups = await readUpdatesAsync(key, runsDir(), 50)
      const note = ups.find((u) => !u.auto && u.kind === "update") ?? ups[0]
      // Once /plan numbered the dossier, the row names it: "W-219 (seed: single-migration-owner)".
      const claims = await planningRunsAsync(sm[1], runsDir())
      const claimed = Object.keys(claims).filter((id) => claims[id].key === key).sort()[0]
      out.push({ key, repo: sm[1], src: "", item: sm[2], ...(claimed ? { claimed } : {}), batch: brief === null ? "" : briefBatch(brief), title: first || sm[2], state: rn.state, ...planWait(rn), started: rn.started, account: rn.account, stage: rn.stage, last: note?.text ?? "", lastTs: note?.ts ?? "" })
      continue
    }
    const m = key.match(/^(.+)\.([A-Z][A-Z0-9]*-\d+)\.plan-(D-\d+)$/)
    if (!m) continue
    const rn = await readRunnerAsync(key)
    if (!rn || !runnerActive(rn)) continue
    const src = runs.find((r) => r.repo === m[1] && r.id === m[2])
    const it = src?.deferred.items.find((i) => i.id === m[3])
    const ups = await readUpdatesAsync(key, runsDir(), 50)
    const note = ups.find((u) => !u.auto && u.kind === "update") ?? ups[0]
    out.push({ key, repo: m[1], src: m[2], item: m[3], batch: "", title: it?.title || `${m[2]} ${m[3]}`, state: rn.state, ...planWait(rn), started: rn.started, account: rn.account, stage: rn.stage, last: note?.text ?? "", lastTs: note?.ts ?? "" })
  }
  return out
}

/** The Merge button's state, `<key>.merge.json` from scripts/merge_dossier.py; a "merging" whose process is gone is failed. */
async function mergeState(key: string, listed?: Set<string>): Promise<{ state: string; prs: number[]; base: string; error: string; ts: string; position?: number; note?: string } | null> {
  const alive = (pid: unknown) => { try { process.kill(Number(pid), 0); return true } catch { return false } }
  // `listed`: the runs dir's names, read once for the whole page, so a run with no merge file costs no open at all.
  if (listed && !listed.has(`${key}.merge.json`)) return null
  try {
    const text = await readText(join(runsDir(), `${key}.merge.json`))
    if (text === null) return null
    const j = JSON.parse(text)
    if (["waiting", "resolving", "merging", "cleanup"].includes(j.state) && j.pid && !alive(j.pid)) return { ...j, state: "failed", error: "the merge queue stopped before this dossier was done; press Merge again" }
    if (j.state === "queued") {
      const repo = key.replace(/\.[A-Z][A-Z0-9]*-\d+$/, "")
      let q: any = {}
      try { q = JSON.parse((await readText(join(runsDir(), `${repo}.merge-queue.json`))) ?? "") } catch { /* none */ }
      if (!(q.worker && alive(q.worker))) return { ...j, state: "failed", error: "the merge queue stopped; press Merge again" }
    }
    return j
  } catch { return null }
}
const docPrsCache = new Map<string, { at: number; v: any }>()
const docPrsInflight = new Map<string, Promise<any>>()
const MERGE_CALL_MS = 120_000
/** `merge_docs_prs.py list` for a repo (async, one in flight per repo), cached in memory and on disk. */
function refreshDocPrs(repo: string, main: string): Promise<any> {
  let p = docPrsInflight.get(repo)
  if (p) return p
  p = (async () => {
    const r = await shRun(["python3", join(import.meta.dir, "..", "..", "scripts", "merge_docs_prs.py"), "list", "--root", main], undefined, MERGE_CALL_MS)
    let prs: any
    try { prs = JSON.parse(r.stdout); writeViewCache(`docprs-${repo}`, prs) } catch { prs = { error: (r.stderr || "list failed").slice(0, 300) } }
    docPrsCache.set(repo, { at: Date.now(), v: prs })
    return prs
  })().finally(() => docPrsInflight.delete(repo))
  docPrsInflight.set(repo, p)
  return p
}
const mergeScript = (): string => process.env.ASD_MERGE_BIN || join(import.meta.dir, "..", "..", "scripts", "merge_dossier.py")

/**
 * The merge detector: every 2 minutes, the PRs merged into each open stub (GitHub). A dossier's PR that merged since
 * the last look starts `/after-merge` for that dossier on the runner (sonnet), once; a dossier whose runner is live
 * waits for the next poll. The first look only records what is already merged. `ASD_MERGE_DETECTOR=0` turns it off.
 */
let mergeInflight = false
let kickAutoWork: () => void = () => {}   // set in main: one automatic-work look now (Rule B)
async function checkMerges(): Promise<void> {
  if (mergeInflight || !mergeDetectorEnabled() || process.env.ASD_RUNS_NO_GH === "1") return
  mergeInflight = true
  try {
    const st = await getStubsA(true)
    const runs = (await getRunsA(true)).runs
    for (const rr of st.repos) {
      const bw = branchedWork(rr.main)   // delivery.flows.branched_work: every merged PR is a trigger, whatever its base
      // The draft rule (scripts/pr_draft_state.py), decided here and not by an agent: a done dossier's PR into a short-lived
      // branch is ready (stacked layers too); a stub's PR into the long-lived target is a draft while its tree holds a draft
      // or its card a dossier still to build, and until /stub's receipt passed on its head. Main checkouts only; ASD_DRAFT_RULE=0 turns it off.
      if (process.env.ASD_DRAFT_RULE !== "0") {
        try {
          if (statSync(join(rr.main, ".git")).isDirectory()) {
            const o = await sh(["python3", join(import.meta.dir, "..", "..", "scripts", "pr_draft_state.py"), "--root", rr.main, "--apply"], rr.main, 120_000)
            const moved = o.split("\n").filter((ln) => ln.startsWith("#"))
            for (const ln of moved) log(`draft rule: ${rr.repo} ${ln}`)
            if (moved.length) emitChange("stubs")
          }
        } catch { /* the next tick tries again */ }
      }
      if (!rr.open.length && !bw) continue
      // Only a main checkout: a scan that took a worktree for a repo (its `.git` is a file) must not baseline or start runs.
      try { if (!statSync(join(rr.main, ".git")).isDirectory()) continue } catch { continue }
      const found: MergedPr[] = []
      let ok = true
      for (const base of bw ? [""] : rr.open) {
        const out = await sh([...GIT_HOST, "pr", "list", ...(base ? ["--base", base] : []), "--state", "merged", "--limit", "50", "--json", "number,headRefName,mergedAt,baseRefName"], rr.main, 15_000)
        let l: any[] | null = null
        try { l = JSON.parse(out) } catch { /* gh failed */ }
        if (!Array.isArray(l)) { ok = false; break }
        for (const x of l) found.push({ number: Number(x.number), headRefName: String(x.headRefName ?? ""), mergedAt: String(x.mergedAt ?? ""), base: base || String(x.baseRefName ?? "") })
      }
      if (!ok) continue   // a failed gh call never counts as "nothing merged": the baseline would miss it
      if (bw) {
        // Rule B: a merged PR restacks the PRs that were stacked on it (merge, never rebase), wakes the waiting runners and gives auto work a look now.
        const m = freshMerges(readMergedPrs(rr.repo), found)
        for (const p of m.fresh) {
          const o = await sh(["python3", mergeScript(), "--root", rr.main, "--restack", p.headRefName, "--into", p.base], rr.main, 120_000)
          log(`merge detector: ${rr.repo} PR ${p.number} (${p.headRefName}) merged into ${p.base} — restack: ${o.trim().split("\n").pop() || "nothing stacked on it"}`)
        }
        writeMergedPrs(rr.repo, m.seen)
        if (m.fresh.length) { forgetPrBlockers(); try { touchMergeWake(rr.repo) } catch { /* a wait polls on its own interval */ } kickAutoWork(); emitChange("runs") }
      }
      const mine = runs.filter((r) => r.repo === rr.repo)
      const dossiers = mine.map((r) => ({ id: r.id, pr: r.pr ? String(r.pr.number) : undefined }))
      const busy = (id: string) => runnerActive(mine.find((r) => r.id === id)?.runner ?? null)
      const now = new Date().toISOString()
      const next = nextMerges(readMergeSeen(rr.repo), found, dossiers, busy, now)
      writeMergeSeen(rr.repo, next.seen)
      for (const s of next.start) {
        const r = await runRunner([s.id, "--root", rr.main, "--command", "after-merge", "--items", s.prs.join(","), "--model", "sonnet"])
        log(`merge detector: ${rr.repo} ${s.id} PR ${s.prs.join(",")} merged — after-merge ${r.ok ? "started" : "not started: " + r.output}`)
        if (!r.ok) { const seen = readMergeSeen(rr.repo) ?? {}; for (const n of s.prs) if (seen[String(n)]) seen[String(n)].state = "pending"; writeMergeSeen(rr.repo, seen) }
      }
      if (next.start.length) emitChange("runs")
    }
  } catch (e) {
    log(`merge detector: ${(e as Error).message}`)
  } finally { mergeInflight = false }
}

async function main(): Promise<void> {
  stampConsole()
  // The 30 s run and stub rescans read hundreds of files synchronously; on their own thread a slow disk delays a view, never a request.
  if (process.env.ASD_SCAN_INLINE !== "1") enableScanWorker()
  const requested = process.env.ASD_QUESTIONS_PORT
  // The first stubs and runs scan runs git and gh per repo and can pass Bun's 10 s idle default.
  const server = Bun.serve({ hostname: "127.0.0.1", port: requested !== undefined && requested !== "" ? Number(requested) : 7317, idleTimeout: 120, fetch: handle })
  PORT = server.port ?? 7317
  console.log(`listening http://127.0.0.1:${PORT}`)

  if (owner && process.env.ASD_QUESTIONS_NO_SLACK !== "1") {
    botToken = await keychainAsync("asd-slack-bot")
    const appToken = await keychainAsync("asd-slack-app")
    if (botToken && appToken) {
      if (!socketStarted) {
        socketStarted = true
        void runSocket(appToken, { onAction: onSlackAction, lookup: (c, t) => idForThread(DIR, c, t), ownerUser: owner, dmAgent: DM_AGENT, log })
      }
      log("slack enabled")
    } else {
      botToken = ""
      log("slack disabled: bot or app token missing in the keychain")
    }
  } else {
    log("slack disabled: no ASD_SLACK_USER (or ASD_QUESTIONS_NO_SLACK=1)")
  }

  startLagWatch(log)
  // Start rebuilding the views at once (the disk copy serves meanwhile), not at the first page load.
  void getRunsA(); void getStubsA()
  await scan()
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    watch(DIR, () => {
      emitChange("questions")
      clearTimeout(timer)
      timer = setTimeout(() => void scan(), 150)
    })
  } catch (e) {
    log(`fs.watch unavailable, rescan only: ${(e as Error).message}`)
  }
  try {
    mkdirSync(runsDir(), { recursive: true })
    let rt: ReturnType<typeof setTimeout> | undefined
    watch(runsDir(), (_e, name) => { if (runsWatchIgnored(String(name ?? ""))) return; emitChange("runs"); if (/\.(integrate|land|runner)\.json$/.test(String(name ?? "")) && /\.(stub|release)-/.test(String(name ?? ""))) emitChange("stubs"); clearTimeout(rt); rt = setTimeout(() => void scanRunThreads(), 300) })
  } catch (e) {
    log(`runs dir not watched: ${(e as Error).message}`)
  }
  try {
    mkdirSync(usageDir(), { recursive: true })
    watch(usageDir(), () => emitChange("runs"))
  } catch { /* the 10 s rescan still picks the readings up */ }
  // Keep the Mac awake while a run is live (caffeinate -s -i), on the same rescan; released on exit.
  const ad = awakeDeps()
  void checkAwakeAsync(ad)
  setInterval(() => { void scan(); void scanRunThreads(); void checkAwakeAsync(ad) }, 10_000)
  for (const sig of ["SIGTERM", "SIGINT"] as const) process.on(sig, () => { releaseAwake(); process.exit(0) })
  process.on("exit", releaseAwake)
  setTimeout(() => void checkMerges(), 20_000)
  setInterval(() => void checkMerges(), 120_000)
  // A merge queue outlives its worker (a logout, a reboot, a crash): pick it up again where it was.
  // A run killed rather than stopped (its record says working, its process is gone) goes on from its checkpoints too.
  const reviveQueues = () => { try {
    Bun.spawn(["python3", mergeScript(), "--revive"], { stdout: "ignore", stderr: "ignore", stdin: "ignore" }).unref()
    Bun.spawn(["python3", runnerScript(), "revive"], { stdout: "ignore", stderr: "ignore", stdin: "ignore" }).unref()
  } catch { /* the next tick tries again */ }
    void autoWorkTick() }
  // Automatic work: the facts go to the script, which decides (no agent) and takes at most one step per repository. Off unless a repository is switched on.
  const autoWorkTick = async () => { try {
    const runs = (await getRunsA(true)).runs
    const stubs = (await getStubsA(true)).repos.map((r) => ({ ...r, stubs: r.stubs.map((s) => {
      const key = `${r.repo}.${s.branch.replace(/\//g, "-")}`
      return { ...s, canIntegrate: canIntegrate(s.state, readIntegrate(key), readRunner(key)) }
    }) }))
    for (const r of stubs) for (const x of r.stubs) if (x.state === "merged" && markMerged(`${r.repo}.${x.branch.replace(/\//g, "-")}`)) emitChange("stubs")
    const rootOf = new Map(runs.map((r) => [r.repo, r.main ?? r.root] as const))
    const onFacts = new Set((await Promise.all([...new Set(runs.map((r) => r.repo))].map(async (r) => ((await factsOnAsync(r, undefined, undefined, rootOf.get(r))) ? r : null)))).filter((r): r is string => r !== null))
    tickAutoWork(buildFacts(runs, stubs, (r) => onFacts.has(r)))
  } catch { /* the next tick tries again */ } }
  kickAutoWork = () => void autoWorkTick()
  setTimeout(reviveQueues, 5_000)
  setInterval(reviveQueues, 120_000)
  // The disk watch: reclaim unused build output before the disk fills, and say so once when it drops below the floor.
  if (process.env.ASD_DISK_WATCH !== "0") {
    const dd = diskDeps((t, b) => notify(t, "disk", b), () => emitChange("runs"))
    setTimeout(() => void checkDisk(dd), 3_000)
    setInterval(() => void checkDisk(dd), Number(process.env.ASD_DISK_EVERY_MS) || 300_000)
    setTimeout(() => void checkDirtyMains(() => emitChange("runs")), 5_000)
    setInterval(() => void checkDirtyMains(() => emitChange("runs")), Number(process.env.ASD_DIRTY_MAIN_EVERY_MS) || 120_000)
    // The sweep: each repo's own reclaim hook (a VM's build directories, its disk trim) on a timer, whatever the
    // host's free space, so a VM disk cannot fill while the Mac still has room.
    if (process.env.ASD_DISK_SWEEP !== "0") {
      setTimeout(() => void sweepDisk(dd), 60_000)
      setInterval(() => void sweepDisk(dd), Number(process.env.ASD_DISK_SWEEP_EVERY_MS) || 3_600_000)
    }
  }
}

if (import.meta.main) await main()
