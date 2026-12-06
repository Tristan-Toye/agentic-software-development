// Run: bun --no-install shared/test/profile.test.ts
// The bun reader of the repository profile, and the SessionStart hook that hands it to a session.
// The Python side (scripts/repo_profile.py --selftest) owns the rules; this checks that bun reads them the same way.
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

const root = join(import.meta.dir, "..", "..")
const tmp = mkdtempSync(join(tmpdir(), "profile-"))
const profiles = join(tmp, "profiles")
mkdirSync(profiles)
process.env.ASD_PROFILES_DIR = profiles
delete process.env.ASD_PROFILE
delete process.env.CLAUDE_PLUGIN_ROOT
const fails: string[] = []
const check = (name: string, ok: boolean) => ok || fails.push(name)

const repo = join(tmp, "repo")
mkdirSync(repo)
Bun.spawnSync(["git", "init", "-q", repo])

const { defaults, feature, loadProfile, profileSummary } = await import("../profile")

let r = loadProfile(repo)
check("no file: defaults", "profile" in r && r.path === null && JSON.stringify(r.profile) === JSON.stringify(defaults()))
check("no file: empty summary", profileSummary(repo).text === "")

writeFileSync(join(profiles, "repo.json"), JSON.stringify({ features: { visual_review: false }, tracker: { kind: "linear" } }))
r = loadProfile(repo)
check("machine profile read", "profile" in r && r.profile.tracker.kind === "linear" && r.profile.features.adr === true)
check("feature()", feature(repo, "visual_review") === false && feature(repo, "adr") === true)
check("summary names the difference", profileSummary(repo).text.includes("`features.visual_review`"))

await Bun.sleep(20)
writeFileSync(join(profiles, "repo.json"), JSON.stringify({ features: { adr: "no" } }))
r = loadProfile(repo)
check("a changed file is re-read and a bad one is an error", "error" in r && r.error.includes("features.adr"))
check("feature() falls back to the defaults on an error", feature(repo, "adr") === true)

function hook(stdin: object) {
  const p = Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "profile-context.ts")], {
    stdin: new TextEncoder().encode(JSON.stringify(stdin)),
    env: { ...process.env, XDG_DATA_HOME: tmp, HOME: tmp, CLAUDE_PROJECT_DIR: "" },
    stdout: "pipe",
    stderr: "pipe",
  })
  return { out: p.stdout.toString().trim(), code: p.exitCode }
}

let h = hook({ session_id: "s", cwd: repo, source: "startup" })
check("hook: a bad profile is said loudly", h.code === 0 && h.out.includes("DOES NOT LOAD"))
writeFileSync(join(profiles, "repo.json"), JSON.stringify({ contract_docs: "strip_before_push" }))
h = hook({ session_id: "s", cwd: repo, source: "startup" })
check("hook: profile block in additionalContext", h.code === 0 && JSON.parse(h.out).hookSpecificOutput.additionalContext.includes("`contract_docs`"))
check("hook: silent for a sub-agent", hook({ session_id: "s", cwd: repo, agent_id: "a1" }).out === "")
const plain = join(tmp, "plain")
mkdirSync(plain)
Bun.spawnSync(["git", "init", "-q", plain])
check("hook: silent without a profile", hook({ session_id: "s", cwd: plain }).out === "")

for (const f of fails) console.log(`FAIL  ${f}`)
console.log(fails.length ? `profile: ${fails.length} failure(s)` : "profile: ok")
process.exit(fails.length ? 1 : 0)
