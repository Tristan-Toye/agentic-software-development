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

# The gated items

`gated()` gives `fact_gate.py` the kind `new-clone`: a run of `GATE_LINES` or more consecutive
normalised lines, every one written by the change, that another file also holds (a file the change
does not touch, or another file of the change). It is narrower than the report: string literals are
compared as written (two usages of one component that differ in their texts are no copy), lines inside a type
declaration (TypeScript `interface` and `type`, Rust `struct` and `enum`), an import list over several
lines (Python, Rust), a Python docstring, a block comment, a `case` label and a list entry that is one
string do not count, and tests, fixtures, docs,
generated files, lock files, snapshots, migrations and type declaration files are neither source nor
twin (`left_out`). A moved block is no item: code that left one file and stands in one other.

Exit codes: 0 the report printed (blocks or none); 2 unusable input (not a git repository, an
unknown base).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import marshal
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict

import classify_delivery
import code_nav
import review_shards
import review_signals as rs
import rf_value_sets

WINDOW = 8
GATE_LINES = WINDOW  # a `new-clone` item: at least this many consecutive normalised lines, all written by the change
MIN_DISTINCT = 6  # a window with fewer different lines is a table, a list or switch arms, not logic
EXT = {".rs", ".py", ".cs", *code_nav.TS_EXTS}
EXTRA_SKIP = {"inspiration-repos", "research", ".discovery"}
TEST_PATH = re.compile(rs.TEST_PATH.pattern + r"|(^|/)[^/]*Tests?/")
TRIVIAL = re.compile(r"^[\W_]*$")
IMPORT = re.compile(r"^(use|import|using|from\s+\S+\s+import)\b|^export\s*\*")
TS_LIST_OPEN = re.compile(r"^(import\b|export\s+(type\s+)?\{)[^;]*\{[^}]*$|^export\s+(type\s+)?\{[^}]*$")
MAX_TWINS = 50
TRAILING = {False: re.compile(r"\s//[^\"'`]*$"), True: re.compile(r"\s#[^\"']*$")}  # keyed by "is Python"
TYPE_OPEN = {"ts": re.compile(r"^(export\s+)?(declare\s+)?(interface\s+\w|type\s+\w+[^=(]*=)"),
             ".rs": re.compile(r"^(pub(\([^)]*\))?\s+)?(struct|enum)\s+\w")}
PY_IMPORT_OPEN = re.compile(r"^from\s+\S+\s+import\s*\([^)]*$")
RUST_USE_OPEN = re.compile(r"^(pub(\([^)]*\))?\s+)?use\b[^;]*$")
PY_DOC_OPEN = re.compile(r"""^[rRbBuU]{0,2}(\"\"\"|''')""")
# alike by nature: test data, Storybook's own setup, generated code
MADE_PATH = re.compile(r"(^|/)(__fixtures__|fixtures|__generated__|generated|\.storybook)/|[-._](fixtures|mocks)\.[a-z]+$|_pb2(_grpc)?\.py$")
LISTED_VALUE = re.compile(r"""^(case\s+[\w.$:]+:|case\s+("[^"]*"|'[^']*')\s*:|default\s*:|("[^"]*"|'[^']*'),?)$""")  # a label or a list entry
NEAR_TWIN = MIN_DISTINCT - 2  # a file that shares fewer raw lines with what the change wrote holds no copy of it


def left_out(path: str) -> bool:
    """True for a file the gate neither reports nor matches against: the sweep's exclusions, fixtures, generated code,
    migrations, declaration files."""
    return bool(review_shards.left_out_reason(path) or classify_delivery.MIGRATION_RE.search(path)
                or rf_value_sets.TEST_PATH.search(path) or MADE_PATH.search(path))


