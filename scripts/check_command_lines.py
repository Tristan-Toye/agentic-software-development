#!/usr/bin/env python3
"""Check every script command line in the instruction texts against the script's own parser.

A command an agent copies from a text must run as written. This reads the
inline code spans and fenced blocks of `README.md`, `references/`, `commands/`,
`primary-agents/`, `sub-agents/` and `skills/`, and asks each script's real
`argparse` parser about every invocation:

- the script exists, at `scripts/`;
- the subcommand exists;
- every flag exists for that subcommand;
- a whole command (`python3 …`, or a line of a fenced block) has its required
  arguments and no argument the parser would refuse.

A script with no parser to ask, and a command written in prose outside a code
span, get the script and flag checks only. In `workflows/*.js` only the script
paths are checked.

A text stays free to abbreviate: `<placeholders>` are values, `[…]` is
optional, `…` or `...` means the rest is left out, and a span without `python3`
is a mention whose required arguments are not asked for.

# The allow file

`scripts/check_command_lines.allow`, one entry per line, always with a reason:

    name.py  # why this script's command lines cannot be checked
    path | name.py | part of the problem text  # why this one finding is right (the path may hold `*`)

The first form clears only `cannot be checked`. An entry that matches nothing is a finding.

Usage:
    check_command_lines.py [--root DIR]
    check_command_lines.py --selftest

Prints `path:line  script  problem`, one per finding. Exit codes: 0 clean,
1 findings, 2 unusable input. No third-party imports.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOC_GLOBS = ("README.md", "references/**/*.md", "commands/*.md", "primary-agents/*.md", "sub-agents/*.md",
             "skills/**/*.md")
ALLOW = "scripts/check_command_lines.allow"
HOLE = "PH"  # what a placeholder, a quoted string or a shell expansion becomes

SCRIPT_RE = re.compile(r"""(?<![^\s"'(=])(?P<prefix>[^\s"'`()=]*?)(?P<name>[A-Za-z][A-Za-z0-9_-]*\.py)(?=["']?(?:\s|$|[;|&)]))""")
PYTHON_RE = re.compile(r"""(?:^|[\s;&|(])["']?(?:python(?:3(?:\.\d+)?)?|\$\{?PYTHON\}?)["']?(?:\s+-[A-Za-z]+)*\s+["']?$""")
START_RE = re.compile(r"""(?:^|&&|;|\|\|)\s*(?:\$\s+)?(?:[A-Z_]+=\S*\s+)*["']?$""")
PLUGIN_PREFIX_RE = re.compile(r"""^["']?(?:\$\{?(?:CLAUDE_)?PLUGIN_ROOT\}?/|<(?:S|plugin|plugin-root|PLUGIN_ROOT)>/|SCRIPTS_DIR/)""")
SCRIPTS_PREFIXES = ("<S>/", "SCRIPTS_DIR/")  # these name scripts/ itself
QUOTED_PREFIX_RE = re.compile(r"""(["'])(\$\{?\w+\}?|<[^<>]*>|SCRIPTS_DIR)\1(?=/)""")
READERS = {"grep", "rg", "git", "cat", "sed", "wc", "ls", "cp", "mv", "diff", "head", "tail", "find", "awk"}
COMMAND_LINE_RE = re.compile(r"""\s*(?:\$\s+)?(?:python[0-9.]*\s|["']?[^\s`]*\.py["']?\s+-)""")
FLAG_LITERAL_RE = re.compile(r"""["'](--[a-z][a-z0-9-]*)""")
WORD_LITERAL_RE = re.compile(r"""["']([a-z][a-z0-9-]*)["']""")
FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
HEREDOC_RE = re.compile(r"""<<-?\s*["']?([A-Za-z_]+)["']?""")
SPAN_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.S)
JS_SCRIPT_RE = re.compile(r"(?<![\w-])scripts/([A-Za-z][A-Za-z0-9_-]*\.py)")
REQUIRED_RE = re.compile(r"""\.error\(\s*["']([^"'%{}]+?) (?:is|are) required(?: unless --selftest)?["']\s*\)""")

PARSES_RE = re.compile(r"\bArgumentParser\b|\.drive\(")

