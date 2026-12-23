#!/usr/bin/env python3
"""Repeat the tests in the files that carry a flake-risk marker, under a throttled CPU.

flake_risk.py lists the lines that make a test likely to flake; a flaky test
that reaches the integration branch costs a full run there (65-75 minutes).
This script spends a few minutes earlier instead: it runs the tests of the
marked files again and again and reports every test that failed even once. A
file with no marker costs nothing. The load is faked cheaply: the test process
is throttled (a CPU quota, or the lowest priority) rather than the machine
loaded with a burner, which squeezes the same timing windows a busy CI host
does. A test that fails any repeat is a flaky or broken test and goes back to
its author. The loop proves nothing about a test it never ran.

The loop is off unless the repository profile sets `tests.flake_loop: final_head` (`/work-on` Phase 9 then
runs it once, on the final head). Off, it prints and logs
`FLAKE-LOOP: skipped — disabled by repo profile (tests.flake_loop)` and runs nothing.

# Usage

    flake_loop.py --root X --test-cmd 'cargo test -p flush {test}' FILE ...
    flake_loop.py --root X --test-cmd 'pytest {file} -p randomly -p "randomly_seed={seed}"' \\
        [--repeats 20] [--tier unit|stack] [--stack-repeats 5] [--timeout 900] \\
        [--throttle auto|cgroup|nice|none] [--cpu-quota 20] [--nice-env RUST_TEST_THREADS=32] \\
        [--vm NAME --workdir DIR [--env-script FILE] [--path-prepend DIR]] [--log DOSSIER] FILE ...
    flake_loop.py --selftest

`FILE ...` are the test files this build added or changed (the ones flake_risk.py
scans); the repo's `.flake-risk-exempt.md` applies as there. The command runs
through run_tests.py (the repository's one door to run tests, `--vm` and all).
Placeholders in `--test-cmd`: `{test}` one run per test name, `{file}` one run
per marked file, `{seed}` a fresh seed per repeat (put it in the runner's
shuffle option, so the order changes between repeats; without it the order is
fixed and a line says so). With neither `{test}` nor `{file}` the command runs
once per repeat and each test of the marked files is judged from the log.

Throttle (`--throttle`, default `auto`): `cgroup` is `systemd-run --user --scope
--quiet -p CPUQuota=<pct>%` and needs Linux, systemd-run and a cpu controller
the user manager may set; `nice` is `nice -n 19`, with each `--nice-env K=V`
added (raise the runner's parallelism there: a niced process alone is not
slow); `none` is no throttle; `auto` picks `cgroup` where a probe of it works
and `nice` otherwise. The platform is the one the command runs on: with `--vm`
the probe runs inside the VM, so a macOS host with a Linux VM can use cgroup.
It prints `FLAKE-LOOP: throttle <mode> — <why>` and never fails because a
throttle is unavailable.

Prints `<passed>/<total>  <test>` per test (failing ones first), then one line:

    FLAKE-LOOP: <t> tests x <n> repeats, <f> flaky (<names>)
    FLAKE-LOOP: clean — <t> tests x <n> repeats; throttle <mode>
    FLAKE-LOOP: skipped — no flake-risk marker

A repeat that exits non-zero with no per-test result line (the host died, the build broke, the
runner crashed) is a whole-run failure, not a failure of every test. It prints
`RUN-FAILED repeat <i> unit <u>: exit <rc> ...` with the run's last lines and the path of its kept
log (the exit status is the log's first line), counts toward no test's flaky count, and is
reported on its own line:

    WHOLE-RUN-FAILURES: <n> of <m>

`--log DOSSIER` appends the FLAKE-LOOP line (and the WHOLE-RUN-FAILURES line) to the dossier's `## Build log`.
Exit 0 clean or skipped, 1 a test failed at least once or a run failed whole (nothing was
proved for it: run again), 2 usage or surprise.
Cost: a unit test run takes seconds to a couple of minutes per repeat; the
stack tier is capped at `--stack-repeats` (5).
"""

from __future__ import annotations

import argparse
import os
import random
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

NICE_LEVEL = "19"


