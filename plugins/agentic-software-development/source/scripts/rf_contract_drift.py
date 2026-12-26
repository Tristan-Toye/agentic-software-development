#!/usr/bin/env python3
"""Compare a dossier's `## Contract` text with the items now in the code, member by member.

The contract is the referee: the signatures and documentation comments the code must
carry. The build freezes it at the fan-out, and an implementer that cannot satisfy a
signature returns `CONTRACT-CHANGE:` instead of editing it, so a difference between the
contract and the finished code is either a ruled change or a defect. Today a reviewer
finds the difference by reading both; this script lists it. It parses each contract block
and the file the block names with the same member parser `dossier_edit.py sync-contract`
uses (`code_nav`'s Rust, Python and C# parsers, via `dossier_edit.scoped_members`), and
compares the members by symbol, so a member counts as it reads, not as a substring.

# Usage

    rf_contract_drift.py --root DIR --dossier PATH [--max N=30] [--field] [--out FILE.json] [--log DOSSIER]
    rf_contract_drift.py --root DIR --dossier PATH --amend [--log DOSSIER]
    rf_contract_drift.py --selftest

Prints one line per member that is not identical, at most `--max` of them (the rest are
counted on a `... <n> more` line, never dropped silently):

    path:line  qname  doc-drift — <first differing doc line, contract side, cut at 100>

then one summary line for the build log:

    CONTRACT-DRIFT: <n> members — <a> identical, <b> doc-drift, <c> signature-drift, <d> missing, <e> unparsed

A dossier with no `## Contract` prints `CONTRACT-DRIFT: no contract section` and exits 0.
`--out FILE.json` writes every member, identical ones too. `--field` prints the same as one
`CONTRACT_DRIFT: |` payload block.

# Verdicts

Both sides are normalised first: whitespace runs collapse, blank doc lines go, and the
comment markers (`///`, `//!`, `#`, triple quotes, `/** */`, a leading `*`) are stripped. The
body marker of the contract form (`{ … }`, `;`, `=> …;`) is not part of a signature.

A signature is compared without what a formatter decides, so that a line the formatter
wrapped is no drift: the space beside punctuation and a `,` before a closing bracket. In
TypeScript and JavaScript four more things are no drift:

- the separators of a type's members (`;`, `,` or a new line), and a `|` or `&` that leads
  a union;
- a `//` comment inside the member;
- `async`: the return type already says what the caller gets;
- the name of a parameter that one side destructures (`props: {…}` and
  `{ status, onStop }: {…}` are one signature). Every other parameter name is compared;
- the body of a function inside the value of a constant or a property
  (`handler: () => { … }` in a call), and the parameters of such a function: the stub has a
  placeholder there. The function that is the whole value (`export const f = (a: A) => …`)
  keeps its parameters. A constant that the contract declares with no value is compared up
  to the `=`.

A TypeScript contract may leave members out with a comment: a `// ...` line (`// ...existing
props unchanged...`) or `/* unchanged */` in the line. Such a member is compared piece by
piece: each piece the contract does write must be in the code's signature.

- `identical` — same signature, same doc text.
- `doc-drift` — the signature is equal, the doc text differs. The line shown is the first
  one that differs, on the contract's side.
- `signature-drift` — the signature differs (a changed parameter, return type, attribute
  or modifier). The line shows both sides from the first difference.
- `missing` — the contract names no file that exists, or the file holds no such item.
- `unparsed` — the member could not be mapped to a file and symbol; the line says why
  (a language the parsers do not read, a block that does not parse, a heading with no
  code block). Containers are compared without their members: each member is its own row.

The contract's blocks are found as `dossier_edit.py` finds them: a code block under
`### <path>` or `### New: \\`<path>\\`` in `## Contract`; `### Definitions` and a
`### Changed:` section with prose only are skipped.

# Amending

`--amend` writes the code's present signature into the dossier for every member with
`signature-drift`, and keeps the documentation the contract has: the contract is the only
place that still holds it once the repository strips it from the code. Only a member that
the contract already names is written, so no private member enters the contract. It prints
one `AMENDED` line per member, then `CONTRACT-AMEND: <members>`, the line the build log
takes (`--log DOSSIER` appends it). A member it cannot write is printed as `LEFT` with the
reason (a class or interface header, a contract that leaves members out, a missing member):
amend that one by hand. Exit 1 while a member is left.

# The gate

`gated()` gives `fact_gate.py` one item per member with `signature-drift` or `missing`
(kind `contract-drift`). The gate holds a change on them once the build log has a `MERGE`
line: from then on `dossier_edit.py sync-contract` refuses, the contract is amended by hand,
and nothing else keeps the two equal. `doc-drift` is never gated: a repository that strips
the contract documentation before the push (`contract_docs: strip_before_push`) has it on
every member.

Exit codes: 0 the report printed (drift or none), or every drifted member amended; 1 `--amend`
left a member; 2 unusable input (an unreadable dossier).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
import tempfile
from collections import Counter

import dossier_edit

DOC_LINE = re.compile(r"^(?:///|//!|/\*\*|\*/|\*(?!\w)|\*$)")
BODY_TAIL = re.compile(r"\s*(?:=>\s*(?:…|\.\.\.)\s*;?|\{\s*(?:…|\.\.\.|todo!\(\)|unimplemented!\(\)|pass)?\s*\}?|;|…)\s*$")
STATUSES = ["identical", "doc-drift", "signature-drift", "missing", "unparsed"]
GATED = ("signature-drift", "missing")
TS_EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
TS_NOTE = re.compile(r"\s+//(?!/).*$")  # a comment after the code of a line
ELISION = re.compile(r"^//\s*(?:\.\.\.|…)")  # `// ...existing props unchanged...`
TS_INLINE = re.compile(r"/\*(?!\*)(.*?)\*/")  # `/* unchanged */` in a line
LEFT_OUT = re.compile(r"\.\.\.|…|unchanged|existing|as today|as before|omitted|elided|same", re.I)
GAP = "\x00"  # where a contract line leaves something out
VALUE_KINDS = ("const", "let", "var", "property")
QUOTES = "\"'`"
TS_LEADING_OP = re.compile(r"([=(<:\[{,;?]|=>)\s*[|&](?![|&])")
TS_ASYNC = re.compile(r"\basync\s+(?=[A-Za-z_$#(<*\[])")
TRAILING_SEP = re.compile(r",\s*(?=[)\]}>])")
EDGE_SPACE = re.compile(r"\s+(?=[^\w\s])|(?<=[^\w\s])\s+")


# ---------------------------------------------------------------- normalising


def strip_marker(line: str) -> str:
    s = line.strip()
    for m in ("///", "//!", "/**", "*/", '"""', "'''", "#"):
        if s.startswith(m):
            s = s[len(m):]
            break
    else:
        if s.startswith("*"):
            s = s[1:]
    for m in ("*/", '"""', "'''"):
        if s.endswith(m):
            s = s[:-len(m)]
    return re.sub(r"\s+", " ", s).strip()


