#!/usr/bin/env python3
"""Split a change into review shards one reviewer can read in one pass, and say which passes and question sets are due on each.

A Phase 7 reviewer has one pass and a fixed number of steps. On a change of a few hundred lines
that is enough. On a change of several thousand lines the same reviewer reads a part, reports
the rest as `UNREACHED` or, worse, reports nothing, and the review looks complete. This script
makes the review grow with the change: it partitions the changed files into shards of bounded
size, and a small fixed number of reviewers read each shard once, with that shard's diff. Each
reviewer has a focus (a pass: `defects`, `design`) and answers the question sets of that focus.
The cost of a review is the number of passes times the number of shards: two per shard in the
`standard` layout. The partition is by directory, so a shard holds files that belong together,
and it is the same on every run.

# Usage

    review_shards.py --root DIR --base SHA [--head HEAD] [--add GLOB ...] --out FILE.json --log DOSSIER
    review_shards.py --root DIR --base SHA [--head HEAD] [--add GLOB ...] [--max-lines N] [--max-files N]
    review_shards.py --lens-line PAYLOAD --verdict V --requests N --unreached K [--base-moved] [--document FILE | --objections ID ...] --log DOSSIER
    review_shards.py --coverage DOSSIER
    review_shards.py --selftest

Prints one line per shard, then its files (left out with `--out`, which writes them as JSON:
`shards[].files[]` with `path`, `added` and `gui`), then one summary line:

    s1  34 files  2980 lines  apps/web/lib/media  — defects: correctness security | design: architecture simplicity style performance
      apps/web/lib/media/gate.ts  +310
    s2  19 files  1730 lines  apps/web/components/chat  — defects: correctness | design: architecture simplicity style performance ux
    REVIEW-SHARDS: 2 shards (plan 3fa91c), 53 files, 4710 added lines (limit 25 files, 1500 lines); security s1; ux s2; passes defects design; not sharded: tests 31, docs 4

A left-out file that no other step reads (a document, a binary file, a generated file) is
printed before the summary, one line each, and `--out` lists every left-out file under
`left_out_files`:

    not sharded, and no other step reads them (a product file comes back with --add GLOB):
      docs  prompts/reviewer.md  +212

`--log` appends the summary line to the dossier's Build log: that line is the review plan the
coverage check holds the build to. `--out` and `--log` go together, so the shard file a payload
is composed from is always the plan the log holds. With `--log`, the range starts at that
build log's newest `SYNC: merged <target>@<sha>` commit when one lies between `--base` and
`--head` (`review_signals.change_base`), so the target's merged files are in no shard.

# Coverage: was every shard reviewed

    review_shards.py --coverage DOSSIER

Reads the dossier's Build log. The newest `REVIEW-SHARDS:` line says how many shards are due and
which passes read each one (`passes defects design`). Each return wrote one line there by script (`verify_wave.py`, called by the
`phase7-review` workflow; `--lens-line` writes the same line for a host with no workflow):

    REVIEW-LENS: r1 defects s2@3fa91c — PASS, 0 requests, 0 unreached
    REVIEW-LENS: r1 design s3@3fa91c — incomplete, 0 requests, 4 unreached
    REVIEW-LENS: r1 design s1@3fa91c — CHANGES-REQUIRED, 3 requests, 0 unreached, objections OBJECTION-design-1
    REVIEW-LENS: r1 design s3@3fa91c rest — PASS, 0 requests, 0 unreached
    REVIEW-LENS: r2 design — PASS, 0 requests, 0 unreached

A line names the objections its return filed (`objections <ids>`). `--document FILE` reads them
from the return's review document and writes the `OBJECTION:` line of each before the lens line.
`fact_gate.py` holds the change on those lines, and it demands one for every id a `REVIEW-LENS:`
line names.

The shard number in a line is read from the payload the lens was given, never typed: only a
payload that `compose_payloads.py --review-shard` composed names a shard, because only that
payload's `SCOPE` holds every file of the shard. A check round's payload names none, so its
line counts for no shard. The plan id (`3fa91c`) names the partition: the same shards with the
same files give the same id, and a line counts only for the plan its payload was composed
from. A new plan with other shards starts a new count; the same plan logged twice changes
nothing. A pass on a shard is complete when

- one line of that pass and shard has a verdict (`PASS` or `CHANGES-REQUIRED`) and `0 unreached`, or
- one line read a part (`incomplete` or `CHANGES-REQUIRED` with unreached locations) and a later
  `rest` line (a payload composed with `--scope-rest` on those locations) has a verdict and `0 unreached`.

A lens that died wrote no line; `unread` (it did not read its payload) and `base-moved` (the
base worktree changed under it) are returns that reviewed nothing. Prints one `OPEN` line per
pass that is not complete, then `REVIEW-COVERAGE: 3 of 4 passes complete; open: design s2`,
and exits 1 while one is open. The PR gate (`plan_gates.py`) runs the
same check, so a review that skipped a shard cannot end in a pull request.

# What is sharded

Every file the range `--base..--head` added or changed, except tests, documentation,
lockfiles, binary files and generated files (`.snap`, `.map`, `.min.js`, `.min.css`, `.svg`);
`review_signals.py` owns the test and documentation patterns. `--add GLOB` pulls a
left-out path back in, for a repository whose product is one of those (an `fnmatch` pattern on
the repo-relative path; `*` crosses `/`). Deleted files are not sharded: a lens reads state.

# The partition

1. All files are one group. A group that is within both limits is one shard.
2. A larger group is split by the next directory level. A file that sits directly in the
   group's directory is a part of its own.
3. Neighbouring parts (in path order) are joined again while the joined part stays within both
   limits.

One file over the line limit is a shard of its own. The limits are the repository profile's
`review.shard_lines` (default 1500) and `review.shard_files` (default 25): what one reviewer
reads whole, with the diff, in its steps. The layouts below were measured on one shard of
1,425 added lines in 24 files. `--max-lines` and
`--max-files` show what other limits would give and write nothing: they are refused with `--out`
and `--log`, so the plan a build is held to always uses the profile's limits. More than 99
shards is refused: the plan was too large to review as one change.

# The passes and their question sets

A shard is read by the passes of the layout the profile's `review.depth` names (`LAYOUTS`):
`standard` is `defects` (the sets `correctness` and `security`) and `design` (`architecture`,
`simplicity`, `style`, `performance`, `ux`); `deep` splits `design` into `architecture`,
`simplicity` and `surface`. A pass is one reviewer with a focus. It must answer its sets, and it
may report what it sees outside them. `security` is due on a shard that holds a place
`SECURITY-TRIGGERS` names (`review_signals.security_hits`). `ux` is due on a shard that holds a
path of the profile's `proofs.gui.paths`. When the profile names no such path and the dossier
(`--log`) has a criterion tagged `env: gui`, a screen's file is told by its extension
(`UI_FILES`). `shards[].passes` of the `--out` file names the sets of each pass, and
`compose_payloads.py --set LENS=<pass> --review-shard` writes them into the payload as
`QUESTION_SETS`. The `REVIEW-SHARDS:` line names the passes, and `--coverage` holds the build to
every one of them on every shard. The `tests` and `proof` lenses are not per shard: Phase 7 says
when each is due.

Exit codes: 0 the partition printed, the line written, or the coverage is complete; 1 `--coverage`
found an open lens pass or no shard plan; 2 unusable input (not a git repository, an unknown
base, more than 99 shards, an option that does not go with another).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import review_signals as rs

# Who reads a shard. A layout names the passes. A pass is one reviewer with a focus: the question
# sets it must answer. `security` and `ux` are due only where the shard calls for them (`plan`).
# A reviewer may report outside its focus (references/reviewer-lenses/code.md), so the split
# decides where each one looks first, never who may say what. The profile's `review.depth` chooses
# the layout. Measured on one shard of 1,425 added lines in 24 files: one pass with every set found 3 to 6 problems,
# the two `standard` passes 8 to 11, the four `deep` passes 15.
LAYOUTS = {
    "standard": {"defects": ("correctness", "security"),
                 "design": ("architecture", "simplicity", "style", "performance", "ux")},
    "deep": {"defects": ("correctness", "security"),
             "architecture": ("architecture",),
             "simplicity": ("simplicity",),
             "surface": ("style", "performance", "ux")},
}
DEFAULT_DEPTH = "standard"
CONDITIONAL_SETS = ("security", "ux")
# Every pass name and every question set, once each, in the order the layouts name them.
PASS_LENSES = tuple(dict.fromkeys(name for passes_ in LAYOUTS.values() for name in passes_))
ALL_SETS = tuple(dict.fromkeys(name for sets in LAYOUTS[DEFAULT_DEPTH].values() for name in sets))
LOCKFILES = {"pnpm-lock.yaml", "package-lock.json", "yarn.lock", "bun.lock", "bun.lockb", "Cargo.lock",
             "poetry.lock", "uv.lock", "go.sum", "Gemfile.lock", "composer.lock", "packages.lock.json"}
MAX_SHARDS = 99
DEFAULT_LINES, DEFAULT_FILES = 1500, 25


BINARY = -1
# Files a lens cannot review as text someone wrote: build output and images.
GENERATED = re.compile(r"\.(snap|map|min\.js|min\.css|svg)$")
# Left-out kinds another step reads: Phase 6 referees the tests, the dependency audit reads the lockfiles.
# The other kinds (docs, binary, generated) reach nobody, so the plan prints each such file.
OWNED_ELSEWHERE = ("tests", "lockfiles")
LEFT_SHOWN = 30


def numstat(root: str, base: str, head: str) -> dict[str, int]:
    """Every path the range added or changed, with its added lines (BINARY for a binary file)."""
    out: dict[str, int] = {}
    for line in rs.git(root, "diff", "--numstat", "--no-renames", "--diff-filter=d", f"{base}..{head}").splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            out[parts[2]] = int(parts[0]) if parts[0].isdigit() else BINARY
    return out


def left_out_reason(path: str, added: int = 0) -> str | None:
    if os.path.basename(path) in LOCKFILES:
        return "lockfiles"
    if rs.TEST_PATH.search(path):
        return "tests"
    if rs.DOC_PATH.search(path):
        return "docs"
    if added == BINARY:
        return "binary"
    if GENERATED.search(path):
        return "generated"
    return None


def partition(files: dict[str, int], max_files: int, max_lines: int) -> list[list[str]]:
    """The shards, each a list of paths in path order. Deterministic: the same files give the same shards."""

    def fits(group: list[str]) -> bool:
        return len(group) <= max_files and sum(files[p] for p in group) <= max_lines

    def split(group: list[str], depth: int) -> list[list[str]]:
        if fits(group) or len(group) == 1:
            return [group]
        kids: dict[tuple[int, str], list[str]] = {}
        for p in group:
            parts = p.split("/")
            # a file directly in this directory is a part of its own, listed before the sub-directories
            key = (1, parts[depth]) if depth < len(parts) - 1 else (0, parts[-1])
            kids.setdefault(key, []).append(p)
        pieces: list[list[str]] = []
        for key in sorted(kids):
            pieces.extend(split(kids[key], depth + 1) if key[0] else [kids[key]])
        joined: list[list[str]] = []
        for piece in pieces:
            if joined and fits(joined[-1] + piece):
                joined[-1] = joined[-1] + piece
            else:
                joined.append(piece)
        return joined

    return split(sorted(files), 0) if files else []


def common_dir(paths: list[str]) -> str:
    dirs = [os.path.dirname(p) for p in paths]
    if len(set(dirs)) == 1:
        return dirs[0] or "."
    return (os.path.commonpath(dirs) if all(dirs) else "") or "."


# A screen's file by its extension: what tells the `ux` shards in a repository whose profile names
# no `proofs.gui.paths`, when the dossier has a criterion tagged `env: gui`.
UI_FILES = ["**/*.tsx", "**/*.jsx", "**/*.vue", "**/*.svelte", "**/*.html", "**/*.css", "**/*.scss"]


def gui_patterns(root: str, dossier: str = "") -> list[str]:
    try:
        import repo_profile
        found = list(repo_profile.load(root)["proofs"]["gui"]["paths"])
    except Exception:  # a profile that does not load stops the session elsewhere; here ux is simply not derived
        return []
    return found or (UI_FILES if gui_criterion(dossier) else [])


def gui_criterion(dossier: str) -> bool:
    """True when an acceptance criterion of this dossier text is tagged `env: gui`."""
    if "env: gui" not in dossier:
        return False
    import proof_run
    return any((c["env"] or "").lower() == "gui" for c in proof_run.criteria(dossier))


def limits(root: str, max_lines: int | None, max_files: int | None) -> tuple[int, int]:
    lines, files = DEFAULT_LINES, DEFAULT_FILES
    try:
        import repo_profile
        review = repo_profile.load(root)["review"]
        lines, files = int(review.get("shard_lines", lines)), int(review.get("shard_files", files))
    except Exception:
        pass
    return max_lines or lines, max_files or files


def layout(root: str, depth: str | None = None) -> dict[str, tuple[str, ...]]:
    """The passes of one shard and the question sets of each: DEPTH, else the profile's `review.depth`."""
    name = depth
    if not name:
        try:
            import repo_profile
            name = repo_profile.load(root)["review"].get("depth")
        except Exception:
            name = None
    return LAYOUTS.get(name or DEFAULT_DEPTH, LAYOUTS[DEFAULT_DEPTH])


