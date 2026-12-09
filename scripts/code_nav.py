#!/usr/bin/env python3
"""Navigate and edit code by item instead of by file or line range.

This script is also the permanent fallback for the navigation MCP tools
(`code_item`, `code_outline`, `code_find`, `doc_section`, ...): their host can
crash with a backend error — the recorded signature is
`w0(()=>X(Q)).then is not a function` — and the failure is in the tool host,
not the arguments, so retrying the identical call can never help. Do not
retry; run the same query here, same arguments, same shape:

    code_item ...   ->  code_nav.py item <file> <Type::method> --mode full|contract|doc|signature
    code_outline    ->  code_nav.py outline <file>
    code_find       ->  code_nav.py find <name> --root <X>
    code_callers    ->  code_nav.py callers <name> --root <X> [--path <file>]
    code_search     ->  code_nav.py search "<keywords>" --root <X> [--kind <kind>]
    doc_section     ->  code_nav.py section <file> <heading-or-id>

An orchestrator that reads a 100 KB Rust file with `sed -n` windows, whole-file
reads and chains of greps pays for those bytes on every later step: its whole
context is re-billed each time. The recorded runs spent about a fifth of their
credits that way, and read 80-90 KB markdown rule files whole to find one entry.
This script returns exactly the part asked for, bounded by --max-chars, so a
reader seeks to an item or a section instead of paging.

Rust is parsed with a small tokenizer (line and nested block comments, string,
raw string, byte string, char literal vs lifetime), so brace matching and the end
of an item are exact, not regex guesses. C# gets the same kind of scanner (comments, verbatim, interpolated and raw strings and
preprocessor lines masked; types and members found by bracket pairing). Python goes
through `ast`. TypeScript and JavaScript (.ts .tsx .mts .cts .js .jsx .mjs .cjs) go
through the target repository's own TypeScript compiler (scripts/ts_nav.mjs, run with
bun or node) when a node_modules/typescript with the JavaScript API lies between the
file and the repository root; otherwise through a scanner (comments, strings,
templates and regex literals masked; a statement without `;` ends at a line break
before a new declaration), and the output then ends with a `note:` line that says
so. Overloads are one item; a getter and a setter of one name are `X.name:get` and
`X.name:set`; an exported arrow function is a `function`; JSDoc is the doc comment.
CODE_NAV_TS=<typescript.js> picks the compiler, CODE_NAV_TS=off forces the scanner,
CODE_NAV_JS=<command> picks the runtime. Markdown is
split on headings, fences respected.

The repository profile (scripts/repo_profile.py, `nav.*`) turns parts off:
`nav.structural: false` refuses outline, find, callers, search, replace and item in
full, signature and members mode; `nav.contract` (`everywhere`, `surface`, `off`)
governs item in contract and doc mode, `surface` asking scripts/contract_surface.py
whether the symbol is on the contract surface of the dossier being built. A refusal
exits 3 with a message that says what to read instead.

# Usage

    code_nav.py outline FILE                        every item: lines, kind, name, first doc line
    code_nav.py item FILE SYMBOL [--mode M]         one item; M = full|contract|doc|signature
    code_nav.py find SYMBOL [--root DIR] [--kind K] [--limit 40]
                                                    where SYMBOL is defined, across .rs, .py, .cs and TypeScript/JavaScript
    code_nav.py callers SYMBOL [--root DIR] [--path FILE] [--limit 40] [--timeout 20] [--no-ra]
                                                    the call sites of a function, or every use of a field, variant, constant,
                                                    property or accessor: path:line, enclosing item, exact|inferred
    code_nav.py search "KEYWORDS" [--root DIR] [--kind K] [--limit 40]
                                                    items whose name or doc comment holds every keyword (never bodies)
    code_nav.py section FILE HEADING_OR_ID [--list] one markdown section (or the heading list)
    code_nav.py replace FILE SYMBOL --from-file F [--with-docs]
                                                    replace one item's span with the text in F
    code_nav.py --selftest

SYMBOL is a qualified name (`Type::method`, `module::fn`, `Class.method`) or a bare
name when it is unique; an ambiguous bare name lists its candidates (exit 1).
Impl blocks are named `impl Type` / `impl Trait for Type`; their members are
`Type::method`. Modes: full = attributes + docs + the whole item; contract = docs +
attributes + signature with function bodies as `{ ... }` (an impl, trait, module or
class: each member's docs + signature; a struct/enum: the whole declaration);
doc = the doc comments only; signature = the signature line(s) only.

`replace` swaps from the first attribute (or the signature) through the item's end,
keeping the doc comment above it; --with-docs replaces the doc comment too. Content
without leading indentation is indented like the item it replaces. The result must
still parse, and is written atomically (tempfile + os.replace).

`callers` lists one row per call site: `path:line  enclosing item  [exact|inferred]  — source line`.
For Rust it asks rust-analyzer first (rows `exact`, hard time limit --timeout for the whole attempt,
server start included); when it is absent, fails or times out it says so on stderr and falls back
to a name search over the tree (`name(`, `.name(`, `::name(`, `name::<`; comments and string
literals skipped; rows `inferred`: a same-named function elsewhere is listed too). TypeScript asks
the compiler's LanguageService (the incoming calls of the definition, from the tsconfig nearest the
defining file, path aliases included; rows `exact`; files outside that project get the name search),
within --timeout; without the compiler it is the name search. Python
always uses the name search (through `ast`, so only real calls count). The environment
variable CODE_NAV_NO_RA=1 (or --no-ra) skips rust-analyzer.

A member that is used without call parentheses lists every use, in every language: a C# property or
event; a Rust struct or union field, enum variant (and the fields of a struct-like variant), `const`
and `static` (associated consts too); a Python `@property` (or its setter), class attribute and module
constant; a TypeScript or JavaScript property, getter, setter and `const`/`let`/`var`. The declaration is not
listed; comments and strings never are. Rust asks rust-analyzer for the references of the member (not its
incoming calls); TypeScript asks the LanguageService's findReferences (member access and destructuring
included). The name search counts every word use in code: Rust `x.f`, `S { f: .. }`, `S { f, .. }`, `CONST`,
`Enum::Variant`; C# `x.P`, `T { P: ... }`, `nameof(P)`; TypeScript `x.p` and `const { p } = x`; Python the
attribute access `x.p` (with or without parentheses, read or written), the bare name of a module constant
(and its `from m import NAME`), the bare name of a class attribute inside its class. A TypeScript enum member
is not a member for this purpose.

`search` ranks the items whose name or doc comment holds EVERY keyword (case-insensitive):
keywords found in the name first, then the total number of occurrences.

Every output is cut at --max-chars (default 12000) with a
`(truncated: N more chars — narrow the request)` tail.

Exit codes: 0 done; 1 symbol or section not found / ambiguous; 2 unusable input
(unknown file type, unreadable or unparsable file, bad arguments, a profile that does
not load); 3 refused by the repository profile.

No third-party imports: this runs wherever python3 (3.10+) does (TypeScript through the
compiler also needs bun or node and the target repository's own typescript).
"""

from __future__ import annotations

import argparse
import ast
import bisect
import contextlib
import io
import os
import re
import shlex
import shutil
import sys
import tempfile
import textwrap
from dataclasses import dataclass, field
from typing import Any

DEFAULT_MAX = 12000
# .claude/ holds Claude Code worktrees: stale copies of the same tree.
SKIP_DIRS = {"target", ".git", "node_modules", ".venv", "__pycache__", ".claude", ".agent-staging", ".next", ".turbo"}
MAX_FILE_BYTES = 3_000_000


class Unusable(Exception):
    """Input the tool cannot work with: exit 2."""


class ParseError(Unusable):
    pass


# ---------------------------------------------------------------- source and items


class Source:
    def __init__(self, text: str) -> None:
        self.text = text
        self.starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def line(self, off: int) -> int:
        """1-based line of a character offset."""
        return bisect.bisect_right(self.starts, off)

    def line_start(self, off: int) -> int:
        return self.starts[self.line(off) - 1]

    def head_start(self, off: int) -> int:
        """Where a rendering of the item that starts at `off` begins: its line start, or
        `off` itself when something else (a sibling member) shares that line."""
        ls = self.line_start(off)
        return ls if not self.text[ls:off].strip() else off

    def eol(self, line: int) -> int:
        """Offset just past the last character of 1-based `line`, newline excluded."""
        return self.starts[line] - 1 if line < len(self.starts) else len(self.text)

    def indent_of(self, off: int) -> str:
        ls = self.line_start(off)
        return re.match(r"[ \t]*", self.text[ls:]).group()  # type: ignore[union-attr]


@dataclass
class Item:
    lang: str
    kind: str
    name: str
    qname: str
    head: int = 0  # first char of the leading docs/attributes (or the signature)
    attr: int = 0  # first attribute, or the signature when there is none
    sig_start: int = 0
    sig_end: int = 0  # end of the signature: before `{`, or past the terminating `;`
    end: int = 0  # exclusive
    open: int | None = None  # the body's `{`
    docs: list[tuple[int, int]] = field(default_factory=list)
    doc_first: str = ""
    children: list["Item"] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    type_name: str = ""
    level: int = 0
    body_indent: str = "    "
    start_line: int = 0
    end_line: int = 0


def flatten(items: list[Item], depth: int = 0) -> list[tuple[Item, int]]:
    out: list[tuple[Item, int]] = []
    for it in items:
        out.append((it, depth))
        out.extend(flatten(it.children, depth + 1))
    return out


# ---------------------------------------------------------------- Rust tokenizer

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
DOC_ATTR = re.compile(r'#\[\s*doc\s*=\s*r?#*"(.*?)"#*\s*\]\Z', re.S)


def rust_mask(src: str) -> tuple[str, list[tuple[int, int, str]]]:
    """The source with comments, string and char contents blanked (newlines and
    length kept), plus every doc comment as (start, end, 'outer'|'inner')."""
    n = len(src)
    out = list(src)
    docs: list[tuple[int, int, str]] = []

    def blank(a: int, b: int) -> None:
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    i = 0
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            t = src[i:j]
            if t.startswith("///") and not t.startswith("////"):
                docs.append((i, j, "outer"))
            elif t.startswith("//!"):
                docs.append((i, j, "inner"))
            blank(i, j)
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            depth, j = 1, i + 2
            while j < n and depth:
                if src.startswith("/*", j):
                    depth += 1
                    j += 2
                elif src.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            if depth:
                raise ParseError(f"unterminated block comment at line {src.count(chr(10), 0, i) + 1}")
            t = src[i:j]
            if t.startswith("/**") and not t.startswith("/***") and t != "/**/":
                docs.append((i, j, "outer"))
            elif t.startswith("/*!"):
                docs.append((i, j, "inner"))
            blank(i, j)
            i = j
            continue
        if c in "brc" and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_")):
            k = i
            if c in "bc" and k + 1 < n and src[k + 1] == "r":
                k += 1
            if src[k] == "r":
                m = k + 1
                while m < n and src[m] == "#":
                    m += 1
                if m < n and src[m] == '"':
                    hashes = m - (k + 1)
                    close = src.find('"' + "#" * hashes, m + 1)
                    if close < 0:
                        raise ParseError(f"unterminated raw string at line {src.count(chr(10), 0, i) + 1}")
                    blank(m + 1, close)
                    i = close + 1 + hashes
                    continue
            elif c in "bc" and i + 1 < n and src[i + 1] in "\"'":
                i += 1  # b"..", c"..", b'x': the quote is handled below
                continue
            i += 1
            continue
        if c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            if j >= n:
                raise ParseError(f"unterminated string at line {src.count(chr(10), 0, i) + 1}")
            blank(i + 1, j)
            i = j + 1
            continue
        if c == "'":
            if i + 1 < n and src[i + 1] == "\\":
                j = i + 3
                while j < n and src[j] != "'":
                    j += 1
                blank(i + 1, j)
                i = j + 1
            elif i + 2 < n and src[i + 2] == "'":
                blank(i + 1, i + 2)
                i += 3
            else:  # a lifetime or a loop label
                i += 1
            continue
        i += 1
    return "".join(out), docs


def pair_brackets(code: str) -> dict[int, int]:
    pairs: dict[int, int] = {}
    stack: list[int] = []
    close_of = {"(": ")", "[": "]", "{": "}"}
    for i, ch in enumerate(code):
        if ch in close_of:
            stack.append(i)
        elif ch in ")]}":
            if not stack or close_of[code[stack[-1]]] != ch:
                raise ParseError(f"unbalanced '{ch}' at line {code.count(chr(10), 0, i) + 1}")
            pairs[stack.pop()] = i
    if stack:
        raise ParseError(f"unclosed '{code[stack[-1]]}' at line {code.count(chr(10), 0, stack[-1]) + 1}")
    return pairs


def strip_angles(s: str) -> str:
    """Remove balanced <...> groups (generic arguments)."""
    out, depth = [], 0
    for idx, ch in enumerate(s):
        if ch == "<":
            depth += 1
        elif ch == ">" and depth and s[idx - 1] != "-":
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def leading_generics_end(s: str) -> int:
    """Index just past a leading `<...>` group (0 when there is none)."""
    if not s.startswith("<"):
        return 0
    depth = 0
    for idx, ch in enumerate(s):
        if ch == "<":
            depth += 1
        elif ch == ">" and s[idx - 1] != "-":
            depth -= 1
            if depth == 0:
                return idx + 1
    return 0


class RustParser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.S = Source(text)
        self.code, self.doc_spans = rust_mask(text)
        self.pairs = pair_brackets(self.code)

    def ws(self, p: int, end: int) -> int:
        code = self.code
        while p < end and code[p].isspace():
            p += 1
        return p

    def rtrim(self, p: int) -> int:
        while p > 0 and self.code[p - 1].isspace():
            p -= 1
        return p

    def scan(self, q: int, end: int) -> int:
        """Position of the `{` or `;` that ends a header, groups jumped."""
        code = self.code
        while q < end:
            ch = code[q]
            if ch in "([":
                q = self.pairs[q] + 1
            elif ch in "{;":
                return q
            else:
                q += 1
        raise ParseError(f"item header without body or ';' at line {self.S.line(min(q, len(code) - 1))}")

    def skip_stmt(self, q: int, end: int, stop_at_brace: bool) -> int:
        code = self.code
        while q < end:
            ch = code[q]
            if ch in "([{":
                q = self.pairs[q] + 1
                if ch == "{" and stop_at_brace:
                    return q
            elif ch == ";":
                return q + 1
            else:
                q += 1
        return end

    def doc_first_line(self, spans: list[tuple[int, int]]) -> str:
        for s, e in spans:
            t = self.text[s:e]
            if t.startswith("///"):
                lines = [t[3:]]
            elif t.startswith("/**"):
                lines = [re.sub(r"^\s*\*?", "", ln) for ln in t[3:-2].split("\n")]
            else:
                m = DOC_ATTR.match(t)
                lines = [m.group(1)] if m else []
            for ln in lines:
                ln = ln.strip()
                if ln:
                    return re.sub(r"\s+", " ", ln)[:100]
        return ""

    def parse(self, p: int, end: int, prefix: str) -> list[Item]:
        code = self.code
        items: list[Item] = []
        prev_end = p
        while True:
            p = self.ws(p, end)
            if p >= end:
                break
            first = p
            attrs: list[tuple[int, int]] = []
            while p < end and code[p] == "#":
                hash_pos = p
                q = self.ws(p + 1, end)
                inner = q < end and code[q] == "!"
                if inner:
                    q = self.ws(q + 1, end)
                if q >= end or code[q] != "[":
                    raise ParseError(f"stray '#' at line {self.S.line(p)}")
                close = self.pairs[q]
                p = self.ws(close + 1, end)
                if inner:
                    first, attrs, prev_end = p, [], close + 1
                else:
                    attrs.append((hash_pos, close + 1))
            if p >= end:
                break
            sig_start = p
            kw, kw_start, kw_end, p2 = self.keyword(p, end)
            if kw is None:
                p = p + 1
                continue
            # macro invocation at item level, and macro_rules!
            bang = self.ws(kw_end, end)
            if bang < end and code[bang] == "!" and kw != "extern{":
                q = self.ws(bang + 1, end)
                name = ""
                m = IDENT.match(code, q)
                if m and kw == "macro_rules":
                    name = m.group()
                    q = self.ws(m.end(), end)
                if q >= end or code[q] not in "([{":
                    p = bang + 1
                    continue
                grp_open = q
                close = self.pairs[q]
                stmt_end = close + 1
                if code[q] != "{":
                    nxt = self.ws(stmt_end, end)
                    if nxt < end and code[nxt] == ";":
                        stmt_end = nxt + 1
                if kw == "macro_rules" and name:
                    it = self.make(
                        "macro_rules", name, prefix, first, attrs, prev_end, sig_start,
                        self.rtrim(grp_open), stmt_end, grp_open,
                    )
                    items.append(it)
                prev_end = stmt_end
                p = stmt_end
                continue
            if kw == "extern{":
                brace = p2
                close = self.pairs[brace]
                items.extend(self.parse(brace + 1, close, prefix))
                prev_end = close + 1
                p = close + 1
                continue
            if kw in ("fn", "struct", "enum", "union", "trait", "mod", "impl"):
                name = ""
                q = kw_end
                if kw != "impl":
                    q = self.ws(kw_end, end)
                    m = IDENT.match(code, q)
                    if not m:
                        p = kw_end
                        continue
                    name = m.group()
                    q = m.end()
                pos = self.scan(q, end)
                if code[pos] == "{":
                    open_, item_end, sig_end = pos, self.pairs[pos] + 1, self.rtrim(pos)
                else:
                    open_, item_end, sig_end = None, pos + 1, pos + 1
                if kw == "impl":
                    it = self.make_impl(first, attrs, prev_end, sig_start, kw_end, pos, sig_end, item_end, open_, prefix)
                else:
                    it = self.make(kw, name, prefix, first, attrs, prev_end, sig_start, sig_end, item_end, open_)
                if open_ is not None and kw in ("trait", "mod", "impl"):
                    child_prefix = (it.type_name + "::") if kw == "impl" else (it.qname + "::")
                    it.children = self.parse(open_ + 1, self.pairs[open_], child_prefix)
                    if kw == "impl" and "for" in it.qname.split():
                        for ch in it.children:
                            trait = it.qname[len("impl "):].rsplit(" for ", 1)[0]
                            ch.aliases.append(f"{trait} for {ch.qname}")
                items.append(it)
                prev_end = item_end
                p = item_end
                continue
            if kw in ("const", "static", "type"):
                q = self.ws(kw_end, end)
                m = IDENT.match(code, q)
                if m and m.group() == "mut" and kw == "static":
                    q = self.ws(m.end(), end)
                    m = IDENT.match(code, q)
                if not m:
                    p = kw_end
                    continue
                item_end = self.skip_stmt(m.end(), end, stop_at_brace=False)
                it = self.make(kw, m.group(), prefix, first, attrs, prev_end, sig_start, item_end, item_end, None)
                items.append(it)
                prev_end = item_end
                p = item_end
                continue
            # use, extern crate, anything unknown: skip the statement
            stmt_end = self.skip_stmt(kw_end, end, stop_at_brace=(kw not in ("use", "extern crate")))
            prev_end = stmt_end
            p = stmt_end
        return items

    def keyword(self, p: int, end: int) -> tuple[str | None, int, int, int]:
        code = self.code
        q = p
        while q < end:
            m = IDENT.match(code, q)
            if not m:
                return None, 0, 0, 0
            w, e = m.group(), m.end()
            if w == "pub":
                q = self.ws(e, end)
                if q < end and code[q] == "(":
                    q = self.ws(self.pairs[q] + 1, end)
                continue
            if w in ("unsafe", "async", "default", "safe"):
                q = self.ws(e, end)
                continue
            if w == "const":
                n2 = IDENT.match(code, self.ws(e, end))
                if n2 and n2.group() in ("fn", "unsafe", "async", "extern"):
                    q = self.ws(e, end)
                    continue
                return w, m.start(), e, 0
            if w == "extern":
                q2 = self.ws(e, end)
                n2 = IDENT.match(code, q2)
                if n2 and n2.group() == "crate":
                    return "extern crate", m.start(), e, 0
                if q2 < end and code[q2] == '"':
                    q2 = self.ws(code.index('"', q2 + 1) + 1, end)
                if q2 < end and code[q2] == "{":
                    return "extern{", m.start(), e, q2
                q = q2
                continue
            return w, m.start(), e, 0
        return None, 0, 0, 0

    def make(self, kind: str, name: str, prefix: str, first: int, attrs: list[tuple[int, int]],
             prev_end: int, sig_start: int, sig_end: int, end: int, open_: int | None) -> Item:
        spans = [(s, e) for (s, e, k) in self.doc_spans if k == "outer" and prev_end <= s < sig_start]
        for a, b in attrs:
            if DOC_ATTR.match(self.text[a:b]):
                spans.append((a, b))
        spans.sort()
        head = min([first] + [s for s, _ in spans])
        attr = attrs[0][0] if attrs else sig_start
        it = Item("rust", kind, name, prefix + name, head=head, attr=attr, sig_start=sig_start,
                  sig_end=sig_end, end=end, open=open_, docs=spans)
        it.doc_first = self.doc_first_line(spans)
        it.start_line, it.end_line = self.S.line(head), self.S.line(end - 1)
        return it

    def make_impl(self, first: int, attrs: list[tuple[int, int]], prev_end: int, sig_start: int,
                  kw_end: int, pos: int, sig_end: int, end: int, open_: int | None, prefix: str) -> Item:
        header = re.sub(r"\s+", " ", self.code[kw_end:pos]).strip()
        header = header[leading_generics_end(header):].strip()
        header = re.split(r"\swhere\b", " " + header, maxsplit=1)[0].strip()
        parts = re.split(r"\s+for\s+", header, maxsplit=1)
        trait = parts[0].strip() if len(parts) == 2 else ""
        ty = strip_angles(parts[-1]).strip()
        qname = f"impl {trait} for {ty}" if trait else f"impl {ty}"
        it = self.make("impl", qname, "", first, attrs, prev_end, sig_start, sig_end, end, open_)
        it.type_name = ty
        return it


