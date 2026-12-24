#!/usr/bin/env python3
"""Turn the Phase 7 ledger lines of every dossier build log into one record per change request, defect or objection.

Phase 7 writes what the review passes (defects, design, or architecture, simplicity and surface
in the deep layout; tests when due) asked for as
one-line ledger entries in a dossier's `## Build log`, and later lines say what became of
each: resolved, demoted, merged into another, overruled by an arbitration. A dossier built
before the passes names the lens of that time (style, architecture, performance, correctness,
security, ux): those names stay readable. An objection is read from its own lines: `OBJECTION:`
files it, `OBJECTION-AMENDED:` resolves it, and a `FACT-RULED: objection` line overrules it
(`not-a-defect`, `third-party`, `owner-accepted`) or defers it (`follow-up`). That history is
the only evidence of which review requests were worth acting on, and it is scattered over
hundreds of free-form lines. This script reads it back into structured records so that
(a) a reviewer can be told, before it starts, what was already demoted or overruled on the
same code (`for-paths`), and (b) a benchmark can replay past reviews against what the owner
and the build actually accepted (`review_bench.py` imports this module).

The parse is deliberately forgiving about what real logs look like: lens aliases (`arch`,
`perf`), ids such as `CR-arch-2`, claims that themselves contain ` — `, ledger lines wrapped
over several lines, nested bullets, and ids mentioned on `ARBITRATION` / `RULING` /
`PROVISIONAL-RULING` / `CONFLICTS` / `ROUTING` / `DEFECT-FIXED` / `DEFECT-SETTLED` /
`DEFECT-RULED` / `D-<n>` lines. A record is marked `overruled` only when a ruling line names
the id with clear wording near it; every other mention stays in `rulings` without changing
`final`. Review lines that escaped (`POST-MERGE`, `CI-FIX`, `STUB-FIX`, and deferred `D-n`
items of kind bug or latent-bug) are collected separately as `escapes`: the bugs review
missed.

# Usage

    review_ledger.py extract --root REPO [--out FILE.json] [--dossier ID ...]
    review_ledger.py summary --root REPO
    review_ledger.py for-paths --root REPO --paths P [P ...] [--lens L] [--max N=20] [--field]
    review_ledger.py --selftest

`extract` prints a summary only (dossiers parsed, records per lens and per final, unparsed
ledger-looking lines with up to 5 samples) and writes the full records to `--out`.
`summary` prints per lens: filed, accepted+resolved, demoted, overruled, defects, and the
acted-on rate `(accepted+resolved+proven)/(all with a known final)`. `for-paths` prints the
reviewer memory block: the demoted, overruled or refuted records on the given paths, minus
those expired because the file is gone or has churned past half its current size since the
record's date; the last line is `REVIEW-LEDGER: <n> entries for <k> paths (<m> expired)` or
`REVIEW-LEDGER: none for <k> paths`. `--field` wraps it as a `REVIEW_LEDGER: |` payload block.

Exit codes: 0 ok, 1 selftest failure, 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# The passes of today (`review_shards.LAYOUTS`), then the lenses of the dossiers built before them.
# `facts` is not a lens: it is the ledger name of the requests `fact_gate.py --crs` writes.
LENSES = ("defects", "reuse", "journey", "whole", "design", "simplicity", "surface",
          "style", "architecture", "performance", "correctness", "security", "tests", "ux", "facts")
LENS_ALIAS = {"defects": "defects", "reuse": "reuse", "journey": "journey", "whole": "whole", "design": "design", "simplicity": "simplicity", "surface": "surface",
              "style": "style", "architecture": "architecture", "arch": "architecture",
              "performance": "performance", "perf": "performance", "correctness": "correctness",
              "security": "security", "sec": "security", "tests": "tests", "test": "tests", "ux": "ux",
              "facts": "facts"}
FINALS = ("resolved", "accepted", "demoted", "merged", "not-resolved", "proven", "refuted",
          "deferred", "overruled", "unknown")
LENS_RE = "|".join(LENS_ALIAS)
LEDGER_RE = re.compile(rf"^r(\d+)[a-z]?\s+({LENS_RE}):\s*(.*)$", re.S)
ID_RE = re.compile(rf"\b(CR|DEFECT)-(?:({LENS_RE})-)?(\d+)\b")
FULL_ID_RE = re.compile(rf"\b(CR|DEFECT)-({LENS_RE})-(\d+)\b")
RULING_RE = re.compile(r"^(ARBITRATION|PROVISIONAL-RULING|RULING|CONFLICTS|ROUTING|"
                       r"DEFECT-FIXED|DEFECT-SETTLED|DEFECT-RULED)\b")
ESCAPE_RE = re.compile(r"^(POST-MERGE|CI-FIX|STUB-FIX)\b")
# An objection has lines of its own (`fact_gate.py` holds the change on them): filed, amended, ruled.
OBJ_ID = r"OBJECTION-([a-z]+)-(?:r(\d+)-)?\d+"
OBJ_DASH = r"\s+(?:—|–|--)\s+"
OBJ_FILED_RE = re.compile(r"^OBJECTION:\s*(%s)%s(\S+)%s(blocking|should-fix)%s(.+)$" % (OBJ_ID, OBJ_DASH, OBJ_DASH, OBJ_DASH), re.S)
OBJ_AMENDED_RE = re.compile(r"^OBJECTION-AMENDED:\s*(%s)%s(.+)$" % (OBJ_ID, OBJ_DASH), re.S)
OBJ_RULED_RE = re.compile(r"^FACT-RULED:\s*objection\s+(%s)%s([a-z-]+):\s*(.+)$" % (OBJ_ID, OBJ_DASH), re.S)
OBJ_RULED = {"not-a-defect": "overruled", "third-party": "overruled", "owner-accepted": "overruled", "follow-up": "deferred"}
DEFERRED_RE = re.compile(r"(?:^|[\s(])D-(\d+)\s+([a-z][a-z-]*)\b")
OVERRULE_RE = re.compile(r"\b(overrid\w*|overrul\w*|rejected|declin\w*|withdrawn|not applied|"
                         r"dropped|stands against)\b", re.I)
PATH_RE = re.compile(r"((?:[\w.-]+/)*[\w.-]+\.[A-Za-z][A-Za-z0-9]{0,5})(?::(\d+))?")
PATH_START_RE = re.compile(r"^`?" + PATH_RE.pattern)
SRC_EXT = {"rs", "py", "cs", "sh", "ts", "tsx", "js", "go", "toml", "yaml", "yml", "sql", "tf",
           "md", "json", "plist", "rb", "java", "kt", "swift", "cfg", "ini", "html", "css"}
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
STATUS_WORDS = {"accepted": "accepted", "demoted": "demoted", "merged": "merged",
                "declined": "overruled", "withdrawn": "overruled", "rejected": "overruled"}
STATUS_RE = re.compile(r"\b(accepted|demoted|merged|declined|withdrawn|rejected)\b", re.I)
DEFINITE_RE = re.compile(r"^(not resolved|resolved|proven|refuted|accepted|demoted|merged|"
                         r"declined|withdrawn|rejected)\b", re.I)


@dataclass
class Parsed:
    """One dossier: its records, escapes, build-log entries and unparsed lines."""
    records: list[dict[str, Any]] = field(default_factory=list)
    escapes: list[dict[str, Any]] = field(default_factory=list)
    entries: list[str] = field(default_factory=list)
    first_r1: int | None = None
    unparsed: list[str] = field(default_factory=list)
    baseline: str | None = None


def norm_id(kind: str, lens: str | None, num: str, default_lens: str | None) -> str | None:
    lens = LENS_ALIAS.get(lens or "", default_lens)
    return f"{kind}-{lens}-{num}" if lens else None


def dossier_id(filename: str) -> str:
    m = re.match(r"^([A-Za-z]+-\d+)", filename)
    return m.group(1) if m else os.path.splitext(filename)[0]


def split_text(text: str) -> tuple[str, list[str]]:
    """Return the front matter and the logical build-log entries (wrapped lines joined)."""
    lines = text.splitlines()
    front = ""
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                front = "\n".join(lines[1:i])
                break
    start = next((i for i, ln in enumerate(lines) if re.match(r"^##\s+Build log\b", ln)), None)
    if start is None:
        return front, []
    entries: list[str] = []
    fence = False
    open_entry = False
    for ln in lines[start + 1:]:
        if re.match(r"^##\s", ln):
            break
        if ln.strip().startswith("```"):
            fence = not fence
            open_entry = False
            continue
        if fence:
            continue
        m = re.match(r"^\s*[-*]\s+(.*)$", ln)
        if m:
            entries.append(m.group(1).strip())
            open_entry = True
        elif not ln.strip():
            open_entry = False
        elif open_entry:
            entries[-1] += " " + ln.strip()
    return front, entries


def find_paths(text: str) -> list[str]:
    """Every `path:line` or source path in the text, in order, without duplicates."""
    seen: list[str] = []
    for m in PATH_RE.finditer(text):
        ext = m.group(1).rsplit(".", 1)[-1].lower()
        if ext in SRC_EXT and (ext != "md" or "/" in m.group(1)):
            token = m.group(1) + (f":{m.group(2)}" if m.group(2) else "")
            if token not in seen:
                seen.append(token)
    return seen


def parse_filing(rest: str) -> tuple[str, str, int | None, str | None]:
    """Split a filing segment into (claim, path, line, status) — status None when absent."""
    parts = [p.strip() for p in rest.split(" — ")]
    idx, match = None, None
    for i in range(len(parts) - 1, 0, -1):
        m = PATH_START_RE.match(parts[i])
        if m:
            idx, match = i, m
            break
    if idx is not None and match is not None:
        claim = " — ".join(parts[:idx])
        tail = " — ".join([parts[idx][match.end():]] + parts[idx + 1:])
    else:
        allm = list(PATH_RE.finditer(rest))
        withline = [m for m in allm if m.group(2)]
        match = (withline or allm[:1] or [None])[-1] if (withline or allm) else None
        if match is not None and match.group(1).rsplit(".", 1)[-1].lower() not in SRC_EXT:
            match = None
        if match is not None:
            claim, tail = rest[:match.start()], rest[match.end():]
        else:
            claim = " — ".join(parts[:-1]) if len(parts) > 1 else rest
            tail = parts[-1] if len(parts) > 1 else rest
    path = match.group(1) if match else ""
    line = int(match.group(2)) if match and match.group(2) else None
    sm = STATUS_RE.search(tail)
    return claim.strip(" —`"), path, line, sm.group(1).lower() if sm else None


def classify(rest: str) -> tuple[str, str]:
    """Event status and its text for the text that follows an id on a ledger line."""
    rest = rest.lstrip(" :—-")
    low = rest.lower()
    if low.startswith("not resolved"):
        return "not-resolved", rest[12:].strip(" —")
    for word in ("resolved", "proven", "refuted"):
        if re.match(rf"^{word}\b", low):
            return word, rest[len(word):].strip(" —")
    if low.startswith(("subsumed", "superseded")) or ("merged into" in low and re.search(r"\bsame as\b", low)):
        return "merged", rest
    return "", rest


def expand_numbers(first: str, tail: str) -> tuple[list[str], int]:
    """`1..8` or `1,2,3` after an id's first number: all numbers, and the characters consumed."""
    rng = re.match(r"^\.\.(\d+)", tail)
    if rng and 0 < int(rng.group(1)) - int(first) < 50:
        return [str(n) for n in range(int(first), int(rng.group(1)) + 1)], rng.end()
    lst = re.match(r"^((?:,\d+)+)\b", tail)
    if lst:
        return [first] + lst.group(1).split(",")[1:], lst.end()
    return [first], 0


