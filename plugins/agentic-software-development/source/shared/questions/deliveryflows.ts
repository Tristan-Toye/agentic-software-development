// Delivery flows, per repository: two switches, `stub` and `kanban` (spec: references/owner-questions.md, "Delivery flows").
// The Python side reads the same file; a missing repo or key is stub on, kanban off, and both off reads as stub on.
// The repository profile wins: a profile that sets `delivery.flows` (references/formats/repo-profile.md) decides for its
// repository, the view says `source: "profile"`, and a toggle is refused. `delivery.flows: null` keeps this file.
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { dirname, join } from "node:path"
import { readJsonAsync } from "./asyncio.ts"
import { loadProfile } from "../profile.ts"

export type Flows = { stub: boolean; kanban: boolean }
export type FlowSource = "profile" | "file"
export type FlowView = { repo: string; source: FlowSource; error?: string } & Flows
export type RepoRef = string | { repo: string; root?: string }

/** The profile's flows for the repository at `root`: null when the profile leaves them to the file (or there is no root);
 * `{ error }` when the profile does not load, so the dashboard shows the error instead of a switch that would be ignored. */
export function profileFlows(root?: string): Flows | { error: string } | null {
  if (!root) return null
  const r = loadProfile(root)
  if ("error" in r) return { error: r.error }
  const f = r.profile.delivery.flows
  return f ? { stub: f.stub === true, kanban: f.kanban === true } : null
}

/** `delivery.flows.branched_work: true` in the repository's profile (scripts/branches.py `branched_work`): the branched-work flow.
 * False without a root, without `delivery.flows`, or when the profile does not load. */
export function branchedWork(main?: string): boolean {
  if (!main) return false
  const r = loadProfile(main)
  return !("error" in r) && r.profile.delivery.flows?.branched_work === true
}

const refOf = (x: RepoRef): { repo: string; root?: string } => (typeof x === "string" ? { repo: x } : x)
export const FLOWS = ["stub", "kanban"] as const

export const flowsFile = (): string => process.env.ASD_DELIVERY_FLOWS || join(homedir(), ".agentic", "delivery-flows.json")

function readAll(file: string): Record<string, any> | null {
  if (!existsSync(file)) return {}
  try { const j = JSON.parse(readFileSync(file, "utf8")); return j && typeof j === "object" && !Array.isArray(j) ? j : null } catch { return null }
}

/** The effective switches of a repository: stub unless set to false, kanban only when set to true, never both off. */
export function flowsOf(repo: string, file = flowsFile()): Flows {
  const e = readAll(file)?.[repo]
  const kanban = e?.kanban === true
  return { stub: e?.stub !== false || !kanban, kanban }
}

/** `flowsOf` with the file read off the main thread (cached by mtime): unreadable or not an object reads as the defaults. */
export async function flowsOfAsync(repo: string, file = flowsFile()): Promise<Flows> {
  const j = await readJsonAsync(file)
  const e = j && typeof j === "object" && !Array.isArray(j) ? j[repo] : undefined
  const kanban = e?.kanban === true
  return { stub: e?.stub !== false || !kanban, kanban }
}

function viewOf(repo: string, root: string | undefined, fromFile: () => Flows): FlowView {
  const p = profileFlows(root)
  if (p && "error" in p) return { repo, source: "profile", error: p.error, ...fromFile() }
  return p ? { repo, source: "profile", ...p } : { repo, source: "file", ...fromFile() }
}

export const flowViewsAsync = async (repos: RepoRef[], file = flowsFile()): Promise<FlowView[]> =>
  Promise.all(repos.map(refOf).map(async ({ repo, root }) => { const f = await flowsOfAsync(repo, file); return viewOf(repo, root, () => f) }))

export const flowViews = (repos: RepoRef[], file = flowsFile()): FlowView[] => repos.map(refOf).map(({ repo, root }) => viewOf(repo, root, () => flowsOf(repo, file)))

/** The effective flows of a repository: its profile's when set, else the file's. */
export function flowsFor(repo: string, root?: string, file = flowsFile()): Flows {
  const p = profileFlows(root)
  return p && !("error" in p) ? p : flowsOf(repo, file)
}

/** Turn one flow of one repository on or off. Writes only that repository's entry, atomically; refuses turning both off or touching an unreadable file. */
export function setFlow(repo: string, flow: string, on: boolean, file = flowsFile(), root?: string): { ok: boolean; error?: string; flows?: Flows } {
  if (!(FLOWS as readonly string[]).includes(flow)) return { ok: false, error: "the flow is stub or kanban" }
  const p = profileFlows(root)
  if (p) return { ok: false, error: "error" in p ? `the repository profile does not load: ${p.error}` : "set by the repository profile (delivery.flows); change it there" }
  const all = readAll(file)
  if (!all) return { ok: false, error: `${file} is not valid JSON; fix or remove it first` }
  const next: Flows = { ...flowsOf(repo, file), [flow]: on }
  if (!next.stub && !next.kanban) return { ok: false, error: "at least one flow must stay on: turn the other one on first" }
  all[repo] = { ...(all[repo] && typeof all[repo] === "object" ? all[repo] : {}), ...next }
  mkdirSync(dirname(file), { recursive: true })
  const tmp = `${file}.${process.pid}.tmp`
  writeFileSync(tmp, JSON.stringify(all, null, 1))
  renameSync(tmp, file)
  return { ok: true, flows: next }
}
