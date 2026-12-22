#!/usr/bin/env python3
"""Stage a contract surface for a blind test author from the source file (#519).

A surface under `.agent-staging/contract-support/` is the bytes of the source file at the
contract commit, never the output of a navigation tool (code_item / code_outline cut long
items; an author then returns GAP: for a shape past the cut). This script writes it from
`git show <ref>:<path>` with an optional line range, and re-checks it against the source.

  stage_surface.py stage --root X --ref SHA --name grant PATH[:START-END] ...
      writes X/.agent-staging/contract-support/surface-<name>.md and prints its path
  stage_surface.py stage --root X --ref SHA --name grant PATH#Type[,Type2] ...
      stages only the declarations of those types and the types they reach in the same file
      (a type-alias chain included), as line ranges with their doc comments, not the whole file (#825)
      a `const` member (`export const X = z.strictObject({...})`, an `as const` table) is staged with its
      whole initializer, up to 200 lines (#871)
      in a TS/JS file, a declaration the module does not export (`type X = z.infer<typeof privateShape>`)
      is staged too, with what it names in the same file, and its header says `module-private` (#929)
  stage_surface.py check --root X FILE...
      exit 1 when a staged surface differs from its source slice, or ends mid-item
      (unbalanced braces/brackets in the slice)
  stage_surface.py --selftest

Each staged part is `<!-- stage_surface: PATH @ REF lines A-B of N -->` then the lines verbatim; a
module-private part adds `(module-private: ...)` before the `-->`.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile

DECL_KEYWORDS = r"(?:class|record|struct|enum|interface|trait|type|union)"
PASCAL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+\b")
MAX_DECL = 20000
MAX_CONST_LINES = 200  # a `const` member's initializer is staged whole, up to this many lines (#871)
CONST_DECL = re.compile(r"^(?:export\s+)?(?:declare\s+)?const\s+(?!enum\b)([A-Za-z_$][A-Za-z0-9_$]*)", re.M)
HEADER = re.compile(r"^<!-- stage_surface: (?P<path>.+) @ (?P<ref>\S+) lines (?P<a>\d+)-(?P<b>\d+) of (?P<n>\d+)"
                    r"(?: \([^)]*\))? -->$")
PRIVATE_MARK = "module-private: read-only reference, cannot be imported"


def show(root: str, ref: str, path: str) -> list[str]:
    done = subprocess.run(["git", "-C", root, "show", "%s:%s" % (ref, path)], capture_output=True)
    if done.returncode != 0:
        raise SystemExit("stage_surface: git show %s:%s failed: %s" % (ref, path, done.stderr.decode().strip()))
    return done.stdout.decode("utf-8", errors="replace").splitlines(keepends=True)


def decl_end(text: str, start: int) -> int:
    """End offset of the declaration that starts at `start`: the `;` at depth 0, or the `}` that closes
    its body. A `type` alias runs on past a `}` while the next line continues it with `|` or `&`. A
    top-level `const` (zod schema, `as const` table) runs through its whole initializer to the `;` or to
    the line break that no `.`, `|`, `&`, `?` or `:` continues, and stops after MAX_CONST_LINES (#871)."""
    is_alias = re.match(r"\s*type\b", text[start:start + 12]) is not None
    is_const = CONST_DECL.match(text, start) is not None
    depth = 0
    limit = min(len(text), start + MAX_DECL)
    if is_const:
        cut = start
        for _ in range(MAX_CONST_LINES):
            cut = text.find("\n", cut + 1)
            if cut < 0:
                cut = len(text)
                break
        limit = min(len(text), cut)
    for i in range(start, limit):
        c = text[i]
        if is_const:
            if c in "({[":
                depth += 1
            elif c in ")}]":
                depth -= 1
            elif c == ";" and depth <= 0:
                return i + 1
            elif c == "\n" and depth <= 0 and "=" in text[start:i] and text[start:i].rstrip()[-1:] not in "=,(+-*/|&?:.<" \
                    and not re.match(r"\s*(?:[.|&?:]|as\s)", text[i + 1:i + 40]):
                return i
            continue
        if c in "({[":
            depth += 1
        elif c in ")}]":
            depth -= 1
            if c == "}" and depth <= 0 and not is_alias:
                return i + 1
            if c == "}" and depth <= 0 and not re.match(r"\s*[|&]", text[i + 1:i + 40]):
                return i + 1
        elif c == ";" and depth <= 0:
            return i + 1
        elif c == "\n" and is_alias and depth <= 0 and i > start and text[start:i].rstrip().endswith(("}", ")", "]", ">")) \
                and not re.match(r"\s*[|&]", text[i + 1:i + 40]):
            return i
    return limit


def declarations(text: str) -> dict[str, list[tuple[int, int]]]:
    """Every declared type name of `text` with the (start, end) offsets of each declaration."""
    found: dict[str, list[tuple[int, int]]] = {}
    for m in re.finditer(r"\b%s\s+([A-Za-z_][A-Za-z0-9_]*)" % DECL_KEYWORDS, text):
        found.setdefault(m.group(1), []).append((m.start(), decl_end(text, m.start())))
    for m in CONST_DECL.finditer(text):
        found.setdefault(m.group(1), []).append((m.start(), decl_end(text, m.start())))
    return found


def code_names(text: str) -> set[str]:
    """PascalCase names in the non-comment, non-string code of `text`."""
    names: set[str] = set()
    for raw in text.splitlines():
        code = re.sub(r'"[^"]*"|//.*$', "", raw)
        if not code.lstrip().startswith(("//", "#", "*", "/*", "--")):
            names.update(PASCAL.findall(code))
    return names


def reach(seeds: list[str], pool: list[str]) -> tuple[set[str], set[str]]:
    """The names a surface reaches, per symbol (#825). Start from the PascalCase names of `seeds`; for each
    name a text of `pool` declares, add the names of that declaration only (not of the whole file). Returns
    (reached, declared): every name reached, and the subset a pool text declares. Names a file merely
    imports, or declares and no reached declaration uses, are never followed."""
    index: dict[str, list[str]] = {}
    for text in pool:
        for name, spans in declarations(text).items():
            index.setdefault(name, []).extend(text[a:b] for a, b in spans)
    reached: set[str] = set()
    todo = list(code_names("\n".join(seeds)))
    while todo:
        name = todo.pop()
        if name in reached:
            continue
        reached.add(name)
        for body in index.get(name, []):
            todo.extend(n for n in code_names(body) if n not in reached)
    return reached, {n for n in reached if n in index}


def symbol_ranges(src: list[str], symbols: list[str], path: str = "") -> list[tuple[int, int, bool]]:
    """1-based line ranges of the declarations of `symbols` and the same-file declarations they reach,
    each widened upward over its doc comment and attribute lines, merged and sorted. The third item is
    True for a declaration a TS/JS module does not export (#929)."""
    text = "".join(src)
    starts = [0]
    for line in src:
        starts.append(starts[-1] + len(line))
    decls = declarations(text)
    top: dict[str, dict] = {}
    hidden: list[str] = []
    if language_of(path) == "ts":
        top = top_declarations(text)
        # #929: `reach` follows PascalCase names only; a private `const fooShape` is found here
        hidden = [n for _rel, n, _private, kind, _text in
                  private_closure([(path, s) for s in symbols], lambda rel: text if rel == path else "",
                                  keep_roots=True)
                  if kind not in ("function", "arrow")]
    want: set[str] = set()
    todo = list(symbols) + hidden
    spans: list[tuple[int, int, bool]] = []
    while todo:
        name = todo.pop()
        if name in want or name not in decls:
            continue
        want.add(name)
        private = name in top and not top[name]["exported"]
        for a, b in decls[name]:
            todo.extend(code_names(text[a:b]))
            first = max(i for i in range(len(src)) if starts[i] <= a)
            last = max(i for i in range(len(src)) if starts[i] < max(b, a + 1))
            while first > 0 and src[first - 1].lstrip().startswith(("///", "//", "/**", "*", "#", "@", "[")):
                first -= 1
            spans.append((first + 1, last + 1, private))
    spans.sort()
    merged: list[tuple[int, int, bool]] = []
    for a, b, private in spans:
        if merged and a <= merged[-1][1] + 1 and private == merged[-1][2]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b), private)
        else:
            merged.append((a, b, private))
    return merged


