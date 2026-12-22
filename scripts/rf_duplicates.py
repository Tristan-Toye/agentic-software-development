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

In TypeScript and JavaScript it also reports a copy that is smaller than a window: an expression
or an object literal that the change wrote and that the repository holds twice or more.

# Usage

    rf_duplicates.py --root DIR --base SHA [--head HEAD] [--max N=30] [--include-tests]
                     [--field] [--out FILE.json] [--log DOSSIER]
    rf_duplicates.py --selftest

Prints one line per block, longest first, then the repeated expressions and object literals
under their own heading. A repeat ranks first by the number of its places that the change
wrote, then by its places (counted up to PLACES_CAP: past that a shape is an idiom of the code
base, not a copy this change made), then by length in tokens. Each of the two groups
has at most `--max` lines (the rest are counted on a `... <n> more` line, never dropped
silently), so long copied blocks do not push the small repeats out of a capped report:

    path:a-b  ==  other/path:c-d  (<n> lines)
    path:a-b  ==  other/path:c-d  (<n> lines) (+<k> more places)

then one summary line for the build log:

    DUPLICATES: <n> blocks in <k> changed files (longest <m> lines)[; <r> repeated expressions and object literals]
    DUPLICATES: none in <k> changed files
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

# Repeated expressions and object literals

TypeScript and JavaScript only, without declaration and generated files (`.d.ts`, `.gen.`,
`.generated.`). The script compares tokens, so spacing, comments, line breaks,
quote style and trailing commas do not count. String contents do count, unlike in a window: in a
span this small they carry the meaning. Two kinds are compared:

- An expression of 11 tokens or more that computes something: it has a ternary, a logical, a
  comparison (`<` and `>` alone do not count: they also write generics and JSX) or an arithmetic
  operator. Local variable names do not count, only which of them are the same, so
  `a < b ? a + b : b + a` is `x < y ? x + y : y + x`. Member names, called names, capitalised
  names, numbers and the text and interpolations of a template literal count.
- An object literal of 9 tokens or more with three `key: value` entries or more, or two entries
  whose values are not a plain literal or a bare name, or two numbers in three places of one
  file (a table). Numbers and the object a field is read from do not count, so
  `{ day: row.day, n: 1 }` is `{ day: input.day, n: 2 }`: those are the parameters of the helper
  that is missing. A brace in a type (`type`, `interface`, an annotation, a generic argument,
  `as`, `satisfies`) is not an object literal.

A repeat is reported when the change added a line of one of its places. It prints in the same form
as a window block, with a length in file lines. A repeat inside a larger reported one is dropped,
and two that share a file and its lines are one place.

The check cannot see a rule that the change states inline although a predicate already answers it
(`isAllowedPair`): the two texts differ. That stays the reviewer's judgement.

Exit codes: 0 the report printed (blocks or none); 2 unusable input (not a git repository, an
unknown base).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import bisect
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict

import code_nav
import review_signals as rs
from rf_value_sets import GENERATED_PATH

WINDOW = 8
MIN_DISTINCT = 6  # a window with fewer different lines is a table, a list or switch arms, not logic
EXT = {".rs", ".py", ".cs", *code_nav.TS_EXTS}
EXTRA_SKIP = {"inspiration-repos", "research", ".discovery"}
TEST_PATH = re.compile(rs.TEST_PATH.pattern + r"|(^|/)[^/]*Tests?/")
TRIVIAL = re.compile(r"^[\W_]*$")
IMPORT = re.compile(r"^(use|import|using|from\s+\S+\s+import)\b|^export\s*\*")
TS_LIST_OPEN = re.compile(r"^(import\b|export\s+(type\s+)?\{)[^;]*\{[^}]*$|^export\s+(type\s+)?\{[^}]*$")
MAX_TWINS = 50
MIN_EXPR_TOKENS = 11  # `a < b ? a + b : b + a`
MIN_OBJECT_TOKENS = 9  # `{ num: 1n, den: 3n }`
MIN_OBJECT_ENTRIES = 3  # fewer count only when two values are computed, or one file holds a table of them
PLACES_CAP = 5  # past this many places a shape is a code-base idiom: more places add no rank
MANY_PLACES = 3  # places in one file: a table whose entries spell the same numeric construction
TOKEN = re.compile(r""""[^"\n]*"|'[^'\n]*'|`[^`]*`|\d[\w.]*|[A-Za-z_$#][\w$]*|===|!==|\.\.\.|=>|==|!=|<=|>=|&&=|\|\|=|\?\?="""
                   r"""|&&|\|\||\?\?|\?\.|\?:|</|/>|\+\+|--|\*\*=|\+=|-=|\*=|/=|%=|\*\*|\S""")
