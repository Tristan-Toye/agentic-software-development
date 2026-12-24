#!/usr/bin/env python3
"""Check that a findings round of /fix-pr-comments is closed, and keep its record in the main checkout.

Fixes made with no record per finding came back: some were incomplete or wrong, and one was
never applied. So the round writes two markdown tables and this script holds it on them.

    findings list    | id | location | finding | triage |
    closure report   | id | outcome | test | verdict |

The round is open while a finding has no row, a row says `not closed` or `fix wrong`, or a
`fixed` row has no `closed` verdict. A row also needs:

    outcome   `fixed <commit>`, `answered: <reason>` or `escalated: <question id>`
    test      the test that shows the finding, or `none: <why>`
    verdict   the reviewer's `closed`, `not closed` or `fix wrong`; `-` for a row with no fix

A cell holds a `|` as `\\|`.

# Usage

    findings_closure.py --list FILE --report FILE [--root R --dossier ID]
    findings_closure.py --selftest

With `--root` and `--dossier`, both files are first copied to
`<main checkout>/.discovery/reviews/<ID>/owner/`, whatever the check then says. First
every place a findings round writes into the main checkout is added to
`.git/info/exclude`, so the record stays on this machine; when that cannot be written,
nothing is copied (exit 2).

Exit codes: 0 closed; 1 open, one `OPEN` line per problem; 2 unusable input.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dossier_edit  # noqa: E402
import repo_profile  # noqa: E402

OUTCOME = re.compile(r"fixed [0-9a-f]{7,40}(?:[ ,]+[0-9a-f]{7,40})*|answered: \S.*|escalated: \S*Q\d+")
TEST_NONE = re.compile(r"none\b(?!: \S)")
VERDICTS = ("closed", "not closed", "fix wrong", "-")
# the record, the screenshots of the round and the findings files the dashboard's chat writes
EXCLUDE_LINES = (".discovery/reviews/", ".discovery/proofs/", ".agent-staging/findings/")


def rows(text: str, columns: tuple[str, ...]) -> list[dict[str, str]]:
    """The rows of the first table whose header starts with `id` and holds every name of COLUMNS. A table line after a
    gap still counts: no row is dropped unseen."""
    header: list[str] = []
    out: list[dict[str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)[1:-1]]
        if not header:
            names = [c.lower() for c in cells]
            if names[:1] == ["id"] and all(c in names for c in columns):
                header = names
        elif not all(re.fullmatch(r":?-+:?", c) for c in cells) and [c.lower() for c in cells] != header:
            out.append({name: (cells[i] if i < len(cells) else "").strip("`*") for i, name in enumerate(header)})
    if not header:
        raise ValueError("no table with the columns " + ", ".join(("id",) + columns))
    return out


def problems(list_text: str, report_text: str) -> tuple[list[str], int]:
    """(one line per problem, the number of findings)."""
    listed = [r["id"] for r in rows(list_text, ("location", "finding"))]
    names = {i.lower(): i for i in listed}   # an id in another case is the same finding
    findings = [names[i.lower()] for i in listed]
    if not findings:
        raise ValueError("the findings list has no row")
    out = [f"{i}: listed twice" for i in sorted({i for i in findings if findings.count(i) > 1})]
    report: dict[str, list[dict[str, str]]] = {}
    for row in rows(report_text, ("outcome", "test", "verdict")):
        report.setdefault(names.get(row["id"].lower(), row["id"]), []).append(row)
    out += [f"{i}: in the report, not in the list" for i in report if i not in findings]
    for fid in dict.fromkeys(findings):
        got = report.get(fid, [])
        if len(got) != 1:
            out.append(f"{fid}: {'no row' if not got else 'more than one row'}")
            continue
        row, verdict = got[0], got[0]["verdict"].lower()
        if not OUTCOME.fullmatch(row["outcome"]):
            out.append(f"{fid}: outcome is not `fixed <commit>`, `answered: <reason>` or `escalated: <question id>`")
        if not row["test"] or row["test"] == "-" or TEST_NONE.match(row["test"]):
            out.append(f"{fid}: name the test, or `none: <why>`")
        if verdict not in VERDICTS:
            out.append(f"{fid}: verdict is not one of {', '.join(VERDICTS)}")
        elif verdict in ("not closed", "fix wrong"):
            out.append(f"{fid}: {verdict}")
        elif row["outcome"].startswith("fixed") and verdict != "closed":
            out.append(f"{fid}: fixed, with no `closed` verdict from the review")
    return out, len(set(findings))


def keep(root: str, dossier: str, paths: list[str]) -> str:
    """Copy PATHS to the main checkout's `.discovery/reviews/<ID>/owner/`, git-excluded."""
    top = repo_profile.main_checkout(root)
    folder = os.path.join(top, ".discovery", "reviews", dossier, "owner")
    os.makedirs(folder, exist_ok=True)
    for line in EXCLUDE_LINES:
        why = dossier_edit._exclude(top, line)
        if why:
            raise OSError(f"the record is not copied, git would see it: {why}")
    for path in paths:
        dest = os.path.join(folder, os.path.basename(path))
        if os.path.realpath(path) != os.path.realpath(dest):
            shutil.copyfile(path, dest)
    return folder


