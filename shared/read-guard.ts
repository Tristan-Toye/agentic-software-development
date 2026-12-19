import { readFileSync, statSync } from "node:fs"
import { homedir } from "node:os"
import { extname, isAbsolute, resolve } from "node:path"
import { protectRegexes, type Config } from "./config"

// The read guard as a pure function: the refusal message for a read or a bash call that
// would put a whole dossier or a large file into an orchestrator's context, or undefined
// to allow. The hook normalises its tool input into a ReadGuardCall and denies in a
// PreToolUse hook with the message.

export type ReadGuardCall =
  | { kind: "read"; path: string; offset?: number; limit?: number }
  | { kind: "bash"; command: string }
  | { kind: "grep"; path: string | undefined; outputMode: string | undefined; glob: string | undefined; type: string | undefined }

const DOSSIER_RE = /\/\.discovery\/dossiers\/[^/]+\.md$/
export const SOURCE_EXT = new Set([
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
      ? "use doc_section with heading `--list` for the headings, then the heading you need"
      : SOURCE_EXT.has(ext)
        ? "use code_outline for the map of the file, then code_item for one item"
        : "use code_outline / code_item (source) or doc_section (markdown)"
  return `${file} is ${size.bytes} bytes, ${size.lines} lines; reading it whole costs the context of every later step: ${how}.`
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
export type NavContract = "everywhere" | "surface" | "off"
export type NavPolicy = { enforce: NavEnforce; contract: NavContract; typescript: boolean; onSurface: (file: string) => boolean }
export const DEFAULT_NAV: NavPolicy = { enforce: "redirect", contract: "everywhere", typescript: false, onSurface: () => true }
type NavSource = (() => NavPolicy) | undefined

const TS_EXT = [".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"]
const isMd = (file: string) => extname(file).toLowerCase() === ".md"

function lazy(src: NavSource): () => NavPolicy {
  let p: NavPolicy | undefined
  return () => (p ??= src ? src() : DEFAULT_NAV)
}

type NavMode = "redirect" | "contract" | "structural"

/** undefined: no refusal for this source file under the policy; "redirect": the usual text; "contract": the
 *  surface text (code_item mode contract); "structural": every parsed file is enforced but this one carries no
 *  doc comment (`nav.contract` surface or off), so the texts never name mode contract or doc. Markdown is never
 *  governed here. */
function enforceFor(file: string, nav: () => NavPolicy, cwd: string): NavMode | undefined {
  if (isMd(file)) return "redirect"
  const p = nav()
  if (p.enforce === "off") return undefined
  const abs = isAbsolute(file) ? file : resolve(cwd, file)
  if (p.enforce === "redirect") return p.contract === "everywhere" || (p.contract === "surface" && p.onSurface(abs)) ? "redirect" : "structural"
  return p.onSurface(abs) ? "contract" : undefined
}

const CONTRACT_HOW =
  "it is on the contract surface of this build: read its contract with code_item mode contract (several symbols at once: `A | B`), or code_outline for the file's map"

// ---- Bash reading windows on source and markdown ---------------------------------------

// The shell expands `~` and $HOME from the HOME it was started with, which is the hook's own.
const hookHome = () => process.env.HOME || homedir()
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
export function program(words: string[]): { name: string; args: string[] } {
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

// The one call that returns lines N to M of a file: the engine behind the navigation tools addresses a line range
// as `@N-M` (the lines under the header of the item or section that holds them). Never names mode contract or doc:
// a file outside the contract surface refuses them.
function linesCall(file: string, range: string): string {
  return extname(file).toLowerCase() === ".md"
    ? `doc_section with path ${file} and heading "${range}"`
    : `code_item with path ${file} and symbol "${range}"`
}

function navReason(file: string, how: string, pipelineRoot: string, mode: NavMode = "redirect", range = "@N-M"): string {
  if (mode === "contract") return `${how} ${file} is a read through Bash: ${CONTRACT_HOW}.`
  const use = DOSSIER_RE.test(file)
    ? `python3 ${pipelineRoot}/scripts/dossier_edit.py section <dossier> '<heading>'`
    : /^(?:grep|rg|ugrep) /.test(how)
      ? `code_grep with pattern and path ${file} (the item or section around each match)`
      : linesCall(file, range)
  return `${how} ${file} is a read through Bash, one turn per window: use ${use}.`
}

const READERS = new Set(["sed", "awk", "cat", "head", "tail", "less", "bat", "grep", "rg", "ugrep"])

// The refusal for a Bash command that reads a window of a source or markdown file, or undefined.
function navRedirect(command: string, cwd: string, cfg: Config, pipelineRoot: string, nav: () => NavPolicy): string | undefined {
  // a path through a variable the command itself sets is judged as the literal path, as navRewrite serves it
  const commands = command.includes("$") ? (lookupParts(command, true, hookHome())?.map((p) => p.words) ?? simpleCommands(command)) : simpleCommands(command)
  for (const words of commands) {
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
    if (mode) return navReason(file, why, pipelineRoot, mode, firstRange(name, args))
  }
  return undefined
}

// ---- serving a Bash lookup through the navigation engine ---------------------------------
//
// A refusal costs the orchestrator a turn and mostly does not steer it to the navigation tools. A command that only
// looks something up is therefore run in the engine behind those tools in the same turn: the hook prints the changed
// command as `updatedInput` and no permission decision. The engine (scripts/code_nav.py) has three commands for it:
// `lines FILE RANGE...` (RANGE is `N-M`, `N` or `-N`), `outline FILE` and `grep [--program P] -- ARGS`. Each rewritten
// reader keeps its original as the fallback (`ENGINE 2>/dev/null || ORIGINAL`), so an engine that fails costs nothing.

// `end` closes the words; `stop` also closes a trailing `2>/dev/null` or `2>&1` (equal to `end` with none).
// `piped` marks a stage fed by a pipe from the part before it (only with `pipes`, see lookupParts).
// `assigns` marks a part that only sets variables the later parts may use (only with `home`), one entry per variable;
// `used` says a later word reads it.
type Part = { words: string[]; start: number; end: number; stop: number; piped: boolean; assigns?: { used: boolean }[] }

// The simple commands of a line that has no shell feature beyond `cd`-style chains, each with its words (quotes
// removed) and its source span, or undefined for any other line: a pipe, a redirect, `&`, a substitution, a variable,
// a glob, a brace, a subshell, a here-document, a comment, a `~`, a backslash or an unclosed quote. The separators
// are `;`, `&&`, `||` and newlines. A `2>/dev/null` or `2>&1` that closes a simple command is the one redirect it
// accepts (it is no word of the command); any other redirect gives undefined. With `pipes`, a single `|` is accepted
// too: it ends a stage and marks the next one `piped`; a pipe with no stage on a side gives undefined.
// With `home` (the home directory), a variable the line itself sets is read as its value: `NAME=value` (or `export
// NAME=value`) as a command of its own, set once on the line, with a plain value (see SAFE_VALUE; a leading `~` is
// `home`), that runs before the use and whenever the use runs (a part of the group of `&&` it stands in, or the
// first of an earlier `;` or newline group, never after `||`, never in a pipe). `$HOME` is `home` unless the line
// sets it. `$NAME` and `${NAME}` only; any other `$` form, or a variable it cannot resolve, gives undefined.
const ASSIGNMENT = /^[A-Za-z_][A-Za-z0-9_]*=/
const SAFE_VALUE = /^[A-Za-z0-9_@%+=:,./~-]+$/
export function lookupParts(line: string, pipes = false, home?: string): Part[] | undefined {
  const parts: Part[] = []
  let words: string[] = []
  let word = ""
  let inWord = false
  let start = -1
  let end = -1
  let stop = -1
  let piped = false
  let dangling = false
  const counts = new Map<string, number>()
  const vars = new Map<string, { value: string; first: boolean; ref: { used: boolean } }>()
  let inGroup = 0
  let sawOr = false
  let resolved = false
  if (home !== undefined) for (const m of line.matchAll(/(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\+?=/g)) counts.set(m[1], (counts.get(m[1]) ?? 0) + 1)
  const valueOf = (name: string) => {
    const v = vars.get(name)
    if (v) v.ref.used = true
    const value = v ? v.value : name === "HOME" && !counts.has("HOME") && home !== undefined && SAFE_VALUE.test(home) ? home : undefined
    if (value !== undefined) resolved = true
    return value
  }
  // every `$` of a text as its value, or undefined when one is not a plain `$NAME` / `${NAME}` that resolves
  const expand = (text: string) => {
    let ok = true
    const out = text.replace(/\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})?/g, (_, a, b) => {
      const v = a || b ? valueOf(a ?? b) : undefined
      if (v === undefined) ok = false
      return v ?? ""
    })
    return ok ? out : undefined
  }
  const assignments = (ws: string[], first: boolean) => {
    const set = ws[0] === "export" ? ws.slice(1) : ws
    if (!set.length || !set.every((w) => ASSIGNMENT.test(w))) return undefined
    const made: { used: boolean }[] = []
    for (const w of set) {
      const name = w.slice(0, w.indexOf("="))
      const value = w.slice(name.length + 1)
      if (counts.get(name) !== 1 || !SAFE_VALUE.test(value) || value.includes(":~")) return undefined
      const ref = { used: false }
      vars.set(name, { value, first, ref })
      made.push(ref)
    }
    return made
  }
  const endWord = (at: number) => {
    if (inWord) {
      words.push(word)
      end = at
    }
    word = ""
    inWord = false
  }
  const endCommand = (at: number, sep: string) => {
    endWord(at)
    if (!words.length && piped) dangling = true
    if (words.length) {
      const assigns = home !== undefined && !piped && sep !== "|" && !sawOr ? assignments(words, inGroup === 0) : undefined
      parts.push({ words, start, end, stop: stop < 0 ? end : stop, piped, ...(assigns && { assigns }) })
    }
    if (home !== undefined) {
      // what a later part may rely on: a set that was the first of its `;` group always ran, one after `&&` only inside its group
      if (sep !== "&&" && sep !== "|") for (const [name, v] of vars) if (!v.first) vars.delete(name)
      if (sep === "||") sawOr = true
      inGroup = sep === "||" || sep === "&&" || sep === "|" ? inGroup + 1 : 0
      if (sep !== "||" && sep !== "&&" && sep !== "|") sawOr = false
    }
    piped = false
    words = []
    start = -1
    stop = -1
  }
  for (let i = 0; i < line.length; i++) {
    const c = line[i]
    const redirect = c === "2" && !inWord && words.length > 0 ? /^2>(?:\/dev\/null|&1)(?=[\s;&|]|$)/.exec(line.slice(i))?.[0] : undefined
    if (stop >= 0 && !redirect && c !== " " && c !== "\t" && c !== ";" && c !== "\n" && c !== "&" && c !== "|") return undefined
    if (redirect) {
      endWord(i)
      stop = i + redirect.length
      i = stop - 1
    } else if (c === "'" || c === '"') {
      const close = line.indexOf(c, i + 1)
      if (close < 0) return undefined
      const body = line.slice(i + 1, close)
      const text = c === '"' && /[$`\\]/.test(body) ? (home !== undefined && !/[`\\]/.test(body) ? expand(body) : undefined) : body
      if (text === undefined) return undefined
      if (start < 0) start = i
      word += text
      inWord = true
      i = close
    } else if (c === " " || c === "\t") endWord(i)
    else if (c === ";" || c === "\n") endCommand(i, c)
    else if ((c === "&" || c === "|") && line[i + 1] === c) {
      endCommand(i, c + c)
      i++
    } else if (pipes && c === "|") {
      endWord(i)
      if (!words.length) return undefined
      endCommand(i, "|")
      piped = true
      continue
    } else if (c === "$" && home !== undefined) {
      const ref = /^\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})/.exec(line.slice(i))?.[0]
      const value = ref === undefined ? undefined : expand(ref)
      if (ref === undefined || value === undefined) return undefined
      if (start < 0) start = i
      word += value
      inWord = true
      i += ref.length - 1
    } else if (c === "~" && home !== undefined && inWord && /^[A-Za-z_][A-Za-z0-9_]*=$/.test(word)) {
      // `NAME=~/x` is the home directory; `NAME=~user` is not read
      if (line[i + 1] !== undefined && !"/ \t;\n&|".includes(line[i + 1])) return undefined
      word += home
    } else if ("&|$`\\(){}<>!*?[\r".includes(c)) return undefined
    else {
      if (!inWord && (c === "#" || c === "~")) return undefined
      if (start < 0) start = i
      word += c
      inWord = true
    }
  }
  endCommand(line.length, "")
  // `printf -v NAME` sets a variable and is otherwise a lookup program: with it on the line no value is trusted
  if (resolved && parts.some((p) => p.words[0] === "printf" && p.words.includes("-v"))) return undefined
  return dangling ? undefined : parts
}

