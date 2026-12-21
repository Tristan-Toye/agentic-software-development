#!/usr/bin/env python3
"""Cheap triage of an owner-ruled follow-up BEFORE its /plan run is started.

A follow-up /plan run costs a large-model orchestrator re-reading about 100k tokens per session, and many of them end
as a no-go: a dossier written since already covers the item, or the item went stale. This script decides that
without a run. `auto_work.followup_step` calls `triage()` once per follow-up, before `run_dossier.py --seed`.

Verdicts (`Verdict.kind`):
  covered  an existing dossier covers the item (`Verdict.id`): log `FOLLOW-UP-COVERED: <key> → <ID>`, start no /plan
  stale    the item no longer applies (its parent was abandoned): log `FOLLOW-UP-STALE: <key> — <reason>`, start no /plan
  wait     the parent is still being (re-)planned: start nothing this tick, decide again later (nothing is logged)
  plan     start the /plan run as today; one item stays one dossier, items are never merged

Two stages. 1) Deterministic, no model: an exact link (a dossier whose build log carries `FOLLOW-UP-SOURCE: <parent> <key>`,
or a parent log line `FOLLOW-UP-PLANNED/COVERED: <key> → <ID>`), then a conservative overlap of the item's distinctive
identifiers with every other dossier's title and problem section, then the parent's state. 2) Only when undecided, ONE
small-model (haiku) call on the account routing, given the dossier index (id, status, title) and the item: no repo reading.
Its answer must name an id that exists in the index, otherwise the verdict is `plan`. Any failure is `plan` too: triage
only ever saves a run, it never blocks a real item.

    followup_triage.py --root R --parent W-9 --key 'W-9 F-1' --seed-file F [--no-model]     one item, prints the verdict
    followup_triage.py --survey [--runs DIR]                  read-only: the deterministic stage over existing seed files
    followup_triage.py --selftest
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

DEAD = ("abandoned", "cancelled", "canceled", "superseded", "rejected", "obsolete")   # a dossier status that covers nothing
STOP = set("""that this with from into when then than will would should must have has had been being are was were not but and for the
its their there these those which what where while also only each every both such more most some any all can could may might about
after before over under between within without through during against until upon via per not one two three four five add make
let keep give use used using uses new today now still same other another item items follow followup dossier owner ruled ruling
plan planned run runs work build built log logs line lines task tasks need needs needed""".split())
DOSSIER_CAP = 150          # dossiers in the model's index
IDX_TITLE = 110
PROBLEM_CAP = 2500         # characters of a dossier's Problem section read for the overlap
MIN_STRONG = 3             # shared identifier-like tokens for a covered verdict
MIN_CONTAIN = 0.5          # share of the item's distinctive tokens a dossier must hold
MIN_CONTAIN_ONLY = 0.7     # ...when too few identifiers are shared to count
MIN_SHARED_ONLY = 8


@dataclass
class Verdict:
    kind: str           # covered | stale | wait | plan
    id: str = ""        # covered: the covering dossier
    reason: str = ""
    by: str = ""        # link | overlap | parent | model | default


def norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")


def front(text: str) -> dict:
    out: dict = {}
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    for ln in (m.group(1).splitlines() if m else []):
        k, sep, v = ln.partition(":")
        if sep and re.fullmatch(r"[A-Za-z_]+", k.strip()) and not ln.startswith(" "):
            out[k.strip()] = v.strip().strip("'\"")
    return out


def section(text: str, heading: str, cap: int) -> str:
    m = re.search(r"^## " + re.escape(heading) + r"\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return (m.group(1) if m else "")[:cap]


def dossier_files(root: str) -> list[str]:
    return sorted(glob.glob(os.path.join(root, ".discovery", "dossiers", "*.md")))


def load_index(root: str) -> list[dict]:
    """Every dossier of the checkout: id, status, title, problem text, and its follow-up links."""
    out = []
    for p in dossier_files(root):
        try:
            text = open(p, encoding="utf-8").read()
        except OSError:
            continue
        fm = front(text)
        if not fm.get("id"):
            continue
        log = section(text, "Build log", 10 ** 7)
        out.append({
            "id": fm["id"], "status": fm.get("status", ""), "title": fm.get("title", ""), "path": p,
            "worktree": fm.get("worktree", ""), "problem": section(text, "Problem", PROBLEM_CAP),
            "sources": [(a, norm_key(b)) for a, b in re.findall(r"FOLLOW-UP-SOURCE:\s*(\S+)\s+(.+?)\s*$", log, re.M)],
            "closed": {norm_key(k): i for k, i in re.findall(r"FOLLOW-UP-(?:PLANNED|COVERED):\s*(.+?)\s*→\s*(W-\d+)", log)},
        })
    return out


def tokens(text: str) -> tuple[set, set]:
    """(distinctive words, identifier-like tokens): snake_case, paths, dotted names, CamelCase, W-ids, backticked terms."""
    strong = set()
    for m in re.finditer(r"[A-Za-z_][\w./:-]*", text):
        t = m.group(0).strip(".:/-")
        if len(t) < 4:
            continue
        if re.search(r"[_/]|::|\.\w{1,4}$|[a-z][A-Z]|^[A-Z][a-z]+[A-Z]", t):
            strong.add(t.lower())
    words = {w for w in re.findall(r"[a-z][a-z0-9]{3,}", text.lower()) if w not in STOP}
    return words | strong, strong


def overlap(seed: str, d: dict) -> tuple[float, int, int]:
    """(share of the seed's tokens the dossier holds, shared identifier-like tokens, shared tokens)."""
    sw, ss = tokens(seed)
    dw, ds = tokens(d["title"] + "\n" + d["problem"])
    if not sw:
        return 0.0, 0, 0
    shared = sw & dw
    return len(shared) / len(sw), len(ss & ds), len(shared)


def deterministic(index: list[dict], parent: str, key: str, seed: str, parent_state: str = "", planning: bool = False) -> Verdict | None:
    """A verdict from the dossiers alone, or None when undecided."""
    nk = norm_key(key)
    for d in index:
        if (parent, nk) in d["sources"] and d["id"] != parent:
            return Verdict("covered", d["id"], f"{d['id']}'s build log names this item as its source", "link")
        if d["id"] == parent and nk in d["closed"]:
            return Verdict("covered", d["closed"][nk], f"{parent}'s build log already closes this item", "link")
    pstat = parent_state or next((d["status"] for d in index if d["id"] == parent), "")
    if planning or pstat.lower() == "planned":
        return Verdict("wait", reason=f"{parent} is still being planned; its follow-ups wait for the new plan", by="parent")
    pd = next((d for d in index if d["id"] == parent), None)
    if pd and pd["status"].lower() in DEAD:
        return Verdict("stale", reason=f"the parent {parent} is {pd['status']}", by="parent")
    best = None
    for d in index:
        if d["id"] == parent or d["status"].lower() in DEAD:
            continue
        share, strong, n = overlap(seed, d)
        if (strong >= MIN_STRONG and share >= MIN_CONTAIN) or (n >= MIN_SHARED_ONLY and share >= MIN_CONTAIN_ONLY):
            if best is None or share > best[0]:
                best = (share, d["id"], strong, n)
    if best:
        return Verdict("covered", best[1], f"{best[1]} holds {best[0]:.0%} of the item's terms ({best[2]} shared identifiers)", "overlap")
    return None


def index_text(index: list[dict], parent: str) -> str:
    rows = [f"{d['id']} [{d['status']}] {d['title'][:IDX_TITLE]}" for d in index if d["id"] != parent and d["status"].lower() not in DEAD]
    return "\n".join(rows[-DOSSIER_CAP:])


def run_claude(prompt: str, model: str, repo: str = "") -> str:
    """One `claude -p` call on the account routing (the account the runner would pick); the answer text. Raises OSError or
    subprocess.TimeoutExpired when the call cannot be made: each caller has its own safe default."""
    env = dict(os.environ, ASD_RUN_UPDATES="0")
    env.pop("ASD_RUN_KEY", None)
    try:
        import run_dossier   # the existing account routing: the same account the runner would pick
        try:
            # Only an account this repo may use (accounts.json `repos`); with no repo named, only an unreserved one.
            acc, _wait = run_dossier.pick_account(repo=repo)
        except run_dossier.NoAccount as e:
            raise OSError(str(e)) from e
        if acc and os.path.abspath(acc["dir"]) != os.path.abspath(os.path.expanduser("~/.claude")):
            env["CLAUDE_CONFIG_DIR"] = acc["dir"]
    except OSError:
        raise
    except Exception:   # noqa: BLE001 - routing is best effort, the default account is used
        pass
    cmd = shlex.split(os.environ.get("ASD_CLAUDE_BIN") or "claude") + ["-p", "--model", model, prompt]
    p = subprocess.run(cmd, cwd=os.path.expanduser("~"), env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    return p.stdout or ""


def ask_model(index: list[dict], parent: str, key: str, seed: str, repo: str = "") -> Verdict:
    """One haiku call on the account routing. Any failure or unreadable answer is `plan`."""
    if os.environ.get("ASD_FOLLOWUP_TRIAGE_MODEL") == "0":
        return Verdict("plan", reason="model triage off", by="default")
    prompt = ("You triage one follow-up item before an expensive planning run. Below: the dossier index of the repository, "
              "then the item. Answer with exactly one line: `covered-by W-<n>` when one dossier clearly already covers the whole "
              "item, `stale` when the item can no longer apply, otherwise `plan`. When unsure answer `plan`.\n\n"
              f"DOSSIERS\n{index_text(index, parent)}\n\nITEM {key} (parent {parent})\n{seed[:1200]}\n")
    try:
        ans = run_claude(prompt, "haiku", repo).strip().lower()
    except (OSError, subprocess.TimeoutExpired):
        return Verdict("plan", reason="model unavailable", by="default")
    m = re.search(r"covered-by\s+(w-\d+)", ans)
    if m:
        for d in index:
            if d["id"].lower() == m.group(1) and d["id"] != parent and d["status"].lower() not in DEAD:
                return Verdict("covered", d["id"], "the triage model named it from the dossier index", "model")
        return Verdict("plan", reason="the model named an unknown dossier", by="default")
    if re.match(r"\W*stale\b", ans):
        return Verdict("stale", reason="the triage model judged the item no longer applies", by="model")
    return Verdict("plan", reason="", by="model" if ans else "default")


GROUP_MAX = 8   # items in one grouped plan run, whatever the model says: a longer group is cut into runs of this size


def group_prompt(items: list[dict]) -> str:
    def text(f: dict) -> str:   # a deferred item's seed is only the command `/plan <src> D-n`: its title says what it is
        return str((f.get('summary') if f.get('kind') == 'deferred' else f.get('seed')) or f.get('summary') or '')[:600]
    rows = "\n".join(f"{i}. {f.get('key')} ({'deferred item, ' if f.get('kind') == 'deferred' else ''}parent {f.get('parent')}): {text(f)}" for i, f in enumerate(items, 1))
    return ("Several follow-up items of one repository each ask for a new planned change (a dossier). Planning each in its own run "
            "is expensive, so GROUP them: items that touch the same area, or that one planner can describe in one coherent dossier, "
            "go together; items from different parents may be grouped. Group whenever it makes sense, which is almost always. "
            "Keep an item alone (or split a group) only when it is really too big to combine with others, or is incompatible with "
            "them (a different area, a different kind of change, contradicting goals). Every item is in exactly one group.\n\n"
            f"ITEMS\n{rows}\n\n"
            'Answer with only one JSON object: {"groups": [{"items": [1, 2], "reason": "one line why these go together"}, '
            '{"items": [3], "reason": "one line why this stays alone"}]}\n')


def parse_groups(ans: str, n: int) -> list[tuple[list[int], str]] | None:
    """The model's answer as [(item numbers 1..n, reason)] covering every item once; items it left out or repeated become
    their own group, a group longer than GROUP_MAX is cut. None when the answer holds no usable JSON."""
    m = re.search(r"\{.*\}", ans or "", re.S)
    if not m:
        return None
    try:
        raw = json.loads(m.group(0)).get("groups")
    except (ValueError, AttributeError):
        return None
    if not isinstance(raw, list):
        return None
    seen: set[int] = set()
    out: list[tuple[list[int], str]] = []
    for g in raw:
        nums = [x for x in (g.get("items") if isinstance(g, dict) else None) or [] if isinstance(x, int) and 1 <= x <= n and x not in seen]
        seen.update(nums)
        if nums:
            out.append((nums, str(g.get("reason") or "")[:200]))
    if not out:
        return None
    out += [([i], "left out by the model: planned alone") for i in range(1, n + 1) if i not in seen]
    cut: list[tuple[list[int], str]] = []
    for nums, why in out:
        for i in range(0, len(nums), GROUP_MAX):
            cut.append((nums[i:i + GROUP_MAX], why))
    return sorted(cut, key=lambda g: min(g[0]))


def group_items(items: list[dict], repo: str = "") -> list[tuple[list[dict], str]] | None:
    """Group the follow-up items that triage sent to `plan` (2 or more, one repository, the same step), one model call.
    Returns [(items of one group, reason)] in input order, or None when the call or its answer failed: the caller then plans
    one run per item.

    Model: sonnet, not haiku. Triage asks haiku a cheap closed question (covered / stale / plan) per item; grouping is one call
    per tick that compares several seeds for overlap and size, and a wrong merge costs a whole oversized or incoherent dossier,
    far more than the call, so the stronger model is worth it here."""
    if len(items) < 2:
        return None
    try:
        parsed = parse_groups(run_claude(group_prompt(items), "sonnet", repo), len(items))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if parsed is None:
        return None
    return [([items[i - 1] for i in nums], why) for nums, why in parsed]


def triage(root: str, parent: str, key: str, seed: str, parent_state: str = "", planning: bool = False, model: bool = True) -> Verdict:
    try:
        index = load_index(root)
    except Exception:   # noqa: BLE001 - triage never blocks an item
        return Verdict("plan", reason="dossiers unreadable", by="default")
    v = deterministic(index, parent, key, seed, parent_state, planning)
    if v is not None:
        return v
    if not (model and index):
        return Verdict("plan", by="default")
    try:
        import run_dossier
        repo = run_dossier.main_repo_name(root)
    except Exception:   # noqa: BLE001 - without a name only an unreserved account is used
        repo = ""
    return ask_model(index, parent, key, seed, repo)


def log_line(key: str, v: Verdict) -> str:
    if v.kind == "covered":
        return f"FOLLOW-UP-COVERED: {key} → {v.id}"
    return f"FOLLOW-UP-STALE: {key} — {v.reason}"


def log_to_parent(root: str, parent: str, line: str) -> str:
    """Append the line to the parent's build log in the parent's own worktree (never the main checkout: its dossier belongs
    to the run that owns the worktree). "" when logged, else why not."""
    for d in load_index(root):
        if d["id"] != parent:
            continue
        wt = os.path.join(os.path.dirname(root.rstrip("/")), d["worktree"]) if d["worktree"] else ""
        f = os.path.join(wt, ".discovery", "dossiers", os.path.basename(d["path"])) if wt else ""
        if not (f and os.path.isfile(f)):
            return f"{parent} has no worktree: the decision is kept in the follow-up record"
        p = subprocess.run([sys.executable, os.path.join(HERE, "dossier_edit.py"), "log", f, line], capture_output=True, text=True)
        return "" if p.returncode == 0 else (p.stderr or p.stdout).strip()[:200]
    return f"{parent} not found"


def survey(runs: str, root_of: dict[str, str]) -> list[dict]:
    """Read-only: the deterministic stage over every stored seed-fu brief. {repo: root} says where each repo's dossiers are."""
    rows = []
    for p in sorted(glob.glob(os.path.join(runs, "*.seed-fu-*.seed.md"))):
        repo, _, rest = os.path.basename(p)[:-len(".seed.md")].partition(".")
        text = open(p, encoding="utf-8").read()
        m = re.search(r"Source:\s*\S+\s+(W-\d+)", text) or re.search(r"\b(W-\d+)\b", re.sub(r"^seed-fu-", "", rest.upper()))
        parent = (re.match(r"seed-fu-(w-\d+)", rest) or [None, ""])[1].upper() or (m.group(1) if m else "")
        root = root_of.get(repo, "")
        v = deterministic(load_index(root), parent, rest, text) if root else None
        rows.append({"key": rest, "repo": repo, "parent": parent, "verdict": v.kind if v else "undecided", "id": v.id if v else "", "by": v.by if v else ""})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--parent", default="")
    ap.add_argument("--key", default="")
    ap.add_argument("--seed-file", default="")
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--survey", action="store_true")
    ap.add_argument("--runs", default=os.path.expanduser("~/.agentic/runs"))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.survey:
        try:   # the repositories the dashboard serves: never an assumed directory
            roots = json.load(open(os.path.expanduser("~/.agentic/active-repos.json"))).get("repos") or {}
        except (OSError, ValueError):
            roots = {}
        for r in survey(a.runs, roots):
            print(json.dumps(r))
        return 0
    v = triage(a.root, a.parent, a.key, open(a.seed_file, encoding="utf-8").read(), model=not a.no_model)
    print(json.dumps(v.__dict__))
    return 0


def selftest() -> int:
    bad = []

    def check(name: str, ok: bool, detail="") -> None:
        print(("ok   " if ok else "FAIL ") + name)
        if not ok:
            bad.append(name)
            print("     ", detail)

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "repo")
        dd = os.path.join(root, ".discovery", "dossiers")
        os.makedirs(dd)

        def dossier(id_, title, status="ready", problem="", log="", extra=""):
            open(os.path.join(dd, f"{id_}-x.md"), "w").write(
                f"---\nid: {id_}\ntitle: {title}\nstatus: {status}\n{extra}---\n\n## Problem\n{problem}\n\n## Build log\n- start\n{log}")

        dossier("W-1", "Parent work", problem="the parent")
        dossier("W-2", "Scripted watchdog SDK for node checks", problem="watchdog_service reads node_fields and instance_logs via crates/harness/src/watchdog.rs and SdkReader")
        dossier("W-3", "Unrelated billing page", problem="invoice table pagination in billing/page.ts")
        dossier("W-4", "Dead idea", status="abandoned", problem="watchdog_service node_fields instance_logs crates/harness/src/watchdog.rs SdkReader")
        dossier("W-5", "Planned from item", log="- FOLLOW-UP-SOURCE: W-1 W-1 F-9\n")
        dossier("W-6", "Gone parent", status="abandoned")
        dossier("W-7", "Replanned parent", status="planned")
        seed = "A scripted watchdog service: watchdog_service reads node_fields and instance_logs from crates/harness/src/watchdog.rs through SdkReader."
        v = deterministic(load_index(root), "W-1", "W-1 F-1", seed)
        check("overlap: a dossier holding the item's identifiers covers it", v and v.kind == "covered" and v.id == "W-2" and v.by == "overlap", v)
        check("overlap: an abandoned dossier never covers", v and v.id != "W-4")
        v = deterministic(load_index(root), "W-1", "W-1 F-2", "Paginate the invoice list in a different layout, billing admin export flow.")
        check("overlap: a weak match stays undecided", v is None, v)
        v = deterministic(load_index(root), "W-1", "W-1 F-9", "anything at all")
        check("link: FOLLOW-UP-SOURCE names the covering dossier", v and v.kind == "covered" and v.id == "W-5" and v.by == "link", v)
        v = deterministic(load_index(root), "W-6", "W-6 F-1", "anything else here")
        check("parent abandoned: stale", v and v.kind == "stale", v)
        v = deterministic(load_index(root), "W-7", "W-7 F-1", seed)
        check("parent being re-planned: wait, even over an overlap", v and v.kind == "wait", v)
        v = deterministic(load_index(root), "W-1", "W-1 F-3", "anything else here", planning=True)
        check("parent planning run live: wait", v and v.kind == "wait", v)
        check("log lines use the FOLLOW-UP-COVERED convention", log_line("W-1 F-1", Verdict("covered", "W-2")) == "FOLLOW-UP-COVERED: W-1 F-1 → W-2")
        # model stage with a fake claude
        fake = os.path.join(tmp, "claude.py")
        ans = os.path.join(tmp, "ans")
        open(fake, "w").write(f"import sys\nprint(open({ans!r}).read())\n")
        os.environ["ASD_CLAUDE_BIN"] = f"{sys.executable} {fake}"
        os.environ.pop("ASD_FOLLOWUP_TRIAGE_MODEL", None)
        und = "Paginate the invoice list in a different layout, billing admin export flow."
        for text, want in (("covered-by W-3", ("covered", "W-3")), ("covered-by W-99", ("plan", "")), ("stale", ("stale", "")), ("plan", ("plan", "")), ("garbage", ("plan", ""))):
            open(ans, "w").write(text)
            v = triage(root, "W-1", "W-1 F-2", und)
            check(f"model answer {text!r}", (v.kind, v.id) == want, v)
        open(ans, "w").write("covered-by W-1")
        check("model cannot name the parent", triage(root, "W-1", "W-1 F-2", und).kind == "plan")
        check("model off: undecided is plan", triage(root, "W-1", "W-1 F-2", und, model=False).kind == "plan")
        os.environ["ASD_CLAUDE_BIN"] = os.path.join(tmp, "missing-binary")
        check("model missing: plan", triage(root, "W-1", "W-1 F-2", und).kind == "plan")
        check("empty repo: plan, no model call", triage(os.path.join(tmp, "none"), "W-1", "k", "x").kind == "plan")
        os.environ.pop("ASD_CLAUDE_BIN")
        # parent log append goes to the worktree only
        wt = os.path.join(tmp, "repo-wt")
        os.makedirs(os.path.join(wt, ".discovery", "dossiers"))
        dossier("W-8", "Has worktree", extra="worktree: repo-wt\n")
        import shutil
        shutil.copy(os.path.join(dd, "W-8-x.md"), os.path.join(wt, ".discovery", "dossiers", "W-8-x.md"))
        before = open(os.path.join(dd, "W-8-x.md")).read()
        err = log_to_parent(root, "W-8", "FOLLOW-UP-COVERED: W-8 F-1 → W-2")
        check("log: written in the parent's worktree, main checkout untouched",
              err == "" and "FOLLOW-UP-COVERED: W-8 F-1 → W-2" in open(os.path.join(wt, ".discovery", "dossiers", "W-8-x.md")).read()
              and open(os.path.join(dd, "W-8-x.md")).read() == before, err)
        check("log: no worktree, nothing written", "no worktree" in log_to_parent(root, "W-1", "x"))
    # grouping: the model's answer is validated, never trusted
    its = [{"key": f"W-1 F-{i}", "parent": "W-1", "seed": f"s{i}"} for i in range(1, 5)]
    g = parse_groups('x {"groups": [{"items": [1, 3], "reason": "same area"}, {"items": [3, 2, 9], "reason": "dup and bad number"}]} y', 4)
    check("group: duplicates and bad numbers are dropped, missing items become their own group, order is input order",
          g == [([1, 3], "same area"), ([2], "dup and bad number"), ([4], "left out by the model: planned alone")], g)
    check("group: an answer with no JSON, no groups or a wrong shape is None",
          parse_groups("sorry", 3) is None and parse_groups('{"groups": []}', 3) is None and parse_groups('{"groups": 5}', 3) is None)
    check("group: a group longer than GROUP_MAX is cut", [len(x[0]) for x in parse_groups(json.dumps({"groups": [{"items": list(range(1, GROUP_MAX + 3)), "reason": "r"}]}), GROUP_MAX + 2)] == [GROUP_MAX, 2])
    real = run_claude
    try:
        globals()["run_claude"] = lambda prompt, model, repo="": '{"groups": [{"items": [1, 2, 3, 4], "reason": "all one area"}]}' if model == "sonnet" else ""
        gi = group_items(its)
        check("group: one sonnet call, the items come back grouped with the reason", gi is not None and len(gi) == 1 and len(gi[0][0]) == 4 and gi[0][1] == "all one area", gi)
        globals()["run_claude"] = lambda prompt, model, repo="": (_ for _ in ()).throw(OSError("no claude"))
        check("group: a failed call is None (one run per item)", group_items(its) is None)
        check("group: fewer than two items is never asked", group_items(its[:1]) is None)
        gp = group_prompt([{"key": "W-1 D-3", "kind": "deferred", "parent": "W-1", "summary": "dup parser", "seed": "/plan W-1 D-3"}, {"key": "W-1 F-1", "kind": "marker", "parent": "W-1", "summary": "s", "seed": "real seed"}])
        check("group: a deferred item is listed by its title (its seed is only a command), a marker by its seed", "dup parser" in gp and "/plan W-1 D-3" not in gp and "real seed" in gp and "deferred item" in gp)
        # the model call runs only on an account the repo may use (accounts.json `repos`)
        globals()["run_claude"] = real
        with tempfile.TemporaryDirectory() as at:
            fake_cli = os.path.join(at, "cli.py")
            open(fake_cli, "w").write("import os\nprint(os.environ.get('CLAUDE_CONFIG_DIR', 'default'))\n")
            keep = {k: os.environ.get(k) for k in ("ASD_ACCOUNTS", "ASD_ACCOUNT_STATE", "ASD_CLAUDE_BIN", "ASD_USAGE_DIR")}
            try:
                os.environ.update(ASD_ACCOUNTS=os.path.join(at, "accounts.json"), ASD_ACCOUNT_STATE=os.path.join(at, "state.json"),
                                  ASD_CLAUDE_BIN=f"{sys.executable} {fake_cli}", ASD_USAGE_DIR=os.path.join(at, "usage"))
                da, db = os.path.join(at, "ca"), os.path.join(at, "cb")
                json.dump({"accounts": [{"name": "a", "dir": da, "repos": ["alpha"]}, {"name": "b", "dir": db}]}, open(os.environ["ASD_ACCOUNTS"], "w"))
                check("accounts: the call of a repo with a reserved account runs on it; another repo's, and one with no repo named, on the open account",
                      run_claude("p", "haiku", "alpha").strip() == da and run_claude("p", "haiku", "other").strip() == db and run_claude("p", "haiku").strip() == db)
                json.dump({"accounts": [{"name": "a", "dir": da, "repos": ["alpha"]}]}, open(os.environ["ASD_ACCOUNTS"], "w"))
                try:
                    got = run_claude("p", "haiku", "other")
                except OSError as e:
                    got = "refused: " + str(e)
                check("accounts: with every account reserved for other repos the call is not made (the caller's default applies)",
                      got.startswith("refused: ") and "may be used by repo other" in got, got)
            finally:
                for k, v in keep.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    finally:
        globals()["run_claude"] = real
    print("selftest: " + ("FAILED " + str(len(bad)) if bad else "ok"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
