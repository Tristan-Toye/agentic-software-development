#!/usr/bin/env python3
"""List every whole-value assertion in the tests that use a member whose result type the contract widens.

When the contract adds a member to an existing returned type (a new field on a union variant, a new key on a
result object), every pre-existing test that asserts a value of that type whole (`toEqual`, `toStrictEqual`,
an inline snapshot, `assert_eq!`, `assert x == {...}`) breaks. The runner stops a test at its first failed
expectation, so a correction built from the failing lines names only the first assertion of a test and the
second one costs another round (#858). This census names them all, before the fan-out.

    whole_value_census.py --root X --member NAME [--member NAME ...] [--spec-glob GLOB ...] [--owner TEXT]

`--member` is a producer of the widened type (the function or constructor that returns it). A test case is
the span from one test-start line (`it(`, `test(`, `def test_`, `fn name` after `#[test]`, `[Fact]`/`@Test`
methods are not parsed: use the language's own start line) to the next. In every test case whose body spells
a member, each whole-value assertion line is one row:

    CENSUS: <path>:<line> — whole-value <matcher> in test "<name>" (<path>:<test line>), widened by <member> — <owner>

A test case with more than one row also prints `SAME-TEST <path>:<test line> — <n> assertions: <lines>`: a
correction for it must name them all. Rows are places to read, never verdicts. Exit 0 (rows or none), 2 on a
usage surprise. `--selftest` checks the script. Stdlib only.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys

SPEC_GLOBS = ["*.test.*", "*.spec.*", "test_*.py", "*_test.py", "*_test.go", "*_test.rs", "tests/*.rs",
              "tests/**/*.rs", "*Tests.cs", "*Test.java"]
TEST_START = re.compile(r"^\s*(?:(?:it|test)(?:\.each\([^)]*\))?\s*\(\s*(?P<a>['\"`][^'\"`]*['\"`])"
                        r"|(?:async\s+)?def\s+(?P<b>test\w*)|(?:pub\s+)?(?:async\s+)?fn\s+(?P<c>\w+)\s*\()")
WHOLE = re.compile(r"\.(?P<js>toEqual|toStrictEqual|toMatchInlineSnapshot|toMatchSnapshot)\b|\b(?P<rs>assert_eq!)|"
                   r"\b(?P<py>assert\b[^\n]*?==)|\b(?P<net>Assert\.(?:Equal|AreEqual)|assertEquals)\b")
SKIP_DIRS = {".git", "node_modules", "target", ".venv", "dist", "build", ".next"}


def spec_files(root: str, globs: list[str]) -> list[str]:
    proc = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard"], capture_output=True,
                          text=True, check=False)
    if proc.returncode == 0:
        paths = [p for p in proc.stdout.splitlines() if p]
    else:
        paths = []
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            paths += [os.path.relpath(os.path.join(d, f), root) for f in files]
    return sorted(p for p in paths if any(fnmatch.fnmatch(p, g) or fnmatch.fnmatch(os.path.basename(p), g)
                                         for g in globs))


def census_file(path: str, text: str, members: list[str]) -> list[tuple[str, int, list[tuple[int, str]]]]:
    """[(test name, test line, [(line, matcher)])] for every test case that spells a member and holds a
    whole-value assertion."""
    lines = text.split("\n")
    starts: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        m = TEST_START.match(line)
        if m:
            starts.append((i, (m.group("a") or m.group("b") or m.group("c") or "").strip("'\"`")))
    out = []
    for k, (i, name) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        body = lines[i:end]
        if not any(re.search(r"\b" + re.escape(mem) + r"\b", ln) for mem in members for ln in body):
            continue
        hits = []
        for j, ln in enumerate(body):
            m = WHOLE.search(ln)
            if m:
                matcher = next(v for v in m.groupdict().values() if v)
                hits.append((i + j + 1, re.sub(r"\s+", " ", matcher).strip()))
        if hits:
            out.append((name, i + 1, hits))
    return out


def run(root: str, members: list[str], globs: list[str], owner: str) -> list[str]:
    rows: list[str] = []
    for rel in spec_files(root, globs):
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        for name, tline, hits in census_file(rel, text, members):
            for ln, matcher in hits:
                rows.append(f'CENSUS: {rel}:{ln} — whole-value {matcher} in test "{name}" ({rel}:{tline}), '
                            f"widened by {'/'.join(members)} — {owner}")
            if len(hits) > 1:
                rows.append(f"SAME-TEST {rel}:{tline} — {len(hits)} assertions: " + ", ".join(str(h[0]) for h in hits)
                            + "; a correction for this test names all of them")
    return rows


def selftest() -> int:
    import tempfile
    fails = 0

    def check(name: str, ok: bool) -> None:
        nonlocal fails
        print(("PASS  " if ok else "FAIL  ") + name)
        fails += 0 if ok else 1

    ts = ("describe('award', () => {\n"
          "  it('awards both', async () => {\n"
          "    const a = await awardOutcome(db, 1);\n"
          "    expect(a).toEqual({ kind: 'awarded' });\n"
          "    const b = await awardOutcome(db, 2);\n"
          "    expect(b).toStrictEqual({ kind: 'waiting' });\n"
          "  });\n"
          "  it('unrelated', () => {\n"
          "    expect(other()).toEqual({ x: 1 });\n"
          "  });\n"
          "  it('partial only', async () => {\n"
          "    const a = await awardOutcome(db, 3);\n"
          "    expect(a.kind).toBe('awarded');\n"
          "  });\n"
          "});\n")
    got = census_file("a.spec.ts", ts, ["awardOutcome"])
    check("a test that spells the member lists every whole-value assertion, not only the first",
          len(got) == 1 and got[0][0] == "awards both" and [h[0] for h in got[0][2]] == [4, 6])
    check("a test that never spells the member and a partial matcher yield no row",
          all(g[0] != "unrelated" and g[0] != "partial only" for g in got))
    py = "def test_a():\n    r = award()\n    assert r == {'k': 1}\n    assert r.k == 1\n"
    check("python whole-value assert", census_file("t.py", py, ["award"])[0][2][0][0] == 3)
    rs = "#[test]\nfn flush() {\n    let r = award();\n    assert_eq!(r, X);\n}\n"
    check("rust assert_eq!", census_file("t.rs", rs, ["award"])[0][2][0][1] == "assert_eq!")
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "node_modules"))
        for rel in ("a.spec.ts", "node_modules/b.spec.ts", "src.ts"):
            with open(os.path.join(td, rel), "w", encoding="utf-8") as fh:
                fh.write(ts)
        rows = run(td, ["awardOutcome"], SPEC_GLOBS, "owner: UNOWNED")
        check("rows name path:line, matcher, test and owner; SAME-TEST closes a multi-assertion test",
              len([r for r in rows if r.startswith("CENSUS:")]) == 2 and rows[0].startswith("CENSUS: a.spec.ts:4 — whole-value toEqual")
              and 'test "awards both"' in rows[0] and rows[-1].startswith("SAME-TEST a.spec.ts:2 — 2 assertions: 4, 6"))
        check("source files and node_modules are not searched", not any("src.ts" in r or "node_modules" in r for r in rows))
        check("no member spelled: no row", run(td, ["nothingHere"], SPEC_GLOBS, "x") == [])
    print(f"selftest: {fails} failure(s)")
    return 1 if fails else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], allow_abbrev=False)
    ap.add_argument("--root", default=".")
    ap.add_argument("--member", action="append", default=[], help="a producer of the widened type (repeatable)")
    ap.add_argument("--spec-glob", action="append", default=[], help="spec file glob (default: the usual test names)")
    ap.add_argument("--owner", default="owner: UNOWNED", help="text after each row")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.member:
        ap.error("--member is required")
    rows = run(os.path.abspath(args.root), args.member, args.spec_glob or SPEC_GLOBS, args.owner)
    print("\n".join(rows) if rows else f"CENSUS: none — no whole-value assertion in a test that spells {', '.join(args.member)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
