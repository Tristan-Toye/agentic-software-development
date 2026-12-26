#!/usr/bin/env python3
"""Verify a returned subagent mechanically, in one call, in at most 20 lines.

Every time an implementer or a test author returned, the orchestrator typed the
same compound command by hand — `git_state.py <worktree> --base <fork>`, `git
show --stat <sha>`, `rg -c 'unimplemented!' <file>`, a `shasum` of the contract
to prove the hash stable, `test -f` on paths the author must not have written,
then one build-log line "P2 (ses_x) RETURNED: <sha>
on -p2, db.rs +20/-2 only, 0 unimplemented left, hash stable, tree exact". The
recorded runs did this 60 times. Each piece already exists as a tool; this script is the fixed bundle of
them, so a return costs one step instead of three to five. It never reads the
agent's own report — every verdict comes from git and the files on disk —
with one exception, `--report`, below: it reads the report only for claims the
agent's tool list makes impossible.

# Usage

    verify_return.py --root X --branch B --base SHA
        [--owned p1,p2] [--census-paths p1,p2] [--shared-tree p1,p2]
        [--staged-copy REL=STAGED[,...] [--staged-allow N]]
        [--contract-hash H [--contract-files f1,f2]]
        [--payload FILE --payload-sha256 H]
        [--file-gates FILE [--file-gate NAMES]] [--facts] [--log DOSSIER --agent ID] [--print-line --agent ID]
        [--report FILE --kind KIND [--host claude] [--mode build|fix]] [--uncommitted]
        [--preexisting FILE] [--orchestrator-paths p1,p2] [--optional-ok MEMBER=RULING]
        [--guard-root DIR --guard-head SHA [--guard-branch B]]
    verify_return.py --root DIR --snapshot FILE
    verify_return.py --selftest

`--root` is the worktree the agent worked in; `--branch` the branch it was told
to commit on; `--base` the sha that worktree forked from.

`--guard-root DIR --guard-head SHA [--guard-branch B]` (#799) is the base-worktree guard.
`DIR` is a worktree the agent only reads (the base worktree `X` under a review lens or a
wave); `SHA` and `B` are its HEAD and branch recorded at the launch. When `DIR` now sits on
another commit or branch, the return is flagged `base-moved`: the agent read a tree that moved
under it, so its return may be partial. Never move that checkout while an agent runs; a
capture of another commit uses a throwaway worktree.

`--census-paths p1,p2` (#392) judges a census-edit author (a `CENSUS` payload: the
Phase 3 rows on existing test files). The census paths are the agent's `--owned`
(when `--owned` is not given), so an edit anywhere else is `TOUCHED_BEYOND`; each
must already exist at `--base` (a census row names an existing file) and be changed
in place: a census path whose base content was almost wholly deleted and re-added
is flagged `whole-file-rewrite`, and a census path that is new, or gone, at HEAD is
flagged `census-path`.

`--staged-copy REL=STAGED[,...]` (LRN-0174) judges a blind author's whole-file rewrite of an
existing test script BEFORE any behaviour run: the file at `REL` (relative to `--root`) is
compared with the staged copy `STAGED` the author was handed, line by line as a multiset. A staged
line missing from the returned file beyond the `--staged-allow N` the payload sanctioned (default
0) is flagged `staged-delta` with the first lost lines: re-emission corrupted preserved bytes
(heredoc fixtures, indent, brackets) that a green suite cannot see and that no commit diff shows
while the author's tree is uncommitted. Additions are never a finding.

`OPTIONAL-INPUT` (#868): a new commit that relaxes an input of a member the dossier's CONTRACT names to
optional is flagged `optional-input` with `file:line member`: an added `?:` or `b?` parameter, a parameter
gaining a default (`= ...`), a zod `.optional()` / `.default(` / `.nullish()`, or a Python parameter gaining a
default / `Optional[...]` / `| None`. The members come from the dossier (`--dossier-id`, else the same lookup
as contract_surface.py); a function outside the contract is never judged, and a shape the same hunk removed
elsewhere is a move. `--optional-ok MEMBER=RULING` (repeatable) waives one member and prints the ruling; it
must cite the repository rule that allows the optional input (AGENTS.md: "only library inputs may be
optional"), otherwise the census of callers is done instead.

`--uncommitted` is for an agent that writes files and never commits
(`document-drafter`: `--owned` is its `TARGET_PATHS`). Files it wrote under
`--owned` are the expected result, so they raise no `dirty` flag and the missing
commit raises no `no-commits` flag; a path outside `--owned` is still
`TOUCHED_BEYOND`, and an owned path that is absent is flagged `missing-owned`.

`--snapshot FILE` records the tree's dirty paths with content hashes and exits;
the orchestrator takes it just before launching the agent and passes it back as
`--preexisting FILE`: a path dirty at launch whose content is unchanged is not
the agent's, so it raises neither `touched-beyond` nor `dirty`. A path the
orchestrator itself keeps writing while the agent runs (the live dossier, an ADR
being amended) is named in `--orchestrator-paths` and excluded outright. Either
way a path under `--owned` is always judged, and a path the agent changed again
after the snapshot (the hash differs) is still the agent's.

What it prints (one line each unless noted) — the `verdict:` line (and
`RETURNED-LINE:`, when asked for) first, so a reader that loses the tail to
truncation still has the verdict, then the detail:

- `verdict: clean` or `verdict: FLAGGED <flags>`;

- the worktree's state, from `git_state.py`: branch, HEAD, ahead/behind of the
  base, in-progress operation, status counts;
- `BRANCH` when HEAD is not on `--branch`;
- the new commits (`BASE..HEAD`, up to 4 shown) and the per-file `+added/-deleted`
  of their combined diff (up to 5 files); `NO NEW COMMITS` when there are none;
- `TOUCHED_BEYOND`: every file the commits or the working tree changed that is
  not under `--owned` (a comma list of files, directories, or globs; absolute
  paths inside the root are accepted) — `none` when all are owned. Paths under
  `--shared-tree` (the sibling authors' OWNED_PATHS in the same worktree) are
  excluded: a concurrent author's files are judged by that author's own
  verification, never this one's, and its dirty-tree flag likewise counts only
  its own paths;
- `STUBS_LEFT`: the number of stub bodies left in the owned source files (comment
  lines skipped): `unimplemented!(` / `todo!(` in Rust, `throw new Error("not
  implemented…` in TypeScript and JavaScript, `throw new NotImplementedException(`
  in C#, and the placeholder of the repository's `.agentic/stubs.json`. A test file
  outside Rust is not counted. An implementer's answer is 0;
- the contract hash: with `--payload`, sha256 of the CONTRACT block extracted
  from that payload — payload_hash.py's canonical recipe, the same bytes
  compose_payloads.py stamped — against `--contract-hash` (a full hash or a
  prefix): `stable` or `CHANGED`. Without `--payload`, sha256 of
  `--contract-files` (relative to `--root`, joined as compose_payloads.py
  joins them; a directory entry is refused — the composer hashes files only)
  against the same expected hash. When both are given and the block is stable,
  the files are also checked against the stamped hash: `contract files: differ
  from the stamped contract` names stubs that moved after the stamp — a
  formatter, an edit — and the orchestrator rules on it;
- the payload: sha256 of `--payload` (the file a workflow spawn read) against
  `--payload-sha256` — `stable` or `CHANGED`; a changed payload means the agent
  may have read something other than what was linted;
- with `--file-gates FILE` (#489; `--file-gate NAMES` narrows it to those gate
  names): the repository's file-level static gates (relocatable-path,
  wall-clock-ceiling, duplicate-helper and numeric-constant-marker checks: the
  gates that read test files) run through `run_gates.py` with the paths the
  return wrote, under `--owned` and not in `--shared-tree`, in `$GATE_PATHS`
  (space separated, as `gate_commit.py` passes them). `file gates over N
  path(s): ...` is the report line; a failing gate flags the return
  `file-gate`, and `file gates green` / `FILE-GATE FAILED` joins the RETURNED
  line. The orchestrator sends the failure back to that author in the same wave
  as a CORRECTION;
- with `--facts` (an implementer's return): the measured facts of `fact_gate.py` on the lines the
  return wrote (a rule switched off, a copied function or value list, a dependency nothing uses,
  a function past the length limit), under `--owned` when it is given. `facts:
  <n> open` is the report line with the first three facts below it; one open fact flags the return
  `facts`, and `FACTS: <n> open` / `facts none` joins the RETURNED line. The orchestrator sends
  the facts back to that author in the same wave as a CORRECTION. A fact that the `--report` names in
  a `FACT-KEPT: <kind> <key> — <reason>` line is listed with that reason and flags the return
  `facts-kept`: the orchestrator rules it (`FACT-RULED:`) or sends a CORRECTION;
- with `--log DOSSIER --agent ID`: the mechanical half of the build-log line is
  appended through `dossier_edit.py` and echoed:
  `<ID> RETURNED: <sha> on <branch>, <files>, <n> unimplemented left, hash stable,
  tree exact` (plus `, TOUCHED_BEYOND: ...` when there is any). The orchestrator
  adds only its ruling sentence, if there is one. The line states facts, flagged
  ones included, so a flagged return is logged as flagged.

With `--report FILE --kind KIND` the report is read for claims, never facts.
It prints `UNVERIFIED: <kind> claims a test run but has no Bash; re-run it
yourself` when the report claims a shell
run (`N passed`, `ran pytest` / `cargo test` / `go test` / `npm test`, `exit
code N`, `git diff shows`) and the kind's tool list has no Bash. The list is the
`tools:` line of `sub-agents/<kind>.md` (host `claude`, the default). Fenced
blocks and `>` quotes are skipped, so quoted output is not a claim. A phantom
verification is a fabricated verdict, not a wrong one: it flags the return, and
the orchestrator re-runs that class of check itself and never logs the claim as
fact. The report's own footprint claims (`TOUCHED_BEYOND: ...`, "no hook
rewrote my files") are checked against the commit range: any path the range
shows changed that the report does not account for is flagged
`REPORT-FOOTPRINT` with the paths named — the verdict comes from the range,
not the report.

`--mode fix` (with `--report`) is for an implementer's `MODE: fix` return: the report must carry
one or more `SWEEP: <pattern> — <search> — <N> sites: <M> fixed, <K> not applicable` lines with
M + K = N, or `SWEEP: none — <reason>`. A missing line, counts that do not parse or add up, or a
`none` with no reason prints `SWEEP: REFUSED — ...` and flags the return `sweep`. Every
`SWEEP-OPEN: <path>:<line> — <why>` line is echoed (and joins the RETURNED line) so the orchestrator
routes the site to its owner.

`--print-line` (with `--agent`) prints the same line as `RETURNED-LINE: <line>`
without writing it: the phase workflows (`workflows/phase4-wave.js`) run many of
these at once, and the orchestrator logs the lines itself, in one append, so
concurrent verifications never race on the dossier.

The log happens whether or not a check flagged anything: the
agent is finished either way, and the log must say what it did.

Exit codes: 0 every check clean; 1 something is flagged (no commits, a file
outside `--owned`, stubs left, a changed contract hash, a dirty tree, the wrong
branch, an unverifiable claim in the report, a failed log); 2 unusable input.

No third-party imports: this runs wherever python3 and git do.
"""

from __future__ import annotations

import argparse
import collections
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

GIT = "/usr/bin/git" if os.path.exists("/usr/bin/git") else "git"
SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS_DIR, name + ".py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ph = _load("payload_hash")  # the one CONTRACT_HASH recipe, shared with compose_payloads.py