def declaration_lines(lines: list[str], ext: str) -> set[int]:
    """The line numbers that are no logic: a type declaration, an import list over several lines (Python, Rust), a
    Python docstring, a block comment (a license header), a `case` label or a list entry that is one literal."""
    opener = TYPE_OPEN.get("ts" if ext in code_nav.TS_EXTS else ext)
    out: set[int] = set()
    depth: int | None = None  # open brackets of the declaration being skipped
    prev, py_import = "", False
    until = ""  # what closes the docstring, block comment or Rust `use` being skipped
    for n, line in enumerate(lines, 1):
        s = line.strip()
        if until:
            out.add(n)
            until = "" if until in s else until
            continue
        doc = PY_DOC_OPEN.match(s) if ext == ".py" else None
        if doc:
            out.add(n)
            until = "" if doc.group(1) in s[doc.end():] else doc.group(1)
            continue
        if ext != ".py" and s.startswith("/*"):
            out.add(n)
            until = "" if "*/" in s else "*/"
            continue
        if ext == ".rs" and RUST_USE_OPEN.match(s):
            out.add(n)
            until = ";"
            continue
        if LISTED_VALUE.match(s):
            out.add(n)
            continue
        if ext == ".py":
            if py_import or PY_IMPORT_OPEN.match(s):
                out.add(n)
                py_import = ")" not in s
            continue
        if opener is None or not s or comment_only(s, ext):
            continue
        s = rs.blank_strings(s)
        delta = sum(s.count(c) for c in "{([") - sum(s.count(c) for c in "})]")
        if depth is not None and (depth > 0 or s.startswith(("|", "&", "{")) or prev.endswith(("=", "|", "&", ",", "extends"))):
            depth, prev = depth + delta, s
            out.add(n)
            continue
        depth = None
        if opener.match(s):
            depth, prev = delta, s
            out.add(n)
    return out


def comment_only(line: str, ext: str) -> bool:
    s = line.lstrip()
    if ext == ".py":
        return s.startswith("#")
    return s.startswith("//") or s.startswith("/*") or s.startswith("*")


def normalise(line: str, ext: str, strings: bool = False) -> str | None:
    """The comparable form of a line, or None when it is not code worth matching."""
    s = line.strip()
    if not s or comment_only(s, ext) or IMPORT.match(s):
        return None
    s = TRAILING[ext == ".py"].sub("", s) if strings else rs.blank_strings(s)
    s = re.sub(r"\s+", "", s)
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


def read(root: str, path: str) -> str:
    try:
        with open(os.path.join(root, path), encoding="utf-8", errors="replace") as fh:
            return fh.read(code_nav.MAX_FILE_BYTES)
    except OSError:
        return ""


def load(path: str, raw: str, logic_only: bool = False) -> tuple[list[int], list[int]]:
    """(line numbers, line hashes) of the normalised lines of RAW, the text of the file at PATH."""
    ext = os.path.splitext(path)[1]
    lines = raw.split("\n")
    skipped = declaration_lines(lines, ext) if logic_only else set()
    nums, hs = [], []
    in_list = False  # inside a TypeScript import or re-export list that runs over several lines
    for n, line in enumerate(lines, 1):
        if ext in code_nav.TS_EXTS:
            s = line.strip()
            if in_list:
                in_list = "}" not in s
                continue
            if TS_LIST_OPEN.match(s):
                in_list = True
                continue
        if n in skipped:
            continue
        norm = normalise(line, ext, strings=logic_only)
        if norm is not None:
            nums.append(n)
            hs.append(int.from_bytes(hashlib.blake2b(norm.encode(), digest_size=8).digest(), "big"))  # the same in every process
    return nums, hs


