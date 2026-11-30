#!/usr/bin/env python3
"""The start pack of a fresh /plan phase session.

Under the runner a /plan run ends its session at every phase checkpoint (`run_dossier.py`,
ASD_RUNNER_PLAN_SESSIONS) and the next phase starts in a new session. That session used to
re-read the phase docs, the whole dossier and the findings file (25% of all plan cost was this
start-up). This script builds what it needs instead, in one block:

  - the last checkpoint summaries in full (the Phase 0 one too: it names the mode and `${RUN_ROOT}`),
    earlier ones as a line each;
  - the path of the phase doc it must read;
  - only the dossier sections that phase needs (PHASE_SECTIONS: derived from references/plan/phase-N.md);
  - the paths of the findings, register and frame files;
  - the owner's answers given since the last checkpoint.

    plan_resume_pack.py --root R --dossier ID --checkpoints cp.json [--run KEY] [--phase N]
                        [--since ISO] [--questions-dir D] [--lines N]
    plan_resume_pack.py --selftest

`--checkpoints` is the runner's checkpoint list (a JSON list of {name, summary}). The phase to
start is the one the last checkpoint's `NEXT:` line names, else the one after its own. The pack goes
to stdout; the runner hands it to the session as its first message.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Which dossier sections each phase reads, derived from references/plan/phase-N.md. Phases 0-3 run
# before the dossier exists (a re-plan reads the Build log's tail and the sections its note questions,
# through `dossier_edit.py section`); Phase 4 writes it from the register, the findings and the frame.
# "Build log" is always the tail. "Decisions" is the Phase 3 register copied with its rulings.
PHASE_SECTIONS: dict[int, list[str]] = {
    0: [],
    1: [],
    2: [],
    3: [],
    4: [],
    5: ["Decisions", "Contract", "Work packages", "Approach"],
    6: ["Contract", "Acceptance criteria"],
    # Phase 7: the second reader and the reviewer read the whole dossier themselves; the orchestrator builds their payloads
    # and applies the fixes, so it needs the framing sections and the log, and opens the rest on a named finding.
    7: ["Problem", "Approach", "Decisions", "Build log"],
    8: ["Problem", "Approach", "Decisions", "Build log"],
}
# A phase 4 that finds the dossier file already there is a re-plan: its sections are the ones to fix.
REPLAN_SECTIONS = ["Problem", "Approach", "Decisions", "Contract", "Work packages", "Acceptance criteria", "Build log"]
# Phases 1-3 of a re-plan read the log's tail (the note that sent the dossier back) and nothing else.
REPLAN_EARLY = ["Build log"]

FULL_LAST = 3          # checkpoint summaries kept whole
SUMMARY_CLIP = 3500
DEFAULT_LINES = 120    # per section; the log keeps its newest lines
LOG_LINES = 40


def phase_of(name: str) -> int | None:
    m = re.search(r"Phase\s+(\d+)", name or "")
    return int(m.group(1)) if m else None


def next_line(summary: str) -> str:
    for ln in reversed((summary or "").splitlines()):
        if ln.strip().startswith("NEXT:"):
            return ln.strip()
    return ""


def next_phase(cps: list[dict]) -> int:
    """The phase the next session starts: the last checkpoint's NEXT line names it, else the one after its own."""
    if not cps:
        return 0
    last = cps[-1]
    own = phase_of(last.get("name", ""))
    nxt = next_line(last.get("summary", ""))
    m = re.search(r"Phase\s+(\d+)", nxt)
    if m:
        return int(m.group(1))
    return (own + 1) if own is not None else 0


def is_phase_end(cp: dict) -> bool:
    """A checkpoint that closes its phase: its NEXT line points at another phase (or names none). A Phase 2
    checkpoint taken after a few settled findings says `NEXT: Phase 2 ...` and is no place to cut the session."""
    own = phase_of(cp.get("name", ""))
    m = re.search(r"Phase\s+(\d+)", next_line(cp.get("summary", "")))
    if own is None:
        return True
    return not (m and int(m.group(1)) == own)


def clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[:n].rstrip() + " [cut]"