def segments(body: str, default_lens: str) -> list[tuple[str, str]]:
    """Split a ledger body into (normalised id, text after the id) per id that starts a segment."""
    starts = []
    for m in ID_RE.finditer(body):
        before = body[:m.start()]
        if not before.strip() or re.search(r"[;,.]\s+$", before):
            nums, used = expand_numbers(m.group(3), body[m.end():])
            ids = [norm_id(m.group(1), m.group(2), n, default_lens) for n in nums]
            if ids[0]:
                starts.append((m, ids, m.end() + used))
    out = []
    for i, (m, ids, after) in enumerate(starts):
        end = starts[i + 1][0].start() if i + 1 < len(starts) else len(body)
        rest = body[after:end].strip(" ;,")
        out.extend((nid, rest) for nid in ids if nid)
    return out


def final_of(events: list[dict[str, Any]]) -> str:
    state = "unknown"
    for ev in events:
        s = {"declined": "overruled", "withdrawn": "overruled", "rejected": "overruled"}.get(ev["status"], ev["status"])
        if s in ("filed", "note"):
            continue
        if s == "accepted" and state in ("resolved", "proven"):
            continue
        state = s
    return state


def first_date(front: str, entries: list[str]) -> str | None:
    for chunk in (front, "\n".join(entries)):
        m = DATE_RE.search(chunk)
        if m:
            return m.group(1)
    return None


