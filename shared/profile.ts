// The repository profile, for the bun side (hooks, the MCP servers, the dashboard).
// One source of truth: scripts/repo_profile.py owns the lookup, the defaults, the merge and the
// validation; this module runs it and caches the answer per root and per profile-file mtime, so a
// hook and a script never disagree about a switch. Spec: references/formats/repo-profile.md.
import { existsSync, readFileSync, statSync } from "node:fs"
import { dirname, join, resolve } from "node:path"

export type Profile = {
  version: number
  languages: "auto" | string[]
  branches: { base: string; release: string | null }
  contract_docs: "persistent" | "strip_before_push"
  features: Record<string, boolean>
  adr: { format: "asd" | "envoy-bin-adr"; dir: string }
  product_model: { path: string }
  tracker: { kind: "jira" | "linear" | "none"; via: "api" | "mcp"; require_issue: boolean; team: string | null; token_file: string | null }
  nav: { structural: boolean; contract: "everywhere" | "surface" | "off"; enforce: "redirect" | "surface" | "off"; subagents: "off" | "trial" | "on" }
  delivery: {
    flows: { stub?: boolean; kanban?: boolean; branched_work?: boolean } | null
    stub: { branch: string; target: string; verify: string; unbatched: "shared" | "own" }
    kanban: { target: string; verify: string }
    merge_method: "merge" | "squash" | "rebase"
    tests_pr: "stacked" | "inline"
  }
  worktree: { create: string | null; create_package: string | null; remove: string | null }
  commits: { subject: "key-prefix" | "conventional" }
  guardrails: { blocked_commands: string[] }
  proofs: {
    stack: { up: string | null; url: string | null; down: string | null; ready_timeout: number; register: string | null; seed_source: string | null; allowed_dumps: string[]; reset: string | null }
    login: string | null
    integration_tests: string | null
    gui: { paths: string[]; viewports: { name: string; width: number; height: number }[]; playwright_from: string }
    data_check: "block" | "warn"
    waived_page_errors: { match: string; reason: string }[]
    attach: string
    vrt: { local_check: string | null; ci_check: string | null; comment_marker: string | null }
  }
  standards: Record<string, string[]>
  packs: { enable: string[]; disable: string[]; override: Record<string, string[]> }
  glossary: string | null
  repo_skills: "load" | "off"
  mcp_servers_off: string[]
  command_runs: "session" | "runner"
  knowledge: string | null
  closeout_review: { command: string | null }
  plan: { max_test_ratio: number; split_lines: number | null }
  tests: { round_scope: "affected" | "full"; full_suite: "once" | "every_round"; flake_loop: "off" | "final_head" }
  review: {
    frame_reviewers: string[]
    depth: "standard" | "deep"
    shard_lines: number
    shard_files: number
    function_lines: number
    judged: { family: string; reason: string }[]
  }
  auto_work: { mode: "full" | "handoff"; plan_blocked: boolean; followups: "auto" | "approve" }
}

export type ProfileResult = { profile: Profile; path: string | null } | { error: string; path: string | null }

const pluginRoot = () => process.env.CLAUDE_PLUGIN_ROOT ?? resolve(import.meta.dir, "..")
const script = () => join(pluginRoot(), "scripts", "repo_profile.py")

let defaultsCache: Profile | undefined
export function defaults(): Profile {
  defaultsCache ??= JSON.parse(readFileSync(join(pluginRoot(), "config", "profile-defaults.json"), "utf8")) as Profile
  return defaultsCache
}

function run(args: string[]): { out: string; err: string; code: number } {
  const p = Bun.spawnSync(["python3", script(), ...args], { stdout: "pipe", stderr: "pipe", env: process.env })
  return { out: p.stdout.toString(), err: p.stderr.toString().trim(), code: p.exitCode ?? 1 }
}

const mtime = (p: string | null) => {
  if (!p) return 0
  try {
    return statSync(p).mtimeMs
  } catch {
    return -1
  }
}

const cache = new Map<string, { path: string | null; mtime: number; result: ProfileResult }>()

/** The file in force for `root` (or null for the defaults). */
export function profilePath(root: string): string | null {
  const r = run(["where", "--root", root])
  const p = r.out.trim()
  return r.code === 0 && p && p !== "defaults" ? p : null
}

/** The effective profile of `root`. Never throws: a bad file comes back as `{ error }`. */
export function loadProfile(root: string): ProfileResult {
  const key = resolve(root) + "\0" + (process.env.ASD_PROFILE ?? "") + "\0" + (process.env.ASD_PROFILES_DIR ?? "")   // a test or a one-off run that names another profile is not served the cached one
  const hit = cache.get(key)
  if (hit && mtime(hit.path) === hit.mtime && (hit.path === null ? profilePath(root) === null : existsSync(hit.path))) return hit.result
  const path = profilePath(root)
  let result: ProfileResult
  if (!path) result = { profile: defaults(), path: null }
  else {
    const r = run(["show", "--root", root])
    if (r.code !== 0) result = { error: r.err.replace(/^profile error: /, "") || "the profile does not load", path }
    else {
      try {
        result = { profile: JSON.parse(r.out) as Profile, path }
      } catch {
        result = { error: "repo_profile.py printed no JSON", path }
      }
    }
  }
  cache.set(key, { path, mtime: mtime(path), result })
  return result
}

/** The block a session reads at its start; empty when the repository has no profile file. */
export function profileSummary(root: string): { text: string; error?: string } {
  const r = run(["summary", "--root", root])
  if (r.code !== 0) return { text: "", error: r.err.replace(/^profile error: /, "") || "the profile does not load" }
  return { text: r.out }
}

/** A feature switch, with the defaults when the profile does not load (the caller reports the error). */
export function feature(root: string, name: string): boolean {
  const r = loadProfile(root)
  return "profile" in r ? r.profile.features[name] === true : defaults().features[name] === true
}

/** Whether `file` (and `symbol` in it) is on the contract surface of the dossier its checkout builds:
 *  scripts/contract_surface.py, which also says how the dossier is found. False when the script fails. */
export function onContractSurface(file: string, symbol?: string): boolean {
  const args = [join(pluginRoot(), "scripts", "contract_surface.py"), "on", "--path", file, ...(symbol ? ["--symbol", symbol] : [])]
  const p = Bun.spawnSync(["python3", ...args], { stdout: "pipe", stderr: "pipe", env: process.env })
  if (p.exitCode !== 0) return false
  try {
    return JSON.parse(p.stdout.toString()).on === true
  } catch {
    return false
  }
}

export const _dirname = dirname
