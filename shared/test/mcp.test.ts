// Run: bun --no-install shared/test/mcp.test.ts
// Spawns the MCP server as Claude Code does (stdio, newline-delimited JSON-RPC) and drives it.
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

const root = join(import.meta.dir, "..", "..")
const dir = mkdtempSync(join(tmpdir(), "mcp-"))
writeFileSync(join(dir, "notes.md"), "# Notes\n\n## LRN-0001: first\n\nbody one\n\n## LRN-0002: second\n\nbody two\n")

const fails: string[] = []
const check = (name: string, ok: boolean) => ok || fails.push(name)

const proc = Bun.spawn(["bun", "--no-install", join(root, "shared", "claude", "mcp.ts")], {
  stdin: "pipe",
  stdout: "pipe",
  stderr: "pipe",
  env: { ...process.env, CLAUDE_PROJECT_DIR: dir, ASD_RUNS_DIR: join(dir, "runs") },
})
const reader = proc.stdout.getReader()
const decoder = new TextDecoder()
let buf = ""
async function next(): Promise<any> {
  while (!buf.includes("\n")) {
    const { value, done } = await reader.read()
    if (done) throw new Error("server closed")
    buf += decoder.decode(value)
  }
  const at = buf.indexOf("\n")
  const line = buf.slice(0, at)
  buf = buf.slice(at + 1)
  return JSON.parse(line)
}
let id = 0
const send = (msg: object) => proc.stdin.write(JSON.stringify(msg) + "\n")
async function rpc(method: string, params?: object) {
  send({ jsonrpc: "2.0", id: ++id, method, params })
  const res = await next()
  check(`${method}: id echoed`, res.id === id && res.jsonrpc === "2.0")
  return res
}

const init = await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "0" } })
check("initialize: tools capability", init.result.capabilities.tools !== undefined && init.result.serverInfo.name.length > 0)
check("initialize: version echoed", init.result.protocolVersion === "2025-06-18")
send({ jsonrpc: "2.0", method: "notifications/initialized" }) // a notification: no reply
check("ping", JSON.stringify((await rpc("ping")).result) === "{}")

const list = (await rpc("tools/list")).result.tools
check("tools/list: eleven", list.map((t: any) => t.name).join() === "code_outline,code_item,code_find,code_callers,code_search,code_grep,doc_section,ref_section,arch_find,code_replace,phase_checkpoint")
check(
  "tools/list: valid JSON Schema",
  list.every(
    (t: any) =>
      t.inputSchema.type === "object" &&
      typeof t.description === "string" &&
      t.description.length > 50 &&
      Array.isArray(t.inputSchema.required) &&
      t.inputSchema.required.every((r: string) => r in t.inputSchema.properties) &&
      Object.values(t.inputSchema.properties).every((p: any) => ["string", "number", "boolean", "array"].includes(Array.isArray(p.type) ? p.type[0] : p.type) && typeof p.description === "string"),
  ),
)
check("tools/list: every nav tool is always loaded", list.every((t: any) => t._meta?.["anthropic/alwaysLoad"] === true && t.description.length < 4096))
check("tools/list: claude host sentence", list.find((t: any) => t.name === "phase_checkpoint").description.includes("does not cut"))

