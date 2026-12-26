#!/usr/bin/env python3
"""Check a reviewer's change-request document by its fields, and list the defects to prove and the objections to rule.

Phase 7 demotes a change request "by the fields, never the merits": a CR that does not
state what its lens requires is a note, not a work order. That check is mechanical, so it
is a script: the orchestrator runs this on each returned document instead of reading it,
and writes the ledger from the result. The same script lists every `DEFECT-n` section —
a claim that the code breaks a `CONTRACT` promise no test pins — which Phase 7 proves
with a failing test before any fix, and every `OBJECTION-n` section — a finding whose fix
moves a contract member, a behaviour or a test — which the orchestrator rules on. It also
filters the document the fix implementer gets: the sections kept go byte for byte, the
dropped ones (a demoted CR, an unproven defect) do not go at all, and an objection never
goes: the implementer may not move the contract, so an accepted objection reaches it as a
contract amendment and its failing tests.

# Usage

    check_crs.py DOCUMENT                          # one line per section, then a summary
    check_crs.py DOCUMENT --drop ID[,ID...] --out FILE
    check_crs.py --selftest

Output, one line per section, then the summary:

    CR-1 ok
    CR-2 demote (missing: Siblings, Rule)
    CR-2 follow-up ok
    DEFECT-1 prove — Input: an empty token list — Location: src/a.rs:40
    OBJECTION-1 rule — Moves: MintResult.expiresInSeconds — Location: src/mint.ts:12
    CRS: 2 ok, 1 demoted; DEFECTS: 1 to prove; OBJECTIONS: 1 to rule

# The fields each section must state

- `## CR-<n>: <requirement>` — Location (`path:line`), Observed, Required, Behaviour held
  fixed, Rule, Severity (`blocking` | `should-fix`), Siblings.
- `## CR-<n> follow-up: <requirement>` — Answers, Location; the rest may be one
  `- Observed / Required / ...: as above` line, and no Siblings (it is inside one CR's
  footprint by definition).
- `## DEFECT-<n>: <the promise the code breaks>` — Location, Contract (the promise,
  quoted), Input (the concrete input or state), Observed, Expected, Siblings, Severity.
- `## OBJECTION-<n>: <what must be different>` — Location, Observed, Proposed (the other
  form, named), Moves (each contract member, behaviour or test that changes), Cost if kept
  (who pays for the present form), Evidence (places a reader can open), Severity.

A field counts when its `- Name:` bullet is present with a non-empty value. `Siblings`
is satisfied by `none` only with what was searched: `none (searched: ...)`; a bare
`none` is a missing field, because "I did not look" and "there are none" read the same.

`--drop` writes DOCUMENT to `--out` without the named sections (ids as printed: `CR-2`,
`DEFECT-1`, `CR-2 follow-up`); every other byte is kept, the heading line included. An id
that names no section is refused, so a typo cannot drop nothing silently. `--out` never
holds an `OBJECTION-n` section, named or not: the script prints `left out: OBJECTION-1
(an objection is ruled, never passed on)` for each.

Exit codes: 0 the check printed, or the filtered document was written; 2 unusable input
(no such file, an unknown `--drop` id).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile

HEADING = re.compile(r"^## (CR-\d+(?: follow-up)?|DEFECT-\d+|OBJECTION-\d+):", re.M)
REQUIRED = {
    "CR": ["Location", "Observed", "Required", "Behaviour held fixed", "Rule", "Severity", "Siblings"],
    "follow-up": ["Answers", "Location"],
    "DEFECT": ["Location", "Contract", "Input", "Observed", "Expected", "Siblings", "Severity"],
    "OBJECTION": ["Location", "Observed", "Proposed", "Moves", "Cost if kept", "Evidence", "Severity"],
}
LOCATION = re.compile(r"\S+:\d+")
SEVERITY = {"blocking", "should-fix"}


def sections(text: str) -> list[tuple[str, int, int]]:
    """(id, start, end) per CR / follow-up / DEFECT / OBJECTION section; a section ends at the next `## `
    heading or the end of the document."""
    heads = [m for m in re.finditer(r"^## ", text, re.M)]
    out = []
    for i, m in enumerate(heads):
        hit = HEADING.match(text, m.start())
        if not hit:
            continue
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        out.append((hit.group(1), m.start(), end))
    return out


def fields(body: str) -> dict[str, str]:
    out = {}
    for m in re.finditer(r"^- ([A-Z][\w /]*?):[ \t]*(.*)$", body, re.M):
        name, value = m.group(1).strip(), m.group(2).strip()
        if "/" in name:  # `- Observed / Required / ...: as above` in a follow-up
            for part in name.split("/"):
                out.setdefault(part.strip(), value)
        else:
            out[name] = value
    return out


def check(sid: str, body: str) -> list[str]:
    kind = ("DEFECT" if sid.startswith("DEFECT") else "OBJECTION" if sid.startswith("OBJECTION")
            else "follow-up" if "follow-up" in sid else "CR")
    got = fields(body)
    missing = []
    for name in REQUIRED[kind]:
        value = got.get(name, "")
        if not value or value.startswith("{{"):
            missing.append(name)
        elif name == "Location" and not LOCATION.search(value):
            missing.append("Location (path:line)")
        elif name == "Severity" and value.split()[0].strip("`*") not in SEVERITY:
            missing.append("Severity (blocking | should-fix)")
        elif name == "Siblings" and re.fullmatch(r"`?none`?\.?", value, re.I):
            missing.append("Siblings (none: say what was searched)")
    return missing


LEDGER_ID = re.compile(r"(CR|DEFECT)-([a-z]+)-(\d+)")


def kept_section(reviews: str, round_no: int, ledger_id: str) -> tuple[str, str, str]:
    """(the document, its section, the section id in it) that a ledger id names among the documents REVIEWS keeps for
    ROUND_NO, as `workflows/phase7-review.js` names both: `r1_defects_s2.md` holds `CR-defects-201` as its `CR-1`.
    Raises ValueError when no document or more than one holds it."""
    m = LEDGER_ID.fullmatch(ledger_id)
    if not m:
        raise ValueError("`%s` is not a ledger id such as CR-reuse-1" % ledger_id)
    kind, lens, number = m.group(1), m.group(2), int(m.group(3))
    shard, within = (number // 100, number % 100) if number >= 100 else (1, number)
    rest = within > 50
    sid = "%s-%d" % (kind, within - 50 if rest else within)
    found = []
    for name in sorted(os.listdir(reviews) if os.path.isdir(reviews) else []):
        parts = name[:-3].split("_") if name.endswith(".md") else []
        if len(parts) < 2 or parts[0] != "r%d" % round_no or parts[1] != lens:
            continue
        at = next((int(p[1:]) for p in parts[2:] if re.fullmatch(r"s\d+", p)), 1)
        if at != shard or any(p.startswith("rest") for p in parts[2:]) != rest:
            continue
        path = os.path.join(reviews, name)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        found += [(path, text[a:b], sid) for got, a, b in sections(text) if got == sid]
    if len(found) != 1:
        raise ValueError("%s of round %d: %s" % (ledger_id, round_no, "held by %s" % ", ".join(os.path.basename(f[0]) for f in found)
                                                 if found else "no document in %s holds it" % reviews))
    return found[0]


def summary_lines(text: str) -> list[str]:
    lines, ok, demoted, defects, objections = [], 0, 0, 0, 0
    for sid, start, end in sections(text):
        missing = check(sid, text[start:end])
        if missing:
            lines.append(f"{sid} demote (missing: {', '.join(missing)})")
            demoted += 1
        elif sid.startswith("DEFECT"):
            got = fields(text[start:end])
            lines.append(f"{sid} prove — Input: {got['Input'][:160]} — Location: {got['Location']}")
            defects += 1
        elif sid.startswith("OBJECTION"):
            got = fields(text[start:end])
            lines.append(f"{sid} rule — Moves: {got['Moves'][:160]} — Location: {got['Location']}")
            objections += 1
        else:
            lines.append(f"{sid} ok")
            ok += 1
    lines.append(f"CRS: {ok} ok, {demoted} demoted; DEFECTS: {defects} to prove; OBJECTIONS: {objections} to rule")
    return lines


def objection_ids(text: str) -> list[str]:
    return [sid for sid, _start, _end in sections(text) if sid.startswith("OBJECTION")]


def objection_lines(text: str, lens: str, rnd: int = 1, shard: int = 0, rest: bool = False, label: str = "") -> list[tuple[str, str]]:
    """(ledger id, build-log line) per OBJECTION section of TEXT, a return of the pass LENS in round RND on shard
    SHARD: the line `fact_gate.py` holds the change on. The `phase7-review` workflow writes the same line
    (`objectionsOf`, `ledgerIdOf`); `shared/test/workflows.test.ts` holds the two equal."""
    offset = (shard * 100 if shard > 1 else 0) + (50 if rest else 0)
    out = []
    for sid, start, end in sections(text):
        if not sid.startswith("OBJECTION"):
            continue
        body = text[start:end]
        got = fields(body)
        claim = " ".join(body.splitlines()[0].split(":", 1)[1].split())[:300]
        severity = (got.get("Severity", "").split() or [""])[0].replace("`", "").replace("*", "")
        location = " ".join(got.get("Location", "").split()).replace("`", "").split(" ")[0] or "no-location"
        ledger = "OBJECTION-%s-%s%d" % (lens, "r%d-" % rnd if rnd > 1 else "", offset + int(sid.split("-")[1]))
        out.append((ledger, "OBJECTION: %s — %s — %s — %s (%s)" % (
            ledger, location, severity if severity in SEVERITY else "should-fix", claim, label)))
    return out


def drop(text: str, ids: list[str]) -> str:
    found = {sid: (start, end) for sid, start, end in sections(text)}
    unknown = [i for i in ids if i not in found]
    if unknown:
        raise ValueError(f"no section {', '.join(unknown)} in the document")
    for sid in sorted(ids, key=lambda i: found[i][0], reverse=True):
        start, end = found[sid]
        text = text[:start] + text[end:]
    return text


# ---------------------------------------------------------------- selftest

DOC = """# Change requests — architecture (round 1)

