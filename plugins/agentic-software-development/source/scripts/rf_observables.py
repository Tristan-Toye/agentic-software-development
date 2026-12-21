#!/usr/bin/env python3
"""Measure what a style finding cites: body length, nesting, parameters and branches of the changed functions.

The style reviewer must name an observable (nesting depth, body length against the file's
norm) for every change request, and today it estimates them by reading, which is the
step a measurement does better. This script finds every function or method that overlaps
a line the build added or changed between `--base` and `--head` (source files outside
tests only) and measures it on the file as it reads at `--head`, next to the file's own
norm (median and 90th percentile of body length and nesting over all its functions, test
modules excluded). It reports CURRENT-STATE locations (`path:line`), never diff text, so
the lens stays blind to the history. A flag is a reason to look, never a verdict: the lens
judges it, and an unjudged flag is not a change request.

# Usage

    rf_observables.py --root DIR --base SHA [--head HEAD] [--max N=30] [--field] [--out FILE.json] [--log DOSSIER]
    rf_observables.py --selftest

Prints one line per big file, then one line per FLAGGED function, worst first, at most `--max`
lines in all (the rest are counted on a `... <n> more` line, never dropped silently):

    path  file 1006 code lines, 1006 added by this change  [big-file]
    path:line  qname  body 84 (file median 18, p90 61)  nest 5  params 3  branches 21  [long, deep]

then one summary line for the build log:

    STYLE-OBSERVABLES: <n> functions measured in <k> files, <m> flagged (long 2, deep 1) | ... none flagged
    STYLE-OBSERVABLES: ... , 2 big files            (appended when a changed file is big)
    STYLE-OBSERVABLES: ... , 1 files not parsed     (appended when a changed file did not parse)
    STYLE-OBSERVABLES: not measured — <why>         (no changed file is source this script reads)

Source this script reads: `.rs`, `.py`, `.cs`, and TypeScript and JavaScript (`.ts .tsx .mts
.cts .js .jsx .mjs .cjs`; a `.d.ts` file and a generated file are skipped).

`--out FILE.json` writes every measured function, flagged or not. `--field` prints the same
as one `OBSERVABLES: |` payload block for the pass that answers the `style` questions.

# Measures

- `body` — non-blank, non-comment lines of the body (a Python docstring is not counted).
- `nest` — the deepest block nesting inside the body: brace depth for Rust and C# (strings
  and comments masked; the function's own braces are depth 0, so an `if` block is 1), nested
  compound statements for Python (an `elif` stays on its `if`'s level). For TypeScript only a
  statement block is a level: a `{` that follows `)`, `=>`, `else`, `try`, `catch`, `finally` or
  `do`. An object literal, a type literal and a JSX expression are not a level.
- `params` — parameter count, without `self`, `&self`, `&mut self`, `cls`, `this`. A
  destructured TypeScript parameter (`{ a, b }: Props`) is one parameter.
- `branches` — `if` (so `else if` and `elif` too), `for`/`foreach`, `while`, `loop`, `catch`
  or `except`, `&&`, `||`, `and`, `or` and the C# and TypeScript `?:`; a `match` or `switch`
  counts 1, its arms do not. (A Rust struct literal counts as one brace level; a Rust closure
  `||` as one branch.)

# Flags

`long` body > max(2 x file median, 40); `deep` nest >= 4; `wide` params >= 7; `branchy`
branches >= 15. `big-file` is a flag on a file, not on a function: the file has 400 or more
code lines at `--head` and this change added 100 or more of its lines. A file that big holds
more than one reason to change; the lens judges whether it has a seam.

# What the gate holds

A flag is for the lens. Two facts are for `fact_gate.py` (kind `long-function`, `gated()`), because
a number decides them and no reader has to:

- a function that this change wrote, with a body longer than the limit;
- a function that was already longer than the limit, and that this change made longer by more
  than a fifth of the limit.

The limit is the profile's `review.function_lines` (default 100 body lines). A function is this
change's when the file at `--base` has no function of that name and the change wrote half of its
lines or more; a function that only moved with its file is not. Growth is the body at `--head`
minus the body at `--base`. No baseline of old code is needed: an old long function is held only
when a change makes it worse.

Exit codes: 0 the report printed (flags or none); 2 unusable input (not a git repository,
an unknown base).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import tokenize
from collections import Counter

import code_nav
import review_signals

EXTS = {".rs", ".py", ".cs", *code_nav.TS_EXTS}
EXTRA_TEST = re.compile(r"(^|/)[^/]*Tests?(/|\.cs$)|(^|/)conftest\.py$|\.(g|Designer|generated)\.cs$|(^|/)Migrations/"
                        r"|\.d\.[cm]?ts$|\.(gen|generated)\.[cm]?[jt]sx?$")
FN_KINDS = {"fn", "def", "async def", "method", "ctor", "operator", *code_nav.TS_FN_KINDS, "get", "set"}
FLAG_ORDER = ["long", "deep", "wide", "branchy"]
BIG_FILE_LINES = 400  # code lines of the file at --head
BIG_FILE_ADDED = 100  # lines of it this change added
FUNCTION_LINES = 100  # the default of the profile's `review.function_lines`: the body lines the gate allows
SELF_PARAM = re.compile(r"^(?:&\s*(?:'\w+\s+)?(?:mut\s+)?|mut\s+)?self\b(?:\s*:.*)?$|^(?:cls|this)$", re.S)

BRACE_BRANCH = [
    re.compile(r"\bif\b"), re.compile(r"\b(?:match|switch)\b"), re.compile(r"\b(?:for|foreach|while|loop)\b"),
    re.compile(r"\bcatch\b"), re.compile(r"&&"), re.compile(r"\|\|"),
]
CS_TERNARY = re.compile(r"\s\?\s")
TS_BRANCH = [
    re.compile(r"\bif\b"), re.compile(r"\bswitch\b"), re.compile(r"\b(?:for|while)\b"),
    re.compile(r"\bcatch\b"), re.compile(r"&&"), re.compile(r"\|\|"), CS_TERNARY,
]
TS_BLOCK_WORD = re.compile(r"\b(?:else|try|finally|do|catch)$")


# ---------------------------------------------------------------- parsing and masking


def parse_text(path: str, text: str) -> tuple[str, "code_nav.Source", list]:
    """(lang, Source, items) for source text read from git rather than from disk."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".rs":
        p = code_nav.RustParser(text)
        return "rust", p.S, p.parse(0, len(text), "")
    if ext == ".cs":
        p = code_nav.CSharpParser(text)
        return "csharp", p.S, p.parse(0, len(text), "")
    if ext in code_nav.TS_EXTS:
        p = code_nav.TsParser(text)
        return "ts", p.S, p.parse(0, len(text), "")
    return "python", code_nav.Source(text), code_nav.parse_python(text)


