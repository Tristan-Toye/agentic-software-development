#!/usr/bin/env python3
"""Change a dossier without reading it into the orchestrator's context.

The orchestrator's two routine dossier writes are an appended `## Build log`
line and a changed front matter field. Done with an editor tool, each one first
reads the whole dossier — the recorded runs read one 45 KB dossier ten to
fifteen times, and every read stayed in context for the rest of the run. This
script does both writes on disk and prints one line per change, so the file's
bytes never enter the conversation.

It also prints one section on request, so a reader seeks to a heading instead
of reading the file (references/formats/dossier.md, "Body — fixed headings,
fixed order").

# Usage

    dossier_edit.py log DOSSIER 'LINE' ['LINE' ...]    append to ## Build log
    dossier_edit.py log DOSSIER -  < lines.txt          append stdin's lines
    dossier_edit.py set DOSSIER KEY=VALUE [...] [--reason TEXT]   set front matter scalars
    dossier_edit.py set DOSSIER 'KEY=[a, b]' [...]       set a whole list field
    dossier_edit.py unset DOSSIER KEY [...]              remove a scalar front matter key
    dossier_edit.py add DOSSIER KEY=ITEM [...]           append to a list field
    dossier_edit.py remove DOSSIER KEY=ITEM [...]        remove an item from a list field
    dossier_edit.py section DOSSIER 'HEADING'            print one section
    dossier_edit.py replace-section DOSSIER 'HEADING' --from-file F   (F or - for stdin)
    dossier_edit.py sync-contract DOSSIER --root X      rebuild every ## Contract block from X's files
    dossier_edit.py commit DOSSIER [-m MESSAGE]         commit a tracked dossier on its own branch (LRN-0137)
    dossier_edit.py --selftest

`commit` is the phase-boundary write: a tracked dossier with uncommitted edits is committed
(just that path) on the branch its checkout sits on, so the phase's Build log lines and front
matter live in git and not only in a working tree a sibling `reset` can wipe. It refuses on a
default branch (main, master, development, production, develop, trunk): that is the shared
checkout, and the run's bytes belong on the run's own branch. An untracked (local-mode,
gitignored) dossier or one with nothing to commit is a no-op. `phase_checkpoint` with `dossier`
and `log` calls it after the append.

`log` requires `## Build log` to be the last section (the fixed body order puts
it there), so an append at end of file is an append to the log. A line that
does not start with `- ` gets the `- ` bullet. `set` changes top-level scalar
keys that already exist (`status`, `updated`, `branch`, `worktree`, `pr`,
`jira`, `baseline_commit`, ...); a list key (`adrs`, `blocked_by`, `anchors`)
goes through `add`, `remove`, or `set KEY=[a, b]` (the whole list, written in
the inline form), in either the inline `[a, b]` or the block `- a` form.
`section` prints the heading line through the line before the next heading of
the same or a higher level, fences respected, with 1-based line numbers. The
default output is capped at 120 lines (the head; for `## Build log` the last
120) with a last line naming how many were left out: `--all` prints the whole
section, `--lines N` sets the cap.

`blocked_by` is guarded from facts, the way validate_pipeline.py guards it:
`remove` and a `set` that drops an id are allowed when the blocker dossier's
own front matter says `status: done`; otherwise the same call must carry
`--reason TEXT`, which is recorded in `.discovery/blocker-removals/<ID>.yaml`
(the fact the validator reads) and as one `BLOCKER-REMOVED:` build-log line
(the human view). No separate pre-written log line is needed. `set` also
creates build-record keys on first use: `hooks`, `contract_commit`,
`contract_review`, `delivery`, and the tracker relations `parent: ENG-700` (a ticket key or null) and
`blocks: [ENG-784, W-009]` (ticket keys or dossier ids; display-only), their shape checked.
`replace-section` swaps one section's body — everything under its
heading up to the next heading of the same or a higher level, sub-sections
included — for the file's text, keeping the heading line. It refuses `## Build
log` (append-only, `log` only) and any section that contains it, and a new body
that holds a heading of the section's own level or higher.

`sync-contract` refuses once the build log has a `- MERGE` line (the files then hold
implementation detail; `rf_contract_drift.py --amend` writes a changed signature, and a member
is added or removed by hand). Before that it
rebuilds each `### <path>` code block under `## Contract` from
that file under `--root` (signatures, doc comments and constants, bodies as
`…`; the extraction is code_nav.py's: .rs, .py, .cs and TypeScript/JavaScript), writes the dossier, then
re-extracts both sides by symbol and compares each member's whole text. It
never checks that a chunk is "in" the file: a truncated member is a different
text. Any missing, truncated or extra member is listed and exits 1.
With a `baseline_commit` in the front matter a block holds what the dossier is
about, not the whole file: the members it already names, plus (in the first
block of a path) the members the file added or changed since that commit,
test modules aside. Without one, or when that commit is not in the repository,
a block holds the whole file.

Exit codes: 0 done; 1 refused (file untouched); 2 unusable input.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile

try:
    import fcntl
except ImportError:  # not POSIX: no lock, the atomic rename still holds
    fcntl = None  # type: ignore

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
KEY_RE = re.compile(r"^(?P<key>[A-Za-z_][\w-]*):(?P<rest>.*)$")


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dossier_pr import canonical as _canonical_pr  # noqa: E402


def canonical_pr(value: str) -> str | None:
    """The canonical `pr:` text for VALUE (URLs, a list of URLs, null), or None for anything else (set as given)."""
    v = value.strip()
    if v == "null" or "/pull/" in v:
        return _canonical_pr(v)
    return None


class Refused(Exception):
    pass


_REDIRECTED: set[str] = set()


def _git(cwd: str, *a: str) -> str:
    r = subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def redirect_path(path: str) -> str:
    """The path a dossier WRITE should go to. A run never edits the main
    checkout's dossier (it is the persistent clone owning the shared test stack):
    when PATH lies in a repository's main checkout and a worktree of it, whose
    name carries the dossier's ID (`W-132` from the file name), holds the same
    relative file, that copy is returned and `redirected: A -> B` is printed once.
    No such worktree (e.g. /plan in the main checkout), a path outside a main
    checkout, or ASD_DOSSIER_REDIRECT=0: PATH unchanged.

    The main checkout itself is never written when the dossier is tracked there
    (committed mode). No worktree, but a branch named for the dossier is still
    open on origin (not merged into development or a stub): WorktreeGone, whose
    message says how to recreate the worktree, because the edit belongs on that
    branch. No open branch: the write goes to the dossier's notes file
    (`.discovery/notes/<file>`, kept out of `git status`), which every reader
    lays over the dossier and the next stub or after-merge commits
    (`flush-notes`). An untracked dossier (uncommitted mode, or one /plan has not
    committed yet) is written where it is."""
    if os.environ.get("ASD_DOSSIER_REDIRECT") == "0":
        return path
    real = os.path.realpath(path)
    here = os.path.dirname(real)
    if not os.path.isdir(here):
        return path
    common = _git(here, "rev-parse", "--path-format=absolute", "--git-common-dir")
    top = _git(here, "rev-parse", "--show-toplevel")
    if not common or not top or os.path.dirname(os.path.realpath(common)) != os.path.realpath(top):
        return path
    top = os.path.realpath(top)
    m = re.match(r"[A-Za-z]+-\d+", os.path.basename(real))
    if not m:
        return path
    did = re.compile(r"(?<![A-Za-z0-9])" + re.escape(m.group(0)) + r"(?![0-9])")
    rel = os.path.relpath(real, top)
    for line in _git(top, "worktree", "list", "--porcelain").splitlines():
        if not line.startswith("worktree "):
            continue
        wt = os.path.realpath(line[len("worktree "):])
        cand = os.path.join(wt, rel)
        if wt != top and did.search(os.path.basename(wt)) and os.path.isfile(cand):
            if real not in _REDIRECTED:
                _REDIRECTED.add(real)
                print(f"redirected: {real} -> {cand}", file=sys.stderr)
            if notes_for(real):   # notes written while no worktree existed join the copy that will be committed
                done = flush_notes(real, cand)
                print(f"flushed notes into {cand}: {'; '.join(done)}", file=sys.stderr)
            return cand
    if not _git(top, "ls-files", "--", rel):
        return path
    live = live_branches(top, did)
    if live:
        wt = os.path.join(os.path.dirname(top), f"{os.path.basename(top)}-{m.group(0)}")
        raise WorktreeGone(
            f"WORKTREE GONE — {m.group(0)} is still open on branch {live[0]}"
            + (f" (also: {', '.join(live[1:])})" if live[1:] else "")
            + f", and its worktree is gone; this edit belongs on that branch, never in the main checkout {top}. "
            f"Recreate it: `git -C {top} fetch origin && git -C {top} worktree add {wt} {live[0]} && "
            f"git -C {wt} pull --ff-only`, rerun the same command (it lands there by itself), then commit and push "
            f"in {wt}.")
    notes = notes_path(top, rel)
    if not os.path.isfile(notes):
        os.makedirs(os.path.dirname(notes), exist_ok=True)
        _exclude(top, NOTES_EXCLUDE)
        write(notes, f"---\nid: {m.group(0)}\n---\n\n## Build log\n")
    if real not in _REDIRECTED:
        _REDIRECTED.add(real)
        print(f"redirected: {real} -> {notes} (no open branch: notes the next stub or after-merge commits)",
              file=sys.stderr)
    return notes


class WorktreeGone(Exception):
    """A write aimed at the main checkout for a dossier whose branch is still open."""


NOTES_EXCLUDE = ".discovery/notes/"
NOT_BUILD = re.compile(r"^(?:plan|stub)/|^HEAD$|^(?:main|master|development|production)$")


def notes_path(top: str, rel: str) -> str:
    return os.path.join(top, ".discovery", "notes", os.path.basename(rel))


def is_notes(path: str) -> bool:
    return os.sep + os.path.join(".discovery", "notes") + os.sep in os.path.realpath(path)


def notes_for(path: str) -> str | None:
    """The notes file of a main-checkout dossier, when one exists."""
    real = os.path.realpath(path)
    cand = os.path.join(os.path.dirname(os.path.dirname(real)), "notes", os.path.basename(real))
    return cand if os.path.basename(os.path.dirname(real)) == "dossiers" and os.path.isfile(cand) else None


def _exclude(top: str, line: str) -> str:
    """Add LINE to the repository's .git/info/exclude once (local, never a tracked change).
    "" when it is there, else why not."""
    common = _git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return f"{top} is not a git repository"
    ex = os.path.join(common, "info", "exclude")
    try:
        have = open(ex, encoding="utf-8").read() if os.path.exists(ex) else ""
        if line not in (x.strip() for x in have.splitlines()):
            os.makedirs(os.path.dirname(ex), exist_ok=True)
            with open(ex, "a", encoding="utf-8") as fh:
                fh.write(("" if not have or have.endswith("\n") else "\n") + line + "\n")
    except OSError as e:
        return f"cannot write {ex}: {e}"
    return ""


def live_branches(top: str, did: "re.Pattern[str]") -> list[str]:
    """Branches on origin named for the dossier and merged into neither development nor a stub, newest first."""
    refs = _git(top, "for-each-ref", "--sort=-committerdate", "--format=%(refname:short)", "refs/remotes/origin")
    names = [r[len("origin/"):] for r in refs.splitlines() if r.startswith("origin/")]
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import branches   # the base and the batch prefix of the repository profile (development and stub/ without one)
    try:
        base, prefix = branches.base(top), branches.stub_prefix(top)
    except Exception:   # a profile that does not load: the defaults, the session start reports the error
        base, prefix = "development", "stub/"
    bases = [f"origin/{n}" for n in names if n in (base, "development") or n.startswith(("stub/", prefix))]
    out = []
    for n in names:
        if NOT_BUILD.search(n) or not did.search(n):
            continue
        merged = any(subprocess.run(["git", "-C", top, "merge-base", "--is-ancestor", f"origin/{n}", b],
                                    capture_output=True).returncode == 0 for b in bases)
        if not merged:
            out.append(n)
    return out


def fm_blocks(fm: list[str]) -> dict[str, list[str]]:
    """Front matter lines grouped per key (a list key keeps its item lines)."""
    out: dict[str, list[str]] = {}
    key = None
    for line in fm:
        m = KEY_RE.match(line)
        if m:
            key = m.group("key")
            out[key] = [line]
        elif key is not None:
            out[key].append(line)
    return out


def overlay(text: str, notes: str) -> str:
    """The dossier as readers should see it: the notes' front matter keys replace the dossier's, and the notes'
    Build log lines follow the dossier's (a line already there is not repeated)."""
    try:
        fm, body = split_front_matter(text)
        nfm, nbody = split_front_matter(notes)
    except Refused:
        return text
    blocks, extra = fm_blocks(fm), fm_blocks(nfm)
    extra.pop("id", None)
    out: list[str] = []
    for key, lines in blocks.items():
        out += extra.pop(key, lines)
    for lines in extra.values():
        out += lines
    merged = join_front_matter(out, body)
    have = set(merged.split("\n"))
    lines = [x.rstrip() for x in "\n".join(nbody).split("## Build log", 1)[-1].split("\n")
             if x.startswith("- ") and x.rstrip() not in have]
    if lines:
        try:
            merged = append_log(merged, lines)[0]
        except Refused:
            merged = merged.rstrip("\n") + "\n" + "\n".join(lines) + "\n"
    return merged


def read_as_written(path: str) -> str:
    """The dossier a script's build-log lines go to (`redirect_path`), as a reader sees it."""
    target = redirect_path(path)
    return read_overlaid(path if is_notes(target) and target != path else target)


def read_overlaid(path: str) -> str:
    """A dossier's text with its notes laid over it (the main checkout's copy is otherwise stale)."""
    text = read(path)
    notes = notes_for(path)
    return overlay(text, read(notes)) if notes else text


def notes_set(notes: str, before: str, after: str) -> list[str]:
    """Store in NOTES the front matter keys AFTER changed relative to BEFORE (both full dossier texts)."""
    b, a = fm_blocks(split_front_matter(before)[0]), fm_blocks(split_front_matter(after)[0])
    changed = {k: v for k, v in a.items() if b.get(k) != v}
    if [k for k in b if k not in a]:
        raise Refused("removing a front matter key needs the dossier's branch; no open branch carries it — "
                      "edit it on a branch from origin/development")
    nfm, nbody = split_front_matter(read(notes))
    blocks = fm_blocks(nfm)
    blocks.update(changed)
    write(notes, join_front_matter([x for v in blocks.values() for x in v], nbody))
    return sorted(changed)


