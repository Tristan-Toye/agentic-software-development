#!/usr/bin/env python3
"""List the changed lines no test executed, from a coverage file an earlier run left behind.

The reviewer is blind to the diff, and the `tests` lens is at its worst at the question "which
of the new lines does no test reach?". A coverage tool answers it exactly, but running one costs
minutes and compiles the repo, so this script NEVER runs tests: it reads a coverage file a gate
or a developer already produced (LCOV or Cobertura XML), intersects it with the lines the build
added or changed between `--base` and `--head`, and reports the executable ones with zero hits
as CURRENT-STATE ranges (`path:12-18`), never as diff text. A range is a reason to look, never a
verdict: the lens judges whether a test is missing or the code is unreachable by design. A
missing or stale coverage file is itself reported, always, so the owner can see why there is no
data.

# Usage

    rf_coverage.py --root DIR --base SHA [--head HEAD] [--coverage FILE ...] [--allow-stale]
                   [--max N=30] [--field] [--out FILE.json] [--log DOSSIER]
    rf_coverage.py --selftest

Without `--coverage` the search is, in order: the `ASD_COVERAGE_FILE` environment variable,
`lcov.info`, `coverage.lcov`, `coverage/lcov.info`, `target/llvm-cov/lcov.info`,
`target/lcov.info`, `coverage.xml`, `coverage/cobertura.xml` (the first that exists wins), then
every `coverage.cobertura.xml` under a `TestResults/` or `coverage/` directory (walk bounded to
depth 6; all of them are merged, as dotnet writes one per test project). Paths in a coverage file
resolve against `--root` and against the Cobertura `<source>` elements.

A coverage file older than the head commit's committer time is `stale`, and so is one that
`review_coverage_run.py` stamped for another head than `--head` ("produced for <sha>"): it is
reported and used only with `--allow-stale`.

Prints one line per range, at most `--max` of them (the rest are counted on a `... <n> more`
line, never dropped silently), then the summary, ALWAYS printed and always logged with `--log`:

    path:12-18  (7 lines)
    path  not in coverage data
    COVERAGE-GAPS: <n> changed lines not executed in <k> files (of <m> changed executable lines; from <file>)
    COVERAGE-GAPS: no coverage data — searched <the list actually searched>
    COVERAGE-GAPS: stale coverage data — <file> is older than <head sha> | was produced for <sha>, not <head sha>

`--field` prints the same as one `COVERAGE_GAPS: |` payload block; `--out FILE.json` writes the
ranges and the summary as JSON. Scanned: source files the build added or changed outside tests,
on added lines only; only lines the coverage data lists as executable count.

Exit codes: 0 in all three cases (gaps, none, no or stale data); 2 unusable input (not a git
repository, an unknown base, an unreadable `--coverage` file).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict

import code_nav
import review_coverage_run as rcr
import review_signals as rs

ENV_VAR = "ASD_COVERAGE_FILE"
FIXED = ["lcov.info", "coverage.lcov", "coverage/lcov.info", "target/llvm-cov/lcov.info",
         "target/lcov.info", "coverage.xml", "coverage/cobertura.xml"]
GLOB_NAME = "coverage.cobertura.xml"
WALK_DEPTH = 6
EXT = rs.SOURCE_EXT | {".cs"}
TEST_PATH = re.compile(rs.TEST_PATH.pattern + r"|(^|/)[^/]*Tests?/")

Cov = dict[str, dict[int, int]]


def find_files(root: str) -> tuple[list[str], list[str]]:
    """(coverage files found, places searched)."""
    searched: list[str] = []
    env = os.environ.get(ENV_VAR)
    searched.append(f"{ENV_VAR}={env}" if env else f"{ENV_VAR} (unset)")
    if env and os.path.isfile(env):
        return [env], searched
    for rel in FIXED:
        searched.append(rel)
        p = os.path.join(root, rel)
        if os.path.isfile(p):
            return [p], searched
    searched.append(f"**/{GLOB_NAME} under TestResults/ or coverage/ (depth {WALK_DEPTH})")
    found: list[str] = []
    skip = set(code_nav.SKIP_DIRS)
    for dirpath, dirs, files in os.walk(root):
        depth = os.path.relpath(dirpath, root).count(os.sep) + (0 if dirpath == root else 1)
        dirs[:] = sorted(d for d in dirs if d not in skip) if depth < WALK_DEPTH else []
        if GLOB_NAME in files:
            parts = os.path.relpath(dirpath, root).split(os.sep)
            if "TestResults" in parts or "coverage" in parts:
                found.append(os.path.join(dirpath, GLOB_NAME))
    return found, searched


def parse_lcov(text: str, into: Cov) -> None:
    cur: dict[int, int] | None = None
    for line in text.splitlines():
        if line.startswith("SF:"):
            cur = into.setdefault(line[3:].strip(), {})
        elif line.startswith("DA:") and cur is not None:
            parts = line[3:].split(",")
            try:
                n, hits = int(parts[0]), int(float(parts[1]))
            except (ValueError, IndexError):
                continue
            cur[n] = cur.get(n, 0) + hits
        elif line.startswith("end_of_record"):
            cur = None


def parse_cobertura(text: str, into: Cov, root: str) -> None:
    tree = ET.fromstring(text)
    sources = [s.text.strip() for s in tree.iter("source") if s.text and s.text.strip()]
    for cls in tree.iter("class"):
        name = cls.get("filename")
        if not name:
            continue
        key = resolve_name(name, sources, root)
        cur = into.setdefault(key, {})
        for ln in cls.iter("line"):
            try:
                n, hits = int(ln.get("number", "")), int(float(ln.get("hits", "0")))
            except ValueError:
                continue
            cur[n] = cur.get(n, 0) + hits


def resolve_name(name: str, sources: list[str], root: str) -> str:
    """The repo-relative form of a coverage file name when it can be proven, else the name as written."""
    name = name.replace("\\", "/")
    real_root = os.path.realpath(root)
    cands = [name] if os.path.isabs(name) else [os.path.join(root, name)] + [os.path.join(s, name) for s in sources]
    for c in cands:
        if os.path.exists(c):
            rel = os.path.relpath(os.path.realpath(c), real_root)
            if not rel.startswith(".."):
                return rel.replace(os.sep, "/")
    return name[2:] if name.startswith("./") else name


def load_coverage(paths: list[str], root: str) -> Cov:
    cov: Cov = {}
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as err:
            raise ValueError(f"cannot read coverage file {p}: {err}") from err
        if text.lstrip().startswith("<"):
            try:
                parse_cobertura(text, cov, root)
            except ET.ParseError as err:
                raise ValueError(f"{p} is not valid Cobertura XML: {err}") from err
        else:
            parse_lcov(text, cov)
    return cov


def lookup(cov: Cov, path: str, by_base: dict[str, list[str]]) -> dict[int, int] | None:
    if path in cov:
        return cov[path]
    for k in by_base.get(os.path.basename(path), []):
        kk = k.replace("\\", "/")
        if path.endswith("/" + kk) or kk.endswith("/" + path):
            return cov[k]
    return None


def ranges(zero: list[int], executable: list[int]) -> list[tuple[int, int, int]]:
    """Merge zero-hit lines that are neighbours among ALL the executable lines the coverage lists: (first, last, count)."""
    pos = {n: i for i, n in enumerate(sorted(executable))}
    out: list[list[int]] = []
    for n in sorted(zero):
        if out and pos[n] == pos[out[-1][1]] + 1:
            out[-1][1] = n
            out[-1][2] += 1
        else:
            out.append([n, n, 1])
    return [tuple(r) for r in out]  # type: ignore[misc]


def head_info(root: str, head: str) -> tuple[int, str]:
    committed = int(rs.git(root, "show", "-s", "--format=%ct", head).strip())
    sha = rs.git(root, "rev-parse", "--short=10", head).strip()
    return committed, sha


def foreign_head(root: str, head: str, files: list[str]) -> str:
    """The head SHA review_coverage_run.py stamped when it produced one of `files` for another head, else ''."""
    stamp = rcr.read_stamp(root)
    if not stamp or not stamp.get("head"):
        return ""
    mine = {os.path.realpath(os.path.join(root, f)) for f in rcr.produced(root, stamp.get("outputs", []))}
    if not any(os.path.realpath(f) in mine for f in files):
        return ""
    try:
        full = rs.git(root, "rev-parse", head).strip()
    except ValueError:
        return ""
    return "" if stamp["head"] == full else str(stamp["head"])


def report(root: str, base: str, head: str, cap: int, coverage: list[str] | None = None,
           allow_stale: bool = False) -> tuple[list[str], str, list[dict]]:
    """(listing lines, the summary line, ranges as dicts)."""
    committed, sha = head_info(root, head)
    if coverage:
        files, searched = list(coverage), []
    else:
        files, searched = find_files(root)
    if not files:
        return [], "COVERAGE-GAPS: no coverage data — searched " + ", ".join(searched), []
    stale = [f for f in files if os.path.getmtime(f) < committed]
    other = foreign_head(root, head, files)
    stale += [f for f in files if other and f not in stale]
    usable = files if allow_stale else [f for f in files if f not in stale]
    if not usable:
        why = f"was produced for {other[:10]}, not {sha}" if other else f"is older than {sha}"
        return [], f"COVERAGE-GAPS: stale coverage data — {display(stale[0], root)} {why}", []
    cov = load_coverage(usable, root)
    by_base: dict[str, list[str]] = defaultdict(list)
    for k in cov:
        by_base[os.path.basename(k)].append(k)
    paths, added = rs.added_lines(root, base, head)
    gaps: list[dict] = []
    absent: list[str] = []
    executable = 0
    for p in sorted(paths):
        if os.path.splitext(p)[1] not in EXT or TEST_PATH.search(p) or p not in added:
            continue
        data = lookup(cov, p, by_base)
        if data is None:
            absent.append(p)
            continue
        mine = sorted(n for n in added[p] if n in data)
        executable += len(mine)
        zero = [n for n in mine if data[n] == 0]
        for a, b, c in ranges(zero, sorted(data)):
            gaps.append({"path": p, "start": a, "end": b, "lines": c})
    lines = [f"{g['path']}:{g['start']}" + (f"-{g['end']}" if g["end"] != g["start"] else "")
             + f"  ({g['lines']} lines)" for g in gaps]
    lines += [f"{p}  not in coverage data" for p in absent]
    shown = lines[:cap]
    if len(lines) > cap:
        shown.append(f"... {len(lines) - cap} more (raise --max to list them)")
    n = sum(g["lines"] for g in gaps)
    k = len({g["path"] for g in gaps})
    src = ", ".join(display(f, root) for f in usable[:3]) + (f" +{len(usable) - 3}" if len(usable) > 3 else "")
    summary = (f"COVERAGE-GAPS: {n} changed lines not executed in {k} files "
               f"(of {executable} changed executable lines; from {src})")
    if stale and allow_stale:
        summary += f" (stale: produced for {other[:10]}, not {sha})" if other else f" (stale: older than {sha})"
    for p in absent:
        gaps.append({"path": p, "start": None, "end": None, "lines": 0, "note": "not in coverage data"})
    return shown, summary, gaps


def display(path: str, root: str) -> str:
    rel = os.path.relpath(path, root)
    return path if rel.startswith("..") else rel


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Changed executable lines no test ran (current state, a reason to look, never a verdict):"]
                        + ["  " + l for l in lines] if lines else [])
    return "COVERAGE_GAPS: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest

def selftest() -> int:
    failures = []

    def check(name, cond, detail=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    check("ranges merge across non-executable lines",
          ranges([3, 4, 9], [3, 4, 5, 9]) == [(3, 4, 2), (9, 9, 1)])
    check("ranges: a covered line in between splits",
          ranges([3, 5], [3, 4, 5]) == [(3, 3, 1), (5, 5, 1)], ranges([3, 5], [3, 4, 5]))
    check("ranges: neighbours among executable lines merge",
          ranges([3, 7], [3, 7, 9]) == [(3, 7, 2)], ranges([3, 7], [3, 7, 9]))
    cov: Cov = {}
    parse_lcov("SF:src/a.rs\nDA:1,0\nDA:2,5\nend_of_record\nSF:src/a.rs\nDA:1,2\nend_of_record\n", cov)
    check("lcov parses and sums records of one file", cov == {"src/a.rs": {1: 2, 2: 5}}, cov)

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "src"))
        os.makedirs(os.path.join(repo, "tests"))
        run = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, check=True)
        commit = lambda m: run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", m)
        put = lambda rel, txt: open(os.path.join(repo, rel), "w", encoding="utf-8").write(txt)
        run("init", "-q")
        commit_empty = lambda: run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
        commit_empty()
        put("src/a.rs", "".join(f"fn f{i}() {{}}\n" for i in range(1, 11)))
        put("src/b.rs", "fn b() {}\n")
        put("src/c.py", "x = 1\ny = 2\n")
        put("tests/t_test.rs", "fn t() {}\n")
        run("add", "-A")
        commit("change")

        # no data
        saved = os.environ.pop(ENV_VAR, None)
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("no data names what was searched", summary.startswith("COVERAGE-GAPS: no coverage data — searched ASD_COVERAGE_FILE (unset), lcov.info,")
              and "coverage/cobertura.xml" in summary, summary)

        lcov = os.path.join(repo, "lcov.info")
        put("lcov.info", "SF:src/a.rs\n" + "".join(f"DA:{i},{0 if i in (3, 4, 5, 9) else 1}\n" for i in range(1, 11))
            + "end_of_record\nSF:tests/t_test.rs\nDA:1,0\nend_of_record\n")
        future = time.time() + 100
        os.utime(lcov, (future, future))
        lines, summary, gaps = report(repo, "HEAD~1", "HEAD", 30)
        check("lcov: the ranges", lines[:2] == ["src/a.rs:3-5  (3 lines)", "src/a.rs:9  (1 lines)"], lines)
        check("lcov: a file missing from the data is listed", "src/b.rs  not in coverage data" in lines and "src/c.py  not in coverage data" in lines, lines)
        check("lcov: tests are skipped", all("t_test" not in l for l in lines), lines)
        check("lcov: the summary", summary == "COVERAGE-GAPS: 4 changed lines not executed in 1 files (of 10 changed executable lines; from lcov.info)", summary)
        block = field_block(lines, summary)
        check("the payload field is one block", block.startswith("COVERAGE_GAPS: |\n  COVERAGE-GAPS: 4") and "  src/a.rs:3-5" in block, block)
        cl, _, _ = report(repo, "HEAD~1", "HEAD", 1)
        check("a cap never drops silently", cl[-1].startswith("... ") and "more" in cl[-1], cl)

        # stale
        past = time.time() - 10 ** 6
        os.utime(lcov, (past, past))
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("stale data is reported", summary.startswith("COVERAGE-GAPS: stale coverage data — lcov.info is older than "), summary)
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30, allow_stale=True)
        check("--allow-stale uses it", "4 changed lines not executed" in summary, summary)

        # a stamp for another head
        os.utime(lcov, (future, future))
        rcr.write_stamp(repo, {"head": "a" * 40, "outputs": ["lcov.info"]})
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("a file stamped for another head is stale", "was produced for aaaaaaaaaa, not " in summary, summary)
        rcr.write_stamp(repo, {"head": rs.git(repo, "rev-parse", "HEAD").strip(), "outputs": ["lcov.info"]})
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("a file stamped for this head is used", "4 changed lines not executed" in summary, summary)
        os.remove(rcr.stamp_path(repo))

        # cobertura, resolved through <source>
        os.remove(lcov)
        os.makedirs(os.path.join(repo, "TestResults", "guid"))
        put("TestResults/guid/coverage.cobertura.xml",
            '<coverage><sources><source>' + os.path.join(repo, "src") + '</source></sources><packages><package><classes>'
            '<class filename="a.rs"><lines><line number="1" hits="0"/><line number="2" hits="0"/><line number="3" hits="4"/></lines></class>'
            '</classes></package></packages></coverage>')
        x = os.path.join(repo, "TestResults", "guid", "coverage.cobertura.xml")
        os.utime(x, (future, future))
        lines, summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("cobertura: found under TestResults, resolved via <source>", lines[0] == "src/a.rs:1-2  (2 lines)", lines)
        check("cobertura: summary", summary.startswith("COVERAGE-GAPS: 2 changed lines not executed in 1 files (of 3 changed executable lines; from TestResults/guid/coverage.cobertura.xml"), summary)

        # explicit --coverage and the env var
        put("other.lcov", "SF:src/b.rs\nDA:1,0\nend_of_record\n")
        os.utime(os.path.join(repo, "other.lcov"), (future, future))
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30, coverage=[os.path.join(repo, "other.lcov")])
        check("--coverage overrides the search", "1 changed lines not executed in 1 files" in summary, summary)
        os.environ[ENV_VAR] = os.path.join(repo, "other.lcov")
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("the environment variable comes first", "from other.lcov" in summary, summary)
        os.environ.pop(ENV_VAR)
        if saved:
            os.environ[ENV_VAR] = saved

        dos = os.path.join(repo, "W-1.md")
        put("W-1.md", "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        os.remove(os.path.join(repo, "TestResults", "guid", "coverage.cobertura.xml"))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--root", repo, "--base", "HEAD~1", "--log", dos])
        got = open(dos, encoding="utf-8").read()
        check("--log appends the no-data summary too, exit 0", rc == 0 and "- COVERAGE-GAPS: no coverage data" in got, got)
        outj = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~1", "--coverage", os.path.join(repo, "other.lcov"), "--out", outj])
        check("--out writes the summary", json.load(open(outj))["summary"].startswith("COVERAGE-GAPS: 1 changed"))
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--coverage", action="append", metavar="FILE", help="a coverage file (LCOV or Cobertura); repeatable")
    ap.add_argument("--allow-stale", action="store_true", help="use a coverage file older than the head commit")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--field", action="store_true", help="print the COVERAGE_GAPS payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write the ranges and summary as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_coverage: --root and --base are required", file=sys.stderr)
        return 2
    root = os.path.abspath(args.root)
    try:
        lines, summary, gaps = report(root, args.base, args.head, args.max,
                                      [os.path.abspath(c) for c in args.coverage] if args.coverage else None,
                                      args.allow_stale)
    except ValueError as err:
        print(f"rf_coverage: {err}", file=sys.stderr)
        return 2
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"summary": summary, "ranges": gaps}, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
