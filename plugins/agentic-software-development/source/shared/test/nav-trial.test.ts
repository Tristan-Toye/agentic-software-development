// Run: bun --no-install shared/test/nav-trial.test.ts
// The sub-agent navigation trial (shared/claude/nav-trial.ts): the arm, the rules, what always passes, the escape, the
// log lines, and the hook run as a process. The log and the state go to a temporary XDG_DATA_HOME.
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

const root = join(import.meta.dir, "..", "..")
const tmp = mkdtempSync(join(tmpdir(), "nav-trial-"))
process.env.XDG_DATA_HOME = tmp
process.env.HOME = tmp
delete process.env.CLAUDE_PROJECT_DIR
delete process.env.CLAUDE_PLUGIN_ROOT
const fails: string[] = []
const check = (name: string, ok: boolean) => ok || fails.push(name)

const { arm, navTrial, trialAgent } = await import("../claude/nav-trial")
const { DEFAULTS } = await import("../config")
const { DEFAULT_NAV } = await import("../read-guard")

const nav = () => ({ ...DEFAULT_NAV, typescript: true })
const REVIEWER = "agentic-software-development:reviewer"
const PLAIN_ID = "a0000000000000001"
const NAV_ID = "a0000000000000003"
const NAV_ID_2 = "a0000000000000004"

check("arm: a0000000000000001 is plain", arm("a0000000000000001") === "plain")
check("arm: a0000000000000003 is nav", arm("a0000000000000003") === "nav")
check("arm: a0000000000000004 is nav", arm("a0000000000000004") === "nav")
check("arm: agent-with-ü is plain", arm("agent-with-ü") === "plain")
check("config: the default list", DEFAULTS.nav_subagents.join() === "reviewer,code-scout")
check("trialAgent: the prefix is stripped", trialAgent(REVIEWER, DEFAULTS) === "reviewer" && trialAgent("agentic-software-development:code-scout", DEFAULTS) === "code-scout")
check("trialAgent: other types and other plugins pass", trialAgent("agentic-software-development:implementer", DEFAULTS) === undefined && trialAgent("other:reviewer", DEFAULTS) === undefined && trialAgent("reviewer", DEFAULTS) === undefined)

// ---- fixtures -----------------------------------------------------------------------
const repo = join(tmp, "repo")
mkdirSync(join(repo, ".agent-staging"), { recursive: true })
const big = join(repo, "big.ts")
writeFileSync(big, "export function a() { return 1 }\n".repeat(300))
const small = join(repo, "small.ts")
writeFileSync(small, "export const a = 1\n")
const doc = join(repo, "notes.md")
writeFileSync(doc, "# notes\n".repeat(900))
const staged = join(repo, ".agent-staging", "big.ts")
writeFileSync(staged, "export function a() { return 1 }\n".repeat(300))

type Over = { agentId?: string; agentType?: string | undefined; tool?: string; toolInput?: Record<string, any>; session?: string }
const run = (over: Over, mode: "off" | "trial" | "on", cfg = DEFAULTS) =>
  navTrial(
    { session: over.session ?? "s1", agentId: over.agentId ?? NAV_ID, agentType: "agentType" in over ? over.agentType : REVIEWER, tool: over.tool ?? "Read", toolInput: over.toolInput ?? { file_path: big }, cwd: repo },
    cfg,
    nav,
    () => mode,
    root,
  )
// A fresh session id for each case, so that no escape of an earlier case is left over.
let n = 0
const fresh = (): Over => ({ session: `case-${++n}` })