## CR-1: name the cause when the credential file cannot be read
- Location: crates/platform/src/cloud/gcp.rs:151
- Observed: map_err(|_| ...) drops the io::Error kind
- Required: carry the kind (not found vs permission denied)
- Behaviour held fixed: the same error variant is returned
- Rule: engineering-standards § errors carry their cause
- Severity: should-fix
- Siblings: gcp.rs:316, gcp.rs:323 (same shape, inside SCOPE)

## CR-2: log the fallback
- Location: crates/platform/src/cloud/selection.rs:288
- Observed: Err(_) => default, silently
- Required: a warn with the path and the error
- Behaviour held fixed: still falls back
- Rule: TCG 2000
- Severity: should-fix
- Siblings: none

## CR-2 follow-up: the new helper leaks the path
- Answers: CR-2 (structural — the fix added load_env_file)
- Location: crates/platform/src/cloud/selection.rs:300
- Observed / Required / Behaviour held fixed / Rule / Severity: as above

## DEFECT-1: an empty catalog must be refused, not loaded
- Location: crates/platform/src/cloud/bootstrap.rs:97
- Contract: "returns CatalogError::Empty when the catalog lists no secrets"
- Input: the catalog text `{"secrets": []}`
- Observed: returns Ok with an empty map
- Expected: Err(CatalogError::Empty)
- Siblings: none (searched: every `from_str` on catalog text in crates/platform)
- Severity: blocking