def py_mask(text: str) -> str:
    """Comments and string contents blanked, newlines and length kept."""
    out = list(text)
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT or tok.type == tokenize.STRING or tokenize.tok_name.get(tok.type) == "FSTRING_MIDDLE":
                a = starts[tok.start[0] - 1] + tok.start[1]
                b = starts[tok.end[0] - 1] + tok.end[1]
                for k in range(a, min(b, len(out))):
                    if out[k] != "\n":
                        out[k] = " "
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return text
    return "".join(out)


def mask_for(lang: str, text: str) -> str:
    if lang == "rust":
        return code_nav.rust_mask(text)[0]
    if lang == "csharp":
        return code_nav.csharp_mask(text)[0]
    if lang == "ts":
        return code_nav.ts_mask(text)[0]
    return py_mask(text)


def count_lines(masked: str) -> int:
    return sum(1 for ln in masked.split("\n") if ln.strip())


def brace_depth(masked: str) -> int:
    depth = best = 0
    for c in masked:
        if c == "{":
            depth += 1
            best = max(best, depth)
        elif c == "}":
            depth -= 1
    return best


def ts_block_depth(masked: str) -> int:
    """Deepest nesting of statement blocks in TypeScript.

    A `{` opens a block when it follows `)`, `=>`, `else`, `try`, `catch`, `finally` or `do`.
    Any other `{` is an object literal, a type literal or a JSX expression, and is not a level.
    """
    depth = best = 0
    stack: list[bool] = []
    for i, c in enumerate(masked):
        if c == "{":
            j = i - 1
            while j >= 0 and masked[j] in " \t\r\n":
                j -= 1
            block = j >= 0 and (masked[j] == ")" or masked[max(0, j - 1):j + 1] == "=>"
                                or bool(TS_BLOCK_WORD.search(masked[max(0, j - 7):j + 1])))
            stack.append(block)
            if block:
                depth += 1
                best = max(best, depth)
        elif c == "}" and stack and stack.pop():
            depth -= 1
    return best