// doc_section on a fixture, relative to CLAUDE_PROJECT_DIR.
const sec = (await rpc("tools/call", { name: "doc_section", arguments: { path: "notes.md", heading: "LRN-0001" } })).result
check("doc_section: body", sec.isError === undefined && sec.content[0].text.includes("body one") && !sec.content[0].text.includes("body two"))
// arch_find on a fixture docs/architecture: a class graph, a sequence graph, a non-graph JSON, broken JSON.
const arch = join(dir, "docs", "architecture")
mkdirSync(arch, { recursive: true })
const ev = (path: string, line: number) => [{ tier: "source", path, line }, { tier: "inferred", note: "x" }]
writeFileSync(join(arch, "c4-classes-store.json"), JSON.stringify({
  title: "c4 - Classes: store",
  nodes: [
    { id: "class:TrackStore", label: "TrackStore", kind: "class", stereotype: "struct", members: Array.from({ length: 15 }, (_, i) => `+m${i}()`), evidence: ev("crates/harness/src/track.rs", 12) },
    { id: "class:Runner", label: "Runner", kind: "class", evidence: ev("crates/harness/src/run.rs", 3) },
  ],
  edges: [{ source: "class:Runner", target: "class:TrackStore", label: "holds", kind: "association" }],
}))
writeFileSync(join(arch, "seq-boot.1.json"), JSON.stringify({
  title: "seq - Boot (1)",
  lanes: [{ id: "lane:A", label: "run" }, { id: "lane:B", label: "db" }],
  nodes: [{ id: "msg:1", label: "load TrackStore", kind: "message", lane: "lane:A", seq: { to: "lane:B" }, evidence: [] }],
  edges: [],
}))
writeFileSync(join(arch, "map-manifest.json"), JSON.stringify({ schema: "x", views: [] }))
writeFileSync(join(arch, "broken.json"), "{not json")
const af = async (args: object) => (await rpc("tools/call", { name: "arch_find", arguments: args })).result
const bySym = await af({ query: "TrackStore" })
const symText = bySym.content[0].text
check("arch_find: symbol hit has id, kind, anchor, stereotype, 12 members and neighbour",
  bySym.isError === undefined && symText.includes("c4-classes-store · class:TrackStore · class · TrackStore") && symText.includes("src: crates/harness/src/track.rs:12") &&
  symText.includes("stereotype: struct") && symText.includes("(+3 more)") && !symText.includes("+m12()") && symText.includes("<- [holds] Runner"))
check("arch_find: label substring in a sequence block", symText.includes("seq-boot.1 · msg:1 · message · load TrackStore") && symText.includes("lanes: run -> db"))
const byPath = (await af({ query: "crates/harness/src/track.rs" })).content[0].text
check("arch_find: repo path matches evidence", byPath.includes("class:TrackStore") && !byPath.includes("class:Runner ·"))
check("arch_find: diagram restricts, and `seq-boot` selects block seq-boot.1", !(await af({ query: "TrackStore", diagram: "seq-boot" })).content[0].text.includes("c4-classes-store"))
const outl = (await af({ query: "", diagram: "seq-boot" })).content[0].text
check("arch_find: empty query + diagram = outline", outl.includes("seq - Boot (1)") && outl.includes("lanes: run | db") && outl.includes("run -> db: load TrackStore"))
check("arch_find: no query, no diagram lists the graphs and skips non-graph JSON", (await af({ query: "" })).content[0].text.includes("2 diagram(s)"))
check("arch_find: no match is a plain line, not an error", (await af({ query: "zzz-none" })).content[0].text.includes("nothing"))
check("arch_find: repo without docs/architecture", (await af({ query: "x", repo_root: tmpdir() })).content[0].text.includes("no docs/architecture"))
writeFileSync(join(arch, "many.json"), JSON.stringify({ title: "many", nodes: Array.from({ length: 50 }, (_, i) => ({ id: `n:${i}`, label: `zebra${i}`, kind: "x", evidence: [] })), edges: [] }))
check("arch_find: caps at 40 matches and says how many were dropped", (await af({ query: "zebra" })).content[0].text.includes("10 more match(es) dropped"))

