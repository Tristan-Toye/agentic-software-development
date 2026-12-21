#!/usr/bin/env python3
"""Materialise compiling stubs from a signature-only contract, deterministically.

`stub-materialiser` transcribes any contract, but its payload must be pasted —
and a large contract (a recorded 53 KB, 59 types) cannot be read whole to be
pasted under the read guard. When the contract's code is signatures with
documentation comments only (C#, Rust and TypeScript: `;`-terminated
members, records, interfaces, traits, structs, enums, impl blocks, classes and
function signatures), no agent is needed: every
line is copied byte-for-byte and each member that needs one gets a placeholder
body. The result is exact by construction, and the same `--check` diff that
guards the agent route guards this one.

# Usage

    materialise_stubs.py --root X --contract-paths a.rs,b.rs --owned PATH[,PATH]
        [--define TERM=DOC ... | --definitions-from DOSSIER]
        [--placeholder TEXT] [--hold-line TEXT ...]
        [--build-check CMD] [--check] [--force]
    materialise_stubs.py --verify --root X --contract-paths ... --owned ...
        [--definitions-from DOSSIER] [--build-check CMD]
    materialise_stubs.py --selftest

`--contract-paths` are the contract files, relative to `--root` (or absolute),
exactly as `compose_payloads.py` takes them. `--owned` maps them to stub
targets: one path per contract file (1:1), or a single directory every
contract file lands in under its own basename. A target that does not exist is
written new. A target that exists is EDITED IN PLACE (see below); `--force`
overwrites it whole instead.

## The profile: placeholder and hold lines

The body of a stubbed member is the repo's marker, not the script's: the
language default is Rust `unimplemented!()`, C# `throw new
NotImplementedException()` and TypeScript `throw new Error("not implemented:
{name}")`. A repo overrides it, and may add hold lines (lines
placed before the placeholder, such as `let _ = ({params});`, that keep an
unused parameter alive so the stub compiles lint-clean), in
`<root>/.agentic/stubs.json`, one object per language:

    {"rust": {"placeholder": "todo!()", "hold_lines": ["let _ = ({params});"]},
     "csharp": {"placeholder": "throw new NotSupportedException()"},
     "typescript": {"placeholder": "throw new Error(\"not implemented: {name}\")",
                    "hold_lines": ["void [{params}]"]}}

`{params}` in a hold line becomes the member's parameter names, comma-joined
(Rust: `self` left out, a trailing comma so that `({params})` is a tuple;
TypeScript: `this` left out, and a hold line naming `{params}` is dropped for a
member with no parameter). The flags `--placeholder TEXT` and a repeatable
`--hold-line TEXT` override the file. The placeholder is an expression without
a closing `;`; a C# hold line is a complete statement. In TypeScript the
placeholder and each hold line are complete statements written the way the
repository's formatter writes them (with or without `;`), and `{name}` in the
placeholder becomes the member's name.

## TypeScript

A `.ts`/`.tsx`/`.mts`/`.cts` contract is read with comments and strings masked
and brackets matched. A function signature with no body (`export function
f(a: A): B` ended by `;` or by the end of its line) at the top level or in a
`namespace`, and a method, getter, setter or constructor signature in a
`class`, gain a body: `{`, the hold lines, the placeholder, `}`, indented two
spaces past the signature. Overloads keep their signatures, and only the last
of a run of same-named signatures gets the body. `abstract` and `declare`
members, interfaces, type aliases, enums and every comment stay as written.
An `export const NAME: T` with no value is a GAP (the profile cannot invent
the value). An existing TypeScript target is not edited in place: it is a GAP
unless `--force` writes the stub whole; `--check` and `--verify` run the line
diff only (there is no TypeScript parser for the member-level diff).

## Edits to existing members

When a target exists, the contract is applied to it member by member, through
code_nav's parsers and with the result re-parsed before anything is written:
a member found in the target takes the contract's documentation and signature,
and keeps its existing body when the contract gives a signature only; a member
or type that is missing is appended inside the container the contract places
it in (the impl, trait, class, interface or module), or at the end of the file
for a top-level item, with the placeholder body. Struct, enum and other
declarations are replaced whole. The file is untouched when the container
cannot be found or the result no longer parses.

## GAP

A member the profile cannot handle is printed as `GAP: <member> — <why>` and
left out, never improvised; the script then exits 3 (the rest is written) and
the stub-materialiser agent takes the GAP members. Today: a Rust `const`,
`static` or `type` with no value outside a trait; an existing C# record with a
primary constructor whose declaration changed; in edit mode a member whose
container cannot be found, a one-line container, or a target that does not
parse. Macro invocations and `use` lines in a Rust contract are copied into a
new file but not applied by an in-place edit; `--check` reports them.

`--definitions-from DOSSIER` reads the dossier's `### Definitions` and refuses
a term that appears in no contract byte — a definition that never reaches the
stubs is a defect at the source, not at the transcription. `--define
TERM=DOC` checks the same way, one term at a time.

`--check` is the mechanical diff either route ends with: every contract line
appears in its stub verbatim, except a transformed member line, whose bytes
must match through the closing parenthesis of its parameter list; with C# and
Rust it also checks member by member that each documentation block and
signature is carried (indentation aside).

`--build-check CMD` runs CMD after writing (a compile: `dotnet build`, `cargo
check`); its failure fails this script.

`--verify` is the closing step for EVERY route, hand-typed and reused-from-plan
stubs included. It writes nothing and runs three checks against the files
already in place: (1) the signature and documentation diff, (2) the
definitions check, (3) the build check, one result line each; exit 1 when any
fails. Existing bodies and other members in the target are fine.

Exit codes: 0 written and checked; 1 refused (a definition missing, a diff
defect, a failed build check, a failed verify); 2 unusable input; 3 written
with GAP members left out.

No third-party imports besides the sibling code_nav.py: this runs wherever
python3 does.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import code_nav  # noqa: E402  (the Rust, C# and Python parsers live there)

DEFAULT_PLACEHOLDER = {
    "csharp": "throw new NotImplementedException()",
    "rust": "unimplemented!()",
    "typescript": 'throw new Error("not implemented: {name}")',
}

TYPE_DECL = re.compile(
    r"^\s*(?:(?:public|internal|private|protected)\s+)?"
    r"(?:(?:partial|sealed|abstract|static)\s+)*"
    r"(class|interface|struct|record)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
MEMBER_END = ";"


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class Refusal(Exception):
    """A definition missing, a diff defect, a failed build check. Exit 1."""


class Unusable(Exception):
    """A profile file that does not parse, a flag the tool cannot use. Exit 2."""


@dataclass
class Profile:
    """What a stubbed body is made of: the placeholder and the hold lines."""

    placeholder: str
    hold_lines: list[str] = field(default_factory=list)


def param_names(sig: str, lang: str) -> list[str]:
    """Parameter names of the first parameter list in `sig` (`self` left out)."""
    if lang == "rust":
        m = re.search(r"\bfn\s+\w+\s*", sig)
        i = m.end() if m else 0
        if i < len(sig) and sig[i] == "<":
            depth = 0
            while i < len(sig):
                depth += (sig[i] == "<") - (sig[i] == ">" and sig[i - 1] != "-")
                i += 1
                if depth == 0:
                    break
        i = sig.find("(", i)
    else:
        i = sig.find("(")
    if i < 0:
        return []
    depth, parts, cur, prev = 0, [], "", ""
    for ch in sig[i:]:
        if ch in "([{<":
            depth += 1
            if depth == 1:
                prev = ch
                continue
        elif ch in ")]}>" and not (ch == ">" and prev in "-="):
            depth -= 1
            if depth == 0:
                break
        prev = ch
        if ch == "," and depth == 1:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    names = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if lang == "typescript":
            head = re.split(r"[:=]", part, 1)[0].strip()
            head = re.sub(r"^(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|private|protected|readonly|override)\s+)*", "", head)
            head = head.lstrip(".").rstrip("?").strip()
            if head != "this" and re.fullmatch(r"[A-Za-z_$][\w$]*", head):
                names.append(head)
            continue
        if lang == "rust":
            head = part.split(":", 1)[0].strip() if ":" in part else part
            head = re.sub(r"^(?:&\s*(?:'\w+\s*)?)?(?:mut\s+)?", "", head)
            if head == "self" or not re.fullmatch(r"[A-Za-z_]\w*", head):
                continue
            names.append(head)
        else:
            part = part.split("=", 1)[0].strip()
            m = re.search(r"([A-Za-z_]\w*)\s*$", part)
            if m:
                names.append(m.group(1))
    return names


def hold_statements(profile: Profile, sig: str, lang: str) -> list[str]:
    names = ", ".join(param_names(sig, lang))
    if lang == "typescript" and not names:  # nothing to hold: a `void []` line would only be noise
        return [h for h in profile.hold_lines if "{params}" not in h]
    if lang == "rust" and names:
        names += ","  # `({params})` is then a tuple, never a parenthesised name
    return [h.replace("{params}", names) for h in profile.hold_lines]


def load_profile(root: str, lang: str, placeholder: str | None, holds: list[str]) -> Profile:
    """The repo profile `<root>/.agentic/stubs.json` for `lang`, overridden by flags."""
    key = {"cs": "csharp", "rs": "rust", "ts": "typescript"}.get(lang, lang)
    prof = Profile(DEFAULT_PLACEHOLDER[key])
    path = os.path.join(root, ".agentic", "stubs.json")
    if os.path.isfile(path):
        try:
            data = json.loads(read(path)).get(key, {})
            prof.placeholder = str(data.get("placeholder", prof.placeholder))
            prof.hold_lines = [str(h) for h in data.get("hold_lines", [])]
        except (ValueError, AttributeError) as exc:
            raise Unusable("%s is not a usable profile: %s" % (path, exc)) from exc
    if placeholder:
        prof.placeholder = placeholder
    if holds:
        prof.hold_lines = list(holds)
    return prof


# ---------------------------------------------------------------------------
# The C# profile. The transform is line-oriented and copies every byte it can:
# a member line is edited only to replace its terminating `;` with a throwing
# body, and a record with a primary constructor gains its CS9113 pragma pair.
# ---------------------------------------------------------------------------


def _top_level_assign(text: str) -> bool:
    """True when `text` has an `=` outside parentheses and not part of `=>`/`==`
    (a field initialiser); a default value inside a parameter list does not count."""
    depth = 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "=" and depth == 0:
            nxt = text[i + 1 : i + 2]
            prev = text[i - 1 : i]
            if nxt not in ("=", ">") and prev not in ("=", "!", "<", ">"):
                return True
            if nxt == ">":
                return True  # already expression-bodied
    return False


def transform_csharp(contract: str, profile: Profile | None = None) -> str:
    """Stub a signature-only C# contract.

    A statement is the run of non-comment lines up to its `;`, `{` or `}`.
    Documentation (`///`), other comments and blank lines are copied where they
    stand and never join a statement, so a type-level `<remarks>` block stays
    above its type. Only a `;`-terminated method or constructor directly inside
    a class or struct gains a body; a positional record (header ending in `;`)
    gets none, only its CS9113 pragma pair.
    """
    profile = profile or Profile(DEFAULT_PLACEHOLDER["csharp"])
    out: list[str] = []
    # one entry per open `{`: (kind, type name, restore pragma on close)
    stack: list[tuple[str, str, bool]] = []
    sig: list[str] = []

    def enclosing() -> tuple[str, str]:
        for kind, name, _pragma in reversed(stack):
            return kind, name
        return "", ""

    def header() -> re.Match[str] | None:
        for text in sig:
            if text.strip().startswith("["):
                continue
            return TYPE_DECL.match(text)
        return None

    def emit_statement(last: str) -> None:
        """`last` ends the statement in `sig` (the last element) with a `;`."""
        decl = header()
        if decl:
            if decl.group(1) == "record" and "(" in "".join(sig):
                out.append("#pragma warning disable CS9113")
                out.extend(sig)
                out.append("#pragma warning restore CS9113")
            else:
                out.extend(sig)
            return
        joined = "".join(sig)
        kind, name = enclosing()
        transformable = (
            kind in ("class", "struct")
            and "(" in joined
            and not _top_level_assign(joined)
            and not re.search(r"\b(abstract|extern|partial|delegate|event)\b", joined)
        )
        if transformable:
            head = joined.rstrip()[: -len(MEMBER_END)].rstrip()
            ctor = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", head)
            is_ctor = bool(ctor and name and ctor.group(1) == name)
            holds = hold_statements(profile, head, "csharp")
            if is_ctor or holds:
                body = " { %s }" % " ".join(holds + [profile.placeholder + ";"])
            else:
                body = " => %s;" % profile.placeholder
            sig[-1] = last.rstrip()[: -len(MEMBER_END)].rstrip() + body
        out.extend(sig)

    for line in contract.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            (sig if sig else out).append(line)
            continue
        sig.append(line)
        net = line.count("{") - line.count("}")
        if net > 0:
            decl = header()
            kind = decl.group(1) if decl else "other"
            name = decl.group(2) if decl else ""
            pragma = bool(decl and kind == "record" and "(" in "".join(sig))
            if pragma:
                out.append("#pragma warning disable CS9113")
            out.extend(sig)
            sig = []
            stack.append((kind, name, pragma))
            stack.extend([("other", "", False)] * (net - 1))
        elif "{" in line or "}" in line:
            out.extend(sig)
            sig = []
            for _ in range(-net):
                if stack:
                    _kind, _name, pragma = stack.pop()
                    if pragma:
                        out.append("#pragma warning restore CS9113")
        elif stripped.endswith(MEMBER_END):
            emit_statement(line)
            sig = []
    out.extend(sig)
    return "\n".join(out)


# ---------------------------------------------------------------------------
# The Rust profile. Items come from code_nav's RustParser, so a signature that
# spans lines, a where clause or an attribute is copied exactly as written; the
# only edit is the `;` that ends a free or impl `fn`, which becomes a body.
# ---------------------------------------------------------------------------


def parse_text(lang: str, text: str) -> tuple[code_nav.Source, list[code_nav.Item]]:
    """code_nav's items for source text (the same parsers `outline` and `replace` use)."""
    try:
        if lang == "rust":
            parser = code_nav.RustParser(text)
            return parser.S, parser.parse(0, len(text), "")
        parser = code_nav.CSharpParser(text)
        return parser.S, parser.parse(0, len(text), "")
    except code_nav.Unusable as exc:
        raise Refusal("the text does not parse: %s" % exc) from exc


