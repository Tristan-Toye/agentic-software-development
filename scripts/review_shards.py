#!/usr/bin/env python3
"""Split a change into review shards one reviewer can read in one pass, and say which passes and question sets are due on each.

A Phase 7 reviewer has one pass and a fixed number of steps. On a change of a few hundred lines
that is enough. On a change of several thousand lines the same reviewer reads a part, reports
the rest as `UNREACHED` or, worse, reports nothing, and the review looks complete. This script
makes the review grow with the change: it partitions the changed files into shards of bounded
size, one reviewer reads each shard once for faults, with that shard's diff, and a few more read
the whole change for what no single shard shows. A pass is one reviewer with a focus: the question
sets it must answer. The `standard` layout costs one pass per shard plus the passes over the whole
change (`reuse`, and up to four `journey` passes; `whole` in their place on one shard). The
partition is by directory, so a shard holds files that belong together, and it is the same on every
run.

# Usage

    review_shards.py --root DIR --base SHA [--head HEAD] [--add GLOB ...] --out FILE.json --log DOSSIER
    review_shards.py --root DIR --base SHA [--head HEAD] [--add GLOB ...] [--max-lines N] [--max-files N]
    review_shards.py --lens-line PAYLOAD --verdict V --requests N --unreached K [--base-moved] [--document FILE | --objections ID ...] --log DOSSIER
    review_shards.py --root DIR --delta MERGE|COMMIT|A..B [--hop LOCATION ...] [--add GLOB ...] --out FILE.json --log DOSSIER
    review_shards.py --coverage DOSSIER [--root DIR [--head HEAD]]
    review_shards.py --selftest

Prints one line per shard, then its files (left out with `--out`, which writes them as JSON:
`shards[].files[]` with `path`, `added` and `gui`), then one summary line:

    s1  24 files  1480 lines  apps/web/lib/media  — defects: correctness security performance
      apps/web/lib/media/gate.ts  +310
    s2  19 files  1230 lines  apps/web/components/chat  — defects: correctness performance
    reuse s1  — architecture simplicity
    journey s1  — journey ux (J1 pay an invoice: invoice list → invoice page → paid receipt)
    REVIEW-SHARDS: 2 shards (plan 3fa91c), 43 files, 2710 added lines (limit 25 files, 1500 lines); security s1; ux s2; passes defects; across reuse journey:1; not sharded: tests 31, docs 4; head 9a1f0c2b7d4e

A left-out file that no other step reads (a document, a binary file, a generated file) is
printed before the summary, one line each, and `--out` lists every left-out file under
`left_out_files`:

    not sharded, and no other step reads them (a product file comes back with --add GLOB):
      docs  prompts/reviewer.md  +212

`--log` appends the summary line to the dossier's Build log: that line is the review plan the
coverage check holds the build to. `--out` and `--log` go together, so the shard file a payload
is composed from is always the plan the log holds. With `--log`, the range starts at that
build log's newest `SYNC: merged <target>@<sha>` commit when one lies between `--base` and
`--head` (`review_signals.change_base`), so the target's merged files are in no shard. The line ends
with the head it was made on (`head <sha>`). Once a pass of that plan has returned, `--log` refuses a new
plan when a merge of another line came in after that head: the sweep stands and the merge owes a delta.
It refuses one too once the log holds a `REVIEW-DELTA:` line: coverage would not read it.

# After a merge: the delta, never a new sweep

    review_shards.py --root DIR --delta MERGE [--hop LOCATION ...] [--add GLOB ...] --out FILE.json --log DOSSIER

MERGE is the merge commit of the base, the target or an upstream change's head into the change's
branch (first parent: the branch; second: the merged-in side). The delta is

- the files that conflicted (`git merge-tree` of the two parents),
- the files both sides changed since the merge base to different content, also where git merged them by
  itself (identical on both sides, such as a stacked upstream that landed squashed: nothing to combine),
- the files the merge commit holds differently from git's own merge of the two parents: edited, added or removed
  by hand (not told apart before git 2.38),
- the direct callers and callees of the members the merged-in side changed, in this change's own
  files: one `--hop '<path:line> (caller|callee)'` each. A hop outside the change's own files is
  dropped and printed. `<out>.incoming.json` is the `SHARD_FILE` of `blast-radius-scout` for this.

A file only the merged-in side changed is not in it, and neither are the kinds no sweep shards
(below; `--add` pulls one back in). The delta is split by the same limits; each shard is read by the
`defects` pass alone, on `<out>.s<n>.diff`: what each side had and what the merge kept. `--log` writes

    REVIEW-DELTA: 4be8d1a09c33 — 1 shard (plan 7c02de), 3 files (conflict 1, both sides 2, hand edit 0, hop 0); passes defects
    REVIEW-DELTA: 4be8d1a09c33 — none (no file to review)

The newest line of a merge counts. A log with no `REVIEW-SHARDS:` line gets none: the sweep to
come reads the merge.

# New work after the sweep: a range

`--delta A..B` (or one commit that is no merge) is the delta of those commits: every file they changed,
with the sweep's left-out kinds and `--add`, split the same way and read by the `defects` pass on what the
commits changed. A merge of another line among them is left to its own delta. `--log` writes

    REVIEW-DELTA: 9a1f0c2b7d4e..4be8d1a09c33 — 1 shard (plan 1d93aa), 2 files (range 2); passes defects

Coverage owes its pass like a merge's. No commit demands a range: only merges are looked for.

# Coverage: was every shard reviewed

    review_shards.py --coverage DOSSIER [--root DIR [--head HEAD]]

Reads the dossier's Build log. The sweep is the newest `REVIEW-SHARDS:` line before the first
`REVIEW-DELTA:` line: a plan logged after a merge never re-opens it. Each `REVIEW-DELTA:` line with
shards owes its `defects` pass on each of them, counted by that line's plan id. With `--root`, a
merge of another line made after the sweep's head (on HEAD's first-parent line, once a pass of the
sweep has returned) with no `REVIEW-DELTA:` line is open too. The sweep's line says how many shards are due,
which passes read each one (`passes defects`) and which read the whole change (`across reuse journey:3`, the
number being how many passes of that name). A line owes the passes it names and no other. Each return wrote one line there by script (`verify_wave.py`, called by the
`phase7-review` workflow; `--lens-line` writes the same line for a host with no workflow):

    REVIEW-LENS: r1 defects s2@3fa91c — PASS, 0 requests, 0 unreached
    REVIEW-LENS: r1 journey s2@3fa91c — incomplete, 0 requests, 4 unreached
    REVIEW-LENS: r1 reuse s1@3fa91c — CHANGES-REQUIRED, 3 requests, 0 unreached, objections OBJECTION-reuse-101
    REVIEW-LENS: r1 journey s2@3fa91c rest — PASS, 0 requests, 0 unreached
    REVIEW-LENS: r2 reuse — PASS, 0 requests, 0 unreached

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
pass that is not complete, then `REVIEW-COVERAGE: 3 of 4 passes complete; open: journey s2`,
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

The profile's `review.depth` names the layout (`LAYOUTS`). `standard` reads each shard once, with
`defects` (the sets `correctness`, `security` and `performance`), and the whole change with the
passes of `ACROSS`: one `reuse` pass (`architecture`, `simplicity`) and one `journey` pass for each
journey that `## Proof scenario` of the dossier (`--log`) lists under `Journeys:` (the sets
`journey` and `ux`), at most four, more journeys grouped evenly, and one pass over the acceptance
criteria when none is listed. A plan with one shard has one `whole` pass in place of both, with all
four sets. `deep` reads each shard four times (`defects`, `architecture`, `simplicity`, `surface`)
and has no pass over the whole change. A pass must answer its sets, and it may report what it sees
outside them. `security` is due on a shard that holds a place `SECURITY-TRIGGERS` names
(`review_signals.security_hits`). `ux` is due on a shard that holds a path of the profile's
`proofs.gui.paths`; a pass over the whole change asks it when any shard does. When the profile
names no such path and the dossier has a criterion tagged `env: gui`, a screen's file is told by
its extension (`UI_FILES`). `shards[].passes` and `across[]` of the `--out` file name the sets of
each pass, and `compose_payloads.py --set LENS=<pass> --review-shard FILE.json:<n>` writes them into
the payload as `QUESTION_SETS`. The `REVIEW-SHARDS:` line names the passes, and `--coverage` holds
the build to every one of them. A build log whose plan line names the `design` pass keeps that
line's passes when the plan is made again. The `tests` and `proof` lenses are not per shard:
Phase 7 says when each is due.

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
# `ACROSS` holds the passes over the whole change of the layouts in `ACROSS_LAYOUTS`; `whole` is the
# one such pass of a one-shard plan, in place of `reuse` and `journey`. `EARLIER` holds the passes a
# build log or a shard file may name that no layout writes: composed and counted as the plan says.
# These tables are the one place that says who asks what: a measured comparison of layouts is a
# change here and nowhere else.
LAYOUTS = {
    "standard": {"defects": ("correctness", "security", "performance")},
    "deep": {"defects": ("correctness", "security"),
             "architecture": ("architecture",),
             "simplicity": ("simplicity",),
             "surface": ("style", "performance", "ux")},
}
ACROSS = {"reuse": ("architecture", "simplicity"),
          "journey": ("journey", "ux"),
          "whole": ("architecture", "simplicity", "journey", "ux")}
ACROSS_LAYOUTS = ("standard",)
EARLIER = {"defects": ("correctness", "security"),
           "design": ("architecture", "simplicity", "style", "performance", "ux")}
MAX_JOURNEY_PASSES = 4
DEFAULT_DEPTH = "standard"
CONDITIONAL_SETS = ("security", "ux")
# Every pass name and every question set, once each.
PASS_LENSES = tuple(dict.fromkeys(name for table in (*LAYOUTS.values(), ACROSS, EARLIER) for name in table))
ALL_SETS = ("correctness", "security", "architecture", "simplicity", "style", "performance", "journey", "ux")


def pass_sets(lens: str | None) -> tuple[str, ...]:
    """Every question set the pass LENS can be asked, in the order of `ALL_SETS`; empty when LENS is no pass."""
    return tuple(name for name in ALL_SETS
                 if any(name in table.get(lens, ()) for table in (*LAYOUTS.values(), ACROSS, EARLIER)))


# The sets whose written repository rules a pass also holds: `defects` reads every line of its standard shard.
RULE_SETS = {"standard": {"defects": ("style",)}}


def rule_sets(lens: str | None, depth: str | None = None) -> tuple[str, ...]:
    """The question sets whose standards, knowledge and packs reach the pass LENS at the review depth DEPTH."""
    return pass_sets(lens) + RULE_SETS.get(depth if depth in LAYOUTS else DEFAULT_DEPTH, {}).get(lens, ())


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


def journeys(dossier: str) -> list[str]:
    """The journeys `## Proof scenario` lists under `Journeys:`, one string each, in order."""
    section = re.search(r"^## Proof scenario[ \t]*$(.*?)(?=^## |\Z)", dossier, re.M | re.S)
    found: list[str] = []
    inside = False
    for line in section.group(1).splitlines() if section else []:
        if re.match(r"^\**Journeys\b[^:]*:\**\s*$", line.strip()):
            inside = True
        elif not inside or not line.strip():
            continue
        elif re.match(r"^ ?(?:[-*]|\d+[.)])\s+\S", line):
            found.append(re.sub(r"^(?:[-*]|\d+[.)])\s+", "", line.strip()))
        elif line[0].isspace() and found:
            found[-1] += " " + line.strip()
        else:
            break
    return found


def grouped(items: list[str], most: int = MAX_JOURNEY_PASSES) -> list[list[str]]:
    """ITEMS in at most MOST runs whose sizes differ by one at most; one empty run for no item."""
    if not items:
        return [[]]
    count = min(most, len(items))
    size, extra = divmod(len(items), count)
    out, at = [], 0
    for n in range(count):
        end = at + size + (1 if n < extra else 0)
        out.append(items[at:end])
        at = end
    return out


def across_passes(shards: int, listed: list[str], due: set[str]) -> list[dict]:
    """The passes over the whole change for a plan of SHARDS shards: {lens, n, sets, journeys}."""
    if not shards:
        return []
    if shards == 1:
        spec = [("whole", 1, listed)]
    else:
        spec = [("reuse", 1, [])] + [("journey", n, group) for n, group in enumerate(grouped(listed), 1)]
    return [{"lens": lens, "n": n, "sets": [name for name in ACROSS[lens] if name in due], "journeys": items}
            for lens, n, items in spec]


def names_earlier_passes(log: str, pid: str) -> bool:
    """True when the newest line LOG holds for the plan PID names a pass no layout writes."""
    found = False
    for raw in log.splitlines():
        m = SHARDS_LINE.match(raw)
        named = m and m.group(2) == pid and PASSES_NAMED.search(m.group(3) or "")
        if named:
            found = "design" in named.group(1).split()
    return found


def unsharded_sets(lens: str, log: str, depth: str) -> tuple[str, ...]:
    """The sets of LENS for a payload composed without a shard (a check round, a hand-written SCOPE), by the layout
    the run uses: the one the newest `REVIEW-SHARDS:` line of LOG names, else the one of DEPTH."""
    named: list[str] = []
    for raw in log.splitlines():
        m = SHARDS_LINE.match(raw)
        found = m and PASSES_NAMED.search(m.group(3) or "")
        if found:
            named = found.group(1).split()
    if "design" in named:
        tables = (EARLIER,)
    else:
        name = depth if not named else ("deep" if "architecture" in named else "standard")
        tables = (LAYOUTS[name], ACROSS)
    held = next((table[lens] for table in tables if lens in table), pass_sets(lens))
    return tuple(n for n in ALL_SETS if n in held and n not in CONDITIONAL_SETS)


def layout_name(root: str, depth: str | None = None) -> str:
    """DEPTH, else the profile's `review.depth`, else the default."""
    name = depth
    if not name:
        try:
            import repo_profile
            name = repo_profile.load(root)["review"].get("depth")
        except Exception:
            name = None
    return name if name in LAYOUTS else DEFAULT_DEPTH


