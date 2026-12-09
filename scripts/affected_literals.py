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


def main() -> int:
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
