#!/usr/bin/env python3
"""Phase 2's affected-literal sweep: which existing tests hold a literal the
contract changes.

A contract that renames a column, drops a key or extends a list leaves every
pre-existing test that spells the old literal (a column list, a key map, a
hoisted expected value) failing for a reason the contract already knew. Those
tests surfaced as row-3 arbitrations after the fan-out, each one a re-spawn.
This sweep moves them into the first fan-out: every such test is listed as
`AFFECTED_TESTS` with the work package that owns it, and one no package owns is
a defect to fix before the contract commit (add the test to a package's owned
paths, or add a package).

What it reads (read-only, stdlib, no model):

    git diff -U2 BASE [HEAD]    the contract's change to files that already
                                existed at BASE (new stub files have no old
                                literal to break)
    git ls-tree -r BASE         the test files that already existed at BASE

A quoted string literal in a changed hunk is a *token*. A token on a removed
line and not on an added line is *dropped or renamed* (strong). Every token of
a hunk that adds or removes a token forms a *group* (a column list, a key map).
A test file is affected when it spells a dropped token, or two or more tokens
of one group, or any `--literal` the orchestrator names (a count, a constant
the diff cannot show: `--literal 26`). Documentation comments are ignored.

A second mode lists the factory-mocked specs of a module whose import set the
contract changes (a spec that replaces the dependency with a factory and does
not list the new member fails with "<member> is not a function" before any
assertion):

    affected_literals.py factory-mocks --root X --module PATH --member NAME ...

It reads the tracked test files, finds every `vi.mock` / `jest.mock` /
`doMock` call with a factory and every Python `patch(...)` with a spec, whose
target names the module, and prints one `FACTORY_MOCK:` row for each whose
factory (or spec) does not name a member. Repeat `--member` for several. Exit 0
when no spec omits a member, 1 when some do (each is a `CENSUS:` row).

Usage:
    affected_literals.py --root X --dossier DOSSIER.md [--base SHA] [--head REF]
                         [--literal TEXT ...]
    affected_literals.py --selftest

Phase 6's affected tests are chosen by the importer graph, not by file names next to the
changed files (#805):

    affected_literals.py importers --root X (--changed FILE ... | --base REF [--head REF])

It reads the tracked source files, resolves every import, re-export, `require`, dynamic
`import()`, `vi.mock`/`jest.mock` target (TypeScript/JavaScript) and Python import to a
tracked file, and selects every spec that imports a changed file, directly or through one
re-export (a file that `export ... from`s it). A `preview-server.spec.ts` that builds the
config from `server.ts` is selected although it is not next to `server.spec.ts`. One row per
spec with the reason; a changed file no spec imports is listed `NO-IMPORTER` (read it as
"covered by CI only"). Exit 0, 2 on a usage or git surprise.

`--base` defaults to the dossier's `baseline_commit`; without `--head` the
working tree is compared (the sweep runs before the contract commit). Output is
one `AFFECTED_TESTS:` block (paste it into `## Build log`). Exit 0 when every
affected test has an owner or none is affected, 1 when a test has no owning
package, 2 on a usage or git surprise.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

STRING_RE = re.compile(r'"((?:[^"\\\n]|\\.){2,60})"|\'((?:[^\'\\\n]|\\.){2,60})\'')
COMMENT_RE = re.compile(r"^\s*(?://|#|\*|/\*|--|;|\"\"\"|''')")
TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)(/|$)|(^|/)test_[^/]*$|_test\.[A-Za-z]+$"
    r"|\.(test|spec)\.[A-Za-z]+$|Tests?\.[A-Za-z]+$")
SKIP_SUFFIX = (".md", ".txt", ".lock", ".json", ".yml", ".yaml", ".toml", ".svg", ".png")
MAX_TOKENS_PER_GROUP = 40


class Surprise(Exception):
    pass


def git(root: str, *args: str) -> str:
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    p = subprocess.run(["/usr/bin/git", "-C", root, *args], capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise Surprise("git %s failed: %s" % (" ".join(args[:2]), p.stderr.strip()[:200]))
    return p.stdout


def is_test(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path))


def tokens_of(line: str) -> set[str]:
    if COMMENT_RE.match(line):
        return set()
    return {a or b for a, b in STRING_RE.findall(line)}


def parse_diff(diff: str) -> list[dict]:
    """Hunks of the diff as {file, removed, added, all} token sets, for files
    that are not tests and not prose/data."""
    hunks: list[dict] = []
    cur_file = ""
    skip = True
    hunk: dict | None = None
    for raw in diff.splitlines():
        if raw.startswith("diff --git"):
            hunk = None
            skip = True
        elif raw.startswith("--- "):
            old = raw[4:].strip()
            skip = old == "/dev/null"  # a new file has no old literal
        elif raw.startswith("+++ "):
            cur_file = raw[4:].strip()
            cur_file = cur_file[2:] if cur_file.startswith("b/") else cur_file
            if is_test(cur_file) or cur_file.endswith(SKIP_SUFFIX) or cur_file == "/dev/null":
                skip = True
        elif raw.startswith("@@"):
            hunk = {"file": cur_file, "removed": set(), "added": set(), "all": set()}
            if not skip:
                hunks.append(hunk)
        elif hunk is not None and not skip and raw[:1] in ("+", "-", " "):
            toks = tokens_of(raw[1:])
            hunk["all"] |= toks
            if raw[0] == "-":
                hunk["removed"] |= toks
            elif raw[0] == "+":
                hunk["added"] |= toks
    return hunks


def build_groups(hunks: list[dict]) -> tuple[set[str], list[set[str]]]:
    strong: set[str] = set()
    groups: list[set[str]] = []
    for h in hunks:
        changed = h["removed"] | h["added"]
        if not changed:
            continue
        strong |= h["removed"] - h["added"]
        if 2 <= len(h["all"]) <= MAX_TOKENS_PER_GROUP:
            groups.append(set(h["all"]))
    return strong, groups


def lit_re(token: str, quoted: bool) -> re.Pattern:
    body = re.escape(token)
    if quoted:
        return re.compile(r"[\"']" + body + r"[\"']")
    return re.compile(r"(?<![\w.])" + body + r"(?![\w])")


def sweep_file(text: str, strong: set[str], groups: list[set[str]], literals: list[str]) -> list[tuple[int, str]]:
    """(line, token) hits when the file is affected, else []."""
    lines = text.splitlines()

    def hits_of(tokens, quoted):
        out = []
        for tok in sorted(tokens):
            rx = lit_re(tok, quoted)
            for i, line in enumerate(lines, 1):
                if rx.search(line):
                    out.append((i, tok))
        return out

    found = hits_of(strong, True) + hits_of(literals, False)
    for group in groups:
        g = hits_of(group, True)
        if len({t for _, t in g}) >= 2:
            found += g
    return sorted(set(found))


def baseline_of(dossier: str) -> str:
    with open(dossier, encoding="utf-8") as fh:
        m = re.search(r"^baseline_commit:\s*(\S+)", fh.read(), re.M)
    if not m:
        raise Surprise("the dossier has no `baseline_commit:`; pass --base")
    return m.group(1).strip("'\"")


def owner_of(path: str, rows: list[dict]) -> str | None:
    import merge_packages as mp
    for row in rows:
        if mp.inside(path, row["owned"]):
            return row["id"]
    return None


def run(root: str, dossier: str, base: str | None, head: str | None, literals: list[str]) -> tuple[int, str]:
    import merge_packages as mp
    with open(dossier, encoding="utf-8") as fh:
        rows = mp.parse_package_table(fh.read())
    base = base or baseline_of(dossier)
    git(root, "rev-parse", "--verify", base + "^{commit}")
    diff = git(root, "diff", "-U2", "--no-color", base, *([head] if head else []))
    strong, groups = build_groups(parse_diff(diff))
    tests = [p for p in git(root, "ls-tree", "-r", "--name-only", base).splitlines()
             if is_test(p) and not p.endswith(SKIP_SUFFIX)]
    out: list[str] = []
    unowned = 0
    for path in sorted(tests):
        full = os.path.join(root, path)
        if not os.path.isfile(full):
            continue
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                hits = sweep_file(fh.read(), strong, groups, literals)
        except OSError:
            continue
        if not hits:
            continue
        owner = owner_of(path, rows)
        unowned += owner is None
        shown = ", ".join("%d:%s" % (n, t) for n, t in hits[:6])
        out.append("- %s (owner: %s; hits: %s%s)" % (
            path, owner or "UNOWNED", shown, " ..." if len(hits) > 6 else ""))
    head_line = "AFFECTED_TESTS: %d test file(s), %d without an owning package" % (len(out), unowned)
    if not out:
        head_line = "AFFECTED_TESTS: none — no existing test spells a literal the contract changes"
    return (1 if unowned else 0), "\n".join([head_line] + out)


JS_MOCK_RE = re.compile(r"""\b(?:vi|jest)\.(?:mock|doMock)\s*\(\s*(['"`])([^'"`]+)\1\s*,""")
PY_PATCH_RE = re.compile(r"""\b(?:mock\.)?patch(?:\.object)?\s*\(\s*(['"])([^'"]+)\1""")
TEST_SRC_SUFFIX = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".py")


def _norm_target(text: str) -> str:
    t = text.strip()
    if "/" not in t and re.fullmatch(r"[\w.]+", t):
        t = t.replace(".", "/")  # a dotted Python path
    t = re.sub(r"\.(?:[mc]?[jt]sx?|py)$", "", t)
    t = re.sub(r"^(?:\.{1,2}/)+|^[@~]/", "", t)
    return re.sub(r"/index$", "", t)


def target_names_module(target: str, module: str) -> bool:
    mod = _norm_target(module)
    tgt = _norm_target(target)
    if not tgt or not mod:
        return False
    return mod == tgt or mod.endswith("/" + tgt) or tgt.endswith("/" + mod) or (
        # a patched attribute of the module: pkg.mod.Name
        tgt.startswith(mod + "/") or ("/" + mod + "/") in ("/" + tgt + "/"))


def _call_text(text: str, open_idx: int) -> str:
    """The text from an opening parenthesis to its balanced close (or 4000 chars)."""
    depth = 0
    for j in range(open_idx, min(len(text), open_idx + 4000)):
        c = text[j]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx:j + 1]
    return text[open_idx:open_idx + 4000]


