#!/usr/bin/env python3
"""Where a run's session ends, the resume block it leaves, and the pack the next session starts from.

Under the runner (`run_dossier.py`) /plan, /work-on and /fix-deferred end their session at every phase
(or step) end and the next one starts in a new session. One rule decides the cut for all three
(SPECS, `is_cut`): a `phase_checkpoint` whose `NEXT:` line names another phase (step) than its own.

The hand-off is a document, not a message the runner composes. Every checkpoint overwrites the run's
**resume block**, `<main checkout>/.discovery/resume/<run key>.md` (kept out of `git status`): the
phase it closed, its `NEXT:` line, the summary as the state, the learned rules for the next phase and
the owner's answers since. The checkpoint tool writes it in the same call (`--write-block`); the
runner writes it from its own record only when the tool did not (an older plugin, another host).

The pack (`build_pack`) is that block inline plus what the next phase reads:

  - the path of the phase doc (or the command's step section) it must read;
  - the dossier sections that phase works from, taken from the phase doc's own `<!-- Reads: ... -->`
    line (`check_docs.py` keeps it valid), after the command's core sections;
  - the paths of the run's files; earlier checkpoints as one line each (the build log is the record).

    resume_pack.py --root R --dossier ID --checkpoints cp.json [--command plan|work-on|fix-deferred]
                   [--run KEY] [--phase N] [--since ISO] [--questions-dir D] [--lines N]
    resume_pack.py --write-block --root R [--run KEY] [--dossier PATH]   # stdin: {"phase", "summary", "rules"}
    resume_pack.py --selftest

`--checkpoints` is the runner's checkpoint list (a JSON list of {name, summary}). The phase to start
is the one the last checkpoint's `NEXT:` line names. The pack goes to stdout; the runner hands it to
the session as its second message.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

DOSSIER_SECTIONS = ("Problem", "Approach", "Decisions", "Contract", "Work packages", "Acceptance criteria", "Build log")


@dataclass(frozen=True)
class Spec:
    """How one command is cut into sessions. `unit` is the word its checkpoints count in; a checkpoint of unit
    `first`..`last`-1 whose NEXT line names another unit ends the session (the last unit's report follows it, so it
    never cuts). `bare_next_cuts`: a NEXT line naming no unit closes the unit too (/plan); elsewhere it is a step
    inside the unit (`NEXT: launch wave 2 ...`). `doc` is the file the next session reads, `core` the dossier sections
    every pack of the command carries, `front` whether the dossier's front matter rides along."""
    unit: str
    first: int
    last: int
    bare_next_cuts: bool
    env: str
    doc: str
    core: tuple[str, ...] = ()
    front: bool = False


SPECS: dict[str, Spec] = {
    "plan": Spec("Phase", 0, 8, True, "ASD_RUNNER_PLAN_SESSIONS", "references/plan/phase-{n}.md"),
    # Phases 0 to 2 are one session: 0 and 1 are checkpointed together and are small, and Phase 2 starts from them.
    "work-on": Spec("Phase", 2, 9, False, "ASD_RUNNER_WORKON_SESSIONS", "references/work-on/phase-{n}.md",
                    core=("Problem", "Approach"), front=True),
    # Steps 1 to 3 are one prep call (one session); Step 7's report follows it.
    "fix-deferred": Spec("Step", 3, 7, False, "ASD_RUNNER_FD_SESSIONS", "commands/fix-deferred.md"),
}

# A /plan phase 4 that finds the dossier file already there is a re-plan: its sections are the ones to fix.
REPLAN_SECTIONS = ["Problem", "Approach", "Decisions", "Contract", "Work packages", "Acceptance criteria", "Build log"]
# Phases 1-3 of a re-plan read the log's tail (the note that sent the dossier back) and nothing else.
REPLAN_EARLY = ["Build log"]

SUMMARY_CLIP = 6000    # the checkpoint tool's own limit: the block holds the summary whole
DEFAULT_LINES = 120    # per section; the log keeps its newest lines
LOG_LINES = 40
FRONT_LINES = 60
RESUME_EXCLUDE = ".discovery/resume/"
READS_RE = re.compile(r"^<!--\s*Reads:\s*(.*?)\s*-->\s*$")


# -- the cut rule --------------------------------------------------------------------------------------

