#!/usr/bin/env python3
"""Claude Code PreToolUse hook: refuse six Bash shapes that the learned rules name and agents repeat.

Each refusal is the exact core of a rule, narrow on purpose (a missed case costs less than a
false refusal), and its message names the form that passes. The first shape is, where the guard
can read the command exactly, not refused: the call runs in the form that keeps the verdict.

- A verdict tool piped through `head`, `tail` or `grep` (LRN-0112, which keeps LRN-0109).
  The pipeline reports the FILTER's exit status, almost always 0, and any count taken from the
  window counts the window rather than the run. The known verdict commands: `cargo test`,
  `cargo nextest`, `cargo clippy`, `pytest`, `bun test`, `dotnet test`, `go test`,
  `npm|yarn|pnpm test`, `jest`, `vitest`, and the plugin's own gates (`run_tests.py`,
  `run_gates.py`, `gate_commit.py`, `check_*`, `validate_*`, `verify_*`, `lint_*`,
  `mutation_check.py`). A pipeline that also passes through `tee` keeps the whole log and
  passes; a listing run (`--list`, `--collect-only`, `--help`, `--version`) is no verdict.
  A pipeline in the plain shape `VERDICT | FILTER [| ...]` is not refused. The hook returns the
  same call with a changed command (`updatedInput`, and no permission decision, so the permission
  rules and the auto mode classifier judge the changed command as they judge any other): the
  verdict stage writes its whole output to a new file from `mktemp`, the filters read that file,
  one last line gives the stage's own status and the file's path, and the pipeline ends with that
  status. The agent gets the window it asked for, the true status and a whole log, and the run
  happens once. The rest of the command, on the same line or on other lines, is kept as written.
  A command keeps the refusal when one of its verdict pipelines is in another shape: a
  substitution, a heredoc, a group, an or-list or a background job in the command, `&&` after the
  pipeline, the pipeline as the condition of an `if` or a loop, a comment on its line, a use of
  `PIPESTATUS`, a verdict stage that is not the first stage or that starts with `exec`, a filter
  with its own `<`. The log files stay in the temporary directory until the system clears it.
- A destructive git command over a path that holds uncommitted work (LRN-0022): `git checkout
  -- PATH`, `git restore PATH` (worktree), `git clean -f` while `git status` shows the path (or,
  for `clean`, anything) dirty. Uncommitted work has no other copy; `safe_revert.py` copies first.
  `git stash` is not covered: it keeps the work, and a refusal would hit legitimate use.
- A `>` redirect onto an existing, non-empty, writable secret-named file (LRN-0044): `.env`,
  `*.pem`, `*.key`, `*.enc.*`, `*secret*`, `*credential*` and the like. The shell truncates the
  target before the command runs, so a failing command destroys the file and writes nothing.
  Not covered: a redirect onto an ignored file by any other name, `>>`, and `tee -a`.
- A branch switch with no `-C <path>` while the repository has more than one checkout
  (LRN-0165): `git checkout BRANCH` / `git switch BRANCH` lands in whichever checkout the shell
  fell back to when its working directory was dropped. Name the checkout and verify the head.
- A `git push` that would ship the contract's doc comments, in a repository whose profile says
  `contract_docs: strip_before_push` (references/formats/repo-profile.md). The committed HEAD of
  the checkout (`-C <path>` or the working directory) is checked by
  `strip_contract_docs.push_refusal`: a doc comment the build added to a contract-surface symbol
  refuses the push, and the message names the strip command. Unlike the others, this one needs no
  `.discovery/` (a repository that keeps its profile off-tree has none). `--delete` and `--dry-run`
  pushes are not judged; errors allow the push.
- A command the repository profile blocks (`guardrails.blocked_commands`, a list of glob patterns,
  references/formats/repo-profile.md). Each stage of a compound command is matched on its own,
  after the wrappers above, a `./` or leading directories on the program, `pnpm|npm|yarn run` and
  `pnpm -C <dir>` / `--dir` / `--filter <x>` are taken off, and `bash|sh|zsh -c '<text>'` is
  judged as its own command line. This guard runs in every repository that has a profile file,
  with or without `.discovery/`.

# Configuration

    ASD_BASH_GUARD       0 turns it off (default on); `all` guards every repository
    ASD_VERDICT_REWRITE  0 refuses the plain verdict pipe too, as before (default on: it runs in
                         the kept form). Set it for a Claude Code version that ignores `updatedInput`
                         from a hook that gives no permission decision: there the pipe runs unchanged.

Only a repository the pipeline runs in is guarded: one with a `.discovery/` directory at or above
the working directory. Elsewhere the hook says nothing.

# Usage

    bash_guard.py            read the hook input on stdin (Claude Code)
    bash_guard.py --selftest

The hook fails open: unreadable input, an unparsable command or a failing git call allows it.
Quoted text and heredoc bodies are never judged. Exit code: always 0; the decision travels as
JSON on stdout.

No third-party imports: this runs wherever python3 and git do.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile

OPERATORS = {"&&", "||", ";", "&", "|", "(", ")", ";;"}
WRAPPERS = {"rtk", "time", "env", "command", "nohup", "sudo", "uv", "run", "exec"}
FILTERS = {"head", "tail", "grep", "egrep", "fgrep"}
LISTING = {"--list", "--collect-only", "--co", "--help", "-h", "--version", "-V", "--dry-run"}
GATE_SCRIPT = re.compile(
    r"^(?:check_[\w-]+|validate_[\w-]+|verify_[\w-]+|lint_[\w-]+|run_tests|run_gates|gate_commit|mutation_check)"
    r"\.(?:py|sh)$")
SECRET_NAME = ("*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keytab", "*.enc.*", "*.sops.*", "*secret*",
               "*credential*", "*password*", "id_rsa", "id_ed25519", ".netrc")
SECRET_EXEMPT = (".example", ".sample", ".template", ".dist", ".tmpl")
DEFAULT_BRANCH_HINT = "git -C <absolute checkout path> checkout BRANCH, then git -C <path> rev-parse --abbrev-ref HEAD"
VERDICT_MARK = "verdict guard:"
UNREAD = ("`", "$(", "<(", ">(", "<<", "\r", "PIPESTATUS", "pipestatus")
SEPARATORS = ("&&", ";", "\n")
PLAIN_VARIABLE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")


def commands(line: str) -> list[list[str]]:
    """The tokens of one shell line, split into pipelines' stages with the `|` operator kept."""
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    tokens = list(lex)
    out: list[list[str]] = [[]]
    for token in tokens:
        out[-1].append(token)
    return out


