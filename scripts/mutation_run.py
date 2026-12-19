#!/usr/bin/env python3
"""The mechanical runner of the Phase 6 mutation check (#861).

The orchestrator still WRITES the mutants (references/work-on/phase-6-conditional.md, "Mutation check");
this script RUNS them: it picks each mutant's specs from the importer graph, proves the baseline green,
applies one mutant at a time, runs its specs, records KILLED or SURVIVED, and reverts byte-exactly.

# Usage

    mutation_run.py --root WORKTREE --table MUTANTS.json --test-cmd 'CMD {files}'
        [--log DOSSIER] [--max N] [--timeout SECONDS]
    mutation_run.py --selftest

# The mutant table

A JSON file: a list of rows (or `{"rows": [...]}`). One row per mutant:

    {"id": "M1",                       # unique
     "surface": "primary",             # the surface it belongs to (primary, usage, a floor surface)
     "checklist": "retries are bounded",  # the PROMISE_CHECKLIST member the mutant tests
     "file": "src/retry.py",           # the mutated file, relative to --root
     "find": "max_tries = 3",          # exact text; must occur EXACTLY ONCE in the file
     "replace": "max_tries = 0",       # what the mutant puts there
     "member": "retry",                # the mutated member's name (a qualified `T.m` uses `m`)
     "specs": ["tests/test_retry.py"]} # optional: the specs the orchestrator chose

# Spec selection (never the source file's name)

For each row the runner takes the specs that import the mutated file, directly or through one re-export
(`affected_literals.py importers`, called in-process), and keeps those whose text names the member. A row
that lists `specs` is refused when none of them is in the importer set:
`REFUSED: <id> — no listed spec imports <file>`; a find text that does not occur exactly once is refused
too. Every refusal is reported before any mutant runs, and the exit code is 1. A row no spec imports (or
no importing spec names the member) is `NO-IMPORTER`: the mutant says nothing about any test, it is not a
survivor, and the member goes on the CI-only line.

# The run

1. The tree must be clean (`git status --porcelain` empty), else exit 2.
2. The baseline runs once on the union of every row's specs; a red baseline exits 2 with nothing applied.
3. Per mutant: apply, run `--test-cmd` with `{files}` replaced by its specs (shell-quoted, space separated),
   record `KILLED` (the command failed) or `SURVIVED` (it passed), revert the file byte for byte in a
   `finally`, so an interrupt reverts too. The command runs with PYTHONDONTWRITEBYTECODE=1 (a stale .pyc would hide a mutant). A run past `--timeout` (default 600 s) counts as KILLED.
4. `--max N` caps the mutants applied this sitting; the rows not reached print as `UNREACHED:` and are
   logged, never dropped. Run the script again for the rest.
5. At the end `git status --porcelain` must be clean again, else exit 2.

Output, and with `--log DOSSIER` the same lines in `## Build log` (the formats review_context.py reads):

    MUTATION: <k> killed, <id> SURVIVED at <file>:<line> [surface <name>]     one per surface
    MUTATION: <k> killed, 0 survived [surface <name>]
    MUTATION: NO-IMPORTER <id> <file> — ...
    MUTATION: UNREACHED <id>[, <id>...] — --max N

Exit codes: 0 the run finished (survivors are findings, not errors: route them per the phase doc); 1 a row
was refused; 2 unusable input, a dirty tree, a red baseline, or a tree left dirty. Python 3 standard
library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import affected_literals as al  # noqa: E402

GIT = "/usr/bin/git" if os.path.exists("/usr/bin/git") else "git"
REQUIRED = ("id", "surface", "checklist", "file", "find", "replace", "member")


class Unusable(Exception):
    """Exit 2: the input or the tree cannot be run."""


def git_porcelain(root: str) -> list[str]:
    p = subprocess.run([GIT, "-C", root, "status", "--porcelain"], capture_output=True, text=True)
    if p.returncode != 0:
        raise Unusable(f"{root} is not a git work tree: {p.stderr.strip()[:120]}")
    return [ln for ln in p.stdout.splitlines() if ln.strip()]


def load_table(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise Unusable(f"cannot read the mutant table {path}: {exc}")
    rows = data.get("rows") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        raise Unusable("the mutant table holds no rows")
    seen: set[str] = set()
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise Unusable(f"row {i + 1} is not an object")
        missing = [k for k in REQUIRED if not isinstance(row.get(k), str) or (k != "replace" and not row[k])]
        if missing:
            raise Unusable(f"row {row.get('id', i + 1)}: missing or empty {', '.join(missing)}")
        if row["id"] in seen:
            raise Unusable(f"duplicate id {row['id']}")
        seen.add(row["id"])
        if row["find"] == row["replace"]:
            raise Unusable(f"row {row['id']}: find and replace are the same text")
        if not isinstance(row.get("specs", []), list):
            raise Unusable(f"row {row['id']}: specs must be a list")
    return rows


def importer_graph(root: str):
    files = al._tracked_sources(root)
    imports, reexports = al.import_graph(root, files)
    return files, imports, reexports


def row_specs(root: str, row: dict, graph) -> tuple[list[str], str | None]:
    """(specs to run, a refusal reason or None). An empty list with no refusal is NO-IMPORTER."""
    files, imports, reexports = graph
    reasons, _ = al.affected_by_importers(files, imports, reexports, [row["file"]])
    importers = sorted(reasons)
    name = re.split(r"[.:#]+", row["member"])[-1]
    pat = re.compile(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])")
    named = []
    for spec in importers:
        try:
            with open(os.path.join(root, spec), encoding="utf-8", errors="replace") as fh:
                if pat.search(fh.read()):
                    named.append(spec)
        except OSError:
            continue
    listed = [os.path.normpath(s) for s in row.get("specs") or []]
    if listed:
        kept = [s for s in listed if s in importers]
        if not kept:
            return [], f"REFUSED: {row['id']} — no listed spec imports {row['file']}"
        return kept, None
    return named, None


def count_occurrences(root: str, row: dict) -> tuple[int, int]:
    """(occurrences of find in the file, 1-based line of the first one)."""
    try:
        with open(os.path.join(root, row["file"]), "rb") as fh:
            data = fh.read()
    except OSError:
        return 0, 0
    needle = row["find"].encode("utf-8")
    n = data.count(needle)
    first = data.find(needle)
    return n, (data.count(b"\n", 0, first) + 1 if first >= 0 else 0)


def run_cmd(root: str, test_cmd: str, specs: list[str], timeout: int) -> int:
    """The test command's exit code; a run past the timeout is 124 (a mutant that hangs is killed)."""
    cmd = test_cmd.replace("{files}", " ".join(shlex.quote(s) for s in specs))
    try:
        # no bytecode cache: a one-character mutant keeps the file's size and can keep its mtime, so a stale .pyc would hide it
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(cmd, shell=True, cwd=root, capture_output=True, timeout=timeout, env=env).returncode
    except subprocess.TimeoutExpired:
        return 124