def parts(text: str, lang_ext: str) -> tuple[list[str], list[str], bool]:
    """(normalised doc lines, the signature's lines, whether a `// ...` line says that the text leaves members out)."""
    doc: list[str] = []
    sig: list[str] = []
    in_block = False
    in_py = False
    elided = False
    for raw in text.split("\n"):
        s = raw.strip()
        if lang_ext == ".py":
            if in_py:
                doc.append(strip_marker(raw))
                in_py = not re.search(r'"""|\'\'\'', s)
                continue
            m = re.match(r'^[rRuU]?("""|\'\'\')', s)
            if m:
                doc.append(strip_marker(re.sub(r"^[rRuU]", "", s)))
                in_py = s.count(m.group(1)) == 1
                continue
            if s.startswith("#"):
                doc.append(strip_marker(raw))
                continue
        else:
            if in_block:
                doc.append(strip_marker(raw))
                in_block = "*/" not in s
                continue
            if s.startswith("/**") or s.startswith("/*!"):
                doc.append(strip_marker(raw))
                in_block = "*/" not in s
                continue
            if s.startswith("///") or s.startswith("//!"):
                doc.append(strip_marker(raw))
                continue
            if lang_ext in TS_EXTS:
                if s.startswith("//"):  # a note inside the member: neither documentation nor signature
                    elided = elided or bool(ELISION.match(s))
                    continue
                if any(LEFT_OUT.search(c) for c in TS_INLINE.findall(s)):
                    elided = True
                s = TS_NOTE.sub("", TS_INLINE.sub(lambda m: GAP if LEFT_OUT.search(m.group(1)) else "", s))
        sig.append(s)
    return [d for d in doc if d], sig, elided


def join_sig(lines: list[str]) -> str:
    return BODY_TAIL.sub("", re.sub(r"\s+", " ", " ".join(lines)).strip()).strip()


def split_text(text: str, lang_ext: str) -> tuple[list[str], str]:
    """(normalised doc lines, normalised signature) of one member's contract text."""
    doc, sig, _ = parts(text, lang_ext)
    return doc, join_sig(sig)


def sig_key(sig: str, lang_ext: str) -> str:
    """SIG without what a formatter decides: the space beside punctuation, a separator before a closing bracket and,
    in TypeScript, the separators of a type's members, a `|` that leads a union, and `async`."""
    if lang_ext in TS_EXTS:
        sig = re.sub(r"[;,]", " ", TS_ASYNC.sub("", TS_LEADING_OP.sub(r"\1", sig)))
    else:
        sig = TRAILING_SEP.sub("", sig)
    return EDGE_SPACE.sub("", re.sub(r"\s+", " ", sig)).strip()


def skip_string(s: str, i: int) -> int:
    """The index after the string literal whose quote is at I; len(s) when nothing closes it."""
    j = i + 1
    while j < len(s):
        if s[j] == "\\":
            j += 2
        elif s[j] == s[i]:
            return j + 1
        else:
            j += 1
    return len(s)


def closing(s: str, i: int, angles: bool = True) -> int:
    """The index of the bracket that closes the one at I, or -1. A string literal holds no bracket and `=>` is
    none. ANGLES off reads `<` and `>` as operators (the body of a function), on as brackets (a type)."""
    opens, closes = ("([{<", ")]}>") if angles else ("([{", ")]}")
    depth = 0
    j = i
    while j < len(s):
        if s[j] in QUOTES:
            j = skip_string(s, j)
            continue
        if s.startswith("=>", j):
            j += 2
            continue
        if s[j] in opens:
            depth += 1
        elif s[j] in closes:
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def past_space(s: str, i: int) -> int:
    while i < len(s) and s[i].isspace():
        i += 1
    return i


def body_end(s: str, i: int) -> int:
    """The index after the function body that starts at I: a block, or an expression up to the `,` or the bracket
    that ends it."""
    i = past_space(s, i)
    if s[i:i + 1] == "{":
        j = closing(s, i, False)
        return j + 1 if j >= 0 else len(s)
    while i < len(s):
        if s[i] in QUOTES:
            i = skip_string(s, i)
        elif s[i] in "([{":
            j = closing(s, i, False)
            if j < 0:
                return len(s)
            i = j + 1
        elif s.startswith("=>", i):
            i += 2
        elif s[i] in ",;)]}":
            return i
        else:
            i += 1
    return len(s)


