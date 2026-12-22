#!/usr/bin/env python3
"""The record of a /quick-fix run: one JSON line per fix, for the dashboard's timeline.

    quick_fix.py record --root R --branch B --pr URL --cause "<one line>" [--ticket KEY] [--base BR] [--files N] [--summary TEXT] [--commit SHA]
    quick_fix.py list   --root R [--limit N]
    quick_fix.py gui-check --root R --changed a,b [--browser]
    quick_fix.py pr-gate   --root R --changed a,b [--browser] --proofs DIR [--bug-viewport NAME] [--proof-lens-ok]
    quick_fix.py owner-pr  --root R --file PATH --line N

`owner-pr` finds the open pull request that owns the root cause: one whose own change (its diff against its base,
`git diff -U0 origin/<base>...origin/<head>`) adds or changes line N of PATH as the PR's head has it. A fix of a bug that
an unmerged PR brought in goes onto that PR's branch as one commit instead of a pull request of its own. Prints
`OWNER-PR: #<n> <head> -> <base> (<title>)` with `live run: <key>` when a live run of a dossier the title names holds
that branch (then the fix may not be pushed there), and a JSON line. Exit 0 one owner, 4 none, 3 several, 2 error.

A UI fix (a changed file matches `proofs.gui.paths`, or `--browser`: the bug was seen in a browser) may not open its
pull request without Playwright proofs: `pr-gate` exits 1 (`PR-GATE: blocked`) unless DIR (`.discovery/proofs/<ID>`)
holds a before bundle that captured the bug, an after bundle that `proof_run.py verify` passed, both at the bug's
viewport and at the desktop one, and `--proof-lens-ok` says the reviewer's `proof` lens passed. `record` refuses a
UI fix whose proofs were not attached (`--proofs-attached`).
    quick_fix.py --selftest

`record` appends to `$ASD_AGENTIC_DIR` (else `~/.agentic`), `quick-fix/<repo>.jsonl`: {at, branch, pr, base, ticket,
cause, files, summary, commit}. `--commit` is the fix's commit when it went onto the branch of the pull request that owns
the cause (`owner-pr`); BRANCH and PR are then that pull request's. No dossier exists for a quick fix; this line and the pull request are its whole trace.
The dashboard reads it through `GET /api/quick-fix/<repo>` (shared/questions/quickfix.ts).
Python 3 standard library only.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def agentic_dir() -> str:
    return os.environ.get("ASD_AGENTIC_DIR") or os.path.join(os.path.expanduser("~"), ".agentic")


def repo_name(root: str) -> str:
    """The repository's name, the same for its main checkout and every worktree of it."""
    try:
        common = subprocess.run(["git", "-C", root, "rev-parse", "--git-common-dir"], capture_output=True, text=True, timeout=20).stdout.strip()
        if common:
            common = os.path.normpath(os.path.join(root, common))
            return os.path.basename(os.path.dirname(common))
    except (OSError, subprocess.SubprocessError):
        pass
    return os.path.basename(os.path.abspath(root))


def record_path(root: str) -> str:
    return os.path.join(agentic_dir(), "quick-fix", repo_name(root) + ".jsonl")


def split(text: str) -> list:
    return [x.strip() for x in (text or "").split(",") if x.strip()]


def is_gui(root: str, changed: list, browser: bool = False) -> dict:
    """{gui, paths, enabled}: a changed file matching `proofs.gui.paths`, or a bug seen in a browser, makes a UI fix."""
    import proof_run
    import repo_profile
    prof = repo_profile.load(root)
    hits = sorted({c for c in changed if proof_run.glob_hit(c, prof["proofs"]["gui"]["paths"])})
    return {"gui": bool(hits or browser), "paths": hits, "browser": bool(browser), "enabled": bool(prof["features"]["proofs"]),
            "viewports": [v["name"] for v in prof["proofs"]["gui"]["viewports"]]}