def apply_and_run(root: str, row: dict, specs: list[str], runner) -> int:
    """Apply the mutant, run `runner(specs)`, and put the file back byte for byte, whatever happens."""
    path = os.path.join(root, row["file"])
    with open(path, "rb") as fh:
        original = fh.read()
    mutated = original.replace(row["find"].encode("utf-8"), row["replace"].encode("utf-8"), 1)
    try:
        with open(path, "wb") as fh:
            fh.write(mutated)
        return runner(specs)
    finally:
        with open(path, "wb") as fh:
            fh.write(original)


def summarize(results: list[dict]) -> list[str]:
    """One `MUTATION:` line per surface, in first-seen order."""
    order: list[str] = []
    for r in results:
        if r["surface"] not in order:
            order.append(r["surface"])
    lines = []
    for surface in order:
        rs = [r for r in results if r["surface"] == surface]
        killed = sum(1 for r in rs if r["verdict"] == "KILLED")
        survivors = [r for r in rs if r["verdict"] == "SURVIVED"]
        tail = ", ".join(f"{r['id']} SURVIVED at {r['file']}:{r['line']}" for r in survivors) or "0 survived"
        lines.append(f"MUTATION: {killed} killed, {tail} [surface {surface}]")
    return lines


def run(args, runner=None) -> int:
    root = os.path.abspath(args.root)
    out: list[str] = []

    def say(line: str) -> None:
        out.append(line)
        print(line)

    dirty = git_porcelain(root)
    if dirty:
        raise Unusable(f"the tree is dirty ({len(dirty)} path(s): {', '.join(dirty[:3])}): commit or clean it first")
    rows = load_table(args.table)
    graph = importer_graph(root)

    refused: list[str] = []
    plan: list[tuple[dict, list[str], int]] = []
    noimp: list[dict] = []
    for row in rows:
        n, line = count_occurrences(root, row)
        if n != 1:
            refused.append(f"REFUSED: {row['id']} — find text occurs {n} time(s) in {row['file']}, it must occur exactly once")
            continue
        specs, why = row_specs(root, row, graph)
        if why:
            refused.append(why)
        elif not specs:
            noimp.append(row)
        else:
            plan.append((row, specs, line))
    for r in refused:
        say(r)
    if refused:
        say(f"mutation_run: {len(refused)} row(s) refused; nothing was applied. Fix the table and re-run.")
        return 1

    run_specs = runner or (lambda specs: run_cmd(root, args.test_cmd, specs, args.timeout))
    union = sorted({s for _, specs, _ in plan for s in specs})
    if union:
        base_rc = run_specs(union)
        if base_rc != 0:
            say(f"BASELINE: red (exit {base_rc}) on {len(union)} spec(s): nothing applied. Fix the baseline or log why the check could not run.")
            return 2
        say(f"BASELINE: green on {len(union)} spec(s)")

    results: list[dict] = []
    cap = args.max if args.max and args.max > 0 else len(plan)
    reached, unreached = plan[:cap], plan[cap:]
    try:
        for row, specs, line in reached:
            rc = apply_and_run(root, row, specs, run_specs)
            verdict = "KILLED" if rc != 0 else "SURVIVED"
            results.append({"id": row["id"], "surface": row["surface"], "file": row["file"], "line": line, "verdict": verdict})
            say(f"MUTANT: {row['id']} {verdict} (exit {rc}) [{row['surface']}] {row['checklist']} — {row['file']}:{line}, "
                f"{len(specs)} spec(s): {', '.join(specs[:3])}")
    finally:
        left = git_porcelain(root)
    if left:
        raise Unusable(f"the tree is not clean after the run: {', '.join(left[:3])} — revert it by hand (git checkout -- <path>)")

    log_lines = summarize(results)
    for row in noimp:
        log_lines.append(f"MUTATION: NO-IMPORTER {row['id']} {row['file']} — no spec imports it and names {row['member']}; "
                         "the mutant says nothing about any test (CI-only line)")
    if unreached:
        ids = ", ".join(r["id"] for r, _, _ in unreached)
        log_lines.append(f"MUTATION: UNREACHED {ids} — --max {cap}")
        for r, _, _ in unreached:
            say(f"UNREACHED: {r['id']} [{r['surface']}] {r['checklist']} — {r['file']} (--max {cap}; run the script again)")
    for line in log_lines:
        say(line)
    if args.log:
        import dossier_edit
        say(dossier_edit.log_or_say(args.log, log_lines))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="the worktree to mutate (a clean throwaway branch)")
    ap.add_argument("--table", help="the mutant table, JSON (see above)")
    ap.add_argument("--test-cmd", help="the test command; {files} is replaced by the mutant's specs")
    ap.add_argument("--log", metavar="DOSSIER", help="append the MUTATION lines to this dossier's ## Build log")
    ap.add_argument("--max", type=int, default=0, help="apply at most N mutants this sitting; the rest print as UNREACHED")
    ap.add_argument("--timeout", type=int, default=600, help="seconds one test run may take (past it the mutant is killed)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()
    if not (args.root and args.table and args.test_cmd):
        ap.error("--root, --table and --test-cmd are required")
    if "{files}" not in args.test_cmd:
        ap.error("--test-cmd must carry {files}")
    try:
        return run(args)
    except Unusable as exc:
        print(f"mutation_run: {exc}", file=sys.stderr)
        return 2
    except al.Surprise as exc:
        print(f"mutation_run: {exc}", file=sys.stderr)
        return 2


# -------------------------------------------------------------------- selftest

SPEC_RUNNER = """import os, subprocess, sys
env = dict(os.environ, PYTHONPATH=os.getcwd(), PYTHONDONTWRITEBYTECODE="1")
bad = 0
for spec in sys.argv[1:]:
    if subprocess.run([sys.executable, spec], env=env).returncode != 0:
        bad = 1
sys.exit(bad)
"""


def selftest() -> int:
    import contextlib
    import io

    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)
            print("SELFTEST FAIL  " + name)

    def call(argv: list[str]) -> tuple[int, str]:
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            try:
                rc = main(argv)
            except SystemExit as exit_:
                rc = int(exit_.code or 0)
        return rc, buf.getvalue() + err.getvalue()

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "r")

        def put(rel: str, text: str) -> None:
            full = os.path.join(root, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)

        def g(*a: str) -> str:
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
            return subprocess.run([GIT, "-C", root, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                  capture_output=True, text=True, env=env).stdout

        os.makedirs(root)
        g("init", "-q")
        put("src/calc.py", "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n\n\ndef twice(a):\n    return a + a\n    # a + a\n")
        put("src/orphan.py", "def lonely():\n    return 1\n")
        put("tests/test_calc.py", "from src.calc import add, mul, twice\nassert add(2, 3) == 5\nassert mul(2, 2) == 4\nassert twice(2) == 4\n")
        put("tests/test_other.py", "assert 1 + 1 == 2  # mentions add but imports nothing\n")
        put("runspecs.py", SPEC_RUNNER)
        g("add", "-A")
        g("commit", "-q", "-m", "base")
        cmd = f"{shlex.quote(sys.executable)} runspecs.py {{files}}"
        tpath = os.path.join(tmp, "t.json")

        def table(rows: list[dict]) -> None:
            with open(tpath, "w", encoding="utf-8") as fh:
                json.dump(rows, fh)

        def row(i: str, **kw) -> dict:
            base = {"id": i, "surface": "primary", "checklist": "adds", "file": "src/calc.py",
                    "find": "return a + b", "replace": "return a - b", "member": "add"}
            base.update(kw)
            return base

        def argv(*extra: str) -> list[str]:
            return ["--root", root, "--table", tpath, "--test-cmd", cmd, *extra]

        snap = open(os.path.join(root, "src/calc.py"), "rb").read()
        dossier = os.path.join(tmp, "W-001-x.md")
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-001\n---\n\n# T\n\n## Build log\n\n- first\n")

        # killed + survived + NO-IMPORTER, logged
        table([row("M1"), row("M2", checklist="muls", find="return a * b", replace="return a + b", member="mul"),
               row("M3", file="src/orphan.py", find="return 1", replace="return 2", member="lonely", surface="floor")])
        rc, out = call(argv("--log", dossier))
        check("a killed and a surviving mutant run, exit 0", rc == 0 and "MUTANT: M1 KILLED" in out and "MUTANT: M2 SURVIVED (exit 0)" in out)
        check("the per-surface line names the survivor with file:line",
              "MUTATION: 1 killed, M2 SURVIVED at src/calc.py:6 [surface primary]" in out)
        check("a row no spec imports is NO-IMPORTER, not a survivor", "MUTATION: NO-IMPORTER M3 src/orphan.py" in out and "M3 SURVIVED" not in out)
        check("the baseline ran green once before any mutant", out.index("BASELINE: green") < out.index("MUTANT: M1"))
        check("every mutated file is back byte for byte and the tree is clean",
              open(os.path.join(root, "src/calc.py"), "rb").read() == snap and not g("status", "--porcelain").strip())
        log = open(dossier, encoding="utf-8").read()
        check("--log appends the MUTATION lines", "- MUTATION: 1 killed, M2 SURVIVED at src/calc.py:6" in log)
        import review_context as rc_mod
        check("review_context's MUTANT_LINE reads the logged lines",
              all(rc_mod.MUTANT_LINE.search(x) for x in log.splitlines() if x.startswith("- MUTATION")))

        # refused: a listed spec that does not import the file; and nothing ran
        table([row("M1"), row("M4", specs=["tests/test_other.py"])])
        rc, out = call(argv())
        check("a row whose listed specs do not import the file is refused before any mutant",
              rc == 1 and "REFUSED: M4 — no listed spec imports src/calc.py" in out and "MUTANT:" not in out and "BASELINE" not in out)
        table([row("M1", specs=["tests/test_calc.py"])])
        rc, out = call(argv())
        check("a listed spec that does import the file is accepted", rc == 0 and "MUTANT: M1 KILLED" in out)

        # find text not unique / absent
        table([row("M5", find="return a")])
        rc, out = call(argv())
        check("a find text that is not unique is refused", rc == 1 and "REFUSED: M5" in out and "occurs 3 time(s)" in out)
        table([row("M6", find="return zzz")])
        rc, out = call(argv())
        check("a find text that is absent is refused", rc == 1 and "occurs 0 time(s)" in out)

        # red baseline
        put("tests/test_calc.py", "from src.calc import add, mul\nassert add(2, 3) == 6\n")
        g("commit", "-q", "-am", "red")
        table([row("M1")])
        rc, out = call(argv())
        check("a red baseline exits 2 with nothing applied", rc == 2 and "BASELINE: red" in out and "MUTANT:" not in out
              and open(os.path.join(root, "src/calc.py"), "rb").read() == snap)
        put("tests/test_calc.py", "from src.calc import add, mul, twice\nassert add(2, 3) == 5\nassert mul(2, 2) == 4\nassert twice(2) == 4\n")
        g("commit", "-q", "-am", "green")

        # dirty tree refused
        put("src/orphan.py", "def lonely():\n    return 3\n")
        table([row("M1")])
        rc, out = call(argv())
        check("a dirty tree is refused, exit 2", rc == 2 and "dirty" in out)
        g("checkout", "--", "src/orphan.py")

        # an exception while a mutant is applied reverts the file
        table([row("M1")])
        args = argparse.Namespace(root=root, table=tpath, test_cmd=cmd, log=None, max=0, timeout=60)

        def boom(specs: list[str]) -> int:
            if open(os.path.join(root, "src/calc.py"), encoding="utf-8").read().count("a - b"):
                raise KeyboardInterrupt
            return 0

        raised = False
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                run(args, runner=boom)
            except KeyboardInterrupt:
                raised = True
        check("an interrupt mid-mutant reverts the file byte for byte",
              raised and open(os.path.join(root, "src/calc.py"), "rb").read() == snap and not g("status", "--porcelain").strip())

        # --max with UNREACHED
        table([row("M1"), row("M2", checklist="muls", find="return a * b", replace="return a + b", member="mul"),
               row("M7", checklist="twice", find="return a + a", replace="return a", member="twice")])
        rc, out = call(argv("--max", "1", "--log", dossier))
        check("--max caps the mutants applied and lists the unreached rows",
              rc == 0 and out.count("MUTANT:") == 1 and "UNREACHED: M2" in out and "UNREACHED: M7" in out)
        check("the unreached rows are logged, never dropped", "MUTATION: UNREACHED M2, M7 — --max 1" in open(dossier, encoding="utf-8").read())
        # a member no importing spec names: NO-IMPORTER too
        table([row("M7", find="return a + a", replace="return a", member="ghost")])
        rc, out = call(argv())
        check("a member no importing spec names is NO-IMPORTER", rc == 0 and "NO-IMPORTER M7" in out and "MUTANT:" not in out)

        # CRLF bytes survive
        put("src/crlf.py", "def c():\r\n    return 1\r\n")
        put("tests/test_crlf.py", "from src.crlf import c\r\nassert c() == 1\r\n")
        g("add", "-A")
        g("commit", "-q", "-m", "crlf")
        table([row("M8", file="src/crlf.py", find="return 1", replace="return 2", member="c")])
        before = open(os.path.join(root, "src/crlf.py"), "rb").read()
        rc, out = call(argv())
        check("a CRLF file is restored byte for byte", rc == 0 and "M8 KILLED" in out and open(os.path.join(root, "src/crlf.py"), "rb").read() == before)

    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
