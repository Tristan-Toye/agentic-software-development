#!/usr/bin/env python3
"""Run one test command and print a short digest instead of raw output.

The orchestrator hand-types a command like

    limactl shell nightwatch -- bash -lc 'export PATH=...; cd <worktree> \\
        && . deploy/host/test-env.sh && CARGO_TARGET_DIR=... cargo test ...' \\
        > log; grep ...

once per test run — 244 times across 10 recorded runs — and the raw log (up
to 50 KB) lands in its context every time, on an expensive model that pays
for that context again on every later step. This script makes the run ONE
call: it builds the same command, streams every byte of stdout+stderr to a
log file, and prints only a bounded digest — the command, the exit code, the
wall time, the log path, the parsed pass/fail totals, and up to
`--max-failures` failing tests with a few lines of detail each. Nothing else
reaches stdout, however large the run.

# Usage

    run_tests.py [--log FILE] [--max-failures N=10] [--lines N=15]
                 [--line-chars N=300]
                 [--vm NAME --workdir DIR [--env-script FILE] [--path-prepend DIR]]
                 [--cwd DIR] [--test NAME ...] [--repeat N] [--detach] [--print-cmd]
                 -- <command...>
    run_tests.py [...] --build-log DOSSIER [--suite-base SHA] -- <command...>
    run_tests.py --wait LOG [--timeout SECONDS=3600] [--wait-cap SECONDS=270]
    run_tests.py --digest LOG
    run_tests.py --selftest

Without `--vm` the command runs directly (optionally in `--cwd`). With
`--vm NAME --workdir DIR` it runs inside `limactl shell NAME -- bash -lc
'<export PATH=...:$PATH;> cd DIR && <. ENV-SCRIPT &&> COMMAND'`.

With `--vm` the VM-side runner records its pid (`/tmp/run_tests-<hostpid>-<rand>.pid`
on the VM), and the wrapper tears that runner and its descendants down (TERM, then
KILL) when it exits for any reason: a SIGINT/SIGTERM/SIGHUP, an error, a normal
finish. A SIGKILL cannot be trapped, so a wrapper killed that way leaves its pid file;
sweep it with the same teardown by hand.

The VM command is built so it pastes into a fresh shell unchanged: the inner
`bash -lc` script is one single-quoted argument (`shlex.join`, the same string
that is run), and inside it `$HOME` / `$PATH` / a leading `~/` stay LIVE, to be
expanded by the VM's own bash — the outer macOS shell never sees them. (Before,
the printed line was not safely quoted, so pasting it let the outer shell expand
`$HOME` to the Mac's home, and an implementer ran darwin cargo in the VM.)
`--print-cmd` prints that full command and runs nothing; the digest header
shows it cut at 200 characters.

`--log` defaults to a file under `$TMPDIR` named after a hash of the
command, so repeat runs of the same command reuse one path.

# Detached runs, digests of old logs, repeats, one test

`--detach` starts the same run in its own session (setsid, SIGHUP ignored,
stdio detached) so it survives the calling shell or tool call returning, then
prints four lines — the pid, the log path, the pid file `LOG.pid` and the exact
`--wait` command — and exits 0 at once. When the run ends the child writes
`LOG.exit` and then `LOG.digest` (the digest it would have printed).

`--wait LOG` blocks, silently, until `LOG.digest` exists, prints it, and exits
with the run's own exit code (read from `LOG.exit`). One call blocks at most
`--wait-cap` seconds (default 270, or $ASD_WAIT_CAP: a sub-agent's prompt cache
lives 5 minutes, so a longer block makes it pay for its whole context again; an
orchestrator may pass a longer cap): with the run still going it prints `still
running, call --wait again` and exits 6. `--timeout` is the total across those
calls (the first call stamps `LOG.waitstart`); 124 means it passed with the run
still going; 125 means the process died without writing a
digest (killed), and a digest of the log so far is printed instead; 2 means no
detached run was started for LOG.

`--digest LOG` prints the digest of a log already on disk (no run): totals,
capped failures, or the tail when nothing parses. Exit 1 when it holds failures,
else 0. `--wait` and `--digest` need no command after `--`.

`--repeat N` runs the command N times (logs `LOG.run1` ... `LOG.runN`) and
prints one `RUN k/N pass|fail  exit E  Ts` line per run, then `FLAKY name
(failed X/N)` for every test that failed in some runs but not all, `FAILS EVERY
RUN name` for those that failed in all, and the capped digest of the first
failing run. Exit 0 when every run passed, else the first nonzero exit code.

`--test NAME` (repeatable) appends the filter to a cargo command, after a `--`
(added when missing): `cargo test -p x -- NAME`. A name that matches no test
line in the log is reported `NOT RUN` and turns an otherwise green exit into 3,
so a typo cannot pass as green. Only a `cargo` command takes `--test`.

# Proving a defect: --expect red | green

`--expect red` proves a test fails on the code as it is, `--expect green` that it passes
after the fix — Phase 7's proof for a `DEFECT` claim, and the same shape as the
test-strength gate's red run. The names it judges are the `--test` names (cargo) or
`--proof-name NAME` (any runner whose result lines name the test: libtest `test NAME ...
ok|FAILED`, pytest `-v` `path::name PASSED|FAILED` or `FAILED path::name`, a shell suite's
`FAIL: <label> ...`, `ok: <label>`, `PASS: <label>` or `<label> FAIL: ...`, where the name must
stand alone in the label). It appends one
line and replaces the exit code:

    PROOF: red as expected — catalog_empty_is_refused                       exit 0
    PROOF FAILED: expected red, got catalog_empty_is_refused (ok)           exit 4
    PROOF REFUSED: catalog_empty_is_refused did not run — ...               exit 4

A test that never ran proves nothing in either direction, so a compile error is never a
red proof. `--expect` judges one run and refuses `--repeat`.

# Parsers (auto-detected; several may apply to one log)

cargo/libtest: sums `test result: ok./FAILED. X passed; Y failed; Z
ignored...` across test binaries (cargo prints one such line per binary),
reads the `failures:` name list and the `---- NAME stdout ----` panic
blocks, and pulls out `error[E....]:`/`error:` compile errors with their
` --> path:line`.
cargo-nextest: `FAIL [..] crate test::name` lines and the
`Summary [..] N tests run: X passed, Y failed` line.
pytest: `FAILED path::test - message` lines and the `=== N failed, M passed
in ...s ===` summary (counts in any order).
dotnet test: the Microsoft.Testing.Platform `Test run summary:` block
(`total:`/`failed:`/`succeeded:`/`skipped:`, summed over the projects a loop
ran) with each `failed <Test.Name> (<time>)` line and its indented detail,
and VSTest's `Failed!  - Failed: N, Passed: N, Skipped: N` line with its
`  Failed <Test.Name> [<time>]` lines; colour codes are stripped first.
bats/TAP: `not ok N desc` lines, with any following `# ...` diagnostic lines
as detail.
suites (a test aggregator such as a repository's `run_all_tests.sh`): one
`<suite> PASS`, `<suite> FAIL (exit N)` or `<suite> SKIP: <reason>` line per
suite and a summary line `<tool>: N passed, N failed, N skipped`. Each failing
suite is one failure. When the output names its full log on a line `log
<path>` (relative paths resolve against `--workdir`, `--cwd` or the current
directory), the failure's detail comes from that suite's section of the log —
from `===== <suite> =====` to `----- <suite>: <N>s -----` or the next header —
parsed with the parsers above, or its last lines when nothing parses. The
digest then lists every SKIP with its reason (a skip is coverage the run did
not give) and, when `<log>` minus `.log` plus `.durations.tsv` exists with
`<seconds>\t<verdict>\t<suite>` rows, the slowest steps and their sum.
vitest: the JSON reporter's file when the run wrote one (see "Vitest" below), else
the default reporter's summary — `Test Files  1 failed | 3 passed (4)` and `Tests  2
failed | 10 passed | 1 skipped (13)`, summed when one log holds several runs (shards,
projects run one by one) — with each `FAIL  [|project|] file > suite > test` block of
the `Failed Tests` and `Failed Suites` sections (a suite that failed to load is one
failure) and the `Errors  N errors` line. A vitest run that printed its `RUN  v<N>` banner
but no summary (a crash before any test ran: a config, a global setup, a missing
module) is one failure, `vitest: no test ran`, with its first error lines.
skip banners: `--skip-banner REGEX` (repeatable; the stack config's `skip_banner`
joins it when the preflight drops the env script) names the line a test prints
when it returns early for want of the environment. The runner counts such a
test as passed; the digest moves each matching line from `passed` to
`skipped N (NOT VERIFIED, not passed)`, and `--expect green` refuses the proof.
generic fallback (only when nothing above matched): lines containing
`FAIL`, `FAILED`, or `Error`.

# Vitest

A command that runs Vitest is recognised by its words: `vitest`, `npx|pnpm|yarn|bunx
vitest`, `pnpm exec vitest`, or a `pnpm|npm|yarn [run] <script>` (with `-C DIR` or
`--dir DIR`) whose package.json script names vitest — followed through up to three
scripts, so `pnpm test <spec>`, `pnpm test:unit` and `pnpm test:db` in a monorepo whose
root script is `pnpm -C apps/web test` are all recognised. When the repository
profile's `languages` names `typescript` (or with `--vitest-json on`), a
recognised run gets
`--reporter=default --reporter=json --outputFile.json=LOG.vitest.json` appended
(`--` first for npm), so the log keeps the readable output and the verdict comes from
the JSON file: totals, every failing test with its first message line and location,
and a suite that failed to load. No JSON file (the run crashed first, or the script
did not pass the flags on) falls back to the text parser. Not added: with no
profile or `languages: "auto"` (the command runs as written, as before), under `--vm`
(the file would be on the VM), when the command already names a `--reporter`, or with
`--vitest-json off`. A script that does not name vitest (Envoy's `pnpm test:affected`,
a node script) runs as written and is parsed from its text. `--proof-name` reads the
JSON's per-test results, or the text's `✓`/`×` lines and `FAIL` headers.

When nothing parses at all, the digest is the last `--lines` lines of the
log instead. Every printed line is cut at `--line-chars` characters (with a
trailing "…"), so one giant line — a 68 KB panic message on one line, say —
never blows up the digest.

Exit codes: the run command's own exit code (so callers can branch on it);
2 for unusable input (no command, `--vm` without `--workdir`, `--test` on a
non-cargo command, `--expect` without names); 3 a `--test` name matched nothing; 4 an
`--expect` proof did not hold; 6/124/125 from `--wait` (see above).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field


@dataclass
class Totals:
    passed: int = 0
    failed: int = 0
    ignored: int = 0
    skipped: int = 0  # passed by the runner but returned early through a skip banner: NOT VERIFIED


@dataclass
class Failure:
    name: str
    detail: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- building the run


def inner_quote(value: str) -> str:
    """Quote one word of the VM's inner `bash -lc` script. A word with no `$`
    or backtick gets plain `shlex.quote`. A word with `$` (`$HOME/.cargo/bin`)
    or a leading `~/` goes in double quotes with `"`, `\\` and backtick
    escaped, so the VM's bash still expands `$HOME` and `$PATH` — single-quoting
    it (the old behaviour) would have made them literal, and leaving it bare
    inside an unquoted outer string let the OUTER shell expand them."""
    if value.startswith("~/"):
        value = "$HOME/" + value[2:]
    if "$" not in value:
        return shlex.quote(value)
    return '"' + re.sub(r'(["\\`])', r"\\\1", value) + '"'


def command_word(value: str) -> str:
    """Quote one word of the command itself for the VM's inner script. Only
    `$HOME` / `${HOME}` and a leading `~/` stay live (so `CARGO_TARGET_DIR=$HOME/t`
    lands in the VM's home, not in a literal `$HOME` directory under the working
    tree); every other character, `$(...)` and backticks included, is quoted
    exactly as `shlex.join` would."""
    if value.startswith("~/"):
        value = "$HOME/" + value[2:]
    pieces = re.split(r"\$HOME(?![A-Za-z0-9_])|\$\{HOME\}", value)
    return '"$HOME"'.join(shlex.quote(p) if p else "" for p in pieces)


def build_command(
    vm: str | None,
    workdir: str | None,
    env_script: str | None,
    path_prepend: str | None,
    command: list[str],
    pidfile: str | None = None,
) -> tuple[list[str], str]:
    """Return (argv, display). argv is what subprocess.run receives directly
    (no shell=True at this level); display is `shlex.join(argv)` — the very
    command that is run, quoted so it pastes into a fresh shell unchanged (the
    inner script is one single-quoted word, so `$HOME` reaches the VM literal)."""
    joined = " ".join(command_word(w) for w in command)
    if not vm:
        if not (env_script or path_prepend):
            return list(command), shlex.join(command)
        # --env-script / --path-prepend apply to a local run too: source them in
        # a bash that then execs the command, whose words travel as "$@".
        script = ""
        if path_prepend:
            script += f"export PATH={inner_quote(path_prepend)}:$PATH; "
        if env_script:
            script += f". {inner_quote(env_script)} && "
        argv = ["bash", "-c", script + 'exec "$@"', "run_tests", *command]
        return argv, shlex.join(argv)
    parts = []
    if pidfile:  # the VM-side runner's pid, so a host-side exit can tear it down
        parts.append(f"echo $$ > {inner_quote(pidfile)};")
    if path_prepend:
        parts.append(f"export PATH={inner_quote(path_prepend)}:$PATH;")
    parts.append(f"cd {inner_quote(workdir or '')} &&")
    if env_script:
        parts.append(f". {inner_quote(env_script)} &&")
    parts.append(joined)
    inner = " ".join(parts)
    argv = ["limactl", "shell", vm, "--", "bash", "-lc", inner]
    return argv, shlex.join(argv)


def vm_pidfile() -> str:
    """A VM-side path, unique per wrapper, where the runner records its pid."""
    return f"/tmp/run_tests-{os.getpid()}-{os.urandom(4).hex()}.pid"


# Kills the runner the pid file names and every descendant (the tree is read
# first: a parent's death reparents its children out of reach), TERM then KILL.
VM_TEARDOWN = (
    'f="$1"; [ -r "$f" ] || exit 0; p=$(cat "$f"); '
    'tree() { echo "$1"; for c in $(pgrep -P "$1" 2>/dev/null); do tree "$c"; done; }; '
    '[ -n "$p" ] && kill -0 "$p" 2>/dev/null && { pids=$(tree "$p"); kill -TERM $pids 2>/dev/null; '
    'sleep 1; kill -KILL $pids 2>/dev/null; }; rm -f "$f"; exit 0'
)


def vm_teardown(vm: str, pidfile: str) -> None:
    """Best effort, never raises: stop the VM-side runner the wrapper spawned."""
    try:
        subprocess.run(["limactl", "shell", vm, "--", "bash", "-c", VM_TEARDOWN, "teardown", pidfile],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def add_test_filters(command: list[str], names: list[str]) -> list[str]:
    """`cargo test -p x` + names -> `cargo test -p x -- NAME ...` (a `--` is
    added when missing; names go last, where libtest reads its filters)."""
    if not command or os.path.basename(command[0]) != "cargo":
        raise ValueError("--test only extends a cargo command")
    out = list(command)
    if "--" not in out:
        out.append("--")
    return out + list(names)


def names_not_run(log_text: str, names: list[str]) -> list[str]:
    """Names with no `test PATH ... ok|FAILED|ignored` line containing them.
    Empty when the log holds no libtest line at all (a compile error says
    nothing about which tests ran)."""
    ran = re.findall(r"^test (\S+) \.\.\. (?:ok|FAILED|ignored)", log_text, re.M)
    if not ran:
        return []
    return [n for n in names if not any(n in r for r in ran)]


def outcomes(log_text: str, names: list[str]) -> dict[str, str | None]:
    """Per name: 'failed' when a libtest or pytest result line containing it says FAILED,
    'ok' when one says ok/PASSED and none failed, None when no result line names it."""
    log_text = ANSI_RE.sub("", log_text)
    lines = re.findall(r"^test (\S+) \.\.\. (ok|FAILED)", log_text, re.M)
    lines += [(m[0], "ok" if m[1] == "PASSED" else "FAILED")
              for m in re.findall(r"^(\S+::\S+) (PASSED|FAILED)\b", log_text, re.M)]
    lines += [(m, "FAILED") for m in re.findall(r"^FAILED (\S+::\S+)", log_text, re.M)]
    # cargo-nextest: `FAIL [ 0.018s] (1/2) binary-id test::name`; the name is the last field.
    lines += [(n, st) for _b, n, st in nextest_lines(log_text)]
    # xunit v3 console: `    Ns.Class.Test [FAIL]` / `[PASS]`; the marker is not part of the name.
    lines += [(m[0], "ok" if m[1] == "PASS" else "FAILED")
              for m in re.findall(r"^[ \t]*(\S+) \[(FAIL|PASS)\]", log_text, re.M)]
    # dotnet: Microsoft.Testing.Platform `failed Ns.Class.Test (12ms)` / `passed ...`, and VSTest's
    # `  Failed Ns.Class.Test [12 ms]` / `  Passed ...`; the time is not part of the name.
    lines += [(m[1], "ok" if m[0].lower() == "passed" else "FAILED")
              for m in re.findall(r"^[ \t]*(failed|passed|Failed|Passed) (\S+) [(\[][^)\]]*[)\]][ \t]*$", log_text, re.M)]
    # vitest: `✓ file > suite > name 3ms` / `× ...` in a verbose list, and a `FAIL  [|project|] file > ... > name` header.
    lines += [(m[1], "ok" if m[0] == "✓" else "FAILED")
              for m in re.findall(r"^[ \t]*(✓|×|✗)[ \t]+(.+?)(?:[ \t]+\d+(?:\.\d+)?m?s)?[ \t]*$", log_text, re.M)]
    lines += [(m, "FAILED") for m in re.findall(r"^[ \t]*FAIL[ \t]+(?:\|[^|\n]+\|[ \t]+)?(\S[^\n]*? > [^\n]*?)[ \t]*$", log_text, re.M)]
    # Shell suites: `FAIL: <label> — why`, `ok: <label>`, `PASS: <label>`, or `<label> FAIL: why`. The label is
    # free text, so a name must stand alone in it (`G1` is not `G10`).
    shell = []
    for pre, word, rest in re.findall(r"^(?:(\S+) )?(FAIL|FAILED|ok|PASS|PASSED):[ \t]*(.*)$", log_text, re.M):
        shell.append((pre or rest, "FAILED" if word.startswith("FAIL") else "ok"))
    out: dict[str, str | None] = {}
    for n in names:
        alone = re.compile(rf"(?<![\w-]){re.escape(n)}(?![\w-])")
        seen = {status for test, status in lines if n in test} | {status for label, status in shell if alone.search(label)}
        out[n] = "failed" if "FAILED" in seen else "ok" if "ok" in seen else None
    return out


def proof(log_text: str, names: list[str], expect: str, banners: list[str] | None = None) -> tuple[bool, str]:
    """Whether the named tests ran with the expected outcome, and the PROOF line to log.
    A test that did not run proves nothing either way: a compile error is red, not proof."""
    got = outcomes(log_text, names)
    skipped = banner_skips(log_text, banners or []) if expect == "green" else 0
    if skipped:
        return False, (f"PROOF REFUSED: {skipped} test(s) returned through the skip banner — NOT VERIFIED, "
                       f"never green; run them with the environment present")
    want = "failed" if expect == "red" else "ok"
    unrun = [n for n, o in got.items() if o is None]
    if unrun:
        return False, f"PROOF REFUSED: {', '.join(unrun)} did not run — a run that never reached the test proves nothing"
    wrong = [f"{n} ({o})" for n, o in got.items() if o != want]
    if wrong:
        return False, f"PROOF FAILED: expected {expect}, got {', '.join(wrong)}"
    return True, f"PROOF: {expect} as expected — {', '.join(names)}"


def banner_skips(log_text: str, banners: list[str]) -> int:
    """Lines of the log matching any skip-banner regex: each is a test that returned early through the
    repository's stack-or-skip gate, which the runner counted as passed."""
    if not banners:
        return 0
    res = [re.compile(b) for b in banners]
    return sum(1 for line in ANSI_RE.sub("", log_text).splitlines() if any(r.search(line) for r in res))


