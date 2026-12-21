// Run: bun --no-install shared/test/shared.test.ts
// The shared modules on their own: config, read guard, checkpoint texts, tool definitions
// and the blind read boundary.
import { spawnSync } from "node:child_process"
import { mkdirSync, mkdtempSync, readFileSync, utimesSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { DEFAULTS, configLoader, protectRegexes } from "../config"
import { MAX_SUMMARY_CHARS, nextLine, nudgeEvery, phaseNumber, reminderText, summaryText, validateCheckpoint } from "../checkpoint"
import { BLIND_READ_DIRS, BLIND_READ_FILES, blindRead } from "../blind-read"
import { DEFAULT_NAV, lookupParts, navRewrite, navRewriteOn, readGuard, readWindowReason, servedByEngine, windowReason, type NavPolicy } from "../read-guard"
import { chainStep, isLookupBash, isLookupCall, responsesOf } from "../lookup-chain"
import { navTools } from "../tools"
import { TOOLS, describeTool, inputSchema } from "../tools"

const fails: string[] = []
const check = (name: string, ok: boolean) => ok || fails.push(name)
const tmp = mkdtempSync(join(tmpdir(), "shared-"))
const repo = join(import.meta.dir, "..", "..")

// ---- config ------------------------------------------------------------------------
const yaml = join(tmp, "c.yaml")
writeFileSync(yaml, "max_read_bytes: 100\nguard_agents: [a, b]\nprotect_paths: ['x\\.md', '(']\n")
const load = configLoader(yaml)
const cfg = load()
check("config: values read", cfg.max_read_bytes === 100 && cfg.guard_agents.join() === "a,b")
check("config: missing key defaults", cfg.trigger_tokens === DEFAULTS.trigger_tokens)
check("config: bad regex skipped", protectRegexes(cfg).length === 1 && protectRegexes(cfg)[0].test("x.md"))
writeFileSync(yaml, "max_read_bytes: [broken")
utimesSync(yaml, new Date(), new Date(Date.now() + 5000))
check("config: broken edit keeps last good", load().max_read_bytes === 100)
writeFileSync(yaml, "max_read_bytes: 7\n")
utimesSync(yaml, new Date(), new Date(Date.now() + 10000))
check("config: mtime change re-read", load().max_read_bytes === 7)
check("config: missing file gives defaults", configLoader(join(tmp, "none.yaml"))().max_read_bytes === DEFAULTS.max_read_bytes)
check("config: the shipped yaml parses to the defaults' shape", configLoader(join(repo, "shared", "context-guard.yaml"))().max_read_bytes === 20000)

// ---- read guard --------------------------------------------------------------------
const small = join(tmp, "small.rs")
const big = join(tmp, "big.rs")
writeFileSync(small, "fn a() {}\n")
writeFileSync(big, "fn a() {}\n".repeat(3000))
const g = (call: any, cwd = tmp) => readGuard(call, cwd, DEFAULTS, "/pipe")
check("guard: dossier read", g({ kind: "read", path: "/r/.discovery/dossiers/x.md" })?.includes("python3 /pipe/scripts/dossier_edit.py section") === true)
check("guard: dossier with limit", g({ kind: "read", path: "/r/.discovery/dossiers/x.md", limit: 5 }) === undefined)
check("guard: big file", g({ kind: "read", path: big })?.includes("code_outline") === true)
check("guard: relative path via cwd", g({ kind: "read", path: "big.rs" }) !== undefined)
check("guard: small file", g({ kind: "read", path: small }) === undefined)
// The reviewer is a guarded agent, but reads its staged inputs and non-source files whole.
const rg = (path: string, agent: string | undefined = "reviewer") => readGuard({ kind: "read", path }, tmp, DEFAULTS, "/pipe", agent)
const bigText = (name: string, ext: string, dir = tmp) => {
  mkdirSync(dir, { recursive: true })
  const f = join(dir, name + ext)
  writeFileSync(f, "line of text\n".repeat(3000))
  return f
}
const stage = join(tmp, "work", ".agent-staging", "reviewer")
check("guard agents: work-on, stub and reviewer by default", DEFAULTS.guard_agents.join() === "work-on,stub,reviewer")
check("guard agents: the shipped yaml says the same", configLoader(join(repo, "shared", "context-guard.yaml"))().guard_agents.join() === DEFAULTS.guard_agents.join())
check("reviewer: a big payload under .agent-staging read whole", rg(bigText("payload", ".md", stage)) === undefined)
check("reviewer: lens, diff, context map and dossier copy under .agent-staging", [".md", ".diff", ".json", ".txt"].every((e) => rg(bigText("f", e, stage)) === undefined))
check("reviewer: a source file under .agent-staging read whole", rg(bigText("copy", ".rs", stage)) === undefined)
check("reviewer: a big markdown doc outside staging read whole", rg(bigText("doc", ".md")) === undefined)
check("reviewer: a relative staging path resolves against the cwd", readGuard({ kind: "read", path: "work/.agent-staging/reviewer/payload.md" }, tmp, DEFAULTS, "/pipe", "reviewer") === undefined)
check("reviewer: a big source file outside staging still refused", rg(big)?.includes("code_outline") === true)
check("reviewer: a read with a window is allowed as ever", readGuard({ kind: "read", path: big, limit: 50 }, tmp, DEFAULTS, "/pipe", "reviewer") === undefined)
check("reviewer: a staging-looking name outside a .agent-staging directory is not exempt", rg(bigText("x", ".rs", join(tmp, "not-agent-staging")))?.includes("code_outline") === true)
check("exemption is the reviewer's alone: work-on is refused the same markdown", rg(bigText("doc2", ".md"), "work-on")?.includes("doc_section") === true)
check("exemption is the reviewer's alone: no agent known, the staging read is refused", rg(bigText("p2", ".md", stage), "")?.includes("doc_section") === true)
check("guard: protected phase file", g({ kind: "read", path: "/r/references/work-on/phase-2.md" }) === undefined)
check("guard: cargo via limactl", g({ kind: "bash", command: "limactl shell vm -- cargo test" })?.includes("/pipe/scripts/run_tests.py") === true)
check("guard: limactl in an argument", g({ kind: "bash", command: 'x.py --f "limactl shell vm cargo test"' }) === undefined)
check("guard: cargo in a heredoc, limactl elsewhere", g({ kind: "bash", command: "cat > r.sh <<'EOF'\nexec cargo test -p x\nEOF\nlimactl shell vm -- ls /w" }) === undefined)
check("guard: cargo after limactl on its own line", g({ kind: "bash", command: "X=/w\nlimactl shell vm -- bash -lc 'cd /w && cargo nextest run'" }) !== undefined)
check("guard: cat big", g({ kind: "bash", command: `cat ${big}` }) !== undefined)
check("guard: cat piped into head is still a read window", g({ kind: "bash", command: `cat ${big} | head` })?.includes("code_item") === true)
// Bash reading windows on source and markdown point at the nav tools.
const nav = (command: string) => g({ kind: "bash", command })
check("nav: sed -n on source", nav("sed -n 10,40p /w/src/lib.rs")?.includes("code_item") === true)
check("nav: sed -n on C# source", nav("sed -n 10,40p /w/src/Lib.cs")?.includes("code_item") === true)
check("nav: sed -n on a dossier names dossier_edit section", nav("sed -n 1,9p /w/.discovery/dossiers/W-1-x.md")?.includes("dossier_edit.py section") === true)
check("nav: sed -n on other markdown names doc_section", nav("sed -n 1,9p /w/docs/rules.md")?.includes("doc_section") === true)
check("nav: a quoted ; inside a sed script does not split it", nav("cd /w && sed -n '10,20p;30p' a.rs | head -3")?.includes("sed -n on a.rs") === true)
check("nav: awk NR range", nav("awk 'NR>=10 && NR<=20' a.py") !== undefined)
check("nav: rtk-wrapped sed", nav("rtk sed -n 1,9p a.py") !== undefined)
check("nav: grep with a big context window", nav("grep -n -A 20 foo /w/src/lib.rs")?.includes("context window") === true)
check("nav: grep with a small context window", nav("grep -C3 foo /w/src/lib.rs") === undefined)
check("nav: plain grep for usages", nav("grep -rn 'fn foo' crates/ --include=*.rs") === undefined)
check("nav: a small file whole", nav(`cat ${small}`) === undefined)
check("nav: a heredoc write", nav("cat > /w/notes.md <<'EOF'\nhello\nEOF") === undefined)
check("nav: a redirect target is not read", nav(`echo x > ${big}`) === undefined)
check("nav: sed -i edits, it does not read", nav("sed -i '' s/a/b/ /w/src/lib.rs") === undefined)
check("nav: yaml and toml are not its business", nav("sed -n 5,9p /w/deploy/x.yaml") === undefined)
check("nav: protected phase files pass", nav("sed -n 1,5p /w/references/work-on/phase-4.md") === undefined)
check("nav: tail -f follows a log", nav("tail -f /w/run.md") === undefined)
check("nav: off when nav_redirect is false", readGuard({ kind: "bash", command: "sed -n 1,9p a.rs" }, tmp, { ...DEFAULTS, nav_redirect: false }, "/pipe") === undefined)

// ---- read guard under the profile's nav.enforce ----------------------------------------
const bigTs = join(tmp, "big.ts")
writeFileSync(bigTs, "export const a = 1\n".repeat(3000))
const bigMd = join(tmp, "big.md")
writeFileSync(bigMd, "# h\n\ntext\n".repeat(3000))
const asked: string[] = []
const pol = (p: Partial<NavPolicy>) => () => ({ ...DEFAULT_NAV, ...p, onSurface: (f: string) => (asked.push(f), p.onSurface ? p.onSurface(f) : true) })
const gp = (call: any, p?: () => NavPolicy) => readGuard(call, tmp, DEFAULTS, "/pipe", undefined, p)
check("enforce default: a TypeScript window is not redirected (languages auto)", gp({ kind: "bash", command: `sed -n 1,9p ${bigTs}` }) === undefined)
check("enforce default: the policy is never asked for a Rust window", gp({ kind: "bash", command: `sed -n 1,9p ${big}` })?.includes("code_item") === true)
check("enforce redirect + typescript: a TypeScript window is redirected", gp({ kind: "bash", command: `sed -n 1,9p ${bigTs}` }, pol({ typescript: true }))?.includes("code_item") === true)
check("enforce off: a source window passes", gp({ kind: "bash", command: `sed -n 1,9p ${big}` }, pol({ enforce: "off" })) === undefined)
check("enforce off: a whole big source read passes", gp({ kind: "read", path: big }, pol({ enforce: "off" })) === undefined)
check("enforce off: markdown keeps its refusal", gp({ kind: "bash", command: `sed -n 1,9p ${bigMd}` }, pol({ enforce: "off" }))?.includes("doc_section") === true)
check("enforce off: a big markdown read keeps its refusal", gp({ kind: "read", path: bigMd }, pol({ enforce: "off" }))?.includes("doc_section") === true)
check("enforce surface: a file off the surface passes", gp({ kind: "read", path: bigTs }, pol({ enforce: "surface", typescript: true, onSurface: () => false })) === undefined)
const onSurf = gp({ kind: "read", path: bigTs }, pol({ enforce: "surface", typescript: true, onSurface: () => true }))
check("enforce surface: a file on the surface goes to code_item mode contract", onSurf?.includes("contract surface") === true && onSurf?.includes("mode contract") === true)
check("enforce surface: a bash window on the surface too", gp({ kind: "bash", command: `head -50 ${bigTs}` }, pol({ enforce: "surface", typescript: true }))?.includes("mode contract") === true)
asked.length = 0
gp({ kind: "read", path: small }, pol({ enforce: "surface" }))
gp({ kind: "bash", command: "grep -rn foo src/" }, pol({ enforce: "surface" }))
check("enforce surface: the surface is asked only when a refusal would fire", asked.length === 0)
check("window: off the surface, a wide window passes", windowReason(bigTs, 500, 0, pol({ enforce: "surface", typescript: true, onSurface: () => false }), tmp) === undefined)
check("window: on the surface, a wide window names contract mode", windowReason(bigTs, 500, 0, pol({ enforce: "surface", typescript: true }), tmp)?.includes("mode contract") === true)
check("window: default policy, unchanged for Rust", windowReason(big, 500, 0)?.includes("code_outline") === true && windowReason(bigTs, 500, 0) === undefined)

{
  // The bar of a whole Read: nav_small_bytes for a file the guard enforces, max_read_bytes for any other.
  const mid = (name: string) => { const f = join(tmp, name); writeFileSync(f, "line of text\n".repeat(800)); return f } // ~10 KB
  check("whole read: a 10 KB source file is refused with code_outline", g({ kind: "read", path: mid("mid.rs") })?.includes("code_outline") === true)
  check("whole read: a 10 KB Markdown file is refused with doc_section --list", g({ kind: "read", path: mid("mid.md") })?.includes("doc_section with heading `--list`") === true)
  check("whole read: a 10 KB file the engine does not parse keeps max_read_bytes", g({ kind: "read", path: mid("mid.txt") }) === undefined && g({ kind: "read", path: mid("mid.go") }) === undefined)
  check("whole read: TypeScript is enforced only when the profile names it", g({ kind: "read", path: mid("mid.ts") }) === undefined && gp({ kind: "read", path: mid("mid.ts") }, pol({ typescript: true }))?.includes("code_outline") === true)
  check("whole read: a protected path and a dossier keep today's rules", g({ kind: "read", path: join(mid("mid-p.md"), "..", "references", "work-on", "phase-4.md") }) === undefined && g({ kind: "read", path: "/r/.discovery/dossiers/x.md" })?.includes("dossier_edit.py") === true)
  check("whole read: the reviewer keeps its whole reads of Markdown, not of source", rg(mid("mid2.md")) === undefined && rg(mid("mid2.rs"))?.includes("code_outline") === true)
  check("whole read: enforce off or off the surface lets a source file pass at nav_small_bytes", gp({ kind: "read", path: mid("mid3.rs") }, pol({ enforce: "off" })) === undefined && gp({ kind: "read", path: mid("mid3.rs") }, pol({ enforce: "surface", onSurface: () => false })) === undefined)
}
// ---- a pure lookup is served through the navigation engine ------------------------------
{
  const E = "python3 '/pipe/scripts/code_nav.py'"
  const sub = join(tmp, "sub")
  mkdirSync(sub, { recursive: true })
  const subRs = join(sub, "lib.rs")
  writeFileSync(subRs, "fn a() {}\n".repeat(900))
  const bigTxt = join(tmp, "big.txt")
  writeFileSync(bigTxt, "text line\n".repeat(4000))
  const pol2 = (p: Partial<NavPolicy> = {}) => () => ({ ...DEFAULT_NAV, ...p })
  const rw = (command: string, p: Partial<NavPolicy> = {}, cfg = DEFAULTS, refuseRest = true) => navRewrite(command, tmp, cfg, "/pipe", pol2(p), refuseRest)
  const serves = (command: string, want: string, p: Partial<NavPolicy> = {}) => rw(command, p) === want
  const left = (command: string, p: Partial<NavPolicy> = {}, cfg = DEFAULTS) => rw(command, p, cfg) === undefined

  // every served call is one group: the engine, then the original as the fallback
  const grp = (call: string, original: string, hint = "") => `{ ${call} 2>/dev/null${hint} || ${original}; }`
  const HINT = (tool: string) => ` && echo 'The outline replaced a whole-file read: read one part with sed -n A,Bp FILE, or with ${tool}.'`
  // sed, head, tail: the engine's `lines`, the original as the fallback
  check("serve: sed -n A,Bp", serves(`sed -n '5,9p' ${big}`, grp(`${E} lines '${big}' '5-9'`, `sed -n '5,9p' ${big}`)))
  check("serve: sed -n Np is one line", serves(`sed -n 5p ${bigMd}`, grp(`${E} lines '${bigMd}' '5-5'`, `sed -n 5p ${bigMd}`)))
  check("serve: sed -n several ranges, A,+N and a closing q", rw(`sed -n '5,9p;20,+4p;31p;40q' ${big}`)?.includes(`lines '${big}' '5-9' '20-24' '31-31' 2>/dev/null ||`) === true)
  check("serve: head without a count is ten lines", rw(`head ${big}`)?.includes(`lines '${big}' '1-10'`) === true)
  check("serve: head -n N, -nN and -N", [`head -n 50 ${big}`, `head -n50 ${big}`, `head -50 ${big}`].every((c) => rw(c)?.includes(`'1-50' 2>/dev/null ||`) === true))
  check("serve: tail -n N is the last N lines", rw(`tail -n 20 ${big}`)?.includes(`lines '${big}' '-20'`) === true && rw(`tail -20 ${big}`)?.includes(`'-20'`) === true)
  check("serve: a window of 200 lines is served, 201 keeps the guard's outcome", rw(`sed -n 1,200p ${big}`) !== undefined && left(`sed -n 1,201p ${big}`) && left(`head -n 400 ${big}`) && left(`tail -n 201 ${big}`))
  // a stderr redirect closing a simple command is part of a pure lookup: dropped for a served reader, kept for a grep
  check("serve: a reader's 2>/dev/null and 2>&1 are dropped, the served form has its own", serves(`sed -n '5,9p' ${big} 2>/dev/null`, grp(`${E} lines '${big}' '5-9'`, `sed -n '5,9p' ${big} 2>/dev/null`)) && serves(`head -3 ${big} 2>&1; echo x`, `${grp(`${E} lines '${big}' '1-3'`, `head -3 ${big} 2>&1`)}; echo x`))
  check("serve: a cat with 2>&1 and a chain", rw(`cat ${big} 2>&1 && echo done`)?.endsWith(`|| cat ${big} 2>&1; } && echo done`) === true)
  check("serve: a grep keeps its redirect inside the fallback", serves(`grep -n foo ${big} 2>/dev/null || echo none`, `${grp(`${E} grep -- '-n' 'foo' '${big}'`, `grep -n foo ${big} 2>/dev/null`)} || echo none`))
  check("serve: a redirect on an echo or a small reader passes through untouched", rw(`echo a 2>&1; sed -n 1,5p ${big}`)?.startsWith("echo a 2>&1; ") === true && left(`head -3 ${small} 2>/dev/null`))
  check("serve: a served reader with a redirect is recognised after the call", servedByEngine(rw(`sed -n 1,9p ${big} 2>/dev/null`) ?? "") && servedByEngine(rw(`grep -n a ${big} 2>&1`) ?? ""))
  // cat, less, bat: the outline and one line, the original as the fallback
  check("serve: cat is the outline and a hint", rw(`cat ${big}`) === grp(`${E} outline '${big}'`, `cat ${big}`, HINT("code_item")) && rw(`cat ${bigMd}`) === grp(`${E} outline '${bigMd}'`, `cat ${bigMd}`, HINT("doc_section")))
  check("serve: less and bat too", rw(`less ${bigMd}`)?.includes(`outline '${bigMd}'`) === true && rw(`bat ${bigMd}`)?.includes(`outline '${bigMd}'`) === true)
  // cd, relative paths and chains
  check("serve: a cd is tracked for a relative path and kept in place", serves(`cd ${sub} && sed -n 1,5p lib.rs`, `cd ${sub} && ${grp(`${E} lines 'lib.rs' '1-5'`, "sed -n 1,5p lib.rs")}`))
  check("serve: cd .. then a relative file", rw(`cd ${sub}; cd ..; head -3 big.rs`)?.includes(`lines 'big.rs' '1-3'`) === true)
  const chain = rw(`sed -n 1,5p ${big} && head -3 ${bigMd}\necho done; cat ${small} || echo no`)
  check("serve: several readers in a chain, a small cat and the echoes untouched", chain === `${grp(`${E} lines '${big}' '1-5'`, `sed -n 1,5p ${big}`)} && ${grp(`${E} lines '${bigMd}' '1-3'`, `head -3 ${bigMd}`)}\necho done; cat ${small} || echo no`)
  check("serve: a sed window of a small enforced file is served (the guard refuses it today)", rw(`sed -n 1,5p ${small}`)?.includes("lines") === true)
  check("serve: a cat, head or tail of a small file passes as written", left(`cat ${small}`) && left(`head -3 ${small}`) && left(`tail -3 ${small}`))
  // grep: content output on an enforced file above nav_small_bytes or on a directory
  check("serve: a content grep on a big file", serves(`grep -n foo ${big}`, grp(`${E} grep -- '-n' 'foo' '${big}'`, `grep -n foo ${big}`)))
  check("serve: a context window is served too (the engine clips it to the item)", serves(`grep -n -A 20 foo ${big}`, grp(`${E} grep -- '-n' '-A' '20' 'foo' '${big}'`, `grep -n -A 20 foo ${big}`)))
  check("serve: a grep over a directory", serves(`grep -rn 'fn foo' ${sub} --include='*.rs'`, grp(`${E} grep -- '-rn' 'fn foo' '${sub}' '--include=*.rs'`, `grep -rn 'fn foo' ${sub} --include='*.rs'`)))
  check("serve: egrep and fgrep name their program", serves(`egrep -n 'a|b' ${big}`, grp(`${E} grep --program egrep -- '-n' 'a|b' '${big}'`, `egrep -n 'a|b' ${big}`)) && rw(`fgrep -n a ${big}`)?.includes("grep --program fgrep -- ") === true)
  check("serve: -e gives the pattern, so every positional is a file", rw(`grep -e foo -n ${big}`) !== undefined && left(`grep -e foo ${small}`))
  check("serve: a quote in an argument is escaped", rw(`grep -n "it's" ${big}`)?.includes(`'it'\\''s'`) === true)
  for (const flag of ["-l", "-L", "-c", "-q", "-o", "-rl", "-nc", "--count", "--files-with-matches", "--only-matching", "--quiet"])
    check(`serve: an output-shape flag keeps the call as written: ${flag}`, left(`grep ${flag} foo ${big}`))
  check("serve: a grep of a small file, of a file the engine does not parse, or of stdin passes as written", left(`grep -n foo ${small}`) && left(`grep -n foo ${bigTxt}`) && left("grep -n foo"))
  // what is not a pure lookup is never changed
  const never: [string, string][] = [
    ["a pipe", `sed -n 1,9p ${big} | cat`], ["a redirect", `sed -n 1,9p ${big} > out.txt`], ["stdout discarded", `sed -n 1,9p ${big} >/dev/null`], ["stderr into a file", `sed -n 1,9p ${big} 2>err.txt`], ["stdout and stderr redirected together", `sed -n 1,9p ${big} 2>&1 >out.txt`], ["a stderr redirect before an argument", `sed -n 1,9p 2>/dev/null ${big}`],
    ["a variable", `sed -n 1,9p $F`], ["a variable beside a literal", `sed -n 1,9p ${big}; echo $OTHER`], ["a command substitution", `sed -n 1,9p $(ls ${big})`], ["a backtick", `sed -n 1,9p \`ls\``],
    ["an unquoted glob", `sed -n 1,9p ${tmp}/*.rs`], ["a quoted glob is a file name", `sed -n 1,9p '${tmp}/*.rs'`], ["a here-document", `cat <<EOF\nfn\nEOF`], ["a subshell", `(sed -n 1,9p ${big})`],
    ["a group", `{ sed -n 1,9p ${big}; }`], ["a background job", `sed -n 1,9p ${big} &`], ["a loop", `for f in a; do sed -n 1,9p ${big}; done`], ["a condition", `test -f ${big} && sed -n 1,9p ${big}`],
    ["awk", `awk 'NR>=1 && NR<=9' ${big}`], ["a sed pattern range", `sed -n '/a/,/b/p' ${big}`], ["an in-place sed", `sed -i s/a/b/ ${big}`], ["a sed -e script", `sed -n -e 1,9p ${big}`], ["sed to the end", `sed -n '5,$p' ${big}`],
    ["tail -f", `tail -f ${big}`], ["tail from a line", `tail -n +20 ${big}`], ["head -c", `head -c 900 ${big}`], ["head all but the last", `head -n -5 ${big}`], ["cat -n", `cat -n ${big}`], ["cat of two files", `cat ${big} ${bigMd}`],
    ["cat of stdin", "cat"], ["a wrapper", `rtk sed -n 1,9p ${big}`], ["an environment assignment", `X=1 sed -n 1,9p ${big}`], ["another command", `ls ${big}`], ["cd with no directory", `cd; sed -n 1,9p ${big}`],
    ["cd to the previous directory", `cd -; sed -n 1,9p ${big}`], ["cd to home", `cd ~; sed -n 1,9p big.rs`], ["a comment", `sed -n 1,9p ${big} # why`], ["a negation", `! sed -n 1,9p ${big}`], ["an unclosed quote", `sed -n '1,9p ${big}`],
    ["a verdict script beside a lookup", `python3 scripts/run_tests.py --log x.log -- cargo test; sed -n 1,9p ${big}`], ["a gate script after a lookup", `sed -n 1,9p ${big} && python3 scripts/run_gates.py g.txt`],
    ["a dossier", `sed -n 1,9p ${tmp}/.discovery/dossiers/W-1.md`], ["a protected phase file", `sed -n 1,9p ${tmp}/references/work-on/phase-4.md`], ["a missing file", `sed -n 1,9p ${tmp}/nowhere.rs`],
    ["a file the engine does not parse", `sed -n 1,9p ${bigTxt}`], ["a TypeScript file under the default languages", `sed -n 1,9p ${bigTs}`],
  ]
  for (const [why, command] of never) check(`serve: ${why} is left to the guard: ${command.replace(tmp, "").replace(/\n/g, "\\n").slice(0, 50)}`, left(command))
  const dir = join(tmp, "references", "work-on")
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, "phase-4.md"), "# phase\n".repeat(900))
  check("serve: a protected phase file stays unserved even when it exists", left(`sed -n 1,9p ${join(dir, "phase-4.md")}`))
  const dossierDir = join(tmp, ".discovery", "dossiers")
  mkdirSync(dossierDir, { recursive: true })
  writeFileSync(join(dossierDir, "W-1.md"), "# d\n".repeat(900))
  check("serve: a dossier stays with dossier_edit.py section, even when it exists", left(`sed -n 1,9p ${join(dossierDir, "W-1.md")}`) && left(`cat .discovery/dossiers/W-1.md`))
  // pipelines: the first stage is served, the later stages stay byte for byte
  const group = (call: string, original: string) => `{ ${call} 2>/dev/null || ${original}; }`
  check("pipe: sed -n window into cut -c", serves(`sed -n '10,40p' ${bigMd} | cut -c1-200`, `${group(`${E} lines '${bigMd}' '10-40'`, `sed -n '10,40p' ${bigMd}`)} | cut -c1-200`))
  check("pipe: grep into head", serves(`grep -n pat ${big} | head -20`, `${group(`${E} grep -- '-n' 'pat' '${big}'`, `grep -n pat ${big}`)} | head -20`))
  check("pipe: grep into cut -c and head", serves(`grep -n pat ${big} | cut -c1-80 | head -5`, `${group(`${E} grep -- '-n' 'pat' '${big}'`, `grep -n pat ${big}`)} | cut -c1-80 | head -5`))
  check("pipe: the stderr redirect of the first stage moves into the fallback, a later one stays", serves(`head -3 ${big} 2>&1 | tail -1 2>/dev/null`, `${group(`${E} lines '${big}' '1-3'`, `head -3 ${big} 2>&1`)} | tail -1 2>/dev/null`))
  check("pipe: a reader may feed head, tail, cut -c and a pure grep filter", [`| head -n 5`, `| tail -3`, `| cut -c 1-20`, `| cut -c1-20,40-`, `| grep -v fn`, `| grep -n -i 'a|b' | head -2`].every((f) => rw(`sed -n 1,9p ${big} ${f}`)?.endsWith(` ${f}`) === true))
  check("pipe: a whole-file reader feeds a filter after its outline", rw(`cat ${bigMd} | cut -c1-80`) === `${group(`${E} outline '${bigMd}'`, `cat ${bigMd}`)} | cut -c1-80`)
  check("pipe: a grep first stage over a directory", rw(`grep -rn foo ${sub} | head -9`)?.startsWith(`{ ${E} grep -- '-rn' 'foo' '${sub}' 2>/dev/null || grep -rn foo ${sub}; } | head -9`) === true)
  check("pipe: a grep filter after a grep is not safe, it could detach rows from their file", left(`grep -rn pat ${sub} | grep -v test | head`) && left(`grep -n pat ${big} | grep -v test`))
  for (const later of ["wc -l", "sort", "uniq -c", "awk '{print $1}'", "cut -d: -f1", "cut -f2", "cut -c1-5 -d:", "sed -n 1p", "tr a b", "python3 x.py", "jq .", "xargs echo", "tee out.txt", "cat", "head -n x", "head file.txt", "grep -c fn", "grep -l fn", "grep -q fn", "grep -rn fn", "grep -R fn", "grep fn other.rs", "> out.txt", "2>err.txt"])
    check(`pipe: an unsafe later stage gives no rewrite: ${later}`, left(`sed -n 1,9p ${big} | ${later}`))
  check("pipe: sed window into wc -l is refused as today", left(`sed -n '1,30p' ${big} | wc -l`) && readGuard({ kind: "bash", command: `sed -n '1,30p' ${big} | wc -l` }, tmp, DEFAULTS, "/pipe", undefined, pol2()) !== undefined)
  check("pipe: a pipe with no stage on a side is no pipeline", left(`sed -n 1,9p ${big} |`) && left(`| head -3; sed -n 1,9p ${big}`) && left(`sed -n 1,9p ${big} | ; echo`))
  check("pipe: a quoted | in a grep pattern is no pipe", lookupParts(`grep 'a|b' ${big}`, true)?.length === 1 && lookupParts(`grep "a|b" ${big} | head`, true)?.map((p) => p.piped).join() === "false,true" && lookupParts(`grep 'a|b' ${big}`) !== undefined && serves(`grep -n 'a|b' ${big}`, grp(`${E} grep -- '-n' 'a|b' '${big}'`, `grep -n 'a|b' ${big}`)))
  check("pipe: lookupParts refuses a pipe unless asked", lookupParts(`grep a ${big} | head`) === undefined)
  check("pipe: a small or unenforced first stage and an unsafe-free tail pass as written", left(`head -3 ${small} | cut -c1-9`) && left(`grep -n foo ${small} | head -3`) && left(`ls | head -3`))
  // rule 2: a useless cat is the one stage
  check("cat: cat F | head -N is lines 1-N, no later head", serves(`cat ${big} | head -50`, grp(`${E} lines '${big}' '1-50'`, `cat ${big} | head -50`)))
  check("cat: cat F | tail -N and cat F | sed -n window", serves(`cat ${big} | tail -n 20`, grp(`${E} lines '${big}' '-20'`, `cat ${big} | tail -n 20`)) && serves(`cat ${bigMd} | sed -n '5,9p'`, grp(`${E} lines '${bigMd}' '5-9'`, `cat ${bigMd} | sed -n '5,9p'`)))
  check("cat: cat F | grep ARGS is a grep of F", serves(`cat ${big} | grep -n foo`, grp(`${E} grep -- '-n' 'foo' '${big}'`, `cat ${big} | grep -n foo`)) && serves(`cat ${big} | egrep -n 'a|b'`, grp(`${E} grep --program egrep -- '-n' 'a|b' '${big}'`, `cat ${big} | egrep -n 'a|b'`)))
  check("cat: the merged stage keeps the later filters", serves(`cat ${big} | head -50 | cut -c1-80`, `${group(`${E} lines '${big}' '1-50'`, `cat ${big} | head -50`)} | cut -c1-80`))
  check("cat: a cat with a flag, two files, a second stage with a file or an unmerged filter is not merged", left(`cat -n ${big} | head -5`) && left(`cat ${big} ${bigMd} | head -5`) && left(`cat ${big} | head -5 ${small}`) && left(`cat ${big} | grep fn ${small}`) && left(`cat ${big} | grep -c fn`) && left(`cat ${small} | head -5`))
  // rule 3: inert segments
  check("segments: a git segment is untouched, the reader is served", serves(`cd ${sub} && git log --oneline | head -5; sed -n '1,30p' ${bigMd}`, `cd ${sub} && git log --oneline | head -5; ${grp(`${E} lines '${bigMd}' '1-30'`, `sed -n '1,30p' ${bigMd}`)}`))
  check("segments: ls, wc, pwd, true, echo, printf and the git subcommands are inert", ["ls -la | grep a", "wc -l x.txt", "pwd", "true", "echo hi | cut -c1-1", "printf 'a\\n'", ...["log", "show", "diff", "status", "branch", "rev-parse", "ls-files", "merge-base"].map((g) => `git ${g} 2>/dev/null | head -3`)].every((c) => rw(`${c}; head -3 ${big}`)?.startsWith(`${c}; { ${E} lines`) === true))
  check("segments: a git subcommand outside the list, git itself, find and a loop stop the rewrite", ["git push", "git -C x log", "git", "find . -name a", "gh pr view", "awk 1 x", "FOO=1", "for f in a; do ls; done", "cut -c1-3 x"].every((c) => left(`${c}; head -3 ${big}`)))
  // the nav rewrite and the verdict rewrite of scripts/hooks/bash_guard.py must never both fire on one command:
  // any program that is not inert or a reader (pnpm, python3, bun, node ...) in any segment, piped or not, means no rewrite
  check("segments: a segment with pnpm test (or python3, bun, node) is not rewritten", ["pnpm test", "pnpm test | head -5", "bun test x", "node a.js", "python3 a.py | head -3", "pnpm test 2>&1 | tail -20"].every((c) => left(`${c}; sed -n 1,9p ${big}`) && left(`sed -n 1,9p ${big} && ${c}`)))
  check("segments: an inert segment may not carry another filter", left(`ls | wc -l; sed -n 1,9p ${big}`) && left(`git log | sort; sed -n 1,9p ${big}`))
  check("segments: the guard still refuses what is left", left(`sed -n 1,9p ${big} | head -3; grep -A 20 foo ${small}`) && rw(`sed -n 1,9p ${big} | head -3; grep -A 20 foo ${small}`, {}, DEFAULTS, false) !== undefined)
  // shell syntax of the result
  const results = [`sed -n '10,40p' ${bigMd} | cut -c1-200`, `grep -n pat ${big} | head -20`, `cat ${big} | head -50`, `cat ${big} | head -50 | cut -c1-80`, `cat ${bigMd} | cut -c1-80`, `cd ${sub} && git log --oneline | head -5; sed -n '1,30p' ${bigMd}`, `head -3 ${big} 2>&1 | tail -1`, `sed -n 1,9p ${big} | grep -v x | head -2`].map((c) => rw(c) ?? "")
  const quoted = rw(`grep -rn "it's" ${sub} | head`) ?? ""
  check("pipe: every rewritten pipeline is served and recognised after the call", results.every((r) => r !== "" && servedByEngine(r)))
  for (const shell of ["bash", "zsh"]) {
    if (spawnSync(shell, ["-c", "true"]).status !== 0) continue
    check(`pipe: the rewritten commands are valid ${shell} syntax`, [...results, quoted].every((r) => spawnSync(shell, ["-n", "-c", r]).status === 0))
  }
  check("pipe: a result that is not a served lookup is not taken for one", !servedByEngine(`${E} lines 'a.rs' '1-2' | wc -l`) && !servedByEngine(`{ ${E} lines 'a.rs' '1-2' 2>/dev/null || cat a.rs; } | sort`) && !servedByEngine(`{ ${E} lines 'a.rs' '1-2'; python3 x.py; } | head`))
  // a group keeps the meaning of the chain: run the original and the rewrite with real files and a stub engine
  const stub = (name: string, body: string) => {
    mkdirSync(join(tmp, name, "scripts"), { recursive: true })
    writeFileSync(join(tmp, name, "scripts", "code_nav.py"), body)
    return join(tmp, name)
  }
  const okRoot = stub("stub-ok", "print('ENGINE')\n")
  const badRoot = stub("stub-bad", "import sys\nsys.exit(3)\n")
  const run = (command: string) => { const r = spawnSync("bash", ["-c", command], { cwd: tmp, encoding: "utf8" }); return `${r.status}:${r.stdout}` }
  const via = (root: string, command: string) => navRewrite(command, tmp, DEFAULTS, root, pol2(), true) ?? command
  const nowhere = join(tmp, "nowhere")
  const noMatchRoot = stub("stub-nomatch", "import sys\nsys.exit(1)\n")
  // [what it is, the command, whether its first command succeeds, so the engine should run]
  const chains: [string, string, boolean][] = [
    ["a failing grep -q before a reader", `grep -q zzzz ${big} && sed -n '1,4p' ${bigMd}`, false],
    ["a succeeding grep -q before a reader", `grep -q fn ${big} && sed -n '1,4p' ${bigMd}`, true],
    ["a failing cd before a reader", `cd ${nowhere} && sed -n '1,4p' ${big}`, false],
    ["two readers", `head -2 ${big} && head -3 ${bigMd}`, true],
    ["a grep and a reader", `grep -n fn ${big} && head -2 ${bigMd}`, true],
  ]
  for (const [why, command, runs] of chains) {
    const original = run(command)
    check(`chain: ${why} is rewritten`, navRewrite(command, tmp, DEFAULTS, okRoot, pol2(), true) !== undefined)
    check(`chain: ${why}, engine fails: the original's output and status`, run(via(badRoot, command)) === original)
    const ok = run(via(okRoot, command))
    check(`chain: ${why}, engine succeeds: ${runs ? "the engine runs" : "nothing runs, as in the original"}`, runs ? ok.includes("ENGINE") && !ok.includes("fn a") : ok === original)
  }
  check("chain: two served readers run the engine twice and no fallback", run(via(okRoot, `head -2 ${big} && head -3 ${bigMd}`)) === "0:ENGINE\nENGINE\n")
  check("chain: a grep whose engine exits 1 with no output runs the original once more, same status", run(via(noMatchRoot, `grep -n zzzz ${big}`)) === run(`grep -n zzzz ${big}`) && run(via(badRoot, `grep -n fn ${big}`)) === run(`grep -n fn ${big}`))
  check("chain: the caller's own 2>&1 stays inside the fallback", run(via(badRoot, `head -2 ${big} 2>&1 && echo done`)) === run(`head -2 ${big} 2>&1 && echo done`))
  // an engine call beside a git write is no served lookup: the hooks after the call must not skip it
  check("served: git counts only with an inert subcommand", servedByEngine(`${E} lines 'a.rs' '1-2'; git log --oneline`) && !servedByEngine(`${E} lines 'a.rs' '1-2'; git commit -m x`) && !servedByEngine(`${E} lines 'a.rs' '1-2' && git push`) && !servedByEngine(`${E} lines 'a.rs' '1-2'; git`))
  // the guard's other refusals still stand
  check("serve: a lookup mixed with a read the guard refuses for another reason is left to the guard", left(`cat ${big}; grep -A 20 foo ${small}`) && rw(`cat ${big}; grep -A 20 foo ${small}`, {}, DEFAULTS, false) !== undefined)
  check("serve: a lookup mixed with a window the engine cannot serve is left to the guard", left(`sed -n 1,9p ${big}; sed -n '/a/,/b/p' ${big}`))
  // the switches and the profile
  check("serve: nav_rewrite false", left(`sed -n 1,9p ${big}`, {}, { ...DEFAULTS, nav_rewrite: false }))
  check("serve: nav_redirect false (the guard is off)", left(`sed -n 1,9p ${big}`, {}, { ...DEFAULTS, nav_redirect: false }))
  check("serve: ASD_NAV_REWRITE=0 turns it off, any other value leaves it on", !navRewriteOn(DEFAULTS, { ASD_NAV_REWRITE: "0" }) && navRewriteOn(DEFAULTS, {}) && navRewriteOn(DEFAULTS, { ASD_NAV_REWRITE: "1" }))
  check("serve: enforce off keeps a source file out and Markdown in", left(`sed -n 1,9p ${big}`, { enforce: "off" }) && rw(`sed -n 1,9p ${bigMd}`, { enforce: "off" }) !== undefined)
  check("serve: enforce surface serves only a file on the surface", left(`sed -n 1,9p ${big}`, { enforce: "surface", onSurface: () => false }) && rw(`sed -n 1,9p ${big}`, { enforce: "surface", onSurface: () => true }) !== undefined)
  check("serve: TypeScript is served when the profile names it", rw(`sed -n 1,9p ${bigTs}`, { typescript: true }) !== undefined)
  check("serve: redirect with contract surface enforces every parsed file, on the surface or not", rw(`sed -n 1,9p ${big}`, { contract: "surface", onSurface: () => false }) !== undefined && rw(`head -3 ${big}`, { contract: "off" }) !== undefined)
  // PostToolUse sees the changed command
  check("serve: a served command is recognised after the call", [`sed -n '5,9p' ${big}`, `cat ${big}`, `grep -n a ${big}`, `cd ${sub} && sed -n 1,5p lib.rs`].every((c) => servedByEngine(rw(c) ?? "")))
  check("serve: a command that is not served is not taken for one", !servedByEngine(`sed -n 1,9p ${big}`) && !servedByEngine(`${E} lines 'a.rs' '1-2'; python3 scripts/run_tests.py -- x`) && !servedByEngine(`${E} lines 'a.rs' '1-2' | cat`) && !servedByEngine("python3 '/p/scripts/other.py' lines a"))
}

