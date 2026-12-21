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

// Every simple command of a line, as its words (quotes removed), including those inside substitutions.
export function commandsOf(line: string, depth = 0): string[][] {
  const out: string[][] = []
  if (depth > MAX_DEPTH) return out
  new Scanner(line, out, depth).run(0, "")
  return out
}

class Scanner {
  heredocs: { delim: string; tabs: boolean; expand: boolean }[] = []
  constructor(readonly s: string, readonly out: string[][], readonly depth: number) {}

  // Scans from i until the `closer` (")" or "`") at this nesting, or the end; returns the index after it.
  run(start: number, closer: "" | ")" | "`"): number {
    const { s } = this
    let words: string[] = []
    let word = ""
    let inWord = false
    let skip = false // the next word is a redirection target
    let parens = 0
    let i = start
    const endWord = () => {
      if (inWord) {
        if (skip) skip = false
        else words.push(word)
      }
      word = ""
      inWord = false
    }
    const endCommand = () => {
      endWord()
      skip = false
      if (words.length) this.out.push(words)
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
        i = this.dquote(i + 1, (t) => (word += t))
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
        i = this.run(i + 2, ")")
        inWord = true
      } else if (c === "`") {
        if (closer === "`") {
          endCommand()
          return i + 1
        }
        i = this.run(i + 1, "`")
        inWord = true
      } else if (c === "(" ) {
        endCommand()
        parens++
        i++
      } else if (c === ")") {
        endCommand()
        if (parens > 0) parens--
        else if (closer === ")") return i + 1
        i++
      } else if (c === "<" && s[i + 1] === "(" || c === ">" && s[i + 1] === "(") {
        endCommand()
        i++ // the "(" is next
      } else if (c === "<" && s.startsWith("<<", i) && s[i + 2] !== "<") {
        if (/^\d+$/.test(word)) { word = ""; inWord = false }
        i = this.heredocStart(i + 2)
      } else if (c === "<" || c === ">" || (c === "&" && s[i + 1] === ">")) {
        if (inWord && /^\d+$/.test(word)) { word = ""; inWord = false } else endWord()
        i++
        while (i < s.length && /[<>&|]/.test(s[i])) i++
        skip = true
      } else if (c === ";" || c === "|" || c === "&" || c === "\n") {
        endCommand()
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
  heredocStart(from: number): number {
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
    this.heredocs.push({ delim, tabs, expand })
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
      if (h.expand) for (const sub of substitutions(body.join("\n"), this.depth)) this.out.push(...sub)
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
