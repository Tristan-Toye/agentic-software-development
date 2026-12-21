#!/usr/bin/env python3
"""The branches and the delivery method of one repository, read from its repository profile.

    branches.py show          [--root R]               every value below, as JSON
    branches.py get NAME      [--root R]               one value: base, release, stub-pattern, stub-prefix,
                                                       stub-target, stub-verify, kanban-target, kanban-verify
    branches.py batch-branch  [--root R] [--name N] [--date D]   the batch branch for a new batch
    branches.py is-batch BRANCH [--root R]             exit 0 when BRANCH is a batch branch, else 1
    branches.py flows         [--root R]               the profile's delivery flows, or `null`
    branches.py --selftest

Every script that names the base branch, the release branch, the batch (stub) branch or a delivery target asks
this module, so a repository without a profile file keeps today's names (`development`, `production`,
`stub/<date>`, the VM stack suite) and a repository with one (`main`, no release branch, `feature/<name>`,
proofs) needs no code change. The values come from `repo_profile.load` (keys `branches.*`, `delivery.*`);
this module never looks for the profile file itself. Spec: references/formats/repo-profile.md.

The batch branch pattern holds `<date>` (today, `YYYY-MM-DD`) and/or `<name>` (the batch name; without one, it is
`batch-<date>`). The text before the first `<` is the prefix: a batch branch is one that starts with it and
matches the rest of the pattern. Importable: `base(root)`, `release(root)`, `stub_pattern(root)`,
`stub_prefix(root)`, `batch_branch(root, name=None, date=None)`, `is_batch(root, branch)`, `stub_target(root)`,
`stub_unbatched(root)`, `dossier_batch(root, dossier, fm)`, `stub_verify(root)`, `kanban_target(root)`, `kanban_verify(root)`, `profile_flows(root)`.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import repo_profile  # noqa: E402

_cache: dict[str, tuple[tuple, dict]] = {}


def _profile(root: str) -> dict:
    """The effective profile, cached per root while the profile file is unchanged. Raises ProfileError."""
    key = os.path.realpath(root or ".")
    path = repo_profile.where(key)
    try:
        stamp = (path, os.stat(path).st_mtime_ns if path else 0, os.environ.get("ASD_PROFILE"))
    except OSError:
        stamp = (path, -1, os.environ.get("ASD_PROFILE"))
    hit = _cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    prof = repo_profile.load(key)
    _cache[key] = (stamp, prof)
    return prof


def base(root: str = ".") -> str:
    return _profile(root)["branches"]["base"]


def release(root: str = ".") -> str | None:
    return _profile(root)["branches"]["release"]


def stub_pattern(root: str = ".") -> str:
    return _profile(root)["delivery"]["stub"]["branch"]


def stub_prefix(root: str = ".") -> str:
    p = stub_pattern(root)
    return p.split("<", 1)[0]


def stub_branch_ok(root: str, branch: str) -> bool:
    """A branch /stub may integrate: stub/<name>, release/<name>, or the profile's stub prefix plus a plain name
    (feature/<name> where delivery.stub.branch is feature/<name>); the dashboard's stub control holds the same rule."""
    if re.fullmatch(r"(?:stub|release)/[\w.-]+", branch):
        return True
    try:
        pre = stub_prefix(root)
    except Exception:  # no profile, or one without delivery.stub: only the two fixed prefixes
        return False
    return bool(pre) and branch.startswith(pre) and re.fullmatch(r"[\w.-]+", branch[len(pre):]) is not None


def stub_target(root: str = ".") -> str:
    return _profile(root)["delivery"]["stub"]["target"]


def stub_unbatched(root: str = ".") -> str:
    """`delivery.stub.unbatched`: `shared` (a dossier with no `batch:` uses the shared dated batch) or `own` (its own batch)."""
    return _profile(root)["delivery"]["stub"]["unbatched"]


def stub_verify(root: str = ".") -> str:
    return _profile(root)["delivery"]["stub"]["verify"]


