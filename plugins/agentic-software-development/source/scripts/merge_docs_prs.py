#!/usr/bin/env python3
"""List and merge a repository's non-code pull requests: plans and research documents, into development or an open stub.

The dashboard's "Non-code PRs" panel on the repo page and its "Merge all" button run this; no agent merges.

# Usage

    merge_docs_prs.py --root R list          # JSON: one row per open plan/* or docs/* PR into development or an open stub
    merge_docs_prs.py --root R merge [--dry-run] [--into BRANCH]   # --into: only PRs whose base is that stub/batch branch (handoff mode)
    merge_docs_prs.py --selftest

The base of a PR is one of: the base branch (`branches.base` of the repository profile; `development` without one), or an OPEN stub (a `stub/*` branch still on origin whose pull request into
development has not merged; the rule scripts/stub_target.py uses). A PR into a merged or deleted stub, or into any other
branch (a feature branch such as W-215's), is left out: it is not this panel's to merge. Each row carries its `base`.

A row says whether the PR can merge now, and why not: `docsOnly` (every file under `.discovery/`, `docs/` or
Markdown, the rule the repository's enforce-pr-source-development check applies), `draft`, `mergeable` (GitHub's
CONFLICTING/MERGEABLE/UNKNOWN), `checks` (red, pending or green), and `dossier`: the dossier id the PR adds (a file already at the same path on the PR's base is an edit, never an added id), with
`duplicate` when another open PR, development or the PR's own stub already has that id (two concurrent plans can mint the same number;
the later one is renumbered with `validate_pipeline.py --finalize-ids`, never merged as it is).

`merge` first marks a draft `plan/*` PR ready when its dossier says `status: ready` (a plan is final when opened;
a `docs/*` draft is left alone), then queues every row that is ready, oldest PR first, with a merge commit, and re-reads the list after each merge
(a merge can make a later PR conflict or its id a duplicate). It prints one line per PR. Exit 0 when every ready PR
merged, 1 when one failed. `ASD_GH_BIN` replaces `gh` (tests).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import git_host  # noqa: E402  (the git host, GitHub or Bitbucket, comes from the repository profile)

DOC_RE = re.compile(r"^(\.discovery/|docs/)|\.md$")
ID_RE = re.compile(r"^\.discovery/dossiers/([A-Z][A-Z0-9]*-\d+)-[^/]*\.md$")


def gh(root: str, *args: str, timeout: int = 120) -> tuple[int, str]:
    """One gh call; a GitHub or network blip (merge_dossier.TRANSIENT_RE: an HTTP 5xx, a reset connection) is tried
    again, ASD_DOCS_NET_TRIES times in all (default 3) with ASD_DOCS_NET_WAIT seconds doubling between (default 5)."""
    from merge_dossier import TRANSIENT_RE
    cmd = git_host.command(root) + list(args)
    tries, wait = max(1, int(os.environ.get("ASD_DOCS_NET_TRIES") or 3)), float(os.environ.get("ASD_DOCS_NET_WAIT") or 5)
    for i in range(tries):
        try:
            p = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
            rc, out = p.returncode, (p.stdout if p.returncode == 0 else p.stdout + p.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            rc, out = 1, str(e)
        if rc == 0 or not TRANSIENT_RE.search(out) or i == tries - 1:
            return rc, out
        time.sleep(wait * 2 ** i)
    return rc, out


def read_state(root: str, n: int) -> dict:
    """The merge queue's state of this PR (`<repo>.pr-<n>.merge.json`), if it was queued."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from merge_dossier import repo_name, runs_dir, read_json
    return read_json(os.path.join(runs_dir(), f"{repo_name(root)}.pr-{n}.merge.json"), {}) or {}


