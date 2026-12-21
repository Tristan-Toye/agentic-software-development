#!/usr/bin/env python3
"""Which types and modules of a repo appear in no class diagram?

Sibling of flow_coverage.py (which asks the same of runtime entry points and sequence diagrams).
Reads `docs/architecture/c4-classes-*.json` (class diagrams of the change-graph format), finds the
`pub` / `pub(crate)` structs, enums and traits of the Rust product code, and reports which of them
are drawn, so class-diagram coverage is measured and a gate can keep it from going down.
Python standard library only; no compiler.

Candidate files: in a git work tree only the repo's own files (`git ls-files`: tracked, staged, plus
untracked but not ignored); a plain directory is walked. Skipped: target/, .git/, node_modules/,
vendor/, .discovery/, and test code: files under tests/, benches/, examples/, files named tests.rs,
*_test.rs, *_tests.rs, and everything in a file from its first `#[cfg(test)]` line on.

Usage:
    type_coverage.py --repo REPO [--json] [--suggest] [--top N] [--weight W] [--strict]
    type_coverage.py --repo REPO --changed BASE_REF [--json]  # exit 1: new tier-A type not drawn
    type_coverage.py --repo REPO --ratchet                    # exit 1: undrawn tier-A above baseline
    type_coverage.py --repo REPO --write-baseline             # write the current count into the config
    type_coverage.py --repo REPO --backfill-evidence          # add path-only source evidence to class nodes that carry none
    type_coverage.py --selftest

Types: every `pub` / `pub(crate)` `struct`, `enum`, `trait` at any module depth (inline `mod` blocks
count, fn bodies do not; `pub(super)` / `pub(in ..)` are not counted). Span = the declaration line
(attributes and doc comments above it included for anchoring) to the matching closing brace or the
`;` (tuple and unit structs, `where` clauses and generics are handled). Weight = number of `impl`
blocks naming the type in the same crate + the number of `pub fn` in those blocks; for a trait the
impl blocks are the `impl Trait for X` blocks, and its own declared `fn`s count as methods. Same-named
types of one crate share their counts (a cheap name-keyed scan).

Tiers: A = every `pub trait` (a contract) and every type with weight >= --weight (default 8);
B = the rest.

Drawn (a type): a class diagram has (1) an anchor, `path/file.rs:LINE[-END]` anywhere in a node's
text or an `evidence` entry with `path` + `line`, inside the type's span; or (2) a class node whose
label equals the type name (last `::` segment, generics stripped) and which names the type's file
(evidence path or text anchor); or (3) fallback, unless --strict: a class node whose label equals
the type name and which names NO file at all (hand-authored diagrams carry only `inferred` evidence),
when that name is unique among the repo's product types. A module (source file) is touched when any
class-diagram anchor or evidence path names it, or when a type declared in it is drawn.

Report: per crate and total: tier-A drawn/total, tier-B drawn/total, modules touched/total, and the
line-weighted module coverage (lines of touched files / all product lines). Then the undrawn tier-A
types, `path:line  kind  Name  weight`, heaviest first. `--suggest` adds, per undrawn tier-A type,
the nearest diagram: the one whose files (evidence files plus the files of the types it draws) share
the longest directory prefix with the type's file.

Config `docs/architecture/type-coverage.json` (optional):
  {"exempt": [{"type": "<path>::<Name>", "why": "..."}], "weight": 8, "baseline": {"tier_a_undrawn": N}}
An exemption without `why` is an error (exit 2). An exemption naming a type that does not exist or is
drawn anyway is stale: reported, exit 1.

Gates (exit 1):
  --changed BASE_REF  a tier-A type that is NEW since the merge base (compared with the type list of
                      `git show BASE:path`, renames followed) is neither drawn nor exempt: a new contract
                      enters a diagram in the change that adds it. A tier-A type already there in a changed
                      file is listed as REVIEW, not a failure (same as flow_coverage).
  --ratchet           the count of undrawn, non-exempt tier-A types exceeds baseline.tier_a_undrawn
                      (no baseline: exit 2). `--write-baseline` stores the current count, so the number
                      can only go down by a deliberate edit of the config.
Every failing gate ends with `run: <command>`: `--hint CMD` replaces the default (this tool with --suggest and the same arguments).

`--backfill-evidence` closes the gap between hand-authored diagrams and `--strict`: a node whose label names a product
type and whose evidence is only `inferred` gets `{"tier": "source", "path": ...}` (path only, no line). The path comes from
the type index; when several types share the name, from the file anchors in the diagram's rendered `.md`. A node that stays
ambiguous is listed and left alone. Run it again after a node is added; it never edits a node that has source evidence.
Exit codes: 0 ok, 1 finding, 2 usage or unreadable input.
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

DIAGRAM_DIR = "docs/architecture"
CONFIG_NAME = "type-coverage.json"
DIAGRAM_GLOB = "c4-classes-*.json"
DEFAULT_WEIGHT = 8
SKIP_DIRS = {"target", ".git", "node_modules", "tests", "benches", "examples", ".discovery", "vendor"}
TEST_FILE = re.compile(r"(?:_test|_tests|/tests)\.rs$|(?:^|/)tests\.rs$")

ANCHOR_RE = re.compile(
    r"(?P<file>(?:[A-Za-z0-9_.@-]+/)*[A-Za-z0-9_.@-]+\.rs)"
    r":(?P<line>\d+)(?:-(?P<end>\d+))?"
)


class ConfigError(Exception):
    pass


# ------------------------------------------------------------------ Rust source helpers

_MASK_RE = re.compile(
    r"//[^\n]*"
    r"|/\*"
    r"|(?<![A-Za-z0-9_])b?r(?P<h>#*)\""
    r"|b?\"(?:[^\"\\]|\\.)*\""
    r"|'(?:\\[^'\n]{1,10}|[^\\'\n])'",
    re.S,
)
_NOT_NL = re.compile(r"[^\n]")


def rust_mask(src: str) -> str:
    """Blank out comments, string and char literals (keeps length and newlines)."""
    out, pos, n = [], 0, len(src)
    while pos < n:
        m = _MASK_RE.search(src, pos)
        if not m:
            out.append(src[pos:])
            break
        out.append(src[pos:m.start()])
        tok = m.group(0)
        if tok == "/*":
            depth, j = 1, m.end()
            while j < n and depth:
                if src.startswith("/*", j):
                    depth += 1
                    j += 2
                elif src.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            end = j
        elif m.group("h") is not None:
            close = '"' + m.group("h")
            j = src.find(close, m.end())
            end = n if j < 0 else j + len(close)
        else:
            end = m.end()
        out.append(_NOT_NL.sub(" ", src[m.start():end]))
        pos = end
    return "".join(out)


_BR = re.compile(r"[{}]")


def match_close(masked: str, open_idx: int) -> int:
    """Index of the `}` closing the `{` at open_idx, or -1."""
    depth = 0
    for m in _BR.finditer(masked, open_idx):
        depth += 1 if m.group() == "{" else -1
        if depth == 0:
            return m.start()
    return -1


def decl_end(masked: str, k: int) -> int:
    """From just after the item name: index of the closing `}` or the terminating `;`, or -1."""
    par = ang = 0
    n = len(masked)
    while k < n:
        ch = masked[k]
        if ch in "([":
            par += 1
        elif ch in ")]":
            par -= 1
        elif ch == "<":
            ang += 1
        elif ch == ">" and masked[k - 1] != "-":
            ang = max(0, ang - 1)
        elif par <= 0 and ang == 0:
            if ch == "{":
                return match_close(masked, k)
            if ch == ";":
                return k
        k += 1
    return -1


def cut_tests(src: str) -> str:
    """The product part of a file: everything before the first `#[cfg(test)]` line."""
    m = re.search(r"^[ \t]*#\[cfg\(test\)\]", src, re.M)
    return src[:m.start()] if m else src


# ------------------------------------------------------------------ type scan

ITEM_RE = re.compile(
    r"[{}]"
    r"|^[ \t]*pub(?:\((?P<vis>crate)\))?[ \t]+(?:unsafe[ \t]+)?(?P<kind>struct|enum|trait)[ \t]+(?P<name>[A-Za-z_]\w*)",
    re.M,
)
IMPL_RE = re.compile(r"^[ \t]*(?:unsafe[ \t]+)?impl\b", re.M)
PUB_FN_RE = re.compile(r"[{}]|\bpub(?:\([^)]*\))?\s+(?:(?:const|async|unsafe|extern)\s+)*fn\b")
ANY_FN_RE = re.compile(r"[{}]|\bfn\b")
_BRACKETS = re.compile(r"\[[^\]]*\]")


@dataclass
class TypeDef:
    path: str
    line: int          # declaration line
    start: int         # first attribute / doc line above it (anchoring)
    end: int
    kind: str          # struct | enum | trait
    name: str
    vis: str           # pub | pub(crate)
    crate: str = ""
    weight: int = 0
    tier: str = "B"
    drawn_by: str = ""             # "" | anchor | label | name
    diagrams: list = field(default_factory=list)
    exempt: str | None = None

    @property
    def key(self) -> str:
        return f"{self.path}::{self.name}"

    def as_dict(self) -> dict:
        return {"type": self.key, "path": self.path, "line": self.line, "end": self.end, "kind": self.kind,
                "name": self.name, "vis": self.vis, "crate": self.crate, "weight": self.weight,
                "tier": self.tier, "drawn": bool(self.drawn_by), "drawn_by": self.drawn_by,
                "diagrams": self.diagrams, "exempt": self.exempt}


def crate_of(path: str) -> str:
    parts = path.split("/")
    if parts[0] == "crates" and len(parts) > 2:
        return parts[1]
    if "src" in parts[:-1]:
        i = parts.index("src")
        return parts[i - 1] if i > 0 else "(root)"
    return parts[0] if len(parts) > 1 else "(root)"


def _is_fn_header(masked: str, a: int, b: int) -> bool:
    h = _BRACKETS.sub("", masked[a:b])
    h = h[h.rfind(";") + 1:]
    return re.search(r"\bfn\b", h) is not None


def scan_types(path: str, src: str):
    """-> (types, impls, lines): product types of one file, its impl blocks as
    (target, trait|None, pub_method_count), and its product line count."""
    src = cut_tests(src)
    masked = rust_mask(src)
    nl = [m.start() for m in re.finditer("\n", src)]

    def line_of(idx: int) -> int:
        return bisect.bisect_left(nl, idx) + 1

    src_lines = src.split("\n")
    types, stack, last = [], [], 0
    for m in ITEM_RE.finditer(masked):
        if m.group(0) == "{":
            stack.append((stack[-1] if stack else False) or _is_fn_header(masked, last, m.start()))
            last = m.end()
        elif m.group(0) == "}":
            if stack:
                stack.pop()
            last = m.end()
        elif not (stack and stack[-1]):
            end = decl_end(masked, m.end())
            if end < 0:
                continue
            ln = line_of(m.start() + (len(m.group(0)) - len(m.group(0).lstrip())))
            st = ln
            while st > 1 and src_lines[st - 2].lstrip().startswith(("#[", "///", "#![", "//!")):
                st -= 1
            types.append(TypeDef(path, ln, st, line_of(end), m.group("kind"), m.group("name"),
                                 "pub(crate)" if m.group("vis") else "pub"))
    impls = []
    for m in IMPL_RE.finditer(masked):
        k = m.end()
        while k < len(masked) and masked[k].isspace():
            k += 1
        if masked.startswith("<", k):  # impl generics
            d = 0
            while k < len(masked):
                if masked[k] == "<":
                    d += 1
                elif masked[k] == ">" and masked[k - 1] != "-":
                    d -= 1
                    if d == 0:
                        k += 1
                        break
                k += 1
        a = k
        par = ang = 0
        while k < len(masked):
            ch = masked[k]
            if ch in "([":
                par += 1
            elif ch in ")]":
                par -= 1
            elif ch == "<":
                ang += 1
            elif ch == ">" and masked[k - 1] != "-":
                ang = max(0, ang - 1)
            elif par <= 0 and ang == 0 and ch in "{;":
                break
            k += 1
        if k >= len(masked) or masked[k] != "{":
            continue
        head = re.split(r"\bwhere\b", masked[a:k])[0]
        parts = re.split(r"\bfor\b(?![^<]*>)", head, maxsplit=1)
        target = _head_name(parts[-1])
        trait = _head_name(parts[0]) if len(parts) == 2 else None
        end = match_close(masked, k)
        body = masked[k:end if end >= 0 else len(masked)]
        depth, pubs = 0, 0
        for t in PUB_FN_RE.finditer(body):
            if t.group() == "{":
                depth += 1
            elif t.group() == "}":
                depth -= 1
            elif depth == 1:
                pubs += 1
        if target:
            impls.append((target, trait, pubs))
    # declared methods of each trait (they count as the trait's methods)
    for t in types:
        if t.kind != "trait":
            continue
        idx = masked.find("{", _offset(nl, t.line))
        end = match_close(masked, idx) if idx >= 0 else -1
        if end < 0:
            continue
        depth, n = 0, 0
        for f in ANY_FN_RE.finditer(masked[idx:end + 1]):
            if f.group() == "{":
                depth += 1
            elif f.group() == "}":
                depth -= 1
            elif depth == 1:
                n += 1
        impls.append((t.name, None, n))
    return types, impls, len(src_lines) - (1 if src.endswith("\n") else 0)


def _offset(nl: list, line: int) -> int:
    return 0 if line <= 1 else nl[line - 2] + 1


def _head_name(text: str):
    t = re.sub(r"^[\s&*]*(?:const\s+|mut\s+|dyn\s+|'\w+\s+)*", "", text)
    m = re.match(r"((?:\w+\s*::\s*)*)(\w+)", t)
    return m.group(2) if m else None


# ------------------------------------------------------------------ discovery

def git_files(repo: Path):
    """Tracked files plus untracked-but-not-ignored ones (relative, posix), when REPO is the top of a git work tree;
    None otherwise."""
    try:
        top = subprocess.run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != repo.resolve():
            return None
        r = subprocess.run(["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, text=True)
    except OSError:
        return None
    if r.returncode != 0:
        return None
    return sorted({f for f in r.stdout.split("\0") if f and (repo / f).is_file()})


def source_files(repo: Path) -> list:
    tracked = git_files(repo)
    if tracked is not None:
        files = [f for f in tracked if f.endswith(".rs") and not any(p in SKIP_DIRS for p in f.split("/")[:-1])]
    else:
        files = []
        for root, dirs, fs in os.walk(repo):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".git"))
            files += [(Path(root) / f).relative_to(repo).as_posix() for f in sorted(fs) if f.endswith(".rs")]
    return [f for f in files if not TEST_FILE.search(f)]


def load_config(repo: Path) -> dict:
    p = repo / DIAGRAM_DIR / CONFIG_NAME
    cfg = {"exempt": [], "weight": DEFAULT_WEIGHT}
    if not p.is_file():
        return cfg
    try:
        loaded = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError(f"{p}: not valid JSON ({e})")
    if not isinstance(loaded, dict):
        raise ConfigError(f"{p}: top level must be an object")
    cfg.update(loaded)
    if not isinstance(cfg["weight"], int) or cfg["weight"] < 0:
        raise ConfigError(f"{p}: `weight` must be a non-negative integer")
    for i, ex in enumerate(cfg["exempt"]):
        if not isinstance(ex, dict) or not str(ex.get("type", "")).strip():
            raise ConfigError(f"{p}: exempt[{i}] needs a `type`")
        if not str(ex.get("why", "")).strip():
            raise ConfigError(f"{p}: exemption {ex.get('type')!r} has no `why`")
    bl = cfg.get("baseline")
    if bl is not None and not (isinstance(bl, dict) and isinstance(bl.get("tier_a_undrawn"), int)):
        raise ConfigError(f"{p}: `baseline` must be {{\"tier_a_undrawn\": <int>}}")
    return cfg


# ------------------------------------------------------------------ diagrams

def label_key(label: str) -> str:
    t = re.split(r"[<~\[(]", str(label), maxsplit=1)[0].strip()
    return t.split("::")[-1].strip()


def load_diagrams(repo: Path) -> dict:
    """stem -> {"anchors": [(file, a, b)], "files": set, "labels": [(name, files:set)]}"""
    out = {}
    d = repo / DIAGRAM_DIR
    for p in sorted(d.glob(DIAGRAM_GLOB)) if d.is_dir() else []:
        text = p.read_text(encoding="utf-8", errors="replace")
        try:
            doc = json.loads(text)
        except ValueError:
            doc = None
        anchors, files, labels = [], set(), []

        def note_anchor(f, a, b):
            f = f[2:] if f.startswith("./") else f
            anchors.append((f, min(a, b), max(a, b)))
            return f

        nodes = doc.get("nodes", []) if isinstance(doc, dict) else []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            nfiles = set()
            for ev in node.get("evidence") or []:
                if isinstance(ev, dict) and isinstance(ev.get("path"), str) and ev["path"].strip():
                    f = ev["path"].strip().split(":")[0]
                    f = f[2:] if f.startswith("./") else f
                    nfiles.add(f)
                    ln = ev.get("line")
                    if isinstance(ln, int):
                        end = ev.get("end_line", ev.get("end"))
                        note_anchor(f, ln, end if isinstance(end, int) else ln)
            flat = json.dumps(node).replace("\\n", " ").replace("\\t", " ")
            for m in ANCHOR_RE.finditer(flat):
                a = int(m["line"])
                nfiles.add(note_anchor(m["file"], a, int(m["end"]) if m["end"] else a))
            files |= nfiles
            if node.get("label"):
                labels.append((label_key(node["label"]), nfiles))
        # anchors / evidence outside nodes (edges, notes): text anchors only
        for m in ANCHOR_RE.finditer(text.replace("\\n", " ")):
            a = int(m["line"])
            files.add(note_anchor(m["file"], a, int(m["end"]) if m["end"] else a))
        out[p.stem] = {"anchors": anchors, "files": files, "labels": labels}
    return out


def classify(types, diagrams, cfg, strict: bool):
    """Set drawn_by / diagrams / exempt on each type; returns the stale exemption keys."""
    by_name: dict = {}
    for t in types:
        by_name.setdefault(t.name, []).append(t)
    for t in types:
        hits = {}
        for stem, dg in diagrams.items():
            if any(f == t.path and a <= t.end and b >= t.start for f, a, b in dg["anchors"]):
                hits.setdefault(stem, "anchor")
            elif any(n == t.name and t.path in fs for n, fs in dg["labels"]):
                hits.setdefault(stem, "label")
            elif not strict and len(by_name[t.name]) == 1 and any(n == t.name and not fs for n, fs in dg["labels"]):
                hits.setdefault(stem, "name")
        if hits:
            order = ("anchor", "label", "name")
            t.drawn_by = min(hits.values(), key=order.index)
            t.diagrams = sorted(hits)
    exempt = {ex["type"].strip(): ex["why"].strip() for ex in cfg["exempt"]}
    stale = []
    keys = {t.key: t for t in types}
    for k in sorted(exempt):
        t = keys.get(k)
        if t is None or t.drawn_by:
            stale.append(k)
        else:
            t.exempt = exempt[k]
    return stale


def nearest_diagram(t: TypeDef, diagrams: dict, drawn: list):
    """Stem of the diagram whose files share the longest directory prefix with t, or None."""
    mine = t.path.split("/")[:-1]
    eff = {s: set(d["files"]) for s, d in diagrams.items()}
    for o in drawn:
        for s in o.diagrams:
            eff[s].add(o.path)
    best, best_stem = (-1, 0), None
    for stem in sorted(eff):
        score = (-1, 0)
        for f in eff[stem]:
            theirs = f.split("/")[:-1]
            n = 0
            while n < min(len(mine), len(theirs)) and mine[n] == theirs[n]:
                n += 1
            score = max(score, (n + (1000 if f == t.path else 0), 0))
        if score > best:
            best, best_stem = score, stem
    return best_stem if best[0] > 0 else None


# ------------------------------------------------------------------ git

def _git(repo: Path, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def changed_files(repo: Path, base: str):
    """-> (merge_base, {new_path: old_path or None}) for added, modified and renamed files."""
    mb = _git(repo, "merge-base", base, "HEAD")
    if mb.returncode != 0:
        raise RuntimeError(f"git merge-base {base} HEAD failed: {mb.stderr.strip()}")
    r = _git(repo, "diff", "--name-status", "-M", "--diff-filter=AMR", f"{base}...HEAD")
    if r.returncode != 0:
        raise RuntimeError(f"git diff {base}...HEAD failed: {r.stderr.strip()}")
    out = {}
    for ln in r.stdout.splitlines():
        parts = ln.split("\t")
        if parts[0].startswith("R") and len(parts) >= 3:
            out[parts[2]] = parts[1]
        elif parts[0] == "M":
            out[parts[1]] = parts[1]
        elif parts[0] == "A":
            out[parts[1]] = None
    return mb.stdout.strip(), out


def old_type_keys(repo: Path, mbase: str, changed: dict) -> set:
    """(new_path, kind, name) of every type the changed files had at the merge base."""
    keys = set()
    for new, old in changed.items():
        if not old or not new.endswith(".rs"):
            continue
        r = _git(repo, "show", f"{mbase}:{old}")
        if r.returncode != 0:
            continue
        for t in scan_types(new, r.stdout)[0]:
            keys.add((new, t.kind, t.name))
    return keys


# ------------------------------------------------------------------ analysis

def analyse(repo: Path, changed_base: str | None = None, weight: int | None = None, strict: bool = False) -> dict:
    cfg = load_config(repo)
    w = weight if weight is not None else cfg["weight"]
    files = source_files(repo)
    types, lines, impl_counts = [], {}, {}
    for rel in files:
        src = (repo / rel).read_text(encoding="utf-8", errors="replace")
        ts, impls, nlines = scan_types(rel, src)
        c = crate_of(rel)
        lines[rel] = nlines
        for t in ts:
            t.crate = c
        types += ts
        for target, trait, pubs in impls:
            e = impl_counts.setdefault((c, target), [0, 0])
            if trait is None and not any(t.name == target and t.kind == "trait" and t.path == rel for t in ts):
                e[0] += 1
            elif trait is None:
                pass  # a trait's own declared methods: counted below, not an impl block
            else:
                e[0] += 1
                impl_counts.setdefault((c, trait), [0, 0])[0] += 1
            e[1] += pubs
    for t in types:
        n_impl, n_pub = impl_counts.get((t.crate, t.name), (0, 0))
        t.weight = n_impl + n_pub
        t.tier = "A" if (t.kind == "trait" and t.vis == "pub") or t.weight >= w else "B"
    types.sort(key=lambda t: (t.path, t.line, t.name))
    diagrams = load_diagrams(repo)
    stale = classify(types, diagrams, cfg, strict)
    drawn = [t for t in types if t.drawn_by]
    touched_files = set()
    for dg in diagrams.values():
        touched_files |= dg["files"]
    touched_files |= {t.path for t in drawn}
    touched = {f for f in files if f in touched_files}

    undrawn_a = [t for t in types if t.tier == "A" and not t.drawn_by]
    failing_set = [t for t in undrawn_a if not t.exempt]
    scope, failing, review = [], [], []
    if changed_base:
        mbase, ch = changed_files(repo, changed_base)
        old = old_type_keys(repo, mbase, ch)
        scope = [t for t in types if t.path in ch]
        for t in scope:
            if t.tier == "A" and not t.drawn_by and not t.exempt:
                (review if (t.path, t.kind, t.name) in old else failing).append(t)

    crates = {}
    for rel in files:
        crates.setdefault(crate_of(rel), {"files": [], "types": []})["files"].append(rel)
    for t in types:
        crates[t.crate]["types"].append(t)
    rows = {}
    for c, d in sorted(crates.items()):
        a = [t for t in d["types"] if t.tier == "A"]
        b = [t for t in d["types"] if t.tier == "B"]
        tl = sum(lines[f] for f in d["files"])
        rows[c] = {"a_total": len(a), "a_drawn": sum(1 for t in a if t.drawn_by),
                   "b_total": len(b), "b_drawn": sum(1 for t in b if t.drawn_by),
                   "modules": len(d["files"]), "modules_touched": sum(1 for f in d["files"] if f in touched),
                   "lines": tl, "lines_touched": sum(lines[f] for f in d["files"] if f in touched)}
    total = {k: sum(r[k] for r in rows.values()) for k in next(iter(rows.values()), {"a_total": 0})}
    undrawn_a.sort(key=lambda t: (-t.weight, t.path, t.line))
    suggest = {t.key: nearest_diagram(t, diagrams, drawn) for t in undrawn_a}
    return {"types": types, "crates": rows, "total": total, "undrawn_a": undrawn_a, "undrawn_a_count": len(failing_set),
            "stale_exemptions": stale, "diagrams": len(diagrams), "weight": w, "baseline": cfg.get("baseline"),
            "scope": scope, "failing": failing, "review": review, "suggest": suggest, "strict": strict,
            "zero_anchor_diagrams": sorted(s for s, d in diagrams.items() if not d["files"] and not d["labels"])}


# ------------------------------------------------------------------ backfill evidence

def _has_source_path(node: dict) -> bool:
    return any(isinstance(ev, dict) and ev.get("tier") == "source" and isinstance(ev.get("path"), str) and ev["path"].strip()
               for ev in node.get("evidence") or [])


def backfill_evidence(repo: Path) -> dict:
    """Write path-only source evidence into the nodes of `c4-classes-*.json` that carry none.

    A node whose label names a product type gets `{"tier": "source", "path": <file of the type>}`. The file comes from the
    type index; when several types share the name, from the prose anchors (`path.rs:LINE`) of the rendered `<stem>.md`
    next to the JSON: the one candidate whose file the prose names. A node that stays ambiguous is left alone and listed.
    Idempotent: a node with source evidence is never touched. Returns {"files": [..], "added": n, "ambiguous": [..]}."""
    by_name: dict = {}
    for rel in source_files(repo):
        ts, _impls, _n = scan_types(rel, (repo / rel).read_text(encoding="utf-8", errors="replace"))
        for t in ts:
            by_name.setdefault(t.name, set()).add(t.path)
    out = {"files": [], "added": 0, "ambiguous": []}
    d = repo / DIAGRAM_DIR
    for p in sorted(d.glob(DIAGRAM_GLOB)) if d.is_dir() else []:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if not isinstance(doc, dict):
            continue
        md = p.with_suffix(".md")
        prose = set()
        if md.is_file():
            for m in ANCHOR_RE.finditer(md.read_text(encoding="utf-8", errors="replace")):
                prose.add(m["file"][2:] if m["file"].startswith("./") else m["file"])
        added = 0
        for node in doc.get("nodes", []):
            if not isinstance(node, dict) or not node.get("label") or _has_source_path(node):
                continue
            cands = by_name.get(label_key(node["label"]))
            if not cands:
                continue
            pick = sorted(cands & prose) if len(cands) > 1 else sorted(cands)
            if len(pick) != 1:
                out["ambiguous"].append(f"{p.name}: {node.get('id', node['label'])} (candidates: {', '.join(sorted(cands))})")
                continue
            node.setdefault("evidence", []).append({"tier": "source", "path": pick[0]})
            added += 1
        if added:
            p.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            out["files"].append(p.name)
            out["added"] += added
    return out


# ------------------------------------------------------------------ report

def _pct(a: int, b: int) -> str:
    return f"{(100 * a / b):.0f}%" if b else "-"


def render(rep: dict, suggest: bool, top: int, changed: bool) -> str:
    if not rep["types"] and not rep["crates"]:
        return "type-coverage: no Rust source, skipped"
    hdr = ("CRATE", "TIER-A", "TIER-B", "MODULES", "LINES")
    body = []
    for c, r in list(rep["crates"].items()) + [("TOTAL", rep["total"])]:
        body.append((c, f"{r['a_drawn']}/{r['a_total']}", f"{r['b_drawn']}/{r['b_total']}",
                     f"{r['modules_touched']}/{r['modules']}", _pct(r["lines_touched"], r["lines"])))
    w = [max(len(x[i]) for x in body + [hdr]) for i in range(5)]
    out = ["  ".join(h.ljust(w[i]) for i, h in enumerate(hdr))]
    out += ["  ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip() for r in body]
    ua = rep["undrawn_a"]
    out.append("")
    out.append(f"type-coverage: {len(rep['types'])} types, {rep['diagrams']} class diagrams, tier-A weight >= {rep['weight']}; "
               f"{len(ua)} tier-A undrawn ({sum(1 for t in ua if t.exempt)} exempt, {rep['undrawn_a_count']} counted)"
               f"{'; name-only matching off' if rep['strict'] else ''}")
    if rep["zero_anchor_diagrams"]:
        out.append("class diagrams with no class node or anchor: " + ", ".join(rep["zero_anchor_diagrams"]))
    if ua:
        out.append("")
        out.append("undrawn tier-A types (path:line  kind  Name  weight):")
        for t in (ua if top <= 0 else ua[:top]):
            s = f"  {t.path}:{t.line}  {t.kind}  {t.name}  {t.weight}"
            if t.exempt:
                s += "  [exempt]"
            if suggest:
                s += f"  -> {rep['suggest'].get(t.key) or 'no nearby diagram'}"
            out.append(s)
        if 0 < top < len(ua):
            out.append(f"  ... and {len(ua) - top} more (--top 0 lists all)")
    if rep["stale_exemptions"]:
        out.append("stale exemptions (type missing or drawn anyway): " + ", ".join(rep["stale_exemptions"]))
    if changed:
        for t in rep["review"]:
            out.append(f"REVIEW: {t.path}:{t.line} {t.name} is undrawn (existing tier-A type in a touched file, not a failure)")
        if rep["failing"]:
            out.append("FAIL: new tier-A type not drawn and not exempt: "
                       + ", ".join(f"{t.path}:{t.line} {t.name}" for t in rep["failing"]))
    return "\n".join(out)


def write_baseline(repo: Path, count: int) -> Path:
    p = repo / DIAGRAM_DIR / CONFIG_NAME
    cfg = {}
    if p.is_file():
        cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.setdefault("exempt", [])
    cfg.setdefault("weight", DEFAULT_WEIGHT)
    cfg["baseline"] = {"tier_a_undrawn": count}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return p


def run(repo: Path, as_json: bool = False, changed: str | None = None, suggest: bool = False, top: int = 40,
        weight: int | None = None, strict: bool = False, ratchet: bool = False, baseline: bool = False,
        hint: str | None = None) -> int:
    try:
        rep = analyse(repo, changed, weight, strict)
    except ConfigError as e:
        print(f"type-coverage: config error: {e}", file=sys.stderr)
        return 2
    except (RuntimeError, OSError) as e:
        print(f"type-coverage: {e}", file=sys.stderr)
        return 2
    code = 1 if rep["stale_exemptions"] else 0
    if baseline:
        p = write_baseline(repo, rep["undrawn_a_count"])
        print(f"type-coverage: wrote baseline tier_a_undrawn={rep['undrawn_a_count']} to {p}")
        return code
    over = None
    if ratchet:
        bl = rep["baseline"]
        if not bl:
            print("type-coverage: --ratchet needs baseline.tier_a_undrawn in the config (run --write-baseline)", file=sys.stderr)
            return 2
        over = rep["undrawn_a_count"] > bl["tier_a_undrawn"]
    if as_json:
        print(json.dumps({"diagrams": rep["diagrams"], "weight": rep["weight"], "crates": rep["crates"],
                          "total": rep["total"], "undrawn_a_count": rep["undrawn_a_count"],
                          "undrawn_a": [dict(t.as_dict(), nearest_diagram=rep["suggest"].get(t.key)) for t in rep["undrawn_a"]],
                          "types": [t.as_dict() for t in rep["types"]], "stale_exemptions": rep["stale_exemptions"],
                          "failing": [t.key for t in rep["failing"]], "review": [t.key for t in rep["review"]],
                          "zero_anchor_diagrams": rep["zero_anchor_diagrams"], "baseline": rep["baseline"]}, indent=2))
    else:
        print(render(rep, suggest, top, bool(changed)))
        if ratchet:
            print(f"ratchet: {rep['undrawn_a_count']} undrawn tier-A vs baseline {rep['baseline']['tier_a_undrawn']}: "
                  + ("FAIL (above baseline)" if over else "ok"))
    if (changed and rep["failing"]) or over:
        code = 1
    if code == 1 and not as_json:
        default = f"type_coverage.py --repo {shlex.quote(str(repo))}" + (f" --changed {shlex.quote(changed)}" if changed else "") + " --suggest"
        print("run: " + (hint or default))
    return code


# ------------------------------------------------------------------ selftest

def _selftest() -> int:
    fails: list = []

    def check(name, ok):
        if not ok:
            fails.append(name)

    lib = (
        "//! crate docs { not a brace\n"
        "/// A contract.\n"
        "pub trait Contract: Send {\n    fn one(&self);\n    fn two(&self) -> u8 { 0 }\n}\n"
        "pub trait Tiny { }\n"
        "/// Heavy docs\n#[derive(Debug)]\npub struct Heavy<T>\nwhere\n    T: Clone,\n{\n    x: T,\n}\n"
        "impl<T: Clone> Heavy<T> {\n    pub fn a(&self) {}\n    pub fn b(&self) {}\n    pub async fn c(&self) {}\n    fn hidden(&self) {}\n}\n"
        "impl<T: Clone> Contract for Heavy<T> {\n    fn one(&self) {}\n}\n"
        "pub struct Tuple(pub u8, pub Vec<(u8, u8)>);\n"
        "pub struct Unit;\n"
        "pub(crate) enum Mode {\n    A,\n    B { s: String },\n}\n"
        "pub(super) struct NotCounted;\n"
        "struct Private;\n"
        "pub struct Quoted { s: String }\n"
        'const S: &str = "pub struct Fake { }";\n'
        "// pub struct InComment;\n"
        "pub mod inline {\n    pub struct Inner;\n    pub fn f() {\n        pub struct InFn;\n        let x = [0u8; 4];\n    }\n}\n"
        "pub fn g(a: [u8; 3]) {\n    struct Local;\n    pub struct InFn2;\n}\n"
        "pub struct After;\n"
        "#[cfg(test)]\nmod tests {\n    pub struct InTests;\n}\n"
    )
    other = "pub struct Heavy;\npub struct Solo;\nimpl Solo { pub fn m(&self) {} }\n"

    def cls(*nodes):
        return json.dumps({"nodes": [dict({"id": f"class:{i}", "kind": "class"}, **n) for i, n in enumerate(nodes)], "edges": []})

    inferred = [{"tier": "inferred", "note": "authored"}]
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        def w(rel, text):
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")

        w("crates/a/src/lib.rs", lib)
        w("crates/b/src/lib.rs", other)
        w("crates/a/src/quiet.rs", "pub struct Q;\n")
        w("crates/a/tests/it.rs", "pub struct InTestsDir;\n")
        d = "docs/architecture/"
        rep = analyse(root, weight=3)
        by = {(t.path.split("/")[1], t.name): t for t in rep["types"]}
        names = sorted(t.name for t in rep["types"] if t.crate == "a")
        check("scan:kinds-and-depth", names == ["After", "Contract", "Heavy", "Inner", "Mode", "Q", "Quoted", "Tiny", "Tuple", "Unit"])
        check("scan:private-super-excluded", ("a", "Private") not in by and ("a", "NotCounted") not in by)
        check("scan:fn-body-and-test-excluded", ("a", "InFn") not in by and ("a", "InFn2") not in by and ("a", "InTests") not in by)
        check("scan:tests-dir-skipped", ("a", "InTestsDir") not in by)
        check("scan:string-and-comment-ignored", ("a", "Fake") not in by and ("a", "InComment") not in by)
        h = by[("a", "Heavy")]
        check("span:where-clause-generics", (h.line, h.end) == (10, 15) and h.start == 8)
        check("span:tuple", (by[("a", "Tuple")].line, by[("a", "Tuple")].end) == (25, 25))
        check("span:unit", by[("a", "Unit")].end == by[("a", "Unit")].line)
        check("span:enum", by[("a", "Mode")].end - by[("a", "Mode")].line == 3)
        check("vis:pub-crate", by[("a", "Mode")].vis == "pub(crate)" and h.vis == "pub")
        check("weight:impls-plus-pub-methods", h.weight == 2 + 3)   # inherent + trait impl; a, b, c
        check("weight:per-crate", by[("b", "Heavy")].weight == 0 and by[("b", "Solo")].weight == 2)
        c = by[("a", "Contract")]
        check("weight:trait-impls-and-methods", c.weight == 1 + 2)  # one implementor, two declared fns
        check("tier:trait-always-A", c.tier == "A" and by[("a", "Tiny")].tier == "A")
        check("tier:weight-threshold", h.tier == "A" and by[("a", "Tuple")].tier == "B" and by[("b", "Solo")].tier == "B")
        check("weight:default-8", analyse(root)["weight"] == 8 and analyse(root)["crates"]["a"]["a_total"] == 2)

        # drawing
        w(d + "c4-classes-x.json", cls(
            {"label": "anything", "evidence": [{"tier": "source", "path": "crates/a/src/lib.rs", "line": 9}]},   # in Heavy's start..end
            {"label": "Contract", "evidence": [{"tier": "source", "path": "crates/a/src/lib.rs"}]},               # label + file
            {"label": "Mode<T>", "evidence": inferred},                                                          # name-only, unique
            {"label": "Solo", "members": ["+m()"], "evidence": [{"tier": "inferred", "note": "see crates/b/src/lib.rs:2"}]},
            {"label": "Heavy", "evidence": inferred},                                                            # ambiguous name
        ))
        rep = analyse(root, weight=3)
        by = {(t.path.split("/")[1], t.name): t for t in rep["types"]}
        check("draw:anchor-in-span-with-attrs", by[("a", "Heavy")].drawn_by == "anchor")
        check("draw:label-and-file", by[("a", "Contract")].drawn_by == "label")
        check("draw:name-only-fallback", by[("a", "Mode")].drawn_by == "name")
        check("draw:text-anchor", by[("b", "Solo")].drawn_by == "anchor")
        check("draw:ambiguous-name-not-drawn", by[("b", "Heavy")].drawn_by == "")
        check("draw:other-undrawn", by[("a", "Tiny")].drawn_by == "" and by[("a", "Unit")].drawn_by == "")
        rs = analyse(root, weight=3, strict=True)
        check("draw:strict-disables-name", {t.name: t for t in rs["types"] if t.crate == "a"}["Mode"].drawn_by == "")
        ra = rep["crates"]["a"]
        check("report:tier-counts", (ra["a_drawn"], ra["a_total"]) == (2, 3))
        check("report:modules-touched", (ra["modules_touched"], ra["modules"]) == (1, 2) and rep["crates"]["b"]["modules_touched"] == 1)
        check("report:lines-weighted", 0 < ra["lines_touched"] < ra["lines"])
        check("report:undrawn-sorted-by-weight", [t.name for t in rep["undrawn_a"]] == ["Tiny"])
        check("report:total-row", rep["total"]["a_total"] == rep["crates"]["a"]["a_total"] + rep["crates"]["b"]["a_total"])
        txt = render(rep, True, 40, False)
        check("report:render", "TOTAL" in txt and "crates/a/src/lib.rs:7  trait  Tiny  0  -> c4-classes-x" in txt)
        check("suggest:nearest-diagram", rep["suggest"]["crates/a/src/lib.rs::Tiny"] == "c4-classes-x")
        check("report:json", json.loads(subprocess.run([sys.executable, __file__, "--repo", td, "--json"], capture_output=True, text=True).stdout)["undrawn_a_count"] >= 1)
        w(d + "c4-classes-empty.json", cls())
        check("report:zero-anchor-diagram", analyse(root)["zero_anchor_diagrams"] == ["c4-classes-empty"])
        (root / d / "c4-classes-empty.json").unlink()

        # config: exemptions, ratchet, baseline
        cfgp = root / d / CONFIG_NAME
        cfgp.write_text(json.dumps({"weight": 3, "exempt": [{"type": "crates/a/src/lib.rs::Tiny", "why": "marker"}]}))
        rep = analyse(root)
        check("exempt:applies", rep["undrawn_a_count"] == 0 and rep["undrawn_a"][0].exempt == "marker")
        check("exempt:config-weight", rep["weight"] == 3)
        cfgp.write_text(json.dumps({"exempt": [{"type": "x::Y"}]}))
        check("exempt:no-why-exit-2", run(root) == 2)
        cfgp.write_text(json.dumps({"weight": 3, "exempt": [{"type": "crates/a/src/lib.rs::Gone", "why": "x"},
                                                           {"type": "crates/a/src/lib.rs::Contract", "why": "drawn anyway"}]}))
        rep = analyse(root)
        check("exempt:stale-both-ways", rep["stale_exemptions"] == ["crates/a/src/lib.rs::Contract", "crates/a/src/lib.rs::Gone"])
        check("exempt:stale-exit-1", run(root) == 1)
        cfgp.unlink()
        check("ratchet:no-baseline-exit-2", run(root, weight=3, ratchet=True) == 2)
        check("baseline:write", run(root, weight=3, baseline=True) == 0 and json.loads(cfgp.read_text())["baseline"] == {"tier_a_undrawn": 1})
        check("ratchet:at-baseline-ok", run(root, ratchet=True) == 0 or run(root, weight=3, ratchet=True) == 0)
        w("crates/a/src/lib.rs", lib.replace("#[cfg(test)]", "pub trait Fresh {}\n#[cfg(test)]"))
        check("ratchet:above-baseline-exit-1", run(root, weight=3, ratchet=True) == 1)
        cfgp.write_text(json.dumps({"weight": 3, "baseline": {"tier_a_undrawn": 5}}))
        check("ratchet:below-baseline-ok", run(root, ratchet=True) == 0)
        cfgp.unlink()
        w("crates/a/src/lib.rs", lib)

        # --backfill-evidence
        bf = tempfile.mkdtemp(prefix="tc_bf_")
        try:
            broot = Path(bf)
            (broot / "crates/a/src").mkdir(parents=True)
            (broot / "crates/b/src").mkdir(parents=True)
            (broot / "crates/a/src/lib.rs").write_text("pub struct Solo;\npub struct Twin;\n")
            (broot / "crates/b/src/lib.rs").write_text("pub struct Twin;\n")
            (broot / DIAGRAM_DIR).mkdir(parents=True)
            gp = broot / DIAGRAM_DIR / "c4-classes-z.json"
            gp.write_text(cls({"label": "Solo", "evidence": inferred}, {"label": "Twin", "evidence": inferred},
                              {"label": "Nope", "evidence": inferred}, {"label": "Done", "evidence": [{"tier": "source", "path": "x.rs"}]}))
            check("backfill:before-strict-zero", analyse(broot, strict=True)["undrawn_a_count"] == 0 and
                  not any(t.drawn_by for t in analyse(broot, strict=True)["types"]))
            r1 = backfill_evidence(broot)
            nodes = {n["label"]: n for n in json.loads(gp.read_text())["nodes"]}
            check("backfill:solo-from-index", {"tier": "source", "path": "crates/a/src/lib.rs"} in nodes["Solo"]["evidence"])
            check("backfill:ambiguous-left-alone", len(nodes["Twin"]["evidence"]) == 1 and len(r1["ambiguous"]) == 1 and r1["added"] == 1)
            check("backfill:unknown-and-done-untouched", len(nodes["Nope"]["evidence"]) == 1 and nodes["Done"]["evidence"] == [{"tier": "source", "path": "x.rs"}])
            (broot / DIAGRAM_DIR / "c4-classes-z.md").write_text("Twin is at `crates/b/src/lib.rs:1`.\n")
            r2 = backfill_evidence(broot)
            nodes = {n["label"]: n for n in json.loads(gp.read_text())["nodes"]}
            check("backfill:twin-from-prose-anchor", {"tier": "source", "path": "crates/b/src/lib.rs"} in nodes["Twin"]["evidence"] and r2["added"] == 1)
            check("backfill:idempotent", backfill_evidence(broot)["added"] == 0)
            strict_rep = analyse(broot, strict=True)
            check("backfill:strict-matches-after", {t.name for t in strict_rep["types"] if t.drawn_by} == {"Solo", "Twin"} or
                  sorted(t.path + t.name for t in strict_rep["types"] if t.drawn_by) == ["crates/a/src/lib.rsSolo", "crates/b/src/lib.rsTwin"])
        finally:
            shutil.rmtree(bf, ignore_errors=True)

        # --changed (needs git)
        g = lambda *a: subprocess.run(["git", "-C", td, *a], capture_output=True, text=True)
        if g("init", "-q", "-b", "main").returncode == 0:
            g("config", "user.email", "t@example.invalid")
            g("config", "user.name", "selftest")
            g("config", "commit.gpgsign", "false")
            g("add", "-A")
            g("commit", "-qm", "base")
            check("changed:nothing-changed", run(root, changed="HEAD") == 0)
            g("checkout", "-qb", "feat")
            w("crates/a/src/new.rs", "pub trait Newest {}\npub struct Plain;\n")
            g("add", "-A")
            g("commit", "-qm", "new")
            rep = analyse(root, "main")
            check("changed:scope-and-fail", [t.name for t in rep["failing"]] == ["Newest"] and [t.name for t in rep["scope"]] == ["Newest", "Plain"])
            check("changed:exit-1", run(root, changed="main") == 1)
            import contextlib
            import io
            _b = io.StringIO()
            with contextlib.redirect_stdout(_b):
                run(root, changed="main")
                run(root, changed="main", hint="make arch")
            check("changed:run-line-default-and-hint", "--changed main --suggest" in _b.getvalue() and "run: make arch" in _b.getvalue())
            w(d + CONFIG_NAME, json.dumps({"exempt": [{"type": "crates/a/src/new.rs::Newest", "why": "marker"}]}))
            g("add", "-A")
            g("commit", "-qm", "exempt")
            check("changed:exempt-exit-0", run(root, changed="main") == 0)
            (root / d / CONFIG_NAME).unlink()
            w(d + "c4-classes-y.json", cls({"label": "Newest", "evidence": [{"tier": "source", "path": "crates/a/src/new.rs", "line": 1}]}))
            g("add", "-A")
            g("commit", "-qm", "diagram")
            check("changed:drawn-exit-0", run(root, changed="main") == 0)
            w("crates/a/src/lib.rs", lib + "// touched\n")
            g("add", "-A")
            g("commit", "-qm", "touch old")
            rep = analyse(root, "main")
            check("changed:old-undrawn-is-review", [t.name for t in rep["review"]] == ["Tiny"] and rep["failing"] == [])
            check("changed:old-undrawn-exit-0", run(root, changed="main") == 0)
            g("mv", "crates/a/src/lib.rs", "crates/a/src/lib2.rs")
            g("commit", "-qam", "rename")
            rep = analyse(root, "main")
            check("changed:rename-keeps-old", rep["failing"] == [] and "Tiny" in [t.name for t in rep["review"]])
            w("crates/a/src/lib2.rs", lib.replace("#[cfg(test)]", "pub trait Added {}\n#[cfg(test)]") + "// touched\n")
            g("commit", "-qam", "new in old file")
            check("changed:new-in-touched-file-fails", [t.name for t in analyse(root, "main")["failing"]] == ["Added"])
        else:
            print("type_coverage selftest: git unavailable, --changed cases skipped", file=sys.stderr)

        with tempfile.TemporaryDirectory() as td2:
            check("nolang:exit-0", run(Path(td2)) == 0)
            check("nolang:message", render(analyse(Path(td2)), False, 40, False) == "type-coverage: no Rust source, skipped")

    if fails:
        print("type_coverage selftest FAILED:\n  " + "\n  ".join(fails), file=sys.stderr)
        return 1
    print("type_coverage selftest ok")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--repo", help="repository root")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--suggest", action="store_true", help="name the nearest class diagram for each undrawn tier-A type")
    ap.add_argument("--top", type=int, default=40, help="undrawn tier-A rows to print (0 = all)")
    ap.add_argument("--weight", type=int, help="tier-A weight threshold (default: config, else 8)")
    ap.add_argument("--strict", action="store_true", help="no name-only matching of nodes without file evidence")
    ap.add_argument("--changed", metavar="BASE_REF", help="exit 1 when a tier-A type new since BASE_REF is not drawn")
    ap.add_argument("--ratchet", action="store_true", help="exit 1 when undrawn tier-A exceeds the config baseline")
    ap.add_argument("--write-baseline", action="store_true", help="store the current undrawn tier-A count in the config")
    ap.add_argument("--backfill-evidence", action="store_true",
                    help="write path-only source evidence into c4-classes-*.json nodes that name a type and carry none (type index, then the prose anchors of the rendered .md), then exit")
    ap.add_argument("--hint", help="the command printed as `run: HINT` when the check fails (default: this tool with --suggest and the same arguments)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    if not args.repo:
        ap.error("--repo is required unless --selftest")
    if args.backfill_evidence:
        r = backfill_evidence(Path(args.repo))
        print(f"type-coverage: backfilled source evidence on {r['added']} node(s) in {len(r['files'])} file(s)")
        for a in r["ambiguous"]:
            print(f"  ambiguous, left alone: {a}")
        return 0
    return run(Path(args.repo), args.json, args.changed, args.suggest, args.top, args.weight, args.strict,
               args.ratchet, args.write_baseline, args.hint)


if __name__ == "__main__":
    sys.exit(main())
