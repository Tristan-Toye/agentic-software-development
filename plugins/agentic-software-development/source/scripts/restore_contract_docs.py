#!/usr/bin/env python3
"""Put the contract's doc comments back into a worktree's files, where no commit can take them
(`contract_docs: strip_before_push`).

`strip_contract_docs.py` removes the comments before the first push. Every later round then works on code
without them, so this script writes them back from the dossier's `## Contract` (the permanent copy, amended
members included) and sets a git clean filter that stores the stripped form: the working tree has the
comments, `git add` does not, and `git status` and `git diff` stay quiet.

    restore_contract_docs.py --root W --dossier ID [--base REF]    restore (again: after a merge, a rebase, an amendment)
    restore_contract_docs.py --root W --remove                     take the comments and the filter away again
    restore_contract_docs.py --root . --filter-process             the filter itself: git's long-running protocol
    restore_contract_docs.py --selftest

Where the mechanism lives, never in a tracked file: in each restored worktree's git directory, one state file and
one configuration file that defines `filter.asd-contract-docs`; in the repository's local configuration, one
`includeIf "gitdir:..."` line per restored worktree; and one block in `$GIT_COMMON_DIR/info/attributes` naming
every source extension. In every other worktree the filter is undefined, so git runs nothing for it. In a restored
worktree it is `required`: when it fails, `git add` fails.

What a commit (and restore, `--remove`) loses: only a doc comment of the contract's form whose words the contract
holds or held, wherever it sits; its `@invariant` / `@external-contract` tags stay as `//` lines. Every other byte
is stored as it is: a comment a session wrote or edited, other added doc comments, `promise:` citations. Lint and
the push guard (`strip_contract_docs.py --check`) refuse those; the filter never drops them.

The filter removes a comment only where it can prove it is one (a lexer for TypeScript, Rust and C#, `ast` for
Python). It passes a whole file through unchanged, for the push guard to refuse, when it holds a NUL byte or a
lone carriage return, or when it cannot be read with certainty: a Python file this interpreter cannot parse, or
JavaScript, Rust or C# with an unterminated string or comment, unbalanced braces or an ambiguous `/`.

A member is found where it is now: in its file, in the file's new name after a rename, in another file the
branch changed, or under a new name when one commit replaced its declaration line by the same line with the
name changed. A member found in none of these is printed `NOT-RESTORED` and nothing is guessed. Each inserted
comment is proved first: the filter must turn the new text back into the old one, byte for byte.

A commit hook or a lint run reads the working tree, so it sees the comments. `run_gates.py` takes them out for
its run (`suspended`) and puts them back. A hook that refuses them: `strip_contract_docs.py`, commit, restore.

Exit codes: 0 restored, removed or nothing to do (`NOT-RESTORED` lines included); 2 the mechanism could not be
set up: do not commit or push. No third-party imports.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import functools
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import strip_contract_docs as scd  # noqa: E402

FILTER = "asd-contract-docs"
STATE = "asd-contract-docs.json"
CONFIG = "asd-contract-docs.gitconfig"
BEGIN = f"# {FILTER} begin"
END = f"# {FILTER} end"
TAG_LINE = re.compile(r"\s*(//|#) @(invariant|external-contract)\b")
TAG_MORE = re.compile(r"\s*(//|#)\s{2,}\S")


class SetupError(Exception):
    """The mechanism could not be set up or taken away. Exit 2."""


def git(root: str, *args: str, check: bool = True) -> str:
    p = subprocess.run(["git", "-C", root, *args], capture_output=True)
    if p.returncode != 0:
        if check:
            raise SetupError(f"git {' '.join(args)}: {p.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return ""
    return p.stdout.decode("utf-8", "surrogateescape")


def read(path: str) -> str:
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(text)


def state_path(root: str) -> str:
    return os.path.join(git(root, "rev-parse", "--absolute-git-dir").strip(), STATE)


def state_file_or_empty(root: str) -> str:
    """The state file's path, "" outside a repository."""
    try:
        return state_path(root)
    except SetupError:
        return ""


def load_state(root: str) -> dict | None:
    """The state of the worktree at `root`, None when it was never restored. A damaged file raises."""
    path = state_file_or_empty(root)
    if not os.path.isfile(path):
        return None
    return json.loads(read(path))


def top(root: str) -> str:
    return git(root, "rev-parse", "--show-toplevel").strip()


def worktree_roots(root: str) -> list[str]:
    out = git(root, "worktree", "list", "--porcelain")
    return [line[9:] for line in out.splitlines() if line.startswith("worktree ") and os.path.isdir(line[9:])]


def norm(lines: list[str], lang: str) -> str:
    """A comment's words alone, so it is recognised wherever it sits and however it is indented."""
    return " ".join(" ".join(scd.comment_text(line, lang) for line in lines).split())


def tag_run(lines: list[str], k: int) -> int:
    """How many lines the `// @invariant` / `// @external-contract` run starting at `k` has."""
    n = 0
    while k + n < len(lines) and (TAG_LINE.match(lines[k + n]) or (n and TAG_MORE.match(lines[k + n]))):
        n += 1
    return n


def own_tags(lines: list[str], comments: set[tuple[str, str]], lang: str) -> set[int]:
    """The lines of the `// @invariant` / `// @external-contract` tags whose words a contract comment holds or held.
    Any other tag line is the file's own: restore leaves it where it is."""
    out: set[int] = set()
    k = 0
    while k < len(lines):
        n = 0
        if TAG_LINE.match(lines[k]):
            n = 1
            while k + n < len(lines) and TAG_MORE.match(lines[k + n]) and not TAG_LINE.match(lines[k + n]):
                n += 1
            if any(f" {norm(lines[k:k + n], lang)} " in f" {words} " for _kind, words in comments):
                out.update(range(k, k + n))
        k += n or 1
    return out


def without_tags(text: str, comments: set[tuple[str, str]], lang: str) -> str:
    lines = text.split("\n")
    drop = own_tags(lines, comments, lang)
    return "\n".join(line for k, line in enumerate(lines) if k not in drop)


# ------------------------------------------------------------------------------------- the stripped form


class Stripper:
    """The stripped forms of a file of one worktree. `clean` is what a commit holds and what restore and remove
    write to disk: the input without the doc comments whose form and words the contract holds or held. `broad` is
    for reading only: every doc comment added over the base is taken out. A comment that HEAD, the base or the
    other side of a pending merge, rebase or cherry-pick already holds is not this build's: both keep it."""

    def __init__(self, root: str, state: dict):
        self.root = root
        self.base = scd.merge_base(root, state.get("base") or scd.default_base(root))
        self.comments = comment_texts(root, state["dossier"]) | {tuple(x) for x in state.get("texts") or []}
        self.pending: list[str] | None = None

    def upstream(self, rel: str) -> str:
        if self.pending is None:
            self.pending = [ref for ref in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REBASE_HEAD", "REVERT_HEAD")
                            if git(self.root, "rev-parse", "-q", "--verify", ref, check=False)]
        refs = ["HEAD", self.base, *self.pending]
        return unix("\n".join(blob(self.root, ref, rel) or "" for ref in refs))

    def clean(self, rel: str, text: str) -> str:
        lang = scd.lang_of(rel)
        # the fast path: a block's words are substrings of its file, so a file that lacks one holds no such block
        if not lang or "\0" in text or not any(all(w in text for w in words.split()) for _k, words in self.comments):
            return text
        bom = "\ufeff" if text.startswith("\ufeff") else ""
        body = text[len(bom):]
        lines = body.split("\n")
        found = comment_blocks(body, rel)
        ours = [(b, only) for b, only in found or [] if key(lines, b, lang) in self.comments]
        if not ours:
            return text
        theirs = self.upstream(rel)
        edits = [block_edit(rel, lines, b, lang, only) for b, only in ours if not held(lines, b, theirs)]
        return bom + cut(body, edits)

    def broad(self, rel: str, text: str) -> str:
        """`text` without any doc comment or citation the build added: never stored, never written to disk."""
        if not scd.lang_of(rel):
            return text
        base = blob(self.root, self.base, rel)
        base = None if base is None else unix(base)
        theirs = self.upstream(rel)
        plain = unix(text)
        lines = plain.split("\n")
        lang = scd.lang_of(rel)
        spared = set() if lang != "ts" else {b.start + 1 for b in scd.doc_blocks(lines, lang) if b.kind == "line"}
        edits = [e for e in scd.plan_text(rel, plain, base, None) + scd.citation_edits(rel, plain, base)
                 if (e.line not in spared or e.name == "promise citation")
                 and not (e.removed and "\n".join(lines[k] for k in e.removed) in theirs)]
        return apply(text, edits)

    def candidates(self) -> list[str]:
        """The source files this build changed or added: the only ones that can hold a restored comment."""
        out = git(self.root, "diff", "--name-only", "-z", "--diff-filter=AMR", self.base) + git(
            self.root, "ls-files", "--others", "--exclude-standard", "-z")
        full = {f: os.path.join(self.root, f) for f in out.split("\0") if scd.lang_of(f)}
        return sorted(f for f, path in full.items() if os.path.isfile(path) and not os.path.islink(path))


