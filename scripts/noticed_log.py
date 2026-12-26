#!/usr/bin/env python3
"""Write the `NOTICED:` and `NOTICED-FIXED:` build-log lines that `fact_gate.py` reads, from facts and not from prose.

A line written here must be true. When the script cannot tell which item or which finding is meant, it writes nothing,
says why and names what to pass instead.

# Usage

    noticed_log.py --root X --dossier D --no-fix-now ID [--no-fix-now ID ...] --round N [--kind KIND]
    noticed_log.py --root X --dossier D --noticed-fixed TARGET [...] --commit SHA [--round N] [--base SHA] [--head REF]
    noticed_log.py --selftest

`--no-fix-now ID` writes the `NOTICED:` line of a change request that is not fixed now, from the document that round N
keeps under `<root>/.agent-staging/reviews`: its Location, its requirement, the id and the round. N is the round that
filed the request. The kind is `--kind`, else the `[cat:]` of the request's ledger line of that round, else `bug`.

`--noticed-fixed TARGET` writes the `NOTICED-FIXED:` line in the words of the commit's subject. TARGET is the location
of a `NOTICED:` line, or a change-request id (with `--round`) that the line's issue starts with or lists after
`(also`. The commit must be in this change and must change exactly the path the line names. A fix that lies in another
file is a line to write by hand. One location answers every `NOTICED:` line at it, so an id is refused when another
finding shares its location.

Exit codes: 0 written or already there; 2 nothing written.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile

import check_crs
import dossier_edit
import fact_gate

LEDGER_ID = r"(?:CR|DEFECT)-[a-z]+-\d+"
NAMED_FIRST = re.compile(r"^(%s)(?: \(r(\d+)\))?" % LEDGER_ID)
NAMED_ALSO = re.compile(r"\(also ((?:%s(?: \(r\d+\))?(?:, )?)+)\)" % LEDGER_ID)
NAMED = re.compile(r"(%s)(?: \(r(\d+)\))?" % LEDGER_ID)


def place_of(location: str, root: str = "") -> str:
    """`path[:line[-line]]` of a `Location:` value, relative to ROOT; "" when it names no file."""
    first = (location.replace("`", "").split() or [""])[0].rstrip(",;.)")
    m = fact_gate.LOCATION.match(first)
    if not m:
        return ""
    path = m.group(1)
    if "/" not in path and not re.search(r"\.[A-Za-z0-9]+$", path):
        return ""
    if root and os.path.isabs(path):
        path = os.path.relpath(path, root)
    path = path[2:] if path.startswith("./") else path
    lines = "-".join(filter(None, m.group(2, 3)))
    return path + (":" + lines if lines else "")


def noticed_line(place: str, kind: str, ident: str, round_no: int, claim: str) -> str:
    return "NOTICED: %s — %s — %s (r%d) %s" % (place, kind, ident, round_no, " ".join(claim.split()))


def named(issue: str) -> list[tuple[str, int | None]]:
    """(id, round) of the requests a `NOTICED:` issue is about: the one it starts with and those it lists after
    `(also`. An id mentioned elsewhere in the text is not one of them."""
    found = NAMED.findall(NAMED_FIRST.match(issue).group(0)) if NAMED_FIRST.match(issue) else []
    for also in NAMED_ALSO.findall(issue):
        found += NAMED.findall(also)
    return [(ident, int(r) if r else None) for ident, r in found]


def noted(log: str) -> set[tuple[str, int | None]]:
    out: set[tuple[str, int | None]] = set()
    for parts in map(fact_gate.noticed_parts, log.splitlines()):
        if parts:
            out.update(named(parts[2]))
    return out


def items_of(log: str) -> list[dict]:
    own, outside, _ = fact_gate.noticed_items(log, set())
    return own + outside


def targets(log: str, target: str, round_no: int | None) -> dict:
    """The one `NOTICED:` item TARGET names. Raises ValueError with what to pass instead."""
    items = items_of(log)
    keys = ", ".join(i["key"] for i in items) or "none"
    if re.fullmatch(LEDGER_ID, target):
        if round_no is None:
            raise ValueError("%s: ids repeat across rounds; give --round, or name the location (%s)" % (target, keys))
        found = [i for i in items if any((target, round_no) in named(issue) for _kind, issue in i["findings"])]
        if len(found) != 1:
            raise ValueError("%s of round %d names %s `NOTICED:` line. Name the location: %s"
                             % (target, round_no, "more than one" if found else "no", keys))
        others = [issue for _kind, issue in found[0]["findings"] if (target, round_no) not in named(issue)]
        if others:
            raise ValueError("%s shares %s with another finding (%s). Name the location if the commit fixes them all"
                             % (target, found[0]["key"], others[0][:120]))
        return found[0]
    want = fact_gate.noticed_key(target)
    found = ([i for i in items if want in (i["key"], i["where"])]
             or [i for i in items if fact_gate._same_place(i["key"], want)])
    if len(found) != 1:
        raise ValueError("%s names %s `NOTICED:` line. The keys: %s" % (target, "more than one" if found else "no", keys))
    return found[0]


def git(root: str, *a: str) -> str:
    return subprocess.run(["git", "-C", root, "-c", "core.quotePath=false", *a], capture_output=True, text=True).stdout.strip()


def fixed_lines(root: str, dossier_text: str, log: str, names: list[str], commit: str, round_no: int | None,
                base: str, head: str) -> list[str]:
    base = base or dossier_edit.baseline_of(dossier_text)
    if not base:
        raise ValueError("the dossier has no baseline_commit: give --base")
    base = fact_gate.rs.change_base(root, base, head, log)
    sha = git(root, "rev-parse", "--verify", "--quiet", commit + "^{commit}")
    if not sha or not fact_gate.in_change(root, base, head, sha):
        raise ValueError("the commit %s is not in this change" % commit)
    if len(git(root, "rev-list", "--parents", "-n", "1", sha).split()) > 2:
        raise ValueError("the commit %s is a merge: name the commit that made the fix" % commit)
    changed = set(git(root, "diff-tree", "-r", "--no-commit-id", "--name-only", "--no-renames", sha).splitlines())
    short, _, subject = git(root, "log", "-1", "--format=%h%x09%s", "--abbrev=10", sha).partition("\t")
    lines = []
    for name in names:
        item = targets(log, name, round_no)
        path = fact_gate.LOCATION.match(item["where"]).group(1)
        path = path[2:] if path.startswith("./") else path
        if path not in changed:
            raise ValueError("the commit %s does not change %s. When the fix is in another file, write the line "
                             "yourself" % (commit, path))
        lines.append("NOTICED-FIXED: %s — %s %s" % (item["key"], short, subject))
    return lines


def no_fix_lines(root: str, log: str, idents: list[str], round_no: int, kind: str) -> list[str]:
    reviews = os.path.join(root, ".agent-staging", "reviews")
    lines = []
    have = noted(log)
    for ident in idents:
        if (ident, round_no) in have:
            print("already noted: %s of round %d" % (ident, round_no))
            continue
        _path, body, sid = check_crs.kept_section(reviews, round_no, ident)
        place = place_of(check_crs.fields(body).get("Location", ""), root)
        claim = body.split("\n", 1)[0].partition(sid + ":")[2].strip()
        if not place or not claim:
            raise ValueError("the section of %s states no file path or no requirement" % ident)
        cats = [m.group(1) for line in log.splitlines()
                if re.match(r"\s*-?\s*r%d [a-z]+:\s+%s(?![\w-])" % (round_no, re.escape(ident)), line)
                for m in [re.search(r"\[cat:\s*([a-z0-9][a-z0-9-]*)\s*\]", line)] if m]
        # `bug` is the strict side: see fact_gate.ruling_problem
        lines.append(noticed_line(place, kind or (cats[-1] if cats else "bug"), ident, round_no, claim))
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="noticed_log.py", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--root", help="the build worktree")
    ap.add_argument("--dossier", help="the live dossier")
    ap.add_argument("--no-fix-now", action="append", default=[], metavar="ID", help="a change request not fixed now")
    ap.add_argument("--noticed-fixed", action="append", default=[], metavar="TARGET",
                    help="the location of a NOTICED: line, or (with --round) a change-request id it is about")
    ap.add_argument("--commit", metavar="SHA", help="with --noticed-fixed: the commit that fixed it")
    ap.add_argument("--round", type=int, help="the review round that filed the request")
    ap.add_argument("--kind", help="with --no-fix-now: the kind of finding")
    ap.add_argument("--base", metavar="SHA", help="the change's base; default the dossier's baseline_commit")
    ap.add_argument("--head", default="HEAD", help="the change's head")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not (args.root and args.dossier):
        ap.error("--root and --dossier are required")
    if bool(args.no_fix_now) == bool(args.noticed_fixed):
        ap.error("give --no-fix-now or --noticed-fixed")
    if args.no_fix_now and args.round is None:
        ap.error("--no-fix-now needs --round")
    if args.noticed_fixed and not args.commit:
        ap.error("--noticed-fixed needs --commit")
    root = os.path.abspath(args.root)
    try:
        text = dossier_edit.read_as_written(args.dossier)
        log = dossier_edit.build_log_text(dossier_edit.split_front_matter(text)[1])
        if args.no_fix_now:
            lines = no_fix_lines(root, log, args.no_fix_now, args.round, args.kind or "")
        else:
            lines = fixed_lines(root, text, log, args.noticed_fixed, args.commit, args.round, args.base or "", args.head)
    except (OSError, ValueError, dossier_edit.WorktreeGone) as err:
        print("noticed_log: %s" % err, file=sys.stderr)
        return 2
    if not lines:
        return 0
    print("\n".join(lines))
    status = dossier_edit.log_or_say(args.dossier, lines)
    print(status)
    return 2 if "not written" in status else 0


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, said: object = "") -> None:
        if not ok:
            bad.append("%s: %r" % (name, said))

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "api"))
        os.makedirs(os.path.join(repo, "web"))

        def run_git(*a: str) -> str:
            return subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                  capture_output=True, check=True, text=True).stdout.strip()

        def commit(rels: dict[str, str], subject: str) -> str:
            for rel, text in rels.items():
                with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                    fh.write(text)
            run_git("add", "-A")
            run_git("commit", "-q", "-m", subject)
            return run_git("rev-parse", "HEAD")

        run_git("init", "-q")
        base = commit({"api/auth.ts": "a\n", "index.ts": "a\n", "web/index.ts": "a\n"}, "base")
        commit({"api/store.ts": "b\n"}, "change")
        fix = commit({"api/auth.ts": "c\n", "api/store.ts": "d\n", "web/index.ts": "e\n"}, "fix(auth): refuse the call")
        dossier = os.path.join(tmp, "W-001.md")
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-001\nbaseline_commit: %s\n---\n# t\n\n## Build log\n\n"
                     "- NOTICED: api/auth.ts:12 — latent-bug — the call is not refused (P1)\n"
                     "- NOTICED: api/store.ts:4 — bug — CR-reuse-1 (r1) the row is lost\n"
                     "- NOTICED: api/store.ts:40 — duplication — two compares, follows from CR-reuse-1\n"
                     "- NOTICED: api/store.ts:80 — bug — CR-reuse-3 (r1) one thing\n"
                     "- NOTICED: api/store.ts:80 — race — another thing\n"
                     "- NOTICED: api/store.ts:90 — naming — CR-reuse-4 (r1) a (also CR-reuse-5 (r1))\n"
                     "- NOTICED: index.ts:3 — bug — the root index\n"
                     "- r1 design: CR-design-201 one way — api/store.ts:9 [cat: duplication] — accepted follow-up\n" % base)

        def call(*a: str) -> tuple[int, str]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                rc = main(["--root", repo, "--dossier", dossier, *a])
            return rc, out.getvalue()

        def logged() -> str:
            with open(dossier, encoding="utf-8") as fh:
                return fh.read()

        short = run_git("rev-parse", "--short=10", fix)
        rc, out = call("--noticed-fixed", "api/auth.ts:13", "--commit", fix[:12])
        line = "NOTICED-FIXED: api/auth.ts:12 — %s fix(auth): refuse the call" % short
        check("--noticed-fixed writes the key of the place, the commit and its subject", rc == 0 and "- " + line in logged(), out)
        check("the line it writes is one the gate reads", bool(fact_gate.FIXED.match(line)))
        call("--noticed-fixed", "api/auth.ts:12", "--commit", fix)
        check("twice writes the line once", logged().count("NOTICED-FIXED:") == 1, logged())
        before = logged()
        rc, out = call("--noticed-fixed", "index.ts:3", "--commit", fix)
        check("a commit to another file of the same name closes nothing",
              rc == 2 and "does not change index.ts" in out and logged() == before, out)
        rc, out = call("--noticed-fixed", "api/auth.ts:12", "--commit", base)
        check("a commit that is not in the change is refused", rc == 2 and "not in this change" in out and logged() == before, out)
        rc, out = call("--noticed-fixed", "api/none.ts:1", "--commit", fix)
        check("a place no line names is refused with the keys", rc == 2 and "api/auth.ts:12" in out, out)
        rc, out = call("--noticed-fixed", "CR-reuse-1", "--commit", fix)
        check("an id needs its round", rc == 2 and "give --round" in out and logged() == before, out)
        rc, out = call("--noticed-fixed", "CR-reuse-1", "--round", "2", "--commit", fix)
        check("the id of another round names no line", rc == 2 and "names no" in out and logged() == before, out)
        rc, out = call("--noticed-fixed", "CR-reuse-3", "--round", "1", "--commit", fix)
        check("an id whose place holds another finding is refused", rc == 2 and "another thing" in out and logged() == before, out)
        rc, out = call("--noticed-fixed", "CR-reuse-1", "--round", "1", "--commit", fix)
        check("an id closes the line it starts, not one that mentions it",
              rc == 0 and "NOTICED-FIXED: api/store.ts:4 — " in logged() and "NOTICED-FIXED: api/store.ts:40" not in logged(), out)
        rc, out = call("--noticed-fixed", "CR-reuse-5", "--round", "1", "--commit", fix)
        check("an id of the (also …) list names its line", rc == 0 and "NOTICED-FIXED: api/store.ts:90 — " in logged(), out)

        reviews = os.path.join(repo, ".agent-staging", "reviews")
        os.makedirs(reviews)
        for round_no, location in ((1, "`api/store.ts:9`"), (2, "api/auth.ts:2")):
            with open(os.path.join(reviews, "r%d_design_s2.md" % round_no), "w", encoding="utf-8") as fh:
                fh.write("## CR-1: One way to compare in round %d\n- Location: %s\n- Severity: should-fix\n\n"
                         "## CR-2: no file named\n- Location: the screen\n" % (round_no, location))
        rc, out = call("--no-fix-now", "CR-design-201", "--round", "1")
        check("--no-fix-now writes the line from the kept document, with the round and the ledger kind",
              rc == 0 and "- NOTICED: api/store.ts:9 — duplication — CR-design-201 (r1) One way to compare in round 1" in logged(), out)
        rc, out = call("--no-fix-now", "CR-design-201", "--round", "1", "--kind", "architecture")
        check("twice in one round writes one line", rc == 0 and "already noted" in out and logged().count("(r1) One way") == 1, out)
        rc, out = call("--no-fix-now", "CR-design-201", "--round", "2")
        check("the same id in a later round is another request, and its kind is not taken from round 1",
              rc == 0 and "- NOTICED: api/auth.ts:2 — bug — CR-design-201 (r2) One way to compare in round 2" in logged(), out)
        before = logged()
        rc, out = call("--no-fix-now", "CR-design-202", "--round", "1")
        check("a Location with no file path is refused", rc == 2 and "no file path" in out and logged() == before, out)
        rc, out = call("--no-fix-now", "CR-design-9", "--round", "1")
        check("an id no kept document holds is refused", rc == 2 and "no document" in out, out)
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                main(["--root", repo, "--dossier", dossier, "--no-fix-now", "CR-design-201"])
                check("--round is required", False)
            except SystemExit as err:
                check("--round is required", err.code == 2)
    for b in bad:
        print("FAIL  " + b)
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