# Runs each script up to its first parse_args() and prints the parser it built. Nothing a script does before that
# can start a process.
LOADER = r'''
import argparse, contextlib, json, os, runpy, subprocess, sys

class Found(BaseException):
    def __init__(self, parser):
        self.parser = parser

def capture(self, args=None, namespace=None):
    raise Found(self)

def refuse(*a, **k):
    raise RuntimeError("a process was started before the arguments were parsed")

argparse.ArgumentParser.parse_args = argparse.ArgumentParser.parse_known_args = capture
argparse.ArgumentParser.parse_intermixed_args = capture
subprocess.Popen.__init__ = refuse
os.system = refuse

def describe(parser):
    out = {"flags": {}, "positionals": [], "sub": None, "sub_required": False, "groups": [],
           "abbrev": bool(getattr(parser, "allow_abbrev", True))}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            out["sub"] = {name: describe(p) for name, p in action.choices.items()}
            out["sub_required"] = bool(action.required)
            continue
        entry = {"nargs": 1 if action.nargs is None else action.nargs, "required": bool(action.required),
                 "name": action.metavar if isinstance(action.metavar, str) else action.dest,
                 "choices": [str(c) for c in action.choices] if action.choices else None}
        if action.option_strings:
            for flag in action.option_strings:
                out["flags"][flag] = dict(entry, name=action.option_strings[-1])
        else:
            out["positionals"].append(dict(entry, position=len(out["positionals"])))
    for group in parser._mutually_exclusive_groups:
        if group.required:
            out["groups"].append([a.option_strings[-1] if a.option_strings else a.dest for a in group._group_actions])
    return out

os.kill = os.fork = os.execv = os.execvp = refuse

WRITES = ("os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.truncate", "os.symlink", "os.link", "os.chmod",
          "os.chown", "os.utime", "shutil.rmtree", "shutil.move", "shutil.copyfile", "sqlite3.connect")
BARRED = ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
          "os.kill", "os.killpg")

def guard(event, args, own=os.path.realpath(os.getcwd())):
    """Raise on anything a script could change before its parser is reached."""
    paths = []
    if event.startswith("socket.") or event in BARRED:
        raise RuntimeError("%s before the arguments were parsed" % event)
    if event == "open":
        path, mode, flags = (list(args) + [None, None])[:3]
        writing = (set(mode) & set("wax+") if isinstance(mode, str)
                   else (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
        if writing and not isinstance(path, int):
            paths = [path]
    elif event in WRITES:
        paths = [a for a in args[:2] if isinstance(a, (str, bytes, os.PathLike))]
    for path in paths:
        full = os.path.realpath(os.fsdecode(path))
        if full != os.devnull and full != own and not full.startswith(own + os.sep):
            raise RuntimeError("a write outside the check's own directory: %s" % full)

def read(path, words):
    sys.argv = [path, *words]
    with contextlib.redirect_stdout(sys.stderr):
        try:
            runpy.run_path(path, run_name="__main__")
            return {"error": "it never calls parse_args"}
        except Found as found:
            return describe(found.parser)
        except BaseException as err:
            return {"error": "it stopped before parse_args: %s: %s" % (type(err).__name__, str(err)[:120])}

scripts, wanted = sys.argv[1], json.loads(sys.argv[2])
sys.path.insert(0, scripts)
result, real = {}, sys.stdout
sys.addaudithook(guard)
for name, words in wanted.items():
    path = os.path.join(scripts, name)
    result[name] = read(path, [])
    result[name]["words"] = {word: read(path, [word]) for word in words}
json.dump(result, real)
'''


def markdown_commands(text: str) -> list[tuple[int, str, bool | None]]:
    """(line number, code, in a fenced block) for every fenced logical line and inline span; None for a line of
    prose outside any span, or of a heredoc body."""
    out: list[tuple[int, str, bool | None]] = []
    paragraph: list[tuple[int, str]] = []

    def flush() -> None:
        if not paragraph:
            return
        first = paragraph[0][0]
        joined = "\n".join(line for _, line in paragraph)
        for match in SPAN_RE.finditer(joined):
            code = " ".join(part.strip().rstrip("\\") for part in match.group(2).split("\n"))
            out.append((first + joined.count("\n", 0, match.start(2)), code.strip().replace("\\|", "|"), False))
        prose = SPAN_RE.sub(lambda m: " ` " + "\n" * m.group(0).count("\n"), joined)
        out.extend((first + i, line.strip(), None) for i, line in enumerate(prose.split("\n")) if ".py" in line)
        paragraph.clear()

    fence = ""
    pending: list[str] = []
    start = 0
    heredoc = ""
    last = 0  # the line the last fenced command ends on
    for number, line in enumerate(text.split("\n"), 1):
        marker = FENCE_RE.match(line)
        if marker and (not fence or marker.group(1).startswith(fence)):
            flush()
            fence = "" if fence else marker.group(1)
            pending, heredoc = [], ""
            continue
        if fence:
            if heredoc:
                if line.strip() == heredoc:
                    heredoc = ""
                elif ".py" in line:
                    out.append((number, line.strip(), None))
                continue
            if not pending:
                start = number
            if line.rstrip().endswith("\\"):
                pending.append(line.rstrip()[:-1])
                continue
            code = " ".join(part.strip() for part in pending + [line])
            pending = []
            found = HEREDOC_RE.search(code)
            if found:
                heredoc = found.group(1)
            joins = last == number - 1 and re.match(r"\s+\[?--?[A-Za-z]", line) and ".py" in out[-1][1]
            last = number
            if joins:
                out[-1] = (out[-1][0], f"{out[-1][1]} {code}", True)  # a command wrapped with no backslash
            elif "`" in code and not COMMAND_LINE_RE.match(code):  # a quoted text, not a shell command
                out.extend((start, m.group(2).strip(), False) for m in SPAN_RE.finditer(code))
            else:
                out.append((start, code, True))
            continue
        stripped = re.sub(r"^\s*>\s?", "", line)
        if not stripped.strip() or stripped.lstrip().startswith(("#", "|")):
            flush()
            if stripped.strip():
                paragraph.append((number, stripped))
                flush()
            continue
        paragraph.append((number, stripped))
    flush()
    return out


