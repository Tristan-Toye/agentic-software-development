// Run controls: eligibility (pure) and the runner command. Contract: references/owner-questions.md (Dashboard), references/runner.md.
import { join } from "node:path"
import type { RunnerState } from "./runstore.ts"

export type Ctl = { show: boolean; ok: boolean; reason: string; command?: string }
export type Controls = { start: Ctl; resume: Ctl; stop: Ctl; "fix-deferred": Ctl }

/** The dossier and the stop target of a run. A dossier a /plan run of a deferred item minted (W-155 from W-145 D-1) still
 *  runs under its source: Resume plans W-145 D-1 again, never "W-155 D-1", and Stop names the whole key. A quick-fix run
 *  that /plan's gate started (`<ID>.quick-fix`, `<ID>.quick-fix-D-n`) resumes as `<ID>` with --command quick-fix. */
export function runTarget(repo: string, id: string, runKey?: string, action?: string): { dossier: string; stop: string } {
  if (action === "start") return { dossier: id, stop: id }   // Start builds this dossier; only Resume and Stop act on the run that minted it
  const k = runKey?.startsWith(repo + ".") ? runKey.slice(repo.length + 1) : ""
  const m = k.match(/^(.+)\.(?:plan-D-\d+|quick-fix(?:-D-\d+)?)$/)
  return m ? { dossier: m[1], stop: k } : { dossier: id, stop: id }
}

/** Dossier ids, tracker ticket keys and `PR-<n>` (a pull request of the dossier's own repository) named in a `blocked_by` front-matter value such as `[W-1, ENG-783, PR-4165]`. */
export function blockedByOf(v: string | undefined): string[] {
  return [...new Set((v ?? "").match(/\b[A-Z][A-Z0-9]*-\d+\b/g) ?? [])]
}
/** A `blocked_by` entry that is a tracker ticket key (`ENG-783`) becomes the id of the dossier whose `ticket:` (or `jira:`) it is; `idOfTicket` knows that. A key no dossier carries stays a key, which no status calls `done`, so it keeps blocking. */
export function resolveTicketBlockers(blockedBy: string[], idOfTicket: (key: string) => string | undefined): string[] {
  return [...new Set(blockedBy.map((b) => idOfTicket(b) ?? b))]
}
/** A `blocked_by` entry `PR-<n>`: a pull request of the repository. It looks like a ticket key and is read first, so no dossier carries it. */
export const isPrBlocker = (b: string): boolean => /^PR-\d+$/i.test(b)
/** The status a PR blocker counts as, from `gh pr view --json state`: `done` when merged, or open under branched-work (a stack candidate, like a done dossier: stub_target.py decides the base); `open` when open without it; `closed` when closed unmerged (never done); undefined when gh could not say, which keeps blocking. */
export function prBlockerStatus(pr: { state?: string } | null | undefined, branched: boolean): string | undefined {
  const s = String(pr?.state ?? "").toUpperCase()
  return s === "MERGED" ? "done" : s === "OPEN" ? (branched ? "done" : "open") : s === "CLOSED" ? "closed" : undefined
}
const active = (r: RunnerState | null): boolean => r?.state === "running" || r?.state === "testing" || r?.state === "waiting" || r?.state === "paused" || r?.state === "queued"

/** Which of Start, Resume and Stop a dossier offers. `statusOf` gives the status of a blocker id, if known. */
export function controlsFor(d: { status: string; blockedBy: string[]; runner: RunnerState | null; deferredOpen?: number; planning?: { key: string; state: string } | null }, statusOf: (id: string) => string | undefined): Controls {
  const open = d.blockedBy.filter((id) => statusOf(id) !== "done")
  const stopped = d.runner?.state === "stopped" || d.runner?.state === "failed"
  // Start runs the dossier's next flow: a planned dossier is planned (/plan), a ready one built (/work-on).
  const startable = d.status === "ready" || d.status === "planned"
  const next = d.status === "planned" ? "plan" : "work-on"
  // A stopped run of another flow (a /work-on sent back to /plan, the dossier planned again) is not this flow's to resume:
  // Start offers the next flow, and Resume stays hidden.
  const stale = stopped && startable && (d.runner?.command || "work-on") !== next
  // A seed or plan-from-deferred run that claimed this id is still writing the dossier: it reads planned, but its /plan is live.
  const planned = !!d.planning
  const start: Ctl = { show: !planned && startable && !active(d.runner) && (!stopped || stale), ok: d.status === "planned" || open.length === 0, reason: d.status === "ready" && open.length ? `blocked by ${open.map((id) => (isPrBlocker(id) && statusOf(id) === "closed" ? `${id} (closed, not merged)` : id)).join(", ")}` : "", command: next }
  // Resume picks up the flow that stopped, whichever it was.
  const resume: Ctl = { show: !planned && d.status !== "done" && d.status !== "dropped" && stopped && !stale, ok: !!d.runner?.root, reason: d.runner?.root ? "" : "no root recorded in the runner state", command: d.runner?.command || "work-on" }
  const stop: Ctl = { show: active(d.runner), ok: true, reason: "" }
  /* Fix all deferred: a finished build (pr or done) with open ledger items and no live runner. */
  const fix: Ctl = { show: (d.status === "pr" || d.status === "done") && (d.deferredOpen ?? 0) > 0 && !active(d.runner), ok: true, reason: "" }
  return { start, resume, stop, "fix-deferred": fix }
}

/** The runner script: `ASD_RUNNER_BIN` overrides it (tests). The plugin root is two levels above this file. */
export const runnerScript = (): string => process.env.ASD_RUNNER_BIN || join(import.meta.dir, "..", "..", "scripts", "run_dossier.py")

/** Run `python3 <runner> <args>`; the one-line outcome is the first line of stdout, else the last line of stderr. */
export async function runRunner(args: string[], timeoutMs = 30_000): Promise<{ ok: boolean; output: string }> {
  try {
    const p = Bun.spawn(["python3", runnerScript(), ...args], { stdout: "pipe", stderr: "pipe", stdin: "ignore" })
    const t = setTimeout(() => p.kill(), timeoutMs)
    const [out, err, code] = await Promise.all([new Response(p.stdout).text(), new Response(p.stderr).text(), p.exited])
    clearTimeout(t)
    const lines = (s: string) => s.split("\n").map((l) => l.trim()).filter(Boolean)
    const line = (code === 0 ? lines(out)[0] ?? lines(err).pop() : lines(err).pop() ?? lines(out)[0]) ?? (code === 0 ? "ok" : `exit ${code}`)
    return { ok: code === 0, output: line.slice(0, 300) }
  } catch (e) {
    return { ok: false, output: (e as Error).message.slice(0, 300) }
  }
}