def find_paths(cps: list[dict], root: str, dossier: str) -> dict:
    """The findings, register, frame and dossier files: the paths the checkpoints name, else root-relative."""
    blob = "\n".join(c.get("summary", "") for c in cps)
    out: dict[str, str] = {}
    for kind, pat in (("findings", r"findings\.md"), ("register", r"register\.md"), ("frame", r"frame\.md")):
        hits = re.findall(r"(/[^\s`'\"()\[\]]*\.agent-staging/plan-[^\s/`'\"]+/" + pat + ")", blob)
        for h in reversed(hits):
            if os.path.exists(h):
                out[kind] = h
                break
        if kind not in out:
            cands = sorted(glob.glob(os.path.join(root, ".agent-staging", "plan-*", kind + ".md")), key=os.path.getmtime)
            if dossier:
                pref = [c for c in cands if os.path.basename(os.path.dirname(c)) == f"plan-{dossier}"]
                cands = pref or cands
            if cands:
                out[kind] = cands[-1]
    hits = re.findall(r"(/[^\s`'\"()\[\]]*\.discovery/dossiers/W-\d+[^\s`'\"()\[\]]*\.md)", blob)
    for h in reversed(hits):
        if os.path.exists(h):
            out["dossier"] = h
            break
    if "dossier" not in out and dossier:
        base = os.path.dirname(out["findings"]) if "findings" in out else ""
        roots = [root] + ([os.path.dirname(os.path.dirname(os.path.dirname(base)))] if base else [])
        for r in roots:
            c = sorted(glob.glob(os.path.join(r, ".discovery", "dossiers", f"{dossier}*.md")))
            if c:
                out["dossier"] = c[0]
                break
    return out


def owner_answers(run: str, dossier: str, since: str, qdir: str | None = None) -> list[str]:
    d = qdir or os.environ.get("ASD_QUESTIONS_DIR") or os.path.expanduser("~/.agentic/questions")
    rows: list[tuple[str, str]] = []
    for p in glob.glob(os.path.join(d, "*.jsonl")):
        try:
            with open(p, encoding="utf-8") as fh:
                lines = [json.loads(x) for x in fh if x.strip()]
        except (OSError, ValueError):
            continue
        if not lines:
            continue
        q = lines[0]
        if not ((run and q.get("run") == run) or (dossier and q.get("dossier") == dossier)):
            continue
        for ln in lines:
            if ln.get("kind") == "answer" and (ln.get("from") == "owner" or ln.get("accepted") is True) \
                    and str(ln.get("ts", ""))[:19] > since[:19]:
                topic = q.get("topic") or q.get("qkind") or "question"
                qid = os.path.basename(p)[:-len(".jsonl")]
                opt = f" [{ln['option']}]" if ln.get("option") else ""
                rows.append((str(ln.get("ts", "")), f"- {qid} ({topic}){opt}: {clip(' '.join(str(ln.get('text', '')).split()), 700)}"))
                break
    return [r for _, r in sorted(rows)]


def dossier_sections(path: str, names: list[str], lines: int) -> list[str]:
    try:
        import dossier_edit
        text = dossier_edit.read_overlaid(path)
    except Exception as e:  # a missing module or file: the pack names the path instead
        return [f"(could not read {path}: {e})"]
    out = []
    for n in names:
        cap = LOG_LINES if n == "Build log" else lines
        try:
            out.append(dossier_edit.section(text, n, cap))
        except Exception:
            out.append(f"(no `## {n}` yet)")
    return out


def sections_for(phase: int, dossier_exists_at_phase4: bool) -> list[str]:
    if phase in (1, 2, 3) and dossier_exists_at_phase4:
        return REPLAN_EARLY
    if phase == 4 and dossier_exists_at_phase4:
        return REPLAN_SECTIONS
    return PHASE_SECTIONS.get(phase, [])


