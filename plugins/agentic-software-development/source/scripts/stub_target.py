#!/usr/bin/env python3
"""The stub a new build targets: the accepting stub, a fresh cut, or a wait.

    stub_target.py --root R [--wait] [--dry-run] [--name N | --dossier ID]
    stub_target.py --root R --blockers <dossier id> --base <ref>
    stub_target.py --root R --contract-base --dossier ID [--fork origin/<base>]
    stub_target.py --selftest

Prints the branch and exits 0 when there is one to build on:
- the **accepting stub**: the newest `stub/*` on origin with no pull request into development;
- else, when every stub's pull request is merged (or there is no stub), a new `stub/<today>` cut from
  `origin/development` (pushed, idempotent: an existing branch of that name is used as it is).

The names come from the repository profile through `branches.py`: the batch pattern `delivery.stub.branch`
(`stub/<date>`; `feature/<name>` takes `--name`, else `batch-<date>`) and its target `delivery.stub.target`
(`development`).

**Batches in parallel.** A dossier names its batch in front matter (`batch: <name>`); with the profile's `delivery.stub.unbatched: own`, one without it
is a batch of its own, named after its file (`W-001-some-slug.md` is `some-slug`, `branches.dossier_batch`). When the profile's pattern holds
`<name>` (`feature/<name>`), `--name N` (or `--dossier ID`, which reads `batch:`) scopes everything above to that one
batch: its branch is `feature/N` (a later one, after its PR merged, `feature/N-2`); it is used when it exists on origin,
else cut from `origin/<target>` and pushed. Another batch's branch is never taken, and its integration never makes this
one wait. Without a batch, or when the pattern has no `<name>`, nothing changes. Every flow that picks a branch for a
dossier (this script, `merge_dossier.py`, `auto_work.py`, the plan's contract worktree) asks `integration_branch`.

`--contract-base` prints the commit-ish /plan cuts its contract worktree from: `origin/feature/N` when the dossier has a
batch and that branch exists on origin, else `--fork` (default `origin/<target>`).

**Joining an integrating batch.** With a named batch (the profile's pattern holds `<name>`), a batch branch whose stub PR
into the target is open is no longer a wait: the dossier builds on that branch's head and opens its PR into it, and the
stub PR grows (the owner's rule: a dossier never waits for a merge into the target). The stub's receipt is then stale (it
names one head SHA): `merge_dossier.py` records `reverify` on the stub when such a PR merges, and `land_stub.py` refuses
the stub until `/stub` has proved the new head. The wait stays only where there is no named batch (the dated `stub/<date>`
flow), and a merged or deleted batch branch keeps today's next-cut logic.

**Stacking on done blockers.** `--dossier ID` first looks at the dossier's `blocked_by`: a blocker that is `done` but whose
branch head is not in the build's base is *built, not merged*. When every such blocker has an open PR and they all sit on
ONE branch (the same head, or one head contains the others), the script prints that branch (the build forks from it and
opens its PR with base = that branch; a note goes to stderr) instead of the stub. Blockers on several unmerged branches that
do not contain each other keep the wait (stderr names them). `--blockers` prints a last line `stack: <branch>` and exits 0
when the unmerged blockers can be stacked on, else exits 4 as before. When the blocker's PR merges, `merge_dossier.py --restack`
(run by the merge and by /after-merge) retargets the dependent PR to the merged PR's base and merges that base into it.

Exits 3 and prints `wait <stub>` when the newest stub is **being integrated** (its pull request into development is
open) and the dossier has no named batch: a new stub is cut only after that one has merged, so it starts with the whole integrated batch. With `--wait`
it polls (`ASD_STUB_POLL` seconds, default 300) until the stub merges, then cuts and prints the new one. Under the
runner the build ends its turn with `RUNNER: WAITING stub` instead, and the runner waits without spending tokens.
After a new cut, `map_refresh_pr.py` runs detached to refresh the committed architecture map as a pull request into the
new stub (opt-in: only when the repo already commits one; ASD_MAP_REFRESH=0 disables). This is the fallback: the /stub command also
runs it with `--moment integrate` before its full run (a receipt is bound to one head SHA), so development gets current maps in the stub's own merge. `--dry-run` cuts nothing (prints `cut stub/<today>`). Exit 2 on a git or gh failure. `ASD_GH_BIN` replaces gh.

`--blockers` (Phase 0 of /work-on, before any worktree): one line per `blocked_by` entry of the dossier, `<id>: met`,
`<id>: not done (<status>)` or `<id>: built, not merged (<branch>)`. A blocker counts as met only when its status is
`done` AND its branch head is an ancestor of `--base` (`git merge-base --is-ancestor`); a branch that is gone (deleted
on merge) reads as merged. Exit 0 when every blocker is met, 4 when any is not.

A `blocked_by` entry `PR-<n>` is a pull request of the dossier's own repository (read before the ticket-key rule; state from
`gh pr view <n> --json state,headRefName,baseRefName,mergedAt`). It is `met` when merged into the base line (or a branch the
base already holds); `built, not merged (<branch>)` when open (its head) or merged into another branch not merged yet (that
branch), a stack candidate exactly like a done dossier with an open PR; `closed, not merged` when closed unmerged (never met:
the runner parks on it and the owner sees it); `not done (missing)` when gh cannot find it. With branched_work, `--contract-base`
returns the stack branch too, so a /plan investigates what its dependants will build on.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import git_host  # noqa: E402  (the git host, GitHub or Bitbucket, comes from the repository profile)
import branches  # noqa: E402  (the batch branch pattern and its target come from the repository profile)


def sh(cmd: list[str], cwd: str | None = None, timeout: int = 120) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, (p.stdout if p.returncode == 0 else p.stdout + p.stderr).strip()


def gh(root: str, *args: str) -> tuple[int, str]:
    return sh(git_host.command(root) + list(args), cwd=root)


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
    """The state of the branch's pull request into the target, the newest PR deciding: "open", "merged", "closed" (closed
    without merging: a superseded branch, no work joins it and the batch's next branch is used, as after a merge), or ""
    when it never had one (it still accepts work)."""
    rc, out = gh(root, "pr", "list", "--head", branch, "--base", branches.stub_target(root), "--state", "all", "--json", "number,state", "-q", "sort_by(.number) | .[-1].state // empty")
    if rc != 0:
        raise RuntimeError("gh pr list failed: " + out[:200])
    return {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}.get(out.strip().upper(), "")


def batch_of(root: str, dossier: str | None) -> str:
    """The batch name of a dossier, or "" for none (the shared unnamed batch): `batch:` in its front matter, else, with
    `delivery.stub.unbatched: own`, one derived from its file name. "" too when the profile's pattern has no `<name>`:
    then there is one accepting branch at a time, as before. Reads through `branches.dossier_batch`, the one derivation."""
    if not dossier:
        return ""
    return branches.dossier_batch(root, dossier, _dossier_front(root, dossier))


def _family_rank(root: str, name: str, branch: str) -> int:
    """0 when `branch` is not of batch `name`, else its cut number: 1 for `feature/<name>`, N for `feature/<name>-N`."""
    base = branches.batch_branch(root, name)
    if branch == base:
        return 1
    m = re.fullmatch(re.escape(base) + r"-(\d+)", branch)
    return int(m.group(1)) if m else 0


def in_batch(root: str, name: str, branch: str) -> bool:
    """Whether `branch` is a branch of batch `name`."""
    return bool(name) and _family_rank(root, name, branch) > 0


def unnamed_batch(root: str, branch: str) -> bool:
    """Whether `branch` is a batch branch of no named batch: always when the pattern has no `<name>` (one accepting branch);
    with `<name>`, only the default `batch-<date>` family (`feature/batch-2026-12-07`, `feature/batch-2026-12-07-2`)."""
    try:
        pat = branches.stub_pattern(root)
    except Exception:
        return True
    if "<name>" not in pat:
        return True
    rx = re.escape(pat).replace(re.escape("<name>"), r"batch-\d{4}-\d{2}-\d{2}(?:-\d+)?").replace(re.escape("<date>"), r"\d{4}-\d{2}-\d{2}")
    return re.fullmatch(rx, branch) is not None


def batch_allows(root: str, dossier: str | None, branch: str) -> bool:
    """Whether a dossier may merge into `branch`: with a batch, only into its own batch's branches; without one, only into
    an unnamed batch branch (never into another parent's named batch)."""
    name = batch_of(root, dossier)
    return in_batch(root, name, branch) if name else unnamed_batch(root, branch)


def _open_batch_branch(root: str, name: str) -> str:
    """The newest branch of batch `name` on origin whose PR into the target is not merged, or "" (none, or all merged)."""
    for b in sorted((x for x in (stubs(root) if name else []) if in_batch(root, name, x)), key=lambda x: -_family_rank(root, name, x)):
        try:
            merged = into_dev(root, b) in ("merged", "closed")   # an open batch PR keeps its branch the base; a merged one is behind the target, a closed one superseded
        except RuntimeError:
            merged = False
        if not merged:
            return b
    return ""


def joins(root: str) -> bool:
    """Whether a build may merge into a batch branch whose stub PR is open: with a `<name>` pattern it joins (the stub grows)."""
    try:
        return "<name>" in branches.stub_pattern(root)
    except Exception:
        return False


def stack_base(root: str, dossier: str | None) -> str:
    """The branch a stacked dossier's own batch branch is cut from: `stack_on: <ID>` in its front matter names the dossier
    it is stacked on, and this is that dossier's open batch branch on origin. "" when the dossier is not stacked, or the
    one it is stacked on has no open branch (merged into the target, so the target already holds its code)."""
    fm = _dossier_front(root, dossier) if dossier else None
    m = re.search(r"(?m)^stack_on:[ \t]*['\"]?([A-Za-z][A-Za-z0-9]*-\d+)['\"]?[ \t]*(?:#.*)?$", fm or "")
    if not m or m.group(1).upper() == str(dossier).upper():
        return ""
    return _open_batch_branch(root, batch_of(root, m.group(1)))


def integration_branch(root: str, dossier: str | None, dry: bool = False) -> tuple[int, str]:
    """The one rule: the branch a dossier builds on and merges into, as `target` returns it: (0, branch) | (3, 'wait <b>').
    A dossier with `stack_on:` whose branch must be cut is cut from the branch it is stacked on, not from the target."""
    name = batch_of(root, dossier) or None
    return target(root, dry, name, stack_base(root, dossier) if name else "")


def contract_base(root: str, dossier: str | None, fork: str | None = None) -> str:
    """The commit-ish /plan cuts the contract worktree from: `origin/<batch branch>` when the dossier has a batch and that
    branch is on origin (a plan of a later issue sees the earlier issues' merged code), else the branch a `stack_on:` dossier is
    stacked on, else `fork`, else `origin/<target>`."""
    if dossier and branches.branched_work(root):   # the same met/stack decision as the build: blockers built, not merged, on one branch
        try:
            tip = stack_target(root, dossier, build_base(root, batch_of(root, dossier) or None))[0]
        except RuntimeError:
            tip = ""
        if tip:
            sh(["git", "-C", root, "fetch", "-q", "origin", tip])
            return f"origin/{tip}"
    name = batch_of(root, dossier)
    b = _open_batch_branch(root, name) or (stack_base(root, dossier) if name else "")   # a stacked dossier not cut yet plans on what it stacks on
    if b:
        sh(["git", "-C", root, "fetch", "-q", "origin", b])
        return f"origin/{b}"
    return fork or f"origin/{branches.stub_target(root)}"


def target(root: str, dry: bool, name: str | None = None, cut_from: str = "") -> tuple[int, str]:
    """(0, branch) | (3, 'wait <stub>'). With a batch `name` (and a `<name>` pattern), only that batch's branches count, and
    a branch whose stub PR is open is joined, not waited for (the wait is for the dated stub flow only).
    A new branch is cut from `origin/<cut_from>` when given (a stacked dossier), else from the target."""
    integrating = ""
    named = bool(name) and "<name>" in branches.stub_pattern(root)
    cands = stubs(root)
    if named:
        cands = sorted((b for b in cands if in_batch(root, name, b)), key=lambda b: -_family_rank(root, name, b))
    else:
        cands = [b for b in cands if unnamed_batch(root, b)]   # a dossier with no batch never lands on a named batch
    for b in cands:
        st = into_dev(root, b)
        if not st:
            return 0, b
        if st == "open" and named and branches.branched_work(root):
            return 0, b   # branched-work: join: build on the integrating batch's head and open the PR into it; the stub PR grows (re-verified before it lands)
        if st == "open" and not integrating:
            integrating = b
    if integrating:
        return 3, f"wait {integrating}"
    new = day = branches.batch_branch(root, name if named else None)   # stub/<today> without a profile; `<name>` from the batch
    n = 1
    while into_dev(root, new) and n < 50:   # a stub cut and merged the same day: its name is taken (its PR stays), so the next build would land on a merged stub
        n += 1
        new = f"{day}-{n}"
    if dry:
        return 0, f"cut {new}"
    tgt = cut_from or branches.stub_target(root)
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
        names = sorted(n for n in os.listdir(d) if re.match(re.escape(did) + r"(-.*)?\.md$", n, re.I))
        if names:
            return _front(open(os.path.join(d, names[0]), encoding="utf-8").read())
        # a ticket key (`ENG-783`) names the dossier whose `ticket:` (or `jira:`) is that key
        for n in sorted(os.listdir(d)):
            fm = _front(open(os.path.join(d, n), encoding="utf-8").read()) if n.endswith(".md") else ""
            if re.search(r"(?m)^(?:ticket|jira):[ \t]*['\"]?" + re.escape(did) + r"['\"]?[ \t]*(?:#.*)?$", fm):
                return fm
        return None
    except OSError:
        return None


def pr_blocker_number(b: str) -> int:
    """The pull request number of a `PR-<n>` blocker (a PR of this repository), else 0. Read before the ticket-key rule."""
    m = re.fullmatch(r"PR-(\d+)", b.strip(), re.I)
    return int(m.group(1)) if m else 0


def pr_info(root: str, n: int) -> dict | None:
    """`gh pr view <n> --json state,headRefName,baseRefName,mergedAt` as a dict, None when gh cannot say (no such PR, gh down)."""
    rc, out = gh(root, "pr", "view", str(n), "--json", "state,headRefName,baseRefName,mergedAt")
    try:
        d = json.loads(out) if rc == 0 else None
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def branch_in(root: str, branch: str, base: str) -> bool:
    """Whether `branch` is held by `base` (its head is an ancestor); a branch that is gone from origin counts as held."""
    for ref in (f"refs/remotes/origin/{branch}", f"refs/heads/{branch}"):
        rc, sha = sh(["git", "-C", root, "rev-parse", "--verify", "-q", ref + "^{commit}"])
        if rc == 0:
            rc, msg = sh(["git", "-C", root, "merge-base", "--is-ancestor", sha.strip(), base])
            if rc not in (0, 1):
                raise RuntimeError(f"merge-base --is-ancestor {sha.strip()[:9]} {base} failed: {msg[:150]}")
            return rc == 0
    return True


def pr_blocker(root: str, n: int, base: str) -> tuple[str, str]:
    """(state, branch) of a PR blocker against `base`: `met` (merged into the base line, or into a branch the base already
    holds), `built, not merged (<branch>)` (open: its head; merged into another branch not merged yet: that branch),
    `closed, not merged`, or `not done (missing)` when gh cannot find it. `branch` is the one a dependent stacks on."""
    d = pr_info(root, n)
    if d is None:
        return "not done (missing)", ""
    state, head, tgt = str(d.get("state") or "").upper(), str(d.get("headRefName") or ""), str(d.get("baseRefName") or "")
    if state == "OPEN":
        return f"built, not merged ({head})", head
    if state != "MERGED":
        return "closed, not merged", ""
    if tgt == base.removeprefix("origin/") or branch_in(root, tgt, base):
        return "met", ""
    return f"built, not merged ({tgt})", tgt


def blocker_states(root: str, dossier: str, base: str) -> list[tuple[str, str]]:
    """(blocker id, state) for each `blocked_by` entry: `met`, `not done (<status>)` or `built, not merged (<branch>)`.
    `done` alone is not met: the blocker's head must be an ancestor of `base` (#631). A `PR-<n>` entry is a pull request of this
    repository: also `closed, not merged` (never met)."""
    out = []
    for b in _blocked_by(_dossier_front(root, dossier) or ""):
        if pr_blocker_number(b):
            out.append((b, pr_blocker(root, pr_blocker_number(b), base)[0])); continue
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


def open_pr_number(root: str, branch: str, base: str | None = None) -> int:
    """The number of the open pull request whose head is `branch` (into `base` when given), or 0."""
    args = ["pr", "list", "--head", branch, "--state", "open", "--json", "number", "-q", ".[0].number // empty"]
    rc, out = gh(root, *(args + (["--base", base] if base else [])))
    return int(out.strip().splitlines()[0]) if rc == 0 and out.strip().splitlines() and out.strip().splitlines()[0].isdigit() else 0


def stub_pr_label(root: str, branch: str) -> str:
    """`feature/x (#4028)` for a stub with an open PR into the target, else the bare branch: the name a wait event gives."""
    n = open_pr_number(root, branch, branches.stub_target(root))
    return f"{branch} (#{n})" if n else branch


def common_tip(root: str, heads: list[str]) -> str:
    """The one of the branches `heads` (names on origin) that holds every other one (same head, or its head contains the
    others'), else "". The stack a dependent builds on: one branch, never a guess among unrelated ones."""
    uniq = list(dict.fromkeys(h for h in heads if h))
    if not uniq:
        return ""
    sh(["git", "-C", root, "fetch", "-q", "origin", *uniq])
    for t in uniq:
        if all(sh(["git", "-C", root, "merge-base", "--is-ancestor", f"origin/{o}", f"origin/{t}"])[0] == 0 for o in uniq if o != t):
            return t
    return ""


def stack_target(root: str, dossier: str, base: str) -> tuple[str, list[str], str]:
    """(branch, notes, why): the branch a dossier stacks on when its done blockers are built but not merged into `base`.
    Every such blocker must have an open PR and all must sit on one branch (`common_tip`); that tip is the answer and the
    dossier's PR takes it as its base. ("", [], "") when no blocker is built-not-merged (nothing to stack on); ("", [], why)
    when one has no open PR or the blockers sit on branches that do not contain each other: the wait stays, `why` names them."""
    heads: list[tuple[str, str, int]] = []
    for b in _blocked_by(_dossier_front(root, dossier) or ""):
        if pr_blocker_number(b):   # a PR: open, it is its own stack candidate; merged into an unmerged branch, that branch (needs an open PR)
            n = pr_blocker_number(b)
            st, branch = pr_blocker(root, n, base)
            if not st.startswith("built, not merged"):
                continue
            d = pr_info(root, n) or {}
            if str(d.get("state")).upper() != "OPEN":
                n = open_pr_number(root, branch)
                if not n:
                    return "", [], f"{b} is built, not merged, and {branch} has no open PR to stack on"
            heads.append((b, branch, n))
            continue
        fm = _dossier_front(root, b)
        if fm is None or (re.search(r"(?m)^status:[ \t]*(\S+)", fm) or [None, ""])[1] != "done":
            continue
        br = re.search(r"(?m)^branch:[ \t]*([^\s#]+)", fm)
        branch = br.group(1) if br and br.group(1) != "null" else ""
        head = ""
        for ref in ([f"refs/remotes/origin/{branch}", f"refs/heads/{branch}"] if branch else []):
            rc, sha = sh(["git", "-C", root, "rev-parse", "--verify", "-q", ref + "^{commit}"])
            if rc == 0:
                head = sha.strip(); break
        if not head or sh(["git", "-C", root, "merge-base", "--is-ancestor", head, base])[0] == 0:
            continue   # no branch left, or already in the base: met
        n = open_pr_number(root, branch)
        if not n:
            return "", [], f"{b} is built, not merged, and {branch} has no open PR to stack on"
        heads.append((b, branch, n))
    if not heads:
        return "", [], ""
    tip = common_tip(root, [h[1] for h in heads])
    label = ", ".join(f"{b} (#{n}, {br})" for b, br, n in heads)
    if not tip:
        return "", [], f"the blockers sit on several unmerged branches that do not contain each other ({label}): waiting for their PRs to merge"
    return tip, [f"stacking on {tip}: blockers {label} are done with open PRs on it; the PR takes {tip} as its base, and is retargeted when theirs merge"], ""


# A dossier with one of these statuses has still to be built (or re-built); the others are built (`pr`: its PR is the merge
# queue's to merge) or over (`done`, `dropped`, `abandoned`, `superseded`).
BUILT_OR_OVER = ("pr", "done", "dropped", "abandoned", "superseded")
LIVE_RUN = ("running", "testing", "waiting", "paused", "queued")


def batch_waits(root: str, branch: str) -> list[str]:
    """What keeps the named batch of `branch` from being integrated: `W-012 (building)` for each dossier whose `batch:` puts
    it on this branch and whose status is not built or over, and `W-013 (plan run live)` for each live /plan run that targets
    the batch (its run record's `batch`, else its dossier's). [] for an unnamed batch or a pattern without `<name>`: the
    dated `stub/<date>` flow has no batch to wait for. When the open PRs into the branch cannot be listed (gh fails), that is a
    hold too, so an outage never reads as "every PR merged". The one rule behind auto work, Integrate and `merge_dossier.py --integrate`."""
    if "<name>" not in branches.stub_pattern(root) or not branches.branched_work(root):
        return []
    out: list[str] = []
    d = os.path.join(root, ".discovery", "dossiers")
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".md"))
    except OSError:
        names = []
    def mine(did: str, fm: str) -> bool:
        name = branches.dossier_batch(root, os.path.join(d, did), fm)
        return bool(name) and in_batch(root, name, branch)
    for n in names:
        try:
            fm = _front(open(os.path.join(d, n), encoding="utf-8").read())
        except OSError:
            continue
        i = re.search(r"(?m)^id:[ \t]*(\S+)", fm)
        did = i.group(1) if i else (re.match(r"[A-Za-z]+-\d+", n) or [n[:-3]])[0]
        status = (re.search(r"(?m)^status:[ \t]*([^\s#]+)", fm) or [None, ""])[1]
        if status and status not in BUILT_OR_OVER and mine(n, fm):
            out.append(f"{did} ({status})")
    rc, prs = gh(root, "pr", "list", "--base", branch, "--state", "open", "--json", "number,headRefName", "-q", '.[] | "#\\(.number) \\(.headRefName)"')
    if rc == 0:   # the PRs whose base is the branch right now (one a human re-pointed elsewhere is no longer among them)
        out += [f"PR {l.split()[0]} ({l.split()[1] if len(l.split()) > 1 else '?'}) not merged" for l in prs.splitlines() if l.startswith("#")]
    else:   # fail closed: an unreadable PR list (network down, laptop waking up) is a hold, never "no open PRs"; the next pass retries
        out.append(f"open pull requests into {branch} unknown (gh failed: {(prs.strip().splitlines() or ['no output'])[-1][:120]})")
    try:
        import merge_dossier as md
        rdir, repo = md.runs_dir(), md.repo_name(root)
        runs = sorted(f for f in os.listdir(rdir) if f.startswith(repo + ".") and f.endswith(".runner.json"))
    except Exception:
        return out
    for f in runs:
        try:
            st = json.load(open(os.path.join(rdir, f)))
        except (OSError, ValueError):
            continue
        key = f[len(repo) + 1:-len(".runner.json")]
        did = key.split(".", 1)[0]
        pid = st.get("pid")
        live = st.get("state") in LIVE_RUN and isinstance(pid, int) and pid > 0 and md.alive(pid)
        if st.get("command") != "plan" or not live or any(x.startswith(did + " ") for x in out):
            continue
        fm = _dossier_front(root, did) or ""
        name = st.get("batch") or branches.dossier_batch(root, did, fm)
        if name and in_batch(root, str(name), branch):
            out.append(f"{did} (plan run live)")
    return out