# --- declarations a module does not export, and what they name (#929) ----------------------------------
TOP_DECL = re.compile(r"^(?P<export>export\s+(?:default\s+)?)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
                      r"(?P<kw>const\s+enum|const|let|var|function\b\s*\*?|class|interface|type|enum)\s+"
                      r"(?P<name>[A-Za-z_$][A-Za-z0-9_$]*)", re.M)
TOP_STOP = re.compile(r"^(?:export|import)\b", re.M)
EXPORT_LIST = re.compile(r"^export\s+(?:type\s+)?\{([^}]*)\}(?!\s*from)", re.M)
EXPORT_DEFAULT = re.compile(r"^export\s+default\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*;?[ \t]*$", re.M)
ARROW_INIT = re.compile(r"=\s*(?:async\s+)?(?:function\b|(?:<[^=]*>\s*)?\([^()]*(?:\([^()]*\)[^()]*)*\)\s*"
                        r"(?::[^=;]*)?=>|[A-Za-z_$][A-Za-z0-9_$]*\s*=>)")
NOT_CODE = re.compile(r'''"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`|//[^\n]*|/\*.*?\*/''', re.S)
# a name that is neither a property (`a.name`, but `...name` counts) nor an object key (`name:`)
VALUE_NAME = re.compile(r"(?<![A-Za-z0-9_$])(?:(?<=\.\.\.)|(?<!\.))([A-Za-z_$][A-Za-z0-9_$]*)(?![A-Za-z0-9_$])(?!\s*\??:)")
PRIVATE_MAX_NODES = 200


