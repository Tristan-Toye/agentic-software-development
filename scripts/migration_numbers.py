#!/usr/bin/env python3
"""Find numbered migrations that collide after a merge, and renumber them when that is safe.

Two dossiers built at the same time each take the next free migration number.
Each branch is correct alone; the collision exists only after both are merged,
which is on the stub. Found by the full run it costs an hour; found here it
costs a second, and most of the time the repair is mechanical too.

    check    duplicate numbers, a new file whose number is not above the base's
             highest, and (with --gapless) a hole in the sequence.
    repair   give the new files new numbers. "New" is every migration file the
             base ref does not have. The new files keep their order (by number,
             then by the order their merges landed, first parent) and take the
             numbers after the base's highest: one after the other with
             --gapless, otherwise each keeps its number unless that is taken.
             No new file ever moves in front of another new file it came
             after, so the only order the repair decides is the order of the
             files that shared a number.

The repair REFUSES (exit 3, nothing changed) when two new files that share a
number also touch the same SQL object (a table, index, function, type, view,
trigger, policy, sequence: created, altered, dropped, written or granted on),
or when one of them is not a `.sql` file it can read. Their order is then a
design decision, not a number. It prints `REFUSED: <a> and <b> both touch
<objects>`; a person or the owning dossier's implementer orders them.

With `--apply` the repair runs `git mv`, rewrites the old file name (with and
without extension) in every tracked text file, and stages the result; it
never commits. Without `--apply` it prints the plan only. It also prints
`NUMBER-PIN: <path>:<line>` for a line outside the migration directory that
holds a moved number next to the word "migration": a test or a document may
pin that number, and only a reader can tell.

# Usage

    migration_numbers.py check  --root X --dir DIR [--base REF] [--pattern RE] [--gapless]
    migration_numbers.py repair --root X --dir DIR --base REF [--pattern RE] [--gapless] [--apply]
    migration_numbers.py --selftest

`--pattern` matches the file name; its group 1 is the number (default
`^(\\d+)_.+\\.sql$`). Prints the rows, then one line:

    MIGRATION-NUMBERS: ok — <n> files, highest <number>
    MIGRATION-NUMBERS: <d> duplicate, <s> stale, <g> gap(s)
    MIGRATION-NUMBERS: renumbered <n> file(s) | would renumber <n> file(s) | REFUSED — <n> pair(s)

Exit 0 clean or repaired, 1 findings (check) or a plan not applied, 2 usage or
git surprise, 3 refused.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

DEFAULT_PATTERN = r"^(\d+)_.+\.sql$"
SQL_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
OBJECT_RES = [
    re.compile(r"\b(?:create|alter|drop)\s+(?:or\s+replace\s+)?(?:unique\s+)?(?:materialized\s+)?"
               r"(?:table|index|function|procedure|view|type|trigger|policy|sequence|schema|domain)\s+"
               r"(?:concurrently\s+)?(?:if\s+(?:not\s+)?exists\s+)?(?:only\s+)?([\w.\"]+)"),
    re.compile(r"\b(?:insert\s+into|delete\s+from|truncate(?:\s+table)?|references|comment\s+on\s+\w+)\s+(?:only\s+)?([\w.\"]+)"),
    re.compile(r"\bupdate\s+(?:only\s+)?([\w.\"]+)\s+set\b"),
    re.compile(r"\bon\s+(?:table\s+)?([\w.\"]+)"),
]
NOT_OBJECTS = {"conflict", "delete", "update", "commit", "all", "schema", "table", "function", "sequence", "database",
               "public", "each", "true", "false", "null", "insert", "select", "truncate"}


class Surprise(Exception):
    pass


def git(root: str, *args: str, ok: tuple[int, ...] = (0,)) -> str:
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    p = subprocess.run(["/usr/bin/git", "-C", root, *args], capture_output=True, text=True, env=env, errors="replace")
    if p.returncode not in ok:
        raise Surprise("git %s failed: %s" % (" ".join(args[:2]), p.stderr.strip()[:200]))
    return p.stdout


def sql_objects(text: str) -> set[str]:
    low = SQL_COMMENT_RE.sub(" ", text).lower()
    out: set[str] = set()
    for rx in OBJECT_RES:
        for m in rx.finditer(low):
            name = m.group(1).replace('"', "").split(".")[-1].strip("(;,")
            if len(name) > 2 and name not in NOT_OBJECTS and not name.isdigit():
                out.add(name)
    return out


def numbered(names: list[str], pattern: re.Pattern) -> dict[str, tuple[int, int]]:
    """{file name: (number, digits)} for every name the pattern matches."""
    out = {}
    for n in names:
        m = pattern.match(n)
        if m:
            out[n] = (int(m.group(1)), len(m.group(1)))
    return out


def head_names(root: str, d: str) -> list[str]:
    return sorted({os.path.basename(p) for p in git(root, "ls-files", "--", d).splitlines()
                   if os.path.dirname(p) == d.rstrip("/") and os.path.exists(os.path.join(root, p))})


def base_names(root: str, d: str, base: str) -> list[str]:
    out = git(root, "ls-tree", "--name-only", base, d.rstrip("/") + "/", ok=(0, 128))
    return sorted(os.path.basename(p) for p in out.splitlines())


def landing_order(root: str, d: str, base: str) -> dict[str, int]:
    """{file name: index} by the first-parent commit that added it, oldest first."""
    out = git(root, "log", "--first-parent", "-m", "--diff-filter=A", "--name-only", "--format=@%H", "--reverse",
              "%s..HEAD" % base, "--", d)
    order: dict[str, int] = {}
    for row in out.splitlines():
        if row and not row.startswith("@"):
            order.setdefault(os.path.basename(row), len(order))
    return order


def findings(head: dict[str, tuple[int, int]], base: dict[str, tuple[int, int]] | None, gapless: bool) -> dict:
    by_number: dict[int, list[str]] = {}
    for name, (n, _) in head.items():
        by_number.setdefault(n, []).append(name)
    dup = {n: sorted(v) for n, v in by_number.items() if len(v) > 1}
    stale: list[str] = []
    if base:
        top = max(n for n, _ in base.values())
        stale = sorted(name for name, (n, _) in head.items() if name not in base and n <= top and n not in dup)
    gaps: list[int] = []
    if gapless and by_number:
        gaps = [n for n in range(min(by_number), max(by_number)) if n not in by_number]
    return {"dup": dup, "stale": stale, "gaps": gaps}


def plan(root: str, d: str, base: str, pattern: re.Pattern, gapless: bool) -> dict:
    head = numbered(head_names(root, d), pattern)
    basen = numbered(base_names(root, d, base), pattern)
    new = [n for n in head if n not in basen]
    order = landing_order(root, d, base)
    new.sort(key=lambda n: (head[n][0], order.get(n, len(order)), n))
    top = max([n for n, _ in basen.values()], default=0)
    moves: list[tuple[str, str]] = []
    prev = top
    for name in new:
        number, width = head[name]
        target = prev + 1 if (gapless or number <= prev) else number
        prev = target
        if target != number:
            m = pattern.match(name)
            assert m
            moves.append((name, name[:m.start(1)] + str(target).zfill(width) + name[m.end(1):]))
    refused: list[str] = []
    groups: dict[int, list[str]] = {}
    for name in new:
        groups.setdefault(head[name][0], []).append(name)
    for names in groups.values():
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if not (a.endswith(".sql") and b.endswith(".sql")):
                    refused.append("REFUSED: %s and %s share a number and one is not a .sql file" % (a, b))
                    continue
                shared = sql_objects(_read(root, d, a)) & sql_objects(_read(root, d, b))
                if shared:
                    refused.append("REFUSED: %s and %s both touch %s" % (a, b, ", ".join(sorted(shared)[:8])))
    return {"moves": moves, "refused": refused, "head": head, "base": basen}


def _read(root: str, d: str, name: str) -> str:
    with open(os.path.join(root, d, name), encoding="utf-8", errors="replace") as fh:
        return fh.read()


def apply_moves(root: str, d: str, moves: list[tuple[str, str]]) -> list[str]:
    """git mv every file (through a temporary name, so a chain of moves never collides), rewrite the old names in
    tracked text files, stage. Returns the NUMBER-PIN rows."""
    for old, _ in moves:
        git(root, "mv", os.path.join(d, old), os.path.join(d, old + ".renumber-tmp"))
    for old, new in moves:
        git(root, "mv", os.path.join(d, old + ".renumber-tmp"), os.path.join(d, new))
    swaps = []
    for old, new in moves:
        swaps.append((old, new))
        swaps.append((os.path.splitext(old)[0], os.path.splitext(new)[0]))
    token = {old: "\0%d\0" % i for i, (old, _) in enumerate(swaps)}
    pins: list[str] = []
    old_numbers = {re.match(r"\d+", old).group(0) for old, _ in moves if re.match(r"\d+", old)}  # type: ignore[union-attr]
    pin_re = re.compile(r"(?<![\w.])(%s)(?![\w.])" % "|".join(sorted(map(re.escape, old_numbers)))) if old_numbers else None
    touched: list[str] = []
    for path in git(root, "ls-files", "-z").split("\0"):
        full = os.path.join(root, path)
        try:
            if not path or os.path.islink(full) or os.path.getsize(full) > 1_000_000:
                continue
            with open(full, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if b"\0" in raw[:8000]:
            continue
        text = raw.decode("utf-8", "replace")
        out = text
        if any(old in text for old, _ in swaps):
            for old, _ in swaps:        # two passes: a new name may equal another file's old name
                out = out.replace(old, token[old])
            for old, new in swaps:
                out = out.replace(token[old], new)
        if out != text:
            with open(full, "w", encoding="utf-8", newline="") as fh:
                fh.write(out)
            touched.append(path)
        if pin_re and os.path.dirname(path) != d.rstrip("/"):
            for n, line in enumerate(out.split("\n"), 1):
                if "migrat" in line.lower() and pin_re.search(line):
                    pins.append("NUMBER-PIN: %s:%d" % (path, n))
    if touched:
        git(root, "add", "--", *touched)
    return pins[:40]


def run_check(a: argparse.Namespace) -> tuple[int, str]:
    pattern = re.compile(a.pattern)
    head = numbered(head_names(a.root, a.dir), pattern)
    base = numbered(base_names(a.root, a.dir, a.base), pattern) if a.base else None
    if not head:
        return 0, "MIGRATION-NUMBERS: ok — no numbered file in %s" % a.dir
    f = findings(head, base, a.gapless)
    rows = ["DUPLICATE %d: %s" % (n, ", ".join(v)) for n, v in sorted(f["dup"].items())]
    rows += ["STALE %s: its number is not above the base's highest" % n for n in f["stale"]]
    rows += ["GAP %d" % n for n in f["gaps"][:20]]
    if not rows:
        width = max(w for _, w in head.values())
        return 0, "MIGRATION-NUMBERS: ok — %d files, highest %s" % (len(head), str(max(n for n, _ in head.values())).zfill(width))
    rows.append("MIGRATION-NUMBERS: %d duplicate, %d stale, %d gap(s)" % (len(f["dup"]), len(f["stale"]), len(f["gaps"])))
    return 1, "\n".join(rows)


def run_repair(a: argparse.Namespace) -> tuple[int, str]:
    p = plan(a.root, a.dir, a.base, re.compile(a.pattern), a.gapless)
    if p["refused"]:
        return 3, "\n".join(p["refused"] + ["MIGRATION-NUMBERS: REFUSED — %d pair(s)" % len(p["refused"])])
    if not p["moves"]:
        return 0, "MIGRATION-NUMBERS: ok — nothing to renumber"
    rows = ["%s: %s -> %s" % ("RENUMBERED" if a.apply else "WOULD-RENUMBER", old, new) for old, new in p["moves"]]
    if not a.apply:
        return 1, "\n".join(rows + ["MIGRATION-NUMBERS: would renumber %d file(s)" % len(p["moves"])])
    rows += apply_moves(a.root, a.dir, p["moves"])
    return 0, "\n".join(rows + ["MIGRATION-NUMBERS: renumbered %d file(s)" % len(p["moves"])])


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def selftest() -> int:
    bad: list[str] = []

    def check(name: str, cond: bool) -> None:
        if not cond:
            bad.append(name)

    check("objects", sql_objects("CREATE TABLE IF NOT EXISTS app.runs (id int); -- drop table ghosts\n"
                                 "create index runs_idx on runs (id); insert into audit_log values (1) on conflict do nothing;")
          == {"runs", "runs_idx", "audit_log"})
    check("objects alter", sql_objects('alter table "node" add column x int; update repo set a = 1;') == {"node", "repo"})

    def ns(**kw) -> argparse.Namespace:
        return argparse.Namespace(**dict(dict(pattern=DEFAULT_PATTERN, gapless=True, apply=False, base="base", dir="m"), **kw))

    with tempfile.TemporaryDirectory() as tmp:
        def w(rel: str, text: str) -> None:
            full = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)

        def g(*args: str) -> None:
            git(tmp, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args)

        g("init", "-q", "-b", "main")
        w("m/0001_init.sql", "create table repo (id int);\n")
        w("m/0002_runs.sql", "create table runs (id int);\n")
        w("README.md", "start\n")
        g("add", "-A"); g("commit", "-q", "-m", "base"); g("tag", "base")
        for branch, slug, sql, extra in (("a", "0003_audit", "create table audit (id int);\n", "include_str!(\"m/0003_audit.sql\")\n"),
                                         ("b", "0003_flags", "alter table runs add column flag int;\n", "migration 0003 adds the flag\n"),
                                         ("c", "0005_late", "create table late (id int);\n", "")):
            g("checkout", "-q", "-b", branch, "base")
            w("m/%s.sql" % slug, sql)
            if extra:
                w("src/%s.txt" % branch, extra)
            g("add", "-A"); g("commit", "-q", "-m", branch)
        g("checkout", "-q", "main")
        for branch in ("a", "b", "c"):
            g("merge", "-q", "--no-ff", branch, "-m", "merge " + branch)
        code, text = run_check(ns(root=tmp))
        check("check finds", code == 1 and "DUPLICATE 3: 0003_audit.sql, 0003_flags.sql" in text and "GAP 4" in text)
        code, text = run_repair(ns(root=tmp))
        check("plan only", code == 1 and "WOULD-RENUMBER: 0003_flags.sql -> 0004_flags.sql" in text
              and "0005_late.sql" not in text and os.path.exists(os.path.join(tmp, "m/0003_flags.sql")))
        code, text = run_repair(ns(root=tmp, apply=True))
        check("applied", code == 0 and "RENUMBERED: 0003_flags.sql -> 0004_flags.sql" in text
              and os.path.exists(os.path.join(tmp, "m/0004_flags.sql")) and not os.path.exists(os.path.join(tmp, "m/0003_flags.sql")))
        check("first merged keeps its number", os.path.exists(os.path.join(tmp, "m/0003_audit.sql")))
        check("pin row", "NUMBER-PIN: src/b.txt:1" in text)
        check("clean after", run_check(ns(root=tmp))[0] == 0)
        g("commit", "-q", "-m", "renumber")
        # a stale number, and a name another file holds in a text file
        g("checkout", "-q", "-b", "d", "base")
        w("m/0002_stale.sql", "create table stale (id int);\n")
        w("src/d.txt", "see m/0002_stale.sql and 0002_stale\n")
        g("add", "-A"); g("commit", "-q", "-m", "d"); g("checkout", "-q", "main"); g("merge", "-q", "--no-ff", "d", "-m", "merge d")
        code, text = run_repair(ns(root=tmp, apply=True))
        with open(os.path.join(tmp, "src/d.txt"), encoding="utf-8") as fh:
            ref = fh.read()
        check("stale moves behind every new file", code == 0 and os.path.exists(os.path.join(tmp, "m/0003_stale.sql"))
              and os.path.exists(os.path.join(tmp, "m/0006_late.sql")) and os.path.exists(os.path.join(tmp, "m/0004_audit.sql")))
        check("references rewritten", ref == "see m/0003_stale.sql and 0003_stale\n")
        g("commit", "-q", "-m", "renumber 2")
        # a collision on one object is refused
        for branch, slug in (("e", "0007_one"), ("f", "0007_two")):
            g("checkout", "-q", "-b", branch, "main")
            w("m/%s.sql" % slug, "alter table runs add column %s int;\n" % branch)
            g("add", "-A"); g("commit", "-q", "-m", branch)
        g("checkout", "-q", "main"); g("merge", "-q", "--no-ff", "e", "-m", "merge e"); g("merge", "-q", "--no-ff", "f", "-m", "merge f")
        code, text = run_repair(ns(root=tmp, apply=True, base="base"))
        check("refused", code == 3 and "REFUSED: 0007_one.sql and 0007_two.sql both touch runs" in text
              and os.path.exists(os.path.join(tmp, "m/0007_two.sql")))
        code, text = run_check(ns(root=tmp, dir="none"))
        check("no directory", code == 0 and "no numbered file" in text)
    for name in bad:
        print("selftest FAILED: %s" % name)
    print("selftest: %s" % ("FAILED" if bad else "ok"))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=["check", "repair"])
    ap.add_argument("--root")
    ap.add_argument("--dir")
    ap.add_argument("--base")
    ap.add_argument("--pattern", default=DEFAULT_PATTERN)
    ap.add_argument("--gapless", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.mode or not a.root or not a.dir:
        ap.error("a mode, --root and --dir are required")
    if a.mode == "repair" and not a.base:
        ap.error("repair needs --base")
    try:
        code, text = run_check(a) if a.mode == "check" else run_repair(a)
    except (Surprise, re.error) as exc:
        print("migration_numbers: %s" % exc, file=sys.stderr)
        return 2
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