def layout(root: str, depth: str | None = None) -> dict[str, tuple[str, ...]]:
    """The passes of one shard and the question sets of each (`layout_name`)."""
    return LAYOUTS[layout_name(root, depth)]


def plan_id(shards: list[dict], salt: str = "") -> str:
    """Six hex digits that name a partition: the same shards with the same files give the same id. A lens return
    counts for a plan only when the payload it read was composed from that plan. SALT is the merge commit of a
    delta, so a delta over the same files as a sweep shard never counts that shard's returns."""
    text = salt + "\n".join("%d %s" % (s["n"], f["path"]) for s in shards for f in s["files"])
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]


def plan(root: str, base: str, head: str = "HEAD", max_lines: int | None = None, max_files: int | None = None,
         add: list[str] | None = None, gui: list[str] | None = None, log: str = "", depth: str | None = None) -> dict:
    """{id, passes, shards: [{n, dir, lines, files: [{path, added, gui}], lenses, passes: {lens: [set]}, sets}],
    across: [{lens, n, sets, journeys}], left_out, left_out_files: [{path, reason, added}], limits, security_outside,
    changed}. LOG is the dossier text: after a mid-run sync the change is measured from the sync commit, and its
    journeys name the passes over the whole change."""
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
    pid = plan_id([{"n": n, "files": [{"path": p} for p in group]} for n, group in enumerate(groups, 1)])
    chosen = layout_name(root, depth)
    earlier = names_earlier_passes(log, pid)
    passes_of = EARLIER if earlier else LAYOUTS[chosen]
    dues = []
    for group in groups:
        cats = sorted({c for p in group for c in sec_paths.get(p, ())})
        due = {name for name in ALL_SETS if name not in CONDITIONAL_SETS}
        if cats:
            due.add("security")
        if any(gui_hit(p) for p in group):
            due.add("ux")
        dues.append((cats, due))
    across = [] if earlier or chosen not in ACROSS_LAYOUTS else across_passes(
        len(groups), journeys(log), set().union(*(due for _cats, due in dues)))
    shards = []
    for n, (group, (cats, due)) in enumerate(zip(groups, dues), 1):
        mine = {lens: [name for name in sets if name in due] for lens, sets in passes_of.items()}
        mine = {lens: sets for lens, sets in mine.items() if sets}
        asked = {name for sets in (*mine.values(), *(p["sets"] for p in across)) for name in sets}
        shards.append({"n": n, "dir": common_dir(group), "lines": sum(kept[p] for p in group),
                       "files": [{"path": p, "added": kept[p], "gui": bool(gui_hit(p))} for p in group],
                       "lenses": list(mine), "passes": mine, "sets": [name for name in ALL_SETS if name in due and name in asked],
                       "security": cats})
    outside = sorted(p for p in sec_paths if p not in kept)
    return {"id": pid, "passes": list(passes_of), "shards": shards, "across": across, "left_out": dict(left), "left_out_files": left_files,
            "limits": {"lines": lim_lines, "files": lim_files},
            "security_outside": outside, "changed": len(changed), "triggers": sorted(hits),
            "head": rs.git(root, "rev-parse", head).strip()[:12]}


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
    if res.get("across"):
        counts = Counter(p["lens"] for p in res["across"])
        line += "; across " + " ".join(f"{lens}:{k}" if lens == "journey" else lens for lens, k in counts.items())
    if res["left_out"]:
        line += "; not sharded: " + ", ".join(f"{k} {v}" for k, v in sorted(res["left_out"].items()))
    if res.get("head"):
        line += f"; head {res['head']}"
    return line


