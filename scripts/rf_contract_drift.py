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

- `identical` — same signature, same doc text.
- `doc-drift` — the signature is equal, the doc text differs. The line shown is the first
  one that differs, on the contract's side.
- `signature-drift` — the signature differs (a changed parameter, return type, attribute
  or modifier).
- `missing` — the contract names no file that exists, or the file holds no such item.
- `unparsed` — the member could not be mapped to a file and symbol; the line says why
  (a language the parsers do not read, a block that does not parse, a heading with no
  code block). Containers are compared without their members: each member is its own row.

The contract's blocks are found as `dossier_edit.py` finds them: a code block under
`### <path>` or `### New: \\`<path>\\`` in `## Contract`; `### Definitions` and a
`### Changed:` section with prose only are skipped.

Exit codes: 0 the report printed (drift or none); 2 unusable input (an unreadable dossier).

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


def split_text(text: str, lang_ext: str) -> tuple[list[str], str]:
    """(normalised doc lines, normalised signature) of one member's contract text."""
    doc: list[str] = []
    sig: list[str] = []
    in_block = False
    in_py = False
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
        sig.append(s)
    sig_text = BODY_TAIL.sub("", re.sub(r"\s+", " ", " ".join(sig)).strip())
    return [d for d in doc if d], sig_text.strip()


def first_diff(want: list[str], have: list[str]) -> str:
    for i, w in enumerate(want):
        if i >= len(have) or have[i] != w:
            return w
    return "(the code carries more doc text: " + have[len(want)] + ")" if len(have) > len(want) else ""


def cut(s: str, n: int = 100) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------- reading the contract


def contract_blocks_tolerant(lines: list[str]) -> tuple[list[tuple[str, str | None, str]], bool]:
    """([(path, block text or None, reason)], whether a `## Contract` section exists). One broken
    subsection is one unparsed entry, never the loss of the others."""
    hs = dossier_edit.headings(lines)
    n = next((k for k, (_, lv, t) in enumerate(hs) if lv == 2 and t.strip("`").lower() == "contract"), None)
    if n is None:
        return [], False
    end = next((j for j, lv, _ in hs[n + 1:] if lv <= 2), len(lines))
    out: list[tuple[str, str | None, str]] = []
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
            out.append((path, None, str(err)))
            continue
        for path, first, close in blocks:
            out.append((path, "\n".join(synth[first:close]), ""))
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
        cdoc, csig = split_text(ctext, ext)
        fdoc, fsig = split_text(have[key], ext)
        ln = lines.get(key, 0)
        if csig != fsig:
            rows.append(row(path, ln, q, "signature-drift", cut(csig)))
        elif " ".join(cdoc) != " ".join(fdoc):
            rows.append(row(path, ln, q, "doc-drift", cut(first_diff(cdoc, fdoc) or "(the contract has no doc text)")))
        else:
            rows.append(row(path, ln, q, "identical", ""))
    return rows


def row(path: str, line: int, qname: str, status: str, detail: str) -> dict:
    return {"path": path, "line": line, "qname": qname, "status": status, "detail": detail}


def analyse(root: str, dossier: str) -> tuple[list[dict], bool]:
    with open(dossier, encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    blocks, present = contract_blocks_tolerant(lines)
    rows: list[dict] = []
    for path, block, reason in blocks:
        rows.extend(compare_block(root, path, block) if block is not None else [row(path, 0, path, "unparsed", reason)])
    return rows, present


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

### New: `src/other.ts`

```ts
export function f(): void;
```

### New: `src/nofile.rs`

```rust
pub fn lost() {}
```

## Work packages

- none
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
        check("signature-drift", by["show"]["status"] == "signature-drift", by["show"])
        check("missing member", by["Keep::gone"]["status"] == "missing", by["Keep::gone"])
        check("missing file", by["lost"]["status"] == "missing" and "no file" in by["lost"]["detail"], by["lost"])
        check("unparsed language says why", by["src/other.ts"]["status"] == "unparsed" and ".ts" in by["src/other.ts"]["detail"], by["src/other.ts"])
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--dossier")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--field", action="store_true", help="print the CONTRACT_DRIFT payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write every member as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.dossier:
        print("rf_contract_drift: --root and --dossier are required", file=sys.stderr)
        return 2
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