OPERATORS = {"?", "&&", "||", "??", "===", "!==", "==", "!=", "<=", ">=", "+", "-", "*", "/", "%", "**"}
ASSIGN = {"=", "+=", "-=", "*=", "/=", "%=", "**=", "&&=", "||=", "??="}
ENDS = ASSIGN | {";", ",", "=>", "</", "/>", "return", "throw", "const", "let", "var", "export", "default", "case", "else", "yield"}
OBJECT_AFTER = {"=", "(", "[", ",", ":", "?", "&&", "||", "??", "return", "..."}
CONTINUES = OPERATORS | ASSIGN | {".", "?.", ":", "=>"}  # a line break beside one of these ends nothing
# A template literal with interpolations is "`[" text "${" expression "}$" text "]`".
OPENERS = {"(", "[", "{", "`[", "${"}
CLOSERS = {")", "]", "}", "]`", "}$"}
# names that are not local variables: an expression keeps them when it renames its identifiers
FIXED_NAMES = frozenset("""as async await break case catch class const continue default delete do else export extends false
finally for from function if import in instanceof let new null of return satisfies static super switch this throw true try
typeof undefined var void while yield any bigint boolean never number object string symbol unknown keyof readonly infer
console document window process globalThis navigator localStorage sessionStorage fetch""".split())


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


def is_name(t: str) -> bool:
    return bool(t) and (t[0].isalpha() or t[0] in "_$")


def interpolation_end(text: str, i: int) -> int:
    """The index of the `}` that closes the interpolation whose code starts at i, else the length of text."""
    depth = 0
    while i < len(text):
        c = text[i]
        if c in "'\"`":
            i += 1
            while i < len(text) and text[i] != c:
                if c == "`" and text.startswith("${", i):
                    i = interpolation_end(text, i + 2)
                elif text[i] == "\\":
                    i += 1
                i += 1
        elif c == "{":
            depth += 1
        elif c == "}":
            if not depth:
                return i
            depth -= 1
        i += 1
    return len(text)


def tokenise(text: str) -> list[tuple[str, int]]:
    """(token, offset) of each token. The code inside a template literal's `${...}` is tokens too."""
    masked = code_nav.ts_mask(text)[0]  # the mask keeps offsets; a string token takes its text from the source
    out: list[tuple[str, int]] = []
    for m in TOKEN.finditer(masked):
        a, tok = m.start(), text[m.start():m.end()]
        if tok[0] != "`" or "${" not in tok:
            out.append((tok, a))
            continue
        out.append(("`[", a))
        i = chunk = 1
        while i < len(tok) - 1:
            if tok.startswith("${", i):
                if i > chunk:
                    out.append(('"%s"' % tok[chunk:i], a + chunk))
                end = interpolation_end(tok, i + 2)
                out.append(("${", a + i))
                out += [(t, a + i + 2 + at) for t, at in tokenise(tok[i + 2:end])]
                out.append(("}$", a + end))
                i = chunk = end + 1
            else:
                i += 2 if tok[i] == "\\" else 1
        if len(tok) - 1 > chunk:
            out.append(('"%s"' % tok[chunk:-1], a + chunk))
        out.append(("]`", a + len(tok) - 1))
    return out


def declared_types(toks: list[str], lines: list[int]) -> set[int]:
    """The token indexes of each `type X = ...` and `interface X { ... }` declaration."""
    out: set[int] = set()
    n = len(toks)
    for i, t in enumerate(toks):
        if t not in ("type", "interface") or i + 2 >= n or not is_name(toks[i + 1]) or (i and toks[i - 1] in (".", "?.")):
            continue
        if t == "type" and toks[i + 2] not in ("=", "<"):
            continue
        depth, j, body = 0, i + 2, False
        while j < n:
            u = toks[j]
            if depth == 0 and body and t == "type" and lines[j] > lines[j - 1] and u not in ("|", "&", "?", ":", "=>", ".") \
                    and toks[j - 1] not in ("=", "|", "&", "=>", ",", "?", ":"):
                break
            if u in OPENERS:
                depth += 1
            elif u in CLOSERS:
                depth -= 1
                if depth < 0 or (depth == 0 and u == "}" and t == "interface"):
                    break
            elif depth == 0 and u == ";":
                break
            body = body or u == "="
            j += 1
        out.update(range(i, min(j + 1, n)))
    return out