def split_pipelines(tokens: list[str]) -> list[list[list[str]]]:
    """Tokens → a list of pipelines, each a list of stages (token lists)."""
    pipelines: list[list[list[str]]] = [[[]]]
    for token in tokens:
        if token in ("&&", "||", ";", "&", ";;", "(", ")"):
            if pipelines[-1][-1] or len(pipelines[-1]) > 1:
                pipelines.append([[]])
        elif token == "|":
            pipelines[-1].append([])
        else:
            pipelines[-1][-1].append(token)
    return [p for p in pipelines if any(p)]


def logical_lines(command: str) -> list[str]:
    """The command's lines with heredoc bodies and blank lines removed."""
    out: list[str] = []
    terminator: str | None = None
    for line in command.split("\n"):
        if terminator is not None:
            if line.strip() == terminator:
                terminator = None
            continue
        out.append(line)
        found = re.search(r"<<-?\s*['\"]?([A-Za-z_][\w-]*)['\"]?", line)
        if found:
            terminator = found.group(1)
    return [l for l in out if l.strip()]


def strip_wrappers(stage: list[str]) -> list[str]:
    i = 0
    while i < len(stage):
        t = stage[i]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", t) or os.path.basename(t) in WRAPPERS:
            i += 1
        else:
            break
    return stage[i:]


def is_verdict(stage: list[str]) -> str | None:
    """The tool's name when this stage runs a known verdict command (not a listing run)."""
    tokens = strip_wrappers(stage)
    if not tokens or any(t in LISTING for t in tokens):
        return None
    head = os.path.basename(tokens[0])
    rest = [t for t in tokens[1:] if not t.startswith("+")]
    if head in ("python", "python3"):
        if rest[:2] == ["-m", "pytest"]:
            return "pytest"
        script = next((os.path.basename(t) for t in rest if not t.startswith("-")), "")
        return script if GATE_SCRIPT.match(script) else None
    if head in ("pytest", "py.test", "jest", "vitest"):
        return head
    if head == "cargo":
        sub = next((t for t in rest if not t.startswith("-")), "")
        return f"cargo {sub}" if sub in ("test", "nextest", "clippy") else None
    if head in ("bun", "dotnet", "go"):
        return f"{head} test" if (rest[:1] == ["test"]) else None
    if head in ("npm", "yarn", "pnpm"):
        return f"{head} test" if rest[:1] == ["test"] else None
    if head in ("bash", "sh") and rest:
        head = os.path.basename(rest[0])
    return head if GATE_SCRIPT.match(head) else None


def verdict_refusal(pipeline: list[list[str]]) -> str | None:
    if len(pipeline) < 2:
        return None
    names = [os.path.basename(strip_wrappers(s)[0]) if strip_wrappers(s) else "" for s in pipeline]
    if "tee" in names:
        return None  # the whole log is kept; the window is the reader's choice
    for index, stage in enumerate(pipeline[:-1]):
        tool = is_verdict(stage)
        later = [n for n in names[index + 1:] if n in FILTERS]
        if tool and later:
            return (
                f"{VERDICT_MARK} `{tool} ... | {later[0]}` reports {later[0]}'s exit status (almost always 0) and "
                f"shows a window of the verdict, which reads exactly like the whole one (LRN-0112). Run it "
                f"whole and read the status on the next line: `{tool} ... > run.log 2>&1; echo exit=$?`, then "
                f"read the summary line or totals from run.log (grep -c / grep \"^test result:\" run.log). "
                f"Under cargo test add --no-fail-fast. `| tee run.log | tail` is fine when you only want a window."
            )
    return None


