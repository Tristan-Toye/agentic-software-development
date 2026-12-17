#!/usr/bin/env python3
"""The one parser for a footprint path: `path:line` entries and literal path names.

A change request's `- Location:` names its footprint as `path:line` or `path:A-B`.
Next.js route folders put `[` `]` `(` `)` into those paths
(`apps/web/app/(app)/[orgSlug]/chat/[id]/page.tsx:177`). They are literal path
characters, never a glob and never a note. #773, #807 and #822 each broke on that
shape, in a different script. `compose_payloads.py` (CR routing, owned paths,
excerpts) and `gate_commit.py` (`--paths`) now share this one reader.

# Usage

    footprint_paths.py --selftest

Used as a module:

    footprints(text)        -> [(path, first line, last line)] for every `path:line`
    clean_path(token)       -> the token without a stray unmatched `(` or quote
    literal_pathspec(rel)   -> `:(literal)rel`, a git pathspec that is never a glob
    is_glob(rel)            -> True when rel holds `*`, `?` or `[` (a glob if it is not a literal path)

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import re
import sys

# A path token runs to whitespace, a comma, a semicolon, a backtick or a quote, and ends in `:LINE` or `:A-B`.
# `[ ] ( )` stay inside the token.
FOOTPRINT = re.compile(r"""([^\s,;`'"]+):(\d+)(?:-(\d+))?(?![\w/])""")


def clean_path(token: str) -> str:
    """Drop a leading `(` that the token does not close: `(see src/a.py` -> `src/a.py`.
    A `(app)` segment is balanced and stays."""
    while token.startswith("(") and token.count("(") > token.count(")"):
        token = token[1:]
    return token.strip()


def footprints(text: str) -> list[tuple[str, int, int]]:
    """Every `path:line` / `path:A-B` in TEXT, in order, as (path, first, last)."""
    out: list[tuple[str, int, int]] = []
    for m in FOOTPRINT.finditer(text):
        path = clean_path(m.group(1))
        if path:
            first = int(m.group(2))
            out.append((path, first, int(m.group(3) or first)))
    return out


def literal_pathspec(rel: str) -> str:
    """A git pathspec that matches REL byte for byte, whatever characters it holds."""
    return ":(literal)" + rel


def is_glob(rel: str) -> bool:
    return re.search(r"[*?\[]", rel) is not None


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    nx = "apps/web/app/(app)/[orgSlug]/chat/[id]/page.tsx"
    check("a bracketed, parenthesised path is one path", footprints(nx + ":177") == [(nx, 177, 177)])
    check("a range keeps both ends", footprints("src/a.py:3-9") == [("src/a.py", 3, 9)])
    check("a comma list gives each path",
          [p for p, _, _ in footprints("src/a.py:1, src/b.py:2; (c/d.py:3)")] == ["src/a.py", "src/b.py", "c/d.py"])
    check("an unmatched leading paren is a note, not part of the path", footprints("(see src/a.py:4)") == [("src/a.py", 4, 4)]
          and footprints("(src/a.py:4)") == [("src/a.py", 4, 4)])
    check("a code span around path:line is read", footprints("`src/a.py:5`") == [("src/a.py", 5, 5)])
    check("a path with no line is not a footprint", footprints("src/a.py") == [])
    check("literal pathspec", literal_pathspec("a/[id]/p.tsx") == ":(literal)a/[id]/p.tsx")
    check("is_glob sees * ? [", is_glob("a/*.py") and is_glob("a/[id]") and not is_glob("a/(app)/b"))
    for f in failures:
        print("SELFTEST FAIL  " + f)
    print("selftest: %d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    print(__doc__.split("\n")[0])
    sys.exit(2)