def factory_mocks(text: str, module: str, members: list[str]) -> list[tuple[int, str, list[str]]]:
    """(line, kind, omitted members) for each factory mock of `module` in one file."""
    out: list[tuple[int, str, list[str]]] = []
    for m in JS_MOCK_RE.finditer(text):
        if not target_names_module(m.group(2), module):
            continue
        open_idx = text.rfind("(", m.start(), m.end())
        call = _call_text(text, open_idx)
        rest = call[m.end() - open_idx:].lstrip()
        if not re.match(r"(?:async\s*)?(?:\(|function|[A-Za-z_$][\w$]*\s*=>)", rest):
            continue  # automock or a non-factory second argument
        missing = [x for x in members if not re.search(r"(?<![\w$])" + re.escape(x) + r"(?![\w$])", call)]
        if missing:
            out.append((text.count("\n", 0, m.start()) + 1, "factory", missing))
    for m in PY_PATCH_RE.finditer(text):
        if not target_names_module(m.group(2), module):
            continue
        open_idx = text.rfind("(", m.start(), m.end())
        call = _call_text(text, open_idx)
        if not re.search(r"\b(?:spec|spec_set|autospec)\s*=|\bnew\s*=|\bnew_callable\s*=", call):
            continue
        # the patched name itself counts as naming a member
        missing = [x for x in members if not re.search(r"(?<![\w])" + re.escape(x) + r"(?![\w])", call)]
        if missing:
            out.append((text.count("\n", 0, m.start()) + 1, "patch-spec", missing))
    return out


