#!/usr/bin/env python3
"""Exports a change adds: the ones nothing reads, and the ones an in-flight sibling dossier's branch adds under the same name.

A reviewer reads one slice of the diff, so it cannot tell that no file imports a new export, or that
another branch adds the same name. Both are facts a script can decide, so `fact_gate.py` holds the
change for them (kinds `unused-export` and `sibling-name`).

# Usage

    rf_exports.py --root DIR --base SHA [--head HEAD] [--dossier PATH]
    rf_exports.py --selftest

Prints one line per item (`<kind>  <path> <name>  — <path:line>  <text>`), then `EXPORTS: <n> items`.
`--dossier` adds the `sibling-name` items. Exit codes: 0 the report printed; 2 unusable input.

# What an export is

TypeScript and JavaScript: a top-level `export <declaration> NAME` and the names of a top-level
`export { ... }` without `from`; default exports and re-exports are not read. Python: a top-level
`def` or `class` whose name has no leading underscore, and no decorator. A name is new when the
same file did not export it at the base. Test files and the files `rf_duplicates.left_out` names
export nothing here. A name that another file stopped exporting was moved and is not new.

# `unused-export`

No other file of the tree at `--head` holds the name as a word (Markdown is not read, so a mention
there keeps nothing alive; a use in a test is a reader, and so is a comment in code). A Python name outside
`__all__` must also occur nowhere else in its own file, because a module's public helpers are used
there as a matter of course. The script cannot tell, and reports nothing, for: a framework entry,
index, config or script file (`ENTRY`); a file that a `package.json` names, that `export * from`
re-exports, that a Python `import *` or a TypeScript `import * as` handed on whole reads, or that a dynamic `import()` or `require()` can reach; a name its own file uses when the configuration says
`ignoreExportsUsedInFile`; a file that the dead-code
configuration keeps (knip, fallow `ignoreExports`, ts-prune, vulture: an exact path, or a glob
under an `entry`, `ignore` or `file` key; a name the configuration spells out counts as a reader);
and a declaration tagged `@public`, `@internal` or `@knipignore`.

# `sibling-name`

A sibling is another dossier with status `building`, `review`, `pr` or `done` that shares this
dossier's `batch:`, else its `parent:`, else has neither as well. Its `branch:` (local, else
`origin/`) is read with `git grep` and `git show`, never checked out; a branch that does not exist,
or that `--head` already holds, is skipped, and so is a dossier that is built on this one or that this one
is built on (`blocked_by`, `stack_on`): that is the same symbol. A name it added since its merge base with `--head`, and
that this change adds too, is one item.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile

import code_nav
import repo_profile
import review_signals as rs
import rf_duplicates
import rf_suppressions

EXT = (".py", *code_nav.TS_EXTS)
DECLARED = re.compile(r"^export\s+(?:declare\s+)?(?:async\s+)?(?:abstract\s+)?(?:const\s+(?=enum\b))?"
                      r"(?:function\b\s*\*?|class\b|const\b|let\b|var\b|type\b|interface\b|enum\b|namespace\b)\s*([A-Za-z_$][\w$]*)", re.M)
LISTED = re.compile(r"^export\s+(?:type\s+)?\{([^}]*)\}(?!\s*from\b)", re.M)
PY_DEF = re.compile(r"^(?:async\s+def|def|class)\s+([A-Za-z]\w*)")
PY_ALL = re.compile(r"^__all__\s*(?::[^=]*)?=\s*[\[(](.*?)[\])]", re.M | re.S)
ENTRY = re.compile(r"(^|/)(page|layout|template|default|loading|error|global-error|not-found|forbidden|unauthorized|route|middleware|proxy|"
                   r"instrumentation(-client)?|sitemap|robots|manifest|opengraph-image|twitter-image|icon|apple-icon|mdx-components)\.[cm]?[jt]sx?$"
                   r"|(^|/)(pages|routes|scripts|bin|\.storybook|management/commands)/|(^|/)(index|main|__init__|__main__|conftest|setup|manage)\.[a-z]+$"
                   r"|(^|/)\+[^/]+$|(^|/)(root|entry\.(client|server)|hooks\.(client|server))\.[cm]?[jt]sx?$"
                   r"|\.(config|stories)\.[a-z]+$")
KEEP_TAG = re.compile(r"@(public|internal|knipignore)\b")
FALLOW = re.compile(r"(^|/)\.?fallow(rc)?(\.[\w-]+)?(\.(json|jsonc|toml|[cm]?[jt]s))?$")
STAR = re.compile(r"""export\s*\*\s*(?:as\s+[\w$]+\s+)?from\s*['"]([^'"]+)['"]""")
PY_STAR = re.compile(r"^\s*from\s+([\w.]+)\s+import\s+\*")
NAMESPACE = re.compile(r"""\bimport\s+\*\s*as\s+([\w$]+)\s+from\s*['"]([^'"]+)['"]""")
USED_IN_FILE = re.compile(r"""ignoreExportsUsedInFile["']?\s*:\s*(?:true|\{)""")
DYNAMIC = re.compile(r"""(?:\bimport|\brequire)\s*\(\s*(['"`])([^'"`]*)""")
CONFIG_TOKEN = re.compile(r"""(?P<q>["'`])(?P<s>[^"'`\n]*)(?P=q)(?P<colon>\s*[:=])?|(?P<bare>\b\w+)\s*[:=]|//[^\n]*""")
NOT_READ = (":(exclude,glob)**/*.md", ":(exclude).discovery", ":(exclude).agent-staging", ":(exclude,glob)docs/**/*.json")
IN_FLIGHT = ("building", "review", "pr", "done")


