// Run: bun --no-install shared/test/claude-hooks.test.ts
// Each Claude Code hook is run as Claude Code runs it: a process fed hook JSON on stdin,
// with a fixture transcript on disk. Checks stdout and the exit code.
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, statSync, utimesSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { blindRead, sealedGrep, sealedRead } from "../blind-read"
import { returnsDir, savedPathOf } from "../saved-path"

const root = join(import.meta.dir, "..", "..")
const tmp = mkdtempSync(join(tmpdir(), "hooks-"))
// HOME is the temp dir too: the pressure nudge reads ~/.claude/settings.json, which must not be the real one.
const env = { ...process.env, XDG_DATA_HOME: tmp, HOME: tmp, PHASE_CHECKPOINT_NUDGE_CALLS: "3" }
delete (env as any).CLAUDE_CONTEXT_GUARD_CONFIG
delete (env as any).CLAUDE_PROJECT_DIR // the session's own project would win over each case's cwd
// A CLAUDE_PLUGIN_ROOT inherited from the shell (another plugin's, when run from a Claude Code session) wins over the
// repo root in pipelineRoot() and broke "reason uses the plugin root".
delete (env as any).CLAUDE_PLUGIN_ROOT
const fails: string[] = []
const check = (name: string, ok: boolean) => ok || fails.push(name)

function hook(file: string, stdin: string, extraEnv: Record<string, string> = {}) {
  const p = Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", file)], {
    stdin: new TextEncoder().encode(stdin),
    env: { ...env, ...extraEnv },
    stdout: "pipe",
    stderr: "pipe",
  })
  return { out: p.stdout.toString().trim(), code: p.exitCode }
}
const json = (s: string) => JSON.parse(s)
const reasonOf = (out: string): string => (out ? json(out).hookSpecificOutput?.permissionDecisionReason ?? "" : "")

// ---- fixture transcripts ----------------------------------------------------------
const NAV = "mcp__plugin_agentic-software-development_nav__"
const cmd = (name: string) => ({
  type: "user",
  message: { role: "user", content: `<command-message>${name}</command-message>\n<command-name>/agentic-software-development:${name}</command-name>\n<command-args>W-014</command-args>` },
})
const call = (id: string, phase: string, summary: string, name = NAV + "phase_checkpoint") => ({
  type: "assistant",
  message: { role: "assistant", content: [{ type: "tool_use", id, name, input: { phase, summary } }] },
})
const result = (id: string, isError = false) => ({
  type: "user",
  message: { role: "user", content: [{ type: "tool_result", tool_use_id: id, content: "ok", ...(isError ? { is_error: true } : {}) }] },
})
const write = (name: string, records: object[]) => {
  const path = join(tmp, name)
  writeFileSync(path, records.map((r) => JSON.stringify(r)).join("\n") + "\n")
  return path
}
const workOn = write("work-on.jsonl", [{ type: "mode" }, cmd("work-on")])
const plan = write("plan.jsonl", [cmd("deferred")]) // a non-orchestrating command (/plan now orchestrates too)
const dossier = "/repo/.discovery/dossiers/W-014.md"
const big = join(tmp, "big.rs")
writeFileSync(big, "fn a() {}\n".repeat(3000))

const pre = (over: object) =>
  JSON.stringify({ hook_event_name: "PreToolUse", session_id: "s-orch", transcript_path: workOn, cwd: tmp, tool_name: "Read", tool_input: { file_path: dossier }, ...over })

// ---- pre-tool-use -----------------------------------------------------------------
let r = hook("pre-tool-use.ts", pre({}))
let o = r.out ? json(r.out) : undefined
check("pre: dossier read denied", r.code === 0 && o?.hookSpecificOutput?.hookEventName === "PreToolUse" && o.hookSpecificOutput.permissionDecision === "deny")
check("pre: reason names the tool to use", o?.hookSpecificOutput?.permissionDecisionReason?.includes("dossier_edit.py section") === true)
check("pre: reason uses the plugin root", o?.hookSpecificOutput?.permissionDecisionReason?.includes(root) === true)
check("pre: dossier with limit allowed", hook("pre-tool-use.ts", pre({ tool_input: { file_path: dossier, offset: 1, limit: 40 } })).out === "")
check("pre: big file denied", hook("pre-tool-use.ts", pre({ tool_input: { file_path: big } })).out.includes("code_outline"))
check("pre: bash cat of big file with a pipe denied", hook("pre-tool-use.ts", pre({ tool_name: "Bash", tool_input: { command: `cat ${big} | wc -l` } })).out.includes('"deny"'))
// A pure lookup is served: the changed command, no permission decision, the rest of the tool input kept.
{
  const bashPre = (command: string, over: object = {}, extraEnv: Record<string, string> = {}) =>
    hook("pre-tool-use.ts", pre({ tool_name: "Bash", tool_input: { command, description: "look", timeout: 5000 }, ...over }), extraEnv)
  const hso = (out: string) => (out ? json(out).hookSpecificOutput : undefined)
  const engine = `python3 '${root}/scripts/code_nav.py'`
  let b = bashPre(`cat ${big}`)
  check("serve: cat of a big source file runs the outline, no decision", hso(b.out)?.permissionDecision === undefined && hso(b.out)?.updatedInput?.command?.startsWith(`{ ${engine} outline '${big}' 2>/dev/null && echo `) === true && hso(b.out).updatedInput.command.endsWith(`|| cat ${big}; }`))
  check("serve: the rest of the tool input is kept", hso(b.out)?.updatedInput?.description === "look" && hso(b.out)?.updatedInput?.timeout === 5000 && hso(b.out)?.hookEventName === "PreToolUse")
  b = bashPre(`cd ${tmp} && sed -n '5,9p;20p' big.rs`)
  check("serve: a sed window runs lines with the ranges, the original is the fallback", hso(b.out)?.updatedInput?.command === `cd ${tmp} && { ${engine} lines 'big.rs' '5-9' '20-20' 2>/dev/null || sed -n '5,9p;20p' big.rs; }`)
  b = bashPre(`grep -n -A 20 fn ${big}`)
  check("serve: a content grep with a context window runs the engine's grep", hso(b.out)?.updatedInput?.command === `{ ${engine} grep -- '-n' '-A' '20' 'fn' '${big}' 2>/dev/null || grep -n -A 20 fn ${big}; }`)
  check("serve: a grep that lists files is left alone", bashPre(`grep -l fn ${big}`).out === "")
  check("serve: a not parseable window is refused as before", bashPre(`sed -n '/a/,/b/p' ${big}`).out.includes('"deny"'))
  check("serve: a window of over 200 lines is refused as before", bashPre(`sed -n 1,400p ${big}`).out.includes('"deny"'))
  check("serve: a pipe is refused as before", bashPre(`sed -n 1,9p ${big} | cat`).out.includes('"deny"'))
  check("serve: a lookup of an unenforced file passes as written", bashPre(`head -3 ${join(tmp, "x.txt")}`).out === "")
  check("serve: ASD_NAV_REWRITE=0 refuses as before", bashPre(`sed -n 1,9p ${big}`, {}, { ASD_NAV_REWRITE: "0" }).out.includes('"deny"'))
  check("serve: a sub-agent of the plugin in an orchestrator session is served", hso(bashPre(`sed -n 1,9p ${big}`, { agent_id: "a1", agent_type: "agentic-software-development:implementer" }).out)?.updatedInput?.command?.includes("code_nav.py' lines") === true)
  check("serve: a sub-agent's call the guard would refuse is not refused when it cannot be served", bashPre(`sed -n '/a/,/b/p' ${big}`, { agent_id: "a1", agent_type: "agentic-software-development:implementer" }).out === "")
  check("serve: another plugin's sub-agent is left alone", bashPre(`sed -n 1,9p ${big}`, { agent_id: "a1", agent_type: "other:agent" }).out === "")
  check("serve: a sub-agent in a session that is no orchestrator is left alone", bashPre(`sed -n 1,9p ${big}`, { session_id: "s-plan3", transcript_path: plan, agent_id: "a1", agent_type: "agentic-software-development:implementer" }).out === "")
  // The two rewrites never meet: the bash guard changes only a verdict pipe, this hook only a pure lookup.
  const bashGuard = (command: string) =>
    Bun.spawnSync(["python3", join(root, "scripts", "hooks", "bash_guard.py")], {
      stdin: new TextEncoder().encode(JSON.stringify({ tool_name: "Bash", tool_input: { command }, cwd: tmp })),
      env: { ...env, ASD_BASH_GUARD: "all" },
      stdout: "pipe",
    }).stdout.toString().trim()
  const verdict = "python3 scripts/run_tests.py --log x.log -- cargo test | tail -5"
  check("serve: the bash guard rewrites a verdict pipe", bashGuard(verdict).includes("updatedInput"))
  check("serve: this hook leaves that verdict pipe alone", bashPre(verdict).out === "")
  for (const lookup of [`sed -n 1,9p ${big}`, `cat ${big}`, `grep -n fn ${big}`]) {
    check(`serve: the bash guard leaves a lookup alone: ${lookup.replace(tmp, "")}`, bashGuard(lookup) === "")
    check(`serve: and this hook changes it: ${lookup.replace(tmp, "")}`, bashPre(lookup).out.includes("updatedInput"))
  }
  for (const mixed of [`${verdict}; sed -n 1,9p ${big}`, `python3 scripts/run_tests.py --log x.log -- cargo test && sed -n 1,9p ${big}`, `sed -n 1,9p ${big} && python3 scripts/run_gates.py g.txt`]) {
    check(`serve: a command that holds a verdict script is no lookup: ${mixed.slice(0, 40)}`, !bashPre(mixed).out.includes("code_nav.py"))
  }
}
check("pre: bash cargo via limactl denied", hook("pre-tool-use.ts", pre({ tool_name: "Bash", tool_input: { command: "limactl shell vm -- cargo test" } })).out.includes("run_tests.py"))
check("pre: ordinary bash allowed", hook("pre-tool-use.ts", pre({ tool_name: "Bash", tool_input: { command: "ls" } })).out === "")
check("pre: a Grep that lists files is allowed", hook("pre-tool-use.ts", pre({ tool_name: "Grep", tool_input: { pattern: "x" } })).out === "")
// The Grep tool with content output on an enforced file or tree: refused with code_grep; the modes that list or count pass.
{
  const grep = (input: object, over: object = {}) => hook("pre-tool-use.ts", pre({ tool_name: "Grep", tool_input: input, ...over })).out
  const r1 = grep({ pattern: "fn", path: big, output_mode: "content" })
  check("grep: content on a big source file is refused with code_grep and the Bash form", r1.includes('"deny"') && r1.includes("code_grep") && r1.includes("grep -n"))
  check("grep: content on a tree is refused", grep({ pattern: "fn", path: tmp, output_mode: "content" }).includes("code_grep"))
  check("grep: content with no path (the working tree) is refused", grep({ pattern: "fn", output_mode: "content" }).includes("code_grep"))
  check("grep: a file list passes", grep({ pattern: "fn", path: tmp, output_mode: "files_with_matches" }) === "")
  check("grep: a count passes", grep({ pattern: "fn", path: big, output_mode: "count" }) === "")
  check("grep: content of a type the engine does not parse passes", grep({ pattern: "fn", path: tmp, output_mode: "content", type: "yaml" }) === "" && grep({ pattern: "fn", path: tmp, output_mode: "content", glob: "*.yaml" }) === "")
  check("grep: content of a small file passes", grep({ pattern: "fn", path: join(tmp, "x.txt"), output_mode: "content" }) === "")
  check("grep: a sub-agent's Grep is not refused", grep({ pattern: "fn", path: big, output_mode: "content" }, { agent_id: "a1", agent_type: "agentic-software-development:implementer" }) === "")
}
writeFileSync(join(tmp, "x.txt"), "hello\n")
// Not the orchestrator: a subagent, another command's session, a session without a transcript.
check("pre: subagent is a no-op", hook("pre-tool-use.ts", pre({ agent_id: "a1", agent_type: "implementer" })).out === "")
// The unit test author's read boundary, by agent_type or by the subagent's record on disk.
const UT = "agentic-software-development:unit-test-author"
const blind = (path: string, over: object = {}) =>
  hook("pre-tool-use.ts", pre({ agent_id: "u1", agent_type: UT, tool_input: { file_path: path }, ...over })).out
