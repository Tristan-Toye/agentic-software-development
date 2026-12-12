#!/usr/bin/env python3
"""Draft or ready: the one rule for every open pull request of the pipeline, computed and (with --apply) enforced.

    pr_draft_state.py [--root R] [--apply] [--json]
    pr_draft_state.py --selftest

Draft is a signal only on a pull request into a **long-lived branch** (the profile's `branches.base`,
`branches.release`, `delivery.stub.target`, `delivery.kanban.target`). Everything else is active work:

1. **A dossier's PR into a short-lived branch** (a stub `feature/<name>`, or another dossier's branch it is stacked
   on) is ready as soon as its dossier is `done`, and a draft while the dossier is not. A stacked upper layer does not
   wait for the layer below: every layer whose dossier is done is ready.
2. **A stub's PR into the long-lived target** (head is a batch branch) is ready only when
   - **the stub is due**: every open PR of its tree (the PRs into the stub, the PRs into those, recursively) is
     ready after rule 1, and no dossier on its card (`branches.dossier_batch` = the stub's batch) is still to build
     (every one is `done` or `dropped`). With a batch pattern without `<name>` (dated stubs) only the tree counts. Being
     due is what a /stub run waits for; a stub that stops being due (a new `planned` dossier on the card, a draft in
     its tree) loses its receipt with it, and
   - **its receipt passed on this head**: the block /stub writes last in the PR body (`STUB-RESULT: green`,
     `STUB-HEAD: <the PR's current head>`, `STUB-GAPS: 0`, `STUB-UNRESOLVED: 0`; `land_stub.result_failures`). A push
     after the receipt (a dossier merged into the stub) makes it name an older head: draft again until /stub proves
     the new one.
   A due stub without a receipt for its head is reported `stub due` (the JSON's `stub_due`) and stays a draft.

**Owner hold.** A PR carrying the label `draft-hold` (`HOLD_LABEL`) is a draft whatever the rules above say: the owner
parked it (a reviewer questioned the change), and nothing here readies it until the label is gone. A stub PR whose tree
holds one is not due.

Any other PR (no dossier owns its head: a `plan/*`, `fix/*-deferred`, sync or hand-made PR, or a kanban PR straight
into the target) is never touched, nor a second PR of a head that has its own PR into a long-lived branch (a
review-only copy of a stub's PR: the owner decides about it).

Prints one line per PR whose state differs from the rule (`#N head -> base: draft -> ready (why)`), or `in line` when
none does; `--apply` runs `pr ready` / `pr ready --undo` through `git_host` for each. `--json` prints the plan as JSON.
Exit 0, or 2 when the git host cannot be read. Called by the runner after every finished command and by /work-on
Phase 9 step 4, so neither the Phase 6 draft nor the stack rule leaves a finished PR behind as a draft.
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
import branches  # noqa: E402
import git_host  # noqa: E402
import land_stub  # noqa: E402

FINISHED = ("done", "dropped")
HOLD_LABEL = "draft-hold"


def held(p: dict) -> bool:
    """Whether the owner parked the PR with the `draft-hold` label."""
    return any((l.get("name") if isinstance(l, dict) else l) == HOLD_LABEL for l in p.get("labels") or [])


def gh(root: str, *args: str) -> tuple[int, str]:
    try:
        p = subprocess.run(git_host.command(root) + list(args), cwd=root, capture_output=True, text=True, timeout=120,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, (p.stdout if p.returncode == 0 else p.stdout + p.stderr).strip()


def _front(text: str) -> str:
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    return m.group(1) if m else ""


def _field(fm: str, key: str) -> str:
    m = re.search(rf"(?m)^{key}:[ \t]*(.*)$", fm)
    v = (m.group(1).split(" #")[0].strip().strip("'\"") if m else "")
    return "" if v in ("", "null", "~") else v


def dossiers(root: str) -> list[dict]:
    """Every dossier: id, status, branch, the PR numbers it names, and its batch (card)."""
    d = os.path.join(root, ".discovery", "dossiers")
    out = []
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".md"))
    except OSError:
        return out
    for n in names:
        try:
            fm = _front(open(os.path.join(d, n), encoding="utf-8").read())
        except OSError:
            continue
        if not fm:
            continue
        out.append({"id": _field(fm, "id") or n.split("-", 2)[0] + "-" + n.split("-", 2)[1],
                    "status": _field(fm, "status"), "branch": _field(fm, "branch"),
                    "prs": [int(x) for x in re.findall(r"/pull(?:-requests|s)?/(\d+)", _field(fm, "pr"))],
                    "batch": branches.dossier_batch(root, os.path.join(d, n), fm)})
    return out


def long_lived(root: str) -> set[str]:
    names: set[str] = set()
    for f in (branches.base, branches.release, branches.stub_target, branches.kanban_target):
        try:
            v = f(root)
        except Exception:
            v = None
        if v:
            names.add(v)
    return names


def receipt_failures(p: dict) -> list[str]:
    """What the stub's receipt in the PR body lacks for the PR's current head ([] when it passed)."""
    return land_stub.result_failures(p.get("body") or "", p.get("headRefOid") or "", notify=True)


def plan(root: str, prs: list[dict], ds: list[dict], due: list[dict] | None = None) -> list[dict]:
    """The PRs whose draft state differs from the rule: {number, head, base, draft (now), want_draft, why}. `due`, when
    given, receives one {number, head, why} per due stub PR whose receipt does not pass on its head."""
    keep = long_lived(root)
    by_branch = {d["branch"]: d for d in ds if d["branch"]}
    by_pr = {n: d for d in ds for n in d["prs"]}
    want: dict[int, bool] = {}
    why: dict[int, str] = {}
    to_long = {p["headRefName"] for p in prs if p["baseRefName"] in keep}
    for p in prs:   # rule 1: dossier PRs into a short-lived branch
        if p["baseRefName"] in keep or p["headRefName"] in to_long:   # a head with its own PR into the target is a stub
            continue
        d = by_pr.get(p["number"]) or by_branch.get(p["headRefName"])
        if not d:
            continue
        done = d["status"] == "done"
        want[p["number"]] = not done or held(p)
        why[p["number"]] = (f"{d['id']} is held by the owner ({HOLD_LABEL})" if done and held(p)
                            else f"{d['id']} is {d['status'] or 'without a status'}; into short-lived {p['baseRefName']}")
    try:
        named = "<name>" in branches.stub_pattern(root)
    except Exception:
        named = False
    for p in prs:   # rule 2: a stub's PR into the long-lived target
        head = p["headRefName"]
        if p["baseRefName"] not in keep:
            continue
        try:
            if not branches.is_batch(root, head):
                continue
        except Exception:
            continue
        tree, todo, seen = [], [head], {head}
        while todo:
            b = todo.pop()
            for q in prs:
                if q["baseRefName"] == b and q["headRefName"] not in seen:
                    seen.add(q["headRefName"]); tree.append(q); todo.append(q["headRefName"])
        drafts = [q for q in tree if want.get(q["number"], bool(q.get("isDraft")))]
        slug = branches.batch_slug(root, head)
        card = [d for d in ds if named and slug and d["batch"] == slug and d["status"] not in FINISHED]
        reasons = ([f"draft in its tree: {', '.join('#' + str(q['number']) for q in drafts)}"] if drafts else []) + \
                  ([f"still to build on card {slug}: {', '.join(d['id'] + ' ' + (d['status'] or '?') for d in card)}"] if card else [])
        if not reasons:
            missing = receipt_failures(p)
            if missing:
                reasons = ["stub due, no passing receipt on this head: " + "; ".join(missing)]
                if due is not None:
                    due.append({"number": p["number"], "head": head, "why": reasons[0]})
        if held(p):
            reasons = [f"held by the owner ({HOLD_LABEL})"] + [r for r in reasons if not r.startswith("stub due")]
            if due is not None:
                due[:] = [x for x in due if x["number"] != p["number"]]
        want[p["number"]] = bool(reasons)
        why[p["number"]] = "; ".join(reasons) or f"tree ready, card {slug or head} finished, receipt passed on this head"
    out = []
    for p in prs:
        n = p["number"]
        if n in want and want[n] != bool(p.get("isDraft")):
            out.append({"number": n, "head": p["headRefName"], "base": p["baseRefName"], "draft": bool(p.get("isDraft")),
                        "want_draft": want[n], "why": why[n]})
    return out


def run(root: str, apply: bool, as_json: bool) -> int:
    rc, out = gh(root, "pr", "list", "--state", "open", "--limit", "300", "--json", "number,headRefName,baseRefName,isDraft,headRefOid,body,labels")
    if rc != 0:
        print(f"pr_draft_state: cannot list pull requests: {out[:200]}", file=sys.stderr)
        return 2
    try:
        prs = json.loads(out or "[]")
    except ValueError:
        prs = []
    due: list[dict] = []
    changes = plan(root, prs if isinstance(prs, list) else [], dossiers(root), due)
    for c in changes:
        if apply:
            args = ["pr", "ready", str(c["number"])] + (["--undo"] if c["want_draft"] else [])
            c["applied"] = gh(root, *args)[0] == 0
    if as_json:
        print(json.dumps({"changes": changes, "stub_due": due}, indent=2))
    elif not changes:
        print("in line")
    for d in ([] if as_json else due):
        print(f"stub due: #{d['number']} {d['head']} ({d['why']})")
    for c in ([] if as_json else changes):
        state = lambda d: "draft" if d else "ready"
        tail = "" if not apply else ("  [applied]" if c.get("applied") else "  [FAILED]")
        print(f"#{c['number']} {c['head']} -> {c['base']}: {state(c['draft'])} -> {state(c['want_draft'])} ({c['why']}){tail}")
    return 0


FAKE = r"""import json, os, sys
d = os.environ["FAKE_DIR"]
a = sys.argv[1:]
if a[:2] == ["pr", "list"]:
    print(open(os.path.join(d, "prs.json")).read())
