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
  Imports of a TS/JS file are followed when relative, through tsconfig `paths` / `baseUrl`, or not at all
  (an `UNRESOLVED:` line for a name that should be in the repository).
  stage_surface.py check --root X FILE...
      exit 1 when a staged surface differs from its source slice, or ends mid-item
      (unbalanced braces/brackets in the slice)
  stage_surface.py --selftest

Each staged part is `<!-- stage_surface: PATH @ REF lines A-B of N -->` then the lines verbatim; a
module-private part adds `(module-private: ...)` before the `-->`.

`PATH#Type` stages no member body in any language (a blind author must not read one): each body is
replaced, and each value that is no literal (in TS/JS the value of a class field; a `const` stays whole,
#871), and the part's header says `bodies elided`. `check`
compares such a part with the source elided the same way. A file that cannot be read that way stages
nothing. A `PATH` or `PATH:START-END` spec is always verbatim.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import code_nav as cn  # noqa: E402  the TypeScript scanner: masked text and declaration ranges

DECL_KEYWORDS = r"(?:class|record|struct|enum|interface|trait|type|union)"
PASCAL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+\b")
MAX_DECL = 20000
MAX_CONST_LINES = 200  # a `const` member's initializer is staged whole, up to this many lines (#871)
CONST_DECL = re.compile(r"^(?:export\s+)?(?:declare\s+)?const\s+(?!enum\b)([A-Za-z_$][A-Za-z0-9_$]*)", re.M)
HEADER = re.compile(r"^<!-- stage_surface: (?P<path>.+) @ (?P<ref>\S+) lines (?P<a>\d+)-(?P<b>\d+) of (?P<n>\d+)"
                    r"(?P<mark> \(.*\))? -->$")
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


# --- the type shape, with no member body (every language but TS/JS, which ts_view reads) -------------------
# A blind test author gets these texts. A block inside a type is a body unless it is shown to be shape: a
# nested type or a `{ get; set; }` list. Comments and strings are masked first, so no brace in one counts.
BODY_MARK = "bodies elided"
SHAPE_KEYWORDS = r"(?:class|record|struct|enum|interface|trait|type|union|protocol)"
MODIFIERS = (r"(?:public|private|protected|internal|fileprivate|static|abstract|sealed|partial|final|open|data|inner|value|"
             r"readonly|ref|unsafe|new|file|indirect|companion|case|override|strictfp|non-sealed|annotation|implicit|lazy|"
             r"suspend|inline|operator|infix|lateinit|const|mutating|nonmutating|convenience|required|external|tailrec)")
NESTED_TYPE = re.compile(r"\s*(?:%s\s+)*@?(?:class|record|struct|enum|interface|trait|protocol|object|extension)\b" % MODIFIERS)
ACCESSOR_LIST = re.compile(r"(?:\s*(?:(?:private|protected|internal|public|fileprivate|readonly|mutating|nonmutating)"
                           r"(?:\(set\))?\s+)*(?:get|set|init)\b\s*(?:async\b\s*)?(?:throws\b\s*)?;?)+\s*")
LITERAL = re.compile(r"""(?:-?\d[\w.]*|"[^"$\\{]*"|'[^']*'|true|false|null|nil)\Z""")
NEWLINE_EXTS = (".go", ".kt", ".swift", ".scala", ".fs")  # a declaration can end with its line
MEMBER_START = (r"[ \t]*(?:@|\}|(?:%s\s+)*(?:(?:fun|val|var|def|func|let|deinit|constructor|typealias|type|class|struct|"
                r"interface|enum|object|protocol|extension|trait|associatedtype%s)\b(?!\s*[.(\[=])|(?:init|subscript)\s*[({?<]))")
CONTINUES = re.compile(r"\s*(?:\{|:|\(|\)|,|where\b|extends\b|implements\b|with\b|\||&|=|<|throws\b|derives\b|permits\b)")
UNFINISHED = re.compile(r"(?:[,:=|&(<+]|\b(?:extends|with|where|implements|derives))[ \t]*\Z")
FS_MEMBER = re.compile(r"^([ \t]*)(?:(?:static|abstract|override|default|private|public|internal|inline|mutable)\s+)*"
                       r"(?:member|let|do|override|default|new|val)\b", re.M)


class Unreadable(Exception):
    """A source no body can be found in safely: nothing of it may be shown."""


def mask_source(text: str, ext: str) -> str:
    """`text` with comments and literal contents blanked, offsets and newlines kept."""
    def blank(m: re.Match) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))

    if ext == ".go":
        text = re.sub(r"(?<=`)[^`]*(?=`)", blank, text)
    try:
        code = (cn.rust_mask if ext == ".rs" else cn.csharp_mask)(text)[0]
    except cn.ParseError as exc:
        raise Unreadable(str(exc))
    return re.sub(r"\(\*(?!\)).*?\*\)", blank, code, flags=re.S) if ext == ".fs" else code


def _match(code: str, i: int) -> int:
    """Offset of the bracket that closes the one at `i`."""
    open_, close = code[i], {"(": ")", "[": "]", "{": "}"}[code[i]]
    depth = 0
    for m in re.compile("[%s]" % re.escape(open_ + close)).finditer(code, i):
        depth += 1 if m.group() == open_ else -1
        if not depth:
            return m.start()
    raise Unreadable("unclosed '%s' at line %d" % (open_, code.count("\n", 0, i) + 1))


def _decl_close(code: str, start: int, ext: str) -> tuple[int | None, int]:
    """(offset of the declaration's `{` or None, end offset) of the declaration that starts at `start`."""
    if ext == ".fs":  # the declaration is its line and every line indented deeper
        line = code.rfind("\n", 0, start) + 1
        indent = len(code[line:]) - len(code[line:].lstrip(" \t"))
        rows = code[start:].split("\n")
        n = next((n for n, l in enumerate(rows) if n and l.strip() and len(l) - len(l.lstrip()) <= indent), len(rows))
        return None, start + len("\n".join(rows[:n]).rstrip())
    i = start
    while i < len(code):
        c = code[i]
        if c in "([":
            i = _match(code, i) + 1
            continue
        if c == "{":
            if code.count("<", start, i) - code.count(">", start, i) + code.count("->", start, i) <= 0:
                return i, _match(code, i) + 1
            i = _match(code, i) + 1  # a const generic argument, `Foo<{ N }>`
            continue
        if c == ";":
            return None, i + 1
        if c in ")]}":
            return None, len(code[:i].rstrip())
        if c == "\n" and ext in NEWLINE_EXTS:
            head = code[start:i].rstrip()
            indented = ext == ".scala" and head.endswith(":")  # an indentation body: the header alone
            if indented or (not UNFINISHED.search(head) and not CONTINUES.match(code, i + 1 + len(code[i + 1:]) - len(code[i + 1:].lstrip()))):
                return None, len(head) + start
        i += 1
    return None, len(code.rstrip())


def _closure_spans(code: str, i: int, j: int, ext: str, out: list[tuple[int, int, str]]) -> None:
    """The closure bodies between the brackets at `i` and `j`: each block, and in C# and Java the
    expression after a lambda arrow."""
    arrow = {".cs": "=>", ".java": "->"}.get(ext)
    k = i + 1
    while k < j:
        if code[k] == "{":
            end = _match(code, k)
            out.append((k, end + 1, "{ ... }"))
            k = end + 1
        elif arrow and code.startswith(arrow, k):
            end = k + 2
            while end < j and code[end] not in ",)]}":
                end = _match(code, end) + 1 if code[end] in "([{" else end + 1
            if code[k + 2:end].strip().startswith("{"):
                k += 2
            else:
                out.append((k + 2, len(code[:end].rstrip()), " ..."))
                k = end
        else:
            k += 1


def _member_spans(text: str, code: str, open_: int, close: int, ext: str, out: list[tuple[int, int, str]]) -> None:
    """The body and value spans of the members of the type whose braces are at `open_` and `close`."""
    newline = ext in NEWLINE_EXTS
    member_start = re.compile(MEMBER_START % (MODIFIERS, "|case" if ext == ".swift" else ""))

    def indent(at: int) -> int:
        line = code.rfind("\n", 0, at) + 1
        return len(code[line:]) - len(code[line:].lstrip(" \t"))

    def next_member(at: int) -> int | None:
        """The indent of the member the line after the newline at `at` starts, None when it starts none."""
        k = at + 1 + len(code[at + 1:]) - len(code[at + 1:].lstrip())
        line = code.rfind("\n", 0, k) + 1
        return k - line if k >= close or member_start.match(code, line) else None

    def value_end(j: int, level: int) -> int:
        while j < close:
            c = code[j]
            if c in "([{":
                j = _match(code, j) + 1
                continue
            if c == ";":
                break
            if newline and c == "\n" and code[:j].rstrip()[-1:] not in "=":
                found = next_member(j)
                if found is not None and found <= level:
                    break
            j += 1
        return len(code[:min(j, close)].rstrip())

    i = member = open_ + 1
    angle = 0
    while i < close:
        c = code[i]
        operator = re.compile(r"(?<![\w$])(?:operator|func)\s*[^\s\w(){}]+").match(code, i)
        if operator:
            i = operator.end()
            continue
        if c in "([":
            j = _match(code, i)
            _closure_spans(code, i, j, ext, out)  # a default argument can hold one
            i = j + 1
            continue
        if c == "<" and re.match(r"[\w:.]", code[i - 1]):
            angle += 1
        elif c == ">" and angle and code[i - 1] not in "-=":
            angle -= 1
        elif c == "{":
            j = _match(code, i)
            if angle:
                out.append((i, j + 1, "{ ... }"))
            else:
                header = re.sub(r"\[[^\[\]]*\]|\([^()]*\)|@(?!interface\b)[\w.]+", " ", code[member:i])
                if ext != ".rs" and NESTED_TYPE.match(header):
                    if not (ext == ".cs" and re.search(r"\benum\b", header)):
                        _member_spans(text, code, i, j, ext, out)
                elif not ACCESSOR_LIST.fullmatch(code[i + 1:j]):
                    out.append((i, j + 1, "{ ... }"))
                member = j + 1
            i = j + 1
            continue
        elif c in ";}":
            member, angle = i + 1, 0
        elif c == "\n" and newline and next_member(i) is not None:
            member, angle = i + 1, 0
        elif code.startswith("==", i):
            i += 2
            continue
        elif c == "=" and not angle:
            arrow = code.startswith("=>", i)
            if arrow and ext != ".cs":  # a function type
                i += 2
                continue
            first = member + len(code[member:i]) - len(code[member:i].lstrip())
            end = value_end(i + (2 if arrow else 1), indent(first))
            if arrow:
                out.append((i, end, "{ ... }"))
            elif not LITERAL.match(text[i + 1:end].strip()) \
                    and not re.match(r"\s*(?:%s\s+)*(?:type|typealias|associatedtype)\b" % MODIFIERS, code[first:i]):
                out.append((i + 1, end, " ..."))
            i = max(end, i + 1)
            if newline:
                member = i
            continue
        i += 1