check("pre: blind author may read its staged payload", blind("/wt/.agent-staging/payloads/UT.md") === "")
check("pre: blind author may read a test family", blind("/wt/crates/platform/tests/common/mod.rs") === "")
check("pre: blind author may not read a source body", blind("/wt/crates/platform/src/nats_auth.rs").includes('"deny"'))
check("pre: blind author may not read a dossier", blind("/wt/.discovery/dossiers/W-014.md").includes("GAP:"))
check("pre: .. cannot climb out of a test family", blind("/wt/tests/../src/lib.rs").includes('"deny"'))
// A test project is admitted by what it is (a csproj referencing a test framework), not by its directory name.
const tp = join(tmp, "Source", "Twipe.Podcast.Runtime.Tests")
mkdirSync(join(tp, "Sub"), { recursive: true })
writeFileSync(join(tp, "Twipe.Podcast.Runtime.Tests.csproj"), '<Project><ItemGroup><PackageReference Include="xunit.v3" Version="1" /></ItemGroup></Project>')
writeFileSync(join(tp, "Sub", "FooTests.cs"), "class FooTests {}")
check("pre: blind author may read a file in a test project named by no family", blind(join(tp, "Sub", "FooTests.cs")) === "")
check("pre: blind author may re-open a file it is about to write in a test project", blind(join(tp, "NewTests.cs")) === "")
// #515: a `*.Tests` project folder is a test family by its name, with no csproj naming a framework.
const bare = join(tmp, "Source", "Acme.Widgets.Tests")
mkdirSync(bare, { recursive: true })
writeFileSync(join(bare, "World.cs"), "class World {}")
check("pre: blind author may Read an existing file under a bare *.Tests folder", blind(join(bare, "World.cs")) === "")
check("pre: blind author may Edit an existing file under a bare *.Tests folder", blind(join(bare, "World.cs"), { tool_name: "Edit" }) === "")
check("pre: blind author may Write a new file under a bare *.Tests folder", blind(join(bare, "New.cs"), { tool_name: "Write" }) === "")
check("pre: a folder merely containing Tests is not a test project", blind(join(tmp, "Source", "Acme.Widgets.TestsBase", "X.cs")).includes('"deny"'))
check("pre: blind author may Edit an existing test file in a test family", blind("/wt/tests/unit/test_a.py", { tool_name: "Edit" }) === "")
const editOut = blind("/wt/src/lib.py", { tool_name: "Edit" })
check("pre: blind author may not Edit a source file", editOut.includes('"deny"') && editOut.includes("blind edit"))
check("pre: blind author's Bash is not this hook's business", blind("", { tool_name: "Bash", tool_input: { command: "cat src/lib.rs" } }) === "")
check("pre: another subagent reads freely", hook("pre-tool-use.ts", pre({ agent_id: "a1", agent_type: "agentic-software-development:implementer", tool_input: { file_path: "/wt/src/lib.rs" } })).out === "")
{
  // a workflow agent: no agent_type in the input, its record under <session>/subagents/workflows/<run>/
  const runDir = join(tmp, "s-orch", "subagents", "workflows", "wf_1")
  mkdirSync(runDir, { recursive: true })
  writeFileSync(join(runDir, "agent-w1.meta.json"), JSON.stringify({ agentType: UT, description: "UT" }))
  check("pre: a workflow agent's type is read from its record", blind("/wt/src/lib.rs", { agent_id: "w1", agent_type: undefined }).includes('"deny"'))
  check("pre: the record is found beside the agent's own transcript too", blind("/wt/src/lib.rs", { agent_id: "w1", agent_type: undefined, transcript_path: join(runDir, "agent-w1.jsonl") }).includes('"deny"'))
  check("pre: an agent with no record reads freely", blind("/wt/src/lib.rs", { agent_id: "w9", agent_type: undefined }) === "")
}
// The integration test author's seal: files listed in <root>/.agent-staging/sealed-paths.txt.
const IT = "agentic-software-development:integration-test-author"
const sealRoot = join(tmp, "seal-wt")
mkdirSync(join(sealRoot, ".agent-staging"), { recursive: true })
mkdirSync(join(sealRoot, "src", "flush"), { recursive: true })
mkdirSync(join(sealRoot, "wiring"), { recursive: true })
writeFileSync(join(sealRoot, ".agent-staging", "sealed-paths.txt"), "# sealed: implementation bodies\nsrc/flush/queue.rs\nsrc/lib.rs\n")
const sealed = (tool: string, input: object, over: object = {}) =>
  hook("pre-tool-use.ts", pre({ agent_id: "i1", agent_type: IT, tool_name: tool, cwd: sealRoot, tool_input: input, ...over })).out