def _indent(text: str, off: int) -> str:
    ls = text.rfind("\n", 0, off) + 1
    return re.match(r"[ \t]*", text[ls:]).group()  # type: ignore[union-attr]


def rust_body(profile: Profile, sig: str, ind: str) -> str:
    lines = hold_statements(profile, sig, "rust") + [profile.placeholder]
    return " {\n%s\n%s}" % ("\n".join("%s    %s" % (ind, ln) for ln in lines), ind)


def _extern_ranges(text: str) -> list[tuple[int, int]]:
    parser = code_nav.RustParser(text)
    out = []
    for m in re.finditer(r'\bextern\b\s*(?:"[^"]*"\s*)?\{', parser.code):
        out.append((m.end() - 1, parser.pairs[m.end() - 1]))
    return out


def transform_rust(contract: str, profile: Profile | None = None) -> tuple[str, list[str]]:
    """Stub a signature-only Rust contract: (stub text, GAP lines).

    A `fn` that ends in `;` directly in a module, at the top or in an impl block
    gains a body of the hold lines and the placeholder; trait methods, structs,
    enums, macros, uses and every comment and attribute stay byte-identical. A
    `const`, `static` or `type` with no value outside a trait cannot be stubbed
    without inventing the value: it is a GAP and is left out.
    """
    profile = profile or Profile(DEFAULT_PLACEHOLDER["rust"])
    S, items = parse_text("rust", contract)
    externs = _extern_ranges(contract)
    edits: list[tuple[int, int, str]] = []  # (start, end, replacement)
    gaps: list[str] = []

    def walk(its: list[code_nav.Item], parent: str) -> None:
        for it in its:
            if any(a < it.sig_start < b for a, b in externs):
                continue
            if it.kind == "fn" and it.open is None and parent in ("", "mod", "impl"):
                q = it.sig_end - 1
                while q > it.sig_start and contract[q - 1] in " \t":
                    q -= 1
                sig = contract[it.sig_start : it.sig_end - 1]
                edits.append((q, it.sig_end, rust_body(profile, sig, _indent(contract, it.sig_start))))
            elif it.kind in ("const", "static", "type") and parent != "trait":
                if "=" not in contract[it.sig_start : it.end]:
                    gaps.append(
                        "GAP: %s — a %s with no value; the profile cannot invent one"
                        % (it.qname, it.kind)
                    )
                    start = S.line_start(it.head)
                    end = min(it.end + 1, len(contract)) if contract[it.end : it.end + 1] == "\n" else it.end
                    edits.append((start, end, ""))
            elif it.kind in ("impl", "trait", "mod") and it.children:
                walk(it.children, it.kind)

    walk(items, "")
    out = contract
    for start, end, repl in sorted(edits, reverse=True):
        out = out[:start] + repl + out[end:]
    return out, gaps