def flush_notes(dossier: str, target: str) -> list[str]:
    """Apply the notes of the main-checkout DOSSIER to TARGET (a worktree copy that will be committed), then
    remove the notes. Returns what was applied."""
    notes = notes_for(dossier)
    if not notes:
        return []
    with locked(target):
        new = overlay(read(target), read(notes))
        nfm = fm_blocks(split_front_matter(read(notes))[0])
        nfm.pop("id", None)
        write_verified(target, new, "flush-notes")
    os.remove(notes)
    return [f"front matter: {', '.join(sorted(nfm)) or 'none'}", f"from {notes}"]


def flush_all_notes(root: str) -> list[str]:
    """Flush every notes file of ROOT's main checkout into ROOT, a worktree whose branch will commit them (the
    stub's). A note whose dossier ROOT does not hold stays. Returns one line per dossier flushed."""
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        raise Refused(f"{root} is not a git checkout")
    main = os.path.dirname(os.path.realpath(common))
    if os.path.realpath(root) == main:
        raise Refused("--all needs a worktree, never the main checkout")
    ndir = os.path.join(main, ".discovery", "notes")
    out = []
    for name in sorted(os.listdir(ndir)) if os.path.isdir(ndir) else []:
        target = os.path.join(root, ".discovery", "dossiers", name)
        if name.endswith(".md") and os.path.isfile(target):
            flush_notes(os.path.join(main, ".discovery", "dossiers", name), target)
            out.append(name)
    return out


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    # Write beside the target, then rename: a crash mid-write never leaves a
    # half dossier behind.
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".dossier-edit-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def write_verified(path: str, new: str, what: str) -> None:
    """Write, then read the file back and refuse a silently-lost change: the
    Build log is the run's only durable record, and a batch that lands as
    nothing must exit nonzero, never pass quietly (#154). Exits 1 (via
    SystemExit) naming what was lost."""
    write(path, new)
    try:
        back = read(path)
    except OSError as err:
        print(f"dossier_edit: wrote {path} but cannot read it back: {err}", file=sys.stderr)
        raise SystemExit(1)
    if back != new:
        print(f"dossier_edit: {what} — the file does not carry what was written "
              f"({len(back.encode('utf-8'))} bytes on disk, {len(new.encode('utf-8'))} meant); "
              "nothing was silently kept", file=sys.stderr)
        raise SystemExit(1)


def headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(0-based line index, level, title) for every heading outside a fence."""
    out: list[tuple[int, int, str]] = []
    fence = False
    for i, line in enumerate(lines):
        if line.strip().startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        m = HEADING_RE.match(line)
        if m:
            out.append((i, len(m.group(1)), m.group(2)))
    return out


def split_front_matter(text: str) -> tuple[list[str], list[str]]:
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        raise Refused("no front matter: the first line is not ---")
    for i in range(1, len(lines)):
        if lines[i] == "---":
            return lines[1:i], lines[i + 1 :]
    raise Refused("front matter is not closed by ---")


def join_front_matter(fm: list[str], body: list[str]) -> str:
    return "\n".join(["---", *fm, "---", *body])


def append_log(text: str, entries: list[str]) -> tuple[str, int]:
    lines = text.split("\n")
    level2 = [h for h in headings(lines) if h[1] == 2]
    if not level2 or not level2[-1][2].startswith("Build log"):
        last = level2[-1][2] if level2 else "none"
        raise Refused(f"the last section is `## {last}`, not `## Build log`; an append at end of file would land in the wrong section")
    entries = [e if e.startswith("- ") else f"- {e}" for e in (x.rstrip() for x in entries) if e]
    if not entries:
        raise Refused("nothing to append")
    body = text.rstrip("\n")
    return body + "\n" + "\n".join(entries) + "\n", len(entries)


def normalise_entry(entry: str) -> str:
    entry = entry.rstrip()
    return entry if entry.startswith("- ") else f"- {entry}"


ENTRY_DASH = r"\s+(?:—|–|--)\s+"
# The label a script or a model puts after a `NOTICED:` line's words: who reported it.
LINE_LABEL = (r"\s*\((?:(?:implementer|unit-test-author|integration-test-author|reviewer|stub-materialiser|document-drafter"
              r"|scribe|diagram-author|closeout)\b[^()]*(?:\([^()]*\))?"
              r"|(?:FIX-)?(?:P|UT|IT|RV)-?\d*[A-Z]?(?:[-.]\w+)*(?: [a-z][\w-]*)?(?: \(agent \w+\))?"
              r"|r\d+ [a-z][\w -]*)\)\s*$")


def _said(text: str) -> str:
    """One spelling of a line's words: whitespace, the separating dash, the label and the end punctuation."""
    text = re.sub(r"\s+(?:—|–|--|-)\s+", " — ", re.sub(r"\s+", " ", text).strip())
    return re.sub(LINE_LABEL, "", text.rstrip(" .;:!,")).rstrip(" .;:!,")


def entry_key(entry: str) -> tuple | None:
    """What makes a `NOTICED:`, `NOTICED-FIXED:` or `PROOF-REVIEW:` line that a script writes and one that a model
    types the same line. `NOTICED:` the place, from its first line number, and every word of the issue; `NOTICED-FIXED:`
    the place and the commit; `PROOF-REVIEW:` every field. Else None. A line written twice costs nothing and a finding
    dropped is lost, so words are never cut or guessed alike."""
    flat = re.sub(r"\s+", " ", re.sub(r"^\s*-\s+", "", entry).replace("`", "")).strip()
    m = re.match(r"NOTICED-FIXED:\s*(.+?)" + ENTRY_DASH + r"([0-9a-f]{7,40})\b", flat)
    if m:
        return "fixed", m.group(1).split(" (")[0], m.group(2)[:7]
    m = re.match(r"NOTICED(?:\s*\([^()]*\))?:\s*(.+)$", flat)
    if m:
        parts = _said(m.group(1)).split(" — ", 2)
        if len(parts) == 3 and re.search(r"[/.]", parts[0]):
            return "noticed", re.sub(r"(:\d+)-\d+$", r"\1", parts[0].split(" (")[0]), parts[2]
        return "noticed", "", " — ".join(parts)
    m = re.match(r"PROOF-REVIEW:\s*(.+)$", flat)
    if m:
        parts = [p.strip(" .;:!,") for p in re.split(ENTRY_DASH, m.group(1))]
        if len(parts) >= 4:
            return "proof", parts[0].lower(), parts[1], " — ".join(parts[2:-1]), parts[-1].lower()
    return None


@contextlib.contextmanager
def locked(path: str):
    """An exclusive flock on the dossier file, held across a read-modify-write.
    write() replaces the file by rename, so the lock is on an inode that may
    stop being the dossier: after taking it, check the path still names the
    inode and, when it does not, lock the new one. The one lock every Build log
    writer (the log subcommand, the scripts' --log, the checkpoint tool) shares."""
    if fcntl is None:
        yield
        return
    while True:
        fh = open(path, "r", encoding="utf-8")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                same = os.fstat(fh.fileno()).st_ino == os.stat(path).st_ino
            except OSError:
                same = False
            if same:
                yield
                return
        finally:
            fh.close()


def log_lines(path: str, entries: list[str]) -> tuple[int, int]:
    """Append lines to `## Build log` of the dossier at `path` under the lock,
    skipping a line already present in that section, verbatim or by `entry_key`
    (an idempotent re-run adds nothing). Returns (appended, skipped). Raises Refused like
    append_log, OSError when the file cannot be read or written."""
    orig = path
    path = redirect_path(path)
    with locked(path):
        text = read(path)
        lines = text.split("\n")
        level2 = [h for h in headings(lines) if h[1] == 2]
        have = set(x.rstrip() for x in lines[level2[-1][0] + 1 :]) if level2 and level2[-1][2].startswith("Build log") else set()
        if is_notes(path) and os.path.isfile(orig):
            have |= set(x.rstrip() for x in read(orig).split("\n") if x.startswith("- "))
        keys = {entry_key(x) for x in have} - {None}
        fresh: list[str] = []
        for e in entries:
            if not e.strip():
                continue
            n = normalise_entry(e)
            key = entry_key(n)
            if n not in have and key not in keys:
                have.add(n)
                if key:
                    keys.add(key)
                fresh.append(n)
        wanted = len([e for e in entries if e.strip()])
        if not fresh:
            # Still refuse a dossier whose last section is not the log.
            append_log(text, entries)
            return 0, wanted
        new, n = append_log(text, fresh)
        write_verified(path, new, f"appending {n} line(s) to ## Build log")
        return n, wanted - n


def log_or_say(path: str, entries: list[str]) -> str:
    """The scripts' `--log DOSSIER`: write through log_lines and return one short
    status line for the script to print. Never raises: a script's own verdict
    does not depend on whether its build-log line landed."""
    try:
        n, skipped = log_lines(path, entries)
    except WorktreeGone as err:
        return f"build log: not written — {err}"
    except Refused as err:
        return f"build log: not written — {err}"
    except OSError as err:
        return f"build log: not written — {err}"
    return f"build log: {n} line(s) written" + (f", {skipped} already there" if skipped else "")


BLOCKER_KEY = "blocked_by"
# Facts the build records in front matter, created on first `set`: the hook policy decided at the contract
# commit (`none` or `<hook> — <policy>`), the contract commit's SHA, the SHA the contract review read, and
# `visual_review: required`, which Phase 3's visual-review step sets to switch its gate on for the dossier, and
# `delivery: stub|kanban`, which classify_delivery.py --write sets.
PR_KEYS = ("pr", "tests_pr")   # `tests_pr:` is the stacked tests PR (delivery.tests_pr: stacked)
CREATABLE_KEYS = {"hooks", "contract_commit", "contract_review", "visual_review", "delivery"}
# The tracker relations /plan intake records: `parent: ENG-700` (a ticket key, or null) and the display-only
# `blocks: [ENG-784, W-009]` (ticket keys or dossier ids). Created on first `set`, value shape checked.
TICKET_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*-\d+$")
RELATION_KEYS = {"parent", "blocks"}


def check_relation_value(key: str, value: str) -> None:
    if key == "parent":
        if value != "null" and not TICKET_KEY_RE.match(value):
            raise Refused(f"`parent` is a ticket key like ENG-700 (or null), got {value!r}")
        return
    if not (value.startswith("[") and value.endswith("]")):
        raise Refused(f"`blocks` is a list like [ENG-784, W-009], got {value!r}")
    bad = [x.strip() for x in value[1:-1].split(",") if x.strip() and not TICKET_KEY_RE.match(x.strip())]
    if bad:
        raise Refused(f"`blocks` holds ticket keys or dossier ids, got {', '.join(bad)}")


def key_index(fm: list[str], key: str) -> int | None:
    return next((i for i, l in enumerate(fm) if (m := KEY_RE.match(l)) and m.group("key") == key), None)


def read_list(fm: list[str], index: int) -> tuple[str, list[str], int, str]:
    """(kind, items, end, tail) of the front matter key at `index`. kind is
    `inline` (`[a, b]`), `block` (`- a` lines; `end` is one past the last) or
    `scalar`; `tail` is the inline form's trailing comment."""
    rest = KEY_RE.match(fm[index]).group("rest")  # type: ignore[union-attr]
    value, _, comment = rest.partition(" #")
    value = value.strip()
    tail = f"  #{comment}" if comment else ""
    if value.startswith("["):
        inner = value.strip("[]").strip()
        return "inline", [x.strip() for x in inner.split(",") if x.strip()], index + 1, tail
    if value == "":
        end = index + 1
        while end < len(fm) and fm[end].startswith(("  ", "- ")):
            end += 1
        return "block", [l.strip()[2:].strip() for l in fm[index + 1 : end]], end, tail
    return "scalar", [], index + 1, tail


def build_log_text(body: list[str]) -> str:
    level2 = [h for h in headings(body) if h[1] == 2 and h[2].startswith("Build log")]
    return "\n".join(body[level2[0][0] :]) if level2 else ""


def blocker_is_settled(directory: str | None, wid: str) -> bool:
    """True when the blocker dossier's own front matter says it is finished:
    `status: done` (its PR is recorded; the merge detector writes `done`). `wid` is a dossier id or the
    ticket key (`ticket:` or `jira:`) of the dossier."""
    if not directory:
        return False
    try:
        names = sorted(n for n in os.listdir(directory) if n.startswith(wid) and n.endswith(".md"))
        # a ticket key (`ENG-783`) names the dossier whose `ticket:` (or `jira:`) is that key
        names += [n for n in sorted(os.listdir(directory)) if n.endswith(".md") and n not in names]
    except OSError:
        return False
    for name in names:
        try:
            fm, _ = split_front_matter(read(os.path.join(directory, name)))
        except (OSError, ValueError):
            continue
        facts = {m.group("key"): m.group("rest").partition(" #")[0].strip().strip("'\"")
                 for l in fm if (m := KEY_RE.match(l))}
        if wid in (facts.get("id"), facts.get("ticket"), facts.get("jira")) and facts.get("status") == "done":
            return True
    return False


def check_blockers_removed(key: str, removed: list[str], ctx: dict | None) -> None:
    """An id leaving `blocked_by` is decided from facts: free when the blocker
    dossier is `done`; otherwise the same call must carry `--reason TEXT`
    (ctx["reason"]). Reasoned removals are queued in ctx["reasoned"] for the
    caller to record. A blocker never leaves silently."""
    if key != BLOCKER_KEY or not removed:
        return
    ctx = ctx if ctx is not None else {}
    for wid in removed:
        if blocker_is_settled(ctx.get("dir"), wid):
            continue
        reason = (ctx.get("reason") or "").strip()
        if not reason:
            raise Refused(
                f"`blocked_by` would drop {wid}, which is not done. A blocker stays unless it is done "
                f"or the same call carries `--reason TEXT` (retry with `--reason '<why>'`)"
            )
        ctx.setdefault("reasoned", []).append((wid, reason))