const ENGINE_COMMANDS = new Set(["lines", "outline", "grep"])
export const READ_PROGRAMS = new Set(["sed", "head", "tail", "cat", "less", "bat"])
export const GREP_PROGRAMS = new Set(["grep", "egrep", "fgrep"])
// The inert programs: a segment that starts with one reads no file the guard enforces, so the rewrite leaves it as it is.
// Any other program (python3, pnpm, bun, node, gh, find, awk, a variable assignment, a loop) in any segment means no
// rewrite of the whole command, so the nav rewrite and the verdict rewrite of scripts/hooks/bash_guard.py never both
// fire on one command.
const INERT_PROGRAMS = new Set(["cd", "echo", "printf", "pwd", "ls", "wc", "true"])
const INERT_GIT = new Set(["log", "show", "diff", "status", "branch", "rev-parse", "ls-files", "merge-base"])
export const isInert = (name: string, args: string[]) => INERT_PROGRAMS.has(name) || (name === "git" && INERT_GIT.has(args[0] ?? ""))
const FILTER_PROGRAMS = new Set(["head", "tail", "cut", ...GREP_PROGRAMS])
const LOOKUP_PROGRAMS = new Set([...READ_PROGRAMS, ...GREP_PROGRAMS, ...INERT_PROGRAMS, "git", "cut"])
const isEngineCall = (words: string[]) =>
  words[0] === "python3" && (words[1] ?? "").endsWith("/scripts/code_nav.py") && ENGINE_COMMANDS.has(words[2] ?? "")

