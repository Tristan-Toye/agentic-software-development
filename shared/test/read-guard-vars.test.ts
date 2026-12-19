// Run: bun --no-install shared/test/read-guard-vars.test.ts
// A Bash lookup whose file is named through a variable that the command itself sets is served like the literal path.
import { spawnSync } from "node:child_process"
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { DEFAULTS } from "../config"
import { DEFAULT_NAV, lookupParts, navRewrite, readGuard } from "../read-guard"

const fails: string[] = []
const check = (name: string, ok: boolean) => ok || fails.push(name)
const tmp = mkdtempSync(join(tmpdir(), "rg-vars-"))
const repo = join(import.meta.dir, "..", "..")
const big = join(tmp, "big.rs")
const small = join(tmp, "small.rs")
const bigTxt = join(tmp, "big.txt")
const bigMd = join(tmp, "big.md")
writeFileSync(big, Array.from({ length: 3000 }, (_, i) => `fn a${i}() {}`).join("\n") + "\n")
writeFileSync(small, "fn a() {}\n")
writeFileSync(bigTxt, "text line\n".repeat(4000))
writeFileSync(bigMd, Array.from({ length: 900 }, (_, i) => `line ${i}`).join("\n") + "\n")
// the shell and the hook both read the home directory from HOME: point it at the temp directory
process.env.HOME = tmp

const pol = () => ({ ...DEFAULT_NAV })
const rw = (command: string, root = repo, refuseRest = true) => navRewrite(command, tmp, DEFAULTS, root, pol, refuseRest)
const run = (command: string) => {
  const r = spawnSync("bash", ["-c", command], { cwd: tmp, encoding: "utf8", env: { ...process.env, HOME: tmp } })
  return `${r.status}:${r.stdout}`
}
const stub = (name: string, body: string) => {
  mkdirSync(join(tmp, name, "scripts"), { recursive: true })
  writeFileSync(join(tmp, name, "scripts", "code_nav.py"), body)
  return join(tmp, name)
}
const badRoot = stub("stub-bad", "import sys\nsys.exit(3)\n")