def parse_dossier(path: str, repo: str) -> Parsed:
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    front, entries = split_text(text)
    did = dossier_id(os.path.basename(path))
    date = first_date(front, entries)
    bm = re.search(r"^baseline_commit:\s*['\"]?([0-9a-f]{7,40})", front, re.M)
    parsed = Parsed(entries=entries, baseline=bm.group(1) if bm else None)
    recs: dict[str, dict[str, Any]] = {}
    for n, entry in enumerate(entries):
        om = OBJ_FILED_RE.match(entry)
        if om:
            if om.group(1) not in recs and om.group(2) in LENS_ALIAS:
                where = PATH_START_RE.match(om.group(4))
                recs[om.group(1)] = {
                    "repo": repo, "dossier": did, "dossier_path": path, "date": date,
                    "lens": LENS_ALIAS[om.group(2)], "id": om.group(1), "kind": "OBJECTION",
                    "round_filed": int(om.group(3) or 1), "claim": re.sub(r"\s*\(r\d+ [^()]*\)$", "", " ".join(om.group(6).split())),
                    "path": where.group(1) if where else "", "line": int(where.group(2)) if where and where.group(2) else None,
                    "severity": om.group(5), "events": [{"round": int(om.group(3) or 1), "status": "filed", "text": entry[:200]}],
                    "rulings": [], "final": "unknown"}
            continue
        am, rm = OBJ_AMENDED_RE.match(entry), OBJ_RULED_RE.match(entry)
        if am or rm:
            rec = recs.get((am or rm).group(1))  # type: ignore[union-attr]
            status = "resolved" if am else OBJ_RULED.get(rm.group(4), "")  # type: ignore[union-attr]
            if rec is not None and status:
                rec["events"].append({"round": rec["round_filed"], "status": status, "text": entry[:200]})
                if rm:
                    rec["rulings"].append({"kind": "FACT-RULED", "text": entry[:300]})
            continue
        lm = LEDGER_RE.match(entry)
        if lm:
            rnd, lens, body = int(lm.group(1)), LENS_ALIAS[lm.group(2)], lm.group(3)
            segs = segments(body, lens)
            if not segs:
                if ID_RE.search(body):
                    parsed.unparsed.append(entry)
                continue
            if rnd == 1 and parsed.first_r1 is None:
                parsed.first_r1 = n
            for nid, rest in segs:
                status, text_ = classify(rest)
                rec = recs.get(nid)
                is_new = rec is None
                if rec is None:
                    rec = recs[nid] = {
                        "repo": repo, "dossier": did, "dossier_path": path, "date": date,
                        "lens": nid.split("-")[1], "id": nid, "kind": nid.split("-")[0],
                        "round_filed": rnd, "claim": "", "path": "", "line": None,
                        "events": [], "rulings": [], "final": "unknown"}
                if not status:
                    claim, p, ln, st = parse_filing(rest)
                    if not rec["claim"]:
                        rec["claim"], rec["path"], rec["line"] = claim, p, ln
                    elif not rec["path"] and p:
                        rec["path"], rec["line"] = p, ln
                    status = {"accepted": "accepted", "demoted": "demoted", "merged": "merged"}.get(st or "", "")
                    status = status or STATUS_WORDS.get(st or "", "filed" if is_new else "note")
                    text_ = rest
                    if status == "filed":
                        parsed.unparsed.append(entry)
                rec["events"].append({"round": rnd, "status": status, "text": text_[:200]})
            continue
        km = RULING_RE.match(entry)
        dm = DEFERRED_RE.search(entry)
        if km or dm:
            kind = km.group(1) if km else f"D-{dm.group(1)}"
            mentions = list(FULL_ID_RE.finditer(entry))
            for i, m in enumerate(mentions):
                nid = norm_id(m.group(1), m.group(2), m.group(3), None)
                rec = recs.get(nid or "")
                if rec is None or any(r["text"] == entry[:300] for r in rec["rulings"]):
                    continue
                rec["rulings"].append({"kind": kind, "text": entry[:300]})
                stop = mentions[i + 1].start() if i + 1 < len(mentions) else len(entry)
                window = entry[m.end():min(stop, m.end() + 80)]
                if km and OVERRULE_RE.search(window) and "evidence" not in rec:
                    rec["evidence"] = entry[:300]
        if ESCAPE_RE.match(entry):
            parsed.escapes.append({"dossier": did, "kind": ESCAPE_RE.match(entry).group(1),  # type: ignore[union-attr]
                                   "text": entry[:300], "paths": find_paths(entry)})
        elif dm and dm.group(2) in ("bug", "latent-bug") and not km:
            parsed.escapes.append({"dossier": did, "kind": f"deferred-{dm.group(2)}",
                                   "text": entry[:300], "paths": find_paths(entry)})
    for rec in recs.values():
        rec["final"] = final_of(rec["events"])
        if "evidence" in rec and rec["final"] in ("accepted", "unknown", "not-resolved"):
            rec["final"] = "overruled"
        elif rec["final"] in ("accepted", "not-resolved") and any(r["kind"].startswith("D-") for r in rec["rulings"]):
            rec["final"] = "deferred"
        parsed.records.append(rec)
    return parsed


