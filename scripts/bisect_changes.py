#!/usr/bin/env python3
"""Name the incoming changes behind a merge conflict, from git objects only.

`/resolve-merge` merges a whole base into a branch with one `git merge`. When that
conflicts, nothing says which incoming change (which merged pull request on the base)
a conflict comes from. The incoming first-parent commits are an ordered list of
changes. `git merge-tree --write-tree` merges two commits in memory, so it is a cheap
probe that never touches the index, the working tree, a ref or `MERGE_HEAD`: it is
safe while a merge is pending. For a conflicted file, the incoming changes at which
the conflict changes (its conflict types, or the text of its conflict regions) are the
ones that take part in it. (Delta debugging, applied to the incoming changes.)

A probe writes the merged trees and blobs as objects. They go to a temporary object
directory that has the repository's store as an alternate, so the store keeps none.

# Usage

    bisect_changes.py conflicts --root DIR --theirs REF [--ours REF] [--max-probes N]
                                [--max-files N] [--log DOSSIER]
    bisect_changes.py --selftest

`--ours` defaults to `HEAD`; `--theirs` is the branch that is merged in. A unit is one
first-parent commit of `merge-base..theirs`: a merged pull request is one unit, whether
a merge commit or a squash commit, and its inner commits are never named. A unit
TAKES PART in the conflict in file F when the state of F after merging `ours` with that
unit differs from the state after the candidate before it. The state is the set of
conflict types plus the text of F's conflict regions (without the marker lines, which
hold ref names). A change that only moves a region is not named; one that widens it is.
A file no unit changes by path (a conflict git reports on another path) falls back to a
binary search for the first unit whose probe lists F as conflicted.

`--max-probes` (default 80) bounds the candidate probes of one run; the tip probe and
cached probes are free. A file whose candidates do not fit in what is left of the bound
prints them under `TOUCHED-BY:`, not probed; a later file that fits is still answered.
`--max-files` (default 30) bounds the files listed.

Output (stdout):

    CONFLICT: <path> — <types> (<n> region(s))
      THEIRS: <sha12> <subject> — [<types>, ]regions <before> -> <after>
      THEIRS: <sha12> <subject> — first conflicts at
      TOUCHED-BY: <sha12> <subject>
      OURS: <sha12> <subject>
    BISECT: <f> conflicted file(s), <m> incoming change(s) take part, of <n> incoming; merge base <sha12>; <p> probes

A `THEIRS:` line names the conflict types when the change brings or changes them.
`--log DOSSIER` appends the BISECT line and the CONFLICT lines to the Build log.
Exit 0 no conflict, 1 conflicts listed, 2 unusable (`BISECT: unusable (<why>)` on stderr).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

MIN_GIT = (2, 38)
MARK_START, MARK_END = "<<<<<<< ", ">>>>>>> "
OURS_SHOWN = 3
SUBJECT_MAX = 80
PR_REF = re.compile(r"\(#\d+\)$")


class Unusable(Exception):
    pass


def version_ok(text: str) -> bool:
    m = re.search(r"(\d+)\.(\d+)", text)
    return bool(m) and (int(m.group(1)), int(m.group(2))) >= MIN_GIT


def run_git(root: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    # --literal-pathspecs: a path with a glob character names itself.
    return subprocess.run(["git", "--literal-pathspecs", "-C", root, *args], capture_output=True, env=env)


def text_of(b: bytes) -> str:
    return b.decode("utf-8", errors="surrogateescape")


def git_out(root: str, *args: str) -> str:
    p = run_git(root, *args)
    if p.returncode != 0:
        raise Unusable(text_of(p.stderr).strip() or f"git {args[0]} failed")
    return text_of(p.stdout)


def quarantine(root: str, tmp: str) -> dict[str, str] | None:
    """The environment that sends the objects a probe writes (merged trees and blobs) to `tmp`, with the
    repository's own store as an alternate, as git does for a push it has not accepted yet. The store keeps
    no loose object of a probe. None when the store's path cannot be an alternate: the probe then writes to it."""
    real = os.path.abspath(os.path.join(root, git_out(root, "rev-parse", "--git-path", "objects").strip()))
    if os.pathsep in real or real.startswith('"'):
        return None
    more = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
    return {**os.environ, "GIT_OBJECT_DIRECTORY": tmp,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": real + (os.pathsep + more if more else "")}


def parse_merge_tree(out: bytes) -> tuple[str, list[str], dict[str, set[str]]]:
    """(tree, conflicted files, {path: conflict types}) of `merge-tree --write-tree -z --name-only`.

    Layout, checked against git 2.50: `<tree> NUL`, the conflicted file names each
    followed by NUL, an empty field, then informational messages
    `<n> NUL <path> NUL ... <type> NUL <message> NUL`. Only types that start with
    `CONFLICT (` count; `Auto-merging` is not a conflict."""
    f = out.split(b"\0")
    if f and f[-1] == b"":
        f.pop()
    if not f:
        raise Unusable("empty merge-tree output")
    tree = text_of(f[0])
    i = 1
    files: list[str] = []
    while i < len(f) and f[i] != b"":
        files.append(text_of(f[i]))
        i += 1
    i += 1
    types: dict[str, set[str]] = {}
    while i < len(f):
        try:
            n = int(f[i])
        except ValueError:
            raise Unusable("unexpected merge-tree message layout")
        paths = [text_of(x) for x in f[i + 1 : i + 1 + n]]
        kind = text_of(f[i + 1 + n]) if i + 1 + n < len(f) else ""
        i += n + 3
        m = re.match(r"CONFLICT \((.*)\)$", kind)
        if m:
            for p in paths:
                types.setdefault(p, set()).add(m.group(1))
    return tree, files, types


def regions_of(blob: bytes) -> tuple[str, ...]:
    """The text of each conflict region, without its two marker lines."""
    if b"\0" in blob:
        return ()
    out: list[str] = []
    cur: list[str] | None = None
    for line in text_of(blob).split("\n"):
        if cur is None:
            if line.startswith(MARK_START):
                cur = []
        elif line.startswith(MARK_END):
            out.append("\n".join(cur))
            cur = None
        else:
            cur.append(line)
    return tuple(out)


EMPTY_STATE = (frozenset(), ())


class Prober:
    """One merge-tree probe per commit; every file reads its state from the cached result."""

    def __init__(self, root: str, ours: str, budget: int, env: dict[str, str] | None = None):
        self.root, self.ours, self.budget, self.env = root, ours, budget, env
        self.cache: dict[str, tuple[str, set[str], dict[str, set[str]]] | None] = {}
        self.count = 0
        self.blobs: dict[tuple[str, str], tuple[str, ...]] = {}

    def need(self, commits: list[str]) -> int:
        return len({c for c in commits if c not in self.cache})

    def probe(self, c: str):
        if c not in self.cache:
            self.count += 1
            p = run_git(self.root, "merge-tree", "--write-tree", "-z", "--name-only", self.ours, c, env=self.env)
            if p.returncode == 0:
                self.cache[c] = None
            elif p.returncode == 1:
                tree, files, types = parse_merge_tree(p.stdout)
                self.cache[c] = (tree, set(files), types)
            else:
                raise Unusable(text_of(p.stderr).strip() or "merge-tree failed")
        return self.cache[c]

    def conflicted(self, c: str, path: str) -> bool:
        r = self.probe(c)
        return r is not None and path in r[1]

    def state(self, c: str, path: str):
        r = self.probe(c)
        if r is None or path not in r[1]:
            return EMPTY_STATE
        tree = r[0]
        if (tree, path) not in self.blobs:
            p = run_git(self.root, "cat-file", "blob", f"{tree}:{path}", env=self.env)
            self.blobs[(tree, path)] = regions_of(p.stdout) if p.returncode == 0 else ()
        return frozenset(r[2].get(path, ())), self.blobs[(tree, path)]


def commits_for(root: str, rng: str, path: str | None = None, reverse: bool = True) -> list[tuple[str, str]]:
    """(sha, subject) of the first-parent commits of `rng`, optionally those that change `path`."""
    args = ["log", "--first-parent", "-z", "--format=%H%x00%s"]
    if reverse:
        args.append("--reverse")
    args.append(rng)
    if path is not None:
        args += ["--", path]
    f = git_out(root, *args).split("\0")
    if f and f[-1] == "":
        f.pop()
    # -z ends each record with NUL, and the format adds one inside it.
    return [(f[i].lstrip("\n"), f[i + 1]) for i in range(0, len(f) - 1, 2)]


def first_conflicted(prober: Prober, units: list[str], path: str) -> str:
    """Binary search for the first unit whose probe lists `path` as conflicted (the tip is the last unit)."""
    lo, hi = 0, len(units) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if prober.conflicted(units[mid], path):
            hi = mid
        else:
            lo = mid + 1
    return units[lo]


def short(sha: str, subject: str) -> str:
    """`<sha12> <subject>`. A long subject is cut; the pull request number at its end survives the cut."""
    if len(subject) > SUBJECT_MAX:
        m = PR_REF.search(subject)
        subject = subject[: SUBJECT_MAX - len(m.group(0)) - 2].rstrip() + "… " + m.group(0) if m else subject[:SUBJECT_MAX]
    return f"{sha[:12]} {subject}"


def analyse(root: str, ours: str, theirs: str, max_probes: int, max_files: int, env: dict[str, str] | None = None):
    """(output lines, exit code). `env` is the environment of the probes (`quarantine`)."""
    p = run_git(root, "version")
    if not version_ok(text_of(p.stdout)):
        raise Unusable(f"git older than {MIN_GIT[0]}.{MIN_GIT[1]}: {text_of(p.stdout).strip()}")
    ours_sha = git_out(root, "rev-parse", "--verify", "-q", ours + "^{commit}").strip()
    theirs_sha = git_out(root, "rev-parse", "--verify", "-q", theirs + "^{commit}").strip()
    mb = run_git(root, "merge-base", ours_sha, theirs_sha)
    if mb.returncode != 0 or not mb.stdout.strip():
        raise Unusable("no merge base")
    base = text_of(mb.stdout).strip()
    tip = run_git(root, "merge-tree", "--write-tree", "-z", "--name-only", ours_sha, theirs_sha, env=env)
    if tip.returncode == 0:
        return [f"BISECT: no conflict between {ours_sha[:12]} and {theirs_sha[:12]}"], 0
    if tip.returncode != 1:
        raise Unusable(text_of(tip.stderr).strip() or "merge-tree failed")
    tree, files, types = parse_merge_tree(tip.stdout)
    prober = Prober(root, ours_sha, max_probes, env)
    prober.cache[theirs_sha] = (tree, set(files), types)
    units = commits_for(root, f"{base}..{theirs_sha}")
    subj = dict(units)
    lines: list[str] = []
    takers: set[str] = set()
    unprobed = 0
    for path in files[:max_files]:
        cands = [c for c, _ in commits_for(root, f"{base}..{theirs_sha}", path)]
        tip_st = prober.state(theirs_sha, path)
        n_reg = len(tip_st[1])
        head = f"CONFLICT: {path} — {', '.join(sorted(tip_st[0])) or 'unknown'} ({n_reg} region(s))"
        body: list[str] = []
        if cands and prober.need(cands) > prober.budget - prober.count:
            unprobed += 1
            body += [f"  TOUCHED-BY: {short(c, subj[c])}" for c in cands]
        elif cands:
            before = EMPTY_STATE
            for c in cands:
                st = prober.state(c, path)
                if st != before:
                    takers.add(c)
                    kinds = "" if st[0] == before[0] else (", ".join(sorted(st[0])) or "no conflict") + ", "
                    body.append(f"  THEIRS: {short(c, subj[c])} — {kinds}regions {len(before[1])} -> {len(st[1])}")
                before = st
        else:
            if prober.count + len(units).bit_length() > prober.budget:
                unprobed += 1
                body.append("  TOUCHED-BY: (no incoming change names this path; not probed)")
            else:
                first = first_conflicted(prober, [c for c, _ in units], path)
                takers.add(first)
                body.append(f"  THEIRS: {short(first, subj[first])} — first conflicts at")
        ours_log = commits_for(root, f"{base}..{ours_sha}", path, reverse=False)
        for c, s in ours_log[:OURS_SHOWN]:
            body.append(f"  OURS: {short(c, s)}")
        if len(ours_log) > OURS_SHOWN:
            body.append(f"  OURS: (+{len(ours_log) - OURS_SHOWN} more)")
        lines += [head, *body]
    note = ""
    if unprobed:
        note += f"; probe bound reached, {unprobed} file(s) not probed"
    if len(files) > max_files:
        note += f"; {len(files) - max_files} file(s) over --max-files not listed"
    lines.append(f"BISECT: {len(files)} conflicted file(s), {len(takers)} incoming change(s) take part, "
                 f"of {len(units)} incoming; merge base {base[:12]}; {prober.count} probes{note}")
    return lines, 1


def run(args) -> int:
    root = os.path.abspath(args.root)
    try:
        with tempfile.TemporaryDirectory(prefix="asd-bisect-objects-") as tmp:
            lines, rc = analyse(root, args.ours, args.theirs, args.max_probes, args.max_files, quarantine(root, tmp))
    except Unusable as err:
        print(f"BISECT: unusable ({err})", file=sys.stderr)
        return 2
    except OSError as err:
        print(f"BISECT: unusable ({err})", file=sys.stderr)
        return 2
    for ln in lines:
        print(ln)
    if args.log:
        import dossier_edit
        keep = [ln for ln in lines if ln.startswith(("BISECT:", "CONFLICT:"))]
        print(dossier_edit.log_or_say(args.log, keep))
    return rc


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("conflicts", help="name the incoming changes that take part in each conflicted file")
    c.add_argument("--root", default=os.getcwd(), help="the checkout (default: here)")
    c.add_argument("--ours", default="HEAD")
    c.add_argument("--theirs", required=True, help="the branch that is merged in")
    c.add_argument("--max-probes", type=int, default=80)
    c.add_argument("--max-files", type=int, default=30)
    c.add_argument("--log", metavar="DOSSIER", help="append the BISECT and CONFLICT lines to this dossier's Build log")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.cmd != "conflicts":
        ap.print_usage(sys.stderr)
        return 2
    return run(args)


# --- selftest -----------------------------------------------------------------------------

ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e.invalid",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e.invalid",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


class Repo:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(path, exist_ok=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *a: str) -> str:
        p = subprocess.run(["git", "-C", self.path, *a], capture_output=True, env=ENV)
        if p.returncode != 0:
            raise RuntimeError(f"git {a}: {p.stderr.decode(errors='replace')}")
        return p.stdout.decode(errors="replace").strip()

    def write(self, name: str, body: str) -> None:
        full = os.path.join(self.path, name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(body)

    def commit(self, msg: str, **files: str) -> str:
        for k, v in files.items():
            self.write(k.replace("__", " "), v)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD")


def lines_of(*xs: str) -> str:
    return "".join(x + "\n" for x in xs)


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    def cli(repo: Repo, *extra: str, theirs: str = "theirs", ours: str | None = None):
        cmd = [sys.executable, os.path.abspath(__file__), "conflicts", "--root", repo.path, "--theirs", theirs, *extra]
        if ours:
            cmd += ["--ours", ours]
        p = subprocess.run(cmd, capture_output=True, env=ENV)
        return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")

    check("old git is refused", not version_ok("git version 2.37.1"))
    check("new git is fine", version_ok("git version 2.38.0") and version_ok("git version 2.50.1 (Apple Git-155)"))
    check("regions drop the markers", regions_of(b"a\n<<<<<<< x\nB\n=======\nC\n>>>>>>> y\nd\n") == ("B\n=======\nC",))
    check("binary has no regions", regions_of(b"<<<<<<< x\n\0\n>>>>>>> y\n") == ())
    long_ = "feat(orders): " + "word " * 20
    check("a long subject keeps the pull request number at its end",
          short("a" * 40, long_ + "(#1234)").endswith("… (#1234)") and len(short("a" * 40, long_ + "(#1234)")) == 13 + SUBJECT_MAX
          and short("a" * 40, long_) == "a" * 12 + " " + long_[:SUBJECT_MAX] and short("a" * 40, "fix (#7)") == "a" * 12 + " fix (#7)")

    with tempfile.TemporaryDirectory(prefix="asd-bisect-") as td:
        def fresh(name: str) -> Repo:
            return Repo(os.path.join(td, name))

        def ours_side(r: Repo) -> None:
            r.git("switch", "-q", "main")

        def theirs_branch(r: Repo) -> None:
            r.git("switch", "-qc", "theirs", "main")

        base10 = lines_of(*[f"l{i}" for i in range(1, 11)])

        def with_line(n: int, text: str, src: str = base10) -> str:
            ls = src.split("\n")
            ls[n - 1] = text
            return "\n".join(ls)

        # clean merge
        r = fresh("clean")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        r.commit("t1", **{"a.txt": with_line(2, "T")})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(9, "O")})
        rc, out, _ = cli(r)
        check("clean: exit 0 and the line", rc == 0 and out.startswith("BISECT: no conflict between "))

        # three incoming commits on one file, only the second conflicts
        r = fresh("three")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        c1 = r.commit("t1 far", **{"a.txt": with_line(9, "T9")})
        c2 = r.commit("t2 near", **{"a.txt": with_line(9, "T9", with_line(5, "T5"))})
        c3 = r.commit("t3 far", **{"a.txt": with_line(9, "T9", with_line(5, "T5", with_line(2, "T2")))})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(5, "O5")})
        rc, out, _ = cli(r)
        check("three: exit 1", rc == 1)
        check("three: only the second is named", f"THEIRS: {c2[:12]} t2 near — contents, regions 0 -> 1" in out
              and c1[:12] not in out and c3[:12] not in out)
        check("three: one change takes part", "1 incoming change(s) take part, of 3 incoming" in out)
        check("three: ours is listed", "OURS: " in out and "o1" in out)

        # two commits each bring a region
        r = fresh("two")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        c1 = r.commit("t1", **{"a.txt": with_line(2, "T2")})
        c2 = r.commit("t2", **{"a.txt": with_line(8, "T8", with_line(2, "T2"))})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(8, "O8", with_line(2, "O2"))})
        rc, out, _ = cli(r)
        check("two: both named with region counts; the type only where it changes", f"{c1[:12]} t1 — contents, regions 0 -> 1" in out
              and f"{c2[:12]} t2 — regions 1 -> 2" in out and "(2 region(s))" in out)

        # a commit widens a region: same count, other text
        r = fresh("widen")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        c1 = r.commit("t1", **{"a.txt": with_line(4, "T4")})
        c2 = r.commit("t2 widen", **{"a.txt": with_line(5, "T5", with_line(4, "T4"))})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(5, "O5", with_line(4, "O4"))})
        rc, out, _ = cli(r)
        check("widen: the widening commit is named", f"{c1[:12]} t1 — contents, regions 0 -> 1" in out
              and f"{c2[:12]} t2 widen — regions 1 -> 1" in out)

        # a commit that merges cleanly elsewhere is not named
        r = fresh("clean-between")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        c1 = r.commit("t1 conflicts", **{"a.txt": with_line(5, "T5")})
        c2 = r.commit("t2 elsewhere", **{"a.txt": with_line(9, "T9", with_line(5, "T5"))})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(5, "O5")})
        rc, out, _ = cli(r)
        check("elsewhere: not named", c1[:12] in out and c2[:12] not in out)

        # two files, two incoming commits
        r = fresh("files")
        r.commit("base", **{"a.txt": base10, "b.txt": base10})
        theirs_branch(r)
        ca = r.commit("t-a", **{"a.txt": with_line(3, "TA")})
        cb = r.commit("t-b", **{"b.txt": with_line(3, "TB")})
        r.commit("t-c", **{"c.txt": "c\n"})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(3, "OA"), "b.txt": with_line(3, "OB")})
        rc, out, _ = cli(r)
        blocks = out.split("CONFLICT: ")
        check("files: each file names its own commit", len(blocks) == 3
              and any(b.startswith("a.txt") and ca[:12] in b and cb[:12] not in b for b in blocks)
              and any(b.startswith("b.txt") and cb[:12] in b and ca[:12] not in b for b in blocks))
        rc, out1, _ = cli(r, "--max-files", "1")
        check("max-files: one listed, the rest counted", out1.count("CONFLICT: ") == 1
              and "1 file(s) over --max-files not listed" in out1 and "2 conflicted file(s)" in out1)
        rc, out2, _ = cli(r, "--max-probes", "1")
        check("max-probes: one file probed, the other touched-by", out2.count("THEIRS: ") == 1
              and out2.count("TOUCHED-BY: ") == 1 and "probe bound reached, 1 file(s) not probed" in out2 and "; 1 probes" in out2)

        # the probe bound is judged per file: a later file whose candidates are already probed is still answered
        r = fresh("bound")
        r.commit("base", **{"a.txt": base10, "b.txt": base10, "d.txt": base10})
        theirs_branch(r)
        cad = r.commit("t-a-d", **{"a.txt": with_line(3, "TA"), "d.txt": with_line(3, "TD")})
        r.commit("t-b", **{"b.txt": with_line(3, "TB")})
        r.commit("t-c", **{"c.txt": "c\n"})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(3, "OA"), "b.txt": with_line(3, "OB"), "d.txt": with_line(3, "OD")})
        rc, out, _ = cli(r, "--max-probes", "1")
        blocks = out.split("CONFLICT: ")
        check("bound: the file after the unprobed one is answered from the probe already made",
              any(b.startswith("d.txt") and f"THEIRS: {cad[:12]}" in b for b in blocks)
              and any(b.startswith("b.txt") and "TOUCHED-BY: " in b for b in blocks)
              and "probe bound reached, 1 file(s) not probed" in out and "; 1 probes" in out)

        # modify/delete: no region
        r = fresh("moddel")
        r.commit("base", **{"a.txt": base10, "keep.txt": "k\n"})
        theirs_branch(r)
        r.commit("t1 other", **{"keep.txt": "k2\n"})
        r.git("rm", "-q", "a.txt")
        cd = r.commit("t3 remove a")
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(2, "O")})
        rc, out, _ = cli(r)
        check("moddel: type printed, deleting unit named", "CONFLICT: a.txt — modify/delete (0 region(s))" in out
              and f"{cd[:12]} t3 remove a — modify/delete, regions 0 -> 0" in out and "t1 other" not in out)

        # a pull request merged with a merge commit
        r = fresh("mergecommit")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        r.git("switch", "-qc", "inner", "theirs")
        i1 = r.commit("inner 1", **{"a.txt": with_line(4, "I4")})
        i2 = r.commit("inner 2", **{"a.txt": with_line(7, "I7", with_line(4, "I4"))})
        r.git("switch", "-q", "theirs")
        r.commit("t0 first", **{"z.txt": "z\n"})
        r.git("merge", "-q", "--no-ff", "-m", "Merge pull request: the feature", "inner")
        mc = r.git("rev-parse", "HEAD")
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(4, "O4")})
        rc, out, _ = cli(r)
        check("merge commit: named once, inner never", out.count(mc[:12]) == 1 and i1[:12] not in out and i2[:12] not in out
              and "of 2 incoming" in out)

        # rename: git 2.50 reports the conflict on the new path, which the renaming commit
        # adds, so the ordinary path names it and the fallback is not reached.
        r = fresh("rename")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        r.git("mv", "a.txt", "b.txt")
        r.write("b.txt", with_line(5, "T5"))
        cr = r.commit("t1 rename and edit")
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(5, "O5")})
        rc, out, _ = cli(r)
        check("rename: the renaming unit is named", rc == 1 and "CONFLICT: b.txt" in out and f"{cr[:12]} t1 rename and edit" in out
              and "first conflicts at" not in out)

        # git 2.50 reports a directory-rename suggestion on `new/c.txt`, a path no unit changes
        # (ours added `old/c.txt`), so the path filter finds nothing and the fallback names the
        # first unit whose probe conflicts. The second unit does not touch the directory.
        r = fresh("dirrename")
        r.commit("base", **{"old/a.txt": base10})
        theirs_branch(r)
        r.git("mv", "old", "new")
        cm = r.commit("t1 move dir")
        r.commit("t2 other", **{"z.txt": "z\n"})
        ours_side(r)
        r.commit("o1 add", **{"old/c.txt": "c\n"})
        rc, out, _ = cli(r)
        check("dir rename: the fallback names the moving unit", rc == 1 and "CONFLICT: new/c.txt" in out
              and f"THEIRS: {cm[:12]} t1 move dir — first conflicts at" in out and "t2 other" not in out)

        # the fallback: a unit list the path filter cannot match (the conflicted name is not in any unit's diff)
        units = [("u1", "one"), ("u2", "two"), ("u3", "three"), ("u4", "four")]
        pr = Prober("unused", "o", 10)
        pr.cache = {"u1": None, "u2": None, "u3": (None, {"p"}, {}), "u4": (None, {"p"}, {})}
        check("fallback search finds the first conflicted unit", first_conflicted(pr, [u for u, _ in units], "p") == "u3" and pr.count == 0)

        # the run during a pending merge changes nothing
        r = fresh("pending")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        r.commit("t1", **{"a.txt": with_line(5, "T5")})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(5, "O5")})
        rc0, out0, _ = cli(r)
        p = subprocess.run(["git", "-C", r.path, "merge", "--no-ff", "theirs"], capture_output=True, env=ENV)

        def snapshot():
            with open(os.path.join(r.path, ".git", "index"), "rb") as fh:
                idx = fh.read()
            with open(os.path.join(r.path, ".git", "MERGE_HEAD"), "rb") as fh:
                mh = fh.read()
            with open(os.path.join(r.path, "a.txt"), "rb") as fh:
                wt = fh.read()
            return (r.git("status", "--porcelain=v2"), idx, mh, wt, r.git("for-each-ref"), r.git("rev-parse", "HEAD"),
                    r.git("count-objects", "-v"))

        check("pending: the merge stopped on a conflict", p.returncode == 1)
        before = snapshot()
        rc1, out1, _ = cli(r)
        check("pending: same output as before the merge", (rc1, out1) == (rc0, out0))
        check("pending: index, MERGE_HEAD, tree, refs and the object store untouched", snapshot() == before)
        r.git("merge", "--abort")

        # paths and subjects with special characters
        r = fresh("special")
        r.commit("base", **{"dir__x/é file.txt": base10})
        theirs_branch(r)
        cs = r.commit("fix `it` \"now\" — ünï (#12)", **{"dir__x/é file.txt": with_line(5, "T5")})
        ours_side(r)
        r.commit("o1", **{"dir__x/é file.txt": with_line(5, "O5")})
        rc, out, _ = cli(r)
        check("special: path and subject print intact", "CONFLICT: dir x/é file.txt — contents" in out
              and f"{cs[:12]} fix `it` \"now\" — ünï (#12)" in out)

        # a store whose path cannot be an alternate (it holds the list separator): the probes write to it, the answer is the same
        r = fresh("se" + os.pathsep + "p")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        cq = r.commit("t1", **{"a.txt": with_line(5, "T5")})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(5, "O5")})
        rc, out, _ = cli(r)
        check("no quarantine: the same answer", quarantine(r.path, td) is None and rc == 1
              and f"THEIRS: {cq[:12]} t1 — contents, regions 0 -> 1" in out)

        # unusable inputs
        r = fresh("unrelated")
        r.commit("base", **{"a.txt": "a\n"})
        r.git("switch", "-q", "--orphan", "theirs")
        r.commit("other root", **{"b.txt": "b\n"})
        ours_side(r)
        rc, out, err = cli(r)
        check("no merge base: exit 2", rc == 2 and err.startswith("BISECT: unusable (") and out == "")
        rc, out, err = cli(r, theirs="nosuchref")
        check("bad ref: exit 2", rc == 2 and err.startswith("BISECT: unusable ("))

        # --log: lines under ## Build log, once
        r = fresh("logged")
        r.commit("base", **{"a.txt": base10})
        theirs_branch(r)
        r.commit("t1", **{"a.txt": with_line(5, "T5")})
        ours_side(r)
        r.commit("o1", **{"a.txt": with_line(5, "O5")})
        dossier = os.path.join(td, "dossier.md")
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-001\n---\n# T\n\n## Build log\n\n- earlier line\n")
        rc, out, _ = cli(r, "--log", dossier)
        with open(dossier, encoding="utf-8") as fh:
            first = fh.read()
        rc, out, _ = cli(r, "--log", dossier)
        with open(dossier, encoding="utf-8") as fh:
            second = fh.read()
        log_tail = first.split("## Build log", 1)[1]
        check("log: summary and conflict lines land under the Build log", "- BISECT: 1 conflicted file(s)" in log_tail
              and "- CONFLICT: a.txt" in log_tail and "THEIRS:" not in log_tail)
        check("log: a second run adds nothing", first == second and "already there" in out)

    if failures:
        print("selftest FAILED: " + ", ".join(failures))
        return 1
    print("selftest ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
