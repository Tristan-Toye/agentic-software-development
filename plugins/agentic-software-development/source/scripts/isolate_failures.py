#!/usr/bin/env python3
"""Rule out load flakes and pre-existing failures before a suite failure is attributed to a dossier.

A full suite run on a loaded machine fails tests for reasons no dossier owns: timing
and load flakes (green when run alone), and failures the base branch already has
(red on it without the feature). Attributing those sends fix agents after noise.
For every failing spec this script decides, in order:

1. Run the spec file alone on the branch. Green: `flake` (load); not attributed.
2. Still red: run the same spec file alone on the base (a baseline checkout at the
   base SHA). Red the same way there: `pre-existing`; not attributed, reported
   apart, a ticket is suggested.
3. Red on the branch and green on the base: `attribute`. Only these go to Step 8.

A baseline that cannot run (no checkout, the command did not start) is `unknown`:
never attributed, never dropped; the caller reports it and stops.

# Usage

    isolate_failures.py --root WT --base REF --test-cmd 'pytest {file}' SPEC ...
        [--base-root DIR] [--cache-dir DIR] [--timeout 900]
        [--vm NAME --workdir DIR [--base-workdir DIR] [--env-script FILE] [--path-prepend DIR]]
        [--log DOSSIER]
    isolate_failures.py --selftest

`SPEC` is a test file, or `FILE::NAME` when the failure is one test of it (the
file is run, and only that test's outcome counts; `NAME` is read from the log by
run_tests.outcomes). `--test-cmd` is the repo's per-file test command (the
profile's `proofs.integration_tests` or the command AGENTS.md names for one file);
`{file}` or `{tests}` is the spec file. Every run goes through run_tests.py.

"The same way": with `FILE::NAME`, the test is red in both runs; with a bare file,
both runs exit nonzero. Same-way is deliberately coarse; a base red for another
reason than the branch's is a human question the report names.

Baseline: one checkout at `--base` (a detached `git worktree`, removed at the end),
or `--base-root` (an existing checkout, already at the base; its HEAD is the SHA).
Results are cached per base SHA and spec in `<cache-dir>/<sha>.json` (default
`<git common dir>/asd-isolate`), so a later failure, or a later round on the same
base, never reruns a spec already run there. With `--vm`, pass `--base-root` and
`--base-workdir` (the checkout's path in the VM): a temporary host worktree is not
visible there.

Output, one line per spec and one summary:

    ISOLATE: <spec> — flake|pre-existing|attribute|unknown (<why>)
    ISOLATE: <n> specs — <a> attribute, <p> pre-existing, <f> flake, <u> unknown; base <sha12>
    TICKET-SUGGESTED: <spec> fails on <base> without this branch

`--log DOSSIER` appends the summary and every pre-existing/flake line to the Build log.
Exit 0 nothing to attribute, 1 at least one `attribute`, 2 usage or an `unknown`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def split_spec(spec: str) -> tuple[str, str | None]:
    """`FILE::NAME` -> (FILE, NAME); a bare file -> (FILE, None)."""
    if "::" in spec:
        f, n = spec.split("::", 1)
        return f, n or None
    return spec, None


def red(rc: int, text: str, name: str | None, outcomes) -> bool:
    """Did one run fail? With a name: that test's outcome (a nonzero exit with no line for it counts red)."""
    if name is None:
        return rc != 0
    got = outcomes(text, [name]).get(name)
    return got == "failed" or (got is None and rc != 0)


def classify(spec: str, branch_run, base_run, outcomes) -> tuple[str, str]:
    """(verdict, why). `branch_run(file)` and `base_run(file)` return (rc, log_text) or None when
    they could not run; `base_run` is only called when the branch run is red."""
    f, name = split_spec(spec)
    b = branch_run(f)
    if b is None:
        return "unknown", "the branch run did not start"
    if not red(b[0], b[1], name, outcomes):
        return "flake", "green alone on the branch"
    base = base_run(f)
    if base is None:
        return "unknown", "no baseline result"
    if red(base[0], base[1], name, outcomes):
        return "pre-existing", "red alone on the base too"
    return "attribute", "red alone on the branch, green alone on the base"