// ---- the refusals that stay name the one exact call -----------------------------------------
{
  const noMode = (why: string | undefined) => why !== undefined && !/mode `?(contract|doc)|contract surface/.test(why)
  const notOnSurface = pol({ contract: "surface", onSurface: () => false })
  for (const [label, p] of [["contract surface, file off the surface", notOnSurface], ["contract off", pol({ contract: "off" })], ["default", undefined]] as const) {
    check(`exact: a whole Read of a big source file names code_outline (${label})`, gp({ kind: "read", path: big }, p)?.includes("code_outline") === true && noMode(gp({ kind: "read", path: big }, p)))
    check(`exact: a window Bash cannot serve names code_item and the address (${label})`, gp({ kind: "bash", command: `sed -n '/a/,/b/p' ${big}` }, p)?.includes(`code_item with path ${big} and symbol "@N-M"`) === true && noMode(gp({ kind: "bash", command: `awk 'NR>1' ${big}` }, p)))
    check(`exact: a window of over 200 lines carries its own address (${label})`, gp({ kind: "bash", command: `sed -n 100,500p ${big}` }, p)?.includes(`symbol "@100-500"`) === true)
    check(`exact: a Read window never names mode contract or doc (${label})`, noMode(readWindowReason(big, 40, 20, 0, DEFAULTS, p, tmp)) && noMode(windowReason(big, 500, 0, p, tmp)))
  }
  check("exact: a whole Read of a big Markdown file names doc_section --list", gp({ kind: "read", path: bigMd })?.includes("doc_section with heading `--list`") === true)
  check("exact: a Markdown window names doc_section and the address", gp({ kind: "bash", command: `awk 'NR>1' ${bigMd}` })?.includes(`doc_section with path ${bigMd} and heading "@N-M"`) === true)
  check("exact: a context grep names code_grep", gp({ kind: "bash", command: `grep -n -A 20 foo ${big} | head` })?.includes("code_grep with pattern and path") === true)
  check("exact: a whole read under enforce surface still names mode contract", gp({ kind: "read", path: bigTs }, pol({ enforce: "surface", typescript: true }))?.includes("mode contract") === true)
  check("exact: a text never offers a window Read (they are refused now)", [gp({ kind: "read", path: big }), gp({ kind: "bash", command: `awk 'NR>1' ${big}` })].every((t) => t !== undefined && !/offset and limit/.test(t)))
  // the windowed Read
  const w = (offset: number | undefined, limit: number | undefined, prior = 0, cfg = DEFAULTS, file = big) => readWindowReason(file, offset, limit, prior, cfg, undefined, tmp)
  check("window read: the exact call is code_item with the lines of the window", w(40, 20)?.includes(`code_item with path ${big} and symbol "@40-59"`) === true)
  check("window read: a Markdown window is doc_section with heading", w(3, 4, 0, DEFAULTS, bigMd)?.includes(`doc_section with path ${bigMd} and heading "@3-6"`) === true)
  check("window read: no offset starts at line 1, no limit runs to the last line", w(undefined, 5)?.includes('"@1-5"') === true && w(2990, undefined)?.includes('"@2990-3000"') === true)
  check("window read: nav_read_windows windows pass first", w(1, 5, 0, { ...DEFAULTS, nav_read_windows: 2 }) === undefined && w(1, 5, 1, { ...DEFAULTS, nav_read_windows: 2 }) === undefined && w(1, 5, 2, { ...DEFAULTS, nav_read_windows: 2 }) !== undefined)
  check("window read: a small file, a dossier, a protected file and a file the engine does not parse pass", w(1, 5, 0, DEFAULTS, small) === undefined && w(1, 5, 0, DEFAULTS, join(tmp, ".discovery", "dossiers", "W-1.md")) === undefined && w(1, 5, 0, DEFAULTS, join(tmp, "references", "work-on", "phase-4.md")) === undefined && w(1, 5, 0, DEFAULTS, join(tmp, "big.txt")) === undefined)
  // the Grep tool
  const gr = (over: object, p?: () => NavPolicy) => readGuard({ kind: "grep", path: big, outputMode: "content", glob: undefined, type: undefined, ...over }, tmp, DEFAULTS, "/pipe", undefined, p)
  check("grep tool: content output on a big file names code_grep and the Bash form", gr({})?.includes("code_grep with pattern and path") === true && gr({})?.includes("grep -n") === true)
  check("grep tool: a tree, and no path at all, are refused", gr({ path: tmp }) !== undefined && gr({ path: undefined }) !== undefined)
  check("grep tool: the modes that list or count pass", gr({ outputMode: "files_with_matches" }) === undefined && gr({ outputMode: "count" }) === undefined && gr({ outputMode: undefined }) === undefined)
  check("grep tool: a small file, a file the engine does not parse and a yaml type pass", gr({ path: small }) === undefined && gr({ path: join(tmp, "big.txt") }) === undefined && gr({ path: tmp, type: "yaml" }) === undefined && gr({ path: tmp, glob: "*.json" }) === undefined)
  check("grep tool: a Rust type and a markdown glob are refused", gr({ path: tmp, type: "rust" }) !== undefined && gr({ path: tmp, glob: "**/*.md" }) !== undefined)
  check("grep tool: a file off the contract surface under enforce surface passes", gr({}, pol({ enforce: "surface", onSurface: () => false })) === undefined)
  check("grep tool: the text never names mode contract or doc", noMode(gr({}, notOnSurface)))
}

// ---- config ---------------------------------------------------------------------------
check("config: nav_rewrite is on and nav_read_windows is 0 by default", DEFAULTS.nav_rewrite === true && DEFAULTS.nav_read_windows === 0)
check("config: the shipped yaml says the same", (() => { const c = configLoader(join(repo, "shared", "context-guard.yaml"))(); return c.nav_rewrite === true && c.nav_read_windows === 0 })())
{
  writeFileSync(yaml, "nav_rewrite: false\nnav_read_windows: 2\n")
  utimesSync(yaml, new Date(), new Date(Date.now() + 20000))
  const c = load()
  check("config: the two keys are read", c.nav_rewrite === false && c.nav_read_windows === 2)
  writeFileSync(yaml, "nav_rewrite: maybe\nnav_read_windows: -1\n")
  utimesSync(yaml, new Date(), new Date(Date.now() + 30000))
  check("config: a bad value falls back to the default", load().nav_rewrite === true && load().nav_read_windows === 0)
}

// ---- the lookup-chain hint --------------------------------------------------------------
check("chain config: on at 3 by default, and in the shipped yaml", DEFAULTS.chain_hint === 3 && configLoader(join(repo, "shared", "context-guard.yaml"))().chain_hint === 3)
for (const c of ["ls -la src", "grep -rn foo src | head -20", "sed -n '1,9p' a.rs", "cd /w && find . -name '*.rs' | wc -l", "cat a.md 2>/dev/null", "head -3 a.rs 2>&1", "python3 '/p/scripts/code_nav.py' grep -- 'x' 'src'", "echo hi; pwd"])
  check(`chain: a lookup: ${c}`, isLookupBash(c))
for (const c of ["sed -i s/a/b/ a.rs", "find . -name x -delete", "find . -exec rm {} ;", "cat a > b", "echo x >> log", "cat <<EOF\nx\nEOF", "git commit -m x", "pnpm test", "rm a", "ls | xargs rm", "python3 '/p/scripts/code_nav.py' replace a.rs f", "python3 scripts/run_tests.py -- x", "", "ls; touch x"])
  check(`chain: not a lookup: ${JSON.stringify(c)}`, !isLookupBash(c))
check("chain: tools", isLookupCall("Read", {}) && isLookupCall("Grep", {}) && isLookupCall("Glob", {}) && isLookupCall("mcp__plugin_x_nav__code_item", {}) && isLookupCall("mcp__plugin_x_nav__doc_section", {}) && !isLookupCall("mcp__plugin_x_nav__code_replace", {}) && !isLookupCall("mcp__plugin_x_nav__phase_checkpoint", {}) && !isLookupCall("Edit", {}) && !isLookupCall("Agent", {}))
{
  const rec = (id: string, ...uses: [string, object][]) => JSON.stringify({ type: "assistant", message: { id, content: uses.map(([name, input], i) => ({ type: "tool_use", id: `${id}-${i}`, name, input })) } })
  const split = JSON.stringify({ type: "assistant", message: { id: "m1", content: [{ type: "tool_use", id: "m1-9", name: "Read", input: {} }] } })
  const text = [rec("m1", ["Read", {}]), split, rec("m2", ["Glob", {}]), JSON.stringify({ type: "assistant", isSidechain: true, message: { id: "x", content: [{ type: "tool_use", id: "x-0", name: "Edit", input: {} }] } }), rec("m3", ["Bash", { command: "ls" }])].join("\n")
  const rs = responsesOf(text)
  check("chain: the records of one message id are one response, a sidechain is skipped", rs.length === 3 && rs[0] !== "break" && (rs[0] as any).uses.length === 2)
  check("chain: due at the third response, with its last call", chainStep(rs, "m3-0", 3, undefined).hinted === "m1" && chainStep(rs, undefined, 3, undefined).text?.includes("code-scout") === true)
  check("chain: not before the third, not for a call that is not the last, not twice", chainStep(rs, "m3-0", 4, undefined).text === undefined && chainStep(rs, "m2-0", 3, undefined).text === undefined && chainStep(rs, "m3-0", 3, "m1").text === undefined && chainStep(rs, "m3-0", 0, undefined).text === undefined)
  const broken = responsesOf([text, JSON.stringify({ type: "user", message: { content: "next task" } }), rec("m4", ["Read", {}])].join("\n"))
  check("chain: a user message ends the chain", chainStep(broken, "m4-0", 3, undefined).text === undefined)
}

// ---- tools under the profile's nav switches ----------------------------------------------
check("navTools: the defaults give the list unchanged", navTools({ structural: true, contract: "everywhere" }) === TOOLS && navTools(undefined) === TOOLS)
const both = navTools({ structural: false, contract: "off" }).map((t) => t.name)
check("navTools: structural and contract off drop every code tool", !both.includes("code_item") && !both.includes("code_outline") && !both.includes("code_grep") && both.includes("doc_section") && both.includes("phase_checkpoint"))

// ---- checkpoint --------------------------------------------------------------------
check("checkpoint: phase number", phaseNumber("Phase 4 — wave 1") === 4 && phaseNumber("stubs") === undefined)
check("checkpoint: validate", validateCheckpoint("stubs", "x") !== undefined && validateCheckpoint("Phase 1", "x".repeat(MAX_SUMMARY_CHARS + 1)) !== undefined && validateCheckpoint("Phase 1", "ok\nNEXT: go") === undefined)
check("checkpoint: a summary needs a NEXT: line", validateCheckpoint("Phase 1", "ok")?.includes("NEXT:") === true)
check("checkpoint: NEXT read from a list item too", nextLine("done\n- NEXT: launch wave 2 in /x") === "launch wave 2 in /x")
const resumed = summaryText([{ phase: "Phase 1", summary: "a\nNEXT: old" }, { phase: "Phase 4 — wave 1", summary: "b\nNEXT: rule P1-P4" }])
check("checkpoint: the restore ends on the latest NEXT", resumed.includes('## Resume here\n\nNEXT (from "Phase 4 — wave 1"): rule P1-P4') && !resumed.includes("NEXT (from \"Phase 1\")"))
check("checkpoint: the resume block restates the read and spawn rules", resumed.includes("read with doc_section") && resumed.includes("payload pasted into the prompt"))
check("checkpoint: no NEXT, no resume block", !summaryText([{ phase: "Phase 1", summary: "a" }]).includes("Resume here"))
check("checkpoint: nudge env", nudgeEvery({}) === 80 && nudgeEvery({ PHASE_CHECKPOINT_NUDGE_CALLS: "3" }) === 3 && nudgeEvery({ PHASE_CHECKPOINT_NUDGE_CALLS: "0" }) === 0 && nudgeEvery({ PHASE_CHECKPOINT_NUDGE_CALLS: "x" }) === 80)
check("checkpoint: reminder", reminderText(80).includes("80 tool calls since the last checkpoint"))
const text = summaryText([{ phase: "Phase 1", summary: " a " }, { phase: "Phase 2", summary: "b" }])
check("checkpoint: summary in order", text.startsWith("## Completed phases") && text.indexOf("### Phase 1\n\na") < text.indexOf("### Phase 2"))

// ---- tools -------------------------------------------------------------------------
check("tools: eleven, named", TOOLS.map((t) => t.name).join() === "code_outline,code_item,code_find,code_callers,code_search,code_grep,doc_section,ref_section,arch_find,code_replace,phase_checkpoint")
const pc = TOOLS.find((t) => t.name === "phase_checkpoint")!
check("tools: checkpoint host sentence and limit", describeTool(pc, "claude").includes("does not cut") && describeTool(pc, "claude").includes("At most 6000 characters"))
const schema: any = inputSchema(TOOLS.find((t) => t.name === "code_item")!)
check("tools: schema", schema.type === "object" && schema.required.join() === "path,symbol" && schema.properties.mode.enum.length === 6 && schema.properties.mode.type === "string")
check("tools: boolean param", (inputSchema(TOOLS.find((t) => t.name === "code_replace")!) as any).properties.with_docs.type === "boolean")

// ---- blind read: one boundary -------------------------------------------
// The directories the hook admits equal the unit test author's read map and the
// payload lint's HOOK_READ_SCOPE.
{
  const md = readFileSync(join(repo, "sub-agents", "unit-test-author.md"), "utf8")
  const block = /^  read:\n((?:    .*\n)+)/m.exec(md)?.[1] ?? ""
  const mapDirs = new Set(
    [...block.matchAll(/^    "(?:\*\/)?([^"*]+)\/\*": allow$/gm)].map((m) => m[1]),
  )
  check("blind read: the hook's dirs equal the read map", mapDirs.size > 0 && [...mapDirs].sort().join() === [...BLIND_READ_DIRS].sort().join())
  const py = readFileSync(join(repo, "scripts", "check_payload.py"), "utf8")
  const scope = /HOOK_READ_SCOPE = \{\s*"unit-test-author": \(([^)]*)\)/.exec(py)?.[1] ?? ""
  const lintDirs = [...scope.matchAll(/"([^"]+)"/g)].map((m) => m[1])
  check("blind read: the lint's scope equals the hook's", lintDirs.sort().join() === [...BLIND_READ_DIRS].sort().join())
  check("blind read: relative path resolved against cwd", blindRead("src/lib.rs", "/wt") !== undefined && blindRead("tests/a.rs", "/wt") === undefined)
  check("blind read: a dir name only counts as a whole segment", blindRead("/wt/contests/x.rs", "/") !== undefined)
  check("blind read: a co-located foo_test.sh is admitted (#463)", blindRead("a/b/foo_test.sh", "/wt") === undefined && blindRead("/wt/web/x.test.ts", "/") === undefined)
  check("blind read: the script beside it stays refused (#463)", blindRead("a/b/foo.sh", "/wt") !== undefined && blindRead("a/b/_test.sh", "/wt") !== undefined)
  const pyFiles = /HOOK_READ_FILES = \(([^)]*)\)/.exec(py)?.[1] ?? ""
  check("blind read: the lint's basename globs equal the hook's", [...pyFiles.matchAll(/"([^"]+)"/g)].map((m) => m[1]).sort().join() === [...BLIND_READ_FILES].sort().join())
}

console.log(fails.length ? "FAIL " + fails.join(" | ") : "PASS (all cases)")
process.exit(fails.length ? 1 : 0)