def top_declarations(text: str) -> dict[str, dict]:
    """{name: {kind, exported, text}} for every top-level declaration of a TS/JS module. The text is the
    source with its leading comment lines; a function (`function`, `arrow`) gives its signature only, never
    its body."""
    listed: set[str] = set(EXPORT_DEFAULT.findall(text))
    for block in EXPORT_LIST.findall(text):
        listed.update(re.sub(r"^type\s+", "", part.strip()).split(" as ")[0].strip() for part in block.split(","))
    found = list(TOP_DECL.finditer(text))
    stops = sorted({m.start() for m in found} | {m.start() for m in TOP_STOP.finditer(text)})
    out: dict[str, dict] = {}
    for m in found:
        name, kw = m.group("name"), m.group("kw")
        stop = next((s for s in stops if s > m.start()), len(text))
        kind = "function" if kw.startswith("function") else kw
        if kw == "const" and ARROW_INIT.search(text[m.start():stop].split(";")[0]):
            kind = "arrow"
        if kind in ("function", "arrow"):
            body = signature_of(text, name, "ts")
        else:
            end = decl_end(text, m.start() if kw == "const" else m.start("kw"))
            lines = text[m.start():min(end, stop)].rstrip().split("\n")
            while lines and lines[-1].lstrip().startswith(("//", "/*", "*")):
                lines.pop()
            body = "\n".join(lines).rstrip()
        head = text[:m.start()].split("\n")[:-1]
        docs: list[str] = []
        while head and head[-1].lstrip().startswith(("//", "/*", "*")):
            docs.insert(0, head.pop())
        item = out.setdefault(name, {"kind": kind, "exported": False, "text": ""})
        item["exported"] = item["exported"] or bool(m.group("export")) or name in listed
        item["text"] = "\n".join(filter(None, [item["text"], "\n".join(docs + [body])]))
    return out


def local_imports(text: str) -> dict[str, tuple[str, str]]:
    """{local name: (module specifier, exported name)} for the named imports of a TS/JS file."""
    out: dict[str, tuple[str, str]] = {}
    for m in TS_IMPORT.finditer(text):
        brace = re.search(r"\{([^}]*)\}", m.group(1))
        for part in (brace.group(1).split(",") if brace else []):
            words = re.sub(r"^\s*type\s+", "", part).split()
            if words:
                out[words[-1]] = (m.group(2), words[0])
    return out