// ---- the rules: refused in arm nav under trial, passes in plain, refused in both under on, passes under off -----
const rules: { name: string; over: Over; names: string[] }[] = [
  { name: "whole", over: { toolInput: { file_path: big } }, names: ["code_outline", "code_item"] },
  { name: "window", over: { toolInput: { file_path: big, offset: 5, limit: 10 } }, names: ["code_item", "@5-14"] },
  { name: "grep", over: { tool: "Grep", toolInput: { pattern: "return", path: big, output_mode: "content" } }, names: ["code_grep"] },
  { name: "grep on a directory", over: { tool: "Grep", toolInput: { pattern: "return", path: repo, output_mode: "content" } }, names: ["code_grep"] },
]
for (const r of rules) {
  const s = fresh().session
  const reason = run({ ...r.over, session: s, agentId: NAV_ID }, "trial")
  check(`${r.name}: refused in arm nav under trial, naming the call`, reason !== undefined && r.names.every((x) => reason.includes(x)))
  check(`${r.name}: the reason ends with the retry sentence`, reason !== undefined && /repeat the identical (call|read)/i.test(reason.slice(-60)))
  check(`${r.name}: the reason does not send to a Bash grep`, reason !== undefined && !reason.includes("Bash"))
  check(`${r.name}: passes in arm plain under trial`, run({ ...r.over, session: fresh().session, agentId: PLAIN_ID }, "trial") === undefined)
  check(`${r.name}: refused in both arms under on`, run({ ...r.over, session: fresh().session, agentId: PLAIN_ID }, "on") !== undefined && run({ ...r.over, session: fresh().session, agentId: NAV_ID }, "on") !== undefined)
  check(`${r.name}: passes under off`, run({ ...r.over, session: fresh().session, agentId: NAV_ID }, "off") === undefined)
}
check("the code-scout is in the trial too", run({ ...fresh(), agentType: "agentic-software-development:code-scout" }, "on") !== undefined)
check("a whole read with offset 1 is whole", run({ ...fresh(), toolInput: { file_path: big, offset: 1 } }, "on")?.includes("code_outline") === true)

// ---- what always passes -------------------------------------------------------------
const passes = (name: string, over: Over, cfg = DEFAULTS) => check(`passes: ${name}`, run({ ...fresh(), ...over }, "on", cfg) === undefined)
passes("a Markdown file whole", { toolInput: { file_path: doc } })
passes("a Markdown file window", { toolInput: { file_path: doc, offset: 5, limit: 10 } })
passes("a small code file", { toolInput: { file_path: small } })
passes("a small code file, a window", { toolInput: { file_path: small, offset: 2, limit: 1 } })
passes("a path under .agent-staging/", { toolInput: { file_path: staged } })
passes("a Grep under .agent-staging/", { tool: "Grep", toolInput: { pattern: "a", path: join(repo, ".agent-staging"), output_mode: "content" } })
passes("a Grep of a Markdown file", { tool: "Grep", toolInput: { pattern: "notes", path: doc, output_mode: "content" } })
passes("a Grep that lists files", { tool: "Grep", toolInput: { pattern: "return", path: repo, output_mode: "files_with_matches" } })
passes("a Grep with the default output mode", { tool: "Grep", toolInput: { pattern: "return", path: repo } })
passes("an agent type that is not in the list", { agentType: "agentic-software-development:implementer" })
passes("an agent of another plugin", { agentType: "other-plugin:reviewer" })
passes("a tool that is not Read or Grep", { tool: "Edit" })
passes("a type that the config does not list", { agentType: REVIEWER }, { ...DEFAULTS, nav_subagents: ["code-scout"] })
passes("a file that does not exist", { toolInput: { file_path: join(repo, "gone.ts") } })

