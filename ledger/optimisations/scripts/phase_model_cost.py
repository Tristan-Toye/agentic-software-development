#!/usr/bin/env python3
"""What each phase of a pipeline run cost, by model, at list prices. Read-only.

For the model experiment of `ledger/token-spend.md` (C-143): the same kind of dossier is built with the
orchestrator on different models, and this prints one table per dossier to compare the arms.

It scans Claude Code transcripts (`<config dir>/projects/<project>/<session>.jsonl` and the sub-agent files under
`<session>/subagents/`). A pipeline session is one whose first user message is a pipeline command
(`/<plugin>:work-on W-012`, or the `<command-name>` tag the command becomes in the transcript). The run it belongs to
(the "dossier" of every table) is the argument of the command: a dossier or ticket id, with the `D-<n>` items after
it. A `/plan the description in <brief file>` session, which the runner starts from a brief, takes the name of the
brief file: every session of one run gets the same first message, so the sessions of one run share one key. The key
is all that tells two runs apart: a dossier built a second time under the same id, or two sessions with no argument
(key `?`), are one run here, and their phase runs are added up.

The phase of a response is the one the NEXT `phase_checkpoint` call of its session names (a checkpoint closes the
work before it), the last checkpoint's after it, and `open` in a session with no checkpoint. A sub-agent's
responses take the phase of the moment it started. `measure_orchestrator_phases.py` reads the phase the same way.

Per API response (an assistant message id, counted once, with its last usage record):
    cost = input x in + output x out + cache read x read + cache write x (5 min, 1 h)   at PRICES, in dollars

With --root it adds, per dossier, the build-log lines that show rework: ARBITRATION, FIX, QUESTION, NOTICED,
WORKFLOW, red SUITE and GATES lines, and the size the PR gate recorded.

Window: --since and --until each take YYYY-MM-DD (local midnight) or an ISO 8601 time with an offset, for example
2026-12-19T17:50:43+01:00. --until is exclusive. The window applies to the time of each response (the `timestamp` of
its record), not to the date of the file. The change time of a file is only a fast first filter: a file that last
changed more than --lookback days (default 14) before --since is skipped. The files of the lookback hold the earlier
responses of a phase run that --since cuts; without them such a phase run would look whole. A phase run that began
earlier than the lookback and went on after --since in another file is not seen as cut: raise --lookback when a run
can be that long.

A phase run is all responses of one (command, dossier, phase), over every session file and sub-agent file. Two commands
on one dossier id are two different phase runs. A phase run counts when ALL its dated responses are inside
[since, until). A phase run with dated responses inside and outside is "cut by the window": it is left out of every
number, and the summary says how many were cut and the dollars of their dated responses inside the window. A phase run
with no dated response inside is outside the window: it is left out and not counted as cut. A response with no
usable timestamp cannot be placed. It belongs to its phase run, it does not decide the test, and it is counted as
undated. Without --since and --until every phase run counts.

The per-dossier report and --json hold only the phase runs that count. They keep one block per dossier: the phase runs
of two commands on one dossier id are shown in the same block. --no-dossiers leaves the dossier blocks out of stdout
(they name dossier ids). --json still names them.

--summary FILE writes one JSON object with only numbers, command names, phase names, roles and model ids (no dossier id,
no path, no session id), so it can be stored as a checkpoint. A phase name is a number with at most one letter (`6P`),
`open`, or `other` for a checkpoint that names no such phase. A model id that is not of the form `claude-...` is
written `other`. Per command it holds the totals, the tokens, the split by role and by model, one entry per phase (the
distribution over its phase runs: median, quartiles, mean), the complete runs, and the responses of a model with no
price here (they count as 0 dollars). A complete run is a dossier of which no phase run of the command is cut and which
has a counted phase run of the last phase of the command (LAST_PHASE: 9 for work-on, 8 for plan, 9 for stub, 7 for
fix-deferred). Its numbers are the totals of the dossier. A short table of the same numbers is also printed.

--compare FILE reads a summary written earlier (the checkpoint) and prints, for each command in both, the complete runs
and each phase in both: runs, median dollars per run and median responses per run, before -> now, with the change in
percent, for all roles and for the orchestrator alone. A line with fewer than 5 runs on either side is marked (few
runs). It says so first when the two sides are not measured the same way: other prices, another last phase, or
responses of a model with no price. It does not change the exit code.

Reading a comparison: a window shorter than a run is long holds mostly the runs that end quickly, so their median is
too low. Compare the phases first (a phase run is short), and the complete runs only over windows of a similar length.

Usage: phase_model_cost.py [--config DIR ...] [--since WHEN] [--until WHEN] [--lookback DAYS] [--command work-on]
                           [--dossier ID ...] [--root REPO] [--json FILE] [--no-dossiers] [--summary FILE] [--compare FILE]
       phase_model_cost.py --selftest
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta

# Dollars per million tokens: (input, output, cache read, 5-minute cache write, 1-hour cache write).
PRICES = {"opus": (4, 20, 0.2, 5, 8), "sonnet": (2, 10, 0.1, 2.5, 4), "haiku": (0.1, 0.5, 0.01, 0.125, 0.2), "fable": (8, 40, 0.2, 10, 16)}
COMMANDS = "work-on|plan|fix-deferred|stub"
ITEMS = r"(?:[ \t]+D-\d+)*"   # the deferred items after a dossier id: `W-012 D-3 D-5` is another run than `W-012`
LAST_PHASE = {"work-on": "9", "plan": "8", "stub": "9", "fix-deferred": "7"}   # the last phase or step of each command's own document
# the command opens the message: a command quoted on a later line, or `/plan-b`, starts no pipeline session
FIRST = re.compile(rf"\A\s*/(?:[\w.-]+:)?({COMMANDS})(?=\s|\Z)[ \t]*(\S*{ITEMS})")
TYPED = re.compile(rf"<command-name>/?(?:[\w.-]+:)?({COMMANDS})</command-name>")
ARGS = re.compile(rf"<command-args>\s*([^\s<]*{ITEMS})")
BRIEF = re.compile(r"\bthe description in (\S+)")   # the runner's `/plan the description in <brief file>` (run_dossier.py)
CHECKPOINT = "phase_checkpoint"
PHASE = re.compile(r"(?:Phase|Step)\s*([0-9]{1,2}[A-Za-z]?)\b", re.I)   # `Phase 4`, `Step 6P`; any other word is no phase name
MODEL_ID = re.compile(r"claude-[a-z0-9.-]+")
REWORK = ("ARBITRATION", "FIX", "QUESTION", "NOTICED", "WORKFLOW")


def family(model: str) -> str:
    return next((k for k in PRICES if k in (model or "")), "other")


def public_model(model: str) -> str:
    """A model id as the summary may hold it: an id of the form `claude-...`, else `other` (the name of a custom
    deployment can say whose it is)."""
    return model if MODEL_ID.fullmatch(model or "") else "other"


TOKENS = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h")   # the order of PRICES
FEW = 5   # a comparison line with fewer runs than this on either side is marked
LOOKBACK = 14.0   # days before --since from which files are still read, to see the start of a phase run that --since cuts


def tokens_of(usage: dict) -> tuple:
    """Of one usage record: (input, output, cache read, 5-minute cache write, 1-hour cache write) tokens."""
    made = usage.get("cache_creation") or {}
    w1h = made.get("ephemeral_1h_input_tokens", 0)
    w5m = made.get("ephemeral_5m_input_tokens", usage.get("cache_creation_input_tokens", 0) - w1h)
    return (usage.get("input_tokens", 0), usage.get("output_tokens", 0), usage.get("cache_read_input_tokens", 0), max(w5m, 0), w1h)


def price(model: str, tokens: tuple) -> float:
    """Dollars of TOKENS at list prices; 0 for a model with no price here."""
    p = PRICES.get(family(model))
    return sum(n * rate for n, rate in zip(tokens, p)) / 1e6 if p else 0.0


def cost(model: str, usage: dict) -> float:
    """Dollars of one response at list prices; 0 for a model with no price here."""
    return price(model, tokens_of(usage))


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


def run_key(arg: str, text: str) -> str:
    """The key of the run a session belongs to (the "dossier" of every table): the argument of the command (a dossier
    or ticket id, with the `D-<n>` items after it), the name of the brief file when the runner started `/plan the
    description in <brief file>`, and `?` for no argument."""
    brief = BRIEF.search(text) if arg == "the" else None
    return os.path.basename(brief.group(1)) if brief else arg or "?"


def session_head(path: str) -> tuple[str, str] | None:
    """(command, run key) of a pipeline session, from its first user message; None for any other transcript."""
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
                    return typed.group(1), run_key((ARGS.search(text) or [None, ""])[1], text)
                return (bare.group(1), run_key(bare.group(2), text)) if bare else None
    except OSError:
        pass
    return None


def moment(text: str) -> datetime:
    """A --since or --until value: YYYY-MM-DD is local midnight; an ISO 8601 time needs an offset. Raises ValueError."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return datetime.strptime(text, "%Y-%m-%d").astimezone()
    got = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    if got.tzinfo is None:
        raise ValueError(f"{text!r} has no offset; write YYYY-MM-DD or a time like 2026-12-19T17:50:43+01:00")
    return got


