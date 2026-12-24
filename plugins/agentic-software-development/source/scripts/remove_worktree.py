#!/usr/bin/env python3
"""Remove a run's own worktree, and only that: the one call auto mode may always allow.

Runs leave worktrees beside the main checkout (`<repo>-<ID>`, `<repo>-<ID>-bisect`,
`<repo>-plan-<KEY>`, `<repo>-exp-…`). Removing one with `git worktree remove
--force` is a destructive command the auto-mode safety check rightly refuses
when it cannot see whose tree it is, and every refusal stops a run on the
owner. This script makes the call safe enough to allow outright:

- the path must be a worktree registered in `--root`'s repository, never the
  main checkout, and a sibling of it whose name starts with `<repo>-`;
- uncommitted agent work has no second copy (`safe_revert.py`): a tree with
  tracked changes or untracked files is refused unless `--save` or
  `--copy-to DIR` is given, which first saves the diff and every untracked
  file there and prints where. `--save` writes under
  `~/.agentic/leftovers/<main dir name>/<worktree>-<UTC stamp>/` (override the
  base with `ASD_LEFTOVERS_DIR`). `--copy-to` refuses a DIR inside ANY checkout
  of the repository (main or worktree): leftovers never land in the repo.
  Ignored files (build output) are dropped;
- `--branch` also deletes the worktree's branch, only when it is merged into
  HEAD of `--root` or already on its remote (`git branch -d`, never `-D`).

The review documents of a tree (`.agent-staging/reviews/`) are copied to
`<main checkout>/.discovery/reviews/<ID>/` before it is removed: `r<k>_*` into
`round-<k>/`, the rest into `shared/`, a later copy over an earlier one. The
folder is kept out of git through `.git/info/exclude`. A copy that fails stops
the removal, unless `--force` is given. `--keep-reviews` copies and removes
nothing (Phase 7 runs it at the end of each round).

# Usage

    remove_worktree.py --root /abs/main/checkout PATH [PATH ...] [--save | --copy-to DIR] [--branch] [--force]
    remove_worktree.py --root /abs/main/checkout PATH --keep-reviews
    remove_worktree.py --selftest

Exit 0: every PATH removed (a PATH that is already gone counts, after a
prune). Exit 2: a PATH refused, with the reason; nothing of it was touched.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time


def git(cwd: str, *a: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(a)}: {(r.stderr or r.stdout).strip()}")
    return r.stdout


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dossier_edit  # noqa: E402
import worktree_cmd  # noqa: E402


def own_command(root: str) -> bool:
    """True when the repository profile names its own worktree commands (worktree.create / worktree.remove)."""
    return any(worktree_cmd.commands(root))


def worktrees(root: str) -> list[dict]:
    out, cur = [], {}
    for line in git(root, "worktree", "list", "--porcelain").splitlines():
        if not line:
            if cur:
                out.append(cur)
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v or True
    if cur:
        out.append(cur)
    return out


def refusal(root: str, path: str) -> str | None:
    """Why PATH may not be removed under ROOT, or None."""
    root, path = os.path.realpath(root), os.path.realpath(path)
    trees = worktrees(root)
    if not trees:
        return "no worktrees listed"
    main = os.path.realpath(trees[0]["worktree"])
    if path == main or path == root:
        return "that is the main checkout"
    if os.path.dirname(path) != os.path.dirname(main) and not own_command(root):
        # A repository whose profile names its own worktree.create chooses the place (such as ../worktrees/<name>):
        # the name rule and the registration below still hold.
        return f"not beside the main checkout ({os.path.dirname(main)})"
    if not os.path.basename(path).startswith(os.path.basename(main) + "-"):
        return f"its name does not start with {os.path.basename(main)}-"
    if not any(os.path.realpath(t["worktree"]) == path for t in trees):
        return "not a worktree of this repository"
    return None


def dirty(path: str) -> tuple[str, list[str]]:
    diff = git(path, "diff", "HEAD", "--binary", check=False)
    untracked = [f for f in git(path, "ls-files", "--others", "--exclude-standard", "-z").split("\0") if f]
    return diff, untracked


def inside_a_checkout(root: str, dest: str) -> str | None:
    """The checkout of ROOT's repository that DEST lies in (or is), or None."""
    d = os.path.realpath(dest)
    for t in worktrees(root):
        w = os.path.realpath(t["worktree"])
        if d == w or d.startswith(w + os.sep):
            return w
    return None