# ---------------------------------------------------------------- C#

CS_MODIFIERS = {
    "public", "private", "protected", "internal", "static", "abstract", "sealed", "partial", "virtual",
    "override", "new", "readonly", "unsafe", "extern", "async", "volatile", "required", "file", "ref",
    "const", "fixed", "implicit", "explicit",
}
CS_TYPE_KW = {"class", "struct", "interface", "enum", "record"}
CS_AUTO_BODY = re.compile(r"(\s*(?:(?:private|protected|internal|public|readonly)\s+)*(?:get|set|init)\s*;)+\s*\Z")


def csharp_mask(src: str) -> tuple[str, list[tuple[int, int]]]:
    """The source with comments, string and char contents and preprocessor lines
    blanked (newlines and length kept), plus every `///` / `/** */` doc comment
    as (start, end)."""
    n = len(src)
    out = list(src)
    docs: list[tuple[int, int]] = []

    def blank(a: int, b: int) -> None:
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    def line_no(i: int) -> int:
        return src.count("\n", 0, i) + 1

    i = 0
    while i < n:
        c = src[i]
        if c == "/" and src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            if src.startswith("///", i) and not src.startswith("////", i):
                docs.append((i, j))
            blank(i, j)
            i = j
            continue
        if c == "/" and src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                raise ParseError(f"unterminated block comment at line {line_no(i)}")
            j += 2
            if src.startswith("/**", i) and not src.startswith("/***", i) and src[i:j] != "/**/":
                docs.append((i, j))
            blank(i, j)
            i = j
            continue
        if c == "#" and not src[src.rfind("\n", 0, i) + 1:i].strip():
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if c in "$@\"":
            k = i
            while k < n and src[k] in "$@":
                k += 1
            if k >= n or src[k] != '"':
                i += 1
                continue
            verbatim, interp = "@" in src[i:k], "$" in src[i:k]
            quotes = 1
            while src.startswith('"' * (quotes + 1), k):
                quotes += 1
            if quotes >= 3:  # raw string literal
                close = src.find('"' * quotes, k + quotes)
                if close < 0:
                    raise ParseError(f"unterminated raw string at line {line_no(i)}")
                blank(k + quotes, close)
                i = close + quotes
                continue
            if quotes == 2:  # the empty string ""
                i = k + 2
                continue
            j, depth = k + 1, 0
            while j < n:
                ch = src[j]
                if verbatim:
                    if ch == '"':
                        if src.startswith('""', j):
                            j += 2
                            continue
                        break
                elif ch == "\\":
                    j += 2
                    continue
                elif ch == '"' and depth == 0:
                    break
                elif interp and ch == "{":
                    if depth == 0 and src.startswith("{{", j):
                        j += 2
                        continue
                    depth += 1
                elif interp and ch == "}" and depth:
                    depth -= 1
                elif interp and ch == '"':  # a string inside an interpolation hole
                    j = src.find('"', j + 1)
                    if j < 0:
                        break
                j += 1
            if j >= n:
                raise ParseError(f"unterminated string at line {line_no(i)}")
            blank(k + 1, j)
            i = j + 1
            continue
        if c == "'":
            if i + 1 < n and src[i + 1] == "\\":
                j = src.find("'", i + 3)
                j = n if j < 0 else j
                blank(i + 1, j)
                i = j + 1
            elif i + 2 < n and src[i + 2] == "'":
                blank(i + 1, i + 2)
                i += 3
            else:
                i += 1
            continue
        i += 1
    return "".join(out), docs


