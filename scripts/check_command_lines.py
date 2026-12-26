#!/usr/bin/env python3
"""Check every script command line in the instruction texts against the script's own parser.

A command an agent copies from a text must run as written. This reads the
inline code spans and fenced blocks of `references/`, `commands/`,
`primary-agents/`, `sub-agents/` and `skills/`, and asks each script's real
`argparse` parser about every invocation:

- the script exists, at `scripts/`;
- the subcommand exists;
- every flag exists for that subcommand;
- a whole command (`python3 …`, or a line of a fenced block) has its required
  arguments and no argument the parser would refuse.

In `workflows/*.js` only the script paths are checked.

A text stays free to abbreviate: `<placeholders>` are values, `[…]` is
optional, `…` or `...` means the rest is left out, and a span without `python3`
is a mention whose required arguments are not asked for.

# The allow file

`scripts/check_command_lines.allow`, one entry per line, always with a reason:

    name.py  # why this script's command lines cannot be checked
    path | name.py | part of the problem text  # why this one finding is right

Usage:
    check_command_lines.py [--root DIR]
    check_command_lines.py --selftest

Prints `path:line  script  problem`, one per finding. Exit codes: 0 clean,
1 findings, 2 unusable input. No third-party imports.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOC_GLOBS = ("references/**/*.md", "commands/*.md", "primary-agents/*.md", "sub-agents/*.md", "skills/**/*.md")
ALLOW = "scripts/check_command_lines.allow"
HOLE = "PH"  # what a placeholder, a quoted string or a shell expansion becomes

SCRIPT_RE = re.compile(r"""(?<![^\s"'(=])(?P<prefix>[^\s"'`()=]*?)(?P<name>[A-Za-z][A-Za-z0-9_-]*\.py)(?=["']?(?:\s|$|[;|&)]))""")
PYTHON_RE = re.compile(r"""(?:^|[\s;&|(])(?:python3?|\$PYTHON)(?:\s+-[A-Za-z]+)*\s+["']?$""")
START_RE = re.compile(r"""(?:^|&&|;|\|\|)\s*(?:\$\s+)?(?:[A-Z_]+=\S*\s+)*["']?$""")
PLUGIN_PREFIX_RE = re.compile(r"""^["']?(?:\$\{?(?:CLAUDE_)?PLUGIN_ROOT\}?["']?/|<S>/|<plugin>/|<PLUGIN_ROOT>/)""")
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
for name, words in wanted.items():
    path = os.path.join(scripts, name)
    result[name] = read(path, [])
    result[name]["words"] = {word: read(path, [word]) for word in words}
json.dump(result, real)
'''


def markdown_commands(text: str) -> list[tuple[int, str, bool]]:
    """(line number, code, in a fenced block) for every fenced logical line and inline span."""
    out: list[tuple[int, str, bool]] = []
    paragraph: list[tuple[int, str]] = []

    def flush() -> None:
        if not paragraph:
            return
        first = paragraph[0][0]
        joined = "\n".join(line for _, line in paragraph)
        for match in SPAN_RE.finditer(joined):
            code = " ".join(part.strip().rstrip("\\") for part in match.group(2).split("\n"))
            out.append((first + joined.count("\n", 0, match.start(2)), code.strip().replace("\\|", "|"), False))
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
            elif "`" in code:  # a quoted text, not a shell block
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
            if spec is None or "=" in word:
                continue
            given += 1
            nargs = spec["nargs"]
            limit = nargs if isinstance(nargs, int) else (1 if nargs == "?" else len(args))
            took = 0
            while took < limit and i < len(args) and not re.match(r"-{1,2}[A-Za-z]|--$", args[i][0]):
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
            if re.fullmatch(r"[a-z][a-z0-9_-]*", word):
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


def invocations(code: str, fenced: bool, scripts: set[str]):
    """(script name, path problem or None, text after the name, is a whole command) for each script run in `code`."""
    for match in SCRIPT_RE.finditer(code):
        before = code[:match.start()]
        prefix, name = match.group("prefix"), match.group("name")
        python = bool(PYTHON_RE.search(before))
        if not python and not START_RE.search(before):
            continue
        plugin = PLUGIN_PREFIX_RE.match(prefix)
        tail = prefix[plugin.end():] if plugin else prefix.lstrip("\"'")
        rooted = bool(plugin) and plugin.group(0).rstrip("/").endswith("<S>")
        problem = None
        if name not in scripts:
            if not (plugin and tail in ("", "scripts/") or python and tail == "scripts/"):
                continue
            problem = "no such script in scripts/"
        elif tail != "scripts/" and not (tail == "" and (rooted or not plugin and not python)):
            if tail == "" and (python or plugin):
                problem = f"wrong path: the script is scripts/{name}"
            else:
                continue
        rest = code[match.end():].lstrip("\"'")
        if fenced and not prefix and not python and not re.match(r"\s*(?:-|<|\[)", rest):
            continue  # a sentence inside a quoted block that starts with a script's name
        yield name, problem, rest, python or fenced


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
        env = {k: v for k, v in os.environ.items() if not k.startswith("ASD_")}
        env.update(HOME=empty, PYTHONDONTWRITEBYTECODE="1")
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
    found: list[tuple[str, int, str, str | None, str, bool]] = []
    for pattern in DOC_GLOBS:
        for doc in sorted(root.glob(pattern)):
            rel = doc.relative_to(root).as_posix()
            if "/fixtures/" in rel:
                continue
            for number, code, fenced in markdown_commands(doc.read_text(encoding="utf-8")):
                for name, problem, rest, whole in invocations(code, fenced, scripts):
                    found.append((rel, number, name, problem, rest, whole))
    findings: list[tuple[str, int, str, str]] = []
    for flow in sorted(root.glob("workflows/*.js")):
        for number, line in enumerate(flow.read_text(encoding="utf-8").split("\n"), 1):
            findings += [(flow.relative_to(root).as_posix(), number, m.group(1), "no such script in scripts/")
                         for m in JS_SCRIPT_RE.finditer(line) if m.group(1) not in scripts]
    used: dict[str, set[str]] = {}
    bare: dict[str, set[str]] = {}  # words that are only named: a script is never run for them
    for _, _, name, _, rest, _ in found:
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
    for rel, number, name, problem, rest, whole in found:
        if problem:
            findings.append((rel, number, name, problem))
        if name not in scripts:
            continue
        parser = parsers[name]
        args, partial = tokens(rest)
        word = args[0][0] if args else ""
        if word in bare[name] - used[name] and word in hand_words(sources[name], {word}):
            continue
        if word in parser.get("words", {}) and word not in (parser.get("sub") or {}):
            parser, args = parser["words"][word], args[1:]
            if "error" in parser:
                continue
        if "error" in parser:
            if args:
                findings.append((rel, number, name, f"cannot be checked ({parser['error']}): name it in {ALLOW}"))
            continue
        findings += [(rel, number, name, p) for p in check_arguments(parser, args, partial, whole, extra[name])]
    allow = read_allow(root)
    used: set[tuple[str, ...]] = set()
    kept: list[str] = []
    for rel, number, name, problem in findings:
        row = next((r for r in allow if (len(r) == 1 and r[0] == name)
                    or (len(r) == 3 and r[0] == rel and r[1] == name and r[2] in problem)), None)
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
        print(f"check_command_lines: stale allow entry matched nothing: {row}", file=sys.stderr)
    print(f"{'FAIL' if findings else 'PASS'} — {count} command line(s), {len(findings)} finding(s)")
    return 1 if findings else 0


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
    ("a script with no parser", "`plain.py --go`", ["cannot be checked"]),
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
        (root / "scripts" / "plain.py").write_text("import sys\nprint(sys.argv)\n", encoding="utf-8")
        (root / "scripts" / "hand.py").write_text(FAKE_HAND, encoding="utf-8")
        doc = root / "references" / "doc.md"
        for name, text, want in CASES:
            doc.write_text(text + "\n", encoding="utf-8")
            got = check(root)[0]
            if len(got) != len(want) or not all(w in g for w, g in zip(want, got)):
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