def top_level(text: str) -> list[tuple[str, int, int]] | None:
    """The marks of a plain shell text that stand outside quotes, as (mark, start, end).

    The marks: `;`, `&&` and a newline (they end a segment), `|`, `<`, and `#` for a comment up to the end
    of its line. None for a text this scanner does not read exactly: a substitution, a heredoc, a group, an
    or-list, a background job, a `${...}` other than `${NAME}`, a `$'...'` or `$"..."` string, an open
    quote, or a text that reads the status of a pipeline's stages (`PIPESTATUS`).
    """
    if any(mark in text for mark in UNREAD) or "${" in PLAIN_VARIABLE.sub("", text):
        return None
    found: list[tuple[str, int, int]] = []
    quote, word_start, i = "", True, 0
    while i < len(text):
        ch, nxt, prev = text[i], text[i + 1:i + 2], text[i - 1:i] if i else ""
        if quote:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch == "\\":
            i, word_start = i + 2, False
            continue
        if ch in ("'", '"'):
            quote, word_start, i = ch, False, i + 1
            continue
        if ch == "$" and nxt == "{":
            i, word_start = text.index("}", i) + 1, False
            continue
        if ch == "$" and nxt in ("'", '"'):
            return None  # `$'...'` and `$"..."` quote by other rules
        if ch in "(){}":
            return None
        if ch == "#" and word_start:
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            found.append(("#", i, end))
            i = end
            continue
        if ch == "&" and nxt != "&":
            if prev in ("<", ">") or nxt == ">":
                i += 1
                continue  # `2>&1`, `&>`: a part of a redirect
            return None
        if (ch == "|" and (nxt in ("|", "&") or prev == ">")) or (ch == ";" and nxt == ";"):
            return None
        if ch in "&|;<\n":
            width = 2 if ch == "&" else 1
            found.append((text[i:i + width], i, i + width))
            i, word_start = i + width, True
            continue
        word_start = ch.isspace()
        i += 1
    return None if quote else found


def kept_pipeline(stages: list[str]) -> str:
    """`VERDICT | FILTER [| ...]` as one compound command that keeps the verdict: its status and its whole output."""
    chain = " | ".join([stages[1] + ' < "$__asd_log"'] + stages[2:])
    return (
        'if __asd_log=$(mktemp "${TMPDIR:-/tmp}/asd-verdict.XXXXXX"); then '
        "{ " + stages[0] + '; } > "$__asd_log" && __asd_s=0 || __asd_s=$?; '
        + chain + " || :; "
        'echo "[verdict guard] exit=${__asd_s} is the status of the run itself; a pipe gives the status of its '
        'last stage. The filter read the whole output: ${__asd_log}"; (exit ${__asd_s}); '
        'else echo "[verdict guard] no temporary file: run the command again with its output in a file you name"; '
        "false; fi"
    )


def verdict_rewrite(command: str, cwd: str) -> str | None:
    """The command with each refused verdict pipeline run in the form that keeps its verdict, or None.

    A pipeline `VERDICT | FILTER [| ...]` becomes one compound command: the verdict stage writes its whole
    output to a new temporary file, the filters read that file, a last line gives the stage's own status
    and the file's path, and the compound command ends with that status. The text of each stage, and all
    the text around the pipeline, is kept as written. None when one refused pipeline is not in that shape,
    and the refusal then stands: the verdict stage is not the first stage or starts with `exec` (which
    would replace the shell), a filter reads a file of its own with `<`, a comment is on the pipeline's
    line, `&&` follows the pipeline or the pipeline is in the condition of an `if`, `while` or `until`
    (both act on the filter's status), or `top_level` does not read the text. The changed command must
    pass every check of this guard, or the answer is None.
    """
    text = command.strip()
    marks = top_level(text)
    if not marks:
        return None
    cuts = [m for m in marks if m[0] in SEPARATORS] + [("", len(text), len(text))]
    out: list[str] = []
    changed, in_condition, begin = False, False, 0
    for after, stop, resume in cuts:
        segment = text[begin:stop]
        first = segment.split()[:1]
        if first and first[0] in ("if", "elif", "while", "until"):
            in_condition = True
        elif first and first[0] in ("then", "do"):
            in_condition = False
        pipes = [start for mark, start, _ in marks if mark == "|" and begin <= start < stop]
        if pipes:
            edges = [begin - 1] + pipes + [stop]
            stages = [text[a + 1:b].strip() for a, b in zip(edges, edges[1:])]
            try:
                tokens = [_lex(stage) for stage in stages]
            except ValueError:
                return None
            if verdict_refusal(tokens):
                bare = strip_wrappers(tokens[0])
                wrappers = [os.path.basename(t) for t in tokens[0][:len(tokens[0]) - len(bare)]]
                if (after == "&&" or in_condition or not all(stages) or "exec" in wrappers
                        or not is_verdict(tokens[0]) or any(is_verdict(t) for t in tokens[1:])
                        or any(stage.endswith("\\") for stage in stages)
                        or any((mark == "#" and begin <= start < stop) or (mark == "<" and pipes[0] < start < stop)
                               for mark, start, _ in marks)):
                    return None
                segment = segment[:len(segment) - len(segment.lstrip())] + kept_pipeline(stages)
                changed = True
        out.append(segment + text[stop:resume])
        begin = resume
    new = "".join(out)
    return new if changed and not refusal(new, cwd) else None