def _fsharp_spans(code: str) -> list[tuple[int, int, str]]:
    """F# has no braces around a body: a member's text after its `=` (or `do`), its deeper lines included."""
    out: list[tuple[int, int, str]] = []
    for m in FS_MEMBER.finditer(code):
        end = code.find("\n", m.end())
        end = len(code) if end < 0 else end
        while end < len(code):
            stop = code.find("\n", end + 1)
            stop = len(code) if stop < 0 else stop
            line = code[end + 1:stop]
            if line.strip() and len(line) - len(line.lstrip()) <= len(m.group(1)):
                break
            end = stop
        cut = re.compile(r"(?<![<>!=])=(?!=)|\bdo\b").search(code, m.start(), end)
        if cut:
            out.append((cut.end(), len(code[:end].rstrip()), " ..."))
    return out


def _python_tree(text: str) -> tuple[ast.Module, list[int]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        raise Unreadable(str(exc))
    return tree, [0] + [m.end() for m in re.finditer("\n", text)]


def _python_spans(text: str) -> list[tuple[int, int, str]]:
    """In every class: each def body (its docstring stays), each lambda body, each value that is no literal
    and each other statement that runs code."""
    tree, starts = _python_tree(text)
    lines = text.split("\n")
    out: list[tuple[int, int, str]] = []

    def at(line: int, col: int) -> int:  # ast columns count UTF-8 bytes
        return starts[line - 1] + len(lines[line - 1].encode("utf-8")[:col].decode("utf-8", "ignore"))

    def span(node: ast.AST, repl: str = "...") -> None:
        out.append((at(node.lineno, node.col_offset), at(node.end_lineno, node.end_col_offset), repl))

    def plain(node: ast.expr) -> bool:
        try:
            ast.literal_eval(node)
            return True
        except (ValueError, TypeError, SyntaxError, RecursionError):
            return False

    def lambdas(nodes: list) -> None:
        for node in nodes:
            for sub in ast.walk(node) if node is not None else ():
                if isinstance(sub, ast.Lambda):
                    span(sub.body)

    def function(node: ast.FunctionDef) -> None:
        lambdas([node.args, node.returns, *node.decorator_list])
        first = node.body[0]
        docstring = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str)
        rest = node.body[1:] if docstring else node.body
        if not rest:
            return
        end = at(node.end_lineno, node.end_col_offset)
        line = rest[0].lineno
        begin = at(line, rest[0].col_offset)
        if not text[starts[line - 1]:begin].strip():  # the body has its own lines: drop the comments above too
            above = line - 1
            while above > node.lineno and (not lines[above - 1].strip() or lines[above - 1].lstrip().startswith("#")):
                above -= 1
            begin = starts[above - 1] + len(lines[above - 1])
            out.append((begin, end, "\n" + " " * rest[0].col_offset + "..."))
        else:
            out.append((begin, end, "..."))

    def body(stmts: list) -> None:
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                function(st)
            elif isinstance(st, ast.ClassDef):
                lambdas([*st.bases, *st.keywords, *st.decorator_list])
                body(st.body)
            elif isinstance(st, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                if st.value is not None and not plain(st.value):
                    span(st.value)
            elif isinstance(st, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)) or hasattr(st, "handlers"):
                for computed in (getattr(st, "iter", None), getattr(st, "test", None)):
                    if computed is not None and not plain(computed):
                        span(computed)
                for item in getattr(st, "items", []):
                    span(item.context_expr)
                for block in ("body", "orelse", "finalbody"):
                    body(getattr(st, block, []))
                for handler in getattr(st, "handlers", []):
                    body(handler.body)
            elif not (isinstance(st, (ast.Pass, ast.Import, ast.ImportFrom))
                      or isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant)) and type(st).__name__ != "TypeAlias":
                span(st)

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            body([node])  # an outer class is walked first; `elided` drops the spans of the second walk
    return out


def body_spans(text: str, rel: str) -> list[tuple[int, int, str]]:
    """(start, end, replacement) for every member body and computed value in the types `text` declares."""
    if language_of(rel) == "ts":
        return _ts_spans(text)
    ext = os.path.splitext(rel)[1]
    if ext == ".py":
        return _python_spans(text)
    code = mask_source(text, ext)
    if ext == ".fs":
        return _fsharp_spans(code)
    out: list[tuple[int, int, str]] = []
    keywords = {".go": None, ".rs": "trait", ".cs": "(?:class|record|struct|interface)"}.get(ext, SHAPE_KEYWORDS + "|object")
    if keywords is None:
        return out
    done = 0
    for m in re.finditer(r"\b(?:%s)\s+(?:(?:struct|class)\s+)?[A-Za-z_]\w*" % keywords, code):
        if m.start() < done:
            continue
        open_, end = _decl_close(code, m.start(), ext)
        if open_ is not None:
            for group in re.finditer(r"\(", code[m.start():open_]):  # a base-constructor argument can hold a closure
                k = m.start() + group.start()
                _closure_spans(code, k, _match(code, k), ext, out)
            _member_spans(text, code, open_, end - 1, ext, out)
            done = end
    return out


def type_ranges(text: str, rel: str) -> dict[str, list[tuple[int, int]]]:
    """Every declared type name of `text` with the (start, end) offsets of each declaration."""
    ext = os.path.splitext(rel)[1]
    found: dict[str, list[tuple[int, int]]] = {}
    if ext == ".py":
        tree, starts = _python_tree(text)
        for node in ast.walk(tree):
            name = node.name if isinstance(node, ast.ClassDef) else \
                getattr(getattr(node, "name", None), "id", None) if type(node).__name__ == "TypeAlias" else None
            if name:
                first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
                stop = starts[node.end_lineno] - 1 if node.end_lineno < len(starts) else len(text)
                found.setdefault(name, []).append((starts[first - 1] + node.col_offset, stop))
        return found
    code = mask_source(text, ext)
    kinds = SHAPE_KEYWORDS[:-1] + ("|object)" if ext in (".kt", ".scala") else ")")
    for m in re.finditer(r"\b%s\s+(?:(?:struct|class)\s+)?([A-Za-z_]\w*)" % kinds, code):
        found.setdefault(m.group(1), []).append((m.start(), _decl_close(code, m.start(), ext)[1]))
    for m in CONST_DECL.finditer(code):
        found.setdefault(m.group(1), []).append((m.start(), decl_end(code, m.start())))
    return found


def elided(text: str, spans: list[tuple[int, int, str]], lo: int, hi: int) -> str:
    """text[lo:hi] with every span inside it replaced; a span that the slice cuts cannot be shown."""
    out, at = [], lo
    for a, b, repl in sorted(spans, key=lambda s: (s[0], -s[1])):
        if b <= at or a >= hi:
            continue
        if a < at:
            if b <= hi and a >= lo:
                continue  # inside a span already replaced
            raise Unreadable("a body crosses the edge of the slice")
        if b > hi:
            raise Unreadable("a body crosses the edge of the slice")
        out.append(text[at:a] + repl)
        at = b
    out.append(text[at:hi])
    return "".join(out)


def body_free(text: str, rel: str, name: str) -> str:
    """The first declaration of `name`, member bodies elided; "" when there is none."""
    spans = type_ranges(text, rel).get(name)
    if not spans:
        return ""
    return elided(text, body_spans(text, rel), text.rfind("\n", 0, spans[0][0]) + 1, spans[0][1])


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
    ts = language_of(path) == "ts"
    decls: dict[str, list[tuple[int, int]]] = {}
    top: dict[str, dict] = {}
    todo = list(symbols)
    if ts:
        top = ts_module(text)["decls"]
        decls = {name: item["spans"] for name, item in top.items()}
        # #929: `code_names` follows PascalCase names only; a private `const fooShape` is found here
        todo += [n for _rel, n, _private, _kind, _text in
                 private_closure([(path, s) for s in symbols], lambda rel: text if rel == path else "",
                                 keep_roots=True)]
    else:
        decls = type_ranges(text, path)
    hidden = body_spans(text, path)
    want: set[str] = set()
    spans: list[tuple[int, int, bool]] = []
    while todo:
        name = todo.pop()
        if name in want or name not in decls:
            continue
        want.add(name)
        private = name in top and not top[name]["exported"]
        for a, b in decls[name]:
            todo.extend(code_names(elided(text, hidden, a, b)))  # a name only a body holds is not followed
            first = max(i for i in range(len(src)) if starts[i] <= a)
            last = max(i for i in range(len(src)) if starts[i] < max(b, a + 1))
            above = ("//",) if ts else ("///", "//", "/**", "*", "#", "@", "[")  # TS: the parser's span holds JSDoc
            while first > 0 and src[first - 1].lstrip().startswith(above):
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
# A blind author gets these texts, so no function body may be in one. Ranges, names and export words come
# from code_nav's TypeScript scanner; bodies are found on its masked text (no comment or string bytes).
TYPE_KINDS = ("type", "interface", "enum")  # staged whole; every other declaration has its bodies elided
# a name that is neither a property (`a.name`, but `...name` counts) nor an object key (see `value_names`)
VALUE_NAME = re.compile(r"(?<![A-Za-z0-9_$])(?:(?<=\.\.\.)|(?<!\.))([A-Za-z_$][A-Za-z0-9_$]*)(?![A-Za-z0-9_$])")
KEY_BEFORE = re.compile(r"(?:[{,;(\[.]|\b(?:readonly|public|private|protected|static))\s*\Z")
TYPEOF = re.compile(r"\btypeof\s+(?!import\b)([A-Za-z_$][A-Za-z0-9_$]*)")
# a specifier that names a repository file by convention: reported when it cannot be followed, config or not
ALIAS_SPEC = re.compile(r"(?:@/|~|#|\$|src/)")
PRIVATE_MAX_NODES = 200


def value_names(code: str) -> list[str]:
    """The names masked code uses. `name:` is an object key only where a key can stand: the `Hidden` of
    `T extends string ? Hidden : Other` is a use."""
    out: list[str] = []
    for m in VALUE_NAME.finditer(code):
        if re.match(r"\s*\??:", code[m.end():m.end() + 40]):
            before = code[max(0, m.start() - 40):m.start()]
            gap = before[len(before.rstrip()):]
            if before.rstrip()[-1:] != "?" and (not before.strip() or "\n" in gap or KEY_BEFORE.search(before)):
                continue
        out.append(m.group(1))
    return out


def _next_code(code: str, i: int) -> int:
    while i < len(code) and code[i].isspace():
        i += 1
    return i