/** Whether a command is a pure lookup that runs the navigation engine: what the rewrite below produces. The hooks
 *  that read a command AFTER the call (PostToolUse) use it to take such a command for no gate, no script run and no
 *  step of the run, whatever text its arguments carry. */
export function servedByEngine(command: string): boolean {
  // a served pipeline is `{ ENGINE 2>/dev/null || ORIGINAL; } | FILTER`: lift the group, then read it as a pipeline
  const parts = lookupParts(command.replace(/(^|[;&|\n]\s*)\{ /g, "$1").replace(/; \}/g, ""), true)
  if (!parts || !parts.some((p) => isEngineCall(p.words))) return false
  return parts.every((p) => isEngineCall(p.words) || ((p.piped ? FILTER_PROGRAMS : LOOKUP_PROGRAMS).has(p.words[0]) && (p.words[0] !== "git" || isInert("git", p.words.slice(1)))))
}

/** ASD_NAV_REWRITE=0 turns the rewrite off; the guard then refuses as before. */
export const navRewriteOn = (cfg: Config, env: Record<string, string | undefined> = process.env) => cfg.nav_rewrite && cfg.nav_redirect && env.ASD_NAV_REWRITE !== "0"

type ExactRead = { file: string; ranges: string[] | undefined }

// The readers that name their lines exactly (the parser of the closed bash-window branch, now producing engine
// ranges): `sed -n 'A,Bp;Cp;A,+Np' F`, `head` and `tail` with a count, and `cat`, `less`, `bat` of one file (ranges
// undefined: the whole file). Any other form gives undefined, as does a range wider than `widest` lines.
export function exactRead(name: string, args: string[], widest = MAX_WINDOW_LINES): ExactRead | undefined {
  const file = args[args.length - 1]
  if (file === undefined || file.startsWith("-")) return undefined
  const options = args.slice(0, -1)
  if (name === "cat" || name === "less" || name === "bat") return options.length === 0 ? { file, ranges: undefined } : undefined
  if (name === "head" || name === "tail") {
    const count = options.length === 0 ? "10" : options.length === 2 && options[0] === "-n" ? options[1] : options.length === 1 ? (/^-n?(\d+)$/.exec(options[0])?.[1] ?? "") : ""
    if (!/^\d+$/.test(count) || Number(count) < 1 || Number(count) > widest) return undefined
    return { file, ranges: [name === "head" ? `1-${count}` : `-${count}`] }
  }
  if (name !== "sed" || options.length !== 2 || options[0] !== "-n") return undefined
  const ranges: string[] = []
  for (const part of options[1].split(";").map((p) => p.trim()).filter(Boolean)) {
    if (/^\d+q$/.test(part)) continue
    const m = /^(\d+)(?:,(\+?)(\d+))?p$/.exec(part)
    if (!m) return undefined
    const first = Number(m[1])
    const last = m[3] === undefined ? first : m[2] ? first + Number(m[3]) : Number(m[3])
    if (first < 1 || last < first || last - first + 1 > widest) return undefined
    ranges.push(`${first}-${last}`)
  }
  return ranges.length ? { file, ranges } : undefined
}