def marked_files(paths: list[str], use_tables: bool = True) -> list[str]:
    """The files that carry at least one flake-risk marker the exempt table does not clear."""
    import flake_risk

    cache: dict[str, str | None] = {}
    tables: dict[str, list[dict]] = {}
    out = []
    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        table = flake_risk.find_table(path, cache) if use_tables else None
        if table and table not in tables:
            tables[table] = flake_risk.load_exempt(table)
        norm = os.path.normpath(os.path.abspath(path))
        own = [r for r in tables.get(table, []) if r["path"] == norm]
        for _number, kind, line in flake_risk.markers(text, path.endswith(".py")):
            if not any(r["kind"] in (kind, "*") and r["contains"] in line for r in own):
                out.append(path)
                break
    return out


def throttle_argv(mode: str, quota: int = 20, nice_env: list[str] | None = None) -> list[str]:
    """The words put before the test command for one throttle mode (empty for `none`)."""
    if mode == "cgroup":
        return ["systemd-run", "--user", "--scope", "--quiet", "-p", f"CPUQuota={quota}%"]
    if mode == "nice":
        return (["env", *nice_env] if nice_env else []) + ["nice", "-n", NICE_LEVEL]
    if mode == "none":
        return []
    raise ValueError(f"unknown throttle mode {mode!r}")


def choose_throttle(requested: str, quota: int, nice_env: list[str], where: str, probe) -> tuple[str, str]:
    """(mode, why) for a request. `where` is the kernel name the command runs on (`Linux`, `Darwin`);
    `probe(argv) -> bool` runs a command on that machine. `auto` takes cgroup only on Linux when the
    systemd-run probe passes, else nice, else none; an explicit `cgroup` that cannot work falls back too."""
    if requested == "none":
        return "none", "asked for no throttle"
    if requested in ("auto", "cgroup"):
        if where != "Linux":
            why = f"no cgroup on {where or 'an unknown platform'}"
        elif not probe(["systemd-run", "--version"]):
            why = "systemd-run is not available"
        elif not probe(throttle_argv("cgroup", quota) + ["true"]):
            why = "systemd-run refused a user-scope CPU quota (cpu controller not delegated?)"
        else:
            return "cgroup", f"CPUQuota={quota}% on {where}"
        if probe(["nice", "-n", NICE_LEVEL, "true"]):
            return "nice", f"{why}; nice -n {NICE_LEVEL}" + (f" with {' '.join(nice_env)}" if nice_env else "")
        return "none", f"{why}; nice is not available either"
    if probe(["nice", "-n", NICE_LEVEL, "true"]):
        return "nice", f"nice -n {NICE_LEVEL}" + (f" with {' '.join(nice_env)}" if nice_env else "")
    return "none", "nice is not available"


def expand(template: str, test: str | None = None, file: str | None = None, seed: int | None = None) -> list[str]:
    """The command's words with the placeholders filled in (each word kept whole, so a name with a
    space or a quote stays one argument)."""
    out = []
    for word in shlex.split(template):
        if test is not None:
            word = word.replace("{test}", test)
        if file is not None:
            word = word.replace("{file}", file)
        if seed is not None:
            word = word.replace("{seed}", str(seed))
        out.append(word)
    return out


def summary_line(results: dict[str, list[int]], repeats: int) -> str:
    bad = [f"{n} {p}/{t}" for n, (p, t) in results.items() if p < t]
    if bad:
        return f"FLAKE-LOOP: {len(results)} tests x {repeats} repeats, {len(bad)} flaky ({', '.join(bad)})"
    return f"FLAKE-LOOP: clean — {len(results)} tests x {repeats} repeats"


def whole_run_failed(rc: int, log_text: str, names: list[str], outcomes) -> bool:
    """True when the run exited non-zero and its log holds no result line for any of the names: the
    host, the build or the runner died, and the run says nothing about a single test."""
    return rc != 0 and all(o is None for o in outcomes(log_text, names).values())


