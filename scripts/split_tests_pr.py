#!/usr/bin/env python3
"""Phase 9 under `delivery.tests_pr: stacked`: move a build's test files onto a tests branch stacked on the functional one.

    split_tests_pr.py --worktree X --target origin/main --tests-branch feat/w-014-tests
                      [--subject "test(scope): tests for the change"] [--verify "pnpm check"] [--dry-run]
    split_tests_pr.py --selftest

X is the build worktree, on the functional branch, clean, with the tests committed (the state Phase 9 step 1 leaves). The
script finds the test files this branch changed against the merge base with TARGET (`review_packet.TESTISH`), then:

1. **The functional branch loses its tests, in one new commit** (never a rewrite, so a branch already pushed takes it with
   a plain push). A test file the branch added is removed; a test file that already existed on the base and was modified
   or deleted is restored to the base version, never deleted.
2. **The tests branch** is cut from that commit and gets one commit that brings the test files back exactly as they were
   (an added or modified file as before, a deleted file deleted again). Its diff against the functional branch is the
   tests and nothing else, so its PR (base = the functional branch) shows only them.
3. `--verify CMD` runs CMD (the repository's `pnpm check`, knip included) on the functional branch afterwards: an export
   only a test used is knip's finding, and it is fixed on the functional branch (a commit), never by keeping the test there.

It leaves X on the functional branch, pushes nothing and opens nothing. Output lines the orchestrator copies into the PR
descriptions: `FUNCTIONAL:`, `TESTS-BRANCH:`, `TEST-FILES:`, `TEST-LINES:`, `PRODUCTION-LINES:`, `RATIO:` and, with
`--verify`, `VERIFY: ok|FAILED`. No test file changed: `TESTS-BRANCH: none`, exit 0, and the dossier has no tests PR.
Exit 0 done, 1 `--verify` failed, 2 the state is wrong (dirty tree, detached HEAD, git failed; nothing is left half done).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import plan_gates  # noqa: E402
import review_packet  # noqa: E402


class Stop(Exception):
    pass


def git(wt: str, *args: str, check: bool = True) -> str:
    p = subprocess.run(["git", "-C", wt, "-c", "user.name=" + os.environ.get("GIT_AUTHOR_NAME", "pipeline"),
                        "-c", "user.email=" + os.environ.get("GIT_AUTHOR_EMAIL", "pipeline@localhost"), *args],
                       capture_output=True, text=True)
    if check and p.returncode != 0:
        raise Stop(f"git {' '.join(args[:3])} failed: {(p.stderr or p.stdout).strip()[:200]}")
    return p.stdout


def test_changes(wt: str, mb: str) -> list[tuple[str, str]]:
    """(status, path) of every test file the branch changed since MB; status A, M or D."""
    out = []
    for line in git(wt, "diff", "--name-status", "--no-renames", f"{mb}..HEAD").splitlines():
        status, _, path = line.partition("\t")
        if status[:1] in "AMD" and review_packet.TESTISH.search(path) and not review_packet.NOISE.search(path):
            out.append((status[:1], path))
    return out


def split(wt: str, target: str, tests_branch: str, subject: str, verify: str | None, dry: bool) -> int:
    if git(wt, "status", "--porcelain", "--untracked-files=no").strip():
        raise Stop("the worktree has uncommitted changes")
    functional = git(wt, "symbolic-ref", "--short", "-q", "HEAD", check=False).strip()
    if not functional:
        raise Stop("HEAD is detached; the build worktree is on its branch")
    if functional == tests_branch:
        raise Stop("the tests branch must differ from the functional branch")
    if git(wt, "rev-parse", "--verify", "-q", f"refs/heads/{tests_branch}", check=False).strip():
        raise Stop(f"branch {tests_branch} exists already")
    mb = git(wt, "merge-base", target, "HEAD").strip()
    pre = git(wt, "rev-parse", "HEAD").strip()
    changes = test_changes(wt, mb)
    counts = plan_gates.count_lines(review_packet.diff_files(wt, mb, pre))
    print(f"FUNCTIONAL: {functional}")
    if not changes:
        print("TESTS-BRANCH: none")
        print("TEST-FILES: 0")
        return 0
    ratio = (counts["test"] / counts["production"]) if counts["production"] else 0.0
    print(f"TESTS-BRANCH: {tests_branch}")
    print(f"TEST-FILES: {len(changes)}")
    print(f"TEST-LINES: {counts['test']}")
    print(f"PRODUCTION-LINES: {counts['production']}")
    print(f"RATIO: {ratio:.2f} (budget {plan_gates.test_ratio(wt):g})")
    for status, path in changes:
        print(f"  {status} {path}" + ("" if status == "A" else "  (restored to the base version on the functional branch)"))
    if dry:
        return 0
    try:
        for status, path in changes:
            if status == "A":
                git(wt, "rm", "-q", "-f", "--", path)
            else:
                git(wt, "checkout", mb, "--", path)
        git(wt, "commit", "-q", "-m", f"chore: move {len(changes)} test file(s) to the stacked tests PR")
        git(wt, "switch", "-q", "-c", tests_branch)
        for status, path in changes:
            if status == "D":
                git(wt, "rm", "-q", "-f", "--", path)
            else:
                git(wt, "checkout", pre, "--", path)
        git(wt, "commit", "-q", "-m", subject)
        git(wt, "switch", "-q", functional)
    except Stop:
        git(wt, "reset", "-q", "--hard", pre, check=False)   # back to the state the call found; the tests branch, if cut, is dropped
        git(wt, "switch", "-q", functional, check=False)
        git(wt, "branch", "-q", "-D", tests_branch, check=False)
        git(wt, "reset", "-q", "--hard", pre, check=False)
        raise
    if verify:
        p = subprocess.run(verify, shell=True, cwd=wt, capture_output=True, text=True)
        if p.returncode != 0:
            tail = " | ".join((p.stdout + p.stderr).strip().splitlines()[-4:])
            print(f"VERIFY: FAILED ({verify}): {tail[:300]}")
            return 1
        print(f"VERIFY: ok ({verify})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--worktree")
    ap.add_argument("--target", help="the ref the functional PR merges into, e.g. origin/main")
    ap.add_argument("--tests-branch")
    ap.add_argument("--subject", default="test: tests for the functional change")
    ap.add_argument("--verify", help="a command run on the functional branch after the split (the repository's check)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not (a.worktree and a.target and a.tests_branch):
        print("split_tests_pr: --worktree, --target and --tests-branch are required", file=sys.stderr)
        return 2
    try:
        return split(os.path.abspath(a.worktree), a.target, a.tests_branch, a.subject, a.verify, a.dry_run)
    except Stop as e:
        print(f"split_tests_pr: {e}", file=sys.stderr)
        return 2


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("PASS  " if ok else "FAIL  ") + name)
        if not ok:
            bad.append(name + (f" — {detail}" if detail else ""))

    with tempfile.TemporaryDirectory() as td:
        def w(rel: str, text: str) -> None:
            os.makedirs(os.path.dirname(os.path.join(td, rel)), exist_ok=True)
            open(os.path.join(td, rel), "w").write(text)

        def g(*a: str) -> str:
            return git(td, *a)
        g("init", "-q", "-b", "main")
        w("src/a.ts", "a\n" * 5)
        w("src/a.test.ts", "old test\n" * 4)
        w("src/gone.test.ts", "gone\n" * 3)
        g("add", "-A"); g("commit", "-qm", "base")
        g("switch", "-q", "-c", "feat/x")
        w("src/b.ts", "b\n" * 40)
        w("src/b.test.ts", "new test\n" * 30)
        w("src/c.db.spec.ts", "new spec\n" * 5)
        w("src/a.test.ts", "old test\nchanged\n")
        os.remove(os.path.join(td, "src/gone.test.ts"))
        g("add", "-A"); g("commit", "-qm", "build")
        pre = g("rev-parse", "HEAD").strip()

        check("dry run changes nothing", split(td, "main", "feat/x-tests", "test: t", None, True) == 0 and g("rev-parse", "HEAD").strip() == pre)
        rc = split(td, "main", "feat/x-tests", "test(x): tests for the change", None, False)
        check("split exits 0 and stays on the functional branch", rc == 0 and g("branch", "--show-current").strip() == "feat/x")
        check("an added test file is gone from the functional branch", not os.path.exists(os.path.join(td, "src/b.test.ts")))
        check("a modified test file is restored to the base version, not deleted",
              open(os.path.join(td, "src/a.test.ts")).read() == "old test\n" * 4)
        check("a deleted test file is restored", os.path.exists(os.path.join(td, "src/gone.test.ts")))
        check("a .spec.ts file counts as a test file", not os.path.exists(os.path.join(td, "src/c.db.spec.ts")))
        check("production code stays", os.path.exists(os.path.join(td, "src/b.ts")))
        check("the functional branch only gained a commit", g("rev-list", "--count", f"{pre}..HEAD").strip() == "1")
        names = g("diff", "--name-status", "feat/x", "feat/x-tests").splitlines()
        check("the tests branch differs from the functional one by the tests alone",
              sorted(n.split("\t")[1] for n in names) == ["src/a.test.ts", "src/b.test.ts", "src/c.db.spec.ts", "src/gone.test.ts"], str(names))
        check("the tests branch holds the tests as built", g("show", "feat/x-tests:src/b.test.ts") == "new test\n" * 30
              and g("show", "feat/x-tests:src/a.test.ts") == "old test\nchanged\n")
        check("the tests branch deletes the deleted file again", subprocess.run(["git", "-C", td, "cat-file", "-e", "feat/x-tests:src/gone.test.ts"], capture_output=True).returncode != 0)
        check("a second split is refused (branch exists)", _raises(lambda: split(td, "main", "feat/x-tests", "t", None, False)))
        w("src/dirty.ts", "x\n"); g("add", "src/dirty.ts")
        check("a dirty tree is refused", _raises(lambda: split(td, "main", "feat/other", "t", None, False)))
        g("reset", "-q", "--hard")

        g("switch", "-q", "-c", "feat/y", "main")
        w("src/c.ts", "c\n" * 3); g("add", "-A"); g("commit", "-qm", "no tests")
        check("no test file changed: no tests branch", split(td, "main", "feat/y-tests", "t", None, False) == 0
              and not g("branch", "--list", "feat/y-tests").strip())

        g("switch", "-q", "-c", "feat/z", "main")
        w("src/d.ts", "d\n" * 3); w("src/d.test.ts", "t\n" * 3); g("add", "-A"); g("commit", "-qm", "with tests")
        rc = split(td, "main", "feat/z-tests", "test(z): t", "exit 3", False)
        check("a failing --verify exits 1", rc == 1)
        g("switch", "-q", "-c", "feat/v", "main")
        w("src/e.ts", "d\n"); w("src/e.test.ts", "t\n"); g("add", "-A"); g("commit", "-qm", "with tests")
        check("a passing --verify exits 0", split(td, "main", "feat/v-tests", "test(v): t", "true", False) == 0)
    print(f"selftest: {len(bad)} failure(s)")
    for b in bad:
        print("  FAIL", b)
    return 1 if bad else 0


def _raises(fn) -> bool:
    try:
        fn()
    except Stop:
        return True
    return False


if __name__ == "__main__":
    sys.exit(main())
