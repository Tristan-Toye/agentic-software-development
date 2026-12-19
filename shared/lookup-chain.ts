import { closeSync, openSync, readSync, statSync } from "node:fs"
import { program, simpleCommands } from "./read-guard"

// The lookup-chain hint. In the recorded orchestrator sessions the responses whose tool calls were all lookups
// (a Bash reader, a grep, `ls`, `find`; Read, Grep, Glob; the navigation tools) cost 28% of the run, and 88% of all
// responses make exactly one call, so a lookup chain is a row of one-call turns that one response with several calls
// would replace. After the Nth such response in a row the orchestrator gets one hint, once per chain; any response with
// another call, or with none, or a new user message, ends the chain. Pure functions: the hook passes the transcript.

export type ToolUse = { id: string; name: string; input: Record<string, any> }
export type Response = { id: string; uses: ToolUse[] } | "break"

const NAV_LOOKUPS = /^mcp__.+__(?:code_outline|code_item|code_find|code_callers|code_search|code_grep|doc_section|ref_section|arch_find)$/
const BASH_LOOKUPS = new Set(["cd", "ls", "find", "grep", "egrep", "fgrep", "rg", "ugrep", "sed", "head", "tail", "cat", "less", "bat", "wc", "echo", "printf", "pwd", "tree", "stat", "file", "sort", "uniq", "cut", "awk", "basename", "dirname", "realpath", "du", "test", "which"])

// Whether a Bash command only looks something up: every simple command is a reader or a lister, none writes
// (`sed -i`, `find -delete` or `-exec`, a redirect to anything but /dev/null, a here-document).
export function isLookupBash(command: string): boolean {
  const commands = simpleCommands(command.replace(/\s\d*>&\d(?=\s|$|[;&|])/g, ""))
  if (commands.length === 0) return false
  return commands.every((words) => {
    const { name, args } = program(words)
    if (words.some((w) => w.startsWith("<<"))) return false
    for (let i = 0; i < words.length; i++) {
      const m = /^(?:\d*|&)>>?(.*)$/.exec(words[i])
      if (!m) continue
      const target = m[1] === "" ? (words[++i] ?? "") : m[1]
      if (!["/dev/null", "&1", "&2"].includes(target)) return false
    }
    if (name === "python3" || name === "python") return (args[0] ?? "").endsWith("/scripts/code_nav.py") && args[1] !== "replace"
    if (!BASH_LOOKUPS.has(name)) return false
    if (name === "sed") return !args.some((a) => a === "--in-place" || /^-[A-Za-z]*i/.test(a))
    if (name === "find") return !args.some((a) => ["-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf"].includes(a))
    return true
  })
}

export function isLookupCall(tool: string, input: Record<string, any>): boolean {
  if (tool === "Read" || tool === "Grep" || tool === "Glob") return true
  if (tool === "Bash") return isLookupBash(String(input?.command ?? ""))
  return NAV_LOOKUPS.test(tool)
}

/** The main-chain responses in a transcript's tail, oldest first: the tool calls of each assistant message (its
 *  records share one message id), and a "break" for each user message that is not a tool result. */
export function responsesOf(text: string): Response[] {
  const out: Response[] = []
  for (const line of text.split("\n")) {
    if (!line.includes('"assistant"') && !line.includes('"user"')) continue
    let rec: any
    try {
      rec = JSON.parse(line)
    } catch {
      continue
    }
    if (rec?.isSidechain || rec?.isMeta) continue
    const content = rec?.message?.content
    if (rec?.type === "assistant") {
      const id = String(rec.message?.id ?? "")
      const last = out[out.length - 1]
      const response = last && last !== "break" && id !== "" && last.id === id ? last : { id, uses: [] as ToolUse[] }
      if (response !== last) out.push(response)
      for (const b of Array.isArray(content) ? content : [])
        if (b?.type === "tool_use") response.uses.push({ id: String(b.id), name: String(b.name), input: b.input ?? {} })
    } else if (rec?.type === "user") {
      if (typeof content === "string" || (Array.isArray(content) && content.some((b: any) => b?.type !== "tool_result"))) out.push("break")
    }
  }
  return out
}

/** The last `bytes` of a file as text, from a whole line on. */
export function tailOf(path: string, bytes = 512 * 1024): string {
  const fd = openSync(path, "r")
  try {
    const size = statSync(path).size
    const start = Math.max(0, size - bytes)
    const buf = Buffer.alloc(size - start)
    readSync(fd, buf, 0, buf.length, start)
    const text = buf.toString("utf8")
    return start > 0 ? text.slice(text.indexOf("\n") + 1) : text
  } finally {
    closeSync(fd)
  }
}

export const chainHintText = (n: number) =>
  `[lookup chain] The last ${n} responses made only lookups. Send the lookups you still need together in one response ` +
  "(several tool calls; `code_item` and `doc_section` take several items with ` | `), and hand a question that needs " +
  "more than that to `code-scout`, which answers with `path:line` rows for a fraction of the cost."

/** Whether the hint is due now. A chain is the run of lookup responses that ends the transcript, named by the id of
 *  its first response: `hinted` is the chain the hint was already given for, so a later chain, even one that a
 *  response with no call broke off with no hook run in between, gets its own. The hint comes with the last call of
 *  the response that completes the Nth lookup response, `toolUseId` when the host names it. */
export function chainStep(responses: Response[], toolUseId: string | undefined, threshold: number, hinted: string | undefined): { hinted: string | undefined; text?: string } {
  let run = 0
  let first = ""
  let lastUse: string | undefined
  for (let i = responses.length - 1; i >= 0; i--) {
    const r = responses[i]
    if (r === "break" || r.uses.length === 0 || !r.uses.every((u) => isLookupCall(u.name, u.input))) break
    if (run === 0) lastUse = r.uses[r.uses.length - 1].id
    first = r.id
    run++
  }
  if (run === 0 || threshold < 1 || hinted === first) return { hinted }
  if (run >= threshold && (toolUseId === undefined || toolUseId === lastUse)) return { hinted: first, text: chainHintText(run) }
  return { hinted }
}