## OBJECTION-1: the catalog returns its load time, and no caller reads it
- Location: crates/platform/src/cloud/bootstrap.rs:40
- Observed: `Catalog.loaded_at` is set on every load
- Proposed: remove the field and its doc line
- Moves: the contract member `Catalog.loaded_at`; no behaviour; one assertion in bootstrap_test.rs
- Cost if kept: the next maintainer keeps a clock read and a field that nothing uses
- Evidence: `code_callers Catalog.loaded_at` lists no reader; set at bootstrap.rs:61
- Severity: should-fix
"""


def selftest() -> int:
    failures = []

    def ok(name, cond, detail=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    lines = summary_lines(DOC)
    ok("a complete CR is ok", lines[0] == "CR-1 ok", lines)
    ok("a bare `none` sibling demotes", lines[1] == "CR-2 demote (missing: Siblings (none: say what was searched))", lines)
    ok("a follow-up needs no siblings and takes the combined line", lines[2] == "CR-2 follow-up ok", lines)
    ok("a complete defect is listed to prove", lines[3].startswith("DEFECT-1 prove — Input: the catalog text"), lines)
    ok("a complete objection is listed to rule, with what it moves",
       lines[4].startswith("OBJECTION-1 rule — Moves: the contract member `Catalog.loaded_at`") and lines[4].endswith("bootstrap.rs:40"), lines)
    ok("the summary counts", lines[-1] == "CRS: 2 ok, 1 demoted; DEFECTS: 1 to prove; OBJECTIONS: 1 to rule", lines)
    ok("an objection with no evidence or no cost is demoted, like a CR",
       summary_lines(DOC.replace("- Evidence: `code_callers Catalog.loaded_at` lists no reader; set at bootstrap.rs:61\n", "")
                        .replace("- Cost if kept: the next maintainer keeps a clock read and a field that nothing uses\n", ""))[4]
       == "OBJECTION-1 demote (missing: Cost if kept, Evidence)", summary_lines(DOC))
    bad = DOC.replace("- Location: crates/platform/src/cloud/gcp.rs:151", "- Location: gcp.rs") \
             .replace("- Severity: should-fix\n- Siblings: gcp.rs", "- Severity: minor\n- Siblings: gcp.rs")
    ok("a location without a line and an unknown severity demote",
       summary_lines(bad)[0] == "CR-1 demote (missing: Location (path:line), Severity (blocking | should-fix))", summary_lines(bad))
    ok("an unfilled placeholder is missing",
       "Rule" in summary_lines(DOC.replace("- Rule: TCG 2000", "- Rule: {{the standard}}"))[1])
    kept = drop(DOC, ["CR-2", "DEFECT-1"])
    ok("drop removes exactly the named sections, keeps every other byte",
       "## CR-2:" not in kept and "## DEFECT-1" not in kept and "## CR-2 follow-up" in kept and "## OBJECTION-1" in kept
       and kept.startswith(DOC[:DOC.index("## CR-2:")]), kept)
    no_objection = drop(DOC, ["OBJECTION-1"])
    try:
        drop(DOC, ["CR-9"])
        ok("an unknown id is refused", False)
    except ValueError:
        ok("an unknown id is refused", True)
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = os.path.join(tmp, "doc.md"), os.path.join(tmp, "fix.md")
        with open(src, "w") as fh:
            fh.write(DOC)
        rc = main([src, "--drop", "CR-2,DEFECT-1", "--out", dst])
        ok("--drop writes the filtered document, and never an objection",
           rc == 0 and open(dst).read() == drop(kept, ["OBJECTION-1"]) and "## OBJECTION" not in open(dst).read())
        rc = main([src, "--drop", "CR-2,OBJECTION-1", "--out", dst])
        ok("an objection may be named in --drop: it is left out once", rc == 0 and open(dst).read() == drop(DOC, ["CR-2", "OBJECTION-1"]))
        full = os.path.join(tmp, "all.md")
        rc = main([src, "--out", full])
        ok("--out without --drop writes every input CR and defect, and no objection (#443)", rc == 0 and open(full).read() == no_objection)
        rc = main([src, "--drop", "", "--out", os.path.join(tmp, "none.md")])
        ok("--drop dropping nothing still writes --out (#443)", rc == 0 and open(os.path.join(tmp, "none.md")).read() == no_objection)
    held = objection_lines(DOC, "design", 2, 3, True, "r2 design s3 rest")
    ok("an objection's build-log line carries its ledger id, place, severity and claim",
       len(held) == 1 and held[0][0] == "OBJECTION-design-r2-351" and held[0][1].startswith("OBJECTION: OBJECTION-design-r2-351 — ")
       and held[0][1].endswith(" (r2 design s3 rest)") and (" — should-fix — " in held[0][1] or " — blocking — " in held[0][1]), held)

    with tempfile.TemporaryDirectory() as tmp:
        for name, title in (("r1_defects", "one"), ("r1_defects_s2", "two"), ("r1_defects_s2_rest", "rest"), ("r2_defects", "later")):
            with open(os.path.join(tmp, name + ".md"), "w", encoding="utf-8") as fh:
                fh.write("## CR-1: %s\n- Location: a.ts:1\n" % title)

        def held_by(ident: str, rnd: int = 1) -> str:
            try:
                path, body, sid = kept_section(tmp, rnd, ident)
            except ValueError as err:
                return "refused: %s" % err
            return "%s %s %s" % (os.path.basename(path), sid, body.split("\n")[0].rpartition(" ")[2])
        ok("a ledger id names its kept section: shard 1, a later shard, a rest pass, a later round",
           [held_by("CR-defects-1"), held_by("CR-defects-201"), held_by("CR-defects-251"), held_by("CR-defects-1", 2)]
           == ["r1_defects.md CR-1 one", "r1_defects_s2.md CR-1 two", "r1_defects_s2_rest.md CR-1 rest", "r2_defects.md CR-1 later"])
        ok("an id no document holds, or that is no ledger id, is refused",
           all(held_by(i).startswith("refused") for i in ("CR-reuse-1", "CR-defects-2", "CR-1")))
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def _say_left_out(text: str) -> None:
    for sid in objection_ids(text):
        print(f"left out: {sid} (an objection is ruled, never passed on)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("document", nargs="?")
    ap.add_argument("--drop", help="comma-separated section ids to leave out")
    ap.add_argument("--out", help="where the (filtered) document is written, on every run")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.document or not os.path.isfile(args.document):
        print("check_crs: a DOCUMENT file is required", file=sys.stderr)
        return 2
    with open(args.document, encoding="utf-8") as fh:
        text = fh.read()
    if args.drop is not None:
        if not args.out:
            print("check_crs: --drop needs --out", file=sys.stderr)
            return 2
        named = [i.strip() for i in args.drop.split(",") if i.strip()]
        try:
            kept = drop(text, list(dict.fromkeys(named + objection_ids(text))))
        except ValueError as err:
            print(f"check_crs: {err}", file=sys.stderr)
            return 2
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(kept)
        _say_left_out(text)
        print(f"wrote {args.out}")
        return 0
    if args.out:  # #443: --out always writes, so the next step can read it unconditionally
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(drop(text, objection_ids(text)))
        _say_left_out(text)
        print(f"wrote {args.out}")
    print("\n".join(summary_lines(text)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