def load(root: str, only: list[str] | None = None) -> tuple[list[tuple[str, Parsed]], str]:
    """Parse every dossier under root; returns [(dossier id, Parsed)] and the repo name."""
    ddir = os.path.join(root, ".discovery", "dossiers")
    if not os.path.isdir(ddir):
        raise FileNotFoundError(f"no dossier directory: {ddir}")
    repo = os.path.basename(os.path.abspath(root))
    wanted = {o.lower() for o in only or []}
    out = []
    for name in sorted(os.listdir(ddir)):
        if not name.endswith(".md") or (wanted and dossier_id(name).lower() not in wanted):
            continue
        out.append((dossier_id(name), parse_dossier(os.path.join(ddir, name), repo)))
    return out, repo


def same_path(a: str, b: str) -> bool:
    """Equal paths, or one is a trailing path-component suffix of the other."""
    a, b = a.lstrip("./"), b.lstrip("./")
    return bool(a and b) and (a == b or a.endswith("/" + b) or b.endswith("/" + a))


def stats(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for lens in LENSES:
        rs = [r for r in records if r["lens"] == lens]
        c = Counter(r["final"] for r in rs)
        defects = [r for r in rs if r["kind"] == "DEFECT"]
        known = sum(v for k, v in c.items() if k != "unknown")
        acted = c["accepted"] + c["resolved"] + c["proven"]
        out[lens] = {"filed": len(rs), "accepted+resolved": c["accepted"] + c["resolved"],
                     "demoted": c["demoted"], "overruled": c["overruled"],
                     "defects_proven": sum(1 for r in defects if r["final"] == "proven"),
                     "defects_other": sum(1 for r in defects if r["final"] != "proven"),
                     "acted_on": round(acted / known, 3) if known else None}
    return out


def cmd_extract(args: argparse.Namespace) -> int:
    parsed, repo = load(args.root, args.dossier)
    records = [r for _, p in parsed for r in p.records]
    escapes = [e for _, p in parsed for e in p.escapes]
    unparsed = [u for _, p in parsed for u in p.unparsed]
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"repo": repo, "root": os.path.abspath(args.root), "records": records,
                       "escapes": escapes}, fh, indent=1)
    with_ledger = sum(1 for _, p in parsed if p.records)
    print(f"dossiers parsed: {len(parsed)} ({with_ledger} with ledger lines), records: {len(records)}, escapes: {len(escapes)}")
    print("per lens:  " + ", ".join(f"{lens} {sum(1 for r in records if r['lens'] == lens)}" for lens in LENSES))
    c = Counter(r["final"] for r in records)
    print("per final: " + ", ".join(f"{f} {c[f]}" for f in FINALS if c[f]))
    print(f"unparsed ledger-looking lines: {len(unparsed)}")
    for u in unparsed[:5]:
        print(f"  {u[:160]}")
    if args.out:
        print(f"wrote {args.out}")
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    parsed, repo = load(args.root)
    records = [r for _, p in parsed for r in p.records]
    print(f"{repo}: {len(records)} records")
    print(f"{'lens':<13}{'filed':>6}{'acc+res':>9}{'demoted':>9}{'overrul':>9}{'def-prov':>9}{'def-oth':>9}{'acted-on':>10}")
    for lens, s in stats(records).items():
        rate = "n/a" if s["acted_on"] is None else f"{s['acted_on']:.0%}"
        print(f"{lens:<13}{s['filed']:>6}{s['accepted+resolved']:>9}{s['demoted']:>9}{s['overruled']:>9}"
              f"{s['defects_proven']:>9}{s['defects_other']:>9}{rate:>10}")
    return 0