def run_factory_mocks(root: str, module: str, members: list[str]) -> tuple[int, str]:
    try:
        files = git(root, "ls-files").splitlines()
    except Surprise:
        files = []
        for d, _dirs, names in os.walk(root):
            if ".git" in d.split(os.sep) or "node_modules" in d.split(os.sep):
                continue
            files += [os.path.relpath(os.path.join(d, n), root) for n in names]
    rows: list[str] = []
    for rel in sorted(files):
        if not rel.endswith(TEST_SRC_SUFFIX) or not is_test(rel):
            continue
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        for line, kind, missing in factory_mocks(text, module, members):
            rows.append("  %s:%d  %s mock of %s omits %s" % (rel, line, kind, module, ", ".join(missing)))
    if not rows:
        return 0, "FACTORY_MOCK: none — no spec factory-mocks %s without %s" % (module, ", ".join(members))
    head = "FACTORY_MOCK: %d spec(s) mock %s without %s; give each a CENSUS row owned by a package or a correction author" % (
        len(rows), module, ", ".join(members))
    return 1, "\n".join([head] + rows)


IMPORT_EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".py")
JS_EXT_RE = re.compile(r"\.(?:[mc]?[jt]sx?)$")
JS_SPEC_RES = (
    re.compile(r"""\b(?:import|export)\b[^'"`;]*?\bfrom\s*(['"])([^'"\n]+)\1"""),
    re.compile(r"""\bimport\s*(['"])([^'"\n]+)\1"""),
    re.compile(r"""\b(?:require|import)\s*\(\s*(['"])([^'"\n]+)\1\s*\)"""),
    re.compile(r"""\b(?:vi|jest)\.(?:mock|doMock|importActual|requireActual)\s*\(\s*(['"])([^'"\n]+)\1"""),
)
JS_REEXPORT_RE = re.compile(r"""\bexport\b[^'"`;]*?\bfrom\s*(['"])([^'"\n]+)\1""")
PY_IMPORT_RE = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import\b|import\s+([\w.]+))", re.M)