def blob(root: str, ref: str, rel: str) -> str | None:
    """A committed file as it is, whatever its encoding; None when `ref` does not hold it."""
    p = subprocess.run(["git", "-C", root, "cat-file", "blob", f"{ref}:{rel}"], capture_output=True)
    return p.stdout.decode("utf-8", "surrogateescape") if p.returncode == 0 else None


def key(lines: list[str], block, lang: str) -> tuple[str, str]:
    return block.kind, norm(lines[block.start:block.end + 1], lang)


def held(lines: list[str], block, upstream: str) -> bool:
    """True when `upstream` holds the block's own whole lines."""
    return "\n" + unix("\n".join(lines[block.start:block.end + 1])).rstrip("\r") + "\n" in "\n" + upstream + "\n"


def cut(text: str, edits: list) -> str:
    """`text` without each edit's lines, their line endings included; the tag lines take the first one's place."""
    lines = re.findall(r"[^\n]*\n|[^\n]+$", text)
    drop: set[int] = set()
    inserts: dict[int, list[str]] = {}
    for e in edits:
        if not e.removed:
            continue
        at = min(e.removed)
        eol = "\r\n" if lines[at].endswith("\r\n") else "\n"
        added = [x.rstrip("\r") + eol for x in e.insert]
        if added and not lines[max(e.removed)].endswith("\n"):
            added[-1] = added[-1][:-len(eol)]
        drop.update(e.removed)
        inserts[at] = added
    return "".join("".join(inserts.get(k, [])) + ("" if k in drop else line) for k, line in enumerate(lines))


# ------------------------------------------------------------------------------------- where the comments are

JS_TOKEN = re.compile(r"(?P<space>\s+)|(?P<word>(?:[^\W\d]|[$#])[\w$\u200c\u200d]*)|(?P<number>\.?\d[\w.]*)|(?P<other>.)", re.S)
JS_BEFORE_A_VALUE = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do",
                     "else", "yield", "await", "default", "extends"}
JS_STRING = {q: re.compile(rf"{q}(?:\\\r\n|\\.|[^{q}\\\n])*{q}", re.S) for q in "\"'"}
JS_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/")
JS_GENERIC = re.compile(r"<\s*(?:const\s+)?[\w$]+\s*(?:,|=|extends\b)")
JS_TAG_NAME = re.compile(r"<[\w$.:-]+\s*")
JS_TYPE_TOKEN = re.compile(r""""(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|=>|/[/*]|[<>"'`]""")
JS_CONDITION = {"if", "while", "for", "with"}
RUST_OPEN = re.compile(r'(?:br|cr|r)(#*)"')
WORD = re.compile(r"\w+")


def _nested_end(text: str, i: int) -> int | None:
    depth = 0
    for m in re.compile(r"/\*|\*/").finditer(text, i):
        depth += 1 if m.group() == "/*" else -1
        if not depth:
            return m.end()
    return None


def _type_arguments_end(text: str, i: int) -> int | None:
    """The offset after the `<...>` that starts at `i`, None when it holds a comment or a template."""
    depth = 0
    for m in JS_TYPE_TOKEN.finditer(text, i):
        if m.group() in ("<", ">"):
            depth += 1 if m.group() == "<" else -1
            if not depth:
                return m.end()
        elif m.group() in ("//", "/*", '"', "'", "`"):
            return None
    return None


def js_comments(text: str, jsx: bool) -> list[tuple[int, int]] | None:
    """The offsets of every comment of a JavaScript or TypeScript file, or None when they are not certain."""
    if "\u2028" in text or "\u2029" in text:
        return None
    out: list[tuple[int, int]] = []
    stack: list[list] = [["code", 0]]  # ["code", brace depth], ["template"], ["tag", closing, start], ["children"]
    prev = "start"  # start, punct (a value or a regex may follow), value, close (a `}`: either)
    parens: list[bool] = []  # for each open `(`: it holds the condition of an `if` or a loop
    word = ""  # the last word, "" once anything else but `(` follows it
    n = len(text)
    i = (text.find("\n") + 1 or n) if text.startswith("#!") else 0
    while i < n:
        frame = stack[-1]
        mode = frame[0]
        c = text[i]
        if mode == "template":
            if c == "\\":
                i += 2
            elif c == "`":
                stack.pop()
                prev, i = "value", i + 1
            elif text.startswith("${", i):
                stack.append(["code", 0])
                prev, i = "punct", i + 2
            else:
                i += 1
            continue
        if mode == "children":
            if c == "{":
                stack.append(["code", 0])
                prev = "punct"
            elif c == "<":
                closing = text.startswith("</", i)
                stack.append(["tag", closing, i])
                i += closing
            i += 1
            continue
        if text.startswith("//", i) or text.startswith("/*", i):
            if text[i + 1] == "/":
                j = text.find("\n", i)
                j = n if j < 0 else j
            else:
                j = text.find("*/", i + 2) + 2
                if j < 2:
                    return None
            out.append((i, j))
            i = j
            continue
        if mode == "tag":
            if c in "\"'":
                j = text.find(c, i + 1)
                if j < 0:
                    return None
                i = j + 1
            elif c == "{":
                stack.append(["code", 0])
                prev, i = "punct", i + 1
            elif text.startswith("/>", i):
                stack.pop()
                prev, i = "value", i + 2
            elif c == ">":
                closing = stack.pop()[1]
                if not closing:
                    stack.append(["children"])
                elif not stack or stack.pop()[0] != "children":
                    return None
                prev, i = "value", i + 1
            elif c == "<":
                j = _type_arguments_end(text, i) if JS_TAG_NAME.fullmatch(text[frame[2]:i]) else None
                if j is None:
                    return None
                i = j
            else:
                i += 1
            continue
        if c in "\"'":
            m = JS_STRING[c].match(text, i)
            if not m:
                return None
            prev, i = "value", m.end()
        elif c == "`":
            stack.append(["template"])
            i += 1
        elif c == "/":
            m = JS_REGEX.match(text, i)
            if prev in ("start", "punct"):
                if not m:
                    return None
                prev, i = "value", m.end()
                continue
            if prev == "close":  # a division or a regex: both must read the rest of the line alike
                end = text.find("\n", i)
                if re.search(r"[\"'`{}]|/[/*]", text[i + 1:n if end < 0 else end]):
                    return None
            prev, i = "punct", i + 1
        elif c == "{":
            frame[1] += 1
            prev, i = "punct", i + 1
        elif c == "}":
            if frame[1]:
                frame[1] -= 1
            elif len(stack) > 1:
                stack.pop()
            else:
                return None
            prev, i = "close", i + 1
        elif c == "<" and jsx and prev in ("start", "punct") and re.match(r"<[>A-Za-z_$]", text[i:i + 2]) \
                and not JS_GENERIC.match(text, i):
            stack.append(["tag", False, i])
            i += 1
        else:
            m = JS_TOKEN.match(text, i)
            i = m.end()
            if m.lastgroup == "word":
                member = text[m.start() - 1:m.start()] == "."
                prev = "punct" if m.group() in JS_BEFORE_A_VALUE and not member else "value"
                if not (word == "for" and m.group() == "await"):
                    word = "" if member else m.group()
            elif m.lastgroup == "number":
                prev = "value"
            elif m.lastgroup == "other":
                if c == "(":
                    parens.append(word in JS_CONDITION)
                    prev, word = "punct", ""
                elif c == ")":
                    if not parens:
                        return None
                    prev, word = "punct" if parens.pop() else "value", ""
                elif c == "]":
                    prev, word = "value", ""
                elif not (c == "!" and prev in ("value", "close") and text[i:i + 1] != "="):
                    prev, word = "punct", ""
    return out if stack == [["code", 0]] else None


def rust_comments(text: str) -> list[tuple[int, int]] | None:
    out: list[tuple[int, int]] = []
    n, i = len(text), 0
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append((i, j))
        elif text.startswith("/*", i):
            j = _nested_end(text, i)
            if j is None:
                return None
            out.append((i, j))
        elif (m := RUST_OPEN.match(text, i)):
            close = '"' + m.group(1)
            j = text.find(close, m.end())
            if j < 0:
                return None
            j += len(close)
        elif c == '"':
            j = scd._string_end(text, i + 1, '"', True, True, False)
            if text[j - 1:j] != '"' or j == i + 1:
                return None
        elif c == "'":
            m = scd.RUST_CHAR.match(text, i)
            j = m.end() if m else i + 1
        else:
            m = WORD.match(text, i)
            j = m.end() if m else i + 1
        i = j
    return out


