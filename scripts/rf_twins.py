#!/usr/bin/env python3
"""Find a function the change wrote that the repository already has: the same body, or the same name with most of the body.

`rf_duplicates.py` compares windows of 8 lines, so a helper of five lines that was written a
second time passes under it: `assignRef`, a constant-time compare, a date formatter. Those are
the copies a repository collects, because each one looks too small to matter. This script
indexes every function of the repository, and for each function the build ADDED between
`--base` and `--head` it reports a twin: another function with the same body, or one with the
same name in another file and most of the same body. Locations are CURRENT STATE (`path:line`),
never diff text.

# Usage

    rf_twins.py --root DIR --base SHA [--head HEAD] [--max N=30] [--field] [--out FILE.json] [--log DOSSIER]
    rf_twins.py --selftest

Prints one line per twin, copies first, at most `--max` of them (the rest are counted on a
`... <n> more` line, never dropped silently):

    path:line  assignRef  copy       ==  other/path:line  assignRef  (body 5 lines)
    path:line  formatDuration  same-name  ~=  other/path:line  (72% of the body shared)

then one summary line for the build log:

    TWINS: <n> of <m> new functions have a twin (copy 1, same-name 1) | none among <m> new functions in <k> files
    TWINS: not measured — <why>        (no changed file is source this script reads)

# What is compared

Functions, methods and arrow functions bound to a name, in source files (`.rs`, `.py`, `.cs`,
and TypeScript and JavaScript) outside tests. A new function is one whose first line the build
added.

- `copy` — the body is the same after whitespace is removed and string contents are emptied,
  and it has at least 3 code lines. The name may differ. Gated when the body exists at five
  places or fewer (more is a convention of the repository, and a fact): `fact_gate.py` holds
  the change until one of the two is gone, or the build log has a
  `FACT-RULED: twin <path> <name> — ...` line.
- `same-name` — another file defines a function with the same name (5 characters or more, in
  five files or fewer), and the two bodies share at least half of their identifiers. A fact.

Exit codes: 0 the report printed (twins or none); 2 unusable input (not a git repository, an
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
from collections import Counter, defaultdict

import code_nav
import review_signals as rs
import rf_observables as obs

EXTRA_SKIP = {"inspiration-repos", "research", ".discovery"}
MIN_BODY_LINES = 3
MIN_BODY_CHARS = 60
MIN_NAME = 5
MAX_PLACES = 5
SAME_NAME_SHARE = 0.5
IDENT = re.compile(r"[A-Za-z_$][\w$]*")


def source_files(root: str) -> list[str]:
    skip = set(code_nav.SKIP_DIRS) | EXTRA_SKIP
    keep = []
    for p in rs.git(root, "ls-files", "-z").split("\0"):
        if not p or os.path.splitext(p)[1] not in obs.EXTS or rs.TEST_PATH.search(p) or obs.EXTRA_TEST.search(p):
            continue
        if skip.intersection(p.split("/")[:-1]):
            continue
        keep.append(p)
    return keep


def functions_of(path: str, text: str) -> list[dict]:
    """Every function of one file: name, line, the comparable body and its identifiers."""
    lang, S, items = obs.parse_text(path, text)
    masked = obs.mask_for(lang, text)
    out: list[dict] = []

    def walk(its: list, in_test: bool) -> None:
        for it in its:
            test = in_test or "cfg(test)" in text[S.line_start(it.head):it.sig_end]
            if it.kind in obs.FN_KINDS and not test:
                if lang == "python":
                    a, b = it.sig_end, it.end
                elif it.open is not None:
                    a, b = it.open + 1, max(it.end - 1, it.open + 1)
                else:
                    a, b = it.sig_end, it.end
                code = masked[a:b]
                raw = rs.blank_strings(text[a:b]) if lang != "python" else code
                # comments are blanked in `masked`; keep the raw text only where the mask kept code
                body = "".join(r if m.strip() or r in "\"'`" else "" for r, m in zip(raw, code)) if len(raw) == len(code) else re.sub(r"\s+", "", code)
                body = re.sub(r"\s+", "", body)
                out.append({"path": path, "name": it.name, "qname": it.qname, "line": S.line(it.sig_start),
                            "lines": obs.count_lines(code), "body": body, "idents": frozenset(IDENT.findall(code))})
            walk(it.children, test)
    walk(items, False)
    return out


def index(root: str, files: list[str]) -> tuple[list[dict], int]:
    """(every function of the repository, files that did not parse)."""
    fns: list[dict] = []
    unparsed = 0
    for p in files:
        try:
            with open(os.path.join(root, p), encoding="utf-8", errors="replace") as fh:
                text = fh.read(code_nav.MAX_FILE_BYTES)
            fns += functions_of(p, text)
        except (OSError, ValueError, code_nav.Unusable, SyntaxError, IndexError, RecursionError):
            unparsed += 1
    return fns, unparsed


def scan(root: str, base: str, head: str) -> tuple[list[dict], int, int, str]:
    """(twins, new functions compared, changed files read, the `not measured` reason or "")."""
    paths, added = rs.added_lines(root, base, head)
    files = source_files(root)
    fset = set(files)
    changed = [p for p in paths if p in fset and p in added]
    if not changed:
        return [], 0, 0, rs.unread_note(paths)
    fns, _ = index(root, files)
    by_body: dict[str, list[dict]] = defaultdict(list)
    by_name: dict[str, list[dict]] = defaultdict(list)
    for f in fns:
        if f["lines"] >= MIN_BODY_LINES and len(f["body"]) >= MIN_BODY_CHARS:
            by_body[f["body"]].append(f)
        by_name[f["name"]].append(f)
    cset = set(changed)
    new = [f for f in fns if f["path"] in cset and f["line"] in added[f["path"]]]
    twins: list[dict] = []
    seen: set[tuple] = set()
    for f in new:
        me = (f["path"], f["line"])
        same = [g for g in by_body.get(f["body"], []) if (g["path"], g["line"]) != me] if f["lines"] >= MIN_BODY_LINES and len(f["body"]) >= MIN_BODY_CHARS else []
        if same:
            g = same[0]
            if (((g["path"], g["line"]), me)) in seen:
                continue
            seen.add((me, (g["path"], g["line"])))
            twins.append({"kind": "copy", "path": f["path"], "line": f["line"], "name": f["qname"], "other": "%s:%d" % (g["path"], g["line"]),
                          "other_name": g["qname"], "lines": f["lines"], "places": len(same) + 1})
            continue
        if len(f["name"]) < MIN_NAME:
            continue
        others = [g for g in by_name[f["name"]] if g["path"] != f["path"]]
        if not others or len({g["path"] for g in others}) > MAX_PLACES:
            continue
        best = max(others, key=lambda g: len(f["idents"] & g["idents"]) / max(1, len(f["idents"] | g["idents"])))
        share = len(f["idents"] & best["idents"]) / max(1, len(f["idents"] | best["idents"]))
        if share < SAME_NAME_SHARE or ((best["path"], best["line"]), me) in seen:
            continue
        seen.add((me, (best["path"], best["line"])))
        twins.append({"kind": "same-name", "path": f["path"], "line": f["line"], "name": f["qname"], "other": "%s:%d" % (best["path"], best["line"]),
                      "other_name": best["qname"], "lines": f["lines"], "share": round(share * 100), "places": len(others) + 1})
    twins.sort(key=lambda t: (t["kind"] != "copy", -t["lines"], t["path"], t["line"]))
    return twins, len(new), len(changed), ""


def gated(root: str, base: str, head: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for: a copied body at five places or fewer."""
    return [{"kind": "twin", "key": "%s %s" % (t["path"], t["name"]), "where": "%s:%d" % (t["path"], t["line"]),
             "text": "the body of %s (%d lines) is the body of %s %s" % (t["name"], t["lines"], t["other"], t["other_name"])}
            for t in scan(root, base, head)[0] if t["kind"] == "copy" and t["places"] <= MAX_PLACES]


