#!/usr/bin/env python3
"""Phase 5's package merges in one call: each implementer branch into X, in
`Depends on` order, with the `OWNED_PATHS` scope check before every merge.

Per package, in order:

    1  `git diff --name-only HEAD...<branch>` lists only paths inside the
       package's owned paths (a file, a directory, or a glob). A path outside
       them that matches an `--expected-hook-output GLOB` is accepted and listed;
       any other path stops the run BEFORE that merge, as a `TOUCHED_BEYOND`
       candidate: exit 2, the paths printed. Accepting or rejecting it, and
       fixing the package table, is Opus's ruling.
    2  `git merge --no-ff --no-edit <branch>`. A conflict stops the run: the
       conflicted paths are printed, the merge is aborted, exit 2. A conflict
       proves the package table was wrong; logging it and fixing
       `## Work packages` is Opus's.
    3  the merged package's build output (`target/`) is deleted at once (disk_guard.py `free_build_dirs`: nothing
       builds in that worktree again, and a refused or failed removal below must not keep 10 to 15 GB). The package's
       worktree is found from `--package-worktree PKG=PATH`, else from the worktree that has the branch checked out.
    4  with `--package-worktree PKG=PATH`, the merged package's worktree is
       removed through remove_worktree.py.

The autofix command (the `autofix:` line of the gates file: `--gates FILE`, else the dossier's newest `GATES:`
line, else `.discovery/analysis/gates-<ID>.txt`; without that line the profile's `gates.autofix`) formats the
owned files each merge brought in and amends that merge commit, hooks off (`AUTOFIX: n file(s) reformatted`).
A failing command or amend, or a HEAD that moved meanwhile, only warns.

Packages with no `--branch` (the test rows the authors already committed) are
skipped and listed. Earlier merges stay in place when a later one stops the run;
the evidence names the last merged package and the head.

Usage:
    python3 merge_packages.py --worktree X \\
        --dossier W-014 --branch P1=feat/w014-p1 --branch P2=feat/w014-p2 \\
        [--package-worktree P1=/path/to/p1] [--expected-hook-output 'docs/**/anchors.json'] \\
        [--gates FILE] [--log DOSSIER_FILE]

    --wave-args FILE   (a fix wave) the phase4-wave args file compose_payloads.py --crs wrote: each
        item `FIX-<PKG>` names the package, its branch, its worktree (removed after its merge) and its
        owned paths, which extend the package's row for the scope check (a fix package also owns the
        paths its change requests name and its proving test). Replaces the --branch list. An item whose
        root is X committed there already and is left out; a wave of such items alone has nothing to merge.

Exit codes and the evidence file: see driver_common.py. The driver is part of the
procedure, so it always runs.
"""

from __future__ import annotations

import fnmatch
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import driver_common as dc  # noqa: E402


