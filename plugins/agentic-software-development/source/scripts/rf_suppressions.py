#!/usr/bin/env python3
"""List what a change added to silence a check: suppression comments, type escapes, skipped tests and loosened tool configuration.

A lint rule, a type checker and a dead-code checker each hold a decision the repository
already made. A suppression overrules that decision for one place, and the diff shows it as one
comment among thousands of lines, so nobody decides it again. This script finds every
suppression the build ADDED between `--base` and `--head` and prints it as a CURRENT-STATE
location, so the lens that owns the rule judges it and the owner sees it in the pull request.
A suppression that was already there is not reported.

# Usage

    rf_suppressions.py --root DIR --base SHA [--head HEAD] [--max N=40] [--field] [--out FILE.json] [--log DOSSIER]
    rf_suppressions.py --selftest

Prints one line per item, gated kinds first, at most `--max` of them (the rest are counted on a
`... <n> more` line, never dropped silently):

    path:line  comment      example/no-raw-sql  — oxlint-disable-next-line; reason: Drizzle has no builder for advisory locks
    path:line  type-escape  as-any  — const row = value as any
    path:line  config       example/no-raw-entity-id  — "example/no-raw-entity-id": "off"
    path:line  test-skip    it.skip  — it.skip("refuses an expired code", ...
    path:line  loose-type   schema-unknown  — role: z.unknown().optional(),

then one summary line for the build log:

    SUPPRESSIONS: <n> added in <k> files (comment 6, config 3); loose-type 5 | none added in <k> changed files

# Kinds

- `comment` — a comment or attribute that turns a check off for a line, a block or a file:
  `eslint-disable*`, `oxlint-disable*`, `biome-ignore`, `@ts-ignore`, `@ts-expect-error`,
  `@ts-nocheck`, `# noqa`, `# type: ignore`, `# pylint: disable`, `# pyright: ignore`,
  `#[allow(...)]`, `#pragma warning disable`, `[SuppressMessage]`, `@SuppressWarnings`,
  `// nolint`, `# shellcheck disable`, a coverage exclusion (`istanbul|v8|c8 ignore`,
  `pragma: no cover`) and a scanner exclusion (`NOSONAR`, `nosemgrep`, `nosec`). The item names
  the rule; a directive that names no rule is `(every rule)`.
- `type-escape` — source outside tests that leaves the type system: `as any`, `as unknown as`,
  an `any` annotation, a Rust `unsafe` block.
- `config` — a line added to a tool's configuration that loosens it: a rule set to `off`, an
  ignore or exclude entry, a strictness option set to false, a baseline entry, and every line
  added to a dead-code checker's configuration or to an ignore file.
- `test-skip` — a test that the change turned off or made the only one that runs (`it.skip`,
  `describe.only`, `@pytest.mark.skip`, `#[ignore]`, `[Fact(Skip = ...)]`, `t.Skip(`).
- `loose-type` — legal, and often right at a boundary, so it is a fact and not gated: a schema
  that accepts anything (`z.unknown()`, `z.any()`), reflection (`Reflect.get`, `Reflect.apply`),
  a Python `cast(` or `Any`.

Every kind but `loose-type` is gated: `fact_gate.py` holds the change until the item is gone
or the build log has a `FACT-RULED: suppression <path> <rule> — ...` line for it. The key of an
item is its path and its rule, so one ruling covers the same rule in the same file.

Files read: every changed text file outside documentation and the pipeline's own directories.
Type escapes and loose types are read in source outside tests only; skipped tests in tests only.

Exit codes: 0 the report printed (items or none); 2 unusable input (not a git repository, an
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
from collections import Counter

import review_signals as rs

GATED = ("comment", "type-escape", "config", "test-skip")
KIND_ORDER = ("comment", "type-escape", "config", "test-skip", "loose-type")
SKIP_PATH = re.compile(r"(^|/)(\.discovery|\.agent-staging|\.agentic|node_modules|vendor|dist|build|target)/"
                       r"|\.(md|mdx|rst|txt|pdf|png|jpe?g|gif|svg|ico|lock|snap|map|min\.js)$"
                       r"|(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock|Cargo\.lock|poetry\.lock|uv\.lock)$")
HASH_EXT = {".py", ".sh", ".bash", ".rb", ".yml", ".yaml", ".toml", ".cfg", ".ini"}
SLASH_EXT = {".rs", ".go", ".cs", ".java", ".kt", ".swift", ".c", ".h", ".cpp", *rs.TS_EXT}

# ---- comments: (pattern, how the rules are read from the match)
JS_DISABLE = re.compile(r"\b(eslint|oxlint)-(disable(?:-next-line|-line)?)\b(?!-)([^*\n]*)")
BIOME = re.compile(r"\bbiome-ignore(?:-all|-start)?\s+([\w/.\-()]+)")
TS_DIRECTIVE = re.compile(r"@ts-(ignore|expect-error|nocheck)\b")
PY_NOQA = re.compile(r"#\s*noqa\b(?::\s*([A-Z]+[0-9]*(?:\s*,\s*[A-Z]+[0-9]*)*))?")
PY_TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore\b(?:\[([^\]]+)\])?")
PY_TOOL = re.compile(r"#\s*(pylint|pyright):\s*(?:disable|ignore)\b(?:\s*=\s*([\w,\- ]+)|\[([^\]]+)\])?")
RUST_ALLOW = re.compile(r"#!?\[(?:cfg_attr\([^,]+,\s*)?(?:allow|expect)\(([^)\]]*)\)")
CS_PRAGMA = re.compile(r"#pragma\s+warning\s+disable\b[ \t]*([\w, ]*)")
CS_ATTR = re.compile(r"\[(?:assembly:\s*)?(?:System\.Diagnostics\.CodeAnalysis\.)?SuppressMessage\(\s*\"[^\"]*\"\s*,\s*\"([^\":]+)")
JAVA_ATTR = re.compile(r"@SuppressWarnings\(\s*([^)]*)\)")
GO_NOLINT = re.compile(r"//\s*nolint\b(?::([\w,\-]+))?|//lint:ignore\s+(\S+)")
SHELLCHECK = re.compile(r"#\s*shellcheck\s+disable=([\w,]+)")
COVERAGE = re.compile(r"\b(?:istanbul|v8|c8)\s+ignore\b|pragma:\s*no\s*cover|#\[coverage\(off\)\]|\[ExcludeFromCodeCoverage")
SCANNER = re.compile(r"\bNOSONAR\b|\bnosemgrep\b|#\s*nosec\b|gitleaks:allow|\bsnyk-ignore\b|\bcodeql\[|\blgtm\[")

# ---- type escapes and loose types, on code with strings blanked and comments cut
TS_ESCAPE = [
    (re.compile(r"\bas\s+any\b"), "as-any"),
    (re.compile(r"\bas\s+unknown\s+as\b"), "double-cast"),
    (re.compile(r"(?::\s*|<\s*|\bArray<\s*)any\b(?!\w)|\bany\[\]"), "any"),
]
TS_LOOSE = [
    (re.compile(r"\bz\.(?:unknown|any)\(\)"), "schema-unknown"),
    (re.compile(r"\bReflect\.(?:get|set|apply|has|construct)\s*\("), "reflect"),
]
PY_LOOSE = [
    (re.compile(r"(?<![\w.])cast\s*\("), "cast"),
    (re.compile(r"(?::\s*|->\s*|\[\s*)Any\b"), "any"),
]
RUST_ESCAPE = [(re.compile(r"\bunsafe\s*(?:\{|fn\b|impl\b)"), "unsafe")]

# ---- skipped tests, in test files
TEST_SKIP = [
    (re.compile(r"\b(it|test|describe|suite|context)\.(skip|only|todo|fixme|skipIf|fails)\b"), None),
    (re.compile(r"\b(xit|xdescribe|xtest|fit|fdescribe)\s*\("), None),
    (re.compile(r"@pytest\.mark\.(skip|skipif|xfail)\b"), "pytest.mark."),
    (re.compile(r"@unittest\.(skip\w*|expectedFailure)\b"), "unittest."),
    (re.compile(r"#\[ignore\b"), "#[ignore]"),
    (re.compile(r"\[(?:Fact|Theory)\([^)\]]*\bSkip\s*="), "Skip="),
    (re.compile(r"\[Ignore\b"), "[Ignore]"),
    (re.compile(r"\bt\.Skip(?:f|Now)?\("), "t.Skip"),
]

# ---- tool configuration
DEAD_CODE_CONFIG = re.compile(r"(^|/)\.?knip(\.config)?\.(json|jsonc|[cm]?[jt]s)$|(^|/)\.?(ts-prune|unimported|depcheck)rc(\.json)?$"
                              r"|(^|/)\.vulture[^/]*$|(^|/)vulture_whitelist\.py$")
IGNORE_FILE = re.compile(r"(^|/)\.(semgrepignore|gitleaksignore|trivyignore|snyk|eslintignore|oxlintignore|prettierignore)$"
                         r"|(^|/)[^/]*baseline[^/]*\.(json|ya?ml|txt|toml)$")
LINT_CONFIG = re.compile(r"(^|/)(\.oxlintrc(\.json)?|oxlint(rc)?\.json|\.eslintrc(\.[a-z]+)?|eslint\.config\.[cm]?[jt]s|biome\.jsonc?"
                         r"|ruff\.toml|\.ruff\.toml|\.flake8|mypy\.ini|\.mypy\.ini|\.pylintrc|pyrightconfig\.json|clippy\.toml"
                         r"|\.clippy\.toml|\.editorconfig|Directory\.Build\.props|\.golangci\.ya?ml|codecov\.ya?ml|\.codecov\.ya?ml"
                         r"|sonar-project\.properties|pyproject\.toml|setup\.cfg|tox\.ini)$")
TS_CONFIG = re.compile(r"(^|/)[tj]sconfig[^/]*\.json$")
LOOSEN = re.compile(r"""["']off["']|[:=]\s*0\s*,?\s*$|[:=]\s*["']?(?:false|allow|none|silent|suggestion)["']?\s*,?\s*$"""
                    r"""|ignore|exclude|disable|\bskip|nowarn|noqa|suppress""", re.I)
