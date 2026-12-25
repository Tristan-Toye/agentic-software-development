// Run: bun --no-install shared/test/bashrules.test.ts
// The bash: permission maps of the sub-agent cards, enforced: the rules (shared/bash-rules.ts) against the two real
// cards, and the hook as Claude Code runs it (shared/claude/bash-rules.ts): which agent it applies to, refused and
// allowed commands, a malformed map (fails closed), and negative controls (the same refused call where it must not apply).
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

const { parseBashRules, refused, decide, commandsOf, normalise, killByName } = await import("../bash-rules.ts")
const root = join(import.meta.dir, "..", "..")
const fails: string[] = []
let n = 0
const check = (name: string, ok: boolean) => { n++; ok || fails.push(name) }

const load = (agent: string) => {
  const p = parseBashRules(readFileSync(join(root, "sub-agents", `${agent}.md`), "utf8"))
  if (p.kind !== "rules") throw new Error(`${agent}: ${p.kind}`)
  return p.rules
}
const impl = load("implementer")
const stub = load("stub-materialiser")
check("real implementer card: three deny rules and the allow-all", impl.filter((r) => r.verdict === "deny").length === 3 && impl.some((r) => r.pattern === "*" && r.verdict === "allow"))
check("real stub-materialiser card: git * deny, git diff* and git status* allow", stub.some((r) => r.pattern === "git *" && r.verdict === "deny") && stub.some((r) => r.pattern === "git diff*" && r.verdict === "allow") && stub.some((r) => r.pattern === "git status*" && r.verdict === "allow"))

const no = (rules: typeof impl, c: string) => check(`refuse: ${c}`, !!refused(rules, c))
const yes = (rules: typeof impl, c: string) => check(`allow: ${c}`, refused(rules, c) === undefined)

for (const c of [
  "git push", "git push origin x", "git push --force", "git -C wt push", "/usr/bin/git push", "cd x && git push", "FOO=1 git push",
  'bash -c "git push"', "sh -c 'cd x; git push origin'", "echo $(git push)", "echo `git push`", "git status; git push", "git log | git push",
  "(git push)", "{ git push; }", "if true; then git push; fi", "for r in a b; do git push; done", "command git push", "env FOO=1 git push",
  "git -c user.name=x push", "git --git-dir=.git --work-tree=. push", "git --git-dir .git push", "nohup git push &", "time git push",
  'echo "$(git push)"', "eval 'git push'", "bash -lc 'git push'", "git push 2>&1", "git push >/dev/null", "cat <<EOF\n$(git push)\nEOF", "x=$(git push)",
  "git \\\npush", "sudo git push",
]) no(impl, c)
for (const c of [
  'git commit -m "git push later"', "git status", "cargo test", 'echo "a; git push"', "echo 'git push'", "git pull", "git log --oneline | head", "git -C wt commit -m x",
  "cat <<'EOF'\ngit push\nEOF", "cat <<EOF\ngit push\nEOF\ngit status", "echo hi # git push", "cargo test 2>&1 | tail -5", "ls &>/dev/null", "grep 'git push' README.md",
  'git commit -m "$(cat <<\'EOF\'\nmessage mentioning git push\nEOF\n)"', "", "git -C 'a b' status",
]) yes(impl, c)

for (const c of ["git commit", "git checkout x", "git stash", "git -C . reset --hard", "git add -A && git commit -m x", "cd x && git branch -D y", "bash -c 'git stash'", "echo $(git commit)"]) no(stub, c)
for (const c of ["git diff --stat", "git status --short", "cargo check", "git -C x diff", "/usr/bin/git diff HEAD", "git status && cargo check", 'echo "git commit"', "git diff | head"]) yes(stub, c)

// Precedence: the longest pattern wins, a deny wins a tie, no match is allowed.
const R = (pattern: string, verdict: "allow" | "deny") => ({ pattern, verdict })
check("decide: git diff* allow beats git * deny", decide([R("*", "allow"), R("git *", "deny"), R("git diff*", "allow")], "git diff x")?.verdict === "allow")
check("decide: git push deny beats * allow", decide([R("*", "allow"), R("git push", "deny")], "git push")?.verdict === "deny")
check("decide: a tie goes to deny", decide([R("git *", "allow"), R("git *", "deny")], "git x")?.verdict === "deny")
check("decide: order does not matter", decide([R("git *", "deny"), R("git *", "allow")], "git x")?.verdict === "deny")
check("decide: no match is undefined", decide([R("git push", "deny")], "ls") === undefined)
check("decide: glob metacharacters are literal", decide([R("a.b(c)", "deny")], "aXb(c)") === undefined && decide([R("a.b(c)", "deny")], "a.b(c)") !== undefined)
check("commandsOf: quote-aware split", commandsOf('echo "a; b" && ls').length === 2)
check("normalise: git global options removed", normalise(["/usr/bin/git", "-C", "x", "-c", "k=v", "--no-pager", "log"]).join(" ") === "git log")
check("refused: names the pattern and the normalised command", (() => { const r = refused(impl, "git -C w push origin"); return r?.pattern === "git push *" && r.command === "git push origin" })())

