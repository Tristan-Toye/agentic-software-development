#!/usr/bin/env python3
"""Hold a `catch` that drops the error it caught, in the TypeScript and JavaScript that a change wrote.

`review_signals.py` owns the shape: its `failure/swallow` marker is a `catch` block that neither throws nor
names the error, and a `.catch(...)` that returns a default. This script finds nothing of its own. It takes
those markers, leaves out the ones that only check input, names the function of each, and gives `fact_gate.py`
one item per function (kind `swallowed-error`). Locations are CURRENT STATE (`path:line`), never diff text.

# Usage

    rf_error_paths.py --root DIR --base SHA [--head HEAD] [--max N=30]
    rf_error_paths.py --selftest

Prints one line per function, at most `--max` (the rest are counted on a `... <n> more` line):

    path:line  swallowed-error  loadQuote drops an error at line 41: the handler does not throw and never reads the error

then one summary line:

    ERROR-PATHS: 3 swallowed in 21 files (2 more only check input)
    ERROR-PATHS: none in 21 files
    ERROR-PATHS: not measured — no TypeScript or JavaScript among the changed files

# What is held, and what is not

- Held: a marker on a line the change ADDED, in a TypeScript or JavaScript file outside tests and generated
  code. `fact_gate.py` holds the change until the handler reads the error (returns it, logs it, or throws
  with it as the cause) or the build log has a `FACT-RULED: swallowed-error <path> <function> — <tag>:
  <reason>` line. A drop that is right (a cleanup that must not fail, a fallback that the contract names)
  gets the tag `not-a-defect` with the `path:line` that shows it.
- Not held, an input check: the `try` has at most three lines and calls a built-in that reports bad input by
  throwing (`JSON.parse(`, `new URL(`, `decodeURIComponent(`, `atob(`, `BigInt(`, `new RegExp(`), or the
  `.catch` default is on a body read (`.json()`, `.text()`). There the failure is the answer (`not valid`),
  and the error says no more than that.
- Not measured: Rust, Python and shell. The marker lists those for the reviewer as before.
- Not built: an `await` inside a loop. Measured on the three changes this check was built from, it listed
  12 loops in two of them, and most of those loops are sequential on purpose (a poll loop, one prompt after
  the other). The review findings of that family are a second read of data that another call already has,
  which no scan of one function sees; the profile's `review.judged` holds the family.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import code_nav  # noqa: E402
import review_signals  # noqa: E402
import rf_observables  # noqa: E402

KIND = "swallowed-error"
MARKER = "failure/swallow"
TRY_LINES = 3
THROWS_ON_BAD_INPUT = re.compile(r"\bJSON\.parse\s*\(|\bnew\s+URL\s*\(|\bdecodeURI(?:Component)?\s*\(|(?<![\w.$])atob\s*\("
                                 r"|\bBigInt\s*\(|\bnew\s+RegExp\s*\(")
BODY_READ = re.compile(r"\.(?:json|text)\s*\(\s*\)\s*$")


def ours(path: str) -> bool:
    """True for a TypeScript or JavaScript file that is no test and no generated code."""
    return (os.path.splitext(path)[1] in review_signals.TS_EXT and not review_signals.TEST_PATH.search(path)
            and not rf_observables.EXTRA_TEST.search(path))


def open_brace(masked: str, close: int) -> int:
    """Index of the `{` that the `}` at CLOSE closes; -1 when none does."""
    depth = 0
    for j in range(close, -1, -1):
        c = masked[j]
        if c == "}":
            depth += 1
        elif c == "{":
            depth -= 1
            if depth == 0:
                return j
    return -1


def input_check(masked: str, a: int, b: int) -> bool:
    """True when the handler on the line `masked[a:b]` answers bad input and nothing else: the `try` before a
    `catch` block is short and calls a built-in that throws on bad input, or the `.catch` is on a body read."""
    line = masked[a:b]
    block = review_signals.TS_CATCH.search(line)
    if block:
        close = len(masked[:a + block.start()].rstrip()) - 1
        if close < 0 or masked[close] != "}":
            return False
        opened = open_brace(masked, close)
        if opened < 0 or not re.search(r"\btry\s*$", masked[max(0, opened - 20):opened]):
            return False
        body = masked[opened + 1:close]
        return len([l for l in body.splitlines() if l.strip()]) <= TRY_LINES and THROWS_ON_BAD_INPUT.search(body) is not None
    at = line.find(".catch")
    return at >= 0 and BODY_READ.search(masked[max(0, a + at - 200):a + at]) is not None


def items_of(path: str, text: str, lines: list[int]) -> tuple[list[dict], int]:
    """(one item per function that holds a marker line of LINES, the marker lines left out as an input check)."""
    masked = code_nav.ts_mask(text)[0]
    starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
    try:
        fns = rf_observables.functions_of(path, text)
    except (ValueError, code_nav.Unusable, SyntaxError, IndexError, RecursionError):
        fns = []

    def owner(line: int) -> str:
        inside = [f for f in fns if f["line"] <= line <= f["end_line"]]
        return min(inside, key=lambda f: f["end_line"] - f["line"])["qname"] if inside else "(module)"

    held: dict[str, list[int]] = {}
    left = 0
    for n in sorted(set(lines)):
        if not 1 <= n <= len(starts):
            continue
        if input_check(masked, starts[n - 1], starts[n] if n < len(starts) else len(text)):
            left += 1
        else:
            held.setdefault(owner(n), []).append(n)
    items = [{"kind": KIND, "key": "%s %s" % (path, name), "where": "%s:%d" % (path, at[0]),
              "text": "%s drops an error at line%s %s: the handler does not throw and never reads the error"
                      % (name, "s" if len(at) > 1 else "", ", ".join(map(str, at)))}
             for name, at in sorted(held.items())]
    return items, left


def scan(root: str, base: str, head: str) -> tuple[list[dict], int, int]:
    """(the items of the change, the TypeScript and JavaScript files it read, the markers left out as an input check)."""
    paths, markers, _scanned = review_signals.scan(root, base, head)
    by_path: dict[str, list[int]] = {}
    for path, line, kind, _text in markers:
        if kind == MARKER and ours(path):
            by_path.setdefault(path, []).append(line)
    items: list[dict] = []
    left = 0
    for path, lines in sorted(by_path.items()):
        got, skipped = items_of(path, review_signals.git(root, "show", f"{head}:{path}"), lines)
        items += got
        left += skipped
    return items, sum(1 for p in paths if ours(p)), left


def gated(root: str, base: str, head: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for."""
    return scan(root, base, head)[0]