def _tracked_sources(root: str) -> list[str]:
    try:
        files = git(root, "ls-files").splitlines()
    except Surprise:
        files = []
        for d, dirs, names in os.walk(root):
            dirs[:] = [x for x in dirs if x not in (".git", "node_modules")]
            files += [os.path.relpath(os.path.join(d, n), root) for n in names]
    return sorted(f for f in files if f.endswith(IMPORT_EXTS))


def _stem(path: str) -> str:
    return re.sub(r"\.(?:[mc]?[jt]sx?|py)$", "", path)


def resolve_specifier(spec: str, from_rel: str, known: set[str], stems: dict[str, list[str]]) -> list[str]:
    """The tracked files a module specifier names, from the file `from_rel`. A relative specifier resolves by the
    disk rules (extension, `index`); an alias (`@/x`, `~/x`, `src/x`) or a dotted Python path by its path suffix."""
    py = from_rel.endswith(".py")
    if spec.startswith("."):
        if py:
            dots = len(spec) - len(spec.lstrip("."))
            base = os.path.dirname(from_rel)
            for _ in range(dots - 1):
                base = os.path.dirname(base)
            rel = os.path.join(base, spec[dots:].replace(".", "/")) if spec[dots:] else base
        else:
            rel = JS_EXT_RE.sub("", os.path.normpath(os.path.join(os.path.dirname(from_rel), spec)))
        cands = [rel + e for e in IMPORT_EXTS] + [os.path.join(rel, "index" + e) for e in IMPORT_EXTS]
        cands.append(os.path.join(rel, "__init__.py"))
        return [f for f in cands if f in known]
    if not py and "/" not in spec:
        return []  # a bare package name
    tail = spec.replace(".", "/") if py else JS_EXT_RE.sub("", re.sub(r"^(?:@|~)/", "", spec))
    out: list[str] = []
    for stem, files in stems.items():
        for form in (tail, tail + "/index", tail + "/__init__"):
            if stem == form or stem.endswith("/" + form):
                out += files
                break
    return out