class CSharpParser:
    """Types (class, struct, interface, record, enum; nested too), namespaces and
    members (methods, constructors, operators, indexers, properties, fields,
    constants, events, delegates) with their `///` doc comments. A line scanner on
    the masked source: brackets are paired, a member ends at its `{...}`, at `;`, or
    at the `;` after `=>` / `=`; angle brackets are never paired, so generics cannot
    confuse it. Overloads are named `Type.Method(int, string)` (parameter types) and
    stay reachable by the bare `Type.Method` only when it is unambiguous. Names are not
    qualified by namespace (a namespace is an item of its own)."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.S = Source(text)
        self.code, self.doc_spans = csharp_mask(text)
        self.pairs = pair_brackets(self.code)

    def ws(self, p: int, end: int) -> int:
        while p < end and self.code[p].isspace():
            p += 1
        return p

    def rtrim(self, p: int) -> int:
        while p > 0 and self.code[p - 1].isspace():
            p -= 1
        return p

    def skip_stmt(self, q: int, end: int) -> int:
        """Past the `;` that ends a statement, groups jumped."""
        code = self.code
        while q < end:
            if code[q] in "([{":
                q = self.pairs[q] + 1
            elif code[q] == ";":
                return q + 1
            else:
                q += 1
        raise ParseError(f"statement without ';' near line {self.S.line(min(q, len(code) - 1))}")

    def terminator(self, q: int, end: int) -> tuple[int, str]:
        """(position, '{' | ';' | '=>' | '=') of the token that ends a member header."""
        code = self.code
        while q < end:
            ch = code[q]
            if ch in "([":
                q = self.pairs[q] + 1
            elif ch in "{;":
                return q, ch
            elif ch == "=":
                if code.startswith("=>", q):
                    return q, "=>"
                if re.search(r"\boperator\s*[^\s\w(]*\Z", code[max(0, q - 24):q]) or code[q + 1:q + 2] == "=":
                    q += 2 if code[q + 1:q + 2] == "=" else 1  # `operator ==`, `operator >=`
                    continue
                return q, "="
            else:
                q += 1
        raise ParseError(f"member header without body or ';' at line {self.S.line(min(q, len(code) - 1))}")

    def collapse(self, a: int, b: int) -> str:
        """The header text with bracket groups folded to `()` / `[]` and generics dropped."""
        code, out, q = self.code, [], a
        while q < b:
            if code[q] in "([":
                out.append("()" if code[q] == "(" else "[]")
                q = self.pairs[q] + 1
            else:
                out.append(code[q])
                q += 1
        return re.sub(r"\s+", " ", strip_angles("".join(out))).strip()

    def params(self, open_: int) -> str:
        """`int, string` for the parameter group at `open_`: types only."""
        inner, depth, parts, cur = self.code[open_ + 1:self.pairs[open_]], 0, [], []
        for ch in inner:
            if ch in "<([{":
                depth += 1
            elif ch in ">)]}":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
        parts.append("".join(cur))
        types = []
        for prm in parts:
            prm = re.sub(r"\s+", " ", prm.split("=")[0]).strip()
            prm = re.sub(r"^(\[[^\]]*\]\s*)+", "", prm)
            if prm:
                types.append(prm.rsplit(" ", 1)[0] if " " in prm else prm)
        return ", ".join(types)

    def doc_text(self, spans: list[tuple[int, int]]) -> str:
        lines = []
        for a, b in spans:
            for ln in self.text[a:b].split("\n"):
                ln = re.sub(r"^(///|/\*\*|\*)", "", ln.strip())
                ln = re.sub(r"\*/\Z", "", ln)
                lines.append(re.sub(r"<[^>]*>", " ", ln))
        return next((re.sub(r"\s+", " ", ln).strip()[:100] for ln in lines if ln.strip()), "")

    def parse(self, start: int, end: int, prefix: str, owner: str = "") -> list[Item]:
        code = self.code
        items: list[Item] = []
        prev_end = start
        p = self.ws(start, end)
        while p < end:
            attrs: list[tuple[int, int]] = []
            q = p
            while q < end and code[q] == "[":
                attrs.append((q, self.pairs[q] + 1))
                q = self.ws(self.pairs[q] + 1, end)
            if q >= end:
                break
            first = attrs[0][0] if attrs else q
            sig_start = q
            pos, term = self.terminator(q, end)
            hdr = self.collapse(sig_start, pos)
            words = re.findall(r"[A-Za-z_]\w*", hdr)
            lead = 0
            while lead < len(words) and words[lead] in CS_MODIFIERS:
                lead += 1
            kw = words[lead] if lead < len(words) else ""
            is_const = "const" in words[:lead]
            if kw in ("using", "global", "extern") and term == ";":
                prev_end = pos + 1
                p = self.ws(pos + 1, end)
                continue
            kind, name, owner_next = "", "", ""
            open_: int | None = pos if term == "{" else None
            item_end = self.pairs[pos] + 1 if term == "{" else pos + 1
            sig_end = self.rtrim(pos) if term in ("{", "=>") else pos + 1
            if kw == "namespace":
                full = re.search(r"namespace\s+([\w.]+)", hdr)
                name = full.group(1) if full else ""
                if term == ";":  # file-scoped: the rest of the region is inside it
                    prev_end = pos + 1
                    p = self.ws(pos + 1, end)
                    continue
                kind = "namespace"
            elif kw in CS_TYPE_KW:
                kind = kw
                nxt = lead + 1
                if kw == "record" and nxt < len(words) and words[nxt] in ("struct", "class"):
                    nxt += 1
                name = words[nxt] if nxt < len(words) else ""
                owner_next = name
            elif kw == "delegate":
                kind = "delegate"
                m = re.search(r"([A-Za-z_]\w*)\s*\(\)", hdr)
                name = m.group(1) if m else ""
            elif kw == "event":
                kind = "event"
                name = (re.findall(r"[A-Za-z_][\w.]*", hdr.split(",")[0]) or [""])[-1]
            elif re.search(r"\bthis \[\]|\bthis\[\]", hdr) and "()" not in hdr.split("this")[0]:
                kind, name = "indexer", "this[]"
            elif "()" in hdr:
                m = re.search(r"\boperator\s*([^\s\w(]+|\w+)\s*\(\)", hdr)
                if m:
                    kind, name = "operator", "operator " + m.group(1)
                else:
                    m = re.search(r"(~?[A-Za-z_][\w.]*)\s*\(\)", hdr)
                    name = m.group(1) if m else ""
                    kind = "ctor" if name == owner and owner else "method"
                    if name.startswith("~"):
                        kind = "dtor"
            elif term in ("{", "=>"):
                kind = "property"
                name = (re.findall(r"[A-Za-z_][\w.]*", hdr) or [""])[-1]
            else:
                kind = "const" if is_const else "field"
                name = (re.findall(r"[A-Za-z_]\w*", hdr.split(",")[0]) or [""])[-1]
            if not name:
                raise ParseError(f"cannot name the member at line {self.S.line(sig_start)}")
            if term == "=>":
                item_end = self.skip_stmt(pos, end)
            elif term == "=":
                item_end = self.skip_stmt(pos, end)
                sig_end = item_end
            elif term == "{" and kind in ("property", "indexer", "event"):
                after = self.ws(item_end, end)
                if after < end and code[after] == "=" and not code.startswith("=>", after):
                    item_end = self.skip_stmt(after, end)  # `{ get; set; } = init;`
                    sig_end = item_end
            spans = [(s, e) for (s, e) in self.doc_spans if prev_end <= s < sig_start]
            head = min([first] + [s for s, _ in spans])
            it = Item("csharp", kind, name, prefix + name, head=head, attr=first, sig_start=sig_start,
                      sig_end=sig_end, end=item_end, open=open_, docs=spans)
            it.type_name = name
            it.doc_first = self.doc_text(spans)
            it.start_line, it.end_line = self.S.line(head), self.S.line(item_end - 1)
            if kind in ("method", "ctor", "operator", "dtor"):
                it.body_indent = self.params(code.index("(", sig_start, pos))  # parameter types: names overloads below
            if open_ is not None and (kind in CS_TYPE_KW and kind != "enum" or kind == "namespace"):
                it.children = self.parse(open_ + 1, self.pairs[open_], "" if kind == "namespace" else it.qname + ".", owner_next)
            items.append(it)
            prev_end = item_end
            p = self.ws(item_end, end)
        count: dict[tuple[str, str], int] = {}
        for it in items:
            if it.kind in ("method", "ctor", "operator", "indexer"):
                count[(it.kind, it.name)] = count.get((it.kind, it.name), 0) + 1
        for it in items:
            if count.get((it.kind, it.name), 0) > 1 and it.kind != "indexer":
                it.aliases.append(it.qname)
                it.qname = f"{it.qname}({it.body_indent})"
            it.aliases += [a.replace(".", "::") for a in it.aliases] + [it.qname.replace(".", "::")]
        return items


# ---------------------------------------------------------------- Python


def parse_python(text: str) -> list[Item]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise ParseError(f"python syntax error at line {exc.lineno}: {exc.msg}") from exc
    S = Source(text)
    lines = text.split("\n")

    def build(node: Any, prefix: str) -> Item:
        kind = "class" if isinstance(node, ast.ClassDef) else ("async def" if isinstance(node, ast.AsyncFunctionDef) else "def")
        first = min([d.lineno for d in node.decorator_list] + [node.lineno])
        body0 = node.body[0]
        if body0.lineno == node.lineno:
            header_end = node.lineno
        else:
            header_end = body0.lineno - 1
            while header_end > node.lineno and (not lines[header_end - 1].strip() or lines[header_end - 1].lstrip().startswith("#")):
                header_end -= 1
        it = Item("python", kind, node.name, prefix + node.name)
        it.head = it.attr = S.starts[first - 1]
        it.sig_start = S.starts[node.lineno - 1]
        it.sig_end = S.eol(header_end)
        it.end = S.eol(node.end_lineno)
        doc = ast.get_docstring(node, clean=False)
        if doc is not None:
            it.docs = [(S.starts[body0.lineno - 1], S.eol(body0.end_lineno))]
            it.doc_first = next((re.sub(r"\s+", " ", ln.strip())[:100] for ln in doc.split("\n") if ln.strip()), "")
        it.body_indent = re.match(r"[ \t]*", lines[body0.lineno - 1]).group()  # type: ignore[union-attr]
        it.start_line, it.end_line = first, node.end_lineno
        if kind == "class":
            it.children = collect(node.body, it.qname + ".")
        return it

    def collect(body: list[Any], prefix: str) -> list[Item]:
        out: list[Item] = []
        for st in body:
            if isinstance(st, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append(build(st, prefix))
            elif isinstance(st, (ast.If, ast.Try, ast.With)):
                for sub in (st.body, getattr(st, "orelse", []), getattr(st, "finalbody", [])):
                    out.extend(collect(sub, prefix))
        return out

    return collect(tree.body, "")


# ---------------------------------------------------------------- TypeScript and JavaScript
#
# Two parsers, one item model. With `typescript` resolvable from the file (a node_modules between the file and the
# repository root that holds the compiler's JavaScript API) and bun or node on PATH, scripts/ts_nav.mjs parses
# with the compiler, and `callers` asks its LanguageService (call hierarchy, the tsconfig nearest the defining file,
# path aliases included). Otherwise the scanner below runs and every output says so (TS_NOTE). JSDoc `/** */` is the
# doc comment and the contract.

TS_EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
TS_ENV = "CODE_NAV_TS"  # a typescript.js to use for every file (tests); `off` = never the compiler, the scanner only
JS_ENV = "CODE_NAV_JS"  # the JavaScript runtime command (default: bun, else node)
TS_HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ts_nav.mjs")
TS_FN_KINDS = ("function", "method", "constructor")
TS_NOTES: set[str] = set()  # the scanner fallback, said once at the end of the output
_REGEX_PREV = set("(,=:[!&|?{;+-*%<>~^")
_REGEX_KW = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "yield", "await", "instanceof"}
_TS_STMT_START = re.compile(r"(?:export|import|function|class|interface|type|enum|const|let|var|declare|abstract|async|namespace|module|default)\b|@")
_TS_CONT = set("=,(:[{|&+-*/?.<!%^~")  # a line ending in one of these goes on (`=>` too; a closing `>` does not)
_TS_NEXT_CONT = re.compile(r"[.?:|&+\-*/=<>,(\[`%^]|(?:as|satisfies|in|instanceof|extends|keyof)\b")
_TS_TYPE_PREV = set(":|&<,(=?[")
_TS_STMT_MODS = {"export", "default", "declare", "abstract", "async"}
_TS_MEMBER_MODS = {"public", "private", "protected", "static", "readonly", "abstract", "override", "declare", "accessor", "async"}
_TS_IDENT = re.compile(r"[A-Za-z_$][\w$]*")


def ts_mask(src: str) -> tuple[str, list[tuple[int, int]]]:
    """The source with comments, string, template and regex literal contents blanked (newlines and length kept),
    plus every `/** */` doc comment as (start, end). A quote with no closing quote on its line is text (JSX), not a
    string; a `/` starts a regex literal only where an operand is expected."""
    n = len(src)
    out = list(src)
    docs: list[tuple[int, int]] = []

    def blank(a: int, b: int) -> None:
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    def line_no(i: int) -> int:
        return src.count("\n", 0, i) + 1

    def quote_end(j: int) -> int:
        """Past the closing quote of the string that opens at j, or -1 when the line ends first."""
        q, k = src[j], j + 1
        while k < n:
            c = src[k]
            if c == "\\":
                k += 2
                continue
            if c == q:
                return k + 1
            if c == "\n":
                return -1
            k += 1
        return -1

    def tmpl_end(j: int) -> int:
        while j < n:
            c = src[j]
            if c == "\\":
                j += 2
                continue
            if c == "`":
                return j + 1
            if src.startswith("${", j):
                j = expr_end(j + 2)
                continue
            j += 1
        raise ParseError(f"unterminated template literal near line {line_no(min(j, n - 1))}")

    def regex_end(i: int, prev: int) -> int:
        """Past the regex literal (flags included) that starts at the `/` at i, or -1 when it is a division or a
        JSX closing tag. `prev` is the last significant character before it."""
        p = src[prev] if prev >= 0 else ""
        word = ""
        if p and (p.isalnum() or p in "_$"):
            k = prev
            while k >= 0 and (src[k].isalnum() or src[k] in "_$"):
                k -= 1
            word = src[k + 1:prev + 1]
        if p == "<" and prev == i - 1 or not (prev < 0 or p in _REGEX_PREV or word in _REGEX_KW):
            return -1
        k, cls = i + 1, False
        while k < n and src[k] != "\n":
            ch = src[k]
            if ch == "\\":
                k += 2
                continue
            if ch == "[":
                cls = True
            elif ch == "]":
                cls = False
            elif ch == "/" and not cls:
                break
            k += 1
        if k >= n or src[k] != "/":
            return -1
        k += 1
        while k < n and src[k].isalpha():
            k += 1
        return k

    def expr_end(j: int) -> int:
        depth = 0
        prev = j - 1
        while j < n:
            c = src[j]
            if c == "/" and not src.startswith("//", j) and not src.startswith("/*", j):
                e = regex_end(j, prev)
                if e > 0:
                    prev, j = e - 1, e
                    continue
            if not c.isspace():
                prev = j
            if c in "'\"":
                e = quote_end(j)
                j = e if e > 0 else j + 1
                continue
            if c == "`":
                j = tmpl_end(j + 1)
                continue
            if src.startswith("//", j):
                e = src.find("\n", j)
                j = n if e < 0 else e
                continue
            if src.startswith("/*", j):
                e = src.find("*/", j + 2)
                j = n if e < 0 else e + 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                if depth == 0:
                    return j + 1
                depth -= 1
            j += 1
        raise ParseError(f"unterminated template expression near line {line_no(min(j, n - 1))}")

    prev = -1  # last significant code character
    i = 0
    if src.startswith("#!"):
        i = src.find("\n")
        i = n if i < 0 else i
        blank(0, i)
    while i < n:
        c = src[i]
        if c == "/" and src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if c == "/" and src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                raise ParseError(f"unterminated block comment at line {line_no(i)}")
            j += 2
            if src.startswith("/**", i) and not src.startswith("/***", i) and src[i:j] != "/**/":
                docs.append((i, j))
            blank(i, j)
            i = j
            continue
        if c in "'\"":
            j = quote_end(i)
            if j < 0:  # JSX text such as `it's`
                prev = i
                i += 1
                continue
            blank(i + 1, j - 1)
            prev = j - 1
            i = j
            continue
        if c == "`":
            j = tmpl_end(i + 1)
            blank(i + 1, j - 1)
            prev = j - 1
            i = j
            continue
        if c == "/":
            k = regex_end(i, prev)
            if k > 0:
                blank(i, k)
                out[k - 1] = "0"  # an operand: a regex at a line end does not continue the statement
                prev = k - 1
                i = k
                continue
        if not c.isspace():
            prev = i
        i += 1
    return "".join(out), docs


def jsdoc_first(text: str, spans: list[tuple[int, int]]) -> str:
    for a, b in spans:
        for ln in text[a:b].split("\n"):
            ln = re.sub(r"^\s*(?:/\*\*|\*(?!/))?\s?", "", ln)
            ln = re.sub(r"\*/\s*$", "", ln).strip()
            if ln:
                return re.sub(r"\s+", " ", ln)[:100]
    return ""


def ts_merge_overloads(items: list[Item]) -> list[Item]:
    """Bodiless overload signatures and the implementation after them are one item; a getter and a setter of one
    name become `X.name:get` / `X.name:set`. The compiler path (ts_nav.mjs) applies the same rule."""
    out: list[Item] = []
    open_overload = False
    for it in items:
        prev = out[-1] if out else None
        if prev is not None and open_overload and prev.qname == it.qname and it.kind in TS_FN_KINDS:
            prev.end, prev.sig_end, prev.open = it.end, it.sig_end, it.open
            prev.docs = prev.docs + it.docs
            prev.end_line = it.end_line
            open_overload = it.open is None and it.sig_end >= it.end
            continue
        open_overload = it.kind in TS_FN_KINDS and it.open is None and it.sig_end >= it.end
        out.append(it)
    count: dict[str, int] = {}
    for it in out:
        if it.kind in ("get", "set"):
            count[it.qname] = count.get(it.qname, 0) + 1
    for it in out:
        if it.kind in ("get", "set") and count[it.qname] > 1:
            it.qname = f"{it.qname}:{it.kind}"
            it.aliases.append(it.qname)
    return out


class TsParser:
    """The self-contained TypeScript/JavaScript scanner: functions, classes and their members, interfaces and their
    members, types, enums, namespaces, `const`/`let`/`var` (an arrow function or function expression makes a
    `function`), re-exports and default exports, with their `/** */` docs. A statement without `;` ends at a line
    break before a line that starts a new declaration. Angle brackets are counted only in declaration headers, so a
    brace in a generic or a return type is never taken for a body."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.S = Source(text)
        self.code, self.doc_spans = ts_mask(text)
        self.pairs = pair_brackets(self.code)

    def ws(self, p: int, end: int) -> int:
        while p < end and self.code[p].isspace():
            p += 1
        return p

    def rtrim(self, p: int) -> int:
        while p > 0 and self.code[p - 1].isspace():
            p -= 1
        return p

    def boundary(self, q: int, end: int, member: bool) -> bool:
        """True when the line break at q ends the statement (or member) before it."""
        nxt = self.ws(q, end)
        if nxt >= end:
            return True
        before = self.rtrim(q)
        last = self.code[before - 1] if before > 0 else ""
        if (last in _TS_CONT or self.code.startswith("=>", before - 2)) and not self.code.startswith("++", before - 2) \
                and not self.code.startswith("--", before - 2):
            return False
        ch = self.code[nxt]
        if ch == "}":
            return True
        if member:
            return ch.isalpha() or ch in "_$#@['\"*"
        return not _TS_NEXT_CONT.match(self.code, nxt) or self.code.startswith("++", nxt) or self.code.startswith("--", nxt)

    def stmt_end(self, q: int, end: int, member: bool | str = False) -> int:
        """Past the end of the statement (or member) from q. `member == "iface"`: an interface or type-literal member,
        which a `,` outside angle brackets ends too."""
        code, angle = self.code, 0
        while q < end:
            ch = code[q]
            if ch in "([{":
                q = self.pairs[q] + 1
                continue
            if member == "iface" and ch == "<":
                angle += 1
            elif member == "iface" and ch == ">" and angle and code[q - 1] != "=":
                angle -= 1
            if ch == ";" or (member == "iface" and ch == "," and not angle):
                return q + 1
            if ch == "\n" and self.boundary(q, end, member):
                return self.rtrim(q)
            q += 1
        return self.rtrim(end)

    def find_body(self, q: int, end: int, member: bool | str, arrow_ok: bool) -> tuple[int, str]:
        """(position, '{' | ';' | 'nl' | 'end') of what ends a declaration header from q."""
        code, angle = self.code, 0
        while q < end:
            ch = code[q]
            if ch == "<":
                angle += 1
            elif ch == ">" and code[q - 1] != "=" and angle:
                angle -= 1
            elif ch in "([":
                q = self.pairs[q] + 1
                continue
            elif ch == "{":
                b = self.rtrim(q)
                p = code[b - 1] if b else ""
                arrow = p == ">" and b >= 2 and code[b - 2] == "="
                if angle or (p in _TS_TYPE_PREV and not arrow) or (arrow and not arrow_ok) or re.search(r"\b(?:keyof|typeof|as|is|in)\Z", code[max(0, b - 8):b]):
                    q = self.pairs[q] + 1
                    continue
                return q, "{"
            elif ch == ";" or (member == "iface" and ch == "," and not angle):
                return q, ";"
            elif ch == "}":
                return q, "end"
            elif ch == "\n" and not angle and self.boundary(q, end, member):
                return q, "nl"
            q += 1
        return end, "end"

    def make(self, kind: str, name: str, prefix: str, attr: int, prev_end: int, sig_start: int, sig_end: int,
             end: int, open_: int | None) -> Item:
        spans = [(s, e) for (s, e) in self.doc_spans if prev_end <= s < attr]
        head = min([attr] + [s for s, _ in spans])
        it = Item("typescript", kind, name, prefix + name, head=head, attr=attr, sig_start=sig_start,
                  sig_end=sig_end, end=end, open=open_, docs=spans)
        it.doc_first = jsdoc_first(self.text, spans)
        it.start_line, it.end_line = self.S.line(head), self.S.line(max(end - 1, head))
        return it

    def decorators(self, p: int, end: int) -> int:
        code = self.code
        while p < end and code[p] == "@":
            m = re.compile(r"@[\w$.]+").match(code, p)
            if not m:
                break
            p = self.ws(m.end(), end)
            if p < end and code[p] == "(":
                p = self.ws(self.pairs[p] + 1, end)
        return p

    def arrow(self, q: int, end: int, member: bool = False) -> tuple[int, int, int | None] | None:
        """For an initializer at q: (sig_end, item_end, open) when it is an arrow function or a function expression."""
        code = self.code
        q = self.ws(q, end)
        while code.startswith("(", q) and q in self.pairs and not re.match(r"\s*=>", code[self.pairs[q] + 1:self.pairs[q] + 40]) \
                and re.match(r"\(\s*(?:async\b|function\b|\()", code[q:q + 40]):
            if re.match(r"\s*[(.`]", code[self.pairs[q] + 1:self.pairs[q] + 40]):
                return None  # called at once (an IIFE): the value is its result, not a function
            q = self.ws(q + 1, end)  # a parenthesised function
        m = _TS_IDENT.match(code, q)
        if m and m.group() == "async":
            q = self.ws(m.end(), end)
            m = _TS_IDENT.match(code, q)
        if m and m.group() == "function":
            pos, term = self.find_body(m.end(), end, False, False)
            if term != "{":
                return None
            close = self.pairs[pos] + 1
            return self.rtrim(pos), self.stmt_end(close, end, member), pos
        if q < end and code[q] == "<":
            depth = 0
            while q < end:
                depth += {"<": 1, ">": -1}.get(code[q], 0)
                q += 1
                if depth == 0:
                    break
            q = self.ws(q, end)
        if q < end and code[q] == "(":
            q = self.ws(self.pairs[q] + 1, end)
        elif m and m.group() not in ("function",) and q == m.start():
            q = self.ws(m.end(), end)
        else:
            return None
        if q < end and code[q] == ":":  # the return type, through `=>` at depth 0
            k = q + 1
            while k < end and not code.startswith("=>", k):
                if code[k] in "([{":
                    k = self.pairs[k] + 1
                    continue
                if code[k] in ";\n" and code[k] == ";":
                    return None
                k += 1
            q = k
        if not code.startswith("=>", q):
            return None
        body = self.ws(q + 2, end)
        if body < end and code[body] == "{":
            close = self.pairs[body] + 1
            return self.rtrim(body), self.stmt_end(close, end, member), body
        return q + 2, self.stmt_end(body, end, member), None

    def declarators(self, q: int, end: int) -> list[tuple[str, int, int]]:
        """(name, start, end) of each declarator of `const a = 1, b = 2` from the first name at q."""
        code, out, angle, init, start = self.code, [], 0, False, q
        while q <= end:
            ch = code[q] if q < end else ","
            if q < end and ch in "([{":
                q = self.pairs[q] + 1
                continue
            if ch == "=" and not code.startswith("=>", q) and not code.startswith("==", q):
                init = True
            elif ch == "<" and (not init or (code[q - 1].isalnum() or code[q - 1] in "_$")):
                angle += 1  # a type annotation, or generic arguments (`satisfies Record<K, V>`, `f<A, B>()`)
            elif ch == ">" and angle and code[q - 1] != "=":
                angle -= 1
            elif ch == "," and not angle:
                m = _TS_IDENT.match(code, start)
                stop = self.rtrim(q)
                if stop > start and code[stop - 1] == ";":
                    stop -= 1
                if m:
                    out.append((m.group(), start, stop))
                start, init = self.ws(q + 1, end), False
            q += 1
        return out

    def parse(self, start: int, end: int, prefix: str) -> list[Item]:
        code = self.code
        items: list[Item] = []
        prev_end = start
        p = self.ws(start, end)
        while p < end:
            if code[p] == ";":
                prev_end = p + 1
                p = self.ws(p + 1, end)
                continue
            attr = p
            p = self.decorators(p, end)
            sig_start = p
            words: list[str] = []
            q = p
            after_default = -1
            while True:
                m = _TS_IDENT.match(code, q)
                if not m or m.group() not in _TS_STMT_MODS:
                    break
                if m.group() in ("async", "abstract") and not re.match(r"\s+(?:function|class)\b", code[m.end():m.end() + 20]):
                    break  # `async` of an arrow function, not a modifier
                words.append(m.group())
                q = self.ws(m.end(), end)
                if m.group() == "default":
                    after_default = q
            m = _TS_IDENT.match(code, q)
            kw = m.group() if m else ""
            kw_end = m.end() if m else q
            item_end = 0
            new: list[Item] = []
            if "export" in words and "default" not in words and (code[q:q + 1] in ("{", "*") or (kw == "type" and code[self.ws(kw_end, end):self.ws(kw_end, end) + 1] in ("{", "*"))):
                item_end = self.stmt_end(q, end)
                inner = q if code[q] in "{*" else self.ws(kw_end, end)
                if code[inner] == "{":
                    for part in code[inner + 1:self.pairs[inner]].split(","):
                        names = _TS_IDENT.findall(part)
                        names = [x for x in names if x != "type"]
                        if names:
                            new.append(self.make("re-export", names[-1], prefix, attr, prev_end, sig_start, item_end, item_end, None))
                else:
                    ns = re.match(r"\*\s*as\s+([\w$]+)", code[inner:item_end])
                    src = re.search(r"\bfrom\s*(['\"].*?['\"])", self.text[inner:item_end])
                    name = ns.group(1) if ns else "*" + (f" from {src.group(1)}" if src else "")
                    new.append(self.make("re-export", name, prefix, attr, prev_end, sig_start, item_end, item_end, None))
            elif "export" in words and code[q:q + 1] == "=" or ("default" in words and kw not in ("function", "class", "interface", "enum")):
                q2 = self.ws(q + 1, end) if code[q:q + 1] == "=" else after_default
                fn = self.arrow(q2, end)
                if fn:
                    sig_end, item_end, open_ = fn
                    new.append(self.make("function", "default", prefix, attr, prev_end, sig_start, sig_end, item_end, open_))
                else:
                    item_end = self.stmt_end(q2, end)
                    new.append(self.make("default", "default", prefix, attr, prev_end, sig_start, item_end, item_end, None))
            elif kw == "function":
                q2 = self.ws(kw_end, end)
                if code[q2:q2 + 1] == "*":
                    q2 = self.ws(q2 + 1, end)
                nm = _TS_IDENT.match(code, q2)
                name = nm.group() if nm else "default"
                pos, term = self.find_body(nm.end() if nm else q2, end, False, False)
                if term == "{":
                    item_end = self.pairs[pos] + 1
                    new.append(self.make("function", name, prefix, attr, prev_end, sig_start, self.rtrim(pos), item_end, pos))
                else:
                    item_end = pos + 1 if term == ";" else self.rtrim(pos)
                    new.append(self.make("function", name, prefix, attr, prev_end, sig_start, item_end, item_end, None))
            elif kw in ("class", "interface") or (kw == "enum") or (kw == "const" and _TS_IDENT.match(code, self.ws(kw_end, end)) and _TS_IDENT.match(code, self.ws(kw_end, end)).group() == "enum"):
                if kw == "const":
                    kw_end = self.ws(kw_end, end) + 4
                    kw = "enum"
                nm = _TS_IDENT.match(code, self.ws(kw_end, end))
                name = nm.group() if nm and nm.group() not in ("extends", "implements") else "default"
                pos, term = self.find_body(nm.end() if nm else kw_end, end, False, False)
                if term != "{":
                    raise ParseError(f"{kw} {name} without a body at line {self.S.line(sig_start)}")
                item_end = self.pairs[pos] + 1
                it = self.make(kw, name, prefix, attr, prev_end, sig_start, self.rtrim(pos), item_end, pos)
                if kw != "enum":
                    it.children = self.members(pos + 1, self.pairs[pos], it.qname + ".", iface=kw == "interface")
                new.append(it)
            elif kw in ("namespace", "module", "global") and (kw == "global" or re.match(r"\s+[\w$'\"]", code[kw_end:kw_end + 2]) or code[self.ws(kw_end, end)] in "'\""):
                pos, term = self.find_body(kw_end, end, False, False)
                raw = re.sub(r"\s+", "", self.text[kw_end:self.rtrim(pos)]) if kw != "global" else "global"
                name = raw.strip("'\"") or kw
                if term == "{":
                    item_end = self.pairs[pos] + 1
                    it = self.make("namespace", name, prefix, attr, prev_end, sig_start, self.rtrim(pos), item_end, pos)
                    it.children = self.parse(pos + 1, self.pairs[pos], it.qname + ".")
                else:
                    item_end = pos + 1 if term == ";" else self.rtrim(pos)
                    it = self.make("namespace", name, prefix, attr, prev_end, sig_start, item_end, item_end, None)
                new.append(it)
            elif kw == "type" and re.match(r"\s+[A-Za-z_$][\w$]*\s*(?:<|=)", code[kw_end:kw_end + 200]):
                nm = _TS_IDENT.match(code, self.ws(kw_end, end))
                item_end = self.stmt_end(nm.end(), end)
                new.append(self.make("type", nm.group(), prefix, attr, prev_end, sig_start, item_end, item_end, None))
            elif kw in ("const", "let", "var"):
                nm = _TS_IDENT.match(code, self.ws(kw_end, end))
                if not nm:
                    item_end = self.stmt_end(kw_end, end)
                else:
                    q2 = self.ws(nm.end(), end)
                    if "\n" in code[nm.end():q2] and code[q2:q2 + 1] not in (":", "=", "!"):
                        q2 = nm.end()  # `let x` alone on its line
                    if code[q2:q2 + 1] == "!":
                        q2 = self.ws(q2 + 1, end)
                    if code[q2:q2 + 1] == ":":  # a type annotation, through `=` at depth 0
                        k = q2 + 1
                        while k < end and code[k] not in "=;" or (k < end and code.startswith("=>", k)):
                            if code[k] in "([{":
                                k = self.pairs[k] + 1
                                continue
                            if code[k] == "\n" and self.boundary(k, end, False):
                                break
                            k += 1
                        q2 = k
                    fn = self.arrow(q2 + 1, end) if code[q2:q2 + 1] == "=" else None
                    if fn:
                        sig_end, item_end, open_ = fn
                        new.append(self.make("function", nm.group(), prefix, attr, prev_end, sig_start, sig_end, item_end, open_))
                    else:
                        item_end = self.stmt_end(q2, end)
                        decls = self.declarators(nm.start(), item_end)
                        if len(decls) == 1:
                            new.append(self.make(kw, nm.group(), prefix, attr, prev_end, sig_start, item_end, item_end, None))
                        for name, a_, b_ in decls if len(decls) > 1 else []:
                            new.append(self.make(kw, name, prefix, attr, prev_end, a_, b_, b_, None))
            else:
                item_end = self.stmt_end(q, end)
                if item_end <= p:
                    item_end = p + 1
            items.extend(new)
            prev_end = item_end
            p = self.ws(item_end, end)
        return ts_merge_overloads(items)

    def members(self, start: int, end: int, prefix: str, iface: bool = False) -> list[Item]:
        """The members of a class or interface body."""
        code = self.code
        mem: bool | str = "iface" if iface else True
        items: list[Item] = []
        prev_end = start
        p = self.ws(start, end)
        while p < end:
            if code[p] in ";,":
                prev_end = p + 1
                p = self.ws(p + 1, end)
                continue
            attr = p
            p = self.decorators(p, end)
            sig_start = p
            kind = ""
            while True:
                m = _TS_IDENT.match(code, p)
                if not m:
                    break
                nxt = self.ws(m.end(), end)
                follows = nxt < end and (code[nxt].isalpha() or code[nxt] in "_$#['\"*")
                if m.group() in _TS_MEMBER_MODS and follows:
                    p = nxt
                    continue
                if m.group() in ("get", "set") and follows:
                    kind = m.group()
                    p = nxt
                break
            if code[p:p + 1] == "*":
                p = self.ws(p + 1, end)
            if code[p:p + 1] == "[":
                inner = code[p + 1:self.pairs[p]]
                if re.match(r"\s*[\w$]+\s*:", inner):
                    item_end = self.stmt_end(p, end, member=mem)
                    items.append(self.make("index", "[index]", prefix, attr, prev_end, sig_start, item_end, item_end, None))
                    prev_end, p = item_end, self.ws(item_end, end)
                    continue
                name = re.sub(r"\s+", "", self.text[p:self.pairs[p] + 1])
                q = self.pairs[p] + 1
            elif code[p:p + 1] in ("(", "<") or (code.startswith("new", p) and code[self.ws(p + 3, end):self.ws(p + 3, end) + 1] in "(<"):
                name, q, kind = "()", p if code[p] in "(<" else p + 3, "call"
            elif code[p:p + 1] in "'\"":
                close = self.text.index(code[p], p + 1)
                name, q = self.text[p + 1:close], close + 1
            else:
                m = re.compile(r"#?[\w$]+").match(code, p)
                if not m:
                    item_end = self.stmt_end(p, end, member=mem)
                    prev_end, p = item_end, self.ws(max(item_end, p + 1), end)
                    continue
                name, q = m.group(), m.end()
            q = self.ws(q, end)
            if code[q:q + 1] in "?!":
                q = self.ws(q + 1, end)
            if code[q:q + 1] in ("(", "<"):
                kind = kind or ("constructor" if name == "constructor" else "method")
                pos, term = self.find_body(q, end, mem, False)
                if term == "{":
                    item_end = self.pairs[pos] + 1
                    it = self.make(kind if kind != "call" else "call", name, prefix, attr, prev_end, sig_start, self.rtrim(pos), item_end, pos)
                else:
                    item_end = pos + 1 if term == ";" else self.rtrim(pos)
                    if term == "end":
                        item_end = self.rtrim(pos)
                    it = self.make(kind, name, prefix, attr, prev_end, sig_start, item_end, item_end, None)
            else:
                fn = None
                if code[q:q + 1] == ":":
                    k = q + 1
                    while k < end and code[k] not in "=;,}" or (k < end and code.startswith("=>", k)):
                        if code[k] in "([{":
                            k = self.pairs[k] + 1
                            continue
                        if code[k] == "\n" and self.boundary(k, end, mem):
                            break
                        k += 1
                    q = k
                if code[q:q + 1] == "=" and not code.startswith("=>", q):
                    fn = self.arrow(q + 1, end, True)
                if fn:
                    sig_end, item_end, open_ = fn
                    it = self.make("method", name, prefix, attr, prev_end, sig_start, sig_end, item_end, open_)
                else:
                    item_end = self.stmt_end(q, end, member=mem)
                    it = self.make("property", name, prefix, attr, prev_end, sig_start, item_end, item_end, None)
            items.append(it)
            prev_end = item_end
            p = self.ws(max(item_end, p + 1), end)
        return ts_merge_overloads(items)


