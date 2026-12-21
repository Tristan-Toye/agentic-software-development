#!/usr/bin/env python3
"""Merge a stub's pull request into development once its /stub run has proved it, for a repository that opted in.

The script decides and merges; no agent does. It is off for every repository until the owner turns it on.

# Usage

    land_stub.py --enable --root R [--receipt-context NAME]
    land_stub.py --disable --root R
    land_stub.py --check STUB --root R     # what would hold it back now; merges nothing
    land_stub.py --waive TEXT --root R     # record a standing waiver the owner accepted (--unwaive TEXT drops it)
    land_stub.py --selftest

`merge_dossier.py --revive` (the dashboard, every two minutes) calls `land_all()`: every stub whose integration
reached `/stub`, in a repository that opted in, is looked at again until its pull request has merged.

# What must hold, all of it, on the pull request's current head

1. The stub's `/stub` run ended `done`.
2. The pull request is open, not a draft, and GitHub reads it `MERGEABLE` and `CLEAN`.
3. Every check on the head passed (skipped and neutral are fine), and, in a repository with a local stack suite,
   the receipt context (`local-stack`) is among them and green. A commit status belongs to one commit, so a later
   push takes the receipt away. A repository has a local stack suite when its stack config
   (`stack_repair.load_config`) names a `suite_markers` or `env_script`; the setting `receipt` (true or false)
   overrides that. Without one, CI on the head is the verdict (the stub's full run is CI).
4. The pull request body carries the block `/stub` writes last (`primary-agents/stub.md`, Step 8):
   `STUB-RESULT: green`, `STUB-HEAD: <this head>`, `STUB-GAPS: 0`, `STUB-UNRESOLVED: 0`, and no `ATTENTION:` line.
   `none` counts as 0. Three kinds of `ATTENTION:` line do not hold it: one that names a standing waiver the owner
   recorded (`--waive TEXT`, matched as a case-insensitive substring); in a repository that needs no receipt, one
   that only says the receipt is absent (that absence is the rule there, not news); and an ADR-worthy lesson seed,
   which belongs under the report's Lessons and asks for a `/plan`, not for a look before the merge.
   With the setting `"attention": "notify"` no `ATTENTION:` line holds the merge: the lines go into the land state
   (`attention`) and onto the stub's timeline as things to look at after the merge (a post-deploy check, a shape
   other systems see). The default, `"hold"`, leaves the pull request for the owner as above.
5. No open owner question on the stub or on a dossier the integration merged.
6. No open pull request into the stub that belongs to this integration: its own `fix/*-stub*` or a stack it merged.
   A dossier that was still in flight moves to the next stub, so it holds nothing back.
   A stub that grew after its receipt (a dossier joined the batch while its PR was open: `merge_dossier.py` writes
   `reverify` in `<key>.integrate.json`) is refused with `re-verify: new head` until the body's STUB-HEAD names the new head.
7. The head changes none of the guarded paths (default `scripts/local_stack_status.py`, where the waivers live).

A repository whose profile says `auto_work.mode: handoff` is never landed here: `land_all` skips it even when its switch is on, `land`
records `skipped`, and `--enable` refuses (the owner merges the stub's PR into the target).

Only the `stack-suite` verify method (`delivery.stub.verify` of the repository profile, the default) lands here. With
`proofs` or `ci` the batch's pull request goes into a target with its own merge queue: /stub marks it ready, and the
merge stays the owner's. `land` then records `skipped — disabled by repo profile (delivery.stub.verify)` and merges
nothing. The target is `delivery.stub.target` (`development` without a profile).

Anything else, or anything unreadable, leaves the pull request for the owner. The merge is
`gh pr merge --merge --match-head-commit <head>`, so a push after these checks makes GitHub refuse it.

# Files

Settings: `$ASD_STUB_AUTOMERGE_FILE` (default `~/.agentic/stub-auto-merge.json`),
`{"<repo>": {"enabled": true, "receipt": true, "receipt_context": "local-stack", "guarded_paths": ["..."],
"standing_waivers": ["W-007 criterion 18"], "attention": "hold" | "notify"}}`.
State: `<key>.land.json` `{state: waiting|merged, pr, head, reasons, attention, ts}`, read by the dashboard. A change of reasons
writes one line on the stub's timeline.

Exit 0 merged or nothing to do, 1 held back, 2 bad usage. `ASD_GH_BIN` replaces `gh` (tests).
"""
from __future__ import annotations

import argparse
import fcntl
import glob
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from merge_dossier import append_line, gh, git, now, read_json, repo_name, run_live, runs_dir, write_json  # noqa: E402
import stack_repair  # noqa: E402
import branches  # noqa: E402

DEFAULT_CONTEXT = "local-stack"
DEFAULT_GUARDED = ["scripts/local_stack_status.py"]
PASSED = ("SUCCESS", "SKIPPED", "NEUTRAL")


