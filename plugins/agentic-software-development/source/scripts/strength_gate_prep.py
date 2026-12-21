#!/usr/bin/env python3
"""Phase 5's test-strength gate, prepared in one call: the evidence Opus needs
to rule on vacuous tests. The audit and the ruling stay with Opus.

Steps (independent; one failing does not stop the next):

    scope      every path in X's working tree is a named `--test-path` (or the
               pending `.agent-staging/`, reported); uncommitted test paths are
               listed, because the commit goes through gate_commit.py by hand
    coverage   every `PROMISE_CHECKLIST` member (`.discovery/checklists/<ID>.md`,
               the file build_records.py wrote at Phase 3) appears in the text of
               at least one `--report`; the ones that do not are listed.
               `--report` is repeatable and names a file or a folder (every
               regular file directly in it). With no `--report`, the folder
               `<X>/.agent-staging/reports` is read when it holds files. A
               repository's own coverage script runs as given with
               `--coverage-cmd` and its exit code and tail are the evidence
               (read its --help first)
    weak       the weak-pattern flags over the named test files — `is_some(`,
               `is_ok(`, `len() > 0`, a bare `assert!`/`assert`, `toBeTruthy()`
               — as file:line hits. A sampling guide, never a gate
    red-run    the new tests run on the stubs through run_tests.py (`--test-cmd`),
               and every test is judged one at a time. On a Vitest run the
               judgement reads the JSON results file that run_tests.py writes
               (`<log>.vitest.json`): only the named test files are judged; the
               other files are counted as a fact. Else it reads the test names
               found in the named files and the run's log (run_tests.outcomes).
               `failed` is the wanted red; `passed` is a vacuous candidate; a
               skipped test is NOT VERIFIED; a file that failed to load (an import
               or collection error) judges no test in it; a named file with no
               result is reported (a JavaScript or TypeScript file that a
               `--test-path` names itself, or one under a named folder with a
               test file's name or a test call in it: the helpers and snapshots
               under a named folder are not). A failure count is never the
               judgement. Each
               failed test's failure text is classed `stub` (it reached the
               placeholder: "not implemented", NotImplementedException/Error, or
               a `--stub-marker TEXT`), `assert` (it reached a real comparison,
               or a Testing Library query on the rendered output), `setup` (a
               panic or exception that is neither: a fixture the database
               rejects, a literal the parser refuses, a missing env) or
               `unknown` (no text found). On a Vitest run the class `assert`
               is read from the error's name and the start of its message, never
               from its stack (classify_vitest). For the other runners the words
               `expected` and `actual` count with a capital, before a colon or,
               for `expected`, at the start of a line: in the middle of a line
               they are a parser's words. `stub` and `assert` are the
               wanted red; every `setup` test is a finding, printed
               `RED-RUN-SETUP: <test> — <line>`: its red proves nothing about the
               stub, so it goes back to its author (on a Vitest run, the tests
               of one file that fail with the same line share one such line).
               The `unknown` tests share one finding: nothing judged their red.
               With `--base REF`, a passed or skipped test that did not change
               since REF is listed as a fact and is not a candidate. On a Vitest
               run a test did not change when its file existed at REF and no
               line from its `it(` or `test(` call to the next one was added or
               changed; a change outside every test (an import, a helper, a
               `beforeEach`) changes no test. For the other runners a test did
               not change when its name existed in the file at REF; a changed
               body under an old name is not detected there. `--skip-banner
               REGEX` (repeatable) is passed to run_tests.py; each log line it
               matches is a test that returned early, which is NOT VERIFIED

A `--test-path` that does not exist is a finding (nothing under it is judged);
the run stops only when none exists. In the findings the red-run lines come
first: the digest shows ten, and the step lines already carry the scope, the
coverage and the weak-pattern count.

It never routes a vacuous test, never audits the checklist index and never
re-spawns an author: it lists what the audit should read. The failing tests
print with their first assertion line so Opus can ask "fails for the right
reason?".

Usage:
    python3 strength_gate_prep.py --dossier W-014 \\
        --worktree X --test-path tests/unit/test_flush.py ... --report unit-report.md \\
        --test-cmd 'cargo test -p flush' [--base REF] [--coverage-cmd 'python3 tools/check_promise_coverage.py ...'] \\
        [--stub-marker TEXT ...] [--skip-banner REGEX ...] [--log DOSSIER_FILE]

Exit 0 clean (every test red, nothing uncovered, no weak flag), 1 findings, 2 surprise.
The evidence file: see driver_common.py.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
import tempfile
from typing import Callable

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
# `expected` and `actual` count with a capital (`Expected: 3`), before a colon (`expected: 1`) or, for `expected`,
# at the start of a line (a test's own `panic!("expected NotFound, got ...")`). In the middle of a line they are a
# parser's or a type error's words (`Error("expected value", line: 1)`, `TypeError: expected str`): a setup failure.
ASSERT_RE = re.compile(
    r"assertion|\bleft:|\bright:|(?-i:\bExpected\b|\bActual\b)|\b(?:expected|actual)\s*:|^\s*expected\b|"
    r"AssertionError|\bAssert\.\w+|^\s*E?\s*assert\b|"
    r"DID NOT RAISE|did not panic|did not throw|but was\b|Should(?:ly)?\b.*\b(?:be|have)\b|\.Should\(\)|"
    r"TestingLibraryElementError|Unable to find (?:an? )?(?:accessible )?(?:element|label)|Unable to find role=|"
    r"Found multiple elements",
    re.I | re.M)
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# How a Vitest failure message starts when an assertion failed: an assertion error by its name; a Testing Library
# query that found nothing, under any error name; an `Error` whose message starts as the assertion library's own
# do (`expected ... to match object`, `expect(element).toBe...`, `promise resolved ... instead of rejecting`, a
# snapshot mismatch) or as a test's own `throw new Error("Expected ...")`. `SyntaxError: Expected property name`
# and a ZodError that lists `"expected": "string"` are neither. Matched at the start of the message only.
VITEST_ASSERT_RE = re.compile(
    r"\s*(?:\w*AssertionError\b|TestingLibraryElementError\b|"
    r"(?:\w+: )?(?:Unable to find (?:an? )?(?:accessible )?(?:element|label)|Unable to find role=|Found multiple elements)|"
    r"Error: (?:[Ee]xpected\b|expect\(|promise (?:resolved|rejected)\b|Snapshot\b))")
JS_TEST_FILE = re.compile(r"\.(?:test|spec)\.[cm]?[jt]sx?$")
JS_SOURCE = re.compile(r"\.[cm]?[jt]sx?$")
JS_TEST_CALL = re.compile(r"(?<![.\w$])(?:it|test|describe)\b(?:\s*\.\s*\w+)*\s*[(`]")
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


def classify_vitest(messages: list, markers: list[str] | None = None) -> tuple[str, str]:
    """(class, first line) for the failure messages of one Vitest test. A message is an error's stack: its name
    and message, then its frames. `stub` when a message holds the placeholder anywhere (as classify_failure);
    `assert` when a message starts as an assertion's does (VITEST_ASSERT_RE): a word in a stack frame or further
    on in a message never makes one; else `setup`. `unknown` with no text. The line is the first line of the
    message that gave the class."""
    msgs = [ANSI.sub("", str(m)) for m in messages if str(m).strip()]
    if not msgs:
        return "unknown", ""
    for m in msgs:
        if STUB_RE.search(m) or any(k and k.lower() in m.lower() for k in (markers or [])):
            return "stub", _first_line(m)
    for m in msgs:
        if VITEST_ASSERT_RE.match(m):
            return "assert", _first_line(m)
    return "setup", _first_line(msgs[0])


def expects_result(wt: str, f: str, named: bool = False) -> bool:
    """Whether a file of the test paths can have a result in a Vitest run: a JavaScript or TypeScript file that a
    `--test-path` names itself (`named`), or one under a named folder with a test file's name (`.test.` or
    `.spec.`) or with an `it(`, `test(` or `describe(` call in it. A helper, a fixture or a snapshot under a
    named folder is not one, and a file of another kind never is."""
    if not JS_SOURCE.search(f):
        return False
    if named or JS_TEST_FILE.search(f):
        return True
    try:
        return JS_TEST_CALL.search(open(os.path.join(wt, f), encoding="utf-8", errors="replace").read()) is not None
    except OSError:
        return False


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


def report_files(args, wt: str) -> list[str]:
    """The report files to read: each `--report` (a file, or every regular file directly in a folder),
    else the files of `<wt>/.agent-staging/reports` when that folder holds some."""
    given = list(args.report or [])
    default = os.path.join(wt, ".agent-staging", "reports")
    if not given and os.path.isdir(default):
        given = [default]
    out: list[str] = []
    for path in given:
        if os.path.isdir(path):
            out += [os.path.join(path, n) for n in sorted(os.listdir(path)) if os.path.isfile(os.path.join(path, n))]
        elif os.path.isfile(path):
            out.append(path)
        else:
            raise dc.Surprise(f"--report path not found: {path}")
    return list(dict.fromkeys(os.path.realpath(p) for p in out))


def step_coverage(d: dc.Driver, args, wt: str) -> None:
    sys.path.insert(0, dc.SCRIPTS)
    import build_records

    live = dc.resolve_dossier(args.root, args.dossier, required=False, also=(wt,))
    cl = dc.find_checklist(args.dossier, live and dc.dossier_tree(live), wt, args.root)
    reports = report_files(args, wt)
    if reports and not os.path.isfile(cl):
        # no checklist to hold the reports against: say so and go on, the red-run does not depend on it
        d.facts["reports"] = [os.path.basename(r) for r in reports]
        d.step("coverage", "finding", f"checklist file not found: {cl}; the {len(reports)} report(s) were not checked")
        d.finding(f"coverage not checked: no checklist file at {cl}")
    elif reports:
        members = build_records.checklist_members(open(cl, encoding="utf-8").read())
        text = "\n".join(open(r, encoding="utf-8", errors="replace").read() for r in reports)
        missing = [m for m in members if m not in text]
        d.facts["checklist_members"] = len(members)
        d.facts["reports"] = [os.path.basename(r) for r in reports]
        d.facts["uncovered_in_report"] = missing
        if missing:
            d.step("coverage", "finding", f"{len(missing)} of {len(members)} checklist member(s) absent from the {len(reports)} report(s) read")
            d.finding("uncovered checklist members: " + ", ".join(missing[:8]))
        else:
            d.step("coverage", "ok", f"all {len(members)} members named in the {len(reports)} report(s) read (the reports' own claim; the audit reads the tests)")
    else:
        d.step("coverage", "skipped", "no --report given and no report file in .agent-staging/reports")
    if args.coverage_cmd:
        rc, out = dc.sh(shlex.split(args.coverage_cmd), cwd=wt, timeout=600)
        d.facts["coverage_cmd"] = {"exit": rc, "tail": dc.cap(out, 6)}
        d.step("coverage-cmd", "ok" if rc == 0 else "finding", f"exit {rc}: " + (dc.cap(out, 1) or [""])[-1])
        if rc != 0:
            d.finding(f"the repository's coverage script exited {rc} (read its output, not just the exit)")


LIST_CAP = 400


def _first_line(text: str) -> str:
    return next((ln.strip() for ln in ANSI.sub("", text).splitlines() if ln.strip()), "")[:160]


def per_file(names: list[str]) -> str:
    """`K file(s) (name n, ...)` for full test names (`file > ... > title`): the count per file, largest first."""
    by: dict[str, int] = {}
    for n in names:
        f = n.split(" > ")[0]
        by[f] = by.get(f, 0) + 1
    top = sorted(by.items(), key=lambda kv: (-kv[1], kv[0]))
    more = f", +{len(top) - 5} more file(s)" if len(top) > 5 else ""
    return f"{len(top)} file(s) (" + ", ".join(f"{os.path.basename(f)} {k}" for f, k in top[:5]) + more + ")"


JS_TITLE = re.compile(
    r"""(?<![.\w$])(?:it|test)\b(?:\s*\.\s*\w+)*\s*(?:\((?:[^()]|\([^()]*\))*\)\s*|`[^`]*`\s*)?\(\s*(['"`])((?:\\.|(?!\1).)*?)\1""", re.S)
JS_PLACEHOLDER = re.compile(r"%[sdifjoO#$%]|\$\{[^}]*\}|\$[A-Za-z_][\w.]*")


def title_blocks(text: str) -> list[tuple[int, int, re.Pattern]]:
    """The tests of a JavaScript or TypeScript test file as (first line, last line, title pattern). A test's
    block runs from the line of its `it(` or `test(` call (`.only`, `.each(...)` and the like included) to the
    line before the next one. A title with an `each` placeholder (`%s`, `$name`) or a template `${...}`
    matches every title it can make."""
    found = []
    for m in JS_TITLE.finditer(text):
        parts = JS_PLACEHOLDER.split(re.sub(r"\\(.)", r"\1", m.group(2)))
        found.append((text.count("\n", 0, m.start()) + 1, re.compile(".*".join(re.escape(part) for part in parts), re.S)))
    last = len(text.splitlines())
    return [(line, max(line, found[i + 1][0] - 1 if i + 1 < len(found) else last), rx) for i, (line, rx) in enumerate(found)]


def unchanged_since(wt: str, ref: str, files: list[str]) -> dict[str, Callable[[str], bool]]:
    """file -> a test of whether the test with a given title is unchanged since `ref`: the file existed at
    `ref` and no line of the test's block (title_blocks) was added or changed, in a commit or in the working
    tree. A title that no `it(` or `test(` call of the file can make is unchanged only when the whole file is."""
    out: dict[str, Callable[[str], bool]] = {}
    for f in files:
        if dc.git(wt, "cat-file", "-e", f"{ref}:./{f}")[0] != 0:
            out[f] = lambda title: False
            continue
        touched: set[int] = set()
        for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", dc.git(wt, "diff", "-U0", "--no-color", ref, "--", f)[1], re.M):
            start, n = int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 1
            touched.update(range(start, start + n) if n else (max(start, 1), start + 1))   # a pure deletion: the lines around it
        try:
            blocks = title_blocks(open(os.path.join(wt, f), encoding="utf-8", errors="replace").read())
        except OSError:
            blocks = []

        def unchanged(title: str, blocks=blocks, touched=touched) -> bool:
            if not touched:
                return True
            hit = [(a, b) for a, b, rx in blocks if rx.fullmatch(title)]
            return bool(hit) and not any(touched.intersection(range(a, b + 1)) for a, b in hit)

        out[f] = unchanged
    return out


def setup_findings(tests: list[tuple[str, str]]) -> list[str]:
    """`RED-RUN-SETUP:` lines for the setup-class tests of a Vitest run, given as (full name, failure line):
    one line per test, or one line for the tests of one file that fail with the same line (digits apart).
    The largest group comes first. Every test name stays in the evidence file."""
    groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for name, line in tests:
        groups.setdefault((name.split(" > ")[0], re.sub(r"\d+", "N", line)), []).append((name, line))
    out = []
    for (f, _), members in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        name, line = members[0]
        title = name.split(" > ")[-1]
        if len(members) > 1:
            who = f"{len(members)} tests of {f if len(f) <= 70 else os.path.basename(f)} (first: {title[:50]})"
        else:
            who = name if len(name) <= 110 else f"{os.path.basename(f)} > \u2026 > {title[:70]}"
        out.append(f"RED-RUN-SETUP: {who} \u2014 {line}")
    return out


def file_counts(j: dict) -> dict[str, dict[str, int]]:
    """file -> the number of its tests per outcome of judge_vitest."""
    keys = ("red", "passed_new", "passed_existing", "skipped", "skipped_existing")
    out: dict[str, dict[str, int]] = {}
    for key in keys:
        for item in j[key]:
            name = item[0] if key == "red" else item
            out.setdefault(name.split(" > ")[0], dict.fromkeys(keys, 0))[key] += 1
    return out


def judge_vitest(data: dict, wt: str, files: list[str], markers: list[str],
                 unchanged: dict[str, Callable[[str], bool]] | None, named: frozenset[str] | set[str] = frozenset()) -> dict:
    """Judge the named test files from the Vitest JSON results, one test at a time. `unchanged` maps a
    named file to a test of whether the test with a given title is unchanged since the base commit
    (unchanged_since); None: no split. `named` holds the files that a `--test-path` names itself; the other
    files come from a named folder. Returns `red` ([(full name, class, first line)]), `passed_new` (new or
    changed), `passed_existing` (unchanged), `skipped` (new or changed), `skipped_existing` (full names),
    `failed_to_load` ([(file, first line)]), `no_result` (the files the JSON lacks, of those that can have a
    result: expects_result), `not_test_files` (the number of the other files the JSON lacks) and
    `other_files` (the files that were not named: counted, never judged)."""
    wanted = {os.path.realpath(os.path.join(wt, f)): f for f in files}
    seen: set[str] = set()
    out: dict = {"red": [], "passed_new": [], "passed_existing": [], "skipped": [], "skipped_existing": [], "failed_to_load": [], "no_result": [],
                 "not_test_files": 0, "other_files": {"files": 0, "tests": {"passed": 0, "failed": 0, "other": 0}}}
    for suite in data.get("testResults") or []:
        asserts = suite.get("assertionResults") or []
        f = wanted.get(os.path.realpath(os.path.join(wt, str(suite.get("name") or "?"))))
        if f is None:
            other = out["other_files"]
            other["files"] += 1
            for a in asserts:
                other["tests"][a.get("status") if a.get("status") in ("passed", "failed") else "other"] += 1
            continue
        seen.add(f)
        if suite.get("status") == "failed" and not asserts:
            out["failed_to_load"].append((f, _first_line(str(suite.get("message") or ""))))
            continue
        for a in asserts:
            title = str(a.get("title") or "")
            name = " > ".join([f, *[str(t) for t in a.get("ancestorTitles") or []], title])
            status = a.get("status")
            if status == "failed":
                out["red"].append((name, *classify_vitest(a.get("failureMessages") or [], markers)))
            else:
                same = unchanged is not None and f in unchanged and unchanged[f](title)
                if status == "passed":
                    out["passed_existing" if same else "passed_new"].append(name)
                else:
                    out["skipped_existing" if same else "skipped"].append(name)
    absent = [f for f in files if f not in seen]
    out["no_result"] = [f for f in absent if expects_result(wt, f, f in named)]
    out["not_test_files"] = len(absent) - len(out["no_result"])
    return out


def base_titles(wt: str, ref: str, files: list[str]) -> dict[str, set[str]]:
    """file -> the test names it held at `ref` (an empty set when the file is absent there)."""
    rc, out = dc.git(wt, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if rc != 0:
        raise dc.Surprise(f"--base {ref} is not a commit of {wt}")
    old: dict[str, set[str]] = {}
    for f in files:
        rc, text = dc.git(wt, "show", f"{ref}:./{f}")
        old[f] = set(test_names(text)) if rc == 0 else set()
    return old


def banner_lines(text: str, banners: list[str]) -> list[str]:
    """The log lines that match a skip-banner regex (run_tests.banner_skips counts the same lines)."""
    if not banners:
        return []
    import run_tests

    res = [re.compile(b) for b in banners]
    return [ln.strip() for ln in run_tests.ANSI_RE.sub("", text).splitlines() if any(r.search(ln) for r in res)]


def step_red_run(d: dc.Driver, args, wt: str, files: list[str]) -> None:
    if not args.test_cmd:
        d.step("red-run", "skipped", "no --test-cmd given")
        return
    sys.path.insert(0, dc.SCRIPTS)
    import run_tests

    old = base_titles(wt, args.base, files) if args.base else None   # an unknown ref stops here, before the run
    names: dict[str, list[str]] = {}
    for f in files:
        for n in test_names(open(os.path.join(wt, f), encoding="utf-8", errors="replace").read()):
            names.setdefault(n, []).append(f)
    logp = os.path.join(tempfile.mkdtemp(prefix="asd-redrun-"), "red-run.log")
    banner_args = [a for b in args.skip_banner for a in ("--skip-banner", b)]
    rc, digest = dc.script("run_tests.py", "--cwd", wt, "--log", logp, "--vitest-json", "on", *banner_args,
                           "--", *shlex.split(args.test_cmd), cwd=wt, timeout=3600)
    if not os.path.isfile(logp):
        raise dc.Surprise(f"run_tests.py left no log at {logp} (exit {rc}): {' | '.join(dc.cap(digest, 3))}")
    text = open(logp, encoding="utf-8", errors="replace").read()
    banners = banner_lines(text, args.skip_banner)
    data = run_tests.read_vitest_json(logp + ".vitest.json")
    if data is not None:
        named = {p for p in args.test_path if os.path.isfile(os.path.join(wt, p))}
        j = judge_vitest(data, wt, files, args.stub_marker or [], unchanged_since(wt, args.base, files) if args.base else None, named)
        red = j["red"]
        counts = {k: sum(1 for _, c, _ in red if c == k) for k in ("stub", "assert", "setup", "unknown")}
        setup_lines = setup_findings([(n, ln) for n, c, ln in red if c == "setup"])
        unknown = [(n, ln) for n, c, ln in red if c == "unknown"]
        pn, pe, sk, ske = j["passed_new"], j["passed_existing"], j["skipped"], j["skipped_existing"]
        fl, nr, other = j["failed_to_load"], j["no_result"], j["other_files"]
        judged = len(red) + len(pn) + len(pe) + len(sk) + len(ske)
        by_file = file_counts(j)
        whole = sorted(f for f, n in by_file.items() if n["passed_new"] == sum(n.values()))
        d.facts["red_run"] = {
            "log": logp, "exit": rc, "parser": "vitest-json", "source": "vitest-json", "tests_found": judged,
            "red": [n for n, _, _ in red][:LIST_CAP], "passed_on_stub": (pn + pe)[:40], "no_result_line": [],
            "failing_first_line": {n: ln[:140] for n, _, ln in red[:25]},
            "failure_classes": counts,
            "setup_or_unknown": {n: f"{c}: {ln}" for n, c, ln in [r for r in red if r[1] in ("setup", "unknown")][:LIST_CAP]},
            "passed_new": pn[:LIST_CAP], "passed_existing": pe[:LIST_CAP], "skipped": sk[:LIST_CAP], "skipped_existing": ske[:LIST_CAP],
            "failed_to_load": [{"file": f, "first_line": ln} for f, ln in fl[:LIST_CAP]], "no_result": nr[:LIST_CAP],
            "not_test_files": j["not_test_files"],
            "other_files": other, "skip_banner_lines": banners[:LIST_CAP], "by_file": by_file, "every_test_passed": whole,
        }
        ref = args.base[:12] if re.fullmatch(r"[0-9a-f]{40}", args.base or "") else args.base
        split = (f"{len(pn)} new or changed since {ref}, {len(pe)} unchanged" if args.base
                 else "all counted new: no --base, no split")
        extra = ""
        if ske:
            extra += f" (+{len(ske)} unchanged)"
        if fl:
            extra += f", {len(fl)} file(s) failed to load"
        if nr:
            extra += f", {len(nr)} named file(s) with no result"
        if banners:
            extra += f", {len(banners)} skip-banner line(s)"
        clean = (judged > 0 and not pn and not sk and not fl and not nr and not banners
                 and not counts["setup"] and not counts["unknown"])
        d.step("red-run", "ok" if clean else "finding",
               f"judged from the Vitest JSON results: {len(red)} red ({counts['stub']} stub, {counts['assert']} assert, "
               f"{counts['setup']} setup, {counts['unknown']} unknown), {len(pn) + len(pe)} passed ({split}), "
               f"{len(sk)} skipped{extra}")
        # A short list is printed; a long one is a count, the place of the names in the evidence file, and the files.
        cand = ", ".join(pn)
        if len(cand) > 140:
            cand = (f"{len(pn)} (names: red_run.passed_new in the evidence file)"
                    + (f"; every test passed in {len(whole)} file(s) (red_run.every_test_passed)" if whole else "")
                    + f"; {per_file(pn)}")
        skipped = ", ".join(sk)
        if len(skipped) > 120:
            skipped = f"names: red_run.skipped in the evidence file; {per_file(sk)}"
        tail = [("passed against the stubs (vacuous candidates): " + cand) if pn else "",
                (f"{len(sk)} test(s) skipped (NOT VERIFIED, neither red nor green): " + skipped) if sk else "",
                (f"{len(fl)} file(s) failed to load (no test in them was judged): "
                 + "; ".join(f"{f} \u2014 {ln}" for f, ln in fl[:3])) if fl else "",
                (f"{len(nr)} named file(s) have no result in the run: " + ", ".join(nr[:8])) if nr else ""]
        if not judged and not fl and not nr:
            tail.append("no test of the named files was judged \u2014 judge the run by hand")
    else:
        parser, totals, fails = run_tests.parse_log(text)
        got = run_tests.outcomes(text, list(names)) if names else {}
        red = [n for n, o in got.items() if o == "failed"]
        vacuous_all = [n for n, o in got.items() if o == "ok"]
        existing = [n for n in vacuous_all if old is not None and any(n in old.get(f, set()) for f in names[n])]
        vacuous = [n for n in vacuous_all if n not in existing]
        unjudged = [n for n, o in got.items() if o is None]
        first = {f.name: (f.detail[0] if f.detail else "") for f in fails}
        classes = classify_red(text, red, args.stub_marker or [])
        counts = {k: sum(1 for c, _ in classes.values() if c == k) for k in ("stub", "assert", "setup", "unknown")}
        bad = [(n, c, ln) for n, (c, ln) in classes.items() if c in ("setup", "unknown")]
        setup_lines = [f"RED-RUN-SETUP: {n} \u2014 {ln}" for n, c, ln in bad if c == "setup"]
        unknown = [(n, ln) for n, c, ln in bad if c == "unknown"]
        d.facts["red_run"] = {
            "log": logp, "exit": rc, "parser": parser or "none", "source": "log", "tests_found": len(names),
            "red": red[:40], "passed_on_stub": vacuous_all[:40], "no_result_line": unjudged[:40],
            "failing_first_line": {k: v[:140] for k, v in list(first.items())[:25]},
            "failure_classes": counts, "setup_or_unknown": {n: f"{c}: {ln}" for n, c, ln in bad[:40]},
            "passed_new": vacuous[:LIST_CAP], "passed_existing": existing[:LIST_CAP], "skipped": [], "skipped_existing": [],
            "failed_to_load": [], "no_result": [], "other_files": {"files": 0, "tests": {}}, "skip_banner_lines": banners[:LIST_CAP],
        }
        clean = not vacuous and not unjudged and not banners and not counts["setup"] and not counts["unknown"] and names
        d.step("red-run", "ok" if clean else "finding",
               f"{len(names)} test(s) found; {len(red)} red ({counts['stub']} stub, {counts['assert']} assert, "
               f"{counts['setup']} setup, {counts['unknown']} unknown), {len(vacuous)} passed on the stub, {len(unjudged)} unjudged"
               + (f", {len(existing)} passed with a name that existed at {args.base} (a changed body under an old name is not detected)" if args.base else ""))
        tail = []
        if not names:
            tail.append("no test names found in the named files \u2014 judge the run by hand")
        if vacuous:
            tail.append("passed against the stubs (vacuous candidates): " + ", ".join(vacuous[:8]))
        if unjudged:
            why = " (the run printed no per-test lines: a compile or collection error?)" if rc != 0 and not totals.passed and not totals.failed else ""
            tail.append(f"{len(unjudged)} test(s) have no result line{why}: " + ", ".join(unjudged[:6]))
    d.step("red-run-log", "ok", logp)   # its own line: the digest cuts a step line at 200 characters
    # The summary lines first: the digest shows ten findings, and one line per setup test must not hide them.
    for t in tail:
        if t:
            d.finding(t)
    if banners:
        d.finding(f"{len(banners)} test(s) returned early through the skip banner (NOT VERIFIED, neither red nor green): "
                  + " | ".join(b[:80] for b in banners[:3]))
    if unknown:
        # one line for all of them: nothing classed their red, so the run is not clean
        names_shown = ", ".join(n if len(n) <= 90 else "\u2026" + n[-88:] for n, _ in unknown[:3])
        d.finding(f"{len(unknown)} failed test(s) with no failure text found (class unknown: judge each red by hand from the log; "
                  f"names: red_run.setup_or_unknown in the evidence file): {names_shown}")
    for line in setup_lines:
        d.finding(line)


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
    absent = [p for p in args.test_path if not os.path.exists(os.path.join(wt, p))]
    if absent:
        d.facts["test_paths_not_found"] = absent[:40]
        d.step("test-paths", "finding", f"{len(absent)} of {len(args.test_path)} --test-path entr{'y' if len(absent) == 1 else 'ies'} "
               f"not found in the worktree: {', '.join(absent[:4])}")
        d.finding("test path not found, so nothing under it was read or judged: " + ", ".join(absent[:8]))
    step_scope(d, wt, args.test_path)
    step_coverage(d, args, wt)
    hits = weak_hits(wt, files)
    d.facts["weak_hits"] = hits[:40]
    d.step("weak", "finding" if hits else "ok", f"{len(hits)} flag(s) over {len(files)} file(s) (a reading guide; a clean grep proves nothing)")
    if hits:
        d.finding(f"weak-pattern flags: {len(hits)}; first {hits[0]}")
    before = len(d.findings)
    step_red_run(d, args, wt, files)
    # The red-run lines first: the digest shows ten findings, and the step lines above already carry the
    # scope, the coverage and the weak-pattern count.
    d.findings[:] = d.findings[before:] + d.findings[:before]
    d.summary = f"strength gate prep: {len(d.findings)} finding(s) over {len(files)} test file(s)"
    return 1 if d.findings else 0


def build_parser(ap) -> None:
    ap.add_argument("--worktree", help="X, the build worktree holding the committed tests on stubs")
    ap.add_argument("--test-path", action="append", default=[], help="a TEST_PATHS entry (file or directory; repeatable)")
    ap.add_argument("--report", action="append", default=[], metavar="PATH",
                    help="a test author's report: a file, or a folder (every regular file directly in it); repeatable. "
                         "Default: the folder <worktree>/.agent-staging/reports when it holds files")
    ap.add_argument("--test-cmd", help="the command that runs the new tests only, on the stubs")
    ap.add_argument("--stub-marker", action="append", default=[], metavar="TEXT",
                    help="a placeholder text of the repository's own stubs (repeatable); a failure containing it is class `stub`")
    ap.add_argument("--base", metavar="REF",
                    help="the commit before the test commits: a passed test that did not change since REF is not a candidate")
    ap.add_argument("--skip-banner", action="append", default=[], metavar="REGEX",
                    help="a line a test prints when it returned early (repeatable; passed to run_tests.py)")
    ap.add_argument("--coverage-cmd", help="the repository's own promise-coverage command, run as given")


def selftest_vitest(c, tf, tmp: str, main: str) -> None:
    """The Vitest JSON judgement: the pure function, then --base and a fake `vitest` through run_tests.py."""
    import json
    import stat

    wt = os.path.join(tmp, "v")
    dc.fixture_repo(wt)
    dc.fixture_commit(wt, "web/gone.spec.ts", "it('never ran', () => {})\n", "more tests")
    dc.fixture_commit(wt, "web/broken.spec.ts", "import './x'\n", "broken test")
    old_spec = "describe('menu', () => {\n  it('renders', () => {})\n  it('keeps old', () => {})\n})\n"
    new_spec = old_spec + "it('adds new', () => {})\n"
    base = dc.fixture_commit(wt, "web/menu.spec.ts", old_spec, "old tests")
    dc.fixture_commit(wt, "web/menu.spec.ts", new_spec, "new tests")
    files = ["web/menu.spec.ts", "web/gone.spec.ts", "web/broken.spec.ts"]
    real = os.path.realpath(wt)

    def res(title, status, msgs=(), anc=("menu",)):
        return {"ancestorTitles": list(anc), "title": title, "status": status, "failureMessages": list(msgs)}

    spec = [
        res("stubbed", "failed", ["Error: not implemented\n    at f (a.ts:1:1)"]),
        res("compares", "failed", ["AssertionError: expected 1 to be 2"]),
        res("queries", "failed", ["\x1b[31mTestingLibraryElementError\x1b[0m: Unable to find an element with the text: Save"]),
        res("db", "failed", ["Error: Failed query: insert into t params: 1"]),
        res("typed", "failed", ["TypeError: Cannot read properties of undefined (reading 'id')"]),
        res("slow", "failed", ["Error: Test timed out in 5000ms."]),
        res("empty", "failed", []),
        res("keeps old", "passed"),
        res("adds new", "passed", anc=()),
        res("later", "skipped"),
        res("planned", "todo"),
    ]
    data = {"testResults": [
        {"name": os.path.join(real, "web/menu.spec.ts"), "status": "failed", "message": "", "assertionResults": spec},
        {"name": os.path.join(real, "web/broken.spec.ts"), "status": "failed", "message": "\nError: Cannot find module './x'\n  at y", "assertionResults": []},
        {"name": os.path.join(real, "web/other.spec.ts"), "status": "passed", "message": "",
         "assertionResults": [res("o1", "passed"), res("o2", "failed", ["boom"])]},
    ]}
    j = judge_vitest(data, wt, files, [], {"web/menu.spec.ts": {"keeps old"}.__contains__})
    cls = {n.split(" > ")[-1]: (c_, ln) for n, c_, ln in j["red"]}
    c("vitest: the stub placeholder is class stub", cls["stubbed"] == ("stub", "Error: not implemented"))
    c("vitest: an assertion is class assert", cls["compares"][0] == "assert")
    c("vitest: a Testing Library query failure is class assert", cls["queries"][0] == "assert" and cls["queries"][1].endswith("with the text: Save"))
    c("vitest: a database error, a TypeError and a timeout are class setup", [cls[k][0] for k in ("db", "typed", "slow")] == ["setup"] * 3)
    c("vitest: no failure text is class unknown", cls["empty"] == ("unknown", ""))
    c("vitest: full names carry the relative file and the titles", j["red"][0][0] == "web/menu.spec.ts > menu > stubbed")
    c("vitest: a passed test is new unless its title existed", j["passed_new"] == ["web/menu.spec.ts > adds new"]
      and j["passed_existing"] == ["web/menu.spec.ts > menu > keeps old"])
    c("vitest: skipped and todo are NOT VERIFIED", [n.split(" > ")[-1] for n in j["skipped"]] == ["later", "planned"])
    c("vitest: a file that failed to load judges no test and names its first line",
      j["failed_to_load"] == [("web/broken.spec.ts", "Error: Cannot find module './x'")])
    c("vitest: a named file with no entry has no result", j["no_result"] == ["web/gone.spec.ts"])
    c("vitest: a file that was not named is counted, never judged",
      j["other_files"] == {"files": 1, "tests": {"passed": 1, "failed": 1, "other": 0}} and len(j["red"]) == 7)
    c("vitest: a stub marker makes class stub", judge_vitest({"testResults": [{"name": "a.ts", "status": "failed", "assertionResults":
          [res("t", "failed", ["boom STUBBED here"])]}]}, wt, ["a.ts"], ["stubbed"], None)["red"][0][1] == "stub")

    def cv(*msgs):
        return classify_vitest(list(msgs))[0]

    c("classify_vitest: an assertion by the error's name, or by the start of an Error's message",
      [cv("AssertionError: expected 1 to be 2\n    at f (a.spec.ts:1:1)"),
       cv("AssertionError [ERR_ASSERTION]: values differ\n    at f (a.spec.ts:1:1)"),
       cv("Error: expected TypeError: x to match object { code: 1 }\n    at f (a.ts:1:1)"),
       cv("Error: Expected success, got {\"type\":\"notFound\"}\n    at f (a.spec.ts:1:1)"),
       cv("Error: promise resolved \"x\" instead of rejecting\n    at f (a.ts:1:1)"),
       cv("Error: expect(element).toBeInTheDocument()\n\nelement could not be found\n    at f (a.ts:1:1)"),
       cv("Error: Snapshot `menu 1` mismatched\n    at f (a.ts:1:1)"),
       cv("Error: Unable to find role=\"dialog\"\n    at waitFor (dom.js:1:1)")] == ["assert"] * 8)
    c("classify_vitest: a parser's complaint, a word in the stack and a phrase further on in the message are class setup",
      [cv("ZodError: [\n  {\n    \"expected\": \"string\",\n    \"code\": \"invalid_type\"\n  }\n]\n    at parse (zod.js:1:1)"),
       cv("SyntaxError: Expected property name or '}' in JSON at position 1\n    at JSON.parse (<anonymous>)"),
       cv("Error: boom\n    at assert.ok (node:assert:1:1)\n    at Assertion.run (chai.js:2:2)"),
       cv("TypeError: Cannot read properties of undefined (reading 'expected')\n    at f (a.ts:1:1)"),
       cv("Error: Failed query: select 1\nUnable to find an element in the result\n    at q (db.js:1:1)"),
       cv("Error: the loader said: AssertionError: expected 1 to be 2\n    at load (a.ts:1:1)")] == ["setup"] * 6)
    c("classify_vitest: the placeholder anywhere is class stub; of two messages an assertion decides and gives the line",
      cv("AssertionError: expected [Function] to throw error matching /x/ but got 'not implemented: f'\n    at f (a.ts:1:1)") == "stub"
      and classify_vitest(["Error: Failed query: delete from t\n    at q (db.js:1:1)", "AssertionError: expected 1 to be 2\n    at f (a.spec.ts:1:1)"])
      == ("assert", "AssertionError: expected 1 to be 2")
      and classify_vitest([]) == ("unknown", "") and classify_vitest(["  "]) == ("unknown", ""))
    dc.fixture_commit(wt, "web/helpers.ts", "export const one = 1\n", "a helper")
    dc.fixture_commit(wt, "web/__snapshots__/menu.spec.ts.snap", "exports[`it('renders') 1`] = `x`;\n", "a snapshot")
    dc.fixture_commit(wt, "web/loop.ts", "for (const n of names) it(n, () => {})\n", "tests made in a loop")
    jf = judge_vitest(data, wt, test_files(wt, ["web"]), [], None)
    c("vitest: under a named folder only a file that can give a result has no result; helpers and snapshots are counted apart",
      jf["no_result"] == ["web/gone.spec.ts", "web/loop.ts"] and jf["not_test_files"] == 2)
    dc.fixture_commit(wt, "web/aliased.ts", "itDb('reads a row', () => {})\n", "tests through a wrapper of the repository")
    dc.fixture_commit(wt, "web/data.json", "{}\n", "a fixture")
    own = ["web/aliased.ts", "web/data.json"]
    ja = judge_vitest(data, wt, own, [], None, set(own))
    c("vitest: a JavaScript file that a --test-path names itself has to give a result; a file of another kind never; "
      "under a folder a file with neither a test name nor a test call does not",
      ja["no_result"] == ["web/aliased.ts"] and ja["not_test_files"] == 1
      and "web/aliased.ts" not in judge_vitest(data, wt, test_files(wt, ["web"]), [], None)["no_result"])
    c("per_file: the count per file, largest first, five files at most",
      per_file(["a/x.ts > t1", "b/y.ts > s > t2", "b/y.ts > t3"]) == "2 file(s) (y.ts 2, x.ts 1)"
      and per_file([f"f{i}.ts > t" for i in range(7)]).endswith("f4.ts 1, +2 more file(s))"))
    js = ("import x from './x'\n"
          "describe('m', () => {\n"
          "  it('plain', () => {\n    expect(re.test('abc')).toBe(true)\n  })\n"
          "  it.each([[1], [2]])('adds %i', (n) => {})\n"
          "  test.each`\n    a\n    ${1}\n  `('row $a', () => {})\n"
          "  it.only(`tpl ${name} end`, () => {})\n"
          "})\n")
    blocks = title_blocks(js)
    c("title_blocks: each test from its call to the line before the next; a regex `.test(` is no test",
      [(a, b) for a, b, _ in blocks] == [(3, 5), (6, 6), (7, 10), (11, 12)])
    c("title_blocks: an each placeholder and a template match the titles they make",
      [bool(rx.fullmatch(t)) for (_, _, rx), t in zip(blocks, ("plain", "adds 2", "row 1", "tpl a b end"))] == [True] * 4
      and not blocks[0][2].fullmatch("plainer") and not blocks[1][2].fullmatch("subtracts 2"))
    u_wt = os.path.join(tmp, "u")
    dc.fixture_repo(u_wt)
    old_js = "it('old one', () => {\n  expect(a()).toBe(1)\n})\nit('old two', () => {\n  expect(b()).toBe(2)\n})\n"
    dc.fixture_commit(u_wt, "same.spec.ts", "for (const n of names) it(n, () => {})\n", "an untouched file")
    u_base = dc.fixture_commit(u_wt, "t.spec.ts", old_js, "old tests")
    dc.fixture_commit(u_wt, "t.spec.ts", old_js.replace("toBe(1)", "toBe(3)") + "it('new three', () => {})\n", "changed and new")
    dc.fixture_commit(u_wt, "fresh.spec.ts", "it('f', () => {})\n", "a new file")
    un = unchanged_since(u_wt, u_base, ["t.spec.ts", "same.spec.ts", "fresh.spec.ts"])
    c("unchanged_since: an untouched test is unchanged; a changed body under an old title, a new test and an unknown title are not",
      [un["t.spec.ts"](t) for t in ("old two", "old one", "new three", "made at run time")] == [True, False, False, False])
    c("unchanged_since: an untouched file is unchanged whatever the title; a file absent at the base is not",
      un["same.spec.ts"]("any title") and not un["fresh.spec.ts"]("f"))
    dc.fixture_write(u_wt, "t.spec.ts", open(os.path.join(u_wt, "t.spec.ts")).read().replace("toBe(2)", "toBe(4)"))
    c("unchanged_since: an uncommitted change counts too", not unchanged_since(u_wt, u_base, ["t.spec.ts"])["t.spec.ts"]("old two"))
    shared = "import a from './a'\nbeforeEach(() => {\n  reset()\n})\nit('kept', () => {\n  expect(a()).toBe(1)\n})\n"
    imp_base = dc.fixture_commit(u_wt, "imp.spec.ts", shared, "a file with a shared setup")
    dc.fixture_commit(u_wt, "imp.spec.ts", shared.replace("'./a'\n", "'./a'\nimport b from './b'\n").replace("reset()", "reset(b)"), "import and setup changed")
    c("unchanged_since: a change outside every test (an import, a beforeEach) changes no test",
      unchanged_since(u_wt, imp_base, ["imp.spec.ts"])["imp.spec.ts"]("kept"))
    sf = setup_findings([("a.spec.ts > s > t1", "Error: Failed query: insert 1"), ("b.spec.ts > t3", "TypeError: x"),
                         ("a.spec.ts > s > t2", "Error: Failed query: insert 22")])
    c("setup_findings: the tests of one file with the same line (digits apart) share one line, the largest group first",
      sf == ["RED-RUN-SETUP: 2 tests of a.spec.ts (first: t1) \u2014 Error: Failed query: insert 1", "RED-RUN-SETUP: b.spec.ts > t3 \u2014 TypeError: x"])
    long = "web/" + "x" * 110 + ".spec.ts"
    c("setup_findings: a long name keeps the file's base name and the title",
      setup_findings([(long + " > suite > the title", "boom")]) == [f"RED-RUN-SETUP: {'x' * 110}.spec.ts > \u2026 > the title \u2014 boom"])
    fc = file_counts({"red": [("a > t", "stub", "")], "passed_new": ["b > t", "b > u"], "passed_existing": ["a > v"], "skipped": [], "skipped_existing": ["a > w"]})
    c("file_counts: the tests of each file per outcome",
      fc == {"a": {"red": 1, "passed_new": 0, "passed_existing": 1, "skipped": 0, "skipped_existing": 1},
             "b": {"red": 0, "passed_new": 2, "passed_existing": 0, "skipped": 0, "skipped_existing": 0}})
    c("vitest: an unchanged skipped test is a fact, not a finding",
      judge_vitest({"testResults": [{"name": "a.ts", "status": "passed", "assertionResults": [res("old skip", "skipped"), res("new skip", "skipped")]}]},
                   wt, ["a.ts"], [], {"a.ts": {"old skip"}.__contains__})["skipped_existing"] == ["a.ts > menu > old skip"])
    c("vitest: no split means every passed test is new",
      len(judge_vitest(data, wt, files, [], None)["passed_new"]) == 2)
    # end to end: a fake vitest copies the JSON file where run_tests.py asks for it
    jpath = os.path.join(tmp, "fake-results.json")
    json.dump(data, open(jpath, "w"))
    fake = os.path.join(tmp, "vitest")
    with open(fake, "w") as fh:
        fh.write("#!/bin/sh\nfor a in \"$@\"; do case $a in --outputFile.json=*) cp %s \"${a#--outputFile.json=}\";; esac; done\n"
                 "echo ' RUN  v3.2.4'; exit 1\n" % shlex.quote(jpath))
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
    args = ["--dossier", "W-9", "--root", main, "--worktree", wt, "--test-path", "web/menu.spec.ts", "--test-path", "web/gone.spec.ts",
            "--test-path", "web/broken.spec.ts"]
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--test-cmd", f"{fake} run", "--base", base)
    c("vitest end to end: judged from the JSON results", rc == 1 and "judged from the Vitest JSON results: 7 red (1 stub, 2 assert, 3 setup, 1 unknown)" in out)
    c("vitest end to end: counts, split and every finding line",
      "1 new or changed since " + base[:12] + ", 1 unchanged" in out and "RED-RUN-SETUP: web/menu.spec.ts > menu > db" in out
      and "passed against the stubs (vacuous candidates): web/menu.spec.ts > adds new" in out
      and "2 test(s) skipped (NOT VERIFIED" in out and "1 file(s) failed to load" in out
      and "1 named file(s) have no result in the run: web/gone.spec.ts" in out)
    c("vitest end to end: the reds of class unknown share one finding, and the log has its own step line",
      "1 failed test(s) with no failure text found (class unknown: judge each red by hand from the log; names: "
      "red_run.setup_or_unknown in the evidence file): web/menu.spec.ts > menu > empty" in out
      and re.search(r"\[ok\] red-run-log — \S+red-run\.log\n", out) is not None and "red-run-unknown" not in out and "full log" not in out)
    ev = os.path.join(main, ".git", "asd-drivers", "driver-evidence", "W-9")
    rr = json.load(open(os.path.join(ev, sorted(os.listdir(ev))[-1])))["facts"]["red_run"]
    c("vitest end to end: the evidence carries source, lists and the old keys",
      rr["source"] == "vitest-json" and rr["passed_existing"] == ["web/menu.spec.ts > menu > keeps old"] and len(rr["skipped"]) == 2
      and rr["failure_classes"]["setup"] == 3 and rr["other_files"]["files"] == 1 and rr["no_result"] == ["web/gone.spec.ts"]
      and rr["failed_to_load"][0]["file"] == "web/broken.spec.ts" and "red" in rr and "failing_first_line" in rr)
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--test-cmd", f"{fake} run")
    c("vitest end to end: without --base the split is not done", "no --base, no split" in out)
    many = {"testResults": [{"name": os.path.join(real, "web/gone.spec.ts"), "status": "passed", "message": "",
                             "assertionResults": [res(f"a long test title number {i} that passes on the stub", "passed") for i in range(12)]}]}
    json.dump(many, open(jpath, "w"))
    rc, out = dc.run_self("strength_gate_prep.py", "--dossier", "W-9", "--root", main, "--worktree", wt, "--test-path", "web/gone.spec.ts",
                          "--test-cmd", f"{fake} run")
    c("vitest end to end: a long candidate list is a count, the place of the names and the files",
      rc == 1 and "passed against the stubs (vacuous candidates): 12 (names: red_run.passed_new in the evidence file); "
      "every test passed in 1 file(s) (red_run.every_test_passed); 1 file(s) (gone.spec.ts 12)" in out)
    rr = json.load(open(os.path.join(ev, sorted(os.listdir(ev))[-1])))["facts"]["red_run"]
    c("vitest end to end: the evidence names the files in which every test passed, and the counts per file",
      rr["every_test_passed"] == ["web/gone.spec.ts"] and rr["by_file"]["web/gone.spec.ts"]["passed_new"] == 12 and len(rr["passed_new"]) == 12)
    # one test file, one red: clean with a stub red, a finding with a red that has no text
    one = ["--dossier", "W-9", "--root", main, "--worktree", wt, "--test-path", "web/gone.spec.ts", "--test-cmd", f"{fake} run"]

    def only(*results):
        json.dump({"testResults": [{"name": os.path.join(real, "web/gone.spec.ts"), "status": "failed", "message": "",
                                    "assertionResults": list(results)}]}, open(jpath, "w"))

    only(res("never ran", "failed", ["Error: not implemented\n    at f (a.ts:1:1)"], anc=()))
    rc, out = dc.run_self("strength_gate_prep.py", *one)
    c("vitest end to end: every test red at the stub is a clean run", rc == 0 and "verdict=clean" in out and "[ok] red-run —" in out)
    only(res("never ran", "failed", [], anc=()))
    rc, out = dc.run_self("strength_gate_prep.py", *one)
    c("vitest end to end: a red of class unknown alone is a finding, not a clean run",
      rc == 1 and "[finding] red-run —" in out and "1 failed test(s) with no failure text found" in out)
    only(res("never ran", "failed", ["Error: not implemented\n    at f (a.ts:1:1)"], anc=()))
    rc, out = dc.run_self("strength_gate_prep.py", *one, "--test-path", "web/aliased.ts")
    c("vitest end to end: a file named itself with no result is a finding, whatever its name and its test calls",
      rc == 1 and "1 named file(s) have no result in the run: web/aliased.ts" in out)
    rc, out = dc.run_self("strength_gate_prep.py", *one, "--test-path", "web/nope.spec.ts")
    c("a --test-path that does not exist among others is a finding, and the run goes on",
      rc == 1 and "[finding] test-paths — 1 of 2 --test-path entry not found in the worktree: web/nope.spec.ts" in out
      and "test path not found, so nothing under it was read or judged: web/nope.spec.ts" in out and "[ok] red-run —" in out)
    # more findings than the digest shows: the red-run lines stay, the scope line keeps its step
    words = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet", "kilo")
    only(*[res(f"case {w}", "failed", [f"Error: Failed query {w}\n    at q (db.js:1:1)"], anc=()) for w in words])
    dc.fixture_write(wt, "stray.txt", "x\n")
    rc, out = dc.run_self("strength_gate_prep.py", *one)
    os.remove(os.path.join(wt, "stray.txt"))
    c("the digest keeps the red-run lines when there are more than ten findings; the scope finding keeps its step line",
      rc == 1 and out.count("! RED-RUN-SETUP:") == 10 and "(+2 more findings in the evidence file)" in out
      and "! scope:" not in out and "[finding] scope — 1 path(s) outside the named TEST_PATHS: stray.txt" in out)
    json.dump(data, open(jpath, "w"))
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--test-cmd", f"{fake} run", "--base", "no-such-ref")
    c("an unknown --base is a surprise", rc == 2 and "is not a commit" in out)


def selftest_inputs(c, tf, tmp: str, main: str, src: str, log_cmd: str) -> None:
    """--base on a text log, several reports, the default report folder and --skip-banner."""
    wt = os.path.join(tmp, "y")
    dc.fixture_repo(wt)
    base = dc.fixture_commit(wt, "tests/t.rs", "#[test]\nfn vacuous_one() {\n    assert!(f().is_some());\n}\n", "old tests")
    dc.fixture_commit(wt, "tests/t.rs", src.split("def test_py")[0], "new tests")
    args = ["--dossier", "W-1", "--root", main, "--worktree", wt, "--test-path", "tests/t.rs", "--test-cmd", f"sh -c \"{log_cmd}\""]
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--base", base)
    c("--base on a text log: a passed test whose name existed is not a candidate",
      "passed against the stubs" not in out and "1 passed with a name that existed at " + base in out)
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--base", dc.fixture_git(wt, "rev-parse", "HEAD~1").strip() + "~0")
    c("--base: the same commit by another spelling gives the same split", "passed against the stubs" not in out)
    rc, out = dc.run_self("strength_gate_prep.py", *args)
    c("no --base: the passed test is a candidate, as before", "passed against the stubs (vacuous candidates): vacuous_one" in out)
    # reports: the checklist holds two members, each report names one
    dc.fixture_write(main, ".discovery/checklists/W-1.md", "- Flush.add — return: gives 3\n- Flush.drop — error: refuses\n")
    r1, r2 = os.path.join(tmp, "r1.md"), os.path.join(tmp, "r2.md")
    open(r1, "w").write("covered Flush.add\n")
    open(r2, "w").write("covered Flush.drop\n")
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--report", r1)
    c("one report leaves a member uncovered", "Flush.drop" in out and "absent from the 1 report(s) read" in out)
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--report", r1, "--report", r2)
    c("two --report: a member is covered by the union", "uncovered checklist members" not in out and "all 2 members named in the 2 report(s)" in out)
    folder = os.path.join(tmp, "reports")
    os.makedirs(os.path.join(folder, "sub"))
    for n, r in (("a.md", r1), ("b.md", r2)):
        open(os.path.join(folder, n), "w").write(open(r).read())
    open(os.path.join(folder, "sub", "c.md"), "w").write("Flush.nothing\n")
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--report", folder)
    c("a --report folder: every regular file directly in it", "all 2 members named in the 2 report(s)" in out)
    rc, out = dc.run_self("strength_gate_prep.py", *args, "--report", os.path.join(tmp, "nope.md"))
    c("a --report path that does not exist is a surprise", rc == 2 and "--report path not found" in out)
    rc, out = dc.run_self("strength_gate_prep.py", *args)
    c("no report and no default folder: the step is skipped", "uncovered checklist members" not in out)
    for n, r in (("a.md", r1), ("b.md", r2)):
        dc.fixture_write(wt, f".agent-staging/reports/{n}", open(r).read())
    rc, out = dc.run_self("strength_gate_prep.py", *args)
    c("no --report: the default folder .agent-staging/reports is read", "all 2 members named in the 2 report(s)" in out)
    rc, out = dc.run_self("strength_gate_prep.py", "--dossier", "W-9", *args[2:])
    c("reports but no checklist file: a finding, and the red-run still runs",
      rc == 1 and "coverage not checked: no checklist file at " in out and "red-run" in out and "STOPPED AT" not in out)
    # skip banner
    banner_cmd = log_cmd.replace("printf 'running 2 tests", "printf 'SKIP-NO-DB stack is down\\nrunning 2 tests")
    args2 = args[:-1] + [f"sh -c \"{banner_cmd}\""]
    rc, out = dc.run_self("strength_gate_prep.py", *args2, "--skip-banner", "^SKIP-NO-DB")
    c("--skip-banner: a banner line is a NOT VERIFIED finding",
      "1 test(s) returned early through the skip banner (NOT VERIFIED, neither red nor green): SKIP-NO-DB stack is down" in out)
    rc, out = dc.run_self("strength_gate_prep.py", *args2)
    c("no --skip-banner: no banner finding", "returned early" not in out)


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
    c("`expected` and `actual`: a capital, a colon or the start of a line make class assert; a parser's or a type error's words inside a line are setup",
      [classify_failure(t) for t in (
          "Values differ\nExpected: 3\nActual:   4",
          "Error Trace:\tx_test.go:10\nError:\tNot equal:\n\texpected: 1\n\tactual  : 2",
          "Not equal:\n\tactual  : 2",
          "thread 't' panicked at src/lib.rs:5:9:\nexpected NotFound, got Ok(())",
          "called `Result::unwrap()` on an `Err` value: Error(\"expected value\", line: 1, column: 1)",
          "TypeError: expected str, bytes or os.PathLike object, not NoneType",
          "ValueError: not enough values to unpack (expected 2, got 0)",
          "SyntaxError: expected ':'",
          "System.InvalidOperationException : the actual value is missing")] == ["assert"] * 4 + ["setup"] * 5)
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
        args = ["--dossier", "W-1", "--root", main, "--worktree", wt, "--test-path", "tests/t.rs", "--report", rep, "--test-cmd", f"sh -c \"{log_cmd}\""]
        rc, out = dc.run_self("strength_gate_prep.py", *args)
        c("findings exit 1", rc == 1 and "verdict=findings" in out)
        c("vacuous candidate named", "vacuous_one" in out)
        c("the red-run findings come first, then the coverage and the weak-pattern lines",
          -1 < out.find("! passed against the stubs") < out.find("! uncovered checklist members") < out.find("! weak-pattern flags"))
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
        rc, out = dc.run_self("strength_gate_prep.py", *args[:-1], f"sh -c \"{setup_cmd}\"")
        c("a setup-class red is a RED-RUN-SETUP finding", rc == 1 and "RED-RUN-SETUP: vacuous_one" in out and "ParseError" in out)
        data = json.load(open(os.path.join(ev, sorted(os.listdir(ev))[-1])))
        c("evidence carries the class counts", data["facts"]["red_run"]["failure_classes"] == {"stub": 1, "assert": 0, "setup": 1, "unknown": 0})
        dc.fixture_write(wt, ".discovery/dossiers/W-1-live.md", "---\nid: W-1\n---\n## Build log\n- x\n")
        rc, out = dc.run_self("strength_gate_prep.py", *args)
        c("the live dossier edited in the worktree is not a scope finding", "outside the named TEST_PATHS" not in out)
        os.remove(os.path.join(wt, ".discovery", "dossiers", "W-1-live.md"))
        dc.fixture_write(wt, "tests/extra.rs", "x\n")
        rc, out = dc.run_self("strength_gate_prep.py", *args)
        c("an uncommitted path outside TEST_PATHS is a scope finding", "outside the named TEST_PATHS" in out)
        rc, out = dc.run_self("strength_gate_prep.py", "--dossier", "W-1", "--root", main, "--worktree", wt, "--test-path", "nope/")
        c("no such test path is a surprise", rc == 2)
        rc, out = dc.run_self("strength_gate_prep.py", "--dossier", "W-1", "--root", main, "--test-path", "nope/", cwd=wt)
        c("no --worktree: the working directory's git root is X", rc == 2 and "none of the --test-path entries exists" in out)
        # derived from the staged payloads: no --test-path, no --dossier (the payload's DOSSIER path names it)
        dc.fixture_write(main, ".discovery/dossiers/W-1-slug.md", "---\nid: W-1\n---\n")
        dc.fixture_write(wt, ".agent-staging/payloads/ut.md",
                         f"WORKTREE_DIR: {wt}\nDOSSIER: {main}/.discovery/dossiers/W-1-slug.md\nTEST_PATHS: |\n  {wt}/tests/t.rs,\n  {wt}/tests/nope.rs\n  /elsewhere/x.rs\n")
        c("derive_test_paths: existing paths inside the worktree, relative", dc.derive_test_paths(wt) == ["tests/t.rs"])
        c("derive_dossier: the one ID the payload paths agree on", dc.derive_dossier(main, wt) == "W-1")
        rc, out = dc.run_self("strength_gate_prep.py", "--root", main, "--report", rep, "--test-cmd", f"sh -c \"{log_cmd}\"", cwd=wt)
        c("no --worktree, --dossier or --test-path: all derived, the run proceeds", rc == 1 and "dossier=W-1" in out and "vacuous_one" in out)
        dc.fixture_write(wt, ".agent-staging/payloads/ut2.md", "DOSSIER: /r/.discovery/dossiers/W-2-other.md\nTEST_PATHS: tests/t.rs\n")
        c("payloads that name two dossiers derive none", dc.derive_dossier(main, wt) is None)
        rc, out = dc.run_self("strength_gate_prep.py", "--root", main, cwd=wt)
        c("an underivable --dossier stays a clear surprise", rc == 2 and "--dossier is required" in out)
        # staging removed after the waves: the dossier's criteria owners stand in for the payloads' TEST_PATHS
        import shutil
        shutil.rmtree(os.path.join(wt, ".agent-staging"))
        dc.fixture_write(main, ".discovery/dossiers/W-1-slug.md",
                         "---\nid: W-1\n---\n1. It works (owner: tests/t.rs; env: local)\n2. Gone (owner: tests/nope.rs; env: local)\n")
        c("derive_test_paths_from_dossier: existing owners only", dc.derive_test_paths_from_dossier(main, "W-1", wt) == ["tests/t.rs"])
        rc, out = dc.run_self("strength_gate_prep.py", "--root", main, "--dossier", "W-1", "--report", rep, "--test-cmd", f"sh -c \"{log_cmd}\"", cwd=wt)
        c("no payload and no --test-path: the criteria owners are the test paths, the run proceeds", rc == 1 and "vacuous_one" in out)
        dc.fixture_write(main, ".discovery/dossiers/W-1-slug.md", "---\nid: W-1\n---\nno owners here\n")
        rc, out = dc.run_self("strength_gate_prep.py", "--root", main, "--dossier", "W-1", cwd=wt)
        c("no payload and no owner stays a clear surprise", rc == 2 and "at least one --test-path is required" in out)
        selftest_vitest(c, tf, tmp, main)
        selftest_inputs(c, tf, tmp, main, src, log_cmd)
    return c.report()


if __name__ == "__main__":
    sys.exit(dc.drive("strength_gate_prep", None, build_parser, run, selftest, derive=("worktree", "dossier")))
