#!/usr/bin/env python3
"""Which files still use something a change dropped, renamed or redefined.

The largest single cause of a red integration run is a shared change that did
not reach every consumer: a column dropped while an older test still inserts
it, a helper whose meaning changed under fifteen tests that call it, a renamed
constant a shell check still spells. A compile catches the typed uses on the
platform it runs on. It never sees SQL in a string, a shell script, a fixture,
a file behind another target's `cfg`, or a helper whose signature stayed the
same. This census finds those by search, in seconds, before a test run does in
an hour.

What it reads (read-only, stdlib, no model):

    git diff -U0 BASE [HEAD]      one change: a build (`--base` alone) or, with
                                  `--per-merge`, each first-parent merge of
                                  BASE..HEAD taken alone (the stub: every
                                  dossier's merge is one change)
    one pass over the tree        where each dropped name, and each changed
                                  helper's name, is still spelled
    code_nav.py outline           the functions a change touched in a shared
                                  test helper file

Two findings:

    DROPPED   a name whose declaration the change removed and no added line keeps
              (a field, function, type, constant or variable of two words or
              more: `remote_url`, `adminPool`, `MAX_ROWS_2`),
              or the object of an added `drop column|table|function|index|type
              X` or `rename ... X to`, that a file at HEAD still spells. One row
              per file: `DROPPED <name>: <path>:<line>[, <line>...] (<class>,
              owner: <package|UNOWNED>)`. The classes are test, script, data,
              code and doc. A doc hit never fails the run. Migration
              directories are history and are not searched. A name spelled in
              more than `--max-hits` files (four times that for an SQL drop) is
              common, not a consumer, and is listed once as `COMMON <name>: <n>
              files`. A name another line at HEAD still declares is not dropped.
    HELPER    a function changed in a shared test helper file (`tests/common/`,
              `test_support`, `testutil`, `fixtures/`, `conftest.py`, or
              `--helper-glob`): `HELPER <fn> (<file>): <n> call sites in <k>
              files the change did not touch`, then one `RUN <path>` per such
              file. A changed helper is a reason to run its callers, never a
              defect by itself.

A row is a place to read, never a verdict: a dropped name may be a new local
of the same spelling. Rule each `DROPPED` row (fix it, give it an owner, or log
why it is not a consumer) and run every `RUN` file before the run that would
otherwise find it.

# Usage

    consumer_census.py --root X --base REF [--head REF] [--dossier DOSSIER.md]
                       [--owned GLOB ...] [--per-merge] [--max-hits 12]
                       [--helper-glob GLOB ...] [--exclude GLOB ...]
                       [--no-helpers] [--log DOSSIER.md]
    consumer_census.py --selftest

`--base` defaults to the dossier's `baseline_commit`. Without `--head` the
working tree is compared and searched. `--dossier` names the work packages, so
a hit in a path a package owns has an owner; `--owned` adds paths by hand.
Prints the rows, then one summary line:

    CONSUMER-CENSUS: <d> dropped name(s) still spelled in <f> file(s), <u> unowned; <h> changed helper(s), <r> file(s) to run
    CONSUMER-CENSUS: none — <n> dropped name(s) searched, no consumer left

Exit 0 when no unowned `DROPPED` row is left (doc rows and `RUN` rows never
fail), 1 otherwise, 2 on a usage or git surprise.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{4,}")
# two words or more: snake_case, camelCase, PascalCase with two humps, or a digit inside
COMPOUND_RE = re.compile(r"[a-z0-9]_[A-Za-z0-9]|[a-z][A-Z]|[A-Za-z]\d")
COMMENT_RE = re.compile(r"^\s*(?://|#|\*|/\*|--|;|\"\"\"|''')")
SQL_DROP_RE = re.compile(
    r"\bdrop\s+(?:column|table|function|procedure|index|type|view|trigger|policy|sequence)\s+"
    r"(?:if\s+exists\s+)?(?:only\s+)?\"?([A-Za-z_][\w.]*)", re.I)
SQL_RENAME_RE = re.compile(r"\brename\s+(?:column\s+|constraint\s+)?\"?([A-Za-z_]\w*)\"?\s+to\b", re.I)
MIGRATION_DIR_RE = re.compile(r"(^|/)[Mm]igrations?(/|$)")
TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|e2e)(/|$)|(^|/)test_[^/]*$|_test\.[A-Za-z]+$"
    r"|\.(test|spec)\.[A-Za-z]+$|Tests?\.[A-Za-z]+$")
HELPER_GLOBS = ["*/tests/common/*", "*tests/common/*", "*test_support*", "*test-support*", "*testutil*",
                "*TestSupport*", "*/fixtures/*.rs", "*/fixtures/*.py", "*/fixtures/*.cs", "*conftest.py"]
EXCLUDE_GLOBS = [".discovery/*", "docs/adr/*", "*.lock", "*.svg", "*.png", "*.snap", "CHANGELOG*", "*/CHANGELOG*",
                 "docs/architecture/*.json", ".agent-staging/*", "*.min.js"]
SOURCE_EXT = (".rs", ".py", ".cs")
SCRIPT_EXT = (".sh", ".bash", ".zsh", ".ps1", ".py", ".js", ".ts", ".mjs")
DATA_EXT = (".sql", ".json", ".toml", ".yaml", ".yml", ".tf", ".tfvars", ".env", ".ini", ".csv", ".tsv", ".xml", ".hcl")
DOC_EXT = (".md", ".txt", ".rst", ".adoc")
FN_KINDS = ("fn", "def", "method", "function")
# a line that DECLARES the name it spells: the name still exists, so its other spellings bind to that
DECL_RE = re.compile(
    r"\b(?:fn|struct|enum|trait|type|const|static|mod|def|class|interface|record|macro_rules!|function|export|readonly|local|declare)\s+"
    r"(?:mut\s+|-\w+\s+)*([A-Za-z_]\w*)"
    r"|^\s*(?:pub(?:\([a-z]+\))?\s+)?([A-Za-z_]\w*)\s*:\s*[A-Za-z&\[(<]"      # a field or a parameter on its own line
    r"|^\s*([A-Za-z_]\w*)\s*(?:=(?!=)|\(\)\s*\{)"                             # a shell or script assignment, a shell function
    r"|\b(?:public|private|protected|internal)\s+(?:[\w<>\[\],?.]+\s+)+([A-Za-z_]\w*)\s*(?:\(|\{|;|=)")


DECLARED = "\0declared"       # the key under which grep_names records that a name is still declared somewhere


class Surprise(Exception):
    pass


def git(root: str, *args: str, ok: tuple[int, ...] = (0,)) -> str:
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    p = subprocess.run(["/usr/bin/git", "-C", root, *args], capture_output=True, text=True, env=env, errors="replace")
    if p.returncode not in ok:
        raise Surprise("git %s failed: %s" % (" ".join(args[:2]), p.stderr.strip()[:200]))
    return p.stdout


def matches(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, g) for g in globs)


def path_class(path: str) -> str:
    low = path.lower()
    if low.endswith(DOC_EXT):
        return "doc"
    if TEST_PATH_RE.search(path):
        return "test"
    if low.endswith(DATA_EXT):
        return "data"
    if low.endswith((".sh", ".bash", ".zsh", ".ps1")) or re.search(r"^(scripts?|deploy|ci|\.github)/", low):
        return "script"
    return "code"


def compound(name: str) -> bool:
    return bool(COMPOUND_RE.search(name)) and not name.isupper() or (name.isupper() and "_" in name and len(name) >= 7)


def parse_diff(diff: str) -> dict:
    """{"removed": {name}, "added": {name}, "sql": {name}, "files": {path}, "hunks": {path: [(start, end)]}} of one diff.
    `hunks` holds the post-image line ranges; a pure deletion counts as the line it left."""
    removed: set[str] = set()
    declared: set[str] = set()
    added: set[str] = set()
    sql: set[str] = set()
    files: set[str] = set()
    hunks: dict[str, list[tuple[int, int]]] = {}
    cur = ""
    for raw in diff.split("\n"):
        if raw.startswith("+++ "):
            cur = raw[6:] if raw.startswith("+++ b/") else ""
            if cur:
                files.add(cur)
            continue
        if raw.startswith("--- "):
            if raw.startswith("--- a/"):
                files.add(raw[6:])
            continue
        if raw.startswith("@@"):
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))?", raw)
            if m and cur:
                start, n = int(m.group(1)), int(m.group(2) or "1")
                hunks.setdefault(cur, []).append((start, start + max(n, 1) - 1))
            continue
        if raw.startswith("-"):
            body = raw[1:]
            if not COMMENT_RE.match(body):
                removed.update(IDENT_RE.findall(body))
                declared.update(g for m in DECL_RE.finditer(body) for g in m.groups() if g)
        elif raw.startswith("+"):
            body = raw[1:]
            drops = [m.group(1).split(".")[-1] for m in SQL_DROP_RE.finditer(body)]
            drops += [m.group(1) for m in SQL_RENAME_RE.finditer(body)]
            if drops:
                sql.update(drops)       # the line that drops a name does not keep it
                continue
            added.update(IDENT_RE.findall(body))
    return {"removed": removed, "declared": declared, "added": added, "sql": sql, "files": files, "hunks": hunks}


def dropped_names(d: dict) -> list[str]:
    names = {n for n in d["declared"] - d["added"] if compound(n)}
    names |= {n for n in d["sql"] if len(n) >= 4}
    return sorted(names)


def tree_files(root: str, head: str | None):
    """(path, text) of every tracked text file at `head` (the working tree when None), files over 1 MB skipped."""
    if not head:
        for path in git(root, "ls-files", "-z").split("\0"):
            full = os.path.join(root, path)
            try:
                if not path or os.path.islink(full) or os.path.getsize(full) > 1_000_000:
                    continue
                with open(full, "rb") as fh:
                    raw = fh.read()
            except OSError:
                continue
            if b"\0" not in raw[:8000]:
                yield path, raw.decode("utf-8", "replace")
        return
    rows = []
    for row in git(root, "ls-tree", "-r", "-l", "-z", head).split("\0"):
        meta, _, path = row.partition("\t")
        f = meta.split()
        if len(f) == 4 and f[1] == "blob" and f[3].isdigit() and int(f[3]) <= 1_000_000:
            rows.append((f[2], path))
    p = subprocess.run(["/usr/bin/git", "-C", root, "cat-file", "--batch"], input="".join(s + "\n" for s, _ in rows).encode(),
                       capture_output=True)
    if p.returncode != 0:
        raise Surprise("git cat-file failed: %s" % p.stderr.decode("utf-8", "replace").strip()[:200])
    buf, pos = p.stdout, 0
    for _, path in rows:
        nl = buf.index(b"\n", pos)
        size = int(buf[pos:nl].split()[-1])
        raw = buf[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
        if b"\0" not in raw[:8000]:
            yield path, raw.decode("utf-8", "replace")


def grep_names(root: str, names: set[str], head: str | None, skip=None) -> dict[str, dict[str, list[int]]]:
    """{name: {path: [line, ...]}} for the whole-word spellings of every name at `head` (the working tree when
    None). One pass over the tree: the cost does not grow with the number of names. `skip(path)` leaves a file out."""
    hits: dict[str, dict[str, list[int]]] = {}
    if not names:
        return hits
    for path, text in tree_files(root, head):
        if skip and skip(path):
            continue
        if not names & set(IDENT_RE.findall(text)):
            continue
        doc = path.lower().endswith(DOC_EXT)
        for n, line in enumerate(text.split("\n"), 1):
            found = names & set(IDENT_RE.findall(line))
            if not found or (not doc and COMMENT_RE.match(line)):
                continue
            declared = set() if doc else {g for m in DECL_RE.finditer(line) for g in m.groups() if g}
            for name in found:
                hits.setdefault(name, {}).setdefault(path, []).append(n)
                if name in declared:
                    hits[name].setdefault(DECLARED, []).append(n)
    return hits


def package_rows(dossier: str | None) -> list[dict]:
    if not dossier:
        return []
    import merge_packages as mp
    with open(dossier, encoding="utf-8") as fh:
        return mp.parse_package_table(fh.read())


def owner_of(path: str, rows: list[dict], owned: list[str]) -> str | None:
    if rows:
        import merge_packages as mp
        for row in rows:
            if mp.inside(path, row["owned"]):
                return row["id"]
    if owned and (matches(path, owned) or any(path == o or path.startswith(o.rstrip("/") + "/") for o in owned)):
        return "owned"
    return None


def baseline_of(dossier: str) -> str:
    with open(dossier, encoding="utf-8") as fh:
        m = re.search(r"^baseline_commit:\s*(\S+)", fh.read(), re.M)
    if not m:
        raise Surprise("the dossier has no `baseline_commit:`; pass --base")
    return m.group(1).strip("'\"")


def changed_helpers(root: str, d: dict, globs: list[str]) -> list[tuple[str, str]]:
    """(file, function) for every function whose lines the change touched in a shared test helper file."""
    out: list[tuple[str, str]] = []
    for path in sorted(d["hunks"]):
        if not path.endswith(SOURCE_EXT) or not matches(path, globs) or not os.path.isfile(os.path.join(root, path)):
            continue
        p = subprocess.run([sys.executable, os.path.join(HERE, "code_nav.py"), "outline", os.path.join(root, path)],
                           capture_output=True, text=True, errors="replace")
        if p.returncode != 0:
            continue
        for row in p.stdout.splitlines():
            m = re.match(r"\s*(\d+)-(\d+)\s+(\S+)\s+(\S+)", row)
            if not m or m.group(3) not in FN_KINDS:
                continue
            a, b, name = int(m.group(1)), int(m.group(2)), m.group(4)
            if any(s <= b and e >= a for s, e in d["hunks"][path]):
                out.append((path, name))
    return out


def bare(fn: str) -> str:
    return re.split(r"::|\.", fn)[-1]


def census(root: str, diff: str, head: str | None, rows: list[dict], owned: list[str], max_hits: int,
           helper_globs: list[str], exclude: list[str], helpers: bool, label: str = "",
           found: dict[str, dict[str, list[int]]] | None = None) -> dict:
    d = parse_diff(diff)
    names = dropped_names(d)
    changed = changed_helpers(root, d, helper_globs) if helpers else []
    skip = lambda p: bool(MIGRATION_DIR_RE.search(p)) or matches(p, exclude)  # noqa: E731
    if found is None:
        found = grep_names(root, set(names) | {bare(fn) for _, fn in changed}, head, skip)
    out: list[str] = []
    files: set[str] = set()
    unowned = 0
    live = 0
    alive = 0
    for name in names:
        hits = {p: ls for p, ls in found.get(name, {}).items()
                if not MIGRATION_DIR_RE.search(p) and not matches(p, exclude)}
        if hits.pop(DECLARED, None) and name not in d["sql"]:
            alive += 1          # still declared at HEAD: the change dropped one use of it, not the name
            continue
        if not hits:
            continue
        if len(hits) > (max_hits * 4 if name in d["sql"] else max_hits):
            out.append("COMMON %s: %d files" % (name, len(hits)))
            continue
        live += 1
        for path in sorted(hits):
            cls = path_class(path)
            owner = owner_of(path, rows, owned)
            fails = cls != "doc" and owner is None
            unowned += fails
            files.add(path)
            ls = hits[path]
            out.append("DROPPED %s: %s:%s%s (%s, owner: %s)" % (
                name, path, ", ".join(str(n) for n in ls[:5]), " ..." if len(ls) > 5 else "", cls,
                owner or ("doc" if cls == "doc" else "UNOWNED")))
    run: set[str] = set()
    n_helpers = 0
    for path, fn in changed:
        sites = {p: len(ls) for p, ls in found.get(bare(fn), {}).items()
                 if p != DECLARED and p not in d["files"] and p != path and p.endswith(SOURCE_EXT)
                 and not MIGRATION_DIR_RE.search(p) and not matches(p, exclude)}
        if not sites:
            continue
        n_helpers += 1
        if len(sites) > max_hits * 4:
            out.append("HELPER %s (%s): %d files spell it; too many to list, run the suite that owns them" % (
                fn, path, len(sites)))
            continue
        out.append("HELPER %s (%s): %d call sites in %d files the change did not touch" % (
            fn, path, sum(sites.values()), len(sites)))
        run.update(sites)
    out.extend("RUN %s" % p for p in sorted(run))
    if label and out:
        out.insert(0, "== %s" % label)
    return {"rows": out, "searched": len(names), "alive": alive, "live": live, "files": files, "unowned": unowned,
            "helpers": n_helpers, "run": run}


def summary(parts: list[dict]) -> tuple[int, str]:
    live = sum(p["live"] for p in parts)
    files = set().union(*[p["files"] for p in parts]) if parts else set()
    unowned = sum(p["unowned"] for p in parts)
    helpers = sum(p["helpers"] for p in parts)
    run = set().union(*[p["run"] for p in parts]) if parts else set()
    searched = sum(p["searched"] for p in parts)
    if not live and not helpers:
        return 0, "CONSUMER-CENSUS: none — %d dropped name(s) searched, no consumer left" % searched
    return (1 if unowned else 0), (
        "CONSUMER-CENSUS: %d dropped name(s) still spelled in %d file(s), %d unowned; %d changed helper(s), %d file(s) to run"
        % (live, len(files), unowned, helpers, len(run)))


def merges_of(root: str, base: str, head: str) -> list[tuple[str, str]]:
    """(sha, subject) of every first-parent merge of base..head, oldest first."""
    out = git(root, "log", "--first-parent", "--merges", "--reverse", "--format=%H\t%s", "%s..%s" % (base, head))
    return [tuple(r.split("\t", 1)) for r in out.splitlines() if "\t" in r]  # type: ignore[misc]


def run(a: argparse.Namespace) -> tuple[int, str]:
    rows = package_rows(a.dossier)
    base = a.base or (baseline_of(a.dossier) if a.dossier else None)
    if not base:
        raise Surprise("pass --base, or --dossier with a `baseline_commit:`")
    git(a.root, "rev-parse", "--verify", base + "^{commit}")
    exclude = EXCLUDE_GLOBS + a.exclude
    globs = HELPER_GLOBS + a.helper_glob
    parts: list[dict] = []
    if a.per_merge:
        head = a.head or "HEAD"
        diffs = [(sha, subject, git(a.root, "diff", "-U0", "--no-color", sha + "^1", sha))
                 for sha, subject in merges_of(a.root, base, head)]
        every: set[str] = set()
        for _, _, d in diffs:
            pd = parse_diff(d)
            every |= set(dropped_names(pd))
            if not a.no_helpers:
                every |= {bare(fn) for _, fn in changed_helpers(a.root, pd, globs)}
        found = grep_names(a.root, every, a.head, lambda p: bool(MIGRATION_DIR_RE.search(p)) or matches(p, exclude))
        for sha, subject, diff in diffs:
            parts.append(census(a.root, diff, a.head, rows, a.owned, a.max_hits, globs, exclude, not a.no_helpers,
                                "%s %s" % (sha[:9], subject[:80]), found))
    else:
        diff = git(a.root, "diff", "-U0", "--no-color", base, *([a.head] if a.head else []))
        parts.append(census(a.root, diff, a.head, rows, a.owned, a.max_hits, globs, exclude, not a.no_helpers))
    code, line = summary(parts)
    text = "\n".join([r for p in parts for r in p["rows"]] + [line])
    if a.log:
        import dossier_edit
        text += "\n" + dossier_edit.log_or_say(a.log, [line])
    return code, text


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def _repo(tmp: str) -> None:
    def w(rel: str, text: str) -> None:
        full = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)

    def g(*args: str) -> None:
        git(tmp, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args)

    g("init", "-q", "-b", "main")
    w("src/repo.rs", "pub struct Repo {\n    pub remote_url: String,\n    pub name: String,\n}\n")
    w("migrations/0001_init.sql", "create table repo (remote_url text, name text);\n")
    w("tests/common/mod.rs", "pub fn db_pool() -> u32 {\n    1\n}\n\npub fn other() -> u32 {\n    2\n}\n")
    w("tests/old_test.rs", "mod common;\n#[test]\nfn t() {\n    let p = common::db_pool();\n"
                           "    run(\"insert into repo (remote_url) values ('x')\");\n}\n")
    w("tests/untouched_test.rs", "mod common;\n#[test]\nfn u() {\n    let q = common::other();\n}\n")
    w("scripts/check.sh", "psql -c 'select remote_url from repo'\n")
    w("docs/notes.md", "The remote_url column holds the origin.\n")
    g("add", "-A")
    g("commit", "-q", "-m", "base")
    g("tag", "base")
    g("checkout", "-q", "-b", "feat")
    w("src/repo.rs", "pub struct Repo {\n    pub name: String,\n}\n")
    w("migrations/0002_drop.sql", "alter table repo drop column remote_url;\n")
    w("tests/common/mod.rs", "pub fn db_pool() -> u32 {\n    7\n}\n\npub fn other() -> u32 {\n    2\n}\n")
    g("add", "-A")
    g("commit", "-q", "-m", "drop the column, change the helper")
    g("checkout", "-q", "main")
    g("merge", "-q", "--no-ff", "feat", "-m", "Merge pull request #7 from x/feat")


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, cond: bool) -> None:
        if not cond:
            bad.append(name)

    d = parse_diff("--- a/a.rs\n+++ b/a.rs\n@@ -1,2 +1,1 @@\n-    pub remote_url: String,\n-    let admin_pool = 1; // x\n"
                   "+    let admin_pool = 2;\n--- /dev/null\n+++ b/m/2.sql\n@@ -0,0 +1 @@\n"
                   "+alter table repo drop column if exists old_flag;\n+alter table t rename column first_seen to seen_at;\n")
    check("removed and not kept", "remote_url" in dropped_names(d) and "admin_pool" not in dropped_names(d))
    check("sql drop and rename", {"old_flag", "first_seen"} <= set(dropped_names(d)) and "seen_at" not in dropped_names(d))
    check("hunk range", d["hunks"]["a.rs"] == [(1, 1)])
    check("compound", compound("remote_url") and compound("adminPool") and compound("MAX_ROWS") and compound("Utf8Path")
          and not compound("result") and not compound("String") and not compound("TODO"))
    check("classes", path_class("crates/a/tests/x.rs") == "test" and path_class("scripts/check.sh") == "script"
          and path_class("deploy/seed.sql") == "data" and path_class("docs/a.md") == "doc"
          and path_class("crates/a/src/lib.rs") == "code")
    with tempfile.TemporaryDirectory() as tmp:
        _repo(tmp)
        ns = argparse.Namespace(root=tmp, base="base", head=None, dossier=None, owned=[], per_merge=False, max_hits=12,
                                helper_glob=[], exclude=[], no_helpers=False, log=None)
        code, text = run(ns)
        check("build mode fails on unowned", code == 1)
        check("test hit", "DROPPED remote_url: tests/old_test.rs:5 (test, owner: UNOWNED)" in text)
        check("script hit", "DROPPED remote_url: scripts/check.sh:1 (script, owner: UNOWNED)" in text)
        check("doc hit never fails", "docs/notes.md:1 (doc, owner: doc)" in text)
        check("migrations not searched", "migrations/0001_init.sql" not in text)
        check("helper row", "HELPER db_pool (tests/common/mod.rs): 1 call sites in 1 files" in text)
        check("run row", "RUN tests/old_test.rs" in text and "RUN tests/untouched_test.rs" not in text)
        check("summary", "CONSUMER-CENSUS: 1 dropped name(s) still spelled in 3 file(s), 2 unowned; 1 changed helper(s), 1 file(s) to run" in text)
        ns.owned = ["tests/*", "scripts"]
        code, text = run(ns)
        check("owned passes", code == 0 and "owner: owned" in text)
        ns.owned, ns.per_merge = [], True
        code, text = run(ns)
        check("per merge", code == 1 and "== " in text and "Merge pull request #7" in text)
        ns.per_merge, ns.max_hits = False, 0
        code, text = run(ns)
        check("common", "COMMON remote_url: 3 files" in text and code == 0)
        ns.base = "main"
        code, text = run(ns)
        check("no change", code == 0 and text.startswith("CONSUMER-CENSUS: none"))
    for name in bad:
        print("selftest FAILED: %s" % name)
    print("selftest: %s" % ("FAILED" if bad else "ok"))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head")
    ap.add_argument("--dossier")
    ap.add_argument("--owned", action="append", default=[])
    ap.add_argument("--per-merge", action="store_true")
    ap.add_argument("--max-hits", type=int, default=12)
    ap.add_argument("--helper-glob", action="append", default=[])
    ap.add_argument("--exclude", action="append", default=[])
    ap.add_argument("--no-helpers", action="store_true")
    ap.add_argument("--log")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.root:
        ap.error("--root is required")
    try:
        code, text = run(a)
    except Surprise as exc:
        print("consumer_census: %s" % exc, file=sys.stderr)
        return 2
    except Exception as exc:  # the package table's own surprise
        print("consumer_census: %s" % exc, file=sys.stderr)
        return 2
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
