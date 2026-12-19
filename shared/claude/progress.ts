// Automatic progress updates for the run's updates store (references/runner.md). Pure
// functions, so the hook test can call them without running the hook.
import { readFileSync } from "node:fs"
import { join } from "node:path"
import { servedByEngine } from "../read-guard"

// ---- Automatic progress updates (references/runner.md, "The updates store") ----
// The orchestrator's own tool calls already say what it is doing, so the hook turns the
// telling ones into `update` lines with `auto: true` — no model tokens. The run key is
// ASD_RUN_KEY under the runner; in an interactive run it is learnt from the first command
// that names a dossier (a dossier_edit.py, compose_payloads.py or ask_owner.py call) and
// remembered for the session.
const DOSSIER_PATH = /(\S*?)\/\.discovery\/dossiers\/([A-Z][A-Z0-9]*-\d+)[^\s'"]*\.md/

/** `<repo>.<ID>` for a dossier path: the repo is the main checkout's name, also from a worktree. */
const STUB_RECORD = /(\S*?)\/\.discovery\/analysis\/stub-(\d{4}-\d{2}-\d{2})(?:-([\w.-]+))?\.md/

function mainRepo(root: string): string | undefined {
  const common = Bun.spawnSync(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"], { stdout: "pipe", stderr: "ignore" })
  const dir = common.exitCode === 0 ? common.stdout.toString().trim() : ""
  return (dir ? dir.replace(/\/\.git\/?$/, "") : root).split("/").filter(Boolean).pop()
}

/**
 * The stub run key for a /stub record file path in `text` (a command or a file path):
 * `<repo>.stub-<date>` for `stub-<date>.md`, `<repo>.<branch slug>` for
 * `stub-<date>-<branch slug>.md` — the dashboard's key, the branch with / as -.
 */
export function keyFromStubRecord(text: string, cwd: string): string | undefined {
  const m = text.match(STUB_RECORD)
  if (!m) return undefined
  const root = m[1] ? (m[1].startsWith("/") ? m[1] : join(cwd, m[1])) : cwd
  const repo = mainRepo(root)
  return repo ? `${repo}.${m[3] ?? `stub-${m[2]}`}` : undefined
}

export function keyFromCommand(cmd: string, cwd: string): string | undefined {
  if (servedByEngine(cmd)) return undefined // a lookup the read guard ran through the engine only names a file
  const m = cmd.match(DOSSIER_PATH)
  let root: string | undefined, id: string | undefined
  if (m) { id = m[2]; root = m[1] ? (m[1].startsWith("/") ? m[1] : join(cwd, m[1])) : cwd }
  else {
    const d = cmd.match(/ask_owner\.py\s+(?:ask|note)\b.*?--dossier[ =]([A-Z][A-Z0-9]*-\d+)/)
    if (!d) return undefined
    id = d[1]
    const r = cmd.match(/--root[ =]("[^"]+"|'[^']+'|\S+)/)
    root = r ? r[1].replace(/^["']|["']$/g, "") : cwd
  }
  const common = Bun.spawnSync(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"], { stdout: "pipe", stderr: "ignore" })
  const dir = common.exitCode === 0 ? common.stdout.toString().trim() : ""
  const main = dir ? dir.replace(/\/\.git\/?$/, "") : root
  const repo = main.split("/").filter(Boolean).pop()
  return repo && id ? `${repo}.${id}` : undefined
}

const textOf = (resp: any): string =>
  typeof resp === "string" ? resp : [resp?.stdout, resp?.output, resp?.content].find((v) => typeof v === "string") ?? ""
const lastMatch = (text: string, re: RegExp) => text.split("\n").map((l) => l.trim()).filter((l) => re.test(l)).pop()
const shortCmd = (s: string) => s.replace(/\s+/g, " ").trim().slice(0, 200)

/** Whether the command starts this script, not merely names it: `ps aux | grep run_tests.py` and `cat run_tests.py.log` do not.
 *  A `{` starts a part too: the verdict guard (scripts/hooks/bash_guard.py) runs `SCRIPT | tail` as `{ SCRIPT; } > log`,
 *  and the hook after the call gets that changed command. */
export function invokes(cmd: string, script: string): boolean {
  const parts: string[] = []
  let cur = "", quote = ""
  for (const c of cmd) {
    if (quote) { if (c === quote) quote = ""; cur += c }
    else if (c === "'" || c === '"') { quote = c; cur += c }
    else if (c === ";" || c === "&" || c === "|" || c === "\n" || c === "(" || c === "{") { parts.push(cur); cur = "" }
    else cur += c
  }
  parts.push(cur)
  const name = script.replace(".", "\\.")
  const re = new RegExp(`^(?:[A-Za-z_][A-Za-z0-9_]*=\\S*\\s+)*(?:(?:timeout\\s+\\S+|nohup|time|exec|env)\\s+)*(?:\\S*python[\\d.]*\\s+(?:-\\S+\\s+)*)?["']?[^\\s"']*\\b${name}["']?(?:\\s|$)`)
  return parts.some((p) => re.test(p.trim()))
}

/** The update a tool call is worth, or undefined. */
export function updateFor(tool: string, input: any, resp: any): string | undefined {
  if (tool === "Bash") {
    const cmd = String(input?.command ?? "")
    if (servedByEngine(cmd)) return undefined // the hook after the call sees the changed command: no gate, script run or PR in it
    const out = textOf(resp)
    if (/\bdossier_edit\.py\s+log\b/.test(cmd)) {
      const q = cmd.match(/\blog\s+\S+\s+(?:'([^']*)'|"([^"]*)")/)
      return q ? `log: ${shortCmd(q[1] ?? q[2])}` : undefined
    }
    if (invokes(cmd, "run_tests.py")) {
      const s = lastMatch(out, /^passed \d+\s+failed \d+/)
      if (s) return `suite: ${s}`
      if (/\s--(?:help|print-cmd|selftest)\b|\s-h\b/.test(cmd)) return undefined
      // A detached run (`--detach`) or a background Bash call has not run yet: its `--wait` call reports the result.
      if (/\s--detach\b/.test(cmd) || /running in background|moved to the background/i.test(out) || (resp && typeof resp === "object" && (resp.backgroundTaskId || resp.background_task_id))) return "suite started"
      return "suite run finished"
    }
    if (invokes(cmd, "run_gates.py")) {
      // The verdict guard's own last line (`[verdict guard] exit=...`) is not the gates' line.
      const s = out.split("\n").map((l) => l.trim()).filter((l) => l && !l.startsWith("[verdict guard]")).pop()
      return s ? `gates: ${shortCmd(s)}` : undefined
    }
    if (/\bgh\s+pr\s+create\b/.test(cmd)) {
      const u = out.match(/https:\/\/github\.com\/\S+\/pull\/\d+/)
      return u ? `PR opened: ${u[0]}` : undefined
    }
    if (/\bgh\s+pr\s+merge\b/.test(cmd)) return `PR merged: ${shortCmd(cmd.replace(/^.*gh\s+pr\s+merge\s*/, ""))}`
    return undefined
  }
  if (tool === "Workflow") {
    const name = String(input?.name ?? input?.scriptPath ?? "workflow").split("/").pop()
    const n = Array.isArray(input?.args) ? ` — ${input.args.length} agent(s)` : ""
    return `workflow started: ${name}${n}`
  }
  return undefined
}


/**
 * The spawn line for an Agent call: one line (agent type and description, never the
 * prompt) with a status. A background launch is `running` until SubagentStop closes it by
 * `agent_id`; a foreground call has already returned, so it is `done`.
 */
export function spawnFor(input: any, resp: any): { text: string; agent_id?: string; status: string } | undefined {
  if (!input) return undefined
  const type = String(input.subagent_type ?? "agent").replace(/^.*:/, "")
  const text = `${type}: ${shortCmd(String(input.description ?? ""))}`
  const raw = typeof resp === "string" ? resp : JSON.stringify(resp ?? "")
  const id = (typeof resp === "object" && resp && (resp.agentId || resp.agent_id)) || raw.match(/agentId[\\"]*:\s*[\\"]*([A-Za-z0-9_-]{6,})/)?.[1]
  const background = input.run_in_background === true || /launched successfully|running in the background/i.test(raw)
  return { text, agent_id: id ? String(id) : undefined, status: background ? "running" : "done" }
}

/** The status a subagent ends with, from its last message: a GAP or contract change stands out. */
export function endStatus(lastMessage: string): string {
  const kinds = String(lastMessage ?? "").split("\n").map(gatedKind)
  if (kinds.includes("contract-change")) return "contract-change"
  if (kinds.includes("gap")) return "gap"
  return "done"
}
/**
 * A `GAP:` / `CONTRACT-CHANGE:` line that reports a real one ("gap" / "contract-change"), else "". `GAP: none` (any
 * case, trailing punctuation or a sentence after it) is no gap. The same rule as `gatedKind` in workflows/phase4-wave.js.
 */
const NONE_RE = /^none\s*(?:[^\w\s].*)?$/i

export function gatedKind(line: string): "" | "gap" | "contract-change" {
  const m = /^\s*(?:[-*>]\s*)?(GAP|CONTRACT-CHANGE)\s*:\s*(.*)$/.exec(String(line))
  if (!m || NONE_RE.test(m[2].trim())) return ""
  return m[1] === "GAP" ? "gap" : "contract-change"
}

/**
 * What a payload works on, for the spawn table: its `TITLE:` line or first heading; else (a field-only payload, such
 * as an implementer fix) the files of its `OWNED_PATHS:` block, prefixed `fix:` in `MODE: fix`, or the first line of
 * its `FAILURES:`/`WORK_PACKAGE:` block. "" when unreadable or none of these is there.
 */
export function payloadTitle(path: string): string {
  try { return payloadSubject(readFileSync(path, "utf8").slice(0, 16_000)) } catch { return "" }
}
/** `payloadTitle` on the payload's text. */
export function payloadSubject(text: string): string {
  const t = text.match(/^TITLE:\s*(.+)$/m) ?? text.match(/^\s*#{2,3}\s+(?:CR-\d+[:.]?\s*)?(.+)$/m) ?? text.match(/^\s*#\s+(?!compose_payloads)(.+)$/m)
  if (t) return t[1].trim().slice(0, 100)
  const fix = /^MODE:\s*fix\b/m.test(text) ? "fix: " : ""
  const files = fieldLines(text, "OWNED_PATHS").filter((l) => /^[\w./*@-]+$/.test(l)).map((l) => l.split("/").pop()!)
  if (files.length) return (fix + files.slice(0, 4).join(", ") + (files.length > 4 ? ` +${files.length - 4}` : "")).slice(0, 100)
  const first = fieldLines(text, "FAILURES")[0] ?? fieldLines(text, "WORK_PACKAGE")[0]
  return first ? (fix + first).slice(0, 100) : ""
}
/** The lines of a `NAME: |` block (or the value of a one-line `NAME: value`), trimmed, blanks dropped. */
function fieldLines(text: string, name: string): string[] {
  const m = new RegExp(`^${name}:[ \\t]*(.*)$`, "m").exec(text)
  if (!m) return []
  if (m[1].trim() && m[1].trim() !== "|") return [m[1].trim()]
  const out: string[] = []
  for (const l of text.slice(m.index + m[0].length + 1).split("\n")) { if (!/^\s/.test(l) && l.trim()) break; if (l.trim()) out.push(l.trim()) }
  return out
}
const cell = (s: string) => s.replace(/\|/g, "\\|").replace(/\s+/g, " ").trim()

/**
 * The step a tool call is about to take, as a short owner-facing line (PreToolUse), or undefined. A wave or review
 * workflow lists its agents as a small table (agent, label, what it works on); a test, gate or PR call names itself.
 * `title` reads a payload's title; injectable for tests.
 */
export function stepFor(tool: string, input: any, title: (path: string) => string = payloadTitle): string | undefined {
  const i = input ?? {}
  if (tool === "Workflow") {
    const name = String(i.name ?? i.scriptPath ?? "workflow").split("/").pop()!.replace(/^.*:/, "").replace(/\.js$/, "")
    let args: any = i.args
    if (typeof args === "string") { try { args = JSON.parse(args) } catch { args = undefined } }
    const list: any[] = Array.isArray(args) ? args : Array.isArray(args?.payloads) ? args.payloads : []
    if (!list.length) return `Starting the ${name} workflow`
    const rows = list.slice(0, 20).map((a) => {
      const type = String(a?.agentType ?? a?.kind ?? "agent").replace(/^.*:/, "")
      const what = (a?.payloadPath ? title(String(a.payloadPath)) : "") || (Array.isArray(a?.owned) ? a.owned.join(", ") : "") || String(a?.lens ?? "")
      return `| ${cell(type)} | ${cell(String(a?.label ?? ""))} | ${cell(what).slice(0, 120)} |`
    })
    const more = list.length > 20 ? `\n…and ${list.length - 20} more` : ""
    return `Spawning ${list.length} agent${list.length === 1 ? "" : "s"} (${name}):\n\n| Agent | Label | Works on |\n|---|---|---|\n${rows.join("\n")}${more}`
  }
  if (tool === "Skill") {
    const s = String(i.skill ?? "").replace(/^.*:/, "")
    return s ? `Starting ${s}` : undefined
  }
  if (tool !== "Bash") return undefined
  const cmd = String(i.command ?? "")
  if (servedByEngine(cmd)) return undefined
  const what = typeof i.description === "string" && i.description.trim() ? `: ${i.description.trim().slice(0, 140)}` : ""
  if (invokes(cmd, "run_tests.py")) {
    if (/\s--(?:help|print-cmd|selftest|digest)\b|\s-h\b/.test(cmd)) return undefined
    if (/\s--wait\b/.test(cmd)) return "Waiting for the test run to finish"
    const names = [...cmd.matchAll(/\s--test[ =](\S+)/g)].map((m) => m[1].replace(/^["']|["']$/g, ""))
    return `Running tests${what}${names.length ? ` (${names.slice(0, 5).join(", ")}${names.length > 5 ? ", …" : ""})` : ""}`
  }
  if (invokes(cmd, "run_gates.py")) return `Running the gates${what}`
  if (/\bwait_ci\.py\b/.test(cmd)) return "Waiting for CI on the pull request"
  if (/\bgh\s+pr\s+create\b/.test(cmd)) return "Opening the pull request"
  if (/\bgit\s+push\b/.test(cmd)) return "Pushing the branch"
  if (/\bgit\s+merge\b/.test(cmd) && !/--abort/.test(cmd)) return `Merging${what}`
  return undefined
}
