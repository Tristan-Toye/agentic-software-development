import { realCommand } from "./no-poll"

// The `bash:` rules of a sub-agent card, enforced. A card (sub-agents/<agent>.md) carries, in its front matter,
//
//   permission:
//     bash:
//       "*": "allow"
//       "git push *": "deny"
//
// Claude Code cannot scope Bash per command in an agent file, so this hook (shared/claude/bash-rules.ts) reads the
// card of the running sub-agent at call time and applies the map. The card is the only copy of the rules; nothing
// here lists a command. The checker scripts/check_permission_maps.py proves every card with a bash deny is covered.
//
// MATCHING
// - A pattern is a glob: `*` matches any run of characters (slashes and spaces included); everything else is literal.
//   A pattern is matched against the whole simple command, trimmed.
// - The MOST SPECIFIC matching pattern wins: the longest pattern. So `git diff*` (allow) beats `git *` (deny), and
//   `git push` (deny) beats `*` (allow). On equal length a deny wins. No matching pattern: allowed.
// - A scalar `bash: deny` (or `allow`) is the map {"*": verdict}.
//
// WHAT IS MATCHED
// The command line is cut into simple commands at unquoted `&&`, `||`, `;`, `|`, `&`, newlines and parentheses,
// quote-aware (`echo "a; git push"` is one command). Commands inside `$(...)`, backticks, `<(...)`, subshells and
// `{ ...; }` groups are looked at too, as are the script strings of `bash|sh|zsh|dash|ksh -c '...'` and the literal
// arguments of `eval`. Heredoc bodies are data, except for `$(...)` / backticks in an unquoted one. Each simple
// command is normalised, then matched on its own: leading `VAR=x` assignments, redirections and the wrappers
// `command exec env time nohup nice timeout stdbuf sudo` are stepped over, a path prefix on the binary is dropped
// (`/usr/bin/git`), and the global options of git before its subcommand (`-C dir`, `-c k=v`, `--git-dir=..`,
// `--work-tree=..`, `--no-pager`, ...) are removed, so `git -C wt push origin x` is matched as `git push origin x`.
// The call is refused if ANY simple command is refused.
//
// WHAT IT DOES NOT SEE (a careful tokenizer, not a shell)
// Aliases and shell functions; scripts or Makefile targets that call git themselves; `eval "$var"` and any command
// built from a variable or a substitution's output (`git $(echo push)`); `xargs git push`, `find -exec`, `ssh host
// git push` (the word after the wrapper is not looked at); a program that spawns git (an editor, `python -c`).
// It is a guard against the agent's habit, not a sandbox.

export type Verdict = "allow" | "deny"
export type Rule = { pattern: string; verdict: Verdict }
export type Parsed = { kind: "none" } | { kind: "rules"; rules: Rule[] } | { kind: "malformed"; why: string }

// ---- the card ----------------------------------------------------------------------------------------------------

const ENTRY = /^\s+"((?:[^"\\]|\\.)*)"\s*:\s*"?(allow|deny)"?\s*(?:#.*)?$/