def spans(toks: list[str], lines: list[int], adjacent: set[int]) -> list[tuple[str, int, int]]:
    """(kind, first token, last token) of each object literal and each computing expression."""
    out: list[tuple[str, int, int]] = []
    opened: list[tuple[int, bool]] = []  # per open bracket: its token, whether it opens an object literal
    seg: list[int | None] = [None]  # per bracket level: the first token of the expression being read
    ternary = [0]  # per bracket level: the `?` that still wait for their `:`
    angle = [0]  # per bracket level: the open generic argument lists
    typed = declared_types(toks, lines)
    ternary_before: dict[int, int] = defaultdict(int)  # per `:`: the `?` open when it was read

    def close(end: int) -> None:
        a, seg[-1] = seg[-1], None
        if a is None:
            return
        if end - a > 2 and toks[a + 1] == ":":  # `key: <expression>`
            a += 2
        depth, computes = 0, False
        for t in toks[a:end + 1]:
            if t in OPENERS:
                depth += 1
            elif t in CLOSERS:
                depth -= 1
            elif depth == 0 and t in OPERATORS:
                computes = True
        if computes and end - a + 1 >= MIN_EXPR_TOKENS:
            out.append(("expression", a, end))

    for i, t in enumerate(toks):
        prev = toks[i - 1] if i else ""
        if i and lines[i] > lines[i - 1] and prev not in CONTINUES | OPENERS | {","} \
                and t not in CONTINUES | CLOSERS | {"?"}:
            close(i - 1)
        if t == ":":
            ternary_before[i] = ternary[-1]
        if t == "?":
            ternary[-1] += 1
        elif t == ":" and ternary[-1]:
            ternary[-1] -= 1
        elif t == "<" and i in adjacent and is_name(prev):  # `Array<`; a comparison has a space before it
            angle[-1] += 1
        elif t == ">" and angle[-1]:
            angle[-1] -= 1
        elif t == ";":
            ternary[-1] = angle[-1] = 0
        if t in OPENERS:
            literal = t == "{" and (prev in OBJECT_AFTER or (prev == "{" and i > 1 and toks[i - 2] == "=")
                                    or (prev == "default" and i > 1 and toks[i - 2] == "export"))
            # a `:` leads to a value in a ternary or an object literal, and to a type everywhere else
            if literal and prev == ":":
                literal = bool(ternary_before[i - 1]) or bool(opened and opened[-1][1])
            literal = literal and i not in typed and not any(angle)
            if t == "{" and not literal:
                close(i - 1)
            elif seg[-1] is None:
                seg[-1] = i
            opened.append((i, literal))
            seg.append(None)
            ternary.append(0)
            angle.append(0)
        elif t in CLOSERS:
            if not opened:
                close(i - 1)
                continue
            close(i - 1)
            seg.pop()
            ternary.pop()
            angle.pop()
            a, literal = opened.pop()
            # `{ a, b } = x` and `({ a, b }: Props)` take an object apart; they build none
            if literal and i - a + 1 >= MIN_OBJECT_TOKENS and toks[i + 1:i + 2] != ["="] and len(entries(toks[a + 1:i])) >= 2 \
                    and (toks[i + 1:i + 2] != [":"] or ternary[-1]):  # `{ a, b }: Props` takes an object apart
                out.append(("object", a, i))
        elif t in ENDS:
            close(i - 1)
        elif seg[-1] is None:
            seg[-1] = i
    close(len(toks) - 1)
    return [s for s in out if s[1] not in typed]


def entries(body: list[str]) -> list[list[str]]:
    """The values of the `key: value` entries of a brace body; none when a `;` shows that it is a block or a type."""
    depth, start = 0, 0
    values: list[list[str]] = []
    value: int | None = None
    for i, t in enumerate(body + [","]):
        if t in OPENERS:
            depth += 1
        elif t in CLOSERS:
            depth -= 1
        elif depth == 0 and t == ";":
            return []
        elif depth == 0 and t == ",":
            if value is not None:
                values.append(body[value:i])
            start, value = i + 1, None
        elif depth == 0 and t == ":" and i == start + 1:
            value = i + 1
    return values