def _bundle(path: str):
    try:
        with open(os.path.join(path, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return None, None
    try:
        with open(os.path.join(path, "verify.json"), encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError):
        v = None
    return m, v


def pr_gate(info: dict, proofs: str, bug_viewport: str = "", lens_ok: bool = False, widths: dict | None = None) -> list:
    """The reasons a UI fix may not open its pull request; empty when it may."""
    if not info["gui"]:
        return []
    why = []
    if not info["enabled"]:
        why.append("a UI fix needs the proof phase: set features.proofs and proofs.stack.* in the repository profile, or run /plan")
    before, _ = _bundle(os.path.join(proofs, "before"))
    after, verdict = _bundle(os.path.join(proofs, "after"))
    seen = lambda m: [f for f in (m or {}).get("files", []) if f.get("kind") in ("image", "video", "error-image")]
    names = info["viewports"]
    desktop = "desktop" if "desktop" in names else (max(widths, key=widths.get) if widths else (names[0] if names else "desktop"))
    need = {bug_viewport or desktop, desktop}
    if before is None or not seen(before):
        why.append("no before capture of the bug on the base branch (proof_run.py capture --phase before)")
    if after is None or not seen(after):
        why.append("no after capture (proof_run.py capture --phase after)")
    elif not verdict or not verdict.get("ok"):
        why.append("the after bundle is not verified (proof_run.py verify must say PROOF-VERIFY: ok)")
    for label, m in (("before", before), ("after", after)):
        if m is not None and seen(m):
            have = {f.get("viewport") for f in seen(m)}
            if need - have:
                why.append(f"{label} bundle lacks the viewport(s) {', '.join(sorted(need - have))}")
    if not lens_ok:
        why.append("the reviewer's proof lens has not passed (pass --proof-lens-ok once it did)")
    return why


def record(root: str, branch: str, pr: str, cause: str, ticket: str = "", base: str = "", files: int = 0, summary: str = "",
           gui: bool = False, proofs_attached: bool = False, commit: str = "") -> dict:
    if gui and not proofs_attached:
        raise ValueError("a UI fix is recorded only with its proofs attached to the PR (--proofs-attached)")
    body = {"gui": bool(gui), "proofs": bool(proofs_attached), "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "branch": branch, "pr": pr, "base": base,
            "ticket": ticket, "cause": cause, "files": int(files), "summary": summary, "commit": commit}
    path = record_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(body) + "\n")
    return body


def read_all(root: str, limit: int = 20) -> list:
    out = []
    try:
        with open(record_path(root), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out[-limit:][::-1]


HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)
TITLE_ID = re.compile(r"\b([A-Z][A-Z0-9]*-\d+)\b")
LIVE = ("running", "testing", "waiting", "queued", "paused", "parked")


def covers(diff_text: str, line: int) -> bool:
    """Whether a `git diff -U0` adds or changes LINE of the new file (a hunk `+start,count` with count 0 only deletes)."""
    for m in HUNK.finditer(diff_text or ""):
        start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
        if count and start <= line < start + count:
            return True
    return False


def _git(root: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=120)


def open_prs(root: str) -> list:
    """The repository's open pull requests (number, url, title, head, base), through the git host's one door."""
    import git_host
    p = subprocess.run(git_host.command(root) + ["pr", "list", "--state", "open", "--limit", "200", "--json",
                                                 "number,url,title,headRefName,baseRefName"],
                       cwd=root, capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or "pr list failed").strip()[:300])
    return json.loads(p.stdout or "[]")


def live_runs(root: str, title: str) -> list:
    """The live runs of the dossiers a pull request's title names (`<repo>.<ID>.runner.json` in a live state)."""
    d = os.environ.get("ASD_RUNS_DIR") or os.path.join(os.path.expanduser("~"), ".agentic", "runs")
    out = []
    for ident in dict.fromkeys(TITLE_ID.findall(title or "")):
        key = f"{repo_name(root)}.{ident}"
        try:
            with open(os.path.join(d, key + ".runner.json"), encoding="utf-8") as f:
                state = (json.load(f) or {}).get("state")
        except (OSError, ValueError):
            continue
        if state in LIVE:
            out.append(key)
    return out


def owner_pr(root: str, path: str, line: int, prs: list | None = None) -> dict:
    """{owner, several, touching}: the open PR whose own change covers PATH:LINE (as its head has the file), every such
    PR when more than one does, and the other open PRs that change PATH elsewhere (context for the brief)."""
    prs = open_prs(root) if prs is None else prs
    _git(root, "fetch", "-q", "origin")
    hits, touching = [], []
    for pr in prs:
        head, base = str(pr.get("headRefName") or ""), str(pr.get("baseRefName") or "")
        if not head or not base:
            continue
        d = _git(root, "diff", "-U0", f"origin/{base}...origin/{head}", "--", path)
        if d.returncode != 0 or not d.stdout.strip():
            continue
        row = {"number": pr.get("number"), "url": pr.get("url", ""), "title": pr.get("title", ""), "head": head, "base": base}
        if covers(d.stdout, line):
            hits.append(dict(row, live=live_runs(root, row["title"])))
        else:
            touching.append(row["number"])
    return {"owner": hits[0] if len(hits) == 1 else None, "several": hits if len(hits) > 1 else [], "touching": touching}