// The `bash:` map of a card's front matter. `none` when the card has no permission map or no `bash:` key in it
// (nothing to enforce); `malformed` when it has a `bash:` key whose value this parser cannot read.
export function parseBashRules(card: string): Parsed {
  const lines = card.split("\n")
  if (lines[0]?.trim() !== "---") return { kind: "none" }
  const end = lines.findIndex((l, i) => i > 0 && l.trim() === "---")
  const front = end < 0 ? lines.slice(1) : lines.slice(1, end)
  const perm = front.findIndex((l) => /^permission:\s*$/.test(l))
  if (perm < 0) return { kind: "none" }
  // The permission block: the indented lines under `permission:`.
  const block: string[] = []
  for (const l of front.slice(perm + 1)) {
    if (l.trim() === "" || /^\s*#/.test(l) || /^\s/.test(l)) block.push(l)
    else break
  }
  const at = block.findIndex((l) => /^ {2}bash:/.test(l))
  if (at < 0) return { kind: "none" }
  if (end < 0) return { kind: "malformed", why: "the front matter has no closing ---" }
  const head = block[at].replace(/^ {2}bash:\s*/, "").replace(/\s+#.*$/, "").trim()
  if (head) {
    const scalar = /^"?(allow|deny)"?$/.exec(head)
    return scalar
      ? { kind: "rules", rules: [{ pattern: "*", verdict: scalar[1] as Verdict }] }
      : { kind: "malformed", why: `\`bash: ${head}\` is neither allow, deny nor a pattern map` }
  }
  const rules: Rule[] = []
  for (const l of block.slice(at + 1)) {
    if (l.trim() === "" || /^\s*#/.test(l)) continue
    if (/^ {0,2}\S/.test(l)) break // a sibling key of bash:
    const m = ENTRY.exec(l)
    if (!m || !/^ {4}\S/.test(l)) return { kind: "malformed", why: `cannot read the line \`${l.trim().slice(0, 80)}\`` }
    rules.push({ pattern: m[1].replace(/\\(.)/g, "$1"), verdict: m[2] as Verdict })
  }
  return rules.length ? { kind: "rules", rules } : { kind: "malformed", why: "the bash: map has no entries" }
}

// ---- matching ----------------------------------------------------------------------------------------------------

export const globRegExp = (pattern: string) =>
  new RegExp("^" + pattern.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, "[\\s\\S]*") + "$")

// The rule that decides one normalised simple command: the longest matching pattern, a deny on a tie; undefined when none matches.
export function decide(rules: Rule[], command: string): Rule | undefined {
  let best: Rule | undefined
  for (const r of rules) {
    if (!globRegExp(r.pattern).test(command)) continue
    if (!best || r.pattern.length > best.pattern.length || (r.pattern.length === best.pattern.length && r.verdict === "deny")) best = r
  }
  return best
}

// ---- the command line --------------------------------------------------------------------------------------------

const MAX_DEPTH = 6

// Per command (keyed by its words array): the commands of the substitutions in its words, the earlier stages of its
// pipeline (a group or a compound command counts as all its commands), its here-strings and heredoc bodies, and for
// a command inside groups the commands that close them (`done < <(...)` feeds the whole loop). `expand` is false for a
// quoted heredoc, whose `$x` is text. Only the kill-by-name rule asks for it.
type Trace = {
  fed: Map<string[], string[][]>
  up: Map<string[], string[][]>
  input: Map<string[], { text: string; expand: boolean }[]>
  closers: Map<string[], string[][]>
}

const addInput = (trace: Trace | undefined, owner: string[], text: string, expand: boolean) =>
  trace?.input.set(owner, [...(trace.input.get(owner) ?? []), { text, expand }])

// The words that may stand before the keyword that opens a compound command, and the keywords.
const BEFORE_OPENER = new Set(["then", "else", "elif", "do", "!", "time", "{"])
const OPENERS = new Set(["for", "while", "until", "if", "select"])
const CLOSERS = new Set(["done", "fi", "}"])

// How many groups a command opens: each `{` and compound keyword at its head.
function opened(words: string[]): number {
  let n = 0
  for (const w of words) {
    if (w === "{" || OPENERS.has(w)) n++
    if (!BEFORE_OPENER.has(w)) break
  }
  return n
}

// Every simple command of a line, as its words (quotes removed), including those inside substitutions.
export function commandsOf(line: string, depth = 0, trace?: Trace): string[][] {
  const out: string[][] = []
  if (depth > MAX_DEPTH) return out
  new Scanner(line, out, depth, trace).run(0, "")
  return out
}

class Scanner {
  heredocs: { delim: string; tabs: boolean; expand: boolean; owner: string[] }[] = []
  constructor(readonly s: string, readonly out: string[][], readonly depth: number, readonly trace?: Trace) {}

  // Scans from i until the `closer` (")" or "`") at this nesting, or the end; returns the index after it.
  // `arrayOf`: these are the elements of that command's array `A=(...)`: words, not commands; only their substitutions run.
  run(start: number, closer: "" | ")" | "`", arrayOf?: string[]): number {
    const { s } = this
    let words: string[] = []
    let word = ""
    let inWord = false
    let skip = false // the next word is a redirection target
    let parens = 0
    let i = start
    let fed: string[][] = [] // commands of this command's substitutions
    let up: string[][] = [] // earlier stages of this pipeline
    let last: string[][] = [] // the command or group that ended last
    let hereString = false // the redirection target to come is the text of a `<<<`
    const groups: { start: number; up: string[][] }[] = [] // open groups and compounds, with the pipeline that feeds each
    const openGroup = (from: number) => groups.push({ start: from, up })
    const closeGroup = (closer?: string[]) => {
      const g = groups.pop()
      if (!g) return
      last = this.out.slice(g.start)
      if (closer) for (const w of last) if (w !== closer) this.trace?.closers.set(w, [...(this.trace.closers.get(w) ?? []), closer])
      up = g.up
    }
    // runs a scan that may hold substitutions, and notes the commands it found as feeding this command
    const sub = (scan: () => number) => {
      const before = this.out.length
      const next = scan()
      fed.push(...this.out.slice(before))
      return next
    }
    const endWord = () => {
      if (inWord) {
        if (!skip) words.push(word)
        else if (hereString) addInput(this.trace, words, word, true)
        skip = false
      }
      word = ""
      inWord = false
    }
    const endCommand = () => {
      endWord()
      skip = false
      if (words.length && arrayOf) {
        for (const w of words) addInput(this.trace, arrayOf, w, true)
        fed = []
      } else if (words.length) {
        this.out.push(words)
        this.trace?.fed.set(words, fed)
        this.trace?.up.set(words, up)
        last = [words]
        fed = []
        if (CLOSERS.has(words[0])) closeGroup(words)
        else for (let k = opened(words); k > 0; k--) openGroup(this.out.length - 1)
      }
      words = []
    }
    while (i < s.length) {
      const c = s[i]
      if (c === "'") {
        const j = s.indexOf("'", i + 1)
        const e = j < 0 ? s.length : j
        word += s.slice(i + 1, e)
        inWord = true
        i = e + 1
      } else if (c === '"') {
        i = sub(() => this.dquote(i + 1, (t) => (word += t)))
        inWord = true
      } else if (c === "\\") {
        if (s[i + 1] === "\n") i += 2
        else {
          if (i + 1 < s.length) word += s[i + 1]
          inWord = true
          i += 2
        }
      } else if (c === "$" && s[i + 1] === "(") {
        // a substitution: its commands count, the word it sits in is unknown text
        i = sub(() => this.run(i + 2, ")"))
        inWord = true
      } else if (c === "`") {
        if (closer === "`") {
          endCommand()
          return i + 1
        }
        i = sub(() => this.run(i + 1, "`"))
        inWord = true
      } else if (c === "(" && inWord && /^[A-Za-z_]\w*\+?=$/.test(word)) {
        i = sub(() => this.run(i + 1, ")", words))
      } else if (c === "(" ) {
        endCommand()
        openGroup(this.out.length)
        parens++
        i++
      } else if (c === ")") {
        endCommand()
        if (parens > 0) {
          parens--
          closeGroup()
        } else if (closer === ")") return i + 1
        i++
      } else if (c === "<" && s[i + 1] === "(" || c === ">" && s[i + 1] === "(") {
        i = sub(() => this.run(i + 2, ")"))
        inWord = true
      } else if (c === "<" && s.startsWith("<<", i) && s[i + 2] !== "<") {
        if (/^\d+$/.test(word)) { word = ""; inWord = false }
        i = this.heredocStart(i + 2, words)
      } else if (c === "<" || c === ">" || (c === "&" && s[i + 1] === ">")) {
        if (inWord && /^\d+$/.test(word)) { word = ""; inWord = false } else endWord()
        hereString = s.startsWith("<<<", i)
        i++
        while (i < s.length && /[<>&|]/.test(s[i])) i++
        skip = true
      } else if (c === ";" || c === "|" || c === "&" || c === "\n") {
        endCommand()
        if (c === "|" && s[i + 1] !== "|" && s[i - 1] !== "|") {
          up = [...up, ...last]
          last = []
        } else if (last.length || (c !== "\n" && !(c === "&" && s[i - 1] === "|"))) {
          up = groups.at(-1)?.up ?? [] // any other separator ends the pipeline; a newline straight after a `|` does not
          last = []
        }
        i++
        if (c === "\n" && this.heredocs.length) i = this.heredocBodies(i)
      } else if (c === " " || c === "\t") {
        endWord()
        i++
      } else if (c === "#" && !inWord) {
        while (i < s.length && s[i] !== "\n") i++
      } else {
        word += c
        inWord = true
        i++
      }
    }
    endCommand()
    return i
  }

  // A double-quoted string from i (just after the opening quote): its text goes to `add`, its substitutions are scanned. Returns the index after the closing quote.
  dquote(start: number, add: (t: string) => void): number {
    const { s } = this
    let i = start
    while (i < s.length && s[i] !== '"') {
      if (s[i] === "\\" && i + 1 < s.length) {
        add(s[i + 1])
        i += 2
      } else if (s[i] === "$" && s[i + 1] === "(") i = this.run(i + 2, ")")
      else if (s[i] === "`") i = this.run(i + 1, "`")
      else add(s[i++])
    }
    return i + 1
  }

  // `<<[-]DELIM` after the operator: remember it, its body is skipped at the next newline.
  heredocStart(from: number, owner: string[]): number {
    const { s } = this
    let i = from
    const tabs = s[i] === "-"
    if (tabs) i++
    while (s[i] === " " || s[i] === "\t") i++
    let delim = ""
    let expand = true
    while (i < s.length && !/[\s;|&<>()]/.test(s[i])) {
      if (s[i] === "'" || s[i] === '"') {
        const j = s.indexOf(s[i], i + 1)
        delim += s.slice(i + 1, j < 0 ? s.length : j)
        i = (j < 0 ? s.length : j) + 1
        expand = false
      } else if (s[i] === "\\") {
        delim += s[i + 1] ?? ""
        i += 2
        expand = false
      } else delim += s[i++]
    }
    this.heredocs.push({ delim, tabs, expand, owner })
    return i
  }

  // From the start of the line after a newline: the bodies of the pending heredocs. An unquoted one may run substitutions.
  heredocBodies(from: number): number {
    const { s } = this
    let i = from
    for (const h of this.heredocs.splice(0)) {
      const body: string[] = []
      while (i < s.length) {
        let e = s.indexOf("\n", i)
        if (e < 0) e = s.length
        const line = s.slice(i, e)
        i = Math.min(e + 1, s.length)
        if ((h.tabs ? line.replace(/^\t+/, "") : line) === h.delim) break
        body.push(line)
      }
      addInput(this.trace, h.owner, body.join("\n"), h.expand)
      if (h.expand)
        for (const sub of substitutions(body.join("\n"), this.depth)) {
          this.out.push(...sub)
          this.trace?.fed.get(h.owner)?.push(...sub)
        }
    }
    return i
  }
}

// The commands inside `$(...)` and backticks of a heredoc body.
function substitutions(text: string, depth: number): string[][][] {
  if (!/\$\(|`/.test(text)) return []
  // Scan the body as a double-quoted string: its substitutions are run, its text is dropped.
  const out: string[][] = []
  new Scanner(text + '"', out, depth).dquote(0, () => {})
  return [out]
}

// ---- one simple command ------------------------------------------------------------------------------------------

const SHELLS = new Set(["bash", "sh", "zsh", "dash", "ksh"])
// Words that stand before a command without being one: `then git push`, `{ git push; }`, `! git push`, `sudo git push`.
const LEAD = new Set(["then", "else", "elif", "do", "if", "while", "until", "{", "}", "!", "sudo", "doas"])
// git options that stand before the subcommand; the ones with a separate value are listed.
const GIT_VALUE_OPT = new Set(["-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix", "--config-env"])

const base = (w: string) => w.replace(/^.*\//, "")

// The command a simple command runs, with the wrappers, assignments and path prefix gone and git's global options removed.
export function normalise(words: string[]): string[] {
  let w = words
  for (let guard = 0; guard < 8 && w.length; guard++) {
    const before = w.length
    w = realCommand(w)
    while (w.length && (LEAD.has(w[0]) || /^(?:sudo|doas)$/.test(w[0]))) w = w.slice(1)
    if (w.length === before) break
  }
  if (!w.length) return w
  w = [base(w[0]), ...w.slice(1)]
  if (w[0] === "git") {
    let i = 1
    while (i < w.length && w[i].startsWith("-")) {
      const opt = w[i].replace(/=.*/, "")
      i += GIT_VALUE_OPT.has(opt) && !w[i].includes("=") ? 2 : 1
    }
    w = ["git", ...w.slice(i)]
  }
  return w
}

// ---- the verdict on a whole call ---------------------------------------------------------------------------------

export type Refusal = { pattern: string; command: string }

// The first simple command of `line` the rules refuse, looking into substitutions, `sh -c` strings and `eval`; undefined when none is.
export function refused(rules: Rule[], line: string, depth = 0): Refusal | undefined {
  for (const raw of commandsOf(line, depth)) {
    const w = normalise(raw)
    if (!w.length) continue
    const command = w.join(" ").trim()
    const rule = decide(rules, command)
    if (rule?.verdict === "deny") return { pattern: rule.pattern, command }
    if (depth >= MAX_DEPTH) continue
    let inner: string | undefined
    if (SHELLS.has(w[0])) {
      const c = w.findIndex((a, i) => i > 0 && /^-[A-Za-z]*c[A-Za-z]*$/.test(a))
      if (c > 0 && w[c + 1] !== undefined) inner = w[c + 1]
    } else if (w[0] === "eval" && w.length > 1) inner = w.slice(1).join(" ")
    if (inner !== undefined) {
      const r = refused(rules, inner, depth + 1)
      if (r) return r
    }
  }
  return undefined
}

// ---- kill by name ------------------------------------------------------------------------------------------------
//
// A kill by process name also reaps the identical process of another worktree or session ("Never reap another
// worktree's processes"). Refused: `pkill`, `killall`, and `kill` (direct or through `xargs`) whose PIDs come from
// `pgrep`, `pidof` or `ps | grep`: by substitution, pipe, or a variable set from one of them on the same line.
// Allowed: `kill <pid>`, `kill $!`, a PID file, a search by parent (`-P <pid>`), signal 0, and a lone `pgrep`.
// Not seen: PIDs carried from an earlier call or through a file, `case` arms, functions, `lsof -t` (by port), scripts.

const PID_SEARCH = new Set(["pgrep", "pidof"])
const TEXT_FILTERS = new Set(["grep", "egrep", "rg", "awk", "gawk", "sed"])

// The value of an option: after it (`-P 1`, a flag cluster like `-fP 1`), attached (`-fP1`) or after `=`.
// `undefined` when no argument is that option. An attached value must look like `attached`: `-PIPE` is a signal.
function optionValue(args: string[], cluster: RegExp, long: string, attached: RegExp): string | undefined {
  for (const [i, a] of args.entries()) {
    if (a === long || cluster.test(a)) return args[i + 1]
    if (a.startsWith(long + "=")) return a.slice(long.length + 1)
    const v = attached.exec(a)?.[1]
    if (v !== undefined) return v
  }
  return undefined
}

// `pgrep -P <pid>` / `pkill -P <pid>` reaches the children of one process only, not everything of a name.
const byParent = (args: string[]) => {
  const v = optionValue(args, /^-[a-z]*P$/, "--parent", /^-[a-z]*P(\d+|\$.*)$/)
  return v !== undefined && v !== "1"
}

// `-F <pidfile>` reaches the PIDs a file names.
const byPidfile = (args: string[]) => optionValue(args, /^-[a-z]*F$/, "--pidfile", /^-[a-z]*F([^A-Z].*)$/) !== undefined

// `ps -p <pid>` and `ps --ppid <pid>` list one process or one parent's children.
const psByPid = (args: string[]) =>
  [optionValue(args, /^-[a-zA-Z]*p$/, "--pid", /^-[a-z]*p(\d.*|\$.*)$/), optionValue(args, /^--ppid$/, "--ppid", /^$a/)].some(
    (v) => v !== undefined && v !== "1",
  )

const bareCommand = (words: string[]) => {
  const w = normalise(words)
  return w[0] === "rtk" ? normalise(w.slice(w[1] === "proxy" ? 2 : 1)) : w
}

// Whether these commands pick processes by name.
function searchesByName(commands: string[][]): boolean {
  const all = commands.map(bareCommand)
  const ps = all.filter((w) => w[0] === "ps").map((w) => w.slice(1))
  return (
    all.some((w) => PID_SEARCH.has(w[0]) && !byParent(w.slice(1)) && !byPidfile(w.slice(1))) ||
    ps.some((args) => args.some((a) => /^-[a-zA-Z]*C/.test(a))) ||
    (ps.some((args) => !psByPid(args)) && all.some((w) => TEXT_FILTERS.has(w[0])))
  )
}

function harmlessNameKill(name: string, args: string[]): boolean {
  if (args.some((a) => a === "-0" || a === "--help" || a === "--version" || a === "-V")) return true
  return name === "killall" ? args.some((a) => a === "-l" || a === "--list") : byParent(args) || byPidfile(args)
}

// The script texts a command runs: `sh -c '...'`, `eval`, and the heredoc or here-string a shell reads as its
// script, its own or one piped into it.
function scriptsOf(name: string, args: string[], stages: string[][], trace: Trace): string[] {
  if (name === "eval") return [args.join(" ")]
  if (!SHELLS.has(name)) return []
  const c = args.findIndex((a) => /^-[A-Za-z]*c[A-Za-z]*$/.test(a))
  if (c >= 0) return args.slice(c + 1, c + 2)
  const readsStdin = args.includes("-s") || args.every((a, i) => /^[-+]/.test(a) || /^[-+]o$/.test(args[i - 1] ?? ""))
  return readsStdin ? stages.flatMap((w) => (trace.input.get(w) ?? []).map((i) => i.text)) : []
}

// The first command of `line` that kills processes by name, as text; undefined when none does.
export function killByName(line: string, depth = 0): string | undefined {
  if (!/kill/.test(line)) return undefined
  const trace: Trace = { fed: new Map(), up: new Map(), input: new Map(), closers: new Map() }
  const tainted = new Set<string>() // variables that hold PIDs found by name
  const usesTainted = (args: string[]) => args.some((a) => [...a.matchAll(/\$\{?([A-Za-z_]\w*)/g)].some((m) => tainted.has(m[1])))
  // a here-string or an unquoted heredoc that names a tainted variable
  const readsTainted = (w: string[]) => (trace.input.get(w) ?? []).some((i) => i.expand && usesTainted([i.text]))
  // whether these commands hand on PIDs found by name
  const carriesPids = (commands: string[][]) => searchesByName(commands) || commands.some((w) => usesTainted(w) || readsTainted(w))
  for (const raw of commandsOf(line, depth, trace)) {
    if (raw[0] === "command" && /^-[vV]$/.test(raw[1] ?? "")) continue // a lookup, not a run
    // what feeds a command: its substitutions and input, its pipeline, and the input of the loop or group around it
    const fed = carriesPids(trace.fed.get(raw) ?? []) || readsTainted(raw)
    const stages = trace.up.get(raw) ?? []
    const piped = carriesPids(stages) || stages.some((w) => carriesPids(trace.fed.get(w) ?? []))
    const around = (trace.closers.get(raw) ?? []).some((c) => carriesPids(trace.fed.get(c) ?? []) || readsTainted(c))
    for (const word of raw) {
      const assigned = /^([A-Za-z_]\w*)\+?=/.exec(word)
      if (assigned && fed) tainted.add(assigned[1])
    }
    const w = bareCommand(raw)
    const [name, ...args] = w
    if (name === undefined) continue
    const found = w.join(" ").trim()
    if (name === "for" && (fed || usesTainted(args.slice(1))) && args[0]) tainted.add(args[0])
    else if ((name === "read" || name === "mapfile" || name === "readarray") && (piped || fed || around)) for (const a of args) tainted.add(a)
    else if ((name === "pkill" || name === "killall") && !harmlessNameKill(name, args)) return found
    else if (name === "kill" && !args.some((a) => a === "-0" || a === "-l" || a === "-L") && (fed || usesTainted(args))) return found
    else if (name === "xargs") {
      const targets = args.map(base)
      if (targets.includes("pkill") || targets.includes("killall")) return found
      if ((piped || fed || around) && args.some((a) => /(^|[\s/;])kill(\s|$)/.test(a))) return found
    } else if (name === "find") {
      for (const [i, a] of args.entries()) {
        if (!/^-(exec|execdir|ok|okdir)$/.test(a)) continue
        const [run, ...rest] = bareCommand(args.slice(i + 1))
        if ((run === "pkill" || run === "killall") && !harmlessNameKill(run, rest)) return found
        for (const script of scriptsOf(run ?? "", rest, [], trace)) if (killByName(script, depth + 1)) return found
      }
    } else if (depth < MAX_DEPTH) {
      for (const script of scriptsOf(name, args, [raw, ...stages], trace)) {
        const r = killByName(script, depth + 1)
        if (r) return r
      }
    }
  }
  return undefined
}

export const killByNameMessage = (command: string) =>
  `Bash refused: \`${command.slice(0, 160)}\` kills processes by name, which also stops the identical process of another ` +
  `worktree or session. Kill only a PID you started yourself: keep it (\`cmd & echo $!\`), then \`kill <pid>\` ` +
  `(stop a run_in_background call with TaskStop). For a process you did not start, ask the owner ` +
  `(a sub-agent reports it to the orchestrator).`

export const bashRulesOn = (env: Record<string, string | undefined> = process.env) => env.ASD_BASH_RULES !== "0"

// What the hook says when `agent`'s card refuses a command. One text for every card: which pattern of which card,
// and where the step belongs. The allow patterns narrower than `*` are named, so the agent sees what it may do.
export function refusalMessage(agent: string, r: Refusal, rules: Rule[]): string {
  const allowed = rules.filter((x) => x.verdict === "allow" && x.pattern !== "*").map((x) => `\`${x.pattern}\``)
  return (
    `Bash refused: \`${r.command}\` matches the rule \`${r.pattern}: deny\` in sub-agents/${agent}.md; ` +
    `this step belongs to the orchestrator.` +
    (allowed.length ? ` Allowed here instead: ${allowed.join(", ")}.` : "")
  )
}

export const malformedMessage = (agent: string, why: string) =>
  `Bash refused: sub-agents/${agent}.md has a bash: permission map this hook cannot read (${why}); ` +
  `every Bash call of this agent is refused until the card is fixed. Report it to the orchestrator.`
