#!/usr/bin/env python3
"""Lint one fan-out wave in one call: every payload, every path gate, the wave-level checks.

Before a wave the orchestrator ran `check_payload.py` once per payload and
`check_permission_maps.py` once per test author — each a separate model step,
each paying the whole context again, and each fix round paying them all a
second time. This script runs the same checks, unchanged, in one process and
prints only what needs a decision: every DEFECT and WARNING, one verdict per
spawn, and the build-log line.

The checks themselves are not reimplemented here. Every verdict comes from the
script that owns the rule, so a rule changes in one place.

# The wave manifest

One line per spawn, `key=value` fields separated by spaces; `#` starts a
comment:

    kind=implementer payload=/abs/X/.agent-staging/payloads/P1.md
    kind=unit-test-author payload=/abs/.../UT1.md test-paths=tests/a_test.rs read-paths=tests/b_test.rs
    kind=integration-test-author payload=/abs/.../IT1.md test-paths=tests/f1.rs,tests/f2.rs expected-lines=300 flows=2 live-dossier=/abs/live.md

Keys: `kind` and `payload` (required); `allow-path` (repeatable, comma
list); `test-paths`, `read-paths`, `expected-lines`, `flows` (test authors;
they select the `check_permission_maps.py` gate). `live-dossier` (the
integration author).

# Usage

    prepare_wave.py MANIFEST --host claude --root X --plugin-root P
        [--lint-only] [--log LIVE_DOSSIER]
    prepare_wave.py MANIFEST --host claude --root X --plugin-root P --emit-args
    prepare_wave.py --selftest

`--log` appends `PAYLOAD-LINT:` to the dossier's `## Build log` through
`dossier_edit.py`, so the dossier never has to be opened for it.

`--lint-only` is accepted and changes nothing: lint and gate is the only mode.
It stays so a fix round re-runs the same command. It is the one door for
re-checking a payload; there is no reason to run `check_payload.py` alone.

A lint failure reports everything at once: each payload's defects as found,
then one FIX LIST over the whole wave, every defect with the exact command or
edit that cures it (a missing sentinel is cured by `--seal`, which goes LAST
because any later edit unseals the payload), so one correction round settles
the wave.

Every payload that passes lint has its sha256 recorded in
`<root>/.agent-staging/wave.hashes`, one `<sha256>  <payload path>` line per payload, replaced on each lint. A spawn
can prove it ships the linted bytes by comparing `sha256sum` of the payload with
that line: a payload edited after its lint no longer matches it. Every hash is
the full 64 hex characters: copy it whole into a spawn or a ledger line, never
shortened with an ellipsis or typed from memory (a truncated hash is refused as
an integrity failure).

`PAYLOAD-LINT` counts the defects fixed since the wave was first linted: each
run records its defect count in `<root>/.agent-staging/wave.lint`, and a
clean run reports their sum.

Wave-level checks a single payload cannot show (`wave_findings`): two implementers in one
worktree are a DEFECT (LRN-0081); test authors sharing a tree with no sibling sentence, or payloads
whose `SHARED_IDIOM` texts differ, are WARNINGs (LRN-0040, LRN-0018).

# The workflow arguments (--emit-args)

`--emit-args` lints the manifest and prints one JSON line,
`{"count": N, "labels": [...], "items": [...], "notes": [...], "sum": "..."}`: the items
of the `args` of `phase4-wave.js`, or of `phase7-review.js` for `kind=reviewer` rows. The workflow runs it itself when
its `args` are `{manifest, root, pluginRoot}`, and checks `sum` (`<length>:<fnv1a32>` over the items as JSON with
sorted keys and no spaces) against what it received. MANIFEST may also be a `.json` args file
(`compose_payloads.py --crs --out`). Errors come as `{"items": [], "sum": "", "error": "..."}`.

A manifest names only what is launched now. It is refused with the wave-level defects of the lint (two implementers
owning one path or one worktree), and when two rows name one payload, label, package or owned path, or one lens and
shard.

Every item value comes from the payload, its file and git. Optional manifest keys override one: `label`, `root`,
`branch`, `base`, `owned`, `contract-files`, `shard`, `rest`, `file-gates`; and add one: `preexisting`,
`orchestrator-paths`, `base-root` (a wave item; a review item always carries `--root` as its base).
`live-dossier` on a reviewer row is its `dossier`. A `proof` reviewer row is left out: it is spawned beside the call.

Exit codes: 0 every spawn passed; 1 a defect or a gate refusal; 2 unusable
input.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import types
from typing import Any

TEST_AUTHORS = ("unit-test-author", "integration-test-author")
KEYS = {"kind", "payload", "allow-path", "test-paths", "read-paths", "expected-lines", "flows", "live-dossier",
        # read by --emit-args only
        "label", "root", "branch", "base", "owned", "contract-files", "shard", "rest", "file-gates",
        "preexisting", "orchestrator-paths", "base-root"}
PLUGIN = "agentic-software-development:"
OWNED_FIELD = {"implementer": "OWNED_PATHS", "stub-materialiser": "OWNED_PATHS", "unit-test-author": "TEST_PATHS",
               "integration-test-author": "TEST_PATHS", "document-drafter": "TARGET_PATHS"}


def parse_manifest(text: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        row: dict[str, str] = {"line": str(number)}
        for token in shlex.split(line):
            key, sep, value = token.partition("=")
            if not sep or key not in KEYS:
                raise ValueError(f"manifest line {number}: unknown field {token!r}")
            row[key] = f"{row[key]},{value}" if key == "allow-path" and key in row else value
        if "kind" not in row or "payload" not in row:
            raise ValueError(f"manifest line {number}: kind= and payload= are required")
        rows.append(row)
    if not rows:
        raise ValueError("the manifest names no spawn")
    return rows


def run(cmd: list[str]) -> tuple[int, list[str]]:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return proc.returncode, (proc.stdout + proc.stderr).splitlines()


def findings(lines: list[str]) -> list[str]:
    """The lines a decision needs: defects, warnings, refusals, notes."""
    keep = ("DEFECT", "WARNING", "REFUSED", "FAIL", "NOTE", "ERROR", "error:")
    return [l.strip() for l in lines if l.strip().startswith(keep) or " DEFECT " in l]


def lint_row(row: dict[str, str], args: argparse.Namespace) -> tuple[bool, list[str]]:
    scripts = os.path.join(args.plugin_root, "scripts")
    out: list[str] = []
    cmd = [sys.executable, os.path.join(scripts, "check_payload.py"), row["payload"],
           "--kind", row["kind"], "--host", args.host, "--worktree", args.root]
    for path in filter(None, row.get("allow-path", "").split(",")):
        cmd += ["--allow-path", path]
    if row.get("live-dossier"):
        cmd += ["--live-dossier", row["live-dossier"]]
    rc, lines = run(cmd)
    out += findings(lines) or ([] if rc == 0 else lines[-3:])
    ok = rc == 0

    if row["kind"] in TEST_AUTHORS and (row.get("test-paths") or row.get("read-paths")):
        agent_dir = "sub-agents"
        gate = [sys.executable, os.path.join(scripts, "check_permission_maps.py"),
                "--agent", os.path.join(args.plugin_root, agent_dir, row["kind"] + ".md"),
                "--host", args.host, "--root", args.root,
                "--test-paths", row.get("test-paths", "")]
        for key in ("read-paths", "expected-lines", "flows"):
            if row.get(key):
                gate += ["--" + key, row[key]]
        rc, lines = run(gate)
        out += findings(lines) or ([] if rc == 0 else lines[-3:])
        ok = ok and rc == 0
    return ok, out


def payload_field(text: str, name: str) -> str:
    """The first token of an inline field, or the block of a `NAME: |` field, joined by newlines."""
    match = re.search(r"^%s:[ \t]*(.*)$" % name, text, re.M)
    if not match:
        return ""
    first = match.group(1).strip()
    if first and first != "|":
        return first
    body = []
    for line in text[match.end():].split("\n")[1:]:
        if re.match(r"^[A-Z][A-Z0-9_-]{2,}(?:\s*\([^)]*\))?:", line):
            break
        body.append(line.rstrip())
    return "\n".join(body).strip()


def owned_entries(text: str, field: str = "OWNED_PATHS") -> list[str]:
    """The entries of a path-list field of a payload: comma or line separated, `#` aid lines dropped, backticks stripped."""
    return [e.strip().strip("`") for line in payload_field(text, field).split("\n")
            if not line.strip().startswith("#") for e in line.split(",") if e.strip() and e.strip() != "|"]


def covers(a: str, b: str) -> bool:
    """One owned path is the other, or a directory holding it."""
    a, b = os.path.normpath(a), os.path.normpath(b)
    return a == b or b.startswith(a.rstrip("/") + os.sep) or a.startswith(b.rstrip("/") + os.sep)


def wave_findings(rows: list[dict[str, str]]) -> tuple[list[str], list[str]]:
    """(defects, warnings) a single payload cannot show, from the wave as a whole.

    LRN-0081: two implementers share a worktree, and with it one index: `git add <path>` stages out of
    a tree another agent is editing, and each commit carries the neighbour's half-finished work. Fix
    implementers (`MODE: fix`) may share one: the phase4-wave workflow runs them one after another.
    LRN-0040: concurrent test authors in one tree can open each other's files, so the payload says
    that sibling test files exist and are not the author's business (a warning: the guarantee is
    informational unless each author has its own worktree).
    LRN-0018: payloads of one wave whose SHARED_IDIOM differ are two idioms for the reviewer to reconcile.
    """
    defects: list[str] = []
    warnings: list[str] = []
    seen: list[tuple[dict[str, str], str]] = []
    for row in rows:
        try:
            with open(row["payload"], encoding="utf-8") as fh:
                seen.append((row, fh.read()))
        except OSError:
            continue
    # #588: no path is owned by two implementers of the wave (a label-valued entry is check_payload.py's).
    owned: list[tuple[str, list[str]]] = []
    for row, text in seen:
        if row["kind"] != "implementer":
            continue
        owned.append((os.path.basename(row["payload"]), owned_entries(text)))
    for i, (a_name, a_paths) in enumerate(owned):
        for b_name, b_paths in owned[i + 1:]:
            clash = sorted({x for x in a_paths for y in b_paths if covers(x, y)}
                           | {y for x in a_paths for y in b_paths if covers(x, y)})
            if clash:
                defects.append("DEFECT   implementers %s and %s both own %s: owned paths are disjoint across a wave; "
                               "drop the path from the package whose `## Work packages` row does not own it"
                               % (a_name, b_name, ", ".join(clash)))
    trees: dict[tuple[str, str], list[str]] = {}
    for row, text in seen:
        tree = payload_field(text, "WORKTREE_DIR").rstrip("/")
        group = "implementer" if row["kind"] == "implementer" else "author" if row["kind"] in TEST_AUTHORS else ""
        if tree and group:
            trees.setdefault((group, tree), []).append(os.path.basename(row["payload"]))
    fixing = {os.path.basename(row["payload"]) for row, text in seen if payload_field(text, "MODE") == "fix"}
    for (group, tree), names in sorted(trees.items()):
        if len(names) < 2:
            continue
        if group == "implementer":
            if not fixing.issuperset(names):
                defects.append("DEFECT   implementers %s share the worktree %s: committing agents never share a "
                               "working tree unless every one of them is MODE: fix; give each its own worktree and "
                               "branch (LRN-0081)" % (", ".join(names), tree))
        elif not all(re.search(r"\bsiblings?\b", text, re.I) for row, text in seen
                     if os.path.basename(row["payload"]) in names):
            warnings.append("WARNING  test authors %s share the worktree %s and a payload does not say that sibling "
                            "test files exist and are not the author's business; give each its own worktree or "
                            "say so in every payload, and record that the authors were not independent (LRN-0040)"
                            % (", ".join(names), tree))
    idioms = {re.sub(r"\s+", " ", payload_field(text, "SHARED_IDIOM")) for _, text in seen}
    idioms.discard("")
    idioms.discard("none")
    if len(idioms) > 1:
        warnings.append("WARNING  %d different SHARED_IDIOM texts in one wave: a shared idiom is byte-identical "
                        "in every payload that shares the concept (LRN-0018)" % len(idioms))
    return defects, warnings


def fix_hint(defect: str, payload: str, plugin_root: str) -> str:
    """The exact cure for a defect when one command or edit is known; "" otherwise."""
    if "PAYLOAD-END" in defect:
        return "run LAST, after every other fix: python3 %s --seal %s" % (
            os.path.join(plugin_root, "scripts", "compose_payloads.py"), payload)
    left = sorted(set(re.findall(r"@@FILL_([A-Z0-9_]+)@@", defect)))
    if left:
        return "replace %s in %s with the real value, or recompose with --set %s='<value>'" % (
            ", ".join("@@FILL_%s@@" % x for x in left), payload, left[0])
    near = re.search(r"did you mean ([A-Z0-9_, ]+)\?", defect)
    if near:
        return "rename the field to %s in %s" % (near.group(1).strip(), payload)
    return ""


def fix_list(failures: list[tuple[str, list[str]]], plugin_root: str) -> list[str]:
    """One block naming every defect of every failed payload, the seal steps last."""
    items: list[tuple[int, str]] = []
    for payload, defects in failures:
        name = os.path.basename(payload)
        for defect in defects:
            text = re.sub(r"^(DEFECT|REFUSED|FAIL|ERROR|error:)\s*", "", defect).strip()
            hint = fix_hint(text, payload, plugin_root)
            line = "%s: %s" % (name, text)
            if hint and hint not in text:
                line += "\n          FIX: " + hint
            items.append((1 if "PAYLOAD-END" in text else 0, line))
    items.sort(key=lambda it: it[0])
    out = ["FIX LIST — %d defect(s) across %d payload(s); fix them all, then re-run once:" % (len(items), len(failures))]
    out += ["  %d. %s" % (i, line) for i, (_, line) in enumerate(items, 1)]
    return out


def ledger_path(root: str) -> str:
    return os.path.join(root, ".agent-staging", "wave.lint")


def defects_fixed(root: str, defects_now: int) -> int:
    path = ledger_path(root)
    history: list[int] = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            history = [int(x) for x in fh.read().split() if x.isdigit()]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"{defects_now}\n")
    return sum(history)


def hashes_path(root: str) -> str:
    return os.path.join(root, ".agent-staging", "wave.hashes")


def record_hashes(root: str, payloads: list[str]) -> str:
    """Record sha256 of each linted payload as `<sha256>  <path>`; a re-lint
    replaces that path's line, other paths' lines stay. Returns the file path."""
    path = hashes_path(root)
    entries: dict[str, str] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh.read().splitlines():
                digest, _, name = line.partition("  ")
                if digest and name:
                    entries[name] = digest
    for payload in payloads:
        with open(payload, "rb") as fh:
            entries[payload] = hashlib.sha256(fh.read()).hexdigest()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(f"{digest}  {name}\n" for name, digest in entries.items()))
    return path


def _load(name: str) -> Any:
    """A sibling script as a module."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py"))
    assert spec and spec.loader
    module = sys.modules.get(name)
    if module is None:
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def git(tree: str, *args: str) -> str:
    proc = subprocess.run(["git", "-C", tree, *args], capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def tree_of(path: str) -> str:
    """The checkout holding PATH (the nearest ancestor with a `.git`), spelled as PATH is; "" when none."""
    current = os.path.normpath(path)
    while os.path.dirname(current) != current:
        if os.path.exists(os.path.join(current, ".git")):
            return current
        current = os.path.dirname(current)
    return ""


def base_of(tree: str) -> dict[str, str]:
    head = git(tree, "rev-parse", "HEAD")
    return {"baseRoot": tree, "baseHead": head, "baseBranch": git(tree, "rev-parse", "--abbrev-ref", "HEAD")} if head else {}


def label_of(row: dict[str, str], text: str) -> str:
    last = text.rstrip().rsplit("\n", 1)[-1].split()
    sealed = last[1] if len(last) == 3 and last[0] == "PAYLOAD-END:" else ""
    return row.get("label") or sealed or os.path.splitext(os.path.basename(row["payload"]))[0]


def contract_fields(row: dict[str, str], text: str, root: str, notes: list[str]) -> dict[str, str]:
    """contractHash and contractFiles, both or neither. The files are the `# path:` lines of the CONTRACT block."""
    stamp = payload_field(text, "CONTRACT_HASH").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", stamp):
        return {}
    given = row.get("contract-files")
    if given:
        return {"contractHash": stamp, "contractFiles": given}
    block = _load("payload_hash").resolve_contract_block(text) or ""
    files = list(dict.fromkeys(re.findall(r"^# path: (\S+)[ \t]*$", block, re.M)))
    if files and all(os.path.isfile(os.path.join(root, f)) for f in files):
        return {"contractHash": stamp, "contractFiles": ",".join(files)}
    notes.append(f"{label_of(row, text)}: no contract-hash check (the CONTRACT block names no file under {root}; "
                 "contract-files= names them)")
    return {}


def footprint_of(text: str, root: str) -> list[str]:
    """What compose_payloads.py prints as `footprint:` for a check round, read back from the payload."""
    fields = []
    for name in ("PRIOR_CRS", "ROUND", "SCOPE"):
        value = payload_field(text, name)
        if not value:
            continue
        staged = value.split(" (")[0].strip()
        if "\n" not in value and "/.agent-staging/" in staged and os.path.isfile(staged):
            with open(staged, encoding="utf-8") as fh:
                value = fh.read()
        fields.append(types.SimpleNamespace(name=name, value=value))
    return _load("compose_payloads").check_round_footprint(fields, os.path.abspath(root)) or []


def review_item(row: dict[str, str], text: str, sha: str, root: str) -> dict[str, Any]:
    got = _load("review_shards").payload_pass(text)
    if not got["lens"] or not got["round"]:
        raise ValueError(f"{row['payload']}: a reviewer payload carries LENS and ROUND")
    shard = int(row.get("shard") or got["shard"])
    rest = row.get("rest", "true" if got["rest"] else "") == "true"
    item: dict[str, Any] = {
        "lens": got["lens"],
        "label": row.get("label") or "r%d %s%s%s" % (got["round"], got["lens"], " s%d" % shard if shard else "",
                                                    " rest" if rest else ""),
        "payloadPath": row["payload"], "payloadSha256": sha, "round": got["round"],
        "reportDir": os.path.join(root, ".agent-staging", "reviews"), **base_of(root)}
    if shard:
        item["shard"] = shard
    if rest:
        item["rest"] = True
    if row.get("live-dossier"):
        item["dossier"] = row["live-dossier"]
    footprint = footprint_of(text, root) if got["round"] > 1 else []
    if footprint:
        item["footprint"] = footprint
    return item


def wave_item(row: dict[str, str], text: str, sha: str, root: str, notes: list[str]) -> dict[str, Any]:
    kind = row["kind"]
    owned = row.get("owned", "").split(",") if row.get("owned") else owned_entries(text, OWNED_FIELD[kind]) if kind in OWNED_FIELD else []
    tree = row.get("root") or payload_field(text, "WORKTREE_DIR")
    if not tree and owned and os.path.isabs(owned[0]):
        tree = tree_of(owned[0])
    tree = (tree or root).rstrip("/")
    branch = row.get("branch") or payload_field(text, "BRANCH") or git(tree, "rev-parse", "--abbrev-ref", "HEAD")
    base = row.get("base") or git(tree, "rev-parse", "HEAD")
    if not branch or not base:
        raise ValueError(f"{row['payload']}: {tree} gives no git branch and HEAD; name them with branch= and base=")
    item: dict[str, Any] = {
        "agentType": PLUGIN + kind, "label": label_of(row, text), "payloadPath": row["payload"], "payloadSha256": sha,
        "root": tree, "branch": branch, "base": base, "owned": ",".join(owned), "kind": kind,
        "reportDir": os.path.join(root, ".agent-staging", "reports")}
    contract = contract_fields(row, text, tree, notes)
    item.update(contract)
    if not contract and re.fullmatch(r"[0-9a-fA-F]{64}", payload_field(text, "CONTRACT_HASH")):
        item["warnings"] = ["no-contract-hash-check"]
    if kind == "implementer" and payload_field(text, "MODE") == "fix":
        item["mode"] = "fix"
    gates = row.get("file-gates") or os.path.join(root, ".agent-staging", "file-gates.txt")
    if row.get("file-gates") or os.path.isfile(gates):
        item["fileGates"] = gates
    if row.get("preexisting"):
        item["preexisting"] = row["preexisting"]
    if row.get("orchestrator-paths"):
        item["orchestratorPaths"] = row["orchestrator-paths"]
    if row.get("base-root"):
        item.update(base_of(row["base-root"]))
    return item


def repeated_rows(rows: list[dict[str, str]]) -> list[str]:
    """The rows that would spawn the same work twice: a manifest that was appended to names an earlier launch too."""
    out: list[str] = []
    seen: dict[tuple, str] = {}
    owned: list[tuple[str, str, list[str]]] = []
    for row in rows:
        with open(row["payload"], encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        name = os.path.basename(row["payload"])
        kind = row["kind"]
        keys: list[tuple] = [("payload", os.path.normpath(row["payload"]))]
        if kind == "reviewer":
            got = _load("review_shards").payload_pass(text)
            if got["lens"] == "proof":
                continue
            shard = int(row.get("shard") or got["shard"])
            keys.append(("lens and shard", got["lens"], shard, row.get("rest", "true" if got["rest"] else "") == "true"))
        else:
            keys.append(("label", label_of(row, text)))
            if payload_field(text, "PACKAGE"):
                keys.append(("package", kind, payload_field(text, "PACKAGE")))
            paths = owned_entries(text, OWNED_FIELD[kind]) if kind in OWNED_FIELD else []
            for other, other_kind, others in owned:
                if other_kind == kind and any(covers(a, b) for a in paths for b in others):
                    out.append(f"{other} and {name} own the same path")
            owned.append((name, kind, paths))
        for key in keys:
            if key in seen:
                out.append(f"{seen[key]} and {name} name the same {key[0]}")
            seen.setdefault(key, name)
    return list(dict.fromkeys(out))


def build_items(rows: list[dict[str, str]], root: str) -> tuple[list[dict[str, Any]], list[str]]:
    """(workflow items, notes) for the rows of a manifest."""
    items: list[dict[str, Any]] = []
    notes: list[str] = []
    for row in rows:
        with open(row["payload"], "rb") as fh:
            data = fh.read()
        text = data.decode("utf-8", "replace")
        sha = hashlib.sha256(data).hexdigest()
        if row["kind"] != "reviewer":
            items.append(wave_item(row, text, sha, root, notes))
        elif _load("review_shards").payload_pass(text)["lens"] == "proof":
            notes.append(f"{os.path.basename(row['payload'])}: the proof lens is spawned beside the call, not by it")
        else:
            items.append(review_item(row, text, sha, root))
    return items, notes


def canonical(items: list[dict[str, Any]]) -> str:
    """The text `sum` covers; the workflows rebuild it from the items they received."""
    return json.dumps(items, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def emitted(args: argparse.Namespace) -> tuple[list[dict[str, Any]], list[str]]:
    with open(args.manifest, encoding="utf-8") as fh:
        text = fh.read()
    if text.lstrip()[:1] in ("[", "{"):
        given = json.loads(text)
        items = given.get("items") if isinstance(given, dict) else given
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ValueError("the args file holds no item array")
        for item in items:
            with open(str(item.get("payloadPath", "")), "rb") as fh:
                if hashlib.sha256(fh.read()).hexdigest() != item.get("payloadSha256"):
                    raise ValueError(f"item {item.get('label')}: the payload changed since the args file was written")
        for key in ("label", "payloadPath"):
            values = [str(item.get(key)) for item in items]
            if len(set(values)) != len(values):
                raise ValueError(f"two items of the args file name the same {key}")
        return items, []
    rows = parse_manifest(text)
    for row in rows:
        row["payload"] = os.path.join(args.root, row["payload"])
    defects: list[str] = []
    for row in rows:
        ok, out = lint_row(row, args)
        if not ok:
            defects.append(f"{os.path.basename(row['payload'])}: " + "; ".join(out)[:400])
    if defects:
        raise ValueError("lint failed, run prepare_wave.py for the fix list — " + " | ".join(defects)[:1200])
    wave = [d.replace("DEFECT", "").strip() for d in wave_findings(rows)[0]] + repeated_rows(rows)
    if wave:
        raise ValueError("the manifest names one spawn twice or a wave defect; a manifest holds only what is launched "
                         "now — " + " | ".join(wave)[:1200])
    record_hashes(args.root, [row["payload"] for row in rows])
    return build_items(rows, args.root.rstrip("/"))


def emit_args(args: argparse.Namespace) -> int:
    try:
        items, notes = emitted(args)
    except Exception as err:  # the relaying agent must always get JSON back
        print(json.dumps({"items": [], "sum": "", "error": str(err)}))
        return 2
    print(json.dumps({"count": len(items), "labels": [str(item.get("label")) for item in items], "items": items,
                      "notes": notes, "sum": _load("verify_return").text_sum(canonical(items))},
                     sort_keys=True, ensure_ascii=False, separators=(",", ":")))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("manifest", nargs="?")
    ap.add_argument("--host", choices=("claude",), default="claude")
    ap.add_argument("--root", help="the base worktree X the payload paths resolve against")
    ap.add_argument("--plugin-root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--log", metavar="LIVE_DOSSIER", help="append the build-log lines to this dossier")
    ap.add_argument("--lint-only", action="store_true",
                    help="lint and gate (the only mode; kept so a re-check command stays the same)")
    ap.add_argument("--emit-args", action="store_true", help="lint, then print the workflow args of the manifest as JSON")
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not (args.manifest and args.host and args.root):
        ap.error("MANIFEST, --host and --root are required unless --selftest")
    if args.emit_args:
        return emit_args(args)
    try:
        with open(args.manifest, encoding="utf-8") as fh:
            rows = parse_manifest(fh.read())
    except (OSError, ValueError) as err:
        print(f"prepare_wave: {err}", file=sys.stderr)
        return 2

    failed: list[str] = []
    linted: list[str] = []
    failures: list[tuple[str, list[str]]] = []
    defect_count = 0
    for row in rows:
        ok, out = lint_row(row, args)
        name = os.path.basename(row["payload"])
        print(f"{'PASS' if ok else 'FAIL'}  {row['kind']}  {name}")
        for item in out:
            print(f"      {item}")
        if not ok:
            failed.append(name)
            failures.append((row["payload"], [i for i in out if i.startswith(("DEFECT", "REFUSED", "FAIL", "ERROR", "error:")) or " DEFECT " in i] or out))
            defect_count += max(1, sum(1 for item in out if "DEFECT" in item or "REFUSED" in item))
        elif os.path.isfile(row["payload"]):
            linted.append(row["payload"])
    if linted:
        print(f"      sha256 of {len(linted)} linted payload(s) recorded in {record_hashes(args.root, linted)}")

    wave_defects, wave_warnings = wave_findings(rows)
    for item in wave_defects + wave_warnings:
        print(f"      {item}")
    if wave_defects:
        failed.append("wave")
        failures.append((rows[0]["payload"], wave_defects))
        defect_count += len(wave_defects)

    fixed = defects_fixed(args.root, defect_count)
    ids = ", ".join(os.path.splitext(os.path.basename(r["payload"]))[0] for r in rows)
    if failed:
        for line in fix_list(failures, args.plugin_root):
            print(line)
        print(f"prepare_wave: {len(failed)} of {len(rows)} spawn(s) failed — fix them all and re-run")
        return 1

    log_lines = [f"PAYLOAD-LINT: {len(rows)} payloads, {fixed} defects fixed — {ids}"]
    if args.log:
        append(args, log_lines)
    for line in log_lines:
        print(line)
    return 0


def append(args: argparse.Namespace, lines: list[str]) -> None:
    rc, out = run([sys.executable, os.path.join(args.plugin_root, "scripts", "dossier_edit.py"), "log", args.log, *lines])
    print(("      " + out[-1]) if out else f"      dossier_edit exit {rc}")


def selftest_emit(tmp: str, check: Any) -> None:
    """--emit-args against a real repository, the real seal and the real checksum."""
    root = os.path.join(tmp, "x")
    tree = os.path.join(tmp, "x-P1")
    staging = os.path.join(root, ".agent-staging", "payloads")
    for path in (staging, os.path.join(root, "src"), tree):
        os.makedirs(path)

    def write(path: str, text: str) -> str:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    for repo, branch in ((root, "feat/x"), (tree, "feat/x-p1")):
        write(os.path.join(repo, "seed"), "s\n")
        for cmd in (["init", "-q", "-b", branch], ["add", "seed"],
                    ["-c", "user.email=a@b.invalid", "-c", "user.name=a", "commit", "-qm", "s"]):
            subprocess.run(["git", "-C", repo, *cmd], capture_output=True, check=True)
    head = git(tree, "rev-parse", "HEAD")
    write(os.path.join(root, "src", "a.py"), "def run():\n    ...\n")
    block = _load("compose_payloads").contract_bytes(["src/a.py"], root)
    stamp = _load("payload_hash").contract_hash(block)
    write(os.path.join(tree, "seed"), "s\n")
    impl = write(os.path.join(staging, "P1.md"), f"WORKTREE_DIR: {tree}\nBRANCH: feat/x-p1\nMODE: fix\nOWNED_PATHS: |\n  `src/a.py`, src/b.py\n  # aid\n")
    author = write(os.path.join(staging, "UT1.md"), f"TEST_PATHS: {tree}/tests/t_a.py\nCONTRACT: |\n"
                   + "".join(f"  {line}\n" for line in block.split("\n")) + f"CONTRACT_HASH: {stamp}\n")
    write(author, open(author, encoding="utf-8").read() + "PAYLOAD-END: UT-A 00000000\n")
    review = write(os.path.join(staging, "R2.md"), "LENS: reuse\nWORKTREE_DIR: %s\nROUND: 2\nSCOPE: |\n  src/a.py:1\nPRIOR_CRS: |\n  CR-reuse-1 src/a.py:3 é\n" % root)
    proof = write(os.path.join(staging, "PF.md"), "LENS: proof\nROUND: 1\n")

    items, notes = build_items([{"kind": "implementer", "payload": impl}, {"kind": "unit-test-author", "payload": author}], root)
    one, two = items
    check("emit: an implementer item comes from its payload and its tree",
          one["agentType"] == PLUGIN + "implementer" and one["label"] == "P1" and one["root"] == tree
          and one["branch"] == "feat/x-p1" and one["base"] == head and one["owned"] == "src/a.py,src/b.py"
          and one["mode"] == "fix" and "contractHash" not in one and one["reportDir"] == os.path.join(root, ".agent-staging", "reports"), str(one))
    check("emit: a test author's tree is the checkout of its TEST_PATHS, its label the sealed one",
          two["root"] == tree and two["label"] == "UT-A" and two["owned"] == tree + "/tests/t_a.py" and two["branch"] == "feat/x-p1", str(two))
    check("emit: contract files missing from the tree are left out with a note",
          "contractHash" not in two and len(notes) == 1 and "UT-A" in notes[0]
          and two["warnings"] == ["no-contract-hash-check"] and "warnings" not in one, str(notes))
    items, notes = build_items([{"kind": "unit-test-author", "payload": author, "root": root, "branch": "b", "base": "c", "label": "L"}], root)
    check("emit: contractHash and contractFiles come from the CONTRACT block, and row keys override",
          items[0].get("contractHash") == stamp and items[0].get("contractFiles") == "src/a.py"
          and _load("verify_return").contract_digest(root, ["src/a.py"]) == stamp
          and (items[0]["label"], items[0]["branch"], items[0]["base"]) == ("L", "b", "c") and not notes, str(items) + str(notes))
    items, notes = build_items([{"kind": "reviewer", "payload": review, "live-dossier": "/d.md"}, {"kind": "reviewer", "payload": proof}], root)
    check("emit: a check-round review item carries its footprint, base and dossier; the proof lens is left out",
          len(items) == 1 and items[0]["label"] == "r2 reuse" and items[0]["round"] == 2 and items[0]["footprint"] == ["src/a.py"]
          and items[0]["baseRoot"] == root and items[0]["dossier"] == "/d.md" and "shard" not in items[0] and len(notes) == 1, str(items))

    module: Any = sys.modules[__name__]
    real_lint = module.lint_row
    module.lint_row = lambda row, a: (True, [])
    try:
        manifest = write(os.path.join(tmp, "w.txt"), f"kind=implementer payload={impl} preexisting=/s.txt\n")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([manifest, "--host", "claude", "--root", root, "--emit-args"])
        out = json.loads(buf.getvalue())
        check("emit: one JSON line whose sum covers its items",
              rc == 0 and len(buf.getvalue().strip().split("\n")) == 1 and out["items"][0]["preexisting"] == "/s.txt"
              and out["sum"] == _load("verify_return").text_sum(canonical(out["items"])), buf.getvalue())
        args_file = write(os.path.join(tmp, "args.json"), json.dumps(out["items"]))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([args_file, "--host", "claude", "--root", root, "--emit-args"])
        check("emit: a .json args file passes through", rc == 0 and json.loads(buf.getvalue())["sum"] == out["sum"], buf.getvalue())
        check("emit: the count and the labels are printed", out["count"] == 1 and out["labels"] == ["P1"], str(out))
        pkg = "WORKTREE_DIR: %s\nPACKAGE: P1\nOWNED_PATHS: src/%s\n"
        first = write(os.path.join(staging, "A.md"), pkg % (tree, "a.py"))
        again = write(os.path.join(staging, "A-r2.md"), pkg % (tree + "-2", "c.py"))
        t1 = write(os.path.join(staging, "T1.md"), "TEST_PATHS: /t/a.py\n")
        t2 = write(os.path.join(staging, "T1-r2.md"), "TEST_PATHS: /t/a.py\n")
        for name, rows, say in (
                ("two rows of one package", [("implementer", first), ("implementer", again)], "same package"),
                ("two authors of one test file", [("unit-test-author", t1), ("unit-test-author", t2)], "own the same path"),
                ("two passes of one lens and shard", [("reviewer", review), ("reviewer", write(os.path.join(staging, "R3.md"), "LENS: reuse\nROUND: 2\n"))], "lens and shard"),
                ("one payload twice", [("implementer", first), ("implementer", first)], "same payload"),
                ("two implementers owning one file", [("implementer", first), ("implementer", write(os.path.join(staging, "B.md"), "WORKTREE_DIR: %s-3\nPACKAGE: P2\nOWNED_PATHS: src/a.py\n" % tree))], "both own")):
            twice = write(os.path.join(tmp, "twice.txt"), "".join(f"kind={k} payload={p}\n" for k, p in rows))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main([twice, "--host", "claude", "--root", root, "--emit-args"])
            check(f"emit: {name} are refused", rc == 2 and say in json.loads(buf.getvalue())["error"], buf.getvalue())
        write(impl, "changed\n")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([args_file, "--host", "claude", "--root", root, "--emit-args"])
        check("emit: a changed payload is an error in JSON", rc == 2 and "changed" in json.loads(buf.getvalue())["error"], buf.getvalue())
    finally:
        module.lint_row = real_lint
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main([manifest, "--host", "claude", "--root", root, "--emit-args"])
    check("emit: a lint failure is an error, not items", rc == 2 and json.loads(buf.getvalue())["items"] == []
          and "lint failed" in json.loads(buf.getvalue())["error"], buf.getvalue())


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            failures.append(name + (": " + detail.strip()[-300:] if detail else ""))

    rows = parse_manifest("# wave 1\nkind=implementer payload=/a/P1.md\n"
                          "kind=unit-test-author payload='/a/U T.md' test-paths=t/a.rs,t/b.rs allow-path=/vm/x allow-path=/vm/y\n")
    check("two rows", len(rows) == 2)
    check("quoted path", rows[1]["payload"] == "/a/U T.md")
    check("repeated allow-path joins", rows[1]["allow-path"] == "/vm/x,/vm/y")
    for bad in ("kind=implementer\n", "kind=x payload=/p bogus=1\n", "# only a comment\n"):
        try:
            parse_manifest(bad)
            check(f"manifest refused: {bad!r}", False)
        except ValueError:
            pass
    check("findings keep defects", findings(["payload lint: x", "  DEFECT   OWNED_PATHS missing", "PASS — 0"]) == ["DEFECT   OWNED_PATHS missing"])

    with tempfile.TemporaryDirectory() as tmp:
        check("first run fixes nothing", defects_fixed(tmp, 3) == 0)
        check("second run counts the earlier defects", defects_fixed(tmp, 0) == 3)

        # End to end against the real checker: a payload missing every field fails.
        payload = os.path.join(tmp, "P1.md")
        with open(payload, "w", encoding="utf-8") as fh:
            fh.write("WORKTREE_DIR: /nowhere\n")
        manifest = os.path.join(tmp, "wave.txt")
        with open(manifest, "w", encoding="utf-8") as fh:
            fh.write(f"kind=implementer payload={payload}\n")
        rc = main([manifest, "--host", "claude", "--root", tmp])
        check("a defective payload fails the wave", rc == 1)
        check("a defective payload records no hash", not os.path.exists(hashes_path(tmp)))

        # #465: a hand-written payload of any kind (here a document-drafter) without its sentinel fails the wave.
        draft = os.path.join(tmp, "DD1.md")
        body = f"MODE: adr\nTARGET_PATHS: {tmp}/docs/adr-1.md\nFORMAT: |\n  adr\nSCRUB: |\n  ids\nDECISIONS: |\n  d1\n"
        with open(draft, "w", encoding="utf-8") as fh:
            fh.write(body)
        manifest_dd = os.path.join(tmp, "wave-dd.txt")
        with open(manifest_dd, "w", encoding="utf-8") as fh:
            fh.write(f"kind=document-drafter payload={draft}\n")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_unsealed = main([manifest_dd, "--host", "claude", "--root", tmp, "--lint-only"])
        check("#465: a payload with no PAYLOAD-END sentinel fails --lint-only, naming it", rc_unsealed == 1 and "PAYLOAD-END" in buf.getvalue())
        subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "compose_payloads.py"), "--seal", draft],
                       capture_output=True, text=True, check=True)
        with contextlib.redirect_stdout(io.StringIO()):
            rc_sealed = main([manifest_dd, "--host", "claude", "--root", tmp, "--lint-only"])
        check("#465: the same payload sealed with compose_payloads.py --seal passes --lint-only", rc_sealed == 0)

        # sha256 ledger: recorded, merged across calls, replaced on re-lint.
        other = os.path.join(tmp, "P2.md")
        with open(other, "w", encoding="utf-8") as fh:
            fh.write("a\n")
        path = record_hashes(tmp, [payload, other])
        check("hashes file is wave.hashes", path.endswith(os.path.join(".agent-staging", "wave.hashes")))
        entries = dict((l.split("  ", 1)[1], l.split("  ", 1)[0]) for l in open(path, encoding="utf-8").read().splitlines())
        check("hash is the payload's sha256", entries[other] == hashlib.sha256(b"a\n").hexdigest())
        check("every recorded hash is the full 64 hex characters", all(len(h) == 64 for h in entries.values()))
        with open(other, "w", encoding="utf-8") as fh:
            fh.write("b\n")
        record_hashes(tmp, [other])
        entries = dict((l.split("  ", 1)[1], l.split("  ", 1)[0]) for l in open(path, encoding="utf-8").read().splitlines())
        check("a re-lint replaces its line and keeps the others", entries[other] == hashlib.sha256(b"b\n").hexdigest() and payload in entries)

        # The wave only lints and gates; the old slot-taking flags are gone and refused by argparse.
        module: Any = sys.modules[__name__]
        real_lint = module.lint_row
        module.lint_row = lambda row, a: (True, [])
        try:
            rc = main([manifest, "--host", "claude", "--root", tmp])
            check("a plain call lints, passes and records the hash", rc == 0 and os.path.exists(hashes_path(tmp)))
            rc = main([manifest, "--host", "claude", "--root", tmp, "--lint-only"])
            check("--lint-only is the same lint", rc == 0)
            # the flag names are assembled so no source line spells an admission command
            for name in ("provider", "model", "holder", "admit next", "admit only", "wait slot", "slot poll",
                         "release", "slot", "max"):
                gone = ["--" + name.replace(" ", "-")] + ([] if name in ("admit next", "admit only") else ["x"])
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        rc = main([manifest, "--host", "claude", "--root", tmp, *gone])
                    except SystemExit as exit_:
                        rc = int(exit_.code or 0)
                check(f"{gone[0]} is no longer a flag (argparse error)", rc == 2)
        finally:
            module.lint_row = real_lint

        # LRN-0081, LRN-0040, LRN-0018: what only the wave as a whole shows.
        def wave_row(kind: str, name: str, body: str) -> dict[str, str]:
            path = os.path.join(tmp, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            return {"kind": kind, "payload": path}

        d, w = wave_findings([wave_row("implementer", "A1.md", "WORKTREE_DIR: /w/one\nPACKAGE: a\n"),
                              wave_row("implementer", "A2.md", "WORKTREE_DIR: /w/two\nPACKAGE: b\n")])
        check("LRN-0081: implementers in their own worktrees pass", not d and not w)
        d, w = wave_findings([wave_row("implementer", "A1.md", "WORKTREE_DIR: /w/one\nPACKAGE: a\n"),
                              wave_row("implementer", "A2.md", "WORKTREE_DIR: /w/one/\nPACKAGE: b\n")])
        check("LRN-0081: two implementers in one worktree are a defect", len(d) == 1 and "LRN-0081" in d[0], str(d))
        fix = "WORKTREE_DIR: /w/one\nMODE: fix\nPACKAGE: %s\nOWNED_PATHS: src/%s\n"
        d, w = wave_findings([wave_row("implementer", "F1.md", fix % ("a", "a.py")),
                              wave_row("implementer", "F2.md", fix % ("b", "b.py"))])
        check("two fix implementers in one worktree pass", not d, str(d))
        d, w = wave_findings([wave_row("implementer", "F1.md", fix % ("a", "a.py")),
                              wave_row("implementer", "F2.md", (fix % ("b", "b.py")).replace("MODE: fix", "MODE: build"))])
        check("a fix and a build implementer in one worktree are a defect", len(d) == 1 and "LRN-0081" in d[0], str(d))
        d, w = wave_findings([wave_row("implementer", "F1.md", fix % ("a", "a.py")),
                              wave_row("implementer", "F2.md", fix % ("b", "a.py"))])
        check("two fix implementers owning one path are a defect", len(d) == 1 and "both own" in d[0], str(d))
        shared = "WORKTREE_DIR: /w/one\nFIXTURES: |\n  x\n"
        d, w = wave_findings([wave_row("unit-test-author", "U1.md", shared), wave_row("unit-test-author", "U2.md", shared)])
        check("LRN-0040: authors in one tree with no sibling sentence warn", not d and any("LRN-0040" in x for x in w), str(w))
        said = shared + "FIXTURES: sibling test files exist; they are not your business and must not be opened\n"
        d, w = wave_findings([wave_row("unit-test-author", "U1.md", said), wave_row("unit-test-author", "U2.md", said)])
        check("LRN-0040: the sibling sentence in every payload is quiet", not d and not w, str(w))
        d, w = wave_findings([wave_row("unit-test-author", "U1.md", "WORKTREE_DIR: /w/a\n"),
                              wave_row("unit-test-author", "U2.md", "WORKTREE_DIR: /w/b\n")])
        check("LRN-0040: authors in separate trees are quiet", not d and not w, str(w))
        idiom = "WORKTREE_DIR: /w/%s\nSHARED_IDIOM: |\n  %s\nCONTRACT_HASH: 1\n"
        d, w = wave_findings([wave_row("implementer", "A1.md", idiom % ("a", "make_row()")),
                              wave_row("unit-test-author", "U1.md", idiom % ("b", "make_row()"))])
        check("LRN-0018: one idiom text in every payload is quiet", not d and not w, str(w))
        d, w = wave_findings([wave_row("implementer", "A1.md", idiom % ("a", "make_row()")),
                              wave_row("unit-test-author", "U1.md", idiom % ("b", "build_row()"))])
        check("LRN-0018: two idiom texts in one wave warn", any("LRN-0018" in x for x in w), str(w))

        # #588: overlapping OWNED_PATHS of implementers refuse the wave.
        own = "WORKTREE_DIR: /w/%s\nOWNED_PATHS: |\n%s\nTEST_COMMAND: x\n"
        d, w = wave_findings([wave_row("implementer", "O1.md", own % ("a", "  src/flush.py\n  # stub locations\n  #   f -> src/flush.py:1")),
                              wave_row("implementer", "O2.md", own % ("b", "  src/reload.py"))])
        check("#588: disjoint path OWNED_PATHS pass", not d, str(d))
        d, w = wave_findings([wave_row("implementer", "O1.md", own % ("a", "  src/flush.py, src/reload.py")),
                              wave_row("implementer", "O2.md", own % ("b", "  src/reload.py"))])
        check("#588: a path owned by two implementers is a defect naming it",
              len(d) == 1 and "src/reload.py" in d[0] and "O1.md" in d[0] and "O2.md" in d[0], str(d))
        d, w = wave_findings([wave_row("implementer", "O1.md", own % ("a", "  src/")),
                              wave_row("implementer", "O2.md", own % ("b", "  src/reload.py"))])
        check("#588: a directory and a file under it overlap", len(d) == 1, str(d))

        # A failed wave prints one FIX LIST naming every defect, the seal step last.
        fl = fix_list([("/w/P1.md", ["DEFECT   the last non-empty line is not `PAYLOAD-END: P1 <8-hex hash>`: x; seal it with `compose_payloads.py --seal /w/P1.md`.",
                                      "DEFECT   TEST_COMMAND is still @@FILL_TEST_COMMAND@@"]),
                       ("/w/P2.md", ["DEFECT   line 3: 'OWNED_PATH' is not a field of implementer. did you mean OWNED_PATHS?"])], "/plug")
        check("fix list counts every defect of every payload", "3 defect(s) across 2 payload(s)" in fl[0])
        check("fix list puts the seal step last", "PAYLOAD-END" in fl[-1])
        check("fix list gives the exact cure", any("--set TEST_COMMAND=" in l for l in fl) and any("rename the field to OWNED_PATHS" in l for l in fl))

    with tempfile.TemporaryDirectory() as tmp:
        selftest_emit(tmp, check)

    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
