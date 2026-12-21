#!/usr/bin/env python3
"""Judge the sub-agent navigation trial from recorded sub-agent transcripts and the hook log.

The trial (`nav.subagents: trial`) refuses a plain read of a navigated source file for the spawns of two
read-only agent types, for half of the spawns. The arm of a spawn is a pure function of its agent id, so this
report computes it again and nobody stores it. For each agent type it prints the two arms side by side: what a
spawn cost, how it read, what the hook refused and what the agent did next, what it returned, and the verdict
of the decision rule (at least 200 `reviewer` spawns in each arm; keep when the list-price dollars of a spawn
are lower in arm `nav` with a 90% interval below zero, the findings are not lower beyond noise, and the escapes
are fewer than half of the refusals; turn it off when the dollars are higher beyond noise, the findings are
lower beyond noise, or the escapes are at least half of the refusals; otherwise the verdict is `undecided`).

The two differences are paired inside blocks: the `reviewer` spawns of one parent session that read the same
`DIFF` (for the `plan` lens: the same `DOSSIER`) in the same `ROUND`. A block with a spawn in each arm gives
one value, the mean of its `nav` spawns minus the mean of its `plain` spawns; the estimate is the mean over
these blocks with a 90% bootstrap over the blocks. With fewer than `--min-blocks` such blocks the unpaired
difference over all spawns decides, and the output says so.

It prints aggregates only: never a session path, a prompt, a command or the text of a finding.

# Usage

    nav_trial_report.py --since ISO [--until ISO] [--config-dir DIR ...] [--project SUBSTR]
                        [--agents reviewer,code-scout] [--log FILE] [--min-spawns 200] [--min-blocks 60]
                        [--json FILE]
    nav_trial_report.py --selftest

# Where the data is

A transcript is `<config-dir>/projects/<project>/<session>/subagents/**/agent-<id>.jsonl` with the sidecar
`agent-<id>.meta.json` (`agentType`). A spawn counts when its first record is inside the window. The final
message of a spawn is read from its own transcript when that ends in text, else from the hand-back the
parent session recorded (`<agent-message from="<id>">`), else from the parent's tool result of a foreground
call, else from the `result` row of the `journal.jsonl` of the workflow that ran it. A spawn with none of the
four has no final text (it failed, was cut, or nobody recorded it).
The trial's own events come from the hook log (`<iso> <event> <session> <detail>`, details
`nav-trial <agent> <id> <tool> <rule>`), joined to a spawn by the agent id and to a call by time. The hook
stores no arm: the arm is computed from the id here.

Findings of a `reviewer` are every `CR-`, `DEFECT-`, `OBJECTION-` and `PROOF-` heading of its final message,
every `BLOCKING-`, `OWNER-QUESTION-` and `PROMOTE-` line of the plan lens, and every `NOTICED:` line that is
not `none`. The report cannot read the repository's `nav.enforce` policy:
a "code file" is a file with a source extension outside `.agent-staging/`.

# Exit codes

0 report printed, 1 selftest failure, 2 usage error.
"""
from __future__ import annotations

import argparse
import collections
import glob
import hashlib
import io
import json
import os
import random
import re
import statistics
import sys
import tempfile
from contextlib import redirect_stdout
from datetime import datetime, timezone

# List prices per million tokens: input, output, cache read, cache write 5 minutes, cache write 1 hour.
# The same numbers as PRICES in ledger/optimisations/scripts/phase_model_cost.py.
PRICES = {"opus": (4, 20, 0.2, 5, 8), "sonnet": (2, 10, 0.1, 2.5, 4), "haiku": (0.1, 0.5, 0.01, 0.125, 0.2), "fable": (8, 40, 0.2, 10, 16)}
NAV_TOOLS = ("code_outline", "code_item", "code_find", "code_callers", "code_search", "code_grep", "doc_section")
CODE_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".py", ".rs", ".cs", ".go", ".java", ".kt",
            ".rb", ".php", ".c", ".cc", ".cpp", ".h", ".hpp", ".swift", ".scala", ".vue", ".svelte"}
KINDS = ("CR", "DEFECT", "OBJECTION", "PROOF", "BLOCKING", "OWNER-QUESTION", "PROMOTE", "NOTICED")
# A filed finding: the heading of a change request, defect, objection or proof finding, or a typed line of the
# plan lens (`BLOCKING-1: ...`; a re-review answers `BLOCKING-1: resolved`, which is no new finding).
HEAD = re.compile(r"^\s*(?:#{1,4}\s*(CR|DEFECT|OBJECTION|PROOF)-[A-Za-z]*-?(?:r\d+-)?\d+"
                  r"|(?:[-*]\s*)?(BLOCKING|OWNER-QUESTION|PROMOTE)-\d+:(?!\s*resolved))", re.M)
NOTICED = re.compile(r"^\s*(?:[-*]\s*)?NOTICED:\s*(?!none\b)\S", re.M | re.I)
UNREACHED = re.compile(r"^\s*(?:[-*]\s*)?UNREACHED:\s*(.*)$", re.M)
SCOUT_ROW = re.compile(r"^\s*(?:[-*]\s*)?`?[\w./@+-]+\.\w+:\d+", re.M)

def payload_field(name: str, sources: list[str]) -> str | None:
    """The value of a payload field (`LENS: defects`), from the first text that holds it."""
    for text in sources:
        found = re.search(r"^\s*(?:\d+[\t|→ ]+)?%s:[ \t]*(\S+)" % name, text, re.M)
        if found:
            return found.group(1)
    return None


BYTES = re.compile(r"\bis (\d+) bytes\b")
HANDBACK = re.compile(r'<agent-message from="([\w-]+)">\n(.*?)</agent-message>', re.S)
BOOT_N, BOOT_SEED = 2000, 20260101
TRIAL = "nav-trial "
# A hook logs after the model emitted the call and before the call returns: the call is the last one at most
# this many seconds before the log line.
JOIN_SECONDS = 1.0


# ---- the arm ------------------------------------------------------------------------------------------

def arm(agent_id: str) -> str:
    """The arm of a spawn: the interface's pure function of the agent id."""
    return "nav" if int(hashlib.sha256(agent_id.encode("utf-8")).hexdigest()[0:8], 16) % 2 == 0 else "plain"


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


def when(text: str) -> datetime:
    """An ISO date or time; one without a zone is UTC."""
    t = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


# ---- reading transcripts -----------------------------------------------------------------------------

def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def dedent(text: str) -> str:
    lines = text.splitlines()
    pad = min((len(l) - len(l.lstrip()) for l in lines if l.strip()), default=0)
    return "\n".join(l[pad:] for l in lines).strip()