check("seal: sealed Read denied", sealed("Read", { file_path: join(sealRoot, "src", "lib.rs") }).includes("CONTRACT"))
check("seal: sealed Read by relative path denied", sealed("Read", { file_path: "src/flush/queue.rs" }).includes('"deny"'))
check("seal: .. cannot climb to a sealed file", sealed("Read", { file_path: "wiring/../src/lib.rs" }).includes('"deny"'))
check("seal: sealed Edit denied", sealed("Edit", { file_path: join(sealRoot, "src", "lib.rs") }).includes('"deny"'))
check("seal: sealed Write denied", sealed("Write", { file_path: join(sealRoot, "src", "flush", "queue.rs") }).includes("GAP:"))
check("seal: other source Read allowed", sealed("Read", { file_path: join(sealRoot, "wiring", "routes.rs") }) === "")
check("seal: test path Write allowed", sealed("Write", { file_path: join(sealRoot, "tests", "flush_flow.rs") }) === "")
check("seal: content Grep over a dir holding a sealed file denied", sealed("Grep", { pattern: "fn ", path: join(sealRoot, "src"), output_mode: "content" }).includes("files_with_matches"))
check("seal: content Grep of a sealed file denied", sealed("Grep", { pattern: "fn ", path: join(sealRoot, "src", "lib.rs"), output_mode: "content" }).includes('"deny"'))
check("seal: content Grep with no path (cwd holds sealed files) denied", sealed("Grep", { pattern: "fn ", output_mode: "content" }).includes('"deny"'))
check("seal: files_with_matches Grep allowed", sealed("Grep", { pattern: "fn ", path: join(sealRoot, "src"), output_mode: "files_with_matches" }) === "")
check("seal: content Grep over a dir with no sealed file allowed", sealed("Grep", { pattern: "x", path: join(sealRoot, "wiring"), output_mode: "content" }) === "")
check("seal: no sealed-paths.txt allows a Read", sealed("Read", { file_path: join(tmp, "unsealed", "src", "lib.rs") }, { cwd: tmp }) === "")
check("seal: the seal does not touch other agents", hook("pre-tool-use.ts", pre({ agent_id: "a1", agent_type: "agentic-software-development:implementer", cwd: sealRoot, tool_input: { file_path: join(sealRoot, "src", "lib.rs") } })).out === "")
check("pre: other command's session is a no-op", hook("pre-tool-use.ts", pre({ session_id: "s-plan", transcript_path: plan })).out === "")
{
  // A runner stage starts with a bare "/plugin:plan W-1" line, no command tag; /plan sessions are guarded too.
  const bare = write("bare.jsonl", [{ type: "user", message: { role: "user", content: "/agentic-software-development:plan W-128 D-1" } }])
  const big = join(tmp, "big.md"); writeFileSync(big, "# t\n" + "x".repeat(30000) + "\n")
  const r = hook("pre-tool-use.ts", JSON.stringify({ session_id: "s-bare", transcript_path: bare, cwd: tmp, hook_event_name: "PreToolUse", tool_name: "Read", tool_input: { file_path: big } }))
  check("pre: a runner-style /plan session is guarded (a large whole read is refused)", r.out.includes("deny"))
}
check("pre: missing transcript is a no-op", hook("pre-tool-use.ts", pre({ session_id: "s-none", transcript_path: join(tmp, "nope.jsonl") })).out === "")
// The answer is cached per session: the state file outlives the transcript.
const state = JSON.parse(readFileSync(join(tmp, "agentic-software-development", "claude", "s-orch.json"), "utf8"))
check("pre: orchestrator answer cached", state.orchestrator === true)
check("pre: cached answer used without the transcript", hook("pre-tool-use.ts", pre({ transcript_path: join(tmp, "gone.jsonl") })).out.includes('"deny"'))
// The stateful reads: windows and phase files (ASD_READ_GUARD_BIG).
{
  const src = join(tmp, "win.rs"); writeFileSync(src, "fn a() {}\n".repeat(500))
  const phaseDir = join(tmp, "plugin", "references", "work-on"); mkdirSync(phaseDir, { recursive: true })
  const ph = join(phaseDir, "phase-4.md"); writeFileSync(ph, "# Phase 4\nbody\n")
  const rd = (session: string, input: object, extra: object = {}, extraEnv: Record<string, string> = {}) =>
    hook("pre-tool-use.ts", pre({ session_id: session, tool_input: input, ...extra }), extraEnv).out
  // nav_read_windows 3 lets the first three windows of a file pass: the counts of the older rule.
  const threeCfg = join(tmp, "three-windows.yaml")
  writeFileSync(threeCfg, "nav_read_windows: 3\n")
  const rd3 = (session: string, input: object, extra: object = {}) => rd(session, input, extra, { CLAUDE_CONTEXT_GUARD_CONFIG: threeCfg })
  const first = rd("s-w0", { file_path: src, offset: 40, limit: 20 })
  check("win: a windowed Read of a big source file is refused with the exact call", first.includes('"deny"') && reasonOf(first).includes(`code_item with path ${src} and symbol "@40-59"`))
  check("win: the identical call goes through", rd("s-w0", { file_path: src, offset: 40, limit: 20 }) === "")
  const md = join(tmp, "win.md"); writeFileSync(md, "# h\n\ntext line\n".repeat(500))
  check("win: a markdown window names doc_section with the address", reasonOf(rd("s-w0", { file_path: md, offset: 3, limit: 4 })).includes(`doc_section with path ${md} and heading "@3-6"`))
  check("win: a small file's window passes", rd("s-w0", { file_path: join(tmp, "tiny.rs"), offset: 1, limit: 2 }) === "")
  check("win: a window over 200 lines of source is denied", rd3("s-w1", { file_path: src, offset: 1, limit: 300 }).includes("code_item"))
  check("win: the identical call goes through", rd3("s-w1", { file_path: src, offset: 1, limit: 300 }) === "")
  check("win: a 200-line window is allowed", rd3("s-w2", { file_path: src, offset: 1, limit: 200 }) === "")
  for (const off of [10, 20]) check(`win: window ${off} of the same file allowed`, rd3("s-w2", { file_path: src, offset: off, limit: 50 }) === "")
  const fourth = rd3("s-w2", { file_path: src, offset: 30, limit: 50 })
  check("win: the 4th window of one file is denied (3 allowed)", fourth.includes('"deny"') && fourth.includes("code_outline"))
  check("win: another file's windows are counted apart", rd3("s-w2", { file_path: join(tmp, "big.rs"), offset: 1, limit: 50 }) === "")
  check("win: a non-source file has no window limit", rd3("s-w3", { file_path: join(tmp, "x.txt"), offset: 1, limit: 900 }) === "")
  check("win: a subagent's windows are not guarded", rd("s-w4", { file_path: src, offset: 1, limit: 900 }, { agent_id: "a1", agent_type: "agentic-software-development:implementer" }) === "")
  check("phase: first whole read allowed", rd("s-p1", { file_path: ph }) === "")
  const again = rd("s-p1", { file_path: ph })
  check("phase: second whole read denied with ref_section", again.includes('"deny"') && again.includes("ref_section") && again.includes("phase-4"))
  check("phase: the repeated call goes through", rd("s-p1", { file_path: ph }) === "")
  check("phase: a ranged read is not refused", rd("s-p1", { file_path: ph, offset: 1, limit: 5 }) === "")
  const sessState = join(tmp, "agentic-software-development", "claude", "s-p1.json")
  const compact = hook("session-start.ts", JSON.stringify({ hook_event_name: "SessionStart", source: "compact", session_id: "s-p1", transcript_path: workOn, cwd: tmp }))
  check("phase: a compaction resets the memory", compact.code === 0 && !("phaseReads" in JSON.parse(readFileSync(sessState, "utf8"))))
  check("phase: read again after the compaction is allowed", rd("s-p1", { file_path: ph }) === "")
  const off = { ...env, ASD_READ_GUARD_BIG: "0" }
  const offHook = (input: object) =>
    Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "pre-tool-use.ts")], { stdin: new TextEncoder().encode(pre({ session_id: "s-off", tool_input: input })), env: off, stdout: "pipe" }).stdout.toString().trim()
  check("env: ASD_READ_GUARD_BIG=0 allows a wide window", offHook({ file_path: src, offset: 1, limit: 400 }) === "")
  check("env: ASD_READ_GUARD_BIG=0 allows a phase file twice", offHook({ file_path: ph }) === "" && offHook({ file_path: ph }) === "")
}
// Broken input: exit 0, no output.
for (const bad of ["", "not json", "[]", "null", '{"tool_name":"Read"}', '{"session_id":"x","tool_name":"Read","tool_input":null,"transcript_path":5}']) {
  r = hook("pre-tool-use.ts", bad)
  check(`pre: broken input ${JSON.stringify(bad).slice(0, 20)} fails open`, r.code === 0 && r.out === "")
}

// ---- post-tool-use ----------------------------------------------------------------
const post = (over: object) =>
  JSON.stringify({ hook_event_name: "PostToolUse", session_id: "s-post", transcript_path: workOn, cwd: tmp, tool_name: "Bash", tool_input: { command: "ls" }, tool_response: {}, ...over })
const outs = [1, 2, 3, 4].map(() => hook("post-tool-use.ts", post({})).out)
check("post: calls 1-2 silent", outs[0] === "" && outs[1] === "")
o = outs[2] ? json(outs[2]) : undefined
check("post: nudge at N", o?.hookSpecificOutput?.hookEventName === "PostToolUse" && o.hookSpecificOutput.additionalContext.includes("3 tool calls since the last checkpoint"))
check("post: call 4 silent", outs[3] === "")
check("post: checkpoint resets silently", hook("post-tool-use.ts", post({ tool_name: NAV + "phase_checkpoint", tool_input: { phase: "Phase 4 — wave 1", summary: "s" } })).out === "")
const after = [1, 2, 3].map(() => hook("post-tool-use.ts", post({})).out)
check("post: count restarted after the checkpoint", after[0] === "" && after[1] === "" && after[2].includes("3 tool calls"))
const sub = [1, 2, 3].map(() => hook("post-tool-use.ts", post({ agent_id: "a1" })).out)
check("post: subagent never nudged", sub.every((s) => s === ""))
const other = [1, 2, 3].map(() => hook("post-tool-use.ts", post({ session_id: "s-plan2", transcript_path: plan })).out)
check("post: non-orchestrator never nudged", other.every((s) => s === ""))
for (const bad of ["", "{", "[]", '{"session_id":"q"}']) {
  r = hook("post-tool-use.ts", bad)
  check(`post: broken input ${JSON.stringify(bad)} fails open`, r.code === 0 && r.out === "")
}

