#!/usr/bin/env python3
"""List the dependencies a change added, and name each one that nothing in its package uses.

A new dependency is a decision: more code to trust, to update and to ship. The diff shows it as
one line in a manifest, and a dependency that the final code no longer imports (the plan changed,
the import moved to another package) stays in the manifest until somebody asks. This script
compares each manifest the build changed between `--base` and `--head`, lists the dependencies
that are new, and searches the manifest's own package for a use of each one.

# Usage

    rf_dependencies.py --root DIR --base SHA [--head HEAD] [--max N=30] [--field] [--out FILE.json] [--log DOSSIER]
    rf_dependencies.py --selftest

Prints one line per new dependency, unused ones first, at most `--max` of them (the rest are
counted on a `... <n> more` line, never dropped silently):

    apps/web/package.json  @modelcontextprotocol/client  dependencies  unused — no import under apps/web
    apps/web/package.json  lib-rtc-client  dependencies  used — apps/web/components/chat/call-session.ts:3
    apps/web/package.json  some-cli  devDependencies  unseen — no import under apps/web (a tool run by its command is not seen)

then one summary line for the build log:

    NEW-DEPENDENCIES: <n> added in <k> manifests, <m> unused (<names>) | <n> added in <k> manifests, all used | none added
    NEW-DEPENDENCIES: not measured — <why>      (no manifest this script reads changed)

# What is read

- `package.json` — `dependencies`, `optionalDependencies` and `peerDependencies` (runtime), and
  `devDependencies`. A use is an import, a `require`, a dynamic `import()`, a `/// <reference>`,
  or the name in a configuration file or in a script of the manifest, in a tracked file under
  the manifest's directory. An `@types/<x>` package is not reported.
- `Cargo.toml` — `[dependencies]`, `[dev-dependencies]`, `[build-dependencies]`. A use is the
  crate name (with `_` for `-`) in a `.rs` file of the crate.
- `pyproject.toml` (`dependencies`, `optional-dependencies`) and `requirements*.txt`. A use is an
  `import` of the name (with `_` for `-`). The import name of a Python package can differ from
  its distribution name, so a Python dependency with no import is `unseen`, never `unused`.

`unused` (a runtime npm dependency or a Rust dependency with no use) is gated: `fact_gate.py`
holds the change until the dependency is removed or the build log has a
`FACT-RULED: unused-dep <manifest> <name> — ...` line. `unseen` is a fact.

Exit codes: 0 the report printed; 2 unusable input (not a git repository, an unknown base).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile

import review_signals as rs

NPM_RUNTIME = ("dependencies", "optionalDependencies", "peerDependencies")
NPM_GROUPS = NPM_RUNTIME + ("devDependencies",)
CARGO_GROUPS = ("dependencies", "dev-dependencies", "build-dependencies")
USE_EXT = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".json", ".jsonc", ".yaml", ".yml", ".css", ".scss",
           ".mdx", ".html", ".vue", ".svelte", ".astro", ".sh", ".toml")
SKIP_DIR = re.compile(r"(^|/)(node_modules|dist|build|target|\.next|\.turbo|vendor|\.venv|venv)/")
LOCK = re.compile(r"(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock|Cargo\.lock|poetry\.lock|uv\.lock)$")
REQ_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._\-]*)")


def show(root: str, ref: str, path: str) -> str | None:
    try:
        return rs.git(root, "show", f"{ref}:{path}")
    except ValueError:
        return None


def npm_deps(text: str | None) -> dict[str, str]:
    """name -> group, for every dependency of a package.json text (a bad file has none)."""
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    out: dict[str, str] = {}
    for group in NPM_GROUPS:
        for name in (data.get(group) or {}) if isinstance(data, dict) else {}:
            out.setdefault(name, group)
    return out


def toml_tables(text: str | None) -> dict[str, list[str]]:
    """table name -> its raw lines, for a TOML text (enough for dependency tables)."""
    out: dict[str, list[str]] = {}
    cur = ""
    for line in (text or "").splitlines():
        m = re.match(r"^\s*\[+\s*([^\]]+?)\s*\]+\s*$", line)
        if m:
            cur = m.group(1)
            out.setdefault(cur, [])
        else:
            out.setdefault(cur, []).append(line)
    return out


def cargo_deps(text: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for table, lines in toml_tables(text).items():
        parts = table.split(".")
        group = next((g for g in CARGO_GROUPS if g in parts), None)
        if not group:
            continue
        if parts[-1] != group:  # [dependencies.name]
            out.setdefault(parts[-1].strip('"'), group)
            continue
        for line in lines:
            m = re.match(r'^\s*"?([A-Za-z0-9_\-]+)"?\s*=', line)
            if m:
                out.setdefault(m.group(1), group)
    return out


def py_deps(path: str, text: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not text:
        return out
    if os.path.basename(path).startswith("requirements"):
        for line in text.splitlines():
            m = REQ_NAME.match(line)
            if m and not line.lstrip().startswith(("#", "-")):
                out.setdefault(m.group(1).lower(), "requirements")
        return out
    in_list = None
    for line in text.splitlines():
        s = line.strip()
        m = re.match(r"^(dependencies|[\w\-]+)\s*=\s*\[(.*)$", s)
        if m and (m.group(1) == "dependencies" or in_list == "optional"):
            in_list = "deps"
            s = m.group(2)
        elif re.match(r"^\[project\.optional-dependencies\]|^\[dependency-groups\]", s):
            in_list = "optional"
            continue
        elif s.startswith("["):
            in_list = None
            continue
        if in_list == "deps":
            for item in re.findall(r"""["']([^"']+)["']""", s):
                m2 = REQ_NAME.match(item)
                if m2:
                    out.setdefault(m2.group(1).lower(), "dependencies")
            if "]" in s:
                in_list = "optional" if in_list == "optional" else None
    return out


def manifest_kind(path: str) -> str | None:
    name = os.path.basename(path)
    if name == "package.json":
        return "npm"
    if name == "Cargo.toml":
        return "cargo"
    if name == "pyproject.toml" or re.fullmatch(r"requirements[\w.\-]*\.txt", name):
        return "python"
    return None


def deps_of(kind: str, path: str, text: str | None) -> dict[str, str]:
    return npm_deps(text) if kind == "npm" else cargo_deps(text) if kind == "cargo" else py_deps(path, text)


def nested_dirs(directory: str, manifests: set[str]) -> list[str]:
    """The directories of the packages nested in the package at `directory`."""
    prefix = directory + "/" if directory else ""
    return sorted(os.path.dirname(m) + "/" for m in manifests
                  if os.path.dirname(m) != directory and (os.path.dirname(m) + "/").startswith(prefix))


def grep(root: str, head: str, directory: str, patterns: list[str], mode: str) -> list[tuple[str, int, str]]:
    """(path, line, text) of every tracked line at `head` under `directory` that matches a pattern.
    `mode`: `fixed` strings, whole `word`s, or a POSIX extended `regex` (no `\\b`, no `\\s`)."""
    args = ["git", "-C", root, "grep", "-n", "-I", "--no-color", *{"fixed": ["-F"], "word": ["-F", "-w"], "regex": ["-E"]}[mode]]
    for pat in patterns:
        args += ["-e", pat]
    proc = subprocess.run(args + [head, "--", directory or "."], capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = []
    for line in proc.stdout.splitlines():
        path, _, tail = line[len(head) + 1:].partition(":")
        num, _, text = tail.partition(":")
        if num.isdigit():
            out.append((path, int(num), text))
    return out


def find_use(root: str, head: str, kind: str, name: str, manifest: str, nested: list[str]) -> str | None:
    """`path:line` of the first use of the dependency in its package, or None."""
    directory = os.path.dirname(manifest)
    if kind == "npm":
        try:  # a script of the manifest that runs the dependency's command
            scripts = json.loads(show(root, head, manifest) or "{}").get("scripts") or {}
        except ValueError:
            scripts = {}
        bare = re.compile(r"(?<![\w@/.\-])%s(?![\w/.\-])" % re.escape(name.split("/")[-1]))
        for key, cmd in scripts.items():
            if isinstance(cmd, str) and bare.search(cmd):
                return "%s (script `%s`)" % (manifest, key)
        hits = grep(root, head, directory, [q + name + e for q in "\"'`" for e in (q, "/")], "fixed")
    elif kind == "cargo":
        hits = grep(root, head, directory, [name.replace("-", "_")], "word")
    else:
        mod = re.escape(name.replace("-", "_"))
        hits = [h for h in grep(root, head, directory, ["^[[:space:]]*(import|from)[[:space:]]+%s" % mod], "regex")
                if re.match(r"\s*(?:import|from)\s+%s\b" % mod, h[2], re.I)]
    for path, num, _ in hits:
        ext = os.path.splitext(path)[1]
        if path == manifest or SKIP_DIR.search(path) or LOCK.search(path) or any(path.startswith(n) for n in nested):
            continue
        if kind == "cargo" and ext != ".rs" or kind == "python" and ext != ".py":
            continue
        if kind == "npm" and ext not in USE_EXT and not os.path.basename(path).startswith("Dockerfile"):
            continue
        return "%s:%d" % (path, num)
    return None


def scan(root: str, base: str, head: str) -> tuple[list[dict], int, str]:
    """(one record per new dependency, manifests that changed, the `not measured` reason or "")."""
    paths = [p for p in rs.git(root, "diff", "--name-only", "--diff-filter=d", f"{base}..{head}").splitlines() if p]
    changed = [p for p in paths if manifest_kind(p) and not SKIP_DIR.search(p)]
    if not changed:
        return [], 0, "no dependency manifest among the %d changed files" % len(paths)
    all_manifests = {p for p in rs.git(root, "ls-tree", "-r", "--name-only", head).splitlines() if manifest_kind(p) and not SKIP_DIR.search(p)}
    out: list[dict] = []
    for m in changed:
        kind = manifest_kind(m) or ""
        new = deps_of(kind, m, show(root, head, m))
        old = deps_of(kind, m, show(root, base, m))
        added = sorted(n for n in new if n not in old)
        if not added:
            continue
        directory = os.path.dirname(m)
        nested = nested_dirs(directory, all_manifests)
        for name in added:
            if kind == "npm" and name.startswith("@types/"):
                continue
            group = new[name]
            use = find_use(root, head, kind, name, m, nested)
            runtime = (kind == "npm" and group in NPM_RUNTIME) or (kind == "cargo")
            state = "used" if use else ("unused" if runtime else "unseen")
            where = directory or "the repository root"
            note = use or ("no import under %s" % where + ("" if state == "unused" else
                           " (a tool run by its command, or a package whose import name differs, is not seen)"))
            out.append({"manifest": m, "name": name, "group": group, "state": state, "note": note})
    order = {"unused": 0, "unseen": 1, "used": 2}
    out.sort(key=lambda d: (order[d["state"]], d["manifest"], d["name"]))
    return out, len(changed), ""


def manifest_line(root: str, head: str, manifest: str, name: str) -> int:
    """The line of the manifest at HEAD that declares NAME (1 when it is not found): a place a fix can open."""
    try:
        text = rs.git(root, "show", f"{head}:{manifest}")
    except ValueError:
        return 1
    entry = re.compile(r'^\s*(?:"%s"\s*:|%s\s*(?:[=<>~!\[;@ ]|$))' % (re.escape(name), re.escape(name)))
    for n, line in enumerate(text.splitlines(), 1):
        if entry.match(line):
            return n
    return 1


def gated(root: str, base: str, head: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for: a runtime dependency nothing uses."""
    return [{"kind": "unused-dep", "key": "%s %s" % (d["manifest"], d["name"]),
             "where": "%s:%d" % (d["manifest"], manifest_line(root, head, d["manifest"], d["name"])),
             "text": "%s is new in %s and %s" % (d["name"], d["group"], d["note"])}
            for d in scan(root, base, head)[0] if d["state"] == "unused"]


