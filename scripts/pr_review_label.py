#!/usr/bin/env python3
"""Review label: tells the owner how much review a finished pull request needs, computed and (with --apply) set.

    pr_review_label.py [--root R] [--apply] [--json] [--fast-max-lines N]
    pr_review_label.py --selftest

The repository has three review labels. The pipeline sets ONE of two of them and never the third:

  `fast review`   a small change: at most `--fast-max-lines` changed lines (default 150, lock files and snapshots not
                  counted) and no path that carries risk (auth, security, permissions, migrations, infra, CI, secrets).
  `owner review`  every other pull request of a dossier: the owner looks at it first.
  `full review`   NEVER set here (`NEVER_SET`). Only the owner sets it, after the owner's own review.

Which PRs: the open PRs a dossier owns (its `pr:` field or its `branch:` as the head, as `pr_draft_state.py` finds them)
whose dossier is `done` (the size is final) and that carry none of the three labels yet. A PR that already has a review
label, set by the owner or by an earlier run, is never changed, and no label is ever removed. A stub's PR into the
target, a `plan/*`, sync or hand-made PR is not a dossier's PR and is left alone.

`--same-as N` (with `--pr M`) gives PR M the label of PR N, for the tests PR stacked on a functional PR; `full review` is
not copied, the size rule decides for M then.

Prints one line per PR it labels (`#N head: <label> (why)`), or `in line`. `--apply` runs `pr edit --add-label` through
`git_host`; a label the repository does not have makes that call fail and is reported, never created here. Exit 0, or 2
when the git host cannot be read. Called by the runner after every finished command, next to `pr_draft_state.py`, and by
/work-on Phase 9 step 4.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import git_host  # noqa: E402
import pr_draft_state  # noqa: E402

OWNER = "owner review"
FAST = "fast review"
FULL = "full review"
NEVER_SET = (FULL,)
ALL = (OWNER, FAST, FULL)
FAST_MAX_LINES = 150
RISKY = re.compile(
    r"(^|/)(auth|authz|authorization|security|permissions?|secrets?|crypto|sudo|passkey|oauth|session)[-_./]"
    r"|(^|/)(migrations?|drizzle|infra|terraform|\.github)/|\.tf$|(^|/)env\.ts$|(^|/)lib/env\b|(^|/)(middleware|proxy)\.ts$",
    re.I)
NOT_COUNTED = re.compile(r"(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock|bun\.lockb?|Cargo\.lock)$|(^|/)meta/.*\.json$|\.snap$|(^|/)__snapshots__/", re.I)


def names(p: dict) -> list[str]:
    return [(l.get("name") if isinstance(l, dict) else l) or "" for l in p.get("labels") or []]


def label_for(files: list[dict], fast_max: int = FAST_MAX_LINES) -> tuple[str, str]:
    """(label, why) for a PR's files [{path, additions, deletions}]. Never `full review`."""
    lines = sum(int(f.get("additions") or 0) + int(f.get("deletions") or 0) for f in files if not NOT_COUNTED.search(f.get("path") or ""))
    risky = sorted(f["path"] for f in files if RISKY.search(f.get("path") or ""))
    if risky:
        return OWNER, f"risky path: {risky[0]}" + (f" (+{len(risky) - 1} more)" if len(risky) > 1 else "")
    if lines > fast_max:
        return OWNER, f"{lines} changed lines, over {fast_max}"
    return FAST, f"{lines} changed lines, no risky path"


def host(root: str, *args: str) -> tuple[int, str]:
    return pr_draft_state.gh(root, *args)


def candidates(root: str, prs: list[dict], ds: list[dict]) -> list[dict]:
    """The open PRs of a finished dossier that carry no review label yet."""
    by_branch = {d["branch"]: d for d in ds if d["branch"]}
    by_pr = {n: d for d in ds for n in d["prs"]}
    out = []
    for p in prs:
        d = by_pr.get(p["number"]) or by_branch.get(p["headRefName"])
        if not d or d["status"] != "done" or any(n in ALL for n in names(p)):
            continue
        out.append(dict(p, dossier=d["id"]))
    return out


def run(root: str, apply: bool, as_json: bool, fast_max: int, only: int | None = None, same_as: int | None = None) -> int:
    rc, out = host(root, "pr", "list", "--state", "open", "--limit", "300", "--json", "number,headRefName,baseRefName,labels")
    if rc != 0:
        print(f"pr_review_label: cannot list pull requests: {out[:200]}", file=sys.stderr)
        return 2
    try:
        prs = json.loads(out or "[]")
    except ValueError:
        prs = []
    prs = prs if isinstance(prs, list) else []
    cands = candidates(root, prs, pr_draft_state.dossiers(root))
    if only is not None:
        cands = [p for p in cands if p["number"] == only] or [p for p in prs if p["number"] == only and not any(n in ALL for n in names(p))]
    changes = []
    for p in cands:
        label, why = "", ""
        if same_as is not None:
            src = next((q for q in prs if q["number"] == same_as), None)
            for n in (names(src) if src else []):
                if n in ALL and n not in NEVER_SET:
                    label, why = n, f"same as #{same_as}"
        if not label:
            rc, view = host(root, "pr", "view", str(p["number"]), "--json", "files")
            try:
                files = json.loads(view).get("files") or []
            except (ValueError, AttributeError):
                files = []
            if rc != 0:
                print(f"pr_review_label: cannot read the files of #{p['number']}: {view[:120]}", file=sys.stderr)
                continue
            label, why = label_for(files, fast_max)
        assert label not in NEVER_SET
        c = {"number": p["number"], "head": p["headRefName"], "label": label, "why": why}
        if apply:
            c["applied"] = host(root, "pr", "edit", str(p["number"]), "--add-label", label)[0] == 0
        changes.append(c)
    if as_json:
        print(json.dumps({"changes": changes}, indent=2))
    elif not changes:
        print("in line")
    for c in ([] if as_json else changes):
        tail = "" if not apply else ("  [applied]" if c.get("applied") else "  [FAILED: does the label exist?]")
        print(f"#{c['number']} {c['head']}: {c['label']} ({c['why']}){tail}")
    return 0