def apply_banners(totals: Totals, log_text: str, banners: list[str]) -> Totals:
    """Totals with the banner-matched tests moved from passed to skipped (never more than passed)."""
    n = min(banner_skips(log_text, banners), totals.passed)
    if not n:
        return totals
    return Totals(totals.passed - n, totals.failed, totals.ignored, totals.skipped + n)


def default_log_path(command: list[str]) -> str:
    h = hashlib.sha1("\x00".join(command).encode("utf-8", "replace")).hexdigest()[:16]
    return os.path.join(tempfile.gettempdir(), f"run_tests-{h}.log")


# ---------------------------------------------------------------------- parsers


def cut(line: str, n: int) -> str:
    line = line.rstrip("\n")
    return line if len(line) <= n else line[: max(n - 1, 0)] + "…"


def parse_cargo(text: str) -> tuple[Totals, list[Failure], bool]:
    result_re = re.compile(r"^test result: \w+\.\s*(\d+) passed;\s*(\d+) failed;\s*(\d+) ignored;", re.M)
    matches = result_re.findall(text)
    compile_re = re.compile(r"^(error(?:\[E\d+\])?):\s*(.*?)\n\s*-->\s*(\S+)", re.M)
    compiles = compile_re.findall(text)
    if not matches and not compiles:
        return Totals(), [], False
    totals = Totals(
        passed=sum(int(m[0]) for m in matches),
        failed=sum(int(m[1]) for m in matches),
        ignored=sum(int(m[2]) for m in matches),
    )
    names: list[str] = []
    for nm in re.finditer(r"^failures:\n((?:[ ]{4}.+\n)+)", text, re.M):
        names += [l.strip() for l in nm.group(1).splitlines() if l.strip()]
    blocks: dict[str, list[str]] = {}
    for bm in re.finditer(r"^---- (\S+) stdout ----\n(.*?)(?=\n---- |\nfailures:|\Z)", text, re.M | re.S):
        blocks[bm.group(1)] = [l for l in bm.group(2).strip("\n").splitlines()]
    failures = [Failure(n, blocks.get(n, [])) for n in names]
    seen: set[tuple[str, str, str]] = set()
    for etype, msg, loc in compiles:
        # The same error shows once per target (lib, bin, test): list it once.
        if (etype, msg, loc) in seen:
            continue
        seen.add((etype, msg, loc))
        failures.append(Failure(loc, [f"{etype}: {msg}"]))
    return totals, failures, True


def failing_binaries(text: str) -> list[str]:
    """The cargo test binaries whose `test result:` line says FAILED, in log order, as
    `Running <target>` / `Doc-tests <crate>` names; the answer to "which test file failed"."""
    out: list[str] = []
    current = ""
    for line in text.splitlines():
        m = re.match(r"^\s*(?:Running|Doc-tests)\s+(.+?)(?:\s+\(.*\))?\s*$", line)
        if m:
            current = m.group(1)
        elif line.startswith("test result: FAILED") and current and current not in out:
            out.append(current)
    return out


BUN_FAIL_RE = re.compile(r"^\(fail\) (.+?)(?: \[[\d.]+m?s\])?\s*$")


def parse_bun(text: str) -> tuple[Totals, list[Failure], bool]:
    text = ANSI_RE.sub("", text)
    ran = re.search(r"^\s*Ran \d+ tests? across \d+ files?", text, re.M)
    pass_m = re.search(r"^\s*(\d+) pass\s*$", text, re.M)
    fail_m = re.search(r"^\s*(\d+) fail\s*$", text, re.M)
    lines = text.splitlines()
    failures: list[Failure] = []
    for i, line in enumerate(lines):
        m = BUN_FAIL_RE.match(line)
        if not m:
            continue
        j = i - 1
        while j >= 0 and not re.match(r"^(?:\(pass\)|\(fail\)|\(skip\)|\(todo\)|✓)", lines[j]) and not lines[j].startswith("error:"):
            j -= 1
        start = j if j >= 0 and lines[j].startswith("error:") else i
        detail = [l.strip() for l in lines[start:i] if l.strip() and not l.startswith("✗")]
        failures.append(Failure(m.group(1), detail))
    if not (ran and (pass_m or fail_m)) and not failures:
        return Totals(), [], False
    totals = Totals(passed=int(pass_m.group(1)) if pass_m else 0,
                    failed=int(fail_m.group(1)) if fail_m else len(failures))
    return totals, failures, True


NEXTEST_RE = re.compile(
    r"^[ \t]*(PASS|FAIL|LEAK-FAIL|TIMEOUT|SIG[A-Z]+|ABORT|EXECFAIL)[ \t]+\[[^\]]*\][ \t]+(?:\(\s*\d+/\d+\)[ \t]+)?(.*?)[ \t]*$", re.M)


def nextest_lines(text: str) -> list[tuple[str, str, str]]:
    """(binary id, test name, ok|FAILED) per nextest `PASS|FAIL [time] (i/n) binary-id test` line.
    The test name is the last whitespace-separated field; the binary id before it may hold `::`."""
    out = []
    for word, rest in NEXTEST_RE.findall(ANSI_RE.sub("", text)):
        fields = rest.split()
        if fields:
            out.append((" ".join(fields[:-1]), fields[-1], "ok" if word == "PASS" else "FAILED"))
    return out


def parse_nextest(text: str) -> tuple[Totals, list[Failure], bool]:
    fails = [(b, n) for b, n, status in nextest_lines(text) if status == "FAILED"]
    summary_m = re.search(r"Summary \[[^\]]*\]\s*\d+ tests run:\s*(\d+) passed,\s*(\d+) failed", text)
    if not fails and not summary_m:
        return Totals(), [], False
    totals = Totals()
    if summary_m:
        totals = Totals(passed=int(summary_m.group(1)), failed=int(summary_m.group(2)))
    failures = [Failure(f"{crate} {name}") for crate, name in fails]
    return totals, failures, True


def parse_pytest(text: str) -> tuple[Totals, list[Failure], bool]:
    fail_re = re.compile(r"^FAILED (\S+) - (.*)$", re.M)
    fails = fail_re.findall(text)
    summary_m = re.search(r"^=+ (.+?) in [\d.]+s ?=*$", text, re.M)
    if not fails and not summary_m:
        return Totals(), [], False
    totals = Totals()
    if summary_m:
        counts = dict((v, int(k)) for k, v in re.findall(r"(\d+) (failed|passed|skipped|error)", summary_m.group(1)))
        totals = Totals(passed=counts.get("passed", 0), failed=counts.get("failed", 0), ignored=counts.get("skipped", 0))
    # The `___ test_name ___` sections hold the assertion's file:line (`path.py:12: AssertionError`).
    where: dict[str, str] = {}
    for sm in re.finditer(r"^_{3,} (\S+) _{3,}\n(.*?)(?=^_{3,} \S+ _{3,}$|^={3,} |\Z)", text, re.M | re.S):
        lm = re.search(r"^(\S+\.\w+):(\d+): \w+", sm.group(2), re.M)
        if lm:
            where[sm.group(1).split(".")[-1]] = f"{lm.group(1)}:{lm.group(2)}"
    failures = []
    for path, msg in fails:
        detail = [msg]
        loc = where.get(re.sub(r"\[.*$", "", path.split("::")[-1]))
        if loc:
            detail.append(f"at {loc}")
        failures.append(Failure(path, detail))
    return totals, failures, True


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def parse_dotnet(text: str) -> tuple[Totals, list[Failure], bool]:
    text = ANSI_RE.sub("", text)
    mtp = re.findall(r"Test run summary: \w+!\s*\n((?:[ \t]+\w+: [^\n]*\n?)+)", text)
    vstest = re.findall(r"(?:Passed|Failed)!\s+-\s+Failed:\s+(\d+),\s+Passed:\s+(\d+),\s+Skipped:\s+(\d+)", text)
    if not mtp and not vstest:
        return Totals(), [], False
    totals = Totals()
    for block in mtp:
        counts = dict((k, int(v)) for k, v in re.findall(r"(\w+): (\d+)\s*$", block, re.M))
        totals.passed += counts.get("succeeded", 0)
        totals.failed += counts.get("failed", 0)
        totals.ignored += counts.get("skipped", 0)
    for failed, passed, skipped in vstest:
        totals.passed += int(passed)
        totals.failed += int(failed)
        totals.ignored += int(skipped)
    failures: list[Failure] = []
    for m in re.finditer(r"^(?:failed (\S+) \([^)]*\)|\s+Failed (\S+) \[[^\]]*\])\n((?:[ \t]+.*\n?){0,12})", text, re.M):
        detail = [l.strip() for l in m.group(3).splitlines()
                  if l.strip() and not l.strip().startswith(("from ", "at ", "--- End"))]
        failures.append(Failure(m.group(1) or m.group(2), detail))
    return totals, failures, True


def parse_bats(text: str) -> tuple[Totals, list[Failure], bool]:
    lines = text.splitlines()
    oks = 0
    failures: list[Failure] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(r"^ok \d+\b", line):
            oks += 1
        elif re.match(r"^not ok \d+\b", line):
            m = re.match(r"^not ok (\d+)\s*-?\s*(.*)$", line)
            detail = []
            j = i + 1
            while j < len(lines) and lines[j].strip().startswith("#"):
                detail.append(lines[j].strip())
                j += 1
            name = f"{m.group(1)} {m.group(2)}".strip() if m else line
            failures.append(Failure(name, detail))
            i = j - 1
        i += 1
    if oks == 0 and not failures:
        return Totals(), [], False
    return Totals(passed=oks, failed=len(failures)), failures, True


SUITE_LINE_RE = re.compile(r"^(\S.*?) (PASS|FAIL \(exit (\d+)\)|SKIP: (.*))$", re.M)
SUITE_SUMMARY_RE = re.compile(r"^\S+: (\d+) passed, (\d+) failed, (\d+) skipped$", re.M)