def ts_param_count(sig: str, name: str) -> int:
    """Parameters of a TypeScript function, method or arrow function (`sig` masked).

    A destructured object or array is one parameter, and so is a bare arrow parameter
    (`x => x`). A `this` parameter is not counted.
    """
    i = sig.find(name)
    i = 0 if i < 0 else i + len(name)
    # `const f: T = async (a, b) =>`: the parameters follow the assignment, not the type
    depth, j = 0, i
    while j < len(sig):
        c = sig[j]
        if sig.startswith("=>", j):
            j += 2
            continue
        if c in "([{<":
            depth += 1
        elif c in ")]}>":
            depth -= 1
        elif c == "=" and depth == 0 and sig[j + 1:j + 2] != "=" and sig[j - 1:j] not in ("=", "!", "<", ">"):
            i = j + 1
            break
        j += 1
    angle, start, j = 0, -1, i
    while j < len(sig):
        c = sig[j]
        if sig.startswith("=>", j):
            break
        if c == "<":
            angle += 1
        elif c == ">":
            angle -= 1
        elif c == "(" and angle <= 0:
            start = j
            break
        j += 1
    if start < 0:
        bare = re.sub(r"\basync\b", "", sig[i:j]).strip()
        return 1 if sig.startswith("=>", j) and re.fullmatch(r"[A-Za-z_$][\w$]*", bare) else 0
    parts, cur, depth, j = [], [], 0, start + 1
    while j < len(sig):
        c = sig[j]
        if sig.startswith("=>", j):
            cur.append("=>")
            j += 2
            continue
        if c in "([{<":
            depth += 1
        elif c in ")]}>":
            if depth == 0 and c == ")":
                break
            depth -= 1
        if c == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        j += 1
    parts.append("".join(cur))
    return sum(1 for p in parts if p.strip() and not re.match(r"this\b", p.strip()))


def param_count(sig: str, name: str) -> int:
    """Parameters of a Rust or C# signature, without the receiver."""
    i = sig.find(name)
    i = 0 if i < 0 else i + len(name)
    angle = 0
    start = -1
    while i < len(sig):
        c = sig[i]
        if sig.startswith("->", i) or sig.startswith("=>", i):
            i += 2
            continue
        if c == "<":
            angle += 1
        elif c == ">":
            angle -= 1
        elif c == "(" and angle <= 0:
            start = i
            break
        i += 1
    if start < 0:
        return 0
    parts, cur, depth = [], [], 0
    for c in sig[start + 1:]:
        if c in "([{<":
            depth += 1
        elif c in ")]}>":
            if depth == 0 and c == ")":
                break
            depth -= 1
        if c == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    parts.append("".join(cur))
    parts = [re.sub(r"#\[[^\]]*\]\s*", "", p).strip() for p in parts]
    return sum(1 for p in parts if p and not SELF_PARAM.match(p))


# ---------------------------------------------------------------- measuring


def py_nest(stmts: list, lines: list[str]) -> int:
    """Deepest nesting of compound statements; an `elif` shares its `if`'s level."""
    best = 0

    def walk(body: list, d: int) -> None:
        nonlocal best
        for st in body:
            if isinstance(st, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try,
                               ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, getattr(ast, "TryStar", ast.Try),
                               getattr(ast, "Match", ast.If))):
                best = max(best, d + 1)
                kids = [getattr(st, "body", [])]
                if isinstance(st, getattr(ast, "Match", ())):
                    for case in st.cases:
                        walk(case.body, d + 2)
                    best = max(best, d + 2) if st.cases else best
                    continue
                for h in getattr(st, "handlers", []):
                    walk(h.body, d + 1)
                walk(kids[0], d + 1)
                for extra in ("orelse", "finalbody"):
                    sub = getattr(st, extra, [])
                    if (extra == "orelse" and isinstance(st, ast.If) and len(sub) == 1 and isinstance(sub[0], ast.If)
                            and lines[sub[0].lineno - 1].lstrip().startswith("elif")):
                        walk(sub, d)  # elif: same level
                    else:
                        walk(sub, d + 1)
    walk(stmts, 0)
    return best


def py_branches(fn: ast.AST) -> int:
    n = 0
    for node in ast.walk(fn):
        if node is fn:
            continue
        if isinstance(node, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)):
            n += 1
        elif isinstance(node, getattr(ast, "Match", ())):
            n += 1
        elif isinstance(node, ast.BoolOp):
            n += len(node.values) - 1
    return n