def parse_package_table(text: str) -> list[dict]:
    """Rows of `## Work packages`: id (first token of the name), name, owned paths, depends-on ids."""
    m = re.search(r"^## Work packages\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        raise dc.Surprise("the dossier has no `## Work packages` section")
    rows = [{"id": r["id"], "name": r["label"], "owned": r["owned"], "depends": r["depends"]}
            for r in dc.parse_package_rows(m.group(1))]
    if not rows:
        raise dc.Surprise("`## Work packages` has no rows")
    return rows


def merge_order(rows: list[dict]) -> list[dict]:
    """Table order, with every package after the packages it depends on."""
    by_id = {r["id"]: r for r in rows}
    for r in rows:
        for dep in r["depends"]:
            if dep not in by_id:
                raise dc.Surprise(f"package {r['id']} depends on {dep}, which is not a row of the table")
    done: list[dict] = []
    seen: set[str] = set()
    pending = list(rows)
    while pending:
        ready = [r for r in pending if all(x in seen for x in r["depends"])]
        if not ready:
            raise dc.Surprise("`Depends on` has a cycle among: " + ", ".join(r["id"] for r in pending))
        nxt = ready[0]
        done.append(nxt)
        seen.add(nxt["id"])
        pending.remove(nxt)
    return done


def inside(path: str, owned: list[str]) -> bool:
    p = os.path.normpath(path)
    for o in owned:
        n = os.path.normpath(o)
        if p == n or p.startswith(n.rstrip("/") + "/") or fnmatch.fnmatch(p, o):
            return True
    return False


def amend_merge(wt: str, merge: str, files: list[str]) -> str | None:
    """Amend the merge commit `merge` with FILES, hooks off (the merge ran the repository's own; one here could
    add anything). The reason when it was not done."""
    try:
        if dc.git(wt, "rev-parse", "HEAD")[1].strip() != merge:
            return "HEAD moved while the formatter ran, the merge commit is not amended"
        if dc.git(wt, "diff", "--cached", "--quiet")[0] != 0:
            return "something else is staged, the merge commit is not amended"
        spec = [":(literal)" + f for f in files]
        rc, out = dc.git(wt, "add", "--", *spec, timeout=120)
        if rc == 0:
            rc, out = dc.git(wt, "-c", "core.hooksPath=/dev/null", "commit", "--amend", "--no-edit", timeout=120)
        if rc == 0:
            return None
        dc.git(wt, "reset", "-q", "HEAD", "--", *spec)
        return "the merge commit could not be amended: " + " ".join(dc.cap(out, 2))
    except dc.Surprise as err:
        return f"the merge commit could not be amended: {err}"


def autofix_merge(d: dc.Driver, wt: str, pid: str, command: str, owned: list[str]) -> None:
    """Format the owned files the merge commit at HEAD brought in and amend it. Never blocks the merge."""
    import gate_commit
    import restore_contract_docs
    import run_gates as rg

    lines: list[str] = []
    try:
        merge = dc.git(wt, "rev-parse", "HEAD")[1].strip()
        _, out = dc.git(wt, "diff", "--name-only", "--diff-filter=d", "-z", "--no-renames", "HEAD^1", "HEAD")
        files = [f for f in out.split("\0") if f and inside(f, owned)]
        dirty = rg.status_entries(wt)
        busy = [f for f in files if f in dirty]
        if busy:
            lines.append(f"AUTOFIX: warning: unstaged edits, not formatted: {', '.join(busy[:3])}")
        with restore_contract_docs.suspended(wt):
            before = {f: data for f in files if f not in dirty and (data := rg._file_bytes(wt, f)) is not None}
            changed, said, _ = rg.format_files(wt, command, list(before))
            after = {f: rg._file_bytes(wt, f) for f in changed}
            said += gate_commit.test_rewrites(wt, {f: before[f] for f in changed if gate_commit.TEST_PATH_RE.search(f)})
            refused = amend_merge(wt, merge, changed) if changed else None
            if refused:
                for f in changed:  # back to the merged bytes, unless someone else has taken the file meanwhile
                    if rg._file_bytes(wt, f) == after[f] and dc.git(wt, "diff", "--quiet", merge, "HEAD", "--",
                                                                    ":(literal)" + f)[0] == 0:
                        rg._put_file(wt, f, before[f])
                said = [x for x in said if "reformatted" not in x and "REWROTE" not in x]
                said.append("AUTOFIX: warning: " + refused)
            lines += said
    except (OSError, dc.Surprise, restore_contract_docs.SetupError) as err:
        lines.append(f"AUTOFIX: warning: not run: {err}")
    for line in lines:
        d.step(f"autofix {pid}", "ok", line)


def do_merges(d: dc.Driver, wt: str, order: list[dict], branches: dict, args, command: str | None = None) -> None:
    st = dc.require_clean(wt)
    d.facts.update({"x_branch": st["branch"], "head_before": st["head"]})
    merged: list[str] = []
    skipped: list[str] = []
    accepted_hook: dict[str, list[str]] = {}
    for r in order:
        pid = r["id"]
        br = branches.get(pid)
        if not br:
            skipped.append(pid)
            continue
        rc, _ = dc.git(wt, "rev-parse", "--verify", "-q", br + "^{commit}")
        if rc != 0:
            raise dc.Surprise(f"{pid}: branch {br} does not exist")
        rc, out = dc.git(wt, "diff", "--name-only", f"HEAD...{br}")
        if rc != 0:
            raise dc.Surprise(f"{pid}: git diff HEAD...{br} failed: {out.strip()[:120]}")
        files = [f for f in out.splitlines() if f.strip()]
        beyond = [f for f in files if not inside(f, r["owned"])]
        hook = [f for f in beyond if any(fnmatch.fnmatch(f, g) for g in args.expected_hook_output)]
        beyond = [f for f in beyond if f not in hook]
        if hook:
            accepted_hook[pid] = hook
        if beyond:
            d.facts["touched_beyond"] = {"package": pid, "paths": beyond[:30], "owned": r["owned"]}
            d.facts["merged_before_stop"] = merged
            raise dc.Surprise(
                f"{pid} ({br}) changes {len(beyond)} path(s) outside its OWNED_PATHS, not merged: "
                f"{', '.join(beyond[:6])}. TOUCHED_BEYOND is your ruling: accept (update the package table) or reject")
        _, before = dc.git(wt, "rev-parse", "HEAD")
        rc, out = dc.git(wt, "merge", "--no-ff", "--no-edit", br)
        if rc != 0:
            _, cf = dc.git(wt, "diff", "--name-only", "--diff-filter=U")
            paths = [p for p in cf.splitlines() if p.strip()]
            dc.git(wt, "merge", "--abort")
            d.facts["conflicted_paths"] = paths[:40]
            d.facts["merged_before_stop"] = merged
            raise dc.Surprise(
                f"{pid} ({br}) conflicts in {len(paths)} path(s): {', '.join(paths[:6]) or out.strip()[:120]}. "
                "Merge aborted. A conflict means the package table was wrong: resolve it, log it, fix ## Work packages")
        if command and dc.git(wt, "rev-parse", "HEAD")[1] != before:  # "Already up to date" made no commit
            autofix_merge(d, wt, pid, command, r["owned"])
        _, head = dc.git(wt, "rev-parse", "--short", "HEAD")
        merged.append(pid)
        d.step(f"merge {pid}", "ok", f"{br} -> {head.strip()} ({len(files)} file(s), all owned)")
    d.facts["merged"] = merged
    d.facts["skipped_no_branch"] = skipped
    d.facts["accepted_hook_outputs"] = accepted_hook
    _, head = dc.git(wt, "rev-parse", "HEAD")
    d.facts["head_after"] = head.strip()
    if skipped:
        d.step("skipped", "ok", "no --branch for: " + ", ".join(skipped))
    if accepted_hook:
        d.finding("hook-output paths accepted by --expected-hook-output (run the repo's checker over them): " +
                  "; ".join(f"{k}: {', '.join(v[:3])}" for k, v in accepted_hook.items()))


def branch_worktree(root: str, branch: str, x: str) -> str | None:
    """The worktree of `root`'s repository that has `branch` checked out, never X or the main checkout."""
    if not branch:
        return None
    rc, out = dc.git(root, "worktree", "list", "--porcelain")
    if rc != 0:
        return None
    path = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = line[9:]
        elif line == f"branch refs/heads/{branch}" and path:
            if os.path.realpath(path) not in (os.path.realpath(x), os.path.realpath(root)):
                return path
    return None


def run(d: dc.Driver, args) -> int:
    args.worktree = args.worktree or dc.toplevel(os.getcwd())   # run from X, the build worktree, it is the default
    if not args.worktree:
        raise dc.Surprise("--worktree is required: the working directory is not inside a git work tree")
    wt = os.path.abspath(args.worktree)
    notes: list[str] = []
    extra_owned: dict[str, list[str]] = {}
    if args.wave_args:
        import json
        with open(args.wave_args, encoding="utf-8") as fh:
            wave = json.load(fh)
        for it in (wave["items"] if isinstance(wave, dict) else wave):
            if os.path.realpath(it["root"]) == os.path.realpath(wt):
                continue  # its implementer committed in X: nothing to merge
            pid = str(it.get("label", "")).split("-", 1)[-1]
            args.branch.append(f"{pid}={it['branch']}")
            args.package_worktree.append(f"{pid}={it['root']}")
            # the merge takes the branch: commits on another one, or on a detached head, would go with the worktree
            if os.path.isdir(it["root"]):
                rc, shown = dc.git(it["root"], "branch", "--show-current")
                if rc != 0 or shown.strip() != it["branch"]:
                    raise dc.Surprise(f"{pid}: {it['root']} has {shown.strip() or 'no branch'} checked out, not {it['branch']}: "
                                      "nothing is merged; move its commits to that branch and run the call again")
            extra_owned[pid] = [os.path.relpath(o, it["root"]) for o in it.get("owned") or []]
        d.facts["wave_args"] = args.wave_args
        if not args.branch:
            dc.require_clean(wt)
            d.summary = "nothing to merge: every implementer of the wave committed in X"
            return 0
    if not args.branch:
        # no --branch: the staged implementer payloads (.agent-staging/payloads/*.md) name each package's branch
        found, notes = dc.derive_branches(wt)
        args.branch = [f"{pkg}={br}" for pkg, br in found.items()]
        if args.branch:
            d.facts["derived_branches"] = dict(found)
    if notes:
        d.facts["derive_notes"] = notes
    if not args.branch:
        raise dc.Surprise("at least one --branch PKG=BRANCH is required, and none could be derived from "
                          f"{os.path.join(wt, '.agent-staging', 'payloads')}" + (f" ({'; '.join(notes[:3])})" if notes else ""))
    dossier_file = dc.resolve_dossier(args.root, args.dossier, args.log, also=(wt,))
    if not os.path.isfile(dossier_file):
        raise dc.Surprise(f"dossier file not found: {dossier_file} (give --dossier or --log)")
    with open(dossier_file, encoding="utf-8") as fh:
        dossier_text = fh.read()
    rows = parse_package_table(dossier_text)
    for r in rows:
        r["owned"] = r["owned"] + extra_owned.get(r["id"], [])
    order = merge_order(rows)
    branches = {}
    for spec in args.branch:
        pid, _, br = spec.partition("=")
        if not br:
            raise dc.Surprise(f"--branch wants PKG=BRANCH, got {spec!r}")
        if pid not in {r["id"] for r in order}:
            if "derived_branches" in d.facts:
                d.facts.setdefault("derive_notes", []).append(f"{pid}: derived branch, not a row of ## Work packages, left out")
                continue
            raise dc.Surprise(f"--branch names {pid}, which is not a row of ## Work packages")
        branches[pid] = br
    d.facts["order"] = [r["id"] for r in order]
    import run_gates
    gates = args.gates or dc.dossier_gates_file(dossier_text, args.dossier, [wt, args.root])
    if args.gates and not os.path.isfile(args.gates):
        d.step("autofix", "skipped", f"no gates file at {args.gates}")
    do_merges(d, wt, order, branches, args, run_gates.autofix_line(gates, wt))
    import restore_contract_docs   # merged files come back without their comments
    try:
        restore_contract_docs.restore_like(wt, wt)
    except Exception as e:
        raise dc.Surprise(f"the contract comments could not be restored after the merge, commit nothing: {e}")
    import disk_guard
    asked = dict(spec.split("=", 1) for spec in args.package_worktree or [] if "=" in spec)
    freed = []
    for pid in d.facts["merged"]:
        path = asked.get(pid) or branch_worktree(args.root, branches.get(pid, ""), wt)
        if path and os.path.isdir(path) and disk_guard.free_build_dirs(args.root, [path], lambda _m: None):
            freed.append(pid)
    if freed:
        d.step("free build output", "ok", ", ".join(freed))
    removed = []
    for spec in args.package_worktree or []:
        pid, _, path = spec.partition("=")
        if pid not in d.facts["merged"]:
            continue
        rc, out = dc.script("remove_worktree.py", "--root", args.root, path, "--branch", cwd=args.root)
        if rc != 0:
            raise dc.Surprise(f"remove_worktree.py {path} exited {rc}: {' | '.join(dc.cap(out, 3))}")
        removed.append(pid)
    if removed:
        d.step("remove worktrees", "ok", ", ".join(removed))
    d.summary = f"merged {len(d.facts['merged'])} of {len(branches)} package branch(es) in Depends-on order: {', '.join(d.facts['merged'])}"
    return 1 if d.findings else 0


def build_parser(ap) -> None:
    ap.add_argument("--worktree", help="the build worktree X")
    ap.add_argument("--branch", action="append", default=[], metavar="PKG=BRANCH", help="a package's implementer branch (repeatable)")
    ap.add_argument("--package-worktree", action="append", default=[], metavar="PKG=PATH", help="remove this package's worktree after its merge")
    ap.add_argument("--wave-args", metavar="FILE", help="a fix wave's phase4-wave args: branches, worktrees and owned paths come from it")
    ap.add_argument("--gates", metavar="FILE",
                    help="gates file whose `autofix:` line formats the merged files (default: the dossier's `GATES:` line)")
    ap.add_argument("--expected-hook-output", action="append", default=[], metavar="GLOB", help="EXPECTED_HOOK_OUTPUTS glob accepted outside OWNED_PATHS")


def selftest() -> int:
    import tempfile

    c = dc.Checker("merge_packages")
    table = ("## Work packages\n\n| Package | Owned paths | Depends on |\n|---|---|---|\n"
             "| P2 reload | src/reload.py | P1 |\n| P1 flush | src/flush.py, src/flush/ | — |\n| UT unit | tests/test_a.py | — |\n\n## Acceptance criteria\n")
    rows = parse_package_table(table)
    c("table parses three rows", [r["id"] for r in rows] == ["P2", "P1", "UT"])
    alt = parse_package_table("## Work packages\n\n| package | ID | depends on | Owned |\n|---|---|---|---|\n"
                              "| reload guard | P2 | P1 | `src/reload.py` |\n| flush | P1 | \u2014 | src/flush.py, src/flush_util.py |\n")
    c("#589: a `package | ID | depends on | Owned` header parses to ids, paths and depends",
      [(r["id"], r["owned"], r["depends"]) for r in alt] == [("P2", ["src/reload.py"], ["P1"]), ("P1", ["src/flush.py", "src/flush_util.py"], [])])
    c("#589: that table merges in dependency order", [r["id"] for r in merge_order(alt)] == ["P1", "P2"])
    ids = [r["id"] for r in merge_order(rows)]
    c("depends-on order puts P1 before P2", ids.index("P1") < ids.index("P2"))
    try:
        merge_order([{"id": "A", "depends": ["B"], "owned": []}, {"id": "B", "depends": ["A"], "owned": []}])
        c("a cycle is a surprise", False)
    except dc.Surprise:
        c("a cycle is a surprise", True)
    c("inside: dir and file", inside("src/flush/a.py", ["src/flush/"]) and inside("src/flush.py", ["src/flush.py"]) and not inside("src/other.py", ["src/flush.py"]))

    with tempfile.TemporaryDirectory() as tmp:
        main = os.path.join(tmp, "main")
        dc.fixture_repo(main)
        dc.fixture_commit(main, "README", "r\n", "init")
        dc.fixture_write(main, ".discovery/dossiers/W-1.md", "---\nid: W-1\n---\n" + table + "\n## Build log\n")
        x = os.path.join(tmp, "x")
        dc.fixture_git(main, "worktree", "add", "-q", "-b", "feat/x", x)
        # branches forked from X's head
        dc.fixture_git(x, "branch", "pkg-p1")
        dc.fixture_git(x, "branch", "pkg-p2")
        dc.fixture_git(x, "branch", "pkg-p3")
        for br, rel, extra in (("pkg-p1", "src/flush.py", None), ("pkg-p2", "src/reload.py", "src/stray.py")):
            w = os.path.join(tmp, br)
            dc.fixture_git(main, "worktree", "add", "-q", w, br)
            dc.fixture_commit(w, rel, "x = 1\n", br)
            if extra:
                dc.fixture_commit(w, extra, "s = 1\n", br + " stray")
        env = {}
        base = ["--worktree", x, "--dossier", "W-1", "--root", main, "--branch", "P1=pkg-p1", "--branch", "P2=pkg-p2"]

        rc, out = dc.run_self("merge_packages.py", *base, env=env)
        c("it stops at the TOUCHED_BEYOND path before merging it", rc == 2 and "src/stray.py" in out and "TOUCHED_BEYOND" in out)
        c("a stop before the P2 merge leaves only P1 merged", os.path.isfile(os.path.join(x, "src", "flush.py")) and not os.path.isfile(os.path.join(x, "src", "reload.py")))
        rc, out = dc.run_self("merge_packages.py", *base, "--expected-hook-output", "src/stray.py", env=env)
        c("an expected hook output is accepted and listed, exit 1", rc == 1 and "hook-output" in out)
        c("both packages merged in X", os.path.isfile(os.path.join(x, "src", "flush.py")) and os.path.isfile(os.path.join(x, "src", "reload.py")))
        merges = dc.fixture_git(x, "log", "--merges", "--format=%s").strip().splitlines()
        c("merge order P1 then P2 in the log", len(merges) == 2 and "pkg-p1" in merges[1] and "pkg-p2" in merges[0])

        # a conflict: p3 edits a file P1 owns, X has also changed it
        w3 = os.path.join(tmp, "p3")
        dc.fixture_git(main, "worktree", "add", "-q", w3, "pkg-p3")
        dc.fixture_commit(w3, "src/flush.py", "x = 3\n", "p3 edit")
        dc.fixture_commit(x, "src/flush.py", "x = 4\n", "x edit")
        rows3 = ("## Work packages\n\n| Package | Owned paths | Depends on |\n|---|---|---|\n| P3 third | src/flush.py | — |\n\n## Build log\n")
        dc.fixture_write(main, ".discovery/dossiers/W-3-slug.md", "---\nid: W-3\n---\n" + rows3)
        before = dc.fixture_git(x, "rev-parse", "HEAD").strip()
        rc, out = dc.run_self("merge_packages.py", "--worktree", x, "--dossier", "W-3", "--root", main, "--branch", "P3=pkg-p3", env=env)
        c("a conflict exits 2, names the path, aborts", rc == 2 and "src/flush.py" in out and dc.worktree_state(x)["operation"] == [])
        rc, out = dc.run_self("merge_packages.py", "--dossier", "W-3", "--root", main, "--branch", "P3=pkg-p3", env=env, cwd=x)
        c("no --worktree: the working directory's git root is X ", rc == 2 and "src/flush.py" in out)
        rc, out = dc.run_self("merge_packages.py", "--dossier", "W-3", "--root", main, env=env, cwd=x)
        c("no --branch still names what is missing", rc == 2 and "--branch" in out)
        c("X unchanged after the aborted merge", dc.fixture_git(x, "rev-parse", "HEAD").strip() == before)
        rc, out = dc.run_self("merge_packages.py", "--worktree", x, "--dossier", "W-3", "--root", main, "--branch", "ZZ=pkg-p3", env=env)
        c("an unknown package is a surprise", rc == 2 and "not a row" in out)

        # derived from the run context: no --worktree, no --branch, no --root dossier (it lives in the worktree only)
        main2 = os.path.join(tmp, "main2")
        dc.fixture_repo(main2)
        dc.fixture_commit(main2, "README", "r\n", "init")
        x2 = os.path.join(tmp, "x2")
        dc.fixture_git(main2, "worktree", "add", "-q", "-b", "feat/w-4", x2)
        dc.fixture_git(x2, "branch", "pkg-q1")
        wq = os.path.join(tmp, "main2-W-4-P1")
        dc.fixture_git(main2, "worktree", "add", "-q", wq, "pkg-q1")
        dc.fixture_commit(wq, "src/flush.py", "x = 1\n", "q1")
        os.makedirs(os.path.join(wq, "target", "debug"))
        dc.fixture_write(x2, ".discovery/dossiers/W-4-slug.md", "---\nid: W-4\n---\n" + table + "\n## Build log\n")
        dc.fixture_write(x2, ".agent-staging/payloads/p1.md", "WORKTREE_DIR: " + x2 + "\nBRANCH: pkg-q1\nMODE: build\nPACKAGE: P1 flush\nOWNED_PATHS: src/flush.py\n")
        dc.fixture_write(x2, ".agent-staging/payloads/ut.md", "WORKTREE_DIR: " + x2 + "\nTEST_PATHS: tests/test_a.py\n")
        dc.fixture_write(x2, ".agent-staging/payloads/p9.md", "BRANCH: gone-branch\nMODE: build\nPACKAGE: P9 zzz\n")
        found, notes = dc.derive_branches(x2)
        c("derive_branches keeps the existing branch, drops the missing one with a note", found == {"P1": "pkg-q1"} and any("gone-branch" in n for n in notes))
        rc, out = dc.run_self("merge_packages.py", "--dossier", "W-4", "--root", main2, env={"ASD_DISK_IDLE_MIN": "0"}, cwd=x2)
        c("no --worktree, --branch or root dossier: all derived, merged", rc == 0 and os.path.isfile(os.path.join(x2, "src", "flush.py")))
        c("a merged package's build output goes at once, its worktree stays when no removal was asked",
          not os.path.isdir(os.path.join(wq, "target")) and os.path.isdir(wq))
        ev2 = os.path.join(main2, ".git", "asd-drivers", "driver-evidence", "W-4")
        import json
        data2 = json.load(open(os.path.join(ev2, os.listdir(ev2)[0])))
        c("the evidence records what was derived", data2["facts"].get("derived_branches") == {"P1": "pkg-q1"} and data2["facts"].get("derived_args"))
        dc.fixture_write(x2, ".agent-staging/payloads/p1b.md", "BRANCH: pkg-other\nMODE: build\nPACKAGE: P1 flush\n")
        dc.fixture_git(x2, "branch", "pkg-other")
        rc, out = dc.run_self("merge_packages.py", "--dossier", "W-4", "--root", main2, env=env, cwd=x2)
        c("two branches for one package are not derived, the error stays clear", rc == 2 and "--branch" in out and "2 branches" in out)

        # --wave-args (/fix-deferred): branches, worktrees and the extra owned paths come from the wave file
        import json
        main3 = os.path.join(tmp, "main3")
        dc.fixture_repo(main3)
        dc.fixture_commit(main3, "README", "r\n", "init")
        x3 = os.path.join(tmp, "x3")
        dc.fixture_git(main3, "worktree", "add", "-q", "-b", "fix/w-5-deferred", x3)
        dc.fixture_write(x3, ".discovery/dossiers/W-5-slug.md", "---\nid: W-5\n---\n" + table + "\n## Build log\n")
        items = []
        for pid, br, rel, extra in (("P1", "fix/w-5-deferred-p1", "src/flush.py", "tests/test_flush.py"),
                                    ("P2", "fix/w-5-deferred-p2", "src/reload.py", "tests/stray.py")):
            w = os.path.join(tmp, "main3-" + pid)
            dc.fixture_git(main3, "worktree", "add", "-q", "-b", br, w, "fix/w-5-deferred")
            dc.fixture_commit(w, rel, "x = 1\n", br)
            dc.fixture_commit(w, extra, "t = 1\n", br + " test")
            owned = [os.path.join(w, rel)] + ([os.path.join(w, extra)] if pid == "P1" else [])
            items.append({"label": "FIX-" + pid, "branch": br, "root": w, "owned": owned})
        wave_file = os.path.join(tmp, "wave.json")
        with open(wave_file, "w", encoding="utf-8") as fh:
            json.dump(items, fh)
        wa = ["--worktree", x3, "--dossier", "W-5", "--root", main3, "--wave-args", wave_file]
        rc, out = dc.run_self("merge_packages.py", *wa, env=env)
        c("--wave-args: a package touching a path the wave did not give it stops, nothing of it merged",
          rc == 2 and "tests/stray.py" in out and not os.path.isfile(os.path.join(x3, "src", "reload.py")))
        c("--wave-args: P1 merged first, with its proving test as an extra owned path",
          os.path.isfile(os.path.join(x3, "src", "flush.py")) and os.path.isfile(os.path.join(x3, "tests", "test_flush.py")))
        items[1]["owned"].append(os.path.join(tmp, "main3-P2", "tests/stray.py"))
        with open(wave_file, "w", encoding="utf-8") as fh:
            json.dump(items, fh)
        rc, out = dc.run_self("merge_packages.py", *wa, env=env)
        c("--wave-args: both merge once the wave owns the path, and both worktrees are removed",
          rc == 0 and os.path.isfile(os.path.join(x3, "src", "reload.py"))
          and not os.path.exists(os.path.join(tmp, "main3-P1")) and not os.path.exists(os.path.join(tmp, "main3-P2")))
        with open(wave_file, "w", encoding="utf-8") as fh:
            json.dump([{"label": "FIX-P1", "branch": "fix/w-5-deferred", "root": x3, "owned": []}], fh)
        rc, out = dc.run_self("merge_packages.py", *wa, env=env)
        c("--wave-args: a wave that ran in X alone has nothing to merge", rc == 0 and "nothing to merge" in out)
        w = os.path.join(tmp, "main3-P3")
        dc.fixture_git(main3, "worktree", "add", "-q", "-b", "fix/w-5-deferred-p3", w, "fix/w-5-deferred")
        dc.fixture_git(w, "checkout", "-q", "--detach")
        dc.fixture_commit(w, "src/flush.py", "x = 2\n", "a fix on a detached head")
        with open(wave_file, "w", encoding="utf-8") as fh:
            json.dump([{"label": "FIX-P1", "branch": "fix/w-5-deferred-p3", "root": w, "owned": []}], fh)
        rc, out = dc.run_self("merge_packages.py", *wa, env=env)
        c("--wave-args: a package worktree off its branch stops the merge and stays, so its commits are not dropped",
          rc == 2 and "no branch checked out" in out and os.path.isdir(w))

        # autofix: the owned files a merge brought in are formatted in the merge commit, nothing else
        main4 = os.path.join(tmp, "main4")
        dc.fixture_repo(main4)
        dc.fixture_commit(main4, "src/keep.py", "k = 1  \n", "init")
        x4 = os.path.join(tmp, "x4")
        dc.fixture_git(main4, "worktree", "add", "-q", "-b", "feat/w-6", x4)
        w = os.path.join(tmp, "main4-P1")
        dc.fixture_git(main4, "worktree", "add", "-q", "-b", "pkg-r1", w, "feat/w-6")
        dc.fixture_commit(w, "src/flush.py", "x = 1  \n", "r1")
        dc.fixture_commit(w, "gen/hook.txt", "g  \n", "r1 hook output")
        dc.fixture_write(main4, ".discovery/analysis/gates-W-6.txt",
                         "format: true\nautofix: sed -i.bak 's/ *$//' {files}; rm -f ./*/*.bak\n")
        dc.fixture_write(main4, ".discovery/dossiers/W-6-slug.md", "---\nid: W-6\n---\n" + table
                         + "\n## Build log\n- GATES: .discovery/analysis/gates-W-6.txt \u2014 1 gates\n")
        rc, out = dc.run_self("merge_packages.py", "--worktree", x4, "--dossier", "W-6", "--root", main4,
                              "--branch", "P1=pkg-r1", "--expected-hook-output", "gen/*", env=env)
        c("autofix: the merged owned file is formatted, one AUTOFIX line",
          rc == 1 and "AUTOFIX: 1 file(s) reformatted" in out and dc.fixture_git(x4, "show", "HEAD:src/flush.py") == "x = 1\n")
        c("autofix: files outside the owned paths, or not merged, stay as they are",
          dc.fixture_git(x4, "show", "HEAD:gen/hook.txt") == "g  \n" and dc.fixture_git(x4, "show", "HEAD:src/keep.py") == "k = 1  \n")
        c("autofix: still one merge commit with both parents, a clean tree",
          len(dc.fixture_git(x4, "rev-list", "--merges", "HEAD").split()) == 1
          and len(dc.fixture_git(x4, "rev-list", "--parents", "-1", "HEAD").split()) == 3
          and not dc.fixture_git(x4, "status", "--porcelain").strip())

        # autofix: a commit that lands while the formatter runs is never amended; a hook never runs on the amend
        def one_merge(name: str, line: str, hook: str = "") -> tuple[str, str]:
            main = os.path.join(tmp, name)
            dc.fixture_repo(main)
            dc.fixture_commit(main, "README", "r\n", "init")
            x = os.path.join(tmp, name + "-x")
            dc.fixture_git(main, "worktree", "add", "-q", "-b", "feat/w-7", x)
            w = os.path.join(tmp, name + "-P1")
            dc.fixture_git(main, "worktree", "add", "-q", "-b", "pkg-s1", w, "feat/w-7")
            dc.fixture_commit(w, "src/flush.py", "x = 1  \n", "s1")
            dc.fixture_write(main, ".discovery/analysis/gates-W-7.txt", "format: true\nautofix: " + line + "\n")
            dc.fixture_write(main, ".discovery/dossiers/W-7-slug.md", "---\nid: W-7\n---\n" + table + "\n## Build log\n")
            if hook:
                path = os.path.join(main, ".git", "hooks", "pre-commit")
                dc.fixture_write(main, os.path.relpath(path, main), hook)
                os.chmod(path, 0o755)
                dc.fixture_write(x, "theirs.txt", "untracked\n")
            _, out = dc.run_self("merge_packages.py", "--worktree", x, "--dossier", "W-7", "--root", main,
                                 "--branch", "P1=pkg-s1", env=env)
            return x, out

        strip = "sed -i.bak 's/ *$//' {files}; rm -f ./*/*.bak"
        x, out = one_merge("main5", strip + "; git commit -q --allow-empty -m other")
        c("autofix: HEAD moved, no amend, a warning, no `reformatted`, the files as merged",
          "HEAD moved" in out and "reformatted" not in out and dc.fixture_git(x, "log", "-1", "--format=%s") == "other\n"
          and dc.fixture_git(x, "show", "HEAD~1:src/flush.py") == "x = 1  \n"
          and not dc.fixture_git(x, "status", "--porcelain").strip())
        x, out = one_merge("main6", strip, "#!/bin/sh\ngit add -A\n")
        c("autofix: the amend runs no hook, so an untracked file stays out of the merge commit",
          "AUTOFIX: 1 file(s)" in out and "theirs.txt" not in dc.fixture_git(x, "show", "--name-only", "--format=", "HEAD", "-m")
          and dc.fixture_git(x, "status", "--porcelain").strip() == "?? theirs.txt")
    return c.report()


if __name__ == "__main__":
    sys.exit(dc.drive("merge_packages", None, build_parser, run, selftest, derive=("worktree", "dossier")))
