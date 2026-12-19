// The build model, per repository: one switch, `referee` (spec: references/runner.md, "The build-model switch").
// On, the default: a fresh /work-on, and Phases 5 to 8 of a fresh /plan, start on the refereed model and send each ruling to the referee, which runs on
// the default model. Off: the run starts on the default model. The runner reads the same file when a run starts
// (scripts/run_dossier.py `referee_default`). A missing file, repository or key reads as on; the entry `*` is the
// switch of every repository with no entry of its own. The two model ids come from scripts/model_policy.py.
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { dirname, join } from "node:path"
import { readJsonAsync } from "./asyncio.ts"

export type PolicyModels = { judge: string; driver: string }
export type BuildModelView = { repo: string; referee: boolean } & PolicyModels

export const buildModelFile = (): string => process.env.ASD_BUILD_MODEL_FILE || join(homedir(), ".agentic", "build-model.json")

const POLICY = join(import.meta.dir, "..", "..", "scripts", "model_policy.py")

/** The two model ids that scripts/model_policy.py states: `judge` is DEFAULT_MODEL (the referee), `driver` is REFEREED_MODEL (the session that builds). */
export function policyModels(text: string = readFileSync(POLICY, "utf8")): PolicyModels {
  const id = (name: string): string => new RegExp(`^${name} = "([^"]+)"`, "m").exec(text)?.[1] ?? ""
  return { judge: id("DEFAULT_MODEL"), driver: id("REFEREED_MODEL") }
}

let models: PolicyModels | null = null

const isObject = (x: unknown): boolean => !!x && typeof x === "object" && !Array.isArray(x)

/** The switch of `repo` in the parsed file `all`: its own entry, else the entry `*`; on unless that entry says `referee: false`. */
function entryOn(all: any, repo: string): boolean {
  const e = isObject(all?.[repo]) ? all[repo] : all?.["*"]
  return !(isObject(e) && e.referee === false)
}

function readAll(file: string): Record<string, any> | null {
  if (!existsSync(file)) return {}
  try { const j = JSON.parse(readFileSync(file, "utf8")); return isObject(j) ? j : null } catch { return null }
}

/** Whether the switch of `repo` is on. A file that does not parse reads as on, as in the runner. */
export function refereeOn(repo: string, file = buildModelFile()): boolean {
  return entryOn(readAll(file), repo)
}

/** The switch of each repository with the two model ids. The file is read off the main thread (cached by mtime). */
export async function buildModelViewsAsync(repos: string[], file = buildModelFile()): Promise<BuildModelView[]> {
  const j = await readJsonAsync(file)
  models ??= policyModels()
  return repos.map((repo) => ({ repo, referee: entryOn(isObject(j) ? j : null, repo), ...(models as PolicyModels) }))
}

/** Turn the switch of one repository on or off. Writes only the `referee` key of that repository's entry, atomically; refuses a file that does not parse. */
export function setReferee(repo: string, on: boolean, file = buildModelFile()): { ok: boolean; error?: string; referee?: boolean } {
  const all = readAll(file)
  if (!all) return { ok: false, error: `${file} is not valid JSON; fix or remove it first` }
  all[repo] = { ...(isObject(all[repo]) ? all[repo] : {}), referee: on }
  mkdirSync(dirname(file), { recursive: true })
  const tmp = `${file}.${process.pid}.tmp`
  writeFileSync(tmp, JSON.stringify(all, null, 1))
  renameSync(tmp, file)
  return { ok: true, referee: on }
}
