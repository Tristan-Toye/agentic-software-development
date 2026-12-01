// Run: bun --no-install shared/test/workflows.test.ts
// The plugin's dynamic workflows (workflows/*.js): each must parse as a workflow script, carry
// a pure-literal `export const meta`, touch nothing the runtime forbids, and — run against a
// stubbed runtime with a fake `agent` — return the compact shape the orchestrator reads.
import { readdirSync, readFileSync } from "node:fs"
import { join } from "node:path"

const dir = join(import.meta.dir, "..", "..", "workflows")
const fails: string[] = []
const check = (name: string, ok: boolean) => ok || fails.push(name)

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
  check("wave: never releases a slot or writes the log", calls.every((c) => !c.prompt.includes("--release") && !c.prompt.includes("--log ")))
  check("wave: verifier runs the plugin's verify_return.py with the paths given", calls.some((c) => c.prompt.includes("python3 '/plugin/scripts/verify_return.py' --root '/wt/P1' --branch 'feat/x-P1' --base 'abc123' --payload '/wt/P1/.agent-staging/payloads/P1.md' --payload-sha256 'sha-P1' --print-line --agent 'P1' --owned 'src/P1.rs'") && c.prompt.includes("--report '/wt/P1/.agent-staging/reports/P1.txt' --kind 'implementer'")))
}
{
  // Per-agent release and partial waves: a slotted item's verification frees its own slot, and a queued item is
  // spawned only after `prepare_wave.py --admit-next` admitted it.
  const admission = { provider: "zai", model: "glm", holder: "W-1-wave1", root: "/x" }
  const order: string[] = []
  const fake = (prompt: string, opts: Opts) => {
    if (opts.agentType) { order.push("spawn " + opts.label); return "Done.\nNOTICED: none" }
    if (String(opts.label).startsWith("admit next")) {
      order.push("admit")
      return admitAnswer(prompt)
    }
    const label = /--agent '([^']+)'/.exec(prompt)?.[1] ?? "?"
    order.push("verify " + label)
    return { verdict: "clean", flags: [], returned_line: `${label} RETURNED: abc on feat/x-${label}` }
  }
  let admitAnswer = (_p: string): unknown => ({ status: "ok", admitted: [{ payload: "/wt/P3/.agent-staging/payloads/P3.md", slot: 1 }] })
  const mkArgs = () => ({ pluginRoot: "/plugin", admission, items: [item("P1", { slot: 1 }), item("P2", { slot: 2 }), item("P3", { queued: true })] })
  const { result, calls } = await run(wave, mkArgs(), fake)
  check("admission: every item comes back clean, queued one included", result.map((r: any) => r.verdict).join() === "clean,clean,clean")
  check("admission: a verified return carries its own --release --slot", calls.some((c) => c.prompt.includes("--agent 'P1'") && c.prompt.includes("--release 'W-1-wave1' --provider 'zai' --model 'glm' --slot '1'")) && calls.some((c) => c.prompt.includes("--agent 'P2'") && c.prompt.includes("--slot '2'")))
  check("admission: the admitted payload's verification frees the slot admit-next gave it", calls.some((c) => c.prompt.includes("--agent 'P3'") && c.prompt.includes("--slot '1'")))
  check("admission: the queued payload is spawned only after an admit-next", order.indexOf("admit") >= 0 && order.indexOf("spawn P3") > order.indexOf("admit"))
  check("admission: admit-next is one prepare_wave.py command with the holder", calls.some((c) => String(c.opts.label).startsWith("admit next") && c.prompt.includes("prepare_wave.py' --admit-next --root '/x' --provider 'zai' --model 'glm' --holder 'W-1-wave1'")))
  check("admission: a verified return is verified alone, before the rest of the wave", order.indexOf("verify P1") < order.indexOf("admit") || order.indexOf("verify P2") < order.indexOf("admit"))
  // a deferral: admit-next refuses, the queued payload is never spawned
  admitAnswer = () => ({ status: "refused", admitted: [] })
  const refused = await run(wave, mkArgs(), fake)
  const p3 = refused.result.find((r: any) => r.label === "P3")
  check("admission: a refused admit-next leaves the payload unspawned and flagged", p3.verdict === "flagged" && p3.flags.includes("not-admitted") && !refused.calls.some((c) => c.opts.agentType && c.opts.label === "P3"))
  // a dead agent with a slot still reaches its verification, which frees the slot
  const died = await run(wave, { pluginRoot: "/plugin", admission, items: [item("P1", { slot: 1 })] }, (prompt: string, opts: Opts) => {
    if (opts.agentType) throw new Error("agent crashed")
    return { verdict: "flagged", flags: ["no-commits"], returned_line: "" }
  })
  check("admission: a dead agent is 'died' and its release still runs", died.result[0].verdict === "died" && died.calls.some((c) => c.prompt.includes("--slot '1'")))
  // slot without admission is refused up front
  const bad = await run(wave, [item("P1", { slot: 1 })], fake)
  check("admission: slot without admission args is refused", bad.result[0].flags.includes("bad-args"))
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
  check("wave: an object wrapping the array names the bare-array shape", await (async () => { const r = await run(wave, { batch: [item("P1")] }, () => null); return r.result[0].flags[0] === "bad-args" && r.result[0].report_excerpt.includes("bare JSON array") && r.result[0].report_excerpt.includes("{batch: [...]}") && r.calls.length === 0 })())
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
}

