#!/usr/bin/env python3
"""Which delivery flows a repository has switched on: `stub`, `kanban`, or both.

    delivery_flows.py --repo NAME [--root R]       print {"stub": bool, "kanban": bool}
    delivery_flows.py --root R --source            print `profile` or `file`: who decides for this repository
    delivery_flows.py --set stub|kanban on|off --repo NAME [--root R]
    delivery_flows.py --selftest

**The repository profile wins.** When `--root` is given and the repository profile sets `delivery.flows`
(references/formats/repo-profile.md), that value is the answer and `--set` is refused: the profile file is the one
place to change it. `delivery.flows: null` (the default) keeps the settings file below.

The settings file is `~/.agentic/delivery-flows.json` (`ASD_DELIVERY_FLOWS` replaces the path):
`{"<repo dir name>": {"stub": true, "kanban": false}}`. A missing repo or key is stub on, kanban off; both off
is invalid and reads as stub on. `--root R` derives the name from the repository's main checkout (a worktree
resolves to its main repo's name). `--set` refuses to turn the last flow off, writes atomically (tmp + rename) and
only creates an entry for the repo being toggled. Importable: `flows_of(repo) -> dict`, `flows_for(root) -> dict`
(profile first), `profile_flows(root) -> dict | None`.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile

FLOWS = ("stub", "kanban")
DEFAULT = {"stub": True, "kanban": False}


def settings_path() -> str:
    return os.environ.get("ASD_DELIVERY_FLOWS") or os.path.expanduser("~/.agentic/delivery-flows.json")


def load() -> dict:
    try:
        with open(settings_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def flows_of(repo: str) -> dict:
    """The {stub, kanban} switches of one repo name; defaults fill gaps, both off reads as stub on."""
    entry = load().get(repo)
    entry = entry if isinstance(entry, dict) else {}
    out = {k: entry[k] if isinstance(entry.get(k), bool) else DEFAULT[k] for k in FLOWS}
    return out if any(out.values()) else dict(DEFAULT)


def profile_flows(root: str) -> dict | None:
    """The repository profile's `delivery.flows`, or None when it leaves the choice to the settings file.
    A profile that does not load raises repo_profile.ProfileError: never a silent fallback."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import branches
    return branches.profile_flows(root)


def branches_kanban_target(root: str) -> str:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import branches
    return branches.kanban_target(root)


def flows_for(root: str) -> dict:
    """The flows of the repository at ROOT: the profile's when it sets them, else the settings file's."""
    p = profile_flows(root)
    return p if p is not None else flows_of(repo_name(root))


def repo_name(root: str) -> str:
    """Basename of the main checkout of `root` (a worktree resolves to its main repository)."""
    root = os.path.realpath(root)
    try:
        p = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                           capture_output=True, text=True, timeout=20)
        common = p.stdout.strip()
        if p.returncode == 0 and os.path.basename(common) == ".git":
            return os.path.basename(os.path.dirname(common))
    except (OSError, subprocess.TimeoutExpired):
        pass
    return os.path.basename(root)


def set_flow(repo: str, flow: str, on: bool) -> dict:
    """Switch one flow; refuses (ValueError) to leave both off. Atomic write."""
    cur = flows_of(repo)
    new = {**cur, flow: on}
    if not any(new.values()):
        raise ValueError(f"{repo}: refusing to turn {flow} off, it is the last flow on")
    data = load()
    data[repo] = new
    path = settings_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".delivery-flows.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return new