def sessions_on(command: str, env: dict | None = None) -> bool:
    """The command gets a fresh session per phase (step); its `ASD_RUNNER_*_SESSIONS=0` turns that off."""
    spec = SPECS.get(command)
    e = os.environ if env is None else env
    return spec is not None and (e.get(spec.env) or "1").strip() != "0"


def unit_of(spec: Spec, text: str) -> int | None:
    m = re.search(spec.unit + r"\s+(\d+)", text or "")
    return int(m.group(1)) if m else None


def next_line(summary: str) -> str:
    for ln in reversed((summary or "").splitlines()):
        if ln.strip().startswith("NEXT:"):
            return ln.strip()
    return ""


def is_cut(command: str, cp: dict) -> bool:
    """The checkpoint closes a phase (step) of COMMAND and a later one is still to run: the session ends here whatever
    its context. A checkpoint inside the unit does not cut (its NEXT line names the same unit, or outside /plan none:
    `NEXT: Phase 2 — more findings`, `NEXT: Skill phase4-wave ...`, `NEXT: wait for CI ...`), nor the last unit's own."""
    spec = SPECS.get(command)
    if spec is None:
        return False
    own = unit_of(spec, cp.get("name", ""))
    if own is None or not (spec.first <= own < spec.last):
        return False
    nxt = unit_of(spec, next_line(cp.get("summary", "")))
    return spec.bare_next_cuts if nxt is None else nxt != own


def next_unit(command: str, cps: list[dict]) -> int:
    """The phase (step) the next session starts: the one the last checkpoint's NEXT line names; with none named, the
    one after its own under /plan, its own elsewhere (a split inside a phase)."""
    spec = SPECS[command]
    if not cps:
        return spec.first if command != "plan" else 0
    own = unit_of(spec, cps[-1].get("name", ""))
    nxt = unit_of(spec, next_line(cps[-1].get("summary", "")))
    if nxt is not None:
        return nxt
    if own is None:
        return 0
    return own + 1 if spec.bare_next_cuts else own


def clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[:n].rstrip() + " [cut]"


# -- the resume block ----------------------------------------------------------------------------------

def _git(cwd: str, *a: str) -> str:
    try:
        r = subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def main_top(root: str) -> str:
    """The main checkout ROOT belongs to (a worktree's call lands on the same block), else ROOT itself."""
    root = os.path.abspath(root)
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir") if os.path.isdir(root) else ""
    if common and os.path.basename(common) == ".git":
        return os.path.dirname(os.path.realpath(common))
    return root


def block_path(root: str, key: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.\-]", "-", key or "")   # a run key may carry item ids (`.plan-D-1,D-2`)
    if not safe.strip(".-"):
        raise ValueError(f"bad run key: {key!r}")
    return os.path.join(main_top(root), ".discovery", "resume", safe + ".md")


def dossier_id(path: str) -> str:
    """The dossier's id: its front matter `id:`, else the `W-NNN` its file name starts with."""
    try:
        with open(path, encoding="utf-8") as fh:
            m = re.search(r"^id:\s*(\S+)\s*$", fh.read(4000).split("\n---")[0], re.M)
        if m:
            return m.group(1)
    except OSError:
        pass
    m = re.match(r"[A-Za-z]+-\d+", os.path.basename(path or ""))
    return m.group(0) if m else ""


def key_for(root: str, run: str = "", dossier: str = "") -> str:
    """The block's name: the run key (`<repo>.<ID>`, the runner's ASD_RUN_KEY), else the same built from the dossier."""
    if run:
        return run
    did = dossier_id(dossier) if dossier and (os.sep in dossier or dossier.endswith(".md")) else dossier
    return f"{os.path.basename(main_top(root))}.{did}" if did else ""


def _write(path: str, text: str) -> None:
    d = os.path.dirname(path)
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
        try:
            import dossier_edit
            dossier_edit._exclude(os.path.dirname(os.path.dirname(d)), RESUME_EXCLUDE)
        except Exception:   # not a repository, or no dossier_edit: the block is still written
            pass
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".resume-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def block_text(key: str, phase: str, summary: str, rules: str = "", answers: list[str] | None = None, by: str = "") -> str:
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = [f"# Resume — {key}", "", f"updated: {now}" + (f" ({by})" if by else ""), f"closed: {' '.join((phase or '').split())}",
            next_line(summary) or "NEXT: (none named: the dossier's status and ## Build log say where the run is)",
            "", "## State", "", clip((summary or "").strip(), SUMMARY_CLIP)]
    if rules and rules.strip():
        rows += ["", "## Learned rules", "", rules.strip()]
    rows += ["", "## Owner answers since", ""] + (answers or ["none"])
    return "\n".join(rows) + "\n"