def private_closure(roots: list[tuple[str, str]], read, class_view=None,
                    keep_roots: bool = False) -> list[tuple[str, str, bool, str, str]]:
    """[(file, name, private, kind, text)]: what a reader of the `roots` types (each (file, name)) needs
    because a declaration on the way is module-private (#929). The walk follows every name a declaration
    uses that its module declares or imports by a relative path. It returns each private declaration, what
    a private one names in turn, and the exported declarations that lead to one. A closure that is all
    exported returns nothing. `class_view(file, name)` gives a class without its method bodies."""
    modules: dict[str, tuple[dict, dict]] = {}

    def module(rel: str) -> tuple[dict, dict]:
        if rel not in modules:
            body = read(rel) if language_of(rel) == "ts" else ""
            modules[rel] = (top_declarations(body), local_imports(body))
        return modules[rel]

    nodes: dict[tuple[str, str], dict] = {}
    edges: dict[tuple[str, str], list[tuple[str, str]]] = {}
    todo = [r for r in roots if r[1] in module(r[0])[0]]
    while todo and len(nodes) < PRIVATE_MAX_NODES:
        key = todo.pop(0)
        if key in nodes:
            continue
        rel, name = key
        decls, imports = module(rel)
        item = dict(decls[name])
        if item["kind"] == "class" and class_view:
            item["text"] = class_view(rel, name) or item["text"]
        nodes[key] = item
        edges[key] = []
        for used in VALUE_NAME.findall(NOT_CODE.sub(" ", item["text"])):
            if used == name:
                continue
            if used in decls:
                edges[key].append((rel, used))
            elif used in imports:
                spec, exported = imports[used]
                hit = resolve_module(spec, "ts", rel, read)
                if hit and exported in module(hit[0])[0]:
                    edges[key].append((hit[0], exported))
        todo.extend(edges[key])

    back: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for key, targets in edges.items():
        for target in targets:
            back.setdefault(target, []).append(key)

    def spread(start: list, graph: dict) -> set:
        seen, queue = set(start), list(start)
        while queue:
            for nxt in graph.get(queue.pop(), []):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        return seen

    private = [k for k, item in nodes.items() if not item["exported"]]
    keep = spread(private, edges) | spread(private, back)
    return [(k[0], k[1], not item["exported"], item["kind"], item["text"])
            for k, item in nodes.items() if k in keep and (keep_roots or k not in roots)]


# --- the imports of a contract file and the signatures they bring in (#857) ----------------------------
IDENT = r"[A-Za-z_$][A-Za-z0-9_$]*"
TS_IMPORT = re.compile(r"""^[ \t]*import\s+(?:type\s+)?([^;'"]*?)\s*from\s*["']([^"']+)["']""", re.M)
PY_FROM = re.compile(r"^[ \t]*from\s+(\.*[\w.]*)\s+import\s+(\([^)]*\)|[^\n]+)", re.M)
TS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs")
MAX_SIGNATURE_LINES = 30


def language_of(path: str) -> str | None:
    """`ts` for TypeScript / JavaScript, `py` for Python, None for a language the import reader skips."""
    if path.endswith(TS_EXTS):
        return "ts"
    return "py" if path.endswith(".py") else None


def imported_names(text: str, lang: str) -> list[tuple[str, list[str]]]:
    """[(module specifier, [imported names])] of `text`: the named imports of a TS/JS file (`{ a, b as c }`,
    default and namespace imports left out: a local name says nothing about the export) or the names of a
    Python `from x import a, b`. The name is the exported one, before any `as`."""
    out: list[tuple[str, list[str]]] = []
    if lang == "ts":
        for m in TS_IMPORT.finditer(text):
            brace = re.search(r"\{([^}]*)\}", m.group(1))
            if not brace:
                continue
            names = []
            for part in brace.group(1).split(","):
                name = re.sub(r"^\s*type\s+", "", part).split(" as ")[0].strip()
                if re.fullmatch(IDENT, name):
                    names.append(name)
            if names:
                out.append((m.group(2), names))
    else:
        for m in PY_FROM.finditer(text):
            names = [re.sub(r"#.*$", "", p).split(" as ")[0].strip() for p in m.group(2).strip("() \n").split(",")]
            names = [n for n in names if re.fullmatch(r"[A-Za-z_]\w*", n)]
            if names:
                out.append((m.group(1), names))
    return out