def csharp_comments(text: str) -> list[tuple[int, int]] | None:
    out: list[tuple[int, int]] = []
    n, i = len(text), 0
    while i < n:
        c = text[i]
        if c == "#" and not text[text.rfind("\n", 0, i) + 1:i].strip():  # a preprocessor line
            j = text.find("\n", i)
            j = n if j < 0 else j
        elif text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append((i, j))
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2) + 2
            if j < 2:
                return None
            out.append((i, j))
        elif (m := re.compile(r'([@$]*)("+)').match(text, i)) or c == "'":
            prefix, quotes = (m.group(1), m.group(2)) if m else ("", "'")
            start = i + len(prefix) + len(quotes)
            if len(quotes) >= 3 and "@" not in prefix:
                j = text.find(quotes, start)
                if j < 0:
                    return None
                body, j = text[start:j], j + len(quotes)
            else:
                verbatim = "@" in prefix
                quote = quotes[0]
                start = i + len(prefix) + 1
                j = scd._string_end(text, start, quote, not verbatim, verbatim, verbatim)
                if j <= start or text[j - 1] != quote:
                    return None
                body = text[start:j - 1]
            if "$" in prefix:  # a quote inside a hole would have ended the scan early
                braces = body.replace("{{", "").replace("}}", "")
                if braces.count("{") != braces.count("}"):
                    return None
        else:
            m = WORD.match(text, i)
            j = m.end() if m else i + 1
        i = j
    return out


def python_blocks(text: str) -> list | None:
    """(block, the body holds only its docstring) for each docstring that stands on lines of its own."""
    safe = re.sub(r"[\ud800-\udfff]", "?", text)
    try:
        tree = ast.parse(safe)
    except (SyntaxError, ValueError, RecursionError):
        return None
    lines = [line.encode() for line in safe.split("\n")]
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        first = node.body[0]
        if not (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            continue
        a, b = first.lineno - 1, first.end_lineno - 1
        if lines[a][:first.col_offset].strip() or lines[b][first.end_col_offset:].strip():
            continue
        out.append((scd.Block(a, b, "docstring", node.lineno - 1, node.name), len(node.body) == 1))
    return out


def comment_blocks(text: str, rel: str) -> list | None:
    """(doc block, a docstring alone in its body) for each doc comment `text` is certain to hold, on lines with
    nothing else; None when the file cannot be read with certainty."""
    lang = scd.lang_of(rel)
    if "\0" in text or re.search(r"\r(?!\n|$)", text):
        return None
    if lang == "python":
        return python_blocks(text)
    if lang == "ts":
        spans = js_comments(text, os.path.splitext(rel)[1].lower() not in (".ts", ".mts", ".cts"))
    else:
        spans = (rust_comments if lang == "rust" else csharp_comments)(text)
    if spans is None:
        return None
    lines = text.split("\n")
    out: list = []
    run = None  # the `//` block the next line may extend
    line, seen = 0, 0
    for a, b in spans:
        line += text.count("\n", seen, a)
        seen = a
        if text[text.rfind("\n", 0, a) + 1:a].strip():
            continue
        if scd._is_line_comment(text[a:b], lang):
            if run and run.end == line - 1 and scd._indent(lines[line]) == scd._indent(lines[run.start]):
                run.end = line
                continue
            run = scd.Block(line, line, "line")
            out.append((run, False))
        elif lang != "csharp" and text.startswith("/**", a) and not text.startswith("/**/", a):
            end = text.find("\n", b)
            if not text[b:len(text) if end < 0 else end].strip():
                out.append((scd.Block(line, line + text.count("\n", a, b), "delimited"), False))
    for block, _only in out:
        d = block.end + 1
        while d < len(lines) and scd._skippable(lines[d], lang):
            d += 1
        if d < len(lines) and lines[d].strip():
            block.decl, block.name = d, scd.decl_name(lines[d], lang)
    return out


def unix(text: str) -> str:
    return text.replace("\r\n", "\n")


def apply(text: str, edits: list) -> str:
    """`scd.apply_edits` on a text whose edits were planned without its carriage returns."""
    lines = text.split("\n")
    for e in edits:
        at = e.at if e.at is not None else (min(e.removed) if e.removed else 0)
        if at < len(lines) and lines[at].endswith("\r"):
            e.insert = [x.rstrip("\r") + "\r" for x in e.insert]
    return scd.apply_edits(text, edits)


def block_edit(rel: str, lines: list[str], block, lang: str, only: bool):
    """The edit that turns one contract doc block into what the strip leaves of it (its tag lines)."""
    indent = re.match(r"[ \t]*", lines[block.start]).group()
    span = range(block.start, block.end + 1)
    if block.kind == "line":
        removed, insert = [], []
        for k in span:
            t = scd.comment_text(lines[k], lang)
            tag = scd.TAG.match(t)
            if scd._kept(t, lang) or (tag and lang == "ts" and not lines[k].lstrip().startswith("///")):
                continue
            removed.append(k)
            if tag and len(t.split()) > 1:
                insert.append(f"{indent}{scd.TAG_PREFIX[lang]} {t}")
    else:
        removed, insert = list(span), [indent + t for t in scd._tags(lines, block, lang)]
        if only:
            insert.append(indent + "pass")
    return scd.Edit(rel, block.start + 1, block.name or "(no declaration)", removed, insert)


# ------------------------------------------------------------------------------------- the contract comments


def comment_texts(root: str, dossier: str) -> set[tuple[str, str]]:
    """(form, words) of each contract comment."""
    return {(m["kind"], norm(m["body"], m["lang"])) for m in contract_comments(root, dossier)
            if not m.get("inline") and norm(m["body"], m["lang"])}


def contract_blocks_in(text: str, rel: str, comments: set[tuple[str, str]], upstream: str) -> list:
    """The doc blocks of `text` that may be a contract comment. Wider than what the filter removes, so the push
    guard refuses a file the filter passed through."""
    lang = scd.lang_of(rel)
    text, upstream = (re.sub(r"\r\n?|[\u2028\u2029]", "\n", t.removeprefix("\ufeff")) for t in (text, upstream))
    lines = text.split("\n")
    blocks = scd.doc_blocks(lines, lang) + [b for b, _only in comment_blocks(text, rel) or []]
    if lang in ("ts", "rust"):  # a `/**` in a string must not swallow the comment after it
        for k, line in enumerate(lines):
            if line.lstrip().startswith("/**"):
                end = next((j for j in range(k, len(lines)) if "*/" in lines[j]), None)
                if end is not None:
                    blocks.append(scd.Block(k, end, "delimited"))
    found = {(b.start, b.end): b for b in blocks if key(lines, b, lang) in comments and not held(lines, b, upstream)}
    return [found[k] for k in sorted(found)]


def leaked(root: str, dossier: str, base: str, ref: str | None) -> list:
    """The contract comments that `ref` (None: the disk) adds over `base`, on whatever declaration they sit."""
    comments = comment_texts(root, dossier)
    out = []
    files = git(root, "diff", "--name-only", "-z", "--diff-filter=AMR", *([base, ref] if ref else [base]))
    for rel in files.split("\0"):
        if not scd.lang_of(rel):
            continue
        full = os.path.join(root, rel)
        text = blob(root, ref, rel) if ref else (read(full) if os.path.isfile(full) else None)
        for b in contract_blocks_in(text or "", rel, comments, unix(blob(root, base, rel) or "")):
            out.append(scd.Edit(rel, b.start + 1, b.name or "(no declaration)",
                                list(range(b.start, b.end + 1)), [], False, b.start))
    return out


def contract_comments(root: str, dossier: str) -> list[dict]:
    """Each doc comment of the dossier's `## Contract` code blocks with the declaration it documents."""
    import dossier_edit
    lines = read(scd.resolve_dossier(root, dossier)).split("\n")
    out: list[dict] = []
    for rel, a, b in dossier_edit.contract_blocks(lines, skipped=[]):
        lang = scd.lang_of(rel)
        if not lang:
            continue
        block = lines[a:b]
        if block and block[0].strip() in (f"// {rel}", f"# {rel}"):
            block = block[1:]
        for d in scd.doc_blocks(block, lang):
            if d.name is None:
                continue
            body = block[d.start:d.end + 1]
            texts = [scd.comment_text(line, lang) for line in body]
            if d.kind == "line" and all(scd._kept(t, lang) or (scd.TAG.match(t) and not body[i].lstrip().startswith("///"))
                                        for i, t in enumerate(texts)):
                continue  # the forms the strip keeps are in the file already
            if d.kind == "delimited" and scd.JSDOC_DIRECTIVE.match(" ".join(t for t in texts if t).strip()):
                continue
            indent = scd._indent(body[0])
            out.append({"file": rel, "lang": lang, "name": d.name, "containers": d.containers, "kind": d.kind,
                        "decl": block[d.decl], "body": [x[indent:] if x[:indent].strip() == "" else x for x in body],
                        "tags": scd._tags(block, d, lang),
                        "nth": sum(1 for x in out if (x["file"], x["name"], x["containers"]) == (rel, d.name, d.containers))})
        for _first, _last, _a, _b, label in scd.inline_docs(rel, "\n".join(block), None):
            out.append({"file": rel, "lang": lang, "name": label, "inline": True})
    return out


def _signature(line: str) -> str:
    return re.sub(r"\s+", " ", line.strip()).rstrip(" {;,:")


def find_decl(lines: list[str], member: dict) -> int | None:
    """The line that declares `member`, or None. A call or a key inside a body has other containers."""
    lang = member["lang"]
    found = [i for i, line in enumerate(lines)
             if scd.decl_name(line, lang) == member["name"] and scd._containers(lines, i, lang) == member["containers"]
             and not line.lstrip().startswith(("//", "*", "/*", "#"))]
    if not found:
        return None
    exact = [i for i in found if _signature(lines[i]) == _signature(member["decl"])]
    pool = exact if exact else found
    if len(pool) == 1:
        return pool[0]
    return pool[member["nth"]] if member["nth"] < len(pool) else None


def renamed_files(root: str, base: str) -> dict[str, str]:
    """{old path: the path it has now}, over the branch's commits."""
    out: dict[str, str] = {}
    log = git(root, "log", "--reverse", "-M", "--diff-filter=R", "--name-status", "--format=", f"{base}..HEAD")
    for line in log.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            old, new = parts[1], parts[2]
            out = {k: (new if v == old else v) for k, v in out.items()}
            out[old] = new
    return out


def renamed_name(root: str, base: str, rel: str, name: str) -> str | None:
    """The new name of a declaration: one commit removed a line holding `name` and added the same line with
    another identifier in its place."""
    log = git(root, "log", "-p", "-M", "--reverse", "--format=%x00", f"{base}..HEAD", "--", rel)
    word = re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])")
    for hunk in re.split(r"(?m)^(?:@@.*|\x00)$", log):
        removed = [x[1:] for x in hunk.split("\n") if x.startswith("-") and not x.startswith("---")]
        added = [x[1:] for x in hunk.split("\n") if x.startswith("+") and not x.startswith("+++")]
        for old in removed:
            if scd.decl_name(old, scd.lang_of(rel)) != name:
                continue
            for new in added:
                got = scd.decl_name(new, scd.lang_of(rel))
                if got and got != name and word.sub(lambda _m: got, old).strip() == new.strip():
                    return got
    return None