MAX_LINES = 20
# The body a stub holds, by language: `materialise_stubs.py` writes it (its DEFAULT_PLACEHOLDER; the selftest
# holds the two lists together). `stub_res` adds the placeholder of the repository's `.agentic/stubs.json`.
STUB_LANGS = {"rust": (".rs",), "csharp": (".cs",),
              "typescript": (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")}
STUB_BODY = {"rust": r"\b(?:unimplemented|todo)!\s*\(",
             "csharp": r"\bthrow\s+new\s+NotImplementedException\s*\(",
             "typescript": r"\bthrow\s+new\s+Error\s*\(\s*[\"'`]not implemented"}
STUB_EXTS = tuple(ext for exts in STUB_LANGS.values() for ext in exts)
MAX_STUB_FILES = 200
AGENTS_DIR = os.path.join(os.path.dirname(SCRIPTS_DIR), "sub-agents")
# Conservative: each pattern is a run's own phrasing, matched outside fences and quotes.
SHELL_CLAIMS = (
    ("a test run", re.compile(r"\b\d+\s+(?:tests?\s+)?passed\b", re.IGNORECASE)),
    ("a test run", re.compile(
        r"\bran\s+(?:the\s+)?`?(?:pytest|cargo\s+test|go\s+test|npm\s+(?:run\s+)?test|make\s+test)\b",
        re.IGNORECASE)),
    ("an exit code", re.compile(r"\bexit\s+(?:code|status)\s*[:=]?\s*\d+\b", re.IGNORECASE)),
    ("a git diff", re.compile(r"\b(?:ran\s+`?git\s+diff|git\s+diff\s+(?:shows|confirms|is\s+empty))", re.IGNORECASE)),
)
# A report's own footprint claim: its TOUCHED_BEYOND line, or a hook claim
# asserting a clean footprint. Run phrasings, like SHELL_CLAIMS, matched
# outside fences and quotes.
TOUCHED_LINE = re.compile(r"^\s*[-*]?\s*TOUCHED_BEYOND:\s*(.*)$")
HOOK_CLAIMS = (
    re.compile(r"\bno hook rewrote\b", re.IGNORECASE),
    re.compile(r"\bhooks?\s+(?:did\s+not|didn't)\s+(?:touch|rewrite|change)\b", re.IGNORECASE),
    re.compile(r"\bhook outputs?\b[^.\n]*\b(?:none|no\s+changes|nothing)\b", re.IGNORECASE),
)


def git(root: str, *args: str, strip: bool = True) -> tuple[int, str]:
    """`git -C root <args>`: (exit code, stdout). Single values come back stripped; pass `strip=False` for output a
    parser reads, where leading whitespace is data (a porcelain entry ` M <path>`: its leading space is the status)."""
    proc = subprocess.run([GIT, "-C", root, *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return proc.returncode, (proc.stdout + proc.stderr).strip()
    return 0, proc.stdout.strip() if strip else proc.stdout


def text_sum(text: str) -> str:
    """`<length>:<fnv1a32>` over the UTF-16 code units of `text`: what the workflows compute for the text they hold."""
    data = text.encode("utf-16-le", "surrogatepass")
    value = 0x811C9DC5
    for i in range(0, len(data), 2):
        value = ((value ^ (data[i] | data[i + 1] << 8)) * 0x01000193) & 0xFFFFFFFF
    return f"{len(data) // 2}:{value:08x}"


# The `NOTICED:` lines of a return, parsed as workflows/phase7-review.js (noticedItem, noticedFromText) parses a
# reviewer's: on the line itself, or as bullets under a bare `NOTICED:`.
NOTED_DASH = r"\s+(?:—|–|--|-)\s+"
NOTICED_HEAD = re.compile(r"^\s*(?:(?:[-*>]|\d+[.)])\s*)?[*_`]*NOTICED[*_`]*\s*:[*_`]*\s*(.*)$", re.I)
NOTICED_BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*)$")
NEXT_FIELD = re.compile(r"^[`*_]*[A-Z][A-Z_-]{2,}[`*_]*\s*:")
GATED_LINE = re.compile(r"^\s*(?:[-*>]\s*)?(?:GAP|CONTRACT-CHANGE)\s*:\s*(?!none\s*(?:[^\w\s].*)?$)\S", re.I)


def noticed_lines(report: str, label: str) -> list[str]:
    """The build-log line of each issue the `NOTICED:` lines of an agent's return name, with the agent's LABEL."""
    found: list[str] = []

    def add(raw: str) -> None:
        text = re.sub(r"^[*_\s]+|[*_\s]+$", "", re.sub(r"\s+", " ", raw))
        text = re.sub(r"^(?:(?:—|–|-)\s*)+", "", text)
        if not text or re.match(r"`?(?:none|n/a)\b|nothing(?: else)?\W*$", text, re.I) or re.search(r"<path|<what |<kind>|\{\{", text):
            return
        parts = re.split(NOTED_DASH, text)
        place = parts[0].replace("`", "")
        if len(parts) >= 2 and re.fullmatch(r"\S+", place) and re.search(r"[/.]", place):
            kind = "unclassified" if len(parts) == 2 else parts[1].lower()
            issue = parts[1] if len(parts) == 2 else " — ".join(parts[2:])
            found.append("NOTICED: %s — %s — %s (%s)" % (place, kind, issue[:300].strip(), label))
        else:
            found.append("NOTICED (%s): %s" % (label, text[:300].strip()))

    lines = report.splitlines()
    for i, line in enumerate(lines):
        m = NOTICED_HEAD.match(line)
        if not m:
            continue
        if m.group(1).strip():
            add(m.group(1))
            continue
        for follow in lines[i + 1:]:
            bullet = NOTICED_BULLET.match(follow)
            if bullet and not NEXT_FIELD.match(bullet.group(1)):
                add(bullet.group(1))
            elif follow.strip():
                break
    return list(dict.fromkeys(found))


def log_return_lines(args: argparse.Namespace, clean: bool) -> str:
    """`--log-noticed DOSSIER`: append the return's `NOTICED:` lines and, for a clean return of a fix that reports no
    gap, the `NOTICED-FIXED:` line of each `--noticed-fixed` place. A status line; never raises, never a flag."""
    try:
        report = ""
        if args.report:
            with open(args.report, encoding="utf-8", errors="replace") as fh:
                report = fh.read()
        lines = noticed_lines(report, args.agent)
        said = []
        if args.noticed_fixed:
            sys.path.insert(0, SCRIPTS_DIR)
            import dossier_edit
            import fact_gate
            left = list(args.noticed_fixed)
            if clean and not any(GATED_LINE.match(l) for l in report.splitlines()):
                log = dossier_edit.build_log_text(dossier_edit.split_front_matter(dossier_edit.read_overlaid(args.log_noticed))[1])
                fixed, left = fact_gate.fixed_by_commits(os.path.abspath(args.root), args.base, log, args.noticed_fixed)
                lines += fixed
            if left:
                said.append("no NOTICED-FIXED line for %s (fact_gate.py --noticed-fixed writes it)" % ", ".join(left))
        if lines:
            sys.path.insert(0, SCRIPTS_DIR)
            import dossier_edit
            said.insert(0, dossier_edit.log_or_say(args.log_noticed, lines))
        return "; ".join(said) or "nothing to log"
    except Exception as err:  # a logging failure must never cost the verdict
        return "build log: not written — %s: %s" % (type(err).__name__, str(err)[:120])


def saved_path(payload: str) -> str:
    """Where the SubagentStop hook saves the return of the spawn that read `payload`: shared/saved-path.ts computes the
    same name. Outside every checkout, and from HOME alone."""
    name = hashlib.sha256(os.path.abspath(payload).encode("utf-8", "surrogateescape")).hexdigest()
    return os.path.join(os.path.expanduser("~"), ".agentic", "returns", name + ".json")


def saved_return(payload: str, expected: str, path: str = "", field: str = "") -> tuple[str | None, str]:
    """(the return the SubagentStop hook saved for `payload`, "") or (None, why it cannot be used). `field` names a
    string of the structured object; without it the text. Accepted only when its sum is EXPECTED, the sum of the text
    the caller holds: a stale file or another agent's never passes."""
    path = path or (saved_path(payload) if payload else "")
    if not path:
        return None, "no payload names the saved return"
    try:
        with open(path, encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError) as err:
        return None, "no saved return (%s)" % type(err).__name__
    if not isinstance(record, dict):
        return None, "the saved file is not an object"
    if payload and record.get("payload") != os.path.abspath(payload):
        return None, "the saved file belongs to another payload"
    holder = record.get("structured") if field else record
    text = holder.get(field or "text") if isinstance(holder, dict) else None
    if not isinstance(text, str):
        return None, "the saved file holds no %s" % (field or "text")
    if text_sum(text) != expected:
        return None, "the saved text is not the returned one (stale, another agent's, or changed)"
    return text, ""


def payload_last_line(path: str) -> str:
    """The payload's last non-empty line, stripped: what a whole read sees and a cut read does not."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = [l.strip() for l in fh.read().splitlines() if l.strip()]
    except OSError:
        return ""
    return lines[-1] if lines else ""


SENTINEL_PREFIX = "PAYLOAD-END:"


def payload_sentinel_line(path: str) -> str:
    """#403: the payload's `PAYLOAD-END: <label> <hash>` last line, or "" for a
    payload without one."""
    last = payload_last_line(path)
    if not last.startswith(SENTINEL_PREFIX):
        return ""
    return last


def sentinel_repeats(path: str, sentinel: str) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().count(sentinel) != 1
    except OSError:
        return False


def payload_read_problem(path: str, said: str | None) -> str:
    """Why `said` (the line a return quotes as PAYLOAD-LAST) does not prove a
    whole read of `path`, or "" when it does. Compared exactly; a payload with a
    sentinel names it in the message."""
    last = payload_last_line(path)
    if not last:
        return ""
    sentinel = payload_sentinel_line(path)
    if sentinel:
        if sentinel_repeats(path, sentinel):
            return f"the sentinel {sentinel!r} appears more than once in the payload, so quoting it proves nothing"
        if said is None:
            return f"its report does not name the payload's sentinel {sentinel!r}"
        return "" if said.strip() == sentinel else f"it names {said.strip()[:80]!r}, not the payload's sentinel {sentinel!r}"
    if said is None:
        return "its report does not name the payload's last line"
    return "" if said.strip() == last else "the last line it names is not the payload's"


def script(name: str, *args: str) -> tuple[int, list[str]]:
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS_DIR, name), *args], capture_output=True, text=True, check=False)
    return proc.returncode, (proc.stdout + proc.stderr).splitlines()


def relative_owned(root: str, raw: str) -> list[str]:
    """The comma list as root-relative entries (a trailing / dropped)."""
    out: list[str] = []
    real = os.path.realpath(root)
    for item in (p.strip() for p in raw.split(",")):
        if not item or item.startswith("#"):
            continue
        if os.path.isabs(item):
            item = os.path.relpath(os.path.realpath(item), real)
        out.append(item.rstrip("/"))
    return out


def is_owned(path: str, owned: list[str]) -> bool:
    return any(path == o or path.startswith(o + "/") or fnmatch.fnmatch(path, o) for o in owned)


def changed_files(root: str, base: str) -> tuple[list[str], list[tuple[str, str, str]], list[str]]:
    """(all changed paths, numstat rows of BASE..HEAD, dirty working-tree paths)."""
    _, numstat = git(root, "diff", "--numstat", f"{base}..HEAD")
    rows = [tuple(l.split("\t", 2)) for l in numstat.splitlines() if l.count("\t") >= 2]
    dirty = porcelain_paths(root)
    paths = sorted({r[2] for r in rows} | set(dirty))
    return paths, rows, dirty  # type: ignore[return-value]


def path_hash(root: str, rel: str) -> str:
    """sha256 of the file's bytes, or `gone` / `dir` when there is none to hash."""
    full = os.path.join(root, rel)
    if os.path.isdir(full):
        return "dir"
    try:
        with open(full, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return "gone"


def take_snapshot(root: str, dest: str) -> int:
    """Write {dirty path: content hash} of `root` to `dest` as JSON."""
    root = os.path.abspath(root)
    snap = {p: path_hash(root, p) for p in porcelain_paths(root)}
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(snap, fh, indent=1, sort_keys=True)
    print(f"snapshot: {len(snap)} dirty path(s) recorded in {dest}")
    return 0


def porcelain_paths(root: str) -> list[str]:
    """Working-tree paths from `git status --porcelain -z`. NUL-separated
    records cannot be mis-split (a path's first character can never be eaten
    by a status-prefix parse, and no quoting is ever applied); a rename or
    copy record carries the original path as the next NUL entry, which is
    skipped — the new path is the one on disk."""
    rc, raw = git(root, "status", "--porcelain", "-z", "--untracked-files=all", strip=False)
    return parse_porcelain_z(raw) if rc == 0 else []


def parse_porcelain_z(raw: str) -> list[str]:
    out: list[str] = []
    entries = raw.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue
        path = entry[3:] if len(entry) > 3 else ""
        if entry[0] in "RC" and i < len(entries):
            i += 1
        if path:
            out.append(path)
    return out


def stub_files(root: str, owned: list[str]) -> list[str]:
    """The owned files that can hold a stub body: the files of a stub language (`STUB_LANGS`). Outside Rust a
    test file is left out: a test double that throws `not implemented` is no stub, and Rust keeps its tests in
    the source file."""
    import review_signals

    def holds(rel: str) -> bool:
        return rel.endswith(STUB_EXTS) and (rel.endswith(".rs") or not review_signals.TEST_PATH.search(rel))

    files: list[str] = []
    for entry in owned:
        full = os.path.join(root, entry)
        if os.path.isfile(full) and holds(entry):
            files.append(entry)
        elif os.path.isdir(full):
            for dirpath, _dirs, names in os.walk(full):
                for name in sorted(names):
                    rel = os.path.relpath(os.path.join(dirpath, name), root)
                    if holds(rel):
                        files.append(rel)
                    if len(files) >= MAX_STUB_FILES:
                        return files
    return sorted(set(files))


def stub_res(root: str) -> dict[str, re.Pattern]:
    """{file extension: the pattern of a stub body in such a file}: the built-in body of the language, plus the
    placeholder that the repository's `.agentic/stubs.json` gives the language (its text before `{name}`)."""
    try:
        with open(os.path.join(root, ".agentic", "stubs.json"), encoding="utf-8") as fh:
            own = json.load(fh)
    except (OSError, ValueError):
        own = {}
    out: dict[str, re.Pattern] = {}
    for lang, exts in STUB_LANGS.items():
        pats = [STUB_BODY[lang]]
        prof = own.get(lang) if isinstance(own, dict) else None
        text = str(prof.get("placeholder", "")).split("{name}")[0].strip() if isinstance(prof, dict) else ""
        if len(text) >= 5:
            pats.append(re.escape(text))
        out.update(dict.fromkeys(exts, re.compile("|".join(pats))))
    return out


def count_stubs(root: str, files: list[str]) -> tuple[int, list[tuple[str, int]]]:
    """(the stub bodies left in `files`, [(file, its count)]); a comment line is no body."""
    res = stub_res(root)
    per: list[tuple[str, int]] = []
    for rel in files:
        pat = res.get(os.path.splitext(rel)[1])
        if pat is None:
            continue
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
                n = sum(1 for line in fh if not line.lstrip().startswith(("//", "*", "/*")) and pat.search(line))
        except OSError:
            continue
        if n:
            per.append((rel, n))
    return sum(n for _, n in per), per


def contract_digest(root: str, files: list[str]) -> str:
    """sha256 of the contract files joined with a blank line — compose_payloads.py's CONTRACT_HASH."""
    texts = []
    for rel in files:
        path = rel if os.path.isabs(rel) else os.path.join(root, rel)
        with open(path, encoding="utf-8") as fh:
            texts.append(ph.contract_file_text(path, rel, root, fh.read()))
    return ph.contract_hash("\n\n".join(texts))


def agent_tools(kind: str, host: str, agents_dir: str | None = None) -> list[str] | None:
    """The kind's tool list from `<agents_dir>/<kind>.md`'s `tools:` line under
    `claude`; None when it cannot be told (an unreadable or tool-less file
    is unknown, not empty)."""
    if host != "claude":
        return None
    try:
        with open(os.path.join(agents_dir or AGENTS_DIR, kind + ".md"), encoding="utf-8") as handle:
            lines = handle.read().split("\n")
    except OSError:
        return None
    if not lines or lines[0] != "---":
        return None
    for line in lines[1:]:
        if line == "---":
            break
        match = re.match(r"^tools:\s*(.+)$", line)
        if match:
            return [t.strip() for t in match.group(1).split(",") if t.strip()]
    return None


def shell_claims(report: str) -> list[str]:
    """The kinds of shell run the report claims, outside fences and `>` quotes."""
    kinds: list[str] = []
    fenced = False
    for line in report.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith(">"):
            continue
        for label, pattern in SHELL_CLAIMS:
            if label not in kinds and pattern.search(line):
                kinds.append(label)
    return kinds


def footprint_claim(report: str) -> tuple[bool, list[str]]:
    """(the report makes a footprint or hook claim, the paths its
    TOUCHED_BEYOND line names). Outside fences and `>` quotes, like
    shell_claims. A hook claim with no TOUCHED_BEYOND line claims a clean
    footprint (an empty list), not no claim."""
    claimed: list[str] | None = None
    hook = False
    fenced = False
    for line in report.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith(">"):
            continue
        match = TOUCHED_LINE.match(line)
        if match and claimed is None:
            claimed = [p.strip() for p in match.group(1).split(",")
                       if p.strip() and p.strip().lower() not in ("none", "not checked")]
        if any(rx.search(line) for rx in HOOK_CLAIMS):
            hook = True
    if claimed is None and hook:
        claimed = []
    return (claimed is not None or hook), claimed or []


def clamp(lines: list[str]) -> list[str]:
    return lines if len(lines) <= MAX_LINES else lines[: MAX_LINES - 1] + [f"(+{len(lines) - MAX_LINES + 1} more line(s))"]


REWRITE_SHARE = 0.8
REWRITE_MIN_LINES = 20


def run_file_gates(root: str, gates: str, only: str, paths: list[str]) -> tuple[list[str], str]:
    """Run the file-level gates (a gates file, or `--only` names of it) with the return's paths in
    $GATE_PATHS, space separated, as gate_commit.py does. (failing gate lines, the report line)."""
    argv = [sys.executable, os.path.join(SCRIPTS_DIR, "run_gates.py"), gates, "--root", root, "--fresh"]
    if only:
        argv += ["--only", only]
    proc = subprocess.run(argv, capture_output=True, text=True, check=False, env=dict(os.environ, GATE_PATHS=" ".join(paths)))
    lines = (proc.stdout + proc.stderr).splitlines()
    summary = next((l.strip().removeprefix("run_gates: ") for l in reversed(lines) if l.startswith("run_gates:") and " passed" in l), f"exit {proc.returncode}")
    failing = [l.strip() for l in lines if l.startswith("FAIL ")]
    if proc.returncode != 0 and not failing:
        failing = [f"run_gates exit {proc.returncode}: " + " ".join(lines)[:120]]
    return failing, f"file gates over {len(paths)} path(s): {summary}"


def census_findings(root: str, base: str, census: list[str]) -> list[str]:
    """#392: a census edit is scoped and in place. A census path must exist at base and now, and
    must not be a whole-file replacement (a Write over the file): at least REWRITE_SHARE of a
    base file of REWRITE_MIN_LINES or more deleted and as much re-added."""
    out: list[str] = []
    for rel in census:
        rc, old = git(root, "show", f"{base}:{rel}", strip=False)
        if rc != 0:
            out.append(f"census-path: {rel} is not in the base tree (a census row names an existing file)")
            continue
        if not os.path.isfile(os.path.join(root, rel)):
            out.append(f"census-path: {rel} is gone")
            continue
        _, stat = git(root, "diff", "--numstat", base, "--", rel)
        row = stat.split("\t")
        if len(row) < 2 or not (row[0].isdigit() and row[1].isdigit()):
            continue
        lines = len(old.splitlines())
        if lines >= REWRITE_MIN_LINES and int(row[1]) >= REWRITE_SHARE * lines and int(row[0]) >= REWRITE_SHARE * lines:
            out.append(f"whole-file-rewrite: {rel} +{row[0]}/-{row[1]} of {lines} lines (an Edit changes lines, never the file)")
    return out


def staged_copy_findings(root: str, pairs: list[str], allow: int) -> list[str]:
    """LRN-0174: `REL=STAGED` pairs; staged lines absent from the returned file, past `allow`."""
    out: list[str] = []
    for pair in pairs:
        rel, _, staged = pair.partition("=")
        try:
            with open(staged, encoding="utf-8", errors="replace") as fh:
                old = fh.read().splitlines()
            with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
                new = fh.read().splitlines()
        except OSError as err:
            out.append(f"staged-delta: {rel} or its staged copy cannot be read ({err.strerror})")
            continue
        left = collections.Counter(old) - collections.Counter(new)
        lost: list[str] = []
        for line in old:
            if left[line] > 0:
                lost.append(line)
                left[line] -= 1
        if len(lost) > allow:
            shown = "; ".join(repr(line.strip()[:50]) for line in lost[:3])
            out.append(f"staged-delta: {rel} lost {len(lost)} staged line(s) (sanctioned {allow}): {shown}")
    return out


SWEEP_LINE = re.compile(r"^\s*[-*]?\s*SWEEP:\s*(.*?)\s*$")
SWEEP_OPEN_LINE = re.compile(r"^\s*[-*]?\s*SWEEP-OPEN:\s*(.*?)\s*$")
LINT_LINE = re.compile(r"^\s*[-*]?\s*LINT:\s*(.*?)\s*$")
LINT_FAILED = re.compile(r"^(?:fail|failed|failing|red|error|errors|exit\s+[1-9]|\d+\s+(?:error|problem|warning))", re.IGNORECASE)
SWEEP_COUNTS = re.compile(r"(\d+)\s+sites?:\s*(\d+)\s+fixed,\s*(\d+)\s+not\s+applicable\s*$", re.IGNORECASE)
SWEEP_NONE = re.compile(r"^none\s*(?:—|--|-|:)\s*(\S.*)$", re.IGNORECASE)


def sweep_summary(report: str) -> str:
    """One piece for the RETURNED line of a valid fix return: what the sweep found, so the build log
    alone shows whether fix rounds find other sites (`SWEEP: 2 pattern(s), 7 sites, 5 fixed` or
    `SWEEP: none`)."""
    patterns = sites = fixed = 0
    for line in report.splitlines():
        match = SWEEP_LINE.match(line)
        counts = SWEEP_COUNTS.search(match.group(1)) if match else None
        if counts:
            patterns += 1
            sites += int(counts.group(1))
            fixed += int(counts.group(2))
    return f"SWEEP: {patterns} pattern(s), {sites} sites, {fixed} fixed" if patterns else "SWEEP: none"


def sweep_check(report: str) -> tuple[list[str], list[str]]:
    """(problems, SWEEP-OPEN lines) of a fix-mode implementer report. Each `SWEEP:` line must end in
    `<N> sites: <M> fixed, <K> not applicable` with M + K = N, or be `none — <reason>`; at least one is required."""
    problems: list[str] = []
    opened: list[str] = []
    seen = 0
    for line in report.splitlines():
        if line.lstrip().startswith(">"):
            continue
        match = SWEEP_OPEN_LINE.match(line)
        if match:
            opened.append(match.group(1))
            continue
        match = SWEEP_LINE.match(line)
        if not match:
            continue
        seen += 1
        text = match.group(1)
        counts = SWEEP_COUNTS.search(text)
        if counts:
            sites, fixed, na = (int(counts.group(i)) for i in (1, 2, 3))
            if fixed + na != sites:
                problems.append(f"SWEEP counts do not add up ({fixed} fixed + {na} not applicable != {sites} sites): {text[:80]}")
        elif text.lower().startswith("none"):
            if not SWEEP_NONE.match(text):
                problems.append("SWEEP: none needs a reason (`SWEEP: none — <why this fix has no second site>`)")
        else:
            problems.append(f"SWEEP counts do not parse (want `<N> sites: <M> fixed, <K> not applicable`): {text[:80]}")
    if not seen:
        problems.append("no SWEEP: line in a fix-mode return")
    return problems, opened


def lint_check(report: str) -> tuple[str, str]:
    """(state, text) of a fix-mode report's `LINT: <result>` line (#879): `fail` when it reports a failing
    lint (`LINT: fail — ...`, `exit 1`, `3 errors`), `pass` when it reports any other result, `none` when
    the report has no LINT line (a payload with no LINT_COMMAND asks for none). The last line wins."""
    state, text = "none", ""
    for line in report.splitlines():
        if line.lstrip().startswith(">"):
            continue
        match = LINT_LINE.match(line)
        if match:
            text = match.group(1)
            state = "fail" if LINT_FAILED.match(text) else "pass"
    return state, text


# ---------------------------------------------------------------- optional-input (#868)

OPT_FN_KINDS = ("function", "fn", "method", "constructor", "def", "arrow")
OPT_TS = (
    ("`?:`", re.compile(r"[A-Za-z_$][\w$]*\s*\?\s*:")),
    ("`?` parameter", re.compile(r"[A-Za-z_$][\w$]*\?\s*[,)]")),
    ("zod `.optional()`", re.compile(r"\.optional\s*\(\s*\)")),
    ("zod `.default(`", re.compile(r"\.default\s*\(")),
    ("zod `.nullish()`", re.compile(r"\.nullish\s*\(\s*\)")),
)
OPT_PY = (
    ("`Optional[...]`", re.compile(r"\bOptional\s*\[")),
    ("`| None`", re.compile(r"\|\s*None\b")),
)
OPT_DEFAULT = re.compile(r"(?<![=!<>:])=(?![=>])")


def _nav():
    """code_nav, loaded on first use (the check is the only reader)."""
    return sys.modules.get("code_nav") or _load("code_nav")


def _optional_hits(line: str, ext: str, in_sig: bool, container: bool, first_sig: bool) -> list[str]:
    """What this line relaxes: the labels of the optional/default shapes it carries."""
    hits: list[str] = []
    if ext == ".py":
        text = line.split("#", 1)[0]
        for label, rx in OPT_PY:
            if (in_sig or container) and rx.search(text):
                hits.append(label)
        seg = text.split("(", 1)[1] if first_sig and "(" in text else text
        seg = seg.split("->", 1)[0]
        if in_sig and not container and OPT_DEFAULT.search(seg):
            hits.append("a parameter default")
        return hits
    text = line.split("//", 1)[0]
    for label, rx in OPT_TS:
        if label.startswith("zod") or container or in_sig:
            if rx.search(text):
                hits.append(label)
    if in_sig and not container:
        seg = text.split("(", 1)[1] if first_sig and "(" in text else text
        seg = re.sub(r"<[^()<>]*>", "", seg)
        if OPT_DEFAULT.search(seg):
            hits.append("a parameter default")
    return hits


def _diff_added(root: str, base: str, rel: str) -> list[tuple[int, str, int]]:
    """(new line number, text, net) for each added line of `rel` in base..HEAD, hunk by hunk. `net` is the number
    of relaxing shapes the hunk's added lines carry beyond its removed lines (set later), 0 here."""
    rc, diff = git(root, "diff", "-U0", "--no-color", base, "HEAD", "--", rel, strip=False)
    rows: list[tuple[int, str, int]] = []
    if rc != 0:
        return rows
    new = 0
    for ln in diff.splitlines():
        m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", ln)
        if m:
            new = int(m.group(1))
            rows.append((-1, "", 0))   # hunk boundary
        elif ln.startswith("+") and not ln.startswith("+++"):
            rows.append((new, ln[1:], 1))
            new += 1
        elif ln.startswith("-") and not ln.startswith("---"):
            rows.append((0, ln[1:], -1))
    return rows


def optional_input_findings(root: str, base: str, symbols: list[dict], waivers: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """#868: (findings, waived notes). A finding is `file:line member — what`: a commit in base..HEAD relaxed an input
    of a contract member to optional (`?:`, a parameter default, `Optional[...]`/`| None`, zod `.optional()` /
    `.default(` / `.nullish()`). Only members the contract names are judged, and a shape the hunk already carried on
    a removed line is a move, not a relaxation. `waivers` maps a member name to the ruling that cites the repository
    rule allowing it."""
    nav = _nav()
    names: dict[str, set[str]] = {}
    for s in symbols:
        names.setdefault(s["file"], set()).add(s["name"])
    findings: list[str] = []
    waived: list[str] = []
    for rel, members in sorted(names.items()):
        ext = os.path.splitext(rel)[1].lower()
        if ext != ".py" and ext not in nav.TS_EXTS:
            continue
        rows = _diff_added(root, base, rel)
        if not any(r[2] == 1 for r in rows):
            continue
        rc, text = git(root, "show", f"HEAD:{rel}", strip=False)
        if rc != 0:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            copy = os.path.join(tmp, "f" + ext)
            with open(copy, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
            try:
                _, src, items = nav.load(copy)
            except (nav.Unusable, OSError, SyntaxError):
                continue
        flat = [it for it, _ in nav.flatten(items) if it.qname in members]
        hunks: list[list[tuple[int, str, int]]] = []
        for r in rows:
            if r[0] == -1:
                hunks.append([])
            elif hunks:
                hunks[-1].append(r)
        for hunk in hunks:
            removed = sum(len(_optional_hits(t, ext, True, False, False)) for n, t, k in hunk if k == -1)
            added = [(n, t) for n, t, k in hunk if k == 1]
            budget = removed
            for n, t in added:
                owners = [it for it in flat if it.start_line <= n <= it.end_line]
                if not owners:
                    continue
                it = min(owners, key=lambda o: o.end_line - o.start_line)
                s0, s1 = src.line(it.sig_start), src.line(it.sig_end)
                container = it.kind not in OPT_FN_KINDS
                hits = _optional_hits(t, ext, s0 <= n <= s1, container, n == s0)
                if hits and budget >= len(hits):
                    budget -= len(hits)
                    continue
                if not hits:
                    continue
                what = f"{rel}:{n} {it.qname} — {', '.join(hits)} added; the input was required"
                if it.qname in (waivers or {}):
                    waived.append(f"{rel}:{n} {it.qname} waived by ruling: {waivers[it.qname]}")
                else:
                    findings.append(what)
    return findings, waived


def optional_input_check(root: str, base: str, dossier: str | None, waivers: dict[str, str]) -> tuple[list[str], list[str]]:
    """The #868 check for `verify`: the contract members come from the dossier's declared contract blocks
    (contract_surface.py, `declared`, so a stripped docs surface still counts). No dossier or no members: nothing judged."""
    cs = sys.modules.get("contract_surface") or _load("contract_surface")
    symbols = cs.surface(root, dossier, declared_only=True).get("symbols", [])
    if not symbols:
        return [], []
    return optional_input_findings(root, base, symbols, waivers)


def base_moved(root: str, head: str, branch: str = "") -> list[str]:
    """#799: the findings when the base worktree `root` is no longer at the HEAD (and branch) recorded at launch."""
    root = os.path.abspath(root)
    rc, now = git(root, "rev-parse", "HEAD")
    if rc != 0:
        return [f"BASE-MOVED: cannot read HEAD of {root}"]
    found: list[str] = []
    if head and now != head and not now.startswith(head):
        found.append(f"BASE-MOVED: {root} HEAD was {head[:12]} at launch, now {now[:12]}")
    if branch:
        _, cur = git(root, "rev-parse", "--abbrev-ref", "HEAD")
        if cur != branch:
            found.append(f"BASE-MOVED: {root} was on {branch} at launch, now on {cur}")
    return found


def verify(args: argparse.Namespace) -> tuple[list[str], list[str], list[str]]:
    """(report lines, flags, the pieces of the RETURNED line)."""
    root = os.path.abspath(args.root)
    out: list[str] = []
    flags: list[str] = []
    parts: list[str] = []

    rc, lines = script("git_state.py", root, "--base", args.base, "--paths", "5", "--commits", "3")
    keep = ("branch:", "HEAD:", "base ", "in progress:", "status:")
    out += [l for l in lines if l.startswith(keep)] or [f"git_state failed (exit {rc}): {' '.join(lines)[:160]}"]
    if rc != 0:
        flags.append("git_state")

    _, branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch != args.branch:
        out.append(f"BRANCH: HEAD is on {branch}, expected {args.branch}")
        flags.append("branch")

    if getattr(args, "guard_root", None) and getattr(args, "guard_head", None):
        moved = base_moved(args.guard_root, args.guard_head, getattr(args, "guard_branch", "") or "")
        out += moved
        if moved:
            parts.append("BASE MOVED")
            flags.append("base-moved")

    rc, log = git(root, "log", "--format=%h %s", f"{args.base}..HEAD")
    commits = log.splitlines() if rc == 0 else []
    if getattr(args, "dossier_id", None):
        # #431: the dossier ID is local to the run; no commit subject may carry it
        leak = [c for c in commits if re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(args.dossier_id), c.split(" ", 1)[-1])]
        for c in leak:
            out.append(f"COMMIT-ID-LEAK: subject carries the dossier ID {args.dossier_id}: {c[:100]}")
        if leak:
            flags.append("commit-id-leak")
    _, sha = git(root, "rev-parse", "--short", "HEAD")
    paths, rows, dirty = changed_files(root, args.base)
    owned = relative_owned(root, args.owned) if args.owned else []
    census = relative_owned(root, args.census_paths) if args.census_paths else []
    if census and not owned:
        owned = census
    baseline: dict[str, str] = {}
    if args.preexisting:
        try:
            with open(args.preexisting, encoding="utf-8") as fh:
                baseline = json.load(fh)
        except (OSError, ValueError) as exc:
            out.append(f"preexisting: unreadable baseline ({exc}); nothing excluded")
            flags.append("baseline")
    orch = relative_owned(root, args.orchestrator_paths) if args.orchestrator_paths else []

    def orchestrators(path: str) -> bool:
        if is_owned(path, owned):
            return False
        return is_owned(path, orch) or (path in baseline and baseline[path] == path_hash(root, path))

    excluded = [p for p in paths if orchestrators(p)]
    if excluded:
        paths = [p for p in paths if p not in excluded]
        dirty = [p for p in dirty if p not in excluded]
        out.append(f"orchestrator-owned: {len(excluded)} path(s) not judged "
                   f"(dirty before launch or named by the orchestrator): {', '.join(excluded[:3])}")
    if not commits and args.uncommitted:
        out.append("no commits expected: the agent writes files and never commits")
    elif not commits:
        out.append("NO NEW COMMITS since the base")
        flags.append("no-commits")
    else:
        out.append(f"commits: {len(commits)} since {args.base[:7]}")
        out += ["  " + l[:100] for l in commits[:4]]
        if len(commits) > 4:
            out.append(f"  (+{len(commits) - 4} more)")
        added = sum(int(r[0]) for r in rows if r[0].isdigit())
        deleted = sum(int(r[1]) for r in rows if r[1].isdigit())
        for r in rows[:5]:
            out.append(f"  {r[2]} +{r[0]}/-{r[1]}")
        if len(rows) > 5:
            out.append(f"  (+{len(rows) - 5} more file(s))")
        if len(rows) <= 3:
            parts.append(", ".join(f"{os.path.basename(r[2])} +{r[0]}/-{r[1]}" for r in rows))
        else:
            parts.append(f"{len(rows)} files +{added}/-{deleted}")

    shared = relative_owned(root, args.shared_tree) if args.shared_tree else []

    def is_shared(path: str) -> bool:
        return bool(shared) and is_owned(path, shared)

    beyond: list[str] = []
    if owned:
        beyond = [p for p in paths if not is_owned(p, owned) and not is_shared(p)]
        shown = ", ".join(beyond[:5]) + (f" (+{len(beyond) - 5})" if len(beyond) > 5 else "")
        out.append(f"TOUCHED_BEYOND: {shown or 'none'}")
        if beyond:
            flags.append("touched-beyond")
        elif commits and len(rows) <= 3:
            parts[-1] += " only"
        sibling_paths = [p for p in paths if not is_owned(p, owned) and is_shared(p)]
        if sibling_paths:
            out.append(f"shared-tree: {len(sibling_paths)} path(s) belong to sibling authors "
                       "in this worktree, judged by their own verification")
        src = stub_files(root, owned)
        if src:
            total, per = count_stubs(root, src)
            detail = ", ".join(f"{f}:{n}" for f, n in per[:3])
            out.append(f"STUBS_LEFT: {total}" + (f" ({detail})" if detail else "") + f" in {len(src)} owned source file(s)")
            parts.append(f"{total} unimplemented left")
            if total:
                flags.append("stubs")
        else:
            out.append("STUBS_LEFT: not checked (no owned Rust, C#, TypeScript or JavaScript source file)")
    else:
        out.append("TOUCHED_BEYOND: not checked (no --owned)")

    if census:
        problems = census_findings(root, args.base, census)
        out.append("CENSUS: " + ("; ".join(problems[:4]) if problems else f"{len(census)} path(s) edited in place"))
        if problems:
            flags.append("census")
            parts.append("CENSUS: " + problems[0])

    staged = [p for p in (getattr(args, "staged_copy", "") or "").split(",") if p]
    if staged:
        problems = staged_copy_findings(root, staged, getattr(args, "staged_allow", 0) or 0)
        out.append("STAGED-COPY: " + ("; ".join(problems[:3]) if problems else f"{len(staged)} rewrite(s) keep every staged line"))
        if problems:
            flags.append("staged-delta")
            parts.append("STAGED-COPY: " + problems[0])

    if commits:
        found, waived = optional_input_check(root, args.base, getattr(args, "dossier_id", None) or None,
                                             dict(getattr(args, "optional_ok", None) or {}))
        out += [f"OPTIONAL-INPUT: {f}" for f in found[:3]]
        out += [f"OPTIONAL-INPUT: {w}" for w in waived[:2]]
        if found:
            parts.append(f"OPTIONAL-INPUT: {found[0].split(' — ')[0]}")
            flags.append("optional-input")

    report_text: str | None = None
    if args.report:
        try:
            with open(args.report, encoding="utf-8") as handle:
                report_text = handle.read()
        except OSError as err:
            out.append(f"report: cannot read {args.report} ({err})")

    if args.contract_hash:
        expected = args.contract_hash.lower()
        block = None
        block_alt = None  # the surface-path recipe (#878): the staged file digested as compose_payloads stamped it
        if args.payload:
            try:
                with open(args.payload, encoding="utf-8") as fh:
                    payload_text = fh.read()
                block = ph.resolve_contract_block(payload_text)
                staged_path = ph.contract_path_of(payload_text)
                if staged_path is not None:
                    block_alt = ph.contract_file_text(staged_path, staged_path, root, block or "")
            except OSError as err:
                out.append(f"contract hash: cannot read the payload ({err})")
            if block is None:
                out.append("contract hash: the payload carries no CONTRACT block")
        if block is not None:
            now = ph.contract_hash(block)
            if block_alt is not None and not now.startswith(expected) and ph.contract_hash(block_alt).startswith(expected):
                now = ph.contract_hash(block_alt)
            if now.startswith(expected):
                out.append(f"contract hash: stable ({now[:8]})")
                parts.append("hash stable")
            else:
                out.append(f"contract hash: CHANGED, expected {expected[:8]} now {now[:8]}")
                parts.append("HASH CHANGED")
                flags.append("hash")
        else:
            files = [f for f in args.contract_files.split(",") if f]
            try:
                now = contract_digest(root, files)
            except OSError as err:
                now = ""
                out.append(f"contract hash: cannot read the contract files ({err})")
            if now and now.startswith(expected):
                out.append(f"contract hash: stable ({now[:8]})")
                parts.append("hash stable")
            else:
                if now:
                    out.append(f"contract hash: CHANGED, expected {expected[:8]} now {now[:8]}")
                parts.append("HASH CHANGED")
                flags.append("hash")
        if args.contract_files and block is not None:
            files = [f for f in args.contract_files.split(",") if f]
            try:
                disk = contract_digest(root, files)
                if not disk.startswith(expected):
                    out.append(f"contract files: differ from the stamped contract "
                               f"({disk[:8]} vs {expected[:8]}) — the stubs moved after the stamp")
                    flags.append("contract-files")
            except OSError as err:
                out.append(f"contract files: cannot read the contract files ({err})")

    if args.payload:
        try:
            with open(args.payload, "rb") as fh:
                now = hashlib.sha256(fh.read()).hexdigest()
        except OSError as err:
            now = ""
            out.append(f"payload: cannot read {args.payload} ({err})")
        if now and now.startswith((args.payload_sha256 or "").lower()) and args.payload_sha256:
            out.append(f"payload: stable ({now[:8]})")
        else:
            if now:
                out.append(f"payload: CHANGED, expected {(args.payload_sha256 or '')[:8]} now {now[:8]}")
            parts.append("PAYLOAD CHANGED")
            flags.append("payload")

    # #257: an agent whose payload Read was cut (a context-saving hook) never saw its fields. The workflow asks it to
    # begin its report with its payload's last non-empty line; a report without that exact line read nothing whole.
    if args.payload and report_text is not None:
        last = payload_last_line(args.payload)
        said = re.search(r"^\s*PAYLOAD-LAST:[ \t]*(.*?)\s*$", report_text, re.M)
        unread = re.search(r"^\s*PAYLOAD-UNREAD:", report_text, re.M)
        problem = payload_read_problem(args.payload, said.group(1) if said else None)
        if unread or problem:
            why = "the agent says it could not read its payload" if unread else problem
            out.append(f"payload read: UNREAD — {why}; it worked from a cut payload or none (a read hook, or a file too large)")
            parts.append("PAYLOAD UNREAD")
            flags.append("payload-unread")
        elif last:
            out.append("payload read: whole (its last line echoed)")

    own_dirty = [p for p in dirty if not is_shared(p)]
    if args.uncommitted and owned:
        own_dirty = [p for p in own_dirty if not is_owned(p, owned)]
    sibling_dirty = [p for p in dirty if is_shared(p)]
    if own_dirty:
        out.append(f"tree: dirty, {len(own_dirty)} path(s): {', '.join(own_dirty[:3])}")
        parts.append(f"tree dirty ({len(own_dirty)})")
        flags.append("dirty")
    else:
        parts.append("tree exact")
    if sibling_dirty and not own_dirty:
        parts.append(f"tree exact for this author ({len(sibling_dirty)} sibling path(s) not judged here)")

    if args.file_gates:
        mine = [p for p in paths if os.path.exists(os.path.join(root, p)) and not is_shared(p)
                and (not owned or is_owned(p, owned))]
        if mine:
            failed, said = run_file_gates(root, args.file_gates, args.file_gate, mine)
            out.append(said)
            if failed:
                out += ["  " + l for l in failed[:3]]
                parts.append(f"FILE-GATE FAILED: {len(failed)} line(s)")
                flags.append("file-gate")
            else:
                parts.append("file gates green")
        else:
            out.append("file gates: no path written to check")

    if args.facts:
        import fact_gate
        try:
            items, _notes = fact_gate.measured(root, args.base, "HEAD")
        except ValueError as err:
            items = None
            out.append(f"facts: not measured — {err}")
        if items is not None:
            mine = [i for i in items if not owned or is_owned(i["where"].rsplit(":", 1)[0] if i["where"].rsplit(":", 1)[-1].isdigit() else i["where"], owned)]
            claims = fact_gate.kept_in(report_text or "")
            kept_facts = [i for i in mine if (i["kind"], fact_gate.squeeze(i["key"])) in claims]
            open_facts = [i for i in mine if i not in kept_facts]
            if open_facts:
                out.append(f"facts: {len(open_facts)} open on the lines this return wrote (`fact_gate.py --self --root {root} --base {args.base[:12]}` lists each with its fix)")
                out += ["  %s %s — %s  %s" % (i["kind"], i["key"], i["where"], i["text"][:120]) for i in open_facts[:3]]
                flags.append("facts")
            if kept_facts:
                out.append(f"facts: {len(kept_facts)} kept by the author with a reason. Rule each one: a `FACT-RULED:` line, or a CORRECTION")
                out += ["  %s %s — %s  kept: %s" % (i["kind"], i["key"], i["where"], claims[(i["kind"], fact_gate.squeeze(i["key"]))][:120]) for i in kept_facts]
                flags.append("facts-kept")
            if mine:
                parts.append("FACTS: " + ", ".join(f"{len(group)} {word}" for group, word in ((open_facts, "open"), (kept_facts, "kept")) if group))
            else:
                out.append("facts: none")
                parts.append("facts none")

    if args.report:
        tools = agent_tools(args.kind, args.host)
        claims = shell_claims(report_text) if report_text is not None else []
        if tools is None:
            out.append(f"UNVERIFIED: not checked (no tool list for {args.kind} under {args.host})")
        elif claims and not any(t.split("(")[0] == "Bash" for t in tools):
            out.append(f"UNVERIFIED: {args.kind} claims {' and '.join(claims)} but has no Bash; re-run it yourself")
            parts.append(f"UNVERIFIED: claims {' and '.join(claims)}, no Bash")
            flags.append("unverified")
        else:
            out.append("UNVERIFIED: none")
        if report_text is not None and owned and beyond:
            makes_claim, claimed = footprint_claim(report_text)
            if makes_claim:
                unaccounted = [p for p in beyond if p not in claimed]
                if unaccounted:
                    out.append("REPORT-FOOTPRINT: the commit range shows "
                               f"{len(unaccounted)} path(s) the report does not account for: "
                               + ", ".join(unaccounted[:5]))
                    parts.append(f"REPORT-FOOTPRINT: {len(unaccounted)} unaccounted path(s)")
                    flags.append("report-footprint")

    if args.report and args.mode == "fix" and report_text is not None:
        problems, opened = sweep_check(report_text)
        for problem in problems:
            out.append(f"SWEEP: REFUSED — {problem}")
        for item in opened:
            out.append(f"SWEEP-OPEN: {item}")
        if problems:
            parts.append(f"SWEEP REFUSED: {problems[0][:60]}")
            flags.append("sweep")
        if opened:
            parts.append(f"SWEEP-OPEN: {len(opened)} site(s) outside this package")
        if not problems:
            parts.append(sweep_summary(report_text))
        lint_state, lint_text = lint_check(report_text)
        if lint_state == "fail":
            out.append(f"LINT: FAILED — the fix return reports a failing lint, not done: {lint_text[:100]}")
            parts.append("LINT FAILED")
            flags.append("lint")
        elif lint_state == "pass":
            out.append(f"LINT: {lint_text[:100]}")

    if beyond:
        parts.append("TOUCHED_BEYOND: " + ", ".join(beyond[:3]) + (f" (+{len(beyond) - 3})" if len(beyond) > 3 else ""))
    if args.uncommitted and not commits:
        written = [p for p in dirty if owned and is_owned(p, owned)]
        missing = [o for o in owned if not os.path.exists(os.path.join(root, o)) and not any(c in o for c in "*?[")]
        if missing:
            out.append("missing-owned: " + ", ".join(missing[:5]))
            flags.append("missing-owned")
            parts.append("MISSING: " + ", ".join(missing[:3]))
        parts.insert(0, f"{len(written)} file(s) written, uncommitted")
    elif not commits:
        parts.insert(0, "NO NEW COMMITS")
    else:
        parts.insert(0, f"{sha} on {branch}")
    return out, flags, parts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", help="the worktree the agent worked in")
    ap.add_argument("--branch", help="the branch it was told to commit on")
    ap.add_argument("--base", help="the sha the worktree forked from")
    ap.add_argument("--owned", default="", help="comma list of the files/dirs/globs the agent owns")
    ap.add_argument("--census-paths", default="",
                    help="comma list of the census paths a CENSUS payload names: the agent's edit scope, checked for in-place edits")
    ap.add_argument("--staged-copy", default="",
                    help="comma list of REL=STAGED pairs: an existing test script the author rewrote whole, "
                         "compared with the staged copy it was handed (staged lines lost = staged-delta)")
    ap.add_argument("--staged-allow", type=int, default=0,
                    help="with --staged-copy: how many staged lines the payload sanctioned the author to change or remove")
    ap.add_argument("--shared-tree", default="",
                    help="comma list of the sibling authors' paths in the same worktree, "
                         "judged by their own verification, never this one's")
    ap.add_argument("--contract-hash", help="the CONTRACT_HASH the payload carried (full or prefix)")
    ap.add_argument("--contract-files", default="", help="comma list of the contract files, relative to --root")
    ap.add_argument("--payload", metavar="FILE", help="the payload file a workflow spawn read")
    ap.add_argument("--payload-last", metavar="TEXT", help="with --payload only: check a reviewer's payload_last against the "
                    "payload's real last line, print whole or UNREAD, exit 0 or 1, and nothing else")
    ap.add_argument("--payload-sha256", metavar="H", help="with --payload: the hash it was linted at (all 64 hex characters)")
    ap.add_argument("--dossier-id", help="the dossier ID; a new commit whose subject carries it is flagged COMMIT-ID-LEAK")
    ap.add_argument("--log", metavar="DOSSIER", help="append the mechanical RETURNED line to this dossier's Build log")
    ap.add_argument("--agent", help='with --log or --print-line: e.g. "P2 (agent a1b2c3)"')
    ap.add_argument("--print-line", action="store_true", help="print the RETURNED line as RETURNED-LINE: ... without logging it")
    ap.add_argument("--log-noticed", metavar="DOSSIER", help="with --report and --agent: append the report's NOTICED: lines to this dossier's Build log")
    ap.add_argument("--noticed-fixed", action="append", default=[], metavar="LOCATION",
                    help="with --log-noticed: a NOTICED place this fix was sent for; a clean return logs its NOTICED-FIXED line")
    ap.add_argument("--report", metavar="FILE", help="the agent's report, read only for claims its tools cannot back")
    ap.add_argument("--saved-return", nargs="?", const="", metavar="FILE",
                    help="read the return from the file the SubagentStop hook saved (default: the saved_path of --payload) and write "
                         "it to --report; prints `SAVED-RETURN: unavailable` and exits 3 when it cannot be used")
    ap.add_argument("--return-sum", metavar="LEN:HEX", help="with --saved-return: the sum of the text the caller holds")
    ap.add_argument("--kind", help="with --report: the agent kind, e.g. unit-test-author")
    ap.add_argument("--mode", choices=("build", "fix"), default="build",
                    help="with --report: `fix` for an implementer's MODE: fix return, which must carry a valid SWEEP: line")
    ap.add_argument("--host", default="claude", choices=("claude",), help="with --report: where the tool list comes from")
    ap.add_argument("--file-gates", metavar="FILE",
                    help="a gates file of the repository's file-level static checks (those that read $GATE_PATHS); run over the paths the return wrote, a failure flags it FILE-GATE")
    ap.add_argument("--file-gate", default="", metavar="NAMES", help="with --file-gates: only these gate names (comma list)")
    ap.add_argument("--facts", action="store_true",
                    help="measure the facts fact_gate.py holds, on the lines this return wrote; an open one flags the return `facts`")
    ap.add_argument("--uncommitted", action="store_true",
                    help="the agent writes files and never commits (document-drafter): owned files are expected dirty, no commit is expected")
    ap.add_argument("--preexisting", metavar="FILE",
                    help="a --snapshot taken before the launch: paths dirty then and unchanged in content are not the agent's")
    ap.add_argument("--orchestrator-paths", default="",
                    help="comma list of paths the orchestrator itself writes during the run (dossier, ADRs it amends): not judged")
    ap.add_argument("--guard-root", metavar="DIR", help="a worktree the agent only reads (the base worktree): flagged base-moved when its HEAD or branch changed")
    ap.add_argument("--guard-head", metavar="SHA", help="with --guard-root: its HEAD at the launch")
    ap.add_argument("--guard-branch", metavar="B", default="", help="with --guard-root: its branch at the launch")
    ap.add_argument("--optional-ok", action="append", default=[], metavar="MEMBER=RULING",
                    help="#868: let a contract member's input become optional because a ruling cites the repository rule "
                         "that allows it (e.g. 'send=AGENTS.md: only library inputs may be optional'); repeatable")
    ap.add_argument("--snapshot", metavar="FILE", help="with --root: write the tree's dirty paths and content hashes to FILE and exit")
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()
    if args.payload_last is not None:
        if not args.payload:
            ap.error("--payload-last needs --payload")
        last = payload_last_line(args.payload)
        ok = bool(last) and not payload_read_problem(args.payload, args.payload_last) \
            and not args.payload_last.strip().upper().startswith("UNREAD")
        expected = payload_sentinel_line(args.payload) or last
        print("payload read: whole" if ok else f"payload read: UNREAD — named {args.payload_last.strip()[:80]!r}, the payload ends {expected[:80]!r}")
        return 0 if ok else 1
    if args.snapshot:
        if not args.root:
            ap.error("--snapshot needs --root")
        return take_snapshot(args.root, args.snapshot)
    if not (args.root and args.branch and args.base):
        ap.error("--root, --branch and --base are required unless --selftest")
    if args.contract_hash and not (args.contract_files or args.payload):
        ap.error("--contract-hash needs --contract-files (or --payload, whose CONTRACT block it hashes)")
    if args.payload_sha256 and not re.fullmatch(r"[0-9a-fA-F]{64}", args.payload_sha256):
        ap.error("--payload-sha256 must be the full 64 hex characters (got %d): a "
                 "truncated hash is a failed integrity check, not a prefix match; copy "
                 "it whole from .agent-staging/wave-*.hashes" % len(args.payload_sha256))
    if args.report and not args.kind:
        ap.error("--report needs --kind")
    if (args.saved_return is None) != (args.return_sum is None):
        ap.error("--saved-return and --return-sum go together")
    if args.saved_return == "" and not args.payload:
        ap.error("--saved-return needs --payload or a FILE")
    ok: dict[str, str] = {}
    for item in args.optional_ok:
        member, _, cite = item.partition("=")
        if not member.strip() or not cite.strip():
            ap.error("--optional-ok needs MEMBER=RULING with the cited repository rule")
        ok[member.strip()] = cite.strip()
    args.optional_ok = ok
    if bool(args.guard_root) != bool(args.guard_head):
        ap.error("--guard-root and --guard-head go together")
    if (args.log or args.print_line or args.log_noticed) and not args.agent:
        ap.error("--log, --print-line and --log-noticed need --agent")
    rc, text = git(os.path.abspath(args.root), "rev-parse", "--is-inside-work-tree")
    if rc != 0 or text != "true":
        print(f"verify_return: {args.root} is not a git work tree", file=sys.stderr)
        return 2
    rc, _ = git(os.path.abspath(args.root), "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}")
    if rc != 0:
        print(f"verify_return: base {args.base} is not a commit in {args.root}", file=sys.stderr)
        return 2
    for entry in (f for f in args.contract_files.split(",") if f):
        if os.path.isdir(os.path.join(os.path.abspath(args.root), entry)):
            print(f"verify_return: contract file entry is a directory: {entry} — "
                  "compose_payloads.py hashes files only; pass the file list", file=sys.stderr)
            return 2

    if args.saved_return is not None:
        text, why = saved_return(args.payload or "", args.return_sum, args.saved_return)
        if text is None:
            print("SAVED-RETURN: unavailable — " + why)
            return 3
        if args.report:
            os.makedirs(os.path.dirname(args.report) or ".", exist_ok=True)
            with open(args.report, "w", encoding="utf-8", errors="replace") as fh:
                fh.write(text if text.endswith("\n") else text + "\n")

    out, flags, parts = verify(args)
    if args.log:
        line = f"{args.agent} RETURNED: " + ", ".join(parts)
        rc, lines = script("dossier_edit.py", "log", args.log, line)
        out.append(("logged: " if rc == 0 else f"LOG FAILED (exit {rc}): {' '.join(lines)[:100]} -- ") + line[:200])
        if rc != 0:
            flags.append("log")

    header: list[str] = []
    if args.print_line:
        header.append(f"RETURNED-LINE: {args.agent} RETURNED: " + ", ".join(parts))
    header.append("verdict: " + ("clean" if not flags else "FLAGGED " + ", ".join(flags)))
    if args.log_noticed:
        header.append("LOGGED-LINES: " + log_return_lines(args, not flags))
    # The RETURNED line and the verdict first: a reader that loses the tail of
    # the output to truncation still has them.
    print("\n".join(clamp(header + out)))
    return 1 if flags else 0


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
            try:
                rc = main(argv)
            except SystemExit as exit_:
                rc = int(exit_.code or 0)
        return rc, buf.getvalue() + err.getvalue()

    def put(root: str, name: str, text: str) -> None:
        full = os.path.join(root, name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)

    check("text_sum: the workflows' FNV-1a over UTF-16 code units",
          text_sum("") == "0:811c9dc5" and text_sum("a") == "1:e40c292c" and text_sum("😀").startswith("2:"))
    with tempfile.TemporaryDirectory() as tmp:
        tree = os.path.join(tmp, "tree")
        os.makedirs(tree)
        for a in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                  ["commit", "-q", "--allow-empty", "-m", "base"]):
            git(tree, *a)
        base = git(tree, "rev-parse", "HEAD")[1]
        pay, rep, said = os.path.join(tmp, "P.md"), os.path.join(tmp, "reports", "P.txt"), "Done é.\nNOTICED: none"
        common = ["--root", tree, "--branch", "main", "--base", base, "--payload", pay, "--report", rep, "--kind", "implementer",
                  "--saved-return", "--return-sum", text_sum(said)]
        rc, out = call(common)
        check("saved return: none is unavailable, exit 3, nothing written", rc == 3 and out.startswith("SAVED-RETURN: unavailable") and not os.path.exists(rep))

        home = os.environ.get("HOME")
        os.environ["HOME"] = os.path.join(tmp, "home")

        def save(payload: str, text: str) -> None:
            os.makedirs(os.path.dirname(saved_path(pay)), exist_ok=True)
            with open(saved_path(pay), "w", encoding="utf-8") as fh:
                json.dump({"payload": payload, "text": text, "structured": None}, fh)
        for name, payload, text in (("a stale text", pay, "old"), ("another payload's file", pay + "x", said)):
            save(payload, text)
            rc, out = call(common)
            check("saved return: %s is refused" % name, rc == 3 and not os.path.exists(rep))
        put(tmp, "P.md", "x\n")
        save(pay, said)
        rc, out = call(common)
        check("saved return: the matching one is written to --report and verified",
              rc in (0, 1) and "verdict:" in out and open(rep, encoding="utf-8").read() == said + "\n")
        check("saved return: it is named by a hash of the payload path, outside the payload's tree",
              saved_path(pay) == os.path.join(tmp, "home", ".agentic", "returns", hashlib.sha256(pay.encode()).hexdigest() + ".json"))
        if home is None:
            del os.environ["HOME"]
        else:
            os.environ["HOME"] = home

    check("is_owned: file, dir and glob", is_owned("a/b.rs", ["a/b.rs"]) and is_owned("a/b.rs", ["a"]) and is_owned("a/b.rs", ["a/*.rs"]) and not is_owned("ab/c.rs", ["a"]))

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "p1")
        os.makedirs(root)
        git(tmp, "init", "-q", root)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
            git(root, "config", key, value)
        put(root, "src/lib.rs", "pub fn a() -> u8 { todo!() }\npub fn b() -> u8 { todo!() }\n// todo!() in a comment\n")
        put(root, "src/other.rs", "pub fn o() {}\n")
        put(root, "contract/c.rs", "pub fn a() -> u8;\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        git(root, "checkout", "-q", "-b", "feat/p1")
        _, base = git(root, "rev-parse", "HEAD")
        digest = contract_digest(root, ["contract/c.rs"])

        # --- a clean return: implemented one stub, one file, contract untouched ---
        put(root, "src/lib.rs", "pub fn a() -> u8 { 1 }\npub fn b() -> u8 { unimplemented!(\"later\") }\n// todo!() in a comment\n")
        git(root, "commit", "-q", "-am", "P1: fill a")
        dossier = os.path.join(tmp, "W-001-x.md")
        put(tmp, "W-001-x.md", "---\nid: W-001\n---\n\n# T\n\n## Build log\n\n- first\n")
        base_args = ["--root", root, "--branch", "feat/p1", "--base", base, "--owned", "src/lib.rs",
                     "--contract-hash", digest[:12], "--contract-files", "contract/c.rs"]
        rc, out = call(base_args)
        check("a one-file return inside --owned has no TOUCHED_BEYOND", "TOUCHED_BEYOND: none" in out)
        check("the new commit and its +/- are listed", "commits: 1 since" in out and "src/lib.rs +2/-2" in out)
        check("stubs left are counted without the comment line", "STUBS_LEFT: 1 (src/lib.rs:1) in 1 owned source file(s)" in out)
        check("a stable contract hash is reported", f"contract hash: stable ({digest[:8]})" in out)
        rc, out = call(base_args + ["--dossier-id", "P1"])
        check("#431: a commit subject carrying the dossier ID is flagged COMMIT-ID-LEAK", "COMMIT-ID-LEAK" in out and "commit-id-leak" in out.splitlines()[0])
        rc, out = call(base_args + ["--dossier-id", "W-999"])
        check("#431: a subject without the dossier ID is not flagged", "COMMIT-ID-LEAK" not in out)
        check("stubs left flag the return (an implementer must leave none)", rc == 1 and "FLAGGED stubs" in out)
        check("output is bounded", len(out.splitlines()) <= MAX_LINES)

        # --- --file-gates (#489): the repository's file-level gates over the paths the return wrote ---
        put(tmp, "fg.txt", 'refused-pattern: ! grep -n "unimplemented" $GATE_PATHS\nclean-pattern: ! grep -n "ZZZ-NEVER-WRITTEN" $GATE_PATHS\n')
        fg = os.path.join(tmp, "fg.txt")
        rc, out = call(base_args + ["--file-gates", fg, "--print-line", "--agent", "P1"])
        check("#489 a return with a refused pattern is flagged file-gate",
              "file gates over 1 path(s): 1 passed, 1 failed" in out and "FILE-GATE FAILED" in out
              and "file-gate" in out.split("verdict:")[1].splitlines()[0])
        rc, out = call(base_args + ["--file-gates", fg, "--file-gate", "clean-pattern", "--print-line", "--agent", "P1"])
        check("#489 --file-gate narrows the run to the named gates, which pass",
              "file gates over 1 path(s): 1 passed, 0 failed" in out and "file gates green" in out
              and "file-gate" not in out.split("verdict:")[1].splitlines()[0])

        # --- --facts: the measured facts on the lines the return wrote ---
        rc, out = call(base_args + ["--facts", "--print-line", "--agent", "P1"])
        check("--facts on a return with nothing to answer says none",
              "facts: none" in out and "facts none" in out and "facts" not in out.split("verdict:")[1].splitlines()[0])
        import fact_gate
        real_measured = fact_gate.measured
        fact_gate.measured = lambda _root, _base, _head: (
            [{"kind": "twin", "key": "src/lib.rs clamp", "where": "src/lib.rs:2", "text": "the body of clamp (6 lines) is the body of src/util.rs:9 clamp"},
             {"kind": "unused-dep", "key": "other/Cargo.toml rand", "where": "other/Cargo.toml", "text": "rand is new and nothing uses it"}], [])
        try:
            rc, out = call(base_args + ["--facts", "--print-line", "--agent", "P1"])
        finally:
            fact_gate.measured = real_measured
        check("--facts flags a return that leaves a measured fact on an owned path, and never one outside --owned",
              "facts: 1 open on the lines this return wrote" in out and "  twin src/lib.rs clamp — src/lib.rs:2" in out and "FACTS: 1 open" in out
              and "facts" in out.split("verdict:")[1].splitlines()[0] and "rand" not in out)
        put(tmp, "kept-report.md", "Done.\nFACT-KEPT: twin src/lib.rs clamp — src/util.rs:9 clamps to another range\n")
        fact_gate.measured = lambda _root, _base, _head: (
            [{"kind": "twin", "key": "src/lib.rs clamp", "where": "src/lib.rs:2", "text": "the body of clamp (6 lines) is the body of src/util.rs:9 clamp"}], [])
        try:
            rc, out = call(base_args + ["--facts", "--report", os.path.join(tmp, "kept-report.md"), "--kind", "implementer", "--print-line", "--agent", "P1"])
        finally:
            fact_gate.measured = real_measured
        verdict = out.split("verdict:")[1].splitlines()[0]
        check("--facts: a fact the report keeps with a reason is the orchestrator's to rule, never a silent pass",
              "facts: 1 kept by the author with a reason" in out and "kept: src/util.rs:9 clamps to another range" in out
              and "FACTS: 1 kept" in out and "facts-kept" in verdict and "facts" not in verdict.replace("facts-kept", ""))

        # --- the payload a workflow spawn read: stable, then changed ---
        put(tmp, "payload.md", "TASK: x\n")
        payload = os.path.join(tmp, "payload.md")
        with open(payload, "rb") as fh:
            payload_sha = hashlib.sha256(fh.read()).hexdigest()
        rc, out = call(base_args + ["--payload", payload, "--payload-sha256", payload_sha])
        rc, out_trunc = call(base_args + ["--payload", payload, "--payload-sha256", payload_sha[:12]])
        check("a truncated --payload-sha256 is refused with a clear message",
              rc == 2 and "64 hex" in out_trunc)
        rc, out = call(base_args + ["--payload", payload, "--payload-sha256", payload_sha])
        check("a stable payload is reported", f"payload: stable ({payload_sha[:8]})" in out and "payload" not in out.splitlines()[0])
        rc, out = call(base_args + ["--payload", payload, "--payload-sha256", "0" * 64])
        check("a changed payload flags the return", "payload: CHANGED" in out and rc == 1 and "payload" in out.split("FLAGGED")[-1])

        # --- a fully clean return, with log ---
        put(root, "src/lib.rs", "pub fn a() -> u8 { 1 }\npub fn b() -> u8 { 2 }\n// todo!() in a comment\n")
        git(root, "commit", "-q", "-am", "P1: fill b")
        rc, out = call(base_args + ["--log", dossier, "--agent", "P1 (ses_x)"])
        log_text = open(dossier, encoding="utf-8").read()
        check("a clean return exits 0 with a clean verdict", rc == 0 and "verdict: clean" in out and "STUBS_LEFT: 0" in out)
        check("the mechanical RETURNED line is appended to the Build log",
              re.search(r"- P1 \(ses_x\) RETURNED: [0-9a-f]+ on feat/p1, lib\.rs \+2/-2 only, 0 unimplemented left, hash stable, tree exact\n$", log_text) is not None)
        check("the log line is echoed", "logged: P1 (ses_x) RETURNED:" in out)
        # --- touched beyond, changed contract, dirty tree, wrong branch ---
        put(root, "src/other.rs", "pub fn o() { /* edited */ }\n")
        put(root, "contract/c.rs", "pub fn a() -> u16;\n")
        git(root, "commit", "-q", "-am", "P1: strays")
        put(root, "scratch.txt", "x\n")
        rc, out = call(["--root", root, "--branch", "feat/other", "--base", base, "--owned", "src/lib.rs",
                        "--contract-hash", digest, "--contract-files", "contract/c.rs"])
        check("TOUCHED_BEYOND names the strays, committed and dirty", "TOUCHED_BEYOND: contract/c.rs, scratch.txt, src/other.rs" in out)
        check("a changed contract is flagged", "contract hash: CHANGED" in out and "hash" in out.splitlines()[0])
        check("a dirty tree is flagged", "tree: dirty, 1 path(s): scratch.txt" in out)
        check("the wrong branch is flagged", "BRANCH: HEAD is on feat/p1, expected feat/other" in out)
        check("every flag reaches the verdict, printed first",
              rc == 1 and out.splitlines()[0].startswith("verdict: FLAGGED")
              and all(w in out.splitlines()[0] for w in ("branch", "touched-beyond", "hash", "dirty")))

        # --- the report's own footprint claims, against this commit range ---
        put(tmp, "fp-clean.md", "Done.\nTOUCHED_BEYOND: none\nno hook rewrote my files\n")
        put(tmp, "fp-honest.md", "Done.\nTOUCHED_BEYOND: contract/c.rs, scratch.txt, src/other.rs\n")

        def with_owned_report(name: str) -> tuple[int, str]:
            return call(["--root", root, "--branch", "feat/p1", "--base", base,
                         "--report", os.path.join(tmp, name), "--kind", "writer",
                         "--owned", "src/lib.rs"])

        rc, out = with_owned_report("fp-clean.md")
        check("a footprint claim the commit range contradicts is flagged, paths named",
              "REPORT-FOOTPRINT: the commit range shows 3 path(s) the report does not account for" in out
              and "src/other.rs" in out and "report-footprint" in out.splitlines()[0])
        rc, out = with_owned_report("fp-honest.md")
        check("a report that accounts for every range path raises no footprint flag",
              "REPORT-FOOTPRINT" not in out)
        check("a hook claim with no TOUCHED_BEYOND line claims a clean footprint",
              footprint_claim("no hook rewrote my files\n") == (True, [])
              and footprint_claim("TOUCHED_BEYOND: a.rs, b.rs\n") == (True, ["a.rs", "b.rs"])
              and footprint_claim("all green\n") == (False, []))

        # --- no new commits; a directory owned; --log records the flagged facts ---
        git(root, "checkout", "-q", "-b", "feat/empty", base)
        put(root, "scratch.txt", "")
        os.remove(os.path.join(root, "scratch.txt"))
        rc, out = call(["--root", root, "--branch", "feat/empty", "--base", base, "--owned", "src", "--log", dossier, "--agent", "P2 (ses_y)"])
        check("no new commits is flagged", rc == 1 and "NO NEW COMMITS" in out and "no-commits" in out)
        check("the flagged return is logged as flagged", "- P2 (ses_y) RETURNED: NO NEW COMMITS" in open(dossier, encoding="utf-8").read())
        check("an owned directory counts its .rs files for stubs", "STUBS_LEFT: 2" in out or "STUBS_LEFT: 2 (" in out)

        # --- a stub body left in TypeScript and C#; a test double is no stub; the repository's own placeholder ---
        git(root, "checkout", "-q", "-b", "feat/ts", base)
        put(root, "src/voice.ts", "export function start(): string {\n  throw new Error(\"not implemented: start\")\n}\n"
                                  "// throw new Error('not implemented: in a comment')\nexport function end(): number {\n  return 1\n}\n")
        put(root, "src/voice.spec.ts", "const sender = { send: () => { throw new Error('not implemented') } }\n")
        put(root, "src/Store.cs", "public int Count() => throw new NotImplementedException();\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "P3: fill end")
        ts_args = ["--root", root, "--branch", "feat/ts", "--base", base, "--owned", "src/voice.ts,src/voice.spec.ts,src/Store.cs"]
        rc, out = call(ts_args)
        check("a stub body left in a TypeScript and a C# file is counted, and it flags the return",
              rc == 1 and "FLAGGED stubs" in out and "STUBS_LEFT: 2 (" in out and "src/voice.ts:1" in out and "src/Store.cs:1" in out)
        left = next((line for line in out.splitlines() if line.startswith("STUBS_LEFT:")), "")
        check("a test double that throws `not implemented` is no stub, and its file is not counted",
              "voice.spec.ts" not in left and "in 2 owned source file(s)" in left)
        put(root, "src/voice.ts", "export function start(): string {\n  throw new Error(\"TODO start\")\n}\n")
        put(root, ".agentic/stubs.json", json.dumps({"typescript": {"placeholder": "throw new Error(\"TODO {name}\")"}}))
        rc, out = call(["--root", root, "--branch", "feat/ts", "--base", base, "--owned", "src/voice.ts"])
        check("the placeholder of the repository's `.agentic/stubs.json` is a stub body", "STUBS_LEFT: 1 (src/voice.ts:1)" in out)
        os.remove(os.path.join(root, ".agentic", "stubs.json"))
        os.rmdir(os.path.join(root, ".agentic"))
        git(root, "checkout", "-q", "--", "src/voice.ts")
        rc, out = call(["--root", root, "--branch", "feat/ts", "--base", base, "--owned", "src/voice.spec.ts"])
        check("with no owned source file of a stub language the line says not checked", "STUBS_LEFT: not checked" in out)
        import materialise_stubs
        check("every placeholder that materialise_stubs.py writes is a stub body here",
              set(materialise_stubs.DEFAULT_PLACEHOLDER) == set(STUB_BODY)
              and all(re.search(STUB_BODY[lang], text.replace("{name}", "x"))
                      for lang, text in materialise_stubs.DEFAULT_PLACEHOLDER.items()))
        git(root, "checkout", "-q", "feat/empty")

        # --- a report claiming a run its tools cannot make ---
        agents = os.path.join(tmp, "agents")
        put(agents, "writer.md", "---\nname: writer\ntools: Read, Grep, Write\n---\nbody\n")
        put(agents, "builder.md", "---\nname: builder\ntools: Read, Bash, Edit\n---\nbody\n")
        put(tmp, "claim.md", "Wrote the tests.\nI ran cargo test, 12 passed.\n")
        put(tmp, "quiet.md", "Wrote the tests.\n> 12 passed (quoted from the brief)\n```\nexit code 0\n```\n")
        check("agent_tools reads the tools: line", agent_tools("writer", "claude", agents) == ["Read", "Grep", "Write"])
        check("unknown kinds and hosts have no tool list", agent_tools("writer", "other", agents) is None and agent_tools("nope", "claude", agents) is None)
        check("shell_claims finds a test run and skips quotes and fences",
              shell_claims("ran pytest\nexit code 1") == ["a test run", "an exit code"] and shell_claims("> 12 passed\n```\nexit code 0\n```\n") == [])
        # --- #799: the base worktree moved while the agent ran ---
        _, p1_head = git(root, "rev-parse", "HEAD")
        _, p1_branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
        guard = ["--root", root, "--branch", p1_branch, "--base", base, "--guard-root", root]
        rc, out = call(guard + ["--guard-head", p1_head, "--guard-branch", p1_branch])
        check("an unmoved base worktree is not flagged base-moved", "base-moved" not in out.splitlines()[0])
        rc, out = call(guard + ["--guard-head", "0" * 40, "--guard-branch", p1_branch])
        check("a base worktree whose HEAD changed is flagged base-moved",
              "base-moved" in out.splitlines()[0] and "BASE-MOVED" in out)
        rc, out = call(guard + ["--guard-head", p1_head, "--guard-branch", "feat/elsewhere"])
        check("a base worktree on another branch is flagged base-moved", "base-moved" in out.splitlines()[0])
        rc, out = call(["--root", root, "--branch", p1_branch, "--base", base, "--guard-root", root])
        check("--guard-root without --guard-head is a usage error", rc == 2)
        report_args = ["--root", root, "--branch", "feat/p1", "--base", base]
        global AGENTS_DIR
        saved_dir, AGENTS_DIR = AGENTS_DIR, agents
        try:
            def with_report(kind: str, name: str) -> tuple[int, str]:
                return call(report_args + ["--report", os.path.join(tmp, name), "--kind", kind])
            rc, out = with_report("writer", "claim.md")
            check("a Write-only agent claiming a test run is flagged",
                  "UNVERIFIED: writer claims a test run but has no Bash; re-run it yourself" in out and "unverified" in out.splitlines()[0])
            rc, out = with_report("builder", "claim.md")
            check("the same claim from an agent with Bash is clean", "UNVERIFIED: none" in out and "unverified" not in out.splitlines()[0])
            rc, out = with_report("writer", "quiet.md")
            check("no claim is clean, quotes and fences included", "UNVERIFIED: none" in out)
        finally:
            AGENTS_DIR = saved_dir

        # --- porcelain -z: modified and untracked paths at the first
        # --- directory level parse whole, first character included ---
        check("porcelain -z records split on NUL, the rename original skipped",
              parse_porcelain_z("R  new_name.rs\0old_name.rs\0?? src/x.rs\0 M y.rs\0")
              == ["new_name.rs", "src/x.rs", "y.rs"])
        git(root, "checkout", "-q", "-b", "feat/porcelain", base)
        put(root, "Source/Tests/X.cs", "a\n")
        put(root, "Infrastructure/tests/plan_counts.sh", "b\n")
        put(root, "src/lib.rs", "pub fn a() -> u8 { 1 }\n")
        git(root, "commit", "-q", "-am", "P1: fill a")
        rc, out = call(["--root", root, "--branch", "feat/porcelain", "--base", base,
                        "--owned", "Source,Infrastructure,src"])
        check("an untracked and a modified path at the first directory level keep their first character",
              "tree: dirty, 2 path(s): Infrastructure/tests/plan_counts.sh, Source/Tests/X.cs" in out
              and "TOUCHED_BEYOND: none" in out)
        git(root, "clean", "-qfd")

        # --- a shared worktree: the sibling's paths are not this author's ---
        git(root, "checkout", "-q", "-b", "feat/shared", base)
        put(root, "src/lib.rs", "pub fn a() -> u8 { 1 }\npub fn b() -> u8 { 2 }\n")
        git(root, "commit", "-q", "-am", "P1: fill both")
        put(root, "src/sibling.rs", "pub fn s() {}\n")
        rc, out = call(["--root", root, "--branch", "feat/shared", "--base", base,
                        "--owned", "src/lib.rs", "--shared-tree", "src/sibling.rs"])
        check("a sibling author's paths are not this author's TOUCHED_BEYOND",
              "TOUCHED_BEYOND: none" in out and "shared-tree: 1 path(s)" in out)
        check("a sibling's dirty file does not dirty this author's tree", "tree dirty" not in out)
        check("the shared-tree return is clean", rc == 0)

        # --- CONTRACT_HASH: the payload's CONTRACT block, the composer's recipe ---
        block_payload = ("TASK: implement\nCONTRACT: |\n  # path: contract/c.rs\n  pub fn a() -> u8;\n\n"
                         "OWNED_PATHS: src/lib.rs\n")
        put(tmp, "p-block.md", block_payload)
        put(tmp, "p-block-outside.md", block_payload.replace("TASK: implement", "TASK: implement now"))
        put(tmp, "p-block-inside.md", block_payload.replace("u8;", "u16;"))
        block_hash = ph.contract_hash("# path: contract/c.rs\npub fn a() -> u8;\n")

        def with_block(name: str, **extra: str) -> tuple[int, str]:
            block_path = os.path.join(tmp, name)
            with open(block_path, "rb") as fh:
                block_sha = hashlib.sha256(fh.read()).hexdigest()
            argv = ["--root", root, "--branch", "feat/shared", "--base", base,
                    "--owned", "src/lib.rs", "--shared-tree", "src/sibling.rs",
                    "--contract-hash", block_hash, "--payload", block_path,
                    "--payload-sha256", block_sha]
            for key, value in extra.items():
                argv += ["--" + key.replace("_", "-"), value]
            return call(argv)

        rc, out = with_block("p-block.md", contract_files="contract/c.rs")
        check("the CONTRACT block hash is the composer's canonical recipe",
              f"contract hash: stable ({block_hash[:8]})" in out)
        check("contract files matching the stamp are not flagged", "contract files:" not in out)
        rc, out = with_block("p-block-outside.md")
        check("payload bytes changed outside CONTRACT raise no HASH-FLAG", "contract hash: stable" in out)
        rc, out = with_block("p-block-inside.md")
        check("a one-byte edit inside the CONTRACT block always flags",
              "contract hash: CHANGED" in out and "hash" in out.splitlines()[0])
        # --- #878: a CONTRACT field naming a staged surface file verifies with the composer's recipe ---
        surf_rel = "contract-support/surface-x.md"
        put(os.path.join(tmp, ".agent-staging"), surf_rel, "<!-- stage_surface: contract/c.rs @ abc lines 1-1 of 1 -->\npub fn a() -> u8;\n")
        surf_abs = os.path.join(tmp, ".agent-staging", surf_rel)
        surf_hash = contract_digest(root, [surf_abs])
        put(tmp, "p-surf.md", "TASK: unit\nCONTRACT: %s (staged — read it whole)\nOWNED_PATHS: src/lib.rs\n" % surf_abs)
        surf_sha = hashlib.sha256(open(os.path.join(tmp, "p-surf.md"), "rb").read()).hexdigest()
        surf_argv = ["--root", root, "--branch", "feat/shared", "--base", base, "--owned", "src/lib.rs",
                     "--shared-tree", "src/sibling.rs", "--contract-hash", surf_hash,
                     "--payload", os.path.join(tmp, "p-surf.md"), "--payload-sha256", surf_sha]
        rc, out = call(surf_argv)
        check("a surface-path payload whose file did not change verifies clean (#878)",
              "contract hash: stable" in out and "HASH CHANGED" not in out)
        put(os.path.join(tmp, ".agent-staging"), surf_rel, "<!-- stage_surface: contract/c.rs @ abc lines 1-1 of 1 -->\npub fn a() -> u16;\n")
        rc, out = call(surf_argv)
        check("a surface-path payload whose file changed still flags HASH CHANGED (#878)",
              "contract hash: CHANGED" in out and "hash" in out.splitlines()[0])
        rc, out = with_block("p-block.md", contract_files="src/lib.rs")
        check("stub files that moved after the stamp are named",
              "contract files: differ from the stamped contract" in out
              and "contract-files" in out.splitlines()[0])
        rc, _ = call(["--root", root, "--branch", "feat/shared", "--base", base,
                      "--owned", "src", "--contract-hash", "a" * 64, "--contract-files", "contract"])
        check("a directory in --contract-files is refused as the composer refuses it", rc == 2)
        check("extract_contract_block de-indents and stops at the next field",
              ph.contract_hash(ph.extract_contract_block("CONTRACT: |\n  a\n\n  b\n\nNEXT: x\n"))
              == ph.contract_hash("a\n\nb\n"))

        # --- #257: a report must echo the payload's last line; a cut read is flagged ---
        pl = os.path.join(tmp, "pl.md"); open(pl, "w").write("TASK: x\nOWNED_PATHS: src/lib.rs\nEND: last line here\n")
        plsha = hashlib.sha256(open(pl, "rb").read()).hexdigest()
        for name, body, want in (("whole.md", "PAYLOAD-LAST: END: last line here\nDone.\n", "whole"),
                                 ("cut.md", "Done, nothing to change.\n", "UNREAD"),
                                 ("says.md", "PAYLOAD-UNREAD: Read returned a note pointing at ctx_search\n", "UNREAD")):
            put(tmp, name, body)
            rc, out = call(["--root", root, "--branch", "feat/empty", "--base", base, "--payload", pl, "--payload-sha256", plsha,
                            "--report", os.path.join(tmp, name), "--kind", "writer"])
            check(f"#257: payload read {want} for {name}", f"payload read: {want}" in out and (("payload-unread" in out.splitlines()[0]) == (want == "UNREAD")))
        rc, out = call(["--payload", pl, "--payload-last", "END: last line here"])
        rc2, out2 = call(["--payload", pl, "--payload-last", "UNREAD: a note"])
        check("#257: --payload-last checks a reviewer's echo", rc == 0 and "whole" in out and rc2 == 1 and "UNREAD" in out2)

        # --- #403: a payload ends in a unique PAYLOAD-END sentinel; only that exact line proves a read ---
        sent = "PAYLOAD-END: P1 1a2b3c4d"
        ps = os.path.join(tmp, "ps.md"); open(ps, "w").write("JIRA_KEY: PROJ-1\nBRANCH: feat/PROJ-1\nSTANDARDS: skills/standards\n" + sent + "\n")
        pssha = hashlib.sha256(open(ps, "rb").read()).hexdigest()
        for name, body, want in (("s-ok.md", f"PAYLOAD-LAST: {sent}\nDone.\n", "whole"),
                                 ("s-std.md", "PAYLOAD-LAST: STANDARDS: skills/standards\n", "UNREAD"),
                                 ("s-key.md", "PAYLOAD-LAST: PROJ-1\n", "UNREAD"),
                                 ("s-prose.md", f"PAYLOAD-LAST: STANDARDS: skills/standards\nThe last line is {sent}\n", "UNREAD")):
            put(tmp, name, body)
            rc, out = call(["--root", root, "--branch", "feat/empty", "--base", base, "--payload", ps, "--payload-sha256", pssha,
                            "--report", os.path.join(tmp, name), "--kind", "writer"])
            check(f"#403: sentinel read {want} for {name}",
                  f"payload read: {want}" in out and (("payload-unread" in out.splitlines()[0]) == (want == "UNREAD"))
                  and (want == "whole" or sent in out))
        rc, out = call(["--payload", ps, "--payload-last", sent])
        rc2, out2 = call(["--payload", ps, "--payload-last", "PROJ-1"])
        check("#403: --payload-last accepts the sentinel and refuses another line, naming the sentinel",
              rc == 0 and rc2 == 1 and sent in out2)
        pd = os.path.join(tmp, "pd.md"); open(pd, "w").write(f"NOTE: x {sent} y\n{sent}\n")
        rc, out = call(["--payload", pd, "--payload-last", sent])
        check("#403: a sentinel repeated in the payload proves nothing", rc == 1)

        # --- --mode fix: a fix return carries SWEEP: lines whose counts add up ---
        for name, body, want in (
                ("sw-ok.md", "SWEEP: helper call — code_callers load_rows — 4 sites: 3 fixed, 1 not applicable\n", True),
                ("sw-none.md", "SWEEP: none — a typo in one docstring, no second site\n", True),
                ("sw-missing.md", "Fixed it.\n", False),
                ("sw-sum.md", "SWEEP: x — grep y — 5 sites: 3 fixed, 1 not applicable\n", False),
                ("sw-parse.md", "SWEEP: x — grep y — several sites\n", False),
                ("sw-noreason.md", "SWEEP: none —\n", False)):
            put(tmp, name, body)
            rc, out = call(["--root", root, "--branch", "feat/empty", "--base", base,
                            "--report", os.path.join(tmp, name), "--kind", "writer", "--mode", "fix"])
            check(f"--mode fix: {name} {'accepted' if want else 'refused'}",
                  (("SWEEP: REFUSED" in out) != want) and (("sweep" in out.splitlines()[0]) != want))
        put(tmp, "sw-open.md", "SWEEP: x — grep y — 2 sites: 1 fixed, 1 not applicable\nSWEEP-OPEN: tests/a.py:9 — not this package's\n")
        rc, out = call(["--root", root, "--branch", "feat/empty", "--base", base,
                        "--report", os.path.join(tmp, "sw-open.md"), "--kind", "writer", "--mode", "fix"])
        check("--mode fix: SWEEP-OPEN lines are echoed", "SWEEP-OPEN: tests/a.py:9 — not this package's" in out)
        check("sweep summary counts the sites", sweep_summary(
            "SWEEP: a — grep a — 4 sites: 3 fixed, 1 not applicable\nSWEEP: b — grep b — 3 sites: 2 fixed, 1 not applicable\n")
            == "SWEEP: 2 pattern(s), 7 sites, 5 fixed" and sweep_summary("SWEEP: none — one typo\n") == "SWEEP: none")
        rc, out = call(["--root", root, "--branch", "feat/empty", "--base", base,
                        "--report", os.path.join(tmp, "sw-missing.md"), "--kind", "writer"])
        for name, body, want in (("lint-ok.md", "LINT: pass — oxlint over src/a.ts, 0 errors\n", False),
                                 ("lint-bad.md", "LINT: fail — no-nested-ternary at src/a.ts:12\n", True),
                                 ("lint-exit.md", "LINT: exit 1\n", True),
                                 ("lint-none.md", "Fixed it.\n", False)):
            put(tmp, name, "SWEEP: none — one site\n" + body)
            rc, out = call(["--root", root, "--branch", "feat/empty", "--base", base,
                            "--report", os.path.join(tmp, name), "--kind", "writer", "--mode", "fix"])
            check(f"#879: {name} {'is flagged' if want else 'is not flagged'} as a failing lint",
                  (("LINT: FAILED" in out) == want) and (("lint" in out.splitlines()[0]) == want))
        check("build mode never asks for a SWEEP line", "SWEEP" not in out)

        # --- --uncommitted: a drafter writes its owned files and never commits ---
        git(root, "checkout", "-q", "feat/empty")
        if os.path.exists(os.path.join(root, "src/sibling.rs")):
            os.remove(os.path.join(root, "src/sibling.rs"))
        put(root, "docs/adr/0001-x.md", "adr\n")
        ub = ["--root", root, "--branch", "feat/empty", "--base", base, "--uncommitted"]
        rc, out = call(ub + ["--owned", "docs/adr/0001-x.md", "--print-line", "--agent", "D1"])
        check("--uncommitted: an owned file written and not committed is clean",
              rc == 0 and "verdict: clean" in out and "1 file(s) written, uncommitted" in out)
        rc, out = call(ub + ["--owned", "docs/adr/0001-x.md,docs/adr/0002-y.md"])
        check("--uncommitted: an owned file never written is flagged", rc == 1 and "missing-owned" in out.splitlines()[0])
        put(root, "docs/other.md", "x\n")
        rc, out = call(ub + ["--owned", "docs/adr"])
        check("--uncommitted: a path outside TARGET_PATHS is still flagged", rc == 1 and "touched-beyond" in out.splitlines()[0])
        os.remove(os.path.join(root, "docs/other.md"))
        os.remove(os.path.join(root, "docs/adr/0001-x.md"))

        # --- #293: paths the orchestrator dirtied are not the drafter's ---
        put(root, ".discovery/dossier.md", "# dossier\n")
        put(root, "docs/adr/0009-amend.md", "adr\n")
        git(root, "add", ".discovery/dossier.md", "docs/adr/0009-amend.md")
        git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "tracked")
        base2 = git(root, "rev-parse", "HEAD")[1]
        put(root, ".discovery/dossier.md", "# dossier\n## Build log\nWORKFLOW: x\n")
        put(root, "docs/adr/0009-amend.md", "adr amended\n")
        snap = os.path.join(tmp, "baseline.json")
        rc, out = call(["--root", root, "--snapshot", snap])
        check("#293: --snapshot records the dirty paths", rc == 0 and "2 dirty path(s)" in out)
        ud = ["--root", root, "--branch", "feat/empty", "--base", base2, "--uncommitted", "--owned", "docs/adr/0010-new.md"]
        put(root, "docs/adr/0010-new.md", "new adr\n")
        rc, out = call(ud + ["--preexisting", snap])
        check("#293: dirty-at-launch paths the drafter never touched are clean",
              rc == 0 and "verdict: clean" in out and "TOUCHED_BEYOND: none" in out)
        rc, out = call(ud)
        check("#293: without a baseline the orchestrator's paths still flag", rc == 1 and "touched-beyond" in out.splitlines()[0])
        put(root, "docs/adr/0009-amend.md", "adr amended\ndrafter scribble\n")
        rc, out = call(ud + ["--preexisting", snap])
        check("#293: a dirty-at-launch path the drafter changed is still flagged",
              rc == 1 and "touched-beyond" in out.splitlines()[0] and "0009-amend" in out)
        put(root, "docs/adr/0009-amend.md", "adr amended\n")
        put(root, "src/stray.rs", "x\n")
        rc, out = call(ud + ["--preexisting", snap])
        check("#293: a stray drafter write outside TARGET_PATHS is still flagged",
              rc == 1 and "touched-beyond" in out.splitlines()[0] and "src/stray.rs" in out)
        os.remove(os.path.join(root, "src/stray.rs"))
        put(root, ".discovery/dossier.md", "# dossier\n## Build log\nWORKFLOW: x\nmore\n")
        rc, out = call(ud + ["--preexisting", snap, "--orchestrator-paths", ".discovery/dossier.md"])
        check("#293: --orchestrator-paths excludes a path the orchestrator wrote during the run",
              rc == 0 and "verdict: clean" in out)
        git(root, "reset", "-q", "--hard", "HEAD~1")
        git(root, "clean", "-qfd", "docs", ".discovery")

        # --- #230: the first porcelain entry keeps its leading status space ---
        git(root, "checkout", "-q", "-b", "feat/first-entry", base)
        put(root, "docs/adr/0003-z.md", "v1\n")
        put(root, "aa_staged.md", "s1\n")
        git(root, "add", "docs/adr/0003-z.md", "aa_staged.md")
        git(root, "commit", "-q", "-m", "seed tracked files")
        seeded = git(root, "rev-parse", "HEAD")[1]
        put(root, "docs/adr/0003-z.md", "v2\n")
        check("a modified-unstaged first entry ( M) keeps its whole path",
              porcelain_paths(root) == ["docs/adr/0003-z.md"])
        rc, out = call(["--root", root, "--branch", "feat/first-entry", "--base", seeded, "--uncommitted",
                        "--owned", "docs/adr/0003-z.md"])
        check("a Write-only author who edited one existing owned file is clean",
              rc == 0 and "verdict: clean" in out and "touched-beyond" not in out.splitlines()[0])
        git(root, "checkout", "-q", "--", "docs/adr/0003-z.md")
        put(root, "aa_staged.md", "s2\n")
        git(root, "add", "aa_staged.md")
        check("a staged first entry (M ) keeps its whole path", porcelain_paths(root) == ["aa_staged.md"])
        git(root, "reset", "-q", "--hard", seeded)
        put(root, "aa_new.md", "n\n")
        check("an untracked first entry (??) keeps its whole path", porcelain_paths(root) == ["aa_new.md"])
        os.remove(os.path.join(root, "aa_new.md"))

        # --- #392: a census-edit author stays on the census paths and edits in place ---
        census_body = "".join("check %d\n" % i for i in range(40))
        put(root, "tests/census/test_pin.py", census_body)
        put(root, "tests/census/test_other.py", census_body)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "census base")
        cbase = git(root, "rev-parse", "HEAD")[1]
        cargs = ["--root", root, "--branch", git(root, "rev-parse", "--abbrev-ref", "HEAD")[1], "--base", cbase,
                 "--uncommitted", "--census-paths", "tests/census/test_pin.py"]
        put(root, "tests/census/test_pin.py", census_body.replace("check 3\n", "check three\n").replace("check 9\n", "check nine\n"))
        rc, out = call(cargs)
        check("#392 a scoped in-place census edit is clean", rc == 0 and "verdict: clean" in out and "edited in place" in out)
        put(root, "tests/census/test_pin.py", "".join("rewritten %d\n" % i for i in range(40)))
        rc, out = call(cargs)
        check("#392 a whole-file rewrite of a census path is flagged", rc == 1 and "whole-file-rewrite" in out and "FLAGGED" in out.splitlines()[0])
        put(root, "tests/census/test_pin.py", census_body.replace("check 3\n", "check three\n"))
        put(root, "tests/census/test_other.py", census_body.replace("check 4\n", "check four\n"))
        rc, out = call(cargs)
        check("#392 an edit beyond the census paths is TOUCHED_BEYOND", rc == 1 and "touched-beyond" in out.splitlines()[0] and "test_other.py" in out)
        git(root, "checkout", "-q", "--", "tests/census")
        rc, out = call(["--root", root, "--branch", git(root, "rev-parse", "--abbrev-ref", "HEAD")[1], "--base", cbase,
                        "--uncommitted", "--census-paths", "tests/census/test_missing.py"])
        check("#392 a census path that is not in the base tree is flagged", rc == 1 and "census-path" in out)

        # --- LRN-0174: a whole-file rewrite is diffed against the staged copy before any suite run ---
        staged_path = os.path.join(tmp, "staged_suite.sh")
        put(root, "tests/census/test_pin.py", census_body.replace("check 3\n", "check 3\ncheck 3b\n"))
        with open(staged_path, "w", encoding="utf-8") as fh:
            fh.write(census_body)
        sargs = ["--root", root, "--branch", git(root, "rev-parse", "--abbrev-ref", "HEAD")[1], "--base", cbase,
                 "--uncommitted", "--owned", "tests/census/test_pin.py", "--staged-copy", "tests/census/test_pin.py=" + staged_path]
        rc, out = call(sargs)
        check("LRN-0174: a rewrite that only adds lines keeps every staged line", rc == 0 and "STAGED-COPY: 1 rewrite" in out)
        put(root, "tests/census/test_pin.py", census_body.replace("check 3\n", "check  3\n"))
        rc, out = call(sargs)
        check("LRN-0174: a corrupted preserved line is flagged staged-delta", rc == 1 and "staged-delta" in out.splitlines()[0] and "check 3" in out)
        rc, out = call(sargs + ["--staged-allow", "1"])
        check("LRN-0174: a sanctioned edit within the allowance is clean", rc == 0 and "STAGED-COPY: 1 rewrite" in out)
        git(root, "checkout", "-q", "--", "tests/census")

        # --- unusable input ---
        git(root, "checkout", "-q", "feat/empty")
        # --print-line echoes the RETURNED line and writes nothing
        before = open(dossier, encoding="utf-8").read()
        rc, out = call(["--root", root, "--branch", "feat/empty", "--base", base, "--owned", "src", "--print-line", "--agent", "P3 (agent a1b2)"])
        check("--print-line echoes the RETURNED line first, the verdict second",
              "RETURNED-LINE: P3 (agent a1b2) RETURNED: NO NEW COMMITS" in out
              and out.splitlines()[0].startswith("RETURNED-LINE:") and out.splitlines()[1].startswith("verdict:"))
        check("--print-line writes no log", open(dossier, encoding="utf-8").read() == before)
        rc, _ = call(["--root", root, "--branch", "b", "--base", base, "--print-line"])
        check("--print-line without --agent is unusable input", rc == 2)
        rc, _ = call(["--root", tmp, "--branch", "b", "--base", base])
        check("a non-repo root is unusable input", rc == 2)
        rc, _ = call(["--root", root, "--branch", "b", "--base", "deadbeef"])
        check("an unknown base is unusable input", rc == 2)
        for bad in (["--contract-hash", "ab"], ["--log", dossier]):
            rc, _ = call(["--root", root, "--branch", "b", "--base", base, *bad])
            check(f"{bad[0]} without its companions is unusable input", rc == 2)

        # --- #868: a return that relaxes a contract member's input to optional ---
        with tempfile.TemporaryDirectory() as t2:
            r2 = os.path.join(t2, "r")
            os.makedirs(r2)
            git(t2, "init", "-q", r2)
            for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
                git(r2, "config", key, value)
            ts0 = ("/** d */\nexport function send(a: string, b: boolean): void {\n  return;\n}\n"
                   "/** d */\nexport function helper(x: number): number {\n  return x;\n}\n"
                   "/** d */\nexport interface Opts {\n  /** d */\n  flag: boolean;\n}\n"
                   "/** d */\nexport const schema = z.object({\n  a: z.string(),\n});\n")
            py0 = '"""m"""\n\n\ndef fetch(a, b):\n    """d"""\n    return a\n'
            put(r2, "src/m.ts", ts0)
            put(r2, "src/m.py", py0)
            put(r2, "dossier.md", "---\nid: W-9\n---\n\n# T\n\n## Contract\n\n### src/m.ts\n\n```ts\n"
                 "/** d */\nexport function send(a: string, b: boolean): void;\n/** d */\nexport interface Opts {\n  /** d */\n  flag: boolean;\n}\n"
                 "/** d */\nexport const schema: unknown;\n```\n\n### src/m.py\n\n```python\ndef fetch(a, b):\n    \"\"\"d\"\"\"\n    ...\n```\n\n## Build log\n")
            git(r2, "add", "-A")
            git(r2, "commit", "-q", "-m", "base")
            _, b2 = git(r2, "rev-parse", "HEAD")
            dfile = os.path.join(r2, "dossier.md")
            cs2 = _load("contract_surface")
            syms = cs2.surface(r2, dfile, declared_only=True)["symbols"]
            check("#868: the contract members come from the dossier", {"send", "Opts.flag", "schema", "fetch"} <= {x["name"] for x in syms})

            def relax(old: str, new: str, path: str = "src/m.ts", waive: dict | None = None) -> list[str]:
                git(r2, "reset", "-q", "--hard", b2)
                put(r2, path, open(os.path.join(r2, path), encoding="utf-8").read().replace(old, new))
                git(r2, "commit", "-q", "-am", "relax")
                return optional_input_findings(r2, b2, syms, waive)[0]

            hit = relax("send(a: string, b: boolean)", "send(a: string, b?: boolean)")
            check("#868: `?:` added to a contract member's input is flagged with file:line and member",
                  len(hit) == 1 and hit[0].startswith("src/m.ts:2 send") and "`?:`" in hit[0])
            check("#868: the same `?:` on a non-contract function is not flagged",
                  not relax("helper(x: number)", "helper(x?: number)"))
            check("#868: a parameter default added to a contract function is flagged",
                  len(relax("send(a: string, b: boolean)", "send(a: string, b: boolean = false)")) == 1)
            check("#868: `?:` added to a contract interface property is flagged",
                  any("Opts.flag" in f for f in relax("flag: boolean;", "flag?: boolean;")))
            check("#868: zod `.optional()` added is flagged",
                  any("schema" in f and ".optional()" in f for f in relax("z.string()", "z.string().optional()")))
            check("#868: zod `.default(` added is flagged", bool(relax("z.string()", "z.string().default('x')")))
            check("#868: zod `.nullish()` added is flagged", bool(relax("z.string()", "z.string().nullish()")))
            check("#868: a Python parameter default added is flagged",
                  any("fetch" in f for f in relax("def fetch(a, b):", "def fetch(a, b=None):", "src/m.py")))
            check("#868: a Python `Optional[...]` annotation added is flagged",
                  bool(relax("def fetch(a, b):", "def fetch(a, b: Optional[int]):", "src/m.py")))
            check("#868: a Python `| None` annotation added is flagged",
                  bool(relax("def fetch(a, b):", "def fetch(a, b: int | None):", "src/m.py")))
            check("#868: a body default is not an input default",
                  not relax("  return;", "  const c = 1;\n  return;"))
            check("#868: a tightening (optional removed) is not flagged", not relax("a: string, b: boolean", "a: string, c: boolean"))
            f2, w2 = (lambda: (relax("send(a: string, b: boolean)", "send(a: string, b?: boolean)", waive={"send": "AGENTS.md: only library inputs may be optional"}),
                               optional_input_findings(r2, b2, syms, {"send": "AGENTS.md: only library inputs may be optional"})[1]))()
            check("#868: a cited ruling waives the member and the ruling is printed",
                  not f2 and w2 and "AGENTS.md: only library inputs may be optional" in w2[0])
            relax("send(a: string, b: boolean)", "send(a: string, b?: boolean)")
            rc, out = call(["--root", r2, "--branch", "master", "--base", b2, "--owned", "src", "--dossier-id", dfile])
            check("#868: the return is flagged optional-input end to end", "OPTIONAL-INPUT: src/m.ts:2 send" in out and "optional-input" in out.splitlines()[0])
            rc, out = call(["--root", r2, "--branch", "master", "--base", b2, "--owned", "src", "--dossier-id", dfile,
                            "--optional-ok", "send=AGENTS.md: only library inputs may be optional"])
            check("#868: --optional-ok with a cited ruling clears the flag", "optional-input" not in out.splitlines()[0] and "waived by ruling" in out)
            rc, _ = call(["--root", r2, "--branch", "master", "--base", b2, "--optional-ok", "send="])
            check("#868: --optional-ok without a citation is unusable input", rc == 2)

    check("noticed: a line, a free-text line and bullets under a bare heading, as the review keeper labels them",
          noticed_lines("done\nNOTICED: `src/a.ts:4` — Bug — the last row is lost\n6. `NOTICED:` — the stub names a gone type\n"
                        "**NOTICED:**\n\n- src/b.ts:9 — two writers\n- none\n- GAP: none\n- not a noticed bullet\n", "P1")
          == ["NOTICED: src/a.ts:4 — bug — the last row is lost (P1)", "NOTICED (P1): the stub names a gone type",
              "NOTICED: src/b.ts:9 — unclassified — two writers (P1)"])
    check("noticed: none, a template and prose about the rule are no line",
          noticed_lines("NOTICED: none\nNOTICED: none.\n- `NOTICED:` — none\nNOTICED: nothing else\n"
                        "NOTICED: <path:line> — <kind> — <what is wrong>\nI will write NOTICED lines.", "P1") == [])
    with tempfile.TemporaryDirectory() as tmp:
        tree = os.path.join(tmp, "tree")
        os.makedirs(os.path.join(tree, "src"))
        for a in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"]):
            git(tree, *a)

        def commit(rel: str, text: str, subject: str) -> str:
            put(tree, rel, text)
            git(tree, "add", "-A")
            git(tree, "commit", "-q", "-m", subject)
            return git(tree, "rev-parse", "HEAD")[1]
        start = commit("src/a.ts", "a\n", "base")
        commit("src/a.ts", "b\n", "fix(a): keep the last row")
        dossier, rep = os.path.join(tmp, "W-001.md"), os.path.join(tmp, "P1.txt")
        put(tmp, "W-001.md", "---\nid: W-001\n---\n\n## Build log\n\n- NOTICED: src/a.ts:1 — bug — the last row is lost\n")
        put(tmp, "P1.txt", "done\nNOTICED: src/z.ts:2 — dead-code — nothing calls it\n")
        argv = ["--root", tree, "--branch", "main", "--base", start, "--owned", "src", "--print-line", "--agent", "P1",
                "--report", rep, "--kind", "implementer", "--log-noticed", dossier, "--noticed-fixed", "src/a.ts:1"]
        rc, out = call(argv)
        text = open(dossier, encoding="utf-8").read()
        check("--log-noticed appends the report's NOTICED lines and, for a clean fix, the NOTICED-FIXED line",
              rc == 0 and "LOGGED-LINES: build log: 2 line(s) written" in out
              and "- NOTICED: src/z.ts:2 — dead-code — nothing calls it (P1)\n" in text
              and re.search(r"- NOTICED-FIXED: src/a\.ts:1 — [0-9a-f]{10} fix\(a\): keep the last row\n", text) is not None)
        rc, out = call(argv)
        check("--log-noticed a second time writes nothing", "0 line(s) written, 2 already there" in out and open(dossier, encoding="utf-8").read() == text)
        put(tmp, "P1.txt", "GAP: the second criterion needs a member\n")
        put(tmp, "W-001.md", "---\nid: W-001\n---\n\n## Build log\n\n- NOTICED: src/a.ts:1 — bug — the last row is lost\n")
        rc, out = call(argv)
        check("a fix that reports a gap logs no NOTICED-FIXED line, and says so",
              "no NOTICED-FIXED line for src/a.ts:1" in out and "NOTICED-FIXED:" not in open(dossier, encoding="utf-8").read())
        put(tmp, "P1.txt", "NOTICED: src/z.ts:2 — dead-code — nothing calls it\n")
        rc, out = call([a if a != dossier else os.path.join(tmp, "gone.md") for a in argv])
        check("a build log that cannot be written is said and is no flag", rc == 0 and "not written" in out)

    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
