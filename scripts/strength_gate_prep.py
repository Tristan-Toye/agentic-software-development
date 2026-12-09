#!/usr/bin/env python3
"""Phase 5's test-strength gate, prepared in one call: the evidence Opus needs
to rule on vacuous tests. The audit and the ruling stay with Opus.

Steps (independent; one failing does not stop the next):

    scope      every path in X's working tree is a named `--test-path` (or the
               pending `.agent-staging/`, reported); uncommitted test paths are
               listed, because the commit goes through gate_commit.py by hand
    coverage   every `PROMISE_CHECKLIST` member (`.discovery/checklists/<ID>.md`,
               the file build_records.py wrote at Phase 3) appears in the unit
               author's `--report`; the ones that do not are listed. A repository's
               own coverage script runs as given with `--coverage-cmd` and its exit
               code and tail are the evidence (read its --help first)
    weak       the weak-pattern flags over the named test files — `is_some(`,
               `is_ok(`, `len() > 0`, a bare `assert!`/`assert`, `toBeTruthy()`
               — as file:line hits. A sampling guide, never a gate
    red-run    the new tests run on the stubs through run_tests.py (`--test-cmd`),
               and every test found in the named files is judged one at a time
               from the run's log (run_tests.outcomes): `failed` is the wanted
               red; `ok` is a vacuous candidate; no result line is unjudged
               (a collection or compile error leaves every test there). A failure
               count is never the judgement. Each failed test's failure text is
               classed `stub` (it reached the placeholder: "not implemented",
               NotImplementedException/Error, or a `--stub-marker TEXT`), `assert`
               (it reached a real comparison), `setup` (a panic or exception that
               is neither: a fixture the database rejects, a literal the parser
               refuses, a missing env) or `unknown` (no text found). `stub` and
               `assert` are the wanted red; every `setup` test is a finding,
               printed `RED-RUN-SETUP: <test> — <line>`: its red proves nothing
               about the stub, so it goes back to its author

It never routes a vacuous test, never audits the checklist index and never
re-spawns an author: it lists what the audit should read. The failing tests
print with their first assertion line so Opus can ask "fails for the right
reason?".

Usage:
    ASD_DRIVER_STRENGTH_GATE_PREP=on python3 strength_gate_prep.py --dossier W-014 \\
        --worktree X --test-path tests/unit/test_flush.py ... --report unit-report.md \\
        --test-cmd 'cargo test -p flush' [--coverage-cmd 'python3 tools/check_promise_coverage.py ...'] [--stub-marker TEXT ...] [--log DOSSIER_FILE]

Exit 0 clean (every test red, nothing uncovered, no weak flag), 1 findings, 2 surprise.
Modes and the evidence file: see driver_common.py.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import driver_common as dc  # noqa: E402
import merge_packages as mp  # noqa: E402

WEAK = [
    ("is_some", re.compile(r"\bis_some\(")),
    ("is_ok", re.compile(r"\bis_ok\(")),
    ("len>0", re.compile(r"len\(\)?\s*>\s*0|\.length\s*>\s*0|len\([^)]*\)\s*>\s*0")),
    ("bare-assert", re.compile(r"^\s*assert!\([^=<>!]*\)\s*;?\s*$|^\s*assert\s+[\w.\[\]()]+\s*$")),
    ("truthy", re.compile(r"toBeTruthy\(\)|toBeDefined\(\)|\.Should\(\)\.NotBeNull\(\)")),
]
TEST_ATTR = re.compile(r"^\s*(#\[(?:\w+::)?test\b|\[(Fact|Theory|Test|TestMethod)\b)")


def test_files(wt: str, paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        full = os.path.join(wt, p)
        if os.path.isdir(full):
            for base, _, names in os.walk(full):
                out += [os.path.relpath(os.path.join(base, n), wt) for n in sorted(names)]
        elif os.path.isfile(full):
            out.append(p)
    return out


def test_names(text: str) -> list[str]:
    """Test names by the common shapes: python `def test_x`, rust/C# attribute then
    the next fn/method, JS it('x')/test('x'). Names a log can be searched for."""
    names: list[str] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"\s*(?:async\s+)?def (test\w*)\(", line)
        if m:
            names.append(m.group(1))
        elif TEST_ATTR.match(line):
            for nxt in lines[i + 1:i + 6]:
                n = re.search(r"\b(?:fn|void|Task)\s+(\w+)\s*\(|\bpublic\s+[\w<>\[\]]+\s+(\w+)\s*\(", nxt)
                if n:
                    names.append(n.group(1) or n.group(2))
                    break
        else:
            j = re.match(r"\s*(?:it|test)\(\s*['\"](.+?)['\"]", line)
            if j:
                names.append(j.group(1))
    return list(dict.fromkeys(names))


def weak_hits(wt: str, files: list[str]) -> list[str]:
    hits = []
    for f in files:
        try:
            lines = open(os.path.join(wt, f), encoding="utf-8", errors="replace").read().splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, 1):
            for label, rx in WEAK:
                if rx.search(line):
                    hits.append(f"{f}:{n} [{label}] {line.strip()[:100]}")
    return hits


STUB_RE = re.compile(r"not (?:yet )?implemented|NotImplementedException|NotImplementedError", re.I)
ASSERT_RE = re.compile(
    r"assertion|\bleft:|\bright:|\bExpected\b|\bActual\b|AssertionError|\bAssert\.\w+|^\s*E?\s*assert\b|"
    r"DID NOT RAISE|did not panic|did not throw|but was\b|Should(?:ly)?\b.*\b(?:be|have)\b|\.Should\(\)",
    re.I | re.M)
RESULT_HEAD = re.compile(r"^\s*(?:\S+ \[(?:FAIL|PASS|SKIP)\]|(?:Failed|failed|Passed|passed|Skipped|skipped) \S+ [(\[][^)\]]*[)\]])\s*$")


def _named(header: str, name: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", header) is not None


def failure_text(log: str, name: str) -> str:
    """The failure text the log holds for one test: a libtest `---- NAME stdout ----` or nextest
    `--- STDERR: ... NAME ---` block, a pytest `___ NAME ___` section (its `E ` lines), or the indented
    lines under an xUnit `NAME [FAIL]` / VSTest `Failed NAME [ms]` / Testing.Platform `failed NAME (ms)`
    header (up to its `Stack Trace:`). Empty when none is found."""
    log = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", log)
    lines = log.splitlines()
    for i, ln in enumerate(lines):
        rust = re.match(r"^-{3,4} (?:STDERR:|STDOUT:)?\s*(.*?) (?:stdout )?-{3,4}$", ln)
        if rust and _named(rust.group(1), name):
            out = []
            for nxt in lines[i + 1:]:
                if re.match(r"^(?:-{3,4} |failures:|-{6,})", nxt) or nxt.startswith("stack backtrace"):
                    break
                out.append(nxt)
            return "\n".join(out).strip()
        py = re.match(r"^_{2,} (\S+(?: \S+)*?) _{2,}$", ln)
        if py and _named(py.group(1), name):
            block = []
            for nxt in lines[i + 1:]:
                if re.match(r"^_{2,} .* _{2,}$", nxt) or re.match(r"^={3,}", nxt):
                    break
                block.append(nxt)
            errs = [b for b in block if b.startswith("E ")]
            return "\n".join(e[1:].strip() for e in errs) if errs else "\n".join(block).strip()
        if RESULT_HEAD.match(ln) and re.match(r"^\s*(?:\S+ \[FAIL\]|[Ff]ailed )", ln) and _named(ln, name):
            out = []
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    if out:
                        break
                    continue
                if not nxt[0].isspace() or RESULT_HEAD.match(nxt) or nxt.strip().startswith("Stack Trace"):
                    break
                out.append(nxt.strip())
            return "\n".join(out).strip()
    return ""


def classify_failure(text: str, markers: list[str] | None = None) -> str:
    """`stub`, `assert`, `setup` or `unknown` for one failure text. A text holding both a stub placeholder
    and anything else is `stub`: the test reached the stub, whatever else the log says."""
    if not text.strip():
        return "unknown"
    if STUB_RE.search(text) or any(m and m.lower() in text.lower() for m in (markers or [])):
        return "stub"
    if ASSERT_RE.search(text):
        return "assert"
    return "setup"


def failure_line(text: str) -> str:
    """The one line to show for a failure text: the panic message (not the `panicked at` location line)
    or the first message line."""
    keep = [l.strip() for l in text.splitlines()
            if l.strip() and not l.strip().startswith(("note:", "Error Message:", "Stack Trace:", "stack backtrace"))]
    if keep and keep[0].startswith("thread ") and "panicked at" in keep[0]:
        inline = keep[0].split("panicked at", 1)[1]
        keep = keep[1:] or [inline]
    return (keep[0] if keep else "")[:160]


def classify_red(log: str, red: list[str], markers: list[str]) -> dict[str, tuple[str, str]]:
    """test -> (class, failure line) for each failed test."""
    out = {}
    for n in red:
        t = failure_text(log, n)
        out[n] = (classify_failure(t, markers), failure_line(t))
    return out


def step_scope(d: dc.Driver, wt: str, test_paths: list[str]) -> None:
    st = dc.worktree_state(wt)
    if st["operation"]:
        raise dc.Surprise(f"{wt} is mid-operation ({', '.join(st['operation'])})")
    changed = [ln[3:].strip().split(" -> ")[-1] for ln in st["tracked_changes"] + st["untracked"]]
    # the orchestrator's own records (.agent-staging payloads, the live dossier and checklists under .discovery/)
    # change while tests are written; they are not test-author output
    staging = [p for p in changed if p.startswith((".agent-staging", ".discovery/"))]
    outside = [p for p in changed if p not in staging and not mp.inside(p, test_paths)]
    uncommitted_tests = [p for p in changed if p not in staging and mp.inside(p, test_paths)]
    d.facts["uncommitted_test_paths"] = uncommitted_tests[:30]
    d.facts["outside_test_paths"] = outside[:30]
    problems = []
    if outside:
        problems.append(f"{len(outside)} path(s) outside the named TEST_PATHS: {', '.join(outside[:5])}")
    if staging:
        problems.append(".agent-staging/ still present (delete before the commit)")
    if uncommitted_tests:
        problems.append(f"{len(uncommitted_tests)} test path(s) not committed yet (gate_commit.py)")
    d.step("scope", "finding" if problems else "ok", "; ".join(problems) or "working tree holds only committed work")
    for pr in problems:
        d.finding("scope: " + pr)


def step_coverage(d: dc.Driver, args, wt: str) -> None:
    sys.path.insert(0, dc.SCRIPTS)
    import build_records

    live = dc.resolve_dossier(args.root, args.dossier, required=False, also=(wt,))
    cl = dc.find_checklist(args.dossier, live and dc.dossier_tree(live), wt, args.root)
    if args.report:
        if not os.path.isfile(cl):
            raise dc.Surprise(f"checklist file not found: {cl}")
        if not os.path.isfile(args.report):
            raise dc.Surprise(f"--report file not found: {args.report}")
        members = build_records.checklist_members(open(cl, encoding="utf-8").read())
        report = open(args.report, encoding="utf-8", errors="replace").read()
        missing = [m for m in members if m not in report]
        d.facts["checklist_members"] = len(members)
        d.facts["uncovered_in_report"] = missing
        if missing:
            d.step("coverage", "finding", f"{len(missing)} of {len(members)} checklist member(s) absent from the report")
            d.finding("uncovered checklist members: " + ", ".join(missing[:8]))
        else:
            d.step("coverage", "ok", f"all {len(members)} members named in the report (the report's own claim; the audit reads the tests)")
    else:
        d.step("coverage", "skipped", "no --report given")
    if args.coverage_cmd:
        rc, out = dc.sh(shlex.split(args.coverage_cmd), cwd=wt, timeout=600)
        d.facts["coverage_cmd"] = {"exit": rc, "tail": dc.cap(out, 6)}
        d.step("coverage-cmd", "ok" if rc == 0 else "finding", f"exit {rc}: " + (dc.cap(out, 1) or [""])[-1])
        if rc != 0:
            d.finding(f"the repository's coverage script exited {rc} (read its output, not just the exit)")


def step_red_run(d: dc.Driver, args, wt: str, files: list[str]) -> None:
    if not args.test_cmd:
        d.step("red-run", "skipped", "no --test-cmd given")
        return
    sys.path.insert(0, dc.SCRIPTS)
    import run_tests

    names: dict[str, list[str]] = {}
    for f in files:
        for n in test_names(open(os.path.join(wt, f), encoding="utf-8", errors="replace").read()):
            names.setdefault(n, []).append(f)
    logp = os.path.join(tempfile.mkdtemp(prefix="asd-redrun-"), "red-run.log")
    rc, digest = dc.script("run_tests.py", "--cwd", wt, "--log", logp, "--", *shlex.split(args.test_cmd), cwd=wt, timeout=3600)
    if not os.path.isfile(logp):
        raise dc.Surprise(f"run_tests.py left no log at {logp} (exit {rc}): {' | '.join(dc.cap(digest, 3))}")
    text = open(logp, encoding="utf-8", errors="replace").read()
    parser, totals, fails = run_tests.parse_log(text)
    got = run_tests.outcomes(text, list(names)) if names else {}
    red = [n for n, o in got.items() if o == "failed"]
    vacuous = [n for n, o in got.items() if o == "ok"]
    unjudged = [n for n, o in got.items() if o is None]
    first = {f.name: (f.detail[0] if f.detail else "") for f in fails}
    classes = classify_red(text, red, args.stub_marker or [])
    counts = {k: sum(1 for c, _ in classes.values() if c == k) for k in ("stub", "assert", "setup", "unknown")}
    bad = [(n, c, ln) for n, (c, ln) in classes.items() if c in ("setup", "unknown")]
    d.facts["red_run"] = {
        "log": logp, "exit": rc, "parser": parser or "none", "tests_found": len(names),
        "red": red[:40], "passed_on_stub": vacuous[:40], "no_result_line": unjudged[:40],
        "failing_first_line": {k: v[:140] for k, v in list(first.items())[:25]},
        "failure_classes": counts, "setup_or_unknown": {n: f"{c}: {ln}" for n, c, ln in bad[:40]},
    }
    clean = not vacuous and not unjudged and not any(c == "setup" for c, _ in classes.values()) and names
    d.step("red-run", "ok" if clean else "finding",
           f"{len(names)} test(s) found; {len(red)} red ({counts['stub']} stub, {counts['assert']} assert, "
           f"{counts['setup']} setup, {counts['unknown']} unknown), {len(vacuous)} passed on the stub, {len(unjudged)} unjudged; full log {logp}")
    for n, c, ln in bad:
        if c == "setup":
            d.finding(f"RED-RUN-SETUP: {n} \u2014 {ln}")
        else:
            d.step("red-run-unknown", "ok", f"RED-RUN-SETUP: {n} \u2014 {ln or 'no failure text found'}")
    if not names:
        d.finding("no test names found in the named files — judge the run by hand")
    if vacuous:
        d.finding("passed against the stubs (vacuous candidates): " + ", ".join(vacuous[:8]))
    if unjudged:
        why = " (the run printed no per-test lines: a compile or collection error?)" if rc != 0 and not totals.passed and not totals.failed else ""
        d.finding(f"{len(unjudged)} test(s) have no result line{why}: " + ", ".join(unjudged[:6]))


def run(d: dc.Driver, args) -> int:
    args.worktree = args.worktree or dc.toplevel(os.getcwd())   # run from X, the build worktree, it is the default
    if not args.worktree:
        raise dc.Surprise("--worktree is required: the working directory is not inside a git work tree")
    wt = os.path.abspath(args.worktree)
    if not args.test_path:
        # no --test-path: the TEST_PATHS of the staged test-author payloads (.agent-staging/payloads/*.md)
        args.test_path = dc.derive_test_paths(wt)
        if args.test_path:
            d.facts["derived_test_paths"] = list(args.test_path)
    if not args.dossier or args.dossier == "none":
        raise dc.Surprise("--dossier is required (none given, and none derivable from the staged payloads or the branch name)")
    if not args.test_path:
        # the staged payloads are gone once the waves are over: fall back on the criteria owners the dossier names
        args.test_path = dc.derive_test_paths_from_dossier(args.root, args.dossier, wt)
        if args.test_path:
            d.facts["derived_test_paths"] = list(args.test_path)
            d.facts["test_paths_from"] = "the dossier's criteria owners (no staged payload)"
    if not args.test_path:
        raise dc.Surprise("at least one --test-path is required, and none could be derived from the TEST_PATHS of "
                          f"{os.path.join(wt, '.agent-staging', 'payloads')} or the owners of the dossier's criteria")
    files = test_files(wt, args.test_path)
    if not files:
        raise dc.Surprise("none of the --test-path entries exists in the worktree")
    d.facts["test_files"] = files[:40]
    step_scope(d, wt, args.test_path)
    step_coverage(d, args, wt)
    hits = weak_hits(wt, files)
    d.facts["weak_hits"] = hits[:40]
    d.step("weak", "finding" if hits else "ok", f"{len(hits)} flag(s) over {len(files)} file(s) (a reading guide; a clean grep proves nothing)")
    if hits:
        d.finding(f"weak-pattern flags: {len(hits)}; first {hits[0]}")
    step_red_run(d, args, wt, files)
    d.summary = f"strength gate prep: {len(d.findings)} finding(s) over {len(files)} test file(s)"
    return 1 if d.findings else 0


def build_parser(ap) -> None:
    ap.add_argument("--worktree", help="X, the build worktree holding the committed tests on stubs")
    ap.add_argument("--test-path", action="append", default=[], help="a TEST_PATHS entry (file or directory; repeatable)")
    ap.add_argument("--report", help="the unit author's report (names the checklist members it covers)")
    ap.add_argument("--test-cmd", help="the command that runs the new tests only, on the stubs")
    ap.add_argument("--stub-marker", action="append", default=[], metavar="TEXT",
                    help="a placeholder text of the repository's own stubs (repeatable); a failure containing it is class `stub`")
    ap.add_argument("--coverage-cmd", help="the repository's own promise-coverage command, run as given")


def selftest() -> int:
    import tempfile as tf

    c = dc.Checker("strength_gate_prep")
    src = ("#[test]\nfn good_one() {\n    assert_eq!(f(), 3);\n}\n#[test]\nfn vacuous_one() {\n    assert!(f().is_some());\n}\n"
           "def test_py():\n    assert x\n")
    c("test names found for rust and python", test_names(src) == ["good_one", "vacuous_one", "test_py"])
    c("js it() names", test_names("it('does a thing', () => {})\n") == ["does a thing"])
    rust = ("failures:\n\n---- t::stubbed stdout ----\nthread 't::stubbed' panicked at src/lib.rs:4:5:\nnot implemented\nnote: run with `RUST_BACKTRACE=1`\n\n"
            "---- t::cmp stdout ----\nthread 't::cmp' panicked at tests/t.rs:9:5:\nassertion `left == right` failed\n  left: 1\n right: 2\n\n"
            "---- t::parse stdout ----\nthread 't::parse' panicked at tests/t.rs:3:30:\ncalled `Result::unwrap()` on an `Err` value: ParseError(\"bad id\")\n\n"
            "---- t::todo stdout ----\nthread 't::todo' panicked at src/lib.rs:8:5:\nnot yet implemented: later\n\nfailures:\n    t::cmp\n")
    c("rust: placeholder is stub", classify_red(rust, ["t::stubbed", "t::todo"], []) == {"t::stubbed": ("stub", "not implemented"), "t::todo": ("stub", "not yet implemented: later")})
    c("rust: assertion is assert", classify_red(rust, ["t::cmp"], [])["t::cmp"][0] == "assert")
    c("rust: unwrap on Err is setup, with the message line", classify_red(rust, ["t::parse"], [])["t::parse"] == ("setup", "called `Result::unwrap()` on an `Err` value: ParseError(\"bad id\")"))
    nextest = "--- STDERR:              c::bin t::db ---\nthread 't::db' panicked at tests/t.rs:3:5:\nconstraint violation\n------------\n"
    c("nextest block read", classify_red(nextest, ["t::db"], [])["t::db"][0] == "setup")
    py = ("____ test_a ____\n\n    def test_a():\n>       x()\nE       NotImplementedError\n\n____ test_b ____\nE       assert 1 == 2\n"
          "____ test_c ____\nE       FileNotFoundError: [Errno 2] no such file\n=== short test summary ===\n")
    c("pytest: stub, assert, setup", [classify_red(py, [n], [])[n][0] for n in ("test_a", "test_b", "test_c")] == ["stub", "assert", "setup"])
    cs = ("  Ns.C.Stubbed [FAIL]\n    System.NotImplementedException : The method is not implemented.\n    Stack Trace:\n      at X.Assert()\n"
          "  Ns.C.Cmp [FAIL]\n    Assert.Equal() Failure\n    Expected: 3\n    Actual:   4\n"
          "  Ns.C.Db [FAIL]\n    Npgsql.PostgresException : 23503: violates foreign key\n")
    c("xunit: stub, assert, setup", [classify_red(cs, [n], [])[n][0] for n in ("Ns.C.Stubbed", "Ns.C.Cmp", "Ns.C.Db")] == ["stub", "assert", "setup"])
    vs = "  Failed Ns.C.Env [3 ms]\n  Error Message:\n   System.InvalidOperationException : missing env DB_URL\n  Stack Trace:\n     at x\n"
    c("vstest: error message line", classify_red(vs, ["Ns.C.Env"], [])["Ns.C.Env"] == ("setup", "System.InvalidOperationException : missing env DB_URL"))
    c("no text is unknown", classify_failure("") == "unknown" and failure_text("nothing here", "t") == "")
    c("both stub and setup text prefers stub", classify_failure("connection refused\nnot implemented") == "stub")
    c("repo marker gives stub", classify_failure("panicked: STUB-BODY hit", ["stub-body"]) == "stub" and classify_failure("panicked: STUB-BODY hit") == "setup")
    with tf.TemporaryDirectory() as tmp:
        wt = os.path.join(tmp, "x")
        dc.fixture_repo(wt)
        dc.fixture_commit(wt, "src/lib.rs", "x\n", "init")
        dc.fixture_commit(wt, "tests/t.rs", src.split("def test_py")[0], "tests")
        c("weak hits flag is_some", any("is_some" in h for h in weak_hits(wt, ["tests/t.rs"])))
        main = os.path.join(tmp, "main")
        dc.fixture_write(main, ".discovery/checklists/W-1.md", "- Flush.add — return: gives 3\n- Flush.drop — error: refuses\n")
        rep = os.path.join(tmp, "report.md")
        open(rep, "w").write("covered Flush.add via good_one\n")
        log_cmd = ("printf 'running 2 tests\\ntest good_one ... FAILED\\ntest vacuous_one ... ok\\n\\nfailures:\\n\\n---- good_one stdout ----\\n"
                   "thread good_one panicked at tests/t.rs:3:5:\\nassertion left == right\\n\\nfailures:\\n    good_one\\n\\n"
                   "test result: FAILED. 1 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out\\n'; exit 101")
        env = {"ASD_DRIVER_STRENGTH_GATE_PREP": "on"}
        args = ["--dossier", "W-1", "--root", main, "--worktree", wt, "--test-path", "tests/t.rs", "--report", rep, "--test-cmd", f"sh -c \"{log_cmd}\""]
        rc, out = dc.run_self("strength_gate_prep.py", *args, env={})
        c("off refuses", rc == 3)
        rc, out = dc.run_self("strength_gate_prep.py", *args, env=env)
        c("findings exit 1", rc == 1 and "verdict=findings" in out)
        c("vacuous candidate named", "vacuous_one" in out)
        c("uncovered member named", "Flush.drop" in out)
        c("weak flag counted", "weak-pattern flags" in out)
        ev = os.path.join(main, ".git", "asd-drivers", "driver-evidence", "W-1")
        import json
        data = json.load(open(os.path.join(ev, os.listdir(ev)[0])))
        c("good_one judged red with its first line", data["facts"]["red_run"]["red"] == ["good_one"]
          and "good_one" in data["facts"]["red_run"]["failing_first_line"])
        setup_cmd = ("printf 'test good_one ... FAILED\\ntest vacuous_one ... FAILED\\n\\nfailures:\\n\\n---- vacuous_one stdout ----\\n"
                     "thread vacuous_one panicked at tests/t.rs:7:5:\\ncalled Result::unwrap() on an Err value: ParseError\\n\\nfailures:\\n\\n"
                     "---- good_one stdout ----\\nthread good_one panicked at tests/t.rs:3:5:\\nnot implemented\\n\\nfailures:\\n\\n"
                     "test result: FAILED. 0 passed; 2 failed; 0 ignored\\n'; exit 101")
        rc, out = dc.run_self("strength_gate_prep.py", *args[:-1], f"sh -c \"{setup_cmd}\"", env=env)
        c("a setup-class red is a RED-RUN-SETUP finding", rc == 1 and "RED-RUN-SETUP: vacuous_one" in out and "ParseError" in out)
        data = json.load(open(os.path.join(ev, sorted(os.listdir(ev))[-1])))
        c("evidence carries the class counts", data["facts"]["red_run"]["failure_classes"] == {"stub": 1, "assert": 0, "setup": 1, "unknown": 0})
        dc.fixture_write(wt, ".discovery/dossiers/W-1-live.md", "---\nid: W-1\n---\n## Build log\n- x\n")
        rc, out = dc.run_self("strength_gate_prep.py", *args, env=env)
        c("the live dossier edited in the worktree is not a scope finding", "outside the named TEST_PATHS" not in out)
        os.remove(os.path.join(wt, ".discovery", "dossiers", "W-1-live.md"))
        dc.fixture_write(wt, "tests/extra.rs", "x\n")
        rc, out = dc.run_self("strength_gate_prep.py", *args, env=env)
        c("an uncommitted path outside TEST_PATHS is a scope finding", "outside the named TEST_PATHS" in out)
        rc, out = dc.run_self("strength_gate_prep.py", "--dossier", "W-1", "--root", main, "--worktree", wt, "--test-path", "nope/", env=env)
        c("no such test path is a surprise", rc == 2)
        rc, out = dc.run_self("strength_gate_prep.py", "--dossier", "W-1", "--root", main, "--test-path", "nope/", env=env, cwd=wt)
        c("no --worktree: the working directory's git root is X", rc == 2 and "none of the --test-path entries exists" in out)
        # derived from the staged payloads: no --test-path, no --dossier (the payload's DOSSIER path names it)
        dc.fixture_write(main, ".discovery/dossiers/W-1-slug.md", "---\nid: W-1\n---\n")
        dc.fixture_write(wt, ".agent-staging/payloads/ut.md",
                         f"WORKTREE_DIR: {wt}\nDOSSIER: {main}/.discovery/dossiers/W-1-slug.md\nTEST_PATHS: |\n  {wt}/tests/t.rs,\n  {wt}/tests/nope.rs\n  /elsewhere/x.rs\n")
        c("derive_test_paths: existing paths inside the worktree, relative", dc.derive_test_paths(wt) == ["tests/t.rs"])
        c("derive_dossier: the one ID the payload paths agree on", dc.derive_dossier(main, wt) == "W-1")
        rc, out = dc.run_self("strength_gate_prep.py", "--root", main, "--report", rep, "--test-cmd", f"sh -c \"{log_cmd}\"", env=env, cwd=wt)
        c("no --worktree, --dossier or --test-path: all derived, the run proceeds", rc == 1 and "dossier=W-1" in out and "vacuous_one" in out)
        dc.fixture_write(wt, ".agent-staging/payloads/ut2.md", "DOSSIER: /r/.discovery/dossiers/W-2-other.md\nTEST_PATHS: tests/t.rs\n")
        c("payloads that name two dossiers derive none", dc.derive_dossier(main, wt) is None)
        rc, out = dc.run_self("strength_gate_prep.py", "--root", main, env=env, cwd=wt)
        c("an underivable --dossier stays a clear surprise", rc == 2 and "--dossier is required" in out)
        # staging removed after the waves: the dossier's criteria owners stand in for the payloads' TEST_PATHS
        import shutil
        shutil.rmtree(os.path.join(wt, ".agent-staging"))
        dc.fixture_write(main, ".discovery/dossiers/W-1-slug.md",
                         "---\nid: W-1\n---\n1. It works (owner: tests/t.rs; env: local)\n2. Gone (owner: tests/nope.rs; env: local)\n")
        c("derive_test_paths_from_dossier: existing owners only", dc.derive_test_paths_from_dossier(main, "W-1", wt) == ["tests/t.rs"])
        rc, out = dc.run_self("strength_gate_prep.py", "--root", main, "--dossier", "W-1", "--report", rep, "--test-cmd", f"sh -c \"{log_cmd}\"", env=env, cwd=wt)
        c("no payload and no --test-path: the criteria owners are the test paths, the run proceeds", rc == 1 and "vacuous_one" in out)
        dc.fixture_write(main, ".discovery/dossiers/W-1-slug.md", "---\nid: W-1\n---\nno owners here\n")
        rc, out = dc.run_self("strength_gate_prep.py", "--root", main, "--dossier", "W-1", env=env, cwd=wt)
        c("no payload and no owner stays a clear surprise", rc == 2 and "at least one --test-path is required" in out)
    return c.report()


if __name__ == "__main__":
    sys.exit(dc.drive("strength_gate_prep", None, build_parser, run, selftest, derive=("worktree", "dossier")))