// ---- phase7-review ------------------------------------------------------------------
const review = readFileSync(join(dir, "phase7-review.js"), "utf8")
const lens = (name: string) => ({ lens: name, label: `r1 ${name}`, payloadPath: `/x/.agent-staging/payloads/rv-${name}.md`, payloadSha256: `sha-${name}`, round: 1, reportDir: "/x/.agent-staging/reviews" })
const doc = "# Change requests — architecture (round 1)\n\n## CR-1: split the cache from the loader\n- Location: src/a.rs:10\n" +
  "- Observed: one type loads and caches\n- Required: split them\n- Behaviour held fixed: same results\n- Rule: cohesion\n- Severity: blocking\n- Siblings: none\n\n" +
  "## DEFECT-1: an empty catalog must be refused\n- Location: src/b.rs:4\n- Contract: \"refuses an empty catalog\"\n- Input: `{}`\n" +
  "- Observed: Ok\n- Expected: Err(Empty)\n- Siblings: none (searched: from_str in src/)\n- Severity: blocking\n"
const fakeReview = (prompt: string, opts: Opts) => {
  if (opts.agentType) {
    check("review: reviewer agent with a schema", opts.agentType === "agentic-software-development:reviewer" && !!opts.schema)
    if (prompt.includes("rv-style.md")) return { verdict: "PASS", crs: [], document: "", notes: "clean", unreached: ["none"], payload_last: "END" }
    if (prompt.includes("rv-performance.md")) return null
    if (prompt.includes("rv-tests.md")) return { verdict: "PASS", crs: [], document: "", notes: "", unreached: ["tests/flush_test.rs :: reload_drains_queue"], payload_last: "END" }
    if (prompt.includes("rv-notesonly.md")) return { verdict: "PASS", crs: [], document: "# Review\n\nUNREACHED: infra/prod/feedback.tf; modules/x/main.tf, engine/raise_sites.py\n", notes: "clean", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-bullets.md")) return { verdict: "PASS", crs: [], document: "", notes: "ok\nUNREACHED:\n- a/b.tf\n- `c/d.rs :: f`\n", unreached: ["none"], payload_last: "END" }
    if (prompt.includes("rv-nonenone.md")) return { verdict: "PASS", crs: [], document: "ok\nUNREACHED: none\n", notes: "UNREACHED: none", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-sameline.md")) return { verdict: "PASS", crs: [], document: "", notes: "UNREACHED: none. NOTICED: none", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-nonenote.md")) return { verdict: "PASS", crs: [], document: "", notes: "UNREACHED: none (the pass reached every narrowed location)", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-nonepath.md")) return { verdict: "PASS", crs: [], document: "UNREACHED: none (mostly); src/a/b.rs:12, the rest was fine", notes: "", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-notread.md")) return { verdict: "CHANGES-REQUIRED", crs: [], document: "", notes: "the contract range was not read directly", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-notreadpass.md")) return { verdict: "PASS", crs: [], document: "", notes: "architecture.md was not read", unreached: [], payload_last: "END" }
    if (prompt.includes("rv-unread.md")) return { verdict: "CHANGES-REQUIRED", crs: [], document: "", unreached: [], payload_last: "UNREAD: Read returned a note pointing at ctx_search" }
    return {
      verdict: "CHANGES-REQUIRED",
      crs: [{ id: "CR-1", severity: "blocking", location: "src/a.rs:10", claim: "split the cache from the loader" }],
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
  check("review: the schema demands the unreached list", calls.some((c) => c.opts.schema && c.opts.schema.required.includes("unreached")))
  check("review: PASS lens writes no document", by("style").verdict === "PASS" && by("style").crs.length === 0 && by("style").document_path === "")
  check("review: CRs are compact with ledger ids", by("architecture").verdict === "CHANGES-REQUIRED" && by("architecture").crs[0].ledger_id === "CR-architecture-1" && by("architecture").crs[0].location === "src/a.rs:10" && by("architecture").crs[0].severity === "blocking")
  check("review: a CR carries the fields it lacks", JSON.stringify(by("architecture").crs[0].missing) === JSON.stringify(["Siblings (none: say what was searched)"]))
  check("review: a DEFECT section is listed to prove, by ledger id", by("architecture").defects.length === 1 && by("architecture").defects[0].ledger_id === "DEFECT-architecture-1" && by("architecture").defects[0].missing.length === 0 && by("architecture").defects[0].input === "`{}`")
  check("review: a PASS has no defects", by("style").defects.length === 0)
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
      return { written: ["/x/.agent-staging/reviews/r1_architecture.md"] }
    })
    const keepers = batch.calls.filter((c) => !c.opts.agentType)
    check("review: one keeper spawn writes every document", keepers.length === 1 && keepers[0].prompt.includes("scripts/verify_wave.py") && keepers[0].prompt.includes(doc))
    check("review: batch keep reports the path", batch.result[0].document_path === "/x/.agent-staging/reviews/r1_architecture.md")
  }
  check("review: a dead lens is 'died', never PASS", by("performance").verdict === "died" && by("performance").crs.length === 0)
  check("review: the compact result holds no document text", !JSON.stringify(result).includes("# Change requests"))
  check("review: result shape", result.every((r: any) => ["label", "lens", "round", "verdict", "crs", "defects", "answers", "unreached", "notes", "document_path"].every((k) => k in r)))
  check("review: spawns carry the payload pointer", calls.some((c) => c.opts.agentType && c.prompt.includes("PAYLOAD_FILE: /x/.agent-staging/payloads/rv-architecture.md\nPAYLOAD_SHA256: sha-architecture")))
  check("review: a pasted prompt refused", (await run(review, [{ ...lens("style"), prompt: "LENS: style" }], () => null)).result[0].verdict === "died")
  check("review: an object wrapping the array names the bare-array shape", await (async () => { const r = await run(review, { lenses: [lens("style")] }, () => null); return r.result[0].verdict === "died" && r.result[0].notes.includes("bare JSON array") && r.result[0].notes.includes("{lenses: [...]}") && r.calls.length === 0 })())
  check("review: bad args refused", (await run(review, [{ lens: "style" }], () => null)).result[0].verdict === "died")
  check("review: six lenses refused", (await run(review, ["style", "architecture", "performance", "correctness", "tests", "style"].map(lens), () => null)).result[0].verdict === "died")
}

console.log(fails.length ? "FAIL " + fails.join(" | ") : "PASS (all cases)")
process.exit(fails.length ? 1 : 0)