def function_at(s: str, i: int) -> tuple[int, int, int] | None:
    """For the `(` at I when it opens the parameters of a function (an arrow function, a method of an object, a
    `function`): (the index after the parameters, where the body starts, the index after the body). Else None."""
    close = closing(s, i)
    if close < 0:
        return None
    q = past_space(s, close + 1)
    if s.startswith("=>", q):
        return close + 1, q + 2, body_end(s, q + 2)
    if s[q:q + 1] == "{":
        return close + 1, q, body_end(s, q)
    if s[q:q + 1] != ":":
        return None
    q += 1
    while q < len(s):  # a return type, up to the `=>` or the body
        q = past_space(s, q)
        if s.startswith("=>", q):
            return close + 1, q + 2, body_end(s, q + 2)
        if s[q:q + 1] in ("{", "(", "[", "<"):
            j = closing(s, q)
            if j < 0:
                return None
            after = past_space(s, j + 1)
            if s[q] == "{" and not s.startswith("=>", after) and s[after:after + 1] != "{":
                return close + 1, q, j + 1  # the block was the body, not a type
            q = j + 1
        elif s[q:q + 1] in (",", ";", ")", "]", "}", "="):
            return None
        else:
            q += 1
    return None


def elide_functions(s: str, shown: bool = False) -> str:
    """S, the value of a constant, without the bodies of the functions it holds: each body becomes `{ … }`. For the
    comparison (SHOWN off) the parameters go too, because a stub takes none; the function that is the whole value
    keeps them."""
    out: list[str] = []
    i = 0
    while i < len(s):
        if s[i] in QUOTES:
            j = skip_string(s, i)
            out.append(s[i:j])
            i = j
            continue
        fn = function_at(s, i) if s[i] == "(" else None
        if fn:
            after, body, end = fn
            whole = "".join(out).strip() in ("", "async")
            out.append((s[i:after] if shown or whole else "(…)") + s[after:body].rstrip() + " { … }")
            i = end
        elif s.startswith("=>", i):  # an arrow function whose one parameter has no parentheses
            out.append("=> { … }")
            i = body_end(s, i + 2)
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def value_at(s: str) -> int:
    """The index after the `=` that starts the value of a constant or a property, or -1."""
    i = 0
    while i < len(s):
        if s[i] in QUOTES:
            i = skip_string(s, i)
        elif s[i] in "([{<":
            j = closing(s, i)
            if j < 0:
                return -1
            i = j + 1
        elif s.startswith("=>", i):
            i += 2
        elif s[i] == "=":
            return i + 1
        else:
            i += 1
    return -1


def without_bodies(sig: str, shown: bool = False) -> str:
    at = value_at(sig)
    return sig if at < 0 else sig[:at] + elide_functions(sig[at:], shown)


def params_span(sig: str) -> tuple[int, int] | None:
    """The span inside the parentheses of the member's own parameter list: the first `(` that no `<…>` encloses,
    before any `=` or `{`. None for a member that has none (a type, a property)."""
    i = 0
    while i < len(sig):
        ch = sig[i]
        if ch == "<":
            i = closing(sig, i)
            if i < 0:
                return None
        elif ch in "={":
            return None
        elif ch == "(":
            j = closing(sig, i)
            return (i + 1, j) if j > 0 else None
        i += 1
    return None


def top_split(s: str) -> list[str]:
    """S cut at the commas that no bracket encloses; empty pieces (a trailing comma) are dropped."""
    out, start, i = [], 0, 0
    while i < len(s):
        if s[i] in "([{<":
            j = closing(s, i)
            if j < 0:
                break
            i = j
        elif s[i] == ",":
            out.append(s[start:i])
            start = i + 1
        i += 1
    out.append(s[start:])
    return [p.strip() for p in out if p.strip()]


def unname(param: str) -> str:
    """PARAM with `_` for what it binds: a name, or a pattern that takes the argument apart."""
    if param[:1] in "{[":
        j = closing(param, 0)
        return "_" + param[j + 1:] if j > 0 else param
    return re.sub(r"^[\w$]+", "_", param)


def unname_patterns(a: str, b: str) -> tuple[str, str]:
    """A parameter that one side destructures has no name to compare: both sides get `_` at that position."""
    sa, sb = params_span(a), params_span(b)
    if not sa or not sb:
        return a, b
    pa, pb = top_split(a[sa[0]:sa[1]]), top_split(b[sb[0]:sb[1]])
    if len(pa) != len(pb) or not any(x[:1] in "{[" or y[:1] in "{[" for x, y in zip(pa, pb)):
        return a, b
    for n, (x, y) in enumerate(zip(pa, pb)):
        if x[:1] in "{[" or y[:1] in "{[":
            pa[n], pb[n] = unname(x), unname(y)
    return a[:sa[0]] + ", ".join(pa) + a[sa[1]:], b[:sb[0]] + ", ".join(pb) + b[sb[1]:]


def diff_at(want: str, have: str, n: int = 44) -> str:
    """Both sides from their first difference, as the comparison reads them."""
    i = next((k for k, (x, y) in enumerate(zip(want, have)) if x != y), min(len(want), len(have)))
    start = max(0, i - 12)
    lead = "…" if start else ""
    return "contract `%s%s` | code `%s%s`" % (lead, cut(want[start:], n), lead, cut(have[start:], n))