def tokens(rest: str) -> tuple[list[tuple[str, bool]], bool]:
    """((token, inside brackets), rest left out) for what follows the script name, up to the end of its command."""
    rest = re.sub(r"\$\((?:[^()]|\([^()]*\))*\)", HOLE, rest)
    rest = re.sub(r"""\$?'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*\"""", HOLE, rest)
    before = None
    while before != rest:
        before = rest
        rest = re.sub(r"<(?![<\s=])[^<>]*(?<![\s=])>", HOLE, rest)
    rest = re.sub(r"\$\{?\w+\}?", HOLE, rest)
    out: list[tuple[str, bool]] = []
    depth = 0
    partial = False
    for word in re.findall(r"[\[\](){}]|&&|\|\||[;<>]|[^\s\[\](){};<>]+", rest):
        if word in "[({" and len(word) == 1:
            depth += 1
        elif word in "])}" and len(word) == 1:
            if not depth:
                break
            depth -= 1
        elif word in ("&&", "||", ";", "<", ">", "&", "→", "—", "=>") or word.startswith("#") or (word == "|" and not depth):
            if word == ">" and out and out[-1][0].isdigit():
                out.pop()
            break
        elif "…" in word or "..." in word:
            partial = True
        elif word not in ("|", "\\"):
            word = word.rstrip(".,:") or word
            if word:
                out.append((word, depth > 0))
    return out, partial


def check_arguments(parser: dict, args: list[tuple[str, bool]], partial: bool, whole: bool,
                    extra: list[str]) -> list[str]:
    """The problems one argument list has with one parser."""
    problems: list[str] = []
    path: list[str] = []
    seen: set[str] = set()
    positionals: list[tuple[str, bool]] = []
    given = 0
    i = 0

    def label() -> str:
        return "".join(" " + p for p in path)

    while i < len(args):
        word, optional = args[i]
        i += 1
        if word == "--":  # what follows is handed on
            break
        if re.match(r"-{1,2}[A-Za-z]", word):
            names = word.split("=", 1)[0]
            alternatives = re.split(r"[/|]", names) if re.search(r"[/|]-", names) else [names]
            spec = None
            for flag in alternatives:
                spec = parser["flags"].get(flag)
                if spec is None and flag.startswith("--") and parser["abbrev"]:
                    near = {parser["flags"][f]["name"] for f in parser["flags"] if f.startswith(flag)}
                    spec = parser["flags"][next(f for f in parser["flags"] if f.startswith(flag))] \
                        if len(near) == 1 else None
                if spec is None:
                    problems.append(f"no flag {flag}" + (f" for{label()}" if path else ""))
                else:
                    seen.add(spec["name"])
            if spec is None:
                continue

            def choose(value: str) -> None:
                if spec["choices"] and re.fullmatch(r"[a-z][a-z0-9_-]*", value) and value not in spec["choices"]:
                    problems.append(f"`{value}` is not a choice for {spec['name']} ({', '.join(spec['choices'])})")

            if "=" in word:
                choose(word.split("=", 1)[1])
                continue
            given += 1
            nargs = spec["nargs"]
            limit = nargs if isinstance(nargs, int) else (1 if nargs == "?" else len(args))
            took = 0
            while took < limit and i < len(args) and not re.match(r"-{1,2}[A-Za-z]|--$", args[i][0]):
                choose(args[i][0])
                i += 1
                took += 1
            if whole and not partial and not optional and not took and (nargs == "+" or isinstance(nargs, int) and nargs):
                problems.append(f"{spec['name']} has no value")
            continue
        if parser["sub"] is not None:
            if word in parser["sub"]:
                path.append(word)
                parser = parser["sub"][word]
                seen, given = set(), 0
                continue
            if word != HOLE and "|" not in word and (whole or re.fullmatch(r"[a-z][a-z0-9_-]*", word)):
                return problems + [f"no subcommand `{word}`{' under' + label() if path else ''} "
                                   f"(it has {', '.join(parser['sub'])})"]
            return problems  # a placeholder or `a|b` for the subcommand: nothing more is known
        given += 1
        positionals.append((word, optional))

    if not whole or partial or {"--help", "-h", "--selftest"} & {w for w, _ in args}:
        return problems
    if parser["sub"] is not None:
        if parser["sub_required"] and args:
            problems.append(f"no subcommand{label()} (it has {', '.join(parser['sub'])})")
        return problems
    if not given:  # the command or subcommand is only named
        return problems

    room = 0
    needed = 0
    missing = []
    count = len(positionals)
    for spec in parser["positionals"]:
        nargs = spec["nargs"]
        low = nargs if isinstance(nargs, int) else (1 if nargs == "+" else 0)
        room += nargs if isinstance(nargs, int) else (1 if nargs == "?" else 10 ** 6)
        needed += low
        if needed > count and low:
            missing.append(spec["name"])
    missing += sorted({s["name"] for s in parser["flags"].values() if s["required"] and s["name"] not in seen})
    for group in parser["groups"]:
        if not seen & set(group) and not (positionals and any(not g.startswith("-") for g in group)):
            missing.append(" or ".join(group))
    if not path:
        for message in extra:
            unmet = unmet_requirement(parser, message, seen, count)
            missing += [m for m in unmet if m not in missing]
    problems += [f"required argument {name} is missing" + (f" for{label()}" if path else "") for name in missing]
    surplus = [w for w, optional in positionals[room:] if not optional]
    if surplus:
        problems.append(f"unexpected argument `{surplus[0]}`" + (f" for{label()}" if path else ""))
    for spec, (word, _) in zip(parser["positionals"], positionals):
        if spec["choices"] and re.fullmatch(r"[a-z][a-z0-9_-]*", word) and word not in spec["choices"]:
            problems.append(f"`{word}` is not a choice for {spec['name']} ({', '.join(spec['choices'])})")
    return problems


