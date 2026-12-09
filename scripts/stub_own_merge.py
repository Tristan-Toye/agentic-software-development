#!/usr/bin/env python3
"""Merge one of a /stub run's own pull requests into that run's stub, and nothing else.

# Usage
    stub_own_merge.py <pr> [--root R]
    stub_own_merge.py --selftest

# Why it exists

Every runner session is refused `gh pr merge` (run_dossier.py RULING_DENY): agents never merge a pull request. A /stub
run is the one exception its command file names. The owner's go-ahead for the integration covers merging the run's
own fix, map-refresh and development-sync pull requests into the stub under integration (primary-agents/stub.md, Steps
1, 4 and 8). Until this script, that yes could not be carried out: the refusal outranks any allow rule, so each merge
became an owner question that an answer could never unlock. The runner allows this script, and only this script, in a
/stub session (`ASD_STUB_BRANCH` is the stub it integrates). Everything else stays refused.

# What it checks, all of it, before it merges

1. `ASD_STUB_BRANCH` is set and reads `stub/<slug>`. Without it this is not a /stub session: refused.
2. The pull request's base is exactly that stub.
3. Its head branch is one of the run's own: `fix/<ID>-stub<slug>-<round>` (Step 8),
   `chore/map-refresh-<slug>` or `chore/map-refresh-<slug>-integrate` (Step 4, map_refresh_pr.py),
   `chore/preflight-<slug>-<n>` (Step 3a, a stub_preflight.py repair), or
   `chore/stub-<slug>-sync-dev` (Step 1), each optionally with a `-<n>` retry suffix, or
   `sync/<stub-with-dashes>-<date>[-n]` (stub_sync_pr.py's side branch, also the `--repair` ancestry commit).
4. It is open, not a draft, not `CONFLICTING`, has no `CHANGES_REQUESTED` review, and its checks on the head are all
   in SUCCESS, SKIPPED or NEUTRAL (at least one check).
5. The merge is `gh pr merge <pr> --merge --match-head-commit <head>`, so a push after the check is never merged.

# The run's own pull requests in a repository that does not allow merge commits

The one exception to "never pushes to the stub". Every pull request of the run lands this way there (sync, fix rounds,
map refresh): a fix round keeps its reviewed commits instead of a squash, and the sync pull request
(`chore/stub-<slug>-sync-dev`, the base branch merged into the stub) must keep its merge commit: a squash would flatten the base branch's history into the stub and the
stub's own pull request would list every already-merged commit. So for these heads, when the profile's
`delivery.merge_method` is not `merge`, or when GitHub refuses the merge commit ("merge commits are not allowed"), the
script lands it by fast-forwarding the stub to the pull request's head: after the checks above it fetches, requires
`git merge-base --is-ancestor origin/<stub> <head>`, and runs a plain `git push origin <head>:refs/heads/<stub>`. No
force, no lease: a push that is not a fast-forward is rejected by git, and a head that does not descend from the stub's
tip is refused before any push. GitHub then marks the pull request merged by itself; the script waits for that
(`ASD_OWN_MERGE_WAIT` seconds, default 40). A rejected push (a protected stub) is `REFUSED` and the only case that
goes to the owner. It never pushes a branch that is not `stub/<date>` or the profile's batch branch, and never main or
the base branch: the stub is the only ref it ever writes.

A pull request that is already merged into the stub reads `already merged` (exit 0).

# Output and exit

One line: `MERGED #<pr> <head> into <stub>`, `ALREADY-MERGED #<pr>`, or `REFUSED #<pr>: <reasons>`.
Exit 0 merged or already merged, 1 refused or the merge failed, 2 bad usage. A refusal is not an owner question: red
or pending checks mean wait (`wait_ci.py`) or fix; a branch that is not the run's own was never this run's to merge.
`ASD_GH_BIN` replaces `gh` (tests).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from merge_dossier import gh, merge_method  # noqa: E402

PASSED = ("SUCCESS", "SKIPPED", "NEUTRAL")
PROTECTED = ("main", "master", "development", "production", "develop", "trunk")
NO_MERGE_COMMIT = re.compile(r"merge commits? (?:are|is) not allowed", re.I)
STUB_RE = re.compile(r"^stub/(\d{4}-\d{2}-\d{2}(?:-\d+)?)$")
FIELDS = "number,state,isDraft,baseRefName,headRefName,headRefOid,mergeable,reviewDecision,statusCheckRollup"


def own_head(head: str, slug: str, stub: str = "") -> bool:
    """True when `head` is a branch the /stub run for stub/<slug> opens itself (`stub` adds the side branch
    `sync/<stub-with-dashes>-<date>[-n]` of stub_sync_pr.py)."""
    s = re.escape(slug)
    pats = (rf"fix/[A-Za-z]+-\d+-stub{s}-\d+", rf"chore/map-refresh-{s}(?:-integrate)?(?:-\d+)?",
            rf"chore/preflight-{s}-\d+",
            rf"chore/stub-{s}-sync-dev(?:-\d+)?")
    if stub:
        pats += (rf"sync/{re.escape(stub.replace('/', '-'))}-\d{{4}}-\d{{2}}-\d{{2}}(?:-\d+)?",)
    return any(re.fullmatch(p, head or "") for p in pats)


def is_sync_head(head: str, slug: str, stub: str = "") -> bool:
    """True for the stub's own sync pull request: the base branch merged into the stub."""
    if bool(slug) and re.fullmatch(rf"chore/stub-{re.escape(slug)}-sync-dev(?:-\d+)?", head or ""):
        return True
    return bool(stub) and re.fullmatch(rf"sync/{re.escape(stub.replace('/', '-'))}-\d{{4}}-\d{{2}}-\d{{2}}(?:-\d+)?", head or "") is not None


