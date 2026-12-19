#!/usr/bin/env python3
"""What each phase of a pipeline run cost, by model, at list prices. Read-only.

For the model experiment of `ledger/token-spend.md` (C-143): the same kind of dossier is built with the
orchestrator on different models, and this prints one table per dossier to compare the arms.

It scans Claude Code transcripts (`<config dir>/projects/<project>/<session>.jsonl` and the sub-agent files under
`<session>/subagents/`). A pipeline session is one whose first user message is a pipeline command
(`/<plugin>:work-on W-012`, or the `<command-name>` tag the command becomes in the transcript).

The phase of a response is the one the NEXT `phase_checkpoint` call of its session names (a checkpoint closes the
work before it), the last checkpoint's after it, and `open` in a session with no checkpoint. A sub-agent's
responses take the phase of the moment it started. `measure_orchestrator_phases.py` reads the phase the same way.

Per API response (an assistant message id, counted once, with its last usage record):
    cost = input x in + output x out + cache read x read + cache write x (5 min, 1 h)   at PRICES, in dollars

With --root it adds, per dossier, the build-log lines that show rework: ARBITRATION, FIX, QUESTION, NOTICED,
WORKFLOW, red SUITE and GATES lines, and the size the PR gate recorded.

Usage: phase_model_cost.py [--config DIR ...] [--since YYYY-MM-DD] [--command work-on] [--dossier ID ...]
                           [--root REPO] [--json FILE]
       phase_model_cost.py --selftest
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import sys
import tempfile
import time

# Dollars per million tokens: (input, output, cache read, 5-minute cache write, 1-hour cache write).
PRICES = {"opus": (4, 20, 0.2, 5, 8), "sonnet": (2, 10, 0.1, 2.5, 4), "haiku": (0.1, 0.5, 0.01, 0.125, 0.2), "fable": (8, 40, 0.2, 10, 16)}
COMMANDS = "work-on|plan|fix-deferred|stub"
FIRST = re.compile(rf"^\s*/(?:[\w.-]+:)?({COMMANDS})\b[ \t]*(\S*)", re.M)
TYPED = re.compile(rf"<command-name>/?(?:[\w.-]+:)?({COMMANDS})</command-name>")
ARGS = re.compile(r"<command-args>\s*([^\s<]*)")
CHECKPOINT = "phase_checkpoint"
PHASE = re.compile(r"(?:Phase|Step)\s*(\w+)", re.I)
REWORK = ("ARBITRATION", "FIX", "QUESTION", "NOTICED", "WORKFLOW")


def family(model: str) -> str:
    return next((k for k in PRICES if k in (model or "")), "other")


def cost(model: str, usage: dict) -> float:
    """Dollars of one response at list prices; 0 for a model with no price here."""
    p = PRICES.get(family(model))
    if not p:
        return 0.0
    made = usage.get("cache_creation") or {}
    w1h = made.get("ephemeral_1h_input_tokens", 0)
    w5m = made.get("ephemeral_5m_input_tokens", usage.get("cache_creation_input_tokens", 0) - w1h)
    return (usage.get("input_tokens", 0) * p[0] + usage.get("output_tokens", 0) * p[1]
            + usage.get("cache_read_input_tokens", 0) * p[2] + max(w5m, 0) * p[3] + w1h * p[4]) / 1e6


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def timeline(path: str) -> tuple[dict, list]:
    """Of one transcript file: its API responses as {id: [model, usage, place, time, sidechain]} (the last usage
    record of an id wins, its first place stays) and its checkpoints as [(place, time, phase)], in file order."""
    out: dict = {}
    cps: list = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for place, line in enumerate(fh):
                if '"usage"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                msg = rec.get("message") if isinstance(rec, dict) else None
                if not isinstance(msg, dict) or rec.get("type") != "assistant" or not isinstance(msg.get("usage"), dict):
                    continue
                if msg.get("model") in (None, "<synthetic>"):
                    continue
                when = rec.get("timestamp") or ""
                mid = msg.get("id") or f"{path}:{place}"
                first = out.get(mid)
                out[mid] = [msg["model"], msg["usage"], first[2] if first else place, first[3] if first else when, bool(rec.get("isSidechain"))]
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use" and str(block.get("name", "")).endswith(CHECKPOINT):
                        named = PHASE.search(str((block.get("input") or {}).get("phase", "")))
                        cps.append((place, when, named.group(1) if named else "other"))
    except OSError:
        pass
    return out, cps


def phase_at(cps: list, place: int | None = None, when: str | None = None) -> str:
    """The phase of the first checkpoint at or after a point (PLACE in the file, or WHEN as a time), the last
    checkpoint's after it, and `open` when no checkpoint closed the work."""
    for at, time_, phase in cps:
        if (place is not None and at >= place) or (when and time_ >= when):
            return phase
    return cps[-1][2] if cps else "open"


