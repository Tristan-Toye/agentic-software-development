// The Claude logins the runner switches between, with their subscription windows. Contract: references/runner.md
// (Several accounts), references/owner-questions.md (Dashboard). Read-only but for one write: `setAccountRepos`
// sets the `repos` of one accounts.json entry, the owner's own choice made on the dashboard.
import { readFileSync, renameSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"
import { readJsonAsync } from "./asyncio.ts"

export type Window = { usedPct: number | null; resetsAt: string; status: string }
export type Account = {
  name: string; dir: string; email: string; org: string
  limitedUntil: string            // the runner's own record of a hit limit (accounts-state.json), when still ahead
  next: boolean                   // the account the next stage starts on
  sampledAt: string               // when the windows were last read (a stage's rate_limit_event, or `run_dossier.py usage`)
  fiveHour: Window | null; week: Window | null
  runs: string[]                  // live runs on it: "<repo>.<ID>"
  sameLoginAs?: string            // another registered account logged in with the same email: switching gains nothing
  expected?: string               // the email accounts.json binds it to; when the login differs the runner does not use it
  repos?: string[]                // the repos it is reserved for (accounts.json `repos`): only their runs use it
}
/**
 * A limit the runner recorded no longer holds once a later reading of the account says its windows are open (the
 * login changed, or the window reset early): the mark is from before that reading and its windows are "allowed".
 */
export function limitSuperseded(mark: { marked?: string } | undefined, u: any): boolean {
  if (!mark?.marked || !u?.ts || Date.parse(u.ts) <= Date.parse(mark.marked)) return false
  const ws = [u.windows?.five_hour, u.windows?.seven_day].filter(Boolean)
  return ws.length > 0 && ws.every((w: any) => w.status !== "rejected" && !(typeof w.used_percentage === "number" && w.used_percentage >= 100))
}

const home = (): string => process.env.HOME || homedir()
const expand = (p: string): string => (p.startsWith("~/") ? join(home(), p.slice(2)) : p)
const readJson = (p: string): any => { try { return JSON.parse(readFileSync(p, "utf8")) } catch { return null } }
export const accountsFile = (): string => process.env.ASD_ACCOUNTS || join(home(), ".agentic", "accounts.json")
export const accountStateFile = (): string => process.env.ASD_ACCOUNT_STATE || join(home(), ".agentic", "accounts-state.json")
export const usageDir = (): string => process.env.ASD_USAGE_DIR || join(home(), ".agentic", "usage")
const iso = (epochS: unknown): string => (typeof epochS === "number" && epochS > 0 ? new Date(epochS * 1000).toISOString() : "")

/** The login of a config dir: `<dir>/.claude.json`, or `~/.claude.json` for the default `~/.claude`. */
const loginFile = (dir: string): string => (dir.replace(/\/$/, "") === join(home(), ".claude") ? join(home(), ".claude.json") : join(dir, ".claude.json"))
function login(dir: string, rj: (p: string) => any = readJson): { email: string; org: string } {
  const o = rj(loginFile(dir))?.oauthAccount ?? {}
  return { email: String(o.emailAddress ?? ""), org: String(o.organizationName ?? "") }
}
function windowOf(w: any, now: number): Window | null {
  if (!w || typeof w !== "object") return null
  const resetsAt = iso(w.resets_at)
  // A window whose reset has passed is unknown until the next reading, not still full.
  if (resetsAt && Date.parse(resetsAt) <= now) return { usedPct: null, resetsAt, status: "reset" }
  return { usedPct: typeof w.used_percentage === "number" ? w.used_percentage : null, resetsAt, status: String(w.status ?? "") }
}

/**
 * Every registered account in preference order, the one the next stage starts on (the first not limited; when all are,
 * the one that frees first, as `pick_account` in run_dossier.py), its windows and the live runs on it.
 */
export function readAccounts(liveRuns: { key: string; account?: string }[], now = Date.now()): Account[] {
  return buildAccounts(liveRuns, now, readJson)
}

/** `readAccounts` with every JSON file read off the main thread (cached by mtime): the request path's version. */
export async function readAccountsAsync(liveRuns: { key: string; account?: string }[], now = Date.now()): Promise<Account[]> {
  const files = new Map<string, any>()
  const load = async (paths: string[]) => { await Promise.all(paths.map(async (p) => { files.set(p, await readJsonAsync(p)) })) }
  await load([accountsFile(), accountStateFile()])
  const names = accountList(files.get(accountsFile()))
  const accs = names.length ? names : [{ name: "default", dir: join(home(), ".claude") }]
  await load(accs.flatMap((a) => [join(usageDir(), `${a.name}.json`), loginFile(a.dir)]))
  return buildAccounts(liveRuns, now, (p) => files.get(p) ?? null)
}

/** A repository name as accounts.json `repos` holds it: the main checkout's directory name. */
export const REPO_NAME_RE = /^[A-Za-z0-9._-]+$/
/** Reserve the account `name` for `repos` (an empty list opens it to every repo) in accounts.json: the same write as
 *  `setup_claude_account.sh --reserve`. Every other key of the file is kept; the file is replaced by a rename, so a
 *  reader never sees half of it. Refuses an unknown account, a name that is no repository name, and a file that
 *  does not parse; nothing is written then. */
export function setAccountRepos(name: string, repos: unknown, file = accountsFile()): { ok: true; repos: string[] } | { error: string; status: number } {
  if (!Array.isArray(repos) || repos.some((r) => typeof r !== "string")) return { error: "repos must be a list of names", status: 400 }
  const names = [...new Set((repos as string[]).map((r) => r.trim()).filter((r) => r !== ""))]
  const bad = names.filter((r) => !REPO_NAME_RE.test(r))
  if (bad.length) return { error: `not a repository name: ${bad.join(", ")}`, status: 400 }
  let reg: any
  try { reg = JSON.parse(readFileSync(file, "utf8")) } catch { return { error: "no accounts registered (accounts.json is missing or does not parse)", status: 404 } }
  const acc = Array.isArray(reg?.accounts) ? reg.accounts.find((a: any) => a?.name === name) : undefined
  if (!acc) return { error: `no account named ${name}`, status: 404 }
  if (names.length) acc.repos = names; else delete acc.repos
  const tmp = `${file}.tmp-${process.pid}`
  writeFileSync(tmp, JSON.stringify(reg, null, 2) + "\n")
  renameSync(tmp, file)
  return { ok: true, repos: names }
}

type Reg = { name: string; dir: string; email?: string; repos?: string[] }
/** `repos` of an accounts.json entry: a list of repo names or one name; empty or anything else is no reservation. */
const reposOf = (r: unknown): string[] => (typeof r === "string" ? [r] : Array.isArray(r) ? r : []).filter((x): x is string => typeof x === "string" && x.trim() !== "").map((x) => x.trim())
const accountList = (reg: any): Reg[] => (reg?.accounts ?? []).filter((a: any) => a?.name && a?.dir).map((a: any) => ({ name: String(a.name), dir: expand(String(a.dir)), ...(a.email ? { email: String(a.email) } : {}), ...(reposOf(a.repos).length ? { repos: reposOf(a.repos) } : {}) }))

function buildAccounts(liveRuns: { key: string; account?: string }[], now: number, rj: (p: string) => any): Account[] {
  const list = accountList(rj(accountsFile()))
  const accs: Reg[] = list.length ? list : [{ name: "default", dir: join(home(), ".claude") }]
  const st = rj(accountStateFile()) ?? {}
  const usage = (n: string): any => rj(join(usageDir(), `${n}.json`)) ?? {}
  const freeAt = (n: string): number => (limitSuperseded(st?.[n], usage(n)) ? 0 : Number(st?.[n]?.limited_until ?? 0) * 1000)
  // "next" is the account a run of any repo starts on, and the one the owner's own agent uses: never one reserved for
  // repos while an open one exists.
  const open = accs.some((a) => !a.repos) ? accs.filter((a) => !a.repos) : accs
  const usable = open.find((a) => freeAt(a.name) <= now) ?? [...open].sort((a, b) => freeAt(a.name) - freeAt(b.name))[0]
  const logins = new Map(accs.map((a) => [a.name, login(a.dir, rj)]))
  return accs.map((a) => {
    const u = usage(a.name)
    const lim = freeAt(a.name)
    const me = logins.get(a.name)!
    const twin = me.email ? accs.find((b) => b.name !== a.name && logins.get(b.name)!.email === me.email)?.name : undefined
    return {
      name: a.name, dir: a.dir, ...me, ...(twin ? { sameLoginAs: twin } : {}), ...(a.email ? { expected: a.email } : {}), ...(a.repos ? { repos: a.repos } : {}), limitedUntil: lim > now ? new Date(lim).toISOString() : "", next: a.name === usable?.name,
      sampledAt: String(u.ts ?? ""), fiveHour: windowOf(u.windows?.five_hour, now), week: windowOf(u.windows?.seven_day, now),
      runs: liveRuns.filter((r) => r.account === a.name).map((r) => r.key),
    }
  })
}