class Kept:
    """The gate's normalised lines per file, kept between runs, so a later round reads again only what changed. Lives
    under `.agent-staging` when the repository has one; a file is taken as unchanged by its size and modification time,
    and a change to this script drops everything."""

    def __init__(self, root: str, on: bool) -> None:
        home = os.path.join(root, ".agent-staging")
        self.path = os.path.join(home, "clone-lines.marshal") if on and os.path.isdir(home) else ""
        self.root, self.new = root, False
        self.stamp = os.stat(__file__).st_mtime_ns
        self.files: dict = {}
        if self.path:
            try:
                with open(self.path, "rb") as fh:
                    stamp, files = marshal.loads(fh.read())
                self.files = files if stamp == self.stamp else {}
            except (OSError, ValueError, EOFError, TypeError):
                pass

    def of(self, path: str) -> tuple | None:
        """(key, lines or None) of PATH; None when nothing is kept."""
        if not self.path:
            return None
        try:
            st = os.stat(os.path.join(self.root, path))
        except OSError:
            return None
        key = (st.st_mtime_ns, st.st_size)
        have = self.files.get(path)
        return key, (have[1], have[2]) if have and have[0] == key else None

    def put(self, path: str, key: tuple, got: tuple) -> None:
        self.files[path], self.new = (key, *got), True

    def save(self) -> None:
        if not self.new:
            return
        try:
            with tempfile.NamedTemporaryFile("wb", dir=os.path.dirname(self.path), delete=False) as fh:
                fh.write(marshal.dumps((self.stamp, self.files)))
            os.replace(fh.name, self.path)
        except OSError:
            pass


def near_lines(root: str, changed: set[str], added: dict[str, set[int]]) -> set[str]:
    """The stripped lines the change wrote, with and without a trailing comment: what `find_blocks` sifts twins by."""
    out: set[str] = set()
    for p in changed:
        lines = read(root, p).split("\n")
        for n in added[p]:
            if n <= len(lines):
                s = lines[n - 1].strip()
                out |= {s, TRAILING[p.endswith(".py")].sub("", s)}
    return {s for s in out if len(s) >= 4 and not TRIVIAL.match(s)}


def windows(hs: list[int]) -> list[int]:
    return [hash(tuple(hs[i:i + WINDOW])) for i in range(len(hs) - WINDOW + 1)]


def blobs(root: str, specs: list[str]) -> list[str]:
    """The text of each `<ref>:<path>` of SPECS, "" where there is none: one git process for all of them."""
    done = subprocess.run(["git", "-C", root, "cat-file", "--batch"], input="".join(s + "\n" for s in specs).encode(),
                          capture_output=True, check=True)
    out, data, at = [], done.stdout, 0
    for _spec in specs:
        end = data.index(b"\n", at)
        head = data[at:end].split()
        at = end + 1
        if len(head) == 3 and head[2].isdigit():
            size = int(head[2])
            out.append(data[at:at + size].decode("utf-8", "replace"))
            at += size + 1
        else:
            out.append("")
    return out


def left_a_file(root: str, base: str) -> Counter:
    """The windows that a file held at BASE and no longer holds: what the change moved or removed."""
    gone: Counter = Counter()
    paths = [p for p in rs.git(root, "diff", "--name-only", "--no-renames", "--diff-filter=DM", "-z", "%s..HEAD" % base).split("\0")
             if p and os.path.splitext(p)[1] in EXT and not left_out(p)]
    for p, text in zip(paths, blobs(root, ["%s:%s" % (base, p) for p in paths])):
        before = load(p, text, logic_only=True)[1]
        gone += Counter(windows(before)) - Counter(windows(load(p, read(root, p), logic_only=True)[1]))
    return gone