def _type_end(code: str, i: int, stops: str) -> int:
    """Offset where the type annotation that starts at `i` ends."""
    depth = 0
    while i < len(code):
        c = code[i]
        if c in "([{<":
            depth += 1
        elif c in ")]}" or (c == ">" and code[i - 1] != "="):
            if not depth:
                break
            depth -= 1
        elif not depth and c in stops and not (c == "=" and code[i + 1:i + 2] == ">"):
            break
        i += 1
    return i


def _type_spans(code: str, pairs: dict[int, int]) -> list[tuple[int, int]]:
    """The annotations where a `=>` belongs to a function type: after a `const` name and after a
    parameter name. A `=>` anywhere else counts as a function with a body."""
    spans: list[tuple[int, int]] = []
    for m in re.finditer(r"\b(?:const|let|var)\s+[\w$]+\s*!?\s*:", code):
        spans.append((m.end(), _type_end(code, m.end(), "=;")))
    for open_, close in pairs.items():
        if code[open_] == "(" and re.match(r"\s*(?:=>|\{|:)", code[close + 1:close + 40]):
            _param_types(code, pairs, open_, close, spans)
    return spans


def _param_types(code: str, pairs: dict[int, int], open_: int, close: int, spans: list[tuple[int, int]]) -> None:
    """Add the annotations of the parameter list between `open_` and `close` to `spans`."""
    i, ternary = open_ + 1, False
    while i < close:
        c = code[i]
        if c in "([{":
            i = pairs[i] + 1
            continue
        if c == ",":
            ternary = False
        elif c == "?" and not re.match(r"\s*[:,)]", code[i + 1:i + 40]):
            ternary = True
        elif c == ":" and not ternary and re.search(r"[\w$?}\]]\s*\Z", code[open_:i]):
            end = _type_end(code, i + 1, "=,")
            spans.append((i, end))
            i = end
            continue
        i += 1


def _literal_value(raw: str, code: str) -> bool:
    """True when the initializer (`raw` source, `code` masked) computes nothing: a number, string, boolean,
    null, or an array or object of those, `as const` or not."""
    if "${" in raw:
        return False
    rest = re.sub(r"\s+as\s+const\s*\Z", "", code)
    rest = re.sub(r"\"[^\"]*\"|'[^']*'|`[^`]*`", "0", rest)
    rest = re.sub(r"(?<=[{,])\s*[A-Za-z_$][\w$]*\s*(?=:)", "", rest)  # an object key
    rest = re.sub(r"\b\d[\w.]*|\b(?:true|false|null|undefined)\b", "", rest)
    return re.fullmatch(r"[\[\]{},:\s.\-]*", rest) is not None and "..." not in rest


def _class_fields(snippet: str, parser: "cn.TsParser") -> tuple[list[tuple[int, int]], list[tuple[int, int, str]], set[int]]:
    """(the type positions of the members of each class in `snippet`, a cut for each field initializer that
    computes a value, the offset of each class body's `{`). An arrow or function initializer is left to the body cuts."""
    code, pairs = parser.code, parser.pairs
    types: list[tuple[int, int]] = []
    cuts: list[tuple[int, int, str]] = []
    bodies: set[int] = set()
    for found in re.finditer(r"(?<![.\w$])class(?![\w$])(?!\s*[:(=,?])", code):
        i, angle = found.end(), 0
        while i < len(code) and (angle or code[i] != "{"):
            if code[i] in "([{":
                i = pairs[i]
            elif code[i] == "<":
                angle += 1
            elif code[i] == ">" and code[i - 1] != "=" and angle:
                angle -= 1
            i += 1
        if i >= len(code):
            continue
        bodies.add(i)
        for member in parser.members(i + 1, pairs[i], ""):
            j = member.sig_start
            while j < member.end and code[j] not in ":=(<{;":
                j = pairs[j] + 1 if code[j] == "[" else j + 1
            if j < member.end and code[j] == "<":  # type parameters of a method
                j = code.find("(", j, member.end)
                j = member.end if j < 0 else j
            if j < member.end and code[j] == "(":
                _param_types(code, pairs, j, pairs[j], types)
                colon = _next_code(code, pairs[j] + 1)
                if member.open is None and code[colon:colon + 1] == ":":  # the return type of a bare signature
                    types.append((colon, min(_type_end(code, colon + 1, "=;"), member.end)))
                continue
            if j < member.end and code[j] == ":":
                end = min(_type_end(code, j + 1, "=;"), member.end)
                types.append((j, end))
                j = end
            if member.kind == "property" and j < member.end and code[j] == "=":
                a = _next_code(code, j + 1)
                b = a + len(code[a:member.end].rstrip().rstrip(";").rstrip())
                if b > a and not _literal_value(snippet[a:b], code[a:b]):
                    cuts.append((a, b, "..."))
    return types, cuts, bodies


def _return_body(code: str, pairs: dict[int, int], i: int) -> int | None:
    """The `{` of the body after a return type that starts at `i`, or None (a signature, a ternary)."""
    angle = 0
    while i < len(code):
        c = code[i]
        if c in "([":
            i = pairs[i] + 1
            continue
        if code.startswith("=>", i):  # a function type as the return type
            i += 2
            continue
        if c == "<":
            angle += 1
        elif c == ">" and code[i - 1] != "=" and angle:
            angle -= 1
        elif c == "{":
            before = code[:i].rstrip()
            if not angle and before[-1:] not in ":|&<,(=?[>" or (not angle and before.endswith(">") and not before.endswith("=>")):
                return i
            i = pairs[i] + 1
            continue
        elif c in ";}" or (c == "=" and not angle) or (c == "," and not angle):
            return None
        i += 1
    return None


def elide_bodies(snippet: str) -> str | None:
    """`snippet` (one declaration) with every function body replaced by `{ ... }`: arrows (block or
    expression), function expressions, functions, methods, getters and static blocks; and with each class
    field value that is no literal replaced by `...`. A function type in an annotation stays. None when the scanner cannot read it: then nothing of it may be shown."""
    cuts = _body_cuts(snippet)
    if cuts is None:
        return None
    for a, b, mark in reversed(cuts):
        snippet = snippet[:a] + mark + snippet[b:]
    return snippet


def _body_cuts(snippet: str) -> list[tuple[int, int, str]] | None:
    """(start, end, replacement) of each function body and computed class field value of `snippet`, in
    order. None when unreadable."""
    try:
        parser = cn.TsParser(snippet)
        code, pairs = parser.code, parser.pairs
        field_types, values, classes = _class_fields(snippet, parser)
        types = _type_spans(code, pairs) + field_types
        cuts: list[tuple[int, int, str]] = []
        done = 0

        def block(at: int) -> None:
            nonlocal done
            cuts.append((at, pairs[at] + 1, "{ ... }"))
            done = pairs[at] + 1

        def typed(at: int) -> bool:
            return any(a <= at < b for a, b in types)

        for i, c in enumerate(code):
            if i < done or any(a <= i < b for a, b, _ in values):
                continue
            if code.startswith("=>", i) and not typed(i):
                body = _next_code(code, i + 2)
                if code[body:body + 1] == "{":
                    block(body)
                    continue
                j, angle = body, 0
                while j < len(code):
                    ch = code[j]
                    if ch in "([{":
                        j = pairs[j] + 1
                        continue
                    if ch == "<" and re.match(r"[\w$]", code[j - 1]):
                        angle += 1
                    elif ch == ">" and angle and code[j - 1] != "=":
                        angle -= 1
                    elif ch in ")]};" or (ch == "," and not angle) or (ch == "\n" and not angle and parser.boundary(j, len(code), False)):
                        break
                    j += 1
                done = parser.rtrim(j)
                cuts.append((body, done, "{ ... }"))
            elif c == "{" and i not in classes and re.search(r"(?:\)|\bstatic)\s*\Z", code[max(0, i - 40):i]):
                block(i)
            elif c == ")" and not typed(i) and code[_next_code(code, i + 1):_next_code(code, i + 1) + 1] == ":":
                body = _return_body(code, pairs, _next_code(code, i + 1) + 1)
                if body is not None:
                    block(body)
            elif c == "`":  # the mask blanks a template's expressions, so a function in one is cut whole
                close = code.find("`", i + 1)
                raw = snippet[i + 1:close]
                if close > 0 and "${" in raw and re.search(r"=>|\bfunction\b", raw):
                    cuts.append((i + 1, close, "${ ... }"))
                done = close + 1
    except (cn.ParseError, KeyError, IndexError):
        return None
    # a class inside a function body goes with that body: no two cuts may overlap
    return sorted(cuts + [v for v in values if not any(a <= v[0] < b for a, b, _ in cuts)])


def _ts_spans(text: str) -> list[tuple[int, int, str]]:
    """Each function body of each TS/JS declaration that is no type. A function type inside a `type`,
    `interface` or `enum` stays, a namespace's included."""
    try:
        parser = cn.TsParser(text)
        items = parser.parse(0, len(text), "")
        for it in items:  # grows while it is read, as in `ts_module`
            if it.kind == "namespace":
                items.extend(it.children)
    except (cn.ParseError, KeyError, IndexError) as exc:
        raise Unreadable(str(exc) or type(exc).__name__)
    shapes = [(it.head, it.end) for it in items if it.kind in TYPE_KINDS]
    out: list[tuple[int, int, str]] = []
    for it in items:
        if it.kind in TYPE_KINDS or it.kind == "re-export":
            continue
        cuts = _body_cuts(text[it.head:it.end])
        if cuts is None:
            raise Unreadable("no body can be found in the declaration of %s" % it.qname)
        out.extend((it.head + a, it.head + b, mark) for a, b, mark in cuts
                   if not any(x <= it.head + a < y for x, y in shapes))
    return out


