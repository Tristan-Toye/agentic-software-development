// The return of a payload spawn, kept at SubagentStop in the returns directory of this machine (../saved-path.ts) under
// a hash of the payload path, so that the verifier reads it from a file and no model retypes it. The payload path is the
// key: the workflow knows it and the spawn prompt carries it. Nothing here proves whose file it is:
// scripts/verify_return.py accepts a saved return only when its length and checksum equal those of the text the workflow
// holds.
import { spawnSync } from "node:child_process"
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

// The spawn prompt: the transcript's first user message.
function promptOf(transcript: string): string {
  for (const line of transcript.split("\n")) {
    if (!line.includes('"user"')) continue
    let rec: any
    try {
      rec = JSON.parse(line)
    } catch {
      continue
    }
    if (rec?.type === "user") return textOf(rec.message?.content)
  }
  return ""
}

// The payload the spawn prompt points at. A workflow's prompt arrives indented. Only a file that exists under a
// staging area counts.
export function payloadOf(transcript: string): string | undefined {
  const named = /^[ \t]*PAYLOAD_FILE:[ \t]*(.+?)[ \t]*$/m.exec(promptOf(transcript))?.[1]
  // resolved first: a `..` segment must not leave the staging area
  const path = named && isAbsolute(named) ? resolve(named) : ""
  return path.includes("/.agent-staging/") && existsSync(path) ? path : undefined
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

// A proof lens's pasted payload names its CAPTURES manifest, and compose_payloads.py left the live dossier's path
// beside it: append the `PROOF-REVIEW:` lines of the return (scripts/proof_run.py review-log). Never throws or prints.
export function logProofReview(input: any): void {
  try {
    const file = input?.agent_transcript_path
    if (typeof file !== "string" || !String(input.agent_type ?? "").endsWith("reviewer") || !existsSync(file)) return
    const transcript = readFileSync(file, "utf8")
    const prompt = promptOf(transcript)
    if (!/^[ \t]*LENS:[ \t]*proof[ \t]*$/m.test(prompt)) return
    const captures = /^[ \t]*CAPTURES:[ \t]*`?(.+?)`?[ \t]*$/m.exec(prompt)?.[1]
    if (!captures || !isAbsolute(captures) || !existsSync(captures + ".build-log")) return
    const dossier = readFileSync(captures + ".build-log", "utf8").trim()
    const { text } = returnOf(transcript, input.last_assistant_message)
    if (!dossier.endsWith(".md") || !existsSync(dossier) || !text) return
    const script = join(import.meta.dir, "..", "..", "scripts", "proof_run.py")
    spawnSync("python3", [script, "review-log", "--log", dossier, "--return", "-"], {
      input: text,
      stdio: ["pipe", "ignore", "ignore"],
      timeout: 3000,
    })
  } catch {
    // the orchestrator logs the lines itself when the build log holds none
  }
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