LIST_LOOSEN = re.compile(r"ignore|exclude|disable|\bskip|nowarn|suppress|\ballow", re.I)
TS_LOOSEN = re.compile(r'"(?:strict\w*|noImplicit\w+|noUnused\w+|noUnchecked\w+|noFallthroughCasesInSwitch|noPropertyAccessFromIndexSignature'
                       r'|exactOptionalPropertyTypes|useUnknownInCatchVariables|alwaysStrict)"\s*:\s*false'
                       r'|"(?:skipLibCheck|allowJs|suppress\w+|allowUnreachableCode|allowUnusedLabels|noCheck)"\s*:\s*true|"exclude"\s*:')
QUOTED = re.compile(r"""["']([^"']{2,})["']""")
WORD = re.compile(r"[\w@][\w@/.\-]+")


def cut(text: str, n: int = 110) -> str:
    text = " ".join(text.split())
    return text[:n] + ("…" if len(text) > n else "")


def comment_part(line: str, ext: str) -> str:
    """The comment text of a line (strings blanked first), or "" when the line has none."""
    code = rs.blank_strings(line)
    marks = []
    if ext in HASH_EXT or (ext not in SLASH_EXT and ext not in (".json", ".jsonc")):
        marks.append(code.find("#"))
    if ext not in HASH_EXT:
        marks += [code.find("//"), code.find("/*")]
        if code.lstrip().startswith("*"):
            marks.append(len(code) - len(code.lstrip()))
    marks = [m for m in marks if m >= 0]
    return code[min(marks):] if marks else ""