def ts_module(text: str, only: str | None = None) -> dict:
    """The top-level declarations (a namespace's included), exports, re-exports and imports of a TS/JS
    module. `decls[name]` = {kind, exported, named, text, body, spans}: `text` is the source with its
    comments and no function body, `body` says one was elided (or the text could not be read). `only`
    reads the text of that one declaration."""
    mod: dict = {"decls": {}, "exports": {}, "reexports": {}, "stars": [], "imports": {}, "error": ""}
    try:
        parser = cn.TsParser(text)
        items = parser.parse(0, len(text), "")
        for it in items:  # grows while it is read: a namespace gives its members, a class does not
            if it.kind == "namespace":
                items.extend(it.children)
    except (cn.ParseError, KeyError, IndexError) as exc:
        mod["error"] = str(exc) or type(exc).__name__
        return mod
    code, decls, exports = parser.code, mod["decls"], mod["exports"]
    for m in TS_IMPORT.finditer(text):
        if code[text.index("import", m.start()):][:6] != "import":
            continue  # commented out
        clause, spec = m.group(1), m.group(2)
        clause = COMMENT.sub(" ", clause)
        brace = re.search(r"\{([^}]*)\}", clause)
        for words in (list_words(brace.group(1)) if brace else []):
            mod["imports"][words[-1]] = (spec, words[0])
        star = re.search(r"\*\s*as\s+([\w$]+)", clause)
        if star:
            mod["imports"][star.group(1)] = (spec, "*")
        default = re.match(r"\s*([A-Za-z_$][\w$]*)\s*(?:,|$)", clause)
        if default:
            mod["imports"][default.group(1)] = (spec, "default")
    for m in TS_EXPORT.finditer(text):
        if code[text.index("export", m.start()):][:6] != "export":
            continue
        what, spec = m.group(1), m.group(3)
        if what.startswith("*"):
            alias = what.split()
            if spec and len(alias) == 3:
                mod["imports"][alias[2]] = (spec, "*")
                exports[alias[2]] = alias[2]
            elif spec:
                mod["stars"].append(spec)
            continue
        for words in list_words(what[1:-1]):
            if spec:
                mod["reexports"][words[-1]] = (spec, words[0])
            else:
                exports[words[-1]] = words[0]
    for it in items:
        if it.kind == "re-export":
            continue
        name = it.qname.split(".")[-1]
        if only is not None and name != only and it.kind != "default":
            continue
        stmt = text[it.attr:it.end]
        exporting = re.match(r"export\b", code[it.attr:]) or re.match(r"export\b", code[it.sig_start:])
        is_default = re.match(r"export\s+default\b", code[it.sig_start:])
        if it.kind == "default":
            plain = re.fullmatch(r"export\s+default\s+([A-Za-z_$][\w$]*)\s*;?", code[it.sig_start:it.end].strip())
            if plain:
                exports["default"] = plain.group(1)
                continue
        start = parser.S.line_start(it.head)
        while start > 0:
            above = parser.S.line_start(start - 1)
            if not text[above:start].lstrip().startswith("//"):
                break
            start = above
        head = text[start:it.attr]
        if it.kind in ("const", "let", "var") and not re.match(r"(?:@|(?:export|declare|const|let|var)\b)", stmt):
            stmt = "%s %s" % (it.kind, stmt)  # one declarator of `const a = 1, b = 2`
        shown = stmt if it.kind in TYPE_KINDS else elide_bodies(stmt)
        item = decls.setdefault(name, {"kind": it.kind, "exported": False, "named": False, "text": "",
                                       "body": False, "spans": []})
        item["body"] = item["body"] or shown != stmt
        item["exported"] = item["exported"] or bool(exporting)
        item["named"] = item["named"] or bool(exporting and not is_default)
        item["spans"].append((it.head, it.end))
        if shown is not None:
            item["text"] = "\n".join(filter(None, [item["text"], (head + shown).strip("\n").rstrip()]))
        if exporting:
            exports["default" if is_default else name] = name
    for public, local in exports.items():
        if local in decls:
            decls[local]["exported"] = True
            decls[local]["named"] = decls[local]["named"] or public != "default"
    return mod


def private_closure(roots: list[tuple[str, str]], read, keep_roots: bool = False,
                    unresolved: list[str] | None = None) -> list[tuple[str, str, bool, str, str]]:
    """[(file, name, private, kind, text)]: what a reader of the `roots` types (each (file, name)) needs
    because a declaration on the way is module-private (#929). The walk follows every name a declaration
    uses that its module declares, or imports or re-exports from a file that resolves. It returns each
    private declaration, what a private one names in turn, the exported declarations that lead to one, and
    each default-only export (no staged type view shows it). A closure that is all named exports returns
    nothing. A tsconfig path alias and a `baseUrl` import are followed (see `resolve_module`). A name that
    cannot be followed adds an `UNRESOLVED: <name> — <why>` line to `unresolved`.
    No returned text holds a function body."""
    modules: dict[str, dict] = {}
    configs: dict = {}  # tsconfig per directory, for this walk
    missing: list[str] = [] if unresolved is None else unresolved

    def module(rel: str) -> dict:
        if rel not in modules:
            modules[rel] = ts_module(read(rel) if language_of(rel) == "ts" else "")
            if modules[rel]["error"]:
                miss(rel, "the file does not parse: %s" % modules[rel]["error"])
        return modules[rel]

    def miss(name: str, why: str) -> None:
        line = "UNRESOLVED: %s — %s" % (name, why)
        if line not in missing:
            missing.append(line)

    def find(rel: str, name: str, seen: set) -> tuple[str, str] | None:
        """(file, local name) of the declaration that `rel` exports as `name`."""
        if (rel, name) in seen:
            return None
        seen.add((rel, name))
        mod = module(rel)
        local = mod["exports"].get(name)
        if local in mod["decls"]:
            return rel, local
        via = mod["imports"].get(local) if local else mod["reexports"].get(name)
        if via:
            return follow(rel, via[0], via[1], seen)
        for spec in mod["stars"]:
            hit = follow(rel, spec, name, seen)
            if hit:
                return hit
        return None

    def follow(rel: str, spec: str, name: str, seen: set) -> tuple[str, str] | None:
        hit = resolve_module(spec, "ts", rel, read, configs)
        return find(hit[0], name, seen) if hit and name != "*" else None

    nodes: dict[tuple[str, str], dict] = {}
    edges: dict[tuple[str, str], list[tuple[str, str]]] = {}
    todo: list[tuple[str, str]] = []
    for rel, name in roots:
        hit = (rel, name) if name in module(rel)["decls"] else find(rel, name, set())
        if hit:
            todo.append(hit)
    roots = list(todo)
    while todo and len(nodes) < PRIVATE_MAX_NODES:
        key = todo.pop(0)
        if key in nodes:
            continue
        rel, name = key
        mod = module(rel)
        item = mod["decls"][name]
        nodes[key] = item
        edges[key] = []
        try:
            code = cn.ts_mask(item["text"])[0]
        except cn.ParseError:
            code = ""
        if item["body"] and not item["text"]:
            miss(name, "%s: the declaration could not be read" % rel)
        typeofs = set(TYPEOF.findall(code))
        for used in value_names(code):
            if used == name:
                continue
            if used in mod["decls"]:
                edges[key].append((rel, used))
                continue
            if used not in mod["imports"]:
                if used in typeofs:
                    miss(used, "`typeof %s` in %s: it is neither declared nor imported there" % (used, rel))
                continue
            spec, orig = mod["imports"][used]
            local = (spec.startswith(".") or ALIAS_SPEC.match(spec) or path_alias(spec, rel, read, configs)
                     or resolve_module(spec, "ts", rel, read, configs) is not None)
            if orig == "*":
                members = re.findall(r"(?<![\w$.])%s\.([A-Za-z_$][\w$]*)" % re.escape(used), code)
                hits = [(m, follow(rel, spec, m, set())) for m in members]
                if not members and (local or used in typeofs):
                    miss(used, "the whole namespace of %r is used in %s" % (spec, rel))
            else:
                hits = [(used, follow(rel, spec, orig, set()))]
            for wanted, hit in hits:
                if hit:
                    edges[key].append(hit)
                elif local or used in typeofs:
                    miss(wanted, "imported from %r in %s, and no declaration could be followed there" % (spec, rel))
        todo.extend(edges[key])
    for rel, name in todo:
        if (rel, name) not in nodes:
            miss(name, "%s: past the limit of %d declarations" % (rel, PRIVATE_MAX_NODES))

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
    keep |= spread([k for k, item in nodes.items() if item["exported"] and not item["named"]], edges)
    return [(k[0], k[1], not item["exported"], item["kind"], item["text"])
            for k, item in nodes.items() if item["text"] and k in keep and (keep_roots or k not in roots)]


def ts_view(text: str, name: str) -> str:
    """The declaration of `name` in a TS/JS `text` with its comments and no function body; "" when the
    scanner finds none."""
    item = ts_module(text, name)["decls"].get(name)
    return item["text"] if item else ""


# --- the imports of a contract file and the signatures they bring in (#857) ----------------------------
IDENT = r"[A-Za-z_$][A-Za-z0-9_$]*"
# a comment in the list may hold a quote or a `;`, so the clause reads each comment whole
TS_IMPORT = re.compile(r"""^[ \t]*import\s+(?:type\s+)?((?:/\*(?:[^*]|\*(?!/))*\*/|//[^\n]*|[^;'"/])*?)\s*from\s*["']([^"']+)["']""", re.M)
TS_EXPORT = re.compile(r"""^[ \t]*export\s+(?:type\s+)?(\{[^}]*\}|\*(?:\s*as\s+[\w$]+)?)(\s*from\s*["']([^"']+)["'])?""", re.M)
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
PY_FROM = re.compile(r"^[ \t]*from\s+(\.*[\w.]*)\s+import\s+(\([^)]*\)|[^\n]+)", re.M)
TS_EXTS = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".d.mts", ".d.cts")  # in probe order
# the sources TypeScript tries for a specifier that names the emitted file, before that file itself
TS_OF_JS = {".js": (".ts", ".tsx", ".d.ts"), ".jsx": (".tsx", ".ts", ".d.ts"),
            ".mjs": (".mts", ".d.mts"), ".cjs": (".cts", ".d.cts")}
MAX_SIGNATURE_LINES = 30


def language_of(path: str) -> str | None:
    """`ts` for TypeScript / JavaScript, `py` for Python, None for a language the import reader skips."""
    if path.endswith(TS_EXTS):
        return "ts"
    return "py" if path.endswith(".py") else None


def list_words(names: str) -> list[list[str]]:
    """The words of each entry of an import or export list: `type X as Y` gives [X, as, Y]. An inline
    `type` modifier is dropped; `type` alone or `type as T` names an export `type`."""
    out: list[list[str]] = []
    for part in COMMENT.sub(" ", names).split(","):
        words = re.sub(r"^\s*type\s+(?!as\s+[\w$]+\s*$)", "", part).split()
        if words:
            out.append(words)
    return out


def imported_names(text: str, lang: str) -> list[tuple[str, list[str]]]:
    """[(module specifier, [imported names])] of `text`: the named imports and named re-exports of a TS/JS
    file (`{ a, type b as c }`; default and namespace imports left out: a local name says nothing about the
    export) or the names of a Python `from x import a, b`. The name is the exported one, before any `as`."""
    out: list[tuple[str, list[str]]] = []
    if lang == "ts":
        lists = []
        for m in TS_IMPORT.finditer(text):
            brace = re.search(r"\{([^}]*)\}", COMMENT.sub(" ", m.group(1)))
            if brace:
                lists.append((m.group(2), brace.group(1)))
        lists += [(m.group(3), m.group(1)[1:-1]) for m in TS_EXPORT.finditer(text)
                  if m.group(3) and m.group(1).startswith("{")]
        for spec, inner in lists:
            names = [w[0] for w in list_words(inner) if w[0] != "default" and re.fullmatch(IDENT, w[0])]
            if names:
                out.append((spec, names))
    else:
        for m in PY_FROM.finditer(text):
            names = [re.sub(r"#.*$", "", p).split(" as ")[0].strip() for p in m.group(2).strip("() \n").split(",")]
            names = [n for n in names if re.fullmatch(r"[A-Za-z_]\w*", n)]
            if names:
                out.append((m.group(1), names))
    return out