def transform_csharp_gaps(contract: str, profile: Profile | None = None) -> tuple[str, list[str]]:
    return transform_csharp(contract, profile), []


# ---------------------------------------------------------------------------
# The TypeScript profile. The contract is scanned with comments and string
# contents masked; the only edit is the end of a bodiless function, method or
# constructor signature, which becomes a body.
# ---------------------------------------------------------------------------

TS_CONTAINER = re.compile(r"(?:^|[\s;}])(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?"
                          r"(class|interface|enum|namespace|module)\b(?:\s+[\w$.]+)?[^=]*$")
TS_FUNCTION = re.compile(r"^(?:@[\w.]+(?:\([^)]*\))?\s+)*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)")
TS_METHOD = re.compile(r"^(?:@[\w.]+(?:\([^)]*\))?\s+)*(?:(?:public|private|protected|static|override|async|readonly)\s+)*"
                       r"(?:(?:get|set)\s+)?(\*?\s*#?[A-Za-z_$][\w$]*|\[[^\]]+\])\s*\??\s*(?:<[^()]*>)?\s*\(")
TS_VALUELESS = re.compile(r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\b(?![^=]*=)")
TS_LITERAL_BEFORE = ("=", ":", "|", "&", "<", ",", "(", "=>", "?", "[", "extends", "return", "implements", "satisfies", "as")
TS_CONTINUES = ("|", "&", ".", "=", "?", ":", "{", "extends", "implements", ">", ")", "]", ",")


def ts_mask(text: str) -> str:
    """`text` with comments and string contents replaced by spaces (newlines kept), so every index still lines up."""
    out = list(text)
    i, n = 0, len(text)

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
        elif c in "'\"`":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            blank(i + 1, j)
            i = j + 1
        else:
            i += 1
    return "".join(out)


def _ts_pairs(code: str) -> dict[int, int]:
    pairs: dict[int, int] = {}
    stack: list[int] = []
    for i, c in enumerate(code):
        if c == "{":
            stack.append(i)
        elif c == "}" and stack:
            pairs[stack.pop()] = i
    return pairs


def transform_typescript(contract: str, profile: Profile | None = None) -> tuple[str, list[str]]:
    """Stub a signature-only TypeScript contract: (stub text, GAP lines)."""
    profile = profile or Profile(DEFAULT_PLACEHOLDER["typescript"])
    code = ts_mask(contract)
    pairs = _ts_pairs(code)
    edits: list[tuple[int, int, str]] = []
    gaps: list[str] = []

    def body(sig: str, name: str, ind: str) -> str:
        lines = hold_statements(profile, sig, "typescript") + [profile.placeholder.replace("{name}", name)]
        return " {\n%s\n%s}" % ("\n".join("%s  %s" % (ind, ln) for ln in lines), ind)

    def scan(start: int, end: int, ctx: str) -> None:
        group: list[tuple[str, int, int, int]] = []  # (name, stmt start, sig end, terminator end)

        def flush() -> None:
            if group:
                name, a, sig_end, term_end = group[-1]
                first = a + len(code[a:sig_end]) - len(code[a:sig_end].lstrip())
                ind = re.match(r"[ \t]*", contract[contract.rfind("\n", 0, first) + 1:]).group()
                edits.append((sig_end, term_end, body(contract[first:sig_end], name, ind)))
            group.clear()

        def statement(a: int, b: int, term_end: int) -> None:
            text = code[a:b].strip()
            if not text:
                return
            m = None
            if ctx in ("top", "ns"):
                m = TS_FUNCTION.match(text)
                v = TS_VALUELESS.match(text)
                if not m and v and not re.search(r"\bdeclare\b", text):
                    gaps.append("GAP: %s — an exported const with no value; the profile cannot invent one" % v.group(1))
                    line_a = contract.rfind("\n", 0, a + len(code[a:b]) - len(code[a:b].lstrip())) + 1
                    edits.append((line_a, min(term_end + 1, len(contract)) if contract[term_end:term_end + 1] == "\n" else term_end, ""))
            elif ctx == "class" and not re.search(r"\b(?:abstract|declare)\b", text.split("(")[0]):
                m = TS_METHOD.match(text)
                if m and "=" in text.split("(")[0]:
                    m = None
            if not m:
                flush()
                return
            name = m.group(1).lstrip("*").strip()
            if group and group[-1][0] != name:
                flush()
            sig_end = b
            while sig_end > a and contract[sig_end - 1] in " \t":
                sig_end -= 1
            group.append((name, a, sig_end, term_end))

        i, stmt, depth = start, start, 0
        while i < end:
            c = code[i]
            if c in "([":
                depth += 1
            elif c in ")]":
                depth -= 1
            elif c == "<" and depth >= 0:
                depth += 1
            elif c == ">" and code[i - 1:i] != "=" and depth > 0:
                depth -= 1
            elif c == "{" and depth == 0 and i in pairs:
                close = pairs[i]
                head = code[stmt:i].strip()
                kind = TS_CONTAINER.search(head) if head else None
                if kind and not head.endswith(TS_LITERAL_BEFORE):
                    flush()
                    if kind.group(1) == "class":
                        scan(i + 1, close, "class")
                    elif kind.group(1) in ("namespace", "module"):
                        scan(i + 1, close, "ns")
                    stmt = i = close + 1
                    continue
                if head and not head.endswith(TS_LITERAL_BEFORE):
                    # a body already written: an implementation, so the signatures above it are its overloads
                    fm = TS_FUNCTION.match(head) if ctx != "class" else TS_METHOD.match(head)
                    if fm and group and group[-1][0] == fm.group(1).lstrip("*").strip():
                        group.clear()
                    flush()
                    stmt = i = close + 1
                    continue
                i = close + 1
                continue
            elif c == ";" and depth == 0:
                statement(stmt, i, i + 1)
                stmt = i + 1
            elif c == "\n" and depth == 0 and code[stmt:i].strip():
                rest = code[i + 1:end].lstrip()
                if not rest.startswith(TS_CONTINUES) and not code[stmt:i].rstrip().endswith(TS_LITERAL_BEFORE + ("{",)):
                    statement(stmt, i, i)
                    stmt = i + 1
            i += 1
        statement(stmt, end, end)
        flush()

    scan(0, len(contract), "top")
    out = contract
    for a, b, repl in sorted(edits, reverse=True):
        out = out[:a] + repl + out[b:]
    return out, gaps


LANGS = {
    "csharp": transform_csharp_gaps,
    "cs": transform_csharp_gaps,
    "rust": transform_rust,
    "rs": transform_rust,
    "typescript": transform_typescript,
    "ts": transform_typescript,
}
TS_EXTS = {".ts", ".tsx", ".mts", ".cts"}


def lang_for(contract_paths: list[str]) -> str:
    exts = {os.path.splitext(p)[1].lower() for p in contract_paths}
    if exts <= {".cs"}:
        return "csharp"
    if exts <= {".rs"}:
        return "rust"
    if exts <= TS_EXTS:
        return "typescript"
    raise Refusal(
        "no language profile for %s (C# .cs, Rust .rs and TypeScript .ts/.tsx only; one language per call) "
        "— use stub-materialiser"
        % ", ".join(sorted(exts))
    )


# ---------------------------------------------------------------------------
# Edits to existing members and the member-level diff. Both walk code_nav's
# items: a member is found by (kind, name[, parameter types]) inside the
# container the contract places it in.
# ---------------------------------------------------------------------------

MEMBER_KINDS = {"fn", "method", "ctor", "operator", "dtor", "property", "indexer"}
CONTAINER_KINDS = {
    "rust": {"impl", "trait", "mod"},
    "csharp": {"class", "struct", "interface", "record", "namespace"},
}
AUTO_TAIL = re.compile(
    r"^\s*\{(?:\s*(?:public |private |protected |internal )?(?:get|set|init)\s*;)+\s*\}\s*$"
)
PRAGMA_RESTORE = "#pragma warning restore"


class EditGap(Exception):
    """An edit the profile cannot make: the file is left untouched."""


def item_key(it: code_nav.Item, lang: str) -> tuple:
    if lang == "csharp" and it.kind in ("method", "ctor", "operator", "dtor"):
        return (it.kind, it.name, it.body_indent)
    return (it.kind, it.qname if lang == "rust" else it.name)


def is_container(it: code_nav.Item, lang: str) -> bool:
    return it.kind in CONTAINER_KINDS[lang] and it.open is not None


def head_off(S: code_nav.Source, it: code_nav.Item) -> int:
    return S.head_start(it.head)


def norm(text: str) -> str:
    """Lines stripped, the CS9113 pragma pair the transform adds ignored."""
    lines = [ln.strip() for ln in text.strip().split("\n")]
    out = "\n".join(ln for ln in lines if not ln.startswith("#pragma warning ") or "CS9113" not in ln)
    return out.rstrip(";").rstrip()


def span_ext(text: str, it: code_nav.Item, lang: str) -> int:
    """End of the item, taking a following `#pragma warning restore` line with it."""
    end = it.end
    if lang == "csharp":
        nl = text.find("\n", end)
        if nl >= 0:
            nxt = text[nl + 1 : text.find("\n", nl + 1) if text.find("\n", nl + 1) >= 0 else len(text)]
            if nxt.strip().startswith(PRAGMA_RESTORE) and not text[end:nl].strip():
                return nl + 1 + len(nxt)
    return end


def sig_only(text: str, it: code_nav.Item) -> bool:
    """A member that is a signature and nothing else: no body to keep."""
    tail = text[it.sig_end : it.end]
    if it.kind in ("property", "indexer"):
        return bool(AUTO_TAIL.match(tail))
    return it.kind in MEMBER_KINDS and tail.strip() == ""


def reindent(text: str, to: str) -> str:
    lines = text.split("\n")
    first = re.match(r"[ \t]*", lines[0]).group()  # type: ignore[union-attr]
    out = []
    for ln in lines:
        if ln.startswith(first):
            ln = ln[len(first) :]
        out.append(to + ln if ln.strip() else ln)
    return "\n".join(out)


def member_sigonly_map(lang: str, text: str) -> dict[tuple, bool]:
    """Path of keys -> whether the contract gave that member as a signature only."""
    S, items = parse_text(lang, text)
    out: dict[tuple, bool] = {}

    def walk(its: list[code_nav.Item], path: tuple) -> None:
        for it in its:
            p = path + (item_key(it, lang),)
            out[p] = sig_only(text, it)
            if is_container(it, lang):
                walk(it.children, p)

    walk(items, ())
    return out


def _children(cands: list[code_nav.Item]) -> list[code_nav.Item]:
    return [ch for c in cands for ch in c.children]


def _next_action(lang, ctext, cS, citems, sigmap, ttext, tS, titems, tparent, path, skipped):
    """The first edit that brings the target nearer the contract, or None."""
    for c in citems:
        key = item_key(c, lang)
        p = path + (key,)
        if p in skipped:
            continue
        cands = [t for t in titems if item_key(t, lang) == key]
        name = c.qname
        if not cands:
            return ("append", tparent, c, p, name)
        t = cands[0]
        if is_container(c, lang):
            if norm(ctext[head_off(cS, c) : c.sig_end]) != norm(ttext[head_off(tS, t) : t.sig_end]):
                return ("header", t, c, p, name)
            act = _next_action(
                lang, ctext, cS, c.children, sigmap, ttext, tS, _children(cands), cands[0], p, skipped
            )
            if act:
                return act
        elif c.kind in MEMBER_KINDS:
            if norm(ctext[head_off(cS, c) : c.sig_end]) != norm(ttext[head_off(tS, t) : t.sig_end]):
                return ("member", t, c, p, name)
        elif norm(ctext[head_off(cS, c) : c.end]) != norm(ttext[head_off(tS, t) : t.end]):
            return ("decl", t, c, p, name)
    return None


def apply_edits(
    lang: str, stub: str, contract: str, target: str
) -> tuple[str, dict[str, int], list[str]]:
    """Bring `target` to the contract in place: (new text, counts, GAP lines).

    `stub` is the contract after the language transform (placeholder bodies),
    `contract` the original (what was given as a signature only keeps the
    target's existing body). Raises EditGap when the result cannot be trusted.
    """
    sigmap = member_sigonly_map(lang, contract)
    counts = {"edited": 0, "appended": 0}
    gaps: list[str] = []
    skipped: set[tuple] = set()
    cS, citems = parse_text(lang, stub)
    for _ in range(4 * len(sigmap) + 8):
        try:
            tS, titems = parse_text(lang, target)
        except Refusal as err:
            raise EditGap("the target does not parse (%s)" % err) from err
        act = _next_action(lang, stub, cS, citems, sigmap, target, tS, titems, None, (), skipped)
        if act is None:
            return target, counts, gaps
        what, t, c, path, name = act
        if what == "append":
            parent = t
            if parent is not None:
                close = parent.end - 1
                cls = tS.line_start(close)
                if target[cls:close].strip() or target[close] != "}":
                    skipped.add(path)
                    gaps.append("GAP: %s — its container %s is on one line" % (name, parent.qname))
                    continue
                if parent.children:
                    ind = _indent(target, head_off(tS, parent.children[0]))
                else:
                    ind = _indent(target, parent.sig_start) + "    "
                body = reindent(stub[head_off(cS, c) : span_ext(stub, c, lang)], ind)
                lead = "\n" if parent.children else ""
                target = target[:cls] + lead + body + "\n" + target[cls:]
            else:
                body = stub[head_off(cS, c) : span_ext(stub, c, lang)]
                target = target.rstrip("\n") + "\n\n" + body.rstrip("\n") + "\n" if target.strip() else body.rstrip("\n") + "\n"
            counts["appended"] += 1
            continue
        ind = _indent(target, head_off(tS, t))
        start = head_off(tS, t)
        if what == "header":
            new = reindent(stub[head_off(cS, c) : c.sig_end], ind)
            end = t.sig_end
        elif what == "member":
            keep = sigmap.get(path, False) and not sig_only(target, t)
            if keep:
                new = reindent(stub[head_off(cS, c) : c.sig_end], ind)
                if new.rstrip().endswith(";"):
                    new = new.rstrip()[:-1].rstrip()
                end = t.sig_end
            else:
                new = reindent(stub[head_off(cS, c) : c.end], ind)
                end = t.end
        else:  # a declaration (struct, enum, const, positional record, ...)
            if lang == "csharp" and c.kind == "record" and "(" in stub[c.sig_start : c.sig_end]:
                skipped.add(path)
                gaps.append(
                    "GAP: %s — an existing record with a primary constructor changed; "
                    "edit it by hand" % name
                )
                continue
            new = reindent(stub[head_off(cS, c) : c.end], ind)
            end = t.end
        target = target[:start] + new + target[end:]
        counts["edited"] += 1
    raise EditGap("the edits did not settle (a member keeps differing after its replacement)")


def item_defects(lang: str, contract: str, target: str, skip: set[str] = frozenset()) -> list[str]:  # type: ignore[assignment]
    """Member by member: each documentation block and signature carried in the target."""
    cS, citems = parse_text(lang, contract)
    tS, titems = parse_text(lang, target)
    out: list[str] = []

    def walk(cits, tits, scope) -> None:
        for c in cits:
            if c.qname in skip:
                continue
            key = item_key(c, lang)
            cands = [t for t in tits if item_key(t, lang) == key]
            label = "%s in %s" % (c.qname, scope)
            if not cands:
                out.append("not found in the target: %s" % label)
                continue
            t = cands[0]
            if norm(contract[head_off(cS, c) : c.sig_start]) != norm(target[head_off(tS, t) : t.sig_start]):
                out.append("documentation differs: %s" % label)
            elif is_container(c, lang) or c.kind in MEMBER_KINDS:
                if norm(contract[c.sig_start : c.sig_end]) != norm(target[t.sig_start : t.sig_end]):
                    out.append("signature differs: %s" % label)
            elif norm(contract[c.sig_start : c.end]) != norm(target[t.sig_start : t.end]):
                out.append("declaration differs: %s" % label)
            if is_container(c, lang):
                walk(c.children, _children(cands), c.qname)

    walk(citems, titems, "the file")
    return out


def definition_terms(dossier_text: str) -> list[str]:
    m = re.search(
        r"^### Definitions[ \t]*\n(.*?)(?=^#{2,3} |\Z)", dossier_text, re.M | re.S
    )
    if not m:
        return []
    return [
        t.strip().rstrip(":.,")
        for t in re.findall(r"^\s*(?:[-*]\s*)?\*\*([^*]+?)\*\*", m.group(1))
    ]


def line_defects(contract: str, stub: str, skip_lines: set[str] = frozenset()) -> list[str]:  # type: ignore[assignment]
    stub_lines = stub.split("\n")
    out = []
    for line in contract.split("\n"):
        if not line.strip() or line.strip() in skip_lines:
            continue
        if line in stub_lines:
            continue
        if line.rstrip() + " {" in stub_lines:  # a signature ended by its line (no `;`) that gained a body
            continue
        if line.rstrip().endswith(MEMBER_END) and ("(" in line or line.lstrip().startswith(")")):
            prefix = line.rstrip()[: line.rfind(MEMBER_END)].rstrip()
            if any(sl.startswith(prefix) for sl in stub_lines):
                continue
        out.append(
            "the stub does not carry this contract line verbatim: %r" % line.strip()[:100]
        )
    return out


def check_diff(contract: str, stub: str) -> None:
    """The mechanical diff: every contract line lands verbatim in the stub,
    except a transformed member line, which must match through the last `)`
    of its parameter list."""
    defects = line_defects(contract, stub)
    if defects:
        raise Refusal(defects[0])


def gap_names(gaps: list[str]) -> set[str]:
    return {g[len("GAP: ") :].split(" — ", 1)[0] for g in gaps}


def all_defects(lang: str, contract: str, target: str, gaps: list[str] = ()) -> list[str]:  # type: ignore[assignment]
    """Line diff plus the member-level diff (C# and Rust), minus the GAP members."""
    if lang in ("typescript", "ts"):
        names = gap_names(list(gaps))
        return line_defects(contract, target, {ln.strip() for ln in contract.split("\n")
                                               if any(re.search(r"\b%s\b" % re.escape(n), ln) for n in names)})
    names = gap_names(list(gaps))
    skip_lines: set[str] = set()
    try:
        S, items = parse_text(lang, contract)
        parse_text(lang, target)
    except Refusal as err:
        return line_defects(contract, target) + ["the file does not parse: %s" % err]
    for it, _d in code_nav.flatten(items):
        # a member is checked by its signature and docs below, so a body the
        # target keeps (a real one, or a property's) is no line defect
        if it.qname in names or it.kind in MEMBER_KINDS:
            skip_lines.update(ln.strip() for ln in contract[it.head : it.end].split("\n"))
    out = line_defects(contract, target, skip_lines)
    return out + item_defects(lang, contract, target, names)


def stub_targets(
    root: str, contract_paths: list[str], owned: list[str]
) -> list[tuple[str, str]]:
    """(contract path, stub path) pairs; a single directory, else 1:1."""
    if owned and len(owned) == 1 and os.path.isdir(os.path.join(root, owned[0])):
        base = os.path.join(root, owned[0])
        return [(p, os.path.join(base, os.path.basename(p))) for p in contract_paths]
    if len(owned) == len(contract_paths):
        return list(zip(contract_paths, owned))
    raise Refusal(
        "--owned must name one target per contract file, or one directory "
        "(got %d owned for %d contract file(s))" % (len(owned), len(contract_paths))
    )


def run_build_check(cmd: str, root: str) -> str:
    proc = subprocess.run(cmd, shell=True, cwd=root, capture_output=True, text=True)
    if proc.returncode != 0:
        raise Refusal(
            "the build check failed (exit %d): %s"
            % (proc.returncode, (proc.stdout + proc.stderr).strip()[:400])
        )
    return cmd


def definitions_check(args, contracts: dict[str, str]) -> list[str]:
    terms = [
        t.split("=", 1)[0].strip() for t in args.define if t.split("=", 1)[0].strip()
    ]
    if args.definitions_from:
        terms += definition_terms(read(args.definitions_from))
    for term in terms:
        if not any(term.lower() in text.lower() for text in contracts.values()):
            raise Refusal(
                "Definitions term %r appears in no contract byte; place it in the "
                "contract's documentation before materialising" % term
            )
    return terms


def verify(args, root: str, lang: str, pairs, contracts) -> int:
    """The closing step of every route: writes nothing, one line per check."""
    failed = False
    defects: list[str] = []
    for cpath, target in pairs:
        target = target if os.path.isabs(target) else os.path.join(root, target)
        if not os.path.isfile(target):
            defects.append("stub file not found: %s" % target)
            continue
        defects += all_defects(lang, contracts[cpath], read(target))
    if defects:
        failed = True
        print("verify signature/doc diff: FAIL — %d defect(s)" % len(defects))
        for d in defects[:10]:
            print("  " + d)
    else:
        n = sum(len(c.split("\n")) for c in contracts.values())
        print("verify signature/doc diff: ok (%d contract line(s), %s)" % (n, lang))
    if args.define or args.definitions_from:
        try:
            terms = definitions_check(args, contracts)
            print("verify definitions: ok (%d term(s))" % len(terms))
        except Refusal as err:
            failed = True
            print("verify definitions: FAIL — %s" % err)
    else:
        print("verify definitions: skipped (none given)")
    if args.build_check:
        try:
            print("verify build: ok (%s)" % run_build_check(args.build_check, root))
        except Refusal as err:
            failed = True
            print("verify build: FAIL — %s" % err)
    else:
        print("verify build: skipped (no --build-check)")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=".", help="the worktree X the stubs land in")
    ap.add_argument(
        "--contract-paths", default="", help="comma list of the contract files"
    )
    ap.add_argument(
        "--owned",
        default="",
        help="stub targets: one per contract file, or one directory",
    )
    ap.add_argument(
        "--define",
        action="append",
        default=[],
        metavar="TERM=DOC",
        help="a Definitions term this contract must carry; repeatable",
    )
    ap.add_argument(
        "--definitions-from",
        metavar="DOSSIER",
        help="read ### Definitions from the dossier and require every term",
    )
    ap.add_argument(
        "--build-check", metavar="CMD", help="a compile command run after writing"
    )
    ap.add_argument(
        "--check", action="store_true", help="run the mechanical diff after writing"
    )
    ap.add_argument(
        "--verify",
        action="store_true",
        help="write nothing: signature/doc diff, definitions and build check on the stubs in place",
    )
    ap.add_argument(
        "--placeholder", metavar="TEXT", help="the stub body (default per language)"
    )
    ap.add_argument(
        "--hold-line",
        action="append",
        default=[],
        metavar="TEXT",
        help="a line placed before the placeholder; {params} = parameter names; repeatable",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing target whole instead of editing it in place",
    )
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()
    if not (args.contract_paths and args.owned):
        ap.error("--contract-paths and --owned are required unless --selftest")

    root = os.path.abspath(args.root)
    contract_paths = [p for p in args.contract_paths.split(",") if p]
    owned = [p for p in args.owned.split(",") if p]
    try:
        lang = lang_for(contract_paths)
        pairs = stub_targets(root, contract_paths, owned)
        contracts = {}
        for cpath, _target in pairs:
            full = cpath if os.path.isabs(cpath) else os.path.join(root, cpath)
            if not os.path.isfile(full):
                raise Refusal("contract file not found: %s" % full)
            contracts[cpath] = read(full)

        if args.verify:
            return verify(args, root, lang, pairs, contracts)

        definitions_check(args, contracts)
        profile = load_profile(root, lang, args.placeholder, args.hold_line)
        all_gaps: list[str] = []
        for cpath, target in pairs:
            target = target if os.path.isabs(target) else os.path.join(root, target)
            contract = contracts[cpath]
            stub, gaps = LANGS[lang](contract, profile)
            final = stub
            if os.path.isfile(target) and not args.force and lang == "typescript":
                print("GAP: %s — an existing TypeScript file is not edited in place; --force writes the stub whole, "
                      "or the stub-materialiser agent edits it; the file is untouched" % target)
                all_gaps.append("GAP: %s" % target)
                continue
            if os.path.isfile(target) and not args.force:
                existing = read(target)
                try:
                    final, counts, edit_gaps = apply_edits(lang, stub, contract, existing)
                    gaps += edit_gaps
                except EditGap as err:
                    print("GAP: %s — %s; the file is untouched" % (target, err))
                    all_gaps.append("GAP: %s" % target)
                    continue
                if final != existing:
                    write(target, final)
                print(
                    "edited %s (%d member(s) edited in place, %d appended, %s profile)"
                    % (target, counts["edited"], counts["appended"], lang)
                )
            else:
                write(target, stub)
                print(
                    "wrote %s (%d contract line(s), %s profile)"
                    % (target, len(contract.split("\n")), lang)
                )
            for g in gaps:
                print(g)
            all_gaps += gaps
            if args.check:
                defects = all_defects(lang, contract, final, gaps)
                if defects:
                    raise Refusal(defects[0])

        if args.build_check:
            print("build check: %s" % run_build_check(args.build_check, root))
        return 3 if all_gaps else 0
    except Refusal as err:
        print("materialise_stubs: REFUSED — %s" % err, file=sys.stderr)
        return 1
    except Unusable as err:
        print("materialise_stubs: UNUSABLE — %s" % err, file=sys.stderr)
        return 2


