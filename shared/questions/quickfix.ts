// The /quick-fix record per repo: <agentic dir>/quick-fix/<repo>.jsonl, one JSON line per fix, written by
// scripts/quick_fix.py record. The agentic dir is ASD_AGENTIC_DIR, else ~/.agentic.
import { readFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"

export type QuickFix = { at: string; branch: string; pr: string; base: string; ticket: string; cause: string; files: number; summary: string }

export const quickFixDir = (): string => join(process.env.ASD_AGENTIC_DIR || join(homedir(), ".agentic"), "quick-fix")

/** The newest `limit` quick fixes of one repo, newest first; none (or an unreadable file) is an empty list. */
export function quickFixesOf(repo: string, limit = 20, dir = quickFixDir()): QuickFix[] {
  if (!/^[\w.-]+$/.test(repo)) return []
  let text = ""
  try { text = readFileSync(join(dir, `${repo}.jsonl`), "utf8") } catch { return [] }
  const s = (v: unknown) => (typeof v === "string" ? v : "")
  const rows: QuickFix[] = []
  for (const line of text.split("\n")) {
    try {
      const j = JSON.parse(line)
      if (j && typeof j.at === "string" && Number.isFinite(Date.parse(j.at))) {
        rows.push({ at: j.at, branch: s(j.branch), pr: s(j.pr), base: s(j.base), ticket: s(j.ticket), cause: s(j.cause), files: Number.isInteger(j.files) ? j.files : 0, summary: s(j.summary) })
      }
    } catch { /* a broken line is skipped */ }
  }
  return rows.slice(-limit).reverse()
}