def plan_id(shards: list[dict]) -> str:
    """Six hex digits that name a partition: the same shards with the same files give the same id. A lens return
    counts for a plan only when the payload it read was composed from that plan."""
    text = "\n".join("%d %s" % (s["n"], f["path"]) for s in shards for f in s["files"])
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]


def plan(root: str, base: str, head: str = "HEAD", max_lines: int | None = None, max_files: int | None = None,
         add: list[str] | None = None, gui: list[str] | None = None, log: str = "", depth: str | None = None) -> dict:
    """{id, passes, shards: [{n, dir, lines, files: [{path, added, gui}], lenses, passes: {lens: [set]}, sets}], left_out,
    left_out_files: [{path, reason, added}], limits, security_outside, changed}.
    LOG is the build log: after a mid-run sync the change is measured from the sync commit."""
    passes_of = layout(root, depth)
    base = rs.change_base(root, base, head, log)
    lim_lines, lim_files = limits(root, max_lines, max_files)
    changed = numstat(root, base, head)
    kept: dict[str, int] = {}
    left: Counter = Counter()
    left_files = []
    for path, added in changed.items():
        reason = left_out_reason(path, added)
        if reason and not any(fnmatch.fnmatch(path, g) for g in add or []):
            left[reason] += 1
            left_files.append({"path": path, "reason": reason, "added": max(added, 0)})
        else:
            kept[path] = max(added, 0)
    groups = partition(kept, lim_files, lim_lines)
    if len(groups) > MAX_SHARDS:
        raise ValueError(f"{len(groups)} shards (limit {MAX_SHARDS}): this change is too large to review as one; split the dossier")
    paths, markers, _scanned = rs.scan(root, base, head)
    hits = rs.security_hits(root, paths, markers)
    sec_paths: dict[str, set[str]] = {}
    for cat, places in hits.items():
        for place in places:
            sec_paths.setdefault(rs.place_path(place), set()).add(cat)
    patterns = gui_patterns(root, log) if gui is None else gui
    gui_hit = (lambda p: False)
    if patterns:
        import proof_run
        gui_hit = lambda p: proof_run.glob_hit(p, patterns)  # noqa: E731
    shards = []
    for n, group in enumerate(groups, 1):
        cats = sorted({c for p in group for c in sec_paths.get(p, ())})
        due = {name for name in ALL_SETS if name not in CONDITIONAL_SETS}
        if cats:
            due.add("security")
        if any(gui_hit(p) for p in group):
            due.add("ux")
        mine = {lens: [name for name in sets if name in due] for lens, sets in passes_of.items()}
        mine = {lens: sets for lens, sets in mine.items() if sets}
        shards.append({"n": n, "dir": common_dir(group), "lines": sum(kept[p] for p in group),
                       "files": [{"path": p, "added": kept[p], "gui": bool(gui_hit(p))} for p in group],
                       "lenses": list(mine), "passes": mine, "sets": [name for name in ALL_SETS if name in due], "security": cats})
    outside = sorted(p for p in sec_paths if p not in kept)
    return {"id": plan_id(shards), "passes": list(passes_of), "shards": shards, "left_out": dict(left), "left_out_files": left_files,
            "limits": {"lines": lim_lines, "files": lim_files},
            "security_outside": outside, "changed": len(changed), "triggers": sorted(hits)}