# --- tsconfig `paths` and `baseUrl` (#929) --------------------------------------------------------------
# TypeScript's rules (handbook "Modules - Reference", `paths` / `baseUrl`; tsconfig reference, `extends`):
# - `paths` targets are relative to `baseUrl` when one is set, else to the config that defines `paths`.
# - A pattern holds at most one `*`. An exact key wins, then the longest prefix before the `*`. The targets of
#   that one pattern are tried in order.
# - A specifier that is not relative and matches no pattern is looked up under `baseUrl`.
# - `extends`: the base loads first and the extending config overrides it (`paths` as a whole). In an array a
#   later entry wins. A relative path belongs to the file that holds it; `${configDir}` to the config that
#   extends. A package `extends` is read only when the tree holds `node_modules/<package>` (its package.json
#   is not consulted).
# - A config covers a file that `files` lists, or that `include` matches and `exclude` does not. With no
#   `files` and no `include`, `include` is `**/*` under the config's directory. An `include` entry whose last
#   segment has no `.`, `*` or `?` is a directory.
# - The config of a file is the nearest one that covers it, itself or through one of its `references` (a
#   solution-style config). `references` do not nest here. When none covers the file, the nearest config
#   applies, then the `paths` of each project it references, in order.
CONFIG_NAMES = ("tsconfig.json", "jsconfig.json")
JSON_STRING = r'("(?:\\.|[^"\\\n])*")'


def parse_jsonc(text: str) -> dict:
    """The object of a tsconfig (comments and trailing commas allowed), or {} when it cannot be read."""
    for drop in (r"//[^\n]*|/\*.*?\*/", r",(?=\s*[}\]])"):
        text = re.sub(JSON_STRING + "|" + drop, lambda m: m.group(1) or " ", text, flags=re.S)
    try:
        data = json.loads(text.lstrip("\ufeff"))
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _join(*parts: str) -> str:
    path = os.path.normpath(os.path.join(*parts) or ".").replace(os.sep, "/")
    return "" if path == "." else path


def _extended(holder: str, name: str, read) -> str | None:
    """The config file that the `extends` entry `name` of a config in `holder` names, or None."""
    if name.startswith("."):
        bases = [_join(holder, name)]
    elif name.startswith("/"):
        return None
    else:  # a package: probed in each node_modules on the way up
        bases = []
        here = holder
        while True:
            bases.append(_join(here, "node_modules", name))
            if not here:
                break
            here = os.path.dirname(here)
    for base in bases:
        for cand in (base, base + ".json", base + "/tsconfig.json"):
            if read(cand).lstrip("\ufeff \t\r\n").startswith(("{", "/")):
                return cand
    return None


def _config_options(path: str, read, seen: frozenset) -> dict:
    """{option: (directory of the config that holds it, value)} of `path` and what it extends, for the
    options that resolve an import or say which files a config covers."""
    data = parse_jsonc(read(path))
    holder = os.path.dirname(path)
    out: dict = {}
    extends = data.get("extends")
    for name in extends if isinstance(extends, list) else [extends]:
        target = _extended(holder, name, read) if isinstance(name, str) else None
        if target and target != path and target not in seen:
            out.update(_config_options(target, read, seen | {path}))
    options = data.get("compilerOptions")
    options = options if isinstance(options, dict) else {}
    for source, key, kind in ((options, "baseUrl", str), (options, "paths", dict), (data, "include", list),
                              (data, "exclude", list), (data, "files", list)):
        if isinstance(source.get(key), kind):
            out[key] = (holder, source[key])
    return out