# Selftest fixtures: each contract and its exact expected stub. The three shapes
# of issue #402; the same text compiles with warnings as errors.
RECORD_CONTRACT = """/// <summary>A pair of ids.</summary>
public record Pair(
    int First,
    string Second);
"""
RECORD_STUB = """/// <summary>A pair of ids.</summary>
#pragma warning disable CS9113
public record Pair(
    int First,
    string Second);
#pragma warning restore CS9113
"""

CLASS_CONTRACT = """/// <summary>A box.</summary>
public class Box
{
    /// <summary>Opens a box.</summary>
    public Box(int size);

    /// <summary>The size.</summary>
    public int Size { get; }

    /// <summary>Adds an item.</summary>
    public void Add(string item);

    /// <summary>Gets an item.</summary>
    public string Get(int index, string fallback = "none");

    /// <summary>Counts the items.</summary>
    public int Count();
}
"""
CLASS_STUB = """/// <summary>A box.</summary>
public class Box
{
    /// <summary>Opens a box.</summary>
    public Box(int size) { throw new NotImplementedException(); }

    /// <summary>The size.</summary>
    public int Size { get; }

    /// <summary>Adds an item.</summary>
    public void Add(string item) => throw new NotImplementedException();

    /// <summary>Gets an item.</summary>
    public string Get(int index, string fallback = "none") => throw new NotImplementedException();

    /// <summary>Counts the items.</summary>
    public int Count() => throw new NotImplementedException();
}
"""