def locate(root: str, base: str, member: dict, texts: dict[str, str], renames: dict[str, str]) -> tuple[str, str] | None:
    """(file, name) where `member` is now, or None. `texts` holds the committed forms read so far."""

    def text_of(rel: str) -> str:
        if rel not in texts:
            full = os.path.join(root, rel)
            texts[rel] = read(full) if os.path.isfile(full) else ""
        return texts[rel]

    rel = renames.get(member["file"], member["file"])
    name = member["name"]
    seen = {name}
    while True:
        probe = dict(member, name=name)
        if find_decl(text_of(rel).split("\n"), probe) is not None:
            return rel, name
        changed = git(root, "diff", "--name-only", "--diff-filter=AMR", base).splitlines()
        moved = [f for f in changed if f != rel and scd.lang_of(f) == member["lang"]
                 and find_decl(text_of(f).split("\n"), probe) is not None]
        if len(moved) == 1:
            return moved[0], name
        name = renamed_name(root, base, rel, name) or renamed_name(root, base, member["file"], name)
        if not name or name in seen:
            return None
        seen.add(name)


def insertions(text: str, member: dict, name: str, comments: set[tuple[str, str]]) -> list[str]:
    """The texts that could be `text` with the member's comment above (in Python: inside) its declaration."""
    lines = text.split("\n")
    d = find_decl(lines, dict(member, name=name))
    if d is None:
        return []
    cr = "\r" if lines[d].endswith("\r") else ""
    lang = member["lang"]

    def shifted(indent: str) -> list[str]:
        return [(indent + x if x.strip() else "") + cr for x in member["body"]]

    own = own_tags(lines, comments, lang)

    def placed(at: int, indent: str, stop: int) -> list[str]:
        """The comment at `at`, in place of the contract's tag lines from there to `stop`."""
        return lines[:at] + shifted(indent) + [lines[k] for k in range(at, stop) if k not in own] + lines[stop:]

    if member["kind"] == "docstring":
        end = d
        while end < len(lines) - 1 and not lines[end].rstrip().endswith(":"):
            end += 1
        k = end + 1
        while k < len(lines) and not lines[k].strip():
            k += 1
        body = lines[k] if k < len(lines) else ""
        indent = re.match(r"[ \t]*", body).group()
        if len(indent) <= scd._indent(lines[d]):
            indent = re.match(r"[ \t]*", lines[d]).group() + "    "
        stop = k + tag_run(lines, k)  # the tag lines at the head of the body; the docstring holds the contract's again
        at = next((x for x in range(k, stop) if x in own), end + 1)
        out = [placed(at, indent, max(at, stop))]
        rest = at + len(member["body"])
        if rest < len(out[0]) and out[0][rest].strip() == "pass":  # the strip wrote it into an emptied body
            out.append(out[0][:rest] + out[0][rest + 1:])
        return ["\n".join(x) for x in out]
    top_of_run = d
    while top_of_run > 0 and (scd._skippable(lines[top_of_run - 1], lang)
                              or lines[top_of_run - 1].lstrip().startswith(scd.TAG_PREFIX[lang])):
        top_of_run -= 1
    at = next((k for k in range(top_of_run, d) if k in own), top_of_run)
    indent = re.match(r"[ \t]*", lines[d]).group()
    return ["\n".join(placed(at, indent, d))]


def has_own_comment(stripper: Stripper, rel: str, text: str, member: dict, name: str) -> bool:
    """True when the member carries a doc comment that is neither the contract's nor the base's."""
    lines = unix(text).split("\n")
    d = find_decl(lines, dict(member, name=name))
    theirs = stripper.upstream(rel)
    return any(b.decl == d and b.kind != "line" and not held(lines, b, theirs)
               and key(lines, b, member["lang"]) not in stripper.comments
               for b in scd.doc_blocks(lines, member["lang"]))


def with_comments(stripper: Stripper, texts: dict[str, str],
                  placed: list[tuple[dict, str, str]]) -> tuple[dict[str, str], list[str]]:
    """`texts` (with no contract comment) with each placed comment, and the `NOT-RESTORED` lines."""
    out = dict(texts)
    missing = []
    for member, rel, name in placed:
        if has_own_comment(stripper, rel, out[rel], member, name):
            missing.append(f"NOT-RESTORED {rel} {name} — the member has a comment of its own, left as it is; "
                           f"read the contract in the dossier's `## Contract`")
            continue
        lang, held_words = member["lang"], stripper.comments
        want = without_tags(stripper.clean(rel, out[rel]), held_words, lang)  # an amended tag line may change
        for candidate in insertions(out[rel], member, name, held_words):
            if without_tags(stripper.clean(rel, candidate), held_words, lang) == want:
                out[rel] = candidate
                break
        else:
            missing.append(f"NOT-RESTORED {rel} {name} — the comment does not go back exactly; "
                           f"read it in the dossier's `## Contract`")
    return out, missing


def view(root: str, rel: str, text: str) -> str:
    """`text`, a version of `rel` that holds no body yet (a stub read at the contract commit), with the current
    contract comments: what a test author reads in a later round. Unchanged where nothing was restored."""
    state = load_state(root)
    if not state:
        return text
    stripper = Stripper(root, state)
    cleaned = {rel: stripper.broad(rel, text)}
    placed = [(m, rel, m["name"]) for m in contract_comments(root, state["dossier"])
              if m["file"] == rel and not m.get("inline") and find_decl(cleaned[rel].split("\n"), m) is not None]
    return with_comments(stripper, cleaned, placed)[0][rel]


# ------------------------------------------------------------------------------------- the configuration


def common_dir(root: str) -> str:
    return os.path.realpath(os.path.join(root, git(root, "rev-parse", "--git-common-dir").strip()))


def git_dir(tree: str) -> str:
    return os.path.realpath(git(tree, "rev-parse", "--absolute-git-dir").strip())


def filter_command(dossier: str) -> str:
    """The shell line git runs as the filter process. It fails, and says how to repair, when the plugin moved."""
    script = shlex.quote(os.path.join(HERE, "restore_contract_docs.py"))
    gone = (f"{FILTER}: the filter script is gone (the plugin moved or was updated). Repair: run "
            f"scripts/restore_contract_docs.py of the installed plugin with: --root . --dossier {dossier}")
    python = shlex.quote(sys.executable)
    return (f'test -f {script} || {{ echo {shlex.quote(gone)} >&2; exit 1; }}; '
            f'py={python}; test -x "$py" || py=python3; exec "$py" {script} --root . --filter-process')


def set_value(root: str, where: list[str], key: str, value: str) -> None:
    """Write a configuration value only when it differs: parallel runs share the repository's config lock."""
    if git(root, "config", *where, "--get-all", key, check=False).rstrip("\n") != value:
        git(root, "config", *where, "--replace-all", key, value)