def auto_work_mode(root: str = ".") -> str:
    """`auto_work.mode`: `full` (the whole cycle, the scripted stub merge) or `handoff` (stops at the stub's PR for the owner to merge)."""
    return _profile(root)["auto_work"]["mode"]


def auto_work_plan_blocked(root: str = ".") -> bool:
    """`auto_work.plan_blocked`: automatic work plans the tracker tickets a built dossier's `blocks:` names (default true)."""
    return bool(_profile(root)["auto_work"]["plan_blocked"])


def auto_work_followups(root: str = ".") -> str:
    """`auto_work.followups`: `auto` (a follow-up dossier is planned as soon as it is logged) or `approve` (the owner approves each one first)."""
    return _profile(root)["auto_work"]["followups"]


def kanban_target(root: str = ".") -> str:
    return _profile(root)["delivery"]["kanban"]["target"]


def kanban_verify(root: str = ".") -> str:
    return _profile(root)["delivery"]["kanban"]["verify"]


def profile_flows(root: str = ".") -> dict | None:
    """The profile's `delivery.flows` ({stub, kanban}, a missing key is off) or None: the dashboard switch decides."""
    f = _profile(root)["delivery"]["flows"]
    return None if f is None else {"stub": f.get("stub") is True, "kanban": f.get("kanban") is True}


def branched_work(root: str = ".") -> bool:
    """`delivery.flows.branched_work: true`: the branched-work flow. A dossier builds as soon as everything it needs sits on ONE
    branch (a done blocker's PR head, or the branch its blockers merged into) and its PR goes into that branch; a batch whose
    integration PR is open is joined; every PR is merged by a human (no eager, docs, queue or stub auto-merge); /stub starts
    when every PR into the feature branch is merged and nothing of the batch is left to build, verifies first and opens the
    integration PR at its end. False for a profile that leaves the flows to the dashboard (null), or does not load."""
    try:
        f = _profile(root)["delivery"]["flows"]
    except Exception:
        return False
    return bool(f and f.get("branched_work") is True)


_DATE = r"\d{4}-\d{2}-\d{2}(?:-\d+)?"
_NAME = r"[\w.-]+"


def pattern_re(pattern: str) -> re.Pattern:
    """The regex of a batch branch pattern: `<date>` is a date with an optional `-N` suffix, `<name>` a slug."""
    out, pos = "", 0
    for m in re.finditer(r"<(date|name)>", pattern):
        out += re.escape(pattern[pos:m.start()]) + f"(?P<{m.group(1)}>{_DATE if m.group(1) == 'date' else _NAME})"
        pos = m.end()
    return re.compile("^" + out + re.escape(pattern[pos:]) + "$")


def is_batch(root: str, branch: str) -> bool:
    return bool(pattern_re(stub_pattern(root)).match(branch or ""))


def batch_slug(root: str, branch: str) -> str:
    """The part of a batch branch after its prefix (`2026-11-18` of `stub/2026-11-18`), or "" for another branch."""
    return branch[len(stub_prefix(root)):] if is_batch(root, branch) else ""


def batch_branch(root: str = ".", name: str | None = None, date: str | None = None) -> str:
    """The batch branch for a new batch: the pattern with `<date>` and `<name>` filled in."""
    date = date or datetime.date.today().isoformat()
    name = re.sub(r"[^\w.-]+", "-", name).strip("-") if name else f"batch-{date}"
    return stub_pattern(root).replace("<date>", date).replace("<name>", name)


def dossier_path(root: str, dossier: str) -> str | None:
    """The file of a dossier: `dossier` is its path, or its id (`W-001`, found in `.discovery/dossiers/`)."""
    if dossier.endswith(".md"):
        return dossier
    d = os.path.join(root, ".discovery", "dossiers")
    try:
        names = sorted(n for n in os.listdir(d) if re.match(re.escape(dossier) + r"(-.*)?\.md$", n, re.I))
    except OSError:
        return None
    return os.path.join(d, names[0]) if names else None


