#!/usr/bin/env python3
"""Count the runs a kind of review finding appeared in, and say which kind still needs a check.

Phase 7 writes one ledger line per change request, and the line names the kind of finding as
`[cat: <slug>]` (`phase-7.md`). The line that answers an objection with a change,
`OBJECTION-AMENDED:`, names it the same way. A kind that reviewers find in run after run is a check that
nobody wrote: Phase 8c asks for that check. The ledger is the only durable record of a review
round; the verbatim reviewer documents go with the worktree.

The slug is free text, and ledgers name one kind in many ways (`long-function` and
`function-too-long`; eleven slugs for a copy). A count by slug therefore stays below every
threshold. This script counts by **family**: a fixed list of patterns maps a slug to one family
name, and a slug that no pattern matches is its own family.

# Usage

    review_categories.py report --root R --dossier D [--log]
    review_categories.py count --root R --category C [--exclude DOSSIER]
    review_categories.py family SLUG [SLUG ...]
    review_categories.py families
    review_categories.py --selftest

`R` is the repository root or a worktree of it. A run is one dossier under `.discovery/dossiers/`
of `R` or of its main checkout: a worktree often holds a few dossiers only, and a count over
those is too low.

`report` reads the accepted ledger lines of dossier `D`, groups them by family and counts the
earlier runs of each family. One line per family, then a summary:

    DUE     work-amplification  this run 2 (serial-await 2), earlier runs 10 — no check holds it; W-031 routed it: tracked ENG-140
    DUE     long-function       this run 3, earlier runs 2 since 2026-12-18 — beside the check for a function past ...
    FIRST   duplication         this run 4 (duplicated-helper 3, duplication 1), earlier runs 0 since 2026-12-18 — beside the check for ...
    ROUTED  race-condition      this run 1, earlier runs 4 — tracked ENG-151
    JUDGED  naming              this run 1, earlier runs 9 — the owner: a name is a matter of the reader
    FIRST   secret-validation   this run 1, earlier runs 0
    GATED   measured-fact       this run 5 (fact-twin 3, fact-suppression 2), earlier runs 1 — fact_gate.py measured it
    BAD     CHECKER-GATE: long-function runs=3 -> deferred D-4  (the route must be `added <path>` or `tracked <tracker key or URL>`)
    CATEGORIES: 7 kinds in this run, 5 recur, 2 due

A `BAD` line is a route line of a `DUE` family that the script refuses. The build log only
grows, so the line stays: write a valid route below it.

- `FIRST`: no earlier run that counts has it. Nothing is owed.
- `DUE`: an earlier run has it, and the build log has no valid route for it. The line names the
  route that the newest earlier run logged, so that one tracker key serves every run.
- `ROUTED`: the build log has a valid route.
- `JUDGED`: the owner ruled that no script can tell a violation (the profile's `review.judged`).
- `GATED`: the requests that `fact_gate.py` wrote itself. Nothing is owed.

**A family that a pipeline check holds** (`HELD`: a copy, a long function, a dropped result, a
suppression, a swallowed error) counts only the runs created since the check shipped. A finding of an older run is
what the check was built for. A finding of a newer run is one that the check missed, and a family
that recurs in those runs needs a route like any other.

A route is one build-log line, written by the orchestrator:

    CHECKER-GATE: <family> runs=<n> -> added <path>                 the check; the path exists
    CHECKER-GATE: <family> runs=<n> -> tracked <tracker key | URL>  larger than this change; the id is checked like a `follow-up` of `fact_gate.py`

A judgement is never a route: the agent that wants to stop the work is the one who would write
it. The owner states it once, in the profile: `review.judged: [{"family": ..., "reason": ...}]`.

`--log` appends the summary line to the dossier's Build log.

`count` prints the number of earlier runs that count for the family of `C`. `--exclude` names the
current dossier by id, file stem or path. `family` prints the family of each slug. `families`
prints the list: use one of its names as the `[cat: <slug>]` of a new ledger line.

Exit codes: 0 nothing is due; 1 a family is `DUE` or a route is `BAD`; 2 unusable input.

No third-party imports.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from collections import Counter

# (family, pattern over the slug). The first match wins. A family groups the slugs that one check would answer.
FAMILIES = (
    ("measured-fact", r"^fact-"),
    ("duplication", r"duplicat|^repeated-(type|inline-type|branching|shape)|type-alias-reuse|copy-?paste|^clone"),
    ("long-function", r"long-(function|handler|method)|function-(too-)?long|function-length|^extract-"),
    ("deep-nesting", r"deep-nesting|^nested-(closure|template|callback|block)"),
    ("nested-ternary", r"ternary"),
    ("complex-condition", r"(complex|compound|unnamed|inline)-(condition|conditional|expression)"),
    ("swallowed-error", r"swallow|^silent-(recovery|failure)|unhandled-(throw|error|rejection)|ignored-error"),
    ("dropped-result", r"dropped-.*result|discarded|unchecked-result|partial-write-unreported"),
    ("magic-literal", r"^magic-|bare-literal"),
    ("work-amplification", r"work-amplification|n-plus-one|^repeated-(read|scan|parse|query|fetch)|serial-await|^quadratic-"),
    ("unbounded-query", r"^unbounded-|non-sargable|inline-subquery|missing-(fk-)?index"),
    ("contract-drift", r"^contract-"),
    ("race-condition", r"race|^lock-|missing-row-lock|non-atomic"),
    ("layering", r"^layer|cross-module-reach|^misplaced-|hidden-dependency"),
    ("import-cycle", r"import-cycle|circular"),
    ("dead-code", r"^dead-|^unused-|unreachable"),
    ("non-exhaustive-switch", r"exhaustive|missing-switch-case|lookup-map-over-switch"),
    ("unvalidated-input", r"^unvalidated-|^untrusted-|unchecked-(range|index|input)"),
    ("suppression", r"suppress|lint-disable|ts-ignore|type-escape"),
)
_FAMILY_RES = tuple((name, re.compile(pat)) for name, pat in FAMILIES)

MEASURED = "measured-fact"  # the requests `fact_gate.py` wrote itself (`[cat: fact-<kind>]`): nothing is owed for them

# family: (the date its pipeline check shipped, what the check holds, how to widen it). Only the runs created from
# that date on count as earlier runs: an older finding is what the check was built for, a newer one is what it missed.
HELD = {
    "duplication": ("2026-12-18", "a copied function (twin) and a copied value list (value-set)",
                    "a type shape or a rule written in two forms has no producer: track one"),
    "long-function": ("2026-12-18", "a function past the profile's `review.function_lines`",
                      "lower `review.function_lines` to the length the reviewers ask for"),
    "dropped-result": ("2026-12-18", "a call that drops the outcome its callee returns (discarded)",
                       "the compiler pass reads TypeScript only: track the missing language"),
    "suppression": ("2026-12-18", "a rule that a change switches off (suppression)",
                    "name the comment form that the producer does not read"),
    "swallowed-error": ("2026-12-18", "a `catch` that drops the error it caught (swallowed-error)",
                        "the scan reads TypeScript and JavaScript only, and leaves out a short `try` around a built-in parser: "
                        "track the language or the form that it does not read"),
}

LEDGER = re.compile(r"^\s*-\s+r\d+[a-z]?\s+\S+:\s+(?:CR|DEFECT)-.*?\[cat:\s*([a-z0-9][a-z0-9-]*)\s*\](.*)$", re.I | re.M)
# An objection that the change answered (`fact_gate.py`): the line names the kind of finding as a ledger line does.
AMENDED = re.compile(r"^\s*-?\s*OBJECTION-AMENDED:\s*OBJECTION-\S+.*?\[cat:\s*([a-z0-9][a-z0-9-]*)\s*\]", re.I | re.M)
ROUTE = re.compile(r"^\s*-?\s*CHECKER-GATE:\s*([a-z0-9][a-z0-9-]*)\s+runs=(\d+)\s*->\s*(.+?)\s*$", re.I | re.M)
ROUTE_FORMS = "`added <path>` or `tracked <tracker key or URL>`"


def family(slug: str) -> str:
    """The family of SLUG; a slug that no pattern matches is its own family."""
    slug = slug.strip().lower()
    for name, pat in _FAMILY_RES:
        if pat.search(slug):
            return name
    return slug


def ledger_slugs(text: str, accepted_only: bool = False) -> list[str]:
    """The `[cat:]` slug of each ledger line of TEXT, and of each objection the change answered
    (`OBJECTION-AMENDED:`). A demoted request is no finding and is never counted."""
    out = []
    for m in LEDGER.finditer(text):
        tail = m.group(2).lower()
        if "demoted" in tail or accepted_only and "accepted" not in tail:
            continue
        out.append(m.group(1).lower())
    return out + [m.group(1).lower() for m in AMENDED.finditer(text)]


def _front(text: str, key: str) -> str | None:
    """The value of KEY in the YAML front matter, or None."""
    m = re.match(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", text, re.S)
    if not m:
        return None
    found = re.search(r"^%s:[ \t]*[\"']?([^\s\"']+)" % re.escape(key), m.group(1), re.M)
    return found.group(1) if found else None


def homes(root: str) -> list[str]:
    """ROOT and its main checkout: the dossiers of a repository live in one of the two, or in both."""
    here = os.path.realpath(root)
    try:
        import repo_profile
        return list(dict.fromkeys([here, repo_profile.main_checkout(here)]))
    except Exception:  # no git, or a profile module that does not load: count what ROOT holds
        return [here]


def judged(root: str) -> dict[str, str]:
    """{family: the owner's reason} of the profile's `review.judged`; {} when no profile loads."""
    try:
        import repo_profile
        rows = repo_profile.load(root)["review"]["judged"]
        return {family(r["family"]): r["reason"] for r in rows}
    except Exception:
        return {}


def dossier_texts(root: str, exclude: str | None = None) -> dict[str, str]:
    """{dossier file name: its text} for every dossier of the repository but EXCLUDE (an id, a file name or a path)."""
    skip = os.path.splitext(os.path.basename(exclude))[0] if exclude else None
    texts: dict[str, str] = {}
    for home in homes(root):
        folder = os.path.join(home, ".discovery", "dossiers")
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            stem, ext = os.path.splitext(name)
            if ext != ".md" or name in texts:
                continue
            with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            if skip and (stem == skip or stem.startswith(skip + "-") or _front(text, "id") == skip):
                continue
            texts[name] = text
    return texts


def earlier_runs(root: str, exclude: str | None = None) -> dict[str, dict]:
    """{dossier file name: {created, families, routes}} for every dossier but EXCLUDE. `routes` maps a family to
    the route text of the run's `CHECKER-GATE:` line, as written."""
    return {name: {"created": _front(text, "created") or "", "families": {family(s) for s in ledger_slugs(text)},
                   "routes": {family(m.group(1)): m.group(3) for m in ROUTE.finditer(text)}}
            for name, text in dossier_texts(root, exclude).items()}


def counted(earlier: dict[str, dict], fam: str) -> list[str]:
    """The earlier runs that count for FAM, oldest first: every run with the family, and for a family that a
    pipeline check holds only the runs created since the check shipped."""
    since = HELD[fam][0] if fam in HELD else ""
    return sorted((name for name, run in earlier.items() if fam in run["families"] and run["created"] >= since),
                  key=lambda name: (earlier[name]["created"], name))


def count(root: str, category: str, exclude: str | None = None) -> int:
    return len(counted(earlier_runs(root, exclude), family(category)))


def route_problem(root: str, route: str, tracks: dict | None) -> str:
    """Why ROUTE (the text after `->`) is no valid route, or ""."""
    head, _, rest = route.partition(" ")
    head = head.rstrip(":").lower()
    rest = rest.strip()
    if head == "added":
        path = rest.split()[0].strip("`") if rest else ""
        return "" if path and os.path.exists(os.path.join(root, path)) else "`added` names no file of the repository: %s" % (path or "no path")
    if head == "tracked":
        import fact_gate
        return fact_gate.follow_up_problem(rest, tracks)
    if head == "judgement":
        return "a judgement is the owner's: the profile's `review.judged` holds it, a build-log line never does"
    return "the route must be %s" % ROUTE_FORMS


def earlier_route(earlier: dict[str, dict], runs: list[str], fam: str) -> str:
    """The route that the newest earlier run logged for FAM, as `<dossier id> routed it: <route>`, or ""."""
    for name in reversed(runs):
        route = earlier[name]["routes"].get(fam, "")
        if route.lower().startswith(("added ", "tracked ")):
            return "%s routed it: %s" % (re.match(r"[A-Za-z]+-\d+|[^.]+", name).group(0), route)
    return ""


def report(root: str, dossier_text: str, exclude: str | None, tracks: dict | None = None, owner: dict | None = None) -> dict:
    """{rows, bad, summary}: one row per family of the accepted findings of DOSSIER_TEXT, with its `state`
    (`gated`, `judged`, `routed`, `first`, `due`). TRACKS replaces what `fact_gate.tracking` reads and OWNER the
    profile's `review.judged` (the selftest passes both)."""
    mine = Counter(ledger_slugs(dossier_text, accepted_only=True))
    by_family: dict[str, Counter] = {}
    for slug, n in mine.items():
        by_family.setdefault(family(slug), Counter())[slug] += n
    earlier = earlier_runs(root, exclude)
    owner = judged(root) if owner is None else owner
    routes: dict[str, str] = {}
    refused: dict[str, list[str]] = {}
    if tracks is None and by_family:
        import fact_gate
        tracks = fact_gate.tracking(root, _front(dossier_text, "id") or "")
    for m in ROUTE.finditer(dossier_text):
        why = route_problem(root, m.group(3), tracks)
        if why:
            refused.setdefault(family(m.group(1)), []).append("%s  (%s)" % (m.group(0).strip().lstrip("- "), why))
        else:
            routes[family(m.group(1))] = m.group(3)
    rows = []
    for fam in sorted(by_family, key=lambda f: (-sum(by_family[f].values()), f)):
        slugs = by_family[fam]
        runs = counted(earlier, fam)
        names = "" if list(slugs) == [fam] else " (%s)" % ", ".join("%s %d" % kv for kv in sorted(slugs.items(), key=lambda kv: (-kv[1], kv[0])))
        row = {"family": fam, "here": sum(slugs.values()), "earlier": len(runs), "names": names,
               "since": HELD[fam][0] if fam in HELD else "", "held": "beside the check for %s" % HELD[fam][1] if fam in HELD else ""}
        if fam == MEASURED:
            row.update(state="gated", note="fact_gate.py measured it")
        elif fam in owner:
            row.update(state="judged", note="the owner: " + owner[fam])
        elif fam in routes:
            row.update(state="routed", note=routes[fam])
        elif not runs:
            row.update(state="first", note=row["held"])
        else:
            hint = earlier_route(earlier, runs, fam)
            row.update(state="due", note="; ".join(x for x in (row["held"] or "no check holds it", hint) if x))
        rows.append(row)
    # The build log only grows: a refused line stays in it. It counts only while its family has no valid route.
    bad = [line for r in rows if r["state"] == "due" for line in refused.get(r["family"], [])]
    due = sum(1 for r in rows if r["state"] == "due")
    recur = sum(1 for r in rows if r["earlier"])
    summary = "CATEGORIES: %d kinds in this run, %d recur, %d due" % (len(rows), recur, due) if rows else "CATEGORIES: none — the review accepted no finding with a category"
    return {"rows": rows, "bad": bad, "summary": summary}


def render(res: dict) -> list[str]:
    width = max([len(r["family"]) for r in res["rows"]] + [1])
    lines = []
    for r in res["rows"]:
        since = " since %s" % r["since"] if r["since"] else ""
        note = " — " + r["note"] if r["note"] else ""
        lines.append("%-6s  %-*s  this run %d%s, earlier runs %d%s%s" % (r["state"].upper(), width, r["family"], r["here"], r["names"], r["earlier"], since, note))
    return lines + ["BAD     " + b for b in res["bad"]] + [res["summary"]]


def problems(root: str, dossier_text: str, exclude: str | None, tracks: dict | None = None, owner: dict | None = None) -> list[str]:
    """What the PR gate refuses: a kind of finding that recurs with no check and no route, and a route that is not valid."""
    res = report(root, dossier_text, exclude, tracks, owner)
    out = []
    for r in res["rows"]:
        if r["state"] != "due":
            continue
        fam = r["family"]
        what = "%s, and the review keeps finding what the check misses: %s" % (r["held"], HELD[fam][2]) if fam in HELD else "and no check holds it: add the check"
        out.append("the review found `%s` again (%d in this run, %d earlier run%s%s) %s, or log `CHECKER-GATE: %s runs=%d -> ` with %s "
                   "(`review_categories.py report` lists every kind)"
                   % (fam, r["here"], r["earlier"], "" if r["earlier"] == 1 else "s", " since %s" % r["since"] if r["since"] else "", what,
                      fam, r["earlier"] + 1, ROUTE_FORMS))
    return out + ["a `CHECKER-GATE:` line is not valid: " + b for b in res["bad"]]


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    line = "- r1 style: CR-style-1 no bare except — a.py:3 [cat: bare-except] — accepted\n"
    with tempfile.TemporaryDirectory() as root:
        d = os.path.join(root, ".discovery", "dossiers")
        os.makedirs(d)
        for stem, body in {
            "W-001": line + line,  # twice in one run: counts once
            "W-002": line,
            "W-003": line.replace("bare-except", "other"),
            "W-004": "no ledger\n",
            "W-005": line,  # the current run
            "W-006-slug": line,  # the current run, named by prefix only
            "W-007-other-slug": "---\nid: W-007\ntitle: x\n---\n" + line,  # named by front-matter id
        }.items():
            with open(os.path.join(d, stem + ".md"), "w", encoding="utf-8") as fh:
                fh.write(body)
        cases = [
            (count(root, "bare-except"), 5),
            (count(root, "bare-except", "W-005"), 4),
            (count(root, "BARE-EXCEPT", os.path.join(d, "W-005.md")), 4),
            (count(root, "bare-except", "W-006"), 4),
            (count(root, "bare-except", "W-007"), 4),
            (count(root, "bare-except", "W-00"), 5),
            (count(root, "other"), 1),
            (count(root, "bare-except", "W-001"), 4),
            (count(root, "missing"), 0),
            (count(os.path.join(root, "nowhere"), "x"), 0),
        ]
        for i, (got, want) in enumerate(cases):
            check("count case %d" % i, got == want, (got, want))

    check("family: the many names of a copy are one family",
          {family(s) for s in ("duplicated-knowledge", "duplicated-logic", "duplicated-helper", "duplication", "duplicated-type-shape", "repeated-inline-type", "duplicate-branch")} == {"duplication"})
    check("family: two names of a long function are one family", family("function-too-long") == family("long-function") == family("extract-long-handler") == "long-function")
    check("family: a slug that no pattern matches is its own family", family("Clipped-Text") == "clipped-text")
    check("family: the gate's own requests are one family", family("fact-twin") == "measured-fact")
    check("family: a repeated read is work, not a copy", family("repeated-read") == "work-amplification" and family("repeated-type") == "duplication")
    check("every family pattern compiles and names itself", all(family(name) == name for name, _ in FAMILIES if name != "measured-fact"), [n for n, _ in FAMILIES if family(n) != n])
    check("ledger: a demoted request is no finding",
          ledger_slugs("- r1 style: CR-style-1 x — a.py:3 [cat: naming] — demoted (missing: Rule)\n- r1 style: CR-style-2 y — a.py:9 [cat: naming] — accepted blocker\n") == ["naming"])
    check("ledger: a DEFECT line and a round letter are read",
          ledger_slugs("- r1b correctness: DEFECT-correctness-1 z — a.py:3 [cat: race-condition] — proven\n") == ["race-condition"])
    check("an objection that the change answered counts as a finding of its kind, in both readings",
          ledger_slugs("- OBJECTION-AMENDED: OBJECTION-design-1 — abc1234 the contract drops the field [cat: unused-member]\n"
                       "- OBJECTION: OBJECTION-design-2 — a.py:3 — should-fix — a claim [cat: naming]\n", accepted_only=True) == ["unused-member"]
          and family("unused-member") == "dead-code")

    with tempfile.TemporaryDirectory() as root:
        d = os.path.join(root, ".discovery", "dossiers")
        os.makedirs(d)
        os.makedirs(os.path.join(root, "tools"))
        with open(os.path.join(root, "tools", "check_length.py"), "w", encoding="utf-8") as fh:
            fh.write("# a check\n")
        long_fn = "- r1 style: CR-style-1 split the function — a.ts:3 [cat: long-function] — accepted blocker\n"
        query = "- r1 performance: CR-performance-1 one query — a.ts:20 [cat: n-plus-one] — accepted blocker\n"
        before = long_fn + query + ("- r1 architecture: CR-architecture-1 one helper — a.ts:9 [cat: duplicated-logic] — accepted blocker\n"
                                    "- r1 style: CR-style-2 say what it holds — a.ts:30 [cat: vague-name] — accepted blocker\n")
        after = long_fn + query + "- CHECKER-GATE: n-plus-one runs=2 -> tracked ENG-140 one query per page\n"
        for stem, created, body in (("W-001-a", "2026-12-01", before), ("W-002-b", "2026-12-20", after)):
            with open(os.path.join(d, stem + ".md"), "w", encoding="utf-8") as fh:
                fh.write("---\nid: %s\ncreated: %s\n---\n## Build log\n%s" % (stem[:5], created, body))
        now = ("---\nid: W-003\ncreated: 2026-12-21\n---\n## Build log\n"
               "- r1 style: CR-style-1 split it — b.ts:3 [cat: function-too-long] — accepted blocker\n"
               "- r1 style: CR-style-2 split it too — b.ts:90 [cat: function-too-long] — accepted blocker\n"
               "- r1 architecture: CR-architecture-1 one helper — b.ts:9 [cat: duplicated-helper] — accepted blocker\n"
               "- r1 performance: CR-performance-1 one query — b.ts:20 [cat: repeated-read] — accepted blocker\n"
               "- r1 security: CR-security-1 check the secret — b.ts:30 [cat: secret-validation] — accepted blocker\n"
               "- r1 style: CR-style-3 a name — b.ts:40 [cat: naming] — demoted (missing: Rule)\n"
               "- r1 style: CR-style-4 say what it holds — b.ts:50 [cat: vague-name] — accepted follow-up\n"
               "- r1 facts: CR-facts-1 Remove the suppression at b.ts:2 — b.ts:2 [cat: fact-suppression] — accepted blocker\n")
        with open(os.path.join(d, "W-003-c.md"), "w", encoding="utf-8") as fh:
            fh.write(now)
        tracks = {"deferred": None, "dossiers": {"W-001"}}
        owner = {"vague-name": "a name is a matter of the reader"}
        res = report(root, now, "W-003", tracks, owner)
        states = {r["family"]: r["state"] for r in res["rows"]}
        check("report: a family that recurs with no route is due; the owner's judgement and the gate's own requests owe nothing",
              states == {"long-function": "due", "duplication": "first", "work-amplification": "due", "secret-validation": "first",
                         "measured-fact": "gated", "vague-name": "judged"}, states)
        earlier = {r["family"]: r["earlier"] for r in res["rows"]}
        check("report: a family that a pipeline check holds counts only the runs created since the check shipped",
              earlier["long-function"] == 1 and earlier["duplication"] == 0 and earlier["work-amplification"] == 2, earlier)
        lines = render(res)
        check("report: the line names the slugs of this run and the check that missed them",
              any(l.startswith("DUE     long-function") and "this run 2 (function-too-long 2), earlier runs 1 since 2026-12-18 — beside the check for a function past" in l
                  for l in lines), lines)
        check("report: a due family names the route of the newest earlier run",
              any(l.startswith("DUE     work-amplification") and l.endswith("earlier runs 2 — no check holds it; W-002 routed it: tracked ENG-140 one query per page")
                  for l in lines), lines)
        check("report: a first finding beside a pipeline check says which check",
              any(l.startswith("FIRST   duplication") and "earlier runs 0 since 2026-12-18 — beside the check for a copied function" in l for l in lines), lines)
        check("report: the summary", res["summary"] == "CATEGORIES: 6 kinds in this run, 3 recur, 2 due", res["summary"])
        probs = problems(root, now, "W-003", tracks, owner)
        check("gate: each due family is one problem that names the line to write",
              len(probs) == 2 and "the review found `long-function` again (2 in this run, 1 earlier run since 2026-12-18) beside the check for" in probs[0]
              and "lower `review.function_lines`" in probs[0] and "CHECKER-GATE: long-function runs=2 -> " in probs[0]
              and "`work-amplification` again (1 in this run, 2 earlier runs) and no check holds it: add the check" in probs[1], probs)

        routed = now + ("- CHECKER-GATE: function-too-long runs=2 -> added tools/check_length.py\n"
                        "- CHECKER-GATE: work-amplification runs=3 -> tracked ENG-140 one query per page\n")
        res = report(root, routed, "W-003", tracks, owner)
        check("a check that exists and a tracker key are routes; a route under another slug of the family counts",
              {r["family"]: r["state"] for r in res["rows"]}["long-function"] == "routed" and not problems(root, routed, "W-003", tracks, owner) and not res["bad"], render(res))
        for route, why in (("added tools/none.py", "`added` names no file of the repository: tools/none.py"),
                           ("deferred D-4 (needs a baseline)", "the route must be"),
                           ("below threshold", "the route must be"),
                           ("judgement: a query count depends on the caller's data", "a judgement is the owner's"),
                           ("tracked D-4 the deferred item", "turns the deferred report off"),
                           ("tracked later, in another change", "the reason must name")):
            got = problems(root, now + "- CHECKER-GATE: long-function runs=2 -> %s\n" % route, "W-003", tracks, owner)
            check("a route that ends nowhere is refused: %s" % route, any(why in p for p in got) and any("found `long-function` again" in p for p in got), got)
        ok_routes = problems(root, now + "- CHECKER-GATE: long-function runs=2 -> tracked ENG-140 turns the length rule on for new code\n"
                             "- CHECKER-GATE: work-amplification runs=3 -> tracked https://tracker.example/i/9\n", "W-003", tracks, owner)
        check("a tracker key and a URL are routes", ok_routes == [], ok_routes)
        mended = now + ("- CHECKER-GATE: long-function runs=2 -> below threshold\n- CHECKER-GATE: long-function runs=2 -> added tools/check_length.py\n"
                        "- CHECKER-GATE: work-amplification runs=3 -> tracked ENG-140\n- CHECKER-GATE: naming runs=1 -> below threshold\n")
        check("a refused line stops counting when a valid route for its family follows; a line for a family with no finding counts for nothing",
              problems(root, mended, "W-003", tracks, owner) == [] and not report(root, mended, "W-003", tracks, owner)["bad"], problems(root, mended, "W-003", tracks, owner))
        check("a dossier with no accepted finding owes nothing",
              report(root, "## Build log\n- GATES: none\n", "W-009", tracks, owner)["summary"].startswith("CATEGORIES: none") and not problems(root, "x", "W-009", tracks, owner))
        check("without the owner's judgement the family is due like any other",
              {r["family"]: r["state"] for r in report(root, now, "W-003", tracks, {})["rows"]}["vague-name"] == "due")
        # the dossiers of the main checkout count for a worktree
        import subprocess
        git = ["git", "-C", root, "-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(git + ["init", "-q"], check=True, capture_output=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "base"], check=True, capture_output=True)
        wt = os.path.join(root, "wt")
        subprocess.run(git + ["worktree", "add", "-q", wt], check=True, capture_output=True)
        check("a worktree with no dossier counts the runs of its main checkout",
              count(wt, "n-plus-one", "W-003") == 2 and count(wt, "function-too-long", "W-003") == 1, (count(wt, "n-plus-one", "W-003"), count(wt, "function-too-long", "W-003")))

    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", choices=["report", "count", "family", "families"])
    ap.add_argument("slugs", nargs="*")
    ap.add_argument("--root")
    ap.add_argument("--category")
    ap.add_argument("--exclude")
    ap.add_argument("--dossier", metavar="PATH")
    ap.add_argument("--log", action="store_true", help="append the summary line to the dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.cmd == "families":
        for name, _pat in FAMILIES:
            if name != MEASURED:
                print(name + ("  (a check holds %s)" % HELD[name][1] if name in HELD else ""))
        return 0
    if args.cmd == "family":
        if not args.slugs:
            print("review_categories: family needs a slug", file=sys.stderr)
            return 2
        for slug in args.slugs:
            print("%s -> %s" % (slug, family(slug)))
        return 0
    if args.cmd == "count":
        if not args.root or not args.category:
            print("review_categories: count needs --root and --category", file=sys.stderr)
            return 2
        print(count(args.root, args.category, args.exclude))
        return 0
    if args.cmd != "report" or not args.root or not args.dossier:
        print("review_categories: report needs --root and --dossier", file=sys.stderr)
        return 2
    import dossier_edit
    try:
        text = dossier_edit.read_overlaid(args.dossier)
    except (OSError, dossier_edit.Refused) as err:
        print(f"review_categories: {err}", file=sys.stderr)
        return 2
    root = os.path.abspath(args.root)
    res = report(root, text, args.dossier)
    print("\n".join(render(res)))
    if args.log:
        print(dossier_edit.log_or_say(args.dossier, [res["summary"]]))
    return 1 if res["bad"] or any(r["state"] == "due" for r in res["rows"]) else 0


if __name__ == "__main__":
    sys.exit(main())