def unmet_requirement(parser: dict, message: str, seen: set[str], positionals: int) -> list[str]:
    """What an `X and Y are required` error of the script asks for that the command does not give. A message that
    names anything the parser does not know says nothing."""
    unmet: list[str] = []
    by_name = {s["name"].upper(): s["position"] for s in parser["positionals"]}
    for item in re.split(r",\s*(?:and\s+)?|\s+and\s+", message):
        words = [re.sub(r"^at least one ", "", w).strip() for w in item.split(" or ")]
        if not all(w in parser["flags"] or w.upper() in by_name for w in words):
            return []
        if not any(parser["flags"].get(w, {}).get("name") in seen
                   or w.upper() in by_name and positionals > by_name[w.upper()] for w in words):
            unmet.append(" or ".join(words))
    return unmet


def invocations(code: str, fenced: bool | None, scripts: set[str]):
    """(script name, path problem or None, text after the name, is a whole command, is prose) for each script run
    in `code`."""
    code = QUOTED_PREFIX_RE.sub(r"\2", code)
    code = re.sub(r"<([^<>]*)>(?=/)", lambda m: "<" + m.group(1).replace(" ", "-") + ">", code)
    for match in SCRIPT_RE.finditer(code):
        before = code[:match.start()]
        prefix, name = match.group("prefix"), match.group("name")
        prefix = prefix.lstrip("\"'")
        if "*" in prefix:  # a permission pattern, not a command: the name and the flags can be wrong
            missing = None if name in scripts else "no such script in scripts/"
            yield name, missing, code[match.end():].split('"')[0], False, True
            continue
        if prefix.startswith("./"):
            prefix = prefix[2:]
        python = bool(PYTHON_RE.search(before))
        starts = bool(START_RE.search(before))
        plugin = PLUGIN_PREFIX_RE.match(prefix)
        tail = prefix[plugin.end():] if plugin else prefix
        rooted = bool(plugin) and plugin.group(0) in SCRIPTS_PREFIXES
        listed = starts and not prefix and re.match(r"\s+(?:[a-z-]+\s+)?--[a-z]", code[match.end():])
        if not python and (fenced is None and not listed or not starts):
            # Mid-command or mid-sentence, only a plugin path is a command, and not one a reader is given.
            words = re.split(r"&&|;|\|", before)[-1].split()
            if not (plugin or prefix == "scripts/") or words and words[0] in READERS:
                continue
        right = tail == "scripts/" and not rooted or tail == "" and (rooted or not plugin and not python)
        problem = None
        if name not in scripts:
            if not (plugin and tail in ("", "scripts/") or python and tail == "scripts/"):
                continue
            problem = "no such script in scripts/"
        elif not right:
            if tail == "" and (python or plugin):
                problem = f"wrong path: the script is scripts/{name}"
            elif python:
                problem = f"unrecognised path prefix `{prefix}`: write ${{PLUGIN_ROOT}}/scripts/{name}"
            else:
                continue
        rest = code[match.end():].lstrip("\"'")
        if fenced and not prefix and not python and not re.match(r"\s*(?:-|<|\[)", rest):
            continue  # a sentence inside a quoted block that starts with a script's name
        prose = fenced is None
        if prose:
            rest = rest.split("`")[0]
        yield name, problem, rest, not prose and (python or fenced and starts), prose