// ---- the escape ---------------------------------------------------------------------
const logFile = join(tmp, "agentic-software-development", "claude", "claude-hooks.log")
const logLines = () => {
  try {
    return readFileSync(logFile, "utf8").trim().split("\n")
  } catch {
    return []
  }
}
{
  const s = fresh().session
  const whole = { session: s, toolInput: { file_path: big } }
  const win = { session: s, toolInput: { file_path: big, offset: 3, limit: 4 } }
  check("escape: the first call is refused", run(whole, "on") !== undefined)
  check("escape: the identical call passes", run(whole, "on") === undefined)
  check("escape: a third identical call is refused again", run(whole, "on") !== undefined)
  check("escape: two refused calls, their repeats in the other order, both pass", run(win, "on") !== undefined && run(whole, "on") === undefined && run(whole, "on") !== undefined)
  check("escape: the window repeat passes and the whole repeat passes", run(win, "on") === undefined && run(whole, "on") === undefined)
  const s2 = fresh().session
  const a = { session: s2, toolInput: { file_path: big, offset: 1, limit: 5 } }
  const b = { session: s2, toolInput: { file_path: big, offset: 9, limit: 5 } }
  check("escape: two different calls refused, repeats in the same order pass", run(a, "on") !== undefined && run(b, "on") !== undefined && run(a, "on") === undefined && run(b, "on") === undefined)
  const s3 = fresh().session
  const mine = { session: s3, agentId: NAV_ID, toolInput: { file_path: big } }
  check("escape: the identical call of another agent does not use this agent's escape", run(mine, "on") !== undefined && run({ ...mine, agentId: NAV_ID_2 }, "on") !== undefined && run(mine, "on") === undefined && run({ ...mine, agentId: NAV_ID_2 }, "on") === undefined)
  const g1 = { session: fresh().session, tool: "Grep", toolInput: { pattern: "x", path: repo, output_mode: "content" } }
  const reordered = { ...g1, toolInput: { output_mode: "content", path: repo, pattern: "x" } }
  check("escape: a Grep with the same input in another key order is the same call", run(g1, "on") !== undefined && run(reordered, "on") === undefined)
  check("escape: a Grep with another pattern is another call", run(g1, "on") !== undefined && run({ ...g1, toolInput: { ...g1.toolInput, pattern: "y" } }, "on") !== undefined)
}
{
  // a window under nav_read_windows passes and counts: the 2nd is refused
  const cfg = { ...DEFAULTS, nav_read_windows: 2 }
  const s = fresh().session
  const w = (offset: number) => run({ session: s, toolInput: { file_path: big, offset, limit: 5 } }, "on", cfg)
  check("nav_read_windows 2: two windows pass, the third is refused", w(1) === undefined && w(10) === undefined && w(20) !== undefined)
  check("nav_read_windows 2: another file starts at zero", run({ session: s, toolInput: { file_path: join(repo, "other.ts"), offset: 1, limit: 5 } }, "on", cfg) === undefined)
}

// ---- the log lines ------------------------------------------------------------------
{
  const before = logLines().length
  const s = "log-case"
  const call = { session: s, agentId: NAV_ID, toolInput: { file_path: big } }
  const reason = run(call, "trial")
  run(call, "trial")
  run({ session: s, agentId: PLAIN_ID, toolInput: { file_path: big } }, "trial")
  run({ session: s, agentId: NAV_ID, toolInput: { file_path: small } }, "trial")
  const added = logLines().slice(before)
  check("log: one refused and one escaped line, nothing for a pass or arm plain", added.length === 2)
  check("log: the refused line", added[0]?.replace(/^\S+ /, "") === `refused ${s} nav-trial reviewer ${NAV_ID} Read whole: ${reason}`.replace(/\s+/g, " "))
  check("log: the escaped line", added[1]?.replace(/^\S+ /, "") === `escaped ${s} nav-trial reviewer ${NAV_ID} Read whole`)
  run({ session: s, agentId: NAV_ID, tool: "Grep", toolInput: { pattern: "a", path: big, output_mode: "content" } }, "trial")
  run({ session: s, agentId: NAV_ID, toolInput: { file_path: big, offset: 2, limit: 3 } }, "trial")
  const rules = logLines().slice(before + 2).map((l) => /nav-trial reviewer \S+ (\w+) (\w+):/.exec(l)?.slice(1).join(" "))
  check("log: tool and rule names", rules.join(",") === "Grep grep,Read window")
}