def signature_drift(ctext: str, ftext: str, lang_ext: str, kind: str = "") -> str:
    """Why the code's signature is not the contract's, or "" when it is. KIND is the member's kind (`const`)."""
    _, clines, elided = parts(ctext, lang_ext)
    csig, fsig = join_sig(clines), split_text(ftext, lang_ext)[1]
    if lang_ext in TS_EXTS:
        csig, fsig = unname_patterns(csig, fsig)
        if kind in VALUE_KINDS:
            if value_at(csig) < 0 and value_at(fsig) >= 0:  # the contract declares the constant and gives no value
                fsig = fsig[:value_at(fsig) - 1].rstrip()
            csig, fsig = without_bodies(csig), without_bodies(fsig)
    ckey, fkey = sig_key(csig, lang_ext), sig_key(fsig, lang_ext)
    if ckey == fkey:
        return ""
    if not elided:
        return diff_at(ckey, fkey)
    # The contract leaves members out: every piece it does write must be in the code.
    pieces = [p for l in clines for p in l.split(GAP) if p.strip()]
    absent = [p for p in pieces if sig_key(p, lang_ext).strip("|&") not in fkey]
    return "the code has no `%s` (the contract leaves the rest out)" % cut(absent[0].strip(), 70) if absent else ""


def first_diff(want: list[str], have: list[str]) -> str:
    for i, w in enumerate(want):
        if i >= len(have) or have[i] != w:
            return w
    return "(the code carries more doc text: " + have[len(want)] + ")" if len(have) > len(want) else ""


def cut(s: str, n: int = 100) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------- reading the contract


def contract_blocks_tolerant(lines: list[str]) -> tuple[list[tuple[str, str | None, str, int]], bool]:
    """([(path, block text or None, reason, the block's first line in LINES)], whether a `## Contract` section
    exists). One broken subsection is one unparsed entry, never the loss of the others."""
    hs = dossier_edit.headings(lines)
    n = next((k for k, (_, lv, t) in enumerate(hs) if lv == 2 and t.strip("`").lower() == "contract"), None)
    if n is None:
        return [], False
    end = next((j for j, lv, _ in hs[n + 1:] if lv <= 2), len(lines))
    out: list[tuple[str, str | None, str, int]] = []
    for k in range(n + 1, len(hs)):
        i, lv, title = hs[k]
        if i >= end:
            break
        if lv != 3:
            continue
        nxt = min(hs[k + 1][0] if k + 1 < len(hs) else len(lines), end)
        synth = ["## Contract"] + lines[i:nxt]
        try:
            blocks = dossier_edit.contract_blocks(synth)
        except dossier_edit.Refused as err:
            quoted = re.search(r"`([^`]+)`", title)
            path = quoted.group(1) if quoted else title.strip("` ").split(" ")[0]
            if "has no code block" in str(err) and not re.search(r"[/\\]|\.\w+$", path):
                continue  # a prose subsection (`### Reach`), not a file's block
            out.append((path, None, str(err), -1))
            continue
        for path, first, close in blocks:
            out.append((path, "\n".join(synth[first:close]), "", i + first - 1))
    return out, True


def compare_block(root: str, path: str, block: str) -> list[dict]:
    """One row per member of one contract block."""
    ext = os.path.splitext(path)[1].lower()
    try:
        items, S, nav, keys, want = dossier_edit.scoped_members(path, block, True)
    except dossier_edit.Refused as err:
        return [row(path, 0, path, "unparsed", str(err))]
    except (SyntaxError, ValueError) as err:  # a block the parser rejects
        return [row(path, 0, path, "unparsed", f"the block does not parse: {err}")]
    qnames = {keys[id(it)]: it.qname for it, _ in nav.flatten(items)}
    full = os.path.join(root, path)
    have: dict[str, str] = {}
    lines: dict[str, int] = {}
    file_note = ""
    if os.path.isfile(full):
        try:
            with open(full, encoding="utf-8-sig") as fh:
                text = fh.read()
            fitems, _, fnav, fkeys, have = dossier_edit.scoped_members(path, text)
            lines = {fkeys[id(it)]: it.start_line for it, _ in fnav.flatten(fitems)}
        except dossier_edit.Refused as err:
            return [row(path, 0, qnames[k], "unparsed", f"the file does not parse: {err}") for k in want]
        except (SyntaxError, ValueError) as err:
            return [row(path, 0, qnames[k], "unparsed", f"the file does not parse: {err}") for k in want]
    else:
        file_note = f"no file {path}"
    rows = []
    for key, ctext in want.items():
        q = qnames[key]
        if key not in have:
            rows.append(row(path, 0, q, "missing", file_note or f"no `{q}` ({key.split(' ')[0]}) in {path}"))
            continue
        cdoc = parts(ctext, ext)[0]
        fdoc = parts(have[key], ext)[0]
        ln = lines.get(key, 0)
        drift = signature_drift(ctext, have[key], ext, key.split(" ")[0])
        if drift:
            rows.append(row(path, ln, q, "signature-drift", drift))
        elif " ".join(cdoc) != " ".join(fdoc):
            rows.append(row(path, ln, q, "doc-drift", cut(first_diff(cdoc, fdoc) or "(the contract has no doc text)")))
        else:
            rows.append(row(path, ln, q, "identical", ""))
    return rows


def row(path: str, line: int, qname: str, status: str, detail: str) -> dict:
    return {"path": path, "line": line, "qname": qname, "status": status, "detail": detail}


def analyse(root: str, dossier: str) -> tuple[list[dict], bool]:
    with open(dossier, encoding="utf-8") as fh:
        return analyse_text(root, fh.read())


def analyse_text(root: str, dossier_text: str) -> tuple[list[dict], bool]:
    lines = dossier_text.split("\n")
    blocks, present = contract_blocks_tolerant(lines)
    rows: list[dict] = []
    for path, block, reason, _ in blocks:
        rows.extend(compare_block(root, path, block) if block is not None else [row(path, 0, path, "unparsed", reason)])
    return rows, present


# ---------------------------------------------------------------- amending


def code_form(it, S, nav) -> str:
    """The member of the code in contract form, without its documentation: the contract keeps its own."""
    text = nav.contract(it, S)[S.line_start(it.attr) - S.head_start(it.head):]
    return without_bodies(text, True) if it.lang == "typescript" and it.kind in VALUE_KINDS else text


