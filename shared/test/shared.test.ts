// Run: bun --no-install shared/test/shared.test.ts
// The shared modules on their own: config, read guard, checkpoint texts, tool definitions
// and the blind read boundary.
import { mkdirSync, mkdtempSync, readFileSync, utimesSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { DEFAULTS, configLoader, protectRegexes } from "../config"
import { MAX_SUMMARY_CHARS, nextLine, nudgeEvery, phaseNumber, reminderText, summaryText, validateCheckpoint } from "../checkpoint"
import { BLIND_READ_DIRS, BLIND_READ_FILES, blindRead } from "../blind-read"
import { DEFAULT_NAV, readGuard, windowReason, type BashRead, type NavPolicy } from "../read-guard"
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
// A Bash reader of markdown that names its lines exactly comes back as the Read calls it stands for.
{
  const midMd = join(tmp, "mid.md")
  const bigMd = join(tmp, "bigdoc.md")
  writeFileSync(midMd, "line of text\n".repeat(600))
  writeFileSync(bigMd, "line of text\n".repeat(3000))
  const same = (command: string, cfg = DEFAULTS) => {
    const reads: BashRead[] = []
    return { why: readGuard({ kind: "bash", command }, tmp, cfg, "/pipe", undefined, undefined, reads), reads }
  }
  const spans = (reads: BashRead[]) => reads.map((r) => `${r.offset ?? "end"}+${r.limit ?? "all"}`).join()
  let s = same(`sed -n '5,9p' ${midMd}`)
  check("same: a sed window is the Read of those lines", s.why === undefined && spans(s.reads) === "5+5" && s.reads[0].path === midMd)
  s = same("sed -n '5,9p;20,+4p;31p;40q' mid.md 2>/dev/null | cut -c1-80")
  check("same: each range is one Read, and a relative path is resolved", s.why === undefined && spans(s.reads) === "5+5,20+5,31+1" && s.reads[0].path === midMd)
  s = same(`cd ${tmp} && head -50 ${midMd}; tail -n 20 ${midMd}; head -n7 ${midMd}`)
  check("same: head and tail with a count", s.why === undefined && spans(s.reads) === "1+50,end+20,1+7")
  s = same(`head ${midMd}`)
  check("same: head with no count is ten lines", s.why === undefined && spans(s.reads) === "1+10")
  s = same(`cat ${midMd}`)
  check("same: cat is the whole Read", s.why === undefined && spans(s.reads) === "end+all")
  const smallMd = join(tmp, "small.md")
  writeFileSync(smallMd, "# title\n")
  s = same(`head -3 ${smallMd}; cat ${smallMd} > /dev/null`)
  check("same: a small file passes with no Read to count", s.why === undefined && s.reads.length === 0)
  check("same: cat of a big file gets the Read's refusal", same(`cat ${bigMd}`).why?.includes("doc_section") === true)
  check("same: cat of a dossier gets the Read's refusal", same("cat /r/.discovery/dossiers/x.md").why?.includes("dossier_edit.py section") === true)
  check("same: a window of a dossier is a Read window", spans(same("sed -n 1,400p /r/.discovery/dossiers/x.md").reads) === "1+400")
  for (const command of [
    `sed -n '/^## /,/^## /p' ${midMd}`,
    `sed -n '9,5p' ${midMd}`,
    `sed -n -e 5,9p ${midMd}`,
    `tail -n +20 ${midMd}`,
    `head -c 900 ${midMd}`,
    `head -n -5 ${midMd}`,
    `cat -n ${midMd}`,
    `cat ${midMd} ${bigMd}`,
    `grep -n -A 20 foo ${midMd}`,
    `awk 'NR>=5 && NR<=9' ${midMd}`,
  ]) {
    s = same(command)
    check(`same: another form keeps the refusal: ${command.replace(tmp, "")}`, s.why?.includes("doc_section") === true && s.reads.length === 0)
  }
  s = same(`sed -n 5,9p ${midMd}; sed -n '/a/,/b/p' ${midMd}`)
  check("same: one refused reader refuses the call, and no Read comes back", s.why?.includes("doc_section") === true && s.reads.length === 0)
  check("same: a source file keeps the refusal", same("sed -n 1,9p /w/src/lib.rs").why?.includes("code_item") === true)
  check("same: off when nav_bash_windows is false", same(`sed -n 5,9p ${midMd}`, { ...DEFAULTS, nav_bash_windows: false }).why?.includes("doc_section") === true)
  check("same: without the list the reader is refused", readGuard({ kind: "bash", command: `sed -n 5,9p ${midMd}` }, tmp, DEFAULTS, "/pipe")?.includes("doc_section") === true)
  check("config: the shipped yaml turns nav_bash_windows on", configLoader(join(repo, "shared", "context-guard.yaml"))().nav_bash_windows === true)
}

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

// ---- tools under the profile's nav switches ----------------------------------------------
check("navTools: the defaults give the list unchanged", navTools({ structural: true, contract: "everywhere" }) === TOOLS && navTools(undefined) === TOOLS)
const both = navTools({ structural: false, contract: "off" }).map((t) => t.name)
check("navTools: structural and contract off drop every code tool", !both.includes("code_item") && !both.includes("code_outline") && both.includes("doc_section") && both.includes("phase_checkpoint"))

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
check("tools: ten, named", TOOLS.map((t) => t.name).join() === "code_outline,code_item,code_find,code_callers,code_search,doc_section,ref_section,arch_find,code_replace,phase_checkpoint")
const pc = TOOLS.find((t) => t.name === "phase_checkpoint")!
check("tools: checkpoint host sentence and limit", describeTool(pc, "claude").includes("does not cut") && describeTool(pc, "claude").includes("At most 6000 characters"))
const schema: any = inputSchema(TOOLS.find((t) => t.name === "code_item")!)
check("tools: schema", schema.type === "object" && schema.required.join() === "path,symbol" && schema.properties.mode.enum.length === 5 && schema.properties.mode.type === "string")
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