def build_base(root: str, name: str | None) -> str:
    """The ref a build's blockers must be in to count as merged: the batch's open branch, else the target."""
    try:
        b = _open_batch_branch(root, name) if name else ""
    except RuntimeError:
        b = ""
    return f"origin/{b or branches.stub_target(root)}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--name", help="the batch name, when the profile's batch pattern holds <name>: only that batch's branch is used or cut")
    ap.add_argument("--dossier", help="the dossier whose `batch:` front matter gives the batch name")
    ap.add_argument("--contract-base", action="store_true", help="print the commit-ish /plan cuts the contract worktree from (needs --dossier)")
    ap.add_argument("--fork", help="with --contract-base: the answer when the dossier has no batch branch yet")
    ap.add_argument("--blockers", metavar="DOSSIER")
    ap.add_argument("--integration-holds", metavar="BRANCH", help="print what keeps the batch of BRANCH from being integrated (dossiers not built yet, live plan runs), one per line; exit 4 when any")
    ap.add_argument("--base")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.root:
        ap.print_usage(sys.stderr); return 2
    try:
        if a.integration_holds:
            holds = batch_waits(a.root, a.integration_holds)
            for h in holds:
                print(h)
            return 4 if holds else 0
        if a.blockers:
            if not a.base:
                ap.print_usage(sys.stderr); return 2
            states = blocker_states(a.root, a.blockers, a.base)
            for did, st in states:
                print(f"{did}: {st}")
            if all(st == "met" for _, st in states):
                return 0
            if branches.branched_work(a.root) and all(st == "met" or st.startswith("built, not merged") for _, st in states):
                tip, _notes, why = stack_target(a.root, a.blockers, a.base)
                print(f"stack: {tip}" if tip else f"stack: none ({why})")
                return 0 if tip else 4
            return 4
        if a.contract_base:
            print(contract_base(a.root, a.dossier, a.fork)); return 0
        name = a.name or batch_of(a.root, a.dossier) or None
        if a.dossier and not a.name and not a.dry_run and branches.branched_work(a.root):
            tip, notes, why = stack_target(a.root, a.dossier, build_base(a.root, name))
            for n in notes + ([why] if why else []):
                print(n, file=sys.stderr)
            if tip:
                print(tip); return 0
        # A `stack_on:` dossier's batch branch is cut from the branch it is stacked on (the rule of integration_branch).
        cut_from = stack_base(a.root, a.dossier) if name and a.dossier else ""
        while True:
            rc, out = target(a.root, a.dry_run, name, cut_from)
            if rc == 0 and name and not a.dry_run and branches.branched_work(a.root) and "<name>" in branches.stub_pattern(a.root):
                if a.dossier:
                    try:
                        import merge_dossier
                        why = merge_dossier.pause_stub(a.root, out, a.dossier)
                        if why:
                            print(why, file=sys.stderr)
                    except Exception as e:   # the pause is bookkeeping: a failure never stops the build from starting
                        print(f"stub_target: could not pause the integration of {out}: {e}", file=sys.stderr)
            if rc == 0 and name and not a.dry_run and branches.branched_work(a.root) and "<name>" in branches.stub_pattern(a.root) and into_dev(a.root, out) == "open":
                print(f"joining {out}: its stub PR into {branches.stub_target(a.root)} is open and grows with this PR; the stub is re-verified on the new head", file=sys.stderr)
            if rc == 0 or not a.wait:
                print(out); return rc
            time.sleep(float(os.environ.get("ASD_STUB_POLL") or 300))
    except RuntimeError as e:
        print(f"stub_target: {e}", file=sys.stderr); return 2