def resolve_module(spec: str, lang: str, from_rel: str, read) -> tuple[str, str] | None:
    """(repo-relative path, text) of the repository file an import names, or None (a package, a missing
    file). `read(rel)` returns the file's text or "". A TS specifier resolves only when relative; a Python
    one relative to the importing file, or from the root or `src/`."""
    here = os.path.dirname(from_rel)
    cands: list[str] = []
    if lang == "ts":
        if not spec.startswith("."):
            return None
        base = os.path.normpath(os.path.join(here, spec)).replace(os.sep, "/")
        stem = re.sub(r"\.(?:m?js|jsx)$", "", base)
        cands = [base] + [stem + e for e in TS_EXTS] + [stem + "/index" + e for e in TS_EXTS]
    else:
        dots = len(spec) - len(spec.lstrip("."))
        mod = spec.lstrip(".").replace(".", "/")
        if dots:
            up = here
            for _ in range(dots - 1):
                up = os.path.dirname(up)
            roots = [up]
        else:
            roots = ["", "src"]
        for r in roots:
            base = os.path.normpath(os.path.join(r, mod)).replace(os.sep, "/") if mod else r
            cands += [base + ".py", base + "/__init__.py"]
    for cand in cands:
        if cand.startswith("..") or cand in ("", "."):
            continue
        body = read(cand)
        if body:
            return cand, body
    return None


def _scan_header(text: str, start: int, end_at: str) -> int:
    """Offset where a signature that begins at `start` ends: the body-opening `{` at bracket depth 0
    (a `{` after `:`, `|`, `&`, `<` or `,` is an object type, not the body) for `end_at == "{"`, or the
    `:` at depth 0 for `end_at == ":"`. -1 when none comes within MAX_SIGNATURE_LINES lines."""
    depth = 0
    type_braces = 0
    lines = 0
    for i in range(start, len(text)):
        c = text[i]
        if c == "\n":
            lines += 1
            if lines > MAX_SIGNATURE_LINES:
                return -1
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif end_at == "{" and c == "{":
            prev = text[start:i].rstrip()[-1:]
            if depth == 0 and type_braces == 0 and prev not in (":", "|", "&", "<", ","):
                return i
            type_braces += 1
        elif end_at == "{" and c == "}" and type_braces:
            type_braces -= 1
        elif end_at == "{" and c == ";" and depth == 0 and type_braces == 0:
            return i
        elif end_at == ":" and c == ":" and depth == 0:
            return i
    return -1


def signature_of(text: str, name: str, lang: str) -> str:
    """The signature of the function or const `name` in `text`, its body left out: `function f(a): T`,
    an arrow `const f = (a): T =>`, a Python `def f(a) -> T:`; a non-function `const` is returned whole
    (up to MAX_SIGNATURE_LINES lines). "" when `name` is not such a declaration (a class or type goes
    through the type views of compose_payloads.py)."""
    n = re.escape(name)
    if lang == "ts":
        m = re.search(r"^[ \t]*(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:async\s+)?function\s*\*?\s*%s\b" % n, text, re.M)
        if m:
            end = _scan_header(text, m.start(), "{")
            return (text[m.start():end] if end > 0 else text[m.start():m.start() + 200]).strip() + " { ... }"
        m = re.search(r"^[ \t]*(?:export\s+)?(?:declare\s+)?const\s+%s\b" % n, text, re.M)
        if not m:
            return ""
        depth, lines, i = 0, 0, m.start()
        while i < len(text):
            c = text[i]
            if c == "\n":
                lines += 1
                if lines > MAX_SIGNATURE_LINES:
                    break
            if c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif c == "=" and text[i + 1:i + 2] == ">" and depth <= 0:
                return text[m.start():i + 2].strip() + " ..."
            elif c == ";" and depth <= 0:
                break
            i += 1
        end = decl_end(text, m.start())
        return "\n".join(text[m.start():end].splitlines()[:MAX_SIGNATURE_LINES]).strip()
    m = re.search(r"^[ \t]*(?:async\s+)?def\s+%s\s*\(" % n, text, re.M)
    if not m:
        return ""
    end = _scan_header(text, m.start(), ":")
    if end < 0:
        return ""
    return text[m.start():end + 1].strip("\n") + "\n    ..."


def declares_type(text: str, name: str) -> bool:
    """True when `text` declares `name` as a class, interface, type alias, enum or record."""
    return re.search(r"\b%s\s+(?:(?:struct|class)\s+)?%s\b" % (DECL_KEYWORDS, re.escape(name)), text) is not None


