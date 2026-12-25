// The runner's slot cap and why, for the dashboard's "Running now" header: scripts/run_dossier.py writes
// `slots-cap.json` into the runs dir: `cap` is the slots of all accounts together (N per account times the accounts,
// 0 for no limit) and `reason` the per-account state, e.g. "5 per account: gmail 2/5, main 4/5"
// (references/runner.md, "Run slots: a fixed cap per account").
import { readFileSync } from "node:fs"
import { join } from "node:path"
import { runsDir } from "./runstore.ts"

export type SlotsReading = { cap: number; reason: string; ts: number }

/** The cap record, or null when there is none, it is unreadable, or no runner has written it for `maxAgeS` seconds. */
export function slotsReading(dir = runsDir(), now = Date.now() / 1000, maxAgeS = 900): SlotsReading | null {
  try {
    const j = JSON.parse(readFileSync(join(dir, "slots-cap.json"), "utf8"))
    if (typeof j?.cap !== "number" || typeof j?.ts !== "number" || now - j.ts > maxAgeS) return null
    return { cap: j.cap, reason: String(j.reason ?? ""), ts: j.ts }
  } catch { return null }
}