def py_params(fn: ast.AST) -> int:
    a = fn.args  # type: ignore[attr-defined]
    names = [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]
    if a.vararg:
        names.append(a.vararg.arg)
    if a.kwarg:
        names.append(a.kwarg.arg)
    if names and names[0] in ("self", "cls") and (a.posonlyargs + a.args)[:1] and (a.posonlyargs + a.args)[0].arg == names[0]:
        names = names[1:]
    return len(names)


def functions_of(path: str, text: str) -> list[dict]:
    """Every non-test function of one file, measured."""
    lang, S, items = parse_text(path, text)
    masked = mask_for(lang, text)
    lines = text.split("\n")
    nodes: dict[int, ast.AST] = {}
    if lang == "python":
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                nodes[node.lineno] = node
    out: list[dict] = []

    def walk(its: list, in_test: bool) -> None:
        for it in its:
            test = in_test or "cfg(test)" in text[S.line_start(it.head):it.sig_end]
            if it.kind in FN_KINDS and not test:
                m = measure(it, lang, S, masked, text, lines, nodes)
                if m:
                    m["path"] = path
                    out.append(m)
            walk(it.children, test)
    walk(items, False)
    return out


def measure(it, lang: str, S, masked: str, text: str, lines: list[str], nodes: dict) -> dict | None:
    first = S.line(it.sig_start)
    last = max(it.end_line, S.line(max(it.end - 1, 0)))
    rec = {"name": it.name, "qname": it.qname, "line": first, "end_line": last}
    if lang == "python":
        node = nodes.get(first)
        if node is None:
            return None
        body_nodes = node.body
        if (body_nodes and isinstance(body_nodes[0], ast.Expr) and isinstance(getattr(body_nodes[0], "value", None), ast.Constant)
                and isinstance(body_nodes[0].value.value, str)):
            body_nodes = body_nodes[1:]
        b0 = S.line(it.sig_end) + 1
        doc_end = it.docs and S.line(it.docs[0][1])
        if doc_end:
            b0 = doc_end + 1
        region = "\n".join(masked.split("\n")[b0 - 1:last]) if b0 <= last else ""
        rec.update(body=count_lines(region), nest=py_nest(body_nodes, lines), params=py_params(node), branches=py_branches(node))
        return rec
    sig = text[it.sig_start:it.sig_end]
    if it.open is not None:
        body = masked[it.open + 1:max(it.end - 1, it.open + 1)]
    else:
        body = masked[it.sig_end:it.end]
    if lang == "ts":
        rec.update(body=count_lines(body), nest=ts_block_depth(body),
                   params=ts_param_count(masked[it.sig_start:it.sig_end], it.name),
                   branches=sum(len(p.findall(body)) for p in TS_BRANCH))
        return rec
    branches = sum(len(p.findall(body)) for p in BRACE_BRANCH)
    if lang == "csharp":
        branches += len(CS_TERNARY.findall(body))
    rec.update(body=count_lines(body), nest=brace_depth(body), params=param_count(sig, it.name), branches=branches)
    return rec


def percentile(vals: list[int], q: float) -> int:
    s = sorted(vals)
    return s[min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))]