def cache_load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def cache_save(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def cached_base_run(cache_path: str, run):
    """Wrap `run(file) -> (rc, text)|None` so a file already run on this base SHA is read back.
    The cache keeps the exit code and the log's tail (enough for outcomes of a named test)."""
    data = cache_load(cache_path)

    def wrapped(f: str):
        hit = data.get(f)
        if hit:
            return hit["rc"], hit["text"]
        got = run(f)
        if got is not None:
            data[f] = {"rc": got[0], "text": got[1][-200000:]}
            cache_save(cache_path, data)
        return got
    return wrapped


def git(root: str, *a: str) -> str:
    return subprocess.run(["git", "-C", root, *a], capture_output=True, text=True, check=True).stdout.strip()


def make_run(args, root: str, workdir: str | None):
    """run(file) -> (rc, log)|None through run_tests.py in `root` (or `workdir` in the VM)."""
    def run(f: str):
        logp = os.path.join(tempfile.mkdtemp(prefix="asd-isolate-"), "run.log")
        cmd = [sys.executable, os.path.join(HERE, "run_tests.py"), "--log", logp]
        if args.vm:
            cmd += ["--vm", args.vm, "--workdir", workdir or root]
            if args.env_script:
                cmd += ["--env-script", args.env_script]
            if args.path_prepend:
                cmd += ["--path-prepend", args.path_prepend]
        else:
            cmd += ["--cwd", root]
        import flake_loop
        cmd += ["--", *flake_loop.expand(args.test_cmd.replace("{tests}", "{file}"), file=f)]
        try:
            rc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=args.timeout).returncode
        except (OSError, subprocess.TimeoutExpired):
            return None
        text = ""
        if os.path.isfile(logp):
            with open(logp, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        shutil.rmtree(os.path.dirname(logp), ignore_errors=True)
        return rc, text
    return run


def finish(lines: list[str], args, rc: int) -> int:
    for ln in lines:
        print(ln)
    if args.log:
        import dossier_edit
        keep = [ln for ln in lines if not ln.startswith("TICKET-SUGGESTED") and ("— attribute" not in ln)]
        print(dossier_edit.log_or_say(args.log, keep))
    return rc


def run(args) -> int:
    if not args.test_cmd or not args.specs or not args.base:
        print("isolate_failures: --base, --test-cmd and at least one spec are required", file=sys.stderr)
        return 2
    if args.vm and not (args.workdir and args.base_root and args.base_workdir):
        print("isolate_failures: --vm needs --workdir, --base-root and --base-workdir", file=sys.stderr)
        return 2
    import run_tests

    root = os.path.abspath(args.root)
    tmp_wt = None
    try:
        if args.base_root:
            base_root = os.path.abspath(args.base_root)
        else:
            base_root = tmp_wt = tempfile.mkdtemp(prefix="asd-isolate-base-")
            os.rmdir(tmp_wt)
        sha = git(root, "rev-parse", args.base)
        if args.base_root:
            have = git(base_root, "rev-parse", "HEAD")
            if have != sha:
                print(f"isolate_failures: --base-root is at {have[:12]}, not {sha[:12]}", file=sys.stderr)
                return 2
        cache_dir = args.cache_dir or os.path.join(os.path.abspath(os.path.join(root, git(root, "rev-parse", "--git-common-dir"))), "asd-isolate")
        base_run_raw = make_run(args, base_root, args.base_workdir)
        made = {"v": False}

        def base_run(f: str):
            if not args.base_root and not made["v"]:
                try:
                    git(root, "worktree", "add", "--detach", base_root, sha)
                except subprocess.CalledProcessError:
                    return None
                made["v"] = True
            return base_run_raw(f)

        base_cached = cached_base_run(os.path.join(cache_dir, f"{sha}.json"), base_run)
        branch_run = make_run(args, root, args.workdir)
        branch_memo: dict[str, object] = {}

        def branch_once(f: str):
            if f not in branch_memo:
                branch_memo[f] = branch_run(f)
            return branch_memo[f]

        lines, counts = [], {"attribute": 0, "pre-existing": 0, "flake": 0, "unknown": 0}
        tickets = []
        for spec in args.specs:
            verdict, why = classify(spec, branch_once, base_cached, run_tests.outcomes)
            counts[verdict] += 1
            lines.append(f"ISOLATE: {spec} — {verdict} ({why})")
            if verdict == "pre-existing":
                tickets.append(f"TICKET-SUGGESTED: {spec} fails on {args.base} without this branch")
        lines.append(f"ISOLATE: {len(args.specs)} specs — {counts['attribute']} attribute, {counts['pre-existing']} pre-existing, "
                     f"{counts['flake']} flake, {counts['unknown']} unknown; base {sha[:12]}")
        lines += tickets
        return finish(lines, args, 2 if counts["unknown"] else 1 if counts["attribute"] else 0)
    finally:
        if tmp_wt and os.path.isdir(tmp_wt):
            subprocess.run(["git", "-C", root, "worktree", "remove", "--force", tmp_wt], capture_output=True)
            shutil.rmtree(tmp_wt, ignore_errors=True)


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    import run_tests
    out = run_tests.outcomes
    PASS, FAIL = (0, ""), (1, "")
    calls: list[str] = []

    def mk(res):
        def r(f):
            calls.append(f)
            return res
        return r

    check("green alone is a flake", classify("a.py", mk(PASS), mk(FAIL), out)[0] == "flake")
    base_calls: list[str] = []
    classify("a.py", mk(PASS), lambda f: base_calls.append(f), out)
    check("flake never runs the base", base_calls == [])
    check("red both is pre-existing", classify("a.py", mk(FAIL), mk(FAIL), out)[0] == "pre-existing")
    check("red branch green base is attributed", classify("a.py", mk(FAIL), mk(PASS), out)[0] == "attribute")
    check("no baseline is unknown", classify("a.py", mk(FAIL), mk(None), out)[0] == "unknown")
    check("no branch run is unknown", classify("a.py", mk(None), mk(PASS), out)[0] == "unknown")
    check("spec split", split_spec("t/a.py::test_x") == ("t/a.py", "test_x") and split_spec("t/a.py") == ("t/a.py", None))
    log_fail = "t/a.py::test_x FAILED\nt/a.py::test_y PASSED\n"
    log_ok = "t/a.py::test_x PASSED\nt/a.py::test_y FAILED\n"
    check("named test red only where named", red(1, log_fail, "test_x", out) and not red(1, log_ok, "test_x", out))
    check("named: base red on another test only is attributed",
          classify("t/a.py::test_x", mk((1, log_fail)), mk((1, log_ok)), out)[0] == "attribute")
    check("named: same test red both is pre-existing",
          classify("t/a.py::test_x", mk((1, log_fail)), mk((1, log_fail)), out)[0] == "pre-existing")

    with tempfile.TemporaryDirectory() as td:
        cp = os.path.join(td, "c", "sha.json")
        n = {"c": 0}

        def slow(f):
            n["c"] += 1
            return 1, "boom"
        w = cached_base_run(cp, slow)
        w("a.py"), w("a.py")
        w2 = cached_base_run(cp, slow)
        check("cache hit within a run", n["c"] == 1)
        check("cache hit across runs", w2("a.py") == (1, "boom") and n["c"] == 1)
        check("cache miss runs", (w2("b.py"), n["c"] == 2)[1])
        check("unrunnable base is not cached", (cached_base_run(os.path.join(td, "u.json"), lambda f: None)("a.py") is None) and not os.path.exists(os.path.join(td, "u.json")))

        # end to end on a real repo: x.sh fails when FEATURE exists; y.sh fails always; z.sh never
        repo = os.path.join(td, "repo")
        os.makedirs(repo)
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e.invalid"}

        def g(*a):
            subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True, env=env)
        g("init", "-q", "-b", "main")
        for name, body in (("x.sh", "[ ! -e FEATURE ]"), ("y.sh", "false"), ("z.sh", "true")):
            with open(os.path.join(repo, name), "w") as fh:
                fh.write(body + "\n")
        g("add", "."), g("commit", "-qm", "base")
        g("checkout", "-qb", "feat")
        with open(os.path.join(repo, "FEATURE"), "w") as fh:
            fh.write("1\n")
        g("add", "."), g("commit", "-qm", "feature")
        buf = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", repo, "--base", "main", "--test-cmd", "bash {file}",
                              "x.sh", "y.sh", "z.sh"], capture_output=True, text=True, timeout=300)
        o = buf.stdout
        check("e2e attribute x", "ISOLATE: x.sh — attribute" in o)
        check("e2e pre-existing y", "ISOLATE: y.sh — pre-existing" in o and "TICKET-SUGGESTED: y.sh" in o)
        check("e2e flake z", "ISOLATE: z.sh — flake" in o)
        check("e2e exit 1 on attribute", buf.returncode == 1)
        check("e2e cache written", any(f.endswith(".json") for f in os.listdir(os.path.join(repo, ".git", "asd-isolate"))))
        check("e2e worktree removed", "asd-isolate-base" not in git(repo, "worktree", "list"))
        buf2 = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", repo, "--base", "main", "--test-cmd", "bash {file}", "y.sh"],
                              capture_output=True, text=True, timeout=300)
        check("e2e no attribute exits 0", buf2.returncode == 0 and "pre-existing" in buf2.stdout)
        check("usage error exits 2", main(["--base", "main"]) == 2)

    if failures:
        print("selftest FAILED: " + ", ".join(failures))
        return 1
    print("selftest ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("specs", nargs="*", metavar="SPEC")
    ap.add_argument("--root", default=os.getcwd(), help="the branch's working tree (default: here)")
    ap.add_argument("--base", help="the base ref: main, or the stub's target")
    ap.add_argument("--base-root", help="an existing checkout already at --base (default: a temporary detached worktree)")
    ap.add_argument("--test-cmd", help="the per-file test command; {file} or {tests} is the spec file")
    ap.add_argument("--cache-dir", help="baseline results per base SHA (default: <git common dir>/asd-isolate)")
    ap.add_argument("--timeout", type=float, default=900, help="seconds per run")
    ap.add_argument("--vm")
    ap.add_argument("--workdir")
    ap.add_argument("--base-workdir")
    ap.add_argument("--env-script")
    ap.add_argument("--path-prepend")
    ap.add_argument("--log", metavar="DOSSIER", help="append the ISOLATE: lines to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