def amended_block(root: str, path: str, block: str) -> tuple[str, list[str], list[tuple[str, str]]]:
    """(BLOCK with the code's signature for each member that drifted, the members written, (member, why) for each
    one that needs a hand)."""
    ext = os.path.splitext(path)[1].lower()
    full = os.path.join(root, path)
    try:
        items, S, nav, keys, want = dossier_edit.scoped_members(path, block, True)
        with open(full, encoding="utf-8-sig") as fh:
            fitems, fS, fnav, fkeys, have = dossier_edit.scoped_members(path, fh.read())
    except (OSError, dossier_edit.Refused, SyntaxError, ValueError):
        return block, [], []  # the report names it `missing` or `unparsed`
    mine = {keys[id(it)]: it for it, _ in nav.flatten(items)}
    theirs = {fkeys[id(it)]: it for it, _ in fnav.flatten(fitems)}
    done: list[str] = []
    left: list[tuple[str, str]] = []
    swaps: list[tuple[int, int, str]] = []
    for key, ctext in want.items():
        it = mine[key]
        if key not in have:
            left.append((it.qname, "the code has no such member: take it out of the contract, or put it back in the code"))
            continue
        if not signature_drift(ctext, have[key], ext, it.kind):
            continue
        if it.children:
            left.append((it.qname, "the header of a %s with members: write it by hand" % it.kind))
        elif parts(ctext, ext)[2]:
            left.append((it.qname, "the contract leaves members out with a comment: write the full member by hand"))
        else:
            start = S.head_start(it.head)
            swaps.append((start, it.end, block[start:S.line_start(it.attr)] + code_form(theirs[key], fS, fnav)))
            done.append(it.qname)
    for start, end, text in sorted(swaps, reverse=True):
        block = block[:start] + text + block[end:]
    return block, done, left


def amend(root: str, dossier_text: str) -> tuple[str, list[str], list[str]]:
    """(the dossier with every drifted signature taken from the code, the members written as `path qname`, one
    line per member left). A member that still drifts after the write is left, and its block is not written."""
    lines = dossier_text.split("\n")
    blocks, _ = contract_blocks_tolerant(lines)
    done: list[str] = []
    left: list[str] = []
    for path, block, _reason, first in sorted((b for b in blocks if b[1] is not None), key=lambda b: -b[3]):
        new, wrote, by_hand = amended_block(root, path, block)
        left += ["%s %s — %s" % (path, q, why) for q, why in by_hand]
        if not wrote:
            continue
        still = {r["qname"] for r in compare_block(root, path, new) if r["status"] == "signature-drift"}
        failed = [q for q in wrote if q in still]
        if failed:
            left += ["%s %s — the signature this script wrote still differs: write it by hand" % (path, q) for q in failed]
            continue
        lines[first:first + block.count("\n") + 1] = new.split("\n")
        done += ["%s %s" % (path, q) for q in wrote]
    return "\n".join(lines), sorted(done), sorted(left)