def rules_of(text: str) -> list[str]:
    names = [r.strip() for r in re.split(r"[,\s]+", text.strip()) if r.strip()]
    return [n for n in names if re.fullmatch(r"[@\w][\w@/.\-:]*", n)] or ["(every rule)"]


def comment_items(line: str, ext: str) -> list[tuple[str, str]]:
    """(rule, note) for each suppression directive on the line."""
    out: list[tuple[str, str]] = []
    if ext == ".rs" or ext == ".cs" or ext in (".java", ".kt"):
        code = rs.blank_strings(line) if ext == ".rs" else line
        m = RUST_ALLOW.search(code) if ext == ".rs" else None
        if m:
            out += [(r, "allow attribute") for r in rules_of(m.group(1))]
        if ext == ".cs":
            m = CS_PRAGMA.search(line)
            if m:
                out += [(r, "#pragma warning disable") for r in rules_of(m.group(1))]
            m = CS_ATTR.search(line)
            if m:
                out.append((m.group(1).strip(), "SuppressMessage"))
        if ext in (".java", ".kt"):
            m = JAVA_ATTR.search(line)
            if m:
                out += [(r, "@SuppressWarnings") for r in rules_of(re.sub(r"[\"{}]", " ", m.group(1)))]
    text = comment_part(line, ext)
    if not text:
        return out
    m = JS_DISABLE.search(text)
    if m:
        rules, _, reason = m.group(3).partition(" -- ")
        note = "%s-%s" % (m.group(1), m.group(2)) + ("; reason: " + reason.strip().rstrip("*/ ").strip() if reason.strip() else "; no reason given")
        out += [(r, note) for r in rules_of(rules.replace("*/", " "))]
    m = BIOME.search(text)
    if m:
        out.append((m.group(1), "biome-ignore"))
    m = TS_DIRECTIVE.search(text)
    if m:
        out.append(("@ts-" + m.group(1), "the type checker is off for this " + ("file" if m.group(1) == "nocheck" else "line")))
    m = PY_NOQA.search(text)
    if m:
        out += [(r, "noqa") for r in (rules_of(m.group(1)) if m.group(1) else ["noqa (every rule)"])]
    m = PY_TYPE_IGNORE.search(text)
    if m:
        out += [("type-ignore" + ("[%s]" % r if m.group(1) else ""), "type: ignore") for r in (rules_of(m.group(1)) if m.group(1) else [""])]
    m = PY_TOOL.search(text)
    if m:
        out += [("%s:%s" % (m.group(1), r), m.group(1)) for r in rules_of(m.group(2) or m.group(3) or "")]
    m = GO_NOLINT.search(text)
    if m:
        out += [(r, "nolint") for r in rules_of(m.group(1) or m.group(2) or "")]
    m = SHELLCHECK.search(text)
    if m:
        out += [(r, "shellcheck disable") for r in rules_of(m.group(1))]
    if COVERAGE.search(text) or COVERAGE.search(line):
        out.append(("coverage-ignore", "excluded from coverage"))
    m = SCANNER.search(text)
    if m:
        out.append((re.sub(r"\W", "", m.group(0)).lower(), "a scanner exclusion"))
    return out