def render(res: dict, with_files: bool = True) -> list[str]:
    out = []
    for s in res["shards"]:
        over = "  (one file over the line limit)" if len(s["files"]) == 1 and s["lines"] > res["limits"]["lines"] else ""
        who = " | ".join(f"{lens}: {' '.join(sets)}" for lens, sets in s["passes"].items())
        out.append(f"s{s['n']}  {len(s['files'])} files  {s['lines']} lines  {s['dir']}  — {who}{over}")
        if with_files:
            out.extend(f"  {f['path']}  +{f['added']}" for f in s["files"])
    for p in res.get("across", []):
        what = "; ".join(p["journeys"]) or ("" if p["lens"] == "reuse" else "acceptance criteria")
        out.append(f"{p['lens']} s{p['n']}  — {' '.join(p['sets'])}" + (f" ({what[:100]})" if what else ""))
    unowned = [f for f in res.get("left_out_files", []) if f["reason"] not in OWNED_ELSEWHERE]
    if unowned:
        out.append("not sharded, and no other step reads them (a product file comes back with --add GLOB):")
        out.extend(f"  {f['reason']}  {f['path']}  +{f['added']}" for f in unowned[:LEFT_SHOWN])
        if len(unowned) > LEFT_SHOWN:
            out.append(f"  +{len(unowned) - LEFT_SHOWN} more: `left_out_files` of the --out file")
    out.append(summary(res))
    return out


# ---------------------------------------------------------------- the delta of a merge

def is_ancestor(root: str, older: str, newer: str) -> bool:
    return subprocess.run(["git", "-C", root, "merge-base", "--is-ancestor", older, newer], capture_output=True).returncode == 0


def foreign_merges(root: str, since: str, head: str = "HEAD") -> list[str]:
    """The merges of another line that HEAD's first-parent line gained after SINCE, oldest first. A merged head that
    holds SINCE is the change's own work. Empty when SINCE is not on that line: a branch cut later has its own sweep,
    and git cannot tell there what this change merged."""
    try:
        since = rs.git(root, "rev-parse", "--verify", "--quiet", since + "^{commit}").strip()
        rows = [line.split() for line in rs.git(root, "rev-list", "--first-parent", "--reverse", "--parents", f"{since}..{head}").splitlines()]
    except ValueError:
        return []
    if not rows or len(rows[0]) < 2 or rows[0][1] != since:
        return []
    return [row[0] for row in rows if len(row) > 2 and not is_ancestor(root, since, row[2])]


def side_changes(root: str, base: str, tip: str) -> dict[str, str]:
    """What one side changed since BASE: {path at BASE (an added file: its path): path at TIP}. A rename keeps one key."""
    fields = rs.git(root, "diff", "--name-status", "-M", "-z", base, tip).split("\0")
    out: dict[str, str] = {}
    i = 0
    while i + 1 < len(fields):
        status = fields[i]
        if status[:1] in ("R", "C"):
            old, new = fields[i + 1], fields[i + 2]
            out[old if status[:1] == "R" else new] = new
            i += 3
        else:
            out[fields[i + 1]] = fields[i + 1]
            i += 2
    return out