def import_graph(root: str, files: list[str]) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """(imports, reexports): per tracked file, the tracked files it imports, and the ones it re-exports."""
    known = set(files)
    stems: dict[str, list[str]] = {}
    for f in files:
        stems.setdefault(_stem(f), []).append(f)
    imports: dict[str, set[str]] = {}
    reexports: dict[str, set[str]] = {}
    for rel in files:
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        specs: list[str] = []
        res: list[str] = []
        if rel.endswith(".py"):
            specs = [a or b for a, b in PY_IMPORT_RE.findall(text)]
        else:
            for rx in JS_SPEC_RES:
                specs += [m.group(2) for m in rx.finditer(text)]
            res = [m.group(2) for m in JS_REEXPORT_RE.finditer(text)]
        for spec in specs:
            imports.setdefault(rel, set()).update(t for t in resolve_specifier(spec, rel, known, stems) if t != rel)
        for spec in res:
            reexports.setdefault(rel, set()).update(t for t in resolve_specifier(spec, rel, known, stems) if t != rel)
    return imports, reexports


def affected_by_importers(files: list[str], imports: dict[str, set[str]], reexports: dict[str, set[str]],
                          changed: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """({spec: [reason, ...]}, changed files no spec imports). A spec is selected for a changed file it imports,
    or imports through one re-export (a file that `export ... from`s the changed file)."""
    reasons: dict[str, list[str]] = {}
    unreached: list[str] = []
    specs = [f for f in files if is_test(f)]
    for ch in changed:
        hit = False
        via = {r for r, targets in reexports.items() if ch in targets and r != ch}
        for spec in specs:
            if spec == ch:
                continue
            deps = imports.get(spec, set())
            if ch in deps:
                reasons.setdefault(spec, []).append("imports %s" % ch)
                hit = True
            for r in sorted(via & deps):
                reasons.setdefault(spec, []).append("imports %s, which re-exports %s" % (r, ch))
                hit = True
        if not hit and not is_test(ch):
            unreached.append(ch)
    return reasons, unreached


def run_importers(root: str, changed: list[str], base: str | None, head: str | None) -> tuple[int, str]:
    if not changed:
        if not base:
            raise Surprise("name the changed files (--changed) or a --base")
        names = git(root, "diff", "--name-only", "--diff-filter=ACMR", base, *([head] if head else [])).splitlines()
        changed = [n for n in names if n.endswith(IMPORT_EXTS)]
    files = _tracked_sources(root)
    for c in changed:
        if c not in files and os.path.isfile(os.path.join(root, c)):
            files.append(c)  # a new, not yet tracked file
    imports, reexports = import_graph(root, files)
    reasons, unreached = affected_by_importers(files, imports, reexports, changed)
    out = ["AFFECTED_SPECS: %d spec(s) import %d changed file(s) (importer graph, one re-export deep)" % (
        len(reasons), len(changed))]
    if not reasons:
        out[0] = "AFFECTED_SPECS: none — no spec imports a changed file"
    for spec in sorted(reasons):
        out.append("- %s (%s)" % (spec, "; ".join(dict.fromkeys(reasons[spec]))))
    out += ["- NO-IMPORTER %s (no spec imports it; CI covers it)" % u for u in unreached]
    return 0, "\n".join(out)


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)
            print("SELFTEST FAIL  " + name)

    check("quoted tokens, comments ignored",
          tokens_of('  cols = ["id", "name"]  # x') == {"id", "name"} and tokens_of("// \"abc\"") == set())
    check("test paths", is_test("tests/a.py") and is_test("src/foo_test.go") and not is_test("src/a.py"))
    with tempfile.TemporaryDirectory() as tmp:
        def sh(*a: str) -> None:
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
            subprocess.run(["/usr/bin/git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t",
                            "-c", "commit.gpgsign=false", *a], check=True, capture_output=True, env=env)

        def put(rel: str, text: str) -> None:
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w") as fh:
                fh.write(text)

        sh("init", "-q")
        put("src/settings.py", 'COLUMNS = ["id", "name", "kind"]\nLIMIT = 26\n')
        put("tests/test_settings.py", 'EXPECTED_COLUMNS = ["id", "name", "kind"]\n')
        put("tests/test_other.py", 'KEYS = ["kind"]\nCOUNT = 26\n')
        put("tests/test_mine.py", 'assert cols == ["id", "name", "kind"]\n')
        put("tests/test_quiet.py", 'assert True\n')
        dossier = os.path.join(tmp, "W-1.md")
        put("W-1.md", "---\nbaseline_commit: BASE\n---\n## Work packages\n\n"
                      "| Package | Owned paths | Depends on |\n|---|---|---|\n"
                      "| P1 settings | `src/settings.py`, `tests/test_mine.py` | — |\n")
        sh("add", "-A")
        sh("commit", "-q", "-m", "base")
        base = subprocess.run(["/usr/bin/git", "-C", tmp, "rev-parse", "HEAD"], capture_output=True,
                              text=True).stdout.strip()
        # the contract renames a column and adds one; also a new stub file (ignored)
        put("src/settings.py", 'COLUMNS = ["id", "title", "kind", "tags"]\nLIMIT = 27\n')
        put("src/new_stub.py", 'X = ["id", "title"]\n')
        with open(dossier) as fh:
            body = fh.read().replace("baseline_commit: BASE", "baseline_commit: " + base)
        with open(dossier, "w") as fh:
            fh.write(body)
        code, text = run(tmp, dossier, None, None, ["26"])
        check("unowned affected test is exit 1", code == 1)
        check("the column list test is found", "tests/test_settings.py (owner: UNOWNED" in text)
        check("an owned test names its package", "tests/test_mine.py (owner: P1" in text)
        check("the --literal count hits tests/test_other.py", "tests/test_other.py" in text and "26" in text)
        check("a quiet test is not listed", "test_quiet" not in text)
        code, text = run(tmp, dossier, None, None, [])
        check("no --literal: the count test is not listed", "test_other" not in text)
        # nothing changed against HEAD
        sh("add", "-A")
        sh("commit", "-q", "-m", "contract")
        code, text = run(tmp, dossier, base, "HEAD", [])
        check("commit mode (--head) finds the same list test", "tests/test_settings.py" in text)
        code, text = run(tmp, dossier, "HEAD", "HEAD", [])
        check("empty diff is clean", code == 0 and text.startswith("AFFECTED_TESTS: none"))
    with tempfile.TemporaryDirectory() as tmp:
        def put(rel: str, text: str) -> None:
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w") as fh:
                fh.write(text)

        put("src/repo/users.ts", "export const findUser = 1;\n")
        put("src/tool.spec.ts", "import { vi } from 'vitest';\n"
            "vi.mock('./repo/users', () => ({\n  findUser: vi.fn(),\n}));\n")
        put("src/tool2.spec.ts", "vi.mock('../repo/users.js', () => ({\n  findUser: vi.fn(),\n  listUsers: vi.fn(),\n}));\n")
        put("src/auto.spec.ts", "vi.mock('./repo/users');\n")
        put("src/other.spec.ts", "jest.mock('./repo/accounts', () => ({ findUser: jest.fn() }));\n")
        put("tests/test_users.py", "from unittest import mock\n\n"
            "@mock.patch('app.repo.users.fetch', spec=['fetch'])\ndef test_a(m): pass\n")
        code, text = run_factory_mocks(tmp, "src/repo/users.ts", ["listUsers"])
        check("factory mock omitting the member is listed", "src/tool.spec.ts:2" in text and code == 1)
        check("factory mock naming the member is not listed", "tool2.spec" not in text)
        check("automock and other modules are not listed", "auto.spec" not in text and "other.spec" not in text)
        code, text = run_factory_mocks(tmp, "app/repo/users.py", ["list_users"])
        check("python patch with a spec omitting the member is listed", "tests/test_users.py:3  patch-spec" in text)
        code, text = run_factory_mocks(tmp, "src/repo/users.ts", ["findUser"])
        check("a member every factory names gives none and exit 0", code == 0 and text.startswith("FACTORY_MOCK: none"))
    # #805: the importer graph selects a sibling spec that builds the changed module's config under another file name
    with tempfile.TemporaryDirectory() as tmp:
        def put(rel: str, text: str) -> None:
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w") as fh:
                fh.write(text)

        put("src/auth/server.ts", "export const authConfig = { plugins: ['a', 'b'] };\n")
        put("src/auth/server.spec.ts", "import { authConfig } from './server';\nit('pins plugins', () => {});\n")
        put("src/auth/preview-server.spec.ts", "import { authConfig } from './server.js';\nit('pins preview plugins', () => {});\n")
        put("src/auth/index.ts", "export * from './server';\n")
        put("src/app.spec.ts", "import { authConfig } from './auth';\nit('x', () => {});\n")
        put("src/alias.spec.ts", "import { authConfig } from '@/auth/server';\nit('x', () => {});\n")
        put("src/mocked.spec.ts", "vi.mock('./auth/server', () => ({}));\n")
        put("src/lazy.spec.ts", "const m = await import('./auth/server');\n")
        put("src/unrelated.spec.ts", "import { x } from './other';\nimport { vi } from 'vitest';\n")
        put("src/other.ts", "export const x = 1;\n")
        put("src/orphan.ts", "export const o = 1;\n")
        put("app/svc.py", "X = 1\n")
        put("tests/test_svc.py", "from app.svc import X\n")
        code, text = run_importers(tmp, ["src/auth/server.ts"], None, None)
        check("importers: the spec next to the file is selected", "src/auth/server.spec.ts (imports src/auth/server.ts)" in text)
        check("importers: a preview-server.spec.ts sibling with another name is selected",
              "src/auth/preview-server.spec.ts (imports src/auth/server.ts)" in text and code == 0)
        check("importers: a spec importing through one re-export is selected, with the reason",
              "src/app.spec.ts (imports src/auth/index.ts, which re-exports src/auth/server.ts)" in text)
        check("importers: an alias import, a mock target and a dynamic import are selected",
              "src/alias.spec.ts" in text and "src/mocked.spec.ts" in text and "src/lazy.spec.ts" in text)
        check("importers: an unrelated spec is not selected", "unrelated.spec" not in text and "test_svc" not in text)
        code, text = run_importers(tmp, ["src/orphan.ts"], None, None)
        check("importers: a changed file no spec imports is listed NO-IMPORTER",
              text.startswith("AFFECTED_SPECS: none") and "NO-IMPORTER src/orphan.ts" in text)
        code, text = run_importers(tmp, ["app/svc.py"], None, None)
        check("importers: a Python test importing the changed module is selected", "tests/test_svc.py (imports app/svc.py)" in text)
    print("selftest: %d failure(s)" % len(failures))
    return 1 if failures else 0


