#!/usr/bin/env python3
"""The repository profile: one file that switches the pipeline's features on and off for one repository.

    repo_profile.py show     [--root R]          the effective profile as JSON (defaults + the profile file)
    repo_profile.py get KEY  [--root R]          one value by dotted key (`features.adr`), JSON-encoded
    repo_profile.py where    [--root R]          the profile file in force, or `defaults` when none
    repo_profile.py check    [--root R | --file F]  validate; exit 1 and one line per problem
    repo_profile.py summary  [--root R]          the lines a session reads at its start (empty when no file)
    repo_profile.py --selftest

A command, a hook, a script and the dashboard all read the profile through this module (Python) or
`shared/profile.ts` (bun); both apply the same rules, so a manual session and a runner session behave the
same way. Spec: references/formats/repo-profile.md.

Where the profile comes from, first hit wins:
  1. `ASD_PROFILE` — a path to a profile file.
  2. `<main checkout>/.agentic/profile.json` — a repository that keeps its profile beside its code.
  3. `~/.agentic/profiles/<repo>.json` — a profile kept on this machine only (`ASD_PROFILES_DIR` replaces the
     directory). `<repo>` is the main checkout's directory name, so every worktree of the repo reads the same file.
The file is deep-merged over `config/profile-defaults.json`, which is the pipeline's behaviour without a profile.
An unknown key or a bad value is an error, never a silent default: a profile that says "strip the contract
docs" and is ignored ships the docs. Importable: `load(root) -> dict`, `get(root, key)`, `feature(root, name)`.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
import sys
import tempfile

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULTS_FILE = os.path.join(PLUGIN_ROOT, "config", "profile-defaults.json")

LANGUAGES = ("rust", "python", "csharp", "typescript")
# `reviewer:<name>` names a question set of the review (`style`, `simplicity`, ...) or a whole pass (`defects`,
# `journey`, `surface`): `review_shards.PASS_LENSES` holds both, and its selftest holds this list to it.
ROLES = ("orchestrator", "plan", "implementer", "unit-test-author", "integration-test-author", "reviewer",
         "reviewer:plan", "reviewer:style", "reviewer:architecture", "reviewer:simplicity", "reviewer:performance",
         "reviewer:correctness", "reviewer:security", "reviewer:tests", "reviewer:ux",
         "reviewer:defects", "reviewer:design", "reviewer:surface",
         "reviewer:journey", "reviewer:reuse", "reviewer:whole", "document-drafter")

# Every key a profile may set, with its check. A dict value is a nested section; a tuple is an enum;
# a type is an isinstance check; a callable returns an error text or None.

def _NULL_STR(v):
    return None if v is None or isinstance(v, str) else "is a string or null"


def _flows(v):
    if v is None:
        return None
    if not isinstance(v, dict) or set(v) - {"stub", "kanban", "branched_work"} or not all(isinstance(x, bool) for x in v.values()):
        return "is null or {\"stub\": bool, \"kanban\": bool, \"branched_work\": bool}"
    if not (v.get("stub") or v.get("kanban")):
        return "turns both flows off; one must stay on"
    return None


def _languages(v):
    if v == "auto":
        return None
    if isinstance(v, list) and v and all(x in LANGUAGES for x in v):
        return None
    return f"is \"auto\" or a non-empty list of {', '.join(LANGUAGES)}"


def _str_list(v):
    return None if isinstance(v, list) and all(isinstance(x, str) and x for x in v) else "is a list of strings"


def _str_list_or_empty(v):
    return None if isinstance(v, list) and all(isinstance(x, str) and x for x in v) else "is a list of non-empty strings"


def _positive_int(v):
    return None if isinstance(v, int) and not isinstance(v, bool) and v > 0 else "is a positive integer"


def _positive_int_or_null(v):
    return None if v is None or _positive_int(v) is None else "is a positive integer or null"


def _positive_number(v):
    return None if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else "is a positive number"


def _viewports(v):
    if not isinstance(v, list) or not v:
        return "is a non-empty list of {\"name\": str, \"width\": int, \"height\": int}"
    names = set()
    for item in v:
        if (not isinstance(item, dict) or set(item) != {"name", "width", "height"}
                or not isinstance(item["name"], str) or not item["name"]
                or _positive_int(item["width"]) or _positive_int(item["height"])):
            return "is a non-empty list of {\"name\": str, \"width\": int, \"height\": int}"
        if item["name"] in names:
            return f"names viewport {item['name']!r} twice"
        names.add(item["name"])
    return None


def _waivers(v):
    ok = isinstance(v, list) and all(isinstance(x, dict) and set(x) == {"match", "reason"} and all(isinstance(x[k], str) and x[k].strip() for k in x) for x in v)
    return None if ok else "is a list of {\"match\": str, \"reason\": str} (both non-empty)"


def _text_patterns(v):
    """Plain strings, or `/.../` regular expressions."""
    if _str_list_or_empty(v):
        return _str_list_or_empty(v)
    for x in v:
        if len(x) > 2 and x.startswith("/") and x.endswith("/"):
            try:
                re.compile(x[1:-1])
            except re.error as err:
                return f"has a /pattern/ that is not a regular expression ({err})"
    return None


def _css_selectors(v):
    ok = _str_list_or_empty(v) is None and not any("{" in x or "}" in x for x in v)
    return None if ok else "is a list of CSS selectors (non-empty, no braces)"


def _str_map(v):
    ok = isinstance(v, dict) and all(k and isinstance(x, str) for k, x in v.items())
    return None if ok else "is a map of non-empty names to strings"


def _layer_rules(v):
    ok = isinstance(v, list) and all(
        isinstance(x, dict) and set(x) == {"paths", "forbid", "rule"} and all(isinstance(x[k], str) and x[k].strip() for k in x)
        for x in v)
    if ok:
        for x in v:
            try:
                re.compile(x["forbid"])
            except re.error as err:
                return f"has a `forbid` that is not a regular expression ({err})"
        return None
    return "is a list of {\"paths\": glob, \"forbid\": regex, \"rule\": str} (all non-empty)"


def _regex_or_null(v):
    if v is None:
        return None
    try:
        re.compile(v)
    except (re.error, TypeError):
        return "is null or a regular expression"
    return None


def _judged(v):
    ok = isinstance(v, list) and all(isinstance(x, dict) and set(x) == {"family", "reason"} and all(isinstance(x[k], str) and x[k].strip() for k in x) for x in v)
    return None if ok else "is a list of {\"family\": str, \"reason\": str} (both non-empty)"


def _attach(v):
    if v in ("pr-inline", "ticket-links"):
        return None
    if isinstance(v, str) and v.startswith("commit:") and v[7:].strip("/") and ".." not in v[7:].split("/"):
        return None
    return "is \"pr-inline\", \"ticket-links\" or \"commit:<directory in the repository>\""


def _standards(v):
    if not isinstance(v, dict):
        return "is an object of role -> list of paths"
    for role, paths in v.items():
        if role not in ROLES:
            return f"names role {role!r}; roles are {', '.join(ROLES)}"
        if _str_list(paths):
            return f"[{role!r}] is not a list of paths"
    return None


PACKS_DIR = os.path.join(PLUGIN_ROOT, "skills", "standards", "packs")


def pack_names() -> list[str]:
    """The technology packs the plugin ships: skills/standards/packs/<name>.md, README.md excluded."""
    try:
        return sorted(f[:-3] for f in os.listdir(PACKS_DIR) if f.endswith(".md") and f != "README.md")
    except OSError:
        return []


def _pack_list(v):
    if _str_list(v):
        return "is a list of pack names"
    unknown = [x for x in v if x not in pack_names()]
    return f"names unknown pack(s) {', '.join(unknown)}; packs are {', '.join(pack_names())}" if unknown else None


def _pack_override(v):
    if not isinstance(v, dict):
        return "is an object of pack -> list of repository files"
    unknown = [k for k in v if k not in pack_names()]
    if unknown:
        return f"names unknown pack(s) {', '.join(unknown)}; packs are {', '.join(pack_names())}"
    for k, paths in v.items():
        if _str_list(paths) or not paths:
            return f"[{k!r}] is not a non-empty list of paths"
    return None


SCHEMA = {
    "version": (1,),
    "languages": _languages,
    "branches": {"base": str, "release": _NULL_STR},
    "contract_docs": ("persistent", "strip_before_push"),
    "features": {k: bool for k in ("adr", "visual_review", "architecture_diagrams", "learned_rules",
                                   "product_model", "time_logging", "deferred", "product_summary", "proofs",
                                   "stress_test", "closeout_review")},
    "tests": {"round_scope": ("affected", "full"), "full_suite": ("once", "every_round"), "flake_loop": ("off", "final_head")},
    "gates": {"autofix": _NULL_STR},
    "adr": {"format": ("asd", "envoy-bin-adr"), "dir": str},
    "product_model": {"path": str},
    "tracker": {"kind": ("jira", "linear", "none"), "via": ("api", "mcp"), "require_issue": bool, "team": _NULL_STR,
                "token_file": _NULL_STR},
    "nav": {"structural": bool, "contract": ("everywhere", "surface", "off"), "enforce": ("redirect", "surface", "off"),
            "subagents": ("off", "trial", "on")},
    "delivery": {
        "flows": _flows,
        "stub": {"branch": str, "target": str, "verify": ("stack-suite", "proofs", "ci"),
                 "unbatched": ("shared", "own")},
        "kanban": {"target": str, "verify": ("ci", "proofs")},
        "merge_method": ("merge", "squash", "rebase"),
        "tests_pr": ("stacked", "inline"),
        "evidence": ("log", "signed"),
        "host": ("github", "bitbucket"),
        "token_file": _NULL_STR,
        "token_var": _NULL_STR,
    },
    "worktree": {"create": _NULL_STR, "create_package": _NULL_STR, "remove": _NULL_STR},
    "commits": {"subject": ("key-prefix", "conventional")},
    "guardrails": {"blocked_commands": _str_list},
    "proofs": {
        "stack": {"up": _NULL_STR, "url": _NULL_STR, "down": _NULL_STR, "ready_timeout": _positive_int, "register": _NULL_STR,
                  "seed_source": _NULL_STR, "allowed_dumps": _str_list_or_empty, "seed_paths": _str_list_or_empty,
                  "reset": _NULL_STR},
        "login": _NULL_STR,
        "integration_tests": _NULL_STR,
        "gui": {"paths": _str_list_or_empty, "viewports": _viewports, "playwright_from": str},
        "data_check": ("block", "warn"),
        "waived_page_errors": _waivers,
        "forbid_text": _text_patterns,
        "hide_selectors": _css_selectors,
        "pin_storage": _str_map,
        "pin_cookies": _str_map,
        "attach": _attach,
        "vrt": {"local_check": _NULL_STR, "ci_check": _NULL_STR, "comment_marker": _NULL_STR},
    },
    "standards": _standards,
    "packs": {"enable": _pack_list, "disable": _pack_list, "override": _pack_override},
    "glossary": _NULL_STR,
    "repo_skills": ("load", "off"),
    "mcp_servers_off": _str_list_or_empty,
    "command_runs": ("session", "runner"),
    "knowledge": _NULL_STR,
    "closeout_review": {"command": _NULL_STR},
    "contract_lint": {"tag_shape": _regex_or_null, "layer_rules": _layer_rules},
    "plan": {"max_test_ratio": _positive_number, "split_lines": _positive_int_or_null},
    "review": {"frame_reviewers": _str_list, "depth": ("standard", "deep"), "shard_lines": _positive_int, "shard_files": _positive_int,
               "function_lines": _positive_int, "judged": _judged},
    "auto_work": {"mode": ("full", "handoff"), "plan_blocked": bool, "followups": ("auto", "approve")},
}


# Maps a profile replaces whole, never merged key by key: their keys are data (roles, pack names).
REPLACED_WHOLE = ("standards", "override")


class ProfileError(ValueError):
    pass


def _check(value, spec, path: str, out: list) -> None:
    if isinstance(spec, dict):
        if not isinstance(value, dict):
            out.append(f"{path or 'profile'}: is not an object")
            return
        for k, v in value.items():
            key = f"{path}.{k}" if path else k
            if k.startswith("$") or k == "comment":
                continue
            if k not in spec:
                out.append(f"{key}: unknown key (known: {', '.join(spec)})")
                continue
            _check(v, spec[k], key, out)
    elif isinstance(spec, tuple):
        if value not in spec:
            out.append(f"{path}: {value!r} is not one of {', '.join(repr(s) for s in spec)}")
    elif isinstance(spec, type):
        if not isinstance(value, spec):
            out.append(f"{path}: {value!r} has the wrong type")
    elif callable(spec):
        err = spec(value)
        if err:
            out.append(f"{path}: {err}")


def validate(profile: dict) -> list[str]:
    out: list[str] = []
    _check(profile, SCHEMA, "", out)
    if out:
        return out
    if profile.get("features", {}).get("closeout_review") and not profile.get("closeout_review", {}).get("command"):
        out.append("features.closeout_review: is true, but closeout_review.command names no command")
    tracker = profile.get("tracker", {})
    kind = tracker.get("kind")
    for name in profile.get("mcp_servers_off", []):
        if name.startswith("plugin:"):
            out.append(f"mcp_servers_off: {name!r} is a plugin's own server; the pipeline needs those")
        elif tracker.get("via") == "mcp" and kind != "none" and kind in name.lower():
            out.append(f"mcp_servers_off: {name!r} is the tracker's server (tracker.via is mcp, tracker.kind is {kind})")
    packs = profile.get("packs", {})
    both = sorted(set(packs.get("enable", [])) & set(packs.get("disable", [])))
    if both:
        out.append(f"packs: {', '.join(both)} is both enabled and disabled")
    return out


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if k.startswith("$") or k == "comment":
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in REPLACED_WHOLE:
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def defaults() -> dict:
    with open(DEFAULTS_FILE, encoding="utf-8") as f:
        return json.load(f)


def main_checkout(root: str) -> str:
    """The main checkout of `root`; a worktree resolves to the repository it belongs to."""
    root = os.path.realpath(root)
    try:
        p = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                           capture_output=True, text=True, timeout=20)
        common = p.stdout.strip()
        if p.returncode == 0 and os.path.basename(common) == ".git":
            return os.path.dirname(common)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return root


def profiles_dir() -> str:
    return os.environ.get("ASD_PROFILES_DIR") or os.path.expanduser("~/.agentic/profiles")


def where(root: str) -> str | None:
    """The profile file in force for `root`, or None when the defaults apply."""
    env = os.environ.get("ASD_PROFILE")
    if env:
        return env
    main = main_checkout(root)
    for path in (os.path.join(main, ".agentic", "profile.json"),
                 os.path.join(profiles_dir(), os.path.basename(main) + ".json")):
        if os.path.isfile(path):
            return path
    return None


def read_file(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        raise ProfileError(f"{path}: cannot read ({e.strerror})") from e
    except ValueError as e:
        raise ProfileError(f"{path}: not valid JSON ({e})") from e
    if not isinstance(data, dict):
        raise ProfileError(f"{path}: the profile is not a JSON object")
    return data


def _stamp(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


# The code this process runs: a runner lives for days, and a plugin update in that time can add a profile key. The
# defaults file is read from disk at each call; the schema is not, so the two would disagree.
_SELF = os.path.abspath(__file__)
_BOOT = (_stamp(_SELF), _stamp(DEFAULTS_FILE))
_fresh_cache: dict = {}


def _stale() -> bool:
    boot_self, boot_defaults = _BOOT
    now_self, now_defaults = _stamp(_SELF), _stamp(DEFAULTS_FILE)
    return (now_self is not None and now_self != boot_self) or (now_defaults is not None and now_defaults != boot_defaults)


def _load_fresh(root: str, path: str | None) -> dict | None:
    """The profile as the code on disk reads it, from a new interpreter; None when that cannot answer."""
    key = (root, path, _stamp(path) if path else None, _stamp(_SELF), _stamp(DEFAULTS_FILE),
           os.environ.get("ASD_PROFILE"), os.environ.get("ASD_PROFILES_DIR"))
    if key in _fresh_cache:
        return copy.deepcopy(_fresh_cache[key])
    try:
        p = subprocess.run([sys.executable, _SELF, "show", "--root", root], capture_output=True, encoding="utf-8",
                           errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode == 1 and p.stderr.startswith("profile error: "):
        raise ProfileError(p.stderr[len("profile error: "):].strip())
    try:
        prof = json.loads(p.stdout) if p.returncode == 0 else None
    except ValueError:
        return None
    if not isinstance(prof, dict):
        return None
    _fresh_cache.clear()
    _fresh_cache[key] = prof
    return copy.deepcopy(prof)


def load(root: str = ".") -> dict:
    """The effective profile of `root`. Raises ProfileError on a file that does not validate.
    A process that started before a plugin update asks a new interpreter, so a key the update added is known."""
    path = where(root)
    if _stale():
        fresh = _load_fresh(root, path)
        if fresh is not None:
            return fresh
    base = defaults()
    if not path:
        return base
    merged = _merge(base, read_file(path))
    problems = validate(merged)
    if problems:
        raise ProfileError(f"{path}: " + "; ".join(problems))
    return merged


def get(root: str, key: str):
    node = load(root)
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(key)
        node = node[part]
    return node


def feature(root: str, name: str) -> bool:
    return bool(load(root)["features"].get(name, False))


def glossary_file(root: str, profile: dict) -> tuple[str | None, str | None]:
    """(the glossary file of ROOT, a warning). Both None without a `glossary` key; a key that names no file under
    ROOT gives the warning alone. A missing glossary is never an error."""
    rel = profile.get("glossary")
    if not rel:
        return None, None
    path = rel if os.path.isabs(rel) else os.path.join(root, rel)
    if os.path.isfile(path):
        return path, None
    return None, f"repo profile key `glossary` names {rel}, which does not exist under {root}"


def path_warnings(root: str, profile: dict) -> list[str]:
    """What the profile names and the checkout holding ROOT lacks, for the session start and `check`."""
    try:
        p = subprocess.run(["git", "-C", root, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=20)
        top = p.stdout.strip() if p.returncode == 0 and p.stdout.strip() else root
    except (OSError, subprocess.TimeoutExpired):
        top = root
    warning = glossary_file(top, profile)[1]
    return [f"{warning}; fix or remove the key in the profile"] if warning else []


def summary(root: str) -> str:
    """What a session in this repository reads first: only what differs from the defaults. Empty without a file."""
    path = where(root)
    if not path:
        return ""
    prof, base = load(root), defaults()
    lines = [f"## Repository profile ({path})", "",
             "The agentic-software-development pipeline reads this profile in every session, runner or manual. "
             "A switch below overrides any phase text that assumes the default; a step a switch turns off is "
             "recorded `skipped — disabled by repo profile (<key>)`, never run. Full profile: "
             "`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/repo_profile.py show`.", ""]

    def walk(node, ref, prefix):
        for k, v in node.items():
            key = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict) and isinstance(ref.get(k), dict) and k not in REPLACED_WHOLE:
                walk(v, ref[k], key)
            elif v != ref.get(k):
                lines.append(f"- `{key}`: {json.dumps(v)}")

    walk(prof, base, "")
    if len(lines) == 4:
        lines.append("- (no setting differs from the defaults)")
    for warning in path_warnings(root, prof):
        lines += ["", f"**WARNING:** {warning}. Tell the user."]
    if prof.get("delivery", {}).get("host") == "bitbucket":
        lines += ["", "**The git host is Bitbucket, and `gh` does not work here.** Wherever a phase text or command says "
                  "`gh pr …` or `gh run …`, run the same arguments through "
                  "`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/git_host.py` (`… git_host.py pr create --draft --title T --body B`); "
                  "CI is Bitbucket Pipelines, a run id is a pipeline's build number. What Bitbucket cannot do "
                  "(`gh api`, `gh stack`, `pr reopen`, `pr merge --auto`) is refused with `not supported on bitbucket`: "
                  "report that line, never work around it. The scripts (`wait_ci.py`, `merge_dossier.py`, …) already "
                  "go through it."]
    return "\n".join(lines) + "\n"


def _selftest_stale(td: str, check) -> None:
    """A process older than the code on disk reads the profile through a new interpreter (see `load`)."""
    import importlib.util
    import shutil
    import types

    code = os.path.join(td, "stale", "scripts", "repo_profile.py")
    dflt = os.path.join(td, "stale", "config", "profile-defaults.json")
    os.makedirs(os.path.dirname(code))
    os.makedirs(os.path.dirname(dflt))
    shutil.copyfile(os.path.abspath(__file__), code)
    shutil.copyfile(DEFAULTS_FILE, dflt)
    spec = importlib.util.spec_from_file_location("repo_profile_old", code)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)  # the in-memory copy: the code and the schema as they are now
    good_code = open(code, encoding="utf-8").read().replace("SCHEMA = {\n", 'SCHEMA = {\n    "zz_new": str,\n', 1)
    new_defaults = {**old.defaults(), "zz_new": "d"}
    root, prof = os.path.join(td, "stale-root"), os.path.join(td, "stale-profile.json")
    os.makedirs(root)
    clock = [1_000_000_000]
    spawned: list = []
    real = subprocess

    def put(path: str, text: str) -> None:
        # Distinct stamps without sleeping: the file stamp is the only clock this rule reads.
        clock[0] += 1
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.utime(path, ns=(clock[0] * 10**9, clock[0] * 10**9))

    def fake_run(cmd, *a, **kw):
        if cmd[0] == sys.executable:
            spawned.append(cmd)
            if fake_run.mode == "oserror":
                raise OSError("no interpreter")
        return real.run(cmd, *a, **kw)

    fake_run.mode = "run"
    old.subprocess = types.SimpleNamespace(run=fake_run, TimeoutExpired=real.TimeoutExpired)
    saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR")}
    os.environ["ASD_PROFILE"] = prof
    try:
        put(prof, json.dumps({"features": {"adr": False}}))
        got = old.load(root)
        check("stale: a process whose files did not change starts no interpreter",
              not spawned and got["features"]["adr"] is False and "zz_new" not in got)
        put(code, good_code)
        put(dflt, json.dumps(new_defaults))
        check("stale: today's code refuses the new default key",
              any("zz_new: unknown key" in e for e in old.validate(old._merge(old.defaults(), {"features": {"adr": False}}))))
        got = old.load(root)
        check("stale: the key the update added is known, the profile's own value kept",
              len(spawned) == 1 and got["zz_new"] == "d" and got["features"]["adr"] is False)
        put(prof, json.dumps({"zz_new": "mine"}))
        check("stale: the profile file sets the new key", old.load(root)["zz_new"] == "mine")
        check("stale: the profile is a copy the caller may change",
              old.load(root).setdefault("scratch", 1) == 1 and "scratch" not in old.load(root))
        n = len(spawned)
        old.load(root)
        old.load(root)
        check("stale: the kept result is used while nothing changed", len(spawned) == n)
        put(prof, json.dumps({"zz_new": "other"}))
        check("stale: the kept result is dropped when the profile file changes",
              old.load(root)["zz_new"] == "other" and len(spawned) == n + 1)
        put(prof, json.dumps({"zz_new": 5}))
        try:
            old.load(root)
            check("stale: a profile invalid by the code on disk is refused", False)
        except old.ProfileError as e:
            check("stale: the refusal is the new interpreter's own", "zz_new" in str(e) and "wrong type" in str(e)
                  and "unknown key" not in str(e))
        put(prof, json.dumps({"features": {"adr": False}}))
        fake_run.mode = "oserror"
        put(code, good_code + "\n")
        try:
            old.load(root)
            check("stale: no interpreter, the in-process error stands", False)
        except old.ProfileError as e:
            check("stale: no interpreter, the in-process error stands", "zz_new: unknown key" in str(e))
        fake_run.mode = "run"
        put(code, "def broken(:\n")
        try:
            old.load(root)
            check("stale: an interpreter that fails, the in-process error stands", False)
        except old.ProfileError as e:
            check("stale: an interpreter that fails, the in-process error stands", "zz_new: unknown key" in str(e))
        os.environ.pop("ASD_PROFILE")
        os.environ["ASD_PROFILES_DIR"] = os.path.join(td, "none")
        check("stale: an interpreter that fails, no profile file: the defaults", old.load(root) == old.defaults())
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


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
            repo = os.path.join(td, "myrepo")
            os.makedirs(repo)
            subprocess.run(["git", "init", "-q", repo], check=True)
            check("defaults validate", validate(defaults()) == [])
            check("no file: defaults, where is None", load(repo) == defaults() and where(repo) is None)
            check("no file: summary is empty", summary(repo) == "")
            os.makedirs(profiles_dir())
            home = os.path.join(profiles_dir(), "myrepo.json")
            with open(home, "w") as f:
                json.dump({"contract_docs": "strip_before_push", "features": {"visual_review": False},
                           "tracker": {"kind": "linear", "team": "ENG"}, "comment": "local profile"}, f)
            p = load(repo)
            check("machine profile is found by repo name", where(repo) == home)
            check("deep merge keeps sibling defaults", p["features"]["adr"] is True and p["features"]["visual_review"] is False)
            check("tracker merged", p["tracker"] == {"kind": "linear", "via": "api", "require_issue": False, "team": "ENG", "token_file": None})
            check("feature()", feature(repo, "visual_review") is False and feature(repo, "adr") is True)
            check("proofs default: off, two viewports, inline PR images, block",
                  p["features"]["proofs"] is False and [v["width"] for v in p["proofs"]["gui"]["viewports"]] == [1440, 390]
                  and p["proofs"]["attach"] == "pr-inline" and p["proofs"]["data_check"] == "block")
            check("a proofs profile validates", validate(_merge(defaults(), {
                "features": {"proofs": True},
                "proofs": {"stack": {"up": "make up", "url": "make url", "allowed_dumps": ["demo"]},
                           "login": "make login", "integration_tests": "make itest {tests}",
                           "gui": {"paths": ["web/**/*.tsx"], "playwright_from": "web"},
                           "data_check": "warn", "attach": "commit:docs/proofs",
                           "vrt": {"local_check": "make vrt-tags", "ci_check": "VRT", "comment_marker": "<!-- vrt -->"}}})) == [])
            check("the capture's UI keys validate and default to empty",
                  validate(_merge(defaults(), {"proofs": {"hide_selectors": ["#chat-pill"], "pin_storage": {"a": "1"},
                                                          "pin_cookies": {"sidebar_state": "false"}}})) == []
                  and [defaults()["proofs"][k] for k in ("hide_selectors", "pin_storage", "pin_cookies")] == [[], {}, {}])
            for mode in ("pr-inline", "ticket-links"):
                check(f"proofs.attach {mode} validates", validate(_merge(defaults(), {"proofs": {"attach": mode}})) == [])
            check("nav.enforce redirect is valid with nav.contract surface or off",
                  all(validate(_merge(defaults(), {"nav": {"contract": c, "enforce": "redirect"}})) == [] for c in ("surface", "off")))
            check("nav.subagents defaults to off", defaults()["nav"]["subagents"] == "off")
            check("nav.subagents off, trial and on validate",
                  all(validate(_merge(defaults(), {"nav": {"subagents": v}})) == [] for v in ("off", "trial", "on")))
            check("nav.subagents rejects another value", validate(_merge(defaults(), {"nav": {"subagents": "half"}})) != [])
            check("get() dotted", get(repo, "tracker.kind") == "linear")
            check("tests defaults: affected rounds, one full suite, no flake loop",
                  defaults().get("tests") == {"round_scope": "affected", "full_suite": "once", "flake_loop": "off"})
            check("the old test behaviour is reachable", validate(_merge(defaults(), {
                "tests": {"round_scope": "full", "full_suite": "every_round", "flake_loop": "final_head"}})) == [])
            check("new switches default off", feature(repo, "stress_test") is False
                  and feature(repo, "closeout_review") is False and get(repo, "glossary") is None
                  and get(repo, "packs") == {"enable": [], "disable": [], "override": {}})
            check("every shipped pack has a name", bool(pack_names()) and "README" not in pack_names())
            some = pack_names()[:2]
            if len(some) == 2:
                merged = _merge(defaults(), {"packs": {"disable": [some[0]], "override": {some[1]: ["A.md"]}},
                                             "glossary": "GLOSSARY.md", "features": {"closeout_review": True},
                                             "closeout_review": {"command": "other-cli review"}})
                check("packs, glossary and closeout validate", validate(merged) == [])
                check("packs merge keeps enable", merged["packs"]["enable"] == [] and merged["packs"]["disable"] == [some[0]])
                again = _merge(merged, {"packs": {"override": {some[0]: ["B.md"]}}})
                check("packs.override is replaced whole", again["packs"]["override"] == {some[0]: ["B.md"]})
                check("a pack enabled and disabled is refused",
                      any("both enabled and disabled" in e for e in validate(
                          _merge(defaults(), {"packs": {"enable": [some[0]], "disable": [some[0]]}}))))
            check("mcp_servers_off defaults to an empty list", defaults()["mcp_servers_off"] == [])
            check("a good mcp_servers_off list validates", validate(_merge(defaults(), {"mcp_servers_off": ["meetings", "notes"]})) == [])
            check("the tracker's server is allowed off when the tracker is not read through MCP",
                  validate(_merge(defaults(), {"tracker": {"kind": "linear", "via": "api"}, "mcp_servers_off": ["linear-server"]})) == []
                  and validate(_merge(defaults(), {"tracker": {"kind": "none", "via": "mcp"}, "mcp_servers_off": ["notes"]})) == [])
            s = summary(repo)
            check("summary lists only the differences", "`contract_docs`" in s and "`features.visual_review`" in s
                  and "`features.adr`" not in s)
            subprocess.run(["git", "-C", repo, "commit", "-q", "--allow-empty", "-m", "x"], check=True,
                           env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                                "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"})
            wt = os.path.join(td, "elsewhere", "wt")
            subprocess.run(["git", "-C", repo, "worktree", "add", "-q", wt], check=True)
            check("a worktree reads its main repo's profile", where(wt) == home)
            os.makedirs(os.path.join(repo, ".agentic"))
            inrepo = os.path.join(repo, ".agentic", "profile.json")
            with open(inrepo, "w") as f:
                json.dump({"features": {"adr": False}}, f)
            check("in-repo file wins over the machine file", os.path.realpath(where(wt) or "") == os.path.realpath(inrepo) and feature(wt, "adr") is False)
            with open(inrepo, "w") as f:
                json.dump({"featurs": {"adr": False}}, f)
            try:
                load(repo)
                check("unknown key is refused", False)
            except ProfileError as e:
                check("unknown key is named", "featurs" in str(e))
            for bad_doc, frag in ((
                    {"contract_docs": "maybe"}, "contract_docs"), ({"features": {"adr": "yes"}}, "features.adr"),
                    ({"delivery": {"flows": {"stub": False, "kanban": False}}}, "both flows off"),
                    ({"delivery": {"flows": {"stub": True, "branched_work": "yes"}}}, "delivery.flows"),
                    ({"standards": {"wizard": ["x.md"]}}, "wizard"), ({"languages": ["cobol"]}, "languages"),
                    ({"tracker": {"kind": "trello"}}, "tracker.kind"),
                    ({"tracker": {"via": "rest"}}, "tracker.via"),
                    ({"packs": {"enable": ["no-such-pack"]}}, "no-such-pack"),
                    ({"packs": {"override": {"no-such-pack": ["x.md"]}}}, "no-such-pack"),
                    ({"features": {"closeout_review": True}}, "closeout_review.command"),
                    ({"auto_work": {"mode": "half"}}, "auto_work.mode"),
                    ({"tests": {"round_scope": "some"}}, "tests.round_scope: 'some'"),
                    ({"tests": {"full_suite": "never"}}, "tests.full_suite: 'never'"),
                    ({"tests": {"flake_loop": True}}, "tests.flake_loop: True"),
                    ({"gates": {"autofix": 3}}, "gates.autofix"),
                    ({"gates": {"format": "x"}}, "gates.format"),
                    ({"auto_work": {"plan_blocked": "yes"}}, "auto_work.plan_blocked"),
                    ({"auto_work": {"followups": "ask"}}, "auto_work.followups"),
                    ({"glossary": 3}, "glossary"),
                    ({"delivery": {"tests_pr": "separate"}}, "delivery.tests_pr"),
                    ({"plan": {"max_test_ratio": 0}}, "plan.max_test_ratio"),
                    ({"contract_lint": {"layer_rules": [{"paths": "a", "forbid": "(", "rule": "r"}]}}, "contract_lint.layer_rules"),
                    ({"contract_lint": {"tag_shape": "("}}, "contract_lint.tag_shape"),
                    ({"plan": {"max_test_ratio": "1.5"}}, "plan.max_test_ratio"),
                    ({"plan": {"split_lines": 0}}, "plan.split_lines"),
                    ({"review": {"frame_reviewers": "alice"}}, "review.frame_reviewers"),
                    ({"review": {"depth": "thorough"}}, "review.depth"),
                    ({"knowledge": ["docs"]}, "knowledge"),
                    ({"mcp_servers_off": "meetings"}, "mcp_servers_off"),
                    ({"mcp_servers_off": ["meetings", 3]}, "mcp_servers_off"),
                    ({"mcp_servers_off": [""]}, "mcp_servers_off"),
                    ({"mcp_servers_off": ["plugin:nav:nav"]}, "plugin's own server"),
                    ({"tracker": {"kind": "linear", "via": "mcp"}, "mcp_servers_off": ["Linear-Server"]}, "tracker's server"),
                    ({"proofs": {"data_check": "maybe"}}, "proofs.data_check"),
                    ({"proofs": {"attach": "commit:../x"}}, "proofs.attach"),
                    ({"proofs": {"attach": "pr-links"}}, "proofs.attach"),
                    ({"proofs": {"gui": {"viewports": [{"name": "d", "width": 0, "height": 9}]}}}, "proofs.gui.viewports"),
                    ({"proofs": {"stack": {"ready_timeout": True}}}, "proofs.stack.ready_timeout"),
                    ({"proofs": {"stack": {"register": 5}}}, "proofs.stack.register"),
                    ({"proofs": {"stack": {"reset": 5}}}, "proofs.stack.reset"),
                    ({"proofs": {"waived_page_errors": [{"match": "x"}]}}, "proofs.waived_page_errors"),
                    ({"proofs": {"stack": {"allowed_dumps": "demo-dump"}}}, "proofs.stack.allowed_dumps"),
                    ({"proofs": {"forbid_text": ["/(/"]}}, "proofs.forbid_text"),
                    ({"proofs": {"hide_selectors": ["a { b"]}}, "proofs.hide_selectors"),
                    ({"proofs": {"pin_storage": {"sidebar": False}}}, "proofs.pin_storage"),
                    ({"proofs": {"pin_cookies": ["sidebar_state"]}}, "proofs.pin_cookies"),
                    ({"proofs": {"stack": {"seed_paths": "seed/*"}}}, "proofs.stack.seed_paths")):
                with open(inrepo, "w") as f:
                    json.dump(bad_doc, f)
                try:
                    load(repo)
                    check(f"refused: {bad_doc}", False)
                except ProfileError as e:
                    check(f"refusal names {frag}", frag in str(e))
            with open(inrepo, "w") as f:
                f.write("{nope")
            try:
                load(repo)
                check("bad JSON is refused", False)
            except ProfileError as e:
                check("bad JSON names the file", inrepo in str(e))
            with open(inrepo, "w") as f:
                json.dump({"contract_docs_lint_allow": ["envoy/restrict-comments"]}, f)
            try:
                load(repo)
                check("contract_docs_lint_allow (retired: lint is deferred) is refused", False)
            except ProfileError as e:
                check("the retired key's refusal names it", "contract_docs_lint_allow" in str(e))
            os.environ["ASD_PROFILE"] = home
            check("ASD_PROFILE wins", where(repo) == home)
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "get", "contract_docs", "--root", repo],
                               capture_output=True, text=True, env=os.environ)
            check("CLI get prints JSON", r.returncode == 0 and json.loads(r.stdout) == "strip_before_push")
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "check", "--file", inrepo],
                               capture_output=True, text=True, env=os.environ)
            check("CLI check on bad file exits 1", r.returncode == 1)
            os.environ.pop("ASD_PROFILE", None)
            with open(inrepo, "w") as f:
                json.dump({"tests": {"flake_loop": "final_head"}}, f)
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "show", "--root", repo],
                               capture_output=True, text=True, env=os.environ)
            check("CLI show prints the tests keys, the set one over the defaults", r.returncode == 0 and
                  json.loads(r.stdout).get("tests") == {"round_scope": "affected", "full_suite": "once", "flake_loop": "final_head"})
            check("summary names a changed tests key", "`tests.flake_loop`" in summary(repo))
            with open(inrepo, "w") as f:
                json.dump({"auto_work": {"followups": "approve"}}, f)
            check("auto_work.followups: approve loads over the default auto",
                  load(repo)["auto_work"]["followups"] == "approve" and defaults()["auto_work"]["followups"] == "auto")
            with open(inrepo, "w") as f:
                json.dump({"glossary": "docs/GLOSSARY.md"}, f)
            warned = summary(repo)
            check("summary: a missing glossary is a warning naming key and path",
                  "WARNING" in warned and "`glossary`" in warned and "docs/GLOSSARY.md" in warned)
            cli = [sys.executable, os.path.abspath(__file__), "check", "--root", repo]
            r = subprocess.run(cli, capture_output=True, text=True, env=os.environ)
            check("CLI check: a missing glossary warns and passes",
                  r.returncode == 0 and "warning:" in r.stdout and "docs/GLOSSARY.md" in r.stdout)
            os.makedirs(os.path.join(repo, "docs"))
            with open(os.path.join(repo, "docs", "GLOSSARY.md"), "w") as f:
                f.write("# Glossary\n")
            os.makedirs(os.path.join(repo, "src"))
            check("summary: a glossary that exists is not warned about, from a subdirectory too",
                  "WARNING" not in summary(repo) and path_warnings(os.path.join(repo, "src"), load(repo)) == [])
            _selftest_stale(td, check)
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
    ap.add_argument("action", nargs="?", choices=("show", "get", "where", "check", "summary"))
    ap.add_argument("key", nargs="?")
    ap.add_argument("--root", default=".")
    ap.add_argument("--file", help="check: validate this file instead of the one in force")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.action:
        ap.error("an action is required")
    try:
        if a.action == "where":
            print(where(a.root) or "defaults")
        elif a.action == "check":
            path = a.file or where(a.root)
            if not path:
                print("ok: no profile file, the defaults apply")
                return 0
            merged = _merge(defaults(), read_file(path))
            problems = validate(merged)
            for p in problems:
                print(f"{path}: {p}")
            if problems:
                return 1
            for warning in path_warnings(os.path.abspath(a.root), merged):
                print(f"warning: {path}: {warning}")
            print(f"ok: {path}")
        elif a.action == "show":
            print(json.dumps(load(a.root), indent=2))
        elif a.action == "summary":
            sys.stdout.write(summary(a.root))
        elif a.action == "get":
            if not a.key:
                ap.error("get needs a KEY")
            print(json.dumps(get(a.root, a.key)))
    except ProfileError as e:
        print(f"profile error: {e}", file=sys.stderr)
        return 1
    except KeyError as e:
        print(f"no such key: {e.args[0]}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
