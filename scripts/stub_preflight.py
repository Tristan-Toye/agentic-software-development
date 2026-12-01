#!/usr/bin/env python3
"""The cheap checks and repairs that run before an expensive test run.

A full stack run costs about an hour. Several of the failures it finds exist
the moment the branches are merged and need no test to show: two migrations
with one number, a generated file one merge left stale, a name one dossier
dropped that another dossier's test still spells, a test target that no longer
compiles. This runs those checks in seconds to minutes, in one call, and
repairs the ones a script can repair.

Steps, in order (each prints one `PREFLIGHT:` line):

    migrations   migration_numbers.py on every configured directory. With
                 --repair a collision is renumbered when the colliding files
                 touch different objects; otherwise it is REFUSED and reported.
    derived      every configured generated file: its `check` command; with
                 --repair and a failing check, its `fix` command, then the
                 check again. An entry with no `fix` is check-only.
    consumers    consumer_census.py --per-merge over BASE..HEAD: names one
                 merge dropped that the merged tree still spells. With
                 --dossier or --owned (a build) it is one diff, with owners,
                 plus the test files to run for a changed shared test helper.
                 Rows to read; the step reports `findings` and never repairs.
    build        every configured command (compile the test targets, apply
                 the migrations to a throwaway database). A repo whose full
                 run already builds first leaves this empty.

A repo's steps come from the first of: the file `$ASD_STUB_PREFLIGHT_CONFIG`
names, `<root>/.agentic/stub-preflight.json`, the plugin's
`config/stub-preflight.json` under `repos.<repo directory name>`:

    {"migrations": [{"dir": "...", "pattern": "^(\\\\d{4})_.+\\\\.sql$", "gapless": true}],
     "derived":    [{"name": "...", "check": "<shell>", "fix": "<shell>"}],
     "build":      [{"name": "...", "command": "<shell>"}]}

A repo with no entry still gets the consumers step. Commands run with `sh -c`
in the checkout root. The script never commits and never pushes: after a
--repair the changes are in the working tree, and the caller lands them the
way its flow lands any change.

# Usage

    stub_preflight.py --root X --base REF [--repair] [--skip STEP ...]
                      [--owned GLOB ...] [--dossier DOSSIER.md] [--timeout 1800]
    stub_preflight.py --selftest

`--dossier` / `--owned` switch the consumers step from per-merge (the stub) to
one diff BASE..working tree with owners (a build). Prints each step's rows,
then:

    PREFLIGHT: <step> ok|repaired|findings|refused|skipped — <detail>
    PREFLIGHT: clean | PREFLIGHT: <n> step(s) need a ruling (<names>); <r> repaired, commit the working tree

Exit 0 clean (also after a full repair), 1 findings, 2 usage, 3 a migration
collision was refused.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
STEPS = ("migrations", "derived", "consumers", "build")


def load_config(root: str) -> dict:
    paths = []
    if os.environ.get("ASD_STUB_PREFLIGHT_CONFIG"):
        paths.append((os.environ["ASD_STUB_PREFLIGHT_CONFIG"], None))
    paths.append((os.path.join(root, ".agentic", "stub-preflight.json"), None))
    paths.append((os.path.join(os.path.dirname(HERE), "config", "stub-preflight.json"),
                  os.path.basename(os.path.abspath(root))))
    for path, repo in paths:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if repo is not None:
            data = (data.get("repos") or {}).get(repo)
        if isinstance(data, dict):
            return data
    return {}


def script(name: str, *args: str, timeout: float = 600) -> tuple[int, str]:
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, name), *args], capture_output=True, text=True,
                           errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, "%s timed out after %ds" % (name, timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def shell(root: str, command: str, timeout: float) -> tuple[int, str]:
    try:
        p = subprocess.run(["sh", "-c", command], cwd=root, capture_output=True, text=True, errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, "timed out after %ds" % timeout
    return p.returncode, (p.stdout + p.stderr).strip()


def tail(text: str, n: int = 12) -> list[str]:
    rows = [r for r in text.splitlines() if r.strip()]
    return ["    " + r[:220] for r in rows[-n:]]


def step_migrations(a, cfg: dict) -> tuple[str, str, list[str]]:
    entries = cfg.get("migrations") or []
    if not entries:
        return "skipped", "no migration directory configured", []
    rows: list[str] = []
    worst = "ok"
    for e in entries:
        args = ["--root", a.root, "--dir", e["dir"], "--base", a.base]
        if e.get("pattern"):
            args += ["--pattern", e["pattern"]]
        if e.get("gapless"):
            args.append("--gapless")
        code, out = script("migration_numbers.py", "check", *args)
        if code == 0:
            continue
        if code == 1 and a.repair:
            code, out = script("migration_numbers.py", "repair", *args, "--apply")
            rows += out.splitlines()
            state = {0: "repaired", 3: "refused"}.get(code, "findings")
        else:
            rows += out.splitlines()
            state = "findings"
        worst = max(worst, state, key=("ok", "repaired", "findings", "refused").index)
    return worst, "%d director%s" % (len(entries), "y" if len(entries) == 1 else "ies"), rows


def step_derived(a, cfg: dict) -> tuple[str, str, list[str]]:
    entries = cfg.get("derived") or []
    if not entries:
        return "skipped", "no generated file configured", []
    rows: list[str] = []
    stale: list[str] = []
    fixed: list[str] = []
    for e in entries:
        code, out = shell(a.root, e["check"], a.timeout)
        if code == 0:
            continue
        if a.repair and e.get("fix"):
            shell(a.root, e["fix"], a.timeout)
            code2, out2 = shell(a.root, e["check"], a.timeout)
            if code2 == 0:
                fixed.append(e["name"])
                continue
            out = out2
        stale.append(e["name"])
        rows += ["DERIVED %s: check failed (exit %d)" % (e["name"], code)] + tail(out)
    if stale:
        return "findings", "stale: %s%s" % (", ".join(stale), "; regenerated: " + ", ".join(fixed) if fixed else ""), rows
    if fixed:
        return "repaired", "regenerated: " + ", ".join(fixed), rows
    return "ok", "%d file(s) current" % len(entries), rows


def step_consumers(a, cfg: dict) -> tuple[str, str, list[str]]:
    args = ["--root", a.root, "--base", a.base]
    if a.dossier or a.owned:
        if a.dossier:
            args += ["--dossier", a.dossier]
        for g in a.owned:
            args += ["--owned", g]
    else:
        args += ["--per-merge", "--head", "HEAD", "--no-helpers"]   # the full run covers every helper caller
    for g in cfg.get("helper_globs") or []:
        args += ["--helper-glob", g]
    for g in cfg.get("exclude") or []:
        args += ["--exclude", g]
    code, out = script("consumer_census.py", *args, timeout=a.timeout)
    rows = out.splitlines()
    last = rows[-1] if rows else ""
    detail = last.split(": ", 1)[-1] if last.startswith("CONSUMER-CENSUS") else "consumer_census.py exit %d" % code
    has_rows = any(r.startswith(("DROPPED", "RUN ")) and "(doc, " not in r for r in rows)
    if code not in (0, 1):
        return "findings", detail, rows
    return ("findings" if (code == 1 or has_rows) else "ok"), detail, rows[:-1] if code in (0, 1) else rows


def step_build(a, cfg: dict) -> tuple[str, str, list[str]]:
    entries = cfg.get("build") or []
    if not entries:
        return "skipped", "no build command configured (the full run builds first)", []
    rows: list[str] = []
    failed: list[str] = []
    for e in entries:
        code, out = shell(a.root, e["command"], a.timeout)
        if code != 0:
            failed.append(e["name"])
            rows += ["BUILD %s: exit %d" % (e["name"], code)] + tail(out, 25)
    if failed:
        return "findings", "failed: " + ", ".join(failed), rows
    return "ok", "%d command(s)" % len(entries), rows


RUNNERS = {"migrations": step_migrations, "derived": step_derived, "consumers": step_consumers, "build": step_build}


def run(a) -> tuple[int, str]:
    cfg = load_config(a.root)
    out: list[str] = []
    states: dict[str, str] = {}
    for name in STEPS:
        if name in a.skip:
            states[name] = "skipped"
            out.append("PREFLIGHT: %s skipped — by --skip" % name)
            continue
        state, detail, rows = RUNNERS[name](a, cfg)
        states[name] = state
        out += rows
        out.append("PREFLIGHT: %s %s — %s" % (name, state, detail))
    open_steps = [n for n in STEPS if states[n] in ("findings", "refused")]
    repaired = [n for n in STEPS if states[n] == "repaired"]
    if not open_steps and not repaired:
        out.append("PREFLIGHT: clean")
    elif not open_steps:
        out.append("PREFLIGHT: clean after repair (%s); commit the working tree" % ", ".join(repaired))
    else:
        out.append("PREFLIGHT: %d step(s) need a ruling (%s)%s" % (
            len(open_steps), ", ".join(open_steps),
            "; %d repaired, commit the working tree" % len(repaired) if repaired else ""))
    code = 3 if states.get("migrations") == "refused" else (1 if open_steps else 0)
    return code, "\n".join(out)


def evidence_lines(root: str, text: str, repair: bool) -> list[str]:
    """The lines a later reader needs to judge this run: every `PREFLIGHT:` line, each with the
    head it ran on and whether it ran with --repair (two runs on one head then differ)."""
    try:
        head = subprocess.run(["/usr/bin/git", "-C", root, "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True).stdout.strip() or "?"
    except OSError:
        head = "?"
    tag = " [head %s%s]" % (head, ", --repair" if repair else "")
    return [ln + tag for ln in text.splitlines() if ln.startswith("PREFLIGHT:")]


def keep_evidence(a, text: str) -> list[str]:
    """Write the evidence lines where --log / --record ask; never raises (the verdict does not
    depend on whether the line landed). Returns the status lines to print."""
    lines = evidence_lines(a.root, text, a.repair)
    said: list[str] = []
    if getattr(a, "log", None):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import dossier_edit
        said.append(dossier_edit.log_or_say(a.log, lines))
    if getattr(a, "record", None):
        try:
            with open(a.record, "a", encoding="utf-8") as fh:
                fh.write("".join("- %s\n" % ln for ln in lines))
            said.append("record: %d line(s) written" % len(lines))
        except OSError as err:
            said.append("record: not written — %s" % err)
    return said


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, cond: bool) -> None:
        if not cond:
            bad.append(name)

    def git(root: str, *args: str) -> None:
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        subprocess.run(["/usr/bin/git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, env=env)

    with tempfile.TemporaryDirectory() as tmp:
        def w(rel: str, text: str) -> None:
            full = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)

        git(tmp, "init", "-q", "-b", "main")
        w("m/0001_init.sql", "create table repo (id int);\n")
        w("gen.txt", "0\n")
        w(".agentic/stub-preflight.json", json.dumps({
            "migrations": [{"dir": "m", "gapless": True}],
            "derived": [{"name": "count", "check": "test \"$(ls m | wc -l | tr -d ' ')\" = \"$(cat gen.txt)\"",
                         "fix": "ls m | wc -l | tr -d ' ' > gen.txt"},
                        {"name": "fixed", "check": "true"}],
            "build": [{"name": "compile", "command": "test ! -f broken"}]}))
        w("gen.txt", "1\n")
        git(tmp, "add", "-A"); git(tmp, "commit", "-q", "-m", "base"); git(tmp, "tag", "base")
        for branch, slug in (("a", "0002_audit"), ("b", "0002_flags")):
            git(tmp, "checkout", "-q", "-b", branch, "base")
            w("m/%s.sql" % slug, "create table %s (id int);\n" % slug[5:])
            git(tmp, "add", "-A"); git(tmp, "commit", "-q", "-m", branch)
        git(tmp, "checkout", "-q", "main")
        git(tmp, "merge", "-q", "--no-ff", "a", "-m", "merge a"); git(tmp, "merge", "-q", "--no-ff", "b", "-m", "merge b")
        ns = argparse.Namespace(root=tmp, base="base", repair=False, skip=[], owned=[], dossier=None, timeout=120)
        code, text = run(ns)
        check("findings without repair", code == 1 and "PREFLIGHT: migrations findings" in text
              and "PREFLIGHT: derived findings — stale: count" in text and "PREFLIGHT: build ok" in text
              and "PREFLIGHT: consumers ok" in text and "2 step(s) need a ruling (migrations, derived)" in text)
        ns.repair = True
        code, text = run(ns)
        check("repaired", code == 0 and "RENUMBERED: 0002_flags.sql -> 0003_flags.sql" in text
              and "PREFLIGHT: derived repaired — regenerated: count" in text
              and "PREFLIGHT: clean after repair (migrations, derived); commit the working tree" in text)
        code, text = run(ns)
        check("second run clean", code == 0 and text.endswith("PREFLIGHT: clean"))
        w("broken", "x\n")
        ns.skip = ["consumers"]
        code, text = run(ns)
        check("build fails", code == 1 and "BUILD compile: exit 1" in text and "PREFLIGHT: consumers skipped" in text)
    with tempfile.TemporaryDirectory() as tmp:
        check("no config", load_config(tmp) == {})
    with tempfile.TemporaryDirectory() as tmp2:
        ev = evidence_lines(tmp2, "ROW x\nPREFLIGHT: migrations ok — 1\nPREFLIGHT: clean", True)
        check("evidence keeps only PREFLIGHT lines, tagged",
              len(ev) == 2 and all(e.startswith("PREFLIGHT:") and e.endswith(", --repair]") for e in ev))
        rec = os.path.join(tmp2, "record.md")
        said = keep_evidence(argparse.Namespace(root=tmp2, repair=False, log=None, record=rec), "PREFLIGHT: clean")
        check("record written", said == ["record: 1 line(s) written"] and open(rec).read().startswith("- PREFLIGHT: clean [head "))
    for name in bad:
        print("selftest FAILED: %s" % name)
    print("selftest: %s" % ("FAILED" if bad else "ok"))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--repair", action="store_true")
    ap.add_argument("--skip", action="append", default=[], choices=STEPS)
    ap.add_argument("--owned", action="append", default=[])
    ap.add_argument("--dossier")
    ap.add_argument("--timeout", type=float, default=1800)
    ap.add_argument("--log", metavar="DOSSIER", help="append every PREFLIGHT: line to this dossier's Build log")
    ap.add_argument("--record", metavar="FILE", help="append every PREFLIGHT: line to this plain file (the /stub record)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.root or not a.base:
        ap.error("--root and --base are required")
    code, text = run(a)
    print(text)
    for line in keep_evidence(a, text):
        print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
