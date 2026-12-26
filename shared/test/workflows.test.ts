// Run: bun --no-install shared/test/workflows.test.ts
// The plugin's dynamic workflows (workflows/*.js): each must parse as a workflow script, carry
// a pure-literal `export const meta`, touch nothing the runtime forbids, and — run against a
// stubbed runtime with a fake `agent` — return the compact shape the orchestrator reads.
import { createHash } from "node:crypto"
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

const dir = join(import.meta.dir, "..", "..", "workflows")
const fails: string[] = []
const check = (name: string, ok: boolean, detail = "") => ok || fails.push(detail ? name + ": " + detail : name)

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor as new (...a: string[]) => (...v: unknown[]) => Promise<unknown>

// The meta literal: the object after `export const meta =`, up to its balanced close.
function metaLiteral(src: string): string | undefined {
  const m = /^export const meta = /.exec(src)
  if (!m) return undefined
  let depth = 0
  let quote = ""
  for (let i = m[0].length; i < src.length; i++) {
    const c = src[i]
    if (quote) {
      if (c === "\\") i++
      else if (c === quote) quote = ""
    } else if (c === "'" || c === '"') quote = c
    else if (c === "{" || c === "[") depth++
    else if (c === "}" || c === "]") {
      depth--
      if (depth === 0) return src.slice(m[0].length, i + 1)
    }
  }
  return undefined
}

// Pure: strings, braces, brackets, commas, colons and bare keys only — no value that is an
// identifier, call, spread, template, arrow, or arithmetic.
function isPureLiteral(lit: string): boolean {
  if (lit.includes("`")) return false
  const bare = lit.replace(/'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"/g, '""')
  return /^(?:[\s{}\[\],:]|""|[A-Za-z_$][\w$]*(?=\s*:))+$/.test(bare)
}

type Opts = { agentType?: string; label?: string; model?: string; schema?: unknown; phase?: string }

async function run(src: string, args: unknown, fake: (prompt: string, opts: Opts) => unknown) {
  const body = src.replace(/^export const meta = /, "const meta = ")
  const logs: string[] = []
  const calls: { prompt: string; opts: Opts }[] = []
  const agent = async (prompt: string, opts: Opts = {}) => {
    calls.push({ prompt, opts })
    // The wave's one verifier wrapper (verify_wave.py): answer each section as the per-item verifier
    // would have been asked, so a fake only needs to know the one-return command.
    if (!opts.agentType && prompt.includes("scripts/verify_wave.py") && prompt.includes("`RESULT {json}`")) {
      const root = /python3 '([^']*)\/scripts\/verify_wave\.py'/.exec(prompt)![1]
      const spec = prompt.slice(prompt.indexOf("=== SPEC BEGIN ===\n") + 19, prompt.lastIndexOf("\n=== SPEC END ==="))
      const results: unknown[] = []
      for (const m of spec.matchAll(/^@@ASD-RETURN (.*)\n([\s\S]*?)^@@ASD-END$/gm)) {
        const meta = JSON.parse(m[1])
        const quote = (v: string) => "'" + v.replace(/'/g, "'\\''") + "'"
        const one = "python3 " + quote(root + "/scripts/verify_return.py") + " " + meta.argv.map((a: string) => (/^--[a-z][a-z0-9-]*$/.test(a) ? a : quote(a))).join(" ") + (meta.nobody ? "\nThe agent returned no report." : "")
        calls.push({ prompt: one, opts: { model: "haiku", schema: {} } })
        const r: any = await fake(one, { model: "haiku", schema: {} })
        if (r) results.push({ label: meta.label, ...r })
      }
      return { results }
    }
    return fake(prompt, opts)
  }
  // pipeline: each item flows through the stages on its own; a null stops that item.
  const pipeline = (items: unknown[], ...stages: ((v: any, item?: any, i?: number) => unknown)[]) =>
    Promise.all(
      items.map(async (item, i) => {
        let v: unknown = item
        for (const stage of stages) {
          v = await stage(v, item, i)
          if (v == null) return null
        }
        return v
      }),
    )
  const parallel = (thunks: (() => unknown)[]) => Promise.all(thunks.map((t) => t()))
  const fn = new AsyncFunction("agent", "parallel", "pipeline", "phase", "log", "args", body)
  const result = await fn(agent, parallel, pipeline, () => {}, (m: string) => logs.push(m), args)
  return { result: result as any, calls, logs }
}

const files = readdirSync(dir).filter((f) => f.endsWith(".js"))
check("workflows: phase4-wave and phase7-review ship", files.includes("phase4-wave.js") && files.includes("phase7-review.js"))

