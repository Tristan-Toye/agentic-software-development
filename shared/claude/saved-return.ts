// The return of a payload spawn, kept beside its payload as `<payload>.return.json` at SubagentStop, so that the
// verifier reads it from a file and no model retypes it. The payload path is the key: the workflow knows it and the
// spawn prompt carries it. Nothing here proves whose file it is: scripts/verify_return.py accepts a saved return only
// when its length and checksum equal those of the text the workflow holds.
import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs"
import { isAbsolute } from "node:path"

export const savedPathOf = (payload: string) => `${payload}.return.json`

const textOf = (content: unknown): string =>
  typeof content === "string"
    ? content
    : Array.isArray(content)
      ? content.map((b: any) => (b?.type === "text" && typeof b.text === "string" ? b.text : "")).join("")
      : ""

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
    const path = /^[ \t]*PAYLOAD_FILE:[ \t]*(.+?)[ \t]*$/m.exec(textOf(rec.message?.content))?.[1]
    return path && isAbsolute(path) && path.includes("/.agent-staging/") && existsSync(path) ? path : undefined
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
    const temp = `${out}.${process.pid}.tmp`
    const record = {
      payload,
      agent_id: String(input.agent_id ?? ""),
      agent_type: String(input.agent_type ?? ""),
      ...returnOf(transcript, input.last_assistant_message),
    }
    writeFileSync(temp, JSON.stringify(record))
    renameSync(temp, out)
    return out
  } catch {
    return undefined
  }
}
