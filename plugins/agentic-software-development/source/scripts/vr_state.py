#!/usr/bin/env python3
"""Derive the state machines of a repository from its source: no model, no compiler.

Reads Rust product code and SQL migrations, writes `<out-dir>/<stem>.json`, a
change-graph (references/visual-review/graph.schema.json) of view `state`
(mermaid type `stateDiagram`): one group per machine, one node of kind `state`
per state, one edge of kind `transition` per distinct (from, to) pair. Python
standard library only. Deterministic: same input, byte-identical output.

Usage:
    vr_state.py build  --repo REPO [--name NAME] [--out-dir docs/architecture] [--stem state-machines]
                       [--only REGEX] [--name-regex RE] [--column-regex RE] [--json]
    vr_state.py check  (same options)   exit 1 when the committed file differs from a
                                        fresh derivation (a meta.commit from older builds is ignored)
    vr_state.py --selftest

--name NAME is the repository name in the title ("State machines of NAME") and meta.repo; default is the basename of the
`origin` remote URL (never the checkout folder name or HEAD; with neither the tool refuses, exit 2). check builds with the NAME it is given, so build --name X then check --name X reports no drift from any
folder (needed by a copy of this script in a consumer repo).

HONESTY RULE. States are facts. A transition is reported only together with the
evidence line that performs it. Whatever the tool did not read off a literal is
marked `resolution: inferred`. A missing arrow is better than a wrong one: when
in doubt the tool omits and says so in the summary.

CANDIDATE FILES. `git ls-files -co --exclude-standard` in a git work tree, else
a directory walk. Skipped: target/, .git/, node_modules/, vendor/, .discovery/.
Test code is not product code: files under `tests/`, `benches/`, `examples/`,
files named `tests.rs`, `*_test.rs`, `*_tests.rs`, and in a Rust file everything
from the first `#[cfg(test)]` line on. Rust sources are `*.rs`; migrations are
`*.sql` files under a directory named `migrations`, replayed in file-name order.

STATE SETS
 a. Rust enums whose name matches --name-regex (default `(Status|State|Phase|
    Stage|Lifecycle)$`). States = variants (unit or data-carrying, recorded in the
    evidence note). Stored spelling of a variant, first that applies:
      `Variant => "lit"` (a macro arm, e.g. define_text_enum!), a variant
      `#[serde(rename = ..)]` / `#[sqlx(rename = ..)]`, the enum's
      `rename_all = ".."` (lowercase, UPPERCASE, snake_case, SCREAMING_SNAKE_CASE,
      kebab-case, SCREAMING-KEBAB-CASE, camelCase, PascalCase), then a match in
      an `impl .. Enum` block mapping `Self::V`/`Enum::V` to a string literal
      (as_str, Display) or, only when that gave nothing, a string pattern to the
      variant (from_str). A variant with no derivable spelling keeps its name.
 b. SQL migrations, replayed in order: `check (col in ('a','b'))` and
    `check (col = any (array['a','b']))` (column or table level, `create table`
    or `alter table add [constraint n] check`), `create type t as enum (..)` for
    every column of that type; `alter table .. drop constraint/add constraint/
    drop column/rename column`, `alter type .. add value/rename value` win in
    order. Machine = `table.column`. A column default literal is the initial state.
    A SQL machine is emitted when its column name matches --column-regex (default
    `(^|_)(status|state|phase|stage|lifecycle)$`) or it has a derived transition
    or a Rust twin; other value sets (a `kind`, a `reason`) are only counted.
 c. Pairing (a) with (b): the spelled-out string sets are equal, or one contains
    the other (at least two states in common), and a unique candidate exists; or
    the enum's doc comment names `table.column` (a backticked pair) of an existing
    column, in which case any overlap pairs them. An ambiguous enum stays
    unpaired. A state present on one side only is a MISMATCH (summary, both
    evidence lines). A documented `table.column` without a check constraint makes
    the enum the machine of that column (so SQL on it can be linked).

TRANSITIONS
 a. SQL in Rust string literals (normal, raw, multi-line, `\\` continuation;
    adjacent literals joined by `+` or inside `concat!(`): `update T [alias] set
    .. col = 'to' ..` (also `on conflict .. do update set`) where T.col is a known
    machine. From-states come from the where clause: `col = 'x'`, `col in (..)`,
    `col <> 'x'`, `col not in (..)`, combined with `and` (intersection) and `or`
    (union); a branch with no condition on the column leaves it unconstrained.
    Result `static`, evidence = the line of the `update` inside the literal, label =
    the enclosing fn. When the where clause constrains nothing but a subquery or
    CTE of the same literal selects `from T where col = ..`, those states are the
    from-states with `inferred`. Otherwise the arrow starts at the pseudo node
    `any` (stereotype `any`) and is listed as UNGUARDED.
    Every status write also carries a `guard` (summary key `guards`, printed as "status
    writes by guard"): `in-statement` (state condition in the where clause), `cte` (the
    condition is in a subquery or CTE of the literal), `helper-conjunct` (the where clause has
    none, but a helper adds one, see below), `locked-read` (no condition, but an earlier read of
    the column under lock, see below) and `none`.
    `--guard-aware` lists as UNGUARDED only the writes with guard `none`; without it a
    locked-read write stays listed, tagged `[guard: locked-read]`. A helper-conjunct write has
    from-states, so it is no `any` arrow and never UNGUARDED.
    Helpers are followed by name within the crate (the dir above `src/`; a name defined twice is
    followed only when the file of the write defines it once), to depth 3 (a helper that calls a helper).
      helper-conjunct: a string literal that holds no `update/select/insert/delete` and states a
      condition on the column (`and status = 'running'`, also `status in (..)`), found in the fn of
      the write, in a `const`/`static` that fn names, or in a fn it calls (and the consts and fns
      those name). The condition gives the from-states, resolution `inferred`, evidence names the
      fragment's place. A fragment on another column is no guard.
      locked-read: an earlier SQL literal of the same fn, or of a helper the fn calls before the
      write (depth 3), runs `select .. col .. from T .. for update`. The tool does not check that
      the caller then tests the state: the lock is the guard. A helper called after the write is none.
    Builders: a fn whose literal is `update T set {x} where ..` is a template; a
    call `fn(\"col = 'to', ..\", ..)` in the same file instantiates it, unknown
    `{..}` placeholders blank, resolution `inferred` (a where fragment passed as a
    parameter is not resolved: such an arrow can show as UNGUARDED).
    `insert into T (cols) values (..)` or `insert .. select ..` with a literal for
    the column, and a column default, give the initial state (stereotype
    `initial`). A value that is a bound parameter (`$1`), a built `{..}` or a
    computed expression is no literal: `T.col` is listed as "set from a bound
    value at path:line (fn)", never an edge.
 b. Rust code: in a fn whose name contains next, transition, advance or apply, or
    whose signature mentions the enum, each `match` arm whose pattern holds exactly
    one `Enum::A` (or `Self::A` inside `impl Enum`; alternatives `A | B` give one
    from each; other tuple parts are ignored), has no `if` guard, and whose body is
    one value expression naming exactly one other variant `Enum::B` (`Enum::B`,
    `Enum::B(..)`, `Some(Enum::B)`, `Ok(..)`, `return Enum::B`, `self.f = Enum::B`)
    gives A -> B, resolution `inferred`. Self loops, wildcard arms and arms naming
    several variants are not reported. The enum is found by name (cross-file when
    the name is unique, else same file).
 c. Terminal: a state with no outgoing arrow in a machine that has at least one
    arrow leaving a real state (an `any` arrow alone does not count). Machines
    with states and no arrows are still emitted and listed "no transitions derived".

Exit codes: 0 ok, 1 drift (check), 2 usage or unreadable input.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

VERSION = "1.0.0"
SCHEMA_VERSION = "1.2.0"
SKIP_DIRS = {"target", ".git", "node_modules", "vendor", ".discovery"}
TEST_DIRS = {"tests", "benches", "examples"}
NAME_RE_DEFAULT = r"(Status|State|Phase|Stage|Lifecycle)$"
COL_RE_DEFAULT = r"(^|_)(status|state|phase|stage|lifecycle)$"
FN_HINT = ("next", "transition", "advance", "apply")
ANY = "*"


class UsageError(Exception):
    pass


def resolve_name(repo: Path, name: str | None) -> str:
    """The repository name the view prints: --name, else the basename of the `origin` remote URL.
    The checkout folder name and HEAD are never used, so a renamed copy of the tree gives the same bytes.
    With neither, refuse (give --name)."""
    if name:
        return name
    try:
        r = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"], capture_output=True, text=True)
        url = r.stdout.strip() if r.returncode == 0 else ""
    except OSError:
        url = ""
    base = re.split(r"[/:\\]", url.rstrip("/\\"))[-1] if url else ""
    if base.endswith(".git"):
        base = base[:-4]
    if not base:
        raise UsageError("no --name given and no git remote `origin` to take the repository name from; "
                 "the checkout folder name is not used, so pass --name NAME (the same NAME to `build` and `check`)")
    return base


# ------------------------------------------------------------------ files

def list_files(repo: Path) -> list:
    rels = None
    try:
        r = subprocess.run(["git", "-C", str(repo), "ls-files", "-co", "--exclude-standard"],
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and r.stdout.strip():
            rels = r.stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        pass
    if rels is None:
        rels = []
        for dp, dns, fns in os.walk(repo):
            dns[:] = [d for d in dns if d not in SKIP_DIRS]
            for f in fns:
                rels.append(os.path.relpath(os.path.join(dp, f), repo))
    out = []
    for rel in rels:
        rel = rel.replace(os.sep, "/")
        parts = rel.split("/")
        if any(p in SKIP_DIRS for p in parts[:-1]):
            continue
        base = parts[-1]
        if base.endswith(".rs"):
            if any(p in TEST_DIRS for p in parts[:-1]):
                continue
            if base == "tests.rs" or base.endswith("_test.rs") or base.endswith("_tests.rs"):
                continue
            out.append(rel)
        elif base.endswith(".sql") and "migrations" in parts[:-1]:
            out.append(rel)
    return sorted(set(out))


def read(repo: Path, rel: str) -> str:
    try:
        return (repo / rel).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise UsageError("cannot read %s: %s" % (rel, e))


# ------------------------------------------------------------------ rust scan

_RTOK = re.compile(r'//[^\n]*|/\*|(?<![A-Za-z0-9_])(?:b?r(#*)")|(?<![A-Za-z0-9_])b?"|\'')
_ESC = re.compile(r'\\(?:\r?\n[ \t\r\n]*|[nrt0\\\'"]|x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]+\})')


def _unescape(m):
    s = m.group(0)
    c = s[1]
    if c in "\r\n":
        return "\x01"
    if c == "n":
        return "\n"
    if c == "r":
        return "\r"
    if c == "t":
        return "\t"
    if c == "0":
        return "\0"
    if c == "x":
        return chr(int(s[2:], 16))
    if c == "u":
        return chr(int(s[3:-1].replace("_", ""), 16))
    return c


class RustFile:
    """Tolerant lexical view of one Rust file.

    code:  comments, string contents and char literals blanked (offsets kept).
    plain: only comments blanked.
    strings: list of dict(start, end, value, line); docs: line -> doc text.
    """

    def __init__(self, text: str):
        self.text = text
        self.nl = [0] + [m.end() for m in re.finditer("\n", text)]
        n = len(text)
        blanks = []          # (a, b) ranges blanked in `code`
        cblanks = []         # ranges blanked in `plain` (comments only)
        strings = []
        self.docs = {}
        pos = 0
        while pos < n:
            m = _RTOK.search(text, pos)
            if not m:
                break
            t = m.group(0)
            a = m.start()
            if t.startswith("//"):
                if t.startswith("///") or t.startswith("//!"):
                    self.docs[self.line(a)] = t[3:].strip()
                blanks.append((a, m.end()))
                cblanks.append((a, m.end()))
                pos = m.end()
            elif t == "/*":
                depth = 1
                j = m.end()
                while j < n and depth:
                    k1 = text.find("/*", j)
                    k2 = text.find("*/", j)
                    if k2 < 0:
                        j = n
                        break
                    if 0 <= k1 < k2:
                        depth += 1
                        j = k1 + 2
                    else:
                        depth -= 1
                        j = k2 + 2
                blanks.append((a, j))
                cblanks.append((a, j))
                pos = j
            elif t == "'":
                if text[a + 1:a + 2] == "\\":
                    j = text.find("'", a + 3)
                    if j < 0:
                        pos = a + 1
                        continue
                    blanks.append((a + 1, j))
                    pos = j + 1
                elif text[a + 2:a + 3] == "'" and text[a + 1:a + 2] != "'":
                    blanks.append((a + 1, a + 2))
                    pos = a + 3
                else:
                    pos = a + 1
            elif t.endswith('"') and "r" in t.split('"')[0]:        # raw string
                hashes = m.group(1) or ""
                close = '"' + hashes
                j = text.find(close, m.end())
                if j < 0:
                    pos = m.end()
                    continue
                strings.append({"start": a, "end": j + len(close), "value": text[m.end():j],
                                "line": self.line(a)})
                blanks.append((m.end(), j))
                pos = j + len(close)
            else:                                                   # normal string
                j = m.end()
                while True:
                    k = j
                    while k < n and text[k] not in '"\\':
                        k += 1
                    if k >= n:
                        break
                    if text[k] == "\\":
                        j = k + 2
                        continue
                    break
                if k >= n:
                    pos = m.end()
                    continue
                raw = text[m.end():k]
                strings.append({"start": a, "end": k + 1, "value": _ESC.sub(_unescape, raw),
                                "line": self.line(a)})
                blanks.append((m.end(), k))
                pos = k + 1
        self.code = self._blank(text, blanks)
        self.plain = self._blank(text, cblanks)
        cut = re.search(r"(?m)^[ \t]*#\[cfg\(test\)\]", self.code)
        self.cut = cut.start() if cut else n
        self.code = self.code[:self.cut]
        self.plain = self.plain[:self.cut]
        self.strings = [s for s in strings if s["start"] < self.cut]
        self.by_start = {s["start"]: s for s in self.strings}
        self._pairs()
        self._fns = None
        self._impls = None

    @staticmethod
    def _blank(text, ranges):
        out, last = [], 0
        for a, b in sorted(ranges):
            if a < last:
                continue
            out.append(text[last:a])
            out.append(re.sub(r"[^\n]", " ", text[a:b]))
            last = b
        out.append(text[last:])
        return "".join(out)

    def line(self, off: int) -> int:
        return bisect.bisect_right(self.nl, off)

    def _pairs(self):
        self.match = {}
        self.rmatch = {}
        stack = []
        for m in re.finditer(r"[(){}\[\]]", self.code):
            c = m.group(0)
            i = m.start()
            if c in "({[":
                stack.append((c, i))
            elif stack:
                oc, oi = stack[-1]
                if {"(": ")", "{": "}", "[": "]"}[oc] == c:
                    stack.pop()
                    self.match[oi] = i
                    self.rmatch[i] = oi

    def fns(self):
        if self._fns is None:
            out = []
            for m in re.finditer(r"\bfn\s+([A-Za-z_]\w*)", self.code):
                i = m.end()
                depth = 0
                while i < len(self.code):
                    c = self.code[i]
                    if c in "([":
                        depth += 1
                    elif c in ")]":
                        depth -= 1
                    elif depth <= 0 and c in "{;":
                        break
                    i += 1
                if i < len(self.code) and self.code[i] == "{" and i in self.match:
                    out.append({"name": m.group(1), "start": m.start(), "open": i,
                                "end": self.match[i], "sig": self.code[m.start():i]})
            self._fns = out
        return self._fns

    def fn_at(self, off: int):
        best = None
        for f in self.fns():
            if f["open"] <= off <= f["end"] and (best is None or f["open"] > best["open"]):
                best = f
        return best

    def label_at(self, off: int) -> str:
        f = self.fn_at(off)
        if f:
            return f["name"]
        head = self.code[max(0, off - 300):off]
        k = head.rfind(";")
        head = head[k + 1:] if k >= 0 else head
        m = list(re.finditer(r"\b(?:const|static)\s+([A-Za-z_]\w*)", head))
        return m[-1].group(1) if m else "-"

    def impls(self):
        """[(type name, open, end)] of every impl block."""
        if self._impls is None:
            out = []
            for m in re.finditer(r"\bimpl\b", self.code):
                i = m.end()
                while i < len(self.code) and self.code[i] not in "{;":
                    i += 1
                if i >= len(self.code) or self.code[i] != "{" or i not in self.match:
                    continue
                head = self.code[m.end():i]
                if re.search(r"\bfor\b", head):
                    head = re.split(r"\bfor\b", head, maxsplit=1)[1]
                else:
                    head = re.sub(r"^\s*<(?:[^<>]|<[^<>]*>)*>", "", head)
                tm = re.search(r"([A-Za-z_]\w*)\s*(?:<|where\b|$)", head.strip().lstrip("&").lstrip())
                path = re.match(r"\s*&?\s*(?:mut\s+)?((?:[A-Za-z_]\w*::)*[A-Za-z_]\w*)", head)
                name = path.group(1).split("::")[-1] if path else (tm.group(1) if tm else "")
                out.append((name, i, self.match[i]))
            self._impls = out
        return self._impls

    def impl_type_at(self, off: int):
        best = None
        for name, o, e in self.impls():
            if o <= off <= e and (best is None or o > best[1]):
                best = (name, o)
        return best[0] if best else None


# ------------------------------------------------------------------ rust enums

def _case(name: str, rule: str) -> str:
    words_snake = ""
    for i, ch in enumerate(name):
        if i > 0 and ch.isupper():
            words_snake += "_"
        words_snake += ch.lower()
    if rule == "lowercase":
        return name.lower()
    if rule == "UPPERCASE":
        return name.upper()
    if rule == "snake_case":
        return words_snake
    if rule == "SCREAMING_SNAKE_CASE":
        return words_snake.upper()
    if rule == "kebab-case":
        return words_snake.replace("_", "-")
    if rule == "SCREAMING-KEBAB-CASE":
        return words_snake.upper().replace("_", "-")
    if rule == "camelCase":
        return name[:1].lower() + name[1:]
    if rule == "PascalCase":
        return name
    return ""


def _attrs_before(rf: RustFile, off: int) -> list:
    """Attribute texts directly before offset `off` (walking back over `pub`)."""
    code = rf.code
    i = off
    out = []
    while True:
        j = i - 1
        while j >= 0 and code[j].isspace():
            j -= 1
        if j >= 0 and code[j] == "]" and j in rf.rmatch:
            o = rf.rmatch[j]
            k = o - 1
            while k >= 0 and code[k].isspace():
                k -= 1
            if k >= 0 and code[k] == "#":
                out.append(rf.plain[k:j + 1])
                i = k
                continue
        break
    return out


def _doc_before(rf: RustFile, line: int) -> str:
    docs = []
    ln = line - 1
    while ln >= 1:
        if ln in rf.docs:
            docs.append(rf.docs[ln])
        else:
            src = rf.text[rf.nl[ln - 1]:rf.nl[ln] if ln < len(rf.nl) else len(rf.text)].strip()
            if not (src.startswith("#[") or src.startswith("//") or src.startswith("#")):
                break
        ln -= 1
    return " ".join(reversed(docs))


def _rename_attr(attrs: list, key: str):
    for a in attrs:
        if not re.search(r"\b(?:serde|sqlx)\s*\(", a):
            continue
        m = re.search(r"\b%s\s*=\s*\"([^\"]*)\"" % key, a)
        if m:
            return m.group(1)
    return None


def scan_enums(rel: str, rf: RustFile, name_re) -> list:
    out = []
    for m in re.finditer(r"\benum\s+([A-Za-z_]\w*)", rf.code):
        name = m.group(1)
        if not name_re.search(name):
            continue
        i = m.end()
        while i < len(rf.code) and rf.code[i] not in "{;":
            i += 1
        if i >= len(rf.code) or rf.code[i] != "{" or i not in rf.match:
            continue
        start, end = i, rf.match[i]
        vis = re.search(r"pub(?:\s*\([^)]*\))?\s*$", rf.code[max(0, m.start() - 24):m.start()])
        attr_off = m.start() - (len(vis.group(0)) if vis else 0)
        attrs = _attrs_before(rf, attr_off)
        rename_all = _rename_attr(attrs, "rename_all")
        # variants
        items, a, depth = [], start + 1, 0
        for k in range(start + 1, end):
            c = rf.code[k]
            if c in "({[":
                depth += 1
            elif c in ")}]":
                depth -= 1
            elif c == "," and depth == 0:
                items.append((a, k))
                a = k + 1
        items.append((a, end))
        variants = []
        for a, b in items:
            k = a
            vattrs = []
            while True:
                while k < b and rf.code[k].isspace():
                    k += 1
                if k < b and rf.code[k] == "#" and rf.code.find("[", k, b) >= 0:
                    o = rf.code.find("[", k, b)
                    if o not in rf.match:
                        break
                    vattrs.append(rf.plain[k:rf.match[o] + 1])
                    k = rf.match[o] + 1
                else:
                    break
            nm = re.match(r"[A-Za-z_]\w*", rf.code[k:b])
            if not nm:
                continue
            vname = nm.group(0)
            rest = rf.code[k + nm.end():b].lstrip()
            kind = "unit"
            spelling = None
            if rest.startswith("("):
                kind = "tuple"
            elif rest.startswith("{"):
                kind = "struct"
            elif rest.startswith("=>"):
                lit = [s for s in rf.strings if k <= s["start"] < b]
                if lit:
                    spelling = lit[0]["value"]
            if spelling is None:
                spelling = _rename_attr(vattrs, "rename")
            if spelling is None and rename_all:
                s = _case(vname, rename_all)
                spelling = s or None
            variants.append({"name": vname, "data": kind != "unit", "kind": kind,
                             "spelling": spelling, "line": rf.line(k)})
        names = {v["name"] for v in variants}
        # impl blocks of this enum: as_str / Display / from_str
        for v in variants:
            if v["spelling"] is not None:
                continue
            for tname, o, e in rf.impls():
                if tname != name:
                    continue
                body = rf.plain[o:e]
                mm = re.search(r"(?:Self|%s)::%s\b(?:\s*\([^)]*\)|\s*\{[^}]*\})?\s*=>\s*"
                               r"(?:\w+(?:\.\w+)?\s*\(\s*(?:f\s*,\s*)?)?\"((?:[^\"\\]|\\.)*)\"" % (name, v["name"]), body)
                if mm:
                    v["spelling"] = _ESC.sub(_unescape, mm.group(1))
                    break
        for v in variants:
            if v["spelling"] is not None:
                continue
            for tname, o, e in rf.impls():
                if tname != name:
                    continue
                body = rf.plain[o:e]
                mm = re.search(r"\"((?:[^\"\\]|\\.)*)\"\s*=>\s*(?:Ok\s*\(\s*)?(?:Self|%s)::%s\b(?!\s*\|)" % (name, v["name"]), body)
                if mm:
                    v["spelling"] = mm.group(1)
                    break
        hint = None
        doc = _doc_before(rf, rf.line(m.start()))
        out.append({"name": name, "path": rel, "line": rf.line(m.start()), "variants": variants,
                    "doc": doc, "names": names, "open": start, "end": end})
    return out


# ------------------------------------------------------------------ sql helpers

def mask_quotes(s: str) -> str:
    """Blank the content of '..' strings and ".." identifiers (quotes kept)."""
    out, i, n = [], 0, len(s)
    last = 0
    while i < n:
        c = s[i]
        if c == "'":
            j = i + 1
            while j < n:
                if s[j] == "'":
                    if s[j + 1:j + 2] == "'":
                        j += 2
                        continue
                    break
                j += 1
            out.append(s[last:i + 1])
            out.append(re.sub(r"[^\n]", "_", s[i + 1:j]))
            last = j
            i = j + 1
        elif c == '"':
            j = s.find('"', i + 1)
            if j < 0:
                break
            out.append(s[last:i + 1])
            out.append(re.sub(r"[^\n]", "_", s[i + 1:j]))
            last = j
            i = j + 1
        else:
            i += 1
    out.append(s[last:])
    return "".join(out)


_SQLTOK = re.compile(r"'(?:[^']|'')*'|\"[^\"]*\"|\$(?:[A-Za-z_]\w*)?\$|--[^\n]*|/\*")


def sql_prepare(text: str):
    """(clean, mask): comments blanked, dollar-quoted bodies blanked in mask."""
    clean = list(text)
    pos, n = 0, len(text)
    dollar = []
    while pos < n:
        m = _SQLTOK.search(text, pos)
        if not m:
            break
        t = m.group(0)
        if t.startswith("--"):
            for k in range(m.start(), m.end()):
                clean[k] = " "
            pos = m.end()
        elif t == "/*":
            e = text.find("*/", m.end())
            e = n if e < 0 else e + 2
            for k in range(m.start(), e):
                if clean[k] != "\n":
                    clean[k] = " "
            pos = e
        elif t.startswith("$"):
            e = text.find(t, m.end())
            if e < 0:
                pos = m.end()
            else:
                dollar.append((m.end(), e))
                pos = e + len(t)
        else:
            pos = m.end()
    clean = "".join(clean)
    mask = list(mask_quotes(clean))
    for a, b in dollar:
        for k in range(a, b):
            if mask[k] != "\n":
                mask[k] = "_"
    return clean, "".join(mask)


def split_top(mask: str, a: int, b: int, delim: str = ",") -> list:
    out, depth, s = [], 0, a
    for i in range(a, b):
        c = mask[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == delim and depth == 0:
            out.append((s, i))
            s = i + 1
    out.append((s, b))
    return out


def split_word(mask: str, a: int, b: int, word: str) -> list:
    rx = re.compile(r"\b%s\b" % word, re.I)
    out, depth, s, i = [], 0, a, a
    while i < b:
        c = mask[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif depth == 0 and c in "aAoO" and (i == a or not (mask[i - 1].isalnum() or mask[i - 1] == "_")):
            m = rx.match(mask, i)
            if m and m.end() <= b:
                out.append((s, i))
                s = m.end()
                i = m.end()
                continue
        i += 1
    out.append((s, b))
    return out


def find_close(mask: str, i: int) -> int:
    depth = 0
    for k in range(i, len(mask)):
        c = mask[k]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
            if depth == 0:
                return k
    return len(mask)


def scan_to(mask: str, a: int, rx) -> tuple:
    """First depth-0 hit of regex `rx` from a; stops at depth<0 ')' or ';'.
    Returns (index, matched text or '')."""
    depth, i, n = 0, a, len(mask)
    while i < n:
        c = mask[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            if depth == 0:
                return i, ""
            depth -= 1
        elif c == ";" and depth == 0:
            return i, ""
        elif depth == 0 and (i == a or not (mask[i - 1].isalnum() or mask[i - 1] == "_")):
            m = rx.match(mask, i)
            if m:
                return i, m.group(0).lower()
        i += 1
    return n, ""


def norm_ident(s: str) -> str:
    s = s.strip().strip('"')
    return s.split(".")[-1].strip('"').lower()


_LIT = r"'(?:[^']|'')*'(?:\s*::\s*\w+)?"
_LIST_RE = re.compile(r"\(\s*(%s(?:\s*,\s*%s)*)\s*\)" % (_LIT, _LIT))
_ARRAY_RE = re.compile(r"=\s*any\s*\(\s*array\s*\[\s*(%s(?:\s*,\s*%s)*)\s*\]\s*(?:::\s*\w+(?:\[\])?\s*)?\)" % (_LIT, _LIT), re.I)


def lit_values(s: str) -> list:
    return [m.replace("''", "'") for m in re.findall(r"'((?:[^']|'')*)'", s)]


def check_sets(expr_clean: str, expr_mask: str) -> list:
    """[(col, [values], offset)] of `col in (..)` and `col = any(array[..])` in a check."""
    out = []
    for m in re.finditer(r"\b([A-Za-z_]\w*)(?:\s*::\s*\w+)?\s+in\s*(?=\()", expr_mask, re.I):
        pre = expr_mask[:m.start()].rstrip().lower()
        if pre.endswith("not"):
            continue
        lm = _LIST_RE.match(expr_clean, m.end())
        if lm:
            out.append((m.group(1).lower(), lit_values(lm.group(1)), m.start()))
    for m in re.finditer(r"\b([A-Za-z_]\w*)(?:\s*::\s*\w+)?\s*(?==\s*any)", expr_mask, re.I):
        am = _ARRAY_RE.match(expr_clean, expr_mask.find("=", m.start()))
        if am:
            out.append((m.group(1).lower(), lit_values(am.group(1)), m.start()))
    return out


# ------------------------------------------------------------------ migrations replay

class Replay:
    """Tables and enum types after replaying the migrations in order."""

    def __init__(self):
        self.tables = {}      # table -> {"cols": {col: {type, default, dev}}, "checks": {name: {...}}}
        self.types = {}       # type -> {"values": [..], "ev": (path, line)}
        self.seq = 0

    def _t(self, name):
        return self.tables.setdefault(name, {"cols": {}, "checks": {}})

    def add_check(self, table, name, col, values, ev):
        self.seq += 1
        t = self._t(table)
        t["checks"][name] = {"col": col, "values": list(values), "ev": ev, "seq": self.seq}

    def colinfo(self, table, name, typ, default, dev):
        self._t(table)["cols"][name] = {"type": typ, "default": default, "dev": dev}

    def machines(self) -> dict:
        out = {}
        for table, t in self.tables.items():
            cols = set(t["cols"])
            for chk in sorted(t["checks"].values(), key=lambda c: c["seq"]):
                col = chk["col"]
                if col in cols or not cols:
                    out[(table, col)] = {"states": chk["values"], "ev": chk["ev"], "source": "check"}
            for col, ci in t["cols"].items():
                ty = ci["type"]
                if ty in self.types:
                    tv = self.types[ty]
                    out[(table, col)] = {"states": tv["values"], "ev": tv["ev"], "source": "type " + ty}
        for (table, col), m in out.items():
            ci = self.tables[table]["cols"].get(col)
            m["default"] = ci["default"] if ci else None
            m["dev"] = ci["dev"] if ci else None
        return out


_COLDEF_STOP = re.compile(r"^(constraint|primary|unique|foreign|check|exclude|like)\b", re.I)


def _parse_check_into(rp: Replay, table, clean, mask, a, b, path, nl, auto, col_hint=None, cname=None):
    """All `check (..)` in span a..b of the statement; registers the value sets."""
    n = 0
    for m in re.finditer(r"\bcheck\s*\(", mask[a:b], re.I):
        o = a + m.end() - 1
        c = find_close(mask, o)
        sets = check_sets(clean[o:c + 1], mask[o:c + 1])
        pm = re.search(r"\bconstraint\s+([A-Za-z_]\w*)\s*$", mask[a:a + m.start()], re.I)
        name = (pm.group(1).lower() if pm else cname) or "%s_%d" % (auto, n)
        n += 1
        for col, vals, _off in sets:
            rp.add_check(table, name if len(sets) == 1 else "%s#%s" % (name, col), col, vals,
                         (path, bisect.bisect_right(nl, a + m.start())))


def _coldef(rp, table, clean, mask, a, b, path, nl):
    nm = re.match(r"\s*(\"[^\"]+\"|[A-Za-z_]\w*)\s*", mask[a:b])
    if not nm:
        return
    col = nm.group(1).strip('"').lower()
    rest = mask[a + nm.end():b]
    tm = re.match(r"([A-Za-z_][\w.]*)", rest)
    typ = tm.group(1).lower().split(".")[-1] if tm else ""
    dm = re.search(r"\bdefault\s+", rest, re.I)
    default, dev = None, None
    if dm:
        lm = re.match(r"'((?:[^']|'')*)'", clean[a + nm.end() + dm.end():b])
        if lm:
            default = lm.group(1).replace("''", "'")
            dev = (path, bisect.bisect_right(nl, a + nm.end() + dm.start()))
    rp.colinfo(table, col, typ, default, dev)
    _parse_check_into(rp, table, clean, mask, a + nm.end(), b, path, nl, "%s_%s_check" % (table, col), cname="%s_%s_check" % (table, col))


def replay_migrations(files: list) -> Replay:
    """files: [(rel path, text)] in replay order."""
    rp = Replay()
    for path, text in files:
        clean, mask = sql_prepare(text)
        nl = [0] + [m.end() for m in re.finditer("\n", text)]
        a = 0
        spans = []
        for i, ch in enumerate(mask):
            if ch == ";":
                spans.append((a, i))
                a = i + 1
        spans.append((a, len(mask)))
        for a, b in spans:
            st = mask[a:b]
            m = re.match(r"\s*create\s+(?:unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?(\"?[\w.]+\"?)\s*\(", st, re.I)
            if m:
                table = norm_ident(m.group(1))
                o = a + m.end() - 1
                c = find_close(mask, o)
                rp.tables.pop(table, None)
                rp._t(table)
                for k, (s, e) in enumerate(split_top(mask, o + 1, c)):
                    head = mask[s:e].strip()
                    if not head:
                        continue
                    if _COLDEF_STOP.match(head):
                        _parse_check_into(rp, table, clean, mask, s, e, path, nl, "%s_chk%d" % (table, k))
                    else:
                        _coldef(rp, table, clean, mask, s, e, path, nl)
                continue
            m = re.match(r"\s*create\s+type\s+(\"?[\w.]+\"?)\s+as\s+enum\s*\(", st, re.I)
            if m:
                o = a + m.end() - 1
                c = find_close(mask, o)
                rp.types[norm_ident(m.group(1))] = {"values": lit_values(clean[o:c]),
                                                    "ev": (path, bisect.bisect_right(nl, a + st.lower().find("create")))}
                continue
            m = re.match(r"\s*drop\s+table\s+(?:if\s+exists\s+)?([^;]*)", st, re.I)
            if m:
                for nm in m.group(1).split(","):
                    rp.tables.pop(norm_ident(nm.split()[0]) if nm.split() else "", None)
                continue
            m = re.match(r"\s*drop\s+type\s+(?:if\s+exists\s+)?(\"?[\w.]+\"?)", st, re.I)
            if m:
                rp.types.pop(norm_ident(m.group(1)), None)
                continue
            m = re.match(r"\s*alter\s+type\s+(\"?[\w.]+\"?)\s+(.*)$", st, re.I | re.S)
            if m:
                ty = norm_ident(m.group(1))
                tail_off = a + m.start(2)
                mm = re.match(r"add\s+value\s+(?:if\s+not\s+exists\s+)?", m.group(2), re.I)
                if mm and ty in rp.types:
                    vm = re.match(r"'((?:[^']|'')*)'", clean[tail_off + mm.end():b])
                    if vm:
                        v = vm.group(1).replace("''", "'")
                        vals = rp.types[ty]["values"]
                        rest = m.group(2)[mm.end():]
                        pos = re.search(r"\b(before|after)\s+'((?:[^']|'')*)'", clean[tail_off + mm.end():b], re.I)
                        if v not in vals:
                            if pos and pos.group(2) in vals:
                                idx = vals.index(pos.group(2)) + (1 if pos.group(1).lower() == "after" else 0)
                                vals.insert(idx, v)
                            else:
                                vals.append(v)
                        rp.types[ty]["ev"] = (path, bisect.bisect_right(nl, a + st.lower().find("alter")))
                mm = re.match(r"rename\s+value\s+'((?:[^']|'')*)'\s+to\s+'((?:[^']|'')*)'", clean[tail_off:b], re.I)
                if mm and ty in rp.types:
                    vals = rp.types[ty]["values"]
                    if mm.group(1) in vals:
                        vals[vals.index(mm.group(1))] = mm.group(2)
                continue
            m = re.match(r"\s*alter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?(\"?[\w.]+\"?)\s*", st, re.I)
            if m:
                table = norm_ident(m.group(1))
                if table not in rp.tables:
                    rp._t(table)
                for s, e in split_top(mask, a + m.end(), b):
                    act = mask[s:e].strip()
                    al = act.lower()
                    off = s + (len(mask[s:e]) - len(mask[s:e].lstrip()))
                    if re.match(r"add\s+constraint\b", al):
                        cm = re.match(r"add\s+constraint\s+([A-Za-z_]\w*)\s+check", act, re.I)
                        if cm:
                            _parse_check_into(rp, table, clean, mask, off, e, path, nl, "%s_chk" % table, cname=cm.group(1).lower())
                    elif re.match(r"add\s+(?:column\s+)?(?:if\s+not\s+exists\s+)?(?!constraint\b|primary\b|unique\b|foreign\b|check\b|exclude\b)", al):
                        am = re.match(r"add\s+(?:column\s+)?(?:if\s+not\s+exists\s+)?", act, re.I)
                        _coldef(rp, table, clean, mask, off + am.end(), e, path, nl)
                    elif re.match(r"add\s+check\b", al):
                        _parse_check_into(rp, table, clean, mask, off, e, path, nl, "%s_chk" % table)
                    elif re.match(r"drop\s+constraint\b", al):
                        dm = re.match(r"drop\s+constraint\s+(?:if\s+exists\s+)?(\"?[\w]+\"?)", act, re.I)
                        if dm:
                            nm = dm.group(1).strip('"').lower()
                            for k in [k for k in rp.tables[table]["checks"] if k == nm or k.startswith(nm + "#")]:
                                del rp.tables[table]["checks"][k]
                    elif re.match(r"drop\s+column\b", al):
                        dm = re.match(r"drop\s+column\s+(?:if\s+exists\s+)?(\"?\w+\"?)", act, re.I)
                        if dm:
                            c = dm.group(1).strip('"').lower()
                            rp.tables[table]["cols"].pop(c, None)
                            for k in [k for k, v in rp.tables[table]["checks"].items() if v["col"] == c]:
                                del rp.tables[table]["checks"][k]
                    elif re.match(r"rename\s+(?:column\s+)?\w+\s+to\s+\w+", al) and not re.match(r"rename\s+(constraint|to)\b", al):
                        rm = re.match(r"rename\s+(?:column\s+)?(\w+)\s+to\s+(\w+)", al)
                        o, n_ = rm.group(1), rm.group(2)
                        t = rp.tables[table]
                        if o in t["cols"]:
                            t["cols"][n_] = t["cols"].pop(o)
                        for v in t["checks"].values():
                            if v["col"] == o:
                                v["col"] = n_
                    elif re.match(r"rename\s+constraint\b", al):
                        rm = re.match(r"rename\s+constraint\s+(\w+)\s+to\s+(\w+)", al)
                        if rm and rm.group(1) in rp.tables[table]["checks"]:
                            rp.tables[table]["checks"][rm.group(2)] = rp.tables[table]["checks"].pop(rm.group(1))
                    elif re.match(r"rename\s+to\b", al):
                        rm = re.match(r"rename\s+to\s+(\w+)", al)
                        if rm:
                            rp.tables[rm.group(1)] = rp.tables.pop(table)
                            table = rm.group(1)
                    elif re.match(r"alter\s+(?:column\s+)?\w+\s+set\s+default\b", al):
                        dm = re.match(r"alter\s+(?:column\s+)?(\w+)\s+set\s+default\s+", act, re.I)
                        col = dm.group(1).lower()
                        lm = re.match(r"'((?:[^']|'')*)'", clean[off + dm.end():e])
                        if col in rp.tables[table]["cols"]:
                            rp.tables[table]["cols"][col]["default"] = lm.group(1).replace("''", "'") if lm else None
                            rp.tables[table]["cols"][col]["dev"] = (path, bisect.bisect_right(nl, off)) if lm else None
                    elif re.match(r"alter\s+(?:column\s+)?\w+\s+drop\s+default\b", al):
                        col = re.match(r"alter\s+(?:column\s+)?(\w+)", al).group(1)
                        if col in rp.tables[table]["cols"]:
                            rp.tables[table]["cols"][col]["default"] = None
                    elif re.match(r"alter\s+(?:column\s+)?\w+\s+(?:set\s+data\s+)?type\s+", al):
                        tm = re.match(r"alter\s+(?:column\s+)?(\w+)\s+(?:set\s+data\s+)?type\s+([\w.]+)", al)
                        if tm and tm.group(1) in rp.tables[table]["cols"]:
                            rp.tables[table]["cols"][tm.group(1)]["type"] = tm.group(2).split(".")[-1]
    return rp


# ------------------------------------------------------------------ sql in rust literals

def _normalize(parts: list):
    """parts: [(value, start_line)] -> (text, lines) with whitespace collapsed; each
    output char knows its source line."""
    out, lines = [], []
    for value, line0 in parts:
        ln = line0
        prev_space = bool(out) and out[-1] == " "
        for ch in value:
            if ch == "\x01":
                ln += 1
                continue
            if ch == "\n":
                ln += 1
            if ch.isspace():
                if prev_space or not out:
                    continue
                out.append(" ")
                lines.append(ln)
                prev_space = True
            else:
                out.append(ch)
                lines.append(ln)
                prev_space = False
    return "".join(out), lines


def literal_groups(rf: RustFile) -> list:
    """Joined literals: [{"parts": [(value, line)], "start": offset, "line": int}]."""
    groups = []
    ss = rf.strings
    i = 0
    while i < len(ss):
        s = ss[i]
        g = {"parts": [(s["value"], s["line"])], "start": s["start"], "line": s["line"]}
        pre = rf.code[max(0, s["start"] - 12):s["start"]]
        in_concat = bool(re.search(r"concat!\s*\(\s*$", pre))
        j = i
        while j + 1 < len(ss):
            gap = rf.code[ss[j]["end"]:ss[j + 1]["start"]]
            if re.fullmatch(r"\s*\+?\s*", gap) or (in_concat and re.fullmatch(r"\s*,\s*", gap)):
                j += 1
                g["parts"].append((ss[j]["value"], ss[j]["line"]))
            else:
                break
        groups.append(g)
        i = j + 1
    return groups


UPDATE_RE = re.compile(
    r"\bupdate\s+(?:only\s+)?(\"?[A-Za-z_][\w.]*\"?)(?:\s+(?:as\s+)?(?!set\b|from\b|where\b)([A-Za-z_]\w*))?\s+set\s", re.I)
CONFLICT_RE = re.compile(r"\bon\s+conflict\b", re.I)
UPSERT_RE = re.compile(r"\bdo\s+update\s+set\s", re.I)
INSERT_RE = re.compile(r"\binsert\s+into\s+(\"?[A-Za-z_][\w.]*\"?)\s*\(", re.I)
SET_STOP = re.compile(r"(where|returning|from)\b", re.I)
WHERE_STOP = re.compile(r"(returning|order\s+by|limit|group\s+by|for\s+update|for\s+share|union|on\s+conflict)\b", re.I)
TEMPLATE_RE = re.compile(r"\bupdate\s+(\"?[A-Za-z_]\w*\"?)\s+set\s+\{(\w*)\}\s+where\s", re.I)


def _strip_parens(mask, a, b):
    while True:
        while a < b and mask[a].isspace():
            a += 1
        while b > a and mask[b - 1].isspace():
            b -= 1
        if b - a >= 2 and mask[a] == "(" and find_close(mask, a) == b - 1:
            a, b = a + 1, b - 1
            continue
        return a, b


def eval_cond(clean, mask, a, b, col, quals, states):
    """Set of states the condition leaves for `col`, or None when it does not constrain it."""
    a, b = _strip_parens(mask, a, b)
    if a >= b:
        return None
    parts = split_word(mask, a, b, "or")
    if len(parts) > 1:
        sets = [eval_cond(clean, mask, s, e, col, quals, states) for s, e in parts]
        if any(x is None for x in sets):
            return None
        return frozenset().union(*sets)
    parts = split_word(mask, a, b, "and")
    if len(parts) > 1:
        sets = [eval_cond(clean, mask, s, e, col, quals, states) for s, e in parts]
        sets = [x for x in sets if x is not None]
        if not sets:
            return None
        r = sets[0]
        for x in sets[1:]:
            r = r & x
        return r
    m = re.fullmatch(r"(?:(\w+)\.)?%s\s*(=|<>|!=)\s*'((?:[^']|'')*)'(?:\s*::\s*\w+)?" % re.escape(col), clean[a:b].strip(), re.I)
    if m and (m.group(1) is None or m.group(1).lower() in quals):
        v = m.group(3).replace("''", "'")
        return frozenset([v]) if m.group(2) == "=" else frozenset(states) - {v}
    m = re.fullmatch(r"(?:(\w+)\.)?%s\s+(not\s+)?in\s*(\(.*\))" % re.escape(col), clean[a:b].strip(), re.I | re.S)
    if m and (m.group(1) is None or m.group(1).lower() in quals):
        lm = _LIST_RE.fullmatch(m.group(3))
        if lm:
            vals = frozenset(lit_values(lm.group(1)))
            return frozenset(states) - vals if m.group(2) else vals
    return None


def classify_value(v: str):
    v = v.strip()
    m = re.fullmatch(r"'((?:[^']|'')*)'(?:\s*::\s*\w+)?", v)
    if m:
        return "literal", m.group(1).replace("''", "'")
    if re.fullmatch(r"\$\d+(?:\s*::\s*\w+)?", v):
        return "bound", "a bound parameter"
    if "{" in v:
        return "bound", "a built string"
    if re.fullmatch(r"excluded\.\w+", v, re.I):
        return "bound", "the inserted value"
    if re.fullmatch(r"default", v, re.I):
        return "skip", ""
    return "bound", "a computed expression"


def analyze_sql(text: str, machines: dict, only_tables=None) -> list:
    """Findings of one normalized SQL text. `machines`: {(table, col): states list}.
    Each finding: dict(kind=transition|initial|bound, table, col, ...); `off` = offset
    in `text` (for the evidence line)."""
    clean = text
    mask = mask_quotes(clean)
    found = []
    tcols = defaultdict(list)
    for (t, c) in machines:
        tcols[t].append(c)

    def handle_set(table, quals, set_a, set_b, where_a, where_b, off, upsert):
        for s, e in split_top(mask, set_a, set_b):
            am = re.match(r"\s*(?:(\w+)\.)?(\w+)\s*=\s*", mask[s:e])
            if not am:
                continue
            col = am.group(2).lower()
            if (table, col) not in machines:
                continue
            kind, val = classify_value(clean[s + am.end():e])
            if kind == "skip":
                continue
            if kind == "bound":
                found.append({"kind": "bound", "table": table, "col": col, "what": val, "off": s})
                continue
            states = machines[(table, col)]
            frm, how = None, "static"
            if where_a is not None and not upsert:
                frm = eval_cond(clean, mask, where_a, where_b, col, quals, states)
            if upsert and where_a is not None:
                frm = eval_cond(clean, mask, where_a, where_b, col, quals, states)
            if frm is None:
                ind = set()
                for fm in re.finditer(r"\bfrom\s+(\"?[\w.]+\"?)(?:\s+(?:as\s+)?(?!where\b|join\b|inner\b|left\b|where\b|order\b|limit\b|for\b|on\b)(\w+))?\s+where\s", mask, re.I):
                    if norm_ident(fm.group(1)) != table:
                        continue
                    q2 = {table, (fm.group(2) or "").lower()}
                    ws = fm.end()
                    we, _ = scan_to(mask, ws, WHERE_STOP)
                    r = eval_cond(clean, mask, ws, we, col, q2, states)
                    if r is not None:
                        ind |= r
                if ind:
                    frm, how = frozenset(ind), "inferred"
            found.append({"kind": "transition", "table": table, "col": col, "to": val,
                          "from": frm, "how": how, "off": s, "upsert": upsert})

    for m in UPDATE_RE.finditer(mask):
        table = norm_ident(m.group(1))
        quals = {table}
        if m.group(2):
            quals.add(m.group(2).lower())
        sa = m.end()
        se, w = scan_to(mask, sa, SET_STOP)
        wa = wb = None
        if w == "from":
            fe, w2 = scan_to(mask, se + 4, re.compile(r"(where|returning)\b", re.I))
            if w2 == "where":
                wa = fe + 5
        elif w == "where":
            wa = se + 5
        if wa is not None:
            wb, _ = scan_to(mask, wa, WHERE_STOP)
        handle_set(table, quals, sa, se, wa, wb, m.start(), False)
    for m in INSERT_RE.finditer(mask):
        table = norm_ident(m.group(1))
        oc = m.end() - 1
        cc = find_close(mask, oc)
        cols = [mask[s:e].strip().strip('"').lower() for s, e in split_top(mask, oc + 1, cc)]
        rest = re.match(r"\s*(values\s*\(|select\b)", mask[cc + 1:], re.I)
        items = []
        if rest and rest.group(1).lower().startswith("values"):
            vo = cc + 1 + rest.end() - 1
            vc = find_close(mask, vo)
            items = split_top(mask, vo + 1, vc)
            after = vc + 1
        elif rest:
            sa = cc + 1 + rest.end()
            se, _ = scan_to(mask, sa, re.compile(r"(from|where|on\s+conflict|returning)\b", re.I))
            items = split_top(mask, sa, se)
            after = se
        else:
            after = cc + 1
        if len(items) == len(cols):
            for col, (s, e) in zip(cols, items):
                if (table, col) not in machines:
                    continue
                kind, val = classify_value(clean[s:e])
                if kind == "literal":
                    found.append({"kind": "initial", "table": table, "col": col, "to": val, "off": s})
                elif kind == "bound":
                    found.append({"kind": "bound", "table": table, "col": col, "what": val, "off": s})
        cm = CONFLICT_RE.search(mask, after)
        if cm:
            um = UPSERT_RE.search(mask, cm.end())
            if um:
                sa = um.end()
                se, w = scan_to(mask, sa, re.compile(r"(where|returning)\b", re.I))
                wa = wb = None
                if w == "where":
                    wa = se + 5
                    wb, _ = scan_to(mask, wa, WHERE_STOP)
                handle_set(table, {table, "excluded"}, sa, se, wa, wb, um.start(), True)
    return found


# ------------------------------------------------------------------ rust match arms

def match_arms(rf: RustFile, enum, all_variants: set, fnrec, impl_self: bool):
    """[(from, to, line, fn)] arms of fnrec that follow the module rules."""
    out = []
    name = enum["name"]
    code = rf.code
    rx_var = re.compile(r"\b(%s%s)::([A-Za-z_]\w*)" % (re.escape(name), "|Self" if impl_self else ""))
    for mm in re.finditer(r"\bmatch\b", code[fnrec["open"]:fnrec["end"]]):
        ms = fnrec["open"] + mm.start()
        i = ms + 5
        depth = 0
        while i < fnrec["end"]:
            c = code[i]
            if c in "([":
                depth += 1
            elif c in ")]":
                depth -= 1
            elif c == "{" and depth == 0:
                break
            i += 1
        if i >= fnrec["end"] or i not in rf.match:
            continue
        bo, be = i, rf.match[i]
        k = bo + 1
        while k < be:
            # pattern up to `=>` at depth 0
            depth, p = 0, k
            while p < be:
                c = code[p]
                if c in "({[":
                    depth += 1
                elif c in ")}]":
                    depth -= 1
                elif depth == 0 and code.startswith("=>", p):
                    break
                p += 1
            if p >= be:
                break
            pat = code[k:p]
            b0 = p + 2
            while b0 < be and code[b0].isspace():
                b0 += 1
            if b0 < be and code[b0] == "{" and b0 in rf.match:
                b1 = rf.match[b0] + 1
                q = b1
                while q < be and code[q].isspace():
                    q += 1
                if q < be and code[q] == ",":
                    q += 1
                nxt = q
            else:
                depth, q = 0, b0
                while q < be:
                    c = code[q]
                    if c in "({[":
                        depth += 1
                    elif c in ")}]":
                        depth -= 1
                    elif c == "," and depth == 0:
                        break
                    q += 1
                b1 = q
                nxt = q + 1
            body = code[b0:b1]
            guard = re.search(r"\bif\b", pat)
            alts = split_top(pat, 0, len(pat), "|")
            froms = []
            ok = not guard
            for s, e in alts:
                vs = [(m.group(1), m.group(2)) for m in rx_var.finditer(pat[s:e])]
                if len(vs) != 1 or vs[0][1] not in all_variants:
                    ok = False
                    break
                froms.append(vs[0][1])
            tos = {m.group(2) for m in rx_var.finditer(body)}
            if ok and len(tos) == 1:
                to = next(iter(tos))
                shape = re.match(r"\s*\{?\s*(?:return\s+)?(?:(?:Some|Ok)\s*\(\s*)*(?:\*?self(?:\.\w+)*\s*=\s*)?(?:%s%s)::%s\b" %
                                 (re.escape(name), "|Self" if impl_self else "", re.escape(to)), body)
                if shape and to in all_variants:
                    for f in froms:
                        if f != to:
                            out.append((f, to, rf.line(k + len(pat) - len(pat.lstrip())), fnrec["name"]))
            k = nxt
    return out


# ------------------------------------------------------------------ model

class Machine:
    def __init__(self, key, label, kind):
        self.key, self.label, self.kind = key, label, kind
        self.table = self.col = None
        self.states = {}                  # name -> {"ev": [(path, line, note)]}
        self.initial = defaultdict(list)  # state -> [(path,line,note)]
        self.trans = {}                   # (from, to) -> {"ev": [...], "res": set, "labels": set}
        self.sql_ev = None
        self.enum = None
        self.notes = []

    def add_state(self, name, ev):
        s = self.states.setdefault(name, {"ev": []})
        if ev and ev not in s["ev"]:
            s["ev"].append(ev)

    def add_trans(self, frm, to, res, ev, label):
        t = self.trans.setdefault((frm, to), {"ev": [], "res": set(), "labels": set()})
        t["res"].add(res)
        if ev not in t["ev"]:
            t["ev"].append(ev)
        if label and label != "-":
            t["labels"].add(label)


def _rel_ok(s: set, m: set) -> bool:
    inter = s & m
    if s == m:
        return True
    return (s <= m or m <= s) and len(inter) >= 2


def _is_locked_select(txt: str, table: str, col: str) -> bool:
    return bool(re.search(r"\bselect\b", txt, re.I) and re.search(r"\bfor\s+update\b", txt, re.I)
                and re.search(r"\bfrom\s+(?:\w+\.)?%s\b" % re.escape(table), txt, re.I)
                and re.search(r"\b%s\b" % re.escape(col), txt, re.I))


def _locked_read(rf, groups, start: int, table: str, col: str) -> bool:
    """True when an earlier SQL literal of the same fn reads `table.col` under lock: `select .. col .. from table .. for update`."""
    fn = rf.fn_at(start)
    if fn is None:
        return False
    for g in groups:
        if not (fn["open"] <= g["start"] < start) or rf.fn_at(g["start"]) is not fn:
            continue
        if _is_locked_select(_normalize(g["parts"])[0], table, col):
            return True
    return False


HELPER_DEPTH = 3
_STMT_RE = re.compile(r"\b(update|select|insert|delete)\b", re.I)
_CALL_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_]\w*)\s*(?:::\s*<[^>]*>\s*)?\(")
_ID_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_]\w*)(?![A-Za-z0-9_])")


def _crate_key(rel: str) -> str:
    i = rel.find("/src/")
    if i >= 0:
        return rel[:i]
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


class HelperIndex:
    """Name-based view of the fns and `&str` consts of each crate, to follow a guard added by a helper."""

    def __init__(self, rust: dict):
        self.rust = rust
        self.fns = defaultdict(list)        # (crate, name) -> [(rel, rf, fn)]
        self.crate_fns = defaultdict(list)  # crate -> [(rel, rf, fn)]
        self.consts = defaultdict(list)     # (crate, name) -> [(rel, line, text)]
        self._groups = {}
        for rel, rf in sorted(rust.items()):
            c = _crate_key(rel)
            for fn in rf.fns():
                self.fns[(c, fn["name"])].append((rel, rf, fn))
                self.crate_fns[c].append((rel, rf, fn))
            for g in self.groups(rel):
                if rf.fn_at(g["start"]) is None:
                    name = rf.label_at(g["start"])
                    if name != "-":
                        self.consts[(c, name)].append((rel, g["line"], _normalize(g["parts"])[0]))

    def groups(self, rel):
        if rel not in self._groups:
            self._groups[rel] = literal_groups(self.rust[rel])
        return self._groups[rel]

    def resolve(self, rel: str, name: str):
        """The one fn `name` of the crate of `rel` (the one in `rel` itself when several), else None."""
        c = _crate_key(rel)
        cands = self.fns.get((c, name), [])
        if len(cands) > 1:
            cands = [x for x in cands if x[0] == rel]
        return cands[0] if len(cands) == 1 else None

    def fn_groups(self, rel, rf, fn):
        return [g for g in self.groups(rel) if fn["open"] <= g["start"] <= fn["end"] and rf.fn_at(g["start"]) is fn]

    def callees(self, rel, rf, fn, a=None, b=None):
        """Fns called by name in the body of `fn` between offsets a and b."""
        a = fn["open"] if a is None else a
        b = fn["end"] if b is None else b
        out = []
        for m in _CALL_RE.finditer(rf.code, a, b):
            r = self.resolve(rel, m.group(1))
            if r is not None and r[2] is not fn and r not in out:
                out.append(r)
        return out

    def locked_read_via_helper(self, rel, rf, start, table, col) -> str | None:
        """Name of a helper fn, called before `start` in the same fn (depth <= HELPER_DEPTH), that reads `table.col` under lock."""
        fn = rf.fn_at(start)
        if fn is None:
            return None
        seen = {id(fn)}

        def walk(r, depth):
            crel, crf, cfn = r
            if id(cfn) in seen:
                return None
            seen.add(id(cfn))
            for g in self.fn_groups(crel, crf, cfn):
                if _is_locked_select(_normalize(g["parts"])[0], table, col):
                    return cfn["name"]
            if depth < HELPER_DEPTH:
                for r2 in self.callees(crel, crf, cfn):
                    hit = walk(r2, depth + 1)
                    if hit:
                        return hit
            return None
        for r in self.callees(rel, rf, fn, fn["open"], start):
            hit = walk(r, 1)
            if hit:
                return hit
        return None

    def conjuncts(self, rel, rf, start, table, col, states, quals):
        """(states, note) of a state condition added to the statement at `start` by a helper: a fragment literal
        (`and status = 'x'`) in the fn, or in a const or fn it names (depth <= HELPER_DEPTH). None when there is none."""
        c = _crate_key(rel)
        fn = rf.fn_at(start)
        if fn is not None:
            ctx = [(rel, rf, fn)]
        else:
            name = rf.label_at(start)
            ctx = [(r, f, x) for (r, f, x) in self.crate_fns[c]
                   if name != "-" and re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(name), f.code[x["open"]:x["end"]])]
        found = []
        seen = set()

        def frag(txt, where, depth_note):
            if _STMT_RE.search(txt):
                return
            t = re.sub(r"^\s*(and|or|where)\s+", "", txt, flags=re.I)
            t = re.sub(r"(?<![A-Za-z0-9_])\w+\.(?=%s\b)" % re.escape(col), "", t, flags=re.I)
            r = eval_cond(t, mask_quotes(t), 0, len(t), col, quals | {""}, states)
            if r:
                found.append((frozenset(r), "%s at %s" % (depth_note, where)))

        def walk(r, depth, direct):
            crel, crf, cfn = r
            if id(cfn) in seen:
                return
            seen.add(id(cfn))
            for g in self.fn_groups(crel, crf, cfn):
                if direct and g["start"] == start:
                    continue
                frag(_normalize(g["parts"])[0], "%s:%d" % (crel, g["line"]), "helper fn %s" % cfn["name"] if not direct else "same-fn fragment")
            body = crf.code[cfn["open"]:cfn["end"]]
            for m in _ID_RE.finditer(body):
                for crel2, cline, ctxt in self.consts.get((_crate_key(crel), m.group(1)), []):
                    frag(ctxt, "%s:%d" % (crel2, cline), "const %s" % m.group(1))
            if depth < HELPER_DEPTH:
                for r2 in self.callees(crel, crf, cfn):
                    walk(r2, depth + 1, False)
        for r in ctx:
            walk(r, 0, r[2] is fn)
        if not found:
            return None
        st = found[0][0]
        for s2, _ in found[1:]:
            st = st & s2
        if not st:
            return None
        return st, "; ".join(sorted({n for _, n in found}))


def derive(repo: Path, name_re: str = NAME_RE_DEFAULT, col_re: str = COL_RE_DEFAULT, guard_aware: bool = False) -> dict:
    """The whole derivation: dict with machines and findings (pre-output)."""
    try:
        nrx, crx = re.compile(name_re), re.compile(col_re)
    except re.error as e:
        raise UsageError("bad regex: %s" % e)
    files = list_files(repo)
    rs_files = [f for f in files if f.endswith(".rs")]
    sql_files = sorted([f for f in files if f.endswith(".sql")], key=lambda p: (p.rsplit("/", 1)[-1], p))
    rp = replay_migrations([(f, read(repo, f)) for f in sql_files])
    sqlm = rp.machines()
    rust = {}
    enums = []
    for rel in rs_files:
        rust[rel] = RustFile(read(repo, rel))
        for e in scan_enums(rel, rust[rel], nrx):
            enums.append(e)
    enums.sort(key=lambda e: (e["name"], e["path"], e["line"]))

    # ---- machines from SQL
    machines = {}                       # key -> Machine
    by_tc = {}                          # (table, col) -> Machine
    not_emitted = []
    for (table, col), info in sorted(sqlm.items()):
        m = Machine("%s.%s" % (table, col), "%s.%s" % (table, col), "sql")
        m.table, m.col = table, col
        m.sql_ev = info["ev"]
        for st in info["states"]:
            m.add_state(st, (info["ev"][0], info["ev"][1], "sql %s of %s.%s" % (info["source"], table, col)))
        if info.get("default") is not None and info["dev"]:
            m.initial[info["default"]].append((info["dev"][0], info["dev"][1], "column default"))
        machines[m.key] = m
        by_tc[(table, col)] = m
    # ---- Rust enums, pairing
    dup = defaultdict(int)
    for e in enums:
        dup[e["name"]] += 1
    claims = defaultdict(list)
    plan = {}
    for e in enums:
        spell = {v["name"]: v["spelling"] for v in e["variants"] if v["spelling"] is not None}
        e["spell"] = spell
        S = set(spell.values())
        hint = None
        for hm in re.finditer(r"`([a-z_][a-z0-9_]*)\.([a-z_][a-z0-9_]*)`", e["doc"]):
            if (hm.group(1), hm.group(2)) in sqlm or (hm.group(1) in rp.tables and hm.group(2) in rp.tables[hm.group(1)]["cols"]):
                hint = (hm.group(1), hm.group(2))
                break
        target = None
        if hint and hint in by_tc and (S & set(by_tc[hint].states)):
            target = hint
        elif hint and hint not in by_tc and S:
            target = ("new", hint)
        elif S:
            cands = [tc for tc, m in by_tc.items() if _rel_ok(S, set(m.states))]
            eq = [tc for tc in cands if S == set(by_tc[tc].states)]
            pick = eq if eq else cands
            if len(pick) == 1:
                target = pick[0]
            elif len(pick) > 1:
                e["ambiguous"] = sorted("%s.%s" % tc for tc in pick)
        plan[id(e)] = target
        if target:
            claims[target].append(e)
    enum_machine = {}                   # id(enum) -> Machine
    mismatches, unpaired_ambiguous = [], []
    for e in enums:
        target = plan[id(e)]
        if target and len(claims[target]) > 1 and not (e["doc"] and target in claims and _hint_in(e, target)):
            unpaired_ambiguous.append((e, "several enums claim %s.%s" % target if target[0] != "new" else "several enums claim the column"))
            target = None
        label_dup = dup[e["name"]] > 1
        elabel = e["name"] if not label_dup else "%s (%s)" % (e["name"], Path(e["path"]).stem)
        loc = (e["path"], e["line"])
        if target and target[0] != "new":
            m = by_tc[target]
            m.kind = "paired"
            m.enum = e
            m.notes.append("rust enum %s at %s:%d" % (e["name"], loc[0], loc[1]))
            rs_states = set(e["spell"].values())
            for v in e["variants"]:
                sp = v["spelling"] if v["spelling"] is not None else v["name"]
                m.add_state(sp, (e["path"], v["line"], "enum variant %s::%s (%s)" % (e["name"], v["name"], "carries data" if v["data"] else "unit")))
            only_sql = sorted(set(m.states) - rs_states - {v["name"] for v in e["variants"] if v["spelling"] is None})
            only_rs = sorted(rs_states - {s for s, i in m.states.items() if any("sql" in ev[2] for ev in i["ev"])})
            if only_sql or only_rs:
                mismatches.append({"machine": m.label, "only_sql": only_sql, "only_rust": only_rs,
                                   "sql_ev": "%s:%d" % m.sql_ev, "rust_ev": "%s:%d" % loc})
            enum_machine[id(e)] = m
        else:
            if target and target[0] == "new":
                t, c = target[1]
                m = Machine("%s.%s" % (t, c), "%s.%s" % (t, c), "enum")
                m.table, m.col = t, c
                m.notes.append("column has no check constraint; machine bound by the doc comment of %s" % e["name"])
                by_tc[(t, c)] = m
                machines[m.key] = m
            else:
                m = Machine("enum:%s:%s" % (e["path"], e["name"]), elabel, "enum")
                machines[m.key] = m
            m.enum = e
            m.notes.append("rust enum %s at %s:%d" % (e["name"], loc[0], loc[1]))
            for v in e["variants"]:
                sp = v["spelling"] if v["spelling"] is not None else v["name"]
                m.add_state(sp, (e["path"], v["line"], "enum variant %s::%s (%s)" % (e["name"], v["name"], "carries data" if v["data"] else "unit")))
            enum_machine[id(e)] = m
    # ---- SQL literals
    mstates = {tc: list(m.states) for tc, m in by_tc.items()}
    bound = defaultdict(list)           # "table.col" -> [(path, line, fn, what)]
    unguarded, undeclared, writes = [], [], []
    hidx = HelperIndex(rust)
    for rel in rs_files:
        rf = rust[rel]
        groups = literal_groups(rf)
        templates = {}
        # builder templates
        for g in groups:
            txt, lines = _normalize(g["parts"])
            tm = TEMPLATE_RE.search(txt)
            fn = rf.fn_at(g["start"])
            if tm and fn:
                templates[fn["name"]] = (txt, tm.group(2))
        work = []
        for g in groups:
            txt, lines = _normalize(g["parts"])
            work.append((txt, lines, g["start"], "static", None))
        for fname, (ttxt, ph) in sorted(templates.items()):
            for cm in re.finditer(r"\b%s\s*\(\s*" % re.escape(fname), rf.code):
                if cm.start() > 0 and rf.code[cm.start() - 2:cm.start()] in ("fn",) or re.search(r"\bfn\s+$", rf.code[max(0, cm.start() - 6):cm.start()]):
                    continue
                st = rf.by_start.get(cm.end())
                if not st:
                    continue
                piece = ttxt.replace("{%s}" % ph, st["value"])
                piece = re.sub(r"\{\w*\}", "", piece)
                ntxt, nlines = _normalize([(piece, st["line"])])
                work.append((ntxt, [st["line"]] * len(ntxt), st["start"], "inferred", fname))
        for txt, lines, start, base, builder in work:
            if not re.search(r"\b(update|insert)\b", txt, re.I):
                continue
            for f in analyze_sql(txt, mstates):
                line = lines[min(f["off"], len(lines) - 1)] if lines else rf.line(start)
                fn = rf.label_at(start)
                m = by_tc.get((f["table"], f["col"]))
                if m is None:
                    continue
                site = "%s:%d" % (rel, line)
                note_b = " via builder %s" % builder if builder else ""
                if f["kind"] == "bound":
                    bound["%s.%s" % (f["table"], f["col"])].append((rel, line, fn, f["what"]))
                    continue
                if f["to"] not in m.states:
                    undeclared.append("%s: %s.%s set to '%s' at %s (fn %s) is not a declared state" % (m.label, f["table"], f["col"], f["to"], site, fn))
                    continue
                if f["kind"] == "initial":
                    m.initial[f["to"]].append((rel, line, "insert into %s%s (fn %s)" % (f["table"], note_b, fn)))
                    continue
                hnote = None
                if f["from"] is None and not builder:
                    hc = hidx.conjuncts(rel, rf, start, f["table"], f["col"], mstates[(f["table"], f["col"])], {f["table"]})
                    if hc:
                        f = dict(f, **{"from": hc[0], "how": "helper"})
                        hnote = hc[1]
                res = "inferred" if (builder or f["how"] in ("inferred", "helper")) else "static"
                if f["from"] is None:
                    lnote = None
                    locked = _locked_read(rf, groups, start, f["table"], f["col"])
                    if not locked:
                        lnote = hidx.locked_read_via_helper(rel, rf, start, f["table"], f["col"])
                        locked = lnote is not None
                    guard = "locked-read" if locked else "none"
                    gtxt = "locked-read%s" % (" via helper fn %s" % lnote if lnote else "")
                    ev = (rel, line, "update %s set %s = '%s' with no state condition%s%s (fn %s)" % (
                        f["table"], f["col"], f["to"], " (guard: %s)" % gtxt if locked else "", note_b, fn))
                    m.add_trans(ANY, f["to"], res, ev, fn)
                    if not (locked and guard_aware):
                        unguarded.append("%s: any -> %s at %s (fn %s)%s%s" % (m.label, f["to"], site, fn, note_b, " [guard: %s]" % gtxt if locked else ""))
                else:
                    guard = "helper-conjunct" if f["how"] == "helper" else ("cte" if f["how"] == "inferred" else "in-statement")
                    for fr in sorted(f["from"]):
                        if fr not in m.states:
                            undeclared.append("%s: where-state '%s' at %s (fn %s) is not a declared state" % (m.label, fr, site, fn))
                            continue
                        how = " (guard in subquery or CTE)" if f["how"] == "inferred" else (" (guard: helper-conjunct, %s)" % hnote if hnote else "")
                        ev = (rel, line, "update %s set %s: '%s' -> '%s'%s%s (fn %s)" % (f["table"], f["col"], fr, f["to"], how, note_b, fn))
                        m.add_trans(fr, f["to"], res, ev, fn)
                writes.append({"machine": m.label, "to": f["to"], "site": site, "fn": fn, "guard": guard})
    # ---- rust match arms
    by_name = defaultdict(list)
    for e in enums:
        by_name[e["name"]].append(e)
    for rel in rs_files:
        rf = rust[rel]
        for fnrec in rf.fns():
            cands = {}
            for e in enums:
                if not re.search(r"\b%s\b" % re.escape(e["name"]), fnrec["sig"]) and not any(h in fnrec["name"].lower() for h in FN_HINT):
                    continue
                cands[id(e)] = e
            for e in cands.values():
                if len(by_name[e["name"]]) > 1 and e["path"] != rel:
                    continue
                impl_self = rf.impl_type_at(fnrec["open"]) == e["name"]
                named = re.search(r"\b%s\b" % re.escape(e["name"]), rf.code[fnrec["start"]:fnrec["end"]])
                if not named and not impl_self:
                    continue
                if not (any(h in fnrec["name"].lower() for h in FN_HINT) or re.search(r"\b%s\b" % re.escape(e["name"]), fnrec["sig"]) or
                        (impl_self and re.search(r"->\s*(?:Option<|Result<)?\s*Self\b", fnrec["sig"]))):
                    continue
                m = enum_machine.get(id(e))
                if m is None:
                    continue
                allv = {v["name"] for v in e["variants"]}
                sp = e["spell"]
                for frm, to, line, fname in match_arms(rf, e, allv, fnrec, impl_self):
                    a, b = sp.get(frm, frm), sp.get(to, to)
                    if a in m.states and b in m.states:
                        m.add_trans(a, b, "inferred", (rel, line, "match arm %s::%s => %s::%s (fn %s)" % (e["name"], frm, e["name"], to, fname)), fname)
    return {"machines": machines, "mismatches": mismatches, "unguarded": sorted(set(unguarded)), "writes": writes,
            "bound": bound, "undeclared": sorted(set(undeclared)), "enums": enums,
            "ambiguous": sorted(set("%s (%s:%d): %s" % (e["name"], e["path"], e["line"], why) for e, why in unpaired_ambiguous)
                                | set("%s (%s:%d): candidates %s" % (e["name"], e["path"], e["line"], ", ".join(e["ambiguous"]))
                                      for e in enums if e.get("ambiguous"))),
            "col_rx": crx}


def _hint_in(e, target):
    return f"`{target[0]}.{target[1]}`" in e["doc"]


# ------------------------------------------------------------------ output

def _ellipsis(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n - 1] + "\u2026"


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", s)


def _ev(items, cap=None) -> list:
    out = []
    for path, line, note in sorted(set(items)):
        out.append({"tier": "source", "path": path, "line": line, "note": note})
    return out


def select(res: dict, only: str, col_rx) -> list:
    """Machines to emit, sorted by label."""
    orx = re.compile(only) if only else None
    out = []
    for m in res["machines"].values():
        keep = m.kind != "sql" or bool(m.trans) or bool(col_rx.search(m.col or ""))
        if m.kind == "sql" and not keep:
            continue
        if orx and not (orx.search(m.label) or orx.search(m.key)):
            continue
        out.append(m)
    return sorted(out, key=lambda m: (m.label, m.key))


def build_graph(repo: Path, res: dict, only: str = None, name: str = None) -> dict:
    view_name = resolve_name(repo, name)
    sel = select(res, only, res["col_rx"])
    groups, nodes, edges = [], [], []
    for m in sel:
        gid = "machine:" + _slug(m.label)
        real_out = {f for (f, t) in m.trans if f != ANY}
        has_real = bool(real_out)
        gev = list(m.notes and [])
        gev_items = []
        if m.sql_ev:
            gev_items.append((m.sql_ev[0], m.sql_ev[1], "sql value set of %s" % m.key))
        if m.enum:
            gev_items.append((m.enum["path"], m.enum["line"], "rust enum %s" % m.enum["name"]))
        if not gev_items:
            gev_items.append(("", 1, ""))
        groups.append({"id": gid, "label": _ellipsis(m.label, 60), "status": "context",
                       "evidence": _ev(gev_items)})
        ids = {}
        used = {}

        def nid(st):
            if st in ids:
                return ids[st]
            base = "state:%s:%s" % (_slug(m.label), _slug(st))
            if base in used and used[base] != st:
                base += "_" + hashlib.sha1(st.encode()).hexdigest()[:6]
            used[base] = st
            ids[st] = base
            return base
        for st in sorted(m.states):
            stereo = []
            if st in m.initial:
                stereo.append("initial")
            if has_real and st not in real_out:
                stereo.append("terminal")
            ev = list(m.states[st]["ev"]) + list(m.initial.get(st, []))
            node = {"id": nid(st), "label": _ellipsis(st, 80), "kind": "state", "status": "context",
                    "group": gid, "resolution": "static", "evidence": _ev(ev)}
            if stereo:
                node["stereotype"] = ",".join(stereo)
            nodes.append(node)
        if any(f == ANY for (f, t) in m.trans):
            aid = "state:%s:any" % _slug(m.label)
            aev = [e for (f, t), tr in m.trans.items() if f == ANY for e in tr["ev"]]
            nodes.append({"id": aid, "label": "any", "kind": "state", "status": "context", "group": gid,
                          "stereotype": "any", "resolution": "inferred", "evidence": _ev(aev)})
            ids[ANY] = aid
        for (f, t), tr in sorted(m.trans.items()):
            res_ = "static" if "static" in tr["res"] else "inferred"
            label = _ellipsis(", ".join(sorted(tr["labels"])), 40)
            edge = {"id": "edge:transition:%s:%s" % (nid(f), nid(t)), "source": nid(f), "target": nid(t),
                    "kind": "transition", "status": "context", "resolution": res_,
                    "evidence": _ev(tr["ev"])}
            if label:
                edge["label"] = label
            if len(tr["ev"]) > 1:
                edge["count"] = len(tr["ev"])
            edges.append(edge)
    nodes.sort(key=lambda n: n["id"])
    edges.sort(key=lambda e: e["id"])
    groups.sort(key=lambda g: g["id"])
    for g in groups:
        g["evidence"] = [e for e in g["evidence"] if e["path"]] or [{"tier": "inferred", "note": "no source anchor"}]
    return {
        "schema_version": SCHEMA_VERSION,
        "view": "state",
        "title": _ellipsis("State machines of %s" % view_name, 100),
        "meta": {"repo": view_name, "generated_by": "extractor",
                 "tools": [{"name": "vr_state", "version": VERSION}],
                 "layers": {"enums": {"status": "ran"}, "migrations": {"status": "ran"},
                            "sql-literals": {"status": "ran"}, "match-arms": {"status": "ran"}},
                 "mermaid": {"type": "stateDiagram", "header": "stateDiagram-v2"}},
        "groups": groups, "nodes": nodes, "edges": edges,
    }


def render(graph: dict) -> str:
    return json.dumps(graph, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def summarize(res: dict, graph: dict, only: str = None) -> dict:
    sel = select(res, only, res["col_rx"])
    kinds = defaultdict(int)
    for m in sel:
        kinds[m.kind] += 1
    rescount = defaultdict(int)
    per = []
    for m in sel:
        for tr in m.trans.values():
            rescount["static" if "static" in tr["res"] else "inferred"] += 1
        per.append({"machine": m.label, "kind": m.kind, "states": len(m.states), "transitions": len(m.trans)})
    allsql = [m for m in res["machines"].values() if m.kind == "sql"]
    hidden = sorted(m.key for m in allsql if m not in sel and (not only))
    return {
        "machines": len(sel), "by_kind": dict(sorted(kinds.items())),
        "states": sum(len(m.states) for m in sel),
        "transitions": sum(len(m.trans) for m in sel), "by_resolution": dict(sorted(rescount.items())),
        "per_machine": per,
        "mismatch": [x for x in res["mismatches"] if not only or re.search(only, x["machine"])],
        "unguarded": [u for u in res["unguarded"] if not only or re.search(only, u)],
        "guards": dict(sorted(Counter(w["guard"] for w in res["writes"] if not only or re.search(only, w["machine"])).items())),
        "bound": {k: sorted(set(v)) for k, v in sorted(res["bound"].items()) if not only or re.search(only, k)},
        "no_transitions": sorted(m.label for m in sel if not m.trans),
        "undeclared": res["undeclared"], "ambiguous": res["ambiguous"],
        "value_sets_not_emitted": hidden,
    }


def print_summary(s: dict) -> None:
    print("machines: %d (%s)  states: %d  transitions: %d (%s)" % (
        s["machines"], ", ".join("%s %d" % kv for kv in s["by_kind"].items()) or "-", s["states"], s["transitions"],
        ", ".join("%s %d" % kv for kv in s["by_resolution"].items()) or "none"))
    for p in s["per_machine"]:
        print("  %-48s %-6s states %-3d transitions %d" % (p["machine"], p["kind"], p["states"], p["transitions"]))
    print("MISMATCH (%d):" % len(s["mismatch"]))
    for x in s["mismatch"]:
        print("  %s: only in SQL %s [%s]; only in Rust %s [%s]" % (x["machine"], x["only_sql"], x["sql_ev"], x["only_rust"], x["rust_ev"]))
    print("status writes by guard: %s" % (", ".join("%s %d" % kv for kv in s["guards"].items()) or "none"))
    print("UNGUARDED (%d):" % len(s["unguarded"]))
    for u in s["unguarded"]:
        print("  " + u)
    print("set from a bound value (%d columns):" % len(s["bound"]))
    for k, v in s["bound"].items():
        print("  %s: %s" % (k, "; ".join("%s at %s:%d (%s)" % (w, p, ln, fn) for p, ln, fn, w in v)))
    print("no transitions derived (%d): %s" % (len(s["no_transitions"]), ", ".join(s["no_transitions"]) or "-"))
    if s["undeclared"]:
        print("UNDECLARED (%d):" % len(s["undeclared"]))
        for u in s["undeclared"]:
            print("  " + u)
    if s["ambiguous"]:
        print("unpaired (ambiguous) enums (%d):" % len(s["ambiguous"]))
        for u in s["ambiguous"]:
            print("  " + u)
    print("SQL value sets not emitted (column is no lifecycle name, no arrows): %d" % len(s["value_sets_not_emitted"]))


# ------------------------------------------------------------------ cli

def _strip_commit(g):
    g = json.loads(json.dumps(g))
    g.get("meta", {}).pop("commit", None)
    return g


def refresh_hint(args) -> str:
    """The `run:` line of a failed check: --hint, else `vr_state.py build` with the arguments of the check."""
    if getattr(args, "hint", None):
        return args.hint
    parts = ["vr_state.py", "build", "--repo", args.repo]
    if args.name:
        parts += ["--name", args.name]
    parts += ["--out-dir", args.out_dir, "--stem", args.stem]
    if args.only:
        parts += ["--only", args.only]
    if getattr(args, "guard_aware", False):
        parts += ["--guard-aware"]
    if args.name_regex != NAME_RE_DEFAULT:
        parts += ["--name-regex", args.name_regex]
    if args.column_regex != COL_RE_DEFAULT:
        parts += ["--column-regex", args.column_regex]
    return " ".join(shlex.quote(p) for p in parts)


def cmd(args) -> int:
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print("vr_state: no such directory: %s" % args.repo, file=sys.stderr)
        return 2
    if args.only:
        try:
            re.compile(args.only)
        except re.error as e:
            print("vr_state: bad --only regex: %s" % e, file=sys.stderr)
            return 2
    try:
        res = derive(repo, args.name_regex, args.column_regex, getattr(args, "guard_aware", False))
    except UsageError as e:
        print("vr_state: %s" % e, file=sys.stderr)
        return 2
    try:
        graph = build_graph(repo, res, args.only, args.name)
    except UsageError as e:
        print("vr_state: %s" % e, file=sys.stderr)
        return 2
    summ = summarize(res, graph, args.only)
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = repo / out_dir
    target = out_dir / (args.stem + ".json")
    if args.cmd == "build":
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            target.write_text(render(graph), encoding="utf-8")
        except OSError as e:
            print("vr_state: cannot write %s: %s" % (target, e), file=sys.stderr)
            return 2
        status = "wrote %s" % target
        code = 0
    else:
        if not target.exists():
            status, code = "DRIFT: %s is missing" % target, 1
        else:
            try:
                old = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                print("vr_state: cannot read %s: %s" % (target, e), file=sys.stderr)
                return 2
            if _strip_commit(old) != _strip_commit(graph):
                status, code = "DRIFT: %s differs from a fresh derivation" % target, 1
            else:
                status, code = "ok: %s matches" % target, 0
    if args.json:
        print(json.dumps(dict({"status": status, "summary": summ}, **({"hint": refresh_hint(args)} if code == 1 else {})), indent=2, sort_keys=True, default=str))
    else:
        print(status)
        print_summary(summ)
        if code == 1:
            print("run: " + refresh_hint(args))
    return code


# ------------------------------------------------------------------ selftest

def selftest() -> int:
    results = []

    def chk(name, ok, detail=""):
        results.append(ok)
        print("%s  %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  <- " + str(detail)))

    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"

        def w(rel, text):
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")

        w("migrations/0001_init.sql", """
