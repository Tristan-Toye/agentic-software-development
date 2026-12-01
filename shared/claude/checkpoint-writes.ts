// What a Claude Code phase_checkpoint does besides recording: append its `log` lines to the
// dossier's ## Build log and post its `note` to the owner. Both go through the scripts that
// already own those writes, so there is one lock and one format:
//   `dossier_edit.py log <dossier> <line>...`  (flock, skips a line already present), then
//   `dossier_edit.py commit <dossier>` (LRN-0137: a tracked dossier is committed on the run's branch)
//   `ask_owner.py note --root R --dossier ID --stage S --text T`  (the dashboard's and Slack's source)
// opencode does not call this: the fields are Claude-only (shared/tools.ts `hosts`).
// It also overwrites the run's resume block (`resume_pack.py --write-block`), the document the
// runner's next session starts from: `<main checkout>/.discovery/resume/<run key>.md`.
import { existsSync, readFileSync, realpathSync } from "node:fs"
import { spawnSync } from "node:child_process"
import { basename, dirname, isAbsolute, join, resolve } from "node:path"

const PLUGIN_ROOT = join(dirname(realpathSync(import.meta.path)), "..", "..")

export type CheckpointWrites = { dossier?: string; log?: string[]; note?: string | boolean }

// The dossier's id (its front matter `id:`, else the file name) and the repo root it sits in
// (the directory above `.discovery/dossiers/`, which is the worktree for a worktree's copy).
export function dossierIdentity(dossier: string, projectDir: string): { id: string; root: string } {
  let id = basename(dossier).replace(/\.md$/, "")
  try {
    const m = /^id:\s*(\S+)\s*$/m.exec(readFileSync(dossier, "utf8").split("\n---")[0])
    if (m) id = m[1]
  } catch {}
  const at = dossier.lastIndexOf("/.discovery/dossiers/")
  return { id, root: at > 0 ? dossier.slice(0, at) : projectDir }
}

function py(script: string, args: string[], cwd: string, input?: string): { ok: boolean; out: string } {
  const r = spawnSync("python3", [join(PLUGIN_ROOT, "scripts", script), ...args], { cwd, encoding: "utf8", timeout: 30000, input })
  const out = `${r.stdout ?? ""}${r.stderr ?? ""}`.trim().split("\n").slice(-2).join(" ")
  return { ok: r.status === 0, out }
}

// The lines to add to the checkpoint's result ("" when there is nothing to write).
export function applyCheckpointWrites(w: CheckpointWrites, phase: string, summary: string, projectDir: string): string {
  const lines = (w.log ?? []).filter((l) => typeof l === "string" && l.trim())
  const note = w.note === true ? summary : typeof w.note === "string" && w.note.trim() ? w.note : ""
  if (!lines.length && !note) return ""
  if (!w.dossier) return "\n\nbuild log and note NOT written: pass `dossier` (the live dossier's path) with `log` or `note`."
  const dossier = isAbsolute(w.dossier) ? w.dossier : resolve(projectDir, w.dossier)
  if (!existsSync(dossier)) return `\n\nbuild log and note NOT written: no dossier at ${dossier}.`
  const out: string[] = []
  if (lines.length) {
    const r = py("dossier_edit.py", ["log", dossier, ...lines], projectDir)
    out.push(r.ok ? `build log: ${r.out.replace(/^dossier_edit:\s*/, "")}` : `build log NOT written: ${r.out}`)
    // LRN-0137: a tracked dossier's phase edits are committed on the run's own branch as the phase
    // closes; on the shared checkout's branch the commit is refused and the line says what to do.
    if (r.ok) {
      const c = py("dossier_edit.py", ["commit", dossier], projectDir)
      out.push(c.ok ? `dossier commit: ${c.out.replace(/^dossier_edit:\s*/, "")}` : `dossier NOT committed: ${c.out.replace(/^dossier_edit:\s*/, "")}`)
    }
  }
  if (note) {
    const { id, root } = dossierIdentity(dossier, projectDir)
    const r = py("ask_owner.py", ["note", "--root", root, "--dossier", id, "--stage", phase, "--text", note], projectDir)
    out.push(r.ok ? "owner note: posted" : `owner note NOT posted: ${r.out}`)
  }
  return "\n\n" + out.join("\n")
}

// Overwrite the run's resume block with this checkpoint: where the run stands, for a fresh session to
// start from. The run is the runner's (ASD_RUN_KEY), else the one the `dossier` field names; with
// neither there is no run to name the block after and nothing is written. `rules` is the learned-rules
// block of the next phase, so the fresh session has it without a checkpoint of its own.
export function writeResumeBlock(w: CheckpointWrites, phase: string, summary: string, projectDir: string, rules = ""): string {
  const run = (process.env.ASD_RUN_KEY ?? "").trim()
  const dossier = w.dossier ? (isAbsolute(w.dossier) ? w.dossier : resolve(projectDir, w.dossier)) : ""
  if (!run && !(dossier && existsSync(dossier))) return ""
  const args = ["--write-block", "--root", projectDir, ...(run ? ["--run", run] : ["--dossier", dossier])]
  const r = py("resume_pack.py", args, projectDir, JSON.stringify({ phase, summary, rules: rules.trim() }))
  return "\n\n" + (r.ok ? r.out : `resume block NOT written: ${r.out}`)
}