def selftest() -> int:
    bad: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        os.environ["ASD_DELIVERY_FLOWS"] = os.path.join(td, "sub", "flows.json")

        def check(name: str, ok: bool) -> None:
            if not ok:
                bad.append(name)

        check("missing file: stub on, kanban off", flows_of("r") == {"stub": True, "kanban": False})
        check("reading creates no file", not os.path.exists(settings_path()))
        check("kanban on keeps stub on", set_flow("r", "kanban", True) == {"stub": True, "kanban": True})
        check("stub off leaves kanban only", set_flow("r", "stub", False) == {"stub": False, "kanban": True})
        try:
            set_flow("r", "kanban", False)
            check("last flow off is refused", False)
        except ValueError:
            pass
        check("refusal left the file alone", flows_of("r") == {"stub": False, "kanban": True})
        check("other repos untouched, no entry written", flows_of("o") == DEFAULT and list(load()) == ["r"])
        with open(settings_path(), "w") as f:
            json.dump({"x": {"stub": False, "kanban": False}, "y": {"kanban": True}, "z": "junk"}, f)
        check("both off reads as stub on", flows_of("x") == DEFAULT)
        check("missing key defaults", flows_of("y") == {"stub": True, "kanban": True})
        check("junk entry defaults", flows_of("z") == DEFAULT)
        with open(settings_path(), "w") as f:
            f.write("{not json")
        check("corrupt file defaults", flows_of("r") == DEFAULT)
        check("no tmp files left", not [n for n in os.listdir(os.path.dirname(settings_path())) if n.startswith(".")])
        check("repo_name of a plain dir is its basename", repo_name(td) == os.path.basename(os.path.realpath(td)))
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "--repo", "r"], capture_output=True, text=True,
                           env=os.environ)
        check("CLI prints json", r.returncode == 0 and json.loads(r.stdout) == DEFAULT)
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "--set", "stub", "off", "--repo", "q"],
                           capture_output=True, text=True, env=os.environ)
        check("CLI refuses last flow off, exit 1", r.returncode == 1)
        # The repository profile's delivery.flows wins over the file; null keeps the file.
        os.environ["ASD_PROFILES_DIR"] = os.path.join(td, "profiles")
        os.environ.pop("ASD_PROFILE", None)
        os.makedirs(os.environ["ASD_PROFILES_DIR"])
        envoy = os.path.join(td, "envoy")
        subprocess.run(["git", "init", "-q", "-b", "main", envoy], check=True)
        with open(settings_path(), "w") as f:
            json.dump({"envoy": {"stub": True, "kanban": False}}, f)
        check("no profile: the file decides", flows_for(envoy) == {"stub": True, "kanban": False})
        with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
            json.dump({"delivery": {"flows": {"stub": True, "kanban": True}}}, f)
        check("profile flows win over the file", flows_for(envoy) == {"stub": True, "kanban": True})
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", envoy, "--source"], capture_output=True, text=True, env=os.environ)
        check("CLI --source says profile", r.stdout.strip() == "profile")
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", envoy, "--set", "kanban", "off"], capture_output=True, text=True, env=os.environ)
        check("CLI --set is refused when the profile decides, the file is untouched",
              r.returncode == 1 and "profile" in r.stderr and flows_of("envoy") == {"stub": True, "kanban": False})
        with open(os.path.join(td, "profiles", "envoy.json"), "w") as f:
            json.dump({"delivery": {"flows": None}}, f)
        check("flows null keeps the file", flows_for(envoy) == {"stub": True, "kanban": False})
    for b in bad:
        print(f"FAIL  {b}")
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", help="repository directory name")
    ap.add_argument("--root", help="repository root; the name is derived from it when --repo is absent")
    ap.add_argument("--set", nargs=2, metavar=("FLOW", "on|off"))
    ap.add_argument("--source", action="store_true", help="print profile or file: who decides for --root")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    repo = a.repo or (repo_name(a.root) if a.root else None)
    if not repo:
        ap.error("--repo or --root is required")
    try:
        fixed = profile_flows(a.root) if a.root else None
    except Exception as e:   # repo_profile.ProfileError: the profile is broken, say so
        print(f"profile error: {e}", file=sys.stderr)
        return 2
    if a.source:
        print("profile" if fixed is not None else "file")
        return 0
    if fixed is not None:
        if a.set:
            print(f"refused: {repo}: the repository profile sets delivery.flows; change it there", file=sys.stderr)
            return 1
        print(json.dumps(fixed))
        return 0
    if a.set:
        flow, state = a.set
        if flow not in FLOWS or state not in ("on", "off"):
            ap.error("--set takes stub|kanban on|off")
        try:
            print(json.dumps(set_flow(repo, flow, state == "on")))
        except ValueError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 1
        return 0
    print(json.dumps(flows_of(repo)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
