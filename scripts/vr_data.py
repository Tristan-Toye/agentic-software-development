#!/usr/bin/env python3
"""Derive the data model of a repo: tables from migrations, access from Rust source.

No model in the loop, deterministic (same input, byte-identical output), Python standard library only.

Usage:
    vr_data.py build  --repo REPO [--name NAME] [--migrations DIR]... [--out-dir docs/architecture] [--stem data-model] [--strict] [--json]
    vr_data.py check  --repo REPO [--name NAME] [same options]   # exit 1 when a committed file differs from a fresh derivation
    vr_data.py owners --repo REPO --max-crates N --max-modules M [--allow FILE] [--migrations DIR]...
    vr_data.py --selftest

--name NAME is the repository name in the view title ("Data model of NAME") and meta.repo; default is the basename of the
`origin` remote URL. The checkout folder name and HEAD are never used, so two copies of one tree under different folder
names give the same bytes. With no --name and no `origin` remote the tool refuses (exit 2). check builds with the NAME it
is given (or the same default).

Outputs of build (in OUT_DIR):
    <stem>.json           graph of view `data` (meta.mermaid.type erDiagram), one group per table domain
    table-ownership.md    one row per table: owner candidate, writers, readers, migrations, flags
and a stdout summary (counts, UNPARSED statements). Exit codes: 0 ok, 1 finding, 2 usage or unreadable input.

Part 1, the schema (migrations). Directories: every `--migrations DIR` (repeatable), else every directory named
`migrations` that holds `NNNN_*.sql` files among the candidate files. Candidate files: `git ls-files` (tracked plus
untracked-not-ignored) in a git work tree, else a walk; target/, .git/, node_modules/, vendor/, .discovery/ are skipped.
Files are replayed in numeric order (then name), directories in sorted order, into one model. A small tolerant DDL
reader, not a parser: `--` and nested `/* */` comments are stripped, 'strings' (also E'..'), "identifiers" and
dollar-quoted bodies ($$..$$, $tag$..$tag$) are respected, statements split on top-level `;`. Identifiers are
lower-cased and schema qualifiers dropped (two schemas with one table name collide). Understood, keywords any case:
  create [unlogged] table [if not exists] [s.]t ( column definitions | table constraints | like other )
      column: name type [not null] [primary key] [references t(c)] (type = text up to the first constraint keyword)
      constraint: [constraint n] primary key (..) | foreign key (..) references t (..) | unique | check | exclude
  create table x partition of parent ...   a partition of the parent, not a table; a later attach partition also
  create [or replace] [materialized] view  kind `view`, columns unknown
  alter table|view [if exists] [only] t <actions, comma separated>: add [column] [if not exists] def, drop column,
      rename column a to b, rename to, add constraint .. primary key/foreign key/unique/check, drop constraint,
      alter column c [set data] type T | set not null | drop not null (set/drop default etc. are ignored),
      enable / disable row level security, and the known no-model actions (force, validate, owner to, set, ...)
  drop table|view [if exists] a, b     create policy n on t / drop policy n on t
Everything else (functions, grants, indexes, triggers, comments, inserts) is ignored for the model. A table with
row level security enabled or policies gets the node stereotype `rls, N policies`; partitioned tables add
`K partitions`. A node's evidence: its create statement (note `create`) plus one entry per altering migration file
(note `alter`, line of the first alter statement in that file). Columns carry no evidence of their own.
UNPARSED: a statement that begins `create|alter ... table` (or sits in an anonymous DO block) that the reader cannot
interpret (CTAS, alter of an unknown table, an unknown alter action) is listed with path:line, never dropped;
--strict makes build and check exit 1 on any.
Members of a table node: `name type` plus ` PK`, ` FK`, ` NOT NULL` (NOT NULL only when explicit and not PK), in
declaration order, final state after all migrations.

Part 2, access (Rust only in v1: no .sql files outside migrations, no Python or shell). Candidate .rs files
exclude any path with a tests/, benches/ or examples/ directory, and everything from the first `#[cfg(test)]` line
on. String literals are found with a comment-aware scanner (normal, byte, raw `r"..."` and `r#"..."#`, multi-line;
adjacent-piece `concat!` is out of scope, so an SQL string split over pieces is read piecewise). A literal counts
when its lower-cased text has one of insert into | update | delete from | merge into | select | with as a word and
names a known table (or a partition child, counted for its parent) in a table position:
  WRITE: after insert into, update, delete from, merge into, truncate [table]
  READ:  after from, join, using (so `update t set .. from u` reads u; `select .. for update` is a read; `do update`,
         `for update`, `on update`, `is distinct from`, `extract(x from`, `substring(.. from` are not positions)
  `from a, b` reads both. CTE names declared in the same literal are not tables. An insert .. on conflict .. do update
  is one write. One literal counts once per (table, kind). Placeholders such as `{table}` name nothing.
Attribution: crate = `[package] name` of the nearest Cargo.toml; module = path under src/ (`lib.rs`/`main.rs` = the
crate root, `mod.rs` = its folder, `src/bin/x.rs` and `src/bin/x/main.rs` = `bin::x`); the enclosing `fn` goes into the
evidence note. "SQL-shaped literals naming no known table" counts literals that look like a statement (select..from,
insert into, update..set, delete from, merge into, with..as() but hit no known table.

Graph (view `data`): nodes kind `table` (label table name, members, stereotype) and kind `module` (label
`crate::module`, group `crate:<crate>`); edges kind `fk` table->table (label = column), `writes` and `reads`
module->table with `count` = statements and one evidence entry per statement. Table node group = `domain:<crate>`,
the crate of the module with the most write statements to it (ties: alphabetical on the module; no writer:
`domain:unowned`). Node ids: table:<name>, module:<crate>::<module>. The view carries no commit stamp (git history records
when it changed); `check` drops a `meta.commit` left by older builds.

owners: exit 1 when a table is written from more than N crates or M modules and is not in the allow file (a JSON
list of {"table", "why"}); an entry without `why` is exit 2; an entry for a table that no longer violates is
reported stale and exits 1.
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = "1.0.0"
SKIP_DIRS = {"target", ".git", "node_modules", "vendor", ".discovery"}
TEST_DIRS = {"tests", "benches", "examples"}
MIG_FILE_RE = re.compile(r"^(\d+)_.*\.sql$")


# ------------------------------------------------------------------ candidate files

def git_files(repo: Path):
    try:
        top = subprocess.run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != repo.resolve():
            return None
        r = subprocess.run(["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, text=True)
    except OSError:
        return None
    if r.returncode != 0:
        return None
    return sorted({f for f in r.stdout.split("\0") if f and (repo / f).is_file()})


def resolve_name(repo: Path, name: str | None) -> str:
    """The repository name the view prints: --name, else the basename of the `origin` remote URL.
    The checkout folder name and HEAD are never used, so a renamed copy of the tree gives the same bytes.
    With neither, refuse (give --name)."""
    if name:
        return name
    try:
        r = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"], capture_output=True, text=True)
        url = r.stdout.strip() if r.returncode == 0 else ""
    except OSError:
        url = ""
    base = re.split(r"[/:\\]", url.rstrip("/\\"))[-1] if url else ""
    if base.endswith(".git"):
        base = base[:-4]
    if not base:
        raise FileNotFoundError("no --name given and no git remote `origin` to take the repository name from; "
                 "the checkout folder name is not used, so pass --name NAME (the same NAME to `build` and `check`)")
    return base


def candidate_files(repo: Path) -> list:
    files = git_files(repo)
    if files is None:
        files = []
        for root, dirs, fs in os.walk(repo):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for f in sorted(fs):
                files.append((Path(root) / f).relative_to(repo).as_posix())
    return [f for f in files if not any(p in SKIP_DIRS for p in f.split("/")[:-1])]


def migration_dirs(files: list) -> list:
    dirs = set()
    for f in files:
        parts = f.split("/")
        if len(parts) >= 2 and parts[-2] == "migrations" and MIG_FILE_RE.match(parts[-1]):
            dirs.add("/".join(parts[:-1]))
    return sorted(dirs)


# ------------------------------------------------------------------ SQL reading

IDENT_CH = re.compile(r"[A-Za-z0-9_$]")


def split_statements(text: str):
    """[(start_line, lower-cased clean text with strings and dollar bodies masked, [dollar bodies])]."""
    stmts = []
    out, bodies = [], []
    line, start_line = 1, None
    i, n = 0, len(text)

    def emit(s):
        nonlocal start_line
        if start_line is None and s.strip():
            start_line = line
        out.append(s)

    def flush():
        nonlocal out, bodies, start_line
        t = "".join(out).strip()
        if t:
            stmts.append((start_line or line, t.lower(), bodies))
        out, bodies, start_line = [], [], None

    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            out.append(c)
            i += 1
        elif text.startswith("--", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith("/*", j):
                    depth += 1
                    j += 2
                elif text.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            line += text.count("\n", i, j)
            out.append(" ")
            i = j
        elif c == "'":
            esc = i > 0 and text[i - 1] in "eE" and (i < 2 or not IDENT_CH.match(text[i - 2]))
            j = i + 1
            while j < n:
                if esc and text[j] == "\\":
                    j += 2
                elif text[j] == "'":
                    if text.startswith("''", j):
                        j += 2
                    else:
                        break
                else:
                    j += 1
            line += text.count("\n", i, j)
            emit("'~'")
            i = j + 1
        elif c == '"':
            j = text.find('"', i + 1)
            j = n if j < 0 else j
            name = re.sub(r"\W", "_", text[i + 1:j])
            emit(name)
            i = j + 1
        elif c == "$" and (i == 0 or not IDENT_CH.match(text[i - 1])):
            m = re.match(r"\$([A-Za-z_]\w*)?\$", text[i:])
            if m:
                tag = m.group(0)
                j = text.find(tag, i + len(tag))
                j = n if j < 0 else j
                bodies.append(text[i + len(tag):j])
                line += text.count("\n", i, j)
                emit("$$")
                i = j + len(tag)
            else:
                emit(c)
                i += 1
        elif c == ";":
            flush()
            i += 1
        else:
            emit(c)
            i += 1
    flush()
    return stmts


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def split_top(s: str, sep: str = ",") -> list:
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    last = "".join(cur).strip()
    if last or parts:
        parts.append(last)
    return [p for p in parts if p]


def match_paren(s: str, open_idx: int) -> int:
    depth = 0
    for k in range(open_idx, len(s)):
        if s[k] == "(":
            depth += 1
        elif s[k] == ")":
            depth -= 1
            if depth == 0:
                return k
    return -1


QN = r"(?:[\w$]+\.)?([\w$]+)"
COL_STOP = re.compile(r"\b(not\s+null|null|default|primary\s+key|references|check|unique|constraint|generated|collate)\b")
CONSTRAINT_START = re.compile(r"^(?:constraint\s+[\w$]+\s+)?(primary\s+key|foreign\s+key|unique|check|exclude)\b")


def cols_of(s: str) -> list:
    return [c.strip() for c in s.split(",") if c.strip()]


def paren_cols(s: str, start: int):
    """Column list of the first (...) at or after START: (cols, index after it) or ([], start)."""
    k = s.find("(", start)
    if k < 0:
        return [], start
    e = match_paren(s, k)
    if e < 0:
        return [], start
    return cols_of(s[k + 1:e]), e + 1


def parse_column(item: str):
    """(name, type, not_null, pk, fk) of a column definition; fk = (ref_table, ref_cols) or None."""
    m = re.match(r"([\w$]+)\s*(.*)$", item)
    if not m:
        return None
    name, rest = m.group(1), m.group(2)
    # find the first constraint keyword at paren depth 0
    depth, cut = 0, len(rest)
    for k, ch in enumerate(rest):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and (k == 0 or not rest[k - 1].isalnum() and rest[k - 1] != "_"):
            if COL_STOP.match(rest, k):
                cut = k
                break
    typ = squash(rest[:cut])
    flags = rest[cut:]
    not_null = bool(re.search(r"\bnot\s+null\b", flags))
    pk = bool(re.search(r"\bprimary\s+key\b", flags))
    fk = None
    r = re.search(r"\breferences\s+" + QN + r"\s*(\()?", flags)
    if r:
        ref_cols = []
        if r.group(2):
            ref_cols, _ = paren_cols(flags, r.start(2))
        fk = (r.group(1), ref_cols)
    return name, typ, not_null, pk, fk


class Table:
    def __init__(self, name, kind, path, line):
        self.name = name
        self.kind = kind  # table | view
        self.cols = {}  # name -> dict(type, not_null)
        self.pk = []
        self.fks = []  # dict(cols, ref, refcols, name)
        self.uniques = 0
        self.rls = False
        self.policies = set()
        self.partitions = []
        self.evidence = [{"tier": "source", "path": path, "line": line, "note": "create"}]
        self.altered = {}  # migration path -> first line
        self.migs = {path: None}

    def touch(self, path, line):
        if path != self.evidence[0]["path"] and path not in self.altered:
            self.altered[path] = line
        self.migs.setdefault(path, None)


class Model:
    def __init__(self):
        self.tables = {}
        self.child_of = {}  # partition child -> parent
        self.unparsed = []  # (path, line, reason)

    def resolve(self, name):
        name = self.child_of.get(name, name)
        return name if name in self.tables else None


def mig_number(path: str) -> str:
    m = MIG_FILE_RE.match(path.rsplit("/", 1)[-1])
    return m.group(1) if m else path


def add_column(t: Table, item: str, model: Model):
    c = parse_column(item)
    if not c:
        return False
    name, typ, nn, pk, fk = c
    t.cols[name] = {"type": typ, "not_null": nn or pk}
    if pk:
        t.pk = [name]
    if fk:
        t.fks.append({"cols": [name], "ref": fk[0], "refcols": fk[1], "name": None})
    return True


def add_table_constraint(t: Table, item: str):
    m = re.match(r"(?:constraint\s+([\w$]+)\s+)?(primary\s+key|foreign\s+key|unique|check|exclude)\b", item)
    if not m:
        return False
    cname, kind = m.group(1), re.sub(r"\s+", " ", m.group(2))
    if kind == "primary key":
        t.pk, _ = paren_cols(item, m.end())
        for c in t.pk:
            if c in t.cols:
                t.cols[c]["not_null"] = True
    elif kind == "foreign key":
        cols, end = paren_cols(item, m.end())
        r = re.search(r"\breferences\s+" + QN + r"\s*(\()?", item[end:])
        if r:
            refcols = paren_cols(item[end:], r.start(2))[0] if r.group(2) else []
            t.fks.append({"cols": cols, "ref": r.group(1), "refcols": refcols, "name": cname})
    elif kind == "unique":
        t.uniques += 1
    return True


def apply_create_table(model, path, line, s, m):
    name = m.group(1)
    rest = s[m.end():].strip()
    pm = re.match(r"partition\s+of\s+" + QN, rest)
    if pm:
        parent = pm.group(1)
        model.child_of[name] = parent
        if parent in model.tables:
            model.tables[parent].partitions.append(name)
            model.tables[parent].touch(path, line)
        return
    if not rest.startswith("("):
        model.unparsed.append((path, line, "create table without a column list (as select?): " + squash(s)[:60]))
        t = Table(name, "table", path, line)
        model.tables[name] = t
        return
    e = match_paren(rest, 0)
    if e < 0:
        model.unparsed.append((path, line, "unbalanced parentheses: " + squash(s)[:60]))
        return
    t = Table(name, "table", path, line)
    tail = rest[e + 1:]
    for item in split_top(rest[1:e]):
        lk = re.match(r"like\s+" + QN, item)
        if lk:
            src = model.tables.get(lk.group(1))
            if src:
                for cn, cv in src.cols.items():
                    t.cols[cn] = dict(cv)
            continue
        if CONSTRAINT_START.match(item):
            add_table_constraint(t, item)
            continue
        if not add_column(t, item, model):
            model.unparsed.append((path, line, "unreadable column definition: " + item[:50]))
    model.tables[name] = t
    if re.match(r"\s*partition\s+by\b", tail):
        pass  # partitioned parent: children attach via partition of


def rename_col(t: Table, a: str, b: str):
    if a not in t.cols:
        return
    t.cols = {(b if k == a else k): v for k, v in t.cols.items()}
    t.pk = [b if c == a else c for c in t.pk]
    for fk in t.fks:
        fk["cols"] = [b if c == a else c for c in fk["cols"]]


def drop_table(model, name):
    model.tables.pop(name, None)
    for t in model.tables.values():
        t.fks = [fk for fk in t.fks if fk["ref"] != name]
    for k in [k for k, v in model.child_of.items() if v == name or k == name]:
        model.child_of.pop(k)


def apply_alter(model, path, line, s, m):
    name = m.group(2)
    t = model.tables.get(name)
    if t is None:
        if name in model.child_of:
            return
        model.unparsed.append((path, line, "alter of unknown table %s" % name))
        return
    t.touch(path, line)
    rest = s[m.end():].strip()
    for a in split_top(rest):
        a = squash(a)
        if re.match(r"(enable|disable)\s+row\s+level\s+security\b", a):
            t.rls = a.startswith("enable")
        elif re.match(r"(force|no\s+force)\s+row\s+level\s+security\b", a):
            pass
        elif CONSTRAINT_ADD.match(a):
            add_table_constraint(t, re.sub(r"^add\s+", "", a))
        elif re.match(r"add\s+", a):
            item = re.sub(r"^add\s+(?:column\s+)?(?:if\s+not\s+exists\s+)?", "", a)
            if not add_column(t, item, model):
                model.unparsed.append((path, line, "unreadable add column: " + a[:50]))
        elif re.match(r"drop\s+column\s", a):
            cm = re.match(r"drop\s+column\s+(?:if\s+exists\s+)?([\w$]+)", a)
            if cm:
                c = cm.group(1)
                t.cols.pop(c, None)
                t.pk = [x for x in t.pk if x != c]
                t.fks = [fk for fk in t.fks if c not in fk["cols"]]
        elif re.match(r"drop\s+constraint\s", a):
            cm = re.match(r"drop\s+constraint\s+(?:if\s+exists\s+)?([\w$]+)", a)
            if cm:
                t.fks = [fk for fk in t.fks if fk["name"] != cm.group(1)]
        elif re.match(r"rename\s+to\s", a):
            new = re.match(r"rename\s+to\s+" + QN, a).group(1)
            model.tables.pop(name)
            t.name = new
            model.tables[new] = t
            for o in model.tables.values():
                for fk in o.fks:
                    if fk["ref"] == name:
                        fk["ref"] = new
            for k, v in list(model.child_of.items()):
                if v == name:
                    model.child_of[k] = new
            name = new
        elif re.match(r"rename\s+constraint\s", a):
            cm = re.match(r"rename\s+constraint\s+([\w$]+)\s+to\s+([\w$]+)", a)
            if cm:
                for fk in t.fks:
                    if fk["name"] == cm.group(1):
                        fk["name"] = cm.group(2)
        elif re.match(r"rename\s+(?:column\s+)?[\w$]+\s+to\s+[\w$]+", a):
            cm = re.match(r"rename\s+(?:column\s+)?([\w$]+)\s+to\s+([\w$]+)", a)
            rename_col(t, cm.group(1), cm.group(2))
        elif re.match(r"alter\s+(?:column\s+)?[\w$]+\s", a):
            cm = re.match(r"alter\s+(?:column\s+)?([\w$]+)\s+(.*)$", a)
            c, act = cm.group(1), cm.group(2)
            ty = re.match(r"(?:set\s+data\s+)?type\s+(.*?)(?:\s+(?:using|collate)\s.*)?$", act)
            if ty and c in t.cols:
                t.cols[c]["type"] = squash(ty.group(1))
            elif re.match(r"set\s+not\s+null", act) and c in t.cols:
                t.cols[c]["not_null"] = True
            elif re.match(r"drop\s+not\s+null", act) and c in t.cols:
                t.cols[c]["not_null"] = False
        elif re.match(r"attach\s+partition\s", a):
            cm = re.match(r"attach\s+partition\s+" + QN, a)
            model.child_of[cm.group(1)] = name
            t.partitions.append(cm.group(1))
        elif IGNORED_ALTER.match(a):
            pass
        else:
            model.unparsed.append((path, line, "unknown alter action on %s: %s" % (name, a[:50])))


CONSTRAINT_ADD = re.compile(r"add\s+(?:constraint\s+[\w$]+\s+)?(?:primary\s+key|foreign\s+key|unique|check|exclude)\b")
IGNORED_ALTER = re.compile(
    r"(validate\s+constraint|set\s|reset\s|owner\s+to|cluster\s|replica\s+identity|detach\s+partition|no\s+inherit|inherit\s|"
    r"(enable|disable)\s+(always\s+|replica\s+)?(trigger|rule)|alter\s+constraint|set\s+schema|drop\s+(if\s+exists\s+)?[\w$]+$)")

TABLE_START = re.compile(r"^create\s+(?:(?:global|local)\s+)?(?:unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?" + QN)
TEMP_TABLE = re.compile(r"^create\s+(?:global\s+|local\s+)?(?:temp|temporary)\s+table\b")
VIEW_START = re.compile(r"^create\s+(?:or\s+replace\s+)?(?:recursive\s+)?(materialized\s+)?view\s+(?:if\s+not\s+exists\s+)?" + QN)
ALTER_START = re.compile(r"^alter\s+(table|view|materialized\s+view|foreign\s+table)\s+(?:if\s+exists\s+)?(?:only\s+)?" + QN)
DROP_START = re.compile(r"^drop\s+(table|view|materialized\s+view)\s+(?:if\s+exists\s+)?(.*?)(?:\s+(?:cascade|restrict))?$")
POLICY_CREATE = re.compile(r"^create\s+policy\s+([\w$]+)\s+on\s+" + QN)
POLICY_DROP = re.compile(r"^drop\s+policy\s+(?:if\s+exists\s+)?([\w$]+)\s+on\s+" + QN)
MENTIONS = re.compile(r"^(?:create|alter)\b[^(]*\btable\b")
DO_TABLE = re.compile(r"\b(?:create|alter)\s+(?:\w+\s+)*?table\b")


def replay(model: Model, repo: Path, mig_dirs: list):
    for d in mig_dirs:
        base = repo / d
        files = sorted((f for f in os.listdir(base) if f.endswith(".sql")),
                       key=lambda f: ((int(MIG_FILE_RE.match(f).group(1)) if MIG_FILE_RE.match(f) else 10 ** 9), f))
        for f in files:
            rel = (Path(d) / f).as_posix()
            text = (base / f).read_text(encoding="utf-8", errors="replace")
            for line, s, bodies in split_statements(text):
                s = squash(s)
                if TEMP_TABLE.match(s):
                    continue
                m = TABLE_START.match(s)
                if m:
                    apply_create_table(model, rel, line, s, m)
                    continue
                m = VIEW_START.match(s)
                if m and not re.match(r"^create\s+(?:or\s+replace\s+)?(?:temp|temporary)\s", s):
                    t = model.tables.get(m.group(2))
                    if t:
                        t.touch(rel, line)
                    else:
                        t = Table(m.group(2), "view", rel, line)
                        model.tables[m.group(2)] = t
                    continue
                m = ALTER_START.match(s)
                if m:
                    apply_alter(model, rel, line, s, m)
                    continue
                m = DROP_START.match(s)
                if m:
                    for nm in split_top(m.group(2)):
                        drop_table(model, re.sub(r"^[\w$]+\.", "", nm.strip()))
                    continue
                m = POLICY_CREATE.match(s)
                if m:
                    t = model.tables.get(m.group(2))
                    if t:
                        t.policies.add(m.group(1))
                        t.touch(rel, line)
                    continue
                m = POLICY_DROP.match(s)
                if m:
                    t = model.tables.get(m.group(2))
                    if t:
                        t.policies.discard(m.group(1))
                        t.touch(rel, line)
                    continue
                if MENTIONS.match(s):
                    model.unparsed.append((rel, line, "unreadable: " + s[:60]))
                elif s.startswith("do ") and any(DO_TABLE.search(b.lower()) for b in bodies):
                    model.unparsed.append((rel, line, "create/alter table inside a DO block"))


# ------------------------------------------------------------------ Rust source

def scan_rust(src: str):
    """(literals [(start_idx, text)], masked source with comments and literals blanked)."""
    out = list(src)
    lits = []
    n, i = len(src), 0

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    def unescape(body):
        body = re.sub(r"\\\r?\n\s*", "", body)
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "r": ""}.get(m.group(1), m.group(1)), body, flags=re.S)

    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif src.startswith("/*", i):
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
            blank(i, j)
            i = j
        elif c == "r" and re.match(r'r#*"', src[i:i + 40]) and (
                i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_") or
                (src[i - 1] == "b" and (i < 2 or not (src[i - 2].isalnum() or src[i - 2] == "_")))):
            m = re.match(r'r(#*)"', src[i:])
            close = '"' + m.group(1)
            j = src.find(close, i + m.end())
            j = n if j < 0 else j
            lits.append((i, src[i + m.end():j]))
            blank(i, min(j + len(close), n))
            i = j + len(close)
        elif c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            lits.append((i, unescape(src[i + 1:j])))
            blank(i, min(j + 1, n))
            i = j + 1
        elif c == "'":
            m = re.match(r"'(?:\\.[^']*|[^\\'])'", src[i:i + 12])
            if m:
                blank(i, i + m.end())
                i += m.end()
            else:
                i += 1
        else:
            i += 1
    return lits, "".join(out)


def match_brace(masked, k):
    depth = 0
    for p in range(k, len(masked)):
        ch = masked[p]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return p
    return -1


def fn_spans(masked: str) -> list:
    spans = []
    for m in re.finditer(r"\bfn\s+(\w+)", masked):
        k, depth = m.end(), 0
        while k < len(masked):
            ch = masked[k]
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            elif ch == ";" and depth == 0:
                break
            elif ch == "{" and depth == 0:
                e = match_brace(masked, k)
                if e >= 0:
                    spans.append((k, e, m.group(1)))
                break
            k += 1
    return spans


def crate_info(repo: Path, rel: str, cache: dict):
    """(crate name, src dir relative to repo or None) of the nearest Cargo.toml with a [package] name."""
    d = Path(rel).parent
    while True:
        key = d.as_posix()
        if key in cache:
            return cache[key]
        cargo = repo / d / "Cargo.toml"
        found = None
        if cargo.is_file():
            txt = cargo.read_text(encoding="utf-8", errors="replace")
            sec = re.search(r"^\[package\][^\[]*", txt, re.M)
            nm = sec and re.search(r'^\s*name\s*=\s*"([^"]+)"', sec.group(0), re.M)
            if nm:
                found = (nm.group(1), (d / "src").as_posix() if d.as_posix() != "." else "src")
        if found:
            cache[key] = found
            return found
        if d.as_posix() in (".", ""):
            cache[key] = None
            return None
        d = d.parent


def module_of(rel: str, src_dir: str) -> str:
    p = rel
    if src_dir and rel.startswith(src_dir + "/"):
        p = rel[len(src_dir) + 1:]
    parts = p[:-3].split("/") if p.endswith(".rs") else p.split("/")
    if parts[-1] in ("lib", "main", "mod") and len(parts) >= 1:
        parts = parts[:-1]
    if parts[:1] == ["bin"] and len(parts) == 2 or (parts[:1] == ["bin"] and len(parts) > 2 and rel.endswith("/main.rs")):
        parts = parts[:2]
    return "::".join(parts)


WRITE_RE = re.compile(r"\b(insert into|update|delete from|merge into|truncate(?: table)?)\s+(?:only\s+)?(?:if exists\s+)?"
                      r"((?:[a-z_][a-z0-9_$]*\.)?[a-z_][a-z0-9_$]*)")
READ_RE = re.compile(r"\b(from|join|using)\s+(?:only\s+)?(?:lateral\s+)?((?:[a-z_][a-z0-9_$]*\.)?[a-z_][a-z0-9_$]*)")
FROM_LIST = re.compile(r"\s*(?:(?:as\s+)?[a-z_][a-z0-9_]*\s*)?,\s*((?:[a-z_][a-z0-9_$]*\.)?[a-z_][a-z0-9_$]*)")
ALIAS_STOP = {"where", "join", "left", "right", "inner", "outer", "cross", "full", "on", "group", "order", "limit",
              "union", "using", "returning", "set", "for", "natural", "window", "having", "except", "intersect", "values"}
STMT_WORDS = re.compile(r"\b(insert\s+into|update|delete\s+from|merge\s+into|truncate|select|with)\b")
SQL_SHAPE = re.compile(r"select\b.*\bfrom\b|insert\s+into\b|update\s+[\w.\"]+\s+set\b|delete\s+from\b|merge\s+into\b|with\s+[\w\"]+\s+as\s*\(", re.S)
CTE_RE = re.compile(r"(?:\bwith\s+(?:recursive\s+)?|,\s*)([a-z_][a-z0-9_]*)\s*(?:\([^()]*\)\s*)?as\s*(?:not\s+)?(?:materialized\s*)?\(")
BAD_UPDATE_PREFIX = re.compile(r"\b(for|do|on|before|after|of)\s+$")
BAD_FROM_PREFIX = re.compile(r"(delete\s+|distinct\s+|extract\s*\(\s*\w+\s+|substring\s*\([^()]*|trim\s*\([^()]*|overlay\s*\([^()]*)$")


def literal_hits(text: str, known) -> tuple:
    """(writes set, reads set, shaped flag) of one literal; KNOWN maps a name to its table or None."""
    t = squash(text.lower().replace('"', ""))
    if not STMT_WORDS.search(t):
        return set(), set(), False
    ctes = set(CTE_RE.findall(t))
    writes, reads = set(), set()
    for m in WRITE_RE.finditer(t):
        if m.group(1) == "update" and BAD_UPDATE_PREFIX.search(t[:m.start()]):
            continue
        nm = m.group(2).rsplit(".", 1)[-1]
        if nm not in ctes and known(nm):
            writes.add(known(nm))
    for m in READ_RE.finditer(t):
        if m.group(1) == "from" and BAD_FROM_PREFIX.search(t[:m.start()]):
            continue
        names = [m.group(2)]
        if m.group(1) == "from":
            pos = m.end()
            while True:
                f = FROM_LIST.match(t, pos)
                if not f:
                    break
                names.append(f.group(1))
                pos = f.end()
        for nm in names:
            nm = nm.rsplit(".", 1)[-1]
            if nm not in ctes and nm not in ALIAS_STOP and known(nm):
                reads.add(known(nm))
    return writes, reads, bool(SQL_SHAPE.search(t))


class Access:
    __slots__ = ("table", "crate", "module", "kind", "path", "line", "fn")

    def __init__(self, table, crate, module, kind, path, line, fn):
        self.table, self.crate, self.module, self.kind = table, crate, module, kind
        self.path, self.line, self.fn = path, line, fn

    @property
    def label(self):
        return self.crate + ("::" + self.module if self.module else "")


def scan_access(repo: Path, files: list, model: Model):
    accesses, unmatched = [], 0
    cache = {}
    known = model.resolve
    for rel in files:
        if not rel.endswith(".rs") or any(p in TEST_DIRS for p in rel.split("/")[:-1]):
            continue
        try:
            src = (repo / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"^[ \t]*#\[cfg\(test\)\]", src, re.M)
        if m:
            src = src[:m.start()]
        if not re.search(r"(?i)select|insert|update|delete|merge|with", src):
            continue
        lits, masked = scan_rust(src)
        info = crate_info(repo, rel, cache)
        crate, src_dir = info if info else (rel.split("/")[0], "")
        module = module_of(rel, src_dir)
        starts = None
        spans = None
        for idx, text in lits:
            w, r, shaped = literal_hits(text, known)
            if not w and not r:
                if shaped:
                    unmatched += 1
                continue
            if starts is None:
                starts = [k for k, ch in enumerate(src) if ch == "\n"]
                spans = fn_spans(masked)
            line = bisect.bisect_left(starts, idx) + 1
            fn = ""
            for a, b, name in spans:
                if a <= idx <= b:
                    fn = name  # spans are in source order: the last containing one is the innermost
            for tb in sorted(w):
                accesses.append(Access(tb, crate, module, "writes", rel, line, fn))
            for tb in sorted(r):
                accesses.append(Access(tb, crate, module, "reads", rel, line, fn))
    return accesses, unmatched


# ------------------------------------------------------------------ derivation

def derive(repo: Path, mig_dirs: list = None, name: str = None) -> dict:
    files = candidate_files(repo)
    dirs = list(mig_dirs) if mig_dirs else migration_dirs(files)
    for d in dirs:
        if not (repo / d).is_dir():
            raise FileNotFoundError("migrations directory not found: " + d)
    model = Model()
    replay(model, repo, dirs)
    # tables that a later migration touched keep order; children never become tables
    accesses, unmatched = scan_access(repo, files, model)
    return {"repo": repo, "name": name, "model": model, "accesses": accesses, "unmatched": unmatched, "dirs": dirs}


def trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


def safe_id(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", s)


def owners_of(d: dict) -> dict:
    """table -> {writers: {(crate, module): n}, readers: {...}} with module labels."""
    res = {t: {"writes": {}, "reads": {}} for t in d["model"].tables}
    for a in d["accesses"]:
        k = (a.crate, a.module)
        res[a.table][a.kind][k] = res[a.table][a.kind].get(k, 0) + 1
    return res


def label_of(k):
    return k[0] + ("::" + k[1] if k[1] else "")


def owner_of(own) -> tuple:
    w = own["writes"]
    if not w:
        return None
    return sorted(w.items(), key=lambda kv: (-kv[1], label_of(kv[0])))[0][0]


def member_strings(t: Table) -> list:
    fkcols = {c for fk in t.fks for c in fk["cols"]}
    out = []
    for name, c in t.cols.items():
        s = name + (" " + c["type"] if c["type"] else "")
        if name in t.pk:
            s += " PK"
        if name in fkcols:
            s += " FK"
        if c["not_null"] and name not in t.pk:
            s += " NOT NULL"
        out.append(s)
    return out


def build_graph(d: dict) -> dict:
    model, repo = d["model"], d["repo"]
    view_name = resolve_name(repo, d.get("name"))
    own = owners_of(d)
    nodes, edges, groups = [], [], {}
    domain_of = {}
    for name in sorted(model.tables):
        o = owner_of(own[name])
        domain_of[name] = o[0] if o else "unowned"
    for name in sorted(model.tables):
        t = model.tables[name]
        dom = domain_of[name]
        gid = "domain:" + safe_id(dom)
        groups.setdefault(gid, {"id": gid, "label": trunc("%s data" % dom, 60), "status": "context",
                                "evidence": [{"tier": "inferred", "note": "tables most written by the %s crate" % dom}]})
        ev = list(t.evidence) + [{"tier": "source", "path": p, "line": ln, "note": "alter"}
                                 for p, ln in sorted(t.altered.items())]
        node = {"id": "table:" + safe_id(name), "label": trunc(name, 80), "kind": "table" if t.kind == "table" else "view",
                "status": "context", "group": gid, "evidence": ev, "members": member_strings(t)}
        flags = []
        if t.rls or t.policies:
            flags.append("rls" if t.rls else "policies without rls")
        if t.policies:
            flags.append("%d policies" % len(t.policies))
        if t.partitions:
            flags.append("%d partitions" % len(t.partitions))
        if flags:
            node["stereotype"] = ", ".join(flags)
        nodes.append(node)
        for fk in t.fks:
            if fk["ref"] not in model.tables:
                continue
            col = ",".join(fk["cols"])
            edges.append({"id": "edge:fk:table:%s:table:%s:%s" % (safe_id(name), safe_id(fk["ref"]), safe_id(col)),
                          "source": "table:" + safe_id(name), "target": "table:" + safe_id(fk["ref"]), "kind": "fk",
                          "label": trunc(col, 40), "status": "context", "evidence": list(t.evidence[:1])})
    # modules
    by_edge = {}
    for a in d["accesses"]:
        by_edge.setdefault((a.kind, a.crate, a.module, a.table), []).append(a)
    modules = {}
    for (kind, crate, mod, table), accs in sorted(by_edge.items()):
        mid = "module:" + safe_id(crate + ("::" + mod if mod else ""))
        accs.sort(key=lambda a: (a.path, a.line, a.fn))
        cg = "crate:" + safe_id(crate)
        groups.setdefault(cg, {"id": cg, "label": trunc(crate, 60), "status": "context",
                               "evidence": [{"tier": "inferred", "note": "modules of the %s crate" % crate}]})
        if mid not in modules:
            modules[mid] = {"id": mid, "label": trunc(accs[0].label, 80), "kind": "module", "status": "context", "group": cg,
                            "evidence": [{"tier": "source", "path": accs[0].path, "line": accs[0].line}]}
        edges.append({"id": "edge:%s:%s:table:%s" % (kind, mid, safe_id(table)), "source": mid,
                      "target": "table:" + safe_id(table), "kind": kind, "count": len(accs), "status": "context",
                      "label": "%s x%d" % (kind, len(accs)),
                      "evidence": [dict({"tier": "source", "path": a.path, "line": a.line}, **({"note": "fn " + a.fn} if a.fn else {}))
                                   for a in accs]})
    nodes.extend(modules[k] for k in sorted(modules))
    edges.sort(key=lambda e: e["id"])
    return {
        "schema_version": "1.2.0", "view": "data", "title": trunc("Data model of %s" % view_name, 100),
        "meta": {"repo": view_name, "generated_by": "extractor",
                 "tools": [{"name": "vr_data", "version": VERSION}],
                 "mermaid": {"type": "erDiagram", "header": "erDiagram"}},
        "groups": [groups[k] for k in sorted(groups)], "nodes": nodes, "edges": edges,
    }


def render_graph(g: dict) -> str:
    return json.dumps(g, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def mig_span(t: Table) -> str:
    nums = sorted({mig_number(p) for p in t.migs})
    return nums[0] if len(nums) == 1 else "%s..%s" % (nums[0], nums[-1])


def fmt_mods(m: dict) -> str:
    items = sorted(m.items(), key=lambda kv: (-kv[1], label_of(kv[0])))
    return ", ".join("%s ×%d" % (label_of(k), n) for k, n in items) or "-"


def render_ownership(d: dict) -> str:
    model = d["model"]
    own = owners_of(d)
    multi_crate, multi_mod, unused = [], [], []
    rows = []
    for name in sorted(model.tables):
        t, o = model.tables[name], own[name]
        crates = {k[0] for k in o["writes"]}
        if len(crates) > 1:
            multi_crate.append("%s (%s)" % (name, ", ".join(sorted(crates))))
        if len(o["writes"]) > 1:
            multi_mod.append("%s (%d modules)" % (name, len(o["writes"])))
        if not o["writes"] and not o["reads"]:
            unused.append(name)
        ow = owner_of(o)
        flags = []
        if t.kind == "view":
            flags.append("view")
        if t.rls:
            flags.append("rls")
        if t.policies:
            flags.append("policies=%d" % len(t.policies))
        if t.partitions:
            flags.append("partitions=%d" % len(t.partitions))
        rows.append("| %s | %s | %s | %s | %s | %s |" % (
            name, label_of(ow) if ow else "-", fmt_mods(o["writes"]), fmt_mods(o["reads"]), mig_span(t),
            ", ".join(flags) or "-"))
    L = ["<!-- generated by vr_data.py build; do not edit -->", "# Table ownership", "",
         "Derived from the migrations (tables) and from the SQL string literals of product Rust code (access). "
         "Owner candidate = the module with the most write statements; statements are counted once per literal.", ""]
    for title, items in (("Tables written from more than one crate", multi_crate),
                         ("Tables written by more than one module", multi_mod),
                         ("Tables no product code reads or writes", unused)):
        L.append("## %s (%d)" % (title, len(items)))
        L.append("")
        L.extend("- " + i for i in items) if items else L.append("- none")
        L.append("")
    L.append("## All tables (%d)" % len(rows))
    L.append("")
    L.append("| table | owner candidate | writer modules | reader modules | migrations | flags |")
    L.append("|---|---|---|---|---|---|")
    L.extend(rows)
    return "\n".join(L) + "\n"


def summary(d: dict) -> dict:
    model = d["model"]
    own = owners_of(d)
    tabs = [t for t in model.tables.values() if t.kind == "table"]
    return {
        "tables": len(tabs), "views": len(model.tables) - len(tabs),
        "columns": sum(len(t.cols) for t in tabs),
        "fks": sum(1 for t in model.tables.values() for fk in t.fks if fk["ref"] in model.tables),
        "write_statements": sum(1 for a in d["accesses"] if a.kind == "writes"),
        "read_statements": sum(1 for a in d["accesses"] if a.kind == "reads"),
        "tables_with_multiple_writer_crates": sum(1 for o in own.values() if len({k[0] for k in o["writes"]}) > 1),
        "unparsed": len(model.unparsed), "sql_literals_naming_no_known_table": d["unmatched"],
        "migration_dirs": d["dirs"],
    }


def print_summary(d: dict, as_json: bool):
    s = summary(d)
    if as_json:
        s["unparsed_list"] = ["%s:%d %s" % u for u in d["model"].unparsed]
        print(json.dumps(s, indent=2, sort_keys=True))
        return
    print("data model: %d tables, %d views, %d columns, %d foreign keys" % (s["tables"], s["views"], s["columns"], s["fks"]))
    print("access: %d write statements, %d read statements, %d tables written from more than one crate"
          % (s["write_statements"], s["read_statements"], s["tables_with_multiple_writer_crates"]))
    print("SQL-shaped literals naming no known table: %d" % s["sql_literals_naming_no_known_table"])
    print("UNPARSED statements: %d" % s["unparsed"])
    for p, ln, why in d["model"].unparsed:
        print("  UNPARSED %s:%d %s" % (p, ln, why))


# ------------------------------------------------------------------ commands

def outputs(d: dict, stem: str):
    return {stem + ".json": render_graph(build_graph(d)), "table-ownership.md": render_ownership(d)}


def cmd_build(args) -> int:
    repo = Path(args.repo).resolve()
    d = derive(repo, args.migrations, args.name)
    out = repo / args.out_dir
    texts = outputs(d, args.stem)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        (out / name).write_text(text, encoding="utf-8")
    print_summary(d, args.json)
    return 1 if args.strict and d["model"].unparsed else 0


def strip_commit(text: str) -> str:
    """Drop `meta.commit` from a committed view written before the stamp was removed."""
    try:
        g = json.loads(text)
        g.get("meta", {}).pop("commit", None)
        return json.dumps(g, indent=2, sort_keys=True, ensure_ascii=False)
    except (ValueError, AttributeError):
        return text


def first_difference(name: str, old: str, new: str) -> str:
    if name.endswith(".json"):
        try:
            a, b = json.loads(old), json.loads(new)
        except ValueError:
            return "committed file is not valid JSON"
        for key in ("nodes", "edges", "groups"):
            am = {e["id"]: e for e in a.get(key, [])}
            bm = {e["id"]: e for e in b.get(key, [])}
            for i in sorted(set(am) | set(bm)):
                if am.get(i) != bm.get(i):
                    return "%s %s %s" % (key[:-1], i, "missing in committed file" if i not in am else
                                         "no longer derived" if i not in bm else "differs")
        return "meta or title differs"
    ao, bo = old.splitlines(), new.splitlines()
    for x, y in zip(ao + [""] * len(bo), bo + [""] * len(ao)):
        if x != y:
            line = x or y
            cell = line.split("|")[1].strip() if line.startswith("|") else line
            return "table %s" % cell if line.startswith("|") else "line '%s'" % cell
    return "differs"


def refresh_hint(args) -> str:
    """The `run:` line of a failed check: --hint, else `vr_data.py build` with the arguments of the check."""
    if getattr(args, "hint", None):
        return args.hint
    parts = ["vr_data.py", "build", "--repo", args.repo]
    if args.name:
        parts += ["--name", args.name]
    for m in args.migrations or []:
        parts += ["--migrations", m]
    parts += ["--out-dir", args.out_dir, "--stem", args.stem]
    return " ".join(shlex.quote(p) for p in parts)


def cmd_check(args) -> int:
    repo = Path(args.repo).resolve()
    d = derive(repo, args.migrations, args.name)
    rc = 0
    for name, text in outputs(d, args.stem).items():
        p = repo / args.out_dir / name
        if not p.is_file():
            print("DRIFT %s: missing (first table: %s)" % (name, min(d["model"].tables, default="-")))
            rc = 1
            continue
        old = p.read_text(encoding="utf-8")
        if strip_commit(old) != strip_commit(text):
            print("DRIFT %s: first difference at %s" % (name, first_difference(name, old, text)))
            rc = 1
    if args.strict and d["model"].unparsed:
        print("UNPARSED: %d statements" % len(d["model"].unparsed))
        rc = 1
    if rc == 0:
        print("data model up to date (%d tables)" % len(d["model"].tables))
    else:
        print("run: " + refresh_hint(args))
    return rc


def cmd_owners(args) -> int:
    repo = Path(args.repo).resolve()
    allow = {}
    if args.allow:
        try:
            data = json.loads(Path(args.allow).read_text(encoding="utf-8"))
            assert isinstance(data, list)
        except (OSError, ValueError, AssertionError) as e:
            print("cannot read allow file: %s" % e, file=sys.stderr)
            return 2
        for e in data:
            if not isinstance(e, dict) or not e.get("table") or not str(e.get("why", "")).strip():
                print("allow entry without table or why: %s" % json.dumps(e), file=sys.stderr)
                return 2
            allow[e["table"]] = e["why"]
    d = derive(repo, args.migrations)
    own = owners_of(d)
    viol = {}
    for name in sorted(own):
        crates = sorted({k[0] for k in own[name]["writes"]})
        mods = sorted(label_of(k) for k in own[name]["writes"])
        if len(crates) > args.max_crates or len(mods) > args.max_modules:
            viol[name] = (crates, mods)
    rc = 0
    for name, (crates, mods) in viol.items():
        if name in allow:
            continue
        print("VIOLATION %s: written from %d crates (max %d), %d modules (max %d): %s"
              % (name, len(crates), args.max_crates, len(mods), args.max_modules, ", ".join(mods)))
        rc = 1
    for name in sorted(allow):
        if name not in viol:
            print("STALE allow entry %s: no longer violates (%s)" % (name, allow[name]))
            rc = 1
    if rc == 0:
        print("owners ok: %d tables, %d allowed" % (len(own), len(viol)))
    return rc


# ------------------------------------------------------------------ self test

def selftest() -> int:
    results = []

    def check(name, cond):
        results.append(bool(cond))
        print("%s %s" % ("ok  " if cond else "FAIL", name))

    tmp = Path(tempfile.mkdtemp(prefix="vr_data_"))
    try:
        def w(rel, text):
            p = tmp / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")

        mig = "crates/a/migrations/"
        w(mig + "0001_init.sql", """-- comment create table ghost (x int);