def read_jsonl(path: str, needles: tuple[str, ...] = ()):
    """The records of a JSON-lines file; with NEEDLES only the lines that hold one of them are parsed."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if needles and not any(n in line for n in needles):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                yield rec


def parse_transcript(path: str) -> dict:
    """The facts of one sub-agent transcript. A response split over records counts once (largest usage per field)."""
    usage_by: dict[str, dict] = {}
    model_by: dict[str, str] = {}
    first = last = None
    calls: list[dict] = []
    chars = results = 0
    prompt = ""
    heads: list[str] = []
    answered: dict[str, int] = {}
    own_final = None
    for rec in read_jsonl(path):
        t = None
        if isinstance(rec.get("timestamp"), str):
            try:
                t = when(rec["timestamp"])
            except ValueError:
                pass
        if t:
            first = t if first is None or t < first else first
            last = t if last is None or t > last else last
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        if rec.get("type") == "assistant":
            mid = msg.get("id") or rec.get("uuid") or str(len(usage_by))
            used = msg.get("usage") or {}
            cur = usage_by.setdefault(mid, {})
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"):
                cur[k] = max(cur.get(k, 0), int(used.get(k) or 0))
            if isinstance(used.get("cache_creation"), dict):
                cur["cache_creation"] = used["cache_creation"]
            model_by[mid] = msg.get("model") or model_by.get(mid, "")
            blocks = [b for b in (msg.get("content") if isinstance(msg.get("content"), list) else []) if isinstance(b, dict)]
            tools = [b for b in blocks if b.get("type") == "tool_use"]
            for b in tools:
                calls.append({"ts": t, "mid": mid, "id": b.get("id"), "name": str(b.get("name") or ""), "input": b.get("input") if isinstance(b.get("input"), dict) else {}})
            texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
            if texts and not tools and msg.get("stop_reason") in (None, "end_turn", "stop_sequence"):
                own_final = "\n".join(texts)
        elif rec.get("type") == "user":
            content = msg.get("content")
            if isinstance(content, str):
                prompt = prompt or content
            elif isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        body = text_of(b.get("content"))
                        chars += len(body)
                        results += 1
                        answered[b.get("tool_use_id")] = len(body)
                        if results <= 4:
                            heads.append(body)
    sources = [prompt] + heads
    for c in calls:
        c["chars"] = answered.get(c["id"], 0)
    prompt_tokens = sum(u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0) for u in usage_by.values())
    return {"first": first, "responses": len(usage_by), "prompt_tokens": prompt_tokens,
            "output_tokens": sum(u.get("output_tokens", 0) for u in usage_by.values()),
            "dollars": sum(cost(model_by.get(mid, ""), u) for mid, u in usage_by.items()),
            "calls": calls, "result_chars": chars, "lens": payload_field("LENS", sources),
            "diff": payload_field("DIFF", sources), "dossier": payload_field("DOSSIER", sources), "round": payload_field("ROUND", sources) or "", "own_final": own_final,
            "seconds": (last - first).total_seconds() if first and last else 0.0}


def is_code(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in CODE_EXT and ".agent-staging/" not in path.replace("\\", "/")


def short(name: str) -> str:
    return name.rsplit("__", 1)[-1]


def reading(calls: list[dict]) -> dict:
    """How a spawn read: counts by kind of call."""
    c: collections.Counter = collections.Counter()
    for call in calls:
        name, inp = short(call["name"]), call["input"]
        if name == "Read":
            path = str(inp.get("file_path") or "")
            if not is_code(path):
                c["read_other"] += 1
            elif inp.get("limit") is None and int(inp.get("offset") or 0) <= 1:
                c["read_whole"] += 1
            else:
                c["read_window"] += 1
        elif name == "Grep":
            c["grep_content" if inp.get("output_mode") == "content" else "grep_other"] += 1
        elif name == "Glob":
            c["glob"] += 1
        elif name in NAV_TOOLS:
            c[name] += 1
    return dict(c)


def parent_finals(session_file: str) -> dict[str, str]:
    """Agent id -> final report as the parent session recorded it (hand-back, or a foreground tool result)."""
    found: dict[str, str] = {}
    if not os.path.isfile(session_file):
        return found
    for rec in read_jsonl(session_file, ("Subagent hand-back", '"toolUseResult"')):
        tur = rec.get("toolUseResult")
        if isinstance(tur, dict) and tur.get("agentId") and tur.get("status") == "completed" and "content" in tur:
            body = text_of(tur["content"])
            if body.strip():
                found.setdefault(tur["agentId"], body)
        content = rec.get("content") if rec.get("type") == "queue-operation" else (rec.get("message") or {}).get("content")
        if isinstance(content, str) and "[Subagent hand-back]" in content:
            for aid, body in HANDBACK.findall(content):
                rest = body.split("\n", 1)
                found.setdefault(aid, dedent(rest[1] if len(rest) > 1 else ""))
    return found


def journal_finals(directory: str) -> dict[str, str]:
    """Agent id -> final report as a workflow journal recorded it: its verdict, document, notes and unreached list."""
    found: dict[str, str] = {}
    path = os.path.join(directory, "journal.jsonl")
    if not os.path.isfile(path):
        return found
    for rec in read_jsonl(path, ('"result"',)):
        res = rec.get("result")
        if rec.get("type") != "result" or not rec.get("agentId") or not isinstance(res, dict):
            continue
        document, notes = str(res.get("document") or ""), str(res.get("notes") or "")
        left = [str(x) for x in res.get("unreached") or []]
        found.setdefault(rec["agentId"], "\n".join([str(res.get("verdict") or ""), document, "" if notes in document else notes,
                                                     "UNREACHED: " + ("; ".join(left) or "none")]))
    return found


def outcome(agent: str, text: str | None, lens: str | None) -> dict:
    out = {"has_final": text is not None, "lens": lens, "kinds": {}, "findings": None, "unreached": None, "scout_rows": None}
    if text is None:
        return out
    if agent == "code-scout":
        out["scout_rows"] = len(SCOUT_ROW.findall(text))
        return out
    kinds = collections.Counter(m.group(1) or m.group(2) for m in HEAD.finditer(text))
    kinds["NOTICED"] = len(NOTICED.findall(text))
    out["kinds"] = {k: kinds[k] for k in KINDS if kinds[k]}
    out["findings"] = sum(kinds.values())
    out["unreached"] = any(not v.strip().lower().startswith("none") for v in UNREACHED.findall(text))
    return out


# ---- the hook log -------------------------------------------------------------------------------------

def default_log() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "agentic-software-development", "claude", "claude-hooks.log")


def read_log(path: str, since: datetime, until: datetime | None) -> tuple[list[dict], bool]:
    """The trial's events inside the window: refused and escaped lines. The flag says whether the log exists."""
    events: list[dict] = []
    if not os.path.isfile(path):
        return events, False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.rstrip("\n").split(" ", 3)
            if len(parts) < 4 or parts[1] not in ("refused", "escaped") or not parts[3].startswith(TRIAL):
                continue
            try:
                t = when(parts[0])
            except ValueError:
                continue
            body = parts[3][len(TRIAL):].split(":", 1)
            head = body[0].split()
            if len(head) == 4 and t >= since and not (until and t >= until):
                size = BYTES.search(body[1]) if len(body) > 1 else None
                events.append({"ts": t, "event": parts[1], "agent": head[0], "id": head[1], "tool": head[2], "rule": head[3],
                               "bytes": int(size.group(1)) if size else None})
    return events, True


def target(call: dict) -> str:
    return str(call["input"].get("file_path") or call["input"].get("path") or "")


def join_refusals(calls: list[dict], refusals: list[dict]) -> None:
    """Join each refusal (log line) to the call it refused, by time, and say what the agent did next.

    Sets `outcome` on the refusal: `escape` (the identical call came next), `nav` (a navigation tool that names
    the same path was called later; `nav_chars` sums its results) or `neither`; `unmatched` when no call fits.
    Sets `last_of_response` to the message id of the refused call, which lets the caller find a response whose
    calls were all refused."""
    taken: set[int] = set()
    for e in sorted(refusals, key=lambda r: r["ts"]):
        fits = [i for i, c in enumerate(calls) if i not in taken and short(c["name"]) == e["tool"] and c["ts"]
                and (c["ts"] - e["ts"]).total_seconds() <= JOIN_SECONDS]
        if not fits:
            e.update(outcome="unmatched", nav_chars=0, response=None)
            continue
        idx = next(i for i in fits if calls[i]["mid"] == calls[fits[-1]]["mid"])
        taken.add(idx)
        call, path = calls[idx], target(calls[idx])
        later = calls[idx + 1:]
        named = [c for c in later if short(c["name"]) in NAV_TOOLS and path and any(isinstance(v, str) and path in v for v in c["input"].values())]
        if later and later[0]["name"] == call["name"] and later[0]["input"] == call["input"]:
            e.update(outcome="escape", nav_chars=0)
        elif named:
            e.update(outcome="nav", nav_chars=sum(c["chars"] for c in named))
        else:
            e.update(outcome="neither", nav_chars=0)
        e["response"] = call["mid"]