// ---- the hook as a process ----------------------------------------------------------
const pf = join(tmp, "profile.json")
const hook = (over: object, profile: object, extra: Record<string, string> = { ASD_RUN_KEY: "run-1" }) => {
  writeFileSync(pf, JSON.stringify(profile))
  const env: Record<string, string | undefined> = { ...process.env, XDG_DATA_HOME: tmp, HOME: tmp, ASD_PROFILE: pf, ...extra }
  const p = Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "pre-tool-use.ts")], {
    stdin: new TextEncoder().encode(JSON.stringify({ hook_event_name: "PreToolUse", session_id: "proc-session", transcript_path: join(tmp, "none.jsonl"), cwd: repo, tool_name: "Read", tool_input: { file_path: big }, agent_id: NAV_ID, agent_type: REVIEWER, ...over })),
    env,
    stdout: "pipe",
    stderr: "pipe",
  })
  return { out: p.stdout.toString().trim(), code: p.exitCode }
}
const reasonOf = (out: string): string => (out ? JSON.parse(out).hookSpecificOutput?.permissionDecisionReason ?? "" : "")
const ts = { languages: ["typescript"] }
const on = { ...ts, nav: { subagents: "on" } }
{
  const first = hook({}, on)
  check("process: a whole Read of a big file is denied with context-guard", first.code === 0 && JSON.parse(first.out).hookSpecificOutput.permissionDecision === "deny" && reasonOf(first.out).startsWith("context-guard: ") && reasonOf(first.out).includes("code_outline"))
  check("process: the repeat passes", hook({}, on).out === "")
  check("process: the third call is refused again", hook({}, on).out !== "")
  check("process: arm plain under trial passes", hook({ agent_id: PLAIN_ID }, { ...ts, nav: { subagents: "trial" } }).out === "")
  check("process: arm nav under trial is denied", hook({ agent_id: NAV_ID_2 }, { ...ts, nav: { subagents: "trial" } }).out !== "")
  check("process: nav.subagents off by default passes", hook({ agent_id: "a-default" }, ts).out === "")
  check("process: nav.enforce off passes whatever the mode", hook({ agent_id: "a-enf" }, { ...ts, nav: { enforce: "off", subagents: "on" } }).out === "")
  check("process: a bad profile passes", hook({ agent_id: "a-bad" }, { ...ts, nav: { subagents: "half" } }).out === "")
  check("process: a session that is not a pipeline session passes", hook({ agent_id: "a-nopipe", session_id: "plain-session" }, on, {}).out === "")
  check("process: an agent of another plugin passes", hook({ agent_id: "a-other", agent_type: "other:reviewer" }, on).out === "")
  check("process: a Grep with content output is denied with code_grep", reasonOf(hook({ agent_id: "a-grep", tool_name: "Grep", tool_input: { pattern: "a", path: repo, output_mode: "content" } }, on).out).includes("code_grep"))
  // a content Grep of a directory with glob "*.md" is refused as well: the guard's rule has no exception for it
  check("process: a content Grep of a directory with glob *.md is denied", reasonOf(hook({ agent_id: "a-glob", tool_name: "Grep", tool_input: { pattern: "a", path: repo, glob: "*.md", output_mode: "content" } }, on).out).includes("code_grep"))
  check("process: the test authors' boundary is unchanged", hook({ agent_id: "a-ut", agent_type: "agentic-software-development:unit-test-author", tool_input: { file_path: join(repo, "src", "impl.ts") } }, on).out.includes("blind read"))
  // the Bash rewrite for a sub-agent stays as it was: a window of a big file is served, never denied
  const bash = hook({ agent_id: "a-bash", tool_name: "Bash", tool_input: { command: `sed -n 1,9p ${big}` } }, on)
  check("process: the Bash rewrite of a sub-agent is unchanged", bash.out.includes("updatedInput") && !bash.out.includes("deny"))
  const lines = logLines().filter((l) => l.includes("proc-session"))
  check("process: the log has the refused and escaped lines", lines.some((l) => l.includes(`escaped proc-session nav-trial reviewer ${NAV_ID} Read whole`)) && lines.some((l) => l.includes(`refused proc-session nav-trial reviewer ${NAV_ID} Read whole: `)))
}

console.log(fails.length ? "FAIL " + fails.join(" | ") : "PASS (all cases)")
process.exit(fails.length ? 1 : 0)
