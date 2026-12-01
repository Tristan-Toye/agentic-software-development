#!/usr/bin/env python3
"""Measure what the style lens cites: body length, nesting, parameters and branches of the changed functions.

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

Prints one line per FLAGGED function, worst first, at most `--max` of them (the rest are
counted on a `... <n> more` line, never dropped silently):

    path:line  qname  body 84 (file median 18, p90 61)  nest 5  params 3  branches 21  [long, deep]

then one summary line for the build log:

    STYLE-OBSERVABLES: <n> functions measured in <k> files, <m> flagged (long 2, deep 1) | ... none flagged

`--out FILE.json` writes every measured function, flagged or not. `--field` prints the same
as one `OBSERVABLES: |` payload block for the style lens.

# Measures

- `body` — non-blank, non-comment lines of the body (a Python docstring is not counted).
- `nest` — the deepest block nesting inside the body: brace depth for Rust and C# (strings
  and comments masked; the function's own braces are depth 0, so an `if` block is 1), nested
  compound statements for Python (an `elif` stays on its `if`'s level).
- `params` — parameter count, without `self`, `&self`, `&mut self`, `cls`, `this`.
- `branches` — `if` (so `else if` and `elif` too), `for`/`foreach`, `while`, `loop`, `catch`
  or `except`, `&&`, `||`, `and`, `or` and the C# `?:`; a `match` or `switch` counts 1, its
  arms do not. (A Rust struct literal counts as one brace level; a Rust closure `||` as one branch.)

# Flags

`long` body > max(2 x file median, 40); `deep` nest >= 4; `wide` params >= 7; `branchy`
branches >= 15.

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

EXTS = {".rs", ".py", ".cs"}
EXTRA_TEST = re.compile(r"(^|/)[^/]*Tests?(/|\.cs$)|(^|/)conftest\.py$|\.(g|Designer|generated)\.cs$|(^|/)Migrations/")
FN_KINDS = {"fn", "def", "async def", "method", "ctor", "operator"}
FLAG_ORDER = ["long", "deep", "wide", "branchy"]
SELF_PARAM = re.compile(r"^(?:&\s*(?:'\w+\s+)?(?:mut\s+)?|mut\s+)?self\b(?:\s*:.*)?$|^(?:cls|this)$", re.S)

BRACE_BRANCH = [
    re.compile(r"\bif\b"), re.compile(r"\b(?:match|switch)\b"), re.compile(r"\b(?:for|foreach|while|loop)\b"),
    re.compile(r"\bcatch\b"), re.compile(r"&&"), re.compile(r"\|\|"),
]
CS_TERNARY = re.compile(r"\s\?\s")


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


def scan(root: str, base: str, head: str) -> tuple[list[dict], int]:
    """(every measured function that overlaps an added line, with norm and flags; files scanned)."""
    paths, added = review_signals.added_lines(root, base, head)
    measured: list[dict] = []
    files = 0
    for p in paths:
        if os.path.splitext(p)[1] not in EXTS or review_signals.TEST_PATH.search(p) or EXTRA_TEST.search(p) or p not in added:
            continue
        try:
            text = review_signals.git(root, "show", f"{head}:{p}")
            fns = functions_of(p, text)
        except (ValueError, code_nav.Unusable, SyntaxError):
            continue
        files += 1
        if not fns:
            continue
        norm = {
            "body_median": median([f["body"] for f in fns]), "body_p90": percentile([f["body"] for f in fns], 0.9),
            "nest_median": median([f["nest"] for f in fns]), "nest_p90": percentile([f["nest"] for f in fns], 0.9),
        }
        for f in fns:
            if any(f["line"] <= n <= f["end_line"] for n in added[p]):
                f["norm"] = norm
                f["flags"] = flags_for(f, norm)
                measured.append(f)
    return measured, files


def render(measured: list[dict], files: int, cap: int) -> tuple[list[str], str]:
    flagged = sorted((m for m in measured if m["flags"]), key=lambda m: (-len(m["flags"]), -m["body"], -m["nest"], m["path"], m["line"]))
    lines = [
        f"{m['path']}:{m['line']}  {m['qname']}  body {m['body']} (file median {m['norm']['body_median']}, p90 {m['norm']['body_p90']})"
        f"  nest {m['nest']}  params {m['params']}  branches {m['branches']}  [{', '.join(m['flags'])}]"
        for m in flagged[:cap]
    ]
    if len(flagged) > cap:
        lines.append(f"... {len(flagged) - cap} more (raise --max to list them)")
    head = f"STYLE-OBSERVABLES: {len(measured)} functions measured in {files} files, "
    if flagged:
        c = Counter(f for m in flagged for f in m["flags"])
        head += f"{len(flagged)} flagged (" + ", ".join(f"{f} {c[f]}" for f in FLAG_ORDER if c[f]) + ")"
    else:
        head += "none flagged"
    return lines, head


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Measured functions (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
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
        measured, files = scan(repo, "HEAD~1", "HEAD")
        lines, summary = render(measured, files, 30)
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
        measured, files = scan(os.path.abspath(args.root), args.base, args.head)
    except ValueError as err:
        print(f"rf_observables: {err}", file=sys.stderr)
        return 2
    lines, summary = render(measured, files, args.max)
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(measured, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