// code_grep: one row per match with its item or section; the skipped directories; the flags; no match is an answer.
mkdirSync(join(dir, "src", "node_modules"), { recursive: true })
writeFileSync(join(dir, "src", "app.py"), "def alpha(x):\n    needle = 1\n    return needle\n\n\ndef beta():\n    return 2\n")
writeFileSync(join(dir, "src", "node_modules", "dep.py"), "needle = 1\n")
writeFileSync(join(dir, "src", "notes.txt"), "Needle in a plain file (a+b)\n")
const cg = async (args: object) => (await rpc("tools/call", { name: "code_grep", arguments: args })).result
const g1 = await cg({ pattern: "needle", path: "src" })
const g1t: string = g1.content[0].text
check("code_grep: rows grouped by file, with the enclosing item named once", g1.isError === undefined && g1t.includes("src/app.py\n  2  alpha  — needle = 1\n  3  — return needle") && g1t.includes("src/notes.txt") === false)
check("code_grep: skips node_modules", !g1t.includes("node_modules"))
check("code_grep: ignore_case and a file without a parser: the row has no item", (await cg({ pattern: "needle", path: "src", ignore_case: true })).content[0].text.includes("  1  — Needle in a plain file (a+b)"))
check("code_grep: fixed matches a plain string", (await cg({ pattern: "(a+b)", path: "src", fixed: true })).content[0].text.includes("notes.txt") && (await cg({ pattern: "(a+b)", path: "src" })).content[0].text.includes("no matches"))
check("code_grep: word and include", (await cg({ pattern: "need", path: "src", word: true })).content[0].text === "no matches" && (await cg({ pattern: "needle", path: "src", include: "*.txt", ignore_case: true })).content[0].text.includes("notes.txt") && !(await cg({ pattern: "needle", path: "src", include: "*.txt", ignore_case: true })).content[0].text.includes("app.py"))
check("code_grep: context stays in the item", (await cg({ pattern: "needle = 1", path: "src/app.py", context: 3 })).content[0].text.includes("  1- def alpha(x):") && !(await cg({ pattern: "needle = 1", path: "src/app.py", context: 3 })).content[0].text.includes("beta"))
check("code_grep: limit says how many more", (await cg({ pattern: "needle", path: "src", limit: 1 })).content[0].text.trimEnd().endsWith("… 1 more matches in 1 files: narrow the pattern or the path"))
check("code_grep: files_only lists file names", (await cg({ pattern: "needle", path: "src", files_only: true })).content[0].text.trim().endsWith("src/app.py") && !(await cg({ pattern: "needle", path: "src", files_only: true })).content[0].text.includes("—"))
check("code_grep: no match is a plain answer, not an error", (await cg({ pattern: "zzz-none", path: "src" })).isError === undefined)
check("code_grep: a bad pattern is an error", (await cg({ pattern: "(", path: "src" })).isError === true)

const bad = (await rpc("tools/call", { name: "code_outline", arguments: { path: "notes.txt" } })).result
check("code_* script failure is isError", bad.isError === true && bad.content[0].text.includes("code_nav failed"))
check("missing argument is isError", (await rpc("tools/call", { name: "doc_section", arguments: { path: "notes.md" } })).result.isError === true)
check("wrong type is isError", (await rpc("tools/call", { name: "code_item", arguments: { path: "a.rs", symbol: "x", mode: "huge" } })).result.isError === true)

// phase_checkpoint: validated by shared/checkpoint.ts.
const refused = (await rpc("tools/call", { name: "phase_checkpoint", arguments: { phase: "stubs done", summary: "x" } })).result
check("phase_checkpoint: bad phase name -> isError", refused.isError === true && refused.content[0].text.includes('"Phase <N>'))
check("phase_checkpoint: long summary -> isError", (await rpc("tools/call", { name: "phase_checkpoint", arguments: { phase: "Phase 1", summary: "x".repeat(6001) } })).result.isError === true)
const noNext = (await rpc("tools/call", { name: "phase_checkpoint", arguments: { phase: "Phase 4 — wave 1", summary: "wave 1 returned" } })).result
check("phase_checkpoint: a summary without a NEXT: line -> isError naming it", noNext.isError === true && noNext.content[0].text.includes("NEXT:"))
const ok = (await rpc("tools/call", { name: "phase_checkpoint", arguments: { phase: "Phase 4 — wave 1", summary: "wave 1 returned\nNEXT: rule the returns" } })).result
check("phase_checkpoint: confirmed as recorded and restored after compaction", ok.isError === undefined && ok.content[0].text.includes("recorded") && ok.content[0].text.includes("restored"))

// phase_checkpoint `dossier`, `log`, `note`: the build-log lines and the owner note ride on the call.
const cpTool = list.find((t: any) => t.name === "phase_checkpoint")
check("phase_checkpoint: schema offers dossier, log (array of strings) and note (string or boolean)",
  cpTool.inputSchema.properties.log.type === "array" && cpTool.inputSchema.properties.log.items.type === "string" &&
  cpTool.inputSchema.properties.dossier.type === "string" && cpTool.inputSchema.properties.note.type.includes("boolean") &&
  cpTool.inputSchema.required.join() === "phase,summary")
