#!/usr/bin/env python3
"""Replay benchmark for review changes: past dossiers, frozen at the commit the round-1 review saw.

A change to the Phase 7 lenses (a prompt, a signal script, a reviewer memory block) can only
be judged against what reviews are known to have been right about. The dossiers of finished
builds hold that: the round-1 ledger says which change requests were accepted or proven
(worth finding), which were demoted or overruled (noise the reviewer should not refile), and
`POST-MERGE` / `CI-FIX` / deferred bug lines say which bugs review missed. This script turns
those dossiers into cases (`build`), scores a new review's findings against one case
(`score`), and aggregates the scores of many cases (`report`). A case is only trusted when
its head and base commits resolve in the repository and the round-1 ledger paths really are
in `base..head`; every other dossier is listed under `rejected` with the reason, never
dropped silently.

Ledger parsing lives in `review_ledger.py` (same directory) and is imported, not copied.

# Usage

    review_bench.py build --root REPO --out bench.json [--max-cases N] [--min-score F=0.5]
    review_bench.py score --bench bench.json --case DOSSIER --findings FILE.json [--window 15] [--json]
    review_bench.py report --bench bench.json --results DIR
    review_bench.py --selftest

`build` prints counts only (cases kept, rejected by reason, expected per lens, negatives,
escapes). `FILE.json` for `score` is a list of `{lens, kind, path, line, claim}`. A finding
`hit`s an expected entry or escape when the path is equal and both lines exist and differ by
at most `--window`; it is `near` when only the path matches; a finding that hits a negative
(demoted, overruled or refuted) is a `refile`. Each finding counts once, hit before refile
before near. Lens is not compared when matching (a style finding that points at the lines an
architecture request named still found them) but findings are counted per their own lens.
`score --json` writes what `report` reads: one `<case>.json` per case in the results dir.

Exit codes: 0 ok, 1 selftest failure, 2 usage error or unreadable input.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import review_ledger as rl  # noqa: E402

SHA_RE = re.compile(r"(?<![0-9A-Za-z])([0-9a-f]{7,12})(?![0-9A-Za-z])")
BASE_FORMS = (
    re.compile(r"(?:→|->)\s*`?([0-9A-Za-z][\w./~^-]*)"),
    re.compile(r"\bbase(?:line)?\s+`?([0-9A-Za-z][\w./~^-]*)"),
    re.compile(r"\bfrom\s+`?([0-9A-Za-z][\w./~^-]*)"),
    re.compile(r"`?([0-9a-f]{7,12})\.\.\.?"),
)
ORIGIN_FALLBACKS = ("origin/HEAD", "origin/development", "origin/main", "origin/production")
EXPECTED_FINALS = ("resolved", "accepted", "proven")
NEGATIVE_FINALS = ("demoted", "overruled", "refuted")


def git(root: str, *args: str) -> str | None:
    try:
        res = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout if res.returncode == 0 else None


def is_commit(root: str, rev: str) -> bool:
    return git(root, "cat-file", "-e", f"{rev}^{{commit}}") is not None


NOT_A_HEAD = ("CONTRACT COMMIT", "BASELINE", "CONTRACT-REVIEW")


def find_head(root: str, entries: list[str]) -> str | None:
    """Last resolvable commit named before the first round-1 ledger line, best line kind first."""
    tiers: list[list[str]] = [[], [], [], []]
    for entry in entries:
        shas = [s for s in SHA_RE.findall(entry) if re.search(r"\d", s) and re.search(r"[a-f]", s)]
        if not shas:
            continue
        if entry.startswith("WORKFLOW: phase7-review r1"):
            on = re.findall(r"\bon\s+`?([0-9a-f]{7,12})\b", entry)
            tiers[0].extend(on or shas)
        elif entry.startswith("BLAST-RADIUS"):
            tiers[1].extend(shas)
        elif entry.startswith("SUITE"):
            tiers[2].extend(shas)
        # A contract commit or a baseline is where the build started, never the
        # head a reviewer read: scoring a review of the stub is meaningless.
        if not entry.startswith(NOT_A_HEAD):
            tiers[3].extend(shas)
    for tier in tiers:
        for sha in reversed(tier):
            if is_commit(root, sha):
                return sha
    return None


def find_base(root: str, entries: list[str], head: str, baseline: str | None = None) -> str | None:
    """A rev named on a BASELINE/BLAST-RADIUS line, else the front-matter baseline_commit, else the merge-base with the default branch."""
    for entry in reversed([e for e in entries if e.startswith(("BASELINE:", "BLAST-RADIUS:"))]):
        for form in BASE_FORMS:
            for rev in reversed(form.findall(entry)):
                if rev.lower() in ("head", "the", "a") or rev.startswith(head):
                    continue
                if is_commit(root, rev):
                    return rev
    if baseline and not head.startswith(baseline) and is_commit(root, baseline):
        return baseline
    for origin in ORIGIN_FALLBACKS:
        out = git(root, "merge-base", head, origin)
        if out and out.strip():
            return out.strip()
    return None


def case_entry(rec: dict[str, Any]) -> dict[str, Any]:
    return {k: rec[k] for k in ("id", "lens", "kind", "path", "line", "claim")}


def build_case(root: str, did: str, parsed: rl.Parsed, min_score: float) -> tuple[dict[str, Any] | None, str]:
    r1 = [r for r in parsed.records if r["round_filed"] == 1]
    if not r1 or parsed.first_r1 is None:
        return None, "no-round-1"
    before = parsed.entries[:parsed.first_r1]
    head = find_head(root, before)
    if not head:
        return None, "no-head"
    base = find_base(root, before, head, parsed.baseline)
    if not base:
        return None, "no-base"
    diff = git(root, "diff", "--name-only", f"{base}..{head}")
    if diff is None:
        return None, "git-error"
    changed = diff.split()
    paths = sorted({r["path"] for r in r1 if r["path"]})
    if not paths:
        return None, "no-paths"
    score = sum(1 for p in paths if any(rl.same_path(p, c) for c in changed)) / len(paths)
    if score < min_score:
        return None, "low-score"
    return {
        "dossier": did, "head": head, "base": base, "score": round(score, 3), "date": r1[0]["date"],
        "expected": [case_entry(r) for r in r1 if r["final"] in EXPECTED_FINALS],
        "negatives": [case_entry(r) for r in r1 if r["final"] in NEGATIVE_FINALS],
        "escapes": [{k: e[k] for k in ("kind", "text", "paths")} for e in parsed.escapes],
    }, ""


def cmd_build(args: argparse.Namespace) -> int:
    parsed, repo = rl.load(args.root)
    cases: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    for did, p in parsed:
        if not p.records:
            continue
        if args.max_cases and len(cases) >= args.max_cases:
            break
        case, reason = build_case(args.root, did, p, args.min_score)
        if case:
            cases.append(case)
        else:
            rejected.append({"dossier": did, "reason": reason})
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"repo": repo, "root": os.path.abspath(args.root), "min_score": args.min_score,
                   "cases": cases, "rejected": rejected}, fh, indent=1)
    exp = Counter(e["lens"] for c in cases for e in c["expected"])
    print(f"{repo}: cases kept {len(cases)}, rejected {len(rejected)}")
    print("rejected by reason: " + (", ".join(f"{k} {v}" for k, v in Counter(r['reason'] for r in rejected).items()) or "none"))
    print("expected per lens: " + ", ".join(f"{lens} {exp[lens]}" for lens in rl.LENSES))
    print(f"negatives: {sum(len(c['negatives']) for c in cases)}, escapes: {sum(len(c['escapes']) for c in cases)}")
    print(f"wrote {args.out}")
    return 0


def match(finding: dict[str, Any], path: str, line: int | None, window: int) -> str | None:
    """'hit' (same path, lines within window), 'near' (same path only) or None."""
    if not rl.same_path(str(finding.get("path") or ""), path):
        return None
    fl = finding.get("line")
    if isinstance(fl, int) and isinstance(line, int) and abs(fl - line) <= window:
        return "hit"
    return "near"


def escape_locations(escape: dict[str, Any]) -> list[tuple[str, int | None]]:
    out = []
    for token in escape["paths"]:
        path, _, line = token.partition(":")
        out.append((path, int(line) if line.isdigit() else None))
    return out


def best(kinds: list[str | None]) -> str | None:
    return "hit" if "hit" in kinds else "near" if "near" in kinds else None


def score_case(case: dict[str, Any], findings: list[dict[str, Any]], window: int) -> dict[str, Any]:
    lenses: dict[str, dict[str, Any]] = {lens: {"expected": 0, "hit": 0, "near": 0, "filed": 0, "unmatched": 0, "refiles": 0}
                                         for lens in rl.LENSES}
    for exp in case["expected"]:
        res = best([match(f, exp["path"], exp["line"], window) for f in findings])
        row = lenses[exp["lens"]]
        row["expected"] += 1
        if res:
            row[res] += 1
    esc = {"total": len(case["escapes"]), "hit": 0, "near": 0}
    for e in case["escapes"]:
        res = best([match(f, p, ln, window) for f in findings for p, ln in escape_locations(e)])
        if res:
            esc[res] += 1
    for f in findings:
        lens = rl.LENS_ALIAS.get(str(f.get("lens")), str(f.get("lens")))
        row = lenses.setdefault(lens, {"expected": 0, "hit": 0, "near": 0, "filed": 0, "unmatched": 0, "refiles": 0})
        row["filed"] += 1
        kinds = [match(f, x["path"], x["line"], window) for x in case["expected"]]
        kinds += [match(f, p, ln, window) for e in case["escapes"] for p, ln in escape_locations(e)]
        neg = best([match(f, n["path"], n["line"], window) for n in case["negatives"]])
        if "hit" in kinds:
            continue
        if neg == "hit":
            row["refiles"] += 1
        elif "near" in kinds:
            continue
        else:
            row["unmatched"] += 1
    for row in lenses.values():
        row["recall"] = round(row["hit"] / row["expected"], 3) if row["expected"] else None
    return {"case": case["dossier"], "lenses": lenses, "escapes": esc}


def fmt_rate(num: int, den: int) -> str:
    return f"{num / den:.0%}" if den else "n/a"


def print_table(result: dict[str, Any]) -> None:
    print(f"{'lens':<13}{'expected':>9}{'hit':>5}{'near':>6}{'recall':>8}{'filed':>7}{'unmatched':>10}{'refiles':>8}")
    for lens, r in result["lenses"].items():
        print(f"{lens:<13}{r['expected']:>9}{r['hit']:>5}{r['near']:>6}{fmt_rate(r['hit'], r['expected']):>8}"
              f"{r['filed']:>7}{r['unmatched']:>10}{r['refiles']:>8}")
    e = result["escapes"]
    print(f"escapes: {e['total']} total, {e['hit']} hit, {e['near']} near")


def read_json(path: str) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"cannot read {path}: {exc}") from exc


def cmd_score(args: argparse.Namespace) -> int:
    bench = read_json(args.bench)
    case = next((c for c in bench["cases"] if c["dossier"].lower() == args.case.lower()), None)
    findings = read_json(args.findings)
    if case is None or not isinstance(findings, list):
        print(f"case {args.case} not in bench or findings is not a list", file=sys.stderr)
        return 2
    result = score_case(case, findings, args.window)
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        print(f"case {case['dossier']} (head {case['head']}, base {case['base']})")
        print_table(result)
    return 0


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    total: dict[str, Any] = {"lenses": {lens: Counter() for lens in rl.LENSES}, "escapes": Counter()}
    for res in results:
        for lens, row in res["lenses"].items():
            for k in ("expected", "hit", "near", "filed", "unmatched", "refiles"):
                total["lenses"].setdefault(lens, Counter())[k] += row[k]
        for k in ("total", "hit", "near"):
            total["escapes"][k] += res["escapes"][k]
    for row in total["lenses"].values():
        for k in ("expected", "hit", "near", "filed", "unmatched", "refiles"):
            row.setdefault(k, 0)
        row["recall"] = round(row["hit"] / row["expected"], 3) if row["expected"] else None
    total["escapes"] = {k: total["escapes"][k] for k in ("total", "hit", "near")}
    total["lenses"]["TOTAL"] = {k: sum(r[k] for l, r in total["lenses"].items() if l != "TOTAL")
                                for k in ("expected", "hit", "near", "filed", "unmatched", "refiles")}
    t = total["lenses"]["TOTAL"]
    t["recall"] = round(t["hit"] / t["expected"], 3) if t["expected"] else None
    return total


def cmd_report(args: argparse.Namespace) -> int:
    bench = read_json(args.bench)
    if not os.path.isdir(args.results):
        print(f"not a directory: {args.results}", file=sys.stderr)
        return 2
    results = [read_json(os.path.join(args.results, n)) for n in sorted(os.listdir(args.results)) if n.endswith(".json")]
    results = [r for r in results if isinstance(r, dict) and "lenses" in r and "case" in r]
    scored = {r["case"] for r in results}
    print(f"cases scored: {len(scored)} of {len(bench['cases'])} in the bench")
    print_table(aggregate(results))
    return 0


# ---------------------------------------------------------------- selftest

def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        print(f"{'PASS' if ok else 'FAIL'}: {name}")
        if not ok:
            failures.append(name)

    case = {"dossier": "W-1", "head": "h", "base": "b",
            "expected": [{"id": "CR-style-1", "lens": "style", "kind": "CR", "path": "src/a.rs", "line": 10, "claim": "x"},
                         {"id": "CR-style-2", "lens": "style", "kind": "CR", "path": "src/b.rs", "line": 5, "claim": "y"},
                         {"id": "CR-performance-1", "lens": "performance", "kind": "CR", "path": "src/c.rs", "line": None, "claim": "z"}],
            "negatives": [{"id": "CR-style-3", "lens": "style", "kind": "CR", "path": "src/d.rs", "line": 40, "claim": "n"}],
            "escapes": [{"kind": "POST-MERGE", "text": "t", "paths": ["src/e.rs:100"]}, {"kind": "CI-FIX", "text": "t", "paths": ["src/f.rs"]}]}
    findings = [{"lens": "style", "path": "src/a.rs", "line": 20, "claim": ""},
                {"lens": "style", "path": "src/b.rs", "line": 90, "claim": ""},
                {"lens": "arch", "path": "src/c.rs", "line": 3, "claim": ""},
                {"lens": "style", "path": "src/d.rs", "line": 45, "claim": ""},
                {"lens": "style", "path": "src/e.rs", "line": 110, "claim": ""},
                {"lens": "style", "path": "src/zzz.rs", "line": 1, "claim": ""}]
    res = score_case(case, findings, 15)
    st, pf = res["lenses"]["style"], res["lenses"]["performance"]
    check("a contract commit or baseline is never the head",
          find_head(".", ["BASELINE MOVED: was `HEAD~0`", "CONTRACT COMMIT: `%s` on feat/x" % (git(".", "rev-parse", "--short=9", "HEAD") or "").strip()]) is None)
    check("hit within window", st["hit"] == 1)
    check("same path far line is near", st["near"] == 1)
    check("missing expected line is near", pf["near"] == 1 and pf["hit"] == 0)
    check("recall", st["recall"] == 0.5)
    check("refile of a negative", st["refiles"] == 1)
    check("unmatched finding", st["unmatched"] == 1)
    check("findings counted per own lens", st["filed"] == 5 and res["lenses"]["architecture"]["filed"] == 1)
    check("escape hit and near", res["escapes"] == {"total": 2, "hit": 1, "near": 0})
    agg = aggregate([res, res])
    check("report totals", agg["lenses"]["TOTAL"]["expected"] == 6 and agg["lenses"]["TOTAL"]["hit"] == 2)

    with tempfile.TemporaryDirectory() as tmp:
        # Fixed dates make the two commit ids the same on every run: `find_head` reads a
        # short id only when it holds a digit and a letter, and a random one is all digits
        # about once in forty runs.
        fixed = {**os.environ, "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"}

        def g(*a: str) -> str:
            return subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *a],
                                  capture_output=True, text=True, check=True, env=fixed).stdout.strip()
        g("init", "-q", "-b", "main")
        os.makedirs(os.path.join(tmp, "src"))
        with open(os.path.join(tmp, "src", "a.rs"), "w") as fh:
            fh.write("one\n")
        g("add", "."), g("commit", "-q", "-m", "base")
        base = g("rev-parse", "--short=8", "HEAD")
        with open(os.path.join(tmp, "src", "a.rs"), "a") as fh:
            fh.write("two\n")
        g("commit", "-q", "-am", "head")
        head = g("rev-parse", "--short=8", "HEAD")
        mixed = all(re.search(r"\d", x) and re.search(r"[a-f]", x) for x in (base, head))
        check(f"the fixture's commit ids hold a digit and a letter ({base}, {head})", mixed)
        ddir = os.path.join(tmp, ".discovery", "dossiers")
        os.makedirs(ddir)
        log = (f"---\ncreated: 2026-01-01\n---\n## Build log\n- BASELINE: stamped from {base}\n"
               f"- BLAST-RADIUS: 1 file at {head}\n"
               f"- WORKFLOW: phase7-review r1 run wf_1 (style) on {head}.\n"
               "- r1 style: CR-style-1 tidy it — src/a.rs:2 — accepted\n"
               "- r1 style: CR-style-2 other — src/a.rs:1 — demoted (why)\n- POST-MERGE: broke src/a.rs:1\n")
        with open(os.path.join(ddir, "W-9-x.md"), "w") as fh:
            fh.write(log)
        with open(os.path.join(ddir, "W-8-bad.md"), "w") as fh:
            fh.write("## Build log\n- r1 style: CR-style-1 q — src/a.rs:2 — accepted\n")
        out = os.path.join(tmp, "bench.json")
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_build(argparse.Namespace(root=tmp, out=out, max_cases=0, min_score=0.5))
        bench = read_json(out)
        check("build keeps the resolvable case", [c["dossier"] for c in bench["cases"]] == ["W-9"])
        c = bench["cases"][0]
        check("head and base resolved", c["head"] == head and c["base"] == base and c["score"] == 1.0)
        check("expected, negative, escape", len(c["expected"]) == 1 and len(c["negatives"]) == 1 and len(c["escapes"]) == 1)
        check("rejected with reason", bench["rejected"] == [{"dossier": "W-8", "reason": "no-head"}])
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build")
    b.add_argument("--root", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--max-cases", type=int, default=0)
    b.add_argument("--min-score", type=float, default=0.5)
    s = sub.add_parser("score")
    s.add_argument("--bench", required=True)
    s.add_argument("--case", required=True)
    s.add_argument("--findings", required=True)
    s.add_argument("--window", type=int, default=15)
    s.add_argument("--json", action="store_true")
    r = sub.add_parser("report")
    r.add_argument("--bench", required=True)
    r.add_argument("--results", required=True)
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.cmd:
        ap.error("a subcommand or --selftest is required")
    try:
        if args.cmd == "build":
            return cmd_build(args)
        return {"score": cmd_score, "report": cmd_report}[args.cmd](args)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
