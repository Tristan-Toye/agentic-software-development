#!/usr/bin/env python3
"""Hand an interactive /plan, /work-on or /fix-deferred to the dashboard's background runner.

The profile key `command_runs` decides. `session` (the default) keeps today's behaviour: the command runs in the
session the owner typed it in. `runner` makes the command's first action this script, which starts the same command
through `run_dossier.py` in the background and returns; the session ends its turn. Every owner card then reaches the
owner through the dashboard alone, and the session that typed the command is free.

The command runs here (exit 10, `RUN-HERE: <why>`), never handed off, when:
  - the session is itself a runner session (`ASD_RUN_KEY` is set), so a run never starts a second run of itself;
  - the profile says `command_runs: session`;
  - the owner wrote `--here` in the arguments, or set `ASD_HANDOFF=0`;
  - the arguments name nothing the runner can start (for example /work-on with no dossier ID).

# Usage

    handoff.py --command plan|work-on|fix-deferred --root R -- <the command's arguments>
    handoff.py --selftest

Exit codes: 0 handed off (`HANDED-OFF: <run key> ...`), 10 run it here (`RUN-HERE: <why>`), 2 the runner refused
(`HANDOFF-FAILED: <why>`; another runner owns the dossier, or a bad argument): tell the owner, do not run it here.
$ASD_RUN_DOSSIER_BIN overrides the runner executable (tests). Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import repo_profile  # noqa: E402

ID_RE = re.compile(r"[A-Z][A-Z0-9]*-\d+")
DITEM_RE = re.compile(r"D-\d+")
RUN_HERE, FAILED = 10, 2


def say(tag: str, text: str) -> None:
    print(f"{tag}: {text}")


def dossier_exists(root: str, did: str) -> bool:
    d = os.path.join(repo_profile.main_checkout(root), ".discovery", "dossiers")
    try:
        return any(n == f"{did}.md" or n.startswith(f"{did}-") for n in os.listdir(d))
    except OSError:
        return False


def seed_slug(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())[:6]
    return "seed-" + ("-".join(words)[:60].strip("-") or "plan")


def plan_argv(root: str, args: list[str]) -> tuple[list[str], str]:
    """The runner argv for /plan, and the seed file it writes ("" when none)."""
    ids = [a for a in args if ID_RE.fullmatch(a) and not DITEM_RE.fullmatch(a)]
    items = [a for a in args if DITEM_RE.fullmatch(a)]
    if len(args) == 2 and ids and items and dossier_exists(root, ids[0]):   # /plan W-12 D-3: a deferred item to its own dossier
        return [ids[0], "--command", "plan", "--items", items[0]], ""
    if len(args) == 1 and ids and dossier_exists(root, ids[0]):            # /plan W-12: re-plan a dossier
        return [ids[0], "--command", "plan"], ""
    text = " ".join(args).strip()
    if not text:
        return [], ""
    fd, path = tempfile.mkstemp(prefix="asd-seed-", suffix=".md")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    return [seed_slug(text), "--command", "plan", "--seed", path], path


def runner_argv(command: str, root: str, args: list[str]) -> tuple[list[str], str, str]:
    """(argv after the runner executable, seed file, why not) for one command."""
    if command == "plan":
        argv, seed = plan_argv(root, args)
        return argv, seed, "" if argv else "no description to plan"
    did = next((a for a in args if ID_RE.fullmatch(a) and not DITEM_RE.fullmatch(a)), "")
    if not did:
        return [], "", f"/{command} names no dossier ID"
    if not dossier_exists(root, did):
        return [], "", f"no dossier {did} in .discovery/dossiers"
    argv = [did, "--command", command]
    if command == "fix-deferred":
        items = [a for a in args if DITEM_RE.fullmatch(a)]
        if items:
            argv += ["--items", ",".join(items)]
    return argv, "", ""


def handoff(command: str, root: str, args: list[str]) -> int:
    if os.environ.get("ASD_RUN_KEY"):
        say("RUN-HERE", "this session is a runner session")
        return RUN_HERE
    if os.environ.get("ASD_HANDOFF") == "0" or "--here" in args:
        say("RUN-HERE", "the owner asked to run it in this session")
        return RUN_HERE
    mode = repo_profile.get(root, "command_runs")
    if mode != "runner":
        say("RUN-HERE", f"the profile says command_runs: {mode}")
        return RUN_HERE
    argv, seed, why = runner_argv(command, root, args)
    if not argv:
        say("RUN-HERE", why)
        return RUN_HERE
    exe = shlex.split(os.environ.get("ASD_RUN_DOSSIER_BIN") or f"{shlex.quote(sys.executable)} {shlex.quote(os.path.join(HERE, 'run_dossier.py'))}")
    main = repo_profile.main_checkout(root)
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    try:
        p = subprocess.run(exe + argv[:1] + ["--root", main] + argv[1:], capture_output=True, text=True, env=env, timeout=120)
    finally:
        if seed:
            try:
                os.unlink(seed)   # the runner copied it beside the run's records
            except OSError:
                pass
    out = (p.stdout + p.stderr).strip()
    if p.returncode != 0:
        say("HANDOFF-FAILED", f"run_dossier.py exit {p.returncode}: {out[-600:]}")
        return FAILED
    key = f"{os.path.basename(main)}.{argv[0]}"
    say("HANDED-OFF", f"{key} runs /{command} in the background. Follow it and answer its cards on the dashboard "
        f"(Runs and Questions). This session does nothing more for it.")
    if out:
        print(out[-600:])
    return 0


def selftest() -> int:
    fails = 0

    def check(name: str, ok: bool, detail="") -> None:
        nonlocal fails
        print(f"{'ok  ' if ok else 'FAIL'}  {name}" + ("" if ok else f"  ({detail})"))
        fails += 0 if ok else 1

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(root, ".discovery", "dossiers"))
        open(os.path.join(root, ".discovery", "dossiers", "W-007-thing.md"), "w").write("---\nid: W-007\n---\n")
        subprocess.run(["git", "init", "-q", root], check=True)
        log = os.path.join(tmp, "calls.txt")
        fake = os.path.join(tmp, "fake.py")
        open(fake, "w").write("import sys,os\nopen(os.environ['FAKE_LOG'],'a').write(' '.join(sys.argv[1:])+'\\n')\n"
                              "sys.exit(int(os.environ.get('FAKE_RC','0')))\n")
        prof = os.path.join(tmp, "profile.json")
        saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_RUN_DOSSIER_BIN", "FAKE_LOG", "FAKE_RC", "ASD_RUN_KEY", "ASD_HANDOFF")}
        os.environ.update(ASD_PROFILE=prof, ASD_RUN_DOSSIER_BIN=f"{sys.executable} {fake}", FAKE_LOG=log)
        for k in ("FAKE_RC", "ASD_RUN_KEY", "ASD_HANDOFF"):
            os.environ.pop(k, None)

        def calls() -> list[str]:
            try:
                return open(log).read().splitlines()
            except OSError:
                return []

        try:
            open(prof, "w").write('{"version": 1}')
            check("default profile runs here", handoff("plan", root, ["ENG-1"]) == RUN_HERE and not calls())
            open(prof, "w").write('{"version": 1, "command_runs": "runner"}')
            check("plan of a ticket key hands off as a seed", handoff("plan", root, ["ENG-616"]) == 0
                  and calls()[-1].startswith("seed-eng-616 --root ") and "--command plan --seed " in calls()[-1], calls())
            check("plan of an existing dossier re-plans it", handoff("plan", root, ["W-007"]) == 0
                  and calls()[-1].startswith("W-007 --root ") and calls()[-1].endswith("--command plan"), calls()[-1])
            check("plan of a deferred item", handoff("plan", root, ["W-007", "D-3"]) == 0 and calls()[-1].endswith("--items D-3"), calls()[-1])
            check("work-on hands off", handoff("work-on", root, ["W-007"]) == 0 and calls()[-1].endswith("--command work-on"), calls()[-1])
            check("fix-deferred passes its items", handoff("fix-deferred", root, ["W-007", "D-1", "D-4"]) == 0
                  and calls()[-1].endswith("--command fix-deferred --items D-1,D-4"), calls()[-1])
            n = len(calls())
            check("work-on with no ID runs here", handoff("work-on", root, []) == RUN_HERE and len(calls()) == n)
            check("unknown dossier runs here", handoff("work-on", root, ["W-999"]) == RUN_HERE and len(calls()) == n)
            check("--here runs here", handoff("plan", root, ["ENG-1", "--here"]) == RUN_HERE and len(calls()) == n)
            os.environ["ASD_RUN_KEY"] = "repo.W-007"
            check("a runner session never hands off", handoff("work-on", root, ["W-007"]) == RUN_HERE and len(calls()) == n)
            os.environ.pop("ASD_RUN_KEY")
            os.environ["FAKE_RC"] = "2"
            check("a refused start is reported, not run here", handoff("work-on", root, ["W-007"]) == FAILED)
            check("seed slug", seed_slug("Fix: the Outlook read state!") == "seed-fix-the-outlook-read-state", seed_slug("Fix: the Outlook read state!"))
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    print("PASS" if not fails else f"FAIL ({fails})")
    return 1 if fails else 0


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--command", required=True, choices=["plan", "work-on", "fix-deferred"])
    ap.add_argument("--root", default=".")
    ap.add_argument("args", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    args = a.args[1:] if a.args[:1] == ["--"] else a.args
    args = [w for x in args for w in shlex.split(x)]
    return handoff(a.command, os.path.abspath(a.root), args)


if __name__ == "__main__":
    sys.exit(main())