def git(root: str, *args: str) -> tuple[int, str]:
    p = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=300)
    return p.returncode, (p.stdout + p.stderr).strip()


def fast_forward(root: str, number: str, stub: str, pr: dict) -> int:
    """Land the sync pull request by fast-forwarding `stub` to its head with a plain push; 0 landed, 1 refused."""
    head, branch = pr.get("headRefOid", ""), pr.get("headRefName", "")
    if stub in PROTECTED or not batch_slug(stub, root):
        print(f"REFUSED #{number}: {stub} is not a stub or batch branch; the script writes only that")
        return 1
    for refspec in (stub, branch):
        rc, out = git(root, "fetch", "origin", refspec)
        if rc != 0:
            print(f"REFUSED #{number}: git fetch origin {refspec} failed: {out[:200]}")
            return 1
    rc, tip = git(root, "rev-parse", f"refs/remotes/origin/{stub}")
    rc2, _ = git(root, "cat-file", "-e", f"{head}^{{commit}}")
    if rc != 0 or rc2 != 0:
        print(f"REFUSED #{number}: cannot resolve origin/{stub} or the head {head[:12]}")
        return 1
    rc, out = git(root, "merge-base", "--is-ancestor", tip, head)
    if rc != 0:
        print(f"REFUSED #{number}: the head {head[:12]} does not descend from origin/{stub} ({tip[:12]}); "
              "it is not a fast-forward (refresh the sync pull request with stub_sync_pr.py)")
        return 1
    rc, out = git(root, "push", "origin", f"{head}:refs/heads/{stub}")
    if rc != 0:
        print(f"REFUSED #{number}: the push to {stub} was rejected: {out[:300]}")
        return 1
    deadline = time.time() + float(os.environ.get("ASD_OWN_MERGE_WAIT") or 40)
    while True:
        rc, out = gh(root, "pr", "view", number, "--json", "state")
        state = json.loads(out).get("state") if rc == 0 else "?"
        if state == "MERGED" or time.time() >= deadline:
            break
        time.sleep(2)
    if state != "MERGED":
        print(f"REFUSED #{number}: {stub} was fast-forwarded to {head[:12]} but the pull request reads {state}")
        return 1
    print(f"MERGED #{number} {head[:12]} into {stub} (fast-forward)")
    return 0


def batch_slug(stub: str, root: str = ".") -> str:
    """The slug of a batch branch: the date of `stub/<date>`, or the part after the repository profile's batch
    prefix (`feature/<name>` gives `<name>`). "" when STUB is not a batch branch."""
    m = STUB_RE.match(stub)
    if m:
        return m.group(1)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import branches
    try:
        return branches.batch_slug(root, stub)
    except Exception:   # a profile that does not load: not a batch branch here; the session start reports the error
        return ""