def literal_flags(folder: Path, source: str) -> set[str]:
    """Every `--flag` a script without a parser spells (and driver_common.py, for a driver)."""
    flags = set(FLAG_LITERAL_RE.findall(source)) | {"--help"}
    if re.search(r"""["']--["']\s*\+""", source):  # flags built as "--" + name: any word literal may be one
        flags |= {"--" + w for w in WORD_LITERAL_RE.findall(source)}
    if "driver_common" in source and (folder / "driver_common.py").is_file():
        flags |= set(FLAG_LITERAL_RE.findall((folder / "driver_common.py").read_text(encoding="utf-8")))
    return flags


def parser_flags(parser: dict) -> set[str]:
    """The flags of a parser, its subcommands and its hand-dispatched words."""
    found = set(parser.get("flags", ()))
    for child in [*(parser.get("sub") or {}).values(), *parser.get("words", {}).values()]:
        found |= parser_flags(child)
    return found


def read_allow(root: Path) -> list[tuple[str, ...]]:
    path = root / ALLOW
    rows: list[tuple[str, ...]] = []
    if not path.is_file():
        return rows
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        entry, mark, reason = line.partition("  #")
        parts = tuple(part.strip() for part in entry.split(" | "))
        if not mark or not reason.strip() or len(parts) not in (1, 3):
            raise ValueError(f"{ALLOW}:{number}: an entry is `name.py  # reason` or `path | name.py | problem  # reason`")
        rows.append(parts)
    return rows


def hand_words(source: str, used: set[str]) -> list[str]:
    """The words of `used` a script dispatches by hand (`argv[0] == "chat"`, `args[:1] == ["refresh"]`)."""
    found = []
    for word in sorted(used):
        quoted = r"""["']%s["']""" % re.escape(word)
        if re.search(r"(?:argv\[[01]\]|(?:argv|args)\[:1\]) (?:== \[?|in \([^)]*)" + quoted, source):
            found.append(word)
    return found


def load_parsers(folder: Path, names: dict[str, set[str]]) -> dict[str, dict]:
    result: dict[str, dict] = {n: {"error": "it has no argparse parser"} for n in names}
    wanted: dict[str, list[str]] = {}
    for name, used in names.items():
        source = (folder / name).read_text(encoding="utf-8", errors="replace")
        # A script that reads sys.argv by hand is never run: without a parser to stop at, it would do its work.
        if PARSES_RE.search(source):
            wanted[name] = hand_words(source, used)
    if not wanted:
        return result
    with tempfile.TemporaryDirectory() as empty:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("ASD_", "CLAUDE_", "CODEX_", "PLUGIN_", "XDG_", "GIT_"))}
        env.update(HOME=empty, TMPDIR=empty, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, "-c", LOADER, str(folder.resolve()), json.dumps(wanted)], cwd=empty,
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise ValueError("the parsers could not be read: " + proc.stderr.strip()[-400:])
    result.update(json.loads(proc.stdout))
    return result