def checks_of(rollup: list) -> str:
    states = [str(c.get("conclusion") or c.get("state") or c.get("status") or "").upper() for c in rollup or []]
    if any(s in ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED") for s in states):
        return "red"
    if any(s in ("", "PENDING", "QUEUED", "IN_PROGRESS", "EXPECTED", "WAITING") for s in states):
        return "pending"
    return "green"


def base_branch(root: str) -> str:
    """The branch a plan or research PR targets: the repository profile's `branches.base` (`development` without one)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import branches
    return branches.base(root)


def dev_files(root: str, branch: str | None = None) -> set[str]:
    """Dossier file paths already on origin/BRANCH (default: the base branch; fetches it first)."""
    branch = branch or base_branch(root)
    subprocess.run(["git", "-C", root, "fetch", "-q", "origin", branch], capture_output=True, timeout=120)
    out = subprocess.run(["git", "-C", root, "ls-tree", "--name-only", f"origin/{branch}", ".discovery/dossiers/"],
                         capture_output=True, text=True, timeout=30).stdout
    return {line.strip() for line in out.splitlines() if ID_RE.match(line.strip())}


def dev_ids(root: str) -> set[str]:
    """Dossier ids already on origin/development."""
    return {m.group(1) for f in dev_files(root) if (m := ID_RE.match(f))}


def open_stubs(root: str, wanted: set[str]) -> tuple[set[str], str]:
    """Which of the stub branches WANTED are open: still on origin and not merged into development (the rule
    stub_target.py uses; an open stub accepts work or is being integrated). Returns (open ones, error)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import stub_target
    try:
        on_origin = set(stub_target.stubs(root))
        return {b for b in wanted if b in on_origin and stub_target.into_dev(root, b) != "merged"}, ""
    except RuntimeError as e:
        return set(), "cannot list the stubs: " + str(e)[:200]


def dossier_ready(root: str, head: str, path: str) -> bool:
    """Whether the dossier file on the PR's head says `status: ready` in its front matter."""
    rc, out = gh(root, "api", "-H", "Accept: application/vnd.github.raw", f"repos/{{owner}}/{{repo}}/contents/{path}?ref={head}")
    if rc != 0:
        return False
    m = re.match(r"^---\n(.*?)\n---", out, re.S)
    return bool(m and re.search(r"^status:\s*ready\s*$", m.group(1), re.M))


def rows(root: str, merged_ids: set[str] | None = None) -> tuple[list[dict], str]:
    rc, out = gh(root, "pr", "list", "--state", "open", "--limit", "200",
                 "--json", "number,headRefName,baseRefName,title,isDraft,mergeable,statusCheckRollup,files,url,createdAt")
    if rc != 0:
        return [], "gh pr list failed: " + out[:200]
    try:
        prs = json.loads(out or "[]")
    except ValueError:
        return [], "gh pr list gave no JSON"
    prs = [p for p in prs if re.match(r"(plan|docs)/", p.get("headRefName", "")) and not p["headRefName"].startswith("plan/queue-batch-")]  # a batch PR is the queue's own
    # The base: development, or an open stub (still on origin, not merged into development). A PR into anything
    # else (a merged or deleted stub, a feature branch) is left out: it is not ours to merge.
    dev = base_branch(root)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import branches
    stub_bases = {p.get("baseRefName", "") for p in prs if re.match(r"stub/", p.get("baseRefName", ""))
                  or p.get("baseRefName", "").startswith(branches.stub_prefix(root))} - {dev}
    live, err = open_stubs(root, stub_bases) if stub_bases else (set(), "")
    if err:
        return [], err
    prs = sorted([p for p in prs if (p.get("baseRefName") or dev) == dev or p.get("baseRefName") in live], key=lambda p: p["number"])
    on_dev = dev_files(root, dev)
    base_files = {dev: on_dev, **{b: dev_files(root, b) for b in live}}
    ids_of = lambda fs: {m.group(1) for f in fs if (m := ID_RE.match(f))}
    taken = ids_of(on_dev) | (merged_ids or set())   # ids merged in this run count even before the fetch shows them
    seen: dict[str, int] = {}
    out_rows = []
    for p in prs:
        base = p.get("baseRefName") or dev
        on_base = base_files[base]
        files = [f.get("path", "") for f in p.get("files") or []]
        code = [f for f in files if not DOC_RE.search(f)]
        # A file already at the same path on the PR's base is an edit of that dossier, not an id the PR claims:
        # only a file its base does not have can clash (a different slug under a taken id still does).
        all_ids = sorted({m.group(1) for f in files if (m := ID_RE.match(f))})
        ids = sorted({m.group(1) for f in files if (m := ID_RE.match(f)) and f not in on_base})
        dup = ""
        for i in ids:
            if i in taken:
                dup = f"{i} is already on {dev}"
            elif i in ids_of(on_base):
                dup = f"{i} is already on {base}"
            elif i in seen:
                dup = f"{i} is also added by #{seen[i]}"
            else:
                seen[i] = p["number"]
        # A plan PR left as a draft whose dossier is `status: ready` is a finished plan: `merge` marks it ready.
        # A docs/* draft may be intentional and stays a draft.
        draft_ready = bool(p.get("isDraft")) and p["headRefName"].startswith("plan/") and not code and bool(all_ids) and \
            all(dossier_ready(root, p["headRefName"], f) for f in files if ID_RE.match(f))
        r = {"number": p["number"], "head": p["headRefName"], "title": p.get("title", ""), "url": p.get("url", ""),
             "kind": "plan" if p["headRefName"].startswith("plan/") else "docs", "dossier": ",".join(ids), "edits": sorted(f for f in files if ID_RE.match(f) and f in on_base), "base": base,
             "docsOnly": not code, "codeFiles": code[:5], "draft": bool(p.get("isDraft")), "mergeable": p.get("mergeable") or "UNKNOWN",
             "checks": checks_of(p.get("statusCheckRollup") or []), "duplicate": dup, "draftReady": draft_ready}
        why = ("changes code: " + ", ".join(code[:3])) if code else "draft" if r["draft"] and not draft_ready else \
            ("dossier id taken: " + dup + "; will renumber it on Merge all (validate_pipeline.py --finalize-ids)") if dup else \
            f"conflicts with {base}" if r["mergeable"] == "CONFLICTING" else \
            "checks are red" if r["checks"] == "red" else "checks still running" if r["checks"] == "pending" else \
            "GitHub has not computed mergeability yet" if r["mergeable"] == "UNKNOWN" else ""
        r["ready"], r["blocked"] = not why, why
        if draft_ready:
            r["note"] = "draft plan with a ready dossier: Merge all marks it ready for review first"
        st = read_state(root, p["number"])
        if st:
            r["queue"] = {k: st.get(k) for k in ("state", "position", "note", "error") if st.get(k) is not None}
        out_rows.append(r)
    return out_rows, ""


def merge(root: str, dry: bool, into: str = "") -> int:
    """Merge all: every open plan/docs PR (not a draft) into development or an open stub joins the repository's merge queue, oldest
    first. The queue's shared steps settle each one (GitHub's mergeability, a taken dossier id renumbered by script,
    red checks re-run once, then the dossier's agent) and merge it by script. This script never pushes to a stub itself."""
    rs, err = rows(root)
    if err:
        print(f"merge_docs_prs: {err}")
        return 1
    if into:   # auto_work.mode: handoff: only the PRs into this one batch branch, never into the base branch
        rs = [r for r in rs if r["base"] == into and r["base"] != base_branch(root)]
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from merge_dossier import enqueue_pr
    for r in rs:
        if r["draft"] and r.get("draftReady"):
            if dry:
                print(f"would mark #{r['number']} {r['head']} ready (a plan with a ready dossier)")
            else:
                rc, out = gh(root, "pr", "ready", str(r["number"]))
                if rc != 0:
                    print(f"skip #{r['number']} {r['head']}: gh pr ready failed: {out[:120]}"); continue
                print(f"marked #{r['number']} {r['head']} ready (a plan with a ready dossier)")
        elif r["draft"]:
            print(f"skip #{r['number']} {r['head']}: draft"); continue
        print(f"{'would queue' if dry else 'queued'} #{r['number']} {r['head']}")
        if not dry:
            enqueue_pr(root, r["number"])
    return 0


# ---------------------------------------------------------------- selftest
FAKE = r'''
import json, os, sys
d = os.environ["FAKE_DIR"]; a = sys.argv[1:]
open(os.path.join(d, "calls.txt"), "a").write(" ".join(a) + "\n")
prs = json.load(open(os.path.join(d, "prs.json")))
if a[:2] == ["pr", "list"] and "--head" in a:   # stub_target.into_dev: the states of the PRs from this head into development
    h = a[a.index("--head") + 1]
    print(",".join(p.get("state", "OPEN") for p in prs if p["headRefName"] == h and p.get("baseRefName", "development") == "development")); sys.exit(0)
if a[:2] == ["pr", "list"]:
    flag = os.path.join(d, "recompute")
    out = [p for p in prs if p.get("state", "OPEN") == "OPEN"]
    if os.path.exists(flag):   # right after a merge GitHub answers UNKNOWN once
        os.remove(flag); out = [dict(p, mergeable="UNKNOWN") for p in out]
    print(json.dumps(out)); sys.exit(0)
if a[:2] == ["api", "-H"]:
    ref = a[3].split("ref=")[1]
    for p in prs:
        if p["headRefName"] == ref and p.get("content"): print(p["content"]); sys.exit(0)
    sys.exit(1)
if a[:2] == ["pr", "ready"]:
    for p in prs:
        if str(p["number"]) == a[2]: p["isDraft"] = False
    json.dump(prs, open(os.path.join(d, "prs.json"), "w")); sys.exit(0)
if a[:2] == ["pr", "merge"]:
    for p in prs:
        if str(p["number"]) == a[2]: p["state"] = "MERGED"
    json.dump(prs, open(os.path.join(d, "prs.json"), "w")); open(os.path.join(d, "recompute"), "w").write("1"); sys.exit(0)
sys.exit(3)
'''


def selftest() -> int:
    import tempfile
    fails = []

    def check(name: str, ok: bool, why: str = "") -> None:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok or not why else "  — " + why[:300]))
        if not ok:
            fails.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "repo"); os.makedirs(root)
        subprocess.run(["git", "init", "-q", root], check=True)
        open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
        # A GitHub blip (HTTP 502) is tried again; a real error is not.
        flaky, cnt = os.path.join(tmp, "flaky.py"), os.path.join(tmp, "flaky.n")
        open(flaky, "w").write("import sys\nf=%r\nn=int(open(f).read()) if __import__('os').path.exists(f) else 0\nopen(f,'w').write(str(n+1))\n"
                               "if sys.argv[1]=='bad': sys.stderr.write('HTTP 404: Not Found'); sys.exit(1)\n"
                               "if n<2: sys.stderr.write('HTTP 502: 502 Bad Gateway (https://api.github.com/graphql)'); sys.exit(1)\nprint('[]')\n" % cnt)
        saved = {k: os.environ.get(k) for k in ("ASD_GH_BIN", "ASD_DOCS_NET_WAIT")}
        os.environ.update(ASD_GH_BIN=f"{sys.executable} {flaky}", ASD_DOCS_NET_WAIT="0")
        rc_, out_ = gh(root, "pr", "list")
        check("gh: a 502 twice, then success, is a success after three tries", rc_ == 0 and out_ == "[]" and open(cnt).read() == "3", f"{rc_} {out_}")
        os.remove(cnt); rc_, out_ = gh(root, "bad")
        check("gh: a real error is not tried again", rc_ != 0 and open(cnt).read() == "1", f"{rc_} {out_}")
        for k, v in saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        green = [{"conclusion": "SUCCESS"}]
        P = lambda n, head, files, **kw: {"number": n, "headRefName": head, "title": f"t{n}", "url": "u", "baseRefName": "development", "isDraft": False, "mergeable": "MERGEABLE",
                                          "statusCheckRollup": green, "files": [{"path": f} for f in files], **kw}
        prs = [P(436, "plan/a", [".discovery/dossiers/W-147-a.md"]), P(437, "plan/b", [".discovery/dossiers/W-147-b.md"]),
               P(438, "plan/c", [".discovery/dossiers/W-148-c.md"]), P(434, "docs/r", ["docs/r.md", "reading.html"]),
               P(500, "feat/x", ["src/x.rs"]), P(439, "plan/d", [".discovery/dossiers/W-150-d.md"], statusCheckRollup=[{"status": "IN_PROGRESS"}]),
               P(440, "plan/e", [".discovery/dossiers/W-151-e.md"], isDraft=True, content="---\nid: W-151\nstatus: ready\n---\nbody"),
               P(441, "plan/f", [".discovery/dossiers/W-152-f.md"], isDraft=True, content="---\nid: W-152\nstatus: draft\n---\nbody"),
               P(442, "docs/g", ["docs/g.md"], isDraft=True, content="---\nstatus: ready\n---\n")]
        # development already holds W-210 (and W-211); #606-style plan PRs edit it, or add a clashing id under another slug
        prs += [P(443, "plan/edit", [".discovery/dossiers/W-210-fixture-swap.md"]),
                P(444, "plan/slug", [".discovery/dossiers/W-211-other-slug.md"]),
                P(445, "plan/new1", [".discovery/dossiers/W-300-n.md"]), P(446, "plan/new2", [".discovery/dossiers/W-300-n.md"])]
        # plan PRs into stubs: 2026-11-18 is open (on origin, no merged PR into development) and holds W-400; 2026-11-10 is merged
        # (branch still there) and 2026-11-01 deleted; W-215's feature branch is no stub at all
        prs += [P(601, "plan/stub-new", [".discovery/dossiers/W-500-s.md"], baseRefName="stub/2026-11-18"),
                P(602, "plan/stub-dup", [".discovery/dossiers/W-400-again.md"], baseRefName="stub/2026-11-18"),
                P(603, "plan/merged-stub", [".discovery/dossiers/W-501-m.md"], baseRefName="stub/2026-11-10"),
                P(604, "plan/gone-stub", [".discovery/dossiers/W-502-g.md"], baseRefName="stub/2026-11-01"),
                P(605, "plan/feature", [".discovery/dossiers/W-503-f.md"], baseRefName="feat/w215"),
                P(700, "stub/2026-11-10", ["src/a.rs"], state="MERGED"), P(701, "stub/2026-11-01", ["src/a.rs"], state="MERGED")]
        json.dump(prs, open(os.path.join(tmp, "prs.json"), "w"))
        git = lambda *a: subprocess.run(["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
        os.makedirs(os.path.join(root, ".discovery", "dossiers"))
        for n in ("W-210-fixture-swap.md", "W-211-slug.md"):
            open(os.path.join(root, ".discovery", "dossiers", n), "w").write("---\nid: x\n---\n")
        git("add", "."); git("commit", "-q", "-m", "dev"); git("branch", "-M", "development"); git("remote", "add", "origin", root)
        git("branch", "stub/2026-11-10"); git("checkout", "-q", "-b", "stub/2026-11-18")
        open(os.path.join(root, ".discovery", "dossiers", "W-400-on-stub.md"), "w").write("---\nid: x\n---\n")
        git("add", "."); git("commit", "-q", "-m", "stub"); git("checkout", "-q", "development")
        os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=tmp, ASD_DOCPRS_POLL="0.05")
        rs, _ = rows(root)
        by = {r["number"]: r for r in rs}
        check("list: only plan/* and docs/* PRs into development or an open stub, oldest first", [r["number"] for r in rs] == [434, 436, 437, 438, 439, 440, 441, 442, 443, 444, 445, 446, 601, 602], str([r["number"] for r in rs]))
        check("list: a docs PR with code is not ready", not by[434]["ready"] and "reading.html" in by[434]["blocked"])
        check("list: the second PR with the same dossier id waits for renumbering", by[436]["ready"] and not by[437]["ready"] and "W-147" in by[437]["blocked"])
        check("list: a draft plan whose dossier is ready reads as ready, with a note", by[440]["ready"] and by[440]["draftReady"] and "marks it ready" in by[440]["note"], str(by[440]))
        check("list: a plan draft with an unfinished dossier and a docs draft stay blocked", not by[441]["ready"] and not by[442]["ready"] and not by[442]["draftReady"])
        check("list: a duplicate id says the queue will renumber it", "will renumber" in by[437]["blocked"])
        check("list: pending checks wait", not by[439]["ready"] and "running" in by[439]["blocked"])
        check("list: a PR that edits a dossier already on development is ready, not a duplicate, and claims no id",
              by[443]["ready"] and by[443]["duplicate"] == "" and by[443]["dossier"] == "" and by[443]["edits"], str(by[443]))
        check("list: a new file whose id development holds under another slug is still a taken id",
              not by[444]["ready"] and "W-211" in by[444]["duplicate"] and "will renumber" in by[444]["blocked"], str(by[444]))
        check("list: two PRs adding the same new id still clash", by[445]["ready"] and not by[446]["ready"] and "also added by #445" in by[446]["duplicate"], str(by[446]))
        check("list: a plan PR into the open stub is listed, with its base, and is ready", 601 in by and by[601]["base"] == "stub/2026-11-18" and by[601]["ready"] and by[601]["dossier"] == "W-500", str(by.get(601)))
        check("list: a PR into development says so in its base", by[436]["base"] == "development")
        check("list: a PR into a merged stub, a deleted stub or a feature branch is left out", not ({603, 604, 605} & set(by)), str(sorted(by)))
        check("list: a new id the stub already holds is a duplicate against the stub", 602 in by and not by[602]["ready"] and "W-400 is already on stub/2026-11-18" in by[602]["duplicate"], str(by.get(602)))
        import io, contextlib
        queued = []
        import merge_dossier as md
        md_enq = md.enqueue_pr
        md.enqueue_pr = lambda root_, n: queued.append(n) or 0
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = merge(root, False)
        finally:
            md.enqueue_pr = md_enq
        check("merge all: every open plan/docs PR joins the merge queue, oldest first (the queue settles each)", rc == 0 and queued == [434, 436, 437, 438, 439, 440, 443, 444, 445, 446, 601, 602], str(queued) + buf.getvalue())
        calls = open(os.path.join(tmp, "calls.txt")).read()
        check("merge all: marks the ready-dossier plan draft ready, leaves the unfinished plan draft and the docs draft alone",
              "pr ready 440" in calls and "pr ready 441" not in calls and "pr ready 442" not in calls and "skip #442" in buf.getvalue(), calls[-300:])
        check("merge all: the stub-base plan PR is merged through the queue like any other", 601 in queued and not ({603, 604, 605} & set(queued)), str(queued))
        q2: list = []
        md.enqueue_pr = lambda root_, n: q2.append(n) or 0
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                merge(root, True, "stub/2026-11-18"); rc_into = merge(root, False, "stub/2026-11-18")
        finally:
            md.enqueue_pr = md_enq
        check("merge --into: only the PRs into that branch, none into the base branch", rc_into == 0 and sorted(q2) == [601, 602], str(q2))
        prof_bw = os.path.join(tmp, "bw.json")
        json.dump({"delivery": {"flows": {"stub": True, "branched_work": True}}}, open(prof_bw, "w"))
        saved_pf = os.environ.get("ASD_PROFILE"); os.environ["ASD_PROFILE"] = prof_bw
        q3: list = []
        md.enqueue_pr = lambda root_, n: q3.append(n) or 0
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc_bw = main(["merge", "--root", root])
        finally:
            md.enqueue_pr = md_enq
            os.environ.pop("ASD_PROFILE", None) if saved_pf is None else os.environ.__setitem__("ASD_PROFILE", saved_pf)
        check("branched-work: Merge all queues nothing (a human merges docs PRs)", rc_bw == 0 and q3 == [], str(q3))
        check("merge all: a duplicate id is queued, not skipped (the queue renumbers it against the merged siblings)", 437 in queued)
    print("FAILED: " + ", ".join(fails) if fails else "all ok")
    return 1 if fails else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("action", nargs="?", choices=["list", "merge"])
    ap.add_argument("--root")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--into", default="", help="merge: only the PRs whose base is this stub or batch branch (never the base branch)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.action or not a.root:
        ap.print_usage(sys.stderr)
        return 2
    if a.action == "list":
        rs, err = rows(os.path.abspath(a.root))
        print(json.dumps({"error": err} if err else {"prs": rs}))
        return 1 if err else 0
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import branches
    if branches.branched_work(os.path.abspath(a.root)):   # delivery.flows.branched_work: a human merges docs PRs too
        print("branched-work: docs PRs are merged by a human; nothing queued")
        return 0
    return merge(os.path.abspath(a.root), a.dry_run, a.into)


if __name__ == "__main__":
    sys.exit(main())