def parse_suites(text: str) -> tuple[Totals, list[Failure], bool]:
    """An aggregator's suite lines; matches only with its summary line, so a
    stray `x PASS` line in some other tool's output never triggers it."""
    summary_m = SUITE_SUMMARY_RE.search(text)
    lines = SUITE_LINE_RE.findall(text)
    if not summary_m or not lines:
        return Totals(), [], False
    totals = Totals(passed=int(summary_m.group(1)), failed=int(summary_m.group(2)),
                    ignored=int(summary_m.group(3)))
    failures = [Failure(f"{name} (exit {code})") for name, verdict, code, _ in lines if verdict.startswith("FAIL")]
    return totals, failures, True


def suite_log_path(text: str, root: str | None) -> str | None:
    """The aggregator's full log, from its `log <path>` line, when it exists."""
    found = re.findall(r"^log (\S+)$", text, re.M)
    if not found:
        return None
    path = found[-1]
    if not os.path.isabs(path):
        path = os.path.join(root or os.getcwd(), path)
    return path if os.path.isfile(path) else None


def suite_section(log_text: str, name: str) -> str | None:
    """One suite's section of the aggregator's log: header to closing line."""
    start = log_text.find(f"\n===== {name} =====\n")
    if start < 0:
        return None
    body_start = start + len(f"\n===== {name} =====\n")
    ends = [i for i in (log_text.find(f"\n----- {name}: ", body_start), log_text.find("\n===== ", body_start)) if i >= 0]
    return log_text[body_start : min(ends) if ends else len(log_text)]


def suite_details(text: str, failures: list[Failure], root: str | None, lines_n: int) -> None:
    """Fill each failing suite's detail from its section of the full log."""
    path = suite_log_path(text, root)
    if not path:
        return
    with open(path, encoding="utf-8", errors="replace") as fh:
        log_text = fh.read()
    for fl in failures:
        section = suite_section(log_text, re.sub(r" \(exit \d+\)$", "", fl.name))
        if section is None:
            fl.detail = [f"(no section for this suite in {path})"]
            continue
        parser, totals, inner = parse_log(section)
        if inner and parser != "generic":
            fl.detail = [f"{parser}: passed {totals.passed} failed {totals.failed}"]
            for sub_fl in inner:
                fl.detail.append(f"FAIL {sub_fl.name}")
                fl.detail += ["  " + l for l in sub_fl.detail[:3]]
        else:
            fl.detail = section.strip("\n").splitlines()[-lines_n:]


def suite_notes(text: str, root: str | None, max_items: int) -> list[str]:
    """Every SKIP with its reason, then the slowest durations rows."""
    out: list[str] = []
    skips = [(name, reason) for name, verdict, _, reason in SUITE_LINE_RE.findall(text) if verdict.startswith("SKIP")]
    for name, reason in skips[:max_items]:
        out.append(f"SKIP {name}: {reason}")
    if len(skips) > max_items:
        out.append(f"(+{len(skips) - max_items} more skips, see log)")
    path = suite_log_path(text, root)
    tsv = path[: -len(".log")] + ".durations.tsv" if path and path.endswith(".log") else None
    if tsv and os.path.isfile(tsv):
        rows = []
        with open(tsv, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) == 3 and parts[0].isdigit():
                    rows.append((int(parts[0]), parts[1], parts[2]))
        if rows:
            rows.sort(key=lambda r: -r[0])
            out.append(f"slowest of {len(rows)} steps ({sum(r[0] for r in rows)}s summed):")
            out += [f"  {secs}s {verdict} {name}" for secs, verdict, name in rows[:5]]
    return out


VITEST_FILES_RE = re.compile(r"^\s*Test Files\s+(.+?)\s*$", re.M)
VITEST_TESTS_RE = re.compile(r"^\s*Tests\s+(.+?)\s*$", re.M)
VITEST_ERRORS_RE = re.compile(r"^\s*Errors\s+(\d+) errors?\b", re.M)
VITEST_BANNER_RE = re.compile(r"^\s*RUN\s+v\d+\.\d+", re.M)
VITEST_FAIL_HEAD_RE = re.compile(r"^\s*FAIL\s+(?:\|[^|]+\|\s+)?(\S.*?)\s*$")
VITEST_SEPARATOR_RE = re.compile(r"^\s*⎯{3,}")
VITEST_CODE_FRAME_RE = re.compile(r"^\s*(?:\d+\|| +\|)")


def _vitest_counts(summary: str) -> dict[str, int]:
    return {k: int(v) for v, k in re.findall(r"(\d+) (passed|failed|skipped|todo)", summary)}


def parse_vitest(text: str) -> tuple[Totals, list[Failure], bool]:
    """Vitest's default reporter: the summary lines, the `Failed Tests` / `Failed Suites` blocks, and a run
    that printed its banner and no summary (a crash before any test ran)."""
    text = ANSI_RE.sub("", text)
    tests = VITEST_TESTS_RE.findall(text)
    files = VITEST_FILES_RE.findall(text)
    banner = VITEST_BANNER_RE.search(text)
    if not files and not banner:
        return Totals(), [], False
    totals = Totals()
    for line in tests:
        c = _vitest_counts(line)
        totals.passed += c.get("passed", 0)
        totals.failed += c.get("failed", 0)
        totals.ignored += c.get("skipped", 0) + c.get("todo", 0)
    lines = text.splitlines()
    failures: list[Failure] = []
    i = 0
    while i < len(lines):
        m = VITEST_FAIL_HEAD_RE.match(lines[i])
        if not m:
            i += 1
            continue
        name = re.sub(r"\s+\[ .* \]$", "", m.group(1))
        detail: list[str] = []
        j = i + 1
        while j < len(lines) and not VITEST_SEPARATOR_RE.match(lines[j]) and not VITEST_FAIL_HEAD_RE.match(lines[j]) \
                and not VITEST_FILES_RE.match(lines[j]):
            line = lines[j].strip()
            if line and not VITEST_CODE_FRAME_RE.match(lines[j]):
                loc = re.match(r"^❯\s+(\S+:\d+(?::\d+)?)", line)
                detail.append(f"at {loc.group(1)}" if loc else line)
            j += 1
        first = next((d for d in detail if not d.startswith("at ")), "")
        where = next((d for d in detail if d.startswith("at ")), "")
        rest = [d for d in detail if d not in (first, where)]
        failures.append(Failure(name, [d for d in (first, where) if d] + rest))
        i = j
    errors = sum(int(n) for n in VITEST_ERRORS_RE.findall(text))
    if errors:
        section = re.search(r"Unhandled Errors?\s*⎯+\s*\n(.*?)(?:\n\s*⎯{3,}|\n\s*Test Files|\Z)", text, re.S)
        detail = [l.strip() for l in (section.group(1).splitlines() if section else []) if l.strip()][:6]
        failures.append(Failure(f"vitest: {errors} unhandled error(s)", detail))
    if not files:
        errs = [l.strip() for l in lines if re.match(r"^\s*(?:\w*Error\b|Startup Error|✗|×|failed to load)", l.strip())]
        failures.append(Failure("vitest: no test ran (no summary)", errs[:6] or [l.strip() for l in lines if l.strip()][-6:]))
    return totals, failures, True


def parse_vitest_json(data: dict, root: str | None = None) -> tuple[Totals, list[Failure], list[tuple[str, str]]]:
    """The Vitest JSON reporter's file: (totals, failures, [(test full name, ok|FAILED)])."""
    totals = Totals(passed=int(data.get("numPassedTests") or 0), failed=int(data.get("numFailedTests") or 0),
                    ignored=int(data.get("numPendingTests") or 0) + int(data.get("numTodoTests") or 0))
    failures: list[Failure] = []
    results: list[tuple[str, str]] = []
    for suite in data.get("testResults") or []:
        path = str(suite.get("name") or "?")
        if root and os.path.isabs(path):
            with contextlib.suppress(ValueError):
                path = os.path.relpath(path, root)
        asserts = suite.get("assertionResults") or []
        if suite.get("status") == "failed" and not asserts:
            msg = [l.strip() for l in str(suite.get("message") or "").splitlines() if l.strip()]
            failures.append(Failure(f"{path} (failed to load)", msg[:6]))
            totals.failed += 1
        for a in asserts:
            name = " > ".join([path, *[str(t) for t in a.get("ancestorTitles") or []], str(a.get("title") or "")])
            status = a.get("status")
            if status in ("passed", "failed"):
                results.append((name, "ok" if status == "passed" else "FAILED"))
            if status != "failed":
                continue
            msg = [l for l in "\n".join(str(x) for x in a.get("failureMessages") or []).splitlines() if l.strip()]
            first = msg[0].strip() if msg else ""
            loc = next((re.search(r"(\S+:\d+:\d+)\)?\s*$", l) for l in msg[1:]
                        if l.strip().startswith("at ") and "node_modules" not in l), None)
            failures.append(Failure(name, [d for d in (first, f"at {loc.group(1)}" if loc else "") if d]))
    return totals, failures, results


def read_vitest_json(path: str | None) -> dict | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "testResults" in data else None


def package_script(tokens: list[str], cwd: str) -> tuple[str | None, str, list[str]]:
    """(the package.json script text, its directory, the arguments after the script name) of a
    `pnpm|npm|yarn [-C DIR|--dir DIR|--prefix DIR] [run] NAME ...` command; (None, cwd, []) otherwise."""
    if not tokens or os.path.basename(tokens[0]) not in ("pnpm", "npm", "yarn"):
        return None, cwd, []
    i, d = 1, cwd
    while i < len(tokens) and tokens[i].startswith("-"):
        t = tokens[i]
        if t in ("-C", "--dir", "--prefix", "--cwd") and i + 1 < len(tokens):
            d, i = os.path.join(d, tokens[i + 1]), i + 2
        elif re.match(r"^--(?:dir|prefix|cwd)=", t):
            d, i = os.path.join(d, t.split("=", 1)[1]), i + 1
        else:
            return None, cwd, []  # --filter, -r: a workspace fan-out this resolver does not follow
    if i < len(tokens) and tokens[i] == "run":
        i += 1
    if i >= len(tokens) or tokens[i] in ("exec", "dlx", "x", "install", "add"):
        return None, cwd, []
    try:
        with open(os.path.join(d, "package.json"), encoding="utf-8") as fh:
            scripts = json.load(fh).get("scripts") or {}
    except (OSError, ValueError, AttributeError):
        return None, cwd, []
    script = scripts.get(tokens[i])
    return (script if isinstance(script, str) else None), d, tokens[i + 1:]


def _strip_runner_words(tokens: list[str]) -> list[str]:
    while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
        tokens = tokens[1:]
    if tokens and os.path.basename(tokens[0]) in ("env", "time", "rtk"):
        return _strip_runner_words(tokens[1:])
    if tokens and tokens[0] in ("npx", "bunx", "pnpx"):
        return [t for t in tokens[1:] if not t.startswith("-")][:1] + tokens[2:]
    if tokens[:2] in (["pnpm", "exec"], ["yarn", "exec"], ["npm", "exec"], ["pnpm", "dlx"]):
        return tokens[2:]
    if tokens[:2] in (["pnpm", "vitest"], ["yarn", "vitest"]):
        return tokens[1:]
    return tokens


def is_vitest(command: list[str], cwd: str, depth: int = 0) -> bool:
    """True when the command runs Vitest: the binary itself, or a package script that names it."""
    words = _strip_runner_words(list(command))
    if not words:
        return False
    if os.path.basename(words[0]) == "vitest":
        return True
    script, d, _ = package_script(words, cwd)
    if not script:
        return False
    if re.search(r"\bvitest\b", script):
        return True
    if depth >= 2 or re.search(r"&&|\|\||[;|`$]", script):
        return False
    try:
        return is_vitest(shlex.split(script), d, depth + 1)
    except ValueError:
        return False


def profile_names_typescript(root: str) -> bool:
    """True when the repository profile's `languages` list names typescript (the JSON reporter's switch)."""
    try:
        import repo_profile
        langs = repo_profile.get(root, "languages")
    except Exception:  # noqa: BLE001 - no usable profile: run the command as written
        return False
    return isinstance(langs, list) and "typescript" in langs


def vitest_json_args(command: list[str], json_path: str) -> list[str]:
    """The command with the JSON reporter added beside the default one."""
    extra = ["--reporter=default", "--reporter=json", f"--outputFile.json={json_path}"]
    words = _strip_runner_words(list(command))
    if words and os.path.basename(words[0]) == "npm" and "--" not in command:
        extra = ["--", *extra]
    return list(command) + extra


def parse_generic(text: str) -> tuple[Totals, list[Failure], bool]:
    # MSBuild's summary prints `0 Error(s)` / `0 Warning(s)` on a green build: a count, not a failure.
    zero_count = re.compile(r"^\s*0 (?:Error|Warning)\(s\)\s*$")
    # A line is classified by its leading status: a `PASS`/`ok` line whose test name contains FAIL is a pass.
    passed = re.compile(r"^\s*(?:PASS|PASSED|ok)\b", re.I)
    keep = [line for line in ANSI_RE.sub("", text).splitlines()
            if re.search(r"\bFAIL(?:ED)?\b|\bError\b", line) and not zero_count.match(line)
            and not passed.match(line)]
    if not keep:
        return Totals(), [], False
    return Totals(failed=len(keep)), [Failure(line.strip()) for line in keep], True


PARSERS: list[tuple[str, "callable[[str], tuple[Totals, list[Failure], bool]]"]] = [
    ("cargo", parse_cargo),
    ("nextest", parse_nextest),
    ("pytest", parse_pytest),
    ("bun", parse_bun),
    ("vitest", parse_vitest),
    ("dotnet", parse_dotnet),
    ("bats/tap", parse_bats),
    ("suites", parse_suites),
]


def failure_headline(fl: Failure) -> str:
    """One line for a failure: its first assertion/panic message with the location, when the
    detail has one (cargo `panicked at file:line:col:` plus the message line, the older
    `panicked at 'msg', file:line:col`, a bun `error:` line plus its `at ... (file:line)`,
    pytest's message plus `at file:line`); otherwise its first detail line."""
    detail = [l.strip() for l in fl.detail if l.strip()]
    for i, l in enumerate(detail):
        m = re.search(r"panicked at ([^\s:']+:\d+(?::\d+)?):?\s*$", l)
        if m:
            return f"{m.group(1)} {detail[i + 1] if i + 1 < len(detail) else ''}".strip()
        m = re.search(r"panicked at '(.*)', (\S+:\d+(?::\d+)?)\s*$", l)
        if m:
            return f"{m.group(2)} {m.group(1)}"
    if detail and detail[0].startswith("error:"):
        loc = next((re.search(r"\(?([^\s()]+:\d+(?::\d+)?)\)?$", l) for l in detail if l.startswith("at ")), None)
        return f"{loc.group(1) + ' ' if loc else ''}{detail[0]}"
    return " | ".join(detail[:2])


