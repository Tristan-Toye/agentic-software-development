#!/usr/bin/env python3
"""The stub a new build targets: the accepting stub, a fresh cut, or a wait.

    stub_target.py --root R [--wait] [--dry-run] [--name N]
    stub_target.py --root R --blockers <dossier id> --base <ref>
    stub_target.py --selftest

Prints the branch and exits 0 when there is one to build on:
- the **accepting stub**: the newest `stub/*` on origin with no pull request into development;
- else, when every stub's pull request is merged (or there is no stub), a new `stub/<today>` cut from
  `origin/development` (pushed, idempotent: an existing branch of that name is used as it is).

The names come from the repository profile through `branches.py`: the batch pattern `delivery.stub.branch`
(`stub/<date>`; `feature/<name>` takes `--name`, else `batch-<date>`) and its target `delivery.stub.target`
(`development`).

Exits 3 and prints `wait <stub>` when the newest stub is **being integrated** (its pull request into development is
open): a new stub is cut only after that one has merged, so it starts with the whole integrated batch. With `--wait`
it polls (`ASD_STUB_POLL` seconds, default 300) until the stub merges, then cuts and prints the new one. Under the
runner the build ends its turn with `RUNNER: WAITING stub` instead, and the runner waits without spending tokens.
After a new cut, `map_refresh_pr.py` runs detached to refresh the committed architecture map as a pull request into the
new stub (opt-in: only when the repo already commits one; ASD_MAP_REFRESH=0 disables). This is the fallback: the /stub command also
runs it with `--moment integrate` before its full run (a receipt is bound to one head SHA), so development gets current maps in the stub's own merge. `--dry-run` cuts nothing (prints `cut stub/<today>`). Exit 2 on a git or gh failure. `ASD_GH_BIN` replaces gh.

`--blockers` (Phase 0 of /work-on, before any worktree): one line per `blocked_by` entry of the dossier, `<id>: met`,
`<id>: not done (<status>)` or `<id>: built, not merged (<branch>)`. A blocker counts as met only when its status is
`done` AND its branch head is an ancestor of `--base` (`git merge-base --is-ancestor`); a branch that is gone (deleted
on merge) reads as merged. Exit 0 when every blocker is met, 4 when any is not.
"""
from __future__ import annotations

import argparse
import datetime
import os
import re
import shlex
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import branches  # noqa: E402  (the batch branch pattern and its target come from the repository profile)


def sh(cmd: list[str], cwd: str | None = None, timeout: int = 120) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, (p.stdout if p.returncode == 0 else p.stdout + p.stderr).strip()


def gh(root: str, *args: str) -> tuple[int, str]:
    return sh(shlex.split(os.environ.get("ASD_GH_BIN") or "gh") + list(args), cwd=root)


def stubs(root: str) -> list[str]:
    """The stub branches on origin. `git ls-remote` over ssh needs a user lookup (getpwuid), which a long-lived process
    loses after the nightly logout ("No user exists for uid"); so it is tried ASD_STUB_TRIES times (default 3, backing off
    ASD_STUB_RETRY_WAIT seconds, default 5, doubling), then the same list is read through gh's HTTPS API."""
    tries = max(1, int(os.environ.get("ASD_STUB_TRIES") or 3))
    wait = float(os.environ.get("ASD_STUB_RETRY_WAIT") or 5)
    out = ""
    for i in range(tries):
        rc, out = sh(["git", "-C", root, "ls-remote", "--heads", "origin", branches.stub_prefix(root) + "*"])
        if rc == 0:
            return sorted((l.split("\t")[1].removeprefix("refs/heads/") for l in out.splitlines() if "\t" in l), reverse=True)
        if i + 1 < tries:
            time.sleep(wait * 2 ** i)
    grc, gout = gh(root, "api", "repos/{owner}/{repo}/git/matching-refs/heads/" + branches.stub_prefix(root), "--jq", ".[].ref")
    if grc == 0:
        return sorted((l.strip().removeprefix("refs/heads/") for l in gout.splitlines() if l.strip()), reverse=True)
    raise RuntimeError("git ls-remote failed: " + out[:200] + " (gh api: " + gout[:100] + ")")


def into_dev(root: str, branch: str) -> str:
    rc, out = gh(root, "pr", "list", "--head", branch, "--base", branches.stub_target(root), "--state", "all", "--json", "state", "-q", '[.[].state] | join(",")')
    if rc != 0:
        raise RuntimeError("gh pr list failed: " + out[:200])
    states = out.split(",") if out else []
    return "open" if "OPEN" in states else "merged" if "MERGED" in states else ""