def settings_path() -> str:
    return os.environ.get("ASD_STUB_AUTOMERGE_FILE") or os.path.expanduser("~/.agentic/stub-auto-merge.json")


def settings_of(repo: str) -> dict:
    return (read_json(settings_path(), {}) or {}).get(repo) or {}


def set_waiver(repo: str, text: str, keep: bool) -> list[str]:
    all_ = read_json(settings_path(), {}) or {}
    cur = dict(all_.get(repo) or {})
    ws = [w for w in (cur.get("standing_waivers") or []) if w.strip().lower() != text.strip().lower()]
    if keep:
        ws.append(text.strip())
    cur["standing_waivers"] = ws
    write_json(settings_path(), {**all_, repo: cur})
    return ws


def set_enabled(repo: str, enabled: bool, context: str = "") -> None:
    all_ = read_json(settings_path(), {}) or {}
    cur = {**(all_.get(repo) or {}), "enabled": enabled}
    if context:
        cur["receipt_context"] = context
    write_json(settings_path(), {**all_, repo: cur})


def handoff(root: str) -> bool:
    """Whether the repository's profile says `auto_work.mode: handoff`: a person merges into the target, so this script never does.
    A profile that does not load counts as handoff here (merge nothing; `land` reports the error itself)."""
    try:
        return branches.auto_work_mode(root) == "handoff"
    except Exception:
        return True


def needs_receipt(root: str, cfg: dict) -> bool:
    """Whether the stub's verdict is a local-stack receipt (a repo with a local stack suite) or CI alone."""
    if isinstance(cfg.get("receipt"), bool):
        return cfg["receipt"]
    stack = stack_repair.load_config(root) or {}
    return bool(stack.get("suite_markers") or stack.get("env_script"))


def check_failures(rollup: list, context: str | None) -> list[str]:
    """What the head's checks hold back. `context`, when named, must be there and green; the rest must have passed."""
    out, seen = [], False
    for c in rollup or []:
        name = c.get("name") or c.get("context") or "?"
        verdict = str(c.get("conclusion") or c.get("state") or c.get("status") or "").upper()
        if name == context:
            seen = True
            if verdict != "SUCCESS":
                out.append(f"the {context} receipt on this head reads {verdict or 'nothing'}")
        elif verdict not in PASSED:
            out.append(f"check {name} reads {verdict or 'nothing'}")
    if context and not seen:
        out.append(f"this head has no {context} receipt")
    return out


RECEIPT_ABSENT = re.compile(r"\bno (?:local[- ]stack )?receipt\b", re.I)
# A lesson seed is a `/plan D-n` proposal for later, not something to see before this merge (podcast stub 2026-11-18-2
# was held by "ATTENTION: ADR-worthy lesson seed — ..."). `primary-agents/stub.md` now puts seeds under Lessons.
LESSON_SEED = re.compile(r"^(?:an? )?(?:ADR-worthy )?lesson(?: seed)?\b|^ADR-worthy\b", re.I)


def attention_lines(body: str, standing: list[str] | tuple = (), receipt: bool = True) -> list[str]:
    """The `ATTENTION:` lines that would hold the merge: not a standing waiver, not a receipt absence where none is
    needed, not a lesson seed."""
    keys = [w.strip().lower() for w in standing if isinstance(w, str) and w.strip()]
    out = []
    for m in re.finditer(r"^ATTENTION:[ \t]*(.*)$", body or "", re.M):
        text = m.group(1).strip()
        if any(k in text.lower() for k in keys):
            continue
        if not receipt and RECEIPT_ABSENT.search(text):
            continue
        if LESSON_SEED.search(text):
            continue
        out.append(text)
    return out


def result_failures(body: str, head: str, standing: list[str] | tuple = (), receipt: bool = True,
                    notify: bool = False) -> list[str]:
    """What the result block in the pull request body holds back. No block, no merge.

    An ATTENTION line naming a standing waiver, or (when no receipt is needed) only reporting its absence, holds nothing;
    with `notify` no ATTENTION line holds (attention_lines lists them for after the merge)."""
    def field(name: str) -> str:
        m = re.search(rf"^{name}:[ \t]*(\S*)[ \t]*$", body or "", re.M)
        return m.group(1) if m else ""
    out = []
    if field("STUB-RESULT").lower() != "green":
        out.append("the pull request has no STUB-RESULT: green line")
    if field("STUB-HEAD") != head:
        out.append(f"STUB-HEAD does not name this head ({head[:8]})")
    def zero(name: str) -> bool:
        # A count, and "none" is the same answer: the run wrote "STUB-UNRESOLVED: none" (podcast stub 2026-11-18).
        return field(name).lower() in ("0", "none")
    if not zero("STUB-GAPS"):
        out.append("the audit does not report STUB-GAPS: 0")
    if not zero("STUB-UNRESOLVED"):
        out.append("the run does not report STUB-UNRESOLVED: 0")
    if not notify:
        out += ["attention: " + t[:200] for t in attention_lines(body, standing, receipt)]
    return out