def refusals(pr: dict, stub: str, root: str = ".") -> list[str]:
    """Why `pr` may not be merged into `stub` by the run ([] when it may)."""
    slug = batch_slug(stub, root)
    out = []
    if pr.get("baseRefName") != stub:
        out.append(f"base is {pr.get('baseRefName') or '?'}, not {stub}")
    if not own_head(pr.get("headRefName", ""), slug, stub):
        out.append(f"head {pr.get('headRefName') or '?'} is not one of this run's own branches")
    if pr.get("state") != "OPEN":
        out.append(f"state is {pr.get('state')}")
    if pr.get("isDraft"):
        out.append("it is a draft")
    if pr.get("mergeable") == "CONFLICTING":
        out.append("it conflicts with the stub")
    if pr.get("reviewDecision") == "CHANGES_REQUESTED":
        out.append("a review requests changes")
    rollup = pr.get("statusCheckRollup") or []
    if not rollup:
        out.append("no checks on the head yet (wait_ci.py --pr first)")
    for c in rollup:
        verdict = str(c.get("conclusion") or c.get("state") or c.get("status") or "").upper()
        if verdict not in PASSED:
            out.append(f"check {c.get('name') or c.get('context') or '?'} reads {verdict or 'nothing'}")
    return out


def merge_own(root: str, number: str) -> int:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import branches
    if branches.branched_work(root):   # delivery.flows.branched_work: every PR, the run's own included, is merged by a human
        print(f"REFUSED #{number}: branched-work: the run never merges; a human merges its pull requests (report it as ready to merge)")
        return 1
    stub = (os.environ.get("ASD_STUB_BRANCH") or "").strip()
    if not batch_slug(stub, root):
        print(f"REFUSED #{number}: not a /stub run session (ASD_STUB_BRANCH is {stub or 'unset'})")
        return 1
    rc, out = gh(root, "pr", "view", number, "--json", FIELDS)
    if rc != 0:
        print(f"REFUSED #{number}: gh pr view failed: {out[:300]}")
        return 1
    pr = json.loads(out)
    if pr.get("state") == "MERGED" and pr.get("baseRefName") == stub:
        print(f"ALREADY-MERGED #{number}")
        return 0
    why = refusals(pr, stub, root)
    if why:
        print(f"REFUSED #{number}: " + "; ".join(why))
        return 1
    head = pr.get("headRefOid", "")
    # Every head that passed refusals() is one of this run's own (sync, fix round, map refresh): in a repository that
    # allows no merge commit each lands by fast-forward, the only way that keeps its commits without a squash.
    sync = True
    if merge_method(root) != "merge":
        return fast_forward(root, number, stub, pr)
    rc, out = gh(root, "pr", "merge", number, "--merge", "--match-head-commit", head)
    if rc != 0:
        if sync and NO_MERGE_COMMIT.search(out):
            return fast_forward(root, number, stub, pr)
        print(f"REFUSED #{number}: the merge failed: {out[:300]}")
        return 1
    rc, out = gh(root, "pr", "view", number, "--json", "state")
    state = json.loads(out).get("state") if rc == 0 else "?"
    if state != "MERGED":
        print(f"REFUSED #{number}: merge returned but the pull request reads {state}")
        return 1
    print(f"MERGED #{number} {head[:12]} into {stub}")
    return 0


# ---------------------------------------------------------------- selftest
FAKE = r'''
import json, os, sys
d = os.environ["FAKE_DIR"]; a = sys.argv[1:]
open(os.path.join(d, "calls.txt"), "a").write(" ".join(a) + "\n")
pr = json.load(open(os.path.join(d, "pr.json")))
if a[:2] == ["pr", "view"]:
    bare = os.environ.get("FAKE_BARE")
    if bare:
        import subprocess
        ref = subprocess.run(["git", "--git-dir", bare, "rev-parse", "refs/heads/" + pr["baseRefName"]], capture_output=True, text=True).stdout.strip()
        if ref == pr["headRefOid"]:
            pr["state"] = "MERGED"
    print(json.dumps(pr)); sys.exit(0)
if a[:2] == ["pr", "merge"]:
    if os.environ.get("FAKE_REFUSE_MERGE_COMMIT"):
        print("GraphQL: Merge commits are not allowed on this repository."); sys.exit(1)
    if a[a.index("--match-head-commit") + 1] != pr["headRefOid"]:
        print("head moved"); sys.exit(1)
    pr["state"] = "MERGED"; json.dump(pr, open(os.path.join(d, "pr.json"), "w")); sys.exit(0)
sys.exit(3)
'''