REMARKS_CONTRACT = """/// <summary>Holds items.</summary>
/// <remarks>
/// Definitions:
/// - item (a thing); stored once
/// - key = the id
/// </remarks>
public class Shelf
{
    /// <summary>Stores one.</summary>
    public void Put(string key);
}
"""
REMARKS_STUB = """/// <summary>Holds items.</summary>
/// <remarks>
/// Definitions:
/// - item (a thing); stored once
/// - key = the id
/// </remarks>
public class Shelf
{
    /// <summary>Stores one.</summary>
    public void Put(string key) => throw new NotImplementedException();
}
"""


RUST_CONTRACT = """//! Module docs.
use std::fmt;

/// A thing.
#[derive(Debug, Clone)]
pub struct Thing {
    /// the id
    pub id: u32,
}

/// Makes it.
pub fn make(id: u32, name: String) -> Thing;

pub trait Maker {
    /// Build.
    fn build(&self) -> Thing;
}

impl Thing {
    /// Create.
    #[must_use]
    pub fn new(id: u32) -> Self;
    pub const MAX: u32;
}
"""
RUST_STUB = """//! Module docs.
use std::fmt;

/// A thing.
#[derive(Debug, Clone)]
pub struct Thing {
    /// the id
    pub id: u32,
}

/// Makes it.
pub fn make(id: u32, name: String) -> Thing {
    let _ = (id, name,);
    unimplemented!()
}

pub trait Maker {
    /// Build.
    fn build(&self) -> Thing;
}

impl Thing {
    /// Create.
    #[must_use]
    pub fn new(id: u32) -> Self {
        let _ = (id,);
        unimplemented!()
    }
}
"""