def leftovers_dir(root: str, path: str) -> str:
    """Default `--save` location for PATH's uncommitted work, outside every checkout."""
    base = os.environ.get("ASD_LEFTOVERS_DIR") or os.path.join(os.path.expanduser("~"), ".agentic", "leftovers")
    main = os.path.basename(os.path.realpath(worktrees(root)[0]["worktree"]))
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return os.path.join(base, main, f"{os.path.basename(path)}-{stamp}")


def save(path: str, dest: str, diff: str, untracked: list[str], direct: bool = False) -> str:
    out = os.path.realpath(dest) if direct else os.path.join(os.path.realpath(dest), os.path.basename(path))
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "changes.diff"), "w") as fh:
        fh.write(diff)
    for f in untracked:
        tgt = os.path.join(out, "untracked", f)
        os.makedirs(os.path.dirname(tgt), exist_ok=True)
        if os.path.isfile(os.path.join(path, f)):
            shutil.copy2(os.path.join(path, f), tgt)
    return out


def dossier_id(path: str) -> tuple[str, str]:
    """(the dossier of the tree at PATH, "") from its reviewer copy of the dossier or its branch, else (its folder
    name, a remark that says so)."""
    copies = glob.glob(os.path.join(glob.escape(path), ".agent-staging", "*.review-copy.md"))
    if len(copies) == 1:
        return os.path.basename(copies[0])[:-len(".review-copy.md")], ""
    found = re.search(r"\bW-\d{3,}\b", git(path, "branch", "--show-current", check=False))
    if found:
        return found.group(0), ""
    return os.path.basename(path), " (no dossier id found: the folder's name stands for it)"


def keep_reviews(root: str, path: str) -> str:
    """Copy PATH's review documents into the main checkout; the line that says so, "" when PATH holds none.
    OSError when a document could not be copied."""
    source = os.path.join(path, ".agent-staging", "reviews")
    if not os.path.isdir(source):
        return ""
    main = os.path.realpath(worktrees(root)[0]["worktree"])
    ident, remark = dossier_id(path)
    dest = os.path.join(main, ".discovery", "reviews", ident)
    dossier_edit._exclude(main, ".discovery/reviews/")
    for name in sorted(os.listdir(source)):
        rnd = re.match(r"r(\d+)_", name)
        folder = os.path.join(dest, f"round-{rnd.group(1)}" if rnd else "shared")
        os.makedirs(folder, exist_ok=True)
        item = os.path.join(source, name)
        if os.path.isdir(item):
            shutil.copytree(item, os.path.join(folder, name), dirs_exist_ok=True)
        else:
            shutil.copyfile(item, os.path.join(folder, name))
    return f"review documents copied to {dest}{remark}{known_items(main, path, ident, dest)}"


def known_items(main: str, path: str, ident: str, dest: str) -> str:
    """Write DEST/known-items.md from the run's dossier; what the line says about it. A failure is said, and does
    not stop the copy: the documents are the thing a removal would lose."""
    try:
        import driver_common
        import fact_gate
        dossier = driver_common.resolve_dossier(main, ident, required=False, also=(path,))
        if not dossier:
            return f"; known-items.md not written: no dossier {ident}"
        return f"; known items listed in {fact_gate.write_known_items(dossier, path, dest)}"
    except Exception as e:  # noqa: BLE001
        return f"; known-items.md NOT written ({type(e).__name__}: {str(e)[:160]})"