def fast_forward_selftest(check) -> None:
    """The sync pull request lands by a plain fast-forward push in a squash-only repository."""
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")

    def g(cwd: str, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env, check=True).stdout.strip()

    def build(tmp: str, name: str) -> tuple[str, str, str, str]:
        """A bare origin with the stub, a sync branch that merges main into it, and a work clone; returns
        (bare, clone, stub tip, sync head)."""
        bare, clone = os.path.join(tmp, name + ".git"), os.path.join(tmp, name)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
        g(tmp, "clone", "-q", bare, clone)
        g(clone, "checkout", "-q", "-b", "main")
        open(os.path.join(clone, "a"), "w").write("a")
        g(clone, "add", "a"); g(clone, "commit", "-qm", "base"); g(clone, "push", "-q", "origin", "main")
        g(clone, "checkout", "-q", "-b", "stub/2026-11-18"); open(os.path.join(clone, "s"), "w").write("s")
        g(clone, "add", "s"); g(clone, "commit", "-qm", "stub work"); g(clone, "push", "-q", "origin", "stub/2026-11-18")
        tip = g(clone, "rev-parse", "HEAD")
        g(clone, "checkout", "-q", "main"); open(os.path.join(clone, "m"), "w").write("m")
        g(clone, "add", "m"); g(clone, "commit", "-qm", "main moved"); g(clone, "push", "-q", "origin", "main")
        g(clone, "checkout", "-q", "-b", "chore/stub-2026-11-18-sync-dev", "stub/2026-11-18")
        g(clone, "merge", "-q", "--no-ff", "-m", "Merge main into the stub", "main")
        g(clone, "push", "-q", "origin", "chore/stub-2026-11-18-sync-dev")
        return bare, clone, tip, g(clone, "rev-parse", "HEAD")

    saved = {k: os.environ.get(k) for k in ("ASD_GH_BIN", "FAKE_DIR", "ASD_STUB_BRANCH", "ASD_MERGE_METHOD", "FAKE_BARE",
                                           "FAKE_REFUSE_MERGE_COMMIT", "ASD_OWN_MERGE_WAIT")}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
            green = [{"name": "Rust", "conclusion": "SUCCESS"}]

            def run(name: str, head: str, oid: str, clone: str, bare: str, method: str = "squash", refuse: bool = False,
                    base: str = "stub/2026-11-18") -> tuple[int, str, str]:
                fd = os.path.join(tmp, name + "-fake")
                os.makedirs(fd, exist_ok=True)
                json.dump({"number": 9, "state": "OPEN", "isDraft": False, "baseRefName": base, "headRefName": head,
                           "headRefOid": oid, "mergeable": "MERGEABLE", "reviewDecision": "", "statusCheckRollup": green},
                          open(os.path.join(fd, "pr.json"), "w"))
                os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=fd,
                                  ASD_STUB_BRANCH="stub/2026-11-18", ASD_MERGE_METHOD=method, FAKE_BARE=bare,
                                  ASD_OWN_MERGE_WAIT="4")
                os.environ.pop("FAKE_REFUSE_MERGE_COMMIT", None)
                if refuse:
                    os.environ["FAKE_REFUSE_MERGE_COMMIT"] = "1"
                p = subprocess.run([sys.executable, os.path.abspath(__file__), "9", "--root", clone], capture_output=True, text=True)
                calls = open(os.path.join(fd, "calls.txt")).read() if os.path.exists(os.path.join(fd, "calls.txt")) else ""
                return p.returncode, p.stdout.strip(), calls

            def ref(bare: str, branch: str) -> str:
                return g(bare, "rev-parse", f"refs/heads/{branch}")

            sync = "chore/stub-2026-11-18-sync-dev"
            bare, clone, tip, head = build(tmp, "sq")
            rc, out, calls = run("sq", sync, head, clone, bare)
            check("ff: a squash-only repository lands the sync PR by fast-forwarding the stub",
                  rc == 0 and "(fast-forward)" in out and ref(bare, "stub/2026-11-18") == head and "pr merge" not in calls, out)
            check("ff: the merge commit is kept and main is untouched",
                  g(bare, "rev-list", "--parents", "-n1", head).count(" ") == 2 and ref(bare, "main") != head)

            bare, clone, tip, head = build(tmp, "mc")
            rc, out, calls = run("mc", sync, head, clone, bare, method="merge", refuse=True)
            check("ff: merge method merge but GitHub refuses merge commits: falls back to the fast-forward",
                  rc == 0 and "pr merge" in calls and ref(bare, "stub/2026-11-18") == head, out)
            bare, clone, tip, head = build(tmp, "ok")
            rc, out, calls = run("ok", sync, head, clone, bare, method="merge")
            check("ff: merge method merge and the API merges: no push from the script", rc == 0 and "pr merge" in calls
                  and "fast-forward" not in out, out)

            bare, clone, tip, head = build(tmp, "nd")
            g(clone, "checkout", "-q", "stub/2026-11-18"); open(os.path.join(clone, "late"), "w").write("x")
            g(clone, "add", "late"); g(clone, "commit", "-qm", "stub moved"); g(clone, "push", "-q", "origin", "stub/2026-11-18")
            moved = ref(bare, "stub/2026-11-18")
            rc, out, _ = run("nd", sync, head, clone, bare)
            check("ff: a head that does not descend from the stub's tip is refused, nothing pushed",
                  rc == 1 and "not a fast-forward" in out and ref(bare, "stub/2026-11-18") == moved, out)

            bare, clone, tip, head = build(tmp, "rj")
            hook = os.path.join(bare, "hooks", "pre-receive")
            open(hook, "w").write("#!/bin/sh\necho protected branch >&2\nexit 1\n")
            os.chmod(hook, 0o755)
            rc, out, _ = run("rj", sync, head, clone, bare)
            check("ff: a rejected push is REFUSED (the owner case) and the stub is unchanged",
                  rc == 1 and "push to stub/2026-11-18 was rejected" in out and ref(bare, "stub/2026-11-18") == tip, out)

            bare, clone, tip, head = build(tmp, "fx")
            g(clone, "branch", "fix/W-185-stub2026-11-18-1", head); g(clone, "push", "-q", "origin", "fix/W-185-stub2026-11-18-1")
            rc, out, calls = run("fx", "fix/W-185-stub2026-11-18-1", head, clone, bare)
            check("ff: a fix PR of the run is fast-forwarded too in a squash-only repository (no gh pr merge)",
                  rc == 0 and "pr merge" not in calls and ref(bare, "stub/2026-11-18") == head, out)

            bare, clone, tip, head = build(tmp, "bs")
            main_before = ref(bare, "main")
            rc, out, calls = run("bs", sync, head, clone, bare, base="main")
            check("ff: a PR into main is refused by the base check, main is never written",
                  rc == 1 and "base is main" in out and ref(bare, "main") == main_before and "pr merge" not in calls, out)
            bare, clone, tip, head = build(tmp, "bw")
            prof_bw = os.path.join(tmp, "bw.json")
            json.dump({"delivery": {"flows": {"stub": True, "branched_work": True}}}, open(prof_bw, "w"))
            saved_pf = os.environ.get("ASD_PROFILE"); os.environ["ASD_PROFILE"] = prof_bw
            try:
                rc, out, calls = run("bw", sync, head, clone, bare)
            finally:
                os.environ.pop("ASD_PROFILE", None) if saved_pf is None else os.environ.__setitem__("ASD_PROFILE", saved_pf)
            check("branched-work: the run never merges its own PRs (a human does), nothing pushed",
                  rc == 1 and "branched-work" in out and "pr merge" not in calls and ref(bare, "stub/2026-11-18") == tip, out)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def selftest() -> int:
    fails = []

    def check(name: str, ok: bool, why: object = "") -> None:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok or not why else "  — " + str(why)[:300]))
        if not ok:
            fails.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
        os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=tmp,
                          ASD_STUB_BRANCH="stub/2026-11-18")
        green = [{"name": "Rust", "conclusion": "SUCCESS"}, {"name": "Opt", "conclusion": "SKIPPED"}]

        def run(**over) -> tuple[int, str, str]:
            pr = {"number": 7, "state": "OPEN", "isDraft": False, "baseRefName": "stub/2026-11-18",
                  "headRefName": "fix/W-185-stub2026-11-18-1", "headRefOid": "abc123", "mergeable": "MERGEABLE",
                  "reviewDecision": "", "statusCheckRollup": green}
            json.dump({**pr, **over}, open(os.path.join(tmp, "pr.json"), "w"))
            if os.path.exists(os.path.join(tmp, "calls.txt")):
                os.remove(os.path.join(tmp, "calls.txt"))
            p = subprocess.run([sys.executable, os.path.abspath(__file__), "7", "--root", tmp], capture_output=True, text=True)
            calls = open(os.path.join(tmp, "calls.txt")).read() if os.path.exists(os.path.join(tmp, "calls.txt")) else ""
            return p.returncode, p.stdout.strip(), calls

        rc, out, calls = run()
        check("a green own fix PR merges", rc == 0 and out.startswith("MERGED #7") and "--match-head-commit abc123" in calls, out)
        for head in ("chore/map-refresh-2026-11-18", "chore/map-refresh-2026-11-18-integrate", "chore/stub-2026-11-18-sync-dev",
                     "chore/preflight-2026-11-18-1", "sync/stub-2026-11-18-2026-12-09", "sync/stub-2026-11-18-2026-12-09-2"):
            rc, out, _ = run(headRefName=head)
            check(f"own branch {head} merges", rc == 0, out)
        for name, over, want in [
            ("another dossier's PR", {"headRefName": "feat/W-185-thing"}, "not one of this run's own"),
            ("another stub's fix branch", {"headRefName": "fix/W-185-stub2026-11-24-1"}, "not one of this run's own"),
            ("another stub's sync branch", {"headRefName": "sync/stub-2026-11-24-2026-12-09"}, "not one of this run's own"),
            ("base development", {"baseRefName": "development"}, "base is development"),
            ("base another stub", {"baseRefName": "stub/2026-11-24"}, "base is stub/2026-11-24"),
            ("a red check", {"statusCheckRollup": [{"name": "Rust", "conclusion": "FAILURE"}]}, "check Rust reads FAILURE"),
            ("a pending check", {"statusCheckRollup": [{"name": "Rust", "status": "IN_PROGRESS"}]}, "reads IN_PROGRESS"),
            ("no checks", {"statusCheckRollup": []}, "no checks"),
            ("a draft", {"isDraft": True}, "draft"),
            ("a conflict", {"mergeable": "CONFLICTING"}, "conflicts"),
            ("changes requested", {"reviewDecision": "CHANGES_REQUESTED"}, "requests changes"),
        ]:
            rc, out, calls = run(**over)
            check(f"refused: {name}", rc == 1 and want in out and "pr merge" not in calls, out)
        rc, out, calls = run(state="MERGED")
        check("already merged reads 0, no merge call", rc == 0 and out.startswith("ALREADY-MERGED") and "pr merge" not in calls, out)
        os.environ["ASD_STUB_BRANCH"] = "stub/2026-11-24-2"
        rc, out, _ = run(baseRefName="stub/2026-11-24-2", headRefName="fix/W-024-stub2026-11-24-2-1")
        check("a suffixed stub's own fix merges", rc == 0, out)
        rc, out, _ = run(baseRefName="stub/2026-11-24-2", headRefName="chore/map-refresh-2026-11-24-2-integrate")
        check("a suffixed stub's map refresh merges", rc == 0, out)
        for bad in ("", "development", "production", "stub/x"):
            os.environ["ASD_STUB_BRANCH"] = bad
            rc, out, calls = run(baseRefName=bad or "stub/2026-11-18")
            check(f"refused outside a /stub session (ASD_STUB_BRANCH={bad or 'unset'})", rc == 1 and "not a /stub run" in out and not calls, out)
    fast_forward_selftest(check)
    print(f"{'FAILED' if fails else 'passed'}: {len(fails)} failing")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("pr", nargs="?")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.pr or not a.pr.isdigit():
        ap.print_usage(sys.stderr)
        return 2
    return merge_own(a.root, a.pr)


if __name__ == "__main__":
    sys.exit(main())