// The first range a reader asks for, as the `@N-M` address of the refusal's exact call.
function firstRange(name: string, args: string[]): string {
  const r = exactRead(name, args, Infinity)?.ranges?.[0]
  return r && /^\d+-\d+$/.test(r) ? `@${r}` : "@N-M"
}

const quote = (word: string) => `'${word.replace(/'/g, `'\\''`)}'`

// The grep call shape: the file arguments, and whether an output-shape flag (list, count, quiet, only-matching) means
// the call is not a content grep. Options that take a value are skipped with it; `-e`/`-f` give the pattern.
export function grepShape(args: string[]): { files: string[]; shape: boolean } {
  const valued = new Set(["--regexp", "--file", "--max-count", "--after-context", "--before-context", "--context", "--include", "--exclude", "--exclude-dir", "--exclude-from", "--binary-files", "--directories", "--devices", "--label"])
  const positional: string[] = []
  let shape = false
  let patternGiven = false
  for (let i = 0; i < args.length; i++) {
    const a = args[i]
    if (a === "--") {
      positional.push(...args.slice(i + 1))
      break
    }
    if (a.startsWith("--")) {
      if (/^--(?:count|files-with-matches|files-without-match|quiet|silent|only-matching)$/.test(a)) shape = true
      if (a === "--regexp" || a === "--file" || a.startsWith("--regexp=") || a.startsWith("--file=")) patternGiven = true
      if (valued.has(a)) i++
    } else if (a.length > 1 && a.startsWith("-")) {
      for (let k = 1; k < a.length; k++) {
        const letter = a[k]
        if ("lLcqo".includes(letter)) shape = true
        if ("efmABCdD".includes(letter)) {
          if (letter === "e" || letter === "f") patternGiven = true
          if (k === a.length - 1) i++
          break
        }
      }
    } else positional.push(a)
  }
  return { files: patternGiven ? positional : positional.slice(1), shape }
}

// Whether a file argument is one the guard enforces under the profile: a parsed kind (never a dossier or a protected
// phase file) that exists. `bigger` is the size it must exceed to be worth the engine; sed windows pass 0 because
// the guard refuses every `sed -n` window of such a file, whatever its size.
export function enforced(file: string, at: string, cfg: Config, nav: () => NavPolicy, bigger: number): boolean {
  if (!navExt(file, nav)) return false
  const abs = isAbsolute(file) ? file : resolve(at, file)
  if (DOSSIER_RE.test(abs) || protectRegexes(cfg).some((re) => re.test(file) || re.test(abs))) return false
  const size = sizeOf(abs, at)
  if (!size || size.bytes <= bigger) return false
  return enforceFor(abs, nav, at) !== undefined
}

function isDir(file: string, at: string): boolean {
  try {
    return statSync(isAbsolute(file) ? file : resolve(at, file)).isDirectory()
  } catch {
    return false
  }
}

// The filters a served first stage may feed. After a reader: `head`, `tail` (counts only), `cut -c`, and `grep` as a
// pure filter (no file operand, none of the listing, counting, quiet or recursive flags). After a grep: `head`, `tail`
// and `cut -c` only, because the engine prints one path line per file and then rows, and a filter could detach rows
// from their file.
const countArgs = (args: string[]) =>
  args.every((a, k) => (args[k - 1] === "-n" || args[k - 1] === "-c" ? /^[+-]?\d+$/.test(a) : a === "-n" || a === "-c" || /^-[nc]?[+-]?\d+$/.test(a)))
const cutArgs = (args: string[]) => (args.length === 1 && /^-c[\d,-]+$/.test(args[0])) || (args.length === 2 && args[0] === "-c" && /^[\d,-]+$/.test(args[1]))
export function safeFilter(name: string, args: string[], afterGrep: boolean): boolean {
  if (name === "head" || name === "tail") return countArgs(args)
  if (name === "cut") return cutArgs(args)
  if (afterGrep || !GREP_PROGRAMS.has(name)) return false
  const { files, shape } = grepShape(args)
  return files.length === 0 && !shape && !args.some((a) => /^-[A-Za-z]*[rR]|^--(?:dereference-)?recursive$/.test(a))
}

// `cat F | head ARGS`, `cat F | tail ARGS`, `cat F | sed -n 'A,Bp'` and `cat F | grep ARGS` as the one command
// `head ARGS F` ... (cat takes one file and no flag, the second stage no file), else undefined.
export function mergeCat(cat: string[], next: string[]): string[] | undefined {
  const [name, ...args] = next
  if (cat[0] !== "cat" || cat.length !== 2 || cat[1].startsWith("-")) return undefined
  const merged = [...next, cat[1]]
  if (name === "head" || name === "tail" || name === "sed") return exactRead(name, [...args, cat[1]]) ? merged : undefined
  if (!GREP_PROGRAMS.has(name)) return undefined
  const { files, shape } = grepShape(merged.slice(1))
  return !shape && files.length === 1 && safeFilter(name, args, false) ? merged : undefined
}

/** The command run through the navigation engine, or undefined to leave it to the guard as it is. Only a pure lookup
 *  is changed: every segment (split at `;`, `&&`, `||` and newlines) is a pipeline of simple commands, and its first
 *  stage is `cd <literal directory>`, an inert program (see INERT_PROGRAMS), an exact reader (see exactRead), a grep, or
 *  an `echo`/`printf` of a literal. A reader of a file the guard enforces is served (`sed -n` windows of any size;
 *  `head`, `tail` and `cat` above `nav_small_bytes`); a content grep whose files include an enforced file above that
 *  size or a directory is served; every other first stage stays as written. Later stages of a pipeline must be safe
 *  filters (see safeFilter); the first stage alone is rewritten, `{ ENGINE 2>/dev/null || ORIGINAL; } | LATER`, and
 *  `cat F | head ARGS` and its kin are read as one stage. Any other program or stage means no rewrite at all.
 *  With `refuseRest`, the command is changed only when the guard would pass what is left, so the rewrite never
 *  lets through a read the guard refuses for another reason. */
export function navRewrite(command: string, cwd: string, cfg: Config, pipelineRoot: string, nav: () => NavPolicy, refuseRest: boolean): string | undefined {
  if (!navRewriteOn(cfg)) return undefined
  const parts = lookupParts(command, true, hookHome())
  if (!parts) return undefined
  const engine = `python3 ${quote(`${pipelineRoot}/scripts/code_nav.py`)}`
  const cuts: { start: number; end: number; text: string }[] = []
  let at = cwd
  for (let first = 0; first < parts.length; ) {
    let next = first + 1
    while (next < parts.length && parts[next].piped) next++
    const stages = parts.slice(first, next)
    first = next
    // an assignment the lookups rely on stays where it is; one nothing reads is no lookup, as before
    if (stages[0].assigns) {
      if (!stages[0].assigns.every((a) => a.used)) return undefined
      continue
    }
    let { words, start, stop } = stages[0]
    let later = stages.slice(1)
    if (later.length) {
      const merged = mergeCat(words, later[0].words)
      if (merged) {
        words = merged
        stop = later[0].stop
        later = later.slice(1)
      }
    }
    const [name, ...args] = words
    if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(name)) return undefined
    if (!later.every((l) => safeFilter(l.words[0], l.words.slice(1), GREP_PROGRAMS.has(name)))) return undefined
    const piped = later.length > 0
    // every served call is one group, so `A && { ENGINE || ORIGINAL; }` runs nothing when A fails; the caller's own
    // trailing `2>/dev/null` or `2>&1` stays inside ORIGINAL
    const original = command.slice(start, stop)
    const group = (call: string, hint = "") => ({ start, end: stop, text: `{ ${call} 2>/dev/null${hint} || ${original}; }` })
    if (name === "cd") {
      if (piped || args.length !== 1 || args[0].startsWith("-")) return undefined
      at = resolve(at, args[0])
    } else if (isInert(name, args)) continue
    else if (GREP_PROGRAMS.has(name)) {
      const { files, shape } = grepShape(args)
      if (shape || !files.some((f) => isDir(f, at) || enforced(f, at, cfg, nav, cfg.nav_small_bytes))) continue
      const call = `${engine} grep ${name === "grep" ? "" : `--program ${name} `}-- ${args.map(quote).join(" ")}`
      cuts.push(group(call))
    } else {
      const read = READ_PROGRAMS.has(name) ? exactRead(name, args) : undefined
      if (!read) return undefined
      if (!enforced(read.file, at, cfg, nav, name === "sed" ? 0 : cfg.nav_small_bytes)) continue
      const call = read.ranges ? `${engine} lines ${quote(read.file)} ${read.ranges.map(quote).join(" ")}` : `${engine} outline ${quote(read.file)}`
      const tool = extname(read.file).toLowerCase() === ".md" ? "doc_section" : "code_item"
      const hint = piped || read.ranges ? "" : ` && echo 'The outline replaced a whole-file read: read one part with sed -n A,Bp FILE, or with ${tool}.'`
      cuts.push(group(call, hint))
    }
  }
  if (cuts.length === 0) return undefined
  const apply = (texts: (cut: { text: string }) => string) =>
    cuts.reduceRight((text, cut) => text.slice(0, cut.start) + texts(cut) + text.slice(cut.end), command)
  if (refuseRest && readGuard({ kind: "bash", command: apply(() => "true") }, cwd, cfg, pipelineRoot, undefined, nav)) return undefined
  return apply((cut) => cut.text)
}

// A whole read of a big file: a source file follows nav.enforce; any other file is refused for its size alone.
function bigReason(file: string, size: { bytes: number; lines: number }, nav: () => NavPolicy, cwd: string): string | undefined {
  if (!SOURCE_EXT.has(extname(file).toLowerCase())) return bigFileReason(file, size)
  const mode = enforceFor(file, nav, cwd)
  if (!mode) return undefined
  return mode === "contract" ? `${file} is ${size.bytes} bytes, ${size.lines} lines; ${CONTRACT_HOW}.` : bigFileReason(file, size)
}

// A `Grep` tool call with content output on an enforced file or tree is a read of it. Its answer is the engine's
// `grep` (code_grep): the same matches with the item or section that holds each. The modes that list files or
// count pass, as does a glob or type that selects only files the engine does not parse.
const GREP_TYPES = new Set(["rust", "py", "python", "cs", "md", "markdown", "ts", "tsx", "js", "jsx", "typescript", "javascript"])

function grepReason(call: Extract<ReadGuardCall, { kind: "grep" }>, cwd: string, cfg: Config, nav: () => NavPolicy): string | undefined {
  if (call.outputMode !== "content") return undefined
  if (call.type && !GREP_TYPES.has(call.type)) return undefined
  if (call.glob && !/\.(?:rs|py|cs|md|ts|tsx|js|jsx|mjs|cjs)\b/.test(call.glob)) return undefined
  const target = call.path || "."
  const abs = isAbsolute(target) ? target : resolve(cwd, target)
  if (protectRegexes(cfg).some((re) => re.test(abs))) return undefined
  if (!isDir(abs, cwd) && !enforced(abs, cwd, cfg, nav, cfg.nav_small_bytes)) return undefined
  return `a content Grep of ${target} is a read: use code_grep with pattern and path ${target} (the item or section around each match). A Bash \`grep -n <pattern> ${target}\` is served by the same engine, for a session that has no code_grep tool.`
}