def all_refused_responses(calls: list[dict], refusals: list[dict]) -> int:
    """Model responses in which every tool call was refused: each costs one extra round trip."""
    asked = collections.Counter(c["mid"] for c in calls)
    refused = collections.Counter(e["response"] for e in refusals if e.get("response"))
    return sum(1 for mid, n in refused.items() if n >= asked[mid])


# ---- statistics ---------------------------------------------------------------------------------------

def mean(xs) -> float | None:
    return statistics.fmean(xs) if xs else None


def median(xs) -> float | None:
    return statistics.median(xs) if xs else None


def bootstrap(nav: list[float], plain: list[float]) -> dict | None:
    """Difference of means (nav minus plain) with a 90% bootstrap interval; the same numbers on every run."""
    if not nav or not plain:
        return None
    rng = random.Random(BOOT_SEED)
    diffs = sorted(statistics.fmean(rng.choices(nav, k=len(nav))) - statistics.fmean(rng.choices(plain, k=len(plain))) for _ in range(BOOT_N))
    return {"diff": statistics.fmean(nav) - statistics.fmean(plain), "lo": diffs[int(0.05 * BOOT_N)], "hi": diffs[int(0.95 * BOOT_N) - 1]}


def block_key(session: str, lens: str | None, diff: str | None, dossier: str | None, rnd: str) -> tuple | None:
    """The block of a reviewer spawn: its parent session, what it read (DIFF; for the plan lens DOSSIER) and the round."""
    what = diff or (dossier if lens == "plan" else None)
    return (session, what, rnd) if what else None


def paired(rows: list[dict], metric: str) -> dict:
    """Paired difference (nav minus plain) inside blocks, with a 90% bootstrap interval over the blocks.

    ROWS are reviewer spawns with `block`, `arm` and METRIC (None when the spawn has no value). Only a block with a
    value in each arm counts. `half_pct` is the half-width of the interval as a percentage of the plain mean of
    those blocks: the smallest difference this data can show."""
    cells: dict[tuple, dict[str, list[float]]] = {}
    for r in rows:
        if r["block"] is not None and r[metric] is not None:
            cells.setdefault(r["block"], {"nav": [], "plain": []})[r["arm"]].append(r[metric])
    both = {k: v for k, v in cells.items() if v["nav"] and v["plain"]}
    diffs = [statistics.fmean(v["nav"]) - statistics.fmean(v["plain"]) for v in both.values()]
    out: dict = {"blocks": len({r["block"] for r in rows if r["block"] is not None}), "both": len(diffs), "diff": None, "lo": None, "hi": None, "half_pct": None}
    if diffs:
        rng = random.Random(BOOT_SEED)
        means = sorted(statistics.fmean(rng.choices(diffs, k=len(diffs))) for _ in range(BOOT_N))
        base = statistics.fmean(x for v in both.values() for x in v["plain"])
        out.update(diff=statistics.fmean(diffs), lo=means[int(0.05 * BOOT_N)], hi=means[int(0.95 * BOOT_N) - 1])
        out["half_pct"] = 100 * (out["hi"] - out["lo"]) / 2 / base if base else None
    return out


def unpaired(rows: list[dict], metric: str) -> dict | None:
    return bootstrap([r[metric] for r in rows if r["arm"] == "nav" and r[metric] is not None],
                     [r[metric] for r in rows if r["arm"] == "plain" and r[metric] is not None])


def decide(rows: list[dict], refused: int, escaped: int, min_spawns: int, min_blocks: int) -> dict:
    """The decision rule of the trial over the `reviewer` spawns ROWS (`arm`, `block`, `dollars`, `prompt_tokens`, `findings`).

    Rules 1 (dollars) and 2 (findings) use the paired difference when at least MIN_BLOCKS blocks hold both arms,
    else the unpaired one. Rule 3: escapes are fewer than half of the refusals; no refusal at all fails it."""
    n, m = (sum(1 for r in rows if r["arm"] == w) for w in ("nav", "plain"))
    found: dict = {}
    for metric in ("dollars", "prompt_tokens", "findings"):
        pair, flat = paired(rows, metric), unpaired(rows, metric)
        use = pair["both"] >= min_blocks
        found[metric] = {"paired": pair, "unpaired": flat, "basis": "paired" if use else "unpaired", "used": pair if use else flat}
    cost, outcome = found["dollars"]["used"], found["findings"]["used"]
    rules = {"cost": bool(cost and cost["hi"] < 0), "findings": bool(outcome and outcome["hi"] >= 0), "escapes": refused > 0 and escaped * 2 < refused}
    if n < min_spawns or m < min_spawns:
        verdict = "not enough data (%d and %d reviewer spawns)" % (n, m)
    elif refused == 0:
        verdict = "turn off (no refusal: the hook did not fire, or nothing was refused)"
    elif all(rules.values()):
        verdict = "keep"
    elif (cost and cost["lo"] > 0) or not rules["findings"] or not rules["escapes"]:
        # the data speaks against the trial: it costs more, it finds less, or the agents repeat most refused calls
        verdict = "turn off"
    else:
        verdict = "undecided (the cost difference is inside the noise: run longer, or decide on what the refusals bought)"
    return {"metrics": found, "rules": rules, "refused": refused, "escaped": escaped, "verdict": verdict, "min_blocks": min_blocks}


# ---- collecting and reporting -------------------------------------------------------------------------

def config_dirs(given: list[str]) -> list[str]:
    if given:
        return [os.path.expanduser(d) for d in given]
    return sorted(d for d in glob.glob(os.path.expanduser("~/.claude*")) if os.path.isdir(os.path.join(d, "projects")))


def find_transcripts(dirs: list[str], project: str | None, since: datetime):
    """Yield (session file, agent id, transcript path, bare agent type or None, written since the window start)."""
    for cfg in dirs:
        for pdir in sorted(glob.glob(os.path.join(cfg, "projects", "*"))):
            if project and project not in os.path.basename(pdir):
                continue
            for sdir in glob.glob(os.path.join(pdir, "*", "subagents")):
                for root, _, files in os.walk(sdir):
                    for f in files:
                        m = re.fullmatch(r"agent-(.+)\.jsonl", f)
                        if not m:
                            continue
                        path, kind = os.path.join(root, f), None
                        try:
                            with open(os.path.join(root, "agent-%s.meta.json" % m.group(1)), encoding="utf-8") as fh:
                                kind = str(json.load(fh).get("agentType") or "").rsplit(":", 1)[-1]
                        except (OSError, ValueError, AttributeError):
                            pass
                        fresh = datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) >= since
                        yield os.path.dirname(sdir) + ".jsonl", m.group(1), path, kind, fresh


