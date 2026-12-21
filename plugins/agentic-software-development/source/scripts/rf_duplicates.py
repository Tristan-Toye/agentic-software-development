#!/usr/bin/env python3
"""Find changed code that already exists elsewhere in the repository.

The reviewer is blind to the diff, so it cannot see that a function the build just wrote is a
copy of one three crates away. A duplicate is a fact a hash can find in a second and a lens
cannot find unaided in a 540,000-line repo. This script hashes every window of 8 consecutive
normalised source lines across the repo, keeps the windows that contain at least one line the
build added or changed between `--base` and `--head`, and reports each run of such windows that
also occurs at another place as a CURRENT-STATE block (`path:a-b == other:c-d`), never as diff
text. A block is a reason to look, never a verdict: the lens judges whether it is a missed reuse
or a deliberate copy.

# Usage

    rf_duplicates.py --root DIR --base SHA [--head HEAD] [--max N=30] [--include-tests]
                     [--field] [--out FILE.json] [--log DOSSIER]
    rf_duplicates.py --selftest

Prints one line per block, longest first, at most `--max` of them (the rest are counted on a
`... <n> more` line, never dropped silently):

    path:a-b  ==  other/path:c-d  (<n> lines)
    path:a-b  ==  other/path:c-d  (<n> lines) (+<k> more places)

then one summary line for the build log:

    DUPLICATES: <n> blocks in <k> changed files (longest <m> lines) | none in <k> changed files
    DUPLICATES: not measured — <why>        (no changed file is source this script reads)

`--field` prints the same as one `DUPLICATES: |` payload block; `--out FILE.json` writes the
blocks and the summary as JSON; `--log DOSSIER` appends the summary line to the dossier's
`## Build log`.

# What is compared

Source files (`.rs`, `.py`, `.cs`, and TypeScript and JavaScript: `.ts .tsx .mts .cts .js .jsx .mjs .cjs`) outside the directories `code_nav.SKIP_DIRS` names plus
`inspiration-repos`, `research` and `.discovery` (staging copies of the same code), read once from the working tree. Test files are neither
source nor twin unless `--include-tests` is given. A line is normalised by removing all
whitespace and emptying string literals; comment-only lines, bracket/punctuation-only lines,
`use`/`import`/`using`/`from ... import` lines (a TypeScript `import {` or `export {` list
that runs over several lines is skipped whole, and so is `export * from`) and lines under 4
non-space characters are ignored, so a window is 8 consecutive lines that carry code. A window
with fewer than 6 different lines is not compared: with the strings emptied, the arms of a
`switch` over string cases, a union of `{ type: "..." }` members and a table of literals all read
the same wherever they occur, and none of them is copied logic (`rf_value_sets.py` reports a
repeated list of values). The twin is another file, or the same file with no overlap. A block
length counts normalised lines, not file lines.

Exit codes: 0 the report printed (blocks or none); 2 unusable input (not a git repository, an
unknown base).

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
from collections import defaultdict

import code_nav
import review_signals as rs

WINDOW = 8
MIN_DISTINCT = 6  # a window with fewer different lines is a table, a list or switch arms, not logic
EXT = {".rs", ".py", ".cs", *code_nav.TS_EXTS}
EXTRA_SKIP = {"inspiration-repos", "research", ".discovery"}
TEST_PATH = re.compile(rs.TEST_PATH.pattern + r"|(^|/)[^/]*Tests?/")
TRIVIAL = re.compile(r"^[\W_]*$")
IMPORT = re.compile(r"^(use|import|using|from\s+\S+\s+import)\b|^export\s*\*")
TS_LIST_OPEN = re.compile(r"^(import\b|export\s+(type\s+)?\{)[^;]*\{[^}]*$|^export\s+(type\s+)?\{[^}]*$")
MAX_TWINS = 50


def comment_only(line: str, ext: str) -> bool:
    s = line.lstrip()
    if ext == ".py":
        return s.startswith("#")
    return s.startswith("//") or s.startswith("/*") or s.startswith("*")


def normalise(line: str, ext: str) -> str | None:
    """The comparable form of a line, or None when it is not code worth matching."""
    s = line.strip()
    if not s or comment_only(s, ext) or IMPORT.match(s):
        return None
    s = re.sub(r"\s+", "", rs.blank_strings(s))
    if len(s) < 4 or TRIVIAL.match(s):
        return None
    return s


def source_files(root: str, include_tests: bool) -> list[str]:
    out = rs.git(root, "ls-files", "-z").split("\0")
    skip = set(code_nav.SKIP_DIRS) | EXTRA_SKIP
    keep = []
    for p in out:
        if not p or os.path.splitext(p)[1] not in EXT:
            continue
        if skip.intersection(p.split("/")[:-1]):
            continue
        if not include_tests and TEST_PATH.search(p):
            continue
        keep.append(p)
    return keep


def load(root: str, path: str) -> tuple[list[int], list[int]]:
    """(line numbers, line hashes) of the normalised lines of one file."""
    ext = os.path.splitext(path)[1]
    try:
        with open(os.path.join(root, path), encoding="utf-8", errors="replace") as fh:
            raw = fh.read(code_nav.MAX_FILE_BYTES)
    except OSError:
        return [], []
    nums, hs = [], []
    in_list = False  # inside a TypeScript import or re-export list that runs over several lines
    for n, line in enumerate(raw.split("\n"), 1):
        if ext in code_nav.TS_EXTS:
            s = line.strip()
            if in_list:
                in_list = "}" not in s
                continue
            if TS_LIST_OPEN.match(s):
                in_list = True
                continue
        norm = normalise(line, ext)
        if norm is not None:
            nums.append(n)
            hs.append(hash(norm))
    return nums, hs


def find_blocks(root: str, base: str, head: str, include_tests: bool) -> tuple[list[dict], int]:
    """(blocks, number of changed source files scanned)."""
    paths, added = rs.added_lines(root, base, head)
    files = source_files(root, include_tests)
    fset = set(files)
    changed = {p for p in paths if p in fset and p in added}
    nums: list[list[int]] = []
    hashes: list[list[int]] = []
    first: dict[int, tuple[int, int]] = {}
    more: dict[int, list[tuple[int, int]]] = {}
    for fi, p in enumerate(files):
        ns, hs = load(root, p)
        nums.append(ns)
        hashes.append(hs)
        for i in range(len(hs) - WINDOW + 1):
            if len(set(hs[i:i + WINDOW])) < MIN_DISTINCT:
                continue
            k = hash(tuple(hs[i:i + WINDOW]))
            if k not in first:
                first[k] = (fi, i)
            else:
                lst = more.setdefault(k, [])
                if len(lst) < MAX_TWINS:
                    lst.append((fi, i))
    blocks: list[dict] = []
    for fi, p in enumerate(files):
        if p not in changed:
            continue
        ns, hs = nums[fi], hashes[fi]
        mine = added[p]
        flag = [n in mine for n in ns]
        # per window: the twins (file index, start index)
        run: list[tuple[int, list[tuple[int, int]]]] = []
        runs: list[list[tuple[int, list[tuple[int, int]]]]] = []
        for i in range(len(hs) - WINDOW + 1):
            twins: list[tuple[int, int]] = []
            if any(flag[i:i + WINDOW]) and len(set(hs[i:i + WINDOW])) >= MIN_DISTINCT:
                k = hash(tuple(hs[i:i + WINDOW]))
                cands = [first[k]] + more.get(k, [])
                twins = [(tf, ti) for tf, ti in cands if (tf != fi or abs(ti - i) >= WINDOW)
                         and (tf, ti) != (fi, i)]
                if len(cands) == 1:
                    twins = []
            if twins:
                run.append((i, twins))
            elif run:
                runs.append(run)
                run = []
        if run:
            runs.append(run)
        for r in runs:
            blocks.append(make_block(files, nums, p, r, fi))
    return dedupe(blocks), len(changed)


def make_block(files: list[str], nums: list[list[int]], path: str,
               run: list[tuple[int, list[tuple[int, int]]]], fi: int) -> dict:
    start, end = run[0][0], run[-1][0] + WINDOW - 1
    # chains: (twin file, diagonal) -> [first twin start, last twin start]
    chains: dict[tuple[int, int], list[int]] = {}
    for i, twins in run:
        for tf, ti in twins:
            key = (tf, ti - i)
            if key in chains:
                chains[key][1] = ti
            else:
                chains[key] = [ti, ti]
    places = []
    for (tf, _), (a, b) in chains.items():
        places.append({"path": files[tf], "start": nums[tf][a], "end": nums[tf][b + WINDOW - 1],
                       "lines": b - a + WINDOW})
    places.sort(key=lambda d: (-d["lines"], d["path"], d["start"]))
    seen, uniq = set(), []
    for d in places:
        key = (d["path"], d["start"], d["end"])
        if key not in seen:
            seen.add(key)
            uniq.append(d)
    return {"path": path, "start": nums[fi][start], "end": nums[fi][end],
            "lines": end - start + 1, "twins": uniq}


def dedupe(blocks: list[dict]) -> list[dict]:
    """A pair that is changed on both sides is reported once (the first seen)."""
    seen: set[tuple] = set()
    out = []
    for b in blocks:
        t = b["twins"][0]
        mine = (b["path"], b["start"], b["end"])
        theirs = (t["path"], t["start"], t["end"])
        if (theirs, mine) in seen:
            continue
        seen.add((mine, theirs))
        out.append(b)
    out.sort(key=lambda b: (-b["lines"], b["path"], b["start"]))
    return out


def render(b: dict) -> str:
    t = b["twins"][0]
    extra = len(b["twins"]) - 1
    return (f"{b['path']}:{b['start']}-{b['end']}  ==  {t['path']}:{t['start']}-{t['end']}  ({b['lines']} lines)"
            + (f" (+{extra} more places)" if extra else ""))


def report(root: str, base: str, head: str, cap: int, include_tests: bool = False) -> tuple[list[str], str, list[dict]]:
    blocks, k = find_blocks(root, base, head, include_tests)
    lines = [render(b) for b in blocks[:cap]]
    if len(blocks) > cap:
        lines.append(f"... {len(blocks) - cap} more (raise --max to list them)")
    if blocks:
        summary = f"DUPLICATES: {len(blocks)} blocks in {k} changed files (longest {blocks[0]['lines']} lines)"
    elif k:
        summary = f"DUPLICATES: none in {k} changed files"
    else:
        summary = f"DUPLICATES: not measured — {rs.unread_note(rs.added_lines(root, base, head)[0])}"
    return lines, summary, blocks


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Blocks that also exist elsewhere (current state, a reason to look, never a verdict):"]
                        + ["  " + l for l in lines] if lines else [])
    return "DUPLICATES: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest

BODY = [
    "fn compute(items: &[Item]) -> Total {",
    "    let mut total = Total::default();",
    "    for item in items {",
    "        if item.is_active() {",
    "            total.count += item.weight();",
    "            total.names.push(item.name.clone());",
    "            total.bytes += item.size_in_bytes();",
    "            total.tags.extend(item.tags());",
    "        }",
    "        else { total.skipped += 1; }",
    "    }",
    "    total.finish()",
    "    .validate()",
    "}",
]


def selftest() -> int:
    failures = []

    def check(name, cond, detail=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    check("a comment-only line is dropped", normalise("  // let x = 1;", ".rs") is None)
    check("a python comment is dropped", normalise("# a comment here", ".py") is None)
    check("an import is dropped", normalise("use std::fmt::Display;", ".rs") is None)
    check("punctuation is dropped", normalise("    });", ".rs") is None)
    check("a short line is dropped", normalise("ok", ".rs") is None and normalise("x=1", ".py") is None)
    check("strings are blanked, whitespace removed",
          normalise('  let  a = "hello world";', ".rs") == 'leta="";', normalise('  let  a = "hello world";', ".rs"))

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "src"))
        os.makedirs(os.path.join(repo, "tests"))
        run = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, check=True)
        commit = lambda m: run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", m)
        run("init", "-q")
        put = lambda rel, txt: open(os.path.join(repo, rel), "w", encoding="utf-8").write(txt)
        put("src/old.rs", "\n".join(["// header", "mod old;"] + BODY + ["fn unrelated_one() -> u32 { 41 + 1 }"]) + "\n")
        put("tests/old_test.rs", "\n".join(BODY) + "\n")
        run("add", "-A")
        commit("base")
        # the build: a copy of BODY (with different spacing and a comment), plus unique code
        copy = ["// the copy", "fn copied(items: &[Item]) -> Total {"] + [
            l.replace("let mut total", "let   mut   total") for l in BODY[1:]]
        put("src/new.rs", "\n".join(copy + ["fn only_here(a: u32) -> u32 {", "    a * 3 + 1", "}"]) + "\n")
        put("src/old.rs", open(os.path.join(repo, "src/old.rs")).read() + "// touched\n")
        run("add", "-A")
        commit("change")
        lines, summary, blocks = report(repo, "HEAD~1", "HEAD", 30)
        check("one block, the copy against the original", len(blocks) == 1 and blocks[0]["path"] == "src/new.rs"
              and blocks[0]["twins"][0]["path"] == "src/old.rs", blocks)
        check("the block is a current-state range", lines and lines[0].startswith("src/new.rs:3-14  ==  src/old.rs:4-15  (10 lines)"), lines)
        check("the summary", summary == "DUPLICATES: 1 blocks in 2 changed files (longest 10 lines)", summary)
        check("tests are neither source nor twin by default", all("tests/" not in l for l in lines), lines)
        _, _, withtests = report(repo, "HEAD~1", "HEAD", 30, include_tests=True)
        check("--include-tests adds the test twin", len(withtests) == 1 and len(withtests[0]["twins"]) == 2, withtests)
        lines0, _, _ = report(repo, "HEAD~1", "HEAD", 0)
        check("a cap never drops silently", lines0 == ["... 1 more (raise --max to list them)"], lines0)
        block = field_block(lines, summary)
        check("the payload field is one block", block.startswith("DUPLICATES: |\n  DUPLICATES: 1 blocks") and "  src/new.rs:3-14" in block, block)
        # none case
        put("src/solo.rs", "fn solo_one(a: u32) -> u32 {\n    a * 7 + 2\n}\n")
        run("add", "-A")
        commit("solo")
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("none", summary == "DUPLICATES: none in 1 changed files", summary)
        # TypeScript: a copied component is found, a shared import list is not a duplicate
        imports = ["import {", "  alphaHelper,", "  betaHelper,", "  gammaHelper,", "  deltaHelper,", "  epsilonHelper,",
                   "  zetaHelper,", "  etaHelper,", "  thetaHelper,", "  iotaHelper,", '} from "./helpers"']
        ts_body = ["export function Control(props: Props) {", "  const [busy, setBusy] = useState(false)",
                   "  const onChange = async (next: boolean) => {", "    setBusy(true)", "    const result = await props.save(next)",
                   "    if (!result.success) toast.error(result.error)", "    setBusy(false)", "  }",
                   "  return <Switch checked={props.enabled} disabled={busy} onCheckedChange={onChange} />", "}"]
        os.makedirs(os.path.join(repo, "web"))
        put("web/phone.tsx", "\n".join(imports + ts_body) + "\n")
        run("add", "-A")
        commit("ts base")
        put("web/web-calls.tsx", "\n".join(imports + ["// the web switch"] + ts_body) + "\n")
        put("web/web-calls.spec.tsx", "\n".join(ts_body) + "\n")
        run("add", "-A")
        commit("ts change")
        ts_lines, ts_summary, ts_blocks = report(repo, "HEAD~1", "HEAD", 30)
        check("typescript: the copied component is one block", len(ts_blocks) == 1
              and ts_lines[0].startswith("web/web-calls.tsx:13-21  ==  web/phone.tsx:12-20  (8 lines)"), ts_lines)
        check("typescript: the summary counts the source file, not the spec", ts_summary == "DUPLICATES: 1 blocks in 1 changed files (longest 8 lines)", ts_summary)
        put("web/only-imports.tsx", "\n".join(imports) + "\nexport const one = alphaHelper\n")
        run("add", "-A")
        commit("ts imports")
        _, ts_summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("typescript: a repeated import list is not a duplicate", ts_summary == "DUPLICATES: none in 1 changed files", ts_summary)
        arms = lambda fn, names: "\n".join([f"export function {fn}(kind: Kind): string {{", "  switch (kind) {"] + [
            line for n in names for line in (f'    case "{n}":', f'      return "{n} text"')] + ["  }", "}"]) + "\n"
        put("web/labels.ts", arms("labelOf", ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]))
        run("add", "-A")
        commit("ts arms base")
        put("web/messages.ts", arms("messageOf", ["one", "two", "three", "four", "five", "six"]))
        run("add", "-A")
        commit("ts arms")
        _, arms_summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("typescript: switch arms over other string cases are not a duplicate",
              arms_summary == "DUPLICATES: none in 1 changed files", arms_summary)
        put("notes.kt", "fun a() {}\n")
        run("add", "-A")
        commit("kt")
        _, kt_summary, _ = report(repo, "HEAD~1", "HEAD", 30)
        check("a range with no source this script reads says not measured",
              kt_summary == "DUPLICATES: not measured — no file this check reads among the 1 changed non-test files (.kt 1)", kt_summary)
        run("reset", "-q", "--hard", "HEAD~6")
        dos = os.path.join(repo, "W-1.md")
        put("W-1.md", "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--root", repo, "--base", "HEAD~2", "--log", dos])
        got = open(dos, encoding="utf-8").read()
        check("--log appends the summary line", "- DUPLICATES: 1 blocks" in got, got)
        check("--log says it wrote it", "build log: 1 line(s) written" in out.getvalue())
        outj = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~2", "--out", outj])
        data = json.load(open(outj))
        check("--out writes the blocks", data["summary"].startswith("DUPLICATES: 1 blocks") and len(data["blocks"]) == 1, data)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--include-tests", action="store_true", help="scan test files too (default: neither source nor twin)")
    ap.add_argument("--field", action="store_true", help="print the DUPLICATES payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write the blocks and summary as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_duplicates: --root and --base are required", file=sys.stderr)
        return 2
    try:
        lines, summary, blocks = report(os.path.abspath(args.root), args.base, args.head, args.max, args.include_tests)
    except ValueError as err:
        print(f"rf_duplicates: {err}", file=sys.stderr)
        return 2
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"summary": summary, "blocks": blocks}, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