def _ts_runtime() -> list[str] | None:
    override = os.environ.get(JS_ENV)
    if override:
        return shlex.split(override)
    for exe in ("bun", "node"):
        found = shutil.which(exe)
        if found:
            return [found]
    return None


def _repo_top(path: str) -> str:
    d = os.path.dirname(os.path.abspath(path))
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        up = os.path.dirname(d)
        if up == d:
            return d
        d = up


def ts_module_for(path: str) -> tuple[str | None, str]:
    """(typescript.js, '') for the compiler that serves `path`, or (None, why not). Searched: CODE_NAV_TS, then
    `node_modules/typescript` in every directory from the file's up to the repository root, then the root's pnpm
    store (`node_modules/.pnpm/node_modules/typescript`, then the newest `node_modules/.pnpm/typescript@*`). A
    typescript without a JavaScript API (7.x, the native compiler) does not count."""
    env = os.environ.get(TS_ENV, "")
    if env == "off":
        return None, f"{TS_ENV}=off"
    if env:
        return (env, "") if os.path.isfile(env) else (None, f"{TS_ENV}={env} is not a file")
    top = _repo_top(path)
    d = os.path.dirname(os.path.abspath(path))
    cands = []
    while True:
        cands.append(os.path.join(d, "node_modules", "typescript", "lib", "typescript.js"))
        if d == top or os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    cands.append(os.path.join(top, "node_modules", ".pnpm", "node_modules", "typescript", "lib", "typescript.js"))
    store = os.path.join(top, "node_modules", ".pnpm")
    try:  # pnpm's store at the root: the newest typescript there that still has the JavaScript API
        vers = [n for n in os.listdir(store) if n.startswith("typescript@")]
    except OSError:
        vers = []
    key = lambda n: [int(x) if x.isdigit() else 0 for x in re.split(r"[.@_-]", n.split("@", 1)[1])[:3]]  # noqa: E731
    cands += [os.path.join(store, n, "node_modules", "typescript", "lib", "typescript.js") for n in sorted(vers, key=key, reverse=True)]
    for c in cands:
        if os.path.isfile(c):
            return c, ""
    return None, f"no typescript with a JavaScript API in a node_modules between {os.path.dirname(os.path.abspath(path))} and {top}"


def ts_call(req: dict, timeout: float) -> dict:
    """Run scripts/ts_nav.mjs with one request; raises Unusable on any failure (the caller falls back)."""
    import json
    import subprocess
    rt = _ts_runtime()
    if rt is None:
        raise Unusable("neither bun nor node is on PATH")
    try:
        p = subprocess.run(rt + [TS_HELPER], input=json.dumps(req), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise Unusable(f"the TypeScript compiler timed out after {timeout:g} s") from exc
    except OSError as exc:
        raise Unusable(f"cannot start {rt[0]}: {exc}") from exc
    if p.returncode != 0:
        raise Unusable(f"ts_nav.mjs failed: {(p.stderr or p.stdout).strip()[-300:]}")
    try:
        return json.loads(p.stdout)
    except ValueError as exc:
        raise Unusable("ts_nav.mjs printed no JSON") from exc


class _Utf16:
    """UTF-16 offsets (the compiler's) to Python string indexes."""

    def __init__(self, text: str) -> None:
        self.wide = [i for i, ch in enumerate(text) if ord(ch) > 0xFFFF]

    def __call__(self, off: int | None) -> int | None:
        if off is None or not self.wide:
            return off
        idx, k = off, 0
        while k < len(self.wide) and self.wide[k] < idx:
            k += 1
            idx = off - k
        return idx


def ts_items_from(data: list[dict], text: str) -> list[Item]:
    S = Source(text)
    conv = _Utf16(text)

    def build(d: dict) -> Item:
        it = Item("typescript", d["kind"], d["name"], d["qname"], head=conv(d["head"]), attr=conv(d["attr"]),
                  sig_start=conv(d["sig_start"]), sig_end=conv(d["sig_end"]), end=conv(d["end"]), open=conv(d["open"]),
                  docs=[(conv(a), conv(b)) for a, b in d["docs"]], aliases=list(d.get("aliases", [])))
        it.doc_first = jsdoc_first(text, it.docs)
        it.start_line, it.end_line = S.line(it.head), S.line(max(it.end - 1, it.head))
        it.children = [build(c) for c in d.get("children", [])]
        return it

    return [build(d) for d in data]


_TS_CACHE: dict[str, list[dict]] = {}  # path -> the compiler's items, filled by ts_prime
_TS_STAMP: dict[str, tuple[int, int]] = {}  # path -> (mtime_ns, size) the items were parsed at


def _stamp(fp: str) -> tuple[int, int]:
    try:
        st = os.stat(fp)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return 0, -1


def _cached(fp: str) -> bool:
    if fp in _TS_CACHE and _TS_STAMP.get(fp) != _stamp(fp):
        del _TS_CACHE[fp]
    return fp in _TS_CACHE


def _store(fp: str, items: list[dict]) -> None:
    _TS_CACHE[fp] = items
    _TS_STAMP[fp] = _stamp(fp)


def ts_prime(paths) -> None:
    """Parse many TypeScript files with the compiler in one call per typescript module (find, search and callers
    open many files); files with no compiler are left to the scanner."""
    groups: dict[str, list[str]] = {}
    for fp in paths:
        if not fp.lower().endswith(TS_EXTS) or _cached(os.path.abspath(fp)):
            continue
        mod, _ = ts_module_for(fp)
        if mod:
            groups.setdefault(mod, []).append(os.path.abspath(fp))
    for mod, files in groups.items():
        try:
            res = ts_call({"op": "parse", "ts": mod, "files": files}, timeout=60 + len(files) / 20)
        except Unusable:
            continue
        for fp, r in res.get("files", {}).items():
            if "items" in r:
                _store(fp, r["items"])


def parse_ts(path: str, text: str) -> tuple[Source, list[Item]]:
    """The compiler's items when typescript serves the file, else the scanner's (and a note)."""
    absf = os.path.abspath(path)
    if not _cached(absf):
        mod, why = ts_module_for(path)
        if mod:
            try:
                res = ts_call({"op": "parse", "ts": mod, "files": [absf]}, timeout=60)
                r = res.get("files", {}).get(absf, {})
                if "items" in r:
                    _store(absf, r["items"])
                else:
                    why = r.get("error", "the compiler returned nothing")
            except Unusable as exc:
                why = str(exc)
        if absf not in _TS_CACHE:
            TS_NOTES.add(why)
            p = TsParser(text)
            return p.S, p.parse(0, len(text), "")
    return Source(text), ts_items_from(_TS_CACHE[absf], text)


def ts_syntax_errors(path: str, text: str) -> list[str]:
    """Syntax errors of a TypeScript text: the compiler's when it serves the file, else the scanner's."""
    mod, _ = ts_module_for(path)
    if mod:
        try:
            return ts_call({"op": "check", "ts": mod, "file": os.path.abspath(path), "text": text}, timeout=60).get("errors", [])
        except Unusable:
            pass
    try:
        TsParser(text).parse(0, len(text), "")
    except ParseError as exc:
        return [str(exc)]
    return []


def contract_ts(it: Item, S: Source) -> str:
    """A class, namespace: header + each member's docs and signature; a function, method or accessor: docs +
    signature(s) with a block body as `{ … }` and an expression body as `…`. Interfaces, types, enums, consts and
    properties stay whole."""
    text, ls = S.text, S.head_start
    if it.open is not None and it.kind in ("class", "namespace"):
        indent = S.indent_of(it.head)
        head = text[ls(it.head):it.sig_end] + " {"
        if not it.children:
            return head + " }"
        return "\n".join([head] + [contract(ch, S) for ch in it.children] + [indent + "}"])
    if it.kind in ("function", "method", "constructor", "get", "set", "call"):
        if it.open is not None:
            return text[ls(it.head):it.sig_end] + " { … }"
        if it.sig_end < it.end and text[it.sig_end:it.end].strip(" ;\n") != "":
            return text[ls(it.head):it.sig_end] + " …"
    return text[ls(it.head):it.end]


# ---------------------------------------------------------------- Markdown

HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def md_headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(0-based line, level, title) of every ATX heading outside a fence or front matter."""
    out: list[tuple[int, int, str]] = []
    i = 0
    if lines and lines[0].rstrip() == "---":
        for j in range(1, len(lines)):
            if lines[j].rstrip() in ("---", "..."):
                i = j + 1
                break
    fence: tuple[str, int] | None = None
    while i < len(lines):
        raw = lines[i].rstrip("\r")
        m = FENCE_RE.match(raw)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1] and not raw.strip().strip(fence[0]):
                fence = None
        elif m:
            fence = (m.group(1)[0], len(m.group(1)))
        else:
            h = HEADING_RE.match(raw)
            if h and h.group(2).strip():
                out.append((i, len(h.group(1)), h.group(2).strip()))
        i += 1
    return out


def parse_markdown(text: str) -> list[Item]:
    S = Source(text)
    lines = text.split("\n")
    heads = md_headings(lines)
    items: list[Item] = []
    for idx, (ln, level, title) in enumerate(heads):
        end = len(lines) - 1
        for ln2, lv2, _ in heads[idx + 1:]:
            if lv2 <= level:
                end = ln2 - 1
                break
        while end > ln and not lines[end].strip():
            end -= 1
        it = Item("md", f"h{level}", title, title, level=level)
        it.head = it.attr = it.sig_start = S.starts[ln]
        it.end = it.sig_end = S.eol(end + 1)
        it.start_line, it.end_line = ln + 1, end + 1
        items.append(it)
    return items


# ---------------------------------------------------------------- loading and matching


def load(path: str) -> tuple[str, Source, list[Item]]:
    ext = os.path.splitext(path)[1].lower()
    lang = {".rs": "rust", ".py": "python", ".cs": "csharp", ".md": "md", ".markdown": "md",
            **{e: "typescript" for e in TS_EXTS}}.get(ext)
    if lang is None:
        raise Unusable(f"unsupported file type {ext or '(none)'!r} for {path} (supported: .rs .py .cs {' '.join(TS_EXTS)} .md)")
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise Unusable(f"cannot read {path}: {exc}") from exc
    if lang == "rust":
        parser = RustParser(text)
        return lang, parser.S, parser.parse(0, len(text), "")
    if lang == "python":
        return lang, Source(text), parse_python(text)
    if lang == "csharp":
        cs = CSharpParser(text)
        return lang, cs.S, cs.parse(0, len(text), "")
    if lang == "typescript":
        S, items = parse_ts(path, text)
        return lang, S, items
    return lang, Source(text), parse_markdown(text)


def candidates(flat: list[tuple[Item, int]], symbol: str) -> list[Item]:
    exact = [it for it, _ in flat if symbol == it.qname or symbol in it.aliases]
    if exact:
        return exact
    return [it for it, _ in flat if it.qname.endswith("::" + symbol) or it.qname.endswith("." + symbol)]


def emit(text: str, max_chars: int) -> None:
    text = text.rstrip("\n")
    if max_chars and len(text) > max_chars:
        cut = text[:max_chars]
        nl = cut.rfind("\n")
        if nl > max_chars // 2:
            cut = cut[:nl]
        text = cut.rstrip() + f"\n(truncated: {len(text) - len(cut)} more chars — narrow the request)"
    sys.stdout.write(text + "\n")


def err(msg: str) -> None:
    sys.stderr.write(f"code_nav: {msg}\n")


def label(it: Item) -> str:
    return it.qname if it.kind == "impl" else f"{it.kind} {it.qname}"


def row(it: Item, depth: int = 0) -> str:
    doc = f"  — {it.doc_first}" if it.doc_first else ""
    return f"{it.start_line}-{it.end_line}  {'  ' * depth}{label(it)}{doc}"


# ---------------------------------------------------------------- rendering


def render(it: Item, mode: str, S: Source) -> str:
    text = S.text
    ls = S.head_start
    if mode == "full":
        return text[ls(it.head):it.end]
    if mode == "doc":
        if not it.docs:
            return "(no doc comment)"
        return textwrap.dedent("\n".join(text[ls(s):e] for s, e in it.docs))
    if mode == "signature":
        return textwrap.dedent(text[ls(it.sig_start):it.sig_end])
    return contract(it, S)


def contract(it: Item, S: Source) -> str:
    text, ls = S.text, S.head_start
    if it.lang == "python":
        head = text[ls(it.head):it.sig_end]
        if it.sig_end >= it.end:  # a one-line def
            return head
        parts = [head]
        if it.docs:
            parts.append(text[ls(it.docs[0][0]):it.docs[0][1]])
        if it.kind == "class" and it.children:
            parts.extend(contract(ch, S) for ch in it.children)
        else:
            parts.append(it.body_indent + "…")
        return "\n".join(parts)
    if it.lang == "csharp":
        return contract_csharp(it, S)
    if it.lang == "typescript":
        return contract_ts(it, S)
    if it.kind in ("impl", "trait", "mod") and it.open is not None:
        indent = S.indent_of(it.head)
        head = text[ls(it.head):it.sig_end] + " {"
        if not it.children:
            return head + " }"
        return "\n".join([head] + [contract(ch, S) for ch in it.children] + [indent + "}"])
    if it.kind in ("fn", "macro_rules") and it.open is not None:
        return text[ls(it.head):it.sig_end] + " { … }"
    return text[ls(it.head):it.end]


def contract_csharp(it: Item, S: Source) -> str:
    """A C# type or namespace: its header and each member's docs + signature; a member:
    docs + signature with a block body as `{ … }` and an expression body as `=> …;`.
    Enums, delegates, fields, constants and auto-properties stay whole."""
    text, ls = S.text, S.head_start
    if it.open is not None and (it.kind in ("class", "struct", "interface", "record", "namespace")):
        indent = S.indent_of(it.head)
        head = text[ls(it.head):it.sig_end] + " {"
        if not it.children:
            return head + " }"
        return "\n".join([head] + [contract(ch, S) for ch in it.children] + [indent + "}"])
    if it.kind in ("method", "ctor", "dtor", "operator", "indexer", "property", "event"):
        if it.open is not None:
            if it.kind in ("property", "indexer") and CS_AUTO_BODY.match(text[it.open + 1:].split("}", 1)[0]):
                return text[ls(it.head):it.end]
            return text[ls(it.head):it.sig_end] + " { … }"
        if text[it.sig_end:it.end].lstrip().startswith("=>"):
            return text[ls(it.head):it.sig_end] + " => …;"
    return text[ls(it.head):it.end]


# ---------------------------------------------------------------- the repository profile
#
# `nav.structural` (outline, find, callers, search, replace; item in full, signature and members mode) and
# `nav.contract` (item in contract and doc mode: everywhere, surface, off) come from the repository profile of the
# file or root asked about (scripts/repo_profile.py). Refusals exit 3. With no profile file the defaults apply:
# everything on, as before the profile existed.

EXIT_PROFILE = 3
CONTRACT_MODES = ("contract", "doc")


class ProfileRefusal(Exception):
    """A request the repository profile turns off: exit 3."""


def nav_profile(where: str) -> dict:
    """The `nav` section of the profile that governs `where` (a file or a directory)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import repo_profile  # noqa: E402
    d = where if os.path.isdir(where) else os.path.dirname(os.path.abspath(where)) or "."
    try:
        return repo_profile.load(d)["nav"]
    except repo_profile.ProfileError as exc:
        raise Unusable(f"the repository profile does not load: {exc}") from exc


def gate_structural(where: str, what: str) -> None:
    if not nav_profile(where)["structural"]:
        raise ProfileRefusal(f"{what} is off in this repository (repository profile: nav.structural is false)")


def gate_contract(path: str, symbol: str, mode: str) -> None:
    policy = nav_profile(path)["contract"]
    if policy == "off":
        raise ProfileRefusal(f"no contract here: this repository's profile turns contract reads off (nav.contract: off); "
                             f"read the code: code_item mode full or signature for {symbol}")
    if policy == "surface":
        import contract_surface  # noqa: E402  (imports this module; loaded only here)
        r = contract_surface.on_surface(path, symbol)
        if not r["on"]:
            where = f"the contract surface of {r['dossier']}" if r["dossier"] else "a build's contract surface (no dossier is being built here)"
            raise ProfileRefusal(f"no contract here: this repository keeps no doc comments outside the build's contract "
                                 f"surface, and {symbol} in {path} is not on {where} (nav.contract: surface); read the "
                                 f"code: code_item mode full or signature")


# ---------------------------------------------------------------- commands


def cmd_outline(a: argparse.Namespace) -> int:
    if not a.file.lower().endswith((".md", ".markdown")):
        gate_structural(a.file, "code_outline")
    lang, S, items = load(a.file)
    if not items:
        emit(f"{a.file}: no items found", a.max_chars)
        return 0
    flat = flatten(items)
    if lang == "md":
        lines = [f"{it.start_line}-{it.end_line}  {'#' * it.level} {it.name}" for it, _ in flat]
    else:
        lines = [row(it, d) for it, d in flat]
    emit(f"{a.file} ({S.text.count(chr(10)) + 1} lines, {len(S.text)} chars)\n" + "\n".join(lines), a.max_chars)
    return 0


MULTI_SEP = "|"


def several(names: str) -> list[str]:
    """`A | B::c | D` -> ['A', 'B::c', 'D']: one call reads several items or sections."""
    # `\|`, the markdown-escaped form, separates too
    return [n.strip() for n in re.split(r"\\?" + re.escape(MULTI_SEP), names) if n.strip()]


def run_each(names: list[str], one) -> int:
    """Run `one(name)` for every name, each answer under its own rule, so a miss on one name
    still returns the others; the exit code is the worst of them."""
    worst = 0
    for i, name in enumerate(names):
        if i:
            sys.stdout.write("\n")
        try:
            worst = max(worst, one(name))
        except ProfileRefusal as exc:
            sys.stdout.write(f"{name}: {exc}\n")
            worst = max(worst, EXIT_PROFILE)
    return worst


def members(it: Item, flat: list[tuple[Item, int]], S: Source) -> str:
    """A type and every impl block for it in the file (inherent and trait impls), each in
    contract form: the type's whole API in one answer. A Python class is its contract."""
    if it.lang != "rust" or it.kind not in ("struct", "enum", "trait", "type", "union"):
        return contract(it, S)
    impls = [im for im, _ in flat if im.kind == "impl" and im.type_name == it.name]
    parts = [contract(it, S)]
    for im in impls:
        parts.append(f"// {im.start_line}-{im.end_line}\n" + contract(im, S))
    if not impls:
        parts.append("// (no impl block for it in this file: code_find finds impls elsewhere)")
    return "\n\n".join(parts)


def cmd_item(a: argparse.Namespace) -> int:
    names = several(a.symbol)
    if len(names) > 1:
        return run_each(names, lambda n: cmd_item(argparse.Namespace(**{**vars(a), "symbol": n})))
    lang, S, items = load(a.file)
    if lang == "md":
        return cmd_section(argparse.Namespace(file=a.file, heading=a.symbol, list=False, max_chars=a.max_chars))
    if a.mode in CONTRACT_MODES:
        gate_contract(a.file, a.symbol, a.mode)
    else:
        gate_structural(a.file, f"code_item mode {a.mode}")
    flat = flatten(items)
    cands = candidates(flat, a.symbol)
    if not cands:
        err(f"{a.symbol!r} not found in {a.file}; `outline` lists what is there")
        return 1
    if len(cands) > 1:
        err(f"{a.symbol!r} is ambiguous in {a.file}; use a qualified name. Candidates:")
        for it in cands:
            sys.stderr.write(f"  {a.file}:{it.start_line}-{it.end_line}  {label(it)}\n")
        return 1
    it = cands[0]
    body = members(it, flat, S) if a.mode == "members" else render(it, a.mode, S)
    emit(f"{a.file}:{it.start_line}-{it.end_line}  {label(it)}\n" + body, a.max_chars)
    return 0


def kind_matches(kind: str, wanted: str | None) -> bool:
    if not wanted:
        return True
    if kind == wanted:
        return True
    return wanted in ("fn", "def", "method", "function") and kind in ("def", "async def", "fn", "method", "ctor", "operator", "function", "constructor")


def cmd_find(a: argparse.Namespace) -> int:
    if not os.path.isdir(a.root):
        err(f"--root {a.root} is not a directory")
        return 2
    gate_structural(a.root, "code_find")
    last = (re.findall(r"[A-Za-z_]\w*", a.symbol) or [a.symbol])[-1]
    hits: list[tuple[int, str, int, str]] = []
    skipped = 0
    pool = []
    for fp in walk_sources(a.root):
        try:
            with open(fp, encoding="utf-8") as fh:
                if last in fh.read():
                    pool.append(fp)
        except (OSError, UnicodeDecodeError):
            skipped += 1
    ts_prime(pool)
    for fp in pool:
        try:
            _, _, items = load(fp)
        except (OSError, UnicodeDecodeError, Unusable):
            skipped += 1
            continue
        for it, _ in flatten(items):
            if not kind_matches(it.kind, a.kind):
                continue
            if a.symbol == it.qname or a.symbol in it.aliases or (it.kind == "impl" and it.type_name == a.symbol):
                tier = 0
            elif it.qname.endswith("::" + a.symbol) or it.qname.endswith("." + a.symbol):
                tier = 1
            else:
                continue
            doc = f"  — {it.doc_first}" if it.doc_first else ""
            hits.append((tier, fp, it.start_line, f"{fp}:{it.start_line}  {it.kind}  {it.qname}{doc}"))
    if skipped:
        err(f"skipped {skipped} unreadable or unparsable file(s)")
    if not hits:
        err(f"{a.symbol!r} not found under {a.root}")
        return 1
    hits.sort()
    out = [h[3] for h in hits[: a.limit]]
    if len(hits) > a.limit:
        out.append(f"({len(hits) - a.limit} more hits — raise --limit or narrow --root/--kind)")
    emit("\n".join(out), a.max_chars)
    return 0


# ---------------------------------------------------------------- callers and search

SOURCE_EXTS = (".rs", ".py", ".cs") + TS_EXTS
LANG_OF_EXT = {".rs": "rust", ".py": "python", ".cs": "csharp", **{e: "typescript" for e in TS_EXTS}}
ROW_TEXT_MAX = 160
RA_CMD_ENV = "CODE_NAV_RA_CMD"  # a command line replacing `rust-analyzer` (the selftest points it at a fake server)
NO_RA_ENV = "CODE_NAV_NO_RA"  # set (non-empty): never start rust-analyzer, same as --no-ra


def walk_sources(root: str):
    """Every .rs/.py/.cs/TypeScript/JavaScript file under `root` (SKIP_DIRS and oversized files left out), sorted, as normalised paths."""
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for fn in sorted(files):
            if not fn.endswith(SOURCE_EXTS):
                continue
            fp = os.path.normpath(os.path.join(dirpath, fn))
            try:
                if os.path.getsize(fp) > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield fp


def _dots(name: str) -> str:
    return name.split("(")[0].replace("::", ".")


CS_MEMBER_KINDS = ("property", "event")  # C# members used without call parentheses
TS_MEMBER_KINDS = ("property", "get", "set", "const", "let", "var")
RUST_MEMBER_KINDS = ("field", "variant", "const", "static")
PY_MEMBER_KINDS = ("property", "attr", "const")
MEMBER_KINDS = {"csharp": CS_MEMBER_KINDS, "typescript": TS_MEMBER_KINDS, "rust": RUST_MEMBER_KINDS, "python": PY_MEMBER_KINDS}
PY_PROPERTY = re.compile(r"@\s*(?:[\w.]*\.)?(?:property|cached_property|abstractproperty)\b|@\s*[\w.]+\.(?:setter|getter|deleter)\b")


def is_member(it: Item) -> bool:
    """True for a definition used without call parentheses: a field, variant, constant, property, accessor, event."""
    return it.kind in MEMBER_KINDS.get(it.lang, ())


def _py_off(S: Source, lineno: int, col: int) -> int:
    """Character offset of an `ast` position (its column counts UTF-8 bytes)."""
    start = S.starts[lineno - 1]
    return start + len(S.text[start:S.eol(lineno)].encode("utf-8")[:col].decode("utf-8", "ignore"))


def py_is_property(S: Source, it: Item) -> bool:
    return it.kind in ("def", "async def") and bool(PY_PROPERTY.search(S.text[it.attr:it.sig_start]))


def _synthetic(lang: str, kind: str, name: str, qname: str, off: int, S: Source) -> Item:
    it = Item(lang, kind, name, qname, head=off, attr=off, sig_start=off, sig_end=off + len(name), end=off + len(name))
    it.start_line = it.end_line = S.line(off)
    return it


def rust_field_items(S: Source, flat: list[Item]) -> list[Item]:
    """The named fields of structs and unions, the variants of enums and the fields of struct-like variants, as items
    whose signature is the name (the parser leaves them out of the outline)."""
    bodies = [it for it in flat if it.kind in ("struct", "union", "enum") and it.open is not None]
    if not bodies:
        return []
    code = rust_mask(S.text)[0]
    pairs = pair_brackets(code)
    out: list[Item] = []

    def ws(p: int) -> int:
        while p < len(code) and code[p].isspace():
            p += 1
        return p

    def scan(open_: int, qname: str, enum: bool) -> None:
        close = pairs[open_]

        def next_comma(q: int) -> int:
            depth = 0
            while q < close:
                ch = code[q]
                if ch in "([{":
                    q = pairs[q] + 1
                    continue
                if ch == "<" and not enum:
                    depth += 1
                elif ch == ">" and not enum and depth and code[q - 1] not in "-=":
                    depth -= 1
                elif ch == "," and depth == 0:
                    return q
                q += 1
            return close

        p = ws(open_ + 1)
        while p < close:
            while p < close and code[p] == "#":
                q = ws(p + 1)
                if q < close and code[q] == "!":
                    q = ws(q + 1)
                p = ws(pairs[q] + 1) if q < close and code[q] == "[" else close
            m = IDENT.match(code, p) if p < close else None
            if m and m.group() == "pub":
                p = ws(m.end())
                if p < close and code[p] == "(":
                    p = ws(pairs[p] + 1)
                m = IDENT.match(code, p) if p < close else None
            if not m:
                p = ws(next_comma(p) + 1)
                continue
            name, q = m.group(), ws(m.end())
            if enum or (q < close and code[q] == ":"):
                out.append(_synthetic("rust", "variant" if enum else "field", name, qname + "::" + name, m.start(), S))
            if enum and q < close and code[q] == "{":
                scan(q, qname + "::" + name, False)
            p = ws(next_comma(q) + 1)

    for it in bodies:
        scan(it.open, it.qname, it.kind == "enum")  # type: ignore[arg-type]
    return out


def python_member_items(S: Source, flat: list[Item]) -> list[Item]:
    """Properties (the decorated defs), class attributes and module constants (assignments, annotated ones too)."""
    def prop_off(it: Item) -> int:
        m = re.search(r"def\s+", S.text[it.sig_start:])
        return it.sig_start + (m.end() if m else 0)

    out = [_synthetic("python", "property", it.name, it.qname, prop_off(it), S) for it in flat if py_is_property(S, it)]
    try:
        tree = ast.parse(S.text)
    except SyntaxError:
        return out

    def names(t: Any) -> list[Any]:
        if isinstance(t, ast.Name):
            return [t]
        if isinstance(t, (ast.Tuple, ast.List)):
            return [n for e in t.elts for n in names(e)]
        return []

    def walk(body: list[Any], prefix: str, in_class: bool) -> None:
        for st in body:
            if isinstance(st, ast.ClassDef):
                walk(st.body, prefix + st.name + ".", True)
            elif isinstance(st, (ast.Assign, ast.AnnAssign)):
                for t in (st.targets if isinstance(st, ast.Assign) else [st.target]):
                    for n in names(t):
                        out.append(_synthetic("python", "attr" if in_class else "const", n.id, prefix + n.id, _py_off(S, n.lineno, n.col_offset), S))
            elif isinstance(st, (ast.If, ast.Try, ast.With)):
                for sub in (st.body, getattr(st, "orelse", []), getattr(st, "finalbody", [])):
                    walk(sub, prefix, in_class)

    walk(tree.body, "", False)
    return out


def member_items(lang: str, S: Source, items: list[Item]) -> list[Item]:
    """The non-function definitions of one file that are used without call parentheses (see MEMBER_KINDS)."""
    flat = [it for it, _ in flatten(items)]
    if lang == "rust":
        return [it for it in flat if it.kind in ("const", "static")] + rust_field_items(S, flat)
    if lang == "python":
        return python_member_items(S, flat)
    return [it for it in flat if is_member(it)]


def fn_definitions(symbol: str, files, member_kinds: bool = False) -> list[tuple[str, Item, Source]]:
    """Function-like items named `symbol` (bare or qualified) in `files`: (path, item, source).

    With `member_kinds`, the non-function members count too (C# properties and events, Rust fields, variants, consts and
    statics, Python properties, class attributes and module constants, TypeScript properties, accessors and consts):
    their uses are word occurrences, not calls. Items the parsers do not list are made from the source (`member_items`)."""
    want = _dots(symbol)
    last = want.split(".")[-1]
    out: list[tuple[str, Item, Source]] = []
    for fp in files:
        try:
            with open(fp, encoding="utf-8") as fh:
                if last not in fh.read():
                    continue
            _, S, items = load(fp)
        except (OSError, UnicodeDecodeError, Unusable):
            continue
        lang = LANG_OF_EXT.get(os.path.splitext(fp)[1].lower(), "")
        cands = [it for it, _ in flatten(items) if kind_matches(it.kind, "fn") and not (lang == "python" and py_is_property(S, it))]
        if member_kinds:
            cands += member_items(lang, S, items)
        for it in cands:
            qn = _dots(it.qname)
            if qn == want or qn.endswith("." + want):
                out.append((fp, it, S))
    return out


def enclosing(flat: list[tuple[Item, int]], line: int) -> str:
    """Qualified name of the innermost item whose line range holds `line`; `<module>` when none."""
    best = "<module>"
    for it, _ in flat:
        if it.start_line <= line <= it.end_line:
            best = it.qname
    return best


def trimmed(text: str, limit: int = ROW_TEXT_MAX) -> str:
    t = re.sub(r"\s+", " ", text.strip())
    return t if len(t) <= limit else t[: limit - 1] + "…"


def python_call_lines(text: str, last: str) -> set[int]:
    """Lines of the calls of `last(...)` / `x.last(...)` in a Python file; comments and strings are never calls."""
    tree = ast.parse(text)
    lines: set[int] = set()
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name) and f.id == last:
            lines.add(f.lineno)
        elif isinstance(f, ast.Attribute) and f.attr == last:
            lines.add(f.end_lineno or f.lineno)
    return lines