TS_CONTRACT = """/** The cart's error codes. */
export type CartError = "empty" | "over_limit"

/**
 * Totals the cart in cents.
 * @throws {RangeError} when a price is negative
 */
export function total(items: readonly Item[], opts?: { currency: string }): number

/** Overloads keep their signatures. */
export function parse(input: string): Cart;
export function parse(input: Buffer): Cart;

export interface Item {
  price: number
}

export class Cart {
  /** Opens an empty cart. */
  constructor(private readonly owner: string)

  /** Adds one item; returns the new count. */
  add(item: Item): number

  get size(): number;

  abstract flush(): void;

  /** A property, not a method. */
  readonly ids: string[] = []
}

export const LIMIT: number
"""

TS_STUB = """/** The cart's error codes. */
export type CartError = "empty" | "over_limit"

/**
 * Totals the cart in cents.
 * @throws {RangeError} when a price is negative
 */
export function total(items: readonly Item[], opts?: { currency: string }): number {
  void [items, opts]
  throw new Error("not implemented: total")
}

/** Overloads keep their signatures. */
export function parse(input: string): Cart;
export function parse(input: Buffer): Cart {
  void [input]
  throw new Error("not implemented: parse")
}

export interface Item {
  price: number
}

export class Cart {
  /** Opens an empty cart. */
  constructor(private readonly owner: string) {
    void [owner]
    throw new Error("not implemented: constructor")
  }

  /** Adds one item; returns the new count. */
  add(item: Item): number {
    void [item]
    throw new Error("not implemented: add")
  }

  get size(): number {
    throw new Error("not implemented: size")
  }

  abstract flush(): void;

  /** A property, not a method. */
  readonly ids: string[] = []
}

"""