def _glob(pattern: str) -> re.Pattern:
    """An `include` / `exclude` entry, already repo-relative, as a regex over file paths."""
    if not re.search(r"[.*?]", pattern.rsplit("/", 1)[-1]):
        pattern = _join(pattern, "**/*") if pattern else "**/*"
    parts = re.split(r"(\*\*/|\*\*|\*|\?)", pattern)
    wild = {"**/": "(?:[^/]*/)*", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    return re.compile("".join(wild.get(part, re.escape(part)) for part in parts) + r"\Z")


def _load_config(path: str, read, configs: dict) -> dict:
    """One config file, ready to use: `base`, `paths`, what it covers and the projects it references."""
    if ("file", path) in configs:
        return configs["file", path]
    options = _config_options(path, read, frozenset())
    here = os.path.dirname(path)

    def anchor(holder: str, value: str) -> str:
        if value.startswith("${configDir}"):
            return _join(here, "./" + value[len("${configDir}"):].lstrip("/"))
        return _join(holder, value)

    def entries(key: str) -> list[str]:
        holder, values = options.get(key, ("", []))
        return [anchor(holder, v) for v in values if isinstance(v, str)]

    base = anchor(*options["baseUrl"]) if "baseUrl" in options else None
    holder, table = options.get("paths", ("", {}))
    paths = {key: [anchor(holder if base is None else base, t) for t in targets if isinstance(t, str)]
             for key, targets in table.items() if isinstance(targets, list)}
    include = entries("include") if "include" in options or "files" in options else [here]
    refs = []
    listed = parse_jsonc(read(path)).get("references")  # never inherited
    for ref in listed if isinstance(listed, list) else []:
        if isinstance(ref, dict) and isinstance(ref.get("path"), str):
            target = _join(here, ref["path"])
            refs.append(target if target.endswith(".json") else _join(target, "tsconfig.json"))
    configs["file", path] = {"base": base, "paths": paths, "files": set(entries("files")), "refs": refs,
                             "include": [_glob(p) for p in include], "exclude": [_glob(p) for p in entries("exclude")]}
    return configs["file", path]


def _covers(config: dict, rel: str) -> bool:
    return rel in config["files"] or (any(g.match(rel) for g in config["include"])
                                      and not any(g.match(rel) for g in config["exclude"]))


def ts_configs(from_rel: str, read, configs: dict) -> list[dict]:
    """The configs that resolve the imports of `from_rel`, in the order to try: the one that covers it, or
    else the nearest one and the projects it references. `configs` caches each file and directory."""
    here = os.path.dirname(from_rel)
    nearest: list[dict] = []
    while True:
        if ("dir", here) not in configs:
            configs["dir", here] = next((p for p in (_join(here, n) for n in CONFIG_NAMES) if read(p)), None)
        path = configs["dir", here]
        if path:
            config = _load_config(path, read, configs)
            referenced = [_load_config(r, read, configs) for r in config["refs"] if read(r)]
            # a root that covers everything by default but maps nothing is a solution file all the same
            own = _covers(config, from_rel) and (config["paths"] or config["base"] is not None or not referenced)
            covering = [config] if own else [r for r in referenced if _covers(r, from_rel)][:1]
            if covering:
                return covering
            nearest = nearest or [config] + referenced
        if not here:
            return nearest
        here = os.path.dirname(here)


def match_paths(paths: dict[str, list[str]], spec: str) -> tuple[str, list[str]] | None:
    """(pattern, the targets with `*` filled in) of the `paths` entry that TypeScript takes for `spec`."""
    if spec in paths and "*" not in spec:
        return spec, paths[spec]
    best: tuple[int, str, str] | None = None
    for key in paths:
        head, star, tail = key.partition("*")
        if (star and "*" not in tail and len(spec) >= len(head) + len(tail) and spec.startswith(head)
                and spec.endswith(tail) and (best is None or len(head) > best[0])):
            best = (len(head), key, spec[len(head):len(spec) - len(tail)])
    return (best[1], [t.replace("*", best[2], 1) for t in paths[best[1]]]) if best else None


def path_alias(spec: str, from_rel: str, read, configs: dict) -> bool:
    """True when a `paths` entry other than a `*` catch-all maps `spec` to files of the repository."""
    hits = [match_paths(c["paths"], spec) for c in ts_configs(from_rel, read, configs)]
    return any(hit and hit[0] != "*" and any("node_modules" not in t for t in hit[1]) for hit in hits)


def resolve_module(spec: str, lang: str, from_rel: str, read, configs: dict | None = None) -> tuple[str, str] | None:
    """(repo-relative path, text) of the repository file an import names, or None (a package, a missing
    file). `read(rel)` returns the file's text or "". A TS specifier resolves when relative, through the
    `paths` of the tsconfig.json / jsconfig.json that covers the importing file, or from its `baseUrl`;
    `configs` caches the configs across calls that share one `read`. A Python one resolves relative to the importing file, or
    from the root or `src/`."""
    here = os.path.dirname(from_rel)
    cands: list[str] = []
    if lang == "ts":
        if spec.startswith("."):
            bases = [_join(here, spec)]
        elif spec.startswith("/"):
            return None
        else:
            bases = []
            for config in ts_configs(from_rel, read, {} if configs is None else configs):
                hit = match_paths(config["paths"], spec)
                bases += hit[1] if hit else [] if config["base"] is None else [_join(config["base"], spec)]
        for base in bases:
            stem, ext = os.path.splitext(base)
            cands += [stem + e for e in TS_OF_JS.get(ext, ())] + [base]
            cands += [base + e for e in TS_EXTS] + [base + "/index" + e for e in TS_EXTS]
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


def _scan_header(text: str, start: int) -> int:
    """Offset where a Python signature that begins at `start` ends: the `:` at depth 0. -1 when none comes within MAX_SIGNATURE_LINES lines."""
    depth = 0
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
        elif c == ":" and depth == 0:
            return i
    return -1


def signature_of(text: str, name: str, lang: str) -> str:
    """The signature of the function or const `name` in `text`, its body left out: `function f(a): T`,
    an arrow `const f = (a): T =>`, a Python `def f(a) -> T:`; a TS/JS `const` that is no arrow is
    returned with each function body in it elided (up to MAX_SIGNATURE_LINES lines). "" when `name` is not such a declaration (a class or type goes
    through the type views of compose_payloads.py)."""
    n = re.escape(name)
    if lang == "ts":
        m = (re.search(r"^[ \t]*(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:async\s+)?function\s*\*?\s*%s\b" % n, text, re.M)
             or re.search(r"^[ \t]*(?:export\s+)?(?:declare\s+)?const\s+%s\b" % n, text, re.M))
        if not m:
            return ""
        lines = ts_view(text[m.start():], name).splitlines()
        while lines and lines[0].lstrip().startswith(("//", "/*", "*")):
            lines.pop(0)
        sig = re.sub(r"=>\s*\{ \.\.\. \};?\Z", "=> ...", "\n".join(lines[:MAX_SIGNATURE_LINES]).strip())
        return sig or m.group(0).strip() + " ..."  # unreadable: the name alone, never source that may hold a body
    m = re.search(r"^[ \t]*(?:async\s+)?def\s+%s\s*\(" % n, text, re.M)
    if not m:
        return ""
    end = _scan_header(text, m.start())
    if end < 0:
        return ""
    return text[m.start():end + 1].strip("\n") + "\n    ..."


def declares_type(text: str, name: str) -> bool:
    """True when `text` declares `name` as a class, interface, type alias, enum or record."""
    return re.search(r"\b%s\s+(?:(?:struct|class)\s+)?%s\b" % (DECL_KEYWORDS, re.escape(name)), text) is not None


def parse_spec(spec: str) -> tuple[str, int | None, int | None]:
    m = re.fullmatch(r"(.+?):(\d+)-(\d+)", spec)
    return (m.group(1), int(m.group(2)), int(m.group(3))) if m else (spec, None, None)


def balanced(lines: list[str], path: str = "") -> bool:
    """False when the slice opens more braces/brackets/parens than it closes (cut mid-item)."""
    text = re.sub(r'"(?:\\.|[^"\\])*"', '""', "".join(l for l in lines if not l.lstrip().startswith(("//", "#"))))
    if language_of(path) == "ts":
        try:
            text = cn.ts_mask("".join(lines))[0]  # no bracket of a comment, string or regex
        except cn.ParseError:
            return False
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
            try:
                ranges = symbol_ranges(src, [n for n in names.split(",") if n], path)
                spans = body_spans("".join(src), path)
                slices = [(a, b, private, part_of(src, spans, a, b)) for a, b, private in ranges]
            except Unreadable as exc:
                raise SystemExit("stage_surface: %s cannot be read without its bodies (%s); nothing staged" % (path, exc))
            if not ranges:
                raise SystemExit("stage_surface: no declaration of %s in %s" % (names, path))
            for a, b, private, part in slices:
                marks = [PRIVATE_MARK] * private + [BODY_MARK] * (part != "".join(src[a - 1:b]))
                mark = " (%s)" % "; ".join(marks) if marks else ""
                out.append("<!-- stage_surface: %s @ %s lines %d-%d of %d%s -->\n" % (path, ref, a, b, len(src), mark))
                out.append(part)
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


def part_of(src: list[str], spans: list[tuple[int, int, str]], a: int, b: int) -> str:
    """Lines a..b of `src` with the bodies of `spans` elided."""
    lo = len("".join(src[:a - 1]))
    return elided("".join(src), spans, lo, lo + len("".join(src[a - 1:b])))


def _expected(src: list[str], meta: dict) -> list[str] | None:
    """The lines a staged part must hold: the source's bytes, or for a part marked so the source with
    its bodies elided. None when the source cannot be read that way."""
    a, b = int(meta["a"]), int(meta["b"])
    if BODY_MARK not in (meta.get("mark") or ""):
        return [l.rstrip("\n") for l in src[a - 1:b]]
    try:
        part = part_of(src, body_spans("".join(src), meta["path"]), a, b)
    except Unreadable:
        return None
    return [l.rstrip("\n") for l in part.splitlines(keepends=True)]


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
        elif _expected(src, meta) != [l.rstrip("\n") for l in body]:
            bad.append("%s: %s lines %d-%d differ from the source (%d staged, %d expected)"
                       % (file, meta["path"], a, b, len(body), len(_expected(src, meta) or [])))
        elif not balanced(body, meta["path"]):
            bad.append("%s: %s lines %d-%d end mid-item (unbalanced brackets); widen the range"
                       % (file, meta["path"], a, b))
    return bad


# (label, file name, type, source, shape words that stay); every `SECRET` is inside a body or a computed value
BODY_CASES = [
    ("rs trait default", "a.rs", "T", "pub trait T {\n    fn f(&self) -> u32 { self.x * SECRET }\n}\n", ["fn f(&self) -> u32"]),
    ("rs brace on the next line", "b.rs", "T",
     "pub trait T {\n    fn f<X>(&self) -> u32\n    where\n        X: Copy,\n    {\n        SECRET\n    }\n    fn g(&self);\n}\n",
     ["X: Copy", "fn g(&self);"]),
    ("rs braces in strings", "c.rs", "T",
     "pub trait T {\n    fn f<'a>(&self, s: &'a str) { let c = '{'; let s = \"}\"; /* } */ SECRET }\n    fn g(&self) -> u8;\n}\n",
     ["s: &'a str", "fn g(&self) -> u8;"]),
    ("rs trait consts and macro", "d.rs", "T",
     "pub trait T {\n    type Item: Iterator<Item = u8>;\n    const X: fn() -> u32 = || SECRET;\n    const Y: u32 = SECRET + 1;\n"
     "    const Z: u32 = 4;\n    forward! { fn f() { SECRET } }\n}\n",
     ["type Item: Iterator<Item = u8>;", "const Y: u32 = ...;", "const Z: u32 = 4;"]),
    ("rs struct shape", "e.rs", "S", "pub enum S {\n    A { x: u8 },\n    B(u32),\n}\nfn f() { SECRET }\n",
     ["A { x: u8 }", "B(u32)"]),
    ("cs interface", "a.cs", "I",
     "public interface I\n{\n    int F() { return SECRET; }\n    int G()\n    {\n        return SECRET;\n    }\n    int H => SECRET;\n"
     "    int P { get { return SECRET; } set => SECRET = value; }\n    int K() => SECRET;\n    int Q { get; set; }\n"
     "    static bool operator ==(I a, I b) => SECRET;\n}\n",
     ["int F()", "int Q { get; set; }", "int P"]),
    ("cs class", "b.cs", "C",
     "public class C\n{\n    public void F<T>() where T : class\n    {\n        SECRET();\n    }\n    public C(int x) : base(x) { SECRET(); }\n"
     "    private Func<int> f = () => SECRET;\n    public int N { get; } = SECRET;\n    public const int M = 3;\n"
     "    public class Inner { public int Id; int Z() { return SECRET; } }\n}\n",
     ["F<T>() where T : class", "const int M = 3;", "public int Id;", "{ get; }"]),
    ("java", "a.java", "C",
     "public class C {\n    @Override\n    public void f() throws Exception {\n        SECRET();\n    }\n    static { SECRET(); }\n"
     "    enum E { A { int g() { return SECRET; } } }\n    Runnable r = new Runnable() { public void run() { SECRET(); } };\n}\n",
     ["public void f() throws Exception", "enum E"]),
    ("go type before funcs", "a.go", "ID", "type ID string\n\nfunc (i ID) F() string {\n    return SECRET\n}\n", ["type ID string"]),
    ("kt declaration without braces", "a.kt", "A", "data class A(val x: Int)\n\nfun f() = SECRET\nfun g(): Int {\n    return SECRET\n}\n",
     ["data class A(val x: Int)"]),
    ("kt members", "b.kt", "A",
     "class A {\n    fun f(): Int = SECRET\n    val x: Int get() = SECRET\n    init { SECRET() }\n"
     "    fun g(a: Int) = when (a) {\n        1 -> SECRET\n        else -> SECRET\n    }\n    val y =\n        SECRET\n"
     "    fun h(): Int\n}\n",
     ["fun f(): Int", "fun h(): Int"]),
    ("swift", "a.swift", "A",
     "struct A {\n    var x: Int { SECRET }\n    func f() -> Int\n    {\n        SECRET\n    }\n    static func < (a: A, b: A) -> Bool { SECRET }\n"
     "    var y = SECRET()\n    var z: Int { get set }\n}\n",
     ["func f() -> Int", "{ get set }"]),
    ("scala", "a.scala", "A",
     "trait A {\n  def f: Int = SECRET\n  def g(x: Int) = x match\n    case 1 => SECRET\n  def h =\n    val y = SECRET\n    y\n  def k: Int => Int\n}\n",
     ["def f: Int", "def k: Int => Int"]),
    ("fs", "a.fs", "A", "type A() =\n    let z = SECRET\n    member this.F() = SECRET\n    member this.G() =\n        SECRET\n    abstract H: int -> int\n",
     ["member this.F()", "abstract H: int -> int"]),
    ("py methods", "a.py", "A",
     "class A:\n    x: int = SECRET()\n    f = lambda s: SECRET\n    n: int = 3\n\n    @property\n    def p(self): return SECRET\n\n"
     "    async def q(\n        self,\n    ) -> int:\n        \"\"\"Doc.\"\"\"\n        # SECRET\n        return SECRET\n\n"
     "    class N:\n        def g(self, k=lambda: SECRET):\n            return SECRET\n\n    if True:\n        def r(self):\n            return SECRET\n",
     ["n: int = 3", "def p(self)", "Doc.", "class N:", "def r(self)"]),
    ("py multiline bases", "b.py", "A", "class A(\n    B,\n):\n    def f(self) -> int:\n        return SECRET\n", ["B,", "def f(self) -> int:"]),
    ("py trailing comment", "c.py", "A", "class A(B):  # c\n    def f(self):\n        return SECRET\n", ["def f(self)"]),
]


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
        # --- no member body reaches a blind author, in a view or a staged `PATH#Type` part ---
        for label, rel, name, src, keep in BODY_CASES:
            seen = "".join(body_free(src, rel, name))
            ok("%s: no body" % label, "SECRET" not in seen, seen)
            ok("%s: the shape stays" % label, all(k in seen for k in keep), seen)
            with open(os.path.join(tmp, rel), "w") as fh:
                fh.write(src)
            git("add", rel)
            git("commit", "-qm", "b")
            part = stage(tmp, "HEAD", "body", ["%s#%s" % (rel, name)])
            text = open(part).read()
            ok("%s: no body staged" % label, "SECRET" not in text, text)
            ok("%s: the staged part checks clean" % label, check(tmp, part) == [], check(tmp, part))
        with open(os.path.join(tmp, "dep.cs"), "w") as fh:
            fh.write("public class UsesIt { SeenShape Get() { return new HiddenShape().X; } }\npublic record SeenShape(int A);\n"
                     "public record HiddenShape(int X);\n")
        git("add", "dep.cs")
        git("commit", "-qm", "dep")
        dep = open(stage(tmp, "HEAD", "dep", ["dep.cs#UsesIt"])).read()
        ok("a type only a body names is not reached", "record SeenShape" in dep and "record HiddenShape" not in dep, dep)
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
        # --- #929 review: no body reaches the blind author, ranges from the parser, cross-file shapes ---
        head = "export type D = z.infer<typeof shape>\n"

        def closure(fs: dict, root: tuple) -> tuple[str, str]:
            missing: list[str] = []
            try:
                got = private_closure([root], lambda rel: fs.get(rel, ""), unresolved=missing)
            except TypeError:
                got = private_closure([root], lambda rel: fs.get(rel, ""))
            return "\n".join(n[4] for n in got), "\n".join(missing)

        def one(src: str, name: str = "D") -> str:
            return closure({"a.ts": src}, ("a.ts", name))[0]

        got = one("const LIMIT = 5\nconst inner = memo(async (x: number) => {\n  return x * LIMIT + 42 // SECRET\n})\n"
                  "export const svc = {\n  run: (x: number) => inner(x),\n  raw: inner,\n}\n", "svc")
        ok("#929: a wrapped function keeps no body", "memo(async (x: number) => { ... })" in got and "SECRET" not in got
           and "* LIMIT" not in got and "=> inner(x)" not in got, got)
        got = one("const helper: H = async function (x) {\n  return x * 42 // SECRET\n}\nexport type D = typeof helper\n")
        ok("#929: an annotated function expression keeps no body", "async function (x) { ... }" in got and "SECRET" not in got, got)
        got = one("class Impl {\n  run(x: number): number {\n    return x * 42 // SECRET\n  }\n  get size(): { n: number } {\n"
                  "    return SECRET\n  }\n  map = (v: string): string => v + SECRET\n}\nexport type D = InstanceType<typeof Impl>\n")
        ok("#929: class methods, getters and arrow fields keep no body",
           "run(x: number): number { ... }" in got and "get size(): { n: number } { ... }" in got and "SECRET" not in got, got)
        got = one("const pick = <T,>(a: T): T => wrap<T, string>(a, SECRET)\nconst q = `${[1].map((v) => SECRET)}`\n"
                  "export type D = [typeof pick, typeof q]\n")
        ok("#929: expression bodies and template arrows are elided", "SECRET" not in got and "const pick" in got, got)
        got = one("const cb: (a: A) => Out = make()\nconst use = (f: (b: B) => Res, n = () => SECRET): void => {}\n"
                  "export type D = [typeof cb, typeof use]\n")
        ok("#929: a function type in an annotation stays", "(a: A) => Out" in got and "(b: B) => Res" in got and "SECRET" not in got, got)
        got = one("const shape = z.literal(\"{\")\n\napp.listen(3000, () => {\n  secret()\n})\n\n" + head)
        ok("#929: a semicolon-less const stops at its end", "z.literal" in got and "secret" not in got, got)
        got = one("const shape = z.object({\n  // closes })\n  b: z.number(),\n})\n" + head)
        ok("#929: a bracket in a comment does not end the const", "b: z.number()" in got, got)
        got = one("const shape = { a: 1 }\n  satisfies Cfg\ntype Cfg = { a: number }\nexport type D = typeof shape\n")
        ok("#929: a `satisfies` line is kept and followed", "satisfies Cfg" in got and "type Cfg" in got, got)
        got = one("/*\nconst shape = OLD\n*/\nconst shape = z.object({x: z.number()})\n" + head)
        ok("#929: a commented-out declaration stays out", "x: z.number" in got and "OLD" not in got, got)
        got = one("type Hidden = {h: 1}\ntype Other = {o: 1}\nexport type D<T> = T extends string ? Hidden : Other\n")
        ok("#929: the true branch of a conditional type is followed", "type Hidden" in got and "type Other" in got, got)
        shape_d = "const shape = z.object({x: z.number()})\n" + head
        use = "import { D } from \"./index\"\nexport interface R { d: D }\n"
        for label, barrel in (("star", "export * from \"./d\"\n"), ("named", "export { D } from \"./d\"\n"),
                              ("import-then-export", "import { D } from \"./d\"\nexport { D }\n")):
            got = closure({"a.ts": use, "index.ts": barrel, "d.ts": shape_d}, ("a.ts", "R"))[0]
            ok("#929: a %s barrel is followed" % label, "const shape" in got, got)
        got = closure({"a.ts": "import * as s from \"./s\"\nexport type D = z.infer<typeof s.shape>\n",
                       "s.ts": "const inner = z.number()\nexport const shape = z.object({inner})\n"}, ("a.ts", "D"))[0]
        ok("#929: a namespace import is followed", "const inner" in got and "const shape" in got, got)
        got = closure({"a.ts": "import shape from \"./s\"\nexport type D = z.infer<typeof shape>\n",
                       "s.ts": "const shape = z.object({x: z.number()})\nexport default shape\n"}, ("a.ts", "D"))[0]
        ok("#929: a default import is followed", "x: z.number" in got, got)
        got, miss = closure({"a.ts": "import { D } from \"@/d\"\nexport interface R { d: D }\n", "d.ts": shape_d}, ("a.ts", "R"))
        ok("#929: an alias import that cannot be followed is reported", "UNRESOLVED: D " in miss, miss)
        got, miss = closure({"a.ts": "import { lib } from \"pkg\"\nexport type D = [typeof lib, typeof nowhere]\n"}, ("a.ts", "D"))
        ok("#929: a `typeof` that cannot be followed is reported", "UNRESOLVED: lib " in miss and "UNRESOLVED: nowhere " in miss, miss)
        got, miss = closure({"a.ts": "import { z } from \"zod\"\nconst shape = z.number()\n" + head}, ("a.ts", "D"))
        ok("#929: a package value used in a schema is not reported", miss == "", miss)
        ok("#929: the signature of an annotated function expression has no body", "SECRET" not in signature_of(
            "export const h: H = async function (x) {\n  return SECRET\n}\n", "h", "ts"))
        for label, src_ in (("a semicolon-less wrapped const", "export const a = memo(function () {\n  SECRET\n})\nexport const b = (x) => x\n"),
                            ("a semicolon-less plain const", "export const a = make()\nexport function z() { SECRET }\nexport const b = (x) => x\n"),
                            ("an arrow default", "export const a = (o = { f: () => SECRET }): void => {}\n")):
            got = signature_of(src_, "a", "ts")
            ok("#929: the signature of %s holds no body" % label, got.startswith("export const a =") and "SECRET" not in got, got)
        review = ("const inner = memo(() => {\n  return SECRET\n})\n\nconst shape = z.object({\n  a: z.string().regex(/\\}\\)/),\n"
                  "  // closes })\n  b: inner,\n})\n\n" + head)
        with open(os.path.join(tmp, "r.ts"), "w") as fh:
            fh.write(review)
        git("add", "r.ts")
        git("commit", "-qm", "r")
        target = stage(tmp, "HEAD", "rev", ["r.ts#D"])
        rs = open(target).read()
        ok("#929: a staged slice holds the whole const and each function it reaches, with no body",
           "b: inner," in rs and "const inner = memo(() => { ... })" in rs and "SECRET" not in rs
           and "%s; %s" % (PRIVATE_MARK, BODY_MARK) in rs, rs)
        ok("#929: that surface checks clean", check(tmp, target) == [], check(tmp, target))
        # --- a TS/JS class that is staged by name holds no body either ---
        klass = ("export interface KeepShape { map: (v: string) => string }\n\n"
                 "/** doc */\nexport class Svc {\n  static { SECRET() }\n  constructor(private readonly n: number) {\n"
                 "    SECRET()\n  }\n  run<T>(x: T): { n: number } {\n    return new Hidden.Thing(SECRET)\n  }\n"
                 "  get size(): number {\n    return SECRET\n  }\n  set size(v: number) { SECRET(v) }\n"
                 "  map = (v: string): string => v + SECRET\n  old = function () { return SECRET }\n"
                 "  keep: KeepShape\n}\n\n"
                 "export namespace N {\n  export type F = () => Out\n  export function g() { return SECRET }\n}\n\n"
                 "export interface Both { a: number }\nexport class Both { f() { return SECRET } }\n")
        for ext in ("ts", "js"):
            with open(os.path.join(tmp, "k." + ext), "w") as fh:
                fh.write(klass)
            git("add", "k." + ext)
            git("commit", "-qm", "k")
            target = stage(tmp, "HEAD", "klass", ["k.%s#Svc,N,Both" % ext])
            ks = open(target).read()
            ok("a named .%s class is staged with no body" % ext, "SECRET" not in ks and BODY_MARK in ks, ks)
            ok("a named .%s class keeps its members" % ext,
               all(k in ks for k in ("constructor(private readonly n: number) { ... }", "run<T>(x: T): { n: number } { ... }",
                                     "get size(): number { ... }", "map = (v: string): string => { ... }", "keep: KeepShape",
                                     "/** doc */", "map: (v: string) => string", "type F = () => Out")), ks)
            ok("a .%s surface with elided bodies checks clean" % ext, check(tmp, target) == [], check(tmp, target))
            with open(target, "w") as fh:
                fh.write(ks.replace("keep: KeepShape", "keep: Other"))
            ok("a doctored .%s elided surface is reported" % ext, any("differ" in b for b in check(tmp, target)), check(tmp, target))
        # --- class fields: a computed value is elided, a literal and a function type stay ---
        fields = ("export abstract class F {\n  n = compute(SECRET)\n  static m = new Map<string, () => void>([[SECRET, 1]]);\n"
                  "  o = { run: SECRET }\n  t = `a${SECRET}`\n  u: Out = wrap(() => SECRET, 2)\n"
                  "  one = 1\n  neg = -2.5;\n  s = \"text\"\n  b = false\n  z = null\n  e = [\"a\", \"b\"] as const\n"
                  "  c = { a: 1, 'b': [true] } as const\n  k = \"x\" as const\n"
                  "  cb: () => void;\n  handler?: (e: E) => Promise<void>\n  [key: string]: unknown;\n"
                  "  both: (x: X) => Y = (x) => SECRET\n  lazy: () => Z = make(SECRET)\n"
                  "  constructor(private readonly on?: (e: E) => Promise<void>, d: () => D = () => SECRET) { SECRET }\n"
                  "  abstract sub(f: (v: V) => void): () => void;\n  declared(g: () => G): void\n  over(h: () => H);\n"
                  "  ret(): () => R { return SECRET }\n}\n"
                  "export const Anon = class { q = compute(SECRET) }\n")
        with open(os.path.join(tmp, "f.ts"), "w") as fh:
            fh.write(fields)
        git("add", "f.ts")
        git("commit", "-qm", "f")
        target = stage(tmp, "HEAD", "fields", ["f.ts#F,Anon"])
        ts_fields = open(target).read()
        ok("a computed class field value is elided", "SECRET" not in ts_fields
           and all(k in ts_fields for k in ("n = ...", "static m = ...;", "o = ...", "t = ...", "u: Out = ...", "lazy: () => Z = ...",
                                            "class { q = ... }")), ts_fields)
        ok("a literal class field value stays",
           all(k in ts_fields for k in ("one = 1", "neg = -2.5;", 's = "text"', "b = false", "z = null",
                                        'e = ["a", "b"] as const', "c = { a: 1, 'b': [true] } as const", 'k = "x" as const')), ts_fields)
        ok("a function type on a field or a parameter stays",
           all(k in ts_fields for k in ("cb: () => void;", "handler?: (e: E) => Promise<void>\n", "[key: string]: unknown;",
                                        "both: (x: X) => Y = (x) => { ... }", "on?: (e: E) => Promise<void>, d: () => D = () => { ... }",
                                        "sub(f: (v: V) => void): () => void;", "declared(g: () => G): void",
                                        "over(h: () => H);", "ret(): () => R { ... }")), ts_fields)
        ok("a surface with elided field values checks clean", check(tmp, target) == [], check(tmp, target))
        got = elide_bodies("class M extends mix(Base, { a: 1 }) {\n  n = SECRET\n  keep: () => void\n  run() { SECRET }\n}")
        ok("the body of a class after a call in its `extends` is no function body",
           got == "class M extends mix(Base, { a: 1 }) {\n  n = ...\n  keep: () => void\n  run() { ... }\n}", got)
        got = elide_bodies("function f() {\n  class L { x = SECRET; run() { SECRET } }\n  return new L()\n}\nconst after = 12345")
        ok("a class inside a function body goes with the body", got == "function f() { ... }\nconst after = 12345", got)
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
        # --- #929: inline `type` modifiers, and comments in an import list ---
        for label, src, want in (
                ("`import { type X, Y as Z }`", "import { type X, Y as Z } from './m'", ["X", "Y"]),
                ("`import type { X }`", "import type { X } from './m'", ["X"]),
                ("`export { type X } from`", "export { type X } from './m'", ["X"]),
                ("`export type { X } from`", "export type { X } from './m'", ["X"]),
                ("`import D, { type Y }`", "import D, { type Y } from './m'", ["Y"]),
                ("a comment in the list", "import {\n  // it's; one\n  type X, /* c */ Y,\n} from './m'", ["X", "Y"]),
                ("an export named `type`", "import { type as T } from './m'", ["type"])):
            mod = ts_module(src)
            read_by_module = sorted(orig for spec, orig in list(mod["imports"].values()) + list(mod["reexports"].values())
                                    if spec == "./m" and orig != "default")
            ok("#929: ts_module reads %s" % label, read_by_module == sorted(want), mod)
            ok("#929: imported_names reads %s" % label, imported_names(src, "ts") == [("./m", want)], imported_names(src, "ts"))
        # --- #929: tsconfig `paths` and `baseUrl` ---
        def where(fs: dict, spec: str, frm: str = "src/a.ts") -> str | None:
            hit = resolve_module(spec, "ts", frm, lambda rel: fs.get(rel, ""))
            return hit[0] if hit else None

        body = "export const x = 1\n"
        fs = {"tsconfig.json": '{\n  // a comment\n  "compilerOptions": {\n    /* block */\n    "paths": {\n'
                               '      "@/*": ["./src/*"],\n      "@/lib/*": ["./missing/*", "./lib/*"],\n'
                               '      "exact": ["./src/one"],\n      "s": ["./src//*not-a-comment*/"],\n    },\n  },\n}\n',
              "src/foo.ts": body, "lib/x.tsx": body, "src/one.ts": body, "src/dir/index.ts": body, "src/lib/x.ts": body}
        ok("#929: a paths alias resolves, JSONC read", where(fs, "@/foo") == "src/foo.ts", where(fs, "@/foo"))
        ok("#929: the longest prefix wins and targets are tried in order", where(fs, "@/lib/x") == "lib/x.tsx", where(fs, "@/lib/x"))
        ok("#929: an exact key resolves", where(fs, "exact") == "src/one.ts", where(fs, "exact"))
        ok("#929: an alias to a directory takes its index", where(fs, "@/dir") == "src/dir/index.ts", where(fs, "@/dir"))
        ok("#929: an alias with no file does not resolve", where(fs, "@/nope") is None)
        ok("#929: without baseUrl a bare specifier is a package", where(fs, "src/foo") is None)
        fs = {"tsconfig.base.json": '{"compilerOptions": {"baseUrl": "./src", "paths": {"~/*": ["*"]}}}',
              "app/tsconfig.json": '{"extends": ["pkg/tsconfig", "../tsconfig.base"]}',
              "src/foo.ts": body, "app/other/foo.ts": body}
        ok("#929: extends is followed from its own directory, a package one skipped",
           where(fs, "~/foo", "app/a.ts") == "src/foo.ts", where(fs, "~/foo", "app/a.ts"))
        ok("#929: a bare specifier resolves from baseUrl", where(fs, "foo", "app/a.ts") == "src/foo.ts", where(fs, "foo", "app/a.ts"))
        fs["app/tsconfig.json"] = '{"extends": "../tsconfig.base.json", "compilerOptions": {"paths": {"~/*": ["../app/other/*"]}}}'
        ok("#929: paths of a child resolve from an inherited baseUrl",
           where(fs, "~/foo", "app/a.ts") == "app/other/foo.ts", where(fs, "~/foo", "app/a.ts"))
        fs = {"tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./wrong/*"]}}}',
              "app/jsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./*"]}}}', "app/foo.js": body}
        ok("#929: the nearest config wins, jsconfig.json included",
           where(fs, "@/foo", "app/deep/a.js") == "app/foo.js", where(fs, "@/foo", "app/deep/a.js"))
        fs = {"base/t.json": '{"compilerOptions": {"paths": {"@/*": ["${configDir}/src/*"]}}}',
              "app/tsconfig.json": '{"extends": "../base/t.json"}', "app/src/foo.ts": body}
        ok("#929: `${configDir}` is the directory of the config that extends",
           where(fs, "@/foo", "app/a.ts") == "app/src/foo.ts", where(fs, "@/foo", "app/a.ts"))
        for label, config in (("broken", "{ nope"), ("circular", '{"extends": "./tsconfig.json"}'),
                              ("oddly shaped", '{"extends": 3, "compilerOptions": {"paths": {"@/*": "x"}, "baseUrl": 1}}')):
            ok("#929: a %s config resolves no alias and does not crash" % label, where({"tsconfig.json": config}, "@/foo") is None)
        config = {"tsconfig.json": '{"compilerOptions": {"paths": {"@app/*": ["./src/*"], "@/*": ["./src/*"]}}}'}
        got, miss = closure(dict(config, **{"a.ts": "import { D } from \"@app/d\"\nexport interface R { d: D }\n",
                                            "src/d.ts": shape_d}), ("a.ts", "R"))
        ok("#929: a resolved alias is followed and not reported", "const shape" in got and miss == "", (got, miss))
        for spec in ("@app/gone", "@/gone"):
            got, miss = closure(dict(config, **{"a.ts": "import { D } from \"%s\"\nexport interface R { d: D }\n" % spec}), ("a.ts", "R"))
            ok("#929: %s with no file is reported" % spec, "UNRESOLVED: D " in miss, miss)
        # --- #929: solution-style configs, `include` / `files`, and every TS extension ---
        def paths_to(folder: str, **extra) -> str:
            return json.dumps(dict({"compilerOptions": {"paths": {"@/*": ["./%s/*" % folder]}}}, **extra))

        tree = {"web/foo.ts": body, "node/foo.ts": body, "any/foo.ts": body}
        fs = dict(tree, **{"tsconfig.json": '{"files": [], "references": [{"path": "./tsconfig.node.json"}, {"path": "./app"}]}',
                           "tsconfig.node.json": paths_to("node", include=["vite.config.ts", "tools/**/*.ts"]),
                           "app/tsconfig.json": paths_to("../web", include=["../src"])})
        for frm, want in (("src/deep/a.ts", "web/foo.ts"), ("vite.config.ts", "node/foo.ts"), ("tools/a/b.ts", "node/foo.ts"),
                          ("tools/b.ts", "node/foo.ts"), ("other/a.ts", "node/foo.ts")):
            ok("#929: a solution config gives %s the referenced project that covers it" % frm,
               where(fs, "@/foo", frm) == want, where(fs, "@/foo", frm))
        fs["tsconfig.node.json"] = '{"include": ["vite.config.ts"]}'
        ok("#929: with no covering project each referenced `paths` is tried", where(fs, "@/foo", "other/a.ts") == "web/foo.ts",
           where(fs, "@/foo", "other/a.ts"))
        fs = dict(tree, **{"tsconfig.json": paths_to("any"), "app/tsconfig.json": paths_to("../web", files=["main.ts"])})
        ok("#929: a listed file takes its config", where(fs, "@/foo", "app/main.ts") == "web/foo.ts", where(fs, "@/foo", "app/main.ts"))
        ok("#929: a config that does not cover the file gives way to one that does",
           where(fs, "@/foo", "app/x.ts") == "any/foo.ts", where(fs, "@/foo", "app/x.ts"))
        fs["tsconfig.json"] = paths_to("any", include=["lib"])
        ok("#929: with no covering config the nearest one applies", where(fs, "@/foo", "app/x.ts") == "web/foo.ts",
           where(fs, "@/foo", "app/x.ts"))
        fs = dict(tree, **{"tsconfig.json": paths_to("any"),
                           "app/tsconfig.json": paths_to("../web", include=["**/*"], exclude=["**/*.test.ts"])})
        ok("#929: an excluded file is not covered", where(fs, "@/foo", "app/a.test.ts") == "any/foo.ts",
           where(fs, "@/foo", "app/a.test.ts"))
        fs = dict(tree, **{"tsconfig.json": '{"extends": "@org/cfg"}',
                           "node_modules/@org/cfg/tsconfig.json": paths_to("../../../any")})
        ok("#929: a package `extends` is read when the repository holds it", where(fs, "@/foo") == "any/foo.ts", where(fs, "@/foo"))
        for name, spec in (("m.mts", "./m"), ("m.cts", "./m"), ("m.d.ts", "./m"), ("m.d.mts", "./m"), ("m.d.cts", "./m"),
                           ("m/index.mts", "./m"), ("m/index.d.ts", "./m"), ("m.ts", "./m.js"), ("m.d.ts", "./m.js"),
                           ("m.mts", "./m.mjs"), ("m.cts", "./m.cjs"), ("m.d.cts", "./m.cjs"), ("m.tsx", "./m.jsx")):
            fs = {"src/" + name: body, "tsconfig.json": paths_to("src")}
            for how, wanted in (("relative", spec), ("alias", "@/" + spec[2:])):
                ok("#929: %s %s finds %s" % (how, wanted, name), where(fs, spec if how == "relative" else wanted) == "src/" + name)
        ok("#929: `./m.js` takes the TypeScript source over the emitted file",
           where({"src/m.js": body, "src/m.ts": body}, "./m.js") == "src/m.ts")
        ok("#929: `./m` takes a declaration file over a JavaScript one",
           where({"src/m.js": body, "src/m.d.ts": body}, "./m") == "src/m.d.ts")
        got, miss = closure({"a.ts": "import { D } from \"./d.mjs\"\nexport interface R { d: D }\n", "d.mts": shape_d}, ("a.ts", "R"))
        ok("#929: a `.mts` module is read", "const shape" in got and miss == "", (got, miss))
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