// ---- the card parser --------------------------------------------------------------------------------------------
const card = (bash: string) => `---\n# c\nname: x\npermission:\n  skill: deny\n${bash}  task: deny\n---\nbody\n`
const kind = (t: string) => parseBashRules(t).kind
check("parse: no front matter -> none", kind("no front matter") === "none")
check("parse: no permission map -> none", kind("---\nname: x\n---\n") === "none")
check("parse: a map without bash -> none", kind(card("")) === "none")
check("parse: scalar deny", (() => { const p = parseBashRules(card("  bash: deny\n")); return p.kind === "rules" && p.rules[0].pattern === "*" && p.rules[0].verdict === "deny" })())
check("parse: a map, quoted and unquoted verdicts, a comment line", (() => { const p = parseBashRules(card('  bash:\n    # why\n    "*": "allow"\n    "git push": deny\n')); return p.kind === "rules" && p.rules.length === 2 && p.rules[1].verdict === "deny" })())
check("parse: a bad verdict is malformed", kind(card('  bash:\n    "*": "allow"\n    "git push": "maybe"\n')) === "malformed")
check("parse: an unquoted pattern is malformed", kind(card('  bash:\n    git push: "deny"\n')) === "malformed")
check("parse: an empty map is malformed", kind(card("  bash:\n")) === "malformed")
check("parse: a scalar that is no verdict is malformed", kind(card("  bash: nope\n")) === "malformed")
check("parse: an unterminated front matter with a bash map is malformed", kind('---\npermission:\n  bash:\n    "*": "allow"\n') === "malformed")

// ---- kill by name ------------------------------------------------------------------------------------------------
for (const c of [
  'pkill -f "tsc -p tsconfig.app.json"', "pkill node", "pkill -9 -f closure.py; sleep 1", "killall node", "/usr/bin/pkill x",
  "sudo pkill x", "FOO=1 killall x", "command pkill x", "rtk pkill x", "cd x && pkill -f y", "a; pkill y", "true || killall y",
  "bash -c 'pkill x'", 'eval "killall x"', "echo $(pkill x)", "if true; then pkill x; fi", "pkill -u me", "pkill -P 1 node",
  "kill $(pgrep -f x)", "kill -9 $(pidof x)", "kill -TERM `pgrep x`", 'kill "$(pgrep -f x)"', "kill $(pgrep -f x | head -1)",
  "pgrep x | xargs kill", "pgrep -f x | xargs -r kill -9", "pgrep x | head -1 | xargs -I{} kill {}", "pidof x | xargs -n1 kill",
  "pgrep x | xargs sh -c 'kill \"$@\"'", "ps aux | grep vite | grep -v grep | awk '{print $2}' | xargs kill",
  "kill $(ps aux | grep vite | awk '{print $2}')", "pgrep x | while read p; do kill $p; done", "for p in $(pgrep x); do kill -9 \"$p\"; done",
  "PIDS=$(pgrep -f x); kill $PIDS", "p=`pidof x`\nkill ${p}",
]) check(`kill by name refused: ${c}`, killByName(c) !== undefined)
for (const c of [
  "kill 22473", "kill -9 123 456", "kill $!", "kill %1", 'kill "$PID"', "sleep 9 & pid=$!; kill $pid", "kill $(cat server.pid)",
  "kill $(lsof -ti:3000)", "pgrep -fl watch.py", "kill 22473; sleep 1; pgrep -f watch.py", "lsof -p $(pgrep -f watch.py)",
  "sleep 9 & p=$!; kill $p; pgrep -f x", "kill -0 $(pgrep x)", "kill -l", "pkill -P $$", "pkill -P $! -f node", "kill $(pgrep -P $!)",
  "pgrep -P $$ | xargs kill", "killall -l", "pkill --help", "command -v pkill", "which pkill killall", "man pkill",
  "echo 'pkill -f x'", 'git commit -m "refuse pkill and kill $(pgrep x)"', "grep -rn killall src", "# pkill x",
  "cat > f <<'EOF'\npkill x\nEOF", "kill $(ps -o ppid= -p $!)",
]) check(`kill by name allowed: ${c}`, killByName(c) === undefined)

