#!/usr/bin/env python3
"""Find the files that usually change together with a file of this change, and did not change.

A forgotten sibling (a registry, a fixture, a schema, a second copy of a list) is linked to the
changed file by no import, so static checks miss it, but the history shows it: the two files were
committed together again and again. This is "logical coupling" (Gall, Hajek and Jazayeri 1998) and
the basis of "Mining version histories to guide software changes" (Zimmermann, Weissgerber, Diehl and
Zeller 2004; Ying, Murphy, Ng and Chu-Carroll 2004). It is the measurable form of the "shotgun
surgery" smell in Fowler's Refactoring. A pair is a reason to look, never a verdict: the lens
judges whether the file was forgotten or is rightly left alone.

# Usage

    rf_cochange.py --root DIR --base REV [--head HEAD] [--max N=15] [--commits N=3000]
                   [--min-support N=3] [--min-confidence F=0.5] [--field] [--out FILE.json] [--log DOSSIER]
    rf_cochange.py --root DIR --files PATH... [--base REV=HEAD] [same options]
    rf_cochange.py --selftest

`--files` names a planned change that has no diff yet. With `--log DOSSIER` the changed files are
those after the build log's newest `SYNC: merged` commit (`review_signals.change_base`), so files
merged in from the target branch do not count as changed; the history still starts at `--base`. Prints one line per pair, the best first
(confidence, then support, then paths), at most `--max` of them (the rest are counted on a
`... <n> more` line, never dropped silently):

    A -> B  72% (13 of 18 commits)

then one summary line for the build log:

    COCHANGE: <n> pairs for <k> changed files (<m> commits read) | none for <k> changed files
    COCHANGE: not measured — <why>

`--field` prints the same as one `COCHANGE: |` payload block; `--out FILE.json` writes the pairs and
the summary as JSON; `--log DOSSIER` appends the summary line to the dossier's `## Build log`.

# What is counted

One `git log --no-merges --name-only` call reads the last `--commits` commits that `--base` can
reach (the commits between base and head are never read). A commit that touches more than 30 files
says nothing about coupling and is skipped, in the counts of both files. For a changed file A and a
file B that the change did not touch and that exists at head: support is the number of commits that
touched both, confidence is support divided by the commits that touched A. B is reported when
support >= `--min-support` and confidence >= `--min-confidence`.

Exit codes: 0 the report printed (pairs or none); 2 unusable input (not a git repository, an
unknown revision).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from collections import defaultdict
from fractions import Fraction

import review_signals as rs

MAX_COMMIT_FILES = 30  # a larger commit is a bulk change: a rename, a format run, a merge of work


def changed_files(root: str, base: str, head: str) -> list[str]:
    return sorted(p for p in rs.git(root, "diff", "--name-only", "--no-renames", "-z", base, head).split("\0") if p)


def history(root: str, base: str, commits: int) -> list[frozenset[str]]:
    """The file set of each commit the base reaches, newest first, bulk commits left out."""
    out = rs.git(root, "-c", "core.quotepath=off", "log", "--no-merges", "--name-only", "--no-renames",
                 "--format=%x01", "-n", str(commits), base, "--")
    sets = (frozenset(p for p in chunk.split("\n") if p) for chunk in out.split("\x01")[1:])
    return [s for s in sets if 0 < len(s) <= MAX_COMMIT_FILES]


def find_pairs(root: str, base: str, head: str, files: list[str], commits: int,
               min_support: int, min_confidence: float) -> tuple[list[dict], int, int]:
    """(pairs best first, changed files, commits read)."""
    changed = set(files)
    alive = set(p for p in rs.git(root, "ls-tree", "-r", "--name-only", "-z", head).split("\0") if p)
    log = history(root, base, commits)
    touched: dict[str, int] = defaultdict(int)
    together: dict[tuple[str, str], int] = defaultdict(int)
    for s in log:
        mine = s & changed
        partners = (s - changed) & alive
        for a in mine:
            touched[a] += 1
            for b in partners:
                together[(a, b)] += 1
    pairs = []
    for (a, b), n in together.items():
        conf = Fraction(n, touched[a])
        if n >= min_support and conf >= Fraction(min_confidence).limit_denominator(10000):
            pairs.append({"path": a, "partner": b, "support": n, "commits": touched[a], "confidence": float(conf)})
    pairs.sort(key=lambda d: (-Fraction(d["support"], d["commits"]), -d["support"], d["path"], d["partner"]))
    return pairs, len(changed), len(log)


def render(p: dict) -> str:
    return f"{p['path']} -> {p['partner']}  {round(p['confidence'] * 100)}% ({p['support']} of {p['commits']} commits)"


def report(root: str, base: str, head: str, files: list[str] | None, cap: int, commits: int,
           min_support: int, min_confidence: float, diff_base: str | None = None) -> tuple[list[str], str, list[dict]]:
    names = (sorted(set(f[2:] if f.startswith("./") else f for f in files)) if files
             else changed_files(root, diff_base or base, head))
    if not names:
        return [], "COCHANGE: not measured — the change has no changed file", []
    pairs, k, n = find_pairs(root, base, head, names, commits, min_support, min_confidence)
    if not n:
        return [], "COCHANGE: not measured — no commit of at most %d files before the base" % MAX_COMMIT_FILES, []
    lines = [render(p) for p in pairs[:cap]]
    if len(pairs) > cap:
        lines.append(f"... {len(pairs) - cap} more (raise --max to list them)")
    summary = (f"COCHANGE: {len(pairs)} pairs for {k} changed files ({n} commits read)" if pairs
               else f"COCHANGE: none for {k} changed files")
    return lines, summary, pairs


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Files that usually change with a changed file and did not (history, a reason to look, never a verdict):"]
                        + ["  " + l for l in lines] if lines else [])
    return "COCHANGE: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest


def selftest() -> int:
    failures = []

    def check(name, cond, detail=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        run = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, check=True).stdout.strip()
        run("init", "-q")

        def commit(names, msg="c"):
            for n in names:
                path = os.path.join(repo, n)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(msg + "\n")
            run("add", "-A")
            run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", msg)

        # a.ts: 10 commits. b with it 6x (60%), f 5x (50%, both thresholds hit exactly), c 3x (30%, too low).
        for i in range(10):
            names = (["src/a.ts"] + (["src/b.ts", "src/z.ts"] if i < 6 else []) + (["src/f.ts"] if i >= 5 else [])
                     + (["src/c.ts"] if i < 3 else []))
            commit(names, f"a{i}")
        # a2.ts: 3 commits. g with it 3x (support exactly 3), e 2x (support 2: too low).
        for i in range(3):
            commit(["src/a2.ts", "src/g.ts"] + (["src/e.ts"] if i < 2 else []), f"a2-{i}")
        # five bulk commits (32 files) with a.ts and h.ts: they say nothing and must not count anywhere.
        for i in range(5):
            commit(["src/a.ts", "src/h.ts"] + [f"bulk/x{j}.ts" for j in range(30)], f"bulk{i}")
        run("rm", "-q", "src/z.ts")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "drop z")
        base = run("rev-parse", "HEAD")
        commit(["src/a.ts"], "change a")  # between base and head: never read (a.ts stays at 10 commits)
        h1 = run("rev-parse", "HEAD")
        commit(["src/b.ts"], "change b")
        h2 = run("rev-parse", "HEAD")

        lines, summary, pairs = report(repo, base, h1, None, 15, 3000, 3, 0.5)
        check("the best pair first, then the exact boundary",
              lines == ["src/a.ts -> src/b.ts  60% (6 of 10 commits)", "src/a.ts -> src/f.ts  50% (5 of 10 commits)"], lines)
        check("the summary", summary == "COCHANGE: 2 pairs for 1 changed files (14 commits read)", summary)
        check("bulk commits are in neither count, c is below confidence, z is deleted",
              all(x not in " ".join(lines) for x in ("h.ts", "c.ts", "z.ts")), lines)
        lines2, _, _ = report(repo, base, h2, None, 15, 3000, 3, 0.5)
        check("a partner the change already holds is not reported",
              "src/a.ts -> src/b.ts" not in " ".join(lines2) and "src/a.ts -> src/f.ts  50% (5 of 10 commits)" in lines2, lines2)
        check("each changed file is a source", "src/b.ts -> src/c.ts  50% (3 of 6 commits)" in lines2, lines2)
        lines3, _, _ = report(repo, base, base, ["src/a2.ts"], 15, 3000, 3, 0.5)
        check("--files: support 3 is reported, support 2 is not", lines3 == ["src/a2.ts -> src/g.ts  100% (3 of 3 commits)"], lines3)
        lines4, _, _ = report(repo, base, base, ["./src/a2.ts"], 15, 3000, 2, 0.5)
        check("--min-support 2 adds the second partner and a leading ./ is dropped",
              lines4 == ["src/a2.ts -> src/g.ts  100% (3 of 3 commits)", "src/a2.ts -> src/e.ts  67% (2 of 3 commits)"], lines4)
        lines5, _, _ = report(repo, base, h1, None, 1, 3000, 3, 0.5)
        check("the cap counts what it cut", lines5 == ["src/a.ts -> src/b.ts  60% (6 of 10 commits)",
                                                       "... 1 more (raise --max to list them)"], lines5)
        lines6, summary6, _ = report(repo, base, h1, None, 15, 3000, 3, 0.9)
        check("none", lines6 == [] and summary6 == "COCHANGE: none for 1 changed files", (lines6, summary6))
        _, summary7, _ = report(repo, base, h1, None, 15, 4, 3, 0.5)
        check("--commits limits the history", summary7 == "COCHANGE: none for 1 changed files", summary7)
        _, summary8, _ = report(repo, base, base, None, 15, 3000, 3, 0.5)
        check("an empty change says not measured", summary8.startswith("COCHANGE: not measured"), summary8)
        block = field_block(lines, summary)
        check("the payload field is one block", block.startswith("COCHANGE: |\n  COCHANGE: 2 pairs") and "  src/a.ts -> src/b.ts" in block, block)
        dos = os.path.join(repo, "W-1.md")
        with open(dos, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        outj = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["--root", repo, "--base", base, "--head", h1, "--out", outj, "--log", dos])
        check("main exits 0", code == 0, code)
        check("--out writes the pairs", json.load(open(outj))["pairs"][0]["partner"] == "src/b.ts")
        check("--log appends the summary line", "- COCHANGE: 2 pairs" in open(dos, encoding="utf-8").read(), out.getvalue())
        # a mid-run sync: the target's merged file is not part of the change
        sync = os.path.join(tmp, "sync")
        os.makedirs(sync)
        sg = lambda *a: subprocess.run(["git", "-C", sync, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                       capture_output=True, text=True, check=True).stdout.strip()

        def sput(names, msg):
            for n in names:
                with open(os.path.join(sync, n), "a", encoding="utf-8") as fh:
                    fh.write(msg + "\n")
            sg("add", "-A")
            sg("commit", "-q", "-m", msg)
            return sg("rev-parse", "HEAD")

        sg("init", "-q", "-b", "target")
        for i in range(3):
            sput(["x.ts", "y.ts"], f"xy{i}")
        sbase = sg("rev-parse", "HEAD")
        sg("checkout", "-q", "-b", "work")
        sput(["m.ts"], "mine")
        sg("checkout", "-q", "target")
        merged = sput(["x.ts"], "lands on the target")
        sg("checkout", "-q", "work")
        sg("merge", "-q", "--no-edit", "target")
        sput(["q.ts"], "mine after the sync")
        slog = os.path.join(tmp, "W-2.md")
        with open(slog, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-2\n---\n\n# T\n\n## Build log\n\n- SYNC: merged target@%s mid-run, 0 conflicts\n" % merged[:9])
        with contextlib.redirect_stdout(io.StringIO()) as plain:
            main(["--root", sync, "--base", sbase])
        with contextlib.redirect_stdout(io.StringIO()) as synced:
            main(["--root", sync, "--base", sbase, "--log", slog])
        check("without the log the merged file counts as changed", "x.ts -> y.ts  100% (3 of 3 commits)" in plain.getvalue(), plain.getvalue())
        check("with the log it does not", "x.ts ->" not in synced.getvalue() and "for 2 changed files" in synced.getvalue(), synced.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            check("an unknown revision exits 2", main(["--root", repo, "--base", "nope"]) == 2)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base", help="the history is read from here (default HEAD with --files)")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--files", nargs="+", metavar="PATH", help="a planned change: these files instead of the diff")
    ap.add_argument("--max", type=int, default=15)
    ap.add_argument("--commits", type=int, default=3000)
    ap.add_argument("--min-support", type=int, default=3)
    ap.add_argument("--min-confidence", type=float, default=0.5)
    ap.add_argument("--field", action="store_true", help="print the COCHANGE payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write the pairs and summary as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    base = args.base or ("HEAD" if args.files else None)
    if not args.root or not base:
        print("rf_cochange: --root and --base (or --files) are required", file=sys.stderr)
        return 2
    try:
        root = os.path.abspath(args.root)
        diff_base = base
        if args.log and not args.files and os.path.isfile(args.log):
            with open(args.log, encoding="utf-8") as fh:
                diff_base = rs.change_base(root, base, args.head, fh.read())
        lines, summary, pairs = report(root, base, args.head, args.files, args.max, args.commits,
                                       args.min_support, args.min_confidence, diff_base)
    except ValueError as err:
        print(f"rf_cochange: {err}", file=sys.stderr)
        return 2
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"summary": summary, "pairs": pairs}, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