def parse_log(text: str, vitest_json: str | None = None, root: str | None = None) -> tuple[str, Totals, list[Failure]]:
    """Auto-detect and combine every specific parser that finds something;
    fall back to the generic FAIL/Error scan only when none of them did. With
    `vitest_json` (the JSON reporter's file, when the run wrote one) Vitest's
    verdict comes from that file instead of the text."""
    totals = Totals()
    failures: list[Failure] = []
    matched: list[str] = []
    data = read_vitest_json(vitest_json)
    if data is not None:
        t, f, _ = parse_vitest_json(data, root)
        matched.append("vitest-json")
        totals, failures = t, list(f)
    for name, fn in PARSERS:
        if name == "vitest" and data is not None:
            continue
        t, f, ok = fn(text)
        if ok:
            matched.append(name)
            totals.passed += t.passed
            totals.failed += t.failed
            totals.ignored += t.ignored
            failures += f
    if matched:
        return ",".join(matched), totals, failures
    t, f, ok = parse_generic(text)
    if ok:
        return "generic", t, f
    return "", Totals(), []


# --------------------------------------------------------------------- digest


UNPARSED_ERR = re.compile(r"error TS\d+|\berror\b|\bERROR\b|\bFAIL(?:ED)?\b|\bpanicked\b|Traceback|\bnot ok\b|✗|✘")


def clean_log_lines(text: str) -> list[str]:
    """Log lines for a digest: colour codes stripped, blank lines dropped, a run of identical
    lines collapsed into one with `(xN)`."""
    rows: list[list] = []
    for raw in ANSI_RE.sub("", text).splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if rows and rows[-1][0] == line:
            rows[-1][1] += 1
        else:
            rows.append([line, 1])
    return [l if n == 1 else f"{l} (x{n})" for l, n in rows]


def format_body(
    parser: str,
    totals: Totals,
    failures: list[Failure],
    max_failures: int,
    lines_n: int,
    line_chars: int,
    log_text: str,
    root: str | None = None,
) -> list[str]:
    """The reusable part of the digest: totals + capped failures, or (when
    nothing parsed) the log's tail. No header — callers own that. `root`
    resolves a suite aggregator's relative log path."""
    out: list[str] = []
    suites = "suites" in parser.split(",")
    if suites:
        suite_details(log_text, failures, root, lines_n)
    if parser:
        skipped = f"  skipped {totals.skipped} (NOT VERIFIED, not passed)" if totals.skipped else ""
        out.append(f"passed {totals.passed}  failed {totals.failed}  ignored {totals.ignored}{skipped}  ({parser})")
        shown = failures[:max_failures]
        for fl in shown:
            out.append(f"FAIL {fl.name}")
            for l in fl.detail[:lines_n]:
                out.append("  " + cut(l, line_chars))
            if len(fl.detail) > lines_n:
                out.append(f"  (+{len(fl.detail) - lines_n} more lines of this failure, see log)")
        remaining = len(failures) - len(shown)
        if remaining > 0:
            out.append(f"(+{remaining} more failures, see log)")
        if failures and "cargo" in parser.split(","):
            bins = failing_binaries(log_text)
            if bins:
                out.append("failed in: " + cut(", ".join(bins), line_chars))
        elif len(failures) > 3 and "pytest" in parser.split(","):
            files: dict[str, int] = {}
            for fl in failures:
                files[fl.name.split("::")[0]] = files.get(fl.name.split("::")[0], 0) + 1
            out.append("failing files: " + cut(", ".join(f"{f} ({n})" for f, n in files.items()), line_chars))
        if suites:
            out += [cut(l, line_chars) for l in suite_notes(log_text, root, max_failures)]
    else:
        rows = clean_log_lines(log_text)
        errs = [l for l in rows if UNPARSED_ERR.search(l)]
        if errs:
            out.append("no recognized test output; first error lines of the log (truncated, open the log for more):")
            shown = errs[:lines_n]
        else:
            out.append("no recognized test output; last lines of the log (truncated, open the log for more):")
            shown = rows[-lines_n:]
        for l in shown:
            out.append("  " + cut(l, line_chars))
    return out


def format_digest(
    display_cmd: str,
    exit_code: int,
    wall: float,
    log_path: str,
    parser: str,
    totals: Totals,
    failures: list[Failure],
    max_failures: int,
    lines_n: int,
    line_chars: int,
    log_text: str,
    root: str | None = None,
) -> str:
    short = display_cmd if len(display_cmd) <= 200 else display_cmd[:197] + "..."
    out = [f"$ {short}", f"exit {exit_code}  {wall:.1f}s  log: {log_path}"]
    out += format_body(parser, totals, failures, max_failures, lines_n, line_chars, log_text, root)
    return "\n".join(out)


# ------------------------------------------------------------------------ run


def execute(
    argv: list[str], log_path: str, cwd: str | None, vm: str | None = None, pidfile: str | None = None
) -> tuple[int, float, str]:
    """One run: every byte of stdout+stderr to log_path. Returns (exit, wall, log text).
    With `vm` and `pidfile`, a host-side exit for any reason (SIGINT/SIGTERM/SIGHUP,
    an exception, a normal finish) tears down the VM-side runner before returning,
    so a killed wrapper leaves nothing holding the suite window or the lease."""
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    start = time.time()
    saved: dict[int, object] = {}
    if vm and pidfile:
        def bail(signum, _frame):
            raise SystemExit(128 + signum)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with contextlib.suppress(ValueError, OSError):  # not the main thread
                saved[sig] = signal.signal(sig, bail)
    # A host run takes a host build slot (build_slots.py) so concurrent runs do not swap the machine; a VM
    # run builds in the VM, which has its own suite lease. Wall time starts once the slot is held.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import build_slots
    # A focused per-package check rides the light lane, so it never queues behind a full build.
    host_slot = contextlib.nullcontext(0.0) if vm else build_slots.slot(
        "run_tests " + (cwd or os.getcwd()), log=lambda m: print("run_tests: " + m, file=sys.stderr, flush=True),
        light=build_slots.is_light(argv))
    try:
        with host_slot, open(log_path, "w", encoding="utf-8", errors="replace") as fh:
            start = time.time()
            proc = subprocess.Popen(argv, stdout=fh, stderr=subprocess.STDOUT, cwd=cwd,
                                    env=None if vm else build_slots.held_env())
            try:
                proc.wait()
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=5)
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
    finally:
        if vm and pidfile:
            vm_teardown(vm, pidfile)
        for sig, old in saved.items():
            signal.signal(sig, old)  # type: ignore[arg-type]
    wall = time.time() - start
    with open(log_path, encoding="utf-8", errors="replace") as fh:
        return proc.returncode, wall, fh.read()


def digest_of(path: str, args: argparse.Namespace) -> tuple[str, int]:
    """(digest text, failure count) of a log on disk, no run."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    parser, totals, failures = parse_log(text, path + ".vitest.json", run_root(args))
    totals = apply_banners(totals, text, args.skip_banner)
    body = format_body(parser, totals, failures, args.max_failures, args.lines, args.line_chars, text, run_root(args))
    head = f"digest of {path} ({len(text)} chars)"
    return "\n".join([head, *body]), len(failures)


def run_root(args: argparse.Namespace) -> str | None:
    """The directory the command ran in: --workdir in the VM, else --cwd."""
    return args.workdir if args.vm else args.cwd


def git_head(cwd: str | None) -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=cwd or None, capture_output=True, text=True, timeout=20)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def suite_line(sha: str, base: str | None, totals: "Totals", rc: int, log_path: str) -> str:
    """The `SUITE: local on <sha>, base <sha> — <counts>; <log>` line phase-6-conditional.md asks for."""
    verdict = "passed" if rc == 0 else f"exit {rc}"
    return (f"SUITE: local on {sha}, base {(base or 'unknown')[:12]} — {totals.passed} passed, "
            f"{totals.failed} failed, {totals.ignored + totals.skipped} skipped, {verdict}; {log_path}")


def vitest_results(json_path: str | None, root: str | None) -> str:
    """The JSON reporter's per-test results as `✓ name` / `× name` lines, for --expect to judge."""
    data = read_vitest_json(json_path)
    if data is None:
        return ""
    _, _, results = parse_vitest_json(data, root)
    return "\n".join(f"{'✓' if st == 'ok' else '×'} {name}" for name, st in results)


def _drop(path: str | None) -> None:
    if path:
        with contextlib.suppress(OSError):
            os.remove(path)


def single_run(args: argparse.Namespace, argv: list[str], display: str, log_path: str) -> int:
    vjson = getattr(args, "vitest_json_path", None)
    _drop(vjson)
    rc, wall, log_text = execute(argv, log_path, args.cwd if not args.vm else None, args.vm, args.vm_pidfile)
    parser, totals, failures = parse_log(log_text, vjson, run_root(args) or os.getcwd())
    if vjson:
        log_text_for_proof = log_text + "\n" + vitest_results(vjson, run_root(args) or os.getcwd())
    else:
        log_text_for_proof = log_text
    totals = apply_banners(totals, log_text, args.skip_banner)
    out = format_digest(display, rc, wall, log_path, parser, totals, failures,
                        args.max_failures, args.lines, args.line_chars, log_text, run_root(args))
    missing = names_not_run(log_text, args.test) if args.test else []
    if missing:
        out += f"\nNOT RUN (matched no test): {', '.join(missing)}"
        rc = rc or 3
    if args.expect:
        held, line = proof(log_text_for_proof, args.test or args.proof_name, args.expect, args.skip_banner)
        out += "\n" + line
        rc = 0 if held else 4
    if args.build_log:
        import dossier_edit
        suite = [suite_line(git_head(args.cwd), args.suite_base, totals, rc, log_path)]
        if rc == 0:
            import evidence
            signed = evidence.sign(suite[0])   # None on a machine with no key
            if signed:
                suite.append(signed)
        out += "\n" + dossier_edit.log_or_say(args.build_log, suite)
    if rc != 0:
        out += f"\nlog: {log_path}"   # a failure's digest ends with the path of the full log
    print(out)
    return rc


def repeat_run(args: argparse.Namespace, argv: list[str], display: str, log_path: str) -> int:
    """N runs; per-run verdict, flaky tests (failed in some runs, not all)."""
    n = args.repeat
    first_rc = 0
    fail_counts: dict[str, int] = {}
    first_fail: tuple[str, Totals, list[Failure], str] | None = None
    short = display if len(display) <= 200 else display[:197] + "..."
    out = [f"$ {short}", f"repeat {n}x  logs: {log_path}.run1 .. .run{n}"]
    failed_runs = 0
    for k in range(1, n + 1):
        run_log = f"{log_path}.run{k}"
        vjson = getattr(args, "vitest_json_path", None)
        _drop(vjson)
        rc, wall, text = execute(argv, run_log, args.cwd if not args.vm else None, args.vm, args.vm_pidfile)
        parser, totals, failures = parse_log(text, vjson, run_root(args) or os.getcwd())
        bad = rc != 0 or bool(failures)
        out.append(f"RUN {k}/{n} {'fail' if bad else 'pass'}  exit {rc}  {wall:.1f}s")
        if bad:
            failed_runs += 1
            first_rc = first_rc or rc or 1
            for name in {f.name for f in failures}:
                fail_counts[name] = fail_counts.get(name, 0) + 1
            if first_fail is None:
                first_fail = (parser, totals, failures, text)
    out.append(f"{n - failed_runs} of {n} runs passed")
    flaky = sorted((c, nm) for nm, c in fail_counts.items() if c < n)
    always = sorted(nm for nm, c in fail_counts.items() if c == n)
    for c, nm in flaky[: args.max_failures]:
        out.append(f"FLAKY {nm} (failed {c}/{n})")
    for nm in always[: args.max_failures]:
        out.append(f"FAILS EVERY RUN {nm}")
    if first_fail:
        parser, totals, failures, text = first_fail
        out.append("first failing run:")
        out += ["  " + l for l in format_body(parser, totals, failures, args.max_failures, args.lines, args.line_chars, text, run_root(args))]
    print("\n".join(out))
    return first_rc


