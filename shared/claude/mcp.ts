// A minimal stdio MCP server (JSON-RPC 2.0, newline-delimited) for the Claude Code plugin.
// It serves the tools of shared/tools.ts: code_outline, code_item, code_find, code_callers,
// code_search, code_grep, doc_section, ref_section, arch_find, code_replace, phase_checkpoint (the code_* set as the
// repository profile's nav.* switches allow: navTools in shared/tools.ts). Registered by the plugin's .mcp.json, so
// Claude Code names them mcp__plugin_agentic-software-development_nav__<tool>.
//
// The code_* tools run scripts/code_nav.py in CLAUDE_PROJECT_DIR (Claude Code sets it in
// a stdio server's environment to the project root), else the process's cwd.
// phase_checkpoint cannot cut Claude Code's history: it validates and confirms; its record
// is the tool call itself in the session transcript, which the SessionStart(compact) hook
// reads back after a compaction.
import { MAX_SUMMARY_CHARS, TOOL, validateCheckpoint } from "../checkpoint"
import { applyCheckpointWrites, writeResumeBlock } from "./checkpoint-writes"
import { learnedRulesFor, rulesOnce } from "../ledger"
import { loadProfile } from "../profile"
import { describeTool, inputSchema, navTools, type ToolDef } from "../tools"

// The tools this repository offers (the profile's nav.* switches), read once per server: a session's profile does
// not change under it. A profile that does not load keeps the full list; the session-start hook reports the error,
// and code_nav.py refuses every navigation request until it is fixed.
const projectDir = () => process.env.CLAUDE_PROJECT_DIR || process.cwd()
let offered: ToolDef[] | undefined
function tools(): ToolDef[] {
  if (!offered) {
    const r = loadProfile(projectDir())
    offered = navTools("profile" in r ? r.profile.nav : undefined)
  }
  return offered
}
const toolByName = (name: string) => tools().find((t) => t.name === name)

// One stdio server per Claude Code session: what this session's checkpoint results already said.
const session: { block?: string; explained?: boolean } = {}

const SERVER = { name: "agentic-software-development-nav", version: "1.8.0" }
const SUPPORTED = ["2025-06-18", "2025-03-26", "2024-11-05"]

type Rpc = { jsonrpc?: string; id?: string | number | null; method?: string; params?: any }

const text = (s: string, isError = false) => ({ content: [{ type: "text", text: s }], ...(isError ? { isError: true } : {}) })

function checkArgs(def: ToolDef, args: unknown): string | undefined {
  if (!args || typeof args !== "object" || Array.isArray(args)) return "arguments must be an object"
  const a = args as Record<string, unknown>
  for (const p of def.params) {
    const v = a[p.name]
    if (v === undefined || v === null) {
      if (!p.optional) return `missing required argument "${p.name}"`
      continue
    }
    if (p.type === "array") {
      if (!Array.isArray(v) || v.some((x) => typeof x !== "string")) return `argument "${p.name}" must be an array of strings`
      continue
    }
    if (p.type === "string|boolean") {
      if (typeof v !== "string" && typeof v !== "boolean") return `argument "${p.name}" must be a string or a boolean`
      continue
    }
    if (typeof v !== p.type) return `argument "${p.name}" must be a ${p.type}`
    if (p.enum && !p.enum.includes(v as string)) return `argument "${p.name}" must be one of ${p.enum.join(", ")}`
  }
  return undefined
}

async function callTool(name: string, args: unknown) {
  const def = toolByName(name)
  if (!def) return undefined
  const bad = checkArgs(def, args)
  if (bad) return text(`${name}: ${bad}`, true)
  const a = args as Record<string, any>
  if (name === TOOL) {
    const why = validateCheckpoint(a.phase, a.summary)
    if (why) return text(`${TOOL}: refused — ${why}`, true)
    const dir = process.env.CLAUDE_PROJECT_DIR || process.cwd()
    const rules = learnedRulesFor(dir, a.phase, a.summary)
    const wrote = applyCheckpointWrites(a, a.phase, a.summary, dir) + writeResumeBlock(a, a.phase, a.summary, dir, rules)
    const first = !session.explained
    session.explained = true
    return text(
      `${TOOL}: recorded after ${a.phase} (summary ${a.summary.length} of ${MAX_SUMMARY_CHARS} characters).` +
        (first
          ? " Claude Code compacts on its own and cannot be cut from here; after the next compaction this checkpoint " +
            "and every earlier one are restored into your context with the original task."
          : "") +
        wrote +
        rulesOnce(rules, session),
    )
  }
  const out = await def.execute!(a, { directory: process.env.CLAUDE_PROJECT_DIR || process.cwd() })
  return text(out, out.startsWith("code_nav failed"))
}

async function handle(msg: Rpc): Promise<object | undefined> {
  const reply = (result: object) => ({ jsonrpc: "2.0", id: msg.id, result })
  const fail = (code: number, message: string) => ({ jsonrpc: "2.0", id: msg.id ?? null, error: { code, message } })
  if (msg.id === undefined) return undefined // a notification: never answered
  switch (msg.method) {
    case "initialize": {
      const asked = msg.params?.protocolVersion
      return reply({
        protocolVersion: SUPPORTED.includes(asked) ? asked : SUPPORTED[0],
        capabilities: { tools: {} },
        serverInfo: SERVER,
      })
    }
    case "ping":
      return reply({})
    case "tools/list":
      return reply({
        tools: tools().map((def) => ({ name: def.name, description: describeTool(def, "claude"), inputSchema: inputSchema(def), _meta: { "anthropic/alwaysLoad": true } })),
      })
    case "tools/call": {
      try {
        const result = await callTool(String(msg.params?.name ?? ""), msg.params?.arguments ?? {})
        return result ? reply(result) : fail(-32602, `unknown tool: ${msg.params?.name}`)
      } catch (err) {
        return reply(text(`${msg.params?.name}: ${String(err)}`, true))
      }
    }
    default:
      return fail(-32601, `method not found: ${msg.method}`)
  }
}

// Requests are answered as each one finishes (JSON-RPC matches replies by id), so a slow lookup never holds up a
// ping, a checkpoint or another lookup (a checkpoint takes no slot). At most MAX_PARALLEL tool calls run at once; the rest wait their turn.
const MAX_PARALLEL = 4
let running = 0
const waiting: (() => void)[] = []
async function slot<T>(work: () => Promise<T>): Promise<T> {
  if (running >= MAX_PARALLEL) await new Promise<void>((go) => waiting.push(go))
  running++
  try {
    return await work()
  } finally {
    running--
    waiting.shift()?.()
  }
}
const inFlight = new Set<Promise<void>>()
function onLine(line: string) {
  if (!line.trim()) return
  let msg: Rpc
  try {
    msg = JSON.parse(line)
  } catch {
    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "parse error" } }) + "\n")
    return
  }
  // A checkpoint is answered at once; only the lookups share the slots.
  const isLookup = msg.method === "tools/call" && msg.params?.name !== TOOL
  const work = isLookup ? slot(() => handle(msg)) : handle(msg)
  const done = work.then((out) => {
    if (out) process.stdout.write(JSON.stringify(out) + "\n")
  })
  inFlight.add(done)
  done.finally(() => inFlight.delete(done))
}

const decoder = new TextDecoder()
let buffer = ""
for await (const chunk of Bun.stdin.stream()) {
  buffer += decoder.decode(chunk, { stream: true })
  let at: number
  while ((at = buffer.indexOf("\n")) !== -1) {
    onLine(buffer.slice(0, at))
    buffer = buffer.slice(at + 1)
  }
}
onLine(buffer)
await Promise.all(inFlight)