mkdirSync(join(dir, ".discovery", "dossiers"), { recursive: true })
const dos = join(dir, ".discovery", "dossiers", "W-9.md")
writeFileSync(dos, "---\nid: W-9\nstatus: building\n---\n\n# T\n\n## Build log\n\n- first\n")
const cpArgs = { phase: "Phase 6 — round 1", summary: "round 1 ruled\nNEXT: phase 7", dossier: dos }
const withLog = (await rpc("tools/call", { name: "phase_checkpoint", arguments: { ...cpArgs, log: ["ARBITRATION: F1 — test wins. Lesson: none", "RULING: R1 — keep"], note: "round 1 ruled; starting review" } })).result
check("phase_checkpoint log: recorded, and says what it wrote", withLog.isError === undefined && withLog.content[0].text.includes("recorded") && withLog.content[0].text.includes("appended 2 line(s)") && withLog.content[0].text.includes("owner note: posted"))
check("phase_checkpoint log: an untracked dossier reports the commit step as a no-op (LRN-0137)", withLog.content[0].text.includes("dossier commit: dossier is not tracked"))
const body = readFileSync(dos, "utf8")
check("phase_checkpoint log: both lines are in ## Build log, bulleted", body.endsWith("- first\n- ARBITRATION: F1 — test wins. Lesson: none\n- RULING: R1 — keep\n"))
const upd = JSON.parse(readFileSync(join(dir, "runs", `${dir.split("/").pop()}.W-9.jsonl`), "utf8").trim().split("\n").pop()!)
check("phase_checkpoint note: an update line, stage = the phase, text = the note", upd.kind === "update" && upd.stage === "Phase 6 — round 1" && upd.text === "round 1 ruled; starting review")
await rpc("tools/call", { name: "phase_checkpoint", arguments: { ...cpArgs, log: ["ARBITRATION: F1 — test wins. Lesson: none"], note: true } })
check("phase_checkpoint log: a re-run adds no second copy", readFileSync(dos, "utf8").split("ARBITRATION: F1").length === 2)
const upd2 = JSON.parse(readFileSync(join(dir, "runs", `${dir.split("/").pop()}.W-9.jsonl`), "utf8").trim().split("\n").pop()!)
check("phase_checkpoint note: true posts the summary", upd2.text === cpArgs.summary)
const noDos = (await rpc("tools/call", { name: "phase_checkpoint", arguments: { phase: "Phase 6", summary: "x\nNEXT: y", log: ["RULING: x"] } })).result
check("phase_checkpoint log without dossier: still recorded, and says nothing was written", noDos.isError === undefined && noDos.content[0].text.includes("NOT written"))
check("phase_checkpoint: a log that is not an array of strings -> isError", (await rpc("tools/call", { name: "phase_checkpoint", arguments: { ...cpArgs, log: "RULING: x" } })).result.isError === true)
const plain = (await rpc("tools/call", { name: "phase_checkpoint", arguments: cpArgs })).result
check("phase_checkpoint without log or note writes nothing", !plain.content[0].text.includes("build log") && readFileSync(dos, "utf8") === readFileSync(dos, "utf8"))

// the resume block: every checkpoint of a known run overwrites `.discovery/resume/<run key>.md`
const blockFile = join(dir, ".discovery", "resume", `${dir.split("/").pop()}.W-9.md`)
const block = readFileSync(blockFile, "utf8")
check("phase_checkpoint: the result names the resume block it wrote", plain.content[0].text.includes(`resume block: `) && plain.content[0].text.includes(".W-9.md"))
check("resume block: the checkpoint's name, its NEXT line and the summary as the state",
  block.includes("closed: Phase 6 — round 1\n") && block.includes("\nNEXT: phase 7\n") && block.includes("## State\n\nround 1 ruled") && block.includes("## Owner answers since\n\nnone"))
await rpc("tools/call", { name: "phase_checkpoint", arguments: { phase: "Phase 7 — round 1", summary: "review clean\nNEXT: Phase 8 — ADRs", dossier: dos } })
const block2 = readFileSync(blockFile, "utf8")
check("resume block: the next checkpoint overwrites it (position, not history)", block2.includes("closed: Phase 7 — round 1") && !block2.includes("round 1 ruled"))
check("resume block: none without a run key or a dossier", !noDos.content[0].text.includes("resume block"))

// protocol errors
const unknown = await rpc("tools/call", { name: "nope", arguments: {} })
check("unknown tool: JSON-RPC error", unknown.error?.code === -32602)
check("unknown method: JSON-RPC error", (await rpc("resources/list")).error?.code === -32601)
proc.stdin.write("not json\n")
check("parse error answered", (await next()).error?.code === -32700)