def build_pack(root: str, dossier: str, cps: list[dict], run: str = "", since: str = "", phase: int | None = None,
               qdir: str | None = None, lines: int = DEFAULT_LINES) -> str:
    ph = next_phase(cps) if phase is None else phase
    paths = find_paths(cps, root, dossier)
    doc = os.path.join(os.path.dirname(HERE), "references", "plan", f"phase-{ph}.md")
    rows = [f"RESUME PACK for /plan phase {ph}. This session is a fresh one: the earlier phases are done.",
            f"Read only this pack and the phase doc `{doc}` (whole, once). Do not read the whole dossier, the findings file "
            "or another phase's doc; open a dossier section or finding only when the phase needs more than the pack holds "
            "(`dossier_edit.py section`, `doc_section`).",
            f"Task root: {root}. Dossier or run: {dossier or run or 'unknown'}."]
    rows.append("")
    rows.append("Checkpoints:")
    for i, cp in enumerate(cps, 1):
        whole = i > len(cps) - FULL_LAST or phase_of(cp.get("name", "")) == 0
        if whole:
            rows.append(f"{i}. {cp.get('name', '')}: {clip(cp.get('summary', ''), SUMMARY_CLIP)}")
        else:
            first = (cp.get("summary", "").strip().splitlines() or [""])[0]
            rows.append(f"{i}. {cp.get('name', '')}: {clip(first, 200)} {next_line(cp.get('summary', ''))}".rstrip())
    nxt = next(filter(None, (next_line(c.get("summary", "")) for c in reversed(cps))), "")
    if nxt:
        rows.append(nxt)
    rows.append("")
    rows.append("Files on disk:")
    for k in ("findings", "register", "frame", "dossier"):
        if k in paths:
            try:
                size = os.path.getsize(paths[k])
            except OSError:
                size = 0
            rows.append(f"- {k}: {paths[k]} ({size} bytes)")
        else:
            rows.append(f"- {k}: not written yet")
    answers = owner_answers(run, dossier, since, qdir) if since else []
    rows.append("")
    rows.append("Owner answers since the last checkpoint:" + ("" if answers else " none"))
    rows.extend(answers)
    names = sections_for(ph, "dossier" in paths and ph in (1, 2, 3, 4))
    if names and "dossier" in paths:
        rows.append("")
        rows.append(f"Dossier sections for phase {ph} ({paths['dossier']}); the log is its newest {LOG_LINES} lines:")
        for s in dossier_sections(paths["dossier"], names, lines):
            rows.append(s)
    elif names:
        rows.append("")
        rows.append(f"Dossier sections phase {ph} needs: {', '.join(names)} (no dossier file found: write or locate it first).")
    else:
        rows.append("")
        rows.append(f"Phase {ph} needs no dossier section: it works from the files above"
                    + (" (the dossier is written in Phase 4)." if ph < 4 else "."))
    rows.append("")
    rows.append("Learned rules: your first phase_checkpoint of this session returns the `plan` rules' ids; open the ones that bear "
                "with `doc_section docs/learned-rules.md <id>`.")
    return "\n".join(rows)


# -- selftest ------------------------------------------------------------------------------------------