def check(root: Path) -> tuple[list[str], list[str], int]:
    """(findings, stale allow entries, command lines checked) for the tree under `root`."""
    folder = root / "scripts"
    scripts = {p.name for p in folder.glob("*.py")}
    found: list[tuple[str, int, str, str | None, str, bool, bool]] = []
    for pattern in DOC_GLOBS:
        for doc in sorted(root.glob(pattern)):
            rel = doc.relative_to(root).as_posix()
            for number, code, fenced in markdown_commands(doc.read_text(encoding="utf-8")):
                for name, problem, rest, whole, prose in invocations(code, fenced, scripts):
                    found.append((rel, number, name, problem, rest, whole, prose))
    findings: list[tuple[str, int, str, str]] = []
    for flow in sorted(root.glob("workflows/*.js")):
        for number, line in enumerate(flow.read_text(encoding="utf-8").split("\n"), 1):
            findings += [(flow.relative_to(root).as_posix(), number, m.group(1), "no such script in scripts/")
                         for m in JS_SCRIPT_RE.finditer(line) if m.group(1) not in scripts]
    used: dict[str, set[str]] = {}
    bare: dict[str, set[str]] = {}  # words that are only named: a script is never run for them
    for _, _, name, _, rest, _, _ in found:
        if name in scripts:
            args = [word for word, _ in tokens(rest)[0]]
            used.setdefault(name, set())
            bare.setdefault(name, set())
            if args and re.fullmatch(r"[a-z][a-z-]*", args[0]):
                if any(a.startswith("-") for a in args[1:]):
                    used[name].add(args[0])
                else:
                    bare[name].add(args[0])
    parsers = load_parsers(folder, used)
    sources = {n: (folder / n).read_text(encoding="utf-8", errors="replace") for n in parsers}
    extra = {n: REQUIRED_RE.findall(source) for n, source in sources.items()}
    for rel, number, name, problem, rest, whole, prose in found:
        if problem:
            findings.append((rel, number, name, problem))
        if name not in scripts:
            continue
        parser = parsers[name]
        args, partial = tokens(rest)

        def spelled() -> list[tuple[str, int, str, str]]:
            """With no parser for this command, each flag must at least be one the script spells."""
            known = literal_flags(folder, sources[name])
            return [(rel, number, name, f"no flag {flag}") for flag in
                    (w.split("=")[0] for w, _ in args if re.match(r"--[a-z]", w)) if flag not in known]

        if prose:
            if "error" in parser:
                findings += spelled()
            else:
                known = parser_flags(parser)
                findings += [(rel, number, name, f"no flag {flag}") for flag in
                             (w.split("=")[0] for w, _ in args if re.fullmatch(r"--[a-z][a-z0-9-]*(=.*)?", w))
                             if not any(k.startswith(flag) for k in known)]
            continue
        word = args[0][0] if args else ""
        if word in bare[name] - used[name] and word in hand_words(sources[name], {word}):
            findings += spelled()
            continue
        if word in parser.get("words", {}) and word not in (parser.get("sub") or {}):
            parser, args = parser["words"][word], args[1:]
            if "error" in parser:
                findings += spelled()
                continue
        if "error" in parser:
            findings += spelled()
            if args:
                findings.append((rel, number, name, f"cannot be checked ({parser['error']}): name it in {ALLOW}"))
            continue
        findings += [(rel, number, name, p) for p in check_arguments(parser, args, partial, whole, extra[name])]
    allow = read_allow(root)
    used: set[tuple[str, ...]] = set()
    kept: list[str] = []
    for rel, number, name, problem in findings:
        row = next((r for r in allow if (len(r) == 1 and r[0] == name and problem.startswith("cannot be checked"))
                    or (len(r) == 3 and fnmatch.fnmatch(rel, r[0]) and r[1] == name and r[2] in problem)), None)
        if row:
            used.add(row)
        else:
            kept.append(f"{rel}:{number}  {name}  {problem}")
    stale = [" | ".join(row) for row in allow if row not in used]
    return list(dict.fromkeys(kept)), stale, len(found)


def run(root: Path) -> int:
    if not (root / "scripts").is_dir() or not (root / "references").is_dir():
        print(f"check_command_lines: {root} has no scripts/ and references/", file=sys.stderr)
        return 2
    if sys.version_info < (3, 12):  # an older interpreter cannot load the scripts, so every line would be a finding
        print("check_command_lines: needs Python 3.12 or later", file=sys.stderr)
        return 2
    try:
        findings, stale, count = check(root)
    except (OSError, ValueError, subprocess.TimeoutExpired) as err:
        print(f"check_command_lines: {err}", file=sys.stderr)
        return 2
    for line in findings:
        print(line)
    for row in stale:
        print(f"{ALLOW}  stale entry matched nothing: {row}")
    total = len(findings) + len(stale)
    print(f"{'FAIL' if total else 'PASS'} — {count} command line(s), {total} finding(s)")
    return 1 if total else 0


FAKE_TOOL = '''import argparse
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("write")
    p.add_argument("item")
    p.add_argument("--from-file", required=True)
    p.add_argument("--root")
    sub.add_parser("show")
    ap.parse_args()
main()
'''
FAKE_GATES = '''import argparse
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("gates", nargs="?", metavar="GATES_FILE")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--paths", nargs="+")
    ap.add_argument("--kind", choices=("lint", "test"))
    args = ap.parse_args()
    if not args.gates:
        ap.error("GATES_FILE is required unless --selftest")
main()
'''

