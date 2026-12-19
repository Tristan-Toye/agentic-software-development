import { createHash } from "node:crypto"
import { mkdirSync, readdirSync, statSync, unlinkSync, writeFileSync } from "node:fs"
import { extname, isAbsolute, join, resolve } from "node:path"
import { dataDir, log } from "./common"
import type { Config } from "../config"
import { loadProfile } from "../profile"
import { SOURCE_EXT, STAGING_RE, enforced, readGuard, readWindowReason, type NavPolicy } from "../read-guard"

// The sub-agent navigation trial. A read-only sub-agent in the config's `nav_subagents` gets the orchestrator's
// refusals for source code (a whole Read, a windowed Read, a content Grep), each with the exact navigation call, in
// the half of its spawns whose arm is `nav` (profile key `nav.subagents: trial`) or in all of them (`on`). The same
// refused call sent again passes, once, so no capability is removed. scripts/nav_trial_report.py judges the trial.

export type NavSubagents = "off" | "trial" | "on"
export type TrialCall = { session: string; agentId: string; agentType: string | undefined; tool: string; toolInput: Record<string, any>; cwd: string }

const PREFIX = "agentic-software-development:"
const RETRY = "Repeat the identical call to run it anyway."

/** The arm of a spawn: a pure function of its agent id, so the report computes it again. */
export const arm = (agentId: string): "nav" | "plain" =>
  parseInt(createHash("sha256").update(agentId, "utf8").digest("hex").slice(0, 8), 16) % 2 === 0 ? "nav" : "plain"

/** The bare agent type when it is one of the trial's, else undefined. */
export function trialAgent(agentType: string | undefined, cfg: Config): string | undefined {
  const bare = agentType?.startsWith(PREFIX) ? agentType.slice(PREFIX.length) : undefined
  return bare !== undefined && cfg.nav_subagents.includes(bare) ? bare : undefined
}

/** `nav.subagents` of the repository profile; a profile that does not load is `off`. */
export function profileMode(cwd: string): NavSubagents {
  const r = loadProfile(cwd)
  return "profile" in r ? (r.profile.nav.subagents ?? "off") : "off"
}

const sorted = (v: unknown): unknown =>
  Array.isArray(v) ? v.map(sorted) : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1)).map(([k, x]) => [k, sorted(x)])) : v
const hash = (s: string) => createHash("sha256").update(s).digest("hex").slice(0, 24)
const safe = (s: string) => s.replace(/[^\w.-]/g, "_")

// State: one empty marker file per refused call, in a folder of its own per session and agent under dataDir(). A
// marker is created when the call is refused and removed when its repeat passes. Several reviewers of a session run
// at once, and one agent may send several calls in one message, so nothing is read, changed and written back: every
// call touches only its own file (create, or unlink, which succeeds for one caller). Windowed Reads that passed
// (only counted when `nav_read_windows` is above 0) are marker files too, one unique name each. Like the session
// state files, the folders are never cleaned up: a marker is a few bytes and is removed by the repeat that uses it.
const folder = (c: TrialCall) => join(dataDir(), "nav-trial", safe(c.session), safe(c.agentId))

function windowsPassed(dir: string, file: string): number {
  try {
    const prefix = `w-${hash(file)}-`
    return readdirSync(dir).filter((f) => f.startsWith(prefix)).length
  } catch {
    return 0
  }
}

/** The rule and the reason of a call the trial would refuse (before arm, mode and escape), or undefined. */
type Hit = { rule: "whole" | "window" | "grep"; reason: string | undefined; identity: string; window?: string }

function candidate(c: TrialCall, cfg: Config, nav: () => NavPolicy, pipelineRoot: string, dir: string): Hit | undefined {
  const ti = c.toolInput
  if (c.tool === "Read") {
    const file = String(ti.file_path ?? "")
    const abs = isAbsolute(file) ? resolve(file) : resolve(c.cwd, file)
    if (!file || STAGING_RE.test(abs) || !SOURCE_EXT.has(extname(abs).toLowerCase())) return undefined
    if (!enforced(abs, c.cwd, cfg, nav, cfg.nav_small_bytes)) return undefined
    const offset = typeof ti.offset === "number" ? ti.offset : undefined
    const limit = typeof ti.limit === "number" ? ti.limit : undefined
    const identity = `Read ${abs} ${offset ?? ""} ${limit ?? ""}`
    if (limit === undefined && (offset === undefined || offset <= 1)) {
      const why = readGuard({ kind: "read", path: abs }, c.cwd, cfg, pipelineRoot, undefined, nav)
      return why ? { rule: "whole", reason: `${why} ${RETRY}`, identity } : undefined
    }
    const prior = cfg.nav_read_windows > 0 ? windowsPassed(dir, abs) : 0
    // no reason: a window under nav_read_windows passes, and counts toward the next one
    return { rule: "window", reason: readWindowReason(abs, offset, limit, prior, cfg, nav, c.cwd), identity, window: abs }
  }
  if (c.tool === "Grep") {
    const target = typeof ti.path === "string" && ti.path ? ti.path : "."
    const abs = isAbsolute(target) ? resolve(target) : resolve(c.cwd, target)
    if (STAGING_RE.test(abs + "/")) return undefined
    try {
      if (statSync(abs).isFile() && !SOURCE_EXT.has(extname(abs).toLowerCase())) return undefined
    } catch {
      return undefined
    }
    const str = (k: string) => (typeof ti[k] === "string" ? (ti[k] as string) : undefined)
    const why = readGuard({ kind: "grep", path: str("path"), outputMode: str("output_mode"), glob: str("glob"), type: str("type") }, c.cwd, cfg, pipelineRoot, undefined, nav)
    // the trial agents hold no Bash: drop the guard's pointer to a Bash grep
    return why ? { rule: "grep", reason: `${why.replace(/ A Bash `grep.*$/, "")} ${RETRY}`, identity: `Grep ${JSON.stringify(sorted(ti))}` } : undefined
  }
  return undefined
}

function writeMarker(dir: string, name: string) {
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, name), "")
}

/** The refusal reason of a sub-agent's Read or Grep under the trial, or undefined to pass. The caller has checked
 *  that the session is a pipeline session. Logs `refused` and `escaped`; fails open. */
export function navTrial(c: TrialCall, cfg: Config, nav: () => NavPolicy, mode: () => NavSubagents, pipelineRoot: string): string | undefined {
  try {
    const agent = trialAgent(c.agentType, cfg)
    if (!agent || (c.tool !== "Read" && c.tool !== "Grep")) return undefined
    const dir = folder(c)
    const hit = candidate(c, cfg, nav, pipelineRoot, dir)
    if (!hit) return undefined
    const m = mode()
    if (m === "off" || (m === "trial" && arm(c.agentId) !== "nav")) return undefined
    if (!hit.reason) {
      if (hit.window && cfg.nav_read_windows > 0) writeMarker(dir, `w-${hash(hit.window)}-${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2)}`)
      return undefined
    }
    const marker = join(dir, `r-${hash(hit.identity)}`)
    try {
      unlinkSync(marker)
      log("escaped", c.session, `nav-trial ${agent} ${c.agentId} ${c.tool} ${hit.rule}`)
      return undefined
    } catch {
      // no marker, or another call took this escape: refuse
    }
    writeMarker(dir, `r-${hash(hit.identity)}`)
    log("refused", c.session, `nav-trial ${agent} ${c.agentId} ${c.tool} ${hit.rule}: ${hit.reason}`)
    return hit.reason
  } catch {
    return undefined
  }
}
