#!/usr/bin/env python3
"""A test author's files, checked alone before the wave is accepted.

A fault of the test file itself goes back to its author here, with no arbitration. Per file:

    gates     the compile, lint and format gates of the gates file (run_gates.py --round), after its
              `autofix:` line ran on the files. A red gate counts against a file only when its log
              names that file.
    test run  `--test-one` run through run_tests.py, on the stubs, each test judged on its own. A failure
              on the stub's placeholder or on an assertion is the wanted red; any other failure, a file
              that does not load or a run that does not finish is a set-up fault; a new or changed test
              that passes checks nothing (`--vacuous-ok` names the ones that may pass).

The test run is not done, and the file's line says so, when no `--test-one` command takes one file
(`{file}`, `{abs}` or `{stem}`), when the command cannot start (not found, or exit 126 or 127), or when the run prints no
test result and does not name the file.

Each faulty file's message is written to `<root>/.agent-staging/test-check/`, for its author. After
MAX_RETURNS returns of one file its fault is logged once and the file goes on to the later phases.

Usage:
    check_test_return.py --root X --base SHA [--test-file F[,F] ...] [--gates FILE]
        [--test-one 'CMD {file}'] [--stub-marker TEXT ...] [--vacuous-ok 'TEST=reason' ...]
        [--timeout SECONDS=600] [--log DOSSIER]
    check_test_return.py --selftest

With no `--test-file`, the TEST_PATHS of the staged payloads. Exit 0: every file accepted or passed on.
Exit 1: at least one file goes back to its author. Exit 2: unusable input.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import driver_common as dc  # noqa: E402
import run_gates  # noqa: E402
import run_tests  # noqa: E402
import strength_gate_prep as sg  # noqa: E402

MAX_RETURNS = 2
GATE_KINDS = "compile,lint,format"
STATE_DIR = os.path.join(".agent-staging", "test-check")
MESSAGE_LINES = 80
PLACEHOLDERS = ("{file}", "{abs}", "{stem}")


def stub_markers(root: str) -> list[str]:
    """Texts a failure holds when it reached a placeholder that `.agentic/stubs.json` names: the literal
    message of the placeholder up to its first `{`, or the class it constructs."""
    try:
        with open(os.path.join(root, ".agentic", "stubs.json"), encoding="utf-8") as fh:
            entries = json.load(fh)
        texts = [str(e.get("placeholder", "")) for e in entries.values()]
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for text in texts:
        out += [m.group(2).split("{")[0] for m in re.finditer(r"([\"'`])(.*?)\1", text)]
        out += [n for n in re.findall(r"\bnew\s+(\w+)", text) if n != "Error"]
    return [m.strip() for m in out if len(m.strip()) >= 4]


def naming_blocks(output: str, rel: str) -> list[str]:
    """The lines of a tool's output that name `rel` (by its path, a suffix of it or a path that ends in it),
    each with the indented or numbered lines under it."""
    base = os.path.basename(rel)
    token = re.compile(r"[\w./@+\[\]-]*(?<![\w-])" + re.escape(base) + r"(?![\w-])")

    def names(line: str) -> bool:
        for m in token.finditer(line):
            path = m.group(0)
            while path.startswith("./"):
                path = path[2:]
            if ("/" + rel).endswith("/" + path) or path.endswith("/" + rel):
                return True
        return False

    lines = sg.ANSI.sub("", output).splitlines()
    out: list[str] = []
    for i, line in enumerate(lines):
        if not names(line) or line in out:
            continue
        if line.lstrip().startswith("-->") and i and lines[i - 1].strip():
            out.append(lines[i - 1])
        out.append(line)
        for nxt in lines[i + 1:i + 12]:
            if not nxt.strip() or not (nxt[0].isspace() or nxt[0].isdigit() or nxt[0] == "|"):
                break
            out.append(nxt)
    return out


def run_checks(root: str, gates: str, files: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """({file: its gate faults}, notes about red gates that name no checked file)."""
    text = open(gates, encoding="utf-8").read()
    fix = run_gates.parse_autofix(text) or run_gates.profile_autofix(root)
    if fix:
        run_gates.run_gate(run_gates.autofix_command(fix, files), root, None, dict(os.environ))
    logs = tempfile.mkdtemp(prefix="asd-testcheck-gates-")
    rc, out = dc.script("run_gates.py", os.path.abspath(gates), "--root", root, "--round", "--round-kinds", GATE_KINDS,
                        "--log-dir", logs, cwd=root, timeout=3600)
    red = re.findall(r"^FAIL (\S+)", out, re.M)
    if rc != 0 and not red:
        raise dc.Surprise(f"run_gates.py exited {rc}: {' | '.join(dc.cap(out, 3))}")
    faults: dict[str, list[str]] = {}
    notes = []
    for name in red:
        name = name.rstrip(":")
        try:
            log = open(os.path.join(logs, name + ".log"), encoding="utf-8", errors="replace").read()
        except OSError:
            log = out
        hit = False
        for f in files:
            block = naming_blocks(log, f)
            if block:
                hit = True
                faults.setdefault(f, []).append(f"gate `{name}` is red:\n" + "\n".join(block[:20]))
        if not hit:
            notes.append(f"gate `{name}` is red and names no checked file (log: {os.path.join(logs, name + '.log')})")
    return faults, notes


def own_lines(output: str, name: str, names: list[str], rel: str) -> str:
    """The output without the result lines of other tests: `outcomes` matches a name as a substring, so
    `test_a` would take the failure of `test_a_more`, or of every test in `test_a.py`."""
    if rel.endswith(".py"):
        own = re.compile(rf"::{re.escape(name)}(?![\w])")
        return "\n".join(ln for ln in output.splitlines() if "::" not in ln or own.search(ln))
    longer = [o for o in names if o != name and name in o]
    return "\n".join(ln for ln in output.splitlines() if not any(o in ln for o in longer))


def run_one(root: str, base: str, template: str, rel: str, markers: list[str], allowed: dict[str, str],
            timeout: int) -> tuple[list[str], str, str]:
    """One file against the stubs: (its faults, why the run could not judge it or '', the tally)."""
    values = {"{file}": rel, "{abs}": os.path.join(root, rel), "{stem}": os.path.splitext(os.path.basename(rel))[0]}
    command = []
    for word in shlex.split(template):
        for key, value in values.items():
            word = word.replace(key, value)
        command.append(word)
    if not command or not (shutil.which(command[0]) or os.path.isfile(os.path.join(root, command[0]))):
        return [], f"the command cannot start: {' '.join(command)[:160]}", ""
    logp = os.path.join(tempfile.mkdtemp(prefix="asd-testcheck-"), "run.log")
    try:
        rc, digest = dc.script("run_tests.py", "--cwd", root, "--log", logp, "--vitest-json", "on", "--", *command,
                               cwd=root, timeout=timeout)
    except dc.Surprise as err:
        if "timed out" not in str(err):
            raise
        if not os.path.isfile(logp):   # run_tests.py opens the log once it holds a build slot
            return [], f"the run did not start in {timeout} s (no free build slot)", ""
        return [f"the run of this file did not finish in {timeout} s"], "", "time-out"
    text = sg.ANSI.sub("", open(logp, encoding="utf-8", errors="replace").read()) if os.path.isfile(logp) else ""
    if rc in (126, 127) or not os.path.isfile(logp):
        return [], f"the command cannot start (exit {rc}: {' '.join(dc.cap(text or digest, 2))[:160]})", ""

    def may_pass(name: str) -> bool:
        return any(key in name for key in allowed)

    def load_fault(detail: str) -> tuple[list[str], str, str]:
        return ["this file does not load:\n" + detail], "", "does not load"

    faults: list[str] = []
    data = run_tests.read_vitest_json(logp + ".vitest.json")
    if data is not None:
        j = sg.judge_vitest(data, root, [rel], markers, sg.unchanged_since(root, base, [rel]), {rel})
        if j["failed_to_load"]:
            return load_fault("\n".join(naming_blocks(text, rel)[:20]) or j["failed_to_load"][0][1])
        if j["no_result"]:
            return [], "the run printed no result for this file", ""
        faults += [f"set-up fault in `{n}`:\n{line}" for n, c, line in j["red"] if c == "setup"]
        faults += [f"passes against the stub, so it checks nothing of the member: `{n}`"
                   for n in j["passed_new"] if not may_pass(n)]
        wanted = sum(1 for _, c, _ in j["red"] if c in ("stub", "assert"))
        unjudged = sum(1 for _, c, _ in j["red"] if c == "unknown") + len(j["skipped"])
    else:
        names = sg.test_names(open(os.path.join(root, rel), encoding="utf-8", errors="replace").read())
        own = {n: own_lines(text, n, names, rel) for n in names}
        got = {n: run_tests.outcomes(own[n], [n])[n] for n in names}
        errored = [n for n in names if re.search(rf"^(?:ERROR \S+::{re.escape(n)}\b|\S+::{re.escape(n)}\S* ERROR\b)", own[n], re.M)]
        if not errored and all(o is None for o in got.values()):
            named = naming_blocks(text, rel)
            if rc == 0:
                return [], "the run printed no passed or failed test (all skipped, or no verbose flag)", ""
            if not named:
                return [], f"the run exited {rc} with no test result and does not name this file", ""
            return load_fault("\n".join(text.splitlines()[-30:]))
        old = sg.base_titles(root, base, [rel])[rel]
        wanted, unjudged = 0, 0
        for n in names:
            if n in errored or got[n] == "failed":
                body = sg.failure_text(text, n)
                kind = sg.classify_failure(body, markers)
                if n in errored and kind != "stub":   # a fixture that reaches the stub is the wanted red
                    kind = "setup"
                if kind == "setup":
                    faults.append(f"set-up fault in `{n}`:\n" + "\n".join(body.splitlines()[:15]))
                elif kind == "unknown":
                    unjudged += 1
                else:
                    wanted += 1
            elif got[n] == "ok":
                if n not in old and not may_pass(n):
                    faults.append(f"passes against the stub, so it checks nothing of the member: `{n}`")
            else:
                unjudged += 1
    tally = f"{wanted} red on the stub" + (f", {unjudged} not judged" if unjudged else "")
    return faults, "", tally


def message(rel: str, faults: list[str], on_stubs: bool) -> str:
    body = "\n\n".join(faults).splitlines()
    if len(body) > MESSAGE_LINES:
        body = body[:MESSAGE_LINES] + [f"(+{len(body) - MESSAGE_LINES} more lines)"]
    stubs = (" The members it calls are still stubs: a test must fail on the stub's `not implemented` placeholder or "
             "on its assertion, never earlier and never pass. If the contract gives a member no behaviour to "
             "implement, say so in your report.") if on_stubs else ""
    return (f"Your test file `{rel}` has faults of its own.{stubs} Fix this file only and keep what each test "
            "asserts about the contract.\n\n" + "\n".join(body) + "\n")


def read_state(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def check(args: argparse.Namespace) -> int:
    root = os.path.abspath(args.root)
    if dc.git(root, "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}")[0] != 0:
        raise dc.Surprise(f"--base {args.base} is not a commit of {root}")
    given = [p for item in args.test_file for p in item.split(",") if p] or dc.derive_test_paths(root)
    files = [os.path.relpath(os.path.join(root, f), root) for f in sg.test_files(root, given)]
    absent = [p for p in given if not os.path.exists(os.path.join(root, p))]
    if absent or not files:
        raise dc.Surprise("no test file to check" if not absent else f"test file not found: {', '.join(absent)}")
    allowed: dict[str, str] = {}
    for item in args.vacuous_ok:
        name, _, why = item.partition("=")
        if not name.strip() or not why.strip():
            raise dc.Surprise("--vacuous-ok needs TEST=reason")
        allowed[name.strip()] = why.strip()
    faults: dict[str, list[str]] = {}
    notes: list[str] = []
    if args.gates:
        faults, notes = run_checks(root, args.gates, files)
    else:
        notes.append("no --gates: lint, format and types not checked")
    markers = list(args.stub_marker) + stub_markers(root)
    single = args.test_one if args.test_one and any(p in args.test_one for p in PLACEHOLDERS) else ""
    state_path = os.path.join(root, STATE_DIR, "returns.json")
    state = read_state(state_path)
    returned = 0
    log_lines = []
    for rel in files:
        mine = faults.get(rel, [])
        is_test = sg.JS_TEST_FILE.search(rel) or sg.test_names(open(os.path.join(root, rel), encoding="utf-8", errors="replace").read())
        if not is_test:
            tally = "no test in it: gates only"
        elif not single:
            tally = "test run not done, no command runs one file: gates only"
        else:
            run_faults, why, tally = run_one(root, args.base, single, rel, markers, allowed, args.timeout)
            mine = mine + run_faults
            if why:
                tally = f"test run not done, {why}: gates only"
        if not mine:
            state.pop(rel, None)
            print(f"TEST-CHECK: {rel} — accepted ({tally})")
            continue
        seen = state.setdefault(rel, {"returns": 0, "logged": False})
        first = next((ln.strip() for ln in "\n".join(mine).splitlines() if ln.strip()), "")[:160]
        path = os.path.join(root, STATE_DIR, re.sub(r"[^\w.-]+", "_", rel) + ".txt")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(message(rel, mine, bool(single)))
        if seen["returns"] < MAX_RETURNS:
            seen["returns"] += 1
            returned += 1
            print(f"TEST-CHECK: {rel} — RETURN {seen['returns']} of {MAX_RETURNS}: {len(mine)} fault(s), {first}")
            print(f"  message for its author: {path}")
        else:
            print(f"TEST-CHECK: {rel} — passed on after {MAX_RETURNS} returns: {len(mine)} fault(s), {first}")
            if not seen["logged"]:
                log_lines.append(f"TEST-FAULT: {rel} — passed on after {MAX_RETURNS} returns: {first}")
                seen["logged"] = bool(args.log)
    for note in notes:
        print("TEST-CHECK: " + note)
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    for line in log_lines:
        if args.log:
            import dossier_edit
            print(dossier_edit.log_or_say(args.log, [line]))
        else:
            print(line)
    return 1 if returned else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root", help="X, the build worktree that holds the authors' files on the stubs")
    ap.add_argument("--base", help="the commit the authors wrote against (the contract commit)")
    ap.add_argument("--test-file", action="append", default=[], help="a file or folder an author wrote (repeatable, comma list)")
    ap.add_argument("--gates", help="the gates file of the round check")
    ap.add_argument("--test-one", help="the command that runs one test file: {file}, {abs} or {stem} names it")
    ap.add_argument("--stub-marker", action="append", default=[], metavar="TEXT", help="a placeholder text of the stubs")
    ap.add_argument("--vacuous-ok", action="append", default=[], metavar="TEST=REASON",
                    help="a test that may pass on the stubs, with why (repeatable; TEST is part of its name)")
    ap.add_argument("--timeout", type=int, default=600, help="seconds for one file's run")
    ap.add_argument("--log", metavar="DOSSIER", help="append the TEST-FAULT line of a passed-on file")
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()
    if not (args.root and args.base):
        ap.error("--root and --base are required")
    try:
        return check(args)
    except (dc.Surprise, run_gates.GateFileError, OSError) as err:
        print(f"check_test_return: {err}", file=sys.stderr)
        return dc.EXIT_SURPRISE


# -------------------------------------------------------------------- selftest

# A stand-in test runner: it imports the file and runs its tests, printing pytest's verbose shapes.
RUNNER = '''import importlib.util, sys
rel = sys.argv[1]
sys.path.insert(0, ".")
spec = importlib.util.spec_from_file_location("t", rel)
mod = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(mod)
except Exception as err:
    print(f"ERROR {rel} - {type(err).__name__}: {err}")
    sys.exit(2)
bad = 0
for name, fixture in [(n, f) for n, f in vars(mod).items() if n.startswith("fixture_")]:
    try:
        fixture()
    except BaseException as err:
        print(f"{rel}::test_built ERROR\\n___ ERROR at setup of test_built ___\\nE   {type(err).__name__}: {err}")
        sys.exit(1)
for name in [n for n in dir(mod) if n.startswith("test_")]:
    try:
        getattr(mod, name)()
        print(f"{rel}::{name} PASSED")
    except BaseException as err:
        bad = 1
        print(f"{rel}::{name} FAILED\\n___ {name} ___\\nE   {type(err).__name__}: {err}")
sys.exit(bad)
'''


def selftest() -> int:
    os.environ["ASD_BUILD_SLOTS"] = "0"  # a selftest never waits on, or takes, a real host build slot
    c = dc.Checker("check_test_return")
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.realpath(os.path.join(tmp, "x"))
        dc.fixture_repo(root)
        dc.fixture_write(root, "runner.py", RUNNER)
        dc.fixture_write(root, ".gitignore", "__pycache__/\n.agent-staging/\n")
        dc.fixture_write(root, "stub.py", "def total(x):\n    raise NotImplementedError\n")
        base = dc.fixture_commit(root, "tests/test_old.py", "def test_kept():\n    pass\n", "stubs")
        head = "from stub import total\n\n"
        red = head + "def test_total():\n    assert total(1) == 1\n"
        dossier = os.path.join(tmp, "W-001-x.md")
        dc.fixture_write(tmp, "W-001-x.md", "---\nid: W-001\n---\n\n# T\n\n## Build log\n\n- first\n")
        dc.fixture_write(tmp, "gates.txt", "lint: ! grep -Hn LINTBAD tests/*.py [kind: lint]\nunit: false [kind: test]\n")
        one = f"{sys.executable} runner.py {{file}}"

        def call(rel: str, text: str | None = None, *extra: str, test_one: str | None = one) -> tuple[int, str]:
            if text is not None:
                dc.fixture_write(root, rel, text)
            argv = ["--root", root, "--base", base, "--test-file", rel, "--log", dossier, *extra]
            if test_one:
                argv += ["--test-one", test_one]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(argv)
            return rc, buf.getvalue()

        def said(rel: str) -> str:
            path = os.path.join(root, STATE_DIR, re.sub(r"[^\w.-]+", "_", rel) + ".txt")
            return open(path, encoding="utf-8").read() if os.path.isfile(path) else ""

        gates = ("--gates", os.path.join(tmp, "gates.txt"))
        rc, out = call("tests/test_red.py", red, *gates)
        c("a test that fails on the placeholder is accepted", rc == 0 and "accepted (1 red on the stub)" in out)

        rc, out = call("tests/test_import.py", "from stub import nothing\n\ndef test_a():\n    nothing()\n")
        c("an import error returns the file, with the runner's text",
          rc == 1 and "RETURN 1 of 2" in out and "ImportError" in said("tests/test_import.py"))

        rc, out = call("tests/test_setup.py", head + "def test_a():\n    fixture = {}['missing']\n    total(fixture)\n")
        c("a set-up error before the call returns the file", rc == 1 and "set-up fault in `test_a`" in said("tests/test_setup.py"))

        rc, out = call("tests/test_fx.py", head + "def fixture_built():\n    total(1)\n\ndef test_built():\n    pass\n")
        c("a fixture that reaches the stub is the wanted red", rc == 0 and "1 red on the stub" in out)
        rc, out = call("tests/test_fx2.py", head + "def fixture_built():\n    {}['gone']\n\ndef test_built():\n    pass\n")
        c("a fixture that fails before the stub returns the file", rc == 1 and "set-up fault in `test_built`" in said("tests/test_fx2.py"))

        more = head + "def test_a():\n    assert total\n\ndef test_a_more():\n    total(1)\n"
        rc, out = call("tests/test_prefix.py", more)
        c("a longer test's failure does not hide a pass", rc == 1 and "passes against the stub" in said("tests/test_prefix.py"))
        rc, out = call("tests/test_total.py", head + "def test_total():\n    assert total\n\ndef test_other():\n    total(1)\n")
        c("a test named like its file is judged by its own line", rc == 1 and "`test_total`" in said("tests/test_total.py"))

        c("a `-->` location keeps the line above it", naming_blocks("error[E1]: bad type\n  --> tests/a.rs:3:5\n   |\n", "tests/a.rs")[0]
          == "error[E1]: bad type")

        empty = head + "def test_nothing():\n    assert total is not None\n"
        rc, out = call("tests/test_pass.py", empty)
        c("a test that passes on the stub returns the file", rc == 1 and "passes against the stub" in said("tests/test_pass.py"))
        rc, out = call("tests/test_pass.py", None, "--vacuous-ok", "test_nothing=the member only exists")
        c("--vacuous-ok with a reason accepts it", rc == 0 and "accepted" in out)
        rc, out = call("tests/test_old.py")
        c("a passing test that was there before is not a fault", rc == 0 and "accepted" in out)

        results = [call("tests/test_cap.py", empty) for _ in range(4)]
        c("a file goes back at most two times", [r[0] for r in results] == [1, 1, 0, 0]
          and "RETURN 2 of 2" in results[1][1] and "passed on after 2 returns" in results[2][1])
        log = open(dossier, encoding="utf-8").read()
        c("the passed-on fault is logged once", log.count("TEST-FAULT: tests/test_cap.py") == 1 and "ARBITRATION" not in log)

        rc, out = call("tests/test_lint.py", red + "# LINTBAD\n", *gates)
        c("a lint gate that names the file returns it", rc == 1 and "gate `lint` is red" in said("tests/test_lint.py"))
        rc, out = call("tests/test_red.py", None, *gates)
        c("a red gate that names another file is not this file's fault", rc == 0 and "names no checked file" in out)

        for label, command, why in (
                ("no command", None, "no command runs one file"),
                ("a command with no placeholder", f"{sys.executable} runner.py", "no command runs one file"),
                ("a command that cannot start", "no-such-runner {file}", "cannot start"),
                ("a runner that prints nothing about the file", "false {stem}", "does not name this file")):
            rc, out = call("tests/test_single.py", red, test_one=command)
            c(f"{label}: gates only, and the line says so", rc == 0 and why in out and "gates only" in out)
        rc, out = call("tests/test_single.py", red + "# LINTBAD\n", *gates, test_one=None)
        c("with no single-file run, lint still returns the file", rc == 1 and "RETURN 1 of 2" in out)
        c("its message says nothing about stubs", "still stubs" not in said("tests/test_single.py")
          and "still stubs" in said("tests/test_setup.py"))

        import build_slots
        os.environ.update(ASD_BUILD_SLOTS="1", ASD_BUILD_SLOT_DIR=os.path.join(tmp, "slots"))
        with build_slots.slot("selftest", count=1):
            rc, out = call("tests/test_wait.py", red, "--timeout", "2")
        os.environ.pop("ASD_BUILD_SLOT_DIR")
        os.environ["ASD_BUILD_SLOTS"] = "0"
        c("a run that waited for a build slot is not the file's fault", rc == 0 and "did not start" in out)

        # Vitest: the verdict comes from the JSON results file, so a stand-in `vitest` writes one.
        def case(title: str, status: str, msg: str = "") -> dict:
            return {"title": title, "status": status, "ancestorTitles": [], "failureMessages": [msg] if msg else []}

        def vitest(results: list[dict], status: str = "passed", msg: str = "") -> tuple[int, str]:
            suite = {"name": os.path.join(root, "web/a.spec.ts"), "status": status, "message": msg,
                     "assertionResults": results}
            dc.fixture_write(tmp, "vitest", f"#!{sys.executable}\nimport sys\n"
                             "out = [a.split('=', 1)[1] for a in sys.argv if a.startswith('--outputFile.json=')][0]\n"
                             f"open(out, 'w').write({json.dumps({'testResults': [suite]})!r})\nsys.exit(1)\n")
            os.chmod(os.path.join(tmp, "vitest"), 0o755)
            return call("web/a.spec.ts", "it('a', () => {})\n", test_one=f"{os.path.join(tmp, 'vitest')} run {{file}}")

        rc, out = vitest([case("a", "failed", 'Error: not implemented: total')])
        c("vitest: a failure on the placeholder is accepted", rc == 0 and "1 red on the stub" in out)
        rc, out = vitest([case("a", "failed", "TypeError: x is not a function"), case("b", "passed")])
        c("vitest: a set-up error and a pass on the stub are both faults", rc == 1 and "2 fault(s)" in out)
        rc, out = vitest([], "failed", "Cannot find module './gone'")
        c("vitest: a file that does not load returns", rc == 1 and "does not load" in said("web/a.spec.ts"))

        dc.fixture_write(root, ".agentic/stubs.json", '{"python": {"placeholder": "raise Unbuilt(\\"later: {name}\\")"}}')
        c("the repository's placeholder is read", stub_markers(root) == ["later:"])
    return c.report()


if __name__ == "__main__":
    sys.exit(main())