def wire(root: str, tree: str) -> bool:
    """Define the filter for the worktree `tree` when it has a state, else take its definition away."""
    where = git_dir(tree)
    key = "includeIf.gitdir:" + re.sub(r"([*?\[\\])", r"\\\1", where) + ".path"
    config = os.path.join(where, CONFIG)
    state = load_state(tree)
    if not state:
        if git(root, "config", "--local", "--get-all", key, check=False):
            git(root, "config", "--local", "--unset-all", key)
        if os.path.isfile(config):
            os.remove(config)
        return False
    for name, value in (("process", filter_command(state["dossier"])), ("required", "true")):
        set_value(root, ["-f", config], f"filter.{FILTER}.{name}", value)
    set_value(root, ["--local"], key, config)
    return True


def sync_config(root: str) -> None:
    """Make the includes and the attributes block match the states of the repository's worktrees. The block names
    every source extension, so a comment moved into a new file is stripped too."""
    restored = False
    for tree in worktree_roots(root):
        restored = wire(root, tree) or restored
    for line in git(root, "config", "--local", "--get-regexp", r"^includeif\..*\.path$", check=False).splitlines():
        key, _, value = line.partition(f".path ")
        if os.path.basename(value) == CONFIG and not os.path.isfile(value):  # its worktree was deleted
            git(root, "config", "--local", "--unset-all", key + ".path", check=False)
    attributes = os.path.join(common_dir(root), "info", "attributes")
    old = read(attributes) if os.path.isfile(attributes) else ""
    kept = re.sub(rf"(?ms)^{re.escape(BEGIN)}.*?^{re.escape(END)}[^\n]*\n", "", old)
    created = f"{BEGIN} created" in old or not os.path.isfile(attributes)
    newline_added = f"{BEGIN} newline" in old
    if restored:
        if kept and not kept.endswith("\n"):
            kept, newline_added = kept + "\n", True
        marks = (" created" if created else "") + (" newline" if newline_added else "")
        block = [BEGIN + marks] + [f"*{ext} filter={FILTER}" for ext in sorted(scd.LANG_BY_EXT)] + [END]
        os.makedirs(os.path.dirname(attributes), exist_ok=True)
        write(attributes, kept + "\n".join(block) + "\n")
    elif BEGIN in old:
        if newline_added:
            kept = kept[:-1]
        if created and not kept:
            os.remove(attributes)
        else:
            write(attributes, kept)


def refresh(root: str, rel: str) -> None:
    """Record the file's new size in the index when git stores for it what the index holds already: git reads a
    size change as a modification without running the filter."""
    staged = git(root, "rev-parse", "-q", "--verify", f":{rel}", check=False)
    if staged and staged == git(root, "hash-object", f"--path={rel}", "--", rel, check=False):
        git(root, "add", "--", f":(literal){rel}")


def filtered_by_another(root: str) -> list[str]:
    """`path (filter)` for each source file that has a git filter of the repository's own."""
    files = [f for f in git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
             if scd.lang_of(f)]
    p = subprocess.run(["git", "-C", root, "check-attr", "-z", "--stdin", "filter"], capture_output=True,
                       input="".join(f + "\0" for f in files).encode("utf-8", "surrogateescape"))
    got = p.stdout.decode("utf-8", "surrogateescape").split("\0")
    return [f"{got[i]} ({got[i + 2]})" for i in range(0, len(got) - 2, 3)
            if got[i + 2] not in ("unspecified", "unset", FILTER)]


# ------------------------------------------------------------------------------------- the runs


def restore(root: str, dossier: str, base: str | None = None) -> list[str]:
    """Restore the worktree at `root`; the lines to print. Running it again changes nothing."""
    import repo_profile
    if repo_profile.get(root, "contract_docs") != "strip_before_push":
        return ["CONTRACT-DOCS: nothing to restore (contract_docs: persistent keeps the comments in the code)"]
    root = top(root)
    dossier = os.path.abspath(scd.resolve_dossier(root, dossier))
    old = load_state(root) or {}
    if old:
        sync_config(root)  # first: a filter that points at a moved plugin fails every git command below
    state = {"dossier": dossier, "base": base or old.get("base") or scd.default_base(root)}
    state["texts"] = sorted(comment_texts(root, dossier) | {tuple(x) for x in old.get("texts") or []})
    stripper = Stripper(root, state)
    members = contract_comments(root, dossier)
    names = scd._by_file(scd.contract_surface(root, dossier))
    out: list[str] = []
    renames = renamed_files(root, stripper.base)
    texts: dict[str, str] = {}
    placed = []
    for member in members:
        if member.get("inline"):
            out.append(f"NOT-RESTORED {member['file']} {member['name']} — a comment inside a line of code; "
                       f"read it in the dossier's `## Contract`")
            continue
        found = locate(root, stripper.base, member, texts, renames)
        if not found:
            out.append(f"NOT-RESTORED {member['file']} {member['name']} — no such member in this branch now")
            continue
        placed.append((member, *found))
    unstripped = set()
    committed: dict[str, str] = {}
    for rel in sorted({p[1] for p in placed}):
        head = scd.show(root, "HEAD", rel)
        was = next(p[0]["file"] for p in placed if p[1] == rel)
        if head is not None and scd.leftover_text(rel, head, scd.show(root, stripper.base, rel),
                                                  names.get(rel) or names.get(was)):
            unstripped.add(rel)
            out.append(f"SKIP {rel} — HEAD still carries contract comments: the strip has not run on this file")
            continue
        committed[rel] = stripper.clean(rel, read(os.path.join(root, rel)))
    placed = [p for p in placed if p[1] in committed]
    if not placed and not old:
        return out + ["CONTRACT-DOCS: nothing to restore"]
    others = filtered_by_another(root)
    if others:
        raise SetupError(f"the repository filters source files already ({', '.join(others[:3])}): "
                         f"a second filter cannot be set")
    new, missing = with_comments(stripper, committed, placed)
    out += missing
    write(state_path(root), json.dumps(state))
    sync_config(root)
    for rel, text in new.items():
        if text != read(os.path.join(root, rel)):
            write(os.path.join(root, rel), text)
        if git(root, "check-attr", "filter", "--", rel).rstrip("\n").rsplit(": ", 1)[-1] != FILTER:
            raise SetupError(f"{rel}: the filter attribute did not take; run --remove and do not commit")
        refresh(root, rel)
    return out + [f"CONTRACT-DOCS: restored {len(placed) - len(missing)} comment(s) in "
                  f"{len({p[1] for p in placed})} file(s), outside every commit"]


def restore_like(source: str, tree: str) -> list[str]:
    """Restore `tree` (a package worktree, or `source` again after a merge) when `source` is restored."""
    state = load_state(source)
    return restore(tree, state["dossier"], state.get("base")) if state else []


def remove(root: str) -> list[str]:
    root = top(root)
    state = load_state(root)
    left: list[str] = []
    if state:
        sync_config(root)  # a filter that points at a moved plugin fails the git commands below
        stripper = Stripper(root, state)
        for rel in stripper.candidates():
            full = os.path.join(root, rel)
            was = read(full)
            text = stripper.clean(rel, was)
            if text != was:
                write(full, text)
            refresh(root, rel)
            if stripper.broad(rel, text) != text:
                left.append(f"LEFT {rel} — a doc comment that is not the contract's words stays in the file; "
                            f"lint refuses it: delete it before you commit")
        os.remove(state_path(root))
    sync_config(root)
    return left + ["CONTRACT-DOCS: removed the restored comments and this worktree's part of the filter" if state
                   else "CONTRACT-DOCS: nothing restored here"]


def committed_bytes(root: str, files: dict[str, bytes]) -> dict[str, bytes]:
    """`files` as `git add` stores them in a restored worktree (unchanged elsewhere)."""
    state = load_state(root)
    if not state:
        return files
    stripper = Stripper(top(root), state)
    return {rel: stripper.clean(rel, data.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")
            for rel, data in files.items()}


def cleanup(root: str) -> None:
    """After a worktree is removed: drop what no worktree's state needs any more."""
    attributes = os.path.join(common_dir(root), "info", "attributes")
    if os.path.isfile(attributes) and BEGIN in read(attributes):
        sync_config(root)


def put_back(root: str, rel: str, now: str, stripped: str, text: str) -> str | None:
    """`now` (a file the caller rewrote) with the comments `text` had over `stripped`, or None when the two
    changes overlap: then `text` is kept in the git directory and named."""
    with tempfile.TemporaryDirectory() as td:
        names = [os.path.join(td, x) for x in ("now", "stripped", "text")]
        for name, content in zip(names, (now, stripped, text)):
            write(name, content)
        p = subprocess.run(["git", "merge-file", "-p", "-q", *names], capture_output=True)
    if p.returncode == 0:
        return p.stdout.decode("utf-8", "surrogateescape")
    kept = os.path.join(git_dir(root), "asd-contract-docs.saved", rel)
    os.makedirs(os.path.dirname(kept), exist_ok=True)
    write(kept, text)
    print(f"CONTRACT-DOCS: {rel} was rewritten where its comments were; the text before is in {kept}")
    return None


@contextlib.contextmanager
def suspended(root: str):
    """The restored comments out of the files while the caller reads the tree (lint sees what a commit holds).
    A terminating signal still puts them back; after a kill, run the restore again."""
    state = load_state(root)
    if not state:
        yield
        return
    root = top(root)
    sync_config(root)
    stripper = Stripper(root, state)
    saved: dict[str, tuple[str, str]] = {}

    def stop(number, _frame):
        raise SystemExit(128 + number)

    handlers = {}
    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGTERM, signal.SIGHUP):
            handlers[number] = signal.signal(number, stop)
    try:
        for rel in stripper.candidates():
            full = os.path.join(root, rel)
            text = read(full)
            stripped = stripper.clean(rel, text)
            if stripped != text:
                saved[rel] = (text, stripped)
                write(full, stripped)
                refresh(root, rel)
        yield
    finally:
        changed = False
        for rel, (text, stripped) in saved.items():
            full = os.path.join(root, rel)
            now = read(full) if os.path.isfile(full) else None
            if now is not None and now != stripped:
                text = put_back(root, rel, now, stripped, text)
            changed = changed or now is None or text is None
            if now is not None and text is not None:
                write(full, text)
                refresh(root, rel)
        for number, handler in handlers.items():
            signal.signal(number, handler)
        if changed:  # a fixer removed a file, or rewrote where a comment was: place the comments anew
            for line in restore(root, state["dossier"], state.get("base")):
                print(line)