for (const c of [
  'PIDS=$(pgrep -f x); echo "$PIDS" | xargs kill', "echo $(pgrep x) | xargs kill", "p=$(pidof x); printf '%s' $p | tr ' ' '\\n' | xargs -r kill -9",
  "echo $(pgrep x) | while read p; do kill $p; done", "ps -C node -o pid= | xargs kill", "kill $(ps -C node -o pid=)",
  "{ pgrep x; } | xargs kill", "{ pgrep x; pidof y; } | xargs kill", "(pgrep x; true) | xargs kill", "pgrep x | { sleep 1; xargs kill; }",
  "find . -name '*.pid' -exec pkill -f x \\;", "find . -execdir killall node +", "bash <<EOF\npkill x\nEOF", "sh -s <<'EOF'\nkill $(pgrep x)\nEOF",
  "cat <<EOF | bash\nkillall node\nEOF", "pkill -P 1 -f x", "pkill -fP 1 x", "pkill -HUP nginx", "pkill -STOP node", "pkill -PIPE nginx", "pkill -FPE nginx", "ps -p $! | cat; ps aux | grep x | xargs kill",
]) check(`kill by name refused: ${c}`, killByName(c) !== undefined)
for (const c of [
  "pkill -F server.pid", "pkill --pidfile server.pid", "pkill --pidfile=server.pid", "pkill -TERM -F /tmp/x.pid", "pkill -fP 123", "pkill -fP $! node",
  "pgrep -fP $$ | xargs kill", "p=$(ps -p $! -o pid= | grep -v x); kill $p", "kill $(ps --ppid $$ -o pid= | grep -v x)",
  "ps -o pid= --ppid=123 | awk '{print $1}' | xargs kill", "ps -fp 123 | awk 'NR>1{print $2}' | xargs kill", "pgrep -F x.pid | xargs kill",
  "{ echo 123; } | xargs kill", "{ pgrep x; }; echo 123 | xargs kill", "PID=$!; echo $PID | xargs kill", "find . -name pkill",
  "cat <<EOF\npkill x\nEOF", "bash build.sh <<EOF\npkill x\nEOF", "python3 <<EOF\npkill x\nEOF",
]) check(`kill by name allowed: ${c}`, killByName(c) === undefined)

for (const c of [
  'P=$(pgrep x); xargs kill <<< "$P"', "xargs kill < <(pgrep x)", "P=$(pgrep x); xargs kill <<EOF\n$P\nEOF", "xargs kill <<EOF\n$(pgrep x)\nEOF",
  "xargs -r kill -9 <<< $(pidof x)", 'P=$(pgrep x); cat <<< "$P" | xargs kill', 'P=$(pgrep x); kill $(echo $P)',
  "P=$(pgrep x); for p in $P; do kill $p; done", 'P=$(pgrep x); for p in "${P}"; do kill -9 "$p"; done',
  "while read p; do kill $p; done < <(pgrep x)", 'P=$(pgrep x); while read p; do kill $p; done <<< "$P"', "{ xargs kill; } < <(pgrep x)",
  "for n in a b; do pgrep $n; done | xargs kill", "if true; then pgrep x; fi | xargs kill", "while true; do pidof x; break; done | xargs kill",
  "for n in a; do if true; then pgrep $n; fi; done | xargs kill", 'find . -exec sh -c "pkill x" \\;', "find . -execdir bash -c 'killall x' +",
  'bash <<< "pkill x"', "sh -s <<< 'kill $(pgrep x)'",
  "mapfile -t A < <(pgrep x); kill ${A[@]}", 'P=$(pgrep x); readarray -t A <<< "$P"; kill "${A[@]}"',
  "for i in 1; do while read p; do kill $p; done < <(pgrep x); done", "{ while read p; do kill $p; done; } < <(pgrep x)",
]) check(`kill by name refused: ${c}`, killByName(c) !== undefined)
for (const c of [
  'P=$!; xargs kill <<< "$P"', 'xargs kill <<< "123 456"', "xargs kill < pids.txt", "xargs kill < <(cat pids.txt)", "xargs kill <<EOF\n123\nEOF",
  "P=$(pgrep x); xargs kill <<'EOF'\n$P\nEOF", "P=$(pgrep x); xargs echo <<< \"$P\"", "P=$(cat x.pid); for p in $P; do kill $p; done",
  "while read p; do kill $p; done < pids.txt", "pgrep x; for p in 1 2; do kill $p; done", "for n in a; do pgrep $n; done; echo 1 | xargs kill",
  "if pgrep x; then echo up; fi; cat x.pid | xargs kill", "for n in a b; do echo $n; done | xargs kill", 'find . -exec sh -c "echo pkill" \\;',
  'bash <<< "echo pkill"', 'cat <<< "pkill x"', 'bash run.sh <<< "pkill x"',
]) check(`kill by name allowed: ${c}`, killByName(c) === undefined)