// Agents that read their staged inputs whole: the reviewer gets its payload, lens file, dossier copy, diff file and
// context map as files under .agent-staging/, has no Bash tool (so no dossier_edit.py section) and reads the markdown
// documents it is asked to review. For these agents a whole Read of a file under .agent-staging/ or of a non-source
// file (markdown, yaml, json, text, diff) is never refused for size; a large source file still is (code_outline /
// code_item are its tools).
export const WHOLE_READ_AGENTS: ReadonlySet<string> = new Set(["reviewer"])
export const STAGING_RE = /(?:^|\/)\.agent-staging\//

function readsWhole(agent: string | undefined, file: string, cwd: string): boolean {
  if (!agent || !WHOLE_READ_AGENTS.has(agent)) return false
  const abs = isAbsolute(file) ? resolve(file) : resolve(cwd, file)
  return STAGING_RE.test(abs) || !SOURCE_EXT.has(extname(abs).toLowerCase())
}

// `cwd` resolves relative paths; `pipelineRoot` is the pipeline repo the refusal's script
// paths point into; `agent` is the guarded agent's name where the host knows it.
export function readGuard(call: ReadGuardCall, cwd: string, cfg: Config, pipelineRoot: string, agent?: string, navPolicy?: () => NavPolicy): string | undefined {
  const nav = lazy(navPolicy)
  if (call.kind === "grep") return grepReason(call, cwd, cfg, nav)
  if (call.kind === "read") {
    const file = call.path
    if (!file || call.limit !== undefined) return undefined
    if (protectRegexes(cfg).some((re) => re.test(file))) return undefined
    if (readsWhole(agent, file, cwd)) return undefined
    if (DOSSIER_RE.test(file))
      return `read a dossier by section: python3 ${pipelineRoot}/scripts/dossier_edit.py section <dossier> '<heading>' — or read with offset/limit`
    const size = sizeOf(file, cwd)
    // A file the guard enforces is read through the navigation tools above nav_small_bytes: with a higher bar a
    // window of a 10 KB file is refused while the whole file passes, and the whole Read would be the way around a
    // served `cat`. Any other file keeps max_read_bytes.
    const bar = enforced(file, cwd, cfg, nav, cfg.nav_small_bytes) ? cfg.nav_small_bytes : cfg.max_read_bytes
    if (size && size.bytes > bar) return bigReason(file, size, nav, cwd)
    return undefined
  }
  const command = call.command
  if (LIMACTL_CARGO_RE.test(command) && !command.includes("run_tests.py"))
    return `use python3 ${pipelineRoot}/scripts/run_tests.py --vm nightwatch --workdir <X> --env-script deploy/host/test-env.sh -- <command>`
  if (cfg.nav_redirect) {
    const why = navRedirect(command, cwd, cfg, pipelineRoot, nav)
    if (why) return why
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

/** The refusal for a windowed Read (offset or limit) of an enforced file above `nav_small_bytes`, once
 *  `nav_read_windows` such Reads of it have passed: the exact call that returns the same lines through the
 *  navigation engine. Undefined to allow. A dossier and the protected phase files are not here. The caller lets the
 *  identical call through on its repeat. */
export function readWindowReason(file: string, offset: number | undefined, limit: number | undefined, priorWindows: number, cfg: Config, navPolicy?: () => NavPolicy, cwd = process.cwd()): string | undefined {
  const nav = lazy(navPolicy)
  if (priorWindows < cfg.nav_read_windows || !enforced(file, cwd, cfg, nav, cfg.nav_small_bytes)) return undefined
  const first = Math.max(1, offset ?? 1)
  const last = limit !== undefined ? first + limit - 1 : (sizeOf(file, cwd)?.lines ?? first)
  const map = extname(file).toLowerCase() === ".md" ? "" : ", or code_outline for the map"
  return `a Read window of ${file} is a read of its lines by another name: use ${linesCall(file, `@${first}-${last}`)}${map}. Repeat the identical Read to read it anyway.`
}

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
