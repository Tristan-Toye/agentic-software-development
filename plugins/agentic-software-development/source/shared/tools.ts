import { spawn } from "node:child_process"
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { dirname, isAbsolute, join, resolve } from "node:path"
import { archFind } from "./arch"
import { MAX_SUMMARY_CHARS, TOOL as CHECKPOINT } from "./checkpoint"

// Definitions of the tools. The Claude Code MCP server (shared/claude/mcp.ts) builds JSON
// Schema from this list. Description, parameters and (for the code_* tools) execute
// live here once. phase_checkpoint has no execute: the MCP server handles it.
//
// The code_* tools wrap scripts/code_nav.py, which parses Rust (tokenizer-exact brace
// matching), C# (masked-source brace scanner), Python (ast), TypeScript and JavaScript
// (masked-source scanner) and Markdown (headings, fences respected)
// and returns one item or one section, bounded in size. They hold no state and persist nothing. The repository
// profile (`nav.*`) chooses which of them a repository offers: navTools() below, and code_nav.py refuses the same
// requests itself (exit 3), so the script fallback behaves like the tools.

export type Host = "claude"

export type Param = {
  name: string
  // "array" is a list of strings; "string|boolean" takes either (a Claude-only checkpoint field).
  type: "string" | "number" | "boolean" | "array" | "string|boolean"
  optional?: boolean
  // The hosts that offer this parameter; absent = all.
  hosts?: Host[]
  description: string
  // Only for a string parameter with a closed set of values.
  enum?: string[]
}

export type ToolContext = { directory: string }

export type ToolDef = {
  name: string
  description: string
  // One sentence per host, appended to the description.
  hostNote?: Partial<Record<Host, string>>
  params: Param[]
  execute?: (args: Record<string, any>, ctx: ToolContext) => string | Promise<string>
}

// The script lives in this repo, one directory above shared/ (resolved through symlinks).
const SCRIPT = join(dirname(realpathSync(import.meta.path)), "..", "scripts", "code_nav.py")

// A lookup that runs longer than this is stopped and answered with an error, so one runaway walk (a root that holds
// many checkouts, a grep over a whole disk) cannot hold the session for hours. ASD_NAV_TIMEOUT_MS overrides it.
const DEFAULT_TIMEOUT_MS = 120_000
export function navTimeoutMs(): number {
  const raw = Number(process.env.ASD_NAV_TIMEOUT_MS)
  return Number.isFinite(raw) && raw > 0 ? raw : DEFAULT_TIMEOUT_MS
}

// `bounded: false` for a call that writes a file (code_replace): stopping it halfway could leave the file half written.
// The script runs in its own process group, so a stop also ends what it started (grep, the TypeScript helper,
// rust-analyzer), not only Python. A language server runs in a group of its own; a guard kills it when the script dies.
// Every running lookup's process group. A detached group no longer dies with the server, so when the server is
// stopped (a signal, or its own exit) it ends each group itself.
const liveGroups = new Set<number>()
function endGroup(pid: number) {
  try {
    process.kill(-pid, "SIGKILL")
  } catch {
    // already gone
  }
}
let groupsWatched = false
function watchServerExit() {
  if (groupsWatched) return
  groupsWatched = true
  process.on("exit", () => liveGroups.forEach(endGroup))
  for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"] as const) {
    process.on(signal, () => {
      liveGroups.forEach(endGroup)
      process.exit(128 + ({ SIGHUP: 1, SIGINT: 2, SIGTERM: 15 } as const)[signal])
    })
  }
}