def median(vals: list[int]) -> int:
    s = sorted(vals)
    return s[(len(s) - 1) // 2]


def flags_for(m: dict, norm: dict) -> list[str]:
    out = []
    if m["body"] > max(2 * norm["body_median"], 40):
        out.append("long")
    if m["nest"] >= 4:
        out.append("deep")
    if m["params"] >= 7:
        out.append("wide")
    if m["branches"] >= 15:
        out.append("branchy")
    return out


# ---------------------------------------------------------------- the report


def scan(root: str, base: str, head: str) -> tuple[list[dict], int, dict]:
    """(every measured function that overlaps an added line, with norm and flags; files scanned;
    the file-level facts: `big` files, `unparsed` paths and the `unread` note when nothing was read)."""
    paths, added = review_signals.added_lines(root, base, head)
    measured: list[dict] = []
    files = 0
    extra: dict = {"big": [], "unparsed": [], "unread": ""}
    for p in paths:
        if os.path.splitext(p)[1] not in EXTS or review_signals.TEST_PATH.search(p) or EXTRA_TEST.search(p) or p not in added:
            continue
        try:
            text = review_signals.git(root, "show", f"{head}:{p}")
            fns = functions_of(p, text)
        except (ValueError, code_nav.Unusable, SyntaxError, IndexError, RecursionError):
            extra["unparsed"].append(p)
            continue
        files += 1
        code_lines = count_lines(mask_for(parse_lang(p), text))
        if code_lines >= BIG_FILE_LINES and len(added[p]) >= BIG_FILE_ADDED:
            extra["big"].append({"path": p, "code_lines": code_lines, "added": len(added[p])})
        if not fns:
            continue
        norm = {
            "body_median": median([f["body"] for f in fns]), "body_p90": percentile([f["body"] for f in fns], 0.9),
            "nest_median": median([f["nest"] for f in fns]), "nest_p90": percentile([f["nest"] for f in fns], 0.9),
        }
        for f in fns:
            wrote = sum(1 for n in added[p] if f["line"] <= n <= f["end_line"])
            if wrote:
                f["norm"] = norm
                f["flags"] = flags_for(f, norm)
                f["added"] = wrote
                measured.append(f)
    extra["big"].sort(key=lambda b: (-b["code_lines"], b["path"]))
    if not files and not extra["unparsed"]:
        extra["unread"] = review_signals.unread_note(paths)
    return measured, files, extra


def function_limit(root: str) -> int:
    """The profile's `review.function_lines`, or the default when no profile loads."""
    try:
        import repo_profile
        return int(repo_profile.load(root)["review"]["function_lines"])
    except Exception:  # a profile that does not load stops the session elsewhere
        return FUNCTION_LINES


def gated(root: str, base: str, head: str, limit: int | None = None) -> list[dict]:
    """The items `fact_gate.py` holds a change for: a function the change wrote with a body over LIMIT, and a
    function already over LIMIT that the change made longer by more than a fifth of LIMIT."""
    limit = limit or function_limit(root)
    at_base: dict[str, dict[str, int]] = {}

    def base_bodies(path: str) -> dict[str, int]:
        if path not in at_base:
            try:
                at_base[path] = {f["qname"]: f["body"] for f in functions_of(path, review_signals.git(root, "show", f"{base}:{path}"))}
            except (ValueError, code_nav.Unusable, SyntaxError, IndexError, RecursionError):
                at_base[path] = {}  # no such file at the base, or one that does not parse
        return at_base[path]

    out = []
    for f in scan(root, base, head)[0]:
        if f["body"] <= limit:
            continue
        before = base_bodies(f["path"]).get(f["qname"])
        new = before is None and 2 * f["added"] >= f["end_line"] - f["line"] + 1
        if before is None and not new or before is not None and f["body"] - before <= limit // 5:
            continue
        what = "this change wrote it" if new else "this change made it %d lines longer (it was %d)" % (f["body"] - before, before)
        out.append({"kind": "long-function", "key": "%s %s" % (f["path"], f["qname"]), "where": "%s:%d" % (f["path"], f["line"]), "new": new,
                    "text": "the body of %s is %d lines, the limit is %d; %s" % (f["qname"], f["body"], limit, what)})
    return out


def parse_lang(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return {".rs": "rust", ".cs": "csharp", ".py": "python"}.get(ext, "ts")


def render(measured: list[dict], files: int, cap: int, extra: dict | None = None) -> tuple[list[str], str]:
    extra = extra or {"big": [], "unparsed": [], "unread": ""}
    flagged = sorted((m for m in measured if m["flags"]), key=lambda m: (-len(m["flags"]), -m["body"], -m["nest"], m["path"], m["line"]))
    every = [
        f"{b['path']}  file {b['code_lines']} code lines, {b['added']} added by this change  [big-file]" for b in extra["big"]
    ] + [
        f"{m['path']}:{m['line']}  {m['qname']}  body {m['body']} (file median {m['norm']['body_median']}, p90 {m['norm']['body_p90']})"
        f"  nest {m['nest']}  params {m['params']}  branches {m['branches']}  [{', '.join(m['flags'])}]"
        for m in flagged
    ]
    lines = every[:cap]
    if len(every) > cap:
        lines.append(f"... {len(every) - cap} more (raise --max to list them)")
    if extra["unread"]:
        return lines, f"STYLE-OBSERVABLES: not measured — {extra['unread']}"
    head = f"STYLE-OBSERVABLES: {len(measured)} functions measured in {files} files, "
    if flagged:
        c = Counter(f for m in flagged for f in m["flags"])
        head += f"{len(flagged)} flagged (" + ", ".join(f"{f} {c[f]}" for f in FLAG_ORDER if c[f]) + ")"
    else:
        head += "none flagged"
    if extra["big"]:
        head += f", {len(extra['big'])} big files"
    if extra["unparsed"]:
        head += f", {len(extra['unparsed'])} files not parsed"
    return lines, head


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Measured files and functions (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
    return "OBSERVABLES: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    check("params skip the receiver", param_count("fn f(&self, a: u32, b: Vec<(A, B)>) -> X", "f") == 2)
    check("params: generics and Fn bounds", param_count("fn f<F: Fn(i32) -> i32>(x: F, y: u8)", "f") == 2)
    check("params: C# and empty", param_count("public int Add(int a, Dictionary<string, int> b)", "Add") == 2
          and param_count("void Run()", "Run") == 0)
    check("brace depth", brace_depth("{ if a { for b { x } } }") == 3 and brace_depth("") == 0)

    deep_rs = ("fn calm() {\n    let a = 1;\n}\n\n"
               "fn nasty(a: u8, b: u8) {\n    if a > 1 && b > 2 {\n        for i in 0..a {\n            while b > 0 {\n"
               "                if i == 3 || b == 4 {\n                    match a { _ => {} }\n                }\n            }\n        }\n    }\n}\n")
    fns = {f["name"]: f for f in functions_of("src/x.rs", deep_rs)}
    n = fns["nasty"]
    check("rust: nest, params and branches", n["nest"] == 6 and n["params"] == 2 and n["branches"] == 7, n)
    check("rust: body counts non-blank lines", fns["calm"]["body"] == 1 and n["body"] == 9, (fns["calm"]["body"], n["body"]))
    check("rust: a brace in a string or comment is masked",
          functions_of("a.rs", 'fn s() {\n    let x = "{{{{ if ";\n    // { { {\n}\n')[0]["nest"] == 0)

    py = ("class K:\n    def m(self, a, b):\n        \"\"\"Doc.\"\"\"\n        if a:\n            for x in b:\n"
          "                if x and a or b:\n                    pass\n        elif b:\n            pass\n        return 1 if a else 2\n")
    pm = functions_of("k.py", py)[0]
    check("python: nest, params, branches", pm["nest"] == 3 and pm["params"] == 2 and pm["branches"] == 7, pm)
    check("python: the docstring is not body", pm["body"] == 7, pm["body"])

    cs = "class A {\n  public int F(int a, int b) {\n    if (a > b) { return a ? 1 : 2; }\n    return b;\n  }\n}\n"
    cm = functions_of("A.cs", cs)[0]
    check("csharp: params, branches, nest", cm["params"] == 2 and cm["branches"] == 2 and cm["nest"] == 1, cm)

    check("typescript params: a function, a destructured object and a callback type",
          ts_param_count("export async function load(id: string, opts: { a: number; b?: string }): Promise<T>", "load") == 2
          and ts_param_count("export function Control({ enabled, onSave }: Props)", "Control") == 1
          and ts_param_count("run(cb: (a: number, b: number) => void, n = 1, ...rest: string[])", "run") == 3)
    check("typescript params: an arrow bound to a typed name, a bare arrow parameter, none",
          ts_param_count("export const save: Handler<A, B> = async (input: Input, ctx: Ctx): Promise<R> =>", "save") == 2
          and ts_param_count("const pick = <T,>(items: T[], at: number) =>", "pick") == 2
          and ts_param_count("const twice = x =>", "twice") == 1 and ts_param_count("constructor()", "constructor") == 0,
          (ts_param_count("export const save: Handler<A, B> = async (input: Input, ctx: Ctx): Promise<R> =>", "save"),
           ts_param_count("const pick = <T,>(items: T[], at: number) =>", "pick"), ts_param_count("const twice = x =>", "twice")))
    check("typescript nesting counts blocks, not object literals",
          ts_block_depth("if (a) { for (const x of xs) { go({ a: { b: { c: 1 } } }) } } else { stop() }") == 2
          and ts_block_depth("return { a: { b: { c: { d: 1 } } } }") == 0
          and ts_block_depth("items.map((i) => { try { go(i) } catch { stop() } finally { end() } })") == 2)
    ts = ("import { z } from \"zod\"\n\n"
          "export async function loadThing(id: string, opts: { a: number }): Promise<Thing | null> {\n"
          "  if (!id) return null\n"
          "  // a comment with { braces { and if\n"
          "  for (const r of await rows(id)) {\n"
          "    if (r.a && r.b) {\n"
          "      try {\n"
          "        await go({ a: 1, b: { c: \"if {\" } })\n"
          "      } catch (err) {\n"
          "        throw new Error(\"x\", { cause: err })\n"
          "      }\n"
          "    }\n"
          "  }\n"
          "  return opts.a > 1 ? first(id) : null\n"
          "}\n\n"
          "export const Control = ({ enabled, onSave }: Props) => {\n"
          "  return <Switch checked={enabled} onCheckedChange={(v) => { onSave(v) }} />\n"
          "}\n\n"
          "class Repo {\n  constructor(private readonly db: Db) {}\n"
          "  find(id: string, deep: boolean): Row | undefined {\n    return this.db.find((r) => r.id === id)\n  }\n}\n")
    tfs = {f["qname"]: f for f in functions_of("web/thing.tsx", ts)}
    lt = tfs.get("loadThing", {})
    check("typescript: a function is measured", lt.get("nest") == 3 and lt.get("params") == 2 and lt.get("branches") == 6
          and lt.get("body") == 11, lt)
    check("typescript: an arrow component, a constructor and a method", tfs.get("Control", {}).get("params") == 1
          and tfs.get("Control", {}).get("nest") == 1 and tfs.get("Repo.find", {}).get("params") == 2
          and "Repo.constructor" in tfs, {k: (v["params"], v["nest"]) for k, v in tfs.items()})

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "src"))

        def run(*a: str) -> None:
            subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a], capture_output=True, check=True)
        run("init", "-q")
        run("commit", "-q", "--allow-empty", "-m", "base")
        big = "fn big(a: u8) {\n" + "    if a > 1 { if a > 2 { if a > 3 { if a > 4 { let _z = 1; } } } }\n" * 45 + "}\n"
        with open(os.path.join(repo, "src", "lib.rs"), "w") as fh:
            fh.write("fn small() {\n    let a = 1;\n}\n\n" + big + "\n#[cfg(test)]\nmod tests {\n    fn t() {}\n}\n")
        os.makedirs(os.path.join(repo, "tests"))
        with open(os.path.join(repo, "tests", "a_test.rs"), "w") as fh:
            fh.write(big)
        run("add", "-A")
        run("commit", "-q", "-m", "change")
        measured, files, extra = scan(repo, "HEAD~1", "HEAD")
        lines, summary = render(measured, files, 30, extra)
        check("a range: two functions measured in one file, tests skipped", len(measured) == 2 and files == 1, (len(measured), files))
        check("a range: the line", len(lines) == 1 and lines[0].startswith("src/lib.rs:5  big  body 45 (file median 1, p90 45)  nest 4  params 1  branches 180  [long, deep, branchy]"), lines)
        check("a range: the summary", summary == "STYLE-OBSERVABLES: 2 functions measured in 1 files, 1 flagged (long 1, deep 1, branchy 1)", summary)
        check("the payload field is one block", field_block(lines, summary).startswith("OBSERVABLES: |\n  STYLE-OBSERVABLES:"))
        check("a cap never drops silently", render(measured, files, 0)[0] == ["... 1 more (raise --max to list them)"])
        check("none flagged", render([m for m in measured if not m["flags"]], 1, 30)[1].endswith("none flagged"))
        outp = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~1", "--out", outp])
        check("--out writes every measured function", len(json.load(open(outp))) == 2)
        dos = os.path.join(repo, "W-1.md")
        with open(dos, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--root", repo, "--base", "HEAD~1", "--log", dos])
        got = open(dos, encoding="utf-8").read()
        check("--log appends the summary line, as printed", f"- {summary}\n" in got, got)
        check("--log says it wrote it", "build log: 1 line(s) written" in out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~1", "--log", dos])
        check("--log run twice adds nothing", open(dos, encoding="utf-8").read() == got)
        with contextlib.redirect_stderr(io.StringIO()):
            check("an unknown base exits 2", main(["--root", repo, "--base", "nope"]) == 2)
        # TypeScript in a range: a big new file, a spec that is skipped, and a range with no readable source
        os.makedirs(os.path.join(repo, "web"))
        rows = "".join(f"export function row{i}(a: number): number {{\n  return a + {i}\n}}\n" for i in range(140))
        with open(os.path.join(repo, "web", "repo.ts"), "w") as fh:
            fh.write(rows)
        with open(os.path.join(repo, "web", "repo.spec.ts"), "w") as fh:
            fh.write(rows)
        with open(os.path.join(repo, "web", "types.d.ts"), "w") as fh:
            fh.write(rows)
        run("add", "-A")
        run("commit", "-q", "-m", "ts")
        measured, files, extra = scan(repo, "HEAD~1", "HEAD")
        lines, summary = render(measured, files, 30, extra)
        check("typescript: the source file is measured, the spec and the declaration file are not",
              files == 1 and len(measured) == 140, (files, len(measured)))
        check("typescript: a big new file is one line", lines == ["web/repo.ts  file 420 code lines, 420 added by this change  [big-file]"], lines)
        check("typescript: the summary names the big file",
              summary == "STYLE-OBSERVABLES: 140 functions measured in 1 files, none flagged, 1 big files", summary)
        with open(os.path.join(repo, "web", "repo.ts"), "a") as fh:
            fh.write("export function last(a: number): number {\n  return a\n}\n")
        with open(os.path.join(repo, "notes.kt"), "w") as fh:
            fh.write("fun a() {}\n")
        run("add", "-A")
        run("commit", "-q", "-m", "small edit")
        measured, files, extra = scan(repo, "HEAD~1", "HEAD")
        check("a small edit to a big file is not a big-file flag", extra["big"] == [] and len(measured) == 1, (extra, len(measured)))
        run("rm", "-q", "web/repo.ts")
        with open(os.path.join(repo, "notes.kt"), "a") as fh:
            fh.write("fun b() {}\n")
        run("add", "-A")
        run("commit", "-q", "-m", "kt only")
        measured, files, extra = scan(repo, "HEAD~1", "HEAD")
        check("a range with no source this script reads says not measured", render(measured, files, 30, extra)[1]
              == "STYLE-OBSERVABLES: not measured — no file this check reads among the 1 changed non-test files (.kt 1)",
              render(measured, files, 30, extra)[1])

    # what the gate holds: a long function that the change wrote, or made longer
    with tempfile.TemporaryDirectory() as tmp:
        def git(*a: str) -> None:
            subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", *a], capture_output=True, check=True)

        def ts_fn(name: str, body: int) -> str:
            return "export function %s(a: number): number {\n%s  return a\n}\n\n" % (name, "".join("  a += %d\n" % i for i in range(body - 1)))

        def write(sizes: dict[str, int]) -> None:
            with open(os.path.join(tmp, "src", "a.ts"), "w", encoding="utf-8") as fh:
                fh.write("".join(ts_fn(name, body) for name, body in sizes.items()))
            git("add", "-A")
            git("commit", "-q", "-m", "c")
        os.makedirs(os.path.join(tmp, "src"))
        git("init", "-q")
        write({"old": 14, "grown": 14, "shrunk": 20, "calm": 3})
        write({"old": 15, "grown": 18, "shrunk": 16, "calm": 4, "fresh": 12})
        held = {g["key"]: g for g in gated(tmp, "HEAD~1", "HEAD", 10)}
        check("gate: a long function that the change wrote, and one that it made longer by more than a fifth of the limit",
              sorted(held) == ["src/a.ts fresh", "src/a.ts grown"], sorted(held))
        check("gate: the item says which of the two it is",
              held.get("src/a.ts fresh", {}).get("new") is True and held["src/a.ts fresh"]["text"] == "the body of fresh is 12 lines, the limit is 10; this change wrote it"
              and held.get("src/a.ts grown", {}).get("new") is False
              and held["src/a.ts grown"]["text"] == "the body of grown is 18 lines, the limit is 10; this change made it 4 lines longer (it was 14)", held)
        check("gate: an older long function that the change touches or shortens is not held, and no function under the limit is",
              not {"src/a.ts old", "src/a.ts shrunk", "src/a.ts calm"} & set(held), sorted(held))
        check("gate: the limit decides", gated(tmp, "HEAD~1", "HEAD", 20) == [], gated(tmp, "HEAD~1", "HEAD", 20))
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--field", action="store_true", help="print the OBSERVABLES payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write every measured function as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_observables: --root and --base are required", file=sys.stderr)
        return 2
    try:
        measured, files, extra = scan(os.path.abspath(args.root), args.base, args.head)
    except ValueError as err:
        print(f"rf_observables: {err}", file=sys.stderr)
        return 2
    lines, summary = render(measured, files, args.max, extra)
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(measured + [dict(b, flags=["big-file"]) for b in extra["big"]], fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
