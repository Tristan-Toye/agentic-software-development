#!/usr/bin/env python3
"""Propose which change requests of a review round are one problem, record their rulings and write the fix document.

The passes of a round overlap by design, so several of them file the same place. This script reads the documents the
round keeps (`<root>/.agent-staging/reviews/r<N>_<lens>[_s<K>][_rest].md`, written by `workflows/phase7-review.js`)
and groups the `CR-n`, `DEFECT-n` and `OBJECTION-n` sections that name the same file and start at most NEAR lines after
the group's first member. A group is a proposal: two problems can lie at one place, so nothing is ruled for a whole
group unless the command names its members. Every section is listed with its ledger id.

# Usage

    review_groups.py --root X --round N [--dossier D]            # the groups
    review_groups.py --root X --round N --dossier D --rule ID --as blocker|follow-up|escalate --cat SLUG
    review_groups.py --root X --round N --dossier D --rule ID --members ID[=SLUG],... --as ... --cat SLUG
    review_groups.py --root X --round N --dossier D --rule ID --as demoted --why "below the bar: ..." --cat SLUG
    review_groups.py --root X --round 1 --dossier D --fix-doc OUT
    review_groups.py --selftest

`--rule ID` rules ID alone. `--members` names further requests of ID's group that are the same problem, each with its
own kind when `=SLUG` differs from `--cat`. One ledger line per request goes to the Build log; a request whose section
lacks a field is written as demoted. For `follow-up` and `escalate` each request also gets its own `NOTICED:` line. A
request that the round's log already rules is left alone (change a ruling with a `retriaged` line). An objection is
never ruled here. A DEFECT is ruled only by its own command, and as a blocker only once the log says it is proven.

`--fix-doc OUT` writes the fix implementer's document from the round-1 ledger: every request whose newest ruling is
`blocker`, one section each. A request with no ruling is refused, so none is left out unseen. Requests of the `tests`
pass are named and left out: they go to a test author. With no blocker it says so and removes the document this
command wrote earlier. A later round answers earlier requests, which its documents do not hold: build that round's
document with `check_crs.py --drop`.

Exit codes: 0 done; 2 unusable input (no documents, an unknown or refused id, a request with no ruling).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import sys
import tempfile

import check_crs
import dossier_edit
import noticed_log

# How many lines after a group's first member another may start: in a hand-judged set of recorded rounds, 8 lines caught
# more of the duplicate pairs than 0, 3 or 5 and joined no more different problems, and 10 and above did.
NEAR = 8
DOCUMENT = re.compile(r"r(\d+)_([a-z]+)((?:_[\w.-]+)*)\.md")
NOT_LENSES = ("facts", "closeout", "fix", "amend")
PLACE = re.compile(r"`?([^\s`:,;]+):(\d+)(?:[-–](\d+))?")
RULED = re.compile(r"^\s*-?\s*r(\d+) [a-z]+:\s+((?:CR|DEFECT)-[a-z]+-\d+)\b(.*)$")
RULING = re.compile(r"(?:accepted|retriaged|—)\s+(blocker|follow-up|escalate)\b|\b(demoted)\b|\b(not proven|refuted)\b")


def load(reviews: str, round_no: int, root: str) -> list[dict]:
    """One item per section of the round's kept documents, in ledger-id form; a follow-up section joins its request."""
    items: list[dict] = []
    for name in sorted(os.listdir(reviews) if os.path.isdir(reviews) else []):
        m = DOCUMENT.fullmatch(name)
        if not m or int(m.group(1)) != round_no or m.group(2) in NOT_LENSES:
            continue
        lens, extra = m.group(2), m.group(3).split("_")[1:]
        shard = next((int(p[1:]) for p in extra if re.fullmatch(r"s\d+", p)), 1)
        offset = (shard * 100 if shard > 1 else 0) + (50 if any(p.startswith("rest") for p in extra) else 0)
        with open(os.path.join(reviews, name), encoding="utf-8") as fh:
            text = fh.read()
        here: dict[str, dict] = {}
        for sid, start, end in check_crs.sections(text):
            body = text[start:end].rstrip() + "\n"
            kind, number = re.match(r"([A-Z]+)-(\d+)", sid).groups()
            key = "%s-%s" % (kind, number)
            if sid.endswith("follow-up") and key in here:
                here[key]["body"] += "\n" + body
                continue
            round_part = "r%d-" % round_no if kind == "OBJECTION" and round_no > 1 else ""
            got = check_crs.fields(body)
            location = got.get("Location", "").replace("`", "")
            place = PLACE.search(location)
            path = ""
            if place:
                path = place.group(1)
                if root and os.path.isabs(path):
                    path = os.path.relpath(path, root)
                path = path[2:] if path.startswith("./") else path
            first = int(place.group(2)) if place else 0
            here[key] = {
                "id": "%s-%s-%s%d" % (kind, lens, round_part, offset + int(number)), "kind": kind, "lens": lens,
                "round": round_no, "path": path, "first": first, "last": int(place.group(3) or first) if place else 0,
                "location": location, "severity": (got.get("Severity", "").split() or ["-"])[0].strip("`*"),
                "claim": " ".join(body.split("\n", 1)[0].split(":", 1)[1].split()), "number": int(number),
                "path_of_document": os.path.join(reviews, name),
                "missing": check_crs.check(sid, body), "body": body, "document": name, "tests": got.get("Tests", ""),
            }
        items += here.values()
    return items


