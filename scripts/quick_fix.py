#!/usr/bin/env python3
"""The record of a /quick-fix run: one JSON line per fix, for the dashboard's timeline.

    quick_fix.py record --root R --branch B --pr URL --cause "<one line>" [--ticket KEY] [--base BR] [--files N] [--summary TEXT]
    quick_fix.py list   --root R [--limit N]
    quick_fix.py gui-check --root R --changed a,b [--browser]
    quick_fix.py pr-gate   --root R --changed a,b [--browser] --proofs DIR [--bug-viewport NAME] [--proof-lens-ok]

A UI fix (a changed file matches `proofs.gui.paths`, or `--browser`: the bug was seen in a browser) may not open its
pull request without Playwright proofs: `pr-gate` exits 1 (`PR-GATE: blocked`) unless DIR (`.discovery/proofs/<ID>`)
holds a before bundle that captured the bug, an after bundle that `proof_run.py verify` passed, both at the bug's
viewport and at the desktop one, and `--proof-lens-ok` says the reviewer's `proof` lens passed. `record` refuses a
UI fix whose proofs were not attached (`--proofs-attached`).
    quick_fix.py --selftest

`record` appends to `$ASD_AGENTIC_DIR` (else `~/.agentic`), `quick-fix/<repo>.jsonl`: {at, branch, pr, base, ticket,
cause, files, summary}. No dossier exists for a quick fix; this line and the pull request are its whole trace.
The dashboard reads it through `GET /api/quick-fix/<repo>` (shared/questions/quickfix.ts).
Python 3 standard library only.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def agentic_dir() -> str:
    return os.environ.get("ASD_AGENTIC_DIR") or os.path.join(os.path.expanduser("~"), ".agentic")


def repo_name(root: str) -> str:
    """The repository's name, the same for its main checkout and every worktree of it."""
    try:
        common = subprocess.run(["git", "-C", root, "rev-parse", "--git-common-dir"], capture_output=True, text=True, timeout=20).stdout.strip()
        if common:
            common = os.path.normpath(os.path.join(root, common))
            return os.path.basename(os.path.dirname(common))
    except (OSError, subprocess.SubprocessError):
        pass
    return os.path.basename(os.path.abspath(root))


def record_path(root: str) -> str:
    return os.path.join(agentic_dir(), "quick-fix", repo_name(root) + ".jsonl")


def split(text: str) -> list:
    return [x.strip() for x in (text or "").split(",") if x.strip()]


def is_gui(root: str, changed: list, browser: bool = False) -> dict:
    """{gui, paths, enabled}: a changed file matching `proofs.gui.paths`, or a bug seen in a browser, makes a UI fix."""
    import proof_run
    import repo_profile
    prof = repo_profile.load(root)
    hits = sorted({c for c in changed if proof_run.glob_hit(c, prof["proofs"]["gui"]["paths"])})
    return {"gui": bool(hits or browser), "paths": hits, "browser": bool(browser), "enabled": bool(prof["features"]["proofs"]),
            "viewports": [v["name"] for v in prof["proofs"]["gui"]["viewports"]]}