def collect(a: argparse.Namespace) -> dict:
    since, until = when(a.since), when(a.until) if a.until else None
    wanted = [x.strip() for x in a.agents.split(",") if x.strip()]
    spawns: list[dict] = []
    known_ids: set[str] = set()
    finals: dict[str, dict[str, str]] = {}
    for session_file, aid, path, kind, fresh in find_transcripts(config_dirs(a.config_dir), a.project, since):
        known_ids.add(aid)
        if kind not in wanted or not fresh:
            continue
        t = parse_transcript(path)
        if not t["first"] or t["first"] < since or (until and t["first"] >= until):
            continue
        here = os.path.dirname(path)
        for key, fn in ((session_file, parent_finals), (here, journal_finals)):
            if key not in finals:
                finals[key] = fn(key)
        text = next((x for x in (t["own_final"], finals[session_file].get(aid), finals[here].get(aid)) if x and x.strip()), None)
        spawns.append({"agent": kind, "id": aid, "arm": arm(aid), "block": block_key(session_file, t["lens"], t["diff"], t["dossier"], t["round"]), "seconds": t["seconds"], "responses": t["responses"],
                       "prompt_tokens": t["prompt_tokens"], "output_tokens": t["output_tokens"], "dollars": t["dollars"],
                       "reading": reading(t["calls"]), "result_chars": t["result_chars"], "calls": t["calls"],
                       **outcome(kind, text, t["lens"])})
    events, log_found = read_log(a.log or default_log(), since, until)
    for s in spawns:
        mine = [e for e in events if e["id"] == s["id"] and e["event"] == "refused"]
        join_refusals(s["calls"], mine)
        s["all_refused"] = all_refused_responses(s["calls"], mine)
        del s["calls"]
    return {"since": since, "until": until, "agents": wanted, "spawns": spawns, "events": events, "log_found": log_found,
            "unmatched": sum(1 for e in events if e["id"] not in known_ids), "min_spawns": a.min_spawns, "min_blocks": a.min_blocks}


def bought(ev: list[dict]) -> dict:
    """What the `whole` refusals bought: the outcome of each, and the characters not read (the file's size in the
    refusal reason minus what the navigation calls on that file returned, per refusal that was not escaped)."""
    whole = [e for e in ev if e["event"] == "refused" and e["rule"] == "whole"]
    out = collections.Counter(e.get("outcome") for e in whole)
    skipped = sum(max(e["bytes"] - e["nav_chars"], 0) for e in whole if e["bytes"] is not None and e.get("outcome") in ("nav", "neither"))
    return {"refusals": len(whole), "escape": out["escape"], "nav": out["nav"], "neither": out["neither"], "unmatched": out["unmatched"],
            "with_bytes": sum(1 for e in whole if e["bytes"] is not None), "chars_not_read": skipped}


def per_arm(spawns: list[dict], events: list[dict], agent: str, which: str) -> dict:
    rows = [s for s in spawns if s["agent"] == agent and s["arm"] == which]
    done = [s for s in rows if s["has_final"]]
    ev = [e for e in events if e["agent"] == agent and arm(e["id"]) == which]
    reads: collections.Counter = collections.Counter()
    for s in rows:
        reads.update(s["reading"])
    kinds: collections.Counter = collections.Counter()
    for s in done:
        kinds.update(s["kinds"])
    finds = [s["findings"] for s in done if s["findings"] is not None]
    n = len(rows)
    return {
        "spawns": n, "no_final": n - len(done),
        "prompt_tokens": [s["prompt_tokens"] for s in rows], "dollars": [s["dollars"] for s in rows],
        "output_tokens": [s["output_tokens"] for s in rows], "responses": [s["responses"] for s in rows],
        "seconds": [s["seconds"] for s in rows], "result_chars": [s["result_chars"] for s in rows],
        "reads_per_spawn": {k: v / n for k, v in sorted(reads.items())} if n else {},
        "findings": finds, "kinds": dict(kinds), "no_finding": sum(1 for f in finds if f == 0),
        "unreached": sum(1 for s in done if s["unreached"]),
        "scout_rows": [s["scout_rows"] for s in done if s["scout_rows"] is not None],
        "lens": dict(collections.Counter(s["lens"] or "unknown" for s in rows)),
        "refused": dict(collections.Counter(e["rule"] for e in ev if e["event"] == "refused")),
        "escaped": dict(collections.Counter(e["rule"] for e in ev if e["event"] == "escaped")),
        "after_refusal": dict(collections.Counter(e["outcome"] for e in ev if e["event"] == "refused" and e.get("outcome"))),
        "whole": bought(ev),
        "refusals_per_spawn": mean([sum(1 for e in ev if e["event"] == "refused" and e["id"] == s["id"]) for s in rows
                                    if any(e["event"] == "refused" and e["id"] == s["id"] for e in ev)]),
        "all_refused": sum(s.get("all_refused", 0) for s in rows),
        "spawns_with_event": len({e["id"] for e in ev} & {s["id"] for s in rows}),
    }


def analyse(a: argparse.Namespace) -> dict:
    data = collect(a)
    out: dict = {"window": [data["since"].isoformat(), data["until"].isoformat() if data["until"] else None],
                 "spawns_scanned": len(data["spawns"]), "log_found": data["log_found"],
                 "unmatched_trial_lines": data["unmatched"], "agents": {}, "warnings": []}
    if not data["log_found"]:
        out["warnings"].append("WARNING: the hook log was not found; refusals and escapes are unknown")
    for agent in data["agents"]:
        arms = {w: per_arm(data["spawns"], data["events"], agent, w) for w in ("nav", "plain")}
        entry = {"arms": arms,
                 "diff_prompt_tokens": bootstrap(arms["nav"]["prompt_tokens"], arms["plain"]["prompt_tokens"]),
                 "diff_dollars": bootstrap(arms["nav"]["dollars"], arms["plain"]["dollars"]),
                 "diff_findings": bootstrap(arms["nav"]["findings"], arms["plain"]["findings"]),
                 "diff_scout_rows": bootstrap(arms["nav"]["scout_rows"], arms["plain"]["scout_rows"])}
        if agent == "reviewer":
            entry["decision"] = decide([x for x in data["spawns"] if x["agent"] == agent], sum(arms["nav"]["refused"].values()),
                                       sum(arms["nav"]["escaped"].values()), data["min_spawns"], data["min_blocks"])
        plain_events = sum(arms["plain"]["refused"].values()) + sum(arms["plain"]["escaped"].values())
        if plain_events:
            out["warnings"].append("WARNING: %d trial events in arm plain for %s: the profile said `on` for part of the window, "
                                   "or the arm function of the hook differs from this report" % (plain_events, agent))
        if arms["nav"]["spawns"] >= 20 and arms["nav"]["spawns_with_event"] == 0:
            out["warnings"].append("WARNING: no trial event for %s: the hook did not fire" % agent)
        out["agents"][agent] = entry
    if data["unmatched"]:
        out["warnings"].append("WARNING: %d trial log lines match no sub-agent transcript found (wrong --config-dir or an id that does not match)" % data["unmatched"])
    return out


# ---- output -------------------------------------------------------------------------------------------

def num(x, unit: str = "") -> str:
    if x is None:
        return "-"
    if unit == "$":
        return "$%.3f" % x
    if unit == "s":
        return "%.0fs" % x
    return ("%.1fk" % (x / 1000)) if abs(x) >= 10000 else ("%.0f" % x if abs(x) >= 100 else "%.2f" % x)


def pair(xs, unit: str = "") -> str:
    return "%s/%s" % (num(mean(xs), unit), num(median(xs), unit)) if xs else "-"


def diff_line(label: str, d: dict | None, unit: str = "") -> str:
    if not d:
        return "  %-26s -" % label
    return "  %-26s %s  90%% [%s, %s]" % (label, num(d["diff"], unit), num(d["lo"], unit), num(d["hi"], unit))


def share(k: int, n: int) -> str:
    return "%d%%" % round(100 * k / n) if n else "-"


def counts(d: dict, empty: str) -> str:
    return " ".join("%s %d" % kv for kv in sorted(d.items())) or empty


def interval(d: dict | None, unit: str = "") -> str:
    return "diff %s, 90%% [%s, %s]" % (num(d["diff"], unit), num(d["lo"], unit), num(d["hi"], unit)) if d and d["diff"] is not None else "no data"