// The lookup-chain hint: after the third response in a row that makes only lookup calls, once per chain.
{
  const path = join(tmp, "chain.jsonl")
  const records: object[] = [cmd("work-on")]
  let n = 0
  const noNudge = { PHASE_CHECKPOINT_NUDGE_CALLS: "0" }
  // One response with the given calls, written to the transcript before its hooks run, as Claude Code does.
  const respond = (calls: [string, object][], over: object = {}, extraEnv: Record<string, string> = noNudge, hookIndexes?: number[]) => {
    const id = `m${++n}`
    const uses = calls.map(([name, input], i) => ({ type: "tool_use", id: `t${n}-${i}`, name, input }))
    records.push({ type: "assistant", message: { id, role: "assistant", content: uses } })
    writeFileSync(path, records.map((r) => JSON.stringify(r)).join("\n") + "\n")
    const outs = uses.map((u, i) => (hookIndexes && !hookIndexes.includes(i) ? "" : hook("post-tool-use.ts", post({ session_id: "s-chain", transcript_path: path, tool_name: u.name, tool_input: u.input, tool_use_id: u.id, ...over }), extraEnv).out))
    records.push({ type: "user", message: { role: "user", content: uses.map((u) => ({ type: "tool_result", tool_use_id: u.id, content: "ok" })) } })
    return outs
  }
  const hinted = (outs: string[]) => outs.some((o) => o.includes("[lookup chain]"))
  const read: [string, object] = ["Read", { file_path: "/a.txt" }]
  const grepBash: [string, object] = ["Bash", { command: "grep -rn foo src | head -20" }]
  const navCall: [string, object] = [NAV + "code_item", { path: "a.rs", symbol: "A | B" }]
  const edit: [string, object] = ["Edit", { file_path: "/a.txt" }]
  check("chain: no hint at the first and second lookup response", !hinted(respond([read])) && !hinted(respond([grepBash])))
  const third = respond([navCall])
  check("chain: the hint comes with the third", hinted(third) && third[0].includes("code-scout") && third[0].includes("` | `"))
  check("chain: not again in the same chain", !hinted(respond([read])) && !hinted(respond([["Glob", { pattern: "*.rs" }]])))
  check("chain: a response with a call that is not a lookup ends the chain", !hinted(respond([edit])))
  check("chain: a new chain starts again", !hinted(respond([read])) && !hinted(respond([read])) && hinted(respond([read])))
  check("chain: a response with no call ends it too", !hinted(respond([])) && !hinted(respond([read])) && !hinted(respond([read])) && hinted(respond([read])))
  check("chain: a Bash call that writes is not a lookup", !hinted(respond([["Bash", { command: "sed -i s/a/b/ f.rs" }]])) && !hinted(respond([read])) && !hinted(respond([read])) && hinted(respond([read])))
  respond([edit])
  const pair = respond([read, grepBash])
  check("chain: a response with several lookup calls counts once", !hinted(pair) && !hinted(respond([read])) && hinted(respond([read])))
  const twoCalls = respond([edit])
  const par = (() => { respond([read]); respond([read]); return respond([read, navCall]) })()
  check("chain: the hint comes with the last call of the completing response, and only once", par[0] === "" && par[1].includes("[lookup chain]") && twoCalls[0] === "")
  const both = respond([edit], {}, { PHASE_CHECKPOINT_NUDGE_CALLS: "1" })
  check("chain: it joins the checkpoint reminder when both are due", (() => { respond([read]); respond([read]); const o = respond([read], {}, { PHASE_CHECKPOINT_NUDGE_CALLS: "1" })[0]; return o.includes("tool calls since the last checkpoint") && o.includes("[lookup chain]") })() && both.length === 1)
  check("chain: a phase_checkpoint call ends a chain", (() => { respond([edit]); respond([read]); respond([read]); respond([[NAV + "phase_checkpoint", { phase: "Phase 4", summary: "x\nNEXT: y" }]]); return !hinted(respond([read])) })())
  const offCfg = join(tmp, "chain-off.yaml")
  writeFileSync(offCfg, "chain_hint: 0\n")
  check("chain: chain_hint 0 turns it off", !hinted([respond([edit]), respond([read], {}, { ...noNudge, CLAUDE_CONTEXT_GUARD_CONFIG: offCfg }), respond([read], {}, { ...noNudge, CLAUDE_CONTEXT_GUARD_CONFIG: offCfg }), respond([read], {}, { ...noNudge, CLAUDE_CONTEXT_GUARD_CONFIG: offCfg })].flat()))
  const fiveCfg = join(tmp, "chain-two.yaml")
  writeFileSync(fiveCfg, "chain_hint: 2\n")
  check("chain: the threshold is the config key", (() => { respond([edit]); const e = { ...noNudge, CLAUDE_CONTEXT_GUARD_CONFIG: fiveCfg }; return !hinted(respond([read], {}, e)) && hinted(respond([read], {}, e)) })())
  check("chain: never for a sub-agent", !hinted([respond([edit]), respond([read], { agent_id: "a1" }), respond([read], { agent_id: "a1" }), respond([read], { agent_id: "a1" }), respond([read], { agent_id: "a1" })].flat()))
  check("chain: a session that is no orchestrator gets none", !hinted([respond([edit]), respond([read], { session_id: "s-plan9", transcript_path: plan }), respond([read], { session_id: "s-plan9", transcript_path: plan }), respond([read], { session_id: "s-plan9", transcript_path: plan })].flat()))
}

// Under the runner: a checkpoint call is a `stage` line in $ASD_RUNS_DIR/<ASD_RUN_KEY>.jsonl.
{
  const runs = join(tmp, "runs")
  const runEnv = { ...env, ASD_RUN_KEY: "repo.W-014", ASD_RUNS_DIR: runs }
  const runHookPost = (stdin: string, e: object) =>
    Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "post-tool-use.ts")], { stdin: new TextEncoder().encode(stdin), env: e as any, stdout: "pipe", stderr: "pipe" })
  const cp = post({ session_id: "s-run", transcript_path: plan, tool_name: NAV + "phase_checkpoint", tool_input: { phase: "Phase 4 - wave 1", summary: "wave 1 merged\nNEXT: Phase 5" } })
  const p1 = runHookPost(cp, runEnv)
  const file = join(runs, "repo.W-014.jsonl")
  const rows = (() => { try { return readFileSync(file, "utf8").trim().split("\n").map((l) => JSON.parse(l)) } catch { return [] } })()
  check("run: checkpoint exits 0 and writes one stage line", p1.exitCode === 0 && rows.length === 1)
  check("run: stage line fields", rows[0]?.kind === "stage" && rows[0].stage === "Phase 4 - wave 1" && rows[0].text === "wave 1 merged" && /^\d{4}-\d\d-\d\dT[\d:]+Z$/.test(rows[0].ts))
  runHookPost(post({ session_id: "s-run", transcript_path: plan }), runEnv)
  check("run: other tools write nothing", readFileSync(file, "utf8").trim().split("\n").length === 1)
  // A lookup the read guard ran through the engine reaches this hook as the changed command: no update line, even when
  // the text it searches for names a PR merge, a test run or a dossier.
  for (const lookup of [`python3 '${root}/scripts/code_nav.py' grep -- 'gh pr merge' 'docs'`, `cd /r && python3 '${root}/scripts/code_nav.py' lines 'a.md' '1-9' 2>/dev/null || sed -n '1,9p' a.md`]) {
    runHookPost(post({ session_id: "s-run-lookup", transcript_path: plan, tool_input: { command: lookup } }), runEnv)
    check(`run: a served lookup writes no update line: ${lookup.slice(-30)}`, readFileSync(file, "utf8").trim().split("\n").length === 1)
  }
  runHookPost(cp, { ...env, ASD_RUNS_DIR: runs })
  check("run: no ASD_RUN_KEY writes nothing", readFileSync(file, "utf8").trim().split("\n").length === 1)
  const bad = runHookPost(cp, { ...runEnv, ASD_RUNS_DIR: join(file, "nope") })
  check("run: a write error never fails the hook", bad.exitCode === 0 && bad.stdout.toString().trim() === "")
}

