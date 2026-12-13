// A dossier's batch, the one rule the dashboard shares between the stub list and the runs: scripts/branches.py
// (`dossier_batch`) owns it; this is its bun side. Its own module so runs.ts and stubs.ts can both import it.
import { defaults as profileDefaults, loadProfile, type ProfileResult } from "../profile.ts"

// loadProfile asks repo_profile.py where the profile is on every call when the repository has none (a process spawn).
// The runs and the stubs read it once per dossier on every scan, so the answer is kept a few seconds per repository.
const TTL_MS = 5_000
const seen = new Map<string, { at: number; r: ProfileResult }>()
function profileOf(main: string): ProfileResult {
  const key = main + "\0" + (process.env.ASD_PROFILE ?? "") + "\0" + (process.env.ASD_PROFILES_DIR ?? "")
  const hit = seen.get(key); const now = Date.now()
  if (hit && now - hit.at < TTL_MS) return hit.r
  const r = loadProfile(main); seen.set(key, { at: now, r }); return r
}

/** The batch branch prefix (`stub/` without a profile) and the branch a batch merges into (`development`), from the
 * repository profile (`delivery.stub.branch`, `delivery.stub.target`). A profile that does not load reads as the defaults
 * here; the session start and the commands report the error. */
export function batchBranches(main: string): { prefix: string; target: string; pattern: string; unbatched: "shared" | "own" } {
  const r = profileOf(main)
  const s = ("profile" in r ? r.profile : profileDefaults()).delivery.stub
  return { prefix: s.branch.split("<")[0], target: s.target, pattern: s.branch, unbatched: s.unbatched === "own" ? "own" : "shared" }
}
/**
 * A dossier's batch name: its `batch:` front matter (trailing comment dropped), else with `delivery.stub.unbatched: own` the slug of
 * its file name (`W-001-some-slug.md` is `some-slug`), else "". The rule of scripts/branches.py (`dossier_batch`).
 */
export function dossierBatch(batch: string | undefined, file: string, unbatched: "shared" | "own"): string {
  const named = batch?.replace(/\s+#.*$/, "").trim().replace(/^['"]|['"]$/g, "")
  if (named && named !== "null") return /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(named) ? named : ""
  if (unbatched !== "own") return ""
  const m = file.split("/").pop()!.replace(/\.md$/, "").match(/^[A-Za-z]+-\d+-(.+)$/)
  return m ? m[1].toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") : ""
}
/** `features.deferred` in the repository's profile: false turns the deferred report off, and the dashboard shows no
 * deferred items, counts or "Fix deferred" for that repository. True without a profile or when it does not load. */
export function deferredOn(main: string): boolean {
  const r = profileOf(main)
  return !("profile" in r) || r.profile.features?.deferred !== false
}