def render(items: list[dict], files: int, left: int, cap: int) -> tuple[list[str], str]:
    order = sorted(items, key=lambda i: (i["where"].rsplit(":", 1)[0], int(i["where"].rsplit(":", 1)[1])))
    lines = ["%s  %s  %s" % (i["where"], i["kind"], i["text"]) for i in order[:cap]]
    if len(order) > cap:
        lines.append("... %d more" % (len(order) - cap))
    if not files:
        return lines, "ERROR-PATHS: not measured — no TypeScript or JavaScript among the changed files"
    note = " (%d more only check%s input)" % (left, "s" if left == 1 else "") if left else ""
    if not items:
        return lines, "ERROR-PATHS: none in %d files%s" % (files, note)
    return lines, "ERROR-PATHS: %d swallowed in %d files%s" % (len(items), files, note)


HEAD_SOURCE = """export async function loadQuote(id: string) {
  try {
    return await api.get(id)
  } catch {
    return null
  }
}
export function parse(raw: string) {
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}
export function isUrl(s: string) {
  try {
    const u = new URL(s)
    return u.protocol === "https:"
  } catch {
    return false
  }
}
export async function sync(rows: Row[]) {
  try {
    const body = JSON.parse(rows[0].raw)
    await store.put(body)
    await store.flush()
    await audit.write(body)
  } catch (err) {
    return false
  }
  const saved = await store.save().catch(() => null)
  const json = await res.json().catch(() => null)
  return saved ?? json
}
export async function logged() {
  try {
    await go()
  } catch (err) {
    logger.error("go failed", err)
  }
}
"""
OLD_SOURCE = """export async function old() {
  try {
    await go()
  } catch {
    return null
  }
}
"""