def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool) -> None:
        print(("ok   " if ok else "FAIL ") + name)
        if not ok:
            bad.append(name)

    cps = [{"name": "Phase 0 — plan: mode", "summary": "mode: local. RUN_ROOT=/r\nNEXT: Phase 1 — frame"},
           {"name": "Phase 2 — plan: findings", "summary": "settled 4\nNEXT: Phase 2 — more findings"},
           {"name": "Phase 2 — plan: investigate", "summary": "findings written\nNEXT: Phase 3 — register"}]
    check("next_phase reads the NEXT line", next_phase(cps) == 3)
    check("next_phase without NEXT is the one after", next_phase([{"name": "Phase 4 — plan: x", "summary": "done"}]) == 5)
    check("a checkpoint that stays in its phase is no phase end", not is_phase_end(cps[1]))
    check("a checkpoint pointing on is a phase end", is_phase_end(cps[2]) and is_phase_end(cps[0]))
    check("no NEXT line is a phase end", is_phase_end({"name": "Phase 4 — plan: x", "summary": "done"}))
    check("every phase 0-8 has a section list", sorted(PHASE_SECTIONS) == list(range(9)))
    check("section names are the dossier's fixed headings", all(
        s in ("Problem", "Approach", "Decisions", "Contract", "Work packages", "Acceptance criteria", "Build log")
        for v in PHASE_SECTIONS.values() for s in v))

    with tempfile.TemporaryDirectory() as t:
        stg = os.path.join(t, ".agent-staging", "plan-W-009")
        os.makedirs(stg)
        os.makedirs(os.path.join(t, ".discovery", "dossiers"))
        for n in ("findings", "register", "frame"):
            open(os.path.join(stg, n + ".md"), "w").write(n + "\n")
        body = ["---", "id: W-009", "status: planned", "---", "", "## Problem", "p1", "", "## Approach", "a1", "",
                "## Decisions", "d1", "", "## Contract", "c1", "c2", "", "## Work packages", "w1", "",
                "## Acceptance criteria", "ac1", "", "## Build log"] + [f"- log {i}" for i in range(100)]
        open(os.path.join(t, ".discovery", "dossiers", "W-009-x.md"), "w").write("\n".join(body) + "\n")
        qd = os.path.join(t, "q")
        os.makedirs(qd)
        with open(os.path.join(qd, "r.W-009.Q1.jsonl"), "w") as fh:
            fh.write(json.dumps({"ts": "2026-01-01T10:00:00Z", "kind": "question", "dossier": "W-009", "topic": "plan-confirm"}) + "\n")
            fh.write(json.dumps({"ts": "2026-01-01T12:00:00.5Z", "from": "owner", "kind": "answer", "option": "A", "text": "All as recommended"}) + "\n")
        with open(os.path.join(qd, "r.W-009.Q2.jsonl"), "w") as fh:
            fh.write(json.dumps({"ts": "2026-01-01T09:00:00Z", "kind": "question", "dossier": "W-009", "topic": "plan-frame"}) + "\n")
            fh.write(json.dumps({"ts": "2026-01-01T09:30:00Z", "from": "owner", "kind": "answer", "option": "A", "text": "Go"}) + "\n")
        with open(os.path.join(qd, "r.W-077.Q1.jsonl"), "w") as fh:
            fh.write(json.dumps({"ts": "2026-01-01T09:00:00Z", "kind": "question", "dossier": "W-077"}) + "\n")
            fh.write(json.dumps({"ts": "2026-01-01T13:00:00Z", "from": "owner", "kind": "answer", "text": "other run"}) + "\n")
        cps7 = cps[:2] + [{"name": "Phase 6 — plan: pre-check", "summary": f"ok, findings {stg}/findings.md\nNEXT: Phase 7 — review"}]
        p7 = build_pack(t, "W-009", cps7, since="2026-01-01T10:30:00Z", qdir=qd)
        check("phase 7 pack names the phase doc", "phase-7.md" in p7)
        check("phase 7 pack holds Problem and Decisions, not the Contract", "p1" in p7 and "d1" in p7 and "c2" not in p7)
        check("the pack keeps the log's tail only", "log 99" in p7 and "log 10" not in p7 and "earlier line" in p7)
        check("the pack lists the findings path", os.path.join(stg, "findings.md") in p7)
        check("an answer after the checkpoint is in the pack, an older and a foreign one are not",
              "All as recommended" in p7 and "Go" not in p7.split("Owner answers")[1] and "other run" not in p7)
        p6 = build_pack(t, "W-009", cps7, phase=6, qdir=qd)
        check("phase 6 pack holds Contract and Acceptance only", "c1" in p6 and "ac1" in p6 and "p1" not in p6.split("Dossier sections")[1])
        p3 = build_pack(t, "W-009", cps[:1], phase=3, qdir=qd)
        check("phase 3 of a re-plan reads the log's tail only", "log 99" in p3 and "c1" not in p3 and "ac1" not in p3)
        with tempfile.TemporaryDirectory() as e:
            check("phase 3 of a new plan has no dossier section", "needs no dossier section" in build_pack(e, "W-1", cps[:1], phase=3, qdir=qd))
        p4 = build_pack(t, "W-009", cps7, phase=4, qdir=qd)
        check("phase 4 with a dossier file there is a re-plan: the sections are in", "c1" in p4 and "ac1" in p4)
        check("the pack is small: under 12 KB for a 100-line log", len(p7) < 12000)
        check("the Phase 0 summary stays whole", "RUN_ROOT=/r" in p7)
    print("plan_resume_pack: " + ("all checks passed" if not bad else f"{len(bad)} FAILED"))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--root", default=".")
    ap.add_argument("--dossier", default="")
    ap.add_argument("--run", default="")
    ap.add_argument("--checkpoints", default="")
    ap.add_argument("--phase", type=int)
    ap.add_argument("--since", default="")
    ap.add_argument("--questions-dir", default=None)
    ap.add_argument("--lines", type=int, default=DEFAULT_LINES)
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    cps: list[dict] = []
    if a.checkpoints:
        try:
            with open(a.checkpoints, encoding="utf-8") as fh:
                cps = [c for c in json.load(fh) if isinstance(c, dict)]
        except (OSError, ValueError) as e:
            print(f"plan_resume_pack: {e}", file=sys.stderr)
            return 1
    since = a.since
    if not since and a.checkpoints:
        import datetime
        since = datetime.datetime.fromtimestamp(os.path.getmtime(a.checkpoints), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(build_pack(os.path.abspath(a.root), a.dossier, cps, a.run, since, a.phase, a.questions_dir, a.lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
