#!/usr/bin/env python3
"""Produce the coverage file `rf_coverage.py` reads, once per dossier review, for the diff's tests only.

`rf_coverage.py` never runs tests; with no coverage file its fact says "no data". This script is
the producer: Phase 7 runs it ONCE before the first round's context map is built (never per
round, never per lens), on the tests related to the reviewed change, and the file it leaves is
what every lens's fact reads. It NEVER fails the review: each failure path prints one reason on
stderr and exits 0 (with `--log DOSSIER` the reason also lands in `## Build log`).

# Usage

    review_coverage_run.py --root DIR --base SHA [--head HEAD] [--timeout 900] [--force]
                           [--cmd TEMPLATE] [--max-test-projects 4] [--out FILE.json] [--log DOSSIER]
    review_coverage_run.py --selftest

# Once only

A stamp (`asd-coverage-run.json` in the repo's git directory, so never tracked and one per
worktree) holds the head SHA, the selected tests, the outputs and the outcome. A stamp for the
same head means: do nothing and say so (`already ran`). `--force` runs again. A run that found
no tool (nothing executed) leaves no stamp, so installing the tool makes the next call run.

# Which tests (from `git diff --name-only base..head`, deletions left out)

- Rust: each changed file maps to the nearest `Cargo.toml` upward with a `[package]`; one `-p`
  per package: `cargo llvm-cov nextest` (`cargo llvm-cov test` without nextest) with
  `--ignore-run-fail --lcov --output-path target/llvm-cov/lcov.info`. The repo's own nextest
  default profile keeps live-service binaries out; nothing here starts a broker, a database or a VM.
  No `cargo llvm-cov`: no file, reason logged.
- C#: each changed file maps to the nearest `.csproj`; the test projects are the changed project
  itself when it is one, `<Project>.Tests` (also `.Test`, `.UnitTests`), and every test project
  that has a `ProjectReference` to it; integration, E2E, acceptance and functional test projects
  are left out; at most `--max-test-projects`. With `dotnet-coverage` on PATH (not on macOS, where
  its profiler does not exist and it collects nothing; an empty result is deleted and reported) each runs under
  `dotnet-coverage collect -f cobertura -o coverage/<project>/coverage.cobertura.xml` (no repo
  change needed); else, when the test project references `coverlet.collector`,
  `dotnet test --collect:"XPlat Code Coverage" --results-directory TestResults/coverage/<project>`
  (not under Microsoft.Testing.Platform, where `global.json` makes `dotnet test` take `--project`
  and only `dotnet-coverage` applies).
  Both land where `rf_coverage.py` merges them. Neither tool: no file, reason logged.
- Python: with `pytest` and `pytest_cov` importable in the repo's interpreter (`.venv/bin/python`,
  else the current one): `tests/test_<module>.py`-style files for the changed modules plus the
  changed test files, `--cov --cov-report=xml:coverage.xml`.

# The repo's own command

`--cmd`, else `ASD_COVERAGE_CMD`, else the first non-comment line of `.coverage-command` at the
repo root replaces the selection above (the selection still fills the placeholders). A shell line
with `{p_args}` (`-p a -p b`), `{packages}`, `{projects}` (test projects), `{tests}` (Python test
files), `{files}` (changed files) and `{out}` (`coverage/lcov.info`).

# Limits

`--timeout` (default 900 s) is a hard limit over the whole run; on expiry the process tree is
killed and whatever coverage was written stays. A failing or timed-out test run keeps its file.

Prints what ran, how long and where the file is (`COVERAGE-RUN: ...`). No third-party imports.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Callable

import code_nav
import review_signals as rs

STAMP_NAME = "asd-coverage-run.json"
OVERRIDE_FILE = ".coverage-command"
OVERRIDE_ENV = "ASD_COVERAGE_CMD"
RUST_OUT = "target/llvm-cov/lcov.info"
GENERIC_OUT = "coverage/lcov.info"
PY_OUT = "coverage.xml"
NOT_UNIT = re.compile(r"integration|e2e|acceptance|functional|endtoend|\.stack|loadtest", re.I)
TEST_PROJ = re.compile(r"tests?(\.|$)|\.tests?$|unittests?", re.I)
WALK_DEPTH = 8
TAIL = 600

# runner(argv or shell string, cwd, seconds) -> (exit code, output tail, timed out)
Runner = Callable[[object, str, float], tuple[int, str, bool]]


def real_run(cmd: object, cwd: str, seconds: float) -> tuple[int, str, bool]:
    """Run `cmd` in its own process group; on the deadline kill the whole tree."""
    with tempfile.TemporaryFile() as sink:
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, shell=isinstance(cmd, str), stdout=sink,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as err:
            return 127, str(err), False
        timed_out = False
        try:
            proc.wait(timeout=max(seconds, 1))
        except subprocess.TimeoutExpired:
            timed_out = True
            with_kill(proc)
        sink.seek(0)
        text = sink.read()[-TAIL:].decode("utf-8", "replace")
        return (proc.returncode if proc.returncode is not None else -9), text, timed_out


def with_kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


# ---- the stamp ---------------------------------------------------------------------------------

def stamp_path(root: str) -> str:
    try:
        p = rs.git(root, "rev-parse", "--git-path", STAMP_NAME).strip()
    except ValueError:
        return os.path.join(root, ".git", STAMP_NAME)
    return p if os.path.isabs(p) else os.path.join(root, p)


def read_stamp(root: str) -> dict | None:
    try:
        with open(stamp_path(root), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_stamp(root: str, data: dict) -> None:
    p = stamp_path(root)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
    except OSError:
        pass


# ---- selection ---------------------------------------------------------------------------------

def changed_files(root: str, base: str, head: str) -> list[str]:
    out = rs.git(root, "diff", "--name-only", "--diff-filter=d", f"{base}..{head}")
    return [p for p in out.splitlines() if p]


def cargo_package(root: str, rel: str) -> tuple[str, str] | None:
    """(package name, its directory) for the nearest Cargo.toml upward that has a [package]."""
    d = os.path.dirname(rel)
    while True:
        toml = os.path.join(root, d, "Cargo.toml")
        if os.path.isfile(toml):
            try:
                text = open(toml, encoding="utf-8", errors="replace").read()
            except OSError:
                text = ""
            m = re.search(r"^\[package\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
            if m:
                n = re.search(r'^name\s*=\s*"([^"]+)"', m.group(1), re.M)
                if n:
                    return n.group(1), d
        if not d:
            return None
        d = os.path.dirname(d)


def rust_packages(root: str, files: list[str]) -> list[str]:
    found: dict[str, None] = {}
    for f in files:
        if f.endswith((".rs", "Cargo.toml", "build.rs")):
            p = cargo_package(root, f)
            if p:
                found[p[0]] = None
    return sorted(found)


def csproj_in(root: str, d: str) -> str | None:
    try:
        names = sorted(n for n in os.listdir(os.path.join(root, d)) if n.endswith((".csproj", ".fsproj")))
    except OSError:
        return None
    return os.path.join(d, names[0]) if names else None


def owning_project(root: str, rel: str) -> str | None:
    d = os.path.dirname(rel)
    while True:
        p = csproj_in(root, d)
        if p:
            return p
        if not d:
            return None
        d = os.path.dirname(d)


def all_projects(root: str) -> list[str]:
    skip = set(code_nav.SKIP_DIRS) | {"bin", "obj", "TestResults", "packages"}
    out: list[str] = []
    for dirpath, dirs, files in os.walk(root):
        depth = 0 if dirpath == root else os.path.relpath(dirpath, root).count(os.sep) + 1
        dirs[:] = sorted(d for d in dirs if d not in skip) if depth < WALK_DEPTH else []
        out += [os.path.relpath(os.path.join(dirpath, f), root) for f in files if f.endswith((".csproj", ".fsproj"))]
    return sorted(out)


def stem(proj: str) -> str:
    return os.path.splitext(os.path.basename(proj))[0]


def is_test_project(proj: str) -> bool:
    return bool(TEST_PROJ.search(stem(proj))) and not NOT_UNIT.search(stem(proj))


def dotnet_tests(root: str, files: list[str], cap: int) -> list[str]:
    """Test projects related to the changed projects: the project itself, `<P>.Tests`, referencers."""
    changed: dict[str, None] = {}
    for f in files:
        if f.endswith((".cs", ".fs", ".csproj", ".fsproj")):
            p = owning_project(root, f)
            if p:
                changed[p] = None
    if not changed:
        return []
    projects = all_projects(root)
    tests = [p for p in projects if is_test_project(p)]
    direct: dict[str, None] = {}
    refs: dict[str, None] = {}
    for c in changed:
        s = stem(c)
        if c in tests:
            direct[c] = None
        for t in tests:
            if stem(t) in (f"{s}.Tests", f"{s}.Test", f"{s}.UnitTests", f"{s}Tests"):
                direct[t] = None
    for t in tests:
        try:
            text = open(os.path.join(root, t), encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for ref in re.findall(r'ProjectReference\s+Include="([^"]+)"', text):
            if any(stem(ref.replace("\\", "/")) == stem(c) for c in changed):
                refs[t] = None
    return list(dict.fromkeys([*direct, *refs]))[:cap]


def py_tests(root: str, files: list[str]) -> list[str]:
    """Changed test files plus `test_<module>.py` / `<module>_test.py` for each changed module."""
    wanted = {}
    out: dict[str, None] = {}
    for f in files:
        if not f.endswith(".py"):
            continue
        base = os.path.basename(f)
        if base.startswith("test_") or base.endswith("_test.py") or "/tests/" in "/" + f:
            out[f] = None
        else:
            s = base[:-3]
            wanted[f"test_{s}.py"] = wanted[f"{s}_test.py"] = None
    if wanted:
        skip = set(code_nav.SKIP_DIRS)
        for dirpath, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in skip)
            for n in names:
                if n in wanted:
                    out[os.path.relpath(os.path.join(dirpath, n), root)] = None
    return sorted(out)


# ---- the run -----------------------------------------------------------------------------------

class Ctx:
    def __init__(self, root: str, deadline: float, run: Runner, which: Callable[[str], str | None],
                 platform: str = "linux") -> None:
        self.root, self.deadline, self.run, self.which, self.platform = root, deadline, run, which, platform
        self.notes: list[str] = []
        self.outputs: list[str] = []
        self.ran: list[str] = []
        self.executed = False
        self.timed_out = False

    def left(self) -> float:
        return self.deadline - time.monotonic()

    def go(self, cmd: object, label: str) -> int:
        if self.left() <= 1:
            self.notes.append(f"{label}: no time left")
            return -1
        self.executed = True
        rc, tail, to = self.run(cmd, self.root, self.left())
        self.ran.append(label if isinstance(cmd, str) else " ".join(map(shlex.quote, cmd))[:200])
        if to:
            self.timed_out = True
            self.notes.append(f"{label}: timed out, process tree killed")
        elif rc != 0:
            last = [ln for ln in tail.strip().splitlines() if ln.strip()]
            self.notes.append(f"{label}: exit {rc}" + (f" ({last[-1][:120]})" if last else ""))
        return rc

    def probe(self, cmd: list[str]) -> bool:
        rc, _, _ = self.run(cmd, self.root, min(60.0, max(self.left(), 1)))
        return rc == 0


def run_rust(ctx: Ctx, pkgs: list[str]) -> None:
    if not ctx.which("cargo"):
        ctx.notes.append("rust: cargo not installed")
        return
    if not ctx.probe(["cargo", "llvm-cov", "--version"]):
        ctx.notes.append("rust: cargo-llvm-cov not installed (cargo install cargo-llvm-cov)")
        return
    sub = ["nextest"] if ctx.probe(["cargo", "nextest", "--version"]) else ["test"]
    os.makedirs(os.path.join(ctx.root, os.path.dirname(RUST_OUT)), exist_ok=True)
    cmd = ["cargo", "llvm-cov", *sub, *[x for p in pkgs for x in ("-p", p)],
           "--ignore-run-fail", "--lcov", "--output-path", RUST_OUT]
    ctx.go(cmd, f"cargo llvm-cov {sub[0]}")
    ctx.outputs.append(RUST_OUT)


def has_data(path: str) -> bool:
    try:
        return 'filename="' in open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return False


def with_remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def uses_mtp(root: str) -> bool:
    """True when global.json selects Microsoft.Testing.Platform: `dotnet test` then needs `--project <file>`."""
    try:
        return "Microsoft.Testing.Platform" in open(os.path.join(root, "global.json"), encoding="utf-8").read()
    except OSError:
        return False


def run_dotnet(ctx: Ctx, tests: list[str]) -> None:
    if not ctx.which("dotnet"):
        ctx.notes.append("dotnet: dotnet not installed")
        return
    dc = ctx.which("dotnet-coverage")
    if dc and ctx.platform == "darwin":
        ctx.notes.append("dotnet: dotnet-coverage has no macOS profiler (it collects nothing), so it is not used here")
        dc = None
    mtp = uses_mtp(ctx.root)
    for t in tests:
        name = stem(t)
        if dc:
            out = f"coverage/{name}/coverage.cobertura.xml"
            os.makedirs(os.path.join(ctx.root, os.path.dirname(out)), exist_ok=True)
            target = f"--project {shlex.quote(t)}" if mtp else shlex.quote(t)
            ctx.go(["dotnet-coverage", "collect", "-f", "cobertura", "-o", out, f"dotnet test {target}"],
                   f"dotnet-coverage {name}")
            ctx.outputs.append(out)
            if not has_data(os.path.join(ctx.root, out)):
                ctx.notes.append(f"dotnet-coverage {name}: collected no data")
                with_remove(os.path.join(ctx.root, out))
            continue
        try:
            text = open(os.path.join(ctx.root, t), encoding="utf-8", errors="replace").read()
        except OSError:
            text = ""
        if mtp:
            ctx.notes.append(f"dotnet: {name} runs on Microsoft.Testing.Platform, coverlet.collector does not apply and dotnet-coverage is not installed")
            continue
        if "coverlet.collector" not in text:
            ctx.notes.append(f"dotnet: {name} has no coverlet.collector and dotnet-coverage is not installed")
            continue
        out = f"TestResults/coverage/{name}"
        ctx.go(["dotnet", "test", t, "--collect:XPlat Code Coverage", "--results-directory", out],
               f"dotnet test {name}")
        ctx.outputs.append(out)


def run_python(ctx: Ctx, tests: list[str]) -> None:
    venv = os.path.join(ctx.root, ".venv", "bin", "python")
    py = venv if os.path.isfile(venv) else (ctx.which("python3") or sys.executable)
    if not ctx.probe([py, "-c", "import pytest, pytest_cov"]):
        ctx.notes.append("python: pytest or pytest-cov not importable")
        return
    ctx.go([py, "-m", "pytest", "-q", "-x", "--cov", f"--cov-report=xml:{PY_OUT}", *tests], "pytest --cov")
    ctx.outputs.append(PY_OUT)


def run_override(ctx: Ctx, template: str, sel: dict) -> None:
    subs = {"p_args": " ".join(f"-p {shlex.quote(p)}" for p in sel["rust"]),
            "packages": " ".join(sel["rust"]), "projects": " ".join(shlex.quote(p) for p in sel["dotnet"]),
            "tests": " ".join(shlex.quote(p) for p in sel["python"]),
            "files": " ".join(shlex.quote(p) for p in sel["files"]), "out": GENERIC_OUT}
    cmd = re.sub(r"\{(\w+)\}", lambda m: subs.get(m.group(1), m.group(0)), template)
    ctx.go(cmd, "repo coverage command")
    # the command may write anywhere rf_coverage.py looks, not only {out}
    ctx.outputs += [GENERIC_OUT, RUST_OUT, PY_OUT, "lcov.info", "coverage", "TestResults"]


def override_template(root: str, flag: str | None) -> str | None:
    if flag:
        return flag
    if os.environ.get(OVERRIDE_ENV):
        return os.environ[OVERRIDE_ENV]
    try:
        for line in open(os.path.join(root, OVERRIDE_FILE), encoding="utf-8"):
            if line.strip() and not line.lstrip().startswith("#"):
                return line.strip()
    except OSError:
        pass
    return None


def hygiene(root: str, paths: list[str]) -> list[str]:
    """Warnings for an output path git would track: never edits the repo."""
    warn = []
    for p in paths:
        if not os.path.exists(os.path.join(root, p)):
            continue
        tracked = subprocess.run(["git", "-C", root, "ls-files", "--error-unmatch", p],
                                 capture_output=True).returncode == 0
        ignored = subprocess.run(["git", "-C", root, "check-ignore", "-q", p], capture_output=True).returncode == 0
        if tracked:
            warn.append(f"{p} is tracked by git")
        elif not ignored:
            warn.append(f"{p} is not git-ignored")
    return warn


def sweep_profraw(root: str) -> int:
    """Remove the untracked, unignored `*.profraw` files a test with a cleared environment leaves in its cwd."""
    try:
        names = rs.git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    except ValueError:
        return 0
    n = 0
    for name in names:
        if name.endswith(".profraw"):
            try:
                os.remove(os.path.join(root, name))
                n += 1
            except OSError:
                pass
    return n


def produced(root: str, outputs: list[str], since: float = 0) -> list[str]:
    """The coverage files the outputs resolve to (written after `since`), as repo-relative paths."""
    found: list[str] = []
    for o in outputs:
        p = os.path.join(root, o)
        if os.path.isfile(p):
            found.append(o)
        elif os.path.isdir(p):
            for dp, _, names in os.walk(p):
                found += [os.path.relpath(os.path.join(dp, n), root) for n in names if n == "coverage.cobertura.xml"]
    return sorted(f for f in set(found) if os.path.getmtime(os.path.join(root, f)) >= since)


def execute(root: str, base: str, head: str, *, timeout: float = 900, force: bool = False, cmd: str | None = None,
            cap: int = 4, run: Runner = real_run, which: Callable[[str], str | None] = shutil.which,
            platform: str = sys.platform) -> tuple[str, dict]:
    """(the one summary line, the stamp data). Never raises for a missing tool or a failed run."""
    t0 = time.monotonic()
    sha = rs.git(root, "rev-parse", head).strip()
    prior = read_stamp(root)
    if prior and prior.get("head") == sha and not force:
        have = produced(root, prior.get("outputs", []))
        return (f"COVERAGE-RUN: already ran for {sha[:10]} ({prior.get('outcome', '?')}; "
                + (f"file {', '.join(have[:3])}" if have else "no file") + "); not run again", prior)
    files = changed_files(root, base, head)
    sel = {"files": files, "rust": rust_packages(root, files), "dotnet": dotnet_tests(root, files, cap),
           "python": py_tests(root, files)}
    ctx = Ctx(root, t0 + timeout, run, which, platform)
    template = override_template(root, cmd)
    if not files:
        ctx.notes.append("no changed files")
    elif template:
        run_override(ctx, template, sel)
    else:
        if sel["rust"]:
            run_rust(ctx, sel["rust"])
        if sel["dotnet"]:
            run_dotnet(ctx, sel["dotnet"])
        if sel["python"]:
            run_python(ctx, sel["python"])
        if not (sel["rust"] or sel["dotnet"] or sel["python"]):
            ctx.notes.append("no related tests selected from the diff")
    swept = sweep_profraw(root) if ctx.executed else 0
    if swept:
        ctx.notes.append(f"removed {swept} stray .profraw file(s) the tests left in the tree")
    secs = int(time.monotonic() - t0)
    have = produced(root, ctx.outputs, since=time.time() - (time.monotonic() - t0) - 1)
    outcome = "timeout" if ctx.timed_out else ("ok" if have and not ctx.notes else ("partial" if have else "no-file"))
    data = {"head": sha, "base": base, "selected": {k: v for k, v in sel.items() if v and k != "files"},
            "outputs": ctx.outputs, "files": have, "outcome": outcome, "seconds": secs, "ran": ctx.ran, "notes": ctx.notes}
    if ctx.executed:
        write_stamp(root, data)
    bits = [f"{outcome}", f"{secs}s"]
    if ctx.ran:
        bits.append("ran " + "; ".join(ctx.ran))
    if sel["rust"] or sel["dotnet"] or sel["python"]:
        bits.append("selected " + ", ".join(f"{k} {len(v)}" for k, v in data["selected"].items()))
    bits.append("file " + ", ".join(have[:3]) + (f" +{len(have) - 3}" if len(have) > 3 else "") if have else "no coverage file")
    if ctx.notes:
        bits.append("; ".join(ctx.notes))
    for w in hygiene(root, have):
        bits.append("warning: " + w)
    return "COVERAGE-RUN: " + " | ".join(bits), data


# ---- selftest ----------------------------------------------------------------------------------

def selftest() -> int:
    failures = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
        failures += 0 if ok else 1

    def sh(root: str, *args: str) -> None:
        subprocess.run(["git", "-C", root, *args], check=True, capture_output=True)

    def put(root: str, rel: str, text: str = "x\n") -> None:
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def repo(td: str, name: str, base_files: dict, new_files: dict) -> str:
        r = os.path.join(td, name)
        os.makedirs(r)
        sh(r, "init", "-q")
        sh(r, "config", "user.email", "a@b")
        sh(r, "config", "user.name", "t")
        for k, v in base_files.items():
            put(r, k, v)
        sh(r, "add", "-A")
        sh(r, "commit", "-qm", "base")
        for k, v in new_files.items():
            put(r, k, v)
        sh(r, "add", "-A")
        sh(r, "commit", "-qm", "change")
        return r

    calls: list[object] = []

    def make_run(fail: set[str] = frozenset(), timeout_on: str = "", write: dict | None = None) -> Runner:
        def run(cmd: object, cwd: str, secs: float) -> tuple[int, str, bool]:
            calls.append(cmd)
            text = cmd if isinstance(cmd, str) else " ".join(cmd)
            if "--version" in text and any(f in text for f in fail):
                return 1, "", False
            if "nextest --version" in text and "nextest" in fail:
                return 1, "", False
            if "import pytest" in text:
                return (1 if "pytest" in fail else 0), "", False
            if timeout_on and timeout_on in text:
                return -9, "", True
            if "--version" not in text:
                for rel, body in (write or {}).items():
                    put(cwd, rel, body)
            return 0, "", False
        return run

    def tool(*present: str) -> Callable[[str], str | None]:
        return lambda n: f"/bin/{n}" if n in present else None

    with tempfile.TemporaryDirectory() as td:
        # Rust: two packages in a workspace, a virtual root without [package]
        rust = repo(td, "rust", {"Cargo.toml": "[workspace]\nmembers=['crates/a','crates/b']\n",
                                 "crates/a/Cargo.toml": '[package]\nname = "alpha"\n', "crates/a/src/lib.rs": "a\n",
                                 "crates/b/Cargo.toml": '[package]\nname = "beta"\n', "crates/b/src/lib.rs": "b\n"},
                    {"crates/a/src/lib.rs": "a2\n", "crates/b/src/deep/x.rs": "x\n", "README.md": "r\n"})
        check("rust packages from the diff", rust_packages(rust, changed_files(rust, "HEAD~1", "HEAD")) == ["alpha", "beta"])
        line, data = execute(rust, "HEAD~1", "HEAD", run=make_run(write={RUST_OUT: "TN:\n"}), which=tool("cargo"))
        cmd = [c for c in calls if isinstance(c, list) and "--lcov" in c][0]
        check("rust runs llvm-cov nextest with -p per package",
              cmd[:3] == ["cargo", "llvm-cov", "nextest"] and cmd.count("-p") == 2 and "alpha" in cmd and RUST_OUT in cmd, str(cmd))
        check("rust summary names the file", "file target/llvm-cov/lcov.info" in line and data["outcome"] == "ok", line)
        calls.clear()
        line2, _ = execute(rust, "HEAD~1", "HEAD", run=make_run(), which=tool("cargo"))
        check("once only: same head does nothing", "already ran" in line2 and not calls, line2)
        calls.clear()
        execute(rust, "HEAD~1", "HEAD", force=True, run=make_run(write={RUST_OUT: "TN:\n"}), which=tool("cargo"))
        check("--force runs again", any(isinstance(c, list) and "--lcov" in c for c in calls))
        calls.clear()
        os.remove(stamp_path(rust))
        execute(rust, "HEAD~1", "HEAD", run=make_run(fail={"nextest"}, write={RUST_OUT: "TN:\n"}), which=tool("cargo"))
        check("no nextest falls back to llvm-cov test",
              any(isinstance(c, list) and c[:3] == ["cargo", "llvm-cov", "test"] for c in calls))
        os.remove(stamp_path(rust))
        os.remove(os.path.join(rust, RUST_OUT))

        # tool missing -> exit 0 reason, no stamp
        line, _ = execute(rust, "HEAD~1", "HEAD", run=make_run(fail={"llvm-cov"}), which=tool("cargo"))
        check("llvm-cov missing: reason, no file, no stamp",
              "cargo-llvm-cov not installed" in line and "no coverage file" in line and read_stamp(rust) is None, line)
        line, _ = execute(rust, "HEAD~1", "HEAD", run=make_run(), which=tool())
        check("cargo missing: reason", "cargo not installed" in line, line)

        # timeout keeps the file, reports it, stamps
        calls.clear()
        line, data = execute(rust, "HEAD~1", "HEAD", run=make_run(timeout_on="--lcov", write={RUST_OUT: "TN:\n"}), which=tool("cargo"))
        check("timeout is reported and stamped", data["outcome"] == "timeout" and "timed out" in line and read_stamp(rust) is not None, line)
        os.remove(stamp_path(rust))

        # real kill of a process tree on the deadline
        t0 = time.monotonic()
        rc, _, to = real_run("sleep 30 & sleep 30", td, 1)
        check("real runner kills on the deadline", to and time.monotonic() - t0 < 15)

        # override command
        calls.clear()
        line, _ = execute(rust, "HEAD~1", "HEAD", cmd="mycov {p_args} --out {out}", run=make_run(write={GENERIC_OUT: "TN:\n"}), which=tool())
        check("override replaces the selection and fills placeholders",
              calls == ["mycov -p alpha -p beta --out coverage/lcov.info"] and "file coverage/lcov.info" in line, f"{calls} {line}")
        os.remove(stamp_path(rust))
        put(rust, OVERRIDE_FILE, "# repo\nmycov2 {packages}\n")
        calls.clear()
        execute(rust, "HEAD~1", "HEAD", run=make_run(), which=tool())
        check("override file is read", calls == ["mycov2 alpha beta"], str(calls))

        # C#
        cs = repo(td, "cs", {"src/App/App.csproj": "<Project/>", "src/App/A.cs": "a",
                              "tests/App.Tests/App.Tests.csproj": '<Project><ItemGroup><PackageReference Include="coverlet.collector"/></ItemGroup></Project>',
                              "tests/Other.Tests/Other.Tests.csproj": '<Project><ProjectReference Include="..\\..\\src\\App\\App.csproj"/></Project>',
                              "tests/App.IntegrationTests/App.IntegrationTests.csproj": '<Project><ProjectReference Include="..\\..\\src\\App\\App.csproj"/></Project>',
                              "tests/Unrelated.Tests/Unrelated.Tests.csproj": "<Project/>"},
                  {"src/App/A.cs": "a2"})
        sel = dotnet_tests(cs, changed_files(cs, "HEAD~1", "HEAD"), 4)
        check("dotnet selection: sibling tests + referencers, no integration, no unrelated",
              sel == ["tests/App.Tests/App.Tests.csproj", "tests/Other.Tests/Other.Tests.csproj"], str(sel))
        check("dotnet cap", len(dotnet_tests(cs, changed_files(cs, "HEAD~1", "HEAD"), 1)) == 1)
        calls.clear()
        line, _ = execute(cs, "HEAD~1", "HEAD", platform="linux", run=make_run(write={"coverage/App.Tests/coverage.cobertura.xml": "<c/>"}),
                          which=tool("dotnet", "dotnet-coverage"))
        check("dotnet-coverage preferred", any(isinstance(c, list) and c[0] == "dotnet-coverage" for c in calls)
              and "dotnet-coverage" in line, line)
        os.remove(stamp_path(cs))
        calls.clear()
        line, _ = execute(cs, "HEAD~1", "HEAD", platform="darwin", run=make_run(), which=tool("dotnet", "dotnet-coverage"))
        check("macOS: dotnet-coverage is not used", not any(isinstance(c, list) and c[0] == "dotnet-coverage" for c in calls)
              and "no macOS profiler" in line, line)
        os.remove(stamp_path(cs))
        calls.clear()
        line, _ = execute(cs, "HEAD~1", "HEAD", platform="linux", run=make_run(), which=tool("dotnet", "dotnet-coverage"))
        check("an empty cobertura is deleted and reported", "collected no data" in line and not os.path.exists(
              os.path.join(cs, "coverage/App.Tests/coverage.cobertura.xml")), line)
        os.remove(stamp_path(cs))
        calls.clear()
        line, _ = execute(cs, "HEAD~1", "HEAD", platform="linux", run=make_run(), which=tool("dotnet"))
        check("coverlet fallback only where referenced",
              sum(1 for c in calls if isinstance(c, list) and c[:2] == ["dotnet", "test"]) == 1
              and "Other.Tests has no coverlet.collector" in line, line + str(calls))
        os.remove(stamp_path(cs))
        put(cs, "global.json", '{"test":{"runner":"Microsoft.Testing.Platform"}}')
        calls.clear()
        execute(cs, "HEAD~1", "HEAD", platform="linux", force=True, run=make_run(), which=tool("dotnet", "dotnet-coverage"))
        check("MTP: dotnet test takes --project", any(isinstance(c, list) and c[0] == "dotnet-coverage"
              and "dotnet test --project tests/App.Tests/App.Tests.csproj" in c[-1] for c in calls), str(calls))
        calls.clear()
        line, _ = execute(cs, "HEAD~1", "HEAD", platform="linux", force=True, run=make_run(), which=tool("dotnet"))
        check("MTP without dotnet-coverage: reason, nothing run", "Microsoft.Testing.Platform" in line and not any(
              isinstance(c, list) and c[:2] == ["dotnet", "test"] for c in calls), line)
        os.remove(os.path.join(cs, "global.json"))
        os.remove(stamp_path(cs))
        line, _ = execute(cs, "HEAD~1", "HEAD", platform="linux", run=make_run(), which=tool())
        check("dotnet missing: reason", "dotnet not installed" in line, line)

        # Python
        py = repo(td, "py", {"pkg/mod.py": "a\n", "tests/test_mod.py": "t\n", "tests/test_other.py": "t\n"},
                  {"pkg/mod.py": "b\n"})
        check("python tests matched by name", py_tests(py, changed_files(py, "HEAD~1", "HEAD")) == ["tests/test_mod.py"])
        calls.clear()
        line, _ = execute(py, "HEAD~1", "HEAD", run=make_run(write={PY_OUT: "<c/>"}), which=tool("python3"))
        run_cmd = [c for c in calls if isinstance(c, list) and "--cov" in c][0]
        check("pytest runs only the related file with --cov", run_cmd[-1] == "tests/test_mod.py" and "file coverage.xml" in line, str(run_cmd))
        os.remove(stamp_path(py))
        line, _ = execute(py, "HEAD~1", "HEAD", run=make_run(fail={"pytest"}), which=tool("python3"))
        check("pytest-cov missing: reason", "pytest or pytest-cov not importable" in line, line)

        # nothing related
        docs = repo(td, "docs", {"a.md": "a"}, {"a.md": "b"})
        line, _ = execute(docs, "HEAD~1", "HEAD", run=make_run(), which=tool("cargo"))
        check("no related tests: reason", "no related tests selected" in line, line)

        # stray profraw files are swept, nothing else
        put(rust, "crates/a/default_1_0.profraw", "x")
        put(rust, "crates/a/keep.txt", "x")
        check("profraw swept, other untracked kept", sweep_profraw(rust) == 1 and os.path.exists(os.path.join(rust, "crates/a/keep.txt")))
        os.remove(os.path.join(rust, "crates/a/keep.txt"))

        # hygiene: a tracked or unignored output is warned about
        put(rust, "target/llvm-cov/lcov.info", "TN:\n")
        check("unignored output warned", any("not git-ignored" in w for w in hygiene(rust, [RUST_OUT])))
        put(rust, ".gitignore", "target/\n")
        check("ignored output quiet", hygiene(rust, [RUST_OUT]) == [])

        # CLI never fails the review, --log writes a line
        dossier = os.path.join(rust, "d.md")
        put(rust, "d.md", "## Build log\n\n")
        buf = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", rust, "--base", "HEAD~1",
                              "--cmd", "true", "--log", dossier, "--force"], capture_output=True, text=True)
        check("CLI exits 0 and logs", buf.returncode == 0 and "COVERAGE-RUN:" in open(dossier).read(), buf.stdout + buf.stderr)
        bad = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", td, "--base", "nope"], capture_output=True, text=True)
        check("not a repo still exits 0 with a reason", bad.returncode == 0 and "COVERAGE-RUN" in bad.stderr, bad.stderr)
    print("selftest: " + ("ok" if not failures else f"{failures} failed"))
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--timeout", type=float, default=900, help="hard limit in seconds over the whole run")
    ap.add_argument("--force", action="store_true", help="run again although a stamp for this head exists")
    ap.add_argument("--cmd", metavar="TEMPLATE", help="the repo's own coverage command ({p_args} {packages} {projects} {tests} {files} {out})")
    ap.add_argument("--max-test-projects", type=int, default=4)
    ap.add_argument("--out", metavar="FILE.json", help="write the stamp data as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("review_coverage_run: --root and --base are required", file=sys.stderr)
        return 2
    root = os.path.abspath(args.root)
    try:
        line, data = execute(root, args.base, args.head, timeout=args.timeout, force=args.force, cmd=args.cmd,
                             cap=args.max_test_projects)
    except Exception as err:  # never fails the review
        line, data = f"COVERAGE-RUN: skipped — {type(err).__name__}: {str(err)[:200]}", {}
        print(line, file=sys.stderr)
    else:
        print(line)
        if "no coverage file" in line or "skipped" in line:
            print(line, file=sys.stderr)
    if args.out and data:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [line]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