elif a[:2] == ["pr", "ready"]:
    open(os.path.join(d, "calls.txt"), "a").write(" ".join(a) + "\n")
"""


def selftest() -> int:
    fails: list[str] = []

    def check(name: str, ok: bool, why: str = "") -> None:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok or not why else "  — " + why))
        if not ok:
            fails.append(name)
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "r"); dd = os.path.join(root, ".discovery", "dossiers"); os.makedirs(dd)
        prof = os.path.join(tmp, "profile.json")
        json.dump({"branches": {"base": "main", "release": None},
                   "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs", "unbatched": "own"},
                                "kanban": {"target": "main", "verify": "proofs"}}}, open(prof, "w"))
        os.environ["ASD_PROFILE"] = prof

        def dossier(i: str, slug: str, status: str, branch: str, pr: int | None, batch: str | None) -> None:
            open(os.path.join(dd, f"{i}-{slug}.md"), "w").write(
                f"---\nid: {i}\nstatus: {status}\nbranch: {branch}\n"
                f"pr: {'[https://github.com/o/r/pull/%d]' % pr if pr else 'null'}\n" + (f"batch: {batch}\n" if batch else "") + "---\nbody\n")
        # card rfq: two done dossiers (one with a draft PR), one planned
        dossier("W-1", "award", "done", "feat/w1", 11, "rfq")
        dossier("W-2", "outcome", "done", "feat/w2", 12, "rfq")
        dossier("W-3", "erp", "planned", "feat/w3", None, "rfq")
        # card policy: report-only done (draft), a done layer stacked on it (draft), card otherwise finished
        dossier("W-4", "report-only", "done", "feat/w4", 21, "policy")
        dossier("W-5", "enforce", "done", "feat/w5", 22, "policy")
        # card search: one dossier still building with a draft PR
        dossier("W-6", "index", "done", "feat/w6", 31, "search")
        dossier("W-7", "ui", "building", "feat/w7", 32, "search")
        prs = [
            {"number": 11, "headRefName": "feat/w1", "baseRefName": "feature/rfq", "isDraft": False},
            {"number": 12, "headRefName": "feat/w2", "baseRefName": "feature/rfq", "isDraft": True},
            {"number": 10, "headRefName": "feature/rfq", "baseRefName": "main", "isDraft": False, "headRefOid": "ccc1",
             "body": "STUB-RESULT: green\nSTUB-HEAD: ccc1\nSTUB-GAPS: 0\nSTUB-UNRESOLVED: 0\n"},
            {"number": 21, "headRefName": "feat/w4", "baseRefName": "feature/policy", "isDraft": True},
            {"number": 22, "headRefName": "feat/w5", "baseRefName": "feat/w4", "isDraft": True},
            {"number": 20, "headRefName": "feature/policy", "baseRefName": "main", "isDraft": True, "headRefOid": "aaa1",
             "body": "STUB-RESULT: green\nSTUB-HEAD: aaa1\nSTUB-GAPS: 0\nSTUB-UNRESOLVED: none\n"},
            {"number": 61, "headRefName": "feat/w10", "baseRefName": "feature/done", "isDraft": False},
            {"number": 60, "headRefName": "feature/done", "baseRefName": "main", "isDraft": False, "headRefOid": "bbb2",
             "body": "STUB-RESULT: green\nSTUB-HEAD: bbb1\nSTUB-GAPS: 0\nSTUB-UNRESOLVED: 0\n"},
            {"number": 31, "headRefName": "feat/w6", "baseRefName": "feature/search", "isDraft": True},
            {"number": 32, "headRefName": "feat/w7", "baseRefName": "feature/search", "isDraft": True},
            {"number": 30, "headRefName": "feature/search", "baseRefName": "main", "isDraft": False},
            {"number": 40, "headRefName": "plan/W-9-x", "baseRefName": "feature/search", "isDraft": True},
            {"number": 41, "headRefName": "fix/mobile", "baseRefName": "main", "isDraft": False},
            {"number": 51, "headRefName": "feature/fk", "baseRefName": "feature/old", "isDraft": True},
            {"number": 50, "headRefName": "feature/fk", "baseRefName": "main", "isDraft": False},
        ]
        dossier("W-11", "held", "done", "feat/w11", 71, "flags")
        prs += [{"number": 71, "headRefName": "feat/w11", "baseRefName": "feature/flags", "isDraft": True, "labels": [{"name": "draft-hold"}]},
                {"number": 72, "headRefName": "feat/w12", "baseRefName": "feature/flags", "isDraft": False, "labels": [{"name": "draft-hold"}]}]
        dossier("W-12", "held-ready", "done", "feat/w12", 72, "flags")
        dossier("W-8", "fk", "done", "feature/fk", 51, None)
        dossier("W-10", "finished", "done", "feat/w10", 61, "done")
        due: list[dict] = []
        got = {c["number"]: c for c in plan(root, prs, dossiers(root), due)}
        check("a done dossier's draft PR into a stub becomes ready", got.get(12, {}).get("want_draft") is False)
        check("a done stacked layer becomes ready even though the layer below was a draft", got.get(22, {}).get("want_draft") is False)
        check("a building dossier's draft PR stays a draft", 32 not in got)
        check("a stub PR whose card still has a planned dossier goes back to draft",
              got.get(10, {}).get("want_draft") is True and "W-3" in got[10]["why"], str(got.get(10)))
        check("a due stub PR with a passing receipt on its head becomes ready",
              got.get(20, {}).get("want_draft") is False, str(got.get(20)))
        check("a stub PR whose card got a new planned dossier goes back to draft despite its receipt",
              got.get(10, {}).get("want_draft") is True, str(got.get(10)))
        check("a due stub PR whose receipt names an older head goes back to draft and is reported due",
              got.get(60, {}).get("want_draft") is True and sorted(d["number"] for d in due) == [50, 60], str(got.get(60)) + str(due))
        check("a stub PR with a building dossier on its tree goes back to draft",
              got.get(30, {}).get("want_draft") is True and "#32" in got[30]["why"], str(got.get(30)))
        check("a done dossier's draft PR with the draft-hold label stays a draft", 71 not in got, str(got.get(71)))
        check("a done dossier's ready PR with the draft-hold label goes back to draft",
              got.get(72, {}).get("want_draft") is True and "draft-hold" in got[72]["why"], str(got.get(72)))
        check("PRs no dossier owns are never touched", 40 not in got and 41 not in got)
        check("the done dossier's ready PR is left alone", 11 not in got)
        check("a review-only copy of a stub's PR is left alone", 51 not in got, str(got.get(51)))
        check("a stub PR without any receipt goes back to draft", got.get(50, {}).get("want_draft") is True, str(got.get(50)))
        json.dump(prs, open(os.path.join(tmp, "prs.json"), "w"))
        open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
        os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=tmp)
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            rc = run(root, True, False)
        calls = open(os.path.join(tmp, "calls.txt")).read().splitlines() if os.path.exists(os.path.join(tmp, "calls.txt")) else []
        check("--apply readies and un-readies through the git host",
              rc == 0 and sorted(calls) == sorted(["pr ready 12", "pr ready 22", "pr ready 21", "pr ready 31", "pr ready 20",
                                                   "pr ready 10 --undo", "pr ready 30 --undo", "pr ready 60 --undo", "pr ready 50 --undo",
                                                   "pr ready 72 --undo"]), str(calls))
        os.environ.pop("ASD_GH_BIN"); os.environ.pop("ASD_PROFILE")
    print(f"pr_draft_state selftest: {'ok' if not fails else f'{len(fails)} failure(s)'}")
    return 1 if fails else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    return run(os.path.abspath(a.root), a.apply, a.json)


if __name__ == "__main__":
    sys.exit(main())