def read_packet(stream) -> bytes | None:
    """One pkt-line's data, None for a flush packet. EOFError when git is done."""
    head = stream.read(4)
    if len(head) < 4:
        raise EOFError
    size = int(head, 16)
    return None if size == 0 else stream.read(size - 4)


def read_list(stream) -> list[bytes]:
    out = []
    while (packet := read_packet(stream)) is not None:
        out.append(packet)
    return out


def write_list(stream, packets: list[bytes]) -> None:
    for data in packets:
        stream.write(b"%04x" % (len(data) + 4) + data)
    stream.write(b"0000")
    stream.flush()


def filter_process(root: str) -> int:
    """git's long-running filter protocol, version 2: one process for all the files of one git command."""
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    root = os.path.abspath(root)
    read_list(inp)
    write_list(out, [b"git-filter-server\n", b"version=2\n"])
    read_list(inp)
    write_list(out, [b"capability=clean\n", b"capability=smudge\n"])
    stripper = None
    while True:
        try:
            meta = dict(p.removesuffix(b"\n").split(b"=", 1) for p in read_list(inp))
        except EOFError:
            return 0
        data = b"".join(read_list(inp))
        rel = meta.get(b"pathname", b"").decode("utf-8", "surrogateescape")
        try:
            if meta.get(b"command") == b"clean":
                if stripper is None and (state := load_state(root)):
                    stripper = Stripper(root, state)
                if stripper:
                    data = stripper.clean(rel, data.decode("utf-8", "surrogateescape")).encode(
                        "utf-8", "surrogateescape")
        except Exception as err:  # noqa: BLE001 - `required`: git fails on this file and stores nothing
            print(f"restore_contract_docs: FAILED on {rel} — {err}", file=sys.stderr, flush=True)
            write_list(out, [b"status=error\n"])
            continue
        write_list(out, [b"status=success\n"])
        write_list(out, [data[i:i + 65516] for i in range(0, len(data), 65516)])
        write_list(out, [])


# ------------------------------------------------------------------------------------- selftest


BASE = "export function keep(a: number): number {\n  return a\n}\n"
STRIPPED = BASE + """
// @invariant the result is never NaN
export function add(a: number, b: number): number {
  return a + b
}

export class Box {
  size(): number {
    return 0
  }
}

export function gone(): void {}
"""
DOSSIER = """---
id: W-9
---
## Contract

### `src/a.ts`

```ts
/**
 * Adds two numbers.
 * @invariant the result is never NaN
 */
export function add(a: number, b: number): number;

export class Box {
  /** The number of items, zero for a new box. */
  size(): number;
}

/** Never there again. */
export function gone(): void;
```

## Work packages
"""
ROUTE = "app/(group)/[id]/m.py"
PY = "def f(x):\n    # @invariant x is never mutated\n    return x\n\n\ndef g():\n    pass\n"
PY_DOSSIER = ('\n### `' + ROUTE + '`\n\n```python\ndef f(x):\n    """Rounds half-up.\n\n    @invariant x is never mutated\n'
              '    """\n\ndef g():\n    """Only a stub."""\n```\n')