async function run(args: string[], cwd: string, noMatch?: string, bounded = true): Promise<string> {
  watchServerExit()
  const proc = spawn("python3", [SCRIPT, ...args], { cwd, stdio: ["ignore", "pipe", "pipe"], detached: true })
  if (proc.pid) liveGroups.add(proc.pid)
  const outChunks: Buffer[] = []
  const errChunks: Buffer[] = []
  proc.stdout.on("data", (b: Buffer) => outChunks.push(b))
  proc.stderr.on("data", (b: Buffer) => errChunks.push(b))
  const limit = navTimeoutMs()
  let timedOut = false
  const timer = bounded
    ? setTimeout(() => {
        timedOut = true
        if (proc.pid) endGroup(proc.pid)
      }, limit)
    : undefined
  const exitCode: number = await new Promise((done) => {
    proc.on("error", () => done(127))
    proc.on("close", (code) => done(code ?? 1))
  })
  if (timer) clearTimeout(timer)
  if (proc.pid) liveGroups.delete(proc.pid)
  const out = Buffer.concat(outChunks).toString()
  const errText = Buffer.concat(errChunks).toString()
  if (timedOut) {
    return (
      `code_nav failed (timed out after ${Math.round(limit / 1000)} s): \`${args.slice(0, 4).join(" ")}\` did not finish. ` +
      "Narrow the search: pass a root or path inside one checkout (a directory of the code you mean), not a folder that holds many."
    )
  }
  if (exitCode === 0) return out
  const err = errText.trim()
  // grep's exit 1: nothing matched, which is an answer.
  if (noMatch && exitCode === 1 && !err && !out) return noMatch
  // Exit 3: the repository profile turns this request off. An answer, not a tool failure.
  if (exitCode === 3) return `${err}${out ? `\n${out}` : ""}`
  return `code_nav failed (exit ${exitCode}): ${err}${out ? `\n${out}` : ""}`
}

// code_replace reads a whole file and writes it back: two at once on one file would lose one edit. Calls on the same
// file run one after another; other files are not held up.
const writers = new Map<string, Promise<unknown>>()
function oneWriterPerFile<T>(file: string, work: () => Promise<T>): Promise<T> {
  const before = writers.get(file) ?? Promise.resolve()
  const next = before.then(work, work)
  const tail = next.catch(() => undefined)
  writers.set(file, tail)
  tail.then(() => {
    if (writers.get(file) === tail) writers.delete(file)
  })
  return next
}

const abs = (path: string, ctx: ToolContext) => (isAbsolute(path) ? path : resolve(ctx.directory, path))

