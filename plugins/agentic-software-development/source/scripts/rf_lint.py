#!/usr/bin/env python3
"""Report linter findings that sit on the lines a build added or changed.

The reviewer is blind to the diff, and a linter already knows a great deal a lens would spend
its one pass rediscovering: the clone in a loop, the function with 14 branches, the possible
`None`. A linter run over a whole repo is noise (the build did not write most of it); a linter
run over the changed lines is a short list. This script runs the linters that are present,
bounded, keeps only the findings whose location is a line added or changed between `--base` and
`--head`, and reports each as a CURRENT-STATE location (`path:line`), never as diff text. A
finding is a reason to look, never a verdict: the lens judges it.

# Usage

    rf_lint.py --root DIR --base SHA [--head HEAD] [--max N=30] [--group G] [--clippy] [--dotnet]
               [--no-ruff] [--timeout 60] [--clippy-timeout 600] [--dotnet-timeout 600]
               [--from FILE ...] [--field] [--out FILE.json] [--log DOSSIER]
    rf_lint.py --selftest

Prints one line per finding, grouped (correctness, perf, complexity, style), at most `--max` of
them (the rest are counted on a `... <n> more` line, never dropped silently), then the summary:

    path:line  <tool>/<rule>  [<group>]  <message cut at 110>
    LINT-SIGNALS: <n> findings on changed lines (ruff 2, clippy 3) | none; ran: ruff; skipped: clippy (not requested), dotnet (not requested)

`--field` prints the same as one `LINT: |` payload block; `--group G` restricts the listing to
one group (the summary still counts all); `--out FILE.json` writes the findings and the summary.

# Tools

Each is skipped, never an error, when its executable is missing, when it times out, when it was
not requested, or when no changed file fits it; every skip is named in the summary.

- `ruff` (on when changed `.py` files exist; `--no-ruff` turns it off):
  `ruff check --output-format json --select E,F,B,SIM,PERF,C90,PL,RET,ARG,TRY,S --exit-zero <files>`.
- `clippy` (only with `--clippy`, because it compiles): `cargo clippy --message-format=json -q
  -p <package> ... -- -W clippy::pedantic -W clippy::nursery -W clippy::perf`, one `-p` per
  package that owns a changed `.rs` file (the nearest `Cargo.toml` upward with a `[package]` name).
- `dotnet` (only with `--dotnet`): `dotnet format analyzers <sln or csproj> --verify-no-changes
  --severity info --include <changed .cs files> --report <tmp dir>`, the JSON report parsed.
- `--from FILE ...`: findings read from existing files instead of (or besides) running tools, so
  a gate or CI run is reused. Auto-detected: ruff JSON, dotnet format JSON report, cargo JSON
  lines (`"reason":"compiler-message"`) and SARIF 2.1.0.

Test files are not scanned (a test's `assert` is not a finding).

# Groups, for routing to a lens

- `perf`: ruff `PERF*`, clippy's perf group, and rule names containing clone, alloc, collect,
  inefficient.
- `complexity`: ruff `C90*` and `PLR09*`, clippy `cognitive_complexity` and `too_many_*`,
  dotnet CA1502/CA1505/CA1506.
- `correctness`: ruff `F*`, `B*`, `S*`, clippy's correctness and suspicious groups.
- `style`: everything else.

Exit codes: 0 the report printed (findings or none, tools or none); 2 unusable input (not a git
repository, an unknown base, a `--from` file in no known format).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter

import review_signals as rs

RUFF_SELECT = "E,F,B,SIM,PERF,C90,PL,RET,ARG,TRY,S"
CLIPPY_ARGS = ["-W", "clippy::pedantic", "-W", "clippy::nursery", "-W", "clippy::perf"]
GROUP_ORDER = ["correctness", "perf", "complexity", "style"]
TEST_PATH = re.compile(rs.TEST_PATH.pattern + r"|(^|/)[^/]*Tests?/")
PERF_NAME = re.compile(r"clone|alloc|collect|inefficient", re.I)

Finding = dict  # path, line, tool, rule, group, message


def classify(tool: str, rule: str, hint: str = "") -> str:
    """The routing group of a rule."""
    r = rule.lower()
    if tool == "ruff":
        u = rule.upper()
        if u.startswith("PERF"):
            return "perf"
        if u.startswith("C90") or u.startswith("PLR09"):
            return "complexity"
        if re.match(r"^(F|B|S)\d", u):
            return "correctness"
        return "style"
    if tool == "dotnet" or re.match(r"^(ca|ide)\d+$", r):
        if r in ("ca1502", "ca1505", "ca1506"):
            return "complexity"
        if re.match(r"ca18\d\d$", r):
            return "perf"
        if re.match(r"ca(2\d|5\d)\d\d$", r):
            return "correctness"
        return "style"
    if re.search(r"clippy::(correctness|suspicious)", hint):
        return "correctness"
    if re.search(r"clippy::perf", hint) or PERF_NAME.search(r):
        return "perf"
    if r == "cognitive_complexity" or r.startswith("too_many_"):
        return "complexity"
    return "style"


def short(msg: str) -> str:
    msg = " ".join(msg.split("\n")[0].split())
    return msg if len(msg) <= 110 else msg[:109] + "…"


# ---------------------------------------------------------------- parsers

def rel(root: str, path: str, cwd: str | None = None) -> str:
    """Repo-relative form of a path a tool printed."""
    if path.startswith("file://"):
        path = path[7:]
    if not os.path.isabs(path):
        path = os.path.join(cwd or root, path)
    r = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
    return r.replace(os.sep, "/")


def parse_ruff(data: list, root: str) -> list[Finding]:
    out = []
    for d in data:
        try:
            out.append({"path": rel(root, d["filename"]), "line": int(d["location"]["row"]), "tool": "ruff",
                        "rule": d.get("code") or "?", "message": short(d.get("message", ""))})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def parse_cargo(text: str, root: str, cwd: str | None = None) -> list[Finding]:
    out = []
    for line in text.splitlines():
        if '"compiler-message"' not in line:
            continue
        try:
            msg = json.loads(line)["message"]
            code = (msg.get("code") or {}).get("code")
            span = next(s for s in msg.get("spans", []) if s.get("is_primary"))
        except (ValueError, KeyError, StopIteration, TypeError):
            continue
        if not code:
            continue
        tool = "clippy" if code.startswith("clippy::") else "rustc"
        hint = " ".join(c.get("message", "") for c in msg.get("children", []))
        rule = code.split("::", 1)[1] if tool == "clippy" else code
        out.append({"path": rel(root, span["file_name"], cwd), "line": int(span["line_start"]), "tool": tool,
                    "rule": rule, "message": short(msg.get("message", "")), "hint": hint})
    return out


def parse_sarif(data: dict, root: str) -> list[Finding]:
    out = []
    for run in data.get("runs", []):
        tool = ((run.get("tool") or {}).get("driver") or {}).get("name", "sarif").lower()
        for res in run.get("results", []):
            try:
                loc = res["locations"][0]["physicalLocation"]
                path = rel(root, loc["artifactLocation"]["uri"])
                line = int(loc["region"]["startLine"])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            out.append({"path": path, "line": line, "tool": tool, "rule": res.get("ruleId") or "?",
                        "message": short((res.get("message") or {}).get("text", ""))})
    return out


def parse_dotnet(data: list, root: str) -> list[Finding]:
    out = []
    for d in data:
        path = d.get("FilePath") or d.get("FileName") or ""
        for c in d.get("FileChanges", []):
            try:
                out.append({"path": rel(root, path), "line": int(c["LineNumber"]), "tool": "dotnet",
                            "rule": c.get("DiagnosticId") or "?", "message": short(c.get("FormatDescription", ""))})
            except (KeyError, TypeError, ValueError):
                continue
    return out


def parse_any(text: str, root: str, name: str = "") -> list[Finding]:
    """Findings from a ruff JSON, dotnet report, SARIF or cargo JSON-lines file; ValueError when none fits."""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict) and "runs" in data:
        return parse_sarif(data, root)
    if isinstance(data, list):
        if not data:
            return []
        if isinstance(data[0], dict) and "FileChanges" in data[0]:
            return parse_dotnet(data, root)
        if isinstance(data[0], dict) and "code" in data[0] and "location" in data[0]:
            return parse_ruff(data, root)
    if '"compiler-message"' in text or (data is None and text.strip() == ""):
        return parse_cargo(text, root)
    raise ValueError(f"{name or 'input'} is not ruff JSON, a dotnet format report, cargo JSON lines or SARIF")


# ---------------------------------------------------------------- tools

def run_tool(cmd: list[str], cwd: str, timeout: int) -> tuple[str | None, str]:
    """(stdout, '') or (None, reason)."""
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout}s"
    except OSError as err:
        return None, str(err)
    return proc.stdout, ""


def package_of(root: str, path: str) -> str | None:
    d = os.path.dirname(os.path.join(root, path))
    while True:
        cargo = os.path.join(d, "Cargo.toml")
        if os.path.isfile(cargo):
            try:
                with open(cargo, encoding="utf-8", errors="replace") as fh:
                    m = re.search(r"^\[package\][^\[]*?^name\s*=\s*\"([^\"]+)\"", fh.read(), re.M | re.S)
            except OSError:
                m = None
            if m:
                return m.group(1)
        if os.path.realpath(d) == os.path.realpath(root) or d == os.path.dirname(d):
            return None
        d = os.path.dirname(d)


def dotnet_target(root: str, path: str) -> str | None:
    d = os.path.dirname(os.path.join(root, path))
    while True:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            names = []
        for ext in (".sln", ".slnx", ".csproj"):
            hit = next((n for n in names if n.endswith(ext)), None)
            if hit:
                return os.path.join(d, hit)
        if os.path.realpath(d) == os.path.realpath(root) or d == os.path.dirname(d):
            return None
        d = os.path.dirname(d)


def collect(root: str, changed: list[str], args) -> tuple[list[Finding], list[str], list[str]]:
    """(raw findings, tools that ran, skips with reasons)."""
    found: list[Finding] = []
    ran: list[str] = []
    skipped: list[str] = []
    py = [p for p in changed if p.endswith(".py")]
    rsf = [p for p in changed if p.endswith(".rs")]
    cs = [p for p in changed if p.endswith(".cs")]

    if args.no_ruff:
        skipped.append("ruff (not requested)")
    elif not py:
        skipped.append("ruff (no changed .py files)")
    elif not shutil.which("ruff"):
        skipped.append("ruff (not installed)")
    else:
        out, why = run_tool(["ruff", "check", "--output-format", "json", "--select", RUFF_SELECT,
                             "--exit-zero", *py], root, args.timeout)
        if out is None:
            skipped.append(f"ruff ({why})")
        else:
            try:
                found += parse_ruff(json.loads(out or "[]"), root)
                ran.append("ruff")
            except ValueError:
                skipped.append("ruff (unreadable output)")

    if not args.clippy:
        skipped.append("clippy (not requested)")
    elif not rsf:
        skipped.append("clippy (no changed .rs files)")
    elif not shutil.which("cargo"):
        skipped.append("clippy (cargo not installed)")
    else:
        pkgs = sorted({p for p in (package_of(root, f) for f in rsf) if p})
        if not pkgs:
            skipped.append("clippy (no owning package)")
        else:
            cmd = ["cargo", "clippy", "--message-format=json", "-q"]
            for p in pkgs:
                cmd += ["-p", p]
            out, why = run_tool(cmd + ["--", *CLIPPY_ARGS], root, args.clippy_timeout)
            if out is None:
                skipped.append(f"clippy ({why})")
            else:
                got = parse_cargo(out, root, root)
                found += got
                ran.append("clippy")

    if not args.dotnet:
        skipped.append("dotnet (not requested)")
    elif not cs:
        skipped.append("dotnet (no changed .cs files)")
    elif not shutil.which("dotnet"):
        skipped.append("dotnet (not installed)")
    else:
        targets: dict[str, list[str]] = {}
        for f in cs:
            t = dotnet_target(root, f)
            if t:
                targets.setdefault(t, []).append(os.path.join(root, f))
        if not targets:
            skipped.append("dotnet (no sln or csproj above the changed files)")
        else:
            failed = ""
            for target, files in sorted(targets.items()):
                with tempfile.TemporaryDirectory() as tmp:
                    cmd = ["dotnet", "format", "analyzers", target, "--verify-no-changes", "--severity", "info",
                           "--include", *files, "--report", tmp]
                    _, why = run_tool(cmd, os.path.dirname(target), args.dotnet_timeout)
                    if why:
                        failed = why
                        continue
                    rp = os.path.join(tmp, "format-report.json")
                    if os.path.isfile(rp):
                        with open(rp, encoding="utf-8") as fh:
                            try:
                                found += parse_dotnet(json.load(fh), root)
                            except ValueError:
                                failed = "unreadable report"
            if failed and not any(f["tool"] == "dotnet" for f in found):
                skipped.append(f"dotnet ({failed})")
            else:
                ran.append("dotnet")
    return found, ran, skipped


def on_changed(findings: list[Finding], added: dict[str, set[int]], changed: list[str]) -> list[Finding]:
    """Findings on added/changed lines of changed non-test files; one per path/line/tool/rule."""
    seen, out = set(), []
    for f in findings:
        path = f["path"]
        if path not in added:
            path = next((c for c in changed if c.endswith("/" + path)), path)
        if path not in added or f["line"] not in added[path] or TEST_PATH.search(path):
            continue
        key = (path, f["line"], f["tool"], f["rule"])
        if key in seen:
            continue
        seen.add(key)
        g = classify(f["tool"], f["rule"], f.get("hint", ""))
        out.append({"path": path, "line": f["line"], "tool": f["tool"], "rule": f["rule"], "group": g,
                    "message": f["message"]})
    out.sort(key=lambda f: (GROUP_ORDER.index(f["group"]), f["path"], f["line"], f["rule"]))
    return out


def report(root: str, base: str, head: str, cap: int, args, group: str | None = None) -> tuple[list[str], str, list[Finding]]:
    paths, added = rs.added_lines(root, base, head)
    changed = [p for p in paths if p in added and not TEST_PATH.search(p)]
    raw, ran, skipped = collect(root, changed, args)
    for name in args.from_files or []:
        with open(name, encoding="utf-8", errors="replace") as fh:
            raw += parse_any(fh.read(), root, name)
        ran.append(f"from {os.path.basename(name)}")
    findings = on_changed(raw, added, changed)
    shown = [f for f in findings if group is None or f["group"] == group]
    lines = [f"{f['path']}:{f['line']}  {f['tool']}/{f['rule']}  [{f['group']}]  {f['message']}" for f in shown[:cap]]
    if len(shown) > cap:
        lines.append(f"... {len(shown) - cap} more (raise --max to list them)")
    if findings:
        per = Counter(f["tool"] for f in findings)
        head_s = f"{len(findings)} findings on changed lines (" + ", ".join(f"{t} {n}" for t, n in per.most_common()) + ")"
    else:
        head_s = "none"
    summary = f"LINT-SIGNALS: {head_s}; ran: {', '.join(ran) if ran else 'nothing'}"
    if skipped:
        summary += "; skipped: " + ", ".join(skipped)
    return lines, summary, findings


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Linter findings on changed lines (current state, a reason to look, never a verdict):"]
                        + ["  " + l for l in lines] if lines else [])
    return "LINT: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest

def selftest() -> int:
    failures = []

    def check(name, cond, detail=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    check("ruff PERF is perf", classify("ruff", "PERF401") == "perf")
    check("ruff C901 and PLR0912 are complexity", classify("ruff", "C901") == classify("ruff", "PLR0912") == "complexity")
    check("ruff F/B/S are correctness", {classify("ruff", r) for r in ("F401", "B006", "S101")} == {"correctness"})
    check("ruff E501 and PLW are style", classify("ruff", "E501") == classify("ruff", "PLW0603") == "style")
    check("clippy names route", classify("clippy", "redundant_clone") == "perf"
          and classify("clippy", "too_many_arguments") == "complexity"
          and classify("clippy", "cognitive_complexity") == "complexity"
          and classify("clippy", "needless_return") == "style"
          and classify("clippy", "approx_constant", "`#[deny(clippy::correctness)]` on by default") == "correctness")
    check("dotnet CA1502 complexity, CA1827 perf", classify("dotnet", "CA1502") == "complexity" and classify("dotnet", "CA1827") == "perf")

    class A:
        no_ruff = False
        clippy = False
        dotnet = False
        timeout = 60
        clippy_timeout = 600
        dotnet_timeout = 600
        from_files: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "src"))
        os.makedirs(os.path.join(repo, "tests"))
        run = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, check=True)
        commit = lambda m: run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", m)
        put = lambda rel_, txt: open(os.path.join(repo, rel_), "w", encoding="utf-8").write(txt)
        run("init", "-q")
        put("src/old.py", "a = 1\nb = 2\nc = 3\n")
        run("add", "-A")
        commit("base")
        put("src/old.py", "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n")
        put("src/lib.rs", "fn a() {}\nfn b() {}\nfn c() {}\n")
        put("src/App.cs", "class A {}\nclass B {}\n")
        put("tests/test_x.py", "assert True\n")
        run("add", "-A")
        commit("change")

        ruff = [
            {"code": "F401", "message": "`os` imported but unused", "filename": os.path.join(repo, "src/old.py"),
             "location": {"row": 4, "column": 1}},
            {"code": "PERF401", "message": "Use a list comprehension", "filename": os.path.join(repo, "src/old.py"),
             "location": {"row": 5, "column": 1}},
            {"code": "E501", "message": "Line too long, on an old line", "filename": os.path.join(repo, "src/old.py"),
             "location": {"row": 1, "column": 1}},
            {"code": "S101", "message": "assert in a test", "filename": os.path.join(repo, "tests/test_x.py"),
             "location": {"row": 1, "column": 1}},
        ]
        cargo = "\n".join(json.dumps(x) for x in [
            {"reason": "compiler-artifact", "package_id": "x"},
            {"reason": "compiler-message", "message": {"code": {"code": "clippy::redundant_clone"}, "level": "warning",
             "message": "redundant clone\nlong second line", "spans": [{"file_name": "src/lib.rs", "line_start": 2, "is_primary": True}],
             "children": []}},
            {"reason": "compiler-message", "message": {"code": {"code": "clippy::too_many_arguments"}, "level": "warning",
             "message": "this function has too many arguments (9/7)", "spans": [{"file_name": "src/lib.rs", "line_start": 3, "is_primary": True}],
             "children": []}},
            {"reason": "compiler-message", "message": {"code": {"code": "clippy::needless_return"}, "level": "warning",
             "message": "unneeded return", "spans": [{"file_name": "src/lib.rs", "line_start": 3, "is_primary": True}], "children": []}},
            {"reason": "compiler-message", "message": {"code": None, "level": "warning", "message": "3 warnings emitted", "spans": []}},
        ]) + "\n"
        sarif = {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "Roslyn"}}, "results": [
            {"ruleId": "CA1502", "message": {"text": "too complex"}, "locations": [{"physicalLocation": {
                "artifactLocation": {"uri": "src/App.cs"}, "region": {"startLine": 2}}}]}]}]}
        dn = [{"FilePath": os.path.join(repo, "src/App.cs"), "FileChanges": [
            {"LineNumber": 1, "CharNumber": 1, "DiagnosticId": "CA1827", "FormatDescription": "Do not use Count"}]}]
        fr = os.path.join(tmp, "ruff.json")
        fc = os.path.join(tmp, "cargo.jsonl")
        fs = os.path.join(tmp, "a.sarif")
        fd = os.path.join(tmp, "dn.json")
        for p, c in ((fr, json.dumps(ruff)), (fc, cargo), (fs, json.dumps(sarif)), (fd, json.dumps(dn))):
            open(p, "w").write(c)

        check("auto-detect ruff", len(parse_any(open(fr).read(), repo)) == 4)
        check("auto-detect cargo lines (a codeless message is dropped)", len(parse_any(open(fc).read(), repo)) == 3)
        check("auto-detect SARIF", parse_any(open(fs).read(), repo)[0]["rule"] == "CA1502")
        check("auto-detect dotnet report", parse_any(open(fd).read(), repo)[0]["tool"] == "dotnet")
        try:
            parse_any("hello", repo)
            check("an unknown format is refused", False)
        except ValueError:
            check("an unknown format is refused", True)

        a = A()
        a.no_ruff = True
        a.from_files = [fr, fc, fs, fd]
        lines, summary, found = report(repo, "HEAD~1", "HEAD", 30, a)
        check("only changed lines, tests dropped, 1 old line dropped", len(found) == 7, [f"{f['path']}:{f['line']}" for f in found])
        check("grouped: correctness first, then perf, complexity, style",
              [f["group"] for f in found] == sorted((f["group"] for f in found), key=GROUP_ORDER.index), lines)
        check("the line shape", "src/old.py:4  ruff/F401  [correctness]  `os` imported but unused" in lines, lines)
        check("a multi-line message is cut to its first line", "src/lib.rs:2  clippy/redundant_clone  [perf]  redundant clone" in lines, lines)
        check("the summary counts per tool and names ran and skipped",
              summary == "LINT-SIGNALS: 7 findings on changed lines (clippy 3, ruff 2, dotnet 1, roslyn 1); ran: from ruff.json, from cargo.jsonl, "
                         "from a.sarif, from dn.json; skipped: ruff (not requested), clippy (not requested), dotnet (not requested)", summary)
        glines, gsummary, _ = report(repo, "HEAD~1", "HEAD", 30, a, group="perf")
        check("--group restricts the listing only", len(glines) == 3 and gsummary == summary, glines)
        clines, _, _ = report(repo, "HEAD~1", "HEAD", 2, a)
        check("a cap never drops silently", clines[-1] == "... 5 more (raise --max to list them)", clines)
        block = field_block(lines, summary)
        check("the payload field is one block", block.startswith("LINT: |\n  LINT-SIGNALS: 7") and "  src/old.py:4" in block, block)

        # nothing present, nothing requested
        b = A()
        b.no_ruff = True
        _, summary, _ = report(repo, "HEAD~1", "HEAD", 30, b)
        check("no tools, no findings", summary == "LINT-SIGNALS: none; ran: nothing; skipped: ruff (not requested), clippy (not requested), dotnet (not requested)", summary)
        # a missing executable is a skip
        c = A()
        c.clippy = True
        saved_which = shutil.which
        shutil.which = lambda name, *a, **k: None  # type: ignore[assignment]
        try:
            _, summary, _ = report(repo, "HEAD~1", "HEAD", 30, c)
        finally:
            shutil.which = saved_which
        check("a missing executable is named, never an error", "ruff (not installed)" in summary and "clippy (cargo not installed)" in summary, summary)
        # a timeout is a skip
        put("Cargo.toml", "[package]\nname = \"demo\"\n")
        check("package_of walks up to the [package] name", package_of(repo, "src/lib.rs") == "demo")
        out, why = run_tool([sys.executable, "-c", "import time; time.sleep(5)"], repo, 1)
        check("a timeout is reported, not raised", out is None and "timed out" in why, why)

        dos = os.path.join(repo, "W-1.md")
        put("W-1.md", "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            main(["--root", repo, "--base", "HEAD~1", "--no-ruff", "--from", fr, "--log", dos])
        got = open(dos, encoding="utf-8").read()
        check("--log appends the summary line", "- LINT-SIGNALS: 2 findings" in got, got)
        check("--log says it wrote it", "build log: 1 line(s) written" in buf.getvalue())
        outj = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~1", "--no-ruff", "--from", fr, "--out", outj])
        data = json.load(open(outj))
        check("--out writes the findings", len(data["findings"]) == 2 and data["summary"].startswith("LINT-SIGNALS: 2"), data)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--group", choices=GROUP_ORDER, help="list one group only")
    ap.add_argument("--clippy", action="store_true", help="run cargo clippy (compiles)")
    ap.add_argument("--dotnet", action="store_true", help="run dotnet format analyzers")
    ap.add_argument("--no-ruff", action="store_true", help="do not run ruff")
    ap.add_argument("--timeout", type=int, default=60, help="ruff timeout in seconds")
    ap.add_argument("--clippy-timeout", type=int, default=600)
    ap.add_argument("--dotnet-timeout", type=int, default=600)
    ap.add_argument("--from", dest="from_files", nargs="+", metavar="FILE", help="read findings from existing files")
    ap.add_argument("--field", action="store_true", help="print the LINT payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write the findings and summary as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_lint: --root and --base are required", file=sys.stderr)
        return 2
    try:
        lines, summary, findings = report(os.path.abspath(args.root), args.base, args.head, args.max, args, args.group)
    except (ValueError, OSError) as err:
        print(f"rf_lint: {err}", file=sys.stderr)
        return 2
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"summary": summary, "findings": findings}, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