FAKE = r'''
import json, os, sys
a = sys.argv[1:]; d = os.environ["FAKE_DIR"]
st = json.load(open(os.path.join(d, "states.json")))
if a[:2] == ["pr", "list"]:
    h = a[a.index("--head") + 1]
    if "--json" in a and a[a.index("--json") + 1] == "number": print(st.get("_pr:" + h, "")); sys.exit(0)
    print(st.get(h, "")); sys.exit(0)
if a[:2] == ["pr", "view"]:
    v = st.get("_view:" + a[2])
    if v is None: sys.stderr.write("no such pr\n"); sys.exit(1)
    print(json.dumps(v)); sys.exit(0)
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
    # Batches in parallel: `batch: X` in a dossier scopes the integration branch to feature/X.
    with tempfile.TemporaryDirectory() as tmp:
        saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_MAP_REFRESH")}
        prof = os.path.join(tmp, "p.json")
        json.dump({"branches": {"base": "main", "release": None},
                   "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs"}}}, open(prof, "w"))
        os.environ.update(ASD_PROFILE=prof, ASD_MAP_REFRESH="0")
        try:
            g = lambda *x, cwd=None: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *x], cwd=cwd, capture_output=True, text=True)
            g("init", "-q", "--bare", "-b", "main", os.path.join(tmp, "o.git"))
            g("clone", "-q", os.path.join(tmp, "o.git"), os.path.join(tmp, "w")); w = os.path.join(tmp, "w")
            g("commit", "-q", "--allow-empty", "-m", "b", cwd=w); g("push", "-q", "origin", "HEAD:main", cwd=w)
            open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
            os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=tmp)
            put = lambda d: json.dump(d, open(os.path.join(tmp, "states.json"), "w"))
            heads = lambda: subprocess.run(["git", "-C", w, "ls-remote", "--heads", "origin", "feature/*"], capture_output=True, text=True).stdout
            dd = os.path.join(w, ".discovery", "dossiers"); os.makedirs(dd)
            doc = lambda n, extra="", status="ready", blocked="[]": open(os.path.join(dd, f"W-{n}-x.md"), "w").write(f"---\nid: W-{n}\nstatus: {status}\n{extra}blocked_by: {blocked}\n---\n")
            doc(1, "batch: alpha\n"); doc(2, "batch: beta  # product parent B\n"); doc(3); doc(4, "batch: Bad_Name\n"); doc(7, "batch: gamma\n")
            put({})
            check("batch: the name is read from the front matter; none, or an invalid one, is no batch",
                  [batch_of(w, d) for d in ("W-1", "W-2", "W-3", "W-4", "W-99", None)] == ["alpha", "beta", "", "", "", ""])
            ra, a1 = integration_branch(w, "W-1")
            rb, b1 = integration_branch(w, "W-2")
            check("two batches at once: each dossier gets its own branch, cut from main and pushed",
                  (ra, a1, rb, b1) == (0, "feature/alpha", 0, "feature/beta") and "refs/heads/feature/alpha" in heads() and "refs/heads/feature/beta" in heads(), heads())
            check("a batch's branch is idempotent: the second ask returns the same one", integration_branch(w, "W-1") == (0, "feature/alpha"))
            check("--dry-run for a batch cuts nothing", integration_branch(w, "W-1", True) == (0, "feature/alpha") and integration_branch(w, "W-7", True) == (0, "cut feature/gamma") and "feature/gamma" not in heads())
            prof_bw = os.path.join(tmp, "bw.json")
            json.dump({"branches": {"base": "main", "release": None}, "delivery": {"flows": {"stub": True, "branched_work": True},
                       "stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs"}}}, open(prof_bw, "w"))
            put({"feature/alpha": "OPEN"})
            r_off = integration_branch(w, "W-1", True)
            check("flag off (no branched_work): an integrating batch is NOT joined, today's behaviour", r_off[0] != 0 or r_off[1] != "feature/alpha", str(r_off))
            os.environ["ASD_PROFILE"] = prof_bw
            check("a batch being integrated is joined, not waited for: the dossier builds on its branch (the stub PR grows)",
                  integration_branch(w, "W-1") == (0, "feature/alpha") and integration_branch(w, "W-2") == (0, "feature/beta"))
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--dossier", "W-1"], capture_output=True, text=True)
            check("the CLI joins and says so on stderr", out.returncode == 0 and out.stdout.strip() == "feature/alpha" and "joining feature/alpha" in out.stderr, out.stdout + out.stderr)
            put({"feature/alpha": "OPEN", "_pr:feature/alpha": "4028"})
            check("a wait text names the branch and its PR", stub_pr_label(w, "feature/alpha") == "feature/alpha (#4028)" and stub_pr_label(w, "feature/beta") == "feature/beta")
            os.environ["ASD_PROFILE"] = prof
            put({"feature/alpha": "CLOSED"})
            check("a branch whose newest PR is CLOSED is superseded: no work joins it, the batch's next branch is cut (as after a merge)",
                  integration_branch(w, "W-1", True) == (0, "cut feature/alpha-2") and into_dev(w, "feature/alpha") == "closed" and _open_batch_branch(w, "alpha") == "")
            put({"feature/alpha": "OPEN"})
            put({"feature/alpha": "MERGED"})
            rc2, a2 = integration_branch(w, "W-1")
            check("a merged batch: its next cut is feature/alpha-2, never another batch's branch", (rc2, a2) == (0, "feature/alpha-2") and integration_branch(w, "W-2") == (0, "feature/beta"), a2)
            check("a dossier is allowed on its own batch's branches only (a dossier with no batch: only an unnamed batch-<date> branch)",
                  batch_allows(w, "W-1", "feature/alpha") and batch_allows(w, "W-1", "feature/alpha-2") and not batch_allows(w, "W-1", "feature/beta")
                  and not batch_allows(w, "W-3", "feature/beta") and batch_allows(w, "W-3", "feature/batch-2026-12-07")
                  and batch_allows(w, "W-3", "feature/batch-2026-12-07-2") and batch_allows(w, "W-2", "feature/beta") and not batch_allows(w, "W-2", "feature/alpha"))
            rn, nb = integration_branch(w, "W-3", True)
            check("no batch: never a named batch's branch, though feature/beta is open and newest (Envoy W-001)",
                  rn == 0 and re.fullmatch(r"cut feature/batch-\d{4}-\d{2}-\d{2}", nb) is not None, nb)
            # no batch: exactly what target() gave before (the newest branch with no PR into the target)
            check("no batch: integration_branch is target() unchanged", integration_branch(w, "W-3") == target(w, False) and integration_branch(w, None) == target(w, False))
            # the plan's contract worktree
            put({})
            g("push", "-q", "origin", "--delete", "feature/alpha-2", cwd=w)
            check("contract base: the batch branch when it exists on origin",
                  contract_base(w, "W-2", "origin/main") == "origin/feature/beta" and contract_base(w, "W-1", "origin/main") == "origin/feature/alpha")
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--contract-base", "--dossier", "W-1", "--fork", "origin/main"], capture_output=True, text=True)
            check("the CLI: --contract-base and --dossier resolve the batch", out.stdout.strip() == "origin/feature/alpha", out.stdout + out.stderr)
            put({"feature/alpha": "MERGED"})
            check("contract base: a merged batch branch is behind the target, so the fork point",
                  contract_base(w, "W-1", "origin/main") == "origin/main")
            put({})
            # blockers: a same-batch blocker is met once its head is in the batch branch
            g("checkout", "-q", "-b", "feat/w5", cwd=w); open(os.path.join(w, "w5"), "w").write("5"); g("add", "w5", cwd=w); g("commit", "-q", "-m", "w5", cwd=w)
            doc(5, "branch: feat/w5\nbatch: alpha\n", "done"); doc(6, "batch: alpha\n", "ready", "[W-5]")
            check("blockers: a same-batch blocker built but not in the batch branch is not met",
                  dict(blocker_states(w, "W-6", "origin/feature/alpha")) == {"W-5": "built, not merged (feat/w5)"})
            g("push", "-q", "origin", "feat/w5:feature/alpha", cwd=w); g("fetch", "-q", "origin", cwd=w)
            check("blockers: a same-batch blocker is met when its branch head is in the batch branch",
                  dict(blocker_states(w, "W-6", "origin/feature/alpha")) == {"W-5": "met"})
            g("checkout", "-q", "main", cwd=w)
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--dossier", "W-2", "--dry-run"], capture_output=True, text=True)
            check("the CLI: --dossier picks the batch for the target", out.stdout.strip() == "feature/beta", out.stdout + out.stderr)
            # unbatched: own — a dossier with no `batch:` is a batch of its own, named after its file
            put({})
            open(os.path.join(dd, "W-010-organization-specific-impact-types.md"), "w").write("---\nid: W-010\nstatus: ready\nblocked_by: []\n---\n")
            open(os.path.join(dd, "W-011-with-batch.md"), "w").write("---\nid: W-011\nstatus: ready\nbatch: alpha\nblocked_by: []\n---\n")
            check("unbatched shared (default): a dossier with no batch has none", batch_of(w, "W-010") == "" and batch_of(w, "W-011") == "alpha")
            prof_own = os.path.join(tmp, "own.json")
            json.dump({"branches": {"base": "main", "release": None},
                       "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs", "unbatched": "own"}}}, open(prof_own, "w"))
            os.environ["ASD_PROFILE"] = prof_own
            check("unbatched own: no batch is the slug of the file name; a named batch and an invalid name keep their meaning",
                  [batch_of(w, d) for d in ("W-010", "W-011", "W-4", "W-3", "W-99", None)] == ["organization-specific-impact-types", "alpha", "", "x", "", ""],
                  str([batch_of(w, d) for d in ("W-010", "W-011", "W-4", "W-3", "W-99", None)]))
            check("unbatched own: the dossier's branch is feature/<slug>, cut from main",
                  integration_branch(w, "W-010", True) == (0, "cut feature/organization-specific-impact-types"))
            check("unbatched own: allowed on its own branch only, never the shared dated batch or a sibling's",
                  batch_allows(w, "W-010", "feature/organization-specific-impact-types") and batch_allows(w, "W-010", "feature/organization-specific-impact-types-2")
                  and not batch_allows(w, "W-010", "feature/batch-2026-12-07") and not batch_allows(w, "W-010", "feature/alpha"))
            # stack_on: a dossier stacked on another is cut from that one's open branch, not from the target
            open(os.path.join(dd, "W-012-impact-fk.md"), "w").write("---\nid: W-012\nstatus: ready\nstack_on: W-010\nblocked_by: [W-010]\n---\n")
            check("stack_on: nothing to stack on until the parent's branch is on origin", stack_base(w, "W-012") == "" and stack_base(w, "W-010") == "")
            g("push", "-q", "origin", "HEAD:feature/organization-specific-impact-types", cwd=w); g("fetch", "-q", "origin", cwd=w)
            check("stack_on: the parent's open branch is the stack base and the plan's fork",
                  stack_base(w, "W-012") == "feature/organization-specific-impact-types"
                  and contract_base(w, "W-012", "origin/main") == "origin/feature/organization-specific-impact-types", stack_base(w, "W-012"))
            g("checkout", "-q", "-b", "parent-work", "origin/feature/organization-specific-impact-types", cwd=w)
            open(os.path.join(w, "p"), "w").write("p"); g("add", "p", cwd=w); g("commit", "-q", "-m", "parent", cwd=w)
            g("push", "-q", "origin", "HEAD:feature/organization-specific-impact-types", cwd=w); g("fetch", "-q", "origin", cwd=w)
            parent_head = g("rev-parse", "origin/feature/organization-specific-impact-types", cwd=w).stdout.strip()
            rc_s, cut = integration_branch(w, "W-012")
            g("fetch", "-q", "origin", cwd=w)
            check("stack_on: the stacked dossier's own branch is cut from the parent's head, not from main",
                  (rc_s, cut) == (0, "feature/impact-fk") and g("rev-parse", "origin/feature/impact-fk", cwd=w).stdout.strip() == parent_head,
                  f"{rc_s} {cut}")
            # The command line (what /work-on runs) cuts the same way, not from main.
            g("push", "-q", "origin", "--delete", "feature/impact-fk", cwd=w); g("fetch", "-q", "--prune", "origin", cwd=w)
            cli = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--dossier", "W-012"], capture_output=True, text=True)
            g("fetch", "-q", "origin", cwd=w)
            check("stack_on: the command line cuts the stacked dossier's branch from the parent's head too",
                  cli.returncode == 0 and cli.stdout.strip().splitlines()[-1:] == ["feature/impact-fk"]
                  and g("rev-parse", "origin/feature/impact-fk", cwd=w).stdout.strip() == parent_head, cli.stdout + cli.stderr)
            put({"feature/organization-specific-impact-types": "MERGED"})
            check("stack_on: a merged parent is in the target already, so no stack base", stack_base(w, "W-012") == "")
            put({})
            g("checkout", "-q", "main", cwd=w)
            g("push", "-q", "origin", "--delete", "feature/organization-specific-impact-types", "feature/impact-fk", cwd=w); g("fetch", "-q", "--prune", "origin", cwd=w)
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--dossier", "W-010", "--dry-run"], capture_output=True, text=True)
            check("unbatched own: the CLI", out.stdout.strip() == "cut feature/organization-specific-impact-types", out.stdout + out.stderr)
            os.environ["ASD_PROFILE"] = prof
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
    # Stacking on done blockers: built, not merged, with open PRs on one branch.
    with tempfile.TemporaryDirectory() as tmp:
        saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_GH_BIN", "FAKE_DIR")}
        os.environ.pop("ASD_PROFILE", None)
        try:
            g = lambda *x, cwd=None: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *x], cwd=cwd or os.path.join(tmp, "w"), capture_output=True, text=True)
            g("init", "-q", "--bare", "-b", "stub", os.path.join(tmp, "o.git"), cwd=tmp)
            g("clone", "-q", os.path.join(tmp, "o.git"), os.path.join(tmp, "w"), cwd=tmp); w = os.path.join(tmp, "w")
            g("commit", "-q", "--allow-empty", "-m", "base"); g("push", "-q", "origin", "HEAD:stub")
            def branch(name, frm):
                g("checkout", "-q", "-b", name, frm); open(os.path.join(w, name.replace("/", "_")), "w").write(name); g("add", "-A"); g("commit", "-q", "-m", name); g("push", "-q", "origin", name)
            branch("feat/w1", "stub"); branch("feat/w2", "feat/w1"); branch("feat/w3", "stub"); branch("feat/w9", "stub")
            g("checkout", "-q", "stub")
            open(os.path.join(tmp, "gh.py"), "w").write(FAKE)
            os.environ.update(ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}", FAKE_DIR=tmp)
            json.dump({"_pr:feat/w1": "11", "_pr:feat/w2": "12", "_pr:feat/w3": "13"}, open(os.path.join(tmp, "states.json"), "w"))
            dd = os.path.join(w, ".discovery", "dossiers"); os.makedirs(dd)
            doc = lambda n, br="", st="done", bl="[]": open(os.path.join(dd, f"W-{n}-x.md"), "w").write(f"---\nid: W-{n}\nstatus: {st}\n" + (f"branch: {br}\n" if br else "") + f"blocked_by: {bl}\n---\n")
            doc(1, "feat/w1"); doc(2, "feat/w2"); doc(3, "feat/w3"); doc(9, "feat/w9"); doc(10, "feat/w1")
            doc(5, "", "ready", "[W-1, W-2]"); doc(6, "", "ready", "[W-1, W-3]"); doc(7, "", "ready", "[W-9]"); doc(8, "", "ready", "[W-1, W-10]"); doc(11, "", "ready", "[W-4]"); doc(4, "", "building")
            tip, notes, why = stack_target(w, "W-5", "stub")
            check("stack: blockers on one chain (W-2's branch holds W-1's): the tip is the base, and the note says so",
                  tip == "feat/w2" and why == "" and "stacking on feat/w2" in notes[0], f"{tip} {notes} {why}")
            check("stack: two blockers on the SAME head stack on it", stack_target(w, "W-8", "stub")[0] == "feat/w1")
            tip, notes, why = stack_target(w, "W-6", "stub")
            check("stack: blockers on branches that do not contain each other keep the wait, and the text names both",
                  tip == "" and "do not contain each other" in why and "feat/w1" in why and "feat/w3" in why, why)
            tip, notes, why = stack_target(w, "W-7", "stub")
            check("stack: a built blocker with no open PR keeps the wait", tip == "" and "no open PR" in why, why)
            check("stack: nothing built-not-merged, nothing to stack", stack_target(w, "W-11", "stub") == ("", [], "") and stack_target(w, "W-1", "stub") == ("", [], ""))
            g("checkout", "-q", "stub"); g("merge", "-q", "--no-ff", "-m", "m1", "feat/w1"); g("push", "-q", "origin", "stub")
            check("stack: a blocker already in the base is met; the other still stacks", stack_target(w, "W-5", "stub")[0] == "feat/w2")
            g("merge", "-q", "--no-ff", "-m", "m2", "feat/w2")
            check("stack: all blockers in the base: nothing to stack", stack_target(w, "W-5", "stub") == ("", [], ""))
            g("reset", "-q", "--hard", "HEAD~2")
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--blockers", "W-5", "--base", "stub"], capture_output=True, text=True)
            check("flag off (no branched_work): --blockers keeps the wait (exit 4), no stack line", out.returncode == 4 and "stack:" not in out.stdout, out.stdout)
            prof_bw = os.path.join(tmp, "bw.json")
            json.dump({"delivery": {"flows": {"stub": True, "branched_work": True}}}, open(prof_bw, "w"))
            os.environ["ASD_PROFILE"] = prof_bw
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--dossier", "W-5"], capture_output=True, text=True)
            check("the CLI: --dossier prints the stack branch, the note on stderr", out.returncode == 0 and out.stdout.strip() == "feat/w2" and "stacking on feat/w2" in out.stderr, out.stdout + out.stderr)
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--blockers", "W-5", "--base", "stub"], capture_output=True, text=True)
            check("the CLI: --blockers exits 0 with a `stack:` line when the unmerged blockers can be stacked on",
                  out.returncode == 0 and out.stdout.strip().endswith("stack: feat/w2") and "W-1: built, not merged (feat/w1)" in out.stdout, out.stdout)
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--blockers", "W-6", "--base", "stub"], capture_output=True, text=True)
            check("the CLI: --blockers still exits 4 when they cannot", out.returncode == 4 and "stack: none" in out.stdout, out.stdout)
            # PR-<n> blockers (a PR of this repository): states, stacking, the CLI and the contract base
            json.dump({"_pr:feat/w1": "11", "_pr:feat/w2": "12", "_pr:feat/w3": "13"}, open(os.path.join(tmp, "states.json"), "w"))
            def views(**v): json.dump({**{"_pr:feat/w1": "11", "_pr:feat/w2": "12", "_pr:feat/w3": "13"}, **{"_view:" + k: x for k, x in v.items()}}, open(os.path.join(tmp, "states.json"), "w"))
            pv = lambda state, head, base, merged=None: {"state": state, "headRefName": head, "baseRefName": base, "mergedAt": merged}
            doc(20, "", "ready", "[PR-101]"); doc(21, "", "ready", "[PR-101, PR-102]"); doc(22, "", "ready", "[PR-103]"); doc(23, "", "ready", "[PR-104]"); doc(24, "", "ready", "[PR-105, PR-106]")
            views(**{"101": pv("OPEN", "feat/w1", "stub"), "102": pv("OPEN", "feat/w2", "feat/w1"), "103": pv("MERGED", "feat/w9", "stub", "t"),
                     "104": pv("CLOSED", "feat/w3", "stub"), "105": pv("OPEN", "feat/w1", "stub"), "106": pv("OPEN", "feat/w3", "stub")})
            check("PR blocker: an open PR is built, not merged on its head (a stack candidate, not the ticket-key `missing`)",
                  dict(blocker_states(w, "W-20", "stub")) == {"PR-101": "built, not merged (feat/w1)"}, str(blocker_states(w, "W-20", "stub")))
            check("PR blocker: merged into the base line is met", dict(blocker_states(w, "W-22", "stub")) == {"PR-103": "met"}, str(blocker_states(w, "W-22", "stub")))
            check("PR blocker: merged into the base line, named origin/<base>, is met", dict(blocker_states(w, "W-22", "origin/stub")) == {"PR-103": "met"})
            check("PR blocker: closed without merging is never met", dict(blocker_states(w, "W-23", "stub")) == {"PR-104": "closed, not merged"})
            check("PR blocker: gh cannot find it: missing", pr_blocker(w, 999, "stub")[0] == "not done (missing)")
            views(**{"107": pv("MERGED", "feat/w2", "feat/w1", "t")}); doc(25, "", "ready", "[PR-107]")
            check("PR blocker: merged into another branch that is not merged yet is built, not merged (that branch)",
                  dict(blocker_states(w, "W-25", "stub")) == {"PR-107": "built, not merged (feat/w1)"}, str(blocker_states(w, "W-25", "stub")))
            views(**{"108": pv("MERGED", "feat/w2", "feat/gone", "t")}); doc(26, "", "ready", "[PR-108]")
            check("PR blocker: merged into a branch that is gone from origin counts as merged", dict(blocker_states(w, "W-26", "stub")) == {"PR-108": "met"})
            views(**{"101": pv("OPEN", "feat/w1", "stub"), "102": pv("OPEN", "feat/w2", "feat/w1"), "103": pv("MERGED", "feat/w9", "stub", "t"), "105": pv("OPEN", "feat/w1", "stub"), "106": pv("OPEN", "feat/w3", "stub"), "104": pv("CLOSED", "feat/w3", "stub")})
            tip, notes, why = stack_target(w, "W-20", "stub")
            check("PR stack: one open PR stacks on its head", tip == "feat/w1" and "#101" in notes[0], f"{tip} {notes} {why}")
            tip, notes, why = stack_target(w, "W-21", "stub")
            check("PR stack: a stacked PR chain (#102 on #101) stacks on the top head", tip == "feat/w2" and why == "", f"{tip} {notes} {why}")
            tip, notes, why = stack_target(w, "W-24", "stub")
            check("PR stack: two open PRs on branches that do not contain each other wait", tip == "" and "do not contain each other" in why and "feat/w3" in why, why)
            check("PR stack: a merged-into-target or closed PR gives nothing to stack on", stack_target(w, "W-22", "stub") == ("", [], "") and stack_target(w, "W-23", "stub") == ("", [], ""))
            os.environ["ASD_PROFILE"] = ""
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--blockers", "W-20", "--base", "stub"], capture_output=True, text=True)
            check("PR flag off: --blockers keeps the wait on an open PR (exit 4), no stack line", out.returncode == 4 and "PR-101: built, not merged (feat/w1)" in out.stdout and "stack:" not in out.stdout, out.stdout)
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--blockers", "W-22", "--base", "stub"], capture_output=True, text=True)
            check("PR flag off: a PR merged into the target is met (exit 0)", out.returncode == 0 and "PR-103: met" in out.stdout, out.stdout)
            os.environ["ASD_PROFILE"] = prof_bw
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--blockers", "W-21", "--base", "stub"], capture_output=True, text=True)
            check("PR CLI: --blockers stacks on the chain's top head (exit 0)", out.returncode == 0 and out.stdout.strip().endswith("stack: feat/w2"), out.stdout)
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--blockers", "W-24", "--base", "stub"], capture_output=True, text=True)
            check("PR CLI: --blockers waits (exit 4, stack: none) on two branches", out.returncode == 4 and "stack: none" in out.stdout, out.stdout)
            out = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", w, "--blockers", "W-23", "--base", "stub"], capture_output=True, text=True)
            check("PR CLI: a closed PR exits 4 and says `closed, not merged`", out.returncode == 4 and "PR-104: closed, not merged" in out.stdout, out.stdout)
            check("PR contract base: a /plan cuts from the stack branch", contract_base(w, "W-21", "origin/stub") == "origin/feat/w2", contract_base(w, "W-21", "origin/stub"))
            check("PR contract base: nothing to stack on keeps the fork", contract_base(w, "W-22", "origin/stub") == "origin/stub")
            check("common_tip: one branch, and unrelated ones", common_tip(w, ["feat/w1"]) == "feat/w1" and common_tip(w, ["feat/w1", "feat/w3"]) == "" and common_tip(w, []) == "")
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    print("FAILED: " + ", ".join(fails) if fails else "all ok")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
