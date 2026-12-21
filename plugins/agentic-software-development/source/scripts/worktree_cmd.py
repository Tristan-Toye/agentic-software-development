#!/usr/bin/env python3
"""Create and remove a build worktree the way the repository says: its own commands, or plain git.

    worktree_cmd.py add    --root R --path P --branch B [--start REF] [--kind build|package]   prints the path
    worktree_cmd.py remove --root R --path P [--force]
    worktree_cmd.py --selftest

The repository profile's `worktree.create` and `worktree.remove` (references/formats/repo-profile.md) are
command templates. They run in the main checkout through the shell, with these fields filled in (each one
shell-quoted): `{path}` the path the pipeline asks for, `{name}` its last path part (`<repo>-<ID>`), `{branch}`
the branch, `{main}` the main checkout. `null` means `git worktree add` and `git worktree remove`, which is
the behaviour without a profile.

A repository command can put the worktree somewhere else than `{path}` (for example `../worktrees/<name>`).
After `add`, the helper finds the worktree that has the branch checked out (`git worktree list`) and prints
that path. Callers use the printed path, never the one they asked for.

The start point stays the pipeline's: when the branch does not exist yet, the helper creates it at `--start`
(default HEAD of R) before it runs the repository command, so a command that forks new branches from its own
HEAD checks out the branch the pipeline cut. Exit 0 on success, 1 when the command failed (its last line is
printed), 2 on bad usage or a profile that does not load. Importable: `add(root, path, branch, start=None) ->
path`, `remove(root, path, force=False)`; both raise WorktreeError.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import repo_profile  # noqa: E402


class WorktreeError(RuntimeError):
    pass


def _git(root: str, *a: str) -> tuple[int, str]:
    p = subprocess.run(["git", "-C", root, *a], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return p.returncode, (p.stdout + p.stderr).strip()


def _last(text: str) -> str:
    lines = [l for l in text.splitlines() if l.strip()]
    return lines[-1].strip() if lines else ""


def commands(root: str, kind: str = "build") -> tuple[str | None, str | None]:
    """(create, remove) templates of the repository profile; (None, None) for plain git. `kind="package"` takes
    `worktree.create_package` when the profile sets it (an implementer's package worktree needs no database, for
    example), else `worktree.create`."""
    w = repo_profile.load(root)["worktree"]
    create = (w.get("create_package") or w.get("create")) if kind == "package" else w.get("create")
    return create, w.get("remove")


def _fill(template: str, **fields: str) -> str:
    out = template
    for k, v in fields.items():
        out = out.replace("{" + k + "}", shlex.quote(v))
    return out


def worktree_name(path: str) -> str:
    """The `{name}` of a profile command: the last part of PATH, in lower case. A worktree name becomes a host name and
    a file name; on a case-insensitive disk the two cases are one file, so a repository script that cleans up "the other
    one" would delete what it just wrote (`envoy-w-055`, never `envoy-W-055`)."""
    return os.path.basename(os.path.normpath(path)).lower()