// The plugin's own documents, found by short name, so an agent never guesses a path into the plugin cache or reads
// a 40 KB phase file whole for one rule: references/**, commands/*, primary-agents/*, skills/**/SKILL.md.
const PLUGIN_ROOT = join(dirname(realpathSync(import.meta.path)), "..")
export function pluginDocs(): string[] {
  const out: string[] = []
  for (const pat of ["references/**/*.md", "commands/*.md", "primary-agents/*.md"]) for (const f of new Bun.Glob(pat).scanSync({ cwd: PLUGIN_ROOT })) out.push(f)
  return out.sort()
}
/** The plugin document a short name means: `phase-4` → references/work-on/phase-4.md, `formats/dossier`, `runner`, `payloads/implementer`, `fix-deferred` (a command). */
export function resolveRef(name: string): { file?: string; candidates: string[] } {
  const want = name.trim().replace(/\.md$/, "").replace(/^\/+/, "").replace(/^references\//, "")
  const docs = pluginDocs()
  const exact = docs.filter((d) => d.replace(/\.md$/, "") === `references/${want}` || d.replace(/\.md$/, "") === want)
  const tail = exact.length ? exact : docs.filter((d) => d.replace(/\.md$/, "").endsWith("/" + want) || d.replace(/\.md$/, "") === want)
  return tail.length === 1 ? { file: join(PLUGIN_ROOT, tail[0]), candidates: tail } : { candidates: tail }
}

export const TOOLS: ToolDef[] = [
  {
    name: "code_outline",
    description:
      "Use instead of reading a whole Rust (.rs), Python (.py), C# (.cs), TypeScript/JavaScript (.ts .tsx .mts .cts .js .jsx .mjs .cjs) " +
      "or Markdown (.md) file to learn what is in it: returns every item (mod, fn, struct, enum, trait, impl, const, class, def, " +
      "function, interface, type, namespace, re-export; headings for markdown) with its " +
      "1-based line range, kind, qualified name and first doc line, nested items indented. Then fetch only what " +
      "you need with code_item or doc_section. Output is bounded, never the file's bytes.",
    params: [{ name: "path", type: "string", description: "file to outline; absolute or relative to the working directory" }],
    execute: ({ path }, ctx) => run(["outline", abs(path, ctx)], ctx.directory),
  },
  {
    name: "code_item",
    description:
      "Use instead of sed -n line windows, whole-file reads or grep chains to read ONE Rust, Python, C#, TypeScript or JavaScript item. " +
      "SYMBOL is a qualified name (`Type::method`, `module::fn`, `Class.method`) or a bare name when unique " +
      "(an ambiguous one lists the candidates). mode: `contract` = docs + attributes + signature with bodies " +
      "elided (impl/trait/class: each member's docs + signature; struct/enum: the whole declaration) — the cheap " +
      "way to learn an API; `members` = a struct/enum/trait plus every impl block for it in the file " +
      "(inherent and trait impls) in contract form, the whole API of a type in one call; `signature` = " +
      "signature only; `doc` = doc comments only; `api` = every exported or public item of the file (SYMBOL `*`) or " +
      "type as a signature, no doc comments needed; `full` (default) = attributes + docs + the whole item. " +
      "Several items in one call: separate the symbols with ` | ` (`Config::load | Config::save`). Prints a " +
      "path:start-end header per item. SYMBOL `@N` or `@N-M` addresses by line.",
    params: [
      { name: "path", type: "string", description: "a .rs, .py, .cs, .ts, .tsx, .js (or other TypeScript/JavaScript) file" },
      { name: "symbol", type: "string", description: "qualified or bare item name, e.g. `RunConfig::from_values`; several as `A | B`" },
      { name: "mode", type: "string", optional: true, enum: ["full", "contract", "members", "doc", "signature", "api"], description: "default full" },
    ],
    execute: ({ path, symbol, mode }, ctx) => run(["item", abs(path, ctx), symbol, "--mode", mode ?? "full"], ctx.directory),
  },
  {
    name: "code_find",
    description:
      "Use instead of grep/glob chains to find where a Rust, Python, C#, TypeScript or JavaScript symbol is DEFINED across a tree: one row " +
      "per definition, `path:line  kind  qualified_name  — first doc line`, exact name matches first, then " +
      "suffix matches (`new` finds every `X::new`). Skips target/, .git/, node_modules/, .venv/, .next/. Not for " +
      "finding usages or text: use grep for that.",
    params: [
      { name: "symbol", type: "string", description: "name to find, bare or qualified" },
      { name: "root", type: "string", optional: true, description: "directory to search, inside one checkout (never a folder of checkouts); default the working directory" },
      { name: "kind", type: "string", optional: true, description: "restrict to a kind: fn, struct, enum, trait, impl, const, class, ..." },
    ],
    execute: ({ symbol, root, kind }, ctx) => {
      const args = ["find", symbol, "--root", root ? abs(root, ctx) : ctx.directory]
      if (kind) args.push("--kind", kind)
      return run(args, ctx.directory)
    },
  },
  {
    name: "code_callers",
    description:
      "Use instead of grep chains to find the CALL SITES of a Rust, Python, C#, TypeScript or JavaScript function or method, " +
      "or every USE of a field, enum variant, const, static, property, getter or event (no call parentheses; the declaration is " +
      "not listed): one row per " +
      "site, `path:line  enclosing_item  [exact|inferred]  — source line`, sorted by path and line. Rust asks " +
      "rust-analyzer first (incoming calls; references for a field, variant, const or static) and TypeScript/JavaScript the " +
      "TypeScript language server (incoming calls; references for a property, accessor or const): rows `exact`, hard time " +
      "limit, memory cap and machine-wide limit on concurrent sessions, then falls back and says why. TypeScript files the server did not answer for (tests, other " +
      "packages) are still searched by name. Otherwise, and for Python and C#, " +
      "rows come from a name search (`inferred`: they may include same-named functions of other types; comments " +
      "and string literals are skipped). Skips target/, .git/, node_modules/, .venv/. Pass `path` (the defining " +
      "file) when the name is ambiguous.",
    params: [
      { name: "symbol", type: "string", description: "function or method name, bare or qualified (`Type::method`, `Class.method`)" },
      { name: "root", type: "string", optional: true, description: "directory to search, inside one checkout (never a folder of checkouts); default the working directory" },
      { name: "path", type: "string", optional: true, description: "the file that defines it, when the name is ambiguous" },
      { name: "limit", type: "number", optional: true, description: "maximum rows; default 40" },
    ],
    execute: ({ symbol, root, path, limit }, ctx) => {
      const args = ["callers", symbol, "--root", root ? abs(root, ctx) : ctx.directory]
      if (path) args.push("--path", abs(path, ctx))
      if (limit) args.push("--limit", String(limit))
      return run(args, ctx.directory)
    },
  },
  {
    name: "code_search",
    description:
      "Use instead of grep chains to find the item that STATES a behaviour: a keyword search over the names and " +
      "the documentation comments (JSDoc for TypeScript) of Rust, Python, C#, TypeScript and JavaScript items, never over bodies. Every keyword must occur in the " +
      "item's name or doc text (case-insensitive); items with the keywords in the name rank first. One row per " +
      "item, `path:line  kind  qualified_name  — the first doc line holding a keyword`. Use it to find the contract " +
      "member whose documentation says what happens in a case, then read it with code_item (mode contract).",
    params: [
      { name: "keywords", type: "string", description: "one or more words, space separated; all must match" },
      { name: "root", type: "string", optional: true, description: "directory to search, inside one checkout (never a folder of checkouts); default the working directory" },
      { name: "kind", type: "string", optional: true, description: "restrict to a kind: fn, struct, enum, trait, const, class, ..." },
      { name: "limit", type: "number", optional: true, description: "maximum rows; default 40" },
    ],
    execute: ({ keywords, root, kind, limit }, ctx) => {
      const args = ["search", keywords, "--root", root ? abs(root, ctx) : ctx.directory]
      if (kind) args.push("--kind", kind)
      if (limit) args.push("--limit", String(limit))
      return run(args, ctx.directory)
    },
  },
  {
    name: "code_grep",
    description:
      "Use instead of grep chains to search the TEXT of files (bodies, strings, comments, markdown): one row per match, " +
      "`line  enclosing item or section  — text`, grouped by file. For definitions and call sites code_find and " +
      "code_callers stay the better tools. `files_only` lists file names only. Skips target/, .git/, node_modules/, .venv/, .next/.",
    params: [
      { name: "pattern", type: "string", description: "extended regular expression (a plain string when `fixed`)" },
      { name: "path", type: "string", optional: true, description: "file or directory; default the working directory" },
      { name: "fixed", type: "boolean", optional: true, description: "match the pattern as a plain string" },
      { name: "ignore_case", type: "boolean", optional: true, description: "case-insensitive" },
      { name: "word", type: "boolean", optional: true, description: "whole words only" },
      { name: "include", type: "string", optional: true, description: "only files matching this glob, e.g. `*.ts`" },
      { name: "context", type: "number", optional: true, description: "lines of context around a match, clipped to its item or section" },
      { name: "files_only", type: "boolean", optional: true, description: "only the names of the files that match" },
      { name: "limit", type: "number", optional: true, description: "maximum match rows; default 40" },
    ],
    execute: ({ pattern, path, fixed, ignore_case, word, include, context, files_only, limit }, ctx) => {
      const args = ["grep", "--skip-dirs"]
      if (limit) args.push("--limit", String(limit))
      args.push("--", "-r", "-n", fixed ? "-F" : "-E")
      if (ignore_case) args.push("-i")
      if (word) args.push("-w")
      if (files_only) args.push("-l")
      if (include) args.push(`--include=${include}`)
      if (context) args.push("-C", String(Math.trunc(context)))
      args.push("-e", pattern, path ? abs(path, ctx) : ctx.directory)
      return run(args, ctx.directory, "no matches")
    },
  },
  {
    name: "doc_section",
    description:
      "Use instead of reading a whole markdown file (rule files such as learned-rules.md or the ADR log are " +
      "80-170 KB) to read ONE section: the heading through the line before the next heading of the same or " +
      "higher level. HEADING is the heading text (case-insensitive, backticks ignored) or an id that appears " +
      "in a heading: `LRN-0073`, `ADR-0150`, `W-084`, `§4`. Several matches are listed, not dumped. Pass " +
      "`--list` as the heading to get the headings only (with line ranges). Several sections in one call: " +
      "separate the headings with ` | ` (`LRN-0073 | LRN-0081`). HEADING `@N` or `@N-M` addresses by line.",
    params: [
      { name: "path", type: "string", description: "a .md file" },
      { name: "heading", type: "string", description: "heading text or id, e.g. `LRN-0073`; several as `a | b`; or `--list` for the headings" },
    ],
    execute: ({ path, heading }, ctx) => {
      const file = abs(path, ctx)
      return run(String(heading).trim() === "--list" ? ["section", file, "--list"] : ["section", file, heading], ctx.directory)
    },
  },
  {
    name: "ref_section",
    description:
      "Use instead of Read on the pipeline's own documents (phase files, formats, payload skeletons, runner, the " +
      "commands): read ONE section of a plugin reference by its short name, with no path. NAME is `phase-4`, " +
      "`phase-6`, `formats/dossier`, `formats/README`, `payloads/implementer`, `runner`, `owner-questions`, " +
      "`fix-deferred`, …; HEADING is the section's heading text (case-insensitive; part of it is enough when it " +
      "is unique), or `--list` for the document's headings with line ranges, the cheap first call. Several " +
      "sections: `a | b`. An unknown NAME lists the documents that exist.",
    params: [
      { name: "name", type: "string", description: "the document's short name, e.g. `phase-4` or `formats/dossier`" },
      { name: "heading", type: "string", description: "heading text, several as `a | b`, or `--list`" },
    ],
    execute: ({ name, heading }, ctx) => {
      const r = resolveRef(String(name))
      if (!r.file) {
        const all = pluginDocs().map((d) => d.replace(/^references\//, "").replace(/\.md$/, ""))
        return r.candidates.length > 1
          ? `ref_section: "${name}" is ambiguous: ${r.candidates.join(", ")}`
          : `ref_section: no plugin document "${name}". Documents: ${all.join(", ")}`
      }
      return run(String(heading).trim() === "--list" ? ["section", r.file, "--list"] : ["section", r.file, heading], ctx.directory)
    },
  },
  {
    name: "arch_find",
    description:
      "Use instead of reading a target repo's docs/architecture/*.md or *.json whole: finds the diagram elements " +
      "that bear on a symbol (`TrackStore`), a label substring or a repo path (`crates/harness/src/track.rs`) and " +
      "returns compact text per match: `diagram · element id · kind · label`, its source anchors (path:line), " +
      "stereotype, up to 12 members and its one-hop neighbours (edge label and the other end). Learn the shape " +
      "(containers, classes, call order) before reading code. Matches label, id, members and evidence paths; at " +
      "most 40 matches, with the count dropped. `diagram` restricts to one file stem (`seq-boot`, " +
      "`c4-classes-ports`; a multi-block diagram's blocks `x.1`, `x.2` come with `x`). An empty `query` with a " +
      "`diagram` returns that diagram's outline (title, lanes or groups, node labels); with neither, the list of diagrams.",
    params: [
      { name: "query", type: "string", description: "symbol, label substring or repo-relative source path; empty with `diagram` for the outline" },
      { name: "diagram", type: "string", optional: true, description: "restrict to one diagram file stem, e.g. `seq-conversation-compaction`" },
      { name: "repo_root", type: "string", optional: true, description: "the target repo (the directory holding docs/architecture); default the working directory" },
    ],
    execute: ({ query, diagram, repo_root }, ctx) => archFind(String(query ?? ""), diagram, repo_root ? abs(repo_root, ctx) : ctx.directory),
  },
  {
    name: "code_replace",
    description:
      "Use instead of an edit that needs the old text pasted or the whole file read: replace ONE Rust, Python, C#, TypeScript or JavaScript " +
      "item, found by symbol, with `content`. By default the span runs from the item's first attribute (or " +
      "signature) through its end and the doc comment above it is kept; with_docs=true replaces the doc " +
      "comment too. Content without leading indentation is indented like the item. Refuses an ambiguous or " +
      "missing symbol and a result that no longer parses; the file is then untouched. Returns " +
      "`replaced path:start-end (N lines -> M lines)`.",
    params: [
      { name: "path", type: "string", description: "a .rs, .py, .cs or TypeScript/JavaScript file" },
      { name: "symbol", type: "string", description: "qualified or bare item name" },
      { name: "content", type: "string", description: "the new text of the item" },
      { name: "with_docs", type: "boolean", optional: true, description: "also replace the doc comment; default false" },
    ],
    execute: ({ path, symbol, content, with_docs }, ctx) => oneWriterPerFile(abs(path, ctx), async () => {
      const dir = mkdtempSync(join(tmpdir(), "code-nav-"))
      try {
        const file = join(dir, "content.txt")
        writeFileSync(file, content)
        const args = ["replace", abs(path, ctx), symbol, "--from-file", file]
        if (with_docs) args.push("--with-docs")
        return await run(args, ctx.directory, undefined, false)
      } finally {
        rmSync(dir, { recursive: true, force: true })
      }
    }),
  },
  {
    name: CHECKPOINT,
    description:
      "Close a /work-on phase or a stage inside one. Call it at a phase boundary, or when a stage inside a phase " +
      "is done — a wave returned, a test or review round ruled, an investigation answered — and only after that " +
      "outcome is written to the dossier's ## Build log. Otherwise never in the middle of a stage you are still " +
      "working from. The summary is what you will know about all earlier work: the dossier path and worktree, what just " +
      "finished and what comes next, commits and SHAs, rulings, findings and open items, and anything later steps " +
      `must not rediscover. At most ${MAX_SUMMARY_CHARS} characters; detail belongs in the build log. End it with ` +
      "a `NEXT:` line — the exact next action with the paths, branches and IDs it needs — which a restore starts " +
      "from. Also call it, mid-stage, when you are told the context is near compaction: name the stage you are " +
      "in (\"Phase 4 — wave 2, before compaction\").",
    hostNote: {
      claude:
        "It records the checkpoint and does not cut: Claude Code compacts on its own, and after each compaction the " +
        "original task and the summaries of every checkpoint are restored into your context. With `dossier` it also " +
        "appends your `log` lines to ## Build log and posts your `note` to the owner, in this same call: put the " +
        "stage's judgement lines and its owner note here instead of spending a turn on each.",
    },
    params: [
      {
        name: "phase",
        type: "string",
        description: 'what just finished, starting "Phase <N>": "Phase 3 — Mechanical check", or a stage: "Phase 6 — round 2", "Phase 4 — wave 1"',
      },
      { name: "summary", type: "string", description: "the hand-off to the rest of the run, self-contained" },
      {
        name: "dossier",
        type: "string",
        optional: true,
        hosts: ["claude"],
        description: "path of the live dossier (needed with `log` or `note`); the tool appends and posts for it, so you do not spend a turn on either",
      },
      {
        name: "log",
        type: "array",
        optional: true,
        hosts: ["claude"],
        description:
          "build-log lines (kind prefix included, no leading dash) to append to the dossier's ## Build log in this call: the stage's rulings and judgement lines. Skips a line already there.",
      },
      {
        name: "note",
        type: "string|boolean",
        optional: true,
        hosts: ["claude"],
        description: "the owner note for this boundary: the text, or true to post the summary itself. Omit for none. Goes where `ask_owner.py note` goes.",
      },
    ],
  },
]

export const toolByName = (name: string) => TOOLS.find((t) => t.name === name)

// ---- the repository profile's choice of navigation tools ------------------------------
//
// nav.structural: the tools that need no doc comments (code_outline, code_find, code_callers, code_search,
// code_grep, code_replace, and code_item in full, signature, members and api mode). nav.contract: code_item in contract and doc mode,
// `everywhere`, `surface` (only symbols on the contract surface of the dossier being built; code_nav.py checks) or
// `off`. The defaults (true, everywhere) give the full list unchanged.

export type NavSwitches = { structural: boolean; contract: "everywhere" | "surface" | "off" }
export const STRUCTURAL_TOOLS = new Set(["code_outline", "code_find", "code_callers", "code_search", "code_grep", "code_replace"])
export const CONTRACT_MODES = ["contract", "doc"]

const SURFACE_NOTE =
  " In this repository code is not documented: `contract` and `doc` answer only for the symbols on the contract surface of the " +
  "dossier being built (the members the dossier's ## Contract names, while they carry their doc comments); elsewhere they refuse " +
  "and you read the code with `full`, `signature` or `api`."

/** The tool list a repository with these switches offers. */
export function navTools(nav: NavSwitches | undefined): ToolDef[] {
  if (!nav || (nav.structural && nav.contract === "everywhere")) return TOOLS
  const out: ToolDef[] = []
  for (const def of TOOLS) {
    if (STRUCTURAL_TOOLS.has(def.name) && !nav.structural) continue
    if (def.name !== "code_item") {
      out.push(def)
      continue
    }
    const modes = ["full", "contract", "members", "doc", "signature", "api"].filter((m) =>
      CONTRACT_MODES.includes(m) ? nav.contract !== "off" : nav.structural,
    )
    if (modes.length === 0) continue
    out.push({
      ...def,
      description: def.description + (nav.contract === "surface" ? SURFACE_NOTE : "") + (modes.length < 6 ? ` Modes in this repository: ${modes.join(", ")}.` : ""),
      params: def.params.map((p) => (p.name === "mode" ? { ...p, enum: modes, description: `default ${modes.includes("full") ? "full" : modes[0]}` } : p)),
      execute: (args, ctx) => def.execute!({ ...args, mode: args.mode ?? (modes.includes("full") ? "full" : modes[0]) }, ctx),
    })
  }
  return out
}

// The description a host shows the model: the shared text plus that host's sentence.
export function describeTool(def: ToolDef, host: Host): string {
  const note = def.hostNote?.[host]
  if (!note) return def.description
  // The note follows the first sentence: it says what the call does on this host.
  const cut = def.description.indexOf(". ")
  return cut === -1 ? `${def.description} ${note}` : `${def.description.slice(0, cut + 1)} ${note} ${def.description.slice(cut + 2)}`
}

// JSON Schema (draft 2020-12 subset) of a tool's parameters, for MCP.
export function inputSchema(def: ToolDef, host: Host = "claude"): Record<string, unknown> {
  const properties: Record<string, unknown> = {}
  for (const p of def.params) {
    if (p.hosts && !p.hosts.includes(host)) continue
    properties[p.name] = {
      type: p.type === "string|boolean" ? ["string", "boolean"] : p.type,
      description: p.description,
      ...(p.type === "array" ? { items: { type: "string" } } : {}),
      ...(p.enum ? { enum: p.enum } : {}),
    }
  }
  return {
    type: "object",
    properties,
    required: def.params.filter((p) => !p.optional && (!p.hosts || p.hosts.includes(host))).map((p) => p.name),
    additionalProperties: false,
  }
}