// [the command with a variable, the same lookup with the literal path]
const forms: [string, string, string][] = [
  ["a sed window after &&", `WT=${tmp} && sed -n '10,40p' "$WT/big.rs"`, `sed -n '10,40p' ${big}`],
  ["a grep after ;", `F=${big}; grep -n "a12" "$F"`, `grep -n "a12" ${big}`],
  ["a head after a newline, unquoted", `F=${big}\nhead -5 $F`, `head -5 ${big}`],
  ["export", `export F=${big}; tail -n 4 "$F"`, `tail -n 4 ${big}`],
  ["the braces form", `D=${tmp} && sed -n 3,6p "${"${D}"}/big.rs"`, `sed -n 3,6p ${big}`],
  ["a quoted value", `F="${big}"; sed -n 1,3p "$F"`, `sed -n 1,3p ${big}`],
  ["a variable of a variable", `A=${tmp}; F=$A/big.rs; sed -n 7,9p "$F"`, `sed -n 7,9p ${big}`],
  ["a variable in a quoted value", `A=${tmp}; F="$A/big.rs"; sed -n 7,9p "$F"`, `sed -n 7,9p ${big}`],
  ["a cat of Markdown", `F=${bigMd}; cat "$F"`, `cat ${bigMd}`],
  ["$HOME", `sed -n 4,8p "$HOME/big.rs"`, `sed -n 4,8p ${big}`],
  ["${HOME}", `sed -n 4,8p "${"${HOME}"}/big.rs"`, `sed -n 4,8p ${big}`],
  ["a leading ~ in the value", `F=~/big.rs; sed -n 2,5p "$F"`, `sed -n 2,5p ${big}`],
  ["a cd and a relative value", `cd ${tmp} && F=big.rs && sed -n 1,3p $F`, `cd ${tmp} && sed -n 1,3p big.rs`],
  ["a pipe after the reader", `F=${big}; sed -n 1,9p "$F" | cut -c1-5`, `sed -n 1,9p ${big} | cut -c1-5`],
]
for (const [why, command, literal] of forms) {
  const served = rw(command)
  const lit = rw(literal)
  check(`vars: ${why} is served`, served !== undefined && lit !== undefined)
  if (!served || !lit) continue
  const out = run(served)
  check(`vars: ${why}, the output is the engine's output for the literal path`, out.startsWith("0:") && out.length > 4 && out === run(lit))
  // the assignment and the lookup stay as written; only the lookup's own text moves into the fallback
  const at = command.search(/sed -n|grep -n|head -5|tail -n|cat "/)
  check(`vars: ${why}, the assignment stays and the original follows ||`, at >= 0 && served.startsWith(command.slice(0, at)) && served.includes(` || ${command.slice(at).split(/ \| cut/)[0]}`))
  const fallbackFails = navRewrite(command, tmp, DEFAULTS, badRoot, pol, true)
  check(`vars: ${why}, with the engine failing the original's output`, fallbackFails !== undefined && run(fallbackFails) === run(command))
}
check("vars: the served text keeps the variable and names the resolved file to the engine", rw(`WT=${tmp} && sed -n '10,40p' "$WT/big.rs"`) === `WT=${tmp} && { python3 '${repo}/scripts/code_nav.py' lines '${big}' '10-40' 2>/dev/null || sed -n '10,40p' "$WT/big.rs"; }`)

// each of these keeps today's result: no rewrite, and the guard as before
const never: [string, string][] = [
  ["a variable from the environment", `sed -n 1,9p "$FROM_ENV/big.rs"`],
  ["a variable that is never set", `F=${big}; sed -n 1,9p "$G"`],
  ["a loop variable", `for f in ${big}; do sed -n 1,9p "$f"; done`],
  ["a set inside a subshell", `(F=${big}; sed -n 1,9p "$F")`],
  ["a set inside a group", `{ F=${big}; }; sed -n 1,9p "$F"`],
  ["a set after ||", `true || F=${big}; sed -n 1,9p "$F"`],
  ["a set after || in the same chain", `true || F=${big} && sed -n 1,9p "$F"`],
  ["a set after a test", `ls ${big} && F=${big}; sed -n 1,9p "$F"`],
  ["a set in a pipe", `F=${big} | cat; sed -n 1,9p "$F"`],
  ["a set in the background", `F=${big} & sed -n 1,9p "$F"`],
  ["a variable set twice", `F=${big}; F=${small}; sed -n 1,9p "$F"`],
  ["a variable set twice, the same value", `F=${big}; sed -n 1,5p "$F"; F=${big}; sed -n 1,5p "$F"`],
  ["a use before the set", `sed -n 1,9p "$F"; F=${big}`],
  ["a set that uses itself", `F=${tmp}; F=$F/big.rs; sed -n 1,9p "$F"`],
  ["a prefix assignment", `F=${big} sed -n 1,9p "$F"`],
  ["a command substitution", `F=$(echo ${big}); sed -n 1,9p "$F"`],
  ["a backtick", `F=\`echo ${big}\`; sed -n 1,9p "$F"`],
  ["a glob", `F=${tmp}/*.rs; sed -n 1,9p "$F"`],
  ["a quoted glob", `F='${tmp}/*.rs'; sed -n 1,9p "$F"`],
  ["a brace expansion", `F=${tmp}/{big,small}.rs; sed -n 1,9p "$F"`],
  ["a value with a space", `F="${tmp}/a b.rs"; sed -n 1,9p "$F"`],
  ["an empty value", `F=; sed -n 1,9p "$F"`],
  ["a value with ~user", `F=~root/x.rs; sed -n 1,9p "$F"`],
  ["a value with :~", `F=a:~/x.rs; sed -n 1,9p "$F"`],
  ["a default expansion", `F=${big}; sed -n 1,9p "\${F:-x}"`],
  ["a trim expansion", `F=${big}x; sed -n 1,9p "\${F%x}"`],
  ["a length expansion", `F=${big}; sed -n 1,9p "\${#F}"`],
  ["a positional", `sed -n 1,9p "$1"`],
  ["an array", `F=(${big}); sed -n 1,9p "\${F[0]}"`],
  ["a += append", `F=${tmp}; F+=/big.rs; sed -n 1,9p "$F"`],
  ["a read", `read F; sed -n 1,9p "$F"`],
  ["a read after the set", `F=${big}; read F; sed -n 1,9p "$F"`],
  ["an unset after the set", `F=${big}; unset F; sed -n 1,9p "$F"`],
  ["a printf -v after the set", `F=${big}; printf -v F '%s' ${small}; sed -n 1,9p "$F"`],
  ["an assignment nothing reads", `F=${big}; sed -n 1,9p ${big}`],
  ["an assignment whose own variable nothing reads", `A=${tmp}; F=$A/big.rs; sed -n 1,9p ${big}`],
  ["a redirect", `F=${big}; sed -n 1,9p "$F" > out.txt`],
  ["another program", `F=${big}; python3 x.py; sed -n 1,9p "$F"`],
  ["HOME set twice", `HOME=${tmp}; HOME=/x; sed -n 1,9p "$HOME/big.rs"`],
]
for (const [why, command] of never) check(`vars: ${why} is left as it is: ${command.slice(0, 40).replace(/\n/g, "\\n").replace(tmp, "T")}`, rw(command) === undefined)

// not navigated, small, protected, a dossier: not rewritten, as for the literal path
const notServed: [string, string][] = [
  ["a file the engine does not parse", `F=${bigTxt}; sed -n 1,9p "$F"`],
  ["a small file, head", `F=${small}; head -3 "$F"`],
  ["a small file, cat", `F=${small}; cat "$F"`],
  ["a small file, grep", `F=${small}; grep -n fn "$F"`],
  ["a missing file", `F=${tmp}/nowhere.rs; sed -n 1,9p "$F"`],
  ["a phase file", `F=${tmp}/references/work-on/phase-4.md; sed -n 1,9p "$F"`],
  ["a dossier", `F=${tmp}/.discovery/dossiers/W-1.md; sed -n 1,9p "$F"`],
  ["a TypeScript file under the default languages", `F=${join(tmp, "x.ts")}; sed -n 1,9p "$F"`],
]
for (const [why, command] of notServed) check(`vars: ${why} is not rewritten`, rw(command) === undefined)
check("vars: a sed window of a small file is served, as with the literal path", rw(`F=${small}; sed -n 1,5p "$F"`) !== undefined && rw(`sed -n 1,5p ${small}`) !== undefined)

// the guard reads the same path: refused with a variable when the literal path is, passed when it passes
const guard = (command: string) => readGuard({ kind: "bash", command }, tmp, DEFAULTS, "/pipe", undefined, pol)
check("vars guard: a window through a resolved variable is refused with the resolved path", guard(`WT=${tmp} && sed -n 1,9p "$WT/big.rs"`)?.includes(`${big} is a read through Bash`) === true)
check("vars guard: a cat of a big file through a variable is refused", guard(`F=${big}; cat "$F"`)?.includes("cat of") === true)
check("vars guard: a cat of a small file through a variable passes", guard(`F=${small}; cat "$F"`) === undefined)
check("vars guard: a file the engine does not parse passes", guard(`F=${bigTxt}; sed -n 1,9p "$F"`) === undefined)
check("vars guard: an unresolved variable with an extension is refused as before", guard(`sed -n 1,9p "$FROM_ENV/big.rs"`)?.includes("$FROM_ENV/big.rs is a read through Bash") === true)
check("vars guard: an unresolved variable without an extension passes as before", guard(`sed -n 1,9p "$FROM_ENV"`) === undefined && guard(`F=${big}; F=${small}; cat "$F"`) === undefined)
check("vars guard: a command with no variable is read as before", guard(`sed -n 1,9p ${big}`)?.includes(`${big} is a read through Bash`) === true)

// a sub-agent call is served too, with no check of the rest of the command
check("vars sub-agent: a resolvable variable is served", rw(`WT=${tmp} && sed -n '10,40p' "$WT/big.rs"`, repo, false) !== undefined && rw(`F=${big}; grep -n a "$F"`, repo, false) !== undefined)
check("vars sub-agent: what is left stays left", rw(`sed -n 1,9p "$FROM_ENV/big.rs"`, repo, false) === undefined && rw(`F=${big}; F=${small}; sed -n 1,9p "$F"`, repo, false) === undefined)

// lookupParts: variables are read only when asked
check("vars parts: without a home, a variable still gives undefined", lookupParts(`F=${big}; sed -n 1,9p "$F"`, true) === undefined && lookupParts(`F=${big}; sed -n 1,9p "$F"`, true, tmp)?.length === 2)
check("vars parts: the assignment part is marked and used", (() => { const p = lookupParts(`F=${big}; sed -n 1,9p "$F"`, true, tmp); return p?.[0].assigns?.length === 1 && p[0].assigns[0].used && p[1].assigns === undefined })())

console.log(fails.length ? "FAIL " + fails.join(" | ") : "PASS (all cases)")
process.exit(fails.length ? 1 : 0)