def python_member_lines(S: Source, last: str, defs: list[Item], names_anywhere: bool) -> set[int]:
    """Lines of the uses of a Python property, class attribute or module constant `last`: attribute access `x.last` (with
    or without call parentheses, read or written), and the bare name where a bare name can mean it: anywhere for a module
    constant (and in `from m import last`), inside the defining class for a class attribute. `defs` are this file's own
    definitions of the name; they are not uses."""
    tree = ast.parse(S.text)
    own = {d.sig_start for d in defs}
    classes = [(n.lineno, n.end_lineno or n.lineno) for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
               and any(d.kind == "attr" and n.lineno <= d.start_line <= (n.end_lineno or n.lineno) for d in defs)]
    lines: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr == last:
            lines.add(n.end_lineno or n.lineno)
        elif isinstance(n, ast.Name) and n.id == last and _py_off(S, n.lineno, n.col_offset) not in own:
            if names_anywhere or any(a <= n.lineno <= b for a, b in classes):
                lines.add(n.lineno)
        elif isinstance(n, ast.ImportFrom) and names_anywhere and any(al.name == last for al in n.names):
            lines.add(n.lineno)
    return lines


def masked_call_lines(text: str, lang: str, last: str, items: list[Item], S: Source, member: bool = False) -> set[int]:
    """Lines where `last(` or `last::<` occur in code (comments and string contents masked), minus each definition's own name.

    With `member` (the name is a field, variant, constant, property or accessor), every word occurrence in code is a
    use: `x.f`, `S { f: .. }`, `S { f, .. }`, `CONST`, `Enum::Variant`, `T { P: ... }`, `nameof(P)`, `const { p } = x`;
    the declaration of the name is left out."""
    masked = rust_mask(text)[0] if lang == "rust" else ts_mask(text)[0] if lang == "typescript" else csharp_mask(text)[0]
    word = re.compile(r"(?<![A-Za-z0-9_$])" + re.escape(last) + r"(?![A-Za-z0-9_$])")
    pat = word if member else re.compile(r"(?<![A-Za-z0-9_])" + re.escape(last) + r"\s*(?:\(|::\s*<)")
    own: set[int] = set()
    if member:
        for it in member_items(lang, S, items):
            if it.name == last:
                m = word.search(masked, it.sig_start, max(it.sig_end, it.sig_start))
                if m:
                    own.add(m.start())
    for it, _ in flatten(items):
        if it.name == last and kind_matches(it.kind, "fn"):
            if lang == "typescript":  # overloads: every signature of the merged item names it
                own.update(m.start() for m in pat.finditer(masked, it.sig_start, max(it.sig_end, it.sig_start)))
                continue
            m = pat.search(masked, it.sig_start, max(it.sig_end, it.sig_start))
            if m:
                own.add(m.start())
    return {S.line(m.start()) for m in pat.finditer(masked) if m.start() not in own}


def name_search(files, last: str, langs: set[str], member_kinds: dict[str, set[str]] | None = None) -> tuple[dict[tuple[str, int], str], int]:
    """Uses of the name `last` by text, per file: {(path, line): enclosing qualified name}, files skipped.

    `member_kinds` maps a language to the kinds of the non-function definitions of the name found there (see
    MEMBER_KINDS); such a language counts every word use, not only calls."""
    member_kinds = member_kinds or {}
    sites: dict[tuple[str, int], str] = {}
    skipped = 0
    word = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(last) + r"(?![A-Za-z0-9_])")
    files = list(files)
    pool = []
    for fp in files:
        if LANG_OF_EXT[os.path.splitext(fp)[1].lower()] == "typescript" and "typescript" in langs:
            try:
                with open(fp, encoding="utf-8") as fh:
                    if word.search(fh.read()):
                        pool.append(fp)
            except (OSError, UnicodeDecodeError):
                pass
    ts_prime(pool)
    for fp in files:
        lang = LANG_OF_EXT[os.path.splitext(fp)[1].lower()]
        if lang not in langs:
            continue
        try:
            with open(fp, encoding="utf-8") as fh:
                if not word.search(fh.read()):
                    continue
            _, S, items = load(fp)
            if lang == "python" and "python" in member_kinds:
                own = [d for d in member_items("python", S, items) if d.name == last]
                lines = python_member_lines(S, last, own, "const" in member_kinds["python"])
                lines |= python_call_lines(S.text, last)
            elif lang == "python":
                lines = python_call_lines(S.text, last)
            else:
                lines = masked_call_lines(S.text, lang, last, items, S, lang in member_kinds)
        except (OSError, UnicodeDecodeError, Unusable, SyntaxError):
            skipped += 1
            continue
        flat = flatten(items)
        for ln in lines:
            sites[(fp, ln)] = enclosing(flat, ln)
    return sites, skipped


def ra_callers(defs: list[tuple[str, Item, Source]], root: str, timeout: float, no_ra: bool) -> tuple[list[tuple[str, int]] | None, str]:
    """Use sites (path, line) from rust-analyzer, or (None, reason): the incoming calls of a function, the references
    (the declaration left out) of a field, variant, const or static.

    The whole call, server start included, is bounded by `timeout` seconds; the server is killed, not asked to shut down."""
    if no_ra or os.environ.get(NO_RA_ENV):
        return None, "disabled by --no-ra"
    override = os.environ.get(RA_CMD_ENV)
    cmd = shlex.split(override) if override else ["rust-analyzer"]
    if not override and not shutil.which("rust-analyzer"):
        return None, "rust-analyzer not found on PATH"
    if not os.path.isfile(os.path.join(root, "Cargo.toml")):
        return None, f"no Cargo.toml in {root}"
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from vr_ra import FAST_OPTIONS, RaClient, RaError  # noqa: E402
    except ImportError as exc:
        return None, f"cannot import vr_ra: {exc}"
    absroot = os.path.abspath(root)
    ra = RaClient(absroot, cmd=cmd, timeout=timeout, options=FAST_OPTIONS)
    sites: list[tuple[str, int]] = []
    try:
        ra.start()
        for fp, it, S in defs:
            m = re.search(r"(?<![A-Za-z0-9_])" + re.escape(it.name) + r"(?![A-Za-z0-9_])", S.text[it.sig_start:it.sig_end])
            off = it.sig_start + (m.start() if m else 0)
            line = S.line(off)
            col = off - S.line_start(off) + 1
            relfp = os.path.relpath(os.path.abspath(fp), absroot)
            if is_member(it):
                for ref in ra.references(relfp, line, col):
                    rel = os.path.relpath(ref["path"], absroot)
                    if not rel.startswith(".."):
                        sites.append((os.path.normpath(os.path.join(root, rel)), ref["line"]))
                continue
            res = ra.call_hierarchy(relfp, line, col)
            for c in res["incoming"]:
                for ln in c["ranges"] or [c["item"]["line"]]:
                    rel = os.path.relpath(c["item"]["path"], absroot)
                    if not rel.startswith(".."):
                        sites.append((os.path.normpath(os.path.join(root, rel)), ln))
    except (RaError, OSError, KeyError, ValueError) as exc:
        return None, str(exc)
    finally:
        ra.kill()
        ra.close()
    return sites, ""


def ts_callers(defs: list[tuple[str, Item, Source]], timeout: float) -> tuple[list[tuple[str, int]] | None, set[str], str]:
    """Use sites (path, line) from the TypeScript LanguageService (the tsconfig nearest the defining file, its path aliases
    included), the files that project covers, or (None, {}, reason): the incoming calls of a function, the references
    (findReferences: member access and destructuring; the declarations left out) of a property, accessor or constant."""
    sites: list[tuple[str, int]] = []
    covered: set[str] = set()
    for fp, it, S in defs:
        mod, why = ts_module_for(fp)
        if not mod:
            return None, set(), why
        m = re.search(r"(?<![\w$])" + re.escape(it.name) + r"(?![\w$])", S.text[it.sig_start:it.sig_end])
        off = it.sig_start + (m.start() if m else 0)
        pos = off + sum(1 for ch in S.text[:off] if ord(ch) > 0xFFFF)
        try:
            res = ts_call({"op": "references" if is_member(it) else "callers", "ts": mod, "file": os.path.abspath(fp), "pos": pos}, timeout=timeout)
        except Unusable as exc:
            return None, set(), str(exc)
        covered.update(os.path.normpath(f) for f in res.get("files", []))
        for site in res.get("sites", []):
            sites.append((site["file"], int(site["line"])))
    return sites, covered, ""