// Automatic progress updates: telling tool calls become `update` lines, no model tokens.
{
  const { keyFromCommand, updateFor } = await import("../claude/progress.ts")
  const repo = join(tmp, "myrepo")
  mkdirSync(join(repo, ".discovery", "dossiers"), { recursive: true })
  Bun.spawnSync(["git", "init", "-q", repo])
  check("progress: key from a dossier path", keyFromCommand(`python3 x/dossier_edit.py log ${repo}/.discovery/dossiers/W-031-thing.md 'a'`, tmp) === "myrepo.W-031")
  check("progress: key from ask_owner --dossier/--root", keyFromCommand(`python3 ask_owner.py note --root ${repo} --dossier W-032 --text hi`, tmp) === "myrepo.W-032")
  const { keyFromStubRecord } = await import("../claude/progress.ts")
  check("progress: stub key from a stub/<date> record", keyFromStubRecord(`${repo}/.discovery/analysis/stub-2026-10-31.md`, tmp) === "myrepo.stub-2026-10-31")
  check("progress: stub key from a named-branch record", keyFromStubRecord(`cat ${repo}/.discovery/analysis/stub-2026-11-01-release-W-115-116.md`, tmp) === "myrepo.release-W-115-116")
  check("progress: no dossier, no key", keyFromCommand("ls -la", tmp) === undefined)
  check("progress: build-log line", updateFor("Bash", { command: "python3 dossier_edit.py log d.md 'GATES round 1: 93/93'" }, {}) === "log: GATES round 1: 93/93")
  check("progress: suite summary", updateFor("Bash", { command: "python3 run_tests.py --log x -- cargo test" }, { stdout: "...\npassed 120  failed 2  ignored 0  (cargo)\n" }) === "suite: passed 120  failed 2  ignored 0  (cargo)")
  check("progress: a detached suite is only started", updateFor("Bash", { command: "python3 run_tests.py --detach --vm v --workdir w -- cargo test" }, { stdout: "pid 1\nlog /x\n" }) === "suite started")
  check("progress: a background suite is only started", updateFor("Bash", { command: "python3 run_tests.py -- cargo test" }, { stdout: "Command running in background with ID: b1" }) === "suite started")
  for (const c of ["ps aux | grep -E 'run_tests.py|limactl' | head -5", "cat /tmp/x; ls /tmp/run_tests.py.log", "grep -n run_tests.py scripts/a.sh", "pgrep -f run_tests.py"])
    check(`progress: only naming the script is no suite: ${c}`, updateFor("Bash", { command: c }, { stdout: "x" }) === undefined)
  for (const c of ["python3 run_tests.py -- cargo test", "cd /r && python3 /p/scripts/run_tests.py --vm v -- x", 'python3 "$P/scripts/run_tests.py" -- x', "ASD=1 timeout 60 python3 -u run_tests.py -- x", "scripts/run_tests.py -- x"])
    check(`progress: starting the script is a suite: ${c}`, updateFor("Bash", { command: c }, { stdout: "x" }) === "suite run finished")
  check("progress: a status check beside a real run still counts the run", updateFor("Bash", { command: "ps aux | grep run_gates.py; python3 run_tests.py -- x" }, { stdout: "passed 1  failed 0  ignored 0" }) === "suite: passed 1  failed 0  ignored 0")
  check("progress: run_tests --help is no suite", updateFor("Bash", { command: "python3 run_tests.py --help" }, { stdout: "usage: run_tests.py" }) === undefined)
  {
    // The verdict guard runs `SCRIPT | tail` in a changed form, and the hook after the call gets that form.
    const keptForm = (command: string): string => {
      const r = Bun.spawnSync(["python3", join(root, "scripts", "hooks", "bash_guard.py")], {
        stdin: new TextEncoder().encode(JSON.stringify({ tool_name: "Bash", tool_input: { command }, cwd: tmp })),
        env: { ...process.env, ASD_BASH_GUARD: "all", ASD_VERDICT_REWRITE: "1" }, stdout: "pipe", stderr: "pipe",
      })
      return String(JSON.parse(r.stdout.toString() || "{}")?.hookSpecificOutput?.updatedInput?.command ?? "")
    }
    const suite = keptForm("cd /r && python3 /p/scripts/run_tests.py --log x -- cargo test | tail -5")
    const guardLine = "[verdict guard] exit=0 is the status of the run itself; a pipe gives the status of its last stage. The filter read the whole output: /tmp/asd-verdict.Ab12Cd"
    check("progress: the verdict guard changes a suite run through a filter", suite.includes("{ python3 /p/scripts/run_tests.py --log x -- cargo test; }"))
    check("progress: a suite in the verdict guard's form is still a suite", updateFor("Bash", { command: suite }, { stdout: `passed 3  failed 0  ignored 0\n${guardLine}\n` }) === "suite: passed 3  failed 0  ignored 0")
    const gates = keptForm("python3 scripts/run_gates.py --root . 2>&1 | tail -3")
    check("progress: the gates' line is the last line that is not the verdict guard's", updateFor("Bash", { command: gates }, { stdout: `lint ok\nGATES 12/12 ok\n${guardLine}\n` }) === "gates: GATES 12/12 ok")
    check("progress: a file that only names the script, in a group, is no suite", updateFor("Bash", { command: "{ cat run_tests.py.log; } > x" }, { stdout: "x" }) === undefined)
  }
  {
    const { stepFor } = await import("../claude/progress")
    const { payloadSubject } = await import("../claude/progress")
    const fixP = "# compose_payloads.py: generated payload\nWORKTREE_DIR: /w\nMODE: fix\nFAILURES: |\n  Round 4 follow-up.\n  more\nOWNED_PATHS: |\n  crates/platform/src/repo_registry.rs\n  Never edit any file under tests/.\nTEST_COMMAND: x\n"
    check("step: a field-only fix payload works on its owned files", payloadSubject(fixP) === "fix: repo_registry.rs", payloadSubject(fixP))
    check("step: no owned paths falls back to the first FAILURES line", payloadSubject("MODE: fix\nFAILURES: |\n  Round 4 follow-up.\nX: y\n") === "fix: Round 4 follow-up.")
    check("step: a TITLE still wins", payloadSubject("TITLE: Do it\nOWNED_PATHS: |\n  a.rs\n") === "Do it")
    const t = (p: string) => (p.endsWith("P6.md") ? "Turn waits for the summary" : "")
    const wave = stepFor("Workflow", { name: "agentic-software-development:phase4-wave", args: JSON.stringify([{ agentType: "x:implementer", label: "FIX-P6", payloadPath: "/a/P6.md" }, { agentType: "x:unit-test-author", label: "UT", owned: ["a.rs", "b.rs"] }]) }, t) ?? ""
    check("step: a wave lists its agents as a table", wave.startsWith("Spawning 2 agents (phase4-wave):") && wave.includes("| implementer | FIX-P6 | Turn waits for the summary |") && wave.includes("| unit-test-author | UT | a.rs, b.rs |"), wave)
    check("step: a status check is not a test run", !String(stepFor("Bash", { command: "ps aux | grep -E 'run_tests.py|x'", description: "Check whether the full stack run is still going" }) ?? "").startsWith("Running tests"))
    check("step: tests, waits, gates, CI", stepFor("Bash", { command: "python3 run_tests.py --vm v -- cargo test -p x", description: "Run the D-1 proving test" }) === "Running tests: Run the D-1 proving test"
      && stepFor("Bash", { command: "python3 run_tests.py --wait /x.log" }) === "Waiting for the test run to finish" && stepFor("Bash", { command: "python3 run_gates.py --list g" }) === "Running the gates"
      && stepFor("Bash", { command: "python3 wait_ci.py 42" }) === "Waiting for CI on the pull request" && stepFor("Bash", { command: "ls" }) === undefined)
  }
  {
    const { stepFor } = await import("../claude/progress")
    const engine = `python3 '${root}/scripts/code_nav.py'`
    for (const c of [`${engine} grep -- 'gh pr merge' 'docs'`, `${engine} grep -- 'x' '${repo}/.discovery/dossiers/W-031-thing.md'`, `cd ${repo} && ${engine} lines 'run_tests.py' '1-9' 2>/dev/null || sed -n '1,9p' run_tests.py`, `${engine} outline 'a.md' 2>/dev/null && echo 'x' || cat a.md`]) {
      check(`progress: a lookup served by the engine is no update, step or run key: ${c.slice(-40)}`, updateFor("Bash", { command: c }, { stdout: "x" }) === undefined && stepFor("Bash", { command: c }) === undefined && keyFromCommand(c, tmp) === undefined)
    }
    check("progress: a gate beside an engine call is still a gate", updateFor("Bash", { command: `${engine} outline 'a.md'; python3 run_gates.py g.txt` }, { stdout: "GATES ok" }) === "gates: GATES ok")
  }
  check("progress: PR opened", updateFor("Bash", { command: "gh pr create --base x" }, { stdout: "https://github.com/o/r/pull/12\n" }) === "PR opened: https://github.com/o/r/pull/12")
  check("progress: workflow started", updateFor("Workflow", { name: "agentic-software-development:phase4-wave", args: [{}, {}] }, {}) === "workflow started: agentic-software-development:phase4-wave — 2 agent(s)")
  const { spawnFor, endStatus } = await import("../claude/progress.ts")
  const bg = spawnFor({ subagent_type: "agentic-software-development:reviewer", description: "plan review", prompt: "SECRET PROMPT", run_in_background: true }, "Async agent launched successfully.\nagentId: a1b2c3d4e5 (internal ID)")
  check("progress: a background spawn is one line, running, with its agent id, never the prompt", bg?.text === "reviewer: plan review" && bg.status === "running" && bg.agent_id === "a1b2c3d4e5" && !JSON.stringify(bg).includes("SECRET"))
  check("progress: a foreground spawn is done", spawnFor({ subagent_type: "x:scribe", description: "log line" }, "report text")?.status === "done")
  check("progress: end status", endStatus("all good") === "done" && endStatus("GAP: no import path") === "gap" && endStatus("x\nCONTRACT-CHANGE: sig") === "contract-change")
  check("progress: GAP: none is a clean end", endStatus("Done.\nGAP: none\nCONTRACT-CHANGE: none.") === "done" && endStatus("- GAP: missing x") === "gap")
  check("progress: other commands stay quiet", updateFor("Bash", { command: "git status" }, { stdout: "x" }) === undefined && updateFor("Read", {}, {}) === undefined)
  // End to end, interactive: a /work-on session learns its key, then posts its suite run.
  const runs2 = join(tmp, "runs2")
  const e2 = { ...env, ASD_RUNS_DIR: runs2 }
  const run2 = (over: object) => Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "post-tool-use.ts")], { stdin: new TextEncoder().encode(post({ session_id: "s-prog", ...over })), env: e2 as any, stdout: "pipe", stderr: "pipe" })
  run2({ tool_input: { command: `python3 dossier_edit.py log ${repo}/.discovery/dossiers/W-033-x.md 'Phase 4 wave 1 out'` } })
  run2({ tool_input: { command: "python3 run_tests.py -- cargo test" }, tool_response: { stdout: "passed 3  failed 0  ignored 0  (cargo)" } })
  const rows2 = (() => { try { return readFileSync(join(runs2, "myrepo.W-033.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l)) } catch { return [] } })()
  check("progress: interactive run learns its key and posts", rows2.length === 2 && rows2.every((r) => r.kind === "update" && r.auto === true) && rows2[1].text.startsWith("suite: passed 3"))
  const quiet = Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "post-tool-use.ts")], { stdin: new TextEncoder().encode(post({ session_id: "s-prog2", transcript_path: plan, tool_input: { command: `python3 dossier_edit.py log ${repo}/.discovery/dossiers/W-034-x.md 'x'` } })), env: { ...e2, ASD_RUN_UPDATES: "0" } as any, stdout: "pipe", stderr: "pipe" })
  check("progress: ASD_RUN_UPDATES=0 turns it off", quiet.exitCode === 0 && !(() => { try { readFileSync(join(runs2, "myrepo.W-034.jsonl")); return true } catch { return false } })())
}

// SubagentStop: closes a spawn line by agent id in the session's run.
{
  const runs3 = join(tmp, "runs3")
  const stop = (over: object, e: object) => Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "subagent-stop.ts")], { stdin: new TextEncoder().encode(JSON.stringify({ hook_event_name: "SubagentStop", session_id: "s-stop", agent_id: "a1b2c3d4e5", agent_type: "agentic-software-development:implementer", last_assistant_message: "GAP: x", ...over })), env: e as any, stdout: "pipe", stderr: "pipe" })
  const p = stop({}, { ...env, ASD_RUNS_DIR: runs3, ASD_RUN_KEY: "repo.W-040" })
  const rows3 = (() => { try { return readFileSync(join(runs3, "repo.W-040.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l)) } catch { return [] } })()
  check("subagent-stop: one spawn-done line with status, exit 0, silent", p.exitCode === 0 && p.stdout.toString().trim() === "" && rows3.length === 1 && rows3[0].event === "spawn-done" && rows3[0].agent_id === "a1b2c3d4e5" && rows3[0].status === "gap" && rows3[0].text === "implementer finished")
  const q = stop({}, { ...env, ASD_RUNS_DIR: runs3 })
  check("subagent-stop: no run key, nothing written", q.exitCode === 0 && readFileSync(join(runs3, "repo.W-040.jsonl"), "utf8").trim().split("\n").length === 1)
}

// SubagentStop: the return of a payload spawn is saved, keyed by the payload path in its spawn prompt.
{
  // the paths and the guards are computed in this process too: never from the real HOME
  const realHome = process.env.HOME
  process.env.HOME = tmp
  const staged = join(tmp, "tree", ".agent-staging", "payloads")
  mkdirSync(staged, { recursive: true })
  const user = (text: string) => ({ type: "user", message: { role: "user", content: text } })
  const says = (...content: object[]) => ({ type: "assistant", message: { role: "assistant", content } })
  const text = (t: string) => ({ type: "text", text: t })
  const use = (name: string, input: object) => ({ type: "tool_use", id: "t", name, input })
  const save = (name: string, records: object[], over: object = {}) => {
    const payload = join(staged, name + ".md")
    writeFileSync(payload, "x\n")
    // the workflow harness indents every line of the computed prompt
    const transcript = write(name + ".agent.jsonl", [user(`[Workflow harness]\n  You are ${name}.\n  PAYLOAD_FILE: ${payload}\n  PAYLOAD_SHA256: a`), ...records])
    const run = hook("subagent-stop.ts", JSON.stringify({ hook_event_name: "SubagentStop", session_id: "s-save", agent_id: "a" + name, agent_type: "t", agent_transcript_path: transcript, ...over }))
    let saved: any
    try { saved = json(readFileSync(savedPathOf(payload), "utf8")) } catch { saved = undefined }
    return { run, saved, payload }
  }
  const plain = save("plain", [says(text("working")), says(text("final é"))], { last_assistant_message: "final é" })
  check("saved return: the closing text is kept, silently", plain.run.code === 0 && plain.run.out === "" && plain.saved?.text === "final é" && plain.saved.payload === plain.payload && plain.saved.agent_id === "aplain" && plain.saved.structured === null)
  check("saved return: the report tool's message wins over the closing text", save("handback", [says(use("SubagentHandback", { message: "the report" })), says(text("bye"))], { last_assistant_message: "bye" }).saved?.text === "the report")
  check("saved return: a schema agent's object is kept", save("schema", [says(use("StructuredOutput", { document: "# D" }))]).saved?.structured?.document === "# D")
  // a PAYLOAD_FILE named later in the run (a file the agent read) is not this spawn's
  const other = join(staged, "victim.md")
  writeFileSync(other, "x\n")
  const bare = write("bare.agent.jsonl", [user("Look around."), user(`PAYLOAD_FILE: ${other}`), says(text("x"))])
  const none = hook("subagent-stop.ts", JSON.stringify({ hook_event_name: "SubagentStop", agent_id: "abare", agent_transcript_path: bare, last_assistant_message: "x" }))
  check("saved return: only the spawn prompt names the payload", none.code === 0 && !existsSync(savedPathOf(other)))
  const outside = join(tmp, "notes.md")
  writeFileSync(outside, "x\n")
  hook("subagent-stop.ts", JSON.stringify({ hook_event_name: "SubagentStop", agent_id: "aout", agent_transcript_path: write("out.agent.jsonl", [user(`PAYLOAD_FILE: ${outside}`)]), last_assistant_message: "x" }))
  check("saved return: nothing is written outside a staging area", !existsSync(savedPathOf(outside)))
  const dotted = join(staged, "..", "..", "notes.md")
  writeFileSync(join(tmp, "tree", "notes.md"), "x\n")
  hook("subagent-stop.ts", JSON.stringify({ hook_event_name: "SubagentStop", agent_id: "adot", agent_transcript_path: write("dot.agent.jsonl", [user(`PAYLOAD_FILE: ${staged}/../../notes.md`)]), last_assistant_message: "x" }))
  check("saved return: a .. segment does not leave the staging area", !existsSync(savedPathOf(dotted)))
  check("saved return: nothing is written under the staging area", !readdirSync(staged, { recursive: true }).some((n) => String(n).includes(".return") || String(n).endsWith(".tmp")))
  check("saved return: kept in the returns directory of the machine, private", savedPathOf(plain.payload).startsWith(join(process.env.HOME!, ".agentic", "returns") + "/") && (statSync(returnsDir()).mode & 0o777) === 0o700)
  for (const [name, refusal] of [["blindRead", blindRead(savedPathOf(plain.payload), tmp)], ["sealedRead", sealedRead(savedPathOf(plain.payload), tmp)],
    ["sealedGrep on the file", sealedGrep(savedPathOf(plain.payload), "files_with_matches", tmp)], ["sealedGrep above the directory", sealedGrep(process.env.HOME!, "content", tmp)]] as const)
    check(`saved return: ${name} refuses it`, refusal?.includes("saved returns") === true, String(refusal))
  check("saved return: a search outside the directory is not refused", sealedGrep(staged, "content", tmp) === undefined)
  const stale = join(returnsDir(), "old.json")
  writeFileSync(stale, "{}")
  utimesSync(stale, new Date(0), new Date(0))
  save("later", [says(text("y"))], { last_assistant_message: "y" })
  check("saved return: old files are pruned, fresh ones stay", !existsSync(stale) && existsSync(savedPathOf(plain.payload)))
  // a proof lens's return: the PROOF-REVIEW lines reach the dossier named beside its captures
  const dossier = join(tmp, "W-9.md")
  writeFileSync(dossier, "---\nid: W-9\n---\n\n## Build log\n\n- first\n")
  const captures = join(tmp, "captures.json")
  writeFileSync(captures + ".build-log", dossier + "\n")
  const finding = "CHANGES-REQUIRED\n\n## PROOF-1: The button is cut off\n- Capture: after/list.png\n- Kind: broken-ui\n- Severity: blocking\n"
  const lens = join(tmp, "proof-lens.jsonl")
  writeFileSync(lens, [{ type: "user", message: { content: `Review the captures.\nLENS: proof\nCAPTURES: ${captures}\n` } }, says(text(finding))].map((r) => JSON.stringify(r)).join("\n") + "\n")
  const proof = hook("subagent-stop.ts", JSON.stringify({ agent_id: "p", agent_type: "agentic-software-development:reviewer", agent_transcript_path: lens, last_assistant_message: finding }))
  check("proof lens: the hook logs its findings, silently", proof.code === 0 && proof.out === "" && readFileSync(dossier, "utf8").endsWith("- first\n- PROOF-REVIEW: PROOF-1 broken-ui — after/list.png — The button is cut off — blocking\n"), readFileSync(dossier, "utf8"))
  check("saved return: a missing transcript fails open", hook("subagent-stop.ts", JSON.stringify({ agent_id: "a", agent_transcript_path: join(tmp, "gone.jsonl") })).code === 0)
  process.env.HOME = realHome
}

// Context pressure: past 75% of the session's autoCompactWindow, one checkpoint request per cycle.
{
  const proj = join(tmp, "proj")
  mkdirSync(join(proj, ".claude"), { recursive: true })
  writeFileSync(join(proj, ".claude", "settings.json"), JSON.stringify({ autoCompactWindow: 200000 }))
  const usage = (k: number) => ({ type: "assistant", message: { role: "assistant", usage: { input_tokens: 10, cache_read_input_tokens: k * 1000, cache_creation_input_tokens: 0 }, content: [] } })
  const tx = (name: string, k: number) => write(name, [cmd("work-on"), usage(k)])
  const p = (k: number, cwd = proj) => hook("post-tool-use.ts", post({ session_id: "s-press", transcript_path: tx(`press-${k}.jsonl`, k), cwd })).out
  check("pressure: under 75% of the window is silent", p(140) === "")
  const first = p(160)
  check("pressure: past 75% asks for a checkpoint with a NEXT line", first.includes("before compaction") && first.includes("NEXT:") && first.includes("~160k of the 200k window"))
  check("pressure: asked once per cycle", !p(165).includes("before compaction"))
  check("pressure: the context falling back (a compaction) re-arms it", p(40) === "" && p(158).includes("before compaction"))
  check("pressure: no autoCompactWindow, no request", hook("post-tool-use.ts", post({ session_id: "s-press2", transcript_path: tx("press-x.jsonl", 900), cwd: tmp })).out === "")
  // a sidechain record is not the main thread's context
  const side = write("press-side.jsonl", [cmd("work-on"), usage(10), { ...usage(190), isSidechain: true }])
  check("pressure: a subagent's record is ignored", hook("post-tool-use.ts", post({ session_id: "s-press3", transcript_path: side, cwd: proj })).out === "")
}

// ---- session-start ----------------------------------------------------------------
const compacted = write("compacted.jsonl", [
  cmd("work-on"),
  call("t1", "Phase 1", "dossier at /w/W-014.md, branch feat/x"),
  result("t1"),
  call("t2", "stubs done", "bad phase name"),
  result("t2", true),
  call("t3", "Phase 4 — wave 1", "wave 1 verified, SHA abc123\nNEXT: launch wave 2 from /w/.agent-staging/payloads", "phase_checkpoint"),
  result("t3"),
  { type: "assistant", message: { role: "assistant", content: [{ type: "text", text: "mentions phase_checkpoint in prose" }] } },
])
const start = (over: object) =>
  JSON.stringify({ hook_event_name: "SessionStart", session_id: "s-orch", source: "compact", transcript_path: compacted, cwd: tmp, ...over })
r = hook("session-start.ts", start({}))
o = r.out ? json(r.out) : undefined
const ctx: string = o?.hookSpecificOutput?.additionalContext ?? ""
check("start: emits SessionStart additionalContext", r.code === 0 && o?.hookSpecificOutput?.hookEventName === "SessionStart")
check("start: the restore ends the checkpoints on the latest NEXT line", ctx.includes('## Resume here\n\nNEXT (from "Phase 4 — wave 1"): launch wave 2 from /w/.agent-staging/payloads'))
check("start: original task", ctx.includes("## Original task") && ctx.includes("W-014") && ctx.includes("work-on"))
check("start: summaries in order", ctx.indexOf("### Phase 1") !== -1 && ctx.indexOf("### Phase 1") < ctx.indexOf("### Phase 4 — wave 1") && ctx.includes("SHA abc123"))
check("start: a refused call is not restored", !ctx.includes("bad phase name"))
check("start: shared summary text", ctx.includes("## Completed phases (phase_checkpoint)"))
check("start: only on compact", hook("session-start.ts", start({ source: "startup" })).out === "")
{
  // later checkpoint results say "unchanged" for the phase's learned rules, so the restore brings the block back
  const proj = join(tmp, "rules-proj")
  mkdirSync(join(proj, "docs"), { recursive: true })
  writeFileSync(join(proj, "docs", "learned-rules.md"), "### LRN-0101: Wave rule\n<!-- phases: 4 -->\nbody\n\n### LRN-0102: Phase 7 rule\n<!-- phases: 7 -->\nbody\n")
  const c = json(hook("session-start.ts", start({ cwd: proj })).out)?.hookSpecificOutput?.additionalContext ?? ""
  check("start: restores the current phase's learned rules", c.includes("## Learned rules for Phase 4") && c.includes("LRN-0101 Wave rule") && !c.includes("LRN-0102"))
  check("start: no ledger, no rules block", !ctx.includes("Learned rules"))
}
check("start: no checkpoints, no output", hook("session-start.ts", start({ transcript_path: workOn })).out === "")
check("start: subagent no-op", hook("session-start.ts", start({ agent_id: "a1" })).out === "")
check("start: missing transcript fails open", (() => { const x = hook("session-start.ts", start({ transcript_path: join(tmp, "nope.jsonl") })); return x.code === 0 && x.out === "" })())
for (const bad of ["", "nope", "[]"]) {
  r = hook("session-start.ts", bad)
  check(`start: broken input ${JSON.stringify(bad)} fails open`, r.code === 0 && r.out === "")
}
// A large transcript is streamed: 60 MB of filler lines, the checkpoint at the end.
const filler = JSON.stringify({ type: "assistant", message: { role: "assistant", content: [{ type: "text", text: "x".repeat(2000) }] } }) + "\n"
const bigT = join(tmp, "huge.jsonl")
writeFileSync(bigT, JSON.stringify(cmd("work-on")) + "\n" + filler.repeat(30000) + JSON.stringify(call("z", "Phase 7 — round 1", "late")) + "\n")
const t0 = Date.now()
const huge = hook("session-start.ts", start({ transcript_path: bigT }))
check("start: 60 MB transcript streamed", huge.out.includes("### Phase 7 — round 1") && Date.now() - t0 < 4000)

// ---- session-start: the work in flight, and the build log --------------------------
const spawn = (id: string, name: string, input: object) => ({
  type: "assistant",
  message: { role: "assistant", content: [{ type: "tool_use", id, name, input }] },
})
const resultText = (id: string, text: string) => ({
  type: "user",
  message: { role: "user", content: [{ type: "tool_result", tool_use_id: id, content: text }] },
})
const notice = (text: string) => ({ type: "user", message: { role: "user", content: `<task-notification>${text}</task-notification>` } })
const proj = join(tmp, "proj")
const dossierDir = join(proj, ".discovery", "dossiers")
Bun.spawnSync(["mkdir", "-p", dossierDir])
const dossierFile = join(dossierDir, "W-014-flush.md")
writeFileSync(
  dossierFile,
  "---\nstatus: building\n---\n\n## Problem\n\nx\n\n## Build log\n\n" +
    Array.from({ length: 60 }, (_, i) => `- line ${i + 1} of the log`).join("\n") +
    "\n\n## Notes\n\n- not part of the log\n",
)
const midWave = write("mid-wave.jsonl", [
  cmd("work-on"),
  spawn("old", "Agent", { description: "before the checkpoint", subagent_type: "agentic-software-development:stub-materialiser", prompt: "p" }),
  resultText("old", "agentId: aold111 (for resuming)\nreport"),
  call("c1", "Phase 3", "contract committed"),
  result("c1"),
  spawn("s1", "Agent", { description: "P1 implementer", subagent_type: "agentic-software-development:implementer", prompt: "p" }),
  resultText("s1", "agentId: ab12cd34 (for resuming)\nRETURNED"),
  spawn("s2", "Agent", { description: "P2 implementer", subagent_type: "agentic-software-development:implementer", prompt: "p" }),
  resultText("s2", "Async agent launched successfully. agentId: ae56fa78"),
  spawn("s3", "Workflow", { name: "agentic-software-development:phase4-wave", args: [{ label: "P3" }] }),
  resultText("s3", JSON.stringify({ status: "async_launched", taskId: "wt9", runId: "run-77" })),
  spawn("s4", "Bash", { command: `python3 dossier_edit.py log ${dossierFile} 'x'` }),
  notice("<task-id>ae56fa78</task-id><status>completed</status>"),
])
r = hook("session-start.ts", start({ transcript_path: midWave, cwd: proj }))
o = r.out ? json(r.out) : undefined
const mid: string = o?.hookSpecificOutput?.additionalContext ?? ""
let restores = 1
check("flight: section present", mid.includes("## In flight since the last checkpoint (3)"))
check("flight: spawns before the checkpoint dropped", !mid.includes("before the checkpoint") && !mid.includes("aold111"))
check("flight: arrived agent with its ID", /"P1 implementer".*agent ab12cd34.*result arrived/.test(mid))
check("flight: background agent completed by its notification", /"P2 implementer".*agent ae56fa78.*result arrived/.test(mid))
check("flight: workflow run pending with run and task IDs", /Workflow "agentic-software-development:phase4-wave".*run run-77.*task wt9.*no result seen yet/.test(mid))
check("flight: build log tail, newest lines", mid.includes("## Build log, last lines") && mid.includes("line 60 of the log") && mid.includes("line 21 of the log") && !mid.includes("line 20 of the log"))
check("flight: build log stops at the next heading", !mid.includes("not part of the log"))
check("flight: checkpoints still restored", mid.includes("### Phase 3") && mid.includes("contract committed"))
check("flight: extras bounded to 6k", mid.length - mid.indexOf("## In flight") <= 6200)

// The dossier found by the /work-on ID alone (no path in the transcript), a pending spawn with no checkpoint.
const byId = write("by-id.jsonl", [cmd("work-on"), spawn("q1", "Task", { description: "UT-A", subagent_type: "agentic-software-development:unit-test-author", prompt: "p" })])
r = hook("session-start.ts", start({ transcript_path: byId, cwd: proj }))
restores++
o = r.out ? json(r.out) : undefined
const idCtx: string = o?.hookSpecificOutput?.additionalContext ?? ""
check("flight: no checkpoint but a spawn in flight still restores", idCtx.includes('"UT-A"') && idCtx.includes("no result seen yet"))
check("flight: dossier found from the /work-on ID", idCtx.includes("line 60 of the log"))

// A huge build log never blows the bound; a missing dossier just drops the section.
const hugeDossier = join(dossierDir, "W-099-big.md")
writeFileSync(hugeDossier, "## Build log\n\n" + Array.from({ length: 80 }, (_, i) => `- ${i} ${"y".repeat(1000)}`).join("\n") + "\n")
const bounded = write("bounded.jsonl", [cmd("work-on"), call("b1", "Phase 1", "s"), result("b1"), spawn("b2", "Bash", { command: `cat ${hugeDossier}` }), spawn("b3", "Agent", { description: "X", prompt: "p" })])
r = hook("session-start.ts", start({ transcript_path: bounded, cwd: proj }))
restores++
const bctx: string = (r.out ? json(r.out) : undefined)?.hookSpecificOutput?.additionalContext ?? ""
check("flight: huge build log bounded", bctx.length > 0 && bctx.length - bctx.indexOf("## In flight") <= 6200)
const gone = write("gone-dossier.jsonl", [cmd("work-on"), call("g1", "Phase 1", "s"), result("g1"), spawn("g2", "Bash", { command: "ls /nowhere/.discovery/dossiers/W-1.md" })])
r = hook("session-start.ts", start({ transcript_path: gone, cwd: join(tmp, "nowhere") }))
restores++
check("flight: missing dossier fails open", r.code === 0 && !r.out.includes("Build log, last lines") && r.out.includes("### Phase 1"))

// Both test authors look up an existing function's contract with code_item, mode contract only: never a body.
const navCall = (agent: string, tool: string, input: object) =>
  hook("pre-tool-use.ts", pre({ agent_id: "n1", agent_type: agent, tool_name: NAV + tool, tool_input: input })).out
for (const [label, agent] of [["unit author", UT], ["integration author", IT]] as const) {
  check(`nav: ${label} code_item mode contract allowed`, navCall(agent, "code_item", { path: "src/lib.rs", symbol: "Queue::flush", mode: "contract" }) === "")
  check(`nav: ${label} code_outline allowed`, navCall(agent, "code_outline", { path: "src/lib.rs" }) === "")
  const dflt = navCall(agent, "code_item", { path: "src/lib.rs", symbol: "Queue::flush" })
  check(`nav: ${label} code_item with no mode (default full) denied`, dflt.includes('"deny"') && dflt.includes("contract"))
  for (const mode of ["full", "members", "signature", "doc", "CONTRACT", ""]) {
    check(`nav: ${label} code_item mode ${JSON.stringify(mode)} denied`, navCall(agent, "code_item", { path: "src/lib.rs", symbol: "x", mode }).includes('"deny"'))
  }
  for (const tool of ["code_find", "code_callers", "code_search", "code_grep", "code_replace", "doc_section", "ref_section", "arch_find", "phase_checkpoint"]) {
    check(`nav: ${label} ${tool} denied`, navCall(agent, tool, { symbol: "x" }).includes('"deny"'))
  }
}
check("nav: another subagent keeps code_item full", navCall("agentic-software-development:implementer", "code_item", { path: "a.rs", symbol: "x", mode: "full" }) === "")
check("nav: the orchestrator keeps code_item full", hook("pre-tool-use.ts", pre({ tool_name: NAV + "code_item", tool_input: { path: "a.rs", symbol: "x" } })).out === "")

// ---- the log ----------------------------------------------------------------------
const lines = readFileSync(join(tmp, "agentic-software-development", "claude", "claude-hooks.log"), "utf8").trim().split("\n")
const count = (e: string) => lines.filter((l) => l.split(" ")[1] === e).length
check("log: timestamped, one line per event", lines.every((l) => /^\d{4}-\d\d-\d\dT[\d:.]+Z (refused|served|nudge|recorded|restored) \S+ /.test(l)))
check("log: refusals (six orchestrator less the cat that is now served, one a runner-style /plan session; seven blind-read; eight integration seal; three stateful reads; 32 nav limits of the two test authors; five Bash lookups the engine cannot serve, three of them mixed with a verdict script; two windowed Reads; three content Greps)", count("refused") === 68)
check("log: served lookups (the main session's, and the sub-agent's)", count("served") === 7)
check("log: nudges (two call-count, two pressure, one call-count in the pressure session; the chain test adds two call-count and eight lookup-chain hints)", count("nudge") === 15 && lines.filter((l) => l.endsWith(" lookup chain")).length === 8)
check("log: restores (the rules case adds one)", count("restored") === 3 + restores)
check("log: checkpoints recorded (the interactive one, the runner stage's two: a runner stage is an orchestrator now; the chain test's one)", count("recorded") === 4)

// ---- the read guard under the repository profile's nav.enforce (after the log counts above)
function preWith(profile: object, over: object) {
  const pf = join(tmp, `nav-profile-${Math.random().toString(36).slice(2)}.json`)
  writeFileSync(pf, JSON.stringify(profile))
  const p = Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "pre-tool-use.ts")], {
    stdin: new TextEncoder().encode(pre({ session_id: "s-nav", ...over })),
    env: { ...env, ASD_PROFILE: pf },
    stdout: "pipe",
    stderr: "pipe",
  })
  return p.stdout.toString().trim()
}
check("profile nav.enforce redirect: a big source read is denied as before", preWith({ nav: { enforce: "redirect" } }, { tool_input: { file_path: big } }).includes("code_outline"))
check("profile nav.enforce off: a big source read passes", preWith({ nav: { enforce: "off" } }, { tool_input: { file_path: big } }) === "")
check("profile nav.enforce off: a dossier read is still sent to dossier_edit", preWith({ nav: { enforce: "off" } }, {}).includes("dossier_edit.py section"))
check("profile nav.enforce surface: a file with no dossier being built passes", preWith({ nav: { enforce: "surface" } }, { tool_name: "Bash", tool_input: { command: `sed -n 1,9p ${big}` } }) === "")
// A repository whose build strips the doc comments: enforce redirect with contract surface enforces every parsed file,
// and what it says to do names no mode that needs a doc comment.
{
  const strip = { nav: { enforce: "redirect", contract: "surface" } }
  const whole = reasonOf(preWith(strip, { tool_input: { file_path: big } }))
  check("profile redirect + contract surface: a big source read is refused with the structural calls", whole.includes("code_outline") && !/mode `?(contract|doc)\b/.test(whole))
  const win = reasonOf(preWith(strip, { tool_name: "Read", tool_input: { file_path: big, offset: 5, limit: 10 } }))
  check("profile redirect + contract surface: a Read window gets the exact call", win.includes(`code_item with path ${big} and symbol "@5-14"`) && !/mode `?(contract|doc)\b/.test(win))
  const served = preWith(strip, { tool_name: "Bash", tool_input: { command: `sed -n 5,9p ${big}` } })
  check("profile redirect + contract surface: a Bash window is served through the engine", json(served).hookSpecificOutput.updatedInput.command.includes("code_nav.py' lines"))
  check("profile redirect + contract surface: a window the engine cannot serve is refused with the structural call", reasonOf(preWith(strip, { tool_name: "Bash", tool_input: { command: `awk 'NR>5' ${big}` } })).includes(`code_item with path ${big} and symbol "@N-M"`))
  check("profile enforce surface (as before): a file off the surface is neither refused nor served", preWith({ nav: { enforce: "surface", contract: "surface" } }, { tool_name: "Bash", tool_input: { command: `sed -n 5,9p ${big}` } }) === "")
}

console.log(fails.length ? "FAIL " + fails.join(" | ") : "PASS (all cases)")
process.exit(fails.length ? 1 : 0)