for (const file of files) {
  const src = readFileSync(join(dir, file), "utf8")
  const lit = metaLiteral(src)
  check(`${file}: starts with export const meta`, lit !== undefined)
  if (lit === undefined) continue
  check(`${file}: meta is a pure literal`, isPureLiteral(lit))
  const meta = new Function(`return (${lit})`)() as { name: string; description: string; phases?: { title: string }[] }
  check(`${file}: meta has name and description`, typeof meta.name === "string" && meta.name !== "" && typeof meta.description === "string" && meta.description !== "")
  check(`${file}: name matches the file`, file === `${meta.name}.js`)
  check(`${file}: phases are {title}`, (meta.phases ?? []).every((p) => typeof p.title === "string"))
  check(`${file}: nothing the runtime forbids`, !/\bDate\.now\b|\bMath\.random\b|new Date\(\s*\)|\bimport\s*\(|\brequire\s*\(|\bprocess\.|\bBun\./.test(src))
  check(`${file}: no import statement`, !/^\s*import\s/m.test(src))
  let parsed = true
  try {
    new AsyncFunction("agent", "parallel", "pipeline", "phase", "log", "args", src.replace(/^export const meta = /, "const meta = "))
  } catch {
    parsed = false
  }
  check(`${file}: parses as a script body`, parsed)
}

// The sum the Python side computes, so the two are compared rather than copied.
const textSum = (text: string): string => {
  const code = "import sys; sys.path.insert(0, sys.argv[1]); from verify_return import text_sum; print(text_sum(sys.stdin.buffer.read().decode('utf-8')))"
  return Bun.spawnSync(["python3", "-c", code, join(dir, "..", "scripts")], { stdin: new TextEncoder().encode(text), stdout: "pipe" }).stdout.toString().trim()
}

// ---- the manifest form of args: the real script output, relayed by a fake agent --------
{
  const tmp = mkdtempSync(join(tmpdir(), "wf-args-"))
  const staging = join(tmp, ".agent-staging")
  mkdirSync(staging)
  const payload = (name: string, body: string) => {
    const path = join(staging, name)
    writeFileSync(path, body)
    return { payloadPath: path, payloadSha256: createHash("sha256").update(body).digest("hex") }
  }
  const pluginRoot = join(dir, "..")
  const relay = (prompt: string) => {
    const command = prompt.split("\n")[1]
    return JSON.parse(Bun.spawnSync(["bash", "-c", command], { stdout: "pipe" }).stdout.toString())
  }
  const manifest = (name: string, items: object[]) => {
    const path = join(staging, name)
    writeFileSync(path, JSON.stringify(items))
    return { manifest: path, pluginRoot }
  }
  const ok = { verdict: "clean", flags: [], returned_line: "r" }
  // non-ASCII, a quote, a control character and a nested list: what two JSON writers can disagree on
  const odd = 'é 😀 "q" \\ \u2028 \t\n'
  const waveArgs = manifest("wave.json", [
    { agentType: "agentic-software-development:implementer", label: "P1 " + odd, root: tmp, branch: "b", base: "c", owned: "a.py", kind: "implementer", ...payload("P1.md", "one\n") },
  ])
  const reviewArgs = manifest("review.json", [
    { lens: "reuse", label: "r2 reuse", round: 2, shard: 2, rest: true, footprint: ["src/é.py"], reportDir: join(staging, "reviews"), ...payload("R.md", "two\n") },
  ])
  const sources = [["phase4-wave", waveArgs, "Done."], ["phase7-review", reviewArgs, { verdict: "PASS", crs: [], unreached: [], notes: "", document: "d", payload_last: "x" }]] as const
  for (const [name, form, said] of sources) {
    const src = readFileSync(join(dir, name + ".js"), "utf8")
    const fake = (p: string, o: Opts) => (o.label === "args" ? relay(p) : o.agentType ? said : o.phase === "Keep" ? { written: [] } : ok)
    const good = await run(src, form, fake)
    check(`${name}: a manifest is turned into items by one haiku relay and spawns them`, good.calls[0].opts.model === "haiku" && good.calls[0].prompt.includes("--emit-args")
      && good.calls.filter((c) => c.opts.label === "args").length === 1 && good.calls.some((c) => c.opts.agentType && c.prompt.includes(staging)) && good.logs.every((l) => !l.startsWith("args relay")), JSON.stringify(good.result).slice(0, 300))
    const asText = await run(src, JSON.stringify(form), fake)
    check(`${name}: the manifest form as a JSON string is parsed`, asText.calls.some((c) => c.opts.agentType))
    let tries = 0
    const once = await run(src, form, (p, o) => {
      if (o.label !== "args") return fake(p, o)
      const out = relay(p)
      if (++tries === 1) out.items[0].label += "x"
      return out
    })
    check(`${name}: a relay that does not match its sum is asked once more`, tries === 2 && once.calls.some((c) => c.opts.agentType) && once.logs.some((l) => l.startsWith("args relay 1 of 2")))
    const wrong = await run(src, form, (p, o) => (o.label === "args" ? { ...relay(p), sum: "1:00000000" } : fake(p, o)))
    check(`${name}: two bad relays refuse the launch, nothing spawned`, wrong.result[0].verdict === "died" && wrong.calls.length === 2 && JSON.stringify(wrong.result).includes("did not match its sum"))
    const failed = await run(src, { manifest: join(staging, "none.txt"), pluginRoot }, fake)
    check(`${name}: a script error is reported without a retry`, failed.calls.length === 1 && JSON.stringify(failed.result).includes("--emit-args: "))
    const noRoot = await run(src, { manifest: "/elsewhere/w.txt", pluginRoot }, fake)
    check(`${name}: a manifest outside .agent-staging needs root`, noRoot.calls.length === 0 && noRoot.result[0].verdict === "died")
  }
  // two implementers of one tree named by a manifest run one after another, like explicit items
  const fixArgs = manifest("fix.json", ["F1", "F2"].map((label) => (
    { agentType: "agentic-software-development:implementer", label, root: label === "F1" ? tmp : tmp + "/", branch: "b", base: "c", owned: label + ".py", kind: "implementer", mode: "fix", ...payload(label + ".md", label + "\n") })))
  const order: string[] = []
  const chained = await run(readFileSync(join(dir, "phase4-wave.js"), "utf8"), fixArgs, async (p, o) => {
    if (o.label === "args") return relay(p)
    if (!o.agentType) { order.push("verify " + /--agent '(F\d)'/.exec(p)![1]); return { ...ok, saved: true } }
    order.push("start " + o.label)
    await new Promise((done) => setTimeout(done, 20))
    order.push("end " + o.label)
    return "Done."
  })
  check("phase4-wave: implementers of one root from a manifest never run at once, each verified before the next",
    order.join() === "start F1,end F1,verify F1,start F2,end F2,verify F2" && chained.result.every((x: any) => x.verdict === "clean"), order.join())
  const review7 = readFileSync(join(dir, "phase7-review.js"), "utf8")
  const withDossier = await run(review7, { ...reviewArgs, dossier: "/d/W.md" }, (p, o) => (o.label === "args" ? relay(p) : o.agentType ? sources[1][2] : { written: [] }))
  check("phase7-review: the manifest form sets pluginRoot and dossier on every item", withDossier.calls.some((c) => c.prompt.includes('"log":{"dossier":"/d/W.md"')))
  rmSync(tmp, { recursive: true, force: true })
}

// ---- phase4-wave, against a fake runtime ---------------------------------------------
const wave = readFileSync(join(dir, "phase4-wave.js"), "utf8")
const item = (label: string, over: object = {}) => ({
  agentType: "agentic-software-development:implementer",
  label,
  payloadPath: `/wt/${label}/.agent-staging/payloads/${label}.md`,
  payloadSha256: `sha-${label}`,
  root: `/wt/${label}`,
  branch: `feat/x-${label}`,
  base: "abc123",
  owned: ["src/" + label + ".rs"],
  kind: "implementer",
  pluginRoot: "/plugin",
  ...over,
})
const reports: Record<string, string | null> = {
  P1: "Done.\nNOTICED: none\nTOUCHED_BEYOND: none",
  P2: "UT blocked.\nGAP: the contract does not say what flush returns on an empty window\nNOTICED: none",
  P3: null,
  P4: "CONTRACT-CHANGE: flush(x) must take &mut self\nI stopped.",
}
const fakeWave = (prompt: string, opts: Opts) => {
  if (opts.agentType) return reports[opts.label as string] ?? null
  // the verifier: answer from the command it was given
  check("wave: verifier is cheap", opts.model === "haiku" && !!opts.schema)
  const label = /--agent '([^']+)'/.exec(prompt)?.[1] ?? "?"
  return {
    verdict: label === "P1" ? "clean" : "flagged",
    flags: label === "P1" ? [] : ["no-commits"],
    returned_line: `${label} RETURNED: abc on feat/x-${label}`,
  }
}
{
  const { result, calls } = await run(wave, [item("P1"), item("P2", { agentType: "agentic-software-development:unit-test-author", kind: "unit-test-author" }), item("P3"), item("P4")], fakeWave)
  const by = (l: string) => result.find((r: any) => r.label === l)
  check("wave: one compact entry per item, in order", Array.isArray(result) && result.map((r: any) => r.label).join() === "P1,P2,P3,P4")
  check("wave: entry shape", result.every((r: any) => ["label", "verdict", "flags", "returned_line", "report_excerpt", "report_path"].every((k) => k in r) && Array.isArray(r.flags)))
  check("wave: spawns carry agentType, label and the payload pointer", calls.filter((c) => c.opts.agentType).length === 4 && calls.some((c) => c.opts.label === "P2" && c.opts.agentType === "agentic-software-development:unit-test-author" && c.prompt.includes("\nPAYLOAD_FILE: /wt/P2/.agent-staging/payloads/P2.md\nPAYLOAD_SHA256: sha-P2")))
  check("wave: a spawn prompt is small (the payload stays in its file)", calls.filter((c) => c.opts.agentType).every((c) => c.prompt.length < 1000))
  check("wave: every spawn asks for the payload's last line (#257)", calls.filter((c) => c.opts.agentType).every((c) => c.prompt.includes("PAYLOAD-LAST:") && c.prompt.includes("offset and limit, 120 lines")))
  check("wave: clean return", by("P1").verdict === "clean" && by("P1").flags.length === 0 && by("P1").returned_line.startsWith("P1 RETURNED") && by("P1").report_path.endsWith("/wt/P1/.agent-staging/reports/P1.txt"))
  check("wave: GAP line passes through verbatim and flags the item", by("P2").verdict === "flagged" && by("P2").flags.includes("gap") && by("P2").report_excerpt.includes("GAP: the contract does not say what flush returns on an empty window"))
  check("wave: CONTRACT-CHANGE passes through", by("P4").flags.includes("contract-change") && by("P4").report_excerpt.startsWith("CONTRACT-CHANGE: flush(x) must take &mut self"))
  check("wave: a null agent result is 'died' and the tree is still checked", by("P3").verdict === "died" && by("P3").flags.includes("no-report") && by("P3").report_path === "" && calls.some((c) => c.opts.model === "haiku" && c.prompt.includes("--agent 'P3'") && c.prompt.includes("returned no report")))
  check("wave: excerpt bounded", result.every((r: any) => r.report_excerpt.length <= 600))
  check("wave: never writes the log", calls.every((c) => !c.prompt.includes("--log ")))
  check("wave: the verifier command runs in an item worktree, never the start directory (#864)", calls.filter((c) => c.prompt.includes("scripts/verify_wave.py") && !c.opts.agentType).every((c) => /cd '\/wt\/P\d' && python3 '\/plugin\/scripts\/verify_wave\.py'/.test(c.prompt)))
  check("wave: verifier runs the plugin's verify_return.py with the paths given", calls.some((c) => c.prompt.includes("python3 '/plugin/scripts/verify_return.py' --root '/wt/P1' --branch 'feat/x-P1' --base 'abc123' --payload '/wt/P1/.agent-staging/payloads/P1.md' --payload-sha256 'sha-P1' --print-line --agent 'P1' --owned 'src/P1.rs'") && c.prompt.includes("--report '/wt/P1/.agent-staging/reports/P1.txt' --kind 'implementer'")))
}
{
  // With the dossier, the verify step logs the NOTICED lines; without it, the commands are as before.
  const items = [item("P1", { noticed: ["src/a.ts:4"] }), item("P2", { agentType: "agentic-software-development:unit-test-author", kind: "unit-test-author" }), item("P3")]
  const fake = (prompt: string, opts: Opts) => {
    if (opts.agentType) return reports[opts.label as string] ?? null
    return { verdict: "clean", flags: [], returned_line: "RETURNED: abc", ...(prompt.includes("--log-noticed") ? { logged: "build log: 1 line(s) written" } : {}) }
  }
  const { result, calls } = await run(wave, { pluginRoot: "/plugin", items, dossier: "/wt/W-1.md" }, fake)
  const commands = calls.filter((c) => !c.opts.agentType && c.prompt.startsWith("python3 "))
  const of = (l: string) => commands.find((c) => c.prompt.includes("--agent '" + l + "'"))!.prompt
  check("wave: with a dossier every returned report is logged by the verifier", ["P1", "P2"].every((l) => of(l).includes("--log-noticed '/wt/W-1.md'")) && !of("P3").includes("--log-noticed"))
  check("wave: a fix item's NOTICED places reach the verifier", of("P1").includes("--noticed-fixed 'src/a.ts:4'") && !of("P2").includes("--noticed-fixed"))
  check("wave: the result says what was logged", result[0].logged === "build log: 1 line(s) written" && result[1].logged !== undefined && !("logged" in result[2]))
  const bare = await run(wave, items, fake)
  check("wave: without a dossier nothing is logged and the result is unchanged", bare.calls.every((c) => !c.prompt.includes("--log-noticed") && !c.prompt.includes("--noticed-fixed")) && bare.result.every((r: any) => !("logged" in r)))
  const own = await run(wave, [item("P1", { dossier: "/wt/W-2.md" })], fake)
  check("wave: an item may name the dossier itself", own.calls.some((c) => c.prompt.includes("--log-noticed '/wt/W-2.md'")))
}
{
  // Every payload is spawned at once: no admission step gates a spawn, and a wave is never partial.
  const order: string[] = []
  const fake = (prompt: string, opts: Opts) => {
    if (opts.agentType) { order.push("spawn " + opts.label); return "Done.\nNOTICED: none" }
    order.push("verify " + String(opts.label))
    return { verdict: "clean", flags: [], returned_line: "RETURNED: abc on feat/x" }
  }
  const { result, calls } = await run(wave, { pluginRoot: "/plugin", items: [item("P1"), item("P2"), item("P3")] }, fake)
  const lastSpawn = Math.max(...order.map((o, i) => (o.startsWith("spawn ") ? i : -1)))
  const firstVerify = order.findIndex((o) => o.startsWith("verify "))
  check("spawn: every payload is spawned before the wave is verified", order.filter((o) => o.startsWith("spawn ")).length === 3 && lastSpawn < firstVerify)
  check("spawn: no wrapper asks prepare_wave.py for a slot", calls.every((c) => !c.prompt.includes("prepare_wave.py") && !String(c.opts.label).startsWith("admit")))
  check("spawn: every result comes back", result.length === 3)
  // admission args and slot fields are gone: a stray `slot` is ignored, never a reason to refuse or to release
  const stray = await run(wave, { pluginRoot: "/plugin", items: [item("P1", { slot: 1 })] }, fake)
  check("spawn: a leftover slot field neither refuses nor releases", stray.result[0].verdict === "clean" && stray.calls.every((c) => !c.prompt.includes("--release")))
}
{
  // #229: a line that reports there is no gap is no gap, in every prefix and case; a real one still flags
  const none = ["GAP: none", "- GAP: None.", "* CONTRACT-CHANGE: none", "> GAP:  NONE", "CONTRACT-CHANGE: none;"].join("\n")
  const quiet = await run(wave, [item("P1")], (p, o) => (o.agentType ? "Done.\n" + none : { verdict: "clean", flags: [], returned_line: "P1 RETURNED: x" }))
  check("wave: GAP: none / CONTRACT-CHANGE: none raise no flag", quiet.result[0].flags.length === 0 && quiet.result[0].verdict === "clean", JSON.stringify(quiet.result[0]))
  const real = await run(wave, [item("P1")], (p, o) => (o.agentType ? "- GAP: nonexistent field\n> CONTRACT-CHANGE: none" : { verdict: "clean", flags: [], returned_line: "P1 RETURNED: x" }))
  check("wave: a real GAP still flags, behind a prefix", real.result[0].flags.includes("gap") && !real.result[0].flags.includes("contract-change"))
  const { gatedKind } = await import("../claude/progress.ts")
  const lines = ["GAP: none", "- GAP: None.", "* CONTRACT-CHANGE: none", "> GAP: missing x", "* CONTRACT-CHANGE: f takes &mut self", "GAP: nonexistent", "GAP:", "NOTICED: GAP: x"]
  // #360: a sentence after `none` is still no gap; `nonexistent ...` and `none of ...` still are
  const sentence = ["GAP: none. Every criterion routed to IT has a test.", "GAP: nonexistent member Foo", "GAP: none of the members is specified"]
  check("gap rule: a sentence after GAP: none is no gap (hook)", sentence.map(gatedKind).join() === ",gap,gap", sentence.map(gatedKind).join())
  const sq = await run(wave, [item("P1")], (p, o) => (o.agentType ? "GAP: none. Every criterion has a test.\nNOTICED: x" : { verdict: "clean", flags: [], returned_line: "P1 RETURNED: x" }))
  check("wave: GAP: none followed by a sentence raises no flag", sq.result[0].flags.length === 0, JSON.stringify(sq.result[0]))
  const sr = await run(wave, [item("P1")], (p, o) => (o.agentType ? "GAP: nonexistent member Foo" : { verdict: "clean", flags: [], returned_line: "P1 RETURNED: x" }))
  check("wave: GAP: nonexistent member still flags", sr.result[0].flags.includes("gap"))
  check("gap rule: the hook and the wave agree", lines.map(gatedKind).join() === ",,,gap,contract-change,gap,gap,", lines.map(gatedKind).join())
}
{
  // a long GAP block is cut at 600 with a pointer to the file
  const long = Array.from({ length: 30 }, (_, i) => `GAP: line ${i} ${"z".repeat(40)}`).join("\n")
  const { result } = await run(wave, [item("P1")], (p, o) => (o.agentType ? long : { verdict: "clean", flags: [], returned_line: "P1 RETURNED: x" }))
  check("wave: long GAP block bounded with a pointer", result[0].report_excerpt.length <= 600 && result[0].report_excerpt.includes("read report_path"))
  // a verifier that dies after the agent returned
  const dead = await run(wave, [item("P1")], (p, o) => (o.agentType ? "ok" : null))
  check("wave: dead verifier flags the return, never clean", dead.result[0].verdict === "flagged" && dead.result[0].flags[0] === "verify-failed")
  // a spawn that throws is a dead agent, not a dead run
  const thrown = await run(wave, [item("P1"), item("P2")], (p, o) => {
    if (o.agentType && o.label === "P2") return null
    return o.agentType ? "fine" : { verdict: "clean", flags: [], returned_line: "r" }
  })
  check("wave: one dead agent does not stop the others", thrown.result[0].verdict === "clean" && thrown.result[1].verdict === "died")
  // argument checks
  check("wave: an object wrapping the array names the accepted shapes", await (async () => { const r = await run(wave, { batch: [item("P1")] }, () => null); return r.result[0].flags[0] === "bad-args" && r.result[0].report_excerpt.includes("item array") && r.result[0].report_excerpt.includes("{pluginRoot, items") && r.result[0].report_excerpt.includes("{batch: [...]}") && r.calls.length === 0 })())
  check("wave: a JSON-encoded string of the array runs as the parsed value", await (async () => { const r = await run(wave, JSON.stringify([item("P1")]), (_p, o) => (o.agentType ? "Done.\nNOTICED: none\nTOUCHED_BEYOND: none" : { verdict: "clean", flags: [], returned_line: "Done." })); return r.calls.some((c) => c.opts.agentType) && r.result[0].flags[0] !== "bad-args" })())
  check("wave: a JSON-encoded string of {pluginRoot, items} runs as the parsed value", await (async () => { const r = await run(wave, JSON.stringify({ pluginRoot: "/plugin", items: [item("P1", { pluginRoot: "" })] }), () => null); return r.result[0].flags[0] !== "bad-args" || !r.result[0].report_excerpt.includes("lacks") })())
  check("wave: an unparseable args string is refused with the args-shape message, not a field error", await (async () => { const r = await run(wave, "[{agentType:", () => null); return r.result[0].flags[0] === "bad-args" && r.result[0].report_excerpt.includes("args is a string; pass the object") && !r.result[0].report_excerpt.includes("lacks") && r.calls.length === 0 })())
  check("wave: a string that parses to the wrong shape is refused with the args-shape message", await (async () => { const r = await run(wave, JSON.stringify({ batch: [item("P1")] }), () => null); return r.result[0].report_excerpt.includes("args is a string; pass the object") && r.calls.length === 0 })())
  check("wave: empty args refused", (await run(wave, [], () => null)).result[0].flags[0] === "bad-args")
  check("wave: a pasted prompt refused, nothing spawned", await (async () => { const r = await run(wave, [item("P1", { prompt: "TASK P1" })], () => null); return r.result[0].flags[0] === "bad-args" && r.result[0].report_excerpt.includes("payloadPath") && r.calls.length === 0 })())
  check("wave: missing payloadSha256 refused", (await run(wave, [item("P1", { payloadSha256: "" })], () => null)).result[0].flags[0] === "bad-args")
  check("wave: missing pluginRoot refused", (await run(wave, [item("P1", { pluginRoot: "" })], () => null)).result[0].flags[0] === "bad-args")
  check("wave: contractHash without contractFiles refused at launch", await (async () => { const r = await run(wave, [item("P1", { contractHash: "a".repeat(64) })], () => null); return r.result[0].flags[0] === "bad-args" && r.result[0].report_excerpt.includes("together, or neither") && r.calls.length === 0 })())
  check("wave: contractFiles without contractHash refused at launch", (await run(wave, [item("P1", { contractFiles: "contract/c.rs" })], () => null)).result[0].flags[0] === "bad-args")
  check("wave: a prefix contractHash refused (a column-cut copy verifies nothing)", await (async () => { const r = await run(wave, [item("P1", { contractHash: "abc123", contractFiles: "contract/c.rs" })], () => null); return r.result[0].flags[0] === "bad-args" && r.result[0].report_excerpt.includes("64-hex") })())
  check("wave: sibling owned paths in one worktree pass --shared-tree", await (async () => {
    const r = await run(wave, [item("P1"), item("P2", { root: "/wt/P1", branch: "feat/x-P1" })], (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
    const verifyP1 = r.calls.find((c) => !c.opts.agentType && c.prompt.includes("--agent 'P1'"))
    const verifyP2 = r.calls.find((c) => !c.opts.agentType && c.prompt.includes("--agent 'P2'"))
    return verifyP1.prompt.includes("--shared-tree 'src/P2.rs'") && verifyP2.prompt.includes("--shared-tree 'src/P1.rs'")
  })())
  check("wave: test authors sharing one root (trailing slash too) get --shared-tree and --uncommitted", await (async () => {
    const t = (l: string, root: string) => item(l, { root, kind: "integration-test-author", agentType: "agentic-software-development:integration-test-author", owned: "tests/" + l + ".rs" })
    const r = await run(wave, [t("T1", "/wt/X"), t("T2", "/wt/X/"), item("U1", { root: "/wt/X", kind: "unit-test-author", agentType: "agentic-software-development:unit-test-author", owned: "tests/U1.rs" })], (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
    const v = (l: string) => r.calls.find((c) => !c.opts.agentType && c.prompt.includes("--agent '" + l + "'"))!.prompt
    return v("T1").includes("tests/T2.rs,tests/U1.rs") && v("T2").includes("--shared-tree 'tests/T1.rs,tests/U1.rs'") && ["T1", "T2", "U1"].every((l) => v(l).includes("--uncommitted"))
  })())
  check("wave: an implementer is still verified on its commits", await (async () => {
    const r = await run(wave, [item("P1")], (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
    return r.calls.every((c) => c.opts.agentType || !c.prompt.includes("--uncommitted"))
  })())
  check("wave: an implementer's return is measured (--facts), a test author's is not", await (async () => {
    const r = await run(wave, [item("P1"), item("U1", { root: "/wt/X", kind: "unit-test-author", agentType: "agentic-software-development:unit-test-author", owned: "tests/U1.rs" })], (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
    const v = (l: string) => r.calls.find((c) => !c.opts.agentType && c.prompt.includes("--agent '" + l + "'"))!.prompt
    return v("P1").includes(" --facts") && !v("U1").includes(" --facts")
  })())
  check("wave: fileGates reaches the verifier as --file-gates, and only when the item carries it", await (async () => {
    const r = await run(wave, [item("P1", { fileGates: "/wt/X/.agent-staging/file-gates.txt" }), item("P2")], (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
    const v = (l: string) => r.calls.find((c) => !c.opts.agentType && c.prompt.includes("--agent '" + l + "'"))!.prompt
    return v("P1").includes("--file-gates '/wt/X/.agent-staging/file-gates.txt'") && !v("P2").includes("--file-gates")
  })())
  check("wave: authors in separate worktrees get no --shared-tree", await (async () => {
    const r = await run(wave, [item("P1"), item("P2")], (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
    return r.calls.every((c) => c.opts.agentType || !c.prompt.includes("--shared-tree"))
  })())
  check("wave: more than 16 refused, nothing spawned", await (async () => { const r = await run(wave, Array.from({ length: 17 }, (_, i) => item("A" + i)), () => null); return r.result[0].flags[0] === "bad-args" && r.calls.length === 0 })())
  const ten = await run(wave, Array.from({ length: 10 }, (_, i) => item("B" + i)), (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
  check("wave: ten agents run with the size note logged", ten.result.length === 10 && ten.logs.some((l) => l.includes("medium-run guideline")))
  // shell quoting: a label with a quote cannot break out of the command
  const q = await run(wave, [item("P1", { owned: "a b/c'd.rs" })], (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
  check("wave: owned paths are shell-quoted", q.calls.some((c) => c.prompt.includes("--owned 'a b/c'\\''d.rs'")))
  const objectForm = await run(wave, { pluginRoot: "/plugin", items: [item("P1", { pluginRoot: undefined })] }, (p, o) => (o.agentType ? "ok" : { verdict: "clean", flags: [], returned_line: "r" }))
  check("wave: object form accepted", objectForm.result[0].verdict === "clean")
  // #622: the flow documents state the shape the workflow accepts, not a bare-array-only rule
  const refs = join(dir, "..", "references", "work-on")
  const p8 = readFileSync(join(refs, "phase-8.md"), "utf8")
  const p4 = readFileSync(join(refs, "phase-4-conditional.md"), "utf8")
  check("wave: phase-8 8a does not forbid the object form", !p8.includes("never an\n  object wrapping it") && !p8.includes("dies at once as\n  `bad-args`"))
  check("wave: phase-8 and phase-4-conditional both name the { pluginRoot, items } form and reportDir", [p8, p4].every((t) => t.includes('"items": [') && t.includes("reportDir")))
}

{
  // Saved returns: the verifier prompts hold a payload path and a sum, never the report.
  const said = "Done é 😀.\nNOTICED: none"
  // `saved` answers the per-item wrapper, `from` marks a wave result taken from the saved file
  const ok = { verdict: "clean", flags: [], returned_line: "r", saved: true, from: "saved" }
  const answer = (p: string, o: Opts) => (o.agentType ? said : ok)
  const r = await run(wave, [item("P1"), item("P2")], answer)
  const wrappers = r.calls.filter((c) => !c.opts.agentType && c.prompt.includes("=== SPEC BEGIN ==="))
  check("saved: the wave wrapper holds no report text and names payload and sum", wrappers.length === 1 && !wrappers[0].prompt.includes("Done é")
    && wrappers[0].prompt.includes(`"saved":{"payload":"/wt/P1/.agent-staging/payloads/P1.md","sum":"${textSum(said)}"}`), wrappers[0]?.prompt)
  check("saved: no warning and no log when the saved return is used", r.result.every((x: any) => x.warnings === undefined) && r.logs.length === 0)
  // the hook saved nothing for P2: it is sent once more with its text, and counted
  const prompts: string[] = []
  const logs: string[] = []
  const agentRun = await (async () => {
    const body = wave.replace(/^export const meta = /, "const meta = ")
    const agent = async (prompt: string, o: Opts) => {
      if (o.agentType) return said
      prompts.push(prompt)
      return prompts.length === 1 ? { results: [{ label: "P1", ...ok }], unsaved: ["P2"] } : { results: [{ label: "P2", ...ok }] }
    }
    const fn = new AsyncFunction("agent", "parallel", "pipeline", "phase", "log", "args", body)
    return (await fn(agent, (t: (() => unknown)[]) => Promise.all(t.map((f) => f())), null, () => {}, (m: string) => logs.push(m), [item("P1"), item("P2")])) as any[]
  })()
  check("saved: an unsaved return falls back to the pasted form, that return only", prompts.length === 2 && prompts[1].includes("Done é") && prompts[1].includes('"label":"P2"') && !prompts[1].includes('"label":"P1"'))
  check("saved: the fallback is a warning, not a flag, and is counted in the log", agentRun[1].verdict === "clean" && agentRun[1].warnings?.join() === "return-not-saved"
    && agentRun[0].warnings === undefined && logs.some((l) => l.startsWith("return-not-saved: 1 of 2")))
  // the per-item wrapper (implementers sharing a tree) does the same
  const shared = await run(wave, [item("P1"), item("P2", { root: "/wt/P1" })], (p, o) => (o.agentType ? said : p.includes("--saved-return") ? { verdict: "flagged", flags: [], returned_line: "", saved: false } : ok))
  const first = shared.calls.filter((c) => !c.opts.agentType)[0]
  check("saved: the per-item command names the sum and holds no report", first.prompt.includes(`--saved-return --return-sum '${textSum(said)}'`) && !first.prompt.includes("Done é"))
  check("saved: per-item fallback pastes the report and warns", shared.result.every((x: any) => x.verdict === "clean" && x.warnings?.join() === "return-not-saved")
    && shared.calls.filter((c) => c.prompt.includes("=== REPORT BEGIN ===")).length === 2)
  // an older verify script ignores `saved`: its result is not marked, and the text is sent again
  const sent: string[] = []
  const older = new AsyncFunction("agent", "parallel", "pipeline", "phase", "log", "args", wave.replace(/^export const meta = /, "const meta = "))
  const answered = (await older(async (prompt: string, o: Opts) => {
    if (o.agentType) return said
    sent.push(prompt)
    return sent.length === 1 ? { results: [{ label: "P1", verdict: "clean", flags: [], returned_line: "old" }, { label: "P2", ...ok }] } : { results: [{ label: "P1", verdict: "clean", flags: [], returned_line: "r" }] }
  }, (t: (() => unknown)[]) => Promise.all(t.map((f) => f())), null, () => {}, () => {}, [item("P1"), item("P2")])) as any[]
  check("saved: a wave result not marked as from the saved file is resent with its text", sent.length === 2 && sent[1].includes("Done é") && !sent[1].includes('"label":"P2"')
    && answered[0].returned_line === "r" && answered[0].warnings?.join() === "return-not-saved" && answered[1].warnings === undefined)
  // a saved form with an empty line or no `saved` is never a result
  for (const answered of [{ verdict: "flagged", flags: [], returned_line: "", saved: true }, { verdict: "clean", flags: [], returned_line: "r" }]) {
    const half = await run(wave, [item("P1"), item("P2", { root: "/wt/P1" })], (p, o) => (o.agentType ? said : p.includes("--saved-return") ? answered : ok))
    check("saved: a per-item answer without saved and a line falls back to the pasted form", half.result.every((x: any) => x.verdict === "clean" && x.warnings?.join() === "return-not-saved"), JSON.stringify(half.result))
  }
  const warned = await run(wave, [item("P1", { warnings: ["no-contract-hash-check"] })], answer)
  check("saved: an item's own warning is in its result", warned.result[0].warnings?.join() === "no-contract-hash-check", JSON.stringify(warned.result))
  // a dead agent has nothing saved to read
  const dead = await run(wave, [item("P1")], (p, o) => (o.agentType ? null : ok))
  check("saved: a dead agent asks for no saved return", dead.calls.every((c) => !c.prompt.includes('"saved"') && !c.prompt.includes("--saved-return")))
}

// ---- phase7-review ------------------------------------------------------------------
const review = readFileSync(join(dir, "phase7-review.js"), "utf8")
const lens = (name: string) => ({ lens: name, label: `r1 ${name}`, payloadPath: `/x/.agent-staging/payloads/rv-${name}.md`, payloadSha256: `sha-${name}`, round: 1, reportDir: "/x/.agent-staging/reviews" })
const doc = "# Change requests — architecture (round 1)\n\n## CR-1: split the cache from the loader\n- Location: src/a.rs:10\n" +
  "- Observed: one type loads and caches\n- Required: split them\n- Behaviour held fixed: same results\n- Rule: cohesion\n- Severity: blocking\n- Siblings: none\n\n" +
  "## DEFECT-1: an empty catalog must be refused\n- Location: src/b.rs:4\n- Contract: \"refuses an empty catalog\"\n- Input: `{}`\n" +
  "- Observed: Ok\n- Expected: Err(Empty)\n- Siblings: none (searched: from_str in src/)\n- Severity: blocking\n\n" +
  "## OBJECTION-1: the catalog returns its load time, and no caller reads it\n- Location: src/b.rs:40\n- Observed: `loaded_at` is set on every load\n" +
  "- Proposed: remove the field\n- Moves: the contract member `Catalog.loaded_at`\n- Cost if kept: the next maintainer keeps a field nothing uses\n" +
  "- Evidence: no reader in src/ (code_callers); set at src/b.rs:61\n- Severity: should-fix\n\n" +
  "## OBJECTION-2: the retry should be the caller's\n- Location: src/b.rs:70\n- Observed: the loader retries\n- Proposed: return the error\n- Severity: `blocking`\n\n" +
  "## CR-3: name the unit of the timeout\n- Location: src/a.rs:31\n- Observed: `timeout: u64`\n- Required: `timeout_ms`\n- Behaviour held fixed: the value\n" +
  "- Rule: style — names carry units\n- Severity: should-fix\n- Siblings: none (searched: `timeout` in src/)\n"
const fakeReview = (prompt: string, opts: Opts) => {
  if (opts.agentType) {
    check("review: reviewer agent with a schema", opts.agentType === "agentic-software-development:reviewer" && !!opts.schema)
    if (prompt.includes("rv-style.md")) return { verdict: "PASS", crs: [], document: "", notes: "clean", unreached: ["none"], payload_last: "END" }
    if (prompt.includes("rv-performance.md")) return null
    if (prompt.includes("rv-tests.md")) return { verdict: "PASS", crs: [], document: "", notes: "", unreached: ["tests/flush_test.rs :: reload_drains_queue"], payload_last: "END" }
    if (prompt.includes("rv-checkout.md")) return { verdict: "PASS", crs: [], document: "", notes: "UNREACHED: src/other.rs; lib/c.py :: lines 4-9", unreached: ["src/other.rs"], payload_last: "END",
      answers: [{ id: "CR-1", status: "resolved" }] }
    if (prompt.includes("rv-checkin.md")) return { verdict: "PASS", crs: [], document: "", notes: "", unreached: ["src/other.rs", "src/a.rs:40-88"], payload_last: "END",
      answers: [{ id: "CR-1", status: "resolved" }] }
    if (prompt.includes("rv-notesonly.md")) return { verdict: "PASS", crs: [], document: "# Review\n\nUNREACHED: infra/prod/feedback.tf; modules/x/main.tf, engine/raise_sites.py\n", notes: "clean", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-bullets.md")) return { verdict: "PASS", crs: [], document: "", notes: "ok\nUNREACHED:\n- a/b.tf\n- `c/d.rs :: f`\n", unreached: ["none"], payload_last: "END" }
    if (prompt.includes("rv-nonenone.md")) return { verdict: "PASS", crs: [], document: "ok\nUNREACHED: none\n", notes: "UNREACHED: none", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-sameline.md")) return { verdict: "PASS", crs: [], document: "", notes: "UNREACHED: none. NOTICED: none", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-nonenote.md")) return { verdict: "PASS", crs: [], document: "", notes: "UNREACHED: none (the pass reached every narrowed location)", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-nonepath.md")) return { verdict: "PASS", crs: [], document: "UNREACHED: none (mostly); src/a/b.rs:12, the rest was fine", notes: "", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-notread.md")) return { verdict: "CHANGES-REQUIRED", crs: [], document: "", notes: "the contract range was not read directly", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-notreadpass.md")) return { verdict: "PASS", crs: [], document: "", notes: "architecture.md was not read", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-unread.md")) return { verdict: "CHANGES-REQUIRED", crs: [], document: "", unreached: [], payload_last: "UNREAD: Read returned a note pointing at ctx_search" }
    // What a lens saw and did not file: the structured list, the notes and the document all count.
    if (prompt.includes("rv-noted.md")) return { verdict: "PASS", crs: [], document: "", unreached: [], payload_last: "END",
      noticed: [{ location: "`src/auth.ts:153`", kind: "Latent-Bug", issue: "the call is not refused\nwhile the organisation is set up" }, { location: "none", kind: "", issue: "none" }],
      notes: "UNREACHED: none\nNOTICED: src/auth.ts:153 — latent-bug — the call is not refused while the organisation is set up\nNOTICED: apps/agent/Dockerfile — supply-chain — the image installs without a lockfile" }
    if (prompt.includes("rv-notedtext.md")) return { verdict: "PASS", crs: [], document: "", unreached: [], payload_last: "END",
      notes: "UNREACHED: none. NOTICED: src/poll.ts:74 - race - two pollers pass the gate\n" }
    if (prompt.includes("rv-notedbullets.md")) return { verdict: "CHANGES-REQUIRED", crs: [{ id: "CR-2", severity: "should-fix", location: "src/a.rs:10", claim: "split it" }], unreached: [], payload_last: "END",
      answers: [{ id: "CR-1", status: "resolved" }],
      findings: [{ id: "D1", verdict: "not closed", detail: "src/a.rs:10 still drops it" }],
      document: "# Change requests\n\n## CR-2: split it\n- Location: src/a.rs:10\n\nNOTICED:\n- `src/b.ts:9` — the retry has no bound\n- a remark with no place\n- none\n" }
    // The reviewer's own list is short of the document on purpose (no CR-3), lists a defect that is not a CR, and
    // names a CR-9 the document does not hold.
    return {
      verdict: "CHANGES-REQUIRED",
      crs: [{ id: "CR-1", severity: "blocking", location: "src/a.rs:10", claim: "split the cache from the loader" },
        { id: "DEFECT-1", severity: "blocking", location: "src/b.rs:4", claim: "an empty catalog must be refused" },
        { id: "CR-9", severity: "should-fix", location: "src/z.rs:1", claim: "a request with no section" }],
      sets: [{ name: "Architecture", checked: "boundaries of the loader", result: "CR-1" }],
      notes: "SET simplicity: every new member followed to its readers — OBJECTION-1\nSET architecture: said twice — CR-1",
      document: doc,
      payload_last: "END",
    }
  }
  check("review: keeper is cheap", opts.model === "haiku")
  return { written: true }
}
{
  const { result, calls } = await run(review, [lens("style"), lens("architecture"), lens("performance"), lens("tests")], fakeReview)
  const by = (l: string) => result.find((r: any) => r.lens === l)
  check("review: one entry per lens, four with tests due", result.length === 4)
  const un = await run(review, [lens("unread")], fakeReview)
  check("review: a reviewer that could not read its payload is 'unread', never PASS (#257)", un.result[0].verdict === "unread" && /^UNREAD/.test(un.result[0].payload_last))
  check("review: UNREACHED none is no unreached location", by("style").verdict === "PASS" && by("style").unreached.length === 0)
  check("review: a PASS with an unreached location is 'incomplete', never PASS", by("tests").verdict === "incomplete" && by("tests").unreached[0] === "tests/flush_test.rs :: reload_drains_queue")
  const nb = await run(review, [lens("notesonly"), lens("bullets"), lens("nonenone"), lens("sameline")], fakeReview)
  const nby = (n: string) => nb.result.find((r: any) => r.lens === n)
  check("review: UNREACHED in the document fills unreached and is never PASS", nby("notesonly").verdict === "incomplete" && nby("notesonly").unreached.length === 3 && nby("notesonly").unreached.includes("modules/x/main.tf"))
  check("review: UNREACHED bullets in the notes are parsed", nby("bullets").verdict === "incomplete" && nby("bullets").unreached.join("|") === "a/b.tf|c/d.rs :: f")
  check("review: UNREACHED none in the text stays PASS", nby("nonenone").verdict === "PASS" && nby("nonenone").unreached.length === 0)
  check("review: `UNREACHED: none. NOTICED: none` is a complete lens (#442)", nby("sameline").verdict === "PASS" && nby("sameline").unreached.length === 0)
  const n2 = await run(review, [lens("nonenote"), lens("nonepath"), lens("notread"), lens("notreadpass")], fakeReview)
  const n2by = (n: string) => n2.result.find((r: any) => r.lens === n)
  check("review: `UNREACHED: none (note)` is no unreached location (#522)", n2by("nonenote").verdict === "PASS" && n2by("nonenote").unreached.length === 0)
  check("review: `none (note); path` still flags the path (#522)", n2by("nonepath").verdict === "incomplete" && n2by("nonepath").unreached.join("|") === "src/a/b.rs:12")
  check("review: notes saying 'not read' with an empty UNREACHED flag the lens (#491)", n2by("notreadpass").verdict === "incomplete" && n2by("notreadpass").unreached.length === 1 && n2by("notread").unreached.length === 1)
  {
    // #893: a check round is judged against the footprint of its own prior CRs.
    const round2 = (n: string) => ({ ...lens(n), round: 2, label: `r2 ${n}`, footprint: ["src/a.rs:10", "`src/b.rs:4`"] })
    const ck = await run(review, [round2("checkout"), round2("checkin")], fakeReview)
    const [o, i] = ck.result
    check("review: a check round whose unreached files are all outside the prior-CR footprint is done (#893)",
      o.verdict === "PASS" && o.unreached.length === 0 && o.out_of_round.join("|") === "src/other.rs|lib/c.py :: lines 4-9" && o.notes.includes("out of round"))
    check("review: an unreached file inside the footprint keeps a check round incomplete (#893)",
      i.verdict === "incomplete" && i.unreached.join("|") === "src/a.rs:40-88" && i.out_of_round.join("|") === "src/other.rs")
    {
      // The reviewer writes a location in many shapes; a doubtful row stays in the round (no false PASS).
      const rows = (unreached: string[], notes = "", footprint = ["src/a.rs:10"]) => run(review, [{ ...lens("rows"), round: 2, footprint }],
        (_p: string, o: Opts) => (o.agentType ? { verdict: "PASS", crs: [], document: "", notes, unreached, payload_last: "END" } : { written: true }))
        .then((r: any) => r.result[0])
      for (const row of ["(src/a.rs:40-88)", '"src/a.rs"', "'src/a.rs'", "<src/a.rs>", "[src/a.rs](src/a.rs)", "[the loader](src/a.rs#L40)", "(see src/a.rs)",
        "the retry path, e.g. the second branch", "I/O half of src/a.rs", "the and/or branch in src/a.rs", "Store.write in the store module",
        "the Node.js worker", "src/other.rs and the loader in src/a.rs", "Makefile", "the request/response pair"]) {
        const got = await rows([row])
        check(`review: unreached row ${row} stays in the check round (#893)`, got.verdict === "incomplete" && got.unreached.length === 1)
      }
      for (const row of ["(src/other.rs:40-88)", "[src/other.rs](src/other.rs)", "<lib/c.py>", "app/(app)/[orgSlug]/page.tsx:7"]) {
        const got = await rows([row])
        check(`review: unreached row ${row} is out of round (#893)`, got.verdict === "PASS" && got.out_of_round.length === 1)
      }
      const nx = await rows(["app/(app)/[orgSlug]/page.tsx:7"], "", ["app/(app)/[orgSlug]/page.tsx:177"])
      check("review: a bracketed route path matches its own footprint (#893, #822)", nx.verdict === "incomplete" && nx.out_of_round.length === 0)
      const outside = await rows([], "Files outside the footprint were not read.")
      check("review: notes about unread out-of-footprint files do not flag a check round (#893)", outside.verdict === "PASS" && outside.unreached.length === 0)
      const mixed = await rows([], "Files outside the footprint were not read. The second half of the loader was not read.")
      check("review: any other unread note still flags a check round (#491)", mixed.verdict === "incomplete" && mixed.unreached.length === 1)
      const own = await rows([], "src/a.rs was not read, the rest is outside the footprint.")
      check("review: a note that names an unread footprint file flags the check round (#893)", own.verdict === "incomplete")
      const bare = await run(review, [{ ...lens("style"), round: 2 }], fakeReview)
      check("review: a check round with no footprint says so (#893)", bare.result[0].notes.includes("no `footprint`"))
      const one = await run(review, [lens("style")], fakeReview)
      check("review: round 1 says nothing about a footprint", !one.result[0].notes.includes("footprint"))
    }
    const none = await run(review, [{ ...lens("checkout"), round: 2 }], fakeReview)
    check("review: with no footprint every unreached row counts", none.result[0].verdict === "incomplete" && none.result[0].unreached.length === 2)
    const first = await run(review, [{ ...lens("checkout"), footprint: ["src/a.rs:10"] }], () => null)
    check("review: a footprint on round 1 is refused", first.result[0].verdict === "died" && first.calls.length === 0)
  }
  check("review: the schema demands the unreached list", calls.some((c) => c.opts.schema && c.opts.schema.required.includes("unreached")))
  check("review: PASS lens writes no document", by("style").verdict === "PASS" && by("style").crs.length === 0 && by("style").document_path === "")
  check("review: CRs are compact with ledger ids", by("architecture").verdict === "CHANGES-REQUIRED" && by("architecture").crs[0].ledger_id === "CR-architecture-1" && by("architecture").crs[0].location === "src/a.rs:10" && by("architecture").crs[0].severity === "blocking")
  check("review: a CR carries the fields it lacks", JSON.stringify(by("architecture").crs[0].missing) === JSON.stringify(["Siblings (none: say what was searched)"]))
  check("review: a DEFECT section is listed to prove, by ledger id", by("architecture").defects.length === 1 && by("architecture").defects[0].ledger_id === "DEFECT-architecture-1" && by("architecture").defects[0].missing.length === 0 && by("architecture").defects[0].input === "`{}`")
  check("review: a PASS has no defects", by("style").defects.length === 0)
  {
    const a = by("architecture")
    check("review: the CR list is the document's sections: one the reviewer's list left out is there, a defect it listed is not a CR",
      a.crs.map((c: any) => c.id).join("|") === "CR-1|CR-3|CR-9" && a.crs[1].ledger_id === "CR-architecture-3" && a.crs[1].severity === "should-fix"
      && a.crs[1].location === "src/a.rs:31" && a.crs[1].claim === "name the unit of the timeout" && a.crs[1].missing.length === 0)
    check("review: a listed CR with no section is demoted whole", JSON.stringify(a.crs[2].missing) === JSON.stringify(["the section itself (not in the document)"]))
    check("review: an OBJECTION section is listed to rule, by ledger id, with what it moves",
      a.objections.length === 2 && a.objections[0].ledger_id === "OBJECTION-architecture-1" && a.objections[0].severity === "should-fix"
      && a.objections[0].location === "src/b.rs:40" && a.objections[0].moves.includes("Catalog.loaded_at") && a.objections[0].proposed === "remove the field"
      && a.objections[0].claim.startsWith("the catalog returns its load time") && a.objections[0].missing.length === 0)
    check("review: an objection that names no cost and no evidence is still listed, with the fields it does not state",
      JSON.stringify(a.objections[1].missing) === JSON.stringify(["Moves", "Cost if kept", "Evidence"]) && a.objections[1].severity === "blocking")
    check("review: a PASS has no objections", by("style").objections.length === 0)
    check("review: the answer per question set comes from the structured list and from the SET lines of the text, once each",
      a.sets.map((x: any) => x.name).join("|") === "architecture|simplicity" && a.sets[0].result === "CR-1"
      && a.sets[1].checked === "every new member followed to its readers" && a.sets[1].result === "OBJECTION-1")
    check("review: the schema demands the answer per question set", calls.some((c) => c.opts.schema && c.opts.schema.required.includes("sets")))
  }
  {
    // The field table is one table in two languages: check_crs.py and the workflow.
    const table = (src: string, marker: string) => JSON.parse(src.slice(src.indexOf("{", src.indexOf(marker)), src.indexOf("}", src.indexOf(marker)) + 1).replace(/,\s*([}\]])/g, "$1"))
    const py = readFileSync(join(dir, "..", "scripts", "check_crs.py"), "utf8")
    check("review: the workflow's field table equals check_crs.py's", JSON.stringify(table(review, "const REQUIRED_FIELDS =")) === JSON.stringify(table(py, "REQUIRED = {")))
  }
  check("review: document kept under reportDir", by("architecture").document_path === "/x/.agent-staging/reviews/r1_architecture.md")
  check("review: the verbatim document travels to the keeper", calls.some((c) => c.opts.model === "haiku" && c.prompt.includes(doc)))
  {
    // with pluginRoot every document of the round is written by ONE wrapper through verify_wave.py
    const withRoot = (n: string) => ({ ...lens(n), pluginRoot: "/plugin" })
    const batch = await run(review, [withRoot("architecture"), withRoot("style")], (p, o) => {
      if (o.agentType) return fakeReview(p, o)
      return { written: ["/x/.agent-staging/reviews/r1_architecture.md"], from_saved: ["r1 architecture", "r1 style"] }
    })
    const keepers = batch.calls.filter((c) => !c.opts.agentType)
    check("review: one keeper spawn writes every document, from the saved return and not from pasted text", keepers.length === 1 && keepers[0].prompt.includes("scripts/verify_wave.py")
      && !keepers[0].prompt.includes("# Change requests") && keepers[0].prompt.includes('"saved":{"payload":"/x/.agent-staging/payloads/rv-architecture.md","sum":"' + textSum(doc) + '","field":"document"}'))
    check("review: batch keep reports the path", batch.result[0].document_path === "/x/.agent-staging/reviews/r1_architecture.md")
  }
  {
    // the hook saved no document: the keeper writes it from pasted text, and says so
    const withRoot = (n: string) => ({ ...lens(n), pluginRoot: "/plugin" })
    const path = "/x/.agent-staging/reviews/r1_architecture.md"
    const fb = await run(review, [withRoot("architecture"), withRoot("style")], (p, o) => {
      if (o.agentType) return fakeReview(p, o)
      return p.includes('"saved":{') ? { written: [], unsaved: ["r1 architecture"] } : { written: [path] }
    })
    const keepers = fb.calls.filter((c) => !c.opts.agentType)
    check("review: an unsaved document falls back to one pasted batch with a warning", keepers.length === 2 && keepers[1].prompt.includes(doc) && !keepers[1].prompt.includes('"log"')
      && fb.result[0].document_path === path && fb.result[0].warnings?.join() === "return-not-saved" && fb.result[1].warnings === undefined && fb.logs.some((l) => l.startsWith("return-not-saved: 1 ")))
    // an older verify script reports the path of an empty document and marks nothing: the text is sent again
    const old = await run(review, [withRoot("architecture")], (p, o) => (o.agentType ? fakeReview(p, o) : { written: [path] }))
    const again = old.calls.filter((c) => !c.opts.agentType)
    check("review: a document not marked as from the saved file is written again from its text", again.length === 2 && again[1].prompt.includes(doc)
      && old.result[0].document_path === path && old.result[0].warnings?.join() === "return-not-saved")
  }
  check("review: a dead lens is 'died', never PASS", by("performance").verdict === "died" && by("performance").crs.length === 0)
  check("review: the compact result holds no document text", !JSON.stringify(result).includes("# Change requests"))
  check("review: result shape", result.every((r: any) => ["label", "lens", "round", "verdict", "crs", "defects", "objections", "objections_logged", "sets", "answers", "findings", "unreached", "notes", "document_path", "noticed", "noticed_logged", "lens_logged", "lens_command"].every((k) => k in r)))
  check("review: without a dossier no script can write the lens line, and no command is offered", result.every((r: any) => r.lens_logged === false && r.lens_command === ""))
  check("review: a lens that noticed nothing has an empty list", by("style").noticed.length === 0 && by("style").noticed_logged === false && nby("sameline").noticed.length === 0)
  {
    // NOTICED: what a lens saw and did not file becomes build-log lines, from the structured list and from its text.
    const nt = await run(review, [lens("noted"), lens("notedtext"), lens("notedbullets")], fakeReview)
    const ntby = (n: string) => nt.result.find((r: any) => r.lens === n)
    const noted = ntby("noted").noticed
    check("review: a structured NOTICED entry becomes one build-log line, and the same note in the text is not said twice",
      noted.length === 2 && noted[0].line === "NOTICED: src/auth.ts:153 — latent-bug — the call is not refused while the organisation is set up (r1 noted)")
    check("review: a NOTICED line only the notes name is kept", noted[1].location === "apps/agent/Dockerfile" && noted[1].kind === "supply-chain" && noted[1].line.endsWith("(r1 noted)"))
    check("review: NOTICED after `UNREACHED: none.` on one line is parsed, and the lens stays complete",
      ntby("notedtext").verdict === "PASS" && ntby("notedtext").noticed.length === 1 && ntby("notedtext").noticed[0].line === "NOTICED: src/poll.ts:74 — race — two pollers pass the gate (r1 notedtext)")
    const bullets = ntby("notedbullets").noticed
    check("review: NOTICED bullets in the document are parsed; one with no kind is unclassified, one with no place is free text, none is none",
      bullets.length === 2 && bullets[0].line === "NOTICED: src/b.ts:9 — unclassified — the retry has no bound (r1 notedbullets)" && bullets[1].line === "NOTICED (r1 notedbullets): a remark with no place")
    check("review: without a dossier the lines are returned, not logged", nt.result.every((r: any) => r.noticed_logged === false))
    check("review: the schema and the return form ask for the noticed list", nt.calls.some((c) => c.opts.schema && "noticed" in (c.opts.schema as any).properties && c.prompt.includes("noticed: one entry per issue of your NOTICED lines")))
    // with a dossier and pluginRoot, the keeper's one script call appends the lines to the Build log
    const logging = (n: string) => ({ ...lens(n), pluginRoot: "/plugin", dossier: "/x/.discovery/dossiers/W-1-x.md" })
    const lg = await run(review, [logging("noted"), logging("style"), logging("notedbullets")], (p, o) => {
      if (o.agentType) return fakeReview(p, o)
      return { written: ["/x/.agent-staging/reviews/r1_notedbullets.md"], from_saved: ["r1 notedbullets"], logged: ["r1 noted", "r1 notedbullets"] }
    })
    const keeper = lg.calls.filter((c) => !c.opts.agentType)
    check("review: one keeper logs the NOTICED lines of every lens, a PASS lens included, and writes the documents",
      keeper.length === 1 && keeper[0].prompt.includes('"nobody":true') && keeper[0].prompt.includes('"log":{"dossier":"/x/.discovery/dossiers/W-1-x.md","lines":["NOTICED: src/auth.ts:153')
      && keeper[0].prompt.includes("`LOGGED {json}`"))
    // Every return, a clean PASS included, gives the keeper what its REVIEW-LENS line is made from: the payload it read
    // (the script reads the shard there) and what it returned.
    check("review: the keeper gets every return's payload and outcome for its REVIEW-LENS line",
      keeper[0].prompt.includes('{"label":"r1 style","nobody":true,"log":{"dossier":"/x/.discovery/dossiers/W-1-x.md","lines":[],"lens":{"payload":"/x/.agent-staging/payloads/rv-style.md","lens":"style","round":1,"verdict":"PASS","requests":0,"unreached":0,"objections":[]}}}')
      && keeper[0].prompt.includes('"lens":{"payload":"/x/.agent-staging/payloads/rv-notedbullets.md","lens":"notedbullets","round":1,"verdict":"CHANGES-REQUIRED","requests":1,"unreached":0,"objections":[]}'))
    const lgby = (n: string) => lg.result.find((r: any) => r.lens === n)
    check("review: noticed_logged says the lines are in the Build log", lgby("noted").noticed_logged === true && lgby("notedbullets").noticed_logged === true && lgby("style").noticed_logged === false
      && lgby("notedbullets").document_path === "/x/.agent-staging/reviews/r1_notedbullets.md")
    check("review: lens_logged says the REVIEW-LENS line is in the Build log, and a logged return needs no command",
      lgby("noted").lens_logged === true && lgby("noted").lens_command === "" && lgby("style").lens_logged === false)
    check("review: a return the keeper did not log carries the command that writes the same line",
      lgby("style").lens_command === "python3 '/plugin/scripts/review_shards.py' --lens-line '/x/.agent-staging/payloads/rv-style.md' --verdict PASS --requests 0 --unreached 0 --log '/x/.discovery/dossiers/W-1-x.md'")
    const lost = await run(review, [logging("noted")], (p, o) => (o.agentType ? fakeReview(p, o) : { written: [] }))
    check("review: a keeper that logged nothing leaves noticed_logged false, the lines stay in the result", lost.result[0].noticed_logged === false && lost.result[0].noticed.length === 2)
    {
      // Objections: the keeper logs one OBJECTION line each, and the REVIEW-LENS facts name their ids, so that the
      // fact gate (scripts/fact_gate.py) can demand the line of each.
      const ob = await run(review, [logging("architecture")], (p, o) => (o.agentType ? fakeReview(p, o) : { written: ["/x/.agent-staging/reviews/r1_architecture.md"], from_saved: ["r1 architecture"], logged: ["r1 architecture"] }))
      const kp = ob.calls.filter((c) => !c.opts.agentType)
      const got = ob.result[0]
      check("review: each objection carries the build-log line the fact gate reads",
        got.objections[0].line === "OBJECTION: OBJECTION-architecture-1 — src/b.rs:40 — should-fix — the catalog returns its load time, and no caller reads it (r1 architecture)"
        && got.objections[1].line === "OBJECTION: OBJECTION-architecture-2 — src/b.rs:70 — blocking — the retry should be the caller's (r1 architecture)", got.objections.map((x: any) => x.line))
      check("review: the keeper logs the OBJECTION lines, and the lens facts name the objection ids",
        kp.length === 1 && kp[0].prompt.includes('"OBJECTION: OBJECTION-architecture-1 — src/b.rs:40 — should-fix — ')
        && kp[0].prompt.includes('"objections":["OBJECTION-architecture-1","OBJECTION-architecture-2"]'))
      check("review: objections_logged says the lines are in the Build log", got.objections_logged === true && got.lens_command === "")
      {
        // One line in two languages: the workflow writes it here, `check_crs.objection_lines` on a host with no workflow.
        const code = 'import json, sys; sys.path.insert(0, sys.argv[1]); import check_crs; print(json.dumps(check_crs.objection_lines(sys.stdin.read(), "architecture", int(sys.argv[2]), int(sys.argv[3]), sys.argv[4] == "rest", sys.argv[5])))'
        const py = (round: number, shard: number, rest: boolean, label: string) => {
          const p = Bun.spawnSync(["python3", "-c", code, join(dir, "..", "scripts"), String(round), String(shard), rest ? "rest" : "whole", label], { stdin: new TextEncoder().encode(doc), stdout: "pipe", stderr: "pipe" })
          return JSON.parse(p.stdout.toString() || "[]") as [string, string][]
        }
        const first = py(1, 0, false, "r1 architecture")
        const far = await run(review, [{ ...lens("architecture"), round: 2, shard: 3, rest: true, label: "r2 architecture s3 rest" }], fakeReview)
        const second = py(2, 3, true, "r2 architecture s3 rest")
        check("review: check_crs.py writes the same objection lines and ledger ids as the workflow",
          first.length === 2 && JSON.stringify(first.map((x) => x[1])) === JSON.stringify(got.objections.map((x: any) => x.line))
          && JSON.stringify(first.map((x) => x[0])) === JSON.stringify(got.objections.map((x: any) => x.ledger_id))
          && second.length === 2 && second[0][0] === "OBJECTION-architecture-r2-351"
          && JSON.stringify(second) === JSON.stringify(far.result[0].objections.map((x: any) => [x.ledger_id, x.line])), JSON.stringify([first, second, far.result[0].objections]))
      }
      const un = await run(review, [{ ...logging("architecture"), round: 2, label: "r2 architecture" }], (p, o) => (o.agentType ? fakeReview(p, o) : { written: [] }))
      check("review: an unlogged return's command names its objections, and a later round's ids carry the round",
        un.result[0].objections_logged === false && un.result[0].objections[0].ledger_id === "OBJECTION-architecture-r2-1"
        && un.result[0].crs[0].ledger_id === "CR-architecture-1"
        && un.result[0].lens_command.includes(" --objections 'OBJECTION-architecture-r2-1' 'OBJECTION-architecture-r2-2' --log "), un.result[0].lens_command)
    }
    {
      // a part-read pass, an unread payload and a moved base worktree: the command says each as it is
      const part = await run(review, [logging("tests"), logging("unread")], (p, o) => (o.agentType ? fakeReview(p, o) : { written: [] }))
      const pby = (n: string) => part.result.find((r: any) => r.lens === n)
      check("review: a pass that left a location says incomplete with the count", pby("tests").lens_command.includes("--verdict incomplete --requests 0 --unreached 1 --log"))
      check("review: a lens that did not read its payload says unread", pby("unread").lens_command.includes("--verdict unread --requests 0 --unreached 0"))
      const guarded = { ...logging("style"), baseRoot: "/x", baseHead: "abc", baseBranch: "feat" }
      const mv = await run(review, [guarded], (p, o) => (o.agentType ? fakeReview(p, o) : { written: [], moved: ["r1 style"] }))
      check("review: a moved base worktree makes the return incomplete and its command says --base-moved",
        mv.result[0].verdict === "incomplete" && mv.result[0].base_moved === true && mv.result[0].lens_command.includes("--verdict PASS --requests 0 --unreached 0 --base-moved --log"))
      check("review: the keeper's section carries the guard beside the lens facts",
        mv.calls.some((c) => !c.opts.agentType && c.prompt.includes('"guard":{"root":"/x","head":"abc","branch":"feat"},"log":{')))
    }
    // shards: the same lens on two shards files ledger ids that cannot collide
    const sh = await run(review, [{ ...lens("notedbullets"), shard: 2, label: "r1 notedbullets s2" }, { ...lens("architecture"), shard: 3, label: "r1 architecture s3" }], fakeReview)
    const shby = (n: string) => sh.result.find((r: any) => r.lens === n)
    check("review: a shard offsets the CR, DEFECT and answer ledger ids", shby("notedbullets").crs[0].ledger_id === "CR-notedbullets-202" && shby("notedbullets").answers[0].ledger_id === "CR-notedbullets-201"
      && shby("architecture").crs[0].ledger_id === "CR-architecture-301" && shby("architecture").defects[0].ledger_id === "DEFECT-architecture-301")
    check("review: a shard's document has its own file", shby("architecture").document_path === "/x/.agent-staging/reviews/r1_architecture_s3.md")
    check("review: shard 1 keeps the ids of a change with one shard", await (async () => { const r = await run(review, [{ ...lens("notedbullets"), shard: 1, label: "r1 notedbullets s1" }], fakeReview); return r.result[0].crs[0].ledger_id === "CR-notedbullets-2" && r.result[0].answers[0].ledger_id === "CR-notedbullets-1" })())
    check("review: a rest pass files ids 50 higher than the first pass of its shard, and may share a call with no other pass of it", await (async () => {
      const r = await run(review, [{ ...lens("notedbullets"), shard: 2, rest: true, label: "r1 notedbullets s2 rest" }, { ...lens("architecture"), shard: 1, rest: true, label: "r1 architecture s1 rest" }], fakeReview)
      return r.result[0].crs[0].ledger_id === "CR-notedbullets-252" && r.result[1].crs[0].ledger_id === "CR-architecture-51" && r.result[1].document_path === "/x/.agent-staging/reviews/r1_architecture_s1_rest.md" })())
    check("review: a bad shard is refused", (await run(review, [{ ...lens("style"), shard: 0 }], () => null)).result[0].verdict === "died" && (await run(review, [{ ...lens("style"), shard: "2" }], () => null)).result[0].notes.includes("shard is a whole number"))
    check("review: one pass twice in a call is refused", await (async () => { const r = await run(review, [lens("style"), lens("style")], () => null); return r.result[0].verdict === "died" && r.result[0].notes.includes("two items for the lens style") && r.calls.length === 0 })())
    check("review: the findings verdicts come through, empty without them", await (async () => { const r = await run(review, [lens("notedbullets"), lens("noted")], fakeReview); return r.result[0].findings[0].verdict === "not closed" && r.result[1].findings.length === 0 })())
    check("review: without a shard the ids are as before, answers included", await (async () => { const r = await run(review, [lens("notedbullets")], fakeReview); return r.result[0].crs[0].ledger_id === "CR-notedbullets-2" && r.result[0].answers[0].ledger_id === "CR-notedbullets-1" })())
  }
  check("review: spawns carry the payload pointer", calls.some((c) => c.opts.agentType && c.prompt.includes("PAYLOAD_FILE: /x/.agent-staging/payloads/rv-architecture.md\nPAYLOAD_SHA256: sha-architecture")))
  check("review: a pasted prompt refused", (await run(review, [{ ...lens("style"), prompt: "LENS: style" }], () => null)).result[0].verdict === "died")
  check("review: an object wrapping the array names the bare-array shape", await (async () => { const r = await run(review, { lenses: [lens("style")] }, () => null); return r.result[0].verdict === "died" && r.result[0].notes.includes("bare JSON array") && r.result[0].notes.includes("{lenses: [...]}") && r.calls.length === 0 })())
  check("review: a JSON-encoded string of the array runs as the parsed value", await (async () => { const r = await run(review, JSON.stringify([lens("style")]), fakeReview); return r.calls.some((c) => c.opts.agentType) && r.result[0].verdict === "PASS" })())
  check("review: an unparseable args string is refused with the args-shape message, not a field error", await (async () => { const r = await run(review, "[{lens:", () => null); return r.result[0].verdict === "died" && r.result[0].notes.includes("args is a string; pass the object") && !r.result[0].notes.includes("lacks") && r.calls.length === 0 })())
  check("review: a string that parses to the wrong shape is refused with the args-shape message", await (async () => { const r = await run(review, JSON.stringify({ lenses: [lens("style")] }), () => null); return r.result[0].verdict === "died" && r.result[0].notes.includes("args is a string; pass the object") && r.calls.length === 0 })())
  {
    // The passes over the whole change go in one call: `reuse` and one item per `journey` pass, numbered by `shard`.
    const logging = (name: string, shard: number) => ({ ...lens(name), label: `r1 ${name} s${shard}`, shard, pluginRoot: "/plugin", dossier: "/x/.discovery/dossiers/W-1-x.md" })
    let running = 0, most = 0
    const wc = await run(review, [logging("reuse", 1), logging("journey", 1), logging("journey", 2)], async (p, o) => {
      if (!o.agentType) return { written: [] }
      most = Math.max(most, ++running)
      await new Promise((done) => setTimeout(done, 5))
      running--
      return fakeReview(p, o)
    })
    check("review: the whole-change passes run concurrently, one per lens and number", most === 3 && wc.result.map((r: any) => r.label).join("|") === "r1 reuse s1|r1 journey s1|r1 journey s2")
    check("review: the ids of a second journey pass carry its number", wc.result[2].objections[0].ledger_id === "OBJECTION-journey-201" && wc.result[2].crs[0].ledger_id === "CR-journey-201" && wc.result[1].crs[0].ledger_id === "CR-journey-1")
    check("review: the same journey pass twice is refused", (await run(review, [logging("journey", 2), logging("journey", 2)], () => null)).result[0].notes.includes("two items for the lens journey"))
  }
  check("review: bad args refused", (await run(review, [{ lens: "style" }], () => null)).result[0].verdict === "died")
  check("review: seven items run in one call", await (async () => { const r = await run(review, ["style", "architecture", "performance", "correctness", "security", "tests", "ux"].map(lens), fakeReview); return r.result.length === 7 && r.result.some((x: any) => x.lens === "security" && x.verdict === "CHANGES-REQUIRED") })())
  check("review: eight items refused", await (async () => { const r = await run(review, ["style", "architecture", "performance", "correctness", "security", "tests", "ux", "plan"].map(lens), () => null); return r.result[0].verdict === "died" && r.result[0].notes.includes("at most seven passes") && r.calls.length === 0 })())
}

console.log(fails.length ? "FAIL " + fails.join(" | ") : "PASS (all cases)")
process.exit(fails.length ? 1 : 0)