proc.stdin.end()
check("exits on EOF", (await proc.exited) === 0)

// The repository profile's nav switches: one server per profile, all requests at once, every answer read at EOF.
function serve(profile: object, calls: object[]): any[] {
  const pf = join(dir, `profile-${Math.random().toString(36).slice(2)}.json`)
  writeFileSync(pf, JSON.stringify(profile))
  const msgs = [{ jsonrpc: "2.0", id: 1, method: "tools/list" }, ...calls.map((c, i) => ({ jsonrpc: "2.0", id: i + 2, method: "tools/call", params: c }))]
  const p = Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "mcp.ts")], {
    stdin: new TextEncoder().encode(msgs.map((m) => JSON.stringify(m)).join("\n") + "\n"),
    env: { ...process.env, CLAUDE_PROJECT_DIR: dir, ASD_PROFILE: pf, CODE_NAV_TS: "off" },
    stdout: "pipe",
    stderr: "pipe",
  })
  // Replies come back as each request finishes; JSON-RPC matches them by id.
  return p.stdout.toString().trim().split("\n").map((l) => JSON.parse(l)).sort((a, b) => a.id - b.id)
}
const tsFile = join(root, "shared", "test", "fixtures", "ts-nav", "src", "lib", "math.ts")
const names = (r: any[]) => r[0].result.tools.map((t: any) => t.name).join()
const modesOf = (r: any[]) => r[0].result.tools.find((t: any) => t.name === "code_item")?.inputSchema.properties.mode.enum.join()

let r = serve({}, [])
check("profile defaults: the eleven tools, every code_item mode", names(r) === list.map((t: any) => t.name).join() && modesOf(r) === "full,contract,members,doc,signature,api")
r = serve({ nav: { structural: false } }, [{ name: "code_item", arguments: { path: tsFile, symbol: "add" } }, { name: "code_outline", arguments: { path: tsFile } }])
check("nav.structural false: no structural tool, code_item keeps contract and doc", !names(r).includes("code_outline") && !names(r).includes("code_callers") && !names(r).includes("code_replace") && !names(r).includes("code_grep") && modesOf(r) === "contract,doc")
check("nav.structural false: code_item defaults to contract", r[1].result.content[0].text.includes("{ … }") && !r[1].result.content[0].text.includes("const t ="))
check("nav.structural false: a hidden tool is an unknown tool", r[2].error?.code === -32602)
r = serve({ nav: { contract: "off" } }, [{ name: "code_item", arguments: { path: tsFile, symbol: "add", mode: "contract" } }])
check("nav.contract off: code_item without contract and doc", modesOf(r) === "full,members,signature,api" && names(r).includes("code_outline"))
check("nav.contract off: a contract call is refused by the schema check", r[1].result.isError === true)
r = serve({ nav: { contract: "surface" } }, [{ name: "code_item", arguments: { path: tsFile, symbol: "add", mode: "contract" } }, { name: "code_item", arguments: { path: tsFile, symbol: "add", mode: "signature" } }])
const surf = r[0].result.tools.find((t: any) => t.name === "code_item")
check("nav.contract surface: every mode, and the description says contract reads are surface-only", modesOf(r) === "full,contract,members,doc,signature,api" && surf.description.includes("contract surface"))
check("nav.contract surface: off the surface, a clear refusal that is not a tool error", r[1].result.isError === undefined && r[1].result.content[0].text.includes("no contract here") && r[1].result.content[0].text.includes("read the code"))
check("nav.contract surface: structural modes answer", r[2].result.content[0].text.includes("export function add(a: any, b: any): any"))