def session_head(path: str) -> tuple[str, str] | None:
    """(command, dossier id) of a pipeline session, from its first user message; None for any other transcript."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"user"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict) or rec.get("type") != "user" or rec.get("isSidechain"):
                    continue
                text = text_of((rec.get("message") or {}).get("content"))
                if not text:
                    continue
                typed, bare = TYPED.search(text), FIRST.search(text)
                if typed:
                    return typed.group(1), (ARGS.search(text) or [None, ""])[1] or "?"
                return (bare.group(1), bare.group(2) or "?") if bare else None
    except OSError:
        pass
    return None


def scan(configs: list[str], since: float | None, command: str | None, dossiers: set[str]) -> dict:
    """{dossier: {(phase, role, model): [responses, dollars]}} over the pipeline sessions of CONFIGS."""
    out: dict = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0]))
    seen: set = set()
    for cfg in configs:
        for path in sorted(glob.glob(os.path.join(os.path.expanduser(cfg), "projects", "*", "*.jsonl"))):
            if since and os.path.getmtime(path) < since:
                continue
            head = session_head(path)
            if not head or (command and head[0] != command) or (dossiers and head[1] not in dossiers):
                continue
            rows, cps = timeline(path)
            files = [(rows, False)] + [(timeline(p)[0], True) for p in sorted(glob.glob(os.path.join(path[:-6], "subagents", "**", "*.jsonl"), recursive=True))]
            for found, agent in files:
                started = min((r[3] for r in found.values() if r[3]), default="")
                for mid, (model, usage, place, _when, side) in found.items():
                    if mid in seen:
                        continue
                    seen.add(mid)
                    phase = phase_at(cps, when=started) if agent else phase_at(cps, place=place)
                    cell = out[head[1]][(phase, "sub-agents" if agent or side else "orchestrator", model)]
                    cell[0] += 1
                    cell[1] += cost(model, usage)
    return out


def rework(root: str, dossier: str) -> dict:
    """Counts of the build-log lines that show rework, for one dossier of ROOT; {} when it has no file."""
    found = glob.glob(os.path.join(root, ".discovery", "dossiers", f"{dossier}-*.md"))
    if not found:
        return {}
    text = open(found[0], encoding="utf-8", errors="replace").read()
    section = re.search(r"^## Build log[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    log = section.group(1) if section else ""
    out = {k: len(re.findall(rf"^\s*-\s*{k}\b", log, re.M)) for k in REWORK}
    out["red runs"] = len(re.findall(r"^\s*-\s*(?:SUITE|GATES):.*\b(?:red|failed)\b", log, re.M))
    size = re.findall(r"^\s*-\s*SIZE: built ([\d,]+) production lines", log, re.M)
    if size:
        out["production lines"] = int(size[-1].replace(",", ""))
    return out


def block(title: str, cells: dict) -> list[str]:
    rows = [title, f"  {'phase':6} {'role':13} {'model':24} {'responses':>9} {'dollars':>9}"]
    for (phase, role, model), (n, dollars) in sorted(cells.items(), key=lambda kv: ((0, int(kv[0][0])) if kv[0][0].isdigit() else (1, 0), kv[0])):
        rows.append(f"  {phase:6} {role:13} {model:24} {n:9d} {dollars:9.2f}")
    return rows


def report(data: dict, root: str | None) -> str:
    """One block per dossier (its total, its rework lines with ROOT, a row per phase, role and model), then all of them."""
    rows: list[str] = []
    whole: dict = collections.defaultdict(lambda: [0, 0.0])
    for dossier in sorted(data):
        cells = data[dossier]
        for key, (n, dollars) in cells.items():
            whole[key][0] += n
            whole[key][1] += dollars
        rows += block(f"{dossier}: ${sum(v[1] for v in cells.values()):.2f} at list prices"
                      + "".join(f"; {k} {v}" for k, v in (rework(root, dossier) if root else {}).items()), cells)
    if len(data) > 1:
        rows += block(f"ALL {len(data)} dossiers: ${sum(v[1] for v in whole.values()):.2f} at list prices", whole)
    return "\n".join(rows) if rows else "no pipeline session found"


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            bad.append(name)
            print(f"FAIL {name} {detail}")

    usage = {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read_input_tokens": 10_000_000,
             "cache_creation_input_tokens": 300_000, "cache_creation": {"ephemeral_5m_input_tokens": 100_000, "ephemeral_1h_input_tokens": 200_000}}
    check("cost: Opus at list prices", abs(cost("claude-opus-5-5", usage) - (4 + 2 + 2 + 0.5 + 1.6)) < 1e-9, str(cost("claude-opus-5-5", usage)))
    check("cost: Sonnet at list prices", abs(cost("claude-sonnet-5-5", usage) - (2 + 1 + 1 + 0.25 + 0.8)) < 1e-9, str(cost("claude-sonnet-5-5", usage)))
    check("cost: a write with no split is a 5-minute write", abs(cost("claude-opus-5-5", {"cache_creation_input_tokens": 1_000_000}) - 5) < 1e-9)
    check("cost: a model with no price costs 0 here", cost("some-model", usage) == 0.0 and family("claude-haiku-5-5") == "haiku")
    cps = [(5, "t2", "3"), (9, "t5", "4")]
    check("phase: the next checkpoint names it, the last one after it, `open` with none",
          [phase_at(cps, place=1), phase_at(cps, place=5), phase_at(cps, place=6), phase_at(cps, place=12), phase_at([], place=1)] == ["3", "3", "4", "4", "open"]
          and [phase_at(cps, when="t1"), phase_at(cps, when="t3"), phase_at(cps, when="t9"), phase_at(cps, when="")] == ["3", "4", "4", "4"])

    def user(content) -> str:
        return json.dumps({"type": "user", "message": {"content": content}})

    def reply(mid: str, model: str, out: int, when: str = "", closes: str = "") -> str:
        content = [{"type": "tool_use", "name": "mcp__nav__phase_checkpoint", "input": {"phase": closes}}] if closes else []
        return json.dumps({"type": "assistant", "timestamp": when, "message": {"id": mid, "model": model, "usage": {"output_tokens": out}, "content": content}})

    with tempfile.TemporaryDirectory() as td:
        proj = os.path.join(td, "cfg", "projects", "p")
        os.makedirs(os.path.join(proj, "s1", "subagents"))
        with open(os.path.join(proj, "s1.jsonl"), "w") as fh:   # W-1: Phase 3 on Opus, then Phase 4 on Sonnet
            fh.write("\n".join([user("/asd:work-on W-1"), reply("m1", "claude-opus-5-5", 1000, "t1"), reply("m1", "claude-opus-5-5", 1_000_000, "t1"),
                                reply("m2", "<synthetic>", 5, "t1"), reply("m3", "claude-opus-5-5", 500_000, "t2", "Phase 3 — Mechanical check"),
                                reply("m4", "claude-sonnet-5-5", 1_000_000, "t4"), reply("m5", "claude-sonnet-5-5", 0, "t5", "Phase 4 — wave 1"),
                                reply("m6", "claude-sonnet-5-5", 100_000, "t6")]) + "\n")
        with open(os.path.join(proj, "s1", "subagents", "a1.jsonl"), "w") as fh:   # started after the Phase 3 checkpoint
            fh.write(reply("a1", "claude-sonnet-5-5", 1_000_000, "t3") + "\n")
        with open(os.path.join(proj, "s3.jsonl"), "w") as fh:   # the command as a tag, and no checkpoint
            fh.write("\n".join([user("<command-name>/asd:plan</command-name><command-args>ABC-1</command-args>"), reply("m7", "claude-opus-5-5", 1_000_000)]) + "\n")
        with open(os.path.join(proj, "s4.jsonl"), "w") as fh:   # not a pipeline session
            fh.write("\n".join([user("review this change, then run /asd:work-on W-9"), reply("m8", "claude-opus-5-5", 1_000_000)]) + "\n")
        with open(os.path.join(proj, "s5.jsonl"), "w") as fh:   # a resumed copy: m1 again, and one new response
            fh.write("\n".join([user([{"type": "text", "text": "/asd:work-on W-1"}]), reply("m1", "claude-opus-5-5", 1_000_000), reply("m9", "claude-opus-5-5", 100_000)]) + "\n")
        got = scan([os.path.join(td, "cfg")], None, None, set())
        w1 = {k: v for k, v in got["W-1"].items()}
        check("scan: a response id counts once, with its last usage; a synthetic reply is no response; the next checkpoint names the phase",
              w1.get(("3", "orchestrator", "claude-opus-5-5")) == [2, 30.0], str(w1))
        check("scan: work after the last checkpoint keeps its phase; a model change shows by phase", w1.get(("4", "orchestrator", "claude-sonnet-5-5")) == [3, 11.0], str(w1))
        check("scan: a sub-agent's responses take the phase of the moment it started", w1.get(("4", "sub-agents", "claude-sonnet-5-5")) == [1, 10.0], str(w1))
        check("scan: a response copied into a later file counts once; a session with no checkpoint is `open`", w1.get(("open", "orchestrator", "claude-opus-5-5")) == [1, 2.0], str(w1))
        check("scan: the command as a tag gives the command and the dossier", got.get("ABC-1", {}).get(("open", "orchestrator", "claude-opus-5-5")) == [1, 20.0], str(dict(got)))
        check("scan: a session that starts with other text is not a pipeline session", sorted(got) == ["ABC-1", "W-1"], str(sorted(got)))
        check("scan: --command and --dossier narrow it", list(scan([os.path.join(td, "cfg")], None, "plan", set())) == ["ABC-1"]
              and list(scan([os.path.join(td, "cfg")], None, None, {"W-1"})) == ["W-1"])
        os.makedirs(os.path.join(td, "r", ".discovery", "dossiers"))
        with open(os.path.join(td, "r", ".discovery", "dossiers", "W-1-x.md"), "w") as fh:
            fh.write("## Build log\n- ARBITRATION: a\n- ARBITRATION: b\n- SUITE: local on abc — 3 failed\n- GATES: run green on abc\n- SIZE: built 1,200 production lines (estimate 500)\n")
        check("rework: the lines that show rework are counted", rework(os.path.join(td, "r"), "W-1")
              == {"ARBITRATION": 2, "FIX": 0, "QUESTION": 0, "NOTICED": 0, "WORKFLOW": 0, "red runs": 1, "production lines": 1200}, str(rework(os.path.join(td, "r"), "W-1")))
        text = report(got, os.path.join(td, "r"))
        check("report: one block per dossier, phases in order, then all dossiers",
              "W-1: $53.00 at list prices; ARBITRATION 2" in text and text.index("  3      orchestrator") < text.index("  4      orchestrator") < text.index("  open   orchestrator  claude-opus-5-5                  1      2.00")
              and "ALL 2 dossiers: $73.00 at list prices" in text, text)
    print(f"selftest: {len(bad)} failure(s)")
    return 1 if bad else 0


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", action="append", help="a Claude Code config dir (default: every ~/.claude* that holds projects/)")
    ap.add_argument("--since", help="only transcripts changed on or after this date (YYYY-MM-DD)")
    ap.add_argument("--command", help="only this command: work-on, plan, fix-deferred, stub")
    ap.add_argument("--dossier", action="append", default=[], help="only this dossier (repeat for several)")
    ap.add_argument("--root", help="the repository, to add the rework lines of each dossier's build log")
    ap.add_argument("--json", help="also write the numbers to this file")
    a = ap.parse_args()
    configs = a.config or [d for d in glob.glob(os.path.expanduser("~/.claude*")) if os.path.isdir(os.path.join(d, "projects"))]
    since = time.mktime(time.strptime(a.since, "%Y-%m-%d")) if a.since else None
    data = scan(configs, since, a.command, set(a.dossier))
    print(report(data, a.root))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({d: [{"phase": p, "role": r, "model": m, "responses": n, "dollars": round(c, 4)} for (p, r, m), (n, c) in cells.items()]
                       for d, cells in data.items()}, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
