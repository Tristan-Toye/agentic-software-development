#!/usr/bin/env python3
"""Open /fix-deferred's stacked pull request and settle the records, in one call.

`/fix-deferred` Step 6 is mechanical: push, link the stack, set title and body, close each item
in the record, log, remove the worktree. This script does all of it from the facts
fix_deferred_prep.py saved (`R/.discovery/deferred/<ID>.fix.json`) and the inputs below.

# Usage

    fix_deferred_pr.py --root R --dossier W-117
        [--fixed D-1=<sha>,D-2=<sha>]      # default: every direct item, at the branch head
        [--test 'D-1=tests/test_a.py::test_retry'] ...   # each fixed item's proving test
        [--to-dossier D-3,D-4]             # items ruled their own dossier (/plan runs them)
        [--dropped D-5]                    # items ruled wontfix
        [--suite 'stub mode: 14 passed; CI green'] [--gates 'gates: 6 passed']
        [--record-only]                    # nothing fixed in code: land the record through its own docs/ PR
        [--dry-run]
    fix_deferred_pr.py --selftest

In order:

1. Refuses a worktree with uncommitted tracked changes or a branch with no commit over its base.
2. `git push -u origin fix/<ID>-deferred` from the worktree. Under the profile's `contract_docs:
   strip_before_push` it is refused first while the branch head still adds a contract doc comment
   (`strip_contract_docs.push_refusal`): strip, commit, run again.
3. Dossier pull request still open: `gh stack link --open --base <the dossier PR's base>
   <dossier PR number> fix/<ID>-deferred` (always with --base: without it the dossier's PR would
   move to the default branch). Merged or no pull request: `gh pr create --base <base> --head
   fix/<ID>-deferred`.
4. `gh pr edit` sets the title `fix(<ID>): deferred issues D-...` and the body: one row per item
   (D-ID, kind, title, `fixed (<sha>)` or `-> dossier (/plan <ID> D-n)`), each fixed item's
   proving test, the gates and suite summary.
5. `build_records.py deferred set` for every item (`fixed` with the sha, `dossier`, `wontfix`) on the
   record in the worktree (never the main checkout's), `DEFERRED-FIXED: D-n <sha>` and `DEFERRED-FIX: PR <url> — fixed <n>, to dossier <m>` lines in
   the build log, committed and pushed.
6. `remove_worktree.py --root R <worktree> --save`.

`--record-only` is for a run that fixed nothing in code: every selected item is only `wontfix`,
routed to `dossier`, or found already fixed (`--fixed D-n=<note>`, the note names where). There is
no code PR to carry the record, and the old `fix/<ID>-deferred` branch may belong to a merged PR,
so nothing would ever push its commit. The script instead cuts `docs/<ID>-deferred-record` (a
`-2`, `-3` suffix when taken) fresh from `origin/<base>` in a worktree of its own, copies in the
record, sets each item, adds the run's `DEFERRED-*` build log lines plus `DEFERRED-FIX: record
only`, commits only `.discovery/`, pushes, opens `gh pr create --base <base> --head <that branch>`
and removes both worktrees. A run that fixed anything in code never uses it. Without the flag, a
run with no `--fixed` item is refused.

`--dry-run` prints the title, the body and every command, and changes nothing (nothing is
pushed, set or removed). Exit codes: 0 done; 1 a step failed (it names the step; a re-run
repeats only what is idempotent: push, link, edit); 2 unusable input. No third-party imports.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_records  # noqa: E402
import dossier_edit  # noqa: E402
import fix_deferred_prep as prep  # noqa: E402


class Failed(Exception):
    pass


def pairs(spec: str | None) -> dict[str, str]:
    out = {}
    for part in [p for p in (spec or "").split(",") if p.strip()]:
        k, sep, v = part.partition("=")
        out[k.strip()] = v.strip() if sep else ""
    return out


def ids(spec: str | None) -> list[str]:
    return [x.strip() for x in (spec or "").split(",") if x.strip()]


def title_for(did: str, order: list[str]) -> str:
    return f"fix({did}): deferred issues {', '.join(order)}"


def body_for(did: str, rows: list[tuple[str, str, str, str]], tests: dict[str, str], gates: str, suite: str) -> str:
    out = [f"Fixes the deferred issues of {did} in one stacked pull request.\n",
           "| Item | Kind | Title | Result |", "|---|---|---|---|"]
    out += [f"| {a} | {b} | {c.replace('|', '/')} | {d} |" for a, b, c, d in rows]
    out += ["", "## Proving tests", ""]
    out += [f"- {k}: `{v}`" for k, v in tests.items()] or ["- none recorded"]
    out += ["", "## Gates and suite", "", gates or "gates: not stated", suite or "suite: not stated", ""]
    return "\n".join(out)


def sh(cmd: list[str], cwd: str, step: str) -> str:
    rc, out = prep.run(cmd, cwd=cwd)
    if rc != 0:
        raise Failed(f"{step}: {prep.one_line(' '.join(cmd), 120)} -> {prep.one_line(out, 300)}")
    return out


def free_branch(root: str, base_name: str) -> str:
    name, n = base_name, 1
    while (prep.git(root, "rev-parse", "--verify", "-q", f"refs/heads/{name}")[0] == 0
           or prep.git(root, "ls-remote", "--heads", "origin", name)[1].strip()):
        n += 1
        name = f"{base_name}-{n}"
    return name


def record_only(args, st: dict, byid: dict, say) -> int:
    """No code fix: the record change lands through a small docs/<ID>-deferred-record PR cut from the base."""
    root, did, wt, base = os.path.abspath(args.root), args.dossier, st["worktree"], st["base"]
    fixed, to_dossier, dropped = pairs(args.fixed), ids(args.to_dossier), ids(args.dropped)
    if not (fixed or to_dossier or dropped):
        say("fix_deferred_pr: REFUSED — no item to report: nothing fixed, nothing routed")
        return 2
    title = f"docs({did}): deferred record " + ", ".join(sorted([*fixed, *to_dossier, *dropped], key=lambda x: int(x[2:])))
    rows = [(k, byid[k].get("kind") or "-", byid[k].get("title") or prep.one_line(byid[k].get("evidence"), 80), r)
            for k, r in [*((k, f"already fixed ({v or 'no code change'})") for k, v in fixed.items()),
                         *((k, f"→ dossier (/plan {did} {k})") for k in to_dossier),
                         *((k, "dropped (won't fix)") for k in dropped)]]
    body = "\n".join([f"The deferred record of {did}: no code changed, so no fix PR; this one lands the record only.\n",
                      "| Item | Kind | Title | Result |", "|---|---|---|---|",
                      *[f"| {a} | {b} | {c.replace('|', '/')} | {d} |" for a, b, c, d in rows], ""])
    branch = free_branch(root, f"docs/{did}-deferred-record")
    rwt = os.path.join(os.path.dirname(os.path.realpath(root)), f"{os.path.basename(os.path.realpath(root))}-{did}-deferred-record")
    if args.dry_run:
        say("DRY-RUN: nothing is pushed, opened or removed")
        say(f"TITLE: {title}\nBODY:\n{body}")
        say(f"branch: {branch} from origin/{base} in {rwt}")
        say(f"pr: gh pr create --base {base} --head {branch}")
        say(f"remove: remove_worktree.py --root {root} {wt} {rwt} --save")
        return 0
    step = "check"
    try:
        if os.path.exists(rwt):
            raise Failed(f"check: {rwt} exists: a record PR run left it; remove it first")
        step = "worktree"
        sh(["git", "-C", root, "fetch", "-q", "origin", base], root, step)
        sh(["git", "-C", root, "worktree", "add", "-q", "-b", branch, rwt, f"origin/{base}"], root, step)
        step = "records"
        src = prep.read_record_path(root, wt if os.path.isdir(wt) else None, did)
        dst = build_records.record_path(os.path.join(rwt, ".discovery"), "deferred", did)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        log = []
        for k, note in fixed.items():
            build_records.deferred_set(dst, k, "fixed", note or "already fixed")
            log.append(f"- DEFERRED-FIXED: {k} {note or 'already fixed'}")
        for k in to_dossier:
            build_records.deferred_set(dst, k, "dossier", None)
        for k in dropped:
            build_records.deferred_set(dst, k, "wontfix", None)
        old = prep.find_dossier(wt, did) if os.path.isdir(wt) else None
        new = prep.find_dossier(rwt, did)
        if not new:
            raise Failed(f"records: origin/{base} holds no dossier {did}-*.md to log in")
        lines = []
        if old:
            lines = [l.rstrip() for l in open(old, encoding="utf-8").read().splitlines() if l.startswith("- DEFERRED-")]
        log.append(f"- DEFERRED-FIX: record only, no code change — fixed {len(fixed)}, to dossier {len(to_dossier)}, dropped {len(dropped)}")
        say(dossier_edit.log_or_say(new, lines + log))
        okc, why = prep.commit_log(rwt, did, "deferred record", args.sign)
        if not okc:
            raise Failed(f"records: the commit was refused (hooks are never bypassed) — {why}; the files stay in {rwt}")
        if prep.git(rwt, "rev-list", "--count", f"origin/{base}..HEAD")[1].strip() in ("", "0"):
            raise Failed(f"records: the record already matches origin/{base}; nothing to land")
        step = "push"
        sh(["git", "-C", rwt, "push", "-q", "-u", "origin", branch], rwt, step)
        step = "pr"
        out = sh(["gh", "pr", "create", "--base", base, "--head", branch, "--title", title, "--body", body], rwt, step)
        say(f"PR: {out.strip().splitlines()[-1] if out.strip() else '(no url printed)'}")
        step = "remove"
        sh([sys.executable, os.path.join(HERE, "remove_worktree.py"), "--root", root, rwt, "--save"], root, step)
        if os.path.isdir(wt):
            sh([sys.executable, os.path.join(HERE, "remove_worktree.py"), "--root", root, wt, "--save"], root, step)
        say(f"DONE: record only on {branch}; fixed {len(fixed)}, to dossier {len(to_dossier)}, dropped {len(dropped)}; worktrees removed")
    except (Failed, build_records.Refused) as err:
        say(f"fix_deferred_pr: FAILED at {step} — {err}")
        return 1
    return 0


def execute(args, say=print) -> int:
    root = os.path.abspath(args.root)
    did = args.dossier
    try:
        with open(prep.state_path(root, did), encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        say(f"fix_deferred_pr: REFUSED — no {prep.state_path(root, did)}: run fix_deferred_prep.py first")
        return 2
    wt, branch = st["worktree"], st["branch"]
    path = prep.read_record_path(root, wt, did)
    byid = {i["id"]: i for i in build_records.load(path, {"items": [], "sources": []})["items"]}
    to_dossier, dropped = ids(args.to_dossier), ids(args.dropped)
    unknown = [x for x in to_dossier + dropped + list(pairs(args.fixed)) if x not in byid]
    if unknown:
        say(f"fix_deferred_pr: REFUSED — {', '.join(unknown)} is not in the record")
        return 2
    if getattr(args, "record_only", False):
        return record_only(args, st, byid, say)
    head = prep.git(wt, "rev-parse", "--short=10", "HEAD")[1] if os.path.isdir(wt) else "HEAD"
    fixed = pairs(args.fixed) or {i: "" for i in st.get("direct", []) if i not in to_dossier + dropped}
    fixed = {k: (v or head) for k, v in fixed.items()}
    if not fixed and not to_dossier and not dropped:
        say("fix_deferred_pr: REFUSED — no item to report: nothing fixed, nothing routed")
        return 2
    if not fixed:
        say("fix_deferred_pr: REFUSED — nothing was fixed in code: rerun with --record-only, so the record lands "
            "through its own docs/ PR instead of a commit on a branch that may be merged")
        return 2
    tests = dict(t.split("=", 1) for t in (args.test or []) if "=" in t)
    rows = []
    for k in sorted(fixed, key=lambda x: int(x[2:])):
        rows.append((k, byid[k].get("kind") or "-", byid[k].get("title") or prep.one_line(byid[k].get("evidence"), 80), f"fixed ({fixed[k]})"))
    for k in to_dossier:
        rows.append((k, byid[k].get("kind") or "-", byid[k].get("title") or prep.one_line(byid[k].get("evidence"), 80), f"→ dossier (/plan {did} {k})"))
    for k in dropped:
        rows.append((k, byid[k].get("kind") or "-", byid[k].get("title") or prep.one_line(byid[k].get("evidence"), 80), "dropped (won't fix)"))
    title = title_for(did, [r[0] for r in rows])
    body = body_for(did, rows, tests, args.gates, args.suite)
    link = (["gh", "stack", "link", "--open", "--base", st["stack_base"], str(st["dossier_pr"])]
            + ([str(st["tests_pr"])] if st.get("tests_pr") else []) + [branch]
            if st["kind"] == "open"
            else ["gh", "pr", "create", "--base", st["base"], "--head", branch, "--title", title, "--body", body])
    if args.dry_run:
        say("DRY-RUN: nothing is pushed, linked, set or removed")
        say(f"TITLE: {title}\nBODY:\n{body}")
        say(f"push: git -C {wt} push -u origin {branch}")
        say("link: " + " ".join(link[:7] if st["kind"] != "open" else link))
        for k, sha in fixed.items():
            say(f"record: {k} -> fixed ({sha})")
        for k in to_dossier:
            say(f"record: {k} -> dossier")
        for k in dropped:
            say(f"record: {k} -> wontfix")
        say(f"remove: remove_worktree.py --root {root} {wt} --save")
        return 0
    step = "check"
    try:
        if prep.git(wt, "status", "--porcelain", "--untracked-files=no")[1].strip():
            raise Failed(f"check: {wt} has uncommitted tracked changes; commit or revert them first")
        base_ref = f"origin/{st['base']}"
        if prep.git(wt, "rev-list", "--count", f"{base_ref}..HEAD")[1].strip() in ("", "0"):
            raise Failed(f"check: {branch} has no commit over {base_ref}")
        step = "push"
        import strip_contract_docs
        refused = strip_contract_docs.push_refusal(wt)
        if refused:
            raise Failed(f"push: {refused}")
        sh(["git", "-C", wt, "push", "-q", "-u", "origin", branch], wt, step)
        step = "link"
        out = sh(link, wt, step)
        step = "edit"
        url = sh(["gh", "pr", "view", branch, "--json", "url", "-q", ".url"], wt, step).strip()
        sh(["gh", "pr", "edit", url, "--title", title, "--body", body], wt, step)
        say(f"PR: {url}")
        step = "records"
        wt_dossier = prep.find_dossier(wt, did) or st["dossier"]
        log = []
        wpath = prep.wt_record(root, wt, did)   # the main checkout is never edited: the record changes in the worktree
        for k, sha in fixed.items():
            build_records.deferred_set(wpath, k, "fixed", sha)
            log += [f"- DEFERRED-FIXED: {k} {sha}"]
        for k in to_dossier:
            build_records.deferred_set(wpath, k, "dossier", None)
        for k in dropped:
            build_records.deferred_set(wpath, k, "wontfix", None)
        log.append(f"- DEFERRED-FIX: PR {url} — fixed {len(fixed)}, to dossier {len(to_dossier)}")
        say(dossier_edit.log_or_say(wt_dossier, log))
        okc, why = prep.commit_log(wt, did, "deferred fix log", args.sign)
        if not okc:
            # Never bypass a hook: the PR is open and the records are set; only the log lines are uncommitted.
            say(f"fix_deferred_pr: LOG-COMMIT REFUSED — {why}\n  the lines stay uncommitted in {wt}, which is kept; "
                f"report it to the owner (the PR {url} is open and complete without them)")
            return 1
        sh(["git", "-C", wt, "push", "-q", "origin", branch], wt, "push")
        step = "remove"
        sh([sys.executable, os.path.join(HERE, "remove_worktree.py"), "--root", root, wt, "--save"], root, step)
        say(f"DONE: fixed {len(fixed)}, to dossier {len(to_dossier)}, dropped {len(dropped)}; worktree removed")
    except (Failed, build_records.Refused) as err:
        say(f"fix_deferred_pr: FAILED at {step} — {err}")
        return 1
    return 0


# -- selftest ---------------------------------------------------------------

def selftest() -> int:
    ok = True

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        ok = ok and cond

    check("title lists the items", title_for("W-9", ["D-1", "D-2"]) == "fix(W-9): deferred issues D-1, D-2")
    body = body_for("W-9", [("D-1", "bug", "t", "fixed (abc)"), ("D-2", "-", "u", "→ dossier (/plan W-9 D-2)")],
                    {"D-1": "tests/t.py::a"}, "gates: 3 passed", "suite: ci green")
    check("body has a row per item, the proving test and the summary",
          "| D-1 | bug | t | fixed (abc) |" in body and "→ dossier (/plan W-9 D-2)" in body
          and "D-1: `tests/t.py::a`" in body and "gates: 3 passed" in body and "suite: ci green" in body, body)
    check("pairs parses D-n=sha lists", pairs("D-1=abc, D-2=def") == {"D-1": "abc", "D-2": "def"})

    import contextlib
    import io
    with tempfile.TemporaryDirectory() as tmp:
        # a fixture repo with a prepared state, driven through prep's own selftest layout
        def sh(cwd, *a):
            return subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True, check=True).stdout.strip()
        origin, main = os.path.join(tmp, "origin.git"), os.path.join(tmp, "repo")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "stub", origin], check=True)
        subprocess.run(["git", "clone", "-q", origin, main], check=True, capture_output=True)
        for k, v in (("user.email", "t@example.invalid"), ("user.name", "t")):
            sh(main, "config", k, v)
        sh(main, "config", "commit.gpgsign", "false")
        os.makedirs(os.path.join(main, ".discovery", "dossiers"))
        with open(os.path.join(main, ".discovery", "dossiers", "W-9-x.md"), "w") as fh:
            fh.write("---\nid: W-9\nbranch: feat/W-9\npr: null\n---\n\n## Build log\n\n- start\n")
        with open(os.path.join(main, "a.py"), "w") as fh:
            fh.write("x = 1\n")
        sh(main, "checkout", "-q", "-b", "stub")
        sh(main, "add", "-A")
        sh(main, "commit", "-q", "-m", "init")
        sh(main, "push", "-q", "origin", "stub")
        rec = build_records.record_path(os.path.join(main, ".discovery"), "deferred", "W-9")
        items = [{"id": f"D-{n}", "evidence": f"a.py:1 issue {n}", "fix": "f", "boundary": "none", "blast_radius": "x",
                  "state": "fixing", "kind": "bug", "title": f"issue {n}"} for n in (1, 2, 3)]
        build_records.atomic_write(rec, json.dumps({"items": items, "sources": ["s"]}))
        wt, kind, fork = prep.ensure_branch(main, "W-9", "stub")
        with open(os.path.join(wt, "a.py"), "w") as fh:
            fh.write("x = 2\n")
        sh(wt, "commit", "-q", "-am", "fix D-1")
        st = {"id": "W-9", "root": main, "worktree": wt, "branch": "fix/W-9-deferred", "base": "stub", "kind": "none",
              "stack_base": "stub", "dossier_pr": None, "fork": fork, "dossier": os.path.join(wt, ".discovery", "dossiers", "W-9-x.md"),
              "direct": ["D-1"], "asked": {}}
        with open(prep.state_path(main, "W-9"), "w") as fh:
            json.dump(st, fh)
        rec_before = open(rec, "rb").read()
        ns = argparse.Namespace(root=main, dossier="W-9", fixed=None, test=["D-1=tests/a.py::t"], to_dossier="D-2",
                                dropped="D-3", suite="suite: ok", gates="gates: ok", dry_run=True, sign=False)
        buf = io.StringIO()
        rc = execute(ns, say=lambda s: buf.write(s + "\n"))
        text = buf.getvalue()
        check("dry-run prints title, rows and the commands, exit 0",
              rc == 0 and "TITLE: fix(W-9): deferred issues D-1, D-2, D-3" in text and "| D-2 | bug | issue 2 | → dossier (/plan W-9 D-2) |" in text
              and "gh pr create --base stub" in text and "remove_worktree.py" in text, text)
        check("dry-run changes nothing: the record, the remote and the worktree stay",
              json.load(open(rec))["items"][0]["state"] == "fixing" and os.path.isdir(wt)
              and prep.git(main, "ls-remote", "--heads", "origin", "fix/W-9-deferred")[1] == "")
        # a fake gh on PATH: pushes are real (local origin), gh calls are recorded
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        calls = os.path.join(tmp, "gh.calls")
        with open(os.path.join(bindir, "gh"), "w") as fh:
            fh.write(f"#!/bin/sh\necho \"$@\" >> {calls}\ncase \"$*\" in *\"pr view\"*) echo https://github.com/o/r/pull/12;; esac\n")
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = bindir + os.pathsep + old
        try:
            ns.dry_run = False
            buf = io.StringIO()
            rc = execute(ns, say=lambda s: buf.write(s + "\n"))
        finally:
            os.environ["PATH"] = old
        text = buf.getvalue()
        gh = open(calls).read()
        pushed = json.loads(prep.git(main, "show", "origin/fix/W-9-deferred:.discovery/deferred/W-9.yaml")[1] or "{}")
        recd = {i["id"]: i for i in pushed.get("items", [])}
        check("a real run pushes, creates the PR, sets the body, closes the records and removes the worktree",
              rc == 0 and "pr create --base stub --head fix/W-9-deferred" in gh and "pr edit https://github.com/o/r/pull/12" in gh
              and recd["D-1"]["state"] == "fixed" and recd["D-2"]["state"] == "dossier" and recd["D-3"]["state"] == "wontfix"
              and not os.path.exists(wt) and prep.git(main, "ls-remote", "--heads", "origin", "fix/W-9-deferred")[1] != "", text + gh)
        check("the main checkout's record is byte-identical to before; the new states live on the pushed branch",
              open(rec, "rb").read() == rec_before and json.load(open(rec))["items"][0]["state"] == "fixing"
              and recd.get("D-1", {}).get("state") == "fixed", str(recd))
        check("the record commit carries no <ID>.fix.json run state",
              "fix.json" not in prep.git(main, "ls-tree", "-r", "--name-only", "origin/fix/W-9-deferred")[1])
        check("the pushed branch carries the build log lines",
              "DEFERRED-FIX: PR https://github.com/o/r/pull/12 — fixed 1, to dossier 1" in
              prep.git(main, "show", "origin/fix/W-9-deferred:.discovery/dossiers/W-9-x.md")[1])
        stack = dict(st, kind="open", stack_base="stub", dossier_pr=7)
        ns2 = argparse.Namespace(root=main, dossier="W-9", fixed="D-1=abc", test=[], to_dossier=None, dropped=None,
                                 suite="", gates="", dry_run=True, sign=False)
        with open(prep.state_path(main, "W-9"), "w") as fh:
            json.dump(stack, fh)
        buf = io.StringIO()
        execute(ns2, say=lambda s: buf.write(s + "\n"))
        with open(prep.state_path(main, "W-9"), "w") as fh:
            json.dump(dict(stack, tests_pr=8), fh)
        buf2 = io.StringIO()
        execute(ns2, say=lambda s: buf2.write(s + "\n"))
        check("a stacked tests PR sits between the functional PR and the fix branch", "gh stack link --open --base stub 7 8 fix/W-9-deferred" in buf2.getvalue(), buf2.getvalue())
        with open(prep.state_path(main, "W-9"), "w") as fh:
            json.dump(stack, fh)
        check("an open dossier PR links the stack with --base", "gh stack link --open --base stub 7 fix/W-9-deferred" in buf.getvalue(), buf.getvalue())
        # record-only: the old fix branch is stale (its PR merged); the record lands on a fresh docs/ branch from the base
        with open(prep.state_path(main, "W-9"), "w") as fh:
            json.dump(dict(st, kind="merged", direct=[]), fh)
        wt2, _, _ = prep.ensure_branch(main, "W-9", "stub")
        build_records.deferred_set(prep.wt_record(main, wt2, "W-9"), "D-2", "wontfix", "out of scope")
        dos2 = os.path.join(wt2, ".discovery", "dossiers", "W-9-x.md")
        dossier_edit.log_or_say(dos2, ["- DEFERRED-TRIAGE: D-2 → wontfix — out of scope"])
        prep.commit_log(wt2, "W-9", "deferred triage log")
        ns3 = argparse.Namespace(root=main, dossier="W-9", fixed="D-1=already on stub", test=[], to_dossier="D-2", dropped="D-3",
                                 suite="", gates="", dry_run=False, sign=False, record_only=True)
        open(calls, "w").close()
        os.environ["PATH"] = bindir + os.pathsep + old
        try:
            buf = io.StringIO()
            rc = execute(ns3, say=lambda s: buf.write(s + "\n"))
            plain = argparse.Namespace(**dict(vars(ns3), record_only=False, fixed=None, dry_run=True))
            buf2 = io.StringIO()
            rc2 = execute(plain, say=lambda s: buf2.write(s + "\n"))
        finally:
            os.environ["PATH"] = old
        gh = open(calls).read()
        ref = "origin/docs/W-9-deferred-record"
        rrec = {i["id"]: i for i in json.loads(prep.git(main, "show", f"{ref}:.discovery/deferred/W-9.yaml")[1])["items"]}
        files = prep.git(main, "diff", "--name-only", "origin/stub", ref)[1].split()
        check("record-only opens a docs/ PR against the base, with only .discovery changes",
              rc == 0 and "pr create --base stub --head docs/W-9-deferred-record" in gh
              and files and all(f.startswith(".discovery/") for f in files) and "fix.json" not in " ".join(files), buf.getvalue() + gh + str(files))
        check("record-only sets every item's state on the new branch and logs it",
              rrec["D-1"]["state"] == "fixed" and rrec["D-2"]["state"] == "dossier" and rrec["D-3"]["state"] == "wontfix"
              and "DEFERRED-FIX: record only" in prep.git(main, "show", f"{ref}:.discovery/dossiers/W-9-x.md")[1], str(rrec))
        check("record-only removes both worktrees and never pushes the old fix branch again",
              not os.path.exists(wt2) and not os.path.exists(os.path.join(tmp, "repo-W-9-deferred-record"))
              and "--head fix/" not in gh and "docs/" in prep.git(main, "ls-remote", "--heads", "origin", "docs/W-9-deferred-record")[1])
        check("without --record-only a run with no fixed item is refused", rc2 == 2 and "--record-only" in buf2.getvalue(), buf2.getvalue())
    print("selftest:", "ok" if ok else "FAILED")
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--root")
    ap.add_argument("--dossier")
    ap.add_argument("--fixed", help="D-1=<sha>,D-2=<sha> (default: every direct item at the branch head)")
    ap.add_argument("--test", action="append", metavar="D-n=TEST", help="a fixed item's proving test; repeatable")
    ap.add_argument("--to-dossier", help="D-3,D-4: items ruled their own dossier")
    ap.add_argument("--dropped", help="D-5: items ruled wontfix")
    ap.add_argument("--suite", default="")
    ap.add_argument("--gates", default="")
    ap.add_argument("--sign", action="store_true", help="sign the log commit (also on when commit.gpgsign is true)")
    ap.add_argument("--record-only", action="store_true", help="nothing fixed in code: land the record through a docs/<ID>-deferred-record PR")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.dossier:
        ap.error("--root and --dossier are required unless --selftest")
    return execute(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
