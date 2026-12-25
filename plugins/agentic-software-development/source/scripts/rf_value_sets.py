#!/usr/bin/env python3
"""Find a list of values the change wrote that the repository already holds, and a route or header name it wrote in two files.

A list of allowed values (the languages, the event kinds, the statuses) has one owner. A change
that writes the same list a second time, as a union type beside the array, as a schema beside
the database enum, or in a second package, makes two places that must change together and that
nothing ties together. A reviewer who is blind to the diff cannot see it, and one who reads the
diff sees two harmless lines far apart. A set comparison finds it in a second.

This script reads every list of three or more value-like string literals in the source files of
the repository (an array or tuple, a set, a union of literals, a union of objects with the same
discriminant key), compares them as sets, and reports each list the build ADDED between `--base`
and `--head` that also exists at another place. It also reports a route path or a custom
header name the build added that is written as a literal in another file too: the two sides of
a protocol, which no compiler ties together. Locations are CURRENT STATE (`path:line`), never
diff text.

# Usage

    rf_value_sets.py --root DIR --base SHA [--head HEAD] [--max N=30] [--field] [--out FILE.json] [--log DOSSIER]
    rf_value_sets.py --selftest

Prints one line per finding, exact lists first, at most `--max` of them (the rest are counted
on a `... <n> more` line, never dropped silently):

    path:line  list     [en, fr, nl] (3 values)  ==  other/path:line  (+2 more places)
    path:line  near     [de, en, fr, nl] (4 values)  ~=  other/path:line  (4 of 5 values; other has: es)
    path:line  wire     "x-example-worker-secret"  ==  other/path:line  (+1 more places)

then one summary line for the build log:

    VALUE-SETS: <n> repeated in <k> changed files (list 2, near 1, wire 3) | none repeated in <k> changed files
    VALUE-SETS: not measured — <why>        (no changed file is source this script reads)

# What is compared

Source files (`.rs`, `.py`, `.cs`, and TypeScript and JavaScript) outside tests and outside the
directories `code_nav.SKIP_DIRS` names, read once from the working tree.

- `list` — the same set of values (order does not matter) at two places, one of them on lines
  the build added. A value is a string literal that reads like an identifier (`media_call`,
  `fr-BE`, `sms.sent`); a list with a literal that reads like prose is not a list of values.
  The arguments of a call (`cn("a", "b", "c")`) are not a list. Gated: `fact_gate.py` holds
  the change until one of the two places derives from the other, or the build log has a
  `FACT-RULED: value-set <key> — ...` line.
- `near` — two lists of four or more values that share at least 80 percent of them: the same
  list written twice and already drifted, or one that should derive from the other. A fact.
- `wire` — a route path (`/api/media/calls`) or a custom header name (`x-...`) of 12 characters
  or more, added by the build, that is written in one to three other files. A value of a union
  or an enum is not reported: the compiler checks every use of it. A fact.

Exit codes: 0 the report printed (findings or none); 2 unusable input (not a git repository,
an unknown base).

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

EXT = {".rs", ".py", ".cs", *code_nav.TS_EXTS}
EXTRA_SKIP = {"inspiration-repos", "research", ".discovery"}
GENERATED_PATH = re.compile(r"\.d\.[cm]?ts$|\.(gen|generated)\.[cm]?[jt]sx?$"  # declaration and generated files
                            r"|_pb2(_grpc)?\.pyi?$|\.g(\.i)?\.cs$|\.[Dd]esigner\.cs$|\.generated\.(cs|rs)$")
GENERATED_HEADER = re.compile(r"^\s*(//|#|/\*|\*).*(@generated\b|<auto-?generated)", re.M)  # a comment in the first lines
TEST_PATH = re.compile("|".join((rs.TEST_PATH.pattern, r"(^|/)[^/]*Tests?/", GENERATED_PATH.pattern)))
MIN_VALUES = 3
NEAR_MIN = 4
NEAR_RATIO = 0.8
LITERAL_MIN = 12
LITERAL_MAX_FILES = 4
VALUE = re.compile(r"[A-Za-z_][\w.\-:/]{0,39}")
WIRE = re.compile(r"/[A-Za-z][\w\-.]*(?:/[\w\-.:\[\]]+)+|[xX]-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+")
GAP = re.compile(r"\s*(?:[,|]\s*)+")
STYLE_LINE = re.compile(r"className|\bclass=|\b(?:cn|clsx|cva|twMerge|tv)\s*\(|\btw`")
MODULE_BEFORE = re.compile(r"(?:\bfrom|\bimport|\brequire\s*\(|\bimport\s*\(|\buse|\bmod|\bextern\s+crate)\s*$")
FILE_VALUE = re.compile(r"\.(?:[cm]?[jt]sx?|json|css|scss|svg|png|jpe?g|md|py|rs|cs|html|ya?ml|toml|sql|txt)$")
DISCRIMINANT = re.compile(r"""^\s*\|?\s*\{\s*(?:readonly\s+)?(\w+)\s*:\s*["']([A-Za-z_][\w.\-:/]{0,39})["']""")
C_TOKENS = r"//[^\n]*|/\*.*?\*/"
TOKENS = {
    "ts": re.compile(C_TOKENS + r"""|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`""", re.S),
    "py": re.compile(r'''#[^\n]*|"""(?:\\.|[^\\])*?"""|\'\'\'(?:\\.|[^\\])*?\'\'\'|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*\'''', re.S),
    "c": re.compile(C_TOKENS + r'''|"(?:\\.|[^"\\\n])*"''', re.S),
}


def lang_of(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return "py" if ext == ".py" else "c" if ext in (".rs", ".cs") else "ts"


def strings_of(text: str, lang: str) -> list[tuple[int, int, str | None, bool]]:
    """(start, end, value, is comment) of each token in file order: a one-line string literal
    has its value; a comment and a multi-line or interpolated string have None."""
    out = []
    for m in TOKENS[lang].finditer(text):
        tok = m.group(0)
        if tok.startswith(("//", "/*", "#")):
            out.append((m.start(), m.end(), None, True))
        elif tok.startswith(('"""', "'''")) or "\n" in tok or "${" in tok:
            out.append((m.start(), m.end(), None, False))
        else:
            out.append((m.start(), m.end(), tok[1:-1], False))
    return out


def opens_list(text: str, start: int) -> bool:
    """True when the literal at `start` is the first entry of an array, a set or a tuple, not
    the first argument of a call."""
    i = start - 1
    while i >= 0 and text[i] in " \t\r\n":
        i -= 1
    if i < 0:
        return False
    if text[i] in "[{":
        return True
    if text[i] == "(":
        j = i - 1
        while j >= 0 and text[j] in " \t":
            j -= 1
        return j < 0 or not (text[j].isalnum() or text[j] in "_$>)]")
    return False


def lists_of(text: str, lang: str) -> tuple[list[dict], list[tuple[int, str, int]]]:
    """(the value lists of one file, every one-line literal as (line, value, start))."""
    toks = strings_of(text, lang)
    starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def line_of(pos: int) -> int:
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    literals = [(line_of(a), v, a) for a, _, v, _ in toks if v is not None]
    lists: list[dict] = []
    run: list[tuple[int, int, str]] = []
    seps: set[str] = set()

    def close() -> None:
        nonlocal run, seps
        values = [v for _, _, v in run]
        if (len(set(values)) >= MIN_VALUES and all(VALUE.fullmatch(v) for v in values)
                and (seps == {"|"} or opens_list(text, run[0][0]))):
            lists.append({"line": line_of(run[0][0]), "lines": sorted({line_of(a) for a, _, _ in run}),
                          "values": frozenset(values)})
        run, seps = [], set()

    prev_end, gap = 0, ""
    for a, b, v, is_comment in toks:
        if is_comment:  # a comment between two entries reads as whitespace
            gap += text[prev_end:a] + " "
            prev_end = b
            continue
        gap += text[prev_end:a]
        if run and not (v is not None and GAP.fullmatch(gap)):
            close()
        if v is not None:
            if run:
                seps.update(c for c in gap if c in ",|")
            run.append((a, b, v))
        prev_end, gap = b, ""
    if run:
        close()
    # a union of objects with the same discriminant key: { type: "a" } | { type: "b" } | ...
    if lang == "ts":
        cur_key, cur = None, []
        lines = text.split("\n")

        def flush() -> None:
            if len({v for _, v in cur}) >= MIN_VALUES:
                lists.append({"line": cur[0][0], "lines": [k for k, _ in cur], "values": frozenset(v for _, v in cur)})

        for n, line in enumerate(lines, 1):
            m = DISCRIMINANT.match(line)
            if m and (cur_key in (None, m.group(1))):
                cur_key = m.group(1)
                cur.append((n, m.group(2)))
                continue
            if not m and cur and (not line.strip() or line.strip().startswith(("//", "*", "/*"))):
                continue
            flush()
            cur_key, cur = (m.group(1), [(n, m.group(2))]) if m else (None, [])
        flush()
    return lists, literals


def source_files(root: str) -> list[str]:
    skip = set(code_nav.SKIP_DIRS) | EXTRA_SKIP
    keep = []
    for p in rs.git(root, "ls-files", "-z").split("\0"):
        if not p or os.path.splitext(p)[1] not in EXT or TEST_PATH.search(p):
            continue
        if skip.intersection(p.split("/")[:-1]):
            continue
        keep.append(p)
    return keep


def read(root: str, path: str) -> str:
    try:
        with open(os.path.join(root, path), encoding="utf-8", errors="replace") as fh:
            return fh.read(code_nav.MAX_FILE_BYTES)
    except OSError:
        return ""


def show(values: frozenset) -> str:
    vals = sorted(values)
    return "[" + ", ".join(vals[:6]) + (", +%d" % (len(vals) - 6) if len(vals) > 6 else "") + "] (%d values)" % len(vals)


def key_of(path: str, values: frozenset) -> str:
    vals = sorted(values)
    return "%s [%s,%s,+%d]" % (path, vals[0], vals[1], len(vals) - 2)


def scan(root: str, base: str, head: str) -> tuple[list[dict], int, str]:
    """(findings, changed source files read, the `not measured` reason or "")."""
    paths, added = rs.added_lines(root, base, head)
    files = source_files(root)
    fset = set(files)
    changed = [p for p in paths if p in fset and p in added]
    if not changed:
        return [], 0, rs.unread_note(paths)
    by_file: dict[str, tuple[list[dict], list[tuple[int, str, int]], str]] = {}
    for p in files:
        text = read(root, p)
        lists, literals = lists_of(text, lang_of(p))
        by_file[p] = (lists, literals, text)
    places: dict[frozenset, list[tuple[str, int]]] = defaultdict(list)
    by_value: dict[str, set[frozenset]] = defaultdict(set)
    for p, (lists, _, _) in by_file.items():
        for d in lists:
            places[d["values"]].append((p, d["line"]))
            for v in d["values"]:
                by_value[v].add(d["values"])
    findings: list[dict] = []
    seen: set[tuple] = set()
    for p in changed:
        for d in by_file[p][0]:
            if not added[p].intersection(d["lines"]):
                continue
            vals = d["values"]
            others = [(q, n) for q, n in places[vals] if (q, n) != (p, d["line"])]
            if others:
                pair = (vals, frozenset([(p, d["line"]), others[0]]))
                if pair in seen or (vals, p, d["line"]) in seen:
                    continue
                seen.add(pair)
                for q, n in others:  # the twin is reported once, from the first changed side
                    seen.add((vals, q, n))
                findings.append({"kind": "list", "path": p, "line": d["line"], "values": sorted(vals), "other": "%s:%d" % others[0],
                                 "more": len(others) - 1, "key": key_of(p, vals), "show": show(vals)})
                continue
            if len(vals) < NEAR_MIN:
                continue
            best = None
            for cand in {c for v in vals for c in by_value[v]}:
                if cand == vals or len(cand) < NEAR_MIN:
                    continue
                shared = len(vals & cand)
                ratio = shared / len(vals | cand)
                if ratio >= NEAR_RATIO and (best is None or ratio > best[0]):
                    best = (ratio, cand, shared)
            if best:
                _, cand, shared = best
                q, n = places[cand][0]
                diff = sorted(cand - vals)
                mine = sorted(vals - cand)
                note = "; ".join(x for x in ("other has: " + ", ".join(diff[:4]) if diff else "", "this has: " + ", ".join(mine[:4]) if mine else "") if x)
                findings.append({"kind": "near", "path": p, "line": d["line"], "values": sorted(vals), "other": "%s:%d" % (q, n),
                                 "more": 0, "show": show(vals), "note": "%d of %d values; %s" % (shared, len(vals | cand), note)})
    # long value-like literals the build added, written in other files too
    where: dict[str, dict[str, int]] = defaultdict(dict)
    for p, (_, literals, text) in by_file.items():
        lines = text.split("\n")
        for n, v, a in literals:
            if (len(v) < LITERAL_MIN or not WIRE.fullmatch(v) or FILE_VALUE.search(v) or v in by_value
                    or v in where and p in where[v]):
                continue
            line = lines[n - 1] if n <= len(lines) else ""
            if STYLE_LINE.search(line) or MODULE_BEFORE.search(text[max(0, a - 24):a]):
                continue
            where[v][p] = n
    for v, files_of in sorted(where.items()):
        mine = [p for p in changed if p in files_of and files_of[p] in added[p]]
        if not mine or not (2 <= len(files_of) <= LITERAL_MAX_FILES):
            continue
        p = mine[0]
        others = sorted((q, n) for q, n in files_of.items() if q != p)
        findings.append({"kind": "wire", "path": p, "line": files_of[p], "values": [v], "other": "%s:%d" % others[0],
                         "more": len(others) - 1, "show": '"%s"' % v})
    order = {"list": 0, "near": 1, "wire": 2}
    findings.sort(key=lambda f: (order[f["kind"]], f["path"], f["line"]))
    return findings, len(changed), ""


def gated(root: str, base: str, head: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for: every list that exists at two places."""
    return [{"kind": "value-set", "key": f["key"], "where": "%s:%d" % (f["path"], f["line"]),
             "text": "%s is also at %s%s" % (f["show"], f["other"], " (+%d more places)" % f["more"] if f["more"] else "")}
            for f in scan(root, base, head)[0] if f["kind"] == "list"]


def render(findings: list[dict], files: int, cap: int, unread: str = "") -> tuple[list[str], str]:
    lines = []
    for f in findings[:cap]:
        sign = "~=" if f["kind"] == "near" else "=="
        tail = "  (%s)" % f["note"] if f.get("note") else ("  (+%d more places)" % f["more"] if f["more"] else "")
        lines.append(f"{f['path']}:{f['line']}  {f['kind']:<7}  {f['show']}  {sign}  {f['other']}{tail}")
    if len(findings) > cap:
        lines.append(f"... {len(findings) - cap} more (raise --max to list them)")
    if unread:
        return lines, f"VALUE-SETS: not measured — {unread}"
    if not findings:
        return lines, f"VALUE-SETS: none repeated in {files} changed files"
    kinds = Counter(f["kind"] for f in findings)
    return lines, (f"VALUE-SETS: {len(findings)} repeated in {len({f['path'] for f in findings})} changed files ("
                   + ", ".join(f"{k} {kinds[k]}" for k in ("list", "near", "wire") if kinds[k]) + ")")


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Values written at two places (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
    return "VALUE-SETS: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    def sets(text: str, lang: str = "ts") -> list[list[str]]:
        return [sorted(d["values"]) for d in lists_of(text, lang)[0]]

    check("an array of values", sets('export const KINDS = ["sms.sent", "sms.failed", "call.started"] as const') == [["call.started", "sms.failed", "sms.sent"]])
    check("a union of literals over several lines", sets('type Kind =\n  | "nl"\n  | "fr"\n  | "en"\n') == [["en", "fr", "nl"]])
    check("a schema enum, and a name before the list is not a value",
          sets('export const lang = pgEnum("language", ["nl", "fr", "en", "de"])') == [["de", "en", "fr", "nl"]])
    check("two values are not a list", sets('const d = ["asc", "desc"]') == [])
    check("the arguments of a call are not a list", sets('cn("flex", "items-center", "gap-2")') == [] and sets('t("a", "b", "c")') == [])
    check("an array passed to a call is a list", sets('clsx(["flex", "items-center", "gap-2"])') == [["flex", "gap-2", "items-center"]])
    check("a list with prose is not a list of values", sets('const m = ["Enter a number", "nl", "fr", "en"]') == [])
    check("object values are not a list", sets('const o = { a: "x1", b: "y1", c: "z1" }') == [])
    check("a comment between two values does not break the list", sets('const k = [\n  "alpha", // first\n  "beta",\n  /* last */ "gamma",\n]') == [["alpha", "beta", "gamma"]])
    check("values inside a comment are not a list", sets('// ["alpha", "beta", "gamma"]\nconst x = 1') == [])
    check("a union of objects with one discriminant key",
          sets('export type E =\n  | { type: "totp_locked" }\n  | { type: "too_many" }\n\n  | { type: "rate_limited"; at: Date }\n') == [["rate_limited", "too_many", "totp_locked"]])
    check("python: a tuple, a Literal and a set", sets('KINDS = ("alpha", "beta", "gamma")\nK = Literal["alpha", "beta", "gamma"]\nS = {"x_1", "y_1", "z_1"}\n', "py")
          == [["alpha", "beta", "gamma"], ["alpha", "beta", "gamma"], ["x_1", "y_1", "z_1"]], sets('KINDS = ("alpha", "beta", "gamma")\nK = Literal["alpha", "beta", "gamma"]\nS = {"x_1", "y_1", "z_1"}\n', "py"))
    check("python: a call and a docstring are not lists", sets('"""Use "alpha", "beta", "gamma"."""\nlog("alpha", "beta", "gamma")\n', "py") == [])
    check("rust: an array of str, and a lifetime is not a string", sets("fn f<'a>(x: &'a str) {}\nconst K: [&str; 3] = [\"alpha\", \"beta\", \"gamma\"];", "c") == [["alpha", "beta", "gamma"]])

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        for d in ("web", "pkg", "tests"):
            os.makedirs(os.path.join(repo, d))

        def run(*a: str) -> None:
            subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a], capture_output=True, check=True)

        def put(rel: str, text: str) -> None:
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        run("init", "-q")
        put("pkg/languages.ts", 'export const LANGUAGES = ["nl", "fr", "en", "de", "es"] as const\n')
        put("pkg/old.ts", 'export const A = ["alpha", "beta", "gamma"]\nexport const B = ["alpha", "beta", "gamma"]\n')
        put("pkg/header.ts", 'export const HEADER = "x-example-worker-secret"\nimport x from "/some/long/module-name"\n'
                             'export const ROUTE = "/api/media/calls"\nexport const REASON = "call_not_checkable"\n')
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        put("web/settings.tsx", 'const options = ["en", "nl", "fr", "es", "de"]\nexport const a = 1\n')
        put("web/voice.ts", 'export type Kind = "sent" | "failed" | "started"\nexport const KINDS = ["sent", "failed", "started"] as const\n'
                            'const h = req.headers.get("x-example-worker-secret")\nimport y from "/some/long/module-name"\n'
                            'const c = <div className="x-pointer-events-none" />\nconst r = fetch("/api/media/calls")\n'
                            'const why = "call_not_checkable"\nconst s = "started"\n')
        put("web/subset.ts", 'export const SPOKEN = ["nl", "fr", "en", "de"]\n')
        put("tests/voice.spec.ts", 'const k = ["sent", "failed", "started"]\n')
        put("pkg/old.ts", open(os.path.join(repo, "pkg/old.ts")).read() + "export const c = 3\n")
        run("add", "-A")
        run("commit", "-q", "-m", "change")
        findings, files, unread = scan(repo, "HEAD~1", "HEAD")
        lines, summary = render(findings, files, 30)
        check("a list the repository already holds", "web/settings.tsx:1  list     [de, en, es, fr, nl] (5 values)  ==  pkg/languages.ts:1" in lines, lines)
        check("a union beside an array of the same values is reported once",
              [l for l in lines if l.startswith("web/voice.ts") and "  list " in l] == ["web/voice.ts:1  list     [failed, sent, started] (3 values)  ==  web/voice.ts:2"], lines)
        check("a test file is not a twin", not any("tests/" in l for l in lines), lines)
        check("an old pair is not reported when the build did not add it", not any(l.startswith("pkg/old.ts") for l in lines), lines)
        check("a near list names what differs", "web/subset.ts:1  near     [de, en, fr, nl] (4 values)  ~=  pkg/languages.ts:1  (4 of 5 values; other has: es)" in lines, lines)
        check("a header name and a route written in another file", 'web/voice.ts:3  wire     "x-example-worker-secret"  ==  pkg/header.ts:1' in lines
              and 'web/voice.ts:6  wire     "/api/media/calls"  ==  pkg/header.ts:3' in lines, lines)
        check("an import path, a styling class and a plain value are not reported",
              not any("module-name" in l or "pointer-events-none" in l or "call_not_checkable" in l for l in lines), lines)
        check("the summary", summary == "VALUE-SETS: 5 repeated in 3 changed files (list 2, near 1, wire 2)", summary)
        g = gated(repo, "HEAD~1", "HEAD")
        check("gated: the exact lists only, with a key that holds no line number",
              sorted(d["key"] for d in g) == ["web/settings.tsx [de,en,+3]", "web/voice.ts [failed,sent,+1]"], g)
        check("a cap never drops silently", render(findings, files, 1)[0][-1] == "... 4 more (raise --max to list them)")
        check("the payload field is one block", field_block(lines, summary).startswith("VALUE-SETS: |\n  VALUE-SETS: 5 repeated"))
        put("web/calm.ts", "export const b = 2\n")
        put("notes.kt", "fun a() {}\n")
        run("add", "web/calm.ts")
        run("commit", "-q", "-m", "calm")
        findings, files, unread = scan(repo, "HEAD~1", "HEAD")
        check("none", render(findings, files, 30, unread)[1] == "VALUE-SETS: none repeated in 1 changed files", render(findings, files, 30, unread))
        run("add", "-A")
        run("commit", "-q", "-m", "kt")
        findings, files, unread = scan(repo, "HEAD~1", "HEAD")
        check("a range with no source this script reads says not measured", render(findings, files, 30, unread)[1]
              == "VALUE-SETS: not measured — no file this check reads among the 1 changed non-test files (.kt 1)", render(findings, files, 30, unread)[1])
        outp = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~3", "--out", outp])
        check("--out writes every finding", len(json.load(open(outp))) == 5)
        dos = os.path.join(repo, "W-1.md")
        put("W-1.md", "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--root", repo, "--base", "HEAD~3", "--log", dos])
        check("--log appends the summary line", "- VALUE-SETS: 5 repeated in 3 changed files" in open(dos, encoding="utf-8").read()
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
    ap.add_argument("--field", action="store_true", help="print the VALUE-SETS payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write every finding as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_value_sets: --root and --base are required", file=sys.stderr)
        return 2
    try:
        findings, files, unread = scan(os.path.abspath(args.root), args.base, args.head)
    except ValueError as err:
        print(f"rf_value_sets: {err}", file=sys.stderr)
        return 2
    lines, summary = render(findings, files, args.max, unread)
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(findings, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