def churn_expired(root: str, rel: str, since: str) -> bool:
    """True when the lines added+deleted on rel since `since` exceed half its current size."""
    try:
        with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
            size = sum(1 for _ in fh)
        res = subprocess.run(["git", "-C", root, "log", f"--since={since}", "--numstat", "--format=", "--", rel],
                             capture_output=True, text=True, timeout=60, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    total = 0
    for ln in res.stdout.splitlines():
        a, _, rest = ln.partition("\t")
        d = rest.partition("\t")[0]
        if a.isdigit() and d.isdigit():
            total += int(a) + int(d)
    return total > size / 2


def cmd_for_paths(args: argparse.Namespace) -> int:
    parsed, _ = load(args.root)
    records = [r for _, p in parsed for r in p.records
               if r["final"] in ("demoted", "overruled", "refuted") and (not args.lens or r["lens"] == LENS_ALIAS.get(args.lens, args.lens))]
    lines: list[str] = []
    expired = kept = 0
    for r in records:
        given = next((p for p in args.paths if same_path(p, r["path"])), None)
        if given is None:
            continue
        if not os.path.exists(os.path.join(args.root, given)) or (r["date"] and churn_expired(args.root, given, r["date"])):
            expired += 1
            continue
        if kept >= args.max:
            continue
        kept += 1
        loc = f"{given}:{r['line']}" if r["line"] else given
        lines.append(f"{loc}  {r['lens']}  {r['id']} ({r['dossier']}, {r['date']})  {r['final']} — {r['claim'][:140]}")
        ruling = r.get("evidence") or next((x["text"] for x in r["rulings"]), "")
        if ruling:
            lines.append(f"  ruling: {ruling[:200]}")
    k = len(args.paths)
    lines.append(f"REVIEW-LEDGER: {kept} entries for {k} paths ({expired} expired)" if kept else f"REVIEW-LEDGER: none for {k} paths")
    if args.field:
        lines = ["REVIEW_LEDGER: |"] + ["  " + ln for ln in lines]
    print("\n".join(lines))
    return 0


# ---------------------------------------------------------------- selftest

FIXTURE = """---
id: W-117
created: 2026-03-02
---
## Problem
x
## Build log
- BASELINE: abc
- r1 style: CR-style-1 extract the helper — used by a — b — src/a.rs:10-20 — accepted
- r1 perf: CR-perf-1 index the scan — src/b.rs:5 — demoted (no input scale stated)
- r1 arch: CR-arch-1 contain panics (drain
  always completes) — src/c.rs:7 — accepted, routed
- r1 architecture: CR-architecture-2 same as CR-style-1 — src/a.rs:10 — merged into CR-style-1
- r1 architecture: DEFECT-architecture-1 proven — test_x red on abc1234
- r1 tests: CR-tests-1 flaky sleep — src/t.rs:3 — accepted
- r1 style: CR-style-2 rename it — src/d.rs:9 — accepted
- r1 style: CR-style-3 no status here — src/e.rs:1
- r1 style: PASS, zero change requests
- r2 style: CR-style-1 resolved; CR-style-2 not resolved — still wrong
- r2 architecture: CR-arch-1 resolved
- PROVISIONAL-RULING: CR-style-2 declined under LRN-0097, fixture duplication stays
- ARBITRATION: CR-tests-1 vs CR-style-1 are unrelated, kept
- POST-MERGE: fix in src/z.rs:44 after a crash
- D-3 latent-bug swallowed error — src/y.rs:12
- D-4 architecture duplicated insert
- r1 design: CR-design-1 name the unit — src/b.rs:9 — accepted
- r1 defects: DEFECT-defects-1 proven — test_y red on abc1234
- OBJECTION: OBJECTION-design-1 — src/b.rs:40 — should-fix — the catalog returns its load time, and no caller reads it (r1 design s1)
- OBJECTION: OBJECTION-design-2 — `src/b.rs:70` — blocking — the loader retries, and the caller retries too (r1 design s1)
- OBJECTION: OBJECTION-design-r2-1 — src/f.rs:3 — should-fix — the flag has one value (r2 design)
- OBJECTION: OBJECTION-design-3 — src/b.rs:90 — should-fix — nobody answered this one (r1 design s1)
- OBJECTION-AMENDED: OBJECTION-design-1 — abc1234 the contract drops loaded_at
- FACT-RULED: objection OBJECTION-design-2 — not-a-defect: the caller at src/c.rs:7 passes retries 0, so one layer retries
- FACT-RULED: objection OBJECTION-design-r2-1 — follow-up: ENG-140 removes the flag with the client
"""


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        print(f"{'PASS' if ok else 'FAIL'}: {name}")
        if not ok:
            failures.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        ddir = os.path.join(tmp, ".discovery", "dossiers")
        os.makedirs(ddir)
        with open(os.path.join(ddir, "W-117-sample.md"), "w", encoding="utf-8") as fh:
            fh.write(FIXTURE)
        parsed, repo = load(tmp)
        p = parsed[0][1]
        recs = {r["id"]: r for r in p.records}
        check("dossier id from file name", recs["CR-style-1"]["dossier"] == "W-117")
        check("date from front matter", recs["CR-style-1"]["date"] == "2026-03-02")
        check("claim keeps inner em dash", recs["CR-style-1"]["claim"] == "extract the helper — used by a — b")
        check("path and line range", (recs["CR-style-1"]["path"], recs["CR-style-1"]["line"]) == ("src/a.rs", 10))
        check("resolved after accepted", recs["CR-style-1"]["final"] == "resolved")
        check("perf alias demoted", recs["CR-performance-1"]["final"] == "demoted")
        check("arch alias and wrapped line", recs["CR-architecture-1"]["final"] == "resolved" and "drain always" in recs["CR-architecture-1"]["claim"])
        check("merged", recs["CR-architecture-2"]["final"] == "merged")
        check("defect proven", recs["DEFECT-architecture-1"]["final"] == "proven")
        check("not resolved then ruling overrules", recs["CR-style-2"]["final"] == "overruled" and "LRN-0097" in recs["CR-style-2"]["evidence"])
        check("doubtful mention keeps final", recs["CR-tests-1"]["final"] == "accepted" and len(recs["CR-tests-1"]["rulings"]) == 1)
        check("no status counted unparsed", len(p.unparsed) == 1 and "no status" in p.unparsed[0])
        check("escapes: post-merge and latent-bug only", [e["kind"] for e in p.escapes] == ["POST-MERGE", "deferred-latent-bug"])
        check("escape paths", p.escapes[0]["paths"] == ["src/z.rs:44"] and p.escapes[1]["paths"] == ["src/y.rs:12"])
        check("first round-1 entry index", p.first_r1 == 1)
        check("the passes of today are lenses of the ledger", recs["CR-design-1"]["final"] == "accepted" and recs["DEFECT-defects-1"]["final"] == "proven")
        check("an amended objection is resolved, with its place and claim",
              recs["OBJECTION-design-1"]["final"] == "resolved" and (recs["OBJECTION-design-1"]["path"], recs["OBJECTION-design-1"]["line"]) == ("src/b.rs", 40)
              and recs["OBJECTION-design-1"]["claim"] == "the catalog returns its load time, and no caller reads it" and recs["OBJECTION-design-1"]["kind"] == "OBJECTION")
        check("an objection ruled not-a-defect is overruled, and its ruling is kept",
              recs["OBJECTION-design-2"]["final"] == "overruled" and "src/c.rs:7" in recs["OBJECTION-design-2"]["rulings"][0]["text"] and recs["OBJECTION-design-2"]["severity"] == "blocking")
        check("a later round's objection is a record of its own, and a follow-up defers it",
              recs["OBJECTION-design-r2-1"]["final"] == "deferred" and recs["OBJECTION-design-r2-1"]["round_filed"] == 2)
        check("an objection nobody answered has no final", recs["OBJECTION-design-3"]["final"] == "unknown")
        st = stats(p.records)
        check("acted-on rate", st["style"]["acted_on"] == 0.5)
        check("same_path suffix", same_path("a/b/c.rs", "c.rs") and not same_path("a/bc.rs", "c.rs"))
        ns = argparse.Namespace(root=tmp, paths=["src/b.rs", "src/missing.rs"], lens=None, max=20, field=True)
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_for_paths(ns)
        check("for-paths drops files that no longer exist", "REVIEW-LEDGER: none for 2 paths" in buf.getvalue())
        os.makedirs(os.path.join(tmp, "src"))
        with open(os.path.join(tmp, "src", "b.rs"), "w", encoding="utf-8") as fh:
            fh.write("x\n" * 10)
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_for_paths(ns)
        out = buf.getvalue()
        check("for-paths prints field block, and an overruled objection on the path is in it with its ruling",
              out.startswith("REVIEW_LEDGER: |") and "demoted — index the scan" in out and "2 entries for 2 paths (0 expired)" in out
              and "src/b.rs:70  design  OBJECTION-design-2 (W-117, 2026-03-02)  overruled — the loader retries, and the caller retries too" in out
              and "ruling: FACT-RULED: objection OBJECTION-design-2 — not-a-defect: the caller at src/c.rs:7" in out and "OBJECTION-design-1" not in out)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    ex = sub.add_parser("extract")
    ex.add_argument("--root", required=True)
    ex.add_argument("--out")
    ex.add_argument("--dossier", nargs="+")
    sm = sub.add_parser("summary")
    sm.add_argument("--root", required=True)
    fp = sub.add_parser("for-paths")
    fp.add_argument("--root", required=True)
    fp.add_argument("--paths", nargs="+", required=True)
    fp.add_argument("--lens")
    fp.add_argument("--max", type=int, default=20)
    fp.add_argument("--field", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.cmd:
        ap.error("a subcommand or --selftest is required")
    try:
        return {"extract": cmd_extract, "summary": cmd_summary, "for-paths": cmd_for_paths}[args.cmd](args)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