def when_of(text: str) -> datetime | None:
    """The time of a response record, or None when it has none that can be read."""
    try:
        got = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError:
        return None
    return got if got.tzinfo else None


def collect(configs: list[str], since: float | None, command: str | None, dossiers: set[str], window: tuple = (None, None)) -> dict:
    """{(command, dossier, phase): phase run} over the pipeline sessions of CONFIGS. SINCE is a file change time (a fast
    filter: main passes --since less the lookback). WINDOW is (since, until) as aware times or None. A phase run is {"cells": {(role, model): [responses,
    dollars, then the five token counts]}, "undated": responses with no usable time, "outside": a dated response is
    outside the window, "inside": dollars of its dated responses inside the window, "within": how many those are}."""
    lo, hi = window
    runs: dict = {}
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
                for mid, (model, usage, place, when, side) in found.items():
                    if mid in seen:
                        continue
                    seen.add(mid)
                    phase = phase_at(cps, when=started) if agent else phase_at(cps, place=place)
                    run = runs.setdefault((head[0], head[1], phase), {"cells": {}, "undated": 0, "outside": False, "inside": 0.0, "within": 0})
                    tokens = tokens_of(usage)
                    dollars = price(model, tokens)
                    cell = run["cells"].setdefault(("sub-agents" if agent or side else "orchestrator", model), [0, 0.0, 0, 0, 0, 0, 0])
                    cell[0] += 1
                    cell[1] += dollars
                    for i, n in enumerate(tokens):
                        cell[2 + i] += n
                    at = when_of(when)
                    if at is None:
                        run["undated"] += 1
                    elif (lo and at < lo) or (hi and at >= hi):
                        run["outside"] = True
                    else:
                        run["inside"] += dollars
                        run["within"] += 1
    return runs


