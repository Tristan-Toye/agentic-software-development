#!/usr/bin/env python3
"""Group a review round's change requests by place, so each place is ruled once and sent to a fix once.

The passes of a round overlap by design, so several of them file the same place. This script reads the documents the
round keeps (`<reviews>/r<N>_<lens>[_s<K>][_rest].md`, written by `workflows/phase7-review.js`) and groups the
`CR-n`, `DEFECT-n` and `OBJECTION-n` sections that name the same file at lines at most NEAR apart, directly or
through another member. Sections of different files are never grouped, a section with no `path:line` stays alone, and
every section is listed with its ledger id. A member that is another problem at the same place is ruled apart with
`--members`.

# Usage

    review_groups.py --root X --round N                          # the groups
    review_groups.py --root X --round N --dossier D --rule ID --as blocker|follow-up|escalate --cat SLUG
    review_groups.py --root X --round N --dossier D --rule ID --as demoted --why "below the bar: ..." --cat SLUG
    review_groups.py --root X --round N --dossier D --fix-doc OUT
    review_groups.py --selftest

`--rule ID` rules the whole group that holds ID; `--members ID,ID` rules exactly those instead (a group to split).
It writes one ledger line per member to the Build log; a member whose section lacks a field is written as demoted.
For `follow-up` and `escalate` it also writes one `NOTICED:` line that names every member. A member that the log
already rules is left alone (change a ruling with a `retriaged` line). Objections are listed and never ruled here.

`--fix-doc OUT` writes the fix implementer's document from the ledger: every request whose newest ruling is
`blocker`, one section per group. A request with no ruling is refused, so none is left out unseen. Requests of the
`tests` pass are named and left out: they go to a test author.

`--reviews DIR` overrides `<root>/.agent-staging/reviews`.

Exit codes: 0 done; 2 unusable input (no documents, an unknown id, a request with no ruling).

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

# How far apart two places of one file may lie and still be one group: in a hand-judged set of recorded rounds, 8
# lines caught more of the duplicate pairs than 0, 3 or 5 and joined no more different problems, and 10 and above did.
NEAR = 8
DOCUMENT = re.compile(r"r(\d+)_([a-z]+)((?:_[\w.-]+)*)\.md")
NOT_LENSES = ("facts", "closeout", "fix", "amend")
PLACE = re.compile(r"`?([^\s`:,;]+):(\d+)(?:[-–](\d+))?")
RULED = re.compile(r"^\s*-?\s*r\d+ [a-z]+:\s+((?:CR|DEFECT)-[a-z]+-\d+)\b(.*)$")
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
                "claim": " ".join(body.split("\n", 1)[0].split(":", 1)[1].split()),
                "missing": check_crs.check(sid, body), "body": body, "document": name, "tests": got.get("Tests", ""),
            }
        items += here.values()
    return items


def group(items: list[dict]) -> list[list[dict]]:
    """The groups, by file and first line; an item with no place is its own group, after the located ones."""
    located = sorted((i for i in items if i["path"]), key=lambda i: (i["path"], i["first"], i["last"], i["id"]))
    groups: list[list[dict]] = []
    reach = 0
    for item in located:
        if groups and groups[-1][0]["path"] == item["path"] and item["first"] - reach <= NEAR:
            groups[-1].append(item)
            reach = max(reach, item["last"])
        else:
            groups.append([item])
            reach = item["last"]
    return groups + [[i] for i in items if not i["path"]]


def severity_of(members: list[dict]) -> str:
    said = {m["severity"] for m in members}
    return next((s for s in ("blocking", "should-fix") if s in said), "-")


def place_of(members: list[dict]) -> str:
    if not members[0]["path"]:
        return "no location"
    first, last = min(m["first"] for m in members), max(m["last"] for m in members)
    return "%s:%d%s" % (members[0]["path"], first, "-%d" % last if last > first else "")


def show(groups: list[list[dict]]) -> list[str]:
    lines = []
    for members in groups:
        lines.append("%s — %s — %d request%s" % (place_of(members), severity_of(members), len(members),
                                                 "" if len(members) == 1 else "s"))
        for m in members:
            note = " [objection: answered on its own]" if m["kind"] == "OBJECTION" else (
                " [missing: %s]" % ", ".join(m["missing"]) if m["missing"] else "")
            lines.append("  %s (%s, %s) %s — %s%s" % (m["id"], m["lens"], m["severity"], m["location"] or "-",
                                                    m["claim"][:200], note))
    lines.append("GROUPS: %d, REQUESTS: %d" % (len(groups), sum(map(len, groups))))
    return lines


def rulings(log: str) -> dict[str, str]:
    """The newest ruling of each request: blocker, follow-up, escalate, demoted or dropped."""
    out: dict[str, str] = {}
    for line in log.splitlines():
        m = RULED.match(line)
        said = RULING.findall(m.group(2)) if m else []
        if said:
            cls, demoted, dropped = said[-1]
            out[m.group(1)] = cls or demoted or "dropped"
    return out


def members_of(groups: list[list[dict]], rule: str, members: str) -> list[dict]:
    by_id: dict[str, list[dict]] = {}
    for g in groups:
        for item in g:
            by_id.setdefault(item["id"], []).append(item)
    wanted = [w.strip() for w in members.split(",") if w.strip()] or [rule]
    for ident in wanted:
        if ident not in by_id:
            raise ValueError("no request %s in this round's documents" % ident)
        if len(by_id[ident]) > 1:
            raise ValueError("%s is held by %s: move the superseded document aside" % (
                ident, " and ".join(i["document"] for i in by_id[ident])))
    if members:
        return [by_id[w][0] for w in wanted]
    return next(g for g in groups if any(i["id"] == rule for i in g))


def ruling_lines(chosen: list[dict], ruling: str, cat: str, why: str, done: dict[str, str]) -> list[str]:
    lines, aside = [], []
    for m in chosen:
        if m["kind"] == "OBJECTION" or m["id"] in done:
            continue
        head = "r%d %s: %s %s — %s [cat: %s] — " % (
            m["round"], m["lens"], m["id"], m["claim"], "%s:%d" % (m["path"], m["first"]) if m["path"] else "no-location", cat)
        if m["missing"]:
            lines.append(head + "demoted (missing: %s)" % ", ".join(m["missing"]))
        elif ruling == "demoted":
            lines.append(head + "demoted (%s)" % why)
        else:
            lines.append(head + "accepted " + ruling)
            if ruling != "blocker":
                aside.append(m)
    if aside:
        first = aside[0]
        also = " (also %s)" % ", ".join(m["id"] for m in aside[1:]) if aside[1:] else ""
        lines.append("NOTICED: %s — %s — %s %s%s" % (
            "%s:%d" % (first["path"], first["first"]) if first["path"] else "no-location", cat, first["id"],
            first["claim"][:300], also))
    return lines


def fix_document(groups: list[list[dict]], done: dict[str, str]) -> tuple[str, int, list[str], list[str]]:
    """(the document, its requests, the requests with no ruling, the blockers of the tests pass)."""
    open_ids = [m["id"] for g in groups for m in g if m["kind"] != "OBJECTION" and m["id"] not in done]
    tests = [m["id"] for g in groups for m in g if m["lens"] == "tests" and done.get(m["id"]) == "blocker"]
    out, sent, numbers = [], 0, {"CR": 0, "DEFECT": 0}
    for members in groups:
        chosen = [m for m in members if done.get(m["id"]) == "blocker" and m["kind"] != "OBJECTION"
                  and m["lens"] != "tests"]
        if not chosen:
            continue
        kind = "DEFECT" if all(m["kind"] == "DEFECT" for m in chosen) else "CR"
        numbers[kind] += 1
        sent += len(chosen)
        head = "## %s-%d: " % (kind, numbers[kind])
        if len(chosen) == 1:
            body = chosen[0]["body"].split("\n", 1)[1]
            out.append("%s%s (%s)\n%s" % (head, chosen[0]["claim"], chosen[0]["id"], body))
            continue
        tests_paths = ", ".join(dict.fromkeys(m["tests"] for m in chosen if m["tests"]))
        parts = ["%sone place, %d requests: %s" % (head, len(chosen), ", ".join(m["id"] for m in chosen)),
                 "- Location: %s" % ", ".join(dict.fromkeys(
                     "%s:%d" % (m["path"], m["first"]) if m["path"] else m["location"] for m in chosen))]
        if tests_paths:
            parts.append("- Tests: " + tests_paths)
        parts.append("- Severity: %s" % severity_of(chosen))
        parts.append("- Fix: one change at this place that satisfies each request below.")
        for m in chosen:
            # indented, so the group's own fields above stay the section's fields
            body = "".join("  " + l if l.strip() else l for l in m["body"].splitlines(True)[1:])
            parts.append("\n### %s: %s\n%s" % (m["id"], m["claim"], body.rstrip()))
        out.append("\n".join(parts) + "\n")
    return "\n".join(out), sent, open_ids, tests


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="review_groups.py", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--root", help="the build worktree")
    ap.add_argument("--round", type=int, help="the review round")
    ap.add_argument("--reviews", help="the kept documents; default <root>/.agent-staging/reviews")
    ap.add_argument("--dossier", help="the live dossier: write the ledger lines, or read the rulings")
    ap.add_argument("--rule", metavar="ID", help="rule the group that holds this ledger id")
    ap.add_argument("--members", metavar="ID,ID", default="", help="with --rule: exactly these requests, to split a group")
    ap.add_argument("--as", dest="ruling", choices=("blocker", "follow-up", "escalate", "demoted"))
    ap.add_argument("--cat", help="the kind of finding, for the ledger line")
    ap.add_argument("--why", help="with --as demoted: the missing evidence")
    ap.add_argument("--fix-doc", metavar="OUT", help="write the blockers of the ledger, one section per group")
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
    root = os.path.abspath(args.root)
    reviews = args.reviews or os.path.join(root, ".agent-staging", "reviews")
    try:
        groups = group(load(reviews, args.round, root))
        if not groups:
            raise ValueError("no change requests of round %d in %s" % (args.round, reviews))
        done: dict[str, str] = {}
        if args.dossier:
            with open(args.dossier, encoding="utf-8") as fh:
                done = rulings(fh.read())
        if args.rule:
            chosen = members_of(groups, args.rule, args.members)
            lines = ruling_lines(chosen, args.ruling, args.cat.strip(), " ".join((args.why or "").split()), done)
            for m in chosen:
                if m["id"] in done:
                    print("already ruled: %s (%s)" % (m["id"], done[m["id"]]))
                elif m["kind"] == "OBJECTION":
                    print("not ruled here: %s is an objection" % m["id"])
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
                print("FIX-DOC: no blocker; nothing written")
                return 0
            with open(args.fix_doc, "w", encoding="utf-8") as fh:
                fh.write(text)
            print("FIX-DOC: %d section(s) from %d request(s) -> %s" % (len(check_crs.sections(text)), sent, args.fix_doc))
            return 0
    except (OSError, ValueError) as err:
        print("review_groups: %s" % err, file=sys.stderr)
        return 2
    print("\n".join(show(groups)))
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

    with tempfile.TemporaryDirectory() as root:
        reviews = os.path.join(root, ".agent-staging", "reviews")
        os.makedirs(reviews)
        docs = {
            "r1_defects_s2.md": section("CR-1", "bound the retry", "src/a.py:10", "blocking", "- Tests: tests/a_test.py\n")
            + section("CR-2", "far away", "src/a.py:40") + section("CR-3", "same line, other file", "src/b.py:10"),
            "r1_reuse.md": section("CR-1", "use the retry helper", "`%s/src/a.py:18-20`" % root)
            + "## CR-1 follow-up: the helper too\n- Answers: CR-1\n- Location: src/a.py:19\n\n"
            + section("CR-2", "no place", "the screen"),
            "r1_journey.md": section("CR-1", "chained through the range", "src/a.py:28")
            + "## OBJECTION-1: the member is wrong\n- Location: src/a.py:11\n- Severity: blocking\n",
            "r1_facts.md": section("CR-1", "a measured fact", "src/a.py:10"),
            "r2_defects.md": section("CR-1", "a later round", "src/a.py:10"),
        }
        for name, text in docs.items():
            with open(os.path.join(reviews, name), "w", encoding="utf-8") as fh:
                fh.write(text)
        dossier = os.path.join(root, "W-1.md")
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n## Build log\n\n- first\n")
        groups = group(load(reviews, 1, root))
        ids = [[m["id"] for m in g] for g in groups]
        check("one file within NEAR lines is one group, chained; other files, far lines and no location stay apart",
              ids == [["CR-defects-201", "OBJECTION-journey-1", "CR-reuse-1", "CR-journey-1"], ["CR-defects-202"],
                      ["CR-defects-203"], ["CR-reuse-2"]], ids)
        check("a group is as severe as its worst member", severity_of(groups[0]) == "blocking")
        listed = run(["--root", root, "--round", "1"])[1]
        check("the listing names every member with its lens and marks what is missing",
              all(i in listed for g in ids for i in g) and "GROUPS: 4, REQUESTS: 7" in listed
              and "CR-reuse-2 (reuse, should-fix) the screen — no place [missing: Location (path:line)]" in listed, listed)
        base = ["--root", root, "--round", "1", "--dossier", dossier]
        rc, said = run(base + ["--fix-doc", os.path.join(root, "fix.md")])
        check("a fix document is refused while a request has no ruling", rc == 2 and "CR-defects-202" in said, said)
        rc, said = run(base + ["--rule", "CR-reuse-1", "--as", "blocker", "--cat", "unbounded-retry"])
        check("one command rules every member of the group, not its objection",
              rc == 0 and said.count("accepted blocker") == 3 and "not ruled here: OBJECTION-journey-1" in said
              and "r1 defects: CR-defects-201 bound the retry — src/a.py:10 [cat: unbounded-retry] — accepted blocker" in said, said)
        rc, said = run(base + ["--rule", "CR-defects-201", "--as", "follow-up", "--cat", "naming"])
        check("a ruled request is left alone", rc == 0 and "already ruled: CR-reuse-1 (blocker)" in said
              and "accepted follow-up" not in said, said)
        rc, said = run(base + ["--rule", "CR-defects-202", "--members", "CR-defects-202,CR-defects-203", "--as",
                               "follow-up", "--cat", "size"])
        check("--members rules exactly those, and a follow-up writes one NOTICED line naming them all",
              rc == 0 and "NOTICED: src/a.py:40 — size — CR-defects-202 far away (also CR-defects-203)" in said, said)
        run(base + ["--rule", "CR-reuse-2", "--as", "blocker", "--cat", "naming"])
        with open(dossier, encoding="utf-8") as fh:
            log = fh.read()
        check("a request that lacks a field is written demoted", "[cat: naming] — demoted (missing: Location (path:line))" in log, log)
        import fact_gate
        check("the gate reads the ledger lines and holds no follow-up as untracked",
              fact_gate.set_aside_items(log, {i["key"] for part in fact_gate.noticed_items(log, set())[:2] for i in part}) == [],
              log)
        rc, said = run(base + ["--fix-doc", os.path.join(root, "fix.md")])
        with open(os.path.join(root, "fix.md"), encoding="utf-8") as fh:
            doc = fh.read()
        got = check_crs.fields(doc)
        check("the fix document carries the group once, each id and every request traceable",
              rc == 0 and len(check_crs.sections(doc)) == 1 and "from 3 request(s)" in said
              and doc.startswith("## CR-1: one place, 3 requests: CR-defects-201, CR-reuse-1, CR-journey-1\n")
              and got.get("Location") == "src/a.py:10, src/a.py:18, src/a.py:28" and got.get("Tests") == "tests/a_test.py"
              and "### CR-reuse-1: use the retry helper" in doc and "the helper too" in doc, (said, doc))
        check("the fix document passes check_crs on its ids", check_crs.sections(doc)[0][0] == "CR-1")
        with open(dossier, "a", encoding="utf-8") as fh:
            fh.write("- r1 defects: CR-defects-201 retriaged follow-up — budget\n"
                     "- r1 reuse: CR-reuse-1 retriaged follow-up — budget\n")
        run(base + ["--fix-doc", os.path.join(root, "fix2.md")])
        with open(os.path.join(root, "fix2.md"), encoding="utf-8") as fh:
            doc = fh.read()
        check("the newest ruling counts, and one blocker keeps its section",
              doc.startswith("## CR-1: chained through the range (CR-journey-1)\n- Location: src/a.py:28\n"), doc)
    for b in bad:
        print("FAIL  " + b)
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