def _shell(main: str, cmd: str) -> tuple[int, str]:
    p = subprocess.run(cmd, shell=True, cwd=main, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return p.returncode, (p.stdout + p.stderr).strip()


def worktree_of(root: str, branch: str) -> str | None:
    """The path of the worktree that has BRANCH checked out, or None."""
    rc, out = _git(root, "worktree", "list", "--porcelain")
    path = None
    for line in out.splitlines() if rc == 0 else []:
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == f"branch refs/heads/{branch}":
            return path
    return None


def branch_of(root: str, path: str) -> str:
    rc, out = _git(root, "worktree", "list", "--porcelain")
    cur, real = None, os.path.realpath(path)
    for line in out.splitlines() if rc == 0 else []:
        if line.startswith("worktree "):
            cur = os.path.realpath(line[len("worktree "):])
        elif line.startswith("branch ") and cur == real:
            return line[len("branch refs/heads/"):]
    return ""


def add(root: str, path: str, branch: str, start: str | None = None, kind: str = "build") -> str:
    """Create the worktree of BRANCH (cut at START when it is new). Returns the worktree's real path.
    `kind` is "build" (the integration worktree X, a fix-deferred or proof checkout) or "package" (one
    implementer's worktree)."""
    create, _ = commands(root, kind)
    main = repo_profile.main_checkout(root)
    exists = _git(root, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")[0] == 0
    if not create:
        args = [path, branch] if exists else ["-b", branch, path] + ([start] if start else [])
        rc, out = _git(root, "worktree", "add", *args)
        if rc != 0:
            raise WorktreeError(f"git worktree add {path} failed: {_last(out)}")
        return os.path.abspath(path)
    have = worktree_of(root, branch) if exists else None
    if have:   # the repository command chose the path last time: a re-run finds the worktree by its branch
        return have
    if not exists:
        rc, out = _git(root, "branch", branch, start or "HEAD")
        if rc != 0:
            raise WorktreeError(f"could not cut {branch} at {start or 'HEAD'}: {_last(out)}")
    rc, out = _shell(main, _fill(create, path=os.path.abspath(path), name=worktree_name(path),
                                 branch=branch, main=main))
    if rc != 0:
        raise WorktreeError(f"worktree.create failed (exit {rc}): {_last(out)}")
    got = worktree_of(root, branch)
    if not got:
        raise WorktreeError(f"worktree.create exited 0 but no worktree has {branch} checked out")
    return got


def remove(root: str, path: str, force: bool = False) -> None:
    """Remove the worktree at PATH (the branch stays)."""
    _, rm = commands(root)
    if not rm:
        rc, out = _git(root, "worktree", "remove", *(["--force"] if force else []), path)
        if rc != 0:
            raise WorktreeError(f"git worktree remove {path} failed: {_last(out)}")
        return
    main = repo_profile.main_checkout(root)
    rc, out = _shell(main, _fill(rm, path=os.path.abspath(path), name=worktree_name(path),
                                 branch=branch_of(root, path), main=main))
    if rc != 0:
        raise WorktreeError(f"worktree.remove failed (exit {rc}): {_last(out)}")
    _git(root, "worktree", "prune")


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            bad.append(name + (f" ({detail})" if detail else ""))

    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR", *env)}
    try:
        os.environ.update(env)
        with tempfile.TemporaryDirectory() as td:
            td = os.path.realpath(td)
            os.environ.pop("ASD_PROFILE", None)
            os.environ["ASD_PROFILES_DIR"] = os.path.join(td, "profiles")
            os.makedirs(os.environ["ASD_PROFILES_DIR"])
            for name, b in (("harness", "development"), ("envoy", "main")):
                r = os.path.join(td, name)
                subprocess.run(["git", "init", "-q", "-b", b, r], check=True)
                subprocess.run(["git", "-C", r, "commit", "-q", "--allow-empty", "-m", "base"], check=True)
            h = os.path.join(td, "harness")
            # No profile: plain git, the asked path, a new branch at the start point.
            subprocess.run(["git", "-C", h, "branch", "stub/2026-11-18"], check=True)
            p = add(h, os.path.join(td, "harness-W-1"), "feat/W-1-x", "stub/2026-11-18")
            check("git: the asked path", p == os.path.join(td, "harness-W-1") and os.path.isdir(p))
            check("git: the branch is checked out there", worktree_of(h, "feat/W-1-x") == p)
            p2 = add(h, os.path.join(td, "harness-W-1b"), "stub/2026-11-18")
            check("git: an existing branch is checked out as it is", worktree_of(h, "stub/2026-11-18") == p2)
            remove(h, p2)
            check("git: remove", not os.path.exists(p2))
            try:
                add(h, os.path.join(td, "harness-W-1"), "feat/W-1-y")
                check("git: an existing path is refused", False)
            except WorktreeError as e:
                check("git: the refusal says why", "failed" in str(e))
            # A repository command that puts the worktree elsewhere (like Envoy's bin/create-worktree.sh).
            e = os.path.join(td, "envoy")
            os.makedirs(os.path.join(e, "bin"))
            with open(os.path.join(e, "bin", "create.sh"), "w") as f:
                f.write('#!/bin/sh\nset -e\nd="$(cd .. && pwd)/worktrees/$1"\n'
                        'if git show-ref --verify -q "refs/heads/$2"; then git worktree add -q "$d" "$2"; '
                        'else git worktree add -q -b "$2" "$d"; fi\necho "$1" > "$d/.env.local"\n')
            with open(os.path.join(e, "bin", "remove.sh"), "w") as f:
                f.write('#!/bin/sh\nset -e\n[ "$2" = "--force" ] || exit 9\ngit worktree remove --force "$(cd .. && pwd)/worktrees/$1"\n')
            for s in ("create.sh", "remove.sh"):
                os.chmod(os.path.join(e, "bin", s), 0o755)
            subprocess.run(["git", "-C", e, "branch", "feature/q4"], check=True)
            subprocess.run(["git", "-C", e, "commit", "-q", "--allow-empty", "-m", "ahead"], check=True)
            with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
                json.dump({"worktree": {"create": "bin/create.sh {name} {branch}", "remove": "bin/remove.sh {name} --force"}}, f)
            p = add(e, os.path.join(td, "envoy-W-2"), "feat/W-2-y", "feature/q4")
            want = os.path.join(td, "worktrees", "envoy-w-2")   # the command got {name} in lower case
            check("profile: the command's own path is returned", p == want, p)
            check("profile: {name} is lower case for a mixed-case dossier ID",
                  os.path.isdir(want) and worktree_name(os.path.join(td, "envoy-W-2")) == "envoy-w-2")
            check("profile: the command's setup ran", os.path.isfile(os.path.join(want, ".env.local")))
            check("profile: a new branch starts at the pipeline's start point, not the command's HEAD",
                  _git(e, "rev-parse", "feat/W-2-y")[1] == _git(e, "rev-parse", "feature/q4")[1])
            check("profile: the other repository still uses git", commands(h) == (None, None))
            remove(e, p)
            check("profile: remove through the command", not os.path.exists(want) and worktree_of(e, "feat/W-2-y") is None)
            check("profile: the branch stays", _git(e, "rev-parse", "--verify", "-q", "feat/W-2-y")[0] == 0)
            with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
                json.dump({"worktree": {"create": "bin/create.sh {name} {branch}", "create_package": "false",
                                        "remove": "bin/remove.sh {name} --force"}}, f)
            check("profile: a package worktree takes create_package", commands(e, "package")[0] == "false"
                  and commands(e)[0] == "bin/create.sh {name} {branch}")
            with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
                json.dump({"worktree": {"create": "bin/create.sh {name} {branch}", "remove": None}}, f)
            check("profile: without create_package a package uses create", commands(e, "package")[0] == commands(e)[0])
            with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
                json.dump({"worktree": {"create": "false", "remove": None}}, f)
            try:
                add(e, os.path.join(td, "envoy-W-3"), "feat/W-3")
                check("profile: a failing command is an error", False)
            except WorktreeError as x:
                check("profile: the error names worktree.create", "worktree.create" in str(x))
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "add", "--root", h, "--path",
                                os.path.join(td, "harness-W-4"), "--branch", "feat/W-4"], capture_output=True, text=True)
            check("CLI add prints the path", r.returncode == 0 and r.stdout.strip() == os.path.join(td, "harness-W-4"), r.stderr)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    for b in bad:
        print(f"FAIL  {b}")
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", nargs="?", choices=("add", "remove"))
    ap.add_argument("--root", default=".")
    ap.add_argument("--path")
    ap.add_argument("--branch")
    ap.add_argument("--start")
    ap.add_argument("--kind", choices=("build", "package"), default="build")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.action or not a.path or (a.action == "add" and not a.branch):
        ap.error("add needs --path and --branch; remove needs --path")
    try:
        if a.action == "add":
            print(add(a.root, a.path, a.branch, a.start, a.kind))
        else:
            remove(a.root, a.path, a.force)
            print(f"removed {a.path}")
    except repo_profile.ProfileError as e:
        print(f"profile error: {e}", file=sys.stderr)
        return 2
    except WorktreeError as e:
        print(f"worktree_cmd: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