def gated(root: str, dossier_text: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for: a contract member whose signature the code does not carry,
    and one that the code does not have. `no_file` marks a member whose whole file is absent."""
    out = []
    for r in analyse_text(root, dossier_text)[0]:
        if r["status"] not in GATED:
            continue
        said = ("the code's signature is not the contract's: %s" % r["detail"] if r["status"] == "signature-drift"
                else "the contract names this member, and the code has none (%s)" % r["detail"])
        out.append({"kind": "contract-drift", "key": "%s %s" % (r["path"], r["qname"]), "text": said,
                    "where": "%s:%d" % (r["path"], r["line"]) if r["line"] else r["path"],
                    "path": r["path"], "no_file": r["detail"].startswith("no file ")})
    return out


# ---------------------------------------------------------------- the report


def render(rows: list[dict], cap: int) -> tuple[list[str], str]:
    bad = [r for r in rows if r["status"] != "identical"]
    lines = [f"{r['path']}:{r['line'] or '-'}  {r['qname']}  {r['status']}" + (f" — {r['detail']}" if r["detail"] else "") for r in bad[:cap]]
    if len(bad) > cap:
        lines.append(f"... {len(bad) - cap} more (raise --max to list them)")
    c = Counter(r["status"] for r in rows)
    summary = f"CONTRACT-DRIFT: {len(rows)} members — " + ", ".join(f"{c[s]} {s}" for s in STATUSES)
    return lines, summary


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["Members that differ (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
    return "CONTRACT_DRIFT: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest

FIXTURE_RS = '''/// Adds two numbers.
/// Never overflows.
pub fn add(a: u32, b: u32) -> u32 {
    a + b
}

/// Shows a thing.
pub fn show(x: &str) -> String {
    x.to_string()
}

/// Same as the contract.
pub struct Keep {
    pub n: u32,
}

impl Keep {
    /// Reads n.
    pub fn n(&self) -> u32 {
        self.n
    }
}
'''

FIXTURE_DOSSIER = '''---
id: W-1
---

# T

## Contract

### Definitions

- **term** — meaning

### `src/lib.rs`

```rust
/// Adds two numbers.
/// Returns early on zero.
pub fn add(a: u32, b: u32) -> u32 { … }

/// Shows a thing.
pub fn show(x: &str, y: u8) -> String { … }

/// Same as the contract.
pub struct Keep {
    pub n: u32,
}

impl Keep {
    /// Reads n.
    pub fn n(&self) -> u32 { … }

    /// Not written yet.
    pub fn gone(&self) -> u32 { … }
}
```

### New: `src/other.go`

```go
func F() {}
```

### New: `src/nofile.rs`

```rust
pub fn lost() {}
```

## Work packages

- none
'''


FIXTURE_TS = '''import { z } from "zod"

/** Why a mint failed. */
export type Failure =
  | "denied"
  | "grant-unavailable"
  | "lost"

export async function mint(
  args: MintArgs,
  deps: Deps,
): Promise<Grant> {
  const secret = deps.apiKey()
  return send(args, secret)
}

export const act = defineAction({
  input: z.object({ id: z.string(), scope: z.string() }),
  handler: async ({ input, user }): Promise<Result<Grant, Failure>> => {
    const secret = await load(user)
    return mint(input, secret)
  },
})

/** What the mint needs. */
export type Deps = {
  apiKey: () => string
  limit: (
    key: string,
  ) => Promise<
    | { allowed: true }
    | { allowed: false }
  >
}

export type Props = {
  ref?: Ref
  size: number
}
'''

FIXTURE_TS_DOSSIER = '''---
id: W-2
---

# T

## Contract

### New: `lib/mint.ts`

```ts
/** Why a mint failed. */
export type Failure = "denied" | "lost"

/**
 * Mints one grant.
 * Refuses a caller that is over the limit.
 */
export async function mint(args: MintArgs): Promise<Grant> { … }

/** The action. */
export const act = defineAction({
  input: z.object({ id: z.string() }),
  handler: (): Promise<Result<Grant, Failure>> => {
    throw new Error("not implemented")
  },
})

/** What the mint needs. */
export type Deps = {
  apiKey: () => string;
  limit: (key: string) => Promise<{ allowed: true } | { allowed: false }>;
}

export type Props = {
  // ...existing props unchanged...
  mode?: "on" | "off"
}

/** Not written. */
export function gone(): void { … }
```

## Work packages

- none

## Build log

- first
'''


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    d, s = split_text("/// Adds   two.\n///\n/// Fast.\npub fn f(a: u8)  ->  u8 { … }", ".rs")
    check("rust: doc lines and signature are normalised", d == ["Adds two.", "Fast."] and s == "pub fn f(a: u8) -> u8", (d, s))
    d, s = split_text('def f(a):\n    """One.\n\n    Two.\n    """\n    …', ".py")
    check("python: a docstring is doc, the body marker is not signature", d == ["One.", "Two."] and s == "def f(a):", (d, s))
    d, s = split_text("/// <summary>S</summary>\n[Obsolete]\npublic int F(int a);", ".cs")
    check("csharp: xml doc, attribute stays signature, `;` is not signature", d == ["<summary>S</summary>"] and s == "[Obsolete] public int F(int a)", (d, s))

    def drift(want: str, have: str, ext: str = ".ts", kind: str = "") -> str:
        return signature_drift(want, have, ext, kind)

    check("a wrapped parameter list is no drift",
          drift("export function f(args: Args): Out { … }", "export function f(\n  args: Args,\n): Out {") == ""
          and drift("pub fn f(a: u8, b: u8) -> u8 { … }", "pub fn f(\n    a: u8,\n    b: u8,\n) -> u8 {", ".rs") == "")
    check("typescript: the separators of a type's members are no drift",
          drift("export type S = { a: string; b: string[] }", "export type S = {\n  a: string\n  b: string[]\n}") == ""
          and drift("export type S = { a: string, b: number }", "export type S = { a: string; b: number }") == "")
    check("typescript: a `|` that leads a union is no drift",
          drift("export type F = \"a\" | \"b\"", "export type F =\n  | \"a\"\n  | \"b\"") == ""
          and drift("r: (k: string) => Promise<{ ok: true } | { ok: false }>",
                    "r: (\n  k: string,\n) => Promise<\n  | { ok: true }\n  | { ok: false }\n>") == "")
    check("typescript: `async` is no drift, and python's is",
          drift("start(): Promise<void>", "async start(): Promise<void> {") == ""
          and drift("def f(a):\n    …", "async def f(a):\n    pass", ".py") != "")
    check("typescript: a parameter that the code destructures has no name to compare",
          drift("export function B(props: { a: string; b: () => void }): Node { … }",
                "export function B({\n  a,\n  b,\n}: {\n  a: string\n  b: () => void\n}): Node {") == "")
    check("typescript: a renamed parameter is a drift, and so are two that changed places",
          drift("export function f(from: string, to: string): void", "export function f(to: string, from: string): void") != ""
          and drift("export function f(a: string): void", "export function f(b: string): void") != "")
    check("typescript: a comment inside the member is no drift",
          drift("export type S = {\n  a: string\n}", "export type S = {\n  // why\n  a: string // note\n}") == "")
    added = drift("export type F = \"a\" | \"c\"", "export type F =\n  | \"a\"\n  | \"b\"\n  | \"c\"")
    check("a new member of a union is a drift, shown from the first difference",
          added == "contract `…type F=\"a\"|\"c\"` | code `…type F=\"a\"|\"b\"|\"c\"`", added)
    long = drift("export function f(a: { one: string; two: string; three: string }): { status: Status }",
                 "export function f(a: { one: string; two: string; three: string }): { status: Status; more: () => void }")
    check("a long signature is shown near the difference", long.startswith("contract `…") and "more:" in long, long)
    check("a nullable property and a lost modifier are a drift", drift("readonly grant: Grant", "grant: Grant | null") != "")
    part = "export type P = {\n  // ...existing props unchanged...\n  mode?: \"on\" | \"off\"\n}"
    check("typescript: a contract that leaves members out is compared line by line",
          drift(part, "export type P = {\n  ref?: Ref\n  mode?: \"on\" | \"off\"\n  size: number\n}") == "")
    gone = drift(part, "export type P = {\n  ref?: Ref\n  size: number\n}")
    check("typescript: a line that the code does not hold is a drift",
          gone == "the code has no `mode?: \"on\" | \"off\"` (the contract leaves the rest out)", gone)
    check("typescript: `/* unchanged */` in a line leaves the rest out",
          drift("export async function close(input: { /* unchanged */ }): Promise<Outcome>",
                "export async function close(input: {\n  id: Id\n  by: User\n}): Promise<Outcome> {") == ""
          and drift("export async function close(input: { /* unchanged */ }): Promise<Outcome>",
                    "export async function close(input: {\n  id: Id\n}): Promise<Other> {") != ""
          and drift("export function f(a: A /* the id */): B", "export function f(a: A): B") == "")
    stub = ("export const act = defineAction({\n  input: z.object({ id: z.string() }),\n"
            "  handler: (): Promise<Result<Out, Err>> => {\n    throw new Error(\"not implemented\")\n  },\n})")
    done = ("export const act = defineAction({\n  input: z.object({ id: z.string() }),\n"
            "  handler: async ({ input, access: user }): Promise<Result<Out, Err>> => {\n"
            "    if (input.id < user.id) {\n      return err(\"it's wrong: }\")\n    }\n    return ok(await run(input))\n  },\n})")
    check("typescript: the body and the parameters of a function inside a constant's value are no drift",
          drift(stub, done, ".ts", "const") == "" and drift(stub, done, ".ts", "function") != "")
    check("typescript: the rest of the value is compared, and so is the return type of the function inside",
          drift(stub, done.replace("z.string()", "z.number()"), ".ts", "const") != ""
          and drift(stub, done.replace("Result<Out, Err>", "Result<Out, never>"), ".ts", "const") != "")
    check("typescript: a function with an expression body, and a method of an object",
          drift("export const job = cron({ id: \"a\" }, () => {\n  throw new Error(\"not implemented\")\n})",
                "export const job = cron({ id: \"a\" }, () => run({ now: new Date(), limit: [1, 2] }))", ".ts", "const") == ""
          and drift("export const t = tool({\n  name: \"x\",\n  execute() {\n    throw new Error(\"not implemented\")\n  },\n})",
                    "export const t = tool({\n  name: \"x\",\n  async execute(input, { org }): Promise<Out> {\n    return go(input, org)\n  },\n})",
                    ".ts", "const") != ""
          and drift("export const t = tool({\n  name: \"x\",\n  execute(): Promise<Out> {\n    throw new Error(\"not implemented\")\n  },\n})",
                    "export const t = tool({\n  name: \"x\",\n  async execute(input, { org }): Promise<Out> {\n    return go(input, org)\n  },\n})",
                    ".ts", "const") == "")
    check("typescript: the function that is the whole value keeps its parameters",
          drift("export const f = (a: A): B => {\n  throw new Error(\"not implemented\")\n}", "export const f = (a: A): B => {\n  return go(a)\n}", ".ts", "const") == ""
          and drift("export const f = (a: A): B => {\n  throw new Error(\"not implemented\")\n}", "export const f = (a: A, more: C): B => go(a)", ".ts", "const") != "")
    check("typescript: a constant that the contract declares with no value is compared up to the `=`",
          drift("export const MAX: number", "export const MAX: number = 140", ".ts", "const") == ""
          and drift("export const MAX = 140", "export const MAX = 200", ".ts", "const") != ""
          and drift("export const MAX = 140", "const MAX = 140", ".ts", "const") != "")

    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "src"))
        with open(os.path.join(tmp, "src", "lib.rs"), "w") as fh:
            fh.write(FIXTURE_RS)
        dos = os.path.join(tmp, "W-1.md")
        with open(dos, "w", encoding="utf-8") as fh:
            fh.write(FIXTURE_DOSSIER)
        rows, present = analyse(tmp, dos)
        by = {r["qname"]: r for r in rows}
        check("a contract section is found", present)
        check("identical", by["Keep"]["status"] == "identical" and by["Keep::n"]["status"] == "identical", rows)
        check("doc-drift names the contract's first differing line", by["add"]["status"] == "doc-drift"
              and by["add"]["detail"] == "Returns early on zero." and by["add"]["line"] == 1, by["add"])
        check("signature-drift", by["show"]["status"] == "signature-drift"
              and by["show"]["detail"] == "contract `… show(x:&str,y:u8)->String` | code `… show(x:&str)->String`", by["show"])
        held = gated(tmp, open(dos, encoding="utf-8").read())
        check("the gate takes the signature drift and the missing members, never the doc drift",
              [(i["key"], i["no_file"]) for i in held] == [("src/lib.rs show", False), ("src/lib.rs Keep::gone", False), ("src/nofile.rs lost", True)]
              and held[0]["where"] == "src/lib.rs:7" and held[0]["text"].startswith("the code's signature is not the contract's: contract `")
              and held[2]["where"] == "src/nofile.rs", held)
        check("missing member", by["Keep::gone"]["status"] == "missing", by["Keep::gone"])
        check("missing file", by["lost"]["status"] == "missing" and "no file" in by["lost"]["detail"], by["lost"])
        check("unparsed language says why", by["src/other.go"]["status"] == "unparsed" and ".go" in by["src/other.go"]["detail"], by["src/other.go"])
        lines, summary = render(rows, 30)
        check("the summary", summary == "CONTRACT-DRIFT: 8 members — 3 identical, 1 doc-drift, 1 signature-drift, 2 missing, 1 unparsed", summary)
        check("a drift line", any(l.startswith("src/lib.rs:1  add  doc-drift — Returns early on zero.") for l in lines), lines)
        check("the payload field is one block", field_block(lines, summary).startswith("CONTRACT_DRIFT: |\n  CONTRACT-DRIFT:"))
        check("a cap never drops silently", render(rows, 1)[0][-1].startswith("... ") and len(render(rows, 1)[0]) == 2)
        outp = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main(["--root", tmp, "--dossier", dos, "--out", outp])
        check("--out writes every member", rc == 0 and len(json.load(open(outp))) == len(rows))
        logd = os.path.join(tmp, "L.md")
        with open(logd, "w", encoding="utf-8") as fh:
            fh.write("---\nid: L\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--root", tmp, "--dossier", dos, "--log", logd])
        check("--log appends the summary line, as printed", f"- {summary}\n" in open(logd, encoding="utf-8").read())
        check("--log says it wrote it", "build log: 1 line(s) written" in out.getvalue(), out.getvalue())
        ts = os.path.join(tmp, "web")
        os.makedirs(os.path.join(ts, "lib"))
        with open(os.path.join(ts, "lib", "mint.ts"), "w", encoding="utf-8") as fh:
            fh.write(FIXTURE_TS)
        tdos = os.path.join(tmp, "W-2.md")
        with open(tdos, "w", encoding="utf-8") as fh:
            fh.write(FIXTURE_TS_DOSSIER)
        before = {r["qname"]: r["status"] for r in analyse(ts, tdos)[0]}
        check("typescript fixture: three members drifted, one is missing, the wrapped one is identical",
              before == {"Failure": "signature-drift", "mint": "signature-drift", "act": "signature-drift", "Deps": "identical",
                         "Props": "signature-drift", "gone": "missing"}, before)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--root", ts, "--dossier", tdos, "--amend", "--log", tdos])
        said = out.getvalue()
        text = open(tdos, encoding="utf-8").read()
        after = {r["qname"]: r["status"] for r in analyse(ts, tdos)[0]}
        check("--amend writes the code's signature and keeps the contract's documentation",
              after["Failure"] == "identical" and after["mint"] == "doc-drift" and after["act"] == "doc-drift"
              and "/** Why a mint failed. */\nexport type Failure =\n  | \"denied\"\n  | \"grant-unavailable\"\n  | \"lost\"\n" in text
              and "/**\n * Mints one grant.\n * Refuses a caller that is over the limit.\n */\nexport async function mint(\n  args: MintArgs,\n  deps: Deps,\n): Promise<Grant> { … }" in text, text)
        check("--amend never writes the body of a function into the contract",
              "handler: async ({ input, user }): Promise<Result<Grant, Failure>> => { … }," in text and "secret" not in text, text)
        check("--amend leaves what needs a hand, says why, and exits 1",
              rc == 1 and after["Props"] == "signature-drift" and after["gone"] == "missing"
              and "LEFT     lib/mint.ts Props — the contract leaves members out with a comment: write the full member by hand" in said
              and "LEFT     lib/mint.ts gone — the code has no such member" in said, said)
        amend_line = "CONTRACT-AMEND: lib/mint.ts Failure; lib/mint.ts act; lib/mint.ts mint — the signature of the code, written by `rf_contract_drift.py --amend`"
        check("--amend prints the build-log line and --log appends it",
              amend_line in said and ("- " + amend_line + "\n") in text and "AMENDED  lib/mint.ts Failure" in said, said)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--root", ts, "--dossier", tdos, "--amend"])
        check("--amend a second time writes nothing", rc == 1 and "CONTRACT-AMEND: nothing to write" in out.getvalue()
              and open(tdos, encoding="utf-8").read() == text, out.getvalue())
        none = os.path.join(tmp, "N.md")
        with open(none, "w", encoding="utf-8") as fh:
            fh.write("---\nid: N\n---\n\n# T\n\n## Approach\n\nx\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--root", tmp, "--dossier", none])
        check("no contract section: said, exit 0", rc == 0 and out.getvalue().strip() == "CONTRACT-DRIFT: no contract section", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            check("an unreadable dossier exits 2", main(["--root", tmp, "--dossier", os.path.join(tmp, "nope.md")]) == 2)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def run_amend(root: str, dossier: str, log: str | None) -> int:
    try:
        with dossier_edit.locked(dossier):
            with open(dossier, encoding="utf-8") as fh:
                text = fh.read()
            new, done, left = amend(root, text)
            if done:
                dossier_edit.write_verified(dossier, new, "amend-contract")
    except OSError as err:
        print(f"rf_contract_drift: {err}", file=sys.stderr)
        return 2
    line = "CONTRACT-AMEND: %s — the signature of the code, written by `rf_contract_drift.py --amend`" % "; ".join(done)
    if done and log:
        try:
            with dossier_edit.locked(log):
                with open(log, encoding="utf-8") as fh:
                    logged, _ = dossier_edit.append_log(fh.read(), [line])
                dossier_edit.write_verified(log, logged, "amend-contract log")
        except (OSError, dossier_edit.Refused) as err:
            print(f"rf_contract_drift: the dossier is amended, and the build log is not written: {err}", file=sys.stderr)
            return 2
    print("\n".join(["AMENDED  " + d for d in done] + ["LEFT     " + l for l in left]
                    + [line if done else "CONTRACT-AMEND: nothing to write"]))
    return 1 if left else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--dossier")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--field", action="store_true", help="print the CONTRACT_DRIFT payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write every member as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--amend", action="store_true", help="write the code's signature into the dossier for every member that drifted")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.dossier:
        print("rf_contract_drift: --root and --dossier are required", file=sys.stderr)
        return 2
    if args.amend:
        return run_amend(os.path.abspath(args.root), args.dossier, args.log)
    try:
        rows, present = analyse(os.path.abspath(args.root), args.dossier)
    except OSError as err:
        print(f"rf_contract_drift: {err}", file=sys.stderr)
        return 2
    if not present:
        summary = "CONTRACT-DRIFT: no contract section"
        lines: list[str] = []
    else:
        lines, summary = render(rows, args.max)
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, indent=1)
    if args.log:
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