def parse_spec(spec: str) -> tuple[str, int | None, int | None]:
    m = re.fullmatch(r"(.+?):(\d+)-(\d+)", spec)
    return (m.group(1), int(m.group(2)), int(m.group(3))) if m else (spec, None, None)


def balanced(lines: list[str]) -> bool:
    """False when the slice opens more braces/brackets/parens than it closes (cut mid-item)."""
    text = re.sub(r'"(?:\\.|[^"\\])*"', '""', "".join(l for l in lines if not l.lstrip().startswith(("//", "#"))))
    return all(text.count(o) <= text.count(c) for o, c in ("{}", "[]", "()"))


def parts_of(text: str) -> list[tuple[dict, list[str]]]:
    parts: list[tuple[dict, list[str]]] = []
    for line in text.splitlines(keepends=True):
        m = HEADER.match(line.rstrip("\n"))
        if m:
            parts.append((m.groupdict(), []))
        elif parts:
            parts[-1][1].append(line)
    return parts


def stage(root: str, ref: str, name: str, specs: list[str]) -> str:
    out = []
    for spec in specs:
        if "#" in spec:
            path, _, names = spec.partition("#")
            src = show(root, ref, path)
            ranges = symbol_ranges(src, [n for n in names.split(",") if n], path)
            if not ranges:
                raise SystemExit("stage_surface: no declaration of %s in %s" % (names, path))
            for a, b, private in ranges:
                mark = " (%s)" % PRIVATE_MARK if private else ""
                out.append("<!-- stage_surface: %s @ %s lines %d-%d of %d%s -->\n" % (path, ref, a, b, len(src), mark))
                out.extend(src[a - 1:b])
                if not out[-1].endswith("\n"):
                    out.append("\n")
            continue
        path, a, b = parse_spec(spec)
        src = show(root, ref, path)
        a, b = a or 1, min(b or len(src), len(src))
        out.append("<!-- stage_surface: %s @ %s lines %d-%d of %d -->\n" % (path, ref, a, b, len(src)))
        out.extend(src[a - 1:b])
        if out and not out[-1].endswith("\n"):
            out.append("\n")
    target = os.path.join(root, ".agent-staging", "contract-support", "surface-%s.md" % name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write("".join(out))
    return target


def check(root: str, file: str) -> list[str]:
    bad: list[str] = []
    parts = parts_of(open(file, encoding="utf-8", errors="replace").read())
    if not parts:
        return ["%s: no stage_surface header; stage it with stage_surface.py stage, not from tool output" % file]
    for meta, body in parts:
        a, b, n = int(meta["a"]), int(meta["b"]), int(meta["n"])
        src = show(root, meta["ref"], meta["path"])
        if len(src) != n:
            bad.append("%s: %s has %d lines at %s, header says %d" % (file, meta["path"], len(src), meta["ref"], n))
        elif [l.rstrip("\n") for l in src[a - 1:b]] != [l.rstrip("\n") for l in body]:
            bad.append("%s: %s lines %d-%d differ from the source (%d staged, %d expected)"
                       % (file, meta["path"], a, b, len(body), b - a + 1))
        elif not balanced(body):
            bad.append("%s: %s lines %d-%d end mid-item (unbalanced brackets); widen the range"
                       % (file, meta["path"], a, b))
    return bad


def selftest() -> int:
    fails: list[str] = []

    def ok(name: str, cond: bool, detail: object = "") -> None:
        if not cond:
            fails.append("%s %s" % (name, detail))

    with tempfile.TemporaryDirectory() as tmp:
        def git(*a: str) -> None:
            subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                           check=True, capture_output=True)
        git("init", "-q")
        src = "public record A(int X);\npublic class B\n{\n    int F();\n}\n"
        with open(os.path.join(tmp, "a.cs"), "w") as fh:
            fh.write(src)
        git("add", "a.cs")
        git("commit", "-qm", "x")
        target = stage(tmp, "HEAD", "t", ["a.cs"])
        ok("whole file staged verbatim", open(target).read().endswith(src), open(target).read())
        ok("whole file checks clean", check(tmp, target) == [], check(tmp, target))
        cut = stage(tmp, "HEAD", "cut", ["a.cs:1-3"])
        ok("a slice ending mid-item is reported", any("mid-item" in b for b in check(tmp, cut)), check(tmp, cut))
        full = stage(tmp, "HEAD", "rng", ["a.cs:2-5"])
        ok("a whole-item range is clean", check(tmp, full) == [], check(tmp, full))
        with open(target, "a") as fh:
            fh.write("extra\n")
        txt = open(target).read().replace("int F();", "int G();")
        with open(target, "w") as fh:
            fh.write(txt)
        ok("a doctored surface is reported", any("differ" in b for b in check(tmp, target)), check(tmp, target))
        raw = os.path.join(tmp, "raw.md")
        with open(raw, "w") as fh:
            fh.write(src)
        big = ("public record Wide(Used U);\npublic record Used(LeafNode L);\npublic record LeafNode(int X);\n"
               "/// doc\npublic record Other(Far F);\n"
               )
        with open(os.path.join(tmp, "big.cs"), "w") as fh:
            fh.write(big)
        git("add", "big.cs")
        git("commit", "-qm", "y")
        sym = open(stage(tmp, "HEAD", "sym", ["big.cs#Used"])).read()
        ok("a symbol stages its declaration chain", "record Used" in sym and "record LeafNode" in sym, sym)
        ok("a symbol leaves unreached declarations out", "Other" not in sym and "Wide" not in sym, sym)
        ok("a symbol surface checks clean", check(tmp, stage(tmp, "HEAD", "sym", ["big.cs#Used"])) == [])
        zod = ("import { z } from \"zod\"\n\n"
               "export const CreateUser = z.strictObject({\n  name: z.string().max(40),\n  age: z.number().min(18),\n})\n\n"
               "export type CreateUser = z.infer<typeof CreateUser>\n\n"
               "export const ROLES = [\n  \"admin\",\n  \"user\",\n] as const\n\n"
               "export const Semi = z.object({ a: z.string() });\n"
               "export const Unrelated = z.object({ zzz: z.string() })\n")
        with open(os.path.join(tmp, "s.ts"), "w") as fh:
            fh.write(zod)
        git("add", "s.ts")
        git("commit", "-qm", "z")
        zs = open(stage(tmp, "HEAD", "zod", ["s.ts#CreateUser,ROLES,Semi"])).read()
        ok("a zod const is staged with its body (#871)", "z.string().max(40)" in zs and "z.number().min(18)" in zs and "strictObject" in zs, zs)
        ok("a zod const keeps its derived type", "z.infer<typeof CreateUser>" in zs, zs)
        ok("an `as const` array is staged whole", '"user",' in zs and "] as const" in zs, zs)
        ok("a semicolon-terminated const is staged", "z.object({ a: z.string() });" in zs, zs)
        ok("an unnamed const stays out", "zzz" not in zs, zs)
        ok("a const surface checks clean", check(tmp, stage(tmp, "HEAD", "zod", ["s.ts#CreateUser,ROLES"])) == [])
        # --- #929: a module-private schema behind an exported type ---
        private = ("import { z } from \"zod\"\n\n"
                   "const rowSchema = z.object({ cents: z.number() })\n\n"
                   "const definitionShape = z.strictObject({\n  rows: z.array(rowSchema),\n})\n\n"
                   "export type Definition = z.infer<typeof definitionShape>\n\n"
                   "export const Unrelated = z.object({ zzz: z.string() })\n")
        with open(os.path.join(tmp, "p.ts"), "w") as fh:
            fh.write(private)
        git("add", "p.ts")
        git("commit", "-qm", "p")
        target = stage(tmp, "HEAD", "priv", ["p.ts#Definition"])
        ps = open(target).read()
        parts = {"".join(body).strip(): PRIVATE_MARK in line
                 for line, (_meta, body) in zip([l for l in ps.splitlines() if l.startswith("<!--")], parts_of(ps))}
        ok("#929: the private shape and the schema it composes are staged and marked",
           any("const definitionShape" in b and marked for b, marked in parts.items())
           and any("const rowSchema" in b and marked for b, marked in parts.items()), ps)
        ok("#929: the exported type is not marked", any("type Definition" in b and not marked for b, marked in parts.items()), ps)
        ok("#929: an unreached declaration stays out", "zzz" not in ps, ps)
        ok("#929: a marked surface checks clean", check(tmp, target) == [], check(tmp, target))
        ok("#929: an all-exported closure has no mark", PRIVATE_MARK not in zs, zs)
        # --- #857: the imports of a contract file and the signatures they bring in ---
        ts_src = ("import { fetchOrder, type Row, save as persist } from \"./repo\"\n"
                  "import { z } from \"zod\"\n"
                  "import {\n  notify,\n  log,\n} from \"../util/notify\"\n")
        ok("TS named imports are read, `type` and `as` stripped",
           imported_names(ts_src, "ts") == [("./repo", ["fetchOrder", "Row", "save"]), ("zod", ["z"]),
                                           ("../util/notify", ["notify", "log"])], imported_names(ts_src, "ts"))
        py_src = "from .repo import (fetch,\n    save)\nfrom pkg.util import log as lg, notify\nimport os\n"
        ok("Python from-imports are read", imported_names(py_src, "py") == [(".repo", ["fetch", "save"]), ("pkg.util", ["log", "notify"])],
           imported_names(py_src, "py"))
        files = {"src/repo.ts": "export async function fetchOrder(id: string, opts?: { deep: boolean }): Promise<Order | null> {\n  return null\n}\n"
                                "export const save = async (o: Order): Promise<void> => {\n  await 1\n}\n"
                                "export const LIMIT = 5\n",
                 "src/util/notify.ts": "export function notify(to: string): void {}\n",
                 "pkg/util.py": "def log(msg: str,\n        level: int = 0) -> None:\n    print(msg)\n"}
        reader = lambda rel: files.get(rel, "")
        got = resolve_module("./repo", "ts", "src/svc.ts", reader)
        ok("a relative TS import resolves to the file", got is not None and got[0] == "src/repo.ts", got)
        ok("a package import does not resolve", resolve_module("zod", "ts", "src/svc.ts", reader) is None)
        got = resolve_module("../util/notify", "ts", "src/a/svc.ts", reader)
        ok("a parent-relative import resolves", got is not None and got[0] == "src/util/notify.ts", got)
        got = resolve_module("pkg.util", "py", "pkg/svc.py", reader)
        ok("a dotted Python import resolves from the root", got is not None and got[0] == "pkg/util.py", got)
        rt = files["src/repo.ts"]
        ok("a TS function signature stops before the body",
           signature_of(rt, "fetchOrder", "ts") == "export async function fetchOrder(id: string, opts?: { deep: boolean }): Promise<Order | null> { ... }",
           signature_of(rt, "fetchOrder", "ts"))
        ok("an arrow const keeps its parameters and return type",
           signature_of(rt, "save", "ts") == "export const save = async (o: Order): Promise<void> => ...", signature_of(rt, "save", "ts"))
        ok("a plain const is returned whole", signature_of(rt, "LIMIT", "ts") == "export const LIMIT = 5", signature_of(rt, "LIMIT", "ts"))
        ok("a Python def keeps a multi-line header", signature_of(files["pkg/util.py"], "log", "py")
           == "def log(msg: str,\n        level: int = 0) -> None:\n    ...", signature_of(files["pkg/util.py"], "log", "py"))
        ok("an unknown name has no signature", signature_of(rt, "nope", "ts") == "")
        ok("a surface with no header is reported", any("no stage_surface header" in b for b in check(tmp, raw)))
    for f in fails:
        print("SELFTEST FAIL", f)
    print("selftest: %d failure(s)" % len(fails))
    return 1 if fails else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--selftest"]:
        return selftest()
    import argparse
    ap = argparse.ArgumentParser(prog="stage_surface.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("stage")
    st.add_argument("--root", required=True)
    st.add_argument("--ref", required=True)
    st.add_argument("--name", required=True)
    st.add_argument("specs", nargs="+")
    ck = sub.add_parser("check")
    ck.add_argument("--root", required=True)
    ck.add_argument("files", nargs="+")
    ns = ap.parse_args(argv)
    if ns.cmd == "stage":
        print(stage(ns.root, ns.ref, ns.name, ns.specs))
        return 0
    bad = [b for f in ns.files for b in check(ns.root, f)]
    print("\n".join(bad) if bad else "stage_surface: %d surface(s) match their source" % len(ns.files))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