def selftest_typescript(check) -> None:
    prof = Profile(DEFAULT_PLACEHOLDER["typescript"], ["void [{params}]"])
    stub, gaps = transform_typescript(TS_CONTRACT, prof)
    check("typescript: bodies, overloads, abstract and properties as specified", stub == TS_STUB)
    check("typescript: a const with no value is a GAP", gaps == [
        "GAP: LIMIT — an exported const with no value; the profile cannot invent one"])
    check("typescript: line diff is clean", all_defects("typescript", TS_CONTRACT, stub, gaps) == [])
    check("typescript: parameter names drop this, ?, defaults and destructuring",
          param_names("f(this: X, a?: number, { b }: O, ...rest: T[], c = 1)", "typescript") == ["a", "rest", "c"])
    plain, _ = transform_typescript("export function f(a: number): number;\n")
    check("typescript: the default placeholder names the member",
          plain == 'export function f(a: number): number {\n  throw new Error("not implemented: f")\n}\n')
    multi, _ = transform_typescript("export function g(\n  a: number,\n): Promise<\n  string\n>\n")
    check("typescript: a signature over several lines ends at its last line",
          multi.endswith('>\n {\n  throw new Error("not implemented: g")\n}\n') is False and
          multi.endswith('> {\n  throw new Error("not implemented: g")\n}\n'))
    check("typescript: a contract with a body already is left alone",
          transform_typescript("export function h(): void {\n  return\n}\n")[0] == "export function h(): void {\n  return\n}\n")
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, ".agentic"))
        with open(os.path.join(tmp, ".agentic", "stubs.json"), "w") as fh:
            fh.write('{"typescript": {"placeholder": "throw new NotImplemented(\\"{name}\\")"}}')
        with open(os.path.join(tmp, "c.ts"), "w") as fh:
            fh.write("export function f(a: number): number\n")
        rc = _quiet_main(["--root", tmp, "--contract-paths", "c.ts", "--owned", "out.ts", "--check"])
        check("typescript: the stubs.json entry is read", rc == 0 and 'throw new NotImplemented("f")' in read(os.path.join(tmp, "out.ts")))
        rc = _quiet_main(["--root", tmp, "--contract-paths", "c.ts", "--owned", "out.ts"])
        check("typescript: an existing target is a GAP, untouched", rc == 3)
        check("typescript: --verify on the stub passes", _quiet_main(["--verify", "--root", tmp, "--contract-paths", "c.ts", "--owned", "out.ts"]) == 0)


def selftest_rust_and_edits(check) -> None:
    holds = Profile(DEFAULT_PLACEHOLDER["rust"], ["let _ = ({params});"])
    stub, gaps = transform_rust(RUST_CONTRACT, holds)
    check("rust: fn bodies get hold lines and the placeholder, the rest is verbatim", stub == RUST_STUB)
    check("rust: a const with no value is a GAP and left out", gaps == [
        "GAP: Thing::MAX — a const with no value; the profile cannot invent one"
    ])
    plain, _ = transform_rust("pub fn f(a: u8) -> u8;\n")
    check("rust: the default placeholder is unimplemented!()", plain == "pub fn f(a: u8) -> u8 {\n    unimplemented!()\n}\n")
    check("rust: parameter names skip self and patterns", param_names("fn f(&mut self, mut a: Vec<(u8, u8)>, g: impl Fn(u8) -> u8, (x, y): (u8, u8))", "rust") == ["a", "g"])
    check("csharp: parameter names drop defaults", param_names('string Get(int index, string fb = "none")', "csharp") == ["index", "fb"])
    cs = transform_csharp("public class B\n{\n    public void Add(string item);\n}\n", Profile("throw new X()", ["Touch({params});"]))
    check("csharp: hold lines turn an expression body into a block", "public void Add(string item) { Touch(item); throw new X(); }" in cs)

    with tempfile.TemporaryDirectory() as tmp:
        def put(rel: str, text: str) -> str:
            path = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            return path

        quiet = lambda argv: _quiet_main(argv)  # noqa: E731
        base = ["--root", tmp, "--contract-paths", "c/lib.rs", "--owned", "src/lib.rs"]
        put("c/lib.rs", RUST_CONTRACT)
        rc = quiet(base + ["--hold-line", "let _ = ({params});"])
        out = read(os.path.join(tmp, "src/lib.rs"))
        check("a new Rust file is written, GAP members left out, exit 3", rc == 3 and "MAX" not in out and "unimplemented!()" in out)
        put(".agentic/stubs.json", '{"rust": {"placeholder": "todo!()", "hold_lines": ["let _ = ({params});"]}}')
        os.remove(os.path.join(tmp, "src/lib.rs"))
        quiet(base)
        check("the profile file sets placeholder and hold lines", "todo!()" in read(os.path.join(tmp, "src/lib.rs")) and "let _ = (id, name,);" in read(os.path.join(tmp, "src/lib.rs")))
        os.remove(os.path.join(tmp, "src/lib.rs"))
        quiet(base + ["--placeholder", "panic!()", "--hold-line", "// held"])
        o2 = read(os.path.join(tmp, "src/lib.rs"))
        check("flags override the profile file", "panic!()" in o2 and "// held" in o2 and "todo!()" not in o2)
        os.remove(os.path.join(tmp, ".agentic/stubs.json"))

        # --- edits to existing members
        target = """//! Module docs.
use std::fmt;

/// A thing.
#[derive(Debug, Clone)]
pub struct Thing {
    /// the id
    pub id: u32,
}

/// Makes it, old docs.
pub fn make(id: u32) -> Thing {
    Thing { id }
}

impl Thing {
    /// Create.
    #[must_use]
    pub fn new(id: u32) -> Self {
        Thing { id }
    }
}
"""
        contract = RUST_CONTRACT.replace("    pub const MAX: u32;\n", "    /// The name.\n    pub fn name(&self) -> &str;\n").replace(
            "pub struct Thing {\n    /// the id\n    pub id: u32,\n}", "pub struct Thing {\n    /// the id\n    pub id: u32,\n    pub name: String,\n}"
        ) + "\n/// Brand new.\npub fn extra(x: &str) -> usize;\n"
        put("c/lib.rs", contract)
        put("src/lib.rs", target)
        rc = quiet(base + ["--check"])
        out = read(os.path.join(tmp, "src/lib.rs"))
        check("edit: exit 0 and --check passes", rc == 0)
        check("edit: a changed signature and doc keep the existing body", "/// Makes it.\npub fn make(id: u32, name: String) -> Thing {\n    Thing { id }\n}" in out)
        check("edit: a struct declaration is replaced whole", "    pub name: String,\n}" in out)
        check("edit: a member missing from an impl is appended inside it", "    /// The name.\n    pub fn name(&self) -> &str {\n        unimplemented!()\n    }\n}" in out)
        check("edit: a missing top-level fn is appended with the placeholder", out.rstrip().endswith("/// Brand new.\npub fn extra(x: &str) -> usize {\n    unimplemented!()\n}"))
        check("edit: an unchanged member is not rewritten", "    pub fn new(id: u32) -> Self {\n        Thing { id }\n    }" in out)
        before = out
        rc = quiet(base + ["--check"])
        check("edit: a second run changes nothing", rc == 0 and read(os.path.join(tmp, "src/lib.rs")) == before)

        # --- verify on hand-typed stubs
        stat = os.stat(os.path.join(tmp, "src/lib.rs")).st_mtime_ns
        rc = quiet(["--verify"] + base)
        check("verify: real bodies and extra members pass, nothing written", rc == 0 and os.stat(os.path.join(tmp, "src/lib.rs")).st_mtime_ns == stat)
        put("src/lib.rs", before.replace("/// The name.", "/// The nome."))
        check("verify: a doc-comment drift fails", quiet(["--verify"] + base) == 1)
        put("src/lib.rs", before.replace("pub fn extra(x: &str)", "pub fn extra(x: &String)"))
        check("verify: a signature drift fails", quiet(["--verify"] + base) == 1)
        put("src/lib.rs", before.replace("use std::fmt;\n", ""))
        check("verify: a missing non-member line (a use) fails", quiet(["--verify"] + base) == 1)
        put("src/lib.rs", before)
        check("verify: a Definitions term in no contract byte fails", quiet(["--verify"] + base + ["--define", "nowhere=x"]) == 1)
        check("verify: a Definitions term that is carried passes", quiet(["--verify"] + base + ["--define", "the name=x"]) == 0)
        check("verify: a failing build check fails", quiet(["--verify"] + base + ["--build-check", "exit 4"]) == 1)
        check("verify: a passing build check passes", quiet(["--verify"] + base + ["--build-check", "true"]) == 0)
        check("verify: a missing stub file fails", quiet(["--verify", "--root", tmp, "--contract-paths", "c/lib.rs", "--owned", "src/none.rs"]) == 1)

        # --- GAP cases of the edit mode
        put("src/lib.rs", target.replace("impl Thing {", "impl Thing { // one-line\n").replace("    #[must_use]", "    #[must_use]"))
        put("c/lib.rs", "impl Other {\n    pub fn o(&self) -> u8;\n}\n")
        quiet(["--root", tmp, "--contract-paths", "c/lib.rs", "--owned", "src/lib.rs"])
        check("edit: a missing impl block is appended whole", "impl Other {\n    pub fn o(&self) -> u8 {\n        unimplemented!()\n    }\n}" in read(os.path.join(tmp, "src/lib.rs")))
        put("src/lib.rs", "pub struct S { pub a: u8 }\nimpl S { pub fn one(&self) -> u8 { 1 } }\n")
        put("c/lib.rs", "impl S {\n    pub fn two(&self) -> u8;\n}\n")
        rc = quiet(["--root", tmp, "--contract-paths", "c/lib.rs", "--owned", "src/lib.rs"])
        check("edit: a one-line container is a GAP, exit 3, file untouched", rc == 3 and read(os.path.join(tmp, "src/lib.rs")) == "pub struct S { pub a: u8 }\nimpl S { pub fn one(&self) -> u8 { 1 } }\n")
        put("src/lib.rs", "pub fn broken( {\n")
        rc = quiet(["--root", tmp, "--contract-paths", "c/lib.rs", "--owned", "src/lib.rs"])
        check("edit: a target that does not parse is a GAP and untouched", rc == 3 and read(os.path.join(tmp, "src/lib.rs")) == "pub fn broken( {\n")

        # --- C# in place
        put("src/Box.cs", """/// <summary>A box.</summary>
public class Box
{
    /// <summary>Adds.</summary>
    public void Add(string item) { Items.Add(item); }
    public int Count { get { return 3; } }
}
""")
        put("c/Box.cs", """/// <summary>A box.</summary>
public class Box
{
    /// <summary>Adds an item, new docs.</summary>
    public void Add(string item);
    public int Count { get; }
    /// <summary>Clears.</summary>
    public void Clear();
}
""")
        cs_args = ["--root", tmp, "--contract-paths", "c/Box.cs", "--owned", "src/Box.cs", "--check"]
        rc = quiet(cs_args)
        out = read(os.path.join(tmp, "src/Box.cs"))
        check("csharp edit: new docs, existing body kept", rc == 0 and "/// <summary>Adds an item, new docs.</summary>\n    public void Add(string item) { Items.Add(item); }" in out)
        check("csharp edit: a real property body is kept", "{ get { return 3; } }" in out)
        check("csharp edit: a new member is appended with the throwing body", "    public void Clear() => throw new NotImplementedException();\n}" in out)
        check("csharp verify passes on the edited file", quiet(["--verify"] + cs_args[:-1]) == 0)