def record_blocker_removal(path: str, text: str, wid: str, reason: str) -> str:
    """Record a reasoned blocker removal: the fact in `.discovery/blocker-removals/<ID>.yaml` (what
    validate_pipeline.py reads), and the one-line human summary in ## Build log."""
    fm, _ = split_front_matter(text)
    did = next((m.group("rest").strip() for l in fm if (m := KEY_RE.match(l)) and m.group("key") == "id"), "")
    out = []
    if did:
        rec = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(path))), "blocker-removals", did + ".yaml")
        os.makedirs(os.path.dirname(rec), exist_ok=True)
        try:
            with open(rec, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {"removals": []}
        data.setdefault("removals", []).append({"blocker": wid, "reason": reason})
        with open(rec, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        out.append(f"recorded in {rec}")
    out.append(log_or_say(path, [f"BLOCKER-REMOVED: {wid} — {reason}"]))
    return "; ".join(out)


def set_fields(text: str, pairs: list[tuple[str, str]], ctx: dict | None = None) -> tuple[str, list[str]]:
    fm, body = split_front_matter(text)
    changes: list[str] = []
    for key, value in pairs:
        index = key_index(fm, key)
        if key in PR_KEYS and index is not None:  # one canonical form: null, or a list of full PR URLs (dossier_pr.py)
            canon = canonical_pr(value)
            if canon is not None:
                rest = KEY_RE.match(fm[index]).group("rest")  # type: ignore[union-attr]
                _, _, comment = rest.partition(" #")
                _, _, end, _ = read_list(fm, index)
                fm[index:end] = [f"{key}: {canon}" + (f"  #{comment}" if comment else "")]
                changes.append(f"{key}: {rest.partition(' #')[0].strip() or '(empty)'} -> {canon}")
                continue
        if key == "tests_pr" and index is None:  # created on first `set`, canonical like `pr:`
            canon = canonical_pr(value)
            if canon is not None:
                fm.append(f"tests_pr: {canon}")
                changes.append(f"tests_pr: (new) -> {canon}")
                continue
        if index is None and key in RELATION_KEYS:
            check_relation_value(key, value)
            fm.append(f"{key}: {value}")
            changes.append(f"{key}: (new) -> {value}")
            continue
        if index is None and key in CREATABLE_KEYS and not value.startswith("["):
            fm.append(f"{key}: {value}")
            changes.append(f"{key}: (new) -> {value}")
            continue
        if index is None:
            raise Refused(f"front matter has no `{key}:`; set changes an existing key, it never invents one "
                          f"(except {', '.join(sorted(CREATABLE_KEYS | RELATION_KEYS))})")
        rest = KEY_RE.match(fm[index]).group("rest")  # type: ignore[union-attr]
        old, _, comment = rest.partition(" #")
        old = old.strip()
        kind, old_items, end, tail = read_list(fm, index)
        if value.startswith("["):  # a whole list
            if kind == "scalar":
                raise Refused(f"`{key}` is a scalar; set it with a plain value")
            if not value.endswith("]"):
                raise Refused(f"a list value looks like [a, b], got {value!r}")
            new_items = [x.strip() for x in value[1:-1].split(",") if x.strip()]
            check_blockers_removed(key, [i for i in old_items if i not in new_items], ctx)
            fm[index:end] = [f"{key}: [{', '.join(new_items)}]{tail}"]
            changes.append(f"{key}: [{', '.join(old_items)}] -> [{', '.join(new_items)}]")
            continue
        if kind != "scalar":
            raise Refused(f"`{key}` is a list; use add, remove, or set {key}=[a, b]")
        fm[index] = f"{key}: {value}" + (f"  #{comment}" if comment else "")
        changes.append(f"{key}: {old or '(empty)'} -> {value}")
    return join_front_matter(fm, body), changes


PROTECTED_KEYS = {"id", "status"}


def unset_fields(text: str, keys: list[str]) -> tuple[str, list[str]]:
    """Remove top-level scalar front matter keys. A list field, `id` and `status` are refused."""
    fm, body = split_front_matter(text)
    changes: list[str] = []
    for key in keys:
        key = key.split("=", 1)[0].strip()
        if key in PROTECTED_KEYS:
            raise Refused(f"`{key}` cannot be removed")
        index = key_index(fm, key)
        if index is None:
            changes.append(f"{key}: not present")
            continue
        kind, _, _, _ = read_list(fm, index)
        if kind != "scalar":
            raise Refused(f"`{key}` is a list; use remove to take items out of it")
        old = (KEY_RE.match(fm[index]).group("rest").partition(" #")[0]).strip()  # type: ignore[union-attr]
        del fm[index]
        changes.append(f"{key}: {old or '(empty)'} -> (removed)")
    return join_front_matter(fm, body), changes


def add_items(text: str, pairs: list[tuple[str, str]]) -> tuple[str, list[str]]:
    fm, body = split_front_matter(text)
    changes: list[str] = []
    for key, item in pairs:
        index = key_index(fm, key)
        if index is None:
            raise Refused(f"front matter has no `{key}:`")
        kind, items, end, tail = read_list(fm, index)
        if kind == "scalar":
            raise Refused(f"`{key}` is a scalar; use set")
        if item in items:
            changes.append(f"{key}: already holds {item}")
            continue
        if kind == "inline":
            fm[index] = f"{key}: [{', '.join([*items, item])}]{tail}"
        else:
            fm.insert(end, f"  - {item}")
        changes.append(f"{key}: + {item}")
    return join_front_matter(fm, body), changes


def remove_items(text: str, pairs: list[tuple[str, str]], ctx: dict | None = None) -> tuple[str, list[str]]:
    """Take items out of list fields. `blocked_by` is guarded: see check_blockers_removed."""
    fm, body = split_front_matter(text)
    changes: list[str] = []
    for key, item in pairs:
        index = key_index(fm, key)
        if index is None:
            raise Refused(f"front matter has no `{key}:`")
        kind, items, end, tail = read_list(fm, index)
        if kind == "scalar":
            raise Refused(f"`{key}` is a scalar; use set")
        if item not in items:
            changes.append(f"{key}: does not hold {item}")
            continue
        check_blockers_removed(key, [item], ctx)
        if kind == "inline":
            fm[index] = f"{key}: [{', '.join(i for i in items if i != item)}]{tail}"
        else:
            del fm[index + 1 + items.index(item)]
        changes.append(f"{key}: - {item}")
    return join_front_matter(fm, body), changes


def replace_section(text: str, heading: str, new_body: str) -> tuple[str, str]:
    """Replace one section's body (everything under its heading, sub-sections
    included) with `new_body`; the heading line stays. `## Build log` is
    append-only, so it is refused, and so is any heading whose span contains it."""
    lines = text.split("\n")
    want = heading.lstrip("#").strip().strip("`").lower()
    hs = headings(lines)
    if want.startswith("build log"):
        raise Refused("## Build log is append-only; add to it with `log`")
    for n, (i, level, title) in enumerate(hs):
        if title.strip("`").lower() != want:
            continue
        end = next((j for j, lv, _ in hs[n + 1 :] if lv <= level), len(lines))
        if any(i < j < end and t.startswith("Build log") for j, _, t in hs):
            raise Refused(f"`{title}` contains ## Build log, which stays append-only")
        body = new_body.strip("\n").split("\n") if new_body.strip() else []
        if any(lv <= level for _, lv, _ in headings(body)):
            raise Refused("the new body holds a heading at the section's own level or higher; it would add a section")
        old_lines = end - i - 1
        lines[i + 1 : end] = ["", *body, ""] if body else [""]
        return "\n".join(lines), f"replaced {old_lines} line(s) under `{title}` with {len(body)}"
    raise Refused(f"no heading `{heading}` outside a code fence")


SECTION_CAP = 120


def section(text: str, heading: str, cap: int | None = None) -> str:
    """One section with line numbers. `cap` bounds the lines printed (None: all): the
    head of the section, except `## Build log`, which keeps its tail (newest lines);
    a last line says how many were left out and how to get them."""
    out = _section_all(text, heading)
    rows = out.split("\n")
    if cap is None or len(rows) <= cap:
        return out
    if heading.lstrip("#").strip().strip("`").lower() == "build log":
        return "\n".join([rows[0], f"... ({len(rows) - cap} earlier line(s) omitted; --all prints the whole section)"] + rows[-(cap - 1):])
    return "\n".join(rows[:cap] + [f"... ({len(rows) - cap} more line(s); --all prints the whole section, --lines N a longer head)"])


def _section_all(text: str, heading: str) -> str:
    lines = text.split("\n")
    want = heading.lstrip("#").strip().strip("`").lower()
    hs = headings(lines)
    for n, (i, level, title) in enumerate(hs):
        if title.strip("`").lower() == want:
            end = next((j for j, lv, _ in hs[n + 1 :] if lv <= level), len(lines))
            while end > i + 1 and not lines[end - 1].strip():
                end -= 1
            return "\n".join(f"{k + 1}\t{lines[k]}" for k in range(i, end))
    raise Refused(f"no heading `{heading}` outside a code fence")


def pairs_of(items: list[str]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError(f"expected KEY=VALUE, got {item!r}")
        out.append((key.strip(), value.strip()))
    return out


# ---------------------------------------------------------------- sync-contract


def _nav():
    """code_nav's parsers (Rust tokenizer, Python ast, C# scanner) and its `contract`
    renderer: the one extraction every contract view already shares."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import code_nav
    return code_nav


def _py_constants(nav, text: str, S) -> list:
    """Module-level `NAME = ...` / `NAME: T = ...` as pseudo items, with the
    `#` comment lines directly above (a constant's documentation form)."""
    import ast
    lines = text.split("\n")
    out = []
    for st in ast.parse(text).body:
        if isinstance(st, ast.Assign):
            names = [t.id for t in st.targets if isinstance(t, ast.Name)]
        elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
            names = [st.target.id]
        else:
            continue
        if not names:
            continue
        first = st.lineno
        while first > 1 and lines[first - 2].lstrip().startswith("#"):
            first -= 1
        it = nav.Item("python", "const", names[0], names[0])
        it.head = it.attr = it.sig_start = S.starts[first - 1]
        it.end = it.sig_end = S.eol(st.end_lineno)
        it.start_line, it.end_line = first, st.end_lineno
        out.append(it)
    return out


def contract_members(path: str, text: str, is_block: bool = False):
    """(top-level items in file order, Source, nav) for a .rs/.py/.cs/TypeScript text; raises
    Refused for any other language, naming the supported ones. TypeScript (and JavaScript) always goes
    through code_nav's scanner, never the compiler: the block side is in contract form (`{ … }`), not
    on disk, and both sides must be read by the same parser for the member-by-member comparison."""
    nav = _nav()
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".rs":
            parser = nav.RustParser(text)
            return _rust_extras(nav, parser, parser.parse(0, len(text), "")), parser.S, nav
        if ext == ".cs":
            parser = nav.CSharpParser(text)
            return parser.parse(0, len(text), ""), parser.S, nav
        if ext == ".py":
            if is_block:  # the contract form's body marker is not valid Python
                text = "\n".join(ln.replace("…", "pass") if ln.strip() == "…" else ln for ln in text.split("\n"))
            S = nav.Source(text)
            items = nav.parse_python(text) + _py_constants(nav, text, S)
            return sorted(items, key=lambda i: i.head), S, nav
        if ext in nav.TS_EXTS:
            parser = nav.TsParser(text)
            return parser.parse(0, len(text), ""), parser.S, nav
    except nav.Unusable as err:
        raise Refused(f"{path}: cannot parse: {err}")
    raise Refused(f"{path}: sync-contract reads .rs, .py, .cs and {', '.join(nav.TS_EXTS)} (code_nav's parsers); "
                  f"{ext or 'this file type'} is not supported — hand-write that block")


# #590: what the Rust parser skips between items and a contract still needs. Module docs (`//!`), item-level macro
# invocations (`define_text_enum! { ... }`) and free `//` comment runs are pseudo items, kept verbatim; a `//` run
# directly above an item belongs to it (`lead`). Everything else between items (`use`, blank lines) stays out.
EXTRA_KINDS = ("moddoc", "macro", "comment")
_FREE_COMMENT = re.compile(r"\s*//(?![/!])")
_MACRO_CALL = re.compile(r"([A-Za-z_]\w*(?:::\w+)*)!\s*[(\[{]")
_DECLARED = re.compile(r"\b(?:enum|struct|trait|type|fn|const|static)\s+([A-Za-z_]\w*)")


def _rust_extras(nav, parser, items: list) -> list:
    lines = parser.text.split("\n")
    S = parser.S
    for it in items:  # a free comment run touching the item (no blank line) travels with it
        k = it.start_line - 1
        while k > 0 and _FREE_COMMENT.match(lines[k - 1]):
            k -= 1
        if k < it.start_line - 1:
            it.lead = "\n".join(lines[k:it.start_line - 1]) + "\n"
            it.start_line = k + 1
    taken = {n for it in items for n in range(it.start_line, it.end_line + 1)}
    extras = []
    i = 1
    while i <= len(lines):
        row = lines[i - 1]
        kind, name, qname, j = "", "", "", i
        if i in taken:
            i += 1
            continue
        if row.lstrip().startswith("//!") or _FREE_COMMENT.match(row):
            kind = "moddoc" if row.lstrip().startswith("//!") else "comment"
            while j < len(lines) and j + 1 not in taken and (
                    lines[j].lstrip().startswith("//!") if kind == "moddoc" else bool(_FREE_COMMENT.match(lines[j]))):
                j += 1
            name = qname = "//!" if kind == "moddoc" else row.strip()[:50]
        elif (m := _MACRO_CALL.match(row)) and m.group(1) != "macro_rules":
            kind, name = "macro", m.group(1)
            try:
                close = parser.pairs[S.starts[i - 1] + m.end() - 1]
            except KeyError:
                i += 1
                continue
            j = S.line(close)
            body = S.text[S.starts[i - 1]:S.eol(j)]
            decl = _DECLARED.search(body)
            qname = f"{name}({decl.group(1)})" if decl else name
        else:
            i += 1
            continue
        it = nav.Item("rust", kind, name, qname)
        it.head = it.attr = it.sig_start = S.starts[i - 1]
        it.end = it.sig_end = S.eol(j)
        it.start_line, it.end_line = i, j
        extras.append(it)
        i = j + 1
    return sorted(items + extras, key=lambda x: x.head)


def _render(it, S, nav) -> str:
    if it.lang == "rust" and it.kind in EXTRA_KINDS:
        return S.text[S.line_start(it.head):it.end]
    body = nav.contract(it, S) if it.kind != "const" or it.lang != "python" else S.text[S.line_start(it.head):it.end]
    return getattr(it, "lead", "") + body


def rebuild_block(path: str, file_text: str) -> str:
    """The contract block for one file: every top-level member in contract form
    (signature + docs/doc comments + constants, bodies dropped), in file order,
    adjacent members staying adjacent and separated ones a blank line apart."""
    items, S, nav = contract_members(path, file_text)
    out: list[str] = []
    prev_end = None
    for it in items:
        if prev_end is not None:
            out.append("\n" if it.start_line <= prev_end + 1 else "\n\n")
        out.append(_render(it, S, nav))
        prev_end = it.end_line
    return "".join(out)


def member_map(path: str, text: str, is_block: bool = False) -> dict[str, str]:
    """qualified name -> contract text, for every member including nested ones,
    extracted by symbol. A repeated name (two `impl Foo`) gets `#2`, `#3`."""
    items, S, nav = contract_members(path, text, is_block)
    out: dict[str, str] = {}
    for it, _ in nav.flatten(items):
        key = f"{it.kind} {it.qname}"
        n = 2
        while key in out:
            key = f"{it.kind} {it.qname}#{n}"
            n += 1
        out[key] = _render(it, S, nav)
    return out


def verify_block(path: str, block: str, file_text: str) -> list[str]:
    """Whole-text equality per member, by symbol. Never substring presence: a
    truncated member is a different text and is reported as such."""
    want = member_map(path, file_text)
    have = member_map(path, block, True)
    bad = []
    for key, text in want.items():
        if key not in have:
            bad.append(f"MISSING   {key}")
        elif have[key] != text:
            bad.append(f"MISMATCH  {key}  (dossier {len(have[key])} chars, file {len(text)})")
    bad += [f"EXTRA     {key}  (in the dossier, not in the file)" for key in have if key not in want]
    return bad


# A contract holds what the dossier is about, not all of each file it touches. With a `baseline_commit` a block keeps
# the members it already names, the members the file added or changed since that commit, and the members the dossier's
# own text mentions (work packages, criteria, approach, checklist): everything a blind author, a reviewer or a payload
# needs, and new stubs join by themselves.


def _own(it, S, nav) -> str:
    """A member's contract text; a container's without its members, so a member's change is not the container's."""
    kids = it.children
    it.children = []
    try:
        return _render(it, S, nav)
    finally:
        it.children = kids


def scoped_members(path: str, text: str, is_block: bool = False):
    """(top-level items, Source, nav, {id(item): key}, {key: own contract text}). Repeated containers (two `impl Foo`)
    share one key: what tells them apart is their members, and a block holding only some would number them differently."""
    items, S, nav = contract_members(path, text, is_block)
    keys: dict[int, str] = {}
    own: dict[str, str] = {}
    for it, _ in nav.flatten(items):
        key = f"{it.kind} {it.qname}"
        if not it.children:
            n = 2
            while key in own:
                key = f"{it.kind} {it.qname}#{n}"
                n += 1
        keys[id(it)] = key
        own.setdefault(key, _own(it, S, nav))
    return items, S, nav, keys, own


def _is_test_item(it, S) -> bool:
    return "cfg(test)" in S.text[S.line_start(it.head):it.sig_end]


def changed_keys(path: str, file_text: str, base_text: str | None) -> set[str]:
    """The members the file added or changed since the baseline (signature, docs, constants), never its test modules."""
    items, S, nav, keys, own = scoped_members(path, file_text)
    if base_text is None:
        base = {}
    else:
        try:
            base = scoped_members(path, base_text)[4]
        except Refused:
            base = {}
    out: set[str] = set()

    def walk(its) -> None:
        for it in its:
            if _is_test_item(it, S):
                continue
            k = keys[id(it)]
            if base.get(k) != own[k]:
                out.add(k)
            walk(it.children)
    walk(items)
    return out


def scoped_block(path: str, file_text: str, scope: set[str]) -> str:
    """The contract block holding only `scope`; a container stays when it or one of its members is in scope."""
    items, S, nav, keys, _ = scoped_members(path, file_text)

    def keep(it) -> bool:
        it.children = [c for c in it.children if keep(c)]
        return keys[id(it)] in scope or bool(it.children)
    out: list[str] = []
    prev_end = None
    for it in items:
        if not keep(it):
            continue
        if prev_end is not None:
            out.append("\n" if it.start_line <= prev_end + 1 else "\n\n")
        out.append(_render(it, S, nav))
        prev_end = it.end_line
    return "".join(out)


def verify_scoped(path: str, block: str, file_text: str, scope: set[str]) -> list[str]:
    """Whole-text equality per in-scope member, by symbol, against the file."""
    want = scoped_members(path, file_text)[4]
    have = scoped_members(path, block, True)[4]
    bad = []
    for key in sorted(scope):
        if key not in have:
            bad.append(f"MISSING   {key}")
        elif have[key] != want.get(key):
            bad.append(f"MISMATCH  {key}  (dossier {len(have[key])} chars, file {len(want.get(key) or '')})")
    return bad


MENTION_SECTIONS = re.compile(r"^#{2,3} +(?:Approach|Work packages|Acceptance criteria|PROMISE_CHECKLIST)\b.*?(?=^#{2,3} |\Z)", re.M | re.S)


def mentioned_names(text: str) -> set[str]:
    """The identifiers in backticks in the sections that tell a builder what to do (four letters up: not `new`, `run`)."""
    names: set[str] = set()
    for sec in MENTION_SECTIONS.finditer(text):
        for tok in re.findall(r"`([^`\n]+)`", sec.group(0)):
            names.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", tok))
    return names


def mentioned_keys(path: str, file_text: str, names: set[str]) -> set[str]:
    items, S, nav, keys, _ = scoped_members(path, file_text)
    def hit(it) -> bool:
        if it.kind == "macro":  # `define_text_enum! { pub enum Kind { .. } }` is named by what it declares
            return bool(names & set(re.findall(r"[A-Za-z_]\w{3,}", S.text[it.head:it.end])))
        return it.name in names
    return {keys[id(it)] for it, _ in nav.flatten(items) if hit(it) and not _is_test_item(it, S)}


def baseline_of(text: str) -> str:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    b = re.search(r"^baseline_commit:\s*([0-9a-fA-F]{7,40})\s*$", m.group(1), re.M) if m else None
    return b.group(1) if b else ""


def git_show(root: str, commit: str, path: str) -> str | None:
    """The file at `commit`; None when it did not exist there. Raises OSError when the commit is not there at all."""
    if subprocess.run(["git", "-C", root, "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True).returncode != 0:
        raise OSError(f"baseline {commit} not in {root}")
    p = subprocess.run(["git", "-C", root, "show", f"{commit}:{path}"], capture_output=True)
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else None


PATH_COMMENT_RE = re.compile(r"^\s*(?://|#)\s*`?([\w.@~-]+(?:/[\w.@~\[\]()-]+)*\.\w+)`?\s*$")


def block_path_comment(line: str) -> str | None:
    """#876: the path a block names in its first line (`// src/a.ts`, `# src/a.py`), or None."""
    m = PATH_COMMENT_RE.match(line)
    return m.group(1) if m else None


def contract_blocks(lines: list[str], skipped: list[tuple[str, str]] | None = None) -> list[tuple[str, int, int]]:
    """(path, first body line, closing fence line) of each code block under `## Contract` that names its file:
    under a `### <path>` (or `### New: `<path>``) heading, or by a `// <path>` first line (#876; the comment stays
    outside the span, so a rebuild keeps it). `### Definitions` is skipped, and so is a `### Changed: `<path>``
    section with no code block (a prose change). With SKIPPED (a list the caller owns) every `###` section
    that holds no code block is skipped instead of refused, and appended to it as (heading, path): a data
    section (a JSON fixture, a table) is no error (#837)."""
    hs = headings(lines)
    n = next((k for k, (_, lv, t) in enumerate(hs) if lv == 2 and t.strip("`").lower() == "contract"), None)
    if n is None:
        raise Refused("no `## Contract` section")
    end = next((j for j, lv, _ in hs[n + 1:] if lv <= 2), len(lines))
    out = []
    claimed: set[int] = set()
    for k in range(n + 1, len(hs)):
        i, lv, title = hs[k]
        if i >= end:
            break
        if lv != 3 or title.strip("`").lower().startswith("definitions"):
            continue
        prefixed = re.match(r"(?i)(new|changed)\s*:\s*", title.strip())
        quoted = re.search(r"`([^`]+)`", title)
        if prefixed and quoted:
            path = quoted.group(1).strip()
        elif prefixed:  # `### Changed: apps/web/app/(app)/[slug]/page.tsx (note)`: the token after the prefix
            parts = title.strip()[prefixed.end():].split()
            path = parts[0].strip("`") if parts else ""
        else:
            parts = title.strip().strip("`").split()
            path = parts[0].strip("`") if parts else ""
        nxt = min(hs[k + 1][0] if k + 1 < len(hs) else len(lines), end)
        open_i = next((j for j in range(i + 1, nxt) if lines[j].strip().startswith("```")), None)
        if open_i is None and skipped is not None:
            skipped.append((title.strip(), path))
            continue
        if open_i is None and prefixed and prefixed.group(1).lower() == "changed":
            continue  # a prose change: nothing to rebuild, left as written
        if open_i is None:
            raise Refused(f"`### {title}` has no code block to rebuild")
        close_i = next((j for j in range(open_i + 1, end) if lines[j].strip().startswith("```")), None)
        if close_i is None:
            raise Refused(f"`### {title}` has an unclosed code block")
        first = open_i + 1
        named = block_path_comment(lines[first]) if first < close_i else None
        if named and not os.path.splitext(path)[1]:
            path, first = named, first + 1  # a descriptive heading: the block's first line names the file
        claimed.update(range(open_i, close_i + 1))
        out.append((path, first, close_i))
    # #876: a fenced block outside any `### <path>` section that opens with `// <path>`
    j = hs[n][0] + 1
    while j < end:
        if lines[j].strip().startswith("```") and j not in claimed:
            close_i = next((m for m in range(j + 1, end) if lines[m].strip().startswith("```")), None)
            if close_i is None:
                break
            named = block_path_comment(lines[j + 1]) if j + 1 < close_i else None
            if named:
                out.append((named, j + 2, close_i))
            j = close_i
        elif lines[j].strip().startswith("```"):
            j = next((m for m in range(j + 1, end) if lines[m].strip().startswith("```")), end)
        j += 1
    return sorted(out, key=lambda b: b[1])


SOURCE_EXTS = (".rs", ".py", ".cs", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")  # code_nav.TS_EXTS


def _non_source(lines: list[str], path: str, a: int) -> str | None:
    """#590: a block of a file that is not source (SQL, TOML, ...) is never parsed or refused. None for a source block;
    `verbatim` when its heading says `the file verbatim` (the file is copied in), else `as written` (left alone)."""
    if os.path.splitext(path)[1].lower() in SOURCE_EXTS:
        return None
    head = next((lines[k] for k in range(a - 1, -1, -1) if lines[k].startswith("#")), "")
    return "verbatim" if re.search(r"(?i)\bthe file verbatim\b", head) else "as written"


def _verbatim_block(path: str, fp: str) -> list[str]:
    try:
        body = read(fp)
    except OSError as err:
        raise Refused(f"{path}: cannot read {fp}: {err}")
    return (body[:-1] if body.endswith("\n") else body).split("\n")


def sync_contract(text: str, root: str) -> tuple[str, list[str], list[str]]:
    """(new dossier text, one note per block, per-member problems found after
    rebuilding — empty when every block equals its file's members)."""
    lines = text.split("\n")
    blocks = contract_blocks(lines)
    if not blocks:
        raise Refused("`## Contract` holds no `### <path>` code block")
    # #535: once a MERGE line is in the build log the files hold implementation (private members, bodies' helpers);
    # rebuilding would write them into `## Contract`. A review-round amendment is made member by member instead.
    if re.search(r"^\s*[-*]\s*MERGE\b", text.split("\n## Build log", 1)[-1] if "\n## Build log" in text else "", re.M):
        raise Refused("the build log has a MERGE line: sync-contract would write the implemented files' private members "
                      "into `## Contract`. For a member whose signature the code changed, run `rf_contract_drift.py "
                      "--root X --dossier DOSSIER --amend --log DOSSIER`. Add or remove a member by hand "
                      "(`replace-section '## Contract'`, public members only), log `CONTRACT-AMEND:` and re-run the "
                      "contract review (references/work-on/phase-7-conditional.md)")
    notes: list[str] = []
    baseline = baseline_of(text)
    if baseline:
        scoped = sync_scoped(lines, blocks, root, baseline)
        if scoped is not None:
            return scoped
        notes.append(f"baseline {baseline[:8]} is not in {root}: every block holds its whole file")
    for path, a, b in reversed(blocks):
        fp = path if os.path.isabs(path) else os.path.join(root, path)
        mode = _non_source(lines, path, a)
        if mode:
            if mode == "verbatim":
                lines[a:b] = _verbatim_block(path, fp)
            notes.append(f"copied `{path}` verbatim" if mode == "verbatim" else f"left `{path}` as written (not source)")
            continue
        try:
            file_text = read(fp)
        except OSError as err:
            raise Refused(f"{path}: cannot read {fp}: {err}")
        lines[a:b] = rebuild_block(fp, file_text).split("\n")
        notes.append(f"rebuilt `{path}`")
    new = "\n".join(lines)
    problems: list[str] = []
    new_lines = new.split("\n")
    for path, a, b in contract_blocks(new_lines):
        fp = path if os.path.isabs(path) else os.path.join(root, path)
        if _non_source(new_lines, path, a):
            continue
        for p in verify_block(fp, "\n".join(new_lines[a:b]), read(fp)):
            problems.append(f"{path}: {p}")
    return new, notes[:1 if baseline else 0] + list(reversed(notes[1 if baseline else 0:])), problems


def sync_scoped(lines: list[str], blocks: list[tuple[str, int, int]], root: str, baseline: str):
    """sync_contract under a baseline: each block keeps the members it names, and the first block of a path also takes
    the path's added or changed members no block names. None when the baseline commit is not available."""
    mentions = mentioned_names("\n".join(lines))
    named: list[set[str]] = []
    unread: list[str] = []
    files: dict[str, tuple[str, set[str]]] = {}
    try:
        for path, a, b in blocks:
            fp = path if os.path.isabs(path) else os.path.join(root, path)
            if _non_source(lines, path, a):
                named.append(set())
                continue
            try:
                block_keys = set(scoped_members(fp, "\n".join(lines[a:b]), True)[4])
            except Refused as err:
                if "is not supported" in str(err):
                    raise
                block_keys = set()
                unread.append(f"{path}: the block could not be parsed, so it names nothing: {err}")
            named.append(block_keys)
            if path not in files:
                try:
                    file_text = read(fp)
                except OSError as err:
                    raise Refused(f"{path}: cannot read {fp}: {err}")
                rel = os.path.relpath(fp, root)
                files[path] = (file_text, changed_keys(fp, file_text, git_show(root, baseline, rel)))
    except OSError:
        return None
    all_named = {}
    for (path, _, _), keys in zip(blocks, named):
        all_named.setdefault(path, set()).update(keys)
    notes: list[str] = []
    problems: list[str] = []
    out = list(lines)
    seen: set[str] = set()
    plans = []
    for (path, a, b), keys in zip(blocks, named):
        fp = path if os.path.isabs(path) else os.path.join(root, path)
        mode = _non_source(lines, path, a)
        if mode:
            block = "\n".join(_verbatim_block(path, fp) if mode == "verbatim" else lines[a:b])
            notes.append(f"copied `{path}` verbatim" if mode == "verbatim" else f"left `{path}` as written (not source)")
            plans.append((a, b, block, fp, "", None, path))
            continue
        file_text, changed = files[path]
        present = set(scoped_members(fp, file_text)[4])
        gone = sorted(keys - present)
        scope = (keys & present) | ((changed | mentioned_keys(fp, file_text, mentions) | {k for k in present if k.startswith("moddoc ")})
                                    - all_named[path] if path not in seen else set())
        seen.add(path)
        block = scoped_block(fp, file_text, scope)
        if not scope:
            problems.append(f"{path}: EMPTY     the block names no member of the file and nothing changed since {baseline[:8]}")
        new_keys = len(scope - keys)
        notes.append(f"rebuilt `{path}`: {len(scope)} member(s), {new_keys} added (changed since the baseline or named in the dossier)"
                     + (f"; no longer in the file: {', '.join(gone)}" if gone else ""))
        plans.append((a, b, block, fp, file_text, scope, path))
    for a, b, block, *_ in reversed(plans):
        out[a:b] = block.split("\n")
    new = "\n".join(out)
    new_lines = new.split("\n")
    for (path, a, b), plan in zip(contract_blocks(new_lines), plans):
        if plan[5] is None:
            continue
        for p in verify_scoped(plan[3], "\n".join(new_lines[a:b]), plan[4], plan[5]):
            problems.append(f"{path}: {p}")
    return new, notes + unread, problems


DEFAULT_BRANCHES = ("main", "master", "development", "production", "develop", "trunk")


def commit_dossier(dossier: str, message: str | None = None) -> tuple[int, str]:
    """LRN-0137: commit a tracked, modified dossier on the run's own branch. (rc, one line)."""
    path = os.path.abspath(dossier)
    where = os.path.dirname(path)

    def git(*args: str) -> tuple[int, str]:
        r = subprocess.run(["git", "-C", where, *args], capture_output=True, text=True)
        return r.returncode, (r.stdout + r.stderr).strip()

    if not os.path.isfile(path):
        return 2, f"no dossier at {path}"
    rc, _ = git("ls-files", "--error-unmatch", "--", path)
    if rc != 0:
        return 0, "dossier is not tracked (local mode): nothing to commit"
    rc, status = git("status", "--porcelain", "--", path)
    if rc != 0:
        return 1, f"git status failed: {status[:120]}"
    if not status.strip():
        return 0, "dossier already committed"
    rc, branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if rc != 0 or branch in DEFAULT_BRANCHES or branch == "HEAD":
        return 1, (f"REFUSED — {os.path.basename(path)} has uncommitted edits on `{branch}`, the shared "
                   "checkout's branch. Copy it into the run's worktree and commit it there with the phase's "
                   "work, never edit-in-place on the shared tree (LRN-0137)")
    subject = message or f"docs: dossier {os.path.splitext(os.path.basename(path))[0]} at a phase boundary"
    rc, text = git("add", "--", path)
    if rc == 0:
        rc, text = git("commit", "-m", subject, "--", path)
    if rc != 0:
        return 1, "commit failed: " + " ".join(text.splitlines()[-2:])[:200]
    return 0, f"committed {os.path.basename(path)} on {branch}"


def run(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    sub = ap.add_subparsers(dest="cmd")
    p_log = sub.add_parser("log", help="append lines to ## Build log")
    p_log.add_argument("dossier")
    p_log.add_argument("lines", nargs="+", help="lines to append, or - for stdin")
    for name in ("set", "add", "remove"):
        p = sub.add_parser(name)
        p.add_argument("dossier")
        p.add_argument("pairs", nargs="+", help="KEY=VALUE")
        if name != "add":
            p.add_argument("--reason", metavar="TEXT", help="why a blocker that is not done leaves `blocked_by`; recorded, and enough on its own")
    p_unset = sub.add_parser("unset", help="remove scalar front matter keys")
    p_unset.add_argument("dossier")
    p_unset.add_argument("keys", nargs="+", help="KEY")
    p_sec = sub.add_parser("section", help="print one section with line numbers")
    p_sec.add_argument("dossier")
    p_sec.add_argument("heading")
    p_sec.add_argument("--all", action="store_true", help="print the whole section (default: the first %d lines; `Build log`: the last)" % SECTION_CAP)
    p_sec.add_argument("--lines", type=int, metavar="N", help="cap at N lines instead of %d" % SECTION_CAP)
    p_rep = sub.add_parser("replace-section", aliases=["replace"], help="replace one section's body from a file")
    p_rep.add_argument("dossier")
    p_rep.add_argument("heading")
    p_rep.add_argument("--from-file", required=True, metavar="F", help="the new body; - reads stdin")
    p_syn = sub.add_parser("sync-contract", help="rebuild each ## Contract block from its file on disk, then verify")
    p_syn.add_argument("dossier")
    p_syn.add_argument("--root", required=True, help="the tree holding the materialised contract files")
    p_cm = sub.add_parser("commit", help="commit a tracked dossier on its run branch (LRN-0137)")
    p_cm.add_argument("dossier")
    p_cm.add_argument("-m", "--message", help="the commit subject")
    p_fl = sub.add_parser("flush-notes", help="apply a main-checkout dossier's notes to a worktree copy, then drop them")
    p_fl.add_argument("dossier", nargs="?", help="the dossier in the main checkout")
    p_fl.add_argument("--into", metavar="FILE", help="the same dossier in the worktree that commits it")
    p_fl.add_argument("--all", metavar="WORKTREE", help="flush every note into this worktree (the stub's)")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.cmd:
        ap.error("a subcommand is required unless --selftest")
    if args.cmd == "replace":
        args.cmd = "replace-section"
    if args.cmd == "commit":
        rc, line = commit_dossier(args.dossier, args.message)
        print(f"dossier_edit: {line}", file=sys.stderr if rc else sys.stdout)
        return rc
    if args.cmd == "flush-notes":
        if bool(args.all) == bool(args.dossier and args.into):
            ap.error("flush-notes takes either DOSSIER --into FILE or --all WORKTREE")
        try:
            done = flush_all_notes(args.all) if args.all else flush_notes(args.dossier, args.into)
        except (Refused, OSError) as err:
            print(f"dossier_edit: {err}", file=sys.stderr)
            return 1
        print("dossier_edit: " + ("; ".join(done) if done else "no notes"))
        return 0
    main_copy = args.dossier
    if args.cmd != "section":
        try:
            args.dossier = redirect_path(args.dossier)
        except WorktreeGone as err:
            print(f"dossier_edit: {err}", file=sys.stderr)
            return 3
    notes_mode = is_notes(args.dossier) and args.dossier != main_copy
    if notes_mode and args.cmd in ("unset", "replace-section", "sync-contract"):
        print(f"dossier_edit: REFUSED — `{args.cmd}` changes the dossier itself and no open branch carries it: "
              f"make a worktree on a branch from origin/development and run it there", file=sys.stderr)
        return 1
    try:
        if args.cmd == "log":
            entries = sys.stdin.read().splitlines() if args.lines == ["-"] else args.lines
            n, skipped = log_lines(args.dossier, entries)
            tail = read(args.dossier).rsplit("## Build log", 1)[1]
            there = set(tail.split("\n"))
            keys = {entry_key(x) for x in there} - {None}
            lost = [e for e in entries if e.strip() and normalise_entry(e) not in there and entry_key(e) not in keys]
            if lost:
                print(f"dossier_edit: appended, but the re-read Build log is missing "
                      f"{len(lost)} of the line(s) handed in: {lost[0][:80]}", file=sys.stderr)
                return 1
            print(f"dossier_edit: appended {n} line(s) to ## Build log"
                  + (f" ({skipped} already there, skipped)" if skipped else ""))
            return 0
    except OSError as err:
        print(f"dossier_edit: {err}", file=sys.stderr)
        return 2
    except Refused as err:
        print(f"dossier_edit: REFUSED — {err}", file=sys.stderr)
        return 1
    removed: list[tuple[str, str]] = []
    text = ""
    if args.cmd == "replace-section":
        # before the lock: a slow or open stdin must not hold every other writer of the dossier
        try:
            args.new_body = sys.stdin.read() if args.from_file == "-" else read(args.from_file)
        except OSError as err:
            print(f"dossier_edit: {err}", file=sys.stderr)
            return 2
    # Every writer reads and writes under the one lock of log_lines, so no append lands between the two and is lost.
    lock = contextlib.nullcontext() if args.cmd == "section" else locked(args.dossier)
    try:
        with lock:
            text = read_overlaid(main_copy) if notes_mode or args.cmd == "section" else read(args.dossier)
            rc = change(args, main_copy, notes_mode, text, removed)
        # after the lock: the record is a build-log line, which takes the lock itself
        for wid, why in removed:
            print(f"dossier_edit: {record_blocker_removal(args.dossier, text, wid, why)}")
        return rc
    except Refused as err:
        print(f"dossier_edit: REFUSED — {err}", file=sys.stderr)
        return 1
    except ValueError as err:
        print(f"dossier_edit: {err}", file=sys.stderr)
        return 2
    except OSError as err:
        print(f"dossier_edit: cannot write {args.dossier}: {err}", file=sys.stderr)
        return 1


def change(args: argparse.Namespace, main_copy: str, notes_mode: bool, text: str, removed: list[tuple[str, str]]) -> int:
    """The front matter and section commands of `run`, on the TEXT read under the dossier's lock."""
    if args.cmd == "unset":
        new, changes = unset_fields(text, args.keys)
        write_verified(args.dossier, new, f"unset {args.keys}")
        for change in changes:
            print(f"dossier_edit: {change}")
    elif args.cmd in ("set", "add", "remove"):
        fn = {"set": set_fields, "add": add_items, "remove": remove_items}[args.cmd]
        ctx = {"dir": os.path.dirname(os.path.abspath(main_copy)), "reason": getattr(args, "reason", None)}
        new, changes = (fn(text, pairs_of(args.pairs), ctx) if args.cmd != "add" else fn(text, pairs_of(args.pairs)))
        if notes_mode:
            notes_set(args.dossier, text, new)
        else:
            write_verified(args.dossier, new, f"{args.cmd} {args.pairs}")
        removed.extend(ctx.get("reasoned", []))
        for change in changes:
            print(f"dossier_edit: {change}")
    elif args.cmd == "replace-section":
        new, note = replace_section(text, args.heading, args.new_body)
        write_verified(args.dossier, new, f"replacing `{args.heading}`")
        print(f"dossier_edit: {note}")
    elif args.cmd == "sync-contract":
        new, notes, problems = sync_contract(text, args.root)
        if new != text:
            write_verified(args.dossier, new, "sync-contract")
        for note in notes:
            print(f"dossier_edit: {note}")
        if problems:
            for p in problems:
                print(f"dossier_edit: {p}", file=sys.stderr)
            print(f"dossier_edit: {len(problems)} contract member(s) differ from the file", file=sys.stderr)
            return 1
        print(f"dossier_edit: {len(notes)} contract block(s) equal their files, member by member")
    else:
        print(section(text, args.heading, None if args.all else (args.lines or SECTION_CAP)))
    return 0


SAMPLE = """---
id: W-001
status: ready          # planned | ready
updated: 2026-08-10
adrs: []
anchors:
  - src/a.py:1
pr: null
---

# Title

## Contract

```python
## not a heading
def f(): ...
```

### Detail

text

## Build log

- first
"""


def selftest() -> int:
    import contextlib
    import io

    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    # #876: `// <path>` first-line blocks give the same blocks as the `### <path>` form, and the comment line stays outside the span
    by_heading = "## Contract\n\n### src/a.ts\n\n```ts\nexport const a = 1\n```\n\n### src/b.ts\n\n```ts\nexport const b = 2\n```\n\n## Build log\n"
    by_comment = "## Contract\n\n```ts\n// src/a.ts\nexport const a = 1\n```\n\n```ts\n// src/b.ts\nexport const b = 2\n```\n\n## Build log\n"
    ln_h, ln_c = by_heading.split("\n"), by_comment.split("\n")
    bh, bc = contract_blocks(ln_h), contract_blocks(ln_c)
    check("// <path> blocks name the same files as ### <path> blocks", [b[0] for b in bh] == [b[0] for b in bc] == ["src/a.ts", "src/b.ts"])
    check("// <path> block body excludes the path line", [ln_c[a:b] for _, a, b in bc] == [["export const a = 1"], ["export const b = 2"]])
    mixed = "## Contract\n\n### Types\n\n```ts\n// src/t.ts\nexport type T = 1\n```\n\n## Build log\n".split("\n")
    check("a descriptive heading yields to the // <path> first line", [b[0] for b in contract_blocks(mixed)] == ["src/t.ts"])
    nopath = "## Contract\n\n```ts\n// just a note\nexport const a = 1\n```\n\n## Build log\n".split("\n")
    check("a block with no path comment and no heading is not a contract block", contract_blocks(nopath) == [])

    new, n = append_log(SAMPLE, ["second", "- third", ""])
    check("log appends two bulleted lines", n == 2 and new.endswith("- first\n- second\n- third\n"))
    try:
        append_log(SAMPLE.replace("## Build log", "## Acceptance criteria"), ["x"])
        check("log refuses when Build log is not last", False)
    except Refused:
        pass

    # One lock, one dedupe: log_lines under parallel writers loses nothing and doubles nothing.
    with tempfile.TemporaryDirectory() as ltd:
        lp = os.path.join(ltd, "W-001.md")
        open(lp, "w", encoding="utf-8").write(SAMPLE)
        check("log_lines appends and reports", log_lines(lp, ["alpha", "- beta"]) == (2, 0) and read(lp).endswith("- first\n- alpha\n- beta\n"))
        check("log_lines skips a line already present, so a re-run adds nothing", log_lines(lp, ["alpha", "- beta"]) == (0, 2) and read(lp).count("- alpha") == 1)
        check("log_lines keeps the new lines of a half-present batch", log_lines(lp, ["alpha", "gamma", "gamma"]) == (1, 2) and read(lp).endswith("- beta\n- gamma\n"))
        check("log_lines does not dedupe against text outside the build log", log_lines(lp, ["Title"]) == (1, 0))
        said = "NOTICED: src/a.ts:4 — bug — the loop drops the last row (P1)"
        log_lines(lp, [said, "NOTICED (P1): no tool could read the generated file (P1)",
                       "NOTICED-FIXED: src/a.ts:4 — 1234567890 fix(a): keep the last row",
                       "PROOF-REVIEW: PROOF-1 broken-ui — list at 390px — the button is cut off — blocking"])
        check("a line typed after a script wrote it, with another label, kind or wording, adds nothing",
              log_lines(lp, ["NOTICED: `src/a.ts:4` — latent-bug — the loop drops the last row",
                             "- NOTICED: src/a.ts:4 — bug — the loop drops the last row (implementer P1)",
                             "NOTICED (implementer): no tool could read the generated file",
                             "NOTICED-FIXED: src/a.ts:4 — 1234567 the last row stays",
                             "PROOF-REVIEW: PROOF-1 broken-ui — list at 390px — the button is cut  off. — blocking"]) == (0, 5))
        check("a different proof finding on one capture at one severity is another line",
              log_lines(lp, ["PROOF-REVIEW: PROOF-1 broken-ui — list at 390px — the header overlaps — blocking"]) == (1, 0))
        base = "NOTICED: src/b.ts:4 — bug — the loop drops the last row when the page is exactly full and"
        log_lines(lp, [base + " the cursor is null (P1)"])
        check("a range for its first line, another dash and end punctuation are the same line",
              log_lines(lp, ["NOTICED: src/b.ts:4-6 - bug - the loop drops the last row when the page is exactly full and"
                             " the cursor is null."]) == (0, 1))
        check("two findings that share their first 60 characters stay two, and one with a word less is kept",
              log_lines(lp, [base + " the cursor is stale (P1)", base + " cursor is null (P1)"]) == (2, 0))
        check("another finding, place or commit is another line",
              log_lines(lp, ["NOTICED: src/a.ts:9 — bug — the loop drops the last row (P1)",
                             "NOTICED: src/a.ts:4 — bug — two writers race on the cache (P1)",
                             "NOTICED-FIXED: src/a.ts:4 — 7654321 again",
                             "PROOF-REVIEW: PROOF-2 broken-ui — list at 390px — the footer is cut off — blocking"]) == (4, 0))
        check("two change requests at one place stay two lines, and other words are another line",
              log_lines(lp, ["NOTICED: src/a.ts:4 — bug — CR-reuse-1 one way to say it",
                             "NOTICED: src/a.ts:4 — bug — CR-reuse-2 one way to say it",
                             "NOTICED: src/a.ts:4 — follow-up — CR-reuse-1 one way to say it."]) == (2, 1))
        with contextlib.redirect_stdout(io.StringIO()):
            check("the log command accepts a line that is already there under another label",
                  run(["log", lp, "NOTICED: src/a.ts:4 — bug — the loop drops the last row (again)"]) == 0)
        procs = [subprocess.Popen([sys.executable, os.path.abspath(__file__), "log", lp, f"par {i}", "par shared"]) for i in range(12)]
        check("parallel writers all exit 0", all(p.wait() == 0 for p in procs))
        got = read(lp)
        check("parallel writers lose no line", all(f"- par {i}\n" in got for i in range(12)))
        check("parallel writers write a shared line once", got.count("- par shared\n") == 1)
        check("the dossier is still whole after the race", got.startswith("---\n") and got.count("## Build log") == 1)
        with locked(lp):
            waiting = subprocess.Popen([sys.executable, os.path.abspath(__file__), "set", lp, "status=review"], stdout=subprocess.PIPE)
            try:
                waiting.wait(timeout=1)
                waited = False
            except subprocess.TimeoutExpired:
                waited = True
            check("set waits for the lock the log writers take", waited and "status: review" not in read(lp))
        waiting.communicate()
        check("and writes once it has the lock, keeping every line", "status: review" in read(lp) and "- par shared\n" in read(lp))

    new, changes = set_fields(SAMPLE, [("status", "building"), ("pr", "https://x/1")])
    pnew, pch = set_fields(SAMPLE, [("pr", "https://github.com/o/r/pull/83")])
    check("set pr writes the canonical URL list", "\npr: [https://github.com/o/r/pull/83]\n" in pnew and pch == ["pr: null -> [https://github.com/o/r/pull/83]"])
    pnew2, _ = set_fields(pnew, [("pr", "[https://github.com/o/r/pull/83, https://github.com/o/r/pull/84]")])
    check("set pr keeps a stack list", "\npr: [https://github.com/o/r/pull/83, https://github.com/o/r/pull/84]\n" in pnew2)
    tnew, tch = set_fields(SAMPLE, [("tests_pr", "https://github.com/o/r/pull/84")])
    check("set tests_pr creates the key in the canonical form", "\ntests_pr: [https://github.com/o/r/pull/84]\n" in tnew)
    check("set tests_pr again rewrites it", "\ntests_pr: [https://github.com/o/r/pull/85]\n" in set_fields(tnew, [("tests_pr", "https://github.com/o/r/pull/85")])[0])
    check("set pr null stays null", "\npr: null\n" in set_fields(pnew, [("pr", "null")])[0])
    check("set keeps the comment", "status: building  # planned | ready" in new)
    check("set reports old and new", changes[0] == "status: ready -> building")
    check("set leaves the body alone", new.split("\n---\n", 1)[1] == SAMPLE.split("\n---\n", 1)[1])
    for bad in (("missing", "x"), ("adrs", "x"), ("anchors", "x")):
        try:
            set_fields(SAMPLE, [bad])
            check(f"set refuses {bad[0]}", False)
        except Refused:
            pass

    vsample = SAMPLE.replace("pr: null\n---", "pr: null\nvisual_review: required  # c\n---")
    new, changes = unset_fields(vsample, ["visual_review"])
    check("unset removes a scalar key and its comment", "visual_review" not in new and new.split("\n---\n", 1)[1] == vsample.split("\n---\n", 1)[1]
          and "pr: null\n---" in new and changes == ["visual_review: required -> (removed)"])
    check("unset of an absent key is a no-op", unset_fields(SAMPLE, ["visual_review"])[0] == SAMPLE)
    for bad in ("adrs", "anchors", "id", "status"):
        try:
            unset_fields(vsample, [bad])
            check(f"unset refuses {bad}", False)
        except Refused:
            pass

    new, _ = add_items(SAMPLE, [("adrs", "ADR-0001"), ("adrs", "ADR-0002"), ("anchors", "src/b.py:2")])
    check("add to inline list", "adrs: [ADR-0001, ADR-0002]" in new)
    check("add to block list", "  - src/a.py:1\n  - src/b.py:2\npr: null" in new)
    _, changes = add_items(new, [("adrs", "ADR-0001")])
    check("add is idempotent", changes == ["adrs: already holds ADR-0001"])

    out = section(SAMPLE, "Contract")
    check("section stops at the next level-2 heading", out.splitlines()[-1].endswith("text") and "## Build log" not in out)
    check("section ignores a fenced ##", "## not a heading" in out)
    check("section numbers lines", out.startswith("13\t## Contract"))
    big = SAMPLE + "\n".join(f"- line {k}" for k in range(300)) + "\n"
    capped = section(big, "Build log", 20).split("\n")
    check("section caps a long Build log to its tail and says so", len(capped) == 21 and "earlier line(s) omitted" in capped[1] and capped[-1].endswith("line 299"))
    check("section with no cap prints everything", len(section(big, "Build log").split("\n")) > 300)
    check("section caps a long other section to its head", "more line(s)" in section(big.replace("## Build log", "## Long"), "Long", 5).split("\n")[-1])

    # --- lists: remove, whole-list set, and the blocked_by guard ---
    blk = SAMPLE.replace("pr: null\n---", "pr: null\nblocked_by: [W-0001, W-0002]  # why\nrelated:\n  - a\n  - b\n---")
    bdir = tempfile.mkdtemp()
    with open(os.path.join(bdir, "W-0001.md"), "w") as fh:
        fh.write("---\nid: W-0001\nstatus: done\n---\n")
    with open(os.path.join(bdir, "W-0002.md"), "w") as fh:
        fh.write("---\nid: W-0002\nstatus: building\n---\n")

    def refused(fn, text, pairs, ctx=None) -> bool:
        try:
            fn(text, pairs, ctx) if ctx is not None else fn(text, pairs)
            return False
        except Refused:
            return True

    check("remove refuses a not-done blocker with no reason", refused(remove_items, blk, [("blocked_by", "W-0002")], {"dir": bdir}))
    check("remove refuses a blank reason", refused(remove_items, blk, [("blocked_by", "W-0002")], {"dir": bdir, "reason": "  "}))
    check("a pre-written log line no longer counts", refused(remove_items, blk + "- BLOCKER-REMOVED: W-0002 — x\n", [("blocked_by", "W-0002")], {"dir": bdir}))
    new, changes = remove_items(blk, [("blocked_by", "W-0001")], {"dir": bdir})
    check("remove takes a done blocker out with no reason", "blocked_by: [W-0002]  # why" in new and changes == ["blocked_by: - W-0001"])
    ctx = {"dir": bdir, "reason": "the dependency was wrong"}
    new, _ = remove_items(blk, [("blocked_by", "W-0002")], ctx)
    check("a reason alone justifies a not-done blocker and is queued for the record", "blocked_by: [W-0001]" in new and ctx["reasoned"] == [("W-0002", "the dependency was wrong")])
    new, changes = remove_items(blk, [("related", "a")])
    check("remove takes an item out of a block list", "related:\n  - b\n---" in new and "  - a" not in new)
    _, changes = remove_items(blk, [("blocked_by", "W-0099")])
    check("remove of an item not held changes nothing", changes == ["blocked_by: does not hold W-0099"])
    check("remove refuses a scalar", refused(remove_items, blk, [("pr", "x")]))

    check("set list refuses to drop a not-done blocker with no reason", refused(set_fields, blk, [("blocked_by", "[W-0001]")], {"dir": bdir}))
    check("set list refuses an emptied list while one blocker is not done", refused(set_fields, blk, [("blocked_by", "[]")], {"dir": bdir}))
    new, _ = set_fields(blk, [("blocked_by", "[]")], {"dir": bdir, "reason": "both obsolete"})
    check("set list empties the blockers with a reason", "blocked_by: []  # why" in new)
    new, _ = set_fields(blk, [("blocked_by", "[W-0002]")], {"dir": bdir})
    check("set list may drop a done blocker unasked", "blocked_by: [W-0002]  # why" in new)
    new, changes = set_fields(blk, [("hooks", "none"), ("contract_commit", "abc1234")])
    check("set creates the build-record keys", "hooks: none" in new and "contract_commit: abc1234" in new)
    new, _ = set_fields(blk, [("parent", "ENG-700"), ("blocks", "[ENG-784, W-009]")])
    check("set creates parent and blocks (tracker relations)", "parent: ENG-700" in new and "blocks: [ENG-784, W-009]" in new)
    for bad in ([("parent", "not a key")], [("parent", "[ENG-1]")], [("blocks", "ENG-784")], [("blocks", "[ENG-784, x y]")]):
        try:
            set_fields(blk, bad)
            check(f"set refuses a malformed relation {bad[0]}", False)
        except Refused:
            check(f"set refuses a malformed relation {bad[0]}", True)
    new, _ = set_fields(new, [("parent", "null"), ("blocks", "[]")])
    check("set changes an existing parent and blocks", "parent: null" in new and "blocks: []" in new)
    new, _ = set_fields(blk, [("visual_review", "required")])
    check("set creates visual_review (Phase 3 switches the visual-review gate on)", "visual_review: required" in new)
    new, _ = set_fields(blk, [("delivery", "kanban")])
    check("set creates delivery (classify_delivery.py --write)", "delivery: kanban" in new)
    check("set still never invents other keys", refused(set_fields, blk, [("invented", "x")]))
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "dossiers"))
        dp = os.path.join(td, "dossiers", "W-0002.md")
        with open(dp, "w") as fh:
            fh.write(SAMPLE.replace("id: W-001", "id: W-0002").replace("pr: null\n---", "pr: null\nblocked_by: [W-0009]\n---") + "\n## Build log\n")
        rc = run(["remove", dp, "blocked_by=W-0009"])
        rc2 = run(["remove", dp, "blocked_by=W-0009", "--reason", "obsolete"])
        with open(os.path.join(td, "blocker-removals", "W-0002.yaml")) as fh:
            rec = json.load(fh)
        with open(dp) as fh:
            written = fh.read()
        check("the CLI refuses without a reason and records one given on the same call",
              rc == 1 and rc2 == 0 and rec["removals"] == [{"blocker": "W-0009", "reason": "obsolete"}]
              and "- BLOCKER-REMOVED: W-0009 — obsolete" in written and "blocked_by: []" in written)
    new, _ = set_fields(blk, [("blocked_by", "[W-0001, W-0002, W-0003]")])
    check("set list may add a blocker", "blocked_by: [W-0001, W-0002, W-0003]  # why" in new)
    new, changes = set_fields(blk, [("related", "[x, y]")])
    check("set list turns a block list into the inline form", "related: [x, y]\n---" in new and "  - a" not in new and changes == ["related: [a, b] -> [x, y]"])
    check("set list refuses a scalar key", refused(set_fields, blk, [("pr", "[a]")]))
    check("set list refuses an unclosed list", refused(set_fields, blk, [("related", "[a")]))
    check("a plain set on a list key is still refused", refused(set_fields, blk, [("related", "x")]))

    # --- replace-section ---
    new, note = replace_section(SAMPLE, "Contract", "new contract line\n\n### Sub\n\nmore\n")
    check("replace-section keeps the heading and writes the body", "## Contract\n\nnew contract line\n\n### Sub\n\nmore\n\n## Build log" in new)
    check("replace-section drops the old body, fence and sub-sections", "def f()" not in new and "### Detail" not in new)
    check("replace-section leaves the Build log and the front matter alone", new.endswith("## Build log\n\n- first\n") and new.startswith("---\nid: W-001"))
    new, _ = replace_section(SAMPLE, "Detail", "only this")
    check("replace-section on a level-3 section stops at the next heading", "### Detail\n\nonly this\n\n## Build log" in new and "```python" in new)
    check("replace-section refuses ## Build log", refused(lambda t, a: replace_section(t, a[0], "x"), SAMPLE, ["Build log"]))
    check("replace-section refuses a section that contains the Build log", refused(lambda t, a: replace_section(t, a[0], "x"), SAMPLE, ["Title"]))
    check("replace-section refuses a body that adds a section", refused(lambda t, a: replace_section(t, a[0], "x\n## Extra\n"), SAMPLE, ["Contract"]))
    check("replace-section refuses an unknown heading", refused(lambda t, a: replace_section(t, a[0], "x"), SAMPLE, ["Nope"]))
    new, _ = replace_section(SAMPLE, "Contract", "see\n```\n## fenced is fine\n```\n")
    check("replace-section allows a fenced heading in the body", "## fenced is fine" in new)

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "W-001-x.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(SAMPLE)
        rc = run(["log", path, "on disk"])
        check("run log writes the file", rc == 0 and read(path).endswith("- on disk\n"))
        rc = run(["set", path, "status=review"])
        check("run set writes the file", rc == 0 and "status: review" in read(path))
        before = read(path)
        rc = run(["set", path, "nope=1"])
        check("a refusal leaves the file untouched", rc == 1 and read(path) == before)
        body_file = os.path.join(tmp, "body.md")
        with open(body_file, "w", encoding="utf-8") as fh:
            fh.write("from a file\n")
        rc = run(["replace-section", path, "Contract", "--from-file", body_file])
        check("run replace-section writes the file", rc == 0 and "## Contract\n\nfrom a file\n\n## Build log" in read(path))
        before = read(path)
        rc = run(["replace-section", path, "Build log", "--from-file", body_file])
        check("`replace` is `replace-section`",
              run(["replace", path, "Contract", "--from-file", os.path.join(tmp, "absent.md")])
              == run(["replace-section", path, "Contract", "--from-file", os.path.join(tmp, "absent.md")]))
        check("run replace-section refuses the Build log, file untouched", rc == 1 and read(path) == before)
        rc = run(["replace-section", path, "Contract", "--from-file", os.path.join(tmp, "absent.md")])
        check("run replace-section with an unreadable file is unusable input", rc == 2)
        rc = run(["remove", path, "adrs=none"])
        check("run remove of an absent item exits 0", rc == 0)

        # --- #154: every write is read back; a lost one exits nonzero ---
        ro_dir = os.path.join(tmp, "readonly")
        os.makedirs(ro_dir)
        ro = os.path.join(ro_dir, "W-001-x.md")
        with open(ro, "w", encoding="utf-8") as fh:
            fh.write(SAMPLE)
        os.chmod(ro_dir, 0o555)  # write() replaces atomically (temp + rename), so a read-only FILE is bypassed by design; a read-only directory is the forced failure
        try:
            rc = run(["log", ro, "- a read-only batch"])
            forced = rc != 0
        finally:
            os.chmod(ro_dir, 0o755)
        check("a forced-failure append (a directory the writer cannot write) exits nonzero and names it", forced)
        check("the failed append left the file untouched", read(ro) == SAMPLE)
        real_write = globals()["write"]
        try:
            globals()["write"] = lambda p, t: real_write(p, t[: max(len(t) // 2, 1)])  # a write that lands half
            try:
                run(["log", path, "- half a write"])
                mismatch = False
            except SystemExit as err:
                mismatch = err.code == 1
        finally:
            globals()["write"] = real_write
        check("a silently-lost write is refused, never passed quietly", mismatch)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(SAMPLE)
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run(["log", path, "- counted"])
        check("a successful append prints the count it added",
              rc == 0 and "appended 1 line(s)" in buf.getvalue() and read(path).endswith("- counted\n"))

    import contextlib, io
    # sync-contract: rebuilt from the file, verified by whole-member equality.
    PY = ('"""mod doc."""\n\nA = 1\nB = 2\nC = 3\nD = 4\n\n\n'
          'def f(x):\n    """Return x."""\n    return x\n\n\n'
          'class K:\n    """A K."""\n\n    def m(self):\n        """Do m."""\n        return 1\n')
    RS = ('/// Max.\npub const MAX: u32 = 3;\n\n/// Run it.\npub fn run(a: u32) -> u32 {\n    a + 1\n}\n')
    CS = ('namespace Demo\n{\n    /// <summary>A shape.</summary>\n    public class Shape\n    {\n'
          '        /// <summary>Area.</summary>\n        public double Area(int w)\n        {\n            return w;\n        }\n\n'
          '        /// <summary>Area by h.</summary>\n        public double Area(int w, int h) => w * h;\n\n'
          '        /// <summary>Nested.</summary>\n        public struct Inner\n        {\n            public int V;\n        }\n    }\n\n'
          '    /// <summary>A point.</summary>\n    public record Point(int X, int Y);\n}\n')
    TS = ('import { x } from "./x"\n\n/** The retry limit. */\nexport const MAX_RETRIES = 3\n\n'
          '/**\n * Flushes the queue.\n * @invariant never drops an item\n */\n'
          'export async function flush(q: Queue): Promise<number> {\n  return q.size\n}\n\n'
          'export const double = (n: number): number => n * 2\n\n'
          '/** A queue. */\nexport interface Queue {\n  size: number\n}\n\n'
          'export class Worker {\n  /** How many ran. */\n  private count = 0\n'
          '  /** Runs one job. */\n  async run(job: Job): Promise<void> {\n    this.count += 1\n  }\n}\n')
    DOS = ("## Contract\n\n### Definitions\n\n- **t** — x\n\n### `src/m.py`\n\n```python\nstale\n```\n\n"
           "### src/lib.rs\n\n```rust\nstale\n```\n\n### src/Shape.cs\n\n```csharp\nstale\n```\n\n"
           "### src/flush.ts\n\n```ts\nstale\n```\n\n## Build log\n\n- first\n")
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "src"))
        for name, body in (("m.py", PY), ("lib.rs", RS), ("Shape.cs", CS), ("flush.ts", TS)):
            with open(os.path.join(td, "src", name), "w", encoding="utf-8") as fh:
                fh.write(body)
        new, notes, problems = sync_contract(DOS, td)
        check("SOURCE_EXTS covers every extension code_nav parses as TypeScript",
              set(_nav().TS_EXTS) <= set(SOURCE_EXTS))
        check("sync-contract rebuilds all four blocks and verifies clean",
              notes == ["rebuilt `src/m.py`", "rebuilt `src/lib.rs`", "rebuilt `src/Shape.cs`", "rebuilt `src/flush.ts`"]
              and problems == [])
        check("sync-contract: a TypeScript block keeps docs and signatures, drops bodies and imports",
              "export async function flush(q: Queue): Promise<number> { … }" in new and "@invariant never drops" in new
              and "export const double = (n: number): number => …" in new and "async run(job: Job): Promise<void> { … }" in new
              and "this.count += 1" not in new and 'import { x }' not in new)
        ts_block = new.split("### src/flush.ts\n\n```ts\n", 1)[1].split("```", 1)[0]
        cut = ts_block.replace("  async run(job: Job): Promise<void> { … }\n", "")
        check("verify: a TypeScript member missing from the block is reported",
              any("Worker.run" in b for b in verify_block("src/flush.ts", cut, TS)))
        try:
            sync_contract(DOS.replace("- first\n", "- first\n- MERGE P1 merged at abc1234\n"), td)
            check("sync-contract refuses after a MERGE line (#535)", False)
        except Refused as err:
            check("sync-contract refuses after a MERGE line (#535)",
                  "rf_contract_drift.py" in str(err) and "member by hand" in str(err))
        MIXED = ("## Contract\n\n### New: `src/lib.rs`\n\n```rust\nstale\n```\n\n"
                 "### Changed: `src/Existing.cs`\n\nThe `Run` method now takes a token.\n\n## Build log\n\n- x\n")
        mnew, mnotes, mprob = sync_contract(MIXED, td)
        check("sync-contract: `### New: `path`` takes the path, `### Changed: `path`` prose is left as written",
              mnotes == ["rebuilt `src/lib.rs`"] and mprob == [] and "pub fn run(a: u32) -> u32 { … }" in mnew
              and "### Changed: `src/Existing.cs`\n\nThe `Run` method now takes a token.\n" in mnew)
        check("sync rebuilds a C# block: overloads, nested type, record; bodies dropped",
              "public double Area(int w) { … }" in new and "public double Area(int w, int h) => …;" in new
              and "public struct Inner {\n            public int V;\n        }" in new and "public record Point(int X, int Y);" in new
              and "/// <summary>Area.</summary>" in new and "return w;" not in new)
        cs_block = new.split("```csharp\n")[1].split("```")[0]
        check("a truncated C# doc comment is a MISMATCH", any(q.startswith("MISMATCH") for q in
              verify_block("Shape.cs", cs_block.replace("A point.", "A"), CS)))
        check("a dropped C# overload is MISSING", any(q.startswith("MISSING") and "Area(int, int)" in q for q in
              verify_block("Shape.cs", cs_block.replace("        public double Area(int w, int h) => …;\n", ""), CS)))
        check("sync keeps all four consecutive constants",
              "A = 1\nB = 2\nC = 3\nD = 4" in new and "pub const MAX: u32 = 3;" in new)
        check("sync drops bodies, keeps docstrings", "return x" not in new and '"""Return x."""' in new and "a + 1" not in new)
        check("sync leaves Definitions and Build log alone", "- **t** — x" in new and new.endswith("- first\n"))
        _, again, p2 = sync_contract(new, td)
        check("sync is idempotent", p2 == [] and sync_contract(new, td)[0] == new)
        trunc = new.replace("A = 1\nB = 2\nC = 3\nD = 4", "A = 1")
        probs = verify_block("m.py", trunc.split("```python\n")[1].split("```")[0], PY)
        check("a truncated constant chunk fails verification (substring would pass)",
              "A = 1" in PY and any("const B" in q and q.startswith("MISSING") for q in probs))
        cut = new.replace("Return x.", "Return")
        check("a truncated docstring is a MISMATCH", any(q.startswith("MISMATCH  def f") for q in
              verify_block("m.py", cut.split("```python\n")[1].split("```")[0], PY)))
        path = os.path.join(td, "d.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(DOS)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run(["sync-contract", path, "--root", td])
        check("CLI sync-contract writes the blocks and exits 0", rc == 0 and "pub fn run(a: u32) -> u32 { … }" in read(path))
        with open(os.path.join(td, "src", "m.py"), "a", encoding="utf-8") as fh:
            fh.write("\n\ndef g():\n    return 2\n")
        with open(os.path.join(td, "src", "lib.txt"), "w", encoding="utf-8") as fh:
            fh.write("x")
        errbuf = io.StringIO()
        with contextlib.redirect_stderr(errbuf), contextlib.redirect_stdout(io.StringIO()):
            rc2 = run(["sync-contract", path, "--root", td])
        check("a later-added member is picked up on re-sync", rc2 == 0 and "def g():" in read(path))
        bad = new.replace("### src/lib.rs", "### src/lib.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(bad)
        with contextlib.redirect_stderr(errbuf), contextlib.redirect_stdout(io.StringIO()):
            rc3 = run(["sync-contract", path, "--root", td])
        check("a non-source block with no `verbatim` heading is left as written (exit 0, #590)", rc3 == 0 and "### src/lib.txt\n\n```rust\n/// Max." in read(path) and read(path) != bad)

    # #590: a block with module docs, an item-level macro, a free `//` run and a SQL sibling round-trips byte-identical.
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "src"))
        RS4 = ("//! Module doc.\n//! Second line.\n\nuse std::fmt;\n\ndefine_text_enum! {\n    pub enum Kind { A, B }\n}\n\n"
               "// Free note.\n// Second note.\n\n// Touching the impl.\n/// The impl.\nimpl K {\n    /// Go.\n    pub fn go(&self) {\n        a();\n    }\n}\n")
        SQL = "CREATE TABLE t (id int);\nCREATE INDEX i ON t (id);\n"
        open(os.path.join(td, "src", "s.rs"), "w", encoding="utf-8").write(RS4)
        open(os.path.join(td, "src", "m.sql"), "w", encoding="utf-8").write(SQL)
        open(os.path.join(td, "src", "c.toml"), "w", encoding="utf-8").write("a = 1\n")
        D4 = ("## Contract\n\n### `src/s.rs`\n\n```rust\nstale\n```\n\n### `src/m.sql` — the file verbatim\n\n```sql\nstale\n```\n\n"
              "### `src/c.toml` — hand-written\n\n```toml\nkept = 1\n```\n\n## Build log\n\n- x\n")
        n1, notes1, p1 = sync_contract(D4, td)
        want_rs = ("//! Module doc.\n//! Second line.\n\ndefine_text_enum! {\n    pub enum Kind { A, B }\n}\n\n"
                   "// Free note.\n// Second note.\n\n// Touching the impl.\n/// The impl.\nimpl K {\n    /// Go.\n    pub fn go(&self) { … }\n}")
        check("sync keeps module docs, a macro, a free `//` run and the run touching an impl", want_rs in n1 and p1 == [])
        check("sync copies a `the file verbatim` block and leaves another non-source block alone",
              "```sql\nCREATE TABLE t (id int);\nCREATE INDEX i ON t (id);\n```" in n1 and "```toml\nkept = 1\n```" in n1
              and any("verbatim" in x for x in notes1) and any("as written" in x for x in notes1))
        n2, _, p2 = sync_contract(n1, td)
        check("an unchanged file round-trips byte-identical, SQL sibling included", n2 == n1 and p2 == [])
        cut = n1.replace("define_text_enum! {\n    pub enum Kind { A, B }\n}", "define_text_enum! {\n    pub enum Kind { A }\n}")
        check("a macro cut short is a MISMATCH", any("MISMATCH" in q and "macro" in q for q in
              verify_block("s.rs", cut.split("```rust\n")[1].split("```")[0], RS4)))
        # the same under a baseline: the module doc and a macro the block names survive
        g = lambda *x: subprocess.run(["git", "-C", td, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *x], capture_output=True, text=True)
        g("init", "-q"); g("add", "-A"); g("commit", "-q", "-m", "base")
        sha4 = g("rev-parse", "HEAD").stdout.strip()
        SB = n1.replace("## Contract", f"---\nid: W-1\nbaseline_commit: {sha4}\n---\n\n## Contract", 1)
        sb1 = sync_contract(SB.replace(want_rs, "define_text_enum! {\n    pub enum Kind { A, B }\n}\n\nimpl K {\n    pub fn go(&self) { … }\n}"), td)[0]
        check("scoped sync keeps the module doc and the named macro, with an unchanged file", "//! Module doc.\n//! Second line." in sb1
              and "pub enum Kind { A, B }" in sb1 and "```sql\nCREATE TABLE t" in sb1)
        check("scoped sync is idempotent over those shapes", sync_contract(sb1, td)[0] == sb1)

    # sync-contract under a baseline: named + changed only, nothing a reader needs lost.
    with tempfile.TemporaryDirectory() as td:
        g = lambda *x: subprocess.run(["git", "-C", td, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *x], capture_output=True, text=True)
        g("init", "-q")
        os.makedirs(os.path.join(td, "src"))
        lib = os.path.join(td, "src", "lib.rs")
        BASE = ("/// Old pub.\npub fn untouched() -> u8 {\n    1\n}\n\n/// Named.\npub fn named() -> u8 {\n    2\n}\n\n"
                "/// Will change.\npub fn changes() -> u8 {\n    3\n}\n\nimpl K {\n    /// Old method.\n    pub fn old(&self) {\n        a();\n    }\n"
                "    /// Second.\n    pub fn second(&self) {\n        b();\n    }\n}\n")
        open(lib, "w", encoding="utf-8").write(BASE)
        g("add", "-A"); g("commit", "-q", "-m", "base")
        sha = g("rev-parse", "HEAD").stdout.strip()
        NOW = BASE.replace("/// Will change.\npub fn changes() -> u8", "/// Will change.\npub fn changes(a: u8) -> u8") \
            .replace("    /// Second.", "    /// Added.\n    pub fn added(&self) {\n        c();\n    }\n    /// Second.") \
            + "\n#[cfg(test)]\nmod tests {\n    fn t() {\n        x();\n    }\n}\n"
        open(lib, "w", encoding="utf-8").write(NOW)
        SD = (f"---\nid: W-1\nbaseline_commit: {sha}\n---\n\n## Contract\n\n### `src/lib.rs` — one\n\n```rust\n/// Named.\npub fn named() -> u8 {{ … }}\n```\n\n"
              "### `src/lib.rs` — two\n\n```rust\nimpl K {\n    /// Second.\n    pub fn second(&self) { … }\n}\n```\n\n## Build log\n\n- x\n")
        new, notes, probs = sync_contract(SD, td)
        one = new.split("— one")[1].split("### ")[0]; two = new.split("— two")[1].split("## Build")[0]
        check("scoped sync: a member no block names and nothing changed is left out", "untouched" not in new and "pub fn old" not in new)
        check("scoped sync: a named member stays, in its own block", "pub fn named" in one and "pub fn second" in two and "pub fn second" not in one)
        check("scoped sync: a changed or new member joins the first block of its path, once", "changes(a: u8)" in one and "pub fn added" in one and new.count("pub fn added") == 1 and "changes" not in two)
        cited = SD.replace("## Build log", "## Work packages\n\n- WP-1: calls `untouched`\n\n## Build log")
        check("scoped sync: an unchanged member the dossier's work packages mention joins", "pub fn untouched" in sync_contract(cited, td)[0])
        check("scoped sync: a method keeps its impl; bodies and test modules never appear", "impl K {" in two and "a();" not in new and "cfg(test)" not in new and "x();" not in new)
        check("scoped sync verifies clean and is idempotent", probs == [] and sync_contract(new, td)[0] == new)
        cut = new.replace("/// Named.", "/// Nam")
        check("scoped sync: a stale doc comment in a block is rebuilt from the file", sync_contract(cut, td)[0] == new)
        gone = SD.replace("pub fn named() -> u8 { … }", "pub fn renamed() -> u8 { … }")
        n2 = sync_contract(gone, td)[1]
        check("scoped sync: a named member gone from the file is reported", any("renamed" in x for x in n2))
        whole = SD.replace(sha, "0" * 40)
        n3, notes3, _ = sync_contract(whole, td)
        check("scoped sync: a baseline not in the repository keeps every member, and says so", "pub fn untouched" in n3 and "not in" in notes3[0])
        fresh = os.path.join(td, "src", "new.rs")
        open(fresh, "w", encoding="utf-8").write("/// New.\npub fn brand_new() {\n    y();\n}\n")
        n4 = sync_contract(SD.replace("### `src/lib.rs` — two", "### `src/new.rs` — two").replace("impl K {\n    /// Second.\n    pub fn second(&self) { … }\n}", "stale"), td)[0]
        check("scoped sync: a file new since the baseline is whole", "pub fn brand_new() { … }" in n4)

    # Redirect guard: a write aimed at the main checkout's dossier lands in the run's worktree.
    with tempfile.TemporaryDirectory() as rt:
        rt = os.path.realpath(rt)
        main = os.path.join(rt, "app")
        os.makedirs(os.path.join(main, ".discovery", "dossiers"))

        def gx(cwd: str, *a: str) -> None:
            subprocess.run(["git", "-C", cwd, *a], capture_output=True, check=True)

        for a in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            gx(main, *a)
        rel = os.path.join(".discovery", "dossiers", "W-132-x.md")
        open(os.path.join(main, rel), "w", encoding="utf-8").write(SAMPLE.replace("W-001", "W-132"))
        gx(main, "add", "."); gx(main, "commit", "-qm", "i")
        mp = os.path.join(main, rel)
        saved_env = os.environ.pop("ASD_DOSSIER_REDIRECT", None)
        notes = os.path.join(main, ".discovery", "notes", "W-132-x.md")
        def status() -> str:
            return subprocess.run(["git", "-C", main, "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        check("redirect: no worktree and no open branch, a write goes to the notes file, never the main copy",
              redirect_path(mp) == notes and os.path.isfile(notes) and status() == "")
        untracked = os.path.join(main, ".discovery", "dossiers", "W-140-new.md")
        open(untracked, "w", encoding="utf-8").write(SAMPLE.replace("W-001", "W-140"))
        check("redirect: an untracked dossier (uncommitted mode, a fresh /plan) is written where it is",
              redirect_path(untracked) == untracked)
        os.remove(untracked)
        wt13 = os.path.join(rt, "app-W-13")
        gx(main, "worktree", "add", "-q", "-b", "w13", wt13)
        check("redirect: a worktree whose name only prefixes the ID (W-13 vs W-132) is not taken", redirect_path(mp) == notes)
        n, _ = log_lines(mp, ["- SUITE: ci run 1 on abc — 0 failed / 3 passed"])
        rc = run(["set", mp, "status=done"])
        seen = read_overlaid(mp)
        check("notes: a log line and a status change land in the notes; the main copy and git status stay clean",
              n == 1 and rc == 0 and "SUITE: ci run 1" in read(notes) and "status: done" in read(notes)
              and "SUITE" not in read(mp) and "status: ready" in read(mp) and status() == "")
        check("notes: readers see the dossier with its notes laid over it",
              "status: done" in seen and "status: ready" not in seen and seen.rstrip().endswith("0 failed / 3 passed")
              and "anchors:" in seen)
        check("notes: a line the main copy already has is not added again", log_lines(mp, ["- start"])[0] == 0
              if "- start" in read(mp) else log_lines(mp, ["- SUITE: ci run 1 on abc — 0 failed / 3 passed"])[0] == 0)
        check("notes: replace-section has no branch to land on and is refused",
              run(["replace-section", mp, "Contract", "--from-file", mp]) == 1 and "status: ready" in read(mp))
        tgt = os.path.join(rt, "target.md")
        open(tgt, "w", encoding="utf-8").write(read(mp))
        rc = run(["flush-notes", mp, "--into", tgt])
        check("flush-notes: the notes land in the copy that will be committed, then go",
              rc == 0 and "status: done" in read(tgt) and "0 failed / 3 passed" in read(tgt) and not os.path.exists(notes))
        origin = os.path.join(rt, "origin.git")
        gx(rt, "init", "-q", "--bare", origin)
        gx(main, "remote", "add", "origin", origin)
        gx(main, "push", "-q", "origin", "main:development")
        gx(main, "checkout", "-q", "-b", "feat/W-132-x")
        open(os.path.join(main, "f.txt"), "w").write("x")
        gx(main, "add", "f.txt"); gx(main, "commit", "-qm", "build")
        gx(main, "push", "-q", "origin", "feat/W-132-x")
        gx(main, "checkout", "-q", "main")
        gx(main, "fetch", "-q", "origin")
        try:
            redirect_path(mp)
            gone = ""
        except WorktreeGone as err:
            gone = str(err)
        check("worktree gone: an open branch named for the dossier refuses with the recreate command",
              "WORKTREE GONE" in gone and "feat/W-132-x" in gone and "worktree add" in gone and "app-W-132" in gone)
        check("worktree gone: the CLI exits 3 and a script's --log says so without raising",
              run(["log", mp, "x"]) == 3 and "WORKTREE GONE" in log_or_say(mp, ["x"]) and "x\n" not in read(mp)[-3:])
        gx(main, "push", "-q", "origin", "feat/W-132-x:development")
        gx(main, "fetch", "-q", "origin")
        check("worktree gone: a branch merged into development is no longer open", redirect_path(mp) == notes)
        log_lines(mp, ["- NOTED: before the worktree"])
        wt = os.path.join(rt, "app-W-132")
        gx(main, "worktree", "add", "-q", "-b", "w132", wt)
        want = os.path.join(wt, rel)
        check("redirect: main path -> the worktree holding that ID", redirect_path(mp) == want)
        check("redirect: notes written before the worktree existed are flushed into it, then go",
              "NOTED: before the worktree" in read(want) and not os.path.exists(notes))
        open(notes, "w", encoding="utf-8").write("---\nid: W-132\nstatus: done\n---\n\n## Build log\n- MERGED: x\n")
        stray = os.path.join(main, ".discovery", "notes", "W-999-gone.md")
        open(stray, "w", encoding="utf-8").write("---\nid: W-999\n---\n")
        check("flush-notes --all: the main checkout itself is refused", run(["flush-notes", "--all", main]) == 1)
        rc = run(["flush-notes", "--all", wt])
        check("flush-notes --all: every note the worktree holds a dossier for lands there; the rest stay",
              rc == 0 and "MERGED: x" in read(want) and "status: done" in read(want) and not os.path.exists(notes)
              and os.path.exists(stray))
        os.remove(stray)
        check("redirect: a path already in the worktree is unchanged", redirect_path(want) == want)
        n, _ = log_lines(mp, ["- QUESTION: q"])
        check("redirect: a log line lands in the worktree copy, the main copy stays clean",
              n == 1 and "QUESTION: q" in read(want) and "QUESTION" not in read(mp) and status() == "")
        os.environ["ASD_DOSSIER_REDIRECT"] = "0"
        check("redirect: ASD_DOSSIER_REDIRECT=0 turns it off", redirect_path(mp) == mp)
        os.environ.pop("ASD_DOSSIER_REDIRECT")
        if saved_env is not None:
            os.environ["ASD_DOSSIER_REDIRECT"] = saved_env

    # LRN-0137: commit a tracked dossier on its own branch, never on the shared checkout's.
    with tempfile.TemporaryDirectory() as tmp:
        def g(*a: str) -> str:
            return subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                  capture_output=True, text=True).stdout.strip()
        g("init", "-q", "-b", "development")
        doc = os.path.join(tmp, "W-1-x.md")
        with open(doc, "w") as fh:
            fh.write(SAMPLE)
        g("add", "."), g("commit", "-q", "-m", "init")
        os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        check("commit: nothing to commit is a no-op", commit_dossier(doc) == (0, "dossier already committed"))
        with open(doc, "a") as fh:
            fh.write("- second\n")
        rc, line = commit_dossier(doc)
        check("commit: an edit on a default branch is refused and names LRN-0137", rc == 1 and "LRN-0137" in line)
        g("checkout", "-q", "-b", "feat/run")
        rc, line = commit_dossier(doc)
        check("commit: an edit on the run's branch is committed", rc == 0 and "committed" in line
              and g("status", "--porcelain") == "" and g("log", "-1", "--format=%s").startswith("docs: dossier W-1-x"))
        loose = os.path.join(tmp, "W-2-y.md")
        with open(loose, "w") as fh:
            fh.write(SAMPLE)
        check("commit: an untracked dossier is a no-op", commit_dossier(loose)[0] == 0 and "not tracked" in commit_dossier(loose)[1])

    cb = ["## Contract", "### New: `a/(g)/[p]/x.ts`", "```ts", "export const a = 1", "```", "### New: `fx/d.json`", "A fixture.",
          "### Changed: a/(g)/[p]/y.ts (note)", "Prose.", "## Next"]
    sk: list[tuple[str, str]] = []
    check("contract_blocks (#837): SKIPPED collects a section with no code block instead of refusing",
          contract_blocks(cb, skipped=sk) == [("a/(g)/[p]/x.ts", 3, 4)]
          and sk == [("New: `fx/d.json`", "fx/d.json"), ("Changed: a/(g)/[p]/y.ts (note)", "a/(g)/[p]/y.ts")])
    try:
        contract_blocks(cb)
        check("contract_blocks: a New section with no code block is still refused without SKIPPED", False)
    except Refused:
        pass

    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