def find_blocks(root: str, base: str, head: str, include_tests: bool, gate: bool = False) -> tuple[list[dict], int]:
    """(blocks, number of changed source files scanned). GATE: only windows the change wrote whole and did not move,
    only twins in another file, and without what `left_out` and `declaration_lines` name. A file that shares fewer
    than `NEAR_TWIN` raw lines with what the change wrote is not hashed."""
    paths, added = rs.added_lines(root, base, head)
    files = source_files(root, include_tests)
    if gate:
        files = [p for p in files if not left_out(p)]
    quantify = all if gate else any
    fset = set(files)
    changed = {p for p in paths if p in fset and p in added}
    nums: list[list[int]] = []
    hashes: list[list[int]] = []
    first: dict[int, tuple[int, int]] = {}
    more: dict[int, list[tuple[int, int]]] = {}
    near = near_lines(root, changed, added) if gate else set()
    kept = Kept(root, gate)
    for fi, p in enumerate(files):
        hit = kept.of(p)
        if hit and hit[1]:
            ns, hs = hit[1]
        else:
            raw = read(root, p)
            if gate and p not in changed and len(near.intersection(map(str.strip, raw.split("\n")))) < NEAR_TWIN:
                ns, hs = [], []  # sifted for this change only: not kept
            else:
                ns, hs = load(p, raw, logic_only=gate)
                if hit:
                    kept.put(p, hit[0], (ns, hs))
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
    kept.save()
    gone = left_a_file(root, base) if gate else Counter()
    wrote = Counter(k for fi, p in enumerate(files) if gone and p in changed
                    for i, k in enumerate(windows(hashes[fi])) if all(n in added[p] for n in nums[fi][i:i + WINDOW]))
    moved = {k for k, n in gone.items() if 0 < wrote[k] <= n}  # as many new places as old ones went: a move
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
            if quantify(flag[i:i + WINDOW]) and len(set(hs[i:i + WINDOW])) >= MIN_DISTINCT:
                k = hash(tuple(hs[i:i + WINDOW]))
                cands = [first[k]] + more.get(k, [])
                twins = [(tf, ti) for tf, ti in cands if (tf != fi or abs(ti - i) >= WINDOW)
                         and (tf, ti) != (fi, i)]
                if len(cands) == 1:
                    twins = []
                if gate:
                    twins = [] if k in moved else [t for t in twins if t[0] != fi]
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