UNFILTERED = ("-c", f"filter.{FILTER}.process=", "-c", f"filter.{FILTER}.required=false")


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        if not ok:
            bad.append(name)
            print(f"FAIL  {name}  {detail}")

    with tempfile.TemporaryDirectory() as td:
        td = os.path.realpath(td)
        repo, other = os.path.join(td, "repo"), os.path.join(td, "repo-other")
        saved = dict(os.environ)
        os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                          GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
                          GIT_EDITOR="true", ASD_PROFILES_DIR=os.path.join(td, "none"))
        os.environ.pop("ASD_PROFILE", None)
        try:
            def g(*a: str, at: str = repo) -> str:
                return git(at, *a)

            def put(rel: str, text: str, at: str = repo) -> None:
                os.makedirs(os.path.dirname(os.path.join(at, rel)), exist_ok=True)
                write(os.path.join(at, rel), text)

            def get(rel: str, at: str = repo) -> str:
                return read(os.path.join(at, rel))

            def commit(message: str) -> None:
                g("add", "-A")
                g("commit", "-q", "--no-gpg-sign", "-m", message)

            def fresh(rel: str) -> None:  # `reset --hard` leaves a file the filter calls clean
                os.remove(os.path.join(repo, rel))
                g("checkout", "-q", "HEAD", "--", rel)

            def config() -> tuple[str, str]:
                attributes = os.path.join(repo, ".git", "info", "attributes")
                return get(".git/config"), read(attributes) if os.path.isfile(attributes) else "(none)"

            os.makedirs(repo)
            g("init", "-q", "-b", "main")
            put("src/a.ts", BASE)
            put(".gitignore", "d.md\n")
            commit("base")
            g("update-ref", "refs/remotes/origin/main", "HEAD")
            g("checkout", "-q", "-b", "feat/W-9-x")
            put("src/a.ts", STRIPPED)
            put(ROUTE, PY)
            put("d.md", DOSSIER.replace("## Work packages", PY_DOSSIER + "\n## Work packages"))
            commit("build, stripped")
            dossier = os.path.join(repo, "d.md")
            check("persistent: a no-op", "persistent" in restore(repo, dossier)[0] and get("src/a.ts") == STRIPPED)
            prof = os.path.join(td, "p.json")
            write(prof, json.dumps({"contract_docs": "strip_before_push", "branches": {"base": "main", "release": None}}))
            os.environ["ASD_PROFILE"] = prof
            before = config()
            said = restore(repo, dossier)
            a, py = get("src/a.ts"), get(ROUTE)
            check("restore: the comments are in the working tree, the tags in their block once",
                  "Adds two numbers." in a and "The number of items" in a and "// @invariant" not in a
                  and "Rounds half-up." in py and "Only a stub." in py, said + [a, py])
            check("restore: git status shows nothing to commit", g("status", "--porcelain") == "", g("status", "--porcelain"))
            restore(repo, dossier)
            check("restore: a second run changes nothing", (get("src/a.ts"), get(ROUTE)) == (a, py)
                  and g("status", "--porcelain") == "")
            put("src/a.ts", a.replace("return a + b", "return b + a"))
            commit("edit a restored file")
            head = g("show", "HEAD:src/a.ts")
            check("commit: it holds the edit and no contract comment",
                  head == STRIPPED.replace("return a + b", "return b + a"), head)
            r = subprocess.run([sys.executable, os.path.join(HERE, "strip_contract_docs.py"), "--root", repo,
                                "--dossier", dossier, "--base", "main", "--check"], capture_output=True, text=True)
            check("strip --check proves the head holds no contract comment", r.returncode == 0, r.stdout + r.stderr)
            with suspended(repo):
                check("suspended: the files are what a commit holds", "Adds two numbers." not in get("src/a.ts"))
            check("suspended: the comments come back", "Adds two numbers." in get("src/a.ts")
                  and g("status", "--porcelain") == "")
            g("worktree", "add", "-q", "-b", "other", other, "main")
            put("src/a.ts", "/** Another run's stub. */\nexport function add(): void {}\n", at=other)
            g("add", "-A", at=other)
            check("another worktree: its contract commit keeps its comments",
                  "Another run's stub" in g("show", ":src/a.ts", at=other))
            g("reset", "-q", "--hard", at=other)
            # merge and rebase with the mechanism on
            g("checkout", "-q", "-b", "side", "main", at=other)
            put("side.txt", "side\n", at=other)
            g("add", "-A", at=other)
            g("commit", "-q", "--no-gpg-sign", "-m", "side", at=other)
            put("src/a.ts", BASE.replace("return a", "return a * 1"), at=other)
            g("commit", "-q", "--no-gpg-sign", "-am", "upstream edits the contract file", at=other)
            g("merge", "--no-edit", "--no-gpg-sign", "side")
            restore(repo, dossier)
            check("merge: works, and a restore after it puts the comments back",
                  "a * 1" in get("src/a.ts") and "Adds two numbers." in get("src/a.ts")
                  and "Adds two numbers." not in g("show", "HEAD:src/a.ts") and g("status", "--porcelain") == "")
            put("later.txt", "later\n", at=other)
            g("add", "-A", at=other)
            g("commit", "-q", "--no-gpg-sign", "-m", "later", at=other)
            g("rebase", "--no-gpg-sign", "side")
            restore(repo, dossier)
            check("rebase: works with the mechanism on", "Adds two numbers." in get("src/a.ts")
                  and os.path.isfile(os.path.join(repo, "later.txt")) and g("status", "--porcelain") == "")
            # a renamed member, a renamed file, a member that is gone
            put("src/a.ts", get("src/a.ts").replace("export function add(", "export function sum(")
                .replace("export function gone(): void {}\n", ""))
            commit("rename add, drop gone")
            check("renaming a restored member commits no comment",
                  "Adds two" not in g("show", "HEAD:src/a.ts"), g("show", "HEAD:src/a.ts"))
            g("mv", ROUTE, "app/moved.py")
            commit("move")
            said = restore(repo, dossier)
            a = get("src/a.ts")
            check("renamed member: its comment is above the new name", "*/\nexport function sum(" in a, a)
            check("renamed file: the comments follow", "Rounds half-up." in get("app/moved.py"), said)
            put("src/new_home.ts", "/** Never there again. */\nexport function moved(): void {}\n")
            g("add", "src/new_home.ts")
            check("a comment in a file restore never touched is stripped too",
                  "Never there again" not in g("show", ":src/new_home.ts"))
            g("reset", "-q", "--", "src/new_home.ts")
            os.remove(os.path.join(repo, "src/new_home.ts"))
            check("a member that is gone is reported", any("NOT-RESTORED src/a.ts gone" in x for x in said)
                  and "Never there again" not in a, (said, a))
            check("after renames: status is clean", g("status", "--porcelain") == "", g("status", "--porcelain"))
            put("src/a.ts", a.replace("Adds two numbers.", "Adds two numbers, edited."))
            g("add", "-A")
            check("an edited comment is not the contract's words: it is stored as it is",
                  "Adds two numbers, edited." in g("show", ":src/a.ts"))
            g("reset", "-q", "--", "src/a.ts")
            fresh("src/a.ts")
            restore(repo, dossier)
            put("d.md", DOSSIER.replace("zero for a new box", "one for a new box")
                .replace("## Work packages", PY_DOSSIER + "\n## Work packages"))
            restore(repo, dossier)
            check("an amended member gets the amended comment", "one for a new box" in get("src/a.ts")
                  and g("status", "--porcelain") == "")
            stub = view(repo, "src/a.ts", "/**\n * Old words.\n */\nexport function add(a: number, b: number): number;\n")
            check("view: a stub read at the contract commit gets the current comment",
                  "Adds two numbers." in stub and "Old words" not in stub, (stub, load_state(repo), contract_comments(repo, dossier)[:1]))
            remove(repo)
            check("remove: the tree and the configuration are as they were",
                  config() == before and "Adds two numbers" not in get("src/a.ts")
                  and "Rounds" not in get("app/moved.py") and g("status", "--porcelain") == "",
                  (config() == before, g("status", "--porcelain"), get("src/a.ts"), get("app/moved.py")))
            restore(repo, dossier)
            put(".git/" + STATE, "not json")
            put("src/a.ts", get("src/a.ts") + "// more\n")
            r = subprocess.run(["git", "-C", repo, "add", "src/a.ts"], capture_output=True, text=True)
            check("a filter that fails stops git add", r.returncode != 0, r.stderr)
            os.remove(os.path.join(repo, ".git", STATE))
            cleanup(repo)
            g("reset", "-q", "--hard")
            restore(repo, dossier)
            # a session's own comments are never deleted from disk; an ordinary comment is committed
            was = get("src/a.ts")
            own = ("\n// retry: the upstream API is flaky\nconst retries = 3\n"
                   "\n/** A helper doc of the session's own. */\nfunction helper(): void {}\n")
            put("src/a.ts", was + own)
            restore(repo, dossier)
            check("restore keeps every comment the contract does not hold", own in get("src/a.ts"), get("src/a.ts"))
            g("add", "src/a.ts")
            staged = g("show", ":src/a.ts")
            check("commit: every comment the contract does not hold is stored", staged.endswith(own), staged)
            said = remove(repo)
            check("remove keeps them too, and names the doc comment it left",
                  own in get("src/a.ts") and any(x.startswith("LEFT src/a.ts") for x in said), said)
            g("reset", "-q", "--hard")
            restore(repo, dossier)
            # a comment the session rewrote stays on disk, and the member gets no second one
            put("src/a.ts", get("src/a.ts").replace("Adds two numbers", "Adds both numbers"))
            said = restore(repo, dossier)
            check("an edited comment is kept and reported",
                  "Adds both" in get("src/a.ts") and "Adds two numbers." not in get("src/a.ts")
                  and any("comment of its own" in x for x in said), said)
            fresh("src/a.ts")
            restore(repo, dossier)
            # no other worktree runs anything for the filter
            check("another worktree: the filter is not defined there",
                  git(other, "config", "--get", f"filter.{FILTER}.process", check=False) == ""
                  and git(repo, "config", "--get", f"filter.{FILTER}.required", check=False).strip() == "true")
            third = os.path.join(td, "repo-third")
            g("worktree", "add", "-q", "--detach", third, "HEAD")
            restore(third, dossier, "main")
            shutil.rmtree(third)
            g("worktree", "prune")
            cleanup(repo)
            check("a worktree deleted without --remove leaves no include behind",
                  "repo-third" not in get(".git/config"), get(".git/config"))
            # the plugin moved: git add fails with the repair, and a restore from the new place repairs it
            plug = os.path.join(td, "plug")
            for part in ("scripts", "config"):
                shutil.copytree(os.path.join(HERE, "..", part), os.path.join(plug, part))
            def run(folder: str) -> subprocess.CompletedProcess:
                return subprocess.run([sys.executable, os.path.join(folder, "scripts", "restore_contract_docs.py"),
                                       "--root", repo, "--dossier", dossier], capture_output=True, text=True)

            run(plug)
            os.rename(plug, plug + "2")
            put("src/a.ts", get("src/a.ts") + "// more\n")
            r = subprocess.run(["git", "-C", repo, "add", "src/a.ts"], capture_output=True, text=True)
            check("a moved plugin: git add fails and says how to repair",
                  r.returncode != 0 and "Repair:" in r.stderr, r.stderr)
            r = run(plug + "2")
            check("a moved plugin: restore repairs the filter",
                  r.returncode == 0 and g("add", "src/a.ts") == "" and "Adds two" not in g("show", ":src/a.ts"),
                  r.stdout + r.stderr)
            g("reset", "-q", "--hard")
            restore(repo, dossier)
            # CRLF files: the base's own comment stays, the line endings stay
            kept = "/**\n * The base's own words.\n */\nexport function old(): void {}\n"
            g("config", "core.autocrlf", "true")
            put("src/c.ts", kept.replace("\n", "\r\n"))
            g(*UNFILTERED, "add", "src/c.ts")  # the comment is HEAD's own
            g("commit", "-q", "--no-gpg-sign", "-m", "crlf")
            put("src/c.ts", get("src/c.ts")
                + "\r\n/** Never there again. */\r\nexport function gone(): void {}\r\n// tail\r\n")
            state = load_state(repo)
            clean = Stripper(repo, state).clean("src/c.ts", get("src/c.ts"))
            check("CRLF: the contract comment goes, the other comments and line endings stay",
                  clean == (kept + "\nexport function gone(): void {}\n// tail\n").replace("\n", "\r\n"),
                  repr(clean))
            g("config", "--unset", "core.autocrlf")
            g("reset", "-q", "--hard", "HEAD~1")
            restore(repo, dossier)
            # a file larger than one protocol packet
            big = "".join(f"export const big{i} = {i}\n" for i in range(9000))
            put("src/big.ts", "/** Never there again. */\nexport const first = 0\n" + big)
            g("add", "src/big.ts")
            check("a file of several packets is filtered whole", g("show", ":src/big.ts") == "export const first = 0\n" + big)
            g("rm", "-q", "-f", "src/big.ts")
            # a fixer that rewrites a file during a gate run loses no comment of the session
            put("src/a.ts", get("src/a.ts") + "\n/** The session's helper. */\nfunction helper(): void {}\n")
            with suspended(repo):
                put("src/a.ts", get("src/a.ts").replace("return a * 1", "return a * 2"))
            got = get("src/a.ts")
            check("suspended: a rewritten file keeps the fix and every comment",
                  "a * 2" in got and "The session's helper." in got and got.count("Adds two numbers.") == 1, got)
            fresh("src/a.ts")
            restore(repo, dossier)
            # a killed gate run puts the comments back
            code = ("import os, signal, sys; sys.path.insert(0, sys.argv[1]); import restore_contract_docs as r\n"
                    "with r.suspended(sys.argv[2]): os.kill(os.getpid(), signal.SIGTERM)\n")
            r = subprocess.run([sys.executable, "-c", code, HERE, repo], capture_output=True, text=True)
            check("suspended: SIGTERM still puts the comments back",
                  r.returncode == 143 and "Adds two numbers." in get("src/a.ts"), (r.returncode, r.stderr))
            # a comment committed around the filter is found, on whatever declaration it sits
            put("src/b.ts", "/** Adds two numbers, plain. */\nexport function other(): void {}\n")
            put("src/b.ts", "/**\n * Adds two numbers.\n * @invariant the result is never NaN\n */\n"
                            "export function other(): void {}\n")
            g(*UNFILTERED, "add", "src/b.ts")
            g("commit", "-q", "--no-gpg-sign", "-m", "around the filter")
            r = subprocess.run([sys.executable, os.path.join(HERE, "strip_contract_docs.py"), "--root", repo,
                                "--dossier", dossier, "--base", "main", "--check"], capture_output=True, text=True)
            check("strip --check finds a contract comment that moved off the surface",
                  r.returncode == 1 and "src/b.ts" in r.stdout, r.stdout + r.stderr)
            g("reset", "-q", "--hard", "HEAD~1")
            put("d.md", read(dossier).replace("@invariant the result is never NaN", "@invariant the result is finite"))
            said = restore(repo, dossier)
            a = get("src/a.ts")
            check("an amended tag restores, and the old tag line goes from the file",
                  "the result is finite" in a and "never NaN" not in a, (said, a))
            check("an amended tag changes only the tag line of the commit",
                  g("diff", "--numstat").split()[:2] == ["1", "1"], g("diff"))
            selftest_bytes(check, repo, dossier)
            selftest_tags(check, repo, dossier)
        finally:
            os.environ.clear()
            os.environ.update(saved)
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


