#!/usr/bin/env python3
"""Process view: which processes exist at run time, what each links, what each talks to.

Derives, with no model in the loop, `process-view.json` (view `process`, Mermaid type
`flowchart`) for a Rust workspace: every binary, the workspace crates it links, and the
external services it connects to. Python standard library only.

Usage:
    vr_process.py build  [--repo REPO] [--name NAME] [--out-dir DIR] [--metadata FILE] [--reach closure|module|all] [--json]
    vr_process.py check  [--repo REPO] [--name NAME] [--out-dir DIR] [--metadata FILE] [--reach closure|module|all] [--json]
    vr_process.py --selftest

`--name NAME` is the repository name in meta.repo (default: the basename of the `origin` remote URL; the checkout folder name and HEAD are never used, and with neither the tool refuses); `check` builds with the
NAME it is given (it already ignores meta.repo, but a stored file then compares equal field for field).
`--repo` defaults to the current directory, `--out-dir` to `<repo>/docs/architecture`.
`build` writes `<out-dir>/process-view.json` and prints a summary. `check` derives afresh,
compares with the committed file (ignoring `meta.repo`; the view carries no commit stamp, and `meta.commit` or `meta.branch` left by older builds are dropped) and
exits 1 on drift. Exit codes: 0 ok, 1 drift, 2 usage or unreadable input.

Facts and rules
  1. Binaries. `cargo metadata --format-version 1` (run in the repo; cargo is looked up on PATH first,
     then `$HOME/.cargo/bin`) or `--metadata FILE` (a saved metadata JSON; paths are made relative to
     its `workspace_root`). The mode is recorded as `meta.link_source` (`cargo`, or `cargo-toml` when
     the fallback below ran); `check` against a view of the other mode says "built with cargo,
     checked without" (or the reverse) and exits 2: the `resolution` values differ by
     construction, so it is not drift. `$HOME/.cargo/bin` is never put ahead of PATH. Every target of kind `bin` of a workspace member is a `bin` node.
     test, example and bench targets are skipped.
  2. Links. The `resolve` graph (when present) gives each package's direct workspace
     dependencies through normal (non-dev, non-build) edges; without `resolve` (a `--no-deps`
     file) the packages' `dependencies` entries that carry a workspace `path` are used. When
     `cargo metadata` cannot run, each member's Cargo.toml `[dependencies]` `path` entries
     (and `workspace = true` entries that point at a `[workspace.dependencies]` path) are read
     and every such edge carries `resolution: inferred`. Edges: `links` bin -> its own package's
     library crate (when it has one) and bin -> each direct workspace dependency of the package;
     `links` crate -> crate for every direct dependency. The transitive closure is in the
     summary. Crates that no binary reaches are not drawn; `workspace-hack` is never a node.
  3. Connections. A signal table keyed by external crate or string (regex per service): postgres
     `sqlx::` (not `::sqlx::`, the macro-hygiene form)|PgPool|PgPoolOptions`, nats `async_nats::`, http-out `reqwest::`, http-in
     `axum::serve|axum::Router|tiny_http::Server`, s3 `aws_sdk_s3|object_store`, vault
     `vaultrs|/v1/secret`, otel `opentelemetry`, clickhouse `clickhouse::`, subprocess
     `Command::new(`. Extend or replace through `<out-dir>/process-view.config.json`:
       {"signals": [{"service": "...", "regex": "...", "why": "...", "replace": false}],
        "exempt":  [{"bin": "<target name>", "why": "..."}]}
     A signal or an exemption without its text field is an error (exit 2). An exempt bin is
     listed apart from "not deployed by compose".
     Reachability, in two steps. (a) Modules: the binary's own source file plus every product
     file that a `use` or a `crate::path::` / `workspace_crate::path::` reference in an already
     reached file resolves to, followed to a fixpoint. `mod x;` declarations of a binary root
     are followed; `pub use` re-exports resolve a path to the module that defines the item but
     are not themselves references; trait-object injection, macros that expand to paths and
     `#[path]` modules are not followed. (b) Functions (default `--reach closure`): in those
     files a name-based call graph is built over the Rust `fn` items that have a body. A fn
     reaches every fn its text names: a call `f(`, `path::f(`, `.f(`, or a path used as a value
     (`get(handler)`). A bare or lowercase-path name matches free fns of that name; `Type::f` and
     `Self::f` match fns in an `impl`/`trait` block of that type or trait (a capitalised
     qualifier no impl defines, such as `String::new`, matches nothing); `.f(` matches fns in
     any impl or trait block. The walk starts at the free `fn main` of the binary's source file.
     A signal counts only in a reached fn, in the item-level text (statics, type definitions) of
     the binary's own file or of a file with a reached fn, or in a `use` statement that binds a
     name reached code uses. The edge's evidence note says `reach: function`. The graph is
     name-based, so a name shared by a reached and an unreached fn (two `run`, a `.get(`) still
     over-reaches, and a call through a macro, a closure stored in a field or a trait object is
     found only by name; the edge carries its evidence line (drop a false one with an `exempt`
     bin or a `replace` signal). A binary file with no free `fn main` falls back to (a) alone:
     note `reach: module (no fn main ..)`, `resolution: inferred`. `--reach module` stops after
     (a) (the earlier behaviour: a signal in any reached module counts); `--reach all` (or a
     binary file outside the candidate set) skips both and takes every product file of every
     linked crate. Resolution is `static` for `function` and `module`; `all` edges and the
     fallback are `inferred`. The summary's `reach` per binary is `function`, `module`,
     `module-fallback` or `all` (`functions_reached` counts the fns).
     A `connects` edge's evidence is the first matching source
     line (the binary's own file first, then files by path). Comments are ignored; text inside
     string literals is matched (the vault signal needs it).
  4. Deployment. Docker compose files (`docker-compose*.y*ml` anywhere, `compose*.y*ml` under a
     `deploy` directory) are read with a small indentation reader (no PyYAML): service names,
     `image`, `command`, `entrypoint`, `build` (context and dockerfile), `depends_on`. A service
     whose command, entrypoint or Dockerfile (`--bin NAME`, ENTRYPOINT, CMD lines) names a bin
     target tags that bin node (member `compose: <file>:<service>`). Other services become
     `service` nodes, merged with the signal services by an alias table (image, then name:
     pgbouncer, postgres/pgvector, nats, clickhouse, openbao/vault -> vault, otel, litellm).
     `depends_on` becomes a `connects` edge (resolution static, evidence at the compose line).
     Bins no compose service runs are listed as "not deployed by compose".
Candidate files: `git ls-files` plus untracked-not-ignored in a git work tree, else a walk;
target/, .git/, node_modules/, vendor/ and .discovery/ are skipped. Product facts exclude files
under tests/, benches/, examples/ and everything from the first `#[cfg(test)]` line of a file (a `#[cfg(test)]` on a one-line `mod x;` or `use ...;` hides only
that item).
Output is deterministic: sorted nodes and edges, no timestamps.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None

VERSION = "1.0.0"
OUT_NAME = "process-view.json"
CONFIG_NAME = "process-view.config.json"
SCHEMA_VERSION = "1.2.0"
SKIP_DIRS = {"target", ".git", "node_modules", "vendor", ".discovery"}
TEST_DIRS = {"tests", "benches", "examples"}
EXCLUDED_CRATES = {"workspace-hack"}
MAX_LABEL_NODE = 80
MAX_LABEL_EDGE = 40

DEFAULT_SIGNALS = [
    ("postgres", r"(?<!:)\bsqlx::|\bPgPool\b|\bPgPoolOptions\b", "sqlx or a Postgres pool type"),
    ("nats", r"\basync_nats::", "async_nats client"),
    ("http-out", r"\breqwest::", "reqwest HTTP client"),
    ("http-in", r"\baxum::serve\b|\baxum::Router\b|\btiny_http::Server\b", "an HTTP server"),
    ("s3", r"\baws_sdk_s3\b|\bobject_store\b", "S3 object storage client"),
    ("vault", r"\bvaultrs\b|/v1/secret", "vault or openbao client"),
    ("otel", r"\bopentelemetry\b", "opentelemetry exporter"),
    ("clickhouse", r"\bclickhouse::", "clickhouse client"),
    ("subprocess", r"\bCommand::new\(", "spawns a child process"),
]
IMAGE_ALIASES = [
    ("pgbouncer", "pgbouncer"), ("postgres", "postgres"), ("pgvector", "postgres"),
    ("nats", "nats"), ("clickhouse", "clickhouse"), ("openbao", "vault"),
    ("vault", "vault"), ("otel", "otel"), ("litellm", "litellm"),
]


class Usage(Exception):
    """Usage or unreadable input (exit 2)."""


def resolve_name(repo: Path, name: str | None) -> str:
    """The repository name the view prints: --name, else the basename of the `origin` remote URL.
    The checkout folder name and HEAD are never used, so a renamed copy of the tree gives the same bytes.
    With neither, refuse (give --name)."""
    if name:
        return name
    try:
        r = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"], capture_output=True, text=True)
        url = r.stdout.strip() if r.returncode == 0 else ""
    except OSError:
        url = ""
    base = re.split(r"[/:\\]", url.rstrip("/\\"))[-1] if url else ""
    if base.endswith(".git"):
        base = base[:-4]
    if not base:
        raise Usage("no --name given and no git remote `origin` to take the repository name from; "
                 "the checkout folder name is not used, so pass --name NAME (the same NAME to `build` and `check`)")
    return base



# ------------------------------------------------------------------ small helpers

def ell(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def norm_name(s: str) -> str:
    return s.replace("-", "_")


def safe_id(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", s)


def list_files(repo: Path) -> list[str]:
    """Repo-relative forward-slash paths of the candidate files."""
    out: list[str] = []
    if (repo / ".git").exists():
        try:
            r = subprocess.run(
                ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                capture_output=True, check=True)
            out = [p for p in r.stdout.decode("utf-8", "replace").split("\0") if p]
        except (OSError, subprocess.CalledProcessError):
            out = []
    if not out:
        for root, dirs, files in os.walk(repo):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for f in files:
                out.append(os.path.relpath(os.path.join(root, f), repo).replace(os.sep, "/"))
    keep = []
    for p in sorted(set(out)):
        if not (repo / p).is_file():
            continue
        if SKIP_DIRS & set(p.split("/")[:-1]):
            continue
        keep.append(p)
    return keep


def is_test_path(p: str) -> bool:
    return bool(TEST_DIRS & set(p.split("/")[:-1]))


def read_text(repo: Path, rel: str) -> str:
    try:
        return (repo / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


_CFG_TEST_RE = re.compile(r"^[ \t]*#\[cfg\(test\)\]", re.M)
_SINGLE_ITEM_RE = re.compile(
    r"\s*(?:#\[[^\]]*\]\s*)*(?:pub(?:\s*\([^)]*\))?\s+)?(?:mod\s+[A-Za-z_]\w*\s*;|use\s[^;]*;)")


def cut_tests(text: str) -> str:
    """Text before the first `#[cfg(test)]` that opens a block of test code. A `#[cfg(test)]` on a
    one-line `mod name;` or `use ...;` only hides that item, so it does not end the product part."""
    for m in _CFG_TEST_RE.finditer(text):
        if _SINGLE_ITEM_RE.match(text, m.end()):
            continue
        return text[: m.start()]
    return text


def scan_rust(text: str) -> tuple[str, str]:
    """Return (code, code_nostr): comments blanked; additionally string contents blanked.
    Newlines are kept, so line numbers survive."""
    n = len(text)
    a: list[str] = []
    b: list[str] = []
    i = 0

    def both(s: str, blank_b: bool = False):
        a.append(s)
        b.append("".join(" " if (blank_b and c != "\n") else c for c in s))

    def blank(s: str):
        z = "".join("\n" if c == "\n" else " " for c in s)
        a.append(z)
        b.append(z)

    raw_re = re.compile(r'b?r(#*)"')
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if two == "//":
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(text[i:j]); i = j
        elif two == "/*":
            depth, j = 1, i + 2
            while j < n and depth:
                if text[j:j + 2] == "/*":
                    depth += 1; j += 2
                elif text[j:j + 2] == "*/":
                    depth -= 1; j += 2
                else:
                    j += 1
            blank(text[i:j]); i = j
        elif c in "rb" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")) and raw_re.match(text, i):
            m = raw_re.match(text, i)
            close = '"' + m.group(1)
            j = text.find(close, m.end())
            j = n if j < 0 else j + len(close)
            both(text[i:m.end()]); both(text[m.end():j - len(close)] if j - len(close) > m.end() else "", True)
            both(text[max(j - len(close), m.end()):j]); i = j
        elif c == '"' or (c == "b" and text[i:i + 2] == 'b"' and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_"))):
            st = i + (1 if c == "b" else 0)
            j = st + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            j = min(j, n - 1)
            both(text[i:st + 1]); both(text[st + 1:j], True); both(text[j:j + 1]); i = j + 1
        elif c == "'":
            m = re.match(r"'(?:\\.[^']*|[^\\'])'", text[i:i + 12])
            if m:
                both(m.group(0), True); i += len(m.group(0))
            else:
                both(c); i += 1
        else:
            both(c); i += 1
    return "".join(a), "".join(b)


# ------------------------------------------------------------------ minimal YAML (compose)

def _balance(s: str) -> int:
    depth, q = 0, ""
    for ch in s:
        if q:
            if ch == q:
                q = ""
        elif ch in "\"'":
            q = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
    return depth


def _strip_comment(line: str) -> str:
    q = ""
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = ""
        elif ch in "\"'":
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return s


def _split_flow(s: str) -> list[str]:
    s = s.strip()
    if s.startswith("["):
        s = s[1:]
    if s.endswith("]"):
        s = s[:-1]
    items, cur, q = [], "", ""
    for ch in s:
        if q:
            cur += ch
            if ch == q:
                q = ""
        elif ch in "\"'":
            q = ch; cur += ch
        elif ch == ",":
            items.append(cur); cur = ""
        else:
            cur += ch
    if cur.strip():
        items.append(cur)
    return [_unquote(x) for x in items if x.strip()]


def yaml_lines(text: str) -> list[tuple[int, str, int]]:
    """(indent, text, 1-based line) with comments and blanks dropped, flow lists joined."""
    raw = text.split("\n")
    out: list[tuple[int, str, int]] = []
    i = 0
    while i < len(raw):
        line = _strip_comment(raw[i])
        if not line.strip() or line.strip() in ("---", "..."):
            i += 1
            continue
        indent = len(line) - len(line.lstrip(" "))
        txt = line.strip()
        start = i + 1
        depth = _balance(txt)
        while depth > 0 and i + 1 < len(raw):
            i += 1
            nxt = _strip_comment(raw[i]).strip()
            if nxt:
                txt += " " + nxt
                depth = _balance(txt)
        out.append((indent, txt, start))
        i += 1
    return out


def _scalar(val: str):
    val = val.strip()
    if val.startswith("["):
        return [(0, x) for x in _split_flow(val)]
    return _unquote(val)


def _parse_block(lines, i, ind):
    n = len(lines)
    if i >= n:
        return None, i
    if lines[i][1].startswith("["):
        return [(lines[i][2], x) for x in _split_flow(lines[i][1])], i + 1
    if lines[i][1] == "-" or lines[i][1].startswith("- "):
        items = []
        while i < n and lines[i][0] == ind and (lines[i][1] == "-" or lines[i][1].startswith("- ")):
            items.append((lines[i][2], _unquote(lines[i][1][1:].strip())))
            i += 1
            while i < n and lines[i][0] > ind:
                i += 1
        return items, i
    d = {}
    key_re = re.compile(r'^("[^"]+"|\'[^\']+\'|[^\s:][^:]*?)\s*:(?:\s+(.*))?$')
    while i < n and lines[i][0] == ind and not (lines[i][1] == "-" or lines[i][1].startswith("- ")):
        m = key_re.match(lines[i][1])
        ln = lines[i][2]
        i += 1
        if not m:
            continue
        key, val = _unquote(m.group(1)), (m.group(2) or "").strip()
        if val and val[0] in "|>":
            while i < n and lines[i][0] > ind:
                i += 1
            d[key] = (ln, "")
        elif val:
            v = _scalar(val)
            if isinstance(v, list):
                v = [(ln, x) for _, x in v]
            d[key] = (ln, v)
        elif i < n and (lines[i][0] > ind or (lines[i][0] == ind and (lines[i][1] == "-" or lines[i][1].startswith("- ")))):
            child, i = _parse_block(lines, i, lines[i][0])
            d[key] = (ln, child)
        else:
            d[key] = (ln, None)
    while i < n and lines[i][0] > ind:
        i += 1
    return d, i


def parse_yaml(text: str) -> dict:
    lines = yaml_lines(text)
    if not lines:
        return {}
    d, _ = _parse_block(lines, 0, lines[0][0])
    return d if isinstance(d, dict) else {}


def _tokens(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        try:
            import shlex
            return shlex.split(v)
        except ValueError:
            return v.split()
    if isinstance(v, list):
        return [x for _, x in v]
    return []


def parse_compose(rel: str, text: str, repo: Path) -> list[dict]:
    """Services of one compose file: dicts with name, line, image, tokens, dockerfile, depends."""
    tree = parse_yaml(text)
    svcs = tree.get("services")
    out = []
    if not svcs or not isinstance(svcs[1], dict):
        return out
    base = os.path.dirname(rel)
    for name, (ln, body) in sorted(svcs[1].items()):
        if not isinstance(body, dict):
            continue
        img = body.get("image", (0, ""))[1]
        toks = _tokens(body.get("command", (0, None))[1]) + _tokens(body.get("entrypoint", (0, None))[1])
        dockerfile = None
        b = body.get("build", (0, None))[1]
        if isinstance(b, dict):
            ctx = b.get("context", (0, "."))[1] or "."
            df = b.get("dockerfile", (0, "Dockerfile"))[1] or "Dockerfile"
            dockerfile = os.path.normpath(os.path.join(base, ctx, df)).replace(os.sep, "/")
        elif isinstance(b, str):
            dockerfile = os.path.normpath(os.path.join(base, b, "Dockerfile")).replace(os.sep, "/")
        dep = body.get("depends_on", (0, None))[1]
        depends = []
        if isinstance(dep, dict):
            depends = [(k, v[0]) for k, v in sorted(dep.items())]
        elif isinstance(dep, list):
            depends = [(x, l) for l, x in dep]
        out.append({"name": name, "file": rel, "line": ln, "image": img if isinstance(img, str) else "",
                    "tokens": toks, "dockerfile": dockerfile, "depends": depends})
    return out


def dockerfile_tokens(repo: Path, rel: str | None) -> list[str]:
    if not rel:
        return []
    toks: list[str] = []
    for raw in read_text(repo, rel).split("\n"):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        for m in re.finditer(r"--bin[ =]+([A-Za-z0-9_.-]+)", line):
            toks.append(m.group(1))
        if re.match(r"(ENTRYPOINT|CMD)\b", line, re.I):
            toks += re.findall(r"[A-Za-z0-9_./-]+", line)[1:]
    return toks


# ------------------------------------------------------------------ metadata

class Meta:
    """Workspace facts: packages, bin targets, direct workspace dependency edges."""

    def __init__(self):
        self.root = ""            # workspace root (absolute) used to relativize paths
        self.pkgs = {}            # name -> {dir, manifest, lib (ident|None), lib_src, bins:[(name, src)], deps:[name]}
        self.resolution = "static"
        self.source = ""


def _rel(path: str, root: str) -> str:
    try:
        return os.path.relpath(path, root).replace(os.sep, "/")
    except ValueError:
        return path


def meta_from_json(data: dict, source: str) -> Meta:
    m = Meta()
    m.source = source
    m.root = data.get("workspace_root") or ""
    members = set(data.get("workspace_members") or [p["id"] for p in data.get("packages", [])])
    byid = {p["id"]: p for p in data.get("packages", [])}
    if not m.root:
        raise Usage("metadata has no workspace_root")
    for pid in sorted(members):
        p = byid.get(pid)
        if not p:
            continue
        mdir = _rel(os.path.dirname(p["manifest_path"]), m.root)
        lib = next((t for t in p["targets"] if set(t["kind"]) & {"lib", "rlib", "proc-macro", "cdylib", "dylib", "staticlib"}), None)
        bins = [(t["name"], _rel(t["src_path"], m.root)) for t in p["targets"] if "bin" in t["kind"]]
        m.pkgs[p["name"]] = {"dir": "" if mdir == "." else mdir, "manifest": _rel(p["manifest_path"], m.root),
                             "lib": norm_name(lib["name"]) if lib else None,
                             "lib_src": _rel(lib["src_path"], m.root) if lib else None,
                             "bins": sorted(bins), "deps": [], "pid": pid}
    ids = {v["pid"]: k for k, v in m.pkgs.items()}
    resolve = data.get("resolve")
    if resolve and resolve.get("nodes"):
        for node in resolve["nodes"]:
            name = ids.get(node["id"])
            if name is None:
                continue
            deps = set()
            for d in node.get("deps", []):
                tgt = ids.get(d["pkg"])
                kinds = d.get("dep_kinds") or [{"kind": None}]
                if tgt and any(k.get("kind") is None for k in kinds):
                    deps.add(tgt)
            m.pkgs[name]["deps"] = sorted(deps)
    else:
        bydir = {os.path.normpath(os.path.join(m.root, v["dir"])): k for k, v in m.pkgs.items()}
        for pid in members:
            p = byid.get(pid)
            if not p:
                continue
            deps = set()
            for d in p.get("dependencies", []):
                if d.get("kind") in ("dev", "build") or not d.get("path"):
                    continue
                tgt = bydir.get(os.path.normpath(d["path"]))
                if tgt:
                    deps.add(tgt)
            m.pkgs[p["name"]]["deps"] = sorted(deps)
    return m


def meta_from_cargo_toml(repo: Path) -> Meta:
    """Fallback: read Cargo.toml files. Every edge from this source is `inferred`."""
    if tomllib is None:
        raise Usage("no cargo metadata and no tomllib to read Cargo.toml with")
    root_toml = repo / "Cargo.toml"
    try:
        root = tomllib.loads(root_toml.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Usage(f"cannot read {root_toml}: {e}")
    ws = root.get("workspace") or {}
    patterns = ws.get("members") or ([""] if "package" in root else [])
    dirs: list[str] = []
    for pat in patterns:
        if any(ch in pat for ch in "*?["):
            dirs += sorted(str(p.relative_to(repo)).replace(os.sep, "/") for p in repo.glob(pat) if (p / "Cargo.toml").is_file())
        else:
            dirs.append(pat.strip("/"))
    wsdeps = ws.get("dependencies") or {}
    m = Meta()
    m.resolution = "inferred"
    m.source = "Cargo.toml"
    m.root = str(repo)
    parsed = {}
    for d in dirs:
        mf = (repo / d / "Cargo.toml") if d else root_toml
        try:
            t = tomllib.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "package" not in t:
            continue
        parsed[d] = t
    for d, t in parsed.items():
        name = t["package"]["name"]
        base = d + "/" if d else ""
        lib_t = t.get("lib") or {}
        lib_path = lib_t.get("path") or "src/lib.rs"
        has_lib = (repo / base / lib_path).is_file()
        bins = []
        for b in t.get("bin", []) or []:
            bins.append((b.get("name") or name, base + (b.get("path") or f"src/bin/{b.get('name')}.rs")))
        seen = {p for _, p in bins}
        if (repo / base / "src/main.rs").is_file() and base + "src/main.rs" not in seen:
            bins.append((name, base + "src/main.rs"))
        bd = repo / base / "src" / "bin"
        if bd.is_dir():
            for f in sorted(bd.iterdir()):
                if f.suffix == ".rs" and base + f"src/bin/{f.name}" not in seen:
                    bins.append((f.stem, base + f"src/bin/{f.name}"))
                elif f.is_dir() and (f / "main.rs").is_file() and base + f"src/bin/{f.name}/main.rs" not in seen:
                    bins.append((f.name, base + f"src/bin/{f.name}/main.rs"))
        m.pkgs[name] = {"dir": d, "manifest": base + "Cargo.toml",
                        "lib": norm_name(lib_t.get("name") or name) if has_lib else None,
                        "lib_src": base + lib_path if has_lib else None,
                        "bins": sorted(set(bins)), "deps": [], "pid": name}
    bydir = {os.path.normpath(d): t["package"]["name"] for d, t in parsed.items()}
    for d, t in parsed.items():
        name = t["package"]["name"]
        deps = set()
        for key, spec in (t.get("dependencies") or {}).items():
            path = None
            if isinstance(spec, dict):
                path = spec.get("path")
                if spec.get("workspace") and isinstance(wsdeps.get(key), dict):
                    wp = wsdeps[key].get("path")
                    path = os.path.relpath(os.path.join(str(repo), wp), os.path.join(str(repo), d)) if wp else None
                pkgname = spec.get("package") or key
            else:
                pkgname = key
            tgt = None
            if path:
                tgt = bydir.get(os.path.normpath(os.path.join(d, path)))
            if tgt is None and pkgname in m.pkgs and isinstance(spec, dict) and (spec.get("path") or spec.get("workspace")):
                tgt = pkgname
            if tgt:
                deps.add(tgt)
        m.pkgs[name]["deps"] = sorted(deps)
    return m


def load_meta(repo: Path, metadata_file: str | None) -> Meta:
    """cargo metadata (a saved file, or `cargo` looked up on PATH; `$HOME/.cargo/bin` is searched only after every PATH entry),
    else Cargo.toml read directly. The mode is recorded as meta.link_source, so `check` can tell a mode change from drift."""
    if metadata_file:
        try:
            data = json.loads(Path(metadata_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise Usage(f"cannot read metadata {metadata_file}: {e}")
        return meta_from_json(data, "metadata file")
    env = dict(os.environ)
    home = env.get("HOME", "")
    if home:  # fallback only: the caller's PATH wins, and no entry without a HOME
        env["PATH"] = env.get("PATH", "") + os.pathsep + os.path.join(home, ".cargo", "bin")
    try:
        r = subprocess.run(["cargo", "metadata", "--format-version", "1"], cwd=str(repo), env=env,
                           capture_output=True, timeout=300)
        if r.returncode == 0:
            m = meta_from_json(json.loads(r.stdout), "cargo metadata")
            m.root = str(Path(m.root))
            return m
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return meta_from_cargo_toml(repo)


# ------------------------------------------------------------------ rust references

IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
USE_RE = re.compile(r"(?<![A-Za-z0-9_])(pub(?:\s*\([^)]*\))?\s+)?use\s+([^;]+);")
CHAIN_RE = re.compile(r"(?<![A-Za-z0-9_:])(?:::)?(" + IDENT + r"(?:\s*::\s*" + IDENT + r")+)")
MOD_RE = re.compile(r"((?:#\[[^\]]*\]\s*)*)(?<![A-Za-z0-9_])(?:pub(?:\s*\([^)]*\))?\s+)?mod\s+(" + IDENT + r")\s*;")


def expand_use(tree: str) -> list[tuple[list[str], str]]:
    """Expand a use tree into (segments, bound name) pairs; a glob is (segments + ['*'], '*')."""
    s = tree.strip()
    res: list[tuple[list[str], str]] = []
    n = len(s)

    def ws(i):
        while i < n and s[i].isspace():
            i += 1
        return i

    def walk(i, prefix):
        segs: list[str] = []
        while True:
            i = ws(i)
            if i >= n:
                return i
            if s.startswith("::", i) and not segs:
                i += 2
                continue
            if s[i] == "{":
                i += 1
                while True:
                    i = ws(i)
                    if i >= n:
                        return i
                    if s[i] == "}":
                        return i + 1
                    j = walk(i, prefix + segs)
                    if j == i:
                        j += 1
                    i = ws(j)
                    if i < n and s[i] == ",":
                        i += 1
            if s[i] == "*":
                res.append((prefix + segs + ["*"], "*"))
                return i + 1
            m = re.compile(IDENT).match(s, i)
            if not m:
                return i + 1
            segs.append(m.group(0))
            i = ws(m.end())
            if s.startswith("::", i):
                i += 2
                continue
            alias = None
            m2 = re.compile(r"as\s+(" + IDENT + r"|_)").match(s, i)
            if m2:
                alias = m2.group(1)
                i = m2.end()
            full = prefix + segs
            if full[-1] == "self" and len(full) > 1:
                full = full[:-1]
            res.append((full, alias or full[-1]))
            return i

    i = 0
    while i < n:
        j = walk(i, [])
        i = j if j > i else i + 1
        i = ws(i)
        if i < n and s[i] == ",":
            i += 1
    return res


class RustFile:
    __slots__ = ("rel", "code", "nostr", "refs_lines", "uses", "chains", "mods", "reexports", "globs")

    def __init__(self, rel: str, code: str, nostr: str, cut: int):
        self.rel = rel
        # module declarations are read from the whole file (a `#[cfg(test)] mod` in the middle of a
        # declaration list must not hide the modules after it); everything else stops at the cut
        self.mods = [m.group(2) for m in MOD_RE.finditer(nostr)
                     if not re.search(r"cfg\(\s*test\s*\)", m.group(1))]
        code, nostr = code[:cut], nostr[:cut]
        self.code = code
        self.nostr = nostr
        self.uses: list[tuple[list[str], str]] = []       # private use: (segs, bound)
        self.reexports: dict[str, list[str]] = {}
        self.globs: list[list[str]] = []
        body = nostr
        for m in USE_RE.finditer(nostr):
            pairs = expand_use(m.group(2))
            if m.group(1):
                for segs, name in pairs:
                    if name == "*":
                        self.globs.append(segs[:-1])
                    else:
                        self.reexports[name] = segs
            else:
                self.uses += [(s, nm) for s, nm in pairs]
        body = USE_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), nostr)
        self.chains = [re.sub(r"\s+", "", m.group(1)).split("::") for m in CHAIN_RE.finditer(body)]


class RustIndex:
    """Module trees per crate root and the reachability closure."""

    def __init__(self, repo: Path, meta: Meta, files: set[str]):
        self.repo = repo
        self.meta = meta
        self.files = files
        self.cache: dict[str, RustFile] = {}
        self.trees: dict[str, dict[tuple, str]] = {}      # root file -> {modpath: file}
        self.ctx: dict[str, tuple[str, tuple]] = {}       # file -> (root, modpath); first writer wins
        self.lib_roots = {v["lib"]: v["lib_src"] for v in meta.pkgs.values() if v["lib"] and v["lib_src"]}
        roots = set(self.lib_roots.values())
        self.bin_roots = {src for v in meta.pkgs.values() for _, src in v["bins"]}
        for v in meta.pkgs.values():
            roots |= {src for _, src in v["bins"]}
        for r in sorted(roots):
            if r in files:
                self.build_tree(r)

    def get(self, rel: str) -> RustFile | None:
        if rel not in self.files:
            return None
        f = self.cache.get(rel)
        if f is None:
            text = read_text(self.repo, rel)
            code, nostr = scan_rust(text)
            f = RustFile(rel, code, nostr, len(cut_tests(text)))
            self.cache[rel] = f
        return f

    def build_tree(self, root: str):
        tree: dict[tuple, str] = {(): root}
        self.trees[root] = tree
        queue = [((), root)]
        while queue:
            mp, f = queue.pop(0)
            self.ctx.setdefault(f, (root, mp))
            rf = self.get(f)
            if rf is None:
                continue
            d = os.path.dirname(f)
            base = os.path.basename(f)
            modrs = base in ("mod.rs",) or f == root
            for name in rf.mods:
                child_dir = d if modrs else os.path.join(d, base[:-3])
                for cand in (os.path.join(child_dir, name + ".rs"), os.path.join(child_dir, name, "mod.rs")):
                    cand = cand.replace(os.sep, "/")
                    if cand in self.files and (mp + (name,)) not in tree:
                        tree[mp + (name,)] = cand
                        queue.append((mp + (name,), cand))
                        break

    def resolve(self, root: str, mp: tuple, segs: list[str], depth: int = 0) -> set[str]:
        if not segs or depth > 4:
            return set()
        s0 = segs[0]
        tree = self.trees.get(root, {})
        if s0 == "crate":
            troot, base, rest = root, (), segs[1:]
        elif s0 == "self":
            troot, base, rest = root, mp, segs[1:]
        elif s0 == "super":
            base, rest = mp, segs
            while rest and rest[0] == "super":
                base, rest = base[:-1], rest[1:]
            troot = root
        elif s0 in self.lib_roots and self.lib_roots[s0] in self.trees:
            troot, base, rest = self.lib_roots[s0], (), segs[1:]
        elif (mp + (s0,)) in tree:
            troot, base, rest = root, mp + (s0,), segs[1:]
        else:
            return set()
        t = self.trees.get(troot, {})
        cur = base
        i = 0
        while i < len(rest) and (cur + (rest[i],)) in t:
            cur += (rest[i],)
            i += 1
        f = t.get(cur)
        if f is None:
            return set()
        remaining = rest[i:]
        if not remaining:
            return {f}
        rf = self.get(f)
        if rf is not None and remaining[0] in rf.reexports:
            got = self.resolve(troot, cur, rf.reexports[remaining[0]] + remaining[1:], depth + 1)
            if got:
                return got
        out = {f}
        if rf is not None and remaining[0] not in rf.reexports:
            for g in rf.globs:
                out |= self.resolve(troot, cur, g, depth + 1)
        return out

    def refs(self, f: str) -> set[str]:
        """Files a reached file `f` references."""
        rf = self.get(f)
        if rf is None or f not in self.ctx:
            return set()
        root, mp = self.ctx[f]
        out: set[str] = set()
        alias: dict[str, list[str]] = {}
        for segs, name in rf.uses:
            if name == "*":
                continue
            alias.setdefault(name, segs)
            out |= self.resolve(root, mp, segs)
        for segs, name in rf.uses:
            if name == "*":
                out |= self.resolve(root, mp, segs[:-1])
        for segs in rf.chains:
            if segs[0] in alias and segs[0] not in ("crate", "self", "super"):
                segs = alias[segs[0]] + segs[1:]
            out |= self.resolve(root, mp, segs)
        if f == root and f in self.bin_roots:
            for name in rf.mods:
                out |= {self.trees[root][(name,)]} if (name,) in self.trees[root] else set()
        return out

    def closure(self, start: str) -> list[str]:
        seen = {start}
        todo = [start]
        while todo:
            f = todo.pop()
            for g in sorted(self.refs(f)):
                if g not in seen:
                    seen.add(g)
                    todo.append(g)
        return sorted(seen)


# ------------------------------------------------------------------ function-level reachability

KEYWORDS = {"if", "else", "match", "while", "for", "loop", "return", "let", "mut", "ref", "move", "async", "await",
            "fn", "impl", "trait", "struct", "enum", "type", "use", "mod", "pub", "crate", "self", "super", "Self",
            "where", "as", "in", "dyn", "const", "static", "unsafe", "extern", "break", "continue", "true", "false"}
_TOKEN_RE = re.compile(r"(\.\s*)?((?<![A-Za-z0-9_])[A-Za-z_]\w*(?:\s*::\s*[A-Za-z_]\w*)*)(?![A-Za-z0-9_])")
_FN_RE = re.compile(r"(?<![A-Za-z0-9_])fn\s+([A-Za-z_]\w*)")
_BLOCK_RE = re.compile(r"(?<![A-Za-z0-9_])(impl|trait)\b")


class FnDef:
    __slots__ = ("file", "name", "quals", "start", "end", "open", "tokens", "id")

    def __init__(self, file, name, quals, start, open_, end):
        self.file, self.name, self.quals, self.start, self.open, self.end = file, name, quals, start, open_, end
        self.tokens = None
        self.id = (file, start)


class FnGraph:
    """Name-based call graph over the Rust fns of a set of files. A fn is a definition `fn name`
    with a body; its qualifiers are the type and trait of the `impl`/`trait` block it sits in. A
    fn reaches every fn its text names (a call `f(`, `path::f(`, `.f(`, or a path used as a value,
    as a handler is): a bare or lowercase-path name matches the free fns of that name, `Type::f`
    and `Self::f` the fns of that type or trait, `.f` the fns that sit in an impl or trait block.
    A capitalised qualifier that no impl defines (`String::new`) matches nothing."""

    def __init__(self, idx: "RustIndex", files: list[str]):
        self.idx = idx
        self.defs: dict[str, list[FnDef]] = {}               # file -> fns
        self.by_name: dict[str, list[FnDef]] = defaultdict(list)
        for f in files:
            rf = idx.get(f)
            if rf is None:
                continue
            ds = self._parse(f, rf)
            self.defs[f] = ds
            for d in ds:
                self.by_name[d.name].append(d)

    @staticmethod
    def _parse(f: str, rf: RustFile) -> list[FnDef]:
        ns = rf.nostr
        match: dict[int, int] = {}
        stack: list[int] = []
        for m in re.finditer(r"[{}]", ns):
            if m.group(0) == "{":
                stack.append(m.start())
            elif stack:
                match[stack.pop()] = m.start()
        blocks = []                                            # (open, end, {names})
        for m in _BLOCK_RE.finditer(ns):
            i = m.end()
            depth = 0
            while i < len(ns):
                c = ns[i]
                if c in "([":
                    depth += 1
                elif c in ")]":
                    depth -= 1
                elif depth <= 0 and c in "{;":
                    break
                i += 1
            if i >= len(ns) or ns[i] != "{" or i not in match:
                continue
            head = ns[m.end():i]
            names = set()
            if m.group(1) == "trait":
                tm = re.match(r"\s*([A-Za-z_]\w*)", head)
                if tm:
                    names.add(tm.group(1))
            else:
                head = re.sub(r"(?<![A-Za-z0-9_])where\b.*", "", head, flags=re.S)
                parts = re.split(r"(?<![A-Za-z0-9_])for(?![A-Za-z0-9_])", head, maxsplit=1)
                if len(parts) == 2:
                    parts = [parts[1], parts[0]]
                else:
                    parts = [re.sub(r"^\s*<(?:[^<>]|<[^<>]*>)*>", "", parts[0])]
                for part in parts:
                    pm = re.match(r"\s*&?\s*(?:mut\s+)?(?:dyn\s+)?((?:[A-Za-z_]\w*\s*::\s*)*[A-Za-z_]\w*)", part)
                    if pm:
                        names.add(re.split(r"\s*::\s*", pm.group(1))[-1])
            blocks.append((i, match[i], names))
        out = []
        for m in _FN_RE.finditer(ns):
            i = m.end()
            depth = 0
            while i < len(ns):
                c = ns[i]
                if c in "([":
                    depth += 1
                elif c in ")]":
                    depth -= 1
                elif depth <= 0 and c in "{;":
                    break
                i += 1
            if i >= len(ns) or ns[i] != "{" or i not in match:
                continue
            quals: set[str] = set()
            inner = None
            for bo, be, names in blocks:
                if bo < m.start() and match.get(bo, -1) >= i and (inner is None or bo > inner):
                    inner, quals = bo, set(names)
            out.append(FnDef(f, m.group(1), frozenset(quals), m.start(), i, match[i]))
        return out

    def tokens(self, d: FnDef) -> list[tuple[bool, list[str]]]:
        if d.tokens is None:
            body = self.idx.get(d.file).nostr[d.open:d.end + 1]
            out = []
            for m in _TOKEN_RE.finditer(body):
                segs = [x.strip() for x in re.split(r"\s*::\s*", m.group(2))]
                if segs[-1] in KEYWORDS and len(segs) == 1:
                    continue
                out.append((bool(m.group(1)), segs))
            d.tokens = out
        return d.tokens

    def callees(self, d: FnDef) -> list[FnDef]:
        out = []
        for dot, segs in self.tokens(d):
            name = segs[-1]
            cands = self.by_name.get(name)
            if not cands:
                continue
            if dot:
                hit = [c for c in cands if c.quals]
            elif len(segs) == 1:
                hit = [c for c in cands if not c.quals]
            else:
                q = segs[-2]
                if q == "Self":
                    hit = [c for c in cands if c.quals & d.quals]
                elif q[:1].isupper():
                    hit = [c for c in cands if q in c.quals]
                else:
                    hit = [c for c in cands if not c.quals]
            out += hit
        return out

    def reach(self, entry_file: str) -> list[FnDef] | None:
        """Fns reachable from the free `fn main` of `entry_file`; None when it has none."""
        start = [d for d in self.defs.get(entry_file, []) if d.name == "main" and not d.quals]
        if not start:
            return None
        seen = {d.id: d for d in start}
        todo = list(start)
        while todo:
            d = todo.pop()
            for c in self.callees(d):
                if c.id not in seen:
                    seen[c.id] = c
                    todo.append(c)
        return sorted(seen.values(), key=lambda d: d.id)

    def view(self, f: str, reached: list[FnDef], own: bool) -> str | None:
        """The code of `f` with every fn that is not reached blanked (newlines kept). Item-level
        text (statics, signatures of types, attributes) counts only for the binary's own file or a
        file with a reached fn. A `use` statement counts when reached code uses a name it binds."""
        rf = self.idx.get(f)
        ds = self.defs.get(f, [])
        mine = {d.id for d in reached if d.file == f}
        if not mine and not own:
            return None
        code = rf.code
        owner: list[int] = [-1] * len(code)
        for k, d in enumerate(sorted(ds, key=lambda d: d.start)):
            for i in range(d.start, min(d.end + 1, len(code))):
                owner[i] = k
        ordered = sorted(ds, key=lambda d: d.start)
        keep = [(o >= 0 and ordered[o].id in mine) or o < 0 for o in owner]
        out = [c if k else (" " if c != "\n" else "\n") for c, k in zip(code, keep)]
        used: set[str] = set()
        for d in reached:
            if d.file == f:
                used |= set(re.findall(r"[A-Za-z_]\w*", rf.nostr[d.open:d.end + 1]))
        item_text = "".join(c if (owner[i] < 0) else " " for i, c in enumerate(rf.nostr))
        used |= set(re.findall(r"[A-Za-z_]\w*", USE_RE.sub(" ", item_text)))
        for m in USE_RE.finditer(rf.nostr):
            if owner[m.start()] >= 0:
                continue                         # a use inside a fn body follows that fn
            pairs = expand_use(m.group(2))
            if not any(nm == "*" or nm in used for _, nm in pairs):
                for i in range(m.start(), m.end()):
                    if code[i] != "\n":
                        out[i] = " "
        return "".join(out)


# ------------------------------------------------------------------ config

def load_config(out_dir: Path) -> tuple[list[tuple[str, str, str]], dict[str, str]]:
    signals = list(DEFAULT_SIGNALS)
    exempt: dict[str, str] = {}
    p = out_dir / CONFIG_NAME
    if not p.is_file():
        return signals, exempt
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Usage(f"cannot read {p}: {e}")
    for s in cfg.get("signals", []):
        if not all(isinstance(s.get(k), str) and s.get(k) for k in ("service", "regex", "why")):
            raise Usage(f"{p}: a signal needs service, regex and why")
        try:
            re.compile(s["regex"])
        except re.error as e:
            raise Usage(f"{p}: bad regex {s['regex']!r}: {e}")
        if s.get("replace"):
            signals = [x for x in signals if x[0] != s["service"]]
        signals.append((s["service"], s["regex"], s["why"]))
    for e in cfg.get("exempt", []):
        if not (isinstance(e.get("bin"), str) and e["bin"] and isinstance(e.get("why"), str) and e["why"].strip()):
            raise Usage(f"{p}: an exemption needs bin and a non-empty why")
        exempt[e["bin"]] = e["why"]
    return signals, exempt


# ------------------------------------------------------------------ derivation

def dep_line(manifest: str, dep: str) -> int:
    sec = ""
    for i, line in enumerate(manifest.split("\n"), 1):
        h = re.match(r"\s*\[([^\]]+)\]\s*$", line)
        if h:
            sec = h.group(1)
            m = re.match(r"(?:target\..*\.)?dependencies\.([A-Za-z0-9_-]+)$", sec)
            if m and m.group(1) == dep:
                return i
            continue
        if re.search(r"(^|\.)dependencies$", sec) and "dev-" not in sec and "build-" not in sec:
            if re.match(r"\s*" + re.escape(dep) + r"\s*(=|\.)", line):
                return i
    return 1


def name_line(manifest: str) -> int:
    in_pkg = False
    for i, line in enumerate(manifest.split("\n"), 1):
        if re.match(r"\s*\[package\]", line):
            in_pkg = True
        elif re.match(r"\s*\[", line):
            in_pkg = False
        elif in_pkg and re.match(r"\s*name\s*=", line):
            return i
    return 1


def fn_main_line(text: str) -> int:
    m = re.search(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+main\b", text, re.M)
    return text[: m.start()].count("\n") + 1 if m else 1


def match_bin(tokens: list[str], bins: dict[str, str]) -> set[str]:
    """bins: normalized name -> target name."""
    found = set()
    for t in tokens:
        b = norm_name(os.path.basename(t))
        if b in bins:
            found.add(bins[b])
    return found


def alias_service(image: str, name: str) -> str | None:
    for hay in (image.lower(), name.lower()):
        for needle, canon in IMAGE_ALIASES:
            if needle in hay:
                return canon
    return None


def derive(repo: Path, out_dir: Path, metadata_file: str | None, reach: str, name: str | None = None) -> dict:
    meta = load_meta(repo, metadata_file)
    signals, exempt = load_config(out_dir)
    sig_re = [(svc, re.compile(rx), why) for svc, rx, why in signals]
    files_all = list_files(repo)
    product = {p for p in files_all if p.endswith(".rs") and not is_test_path(p)}
    idx = RustIndex(repo, meta, product)
    res = meta.resolution

    pkgs = {k: v for k, v in meta.pkgs.items() if k not in EXCLUDED_CRATES}
    manifests = {k: read_text(repo, v["manifest"]) for k, v in pkgs.items()}

    # binaries
    bins = []  # dicts
    for pk in sorted(pkgs):
        for bname, src in pkgs[pk]["bins"]:
            bins.append({"name": bname, "pkg": pk, "src": src,
                         "id": f"bin:{norm_name(pk)}::bin::{safe_id(bname)}"})
    bins.sort(key=lambda b: b["id"])

    nodes: dict[str, dict] = {}
    edges: dict[str, dict] = {}

    def add_edge(src, dst, kind, evidence, label="", resolution="static", extra_ev=None):
        eid = f"edge:{kind}:{src}:{dst}"
        e = edges.get(eid)
        if e is None:
            e = {"id": eid, "source": src, "target": dst, "kind": kind, "status": "context",
                 "resolution": resolution, "evidence": []}
            if label:
                e["label"] = ell(label, MAX_LABEL_EDGE)
            edges[eid] = e
        elif resolution == "inferred" and e["resolution"] == "static":
            pass
        for ev in evidence:
            if ev not in e["evidence"]:
                e["evidence"].append(ev)
        return e

    def src_ev(path, line, note=""):
        ev = {"tier": "source", "path": path, "line": max(1, line)}
        if note:
            ev["note"] = note
        return ev

    # links: crates reachable from some bin
    crate_ids = {k: f"crate:{safe_id(k)}" for k in pkgs if pkgs[k]["lib"]}
    reach_crates: set[str] = set()
    link_edges: list[tuple] = []

    def trans(pk: str) -> set[str]:
        seen, todo = set(), [pk]
        while todo:
            c = todo.pop()
            for d in pkgs[c]["deps"] if c in pkgs else []:
                if d in pkgs and d not in seen:
                    seen.add(d)
                    todo.append(d)
        return seen

    direct: dict[str, list[str]] = {}
    transitive: dict[str, list[str]] = {}
    for b in bins:
        pk = b["pkg"]
        own = [pk] if pkgs[pk]["lib"] else []
        dd = [d for d in pkgs[pk]["deps"] if d in crate_ids and d != pk]
        direct[b["id"]] = sorted(set(own + dd))
        transitive[b["id"]] = sorted(({c for c in own} | {d for d in trans(pk) if d in crate_ids} |
                                      ({pk} if own else set())) & set(crate_ids))
        for c in direct[b["id"]]:
            if c == pk:
                add_edge(b["id"], crate_ids[c], "links",
                         [src_ev(pkgs[pk]["manifest"], name_line(manifests[pk]), "own library of the package")],
                         resolution=res)
            else:
                add_edge(b["id"], crate_ids[c], "links",
                         [src_ev(pkgs[pk]["manifest"], dep_line(manifests[pk], c), "dependency")], resolution=res)
        reach_crates |= set(transitive[b["id"]])
    for c in sorted(reach_crates):
        for d in pkgs[c]["deps"]:
            if d in crate_ids and d != c:
                add_edge(crate_ids[c], crate_ids[d], "links",
                         [src_ev(pkgs[c]["manifest"], dep_line(manifests[c], d), "dependency")], resolution=res)

    # connections
    svc_first: dict[str, dict] = {}
    bin_services: dict[str, set[str]] = defaultdict(set)
    reached_files: dict[str, list[str]] = {}
    inferred_reach: dict[str, bool] = {}
    fgraph_cache: dict[tuple, FnGraph] = {}
    reach_kind: dict[str, str] = {}
    fn_counts: dict[str, int] = {}
    for b in bins:
        use_all = reach == "all" or b["src"] not in product
        if use_all:
            fs = {b["src"]} if b["src"] in product else set()
            for c in transitive[b["id"]] + ([b["pkg"]] if pkgs[b["pkg"]]["lib"] else []):
                d = pkgs[c]["dir"]
                pref = (d + "/" if d else "") + "src/"
                fs |= {p for p in product if p.startswith(pref)}
            files = sorted(fs)
        else:
            files = idx.closure(b["src"])
        kind = "all" if use_all else "module"
        views: dict[str, str] = {}
        if not use_all and reach == "closure":
            key = tuple(files)
            fg = fgraph_cache.get(key)
            if fg is None:
                fg = fgraph_cache[key] = FnGraph(idx, files)
            fns = fg.reach(b["src"])
            if fns is not None:
                kind = "function"
                fn_counts[b["id"]] = len(fns)
                for p in files:
                    v = fg.view(p, fns, p == b["src"])
                    if v is not None:
                        views[p] = v
                files = sorted(views)
            else:
                kind = "module-fallback"
        reached_files[b["id"]] = files
        inferred_reach[b["id"]] = kind in ("all", "module-fallback")
        reach_kind[b["id"]] = kind
        order = sorted(files, key=lambda p: (p != b["src"], p))
        for svc, rx, why in sig_re:
            hit = None
            nfiles = 0
            for p in order:
                rf = idx.get(p)
                if rf is None:
                    continue
                text = views[p] if kind == "function" else rf.code
                for i, line in enumerate(text.split("\n"), 1):
                    if rx.search(line):
                        nfiles += 1
                        if hit is None:
                            hit = (p, i)
                        break
            if hit:
                what = {"function": "reach: function", "module": "reach: module", "all": "reach: all files of linked crates",
                        "module-fallback": "reach: module (no fn main in the binary file)"}[kind]
                ev = src_ev(hit[0], hit[1], ell(f"{why}; {what}; {nfiles} reached file(s) match", 120))
                add_edge(b["id"], f"service:{svc}", "connects", [ev],
                         resolution="inferred" if inferred_reach[b["id"]] else "static")
                bin_services[b["id"]].add(svc)
                svc_first.setdefault(svc, {"ev": ev, "rx": rx.pattern})

    # compose
    compose_files = [p for p in files_all if re.match(r"(docker-)?compose[^/]*\.ya?ml$", os.path.basename(p))
                     and (os.path.basename(p).startswith("docker-compose") or "deploy" in p.split("/"))]
    bin_by_norm = {norm_name(b["name"]): b["name"] for b in bins}
    bin_ids = {b["name"]: b["id"] for b in bins}
    compose_bin: dict[str, list[str]] = defaultdict(list)       # bin name -> ["file:service"]
    svc_members: dict[str, list[str]] = defaultdict(list)
    svc_ev: dict[str, dict] = {}
    comp_node: dict[tuple, str] = {}
    comp_services = []
    for cf in compose_files:
        comp_services += parse_compose(cf, read_text(repo, cf), repo)
    for s in comp_services:
        toks = s["tokens"] + dockerfile_tokens(repo, s["dockerfile"])
        hit = match_bin(toks, bin_by_norm)
        key = (s["file"], s["name"])
        if hit:
            for bn in sorted(hit):
                compose_bin[bn].append(f"{s['file']}:{s['name']}")
            comp_node[key] = bin_ids[sorted(hit)[0]]
            s["bins"] = sorted(hit)
        else:
            canon = alias_service(s["image"], s["name"]) or safe_id(s["name"])
            sid = f"service:{canon}"
            comp_node[key] = sid
            svc_members[sid].append(f"compose: {s['file']}:{s['name']}")
            if s["image"]:
                svc_members[sid].append("image: " + s["image"].split("@")[0])
            svc_ev.setdefault(sid, src_ev(s["file"], s["line"], "compose service"))
    for s in comp_services:
        src = comp_node[(s["file"], s["name"])]
        for dep, ln in s["depends"]:
            tgt = comp_node.get((s["file"], dep))
            if tgt and tgt != src:
                add_edge(src, tgt, "connects", [src_ev(s["file"], ln, "depends_on")], label="depends_on")

    # nodes
    groups = [
        {"id": "group:binaries", "label": "Binaries", "status": "context", "label_source": "extractor",
         "evidence": [{"tier": "inferred", "note": "bin targets of workspace members"}]},
        {"id": "group:crates", "label": "Crates", "status": "context", "label_source": "extractor",
         "evidence": [{"tier": "inferred", "note": "workspace library crates linked by a binary"}]},
        {"id": "group:services", "label": "Services", "status": "context", "label_source": "extractor",
         "evidence": [{"tier": "inferred", "note": "external processes a binary connects to or compose runs"}]},
    ]
    for b in bins:
        text = read_text(repo, b["src"])
        members = [f"package: {b['pkg']}", f"src: {b['src']}"]
        members += [f"compose: {c}" for c in sorted(compose_bin.get(b["name"], []))]
        nodes[b["id"]] = {"id": b["id"], "label": ell(b["name"], MAX_LABEL_NODE), "kind": "bin", "status": "context",
                          "label_source": "extractor", "resolution": "static", "group": "group:binaries",
                          "members": members, "evidence": [src_ev(b["src"], fn_main_line(text), "binary target")]}
    for c in sorted(reach_crates):
        nodes[crate_ids[c]] = {"id": crate_ids[c], "label": ell(c, MAX_LABEL_NODE), "kind": "crate", "status": "context",
                               "label_source": "extractor", "resolution": res, "group": "group:crates", "shape": "round",
                               "evidence": [src_ev(pkgs[c]["manifest"], name_line(manifests[c]), "package name")]}
    svc_all = {f"service:{s}" for s in bin_services_union(bin_services)} | set(svc_members)
    for sid in sorted(svc_all):
        canon = sid.split(":", 1)[1]
        members = sorted(set(svc_members.get(sid, [])))
        if canon in svc_first:
            members.append("signal: " + ell(svc_first[canon]["rx"], 60))
        ev = svc_ev.get(sid) or (svc_first[canon]["ev"] if canon in svc_first else None)
        evs = [ev] if ev else []
        if sid in svc_ev and canon in svc_first and svc_first[canon]["ev"] not in evs:
            evs.append(svc_first[canon]["ev"])
        nodes[sid] = {"id": sid, "label": ell(canon, MAX_LABEL_NODE), "kind": "service", "status": "context",
                      "label_source": "extractor", "resolution": "static", "group": "group:services",
                      "shape": "cylinder", "members": members, "evidence": evs}
    # an edge may point at a compose service id that no node was made for (dangling) -> drop
    edges = {k: e for k, e in edges.items() if e["source"] in nodes and e["target"] in nodes}

    graph = {
        "schema_version": SCHEMA_VERSION, "view": "process", "title": "Process view: binaries, crates, services",
        "meta": {"repo": resolve_name(repo, name), "generated_by": "extractor",
                 "link_source": "cargo-toml" if meta.source == "Cargo.toml" else "cargo",
                 "tools": [{"name": "vr_process", "version": VERSION}],
                 "mermaid": {"type": "flowchart", "header": "flowchart LR"}},
        "groups": groups,
        "nodes": [nodes[k] for k in sorted(nodes)],
        "edges": [edges[k] for k in sorted(edges)],
    }
    deployed = {b["name"] for b in bins if compose_bin.get(b["name"])}
    summary = {
        "binaries": len(bins), "crates": len(reach_crates),
        "services": sum(1 for n in nodes.values() if n["kind"] == "service"),
        "edges": len(edges), "links_source": meta.source, "link_resolution": res,
        "bins": [{"name": b["name"], "package": b["pkg"], "src": b["src"],
                  "crates_direct": [c for c in direct[b["id"]]],
                  "crates_transitive": transitive[b["id"]],
                  "services": sorted(bin_services[b["id"]]),
                  "reach": reach_kind[b["id"]],
                  "functions_reached": fn_counts.get(b["id"]),
                  "files_reached": len(reached_files[b["id"]]),
                  "compose": sorted(compose_bin.get(b["name"], []))} for b in bins],
        "not_deployed": sorted(b["name"] for b in bins if b["name"] not in deployed and b["name"] not in exempt),
        "exempt": {k: v for k, v in sorted(exempt.items()) if k in {b["name"] for b in bins}},
    }
    return {"graph": graph, "summary": summary}


def bin_services_union(m: dict[str, set[str]]) -> set[str]:
    out: set[str] = set()
    for v in m.values():
        out |= v
    return out


def serialize(graph: dict) -> str:
    return json.dumps(graph, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def stable(graph: dict) -> dict:
    g = json.loads(json.dumps(graph))
    for k in ("repo", "commit", "branch"):
        g["meta"].pop(k, None)
    return g


# ------------------------------------------------------------------ CLI

def print_summary(s: dict, out: str | None = None):
    print(f"process view: {s['binaries']} binaries, {s['crates']} crates, {s['services']} services, {s['edges']} edges"
          f" (links from {s['links_source']}, resolution {s['link_resolution']})")
    for b in s["bins"]:
        svc = ", ".join(b["services"]) or "-"
        dep = ", ".join(b["compose"]) or "-"
        print(f"  {b['name']} [{b['package']}] crates {len(b['crates_direct'])} direct/{len(b['crates_transitive'])} transitive;"
              f" services: {svc}; reach {b['reach']} ({b['files_reached']} files); compose: {dep}")
    print("not deployed by compose: " + (", ".join(s["not_deployed"]) or "none"))
    if s["exempt"]:
        print("exempt: " + ", ".join(f"{k} ({v})" for k, v in s["exempt"].items()))
    if out:
        print(f"wrote {out}")


def refresh_hint(args) -> str:
    """The `run:` line of a failed check: --hint, else `vr_process.py build` with the arguments of the check."""
    if getattr(args, "hint", None):
        return args.hint
    parts = ["vr_process.py", "build", "--repo", args.repo]
    if args.name:
        parts += ["--name", args.name]
    if args.out_dir:
        parts += ["--out-dir", args.out_dir]
    if args.metadata:
        parts += ["--metadata", args.metadata]
    parts += ["--reach", args.reach]
    return " ".join(shlex.quote(p) for p in parts)


def cmd(args) -> int:
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise Usage(f"not a directory: {repo}")
    out_dir = Path(args.out_dir).resolve() if args.out_dir else repo / "docs" / "architecture"
    r = derive(repo, out_dir, args.metadata, args.reach, args.name)
    graph, summary = r["graph"], r["summary"]
    target = out_dir / OUT_NAME
    if args.command == "build":
        out_dir.mkdir(parents=True, exist_ok=True)
        target.write_text(serialize(graph), encoding="utf-8")
        if args.json:
            print(json.dumps(summary, indent=2, sort_keys=True))
        else:
            print_summary(summary, str(target))
        return 0
    try:
        old = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"drift: {target} is missing or unreadable")
        print("run: " + refresh_hint(args))
        return 1
    a, b = stable(old), stable(graph)
    mode = {"cargo": "built with cargo (`cargo metadata` or --metadata)", "cargo-toml": "built without cargo (Cargo.toml read directly)"}
    ma, mb = a["meta"].get("link_source"), b["meta"].get("link_source")
    if ma and mb and ma != mb:
        flip = {"cargo": "with cargo", "cargo-toml": "without cargo"}
        print(f"mode differs: {target} was {mode[ma].split(' (')[0]}, checked {flip[mb]}; "
              f"the resolution values differ by construction, so this is not drift. "
              f"Check on a machine with cargo on PATH (or pass --metadata FILE) / without cargo to match")
        return 2
    if a == b:
        print(f"ok: {target} matches a fresh derivation")
        return 0
    def ids(g, key):
        return {x["id"] for x in g[key]}
    lines = []
    for key in ("nodes", "edges"):
        for i in sorted(ids(b, key) - ids(a, key)):
            lines.append(f"  + {i}")
        for i in sorted(ids(a, key) - ids(b, key)):
            lines.append(f"  - {i}")
    if args.json:
        print(json.dumps({"drift": True, "changes": lines}, indent=2))
    else:
        print(f"drift: {target} differs from a fresh derivation ({len(lines)} element(s) added or removed)")
        print("\n".join(lines[:40]) or "  (same elements, different fields)")
        print("run: " + refresh_hint(args))
    return 1


# ------------------------------------------------------------------ self-test

def _w(root: Path, rel: str, text: str):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _fixture(root: Path) -> dict:
    _w(root, "Cargo.toml", '[workspace]\nmembers = ["crates/*"]\n')
    _w(root, "crates/kit/Cargo.toml", '[package]\nname = "kit"\n[dependencies]\nleaf = { path = "../leaf" }\n')
    _w(root, "crates/kit/src/lib.rs",
       "pub mod db;\n#[cfg(test)]\nmod helpers;\npub mod net;\npub mod late;\npub use db::connect;\n")
    _w(root, "crates/kit/src/late.rs", "pub fn f() { clickhouse::Client::default(); }\n")
    _w(root, "crates/kit/src/db.rs",
       "use sqlx::PgPool;\n// async_nats::Client in a comment is ignored\npub fn connect() {\n    let _ = PgPool::connect;\n}\n"
       "#[cfg(test)]\nmod t { use async_nats::x; }\n")
    _w(root, "crates/kit/src/net.rs", "pub fn get() { reqwest::get(); }\n")
    _w(root, "crates/kit/tests/it.rs", "use opentelemetry::x;\n")
    _w(root, "crates/leaf/Cargo.toml", '[package]\nname = "leaf"\n')
    _w(root, "crates/leaf/src/lib.rs", "pub fn leaf() {}\n")
    _w(root, "crates/testkit/Cargo.toml", '[package]\nname = "testkit"\n')
    _w(root, "crates/testkit/src/lib.rs", "pub fn t() {}\n")
    _w(root, "crates/app/Cargo.toml",
       '[package]\nname = "app"\n[dependencies]\nkit = { path = "../kit" }\n[dev-dependencies]\ntestkit = { path = "../testkit" }\n')
    _w(root, "crates/app/src/lib.rs", "pub fn lib() {}\n")
    _w(root, "crates/app/src/bin/server.rs",
       "mod local;\nfn main() {\n    kit::connect();\n    kit::late::f();\n    local::go();\n    axum::serve(l, r);\n}\n")
    _w(root, "crates/app/src/bin/local.rs", "pub fn go() { let _ = tokio::process::Command::new(\"x\"); }\n")
    _w(root, "crates/app/src/bin/worker.rs", "fn main() {\n    let _ = reqwest::Client::new();\n}\n")
    _w(root, "crates/tools/Cargo.toml", '[package]\nname = "tools"\n')
    _w(root, "crates/tools/src/main.rs", "fn main() {}\n")
    _w(root, "deploy/compose/docker-compose.yml",
       "services:\n"
       "  postgres:\n    image: pgvector/pgvector:pg18@sha256:abc\n    command:\n      - \"postgres\"\n"
       "  nats:\n    build:\n      context: .\n    healthcheck:\n      test:\n        [\n          \"CMD\",\n          \"x\",\n        ]\n"
       "  server:\n    # comment\n    command: [\"/usr/local/bin/server\", \"--x\"]\n"
       "    depends_on:\n      postgres:\n        condition: service_healthy\n      nats:\n        condition: service_started\n"
       "  worker:\n    build:\n      context: ../..\n      dockerfile: deploy/worker/Dockerfile\n    depends_on:\n      - postgres\n"
       "  sandbox-base:\n    image: example/base:latest\n")
    _w(root, "deploy/worker/Dockerfile", "FROM rust\n# --bin tools in a comment\nRUN cargo build --bin worker\nENTRYPOINT [\"/usr/local/bin/worker\"]\n")
    pk = lambda name, d, lib, bins, deps: {  # noqa: E731
        "id": f"path+file://{root}/{d}#{name}@0.1.0", "name": name, "manifest_path": f"{root}/{d}/Cargo.toml",
        "targets": ([{"name": lib, "kind": ["lib"], "src_path": f"{root}/{d}/src/lib.rs"}] if lib else []) +
                   [{"name": b, "kind": ["bin"], "src_path": f"{root}/{p}"} for b, p in bins] +
                   [{"name": "it", "kind": ["test"], "src_path": f"{root}/{d}/tests/it.rs"},
                    {"name": "ex", "kind": ["example"], "src_path": f"{root}/{d}/examples/ex.rs"}],
        "dependencies": deps}
    pkgs = [
        pk("kit", "crates/kit", "kit", [], [{"name": "leaf", "kind": None, "path": f"{root}/crates/leaf"}]),
        pk("leaf", "crates/leaf", "leaf", [], []),
        pk("testkit", "crates/testkit", "testkit", [], []),
        pk("app", "crates/app", "app",
           [("server", "crates/app/src/bin/server.rs"), ("worker", "crates/app/src/bin/worker.rs")],
           [{"name": "kit", "kind": None, "path": f"{root}/crates/kit"},
            {"name": "testkit", "kind": "dev", "path": f"{root}/crates/testkit"},
            {"name": "serde", "kind": None}]),
        pk("tools", "crates/tools", None, [("tools", "crates/tools/src/main.rs")], []),
    ]
    return {"packages": pkgs, "workspace_members": [p["id"] for p in pkgs], "workspace_root": str(root), "resolve": None}


def selftest() -> int:
    results: list[tuple[str, bool]] = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok)))
        print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  <- " + str(detail)))

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "repo"
        root.mkdir()
        meta = _fixture(root)
        subprocess.run(["git", "init", "-q", str(root)], capture_output=True)
        subprocess.run(["git", "-C", str(root), "remote", "add", "origin", "https://example.com/org/fixture-repo.git"], capture_output=True)
        mfile = Path(td) / "meta.json"
        mfile.write_text(json.dumps(meta), encoding="utf-8")
        out = root / "docs" / "architecture"

        def run(*extra):
            return derive(root, out, str(mfile), "closure") if not extra else derive(root, out, str(mfile), extra[0])

        r = run()
        g, s = r["graph"], r["summary"]
        nodes = {n["id"]: n for n in g["nodes"]}
        edges = {e["id"]: e for e in g["edges"]}
        with tempfile.TemporaryDirectory() as ctd:
            bins = {}
            for tag, d in (("path", Path(ctd) / "pbin"), ("home", Path(ctd) / "home" / ".cargo" / "bin")):
                d.mkdir(parents=True)
                (d / "cargo").write_text(f"#!/bin/sh\ntouch '{ctd}/ran-{tag}'\nexit 1\n", encoding="utf-8")
                (d / "cargo").chmod(0o755)
            saved = {k: os.environ.get(k) for k in ("PATH", "HOME")}
            os.environ["PATH"] = str(Path(ctd) / "pbin") + os.pathsep + saved["PATH"]
            os.environ["HOME"] = str(Path(ctd) / "home")
            try:
                load_meta(root, None)
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            check("cargo: PATH entry wins over ~/.cargo/bin",
                  (Path(ctd) / "ran-path").exists() and not (Path(ctd) / "ran-home").exists())
        check("built view has no meta.commit or meta.branch", "commit" not in g["meta"] and "branch" not in g["meta"])
        names = sorted(b["name"] for b in s["bins"])
        check("bins: test and example targets skipped, three bins found", names == ["server", "tools", "worker"])
        sv = "bin:app::bin::server"
        check("links: bin -> own lib and direct dependency crate",
              f"edge:links:{sv}:crate:app" in edges and f"edge:links:{sv}:crate:kit" in edges)
        check("links: crate -> crate edge; transitive closure in summary",
              "edge:links:crate:kit:crate:leaf" in edges and
              next(b for b in s["bins"] if b["name"] == "server")["crates_transitive"] == ["app", "kit", "leaf"])
        check("links: dev dependency excluded, unreached crate not drawn",
              "crate:testkit" not in nodes and not any(e["target"] == "crate:testkit" for e in g["edges"]))
        check("links: bin-only package has no own-crate edge", not any(e["source"] == "bin:tools::bin::tools" for e in g["edges"] if e["kind"] == "links"))
        check("links: metadata-derived edges are static", edges[f"edge:links:{sv}:crate:kit"]["resolution"] == "static")
        pg = edges.get(f"edge:connects:{sv}:service:postgres")
        check("connects: postgres through re-export (kit::connect -> db.rs), evidence at the first line",
              pg and pg["resolution"] == "static" and pg["evidence"][0]["path"] == "crates/kit/src/db.rs"
              and pg["evidence"][0]["line"] == 1)
        check("connects: module that no reached file references is not scanned (net.rs, reqwest)",
              f"edge:connects:{sv}:service:http-out" not in edges)
        check("connects: bin-local `mod` followed (Command::new) and own file first (axum::serve)",
              f"edge:connects:{sv}:service:subprocess" in edges and f"edge:connects:{sv}:service:http-in" in edges
              and edges[f"edge:connects:{sv}:service:http-in"]["evidence"][0]["path"].endswith("server.rs"))
        ne = edges.get(f"edge:connects:{sv}:service:nats")
        check("connects: comment and cfg(test) tail are ignored (nats edge is compose-only)",
              ne and all(ev.get("note") == "depends_on" for ev in ne["evidence"]))
        check("modules: a `mod` declared after a #[cfg(test)] mod is still found (late.rs)",
              f"edge:connects:{sv}:service:clickhouse" in edges)
        check("connects: otel never matched (tests/ file)", "service:otel" not in nodes)
        check("connects: worker reaches reqwest from its own file", f"edge:connects:bin:app::bin::worker:service:http-out" in edges)
        check("compose: command names the bin, tag is a member line",
              any(m.startswith("compose: deploy/compose/docker-compose.yml:server") for m in nodes[sv]["members"]))
        check("compose: Dockerfile --bin/ENTRYPOINT names a bin; comment in Dockerfile ignored",
              any(m.endswith(":worker") for m in nodes["bin:app::bin::worker"]["members"])
              and not any(m.startswith("compose:") for m in nodes["bin:tools::bin::tools"]["members"]))
        check("compose: image alias merges postgres with the signal service; nats from name; unknown name kept",
              "service:postgres" in nodes and "service:nats" in nodes and "service:sandbox-base" in nodes
              and any(m.startswith("compose:") for m in nodes["service:postgres"]["members"])
              and any(m.startswith("signal:") for m in nodes["service:postgres"]["members"]))
        dp = edges.get(f"edge:connects:{sv}:service:postgres")
        check("compose: depends_on gives a static connects edge with the compose line (map form)",
              dp and any(ev.get("note") == "depends_on" and ev["path"].endswith("docker-compose.yml") for ev in dp["evidence"]))
        wp = edges.get("edge:connects:bin:app::bin::worker:service:postgres")
        check("compose: depends_on list form", wp and wp["evidence"][0]["note"] == "depends_on")
        check("compose: multi-line flow list in healthcheck does not break the reader",
              "bin:app::bin::server" in nodes and "service:nats" in nodes)
        check("summary: undeployed bins listed", s["not_deployed"] == ["tools"])
        check("shape: ids valid, labels within limits, evidence everywhere",
              all(re.fullmatch(r"[A-Za-z0-9_.:-]+", x["id"]) and x.get("evidence") for x in g["nodes"] + g["edges"])
              and all(len(n["label"]) <= 80 for n in g["nodes"]) and all(len(e.get("label", "")) <= 40 for e in g["edges"]))
        check("shape: view process, mermaid flowchart, three groups",
              g["view"] == "process" and g["meta"]["mermaid"]["type"] == "flowchart"
              and [x["id"] for x in g["groups"]] == ["group:binaries", "group:crates", "group:services"])
        # determinism and drift
        a = serialize(run()["graph"])
        check("determinism: two derivations are byte-identical", a == serialize(run()["graph"]))
        ns = argparse.Namespace(repo=str(root), out_dir=str(out), metadata=str(mfile), reach="closure", json=False, command="build", name=None)
        _quiet = lambda f, *a: _silence(f, *a)  # noqa: E731
        check("build: exit 0 and file written", _quiet(cmd, ns) == 0 and (out / OUT_NAME).is_file())
        ns.command = "check"
        check("check: no drift exits 0", _quiet(cmd, ns) == 0)
        check("view records the link source mode: cargo",
              json.loads((out / OUT_NAME).read_text(encoding="utf-8"))["meta"]["link_source"] == "cargo")
        _real_load = load_meta
        try:
            globals()["load_meta"] = lambda repo, mf: meta_from_cargo_toml(repo)  # a machine with no cargo
            import contextlib
            import io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rmode = cmd(ns)
            check("check with a different cargo mode says so (exit 2), not drift",
                  rmode == 2 and "built with cargo, checked without cargo" in buf.getvalue() and not buf.getvalue().startswith("drift"))
            ns.command = "build"
            ns.out_dir = str(out / "nocargo")
            _quiet(cmd, ns)
            ns.command, ns.out_dir = "check", str(out)
            globals()["load_meta"] = _real_load
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                ns.out_dir = str(out / "nocargo")
                rmode2 = cmd(ns)
            check("the reverse mode says built without cargo, checked with cargo",
                  rmode2 == 2 and "built without cargo, checked with cargo" in buf.getvalue())
            ns.out_dir = str(out)
        finally:
            globals()["load_meta"] = _real_load
        check("no --name: meta.repo is the origin remote basename, not the folder name",
              json.loads((out / OUT_NAME).read_text(encoding="utf-8"))["meta"]["repo"] == "fixture-repo")
        # --name: replaces the folder name in meta.repo; check with the same name passes from any folder name
        ns.command, ns.name, ns.out_dir = "build", "stable-name", str(out / "named")
        check("--name build: exit 0 and meta.repo is the name",
              _quiet(cmd, ns) == 0 and json.loads((out / "named" / OUT_NAME).read_text(encoding="utf-8"))["meta"]["repo"] == "stable-name")
        ns.command = "check"
        check("--name check from the same tree passes", _quiet(cmd, ns) == 0)
        other = root.parent / (root.name + "-other-folder")
        shutil.copytree(root, other)
        try:
            ns2 = argparse.Namespace(**dict(vars(ns), repo=str(other), out_dir=str(other / "out" / "named"), metadata=str(mfile)))
            shutil.copytree(out / "named", other / "out" / "named")
            check("--name check from a differently named folder passes", _quiet(cmd, ns2) == 0)
            ns3 = argparse.Namespace(**dict(vars(ns2), name=None, out_dir=str(other / "out"), command="build"))
            check("renamed tree copy builds a byte-identical view without --name",
                  _quiet(cmd, ns3) == 0 and (other / "out" / OUT_NAME).read_bytes() == (out / OUT_NAME).read_bytes())
            subprocess.run(["git", "-C", str(other), "remote", "remove", "origin"], capture_output=True)
            try:
                _quiet(cmd, ns3)
                refused = False
            except Usage as e:
                refused = "--name" in str(e)
            check("no origin and no --name: refuses and names --name", refused)
        finally:
            shutil.rmtree(other, ignore_errors=True)
        ns.name, ns.out_dir = None, str(out)
        _w(root, "crates/app/src/bin/worker.rs", "fn main() {\n    let _ = reqwest::Client::new();\n    let _ = clickhouse::Client::default();\n}\n")
        import contextlib
        import io
        _b = io.StringIO()
        with contextlib.redirect_stdout(_b):
            rsrc = cmd(ns)
        check("check: a source change exits 1", rsrc == 1)
        check("drift names the refresh command with the same arguments", "run: vr_process.py build --repo %s" % root in _b.getvalue())
        ns.hint = "make views"
        _b = io.StringIO()
        with contextlib.redirect_stdout(_b):
            cmd(ns)
        ns.hint = None
        check("--hint replaces the default run line", "run: make views" in _b.getvalue() and "vr_process.py build" not in _b.getvalue())
        ns.command = "build"
        _quiet(cmd, ns)
        # reach all
        ra = run("all")
        e_all = {e["id"]: e for e in ra["graph"]["edges"]}
        check("--reach all: unreached module now matches and the edge is inferred",
              e_all.get(f"edge:connects:{sv}:service:http-out", {}).get("resolution") == "inferred")
        # function-level reachability: bins that link the same library but reach different functions
        froot = Path(td) / "frepo"
        froot.mkdir()
        _w(froot, "Cargo.toml", '[workspace]\nmembers = ["crates/*"]\n')
        _w(froot, "crates/lib/Cargo.toml", '[package]\nname = "lib"\n')
        _w(froot, "crates/lib/src/lib.rs",
           "use reqwest::Client;\n"                                           # 1
           "pub fn fetch() {\n    let _c = Client::new();\n    helper();\n}\n"  # 2-5
           "fn helper() { let _ = std::process::Command::new(\"x\"); }\n"
           "pub fn pure() -> u32 { 1 }\n"
           "pub struct S;\n"
           "impl S {\n    pub fn new() -> S { S }\n    pub fn serve(&self) { axum::serve(l, r); }\n}\n")
        _w(froot, "crates/app/Cargo.toml", '[package]\nname = "app"\n[dependencies]\nlib = { path = "../lib" }\n')
        _w(froot, "crates/app/src/bin/a.rs", "fn main() {\n    lib::fetch();\n}\nfn dead() { axum::serve(l, r); }\n")
        _w(froot, "crates/app/src/bin/b.rs",
           "fn main() {\n    let _ = lib::pure();\n    let _ = String::new();\n    let _s = lib::S::new();\n}\n")
        _w(froot, "crates/app/src/bin/c.rs",
           "fn main() {\n    route(get(health));\n}\nfn health() { let _ = axum::Router::new(); }\n"
           "fn unused() { let _ = reqwest::get(\"u\"); }\n")
        _w(froot, "crates/app/src/bin/d.rs", "pub fn go() { reqwest::get(\"u\"); }\n")
        fpk = lambda name, d, lib, bins, deps: {  # noqa: E731
            "id": f"path+file://{froot}/{d}#{name}@0.1.0", "name": name, "manifest_path": f"{froot}/{d}/Cargo.toml",
            "targets": ([{"name": lib, "kind": ["lib"], "src_path": f"{froot}/{d}/src/lib.rs"}] if lib else []) +
                       [{"name": bn, "kind": ["bin"], "src_path": f"{froot}/{pp}"} for bn, pp in bins],
            "dependencies": deps}
        fpkgs = [fpk("lib", "crates/lib", "lib", [], []),
                 fpk("app", "crates/app", None,
                     [(x, f"crates/app/src/bin/{x}.rs") for x in "abcd"],
                     [{"name": "lib", "kind": None, "path": f"{froot}/crates/lib"}])]
        fmeta = {"packages": fpkgs, "workspace_members": [p["id"] for p in fpkgs], "workspace_root": str(froot), "resolve": None}
        fm = Path(td) / "fmeta.json"
        fm.write_text(json.dumps(fmeta), encoding="utf-8")
        fr = derive(froot, froot / "docs", str(fm), "closure", "fx")

        def fsv(r, b):
            return {e["target"].split(":", 1)[1]: e for e in r["graph"]["edges"]
                    if e["kind"] == "connects" and e["source"] == f"bin:app::bin::{b}"}
        fa, fb, fc, fd = (fsv(fr, x) for x in "abcd")
        check("function reach: two bins link the same lib; only the one that calls fetch gets http-out (use + Client::new)",
              "http-out" in fa and "http-out" not in fb, (sorted(fa), sorted(fb)))
        check("function reach: a call through a helper fn (fetch -> helper) gives subprocess to a, nothing to b",
              "subprocess" in fa and "subprocess" not in fb, (sorted(fa), sorted(fb)))
        check("function reach: an unreached fn in the binary's own file gives no edge (dead -> http-in)",
              "http-in" not in fa and "http-in" not in fb)
        check("function reach: String::new and S::new reach no external fn; S::serve is not called by b",
              sorted(fb) == [], sorted(fb))
        check("function reach: a fn passed as a value (get(health)) is reached; an unused fn (reqwest::get) is not",
              "http-in" in fc and "http-out" not in fc, sorted(fc))
        check("function reach: evidence note says reach: function, line is the use line, resolution static",
              "reach: function" in fa["http-out"]["evidence"][0]["note"] and fa["http-out"]["evidence"][0]["line"] == 1
              and fa["http-out"]["evidence"][0]["path"] == "crates/lib/src/lib.rs" and fa["http-out"]["resolution"] == "static", fa.get("http-out"))
        check("function reach: no fn main in the bin file falls back to module reach, edge inferred and marked",
              "http-out" in fd and fd["http-out"]["resolution"] == "inferred" and "reach: module" in fd["http-out"]["evidence"][0]["note"], fd)
        fsum = {b["name"]: b for b in fr["summary"]["bins"]}
        check("summary reach per bin: function, function, function, module-fallback; functions counted",
              [fsum[x]["reach"] for x in "abcd"] == ["function", "function", "function", "module-fallback"]
              and fsum["a"]["functions_reached"] == 3, {x: (fsum[x]["reach"], fsum[x]["functions_reached"]) for x in "abcd"})
        fmod = derive(froot, froot / "docs", str(fm), "module", "fx")
        fall = derive(froot, froot / "docs", str(fm), "all", "fx")
        check("--reach module keeps the module closure (b gets http-out and http-in from lib.rs); --reach all inferred",
              {"http-out", "http-in", "subprocess"} <= set(fsv(fmod, "b")) and fsv(fmod, "b")["http-out"]["resolution"] == "static"
              and fsv(fall, "b")["http-out"]["resolution"] == "inferred"
              and "reach: module" in fsv(fmod, "b")["http-out"]["evidence"][0]["note"], sorted(fsv(fmod, "b")))
        # resolve-graph metadata
        meta2 = json.loads(json.dumps(meta))
        ids = {p["name"]: p["id"] for p in meta2["packages"]}
        def node(n, deps):
            return {"id": ids[n], "deps": [{"name": d, "pkg": ids[d], "dep_kinds": [{"kind": k, "target": None}]} for d, k in deps]}
        meta2["resolve"] = {"nodes": [node("app", [("kit", None), ("testkit", "dev")]), node("kit", [("leaf", None)]),
                                      node("leaf", []), node("testkit", []), node("tools", [])]}
        m2 = Path(td) / "meta2.json"
        m2.write_text(json.dumps(meta2), encoding="utf-8")
        g2 = derive(root, out, str(m2), "closure")["graph"]
        check("resolve graph: same link edges as the dependency lists",
              {e["id"] for e in g2["edges"] if e["kind"] == "links"} == {e["id"] for e in derive(root, out, str(mfile), "closure")["graph"]["edges"] if e["kind"] == "links"})
        # Cargo.toml fallback
        mi = meta_from_cargo_toml(root)
        check("fallback: Cargo.toml reading finds bins and path deps, resolution inferred",
              mi.resolution == "inferred" and mi.pkgs["app"]["deps"] == ["kit"] and
              sorted(b for b, _ in mi.pkgs["app"]["bins"]) == ["local", "server", "worker"] and mi.pkgs["kit"]["deps"] == ["leaf"])
        # config
        _w(out, CONFIG_NAME, json.dumps({"signals": [{"service": "redis", "regex": r"\bredis::", "why": "redis client"}],
                                         "exempt": [{"bin": "tools", "why": "one-shot tool"}]}))
        _w(root, "crates/app/src/bin/worker.rs", "fn main() { redis::Client::open(); }\n")
        rc = derive(root, out, str(mfile), "closure")
        check("config: extra signal applies, exempt bin leaves the undeployed list",
              "service:redis" in {n["id"] for n in rc["graph"]["nodes"]} and rc["summary"]["not_deployed"] == []
              and rc["summary"]["exempt"] == {"tools": "one-shot tool"})
        _w(out, CONFIG_NAME, json.dumps({"exempt": [{"bin": "tools"}]}))
        try:
            derive(root, out, str(mfile), "closure")
            check("refusal: exemption without why exits 2", False)
        except Usage:
            check("refusal: exemption without why exits 2", True)
        _w(out, CONFIG_NAME, json.dumps({"signals": [{"service": "x", "regex": "(", "why": "w"}]}))
        try:
            derive(root, out, str(mfile), "closure")
            check("refusal: bad signal regex exits 2", False)
        except Usage:
            check("refusal: bad signal regex exits 2", True)
        (out / CONFIG_NAME).unlink()
        try:
            derive(root, out, str(Path(td) / "missing.json"), "closure")
            check("refusal: unreadable metadata exits 2", False)
        except Usage:
            check("refusal: unreadable metadata exits 2", True)
        # yaml and use-tree units
        check("units: use tree expansion",
              sorted((s, n) for s, n in expand_use("a::{b::{c, d as e}, f::self, g::*}")) ==
              sorted([(["a", "b", "c"], "c"), (["a", "b", "d"], "e"), (["a", "f"], "f"), (["a", "g", "*"], "*")]))
        t = parse_yaml("services:\n  a:\n    command: [\"x\", 'y']  # c\n    depends_on:\n      - b\n      - c\n")
        check("units: yaml flow list and depends_on list",
              _tokens(t["services"][1]["a"][1]["command"][1]) == ["x", "y"]
              and [x for _, x in t["services"][1]["a"][1]["depends_on"][1]] == ["b", "c"])
    bad = [n for n, ok in results if not ok]
    print(f"selftest: {len(results) - len(bad)}/{len(results)} passed")
    return 0 if not bad else 1


def _silence(f, *a):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        return f(*a)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        return selftest()
    ap = argparse.ArgumentParser(description="Derive the process view (binaries, crates, services).")
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("build", "check"):
        p = sub.add_parser(name)
        p.add_argument("--repo", default=".")
        p.add_argument("--name", default=None, help="NAME is the repository name in the title and meta.repo (default: the basename of the `origin` remote URL; the checkout folder name is never used, and with no remote the tool refuses); give `check` the same NAME as `build`")
        p.add_argument("--out-dir", default=None)
        p.add_argument("--metadata", default=None, help="saved `cargo metadata` JSON")
        p.add_argument("--reach", choices=("closure", "module", "all"), default="closure", help="closure: module closure, then only code reachable from fn main by name; module: module closure only; all: every product file of the linked crates")
        p.add_argument("--json", action="store_true")
        p.add_argument("--hint", default=None, help="the refresh command `check` prints on drift as `run: HINT` (default: this tool's `build` with the same arguments)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        return cmd(args)
    except Usage as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