def summary(res: dict) -> str:
    shards = res["shards"]
    if not shards:
        why = ", ".join(f"{k} {v}" for k, v in sorted(res["left_out"].items())) or "the range is empty"
        return f"REVIEW-SHARDS: none — no file to review among the {res['changed']} changed files ({why})"

    def on(name: str) -> str:
        mine = [f"s{s['n']}" for s in shards if name in s["sets"]]
        return " ".join(mine) if mine else "none"

    sec = on("security")
    if sec == "none" and res["security_outside"]:
        shown = ", ".join(res["security_outside"][:3]) + (f", +{len(res['security_outside']) - 3}" if len(res["security_outside"]) > 3 else "")
        sec = f"none (the triggers are on files no reviewer reads: {shown})"
    n = len(shards)
    name = f" (plan {res['id']})" if res.get("id") else ""
    line = (f"REVIEW-SHARDS: {n} shard{'s' if n != 1 else ''}{name}, {sum(len(s['files']) for s in shards)} files, "
            f"{sum(s['lines'] for s in shards)} added lines (limit {res['limits']['files']} files, {res['limits']['lines']} lines); "
            f"security {sec}; ux {on('ux')}; passes {' '.join(res['passes'])}")
    if res["left_out"]:
        line += "; not sharded: " + ", ".join(f"{k} {v}" for k, v in sorted(res["left_out"].items()))
    return line


def render(res: dict, with_files: bool = True) -> list[str]:
    out = []
    for s in res["shards"]:
        over = "  (one file over the line limit)" if len(s["files"]) == 1 and s["lines"] > res["limits"]["lines"] else ""
        who = " | ".join(f"{lens}: {' '.join(sets)}" for lens, sets in s["passes"].items())
        out.append(f"s{s['n']}  {len(s['files'])} files  {s['lines']} lines  {s['dir']}  — {who}{over}")
        if with_files:
            out.extend(f"  {f['path']}  +{f['added']}" for f in s["files"])
    unowned = [f for f in res.get("left_out_files", []) if f["reason"] not in OWNED_ELSEWHERE]
    if unowned:
        out.append("not sharded, and no other step reads them (a product file comes back with --add GLOB):")
        out.extend(f"  {f['reason']}  {f['path']}  +{f['added']}" for f in unowned[:LEFT_SHOWN])
        if len(unowned) > LEFT_SHOWN:
            out.append(f"  +{len(unowned) - LEFT_SHOWN} more: `left_out_files` of the --out file")
    out.append(summary(res))
    return out


# ---------------------------------------------------------------- coverage

PASSES_NAMED = re.compile(r"; passes ([a-z][a-z ]*?)\s*(?:;|$)")
SHARDS_LINE = re.compile(r"^\s*-?\s*REVIEW-SHARDS: (?:(\d+) shards?\b(?: \(plan ([0-9a-f]+)\))?(.*)|none\b.*)$")
# The ledger id of one objection: the pass, the round when it is not the first, the number (shard offset included).
OBJECTION_ID = r"OBJECTION-[a-z]+-(?:r\d+-)?\d+"
LENS_LINE = re.compile(r"^\s*-?\s*REVIEW-LENS: (r\d+ ([a-z]+)(?: s(\d+)(?:@([0-9a-f]+))?( rest)?)?) — ([A-Za-z-]+), \d+ requests, (\d+) unreached"
                       r"(?:, objections ((?:%s)(?: %s)*))?\s*$" % (OBJECTION_ID, OBJECTION_ID))
VERDICTS = ("PASS", "CHANGES-REQUIRED")
PARTIAL = ("incomplete", "CHANGES-REQUIRED")
RETURNS = (*VERDICTS, "incomplete", "died", "unread", "base-moved")
# The first line of a shard payload's SCOPE. `compose_payloads.py` writes it, `payload_pass` reads it.
SCOPE_SHARD = "Shard %d%s of the blast radius, a location list, never the diff:"
SCOPE_REST = "The rest of shard %d%s, the locations its first pass did not reach, a location list, never the diff:"
SCOPE_HEAD = re.compile(r"^SCOPE: \|\n[ \t]+(?:Shard (\d+)(?: \(plan ([0-9a-f]+)\))? of the blast radius"
                        r"|(The rest of shard) (\d+)(?: \(plan ([0-9a-f]+)\))?),", re.M)


def scope_header(shard: int, rest: bool = False, plan: str = "") -> str:
    """The first line of the SCOPE of a payload composed for one shard of the plan PLAN (`plan_id`)."""
    return (SCOPE_REST if rest else SCOPE_SHARD) % (shard, " (plan %s)" % plan if plan else "")


def payload_pass(text: str) -> dict:
    """What a reviewer payload covers: {lens, round, shard, rest, plan}. `shard` is 0 for a payload that was not
    composed for one shard (a check round, the tests lens, a scoped follow-up); `plan` is the id of the shard plan
    it was composed from."""
    lens = re.search(r"^LENS: ([a-z]+)\s*$", text, re.M)
    rnd = re.search(r"^ROUND: (\d+)\s*$", text, re.M)
    head = SCOPE_HEAD.search(text)
    return {"lens": lens.group(1) if lens else "", "round": int(rnd.group(1)) if rnd else 0,
            "shard": int(head.group(1) or head.group(4)) if head else 0, "rest": bool(head and head.group(3)),
            "plan": (head.group(2) or head.group(5) or "") if head else ""}


def lens_line(payload: str, verdict: str, requests: int, unreached: int, base_moved: bool = False,
              lens: str = "", rnd: int = 0, objections: tuple | list = ()) -> str:
    """The build-log line of one lens return. PAYLOAD is the text of the payload the lens read: the line names a
    shard only when that payload was composed for one. LENS and RND stand in when the payload names neither.
    OBJECTIONS are the ledger ids of the objections the return filed: the line names them, so the fact gate can
    demand the `OBJECTION:` line of each. An id of another form raises ValueError."""
    wrong = [o for o in objections if not re.fullmatch(OBJECTION_ID, str(o))]
    if wrong:
        raise ValueError("not an objection id: %s" % ", ".join(map(str, wrong)))
    got = payload_pass(payload)
    where = (" s%d%s%s" % (got["shard"], "@" + got["plan"] if got["plan"] else "", " rest" if got["rest"] else "")) if got["shard"] else ""
    if base_moved:
        verdict = "base-moved"
    elif verdict == "PASS" and unreached > 0:
        verdict = "incomplete"
    return "REVIEW-LENS: r%d %s%s — %s, %d requests, %d unreached%s" % (
        got["round"] or rnd, got["lens"] or lens or "unknown", where, verdict, requests, unreached,
        ", objections " + " ".join(map(str, objections)) if objections else "")