def open_questions(repo: str, owners: list[str]) -> list[str]:
    """Open owner questions of these run names: no line that answers them."""
    store = os.environ.get("ASD_QUESTIONS_DIR") or os.path.expanduser("~/.agentic/questions")
    out = []
    for owner in owners:
        for path in glob.glob(os.path.join(store, glob.escape(f"{repo}.{owner}.") + "Q*.jsonl")):
            answered = False
            try:
                with open(path, encoding="utf-8") as fh:
                    for raw in fh:
                        try:
                            ln = json.loads(raw)
                        except ValueError:
                            continue
                        if ln.get("kind") == "answer" and (ln.get("from") == "owner" or ln.get("accepted") is True):
                            answered = True
            except OSError:
                continue
            if not answered:
                out.append(os.path.basename(path)[:-6])
    return sorted(out)


def own_open_prs(prs: list[dict], finished: list[str]) -> list[str]:
    """Open PRs into the stub that belong to this integration: /stub's fix branches and the stacks it merged."""
    out = []
    for p in prs or []:
        head = p.get("headRefName", "")
        names_finished = any(re.search(rf"(?<![A-Za-z0-9]){re.escape(i)}(?!\d)", head, re.I) for i in finished)
        if re.match(r"fix/.*-stub", head, re.I) or (names_finished and not head.startswith(("plan/", "docs/"))):
            out.append(f"#{p.get('number')} {head}")
    return out


def assess(root: str, repo: str, branch: str, finished: list[str], cfg: dict) -> tuple[str, dict, list[str]]:
    """("merged"|"ready"|"waiting", the pull request or {}, reasons)."""
    slug = branch.replace("/", "-"); key = f"{repo}.{slug}"
    run = read_json(os.path.join(runs_dir(), key + ".runner.json"), {}) or {}
    if run_live(key):
        return "waiting", {}, ["the /stub run is still going"]
    if run.get("command") != "stub" or run.get("state") != "done":
        return "waiting", {}, [f"the /stub run ended {run.get('state') or 'never started'}, not done"]
    rc, out = gh(root, "pr", "list", "--head", branch, "--base", branches.stub_target(root), "--state", "all", "--limit", "5",
                 "--json", "number,state,isDraft,mergeable,mergeStateStatus,headRefOid,body,statusCheckRollup")
    if rc != 0:
        return "waiting", {}, ["gh pr list failed: " + out[:160]]
    try:
        prs = json.loads(out or "[]")
    except ValueError:
        return "waiting", {}, ["gh pr list gave no JSON"]
    if any(p.get("state") == "MERGED" for p in prs):
        return "merged", next(p for p in prs if p.get("state") == "MERGED"), []
    pr = next((p for p in prs if p.get("state") == "OPEN"), None)
    if not pr:
        return "waiting", {}, [f"the stub has no open pull request into {branches.stub_target(root)}"]
    head = pr.get("headRefOid") or ""
    reasons = []
    if pr.get("isDraft"):
        reasons.append("the pull request is a draft")
    if pr.get("mergeable") != "MERGEABLE":
        reasons.append(f"GitHub reads it {pr.get('mergeable') or 'UNKNOWN'}")
    if pr.get("mergeStateStatus") != "CLEAN":
        reasons.append(f"its merge state is {pr.get('mergeStateStatus') or 'UNKNOWN'}, not CLEAN")
    receipt = needs_receipt(root, cfg)
    context = (cfg.get("receipt_context") or DEFAULT_CONTEXT) if receipt else None
    reasons += check_failures(pr.get("statusCheckRollup") or [], context)
    reasons += result_failures(pr.get("body") or "", head, cfg.get("standing_waivers") or [], receipt,
                               notify=cfg.get("attention") == "notify")
    rv = (read_json(os.path.join(runs_dir(), key + ".integrate.json"), {}) or {}).get("reverify")
    stub_head = re.search(r"^STUB-HEAD:[ \t]*(\S*)[ \t]*$", pr.get("body") or "", re.M)
    if rv and (stub_head.group(1) if stub_head else "") != head:
        reasons.append(f"re-verify: {rv}; the receipt names an older head, /stub must prove {head[:8]}")
    q = open_questions(repo, [slug] + finished)
    if q:
        reasons.append("open questions: " + ", ".join(q))
    rc, out = gh(root, "pr", "list", "--base", branch, "--state", "open", "--limit", "200", "--json", "number,headRefName")
    if rc != 0:
        reasons.append("gh could not list the pull requests into the stub: " + out[:160])
    else:
        own = own_open_prs(json.loads(out or "[]"), finished)
        if own:
            reasons.append("still open into the stub: " + ", ".join(own))
    target = branches.stub_target(root)
    git(root, "fetch", "-q", "origin", target, branch)
    rc, out = git(root, "diff", "--name-only", f"origin/{target}...{head}")
    if rc != 0:
        reasons.append("could not read what the head changes: " + out[:160])
    else:
        guarded = cfg.get("guarded_paths") or DEFAULT_GUARDED
        hit = [f for f in out.splitlines() if f.strip() in guarded]
        if hit:
            reasons.append("the stub changes a guarded path: " + ", ".join(hit))
    return ("waiting" if reasons else "ready"), pr, reasons