def remove(root: str, path: str, copy_to: str | None, branch: bool, save_default: bool = False,
           force: bool = False) -> tuple[bool, str]:
    real = os.path.realpath(path)
    if not os.path.exists(real):
        git(root, "worktree", "prune")
        return True, f"gone already: {path} (pruned)"
    why = refusal(root, real)
    if why:
        return False, f"REFUSED {path}: {why}"
    diff, untracked = dirty(real)
    note = ""
    if diff.strip() or untracked:
        if not copy_to and not save_default:
            return False, (f"REFUSED {path}: uncommitted work ({len(untracked)} untracked file(s), "
                           f"{'a' if diff.strip() else 'no'} tracked diff); pass --save (or --copy-to DIR) to save it first")
        if copy_to:
            if os.path.realpath(copy_to).startswith(real + os.sep) or os.path.realpath(copy_to) == real:
                return False, f"REFUSED {path}: --copy-to lies inside the tree being removed"
            where = inside_a_checkout(root, copy_to)
            if where:
                return False, (f"REFUSED {path}: --copy-to lies inside a checkout of this repository ({where}); "
                               f"use --save (saves under ~/.agentic/leftovers/)")
            note = f"; uncommitted work saved to {save(real, copy_to, diff, untracked)}"
        else:
            dest = leftovers_dir(root, real)
            if inside_a_checkout(root, dest):
                return False, f"REFUSED {path}: the leftovers directory {dest} lies inside a checkout of this repository"
            note = f"; uncommitted work saved to {save(real, dest, diff, untracked, direct=True)}"
    try:
        kept = keep_reviews(root, real)
    except OSError as e:   # shutil.Error too
        if not force:
            return False, (f"REFUSED {path}: the review documents could not be copied and would be lost ({str(e)[:200]}); "
                           f"fix that, or pass --force{note}")
        kept = f"review documents NOT copied, removed all the same ({str(e)[:200]})"
    note += f"; {kept}" if kept else ""
    head = next((t for t in worktrees(root) if os.path.realpath(t["worktree"]) == real), {})
    br = str(head.get("branch", "")).removeprefix("refs/heads/")
    if own_command(root):   # the repository's worktree.remove: it also tears down what its create set up (a DB, ports)
        try:
            worktree_cmd.remove(root, real, force=True)
        except worktree_cmd.WorktreeError as e:
            # A plain git worktree the pipeline made for itself (a record-only or scratch tree) is not one the
            # repository's command knows: git removes it, and the line says so.
            git(root, "worktree", "remove", "--force", real)
            note += f"; worktree.remove did not take it ({str(e)[:120]}), git removed it"
    else:
        git(root, "worktree", "remove", "--force", real)
    git(root, "worktree", "prune")
    try:
        import restore_contract_docs
        restore_contract_docs.cleanup(root)   # the last restored worktree takes the clean filter with it
    except Exception as e:  # noqa: BLE001 - the tree is gone; the leftover filter passes files through
        note += f"; the contract-docs filter was NOT removed ({str(e)[:160]})"
    if branch and br:
        r = subprocess.run(["git", "-C", root, "branch", "-d", br], capture_output=True, text=True)
        note += f"; branch {br} deleted" if r.returncode == 0 else f"; branch {br} kept (not merged: {r.stderr.strip()[:120]})"
    return True, f"removed {path}{note}"