def cmd_callers(a: argparse.Namespace) -> int:
    if not os.path.isdir(a.root):
        err(f"--root {a.root} is not a directory")
        return 2
    gate_structural(a.root, "code_callers")
    if a.path and not os.path.isfile(a.path):
        err(f"--path {a.path} is not a file")
        return 2
    names = re.findall(r"[A-Za-z_]\w*", a.symbol)
    if not names:
        err(f"{a.symbol!r} is not a function name")
        return 2
    last = names[-1]
    files = list(walk_sources(a.root))
    defs = fn_definitions(a.symbol, [a.path] if a.path else files, member_kinds=True)
    member_kinds: dict[str, set[str]] = {}
    for _, it, _ in defs:
        if is_member(it):
            member_kinds.setdefault(it.lang, set()).add(it.kind)
    langs = {LANG_OF_EXT[os.path.splitext(fp)[1].lower()] for fp, _, _ in defs} or set(LANG_OF_EXT.values())
    found: dict[tuple[str, int], tuple[str, str]] = {}  # (path, line) -> (enclosing, exact|inferred)
    rust_defs = [d for d in defs if os.path.splitext(d[0])[1].lower() == ".rs"]
    if rust_defs:
        exact, reason = ra_callers(rust_defs, a.root, a.timeout, a.no_ra)
        if exact is None:
            err(f"rust-analyzer unavailable ({reason}): name search, rows marked inferred")
        else:
            for fp, ln in exact:
                found[(fp, ln)] = ("", "exact")
            langs.discard("rust")
    ts_defs = [d for d in defs if LANG_OF_EXT.get(os.path.splitext(d[0])[1].lower()) == "typescript"]
    ns_files = files
    if ts_defs:
        exact, covered, reason = ts_callers(ts_defs, a.timeout)
        if exact is None:
            err(f"TypeScript compiler unavailable ({reason}): name search, rows marked inferred")
        else:
            absroot = os.path.abspath(a.root)
            for fp, ln in exact:
                rel = os.path.relpath(os.path.abspath(fp), absroot)
                if not rel.startswith(".."):
                    found[(os.path.normpath(os.path.join(a.root, rel)), ln)] = ("", "exact")
            # files outside the project the compiler loaded still get the name search
            ns_files = [f for f in files if LANG_OF_EXT[os.path.splitext(f)[1].lower()] != "typescript"
                        or os.path.normpath(os.path.abspath(f)) not in covered]
    sites, skipped = name_search(ns_files, last, langs, member_kinds)
    if skipped:
        err(f"skipped {skipped} unreadable or unparsable file(s)")
    for key, who in sites.items():
        found.setdefault(key, (who, "inferred"))
    if not found:
        err(f"no caller of {a.symbol!r} found under {a.root}")
        return 1
    cache: dict[str, tuple[list[str], list[tuple[Item, int]]]] = {}
    rows: list[str] = []
    for (fp, ln), (who, how) in sorted(found.items()):
        if fp not in cache:
            try:
                _, S, items = load(fp)
                cache[fp] = (S.text.split("\n"), flatten(items))
            except (OSError, UnicodeDecodeError, Unusable):
                cache[fp] = ([], [])
        lines, flat = cache[fp]
        who = who or enclosing(flat, ln)
        src = trimmed(lines[ln - 1]) if 0 < ln <= len(lines) else ""
        rows.append(f"{fp}:{ln}  {who}  [{how}]  — {src}")
    out = rows[: a.limit]
    if len(rows) > a.limit:
        out.append(f"({len(rows) - a.limit} more call sites — raise --limit or narrow --root)")
    emit("\n".join(out), a.max_chars)
    return 0


def doc_lines(it: Item, S: Source) -> list[str]:
    """The documentation text of an item, one entry per line, comment markers and XML tags removed."""
    out: list[str] = []
    for s, e in it.docs:
        for ln in S.text[s:e].split("\n"):
            ln = re.sub(r"^\s*(?:///|//!|/\*\*|\*/|\*(?!\*)|#!?\[doc\s*=\s*\"?|\"{3}|'{3})\s?", "", ln)
            ln = re.sub(r"\"?\]\s*$|\*/\s*$|\"{3}\s*$|'{3}\s*$", "", ln)
            if it.lang == "csharp":
                ln = re.sub(r"</?[A-Za-z][^>]*>", " ", ln)
            ln = trimmed(ln, 10_000)
            if ln:
                out.append(ln)
    return out


def cmd_search(a: argparse.Namespace) -> int:
    if not os.path.isdir(a.root):
        err(f"--root {a.root} is not a directory")
        return 2
    gate_structural(a.root, "code_search")
    words = [w.lower() for w in a.keywords.split()]
    if not words:
        err("search needs at least one keyword")
        return 2
    hits: list[tuple[int, int, str, int, str]] = []
    skipped = 0
    pool = []
    for fp in walk_sources(a.root):
        try:
            with open(fp, encoding="utf-8") as fh:
                low = fh.read().lower()
            if all(w in low for w in words):
                pool.append(fp)
        except (OSError, UnicodeDecodeError):
            skipped += 1
    ts_prime(pool)
    for fp in pool:
        try:
            _, S, items = load(fp)
        except (OSError, UnicodeDecodeError, Unusable):
            skipped += 1
            continue
        for it, _ in flatten(items):
            if it.kind == "impl" or not kind_matches(it.kind, a.kind):
                continue
            name = it.qname.lower()
            docs = doc_lines(it, S)
            doc_low = [d.lower() for d in docs]
            if not all(w in name or any(w in d for d in doc_low) for w in words):
                continue
            in_name = sum(1 for w in words if w in name)
            total = sum(name.count(w) + sum(d.count(w) for d in doc_low) for w in words)
            pick = next((d for d, dl in zip(docs, doc_low) if any(w in dl for w in words)), it.doc_first)
            tail = f"  — {trimmed(pick, 140)}" if pick else ""
            hits.append((-in_name, -total, fp, it.start_line, f"{fp}:{it.start_line}  {it.kind}  {it.qname}{tail}"))
    if skipped:
        err(f"skipped {skipped} unreadable or unparsable file(s)")
    if not hits:
        err(f"nothing under {a.root} has all of {words} in a name or a doc comment")
        return 1
    hits.sort()
    out = [h[4] for h in hits[: a.limit]]
    if len(hits) > a.limit:
        out.append(f"({len(hits) - a.limit} more hits — raise --limit or narrow --root/--kind)")
    emit("\n".join(out), a.max_chars)
    return 0


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("`", "")).strip().casefold()


def cmd_section(a: argparse.Namespace) -> int:
    lang, S, items = load(a.file)
    if lang != "md":
        err(f"section works on markdown files, not {a.file}")
        return 2
    if a.list:
        emit(f"{a.file}\n" + "\n".join(f"{it.start_line}-{it.end_line}  {'#' * it.level} {it.name}" for it in items), a.max_chars)
        return 0
    names = several(a.heading)
    if len(names) > 1:
        return run_each(names, lambda n: cmd_section(argparse.Namespace(**{**vars(a), "heading": n})))
    q = norm(a.heading)
    exact = [it for it in items if norm(it.name) == q]
    pat = re.compile(r"(?<![\w§-])" + re.escape(q) + r"(?!\w|\.\d|-\w)")
    byid = [it for it in items if pat.search(norm(it.name))]
    sub = [it for it in items if q in norm(it.name)]
    found = exact or byid or sub
    if not found:
        err(f"no heading matching {a.heading!r} in {a.file}; --list shows the headings")
        return 1
    if len(found) > 1:
        err(f"{a.heading!r} matches {len(found)} headings in {a.file}; name one of:")
        for it in found:
            sys.stderr.write(f"  {a.file}:{it.start_line}-{it.end_line}  {'#' * it.level} {it.name}\n")
        return 1
    it = found[0]
    emit(f"{a.file}:{it.start_line}-{it.end_line}\n" + S.text[it.head:it.end], a.max_chars)
    return 0


