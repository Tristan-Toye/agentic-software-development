#!/usr/bin/env python3
"""Run the gates, stage ONLY the named paths, commit, optionally push — one call, at most 12 lines.

The recorded runs made 130 commits by hand and chained the gates in front of
each one in whatever order came to mind (`typos`, `cargo fmt`, a doc check,
`git add <paths> && git commit -S`, `git push`): 246 calls, five to nine model
steps per commit, each step re-billing the whole context. 57 of the 130 commits
held nothing but a dossier. The chain was also where the invariants slipped: a
`git add -A` once swept an unrelated file into a contract commit. This script
is the chain as one process, with the invariants enforced instead of
remembered: the gates run first and a failing gate stops everything, only the
named paths are staged (it has no way to stage anything else), a path that has
no change is a refusal rather than an empty commit, and the output is a verdict
instead of a transcript.

# Usage

    gate_commit.py --root X --paths p1,p2 -m SUBJECT [-m BODY ...]
                   [--gates FILE] [--autofix GATES_FILE] [--sign] [--no-verify] [--push]
                   [--forbid-id DOSSIER_ID] [--scrub-dossier ID] [--contract]
    gate_commit.py --root X --paths p1,p2 --autofix FILE --format-only
    gate_commit.py --scrub-check --root X --scrub-dossier ID [--scrub-base REF]
    gate_commit.py --selftest

`--paths` is a comma list (a repeated flag adds to it) of files or directories, relative to `--root` (or
absolute inside it). `.`, the root itself and a path outside the root are
refused: there is no way to say "everything". Every named path must have a
change (modified, deleted, or untracked) or the call is refused before any
gate runs. A path that exists (or is tracked) literally is a literal path, even
when it holds `[` `]` `(` `)` (a Next.js `[orgSlug]` route folder); git gets it as
`:(literal)PATH`. Only a path that is not there and holds `*`, `?` or `[` is
refused as a glob. A directory path stands for `git ls-files` of it (tracked and
untracked, never gitignored): the `--forbid-id` and hook-rewrite scans skip
`node_modules/` and `.next/`.

`-m` repeats like `git commit -m`: the first is the subject, each later one a
body paragraph. At least one non-empty `-m` is required.

`--forbid-id ID` (local mode: the dossier is gitignored, so its id means
nothing in a commit) refuses the commit when ID appears in the commit
message, a named path, a file name under it, or the text of a file under it,
and names each. Nothing is staged. The Phase 2 contract commit and the Phase
5 test commit pass the dossier id; cite the Jira key instead.

`--scrub-dossier ID` (local mode, with `--push`) scrubs the whole branch before the push (#870): the added lines
of every file in `git diff <base>...HEAD` and every commit message of `git log <base>..HEAD` are searched for
the `W-NNN` ids of the live dossier, of its front matter (`blocks`, follow-ups) and of its `## Decisions`
section. A hit refuses the push (`push: REFUSED ... file:line`, the commit stays). `--scrub-id W-N` adds an id;
`--scrub-base REF` names the base (default `origin/<branches.base>`). `--scrub-check` runs only that scan
(exit 1 on a hit) for a branch that is pushed some other way.

`--contract` marks the Phase 2 contract commit (LRN-0032). The commit is the base of every
fork, and a shared type is constructed in tests the defining package's own check never
visits, so a gates file whose only compile gates are single-package (`cargo ... -p X`,
`dotnet build X.csproj`) is refused before any gate runs; add a workspace-wide gate
(`cargo check --workspace --all-targets --locked`, `dotnet build X.sln`). A gates file with
no compile gate at all is not judged: the check cannot tell which command compiles.

`--gates FILE` runs `run_gates.py FILE --root X` first (`run_gates.py --from-workflow` generates one from CI; the gates file format is
documented there). The gates see the named paths in `$GATE_PATHS`, space
separated, so a gate may narrow itself to them. A failing gate refuses the
commit: nothing is staged, nothing committed. Without `--gates` no gate runs,
and the output says so.

A gates file with an `autofix: COMMAND` line, else the profile's `gates.autofix`, formats the changed files of
the commit before the gates run (`AUTOFIX: n file(s) reformatted`); never a file outside `--paths`, never a
deleted one, never under `--contract`. A failing command only warns. A test file changed in more than layout
is named (`AUTOFIX-REWROTE-TEST:`). `--autofix FILE` does this without running FILE's gates; `--format-only`
does only this, for a caller that runs its gates before it commits.

The commit is `git add -- PATHS` then `git commit -m MESSAGE -- PATHS`, so a
change already staged elsewhere in the index stays out of it. `--sign` adds
`-S`; `--no-verify` skips the repository's commit hooks (for a phase that logs
that policy). `--push` then runs `git push`, or `git push -u origin HEAD` when
the branch has no upstream yet; a failed push leaves the commit in place and
exits 1. Under the profile's `contract_docs: strip_before_push` the push is
refused (`push: REFUSED ...`, exit 1, the commit stays) while the commit still
adds a contract doc comment (`strip_contract_docs.push_refusal`).

Output (at most 12 lines): the gate verdict lines, `commit: <sha> <subject>
(N file(s))`, `push: ...` when asked, and `left: N path(s) still uncommitted`.

Exit codes: 0 committed (and pushed, when asked); 1 refused (a gate failed, a
path has no change, the commit or the push failed); 2 unusable input.

No third-party imports: this runs wherever python3 and git do.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import footprint_paths as fpp  # noqa: E402  the shared literal-path rules (#807, #822)

GIT = "/usr/bin/git" if os.path.exists("/usr/bin/git") else "git"
MAX_LINES = 12
SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))


def git(root: str, *args: str) -> tuple[int, str]:
    proc = subprocess.run([GIT, "-C", root, *args], capture_output=True, text=True, check=False)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def clamp(lines: list[str]) -> list[str]:
    """At most MAX_LINES lines, the overflow named in the last one."""
    if len(lines) <= MAX_LINES:
        return lines
    return lines[: MAX_LINES - 1] + [f"(+{len(lines) - MAX_LINES + 1} more line(s))"]


def normalise_paths(root: str, raw: str) -> list[str]:
    """Comma list -> paths relative to root; refuses anything that could mean 'everything'."""
    out: list[str] = []
    real_root = os.path.realpath(root)
    for item in (p.strip() for p in raw.split(",")):
        if not item:
            continue
        absolute = os.path.realpath(item if os.path.isabs(item) else os.path.join(root, item))
        rel = os.path.relpath(absolute, real_root)
        if rel == "." or rel == ".." or rel.startswith(".." + os.sep):
            raise ValueError(f"path {item!r} is the root or outside it; name the files to commit")
        literal = os.path.lexists(absolute) or git(root, "ls-files", "--error-unmatch", "--", fpp.literal_pathspec(rel))[0] == 0
        if fpp.is_glob(rel) and not literal:
            raise ValueError(f"path {item!r} is a glob; name the files to commit")
        out.append(rel)
    if not out:
        raise ValueError("--paths names no path")
    return out


def formatter_only(rel: str, old: str, new: str) -> bool:
    """True when old -> new is what a formatter does: same Python tree, same shell words, else
    `check_harness_edit.formatter_normal` equal."""
    import ast
    import check_harness_edit as che
    if rel.endswith(".py"):
        try:
            return ast.dump(ast.parse(old)) == ast.dump(ast.parse(new))
        except SyntaxError:
            return False
    if rel.endswith(".sh"):
        return old.split() == new.split()
    return che.formatter_normal(old) == che.formatter_normal(new)


def test_rewrites(root: str, before: dict[str, bytes]) -> list[str]:
    """`AUTOFIX-REWROTE-TEST:` lines for the test files whose change since `before` is more than layout."""
    import difflib
    out: list[str] = []
    for rel, was in before.items():
        try:
            with open(os.path.join(root, rel), "rb") as fh:
                now = fh.read()
        except OSError:
            continue
        old, new = was.decode("utf-8", "replace"), now.decode("utf-8", "replace")
        if was == now or formatter_only(rel, old, new):
            continue
        a, b = old.splitlines(), new.splitlines()
        hunks = [("\n".join(a[i1:i2]), "\n".join(b[j1:j2]))
                 for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes() if tag != "equal"]
        differing = [h for h in hunks if not formatter_only("x.ts" if rel.endswith((".py", ".sh")) else rel, *h)]
        for x, y in (differing or hunks)[:3]:
            out.append(f"AUTOFIX-REWROTE-TEST: {rel}: `{' '.join(x.split())[:90]}` -> `{' '.join(y.split())[:90]}`")
    return out[:6]


def autofix_commit(root: str, gates_file: str | None, paths: list[str]) -> list[str]:
    """Format the changed files under `paths` with the autofix command (the gates file's line, else the
    profile's); the `AUTOFIX` lines. A file that was fully staged is staged again. Never blocks: the gates
    decide."""
    import restore_contract_docs
    import run_gates as rg
    command = rg.autofix_line(gates_file, root)
    if not command or rg.git_state_in_progress(root):
        return []
    try:
        with restore_contract_docs.suspended(root):
            entries = {f: xy for f, xy in rg.status_entries(root, paths).items() if "D" not in xy}
            tests = {f: data for f in entries if TEST_PATH_RE.search(f)
                     and (data := rg._file_bytes(root, f)) is not None}
            changed, lines, _ = rg.format_files(root, command, list(entries))
            lines += test_rewrites(root, tests)
            staged = [f for f in changed if entries[f][0] not in " ?" and entries[f][1] == " "]
            partly = [f for f in changed if entries[f][0] not in " ?" and entries[f][1] != " "]
            if staged:
                git(root, "add", "--", *(fpp.literal_pathspec(f) for f in staged))
            if partly:
                lines.append(f"AUTOFIX: warning: partly staged, index left as it was: {', '.join(partly[:3])}")
    except (OSError, restore_contract_docs.SetupError) as err:
        return [f"AUTOFIX: warning: not run: {str(err)[:200]}"]
    return lines


def run_gates(root: str, gates: str, paths: list[str]) -> tuple[bool, list[str]]:
    env = dict(os.environ, GATE_PATHS=" ".join(paths))
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS_DIR, "run_gates.py"), gates, "--root", root],
                          capture_output=True, text=True, check=False, env=env)
    lines = (proc.stdout + proc.stderr).splitlines()
    kept: list[str] = []
    excerpt = 0
    for line in lines:
        if line.startswith("run_gates: logging to"):
            continue
        if line.startswith(" "):  # a failure's excerpt: three lines at most in all
            if excerpt < 3:
                kept.append(line.rstrip())
                excerpt += 1
            continue
        if line.startswith("PASS "):
            continue  # the summary line counts them
        kept.append(line.rstrip())
    return proc.returncode == 0, kept


def commit_cmd(message: str | list[str], paths: list[str], sign: bool, no_verify: bool) -> list[str]:
    """`git commit` with each message as its own -m (the first is the subject) and every path literal."""
    cmd = ["commit"]
    for m in ([message] if isinstance(message, str) else message):
        cmd += ["-m", m]
    if sign:
        cmd.append("-S")
    if no_verify:
        cmd.append("--no-verify")
    return cmd + ["--", *(fpp.literal_pathspec(p) for p in paths)]


def tracked_or_new_files(root: str, rel: str) -> list[str]:
    """The files `rel` stands for: itself, or for a directory what `git ls-files` lists under it
    (tracked and untracked, never gitignored: no node_modules/, .next/)."""
    full = os.path.join(root, rel)
    if not os.path.isdir(full):
        return [rel]
    rc, out = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", fpp.literal_pathspec(rel))
    return [f for f in out.split("\0") if f] if rc == 0 else []


def forbidden_id_hits(root: str, paths: list[str], dossier_id: str) -> list[str]:
    """Files under `paths` whose name or text carries `dossier_id`."""
    files: list[str] = []
    for rel in paths:
        files += tracked_or_new_files(root, rel)
    hits = []
    for rel in files:
        if dossier_id in rel:
            hits.append(f"{rel} (path)")
            continue
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="ignore") as fh:
                if dossier_id in fh.read():
                    hits.append(f"{rel} (text)")
        except OSError:
            pass
    return hits


DOSSIER_ID = re.compile(r"\bW-\d+\b")


def scrub_ids(dossier_file: str, extra: list[str]) -> list[str]:
    """The dossier ids a pushed branch must not carry: the live dossier's own (front matter `id:`), every `W-NNN`
    in its front matter (`blocks`, follow-ups) and in its `## Decisions` section, plus EXTRA."""
    with open(dossier_file, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    ids: list[str] = []

    def add(found: list[str]) -> None:
        ids.extend(i for i in found if i not in ids)

    body_from = 0
    if lines and lines[0].strip() == "---":
        end = next((k for k in range(1, len(lines)) if lines[k].strip() == "---"), len(lines))
        for line in lines[1:end]:
            m = re.match(r"id:\s*['\"]?([^\s'\"]+)", line)
            if m:
                add([m.group(1)])
            add(DOSSIER_ID.findall(line))
        body_from = end + 1
    inside = False
    for line in lines[body_from:]:
        if line.startswith("## "):
            inside = line[3:].strip().lower().startswith("decisions")
        elif inside:
            add(DOSSIER_ID.findall(line))
    add(extra)
    return ids


def scrub_hits(root: str, base: str, ids: list[str]) -> list[str]:
    """`file:line` for each added line of `git diff BASE...HEAD`, and `commit SHA message` for each commit
    message of `git log BASE..HEAD`, that holds one of IDS (whole-token match: W-12 is not W-123)."""
    if not ids:
        return []
    pat = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(i) for i in ids) + r")(?![\w-])")
    hits: list[str] = []
    rc, diff = git(root, "diff", "-U0", "--no-color", "--no-ext-diff", f"{base}...HEAD")
    if rc != 0:
        raise ValueError(f"git diff {base}...HEAD failed: {diff[:160]}")
    path, line_no = "", 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            path = raw[4:].removeprefix("b/") if raw[4:] != "/dev/null" else ""
        elif raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            line_no = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++"):
            if path and not path.startswith(".discovery/") and pat.search(raw[1:]):
                hits.append(f"{path}:{line_no} ({pat.search(raw[1:]).group(0)})")
            line_no += 1
    rc, log = git(root, "log", "--format=%x00%h%n%B", f"{base}..HEAD")
    if rc != 0:
        raise ValueError(f"git log {base}..HEAD failed: {log[:160]}")
    for entry in log.split("\0"):
        head, _, message = entry.partition("\n")
        m = pat.search(message)
        if head.strip() and m:
            hits.append(f"commit {head.strip()} message ({m.group(0)})")
    return hits


def scrub_refusal(root: str, dossier: str, base: str | None, extra: list[str]) -> str | None:
    """The reason a push is refused for a dossier id in the branch, or None. Raises ValueError when the
    dossier or the base cannot be resolved (the caller reports it: a scrub that cannot run never passes silently)."""
    import strip_contract_docs as scd
    try:
        dfile = scd.resolve_dossier(root, dossier)
        ids = scrub_ids(dfile, extra)
        hits = scrub_hits(root, scd.merge_base(root, base or scd.default_base(root)), ids)
    except (scd.Unusable, OSError) as err:
        raise ValueError(str(err)) from err
    if not hits:
        return None
    return (f"the branch carries a dossier id ({', '.join(ids[:6])}); dossiers are local and gitignored, cite the Jira "
            f"key or drop it, at: " + "; ".join(hits[:5]))


# Test files, fixtures and corpora: a rewrite there changes what a test proves.
TEST_PATH_RE = re.compile(r"(^|/)(tests?|testdata|fixtures?|corpora|corpus|spec)(/|$)|(_test|_tests|\.test|\.spec)\.[\w]+$|(^|/)test_[^/]+$")


def snapshot(root: str, paths: list[str]) -> dict[str, bytes]:
    """The bytes of every file under the named paths, as the author left them."""
    out: dict[str, bytes] = {}
    for rel in paths:
        for f in tracked_or_new_files(root, rel):
            try:
                with open(os.path.join(root, f), "rb") as fh:
                    out[f] = fh.read()
            except OSError:
                pass
    import restore_contract_docs
    return restore_contract_docs.committed_bytes(root, out)


def hook_rewrites(root: str, before: dict[str, bytes]) -> dict[str, list[tuple[str, str]]]:
    """Files whose committed bytes differ from the author's: {path: [(old line, new line), ...]}."""
    import difflib
    out: dict[str, list[tuple[str, str]]] = {}
    for rel, old in before.items():
        p = subprocess.run([GIT, "-C", root, "show", f"HEAD:{rel}"], capture_output=True)
        if p.returncode != 0 or p.stdout == old:
            continue
        a, b = old.decode("utf-8", "replace").splitlines(), p.stdout.decode("utf-8", "replace").splitlines()
        pairs = []
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes():
            if tag != "equal":
                pairs += list(zip(a[i1:i2] or [""], b[j1:j2] or [""]))
        out[rel] = pairs or [("(bytes)", "(bytes)")]
    return out


SINGLE_PACKAGE = re.compile(
    r"\bcargo\b[^\n]*?\s(?:-p|--package)[\s=]|\bdotnet\s+(?:build|test)\b[^\n]*\.(?:cs|fs|vb)proj\b")
WORKSPACE_WIDE = re.compile(
    r"\bcargo\b[^\n]*?\s(?:--workspace|--all)\b|\bdotnet\s+(?:build|test)\b[^\n]*\.slnx?\b")


def contract_gate_refusal(gates: str | None) -> str | None:
    """LRN-0032: the contract commit's compile gate is workspace-wide, never one package."""
    if not gates:
        return None
    try:
        with open(gates, encoding="utf-8") as fh:
            lines = [l for l in fh.read().splitlines() if l.strip() and not l.lstrip().startswith("#")]
    except OSError:
        return None
    single = [l for l in lines if SINGLE_PACKAGE.search(l)]
    if single and not any(WORKSPACE_WIDE.search(l) for l in lines):
        return (f"--contract: the gates compile one package only ({single[0].strip()[:80]!r}). A shared "
                "type is constructed in tests that check never visits and this commit is every fork's "
                "base: add a workspace-wide gate (cargo check --workspace --all-targets --locked, or "
                "dotnet build <solution>.sln) (LRN-0032)")
    return None


def refuse(lines: list[str], reason: str) -> int:
    print("\n".join(clamp([*lines, f"REFUSED: {reason}"])))
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", help="the worktree to commit in")
    ap.add_argument("--paths", action="append",
                    help="comma list of the files or directories to stage and commit; a repeated flag adds to the list")
    ap.add_argument("-m", "--message", action="append",
                    help="the commit message; repeat for a body: the first is the subject, each later one its own paragraph")
    ap.add_argument("--gates", help="a run_gates.py gates file; its gates run before anything is staged")
    ap.add_argument("--autofix", metavar="GATES_FILE",
                    help="apply this gates file's `autofix:` line to the committed files without running its gates "
                         "(--gates applies its own)")
    ap.add_argument("--format-only", action="store_true",
                    help="only apply the autofix to the changed files under --paths: no gates, no commit")
    ap.add_argument("--sign", action="store_true", help="commit with -S")
    ap.add_argument("--no-verify", action="store_true", help="skip the repository's commit hooks")
    ap.add_argument("--push", action="store_true", help="push after the commit")
    ap.add_argument("--forbid-id", metavar="DOSSIER_ID",
                    help="local mode: refuse when this dossier id is in a named path or a file's text")
    ap.add_argument("--scrub-dossier", metavar="ID", help="local mode: before the push, scrub the branch diff and commit "
                    "messages for this dossier's ids (and its Decisions and front matter ids)")
    ap.add_argument("--scrub-id", action="append", default=[], help="one more id to scrub (repeatable)")
    ap.add_argument("--scrub-base", metavar="REF", help="the ref the branch forked from (default origin/<branches.base>)")
    ap.add_argument("--scrub-check", action="store_true", help="only the scrub: exit 1 on a hit, 2 when it cannot run")
    ap.add_argument("--contract", action="store_true",
                    help="the Phase 2 contract commit: refuse gates that compile one package only (LRN-0032)")
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()
    if args.scrub_check:
        if not (args.root and args.scrub_dossier):
            ap.error("--scrub-check needs --root and --scrub-dossier")
        try:
            why = scrub_refusal(os.path.abspath(args.root), args.scrub_dossier, args.scrub_base, args.scrub_id)
        except ValueError as err:
            print(f"gate_commit: scrub could not run: {err}", file=sys.stderr)
            return 2
        print("scrub: REFUSED " + why if why else "scrub: clean")
        return 1 if why else 0
    if not (args.root and args.paths and (args.message or args.format_only)):
        ap.error("--root, --paths and -m are required unless --selftest")
    if any(not m.strip() for m in args.message or []):
        ap.error("-m must not be empty")
    root = os.path.abspath(args.root)
    rc, out = git(root, "rev-parse", "--is-inside-work-tree")
    if rc != 0 or out != "true":
        print(f"gate_commit: {root} is not a git work tree", file=sys.stderr)
        return 2
    try:
        paths = normalise_paths(root, ",".join(args.paths))
    except ValueError as err:
        print(f"gate_commit: {err}", file=sys.stderr)
        return 2
    if args.gates and not os.path.isfile(args.gates):
        print(f"gate_commit: gates file not found: {args.gates}", file=sys.stderr)
        return 2

    out_lines: list[str] = []
    if args.format_only:
        print("\n".join(clamp(autofix_commit(root, args.gates or args.autofix, paths) or ["AUTOFIX: nothing to format"])))
        return 0
    if args.contract:
        reason = contract_gate_refusal(args.gates)
        if reason:
            return refuse(out_lines, reason)
    if args.forbid_id:
        hits = forbidden_id_hits(root, paths, args.forbid_id)
        if args.forbid_id.lower() in "\n".join(args.message).lower():
            hits.insert(0, "the commit message")
        if hits:
            return refuse(out_lines, f"the dossier id {args.forbid_id} is local and gitignored; "
                          f"cite the Jira key instead, in: " + ", ".join(hits[:4]))
    for path in paths:
        rc, status = git(root, "status", "--porcelain", "--untracked-files=all", "--", fpp.literal_pathspec(path))
        if rc != 0:
            return refuse(out_lines, f"git status failed for {path}: {status[:120]}")
        if not status.strip():
            return refuse(out_lines, f"{path} is unchanged; nothing to commit for it")

    if args.autofix and not os.path.isfile(args.autofix):
        out_lines.append(f"AUTOFIX: warning: no gates file at {args.autofix}")
    if not args.contract:  # stubs must stay byte-identical to what the materialiser wrote
        out_lines += autofix_commit(root, args.gates or args.autofix, paths)
    if not git(root, "status", "--porcelain", "--", *(fpp.literal_pathspec(p) for p in paths))[1]:
        return refuse(out_lines, "the autofix left no change in the named paths; nothing to commit")

    if args.gates:
        ok, gate_lines = run_gates(root, args.gates, paths)
        out_lines += gate_lines
        if not ok:
            return refuse(out_lines, "a gate failed; nothing staged, nothing committed")
    else:
        out_lines.append("gates: none given (no --gates file)")

    # #262: snapshot the author's bytes before the commit hooks run. A hook that rewrites a staged file (a spell
    # fixer with --write-changes, a formatter) changes a test's input or expected literal and the test can still pass.
    before = snapshot(root, paths)
    rc, text = git(root, "add", "--", *(fpp.literal_pathspec(p) for p in paths))
    if rc != 0:
        return refuse(out_lines, f"git add failed: {text[:200]}")
    rc, text = git(root, *commit_cmd(args.message, paths, args.sign, args.no_verify))
    if rc != 0:
        tail = [l for l in text.splitlines() if l.strip()][-3:]
        return refuse(out_lines + ["  " + l[:200] for l in tail], "git commit failed (the paths stay staged)")
    _, sha = git(root, "rev-parse", "--short", "HEAD")
    _, subject = git(root, "log", "-1", "--format=%s")
    _, names = git(root, "show", "--name-only", "--format=", "HEAD")
    out_lines.append(f"commit: {sha} {subject[:80]} ({len(names.splitlines())} file(s))")

    code = 0
    rewrites = hook_rewrites(root, before)
    for f, hunks in rewrites.items():
        kind = "HOOK-REWROTE-TEST" if TEST_PATH_RE.search(f) else "hook rewrote"
        for old, new in hunks[:6]:
            out_lines.append(f"{kind}: {f}: `{old.strip()[:90]}` -> `{new.strip()[:90]}`")
    if any(TEST_PATH_RE.search(f) for f in rewrites):
        out_lines.append("HOOK-REWROTE-TEST: a commit hook changed a test file after its author wrote it. A changed literal is a changed oracle: "
                         "restore the author's bytes, exempt them in the hook's config by the narrowest pattern, and commit again; "
                         "a green suite after the rewrite is no evidence.")
        code = 3
    refused = None
    if args.push:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import strip_contract_docs
        refused = strip_contract_docs.push_refusal(root)
        if not refused and args.scrub_dossier:
            try:
                refused = scrub_refusal(root, args.scrub_dossier, args.scrub_base, args.scrub_id)
            except ValueError as err:
                refused = f"the dossier-id scrub could not run: {err}"
    if refused:
        out_lines.append("push: REFUSED " + refused[:400] + " (the commit stays)")
        code = 1
    elif args.push:
        rc, _ = git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        rc, text = git(root, "push") if rc == 0 else git(root, "push", "-u", "origin", "HEAD")
        if rc == 0:
            out_lines.append("push: ok")
        else:
            tail = [l for l in text.splitlines() if l.strip()][-2:]
            out_lines.append("push: FAILED " + " | ".join(t[:120] for t in tail) + " (the commit stays)")
            code = 1
    _, left = git(root, "status", "--porcelain")
    out_lines.append(f"left: {len(left.splitlines())} path(s) still uncommitted")
    print("\n".join(clamp(out_lines)))
    return code


# -------------------------------------------------------------------- selftest


def selftest() -> int:
    import contextlib
    import io

    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    def call(argv: list[str]) -> tuple[int, str]:
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            rc = main(argv)
        return rc, buf.getvalue() + err.getvalue()

    def write(root: str, name: str, text: str) -> None:
        with open(os.path.join(root, name), "w", encoding="utf-8") as fh:
            fh.write(text)

    check("commit_cmd adds -S only with --sign", "-S" in commit_cmd("m", ["a"], True, False) and "-S" not in commit_cmd("m", ["a"], False, False))
    check("commit_cmd ends with the literal pathspec", commit_cmd("m", ["a", "b"], False, True)[-3:] == ["--", ":(literal)a", ":(literal)b"] and "--no-verify" in commit_cmd("m", ["a"], False, True))
    check("commit_cmd passes each message as its own -m", commit_cmd(["s", "b"], ["a"], False, False)[:5] == ["commit", "-m", "s", "-m", "b"])
    check("clamp bounds the output", len(clamp([str(i) for i in range(40)])) == MAX_LINES and clamp(["a"]) == ["a"])

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "work")
        remote = os.path.join(tmp, "remote.git")
        os.makedirs(root)
        git(tmp, "init", "--bare", "-q", remote)
        git(tmp, "init", "-q", root)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
            git(root, "config", key, value)
        git(root, "remote", "add", "origin", remote)
        write(root, "a.txt", "a1\n")
        write(root, "b.txt", "b1\n")
        git(root, "add", "a.txt", "b.txt")
        git(root, "commit", "-q", "-m", "base")
        git(root, "push", "-q", "-u", "origin", "HEAD")
        _, base = git(root, "rev-parse", "HEAD")

        # Only the named path is committed; the other change stays in the tree.
        write(root, "a.txt", "a2\n")
        write(root, "b.txt", "b2\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "change a"])
        _, names = git(root, "show", "--name-only", "--format=", "HEAD")
        check("commits exactly the named path", rc == 0 and names == "a.txt")
        check("the other change stays uncommitted", git(root, "status", "--porcelain")[1].strip() == "M b.txt" and "left: 1 path(s)" in out)
        check("no gates file says so", "gates: none given" in out and "commit: " in out)

        # --forbid-id: a dossier id in a file's text or a path refuses, nothing staged.
        write(root, "b.txt", "see W-123 for context\n")
        _, head0 = git(root, "rev-parse", "HEAD")
        rc, out = call(["--root", root, "--paths", "b.txt", "-m", "x", "--forbid-id", "W-123"])
        check("--forbid-id refuses a file carrying the id", rc == 1 and "W-123" in out and "b.txt (text)" in out
              and git(root, "rev-parse", "HEAD")[1] == head0 and not git(root, "diff", "--cached", "--name-only")[1].strip())
        write(root, "test_w-123.txt", "x\n")
        write(root, "c.txt", "clean\n")
        rc, out = call(["--root", root, "--paths", "c.txt", "-m", "PROJ-9 contract for w-123", "--forbid-id", "W-123"])
        check("--forbid-id refuses a message carrying the id (any case), naming it", rc == 1 and "the commit message" in out and "W-123" in out and "c.txt" not in out.split("in:")[-1])
        rc, out = call(["--root", root, "--paths", "test_w-123.txt", "-m", "x", "--forbid-id", "w-123"])
        check("--forbid-id refuses an id in a path", rc == 1 and "(path)" in out)
        os.remove(os.path.join(root, "test_w-123.txt"))
        write(root, "b.txt", "b2\n")

        # An unchanged path is refused before anything happens.
        _, head = git(root, "rev-parse", "HEAD")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "again"])
        check("an unchanged path is refused", rc == 1 and "a.txt is unchanged" in out and git(root, "rev-parse", "HEAD")[1] == head)
        write(root, "a.txt", "a2b\n")
        write(root, "b.txt", "b2b\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "--paths", "b.txt", "-m", "repeated paths"])
        _, names = git(root, "show", "--name-only", "--format=", "HEAD")
        check("a repeated --paths commits both paths, never only the last",
              rc == 0 and sorted(names.splitlines()) == ["a.txt", "b.txt"])
        _, head = git(root, "rev-parse", "HEAD")

        # #804: the first -m is the subject, each later one the body.
        write(root, "a.txt", "a2c\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "docs(adr): the subject", "-m", "the body", "-m", "second paragraph"])
        check("two -m values commit: subject is the first", rc == 0 and git(root, "log", "-1", "--format=%s")[1] == "docs(adr): the subject")
        check("two -m values commit: the body holds the rest, each its own paragraph",
              git(root, "log", "-1", "--format=%b")[1] == "the body\n\nsecond paragraph")
        write(root, "a.txt", "a2d\n")
        try:
            rc, out = call(["--root", root, "--paths", "a.txt", "-m", "subject", "-m", "  "])
        except SystemExit as err:
            rc = err.code
        check("an empty -m is refused, nothing committed", rc == 2 and git(root, "log", "-1", "--format=%s")[1] == "docs(adr): the subject")
        git(root, "checkout", "--", "a.txt")
        _, head = git(root, "rev-parse", "HEAD")

        # #807: a literal path with brackets and parentheses is committed, never refused as a glob.
        slug = "apps/web/app/(app)/[orgSlug]/chat/[id]"
        os.makedirs(os.path.join(root, slug))
        write(root, slug + "/page.tsx", "export default 1\n")
        write(root, "apps/web/app/(app)/[orgSlug]/x.tsx", "x\n")
        rc, out = call(["--root", root, "--paths", slug + "/page.tsx", "-m", "feat: dynamic route"])
        _, names = git(root, "show", "--name-only", "--format=", "HEAD")
        check("#807: a file under a [slug] folder commits through --paths", rc == 0 and names == slug + "/page.tsx")
        check("#807: the literal pathspec leaves a sibling [slug] file out", "?? apps/web/app/(app)/[orgSlug]/x.tsx" in git(root, "status", "--porcelain")[1])
        rc, out = call(["--root", root, "--paths", "apps/web/app/(app)/[orgSlug]", "-m", "feat: the folder"])
        _, names = git(root, "show", "--name-only", "--format=", "HEAD")
        check("#807: a [slug] directory path commits its files", rc == 0 and names == "apps/web/app/(app)/[orgSlug]/x.tsx")
        rc, out = call(["--root", root, "--paths", "apps/web/app/[nope]/*.tsx", "-m", "x"])
        check("#807: a bracketed path that does not exist is still refused as a glob", rc == 2)
        # #807: the --forbid-id scan reads git ls-files of a directory, never gitignored node_modules or .next.
        write(root, ".gitignore", "node_modules/\n.next/\n")
        os.makedirs(os.path.join(root, "web/node_modules/pkg"))
        os.makedirs(os.path.join(root, "web/.next"))
        write(root, "web/node_modules/pkg/index.js", "W-777 in a dependency\n")
        write(root, "web/.next/build.js", "W-777 in a build\n")
        write(root, "web/src.ts", "clean\n")
        rc, out = call(["--root", root, "--paths", "web,.gitignore", "-m", "feat: web", "--forbid-id", "W-777"])
        _, names = git(root, "show", "--name-only", "--format=", "HEAD")
        check("#807: --forbid-id skips gitignored files under a directory path", rc == 0 and sorted(names.splitlines()) == [".gitignore", "web/src.ts"])
        write(root, "web/src.ts", "now W-777\n")
        rc, out = call(["--root", root, "--paths", "web", "-m", "feat: web 2", "--forbid-id", "W-777"])
        check("#807: --forbid-id still refuses a tracked file with the id", rc == 1 and "web/src.ts (text)" in out and "node_modules" not in out)
        git(root, "checkout", "--", "web/src.ts")
        _, head = git(root, "rev-parse", "HEAD")
        write(root, "a.txt", "a3\n")

        # A failing gate refuses; nothing is staged.
        write(root, "a.txt", "a3\n")
        gates = os.path.join(tmp, "gates.txt")
        write(tmp, "gates.txt", "good: true\nbad: echo DEFECT: nope; exit 3\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "gated", "--gates", gates])
        check("a failing gate refuses the commit", rc == 1 and "FAIL bad" in out and "a gate failed" in out)
        check("a refused commit stages nothing and commits nothing", git(root, "diff", "--cached", "--name-only")[1] == "" and git(root, "rev-parse", "HEAD")[1] == head)
        check("the refusal output is bounded", len(out.splitlines()) <= MAX_LINES)

        # Passing gates see $GATE_PATHS; a new untracked file is committable; push to a fresh upstream branch.
        write(tmp, "gates2.txt", 'sees: echo "$GATE_PATHS" | grep -q "a.txt c.txt"\n')
        write(root, "c.txt", "c1\n")
        rc, out = call(["--root", root, "--paths", "a.txt,c.txt", "-m", "a and new c", "--gates", os.path.join(tmp, "gates2.txt"), "--push"])
        _, names = git(root, "show", "--name-only", "--format=", "HEAD")
        check("gates pass and see GATE_PATHS", rc == 0 and "1 passed, 0 failed" in out)
        check("an untracked path is added and committed", sorted(names.splitlines()) == ["a.txt", "c.txt"])
        check("push: ok is reported and the remote has the commit", "push: ok" in out and git(remote, "rev-parse", "HEAD")[1] == git(root, "rev-parse", "HEAD")[1])
        check("the output stays within 12 lines", len(out.splitlines()) <= MAX_LINES)
        _, upstream = git(root, "rev-parse", "--abbrev-ref", "@{u}")
        write(root, "a.txt", "a4\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "second push", "--push"])
        check("a second push uses the upstream", rc == 0 and "push: ok" in out and upstream.endswith("/" + git(root, "rev-parse", "--abbrev-ref", "HEAD")[1]))

        # A failed push keeps the commit and exits 1.
        git(root, "remote", "set-url", "origin", os.path.join(tmp, "nowhere.git"))
        write(root, "a.txt", "a5\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "push fails", "--push"])
        check("a failed push exits 1 but keeps the commit", rc == 1 and "push: FAILED" in out and git(root, "log", "-1", "--format=%s")[1] == "push fails")

        # Unusable input: everything, outside, glob, non-repo, missing gates file.
        for label, paths in (("the root", "."), ("a parent", ".."), ("an outside path", "../x"), ("a glob", "*.txt")):
            rc, out = call(["--root", root, "--paths", paths, "-m", "x"])
            check(f"{label} is refused as unusable", rc == 2)
        rc, _ = call(["--root", tmp, "--paths", "a.txt", "-m", "x"])
        check("a non-repo root is unusable input", rc == 2)
        rc, _ = call(["--root", root, "--paths", "a.txt", "-m", "x", "--gates", os.path.join(tmp, "none.txt")])
        check("a missing gates file is unusable input", rc == 2)

        # LRN-0032: --contract refuses a single-package compile gate, passes a workspace-wide one.
        write(tmp, "g_pkg.txt", "build: cargo check -p core --locked\n")
        write(tmp, "g_ws.txt", "build: cargo check -p core\nall: cargo check --workspace --all-targets --locked\n")
        write(tmp, "g_none.txt", "fmt: true\n")
        write(tmp, "g_cs.txt", "build: dotnet build src/Core/Core.csproj\n")
        write(root, "a.txt", "contract\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "c", "--gates", os.path.join(tmp, "g_pkg.txt"), "--contract"])
        check("--contract refuses a cargo -p only gates file", rc == 1 and "LRN-0032" in out and "nothing staged" not in out)
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "c", "--gates", os.path.join(tmp, "g_cs.txt"), "--contract"])
        check("--contract refuses a single csproj gate", rc == 1 and "LRN-0032" in out)
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "c", "--gates", os.path.join(tmp, "g_pkg.txt")])
        check("without --contract a -p gate is the caller's business", "LRN-0032" not in out)
        write(root, "a.txt", "contract2\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "contract ws", "--gates", os.path.join(tmp, "g_ws.txt"), "--contract"])
        check("--contract passes when a workspace-wide gate is present", "LRN-0032" not in out)
        write(root, "a.txt", "contract3\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "contract none", "--gates", os.path.join(tmp, "g_none.txt"), "--contract"])
        check("--contract does not judge a gates file with no compile gate", rc == 0 and "LRN-0032" not in out)

        # #262: a commit hook that rewrites a staged test literal is reported, and the call exits 3.
        hook = os.path.join(root, ".git", "hooks", "pre-commit")
        with open(hook, "w") as fh:
            fh.write("#!/bin/sh\nfor f in $(git diff --cached --name-only); do sed -i.bak 's/-oout/-out/' \"$f\" && rm -f \"$f.bak\" && git add \"$f\"; done\n")
        os.chmod(hook, 0o755)
        git(root, "config", "core.hooksPath", os.path.dirname(hook))   # this repo runs no hooks otherwise
        os.makedirs(os.path.join(root, "tests"), exist_ok=True)
        write(root, "tests/curl_test.sh", "curl -oout.txt http://x\n")
        rc, out = call(["--root", root, "--paths", "tests/curl_test.sh", "-m", "add test"])
        check("a hook's rewrite of a test literal is named, exit 3", rc == 3 and "HOOK-REWROTE-TEST: tests/curl_test.sh: `curl -oout.txt http://x` -> `curl -out.txt http://x`" in out)
        write(root, "notes.md", "see -oout here\n")
        rc, out = call(["--root", root, "--paths", "notes.md", "-m", "notes"])
        check("a rewrite outside tests is reported, not an error", rc == 0 and "hook rewrote: notes.md" in out)
        write(root, "tests/clean_test.sh", "echo ok\n")
        rc, out = call(["--root", root, "--paths", "tests/clean_test.sh", "-m", "clean"])
        check("no rewrite, no report", rc == 0 and "rewrote" not in out.lower())
        os.remove(hook)
        git(root, "config", "core.hooksPath", "/dev/null")

        # #870: a dossier id anywhere in the branch (a document an implementer owned, a commit message) refuses the push.
        dossier = os.path.join(tmp, "W-900-x.md")
        write(tmp, "W-900-x.md", "---\nid: W-900\nblocks: [W-902]\n---\n## Decisions\n\n| D1 | later PR W-901 | x |\n\n## Build log\nW-999 is not scrubbed\n")
        ids = scrub_ids(dossier, ["W-903"])
        check("scrub_ids reads the id, the front matter, the Decisions and the extra ids, not the build log",
              ids == ["W-900", "W-902", "W-901", "W-903"])
        base_sha = git(root, "rev-parse", "HEAD")[1]
        scrub = ["--scrub-dossier", dossier, "--scrub-base", base_sha, "--scrub-id", "W-903"]
        rc, out = call(["--root", root, "--scrub-check", *scrub])
        check("scrub: an empty branch is clean", rc == 0 and "scrub: clean" in out)
        write(root, "docs.md", "# Inventory\n\nlater PR (W-901)\nW-9011 is another id\n")
        rc, out = call(["--root", root, "--paths", "docs.md", "-m", "docs"])
        rc, out = call(["--root", root, "--scrub-check", *scrub])
        check("scrub: an id in a non-test document is refused, file and line named, a longer id is not a hit",
              rc == 1 and "docs.md:3 (W-901)" in out and "docs.md:4" not in out)
        write(root, "docs.md", "# Inventory\n\nlater PR\n")
        rc, out = call(["--root", root, "--paths", "docs.md", "-m", "cleanup", "-m", "tracks W-900", "--push", *scrub])
        check("scrub: --push is refused for a hit, the commit stays", rc == 1 and "push: REFUSED" in out
              and "commit " in out and "(W-900)" in out and git(root, "log", "-1", "--format=%s")[1] == "cleanup")
        rc, out = call(["--root", root, "--scrub-check", "--scrub-dossier", os.path.join(tmp, "nope.md"), "--scrub-base", base_sha])
        check("scrub: an unreadable dossier is unusable input, never clean", rc == 2)

        # autofix: the commit's files are formatted before the gates; nothing else is touched.
        write(tmp, "g_fix.txt", "format: ! grep -q ' $' a.txt new.txt\nautofix: sed -i.bak 's/ *$//' {files}; rm -f ./*.bak ./*/*.bak\n")
        write(root, "a.txt", "tidy  \n")
        write(root, "new.txt", "new  \n")
        write(root, "b.txt", "not mine  \n")
        rc, out = call(["--root", root, "--paths", "a.txt,new.txt", "-m", "formatted", "--gates", os.path.join(tmp, "g_fix.txt")])
        check("autofix formats the commit's files, then the format gate passes",
              rc == 0 and "AUTOFIX: 2 file(s) reformatted" in out and git(root, "show", "HEAD:a.txt")[1] == "tidy"
              and git(root, "show", "HEAD:new.txt")[1] == "new" and not git(root, "status", "--porcelain", "--", "a.txt", "new.txt")[1])
        with open(os.path.join(root, "b.txt"), encoding="utf-8") as fh:
            check("autofix leaves a file outside --paths alone", fh.read() == "not mine  \n")
        write(root, "a.txt", "again  \n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "no gates run", "--autofix", os.path.join(tmp, "g_fix.txt")])
        check("--autofix formats without running the gates",
              rc == 0 and "AUTOFIX: 1 file(s)" in out and "gates: none given" in out and git(root, "show", "HEAD:a.txt")[1] == "again")
        os.remove(os.path.join(root, "new.txt"))
        rc, out = call(["--root", root, "--paths", "new.txt", "-m", "delete", "--autofix", os.path.join(tmp, "g_fix.txt")])
        check("autofix never brings a deleted file back", rc == 0 and "AUTOFIX" not in out and not os.path.exists(os.path.join(root, "new.txt")))
        write(root, "a.txt", "again  \n")
        head = git(root, "rev-parse", "HEAD")[1]
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "x", "--autofix", os.path.join(tmp, "g_fix.txt")])
        check("a change that was only formatting is refused, nothing committed",
              rc == 1 and "left no change" in out and git(root, "rev-parse", "HEAD")[1] == head)
        write(tmp, "g_bad.txt", "ok: true\nautofix: exit 5 #\n")
        write(root, "a.txt", "kept  \n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "bad autofix", "--gates", os.path.join(tmp, "g_bad.txt")])
        check("a failing autofix never blocks", rc == 0 and "AUTOFIX: warning" in out and "exited 5" in out)

        fix = ["--autofix", os.path.join(tmp, "g_fix.txt")]
        write(root, "a.txt", "stub  \nend\n")
        rc, out = call(["--root", root, "--paths", "a.txt", "-m", "contract bytes", "--contract", *fix])
        check("--contract never formats: stubs stay byte-identical", rc == 0 and "AUTOFIX" not in out
              and git(root, "show", "HEAD:a.txt")[1] == "stub  \nend")
        write(root, "a.txt", "only  \n")
        head = git(root, "rev-parse", "HEAD")[1]
        rc, out = call(["--root", root, "--paths", "a.txt", "--format-only", *fix])
        check("--format-only formats and commits nothing", rc == 0 and "AUTOFIX: 1 file(s)" in out
              and git(root, "rev-parse", "HEAD")[1] == head)
        write(root, "a.txt", "staged  \nend\n")
        git(root, "add", "a.txt")
        write(root, "a.txt", "staged  \nend\nunstaged  \n")
        rc, out = call(["--root", root, "--paths", "a.txt", "--format-only", *fix])
        check("a partly staged file keeps its index", "partly staged" in out and git(root, "show", ":a.txt")[1] == "staged  \nend")
        git(root, "reset", "-q", "--", "a.txt")

        os.makedirs(os.path.join(root, "tests"), exist_ok=True)
        write(root, "tests/x.spec.ts", "expect(a).toBe('teh')  \n")
        write(tmp, "g_lit.txt", "ok: true\nautofix: sed -i.bak 's/teh/the/;s/ *$//' {files}; rm -f ./*/*.bak\n")
        rc, out = call(["--root", root, "--paths", "tests/x.spec.ts", "--format-only", "--autofix", os.path.join(tmp, "g_lit.txt")])
        check("an autofix that rewrites a test literal is named", "AUTOFIX-REWROTE-TEST: tests/x.spec.ts: `expect(a).toBe('teh')`" in out)
        write(root, "tests/x.spec.ts", "expect(a).toBe('b')  \n")
        rc, out = call(["--root", root, "--paths", "tests/x.spec.ts", "--format-only", "--autofix", os.path.join(tmp, "g_lit.txt")])
        check("a layout-only change of a test is not", "AUTOFIX: 1 file(s)" in out and "REWROTE" not in out)
        check("formatter_only: a Python literal change is more than layout",
              formatter_only("t.py", "a = ('x')\n", "a = \"x\"\n") and not formatter_only("t.py", "a = 'x'\n", "a = 'y'\n"))

        write(tmp, "profile.json", '{"gates": {"autofix": "sed -i.bak \'s/ *$//\' {files}; rm -f ./*.bak"}}')
        os.environ["ASD_PROFILE"], old = os.path.join(tmp, "profile.json"), os.environ.get("ASD_PROFILE")
        try:
            write(root, "a.txt", "by profile  \n")
            rc, out = call(["--root", root, "--paths", "a.txt", "-m", "profile autofix"])
        finally:
            os.environ.pop("ASD_PROFILE") if old is None else os.environ.update(ASD_PROFILE=old)
        check("the profile's gates.autofix formats a commit with no gates file",
              rc == 0 and "AUTOFIX: 1 file(s)" in out and git(root, "show", "HEAD:a.txt")[1] == "by profile")

    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