def code_part(line: str, ext: str) -> str:
    code = rs.blank_strings(line)
    if ext in HASH_EXT:
        i = code.find("#")
    else:
        i = min([k for k in (code.find("//"), code.find("/*")) if k >= 0] or [-1])
        if code.lstrip().startswith("*"):
            return ""
    return code if i < 0 else code[:i]


def config_token(s: str) -> str:
    m = QUOTED.search(s)
    if m:
        return m.group(1)
    m = WORD.search(s)
    return m.group(0) if m else s[:40]


def config_item(path: str, line: str, opener: str = "") -> str | None:
    """The token a config line loosens, or None when the line loosens nothing. `opener` is the
    line that opened the list this line sits in (`"ignorePatterns": [`), when it sits in one."""
    s = line.strip()
    if not s or s.startswith(("#", "//", "/*", "*", ";")) or re.fullmatch(r"[\[\]{}(),;]*", s):
        return None
    if DEAD_CODE_CONFIG.search(path) or IGNORE_FILE.search(path):
        hit = True
    elif TS_CONFIG.search(path):
        hit = TS_LOOSEN.search(s) is not None or TS_LOOSEN.search(opener) is not None
    elif LINT_CONFIG.search(path):
        hit = LOOSEN.search(s) is not None or LIST_LOOSEN.search(opener) is not None
    else:
        return None
    if not hit:
        return None
    token = config_token(s)
    if re.search(r"[\[{(]\s*$", s) and not re.search(r"[/.*]", token):
        return None  # a line that only opens a list or a table: its entries are the items
    return token


