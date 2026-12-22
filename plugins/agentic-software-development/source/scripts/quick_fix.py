#!/usr/bin/env python3
"""The record of a /quick-fix run: one JSON line per fix, for the dashboard's timeline.

    quick_fix.py record --root R --branch B --pr URL --cause "<one line>" [--ticket KEY] [--base BR] [--files N] [--summary TEXT] [--commit SHA]
    quick_fix.py list   --root R [--limit N]
    quick_fix.py gui-check --root R --changed a,b [--browser]
    quick_fix.py pr-gate   --root R --changed a,b [--browser] --proofs DIR [--bug-viewport NAME] [--proof-lens-ok]
    quick_fix.py owner-pr  --root R --file PATH --line N
    quick_fix.py in-flight --root WT --base BRANCH [--fix REF]

`owner-pr` finds the open pull request that owns the root cause: one whose own change (its diff against its base,
`git diff -U0 origin/<base>...origin/<head>`) adds or changes line N of PATH as the PR's head has it. A fix of a bug that
an unmerged PR brought in goes onto that PR's branch as one commit instead of a pull request of its own. Prints
`OWNER-PR: #<n> <head> -> <base> (<title>)` with `live run: <key>` when a live run of a dossier the title names holds
that branch (then the fix may not be pushed there), and a JSON line. Exit 0 one owner, 4 none, 3 several, 2 error.

`in-flight` runs before a fix opens a pull request of its own: it replays the fix's change (REF, default the worktree
as it stands, uncommitted changes included) on every other open PR that changes the same files, each PR first merged
with origin/BRANCH in memory so that BRANCH's own later changes never count, and reads the planned, ready, building
and review dossiers that name those files. `IN-FLIGHT: none` and `IN-FLIGHT: independent — ...` (exit 0): the fix is
its own silo. `IN-FLIGHT: entangled — ...` (exit 5): a PR collides with the fix (one line per stack, its lowest
conflicting PR; `judged without a sync` when that PR conflicts with BRANCH itself) or a dossier plans on the files,
and the owner decides whether the fix goes into that work or stays its own silo. Exit 2 error. It writes only loose
git objects (a sync merge, a worktree snapshot): no ref, no index and no stash change.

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


OPEN_DOSSIER = ("planned", "ready", "building", "review")
STATUS = re.compile(r"^status:\s*([A-Za-z_-]+)", re.M)


def stack_root(pr: dict, prs: list) -> dict:
    """The bottom PR of the stack PR sits in: follow each base to the open PR whose head it is, until a base no open PR
    has as its head (the integration branch). A PR on the integration branch is its own root. `depth` on the
    returned copy counts the hops from PR down to it."""
    by_head = {str(p.get("headRefName") or ""): p for p in prs}
    seen, cur = set(), pr
    while str(cur.get("baseRefName") or "") in by_head and cur.get("number") not in seen:
        seen.add(cur.get("number"))
        cur = by_head[str(cur.get("baseRefName"))]
    return dict(cur, depth=len(seen))


def planned_dossiers(root: str, files: list) -> list:
    """The dossiers not yet merged (status planned, ready, building or review) whose text names one of FILES: work
    that is planned or building on the same code but has no pull request to compare against yet."""
    d = os.path.join(root, ".discovery", "dossiers")
    out = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for name in names:
        if not name.endswith(".md"):
            continue
        try:
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        m = STATUS.search(text)
        if not m or m.group(1) not in OPEN_DOSSIER:
            continue
        named = [f for f in files if f in text]
        if named:
            ident = (TITLE_ID.match(name) or re.match(r"([^.]+)", name)).group(1)
            out.append({"id": ident, "file": name, "status": m.group(1), "files": named,
                        "live": live_runs(root, ident)})
    return out


def synced_head(root: str, base: str, head: str, mb: str) -> tuple[str, bool]:
    """The PR head as it reads once origin/BASE is merged into it, so that BASE's own later changes to a file are
    never taken for the PR's: the head itself when it already holds MB (the fix's merge base), else a merge commit
    of the two written as a loose object (no ref moves). When that merge conflicts the head cannot be judged until it
    is synced: the head itself comes back with `stale` true."""
    ref = f"origin/{head}"
    if _git(root, "merge-base", "--is-ancestor", mb, ref).returncode == 0:
        return ref, False
    mt = _git(root, "merge-tree", "--write-tree", ref, f"origin/{base}")
    if mt.returncode != 0:
        return ref, True
    tree = mt.stdout.split("\n")[0].strip()
    env = dict(os.environ, GIT_AUTHOR_NAME="quick-fix", GIT_AUTHOR_EMAIL="quick-fix@localhost",
               GIT_COMMITTER_NAME="quick-fix", GIT_COMMITTER_EMAIL="quick-fix@localhost")
    c = subprocess.run(["git", "-C", root, "commit-tree", tree, "-p", ref, "-p", f"origin/{base}", "-m", "in-flight sync"],
                       capture_output=True, text=True, timeout=120, env=env)
    return (c.stdout.strip(), False) if c.returncode == 0 and c.stdout.strip() else (ref, True)


def worktree_snapshot(root: str) -> str:
    """HEAD when ROOT has no uncommitted change, else a loose commit of the working tree on HEAD (new files included),
    written through a temporary index: no ref, no stash and the real index stay as they were."""
    if not _git(root, "status", "--porcelain", "--untracked-files=normal").stdout.strip():
        return "HEAD"
    with tempfile.TemporaryDirectory() as t:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(t, "index"), GIT_AUTHOR_NAME="quick-fix",
                   GIT_AUTHOR_EMAIL="quick-fix@localhost", GIT_COMMITTER_NAME="quick-fix",
                   GIT_COMMITTER_EMAIL="quick-fix@localhost")
        run = lambda *a: subprocess.run(["git", "-C", root, *a], capture_output=True, text=True, timeout=120, env=env)
        for step in (("read-tree", "HEAD"), ("add", "-A")):
            if run(*step).returncode != 0:
                raise RuntimeError(f"snapshot of the worktree failed at git {step[0]}")
        tree = run("write-tree").stdout.strip()
        c = run("commit-tree", tree, "-p", "HEAD", "-m", "in-flight snapshot")
        if c.returncode != 0 or not c.stdout.strip():
            raise RuntimeError("snapshot of the worktree failed at git commit-tree")
        return c.stdout.strip()


def in_flight(root: str, base: str, fix: str = "HEAD", prs: list | None = None) -> dict:
    """Where the fix stands against the work in flight on the same code. FIX's change since its merge base with
    origin/BASE is compared with every other open PR's own change and with the planned dossiers:
    - touching: open PRs that change a file the fix changes; each says whether the fix still applies on its head
      (`clean`) or collides with it (`conflict`, with the files), judged on the head with BASE merged in, or on the
      bare head with `stale` true when that merge itself conflicts, and names the bottom PR of its stack (`root`);
    - planned: dossiers not yet merged whose text names a file the fix changes.
    `verdict` is `none` (no PR or dossier touches the files), `independent` (every touching PR takes the fix cleanly
    and no dossier names the files) or `entangled` (a touching PR conflicts, or a dossier plans on the files)."""
    prs = open_prs(root) if prs is None else prs
    _git(root, "fetch", "-q", "origin")
    own = _git(root, "rev-parse", "--abbrev-ref", fix).stdout.strip().removeprefix("origin/")
    if fix == "HEAD":
        fix = worktree_snapshot(root)
    mb = _git(root, "merge-base", f"origin/{base}", fix)
    if mb.returncode != 0:
        raise RuntimeError((mb.stderr or "no merge base with origin/" + base).strip()[:300])
    mb = mb.stdout.strip()
    names = _git(root, "diff", "--name-only", mb, fix)
    files = [f for f in (names.stdout or "").splitlines() if f.strip()]
    touching = []
    for pr in prs:
        head, pbase = str(pr.get("headRefName") or ""), str(pr.get("baseRefName") or "")
        if not head or not pbase or head == own:
            continue
        d = _git(root, "diff", "--name-only", f"origin/{pbase}...origin/{head}", "--", *files) if files else None
        shared = [f for f in ((d.stdout if d and d.returncode == 0 else "") or "").splitlines() if f.strip()]
        if not shared:
            continue
        target, stale = synced_head(root, base, head, mb)
        # The fix's own change replayed on the (synced) head: the merge base is the fix's, so the head's other
        # differences from the integration branch never count as a conflict, only a collision on the fix's lines.
        mt = _git(root, "merge-tree", "--write-tree", "--name-only", "--merge-base", mb, target, fix)
        conflicts = []
        if mt.returncode == 1:
            conflicts = [f for f in mt.stdout.split("\n\n")[0].splitlines()[1:] if f.strip() in files]
            conflicts = conflicts or shared
        elif mt.returncode != 0:
            raise RuntimeError((mt.stderr or "merge-tree failed").strip()[:300])
        r = stack_root(pr, prs)
        touching.append({"number": pr.get("number"), "url": pr.get("url", ""), "title": pr.get("title", ""),
                         "head": head, "base": pbase, "files": shared, "state": "conflict" if conflicts else "clean",
                         "conflicts": conflicts, "stale": stale,
                         "root": {"number": r.get("number"), "head": r.get("headRefName", ""), "depth": r["depth"]},
                         "live": live_runs(root, str(pr.get("title") or ""))})
    planned = planned_dossiers(root, files)
    verdict = ("entangled" if any(t["state"] == "conflict" for t in touching) or planned
               else "independent" if touching else "none")
    return {"verdict": verdict, "files": files, "touching": touching, "planned": planned}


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
        # in-flight: main moves on after the PRs forked (a file they never saw), then fixes start from the new main.
        g(work, "checkout", "-q", "main")
        open(os.path.join(work, "other.py"), "w").write("drift\n")
        g(work, "add", "other.py"); g(work, "commit", "-qm", "main moves on"); g(work, "push", "-q", "origin", "main")
        g(work, "checkout", "-q", "feat/w-7"); g(work, "checkout", "-q", "-b", "feat/w-10")
        open(os.path.join(work, "notes.md"), "w").write("stacked\n")
        g(work, "add", "notes.md"); g(work, "commit", "-qm", "w-10"); g(work, "push", "-q", "origin", "feat/w-10")
        stacked = prs + [{"number": 10, "url": "u10", "title": "W-10: on top", "headRefName": "feat/w-10", "baseRefName": "feat/w-7"}]

        def fix_branch(name, edit):
            g(work, "checkout", "-q", "main"); g(work, "checkout", "-q", "-b", name)
            for fname, body in edit.items():
                open(os.path.join(work, fname), "w").write(body)
            g(work, "add", "-A"); g(work, "commit", "-qm", name)
            return name

        lines = lambda swap: "".join(swap.get(i, f"line {i}\n") for i in range(1, 11))
        clash = in_flight(work, "main", fix_branch("fix/clash", {"app.py": lines({4: "fixed 4\n"})}), stacked)
        w7 = next((t for t in clash["touching"] if t["number"] == 7), {})
        check("a fix on the lines an open PR rewrote is entangled with it, and main's later drift is no conflict",
              clash["verdict"] == "entangled" and w7.get("state") == "conflict" and w7.get("conflicts") == ["app.py"]
              and next(t for t in clash["touching"] if t["number"] == 8)["state"] == "clean")
        check("a PR stacked on another names the bottom of its stack",
              {t["number"]: t["root"]["number"] for t in clash["touching"]} == {7: 7, 8: 8}
              and stack_root(stacked[-1], stacked)["number"] == 7)
        apart = in_flight(work, "main", fix_branch("fix/apart", {"app.py": lines({2: "fixed 2\n"})}), stacked)
        check("a fix the touching PRs all take cleanly is independent",
              apart["verdict"] == "independent" and sorted(t["number"] for t in apart["touching"]) == [7, 8]
              and all(t["state"] == "clean" for t in apart["touching"]))
        alone = in_flight(work, "main", fix_branch("fix/alone", {"lib.py": "new\n"}), stacked)
        check("a fix in files no open PR changes is none", alone["verdict"] == "none" and alone["touching"] == [])
        check("the stacked PR's own change counts, not its parent's",
              not any(t["number"] == 10 for t in clash["touching"]))
        g(work, "checkout", "-q", "main"); g(work, "checkout", "-q", "-b", "fix/dirty")
        open(os.path.join(work, "app.py"), "w").write(lines({4: "fixed 4\n"}))
        open(os.path.join(work, "app_test.py"), "w").write("new test\n")
        index_before = g(work, "diff", "--cached", "--name-only").stdout
        dirty = in_flight(work, "main", "HEAD", stacked)
        check("an uncommitted fix, new files included, is read from the worktree and nothing is staged",
              dirty["verdict"] == "entangled" and sorted(dirty["files"]) == ["app.py", "app_test.py"]
              and g(work, "diff", "--cached", "--name-only").stdout == index_before
              and g(work, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "fix/dirty"
              and g(work, "status", "--porcelain").stdout.strip() != "")
        g(work, "checkout", "-q", "--", "app.py"); os.remove(os.path.join(work, "app_test.py"))
        dd = os.path.join(work, ".discovery", "dossiers")
        os.makedirs(dd)
        open(os.path.join(dd, "W-11-rework.md"), "w").write("---\nid: W-11\nstatus: ready\n---\nRewrites lib.py.\n")
        open(os.path.join(dd, "W-12-old.md"), "w").write("---\nid: W-12\nstatus: done\n---\nTouched lib.py.\n")
        planned = in_flight(work, "main", "fix/alone", stacked)
        check("a dossier planned on the fix's files makes it entangled; a done one does not",
              planned["verdict"] == "entangled" and [p["id"] for p in planned["planned"]] == ["W-11"])
        # main changes line 7 after the PRs forked; W-13 (forked before) changed line 7 its own way.
        first = g(work, "rev-list", "--max-parents=0", "origin/main").stdout.strip()
        g(work, "checkout", "-q", "-b", "feat/w-13", first)
        open(os.path.join(work, "app.py"), "w").write(lines({7: "pr 7\n"}))
        g(work, "commit", "-qam", "w-13"); g(work, "push", "-q", "origin", "feat/w-13")
        g(work, "checkout", "-q", "main")
        open(os.path.join(work, "app.py"), "w").write(lines({7: "drift 7\n"}))
        g(work, "commit", "-qam", "main changes line 7"); g(work, "push", "-q", "origin", "main")
        behind = [p for p in stacked if p["number"] == 8] + [
            {"number": 13, "url": "u13", "title": "W-13: line 7", "headRefName": "feat/w-13", "baseRefName": "main"}]
        drift = in_flight(work, "main", fix_branch("fix/drift", {"app.py": lines({7: "fixed 7\n"})}), behind)
        by = {t["number"]: t for t in drift["touching"]}
        check("main's own later change to the fix's line is no conflict with a PR that never touched it",
              by[8]["state"] == "clean" and by[8]["stale"] is False)
        check("a PR that conflicts with main itself is judged unsynced, as stale",
              by[13]["state"] == "conflict" and by[13]["stale"] is True and drift["verdict"] == "entangled")
    print(f"{len(fails)} failed" if fails else "all passed")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="the /quick-fix record")
    ap.add_argument("action", nargs="?", choices=("record", "list", "gui-check", "pr-gate", "owner-pr", "in-flight"))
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
    ap.add_argument("--fix", default="HEAD", help="in-flight: the fix's commit or branch (default HEAD of --root)")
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
    if a.action == "in-flight":
        if not a.base:
            print("in-flight needs --base BRANCH (the branch the fix's pull request goes into)", file=sys.stderr)
            return 2
        try:
            found = in_flight(a.root, a.base, a.fix)
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"IN-FLIGHT: error — {e}")
            return 2
        tag = lambda t: f"#{t['number']} {t['head']}" + (f" (stack #{t['root']['number']})" if t["root"]["number"] != t["number"] else "")
        clash = [t for t in found["touching"] if t["state"] == "conflict"]
        if found["verdict"] == "none":
            print("IN-FLIGHT: none")
        elif found["verdict"] == "independent":
            print("IN-FLIGHT: independent — " + ", ".join(tag(t) for t in found["touching"]) + " change the same files; the fix applies cleanly on each")
        else:
            stacks: dict = {}
            for t in clash:   # one line per stack: its lowest conflicting PR, where a fix in the tree would go
                stacks.setdefault(t["root"]["number"], []).append(t)
            parts = []
            for rows in stacks.values():
                t = min(rows, key=lambda x: x["root"]["depth"])
                parts.append(tag(t) + " conflicts in " + ", ".join(t["conflicts"])
                             + (f" (judged without a sync: it conflicts with {a.base} itself)" if t["stale"] else "")
                             + (f", and {len(rows) - 1} more PR(s) above it in that stack" if len(rows) > 1 else ""))
            parts += [f"{p['id']} ({p['status']}) plans on " + ", ".join(p["files"]) for p in found["planned"]]
            print("IN-FLIGHT: entangled — " + "; ".join(parts))
        print(json.dumps(found))
        return 5 if found["verdict"] == "entangled" else 0
    ap.print_usage(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