def write_atomic(path: str, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".code-nav-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def cmd_replace(a: argparse.Namespace) -> int:
    gate_structural(a.file, "code_replace")
    lang, S, items = load(a.file)
    if lang == "md":
        err("replace works on source files (.rs, .py, .cs, TypeScript, JavaScript), not markdown")
        return 2
    try:
        with open(a.from_file, encoding="utf-8", newline="") as fh:
            content = fh.read().rstrip("\n")
    except OSError as exc:
        err(f"cannot read --from-file {a.from_file}: {exc}")
        return 2
    if not content.strip():
        err("--from-file is empty; refusing to delete an item")
        return 2
    cands = candidates(flatten(items), a.symbol)
    if not cands:
        err(f"{a.symbol!r} not found in {a.file}")
        return 1
    if len(cands) > 1:
        err(f"{a.symbol!r} is ambiguous in {a.file}; use a qualified name. Candidates:")
        for it in cands:
            sys.stderr.write(f"  {a.file}:{it.start_line}-{it.end_line}  {label(it)}\n")
        return 1
    it = cands[0]
    start = it.head if a.with_docs else it.attr
    ls = S.line_start(start)
    if S.text[ls:start].strip():
        start_off, indent = start, ""
    else:
        start_off, indent = ls, S.indent_of(start)
    if indent and not content[:1].isspace():
        content = "\n".join(ln and indent + ln for ln in content.split("\n"))
    new = S.text[:start_off] + content + S.text[it.end:]
    try:
        if lang == "python":
            ast.parse(new)
        elif lang == "csharp":
            CSharpParser(new).parse(0, len(new), "")
        elif lang == "typescript":
            bad = ts_syntax_errors(a.file, new)
            if bad:
                raise ParseError("; ".join(bad[:3]))
        else:
            RustParser(new)
    except (SyntaxError, ParseError) as exc:
        err(f"the result would not parse ({exc}); {a.file} left untouched")
        return 2
    first, last = S.line(start_off), S.line(it.end - 1)
    with open(a.file, "rb") as fh:
        bom = fh.read(3) == b"\xef\xbb\xbf"
    write_atomic(a.file, ("\ufeff" if bom else "") + new)
    print(f"replaced {a.file}:{first}-{last} ({last - first + 1} lines -> {len(content.split(chr(10)))} lines)")
    return 0


# ---------------------------------------------------------------- selftest

RUST_FIXTURE = r'''//! Crate doc: belongs to the module, not to an item.

use std::fmt;

/// A point in space.
///
/// Second paragraph.
#[derive(Debug, Clone)]
pub struct Point<'a> {
    /// The label.
    pub label: &'a str,
    pub x: i32,
}

pub const BRACE: char = '{';
const RAW: &str = r#"fn fake() { } } "quoted""#;

/* outer /* nested } fn nope() { */ still comment fn nope2() {} */
/** Block doc for Shape. */
pub trait Shape {
    /// Area of the shape.
    fn area(&self) -> f64;
    /// Name with default.
    fn name(&self) -> String {
        String::from("}")
    }
}

impl fmt::Display for Point<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let c = '{';
        write!(f, "{}{}", c, self.x)
    }
}

impl<'a> Point<'a> {
    /// Build one.
    #[inline]
    pub fn new(label: &'a str) -> Self {
        let _q = '\'';
        Point { label, x: 0 }
    }
}

/// Largest of two.
pub fn largest<T>(a: T, b: T) -> T
where
    T: PartialOrd + Copy,
{
    if a > b { a } else { b }
}

macro_rules! twice {
    ($e:expr) => { $e + $e };
}

#[doc = "Attribute doc for outer."]
pub mod outer {
    /// Inner fn.
    pub fn inner() -> u8 { 1 }
    pub fn twin() {}
    pub mod deeper {
        pub fn deep() {}
        pub fn twin() {}
    }
}

pub fn inner() {}
'''

CS_FIXTURE = r"""using System;
// class Fake { }
namespace Demo.Core
{
    /// <summary>A shape.</summary>
    [Serializable]
    public class Shape<T> where T : class
    {
        public const int Max = 3;
        private readonly string _braces = "a { b } // not a comment";
        /// <summary>Make one.</summary>
        public Shape(int sides) : base() { }
        /// <summary>Area of the unit shape.</summary>
        public double Area(int w)
        {
            return w;
        }
        /// <summary>Area of a w by h shape.</summary>
        public double Area(int w, int h) => w * h;
        /// <summary>The name.</summary>
        public string Name { get; set; } = "x";
        public int Len { get { return 1; } }
        public event EventHandler Changed;
        /// <summary>A nested type.</summary>
        public struct Inner
        {
            public int V;
            /// <summary>Go.</summary>
            public void Go() { }
        }
        public enum Color { Red, Green }
    }

    /// <summary>A point.</summary>
    public record Point(int X, int Y);

    public record Person(string N)
    {
        public string Hi() => $"hi {N}";
    }
}
"""

PY_FIXTURE = '''"""Module doc."""
import functools


class Greeter:
    """Greets people."""

    @staticmethod
    @functools.lru_cache
    def hello(name):
        """Say hello."""
        return "hi " + name

    def plain(self): return 1


async def fetch(url):
    """Fetch it."""
    return url


def hello(): pass
'''

CALLERS_RS = r"""//! Fixture for `callers`.
/// Counts things.
pub struct Counter { n: u32 }

impl Counter {
    /// Bump it.
    pub fn bump(&mut self) { self.n += 1; }

    pub fn twice(&mut self) {
        self.bump();
        // self.bump() in a comment
        let s = "bump(";
        Counter::bump(self);
    }
}

fn free(c: &mut Counter) {
    c.bump();
    let _ = run::<u8>();
}

fn run<T>() -> u8 { 0 }
"""

CALLERS_PY = '''def helper(x):
    """helper(1) in a docstring"""
    return x


class K:
    def go(self):
        # helper(2) in a comment
        s = "helper(3)"
        return helper(4)


def top():
    return K().go() + helper(5)


helper(6)
'''

CALLERS_CS = """using System;
class Svc
{
    /// <summary>Run it.</summary>
    public int Run(int x) { return x; }
    public int Twice()
    {
        // Run(1) in a comment
        var s = "Run(2)";
        return Run(3) + this.Run(4);
    }
    public int Expr() => Run(5);
}
"""

CALLERS_CS_PROP = """class Fault
{
    public bool IsOutage { get; }
}
class Stage
{
    // IsOutage in a comment
    string note = "IsOutage in a string";
    bool A(object e) => e is Fault { IsOutage: true };
    bool B(Fault f) => f.IsOutage;
    string C() => nameof(Fault.IsOutage);
}
"""

MEMBERS_RS = r"""pub const LIMIT: u32 = 3;
pub struct S { pub f: u32, g: Vec<(u8, u8)>, h: std::collections::HashMap<u8, u8> }
pub enum E { A, B(u8), C { x: u8 } }
impl S { pub const MAX: u8 = 9; }
// f LIMIT in a comment
fn mk(f: u32) -> S { S { f, g: vec![], h: Default::default() } }
fn t(s: S) -> u32 {
    let S { f, .. } = s;
    let n = "f LIMIT";
    let a = S { f: 1, g: vec![], h: Default::default() };
    let _ = (E::A, E::C { x: 1 }, S::MAX);
    s.f + a.f + LIMIT
}
"""

MEMBERS_PY = '''TIMEOUT = 5


class K:
    mode = "a"
    size: int = 3

    @property
    def label(self):
        return self.mode

    @label.setter
    def label(self, v):
        self.mode = v

    def go(self):
        # label in a comment
        s = "label TIMEOUT"
        return self.label + str(K.size) + str(TIMEOUT)


from m import TIMEOUT
print(K().label, K.mode)
'''

MEMBERS_TS = """export const LIMIT = 10
export const cap = LIMIT
export class Box {
  size = 0
  note = "size in a string"
  // size in a comment
  get label(): string {
    return "x"
  }
}
export function use(b: Box): number {
  const { size } = b
  return b.size + b.label.length
}
"""

MEMBERS_JS = """export class Cfg {
  get port() {
    return 80
  }
}
/** @param {Cfg} c */
export function show(c) {
  const { port } = c
  return port
}
"""

SEARCH_RS = r"""/// Parses the retry budget from the config.
pub fn retry_budget() -> u32 { 3 }

/// Unrelated helper.
pub fn helper() -> u32 { let budget_of_retry = 1; budget_of_retry }

/// A retry budget holder.
pub struct Retry {
    budget: u32,
}

/// Only one keyword here: retry.
pub fn retry_only() {}
"""

SEARCH_PY = '''def other():
    """Computes the budget for retry loops."""
    return 1


def retry_budget_py():
    return 2
'''


MD_FIXTURE = '''---
# yaml comment, not a heading
---
# Title

## ADR-0150 — The decision

Decided.

```sh
# not a heading
## nor this
```

### `Sub` heading

more

## LRN-0073 — A rule

body rule

## §4 The rules

four
'''


def selftest() -> int:
    fails: list[str] = []

    def check(cond: bool, name: str) -> None:
        if not cond:
            fails.append(name)

    def run(*args: str) -> tuple[int, str, str]:
        out, er = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(er):
            code = main(list(args))
        return code, out.getvalue(), er.getvalue()

    def L(text: str, needle: str, nth: int = 1) -> int:
        idx = -1
        for _ in range(nth):
            idx = text.index(needle, idx + 1)
        return text.count("\n", 0, idx) + 1

    with tempfile.TemporaryDirectory() as tmp:
        rs, py, md = (os.path.join(tmp, n) for n in ("a.rs", "b.py", "c.md"))
        for p, t in ((rs, RUST_FIXTURE), (py, PY_FIXTURE), (md, MD_FIXTURE)):
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(t)

        # --- Rust outline: ranges, kinds, qualified names, doc first lines
        code, out, _ = run("outline", rs)
        check(code == 0, "rust outline exit")
        point = L(RUST_FIXTURE, "/// A point in space.")
        check(f"{point}-{point + 8}  struct Point  — A point in space." in out, "struct range + doc")
        check("const BRACE" in out and "const RAW" in out, "consts")
        shape = L(RUST_FIXTURE, "/** Block doc")
        check(f"{shape}-{L(RUST_FIXTURE, 'String::from(\"}\")') + 2}  trait Shape  — Block doc for Shape." in out, "trait with block doc")
        check("  fn Shape::area  — Area of the shape." in out and "  fn Shape::name" in out, "trait members")
        check("  impl fmt::Display for Point\n" in out and "  impl Point\n" in out, "impl Trait for Type")
        check("  fn Point::fmt" in out and "  fn Point::new  — Build one." in out, "impl members named Type::method")
        check("fn largest  — Largest of two." in out, "generic fn with where clause")
        check(f"{L(RUST_FIXTURE, '/// Largest')}-{L(RUST_FIXTURE, 'if a > b') + 1}" in out, "where-clause fn end")
        check("macro_rules twice" in out, "macro_rules")
        check("mod outer  — Attribute doc for outer." in out and "  fn outer::inner" in out and "    fn outer::deeper::deep" in out, "nested mod + doc attr")
        check("nope" not in out and "fake" not in out, "comments and raw strings hide items")
        check("Crate doc" not in out, "//! is not an item doc")

        # --- members: a type and every impl block for it, one call
        code, out, _ = run("item", rs, "Point", "--mode", "members")
        check(code == 0 and "pub struct Point" in out and "impl<'a> Point<'a>" in out and "impl fmt::Display for Point" in out
              and "fn new" in out and "{ … }" in out, "members: struct + inherent and trait impls, bodies elided")
        code, out, _ = run("item", rs, "Shape", "--mode", "members")
        check(code == 0 and "trait Shape" in out, "members of a trait")
        code, out, _ = run("item", py, "Greeter", "--mode", "members")
        check(code == 0 and "class Greeter" in out, "members of a Python class is its contract")

        # --- several targets in one call
        code, out, er = run("item", rs, "Point::new | largest", "--mode", "signature")
        check(code == 0 and "fn new" in out and "fn largest" in out, "two symbols, one call")
        code, out, er = run("item", rs, "Point::new | NoSuch")
        check(code == 1 and "fn new" in out and "'NoSuch' not found" in er, "a miss still returns the others")
        code, out, _ = run("item", rs, "Point::new \\| largest", "--mode", "signature")
        check(code == 0 and "fn largest" in out, "a markdown-escaped pipe separates too")
        code, out, _ = run("section", md, "ADR-0150 | LRN-0073")
        check(code == 0 and "Decided." in out and "body rule" in out, "two sections, one call")

        # --- Rust item modes
        code, out, _ = run("item", rs, "Point::new")
        nw = L(RUST_FIXTURE, "/// Build one.")
        check(code == 0 and out.startswith(f"{rs}:{nw}-{nw + 5}  fn Point::new"), "item header")
        check("/// Build one.\n    #[inline]\n    pub fn new" in out and "Point { label, x: 0 }" in out, "full")
        code, out, _ = run("item", rs, "Point::new", "--mode", "contract")
        check("/// Build one." in out and "#[inline]" in out and "pub fn new(label: &'a str) -> Self { … }" in out and "Point {" not in out, "fn contract")
        code, out, _ = run("item", rs, "Point::new", "--mode", "doc")
        check(out.split("\n", 1)[1].strip() == "/// Build one.", "doc mode")
        code, out, _ = run("item", rs, "Point::new", "--mode", "signature")
        check(out.split("\n", 1)[1].strip() == "pub fn new(label: &'a str) -> Self", "signature mode")
        code, out, _ = run("item", rs, "largest", "--mode", "signature")
        check("where\n    T: PartialOrd + Copy," in out and "{" not in out.split("\n", 1)[1], "multi-line signature")
        code, out, _ = run("item", rs, "Point", "--mode", "contract")
        check("/// The label." in out and "pub x: i32," in out and "#[derive(Debug, Clone)]" in out, "struct contract is the whole declaration")
        code, out, _ = run("item", rs, "Shape", "--mode", "contract")
        check("fn area(&self) -> f64;" in out and "fn name(&self) -> String { … }" in out and 'from("}")' not in out and "/// Name with default." in out, "trait contract")
        code, out, _ = run("item", rs, "impl Point", "--mode", "contract")
        check("impl<'a> Point<'a> {" in out and "pub fn new(label: &'a str) -> Self { … }" in out and out.rstrip().endswith("}"), "impl contract")
        code, out, _ = run("item", rs, "outer", "--mode", "contract")
        check("pub fn inner() -> u8 { … }" in out and "pub fn deep() { … }" in out, "mod contract")
        code, out, _ = run("item", rs, "twice", "--mode", "contract")
        check("macro_rules! twice { … }" in out, "macro contract")
        code, out, _ = run("item", rs, "Display::fmt")
        check(code == 1, "Display::fmt is not a name (Type::method)")
        code, out, _ = run("item", rs, "Point::fmt")
        check(code == 0 and "write!(f" in out, "trait impl member by Type::method")
        code, out, err_ = run("item", rs, "outer::deeper::deep")
        check(code == 0, "qualified module path")
        code, out, err_ = run("item", rs, "twin")
        check(code == 1 and "outer::twin" in err_ and "outer::deeper::twin" in err_, "ambiguous bare name lists candidates")
        code, out, err_ = run("item", rs, "inner")
        check(code == 0 and "pub fn inner() {}" in out, "exact top-level name beats suffix matches")
        code, out, err_ = run("item", rs, "nope")
        check(code == 1 and "not found" in err_, "missing symbol exit 1")

        # --- Python
        code, out, _ = run("outline", py)
        gr = L(PY_FIXTURE, "class Greeter")
        check(f"{gr}-{L(PY_FIXTURE, 'def plain')}  class Greeter  — Greets people." in out, "py class range")
        check(f"{L(PY_FIXTURE, '@staticmethod')}-{L(PY_FIXTURE, 'return \"hi')}    def Greeter.hello  — Say hello." in out, "py decorated method includes decorators")
        check("async def fetch  — Fetch it." in out, "py async def")
        code, out, _ = run("item", py, "Greeter.hello", "--mode", "contract")
        check("@staticmethod" in out and "def hello(name):" in out and '"""Say hello."""' in out and "return" not in out and out.rstrip().endswith("…"), "py contract")
        code, out, _ = run("item", py, "Greeter.hello", "--mode", "signature")
        check(out.split("\n", 1)[1].strip() == "def hello(name):", "py signature")
        code, out, _ = run("item", py, "Greeter.hello", "--mode", "doc")
        check('"""Say hello."""' in out, "py doc")
        code, out, _ = run("item", py, "Greeter", "--mode", "contract")
        check('"""Greets people."""' in out and "def hello(name):" in out and "def plain(self): return 1" in out, "py class contract")
        code, out, _ = run("item", py, "hello")
        check(code == 0 and "def hello(): pass" in out, "py bare name: exact top-level wins over Greeter.hello")
        code, out, err_ = run("item", py, "plain")
        check(code == 0 and "Greeter.plain" in out.split("\n")[0], "py bare method name when unique")

        # --- find: exact first, then suffix
        code, out, _ = run("find", "hello", "--root", tmp)
        lines = out.strip().split("\n")
        check(code == 0 and len(lines) == 2 and lines[0].endswith("def  hello  — ") is False and "  def  hello" in lines[0] and "Greeter.hello" in lines[1], "find exact then suffix")
        code, out, _ = run("find", "inner", "--root", tmp)
        lines = out.strip().split("\n")
        check(len(lines) == 2 and "  fn  inner" in lines[0] and "outer::inner" in lines[1], "find ambiguous")
        code, out, _ = run("find", "Point", "--root", tmp, "--kind", "struct")
        check(len(out.strip().split("\n")) == 1 and "struct  Point  — A point in space." in out, "find --kind")
        code, out, _ = run("find", "inner", "--root", tmp, "--limit", "1")
        check("1 more hits" in out, "find --limit")
        code, _, _ = run("find", "zzz_missing", "--root", tmp)
        check(code == 1, "find miss exit 1")

        # --- markdown
        code, out, _ = run("section", md, "--list")
        check("# Title" in out and "### `Sub` heading" in out and "not a heading" not in out and "yaml comment" not in out, "md headings skip fences and front matter")
        code, out, _ = run("section", md, "ADR-0150")
        check("Decided." in out and "# not a heading" in out and "### `Sub` heading" in out and "LRN-0073" not in out, "section by id, fences respected, subsection included")
        code, out, _ = run("section", md, "lrn-0073")
        check("body rule" in out and "§4" not in out, "section id is case-insensitive and stops at the next same-level heading")
        code, out, _ = run("section", md, "§4")
        check("four" in out, "section by §")
        code, out, _ = run("section", md, "sub heading")
        check("more" in out and "### `Sub` heading" in out, "section by text, backticks ignored")
        code, out, err_ = run("section", md, "nothing here")
        check(code == 1, "section miss")
        code, out, err_ = run("section", md, "the")
        check(code == 1 and "matches 3" in err_ or code == 1, "ambiguous section lists matches")
        code, out, _ = run("section", md, "Title")
        check("Decided." in out and "four" in out, "a level-1 section holds its subsections")

        # --- replace: round-trip, with and without docs
        for path, text, sym in ((rs, RUST_FIXTURE, "Point::new"), (py, PY_FIXTURE, "Greeter.hello")):
            lang, S, items = load(path)
            it = candidates(flatten(items), sym)[0]
            tmpf = os.path.join(tmp, "full.txt")
            with open(tmpf, "w", encoding="utf-8") as fh:
                fh.write(render(it, "full", S))
            code, out, _ = run("replace", path, sym, "--from-file", tmpf, "--with-docs")
            with open(path, encoding="utf-8") as fh:
                check(code == 0 and fh.read() == text, f"replace round-trip {sym}")
        newf = os.path.join(tmp, "new.txt")
        with open(newf, "w", encoding="utf-8") as fh:
            fh.write("pub fn new(label: &'a str) -> Self {\n    Point { label, x: 7 }\n}\n")
        code, out, _ = run("replace", rs, "Point::new", "--from-file", newf)
        with open(rs, encoding="utf-8") as fh:
            got = fh.read()
        check(code == 0 and re.fullmatch(r"replaced \S+:\d+-\d+ \(5 lines -> 3 lines\)\n", out) is not None, "replace report " + out.strip())
        check("/// Build one.\n    pub fn new(label: &'a str) -> Self {\n        Point { label, x: 7 }\n    }" in got, "replace keeps the doc and indents")
        check("#[inline]" not in got, "default replace swaps the attributes too")
        code, out, _ = run("replace", rs, "Point::new", "--from-file", newf, "--with-docs")
        with open(rs, encoding="utf-8") as fh:
            got = fh.read()
        check(code == 0 and "/// Build one." not in got and "x: 7" in got, "replace --with-docs drops the doc")
        code, _, err_ = run("replace", rs, "twin", "--from-file", newf)
        check(code == 1, "replace refuses ambiguity")
        code, _, _ = run("replace", rs, "missing_fn", "--from-file", newf)
        check(code == 1, "replace refuses a missing symbol")
        bad = os.path.join(tmp, "bad.txt")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("pub fn new() {\n")
        code, _, _ = run("replace", rs, "Point::new", "--from-file", bad)
        check(code == 2, "replace refuses a result that does not parse")
        with open(rs, encoding="utf-8") as fh:
            check(fh.read() == got, "file untouched after a refusal")

        # --- truncation, unknown extension, bad input
        code, out, _ = run("outline", rs, "--max-chars", "120")
        check("(truncated: " in out and "more chars — narrow the request)" in out and len(out) < 230, "truncation")
        txt = os.path.join(tmp, "x.txt")
        with open(txt, "w") as fh:
            fh.write("hi")
        code, _, err_ = run("outline", txt)
        check(code == 2 and "unsupported file type" in err_, "unknown extension exit 2")
        code, _, _ = run("outline", os.path.join(tmp, "missing.rs"))
        check(code == 2, "missing file exit 2")
        broken = os.path.join(tmp, "broken.rs")
        with open(broken, "w") as fh:
            fh.write("fn a() {\n")
        code, _, _ = run("outline", broken)
        check(code == 2, "unbalanced rust exit 2")

        # --- tokenizer corners
        src = "fn a() { let s = b\"}\"; let r = br#\"}\"#; let c = b'}'; let l: &'static str = \"\\\"}\"; let q = '\"'; }\nfn b() {}\n"
        bp = os.path.join(tmp, "t.rs")
        with open(bp, "w") as fh:
            fh.write(src)
        code, out, _ = run("outline", bp)
        check("1-1  fn a" in out and "2-2  fn b" in out, "byte strings, raw byte strings, byte chars, escaped quotes")

        # --- C#: types (nested, record, enum), members, overloads, doc comments
        cs = os.path.join(tmp, "d.cs")
        with open(cs, "w", encoding="utf-8") as fh:
            fh.write(CS_FIXTURE)
        code, out, _ = run("outline", cs)
        shape = L(CS_FIXTURE, "/// <summary>A shape.")
        check(code == 0 and f"{shape}-{L(CS_FIXTURE, 'public enum Color') + 1}    class Shape  — A shape." in out, "cs class range + doc")
        check("  const Shape.Max" in out and "  field Shape._braces" in out, "cs const and field; a string with braces does not confuse")
        check("  ctor Shape.Shape  — Make one." in out, "cs constructor")
        check("  method Shape.Area(int)  — Area of the unit shape." in out and "  method Shape.Area(int, int)  — Area of a w by h shape." in out,
              "cs overloads are named by parameter types")
        check("  property Shape.Name  — The name." in out and "  property Shape.Len" in out and "  event Shape.Changed" in out, "cs property, event")
        check("  struct Shape.Inner  — A nested type." in out and "    method Shape.Inner.Go  — Go." in out, "cs nested type and its member")
        check("  enum Shape.Color" in out and "record Point  — A point." in out and "record Person" in out and "  method Person.Hi" in out, "cs enum and records")
        check("Fake" not in out, "cs comments hide items")
        code, out, _ = run("item", cs, "Shape.Inner.Go", "--mode", "full")
        check(code == 0 and "public void Go() { }" in out and "/// <summary>Go.</summary>" in out, "cs item full with its doc")
        code, out, _ = run("item", cs, "Shape::Area(int, int)", "--mode", "signature")
        check(code == 0 and out.rstrip().endswith("public double Area(int w, int h)"), "cs signature of one overload (:: form)")
        code, out, _ = run("item", cs, "Shape.Area(int)", "--mode", "contract")
        check(code == 0 and "{ … }" in out and "return w" not in out and "unit shape" in out, "cs contract drops the block body")
        code, out, er = run("item", cs, "Shape.Area")
        check(code == 1 and "Shape.Area(int)" in er and "Shape.Area(int, int)" in er, "a bare overloaded name lists the overloads")
        code, out, _ = run("item", cs, "Shape", "--mode", "contract")
        check(code == 0 and "public class Shape<T> where T : class {" in out and "public double Area(int w, int h) => …;" in out
              and "public int Len { … }" in out and 'public string Name { get; set; } = "x";' in out and "public enum Color { Red, Green }" in out
              and "return w" not in out, "cs type contract: members with signatures, bodies elided, auto-property whole")
        code, out, _ = run("item", cs, "Point", "--mode", "doc")
        check(code == 0 and "A point." in out, "cs record doc")
        code, out, _ = run("item", cs, "Point")
        check(code == 0 and "public record Point(int X, int Y);" in out, "cs record full")
        code, out, _ = run("find", "Hi", "--root", tmp)
        check(code == 0 and "d.cs" in out and "method  Person.Hi" in out, "find reaches .cs files")
        repl = os.path.join(tmp, "go.txt")
        with open(repl, "w", encoding="utf-8") as fh:
            fh.write("public void Go() { var x = 1; }")
        code, out, _ = run("replace", cs, "Shape.Inner.Go", "--from-file", repl)
        check(code == 0 and "var x = 1;" in open(cs, encoding="utf-8").read(), "cs replace re-parses and writes")
        with open(cs, "w", encoding="utf-8") as fh:
            fh.write("class Broken { void M() { }\n")
        code, out, er = run("outline", cs)
        check(code == 2, "an unbalanced C# file is unusable input (exit 2)")

        # --- callers and search (rust-analyzer is never started here: --no-ra, a fake server, or a missing binary)
        env_ra = {k: os.environ.get(k) for k in (NO_RA_ENV, RA_CMD_ENV)}
        os.environ.pop(NO_RA_ENV, None)
        os.environ.pop(RA_CMD_ENV, None)
        try:
            cdir = os.path.join(tmp, "callers")
            os.makedirs(os.path.join(cdir, "target"))
            for n, t in (("lib.rs", CALLERS_RS), ("m.py", CALLERS_PY), ("S.cs", CALLERS_CS), ("P.cs", CALLERS_CS_PROP)):
                with open(os.path.join(cdir, n), "w", encoding="utf-8") as fh:
                    fh.write(t)
            with open(os.path.join(cdir, "target", "skip.py"), "w", encoding="utf-8") as fh:
                fh.write("helper(9)\n")
            rl = os.path.join(cdir, "lib.rs")
            code, out, er = run("callers", "Counter::bump", "--root", cdir, "--no-ra")
            lines = out.splitlines()
            check(code == 0 and len(lines) == 3 and all("[inferred]" in x for x in lines), "callers rust: three inferred rows")
            check(lines[0].startswith(f"{rl}:{L(CALLERS_RS, 'self.bump();')}  Counter::twice  [inferred]  — self.bump();"), "callers rust: enclosing item and trimmed line")
            check(any(x.startswith(f"{rl}:{L(CALLERS_RS, 'Counter::bump(self)')}  ") for x in lines), "callers rust: path call")
            check(any("  free  [inferred]  — c.bump();" in x for x in lines), "callers rust: free function caller")
            check(not any(x.startswith(f"{rl}:{L(CALLERS_RS, 'pub fn bump')}  ") for x in lines), "callers rust: the definition line is not reported")
            check(not any(x.startswith(f"{rl}:{L(CALLERS_RS, '// self.bump()')}  ") or x.startswith(f"{rl}:{L(CALLERS_RS, 'let s =')}  ") for x in lines), "callers rust: comment and string not reported")
            check("rust-analyzer unavailable (disabled by --no-ra): name search, rows marked inferred" in er, "callers rust: fallback is said on stderr")
            code, out, _ = run("callers", "run", "--root", cdir, "--no-ra")
            check(code == 0 and "  free  [inferred]  — let _ = run::<u8>();" in out and "fn run<T>" not in out, "callers rust: turbofish call, generic definition skipped")
            code, out, _ = run("callers", "helper", "--root", cdir)
            ls = out.splitlines()
            mp = os.path.join(cdir, "m.py")
            check(code == 0 and len(ls) == 3 and all("[inferred]" in x for x in ls), "callers python: three rows")
            check(f"{mp}:{L(CALLERS_PY, 'helper(4)')}  K.go  [inferred]  — return helper(4)" in out, "callers python: method caller")
            check(f"{mp}:{L(CALLERS_PY, 'helper(5)')}  top  [inferred]" in out and f"{mp}:{L(CALLERS_PY, 'helper(6)')}  <module>  [inferred]" in out, "callers python: function and module level")
            check("helper(1)" not in out and "helper(2)" not in out and "helper(3)" not in out and "skip.py" not in out, "callers python: docstring, comment, string, skipped dir")
            code, out, _ = run("callers", "Svc.Run", "--root", cdir)
            ls = out.splitlines()
            check(code == 0 and len(ls) == 2 and "Svc.Twice  [inferred]  — return Run(3) + this.Run(4);" in ls[0] and "Svc.Expr  [inferred]  — public int Expr() => Run(5);" in ls[1], "callers csharp: two callers, expression body found")
            check("Run(1)" not in out and "Run(2)" not in out and "int Run(int x)" not in out, "callers csharp: comment, string, definition not reported")
            code, out, _ = run("callers", "Fault.IsOutage", "--root", cdir)
            ls = out.splitlines()
            check(code == 0 and len(ls) == 3, "callers csharp property: pattern, member access and nameof found")
            check("Fault { IsOutage: true }" in out and "f.IsOutage" in out and "nameof(Fault.IsOutage)" in out, "callers csharp property: the three uses")
            check("in a comment" not in out and "in a string" not in out and "bool IsOutage { get; }" not in out, "callers csharp property: comment, string, definition not reported")
            code, out, _ = run("callers", "helper", "--root", cdir, "--limit", "1")
            check(code == 0 and len(out.splitlines()) == 2 and "(2 more call sites — raise --limit or narrow --root)" in out, "callers: cap line")
            code, out, er = run("callers", "helper", "--root", cdir, "--path", mp)
            check(code == 0 and len(out.splitlines()) == 3, "callers: --path names the defining file")
            # non-function members: every word use in code counts; comments, strings and the declaration do not
            mdir = os.path.join(tmp, "members")
            os.makedirs(mdir)
            for n, t in (("m.rs", MEMBERS_RS), ("m.py", MEMBERS_PY)):
                with open(os.path.join(mdir, n), "w", encoding="utf-8") as fh:
                    fh.write(t)

            def rows_of(*args: str) -> tuple[int, list[str], str]:
                code, out, er = run("callers", *args, "--root", mdir, "--no-ra")
                return code, sorted(int(x.split("  ")[0].rsplit(":", 1)[1]) for x in out.splitlines()), er  # type: ignore[return-value]

            def lines_of(text: str, *needles: str) -> list[int]:
                return sorted(L(text, n) for n in needles)

            code, ls, er = rows_of("S.f")
            check(code == 0 and ls == lines_of(MEMBERS_RS, "fn mk", "let S { f, .. }", "let a = S { f: 1", "s.f + a.f"), "callers rust field: `x.f`, `S { f: .. }`, `S { f, .. }` found; declaration, comment and string left out")
            code, ls, _ = rows_of("S.h")
            check(code == 0 and ls == lines_of(MEMBERS_RS, "fn mk", "let a = S { f: 1"), "callers rust field: a field after a generic type with a comma is a field")
            code, ls, _ = rows_of("LIMIT")
            check(code == 0 and ls == lines_of(MEMBERS_RS, "s.f + a.f"), "callers rust const: the use, not the declaration, comment or string")
            code, ls, _ = rows_of("E.A")
            check(code == 0 and ls == lines_of(MEMBERS_RS, "let _ = (E::A"), "callers rust enum variant: `Enum::Variant`")
            code, ls, _ = rows_of("S.MAX")
            check(code == 0 and ls == lines_of(MEMBERS_RS, "let _ = (E::A"), "callers rust associated const: `S::MAX`")
            code, ls, _ = rows_of("C.x")
            check(code == 0 and ls == lines_of(MEMBERS_RS, "let _ = (E::A"), "callers rust: a field of a struct-like variant")
            code, ls, _ = rows_of("label")
            check(code == 0 and ls == lines_of(MEMBERS_PY, "return self.label", "print(K().label"), "callers python property: attribute access without parentheses; defs, setter, comment, string left out")
            code, ls, _ = rows_of("K.size")
            check(code == 0 and ls == lines_of(MEMBERS_PY, "return self.label"), "callers python class attribute: `K.size`, not the annotated declaration")
            code, ls, _ = rows_of("mode")
            check(code == 0 and ls == lines_of(MEMBERS_PY, "return self.mode", "self.mode = v", "print(K().label"), "callers python class attribute: `self.mode` read and written, `K.mode`")
            code, ls, _ = rows_of("TIMEOUT")
            check(code == 0 and ls == lines_of(MEMBERS_PY, "return self.label", "from m import"), "callers python module constant: the bare name and the import; not the assignment, the string or the comment")
            code, out, er = run("callers", "never_called_anywhere", "--root", cdir)
            check(code == 1 and "no caller" in er and not out, "callers: none found is exit 1")
            code, _, er = run("callers", "(", "--root", cdir)
            check(code == 2, "callers: bad symbol is exit 2")
            code, _, er = run("callers", "helper", "--root", os.path.join(cdir, "nope"))
            check(code == 2, "callers: bad root is exit 2")
            # the rust-analyzer path, against the fake server of vr_ra.py (one incoming call, reported at line 17 of crates/a/src/lib.rs)
            rroot = os.path.join(tmp, "ra")
            os.makedirs(os.path.join(rroot, "crates", "a", "src"))
            with open(os.path.join(rroot, "Cargo.toml"), "w", encoding="utf-8") as fh:
                fh.write("[workspace]\n")
            lib = "".join(f"// line {i}\n" for i in range(1, 16)) + "fn run_loop() {\n    target_fn();\n}\nfn target_fn() {}\npub struct Rec { pub f: u8 }\nfn read(r: Rec) -> u8 { r.f }\n"
            with open(os.path.join(rroot, "crates", "a", "src", "lib.rs"), "w", encoding="utf-8") as fh:
                fh.write(lib)
            here = os.path.dirname(os.path.abspath(__file__))
            os.environ[RA_CMD_ENV] = shlex.join([sys.executable, os.path.join(here, "vr_ra.py"), "--fake-server"])
            code, out, er = run("callers", "target_fn", "--root", rroot, "--timeout", "30")
            check(code == 0 and "lib.rs:17  run_loop  [exact]  — target_fn();" in out and not er, "callers rust: rust-analyzer rows are exact")
            os.environ[RA_CMD_ENV] = shlex.join([sys.executable, os.path.join(here, "vr_ra.py"), "--fake-server", "hang"])
            code, out, er = run("callers", "target_fn", "--root", rroot, "--timeout", "2")
            check(code == 0 and "rust-analyzer unavailable (rust-analyzer timed out after 2 s)" in er and "run_loop  [inferred]" in out, "callers rust: a hung server falls back to the name search")
            os.environ[RA_CMD_ENV] = os.path.join(tmp, "no-such-server")
            code, out, er = run("callers", "target_fn", "--root", rroot)
            check(code == 0 and "rust-analyzer unavailable (cannot start" in er and "[inferred]" in out, "callers rust: a server that cannot start falls back")
            # a field is used without call parentheses: rust-analyzer references (the declaration left out), not incoming calls
            os.environ[RA_CMD_ENV] = shlex.join([sys.executable, os.path.join(here, "vr_ra.py"), "--fake-server"])
            code, out, er = run("callers", "Rec.f", "--root", rroot, "--timeout", "30")
            check(code == 0 and out.splitlines() == [f"{os.path.join(rroot, 'crates', 'a', 'src', 'lib.rs')}:21  read  [exact]  — fn read(r: Rec) -> u8 {{ r.f }}"] and not er,
                  "callers rust field: rust-analyzer references are the rows, not the incoming calls, and the declaration is left out")
            os.environ[RA_CMD_ENV] = shlex.join([sys.executable, os.path.join(here, "vr_ra.py"), "--fake-server", "hang"])
            code, out, er = run("callers", "Rec.f", "--root", rroot, "--timeout", "2")
            check(code == 0 and "rust-analyzer unavailable (rust-analyzer timed out after 2 s)" in er and out.splitlines() == [f"{os.path.join(rroot, 'crates', 'a', 'src', 'lib.rs')}:21  read  [inferred]  — fn read(r: Rec) -> u8 {{ r.f }}"],
                  "callers rust field: a hung server falls back to the word search")
            os.environ.pop(RA_CMD_ENV, None)

            sdir = os.path.join(tmp, "search")
            os.makedirs(sdir)
            for n, t in (("s.rs", SEARCH_RS), ("s.py", SEARCH_PY)):
                with open(os.path.join(sdir, n), "w", encoding="utf-8") as fh:
                    fh.write(t)
            code, out, _ = run("search", "retry budget", "--root", sdir)
            ls = out.splitlines()
            check(code == 0 and len(ls) == 4, "search: all keywords required, four items match")
            check(ls[0].split("  ")[2] == "retry_budget" and ls[1].split("  ")[2] == "retry_budget_py", "search: both keywords in the name rank first")
            check("— Parses the retry budget from the config." in ls[0], "search: row shows the first doc line holding a keyword")
            check(any("struct  Retry  — A retry budget holder." in x for x in ls), "search: match in the doc only (name has one keyword)")
            check(any("def  other  — Computes the budget for retry loops." in x for x in ls), "search: match in the doc only")
            check(not any("retry_only" in x or "helper" in x for x in ls), "search: one keyword missing, or only in a body, does not match")
            code, out, _ = run("search", "retry budget", "--root", sdir, "--kind", "struct")
            check(code == 0 and len(out.splitlines()) == 1 and "struct  Retry" in out, "search: --kind filter")
            code, out, _ = run("search", "RETRY", "--root", sdir, "--limit", "2")
            check(code == 0 and "more hits" in out and len(out.splitlines()) == 3, "search: case-insensitive, cap line")
            code, out, er = run("search", "budget_of_retry", "--root", sdir)
            check(code == 1 and not out, "search: a word only in a body is not found")
            code, _, _ = run("search", "   ", "--root", sdir)
            check(code == 2, "search: no keyword is exit 2")
        finally:
            for k, v in env_ra.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    saved = {k: os.environ.pop(k, None) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR", "ASD_DOSSIER", "ASD_RUN_KEY", TS_ENV)}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["ASD_PROFILES_DIR"] = os.path.join(tmp, "no-profiles")
            ts_selftest(check, run, L, tmp, saved.get(TS_ENV))
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    if fails:
        sys.stderr.write("selftest FAILED:\n" + "\n".join(f"  - {f}" for f in fails) + "\n")
        return 1
    print("selftest ok")
    return 0


TS_FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "shared", "test", "fixtures", "ts-nav")


def ts_selftest(check, run, L, tmp: str, compiler: str | None) -> None:
    """TypeScript and JavaScript on the fixture project shared/test/fixtures/ts-nav (tsconfig with a `@/*` path
    alias, overloads, classes, arrow-function exports, re-exports, .tsx, .mts, .js), the scanner always, the compiler
    when CODE_NAV_TS names a typescript.js at the start of the selftest; and the repository-profile gates."""
    root = os.path.join(tmp, "ts-nav")
    shutil.copytree(TS_FIXTURE, root)
    math_ts = os.path.join(root, "src", "lib", "math.ts")
    text = open(math_ts, encoding="utf-8").read()
    os.environ[TS_ENV] = "off"
    _TS_CACHE.clear()

    code, out, _ = run("outline", math_ts)
    check(code == 0 and f"{L(text, '/** Adds two')}-{L(text, 'return /[{}]+/') + 1}  function add  — Adds two numbers, or joins two strings." in out,
          "ts: overloads and the implementation are one item; regex and template braces do not confuse")
    check(f"{L(text, '/** Shape of')}-{L(text, 'return { id: x.id') + 1}  function shape" in out, "ts: a brace in a generic or the return type is not the body")
    check("function double  — Doubles a number." in out and "function parseConfig  — Parses a config file." in out,
          "ts: an exported arrow function is a function")
    check("  property Calc.sum  — The total so far." in out and "  constructor Calc.constructor" in out
          and "  method Calc.plus" in out and "  get Calc.total:get" in out and "  set Calc.total:set" in out
          and "  method Calc.reset  — Resets to zero." in out and "  method Calc.of" in out, "ts: class members")
    check("interface RunOptions" in out and "  method RunOptions.onItem" in out and "type Key" in out and "enum Color" in out
          and "  function Tools.trim  — Trims both ends." in out and "function main" in out, "ts: interface, type, enum, namespace, default export")
    check(out.rstrip().split("\n")[-1].startswith("note: TypeScript read by code_nav's own scanner"), "ts: the scanner fallback is said in the output")
    code, out, _ = run("item", math_ts, "add", "--mode", "contract")
    check(code == 0 and out.count("export function add(") == 3 and "{ … }" in out and "const t" not in out and "The string form." in out,
          "ts: contract of an overloaded function: every signature with its JSDoc, the body elided")
    code, out, _ = run("item", math_ts, "Calc", "--mode", "contract")
    check(code == 0 and "plus(n: number): this { … }" in out and "reset = (): void => { … }" in out and "this.sum = start" not in out
          and "/** Adds `n` and returns this calculator. */" in out, "ts: class contract")
    code, out, _ = run("item", math_ts, "double | Calc.total:get", "--mode", "contract")
    check(code == 0 and "export const double = (n: number): number => …" in out and "get total(): number { … }" in out,
          "ts: expression-bodied arrow contract; an accessor by its :get name")
    code, out, _ = run("item", math_ts, "parseConfig", "--mode", "signature")
    check(code == 0 and out.split("\n")[1] == "export const parseConfig = async (path: string): Promise<Record<string, unknown>> =>", "ts: signature")
    code, out, _ = run("item", math_ts, "RunOptions.timeout", "--mode", "doc")
    check(code == 0 and "Seconds before the run stops." in out, "ts: doc of an interface member")
    code, out, _ = run("outline", os.path.join(root, "src", "components", "Button.tsx"))
    check(code == 0 and "function Button  — A button that shows its label." in out and "function Page  — The page." in out
          and "type Props" in out, "tsx: JSX text with an apostrophe, arrow component, default export function")
    code, out, _ = run("outline", os.path.join(root, "src", "lib", "index.ts"))
    check(code == 0 and "re-export add" in out and "re-export Calculator" in out and "re-export RunOptions" in out
          and 're-export * from "./util.mjs"' in out and "re-export util" in out, "ts: re-exports")
    code, out, _ = run("outline", os.path.join(root, "src", "legacy.js"))
    check(code == 0 and "function greet  — Greets someone." in out and "function shout" in out, "js: function and function expression")
    code, out, _ = run("find", "clamp", "--root", root)
    check(code == 0 and "util.mts:1  function  clamp  — Clamps" in out, "find reaches .mts")
    code, out, _ = run("find", "add", "--root", root)
    check(code == 0 and "math.ts:4  function  add" in out and "index.ts:1  re-export  add" in out, "find: the definition and the re-export")
    code, out, _ = run("search", "config empty", "--root", root)
    check(code == 0 and "function  parseConfig" in out, "search reads JSDoc")
    code, out, er = run("callers", "add", "--root", root, "--path", math_ts)
    use_ts = open(os.path.join(root, "src", "use.ts"), encoding="utf-8").read()
    rows = [x for x in out.splitlines() if "[inferred]" in x]
    check(code == 0 and len(rows) == 4 and f"use.ts:{L(use_ts, 'return add(2, 3)')}  useIt  [inferred]" in out
          and "Button.tsx:9  Button  [inferred]" in out and "TypeScript compiler unavailable" in er,
          "ts callers by name search: overload signatures, comment and string left out")
    # non-function members: property access and destructuring, without call parentheses
    mem = os.path.join(tmp, "ts-members")
    os.makedirs(os.path.join(mem, "src"))
    for n, t in (("tsconfig.json", '{"compilerOptions": {"target": "ES2022", "module": "ESNext", "moduleResolution": "Bundler", "allowJs": true, "strict": true, "noEmit": true}, "include": ["src/**/*"]}'),
                 ("src/m.ts", MEMBERS_TS), ("src/c.js", MEMBERS_JS)):
        with open(os.path.join(mem, n), "w", encoding="utf-8") as fh:
            fh.write(t)

    def ts_rows(*args: str) -> tuple[list[str], str]:
        code, out, er = run("callers", *args, "--root", mem)
        found = [re.match(r".*:(\d+)  .*  \[(\w+)\]  — ", x) for x in out.splitlines()]
        return ([f"{m.group(1)}/{m.group(2)}" for m in found if m] if code == 0 else [f"exit {code}"]), er

    def ts_member_checks(how: str) -> None:
        ls = lambda *ns: [f"{L(MEMBERS_TS, n)}/{how}" for n in ns]  # noqa: E731
        rows, _ = ts_rows("Box.size")
        check(rows == ls("const { size } = b", "return b.size"), f"ts property ({how}): destructuring and property access; declaration, comment, string left out")
        rows, _ = ts_rows("Box.label")
        check(rows == ls("return b.size"), f"ts getter ({how}): property access")
        rows, _ = ts_rows("LIMIT")
        check(rows == ls("export const cap"), f"ts const ({how}): the use, not the declaration")
        rows, _ = ts_rows("Cfg.port")
        check(rows == [f"{L(MEMBERS_JS, 'const { port }')}/{how}", f"{L(MEMBERS_JS, 'return port')}/{how}"] if how == "inferred" else rows == [f"{L(MEMBERS_JS, 'const { port }')}/{how}"],
              f"js getter ({how}): destructuring")

    ts_member_checks("inferred")
    repl = os.path.join(tmp, "dbl.txt")
    with open(repl, "w", encoding="utf-8") as fh:
        fh.write("export const double = (n: number): number => n + n")
    code, out, _ = run("replace", math_ts, "double", "--from-file", repl)
    check(code == 0 and "n + n" in open(math_ts, encoding="utf-8").read() and "/** Doubles a number. */" in open(math_ts, encoding="utf-8").read(),
          "ts replace keeps the JSDoc")
    with open(repl, "w", encoding="utf-8") as fh:
        fh.write("export const double = (n: number => {")
    before = open(math_ts, encoding="utf-8").read()
    code, _, _ = run("replace", math_ts, "double", "--from-file", repl)
    check(code == 2 and open(math_ts, encoding="utf-8").read() == before, "ts replace refuses a result that does not parse")

    if compiler and os.path.isfile(compiler):
        os.environ[TS_ENV] = compiler
        for fp in walk_sources(root):
            _TS_CACHE.clear()
            os.environ[TS_ENV] = "off"
            _, scan, _ = run("outline", fp)
            os.environ[TS_ENV] = compiler
            _, comp, _ = run("outline", fp)
            check(comp.strip() and "note:" not in comp and comp == "\n".join(scan.splitlines()[:-1]) + "\n",
                  f"ts: scanner and compiler outlines agree on {os.path.relpath(fp, root)}")
        code, out, er = run("callers", "add", "--root", root, "--path", math_ts)
        check(code == 0 and "Button.tsx:9  Button  [exact]" in out and "useIt  [exact]" in out and "[inferred]" not in out
              and not er, "ts callers by the LanguageService: through the `@/` path alias, rows exact")
        _TS_CACHE.clear()
        ts_member_checks("exact")
    else:
        print("code_nav selftest: TypeScript compiler checks skipped (set CODE_NAV_TS to a typescript/lib/typescript.js to run them)")

    # --- repository profile gates (refusals exit 3)
    os.environ[TS_ENV] = "off"
    prof = os.path.join(tmp, "profile.json")
    os.environ["ASD_PROFILE"] = prof
    try:
        with open(prof, "w") as fh:
            fh.write('{"nav": {"contract": "off"}}')
        code, _, er = run("item", math_ts, "add", "--mode", "contract")
        check(code == EXIT_PROFILE and "no contract here" in er and "nav.contract: off" in er, "profile: contract off refuses contract mode")
        code, out, _ = run("item", math_ts, "add", "--mode", "full")
        check(code == 0 and "const t" in out, "profile: contract off leaves full mode")
        code, out, _ = run("item", math_ts, "add | Calc", "--mode", "doc")
        check(code == EXIT_PROFILE and out.count("no contract here") == 2, "profile: a refusal per symbol in a multi-symbol call")
        with open(prof, "w") as fh:
            fh.write('{"nav": {"contract": "surface"}}')
        code, _, er = run("item", math_ts, "add", "--mode", "contract")
        check(code == EXIT_PROFILE and "outside the build's contract surface" in er and "read the code" in er,
              "profile: contract surface refuses a symbol outside the surface (no dossier here)")
        with open(prof, "w") as fh:
            fh.write('{"nav": {"structural": false}}')
        code, _, er = run("outline", math_ts)
        check(code == EXIT_PROFILE and "nav.structural is false" in er, "profile: structural off refuses outline")
        code, _, _ = run("find", "add", "--root", root)
        check(code == EXIT_PROFILE, "profile: structural off refuses find")
        code, out, _ = run("item", math_ts, "add", "--mode", "contract")
        check(code == 0 and "{ … }" in out, "profile: structural off leaves contract mode")
        code, _, _ = run("outline", os.path.join(os.path.dirname(TS_FIXTURE), "..", "..", "..", "README.md"))
        check(code == 0, "profile: markdown outline is not code navigation")
        with open(prof, "w") as fh:
            fh.write('{"nav": {"contract": "sometimes"}}')
        code, _, er = run("item", math_ts, "add", "--mode", "contract")
        check(code == 2 and "profile does not load" in er, "profile: a bad profile is unusable input, never a silent default")
    finally:
        os.environ.pop("ASD_PROFILE", None)


# ---------------------------------------------------------------- main


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--max-chars", type=int, default=DEFAULT_MAX, help="cut the output here (0 = unlimited)")
    ap = argparse.ArgumentParser(description="Navigate and edit code by item instead of by file.")
    ap.add_argument("--selftest", action="store_true", help="run the built-in checks")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("outline", parents=[common], help="every item with its line range")
    p.add_argument("file")
    p = sub.add_parser("item", parents=[common], help="one item")
    p.add_argument("file")
    p.add_argument("symbol")
    p.add_argument("--mode", choices=["full", "contract", "doc", "signature", "members"], default="full")
    p = sub.add_parser("find", parents=[common], help="where a symbol is defined")
    p.add_argument("symbol")
    p.add_argument("--root", default=".")
    p.add_argument("--kind")
    p.add_argument("--limit", type=int, default=40)
    p = sub.add_parser("callers", parents=[common], help="the call sites of a function")
    p.add_argument("symbol")
    p.add_argument("--root", default=".")
    p.add_argument("--path", help="the file that defines it, when the name is ambiguous")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--timeout", type=float, default=20.0, help="seconds for the whole rust-analyzer (or TypeScript compiler) attempt, server start included")
    p.add_argument("--no-ra", action="store_true", help="skip rust-analyzer: name search only")
    p = sub.add_parser("search", parents=[common], help="keywords in item names and doc comments")
    p.add_argument("keywords")
    p.add_argument("--root", default=".")
    p.add_argument("--kind")
    p.add_argument("--limit", type=int, default=40)
    p = sub.add_parser("section", parents=[common], help="one markdown section")
    p.add_argument("file")
    p.add_argument("heading", nargs="?", default="")
    p.add_argument("--list", action="store_true", help="print the headings only")
    p = sub.add_parser("replace", parents=[common], help="replace one item")
    p.add_argument("file")
    p.add_argument("symbol")
    p.add_argument("--from-file", required=True)
    p.add_argument("--with-docs", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    try:
        a = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    if a.selftest:
        return selftest()
    handlers = {"outline": cmd_outline, "item": cmd_item, "find": cmd_find, "callers": cmd_callers, "search": cmd_search, "section": cmd_section, "replace": cmd_replace}
    if a.cmd is None:
        ap.print_usage(sys.stderr)
        return 2
    if a.cmd == "section" and not a.list and not a.heading:
        err("section needs a HEADING_OR_ID, or --list")
        return 2
    try:
        return handlers[a.cmd](a)
    except Unusable as exc:
        err(str(exc))
        return 2
    except ProfileRefusal as exc:
        err(str(exc))
        return EXIT_PROFILE
    finally:
        if TS_NOTES:
            sys.stdout.write("note: TypeScript read by code_nav's own scanner, not the compiler ("
                             + "; ".join(sorted(TS_NOTES))[:300] + "); a construct the scanner does not know can be missing\n")
            TS_NOTES.clear()


if __name__ == "__main__":
    sys.exit(main())