CASES = (
    ("a right command", "`python3 scripts/tool.py write W-1 --from-file -`", []),
    ("an unknown subcommand", "`tool.py replace <dossier>`", ["no subcommand `replace`"]),
    ("an unknown flag", "`tool.py show --base <sha>`", ["no flag --base for show"]),
    ("a flag inside brackets is still checked", "`tool.py write <ID> [--nope X]`", ["no flag --nope"]),
    ("a missing required flag", "`python3 scripts/tool.py write <ID>`", ["required argument --from-file is missing"]),
    ("a missing positional", "`python3 scripts/tool.py write --from-file f`", ["required argument item is missing"]),
    ("a mention asks for no required argument", "`tool.py write --root <X>`", []),
    ("an ellipsis leaves the rest out", "`python3 scripts/tool.py write <ID> …`", []),
    ("an unexpected argument", "`python3 scripts/tool.py show a.ts`", ["unexpected argument `a.ts`"]),
    ("a placeholder with spaces is one value",
     "`python3 ${PLUGIN_ROOT}/scripts/tool.py write <the dossier id> --from-file\n<a file of yours>`", []),
    ("a span wrapped onto two lines", "run `python3\n  scripts/tool.py write X --bad`",
     ["no flag --bad", "required argument --from-file is missing"]),
    ("a fenced block with a continuation",
     "```bash\npython3 \"${CLAUDE_PLUGIN_ROOT}/scripts/tool.py\" write W-1 \\\n  --root /x\n```",
     ["required argument --from-file is missing"]),
    ("a heredoc body is no command", "```\npython3 scripts/tool.py write W-1 --from-file - <<'EOF'\n"
                                     "tool.py replace\nEOF\n```", []),
    ("a pipe ends the command", "`python3 scripts/tool.py show | sort --nope`", []),
    ("a requirement the script states itself", "`python3 scripts/gates.py --list`",
     ["required argument GATES_FILE is missing"]),
    ("a flag that takes several values", "`python3 scripts/gates.py g.yaml --paths a b c`", []),
    ("a script that does not exist", "`python3 ${PLUGIN_ROOT}/scripts/gone.py --x`", ["no such script"]),
    ("a target repository's script", "`scripts/theirs.py --x`", []),
    ("a plugin script at a wrong path", "`python3 tool.py show`", ["wrong path"]),
    ("a script with no parser", "`plain.py --spelled`", ["cannot be checked"]),
    ("a file named in prose is no command", "Read `scripts/tool.py` and `grep -n x scripts/tool.py --nope`.", []),
    ("a script named as another command's text", "`git log --grep 'tool.py --nope'`", []),
    ("a fenced command wrapped with no backslash",
     "```\npython3 scripts/tool.py write W-1\n  --from-file f [--root X]\n```", []),
    ("an indented line of a later block joins nothing",
     "```\npython3 scripts/tool.py show\n```\n\n```\n  --nope\n```", []),
    ("a dot is a value", "`python3 scripts/tool.py write . --from-file -`", []),
    ("what follows -- is handed on", "`python3 scripts/gates.py g -- pytest -q`", []),
    ("a sentence in a quoted block", "```\ntool.py warns otherwise.\n```", []),
    ("a named subcommand asks for nothing", "`python3 scripts/tool.py write`", []),
    ("a subcommand dispatched by hand has its own flags", "`python3 scripts/hand.py chat --text <t> --nope`",
     ["no flag --nope"]),
    ("a hand-dispatched word with no flag is not run", "`python3 scripts/hand.py revive`", []),
    ("SCRIPTS_DIR names scripts/", "`python3 SCRIPTS_DIR/tool.py show --nope`", ["no flag --nope"]),
    ("a quoted variable prefix", "`python3 \"$PLUGIN_ROOT\"/scripts/tool.py show --nope`", ["no flag --nope"]),
    ("a quoted braced prefix", "`\"${CLAUDE_PLUGIN_ROOT}\"/scripts/tool.py show --nope`", ["no flag --nope"]),
    ("a prefix with spaces", "`python3 <plugin root>/scripts/tool.py show --nope`", ["no flag --nope"]),
    ("a versioned interpreter", "`python3.13 scripts/tool.py show --nope`", ["no flag --nope"]),
    ("a fenced command with a backtick in its comment", "```\npython3 scripts/tool.py show --nope  # or `x`\n```",
     ["no flag --nope"]),
    ("a permission pattern naming no script", '```\n  "python3 *scripts/gone.py *": allow\n```', ["no such script"]),
    ("a permission pattern's flags", '```\n  "python3 *scripts/tool.py show --nope *": allow\n```', ["no flag --nope"]),
    ("a permission pattern is no command", '```\nbash:\n  "python3 *scripts/tool.py show *": allow\n```', []),
    ("an unrecognised prefix", "`python3 $R/scripts/tool.py show`", ["unrecognised path prefix `$R/scripts/`"]),
    ("an id in place of the subcommand", "`python3 scripts/tool.py W-1`", ["no subcommand `W-1`"]),
    ("a placeholder or alternatives for the subcommand", "`python3 scripts/tool.py <verb>` `python3 scripts/tool.py write|show`", []),
    ("a flag value outside its choices", "`gates.py g --kind other` `gates.py g --kind=nope`",
     ["`other` is not a choice for --kind", "`nope` is not a choice for --kind"]),
    ("a flag value among its choices", "`gates.py g --kind lint` `gates.py g --kind <k>`", []),
    ("a command in prose has its flags checked", "Run python3 scripts/tool.py write x --root y --nope now.", ["no flag --nope"]),
    ("a bare name that starts a line of prose", "tool.py show --nope is the call.", ["no flag --nope"]),
    ("a plugin path mid-command", "`timeout 9 ${PLUGIN_ROOT}/scripts/tool.py show --nope`", ["no flag --nope"]),
    ("a heredoc body's command has its flags checked", "```\ncat <<EOF\npython3 scripts/tool.py show --nope\nEOF\n```",
     ["no flag --nope"]),
    ("a script with no parser spells its flags", "`plain.py --spelled --nope`", ["cannot be checked", "no flag --nope"]),
)
FAKE_HAND = '''import argparse, sys
argv = sys.argv[1:]
if argv and argv[0] == "revive":
    open(__file__ + ".ran", "w").close()
    sys.exit(0)
if argv and argv[0] == "chat":
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", required=True)
    ap.parse_args(argv[1:])
else:
    argparse.ArgumentParser().parse_args(argv)
'''