def own_batch(file_name: str) -> str:
    """The batch of a dossier on its own, from its file name: the slug after the id
    (`W-001-organization-specific-impact-types.md` is `organization-specific-impact-types`), "" when it has none."""
    stem = os.path.basename(file_name)
    stem = stem[:-3] if stem.endswith(".md") else stem
    m = re.match(r"^[A-Za-z]+-\d+-(.+)$", stem)
    return re.sub(r"[^a-z0-9]+", "-", m.group(1).lower()).strip("-") if m else ""


def dossier_batch(root: str, dossier: str | None, fm: str | None = None) -> str:
    """The one reader of a dossier's batch: the name of the batch whose branch it is built on and merged into, or "" for
    the shared unnamed batch. `dossier` is its id or file path, `fm` its front matter text (read from the file when None).
    `batch: X` names it; without one, `delivery.stub.unbatched: own` makes its own batch of it (`own_batch`). "" when the
    pattern has no `<name>`: one accepting branch at a time. An invalid `batch:` name counts as none."""
    if not dossier:
        return ""
    try:
        if "<name>" not in stub_pattern(root):
            return ""
        own = stub_unbatched(root) == "own"
    except Exception:   # a profile that does not load is reported by the command that reads it
        return ""
    path = dossier_path(root, dossier)
    if fm is None:
        try:
            text = open(path, encoding="utf-8").read() if path else ""
        except OSError:
            text = ""
        m = re.match(r"---\n(.*?)\n---", text, re.S)
        fm = m.group(1) if m else ""
    m = re.search(r"(?m)^batch:[ \t]*([^\s#]+)", fm or "")
    name = m.group(1).strip("'\"") if m else ""
    if name and name != "null" and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        return name
    if m and name and name != "null":   # a written but invalid name is no batch, never the dossier's own
        return ""
    return own_batch(path or dossier) if own else ""