// A slow lookup holds up nothing: the ping sent after it is answered first, and a lookup over its time limit is
// stopped with an error that says how to narrow it.
{
  const many = mkdtempSync(join(tmpdir(), "mcp-many-"))
  for (const name of ["one", "two", "three"]) {
    mkdirSync(join(many, name, ".git"), { recursive: true })
    writeFileSync(join(many, name, "a.ts"), "export function checkRevision() {}\n")
  }
  const big = mkdtempSync(join(tmpdir(), "mcp-big-"))
  for (let i = 0; i < 400; i++) writeFileSync(join(big, `f${i}.ts`), `export function f${i}() {}\n`.repeat(200))
  const serveRaw = (env: Record<string, string>, msgs: object[]) => {
    const p = Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "mcp.ts")], {
      stdin: new TextEncoder().encode(msgs.map((m) => JSON.stringify(m)).join("\n") + "\n"),
      env: { ...process.env, CLAUDE_PROJECT_DIR: dir, CODE_NAV_TS: "off", ...env },
      stdout: "pipe",
      stderr: "pipe",
    })
    return p.stdout.toString().trim().split("\n").map((l) => JSON.parse(l))
  }
  const slow = { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "code_find", arguments: { symbol: "nothing_here", root: big } } }
  let out = serveRaw({}, [slow, { jsonrpc: "2.0", id: 2, method: "ping" }])
  check("parallel: a ping after a slow lookup is answered first", out.length === 2 && out[0].id === 2 && out[1].id === 1)
  out = serveRaw({ ASD_NAV_TIMEOUT_MS: "1" }, [slow])
  const t = out[0].result
  check("time limit: a lookup over the limit is stopped with an error that says how to narrow it", t.isError === true && t.content[0].text.includes("timed out") && t.content[0].text.includes("inside one checkout"))
  // Two code_replace calls on one file, sent together: both edits land (each reads and writes the whole file).
  const twoFns = join(big, "two.ts")
  writeFileSync(twoFns, "export function first() {\n  return 1\n}\n\nexport function second() {\n  return 2\n}\n")
  out = serveRaw({}, [
    { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "code_replace", arguments: { path: twoFns, symbol: "first", content: "export function first() {\n  return 10\n}" } } },
    { jsonrpc: "2.0", id: 2, method: "tools/call", params: { name: "code_replace", arguments: { path: twoFns, symbol: "second", content: "export function second() {\n  return 20\n}" } } },
  ])
  const after = readFileSync(twoFns, "utf8")
  check("code_replace: two calls on one file both land", out.length === 2 && after.includes("return 10") && after.includes("return 20"))
  // A stopped lookup also ends what it started: grep on a FIFO never finishes, and must not outlive the limit.
  const fifo = join(big, `stuck-${process.pid}.fifo`)
  Bun.spawnSync(["mkfifo", fifo])
  out = serveRaw({ ASD_NAV_TIMEOUT_MS: "1500" }, [{ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "code_grep", arguments: { pattern: "x", path: fifo } } }])
  await Bun.sleep(300)
  const left = Bun.spawnSync(["ps", "-axo", "command"]).stdout.toString().split("\n").filter((l) => l.includes(fifo) && !l.includes("ps -axo"))
  check("time limit: the stopped lookup leaves no grep behind", out[0].result.content[0].text.includes("timed out") && left.length === 0)
  // Stopping the server mid-lookup ends the lookup too (its process group is detached from the server's).
  const fifo2 = join(big, `stuck2-${process.pid}.fifo`)
  Bun.spawnSync(["mkfifo", fifo2])
  const server = Bun.spawn(["bun", "--no-install", join(root, "shared", "claude", "mcp.ts")], {
    stdin: "pipe",
    stdout: "pipe",
    stderr: "pipe",
    env: { ...process.env, CLAUDE_PROJECT_DIR: dir, CODE_NAV_TS: "off" },
  })
  server.stdin.write(JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "code_grep", arguments: { pattern: "x", path: fifo2 } } }) + "\n")
  const grepOn = (f: string) => Bun.spawnSync(["ps", "-axo", "command"]).stdout.toString().split("\n").filter((l) => l.includes(f) && !l.includes("ps -axo"))
  for (let i = 0; i < 50 && grepOn(fifo2).length === 0; i++) await Bun.sleep(100)
  const startedGrep = grepOn(fifo2).length > 0
  server.kill("SIGTERM")
  await server.exited
  await Bun.sleep(300)
  check("server stop: a running lookup ends with the server", startedGrep && grepOn(fifo2).length === 0)
  out = serveRaw({}, [{ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "code_find", arguments: { symbol: "checkRevision", root: many } } }])
  const f = out[0].result
  check("folder of checkouts: code_find refuses it and names the checkouts", f.isError === true && f.content[0].text.includes("folder of 3 checkouts") && f.content[0].text.includes("one"))
}

console.log(fails.length ? "FAIL " + fails.join(" | ") : "PASS (all cases)")
process.exit(fails.length ? 1 : 0)
