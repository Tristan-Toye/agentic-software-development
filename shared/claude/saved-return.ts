// The return of a payload spawn, kept at SubagentStop in the returns directory of this machine (../saved-path.ts) under
// a hash of the payload path, so that the verifier reads it from a file and no model retypes it. The payload path is the
// key: the workflow knows it and the spawn prompt carries it. Nothing here proves whose file it is:
// scripts/verify_return.py accepts a saved return only when its length and checksum equal those of the text the workflow
// holds.
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, statSync, unlinkSync, writeFileSync } from "node:fs"
import { isAbsolute, join, resolve } from "node:path"
import { returnsDir, savedPathOf } from "../saved-path"
import { textOf } from "./common"

// A return is read minutes after it is saved; older files go.
const KEEP_MS = 7 * 24 * 3600 * 1000

function prune(dir: string) {
  for (const name of readdirSync(dir)) {
    try {
      const file = join(dir, name)
      if (Date.now() - statSync(file).mtimeMs > KEEP_MS) unlinkSync(file)
    } catch {
      // another stop removed it
    }
  }
}

// The payload the spawn prompt (the transcript's first user message) points at. A workflow's prompt arrives indented.
// Only a file that exists under a staging area counts.
export function payloadOf(transcript: string): string | undefined {
  for (const line of transcript.split("\n")) {
    if (!line.includes('"user"')) continue
    let rec: any
    try {
      rec = JSON.parse(line)
    } catch {
      continue
    }
    if (rec?.type !== "user") continue
    const named = /^[ \t]*PAYLOAD_FILE:[ \t]*(.+?)[ \t]*$/m.exec(textOf(rec.message?.content))?.[1]
    // resolved first: a `..` segment must not leave the staging area
    const path = named && isAbsolute(named) ? resolve(named) : ""
    return path.includes("/.agent-staging/") && existsSync(path) ? path : undefined
  }
  return undefined
}

// What the spawn handed back: the structured object of a schema agent, else the message of its report tool, else its
// closing text.
export function returnOf(transcript: string, lastMessage: unknown): { text: string | null; structured: unknown } {
  let structured: unknown = null
  let handback: string | null = null
  let last = ""
  for (const line of transcript.split("\n")) {
    if (!line.includes('"assistant"')) continue
    let rec: any
    try {
      rec = JSON.parse(line)
    } catch {
      continue
    }
    if (rec?.type !== "assistant" || !Array.isArray(rec.message?.content)) continue
    for (const block of rec.message.content) {
      if (block?.type === "text" && block.text?.trim()) last = block.text
      if (block?.type !== "tool_use") continue
      if (block.name === "StructuredOutput") structured = block.input ?? null
      if (block.name === "SubagentHandback" && typeof block.input?.message === "string") handback = block.input.message
    }
  }
  const closing = typeof lastMessage === "string" && lastMessage.trim() !== "" ? lastMessage : last
  return { text: handback ?? (closing || null), structured }
}

// Writes the saved return of one SubagentStop input; does nothing for an agent with no payload. Never throws.
export function saveReturn(input: any): string | undefined {
  try {
    const file = input?.agent_transcript_path
    if (typeof file !== "string" || !existsSync(file)) return undefined
    const transcript = readFileSync(file, "utf8")
    const payload = payloadOf(transcript)
    if (!payload) return undefined
    const out = savedPathOf(payload)
    mkdirSync(returnsDir(), { recursive: true, mode: 0o700 })
    const temp = `${out}.${process.pid}.tmp`
    const record = {
      payload,
      agent_id: String(input.agent_id ?? ""),
      agent_type: String(input.agent_type ?? ""),
      ...returnOf(transcript, input.last_assistant_message),
    }
    writeFileSync(temp, JSON.stringify(record), { mode: 0o600 })
    renameSync(temp, out)
    prune(returnsDir())
    return out
  } catch {
    return undefined
  }
}