def write_block(root: str, key: str, phase: str, summary: str, rules: str = "", by: str = "") -> str:
    """Overwrite the run's resume block with this checkpoint. Returns its path."""
    path = block_path(root, key)
    _write(path, block_text(key, phase, summary, rules, by=by))
    return path


def read_block(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return None
    m = re.search(r"^closed:\s*(.*)$", text, re.M)
    return {"text": text, "closed": m.group(1).strip() if m else ""}


def set_answers(path: str, answers: list[str]) -> str:
    """Replace the block's `## Owner answers since` with ANSWERS (the ones given after its checkpoint). Returns the text."""
    blk = read_block(path)
    if blk is None:
        return ""
    head = blk["text"].split("\n## Owner answers since", 1)[0].rstrip("\n")
    text = head + "\n\n## Owner answers since\n\n" + "\n".join(answers or ["none"]) + "\n"
    if text != blk["text"]:
        _write(path, text)
    return text


def ensure_block(root: str, key: str, cps: list[dict], answers: list[str] | None = None) -> tuple[str, str, bool]:
    """The block for the last checkpoint, with the owner's answers since: (path, text, written here). The checkpoint
    tool wrote it; a missing block, or one of an earlier checkpoint, is written from the runner's own record."""
    path = block_path(root, key)
    last = cps[-1]
    blk = read_block(path)
    made = blk is None or blk["closed"] != " ".join(str(last.get("name", "")).split())
    if made:
        write_block(root, key, str(last.get("name", "")), str(last.get("summary", "")), by="written by the runner")
    return path, set_answers(path, answers or []), made


# -- the pack ------------------------------------------------------------------------------------------

def worktree_copy(root: str, dossier: str) -> str:
    """The dossier's live copy: the one in a worktree named for it (a build writes there, never in the main checkout)."""
    if not dossier:
        return ""
    did = re.compile(r"(?<![A-Za-z0-9])" + re.escape(dossier) + r"(?![0-9])")
    top = main_top(root)
    for line in _git(top, "worktree", "list", "--porcelain").splitlines():
        if not line.startswith("worktree "):
            continue
        wt = line[len("worktree "):]
        if os.path.realpath(wt) == os.path.realpath(top) or not did.search(os.path.basename(wt)):
            continue
        c = sorted(glob.glob(os.path.join(wt, ".discovery", "dossiers", f"{dossier}*.md")))
        if c:
            return c[0]
    return ""


def find_paths(cps: list[dict], root: str, dossier: str) -> dict:
    """The run's files: the paths the checkpoints name, else root-relative. /plan: findings, register, frame."""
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
        live = worktree_copy(root, dossier)
        if live:
            out["dossier"] = live
    if "dossier" not in out and dossier:
        base = os.path.dirname(out["findings"]) if "findings" in out else ""
        roots = [root] + ([os.path.dirname(os.path.dirname(os.path.dirname(base)))] if base else [])
        for r in roots:
            c = sorted(glob.glob(os.path.join(r, ".discovery", "dossiers", f"{dossier}*.md")))
            if c:
                out["dossier"] = c[0]
                break
    if dossier:
        for r in dict.fromkeys([os.path.dirname(os.path.dirname(os.path.dirname(out["dossier"]))) if "dossier" in out else root, root]):
            for kind, name in (("fix state", f"{dossier}.fix.json"), ("deferred record", f"{dossier}.yaml")):
                p = os.path.join(r, ".discovery", "deferred", name)
                if kind not in out and os.path.exists(p):
                    out[kind] = p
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


def front_matter(path: str) -> list[str]:
    try:
        import dossier_edit
        fm, _ = dossier_edit.split_front_matter(dossier_edit.read_overlaid(path))
    except Exception:
        return []
    rows = [ln for ln in fm if ln.strip() and ln.strip() != "---"]
    return rows[:FRONT_LINES] + ([f"... ({len(rows) - FRONT_LINES} more line(s))"] if len(rows) > FRONT_LINES else [])


def doc_path(command: str, unit: int) -> str:
    return os.path.join(os.path.dirname(HERE), *SPECS[command].doc.format(n=unit).split("/"))


def reads_of(path: str) -> list[str] | None:
    """The dossier sections a phase doc says its phase reads: its `<!-- Reads: A, B -->` line (`none` for no section).
    None when the doc has no such line."""
    try:
        with open(path, encoding="utf-8") as fh:
            head = [next(fh, "") for _ in range(12)]
    except OSError:
        return None
    for ln in head:
        m = READS_RE.match(ln.strip())
        if m:
            names = [x.strip() for x in m.group(1).split(",") if x.strip()]
            return [] if [n.lower() for n in names] == ["none"] else names
    return None


def sections_for(command: str, unit: int, replan: bool = False) -> list[str]:
    """Core sections first, then the phase doc's Reads, in the dossier's own order, each once."""
    spec = SPECS[command]
    if command == "plan" and replan and unit in (1, 2, 3):
        return REPLAN_EARLY
    if command == "plan" and replan and unit == 4:
        return REPLAN_SECTIONS
    want = list(spec.core) + (reads_of(doc_path(command, unit)) or [] if "{n}" in spec.doc else [])
    return [s for s in DOSSIER_SECTIONS if s in want]


def build_pack(root: str, dossier: str, cps: list[dict], run: str = "", since: str = "", phase: int | None = None,
               qdir: str | None = None, lines: int = DEFAULT_LINES, command: str = "plan") -> str:
    spec = SPECS[command]
    u = next_unit(command, cps) if phase is None else phase
    word = spec.unit.lower()
    paths = find_paths(cps, root, dossier)
    doc = doc_path(command, u)
    more = "open a dossier section or finding only when the phase needs more than the pack holds (`dossier_edit.py section`, `doc_section`)."
    rows = [f"RESUME PACK for /{command} {word} {u}. This session is a fresh one: the earlier {word}s are done."]
    if command == "plan":
        rows.append(f"Read only this pack and the phase doc `{doc}` (whole, once). Do not read the whole dossier, the findings file "
                    "or another phase's doc; " + more)
    elif command == "work-on":
        rows.append(f"Read only this pack and the phase doc `{doc}` (whole, once). The dossier sections this phase works from are "
                    "below; do not read the whole dossier or another phase's doc. Any other section is yours to read by name when "
                    "a decision needs it (`dossier_edit.py section`, `doc_section`).")
    else:
        rows.append(f"Their state is in this pack, the run state `.discovery/deferred/<ID>.fix.json` and the stacked worktree it "
                    f"names; read only the command's section for the step you start (`Step {u}` of `{doc}`), never the triage or "
                    "the earlier steps' output again.")
    rows.append(f"Task root: {root}. Dossier or run: {dossier or run or 'unknown'}.")
    key = key_for(root, run, dossier)
    answers = owner_answers(run, dossier, since, qdir) if since else []
    rows.append("")
    if cps and key:
        path, text, _ = ensure_block(root, key, cps, answers)
        rows.append(f"Resume block ({path}), where the run stands. Start from its NEXT line:")
        rows.append(text.rstrip("\n"))
    elif cps:
        rows.append("Resume block (not on disk: no run key). Start from its NEXT line:")
        rows.append(block_text("run", cps[-1].get("name", ""), cps[-1].get("summary", ""), answers=answers).rstrip("\n"))
    earlier = cps[:-1]
    if earlier:
        rows.append("")
        rows.append("Earlier checkpoints, a line each (the build log is the record):")
        for i, cp in enumerate(earlier, 1):
            if command == "plan" and unit_of(spec, cp.get("name", "")) == 0:   # it names the mode and `${RUN_ROOT}`
                rows.append(f"{i}. {cp.get('name', '')}: {clip(cp.get('summary', ''), 3500)}")
            else:
                first = (cp.get("summary", "").strip().splitlines() or [""])[0]
                rows.append(f"{i}. {cp.get('name', '')}: {clip(first, 200)} {next_line(cp.get('summary', ''))}".rstrip())
    rows.append("")
    rows.append("Files on disk:")
    kinds = ("findings", "register", "frame", "dossier") if command == "plan" else ("dossier", "fix state", "deferred record")
    for k in kinds:
        if k in paths:
            try:
                size = os.path.getsize(paths[k])
            except OSError:
                size = 0
            rows.append(f"- {k}: {paths[k]} ({size} bytes)")
        elif command == "plan" or k == "dossier":
            rows.append(f"- {k}: not written yet" if command == "plan" else f"- {k}: not found")
    names = sections_for(command, u, command == "plan" and "dossier" in paths and u in (1, 2, 3, 4))
    if spec.front and "dossier" in paths:
        fm = front_matter(paths["dossier"])
        if fm:
            rows.append("")
            rows.append("Dossier front matter:")
            rows.extend(fm)
    if names and "dossier" in paths:
        rows.append("")
        rows.append(f"Dossier sections for {word} {u} ({paths['dossier']}); the log is its newest {LOG_LINES} lines:")
        for s in dossier_sections(paths["dossier"], names, lines):
            rows.append(s)
    elif names:
        rows.append("")
        rows.append(f"Dossier sections {word} {u} needs: {', '.join(names)} (no dossier file found: write or locate it first).")
    elif command != "fix-deferred":
        rows.append("")
        rows.append(f"{spec.unit} {u} needs no dossier section: it works from the files above"
                    + (" (the dossier is written in Phase 4)." if command == "plan" and u < 4 else "."))
    if command == "plan":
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
    check("next_unit reads the NEXT line", next_unit("plan", cps) == 3)
    check("plan: next_unit without NEXT is the one after", next_unit("plan", [{"name": "Phase 4 — plan: x", "summary": "done"}]) == 5)
    check("work-on: next_unit without a phase in NEXT stays in its own",
          next_unit("work-on", [{"name": "Phase 4 — wave 1", "summary": "ok\nNEXT: launch wave 2"}]) == 4)
    check("plan: a checkpoint that stays in its phase does not cut", not is_cut("plan", cps[1]))
    check("plan: a checkpoint pointing on cuts", is_cut("plan", cps[2]) and is_cut("plan", cps[0]))
    check("plan: no NEXT line cuts; the last phase's never",
          is_cut("plan", {"name": "Phase 4 — plan: x", "summary": "done"}) and not is_cut("plan", {"name": "Phase 8 — plan: final", "summary": "ready"}))
    check("work-on: a phase end cuts, a wave inside the phase and a bare NEXT do not, Phase 9 never",
          is_cut("work-on", {"name": "Phase 3 — Mechanical check", "summary": "ok\nNEXT: Phase 4 — fan out"})
          and not is_cut("work-on", {"name": "Phase 1 — Jira", "summary": "ok\nNEXT: Phase 2 — the base branch"})
          and not is_cut("work-on", {"name": "Phase 4 — wave 1", "summary": "ok\nNEXT: Phase 4 — wave 2"})
          and not is_cut("work-on", {"name": "Phase 4 — wave 1", "summary": "ok\nNEXT: launch wave 2"})
          and not is_cut("work-on", {"name": "Phase 9 — PR", "summary": "ok\nNEXT: report"}))
    check("work-on: a review round sent back to the tests cuts too (another phase)",
          is_cut("work-on", {"name": "Phase 7 — round 1", "summary": "2 CRs\nNEXT: Phase 6 — rerun after the fixes"}))
    check("fix-deferred: Step 3 on cuts when NEXT names another step; Step 1 and an inner checkpoint do not",
          is_cut("fix-deferred", {"name": "Phase 3 — Fix-deferred — Step 3 — The stacked branch", "summary": "NEXT: Step 4 — fix"})
          and not is_cut("fix-deferred", {"name": "Phase 3 — Fix-deferred — Step 1 — Triage", "summary": "NEXT: Step 2"})
          and not is_cut("fix-deferred", {"name": "Phase 4 — Fix-deferred — Step 4 — wave", "summary": "NEXT: Skill phase4-wave"})
          and not is_cut("fix-deferred", {"name": "Phase 3 — Fix-deferred — Step 7 — Report", "summary": "NEXT: Step 8"}))
    check("a command without a spec never cuts; the env switch turns a command off",
          not is_cut("stub", {"name": "Phase 1", "summary": "NEXT: Phase 2"}) and sessions_on("work-on", {})
          and not sessions_on("work-on", {"ASD_RUNNER_WORKON_SESSIONS": "0"}) and not sessions_on("stub", {}))
    docs_ok = True
    for cmd in ("plan", "work-on"):
        for n in range(0, SPECS[cmd].last + 1):
            r = reads_of(doc_path(cmd, n))
            docs_ok = docs_ok and r is not None and all(s in DOSSIER_SECTIONS for s in r)
    check("every /plan and /work-on phase doc has a Reads line naming the dossier's fixed headings", docs_ok)
    check("work-on packs carry the core sections first, in the dossier's order",
          sections_for("work-on", 6)[:2] == ["Problem", "Approach"] and "Contract" in sections_for("work-on", 6))

    with tempfile.TemporaryDirectory() as t:
        stg = os.path.join(t, ".agent-staging", "plan-W-009")
        os.makedirs(stg)
        os.makedirs(os.path.join(t, ".discovery", "dossiers"))
        for n in ("findings", "register", "frame"):
            open(os.path.join(stg, n + ".md"), "w").write(n + "\n")
        body = ["---", "id: W-009", "status: planned", "branch: fix/x", "---", "", "## Problem", "MARK-P1", "", "## Approach", "MARK-A1", "",
                "## Decisions", "MARK-D1", "", "## Contract", "MARK-C1", "MARK-C2", "", "## Work packages", "MARK-W1", "",
                "## Acceptance criteria", "MARK-AC1", "", "## Build log"] + [f"- log {i}" for i in range(100)]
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
        check("phase 7 pack holds Problem and Decisions, not the Contract", "MARK-P1" in p7 and "MARK-D1" in p7 and "MARK-C2" not in p7)
        check("the pack keeps the log's tail only", "log 99" in p7 and "log 10" not in p7 and "earlier line" in p7)
        check("the pack lists the findings path", os.path.join(stg, "findings.md") in p7)
        check("an answer after the checkpoint is in the pack, an older and a foreign one are not",
              "All as recommended" in p7 and "Go" not in p7.split("Owner answers")[1] and "other run" not in p7)
        key = os.path.basename(t) + ".W-009"
        bp = block_path(t, key)
        blk = read_block(bp)
        check("the pack's block is on disk: the last checkpoint, its NEXT line and the owner's answer",
              blk is not None and blk["closed"] == "Phase 6 — plan: pre-check" and "NEXT: Phase 7 — review" in blk["text"]
              and "All as recommended" in blk["text"] and "written by the runner" in blk["text"] and blk["text"] in p7 + "\n")
        check("earlier checkpoints are a line each; the Phase 0 summary stays whole",
              "2. Phase 2 — plan: findings: settled 4 NEXT: Phase 2 — more findings" in p7 and "RUN_ROOT=/r" in p7)
        p6 = build_pack(t, "W-009", cps7, phase=6, qdir=qd)
        check("phase 6 pack holds Contract and Acceptance only", "MARK-C1" in p6 and "MARK-AC1" in p6 and "MARK-P1" not in p6.split("Dossier sections")[1])
        p3 = build_pack(t, "W-009", cps[:1], phase=3, qdir=qd)
        check("phase 3 of a re-plan reads the log's tail only", "log 99" in p3 and "MARK-C1" not in p3 and "MARK-AC1" not in p3)
        with tempfile.TemporaryDirectory() as e:
            check("phase 3 of a new plan has no dossier section", "needs no dossier section" in build_pack(e, "W-1", cps[:1], phase=3, qdir=qd))
        p4 = build_pack(t, "W-009", cps7, phase=4, qdir=qd)
        check("phase 4 with a dossier file there is a re-plan: the sections are in", "MARK-C1" in p4 and "MARK-AC1" in p4)
        check("the pack is small: under 12 KB for a 100-line log", len(p7) < 12000)

        # the checkpoint tool's block wins over the runner's record; a later checkpoint replaces it
        wcps = [{"name": "Phase 1 — Jira", "summary": "ticket X-1\nNEXT: Phase 2 — the base branch"},
                {"name": "Phase 3 — Mechanical check", "summary": "worktree /w, branch fix/x\nNEXT: Phase 4 — fan out, wave 1"}]
        write_block(t, key, wcps[1]["name"], wcps[1]["summary"], rules="Learned rules for Phase 4:\n- LRN-0007 never x")
        w4 = build_pack(t, "W-009", wcps, run=key, qdir=qd, command="work-on")
        check("work-on pack: the phase the NEXT line names, its doc, the tool's block with its learned rules",
              "RESUME PACK for /work-on phase 4" in w4 and os.path.join("work-on", "phase-4.md") in w4
              and "closed: Phase 3 — Mechanical check" in w4 and "LRN-0007" in w4 and "written by the runner" not in w4)
        check("work-on pack: front matter, the core sections and the phase's own, not Decisions",
              "branch: fix/x" in w4 and "MARK-P1" in w4 and "MARK-A1" in w4 and "MARK-C1" in w4 and "MARK-W1" in w4 and "MARK-D1" not in w4)
        check("work-on pack: earlier checkpoints are a line each, any other section is allowed by name",
              "1. Phase 1 — Jira: ticket X-1 NEXT: Phase 2 — the base branch" in w4 and "yours to read by name" in w4)
        _, _, made = ensure_block(t, key, wcps + [{"name": "Phase 4 — wave 1", "summary": "P1 back\nNEXT: launch wave 2"}])
        w4b = build_pack(t, "W-009", wcps + [{"name": "Phase 4 — wave 1", "summary": "P1 back\nNEXT: launch wave 2"}], run=key, qdir=qd, command="work-on")
        check("a block of an earlier checkpoint is rewritten from the record; a split inside Phase 4 resumes Phase 4",
              made and "closed: Phase 4 — wave 1" in w4b and "RESUME PACK for /work-on phase 4" in w4b and "LRN-0007" not in w4b)
        os.makedirs(os.path.join(t, ".discovery", "deferred"))
        open(os.path.join(t, ".discovery", "deferred", "W-009.fix.json"), "w").write("{}")
        fcps = [{"name": "Phase 3 — Fix-deferred — Step 3 — The stacked branch", "summary": "worktree /w\nNEXT: Step 4 — fix the direct items"}]
        f4 = build_pack(t, "W-009", fcps, run=key, qdir=qd, command="fix-deferred")
        check("fix-deferred pack: the step, the command's section, the fix state's path, no dossier section",
              "RESUME PACK for /fix-deferred step 4" in f4 and "`Step 4` of" in f4 and "W-009.fix.json" in f4
              and "worktree /w" in f4 and "Dossier sections" not in f4)
        check("a run key never leaves the resume directory; an empty one is refused",
              os.path.dirname(block_path(t, "../a/b,c")) == os.path.dirname(bp) and not _raises_ok(lambda: block_path(t, "..")))
    print("resume_pack: " + ("all checks passed" if not bad else f"{len(bad)} FAILED"))
    return 1 if bad else 0


def _raises_ok(fn) -> bool:
    try:
        fn()
    except ValueError:
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--write-block", action="store_true", help="overwrite the run's resume block from the JSON on stdin")
    ap.add_argument("--root", default=".")
    ap.add_argument("--dossier", default="")
    ap.add_argument("--run", default="")
    ap.add_argument("--command", default="plan", choices=sorted(SPECS))
    ap.add_argument("--checkpoints", default="")
    ap.add_argument("--phase", type=int)
    ap.add_argument("--since", default="")
    ap.add_argument("--questions-dir", default=None)
    ap.add_argument("--lines", type=int, default=DEFAULT_LINES)
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    root = os.path.abspath(a.root)
    if a.write_block:
        try:
            inp = json.load(sys.stdin)
            key = key_for(root, a.run, a.dossier)
            if not key:
                print("resume block: not written (no run key and no dossier)")
                return 0
            print("resume block: " + write_block(root, key, str(inp.get("phase", "")), str(inp.get("summary", "")), str(inp.get("rules", ""))))
            return 0
        except (OSError, ValueError) as e:
            print(f"resume_pack: {e}", file=sys.stderr)
            return 1
    cps: list[dict] = []
    if a.checkpoints:
        try:
            with open(a.checkpoints, encoding="utf-8") as fh:
                cps = [c for c in json.load(fh) if isinstance(c, dict)]
        except (OSError, ValueError) as e:
            print(f"resume_pack: {e}", file=sys.stderr)
            return 1
    since = a.since
    if not since and a.checkpoints:
        since = datetime.datetime.fromtimestamp(os.path.getmtime(a.checkpoints), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(build_pack(root, a.dossier, cps, a.run, since, a.phase, a.questions_dir, a.lines, a.command))
    return 0


if __name__ == "__main__":
    sys.exit(main())