def render(rep: dict) -> list[str]:
    lines = ["nav trial report: window %s .. %s, %d spawns, %d trial log lines match no transcript, log %s" % (
        rep["window"][0], rep["window"][1] or "now", rep["spawns_scanned"], rep["unmatched_trial_lines"], "read" if rep["log_found"] else "NOT FOUND")]
    lines += rep["warnings"]
    for agent, e in rep["agents"].items():
        n, p = e["arms"]["nav"], e["arms"]["plain"]

        def row(label, f):
            lines.append("  %-26s %-24s %s" % (label, f(n), f(p)))

        lines += ["", "%-28s %-24s %s" % (agent, "nav", "plain")]
        row("spawns / no final text", lambda x: "%d / %s" % (x["spawns"], share(x["no_final"], x["spawns"])))
        row("prompt tokens mean/med", lambda x: pair(x["prompt_tokens"]))
        lines.append(diff_line("diff prompt tokens", e["diff_prompt_tokens"]))
        row("dollars mean/med", lambda x: pair(x["dollars"], "$"))
        lines.append(diff_line("diff dollars", e["diff_dollars"], "$"))
        row("responses / output tok", lambda x: "%s / %s" % (num(mean(x["responses"])), num(mean(x["output_tokens"]))))
        row("seconds mean/med", lambda x: pair(x["seconds"], "s"))
        row("result chars per spawn", lambda x: num(mean(x["result_chars"])))
        for label, keys in (("whole/window Read (code)", ("read_whole", "read_window")), ("Grep content/other, Glob", ("grep_content", "grep_other", "glob")),
                            ("outline/item/find", ("code_outline", "code_item", "code_find")), ("callers/search/grep/doc", ("code_callers", "code_search", "code_grep", "doc_section"))):
            row(label, lambda x, keys=keys: " / ".join(num(x["reads_per_spawn"].get(k, 0)) for k in keys))
        if agent == "code-scout":
            row("path:line rows mean", lambda x: num(mean(x["scout_rows"])))
            lines.append(diff_line("diff rows", e["diff_scout_rows"]))
        else:
            row("findings mean (n)", lambda x: "%s (%d)" % (num(mean(x["findings"])), len(x["findings"])))
            lines.append(diff_line("diff findings", e["diff_findings"]))
            row("no finding / UNREACHED", lambda x: "%s / %s" % (share(x["no_finding"], len(x["findings"])), share(x["unreached"], len(x["findings"]))))
            row("kinds", lambda x: counts(x["kinds"], "-"))
            row("lens mix", lambda x: counts(x["lens"], "-"))
        row("refused by rule", lambda x: counts(x["refused"], "0"))
        row("escaped by rule", lambda x: counts(x["escaped"], "0"))
        row("after a refusal", lambda x: counts(x["after_refusal"], "-"))
        row("whole: escape/nav/neither", lambda x: "%d / %d / %d" % (x["whole"]["escape"], x["whole"]["nav"], x["whole"]["neither"]))
        row("whole: chars not read", lambda x: "%s (%d of %d with bytes)" % (num(x["whole"]["chars_not_read"]), x["whole"]["with_bytes"], x["whole"]["refusals"]))
        row("refusals per spawn with one", lambda x: num(x["refusals_per_spawn"]))
        row("responses all refused", lambda x: "%d" % x["all_refused"])
        row("spawns with a trial event", lambda x: "%d (%s)" % (x["spawns_with_event"], share(x["spawns_with_event"], x["spawns"])))
        d = e.get("decision")
        if d:
            for metric, unit, label in (("dollars", "$", "dollars"), ("prompt_tokens", "", "prompt tokens"), ("findings", "", "findings")):
                m = d["metrics"][metric]["paired"]
                small = "; smallest difference this data can show: %.0f%% of the plain mean" % m["half_pct"] if m["half_pct"] is not None else ""
                lines.append("  paired %-14s blocks %d, both arms %d; %s%s" % (label, m["blocks"], m["both"],
                             "diff %s, 90%% [%s, %s]" % (num(m["diff"], unit), num(m["lo"], unit), num(m["hi"], unit)) if m["diff"] is not None else "no data", small))
            for metric, label in (("dollars", "RULE 1 (dollars)"), ("findings", "RULE 2 (findings)")):
                lines.append("  %s uses the %s numbers%s" % (label, d["metrics"][metric]["basis"], "" if d["metrics"][metric]["basis"] == "paired" else
                             ": fewer than %d blocks hold both arms (%d)" % (d["min_blocks"], d["metrics"][metric]["paired"]["both"])))
            r = d["rules"]
            lines.append("  RULE 1 dollars lower, interval below zero: %s (%s)" % ("yes" if r["cost"] else "no", interval(d["metrics"]["dollars"]["used"], "$")))
            lines.append("  RULE 2 findings not lower beyond noise: %s (%s)" % ("yes" if r["findings"] else "no", interval(d["metrics"]["findings"]["used"])))
            lines.append("  RULE 3 escapes fewer than half of refusals: %s (%d escapes, %d refusals)" % ("yes" if r["escapes"] else "no", d["escaped"], d["refused"]))
            lines.append("VERDICT: %s" % d["verdict"])
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Judge the sub-agent navigation trial from recorded transcripts and the hook log.")
    ap.add_argument("--since", help="the time the trial was switched on (ISO date or time)")
    ap.add_argument("--until", help="end of the window (ISO date or time)")
    ap.add_argument("--config-dir", action="append", default=[], metavar="DIR", help="a Claude Code configuration directory; repeatable; default every ~/.claude* with projects/")
    ap.add_argument("--project", help="keep only project directories whose name contains this text")
    ap.add_argument("--agents", default="reviewer,code-scout", help="agent types in the trial, comma separated")
    ap.add_argument("--log", help="the hook log (default: the plugin's claude-hooks.log)")
    ap.add_argument("--min-spawns", type=int, default=200, help="spawns needed in each arm for a verdict (default 200)")
    ap.add_argument("--min-blocks", type=int, default=60, help="blocks holding both arms needed to decide on the paired numbers (default 60)")
    ap.add_argument("--json", metavar="FILE", help="also write the numbers as JSON")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.since:
        ap.error("--since is required")
    try:
        when(a.since)
        if a.until:
            when(a.until)
    except ValueError as exc:
        ap.error("not an ISO time: %s" % exc)
    rep = analyse(a)
    print("\n".join(render(rep)))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, indent=1, default=str)
    return 0


# ---- selftest -----------------------------------------------------------------------------------------