def judge(rc: int, log_text: str, names: list[str], outcomes) -> dict[str, bool]:
    """name -> passed for one run. A name the log marks failed failed; with a nonzero exit and no result
    line for it (a compile or collection error) it failed too; otherwise it passed."""
    got = outcomes(log_text, names)
    return {n: not (o == "failed" or (o is None and rc != 0)) for n, o in got.items()}


def run_loop(units: list[tuple[list[str], list[str]]], repeats: int, runner, outcomes, seeds: list[int | None] | None = None,
             build=None, whole_runs: list[dict] | None = None, keep_dir: str | None = None) -> dict[str, list[int]]:
    """units: [(names, argv-template-key)]. For every repeat and unit, `runner(argv) -> (rc, log_text)`
    runs one command; `build(unit_index, seed)` gives its argv. Returns name -> [passed, total].
    A run that exits non-zero with no per-test line is a whole-run failure: it is appended to
    `whole_runs` as {repeat, unit, rc, tail, log}, its log (exit status first) is kept in `keep_dir`
    when given, and it counts toward no test's passed or total."""
    results: dict[str, list[int]] = {}
    for i in range(repeats):
        seed = seeds[i] if seeds else None
        for u, (names, _key) in enumerate(units):
            rc, text = runner(build(u, seed))
            if whole_run_failed(rc, text, names, outcomes):
                if whole_runs is not None:
                    whole_runs.append(keep_whole_run(i + 1, u, names, rc, text, keep_dir))
                continue
            for n, ok in judge(rc, text, names, outcomes).items():
                row = results.setdefault(n, [0, 0])
                row[0] += 1 if ok else 0
                row[1] += 1
    return results


def keep_whole_run(repeat: int, unit: int, names: list[str], rc: int, text: str, keep_dir: str | None) -> dict:
    """The record of one whole-run failure; its log goes to `keep_dir` with the exit status on top."""
    tail = [ln for ln in text.splitlines() if ln.strip()][-5:]
    path = None
    if keep_dir:
        os.makedirs(keep_dir, exist_ok=True)
        path = os.path.join(keep_dir, f"run-{repeat}-unit-{unit + 1}.log")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"exit status: {rc}\ntests: {', '.join(names)}\n---\n{text}")
    return {"repeat": repeat, "unit": unit, "rc": rc, "tail": tail, "log": path}


def whole_run_lines(whole_runs: list[dict], total_runs: int) -> list[str]:
    """The report lines: one `RUN-FAILED` line per run (status, kept log, last lines), then the count."""
    out = []
    for w in whole_runs:
        where = f"; log kept at {w['log']}" if w["log"] else ""
        out.append(f"RUN-FAILED repeat {w['repeat']} unit {w['unit'] + 1}: exit {w['rc']}, no per-test line{where}")
        out += [f"    | {ln[:200]}" for ln in w["tail"]]
    out.append(f"WHOLE-RUN-FAILURES: {len(whole_runs)} of {total_runs}")
    return out


def runner_command(args, logp: str) -> list[str]:
    """The run_tests.py command line up to `--`. `--env-script` and `--path-prepend` go in for a local run and a VM run alike."""
    cmd = [sys.executable, os.path.join(HERE, "run_tests.py"), "--log", logp]
    if args.vm:
        cmd += ["--vm", args.vm, "--workdir", args.workdir]
    else:
        cmd += ["--cwd", args.root]
    if args.env_script:
        cmd += ["--env-script", args.env_script]
    if args.path_prepend:
        cmd += ["--path-prepend", args.path_prepend]
    return cmd