/* block /* nested */ create table ghost2 (x int); */
create table nodes (
    node_id text primary key,
    name    text not null,
    note    text default 'a;b -- not a comment'
);
create table if not exists public.tracks (
    track_id text primary key,
    node_id  text not null references nodes(node_id),
    status   numeric(10, 2) not null check (status in (1, 2)),
    created  timestamptz default now(),
    unique (track_id, node_id)
);
create table pair (
    a text, b text,
    primary key (a, b),
    constraint pair_fk foreign key (a) references nodes (node_id)
);
create function f() returns void as $body$
begin
  create table in_function (x int);  -- never a table
end $body$ language plpgsql;
create table log_t (id bigint, at date) partition by range (at);
create table log_t_default partition of log_t default;
create view v_nodes as select * from nodes;
create temp table scratch (x int);
create index i on nodes (name);
""")
        w(mig + "0002_alter.sql", """ALTER TABLE tracks ADD COLUMN IF NOT EXISTS claimed_by text,
    ADD COLUMN extra int not null;
alter table tracks drop column created;
alter table tracks rename column extra to extra2;
alter table nodes alter column name type varchar(20);
alter table nodes alter column note set not null;
alter table nodes alter column note drop not null;
alter table tracks add constraint tracks_fk2 foreign key (claimed_by) references nodes (node_id);
alter table only nodes enable row level security;
create policy p1 on nodes using (true);
create policy p2 on nodes using (true);
alter table pair rename to pairs;
create table doomed (x int);
drop table if exists doomed;
alter table log_t add column z int;
""")
        w(mig + "0003_bad.sql", """create table snap as select * from nodes;