def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail=""):
        if not ok:
            bad.append("%s %s" % (name, detail))

    # The arm: the interface's test vectors, with the hash prefix and its parity worked out by hand.
    for aid, head, want in (("a0000000000000001", "0d1a427d", "plain"), ("a0000000000000003", "72aea9c0", "nav"),
                            ("a0000000000000004", "d3c11702", "nav"), ("agent-with-ü", "8d3e0f09", "plain")):
        check("arm head " + aid, hashlib.sha256(aid.encode()).hexdigest()[:8] == head)
        check("arm " + aid, arm(aid) == want, arm(aid))
    check("arm is by parity", int("0d1a427d", 16) % 2 == 1 and int("72aea9c0", 16) % 2 == 0 and int("d3c11702", 16) % 2 == 0)

    def pick(want: str, start: int) -> str:
        i = start
        while arm("aid%05d" % i) != want:
            i += 1
        return "aid%05d" % i

    with tempfile.TemporaryDirectory() as tmp:
        cfg = os.path.join(tmp, "cfg")
        proj = os.path.join(cfg, "projects", "app-one")
        sess = os.path.join(proj, "s1")
        os.makedirs(os.path.join(sess, "subagents", "workflows", "run"))

        def usage(i, o, cc, cr):
            return {"input_tokens": i, "output_tokens": o, "cache_creation_input_tokens": cc, "cache_read_input_tokens": cr}

        def asst(ts, mid, used, blocks, stop="tool_use"):
            return {"type": "assistant", "timestamp": ts, "uuid": ts + mid, "message": {"id": mid, "model": "claude-sonnet-5-5", "usage": used, "content": blocks, "stop_reason": stop}}

        def user(ts, content):
            return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": content}}

        def result(ts, text, tid="t"):
            return user(ts, [{"type": "tool_result", "tool_use_id": tid, "content": text}])

        ids = iter(range(1000))

        def call(name, **inp):
            return {"type": "tool_use", "id": "c%d" % next(ids), "name": name, "input": inp}

        outline = call("mcp__plugin_x_nav__code_outline", path="/w/src/a.ts")

        def put(aid, kind, recs, subdir=""):
            d = os.path.join(sess, "subagents", subdir)
            with open(os.path.join(d, "agent-%s.jsonl" % aid), "w") as fh:
                fh.write("\n".join(json.dumps(r) for r in recs) + "\n")
            with open(os.path.join(d, "agent-%s.meta.json" % aid), "w") as fh:
                json.dump({"agentType": "agentic-software-development:" + kind}, fh)

        report = ("CHANGES-REQUIRED\n# Change requests\n\n## CR-1: name it\n- Location: a.ts:1\n\n## CR-design-2: other\n\n"
                  "## DEFECT-1: breaks promise\n\n## OBJECTION-1: move it\n\nBLOCKING-1: x - Where: y\nOWNER-QUESTION-1: q\nBLOCKING-2: resolved\nNOTICED: src/a.ts:9 - bug - x\nNOTICED: none\nUNREACHED: none\n")
        nav1, nav2, plain1 = "a0000000000000003", "a0000000000000004", "a0000000000000001"
        split = usage(3, 100, 1000, 9000)
        grep_in = {"pattern": "foo", "path": "src", "output_mode": "content"}
        # nav1: one response split over two records (counted once); Read whole refused then code_outline;
        # Grep refused then the identical Grep (escape); the final report only in the parent's hand-back.
        put(nav1, "reviewer", [
            user("2026-12-10T10:00:00Z", "LENS: defects\nDIFF: /d/s1.diff\nROUND: 1\nQUESTION_SETS: correctness"),
            asst("2026-12-10T10:00:05Z", "m1", split, [{"type": "text", "text": "reading"}]),
            asst("2026-12-10T10:00:05.200Z", "m1", split, [call("Read", file_path="/w/src/a.ts")]),
            result("2026-12-10T10:00:06Z", "refused"),
            asst("2026-12-10T10:00:07Z", "m2", usage(2, 50, 0, 10000), [outline]),
            result("2026-12-10T10:00:08Z", "o" * 500, outline["id"]),
            asst("2026-12-10T10:00:09Z", "m3", usage(2, 50, 0, 10500), [call("Grep", **grep_in)]),
            result("2026-12-10T10:00:10Z", "refused"),
            asst("2026-12-10T10:00:12Z", "m4", usage(2, 50, 0, 11000), [call("Grep", **grep_in)]),
            result("2026-12-10T10:00:13Z", "hits hits"),
            asst("2026-12-10T10:00:14Z", "m5", usage(2, 50, 0, 11500), [call("Read", file_path="/w/README.md")]),
            result("2026-12-10T10:00:20Z", "doc"),
        ])
        put(nav2, "reviewer", [
            user("2026-12-10T11:00:00Z", "PAYLOAD_FILE: /p/x"),
            asst("2026-12-10T11:00:01Z", "n1", usage(2, 30, 0, 8000), [call("Read", file_path="/p/x")]),
            result("2026-12-10T11:00:02Z", "     1\tLENS: design\n     2\tDIFF: /d/other.diff\nROUND: 1\nQUESTION_SETS: x"),
            asst("2026-12-10T11:00:03Z", "n2", usage(2, 30, 0, 8200), [{"type": "text", "text": "PASS\nNOTICED: none\nUNREACHED: src/x.ts; src/y.ts"}], "end_turn"),
        ])
        put(plain1, "reviewer", [
            user("2026-12-10T12:00:00Z", "LENS: defects\nDIFF: /d/s1.diff\nROUND: 1"),
            asst("2026-12-10T12:00:01Z", "p1", usage(2, 30, 0, 20000), [call("Read", file_path="/w/src/a.ts"), call("Read", file_path="/w/src/a.ts", offset=5, limit=10)]),
            result("2026-12-10T12:00:02Z", "x" * 40),
        ])
        wf = pick("plain", 600)
        put(wf, "reviewer", [user("2026-12-10T14:00:00Z", "LENS: design"), asst("2026-12-10T14:00:01Z", "w1", usage(1, 1, 0, 1), [call("Read", file_path="/w/a.py")])], "workflows/run")
        with open(os.path.join(sess, "subagents", "workflows", "run", "journal.jsonl"), "w") as fh:
            fh.write(json.dumps({"type": "started", "agentId": wf}) + "\n")
            fh.write(json.dumps({"type": "result", "agentId": wf, "result": {"verdict": "CHANGES-REQUIRED", "crs": [{"id": "CR-1"}], "document": "# Change requests\n\n## CR-design-1: x\n",
                                                                          "unreached": ["src/a.py"], "notes": "NOTICED: src/b.py:2 - bug - y\n"}}) + "\n")
        put(pick("nav", 1), "reviewer", [user("2026-12-01T10:00:00Z", "LENS: defects"), asst("2026-12-01T10:00:01Z", "b1", usage(1, 1, 0, 1), [{"type": "text", "text": "PASS"}], "end_turn")])
        # nav3 (a scout): two parallel whole Reads both refused (one response, all refused, neither outcome); a third
        # whole Read refused and repeated (escape).
        scout = pick("nav", 200)
        put(scout, "code-scout", [
            user("2026-12-10T15:00:00Z", "ROOT: /w"),
            asst("2026-12-10T15:00:01Z", "c1", usage(2, 20, 0, 3000), [call("Read", file_path="/w/src/c.ts"), call("Read", file_path="/w/src/d.ts")]),
            result("2026-12-10T15:00:02Z", "refused"),
            asst("2026-12-10T15:00:03Z", "c2", usage(2, 20, 0, 3100), [call("Read", file_path="/w/src/e.ts")]),
            result("2026-12-10T15:00:04Z", "refused"),
            asst("2026-12-10T15:00:05Z", "c3", usage(2, 20, 0, 3200), [call("Read", file_path="/w/src/e.ts")]),
            result("2026-12-10T15:00:06Z", "e"),
            asst("2026-12-10T15:00:07Z", "c4", usage(2, 20, 0, 3300), [{"type": "text", "text": "1. where\n   src/a.ts:12  fn  does x\n   src/b.ts:7  fn  y\nNOTICED: none"}], "end_turn"),
        ], "workflows/run")
        put(pick("plain", 400), "implementer", [user("2026-12-10T13:00:00Z", "x"), asst("2026-12-10T13:00:01Z", "i1", usage(1, 1, 0, 1), [{"type": "text", "text": "done"}], "end_turn")])
        with open(os.path.join(proj, "s1.jsonl"), "w") as fh:
            body = "[Subagent hand-back] The text below is the final report.\n" + "\n".join("  " + l for l in report.splitlines())
            fh.write(json.dumps({"type": "queue-operation", "operation": "enqueue", "content": '<agent-message from="%s">\n%s\n</agent-message>' % (nav1, body)}) + "\n")
        log = os.path.join(tmp, "hooks.log")
        with open(log, "w") as fh:
            fh.write("2026-12-10T10:00:05.500Z refused s1 nav-trial reviewer %s Read whole: src/a.ts is 12000 bytes; use code_outline first, repeat the identical call to run it anyway\n" % nav1)
            fh.write("2026-12-10T15:00:01.500Z refused s1 nav-trial code-scout %s Read whole: c.ts is 3000 bytes, use code_outline\n" % scout)
            fh.write("2026-12-10T15:00:01.600Z refused s1 nav-trial code-scout %s Read whole: d.ts is 4000 bytes, use code_outline\n" % scout)
            fh.write("2026-12-10T15:00:03.500Z refused s1 nav-trial code-scout %s Read whole: e.ts is 500 bytes, use code_outline\n" % scout)
            fh.write("2026-12-10T15:00:05.500Z escaped s1 nav-trial code-scout %s Read whole\n" % scout)
            fh.write("2026-12-10T10:00:09.500Z refused s1 nav-trial reviewer %s Grep grep: use code_grep, repeat the identical call to run it anyway\n" % nav1)
            fh.write("2026-12-10T10:00:12.500Z escaped s1 nav-trial reviewer %s Grep grep\n" % nav1)
            fh.write("2026-12-10T12:00:01.500Z refused s1 nav-trial reviewer %s Read whole: x\n" % plain1)
            fh.write("2026-12-10T12:30:00Z refused s1 nav-trial reviewer %s Read whole: x\n" % pick("plain", 900))
            fh.write("2026-11-01T12:30:00Z refused s1 nav-trial reviewer %s Read whole: before the window\n" % nav1)
            fh.write("2026-12-10T12:31:00Z blocked s1 something else entirely\n")
        out_json = os.path.join(tmp, "o.json")
        base = ["--since", "2026-12-05", "--until", "2026-12-20", "--config-dir", cfg, "--log", log, "--min-spawns", "1", "--json", out_json]

        def run(*extra):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(base + list(extra))
            return rc, buf.getvalue(), json.load(open(out_json))

        rc, out, rep = run()
        rc2, out2, _ = run()
        check("exit", rc == 0 and rc2 == 0)
        check("two runs print the same", out == out2)
        rv, sc = rep["agents"]["reviewer"]["arms"], rep["agents"]["code-scout"]["arms"]
        check("window and filter", rv["nav"]["spawns"] == 2 and rv["plain"]["spawns"] == 2 and rep["spawns_scanned"] == 5, (rv["nav"]["spawns"], rv["plain"]["spawns"], rep["spawns_scanned"]))
        check("split response counted once", sorted(rv["nav"]["prompt_tokens"]) == [8002 + 8202, 10003 + 10002 + 10502 + 11002 + 11502], rv["nav"]["prompt_tokens"])
        check("output tokens counted once", sorted(rv["nav"]["output_tokens"]) == [60, 100 + 50 * 4], rv["nav"]["output_tokens"])
        check("seconds", sorted(rv["nav"]["seconds"]) == [3.0, 20.0], rv["nav"]["seconds"])
        want = sum(cost("sonnet", u) for u in [split, usage(2, 50, 0, 10000), usage(2, 50, 0, 10500), usage(2, 50, 0, 11000), usage(2, 50, 0, 11500), usage(2, 30, 0, 8000), usage(2, 30, 0, 8200)])
        check("dollars from list prices", abs(sum(rv["nav"]["dollars"]) - want) < 1e-9, (sum(rv["nav"]["dollars"]), want))
        check("findings by kind", rv["nav"]["kinds"] == {"CR": 2, "DEFECT": 1, "OBJECTION": 1, "BLOCKING": 1, "OWNER-QUESTION": 1, "NOTICED": 1}, rv["nav"]["kinds"])
        check("findings total", sorted(rv["nav"]["findings"]) == [0, 7], rv["nav"]["findings"])
        check("final from the hand-back, the own transcript and a workflow journal", rv["nav"]["no_final"] == 0 and rv["plain"]["no_final"] == 1
              and sorted(rv["plain"]["findings"]) == [2] and rv["plain"]["unreached"] == 1 and rv["plain"]["kinds"] == {"CR": 1, "NOTICED": 1}, (rv["nav"]["no_final"], rv["plain"]["no_final"]))
        check("unreached", rv["nav"]["unreached"] == 1, rv["nav"]["unreached"])
        check("lens mix from a prompt and from a tool result", rv["nav"]["lens"] == {"defects": 1, "design": 1}, rv["nav"]["lens"])
        r = rv["nav"]["reads_per_spawn"]
        check("reading counts", rv["plain"]["reads_per_spawn"] == {"read_whole": 1.0, "read_window": 0.5}
              and r["read_whole"] == 0.5 and r["grep_content"] == 1.0 and r["code_outline"] == 0.5 and r["read_other"] == 1.0, r)
        check("tool result chars", sorted(rv["plain"]["result_chars"]) == [0, 40], rv["plain"]["result_chars"])
        check("refusals by rule", rv["nav"]["refused"] == {"whole": 1, "grep": 1}, rv["nav"]["refused"])
        check("escapes", rv["nav"]["escaped"] == {"grep": 1}, rv["nav"]["escaped"])
        check("what the agent did next", rv["nav"]["after_refusal"] == {"nav": 1, "escape": 1}, rv["nav"]["after_refusal"])
        w = rv["nav"]["whole"]
        check("whole refusal: bytes parsed, outcome nav, chars not read", (w["refusals"], w["with_bytes"], w["nav"], w["escape"], w["neither"], w["chars_not_read"]) == (1, 1, 1, 0, 0, 12000 - 500), w)
        w = sc["nav"]["whole"]
        check("three outcomes after whole refusals", (w["refusals"], w["escape"], w["nav"], w["neither"], w["chars_not_read"]) == (3, 1, 0, 2, 7000), w)
        check("refusals per spawn with one", sc["nav"]["refusals_per_spawn"] == 3.0 and rv["nav"]["refusals_per_spawn"] == 2.0, (sc["nav"]["refusals_per_spawn"], rv["nav"]["refusals_per_spawn"]))
        check("responses with every call refused", sc["nav"]["all_refused"] == 2 and rv["nav"]["all_refused"] == 2, (sc["nav"]["all_refused"], rv["nav"]["all_refused"]))
        dm = rep["agents"]["reviewer"]["decision"]["metrics"]["dollars"]["paired"]
        check("blocks from the payload fields", dm["blocks"] == 2 and dm["both"] == 1, dm)
        want = sum(cost("sonnet", u) for u in [split, usage(2, 50, 0, 10000), usage(2, 50, 0, 10500), usage(2, 50, 0, 11000), usage(2, 50, 0, 11500)]) - cost("sonnet", usage(2, 30, 0, 20000))
        check("a block with one arm only is left out", abs(dm["diff"] - want) < 1e-9, (dm["diff"], want))
        check("events joined to the right spawn", rv["nav"]["spawns_with_event"] == 1 and rv["plain"]["spawns_with_event"] == 1)
        check("scout rows", sc["nav"]["scout_rows"] == [2], sc["nav"]["scout_rows"])
        check("unmatched trial lines", rep["unmatched_trial_lines"] == 1, rep["unmatched_trial_lines"])
        check("plain-arm warning names both causes", any("arm plain" in w and "arm function" in w and "`on`" in w for w in rep["warnings"]), rep["warnings"])
        check("unmatched warning", any("match no sub-agent transcript" in w for w in rep["warnings"]))
        check("a verdict line", any(l.startswith("VERDICT: ") for l in out.splitlines()))
        check("no session text in the output", "hits hits" not in out and "name it" not in out)
        _, _, rep3 = run("--agents", "reviewer", "--since", "2026-12-10T10:30:00")
        check("window start applies", rep3["agents"]["reviewer"]["arms"]["nav"]["spawns"] == 1)
        _, _, rep4 = run("--until", "2026-12-10T10:30:00")
        check("window end applies", rep4["agents"]["reviewer"]["arms"]["nav"]["spawns"] == 1 and rep4["agents"]["reviewer"]["arms"]["plain"]["spawns"] == 0)
        _, _, rep5 = run("--project", "no-such-project")
        check("project filter", rep5["spawns_scanned"] == 0)
        check("not enough data with the default minimum", "VERDICT: not enough data (2 and 2 reviewer spawns)" in run("--min-spawns", "200")[1])

    # The hook-did-not-fire warning: 20 nav spawns, no trial event at all, no log.
    with tempfile.TemporaryDirectory() as tmp:
        sd = os.path.join(tmp, "cfg", "projects", "p", "s", "subagents")
        os.makedirs(sd)
        made = i = 0
        while made < 20:
            aid = "x%04d" % i
            i += 1
            if arm(aid) != "nav":
                continue
            made += 1
            with open(os.path.join(sd, "agent-%s.jsonl" % aid), "w") as fh:
                fh.write(json.dumps({"type": "user", "timestamp": "2026-12-10T10:00:00Z", "message": {"content": "LENS: defects"}}) + "\n")
            with open(os.path.join(sd, "agent-%s.meta.json" % aid), "w") as fh:
                json.dump({"agentType": "agentic-software-development:reviewer"}, fh)
        buf = io.StringIO()
        with redirect_stdout(buf):
            main(["--since", "2026-12-01", "--config-dir", os.path.join(tmp, "cfg"), "--log", os.path.join(tmp, "none.log"), "--agents", "reviewer"])
        check("did-not-fire warning", "WARNING: no trial event for reviewer: the hook did not fire" in buf.getvalue())
        check("missing log said", "hook log was not found" in buf.getvalue())

    # The verdict: each branch. A spawn is a dict; BLOCK None puts it in no block.
    rng = random.Random(7)
    count = iter(range(100000))

    def spawns(which: str, dollars: float, finds: float, n: int = 300, block=None) -> list[dict]:
        return [{"arm": which, "block": block, "dollars": dollars + rng.uniform(-0.1, 0.1), "prompt_tokens": dollars * 1000 + rng.uniform(-50, 50),
                 "findings": finds + rng.uniform(-1, 1)} for _ in range(n)]

    good = spawns("nav", 1.0, 5) + spawns("plain", 2.0, 5)
    check("verdict keep", decide(good, 100, 10, 200, 60)["verdict"] == "keep")
    d = decide(spawns("nav", 2.5, 5) + spawns("plain", 2.0, 5), 100, 10, 200, 60)
    check("verdict off: cost higher", d["verdict"] == "turn off" and not d["rules"]["cost"] and d["rules"]["escapes"], d["rules"])
    same = [{"arm": w, "block": None, "dollars": 2.0 + (0.1 if i % 2 else -0.1), "prompt_tokens": 2000.0, "findings": 5.0 + (1 if i % 2 else -1)}
            for w in ("nav", "plain") for i in range(300)]
    d = decide(same, 100, 10, 200, 60)
    check("verdict undecided: the cost difference is inside the noise", d["verdict"].startswith("undecided") and not d["rules"]["cost"]
          and d["rules"]["findings"] and d["rules"]["escapes"], d["verdict"])
    d = decide(spawns("nav", 1.0, 2) + spawns("plain", 2.0, 5), 100, 10, 200, 60)
    check("verdict off: findings lower", d["verdict"] == "turn off" and not d["rules"]["findings"] and d["rules"]["cost"], d["rules"])
    d = decide(good, 100, 50, 200, 60)
    check("verdict off: escapes at half", d["verdict"] == "turn off" and not d["rules"]["escapes"] and d["rules"]["cost"] and d["rules"]["findings"], d["rules"])
    d = decide(good, 0, 0, 200, 60)
    check("verdict off: no refusal says why", d["verdict"] == "turn off (no refusal: the hook did not fire, or nothing was refused)" and not d["rules"]["escapes"], d["verdict"])
    check("verdict keep when findings are higher", decide(spawns("nav", 1.0, 8) + spawns("plain", 2.0, 5), 100, 10, 200, 60)["verdict"] == "keep")
    check("verdict not enough data", decide(spawns("nav", 1.0, 5, 199) + spawns("plain", 2.0, 5, 250), 100, 10, 200, 60)["verdict"] == "not enough data (199 and 250 reviewer spawns)")

    # Paired comparison: block A holds both arms, block B both arms with more spawns, block C one arm only.
    def cell(block, which, values):
        return [{"arm": which, "block": block, "dollars": v, "prompt_tokens": v, "findings": 5.0} for v in values]

    mixed = cell("A", "nav", [1.0, 3.0]) + cell("A", "plain", [6.0]) + cell("B", "nav", [10.0]) + cell("B", "plain", [10.0, 14.0]) + cell("C", "nav", [99.0]) + [
        {"arm": "plain", "block": None, "dollars": 5.0, "prompt_tokens": 5.0, "findings": 5.0}]
    pm = paired(mixed, "dollars")
    check("paired: blocks in total, with both arms, estimate", (pm["blocks"], pm["both"]) == (3, 2) and abs(pm["diff"] - ((2.0 - 6.0) + (10.0 - 12.0)) / 2) < 1e-9, pm)
    check("paired: interval holds the estimate and a half-width is given", pm["lo"] <= pm["diff"] <= pm["hi"] and pm["half_pct"] is not None and pm["half_pct"] >= 0, pm)
    check("paired: a spawn with no payload field is in no block", block_key("s", "defects", None, None, "1") is None and block_key("s", "plan", None, "/d.md", "1") == ("s", "/d.md", "1")
          and block_key("s", "defects", "/x.diff", "/d.md", "2") == ("s", "/x.diff", "2") and block_key("s", "design", None, "/d.md", "1") is None)
    check("paired: nothing to pair", paired(cell("A", "nav", [1.0]), "dollars")["diff"] is None)
    # Opposite signs: the unpaired difference is positive (nav spawns sit in big blocks), the paired one is negative in every block.
    opposite = (cell("big", "nav", [1000.0] * 3) + cell("small", "plain", [10.0] * 3)
                + cell("p1", "nav", [9.0]) + cell("p1", "plain", [10.0]) + cell("p2", "nav", [19.0]) + cell("p2", "plain", [20.0]) + cell("p3", "nav", [29.0]) + cell("p3", "plain", [30.0]))
    d = decide(opposite, 10, 1, 1, 3)
    check("unpaired and paired differ in sign", d["metrics"]["dollars"]["unpaired"]["diff"] > 0 and d["metrics"]["dollars"]["paired"]["diff"] < 0, d["metrics"]["dollars"])
    check("the verdict follows the paired numbers", d["verdict"] == "keep" and d["metrics"]["dollars"]["basis"] == "paired", d["verdict"])
    d = decide(opposite, 10, 1, 1, 4)
    check("fewer blocks than --min-blocks: the unpaired numbers decide", d["verdict"] == "turn off" and d["metrics"]["dollars"]["basis"] == "unpaired" and not d["rules"]["cost"], d["verdict"])
    good_nav, good_plain = [r["dollars"] for r in good if r["arm"] == "nav"], [r["dollars"] for r in good if r["arm"] == "plain"]
    check("bootstrap is stable", bootstrap(good_nav, good_plain) == bootstrap(good_nav, good_plain) and paired(mixed, "dollars") == paired(mixed, "dollars"))
    check("bootstrap sign", bootstrap([1.0, 2.0, 3.0], [10.0, 11.0, 12.0])["hi"] < 0)
    check("bootstrap of nothing", bootstrap([], [1.0]) is None)
    check("code files only", is_code("/w/a.ts") and not is_code("/w/a.md") and not is_code("/w/.agent-staging/a.ts"))
    if bad:
        print("\n".join("FAIL " + b for b in bad))
        return 1
    print("nav_trial_report selftest: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