def land(root: str, branch: str, finished: list[str] | None = None, dry: bool = False) -> int:
    repo = repo_name(root); slug = branch.replace("/", "-"); key = f"{repo}.{slug}"
    cfg = settings_of(repo)
    state_path = os.path.join(runs_dir(), key + ".land.json")
    integrate_path = os.path.join(runs_dir(), key + ".integrate.json")
    if finished is None:
        finished = (read_json(integrate_path, {}) or {}).get("finished") or []
    try:
        verify = branches.stub_verify(root)
    except Exception as e:   # a profile that does not load: merge nothing, say why
        print(f"land_stub: {branch}: profile error: {e}")
        return 1
    if verify != "stack-suite":
        why = "skipped — disabled by repo profile (delivery.stub.verify)"
        if not dry:
            write_json(state_path, {"state": "skipped", "reasons": [why, f"verify is {verify}: /stub marks the PR ready, the merge is the owner's"], "ts": now()})
        print(f"land_stub: {branch}: {why}")
        return 0
    if branches.branched_work(root):
        why = "skipped — delivery.flows.branched_work (repo profile): a human merges the stub's pull request"
        if not dry:
            write_json(state_path, {"state": "skipped", "reasons": [why], "ts": now()})
        print(f"land_stub: {branch}: {why}")
        return 0
    if handoff(root):
        why = "skipped — auto_work.mode is handoff (repo profile): the merge into the target is the owner's"
        if not dry:
            write_json(state_path, {"state": "skipped", "reasons": [why], "ts": now()})
        print(f"land_stub: {branch}: {why}")
        return 0
    verdict, pr, reasons = assess(root, repo, branch, finished, cfg)
    if dry:
        print(f"land_stub: {verdict}" + ("".join("\n  - " + r for r in reasons)))
        return 0 if verdict != "waiting" else 1
    number, head = pr.get("number"), pr.get("headRefOid") or ""
    log = os.path.join(runs_dir(), key + ".jsonl")
    notes = attention_lines(pr.get("body") or "", cfg.get("standing_waivers") or [], needs_receipt(root, cfg)) \
        if verdict == "ready" and cfg.get("attention") == "notify" else []
    if verdict == "ready":
        rc, out = gh(root, "pr", "merge", str(number), "--merge", "--match-head-commit", head)
        if rc == 0:
            verdict = "merged"
            append_line(log, {"ts": now(), "kind": "update", "text": f"Every check held on {head[:8]}, so the script merged the stub's pull request #{number} into development."
                              + ("".join("\n- after the merge, look at: " + t for t in notes) if notes else "")})
        else:
            verdict, reasons = "waiting", ["GitHub refused the merge: " + out[-200:]]
    before = read_json(state_path, {}) or {}
    if verdict == "merged":
        write_json(state_path, {"state": "merged", "pr": number, "head": head, "reasons": [], "attention": notes, "ts": now()})
        cur = read_json(integrate_path, {}) or {}
        if cur:
            write_json(integrate_path, {**cur, "state": "merged", "note": "merged into development", "ts": now()})
        print(f"land_stub: {branch} is in development (#{number})")
        return 0
    write_json(state_path, {"state": "waiting", "pr": number, "head": head, "reasons": reasons, "ts": now()})
    if reasons != before.get("reasons"):
        append_line(log, {"ts": now(), "kind": "update", "text": "Auto-merge is holding the stub's pull request, which stays yours to merge:\n" + "\n".join("- " + r for r in reasons)})
    print(f"land_stub: {branch} waits: " + "; ".join(reasons))
    return 1