def selftest() -> int:
    bad = 0
    count = 0

    def check(name: str, cond: bool, detail: object = "") -> None:
        nonlocal bad, count
        count += 1
        if not cond:
            bad += 1
            print("FAIL %s %s" % (name, detail))

    def run(root: str, *args: str) -> str:
        return subprocess.run(["git", "-C", root, "-c", "commit.gpgsign=false", "-c", "user.email=t@example.com",
                               "-c", "user.name=t", *args], check=True, capture_output=True, text=True).stdout.strip()

    def write(root: str, rel: str, text: str) -> None:
        os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
        with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
            fh.write(text)

    with tempfile.TemporaryDirectory() as root:
        run(root, "init", "-q")
        write(root, "src/old.ts", OLD_SOURCE)
        write(root, "README.md", "one\n")
        run(root, "add", "-A")
        run(root, "commit", "-q", "-m", "base")
        base = run(root, "rev-parse", "HEAD")
        write(root, "README.md", "one\ntwo\n")
        run(root, "add", "-A")
        run(root, "commit", "-q", "-m", "docs")
        docs = run(root, "rev-parse", "HEAD")
        write(root, "src/a.ts", HEAD_SOURCE)
        write(root, "src/a.test.ts", OLD_SOURCE)
        write(root, "src/old.ts", OLD_SOURCE + "export const later = 1\n")
        run(root, "add", "-A")
        run(root, "commit", "-q", "-m", "head")

        items, files, left = scan(root, base, "HEAD")
        keys = [i["key"] for i in items]
        check("one item per function that drops an error, keyed by path and function",
              keys == ["src/a.ts loadQuote", "src/a.ts sync"], keys)
        check("an item names every line of its function",
              [i["where"] for i in items] == ["src/a.ts:4", "src/a.ts:29"] and "at lines 29, 32:" in items[1]["text"], items)
        check("a short try around a built-in that throws on bad input only checks input; so does a default on a body read",
              left == 3, left)
        check("a long try that parses and then writes is held", "src/a.ts sync" in keys, keys)
        check("a handler that reads the error has no marker", not any("logged" in k for k in keys), keys)
        check("a test file and an old handler the change did not write are not read",
              not any("old" in k or "test" in k for k in keys), keys)
        check("the files are the TypeScript and JavaScript files outside tests", files == 2, files)
        check("gated is the items", gated(root, base, "HEAD") == items)
        lines, summary = render(items, files, left, 30)
        check("the summary counts the items and the input checks",
              summary == "ERROR-PATHS: 2 swallowed in 2 files (3 more only check input)", summary)
        check("a line names the place, the kind and the function",
              lines[0] == "src/a.ts:4  swallowed-error  loadQuote drops an error at line 4: the handler does not throw and never reads the error", lines)
        check("the cap counts the rest", render(items, files, left, 1)[0][1] == "... 1 more", render(items, files, left, 1)[0])
        check("a change with no handler", render([], 4, 0, 30)[1] == "ERROR-PATHS: none in 4 files")
        check("one input check is singular", render([], 4, 1, 30)[1] == "ERROR-PATHS: none in 4 files (1 more only checks input)")
        got, none_files, _left = scan(root, base, docs)
        check("a change with no TypeScript is not measured",
              got == [] and render(got, none_files, 0, 30)[1] == "ERROR-PATHS: not measured — no TypeScript or JavaScript among the changed files",
              (got, none_files))

    masked = code_nav.ts_mask("try {\n  go()\n}\ncatch {\n  return 1\n}\n")[0]
    check("a try with no built-in is no input check", not input_check(masked, masked.index("catch"), len(masked)))
    masked = code_nav.ts_mask("const x = { a: 1 } catch {\n")[0]
    check("a brace that closes no try is no input check", not input_check(masked, 0, len(masked)))

    print("rf_error_paths selftest: %s (%d checks)" % ("FAILED" if bad else "ok", count))
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not (a.root and a.base):
        ap.error("--root and --base are required")
    try:
        items, files, left = scan(a.root, a.base, a.head)
    except ValueError as err:
        print("ERROR-PATHS: not measured — %s" % err)
        return 2
    lines, summary = render(items, files, left, a.max)
    print("\n".join(lines + [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