def plain(value: list[str]) -> bool:
    """A number, a string, a boolean, a bare name, or a literal of those: nothing that a helper would compute."""
    if value[0] in ("{", "["):
        return not any(t in OPERATORS or t in ("(", ".", "?.", "`[") for t in value)
    return len(value) == 1 or (len(value) == 2 and value[0] == "-")


def enough(shape_: tuple[str, ...], found: list[tuple[str, int, int, int, int]]) -> bool:
    """Whether a repeat is more than a common small literal."""
    if shape_[0] != "object":
        return True
    values = entries(list(shape_[2:-1]))
    return (len(values) >= MIN_OBJECT_ENTRIES or sum(not plain(v) for v in values) >= 2
            or (all(v[-1][0].isdigit() for v in values) and max(Counter(at[0] for at in found).values()) >= MANY_PLACES))


def shape(kind: str, toks: list[str]) -> tuple[str, ...]:
    """The comparable form of one span."""
    out: list[str] = []
    names: dict[str, str] = {}  # the local names of an expression, numbered by first use
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        prev = toks[i - 1] if i else ""
        if t == "," and nxt in (")", "]", "}"):
            continue
        member = prev in (".", "?.")
        if t[0] == "'":
            t = '"%s"' % t[1:-1]
        elif kind == "object" and t[0].isdigit():
            t = "0"
        elif kind == "object" and nxt in (".", "?.") and is_name(t) and not member:
            t = "$"
        elif (kind == "expression" and is_name(t) and not member and t not in FIXED_NAMES and not t[0].isupper()
              and nxt != "(" and not (nxt == ":" and prev in ("{", ","))
              and prev != "</" and not (prev == "<" and (nxt in (">", "/>") or is_name(nxt)))):
            t = names.setdefault(t, "\u00a7%d" % (len(names) + 1))
        out.append(t)
    return (kind, *out)


def shapes_of(path: str, text: str) -> list[tuple[tuple[str, ...], int, int, int, int]]:
    """(shape, first token, last token, first line, last line) of each span of one file."""
    try:
        found = tokenise(text)
    except (code_nav.ParseError, RecursionError):
        return []
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    toks = [t for t, _ in found]
    lines = [bisect.bisect_right(starts, at) for _, at in found]
    adjacent = {i for i, (_, at) in enumerate(found) if at and not text[at - 1].isspace()}
    return [(shape(kind, toks[a:b + 1]), a, b, lines[a], lines[b]) for kind, a, b in spans(toks, lines, adjacent)]


def repeats(root: str, files: list[str], changed: set[str], added: dict[str, set[int]]) -> list[dict]:
    """Blocks for the expressions and object literals the change wrote that exist twice or more,
    ranked by the places the change wrote, then by places up to PLACES_CAP, then by tokens."""
    def read(path: str) -> str:
        try:
            with open(os.path.join(root, path), encoding="utf-8", errors="replace") as fh:
                return fh.read(code_nav.MAX_FILE_BYTES)
        except OSError:
            return ""

    ts = [p for p in files if os.path.splitext(p)[1] in code_nav.TS_EXTS and not GENERATED_PATH.search(p)]
    mine = {p: shapes_of(p, read(p)) for p in ts if p in changed}
    wanted = {s[0] for p, found in mine.items() for s in found if added[p].intersection(range(s[3], s[4] + 1))}
    if not wanted:
        return []
    # a file that lacks a word of every wanted shape holds none of them: do not tokenise it
    words = [sorted({t for t in k[1:] if t != "$" and (t[0].isalpha() or t[0] in "_$")}, key=len, reverse=True) for k in wanted]
    places: dict[tuple, list[tuple[str, int, int, int, int]]] = defaultdict(list)
    for p in ts:
        found = mine.get(p)
        if found is None:
            text = read(p)
            if not any(all(w in text for w in need) for need in words):
                continue
            found = shapes_of(p, text)
        for k, a, b, first, last in found:
            if k in wanted and not any(q == p and (a <= pb and pa <= b or (first, last) == (f, l))
                                       for q, pa, pb, f, l in places[k]):
                places[k].append((p, a, b, first, last))

    def is_new(at: tuple[str, int, int, int, int]) -> bool:
        return at[0] in changed and bool(added[at[0]].intersection(range(at[3], at[4] + 1)))

    claimed: list[tuple[str, int, int]] = []
    out = []
    for k, found in sorted(places.items(), key=lambda kv: (-len(kv[0]), kv[1][0])):
        new = [at for at in found if is_new(at) and not any(p == at[0] and a <= at[1] and at[2] <= b for p, a, b in claimed)]
        if len(found) < 2 or not new or not enough(k, found):
            continue
        at = new[0]
        claimed += [(p, a, b) for p, a, b, _, _ in found]
        out.append({"path": at[0], "start": at[3], "end": at[4], "lines": at[4] - at[3] + 1, "tokens": len(k) - 1,
                    "new": sum(1 for x in found if is_new(x)),
                    "twins": [{"path": p, "start": first, "end": last, "lines": last - first + 1}
                              for p, a, b, first, last in found if (p, a) != (at[0], at[1])]})
    return sorted(out, key=lambda b: (-b["new"], -min(len(b["twins"]) + 1, PLACES_CAP), -b["tokens"],
                                      b["path"], b["start"]))