def target(root: str, dry: bool, name: str | None = None) -> tuple[int, str]:
    """(0, branch) | (3, 'wait <stub>')."""
    integrating = ""
    for b in stubs(root):
        st = into_dev(root, b)
        if not st:
            return 0, b
        if st == "open" and not integrating:
            integrating = b
    if integrating:
        return 3, f"wait {integrating}"
    new = day = branches.batch_branch(root, name)   # stub/<today> without a profile; `<name>` from --name
    n = 1
    while into_dev(root, new) and n < 50:   # a stub cut and merged the same day: its name is taken (its PR stays), so the next build would land on a merged stub
        n += 1
        new = f"{day}-{n}"
    if dry:
        return 0, f"cut {new}"
    tgt = branches.stub_target(root)
    sh(["git", "-C", root, "fetch", "-q", "origin", tgt])
    rc, out = sh(["git", "-C", root, "push", "origin", f"origin/{tgt}:refs/heads/{new}"])
    if rc != 0 and "already exists" not in out and "rejected" not in out:
        raise RuntimeError(f"could not cut {new}: {out[:200]}")
    if rc == 0:
        spawn_map_refresh(root, new)
    return 0, new


def spawn_map_refresh(root: str, stub: str) -> None:
    """After a genuine cut: refresh the committed architecture map in the background (map_refresh_pr.py, opt-in).

    The cut is the one moment where the integrated stub has merged and the new stub exists; the refresh reaches the new
    stub as a pull request, never a push to development. Detached and best effort: a failure never blocks the cut."""
    if os.environ.get("ASD_MAP_REFRESH") == "0":
        return
    try:
        log = open(os.path.join(root, ".git", "map-refresh.log"), "ab") if os.path.isdir(os.path.join(root, ".git")) else subprocess.DEVNULL
        subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "map_refresh_pr.py"),
                          "--root", root, "--stub", stub], stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    except OSError:
        pass


def _front(text: str) -> str:
    m = re.match(r"---\n(.*?)\n---\n", text or "", re.S)
    return m.group(1) if m else ""


def _blocked_by(fm: str) -> list[str]:
    b = re.search(r"(?m)^blocked_by:[ \t]*\[([^\]]*)\]", fm)
    if b:
        items = b.group(1).split(",")
    else:
        b = re.search(r"(?m)^blocked_by:[ \t]*(?:#.*)?\n((?:[ \t]+-[^\n]*\n?)+)", fm)
        items = [ln.strip()[1:] for ln in b.group(1).splitlines()] if b else []
    return [i for i in (x.split("#")[0].strip().strip("'\"") for x in items) if i]


def _dossier_front(root: str, did: str) -> str | None:
    d = os.path.join(root, ".discovery", "dossiers")
    try:
        names = sorted(n for n in os.listdir(d) if re.match(re.escape(did) + r"(-.*)?\.md$", n))
        return _front(open(os.path.join(d, names[0]), encoding="utf-8").read()) if names else None
    except OSError:
        return None


def blocker_states(root: str, dossier: str, base: str) -> list[tuple[str, str]]:
    """(blocker id, state) for each `blocked_by` entry: `met`, `not done (<status>)` or `built, not merged (<branch>)`.
    `done` alone is not met: the blocker's head must be an ancestor of `base` (#631)."""
    out = []
    for b in _blocked_by(_dossier_front(root, dossier) or ""):
        fm = _dossier_front(root, b)
        status = (re.search(r"(?m)^status:[ \t]*(\S+)", fm) or [None, ""])[1] if fm is not None else "missing"
        if status != "done":
            out.append((b, f"not done ({status or 'no status'})"))
            continue
        br = re.search(r"(?m)^branch:[ \t]*([^\s#]+)", fm or "")
        branch = br.group(1) if br and br.group(1) != "null" else ""
        head = ""
        for ref in ([f"refs/remotes/origin/{branch}", f"refs/heads/{branch}"] if branch else []):
            rc, sha = sh(["git", "-C", root, "rev-parse", "--verify", "-q", ref + "^{commit}"])
            if rc == 0:
                head = sha.strip(); break
        if not head:  # no branch recorded, or deleted on merge: nothing left to be unmerged
            out.append((b, "met")); continue
        rc, msg = sh(["git", "-C", root, "merge-base", "--is-ancestor", head, base])
        if rc not in (0, 1):
            raise RuntimeError(f"merge-base --is-ancestor {head[:9]} {base} failed: {msg[:150]}")
        out.append((b, "met" if rc == 0 else f"built, not merged ({branch})"))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--name", help="the batch name for a new cut, when the profile's batch pattern holds <name>")
    ap.add_argument("--blockers", metavar="DOSSIER")
    ap.add_argument("--base")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.root:
        ap.print_usage(sys.stderr); return 2
    try:
        if a.blockers:
            if not a.base:
                ap.print_usage(sys.stderr); return 2
            states = blocker_states(a.root, a.blockers, a.base)
            for did, st in states:
                print(f"{did}: {st}")
            return 0 if all(st == "met" for _, st in states) else 4
        while True:
            rc, out = target(a.root, a.dry_run, a.name)
            if rc == 0 or not a.wait:
                print(out); return rc
            time.sleep(float(os.environ.get("ASD_STUB_POLL") or 300))
    except RuntimeError as e:
        print(f"stub_target: {e}", file=sys.stderr); return 2