def selftest() -> int:
    fails = []

    def check(name, ok):
        print(("PASS " if ok else "FAIL ") + "quick_fix: " + name)
        if not ok:
            fails.append(name)

    with tempfile.TemporaryDirectory() as t:
        os.environ["ASD_AGENTIC_DIR"] = os.path.join(t, "agentic")
        repo = os.path.join(t, "demo")
        os.makedirs(repo)
        check("no record reads as empty", read_all(repo) == [])
        record(repo, "fix/hydration", "https://x/pr/1", "server and client disagree on width", ticket="ENG-1", base="main", files=2)
        record(repo, "fix/other", "https://x/pr/2", "off by one")
        rows = read_all(repo)
        check("newest first, two rows", [r["branch"] for r in rows] == ["fix/other", "fix/hydration"])
        check("fields kept", rows[1]["ticket"] == "ENG-1" and rows[1]["files"] == 2 and rows[1]["base"] == "main" and rows[1]["commit"] == "")
        check("file is <dir>/quick-fix/demo.jsonl", record_path(repo) == os.path.join(t, "agentic", "quick-fix", "demo.jsonl"))
        with open(record_path(repo), "a") as f:
            f.write("{broken\n")
        check("a broken line is skipped", len(read_all(repo)) == 2)
        check("limit", len(read_all(repo, 1)) == 1)
        check("a fix on the owning PR keeps its commit", record(repo, "feat/w-7", "https://x/pr/7", "c", commit="abc1234")["commit"] == "abc1234")
        try:
            record(repo, "fix/ui", "u", "c", gui=True)
            refused = False
        except ValueError:
            refused = True
        check("a UI fix without attached proofs is not recorded", refused)
        check("a UI fix with them is", record(repo, "fix/ui", "u", "c", gui=True, proofs_attached=True)["proofs"] is True)
        info = {"gui": True, "enabled": True, "viewports": ["desktop", "mobile"]}
        check("a non-UI fix needs no proofs", pr_gate({"gui": False, "enabled": False, "viewports": []}, t) == [])
        check("a UI fix with no bundles is blocked", len(pr_gate(info, t, "mobile", True)) >= 2)
        pd = os.path.join(t, "proofs")
        shot = lambda vp: {"kind": "image", "file": vp + ".png", "viewport": vp}
        for ph, vps in (("before", ["mobile", "desktop"]), ("after", ["mobile", "desktop"])):
            os.makedirs(os.path.join(pd, ph))
            json.dump({"phase": ph, "files": [shot(v) for v in vps]}, open(os.path.join(pd, ph, "manifest.json"), "w"))
        check("an unverified after bundle and no proof lens block", len(pr_gate(info, pd, "mobile", False)) == 2)
        json.dump({"ok": True}, open(os.path.join(pd, "after", "verify.json"), "w"))
        check("complete proofs pass", pr_gate(info, pd, "mobile", True) == [])
        json.dump({"phase": "after", "files": [shot("desktop")]}, open(os.path.join(pd, "after", "manifest.json"), "w"))
        check("the bug's viewport missing from the after bundle blocks", any("mobile" in w for w in pr_gate(info, pd, "mobile", True)))
        diff = "@@ -10,0 +11,2 @@\n+a\n+b\n@@ -20 +22 @@\n-x\n+y\n@@ -30,3 +33,0 @@\n-c\n"
        check("a hunk covers the lines it adds or changes, a deletion covers none",
              covers(diff, 11) and covers(diff, 12) and covers(diff, 22) and not covers(diff, 13) and not covers(diff, 33) and not covers("", 1))
        g = lambda cwd, *a: subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *a], capture_output=True, text=True, check=True)
        bare, work = os.path.join(t, "origin.git"), os.path.join(t, "work")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
        subprocess.run(["git", "clone", "-q", bare, work], check=True, capture_output=True)
        open(os.path.join(work, "app.py"), "w").write("".join(f"line {i}\n" for i in range(1, 11)))
        g(work, "checkout", "-q", "-b", "main")
        g(work, "add", "app.py"); g(work, "commit", "-qm", "base"); g(work, "push", "-q", "origin", "main")
        g(work, "checkout", "-q", "-b", "feat/w-7")
        open(os.path.join(work, "app.py"), "w").write("".join(f"line {i}\n" if i != 4 else "broken 4\n" for i in range(1, 11)))
        g(work, "commit", "-qam", "w-7"); g(work, "push", "-q", "origin", "feat/w-7")
        g(work, "checkout", "-q", "main"); g(work, "checkout", "-q", "-b", "feat/w-8")
        open(os.path.join(work, "app.py"), "w").write("".join(f"line {i}\n" if i != 9 else "other 9\n" for i in range(1, 11)))
        g(work, "commit", "-qam", "w-8"); g(work, "push", "-q", "origin", "feat/w-8")
        prs = [{"number": 7, "url": "u7", "title": "W-7: the change", "headRefName": "feat/w-7", "baseRefName": "main"},
               {"number": 8, "url": "u8", "title": "W-8: another", "headRefName": "feat/w-8", "baseRefName": "main"}]
        os.environ["ASD_RUNS_DIR"] = os.path.join(t, "runs")
        os.makedirs(os.environ["ASD_RUNS_DIR"])
        found = owner_pr(work, "app.py", 4, prs)
        check("the PR whose own change holds the cause line owns it; one that changes the file elsewhere only touches it",
              (found["owner"] or {}).get("number") == 7 and found["owner"]["live"] == [] and found["touching"] == [8] and not found["several"])
        check("a cause line no open PR changed has no owner", owner_pr(work, "app.py", 2, prs)["owner"] is None)
        with open(os.path.join(os.environ["ASD_RUNS_DIR"], f"{repo_name(work)}.W-7.runner.json"), "w") as f:
            json.dump({"state": "waiting"}, f)
        check("a live run of the dossier the title names is reported", owner_pr(work, "app.py", 4, prs)["owner"]["live"] == [f"{repo_name(work)}.W-7"])
        twice = prs + [{"number": 9, "url": "u9", "title": "fix", "headRefName": "feat/w-7", "baseRefName": "main"}]
        check("two PRs that both change the line are several, no owner", owner_pr(work, "app.py", 4, twice)["owner"] is None
              and [h["number"] for h in owner_pr(work, "app.py", 4, twice)["several"]] == [7, 9])
    print(f"{len(fails)} failed" if fails else "all passed")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="the /quick-fix record")
    ap.add_argument("action", nargs="?", choices=("record", "list", "gui-check", "pr-gate", "owner-pr"))
    ap.add_argument("--file", default="")
    ap.add_argument("--line", type=int, default=0)
    ap.add_argument("--changed", default="")
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--proofs", default="")
    ap.add_argument("--bug-viewport", default="")
    ap.add_argument("--proof-lens-ok", action="store_true")
    ap.add_argument("--proofs-attached", action="store_true")
    ap.add_argument("--root", default=".")
    ap.add_argument("--branch", default="")
    ap.add_argument("--pr", default="")
    ap.add_argument("--cause", default="")
    ap.add_argument("--ticket", default="")
    ap.add_argument("--base", default="")
    ap.add_argument("--files", type=int, default=0)
    ap.add_argument("--summary", default="")
    ap.add_argument("--commit", default="")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.action == "record":
        if not (a.branch and a.pr and a.cause):
            print("record needs --branch, --pr and --cause", file=sys.stderr)
            return 2
        gui = is_gui(a.root, split(a.changed), a.browser)["gui"]
        try:
            print(json.dumps(record(a.root, a.branch, a.pr, a.cause, a.ticket, a.base, a.files, a.summary, gui, a.proofs_attached, a.commit)))
        except ValueError as e:
            print(f"RECORD-REFUSED: {e}", file=sys.stderr)
            return 1
        return 0
    if a.action == "gui-check":
        print(json.dumps(is_gui(a.root, split(a.changed), a.browser)))
        return 0
    if a.action == "pr-gate":
        info = is_gui(a.root, split(a.changed), a.browser)
        why = pr_gate(info, a.proofs, a.bug_viewport, a.proof_lens_ok)
        if why:
            print("PR-GATE: blocked — " + "; ".join(why))
            return 1
        print("PR-GATE: ok (" + ("UI fix, proofs complete" if info["gui"] else "no UI change") + ")")
        return 0
    if a.action == "list":
        print(json.dumps(read_all(a.root, a.limit), indent=1))
        return 0
    if a.action == "owner-pr":
        if not (a.file and a.line > 0):
            print("owner-pr needs --file PATH and --line N (the root cause)", file=sys.stderr)
            return 2
        try:
            found = owner_pr(a.root, a.file, a.line)
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"OWNER-PR: error — {e}")
            return 2
        o = found["owner"]
        if o:
            print(f"OWNER-PR: #{o['number']} {o['head']} -> {o['base']} ({o['title']})" + (f"; live run: {', '.join(o['live'])}" if o["live"] else ""))
        elif found["several"]:
            print("OWNER-PR: several — " + ", ".join(f"#{h['number']} {h['head']}" for h in found["several"]))
        else:
            print("OWNER-PR: none")
        print(json.dumps(found))
        return 0 if o else (3 if found["several"] else 4)
    ap.print_usage(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