def group(items: list[dict]) -> list[list[dict]]:
    """The proposed groups, by file and first line; an item with no place is its own group, after the located ones."""
    located = sorted((i for i in items if i["path"]), key=lambda i: (i["path"], i["first"], i["last"], i["id"]))
    groups: list[list[dict]] = []
    for item in located:
        # measured from the first member, so a run of near places cannot chain into one group
        if groups and groups[-1][0]["path"] == item["path"] and item["first"] - groups[-1][0]["first"] <= NEAR:
            groups[-1].append(item)
        else:
            groups.append([item])
    return groups + [[i] for i in items if not i["path"]]


def severity_of(members: list[dict]) -> str:
    said = {m["severity"] for m in members}
    return next((s for s in ("blocking", "should-fix") if s in said), "-")


def place_of(members: list[dict]) -> str:
    if not members[0]["path"]:
        return "no location"
    first, last = min(m["first"] for m in members), max(m["last"] for m in members)
    return "%s:%d%s" % (members[0]["path"], first, "-%d" % last if last > first else "")


def show(groups: list[list[dict]], done: dict[str, str]) -> list[str]:
    lines = ["A group is a proposal: `--rule ID` rules ID alone; name with `--members` those that are the same problem."]
    for members in groups:
        lines.append("%s — %s — %d request%s" % (place_of(members), severity_of(members), len(members),
                                                 "" if len(members) == 1 else "s"))
        for m in members:
            note = " [objection: answered on its own]" if m["kind"] == "OBJECTION" else (
                " [missing: %s]" % ", ".join(m["missing"]) if m["missing"] else "")
            if m["id"] in done:
                note += " [ruled: %s]" % done[m["id"]]
            lines.append("  %s (%s, %s) %s — %s%s\n      %s" % (m["id"], m["lens"], m["severity"], m["location"] or "-",
                                                             m["claim"], note, m["path_of_document"]))
    lines.append("GROUPS: %d, REQUESTS: %d" % (len(groups), sum(map(len, groups))))
    return lines


def rulings(log: str, round_no: int) -> dict[str, str]:
    """The newest ruling of each request of ROUND_NO: blocker, follow-up, escalate, demoted or dropped. Ids start again
    in every round, so a line of another round says nothing."""
    out: dict[str, str] = {}
    for line in log.splitlines():
        m = RULED.match(line)
        said = RULING.findall(m.group(3)) if m and int(m.group(1)) == round_no else []
        if said:
            cls, demoted, dropped = said[-1]
            out[m.group(2)] = cls or demoted or "dropped"
    return out