def selftest_tags(check, repo: str, dossier: str) -> None:
    """A committed tag line the contract comment does not hold is neither replaced nor dropped."""
    g = functools.partial(git, repo)
    remove(repo)
    g("reset", "-q", "--hard")
    write(dossier, read(dossier).replace("@invariant the result is finite", "@invariant the result is never NaN"))
    other, mine = "// @invariant callers hold the lock\n", "    # @external-contract api: ids are stable\n"
    ts, py = os.path.join(repo, "src/a.ts"), os.path.join(repo, "app/moved.py")
    write(ts, read(ts).replace("export function sum(", other + "export function sum(")
          .replace("export class Box {\n", "export class Box {\n  // @invariant never negative\n"))
    write(py, read(py).replace("def g():\n", "def g():\n" + mine))
    g("add", "src/a.ts", "app/moved.py")
    g("commit", "-q", "--no-gpg-sign", "-m", "tags of the file's own")
    said = restore(repo, dossier)
    a, b = read(ts), read(py)
    check("restore keeps a tag line the contract does not hold",
          other in a and "never negative" in a and "ids are stable" in b and "Adds two numbers." in a
          and "Only a stub." in b and g("status", "--porcelain") == "", (said, a, b, g("status", "--porcelain")))
    remove(repo)
    check("remove gives the committed file back", g("status", "--porcelain") == "", g("diff"))
    g("reset", "-q", "--hard", "HEAD~1")


def selftest_bytes(check, repo: str, dossier: str) -> None:
    """What `git add` stores, byte for byte: the input without the contract comments, and nothing else."""
    g = functools.partial(git, repo)
    g("reset", "-q", "--hard")
    restore(repo, dossier)
    gone, add = "/** Never there again. */\n", "/**\n * Adds two numbers.\n * @invariant the result is never NaN\n */\n"
    tag = "// @invariant the result is never NaN\n"
    same = {
        "s/other.ts": "/** A helper of the session's own. */\nfunction helper() {}\n",
        "s/line.ts": "// Never there again.\n// promise: W-9/edge\nconst a = 1\n",
        "s/template.ts": f"const t = `\n{gone}`\nconst u = `a ${{ `{{` }}\n{gone}b`\n",
        "s/open.ts": "const s = `\n/**\n`\n",
        "s/regex.ts": f"const r = /[/*]\"'`/g\nconst s = `\n{gone}`\n",
        "s/outer.ts": f"/* disabled:\n{gone}const z = 1\n",
        "s/jsx.tsx": f"const j = (\n  <pre>\n{gone}  </pre>\n)\nconst k = <p>a ` b</p>\nconst m = `\n{gone}`\n",
        "s/code.ts": gone[:-1] + " export const k = 1\n",
        "s/nul.ts": "\0\n" + gone,
        "s/lone.ts": "a\r" + gone,
        "s/m.py": f's = \'\'\'\ndef g():\n    """Only a stub."""\n\'\'\'\ndef f(): return 1\nif f:\n    """Only a stub."""\n',
        "s/l.rs": f'const S: &str = r#"\n{gone}"#;\nconst C: &CStr = cr"\\";\nconst D: &str = "\n{gone}";\n/* a /* b */\n{gone}*/\n',
        "s/l.cs": 'var s = @"\n/// Never there again.\n";\nvar r = """\n/// Never there again.\n""";\n',
        "s/v.cs": 'var q = @"""";\nvar s = @"\n/// Never there again.\n""";\n',
        "s/control.ts": f"if (a) /`/.test(s)\nfor await (const b of c) /'/.test(b)\nconst t = `\n{gone}`\n",
        "s/latin.py": 'def h():\n    """Caf\udce9."""\n',
    }
    changed = {
        "s/end.ts": ("const a = 1\n" + gone[:-1], "const a = 1\n"),
        "s/crlf.ts": ("const a = 1\r\n" + gone[:-1], "const a = 1\r\n"),
        "s/bom.ts": ("\ufeff" + add + "const a = 1", "\ufeff" + tag + "const a = 1"),
        "s/two.ts": (gone + "const a = 1\n" + gone + "const b = 1\n", "const a = 1\nconst b = 1\n"),
        "s/bad.ts": ("\udcc3(\n" + gone + "x\n", "\udcc3(\nx\n"),
        "s/- \"q' é.ts": (gone + "x\n", "x\n"),
        "s/stub.py": ('def g():\n    """Only a stub."""\n', "def g():\n    pass\n"),
        "s/divide.tsx": ('const a = f((b - c) / d) + "x" // e\nconst g = h[0] / 2 + `${i}`\n' + gone + "x\n",
                         'const a = f((b - c) / d) + "x" // e\nconst g = h[0] / 2 + `${i}`\nx\n'),
        "s/typed.tsx": ('const g = <Grid<Row, "a>" | (() => void)> rows={r}>\n  a ` b\n</Grid>\n' + gone + "x\n",
                        'const g = <Grid<Row, "a>" | (() => void)> rows={r}>\n  a ` b\n</Grid>\nx\n'),
        "s/generic.tsx": ("const f = <const T extends string>(a: T) => a\n" + gone + "x\n",
                          "const f = <const T extends string>(a: T) => a\nx\n"),
        "s/swallow.ts": ("const s = `\n/**\n`\n" + gone, "const s = `\n/**\n`\n"),
    }
    wanted = {**{rel: (text, text) for rel, text in same.items()}, **changed}
    os.makedirs(os.path.join(repo, "s"), exist_ok=True)
    for rel, (text, _want) in wanted.items():
        write(os.path.join(repo, rel), text)
    g("add", "-A", "s")
    for rel, (_text, want) in wanted.items():
        got = blob(repo, "", rel)
        check(f"stored bytes: {rel}", got == want, repr(got))
    r = subprocess.run([sys.executable, os.path.join(HERE, "strip_contract_docs.py"), "--root", repo,
                        "--dossier", dossier, "--base", "main", "--worktree-check"], capture_output=True, text=True)
    check("the guard refuses a contract comment in a file the filter passes through",
          r.returncode == 1 and "s/lone.ts" in r.stdout and "s/nul.ts" in r.stdout, r.stdout + r.stderr)
    g("reset", "-q", "--", "s")
    shutil.rmtree(os.path.join(repo, "s"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--dossier", help="dossier ID or path")
    ap.add_argument("--base", help="the ref the build forked from (default origin/<branches.base>)")
    ap.add_argument("--remove", action="store_true", help="take the restored comments and the filter away")
    ap.add_argument("--filter-process", action="store_true", help="the git filter: the long-running protocol")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    try:
        if a.filter_process:
            return filter_process(a.root)
        if not a.remove and not a.dossier:
            ap.error("--dossier is required to restore")
        for line in remove(a.root) if a.remove else restore(a.root, a.dossier, a.base):
            print(line)
        return 0
    except Exception as err:  # noqa: BLE001 - every failure is reported and stops the caller
        print(f"restore_contract_docs: FAILED — {err}. Do not commit or push in this tree until it is fixed.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