def gated(root: str, base: str, head: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for: one per (file, file that holds the same block)."""
    items: dict[str, dict] = {}
    for b in find_blocks(root, base, head, include_tests=False, gate=True)[0]:
        if b["lines"] < GATE_LINES:
            continue
        t = b["twins"][0]
        key = "%s %s" % (b["path"], t["path"])
        if key in items:
            items[key]["count"] += 1
            items[key]["text"] = items[key]["first"] + " (%d such blocks)" % items[key]["count"]
            items[key]["spans"].append((b["start"], b["end"]))
            continue
        text = "lines %d-%d, written by this change, are also at %s:%d-%d (%d lines of code)" % (
            b["start"], b["end"], t["path"], t["start"], t["end"], b["lines"])
        items[key] = {"kind": "new-clone", "key": key, "where": "%s:%d" % (b["path"], b["start"]), "path": b["path"],
                      "spans": [(b["start"], b["end"])], "count": 1, "first": text, "text": text}
    return list(items.values())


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
    with tempfile.TemporaryDirectory() as tmp:
        def g(*a):
            subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", *a], capture_output=True, check=True)

        def w(rel, text):
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w", encoding="utf-8") as fh:
                fh.write(text)

        steps = ["  const rows%d = await load%d(input, options.limit%d)" % (i, i, i) for i in range(12)]
        fn = lambda name, lines: "\n".join(["export async function %s(input) {" % name] + lines + ["}"]) + "\n"
        shape = "export interface Shape {\n" + "".join("  field%d: Record<string, number%d>\n" % (i, i) for i in range(12)) + "}\n"
        g("init", "-q")
        w("src/old.ts", fn("old", steps) + shape)
        g("add", "-A")
        g("commit", "-q", "-m", "base")
        base = subprocess.run(["git", "-C", tmp, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

        def change(**files):
            g("reset", "-q", "--hard", base)
            for rel, text in files.items():
                w(rel.replace("__", "/").replace("_dot_", "."), text)
            g("add", "-A")
            g("commit", "-q", "-m", "change")
            return gated(tmp, base, "HEAD")

        got = change(src__new_dot_ts=fn("fresh", steps[:GATE_LINES]))
        check("new-clone: a copied block of the threshold names both locations",
              [i["key"] for i in got] == ["src/new.ts src/old.ts"] and got[0]["where"] == "src/new.ts:2" and "src/old.ts:2-9" in got[0]["text"], got)
        check("new-clone: one line below the threshold is no item", change(src__new_dot_ts=fn("fresh", steps[:GATE_LINES - 1])) == [])
        check("new-clone: tests, migrations and declaration files are left out",
              change(src__new_dot_spec_dot_ts=fn("a", steps), db__migrations__0001_dot_ts=fn("b", steps), src__x_dot_d_dot_ts=fn("c", steps),
                     src__api_dot_generated_dot_ts=fn("d", steps)) == [])
        check("new-clone: a repeated type declaration is no item", change(src__shape_dot_ts=shape.replace("Shape", "Other")) == [])
        check("new-clone: a block the change only edited one line of is no item",
              change(src__old_dot_ts=fn("old", steps).replace("rows0 ", "first ") + shape) == [])
        usage = lambda text: ["  <Field", '    label="%s"' % text] + ["    prop%d={value%d}" % (i, i) for i in range(5)] + ['    hint="%s"' % text]
        w("src/usage.tsx", "\n".join(usage("alpha")) + "\n")
        g("add", "-A")
        g("commit", "-q", "-m", "usage")
        base = subprocess.run(["git", "-C", tmp, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        check("new-clone: the same usage with other texts is no item", change(src__other_dot_tsx="\n".join(usage("beta")) + "\n") == [])
        check("new-clone: a trailing comment does not hide a copy",
              [i["key"] for i in change(src__new_dot_ts=fn("fresh", [l + " // why" for l in steps]))] == ["src/new.ts src/old.ts"])
        lines40 = ["  const moved%d = await move%d(input, ctx.option%d)" % (i, i, i) for i in range(12)]
        docs = ['"""'] + ["Sentence %d of the licence of this module." % i for i in range(12)] + ['"""']
        uses = "use crate::{\n" + "".join("    module%d::Thing%d,\n" % (i, i) for i in range(12)) + "};\n"
        labels = "switch (kind) {\n" + "".join('    case "kind%d":\n' % i for i in range(12)) + "      return one\n}\n"
        check("new-clone: the same case labels and a fixtures or Storybook file are no items",
              change(src__a_dot_ts=labels, src__b_dot_ts=labels, src__c_dot_fixtures_dot_ts=fn("c", steps),
                     _dot_storybook__s_dot_tsx=fn("s", steps)) == [])
        check("new-clone: a docstring, a block comment, a Rust use list and a fixtures folder are no items",
              change(src__a_dot_py="\n".join(docs) + "\n", src__b_dot_py="\n".join(docs) + "\n", src__a_dot_rs=uses, src__b_dot_rs=uses,
                     src__c_dot_ts="/*\n" + "\n".join(steps) + "\n*/\n", src__fixtures__f_dot_ts=fn("f", steps)) == [])
        w("src/from.ts", fn("from", lines40))
        w("src/kept.ts", fn("kept", lines40))
        g("add", "-A")
        g("commit", "-q", "-m", "two copies before the change")
        base = subprocess.run(["git", "-C", tmp, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        got = change(src__from_dot_ts="export const gone = 1\n", src__to_dot_ts=fn("to", lines40))
        check("new-clone: a moved block is no item, also when a third file already held it", got == [], got)
        got = change(src__from_dot_ts="export const gone = 1\n", src__to_dot_ts=fn("to", lines40), src__too_dot_ts=fn("too", lines40))
        check("new-clone: a block that left one file and stands in two new ones is reported", got != [], got)
        g("reset", "-q", "--hard", base)
        os.makedirs(os.path.join(tmp, ".agent-staging"), exist_ok=True)
        w("src/new.ts", fn("fresh", steps))
        g("add", "src")
        g("commit", "-q", "-m", "kept")
        first = gated(tmp, base, "HEAD")
        check("new-clone: a later run answers the same from the kept lines, and sees a file that changed since",
              os.path.isfile(os.path.join(tmp, ".agent-staging", "clone-lines.marshal")) and gated(tmp, base, "HEAD") == first and first != []
              and (w("src/old.ts", "export const gone = 1\n") or gated(tmp, base, "HEAD") == []), first)
        both = change(src__a_dot_ts=fn("a", [l.replace("rows", "other") for l in steps]),
                      src__b_dot_ts=fn("b", [l.replace("rows", "other") for l in steps]))
        check("new-clone: two files of the change that hold one block are one item", [i["key"] for i in both] == ["src/a.ts src/b.ts"], both)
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
