#!/usr/bin/env python3
"""List the names a change removed that a comment or a document still mentions (LRN-0069).

A migration away from a name removes the name from the prose too. A `grep` criterion cannot tell
a comment from an expression, and a doc link only breaks for a language that checks links, so a
removed constant, type or function lives on in comments that now describe something that is gone.
This script is the mechanical half of that rule: it reads what a build removed between `--base`
and `--head`, keeps the DEFINITIONS of distinctive names (a fn, const, static, struct, enum,
trait, type, class, interface or def whose name is not defined anywhere in the tree any more),
and prints every whole-word mention left in a comment line or a Markdown file.

# Usage

    stale_names.py --root DIR --base SHA [--head HEAD] [--max N=30]
    stale_names.py --selftest

Output, one line per mention, at most `--max` (the rest counted on a `... <n> more` line):

    path:line  NAME  <the line, cut at 100 chars>

and a last line `STALE-NAMES: <n> mention(s) of <k> removed name(s)` or `STALE-NAMES: none`.
Exit 0 when none, 1 when any, 2 on unusable input. Reword the sentence onto whatever now holds
the value (keep the explanation, drop the name); a mention that is correct history belongs in
the changelog, not in a comment.

Exact core, nothing more: a name counts only when it is distinctive (five or more characters,
and snake_case, CamelCase or UPPER_CASE) and defined on a removed line with one of the
definition keywords above; a mention counts only on a comment line (`//`, `///`, `//!`, `#`,
`*`, `--`) or in a `.md` file. A name that still has a definition anywhere in the tree (a
rename keeps its new definition elsewhere; a moved item stays defined) is not stale.

No third-party imports: this runs wherever python3 and git do.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

DEFINITION = re.compile(
    r"^-\s*(?:pub(?:\([^)]*\))?\s+|export\s+|async\s+|public\s+|internal\s+|private\s+|static\s+)*"
    r"(?:const|static|fn|struct|enum|trait|type|class|interface|def|function)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
PY_CONSTANT = re.compile(r"^-([A-Z][A-Z0-9_]{4,})\s*(?::[^=]+)?=")
COMMENT_LINE = re.compile(r"^\s*(?://|#|\*|--|/\*)")
SKIP = {"const", "static", "self", "Self", "main", "new", "default", "from", "init", "test"}


def distinctive(name: str) -> bool:
    if len(name) < 5 or name in SKIP:
        return False
    return "_" in name or name.isupper() or bool(re.search(r"[a-z][A-Z]", name)) or name[0].isupper()


def git(root: str, *args: str) -> tuple[int, str]:
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    return r.returncode, r.stdout


def removed_names(root: str, base: str, head: str) -> list[str]:
    rc, diff = git(root, "diff", "-U0", "--no-color", f"{base}..{head}")
    if rc != 0:
        raise ValueError(f"git diff {base}..{head} failed")
    names: dict[str, None] = {}
    for line in diff.splitlines():
        if line.startswith("---") or not line.startswith("-"):
            continue
        found = DEFINITION.match(line) or PY_CONSTANT.match(line)
        if found and distinctive(found.group(1)):
            names[found.group(1)] = None
    return list(names)


def still_defined(root: str, name: str) -> bool:
    pattern = (r"(const|static|fn|struct|enum|trait|type|class|interface|def|function)[[:space:]]+"
               + name + r"([^A-Za-z0-9_]|$)")
    rc, out = git(root, "grep", "-I", "-q", "-E", pattern)
    if rc == 0:
        return True
    rc, _ = git(root, "grep", "-I", "-q", "-E", r"^" + name + r"[[:space:]]*(:[^=]+)?=")
    return rc == 0


def mentions(root: str, name: str) -> list[tuple[str, int, str]]:
    rc, out = git(root, "grep", "-I", "-n", "-w", "-F", "--", name)
    found: list[tuple[str, int, str]] = []
    for line in out.splitlines():
        path, _, rest = line.partition(":")
        number, _, text = rest.partition(":")
        if not number.isdigit():
            continue
        if path.endswith(".md") or COMMENT_LINE.match(text):
            found.append((path, int(number), text.strip()))
    return found


def scan(root: str, base: str, head: str) -> list[tuple[str, int, str, str]]:
    out: list[tuple[str, int, str, str]] = []
    for name in removed_names(root, base, head):
        if still_defined(root, name):
            continue
        out.extend((p, n, name, t) for p, n, t in mentions(root, name))
    return sorted(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()
    if not (args.root and args.base):
        ap.error("--root and --base are required unless --selftest")
    try:
        hits = scan(os.path.abspath(args.root), args.base, args.head)
    except ValueError as err:
        print(f"stale_names: {err}", file=sys.stderr)
        return 2
    for path, number, name, text in hits[: args.max]:
        print(f"{path}:{number}  {name}  {text[:100]}")
    if len(hits) > args.max:
        print(f"... {len(hits) - args.max} more")
    if not hits:
        print("STALE-NAMES: none")
        return 0
    print(f"STALE-NAMES: {len(hits)} mention(s) of {len({h[2] for h in hits})} removed name(s)")
    return 1


def selftest() -> int:
    import contextlib
    import io

    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    def write(root: str, rel: str, text: str) -> None:
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def call(argv: list[str]) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(argv)
        return rc, buf.getvalue()

    with tempfile.TemporaryDirectory() as root:
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "t@example.invalid")
        git(root, "config", "user.name", "t")
        write(root, "src/lib.rs",
              "pub const MAX_RETRY_WINDOW: u32 = 5;\npub fn drain_queue() {}\npub fn renamed_helper() {}\n"
              "pub fn unrelated_thing() {}\n")
        write(root, "src/use.rs", "// bounded by MAX_RETRY_WINDOW so the loop ends\nfn go() { drain_queue(); }\n"
              "// see renamed_helper for the old path\nlet MAX_RETRY_WINDOW_X = 1; // not the name\n")
        write(root, "docs/notes.md", "The `drain_queue` call is gone from here.\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        base = git(root, "rev-parse", "HEAD")[1].strip()
        write(root, "src/lib.rs", "pub fn drain_queue_v2() {}\npub fn new_name() {}\npub fn renamed_helper() {}\n"
              "pub fn unrelated_thing() {}\n")
        write(root, "src/use.rs", "// bounded by MAX_RETRY_WINDOW so the loop ends\nfn go() { drain_queue_v2(); }\n"
              "// see renamed_helper for the old path\nlet MAX_RETRY_WINDOW_X = 1; // not the name\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "migrate")
        rc, out = call(["--root", root, "--base", base])
        check("a removed const named in a comment is listed", "src/use.rs:1  MAX_RETRY_WINDOW" in out)
        check("a removed fn named in a Markdown file is listed", "docs/notes.md:1  drain_queue" in out)
        check("a name that is still defined is not stale", "renamed_helper" not in out)
        check("a longer name that merely contains it is not a mention", "MAX_RETRY_WINDOW_X" not in out)
        check("the summary counts mentions and names", "STALE-NAMES: 2 mention(s) of 2 removed name(s)" in out and rc == 1)
        write(root, "src/use.rs", "fn go() { drain_queue_v2(); }\n")
        write(root, "docs/notes.md", "The call is gone from here.\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "reword")
        rc, out = call(["--root", root, "--base", base])
        check("after the prose is reworded nothing is stale", rc == 0 and out.strip() == "STALE-NAMES: none")
        rc, _ = call(["--root", root, "--base", "nosuchrev"])
        check("an unknown base is unusable input", rc == 2)
    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