for (const c of [
  "A=($(pgrep x)); kill ${A[@]}", "A+=($(pgrep x)); kill ${A[@]}", 'A=(); A+=($(pidof x)); kill -9 "${A[@]}"', 'A=("$(pgrep x)"); kill "${A[0]}"',
  "P=$(pgrep x); A=($P); kill ${A[@]}", 'A=($(pgrep x)); for p in "${A[@]}"; do kill $p; done', "A=(\n  $(pgrep x)\n); echo ${A[@]} | xargs kill",
  "declare -a A=($(ps aux | grep x | awk '{print $2}')); kill ${A[@]}", "P+=$(pgrep x); kill $P",
]) check(`kill by name refused: ${c}`, killByName(c) !== undefined)
for (const c of [
  "A=(123 456); kill ${A[@]}", "A=($!); A+=($!); kill ${A[@]}", "A=($(cat x.pid)); kill ${A[@]}", "A=(pkill node); echo ${A[@]}",
  "A=(\n  killall\n  node\n)", "A=($(pgrep x)); echo ${A[@]}",
]) check(`kill by name allowed: ${c}`, killByName(c) === undefined)

// ---- the hook, as Claude Code runs it ---------------------------------------------------------------------------
const tmp = mkdtempSync(join(tmpdir(), "bashrules-"))
const fake = join(tmp, "plugin")
mkdirSync(join(fake, "sub-agents"), { recursive: true })
writeFileSync(join(fake, "sub-agents", "broken.md"), card('  bash:\n    "*": "allow"\n    git push: "deny"\n'))
const cfg = join(tmp, "cfg.yaml")
writeFileSync(cfg, "bash_rules_agents: [broken, nomap, gone]\n")
writeFileSync(join(fake, "sub-agents", "nomap.md"), card(""))
const run = (input: object | string, env: Record<string, string> = {}) => {
  const e: Record<string, string> = { ...(process.env as Record<string, string>), XDG_DATA_HOME: tmp, CLAUDE_PLUGIN_ROOT: root, ...env }
  if (!("ASD_BASH_RULES" in env)) delete e.ASD_BASH_RULES
  const p = Bun.spawnSync(["bun", "--no-install", join(root, "shared", "claude", "bash-rules.ts")], {
    stdin: new TextEncoder().encode(typeof input === "string" ? input : JSON.stringify(input)), env: e, stdout: "pipe", stderr: "pipe",
  })
  return { out: p.stdout.toString().trim(), code: p.exitCode }
}
const call = (command: string, extra: Record<string, unknown> = {}) =>
  ({ hook_event_name: "PreToolUse", session_id: "s1", cwd: tmp, tool_name: "Bash", tool_input: { command }, ...extra })