def _bundle(path: str):
    try:
        with open(os.path.join(path, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return None, None
    try:
        with open(os.path.join(path, "verify.json"), encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError):
        v = None
    return m, v


def pr_gate(info: dict, proofs: str, bug_viewport: str = "", lens_ok: bool = False, widths: dict | None = None) -> list:
    """The reasons a UI fix may not open its pull request; empty when it may."""
    if not info["gui"]:
        return []
    why = []
    if not info["enabled"]:
        why.append("a UI fix needs the proof phase: set features.proofs and proofs.stack.* in the repository profile, or run /plan")
    before, _ = _bundle(os.path.join(proofs, "before"))
    after, verdict = _bundle(os.path.join(proofs, "after"))
    seen = lambda m: [f for f in (m or {}).get("files", []) if f.get("kind") in ("image", "video", "error-image")]
    names = info["viewports"]
    desktop = "desktop" if "desktop" in names else (max(widths, key=widths.get) if widths else (names[0] if names else "desktop"))
    need = {bug_viewport or desktop, desktop}
    if before is None or not seen(before):
        why.append("no before capture of the bug on the base branch (proof_run.py capture --phase before)")
    if after is None or not seen(after):
        why.append("no after capture (proof_run.py capture --phase after)")
    elif not verdict or not verdict.get("ok"):
        why.append("the after bundle is not verified (proof_run.py verify must say PROOF-VERIFY: ok)")
    for label, m in (("before", before), ("after", after)):
        if m is not None and seen(m):
            have = {f.get("viewport") for f in seen(m)}
            if need - have:
                why.append(f"{label} bundle lacks the viewport(s) {', '.join(sorted(need - have))}")
    if not lens_ok:
        why.append("the reviewer's proof lens has not passed (pass --proof-lens-ok once it did)")
    return why


def record(root: str, branch: str, pr: str, cause: str, ticket: str = "", base: str = "", files: int = 0, summary: str = "",
           gui: bool = False, proofs_attached: bool = False) -> dict:
    if gui and not proofs_attached:
        raise ValueError("a UI fix is recorded only with its proofs attached to the PR (--proofs-attached)")
    body = {"gui": bool(gui), "proofs": bool(proofs_attached), "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "branch": branch, "pr": pr, "base": base,
            "ticket": ticket, "cause": cause, "files": int(files), "summary": summary}
    path = record_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(body) + "\n")
    return body


def read_all(root: str, limit: int = 20) -> list:
    out = []
    try:
        with open(record_path(root), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out[-limit:][::-1]


def selftest() -> int:
    fails = []

    def check(name, ok):
        print(("PASS " if ok else "FAIL ") + "quick_fix: " + name)
        if not ok:
            fails.append(name)

    with tempfile.TemporaryDirectory() as t:
        os.environ["ASD_AGENTIC_DIR"] = os.path.join(t, "agentic")
        repo = os.path.join(t, "demo")
        os.makedirs(repo)
        check("no record reads as empty", read_all(repo) == [])
        record(repo, "fix/hydration", "https://x/pr/1", "server and client disagree on width", ticket="ENG-1", base="main", files=2)
        record(repo, "fix/other", "https://x/pr/2", "off by one")
        rows = read_all(repo)
        check("newest first, two rows", [r["branch"] for r in rows] == ["fix/other", "fix/hydration"])
        check("fields kept", rows[1]["ticket"] == "ENG-1" and rows[1]["files"] == 2 and rows[1]["base"] == "main")
        check("file is <dir>/quick-fix/demo.jsonl", record_path(repo) == os.path.join(t, "agentic", "quick-fix", "demo.jsonl"))
        with open(record_path(repo), "a") as f:
            f.write("{broken\n")
        check("a broken line is skipped", len(read_all(repo)) == 2)
        check("limit", len(read_all(repo, 1)) == 1)
        try:
            record(repo, "fix/ui", "u", "c", gui=True)
            refused = False
        except ValueError:
            refused = True
        check("a UI fix without attached proofs is not recorded", refused)
        check("a UI fix with them is", record(repo, "fix/ui", "u", "c", gui=True, proofs_attached=True)["proofs"] is True)
        info = {"gui": True, "enabled": True, "viewports": ["desktop", "mobile"]}
        check("a non-UI fix needs no proofs", pr_gate({"gui": False, "enabled": False, "viewports": []}, t) == [])
        check("a UI fix with no bundles is blocked", len(pr_gate(info, t, "mobile", True)) >= 2)
        pd = os.path.join(t, "proofs")
        shot = lambda vp: {"kind": "image", "file": vp + ".png", "viewport": vp}
        for ph, vps in (("before", ["mobile", "desktop"]), ("after", ["mobile", "desktop"])):
            os.makedirs(os.path.join(pd, ph))
            json.dump({"phase": ph, "files": [shot(v) for v in vps]}, open(os.path.join(pd, ph, "manifest.json"), "w"))
        check("an unverified after bundle and no proof lens block", len(pr_gate(info, pd, "mobile", False)) == 2)
        json.dump({"ok": True}, open(os.path.join(pd, "after", "verify.json"), "w"))
        check("complete proofs pass", pr_gate(info, pd, "mobile", True) == [])
        json.dump({"phase": "after", "files": [shot("desktop")]}, open(os.path.join(pd, "after", "manifest.json"), "w"))
        check("the bug's viewport missing from the after bundle blocks", any("mobile" in w for w in pr_gate(info, pd, "mobile", True)))
    print(f"{len(fails)} failed" if fails else "all passed")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="the /quick-fix record")
    ap.add_argument("action", nargs="?", choices=("record", "list", "gui-check", "pr-gate"))
    ap.add_argument("--changed", default="")
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--proofs", default="")
    ap.add_argument("--bug-viewport", default="")
    ap.add_argument("--proof-lens-ok", action="store_true")
    ap.add_argument("--proofs-attached", action="store_true")
    ap.add_argument("--root", default=".")
    ap.add_argument("--branch", default="")
    ap.add_argument("--pr", default="")
    ap.add_argument("--cause", default="")
    ap.add_argument("--ticket", default="")
    ap.add_argument("--base", default="")
    ap.add_argument("--files", type=int, default=0)
    ap.add_argument("--summary", default="")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.action == "record":
        if not (a.branch and a.pr and a.cause):
            print("record needs --branch, --pr and --cause", file=sys.stderr)
            return 2
        gui = is_gui(a.root, split(a.changed), a.browser)["gui"]
        try:
            print(json.dumps(record(a.root, a.branch, a.pr, a.cause, a.ticket, a.base, a.files, a.summary, gui, a.proofs_attached)))
        except ValueError as e:
            print(f"RECORD-REFUSED: {e}", file=sys.stderr)
            return 1
        return 0
    if a.action == "gui-check":
        print(json.dumps(is_gui(a.root, split(a.changed), a.browser)))
        return 0
    if a.action == "pr-gate":
        info = is_gui(a.root, split(a.changed), a.browser)
        why = pr_gate(info, a.proofs, a.bug_viewport, a.proof_lens_ok)
        if why:
            print("PR-GATE: blocked — " + "; ".join(why))
            return 1
        print("PR-GATE: ok (" + ("UI fix, proofs complete" if info["gui"] else "no UI change") + ")")
        return 0
    if a.action == "list":
        print(json.dumps(read_all(a.root, a.limit), indent=1))
        return 0
    ap.print_usage(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