def show(root: str, ref: str, path: str) -> str:
    done = subprocess.run(["git", "-C", root, "show", "%s:%s" % (ref, path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.stdout if done.returncode == 0 else ""


def grep(root: str, ref: str, args: list[str], paths: tuple | list = ()) -> list[str]:
    """`git grep` over the tree of REF; the rows without the `<ref>:` prefix."""
    done = subprocess.run(["git", "-C", root, "grep", "-I", *args, ref, "--", *paths], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if done.returncode not in (0, 1):
        raise ValueError("git grep: %s" % done.stderr.strip()[:200])
    return [row[len(ref) + 1:] for row in done.stdout.splitlines()]


def exports(path: str, text: str) -> dict[str, int]:
    """{name: line} of what TEXT, the file at PATH, exports."""
    out: dict[str, int] = {}
    if path.endswith(".py"):
        lines = text.split("\n")
        for i, line in enumerate(lines):
            m = PY_DEF.match(line)
            if not m or m.group(1) == "main":
                continue
            above = []
            for prev in reversed(lines[:i]):
                if not prev.strip():
                    break
                above.append(prev)
            if not any(a.startswith("@") for a in above):
                out.setdefault(m.group(1), i + 1)
        return out
    for m in DECLARED.finditer(text):
        out.setdefault(m.group(1), text.count("\n", 0, m.start(1)) + 1)
    for m in LISTED.finditer(text):
        for part in re.sub(r"//[^\n]*|/\*.*?\*/", "", m.group(1), flags=re.S).split(","):
            words = part.split()
            if words and words[-1] != "default" and re.fullmatch(r"[A-Za-z_$][\w$]*", words[-1]):
                out.setdefault(words[-1], text.count("\n", 0, m.start()) + 1)
    return out


def added_exports(root: str, base: str, head: str) -> list[tuple[str, str, int, str]]:
    """(path, name, line, text of the file) of every export the range adds. A name that another file stopped
    exporting in the range was moved, and is not added."""
    paths, added = rs.added_lines(root, base, head)
    lost = rs.git(root, "diff", "--name-only", "--no-renames", "--diff-filter=DM", "%s..%s" % (base, head)).splitlines()
    every = [p for p in dict.fromkeys(paths + lost) if p.endswith(EXT)]
    old = dict(zip(every, rf_duplicates.blobs(root, ["%s:%s" % (base, p) for p in every])))
    new = dict(zip(every, rf_duplicates.blobs(root, ["%s:%s" % (head, p) for p in every])))
    moved = {name for p in lost if p in old for name in set(exports(p, old[p])) - set(exports(p, new[p]))}
    out = []
    for path in paths:
        if not path.endswith(EXT) or path not in added or ENTRY.search(path) or rf_duplicates.left_out(path):
            continue
        before = exports(path, old[path])
        out += [(path, name, line, new[path]) for name, line in exports(path, new[path]).items()
                if line in added[path] and name not in before and name not in moved]
    return out


def glob_match(pattern: str, path: str) -> bool:
    rx = re.escape(pattern.removeprefix("./"))
    rx = rx.replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    rx = re.sub(r"\\\{([^}]*)\\\}", lambda m: "(?:%s)" % m.group(1).replace(",", "|"), rx)
    return re.fullmatch(rx, path) is not None


def kept_by_config(path: str, config_path: str, text: str) -> bool:
    """True when this dead-code configuration names PATH: exactly, or with a glob under an entry, ignore or file key."""
    home = posixpath.dirname(config_path)
    if home and not path.startswith(home + "/"):
        return False
    rel = path[len(home) + 1:] if home else path
    key = ""
    for m in CONFIG_TOKEN.finditer(text):
        s = m.group("s")
        if m.group("bare") or (s is not None and m.group("colon") and re.fullmatch(r"\w+", s)):
            key = m.group("bare") or s
            continue
        if not s or ("/" not in s and "." not in s):
            continue
        s = s.rstrip("!")
        if s in (rel, "./" + rel):
            return True
        if "*" in s and re.search(r"(?i)entry|ignore|file", key) and glob_match(s, rel):
            return True
    return False


def points_at(spec: str, from_path: str, path: str) -> bool:
    """True when the module specifier SPEC, written in FROM_PATH, can name the file PATH."""
    stem = os.path.splitext(path)[0]
    spec = re.sub(r"\.[cm]?[jt]sx?$", "", spec)
    if spec.startswith("."):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(from_path), spec))
        return stem in (target, target + "/index")
    tail = spec.split("/", 1)[1] if spec[:1] in "@~#" and "/" in spec else spec
    return "/" in spec and (stem == tail or stem.endswith("/" + tail))


class Hidden:
    """The files whose exports can be read without the name being written: the script cannot tell for them."""

    def __init__(self, root: str, head: str) -> None:
        self.root, self.head = root, head
        tree = rs.git(root, "ls-tree", "-r", "--name-only", head).splitlines()
        def texts(paths: list[str]) -> dict[str, str]:
            return dict(zip(paths, rf_duplicates.blobs(root, ["%s:%s" % (head, p) for p in paths])))

        self.manifests = texts([p for p in tree if posixpath.basename(p) == "package.json"])
        self.configs = texts([p for p in tree if rf_suppressions.DEAD_CODE_CONFIG.search(p) or FALLOW.search(p)])
        for p, text in self.manifests.items():
            try:
                data = json.loads(text)
                kept = {k: data[k] for k in ("knip", "fallow") if k in data}
            except (ValueError, TypeError):
                continue
            if kept:
                self.configs[p] = json.dumps(kept)
        self.stars, self.dynamic, self.py_stars, spaces = [], [], [], []
        for row in grep(root, head, ["-E", r"export[[:space:]]*\*|import[[:space:]]*\*|import[[:space:]]+\*|(import|require)[[:space:]]*\("]):
            source, _, line = row.partition(":")
            self.stars += [(source, spec) for spec in STAR.findall(line)]
            self.dynamic += [(source, spec) for _q, spec in DYNAMIC.findall(line)]
            self.py_stars += [(source, spec) for spec in PY_STAR.findall(line) if source.endswith(".py")]
            spaces += [(source, alias, spec) for alias, spec in NAMESPACE.findall(line)]
        # `import * as ns`: `ns.name` writes the name, `ns` handed on whole reads every export without writing one
        for (source, alias, spec), text in zip(spaces, rf_duplicates.blobs(root, ["%s:%s" % (head, s) for s, _a, _p in spaces])):
            rest = "\n".join(l for l in text.split("\n") if not NAMESPACE.search(l))
            if re.search(r"(?<![\w$.])%s(?![\w$])(?!\s*\??\.)" % re.escape(alias), rest):
                self.stars.append((source, spec))

    def used_in_file_is_enough(self, path: str) -> bool:
        """True when a dead-code configuration above PATH counts a use inside its own file as a reader."""
        return any(USED_IN_FILE.search(text) for p, text in self.configs.items()
                   if not posixpath.dirname(p) or path.startswith(posixpath.dirname(p) + "/"))

    def covers(self, path: str) -> bool:
        for manifest, text in self.manifests.items():
            home = posixpath.dirname(manifest)
            if not home or path.startswith(home + "/"):
                rel = os.path.splitext(path[len(home) + 1:] if home else path)[0]
                if re.search(r"""["'/]%s(\.[cm]?[jt]sx?)?["']""" % re.escape(rel), text):
                    return True
        if any(kept_by_config(path, p, text) for p, text in self.configs.items()):
            return True
        if any(points_at(spec, source, path) for source, spec in self.stars):
            return True
        if path.endswith(".py"):
            module = path[:-3]
            for source, spec in self.py_stars:
                dots = len(spec) - len(spec.lstrip("."))
                tail = spec.lstrip(".").replace(".", "/")
                if dots:
                    home = source.split("/")[:-dots]
                    if module == "/".join(home + ([tail] if tail else [])):
                        return True
                elif module == tail or module.endswith("/" + tail):
                    return True
        for source, spec in self.dynamic:
            if "${" in spec:  # a computed import: every file under the directory its literal start names
                folder = spec.split("${")[0].rsplit("/", 1)[0].lstrip("./@~#")
                if folder and ("/" + folder + "/") in "/" + path:
                    return True
            elif points_at(spec, source, path):
                return True
        return False


def unused(root: str, base: str, head: str) -> list[dict]:
    found = added_exports(root, base, head)
    if not found:
        return []
    names = sorted({name for _p, name, _l, _t in found})
    args = ["-o", "-w", "-F"]
    for name in names:
        args += ["-e", name]
    readers: dict[str, set[str]] = {}
    for row in grep(root, head, args, (".", *NOT_READ)):
        source, _, name = row.rpartition(":")
        readers.setdefault(name, set()).add(source)
    hidden = None
    items = []
    for path, name, line, text in found:
        if readers.get(name, set()) - {path}:
            continue
        if path.endswith(".py"):
            listed = PY_ALL.search(text)
            if not (listed and re.search(r"""["']%s["']""" % re.escape(name), listed.group(1))) and len(re.findall(r"\b%s\b" % re.escape(name), text)) > 1:
                continue
        above = "\n".join(text.split("\n")[max(0, line - 6):line])
        if KEEP_TAG.search(above):
            continue
        hidden = hidden or Hidden(root, head)
        if hidden.covers(path):
            continue
        code = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S)
        if hidden.used_in_file_is_enough(path) and len(re.findall(r"(?<![\w$])%s(?![\w$])" % re.escape(name), code)) > 1:
            continue
        items.append({"kind": "unused-export", "key": "%s %s" % (path, name), "where": "%s:%d" % (path, line),
                      "text": "`%s` is a new export and no other file of the repository names it" % name})
    return items


def gated(root: str, base: str, head: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for: a new export that nothing reads."""
    return unused(root, base, head)


def front(text: str) -> dict[str, str]:
    """The front matter fields of a dossier, a list (inline or as a block) as its text."""
    parts = text.split("\n---", 1)
    if not text.startswith("---\n") or len(parts) < 2:
        return {}
    out = {}
    key = ""
    for line in parts[0].split("\n")[1:]:
        item = re.match(r"\s*-\s+([^#]+?)\s*(?:#.*)?$", line)
        if item and key:
            out[key] = (out.get(key, "") + " " + item.group(1)).strip()
            continue
        m = re.match(r"([a-z_]+):\s*(.*?)\s*(?:\s#.*)?$", line)
        key = m.group(1) if m else ""
        if m and m.group(2) not in ("", "null", "~") and not m.group(2).startswith("#"):
            out[m.group(1)] = m.group(2).strip("\"'")
    return out


def built_on(one: dict[str, str], other: dict[str, str]) -> bool:
    """True when ONE names OTHER as what it is built on (`blocked_by`, `stack_on`)."""
    return bool(other.get("id")) and other["id"] in re.findall(r"[\w-]+", one.get("blocked_by", "") + " " + one.get("stack_on", ""))


def sibling_dossiers(root: str, dossier_text: str) -> list[dict[str, str]]:
    mine = front(dossier_text)
    group = next((k for k in ("batch", "parent") if mine.get(k)), None)
    out: dict[str, dict[str, str]] = {}
    for home in dict.fromkeys([repo_profile.main_checkout(root), os.path.realpath(root)]):
        for name in sorted(glob.glob(os.path.join(home, ".discovery", "dossiers", "W-*.md"))):
            with open(name, encoding="utf-8", errors="replace") as fh:
                other = front(fh.read())
            same = other.get(group) == mine[group] if group else not (other.get("batch") or other.get("parent"))
            if same and other.get("id") and other.get("id") != mine.get("id") and not built_on(mine, other) and not built_on(other, mine):
                out[other["id"]] = other
    return [d for d in out.values() if d.get("status") in IN_FLIGHT and d.get("branch") and d["branch"] != mine.get("branch")]


def resolve(root: str, branch: str) -> str:
    for ref in ("refs/heads/" + branch, "refs/remotes/origin/" + branch):
        done = subprocess.run(["git", "-C", root, "rev-parse", "--verify", "--quiet", ref + "^{commit}"], capture_output=True, text=True)
        if done.returncode == 0:
            return done.stdout.strip()
    return ""


def siblings(root: str, base: str, head: str, dossier_text: str) -> list[dict]:
    """The `sibling-name` items: a name this change adds that a sibling dossier's branch adds too."""
    others = sibling_dossiers(root, dossier_text)
    if not others:
        return []
    mine = added_exports(root, base, head)
    if not mine:
        return []
    args = ["-l", "-w", "-F"]
    for name in sorted({name for _p, name, _l, _t in mine}):
        args += ["-e", name]
    found: dict[str, dict] = {}
    for other in sorted(others, key=lambda d: d["id"]):
        ref = resolve(root, other["branch"])
        if not ref or subprocess.run(["git", "-C", root, "merge-base", "--is-ancestor", ref, head], capture_output=True).returncode == 0:
            continue
        fork = subprocess.run(["git", "-C", root, "merge-base", head, ref], capture_output=True, text=True).stdout.strip()
        if not fork:
            continue
        changed = set(rs.git(root, "diff", "--name-only", "--diff-filter=d", "%s..%s" % (fork, ref)).splitlines())
        theirs: dict[str, str] = {}
        for path in grep(root, ref, args):
            if path not in changed or not path.endswith(EXT) or ENTRY.search(path) or rf_duplicates.left_out(path):
                continue
            before = exports(path, show(root, fork, path))
            for name, line in exports(path, show(root, ref, path)).items():
                if name not in before:
                    theirs.setdefault(name, "%s:%d" % (path, line))
        for path, name, line, _text in mine:
            key = "%s %s" % (path, name)
            if name in theirs and key not in found:
                found[key] = {"kind": "sibling-name", "key": key, "where": "%s:%d" % (path, line),
                              "text": "`%s` is also added by %s (branch %s) at %s: the same thing, then reuse theirs; "
                                      "different things, then rename" % (name, other["id"], other["branch"], theirs[name])}
    return list(found.values())


# ---------------------------------------------------------------- selftest

def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        def g(*args: str) -> str:
            return subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", *args],
                                  capture_output=True, check=True, text=True).stdout

        def w(rel: str, text: str) -> None:
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w", encoding="utf-8") as fh:
                fh.write(text)

        def commit(message: str) -> None:
            g("add", "-A")
            g("commit", "-q", "-m", message)

        g("init", "-q", "-b", "trunk")
        w("web/lib/old.ts", "export const old = 1\n")
        w("web/barrel.ts", 'export * from "./lib/barrelled"\n')
        w("web/loader.ts", 'export const load = () => import("./lib/lazy")\n')
        w("web/knip.json", '{ "entry": ["lib/kept/**/*.ts"], "project": ["**/*.ts"] }\n')
        commit("base")
        base = g("rev-parse", "HEAD").strip()

        def change(files: dict[str, str]) -> list[str]:
            g("reset", "-q", "--hard", base)
            for rel, text in files.items():
                w(rel, text)
            commit("change")
            return sorted(i["key"] for i in unused(tmp, base, "HEAD"))

        got = change({"web/lib/a.ts": "export const lonely = 1\nexport function shared() { return lonely }\n",
                      "web/use.ts": 'import { shared } from "./lib/a"\nshared()\n'})
        check("unused-export: a new export that only its own file reads is reported, an imported one is not", got == ["web/lib/a.ts lonely"], got)
        got = change({"web/lib/a.ts": "const one = 1\nconst two = 2\nexport {\n  one,\n  two as second,\n}\n"})
        check("unused-export: the names of an export list are read", got == ["web/lib/a.ts one", "web/lib/a.ts second"], got)
        check("unused-export: a name a test reads is no item (near miss)",
              change({"web/lib/a.ts": "export const tested = 1\n", "web/lib/a.spec.ts": "tested\n"}) == [])
        got = change({"web/app/page.tsx": "export const metadata = {}\n", "web/lib/barrelled.ts": "export const viaBarrel = 1\n",
                      "web/lib/lazy.ts": "export const viaImport = 1\n", "web/lib/kept/x.ts": "export const viaKnip = 1\n",
                      "web/lib/index.ts": "export const viaIndex = 1\n", "web/lib/a.spec.ts": "export const inTest = 1\n",
                      "web/lib/tagged.ts": "/** @public */\nexport const viaTag = 1\n"})
        check("unused-export: entry, barrel, dynamic import, dead-code config, index, test and tagged files are left out", got == [], got)
        got = change({"py/m.py": "def helper():\n    return 1\n\n\ndef dead():\n    return helper()\n\n\n@app.route\ndef routed():\n    pass\n"})
        check("unused-export: Python reports what nothing at all names, not a helper its module uses", got == ["py/m.py dead"], got)
        got = change({"py/m.py": "__all__ = ['helper']\n\ndef helper():\n    return 1\n\nhelper()\n"})
        check("unused-export: a Python name in __all__ needs a reader outside its file", got == ["py/m.py helper"], got)
        got = change({"py/m.py": "def starred():\n    return 1\n", "py/__init__.py": "from .m import *\n",
                      "web/lib/spaced.ts": "export const viaSpace = 1\n", "web/use.ts": 'import * as s from "./lib/spaced"\nregister(s)\n'})
        check("unused-export: a Python star import and a namespace handed on whole read every export", got == [], got)
        got = change({"web/lib/spaced.ts": "export const viaSpace = 1\n", "web/use.ts": 'import * as s from "./lib/spaced"\ns.other()\n'})
        check("unused-export: a namespace read by member only hides nothing", got == ["web/lib/spaced.ts viaSpace"], got)
        check("unused-export: a use in an MDX story page is a reader",
              change({"web/lib/a.ts": "export const Shown = 1\n", "docs/a.mdx": "import { Shown } from '../web/lib/a'\n"}) == [])
        within = {"web/lib/a.ts": "export type Kind = string\nexport const read = (k: Kind) => k\n", "web/u.ts": "read\n"}
        check("unused-export: a type only its own file reads is reported", change(within) == ["web/lib/a.ts Kind"])
        got = change(dict(within, **{"web/.fallowrc.json": '{ "ignoreExportsUsedInFile": true }\n'}))
        check("unused-export: not when the dead-code configuration counts the file's own use", got == [], got)
        g("reset", "-q", "--hard", base)
        g("mv", "web/lib/old.ts", "web/lib/moved.ts")
        w("web/lib/old.ts", "const x = 1\n")
        commit("move")
        check("unused-export: an export that moved to another file is not new", unused(tmp, base, "HEAD") == [])
        g("reset", "-q", "--hard", base)
        w("web/lib/old.ts", "export const old = 2\n")
        commit("edit")
        check("unused-export: an export the base already had is not new", unused(tmp, base, "HEAD") == [])

        g("reset", "-q", "--hard", base)
        g("checkout", "-q", "-b", "feat/theirs")
        w("web/lib/theirs.ts", "export const formatTotal = 1\n")
        commit("theirs")
        g("checkout", "-q", "-b", "feat/mine", base)
        w("web/lib/mine.ts", "export const formatTotal = 2\nexport const onlyMine = 3\n")
        commit("mine")
        dossier = "---\nid: W-1\nstatus: building\nbranch: feat/mine\nbatch: one\n---\n"
        w(".discovery/dossiers/W-2-theirs.md", "---\nid: W-2\nstatus: pr   # open\nbranch: feat/theirs\nbatch: one\n---\n")
        w(".discovery/dossiers/W-3-gone.md", "---\nid: W-3\nstatus: building\nbranch: feat/gone\nbatch: one\n---\n")
        got = siblings(tmp, base, "HEAD", dossier)
        check("sibling-name: the name a sibling branch adds too, with both places; a missing branch is skipped",
              [i["key"] for i in got] == ["web/lib/mine.ts formatTotal"] and "web/lib/theirs.ts:1" in got[0]["text"], got)
        check("sibling-name: a dossier this one is built on holds the same symbol",
              siblings(tmp, base, "HEAD", dossier.replace("batch: one", "batch: one\nblocked_by: [W-2]")) == []
              and siblings(tmp, base, "HEAD", dossier.replace("batch: one", "batch: one\nblocked_by:\n  - W-2  # first")) == []
              and siblings(tmp, base, "HEAD", dossier.replace("batch: one", "batch: one\nstack_on: W-2")) == [])
        check("sibling-name: a dossier of another batch is no sibling", siblings(tmp, base, "HEAD", dossier.replace("batch: one", "batch: two")) == [])
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--dossier", metavar="PATH")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_exports: --root and --base are required", file=sys.stderr)
        return 2
    try:
        root = os.path.abspath(args.root)
        items = unused(root, args.base, args.head)
        if args.dossier:
            with open(args.dossier, encoding="utf-8") as fh:
                items += siblings(root, args.base, args.head, fh.read())
    except (OSError, ValueError) as err:
        print(f"rf_exports: {err}", file=sys.stderr)
        return 2
    for i in items:
        print("%-13s %s  — %s  %s" % (i["kind"], i["key"], i["where"], i["text"]))
    print("EXPORTS: %d items" % len(items))
    return 0


if __name__ == "__main__":
    sys.exit(main())
