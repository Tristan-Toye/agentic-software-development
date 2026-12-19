#!/usr/bin/env python3
"""Where the orchestrator rules: the ruling lines of the build log, by phase. Read-only.

For the referee experiment of `ledger/token-spend.md` (C-145). A ruling line is a build-log line of a kind that
`scripts/hooks/referee_guard.py` names (RULING_KIND). This script reads a build-log write with the guard's own
reader, so the measure and the check count the same lines.

It scans the main-session transcripts of Claude Code (`<config dir>/projects/<project>/<session>.jsonl`). In each
pipeline session it takes every build-log write (`dossier_edit.py log`, the `phase_checkpoint` tool) and gives each
ruling line the phase that `phase_model_cost.py` gives a response at that place: the one the next checkpoint names.
It prints counts and kind names, never the text of a line. A write the session was refused is counted too: the
count is of the rulings the orchestrator made.

Usage: rulings_by_phase.py [--config DIR ...] [--since YYYY-MM-DD] [--command work-on] [--json FILE]
       rulings_by_phase.py --selftest
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "scripts", "hooks"))
import phase_model_cost as pmc  # noqa: E402
import referee_guard as guard  # noqa: E402


def session_rulings(path: str, since: str, seen: set) -> list[tuple[str, str, int]]:
    """(phase, kind, place of the write in the file) of every ruling line one main-session transcript wrote, in file
    order. SEEN holds the ids of the tool calls already counted: a resumed session repeats the records of the one
    before it."""
    cps: list = []
    found: list[tuple[int, str]] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for place, line in enumerate(fh):
                if '"tool_use"' not in line or not ("dossier_edit.py" in line or pmc.CHECKPOINT in line):
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict) or rec.get("type") != "assistant" or rec.get("isSidechain"):
                    continue
                if (rec.get("timestamp") or "9")[:10] < since:
                    continue
                for block in (rec.get("message") or {}).get("content") or []:
                    if not isinstance(block, dict) or block.get("type") != "tool_use" or block.get("id") in seen:
                        continue
                    seen.add(block.get("id"))
                    name = str(block.get("name", ""))
                    args = block.get("input") if isinstance(block.get("input"), dict) else {}
                    if name.endswith(pmc.CHECKPOINT):
                        named = pmc.PHASE.search(str(args.get("phase", "")))
                        cps.append((place, "", named.group(1) if named else "other"))
                    found += [(place, guard.kind_of(x)) for x in guard.call_lines(name, args)[0] if guard.is_ruling(x)]
    except OSError:
        pass
    return [(pmc.phase_at(cps, place=place), kind, place) for place, kind in found]


def scan(configs: list[str], since: str, command: str) -> dict:
    """{"sessions", "dossiers", "writes", "phases": {phase: {kind: count}}} over the pipeline sessions of COMMAND.
    A write is one response that carries one or more ruling lines: the rulings a session would send in one question."""
    phases: dict = collections.defaultdict(collections.Counter)
    seen: set = set()
    sessions, writes, dossiers = 0, 0, set()
    for cfg in configs:
        for path in sorted(glob.glob(os.path.join(cfg, "projects", "*", "*.jsonl"))):
            head = pmc.session_head(path)
            if not head or head[0] != command:
                continue
            rulings = session_rulings(path, since, seen)
            if rulings:
                sessions += 1
                dossiers.add(head[1])
            writes += len({place for _, _, place in rulings})
            for phase, kind, _ in rulings:
                phases[phase][kind] += 1
    return {"sessions": sessions, "dossiers": len(dossiers), "writes": writes, "phases": {p: dict(c) for p, c in phases.items()}}


def report(data: dict) -> str:
    phases = data["phases"]
    total = sum(sum(c.values()) for c in phases.values())
    each = total / data["dossiers"] if data["dossiers"] else 0.0
    out = [f"sessions {data['sessions']}, dossiers {data['dossiers']}, ruling lines {total} in {data['writes']} writes ({each:.1f} lines for each dossier)",
           "phase  lines  share  kinds"]
    for phase in sorted(phases, key=lambda p: (not p.isdigit(), int(p) if p.isdigit() else 0, p)):
        count = sum(phases[phase].values())
        kinds = ", ".join(f"{k} {n}" for k, n in sorted(phases[phase].items(), key=lambda kv: (-kv[1], kv[0])))
        out.append(f"{phase:>5}  {count:>5}  {100 * count / total:4.0f}%  {kinds}")
    return "\n".join(out)


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            failures.append(name)
            print(f"FAIL {name} {detail}".rstrip())

    def user(text: str) -> str:
        return json.dumps({"type": "user", "message": {"role": "user", "content": text}})

    def call(ident: str, name: str, when: str = "2026-12-10T10:00:00Z", **args) -> str:
        return json.dumps({"type": "assistant", "timestamp": when, "message": {"role": "assistant", "model": "claude-opus-5-5", "content": [
            {"type": "tool_use", "id": ident, "name": name, "input": args}]}})

    log = "python3 /p/scripts/dossier_edit.py log .discovery/dossiers/W-1.md"
    tool = f"mcp__plugin_x_nav__{pmc.CHECKPOINT}"
    with tempfile.TemporaryDirectory() as td:
        proj = os.path.join(td, "cfg", "projects", "p")
        os.makedirs(proj)
        with open(os.path.join(proj, "s1.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join([
                user("/x:work-on W-1"),
                call("t0", "Bash", when="2026-12-01T10:00:00Z", command=f"{log} 'ARBITRATION: before the window'"),
                call("t1", "Bash", command=f"{log} 'GAP-RULING: P2 — fill it' 'SUITE: local green'"),
                call("t2", tool, phase="Phase 4 — wave 1", summary="s", log=["RULING: keep the member", "RETURNED: P1"]),
                call("t3", "Bash", command=f"{log} 'ARBITRATION: test_x — the test is wrong' 'ARBITRATION: test_y — the body is wrong'"),
                call("t4", tool, phase="Phase 6 — round 1", summary="s"),
                call("t5", "Bash", command=f"{log} 'OWNER-RULING: the owner chose B' 'PROOF-RULING: the shot shows it'"),
            ]) + "\n")
        with open(os.path.join(proj, "s2.jsonl"), "w", encoding="utf-8") as fh:   # a resumed session repeats t3
            fh.write("\n".join([user("/x:work-on W-1"), call("t3", "Bash", command=f"{log} 'ARBITRATION: test_x — the test is wrong'")]) + "\n")
        with open(os.path.join(proj, "s3.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join([user("/x:plan W-2"), call("t9", "Bash", command=f"{log} 'RULING: a plan ruling'")]) + "\n")
        got = scan([os.path.join(td, "cfg")], "2026-12-08", "work-on")
        check("a ruling line takes the phase the next checkpoint names, the last one's after it",
              got["phases"] == {"4": {"GAP-RULING": 1, "RULING": 1}, "6": {"ARBITRATION": 2, "PROOF-RULING": 1}}, str(got["phases"]))
        check("a repeated call and another command's session are not counted; the owner's ruling is no ruling",
              got["sessions"] == 1 and got["dossiers"] == 1 and got["writes"] == 4, str(got))
        check("--since leaves out the lines before it", scan([os.path.join(td, "cfg")], "2026-11-01", "work-on")["phases"]["4"].get("ARBITRATION") == 1)
        text = report(got)
        check("the report gives the total, the share and the kinds", "ruling lines 5 in 4 writes (5.0 lines for each dossier)" in text and "    6      3    60%  ARBITRATION 2, PROOF-RULING 1" in text, text)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", action="append", help="a Claude Code config dir (default: every ~/.claude* that holds projects/)")
    ap.add_argument("--since", default="", help="only the lines written on or after this date (YYYY-MM-DD)")
    ap.add_argument("--command", default="work-on", help="the command: work-on (default), plan, fix-deferred, stub")
    ap.add_argument("--json", help="also write the numbers to this file")
    a = ap.parse_args()
    configs = a.config or [d for d in glob.glob(os.path.expanduser("~/.claude*")) if os.path.isdir(os.path.join(d, "projects"))]
    data = scan(configs, a.since, a.command)
    print(report(data))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