def render(twins: list[dict], new: int, files: int, cap: int, unread: str = "") -> tuple[list[str], str]:
    lines = []
    for t in twins[:cap]:
        if t["kind"] == "copy":
            more = "; %d places" % t["places"] if t["places"] > 2 else ""
            lines.append(f"{t['path']}:{t['line']}  {t['name']}  copy       ==  {t['other']}  {t['other_name']}  (body {t['lines']} lines{more})")
        else:
            lines.append(f"{t['path']}:{t['line']}  {t['name']}  same-name  ~=  {t['other']}  ({t['share']}% of the body shared)")
    if len(twins) > cap:
        lines.append(f"... {len(twins) - cap} more (raise --max to list them)")
    if unread:
        return lines, f"TWINS: not measured — {unread}"
    if not twins:
        return lines, f"TWINS: none among {new} new functions in {files} files"
    kinds = Counter(t["kind"] for t in twins)
    return lines, f"TWINS: {len(twins)} of {new} new functions have a twin (" + ", ".join(f"{k} {kinds[k]}" for k in ("copy", "same-name") if kinds[k]) + ")"


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["New functions the repository already has (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
    return "TWINS: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest

ASSIGN = ("function assignRef<T>(ref: Ref<T> | undefined, value: T | null) {\n"
          "  if (typeof ref === \"function\") {\n    ref(value)\n  } else if (ref != null) {\n    ref.current = value\n  }\n}\n")
FORMAT = ("export function formatDuration(ms: number): string {\n  const seconds = Math.round(ms / 1000)\n"
          "  const minutes = Math.floor(seconds / 60)\n  return `${minutes}:${String(seconds % 60).padStart(2, \"0\")}`\n}\n")


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    a = functions_of("a.tsx", ASSIGN)[0]
    b = functions_of("b.tsx", ASSIGN.replace("value: T | null) {", "value: T | null): void {").replace("  if (typeof", "  // set it\n  if   (typeof"))[0]
    check("the body ignores spacing, comments and the signature", a["body"] == b["body"] and a["lines"] == 5, (a["body"], b["body"]))
    c = functions_of("c.tsx", ASSIGN.replace('"function"', '"fn"'))[0]
    check("a different string is the same body", a["body"] == c["body"])
    d = functions_of("d.tsx", ASSIGN.replace("ref.current = value", "ref.current = null"))[0]
    check("a different statement is another body", a["body"] != d["body"])
    py = functions_of("a.py", "def norm(xs):\n    \"\"\"Doc.\"\"\"\n    out = []\n    for x in xs:\n        out.append(x.strip())\n    return out\n")[0]
    check("python: a function is indexed", py["name"] == "norm" and py["lines"] >= 4, py)

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        for d_ in ("web/grid", "web/chat", "web/lib", "tests"):
            os.makedirs(os.path.join(repo, d_))

        def run(*args: str) -> None:
            subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *args], capture_output=True, check=True)

        def put(rel: str, text: str) -> None:
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        run("init", "-q")
        put("web/grid/search.tsx", "import { Ref } from \"react\"\n\n" + ASSIGN)
        put("web/lib/time.ts", FORMAT)
        put("web/lib/old.ts", "export function tiny(a: number) {\n  return a + 1\n}\n")
        put("tests/time.spec.ts", ASSIGN)
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        put("web/chat/composer.tsx", "import { Ref } from \"react\"\n\n" + ASSIGN.replace("value: T | null) {", "value: T | null): void {")
            + "\nexport function Composer() {\n  const x = 1\n  const y = 2\n  return x + y\n}\n\nfunction tiny(a: number) {\n  return a + 1\n}\n")
        put("web/chat/time.ts", FORMAT.replace("const minutes = Math.floor(seconds / 60)", "const minutes = Math.trunc(seconds / 60)\n  const hours = 0"))
        put("web/lib/time.ts", FORMAT + "\nexport const later = 1\n")
        run("add", "-A")
        run("commit", "-q", "-m", "change")
        twins, new, files, unread = scan(repo, "HEAD~1", "HEAD")
        lines, summary = render(twins, new, files, 30, unread)
        check("a copied helper is a copy, whatever its signature", lines[:1] == ["web/chat/composer.tsx:3  assignRef  copy       ==  web/grid/search.tsx:3  assignRef  (body 5 lines)"], lines)
        check("the same name with most of the body is a same-name twin",
              any(l.startswith("web/chat/time.ts:1  formatDuration  same-name  ~=  web/lib/time.ts:1  (") for l in lines), lines)
        check("a body under three lines is not compared, and a test file is not a twin", not any("tiny" in l or "tests/" in l for l in lines), lines)
        check("only new functions are compared", new == 4, new)
        check("the summary", summary == "TWINS: 2 of 4 new functions have a twin (copy 1, same-name 1)", summary)
        g = gated(repo, "HEAD~1", "HEAD")
        check("gated: the copy only", [d_["key"] for d_ in g] == ["web/chat/composer.tsx assignRef"], g)
        check("a cap never drops silently", render(twins, new, files, 1)[0][-1] == "... 1 more (raise --max to list them)")
        check("the payload field is one block", field_block(lines, summary).startswith("TWINS: |\n  TWINS: 2 of 4"))
        put("web/chat/both-a.ts", "export " + ASSIGN.replace("assignRef", "setRefA").replace("ref.current = value", "ref.current = value ?? null"))
        put("web/chat/both-b.ts", "export " + ASSIGN.replace("assignRef", "setRefB").replace("ref.current = value", "ref.current = value ?? null"))
        run("add", "-A")
        run("commit", "-q", "-m", "two new")
        twins, new, files, unread = scan(repo, "HEAD~1", "HEAD")
        check("two new copies of each other are one twin", len(twins) == 1 and twins[0]["kind"] == "copy" and twins[0]["name"] == "setRefA", twins)
        put("web/chat/calm.ts", "export function calmOne(a: number) {\n  const b = a * 2\n  const c = b + 1\n  return c - a\n}\n")
        put("notes.kt", "fun a() {}\n")
        run("add", "web/chat/calm.ts")
        run("commit", "-q", "-m", "calm")
        twins, new, files, unread = scan(repo, "HEAD~1", "HEAD")
        check("none", render(twins, new, files, 30, unread)[1] == "TWINS: none among 1 new functions in 1 files", render(twins, new, files, 30, unread))
        run("add", "-A")
        run("commit", "-q", "-m", "kt")
        twins, new, files, unread = scan(repo, "HEAD~1", "HEAD")
        check("a range with no source this script reads says not measured", render(twins, new, files, 30, unread)[1]
              == "TWINS: not measured — no file this check reads among the 1 changed non-test files (.kt 1)", render(twins, new, files, 30, unread)[1])
        outp = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~4", "--out", outp])
        check("--out writes every twin", len(json.load(open(outp))) == 3, json.load(open(outp)))
        dos = os.path.join(repo, "W-1.md")
        put("W-1.md", "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--root", repo, "--base", "HEAD~4", "--log", dos])
        check("--log appends the summary line", "- TWINS: 3 of " in open(dos, encoding="utf-8").read()
              and "build log: 1 line(s) written" in out.getvalue(), out.getvalue())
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
    ap.add_argument("--field", action="store_true", help="print the TWINS payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write every twin as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_twins: --root and --base are required", file=sys.stderr)
        return 2
    try:
        twins, new, files, unread = scan(os.path.abspath(args.root), args.base, args.head)
    except ValueError as err:
        print(f"rf_twins: {err}", file=sys.stderr)
        return 2
    lines, summary = render(twins, new, files, args.max, unread)
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(twins, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