def render(deps: list[dict], manifests: int, cap: int, unread: str = "") -> tuple[list[str], str]:
    lines = [f"{d['manifest']}  {d['name']}  {d['group']}  {d['state']} — {d['note']}" for d in deps[:cap]]
    if len(deps) > cap:
        lines.append(f"... {len(deps) - cap} more (raise --max to list them)")
    if unread:
        return lines, f"NEW-DEPENDENCIES: not measured — {unread}"
    if not deps:
        return lines, f"NEW-DEPENDENCIES: none added in {manifests} changed manifests"
    unused = [d["name"] for d in deps if d["state"] == "unused"]
    unseen = sum(1 for d in deps if d["state"] == "unseen")
    head = f"NEW-DEPENDENCIES: {len(deps)} added in {len({d['manifest'] for d in deps})} manifests, "
    head += (f"{len(unused)} unused ({', '.join(unused[:5])}{', +%d' % (len(unused) - 5) if len(unused) > 5 else ''})" if unused else "none unused")
    return lines, head + (f", {unseen} unseen" if unseen else "")


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Dependencies this change added (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
    return "NEW-DEPENDENCIES: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    check("npm: groups are read", npm_deps('{"dependencies": {"a": "1"}, "devDependencies": {"b": "2", "a": "1"}}') == {"a": "dependencies", "b": "devDependencies"})
    check("npm: a bad manifest has none", npm_deps("{") == {} and npm_deps(None) == {})
    cargo = '[package]\nname = "x"\n\n[dependencies]\nserde = "1"\ntokio-util = { version = "0.7" }\n\n[dev-dependencies]\nproptest = "1"\n\n[dependencies.async-nats]\nversion = "0.38"\n'
    check("cargo: tables and a dotted table", cargo_deps(cargo) == {"serde": "dependencies", "tokio-util": "dependencies",
                                                                   "proptest": "dev-dependencies", "async-nats": "dependencies"}, cargo_deps(cargo))
    py = '[project]\nname = "x"\ndependencies = [\n  "httpx>=0.27",\n  "pydantic[email]~=2.0",\n]\n\n[tool.ruff]\nselect = ["E"]\n'
    check("python: pyproject dependencies", py_deps("pyproject.toml", py) == {"httpx": "dependencies", "pydantic": "dependencies"}, py_deps("pyproject.toml", py))
    check("python: requirements", py_deps("requirements-dev.txt", "# c\nrequests==2.0\n-r base.txt\nPyYAML>=6\n") == {"requests": "requirements", "pyyaml": "requirements"})

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        for d in ("apps/web/src", "apps/worker/src", "crates/core/src"):
            os.makedirs(os.path.join(repo, d))

        def run(*a: str) -> None:
            subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a], capture_output=True, check=True)

        def put(rel: str, text: str) -> None:
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        run("init", "-q")
        put("package.json", json.dumps({"name": "root", "devDependencies": {"turbo": "2"}}))
        put("apps/web/package.json", json.dumps({"name": "web", "dependencies": {"react": "19"}, "scripts": {"lint": "oxlint ."}}))
        put("apps/web/src/a.ts", 'import React from "react"\n')
        put("crates/core/Cargo.toml", '[package]\nname = "core"\n\n[dependencies]\nserde = "1"\n')
        put("crates/core/src/lib.rs", "use serde::Serialize;\n")
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        put("apps/web/package.json", json.dumps({
            "name": "web",
            "dependencies": {"react": "19", "lib-rtc-client": "2", "@modelcontextprotocol/client": "1", "left-pad": "1", "@types/left-pad": "1"},
            "devDependencies": {"oxlint": "1", "some-cli": "1"},
            "scripts": {"lint": "oxlint ."}}))
        put("apps/web/src/call.ts", 'import { Room } from "lib-rtc-client"\nconst p = await import("left-pad/lib")\n')
        put("apps/worker/package.json", json.dumps({"name": "worker", "dependencies": {"@modelcontextprotocol/client": "1"}}))
        put("apps/worker/src/main.ts", 'import { Client } from "@modelcontextprotocol/client"\n')
        put("crates/core/Cargo.toml", '[package]\nname = "core"\n\n[dependencies]\nserde = "1"\ntokio-util = "0.7"\nasync-nats = "0.38"\n')
        put("crates/core/src/lib.rs", "use serde::Serialize;\nuse tokio_util::sync::CancellationToken;\n")
        os.makedirs(os.path.join(repo, "svc"))
        put("svc/pyproject.toml", '[project]\nname = "svc"\ndependencies = [\n  "httpx>=0.27",\n  "python-dateutil",\n]\n')
        put("svc/main.py", "import os\nfrom httpx import Client\nimport httpx_extra\n")
        run("add", "-A")
        run("commit", "-q", "-m", "change")
        deps, manifests, unread = scan(repo, "HEAD~1", "HEAD")
        lines, summary = render(deps, manifests, 30, unread)
        by = {(d["manifest"], d["name"]): d for d in deps}
        check("npm: an import is a use, a sub-path import too", by[("apps/web/package.json", "lib-rtc-client")]["note"] == "apps/web/src/call.ts:1"
              and by[("apps/web/package.json", "left-pad")]["state"] == "used", by)
        check("npm: a dependency another package imports is unused here",
              by[("apps/web/package.json", "@modelcontextprotocol/client")]["state"] == "unused"
              and by[("apps/worker/package.json", "@modelcontextprotocol/client")]["state"] == "used", by)
        check("npm: a tool a script runs is used, a dev tool with no use is unseen, @types is not reported",
              by[("apps/web/package.json", "oxlint")]["note"] == "apps/web/package.json (script `lint`)"
              and by[("apps/web/package.json", "some-cli")]["state"] == "unseen" and ("apps/web/package.json", "@types/left-pad") not in by, by)
        check("cargo: a crate used with an underscore, and one never used",
              by[("crates/core/Cargo.toml", "tokio-util")]["state"] == "used" and by[("crates/core/Cargo.toml", "async-nats")]["state"] == "unused", by)
        check("python: an import is a use, and a dependency with no import is unseen, never unused",
              by[("svc/pyproject.toml", "httpx")]["note"] == "svc/main.py:2" and by[("svc/pyproject.toml", "python-dateutil")]["state"] == "unseen", by)
        check("unused dependencies print first", lines[0].startswith("apps/web/package.json  @modelcontextprotocol/client  dependencies  unused — no import under apps/web"), lines)
        check("the summary", summary == "NEW-DEPENDENCIES: 10 added in 4 manifests, 2 unused (@modelcontextprotocol/client, async-nats), 2 unseen", summary)
        g = gated(repo, "HEAD~1", "HEAD")
        check("gated: the unused runtime dependencies", sorted(d["key"] for d in g)
              == ["apps/web/package.json @modelcontextprotocol/client", "crates/core/Cargo.toml async-nats"], g)
        wheres = sorted(d["where"] for d in g)
        check("gated: each item names the manifest line that declares it (the JSON fixture is one line)",
              wheres == ["apps/web/package.json:1", "crates/core/Cargo.toml:7"], wheres)
        put("apps/web/package.json", '{\n  "dependencies": {\n    "left-pad": "1.0.0",\n    "zod": "4.0.0"\n  }\n}\n')
        run("add", "-A")
        run("commit", "-q", "-m", "pretty manifest")
        check("manifest_line: the line of a package.json entry, and 1 for a name it does not hold",
              manifest_line(repo, "HEAD", "apps/web/package.json", "zod") == 4
              and manifest_line(repo, "HEAD", "apps/web/package.json", "absent") == 1)
        run("reset", "-q", "--hard", "HEAD~1")
        check("a cap never drops silently", render(deps, manifests, 1)[0][-1] == "... 9 more (raise --max to list them)")
        check("the payload field is one block", field_block(lines, summary).startswith("NEW-DEPENDENCIES: |\n  NEW-DEPENDENCIES: 10 added"))
        put("apps/web/src/b.ts", "export const b = 1\n")
        run("add", "-A")
        run("commit", "-q", "-m", "no manifest")
        deps, manifests, unread = scan(repo, "HEAD~1", "HEAD")
        check("a range that changes no manifest says not measured",
              render(deps, manifests, 30, unread)[1] == "NEW-DEPENDENCIES: not measured — no dependency manifest among the 1 changed files", render(deps, manifests, 30, unread))
        put("apps/web/package.json", open(os.path.join(repo, "apps/web/package.json")).read().replace('"web"', '"web2"'))
        run("add", "-A")
        run("commit", "-q", "-m", "rename")
        deps, manifests, unread = scan(repo, "HEAD~1", "HEAD")
        check("a manifest change that adds nothing", render(deps, manifests, 30, unread)[1] == "NEW-DEPENDENCIES: none added in 1 changed manifests", render(deps, manifests, 30, unread))
        outp = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~3", "--out", outp])
        check("--out writes every dependency", len(json.load(open(outp))) == 10)
        dos = os.path.join(repo, "W-1.md")
        put("W-1.md", "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--root", repo, "--base", "HEAD~3", "--log", dos])
        check("--log appends the summary line", "- NEW-DEPENDENCIES: 10 added in 4 manifests" in open(dos, encoding="utf-8").read()
              and "build log: 1 line(s) written" in out.getvalue(), out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            check("an unknown base exits 2", main(["--root", repo, "--base", "nope"]) == 2)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--field", action="store_true", help="print the NEW-DEPENDENCIES payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write every new dependency as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_dependencies: --root and --base are required", file=sys.stderr)
        return 2
    try:
        deps, manifests, unread = scan(os.path.abspath(args.root), args.base, args.head)
    except ValueError as err:
        print(f"rf_dependencies: {err}", file=sys.stderr)
        return 2
    lines, summary = render(deps, manifests, args.max, unread)
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(deps, fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