def selftest() -> int:
    failures = []

    def ok(name, cond, detail=""):
        print(("ok   " if cond else "FAIL ") + name + ("" if cond else f" — {detail}"))
        if not cond:
            failures.append(name)

    listed = ("# Findings\n\n| id | location | finding | triage |\n|---|---|---|---|\n"
              "| D1 | src/a.py:4 | a \\| b is dropped | fix |\n| CR-3 | Settings screen | wrong label | answer |\n")
    head = "| id | outcome | test | verdict |\n|:--|---|---|--:|\n"
    good = head + ("| D1 | fixed 1a2b3c4 | tests/test_a.py::test_pipe | closed |\n"
                   "| CR-3 | answered: the label is in the design | none: text only | - |\n")

    def lines(report, source=listed):
        return problems(source, report)[0]

    ok("a closed round", problems(listed, good) == ([], 2), str(problems(listed, good)))
    ok("a finding with no row", lines(head + good.splitlines()[2] + "\n") == ["CR-3: no row"])
    ok("not closed", lines(good.replace("| closed |", "| not closed |")) == ["D1: not closed"])
    ok("fix wrong, also on an escalated row",
       lines(good.replace("fixed 1a2b3c4", "escalated: app.W-001.Q2").replace("| closed |", "| fix wrong |")) == ["D1: fix wrong"])
    ok("a fix the review did not judge", lines(good.replace("| closed |", "| - |")) == ["D1: fixed, with no `closed` verdict from the review"])
    ok("an escalation from triage is a row",
       lines(good.replace("answered: the label is in the design", "escalated: app.W-001.Q1")) == [])
    ok("an outcome with no commit", len(lines(good.replace("fixed 1a2b3c4", "fixed"))) == 1)
    ok("a test cell that says none with no reason", lines(good.replace("none: text only", "none")) == ["CR-3: name the test, or `none: <why>`"])
    ok("a row the list does not have", lines(good + "| X-1 | answered: x | none: y | - |\n") == ["X-1: in the report, not in the list"])
    ok("two rows for one finding", "D1: more than one row" in lines(good + good.splitlines()[2] + "\n"))
    ok("an id listed twice", "D1: listed twice" in lines(good, listed + "| D1 | src/b.py:1 | again | fix |\n"))
    ok("an id in another case is the same finding", lines(good.replace("| D1 |", "| **d1** |")) == [])
    ok("a row after a gap still counts", lines(good, listed + "\nmore:\n\n| D9 | src/c.py:2 | late | fix |\n") == ["D9: no row"])
    for name, source, report in (("a report with no table", listed, "nothing"), ("an empty list", head.replace("outcome | test | verdict", "location | finding | triage"), good)):
        try:
            problems(source, report)
            ok(name, False, "no error")
        except ValueError:
            ok(name, True)

    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "init", "-q", tmp], check=True)
        paths = [os.path.join(tmp, "list.md"), os.path.join(tmp, "closure.md")]
        for path, text in zip(paths, (listed, good)):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        argv = ["--list", paths[0], "--report", paths[1], "--root", tmp, "--dossier", "W-001"]
        ok("main: closed exits 0", main(argv) == 0)
        folder = os.path.join(tmp, ".discovery", "reviews", "W-001", "owner")
        ok("main: both files are copied", sorted(os.listdir(folder)) == ["closure.md", "list.md"])
        status = subprocess.run(["git", "-C", tmp, "status", "--porcelain", "-uall"], capture_output=True, text=True).stdout
        ok("the copy stays out of git", ".discovery" not in status, status)
        with open(paths[1], "w", encoding="utf-8") as fh:
            fh.write(head)
        ok("main: open exits 1", main(argv) == 1)
        with open(os.path.join(folder, "closure.md"), encoding="utf-8") as fh:
            ok("an open round is copied too", fh.read() == head)
        ok("main: unusable input exits 2", main(["--list", paths[0], "--report", os.path.join(tmp, "no.md")]) == 2)
        exclude = os.path.join(tmp, ".git", "info", "exclude")
        os.remove(exclude)
        os.mkdir(exclude)   # cannot be written
        shutil.rmtree(folder)
        ok("main: no exclude entry, nothing copied, exit 2", main(argv) == 2 and not os.listdir(folder))

    print(f"findings_closure selftest: {'OK' if not failures else 'FAILED ' + ', '.join(failures)}")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--list", dest="listed", help="the findings list")
    ap.add_argument("--report", help="the closure report")
    ap.add_argument("--root", help="a checkout of the repository: copy both files to its main checkout")
    ap.add_argument("--dossier", help="the dossier ID, with --root")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.listed or not a.report or bool(a.root) != bool(a.dossier):
        ap.print_usage(sys.stderr)
        return 2
    try:
        with open(a.listed, encoding="utf-8") as fh:
            list_text = fh.read()
        with open(a.report, encoding="utf-8") as fh:
            report_text = fh.read()
        if a.root:
            print("kept in " + keep(a.root, a.dossier, [a.listed, a.report]))
        found, count = problems(list_text, report_text)
    except (OSError, ValueError) as err:
        print(f"findings_closure: {err}", file=sys.stderr)
        return 2
    for line in found:
        print("OPEN " + line)
    print(f"CLOSURE: {count} finding(s), {'closed' if not found else f'{len(found)} open line(s)'}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
