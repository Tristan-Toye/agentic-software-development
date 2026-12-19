import { readFileSync, statSync } from "node:fs"
import { extname, isAbsolute, resolve } from "node:path"
import { protectRegexes, type Config } from "./config"

// The read guard as a pure function: the refusal message for a read or a bash call that
// would put a whole dossier or a large file into an orchestrator's context, or undefined
// to allow. The hook normalises its tool input into a ReadGuardCall and denies in a
// PreToolUse hook with the message.

export type ReadGuardCall =
  | { kind: "read"; path: string; offset?: number; limit?: number }
  | { kind: "bash"; command: string }

/** The Read call that reads the same lines as a Bash reader that names its lines exactly. */
export type BashRead = Extract<ReadGuardCall, { kind: "read" }>

const DOSSIER_RE = /\/\.discovery\/dossiers\/[^/]+\.md$/
const SOURCE_EXT = new Set([
  ".rs", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".py", ".go", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".swift", ".sh",
])
// limactl as the command run: at the start, or after a separator, `then`, `do`, `exec`,
// `time` or `rtk` — not inside a quoted argument of another command (compose_payloads.py
// carries a TEST_COMMAND that names limactl; refusing it cost the recorded runs a step).
// The cargo test must be in that limactl call's own line:
// a heredoc that writes a script running cargo, followed by an unrelated `limactl shell vm -- ls`, is not a VM test run.
const LIMACTL_CARGO_RE = /(?:^|[;&|(]\s*|\b(?:then|do|exec|time)\s+)(?:rtk\s+)?limactl\s+shell\b[^\n]*\bcargo\s+(?:test|nextest)\b/m
const CAT_RE = /^\s*cat\s+(?:--\s+)?("[^"]+"|'[^']+'|[^\s|;&<>$`()*?]+)\s*$/

function sizeOf(file: string, cwd: string): { bytes: number; lines: number } | undefined {
  try {
    const abs = isAbsolute(file) ? file : resolve(cwd, file)
    const st = statSync(abs)
    if (!st.isFile()) return undefined
    const text = readFileSync(abs, "utf8")
    return { bytes: st.size, lines: text === "" ? 0 : text.split("\n").length - (text.endsWith("\n") ? 1 : 0) }
  } catch {
    return undefined
  }
}

function bigFileReason(file: string, size: { bytes: number; lines: number }): string {
  const ext = extname(file).toLowerCase()
  // The plugin's own documents: by short name, no path.
  const ref = file.match(/\/(?:references|commands)\/(.+)\.md$/)
  const how =
    ext === ".md" && ref && /agentic-software-development/.test(file)
      ? `use ref_section with name \`${ref[1].replace(/^work-on\//, "")}\` and the heading you need (\`--list\` for the headings)`
      : ext === ".md"
      ? "use doc_section for the heading you need"
      : SOURCE_EXT.has(ext)
        ? "use code_outline for the shape of the file and code_item for one item"
        : "use code_outline / code_item (source) or doc_section (markdown)"
  return `${file} is ${size.bytes} bytes, ${size.lines} lines; reading it whole costs the context of every later step: ${how}, or read with offset and limit.`
}

// ---- the navigation policy of the repository profile ------------------------------------
//
// `nav.enforce` (references/formats/repo-profile.md) decides when a raw read of a SOURCE file is sent to the
// navigation tools: `redirect` always (the behaviour before the profile), `surface` only for a file on the contract
// surface of the dossier being built (scripts/contract_surface.py), and then to code_item mode contract, `off` never.
// Markdown and dossier reads are not code navigation and keep their refusals in every mode. TypeScript and
// JavaScript files join the redirect only when the profile's `languages` names typescript, so a repository with no
// profile sees exactly the old set of extensions. The hook passes a function: the profile is read only when a
// refusal is about to fire.

export type NavEnforce = "redirect" | "surface" | "off"
export type NavPolicy = { enforce: NavEnforce; typescript: boolean; onSurface: (file: string) => boolean }
export const DEFAULT_NAV: NavPolicy = { enforce: "redirect", typescript: false, onSurface: () => true }
type NavSource = (() => NavPolicy) | undefined

const TS_EXT = [".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"]
const isMd = (file: string) => extname(file).toLowerCase() === ".md"

function lazy(src: NavSource): () => NavPolicy {
  let p: NavPolicy | undefined
  return () => (p ??= src ? src() : DEFAULT_NAV)
}

/** undefined: no refusal for this source file under the policy; "redirect": the usual text; "contract": the
 *  surface text (code_item mode contract). Markdown is never governed here. */
function enforceFor(file: string, nav: () => NavPolicy, cwd: string): "redirect" | "contract" | undefined {
  if (isMd(file)) return "redirect"
  const p = nav()
  if (p.enforce === "off") return undefined
  if (p.enforce === "redirect") return "redirect"
  return p.onSurface(isAbsolute(file) ? file : resolve(cwd, file)) ? "contract" : undefined
}

const CONTRACT_HOW =
  "it is on the contract surface of this build: read its contract with code_item mode contract (several symbols at once: `A | B`), or code_outline for the file's map"

// ---- Bash reading windows on source and markdown ---------------------------------------

const NAV_EXT = new Set([".rs", ".py", ".cs", ".md"])
const navExt = (file: string, nav: () => NavPolicy) => {
  const ext = extname(file).toLowerCase()
  return NAV_EXT.has(ext) || (TS_EXT.includes(ext) && nav().typescript)
}

// A command line cut into simple commands at unquoted `&&`, `||`, `;`, `|` and newlines,
// each cut into words with its quotes removed. Approximate shell, enough to see what runs.
export function simpleCommands(line: string): string[][] {
  const out: string[][] = []
  let words: string[] = []
  let word = ""
  let quote = ""
  let inWord = false
  const endWord = () => {
    if (inWord) words.push(word)
    word = ""
    inWord = false
  }
  const endCommand = () => {
    endWord()
    if (words.length) out.push(words)
    words = []
  }
  for (let i = 0; i < line.length; i++) {
    const c = line[i]
    if (quote) {
      if (c === quote) quote = ""
      else if (c === "\\" && quote === '"' && i + 1 < line.length) word += line[++i]
      else word += c
      continue
    }
    if (c === "'" || c === '"') {
      quote = c
      inWord = true
    } else if (c === "\\" && i + 1 < line.length) {
      word += line[++i]
      inWord = true
    } else if (c === ";" || c === "\n" || c === "|" || c === "&") {
      if ((c === "|" || c === "&") && line[i + 1] === c) i++
      else if (c === "&" && line[i + 1] === ">") {
        word += c
        inWord = true
        continue
      }
      endCommand()
    } else if (c === " " || c === "\t") endWord()
    else {
      word += c
      inWord = true
    }
  }
  endCommand()
  return out
}

// The command a simple command runs, past env assignments and wrappers (`rtk`, `time`, `command`).
function program(words: string[]): { name: string; args: string[] } {
  let i = 0
  while (i < words.length && (/^[A-Za-z_][A-Za-z0-9_]*=/.test(words[i]) || ["rtk", "time", "command", "exec"].includes(words[i]))) i++
  return { name: (words[i] ?? "").split("/").pop() ?? "", args: words.slice(i + 1) }
}

// The files a command reads: its arguments, less redirection targets (`> f`, `>>f`, `2> f`).
function navFiles(args: string[], nav: () => NavPolicy): string[] {
  const out: string[] = []
  for (let i = 0; i < args.length; i++) {
    const a = args[i]
    if (/^\d*>>?$/.test(a) || a === "<") {
      i++
      continue
    }
    if (/^\d*>/.test(a) || a.startsWith("<")) continue
    if (!a.startsWith("-") && navExt(a, nav)) out.push(a)
  }
  return out
}
const writesHeredoc = (args: string[]) => args.some((a) => a.startsWith("<<"))

function navReason(file: string, how: string, pipelineRoot: string, mode: "redirect" | "contract" = "redirect"): string {
  const ext = extname(file).toLowerCase()
  if (mode === "contract") return `${how} ${file} is a read through Bash: ${CONTRACT_HOW}.`
  const use = DOSSIER_RE.test(file)
    ? `python3 ${pipelineRoot}/scripts/dossier_edit.py section <dossier> '<heading>'`
    : ext === ".md"
      ? "doc_section (several headings at once: `heading A | heading B`)"
      : "code_item (mode contract for the API, members for a type with all its impl blocks, doc for the doc comment, full for the body; several symbols at once: `A | B::c`), or code_outline for the file's map"
  return `${how} ${file} is a read through Bash, one turn per window: use ${use}. Read with offset and limit stays allowed when those cannot parse the file.`
}

const READERS = new Set(["sed", "awk", "cat", "head", "tail", "less", "bat", "grep", "rg", "ugrep"])

// The Read calls that read the same lines as a Bash reader, for the forms that name their lines exactly:
// `sed -n 'A,Bp' F` (also `Ap`, `A,+Np`, several ranges joined by `;`, a closing `Nq`), `head` and `tail` with a
// line count, `cat`/`less`/`bat` of the whole file. Another form (a pattern range, `tail -n +K`, `head -c`, a
// flag, a second file) gives undefined.
function sameAsRead(name: string, args: string[], file: string, cwd: string): BashRead[] | undefined {
  const plain: string[] = []
  for (let i = 0; i < args.length; i++) {
    const a = args[i]
    if (/^\d*>>?$/.test(a) || a === "<") i++
    else if (!/^\d*>/.test(a) && !a.startsWith("<")) plain.push(a)
  }
  if (plain[plain.length - 1] !== file) return undefined
  const path = isAbsolute(file) ? file : resolve(cwd, file)
  const options = plain.slice(0, -1)
  if (name === "cat" || name === "less" || name === "bat") return options.length === 0 ? [{ kind: "read", path }] : undefined
  if (name === "head" || name === "tail") {
    const count =
      options.length === 0 ? "10" : options.length === 2 && options[0] === "-n" ? options[1] : options.length === 1 ? (/^-n?(\d+)$/.exec(options[0])?.[1] ?? "") : ""
    if (!/^\d+$/.test(count) || Number(count) < 1) return undefined
    return [name === "head" ? { kind: "read", path, offset: 1, limit: Number(count) } : { kind: "read", path, limit: Number(count) }]
  }
  if (name !== "sed" || options.length !== 2 || options[0] !== "-n") return undefined
  const reads: BashRead[] = []
  for (const part of options[1].split(";").map((p) => p.trim()).filter(Boolean)) {
    if (/^\d+q$/.test(part)) continue
    const m = /^(\d+)(?:,(\+?)(\d+))?p$/.exec(part)
    if (!m) return undefined
    const first = Number(m[1])
    const limit = m[3] === undefined ? 1 : m[2] ? Number(m[3]) + 1 : Number(m[3]) - first + 1
    if (first < 1 || limit < 1) return undefined
    reads.push({ kind: "read", path, offset: first, limit })
  }
  return reads.length ? reads : undefined
}

// The refusal for a Bash command that reads a window of a source or markdown file, or undefined. With `reads`, a
// reader of a markdown file that names its lines exactly is not refused here: the Read calls it stands for are
// added to `reads`, and the caller judges them as it judges a Read.
function navRedirect(command: string, cwd: string, cfg: Config, pipelineRoot: string, nav: () => NavPolicy, reads?: BashRead[]): string | undefined {
  for (const words of simpleCommands(command)) {
    const { name, args } = program(words)
    if (!READERS.has(name)) continue // before navFiles: a .ts argument would read the profile
    const files = navFiles(args, nav)
    if (files.length === 0) continue
    const file = files[0]
    if (protectRegexes(cfg).some((re) => re.test(file))) continue
    let why: string | undefined
    if (name === "sed" && args.includes("-n")) why = "sed -n on"
    else if (name === "awk" && args.some((a) => /\bNR\s*[<>=]/.test(a))) why = "awk NR on"
    else if (name === "cat" || name === "head" || name === "tail" || name === "less" || name === "bat") {
      if (writesHeredoc(args)) continue
      if (name === "tail" && args.some((a) => a === "-f" || a === "-F")) continue
      const size = sizeOf(file, cwd)
      if (size && size.bytes <= cfg.nav_small_bytes) continue
      why = `${name} of`
    } else if (name === "grep" || name === "rg" || name === "ugrep") {
      const context = args
        .map((a) => /^-(?:[ABC]|-(?:after|before)?-?context=?)(\d*)$/.exec(a) ?? /^-[ABC](\d+)$/.exec(a))
        .map((m, i) => (m ? Number(m[1] || args[i + 1]) : 0))
      if (Math.max(0, ...context.filter(Number.isFinite)) >= cfg.nav_grep_context) why = `${name} with a context window on`
    }
    if (!why) continue
    const mode = enforceFor(file, nav, cwd)
    if (!mode) continue
    const same = reads && isMd(file) ? sameAsRead(name, args, file, cwd) : undefined
    if (!reads || !same) return navReason(file, why, pipelineRoot, mode)
    reads.push(...same)
  }
  return undefined
}

// A whole read of a big file: a source file follows nav.enforce; any other file is refused for its size alone.
function bigReason(file: string, size: { bytes: number; lines: number }, nav: () => NavPolicy, cwd: string): string | undefined {
  if (!SOURCE_EXT.has(extname(file).toLowerCase())) return bigFileReason(file, size)
  const mode = enforceFor(file, nav, cwd)
  if (!mode) return undefined
  return mode === "contract" ? `${file} is ${size.bytes} bytes, ${size.lines} lines; ${CONTRACT_HOW}, or read with offset and limit.` : bigFileReason(file, size)
}

// Agents that read their staged inputs whole: the reviewer gets its payload, lens file, dossier copy, diff file and
// context map as files under .agent-staging/, has no Bash tool (so no dossier_edit.py section) and reads the markdown
// documents it is asked to review. For these agents a whole Read of a file under .agent-staging/ or of a non-source
// file (markdown, yaml, json, text, diff) is never refused for size; a large source file still is (code_outline /
// code_item are its tools).
export const WHOLE_READ_AGENTS: ReadonlySet<string> = new Set(["reviewer"])
const STAGING_RE = /(?:^|\/)\.agent-staging\//

function readsWhole(agent: string | undefined, file: string, cwd: string): boolean {
  if (!agent || !WHOLE_READ_AGENTS.has(agent)) return false
  const abs = isAbsolute(file) ? resolve(file) : resolve(cwd, file)
  return STAGING_RE.test(abs) || !SOURCE_EXT.has(extname(abs).toLowerCase())
}

// `cwd` resolves relative paths; `pipelineRoot` is the pipeline repo the refusal's script
// paths point into; `agent` is the guarded agent's name where the host knows it. A host that
// counts Read windows passes `reads` (and nav_bash_windows is on): a Bash reader of a markdown
// file that names its lines exactly then gets the answer of the Read calls it stands for, and
// those calls come back in `reads` for the host's count of windows. Without `reads` such a
// reader is refused.
export function readGuard(call: ReadGuardCall, cwd: string, cfg: Config, pipelineRoot: string, agent?: string, navPolicy?: () => NavPolicy, reads?: BashRead[]): string | undefined {
  const nav = lazy(navPolicy)
  if (call.kind === "read") {
    const file = call.path
    if (!file || call.limit !== undefined) return undefined
    if (protectRegexes(cfg).some((re) => re.test(file))) return undefined
    if (readsWhole(agent, file, cwd)) return undefined
    if (DOSSIER_RE.test(file))
      return `read a dossier by section: python3 ${pipelineRoot}/scripts/dossier_edit.py section <dossier> '<heading>' — or read with offset/limit`
    const size = sizeOf(file, cwd)
    if (size && size.bytes > cfg.max_read_bytes) return bigReason(file, size, nav, cwd)
    return undefined
  }
  const command = call.command
  if (LIMACTL_CARGO_RE.test(command) && !command.includes("run_tests.py"))
    return `use python3 ${pipelineRoot}/scripts/run_tests.py --vm nightwatch --workdir <X> --env-script deploy/host/test-env.sh -- <command>`
  if (cfg.nav_redirect) {
    const same: BashRead[] = []
    const why = navRedirect(command, cwd, cfg, pipelineRoot, nav, reads && cfg.nav_bash_windows ? same : undefined)
    if (why) return why
    for (const read of same) {
      const whole = readGuard(read, cwd, cfg, pipelineRoot, agent, nav)
      if (whole) return whole
    }
    reads?.push(...same)
  }
  const cat = CAT_RE.exec(command)
  if (cat) {
    const file = cat[1].replace(/^["']|["']$/g, "")
    const size = sizeOf(file, cwd)
    if (size && size.bytes > cfg.max_read_bytes) return bigReason(file, size, nav, cwd)
  }
  return undefined
}

// ---- the stateful reads: windows and phase files (Claude Code orchestrators) --------------
//
// Measured over 412 recorded orchestrator sessions: the same source file read in 3, 4, 5
// windows (the 4th and later windows were ~3% of all tool-result tokens), windows far past
// what one item needs, and a phase file whole twice in one context. The caller keeps the
// counts per session (reset by a compaction) and calls these before readGuard.

/** ASD_READ_GUARD_BIG=0 turns the three refusals below off; any other value, or none, leaves them on. */
export const bigGuardOn = (env: Record<string, string | undefined> = process.env) => env.ASD_READ_GUARD_BIG !== "0"

export const MAX_WINDOW_LINES = 200
export const MAX_WINDOWS_PER_FILE = 3
const PHASE_FILE_RE = /\/references\/work-on\/(phase-\d+)\.md$/

/** The source and markdown files code_outline / code_item / doc_section can parse (TypeScript and JavaScript when
 *  the profile names typescript). */
export const parseable = (file: string, navPolicy?: () => NavPolicy) => navExt(file, lazy(navPolicy))

/** The refusal for a Read window: wider than MAX_WINDOW_LINES on a parseable file, or the
 *  window after MAX_WINDOWS_PER_FILE earlier ones on the same file; undefined to allow.
 *  A dossier is not here (readGuard sends it to dossier_edit.py section). */
export function windowReason(file: string, limit: number | undefined, priorWindows: number, navPolicy?: () => NavPolicy, cwd = process.cwd()): string | undefined {
  const nav = lazy(navPolicy)
  if (!file || limit === undefined || DOSSIER_RE.test(file)) return undefined
  if (limit <= MAX_WINDOW_LINES && priorWindows < MAX_WINDOWS_PER_FILE) return undefined
  if (!parseable(file, nav)) return undefined
  const mode = enforceFor(file, nav, cwd)
  if (!mode) return undefined
  const how =
    extname(file).toLowerCase() === ".md"
      ? "doc_section (several headings at once: `heading A | heading B`)"
      : mode === "contract"
        ? "code_item mode contract (the file is on the contract surface of this build), code_outline for the map"
        : "code_outline for the map, then one code_item call naming every item (`A | B::c`)"
  if (limit > MAX_WINDOW_LINES)
    return `a ${limit}-line window of ${file} is a read of the file by another name: use ${how}, or read at most ${MAX_WINDOW_LINES} lines. Repeat the identical call if the file cannot be parsed.`
  if (priorWindows >= MAX_WINDOWS_PER_FILE)
    return `this is the ${priorWindows + 1}th window you read of ${file}, each one a turn that stays in context: use ${how}. Repeat the identical call if the file cannot be parsed.`
  return undefined
}

/** The name of a phase file read whole (`phase-4`), else undefined. */
export const phaseFileOf = (file: string): string | undefined => PHASE_FILE_RE.exec(file)?.[1]

/** The refusal for a second whole read of a phase file in one context (a compaction resets it). */
export const phaseRereadReason = (name: string) =>
  `${name}.md is already in your context since the last compaction: read the part you need with ref_section (name \`${name}\`, the heading, or \`--list\` for the headings). Repeat the identical call to read it whole again.`