def members_of(groups: list[list[dict]], rule: str, members: str, cat: str) -> list[tuple[dict, str]]:
    """(request, its kind) for RULE and each request `--members` names, all of one proposed group. Raises ValueError,
    so nothing is written, on an id that is unknown, held twice, an objection, outside the group or another's DEFECT."""
    by_id: dict[str, list[dict]] = {}
    for g in groups:
        for item in g:
            by_id.setdefault(item["id"], []).append(item)
    wanted = {rule: cat}
    for word in filter(None, (w.strip() for w in members.split(","))):
        ident, _, own = word.partition("=")
        wanted[ident.strip()] = own.strip() or cat
    for ident in wanted:
        if ident not in by_id:
            raise ValueError("no request %s in this round's documents" % ident)
        if len(by_id[ident]) > 1:
            raise ValueError("%s is held by %s: move the superseded document aside" % (
                ident, " and ".join(i["document"] for i in by_id[ident])))
        if by_id[ident][0]["kind"] == "OBJECTION":
            raise ValueError("%s is an objection: rule it on its own OBJECTION line, not here" % ident)
        if ident != rule and by_id[ident][0]["kind"] == "DEFECT":
            raise ValueError("%s is a DEFECT: prove it, then rule it with `--rule %s`" % (ident, ident))
    near = next(g for g in groups if any(i["id"] == rule for i in g))
    outside = [i for i in wanted if i not in {m["id"] for m in near}]
    if outside:
        raise ValueError("%s not in the group of %s: rule %s on its own" % (", ".join(outside), rule, ", ".join(outside)))
    return [(by_id[i][0], kind) for i, kind in wanted.items()]


def proven(log: str, item: dict) -> bool:
    return re.search(r"^\s*-?\s*r%d [a-z]+:\s+%s proven\b" % (item["round"], re.escape(item["id"])), log, re.M) is not None


def ruling_lines(chosen: list[tuple[dict, str]], ruling: str, why: str, log: str, done: dict[str, str]) -> list[str]:
    lines, aside = [], []
    noted = noticed_log.noted(log)
    for m, cat in chosen:
        if m["id"] in done:
            continue
        head = "r%d %s: %s %s — %s [cat: %s] — " % (
            m["round"], m["lens"], m["id"], m["claim"], "%s:%d" % (m["path"], m["first"]) if m["path"] else "no-location", cat)
        if m["missing"]:
            lines.append(head + "demoted (missing: %s)" % ", ".join(m["missing"]))
            continue
        if ruling == "demoted":
            lines.append(head + "demoted (%s)" % why)
            continue
        if ruling == "blocker" and m["kind"] == "DEFECT" and not proven(log, m):
            raise ValueError("%s is not proven: write its failing test and log `r%d %s: %s proven — <test> red on <sha>` "
                             "first" % (m["id"], m["round"], m["lens"], m["id"]))
        lines.append(head + "accepted " + ruling)
        if ruling != "blocker" and (m["id"], m["round"]) not in noted:
            if not m["path"]:
                raise ValueError("%s names no file: write its `NOTICED:` line yourself" % m["id"])
            aside.append(noticed_log.noticed_line("%s:%d" % (m["path"], m["first"]), cat, m["id"], m["round"], m["claim"]))
    return lines + aside


def marker(round_no: int) -> str:
    return "<!-- review_groups.py fix document, round %d -->" % round_no