FAKE = r'''
import json, os, sys
a = sys.argv[1:]; d = os.environ["FAKE_DIR"]
st = json.load(open(os.path.join(d, "states.json")))
if a[:2] == ["pr", "list"]: print(st.get(a[a.index("--head") + 1], "")); sys.exit(0)
if a[:1] == ["api"]:
    if st.get("_api_down"): sys.stderr.write("gh down\n"); sys.exit(1)
    pre = a[1].split("/heads/", 1)[1]
    print("\n".join("refs/heads/" + k for k in st if k.startswith(pre))); sys.exit(0)
sys.exit(3)
'''


def selftest() -> int:
    import json, tempfile
    fails = []
    def check(name: str, ok: bool, why: str = "") -> None:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok or not why else "  — " + why))
        if not ok: fails.append(name)
    with tempfile.TemporaryDirectory() as tmp:
        g = lambda *x, cwd=None: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *x], cwd=cwd, capture_output=True, text=True)
        g("init", "-q", "--bare", "-b", "development", os.path.join(tmp, "o.git"))
        g("clone", "-q", os.path.join(tmp, "o.git"), os.path.join(tmp, "w")); w = os.path.join(tmp, "w")
        g("commit", "-q", "--allow-empty", "-m", "b", cwd=w); g("push", "-q", "origin", "HEAD:development", "HEAD:stub/2026-11-03", cwd=w)
        open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
        os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=tmp)
        put = lambda d: json.dump(d, open(os.path.join(tmp, "states.json"), "w"))
        put({}); check("an accepting stub is the target", target(w, True) == (0, "stub/2026-11-03"))
        put({"stub/2026-11-03": "OPEN"}); check("a stub being integrated means wait; nothing is cut", target(w, False) == (3, "wait stub/2026-11-03"))
        put({"stub/2026-11-03": "MERGED"})
        rc, b = target(w, False)
        heads = subprocess.run(["git", "-C", w, "ls-remote", "--heads", "origin", "stub/*"], capture_output=True, text=True).stdout
        check("once merged, a new stub is cut from development", rc == 0 and b == "stub/" + datetime.date.today().isoformat() and b in heads, b + heads)
        check("the new stub is then the accepting one", target(w, False) == (0, b))
        # cut and merged the same day, its branch deleted on merge: the next cut takes a new name, never the merged one's
        g("push", "-q", "origin", "--delete", b, cwd=w)
        put({"stub/2026-11-03": "MERGED", b: "MERGED"})
        rc2, b2 = target(w, False)
        check("a name a merged stub used is not reused", rc2 == 0 and b2 == b + "-2", b2)
        put({"stub/2026-11-03": "MERGED", b: "MERGED", b2: "MERGED"})
        check("... nor the second one", target(w, True) == (0, f"cut {b}-3"), str(target(w, True)))
        g("push", "-q", "origin", "--delete", b2, cwd=w); g("push", "-q", "origin", f"origin/development:refs/heads/{b}", cwd=w)
        # ls-remote fails (a lost user lookup): retried, then read through gh's HTTPS API; both failing is an error
        os.environ.update(ASD_STUB_RETRY_WAIT="0")
        put({})
        check("ls-remote healthy: no fallback", stubs(w) == [b, "stub/2026-11-03"] or stubs(w) == ["stub/2026-11-03", b] or len(stubs(w)) == 2)
        put({"stub/2026-11-09": ""})
        broken = os.path.join(tmp, "nope")
        g("remote", "set-url", "origin", broken, cwd=w)
        check("ls-remote failing: the stub list comes from gh api, and the target still resolves", stubs(w) == ["stub/2026-11-09"] and target(w, True) == (0, "stub/2026-11-09"))
        put({"_api_down": True})
        try:
            stubs(w); ok = False
        except RuntimeError as e:
            ok = "git ls-remote failed" in str(e) and "gh api" in str(e)
        check("both failing: an error (the runner's wait retries it), never a guess", ok)
    # A main-only repository (profile: base main, batches on feature/<name> into main): the same rules on its names.
    with tempfile.TemporaryDirectory() as tmp:
        saved = {k: os.environ.get(k) for k in ("ASD_PROFILE",)}
        prof = os.path.join(tmp, "p.json")
        json.dump({"branches": {"base": "main", "release": None},
                   "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs"}}}, open(prof, "w"))
        os.environ["ASD_PROFILE"] = prof
        try:
            g = lambda *x, cwd=None: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *x], cwd=cwd, capture_output=True, text=True)
            g("init", "-q", "--bare", "-b", "main", os.path.join(tmp, "o.git"))
            g("clone", "-q", os.path.join(tmp, "o.git"), os.path.join(tmp, "w")); w = os.path.join(tmp, "w")
            g("commit", "-q", "--allow-empty", "-m", "b", cwd=w); g("push", "-q", "origin", "HEAD:main", "HEAD:stub/2026-11-03", cwd=w)
            open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
            os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=tmp)
            json.dump({}, open(os.path.join(tmp, "states.json"), "w"))
            rc, b = target(w, False)
            heads = subprocess.run(["git", "-C", w, "ls-remote", "--heads", "origin", "feature/*"], capture_output=True, text=True).stdout
            check("main-only: a stub/* branch is not a batch there; a feature/batch-<today> is cut from main",
                  rc == 0 and b == "feature/batch-" + datetime.date.today().isoformat() and b in heads, b + heads)
            check("main-only: it is then the accepting batch", target(w, True) == (0, b))
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    # #631: a blocker whose dossier says `done` but whose branch is not in the base is built, not merged.
    with tempfile.TemporaryDirectory() as tmp:
        g = lambda *x: subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *x], capture_output=True, text=True)
        g("init", "-q", "-b", "stub")
        dd = os.path.join(tmp, ".discovery", "dossiers"); os.makedirs(dd)
        doc = lambda n, st, br, bl="[]": open(os.path.join(dd, f"W-{n}-x.md"), "w").write(f"---\nid: W-{n}\nstatus: {st}\nbranch: {br}\nblocked_by: {bl}\n---\n")
        g("commit", "-q", "--allow-empty", "-m", "base")
        g("checkout", "-q", "-b", "feat/w1"); open(os.path.join(tmp, "w1"), "w").write("1"); g("add", "w1"); g("commit", "-q", "-m", "w1")
        g("checkout", "-q", "-b", "feat/w2", "stub"); open(os.path.join(tmp, "w2"), "w").write("2"); g("add", "w2"); g("commit", "-q", "-m", "w2")
        g("checkout", "-q", "stub")
        g("merge", "-q", "--no-ff", "-m", "merge w2", "feat/w2")
        doc(1, "done", "feat/w1"); doc(2, "done", "feat/w2"); doc(3, "building", "feat/w3"); doc(4, "done", "gone/w4")
        doc(9, "ready", "feat/w9", "[W-1, W-2, W-3, W-4]  # why")
        got = dict(blocker_states(tmp, "W-9", "stub"))
        check("a done blocker whose branch is not merged into the base is `built, not merged`", got["W-1"] == "built, not merged (feat/w1)", str(got))
        check("a done blocker whose head is an ancestor of the base is met", got["W-2"] == "met", str(got))
        check("a blocker that is not done keeps its status; a deleted branch reads as merged", got["W-3"] == "not done (building)" and got["W-4"] == "met", str(got))
        out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", tmp, "--blockers", "W-9", "--base", "stub"], capture_output=True, text=True)
        check("the CLI prints one line per blocker and exits 4 while one is unmerged", out.returncode == 4 and "W-1: built, not merged (feat/w1)" in out.stdout, out.stdout)
        g("merge", "-q", "--no-ff", "-m", "merge w1", "feat/w1")
        check("once merged into the base the same blocker is met", dict(blocker_states(tmp, "W-9", "stub"))["W-1"] == "met")
    print("FAILED: " + ", ".join(fails) if fails else "all ok")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