def filed_objections(log: str) -> list[tuple[str, str]]:
    """(ledger id, the pass that filed it) for every objection a `REVIEW-LENS:` line of LOG names, in log order."""
    out: list[tuple[str, str]] = []
    for raw in log.splitlines():
        m = LENS_LINE.match(raw)
        if m and m.group(8):
            out += [(oid, m.group(1)) for oid in m.group(8).split()]
    return out


def passes(log: str, plan: str = "") -> dict[tuple[str, int], dict]:
    """Per lens and shard, what the `REVIEW-LENS:` lines of LOG add up to for the shard plan PLAN: {done, partial,
    last}. `partial` is the number of locations the newest part-read pass left, None when no pass read a part. A
    line of another plan is skipped: its shard held other files."""
    state: dict[tuple[str, int], dict] = {}
    for raw in log.splitlines():
        m = LENS_LINE.match(raw)
        if not m or not m.group(3) or (m.group(4) or "") != plan:
            continue
        cur = state.setdefault((m.group(2), int(m.group(3))), {"done": False, "partial": None, "last": ""})
        rest, verdict, left = bool(m.group(5)), m.group(6), int(m.group(7))
        cur["last"] = "%s with %d unreached%s" % (verdict, left, " (a rest pass)" if rest else "")
        if rest and cur["partial"] is None:
            continue   # a rest pass counts only after a pass that read a part
        if verdict in VERDICTS and left == 0:
            cur["done"] = True
        elif verdict in PARTIAL and left > 0:
            cur["partial"] = left
    return state


def coverage(log: str) -> dict:
    """What the build LOG shows of the review the newest `REVIEW-SHARDS:` line asks for:
    {measured, plan, due: [(lens, shard)], open: [(lens, shard, why)]}."""
    count, plan, tail = None, "", ""
    for raw in log.splitlines():
        m = SHARDS_LINE.match(raw)
        if m:
            count, plan, tail = int(m.group(1) or 0), m.group(2) or "", m.group(3) or ""
    if count is None:
        return {"measured": False, "plan": "", "due": [], "open": []}

    # Every pass the line names is due on every shard: each pass has a set that is due on any change.
    named = PASSES_NAMED.search(tail)
    lenses = named.group(1).split() if named else list(LAYOUTS[DEFAULT_DEPTH])
    due = [(lens, n) for n in range(1, count + 1) for lens in lenses]
    state = passes(log, plan)
    opened = []
    for lens, n in due:
        cur = state.get((lens, n))
        if cur and cur["done"]:
            continue
        if not cur:
            why = "no return in the build log"
        elif cur["partial"] is not None:
            why = "%d location(s) not reached: run the pass on them (a payload composed with --scope-rest)" % cur["partial"]
        else:
            why = "the newest return is " + cur["last"]
        opened.append((lens, n, why))
    return {"measured": True, "plan": plan, "due": due, "open": opened}


def coverage_lines(res: dict) -> list[str]:
    """One `OPEN` line per pass that is not complete, then the `REVIEW-COVERAGE:` summary."""
    if not res["measured"]:
        return ["REVIEW-COVERAGE: not measured — the build log has no REVIEW-SHARDS line (run this script with --out and --log first)"]
    out = [f"OPEN  {lens} s{n}  — {why}" for lens, n, why in res["open"]]
    done = len(res["due"]) - len(res["open"])
    if not res["due"]:
        return ["REVIEW-COVERAGE: nothing to review (REVIEW-SHARDS: none)"]
    tail = ""
    if res["open"]:
        tail = "; open: " + ", ".join(f"{lens} s{n}" for lens, n, _ in res["open"][:8]) + (f", +{len(res['open']) - 8}" if len(res["open"]) > 8 else "")
    return out + [f"REVIEW-COVERAGE: {done} of {len(res['due'])} passes complete{tail}"]


def coverage_problems(log: str, required: bool) -> list[str]:
    """The PR gate's view: what the review still owes. REQUIRED makes a build log with no shard plan a problem."""
    res = coverage(log)
    if not res["measured"]:
        return (["the build log has no `REVIEW-SHARDS:` line: Phase 7 did not shard the scope, so nothing shows that every changed "
                 "file was reviewed; run `review_shards.py --root <X> --base <baseline> --out <file> --log <dossier>` and the passes it names on each shard"]
                if required else [])
    if not res["open"]:
        return []
    shown = ", ".join(f"{lens} s{n} ({why})" for lens, n, why in res["open"][:6])
    more = f", +{len(res['open']) - 6}" if len(res["open"]) > 6 else ""
    return [f"{len(res['open'])} of the {len(res['due'])} review passes the shard plan asks for have no complete return: {shown}{more}. "
            "Run each open pass with a payload composed with `--set LENS=<pass> --review-shard <file>:<n>` (the return writes its `REVIEW-LENS:` line)"]


# ---------------------------------------------------------------- selftest