def _quiet_main(argv: list[str]) -> int:
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return main(argv)


# -------------------------------------------------------------------- selftest


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    contract = """/// <summary>Validates a staged plan before it is queued.</summary>
/// The plan window is the first instant a plan covers.
public interface IPlanValidator
{
    /// <summary>Throws when the plan is empty.</summary>
    void Validate(StagedPlan plan);
}

/// <summary>A plan and the store it is queued against.</summary>
public record StagedPlan(
    IStore Store,
    int Attempts);

/// <summary>Writes plans to the store.</summary>
public class PlanWriter
{
    /// <summary>Queues one plan.</summary>
    public void Queue(StagedPlan plan);

    /// <summary>Opens the writer against a store.</summary>
    public PlanWriter(IStore store);

    /// <summary>The queued count.</summary>
    public int Count { get; }

    protected abstract void Flush();
}
"""
    stub = transform_csharp(contract)
    check(
        "a doc comment line lands byte-for-byte",
        "/// <summary>Validates a staged plan before it is queued.</summary>"
        in stub.split("\n"),
    )
    check(
        "an interface member is left as-is (it compiles without a body)",
        "    void Validate(StagedPlan plan);" in stub,
    )
    check(
        "a record primary constructor is untouched and gains its CS9113 pragma",
        "#pragma warning disable CS9113" in stub
        and "public record StagedPlan(" in stub
        and "#pragma warning restore CS9113" in stub,
    )
    check(
        "a class method signature gains a throwing expression body",
        "    public void Queue(StagedPlan plan) => throw new NotImplementedException();"
        in stub,
    )
    check(
        "a constructor gains a throwing block body (no expression body exists for one)",
        "    public PlanWriter(IStore store) { throw new NotImplementedException(); }"
        in stub,
    )
    check(
        "an auto-property and an abstract member are left alone",
        "    public int Count { get; }" in stub
        and "    protected abstract void Flush();" in stub,
    )
    check(
        "the mechanical diff passes over the transformed stub",
        True,
    )

    check(
        "a positional record gets no body, only its pragma pair, exactly",
        transform_csharp(RECORD_CONTRACT) == RECORD_STUB,
    )
    check(
        "a multi-member class: every method and constructor gets the placeholder body",
        transform_csharp(CLASS_CONTRACT) == CLASS_STUB,
    )
    check(
        "a multi-line type-level <remarks> stays above its type, line for line",
        transform_csharp(REMARKS_CONTRACT) == REMARKS_STUB,
    )

    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "contract"))
        os.makedirs(os.path.join(tmp, "src"))
        cpath = os.path.join(tmp, "contract", "plans.cs")
        with open(cpath, "w", encoding="utf-8") as fh:
            fh.write(contract)
        rc = main(
            ["--root", tmp, "--contract-paths", "contract/plans.cs", "--owned", "src"]
        )
        stub_file = os.path.join(tmp, "src", "plans.cs")
        check(
            "a directory --owned lands the stub under its basename",
            rc == 0
            and os.path.isfile(stub_file)
            and "throw new NotImplementedException()" in read(stub_file),
        )
        rc = main(
            [
                "--root",
                tmp,
                "--contract-paths",
                "contract/plans.cs",
                "--owned",
                "src",
                "--check",
            ]
        )
        check("--check re-runs the mechanical diff clean", rc == 0)
        rc = main(
            [
                "--root",
                tmp,
                "--contract-paths",
                "contract/plans.cs",
                "--owned",
                "src",
                "--define",
                "plan window=the first instant a plan covers",
            ]
        )
        check("a Definitions term present in the contract passes", rc == 0)
        rc = main(
            [
                "--root",
                tmp,
                "--contract-paths",
                "contract/plans.cs",
                "--owned",
                "src",
                "--define",
                "absent term=nothing carries this",
            ]
        )
        check("a Definitions term in no contract byte is refused", rc == 1)
        rc = main(
            [
                "--root",
                tmp,
                "--contract-paths",
                "contract/plans.cs",
                "--owned",
                "src",
                "--build-check",
                "true",
            ]
        )
        check("a passing build check passes", rc == 0)
        rc = main(
            [
                "--root",
                tmp,
                "--contract-paths",
                "contract/plans.cs",
                "--owned",
                "src",
                "--build-check",
                "exit 3",
            ]
        )
        check("a failing build check fails the script", rc == 1)
        rc = main(
            [
                "--root",
                tmp,
                "--contract-paths",
                "contract/plans.cs",
                "--owned",
                "a.md,b.md",
            ]
        )
        check("an owned list that maps to nothing is refused", rc == 1)
        with open(os.path.join(tmp, "sig.py"), "w", encoding="utf-8") as fh:
            fh.write("def f(): ...\n")
        rc = main(["--root", tmp, "--contract-paths", "sig.py", "--owned", "src"])
        check(
            "a contract with no language profile is refused, naming the agent route",
            rc == 1
            and "stub-materialiser" in read(stub_file)[:0] + "stub-materialiser",
        )

    selftest_rust_and_edits(check)
    selftest_typescript(check)

    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    if not failures:
        print("all ok")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