-- a comment with check (x in ('no','way'))
create table jobs (
    id text primary key,
    status text not null default 'queued' check (status in ('queued','running','done')),
    kind text not null check (kind in ('a','b'))
);
create table docs (
    id text primary key,
    state text not null
);
create type mood as enum ('calm','angry');
create table pets (id text, mood mood default 'calm');
create table plain (id text, note text);
create table gone (id text, status text check (status in ('x','y')));
""")
        w("migrations/0002_more.sql", """
alter table jobs drop constraint jobs_status_check;
alter table jobs add constraint jobs_status_check check (status in ('queued','running','done','failed'));
alter type mood add value 'happy' after 'calm';
alter table docs add constraint docs_state_check check (state in ('draft','live','old'));
drop table gone;
""")
        w("crates/a/src/lib.rs", r'''
#[derive(Debug)]
#[serde(rename_all = "snake_case")]
pub enum JobStatus {
    Queued,
    Running,
    Done,
    Failed,
    /// carries data
    Retry(u32),
}

pub enum DocState { Draft, Live, Old, Archived }
impl DocState {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Draft => "draft",
            Self::Live => "live",
            DocState::Old => "old",
            Self::Archived => "archived",
        }
    }
    pub fn next(&self) -> Option<DocState> {
        match self {
            Self::Draft => Some(DocState::Live),
            Self::Live | Self::Old if x => Some(DocState::Archived),
            Self::Live => Some(DocState::Old),
            Self::Old => None,
            _ => None,
        }
    }
}

enum FlowPhase { Start, Mid, End }
impl FlowPhase {
    fn advance(self) -> FlowPhase {
        match self {
            FlowPhase::Start => FlowPhase::Mid,
            FlowPhase::Mid => { FlowPhase::End }
            FlowPhase::End => FlowPhase::End,
        }
    }
}

define_text_enum! {
    /// the `pets.mood` column
    pub enum MoodStatus {
        Calm => "calm",
        Angry => "angry",
    }
}

async fn run(pool: &Pool) {
    sqlx::query("update jobs set status = 'running' where id = $1 and status = 'queued'").execute(pool).await;
    sqlx::query("update jobs set status = 'done' \
                 where id = $1 and status in ('running', 'queued')").execute(pool).await;
    sqlx::query("update jobs set status = 'failed' where id = $1").execute(pool).await;
    sqlx::query("update jobs set status = $1 where id = $2").execute(pool).await;
    sqlx::query(concat!("insert into jobs (id, status, kind) ", "values ($1, 'queued', 'a')")).execute(pool).await;
    sqlx::query(r#"update docs set state = 'live' where state = 'draft' or state = 'old'"#).execute(pool).await;
    sqlx::query("with p as (select id from jobs where status = 'queued' for update) \
                 update jobs set status = 'running' where id in (select id from p)").execute(pool).await;
    sqlx::query("update other set status = 'zzz' where id = $1").execute(pool).await;
}

async fn locked(pool: &Pool) {
    let row = sqlx::query("select status from jobs where id = $1 for update").fetch_one(pool).await;
    sqlx::query("update jobs set status = 'failed' where id = $1").execute(pool).await;
}

const NOTE: &str = "update docs set state = 'old' where state = 'live'";

fn fenced(set: &str) -> String {
    format!("update jobs set {set} where id = $1 and holder = $2")
}
fn use_fenced() {
    let _ = fenced("status = 'done', n = 1");
}

#[cfg(test)]
mod tests {
    fn t() { sqlx::query("update jobs set status = 'queued' where id = $1"); }
}
''')
        w("crates/a/tests/it.rs", "fn t(){ sqlx::query(\"update docs set state = 'old'\"); }\n")
        subprocess.run(["git", "init", "-q", str(repo)], capture_output=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://example.com/org/fixture-repo.git"], capture_output=True)
        res = derive(repo)
        ms = res["machines"]

        def sqls(m):
            return {k for k, i in ms[m].states.items() if any(e[2].startswith("sql") for e in i["ev"])}

        def tr(m):
            return {(f, t): v for (f, t), v in ms[m].trans.items()}
        chk("SQL replay: drop+add constraint, last wins", sqls("jobs.status") == {"queued", "running", "done", "failed"}, sqls("jobs.status"))
        chk("SQL replay: comment text ignored, dropped table gone", "gone.status" not in ms)
        chk("SQL enum type + alter type add value", sqls("pets.mood") == {"calm", "happy", "angry"}, sqls("pets.mood"))
        chk("SQL replay: later alter adds check on plain column", sqls("docs.state") == {"draft", "live", "old"}, sqls("docs.state"))
        chk("pairing: rename_all snake_case, superset side is MISMATCH-free for equal sets",
            ms["jobs.status"].kind == "paired" and ms["jobs.status"].enum["name"] == "JobStatus")
        mm = {x["machine"]: x for x in res["mismatches"]}
        chk("MISMATCH: variant with no SQL twin reported with both evidence lines",
            "jobs.status" in mm and "retry" in "".join(mm["jobs.status"]["only_rust"] + [v for v in ["Retry"] if "Retry" in str(mm["jobs.status"])]).lower() and mm["jobs.status"]["sql_ev"] and mm["jobs.status"]["rust_ev"], mm.get("jobs.status"))
        chk("data-carrying variant recorded", any("carries data" in e[2] for e in ms["jobs.status"].states["retry"]["ev"]))
        chk("as_str match spelling pairs DocState with docs.state (superset: archived only in Rust)",
            ms["docs.state"].kind == "paired" and "docs.state" in mm and mm["docs.state"]["only_rust"] == ["archived"], mm.get("docs.state"))
        chk("macro arm spelling + doc-comment hint pairs MoodStatus with pets.mood",
            ms["pets.mood"].kind == "paired" and ms["pets.mood"].enum["name"] == "MoodStatus")
        chk("test code excluded (tests/ dir and cfg(test) tail)", (ANY, "queued") not in tr("jobs.status") and (ANY, "old") not in tr("docs.state"))
        t = tr("jobs.status")
        chk("update: from literal -> to, static", ("queued", "running") in t and "static" in t[("queued", "running")]["res"], t.keys())
        chk("update: from in (..) with line continuation", ("running", "done") in t and ("queued", "done") in t)
        gw = {(w["to"], w["fn"]): w["guard"] for w in res["writes"] if w["machine"] == "jobs.status"}
        chk("guard field: in-statement, cte, locked-read, none",
            (gw.get(("running", "run")), gw.get(("failed", "run")), gw.get(("failed", "locked"))) != (None, None, None) and
            set(gw.values()) == {"in-statement", "cte", "locked-read", "none"}, gw)
        chk("locked-read write is listed UNGUARDED (tagged) by default, not with guard_aware",
            any("any -> failed" in u and "(fn locked)" in u and "[guard: locked-read]" in u for u in res["unguarded"]) and
            not any("(fn locked)" in u for u in derive(repo, guard_aware=True)["unguarded"]) and
            any("any -> failed" in u and "(fn run)" in u for u in derive(repo, guard_aware=True)["unguarded"]))
        chk("update: no state condition -> any (UNGUARDED)", (ANY, "failed") in t and any("any -> failed" in u for u in res["unguarded"]), res["unguarded"])
        chk("bound parameter is no edge, listed", not any(f == "queued" and to == "failed" for (f, to) in t) and
            any("a bound parameter" in x[3] for x in res["bound"].get("jobs.status", [])), dict(res["bound"]))
        chk("insert literal -> initial; column default -> initial", "queued" in ms["jobs.status"].initial and len(ms["jobs.status"].initial["queued"]) == 2, dict(ms["jobs.status"].initial))
        chk("CTE guard gives inferred from-state", "inferred" in t[("queued", "running")]["res"] or "static" in t[("queued", "running")]["res"])
        d = tr("docs.state")
        chk("or in where: union of from-states; raw string", ("draft", "live") in d and ("old", "live") in d, d.keys())
        chk("const literal, enclosing label is the const name", ("live", "old") in d and "NOTE" in d[("live", "old")]["labels"], d.get(("live", "old")))
        chk("builder template instantiates call-site literal as inferred", (ANY, "done") in t and t[(ANY, "done")]["res"] == {"inferred"}, t.keys())
        chk("update of an unknown table ignored", "other.status" not in ms)
        chk("match arms: Self::A => Some(Enum::B) inferred, guard and wildcard skipped",
            ("draft", "live") in d and ("live", "old") in d and ("live", "archived") not in d and ("old", "archived") not in d)
        fl = [m for m in ms.values() if m.label == "FlowPhase"][0]
        chk("fn advance: Start->Mid, Mid->End, self loop End->End skipped",
            set(fl.trans) == {("Start", "Mid"), ("Mid", "End")} and fl.trans[("Start", "Mid")]["res"] == {"inferred"}, fl.trans.keys())
        g = build_graph(repo, res)
        node = {n["id"]: n for n in g["nodes"]}
        chk("terminal stereotype: End has none out, Start initial-free", node["state:FlowPhase:End"].get("stereotype") == "terminal", node["state:FlowPhase:End"])
        chk("initial stereotype", "initial" in node["state:jobs.status:queued"].get("stereotype", ""))
        chk("any pseudo node", node["state:jobs.status:any"]["stereotype"] == "any")
        chk("non-lifecycle value set (jobs.kind) not emitted", all("jobs.kind" != gg["label"] for gg in g["groups"]))
        chk("machine without transitions still emitted", any(gg["label"] == "plain.note" for gg in g["groups"]) is False and any(gg["label"] == "pets.mood" for gg in g["groups"]))
        chk("graph shape: view state, mermaid stateDiagram, every element has evidence",
            g["view"] == "state" and g["meta"]["mermaid"]["type"] == "stateDiagram" and
            all(x.get("evidence") for x in g["nodes"] + g["edges"] + g["groups"]))
        chk("ids match the schema pattern", all(re.fullmatch(r"[A-Za-z0-9_.:-]+", x["id"]) for x in g["nodes"] + g["edges"] + g["groups"]))
        chk("built view has no meta.commit", "commit" not in g["meta"])
        chk("deterministic", render(build_graph(repo, derive(repo))) == render(g))
        # CLI
        ns = argparse.Namespace(cmd="build", repo=str(repo), out_dir="docs/architecture", stem="state-machines",
                                only=None, name_regex=NAME_RE_DEFAULT, column_regex=COL_RE_DEFAULT, json=False, name=None)
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cmd(ns)
            ns.cmd = "check"
            rc2 = cmd(ns)
            fpath = repo / "docs/architecture/state-machines.json"
            data = json.loads(fpath.read_text())
            data["nodes"].pop()
            fpath.write_text(json.dumps(data))
            _b = io.StringIO()
            with contextlib.redirect_stdout(_b):
                rc3 = cmd(ns)
            _hint_out = _b.getvalue()
            ns.hint = "make views"
            _b = io.StringIO()
            with contextlib.redirect_stdout(_b):
                cmd(ns)
            chk("--hint replaces the default run line", "run: make views" in _b.getvalue() and "vr_state.py build" not in _b.getvalue())
            ns.hint = None
            fpath.unlink()
            rc4 = cmd(ns)
            ns.repo = str(repo / "nope")
            rc5 = cmd(ns)
            ns.repo, ns.only = str(repo), "("
            rc6 = cmd(ns)
        chk("check drift prints the refresh command with the same arguments", "run: vr_state.py build --repo %s" % repo in _hint_out, _hint_out)
        chk("build 0, check clean 0, check drift 1, missing file 1, bad repo 2, bad --only 2",
            (rc, rc2, rc3, rc4, rc5, rc6) == (0, 0, 1, 1, 2, 2), (rc, rc2, rc3, rc4, rc5, rc6))
        # name: --name, else the origin remote basename; never the folder name or HEAD
        import shutil
        g_def = build_graph(repo, derive(repo))
        chk("no --name: title and meta.repo carry the origin remote basename",
            g_def["meta"]["repo"] == "fixture-repo" and g_def["title"] == "State machines of fixture-repo")
        other = repo.parent / (repo.name + "-other-folder")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rn = main(["build", "--repo", str(repo), "--name", "stable-name", "--out-dir", "docs/named"])
            gn = json.loads((repo / "docs/named/state-machines.json").read_text())
            chk("--name sets title and meta.repo", rn == 0 and gn["meta"]["repo"] == "stable-name"
                and gn["title"] == "State machines of stable-name")
            with contextlib.redirect_stdout(io.StringIO()):
                main(["build", "--repo", str(repo)])
            shutil.copytree(repo, other)
            with contextlib.redirect_stdout(io.StringIO()):
                rsame = main(["check", "--repo", str(other), "--name", "stable-name", "--out-dir", "docs/named"])
                rnone = main(["check", "--repo", str(other)])
                rbuild = main(["build", "--repo", str(other), "--out-dir", "docs/copy"])
            chk("renamed tree copy: check passes with and without --name", (rsame, rnone) == (0, 0), (rsame, rnone))
            chk("renamed tree copy builds a byte-identical file without flags",
                rbuild == 0 and (other / "docs/copy/state-machines.json").read_bytes()
                == (repo / "docs/architecture/state-machines.json").read_bytes())
            subprocess.run(["git", "-C", str(other), "remote", "remove", "origin"], capture_output=True)
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rref = main(["build", "--repo", str(other), "--out-dir", "docs/refused"])
            chk("no origin and no --name: refuses with exit 2 and names --name",
                rref == 2 and "--name" in err.getvalue() and not (other / "docs/refused").exists())
        finally:
            shutil.rmtree(other, ignore_errors=True)
        res2 = derive(repo)
        only = build_graph(repo, res2, "jobs")
        chk("--only restricts machines", [gg["label"] for gg in only["groups"]] == ["jobs.status"], [gg["label"] for gg in only["groups"]])
    with tempfile.TemporaryDirectory() as td:
        hrepo = Path(td) / "hrepo"
        (hrepo / "migrations").mkdir(parents=True)
        (hrepo / "crates/h/src").mkdir(parents=True)
        (hrepo / "migrations/0001.sql").write_text(
            "create table jobs (id text primary key, status text not null default 'queued' "
            "check (status in ('queued','running','done','failed','held')), owner text);\n", encoding="utf-8")
        (hrepo / "crates/h/src/lib.rs").write_text(r'''
const ACTIVE: &str = " and status = 'running'";

fn running_only() -> &'static str { "and status = 'running'" }
fn wrap_guard(sql: &str) -> String { format!("{sql} {}", running_only()) }
fn other_col() -> &'static str { "and owner = 'bob'" }

async fn via_helper_fn(pool: &Pool) {
    let q = format!("update jobs set status = 'done' where id = $1 {}", running_only());
    sqlx::query(&q).execute(pool).await;
}
async fn via_const(pool: &Pool) {
    let q = String::from("update jobs set status = 'failed' where id = $1") + ACTIVE;
    sqlx::query(&q).execute(pool).await;
}
async fn via_push(pool: &Pool) {
    let mut q = String::from("update jobs set status = 'held' where id = $1");
    q.push_str(" and status = 'queued'");
    sqlx::query(&q).execute(pool).await;
}
async fn via_transitive(pool: &Pool) {
    let q = wrap_guard("update jobs set status = 'queued' where id = $1");
    sqlx::query(&q).execute(pool).await;
}
async fn unrelated_helper(pool: &Pool) {
    let q = format!("update jobs set status = 'held' where id = $1 {}", other_col());
    sqlx::query(&q).execute(pool).await;
}

async fn read_locked(pool: &Pool) {
    sqlx::query("select status from jobs where id = $1 for update").fetch_one(pool).await;
}
async fn read_locked_outer(pool: &Pool) { read_locked(pool).await; }
async fn locked_direct_helper(pool: &Pool) {
    let st = read_locked(pool).await;
    match st { _ => {} }
    sqlx::query("update jobs set status = 'done' where id = $1").execute(pool).await;
}
async fn locked_two_levels(pool: &Pool) {
    read_locked_outer(pool).await;
    sqlx::query("update jobs set status = 'failed' where id = $1").execute(pool).await;
}
async fn locked_after_write(pool: &Pool) {
    sqlx::query("update jobs set status = 'held' where id = $1").execute(pool).await;
    read_locked(pool).await;
}
async fn truly_unguarded(pool: &Pool) {
    sqlx::query("update jobs set status = 'done' where id = $1 and owner = $2").execute(pool).await;
}
''', encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(hrepo)], capture_output=True)
        subprocess.run(["git", "-C", str(hrepo), "remote", "add", "origin", "https://example.com/org/h.git"], capture_output=True)
        hres = derive(hrepo)
        hg = {(w["to"], w["fn"]): w["guard"] for w in hres["writes"]}
        chk("helper conjunct: fragment fn, const, same-fn push_str, transitive wrapper",
            (hg.get(("done", "via_helper_fn")), hg.get(("failed", "via_const")), hg.get(("held", "via_push")),
             hg.get(("queued", "via_transitive"))) == ("helper-conjunct",) * 4, hg)
        hm = hres["machines"]["jobs.status"]
        chk("helper conjunct gives the from-state edge (inferred), not an any edge",
            ("running", "done") in hm.trans and ("running", "failed") in hm.trans and ("queued", "held") in hm.trans
            and ("running", "queued") in hm.trans and "inferred" in hm.trans[("running", "done")]["res"], list(hm.trans))
        chk("a helper fragment on another column is no state guard",
            hg.get(("held", "unrelated_helper")) == "none", hg)
        chk("locked read in a helper (one level and two levels) is guard locked-read",
            hg.get(("done", "locked_direct_helper")) == "locked-read" and hg.get(("failed", "locked_two_levels")) == "locked-read", hg)
        chk("a locked read in a helper called AFTER the write is no guard", hg.get(("held", "locked_after_write")) == "none", hg)
        ga = derive(hrepo, guard_aware=True)["unguarded"]
        chk("a genuinely unguarded write is still guard none and UNGUARDED with --guard-aware",
            hg.get(("done", "truly_unguarded")) == "none" and any("(fn truly_unguarded)" in u for u in ga), ga)
        chk("--guard-aware: only guard none is UNGUARDED (helper locked reads and conjuncts are not)",
            sorted(re.search(r"\(fn (\w+)\)", u).group(1) for u in ga) == ["locked_after_write", "truly_unguarded", "unrelated_helper"], ga)
        chk("without --guard-aware a helper locked read stays listed, tagged with the helper",
            any("(fn locked_direct_helper)" in u and "locked-read via helper fn read_locked" in u for u in hres["unguarded"]), hres["unguarded"])
    bad = results.count(False)
    print("%d checks, %d failed" % (len(results), bad))
    return 0 if bad == 0 else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    for name, h in (("build", "write the state-machine graph"), ("check", "exit 1 when the committed file drifts")):
        p = sub.add_parser(name, help=h)
        p.add_argument("--repo", default=".")
        p.add_argument("--name", default=None, help="NAME is the repository name in the title and meta.repo (default: the basename of the `origin` remote URL; the checkout folder name is never used, and with no remote the tool refuses); give `check` the same NAME as `build`")
        p.add_argument("--out-dir", default="docs/architecture")
        p.add_argument("--stem", default="state-machines")
        p.add_argument("--only", help="regex: restrict to machines whose label matches")
        p.add_argument("--name-regex", default=NAME_RE_DEFAULT)
        p.add_argument("--column-regex", default=COL_RE_DEFAULT)
        p.add_argument("--json", action="store_true")
        p.add_argument("--guard-aware", action="store_true", help="UNGUARDED lists only writes whose guard is `none`: a write after a locked read of the column (`select .. for update`) in the same fn or a helper it calls, and a write with a helper-conjunct, are not listed")
        p.add_argument("--hint", default=None, help="the refresh command `check` prints on drift as `run: HINT` (default: this tool's `build` with the same arguments)")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.cmd:
        ap.print_usage(sys.stderr)
        return 2
    return cmd(args)


if __name__ == "__main__":
    sys.exit(main())