def show(root: str = ".") -> dict:
    return {"base": base(root), "release": release(root), "stub-pattern": stub_pattern(root),
            "stub-prefix": stub_prefix(root), "stub-target": stub_target(root), "stub-verify": stub_verify(root),
            "kanban-target": kanban_target(root), "kanban-verify": kanban_verify(root), "flows": profile_flows(root)}


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            bad.append(name)

    saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR")}
    try:
        with tempfile.TemporaryDirectory() as td:
            os.environ.pop("ASD_PROFILE", None)
            os.environ["ASD_PROFILES_DIR"] = os.path.join(td, "profiles")
            repo = os.path.join(td, "harness")
            subprocess.run(["git", "init", "-q", "-b", "development", repo], check=True)
            check("no profile: development / production", base(repo) == "development" and release(repo) == "production")
            check("no profile: stub/<date> into development, stack suite, kanban by CI",
                  stub_pattern(repo) == "stub/<date>" and stub_prefix(repo) == "stub/" and stub_target(repo) == "development"
                  and stub_verify(repo) == "stack-suite" and kanban_target(repo) == "development" and kanban_verify(repo) == "ci")
            check("no profile: flows come from the dashboard file", profile_flows(repo) is None)
            check("no profile: batch branch is stub/<today>", batch_branch(repo, date="2026-11-18") == "stub/2026-11-18"
                  and batch_branch(repo).startswith("stub/" + datetime.date.today().isoformat()[:4]))
            check("is_batch: dated stubs, a same-day suffix; not development, not a feature",
                  is_batch(repo, "stub/2026-11-18") and is_batch(repo, "stub/2026-11-18-2") and not is_batch(repo, "development")
                  and not is_batch(repo, "stub/x") and not is_batch(repo, "feat/W-1-x"))
            check("batch_slug", batch_slug(repo, "stub/2026-11-18-2") == "2026-11-18-2" and batch_slug(repo, "feat/x") == "")
            envoy = os.path.join(td, "envoy")
            subprocess.run(["git", "init", "-q", "-b", "main", envoy], check=True)
            os.makedirs(os.path.join(td, "profiles"))
            with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
                json.dump({"branches": {"base": "main", "release": None},
                           "delivery": {"flows": {"stub": True, "kanban": True},
                                        "stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs"},
                                        "kanban": {"target": "main", "verify": "proofs"}}}, f)
            check("main-only: base main, no release", base(envoy) == "main" and release(envoy) is None)
            check("main-only: feature/<name> into main by proofs",
                  stub_prefix(envoy) == "feature/" and stub_target(envoy) == "main" and stub_verify(envoy) == "proofs"
                  and kanban_verify(envoy) == "proofs")
            check("main-only: flows from the profile", profile_flows(envoy) == {"stub": True, "kanban": True})
            check("main-only: a named batch", batch_branch(envoy, "Billing export!") == "feature/Billing-export"
                  and batch_branch(envoy, date="2026-12-01") == "feature/batch-2026-12-01")
            check("main-only: is_batch", is_batch(envoy, "feature/billing") and not is_batch(envoy, "stub/2026-11-18")
                  and not is_batch(envoy, "main"))
            fmx = "id: W-001\nstatus: ready\n"
            check("unbatched shared (default): a dossier with no batch has none; `batch:` wins",
                  stub_unbatched(envoy) == "shared" and dossier_batch(envoy, "W-001-org-impact.md", fmx) == ""
                  and dossier_batch(envoy, "W-001-org-impact.md", fmx + "batch: rfq-last-mile  # parent\n") == "rfq-last-mile")
            with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
                json.dump({"branches": {"base": "main", "release": None},
                           "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs", "unbatched": "own"}}}, f)
            check("unbatched own: the slug of the file name is the batch, `batch:` still wins",
                  stub_unbatched(envoy) == "own"
                  and dossier_batch(envoy, ".discovery/dossiers/W-001-organization-specific-impact-types.md", fmx) == "organization-specific-impact-types"
                  and batch_branch(envoy, dossier_batch(envoy, "W-001-organization-specific-impact-types.md", fmx)) == "feature/organization-specific-impact-types"
                  and dossier_batch(envoy, "W-001-x.md", fmx + "batch: rfq-last-mile\n") == "rfq-last-mile"
                  and dossier_batch(envoy, "W-001-x.md", fmx + "batch: Bad_Name\n") == "" and dossier_batch(envoy, "W-001.md", fmx) == "")
            check("unbatched own: a pattern without <name> has no batches", dossier_batch(repo, "W-001-x.md", fmx) == "")
            check("the other repo is untouched", base(repo) == "development")
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "get", "stub-verify", "--root", envoy],
                               capture_output=True, text=True)
            check("CLI get", r.returncode == 0 and r.stdout.strip() == "proofs")
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "is-batch", "feature/x", "--root", repo],
                               capture_output=True, text=True)
            check("CLI is-batch exits 1 for a non-batch", r.returncode == 1)
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "batch-branch", "--root", envoy, "--name", "q4"],
                               capture_output=True, text=True)
            check("CLI batch-branch", r.stdout.strip() == "feature/q4")
            with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
                json.dump({"delivery": {"stub": {"verify": "vm"}}}, f)
            try:
                stub_verify(envoy)
                check("a bad verify method is refused", False)
            except repo_profile.ProfileError as e:
                check("the refusal names the key", "delivery.stub.verify" in str(e))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    for b in bad:
        print(f"FAIL  {b}")
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", nargs="?", choices=("show", "get", "batch-branch", "is-batch", "flows"))
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--root", default=".")
    ap.add_argument("--name")
    ap.add_argument("--date")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.action:
        ap.error("an action is required")
    try:
        if a.action == "show":
            print(json.dumps(show(a.root), indent=2))
        elif a.action == "get":
            vals = show(a.root)
            if a.arg not in vals:
                ap.error("get takes one of " + ", ".join(vals))
            v = vals[a.arg]
            print(v if isinstance(v, str) else json.dumps(v))
        elif a.action == "batch-branch":
            print(batch_branch(a.root, a.name, a.date))
        elif a.action == "is-batch":
            return 0 if is_batch(a.root, a.arg or "") else 1
        elif a.action == "flows":
            print(json.dumps(profile_flows(a.root)))
    except repo_profile.ProfileError as e:
        print(f"profile error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