def list_openers(lines: list[str]) -> list[str]:
    """Per line: the line that opened the innermost `[` list the line sits in, or ""."""
    out, stack = [], []
    for line in lines:
        out.append(stack[-1][1] if stack and stack[-1][0] == "[" else "")
        for c in rs.blank_strings(line):
            if c in "[{":
                stack.append((c, line))
            elif c in "]}" and stack:
                stack.pop()
    return out


def is_config(path: str) -> bool:
    return bool(DEAD_CODE_CONFIG.search(path) or IGNORE_FILE.search(path) or TS_CONFIG.search(path) or LINT_CONFIG.search(path))


def items_for(path: str, lines: list[str], added: set[int]) -> list[dict]:
    ext = os.path.splitext(path)[1].lower()
    test = rs.TEST_PATH.search(path) is not None
    config = is_config(path)
    out: list[dict] = []

    def add(n: int, kind: str, rule: str, note: str) -> None:
        out.append({"path": path, "line": n, "kind": kind, "rule": rule, "note": note})

    openers = list_openers(lines) if config else []
    for n in sorted(added):
        if n > len(lines):
            continue
        line = lines[n - 1]
        if config:
            token = config_item(path, line, openers[n - 1])
            if token:
                add(n, "config", token, cut(line))
            if not path.endswith((".ts", ".js", ".mjs", ".cjs", ".mts", ".cts", ".py")):
                continue
        for rule, note in comment_items(line, ext):
            add(n, "comment", rule, note)
        code = code_part(line, ext)
        if not code.strip():
            continue
        if test:
            for pat, label in TEST_SKIP:
                m = pat.search(code)
                if m:
                    add(n, "test-skip", label or m.group(0).rstrip("( "), cut(line))
                    break
            continue
        if config:
            continue
        if ext in rs.TS_EXT:
            for pat, rule in TS_ESCAPE:
                if pat.search(code):
                    add(n, "type-escape", rule, cut(line))
            for pat, rule in TS_LOOSE:
                if pat.search(code):
                    add(n, "loose-type", rule, cut(line))
        elif ext == ".py":
            for pat, rule in PY_LOOSE:
                if pat.search(code):
                    add(n, "loose-type", rule, cut(line))
        elif ext == ".rs":
            for pat, rule in RUST_ESCAPE:
                if pat.search(code):
                    add(n, "type-escape", rule, cut(line))
    return out


def scan(root: str, base: str, head: str) -> tuple[list[dict], int]:
    """(every item the range added, files read)."""
    paths, added = rs.added_lines(root, base, head)
    items: list[dict] = []
    read = 0
    for p in paths:
        if SKIP_PATH.search(p) or p not in added:
            continue
        try:
            text = rs.git(root, "show", f"{head}:{p}")
        except ValueError:
            continue
        if "\0" in text[:4000]:
            continue
        read += 1
        items += items_for(p, text.split("\n"), added[p])
    items.sort(key=lambda d: (KIND_ORDER.index(d["kind"]), d["path"], d["line"]))
    return items, read