def selftest() -> int:
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for folder in ("scripts", "references", "workflows"):
            (root / folder).mkdir()
        (root / "scripts" / "tool.py").write_text(FAKE_TOOL, encoding="utf-8")
        (root / "scripts" / "gates.py").write_text(FAKE_GATES, encoding="utf-8")
        (root / "scripts" / "plain.py").write_text("import sys\nif '--spelled' in sys.argv:\n    print(sys.argv)\n", encoding="utf-8")
        (root / "scripts" / "hand.py").write_text(FAKE_HAND, encoding="utf-8")
        doc = root / "references" / "doc.md"
        for name, text, want in CASES:
            doc.write_text(text + "\n", encoding="utf-8")
            got = check(root)[0]
            if len(got) != len(want) or not all(any(w in g for g in got) for w in want):
                failures.append(f"{name}: want {want}, got {got}")
        if (root / "scripts" / "hand.py.ran").exists():
            failures.append("a script was run for a word that takes no flag")
        doc.write_text("text\n\nand `tool.py replace`\n", encoding="utf-8")
        (root / "workflows" / "w.js").write_text("const c = root + '/scripts/absent.py'\n", encoding="utf-8")
        got = check(root)[0]
        if not (any(g.startswith("references/doc.md:3  tool.py  no subcommand") for g in got)
                and any(g.startswith("workflows/w.js:1  absent.py  no such script") for g in got)):
            failures.append(f"a finding names path, line and script; a workflow's script path is checked: {got}")
        (root / "workflows" / "w.js").unlink()
        allow = root / ALLOW
        allow.write_text("references/doc.md | tool.py | no subcommand  # on purpose\nplain.py  # unused\n",
                         encoding="utf-8")
        got, stale, _ = check(root)
        if got or stale != ["plain.py"]:
            failures.append(f"an allow entry clears its finding and an unused one is stale: {got} {stale}")
        with contextlib.redirect_stdout(io.StringIO()):
            if run(root) != 1:
                failures.append("a stale allow entry fails the lint")
        doc.write_text("`python3 tool.py show` `plain.py --spelled`\n", encoding="utf-8")
        allow.write_text("tool.py  # too wide\nplain.py  # no parser\n", encoding="utf-8")
        got, stale, _ = check(root)
        if not (len(got) == 1 and "wrong path" in got[0] and stale == ["tool.py"]):
            failures.append(f"a whole-script entry clears only `cannot be checked`: {got} {stale}")
        doc.write_text("text\n\nand `tool.py replace`\n", encoding="utf-8")
        with tempfile.TemporaryDirectory() as away:
            mark = os.path.join(away, "written")
            (root / "scripts" / "sly.py").write_text(
                "# no ArgumentParser here\nopen(%r, 'w').close()\n" % mark, encoding="utf-8")
            (root / "scripts" / "net.py").write_text(
                "# ArgumentParser\nimport socket\nsocket.socket().close()\n", encoding="utf-8")
            got = load_parsers(root / "scripts", {"sly.py": set(), "net.py": set()})
            if os.path.exists(mark) or "a write outside" not in got["sly.py"]["error"] \
                    or "socket." not in got["net.py"]["error"]:
                failures.append(f"a script's writes and sockets are stopped: {got}")
        allow.write_text("plain.py\n", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            if run(root) != 2:
                failures.append("an allow entry with no reason is unusable input")
        allow.unlink()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = run(root)
        if rc != 1 or "1 finding(s)" not in out.getvalue():
            failures.append(f"findings exit 1: {rc} {out.getvalue()!r}")
    for failure in failures:
        print("FAIL", failure)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(REPO), help="plugin checkout (default: this one)")
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    return run(Path(args.root).resolve())


if __name__ == "__main__":
    sys.exit(main())