def main_factory_mocks(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="affected_literals.py factory-mocks")
    ap.add_argument("--root", default=".")
    ap.add_argument("--module", required=True, help="path of the module whose imports the contract changes")
    ap.add_argument("--member", action="append", required=True, help="the new member (repeat for several)")
    args = ap.parse_args(argv)
    code, text = run_factory_mocks(args.root, args.module, args.member)
    print(text)
    return code


def main_importers(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="affected_literals.py importers")
    ap.add_argument("--root", default=".")
    ap.add_argument("--changed", action="append", default=[], help="a changed file, repo-relative (repeat)")
    ap.add_argument("--base", help="diff base: the changed files are the diff of BASE (to HEAD)")
    ap.add_argument("--head")
    args = ap.parse_args(argv)
    try:
        code, text = run_importers(args.root, args.changed, args.base, args.head)
    except Surprise as exc:
        print("affected_literals: %s" % exc, file=sys.stderr)
        return 2
    print(text)
    return code


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "importers":
        return main_importers(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "factory-mocks":
        return main_factory_mocks(sys.argv[2:])
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--dossier")
    ap.add_argument("--base")
    ap.add_argument("--head")
    ap.add_argument("--literal", action="append", default=[])
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.root or not args.dossier:
        ap.error("--root and --dossier are required")
    try:
        code, text = run(args.root, args.dossier, args.base, args.head, args.literal)
    except Surprise as exc:
        print("affected_literals: %s" % exc, file=sys.stderr)
        return 2
    except Exception as exc:  # driver_common.Surprise from the package table
        print("affected_literals: %s" % exc, file=sys.stderr)
        return 2
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