def land_all() -> int:
    """Every stub that reached /stub in a repository that opted in. One look per stub at a time, so a look that waits out an outage never stacks up."""
    for path in glob.glob(os.path.join(runs_dir(), "*.integrate.json")):
        st = read_json(path, {}) or {}
        root, branch = st.get("root"), st.get("branch")
        if st.get("state") != "stub" or not root or not branch or not os.path.isdir(root) or not settings_of(repo_name(root)).get("enabled") or handoff(root):
            continue
        with open(path[:-len(".integrate.json")] + ".land.lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue
            try:
                land(root, branch, st.get("finished") or [])
            except (OSError, ValueError, subprocess.SubprocessError) as e:   # one stub never stops the others; the next look tries again
                print(f"land_stub: {branch}: {e}")
    return 0


# ---------------------------------------------------------------- selftest
FAKE = r'''
import json, os, sys
d = os.environ["FAKE_DIR"]; a = sys.argv[1:]
open(os.path.join(d, "calls.txt"), "a").write(" ".join(a) + "\n")
pr = json.load(open(os.path.join(d, "pr.json")))
if a[:2] == ["pr", "list"] and "--head" in a:
    print(json.dumps([pr])); sys.exit(0)
if a[:2] == ["pr", "list"]:
    print(open(os.path.join(d, "into.json")).read()); sys.exit(0)
if a[:2] == ["pr", "merge"]:
    if os.path.exists(os.path.join(d, "refuse")):
        print("head moved"); sys.exit(1)
    pr["state"] = "MERGED"; json.dump(pr, open(os.path.join(d, "pr.json"), "w")); sys.exit(0)
sys.exit(3)
'''


def selftest() -> int:
    fails = []

    def check(name: str, ok: bool, why: object = "") -> None:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok or not why else "  — " + str(why)[:400]))
        if not ok:
            fails.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        g = lambda *x, cwd=None: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *x], cwd=cwd, capture_output=True, text=True)
        g("init", "-q", "--bare", "-b", "development", os.path.join(tmp, "o.git"))
        w = os.path.join(tmp, "repo"); g("clone", "-q", os.path.join(tmp, "o.git"), w)
        g("commit", "-q", "--allow-empty", "-m", "base", cwd=w); g("push", "-q", "origin", "HEAD:development", cwd=w)
        g("checkout", "-q", "-b", "stub/x", cwd=w)
        open(os.path.join(w, "a.txt"), "w").write("a"); g("add", ".", cwd=w); g("commit", "-q", "-m", "work", cwd=w); g("push", "-q", "origin", "HEAD:stub/x", cwd=w)
        head = g("rev-parse", "HEAD", cwd=w).stdout.strip()
        repo = repo_name(w)
        runs = os.path.join(tmp, "runs"); os.makedirs(runs); qs = os.path.join(tmp, "q"); os.makedirs(qs)
        open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
        os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=tmp, ASD_RUNS_DIR=runs,
                          ASD_QUESTIONS_DIR=qs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"))
        key = f"{repo}.stub-x"
        calls = lambda: open(os.path.join(tmp, "calls.txt")).read() if os.path.exists(os.path.join(tmp, "calls.txt")) else ""
        block = f"STUB-RESULT: green\nSTUB-HEAD: {head}\nSTUB-GAPS: 0\nSTUB-UNRESOLVED: 0\n"
        green = [{"name": "Rust", "conclusion": "SUCCESS"}, {"name": "Optional", "conclusion": "SKIPPED"}, {"context": "local-stack", "state": "SUCCESS"}]

        def setup(**pr):
            base = {"number": 9, "state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
                    "headRefOid": head, "body": "Report.\n" + block, "statusCheckRollup": green}
            json.dump({**base, **pr}, open(os.path.join(tmp, "pr.json"), "w"))
            json.dump([], open(os.path.join(tmp, "into.json"), "w"))
            write_json(os.path.join(runs, key + ".runner.json"), {"command": "stub", "state": "done", "pid": 0})
            write_json(os.path.join(runs, key + ".integrate.json"), {"state": "stub", "root": w, "branch": "stub/x", "finished": ["W-1"]})
            for f in ("calls.txt", "refuse"):
                if os.path.exists(os.path.join(tmp, f)):
                    os.remove(os.path.join(tmp, f))
            for f in glob.glob(os.path.join(runs, "*.land.json")) + glob.glob(os.path.join(runs, "*.jsonl")) + glob.glob(os.path.join(qs, "*")):
                os.remove(f)

        def run_land() -> tuple[int, dict]:
            import contextlib, io
            with contextlib.redirect_stdout(io.StringIO()):
                rc = land(w, "stub/x", ["W-1"])
            return rc, read_json(os.path.join(runs, key + ".land.json"), {}) or {}

        def held(name: str, needle: str, **pr) -> None:
            setup(**pr)
            rc, st = run_land()
            check("held: " + name, rc == 1 and st.get("state") == "waiting" and "pr merge" not in calls() and needle in " ".join(st.get("reasons", [])), st)

        # A stub that grew after its receipt (a dossier joined the open batch): refused until /stub proved the new head.
        set_enabled(repo, True)
        write_json(settings_path(), {repo: {**settings_of(repo), "receipt": True}})
        setup(body="Report.\nSTUB-RESULT: green\nSTUB-HEAD: 0000000000000000\nSTUB-GAPS: 0\nSTUB-UNRESOLVED: 0\n")
        write_json(os.path.join(runs, key + ".integrate.json"), {"state": "stub", "finished": ["W-1"], "reverify": "new head: W-9 merged into stub/x"})
        rc, st = run_land()
        check("re-verify: a stub that grew after its receipt is refused (STUB-HEAD names an older head)", rc == 1 and any(r.startswith("re-verify: new head") for r in st.get("reasons", [])) and "pr merge" not in calls(), st)
        setup()
        write_json(os.path.join(runs, key + ".integrate.json"), {"state": "stub", "finished": ["W-1"], "reverify": "new head: W-9 merged into stub/x"})
        rc, st = run_land()
        check("re-verify: once STUB-HEAD names the new head the stub lands", rc == 0 and st.get("state") == "merged", st)
        set_enabled(repo, False)
        # Off by default: nothing is looked at.
        setup(); land_all()
        check("off by default: no gh call, no state", calls() == "" and not os.path.exists(os.path.join(runs, key + ".land.json")), calls())
        set_enabled(repo, True)
        write_json(settings_path(), {repo: {**settings_of(repo), "receipt": True}})   # the receipt checks below
        check("settings: enable is per repository", settings_of(repo).get("enabled") is True and not settings_of("other"))

        # Everything holds.
        setup(); land_all()
        st = read_json(os.path.join(runs, key + ".land.json"), {})
        check("merges with the head pinned when all of it holds", f"pr merge 9 --merge --match-head-commit {head}" in calls() and st.get("state") == "merged", calls())
        check("the integration reads merged, so it is not looked at again", (read_json(os.path.join(runs, key + ".integrate.json"), {}) or {}).get("state") == "merged")
        before = calls(); land_all()
        check("a merged stub makes no further call", calls() == before)
        check("the timeline says the script merged it", "script merged" in open(os.path.join(runs, key + ".jsonl")).read())

        # Each condition alone holds it back.
        held("draft", "draft", isDraft=True)
        held("conflicting", "CONFLICTING", mergeable="CONFLICTING")
        held("behind development", "BEHIND", mergeStateStatus="BEHIND")
        held("a red check", "check Rust", statusCheckRollup=[{"name": "Rust", "conclusion": "FAILURE"}, {"context": "local-stack", "state": "SUCCESS"}])
        held("a pending check", "check Rust", statusCheckRollup=[{"name": "Rust", "status": "IN_PROGRESS"}, {"context": "local-stack", "state": "SUCCESS"}])
        held("no receipt on this head", "no local-stack receipt", statusCheckRollup=[{"name": "Rust", "conclusion": "SUCCESS"}])
        held("a red receipt", "receipt on this head reads FAILURE", statusCheckRollup=[{"context": "local-stack", "state": "FAILURE"}])

        # A repo without a local stack suite: CI on the head is the verdict, no receipt asked for.
        all_ = read_json(settings_path(), {}) or {}
        write_json(settings_path(), {**all_, repo: {**all_[repo], "receipt": False}})
        setup(statusCheckRollup=[{"name": "Rust", "conclusion": "SUCCESS"}])
        rc, st = run_land()
        check("no stack suite: CI alone is the verdict", rc == 0 and st.get("state") == "merged" and "pr merge 9" in calls(), st)
        held("no stack suite: a red check still holds", "check Rust", statusCheckRollup=[{"name": "Rust", "conclusion": "FAILURE"}])
        held("no stack suite: the result block still holds", "STUB-UNRESOLVED", body=block.replace("STUB-UNRESOLVED: 0", "STUB-UNRESOLVED: 1"), statusCheckRollup=[{"name": "Rust", "conclusion": "SUCCESS"}])
        write_json(settings_path(), {**all_, repo: {**all_[repo], "receipt": True}})
        check("receipt follows the stack config when not set",
              needs_receipt(w, {}) is False and needs_receipt(w, {"receipt": True}) is True)
        os.makedirs(os.path.join(w, ".agentic"), exist_ok=True)
        json.dump({"vm": "v", "suite_markers": ["--stack"]}, open(os.path.join(w, ".agentic", "stack-repair.json"), "w"))
        check("a repo whose stack config names a suite needs the receipt", needs_receipt(w, {}) is True and needs_receipt(w, {"receipt": False}) is False)
        os.remove(os.path.join(w, ".agentic", "stack-repair.json"))
        held("no result block", "STUB-RESULT", body="Report only.")
        held("a result for an older head", "STUB-HEAD", body=block.replace(head, "0" * 40))
        held("an audit gap", "STUB-GAPS", body=block.replace("STUB-GAPS: 0", "STUB-GAPS: 2"))
        held("an unresolved attribution", "STUB-UNRESOLVED", body=block.replace("STUB-UNRESOLVED: 0", "STUB-UNRESOLVED: 1"))
        check("'none' counts as zero unresolved and zero gaps",
              not result_failures(block.replace("STUB-UNRESOLVED: 0", "STUB-UNRESOLVED: none").replace("STUB-GAPS: 0", "STUB-GAPS: None"), head), "")
        held("an attention line", "attention: a waiver was carried", body=block + "ATTENTION: a waiver was carried\n")
        att = block + "ATTENTION: one waived QC skip (W-007 Criterion 18)\nATTENTION: no local-stack receipt — CI is the full run\n"
        check("a standing waiver and an absent receipt that is not needed hold nothing",
              not result_failures(att, head, ["w-007 criterion 18"], receipt=False), result_failures(att, head, ["w-007 criterion 18"], receipt=False))
        check("without them both lines hold", len(result_failures(att, head)) == 2, result_failures(att, head))
        check("an absent receipt still holds where one is needed",
              len(result_failures(att, head, ["W-007 criterion 18"], receipt=True)) == 1)
        seeds = block + "ATTENTION: ADR-worthy lesson seed — the plan check has no prod step in CI (see Lessons).\nATTENTION: Lesson: pin the SDK\n"
        check("a lesson seed holds nothing", not result_failures(seeds, head), result_failures(seeds, head))
        check("a line that only mentions a lesson later still holds",
              len(result_failures(block + "ATTENTION: External event change — see the lesson in D-7\n", head)) == 1)
        check("an unrelated attention line still holds under a waiver",
              len(result_failures(block + "ATTENTION: a contradiction was ruled\n", head, ["W-007 criterion 18"], receipt=False)) == 1)
        post = block + "ATTENTION: criterion 19 is unverifiable locally; run the UAT smoke after deploying\n"
        check("with attention=notify an attention line holds nothing", not result_failures(post, head, notify=True), result_failures(post, head, notify=True))
        check("...but the result block itself still holds", bool(result_failures(post.replace("STUB-GAPS: 0", "STUB-GAPS: 1"), head, notify=True)))
        check("...and the line is listed for after the merge", attention_lines(post) == ["criterion 19 is unverifiable locally; run the UAT smoke after deploying"])

        setup(); open(os.path.join(qs, f"{repo}.stub-x.Q1.jsonl"), "w").write('{"from": "agent", "kind": "question"}\n')
        rc, st = run_land(); check("held: an open question on the stub", rc == 1 and "stub-x.Q1" in " ".join(st["reasons"]), st)
        setup(); open(os.path.join(qs, f"{repo}.W-1.Q2.jsonl"), "w").write('{"from": "agent", "kind": "question"}\n')
        rc, st = run_land(); check("held: an open question on a merged dossier", rc == 1 and "W-1.Q2" in " ".join(st["reasons"]), st)
        setup(); open(os.path.join(qs, f"{repo}.W-1.Q2.jsonl"), "w").write('{"from": "agent", "kind": "question"}\n{"from": "owner", "kind": "answer"}\n')
        rc, st = run_land(); check("an answered question holds nothing", rc == 0 and st["state"] == "merged", st)

        setup(); json.dump([{"number": 4, "headRefName": "fix/W-1-stubx-1"}], open(os.path.join(tmp, "into.json"), "w"))
        rc, st = run_land(); check("held: /stub's own fix PR still open", rc == 1 and "fix/W-1-stubx-1" in " ".join(st["reasons"]), st)
        setup(); json.dump([{"number": 5, "headRefName": "feat/w-1-x"}], open(os.path.join(tmp, "into.json"), "w"))
        rc, st = run_land(); check("held: a stack of this integration still open", rc == 1 and "feat/w-1-x" in " ".join(st["reasons"]), st)
        setup(); json.dump([{"number": 6, "headRefName": "feat/w-10-x"}, {"number": 7, "headRefName": "docs/w-1-note"}], open(os.path.join(tmp, "into.json"), "w"))
        rc, st = run_land(); check("a dossier in flight and a docs PR hold nothing back", rc == 0 and st["state"] == "merged", st)

        setup(); write_json(os.path.join(runs, key + ".runner.json"), {"command": "stub", "state": "failed", "pid": 0})
        rc, st = run_land(); check("held: the /stub run failed, and GitHub is not asked", rc == 1 and "failed" in st["reasons"][0] and calls() == "", st)
        setup(); write_json(os.path.join(runs, key + ".runner.json"), {"command": "work-on", "state": "done", "pid": 0})
        rc, st = run_land(); check("held: a done run that is not /stub", rc == 1 and "pr merge" not in calls(), st)

        all_ = read_json(settings_path(), {}); all_[repo]["guarded_paths"] = ["a.txt"]; write_json(settings_path(), all_)
        setup(); rc, st = run_land(); check("held: the stub changes a guarded path", rc == 1 and "a.txt" in " ".join(st["reasons"]), st)
        all_[repo].pop("guarded_paths"); write_json(settings_path(), all_)

        prof = os.path.join(tmp, "profile.json"); json.dump({"delivery": {"stub": {"verify": "proofs"}}}, open(prof, "w"))
        prev_p = os.environ.get("ASD_PROFILE"); os.environ["ASD_PROFILE"] = prof
        try:
            setup(); rc, st = run_land()
            check("verify proofs: nothing is merged, the step is recorded as skipped by the profile",
                  rc == 0 and st["state"] == "skipped" and "delivery.stub.verify" in st["reasons"][0] and "pr merge" not in calls(), st)
        finally:
            os.environ.pop("ASD_PROFILE", None) if prev_p is None else os.environ.__setitem__("ASD_PROFILE", prev_p)
        json.dump({"auto_work": {"mode": "handoff"}}, open(prof, "w"))
        os.environ["ASD_PROFILE"] = prof
        try:
            setup(); land_all()
            check("handoff: land_all skips the repository even with its switch on, no gh call", calls() == "" and not os.path.exists(os.path.join(runs, key + ".land.json")), calls())
            rc, st = run_land()
            check("handoff: land records skipped and merges nothing", rc == 0 and st["state"] == "skipped" and "pr merge" not in calls(), st)
            check("handoff: --enable is refused", main(["--enable", "--root", w]) == 1)
        finally:
            os.environ.pop("ASD_PROFILE", None) if prev_p is None else os.environ.__setitem__("ASD_PROFILE", prev_p)
        json.dump({"delivery": {"flows": {"stub": True, "branched_work": True}}}, open(prof, "w"))
        os.environ["ASD_PROFILE"] = prof
        try:
            setup(); rc, st = run_land()
            check("branched-work: land records skipped and merges nothing (a human merges the stub's PR)",
                  rc == 0 and st["state"] == "skipped" and "branched_work" in st["reasons"][0] and "pr merge" not in calls(), st)
        finally:
            os.environ.pop("ASD_PROFILE", None) if prev_p is None else os.environ.__setitem__("ASD_PROFILE", prev_p)
        setup(state="MERGED"); rc, st = run_land()
        check("merged by the owner: recorded, no merge call", rc == 0 and st["state"] == "merged" and "pr merge" not in calls(), st)
        setup(); open(os.path.join(tmp, "refuse"), "w").write("1"); rc, st = run_land()
        check("GitHub refuses (the head moved): it waits, and says why", rc == 1 and "refused" in st["reasons"][0] and (read_json(os.path.join(runs, key + ".integrate.json"), {}) or {}).get("state") == "stub", st)
        setup(isDraft=True); run_land(); run_land()
        check("the timeline gets one line per change of reasons", open(os.path.join(runs, key + ".jsonl")).read().count("Auto-merge is holding") == 1)
        setup(isDraft=True); import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            rc = land(w, "stub/x", ["W-1"], dry=True)
        check("--check changes nothing", rc == 1 and not os.path.exists(os.path.join(runs, key + ".land.json")))

        import merge_dossier
        setup();
        with contextlib.redirect_stdout(io.StringIO()):
            merge_dossier.revive()
        check("merge_dossier --revive looks at it", "pr merge 9" in calls(), calls())
    print("FAILED: " + ", ".join(fails) if fails else "all ok")
    return 1 if fails else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--enable", action="store_true", help="turn it on for this repository")
    ap.add_argument("--disable", action="store_true", help="turn it off for this repository")
    ap.add_argument("--receipt-context", default="", help="the commit status that carries the full run's receipt (default local-stack)")
    ap.add_argument("--check", metavar="STUB", help="print what would hold this stub back; merges nothing")
    ap.add_argument("--waive", metavar="TEXT", help="record a standing waiver: an ATTENTION line containing TEXT no longer holds the stub")
    ap.add_argument("--unwaive", metavar="TEXT", help="drop a standing waiver")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.root or (a.enable + a.disable + bool(a.check) + bool(a.waive) + bool(a.unwaive)) != 1:
        ap.print_usage(sys.stderr)
        return 2
    root = os.path.abspath(a.root)
    if a.check:
        return land(root, a.check, dry=True)
    if a.waive or a.unwaive:
        ws = set_waiver(repo_name(root), a.waive or a.unwaive, bool(a.waive))
        print(f"land_stub: standing waivers for {repo_name(root)}: {ws or 'none'}")
        return 0
    if a.enable and handoff(root):
        print(f"land_stub: not turned on for {repo_name(root)}: its profile says auto_work.mode: handoff, the merge into the target is the owner's")
        return 1
    set_enabled(repo_name(root), a.enable, a.receipt_context)
    print(f"land_stub: {'on' if a.enable else 'off'} for {repo_name(root)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
