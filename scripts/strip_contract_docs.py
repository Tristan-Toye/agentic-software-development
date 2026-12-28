#!/usr/bin/env python3
"""Remove the contract's doc comments from a build branch before it is pushed (`contract_docs: strip_before_push`).

A repository whose lint allows no doc comments (Envoy: `envoy/restrict-comments`) still gets a contract-first
build: the contract's doc comments exist during the build, because the blind test authors and the
contract-is-referee arbitration read them, and they are removed before anything is pushed. The dossier's
`## Contract` section stays the permanent copy of the contract. Spec: references/formats/repo-profile.md
(`contract_docs`), and the push step of references/work-on/phase-6.md and phase-9.md.

    strip_contract_docs.py --root R --dossier ID [--base REF]            strip, in the working tree
    strip_contract_docs.py --root R --dossier ID [--base REF] --check    exit 1 when the commit still adds one
    strip_contract_docs.py --root R --all-changed [--check] ...          every changed file, every symbol
    strip_contract_docs.py --selftest

What is removed: a doc comment that this build added (a line the diff from the base adds; a comment that was
on the base is never touched) to a symbol on the dossier's contract surface (a member of a surface type
counts). The doc forms: TypeScript/JavaScript JSDoc `/** ... */` and a run of `//` lines, Rust `///` and
`/** */`, C# `///`, Python docstrings. Also removed: a `promise: <id>/<category>` citation comment that the build
added to any changed or new file in TypeScript/JavaScript, Go, Java, Kotlin, C#, Rust, Python or Ruby (the test
authors' citations; a lint that refuses prose comments refuses them too). The comment forms are `//`, `#` and
`/* ... */` (nested in Kotlin and Rust). A whole-line citation goes whole; a citation after code on the same
line (`expect(x).toBe(1); // promise: W-1/edge`) goes alone and the code stays. A scanner skips strings, raw
strings, text blocks and character literals, so a `//` in a URL or a string starts no comment. The test code
stays.
What stays:
- A line the repository's lint allows: lint directives (`eslint-disable ... -- why`, `oxlint-...`),
  `@ts-expect-error`, `@vitest-environment`, triple-slash references, a JSDoc that is only `@public` or
  `@internal`, `# noqa`, `# type:`.
- `@invariant <text>` and `@external-contract <source>: <reason>`: rewritten to the single-line form the lint
  allows (`// @invariant <text>`; `#` in Python) where the doc comment was. A tag wrapped over several lines
  is joined into one line.
- A delimited comment (JSDoc, docstring) that mixes base lines and added lines whose delimiters were added
  is left as it is and reported `MIXED`: edit it by hand. `--check` fails on it.

The base: `--base REF` (default `origin/<branches.base>` of the repository profile), and the diff is from
`git merge-base HEAD REF`. `--check` reads the committed `HEAD` (what a push sends), not the working tree;
`--worktree-check` reads the working tree. The strip is idempotent: a second run removes nothing.

The contract surface: `scripts/contract_surface.py --root R --dossier ID` (JSON `{"files": [...], "symbols":
[{"file", "name"}]}`) when the plugin has it; otherwise the fallback in `contract_surface()` reads the
dossier's `## Contract` code blocks: their paths, and the names each block declares. `--all-changed` takes
every file the diff changes, every symbol.

Importable: `contract_surface(root, dossier)`, `plan(root, surface, base, ref)`, `push_refusal(root)` (the
guard of `git push`, used by hooks/bash_guard.py, gate_commit.py --push and fix_deferred_pr.py) and
`docs_present(root)` (read by run_gates.py to defer the lint gates). Both of the last two act only when the
profile says `contract_docs: strip_before_push`, and fail open on any error.

Contract paths are literal: `app/(group)/[param]/x.ts` is a path, never a glob (#884). A named source file
that does not resolve counts; when the contract names files and none resolves, every mode fails with
`resolved 0 of N contract files` and never reports clean. A `### New:`/`### Changed:` subsection with no code
block is skipped with `skipped: <heading> (no code block)` (#837), unless it names a source file: then it is a
prose-specified member and every doc comment the build added to that file goes (`prose: <heading>`, #842).
Doc comments on members of an inline type literal (`f({ a }: { /** doc */ a: string })`) go too (#880). Every
run prints `left behind: N` contract comment blocks (0 expected).

After the strip the same check that `docs_present()` reads (`leftovers()`: every contract member whose doc block
is still on disk, whatever the diff says) runs on the working tree. Each member found is printed `LEFT file:line
name`, and the exit is 1. `docs_present()` and `--check` read the same predicate, so a stripped tree is
reported clean to `run_gates.py` auto mode, and a tree with a block left is never reported clean.

Exit codes: 0 stripped or clean; 1 `--check` found contract docs, a MIXED block, or a block still on disk after
the strip; 2 unusable input.
No third-party imports.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

LANG_BY_EXT = {
    ".ts": "ts", ".tsx": "ts", ".mts": "ts", ".cts": "ts", ".js": "ts", ".jsx": "ts", ".mjs": "ts", ".cjs": "ts",
    ".rs": "rust", ".cs": "csharp", ".py": "python",
}
TAG_PREFIX = {"ts": "//", "rust": "//", "csharp": "//", "python": "#"}

# A comment text (without its `//`, `///`, `*` or `#`) that the lint allows, so it is never removed or flagged.
DIRECTIVE = re.compile(
    r"^(?:(?:eslint|oxlint)-(?:disable|enable)\S*\s|@ts-(?:expect-error|ignore|nocheck)\b|/\s*<reference\b|"
    r"@vitest-environment\s|prettier-ignore\b|(?:istanbul|c8|v8) ignore\b|biome-ignore\b|turbopackIgnore\b|"
    r"webpack\w+:|noqa\b|type:\s|pragma\b|#region\b|#endregion\b)")
JSDOC_DIRECTIVE = re.compile(r"^@(?:public(?:\s.*)?|internal)$")
TAG = re.compile(r"^@(invariant|external-contract)\b\s*(.*)$")

TS_DECL = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
    r"(?:function\s*\*?|class|interface|type|enum|const\s+enum|const|let|var|namespace|module)\s+([A-Za-z_$][\w$]*)")
TS_MEMBER = re.compile(
    r"^\s*(?:(?:public|private|protected|static|readonly|abstract|override|async|declare|get|set|accessor)\s+)*"
    r"(\*?\s*#?[A-Za-z_$][\w$]*)\s*[?!]?\s*(?:<[^>]*>\s*)?[(:=;,]")
RUST_DECL = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(?:async|const|unsafe|default|extern\s+\"[^\"]*\")\s+)*"
    r"(?:fn|struct|enum|trait|type|const|static|mod|union)\s+([A-Za-z_]\w*)")
RUST_IMPL = re.compile(r"^\s*(?:unsafe\s+)?impl\b(?:\s*<[^{]*?>)?\s+(?:[\w:<>, ]+\s+for\s+)?([A-Za-z_][\w:]*)")
RUST_MEMBER = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?([A-Za-z_]\w*)\s*[:,({]")
CS_TYPE = re.compile(r"\b(?:class|struct|interface|record|enum)\s+([A-Za-z_]\w*)")
CS_METHOD = re.compile(r"([A-Za-z_]\w*)\s*(?:<[^>()]*>)?\s*\(")
CS_PROP = re.compile(r"([A-Za-z_]\w*)\s*(?:\{|=>|=|;|,|$)")
PY_DECL = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)")
NOT_A_NAME = {"if", "for", "while", "switch", "return", "catch", "constructor", "new", "await", "throw", "else",
              "case", "default", "do", "try", "import", "export", "from", "yield", "typeof", "super", "this"}


class Unusable(Exception):
    """Input this script cannot use: no dossier, no git, an unknown base. Exit 2."""


def lang_of(path: str) -> str | None:
    return LANG_BY_EXT.get(os.path.splitext(path)[1].lower())


def git(root: str, *args: str, timeout: int = 30) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as err:
        return 1, str(err)
    return p.returncode, p.stdout if p.returncode == 0 else p.stderr


# --------------------------------------------------------------------------------------------- the surface


def resolve_dossier(root: str, dossier: str) -> str:
    if os.path.isfile(dossier):
        return dossier
    import driver_common as dc
    try:
        found = dc.resolve_dossier(dc.main_checkout(root), dossier, required=True, also=(root,))
    except dc.Surprise as err:
        raise Unusable(str(err)) from err
    return found or ""


def decl_name(line: str, lang: str) -> str | None:
    """The name a declaration line declares, or None for a line that declares nothing."""
    if lang == "ts":
        m = TS_DECL.match(line)
        if m:
            return m.group(1)
        m = TS_MEMBER.match(line)
        if m:
            name = m.group(1).lstrip("*").strip()
            return None if name in NOT_A_NAME and name != "constructor" else name
        return None
    if lang == "rust":
        m = RUST_DECL.match(line) or RUST_IMPL.match(line)
        if m:
            return m.group(1).split("::")[-1].split("<")[0]
        m = RUST_MEMBER.match(line)
        return m.group(1) if m and m.group(1) not in ("let", "use", "return", "match", "if", "else") else None
    if lang == "csharp":
        m = CS_TYPE.search(line)
        if m:
            return m.group(1)
        head = line.split("=>")[0]
        m = CS_METHOD.search(head)
        if m and m.group(1) not in NOT_A_NAME:
            return m.group(1)
        m = CS_PROP.search(line.strip())
        return m.group(1) if m and m.group(1) not in NOT_A_NAME else None
    if lang == "python":
        m = PY_DECL.match(line)
        return m.group(1) if m else None
    return None


def _fallback_surface(root: str, dossier: str) -> dict:
    """The dossier's `## Contract` code blocks: their paths, and the names each block declares."""
    import dossier_edit
    path = resolve_dossier(root, dossier)
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    try:
        blocks = dossier_edit.contract_blocks(lines, skipped=[])  # a data subsection is skipped (#837)
    except dossier_edit.Refused as err:
        raise Unusable(f"{path}: {err}") from err
    files: list[str] = []
    symbols: list[dict] = []
    for rel, a, b in blocks:
        lang = lang_of(rel)
        if not lang:
            continue
        if rel not in files:
            files.append(rel)
        for line in lines[a:b]:
            name = decl_name(line, lang)
            if name and {"file": rel, "name": name} not in symbols:
                symbols.append({"file": rel, "name": name})
    return {"files": files, "symbols": symbols}