def auto_merge(root: str, ours: str, theirs: str) -> tuple[str, set[str]] | None:
    """(the tree, the conflicted files) of the two commits merged again in memory; None when git cannot (before 2.38)."""
    res = subprocess.run(["git", "-C", root, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", ours, theirs],
                         capture_output=True, text=True)
    if res.returncode not in (0, 1):
        return None
    tree, *names = res.stdout.split("\0")
    return tree.strip(), {name for name in names if name}


def exists(root: str, rev: str, path: str) -> bool:
    return subprocess.run(["git", "-C", root, "cat-file", "-e", f"{rev}:{path}"], capture_output=True).returncode == 0


def location_path(line: str) -> str:
    return re.sub(r":\d+(?:-\d+)?$", "", line.split()[0].strip("`,;")) if line.split() else ""


def blob(root: str, rev: str, path: str) -> str:
    return subprocess.run(["git", "-C", root, "rev-parse", "--verify", "--quiet", f"{rev}:{path}"],
                          capture_output=True, text=True).stdout.strip()


def merge_scope(root: str, sha: str, ours_tip: str, theirs_tip: str, hops: list[str]) -> dict:
    """Why each file of one merge's delta is in it, and what the plan of that delta carries besides its shards."""
    base = rs.git(root, "merge-base", ours_tip, theirs_tip).strip()
    ours, theirs = side_changes(root, base, ours_tip), side_changes(root, base, theirs_tip)
    auto = auto_merge(root, ours_tip, theirs_tip)
    why: dict[str, str] = {}
    names: dict[str, set[str]] = {}
    identical = set()   # changed on both sides to the same content: the merge had nothing to combine
    for key in sorted(set(ours) & set(theirs)):
        mine, other = blob(root, ours_tip, ours[key]), blob(root, theirs_tip, theirs[key])
        if mine and mine == other:
            identical.add(key)
            continue
        found = [p for p in (ours[key], theirs[key]) if exists(root, sha, p)]
        path = found[0] if found else ours[key]
        if not found and not exists(root, ours_tip, path) and not exists(root, theirs_tip, path):
            continue   # both sides removed it: nothing was resolved
        why[path] = "both"
        names[path] = {key, ours[key], theirs[key]}
    if auto:
        tree, conflicts = auto
        for path in sorted(conflicts):
            why[path] = "conflict"
        # What the merge commit holds that git alone would not: an edit, an added file or a removed one.
        for path in rs.git(root, "diff", "--name-only", "--no-renames", "-z", tree, sha).split("\0"):
            if path:
                why.setdefault(path, "edit")
    own = {path for key, path in ours.items() if key not in identical}
    locations: dict[str, list[str]] = {}
    dropped = []
    for raw in hops:
        line = raw.strip()
        path = location_path(line)
        if path not in own:
            dropped.append(line)
            continue
        locations.setdefault(path, []).append(line)
        why.setdefault(path, "hop")
    incoming = [p for key, p in theirs.items() if key not in identical and not left_out_reason(p)]   # a removed file too: it may have callers
    return {"key": sha[:12], "salt": sha, "merge": sha, "base": base, "tip": sha, "parents": [ours_tip, theirs_tip], "why": why,
            "names": names, "locations": locations, "dropped_hops": dropped, "auto_tree": auto[0] if auto else "",
            "conflicts_known": auto is not None,
            "own_files": sorted(own), "incoming": incoming}


def range_scope(root: str, start: str, end: str) -> dict:
    """The same for new work, the commits START..END: every file they changed. A merge of another line among them
    is left to its own delta, so what it merged in is not in this one."""
    start = rs.git(root, "rev-parse", "--verify", start + "^{commit}").strip()
    end = rs.git(root, "rev-parse", "--verify", end + "^{commit}").strip()
    if not is_ancestor(root, start, end):
        raise ValueError(f"{start[:12]} is not an ancestor of {end[:12]}")
    rows = [line.split() for line in rs.git(root, "rev-list", "--first-parent", "--reverse", "--parents", f"{start}..{end}").splitlines()]
    skipped = [r[0] for r in rows if len(r) > 2 and not is_ancestor(root, start, r[2])]
    own = [(r[1], r[0]) for r in rows if r[0] not in skipped]
    touched = {p for older, newer in own
               for p in rs.git(root, "diff", "--name-only", "--no-renames", "-z", older, newer).split("\0") if p}
    why = {p: "range" for p in sorted(numstat(root, start, end)) if p in touched}
    return {"key": f"{start[:12]}..{end[:12]}", "salt": f"{start}..{end}", "merge": "", "base": start, "tip": end,
            "spans": own if skipped else [(start, end)], "skipped_merges": skipped, "why": why, "names": {},
            "locations": {}, "dropped_hops": [], "conflicts_known": True, "own_files": [], "incoming": []}


def delta(root: str, spec: str, hops: list[str] | None = None, add: list[str] | None = None) -> dict:
    """A review scope smaller than a sweep, as a plan of `defects` shards. SPEC is a merge commit (the merge's
    delta), a range A..B, or another commit (the range of that commit alone)."""
    if ".." in spec:
        scope = range_scope(root, *spec.split("..", 1))
    else:
        sha = rs.git(root, "rev-parse", "--verify", spec + "^{commit}").strip()
        parents = rs.git(root, "rev-list", "--parents", "-n", "1", sha).split()[1:]
        if not parents:
            raise ValueError(f"{spec} has no parent: name a range A..B")
        if len(parents) > 2:   # the delta compares two sides; a third one would go unread without a word
            raise ValueError(f"{spec} is an octopus merge of {len(parents)} heads: redo it as one merge per head")
        scope = merge_scope(root, sha, parents[0], parents[1], hops or []) if len(parents) > 1 else range_scope(root, parents[0], sha)
    if hops and not scope["merge"]:
        raise ValueError("--hop goes with a merge commit")
    base, tip, why = scope["base"], scope["tip"], scope.pop("why")
    names, locations, salt = scope.pop("names"), scope.pop("locations"), scope.pop("salt")
    added = numstat(root, base, tip)
    kept: dict[str, int] = {}
    left_files = []
    for path in why:
        reason = left_out_reason(path, added.get(path, 0))
        if reason and not any(fnmatch.fnmatch(path, g) for g in add or []):
            left_files.append({"path": path, "reason": reason, "added": max(added.get(path, 0), 0)})
        else:
            kept[path] = max(added.get(path, 0), 0)
    lim_lines, lim_files = limits(root, None, None)
    groups = partition(kept, lim_files, lim_lines)
    if len(groups) > MAX_SHARDS:
        raise ValueError(f"{len(groups)} shards (limit {MAX_SHARDS}): the delta is too large to review")
    paths, markers, _scanned = rs.scan(root, base, tip)
    secure = {rs.place_path(place) for places in rs.security_hits(root, paths, markers).values() for place in places}
    sets = layout(root)["defects"]
    shards = []
    for n, group in enumerate(groups, 1):
        due = [name for name in sets if name != "security" or secure.intersection(group)]
        shards.append({"n": n, "dir": common_dir(group), "lines": sum(kept[p] for p in group),
                       "files": [{"path": p, "added": kept[p], "gui": False, "why": why[p],
                                  "names": sorted(names.get(p, {p}))} for p in group],
                       "locations": [line for p in group for line in locations.get(p, [])],
                       "lenses": ["defects"], "passes": {"defects": due}, "sets": due})
    incoming = {p: 0 for p in scope.pop("incoming")}
    return {**scope, "id": plan_id(shards, salt), "passes": ["defects"], "shards": shards, "left_out_files": left_files,
            "limits": {"lines": lim_lines, "files": lim_files},
            "incoming_shards": [{"n": n, "files": [{"path": p} for p in group]}
                                for n, group in enumerate(partition(incoming, lim_files, lim_lines), 1)]}


def delta_line(res: dict) -> str:
    """The build-log line of one delta."""
    head = f"REVIEW-DELTA: {res['key']} — "
    tail = "" if res["conflicts_known"] else "; conflict files and hand edits not told apart (git before 2.38)"
    shards = res["shards"]
    if not shards:
        return head + "none (no file to review)" + tail
    got = Counter(f["why"] for s in shards for f in s["files"])
    reasons = f"conflict {got['conflict']}, both sides {got['both']}, hand edit {got['edit']}, hop {got['hop']}" if res["merge"] else f"range {got['range']}"
    return (head + f"{len(shards)} shard{'s' if len(shards) != 1 else ''} (plan {res['id']}), {sum(got.values())} files "
            f"({reasons}); passes defects" + tail)


def resolution_diff(root: str, res: dict, shard: dict) -> str:
    """The file a delta pass reads. A merge: for each file of the shard, what each side had and what the merge
    kept. A range: what its commits changed there."""
    base, merge = res["base"], res["merge"]
    if merge:
        ours, theirs = res["parents"]
        out = [f"# Merge {merge[:12]}: {theirs[:12]} (merged in) into {ours[:12]} (this change), merge base {base[:12]}.",
               "# Review the resolution only; each side was reviewed where it was built. Report what the merge lost,",
               "# duplicated or combined wrongly, and where one side's change breaks the other's."]
    else:
        out = [f"# Commits {res['key']}: new work since the last review. Review these changes."]
    parts = []

    def hunks(older: str, newer: str, names: list[str]) -> str:
        return rs.git(root, "diff", "--no-color", "-M", older, newer, "--", *names).rstrip("\n")

    for f in shard["files"]:
        if not merge:
            found = [h for h in (hunks(older, newer, f["names"]) for older, newer in res["spans"]) if h]
            parts.append((f["path"], "\n".join([f"## {f['path']}", *found]) + "\n"))
            continue
        sides = [("This change (merge base -> this branch)", base, ours)]
        if f["why"] != "hop":
            sides += [("Merged in (merge base -> merged head)", base, theirs),
                      ("What the merge kept (this branch -> merge commit)", ours, merge)]
        text = [f"## {f['path']} — " + {"conflict": "conflicted", "both": "changed on both sides", "edit": "edited by hand in the merge",
                                        "hop": "caller or callee"}[f["why"]]]
        if f["why"] == "edit":
            sides.append(("The hand edit (git's automatic merge -> merge commit)", res["auto_tree"], merge))
        for title, older, newer in sides:
            text += [f"### {title}", hunks(older, newer, f["names"]) or "(no change)"]
        parts.append((f["path"], "\n".join(text) + "\n"))
    at = len(out) + len(parts) + 1
    for path, text in parts:
        size = text.count("\n")
        out.append(f"# {path}: lines {at + 1}-{at + size}")
        at += size
    return "\n".join(out) + "\n#\n" + "".join(text for _path, text in parts)


def write_delta(root: str, res: dict, out: str) -> None:
    """The delta plan as FILE.json and one `.s<n>.diff` per shard; for a merge also `.incoming.json` for the
    blast-radius scout."""
    stem = os.path.splitext(os.path.abspath(out))[0]
    os.makedirs(os.path.dirname(stem), exist_ok=True)
    for shard in res["shards"]:
        shard["diff"] = f"{stem}.s{shard['n']}.diff"
        with open(shard["diff"], "w", encoding="utf-8") as fh:
            fh.write(resolution_diff(root, res, shard))
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    if res["merge"]:
        with open(stem + ".incoming.json", "w", encoding="utf-8") as fh:
            json.dump({"shards": res["incoming_shards"], "own_files": res["own_files"]}, fh, indent=1)


# ---------------------------------------------------------------- coverage

PASSES_NAMED = re.compile(r"; passes ([a-z][a-z ]*?)\s*(?:;|$)")
ACROSS_NAMED = re.compile(r"; across ([a-z]+(?::\d+)?(?: [a-z]+(?::\d+)?)*)\s*(?:;|$)")
SHARDS_LINE = re.compile(r"^\s*-?\s*REVIEW-SHARDS: (?:(\d+) shards?\b(?: \(plan ([0-9a-f]+)\))?(.*)|none\b.*)$")
# The ledger id of one objection: the pass, the round when it is not the first, the number (shard offset included).
OBJECTION_ID = r"OBJECTION-[a-z]+-(?:r\d+-)?\d+"
LENS_LINE = re.compile(r"^\s*-?\s*REVIEW-LENS: (r\d+ ([a-z]+)(?: s(\d+)(?:@([0-9a-f]+))?( rest)?)?) — ([A-Za-z-]+), \d+ requests, (\d+) unreached"
                       r"(?:, objections ((?:%s)(?: %s)*))?\s*$" % (OBJECTION_ID, OBJECTION_ID))
DELTA_LINE = re.compile(r"^\s*-?\s*REVIEW-DELTA: ([0-9a-f]{7,40}(?:\.\.[0-9a-f]{7,40})?) — (?:(\d+) shards? \(plan ([0-9a-f]+)\)|none\b)")
PLAN_HEAD = re.compile(r"; head ([0-9a-f]{7,40})\b")
VERDICTS = ("PASS", "CHANGES-REQUIRED")
PARTIAL = ("incomplete", "CHANGES-REQUIRED")
RETURNS = (*VERDICTS, "incomplete", "died", "unread", "base-moved")
# The first line of a shard payload's SCOPE. `compose_payloads.py` writes it, `payload_pass` reads it.
SCOPE_SHARD = "Shard %d%s of the blast radius, a location list, never the diff:"
SCOPE_REST = "The rest of shard %d%s, the locations its first pass did not reach, a location list, never the diff:"
# The same for a pass over the whole change, numbered within its pass name.
SCOPE_ACROSS = "Pass %d%s over the whole change, a location list, never the diff:"
SCOPE_ACROSS_REST = "The rest of pass %d%s over the whole change, the locations it did not reach, a location list, never the diff:"
HEAD_FORM = (r"(?:(?:Shard|Pass) (\d+)(?: \(plan ([0-9a-f]+)\))? (?:of the blast radius|over the whole change)"
             r"|(The rest of (?:shard|pass)) (\d+)(?: \(plan ([0-9a-f]+)\))?(?: over the whole change)?),")
SCOPE_HEAD = re.compile(r"^SCOPE: \|\n[ \t]+" + HEAD_FORM, re.M)
# A SCOPE too large for the payload is staged (`compose_payloads.py` `stage_oversized`): the field then holds the path
# of the file with its text, and the first line is read there.
SCOPE_STAGED = re.compile(r"^SCOPE: (?!\|)(\S.*?) \(staged — ", re.M)
STAGED_HEAD = re.compile(r"\s*" + HEAD_FORM)


def scope_header(shard: int, rest: bool = False, plan: str = "", across: bool = False) -> str:
    """The first line of the SCOPE of a payload composed for one shard, or one pass over the whole change, of the
    plan PLAN (`plan_id`)."""
    form = (SCOPE_ACROSS_REST if rest else SCOPE_ACROSS) if across else (SCOPE_REST if rest else SCOPE_SHARD)
    return form % (shard, " (plan %s)" % plan if plan else "")


def payload_pass(text: str) -> dict:
    """What a reviewer payload covers: {lens, round, shard, rest, plan}. `shard` is 0 for a payload that was not
    composed for one shard (a check round, the tests lens, a scoped follow-up); `plan` is the id of the shard plan
    it was composed from. A staged SCOPE is read from its file; a file that cannot be read names no shard."""
    lens = re.search(r"^LENS: ([a-z]+)\s*$", text, re.M)
    rnd = re.search(r"^ROUND: (\d+)\s*$", text, re.M)
    head = SCOPE_HEAD.search(text)
    staged = None if head else SCOPE_STAGED.search(text)
    if staged:
        try:
            with open(staged.group(1), encoding="utf-8") as fh:
                head = STAGED_HEAD.match(fh.read(400))
        except (OSError, UnicodeDecodeError):
            head = None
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


def sweep_state(log: str) -> dict:
    """The sweep and the deltas LOG records: {count, plan, tail, head, started, deltas: {merge: (shards, plan)}}.
    The sweep is the newest `REVIEW-SHARDS:` line before the first `REVIEW-DELTA:` line; COUNT is None without one."""
    count, plan, tail, deltas = None, "", "", {}
    for raw in log.splitlines():
        m = SHARDS_LINE.match(raw)
        if m and not deltas:
            count, plan, tail = int(m.group(1) or 0), m.group(2) or "", m.group(3) or ""
        d = DELTA_LINE.match(raw)
        if d:
            deltas[d.group(1)] = (int(d.group(2) or 0), d.group(3) or "")
    head = PLAN_HEAD.search(tail)
    return {"count": count, "plan": plan, "tail": tail, "head": head.group(1) if head else "",
            "started": bool(passes(log, plan)), "deltas": deltas}


def open_passes(state: dict, due: list[tuple[str, int]]) -> list[tuple[str, int, str]]:
    """The passes of DUE that STATE (`passes`) does not show complete, each with why."""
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
    return opened


def coverage(log: str, root: str = "", head: str = "HEAD") -> dict:
    """What the build LOG shows of the review it asks for: {measured, plan, due: [(lens, shard)], open:
    [(lens, shard, why)], delta_due: [(merge, shard)], delta_open: [(merge, shard, why)]}. With ROOT, a merge
    since the sweep that has no delta line is open as shard 0."""
    swept = sweep_state(log)
    count, plan = swept["count"], swept["plan"]
    if count is None:
        return {"measured": False, "plan": "", "due": [], "open": [], "delta_due": [], "delta_open": []}

    # Every pass the line names is due on every shard: each pass has a set that is due on any change.
    named = PASSES_NAMED.search(swept["tail"])
    lenses = named.group(1).split() if named else list(EARLIER)
    due = [(lens, n) for n in range(1, count + 1) for lens in lenses]
    across = ACROSS_NAMED.search(swept["tail"])
    for item in across.group(1).split() if across and count else []:
        lens, _, times = item.partition(":")
        due += [(lens, n) for n in range(1, int(times or 1) + 1)]
    delta_due, delta_open = [], []
    for merge, (shards, delta_plan) in swept["deltas"].items():
        mine = [("defects", n) for n in range(1, shards + 1)]
        delta_due += [(merge, n) for _lens, n in mine]
        delta_open += [(merge, n, why) for _lens, n, why in open_passes(passes(log, delta_plan), mine)]
    if root and swept["head"] and swept["started"]:
        for merge in foreign_merges(root, swept["head"], head):
            if not any(merge.startswith(known) for known in swept["deltas"]):
                delta_due.append((merge[:12], 0))
                delta_open.append((merge[:12], 0, "a merge with no delta on record: run `review_shards.py --root <X> --delta %s "
                                   "--out <file> --log <dossier>`" % merge[:12]))
    return {"measured": True, "plan": plan, "due": due, "open": open_passes(passes(log, plan), due),
            "delta_due": delta_due, "delta_open": delta_open}


def delta_name(merge: str, n: int) -> str:
    return f"delta {merge} defects s{n}" if n else f"delta {merge}"


def coverage_lines(res: dict) -> list[str]:
    """One `OPEN` line per pass that is not complete, then the `REVIEW-COVERAGE:` summary."""
    if not res["measured"]:
        return ["REVIEW-COVERAGE: not measured — the build log has no REVIEW-SHARDS line (run this script with --out and --log first)"]
    opened = [(f"{lens} s{n}", why) for lens, n, why in res["open"]]
    opened += [(delta_name(merge, n), why) for merge, n, why in res["delta_open"]]
    total = len(res["due"]) + len(res["delta_due"])
    if not total:
        return ["REVIEW-COVERAGE: nothing to review (REVIEW-SHARDS: none)"]
    tail = ""
    if opened:
        tail = "; open: " + ", ".join(name for name, _ in opened[:8]) + (f", +{len(opened) - 8}" if len(opened) > 8 else "")
    return [f"OPEN  {name}  — {why}" for name, why in opened] + [f"REVIEW-COVERAGE: {total - len(opened)} of {total} passes complete{tail}"]


def coverage_problems(log: str, required: bool, root: str = "", head: str = "HEAD") -> list[str]:
    """The PR gate's view: what the review still owes. REQUIRED makes a build log with no shard plan a problem."""
    res = coverage(log, root, head)
    if not res["measured"]:
        return (["the build log has no `REVIEW-SHARDS:` line: Phase 7 did not shard the scope, so nothing shows that every changed "
                 "file was reviewed; run `review_shards.py --root <X> --base <baseline> --out <file> --log <dossier>` and the passes it names"]
                if required else [])
    out = []
    if res["open"]:
        shown = ", ".join(f"{lens} s{n} ({why})" for lens, n, why in res["open"][:6])
        more = f", +{len(res['open']) - 6}" if len(res["open"]) > 6 else ""
        out.append(f"{len(res['open'])} of the {len(res['due'])} review passes the shard plan asks for have no complete return: {shown}{more}. "
                   "Run each open pass with a payload composed with `--set LENS=<pass> --review-shard <file>:<n>` (the return writes its `REVIEW-LENS:` line)")
    if res["delta_open"]:
        shown = ", ".join(f"{delta_name(merge, n)} ({why})" for merge, n, why in res["delta_open"][:6])
        more = f", +{len(res['delta_open']) - 6}" if len(res["delta_open"]) > 6 else ""
        out.append(f"{len(res['delta_open'])} delta review(s) after a merge are open: {shown}{more}. Run `--set LENS=defects "
                   "--review-shard <delta file>:<n>` on each shard; the sweep stands, so plan no new one")
    return out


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
        base_sets = [name for name in base_sets if name != "style"]
        check("a range: two shards, one standard pass on each; the security set on the auth path, the ux set where the GUI path is",
              dirs == [("api/auth", ["defects"], [name for name in ALL_SETS if name in (*base_sets, "security")]),
                       (".", ["defects"], [name for name in ALL_SETS if name in (*base_sets, "ux")])]
              and res["shards"][0]["passes"] == {"defects": ["correctness", "security", "performance"]}
              and res["shards"][1]["passes"] == {"defects": ["correctness", "performance"]}, dirs)
        check("two shards owe one reuse pass and one journey pass over the acceptance criteria, ux where a screen changed",
              res["across"] == [{"lens": "reuse", "n": 1, "sets": ["architecture", "simplicity"], "journeys": []},
                                {"lens": "journey", "n": 1, "sets": ["journey", "ux"], "journeys": []}], res["across"])
        deep = plan(repo, "HEAD~1", "HEAD", max_lines=100, max_files=25, gui=["web/components/**/*.tsx"], depth="deep")
        check("the deep layout: four passes on each shard, and the line names them",
              [s["lenses"] for s in deep["shards"]] == [["defects", "architecture", "simplicity", "surface"]] * 2
              and deep["shards"][1]["passes"]["surface"] == ["style", "performance", "ux"]
              and "; passes defects architecture simplicity surface" in summary(deep) and "; across" not in summary(deep)
              and deep["across"] == [] and "; passes defects; across reuse journey:1" in summary(res), summary(deep))

        def asked(*tables):
            return sorted(name for table in tables for sets in table.values() for name in sets)

        check("no layout asks a question set twice: standard leaves out style, deep has no journey set",
              asked(LAYOUTS["standard"], {k: ACROSS[k] for k in ("reuse", "journey")})
              == asked(LAYOUTS["standard"], {"whole": ACROSS["whole"]}) == sorted(set(ALL_SETS) - {"style"})
              and asked(LAYOUTS["deep"]) == sorted(set(ALL_SETS) - {"journey"}), LAYOUTS)
        scenario = "## Proof scenario\n\nData: seeded\n\nJourneys:\n%s\n\nStates:\n- empty list\n\n## Build log\n\n"
        six = scenario % "\n".join("- J%d step: list\n  to page" % n for n in range(1, 7))
        check("the journeys are the items under `Journeys:`, a wrapped item joined, the next label left out",
              journeys(six) == ["J%d step: list to page" % n for n in range(1, 7)] and journeys("## Problem\n\n- J1 x\n") == [],
              journeys(six))
        check("a numbered journey list is read like a bulleted one",
              journeys(scenario % "1. J1 pay: list\n   to receipt\n2) J2 refund") == ["J1 pay: list to receipt", "J2 refund"],
              journeys(scenario % "1. J1 pay: list\n   to receipt\n2) J2 refund"))
        line = "- REVIEW-SHARDS: 2 shards (plan aa11bb), 30 files; passes %s; head abc1234\n"
        check("a payload without a shard takes the sets of the layout the run's plan line names",
              unsharded_sets("defects", line % "defects design", "standard") == ("correctness",)
              and unsharded_sets("design", line % "defects design", "standard") == ("architecture", "simplicity", "style", "performance")
              and unsharded_sets("defects", line % "defects architecture simplicity surface", "standard") == ("correctness",)
              and unsharded_sets("defects", line % "defects; across reuse journey:1", "deep") == ("correctness", "performance")
              and unsharded_sets("reuse", line % "defects; across reuse journey:1", "standard") == ("architecture", "simplicity")
              and unsharded_sets("defects", "", "deep") == ("correctness",)
              and unsharded_sets("defects", "", "standard") == ("correctness", "performance"))
        check("more than four journeys are grouped evenly into four",
              [len(g) for g in grouped(journeys(six))] == [2, 2, 1, 1] and [len(g) for g in grouped(["a", "b", "c"])] == [1, 1, 1]
              and grouped([]) == [[]], grouped(journeys(six)))
        flows = plan(repo, "HEAD~1", "HEAD", max_lines=100, max_files=25, gui=[], log=six)
        check("the plan names one journey pass per group, and the line says how many",
              [(p["lens"], p["n"], len(p["journeys"])) for p in flows["across"]] == [("reuse", 1, 0), ("journey", 1, 2), ("journey", 2, 2),
                                                                                    ("journey", 3, 1), ("journey", 4, 1)]
              and "; passes defects; across reuse journey:4;" in summary(flows) and flows["across"][1]["sets"] == ["journey"]
              and coverage(summary(flows))["due"] == [("defects", 1), ("defects", 2), ("reuse", 1)] + [("journey", n) for n in range(1, 5)],
              summary(flows))
        single = plan(repo, "HEAD~1", "HEAD", gui=[], log=six)
        check("a plan of one shard owes two passes: defects, and one over the whole change with every journey",
              [(p["lens"], p["sets"], len(p["journeys"])) for p in single["across"]] == [("whole", ["architecture", "simplicity", "journey"], 6)]
              and coverage(summary(single))["due"] == [("defects", 1), ("whole", 1)], summary(single))
        old_line = "- REVIEW-SHARDS: 2 shards (plan %s), 3 files; passes defects design; head x\n" % res["id"]
        again = plan(repo, "HEAD~1", "HEAD", max_lines=100, max_files=25, gui=[], log=old_line)
        check("a build log whose plan line names `design` keeps its passes when the plan is made again",
              again["passes"] == ["defects", "design"] and again["across"] == []
              and again["shards"][0]["passes"] == {"defects": ["correctness", "security"],
                                                   "design": ["architecture", "simplicity", "style", "performance"]}
              and coverage(summary(again))["due"] == coverage(old_line)["due"], summary(again))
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
                      "passes defects; across reuse journey:1; not sharded: docs 1, lockfiles 1, tests 1; head %s" % (res["id"], res["head"])
              and res["id"] == plan_id(res["shards"]), line)
        check("a lockfile trigger is outside the shards", res["security_outside"] == ["pnpm-lock.yaml"], res["security_outside"])
        res_add = plan(repo, "HEAD~1", "HEAD", max_lines=1500, max_files=25, add=["docs/*"], gui=[])
        check("--add pulls a left-out path back in",
              [f["path"] for f in res_add["shards"][0]["files"]] == ["api/auth/session.ts", "api/calls/start.ts", "docs/voice.md", "web/components/call.tsx"]
              and res_add["left_out"] == {"lockfiles": 1, "tests": 1}, res_add)
        one = summary(res_add)
        check("one shard reads as one shard", one.startswith("REVIEW-SHARDS: 1 shard (plan %s), 4 files, 151 added lines" % res_add["id"]), one)
        lines_ = render(res, with_files=True)
        check("render: a header per shard, its files, the summary last",
              lines_[0] == "s1  1 files  60 lines  api/auth  — defects: correctness security performance"
              and lines_[1] == "  api/auth/session.ts  +60" and lines_[-1] == line, lines_)
        bare = render(res, with_files=False)
        check("render without files is the headers, the passes over the whole change, the left-out files no step reads, and the summary",
              [l.split("  ")[0] for l in bare[:4]] == ["s1", "s2", "reuse s1", "journey s1"] and bare[5] == "  docs  docs/voice.md  +1"
              and len(bare) == 7, bare)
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
    with tempfile.TemporaryDirectory() as staging:
        def staged(scope_first: str, name: str = "scope.md", write: bool = True) -> str:
            path = os.path.join(staging, name)
            if write:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("%s\n  src/a.ts (new file)\nChange requests must stay inside it.\n" % scope_first)
            return "MODE: review\nLENS: defects\nSCOPE: %s (staged — read it whole)\nROUND: 3\nPAYLOAD-END: x 1\n" % path

        check("a staged SCOPE names its shard and plan from the staged file",
              payload_pass(staged(scope_header(4, plan="ab12cd"))) == {"lens": "defects", "round": 3, "shard": 4, "rest": False, "plan": "ab12cd"}
              and lens_line(staged(scope_header(4, plan="ab12cd")), "PASS", 0, 0) == "REVIEW-LENS: r3 defects s4@ab12cd — PASS, 0 requests, 0 unreached")
        check("a staged SCOPE of a rest pass and of a pass over the whole change are read the same way",
              payload_pass(staged(scope_header(2, rest=True)))["rest"] is True
              and payload_pass(staged(scope_header(3, plan="aa11", across=True))) == {"lens": "defects", "round": 3, "shard": 3, "rest": False, "plan": "aa11"})
        check("a staged SCOPE that was written by hand, or whose file is gone, names no shard",
              payload_pass(staged("src/a.ts :: f (changed)"))["shard"] == 0
              and payload_pass(staged(scope_header(4), "gone.md", write=False))["shard"] == 0)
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
    check("coverage: before any delta, the newest shard plan is the one that counts",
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
    check("coverage: a plan line that names no pass is held to `defects` and `design`",
          coverage(two.replace("; passes defects design", ""))["due"] == coverage(two)["due"])
    across = two.replace("passes defects design", "passes defects; across reuse journey:2")
    done = across + "".join("- REVIEW-LENS: r1 %s — PASS, 0 requests, 0 unreached\n" % name
                            for name in ("defects s1", "defects s2", "reuse s1", "journey s1", "journey s2 rest"))
    check("coverage: every pass over the whole change the line names is due, and no other",
          coverage(across)["due"] == [("defects", 1), ("defects", 2), ("reuse", 1), ("journey", 1), ("journey", 2)]
          and [(lens, n) for lens, n, _ in coverage(done)["open"]] == [("journey", 2)], coverage(done))
    body = "LENS: journey\nROUND: 1\nSCOPE: |\n  %s\n"
    check("a payload of a pass over the whole change names its number, and so does its rest pass",
          payload_pass(body % scope_header(3, plan="ab12cd", across=True))
          == {"lens": "journey", "round": 1, "shard": 3, "rest": False, "plan": "ab12cd"}
          and payload_pass(body % scope_header(2, rest=True, across=True))
          == {"lens": "journey", "round": 1, "shard": 2, "rest": True, "plan": ""})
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
    with tempfile.TemporaryDirectory() as repo:
        def git_(*a):
            return subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *a],
                                  capture_output=True, text=True)

        def commit(files: dict, msg: str) -> None:
            for rel, text in files.items():
                os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
                with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                    fh.write(text)
            git_("add", "-A")
            git_("commit", "-q", "-m", msg)

        def body(first: str, last: str) -> str:
            return "".join([first + "\n", *("const x%d = %d\n" % (n, n) for n in range(20)), last + "\n"])

        git_("init", "-q", "-b", "main")
        commit({"src/clash.ts": "a\n", "src/both.ts": body("top", "end"), "src/own.ts": "o\n", "src/theirs.ts": "t\n"}, "base")
        git_("checkout", "-q", "-b", "upstream")
        git_("checkout", "-q", "-b", "change", "main")
        commit({"src/clash.ts": "ours\n", "src/both.ts": body("top ours", "end"), "src/own.ts": "o2\n"}, "change")
        start = git_("rev-parse", "HEAD").stdout.strip()
        dos = os.path.join(repo, ".git", "W-1.md")   # outside the tree the merges commit

        def cli(*argv: str) -> tuple[int, str]:
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
                rc = main(["--root", repo, *argv])
            return rc, out.getvalue() + err.getvalue()

        def logged() -> str:
            with open(dos, encoding="utf-8") as fh:
                return fh.read()

        def append(line: str) -> None:
            with open(dos, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

        with open(dos, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n")
        cli("--base", "main", "--out", os.path.join(repo, ".git", "shards.json"), "--log", dos)
        swept = sweep_state(logged())
        check("delta: the plan line records the head it was made on", swept["head"] == start[:12], swept)
        for lens in ("defects", "whole"):
            append("- REVIEW-LENS: r1 %s s1@%s — PASS, 0 requests, 0 unreached" % (lens, swept["plan"]))
        git_("checkout", "-q", "upstream")
        commit({"src/clash.ts": "theirs\n", "src/both.ts": body("top", "end theirs"), "src/theirs.ts": "t2\n",
                "src/new.ts": "n\n"}, "upstream")
        git_("checkout", "-q", "change")
        conflicted = git_("merge", "--no-ff", "upstream").returncode
        commit({"src/clash.ts": "ours and theirs\n"}, "merge")
        merge = git_("rev-parse", "HEAD").stdout.strip()

        res = coverage(logged(), repo)
        check("coverage: a merge with no delta on record is open, and names the delta, not the sweep",
              not res["open"] and [(m, n) for m, n, _ in res["delta_open"]] == [(merge[:12], 0)]
              and coverage_lines(res)[-1].endswith("open: delta %s" % merge[:12]) and "--delta" in coverage_problems(logged(), True, repo)[0],
              coverage_lines(res))
        rc, out = cli("--base", "main", "--out", os.path.join(repo, ".git", "again.json"), "--log", dos)
        check("delta: a new plan after a merge is refused once the sweep has returns, and the message names both ways on",
              rc == 2 and "the sweep stands" in out and "--delta <merge sha>" in out and "--delta %s..HEAD" % start[:12] in out
              and logged().count("REVIEW-SHARDS:") == 1, out)
        got = delta(repo, merge)
        files = {f["path"]: f["why"] for s in got["shards"] for f in s["files"]}
        check("delta: a conflicted file is in it", conflicted == 1 and files.get("src/clash.ts") == "conflict", files)
        listed = [f["path"] for s in got["shards"] for f in s["files"]]
        check("delta: a conflicted file is listed once, not again as a hand edit",
              listed.count("src/clash.ts") == 1 and "hand edit 0" in delta_line(got), listed)
        check("delta: a file both sides changed with no conflict is in it", files.get("src/both.ts") == "both", files)
        check("delta: a file only the merged-in side or only this change touched is not",
              sorted(files) == ["src/both.ts", "src/clash.ts"], files)
        hopped = delta(repo, merge, ["src/own.ts:1 (caller)", "src/theirs.ts:1 (callee)"])
        check("delta: a hop counts in the change's own files only",
              {f["path"]: f["why"] for s in hopped["shards"] for f in s["files"]}.get("src/own.ts") == "hop"
              and hopped["shards"][0]["locations"] == ["src/own.ts:1 (caller)"] and hopped["dropped_hops"] == ["src/theirs.ts:1 (callee)"],
              hopped)
        out_json = os.path.join(repo, ".git", "delta.json")
        rc, out = cli("--delta", merge, "--out", out_json, "--log", dos)
        plan_json = json.load(open(out_json))
        seen = open(plan_json["shards"][0]["diff"], encoding="utf-8").read()
        check("delta: the CLI logs the line and writes each side and what the merge kept",
              rc == 0 and "- REVIEW-DELTA: %s — 1 shard (plan %s), 2 files (conflict 1, both sides 1, hand edit 0, hop 0); passes defects\n"
              % (merge[:12], plan_json["id"]) in logged() and "+ours and theirs" in seen and "+theirs" in seen and "+ours" in seen
              and plan_json["shards"][0]["passes"] == {"defects": ["correctness", "performance"]}, out + seen)
        check("delta: its plan id is bound to the merge", plan_json["id"] != plan_id(plan_json["shards"]), plan_json["id"])
        res = coverage(logged(), repo)
        check("coverage: a recorded delta with no return is open, the sweep is not",
              not res["open"] and [(m, n) for m, n, _ in res["delta_open"]] == [(merge[:12], 1)], res)
        append("- REVIEW-SHARDS: 3 shards (plan cc22dd), 9 files, 90 added lines (limit 25 files, 1500 lines); security none; ux none; passes defects design")
        append("- REVIEW-LENS: r2 defects s1@%s — PASS, 0 requests, 0 unreached" % plan_json["id"])
        res = coverage(logged(), repo)
        check("coverage: after a merge with its delta review returned, everything is complete, whatever a later plan line says",
              not res["open"] and not res["delta_open"] and coverage_lines(res) == ["REVIEW-COVERAGE: 3 of 3 passes complete"]
              and coverage_problems(logged(), True, repo) == [], coverage_lines(res))
        git_("checkout", "-q", "upstream")
        commit({"src/theirs.ts": "t3\n"}, "upstream again")
        git_("checkout", "-q", "change")
        git_("merge", "-q", "--no-ff", "-m", "merge 2", "upstream")
        second = git_("rev-parse", "HEAD").stdout.strip()
        rc, out = cli("--delta", second, "--out", out_json, "--log", dos)
        res = coverage(logged(), repo)
        check("delta: a merge with an empty delta is recorded as none and owes nothing",
              rc == 0 and "- REVIEW-DELTA: %s — none (no file to review)\n" % second[:12] in logged() and not res["delta_open"]
              and len(res["delta_due"]) == 1, out)
        git_("checkout", "-q", "-b", "side")
        commit({"src/side.ts": "s\n"}, "own side branch")
        git_("checkout", "-q", "change")
        git_("merge", "-q", "--no-ff", "-m", "own", "side")
        check("coverage: a branch of the change's own work merged back is no merge to record",
              not coverage(logged(), repo)["delta_open"])
        git_("checkout", "-q", "main")
        git_("merge", "-q", "--no-ff", "-m", "land", "change")
        check("delta: on a branch whose first-parent line does not hold the sweep's head, no merge is read into it",
              foreign_merges(repo, start[:12]) == [])
        git_("checkout", "-q", "change")
        old = "".join(l for l in logged().splitlines(True) if "REVIEW-DELTA" not in l and "plan cc22dd" not in l)
        old = old.replace("; head %s" % start[:12], "")
        res = coverage(old, repo)
        check("coverage: a plan line with no head, from before deltas, is judged as before, a merge after it too",
              res == coverage(old) and not res["open"] and not res["delta_due"]
              and coverage_lines(res) == ["REVIEW-COVERAGE: 2 of 2 passes complete"] and coverage_problems(old, True, repo) == []
              and [(lens, n) for lens, n, _ in coverage(old.replace("REVIEW-LENS: r1 whole", "X"), repo)["open"]] == [("whole", 1)], res)
        before = git_("rev-parse", "HEAD").stdout.strip()
        commit({"src/fix.ts": "f\n"}, "new work 1")
        commit({"src/own.ts": "o3\n"}, "new work 2")
        after = git_("rev-parse", "HEAD").stdout.strip()
        key = "%s..%s" % (before[:12], after[:12])
        rc, out = cli("--delta", "%s..%s" % (before, after), "--out", out_json, "--log", dos)
        plan_json = json.load(open(out_json))
        check("range: every file of its two commits is listed and logged",
              rc == 0 and [f["path"] for f in plan_json["shards"][0]["files"]] == ["src/fix.ts", "src/own.ts"]
              and "- REVIEW-DELTA: %s — 1 shard (plan %s), 2 files (range 2); passes defects\n" % (key, plan_json["id"]) in logged()
              and "+o3" in open(plan_json["shards"][0]["diff"], encoding="utf-8").read(), out)
        res = coverage(logged(), repo)
        check("coverage: a range delta with no return is open and named",
              [(m, n) for m, n, _ in res["delta_open"]] == [(key, 1)] and "delta %s defects s1" % key in coverage_lines(res)[-1],
              coverage_lines(res))
        append("- REVIEW-LENS: r3 defects s1@%s — PASS, 0 requests, 0 unreached" % plan_json["id"])
        check("coverage: a range delta with its pass returned is complete", not coverage(logged(), repo)["delta_open"])
        ranged = os.path.join(repo, ".git", "W-2.md")   # a sweep and a range delta, no merge after the sweep's head
        with open(ranged, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-2\n---\n\n## Build log\n\n- REVIEW-SHARDS: 1 shard (plan aa11bb), 1 files, 1 added lines; passes defects\n"
                     "- REVIEW-DELTA: %s — 1 shard (plan %s), 2 files (range 2); passes defects\n" % (key, plan_json["id"]))
        rc, out = cli("--base", "main", "--out", os.path.join(repo, ".git", "again.json"), "--log", ranged)
        check("delta: after any delta line a new plan is refused, since coverage would not read it",
              rc == 2 and "REVIEW-DELTA" in out and "REVIEW-SHARDS: 2" not in open(ranged, encoding="utf-8").read(), out)
        commit({"src/fix.test.ts": "t\n"}, "tests only")
        rc, out = cli("--delta", "HEAD", "--out", out_json, "--log", dos)
        check("range: one commit of tests only is an empty delta",
              rc == 0 and "none (no file to review)" in out and not coverage(logged(), repo)["delta_open"], out)
        commit({"src/later.ts": "l\n"}, "no delta for this one")
        check("coverage: a commit after the sweep with no range delta owes nothing", not coverage(logged(), repo)["delta_open"])
        over = delta(repo, "%s..HEAD" % start)
        check("range: a merge of another line in it is left to its own delta",
              [f["path"] for s in over["shards"] for f in s["files"]] == ["src/fix.ts", "src/later.ts", "src/own.ts", "src/side.ts"]
              and over["skipped_merges"] == [merge, second], over)
    with tempfile.TemporaryDirectory() as repo:
        git_("init", "-q", "-b", "main")
        commit({"src/stacked.ts": body("top", "end")}, "base")
        git_("checkout", "-q", "-b", "upstream")
        commit({"src/stacked.ts": body("top up", "end"), "src/same.ts": "s\n"}, "upstream")
        git_("checkout", "-q", "-b", "change")
        commit({"src/stacked.ts": body("top up", "end change"), "src/own.ts": "o\n"}, "change")
        git_("checkout", "-q", "main")
        git_("merge", "-q", "--squash", "upstream")
        git_("commit", "-q", "-m", "squash upstream")
        git_("checkout", "-q", "change")
        git_("merge", "-q", "--no-ff", "-m", "merge", "main")
        got = delta(repo, git_("rev-parse", "HEAD").stdout.strip(), ["src/same.ts:1 (callee)"])
        check("delta: a squash-landed upstream adds only the file this change took further, not the identical one",
              {f["path"]: f["why"] for s in got["shards"] for f in s["files"]} == {"src/stacked.ts": "both"}
              and got["dropped_hops"] == ["src/same.ts:1 (callee)"], got)
    with tempfile.TemporaryDirectory() as repo:
        git_("init", "-q", "-b", "main")
        commit({"src/gone.ts": "g\n", "src/own.ts": "o\n"}, "base")
        for name in ("one", "two"):
            git_("checkout", "-q", "-b", name, "main")
            commit({f"src/{name}.ts": name + "\n"}, name)
        git_("checkout", "-q", "-b", "change", "main")
        commit({"src/own.ts": "o2\n"}, "change")
        git_("merge", "-q", "--no-ff", "-m", "octopus", "one", "two")
        try:
            refused = str(delta(repo, "HEAD"))
        except ValueError as err:
            refused = str(err)
        check("delta: an octopus merge is refused, never read as two sides", "octopus merge of 3 heads" in refused, refused)
        git_("checkout", "-q", "one")
        git_("rm", "-q", "src/gone.ts")
        git_("commit", "-q", "-m", "remove")
        git_("checkout", "-q", "change")
        git_("merge", "-q", "--no-ff", "-m", "merge", "one")
        got = delta(repo, "HEAD")
        check("delta: a file the merged-in side removed is in the scout's file list",
              "src/gone.ts" in [f["path"] for s in got["incoming_shards"] for f in s["files"]], got["incoming_shards"])
    with tempfile.TemporaryDirectory() as repo:
        git_("init", "-q", "-b", "main")
        commit({"src/untouched.ts": "u\n", "src/own.ts": "o\n", "src/theirs.ts": "t\n"}, "base")
        git_("checkout", "-q", "-b", "upstream")
        commit({"src/theirs.ts": "t2\n"}, "upstream")
        git_("checkout", "-q", "-b", "change", "main")
        commit({"src/own.ts": "o2\n"}, "change")
        git_("merge", "-q", "--no-ff", "-m", "clean", "upstream")
        got = delta(repo, "HEAD")
        check("delta: a clean merge with no hand edit is empty", not got["shards"] and "none" in delta_line(got), got)
        commit_at = os.path.join(repo, "src", "untouched.ts")
        with open(commit_at, "w", encoding="utf-8") as fh:
            fh.write("edited in the merge\n")
        git_("add", "-A")
        git_("commit", "-q", "--amend", "--no-edit")
        got = delta(repo, "HEAD")
        write_delta(repo, got, os.path.join(repo, ".git", "edit.json"))
        check("delta: a hand edit in a file neither side touched is in a clean merge's delta",
              {f["path"]: f["why"] for s in got["shards"] for f in s["files"]} == {"src/untouched.ts": "edit"}
              and "hand edit 1" in delta_line(got)
              and "+edited in the merge" in open(got["shards"][0]["diff"], encoding="utf-8").read(), got)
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
    ap.add_argument("--delta", metavar="REV", help="with --root: the review scope of a merge commit, a commit or a range A..B, as `defects` shards")
    ap.add_argument("--hop", action="append", default=[], metavar="LOCATION",
                    help="with --delta: a caller or callee of a member the merged-in side changed, e.g. 'src/a.py:12 (caller)'")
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
                res = coverage(fh.read(), args.root or "", args.head)
        except OSError as err:
            return unusable(str(err))
        print("\n".join(coverage_lines(res)))
        return 1 if res["open"] or res["delta_open"] or not res["measured"] else 0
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
    if not args.root or not (args.base or args.delta):
        return unusable("--root and --base (or --delta) are required")
    if args.hop and not args.delta:
        return unusable("--hop goes with --delta")
    if bool(args.out) != bool(args.log):
        return unusable("--out and --log go together: the shard file a payload is composed from is the plan the build log holds")
    if args.log and (args.max_lines or args.max_files):
        return unusable("--max-lines and --max-files only show what other limits would give: the plan a build is held to uses the "
                        "profile's review.shard_lines and review.shard_files")
    log = ""
    if args.log and os.path.isfile(args.log):
        with open(args.log, encoding="utf-8") as fh:
            log = fh.read()
    if args.delta:
        root = os.path.abspath(args.root)
        try:
            res = delta(root, args.delta, args.hop, args.add)
        except ValueError as err:
            return unusable(str(err))
        for s in res["shards"]:
            print(f"s{s['n']}  {len(s['files'])} files  {s['dir']}  — defects: {' '.join(s['passes']['defects'])}")
            for f in s["files"]:
                print(f"  {f['why']}  {f['path']}")
            for line in s["locations"]:
                print(f"    {line}")
        for f in res["left_out_files"]:
            print(f"  not reviewed ({f['reason']}): {f['path']}")
        for line in res["dropped_hops"]:
            print(f"  hop dropped, not a file of this change: {line}")
        for sha in res.get("skipped_merges", []):
            print(f"  merge {sha[:12]} is not in this delta: it owes its own (--delta {sha[:12]})")
        line = delta_line(res)
        print(line)
        if args.log:
            write_delta(root, res, args.out)
            if sweep_state(log)["count"] is None:
                print("not logged: the build log has no sweep yet, and the sweep reads this merge")
            else:
                import dossier_edit
                print(dossier_edit.log_or_say(args.log, [line]))
        return 0
    swept = sweep_state(log)
    merged = foreign_merges(os.path.abspath(args.root), swept["head"], args.head) if swept["head"] and swept["started"] else []
    if merged:
        return unusable(f"a merge came in after the sweep ({', '.join(sha[:12] for sha in merged)}): the sweep stands and no new "
                        "plan is made. Review each merge with --delta <merge sha>, and new work since the sweep's head with "
                        f"--delta {swept['head']}..HEAD (<from>..<to>)")
    if args.log and swept["deltas"]:
        return unusable("the build log holds a REVIEW-DELTA line, so coverage no longer reads a new plan: the sweep stands. Review "
                        "new work with --delta <from>..<to>, a merge with --delta <merge sha>")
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