def find_blocks(root: str, base: str, head: str, include_tests: bool) -> tuple[list[dict], int]:
    """(blocks, number of changed source files scanned). The copied blocks come first; a repeat
    smaller than a window has a `tokens` length and follows them."""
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
    windows = dedupe(blocks)
    small = [b for b in repeats(root, files, changed, added)
             if not any(w["path"] == b["path"] and w["start"] <= b["start"] and b["end"] <= w["end"] for w in windows)]
    return windows + small, len(changed)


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
    copied = [b for b in blocks if "tokens" not in b]
    small = [b for b in blocks if "tokens" in b]
    lines: list[str] = []
    for head_line, group in (("", copied), ("Repeated expressions and object literals (most places this change wrote first):", small)):
        if group and head_line:
            lines.append(head_line)
        lines += [render(b) for b in group[:cap]]
        if len(group) > cap:
            lines.append(f"... {len(group) - cap} more (raise --max to list them)")
    if blocks:
        longest = f" (longest {copied[0]['lines']} lines)" if copied else ""
        repeated = f"; {len(small)} repeated expressions and object literals" if small else ""
        summary = f"DUPLICATES: {len(copied)} blocks in {k} changed files{longest}{repeated}"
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


def repeat_cases(repo: str, check) -> None:
    """The copies smaller than a window: an expression or an object literal."""
    os.makedirs(repo)

    def run(*args: str) -> None:
        subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *args], capture_output=True, check=True)

    def change(files: dict[str, str]) -> list[str]:
        for rel, text in files.items():
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        run("add", "-A")
        run("commit", "-q", "-m", "c")
        return [l for l in report(repo, "HEAD~1", "HEAD", 30)[0] if "==" in l]

    run("init", "-q")
    old = "export const left = (a: string, b: string) => (a.length > 0 && b.length > 0 ? a + b : b)\n"
    run("commit", "-q", "--allow-empty", "-m", "root")
    change({"old.ts": old + old.replace("left", "right")})

    lines = change({"rates.ts": "export const RATES = {\n  third: { num: 1n, den: 3n },\n  half: { num: 1n, den: 2n },\n"
                                "  fifth: { num: 1n, den: 5n },\n}\n"})
    check("shape 1: table entries that spell the same construction", lines == ["rates.ts:2-2  ==  rates.ts:3-3  (1 lines) (+1 more places)"], lines)
    lines = change({"pair-a.ts": "export function a1(a: string, b: string) {\n  const key = a < b ? a + b : b + a\n  return seen.has(key)\n}\n",
                    "pair-b.ts": "export function b1(a: string, b: string) {\n  return cache.get(a < b ? a + b : b + a);\n}\n"})
    check("shape 2: the same pair key in two places", lines == ["pair-a.ts:2-2  ==  pair-b.ts:2-2  (1 lines)"], lines)
    lines = change({"write.ts": """export async function saveOne(input: Entry) {
  await db.from("entries").upsert(
    { user_id: input.userId, day: input.day, amount: input.amount },
    { onConflict: "user_id,day" },
  )
}

export async function saveMany(rows: Entry[]) {
  await db.from("entries").upsert(
    rows.map((row) => ({
      user_id: row.userId,
      day: row.day,
      amount: row.amount,
    })),
    { onConflict: "user_id,day" },
  )
}
"""})
    check("shape 3: a write and its batch form repeat the field mapping", lines == ["write.ts:3-3  ==  write.ts:10-14  (1 lines)"], lines)
    lines = change({"short.ts": "const s = a + b\nconst t = a + b\nconst u = x?.y\nconst v = x?.y\nsend({ id })\nsend({ id })\n"
                                "const [p, setP] = useState<string>(\"\")\nconst [q, setQ] = useState<string>(\"\")\n"})
    check("a short common expression twice is not flagged", lines == [], lines)
    lines = change({"old.ts": old + old.replace("left", "right") + "export const added = 1\n"})
    check("a repeat only in unchanged lines is not flagged", lines == [], lines)
    lines = change({"third.ts": old.replace("left", "third")})
    check("a new copy of an old expression is flagged, with every place",
          lines == ["third.ts:1-1  ==  old.ts:1-1  (1 lines) (+1 more places)"], lines)
    lines = change({"fail.ts": 'fail({ ok: false, error: "no token" })\nfail({ ok: false, error: "bad body" })\n'})
    check("object literals that differ in a string are not flagged", lines == [], lines)
    lines = change({"take.ts": "const { id: a, name: b, size: c } = one\nconst { id: a, name: b, size: c } = two\n",
                    "view.tsx": "export const V = () => <div className=\"a b\"><span>{one}</span></div>\n"
                                "export const W = () => <div className=\"a b\"><span>{one}</span></div>\n"})
    check("destructuring and JSX markup are not flagged", lines == [], lines)

    # the group of its own
    body = "".join(f"  const v{i} = step{i}(input, v{i - 1})\n" for i in range(1, 11))
    change({"long-a.ts": "export function longA(input: In) {\n" + body + "}\n"})
    change({"long-b.ts": "export function longB(input: In) {\n" + body + "}\n",
            "r1.ts": "export const r1 = (p: P) => send(p.left > 0 && p.right > 0 ? p.left : p.right)\n",
            "r2.ts": "export const r2 = (p: P) => emit(p.left > 0 && p.right > 0 ? p.left : p.right)\n"})
    capped = report(repo, "HEAD~1", "HEAD", 1)[0]
    check("a long copied block does not push the repeats out of a capped report",
          any(l.startswith("long-b.ts") for l in capped) and any(l.startswith("r1.ts") for l in capped), capped)
    lines = change({"rank.ts": "export const q1 = (m: M) => push(m.aa > 0 && m.bb > 0 ? m.aa + m.bb : m.bb - m.aa)\n"
                               "export const q2 = (m: M) => push(m.aa > 0 && m.bb > 0 ? m.aa + m.bb : m.bb - m.aa)\n"
                               + "".join(f"export const n{i} = (m: M) => pull(m.cc > 0 && m.dd > 0 ? m.cc : m.dd)\n" for i in range(3))})
    check("the repeats rank by number of places before length", [l.split()[0] for l in lines] == ["rank.ts:3-3", "rank.ts:1-1"], lines)
    idiom = "export const g{i} = (m: M) => keep(m.ee > 0 && m.ff > 0 ? m.ee * m.ff : m.ff - m.ee)\n"
    change({f"idiom{i}.ts": idiom.format(i=i) for i in range(8)})
    lines = change({"uses.ts": idiom.format(i=9),
                    "copy-a.ts": "export const c1 = (m: M) => mark(m.gg > 0 && m.hh > 0 ? m.gg + m.hh : m.hh + m.gg)\n",
                    "copy-b.ts": "export const c2 = (m: M) => mark(m.gg > 0 && m.hh > 0 ? m.gg + m.hh : m.hh + m.gg)\n"})
    check("a copy the change wrote twice ranks above an old idiom it used once",
          [l.split()[0] for l in lines][:2] == ["copy-a.ts:1-1", "uses.ts:1-1"], lines)

    lines = change({"alpha-a.ts": "export function hasPair(a: string, b: string) {\n  const found = a < b ? a + b : b + a\n  return found\n}\n",
                    "alpha-b.ts": "export function lookup(x: string, y: string) {\n  return cache.get(x < y ? x + y : y + x)\n}\n"})
    check("shape 2: the same pair key under other variable names",
          any(l.startswith("alpha-a.ts:2-2") and "alpha-b.ts:2-2" in l for l in lines), lines)
    lines = change({"tmpl-a.ts": "export const k1 = (c: string, d: string) => (c < d ? `${c}|${d}` : `${d}|${c}`)\n",
                    "tmpl-b.ts": "export const k2 = (e: string, f: string) => (e < f ? `${e}|${f}` : `${f}|${e}`)\n"})
    check("shape 2: the same pair key as template literals", lines == ["tmpl-a.ts:1-1  ==  tmpl-b.ts:1-1  (1 lines)"], lines)
    lines = change({"called.ts": "const t1 = one.size > 0 && open(one) ? one.head : one.tail\n"
                                 "const t2 = two.size > 0 && shut(two) ? two.head : two.tail\n"
                                 "const t3 = six.size > 0 && open(six) ? six.left : six.right\n"})
    check("another called function or member name is another expression", lines == [], lines)

    lines = change({"types.ts": "export type A = { id: string, name: string }\nexport type C = { id: string, name: string }\n"
                                "type U =\n  | { id: string, size: number }\n  | { id: string, size: number }\n"
                                "interface I { a: { id: string, name: string }, b: { id: string, name: string } }\n"
                                "function f({ id, name }: { id: string, name: string }) {}\n"
                                "function g({ id, name }: { id: string, name: string }) {}\n"
                                "function h(row: { id: string, name: string }): { id: string, name: string } { return row }\n"
                                "let v: Array<{ id: string, size: number }>\nlet w: Map<string, { id: string, size: number }>\n"
                                "const x = y as { id: string, name: string }\nconst z = y satisfies { id: string, name: string }\n"
                                "class K { p: { id: string, name: string }\n  q?: { id: string, name: string } }\n"})
    check("braces in type position are not object literals", lines == [], lines)
    lines = change({"values.ts": "export default {\n  one: { id: row.id, name: row.name },\n}\n"
                                 "send(flag ? none : { id: row.id, name: row.name })\n"})
    check("an object value after a `:` is still a literal", len(lines) == 1, lines)

    lines = change({"noise-a.ts": "a({ status: 500, headers: corsHeaders })\nb({ select: { id: true, name: true } })\n"
                                  "c({ amount: 612_400, currency: \"EUR\" })\nd({ kind: \"term\", label: X })\ne({ opacity: 1, y: 0 })\n",
                    "noise-b.ts": "a({ status: 401, headers: corsHeaders })\nb({ select: { id: true, name: true } })\n"
                                  "c({ amount: 100_000, currency: \"EUR\" })\nd({ kind: \"term\", label: X })\ne({ opacity: 1, y: 0 })\n"})
    check("common small literals in two places are not flagged", lines == [], lines)
    lines = change({"nested.ts": "find({ where: { id }, select: { id: true, name: true } })\n",
                    "nested2.ts": "find({ where: { id }, select: { id: true, name: true } })\n"})
    check("a nested literal of plain values is a plain value", lines == [], lines)
    lines = change({"states.ts": "".join(f'r{i}({{ status: "error", message: r{i}.error }})\n' for i in range(3))})
    check("one file repeating a literal that is not all numbers is no table", lines == [], lines)
    lines = change({"calls.ts": "a({ num: big(row.n), den: big(row.d) })\nb({ num: big(row.n), den: big(row.d) })\n"})
    check("two computed entries are enough", len(lines) == 1, lines)

    lines = change({"db.d.ts": "export declare const D: f<1>\nsend({ id: row.id, name: row.name, at: row.at })\nsend({ id: row.id, name: row.name, at: row.at })\n",
                    "x.generated.ts": "put({ key: row.key, kind: row.kind, at: row.at })\nput({ key: row.key, kind: row.kind, at: row.at })\n",
                    "routeTree.gen.ts": "get({ path: row.path, root: row.root, at: row.at })\nget({ path: row.path, root: row.root, at: row.at })\n"})
    check("generated and declaration files are not scanned for repeats", lines == [], lines)

    lines = change({"anim.tsx": "export const A = () => <m.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} />\n"})
    check("two literals on one line are one place", lines == [], lines)
    lines = change({"anim2.tsx": "export const B = () => <m.div initial={{ a: p.a, b: p.b, c: p.c }} animate={{ a: q.a, b: q.b, c: q.c }} />\n"})
    check("a block never points at itself", lines == [], lines)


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
        repeat_cases(os.path.join(tmp, "shapes"), check)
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