def _path_token(token: str) -> str:
    """A heading token as a literal path: a stray unmatched `(`/`)` or trailing `:` is dropped, a balanced
    `(app)` or `[slug]` segment stays (#852 grammar, `footprint_paths.py`)."""
    import footprint_paths
    token = footprint_paths.clean_path(token.strip("`").rstrip(":"))
    while token.endswith(")") and token.count(")") > token.count("("):
        token = token[:-1]
    return token


def contract_named(lines: list[str]) -> list[str]:
    """Every source file path the `###` headings under `## Contract` name, in order, as literal paths:
    brackets and parentheses are path characters (#884), never a glob."""
    out: list[str] = []
    inside = False
    for line in lines:
        if line.startswith("## "):
            inside = line[3:].strip().strip("`").lower() == "contract"
            continue
        if not inside or not line.startswith("### "):
            continue
        for tok in re.findall(r"[^\s`'\",;]+", line[4:]):
            tok = _path_token(tok)
            if tok and lang_of(tok) and tok not in out:
                out.append(tok)
    return out


def _with_prose(root: str, dossier: str, surface: dict) -> dict:
    """Add what the code blocks do not show: SURFACE["named"] (every source file the contract's headings name),
    the `### Changed:`/`### New:` subsections with no code block that name a source file (a prose-specified member:
    every doc comment the build added to that file is a contract comment, #842) and SURFACE["skipped"] (the
    other subsections with no code block: a JSON fixture, a table; a note, never an error, #837)."""
    try:
        import dossier_edit
        with open(resolve_dossier(root, dossier), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        skipped: list[tuple[str, str]] = []
        dossier_edit.contract_blocks(lines, skipped=skipped)
    except Exception:  # noqa: BLE001 - the surface alone is still usable
        return surface
    surface["named"] = contract_named(lines)
    surface["prose"], surface["skipped"] = [], []
    files = list(surface.get("files", []))
    for heading, path in skipped:
        if lang_of(path):
            surface["prose"].append(heading)
            if path not in files:
                files.append(path)
        else:
            surface["skipped"].append(heading)
    surface["files"] = files
    return surface


def contract_surface(root: str, dossier: str) -> dict:
    """{"files": [...], "symbols": [{"file", "name"}]} of one dossier, plus "named", "prose" and "skipped"
    (see `_with_prose`). Reads the sibling `contract_surface.py` when present, else the dossier's
    `## Contract` blocks."""
    return dict(_with_prose(root, dossier, _surface_of_blocks(root, dossier)), dossier=dossier)


def _surface_of_blocks(root: str, dossier: str) -> dict:
    """The one swap point for the members the code blocks declare."""
    script = os.path.join(HERE, "contract_surface.py")
    if os.path.isfile(script):
        # --declared: the members the dossier declares, whether or not they carry a doc comment in the working
        # tree right now (`--check` reads the committed head, not the working tree).
        p = subprocess.run([sys.executable, script, "--root", root, "--dossier", dossier, "--declared"],
                           capture_output=True, text=True, timeout=120)
        if p.returncode == 0:
            try:
                data = json.loads(p.stdout)
                if isinstance(data, dict) and isinstance(data.get("files"), list) and data["files"]:
                    data.setdefault("symbols", [])
                    return data
            except ValueError:
                pass
    return _fallback_surface(root, dossier)


def changed_surface(root: str, base: str, ref: str | None) -> dict:
    """--all-changed: every source file the diff from `base` changes, every symbol."""
    args = ["diff", "--name-only", "--diff-filter=AMR", base] + ([ref] if ref else [])
    rc, out = git(root, *args)
    if rc != 0:
        raise Unusable(f"git diff against {base} failed: {out.strip()[:200]}")
    return {"files": [f for f in out.splitlines() if f and lang_of(f)], "symbols": []}


# --------------------------------------------------------------------------------------------- the model


@dataclass
class Block:
    start: int                  # first line (0-based, inclusive)
    end: int                    # last line (inclusive)
    kind: str                   # "line" (a run of // or ///), "delimited" (/** */), "docstring"
    decl: int | None = None     # the declaration line it documents
    name: str | None = None
    containers: list[str] = field(default_factory=list)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def comment_text(line: str, lang: str) -> str:
    """A comment line without its markers: `// x`, `/// x`, ` * x`, `/** x */`, `# x`."""
    s = line.strip()
    for opener in ("/**", "///", "//!", "//", "/*", "#"):
        if s.startswith(opener) and not (opener == "#" and lang != "python"):
            s = s[len(opener):]
            break
    else:
        if s.startswith("*") and not s.startswith("*/"):
            s = s[1:]
    if s.endswith("*/"):
        s = s[:-2]
    return s.strip().strip('"').strip("'").strip() if lang == "python" else s.strip()


def _is_line_comment(line: str, lang: str) -> bool:
    s = line.lstrip()
    if lang in ("rust", "csharp"):
        return s.startswith("///") and not s.startswith("////")
    if lang == "ts":
        return s.startswith("//")
    return False


def _skippable(line: str, lang: str) -> bool:
    """A line between a doc comment and its declaration: a decorator or an attribute."""
    s = line.strip()
    if lang in ("ts", "python"):
        return s.startswith("@")
    if lang == "rust":
        return s.startswith("#[")
    if lang == "csharp":
        return s.startswith("[") and s.endswith("]")
    return False


def _containers(lines: list[str], decl: int, lang: str) -> list[str]:
    """The names of the declarations that enclose line `decl`, by indentation (outermost last)."""
    out: list[str] = []
    want = _indent(lines[decl])
    for j in range(decl - 1, -1, -1):
        line = lines[j]
        if not line.strip() or _indent(line) >= want:
            continue
        name = decl_name(line, lang)
        if not name:
            continue  # a brace on its own line, a statement: the header is further up
        out.append(name)
        want = _indent(line)
        if want == 0:
            break
    return out


def doc_blocks(lines: list[str], lang: str) -> list[Block]:
    out: list[Block] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        s = line.strip()
        if lang == "python":
            m = PY_DECL.match(line)
            if m:
                j, depth = i, 0
                while j < n:  # the header may span lines: up to the `:` that closes it
                    depth += lines[j].count("(") + lines[j].count("[") - lines[j].count(")") - lines[j].count("]")
                    if depth <= 0 and lines[j].rstrip().endswith(":"):
                        break
                    j += 1
                k = j + 1
                while k < n and not lines[k].strip():
                    k += 1
                if k < n and re.match(r"^\s*[rRbBuU]?(\"\"\"|''')", lines[k]):
                    quote = re.match(r"^\s*[rRbBuU]?(\"\"\"|''')", lines[k]).group(1)
                    rest = lines[k].split(quote, 1)[1]
                    end = k
                    if quote not in rest:
                        end = k + 1
                        while end < n and quote not in lines[end]:
                            end += 1
                    out.append(Block(k, min(end, n - 1), "docstring", i, m.group(1), _containers(lines, i, lang)))
                    i = end + 1
                    continue
            i += 1
            continue
        if (lang in ("ts", "rust") and s.startswith("/**") and not s.startswith("/**/")):
            end = i
            while end < n and "*/" not in (lines[end] if end > i else lines[end][lines[end].index("/**") + 3:]):
                end += 1
            block = Block(i, min(end, n - 1), "delimited")
        elif _is_line_comment(line, lang):
            end = i
            while end + 1 < n and _is_line_comment(lines[end + 1], lang) and _indent(lines[end + 1]) == _indent(line):
                end += 1
            block = Block(i, end, "line")
        else:
            i += 1
            continue
        d = block.end + 1
        while d < n and _skippable(lines[d], lang):
            d += 1
        if d < n and lines[d].strip():
            name = decl_name(lines[d], lang)
            if name:
                block.decl, block.name, block.containers = d, name, _containers(lines, d, lang)
        out.append(block)
        i = block.end + 1
    return out


def on_surface(block: Block, names: set[str] | None) -> bool:
    if block.name is None:
        return False
    if names is None:  # the file is on the surface with no symbol list: every symbol in it
        return True
    candidates = {block.name, *block.containers}
    return any(re.split(r"::|\.|#", s)[-1] in candidates for s in names)


def _kept(text: str, lang: str) -> bool:
    return bool(DIRECTIVE.match(text))


def _tags(lines: list[str], block: Block, lang: str) -> list[str]:
    """The block's @invariant / @external-contract tags, each joined into one line of the allowed form."""
    out: list[str] = []
    texts = [comment_text(lines[k], lang) for k in range(block.start, block.end + 1)]
    if block.kind == "docstring":
        first = lines[block.start].strip()
        texts[0] = re.sub(r"^[rRbBuU]?(\"\"\"|''')", "", first).strip()
        texts = [re.sub(r"(\"\"\"|''')\s*$", "", t).strip() for t in texts]
    cur: list[str] | None = None
    for t in texts + [""]:
        m = TAG.match(t)
        if m or not t or t.startswith("@"):
            if cur:
                out.append(" ".join(x for x in cur if x))
            cur = [f"@{m.group(1)}", m.group(2).strip()] if m else None
        elif cur is not None:
            cur.append(t)
    prefix = TAG_PREFIX[lang]
    return [f"{prefix} {t}" for t in out if len(t.split()) > 1]


@dataclass
class Edit:
    file: str
    line: int          # 1-based, for the report
    name: str
    removed: list[int]  # 0-based line indexes removed
    insert: list[str]   # lines inserted at `at` (default: the first removed line)
    mixed: bool = False
    at: int | None = None
    inline: bool = False  # INSERT is the rewritten line of an inline comment, not a kept tag


def plan_text(rel: str, text: str, base_text: str | None, names: set[str] | None) -> list[Edit]:
    """The edits that strip `text` (one file) of the contract docs the diff from `base_text` adds."""
    lang = lang_of(rel)
    if not lang:
        return []
    lines = text.split("\n")
    base_lines = base_text.split("\n") if base_text is not None else []
    added: set[int] = set()
    for tag, _a1, _a2, b1, b2 in difflib.SequenceMatcher(None, base_lines, lines, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            added.update(range(b1, b2))
    edits: list[Edit] = []
    for block in doc_blocks(lines, lang):
        span = range(block.start, block.end + 1)
        new_lines = [k for k in span if k in added]
        if not new_lines or not on_surface(block, names):
            continue
        texts = {k: comment_text(lines[k], lang) for k in span}
        if block.kind == "delimited":
            whole = " ".join(t for t in texts.values() if t).strip()
            if JSDOC_DIRECTIVE.match(whole):
                continue
        ind = re.match(r"[ \t]*", lines[block.start]).group()
        label = block.name or "?"
        if block.kind == "line":
            removed, insert = [], []
            for k in new_lines:
                t = texts[k]
                if TAG.match(t):
                    if lang == "ts" and not lines[k].lstrip().startswith("///"):
                        continue  # `// @invariant ...` is already the single-line form the lint allows
                    removed.append(k)
                    if len(t.split()) > 1:
                        insert.append(f"{ind}{TAG_PREFIX[lang]} {t}")
                elif not _kept(t, lang):
                    removed.append(k)
            if removed:
                edits.append(Edit(rel, block.start + 1, label, removed, insert))
            continue
        opener_closer_added = block.start in added and block.end in added
        if len(new_lines) == len(span):
            insert = [ind + t for t in _tags(lines, block, lang)]
            removed = list(span)
            if block.kind == "docstring":
                nxt = block.end + 1
                while nxt < len(lines) and not lines[nxt].strip():
                    nxt += 1
                decl_ind = _indent(lines[block.decl]) if block.decl is not None else 0
                if nxt >= len(lines) or _indent(lines[nxt]) <= decl_ind:
                    insert = insert + [ind + "pass"]
            edits.append(Edit(rel, block.start + 1, label, removed, insert))
        elif not opener_closer_added and block.start not in added and block.end not in added:
            removed = [k for k in new_lines if not _kept(texts[k], lang)]
            if removed:
                tags = [f"{ind}{TAG_PREFIX[lang]} {texts[k]}" for k in removed
                        if TAG.match(texts[k]) and len(texts[k].split()) > 1]
                edits.append(Edit(rel, removed[0] + 1, label, removed, tags, at=block.start))
        else:
            edits.append(Edit(rel, block.start + 1, label, [], [], mixed=True))
    return edits + inline_edits(rel, text, base_text, names)


def _line_starts(lines: list[str]) -> list[int]:
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    return starts


def inline_docs(rel: str, text: str, names: set[str] | None) -> list[tuple[int, int, int, int, str]]:
    """The `/** ... */` comments of a TypeScript/JavaScript file that share a line with code, on a surface
    declaration: the members of an inline type literal, `f({ a }: { /** doc */ a: string; /** doc */ b?: number })`
    (#880). (first line, last line, start offset, end offset, label); a lint directive and a promise citation
    are never listed."""
    if lang_of(rel) != "ts" or "/**" not in text:
        return []
    lines = text.split("\n")
    starts = _line_starts(lines)
    out = []
    for a, b, body in scan_comments(text, "ts"):
        if not text.startswith("/**", a) or text.startswith("/**/", a) or PROMISE.match(body):
            continue
        first = max(k for k in range(len(starts)) if starts[k] <= a)
        last = max(k for k in range(len(starts)) if starts[k] <= b - 1)
        if not (text[starts[first]:a].strip() or text[b:starts[last] + len(lines[last])].strip()):
            continue  # a comment on its own lines: doc_blocks owns it
        if JSDOC_DIRECTIVE.match(body.strip("* \t\n")):
            continue
        name = decl_name(lines[first], "ts")
        block = Block(first, last, "delimited", first, name, _containers(lines, first, "ts"))
        if block.name is None:
            block.name = block.containers[0] if block.containers else None
        if on_surface(block, names):
            out.append((first, last, a, b, block.name or "?"))
    return out


def inline_edits(rel: str, text: str, base_text: str | None, names: set[str] | None) -> list[Edit]:
    """One edit per inline doc comment (`inline_docs`) whose lines the build added; the code stays."""
    found = inline_docs(rel, text, names)
    if not found:
        return []
    lines = text.split("\n")
    base_lines = base_text.split("\n") if base_text is not None else []
    added: set[int] = set()
    for tag, _a1, _a2, b1, b2 in difflib.SequenceMatcher(None, base_lines, lines, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            added.update(range(b1, b2))
    starts = _line_starts(lines)
    by_line: dict[tuple[int, int], list[tuple[int, int, str]]] = {}
    for first, last, a, b, label in found:
        if all(k in added for k in range(first, last + 1)):
            by_line.setdefault((first, last), []).append((a, b, label))
    edits: list[Edit] = []
    for (first, last), spans in sorted(by_line.items()):
        origin = starts[first]
        seg = text[origin:starts[last] + len(lines[last])]
        for a, b, _label in sorted(spans, reverse=True):  # right to left keeps the offsets valid
            before, tail = seg[:a - origin], seg[b - origin:].lstrip()
            seg = (before.rstrip() + tail) if tail[:1] in (",", ";", ")", "}", "]") else (before + tail)
        edits.append(Edit(rel, first + 1, spans[0][2], list(range(first, last + 1)), [seg] if seg.strip() else [], at=first, inline=True))
    return edits


def apply_edits(text: str, edits: list[Edit]) -> str:
    lines = text.split("\n")
    drop: set[int] = set()
    inserts: dict[int, list[str]] = {}
    for e in edits:
        if e.mixed or not e.removed:
            continue
        drop.update(e.removed)
        inserts.setdefault(min(e.removed) if e.at is None else e.at, []).extend(e.insert)
    out: list[str] = []
    for k, line in enumerate(lines):
        out.extend(inserts.get(k, []))
        if k not in drop:
            out.append(line)
    return "\n".join(out)


# --------------------------------------------------------------------------------------------- the runs


def default_base(root: str) -> str:
    """The ref the build forked from: of `origin/<branches.base>` and the open batch branches on origin
    (`delivery.stub.branch`), the one that lacks the fewest commits of HEAD. A build on a batch branch then answers for
    its own comments only. The profile's base wins a tie; the branch's own copy on origin never counts."""
    try:
        import repo_profile
        branch = repo_profile.get(root, "branches.base")
    except Exception:  # noqa: BLE001 - the profile's own error is reported by its loader elsewhere
        return "origin/development"
    base = f"origin/{branch}"
    try:
        import branches
        own = git(root, "symbolic-ref", "-q", "--short", "HEAD")[1].strip()
        rc, out = git(root, "for-each-ref", "--format=%(refname:lstrip=3) %(ahead-behind:HEAD)",
                      f"refs/remotes/origin/{branch}", f"refs/remotes/origin/{branches.stub_prefix(root)}**")  # not every ref: each one costs a walk
        if rc != 0:  # a git older than 2.41 has no ahead-behind
            return base
        lacks = {name: int(n) for name, _, n in (line.split() for line in out.splitlines() if line.count(" ") == 2)
                 if name == branch or (name != own and branches.is_batch(root, name))}
        return f"origin/{min(lacks, key=lambda n: (lacks[n], n != branch, n))}" if lacks else base
    except Exception:  # noqa: BLE001
        return base


def merge_base(root: str, ref: str) -> str:
    rc, out = git(root, "merge-base", "HEAD", ref)
    if rc == 0 and out.strip():
        return out.strip()
    rc, out = git(root, "rev-parse", "--verify", ref + "^{commit}")
    if rc == 0 and out.strip():
        return out.strip()
    raise Unusable(f"the base {ref!r} does not resolve in {root}")


def show(root: str, ref: str, path: str) -> str | None:
    rc, out = git(root, "cat-file", "-p", f"{ref}:{path}")  # not `show`: it exits 0 with no text for a missing file in a `[param]` folder
    return out if rc == 0 else None


def _by_file(surface: dict) -> dict[str, set[str] | None]:
    """The surface files, each with its member names (None: every symbol in the file)."""
    by_file: dict[str, set[str] | None] = {f: None for f in surface.get("files", [])}
    for s in surface.get("symbols", []):
        f, name = s.get("file"), s.get("name")
        if f and name:
            current = by_file.get(f)
            by_file[f] = (current or set()) | {name}
    return by_file


def _read(root: str, ref: str | None, rel: str) -> str | None:
    if ref:
        return show(root, ref, rel)
    full = os.path.join(root, rel)
    return open(full, encoding="utf-8", errors="replace").read() if os.path.isfile(full) else None


def plan(root: str, surface: dict, base: str, ref: str | None) -> list[Edit]:
    """Every edit over the surface files. `ref` None reads the working tree, else that commit."""
    by_file = _by_file(surface)
    edits: list[Edit] = []
    for rel in sorted(by_file):
        text = _read(root, ref, rel)
        if text is None:
            continue
        edits += plan_text(rel, text, show(root, base, rel), by_file[rel])
    edits += plan_citations(root, base, ref)
    return edits


def leftover_text(rel: str, text: str, base_text: str | None, names: set[str] | None) -> list[Edit]:
    """The contract members of one file whose doc block is on disk now, whatever the diff says: a block with
    at least one line the base does not have, on a surface member, that the lint would refuse. The one
    check the strip's report and `run_gates.py` auto mode share. Lint directives, a JSDoc that is only
    `@public`/`@internal` and the single-line `// @invariant` form are allowed, so they never count."""
    lang = lang_of(rel)
    if not lang:
        return []
    lines = text.split("\n")
    base_set = {ln.strip() for ln in (base_text or "").split("\n")}
    out: list[Edit] = []
    for block in doc_blocks(lines, lang):
        if not on_surface(block, names):
            continue
        span = range(block.start, block.end + 1)
        if all(lines[k].strip() in base_set for k in span):
            continue  # the base's own comment: the strip never touches it
        texts = {k: comment_text(lines[k], lang) for k in span}
        if block.kind == "line":
            bad = [k for k in span if lines[k].strip() not in base_set and not _kept(texts[k], lang)
                   and not (TAG.match(texts[k]) and not lines[k].lstrip().startswith("///"))]
            if bad:
                out.append(Edit(rel, block.start + 1, block.name or "?", bad, []))
            continue
        whole = " ".join(t for t in texts.values() if t).strip()
        if block.kind == "delimited" and JSDOC_DIRECTIVE.match(whole):
            continue
        out.append(Edit(rel, block.start + 1, block.name or "?", list(span), []))
    seen: set[int] = set()
    for first, last, _a, _b, label in inline_docs(rel, text, names):
        if first not in seen and not all(lines[k].strip() in base_set for k in range(first, last + 1)):
            seen.add(first)
            out.append(Edit(rel, first + 1, label, list(range(first, last + 1)), []))
    return out


def leftovers(root: str, surface: dict, base: str, ref: str | None) -> list[Edit]:
    """`leftover_text` over every surface file; `ref` None reads the working tree, else that commit."""
    by_file = _by_file(surface)
    out: list[Edit] = []
    for rel in sorted(by_file):
        text = _read(root, ref, rel)
        if text is not None:
            out += leftover_text(rel, text, show(root, base, rel), by_file[rel])
    return out


def outstanding(root: str, surface: dict, base: str, ref: str | None) -> list[Edit]:
    """What a strip still owes: the planned edits plus every contract doc block left on disk."""
    found = plan(root, surface, base, ref)
    seen = {(e.file, e.line) for e in found}
    found += [e for e in leftovers(root, surface, base, ref) if (e.file, e.line) not in seen]
    if surface.get("dossier"):  # a comment moved or renamed off the surface in a later round
        import restore_contract_docs
        seen = {(e.file, e.line) for e in found}
        found += [e for e in restore_contract_docs.leaked(root, surface["dossier"], base, ref)
                  if (e.file, e.line) not in seen]
    return found


# The languages the test authors write citations in (#747): the repository profiles' stacks. A citation
# is a comment whose text starts `promise:`; the scanner below finds comments, so a `//` inside a string or
# a URL is never one.
CITATION_LANG_BY_EXT = {
    **LANG_BY_EXT,
    ".go": "go", ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".rb": "ruby",
}
LINE_COMMENT = {"ts": ("//",), "go": ("//",), "java": ("//",), "kotlin": ("//",), "csharp": ("//",), "rust": ("//",),
                "python": ("#",), "ruby": ("#",)}
BLOCK_COMMENT = {"ts": ("/*", "*/", False), "go": ("/*", "*/", False), "java": ("/*", "*/", False),
                 "kotlin": ("/*", "*/", True), "csharp": ("/*", "*/", False), "rust": ("/*", "*/", True)}
# (opener, closer, backslash escapes, may span lines), longest opener first.
STRING_FORMS = {
    "ts": [('"', '"', True, False), ("'", "'", True, False), ("`", "`", True, True)],
    "go": [('"', '"', True, False), ("'", "'", True, False), ("`", "`", False, True)],
    "java": [('"""', '"""', True, True), ('"', '"', True, False), ("'", "'", True, False)],
    "kotlin": [('"""', '"""', False, True), ('"', '"', True, False), ("'", "'", True, False)],
    "csharp": [('$@"', '"', False, True), ('@$"', '"', False, True), ('@"', '"', False, True),
               ('"""', '"""', False, True), ('"', '"', True, False), ("'", "'", True, False)],
    "rust": [('"', '"', True, True)],
    "python": [('"""', '"""', True, True), ("'''", "'''", True, True), ('"', '"', True, False),
               ("'", "'", True, False)],
    "ruby": [('"', '"', True, True), ("'", "'", True, True), ("`", "`", True, True)],
}
RUST_RAW = re.compile(r'b?r(#*)"')
RUST_CHAR = re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]+\}|.)|[^\\'\n])'")
PROMISE = re.compile(r"^[\s*]*promise:\s*\S")


def _string_end(text: str, i: int, close: str, escapes: bool, multiline: bool, verbatim_quote: bool) -> int:
    """The offset after the string whose body starts at `i`; an unclosed one ends at its line (or the file)."""
    n = len(text)
    while i < n:
        c = text[i]
        if escapes and c == "\\":
            i += 2
            continue
        if c == "\n" and not multiline:
            return i
        if text.startswith(close, i):
            if verbatim_quote and text.startswith(close * 2, i):
                i += 2
                continue
            return i + len(close)
        i += 1
    return n


def scan_comments(text: str, lang: str) -> list[tuple[int, int, str]]:
    """Every comment of `text` as (start, end, body): the offsets are into `text`, the body is the text
    between the delimiters. Strings, raw strings and character literals are skipped, so a `//` or `#` inside
    one starts no comment. A scanner, not a parser: a regex literal or a macro body may fool it."""
    out: list[tuple[int, int, str]] = []
    n, i = len(text), 0
    lines = LINE_COMMENT[lang]
    block = BLOCK_COMMENT.get(lang)
    forms = STRING_FORMS[lang]
    while i < n:
        opener = next((p for p in lines if text.startswith(p, i)), None)
        if opener:
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append((i, j, text[i + len(opener):j]))
            i = j
            continue
        if block and text.startswith(block[0], i):
            depth, j = 1, i + len(block[0])
            while j < n and depth:
                if block[2] and text.startswith(block[0], j):
                    depth, j = depth + 1, j + len(block[0])
                elif text.startswith(block[1], j):
                    depth, j = depth - 1, j + len(block[1])
                else:
                    j += 1
            body_end = j - len(block[1]) if depth == 0 else j
            out.append((i, j, text[i + len(block[0]):max(i + len(block[0]), body_end)]))
            i = j
            continue
        if lang == "rust":
            prev_word = i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_")
            m = None if prev_word else RUST_RAW.match(text, i)
            if m:
                close = '"' + m.group(1)
                j = text.find(close, m.end())
                i = n if j < 0 else j + len(close)
                continue
            if text[i] == "'":
                m = RUST_CHAR.match(text, i)
                i = m.end() if m else i + 1
                continue
        form = next((f for f in forms if text.startswith(f[0], i)), None)
        if form:
            verbatim = form[0] in ('@"', '$@"', '@$"')
            i = _string_end(text, i + len(form[0]), form[1], form[2], form[3], verbatim)
            continue
        i += 1
    return out


def citation_edits(rel: str, text: str, base_text: str | None) -> list[Edit]:
    """One edit per `promise: <id>/<category>` comment that the diff from `base_text` adds to a test file
    (#747): a whole-line comment goes entirely; a comment after code on the same line goes alone, and the
    code stays. Any comment form of the language counts (`//`, `#`, `/* */`). A citation on the base, a
    string that reads `// promise:` and any other comment stay."""
    lang = CITATION_LANG_BY_EXT.get(os.path.splitext(rel)[1].lower())
    if not lang or "promise:" not in text:
        return []
    lines = text.split("\n")
    base_lines = base_text.split("\n") if base_text is not None else []
    added: set[int] = set()
    for tag, _a1, _a2, b1, b2 in difflib.SequenceMatcher(None, base_lines, lines, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            added.update(range(b1, b2))
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)

    def line_of(offset: int) -> int:
        return max(k for k in range(len(starts)) if starts[k] <= offset)

    edits: list[Edit] = []
    for a, b, body in scan_comments(text, lang):
        if not PROMISE.match(body):
            continue
        first, last = line_of(a), line_of(b - 1)
        if not all(k in added for k in range(first, last + 1)):
            continue
        before = text[starts[first]:a]
        after = text[b:starts[last] + len(lines[last])]
        if before.strip():
            kept = before.rstrip() + ((" " + after.lstrip()) if after.strip() else "")
        else:
            kept = (before + after.lstrip()) if after.strip() else ""
        removed = list(range(first, last + 1))
        edits.append(Edit(rel, first + 1, "promise citation", removed, [kept] if kept.strip() else [], at=first))
    return edits


def plan_citations(root: str, base: str, ref: str | None) -> list[Edit]:
    """The promise citations the build added to the files it changed or added (the test authors' `// promise:`
    lines, #747): a repository whose lint refuses prose comments refuses them too, so they are
    stripped with the contract docs. The working tree also counts a file git does not track yet."""
    rc, out = git(root, "diff", "--name-only", "--diff-filter=AMR", base, *([ref] if ref else []))
    if rc != 0:
        return []
    files = [f for f in out.splitlines() if f]
    if not ref:
        rc, new = git(root, "ls-files", "--others", "--exclude-standard")
        files += [f for f in new.splitlines() if f] if rc == 0 else []
    edits: list[Edit] = []
    for rel in sorted(set(files)):
        if not CITATION_LANG_BY_EXT.get(os.path.splitext(rel)[1].lower()):
            continue
        if ref:
            text = show(root, ref, rel)
        else:
            full = os.path.join(root, rel)
            text = open(full, encoding="utf-8", errors="replace").read() if os.path.isfile(full) else None
        if text is not None and "promise:" in text:
            edits += citation_edits(rel, text, show(root, base, rel))
    return edits


def strip(root: str, surface: dict, base: str) -> list[Edit]:
    edits = plan(root, surface, base, None)
    for rel in sorted({e.file for e in edits if e.removed}):
        full = os.path.join(root, rel)
        with open(full, encoding="utf-8") as fh:
            text = fh.read()
        new = apply_edits(text, [e for e in edits if e.file == rel])
        if new != text:
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(new)
    return edits


def report(edits: list[Edit], verb: str) -> list[str]:
    out = []
    for e in edits:
        if e.mixed:
            out.append(f"MIXED {e.file}:{e.line} {e.name} — the comment holds base lines and added delimiters; "
                       f"left as it is, edit it by hand")
        else:
            kept = "" if e.inline else f", kept {len(e.insert)} line(s) as {', '.join(sorted({l.split()[1] for l in e.insert if len(l.split()) > 1}))}" if e.insert else ""
            out.append(f"{verb} {e.file}:{e.line} {e.name} — {len(e.removed)} line(s){kept}")
    return out


def unresolved(root: str, surface: dict, ref: str | None) -> tuple[int, list[str]]:
    """(how many source files the contract names, those that do not resolve): a named file resolves when
    it is on the surface and exists in the tree (or at REF). A contract that names files and resolves none
    is never reported clean (#884)."""
    named = surface.get("named", [])
    on = set(surface.get("files", []))
    return len(named), [f for f in named if f not in on or _read(root, ref, f) is None]


def surface_for(root: str, dossier: str | None, all_changed: bool, base: str, ref: str | None) -> dict:
    if dossier:
        return contract_surface(root, dossier)
    if all_changed:
        return changed_surface(root, base, ref)
    raise Unusable("name the dossier (--dossier ID) or pass --all-changed")


def _strip_mode(root: str) -> bool:
    import repo_profile
    return repo_profile.get(root, "contract_docs") == "strip_before_push"


def _derive_dossier(root: str) -> str | None:
    try:
        import driver_common as dc
        return dc.derive_dossier(dc.main_checkout(root), root)
    except Exception:  # noqa: BLE001
        return None


def push_refusal(root: str) -> str | None:
    """The reason a push from `root` is refused, or None. Only under `contract_docs: strip_before_push`; the
    committed HEAD is checked against the branch the build forked from (`default_base`). Fails open: any error
    allows the push, except in a worktree whose comments were restored."""
    try:
        if not _strip_mode(root):
            return None
        base = merge_base(root, default_base(root))
        dossier = _derive_dossier(root)
        surface = contract_surface(root, dossier) if dossier else changed_surface(root, base, "HEAD")
        found = outstanding(root, surface, base, "HEAD")
    except Exception as err:  # noqa: BLE001 - a guard never blocks on its own failure
        import restore_contract_docs
        if os.path.isfile(restore_contract_docs.state_file_or_empty(root)):
            return f"contract-docs guard: the restored contract comments could not be checked ({err}); fix that first."
        return None
    if not found:
        return None
    first = report(found, "DOC")[:3]
    cmd = f"python3 {os.path.join(HERE, 'strip_contract_docs.py')} --root {root} " + (
        f"--dossier {dossier}" if dossier else "--all-changed")
    return (f"contract-docs guard: this repository's profile says `contract_docs: strip_before_push`, and the "
            f"commit you push still adds {len(found)} contract doc comment(s): {'; '.join(first)}. Strip them, run "
            f"the gates (lint runs now), commit, then push: `{cmd}`. The contract stays in the dossier's "
            f"`## Contract` section.")


def docs_present(root: str) -> bool | None:
    """Under strip_before_push: True when the working tree still holds contract docs the build added, False
    when it holds none, None when the profile does not strip or the answer is unknown."""
    try:
        if not _strip_mode(root):
            return None
        base = merge_base(root, default_base(root))
        dossier = _derive_dossier(root)
        surface = contract_surface(root, dossier) if dossier else changed_surface(root, base, None)
        return bool(outstanding(root, surface, base, None))
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------------------------- selftest

TS_BASE = """export function keep(a: number): number {
  return a
}
"""

TS_HEAD = """/**
 * Adds two numbers. Rounds half-up.
 * @invariant the result is never NaN
 *   for finite inputs
 * @external-contract stripe-api: the amount is in cents
 * @throws {RangeError} when a is negative
 */
export function add(a: number, b: number): number {
  return a + b
}

export function keep(a: number): number {
  return a
}

/** @public */
export const VERSION = 1

export class Box {
  /** The number of items, zero for a new box. */
  size(): number {
    return 0
  }

  // oxlint-disable-next-line no-magic -- the fixture size
  // The capacity, eight by default.
  cap = 8
}

/** A helper outside the contract. */
export function other(): void {}
"""

TS_STRIPPED = """// @invariant the result is never NaN for finite inputs
// @external-contract stripe-api: the amount is in cents
export function add(a: number, b: number): number {
  return a + b
}

export function keep(a: number): number {
  return a
}

/** @public */
export const VERSION = 1

export class Box {
  size(): number {
    return 0
  }

  // oxlint-disable-next-line no-magic -- the fixture size
  cap = 8
}

/** A helper outside the contract. */
export function other(): void {}
"""

PY_HEAD = '''def f(x):
    """Rounds half-up.

    @invariant x is never mutated
    """
    return x


def g():
    """Only a stub."""
'''

PY_STRIPPED = '''def f(x):
    # @invariant x is never mutated
    return x


def g():
    pass
'''

RUST_BASE = """/// Pre-existing doc.
pub fn old() {}
"""

RUST_HEAD = """/// Pre-existing doc.
/// A new line on an old doc.
pub fn old() {}

/// Opens the gate.
#[must_use]
pub fn open() -> bool { true }
"""

RUST_STRIPPED = """/// Pre-existing doc.
pub fn old() {}

#[must_use]
pub fn open() -> bool { true }
"""


SPEC_HEAD = """import { add } from "./a"

// promise: add/return-meaning
it("adds", () => {
  // promise: add/boundary (v2)
  expect(add(1, 2)).toBe(3)
  // keep: a plain comment is not a citation
  expect("// promise: in a string").toBeTruthy()
})
"""

SPEC_STRIPPED = """import { add } from "./a"

it("adds", () => {
  expect(add(1, 2)).toBe(3)
  // keep: a plain comment is not a citation
  expect("// promise: in a string").toBeTruthy()
})
"""


SHAPES_HEAD = """/**
 * Parses a string.
 * Second line.
 */
export function parse(a: string): string
/**
 * Parses a number.
 * Second line.
 */
export function parse(a: number): number
export function parse(a: unknown): unknown {
  return a
}

/**
 * A pair.
 * Two fields.
 */
export type Pair<T> = {
  a: T
  b: T
}

/**
 * The config.
 * Second line.
 */
export const config: Readonly<Config> = {
  a: 1,
}

/**
 * The handler.
 */
export const handler: (req: Request) => Response =
  (req) => new Response()
"""

SHAPES_STRIPPED = """export function parse(a: string): string
export function parse(a: number): number
export function parse(a: unknown): unknown {
  return a
}

export type Pair<T> = {
  a: T
  b: T
}

export const config: Readonly<Config> = {
  a: 1,
}

export const handler: (req: Request) => Response =
  (req) => new Response()
"""


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            bad.append(name)
            print(f"FAIL  {name}" + (f"\n{detail}" if detail else ""))

    names = {"add", "Box", "keep", "VERSION"}
    edits = plan_text("a.ts", TS_HEAD, TS_BASE, names)
    out = apply_edits(TS_HEAD, edits)
    check("ts: JSDoc and // docs on surface symbols are stripped, tags rewritten, directives kept",
          out == TS_STRIPPED, out)
    check("ts: a symbol off the surface keeps its comment", "A helper outside the contract" in out)
    check("ts: idempotent", plan_text("a.ts", out, TS_BASE, names) == [])
    check("ts: a pre-existing comment is never touched",
          plan_text("a.ts", TS_HEAD, TS_HEAD, names) == [])
    check("ts: a file with no symbol list strips every symbol",
          "A helper outside" not in apply_edits(TS_HEAD, plan_text("a.ts", TS_HEAD, TS_BASE, None)))
    py = apply_edits(PY_HEAD, plan_text("m.py", PY_HEAD, None, None))
    check("python: docstrings stripped, a body left empty gets `pass`, the tag kept", py == PY_STRIPPED, py)
    rs = apply_edits(RUST_HEAD, plan_text("l.rs", RUST_HEAD, RUST_BASE, {"old", "open"}))
    check("rust: an added /// line is removed, the base line and the attribute stay", rs == RUST_STRIPPED, rs)
    cs_head = "public class Box\n{\n    /// <summary>Adds.</summary>\n    public void Add(int x) { }\n}\n"
    cs = apply_edits(cs_head, plan_text("B.cs", cs_head, "", {"Box"}))
    check("csharp: a member of a surface class loses its added /// doc", "<summary>" not in cs and "Add(int x)" in cs, cs)
    mixed_base = "export class A {\n  run(): void {}\n}\n"
    mixed_head = "/**\n * A runner.\nexport class A {\n  run(): void {}\n}\n"
    check("an unclosed or odd block never crashes", isinstance(plan_text("x.ts", mixed_head, mixed_base, None), list))
    jsdoc_base = "/**\n * Old text.\n */\nexport function z(): void {}\n"
    jsdoc_head = "/**\n * Old text.\n * New contract text.\n */\nexport function z(): void {}\n"
    z = apply_edits(jsdoc_head, plan_text("z.ts", jsdoc_head, jsdoc_base, {"z"}))
    check("a line added inside a base JSDoc is removed, the base JSDoc stays", z == jsdoc_base, z)
    tag_head = "/**\n * Old text.\n * @invariant z never throws\n */\nexport function z(): void {}\n"
    zt = apply_edits(tag_head, plan_text("z.ts", tag_head, jsdoc_base, {"z"}))
    check("a tag added inside a base JSDoc moves above it in the single-line form",
          zt == "// @invariant z never throws\n" + jsdoc_base, zt)
    mixed2_base = " * Old text.\nexport function y(): void {}\n"
    mixed2_head = "/**\n * Old text.\n */\nexport function y(): void {}\n"
    me = plan_text("y.ts", mixed2_head, mixed2_base, {"y"})
    check("added delimiters around a base line are MIXED, left alone", len(me) == 1 and me[0].mixed)

    # #803: the multi-line shapes a stub carries: overloads, an exported type alias, a `const` with a type annotation
    shapes = SHAPES_HEAD
    shape_names = {"parse", "Pair", "config", "handler"}
    check("shapes: every doc block is on disk before the strip", len(leftover_text("s.ts", shapes, "", shape_names)) == 5)
    shaped = apply_edits(shapes, plan_text("s.ts", shapes, "", shape_names))
    check("shapes: the strip removes overload, type alias and typed const docs", shaped == SHAPES_STRIPPED, shaped)
    check("shapes: no contract member keeps a doc block after the strip", leftover_text("s.ts", shaped, "", shape_names) == [])
    check("shapes: a block the strip cannot remove is reported (MIXED stays on disk)",
          len(leftover_text("y.ts", mixed2_head, mixed2_base, {"y"})) == 1)
    check("shapes: a base comment and a lint directive are no leftover",
          leftover_text("z.ts", jsdoc_base, jsdoc_base, {"z"}) == []
          and leftover_text("d.ts", "// oxlint-disable-next-line x -- why\nexport const k = 1\n", "", {"k"}) == [])
    blank_base = 'def f():\n    """One.\n\n    Two."""\n    return 1\n'
    blank_head = blank_base.replace("return 1", "return 2")
    check("shapes: a base docstring with a blank line is no leftover",
          leftover_text("b.py", blank_head, blank_base, None) == [])
    check("shapes: a new docstring with a blank line is a leftover",
          len(leftover_text("b.py", blank_base, "def f():\n    return 1\n", None)) == 1)
    check("shapes: the single-line `// @invariant` form is no leftover",
          leftover_text("t.ts", "// @invariant z never throws\nexport function z(): void {}\n", "", {"z"}) == [])

    spec = apply_edits(SPEC_HEAD, citation_edits("a.spec.ts", SPEC_HEAD, None))
    check("ts spec: whole-line promise citations are removed, test code and other comments stay (#747)",
          spec == SPEC_STRIPPED, spec)
    check("ts spec: a citation already on the base is never touched",
          citation_edits("a.spec.ts", SPEC_HEAD, SPEC_HEAD) == [])
    py_spec = "def test_x():\n    # promise: flush/count\n    assert f() == 1\n"
    check("python test: a `# promise:` line is removed",
          apply_edits(py_spec, citation_edits("t.py", py_spec, "")) == "def test_x():\n    assert f() == 1\n")

    cite = {
        "t.ts": ("it(\"a\", () => {\n  expect(x).toBe(1); // promise: W-1/edge\n  const u = \"http://x.io/a\"; // keep\n"
                 "  /* promise: W-1/block */\n  f(); /* promise: W-1/mid */ g();\n  const s = `// promise: no`;\n})\n",
                 "it(\"a\", () => {\n  expect(x).toBe(1);\n  const u = \"http://x.io/a\"; // keep\n"
                 "  f(); g();\n  const s = `// promise: no`;\n})\n"),
        "t.go": ("func TestA(t *testing.T) {\n\tgot := f() // promise: W-1/edge\n\turl := \"http://x\" // keep\n"
                 "\t// promise: W-1/line\n\traw := `// promise: no`\n}\n",
                 "func TestA(t *testing.T) {\n\tgot := f()\n\turl := \"http://x\" // keep\n\traw := `// promise: no`\n}\n"),
        "T.java": ("class T {\n  void a() {\n    assertEquals(1, f()); // promise: W-1/edge\n    /* promise: W-1/b */\n"
                   "    String s = \"// promise: no\";\n    String t = \"\"\"\n    // promise: no\n    \"\"\";\n  }\n}\n",
                   "class T {\n  void a() {\n    assertEquals(1, f());\n"
                   "    String s = \"// promise: no\";\n    String t = \"\"\"\n    // promise: no\n    \"\"\";\n  }\n}\n"),
        "T.kt": ("fun a() {\n  check(f() == 1) // promise: W-1/edge\n  /* promise: W-1/b /* nested */ */\n"
                 "  val s = \"\"\"// promise: no\"\"\"\n}\n",
                 "fun a() {\n  check(f() == 1)\n  val s = \"\"\"// promise: no\"\"\"\n}\n"),
        "T.cs": ("class T {\n  void A() {\n    Assert.Equal(1, F()); // promise: W-1/edge\n    var p = @\"C:\\x // promise: no\";\n"
                 "    /* promise: W-1/b */\n  }\n}\n",
                 "class T {\n  void A() {\n    Assert.Equal(1, F());\n    var p = @\"C:\\x // promise: no\";\n  }\n}\n"),
        "t.rs": ("fn a() {\n    assert_eq!(f(), 1); // promise: W-1/edge\n    let c = '/'; let u = \"//x\"; // keep\n"
                 "    let r = r#\"// promise: no\"#;\n    /* promise: W-1/b */\n}\n",
                 "fn a() {\n    assert_eq!(f(), 1);\n    let c = '/'; let u = \"//x\"; // keep\n"
                 "    let r = r#\"// promise: no\"#;\n}\n"),
        "t.py": ("def test_a():\n    assert f() == 1  # promise: W-1/edge\n    s = \"# promise: no\"\n    # promise: W-1/line\n"
                 "    d = \"\"\"\n# promise: no\n\"\"\"\n",
                 "def test_a():\n    assert f() == 1\n    s = \"# promise: no\"\n    d = \"\"\"\n# promise: no\n\"\"\"\n"),
        "t.rb": ("it 'a' do\n  expect(f).to eq(1) # promise: W-1/edge\n  s = '# promise: no'\n  # promise: W-1/line\nend\n",
                 "it 'a' do\n  expect(f).to eq(1)\n  s = '# promise: no'\nend\n"),
    }
    for fname, (head, want) in cite.items():
        got = apply_edits(head, citation_edits(fname, head, None))
        check("citations (#747): %s: whole-line, trailing and block forms go, strings stay" % fname, got == want, got)
        check("citations (#747): %s: idempotent, and a base citation stays" % fname,
              citation_edits(fname, got, None) == [] and citation_edits(fname, head, head) == [])

    with tempfile.TemporaryDirectory() as td:
        repo = os.path.join(td, "repo")
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}

        def g(*a: str) -> str:
            return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, env=env, check=True).stdout

        os.makedirs(os.path.join(repo, "src"))
        os.makedirs(os.path.join(repo, ".discovery", "dossiers"))
        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True, env=env)
        with open(os.path.join(repo, "src", "a.ts"), "w") as fh:
            fh.write(TS_BASE)
        g("add", "-A")
        g("commit", "-q", "--no-gpg-sign", "-m", "base")
        g("checkout", "-q", "-b", "feat/W-9-x")
        with open(os.path.join(repo, "src", "a.ts"), "w") as fh:
            fh.write(TS_HEAD)
        dossier = os.path.join(repo, ".discovery", "dossiers", "W-9-x.md")
        with open(dossier, "w") as fh:
            fh.write("---\nid: W-9\n---\n## Contract\n\n### `src/a.ts`\n\n```ts\n"
                     "export function add(a: number, b: number): number;\nexport class Box {\n  size(): number;\n}\n```\n\n"
                     "## Work packages\n")
        with open(os.path.join(repo, "src", "a.spec.ts"), "w") as fh:
            fh.write(SPEC_HEAD)
        g("add", "src")
        g("commit", "-q", "--no-gpg-sign", "-m", "build")
        surface = contract_surface(repo, dossier)
        check("fallback surface: the block's path and declared names",
              surface["files"] == ["src/a.ts"] and {"file": "src/a.ts", "name": "add"} in surface["symbols"]
              and ({"file": "src/a.ts", "name": "size"} in surface["symbols"]          # the fallback's bare name
                   or {"file": "src/a.ts", "name": "Box.size"} in surface["symbols"]),  # contract_surface.py's qname
              json.dumps(surface))
        r = subprocess.run([sys.executable, __file__, "--root", repo, "--dossier", dossier, "--base", "main",
                            "--check"], capture_output=True, text=True)
        check("CLI --check on the committed head with docs exits 1", r.returncode == 1, r.stdout + r.stderr)
        r = subprocess.run([sys.executable, __file__, "--root", repo, "--dossier", dossier, "--base", "main"],
                           capture_output=True, text=True)
        check("CLI strip prints what it removed", r.returncode == 0 and "STRIP src/a.ts:1 add" in r.stdout, r.stdout + r.stderr)
        text = open(os.path.join(repo, "src", "a.ts")).read()
        check("CLI strip leaves the other symbol's doc (off the dossier surface)", "A helper outside" in text)
        spec = open(os.path.join(repo, "src", "a.spec.ts")).read()
        check("CLI strip removes the promise citations of the added spec file and keeps its test code (#747)",
              spec == SPEC_STRIPPED, spec)
        r = subprocess.run([sys.executable, __file__, "--root", repo, "--dossier", dossier, "--base", "main",
                            "--worktree-check"], capture_output=True, text=True)
        check("--worktree-check after the strip is clean", r.returncode == 0, r.stdout + r.stderr)
        r = subprocess.run([sys.executable, __file__, "--root", repo, "--dossier", dossier, "--base", "main",
                            "--check"], capture_output=True, text=True)
        check("--check reads the commit, not the working tree: still 1 before the commit", r.returncode == 1)
        g("commit", "-q", "--no-gpg-sign", "-am", "strip")
        r = subprocess.run([sys.executable, __file__, "--root", repo, "--dossier", dossier, "--base", "main",
                            "--check"], capture_output=True, text=True)
        check("--check after the strip commit exits 0", r.returncode == 0, r.stdout + r.stderr)
        r = subprocess.run([sys.executable, __file__, "--root", repo, "--dossier", dossier, "--base", "main"],
                           capture_output=True, text=True)
        check("a second strip removes nothing", r.returncode == 0 and "nothing to strip" in r.stdout, r.stdout)
        # The guard: off without a profile, on with strip_before_push.
        saved = os.environ.get("ASD_PROFILE")
        try:
            os.environ.pop("ASD_PROFILE", None)
            os.environ["ASD_PROFILES_DIR"] = os.path.join(td, "profiles")
            g("reset", "-q", "--hard", "HEAD~1")
            check("no profile: the push guard says nothing", push_refusal(repo) is None)
            prof = os.path.join(td, "p.json")
            with open(prof, "w") as fh:
                json.dump({"contract_docs": "strip_before_push", "branches": {"base": "main", "release": None}}, fh)
            os.environ["ASD_PROFILE"] = prof
            g("update-ref", "refs/remotes/origin/main", "main")
            why = push_refusal(repo) or ""
            check("strip_before_push: a head with docs is refused, naming the fix",
                  "contract-docs guard" in why and "--dossier W-9" in why, why)
            check("docs_present sees the working tree", docs_present(repo) is True)
            # A build on a batch branch answers for its own comments, not for those the batch branch already has.
            with open(prof, "w") as fh:
                json.dump({"contract_docs": "strip_before_push", "branches": {"base": "main", "release": None},
                           "delivery": {"stub": {"branch": "feature/<name>", "target": "main"}}}, fh)
            work = subprocess.run(["git", "-C", repo, "symbolic-ref", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
            g("update-ref", "refs/remotes/origin/" + work, "HEAD")
            check("the branch's own copy on origin is no base", default_base(repo) == "origin/main", default_base(repo))
            check("... so its docs are still refused", push_refusal(repo) is not None)
            g("update-ref", "refs/remotes/origin/feature/batch", "HEAD")
            check("the batch branch it forked from is the base", default_base(repo) == "origin/feature/batch", default_base(repo))
            check("comments the batch branch already has pass the guard", push_refusal(repo) is None)
            g("update-ref", "refs/remotes/origin/feature/batch", "main")
            check("a tie goes to the profile's base", default_base(repo) == "origin/main", default_base(repo))
            check("a batch branch without the docs still refuses them", push_refusal(repo) is not None)
            g("reset", "-q", "--hard", "main")
            check("a head with no added docs passes the guard", push_refusal(repo) is None)
            check("docs_present: False on a clean tree", docs_present(repo) is False)
        finally:
            os.environ.pop("ASD_PROFILES_DIR", None)
            if saved is None:
                os.environ.pop("ASD_PROFILE", None)
            else:
                os.environ["ASD_PROFILE"] = saved
    _selftest_shapes(check)
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


ROUTE = "apps/web/app/(app)/[orgSlug]/x.tsx"
ROUTE_BASE = "// base comment\nexport function Page(): number {\n  return 1\n}\n\n// kept base note\nexport function Old(): number {\n  return 2\n}\n"
ROUTE_HEAD = ("// base comment\n/** The page. */\nexport function Page({ a }: { /** doc */ a: string; /** doc */ b?: number }): number {\n"
              "  return 1\n}\n\n// kept base note\nexport function Old(): number {\n  return 2\n}\n")
ROUTE_DOSSIER = ("---\nid: W-10\n---\n## Contract\n\n### New: `" + ROUTE + "`\n\n```ts\nexport function Page(): number;\n```\n\n"
                 "### Changed: `src/prose.ts`\n\nExtra returns 3.\n\n### New: `fixtures/data.json`\n\nA JSON fixture, no code block.\n\n"
                 "## Work packages\n")
INLINE_WANT = "// base comment\nexport function Page({ a }: { a: string; b?: number }): number {\n  return 1\n}\n"


def _selftest_shapes(check) -> None:
    """#880 inline type literals, #837 a subsection with no code block, #842 prose-specified members,
    #884 bracket and parenthesis paths and `resolved 0 of N`."""
    names = {"f", "Comp"}
    one = "export function f({ a }: { /** doc */ a: string; /** doc */ b?: number }) {}\n"
    got = apply_edits(one, plan_text("a.tsx", one, "", names))
    check("inline type literal (#880): the one-line members lose their doc", got == "export function f({ a }: { a: string; b?: number }) {}\n", got)
    check("inline type literal (#880): the leftover check sees them before the strip",
          len(leftover_text("a.tsx", one, "", names)) == 1 and leftover_text("a.tsx", got, "", names) == [])
    multi = "export function Comp({ a }: {\n  /** doc a */\n  a: string;\n  // line b\n  b?: number;\n}) {}\n"
    check("inline type literal (#880): multi-line members lose their doc",
          apply_edits(multi, plan_text("a.tsx", multi, "", names)) == "export function Comp({ a }: {\n  a: string;\n  b?: number;\n}) {}\n")
    check("inline type literal (#880): a base comment is never touched", plan_text("a.tsx", one, one, names) == [])
    check("inline type literal (#880): a function off the surface keeps its doc", plan_text("a.tsx", one, "", {"zzz"}) == [])
    check("contract_named (#884): brackets and parentheses are path characters",
          contract_named(["## Contract", "### New: `" + ROUTE + "`", "### Changed: " + ROUTE + " (note)", "## Next"]) == [ROUTE])

    with tempfile.TemporaryDirectory() as td:
        repo = os.path.join(td, "r")
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}

        def g(*a: str) -> None:
            subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, env=env, check=True)

        def put(rel: str, body: str) -> None:
            full = os.path.join(repo, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(body)

        def cli(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, __file__, "--root", repo, "--dossier", os.path.join(repo, "d.md"), "--base", "main", *args],
                                  capture_output=True, text=True)

        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True, env=env)
        put(ROUTE, ROUTE_BASE)
        put("src/prose.ts", "// base comment\nexport function Old(): number {\n  return 2\n}\n")
        g("add", "-A")
        g("commit", "-q", "--no-gpg-sign", "-m", "base")
        g("checkout", "-q", "-b", "feat/W-10-x")
        put(ROUTE, ROUTE_HEAD)
        put("src/prose.ts", "// base comment\n/**\n * Prose-specified member.\n */\nexport function Extra(): number {\n  return 3\n}\n"
            "\nexport function Old(): number {\n  return 2\n}\n")
        put("d.md", ROUTE_DOSSIER)
        g("add", "-A")
        g("commit", "-q", "--no-gpg-sign", "-m", "build")
        r = cli("--worktree-check")
        check("--worktree-check finds the docs under app/(group)/[param] (#884)",
              r.returncode == 1 and "x.tsx" in r.stdout and "resolved 0" not in r.stdout, r.stdout + r.stderr)
        r = cli()
        out = open(os.path.join(repo, ROUTE)).read()
        check("--dossier strips a contract file under app/(group)/[param] and its inline type literal (#884, #880)",
              r.returncode == 0 and out == ROUTE_BASE.replace("export function Page(): number", "export function Page({ a }: { a: string; b?: number }): number"), r.stdout + r.stderr + out)
        prose = open(os.path.join(repo, "src", "prose.ts")).read()
        check("a prose `### Changed:` member loses its doc, a base comment stays (#842)",
              "Prose-specified" not in prose and prose.startswith("// base comment\n"), prose)
        check("a subsection with no code block is skipped with a note, never an error (#837)",
              "skipped: New: `fixtures/data.json` (no code block)" in r.stdout and "prose: Changed: `src/prose.ts`" in r.stdout, r.stdout)
        check("the strip prints the count of contract comment blocks left behind (#842)", "left behind: 0" in r.stdout, r.stdout)
        r = cli("--worktree-check")
        check("--worktree-check is clean after the strip", r.returncode == 0 and "left behind: 0" in r.stdout, r.stdout + r.stderr)
        # A contract that names files, none of which resolves, is never clean (#884).
        put("d.md", ROUTE_DOSSIER.replace(ROUTE, "apps/web/app/(app)/[orgSlug]/missing.tsx").replace("src/prose.ts", "src/gone.ts"))
        for mode in (["--worktree-check"], [], ["--check"]):
            r = cli(*mode)
            check("resolved 0 of N contract files fails (%s) (#884)" % (mode[0] if mode else "strip"),
                  r.returncode == 1 and "resolved 0 of 2 contract files" in r.stdout, r.stdout + r.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--dossier", help="dossier ID or path: its contract surface is what is stripped")
    ap.add_argument("--all-changed", action="store_true", help="every changed source file, every symbol")
    ap.add_argument("--base", help="the ref the build forked from (default: the nearest of origin/<branches.base> and the batch branches)")
    ap.add_argument("--check", action="store_true", help="read the committed HEAD; exit 1 when it adds contract docs")
    ap.add_argument("--worktree-check", action="store_true", help="the same check on the working tree")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    root = os.path.abspath(a.root)
    try:
        base = merge_base(root, a.base or default_base(root))
        ref = "HEAD" if a.check else None
        surface = surface_for(root, a.dossier, a.all_changed, base, ref)
        for heading in surface.get("skipped", []):
            print(f"skipped: {heading} (no code block)")
        for heading in surface.get("prose", []):
            print(f"prose: {heading} (no code block; every doc comment the build added to that file is stripped)")
        total, missing = unresolved(root, surface, ref)
        if total and len(missing) == total:
            print(f"CONTRACT-DOCS: FAIL — resolved 0 of {total} contract files ({', '.join(missing)}); "
                  f"check the paths in the dossier's `## Contract` and the tree")
            return 1
        if a.check or a.worktree_check:
            found = outstanding(root, surface, base, ref)
            for line in report(found, "DOC"):
                print(line)
            where = "HEAD" if a.check else "the working tree"
            if found:
                print(f"CONTRACT-DOCS: FAIL — {where} adds {len(found)} contract doc comment(s) over "
                      f"{len({e.file for e in found})} file(s); run strip_contract_docs.py and commit")
                return 1
            print(f"CONTRACT-DOCS: clean — {where} adds no contract doc comment ({len(surface['files'])} surface file(s)); "
                  f"left behind: 0")
            return 0
        edits = strip(root, surface, base)
        for line in report(edits, "STRIP"):
            print(line)
        done = [e for e in edits if e.removed]
        mixed = [e for e in edits if e.mixed]
        left = leftovers(root, surface, base, None)  # the same check run_gates.py auto mode reads
        for line in report(left, "LEFT"):
            print(line)
        if not edits:
            print(f"CONTRACT-DOCS: nothing to strip ({len(surface['files'])} surface file(s))")
        else:
            print(f"CONTRACT-DOCS: stripped {len(done)} comment(s) in {len({e.file for e in done})} file(s)"
                  + (f"; {len(mixed)} MIXED left for a hand edit" if mixed else ""))
        print(f"CONTRACT-DOCS: left behind: {len(left)} contract comment block(s) (0 expected)")
        if left:
            print(f"CONTRACT-DOCS: FAIL — {len(left)} contract member(s) still carry a doc block on disk "
                  f"({len({e.file for e in left})} file(s)); remove them by hand")
        return 1 if mixed or left else 0
    except Unusable as err:
        print(f"strip_contract_docs: UNUSABLE — {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