FAKE = r"""import json, os, sys
d = os.environ["FAKE_DIR"]
a = sys.argv[1:]
if a[:2] == ["pr", "list"]:
    print(open(os.path.join(d, "prs.json")).read())
elif a[:2] == ["pr", "view"]:
    print(open(os.path.join(d, "files-" + a[2] + ".json")).read())
elif a[:2] == ["pr", "edit"]:
    open(os.path.join(d, "calls.txt"), "a").write(" ".join(a) + "\n")
"""


def selftest() -> int:
    fails: list[str] = []

    def check(name: str, ok: bool, why: str = "") -> None:
        if not ok:
            fails.append(name)
            print(f"FAIL {name} {why}")

    f = lambda path, a=1, d=0: {"path": path, "additions": a, "deletions": d}
    check("small safe change is fast", label_for([f("apps/web/lib/x.ts", 20, 5)]) [0] == FAST)
    check("big change is owner review", label_for([f("apps/web/lib/x.ts", 200, 5)])[0] == OWNER)
    check("lock file is not counted", label_for([f("apps/web/lib/x.ts", 10), f("pnpm-lock.yaml", 900)])[0] == FAST)
    for risky in ("apps/web/lib/auth/session.ts", "packages/db/drizzle/0042_x.sql", "infra/vercel.tf", ".github/workflows/ci.yml",
                  "apps/web/lib/auth-policy.ts"):
        check(f"risky path {risky}", label_for([f(risky)])[0] == OWNER, risky)
    check("never full review", all(label_for([f(p, n)])[0] != FULL for p in ("a.ts", "auth/a.ts") for n in (1, 5000)))
    check("a normal name is not risky", label_for([f("apps/web/lib/author-list.ts")])[0] == FAST)
    with tempfile.TemporaryDirectory() as d:
        root = os.path.join(d, "repo")
        os.makedirs(os.path.join(root, ".discovery", "dossiers"))
        os.makedirs(os.path.join(root, ".agent"), exist_ok=True)
        for i, (slug, status, branch) in enumerate((("a", "done", "feature/s/a"), ("b", "building", "feature/s/b"),
                                                    ("c", "done", "feature/s/c"), ("d", "done", "feature/s/d"))):
            open(os.path.join(root, ".discovery", "dossiers", f"W-00{i + 1}-{slug}.md"), "w").write(
                f"---\nid: W-00{i + 1}\ntitle: {slug}\nstatus: {status}\nbranch: {branch}\npr: \n---\nbody\n")
        subprocess.run(["git", "init", "-q", root], check=True)
        prs = [{"number": 11, "headRefName": "feature/s/a", "baseRefName": "feature/s", "labels": []},
               {"number": 12, "headRefName": "feature/s/b", "baseRefName": "feature/s", "labels": []},
               {"number": 13, "headRefName": "feature/s/c", "baseRefName": "feature/s", "labels": [{"name": FULL}]},
               {"number": 14, "headRefName": "feature/s/d", "baseRefName": "feature/s", "labels": []},
               {"number": 15, "headRefName": "hand/made", "baseRefName": "feature/s", "labels": []}]
        json.dump(prs, open(os.path.join(d, "prs.json"), "w"))
        json.dump({"files": [f("apps/web/lib/x.ts", 10)]}, open(os.path.join(d, "files-11.json"), "w"))
        json.dump({"files": [f("apps/web/lib/auth/x.ts", 10)]}, open(os.path.join(d, "files-14.json"), "w"))
        fake = os.path.join(d, "gh")
        open(fake, "w").write("#!/bin/sh\nexec python3 %s/fake.py \"$@\"\n" % d)
        open(os.path.join(d, "fake.py"), "w").write(FAKE)
        os.chmod(fake, 0o755)
        os.environ["FAKE_DIR"] = d
        os.environ["ASD_GH_BIN"] = fake
        rc = run(root, True, False, FAST_MAX_LINES)
        calls = open(os.path.join(d, "calls.txt")).read().splitlines() if os.path.exists(os.path.join(d, "calls.txt")) else []
        check("exit 0", rc == 0)
        check("small done PR gets fast review", f"pr edit 11 --add-label {FAST}" in calls, str(calls))
        check("risky done PR gets owner review", f"pr edit 14 --add-label {OWNER}" in calls, str(calls))
        check("a building dossier, a labelled PR and a hand-made PR are left alone", len(calls) == 2, str(calls))
        check("full review is never applied", not any(FULL in c for c in calls), str(calls))
    print(f"pr_review_label selftest: {'ok' if not fails else f'{len(fails)} failure(s)'}")
    return 1 if fails else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fast-max-lines", type=int, default=FAST_MAX_LINES)
    ap.add_argument("--pr", type=int, default=None, help="only this PR")
    ap.add_argument("--same-as", type=int, default=None, help="with --pr: take the label of this PR (never full review)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    return run(os.path.abspath(a.root), a.apply, a.json, a.fast_max_lines, a.pr, a.same_as)


if __name__ == "__main__":
    sys.exit(main())