def selftest() -> int:
    failures = []

    def check(name, cond, detail=""):
        print(("PASS  " if cond else "FAIL  ") + name + (f"  — {detail}" if detail and not cond else ""))
        if not cond:
            failures.append(name)

    import repo_profile
    check("every pass and every question set is a role a pack or a profile can name",
          all("reviewer:%s" % name in repo_profile.ROLES for name in (*PASS_LENSES, *ALL_SETS)), repo_profile.ROLES)
    check("the profile's default depth is the default layout, and the profile takes every layout and no other",
          repo_profile.defaults()["review"]["depth"] == DEFAULT_DEPTH and set(repo_profile.SCHEMA["review"]["depth"]) == set(LAYOUTS))
    check("the profile's default shard limits are the script's",
          (repo_profile.defaults()["review"]["shard_lines"], repo_profile.defaults()["review"]["shard_files"]) == (DEFAULT_LINES, DEFAULT_FILES))
    small = {"a/x.ts": 10, "a/y.ts": 20, "b/z.ts": 5}
    check("a change within both limits is one shard", partition(small, 25, 1500) == [["a/x.ts", "a/y.ts", "b/z.ts"]])
    check("no file, no shard", partition({}, 25, 1500) == [])
    by_dir = {"a/one.ts": 60, "a/two.ts": 30, "b/one.ts": 50, "b/two.ts": 40, "c/one.ts": 10}
    got = partition(by_dir, 25, 100)
    check("a large change splits by directory, and neighbours join while they fit",
          got == [["a/one.ts", "a/two.ts"], ["b/one.ts", "b/two.ts", "c/one.ts"]], got)
    check("the same files give the same shards", partition(dict(reversed(list(by_dir.items()))), 25, 100) == got)
    got = partition({"a/big.ts": 900, "a/s1.ts": 10, "a/s2.ts": 10}, 25, 100)
    check("one file over the line limit is a shard of its own", got == [["a/big.ts"], ["a/s1.ts", "a/s2.ts"]], got)
    many = {f"pkg/m{i:02d}.ts": 1 for i in range(7)}
    got = partition(many, 3, 1500)
    check("the file limit holds", [len(g) for g in got] == [3, 3, 1] and sum(got, []) == sorted(many), got)
    deep = {"app/api/a.ts": 40, "app/api/b.ts": 40, "app/ui/c.tsx": 40, "app/ui/d.tsx": 40, "top.ts": 5}
    got = partition(deep, 25, 90)
    check("a file directly in a directory comes before its sub-directories, and joins its neighbour when both fit",
          got == [["top.ts", "app/api/a.ts", "app/api/b.ts"], ["app/ui/c.tsx", "app/ui/d.tsx"]], got)
    every = sorted(p for g in got for p in g)
    check("every file is in one shard, once", every == sorted(deep), every)
    check("left out: tests, docs and lockfiles", [left_out_reason(p) for p in
          ("src/a.spec.ts", "docs/x.md", "pnpm-lock.yaml", "src/a.ts", "db/001.sql")] == ["tests", "docs", "lockfiles", None, None])

    with tempfile.TemporaryDirectory() as repo:
        def run(*a):
            subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *a],
                           check=True, capture_output=True)

        def write(rel, text):
            full = os.path.join(repo, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)

        run("init", "-q")
        write("README.md", "x\n")
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        write("api/auth/session.ts", "export const a = 1\n" * 60)
        write("api/calls/start.ts", "export const b = 1\n" * 50)
        write("web/components/call.tsx", "export const c = 1\n" * 40)
        write("web/components/call.spec.tsx", "test('x', () => {})\n")
        write("docs/voice.md", "notes\n")
        write("pnpm-lock.yaml", "lock\n")
        run("add", "-A")
        run("commit", "-q", "-m", "change")
        res = plan(repo, "HEAD~1", "HEAD", max_lines=100, max_files=25, gui=["web/components/**/*.tsx"])
        dirs = [(s["dir"], s["lenses"], s["sets"]) for s in res["shards"]]
        base_sets = [name for name in ALL_SETS if name not in CONDITIONAL_SETS]
        check("a range: two shards, the two standard passes on each; the security set on the auth path, the ux set where the GUI path is",
              dirs == [("api/auth", ["defects", "design"], [name for name in ALL_SETS if name in (*base_sets, "security")]),
                       (".", ["defects", "design"], [name for name in ALL_SETS if name in (*base_sets, "ux")])]
              and res["shards"][0]["passes"] == {"defects": ["correctness", "security"], "design": ["architecture", "simplicity", "style", "performance"]}
              and res["shards"][1]["passes"] == {"defects": ["correctness"], "design": ["architecture", "simplicity", "style", "performance", "ux"]}, dirs)
        deep = plan(repo, "HEAD~1", "HEAD", max_lines=100, max_files=25, gui=["web/components/**/*.tsx"], depth="deep")
        check("the deep layout: four passes on each shard, and the line names them",
              [s["lenses"] for s in deep["shards"]] == [["defects", "architecture", "simplicity", "surface"]] * 2
              and deep["shards"][1]["passes"]["surface"] == ["style", "performance", "ux"]
              and "; passes defects architecture simplicity surface" in summary(deep) and "; passes defects design" in summary(res), summary(deep))
        check("every layout asks every question set once",
              all(sorted(name for sets in passes_.values() for name in sets) == sorted(ALL_SETS) for passes_ in LAYOUTS.values()), LAYOUTS)
        listed = render(res)
        check("a left-out document is printed, a test and a lockfile are not (another step reads those)",
              "  docs  docs/voice.md  +1" in listed and not any("call.spec.tsx" in l or "pnpm-lock" in l for l in listed)
              and listed[-1].startswith("REVIEW-SHARDS: "), listed)
        check("every left-out file is in the plan with its reason",
              sorted((f["path"], f["reason"]) for f in res["left_out_files"]) ==
              [("docs/voice.md", "docs"), ("pnpm-lock.yaml", "lockfiles"), ("web/components/call.spec.tsx", "tests")], res["left_out_files"])
        back = plan(repo, "HEAD~1", "HEAD", max_lines=100, max_files=25, add=["docs/*"], gui=[])
        check("--add pulls a left-out file into a shard, and the plan stops listing it",
              any(f["path"] == "docs/voice.md" for sh in back["shards"] for f in sh["files"])
              and not any(f["path"] == "docs/voice.md" for f in back["left_out_files"]), back["left_out_files"])
        line = summary(res)
        check("the summary line names the shards of each conditional question set, the passes and what was left out",
              line == "REVIEW-SHARDS: 2 shards (plan %s), 3 files, 150 added lines (limit 25 files, 100 lines); security s1; ux s2; "
                      "passes defects design; not sharded: docs 1, lockfiles 1, tests 1" % res["id"] and res["id"] == plan_id(res["shards"]), line)
        check("a lockfile trigger is outside the shards", res["security_outside"] == ["pnpm-lock.yaml"], res["security_outside"])
        res_add = plan(repo, "HEAD~1", "HEAD", max_lines=1500, max_files=25, add=["docs/*"], gui=[])
        check("--add pulls a left-out path back in",
              [f["path"] for f in res_add["shards"][0]["files"]] == ["api/auth/session.ts", "api/calls/start.ts", "docs/voice.md", "web/components/call.tsx"]
              and res_add["left_out"] == {"lockfiles": 1, "tests": 1}, res_add)
        one = summary(res_add)
        check("one shard reads as one shard", one.startswith("REVIEW-SHARDS: 1 shard (plan %s), 4 files, 151 added lines" % res_add["id"]), one)
        lines_ = render(res, with_files=True)
        check("render: a header per shard, its files, the summary last",
              lines_[0].startswith("s1  1 files  60 lines  api/auth  — defects: correctness security | design: architecture simplicity style performance")
              and lines_[1] == "  api/auth/session.ts  +60" and lines_[-1] == line, lines_)
        bare = render(res, with_files=False)
        check("render without files is the headers, the left-out files no step reads, and the summary",
              [l.split("  ")[0] for l in bare[:2]] == ["s1", "s2"] and bare[3] == "  docs  docs/voice.md  +1" and len(bare) == 5, bare)
        gui_dossier = "# T\n\n## Acceptance criteria\n\n1. The call button shows the state (owner: itest; env: gui)\n\n## Build log\n\n"
        check("a criterion tagged env: gui is read from the dossier", gui_criterion(gui_dossier) and not gui_criterion(gui_dossier.replace("env: gui", "env: cli"))
              and not gui_criterion("the text says env: gui outside any criterion"))
        check("a profile with no GUI path: the dossier's gui criterion tells the screen files by extension",
              gui_patterns(repo, gui_dossier) == UI_FILES and gui_patterns(repo, "") == [], gui_patterns(repo, gui_dossier))
        by_ext = plan(repo, "HEAD~1", "HEAD", max_lines=100, max_files=25, log=gui_dossier)
        check("with that criterion the ux set is due on the shard that holds the .tsx file",
              [("ux" in sh["sets"]) for sh in by_ext["shards"]] == [False, True]
              and not any("ux" in sh["sets"] for sh in plan(repo, "HEAD~1", "HEAD", max_lines=100, max_files=25)["shards"]), by_ext["shards"])
        run("checkout", "-q", "-b", "docs-only", "HEAD~1")
        write("docs/only.md", "x\n")
        run("add", "-A")
        run("commit", "-q", "-m", "docs")
        res_none = plan(repo, "HEAD~1", "HEAD", gui=[])
        check("a change with no file to review says so, never one empty shard",
              summary(res_none) == "REVIEW-SHARDS: none — no file to review among the 1 changed files (docs 1)", summary(res_none))
        try:
            plan(repo, "HEAD~1", "HEAD", max_lines=1, max_files=1, gui=[], add=["*"])
            ok = True
        except ValueError:
            ok = False
        check("a small change never hits the shard limit", ok)
        run("checkout", "-q", "-")
        dos = os.path.join(repo, "W-1.md")
        with open(dos, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        out_json = os.path.join(repo, "shards.json")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--root", repo, "--base", "HEAD~1", "--out", out_json, "--log", dos])
        text = out.getvalue()
        check("the CLI prints the headers and the summary, writes the JSON and the log line",
              rc == 0 and re.search(r"^REVIEW-SHARDS: 1 shard \(plan [0-9a-f]{6}\), 3 files, 150 added lines", text, re.M)
              and "  api/auth/session.ts" not in text and len(json.load(open(out_json))["shards"]) == 1
              and "- REVIEW-SHARDS: 1 shard (plan %s), 3 files, 150 added lines" % json.load(open(out_json))["id"]
              in open(dos, encoding="utf-8").read(), text)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--root", repo, "--base", "HEAD~1", "--out", out_json, "--log", dos])
        check("the same plan logged twice is one line: the count of returns does not start again",
              rc == 0 and open(dos, encoding="utf-8").read().count("REVIEW-SHARDS:") == 1 and "already there" in out.getvalue(), out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--root", repo, "--base", "HEAD~1", "--max-lines", "100"])
        check("another limit shows its shards and writes nothing",
              rc == 0 and "REVIEW-SHARDS: 2 shards" in out.getvalue() and "2 shards" not in open(dos, encoding="utf-8").read(), out.getvalue())
        refused = []
        for extra in (["--max-lines", "100", "--out", out_json, "--log", dos], ["--out", out_json], ["--log", dos]):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                refused.append((main(["--root", repo, "--base", "HEAD~1", *extra]), err.getvalue()))
        check("the logged plan uses the profile's limits, and --out and --log go together",
              [rc for rc, _ in refused] == [2, 2, 2] and "only show" in refused[0][1] and "go together" in refused[1][1], refused)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            rc = main(["--root", repo, "--base", "nope"])
        check("an unknown base is unusable input", rc == 2 and "review_shards:" in err.getvalue(), err.getvalue())
    check("left out: a binary file and generated files",
          [left_out_reason("web/logo.png", BINARY), left_out_reason("web/app.min.js"), left_out_reason("web/icon.svg"), left_out_reason("web/a.ts", 3)]
          == ["binary", "generated", "generated", None])

    def payload(scope_first: str, lens: str = "style", rnd: int = 1) -> str:
        return "MODE: review\nLENS: %s\nSCOPE: |\n  %s\n    src/a.ts (new file)\n  Change requests must stay inside it.\nROUND: %d\nPAYLOAD-END: x 1\n" % (lens, scope_first, rnd)

    check("a payload composed for a shard names it", payload_pass(payload(scope_header(2))) == {"lens": "style", "round": 1, "shard": 2, "rest": False, "plan": ""})
    check("a payload composed for the rest of a shard says so",
          payload_pass(payload(scope_header(12, rest=True), "security")) == {"lens": "security", "round": 1, "shard": 12, "rest": True, "plan": ""})
    check("a payload with a hand-written SCOPE names no shard",
          payload_pass(payload("src/a.ts :: f (changed)", rnd=2)) == {"lens": "style", "round": 2, "shard": 0, "rest": False, "plan": ""})
    check("the lens line of a shard pass", lens_line(payload(scope_header(2)), "PASS", 0, 0) == "REVIEW-LENS: r1 style s2 — PASS, 0 requests, 0 unreached")
    check("the lens line of a rest pass", lens_line(payload(scope_header(2, rest=True)), "CHANGES-REQUIRED", 2, 0) == "REVIEW-LENS: r1 style s2 rest — CHANGES-REQUIRED, 2 requests, 0 unreached")
    check("the lens line of a check round names no shard, whatever the caller says",
          lens_line(payload("src/a.ts :: f (changed)", rnd=2), "PASS", 0, 0) == "REVIEW-LENS: r2 style — PASS, 0 requests, 0 unreached")
    check("a PASS with unreached locations is written incomplete", lens_line(payload(scope_header(1)), "PASS", 0, 3) == "REVIEW-LENS: r1 style s1 — incomplete, 0 requests, 3 unreached")
    filed = lens_line(payload(scope_header(2, plan="ab12cd")), "CHANGES-REQUIRED", 3, 0, objections=["OBJECTION-style-201", "OBJECTION-style-r2-202"])
    check("a return's objections are named in its line, by ledger id",
          filed == "REVIEW-LENS: r1 style s2@ab12cd — CHANGES-REQUIRED, 3 requests, 0 unreached, objections OBJECTION-style-201 OBJECTION-style-r2-202", filed)
    check("the line with objections still counts for its pass", passes("- " + filed, "ab12cd").get(("style", 2), {}).get("done") is True)
    check("filed_objections gives each id with the pass that filed it",
          filed_objections("- %s\n- REVIEW-LENS: r1 style s1 — PASS, 0 requests, 0 unreached\n" % filed)
          == [("OBJECTION-style-201", "r1 style s2@ab12cd"), ("OBJECTION-style-r2-202", "r1 style s2@ab12cd")])
    try:
        lens_line(payload(scope_header(1)), "PASS", 0, 0, objections=["OBJECTION-1"])
        refused = False
    except ValueError:
        refused = True
    check("an objection id of another form is refused, not written", refused)
    check("a moved base worktree is written base-moved", lens_line(payload(scope_header(1)), "PASS", 0, 0, base_moved=True) == "REVIEW-LENS: r1 style s1 — base-moved, 0 requests, 0 unreached")
    check("without a readable payload the caller's lens and round stand in, and no shard is named",
          lens_line("", "died", 0, 0, lens="ux", rnd=1) == "REVIEW-LENS: r1 ux — died, 0 requests, 0 unreached")
    check("every line the writer makes is one the reader parses",
          all(LENS_LINE.match("- " + lens_line(payload(scope_header(3, rest)), v, 1, 0)) for v in RETURNS for rest in (False, True)))

    ONE = "defects"
    plan_line = "- REVIEW-SHARDS: 3 shards, 70 files, 6100 added lines (limit 25 files, 1500 lines); security s1; ux s2; passes defects; not sharded: tests 3\n"
    full = "".join(f"- REVIEW-LENS: r1 {ONE} s{n} — PASS, 0 requests, 0 unreached\n" for n in (1, 2, 3))
    res = coverage("## Build log\n" + plan_line + full)
    check("coverage: the pass the line names is due on each shard", res["measured"] and res["due"] == [(ONE, 1), (ONE, 2), (ONE, 3)] and not res["open"], res)
    check("coverage: the summary of a complete review", coverage_lines(res) == ["REVIEW-COVERAGE: 3 of 3 passes complete"], coverage_lines(res))
    gone = full.replace("- REVIEW-LENS: r1 defects s3 — PASS, 0 requests, 0 unreached\n", "")
    gone = gone.replace("r1 defects s1 — PASS, 0 requests, 0 unreached", "r1 defects s1 — incomplete, 0 requests, 3 unreached")
    gone = gone.replace("r1 defects s2 — PASS, 0 requests", "r1 defects s2 — CHANGES-REQUIRED, 4 requests")
    res = coverage(plan_line + gone)
    check("coverage: a shard with no return and one that was read in part are open; a pass with change requests is complete",
          [(lens, n) for lens, n, _ in res["open"]] == [(ONE, 1), (ONE, 3)]
          and res["open"][0][2].startswith("3 location(s) not reached") and res["open"][1][2] == "no return in the build log", res["open"])
    check("coverage: the open passes are listed and named on the summary",
          coverage_lines(res)[-1] == "REVIEW-COVERAGE: 1 of 3 passes complete; open: defects s1, defects s3"
          and coverage_lines(res)[0].startswith("OPEN  defects s1  — "), coverage_lines(res))

    def open_of(extra: str) -> list[int]:
        return [n for _lens, n, _ in coverage(plan_line + gone + extra)["open"]]

    check("coverage: a rest pass on the unreached locations completes the pass",
          open_of("- REVIEW-LENS: r1 defects s1 rest — PASS, 0 requests, 0 unreached\n") == [3])
    check("coverage: a rest pass that filed change requests completes it too",
          open_of("- REVIEW-LENS: r1 defects s1 rest — CHANGES-REQUIRED, 2 requests, 0 unreached\n") == [3])
    check("coverage: a rest pass that left locations is followed by one more",
          open_of("- REVIEW-LENS: r1 defects s1 rest — incomplete, 0 requests, 1 unreached\n") == [1, 3]
          and open_of("- REVIEW-LENS: r1 defects s1 rest — incomplete, 0 requests, 1 unreached\n"
                      "- REVIEW-LENS: r1 defects s1 rest — PASS, 0 requests, 0 unreached\n") == [3])
    check("coverage: a second whole pass completes it", open_of("- REVIEW-LENS: r1 defects s1 — PASS, 0 requests, 0 unreached\n") == [3])
    check("coverage: a check round, whose line names no shard, completes nothing",
          open_of("- REVIEW-LENS: r2 code — PASS, 0 requests, 0 unreached\n") == [1, 3])
    check("coverage: a rest pass with no part-read pass before it counts for nothing",
          open_of("- REVIEW-LENS: r1 defects s3 rest — PASS, 0 requests, 0 unreached\n") == [1, 3])
    check("coverage: a pass of another lens on the shard (the tests lens, an older plugin's style lens) is not the pass the plan asks for",
          open_of("- REVIEW-LENS: r1 style s3 — PASS, 0 requests, 0 unreached\n- REVIEW-LENS: r1 tests s3 — PASS, 0 requests, 0 unreached\n") == [1, 3])
    void = coverage(plan_line + full.replace("r1 defects s1 — PASS, 0 requests, 0 unreached", "r1 defects s1 — base-moved, 0 requests, 1 unreached")
                    + "- REVIEW-LENS: r1 defects s1 rest — PASS, 0 requests, 0 unreached\n")
    check("coverage: a return that reviewed nothing (base-moved, unread, died) is not a part-read pass",
          [(lens, n) for lens, n, _ in void["open"]] == [(ONE, 1)] and "PASS with 0 unreached (a rest pass)" in void["open"][0][2], void["open"])
    check("coverage: a complete pass stays complete when a later return of the same shard is partial",
          not coverage(plan_line + full + "- REVIEW-LENS: r1 defects s1 — incomplete, 0 requests, 2 unreached\n")["open"])
    one = "- REVIEW-SHARDS: 1 shard, 4 files, 151 added lines (limit 25 files, 1500 lines); security none; ux none; passes defects\n"
    check("coverage: a change of one shard is held to one pass, and a line that names no shard does not count",
          not coverage(one + "- REVIEW-LENS: r1 defects s1 — PASS, 0 requests, 0 unreached\n")["open"]
          and len(coverage(one + "- REVIEW-LENS: r1 defects — PASS, 0 requests, 0 unreached\n")["open"]) == 1)
    check("coverage: the newest shard plan is the one that counts",
          len(coverage(plan_line + one)["due"]) == 1 and len(coverage(one + plan_line)["due"]) == 3)
    # A lens line is bound to the plan its payload was composed from.
    named = "- REVIEW-SHARDS: 1 shard (plan aa11bb), 4 files, 151 added lines (limit 25 files, 1500 lines); security none; ux none; passes defects\n"
    mine = "- " + lens_line(payload(scope_header(1, plan="aa11bb"), ONE), "PASS", 0, 0) + "\n"
    check("a payload composed from a plan names it, and so does its lens line",
          payload_pass(payload(scope_header(1, plan="aa11bb")))["plan"] == "aa11bb"
          and payload_pass(payload(scope_header(1, rest=True, plan="aa11bb"))) == {"lens": "style", "round": 1, "shard": 1, "rest": True, "plan": "aa11bb"}
          and mine == "- REVIEW-LENS: r1 defects s1@aa11bb — PASS, 0 requests, 0 unreached\n", mine)
    check("coverage: the return of this plan completes it", coverage(named + mine)["plan"] == "aa11bb" and not coverage(named + mine)["open"])
    other = mine.replace("@aa11bb", "@cc22dd")
    check("coverage: a return composed from another plan counts for nothing, wherever its line stands",
          len(coverage(named + other)["open"]) == 1 and len(coverage(other + named)["open"]) == 1
          and len(coverage(named + mine.replace("@aa11bb", ""))["open"]) == 1)
    check("coverage: after a new plan with other shards, the earlier plan's returns no longer count",
          len(coverage(named + mine + named.replace("aa11bb", "cc22dd"))["open"]) == 1
          and not coverage(named + mine + named.replace("aa11bb", "cc22dd") + other)["open"])
    check("the plan id follows the partition, never the line counts",
          plan_id([{"n": 1, "files": [{"path": "a.ts"}]}]) == plan_id([{"n": 1, "files": [{"path": "a.ts", "added": 9}]}])
          and plan_id([{"n": 1, "files": [{"path": "a.ts"}]}]) != plan_id([{"n": 1, "files": [{"path": "b.ts"}]}])
          and re.fullmatch(r"[0-9a-f]{6}", plan_id([])) is not None)
    none = coverage("- REVIEW-SHARDS: none — no file to review among the 1 changed files (docs 1)\n")
    check("coverage: a change with no file to review owes nothing", none["measured"] and not none["due"]
          and coverage_lines(none) == ["REVIEW-COVERAGE: nothing to review (REVIEW-SHARDS: none)"])
    check("coverage: no shard plan is not measured, and a problem only where the plan is required",
          not coverage("- GATES: none\n")["measured"] and coverage_problems("x", False) == [] and len(coverage_problems("x", True)) == 1)
    probs = coverage_problems(plan_line + gone, True)
    check("coverage: the PR gate's problem names each open pass with its reason",
          len(probs) == 1 and probs[0].startswith("2 of the 3 review passes") and "defects s3 (no return in the build log)" in probs[0], probs)
    check("coverage: a complete review is no problem", coverage_problems(plan_line + full, True) == [])
    two = "- REVIEW-SHARDS: 2 shards, 9 files, 400 added lines (limit 25 files, 1500 lines); security s1; ux none; passes defects design\n"
    half = two + "".join(f"- REVIEW-LENS: r1 defects s{n} — PASS, 0 requests, 0 unreached\n" for n in (1, 2)) + "- REVIEW-LENS: r1 design s1 — PASS, 0 requests, 0 unreached\n"
    check("coverage: every pass the plan line names is due on every shard",
          coverage(half)["due"] == [("defects", 1), ("design", 1), ("defects", 2), ("design", 2)]
          and [(lens, n) for lens, n, _ in coverage(half)["open"]] == [("design", 2)], coverage(half))
    check("coverage: a plan line that names no pass is held to the standard layout",
          coverage(two.replace("; passes defects design", ""))["due"] == coverage(two)["due"])
    with tempfile.TemporaryDirectory() as tmp:
        dos = os.path.join(tmp, "W-1.md")
        with open(dos, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n" + plan_line + gone)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--coverage", dos])
        check("--coverage prints the open passes and exits 1", rc == 1 and "REVIEW-COVERAGE: 1 of 3" in out.getvalue(), out.getvalue())
        final = os.path.join(tmp, "r1-defects-s3.md")
        with open(final, "w", encoding="utf-8") as fh:
            fh.write(payload(scope_header(3), ONE))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--lens-line", final, "--verdict", "PASS", "--requests", "0", "--unreached", "0", "--log", dos])
        check("--lens-line prints the line of the payload's shard and logs it",
              rc == 0 and out.getvalue().startswith("REVIEW-LENS: r1 defects s3 — PASS, 0 requests, 0 unreached\n")
              and "- REVIEW-LENS: r1 defects s3 — PASS, 0 requests, 0 unreached" in open(dos, encoding="utf-8").read(), out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--coverage", dos])
        check("--coverage sees the line that --lens-line wrote", rc == 1 and "REVIEW-COVERAGE: 2 of 3 passes complete; open: defects s1" in out.getvalue(), out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            rc = main(["--lens-line", final, "--verdict", "PASS"])
        check("--lens-line without the counts is unusable input", rc == 2 and "--requests" in err.getvalue(), err.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            rc = main(["--lens-line", final, "--verdict", "CHANGES-REQUIRED", "--requests", "1", "--unreached", "0", "--objections", "OBJECTION-defects-1"])
            bad_rc = main(["--lens-line", final, "--verdict", "PASS", "--requests", "0", "--unreached", "0", "--objections", "the-first-one"])
        check("--lens-line --objections names the ids, and refuses an id of another form",
              rc == 0 and out.getvalue().strip().endswith(", objections OBJECTION-defects-1") and bad_rc == 2 and "not an objection id" in err.getvalue(), (out.getvalue(), err.getvalue()))
        review_doc = os.path.join(tmp, "r1_defects_s3.md")
        with open(review_doc, "w", encoding="utf-8") as fh:
            fh.write("# Change requests\n\n## CR-1: name it\n- Location: a.ts:1\n\n## OBJECTION-2: the retry is the caller's\n"
                     "- Location: `api/store.ts:3` in the loader\n- Severity: `blocking`\n")
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            rc = main(["--lens-line", final, "--verdict", "CHANGES-REQUIRED", "--requests", "2", "--unreached", "0", "--document", review_doc, "--log", dos])
            both_rc = main(["--lens-line", final, "--verdict", "PASS", "--requests", "0", "--unreached", "0", "--document", review_doc, "--objections", "OBJECTION-defects-1"])
        logged = open(dos, encoding="utf-8").read()
        check("--lens-line --document writes each objection's line, then the lens line that names it",
              rc == 0 and "- OBJECTION: OBJECTION-defects-302 — api/store.ts:3 — blocking — the retry is the caller's (r1 defects s3)\n"
              "- REVIEW-LENS: r1 defects s3 — CHANGES-REQUIRED, 2 requests, 0 unreached, objections OBJECTION-defects-302\n" in logged
              and both_rc == 2 and "drop --objections" in err.getvalue(), (out.getvalue(), err.getvalue()))
        with open(dos, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n" + plan_line + full)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--coverage", dos])
        check("--coverage exits 0 on a complete review", rc == 0 and "REVIEW-COVERAGE: 3 of 3" in out.getvalue(), out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = main(["--coverage", os.path.join(tmp, "none.md")])
        check("--coverage on a missing dossier is unusable input", rc == 2)
    huge = {f"d{i:03d}/f.ts": 10 for i in range(120)}
    check("more shards than a round can number is refused by plan(), the partition itself stays total",
          len(partition(huge, 1, 1500)) == 120)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max-lines", type=int, help="show the shards another line limit would give; refused with --out and --log")
    ap.add_argument("--max-files", type=int, help="show the shards another file limit would give; refused with --out and --log")
    ap.add_argument("--add", action="append", default=[], metavar="GLOB", help="pull a left-out path (test, doc, lockfile) back in")
    ap.add_argument("--out", metavar="FILE.json", help="with --log: write the shards with their files; the printed list then has no file lines")
    ap.add_argument("--log", metavar="DOSSIER", help="with --out: append the summary line to this dossier's Build log; with --lens-line: append that line")
    ap.add_argument("--coverage", metavar="DOSSIER", help="print which passes of this dossier's shard plan have no complete return; exit 1 while one is open")
    ap.add_argument("--lens-line", metavar="PAYLOAD", help="print the build-log line of one lens return; the shard is read from this payload")
    ap.add_argument("--verdict", choices=RETURNS, help="with --lens-line: what the lens returned")
    ap.add_argument("--requests", type=int, help="with --lens-line: the change requests and defects it filed")
    ap.add_argument("--unreached", type=int, help="with --lens-line: the SCOPE locations it did not read in full")
    ap.add_argument("--base-moved", action="store_true", help="with --lens-line: the base worktree changed while the lens read it")
    ap.add_argument("--objections", nargs="*", default=[], metavar="ID", help="with --lens-line: the ledger ids of the objections it filed")
    ap.add_argument("--document", metavar="FILE", help="with --lens-line: the return's review document; the OBJECTION line of each objection in it "
                                                       "is written before the lens line, which then names them (not with --objections)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()

    def unusable(why: str) -> int:
        print(f"review_shards: {why}", file=sys.stderr)
        return 2

    if args.coverage:
        try:
            with open(args.coverage, encoding="utf-8") as fh:
                res = coverage(fh.read())
        except OSError as err:
            return unusable(str(err))
        print("\n".join(coverage_lines(res)))
        return 1 if res["open"] or not res["measured"] else 0
    if args.lens_line:
        if args.verdict is None or args.requests is None or args.unreached is None:
            return unusable("--lens-line needs --verdict, --requests and --unreached")
        if args.document and args.objections:
            return unusable("--document reads the objections itself: drop --objections")
        try:
            with open(args.lens_line, encoding="utf-8") as fh:
                payload = fh.read()
            filed: list[tuple[str, str]] = []
            if args.document:
                import check_crs
                got = payload_pass(payload)
                label = "r%d %s%s%s" % (got["round"] or 1, got["lens"] or "unknown", " s%d" % got["shard"] if got["shard"] else "", " rest" if got["rest"] else "")
                with open(args.document, encoding="utf-8") as fh:
                    filed = check_crs.objection_lines(fh.read(), got["lens"] or "unknown", got["round"] or 1, got["shard"], got["rest"], label)
            line = lens_line(payload, args.verdict, args.requests, args.unreached, args.base_moved,
                             objections=[oid for oid, _line in filed] or args.objections)
        except (OSError, ValueError) as err:
            return unusable(str(err))
        lines = [text for _oid, text in filed] + [line]
        print("\n".join(lines))
        if args.log:
            import dossier_edit
            print(dossier_edit.log_or_say(args.log, lines))
        return 0
    if not args.root or not args.base:
        return unusable("--root and --base are required")
    if bool(args.out) != bool(args.log):
        return unusable("--out and --log go together: the shard file a payload is composed from is the plan the build log holds")
    if args.log and (args.max_lines or args.max_files):
        return unusable("--max-lines and --max-files only show what other limits would give: the plan a build is held to uses the "
                        "profile's review.shard_lines and review.shard_files")
    log = ""
    if args.log and os.path.isfile(args.log):
        with open(args.log, encoding="utf-8") as fh:
            log = fh.read()
    try:
        res = plan(os.path.abspath(args.root), args.base, args.head, args.max_lines, args.max_files, args.add, log=log)
    except ValueError as err:
        return unusable(str(err))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
    lines = render(res, with_files=not args.out)
    print("\n".join(lines))
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [lines[-1]]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