def gated(root: str, base: str, head: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for: `{kind, key, where, text}`, one per path and rule."""
    out: dict[str, dict] = {}
    for d in scan(root, base, head)[0]:
        if d["kind"] not in GATED:
            continue
        key = "%s %s" % (d["path"], d["rule"])
        if key in out:
            out[key]["count"] += 1
            continue
        out[key] = {"kind": "suppression", "key": key, "where": "%s:%d" % (d["path"], d["line"]),
                    "text": "%s — %s" % (d["kind"], d["note"]), "count": 1}
    for d in out.values():
        if d["count"] > 1:
            d["text"] += " (%d places in this file)" % d["count"]
    return list(out.values())


def render(items: list[dict], read: int, cap: int) -> tuple[list[str], str]:
    lines = [f"{d['path']}:{d['line']}  {d['kind']:<11}  {d['rule']}  — {d['note']}" for d in items[:cap]]
    if len(items) > cap:
        lines.append(f"... {len(items) - cap} more (raise --max to list them)")
    held = [d for d in items if d["kind"] in GATED]
    loose = len(items) - len(held)
    if not items:
        return lines, f"SUPPRESSIONS: none added in {read} changed files"
    kinds = Counter(d["kind"] for d in held)
    head = (f"SUPPRESSIONS: {len(held)} added in {len({d['path'] for d in held})} files ("
            + ", ".join(f"{k} {kinds[k]}" for k in KIND_ORDER if kinds[k]) + ")") if held else f"SUPPRESSIONS: none added in {read} changed files"
    return lines, head + (f"; loose-type {loose}" if loose else "")


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Added by this change (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
    return "SUPPRESSIONS: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    one = lambda line, ext: comment_items(line, ext)
    got = one("  // oxlint-disable-next-line example/no-raw-sql -- Drizzle has no builder for advisory locks", ".ts")
    check("oxlint: the rule and the reason", got == [("example/no-raw-sql", "oxlint-disable-next-line; reason: Drizzle has no builder for advisory locks")], got)
    got = one("/* eslint-disable no-console, @typescript-eslint/no-explicit-any */", ".ts")
    check("eslint block: two rules, no reason", [g[0] for g in got] == ["no-console", "@typescript-eslint/no-explicit-any"]
          and got[0][1] == "eslint-disable; no reason given", got)
    check("a directive with no rule is every rule", one("// eslint-disable-next-line", ".js")[0][0] == "(every rule)")
    check("eslint-enable is not a suppression", one("/* eslint-enable no-console */", ".ts") == [])
    check("ts directives", one("  // @ts-expect-error the SDK type is wrong", ".ts")[0][0] == "@ts-expect-error"
          and one("// @ts-nocheck", ".js")[0][0] == "@ts-nocheck")
    check("a directive inside a string is not one", one('const s = "// eslint-disable-next-line no-console"', ".ts") == []
          and one('pattern = r"# noqa: E501"', ".py") == [])
    check("python: noqa codes, bare noqa, type ignore, pylint",
          [g[0] for g in one("x = 1  # noqa: E731, F401", ".py")] == ["E731", "F401"]
          and one("import x  # noqa", ".py")[0][0] == "noqa (every rule)"
          and one("y = f()  # type: ignore[arg-type]", ".py")[0][0] == "type-ignore[arg-type]"
          and one("z = 1  # pylint: disable=invalid-name", ".py")[0][0] == "pylint:invalid-name",
          (one("x = 1  # noqa: E731, F401", ".py"), one("y = f()  # type: ignore[arg-type]", ".py"), one("z = 1  # pylint: disable=invalid-name", ".py")))
    check("rust allow, c# pragma and attribute, go nolint, shellcheck, coverage",
          [g[0] for g in one("#[allow(dead_code, clippy::too_many_arguments)]", ".rs")] == ["dead_code", "clippy::too_many_arguments"]
          and [g[0] for g in one("#pragma warning disable CS8618, CA1062", ".cs")] == ["CS8618", "CA1062"]
          and one('[SuppressMessage("Design", "CA1031:Do not catch general exception types")]', ".cs")[0][0] == "CA1031"
          and one("x := f() //nolint:errcheck", ".go")[0][0] == "errcheck"
          and one("# shellcheck disable=SC2086", ".sh")[0][0] == "SC2086"
          and one("/* istanbul ignore next */", ".ts")[0][0] == "coverage-ignore"
          and one("    pass  # pragma: no cover", ".py")[0][0] == "coverage-ignore")

    src = [
        "export function load(value: unknown) {",                           # 1
        "  const row = value as any",                                       # 2 type-escape as-any
        "  const typed = value as unknown as Row",                          # 3 double-cast
        "  const list: any[] = []",                                         # 4 any
        "  const shape = z.object({ role: z.unknown().optional() })",       # 5 loose schema-unknown
        "  return Reflect.apply(fn, row, [typed, list, shape])",            # 6 loose reflect
        "  // a company, as any other, has many",                           # 7 nothing: a comment
        '  const text = "cast it as any"',                                  # 8 nothing: a string
        "  // oxlint-disable-next-line example/no-runtime-in -- no shared discriminant",  # 9 comment
        "  return \"error\" in row",                                        # 10
        "}",
    ]
    got = items_for("web/load.ts", src, set(range(1, 12)))
    check("typescript: escapes, loose types and a comment, nothing from a comment or a string",
          [(d["line"], d["kind"], d["rule"]) for d in got] == [
              (2, "type-escape", "as-any"), (3, "type-escape", "double-cast"), (4, "type-escape", "any"),
              (5, "loose-type", "schema-unknown"), (6, "loose-type", "reflect"), (9, "comment", "example/no-runtime-in")],
          [(d["line"], d["kind"], d["rule"]) for d in got])
    check("only added lines are read", [d["line"] for d in items_for("web/load.ts", src, {1, 3})] == [3])
    spec = ['it.skip("refuses an expired code", async () => {', "  const row = value as any", "})", 'describe.only("x", () => {})']
    got = items_for("web/load.spec.ts", spec, {1, 2, 3, 4})
    check("a test file: skipped tests, and no type escape", [(d["line"], d["kind"], d["rule"]) for d in got]
          == [(1, "test-skip", "it.skip"), (4, "test-skip", "describe.only")], got)
    check("python and rust tests", items_for("tests/test_a.py", ["@pytest.mark.skip(reason='slow')"], {1})[0]["rule"] == "pytest.mark."
          and items_for("tests/a_test.rs", ["#[ignore]"], {1})[0]["kind"] == "test-skip")
    check("rust unsafe is a type escape", items_for("src/a.rs", ["    unsafe { *p = 1; }"], {1})[0]["rule"] == "unsafe")
    check("python cast and Any are loose", [d["rule"] for d in items_for("a.py", ["def f(x: Any) -> int:", "    return cast(int, x)"], {1, 2})] == ["any", "cast"])

    check("config: a rule turned off", config_item("apps/x/.oxlintrc.json", '        "example/no-raw-entity-id": "off"') == "example/no-raw-entity-id")
    check("config: a rule turned on is not loosening", config_item(".oxlintrc.json", '    "no-console": "error"') is None)
    check("config: every line added to a dead-code checker's config", config_item("apps/web/knip.config.ts", '    "apps/web/lib/media/reply.ts": ["exports"],') == "apps/web/lib/media/reply.ts")
    check("config: a comment line in it is not an item", config_item("apps/web/knip.config.ts", "    // used by the tests PR") is None)
    check("config: tsconfig strictness", config_item("tsconfig.json", '    "strict": false,') == "strict"
          and config_item("tsconfig.json", '    "skipLibCheck": true') == "skipLibCheck"
          and config_item("tsconfig.build.json", '    "noEmit": false,') is None and config_item("tsconfig.json", '    "outDir": "dist"') is None)
    check("config: python and c# tools", config_item("pyproject.toml", 'ignore = ["E501"]') == "E501"
          and config_item("pyproject.toml", 'name = "pkg"') is None
          and config_item(".editorconfig", "dotnet_diagnostic.CA1031.severity = none") == "dotnet_diagnostic.CA1031.severity")
    check("config: a baseline entry and an ignore file", config_item("scripts/oxlint/readability-baseline.json", '  "apps/web/a.ts": 3,') == "apps/web/a.ts"
          and config_item(".semgrepignore", "apps/legacy/") == "apps/legacy/")
    check("config: another json file is not a tool config", config_item("apps/web/package.json", '"x": "off"') is None)
    check("config: a line that only opens a list is not an item, a path key that opens one is",
          config_item("knip.config.ts", "  ignore: [") is None and config_item(".oxlintrc.json", '  "ignorePatterns": [') is None
          and config_item("knip.json", '    "apps/web/lib/a.ts": [') == "apps/web/lib/a.ts")
    lint = ['{', '  "ignorePatterns": [', '    "apps/legacy/**"', '  ],', '  "plugins": [', '    "import"', '  ]', '}']
    got = items_for(".oxlintrc.json", lint, set(range(1, 9)))
    check("config: an entry of an ignore list is an item, an entry of another list is not",
          [(d["line"], d["rule"]) for d in got] == [(3, "apps/legacy/**")], got)
    tsc = ['{', '  "exclude": [', '    "src/generated"', '  ]', '}']
    check("config: an entry of a tsconfig exclude list", [(d["line"], d["rule"]) for d in items_for("tsconfig.json", tsc, {1, 2, 3, 4, 5})] == [(3, "src/generated")])

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "web"))

        def run(*a: str) -> None:
            subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a], capture_output=True, check=True)

        def put(rel: str, text: str) -> None:
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        run("init", "-q")
        put("web/old.ts", "// eslint-disable-next-line no-console\nconsole.log(1)\n")
        put("web/knip.config.ts", "export default {\n  ignore: [],\n}\n")
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        put("web/old.ts", "// eslint-disable-next-line no-console\nconsole.log(1)\nexport const a = 1\n")
        put("web/load.ts", "\n".join(src) + "\n")
        put("web/more.ts", "// oxlint-disable-next-line example/no-runtime-in -- one\nx\n// oxlint-disable-next-line example/no-runtime-in -- two\ny\n")
        put("web/load.spec.ts", "\n".join(spec) + "\n")
        put("web/knip.config.ts", "export default {\n  ignore: [\n    \"web/load.ts\",\n  ],\n}\n")
        put("web/README.md", "Use `// eslint-disable-next-line` sparingly.\n")
        run("add", "-A")
        run("commit", "-q", "-m", "change")
        items, read = scan(repo, "HEAD~1", "HEAD")
        lines, summary = render(items, read, 40)
        check("a range: a suppression that was already there is not reported", not any("web/old.ts" in l for l in lines), lines)
        check("a range: documentation is not read", not any("README" in l for l in lines) and read == 5, (read, lines))
        check("a range: the summary", summary == "SUPPRESSIONS: 9 added in 4 files (comment 3, type-escape 3, config 1, test-skip 2); loose-type 2", summary)
        check("a range: gated kinds come first", lines[0].startswith("web/load.ts:9  comment      example/no-runtime-in  — oxlint-disable-next-line; reason: no shared discriminant")
              and lines[-1].startswith("web/load.ts:6  loose-type"), lines)
        g = gated(repo, "HEAD~1", "HEAD")
        keys = [d["key"] for d in g]
        check("gated: one item per path and rule, loose types left out", sorted(keys) == sorted([
            "web/load.ts example/no-runtime-in", "web/more.ts example/no-runtime-in", "web/load.ts as-any", "web/load.ts double-cast",
            "web/load.ts any", "web/knip.config.ts web/load.ts", "web/load.spec.ts it.skip", "web/load.spec.ts describe.only"]), keys)
        check("gated: the same rule twice in a file is one item that says so",
              any(d["key"] == "web/more.ts example/no-runtime-in" and "(2 places in this file)" in d["text"] for d in g), g)
        check("a cap never drops silently", render(items, read, 2)[0][-1] == "... 9 more (raise --max to list them)", render(items, read, 2)[0])
        check("the payload field is one block", field_block(lines, summary).startswith("SUPPRESSIONS: |\n  SUPPRESSIONS: 9 added"))
        put("web/calm.ts", "export const b = 2\n")
        run("add", "-A")
        run("commit", "-q", "-m", "calm")
        items, read = scan(repo, "HEAD~1", "HEAD")
        check("none", render(items, read, 40) == ([], "SUPPRESSIONS: none added in 1 changed files"), render(items, read, 40))
        outp = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~2", "--out", outp])
        check("--out writes every item", len(json.load(open(outp))) == 11)
        dos = os.path.join(repo, "W-1.md")
        put("W-1.md", "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--root", repo, "--base", "HEAD~2", "--log", dos])
        check("--log appends the summary line", "- SUPPRESSIONS: 9 added in 4 files" in open(dos, encoding="utf-8").read()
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
    ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--field", action="store_true", help="print the SUPPRESSIONS payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write every item as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_suppressions: --root and --base are required", file=sys.stderr)
        return 2
    try:
        items, read = scan(os.path.abspath(args.root), args.base, args.head)
    except ValueError as err:
        print(f"rf_suppressions: {err}", file=sys.stderr)
        return 2
    lines, summary = render(items, read, args.max)
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(items, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