def detach(args: argparse.Namespace, own_args: list[str], command: list[str], log_path: str) -> int:
    """Start the same run in its own session and return at once."""
    for suffix in (".digest", ".exit", ".pid"):
        with contextlib.suppress(OSError):
            os.remove(log_path + suffix)
    child = [sys.executable, os.path.abspath(__file__),
             *[a for a in own_args if a != "--detach"], "--log", log_path, "--detached-child", "--", *command]
    proc = subprocess.Popen(child, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    with open(log_path + ".pid", "w", encoding="utf-8") as fh:
        fh.write(f"{proc.pid}\n")
    print(f"detached: pid {proc.pid}")
    print(f"log: {log_path}")
    print(f"pid file: {log_path}.pid")
    print(f"wait: python3 {shlex.quote(os.path.abspath(__file__))} --wait {shlex.quote(log_path)}")
    return 0


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_int(path: str, default: int) -> int:
    try:
        with open(path, encoding="utf-8") as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return default


EXIT_STILL_RUNNING = 6   # --wait hit its --wait-cap with the run still going: call --wait again


def read_float(path: str, default: float) -> float:
    try:
        with open(path, encoding="utf-8") as fh:
            return float(fh.read().strip())
    except (OSError, ValueError):
        return default


def wait(args: argparse.Namespace, log_path: str) -> int:
    """Block silently until the detached run's digest exists, then print it."""
    digest_path = log_path + ".digest"
    if not os.path.exists(log_path + ".pid") and not os.path.exists(digest_path):
        print(f"run_tests: no detached run for {log_path} (no {log_path}.pid)", file=sys.stderr)
        return 2
    start_path = log_path + ".waitstart"
    started = read_float(start_path, 0.0)
    with contextlib.suppress(OSError):
        if started and started < os.path.getmtime(log_path + ".pid"):
            started = 0.0   # a newer detached run on the same log: its own clock
    if not started or started > time.time():
        started = time.time()
        with contextlib.suppress(OSError):
            with open(start_path, "w", encoding="utf-8") as fh:
                fh.write(f"{started}\n")
    now0 = time.monotonic()
    deadline = now0 + max(0.0, args.timeout - (time.time() - started))   # the total timeout across --wait calls
    cap_at = now0 + args.wait_cap
    dead_polls = 0
    pause = 0.2
    while True:
        if os.path.exists(digest_path):
            with open(digest_path, encoding="utf-8", errors="replace") as fh:
                print(fh.read().rstrip("\n"))
            return read_int(log_path + ".exit", 0)
        pid = read_int(log_path + ".pid", 0)
        if pid and not alive(pid):
            dead_polls += 1
            if dead_polls >= 3:  # grace: the digest is written just before the child exits
                print(f"run_tests: pid {pid} ended without a digest (killed?); the log so far:")
                if os.path.exists(log_path):
                    print(digest_of(log_path, args)[0])
                return 125
        if time.monotonic() >= deadline:
            print(f"run_tests: still running after {args.timeout:.0f}s (pid {pid}); wait again with the same command")
            return 124
        if time.monotonic() >= cap_at:
            print(f"run_tests: still running after {args.wait_cap:.0f}s (pid {pid}), call --wait again: {shlex.quote(os.path.abspath(__file__))} --wait {shlex.quote(log_path)}")
            return EXIT_STILL_RUNNING
        time.sleep(min(pause, max(0.0, min(deadline, cap_at) - time.monotonic())))
        pause = min(pause * 1.5, 5.0)


def stack_env_preflight(args: argparse.Namespace, command: list[str]) -> tuple[str | None, list[str]]:
    """A VM run that sources the repo's stack env script first checks that the shared stack's settings are in
    step with this tree (scripts/stack_env.py), re-running up.sh from the persistent checkout when it can. When
    it cannot, the run goes ahead WITHOUT the env script and with the repo's skip switches, so the stack tests
    report as not run instead of the whole run refusing, and a `STACK-ENV: skipped ...` line heads the digest.
    Returns the (env script, command) to run. Never raises: any error leaves the run as it was."""
    if not args.vm or os.environ.get("ASD_STACK_ENV_CHECK", "1") == "0":
        return args.env_script, command
    try:
        import stack_env
        tree = args.workdir or args.cwd or os.getcwd()
        cfg = stack_env.config_for(tree)
        if not cfg:
            return args.env_script, command
        suite = stack_env.is_suite_run(cfg, command)
        if not suite and not stack_env.is_stack_run(cfg, args.env_script, command):
            return args.env_script, command
        res = stack_env.sync(tree, cfg, log=lambda t: print(t))
        if res["state"] != "skipped" or suite:
            if res["state"] != "ok":
                print(stack_env.line(res) if not suite or res["state"] == "synced" else
                      f"STACK-ENV: the full suite runs as asked, but the stack's settings are behind this tree "
                      f"({', '.join(res['missing'])} missing): {res['why']}")
            # The stack's settings are in step (or this is the suite): now the shared fake-llm fixture. A stale one
            # is rebuilt from the persistent checkout when that is safe, else the DB tests are skipped; the suite
            # gets the rebuild (from its own tree when needed) and is never skipped.
            fres = stack_env.fixture(tree, cfg, suite, log=lambda t: print(t))
            if fres["state"] == "ok":
                return args.env_script, command
            if fres["state"] == "rebuilt" or suite:
                print(stack_env.fixture_line(fres) if fres["state"] == "rebuilt" else
                      "STACK-ENV: the full suite runs as asked, but the fake-llm fixture is stale: " + fres["why"])
                return args.env_script, command
            res = fres
            print(stack_env.fixture_line(res))
        else:
            print(stack_env.line(res))
        env_script, command = stack_env.strip_env_script(cfg, args.env_script, command)
        skips = [f"{k}={v}" for k, v in sorted((cfg.get("skip_env") or {}).items())]
        banner = cfg.get("skip_banner") or []
        args.skip_banner = list(getattr(args, "skip_banner", None) or []) + ([banner] if isinstance(banner, str) else list(banner))
        return env_script, (["env", *skips] if skips else []) + command
    except Exception as err:  # noqa: BLE001 - a preflight problem must never cost the run
        print(f"STACK-ENV: check failed ({err}); running as asked")
        return args.env_script, command


def run(args: argparse.Namespace, own_args: list[str]) -> int:
    command = args.command
    if not command:
        print("run_tests: no command given after --", file=sys.stderr)
        return 2
    if args.vm and not args.workdir:
        print("run_tests: --vm requires --workdir", file=sys.stderr)
        return 2
    if args.expect and not (args.test or args.proof_name):
        print("run_tests: --expect needs the tests it judges: --test NAME (cargo) or --proof-name NAME", file=sys.stderr)
        return 2
    if args.expect and args.repeat and args.repeat > 1:
        print("run_tests: --expect judges one run; drop --repeat", file=sys.stderr)
        return 2
    if args.test:
        try:
            command = add_test_filters(command, args.test)
        except ValueError as err:
            print(f"run_tests: {err}", file=sys.stderr)
            return 2

    log_path = args.log or default_log_path(args.command)
    args.vitest_json_path = None
    if (args.vitest_json != "off" and not args.vm and not any(w.startswith("--reporter") for w in command)
            and is_vitest(command, args.cwd or os.getcwd())
            and (args.vitest_json == "on" or profile_names_typescript(args.cwd or os.getcwd()))):
        args.vitest_json_path = log_path + ".vitest.json"
        command = vitest_json_args(command, args.vitest_json_path)

    args.vm_pidfile = vm_pidfile() if args.vm else None
    if not args.print_cmd and not args.detach:
        env_script, command = stack_env_preflight(args, command)
    else:
        env_script = args.env_script
    argv, display = build_command(args.vm, args.workdir, env_script, args.path_prepend, command, args.vm_pidfile)
    if args.print_cmd:
        print(display)
        return 0
    if args.detach:
        return detach(args, own_args, args.command, log_path)
    if args.repeat and args.repeat > 1:
        return repeat_run(args, argv, display, log_path)
    return single_run(args, argv, display, log_path)


def run_detached_child(args: argparse.Namespace, own_args: list[str]) -> int:
    """The detached half: run, then leave LOG.exit and LOG.digest behind (the
    digest last, atomically, so a waiter that sees it can trust LOG.exit)."""
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    log_path = args.log or default_log_path(args.command)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = run(args, own_args)
    for suffix, text in ((".exit", f"{rc}\n"), (".digest", buf.getvalue())):
        tmp = f"{log_path}{suffix}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, log_path + suffix)
    return rc


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else argv
    if "--" in raw:
        idx = raw.index("--")
        own_args, command = raw[:idx], raw[idx + 1 :]
    else:
        own_args, command = raw, []

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--log", help="log file path (default: a hash of the command, under $TMPDIR)")
    ap.add_argument("--build-log", metavar="DOSSIER", help="after a single run, append `SUITE: local on <sha>, base <sha> — <counts>; <log>` to this dossier's Build log (full-suite runs only; not for focused runs)")
    ap.add_argument("--suite-base", metavar="SHA", help="with --build-log: the target baseline sha the line names")
    ap.add_argument("--max-failures", type=int, default=10)
    ap.add_argument("--lines", type=int, default=15, help="detail lines per failure / tail lines when nothing parses")
    ap.add_argument("--line-chars", type=int, default=300)
    ap.add_argument("--vm", help="run inside `limactl shell VM -- bash -lc ...`")
    ap.add_argument("--workdir", help="cd here inside the VM (required with --vm)")
    ap.add_argument("--env-script", help="sourced before the command (inside the VM with --vm, else in a local bash)")
    ap.add_argument("--path-prepend", help="prepended to PATH, inside the VM ($HOME stays live there)")
    ap.add_argument("--cwd", help="cwd for a direct (non-VM) run; with --digest, resolves a suite aggregator's relative log path")
    ap.add_argument("--test", action="append", default=[], metavar="NAME", help="append a test filter to a cargo command")
    ap.add_argument("--repeat", type=int, default=0, metavar="N", help="run N times; report flaky tests")
    ap.add_argument("--expect", choices=("red", "green"), help="prove the named tests failed (red) or passed (green); exit 0 when they did, 4 when not")
    ap.add_argument("--proof-name", action="append", default=[], metavar="NAME", help="a test --expect judges, for a command --test cannot filter")
    ap.add_argument("--detach", action="store_true", help="run detached; print the log path, pid file and --wait command")
    ap.add_argument("--wait", metavar="LOG", help="block until the detached run on LOG ends; print its digest")
    ap.add_argument("--timeout", type=float, default=3600, help="--wait: give up after this many seconds in total, across --wait calls")
    ap.add_argument("--wait-cap", type=float, default=float(os.environ.get("ASD_WAIT_CAP") or 270), metavar="SECONDS",
                    help="--wait: longest block per call (default 270, or $ASD_WAIT_CAP); exit 6 when the run is still going")
    ap.add_argument("--digest", metavar="LOG", help="print the digest of an existing log; run nothing")
    ap.add_argument("--skip-banner", action="append", default=[], metavar="REGEX", help="a line a test prints when it returned early for want of the environment (also the stack config's `skip_banner`); each match moves one test from passed to `skipped N`, and --expect green refuses on it")
    ap.add_argument("--print-cmd", action="store_true", help="print the full paste-safe command; run nothing")
    ap.add_argument("--vitest-json", choices=("auto", "on", "off"), default="auto",
                    help="add Vitest's JSON reporter (LOG.vitest.json) to a recognised vitest command: auto when the "
                         "profile's languages names typescript, on always, off never")
    ap.add_argument("--detached-child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    args = ap.parse_args(own_args)
    args.command = command
    if args.selftest:
        return selftest()
    if args.digest:
        try:
            text, nfail = digest_of(args.digest, args)
        except OSError as err:
            print(f"run_tests: {err}", file=sys.stderr)
            return 2
        print(text)
        return 1 if nfail else 0
    if args.wait:
        return wait(args, args.wait)
    if args.detached_child:
        return run_detached_child(args, own_args)
    return run(args, own_args)


# -------------------------------------------------------------------- selftest

CARGO_MULTI_BINARY = """running 3 tests
test a ... ok
test b ... ok
test c ... FAILED

failures:

---- c stdout ----
thread 'c' panicked at src/lib.rs:10:5:
assertion failed: left == right

failures:
    c

test result: FAILED. 2 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s

running 2 tests
test d ... ok
test e ... ok

test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
"""

CARGO_COMPILE_ERROR = """   Compiling foo v0.1.0
error[E0433]: failed to resolve: use of undeclared crate or module `bar`
 --> src/main.rs:3:5
  |
3 |     bar::do_it();
  |     ^^^ use of undeclared crate or module `bar`

error: could not compile `foo` due to previous error
"""

NEXTEST_LOG_BIN = """    Starting 2 tests across 1 binary
        FAIL [   0.018s] (1/2) platform::suite checkpoint_fault_shape_test::alpha_is_refused
        FAIL [   0.021s] (2/2) platform::suite checkpoint_fault_shape_test::beta_is_refused
------------
     Summary [   0.030s] 2 tests run: 0 passed, 2 failed, 0 skipped
"""

NEXTEST_LOG = """    Starting 10 tests
        FAIL [   0.023s] my-crate tests::foo
        FAIL [   0.031s] my-crate tests::bar
------------
     Summary [   0.045s] 10 tests run: 8 passed, 2 failed, 0 skipped
"""

DOTNET_LOG = """\x1b[31mfailed Twipe.Ingest.Tests.LoaderTests.Reads_supplement_only (0ms)
\x1b[m  from /w/Source/Twipe.Ingest.Tests/bin/Debug/net10.0/Twipe.Ingest.Tests.dll (net10.0|arm64)
  Assert.Equal() Failure: Collections differ at index 0
  Expected: "a.json"
  Actual:   "b.json"
    at Twipe.Ingest.Tests.LoaderTests.Reads_supplement_only() in /w/LoaderTests.cs:327
    --- End of stack trace from previous location ---
Exit code: 2

Test run summary: Failed!
  total: 205
  failed: 1
  succeeded: 204
  skipped: 0
  duration: 1s 118ms
Test run completed with non-success exit code: 2

Test run summary: Passed!
  total: 43
  failed: 0
  succeeded: 42
  skipped: 1
  duration: 300ms
Passed!  - Failed:     0, Passed:    10, Skipped:     2, Total:    12, Duration: 1 s - Old.Tests.dll (net8.0)
"""

PYTEST_LOG = """collected 10 items
FAILED tests/test_x.py::test_y - assert 1 == 2
FAILED tests/test_z.py::test_w - AssertionError
=== 2 failed, 8 passed in 1.23s ===
"""

BATS_LOG = """1..3
ok 1 first test
not ok 2 second test
# (in test file x.bats, line 5)
# `false' failed
ok 3 third test
"""

GENERIC_LOG = """Running suite...
Error: something broke
Test FAILED unexpectedly
Done.
"""

SUITES_OUT = """scripts/check_a.sh PASS
(linux) run: nextest default FAIL (exit 100)
deploy/host/host_smoke.sh SKIP: needs deploy/secrets/init.json
(linux) doc: harness FAIL (exit 101)
log .discovery/run-all-tests.log
run_all_tests.sh: 1 passed, 2 failed, 1 skipped
"""

SUITES_FULL_LOG = """
===== scripts/check_a.sh =====
ok
----- scripts/check_a.sh: 2s -----

===== (linux) run: nextest default =====
    Starting 3 tests
        FAIL [   0.023s] my-crate tests::foo
     Summary [   0.045s] 3 tests run: 2 passed, 1 failed, 0 skipped
----- (linux) run: nextest default: 417s -----

===== (linux) doc: harness =====
line one
the doc build broke here
----- (linux) doc: harness: 9s -----
"""

NO_PARSE_LOG = """Compiling...
Linking...
Build finished in 3.2s
"""


BUN_LOG = """bun test v1.1.20 (abc123)

src/math.test.ts:
\u2713 adds numbers [0.12ms]
error: expect(received).toBe(expected)

Expected: 4
Received: 5

      at <anonymous> (/repo/src/math.test.ts:12:17)
\u2717 math > subtracts [1.31ms]
(fail) math > subtracts [1.31ms]

 1 pass
 1 fail
 2 expect() calls
Ran 2 tests across 1 files. [18.00ms]
"""

PYTEST_LOCATED_LOG = """collected 3 items

tests/test_a.py ..F.F                                                    [100%]

=================================== FAILURES ===================================
______________________________ test_parse_empty ________________________________

    def test_parse_empty():
>       assert parse("") == []
E       AssertionError: assert None == []

tests/test_a.py:14: AssertionError
______________________ TestLoad.test_missing_key ______________________________

>       raise KeyError("x")
E       KeyError: 'x'

tests/test_a.py:30: KeyError
=========================== short test summary info ============================
FAILED tests/test_a.py::test_parse_empty - AssertionError: assert None == []
FAILED tests/test_a.py::TestLoad::test_missing_key - KeyError: 'x'
========================= 2 failed, 3 passed in 0.12s ==========================
"""

CARGO_OLD_PANIC_LOG = """running 1 test
test q ... FAILED

failures:

---- q stdout ----
thread 'q' panicked at 'index out of range', src/idx.rs:7:9
note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace

failures:
    q

test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
"""

CARGO_PER_TARGET_ERRORS = """   Compiling foo v0.1.0
error[E0425]: cannot find value `x` in this scope
 --> src/lib.rs:4:5
  |
4 |     x
  |     ^ not found in this scope

error[E0425]: cannot find value `x` in this scope
 --> src/lib.rs:4:5
  |
4 |     x
  |     ^ not found in this scope

error: could not compile `foo` (lib test) due to 1 previous error
"""

CARGO_BINARIES_LOG = """     Running unittests src/lib.rs (target/debug/deps/foo-1)

running 1 test
test a ... ok

test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s

     Running tests/api.rs (target/debug/deps/api-2)

running 1 test
test c ... FAILED

failures:

---- c stdout ----
thread 'c' panicked at tests/api.rs:10:5:
assertion `left == right` failed
  left: 1
 right: 2

failures:
    c

test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
"""

VITEST_PASS = """
 RUN  v3.2.4 /repo/apps/web

 \u2713 |unit| lib/money.spec.ts (12 tests) 8ms
 \u2713 |unit| lib/date.spec.ts (4 tests | 1 skipped) 3ms

 Test Files  2 passed (2)
      Tests  15 passed | 1 skipped (16)
   Start at  10:11:12
   Duration  1.20s (transform 120ms, setup 0ms, collect 300ms, tests 11ms)
"""

VITEST_FAIL = """
 RUN  v3.2.4 /repo/apps/web

 \u276f |unit| lib/money.spec.ts (12 tests | 2 failed | 1 skipped) 9ms
   \u2713 money > formats cents 1ms
   \u00d7 money > rounds half-up 3ms
     \u2192 expected '1.01' to be '1.02' // Object.is equality
   \u00d7 money > refuses NaN 1ms
 \u2713 |unit| lib/date.spec.ts (4 tests) 3ms

\u23af\u23af\u23af\u23af\u23af\u23af\u23af Failed Suites 1 \u23af\u23af\u23af\u23af\u23af\u23af\u23af

 FAIL  |db| lib/repo.db.spec.ts [ lib/repo.db.spec.ts ]
Error: connect ECONNREFUSED 127.0.0.1:5432
 \u276f test/global-setup.ts:10:3

\u23af\u23af\u23af\u23af\u23af\u23af\u23af Failed Tests 2 \u23af\u23af\u23af\u23af\u23af\u23af\u23af

 FAIL  |unit| lib/money.spec.ts > money > rounds half-up
AssertionError: expected '1.01' to be '1.02' // Object.is equality

Expected: "1.02"
Received: "1.01"

 \u276f lib/money.spec.ts:14:30
     12|   it("rounds half-up", () => {
     13|     const v = format(1.015)
     14|     expect(v).toBe("1.02")
       |                              ^
     15|   })

\u23af\u23af\u23af\u23af\u23af\u23af\u23af\u23af\u23af\u23af\u23af[1/2]\u23af

 FAIL  |unit| lib/money.spec.ts > money > refuses NaN
AssertionError: expected [Function] to throw an error
 \u276f lib/money.spec.ts:20:5

\u23af\u23af\u23af\u23af\u23af\u23af\u23af\u23af\u23af\u23af\u23af[2/2]\u23af

 Test Files  2 failed | 1 passed (3)
      Tests  2 failed | 13 passed | 1 skipped (16)
   Start at  10:11:12
   Duration  1.30s
"""

VITEST_CRASH = """
 RUN  v3.2.4 /repo/apps/web

Error: Cannot find module '/repo/apps/web/test/env-setup.ts'
    at ModuleLoader.resolve (node:internal/modules/esm/loader:1)
 ELIFECYCLE  Test failed. See above for more details.
"""

VITEST_SHARDS = """
 RUN  v3.2.4 /repo/apps/web --shard=1/2

 Test Files  3 passed (3)
      Tests  20 passed (20)

 RUN  v3.2.4 /repo/apps/web --shard=2/2

 \u276f |unit| lib/x.spec.ts (3 tests | 1 failed) 4ms

\u23af\u23af\u23af\u23af\u23af\u23af\u23af Failed Tests 1 \u23af\u23af\u23af\u23af\u23af\u23af\u23af

 FAIL  |unit| lib/x.spec.ts > x > works
TypeError: x is not a function
 \u276f lib/x.spec.ts:3:9

 Test Files  1 failed | 2 passed (3)
      Tests  1 failed | 18 passed | 2 todo (21)
"""

VITEST_JSON = {
    "numTotalTestSuites": 3, "numFailedTestSuites": 1, "numPassedTests": 13, "numFailedTests": 1,
    "numPendingTests": 1, "numTodoTests": 1, "success": False,
    "testResults": [
        {"name": "/repo/apps/web/lib/money.spec.ts", "status": "failed", "message": "",
         "assertionResults": [
             {"ancestorTitles": ["money"], "title": "formats cents", "fullName": "money formats cents", "status": "passed",
              "failureMessages": []},
             {"ancestorTitles": ["money"], "title": "rounds half-up", "fullName": "money rounds half-up",
              "status": "failed", "failureMessages": [
                  "AssertionError: expected '1.01' to be '1.02' // Object.is equality\n"
                  "    at /repo/node_modules/vitest/dist/x.js:1:1\n"
                  "    at /repo/apps/web/lib/money.spec.ts:14:30"]}]},
        {"name": "/repo/apps/web/lib/repo.db.spec.ts", "status": "failed",
         "message": "Error: connect ECONNREFUSED 127.0.0.1:5432\n    at global-setup.ts:10:3", "assertionResults": []},
    ],
}


def selftest_vitest(check) -> None:
    parser, totals, fails = parse_log(VITEST_PASS)
    check("vitest pass: totals", parser == "vitest" and totals == Totals(passed=15, failed=0, ignored=1) and not fails)
    parser, totals, fails = parse_log(VITEST_FAIL)
    names = [f.name for f in fails]
    check("vitest fail: totals", totals == Totals(passed=13, failed=2, ignored=1))
    check("vitest fail: each failing test named without its project label",
          "lib/money.spec.ts > money > rounds half-up" in names and "lib/money.spec.ts > money > refuses NaN" in names)
    check("vitest fail: a suite that failed to load is a failure", "lib/repo.db.spec.ts" in names)
    head = failure_headline(next(f for f in fails if f.name.endswith("rounds half-up")))
    check("vitest fail: first message and location, no code frame",
          "AssertionError: expected '1.01'" in head and "at lib/money.spec.ts:14:30" in head
          and not any("12|" in d for f in fails for d in f.detail))
    parser, totals, fails = parse_log(VITEST_CRASH)
    check("vitest crash before any test: one failure with the error",
          parser == "vitest" and len(fails) == 1 and fails[0].name.startswith("vitest: no test ran")
          and any("Cannot find module" in d for d in fails[0].detail))
    parser, totals, fails = parse_log(VITEST_SHARDS)
    check("vitest shards: summaries summed", totals == Totals(passed=38, failed=1, ignored=2)
          and [f.name for f in fails] == ["lib/x.spec.ts > x > works"])
    t, f, results = parse_vitest_json(VITEST_JSON, "/repo/apps/web")
    check("vitest json: totals, a load failure counted", t == Totals(passed=13, failed=2, ignored=2))
    check("vitest json: failure named by path and titles, location outside node_modules",
          f[0].name == "lib/money.spec.ts > money > rounds half-up" and f[0].detail[-1] == "at /repo/apps/web/lib/money.spec.ts:14:30")
    check("vitest json: the suite that failed to load", f[1].name == "lib/repo.db.spec.ts (failed to load)"
          and "ECONNREFUSED" in f[1].detail[0])
    check("vitest json: per-test results", ("lib/money.spec.ts > money > formats cents", "ok") in results)
    out = outcomes(VITEST_FAIL, ["refuses NaN", "formats cents", "never ran"])
    check("vitest outcomes from the text", out == {"refuses NaN": "failed", "formats cents": "ok", "never ran": None})
    with tempfile.TemporaryDirectory() as td:
        jpath = os.path.join(td, "run.log.vitest.json")
        with open(jpath, "w") as fh:
            json.dump(VITEST_JSON, fh)
        parser, totals, fails = parse_log(VITEST_CRASH, jpath, "/repo/apps/web")
        check("the JSON file wins over the text", parser == "vitest-json" and totals.failed == 2 and len(fails) == 2)
        check("proof lines from the JSON", "\u2713 lib/money.spec.ts > money > formats cents" in vitest_results(jpath, "/repo/apps/web"))
        web = os.path.join(td, "apps", "web")
        os.makedirs(web)
        with open(os.path.join(td, "package.json"), "w") as fh:
            json.dump({"scripts": {"test": "pnpm -C apps/web test", "test:unit": "pnpm -C apps/web test --project unit",
                                   "test:affected": "node bin/test-affected.mjs", "lint": "oxlint ."}}, fh)
        with open(os.path.join(web, "package.json"), "w") as fh:
            json.dump({"scripts": {"test": "../../bin/vitest.sh run"}}, fh)
        check("recognised: pnpm test <spec> through two scripts", is_vitest(["pnpm", "test", "lib/a.spec.ts"], td))
        check("recognised: pnpm test:unit", is_vitest(["pnpm", "test:unit"], td))
        check("recognised: pnpm -C apps/web test", is_vitest(["pnpm", "-C", "apps/web", "test"], td))
        check("recognised: pnpm vitest, pnpm exec vitest, npx vitest, a bare vitest",
              all(is_vitest(c, td) for c in (["pnpm", "vitest", "run"], ["pnpm", "exec", "vitest", "run"],
                                              ["npx", "vitest", "run"], ["CI=1", "vitest", "run"])))
        check("not recognised: a node script, a lint, cargo",
              not any(is_vitest(c, td) for c in (["pnpm", "test:affected"], ["pnpm", "lint"], ["cargo", "test"])))
        check("the JSON reporter is added beside the default",
              vitest_json_args(["pnpm", "test", "a.spec.ts"], "/t/x.json")[-3:] ==
              ["--reporter=default", "--reporter=json", "--outputFile.json=/t/x.json"])
        check("npm gets `--` before the reporter flags", vitest_json_args(["npm", "test"], "/t/x.json")[2] == "--")
        fake = os.path.join(td, "fake-vitest")
        with open(fake, "w") as fh:
            fh.write("#!/bin/sh\nfor a in \"$@\"; do case $a in --outputFile.json=*) cp %s \"${a#--outputFile.json=}\";; esac; done\n"
                     "echo ' RUN  v3.2.4 /x'; exit 1\n" % shlex.quote(jpath))
        os.chmod(fake, 0o755)
        os.symlink(fake, os.path.join(td, "vitest"))
        buf = io.StringIO()
        log = os.path.join(td, "v.log")
        with contextlib.redirect_stdout(buf):
            rc = main(["--log", log, "--cwd", td, "--proof-name", "formats cents", "--expect", "green",
                       "--vitest-json", "on", "--", os.path.join(td, "vitest"), "run"])
        said = buf.getvalue()
        check("a vitest run reads its JSON file: totals and the proof", "(vitest-json)" in said and "failed 2" in said
              and "PROOF: green as expected" in said and rc == 0)
        saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR")}
        try:
            os.environ.pop("ASD_PROFILE", None)
            os.environ["ASD_PROFILES_DIR"] = os.path.join(td, "no-profiles")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                main(["--print-cmd", "--cwd", td, "--", os.path.join(td, "vitest"), "run"])
            check("no profile: the vitest command runs as written", "--reporter" not in buf.getvalue())
            prof = os.path.join(td, "p.json")
            with open(prof, "w") as fh:
                json.dump({"languages": ["typescript"]}, fh)
            os.environ["ASD_PROFILE"] = prof
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                main(["--print-cmd", "--cwd", td, "--", os.path.join(td, "vitest"), "run"])
            check("languages [typescript]: the JSON reporter is added", "--reporter=json" in buf.getvalue())
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def selftest() -> int:
    import evidence
    with evidence.no_host_key():   # this machine's evidence key must not change what a run logs here
        return selftest_cases()


def selftest_cases() -> int:
    os.environ["ASD_BUILD_SLOTS"] = "0"  # a self-test never waits on, or takes, a real host build slot
    failures_list: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures_list.append(name)

    parser, totals, fails = parse_log(CARGO_MULTI_BINARY)
    check("cargo multi-binary totals", totals == Totals(passed=4, failed=1, ignored=0))
    check("cargo multi-binary one failure named c", len(fails) == 1 and fails[0].name == "c")
    check("cargo panic detail captured", any("panicked at src/lib.rs:10:5" in l for l in fails[0].detail))

    parser, totals, fails = parse_log(CARGO_COMPILE_ERROR)
    check("compile error detected", parser.startswith("cargo"))
    check("compile error location", fails and fails[0].name == "src/main.rs:3:5")

    parser, totals, fails = parse_log(NEXTEST_LOG)
    check("nextest totals", totals == Totals(passed=8, failed=2))
    check("nextest names", [f.name for f in fails] == ["my-crate tests::foo", "my-crate tests::bar"])

    parser, totals, fails = parse_log(NEXTEST_LOG_BIN)
    check("nextest binary id with :: parsed", totals == Totals(passed=0, failed=2) and [f.name for f in fails] == [
        "platform::suite checkpoint_fault_shape_test::alpha_is_refused",
        "platform::suite checkpoint_fault_shape_test::beta_is_refused"])
    nb_names = ["checkpoint_fault_shape_test::alpha_is_refused", "checkpoint_fault_shape_test::beta_is_refused"]
    check("nextest binary id: proof judge reports red", proof(NEXTEST_LOG_BIN, nb_names, "red")[0])
    check("nextest binary id: not refused as did-not-run", "did not run" not in proof(NEXTEST_LOG_BIN, nb_names, "red")[1])
    check("nextest PASS line is ok", outcomes("        PASS [   0.004s] (1/1) platform::suite t::one\n", ["t::one"]) == {"t::one": "ok"})

    parser, totals, fails = parse_log(PYTEST_LOG)
    check("pytest totals", totals == Totals(passed=8, failed=2))
    check("pytest failure detail", fails[0].detail == ["assert 1 == 2"])

    parser, totals, fails = parse_log(DOTNET_LOG)
    check("dotnet totals summed over projects and both formats",
          parser == "dotnet" and totals == Totals(passed=256, failed=1, ignored=3))
    check("dotnet failure name and detail, stack and paths dropped",
          [f.name for f in fails] == ["Twipe.Ingest.Tests.LoaderTests.Reads_supplement_only"]
          and fails[0].detail[:3] == ["Assert.Equal() Failure: Collections differ at index 0", 'Expected: "a.json"', 'Actual:   "b.json"'])

    parser, totals, fails = parse_log(BATS_LOG)
    check("bats totals", totals == Totals(passed=2, failed=1))
    check("bats detail captured", fails and fails[0].detail == ["# (in test file x.bats, line 5)", "# `false' failed"])

    parser, totals, fails = parse_log(GENERIC_LOG)
    check("generic fallback triggers", parser == "generic" and totals.failed == 2)

    parser, totals, fails = parse_log("PASS: refuses FAIL (exit 1)\nPASS  rejects FAILED input\n2 passed, 0 failed\n")
    check("generic: a PASS line whose name contains FAIL is no failure (#441)", totals.failed == 0 and not fails)
    parser, totals, fails = parse_log("PASS: a FAIL (exit 1)\nFAIL: b\n")
    check("generic: a leading FAIL still counts (#441)", totals.failed == 1)


    # The parsed summary answers the follow-ups an orchestrator used to grep for.
    parser, totals, fails = parse_log(BUN_LOG)
    check("bun totals", parser == "bun" and totals == Totals(passed=1, failed=1))
    check("bun failure name without timing", [f.name for f in fails] == ["math > subtracts"])
    check("bun headline: assertion message with file:line",
          failure_headline(fails[0]) == "/repo/src/math.test.ts:12:17 error: expect(received).toBe(expected)")
    parser, totals, fails = parse_log(PYTEST_LOCATED_LOG)
    check("pytest failure keeps the message and gains file:line",
          fails[0].detail == ["AssertionError: assert None == []", "at tests/test_a.py:14"]
          and fails[1].detail[-1] == "at tests/test_a.py:30")
    parser, totals, fails = parse_log(CARGO_MULTI_BINARY)
    check("cargo headline: panic location then message", failure_headline(fails[0]) == "src/lib.rs:10:5 assertion failed: left == right")
    parser, totals, fails = parse_log(CARGO_OLD_PANIC_LOG)
    check("cargo headline: old panic format", failure_headline(fails[0]) == "src/idx.rs:7:9 index out of range")
    parser, totals, fails = parse_log(CARGO_PER_TARGET_ERRORS)
    check("a compile error repeated per target is listed once", [f.name for f in fails] == ["src/lib.rs:4:5"])
    parser, totals, fails = parse_log(CARGO_BINARIES_LOG)
    check("failing binaries named", failing_binaries(CARGO_BINARIES_LOG) == ["tests/api.rs"])
    body = format_body(parser, totals, fails, 10, 15, 300, CARGO_BINARIES_LOG)
    check("digest names the failing binary", "failed in: tests/api.rs" in body)
    long_detail = "running 1 test\ntest z ... FAILED\n\nfailures:\n\n---- z stdout ----\n" + "\n".join(f"line {i}" for i in range(30)) + \
        "\n\nfailures:\n    z\n\ntest result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"
    parser, totals, fails = parse_log(long_detail)
    body = format_body(parser, totals, fails, 10, 5, 300, long_detail)
    check("a cut failure detail says it was cut", any("more lines of this failure, see log" in l for l in body))
    many = "\n".join(f"FAILED tests/test_{i % 2}.py::t{i} - boom" for i in range(5)) + "\n=== 5 failed, 1 passed in 0.1s ===\n"
    parser, totals, fails = parse_log(many)
    body = format_body(parser, totals, fails, 10, 5, 300, many)
    check("pytest digest counts failing files", "failing files: tests/test_0.py (3), tests/test_1.py (2)" in body)

    parser, totals, fails = parse_log(NO_PARSE_LOG)
    check("no-parse log parses to nothing", parser == "" and not fails)
    body = format_body(parser, totals, fails, 10, 2, 300, NO_PARSE_LOG)
    check("no-parse falls back to tail", body[1:] == ["  Linking...", "  Build finished in 3.2s"])

    # A 68 KB single-line panic must come out cut, not blow up the digest.
    huge_line = "x" * 70000
    huge_log = f"""running 1 test
test z ... FAILED

failures:

---- z stdout ----
thread 'z' panicked at src/lib.rs:1:1:
{huge_line}

failures:
    z

test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
"""
    parser, totals, fails = parse_log(huge_log)
    check("huge panic line captured before cutting", any(len(l) > 300 for l in fails[0].detail))
    body = format_body(parser, totals, fails, 10, 15, 300, huge_log)
    check("digest cuts the huge line", all(len(l) <= 302 for l in body))  # 300 chars + "  " prefix
    check("digest still marks the cut", any(l.endswith("…") for l in body))

    check("cut respects line_chars", len(cut("a" * 500, 50)) == 50 and cut("a" * 500, 50).endswith("…"))
    check("cut leaves short lines alone", cut("short", 50) == "short")

    # A suite aggregator: one failure per FAIL line, details from the full log.
    parser, totals, fails = parse_log(SUITES_OUT)
    check("suites parser alone matches the aggregator output", parser == "suites")
    check("suites totals come from the summary line", totals == Totals(passed=1, failed=2, ignored=1))
    check("suites failures are the FAIL lines", [f.name for f in fails] == ["(linux) run: nextest default (exit 100)", "(linux) doc: harness (exit 101)"])
    check("a stray PASS line without the summary is not a suite run", not parse_suites("x PASS\n")[2])
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, ".discovery"))
        with open(os.path.join(root, ".discovery", "run-all-tests.log"), "w", encoding="utf-8") as fh:
            fh.write(SUITES_FULL_LOG)
        body = format_body(parser, totals, fails, 10, 15, 300, SUITES_OUT, root)
        check("the body names both failing suites",
              "FAIL (linux) doc: harness (exit 101)" in body)
        check("a failing suite's section is parsed with the other parsers", "  FAIL my-crate tests::foo" in body)
        check("an unparsed section falls back to its last lines", "  the doc build broke here" in body)
        check("the closing duration line is not part of the section", not any("417s -----" in l for l in body))
        check("every SKIP is listed with its reason", "SKIP deploy/host/host_smoke.sh: needs deploy/secrets/init.json" in body)
        check("no durations file, no slowest list", not any(l.startswith("slowest") for l in body))
        with open(os.path.join(root, ".discovery", "run-all-tests.durations.tsv"), "w", encoding="utf-8") as fh:
            fh.write("2\tPASS\tscripts/check_a.sh\n417\tFAIL\t(linux) run: nextest default\n9\tFAIL\t(linux) doc: harness\n")
        parser, totals, fails = parse_log(SUITES_OUT)
        body = format_body(parser, totals, fails, 10, 15, 300, SUITES_OUT, root)
        check("the slowest list sums the durations", "slowest of 3 steps (428s summed):" in body)
        check("the slowest step comes first", body[body.index("slowest of 3 steps (428s summed):") + 1] == "  417s FAIL (linux) run: nextest default")
    parser, totals, fails = parse_log(SUITES_OUT)
    body = format_body(parser, totals, fails, 10, 15, 300, SUITES_OUT, "/nonexistent-root")
    check("an unresolvable log leaves the failures without detail", body[1] == "FAIL (linux) run: nextest default (exit 100)" and body[2].startswith("FAIL (linux) doc"))

    # --vm builds the right argv, without ever invoking limactl.
    argv, display = build_command("nightwatch", "/work/x", "deploy/host/test-env.sh", "/opt/bin", ["cargo", "test"])
    check("vm argv shape", argv[:6] == ["limactl", "shell", "nightwatch", "--", "bash", "-lc"])
    inner = argv[6]
    check("vm cds into workdir", "cd /work/x &&" in inner)
    check("vm sources env script", ". deploy/host/test-env.sh &&" in inner)
    check("vm prepends PATH", "export PATH=/opt/bin:$PATH;" in inner)
    check("vm keeps the real command", inner.endswith("cargo test"))
    argv2, _ = build_command(None, None, None, None, ["echo", "hi there"])
    check("no-vm argv is the command itself, quoted for display only", argv2 == ["echo", "hi there"])

    # A real, tiny run end to end, with --log in a temp dir.
    with tempfile.TemporaryDirectory() as tmp:
        log_path = os.path.join(tmp, "x.log")
        rc = main(["--log", log_path, "--", "python3", "-c", "print('x')"])
        check("real run exits 0", rc == 0)
        check("real run writes the log", os.path.exists(log_path) and open(log_path).read().strip() == "x")

        rc = main(["--log", log_path, "--", "python3", "-c", "import sys; sys.exit(7)"])
        check("real run propagates the exit code", rc == 7)

        import contextlib as _cl, io as _io
        bad = ("import sys\nprint('\\x1b[31msrc/a.ts(3,1): error TS2322: bad\\x1b[0m')\nprint()\n"
               "for _ in range(3): print('noise line')\nsys.exit(2)")
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            rc = main(["--log", log_path, "--", "python3", "-c", bad])
        lines = buf.getvalue().splitlines()
        check("an unparsed failure shows the first error lines, colour stripped", rc == 2 and "  src/a.ts(3,1): error TS2322: bad" in lines
              and "first error lines" in buf.getvalue())
        check("a failure's digest ends with the log path", lines[-1] == f"log: {log_path}")
        check("clean_log_lines drops blanks and collapses repeats", clean_log_lines("a\n\n\x1b[1mb\x1b[0m\nb\nb\n") == ["a", "b (x3)"])
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            main(["--log", log_path, "--", "python3", "-c", "print('x')"])
        check("a pass prints no closing log line", buf.getvalue().count("log: ") == 1)

        rc = main(["--vm", "nightwatch", "--", "true"])
        check("--vm without --workdir is unusable input", rc == 2)

        rc = main(["--log", log_path])
        check("no command after -- is unusable input", rc == 2)

        # --- the $HOME bug: the printed VM command must paste into a fresh shell ---
        argv, display = build_command("nightwatch", "/work/x y", "deploy/host/test-env.sh", "$HOME/.cargo/bin", ["cargo", "test", "-p", "a b"])
        inner = argv[6]
        check("inner script keeps a literal $HOME", 'export PATH="$HOME/.cargo/bin":$PATH;' in inner)
        check("display is exactly the shlex-joined argv (paste-safe)", display == shlex.join(argv) and shlex.split(display) == argv)
        check("display single-quotes the whole inner script", "'export PATH=\"$HOME/.cargo/bin\":$PATH;" in display)
        _, d2 = build_command("vm", "/w", None, "~/.cargo/bin", ["true"])
        check("a leading ~/ becomes a live $HOME", '"$HOME/.cargo/bin"' in d2)
        probe = build_command("vm", "/", None, "$HOME/.cargo/bin", ["printenv", "PATH"])[0][6]
        env = dict(os.environ, HOME="/zz-vm-home")
        got = subprocess.run(["bash", "-c", probe], capture_output=True, text=True, env=env, check=False).stdout
        check("bash expands $HOME inside the VM script, not before", got.startswith("/zz-vm-home/.cargo/bin:"))
        rc = main(["--print-cmd", "--vm", "nightwatch", "--workdir", "/w", "--path-prepend", "$HOME/.cargo/bin", "--", "cargo", "test"])
        check("--print-cmd prints and runs nothing", rc == 0)

        # --- #343: $HOME in a command word is live in the VM (no VM needed) ---
        inner = build_command("vm", "/w", None, None, ["env", "CARGO_TARGET_DIR=$HOME/.cache/t", "~/bin/x", "a b", "$(id)"])[0][6]
        check("a command word keeps $HOME live", 'CARGO_TARGET_DIR="$HOME"/.cache/t' in inner)
        check("a command word's leading ~/ is a live $HOME", '"$HOME"/bin/x' in inner)
        check("other command words stay quoted", "'a b'" in inner and "'$(id)'" in inner)
        probe = build_command("vm", "/", None, None, ["env", "X=$HOME/t", "printenv", "X"])[0][6]
        got = subprocess.run(["bash", "-c", probe], capture_output=True, text=True, env=dict(os.environ, HOME="/zz-vm-home"), check=False).stdout.strip()
        check("bash expands $HOME of a command word to the VM home", got == "/zz-vm-home/t")

        # --- #377: --env-script / --path-prepend apply to a local run too ---
        env_file = os.path.join(tmp, "env.sh")
        bin_dir = os.path.join(tmp, "bin")
        os.makedirs(bin_dir)
        with open(env_file, "w") as handle:
            handle.write("export ZZ_RT_VAR=from-env-script\n")
        tool = os.path.join(bin_dir, "zz-rt-tool")
        with open(tool, "w") as handle:
            handle.write("#!/bin/sh\necho tool-ran\n")
        os.chmod(tool, 0o755)
        main(["--log", log_path, "--env-script", env_file, "--path-prepend", bin_dir, "--", "sh", "-c", "echo $ZZ_RT_VAR; zz-rt-tool"])
        logged = open(log_path).read()
        check("a local run sources --env-script", "from-env-script" in logged)
        check("a local run applies --path-prepend", "tool-ran" in logged)
        rc = main(["--log", log_path, "--env-script", os.path.join(tmp, "missing.sh"), "--", "true"])
        check("a local run with an unreadable --env-script fails, not silently unmodified", rc != 0)

        # --- #521: Microsoft.Testing.Platform and VSTest per-test lines prove red and green ---
        mtp = ("\x1b[31mfailed\x1b[m Ns.LoaderTests.Reads (12ms)\n  Assert.Equal() Failure\n"
               "passed Ns.LoaderTests.Other (3ms)\n  Failed Old.Tests.Gone [12 ms]\n  Passed Old.Tests.Kept [1 ms]\n"
               "\nTest run summary: Failed!\n  total: 4\n  failed: 2\n")
        check("MTP failed line (colour stripped) proves red", proof(mtp, ["Ns.LoaderTests.Reads"], "red")[0])
        check("MTP passed line proves green, not red", proof(mtp, ["Ns.LoaderTests.Other"], "green")[0]
              and not proof(mtp, ["Ns.LoaderTests.Other"], "red")[0])
        check("VSTest Failed/Passed lines prove red and green", proof(mtp, ["Old.Tests.Gone"], "red")[0]
              and proof(mtp, ["Old.Tests.Kept"], "green")[0])
        check("MTP: a name with no per-test line is refused, not proven", proof(mtp, ["Ns.Absent"], "red")[1].startswith("PROOF REFUSED"))
        # --- #377: xunit v3 console lines carry a trailing [FAIL]/[PASS] marker ---
        xunit = "  Starting\n    Ns.Class.Test [FAIL]\n    Ns.Class.Other [PASS]\n"
        check("xunit v3 [FAIL] line proves red by --proof-name", proof(xunit, ["Ns.Class.Test"], "red")[0])
        check("xunit v3 [FAIL] line is not green", not proof(xunit, ["Ns.Class.Test"], "green")[0])
        check("xunit v3 [PASS] line proves green", proof(xunit, ["Ns.Class.Other"], "green")[0])

        # --- --test appends the filter after `--`, cargo only ---
        check("--test adds `--` and the name", add_test_filters(["cargo", "test", "-p", "x"], ["foo"]) == ["cargo", "test", "-p", "x", "--", "foo"])
        check("--test reuses an existing `--`", add_test_filters(["cargo", "test", "--", "--nocapture"], ["a", "b"]) == ["cargo", "test", "--", "--nocapture", "a", "b"])
        try:
            add_test_filters(["pytest"], ["x"])
            check("--test refuses a non-cargo command", False)
        except ValueError:
            pass
        rc = main(["--test", "x", "--", "python3", "-c", "pass"])
        check("--test on a non-cargo command is unusable input", rc == 2)
        libtest = "test a::b::foo_works ... ok\ntest a::c::bar ... FAILED\n"
        check("names_not_run finds the missing name", names_not_run(libtest, ["foo_works", "ghost"]) == ["ghost"])
        check("names_not_run is silent without libtest lines", names_not_run("error: could not compile\n", ["x"]) == [])

        # --- --digest reads a log, runs nothing ---
        dlog = os.path.join(tmp, "old.log")
        with open(dlog, "w", encoding="utf-8") as fh:
            fh.write(PYTEST_LOG)
        rc = main(["--digest", dlog])
        check("--digest exits 1 on a log with failures", rc == 1)
        with open(dlog, "w", encoding="utf-8") as fh:
            fh.write("test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured\n")
        check("--digest exits 0 on a green log", main(["--digest", dlog]) == 0)
        check("--digest of a missing file is unusable input", main(["--digest", os.path.join(tmp, "nope.log")]) == 2)

        # --- --repeat finds the flaky test: fails on runs 1 and 3 of 3 ---
        counter = os.path.join(tmp, "count")
        flaky_py = (
            "import os, sys; p = sys.argv[1]; "
            "n = int(open(p).read()) if os.path.exists(p) else 0; open(p, 'w').write(str(n + 1)); "
            "print('FAILED tests/x.py::t_flaky - boom' if n % 2 == 0 else 'ok'); sys.exit(1 if n % 2 == 0 else 0)"
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["--log", os.path.join(tmp, "rep.log"), "--repeat", "3", "--", "python3", "-c", flaky_py, counter])
        out = buf.getvalue()
        check("--repeat prints a line per run", "RUN 1/3 fail" in out and "RUN 2/3 pass" in out and "RUN 3/3 fail" in out)
        check("--repeat names the flaky test with its rate", "FLAKY tests/x.py::t_flaky (failed 2/3)" in out)
        check("--repeat exits nonzero when any run failed", rc == 1)
        check("--repeat keeps one log per run", os.path.exists(os.path.join(tmp, "rep.log.run3")))

        # --- --detach / --wait: the run outlives the call, the digest is waited for ---
        dl = os.path.join(tmp, "det.log")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["--log", dl, "--detach", "--", "python3", "-c", "import time; time.sleep(0.4); print('ok')"])
        out = buf.getvalue()
        check("--detach returns 0 at once and prints pid, log, pid file, wait", rc == 0 and "detached: pid" in out and f"pid file: {dl}.pid" in out and "--wait" in out)
        check("--detach wrote the pid file", os.path.exists(dl + ".pid"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["--wait", dl, "--timeout", "30"])
        check("--wait prints the digest of the finished run", rc == 0 and "exit 0" in buf.getvalue() and dl in buf.getvalue())
        check("the detached run left LOG.exit and LOG.digest", read_int(dl + ".exit", -1) == 0 and os.path.exists(dl + ".digest"))
        dl2 = os.path.join(tmp, "det2.log")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--log", dl2, "--detach", "--", "python3", "-c", "import sys; sys.exit(7)"])
            rc = main(["--wait", dl2, "--timeout", "30"])
        check("--wait returns the run's own exit code", rc == 7)
        check("--wait on a log with no detached run is unusable input", main(["--wait", os.path.join(tmp, "never.log")]) == 2)
        slow = os.path.join(tmp, "slow.log")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--log", slow, "--detach", "--", "python3", "-c", "import time; time.sleep(5)"])
            rc = main(["--wait", slow, "--timeout", "0.3"])
        check("--wait times out with 124", rc == 124)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["--wait", slow, "--wait-cap", "0.3"])
        check("--wait at its cap with the run still going says so and exits 6", rc == 6 and "call --wait again" in buf.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main(["--wait", slow, "--wait-cap", "30", "--timeout", "0.3"])
        check("--timeout counts the time across --wait calls (124 once the first call's clock ran out)", rc == 124)
        with contextlib.suppress(OSError, ValueError):
            os.kill(read_int(slow + ".pid", 0), signal.SIGTERM)

        # --- --vm teardown: a killed wrapper takes the VM-side runner with it (fake limactl) ---
        fakebin = os.path.join(tmp, "fakebin")
        os.makedirs(fakebin)
        fake = os.path.join(fakebin, "limactl")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write('#!/bin/bash\nshift 3\nexec "$@"\n')  # limactl shell VM -- CMD...: run CMD locally
        os.chmod(fake, 0o755)
        import glob
        for sig, label in ((signal.SIGTERM, "SIGTERM"), (signal.SIGINT, "SIGINT")):
            env = dict(os.environ, PATH=fakebin + os.pathsep + os.environ.get("PATH", ""))
            wrapper = subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "--vm", "fake", "--workdir", tmp,
                 "--log", os.path.join(tmp, f"vm-{label}.log"), "--", "sleep", "60"],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            runner = 0
            for _ in range(100):
                for pf in glob.glob(f"/tmp/run_tests-{wrapper.pid}-*.pid"):
                    runner = read_int(pf, 0)
                if runner:
                    break
                time.sleep(0.1)
            alive = lambda pid: pid > 0 and subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode == 0
            check(f"vm teardown ({label}): the runner is up and recorded", alive(runner))
            wrapper.send_signal(sig)
            with contextlib.suppress(subprocess.TimeoutExpired):
                wrapper.wait(timeout=20)
            for _ in range(50):
                if not alive(runner):
                    break
                time.sleep(0.1)
            check(f"vm teardown ({label}): the VM-side runner is gone after the wrapper is killed", not alive(runner))
            check(f"vm teardown ({label}): the pid file is removed", not glob.glob(f"/tmp/run_tests-{wrapper.pid}-*.pid"))
            if wrapper.poll() is None:
                wrapper.kill()
            if alive(runner):
                os.kill(runner, signal.SIGKILL)
        argv_p, _ = build_command("v", "/w", None, None, ["true"], "/tmp/p.pid")
        check("vm argv records the runner pid first", argv_p[6].startswith("echo $$ > /tmp/p.pid; cd /w &&"))

    for item in failures_list:
        print("SELFTEST FAIL  " + item)
    red_log = "running 2 tests\ntest cloud::tests::catalog_empty_is_refused ... FAILED\ntest cloud::tests::other ... ok\n"
    check("proof: red holds on a FAILED line", proof(red_log, ["catalog_empty_is_refused"], "red")[0])
    # Skip banners: tests that returned early for want of the environment are skipped, never passed or green.
    sk_log = ("running 3 tests\ntest a ... ok\ntest b ... ok\ntest c ... ok\n"
              "SKIP: needs DB\nSKIP: needs DB\ntest result: ok. 3 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n")
    sk_banner = [r"^SKIP: needs DB"]
    sk_p, sk_t, _ = parse_log(sk_log)
    sk_t2 = apply_banners(sk_t, sk_log, sk_banner)
    check("skip banner: matching lines move from passed to skipped", (sk_t2.passed, sk_t2.skipped) == (1, 2))
    check("skip banner: none given leaves the totals alone", apply_banners(sk_t, sk_log, []) == sk_t)
    check("skip banner: never more skipped than passed", apply_banners(Totals(passed=1), sk_log, sk_banner).skipped == 1)
    sk_body = "\n".join(format_body(sk_p, sk_t2, [], 10, 15, 300, sk_log))
    check("skip banner: the result line has skipped N apart from passed N",
          "passed 1" in sk_body and "skipped 2 (NOT VERIFIED, not passed)" in sk_body)
    check("skip banner: the SUITE line counts them as skipped", "1 passed, 0 failed, 2 skipped" in suite_line("a", "b", sk_t2, 0, "l"))
    check("skip banner: --expect green is refused on a banner match",
          proof(sk_log, ["a"], "green", sk_banner)[1].startswith("PROOF REFUSED: 2 test(s) returned through the skip banner"))
    check("skip banner: --expect green holds without a banner match", proof(sk_log, ["a"], "green", [r"^NEVER"])[0])
    check("proof: green fails on a FAILED line", proof(red_log, ["catalog_empty_is_refused"], "green")[1].startswith("PROOF FAILED"))
    check("proof: a test that never ran is refused, never red",
          proof(CARGO_COMPILE_ERROR, ["catalog_empty_is_refused"], "red")[1].startswith("PROOF REFUSED"))
    py_log = "tests/test_a.py::test_empty PASSED\nFAILED tests/test_a.py::test_bad - AssertionError\n"
    check("proof: pytest lines both ways",
          proof(py_log, ["test_empty"], "green")[0] and proof(py_log, ["test_bad"], "red")[0])
    sh_log = ("ok: G1 — quiet source\nFAIL: G10 — the source must print nothing on either stream: x\n"
              "PASS: stale binary is rebuilt\ncase_down FAIL: compose down was not called\ntest result: FAILED. 1 passed\n")
    check("proof: shell suites' FAIL:/ok:/PASS: lines both ways",
          proof(sh_log, ["G10"], "red")[0] and proof(sh_log, ["G1"], "green")[0]
          and proof(sh_log, ["stale binary is rebuilt"], "green")[0] and proof(sh_log, ["case_down"], "red")[0])
    check("proof: a shell label must stand alone (G1 is not G10)", outcomes(sh_log, ["G1"])["G1"] == "ok")
    sp_log = "PASS: first case\nFAIL: second case — why it failed\n"
    check("proof: --expect accepts a bash `FAIL: <label>` line as red (label with spaces, whole after prefix)",
          proof(sp_log, ["second case"], "red")[0])
    check("proof: a label only under `PASS: ` is refused as red", not proof(sp_log, ["first case"], "red")[0])
    check("proof: a label that is only a prefix of a FAIL: label is not matched",
          proof(sp_log, ["second"], "red")[1].startswith("PROOF REFUSED") or outcomes(sp_log, ["second"])["second"] == "failed")
    msb_green = "Build succeeded.\n    0 Warning(s)\n    0 Error(s)\n\nTime Elapsed 00:00:01.23\n"
    parser, totals, fails = parse_log(msb_green)
    check("dotnet build: `0 Error(s)`/`0 Warning(s)` is not a failure", totals.failed == 0 and not fails)
    parser, totals, fails = parse_log("Build FAILED.\n    0 Warning(s)\n    2 Error(s)\n")
    check("dotnet build: a non-zero `Error(s)` count is still a failure", totals.failed == 2)
    check("proof: a name no shell line carries still did not run", proof(sh_log, ["G2"], "red")[1].startswith("PROOF REFUSED"))
    # --build-log: the SUITE: local line, through dossier_edit's lock.
    with tempfile.TemporaryDirectory() as td:
        dos = os.path.join(td, "W-1.md")
        open(dos, "w", encoding="utf-8").write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        subprocess.run(["git", "init", "-q", td], check=True)
        subprocess.run(["git", "-C", td, "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_l = main(["--cwd", td, "--log", os.path.join(td, "t.log"), "--build-log", dos, "--suite-base", "a" * 40, "--", "bash", "-c", "echo 'test result: ok. 3 passed; 0 failed; 1 ignored; 0 measured'"])
        got = open(dos, encoding="utf-8").read()
        head = git_head(td)
        check("--build-log writes SUITE: local with sha, base, counts and log path",
              rc_l == 0 and f"- SUITE: local on {head}, base {'a' * 12} — 3 passed, 0 failed, 1 skipped, passed; {os.path.join(td, 't.log')}\n" in got)
        check("the digest says the build-log line landed", "build log: 1 line(s) written" in buf.getvalue())
        import evidence
        with evidence.no_host_key():   # a key that only this block sees
            made, _signer = evidence.keygen()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                main(["--cwd", td, "--log", os.path.join(td, "t2.log"), "--build-log", dos, "--suite-base", "a" * 40, "--", "bash", "-c", "echo 'test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured'"])
            got = open(dos, encoding="utf-8").read()
            said = [l[2:] for l in got.splitlines() if l.startswith("- SUITE: local") and "4 passed" in l]
            check("with an evidence key a green SUITE line lands with its signed EVIDENCE line",
                  made and "build log: 2 line(s) written" in buf.getvalue() and len(said) == 1 and evidence.find(got, said[0])[0])
        check("the SUITE: local line has the shape the phase doc names",
              re.search(r"^- SUITE: local on \S+, base \S+ — .+; \S+$", got, re.M) is not None)
    # The stack-env preflight: a stack run whose stack settings are behind, which no up.sh can fix yet, runs with
    # the stack tests skipped and says so; a run that is not a stack run is left exactly as asked.
    with tempfile.TemporaryDirectory() as td:
        saved_env = {k: os.environ.get(k) for k in ("ASD_STACK_REPAIR_CONFIG", "ASD_STACK_REPAIR_DIR", "ASD_STACK_ENV_CHECK")}
        main_c, tree_c = os.path.join(td, "repo"), os.path.join(td, "repo-W-1")
        subprocess.run(["git", "init", "-q", main_c], check=True)
        subprocess.run(["git", "-C", main_c, "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run(["git", "-C", main_c, "worktree", "add", "-q", "--detach", tree_c], check=True)
        for d, names in ((main_c, ["A"]), (tree_c, ["A", "B"])):
            open(os.path.join(d, "cat.json"), "w").write(json.dumps({"bootstrap": [{"variable": n} for n in names]}))
        open(os.path.join(main_c, ".runtime.env"), "w").write("A=never-printed\n")
        cfgp = os.path.join(td, "cfg.json")
        open(cfgp, "w").write(json.dumps({"vm": "fake", "env_script": "deploy/host/test-env.sh", "stack_up": ["false"],
                                          "env_catalog": {"file": "cat.json", "key": "bootstrap"},
                                          "skip_env": {"X_DB_TESTS": "skip"}, "suite_markers": ["--stack"]}))
        os.environ.update(ASD_STACK_REPAIR_CONFIG=cfgp, ASD_STACK_REPAIR_DIR=os.path.join(td, "st"))
        os.environ.pop("ASD_STACK_ENV_CHECK", None)
        ns = argparse.Namespace(vm="fake", workdir=tree_c, cwd=None, env_script="deploy/host/test-env.sh")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            es, cmd = stack_env_preflight(ns, ["cargo", "nextest", "run"])
            ns_plain = argparse.Namespace(vm="fake", workdir=tree_c, cwd=None, env_script=None)
            plain = stack_env_preflight(ns_plain, ["cargo", "test", "-p", "x"])
            suite = stack_env_preflight(ns_plain, ["scripts/run_all_tests.sh", "--stack"])
        said = buf.getvalue()
        check("stack env behind, no up.sh can fix it: the env script is dropped and the skips are set",
              es is None and cmd == ["env", "X_DB_TESTS=skip", "cargo", "nextest", "run"])
        check("the digest heads with STACK-ENV: skipped, naming the setting, never a value",
              "STACK-ENV: skipped" in said and "B missing" in said and "never-printed" not in said)
        check("a run that does not source the env script is left as asked", plain == (None, ["cargo", "test", "-p", "x"]))
        check("the full suite is never run with tests skipped", suite == (None, ["scripts/run_all_tests.sh", "--stack"]))
        # the fixture: settings in step (tree catalog satisfied), the fixture stale; fake VM commands only
        for d in (main_c, tree_c):
            open(os.path.join(d, "cat.json"), "w").write(json.dumps({"bootstrap": [{"variable": "A"}]}))
        fcfg = json.loads(open(cfgp).read())
        fcfg.update({"fixture_stamp": ["bash", "-c", "[ \"$0\" = \"" + tree_c + "\" ] && echo Sources:new || echo Sources:dev", "{stamp_dir}"],
                     "fixture_probe": ["echo", "Sources:old"], "fixture_rebuild": ["false"], "lease_probe": ["true"]})
        open(cfgp, "w").write(json.dumps(fcfg))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            fes, fcmd = stack_env_preflight(ns, ["cargo", "nextest", "run"])
            fsuite = stack_env_preflight(ns_plain, ["scripts/run_all_tests.sh", "--stack"])
        fsaid = buf.getvalue()
        check("stale fixture the persistent checkout cannot fix: DB tests skipped, digest headed STACK-ENV: skipped — fake-llm fixture",
              fes is None and fcmd == ["env", "X_DB_TESTS=skip", "cargo", "nextest", "run"]
              and "STACK-ENV: skipped \u2014 fake-llm fixture" in fsaid)
        check("a suite run on a stale fixture is never skipped", fsuite == (None, ["scripts/run_all_tests.sh", "--stack"])
              and "full suite runs as asked, but the fake-llm fixture is stale" in fsaid)
        os.environ["ASD_STACK_ENV_CHECK"] = "0"
        check("ASD_STACK_ENV_CHECK=0 turns the preflight off",
              stack_env_preflight(ns, ["cargo", "nextest", "run"]) == ("deploy/host/test-env.sh", ["cargo", "nextest", "run"]))
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    selftest_vitest(check)
    print(f"selftest: {len(failures_list)} failure(s)" + "".join(f"\n  FAILED: {n}" for n in failures_list))
    return 1 if failures_list else 0


if __name__ == "__main__":
    sys.exit(main())