def make_runner(args, prefix: list[str]):
    """The real runner: run_tests.py (`--vm`, `--cwd`, log) around the throttled command."""
    def runner(argv: list[str]) -> tuple[int, str]:
        logp = os.path.join(tempfile.mkdtemp(prefix="asd-flakeloop-"), "run.log")
        cmd = runner_command(args, logp) + ["--", *prefix, *argv]
        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=args.timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = 124
        text = ""
        if os.path.isfile(logp):
            with open(logp, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        shutil.rmtree(os.path.dirname(logp), ignore_errors=True)
        return rc, text
    return runner


def make_probe(args):
    """Run a short command on the machine the tests run on: the VM with `--vm`, else here."""
    def probe(argv: list[str]) -> bool:
        cmd = ["limactl", "shell", args.vm, "--", *argv] if args.vm else argv
        try:
            return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return probe


def kernel_name(args) -> str:
    cmd = ["limactl", "shell", args.vm, "--", "uname", "-s"] if args.vm else ["uname", "-s"]
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def run(args) -> int:
    import repo_profile

    try:
        mode_on = repo_profile.load(os.path.abspath(args.root))["tests"]["flake_loop"] != "off"
    except repo_profile.ProfileError as e:
        print(f"flake_loop: profile error: {e}", file=sys.stderr)
        return 2
    if not mode_on:
        return finish("FLAKE-LOOP: skipped — disabled by repo profile (tests.flake_loop)", args, 0)
    if not args.test_cmd or not args.files:
        print("flake_loop: --test-cmd and at least one test file are required", file=sys.stderr)
        return 2
    if args.vm and not args.workdir:
        print("flake_loop: --vm requires --workdir", file=sys.stderr)
        return 2
    root = os.path.abspath(args.root)
    paths = [f if os.path.isabs(f) else os.path.join(root, f) for f in args.files]
    missing = [f for f in paths if not os.path.isfile(f)]
    if missing:
        print(f"flake_loop: no such test file: {missing[0]}", file=sys.stderr)
        return 2
    marked = marked_files(paths, use_tables=not args.no_exempt)
    if not marked:
        return finish("FLAKE-LOOP: skipped — no flake-risk marker", args, 0)
    import run_tests
    import strength_gate_prep as sgp

    names_by_file = {}
    for f in marked:
        with open(f, encoding="utf-8", errors="replace") as fh:
            names_by_file[f] = sgp.test_names(fh.read())
    repeats = min(args.repeats, args.stack_repeats) if args.tier == "stack" else args.repeats
    tmpl = args.test_cmd
    if "{test}" in tmpl:
        units = [([n], f) for f, ns in names_by_file.items() for n in ns]
    elif "{file}" in tmpl:
        units = [(ns, f) for f, ns in names_by_file.items() if ns]
    else:
        units = [([n for ns in names_by_file.values() for n in ns], "")]
    units = [(ns, k) for ns, k in units if ns]
    if not units:
        print("flake_loop: the marked files hold no test name this script can read", file=sys.stderr)
        return 2
    mode, why = choose_throttle(args.throttle, args.cpu_quota, args.nice_env, kernel_name(args), make_probe(args))
    print(f"FLAKE-LOOP: throttle {mode} — {why}")
    prefix = throttle_argv(mode, args.cpu_quota, args.nice_env)
    base = args.seed if args.seed is not None else int(time.time())
    seeds = [base + i for i in range(repeats)] if "{seed}" in tmpl else None
    if seeds is None:
        print("FLAKE-LOOP: order — not shuffled (no {seed} in --test-cmd)")

    def build(u: int, seed: int | None) -> list[str]:
        names, key = units[u]
        return expand(tmpl, test=names[0] if "{test}" in tmpl else None, file=key if "{file}" in tmpl else None, seed=seed)

    whole_runs: list[dict] = []
    keep_dir = os.path.join(tempfile.gettempdir(), f"asd-flakeloop-failed-{os.getpid()}")
    results = run_loop(units, repeats, make_runner(args, prefix), run_tests.outcomes, seeds, build, whole_runs, keep_dir)
    for n, (p, t) in sorted(results.items(), key=lambda kv: (kv[1][0] == kv[1][1], kv[0])):
        print(f"{p}/{t}  {n}")
    line = summary_line(results, repeats) + f"; throttle {mode}"
    extra: list[str] = []
    if whole_runs:
        report = whole_run_lines(whole_runs, repeats * len(units))
        for out_line in report:
            print(out_line)
        extra = [report[-1]]
        if not results:
            line = f"FLAKE-LOOP: no result — every run failed whole; {len(units)} units x {repeats} repeats; throttle {mode}"
    flaky = any(p < t for p, t in results.values())
    return finish(line, args, 1 if flaky or whole_runs else 0, extra)


def finish(line: str, args, rc: int, extra: list[str] | None = None) -> int:
    print(line)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [line, *(extra or [])]))
    return rc


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    check("cgroup argv", throttle_argv("cgroup", 25) == ["systemd-run", "--user", "--scope", "--quiet", "-p", "CPUQuota=25%"])
    check("nice argv", throttle_argv("nice") == ["nice", "-n", "19"])
    check("nice argv with env", throttle_argv("nice", nice_env=["RUST_TEST_THREADS=32"]) == ["env", "RUST_TEST_THREADS=32", "nice", "-n", "19"])
    check("none argv", throttle_argv("none") == [])
    try:
        throttle_argv("docker")
        check("unknown mode refused", False)
    except ValueError:
        pass
    ok_all = lambda argv: True
    no_systemd = lambda argv: argv[0] != "systemd-run"
    no_scope = lambda argv: "--scope" not in argv
    none_at_all = lambda argv: False
    check("auto on Linux takes cgroup", choose_throttle("auto", 20, [], "Linux", ok_all)[0] == "cgroup")
    mode, why = choose_throttle("auto", 20, [], "Darwin", ok_all)
    check("auto on macOS falls back to nice and says why", mode == "nice" and "no cgroup on Darwin" in why)
    check("no systemd-run falls back", choose_throttle("auto", 20, [], "Linux", no_systemd)[0] == "nice")
    check("a refused scope falls back", choose_throttle("cgroup", 20, [], "Linux", no_scope)[0] == "nice")
    check("nothing available is none, not a failure", choose_throttle("auto", 20, [], "Darwin", none_at_all)[0] == "none")
    check("explicit nice", choose_throttle("nice", 20, ["A=1"], "Linux", ok_all)[0] == "nice")
    check("explicit none", choose_throttle("none", 20, [], "Linux", ok_all) == ("none", "asked for no throttle"))
    check("expand fills the placeholders", expand("t {test} {file} s={seed}", "a b", "f.py", 7) == ["t", "a b", "f.py", "s=7"])
    check("summary flaky", summary_line({"a": [3, 5], "b": [5, 5]}, 5) == "FLAKE-LOOP: 2 tests x 5 repeats, 1 flaky (a 3/5)")
    check("summary clean", summary_line({"a": [5, 5]}, 5) == "FLAKE-LOOP: clean — 1 tests x 5 repeats")

    import run_tests

    # a fake command that fails on the 3rd repeat
    calls = {"n": 0}

    def fake(argv):
        calls["n"] += 1
        if calls["n"] == 3:
            return 101, "test one ... FAILED\ntest two ... ok\n"
        return 0, "test one ... ok\ntest two ... ok\n"

    res = run_loop([(["one", "two"], "")], 5, fake, run_tests.outcomes, [1, 2, 3, 4, 5], lambda u, s: ["cmd", str(s)])
    check("fails on the 3rd repeat", res == {"one": [4, 5], "two": [5, 5]})
    check("flaky line names the test", "1 flaky (one 4/5)" in summary_line(res, 5))
    res = run_loop([(["one"], "")], 2, lambda a: (101, "error[E0432]: unresolved import\n"), run_tests.outcomes, None, lambda u, s: [])
    check("a run with no per-test line is no test's failure", res == {})
    with tempfile.TemporaryDirectory() as kd:
        # 5 repeats of 2 tests; repeats 2 and 4 die with an empty log (a segfaulted shell), repeat 3 flakes one test
        seq = iter([(0, "test one ... ok\ntest two ... ok\n"), (139, ""), (101, "test one ... FAILED\ntest two ... ok\n"),
                    (139, "Segmentation fault\n"), (0, "test one ... ok\ntest two ... ok\n")])
        wr: list[dict] = []
        res = run_loop([(["one", "two"], "")], 5, lambda a: next(seq), run_tests.outcomes, None, lambda u, s: [], wr, kd)
        check("whole-run failures are not counted per test", res == {"one": [2, 3], "two": [3, 3]})
        check("whole-run failures are recorded", [w["repeat"] for w in wr] == [2, 4] and wr[1]["rc"] == 139)
        kept = open(wr[1]["log"]).read() if wr[1]["log"] else ""
        check("whole-run failure logs are kept with the exit status", all(w["log"] and os.path.isfile(w["log"]) for w in wr)
              and kept.startswith("exit status: 139\n") and "Segmentation fault" in kept)
        check("whole-run lines", whole_run_lines(wr, 5)[-1] == "WHOLE-RUN-FAILURES: 2 of 5"
              and any(ln.startswith("RUN-FAILED repeat 2") for ln in whole_run_lines(wr, 5)))
        seq = iter([(1, "")] * 3 + [(0, "test one ... ok\n")] * 2)
        wr = []
        res = run_loop([(["one"], "")], 5, lambda a: next(seq), run_tests.outcomes, None, lambda u, s: [], wr, kd)
        check("empty logs with exit 1: 0 flaky, whole-run failures equal those repeats", res == {"one": [2, 2]} and len(wr) == 3)

    with tempfile.TemporaryDirectory() as tmp:
        quiet = os.path.join(tmp, "quiet_test.py")
        noisy = os.path.join(tmp, "noisy_test.py")
        with open(quiet, "w") as fh:
            fh.write("def test_quiet():\n    assert 1 + 1 == 2\n")
        with open(noisy, "w") as fh:
            fh.write("import time\n\ndef test_noisy():\n    time.sleep(0.2)\n    assert True\n")
        check("marker selection keeps the marked file only", marked_files([quiet, noisy]) == [noisy])

        class A:
            pass

        a = A()
        a.root, a.files, a.test_cmd, a.repeats, a.stack_repeats, a.tier = tmp, [quiet], "true", 2, 5, "unit"
        a.timeout, a.throttle, a.cpu_quota, a.nice_env, a.vm, a.workdir = 60, "none", 20, [], None, None
        a.env_script = a.path_prepend = a.log = a.seed = None
        a.no_exempt = False
        import io
        import contextlib
        profile = os.path.join(tmp, "profile.json")
        saved_profile = os.environ.get("ASD_PROFILE")
        os.environ["ASD_PROFILE"] = profile
        with open(profile, "w") as fh:
            fh.write('{"tests": {"flake_loop": "final_head"}}')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run(a)
        check("no marker: skipped, exit 0", rc == 0 and buf.getvalue().strip() == "FLAKE-LOOP: skipped — no flake-risk marker")

        # end to end through run_tests.py: pytest-style lines, failing on the 3rd run
        counter = os.path.join(tmp, "count")
        script = os.path.join(tmp, "fake.sh")
        with open(script, "w") as fh:
            fh.write(f'echo x >> "{counter}"; n=$(wc -l < "{counter}")\n'
                     'if [ "$n" -eq 3 ]; then echo "t.py::test_noisy FAILED"; exit 1; fi\n'
                     'echo "t.py::test_noisy PASSED"; exit 0\n')
        a.files, a.test_cmd, a.repeats = [noisy], f"sh {script}", 4
        with open(profile, "w") as fh:
            fh.write("{}")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run(a)
        check("tests.flake_loop off (the default): skipped, nothing runs", rc == 0 and not os.path.exists(counter)
              and buf.getvalue().strip() == "FLAKE-LOOP: skipped — disabled by repo profile (tests.flake_loop)")
        if os.path.exists(counter):
            os.remove(counter)
        with open(profile, "w") as fh:
            fh.write('{"tests": {"flake_loop": "final_head"}}')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run(a)
        out = buf.getvalue()
        check("end to end: a failure on the 3rd run is flaky, exit 1", rc == 1 and "3/4  test_noisy" in out
              and "FLAKE-LOOP: 1 tests x 4 repeats, 1 flaky (test_noisy 3/4)" in out)
        check("throttle line printed", "FLAKE-LOOP: throttle none" in out and "not shuffled" in out)
        dossier = os.path.join(tmp, "D.md")
        with open(dossier, "w") as fh:
            fh.write("---\nid: W-1\n---\n## Build log\n- start\n")
        a.test_cmd, a.repeats, a.log = f"sh {script}", 1, dossier
        with contextlib.redirect_stdout(io.StringIO()):
            rc = run(a)
        with open(dossier) as fh:
            logged = fh.read()
        check("--log appends the line", rc == 0 and "FLAKE-LOOP: clean — 1 tests x 1 repeats; throttle " in logged)
        if saved_profile is None:
            os.environ.pop("ASD_PROFILE")
        else:
            os.environ["ASD_PROFILE"] = saved_profile

    # #818: --env-script and --path-prepend reach run_tests.py in both branches, and a local `nice` run resolves a prepended binary
    class B:
        pass

    b = B()
    b.root, b.vm, b.workdir, b.env_script, b.path_prepend = "/r", None, None, "/e.sh", "/p"
    local = runner_command(b, "/l")
    check("local run passes --env-script", local[local.index("--env-script") + 1] == "/e.sh" and "--cwd" in local)
    check("local run passes --path-prepend", local[local.index("--path-prepend") + 1] == "/p")
    b.vm, b.workdir = "vm1", "/w"
    remote = runner_command(b, "/l")
    check("VM run passes both flags", "--env-script" in remote and "--path-prepend" in remote and "--vm" in remote and "--cwd" not in remote)
    b.env_script = b.path_prepend = None
    check("no flag given, none passed", "--env-script" not in runner_command(b, "/l") and "--path-prepend" not in runner_command(b, "/l"))
    with tempfile.TemporaryDirectory() as tmp:
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        tool = os.path.join(bindir, "zz-flake-tool")
        with open(tool, "w") as fh:
            fh.write("#!/bin/sh\necho 'zz.py::test_tool PASSED'\n")
        os.chmod(tool, 0o755)
        envf = os.path.join(tmp, "env.sh")
        with open(envf, "w") as fh:
            fh.write(f'export PATH="{bindir}:$PATH"\n')
        for label, kw in (("--path-prepend", {"path_prepend": bindir}), ("--env-script", {"env_script": envf})):
            c = B()
            c.root, c.vm, c.workdir, c.timeout, c.env_script, c.path_prepend = tmp, None, None, 60, None, None
            for k, v in kw.items():
                setattr(c, k, v)
            rc, text = make_runner(c, throttle_argv("nice"))(["zz-flake-tool"])
            check(f"local nice run resolves a binary only on the {label} path", rc == 0 and "test_tool" in text)
        c.env_script = c.path_prepend = None
        rc, _ = make_runner(c, throttle_argv("nice"))(["zz-flake-tool"])
        check("without the flags the same binary is not found", rc != 0)

    if failures:
        print("flake_loop selftest FAILED: " + "; ".join(failures))
        return 1
    print("flake_loop selftest OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*", metavar="FILE")
    ap.add_argument("--root", default=os.getcwd(), help="the working tree X the tests run in (default: here)")
    ap.add_argument("--test-cmd", help="the command per run; {test}, {file}, {seed} placeholders")
    ap.add_argument("--repeats", type=int, default=20)
    ap.add_argument("--stack-repeats", type=int, default=5, help="repeats at most with --tier stack")
    ap.add_argument("--tier", choices=("unit", "stack"), default="unit")
    ap.add_argument("--timeout", type=float, default=900, help="seconds per run")
    ap.add_argument("--throttle", choices=("auto", "cgroup", "nice", "none"), default="auto")
    ap.add_argument("--cpu-quota", type=int, default=20, help="percent of one CPU for --throttle cgroup")
    ap.add_argument("--nice-env", action="append", default=[], metavar="K=V", help="env set under --throttle nice (repeatable)")
    ap.add_argument("--seed", type=int, help="first {seed} (default: the clock)")
    ap.add_argument("--vm", help="run through run_tests.py --vm NAME")
    ap.add_argument("--workdir")
    ap.add_argument("--env-script")
    ap.add_argument("--path-prepend")
    ap.add_argument("--no-exempt", action="store_true", help="ignore the flake-risk exempt tables")
    ap.add_argument("--log", metavar="DOSSIER", help="append the FLAKE-LOOP: line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