alter table nowhere add column x int;
alter table nodes frobnicate;
do $$ begin execute 'x'; create table dyn (x int); end $$;
""")
        w("crates/a/Cargo.toml", '[package]\nname = "crate-a"\nversion = "0.1.0"\n')
        w("crates/b/Cargo.toml", '[package]\nname = "crate_b"\nversion = "0.1.0"\n')
        w("Cargo.toml", '[workspace]\nmembers = ["crates/*"]\n')
        w("crates/a/src/lib.rs", 'pub fn root() { sqlx::query("insert into nodes (node_id) values ($1) on conflict (node_id) do update set name = 1"); }\n')
        w("crates/a/src/store.rs", r'''
const Q: &str = r#"
    with moved as (delete from tracks where status = 1 returning *),
         other as (select * from moved)
    insert into pairs select a, b from other join nodes on true
"#;
pub fn go() {
    // select * from nodes -- comment ignored
    let _ = "select 1 from tracks t, nodes n where n.node_id = t.node_id for update";
    let _ = "update tracks set claimed_by = \
             $1 from nodes where tracks.node_id = nodes.node_id";
    let _ = "insert into log_t_default values (1)";
    let _ = "select * from ghost_unknown where with";
    let _ = "no sql here, update me";
    let _ = "truncate table pairs";
    let _ = "select extract(epoch from nodes) from tracks";
    let _ = "select x from {table}";
}
fn other() { let _ = "select * from nodes"; }
#[cfg(test)]
mod tests { fn t() { let _ = "delete from tracks"; } }
''')
        w("crates/a/src/sub/mod.rs", 'fn m() { let _ = "select * from v_nodes"; }\n')
        w("crates/a/src/bin/tool.rs", 'fn main() { let _ = "delete from nodes"; }\n')
        w("crates/a/tests/it.rs", 'fn t() { let _ = "delete from nodes"; }\n')
        w("crates/b/src/main.rs", 'fn main() { let _ = "insert into nodes (node_id) values (1)"; let _ = "select * from nodes"; }\n')
        subprocess.run(["git", "init", "-q", str(tmp)], capture_output=True)
        subprocess.run(["git", "-C", str(tmp), "remote", "add", "origin", "https://example.com/org/fixture-repo.git"], capture_output=True)
        d = derive(tmp)
        M = d["model"]
        T = M.tables
        check("migration dir discovered", d["dirs"] == ["crates/a/migrations"])
        check("tables found, comments/functions/temp skipped", sorted(T) == ["log_t", "nodes", "pairs", "snap", "tracks", "v_nodes"])
        check("quoted ';' and '--' inside strings kept in one statement", "note" in T["nodes"].cols)
        check("column order after add/drop/rename", list(T["tracks"].cols) == ["track_id", "node_id", "status", "claimed_by", "extra2"])
        check("schema qualifier dropped, type with parens", T["tracks"].cols["status"]["type"] == "numeric(10, 2)")
        check("alter type and not null toggling", T["nodes"].cols["name"]["type"] == "varchar(20)"
              and T["nodes"].cols["note"]["not_null"] is False)
        mem = member_strings(T["tracks"])
        check("members markers", mem[0] == "track_id text PK" and mem[1] == "node_id text FK NOT NULL"
              and mem[3] == "claimed_by text FK")
        check("composite pk and table-level fk", T["pairs"].pk == ["a", "b"] and T["pairs"].fks[0]["ref"] == "nodes")
        check("rename table updates fks", all(fk["ref"] in T for t in T.values() for fk in t.fks))
        check("added constraint fk", any(fk["cols"] == ["claimed_by"] for fk in T["tracks"].fks))
        check("partition child recorded on parent", T["log_t"].partitions == ["log_t_default"] and "log_t_default" not in T)
        check("view kind without columns", T["v_nodes"].kind == "view" and not T["v_nodes"].cols)
        check("rls and policies", T["nodes"].rls and T["nodes"].policies == {"p1", "p2"})
        g = build_graph(d)
        nn = {n["id"]: n for n in g["nodes"]}
        check("stereotype carries rls and policies", nn["table:nodes"]["stereotype"] == "rls, 2 policies")
        check("evidence: create plus one per altering migration",
              [e["note"] for e in nn["table:nodes"]["evidence"]] == ["create", "alter", "alter"])
        un = [(p.rsplit("/", 1)[1], ln) for p, ln, _ in M.unparsed]
        check("UNPARSED: CTAS, unknown table, unknown action, DO block", un == [("0003_bad.sql", 1), ("0003_bad.sql", 2),
              ("0003_bad.sql", 3), ("0003_bad.sql", 4)])
        acc = {}
        for a in d["accesses"]:
            acc.setdefault((a.table, a.kind), []).append(a)
        c = lambda t, k: sorted((a.label, a.fn) for a in acc.get((t, k), []))
        check("writes: lib insert-on-conflict counted once", [x for x in c("nodes", "writes") if x[0].startswith("crate-a")] ==
              [("crate-a", "root"), ("crate-a::bin::tool", "main")])
        check("raw literal: cte not a table, delete/insert are writes", ("crate-a::store", "") in c("tracks", "writes")
              and ("crate-a::store", "") in c("pairs", "writes"))
        check("reads: join, from-list, update..from, for update", len(acc[("nodes", "reads")]) >= 4
              and any(a.fn == "go" for a in acc[("tracks", "reads")]))
        check("update ... from is write of tracks and read of nodes", sum(1 for a in acc[("tracks", "writes")] if a.fn == "go") == 1)
        check("backslash continuation joined", True)
        check("truncate is a write", any(a.fn == "go" for a in acc[("pairs", "writes")]))
        check("partition child counted for parent", ("log_t", "writes") in acc)
        check("view read through module path mod.rs", ("crate-a::sub", "m") in c("v_nodes", "reads"))
        check("bin module path", ("crate-a::bin::tool", "main") in c("nodes", "writes"))
        check("crate name from Cargo.toml, main.rs is root", ("crate_b", "main") in c("nodes", "writes"))
        check("tests dir and cfg(test) excluded", ("tracks", "writes") in acc and len(acc[("tracks", "writes")]) == 2
              and all("tests" not in a.path for a in d["accesses"]))
        check("extract(from) and {placeholder} are not reads", len(acc[("nodes", "reads")]) == 5)
        check("SQL-shaped literal naming no known table counted", d["unmatched"] == 2)
        own = owners_of(d)
        check("owner candidate ties resolved alphabetically", label_of(owner_of(own["nodes"])) == "crate-a")
        md = render_ownership(d)
        check("ownership md has no timestamp and lists multi-crate writers", "nodes (crate-a, crate_b)" in md
              and not re.search(r"\d{4}-\d\d-\d\d", md))
        check("built view has no meta.commit", "commit" not in build_graph(d)["meta"])
        check("deterministic", render_graph(build_graph(d)) == render_graph(build_graph(derive(tmp))))
        ids = [x["id"] for x in g["nodes"] + g["edges"] + g["groups"]]
        check("ids unique and match the id pattern", len(ids) == len(set(ids)) and all(re.match(r"^[A-Za-z0-9_.:-]+$", i) for i in ids))
        check("table in domain group of its top writer", nn["table:pairs"]["group"] == "domain:crate-a")
        check("view data and erDiagram", g["view"] == "data" and g["meta"]["mermaid"]["type"] == "erDiagram")
        # commands
        ns = argparse.Namespace(repo=str(tmp), migrations=None, out_dir="docs/architecture", stem="data-model", strict=False, json=False, name=None)
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rb = cmd_build(ns)
            rc0 = cmd_check(ns)
        check("build then check passes", rb == 0 and rc0 == 0)
        # name: --name, else the origin remote basename; never the folder name or HEAD
        g0 = json.loads((tmp / "docs/architecture/data-model.json").read_text(encoding="utf-8"))
        check("no --name: title and meta.repo carry the origin remote basename",
              g0["meta"]["repo"] == "fixture-repo" and g0["title"] == "Data model of fixture-repo")
        other = tmp.parent / (tmp.name + "-other-folder")
        quiet = io.StringIO()
        try:
            with contextlib.redirect_stdout(quiet):
                rn = main(["build", "--repo", str(tmp), "--name", "stable-name", "--out-dir", "docs/named"])
            gn = json.loads((tmp / "docs/named/data-model.json").read_text(encoding="utf-8"))
            check("--name sets title and meta.repo", rn == 0 and gn["meta"]["repo"] == "stable-name"
                  and gn["title"] == "Data model of stable-name")
            shutil.copytree(tmp, other)
            with contextlib.redirect_stdout(quiet):
                rsame = main(["check", "--repo", str(other), "--name", "stable-name", "--out-dir", "docs/named"])
                rnone = main(["check", "--repo", str(other)])
                rbuild = main(["build", "--repo", str(other), "--out-dir", "docs/copy"])
            check("renamed tree copy: check passes with and without --name", rsame == 0 and rnone == 0)
            check("renamed tree copy builds byte-identical files without flags",
                  all((other / "docs/copy" / f).read_bytes() == (tmp / "docs/architecture" / f).read_bytes()
                      for f in ("data-model.json", "table-ownership.md")) and rbuild == 0)
            # no origin and no --name: refuse (exit 2), never fall back to the folder name
            subprocess.run(["git", "-C", str(other), "remote", "remove", "origin"], capture_output=True)
            errb = io.StringIO()
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(errb):
                rref = main(["build", "--repo", str(other), "--out-dir", "docs/refused"])
            check("no origin and no --name: refuses with exit 2 and names --name",
                  rref == 2 and "--name" in errb.getvalue() and not (other / "docs/refused").exists())
        finally:
            shutil.rmtree(other, ignore_errors=True)
        ns.strict = True
        with contextlib.redirect_stdout(buf):
            rs = cmd_build(ns)
        check("--strict exits 1 on UNPARSED", rs == 1)
        ns.strict = False
        p = tmp / "docs/architecture/table-ownership.md"
        p.write_text(p.read_text().replace("| tracks |", "| trackz |"), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc1 = cmd_check(ns)
        check("check names the drifting table", rc1 == 1 and "table trackz" in buf.getvalue())
        check("check names the refresh command with the same arguments",
              "run: vr_data.py build --repo %s --out-dir docs/architecture --stem data-model" % tmp in buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["check", "--repo", str(tmp), "--hint", "make views"])
        check("--hint replaces the default run line", "run: make views" in buf.getvalue() and "vr_data.py build" not in buf.getvalue())
        jp = tmp / "docs/architecture/data-model.json"
        jp.write_text(jp.read_text().replace('"table:v_nodes"', '"table:v_nodez"', 1), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_check(ns)
        check("check names a differing json element", "table:v" in buf.getvalue())
        # owners
        allow = tmp / "allow.json"
        oa = argparse.Namespace(repo=str(tmp), migrations=None, max_crates=1, max_modules=5, allow=None)
        with contextlib.redirect_stdout(io.StringIO()):
            r_viol = cmd_owners(oa)
        check("owners: two writer crates violate", r_viol == 1)
        allow.write_text('[{"table": "nodes", "why": "shared"}]')
        oa.allow = str(allow)
        with contextlib.redirect_stdout(io.StringIO()):
            r_ok = cmd_owners(oa)
        check("owners: allow entry passes", r_ok == 0)
        allow.write_text('[{"table": "nodes", "why": "shared"}, {"table": "pairs", "why": "old"}]')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            r_stale = cmd_owners(oa)
        check("owners: stale allow entry exits 1", r_stale == 1 and "STALE" in buf.getvalue())
        allow.write_text('[{"table": "nodes"}]')
        with contextlib.redirect_stderr(io.StringIO()):
            r_why = cmd_owners(oa)
        check("owners: entry without why exits 2", r_why == 2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    bad = results.count(False)
    print("%d checks, %d failed" % (len(results), bad))
    return 0 if bad == 0 else 1


# ------------------------------------------------------------------ cli

def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--selftest" in argv:
        return selftest()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "check", "owners"):
        p = sub.add_parser(name)
        p.add_argument("--repo", default=".")
        if name != "owners":
            p.add_argument("--name", default=None, help="NAME is the repository name in the title and meta.repo (default: the basename of the `origin` remote URL; the checkout folder name is never used, and with no remote the tool refuses); give `check` the same NAME as `build`")
        p.add_argument("--migrations", action="append")
        if name != "owners":
            p.add_argument("--out-dir", default="docs/architecture")
            p.add_argument("--stem", default="data-model")
            p.add_argument("--strict", action="store_true")
            p.add_argument("--hint", default=None, help="the refresh command `check` prints on drift as `run: HINT` (default: this tool's `build` with the same arguments)")
            p.add_argument("--json", action="store_true")
        else:
            p.add_argument("--max-crates", type=int, required=True)
            p.add_argument("--max-modules", type=int, required=True)
            p.add_argument("--allow")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if not Path(args.repo).is_dir():
        print("repo not found: %s" % args.repo, file=sys.stderr)
        return 2
    try:
        return {"build": cmd_build, "check": cmd_check, "owners": cmd_owners}[args.cmd](args)
    except (OSError, FileNotFoundError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