def fix_document(groups: list[list[dict]], done: dict[str, str]) -> tuple[str, int, list[str], list[str]]:
    """(the document, its requests, the requests with no ruling, the blockers of the tests pass). One section per
    request, so `check_crs.py` reads it, and the requests of one group follow each other and name each other."""
    open_ids = [m["id"] for g in groups for m in g if m["kind"] != "OBJECTION" and m["id"] not in done]
    tests = [m["id"] for g in groups for m in g if m["lens"] == "tests" and done.get(m["id"]) == "blocker"]
    out, numbers = [], {"CR": 0, "DEFECT": 0}
    for members in groups:
        chosen = [m for m in members if done.get(m["id"]) == "blocker" and m["kind"] != "OBJECTION"
                  and m["lens"] != "tests"]
        for m in chosen:
            kind = m["kind"]
            numbers[kind] += 1
            sid = "%s-%d" % (kind, numbers[kind])
            old = "%s-%d" % (kind, m["number"])
            others = ", ".join(o["id"] for o in chosen if o is not m)
            body = m["body"].split("\n", 1)[1]
            body = re.sub(r"^## %s follow-up:" % old, "## %s follow-up:" % sid, body, flags=re.M)
            body = re.sub(r"^(- Answers:[ \t]*`?)%s\b" % old, lambda a: a.group(1) + sid, body, flags=re.M)
            out.append("## %s: %s (%s%s)\n%s" % (sid, m["claim"], m["id"],
                                               "; same place as %s: read them together" % others if others else "", body))
    return "\n".join(out), len(out), open_ids, tests


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="review_groups.py", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--root", help="the build worktree")
    ap.add_argument("--round", type=int, help="the review round")
    ap.add_argument("--dossier", help="the live dossier: write the ledger lines, or read the rulings")
    ap.add_argument("--rule", metavar="ID", help="rule this ledger id")
    ap.add_argument("--members", metavar="ID[=SLUG],...", default="",
                    help="with --rule: further requests of its group that are the same problem")
    ap.add_argument("--as", dest="ruling", choices=("blocker", "follow-up", "escalate", "demoted"))
    ap.add_argument("--cat", help="the kind of finding, for the ledger line")
    ap.add_argument("--why", help="with --as demoted: the missing evidence")
    ap.add_argument("--fix-doc", metavar="OUT", help="round 1: write the blockers of the ledger, one section each")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or args.round is None:
        ap.error("--root and --round are required")
    if args.rule and not (args.dossier and args.ruling and args.cat):
        ap.error("--rule needs --dossier, --as and --cat")
    if args.ruling == "demoted" and not args.why:
        ap.error("--as demoted needs --why")
    if args.fix_doc and not args.dossier:
        ap.error("--fix-doc needs --dossier")
    if args.members and not args.rule:
        ap.error("--members needs --rule")
    root = os.path.abspath(args.root)
    reviews = os.path.join(root, ".agent-staging", "reviews")
    try:
        if args.fix_doc and args.round != 1:
            raise ValueError("round %d answers earlier requests, which its documents do not hold: write the fix document "
                             "with `check_crs.py <document> --drop <ids> --out %s`" % (args.round, args.fix_doc))
        groups = group(load(reviews, args.round, root))
        if not groups:
            raise ValueError("no change requests of round %d in %s" % (args.round, reviews))
        log = ""
        if args.dossier:
            text = dossier_edit.read_as_written(args.dossier)
            log = dossier_edit.build_log_text(dossier_edit.split_front_matter(text)[1])
        done = rulings(log, args.round)
        if args.rule:
            chosen = members_of(groups, args.rule, args.members, args.cat.strip())
            lines = ruling_lines(chosen, args.ruling, " ".join((args.why or "").split()), log, done)
            for m, _cat in chosen:
                if m["id"] in done:
                    print("already ruled: %s (%s)" % (m["id"], done[m["id"]]))
            if not lines:
                return 0
            print("\n".join(lines))
            status = dossier_edit.log_or_say(args.dossier, lines)
            print(status)
            return 2 if "not written" in status else 0
        if args.fix_doc:
            text, sent, open_ids, tests = fix_document(groups, done)
            if open_ids:
                raise ValueError("no ruling yet for %s: rule each before the fix" % ", ".join(open_ids))
            if tests:
                print("LEFT-OUT (tests pass, for a test author): %s" % ", ".join(tests))
            if not sent:
                removed = ""
                if os.path.isfile(args.fix_doc):
                    with open(args.fix_doc, encoding="utf-8") as fh:
                        ours = fh.readline().rstrip("\n") == marker(args.round)
                    if ours:
                        os.remove(args.fix_doc)
                        removed = "; removed the earlier %s" % args.fix_doc
                    else:
                        removed = "; %s is not this command's document and is left alone" % args.fix_doc
                print("FIX-DOC: no blocker; there is no fix document" + removed)
                return 0
            with open(args.fix_doc, "w", encoding="utf-8") as fh:
                fh.write(marker(args.round) + "\n" + text)
            print("FIX-DOC: %d section(s) -> %s" % (sent, args.fix_doc))
            return 0
    except (OSError, ValueError, dossier_edit.WorktreeGone, dossier_edit.Refused) as err:
        print("review_groups: %s" % err, file=sys.stderr)
        return 2
    print("\n".join(show(groups, done)))
    return 0


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, said: object = "") -> None:
        if not ok:
            bad.append("%s: %r" % (name, said))

    def section(sid: str, claim: str, location: str, severity: str = "should-fix", extra: str = "") -> str:
        return ("## %s: %s\n- Location: %s\n- Observed: o\n- Required: r\n- Behaviour held fixed: b\n- Rule: x\n"
                "- Severity: %s\n- Siblings: none (searched: src)\n%s\n" % (sid, claim, location, severity, extra))

    def run(argv: list[str]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = main(argv)
        return rc, out.getvalue()

    long = "use the retry helper " + "y" * 300 + " END"
    defect = ("## DEFECT-1: the promise breaks\n- Location: src/a.py:12\n- Contract: c\n- Input: i\n- Observed: o\n"
              "- Expected: e\n- Siblings: none (searched: src)\n- Severity: blocking\n")
    with tempfile.TemporaryDirectory() as root:
        reviews = os.path.join(root, ".agent-staging", "reviews")
        os.makedirs(reviews)
        docs = {
            "r1_defects_s2.md": section("CR-1", "bound the retry", "src/a.py:10", "blocking", "- Tests: tests/a_test.py\n")
            + section("CR-2", "far away", "src/a.py:40") + section("CR-3", "same line, other file", "src/b.py:10") + defect,
            "r1_reuse.md": section("CR-1", long, "`%s/src/a.py:18-20`" % root)
            + "## CR-1 follow-up: the helper too\n- Answers: CR-1\n- Location: src/a.py:19\n\n"
            + section("CR-2", "no place", "the screen"),
            "r1_journey.md": section("CR-1", "starts too far from the first member", "src/a.py:19")
            + "## OBJECTION-1: the member is wrong\n- Location: src/a.py:11\n- Severity: blocking\n",
            "r1_tests.md": section("CR-1", "a flaky wait", "src/t.py:1"),
            "r1_facts.md": section("CR-1", "a measured fact", "src/a.py:10"),
            "r2_defects_s2.md": section("CR-1", "a later round", "src/a.py:10"),
        }
        for name, text in docs.items():
            with open(os.path.join(reviews, name), "w", encoding="utf-8") as fh:
                fh.write(text)
        dossier = os.path.join(root, "W-1.md")
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n## Build log\n\n- first\n")

        def logged() -> str:
            with open(dossier, encoding="utf-8") as fh:
                return fh.read()

        def add(*lines: str) -> None:
            dossier_edit.log_lines(dossier, list(lines))

        groups = group(load(reviews, 1, root))
        ids = [[m["id"] for m in g] for g in groups]
        check("a group reaches NEAR lines from its first member and no chain goes further",
              ids == [["CR-defects-201", "OBJECTION-journey-1", "DEFECT-defects-201", "CR-reuse-1"], ["CR-journey-1"],
                      ["CR-defects-202"], ["CR-defects-203"], ["CR-tests-1"], ["CR-reuse-2"]], ids)
        check("a group is as severe as its worst member", severity_of(groups[0]) == "blocking")
        listed = run(["--root", root, "--round", "1"])[1]
        check("the listing shows each member whole, with its document, and marks what is missing",
              all(i in listed for g in ids for i in g) and "GROUPS: 6, REQUESTS: 9" in listed and long in listed
              and os.path.join(reviews, "r1_reuse.md") in listed
              and "CR-reuse-2 (reuse, should-fix) the screen — no place [missing: Location (path:line)]" in listed, listed)
        base = ["--root", root, "--round", "1", "--dossier", dossier]
        fix = os.path.join(root, "fix.md")
        rc, said = run(base + ["--fix-doc", fix])
        check("a fix document is refused while a request has no ruling", rc == 2 and "CR-defects-202" in said, said)
        before = logged()
        for name, argv in (("an objection id is refused", ["--rule", "OBJECTION-journey-1"]),
                           ("an objection is no member", ["--rule", "CR-defects-201", "--members", "OBJECTION-journey-1"]),
                           ("another's DEFECT is no member", ["--rule", "CR-defects-201", "--members", "DEFECT-defects-201"]),
                           ("a request of another group is no member", ["--rule", "CR-defects-201", "--members", "CR-journey-1"]),
                           ("an unproven DEFECT is no blocker", ["--rule", "DEFECT-defects-201"])):
            rc, said = run(base + argv + ["--as", "blocker", "--cat", "x"])
            check(name + ", and nothing is written", rc == 2 and logged() == before, said)
        rc, said = run(base + ["--rule", "CR-defects-201", "--as", "blocker", "--cat", "unbounded-retry"])
        check("--rule rules its id alone",
              rc == 0 and said.count("accepted blocker") == 1 and "CR-reuse-1" not in said
              and "r1 defects: CR-defects-201 bound the retry — src/a.py:10 [cat: unbounded-retry] — accepted blocker" in said, said)
        add("r1 defects: DEFECT-defects-201 proven — tests/p.py red on abc1234")
        rc, said = run(base + ["--rule", "DEFECT-defects-201", "--as", "blocker", "--cat", "bug"])
        check("a proven DEFECT is ruled by its own command", rc == 0 and said.count("accepted blocker") == 1, said)
        rc, said = run(base + ["--rule", "CR-reuse-1", "--members", "CR-defects-201", "--as", "demoted", "--why", "w", "--cat", "x"])
        check("a ruled request is left alone", rc == 0 and "already ruled: CR-defects-201 (blocker)" in said
              and said.count("demoted (w)") == 1, said)
        rc, said = run(base + ["--rule", "CR-defects-202", "--as", "follow-up", "--cat", "size"])
        rc, said2 = run(base + ["--rule", "CR-journey-1", "--as", "escalate", "--cat", "race"])
        check("each follow-up and escalation writes its own NOTICED line",
              "NOTICED: src/a.py:40 — size — CR-defects-202 (r1) far away" in said
              and "NOTICED: src/a.py:19 — race — CR-journey-1 (r1) starts too far" in said2, said + said2)
        rc, said = run(base + ["--rule", "CR-defects-203", "--as", "blocker", "--cat", "x"])
        run(base + ["--rule", "CR-reuse-2", "--as", "blocker", "--cat", "naming"])
        run(base + ["--rule", "CR-tests-1", "--as", "blocker", "--cat", "flake"])
        check("a request that lacks a field is written demoted",
              "[cat: naming] — demoted (missing: Location (path:line))" in logged(), logged())
        second = ["--root", root, "--round", "2", "--dossier", dossier]
        rc, said = run(second + ["--rule", "CR-defects-201", "--as", "follow-up", "--cat", "x"])
        check("the same id in a later round is another request: not already ruled, and noted again",
              rc == 0 and "already ruled" not in said and "CR-defects-201 (r2) a later round" in said, said)
        rc, said = run(second + ["--fix-doc", fix])
        check("a later round's fix document is left to check_crs --drop", rc == 2 and "--drop" in said, said)
        import fact_gate
        log = logged()
        check("the gate reads the ledger lines and holds no follow-up as untracked",
              fact_gate.set_aside_items(log, {i["key"] for part in fact_gate.noticed_items(log, set())[:2] for i in part}) == [],
              log)
        rc, said = run(base + ["--fix-doc", fix])
        with open(fix, encoding="utf-8") as fh:
            doc = fh.read()
        check("the fix document holds each blocker once as a section check_crs reads, and leaves tests out",
              rc == 0 and [sid for sid, _, _ in check_crs.sections(doc)] == ["CR-1", "DEFECT-1", "CR-2"]
              and "CRS: 2 ok, 0 demoted; DEFECTS: 1 to prove" in check_crs.summary_lines(doc)[-1]
              and "## CR-1: bound the retry (CR-defects-201; same place as DEFECT-defects-201: read them together)\n" in doc
              and "LEFT-OUT (tests pass, for a test author): CR-tests-1" in said, (said, doc, check_crs.summary_lines(doc)))
        add("r1 defects: CR-defects-201 retriaged follow-up — budget", "r1 defects: DEFECT-defects-201 retriaged escalate — b",
            "r2 defects: CR-defects-203 retriaged blocker — another round")
        rc, said = run(base + ["--fix-doc", fix])
        with open(fix, encoding="utf-8") as fh:
            doc = fh.read()
        check("the newest ruling of the round counts", [sid for sid, _, _ in check_crs.sections(doc)] == ["CR-1"]
              and "same line, other file (CR-defects-203)" in doc, doc)
        add("r1 defects: CR-defects-203 retriaged follow-up — budget")
        rc, said = run(base + ["--fix-doc", fix])
        check("with no blocker the document this command wrote goes", rc == 0 and "no fix document" in said
              and not os.path.exists(fix), said)
        with open(fix, "w", encoding="utf-8") as fh:
            fh.write("by hand\n")
        run(base + ["--fix-doc", fix])
        check("and another's file stays", os.path.exists(fix))
    for b in bad:
        print("FAIL  " + b)
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