def selftest() -> int:
    fails = 0

    def check(name: str, ok: bool) -> None:
        nonlocal fails
        fails += not ok
        print(("ok   " if ok else "FAIL ") + name)

    with tempfile.TemporaryDirectory() as t:
        t = os.path.realpath(t)
        root = os.path.join(t, "repo")
        os.makedirs(root)
        for a in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            git(root, *a)
        open(os.path.join(root, "a.txt"), "w").write("a\n")
        git(root, "add", "."); git(root, "commit", "-qm", "init")
        wt = os.path.join(t, "repo-W-1")
        git(root, "worktree", "add", "-q", "-b", "w1", wt)
        other = os.path.join(t, "elsewhere-W-1")
        git(root, "worktree", "add", "-q", "-b", "w2", other)
        ok, msg = remove(root, root, None, False)
        check("refuses the main checkout", not ok and "main checkout" in msg)
        ok, msg = remove(root, other, None, False)
        check("refuses a worktree not named <repo>-", not ok and os.path.isdir(other))
        ok, msg = remove(root, os.path.join(t, "repo-unrelated"), None, False)
        check("a path already gone is pruned, not an error", ok and "gone already" in msg)
        os.makedirs(os.path.join(t, "repo-plain"))
        ok, msg = remove(root, os.path.join(t, "repo-plain"), None, False)
        check("refuses a sibling directory that is not a worktree", not ok and "not a worktree" in msg)
        open(os.path.join(wt, "new.txt"), "w").write("agent work\n")
        open(os.path.join(wt, "a.txt"), "w").write("changed\n")
        ok, msg = remove(root, wt, None, False)
        check("refuses uncommitted work without --copy-to", not ok and os.path.isdir(wt))
        ok, msg = remove(root, wt, os.path.join(wt, "save"), False)
        check("refuses a --copy-to inside the tree", not ok and os.path.isdir(wt))
        ok, msg = remove(root, wt, os.path.join(root, ".discovery", "analysis", "W-1"), False)
        check("refuses a --copy-to inside the main checkout", not ok and "inside a checkout" in msg and os.path.isdir(wt))
        ok, msg = remove(root, wt, os.path.join(other, "stash"), False)
        check("refuses a --copy-to inside another worktree", not ok and "inside a checkout" in msg and os.path.isdir(wt))
        lo = os.path.join(t, "leftovers")
        os.environ["ASD_LEFTOVERS_DIR"] = lo
        wt2 = os.path.join(t, "repo-W-2")
        git(root, "worktree", "add", "-q", "-b", "w2b", wt2)
        open(os.path.join(wt2, "n.txt"), "w").write("n\n")
        ok, msg = remove(root, wt2, None, False, save_default=True)
        sd = os.path.join(lo, "repo")
        names = os.listdir(sd) if os.path.isdir(sd) else []
        check("--save writes under ASD_LEFTOVERS_DIR/<repo>/<worktree>-<stamp>/",
              ok and not os.path.exists(wt2) and len(names) == 1 and names[0].startswith("repo-W-2-")
              and names[0].endswith("Z") and os.path.isfile(os.path.join(sd, names[0], "untracked", "n.txt"))
              and sd in msg)
        os.environ.pop("ASD_LEFTOVERS_DIR")
        save_dir = os.path.join(t, "saved")
        ok, msg = remove(root, wt, save_dir, True)
        saved = os.path.join(save_dir, "repo-W-1")
        check("with --copy-to it saves the diff and untracked files, then removes",
              ok and not os.path.exists(wt) and os.path.isfile(os.path.join(saved, "untracked", "new.txt"))
              and "changed" in open(os.path.join(saved, "changes.diff")).read())
        check("--branch deletes a merged branch only", "branch w1 deleted" in msg)
        wt3 = os.path.join(t, "repo-W-3")
        git(root, "worktree", "add", "-q", "-b", "w3", wt3)
        open(os.path.join(wt3, "b.txt"), "w").write("b\n")
        git(wt3, "add", "."); git(wt3, "commit", "-qm", "w3 work")
        ok, msg = remove(root, wt3, None, True)
        check("a clean tree is removed; an unmerged branch is kept", ok and not os.path.exists(wt3) and "kept" in msg)
        def put(base: str, rel: str, text: str) -> None:
            os.makedirs(os.path.dirname(os.path.join(base, rel)), exist_ok=True)
            with open(os.path.join(base, rel), "w") as fh:
                fh.write(text)

        def read(base: str, rel: str) -> str:
            full = os.path.join(base, rel)
            return open(full).read() if os.path.isfile(full) else ""

        with open(os.path.join(root, ".git", "info", "exclude"), "a") as fh:
            fh.write(".agent-staging/\n")
        wt7 = os.path.join(t, "repo-W-007")
        git(root, "worktree", "add", "-q", "-b", "feat/W-007-x", wt7)
        reviews = os.path.join(wt7, ".agent-staging", "reviews")
        put(reviews, "r1_facts.md", "one")
        put(reviews, "r2_defects_s1.md", "two")
        put(reviews, "shards.json", "{}")
        put(reviews, "fix/a.md", "fix")
        kept_dir = os.path.join(root, ".discovery", "reviews", "W-007")
        put(kept_dir, "round-1/older.md", "stays")
        put(root, ".discovery/dossiers/W-007-x.md",
            "---\nid: W-007\n---\n## Build log\n\n- NOTICED: a.txt:1 — bug — stale line\n")
        first = keep_reviews(root, wt7)
        check("known-items.md lists what the run raised, beside the review documents",
              "stale line" in read(kept_dir, "known-items.md") and "known-items.md" in first)
        put(reviews, "r1_facts.md", "again")
        keep_reviews(root, wt7)
        check("review documents: r<k>_ files go to round-<k>/, the rest to shared/, and the tree keeps them",
              "W-007" in first and read(kept_dir, "round-2/r2_defects_s1.md") == "two" and read(kept_dir, "shared/shards.json") == "{}"
              and read(kept_dir, "shared/fix/a.md") == "fix" and read(reviews, "r2_defects_s1.md") == "two")
        check("review documents: a second copy overwrites, and nothing else there is touched",
              read(kept_dir, "round-1/r1_facts.md") == "again" and read(kept_dir, "round-1/older.md") == "stays")
        check("review documents: git sees none of them", "reviews" not in git(root, "status", "--porcelain", "-uall"))
        ok, msg = remove(root, wt7, None, False)
        check("review documents are copied before the removal",
              ok and not os.path.exists(wt7) and "review documents copied" in msg)
        check("a tree with no review documents copies nothing", keep_reviews(root, root) == "")
        wt8 = os.path.join(t, "repo-scratch")
        git(root, "worktree", "add", "-q", "-b", "w8", wt8)
        put(wt8, ".agent-staging/W-008.review-copy.md", "d")
        check("review documents: the id comes from the reviewer copy of the dossier", dossier_id(wt8) == ("W-008", ""))
        os.remove(os.path.join(wt8, ".agent-staging", "W-008.review-copy.md"))
        put(wt8, ".agent-staging/reviews/r1_x.md", "x")
        check("review documents: with no id the folder's name stands for it, and the line says so",
              dossier_id(wt8)[0] == "repo-scratch" and "folder's name" in dossier_id(wt8)[1])
        blocker = os.path.join(root, ".discovery", "reviews", "repo-scratch")
        put(os.path.dirname(blocker), "repo-scratch", "a file where the folder goes")
        ok, msg = remove(root, wt8, None, False)
        check("a copy that fails stops the removal", not ok and os.path.isdir(wt8) and "could not be copied" in msg)
        ok, msg = remove(root, wt8, None, False, force=True)
        check("with --force the removal goes on and says the documents were not copied",
              ok and not os.path.exists(wt8) and "NOT copied" in msg)
        # A repository profile with its own worktree commands: the tree lives in ../worktrees/, its remove command runs.
        prof = os.path.join(t, "profiles")
        os.makedirs(prof)
        saved_env = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR")}
        os.environ.pop("ASD_PROFILE", None)
        os.environ["ASD_PROFILES_DIR"] = prof
        try:
            with open(os.path.join(prof, "repo.json"), "w") as fh:
                json.dump({"worktree": {"create": "true", "remove": "case {path} in */worktrees/*) touch ../removed-{name} && "
                                                                  "git worktree remove --force {path};; *) exit 3;; esac"}}, fh)
            wt4 = os.path.join(t, "worktrees", "repo-W-4")
            git(root, "worktree", "add", "-q", "-b", "w4", wt4)
            put(wt4, ".agent-staging/reviews/r1_x.md", "x")
            ok, msg = remove(root, wt4, None, False)
            check("profile: a tree outside the sibling place is removed through worktree.remove",
                  ok and not os.path.exists(wt4) and os.path.isfile(os.path.join(t, "removed-repo-W-4")))
            check("profile: the review documents are copied before worktree.remove runs",
                  "review documents copied" in msg and read(root, ".discovery/reviews/repo-W-4/round-1/r1_x.md") == "x")
            wt5 = os.path.join(t, "worktrees", "other-W-5")
            git(root, "worktree", "add", "-q", "-b", "w5", wt5)
            ok, msg = remove(root, wt5, None, False)
            check("profile: the <repo>- name rule still holds", not ok and os.path.isdir(wt5))
            wt6 = os.path.join(t, "repo-W-6-record")
            git(root, "worktree", "add", "-q", "-b", "w6", wt6)
            ok, msg = remove(root, wt6, None, False)
            check("profile: a plain git tree the command does not know is removed by git, and the line says so",
                  ok and not os.path.exists(wt6) and "git removed it" in msg)
        finally:
            for k, v in saved_env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    print("all ok" if not fails else f"{fails} failed")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--root", help="the repository's main checkout")
    ap.add_argument("--copy-to", help="save uncommitted work here (outside the tree) before removing")
    ap.add_argument("--save", action="store_true",
                    help="save uncommitted work under ~/.agentic/leftovers/<repo>/<worktree>-<stamp>/ (ASD_LEFTOVERS_DIR overrides)")
    ap.add_argument("--branch", action="store_true", help="also delete the worktree's branch when merged")
    ap.add_argument("--force", action="store_true", help="remove even when the review documents could not be copied")
    ap.add_argument("--keep-reviews", action="store_true", help="copy the review documents of each PATH; remove nothing")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.root or not a.paths:
        ap.error("--root and at least one PATH are required")
    bad = False
    for p in a.paths:
        try:
            if a.keep_reviews:
                ok, msg = True, keep_reviews(a.root, os.path.realpath(p)) or f"no review documents in {p}"
            else:
                ok, msg = remove(a.root, p, a.copy_to, a.branch, a.save, a.force)
        except (RuntimeError, OSError) as e:
            ok, msg = False, f"REFUSED {p}: {e}"
        print(msg)
        bad |= not ok
    return 2 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