const IMPL = { agent_id: "a1", agent_type: "agentic-software-development:implementer" }
const STUB = { agent_id: "a2", agent_type: "stub-materialiser" }
const reason = (r: { out: string; code: number | null }) => {
  const o = r.out ? JSON.parse(r.out) : undefined
  return r.code === 0 && o?.hookSpecificOutput?.permissionDecision === "deny" ? String(o.hookSpecificOutput.permissionDecisionReason) : undefined
}
const r1 = reason(run(call("git -C wt push origin x", IMPL)))
check("hook: implementer git push is denied, naming the rule and the card", !!r1 && r1.includes("git push *") && r1.includes("sub-agents/implementer.md") && r1.includes("orchestrator"))
check("hook: implementer compound push is denied", !!reason(run(call("cd x && /usr/bin/git push", IMPL))))
check("hook: the plugin prefix is optional", !!reason(run(call("git push", { agent_id: "a1", agent_type: "implementer" }))))
const r2 = reason(run(call("git commit -m x", STUB)))
check("hook: stub-materialiser git commit is denied, naming what is allowed", !!r2 && r2.includes("git *") && r2.includes("`git diff*`") && r2.includes("`git status*`"))
check("hook: stub-materialiser git -C . reset --hard is denied", !!reason(run(call("git -C . reset --hard", STUB))))
check("control: implementer git status is allowed", run(call("git status", IMPL)).out === "")
check("control: implementer cargo test is allowed", run(call("cargo test -p x", IMPL)).out === "")
check("control: implementer commit message mentioning git push is allowed", run(call('git commit -m "git push later"', IMPL)).out === "")
check("control: stub-materialiser git diff and git status are allowed", run(call("git diff --stat", STUB)).out === "" && run(call("git -C x status --short", STUB)).out === "")
check("control: the main session (no agent_id) may push", run(call("git push")).out === "")
check("control: a non-plugin agent may push", run(call("git push", { agent_id: "a3", agent_type: "Explore" })).out === "")
check("control: a plugin agent outside bash_rules_agents may push", run(call("git push", { agent_id: "a4", agent_type: "agentic-software-development:reviewer" })).out === "")
check("control: an unknown agent type may push", run(call("git push", { agent_id: "a5", agent_type: "agentic-software-development:nonesuch" })).out === "")
check("control: a traversal in the agent type is ignored", run(call("git push", { agent_id: "a5", agent_type: "../../x" })).out === "")
check("control: ASD_BASH_RULES=0 allows it", run(call("git push", IMPL), { ASD_BASH_RULES: "0" }).out === "")
check("control: a non-Bash tool is allowed", run({ ...call("x", IMPL), tool_name: "Read", tool_input: { file_path: "/x" } }).out === "")
check("hook: unparseable input fails open", (() => { const r = run("not json"); return r.code === 0 && r.out === "" })())
const broken = reason(run(call("ls", { agent_id: "a6", agent_type: "broken" }), { CLAUDE_PLUGIN_ROOT: fake, CLAUDE_CONTEXT_GUARD_CONFIG: cfg }))
check("hook: a malformed bash map denies every call with the parse message", !!broken && broken.includes("cannot read") && broken.includes("sub-agents/broken.md") && broken.includes("git push"))
check("control: a card with no bash map is untouched", run(call("git push", { agent_id: "a7", agent_type: "nomap" }), { CLAUDE_PLUGIN_ROOT: fake, CLAUDE_CONTEXT_GUARD_CONFIG: cfg }).out === "")
check("config: an agent left out of bash_rules_agents is not enforced", run(call("git push", IMPL), { CLAUDE_CONTEXT_GUARD_CONFIG: cfg }).out === "")
check("control: a card that does not exist is untouched", run(call("git push", { agent_id: "a8", agent_type: "gone" }), { CLAUDE_PLUGIN_ROOT: fake, CLAUDE_CONTEXT_GUARD_CONFIG: cfg }).out === "")

// kill by name: every agent's call, main session included, in a repository the pipeline runs in.
const repo = join(tmp, "repo")
mkdirSync(join(repo, ".discovery"), { recursive: true })
mkdirSync(join(repo, "apps"), { recursive: true })
const git = (...a: string[]) => Bun.spawnSync(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", ...a], { stdout: "pipe", stderr: "pipe" })
git("init", "-q"), git("commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "init"), git("worktree", "add", "-q", "-b", "wt", join(tmp, "wt"))
const k1 = reason(run(call("pkill -f tsc", { cwd: repo, ...STUB })))
check("hook: a sub-agent's pkill is denied, naming the command and the way that passes", !!k1 && k1.includes("pkill -f tsc") && k1.includes("$!") && k1.includes("owner"))
check("hook: the main session's pkill is denied too", !!reason(run(call("pkill -f tsc", { cwd: join(repo, "apps") }))))
check("hook: a non-plugin agent's kill $(pgrep) is denied", !!reason(run(call("kill $(pgrep -f x)", { cwd: repo, agent_id: "a3", agent_type: "Explore" }))))
check("hook: a linked worktree without .discovery/ is guarded", !!reason(run(call("killall node", { cwd: join(tmp, "wt") }))))
check("control: kill of an own PID is allowed", run(call("kill $!", { cwd: repo, ...STUB })).out === "")
check("control: outside a pipeline repository pkill is allowed", run(call("pkill x")).out === "")
check("control: ASD_BASH_RULES=0 allows pkill", run(call("pkill x", { cwd: repo }), { ASD_BASH_RULES: "0" }).out === "")

if (fails.length) { for (const f of fails) console.log(`FAIL ${f}`); console.log(`${fails.length}/${n} failed`); process.exit(1) }
console.log(`PASS ${n} checks`)
