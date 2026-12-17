#!/usr/bin/env python3
"""Stage a contract surface for a blind test author from the source file (#519).

A surface under `.agent-staging/contract-support/` is the bytes of the source file at the
contract commit, never the output of a navigation tool (code_item / code_outline cut long
items; an author then returns GAP: for a shape past the cut). This script writes it from
`git show <ref>:<path>` with an optional line range, and re-checks it against the source.

  stage_surface.py stage --root X --ref SHA --name grant PATH[:START-END] ...
      writes X/.agent-staging/contract-support/surface-<name>.md and prints its path
  stage_surface.py stage --root X --ref SHA --name grant PATH#Type[,Type2] ...
      stages only the declarations of those types and the types they reach in the same file
      (a type-alias chain included), as line ranges with their doc comments, not the whole file (#825)
  stage_surface.py check --root X FILE...
      exit 1 when a staged surface differs from its source slice, or ends mid-item
      (unbalanced braces/brackets in the slice)
  stage_surface.py --selftest

Each staged part is `<!-- stage_surface: PATH @ REF lines A-B of N -->` then the lines verbatim.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile

DECL_KEYWORDS = r"(?:class|record|struct|enum|interface|trait|type|union)"
PASCAL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+\b")
MAX_DECL = 20000
HEADER = re.compile(r"^<!-- stage_surface: (?P<path>.+) @ (?P<ref>\S+) lines (?P<a>\d+)-(?P<b>\d+) of (?P<n>\d+) -->$")


def show(root: str, ref: str, path: str) -> list[str]:
    done = subprocess.run(["git", "-C", root, "show", "%s:%s" % (ref, path)], capture_output=True)
    if done.returncode != 0:
        raise SystemExit("stage_surface: git show %s:%s failed: %s" % (ref, path, done.stderr.decode().strip()))
    return done.stdout.decode("utf-8", errors="replace").splitlines(keepends=True)


def decl_end(text: str, start: int) -> int:
    """End offset of the declaration that starts at `start`: the `;` at depth 0, or the `}` that closes
    its body. A `type` alias runs on past a `}` while the next line continues it with `|` or `&`."""
    is_alias = re.match(r"\s*type\b", text[start:start + 12]) is not None
    depth = 0
    limit = min(len(text), start + MAX_DECL)
    for i in range(start, limit):
        c = text[i]
        if c in "({[":
            depth += 1
        elif c in ")}]":
            depth -= 1
            if c == "}" and depth <= 0 and not is_alias:
                return i + 1
            if c == "}" and depth <= 0 and not re.match(r"\s*[|&]", text[i + 1:i + 40]):
                return i + 1
        elif c == ";" and depth <= 0:
            return i + 1
        elif c == "\n" and is_alias and depth <= 0 and i > start and text[start:i].rstrip().endswith(("}", ")", "]", ">")) \
                and not re.match(r"\s*[|&]", text[i + 1:i + 40]):
            return i
    return limit


def declarations(text: str) -> dict[str, list[tuple[int, int]]]:
    """Every declared type name of `text` with the (start, end) offsets of each declaration."""
    found: dict[str, list[tuple[int, int]]] = {}
    for m in re.finditer(r"\b%s\s+([A-Za-z_][A-Za-z0-9_]*)" % DECL_KEYWORDS, text):
        found.setdefault(m.group(1), []).append((m.start(), decl_end(text, m.start())))
    return found


def code_names(text: str) -> set[str]:
    """PascalCase names in the non-comment, non-string code of `text`."""
    names: set[str] = set()
    for raw in text.splitlines():
        code = re.sub(r'"[^"]*"|//.*$', "", raw)
        if not code.lstrip().startswith(("//", "#", "*", "/*", "--")):
            names.update(PASCAL.findall(code))
    return names


def reach(seeds: list[str], pool: list[str]) -> tuple[set[str], set[str]]:
    """The names a surface reaches, per symbol (#825). Start from the PascalCase names of `seeds`; for each
    name a text of `pool` declares, add the names of that declaration only (not of the whole file). Returns
    (reached, declared): every name reached, and the subset a pool text declares. Names a file merely
    imports, or declares and no reached declaration uses, are never followed."""
    index: dict[str, list[str]] = {}
    for text in pool:
        for name, spans in declarations(text).items():
            index.setdefault(name, []).extend(text[a:b] for a, b in spans)
    reached: set[str] = set()
    todo = list(code_names("\n".join(seeds)))
    while todo:
        name = todo.pop()
        if name in reached:
            continue
        reached.add(name)
        for body in index.get(name, []):
            todo.extend(n for n in code_names(body) if n not in reached)
    return reached, {n for n in reached if n in index}


def symbol_ranges(src: list[str], symbols: list[str]) -> list[tuple[int, int]]:
    """1-based line ranges of the declarations of `symbols` and the same-file declarations they reach,
    each widened upward over its doc comment and attribute lines, merged and sorted."""
    text = "".join(src)
    starts = [0]
    for line in src:
        starts.append(starts[-1] + len(line))
    decls = declarations(text)
    want: set[str] = set()
    todo = list(symbols)
    spans: list[tuple[int, int]] = []
    while todo:
        name = todo.pop()
        if name in want or name not in decls:
            continue
        want.add(name)
        for a, b in decls[name]:
            todo.extend(code_names(text[a:b]))
            first = max(i for i in range(len(src)) if starts[i] <= a)
            last = max(i for i in range(len(src)) if starts[i] < max(b, a + 1))
            while first > 0 and src[first - 1].lstrip().startswith(("///", "//", "/**", "*", "#", "@", "[")):
                first -= 1
            spans.append((first + 1, last + 1))
    spans.sort()
    merged: list[tuple[int, int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def parse_spec(spec: str) -> tuple[str, int | None, int | None]:
    m = re.fullmatch(r"(.+?):(\d+)-(\d+)", spec)
    return (m.group(1), int(m.group(2)), int(m.group(3))) if m else (spec, None, None)


def balanced(lines: list[str]) -> bool:
    """False when the slice opens more braces/brackets/parens than it closes (cut mid-item)."""
    text = re.sub(r'"(?:\\.|[^"\\])*"', '""', "".join(l for l in lines if not l.lstrip().startswith(("//", "#"))))
    return all(text.count(o) <= text.count(c) for o, c in ("{}", "[]", "()"))


def parts_of(text: str) -> list[tuple[dict, list[str]]]:
    parts: list[tuple[dict, list[str]]] = []
    for line in text.splitlines(keepends=True):
        m = HEADER.match(line.rstrip("\n"))
        if m:
            parts.append((m.groupdict(), []))
        elif parts:
            parts[-1][1].append(line)
    return parts


def stage(root: str, ref: str, name: str, specs: list[str]) -> str:
    out = []
    for spec in specs:
        if "#" in spec:
            path, _, names = spec.partition("#")
            src = show(root, ref, path)
            ranges = symbol_ranges(src, [n for n in names.split(",") if n])
            if not ranges:
                raise SystemExit("stage_surface: no declaration of %s in %s" % (names, path))
            for a, b in ranges:
                out.append("<!-- stage_surface: %s @ %s lines %d-%d of %d -->\n" % (path, ref, a, b, len(src)))
                out.extend(src[a - 1:b])
                if not out[-1].endswith("\n"):
                    out.append("\n")
            continue
        path, a, b = parse_spec(spec)
        src = show(root, ref, path)
        a, b = a or 1, min(b or len(src), len(src))
        out.append("<!-- stage_surface: %s @ %s lines %d-%d of %d -->\n" % (path, ref, a, b, len(src)))
        out.extend(src[a - 1:b])
        if out and not out[-1].endswith("\n"):
            out.append("\n")
    target = os.path.join(root, ".agent-staging", "contract-support", "surface-%s.md" % name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write("".join(out))
    return target


def check(root: str, file: str) -> list[str]:
    bad: list[str] = []
    parts = parts_of(open(file, encoding="utf-8", errors="replace").read())
    if not parts:
        return ["%s: no stage_surface header; stage it with stage_surface.py stage, not from tool output" % file]
    for meta, body in parts:
        a, b, n = int(meta["a"]), int(meta["b"]), int(meta["n"])
        src = show(root, meta["ref"], meta["path"])
        if len(src) != n:
            bad.append("%s: %s has %d lines at %s, header says %d" % (file, meta["path"], len(src), meta["ref"], n))
        elif [l.rstrip("\n") for l in src[a - 1:b]] != [l.rstrip("\n") for l in body]:
            bad.append("%s: %s lines %d-%d differ from the source (%d staged, %d expected)"
                       % (file, meta["path"], a, b, len(body), b - a + 1))
        elif not balanced(body):
            bad.append("%s: %s lines %d-%d end mid-item (unbalanced brackets); widen the range"
                       % (file, meta["path"], a, b))
    return bad


def selftest() -> int:
    fails: list[str] = []

    def ok(name: str, cond: bool, detail: object = "") -> None:
        if not cond:
            fails.append("%s %s" % (name, detail))

    with tempfile.TemporaryDirectory() as tmp:
        def git(*a: str) -> None:
            subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                           check=True, capture_output=True)
        git("init", "-q")
        src = "public record A(int X);\npublic class B\n{\n    int F();\n}\n"
        with open(os.path.join(tmp, "a.cs"), "w") as fh:
            fh.write(src)
        git("add", "a.cs")
        git("commit", "-qm", "x")
        target = stage(tmp, "HEAD", "t", ["a.cs"])
        ok("whole file staged verbatim", open(target).read().endswith(src), open(target).read())
        ok("whole file checks clean", check(tmp, target) == [], check(tmp, target))
        cut = stage(tmp, "HEAD", "cut", ["a.cs:1-3"])
        ok("a slice ending mid-item is reported", any("mid-item" in b for b in check(tmp, cut)), check(tmp, cut))
        full = stage(tmp, "HEAD", "rng", ["a.cs:2-5"])
        ok("a whole-item range is clean", check(tmp, full) == [], check(tmp, full))
        with open(target, "a") as fh:
            fh.write("extra\n")
        txt = open(target).read().replace("int F();", "int G();")
        with open(target, "w") as fh:
            fh.write(txt)
        ok("a doctored surface is reported", any("differ" in b for b in check(tmp, target)), check(tmp, target))
        raw = os.path.join(tmp, "raw.md")
        with open(raw, "w") as fh:
            fh.write(src)
        big = ("public record Wide(Used U);\npublic record Used(LeafNode L);\npublic record LeafNode(int X);\n"
               "/// doc\npublic record Other(Far F);\n"
               )
        with open(os.path.join(tmp, "big.cs"), "w") as fh:
            fh.write(big)
        git("add", "big.cs")
        git("commit", "-qm", "y")
        sym = open(stage(tmp, "HEAD", "sym", ["big.cs#Used"])).read()
        ok("a symbol stages its declaration chain", "record Used" in sym and "record LeafNode" in sym, sym)
        ok("a symbol leaves unreached declarations out", "Other" not in sym and "Wide" not in sym, sym)
        ok("a symbol surface checks clean", check(tmp, stage(tmp, "HEAD", "sym", ["big.cs#Used"])) == [])
        ok("a surface with no header is reported", any("no stage_surface header" in b for b in check(tmp, raw)))
    for f in fails:
        print("SELFTEST FAIL", f)
    print("selftest: %d failure(s)" % len(fails))
    return 1 if fails else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--selftest"]:
        return selftest()
    import argparse
    ap = argparse.ArgumentParser(prog="stage_surface.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("stage")
    st.add_argument("--root", required=True)
    st.add_argument("--ref", required=True)
    st.add_argument("--name", required=True)
    st.add_argument("specs", nargs="+")
    ck = sub.add_parser("check")
    ck.add_argument("--root", required=True)
    ck.add_argument("files", nargs="+")
    ns = ap.parse_args(argv)
    if ns.cmd == "stage":
        print(stage(ns.root, ns.ref, ns.name, ns.specs))
        return 0
    bad = [b for f in ns.files for b in check(ns.root, f)]
    print("\n".join(bad) if bad else "stage_surface: %d surface(s) match their source" % len(ns.files))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