def by_dossier(runs: dict) -> dict:
    """{dossier: {(phase, role, model): [responses, dollars]}} over the phase runs that count."""
    out: dict = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0]))
    for (_command, dossier, phase), run in runs.items():
        if run["outside"]:
            continue
        for (role, model), cell in run["cells"].items():
            out[dossier][(phase, role, model)][0] += cell[0]
            out[dossier][(phase, role, model)][1] += cell[1]
    return out


def scan(configs: list[str], since: float | None, command: str | None, dossiers: set[str], window: tuple = (None, None)) -> dict:
    """{dossier: {(phase, role, model): [responses, dollars]}} over the pipeline sessions of CONFIGS."""
    return by_dossier(collect(configs, since, command, dossiers, window))


def phase_order(phase: str) -> tuple:
    return (0, int(phase), phase) if phase.isdigit() else (1, 0, phase)


def dist(values: list) -> dict:
    """Median, quartiles (inclusive method) and mean of VALUES, rounded; nulls for no value."""
    if not values:
        return {"median": None, "p25": None, "p75": None, "mean": None}
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive") if len(values) > 1 else (values[0],) * 3
    return {"median": round(statistics.median(values), 4), "p25": round(q1, 4), "p75": round(q3, 4), "mean": round(statistics.fmean(values), 4)}


def bucket() -> dict:
    return {"responses": 0, "dollars": 0.0, "tokens": dict.fromkeys(TOKENS, 0)}


def add(into: dict, cell: list) -> None:
    into["responses"] += cell[0]
    into["dollars"] += cell[1]
    for name, n in zip(TOKENS, cell[2:]):
        into["tokens"][name] += n


def rounded(b: dict) -> dict:
    return {"responses": b["responses"], "dollars": round(b["dollars"], 4), "tokens": dict(b["tokens"])}


def roles() -> dict:
    return {"orchestrator": bucket(), "sub-agents": bucket()}


def summarise(runs: dict, since: str | None, until: str | None, lookback: float | None = None) -> dict:
    """The aggregate summary of RUNS (see the module docstring); it holds no dossier id. SINCE and UNTIL are as given,
    and the window also holds the exact times they stand for; LOOKBACK is the days before --since from which files
    were read."""
    out: dict = {"tool": "phase_model_cost.py", "window": {"since": since, "until": until,
                 "since_time": moment(since).isoformat() if since else None, "until_time": moment(until).isoformat() if until else None,
                 "lookback_days": lookback, "rule": "a phase run counts when every dated response of it is inside the window"},
                 "prices_per_million": {k: list(v) for k, v in PRICES.items()}, "commands": {}}
    for command in sorted({k[0] for k in runs}):
        mine = {k: r for k, r in runs.items() if k[0] == command}
        counted = {k: r for k, r in mine.items() if not r["outside"]}
        cut = [r for r in mine.values() if r["outside"] and r["within"]]   # partly inside; a phase run wholly outside is not one
        last = LAST_PHASE.get(command)
        total, by_role, by_model = bucket(), roles(), collections.defaultdict(bucket)
        unpriced = 0
        phases: dict = {}
        totals: dict = {}   # dossier -> [dollars, responses, orchestrator dollars, sub-agent dollars]
        for (_c, dossier, phase), run in sorted(counted.items(), key=lambda kv: (kv[0][1], phase_order(kv[0][2]))):
            mine_phase = phases.setdefault(phase, {"bucket": bucket(), "roles": roles(), "runs": []})
            one = {"dollars": 0.0, "responses": 0, "orchestrator_dollars": 0.0, "orchestrator_responses": 0, "sub_agent_dollars": 0.0}
            for (role, model), cell in run["cells"].items():
                for target in (total, by_role[role], by_model[public_model(model)], mine_phase["bucket"], mine_phase["roles"][role]):
                    add(target, cell)
                if family(model) == "other":
                    unpriced += cell[0]
                one["dollars"] += cell[1]
                one["responses"] += cell[0]
                if role == "orchestrator":
                    one["orchestrator_dollars"] += cell[1]
                    one["orchestrator_responses"] += cell[0]
                else:
                    one["sub_agent_dollars"] += cell[1]
            mine_phase["runs"].append(one)
            tot = totals.setdefault(dossier, [0.0, 0, 0.0, 0.0])
            tot[0] += one["dollars"]
            tot[1] += one["responses"]
            tot[2] += one["orchestrator_dollars"]
            tot[3] += one["sub_agent_dollars"]
        cut_dossiers = {k[1] for k, r in mine.items() if r["outside"]}
        done = [d for d in totals if d not in cut_dossiers and last and (command, d, last) in counted]
        cols = [totals[d] for d in done]
        out["commands"][command] = {
            "last_phase": last, "dossiers": len(totals), "phase_runs": len(counted), "cut_phase_runs": len(cut),
            "cut_dollars": round(sum(r["inside"] for r in cut), 4), "undated_responses": sum(r["undated"] for r in mine.values()),
            "unpriced_responses": unpriced,
            **rounded(total), "by_role": {k: rounded(v) for k, v in by_role.items()},
            "by_model": {k: rounded(v) for k, v in by_model.items()},
            "complete_runs": {"n": len(done), "dollars": dist([c[0] for c in cols]), "responses": dist([c[1] for c in cols]),
                              "orchestrator_dollars": dist([c[2] for c in cols]), "sub_agent_dollars": dist([c[3] for c in cols])},
            "phases": {phase: {**{k: v for k, v in rounded(m["bucket"]).items() if k != "tokens"}, "runs": len(m["runs"]),
                               "per_run": {k: dist([r[k] for r in m["runs"]]) for k in ("dollars", "responses", "orchestrator_dollars", "orchestrator_responses", "sub_agent_dollars")},
                               "by_role": {k: rounded(v) for k, v in m["roles"].items()}} for phase, m in phases.items()}}
    return out