def git_context(tokens: list[str]) -> tuple[str | None, str, list[str], bool]:
    """(checkout dir given with -C or None, subcommand, its arguments, True when it is `git`)."""
    tokens = strip_wrappers(tokens)
    if not tokens or os.path.basename(tokens[0]) != "git":
        return None, "", [], False
    i, directory = 1, None
    while i < len(tokens):
        t = tokens[i]
        if t == "-C" and i + 1 < len(tokens):
            directory, i = tokens[i + 1], i + 2
        elif t in ("-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(tokens):
            if t in ("--git-dir", "--work-tree"):
                directory = directory or tokens[i + 1]
            i += 2
        elif t.startswith("-"):
            i += 1
        else:
            break
    return directory, tokens[i] if i < len(tokens) else "", tokens[i + 1:], True


def run_git(cwd: str, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def destructive_refusal(stage: list[str], cwd: str) -> str | None:
    directory, sub, args, is_git = git_context(stage)
    if not is_git or sub not in ("checkout", "restore", "clean"):
        return None
    where = directory if directory and os.path.isabs(directory) else os.path.join(cwd, directory or "")
    paths: list[str] = []
    if sub == "checkout" and "--" in args:
        paths = args[args.index("--") + 1:] or ["."]
    elif sub == "checkout" and args == ["."]:
        paths = ["."]
    elif sub == "restore":
        if "--staged" in args and "--worktree" not in args and "-W" not in args:
            return None  # the index only: the working tree is untouched
        paths = [a for a in args if not a.startswith("-") and not a.startswith("--source")]
        if "-s" in args and paths:
            paths = [a for a in paths if a != args[args.index("-s") + 1]]
        paths = paths or ["."]
    elif sub == "clean":
        if not any(a.startswith("-") and ("f" in a and not a.startswith("--") or a == "--force") for a in args):
            return None
        if any(a in ("-n", "--dry-run") or (a.startswith("-") and not a.startswith("--") and "n" in a) for a in args):
            return None
        paths = [a for a in args if not a.startswith("-")] or ["."]
    if not paths:
        return None
    status = run_git(where, "status", "--porcelain", "--", *paths)
    if not status or not status.strip():
        return None
    if sub == "clean" and "??" not in status:
        return None
    first = status.strip().splitlines()[0][3:]
    return (
        f"destructive git guard: `git {sub}` over a path that holds uncommitted work ({first}). Uncommitted "
        f"work has no other copy (LRN-0022). Commit it first, or run scripts/safe_revert.py --repo <worktree> "
        f"--copy-to <dir outside the repo> PATH, which copies before it reverts; revert later with "
        f"`git checkout <commit> -- <path>`."
    )


def secret_target(path: str) -> bool:
    name = os.path.basename(path).lower()
    if name.endswith(SECRET_EXEMPT):
        return False
    return name == ".env" or name.startswith(".env.") or any(fnmatch.fnmatch(name, p) for p in SECRET_NAME)


def redirect_refusal(stage: list[str], cwd: str) -> str | None:
    for i, token in enumerate(stage[:-1]):
        if token not in (">", ">|"):
            continue
        if i > 0 and stage[i - 1] in ("2", "&"):
            continue  # stderr, or the `&>` form
        target = os.path.expanduser(stage[i + 1])
        path = target if os.path.isabs(target) else os.path.join(cwd, target)
        if (secret_target(path) and os.path.isfile(path) and os.path.getsize(path) > 0
                and os.access(path, os.W_OK)):
            return (
                f"redirect guard: `> {stage[i + 1]}` truncates a secret-named file before the command runs, so a "
                f"failing command destroys it having written nothing (LRN-0044). Write to a temporary file, check "
                f"it non-empty (`test -s`), then `mv` it into place; or use the tool's in-place mode "
                f"(`sops --in-place`); `chmod 0444` the file when a mistake would be unrecoverable."
            )
    return None


def switch_refusal(stage: list[str], cwd: str) -> str | None:
    directory, sub, args, is_git = git_context(stage)
    if not is_git or directory is not None or sub not in ("checkout", "switch"):
        return None
    if "--" in args and sub == "checkout":
        return None  # a file restore leaves HEAD alone (the destructive guard's business)
    if not any(not a.startswith("-") for a in args) and "-b" not in args and "-c" not in args:
        return None
    listing = run_git(cwd, "worktree", "list", "--porcelain")
    if not listing or sum(1 for l in listing.splitlines() if l.startswith("worktree ")) < 2:
        return None
    return (
        f"checkout guard: `git {sub}` without -C while this repository has more than one checkout. A shell "
        f"wrapper can drop the working directory and the switch then lands in whichever checkout it fell back "
        f"to, and nothing says so (LRN-0165). Name the checkout: {DEFAULT_BRANCH_HINT}; read the head of "
        f"every checkout the run holds after the switch."
    )


PACKAGE_RUNNERS = {"pnpm", "npm", "yarn"}
SHELLS = {"bash", "sh", "zsh"}


def blocked_patterns(cwd: str) -> list[str]:
    """`guardrails.blocked_commands` of the profile in force at `cwd`; [] without a profile file or on any error."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import repo_profile
        if not repo_profile.where(cwd):
            return []
        patterns = repo_profile.load(cwd)["guardrails"]["blocked_commands"]
        return [p for p in patterns if isinstance(p, str) and p.strip()]
    except Exception:  # fail open: a broken profile is reported by the session start, not here
        return []


def stage_forms(stage: list[str]) -> list[str]:
    """The texts a blocked pattern is matched against for one pipeline stage."""
    tokens = strip_wrappers(stage)
    if not tokens:
        return []
    head = tokens[0]
    rest = tokens[1:]
    if os.path.basename(head) in PACKAGE_RUNNERS:
        kept: list[str] = []
        i = 0
        while i < len(rest):
            t = rest[i]
            if t in ("-C", "--dir", "--filter", "-F", "--prefix", "--cwd") and i + 1 < len(rest):
                i += 2
                continue
            if t.startswith(("--dir=", "--filter=", "--prefix=", "--cwd=")):
                i += 1
                continue
            if t == "run" and not kept:
                i += 1
                continue
            kept.append(t)
            i += 1
        rest = kept
        head = os.path.basename(head)
    heads = {head}
    if head.startswith("./"):
        heads.add(head[2:])
    parts = head.split("/")
    for i in range(1, len(parts)):
        if parts[i]:
            heads.add("/".join(parts[i:]))
    return [" ".join([h] + rest) for h in sorted(heads)]


def blocked_refusal(command: str, patterns: list[str], depth: int = 0) -> str | None:
    if not patterns or depth > 3:
        return None
    for line in logical_lines(command):
        try:
            tokens = _lex(line)
        except ValueError:
            continue
        for pipeline in split_pipelines(tokens):
            for stage in pipeline:
                bare = strip_wrappers(stage)
                if len(bare) >= 3 and os.path.basename(bare[0]) in SHELLS and bare[1] == "-c":
                    found = blocked_refusal(bare[2], patterns, depth + 1)
                    if found:
                        return found
                for form in stage_forms(stage):
                    for pattern in patterns:
                        if fnmatch.fnmatchcase(form, pattern) or fnmatch.fnmatchcase(form, pattern + " *"):
                            return (
                                f"blocked command: `{form[:120]}` matches `{pattern}` in this repository's profile "
                                f"(guardrails.blocked_commands). No agent of the pipeline runs it, in any session. "
                                f"If the step needs data, use the stack's allowed seed data "
                                f"(proofs.stack.allowed_dumps); if the owner wants it run, the owner runs it."
                            )
    return None


def push_refusal(stage: list[str], cwd: str) -> str | None:
    """The contract-docs guard of one `git push` stage (only under `contract_docs: strip_before_push`)."""
    directory, sub, args, is_git = git_context(stage)
    if not is_git or sub != "push" or any(a in ("--delete", "-d", "--dry-run", "-n") for a in args):
        return None
    where = directory if directory and os.path.isabs(directory) else os.path.join(cwd, directory or "")
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import strip_contract_docs
        return strip_contract_docs.push_refusal(os.path.abspath(where))
    except Exception:  # noqa: BLE001 - fail open
        return None


def push_guard(command: str, cwd: str) -> str | None:
    if "push" not in command:
        return None
    for line in logical_lines(command):
        try:
            tokens = list(_lex(line))
        except ValueError:
            continue
        for pipeline in split_pipelines(tokens):
            for stage in pipeline:
                found = push_refusal(stage, cwd)
                if found:
                    return found
    return None


def refusal(command: str, cwd: str) -> str | None:
    for line in logical_lines(command):
        try:
            tokens = list(_lex(line))
        except ValueError:
            continue
        for pipeline in split_pipelines(tokens):
            found = verdict_refusal(pipeline)
            if found:
                return found
            for stage in pipeline:
                found = destructive_refusal(stage, cwd) or redirect_refusal(stage, cwd) or switch_refusal(stage, cwd)
                if found:
                    return found
    return None


def _lex(line: str) -> list[str]:
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def rewrite_on() -> bool:
    return os.environ.get("ASD_VERDICT_REWRITE", "1").strip().lower() not in ("0", "false", "off", "no")


def pipeline_repo(cwd: str) -> bool:
    """True when `cwd` or a directory above it holds `.discovery/` (a repository the pipeline runs in)."""
    here = os.path.abspath(cwd)
    while True:
        if os.path.isdir(os.path.join(here, ".discovery")):
            return True
        parent = os.path.dirname(here)
        if parent == here:
            return False
        here = parent


def decide(event: dict, everywhere: bool = False) -> dict | None:
    mode = os.environ.get("ASD_BASH_GUARD", "1").strip().lower()
    if mode in ("0", "false", "off", "no"):
        return None
    if event.get("tool_name") != "Bash":
        return None
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    cwd = str(event.get("cwd") or os.getcwd())
    command = str(tool_input.get("command", ""))
    try:
        reason = blocked_refusal(command, blocked_patterns(cwd))
    except Exception:  # fail open
        reason = None
    reason = reason or push_guard(command, cwd)
    if not reason:
        if not (everywhere or mode == "all" or pipeline_repo(cwd)):
            return None
        reason = refusal(command, cwd)
        if reason and reason.startswith(VERDICT_MARK) and rewrite_on():
            try:
                kept = verdict_rewrite(command, cwd)
            except Exception:  # the refusal is the safe answer to a command the rewrite cannot read
                kept = None
            if kept:
                # No permission decision: the permission rules and the classifier judge the changed command.
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                               "updatedInput": dict(tool_input, command=kept)}}
    if not reason:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    try:
        event = json.load(sys.stdin)
        out = decide(event if isinstance(event, dict) else {})
    except Exception:  # fail open, always
        return 0
    if out:
        print(json.dumps(out))
    return 0


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    def git(root: str, *args: str) -> None:
        subprocess.run(["git", "-C", root, "-c", "user.email=t@t", "-c", "user.name=t", *args],
                       capture_output=True, text=True, check=True)

    def answer(command: str, cwd: str = "/nonexistent", **more: object) -> dict:
        out = decide({"tool_name": "Bash", "tool_input": {"command": command, **more}, "cwd": cwd}, everywhere=True)
        return out["hookSpecificOutput"] if out else {}

    def ask(command: str, cwd: str = "/nonexistent") -> str:
        """The refusal's text; "" when the call passes or runs in a changed form."""
        return answer(command, cwd).get("permissionDecisionReason", "")

    def kept(command: str, cwd: str = "/nonexistent") -> str:
        """The changed command the call runs as; "" when the call passes as written or is refused."""
        return (answer(command, cwd).get("updatedInput") or {}).get("command", "")

    os.environ.pop("ASD_BASH_GUARD", None)
    os.environ.pop("ASD_VERDICT_REWRITE", None)
    # LRN-0112: a verdict tool through a filter. The plain shape runs in the form that keeps the verdict.
    plain = kept("cargo test --workspace 2>&1 | tail -120")
    check("cargo test | tail runs with the stage's output in a log that the filter reads",
          '{ cargo test --workspace 2>&1; } > "$__asd_log"' in plain and 'tail -120 < "$__asd_log" || :;' in plain
          and "(exit ${__asd_s})" in plain and ask("cargo test --workspace 2>&1 | tail -120") == "")
    changed = answer("cargo test | tail", description="d", timeout=5000)
    check("the changed call keeps the other fields of the input and carries no permission decision",
          changed.get("updatedInput", {}).get("description") == "d" and changed["updatedInput"].get("timeout") == 5000
          and "permissionDecision" not in changed)
    check("a gate script | tail is changed", "{ python3 scripts/check_payload.py p.md; }" in kept(
        "python3 scripts/check_payload.py p.md | tail -8"))
    check("pytest | grep is changed", 'grep passed < "$__asd_log"' in kept("python -m pytest -x | grep passed"))
    check("a verdict tool in the second segment is changed and the first segment is kept as written",
          kept("cd /r && bun test | head -30").startswith("cd /r && if __asd_log=$(mktemp "))
    check("a wrapper is looked through", "{ rtk cargo nextest run; }" in kept("rtk cargo nextest run | tail"))
    check("an operator inside quotes stays in its stage",
          'grep -E "passed|failed; ok" < "$__asd_log" || :;' in kept('python -m pytest -x | grep -E "passed|failed; ok"'))
    check("every later stage follows the first filter",
          'grep -v "^$" < "$__asd_log" | sort | tail -3 || :;' in kept('pytest -q 2>&1 | grep -v "^$" | sort | tail -3'))
    check("a redirect and a ${NAME} in the verdict stage are kept as written",
          "{ cargo test -p ${CRATE} 2>/dev/null; }" in kept("cargo test -p ${CRATE} 2>/dev/null | tail -5"))
    after = kept("cargo test --workspace 2>&1 | tail -120; echo done")
    check("a segment after the pipeline is kept as written", after.startswith("if __asd_log=") and after.endswith("fi; echo done"))
    both = kept("# the two suites\ncargo test | tail -3\ncargo clippy 2>&1 | tail -3\ngit status --short | head -5")
    check("each verdict pipeline of a command with several lines is changed, and the other lines are kept",
          both.count("mktemp") == 2 and both.startswith("# the two suites\nif __asd_log=")
          and both.endswith("fi\ngit status --short | head -5") and "{ cargo clippy 2>&1; }" in both)
    loop = kept("for t in a b; do echo $t; pytest $t | tail -1; done")
    check("a verdict pipeline in a loop body is changed in place",
          loop.startswith("for t in a b; do echo $t; if __asd_log=") and loop.endswith("fi; done"))
    for shape, name in (
            ("cargo test | tail -5 && echo ok", "an and-list after the pipeline"),
            ("cargo test 2>&1 | tail -20 || true", "an or-list"),
            ("(cargo test | tail -5)", "a group"),
            ('cargo test | grep "$(date +%F)"', "a substitution"),
            ("exec cargo test | tail", "a verdict stage under exec"),
            ("cargo test | tail -5 # the end", "a comment on the pipeline's line"),
            ("yes | pnpm test | tail -5", "a verdict stage that is not the first stage"),
            ("cargo test | tail -3; pytest | tail -3 && echo ok", "one pipeline of two that cannot be changed"),
            ("if cd x; cargo test | grep -q FAILED; then echo failures; fi", "a pipeline that is an if condition"),
            ("while sleep 1\ncargo test | grep -q FAILED\ndo echo again; done", "a pipeline that is a loop condition"),
            ("cargo test | tail -5; echo $PIPESTATUS", "a use of PIPESTATUS"),
            ("cargo test | grep -c ok < other.log", "a filter with its own input"),
            ("cargo test | tail -5 &", "a background job"),
            ("cargo test -p ${CRATE:-core} | tail -5", "a ${...} that is not a plain name"),
            ("cargo test | grep $'ok\\t'", "a $'...' string")):
        check(f"{name} keeps the refusal", "LRN-0112" in ask(shape) and kept(shape) == "")
    os.environ["ASD_VERDICT_REWRITE"] = "0"
    check("ASD_VERDICT_REWRITE=0 refuses the plain shape as before",
          "LRN-0112" in ask("cargo test | tail") and kept("cargo test | tail") == "")
    os.environ.pop("ASD_VERDICT_REWRITE", None)
    # The changed command, run by the shells an agent's Bash tool uses.
    with tempfile.TemporaryDirectory() as scope:
        for script, status in (("check_bad.py", 3), ("check_good.py", 0)):
            with open(os.path.join(scope, script), "w") as fh:
                fh.write("import sys\nfor i in range(1, 51):\n    print('line', i)\nsys.exit(%d)\n" % status)
        env = dict(os.environ, TMPDIR=scope)

        def run(shell: str, command: str) -> tuple[int, str]:
            done = subprocess.run([shell, "-c", kept(command, scope)], cwd=scope, env=env, capture_output=True, text=True)
            return done.returncode, done.stdout

        for shell in ("bash", "zsh"):
            if not any(os.access(os.path.join(d, shell), os.X_OK) for d in os.environ.get("PATH", "").split(os.pathsep)):
                continue
            code, out = run(shell, "python3 check_bad.py | tail -2")
            log = out.strip().rsplit(": ", 1)[-1]
            check(f"{shell}: the changed command shows the window, the run's own status and the whole log",
                  code == 3 and out.startswith("line 49\nline 50\n[verdict guard] exit=3 ") and os.path.isfile(log)
                  and open(log).read().count("\n") == 50)
            code, out = run(shell, "python3 check_good.py 2>&1 | grep -c line | tail -1")
            check(f"{shell}: a passing run ends with status 0", code == 0 and out.startswith("50\n[verdict guard] exit=0 "))
            code, out = run(shell, "python3 check_good.py | grep nothing-matches")
            check(f"{shell}: a filter that finds nothing does not change the run's status",
                  code == 0 and out.startswith("[verdict guard] exit=0 "))
            code, out = run(shell, "set -e; cd . && python3 check_bad.py | head -1")
            check(f"{shell}: under set -e the status line is still printed",
                  code == 3 and out.startswith("line 1\n[verdict guard] exit=3 "))
            code, out = run(shell, "echo start\npython3 check_bad.py | tail -1; echo after=$?\n"
                                   "for n in 1 2; do echo n=$n; python3 check_good.py | head -1; done")
            check(f"{shell}: a command of several lines runs each verdict pipeline in the kept form",
                  code == 0 and out.startswith("start\nline 50\n[verdict guard] exit=3 ") and "\nafter=3\nn=1\nline 1\n" in out
                  and out.count("[verdict guard] exit=0 ") == 2)
            blocked = dict(env, TMPDIR=os.path.join(scope, "absent"))
            done = subprocess.run([shell, "-c", kept("python3 check_good.py | tail -1", scope)], cwd=scope, env=blocked,
                                  capture_output=True, text=True)
            check(f"{shell}: with no temporary file the command says so and fails",
                  done.returncode != 0 and "no temporary file" in done.stdout and "line" not in done.stdout)
    check("the redirect-then-read form passes", ask("cargo test --no-fail-fast > run.log 2>&1; echo exit=$?") == "")
    check("a tee keeps the whole log and passes", ask("cargo test 2>&1 | tee run.log | tail -20") == "")
    check("a listing run is no verdict", ask("cargo test -- --list | grep foo") == "")
    check("a non-verdict command through tail passes", ask("git log --oneline | head -5") == "")
    check("cargo build | tail is not a verdict command", ask("cargo build 2>&1 | tail -5") == "")
    check("a pipe inside quotes is not a pipeline", ask("echo 'cargo test | tail'") == "")
    check("a heredoc body is never judged", ask("git commit -F - <<'EOF'\ncargo test | tail\nEOF") == "")
    check("an or-list is not a pipe", ask("cargo test || tail -5 run.log") == "")
    # LRN-0022 / LRN-0165 / LRN-0044 need a repository.
    with tempfile.TemporaryDirectory() as tmp:
        main_dir, other = os.path.join(tmp, "main"), os.path.join(tmp, "wt")
        os.makedirs(main_dir)
        git(main_dir, "init", "-q", "-b", "development")
        with open(os.path.join(main_dir, "a.txt"), "w") as fh:
            fh.write("a\n")
        git(main_dir, "add", "."), git(main_dir, "commit", "-q", "-m", "init")
        check("one checkout: a branch switch passes", ask("git checkout -b feat/x", main_dir) == "")
        git(main_dir, "checkout", "-q", "development")
        git(main_dir, "worktree", "add", "-q", "-b", "feat/wt", other)
        check("two checkouts: a bare switch is refused and names LRN-0165", "LRN-0165" in ask("git checkout feat/wt", main_dir))
        check("two checkouts: git switch -c is refused too", bool(ask("git switch -c feat/y", main_dir)))
        check("two checkouts: git -C names the checkout and passes", ask("git -C %s checkout feat/wt" % other, main_dir) == "")
        check("two checkouts: a file restore is not a switch", ask("git checkout -- a.txt", main_dir) == "")
        check("two checkouts: git status passes", ask("git status", main_dir) == "")
        # LRN-0022
        check("a clean path may be restored", ask("git checkout -- a.txt", main_dir) == "")
        with open(os.path.join(main_dir, "a.txt"), "a") as fh:
            fh.write("uncommitted\n")
        check("checkout -- over a dirty path is refused and names LRN-0022", "LRN-0022" in ask("git checkout -- a.txt", main_dir))
        check("restore over a dirty path is refused", bool(ask("git restore a.txt", main_dir)))
        check("restore --staged leaves the work alone", ask("git restore --staged a.txt", main_dir) == "")
        check("a dirty path elsewhere does not block another path", ask("git checkout -- b.txt", main_dir) == "")
        check("git -C over a dirty path is judged in that checkout", bool(ask("git -C %s checkout -- a.txt" % main_dir, "/")))
        with open(os.path.join(main_dir, "new.txt"), "w") as fh:
            fh.write("n\n")
        check("clean -fd with untracked work is refused", bool(ask("git clean -fd", main_dir)))
        check("clean -n is a dry run", ask("git clean -nd", main_dir) == "")
        # LRN-0044
        env = os.path.join(main_dir, ".env")
        with open(env, "w") as fh:
            fh.write("K=v\n")
        check("> onto an existing .env is refused and names LRN-0044", "LRN-0044" in ask("echo K=2 > .env", main_dir))
        with open(os.path.join(main_dir, "svc.pem"), "w") as fh:
            fh.write("p\n")
        check("a redirect onto an existing .pem is refused", bool(ask("gen > svc.pem", main_dir)))
        check(">> is an append, not a truncation", ask("echo K=2 >> .env", main_dir) == "")
        check("a new secret-named file may be created", ask("echo x > fresh.key", main_dir) == "")
        check("an ordinary file may be truncated", ask("echo x > a.txt", main_dir) == "")
        check(".env.example is a template", ask("echo x > .env.example", main_dir) == "")
        check("stderr to a secret-named file is not the guard's business", ask("cmd 2> .env", main_dir) == "")
        os.chmod(env, 0o444)
        check("a write-protected file fails safe on its own", ask("echo K=2 > .env", main_dir) == "")
        os.chmod(env, 0o644)
        # The contract-docs push guard: only under a strip_before_push profile.
        saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR")}
        try:
            os.environ["ASD_PROFILES_DIR"] = os.path.join(tmp, "profiles")
            os.environ.pop("ASD_PROFILE", None)
            git(other, "checkout", "-q", "-b", "feat/docs")
            with open(os.path.join(other, "a.ts"), "w") as fh:
                fh.write("/** Adds. */\nexport function add(): void {}\n")
            git(other, "add", "a.ts")
            git(other, "commit", "-q", "--no-gpg-sign", "-m", "docs")
            git(main_dir, "update-ref", "refs/remotes/origin/development", "development")
            plain_push = {"tool_name": "Bash", "tool_input": {"command": "git push -u origin feat/docs"}, "cwd": other}
            check("no profile: a push is not judged", decide(plain_push) is None)
            prof = os.path.join(tmp, "p.json")
            with open(prof, "w") as fh:
                json.dump({"contract_docs": "strip_before_push"}, fh)
            os.environ["ASD_PROFILE"] = prof
            out = decide(plain_push)
            check("strip_before_push: a push that ships contract docs is refused, with no .discovery/",
                  bool(out) and "contract-docs guard" in out["hookSpecificOutput"]["permissionDecisionReason"])
            check("git -C <path> push is judged in that checkout", bool(ask("git -C %s push" % other, "/")))
            check("a --dry-run push is not judged", ask("git -C %s push --dry-run" % other, "/") == "")
            git(other, "rm", "-q", "a.ts")
            git(other, "commit", "-q", "--no-gpg-sign", "-m", "strip")
            check("a head with no added docs pushes", decide(plain_push) is None)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    check("other tools are not its business", decide({"tool_name": "Read", "tool_input": {"command": "cargo test | tail"}}) is None)
    with tempfile.TemporaryDirectory() as scope:
        plain = {"tool_name": "Bash", "tool_input": {"command": "cargo test | tail"}, "cwd": scope}
        check("a repository without .discovery/ is not guarded", decide(plain) is None)
        os.makedirs(os.path.join(scope, ".discovery"))
        os.makedirs(os.path.join(scope, "crates", "a"))
        inner = dict(plain, cwd=os.path.join(scope, "crates", "a"))
        check("a directory under a pipeline repository is guarded", decide(inner) is not None)
    # guardrails.blocked_commands from the repository profile.
    saved_profile = os.environ.get("ASD_PROFILE")
    with tempfile.TemporaryDirectory() as scope:
        prof = os.path.join(scope, "profile.json")
        with open(prof, "w") as fh:
            json.dump({"guardrails": {"blocked_commands": ["pnpm db:dump-from-prod*", "bin/dump-prod-org*",
                                                           "bin/prod-db-ro*"]}}, fh)
        os.environ["ASD_PROFILE"] = prof
        plain = os.path.join(scope, "repo")
        os.makedirs(plain)

        def blocked(command: str) -> str:
            out = decide({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": plain})
            return out["hookSpecificOutput"]["permissionDecisionReason"] if out else ""

        check("a blocked command is refused without .discovery/", "guardrails.blocked_commands" in blocked(
            "pnpm db:dump-from-prod"))
        check("a blocked command with arguments is refused", bool(blocked("pnpm db:dump-from-prod --org acme")))
        check("a blocked command in a compound command is refused", bool(blocked("cd apps/web && bin/dump-prod-org acme")))
        check("pnpm run and -C are looked through", bool(blocked("pnpm -C apps/web run db:dump-from-prod")))
        check("./ and a leading directory are looked through", bool(blocked("./bin/prod-db-ro")) and bool(
            blocked("/x/envoy/bin/prod-db-ro -c 'select 1'")))
        check("a wrapper is looked through", bool(blocked("env FOO=1 bin/dump-prod-org")))
        check("bash -c text is judged", bool(blocked("bash -c 'pnpm db:dump-from-prod'")))
        check("a blocked name inside quotes is not a command", blocked("echo 'pnpm db:dump-from-prod'") == "")
        check("a heredoc body is not a command", blocked("cat <<EOF\npnpm db:dump-from-prod\nEOF") == "")
        check("an allowed command passes", blocked("pnpm db:reset") == "" and blocked("bin/dev") == "")
        check("a longer name that is not the pattern passes", blocked("bin/prod-db-rw") == "")
        with open(prof, "w") as fh:
            fh.write("{broken")
        check("a broken profile fails open", blocked("pnpm db:dump-from-prod") == "")
    if saved_profile is None:
        os.environ.pop("ASD_PROFILE", None)
    else:
        os.environ["ASD_PROFILE"] = saved_profile
    os.environ["ASD_BASH_GUARD"] = "0"
    check("ASD_BASH_GUARD=0 turns it off", answer("cargo test | tail") == {})
    os.environ.pop("ASD_BASH_GUARD", None)
    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