def num(value, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def pct(before, now) -> str:
    return "n/a" if before is None or now is None or before == 0 else f"{(now - before) / before * 100:+.1f}%"


def table(summary: dict) -> str:
    """A short table of a summary: per command a totals line, the complete-run line and one line per phase."""
    rows: list[str] = []
    for command, c in sorted(summary["commands"].items()):
        rows.append(f"{command}: {c['dossiers']} dossiers, {c['phase_runs']} phase runs ({c['cut_phase_runs']} cut by the window, "
                    f"${c['cut_dollars']:.2f} of them inside), {c['responses']} responses, ${c['dollars']:.2f}, {c['undated_responses']} undated"
                    + (f", {c['unpriced_responses']} of a model with no price here (counted as $0)" if c.get("unpriced_responses") else ""))
        done = c["complete_runs"]
        rows.append(f"  complete runs (last phase {c['last_phase']}): n {done['n']}; dollars median {num(done['dollars']['median'])} "
                    f"(p25 {num(done['dollars']['p25'])}, p75 {num(done['dollars']['p75'])}); responses median {num(done['responses']['median'], 1)}")
        rows.append(f"  {'phase':6} {'runs':>5} {'median $/run':>13} {'median resp/run':>16} {'orchestrator $':>15}")
        for phase in sorted(c["phases"], key=phase_order):
            m = c["phases"][phase]
            share = f"{m['by_role']['orchestrator']['dollars'] / m['dollars'] * 100:.0f}%" if m["dollars"] else "n/a"
            rows.append(f"  {phase:6} {m['runs']:5d} {num(m['per_run']['dollars']['median']):>13} {num(m['per_run']['responses']['median'], 1):>16} {share:>15}")
    return "\n".join(rows)


def median_of(entry: dict, key: str):
    """The median a summary holds under KEY, or None (a summary written by an older version lacks some keys)."""
    return (entry.get(key) or {}).get("median")


def change(before, now, digits: int = 2) -> str:
    return f"{num(before, digits)} -> {num(now, digits)} ({pct(before, now)})"


def compare(before: dict, now: dict) -> str:
    """For each command in both summaries, the complete runs and each phase in both: before -> now, with the change in
    percent, for all roles and for the orchestrator alone. A line with fewer than FEW runs on either side is marked. A
    command or phase on one side only says so. The first lines say when the two sides are not measured the same way:
    other prices, another last phase, responses of a model with no price."""
    rows: list[str] = []
    old, new = before["commands"], now["commands"]
    if before.get("prices_per_million") != now.get("prices_per_million"):
        rows.append("NOT THE SAME PRICES: the two summaries hold different price tables, so their dollars do not compare")
    for command in sorted(set(old) | set(new)):
        if command not in new or command not in old:
            rows.append(f"{command}: only in the {'checkpoint' if command in old else 'new measurement'}")
            continue
        rows.append(command)
        if old[command].get("last_phase") != new[command].get("last_phase"):
            rows.append(f"  NOT THE SAME LAST PHASE: {old[command].get('last_phase')} -> {new[command].get('last_phase')}, "
                        "so the complete runs of the two sides are not the same thing")
        free = [side.get("unpriced_responses") or 0 for side in (old[command], new[command])]
        if any(free):
            rows.append(f"  RESPONSES WITH NO PRICE: {free[0]} -> {free[1]} (a model with no price here counts as 0 dollars)")
        x, y = old[command]["complete_runs"], new[command]["complete_runs"]
        few = " (few runs)" if min(x["n"], y["n"]) < FEW else ""
        rows.append(f"  complete runs: n {x['n']} -> {y['n']}; median dollars {num(x['dollars']['median'])} -> {num(y['dollars']['median'])} "
                    f"({pct(x['dollars']['median'], y['dollars']['median'])}); "
                    f"orchestrator {change(median_of(x, 'orchestrator_dollars'), median_of(y, 'orchestrator_dollars'))}{few}")
        px, py = old[command]["phases"], new[command]["phases"]
        for phase in sorted(set(px) | set(py), key=phase_order):
            if phase not in py or phase not in px:
                rows.append(f"  phase {phase}: only in the {'checkpoint' if phase in px else 'new measurement'}")
                continue
            a, b = px[phase], py[phase]
            few = " (few runs)" if min(a["runs"], b["runs"]) < FEW else ""
            da, db = a["per_run"]["dollars"]["median"], b["per_run"]["dollars"]["median"]
            ra, rb = a["per_run"]["responses"]["median"], b["per_run"]["responses"]["median"]
            rows.append(f"  phase {phase}: runs {a['runs']} -> {b['runs']}; median dollars per run {num(da)} -> {num(db)} ({pct(da, db)}); "
                        f"median responses per run {num(ra, 1)} -> {num(rb, 1)} ({pct(ra, rb)}); orchestrator alone: dollars "
                        f"{change(median_of(a['per_run'], 'orchestrator_dollars'), median_of(b['per_run'], 'orchestrator_dollars'))}, responses "
                        f"{change(median_of(a['per_run'], 'orchestrator_responses'), median_of(b['per_run'], 'orchestrator_responses'), 1)}{few}")
    return "\n".join(rows) if rows else "nothing to compare"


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


def report(data: dict, root: str | None, dossiers: bool = True) -> str:
    """One block per dossier (its total, its rework lines with ROOT, a row per phase, role and model), then all of them.
    With DOSSIERS false only the block of all of them, which names no dossier."""
    rows: list[str] = []
    whole: dict = collections.defaultdict(lambda: [0, 0.0])
    for dossier in sorted(data):
        cells = data[dossier]
        for key, (n, dollars) in cells.items():
            whole[key][0] += n
            whole[key][1] += dollars
        if dossiers:
            rows += block(f"{dossier}: ${sum(v[1] for v in cells.values()):.2f} at list prices"
                          + "".join(f"; {k} {v}" for k, v in (rework(root, dossier) if root else {}).items()), cells)
    if len(data) > 1 or (data and not dossiers):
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
        check("report: --no-dossiers names no dossier", "W-1" not in report(got, None, False) and "ALL 2 dossiers" in report(got, None, False))
        check("collect: a file that changed before the floor is skipped", collect([os.path.join(td, "cfg")], time.time() + 1e6, None, set()) == {})

        # Exact windows. Times are synthetic; the window is [10 Dec 00:00, 12 Dec 00:00) UTC.
        check("moment: a date is local midnight", moment("2026-12-18") == datetime(2026, 12, 18).astimezone())
        iso = moment("2026-12-19T17:50:43+01:00")
        check("moment: an ISO time keeps its offset", iso.utcoffset() == timedelta(hours=1) and iso == moment("2026-12-19T16:50:43Z"), str(iso))
        try:
            moment("2026-12-19T17:50:43")
            check("moment: a time with no offset is refused", False)
        except ValueError:
            pass
        check("when_of: a record time with and without fractions; text that is no time is None",
              when_of("2026-12-10T10:05:00.5Z") == datetime(2026, 12, 10, 10, 5, 0, 500000, tzinfo=moment("2026-12-10T00:00:00Z").tzinfo)
              and when_of("2026-12-10T10:05:00Z") is not None and when_of("t1") is None and when_of("") is None)
        proj2 = os.path.join(td, "cfg2", "projects", "p")
        os.makedirs(proj2)
        day = "2026-12-1"
        for name, lines in {
            "wa": [user("/asd:work-on D-A"), reply("x1", "claude-opus-5-5", 1_000_000, day + "0T10:00:00Z"),
                   reply("x2", "claude-opus-5-5", 0, day + "0T10:05:00.5Z", "Phase 3"), reply("x3", "claude-opus-5-5", 500_000, day + "1T09:00:00Z", "Phase 9")],
            "wb": [user("/asd:work-on D-B"), reply("x4", "claude-sonnet-5-5", 1_000_000, day + "0T12:00:00Z", "Phase 3"),
                   reply("x5", "claude-opus-5-5", 100_000, day + "1T23:00:00Z"), reply("x6", "claude-opus-5-5", 1_000_000, day + "3T01:00:00Z", "Phase 9")],
            "wc": [user("/asd:work-on D-C"), reply("x7", "claude-sonnet-5-5", 1_000_000, ""), reply("x8", "claude-sonnet-5-5", 500_000, day + "0T14:00:00Z", "Phase 3"),
                   reply("x9", "claude-opus-5-5", 250_000, day + "1T01:00:00Z", "Phase 9")],
            "pa": [user("/asd:plan D-A"), reply("y1", "claude-opus-5-5", 1_000_000, day + "0T08:00:00Z", "Phase 2")],
        }.items():
            with open(os.path.join(proj2, name + ".jsonl"), "w") as fh:
                fh.write("\n".join(lines) + "\n")
        cfg2 = [os.path.join(td, "cfg2")]
        win = (moment(day + "0T00:00:00+00:00"), moment(day + "2T00:00:00+00:00"))
        every = collect(cfg2, None, None, set())
        check("window: with no window every phase run counts; one command's phase runs stay apart from another's on the same dossier id",
              sorted(every) == [("plan", "D-A", "2"), ("work-on", "D-A", "3"), ("work-on", "D-A", "9"), ("work-on", "D-B", "3"), ("work-on", "D-B", "9"),
                                ("work-on", "D-C", "3"), ("work-on", "D-C", "9")] and not any(r["outside"] for r in every.values()), str(sorted(every)))
        runs = collect(cfg2, None, None, set(), win)
        check("window: a phase run with all dated responses inside counts", not runs[("work-on", "D-A", "3")]["outside"] and not runs[("work-on", "D-A", "9")]["outside"])
        check("window: a phase run with a dated response past --until is cut, and its inside dollars are kept apart",
              runs[("work-on", "D-B", "9")]["outside"] and abs(runs[("work-on", "D-B", "9")]["inside"] - 2.0) < 1e-9, str(runs[("work-on", "D-B", "9")]))
        check("window: a response with no time belongs to its phase run and does not decide", runs[("work-on", "D-C", "3")]["undated"] == 1 and not runs[("work-on", "D-C", "3")]["outside"])
        check("window: the per-dossier data leaves the cut phase run out", ("9", "orchestrator", "claude-opus-5-5") not in by_dossier(runs)["D-B"]
              and ("3", "orchestrator", "claude-sonnet-5-5") in by_dossier(runs)["D-B"])
        check("window: --since alone cuts a phase run with an earlier response", len([r for r in collect(cfg2, None, None, set(), (moment(day + "0T10:03:00Z"), None)).values() if r["outside"]]) == 2)
        late = summarise(collect(cfg2, None, None, set(), (moment(day + "2T00:00:00+00:00"), None)), day + "2T00:00:00+00:00", None)["commands"]["work-on"]
        check("summary: a phase run wholly before the window is left out and is not counted as cut; one partly inside is",
              (late["phase_runs"], late["cut_phase_runs"], late["cut_dollars"], late["complete_runs"]["n"]) == (0, 1, 20.0, 0), str(late))
        summary = summarise(runs, day + "0T00:00:00+00:00", day + "2T00:00:00+00:00")
        w = summary["commands"]["work-on"]
        check("summary: counts of phase runs, cut phase runs, cut dollars, undated responses and dossiers",
              (w["phase_runs"], w["cut_phase_runs"], w["cut_dollars"], w["undated_responses"], w["dossiers"], w["responses"], w["dollars"]) == (5, 1, 2.0, 1, 3, 7, 60.0),
              str({k: w[k] for k in ("phase_runs", "cut_phase_runs", "cut_dollars", "undated_responses", "dossiers", "responses", "dollars")}))
        check("summary: tokens, roles and models", w["tokens"]["output"] == 4_250_000 and w["by_role"]["orchestrator"]["responses"] == 7
              and w["by_role"]["sub-agents"] == {"responses": 0, "dollars": 0.0, "tokens": dict.fromkeys(TOKENS, 0)}
              and w["by_model"]["claude-opus-5-5"]["responses"] == 4 and w["by_model"]["claude-sonnet-5-5"]["responses"] == 3, str(w["by_model"]))
        check("summary: last phase and the complete runs (D-B has a cut phase run, so it is not one)",
              w["last_phase"] == "9" and w["complete_runs"]["n"] == 2 and w["complete_runs"]["dollars"] == {"median": 25.0, "p25": 22.5, "p75": 27.5, "mean": 25.0}
              and w["complete_runs"]["responses"]["median"] == 3.0, str(w["complete_runs"]))
        three = w["phases"]["3"]
        check("summary: a phase gives its runs and the median and quartiles over them",
              three["runs"] == 3 and three["dollars"] == 45.0 and three["per_run"]["dollars"] == {"median": 15.0, "p25": 12.5, "p75": 17.5, "mean": 15.0}
              and three["per_run"]["responses"]["median"] == 2.0 and w["phases"]["9"]["per_run"]["dollars"]["median"] == 7.5, str(three))
        check("summary: one value gives it for all three; no value gives nulls", dist([4.0]) == {"median": 4.0, "p25": 4.0, "p75": 4.0, "mean": 4.0}
              and dist([]) == {"median": None, "p25": None, "p75": None, "mean": None})
        pl = summary["commands"]["plan"]
        check("summary: each command has its own last phase, so a plan run that stopped at phase 2 is not a complete run",
              pl["last_phase"] == "8" and pl["complete_runs"]["n"] == 0 and pl["dollars"] == 20.0 and set(LAST_PHASE) == set(COMMANDS.split("|")), str(pl))
        check("summary: the window holds the exact times its bounds stand for",
              summary["window"]["since_time"] == "2026-12-10T00:00:00+00:00" and summary["window"]["until_time"] == "2026-12-12T00:00:00+00:00"
              and summarise({}, "2026-12-18", None)["window"] | {"lookback_days": None, "rule": ""}
              == {"since": "2026-12-18", "until": None, "since_time": datetime(2026, 12, 18).astimezone().isoformat(), "until_time": None,
                  "lookback_days": None, "rule": ""}, str(summary["window"]))
        dumped = json.dumps(summary, sort_keys=True)
        check("summary: the dumped JSON holds no dossier id, path or session name",
              not any(x in dumped for x in ("D-A", "D-B", "D-C", "W-1", "ABC-1", td, "asd", ".jsonl")) and dumped == json.dumps(summarise(runs, day + "0T00:00:00+00:00", day + "2T00:00:00+00:00"), sort_keys=True))
        check("summary: the table prints the totals, the complete runs and a line per phase",
              "work-on: 3 dossiers, 5 phase runs (1 cut by the window, $2.00 of them inside)" in table(summary) and "complete runs (last phase 9): n 2" in table(summary)
              and re.search(r"^  3 +3 +15\.00 +2\.0 +100%$", table(summary), re.M), table(summary))

        def mini(n: int, dollars: float, phases: dict) -> dict:
            def d(m): return {"median": m}
            return {"commands": {"work-on": {"complete_runs": {"n": n, "dollars": d(dollars)},
                                             "phases": {k: {"runs": r, "per_run": {"dollars": d(x), "responses": d(y)}} for k, (r, x, y) in phases.items()}}}}
        before = mini(12, 40.0, {"3": (10, 2.0, 40.0), "4": (3, 1.0, 10.0), "5": (9, 1.0, 1.0)})
        after = mini(14, 35.0, {"3": (8, 1.0, 30.0), "4": (6, 1.5, 10.0), "6": (9, 1.0, 1.0)})
        after["commands"]["stub"] = after["commands"]["work-on"]
        before["commands"]["plan"] = before["commands"]["work-on"]
        text = compare(before, after)
        check("compare: complete runs, a phase in both with the change in percent, and no mark with enough runs",
              "complete runs: n 12 -> 14; median dollars 40.00 -> 35.00 (-12.5%)" in text and "phase 3: runs 10 -> 8; median dollars per run 2.00 -> 1.00 (-50.0%); "
              "median responses per run 40.0 -> 30.0 (-25.0%)" in text and not any(l.startswith("  phase 3") and "(few runs)" in l for l in text.splitlines()), text)
        check("compare: fewer than 5 runs on one side is marked", any(l.startswith("  phase 4") and l.endswith("(few runs)") and "(+50.0%)" in l for l in text.splitlines()), text)
        check("compare: a phase or command on one side only says so", "phase 5: only in the checkpoint" in text and "phase 6: only in the new measurement" in text
              and "plan: only in the checkpoint" in text and "stub: only in the new measurement" in text, text)

        full = {"prices_per_million": {"opus": [4, 20, 0.2, 5, 8]}, "commands": {"work-on": {
            "last_phase": "9", "unpriced_responses": 0, "complete_runs": {"n": 12, "dollars": {"median": 40.0}, "orchestrator_dollars": {"median": 30.0}},
            "phases": {"5": {"runs": 10, "per_run": {"dollars": {"median": 3.0}, "responses": {"median": 70.0},
                                                 "orchestrator_dollars": {"median": 2.0}, "orchestrator_responses": {"median": 60.0}}}}}}}
        later = json.loads(json.dumps(full))
        later["prices_per_million"]["opus"][0] = 5
        w2 = later["commands"]["work-on"]
        w2["last_phase"], w2["unpriced_responses"] = "8", 3
        w2["complete_runs"]["orchestrator_dollars"]["median"] = 15.0
        w2["phases"]["5"]["per_run"]["orchestrator_dollars"]["median"] = 1.0
        w2["phases"]["5"]["per_run"]["orchestrator_responses"]["median"] = 45.0
        text = compare(full, later)
        check("compare: the orchestrator alone, for the complete runs and per phase",
              "orchestrator 30.00 -> 15.00 (-50.0%)" in text and "orchestrator alone: dollars 2.00 -> 1.00 (-50.0%), responses 60.0 -> 45.0 (-25.0%)" in text, text)
        check("compare: other prices, another last phase and responses with no price are said; two equal summaries say none of it",
              text.splitlines()[0].startswith("NOT THE SAME PRICES") and "NOT THE SAME LAST PHASE: 9 -> 8" in text and "RESPONSES WITH NO PRICE: 0 -> 3" in text
              and "NOT THE SAME" not in compare(full, full) and "NO PRICE" not in compare(full, full), text)

        # The names a summary may hold: a phase is a number with at most one letter; a model id has the claude form.
        proj5 = os.path.join(td, "cfg5", "projects", "p")
        os.makedirs(proj5)
        with open(os.path.join(proj5, "n1.jsonl"), "w") as fh:
            fh.write("\n".join([user("/asd:stub S-1"), reply("n1", "claude-opus-5-5", 1_000_000, day + "1T10:00:00Z", "Step 6P — the proof run"),
                                reply("n2", "acme-gateway/model-x", 1_000_000, day + "1T10:01:00Z", "Phase Mechanical check"),
                                reply("n3", "acme-opus-large", 1_000_000, day + "1T10:02:00Z", "Step \u00b2 of nine"),
                                reply("n4", "claude-opus-5-5", 1_000_000, day + "1T10:03:00Z", "Step 9 — Report")]) + "\n")
        named = summarise(collect([os.path.join(td, "cfg5")], None, None, set()), None, None)["commands"]["stub"]
        check("summary: a phase name is a number with at most one letter, else `other`; a model id not of the claude form is `other`",
              sorted(named["phases"]) == ["6P", "9", "other"] and sorted(named["by_model"]) == ["claude-opus-5-5", "other"]
              and named["by_model"]["other"]["responses"] == 2 and named["complete_runs"]["n"] == 1, str(sorted(named["phases"])) + str(sorted(named["by_model"])))
        check("summary: the responses of a model with no price are counted, and the table says so",
              named["unpriced_responses"] == 1 and "1 of a model with no price here (counted as $0)" in table({"commands": {"stub": named}}), str(named["unpriced_responses"]))
        for name, first in {"f1": "notes first\n/asd:work-on W-9", "f2": "/asd:plan-b W-3", "f3": "\n  /asd:work-on W-2\nmore"}.items():
            with open(os.path.join(proj5, name + ".jsonl"), "w") as fh:
                fh.write("\n".join([user(first), reply("h-" + name, "claude-opus-5-5", 1000, day + "1T10:00:00Z")]) + "\n")
        check("head: the command opens the message; a command on a later line, or `/plan-b`, starts no pipeline session",
              [session_head(os.path.join(proj5, n + ".jsonl")) for n in ("f1", "f2", "f3")] == [None, None, ("work-on", "W-2")])

        # The run key: the argument with its deferred items, or the name of the runner's brief file.
        brief = "the description in /x/runs/repo.seed-one.seed.md (read that file first: it is the whole brief)"
        proj3 = os.path.join(td, "cfg3", "projects", "p")
        os.makedirs(proj3)
        for name, first in {"b1": "/asd:plan " + brief, "b2": f"<command-name>/asd:plan</command-name><command-args>{brief}</command-args>",
                            "b3": "/asd:plan " + brief.replace("seed-one", "seed-two"), "b4": "/asd:plan W-1 D-3 D-5", "b5": "/asd:plan W-1",
                            "b6": "/asd:plan the new export", "b7": "<command-name>/asd:fix-deferred</command-name><command-args>W-1 D-3</command-args>"}.items():
            with open(os.path.join(proj3, name + ".jsonl"), "w") as fh:
                fh.write("\n".join([user(first), reply("k-" + name, "claude-opus-5-5", 1_000_000, day + "1T10:00:00Z")]) + "\n")
        heads = {n: session_head(os.path.join(proj3, n + ".jsonl")) for n in ("b1", "b2", "b3", "b4", "b5", "b6", "b7")}
        check("run key: the sessions of one brief share the brief file's name, typed or as a tag; another brief is another run",
              heads["b1"] == heads["b2"] == ("plan", "repo.seed-one.seed.md") and heads["b3"] == ("plan", "repo.seed-two.seed.md"), str(heads))
        check("run key: the deferred items after an id make another run than the id alone; free text keeps its first word",
              heads["b4"] == ("plan", "W-1 D-3 D-5") and heads["b5"] == ("plan", "W-1") and heads["b6"] == ("plan", "the")
              and heads["b7"] == ("fix-deferred", "W-1 D-3"), str(heads))
        keys = collect([os.path.join(td, "cfg3")], None, "plan", set())
        check("run key: two sessions of one brief are one phase run", keys[("plan", "repo.seed-one.seed.md", "open")]["cells"][("orchestrator", "claude-opus-5-5")][0] == 2
              and len(keys) == 5, str(sorted(keys)))

        # The lookback: an older file holds the start of a phase run that --since cuts.
        proj4 = os.path.join(td, "cfg4", "projects", "p")
        os.makedirs(proj4)
        start = moment(day + "1T00:00:00+00:00")
        for name, when_, changed in (("old", day + "0T10:00:00Z", start.timestamp() - 3 * 86400), ("new", day + "1T10:00:00Z", start.timestamp() + 86400)):
            path = os.path.join(proj4, name + ".jsonl")
            with open(path, "w") as fh:
                fh.write("\n".join([user("/asd:work-on D-L"), reply("l-" + name, "claude-opus-5-5", 1_000_000, when_, "Phase 4")]) + "\n")
            os.utime(path, (changed, changed))
        cfg4 = [os.path.join(td, "cfg4")]
        near = collect(cfg4, start.timestamp(), None, set(), (start, None))
        far = collect(cfg4, start.timestamp() - LOOKBACK * 86400, None, set(), (start, None))
        check("lookback: without the older file the cut phase run looks whole; with it the phase run is cut",
              not near[("work-on", "D-L", "4")]["outside"] and far[("work-on", "D-L", "4")]["outside"] and abs(far[("work-on", "D-L", "4")]["inside"] - 20.0) < 1e-9, str(far))
        out = os.path.join(td, "sum.json")
        cuts = []
        for extra in ([], ["--lookback", "0"]):
            got_ = subprocess.run([sys.executable, os.path.abspath(__file__), "--config", cfg4[0], "--since", day + "1T00:00:00+00:00", "--no-dossiers",
                                   "--summary", out, *extra], capture_output=True, text=True)
            with open(out, encoding="utf-8") as fh:
                made = json.load(fh)
            cuts.append((got_.returncode, made["window"]["lookback_days"], made["commands"]["work-on"]["cut_phase_runs"], made["commands"]["work-on"]["phase_runs"]))
        check("lookback: the command reads the files of the 14 days before --since by default; --lookback 0 reads none of them; the summary records it",
              cuts == [(0, 14.0, 1, 0), (0, 0.0, 0, 1)], str(cuts))
    print(f"selftest: {len(bad)} failure(s)")
    return 1 if bad else 0


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])

    def when(text: str) -> str:
        try:
            moment(text)
            return text
        except ValueError as err:
            raise argparse.ArgumentTypeError(str(err))

    ap.add_argument("--config", action="append", help="a Claude Code config dir (default: every ~/.claude* that holds projects/)")
    ap.add_argument("--since", type=when, help="only phase runs from this time on: YYYY-MM-DD (local midnight) or an ISO 8601 time with an offset")
    ap.add_argument("--until", type=when, help="only phase runs before this time (exclusive), in the same forms")
    ap.add_argument("--lookback", type=float, default=LOOKBACK, metavar="DAYS",
                    help=f"also read the files that last changed up to DAYS days before --since (default {LOOKBACK:g}): they hold the earlier "
                         "responses of a phase run that --since cuts")
    ap.add_argument("--command", help="only this command: work-on, plan, fix-deferred, stub")
    ap.add_argument("--dossier", action="append", default=[], help="only this dossier (repeat for several)")
    ap.add_argument("--root", help="the repository, to add the rework lines of each dossier's build log")
    ap.add_argument("--json", help="also write the numbers to this file")
    ap.add_argument("--no-dossiers", action="store_true", help="leave the per-dossier blocks out of stdout")
    ap.add_argument("--summary", help="write the aggregate summary (no dossier id in it) to this file")
    ap.add_argument("--compare", help="compare with a summary that --summary wrote earlier")
    a = ap.parse_args()
    configs = a.config or [d for d in glob.glob(os.path.expanduser("~/.claude*")) if os.path.isdir(os.path.join(d, "projects"))]
    since, until = (moment(t) if t else None for t in (a.since, a.until))
    runs = collect(configs, since.timestamp() - a.lookback * 86400 if since else None, a.command, set(a.dossier), (since, until))
    data = by_dossier(runs)
    print(report(data, a.root, not a.no_dossiers))
    summary = summarise(runs, a.since, a.until, a.lookback if since else None)
    print()
    print(table(summary))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({d: [{"phase": p, "role": r, "model": m, "responses": n, "dollars": round(c, 4)} for (p, r, m), (n, c) in cells.items()]
                       for d, cells in data.items()}, fh, indent=1)
    if a.summary:
        with open(a.summary, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1, sort_keys=True)
    if a.compare:
        print()
        try:
            with open(a.compare, encoding="utf-8") as fh:
                print(compare(json.load(fh), summary))
        except (OSError, ValueError, KeyError, TypeError) as err:
            print(f"compare: cannot use {a.compare}: {err}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
