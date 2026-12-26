#!/usr/bin/env python3
"""Hold a change until every measured fact that needs an answer has one: the code changed and the fact is gone, or the build log carries a ruling for it.

A review finding that a script can measure must not depend on a reviewer who sees it and an
orchestrator who acts on it. Some facts the `rf_*.py` producers measure are of that kind: a
lint rule the change switched off, a list of values that now exists twice, a dependency nothing
imports, a helper written a second time, a copied block, an export nothing reads, a name that a
sibling branch adds too, a call that drops the outcome it was given. A second
source is the build log itself: a `NOTICED:` line that names a file of this change is a problem
the build saw in its own code, and an `OBJECTION:` line is a reviewer's finding that the
contract, a behaviour or the approach must be different. A third is the contract: after the
merge the dossier's `## Contract` is amended by hand, so a member whose signature the code no
longer carries is a change that nobody recorded. This script collects all of them and matches
them with the rulings in the dossier's `## Build log`. It prints what is open and exits 1 while
one item is open.

# Usage

    fact_gate.py --root DIR --base SHA [--head HEAD] --dossier PATH [--pr-section] [--out FILE.json] [--log]
    fact_gate.py --root DIR --base SHA --dossier PATH --crs FILE.md [--round N] [--fix-noticed KEY|all ...] [--log]
    fact_gate.py --self [--root DIR] [--base SHA]
    fact_gate.py --selftest

Prints one line per item, open ones first, then one summary line:

    OPEN   suppression  apps/api/store.ts acme/tenant-scope  — apps/api/store.ts:310  comment — oxlint-disable-next-line; no reason given (4 places in this file)
    OPEN   noticed      apps/api/auth.ts:153  — latent-bug — the call is not refused while the organisation is set up
    OPEN   objection    OBJECTION-design-1  — apps/api/mint.ts:40  should-fix — the mint returns expiresInSeconds, and no client reads it
    RULED  value-set    apps/api/kinds.ts [active,closed,+2]  — owner-accepted: DR-4 keeps the worker free of the API package
    FIXED  noticed      apps/api/poll.ts:74  — 1a2b3c4 the poller waits for the lock
    BAD    FACT-RULED: twin apps/api/bind.ts bindChat — later: in another change  (the tag `later` is not one of the tags)
    FACT-GATE: 9 items, 6 answered, 3 open | FACT-GATE: no item needs an answer

`--pr-section` prints instead the Markdown that the PR description must carry, so that the
person who reviews the PR reads every exception the build kept: `## Kept exceptions` (the ruled
facts) and `## Known issues` (the `NOTICED:` items that were kept, the pre-existing ones, and those in files
the change did not touch). `--log` appends the summary line to the dossier's Build log.

`--crs FILE.md` writes the open measured facts as a change-request document in the form
`check_crs.py` checks, one `## CR-<n>` per item, so that the Phase 7 fix round takes them like a
lens's requests (`compose_payloads.py --crs`). With `--log` it also appends one ledger line per
request, `r1 facts: CR-facts-<n> ... [cat: fact-<kind>] — accepted blocker`. `--round N` names the
review round: the requests of round 2 start at `CR-1001`, those of round 3 at `CR-2001`, so an id
names one request in the whole build.

An open `noticed` item joins that document only when `--fix-noticed <key>` names it (the key as
the `OPEN` or `PRIOR` line prints it; `all` takes every open one): a problem that a person or a lens
described needs its triage first, and this flag is how a triage of `blocker` reaches the fix
round. A key that is not an open or pre-existing `noticed` item is refused
with exit 2.

A run that logged a `FACT-GATE:` line before `new-clone`, `unused-export` and `sibling-name` existed is
not held for those three: `--log` writes `FACT-KINDS:` before a run's first gate line, and a log
whose first gate line has none above it is such a run. `unused-export` is not held once the log has a
`TESTS-SPLIT:` line. Every run keeps its open measured facts in
`<root>/.agent-staging/review-context/<ID>.known.json` for `review_context.py`.

`--self` is for the agent that writes the code, before it reports: the measured facts on the lines
its branch wrote, each with what to change, and no dossier (not `unused-export`: the reader of an
export may be in another package's branch). The base is the commit the current
branch started from (the oldest entry of its reflog) unless `--base` names one. It prints
`FACT-SELF: <n> open` or `FACT-SELF: none` and exits 1 while a fact is open. `verify_return.py
--facts` measures the same on the returned branch, so a fact the agent leaves comes back to it.

# The items

| Kind | Measured by | Key |
|---|---|---|
| `suppression` | `rf_suppressions.py`: a suppression comment, a type escape, a rule switched off, an ignore entry, a skipped test | `<path> <rule>` |
| `value-set` | `rf_value_sets.py`: a list of values that exists at a second place | `<path> [v1,v2,+n]` |
| `unused-dep` | `rf_dependencies.py`: a new runtime dependency that nothing uses | `<manifest> <name>` |
| `twin` | `rf_twins.py`: a new function whose body another function has | `<path> <name>` |
| `swallowed-error` | `rf_error_paths.py`: a `catch` that drops the error it caught, in TypeScript and JavaScript (the `failure/swallow` markers of `review_signals.py`; a handler that only checks input is left out) | `<path> <function>` |
| `long-function` | `rf_observables.py`: a function this change wrote, or made longer, past the profile's `review.function_lines` | `<path> <name>` |
| `new-clone` | `rf_duplicates.py`: `GATE_LINES` or more lines of code this change wrote that another file also holds | `<path> <other path>` |
| `unused-export` | `rf_exports.py`: a new export that no other file names and no dead-code configuration keeps | `<path> <name>` |
| `sibling-name` | `rf_exports.py`: a new export whose name an in-flight sibling dossier's branch adds too | `<path> <name>` |
| `noticed` | a build-log line `NOTICED: <path[:line]> — <kind> — <issue>` whose path is a tracked file that the change touched | `<path[:line]>` |
| `objection` | a build-log line `OBJECTION: <id> — <path:line> — <severity> — <claim>`, which the review round's script writes for each `OBJECTION-n` section a reviewer filed | `<id>`, as `OBJECTION-design-1` (`OBJECTION-design-r2-1` from round 2) |
| `set-aside` | a ledger line whose newest triage is `follow-up` or `escalate`, for a change request that no `NOTICED:` line names | the request's ledger id, as `CR-design-3` |
| `contract-drift` | `rf_contract_drift.py`, once the build log has a `MERGE` line: a member of `## Contract` whose signature the code does not carry, or that the code does not have | `<path> <member>` |

The gate reads the path of a `NOTICED:` key as git names it: `\\` is `/`, `#L50` is `:50`, `./` is
removed, and an absolute path into a worktree of this repository (also a removed package worktree,
`<main checkout>-...`) is the path inside it. A path that is the end of exactly one tracked file
names that file. A file that the change deleted is a file of the change.

A key is a pipeline note only when it clearly is one: a path under `.discovery/` or
`.agent-staging/`, a path that leaves the repository (`../`, or an absolute path outside it), or
free text that holds no file name. The gate prints it as `INFO`. It is never an open item, and the
PR description lists it under `## Known issues`. Every other key that names no file (a wrong path,
a directory, a list of paths) holds the change: nobody can tell whether the change wrote the place.

# The answers

1. Change the code. The fact is gone at the next run. For a `noticed` item, log
   `NOTICED-FIXED: <path[:line]> — <commit> <what changed>`; the commit must be in this change.
   For an `objection`, amend the contract, write the tests first, change the code, and log
   `OBJECTION-AMENDED: <id> — <commit> <what changed> [cat: <slug>]`; the commit must be in this
   change. The slug names the kind of finding as a ledger line does, so that Phase 8c counts it.
2. Or rule it, one build-log line per item:

       FACT-RULED: <kind> <key> — <tag>: <reason>

| Tag | Meaning | The reason must name | Not for |
|---|---|---|---|
| `not-a-defect` | the fact is correct and is no problem here | a `path:line` that shows it | |
| `rule-misfit` | the rule or check does not fit this case, or a producer flagged a `noticed` item in error | why, in four words or more | `objection`, and a `noticed` defect on lines this change wrote |
| `third-party` | generated or vendored code, or a library forces the form | which, in four words or more | `noticed` |
| `owner-accepted` | the owner decided to keep it | a `DR-<n>` of this dossier, or the id of an `OWNER-RULING` line | |
| `follow-up` | real, and tracked outside this change | a tracker key, a dossier id, a deferred id or a URL | `suppression`, `swallowed-error`, a `long-function` this change wrote, a `noticed` defect on lines this change wrote, and a `blocking` objection |

For an `objection`, `not-a-defect` says that the present form is right: the reason names the
place that shows it (the reader the reviewer did not find, the caller that needs the member).
A `blocking` objection is amended here, shown wrong, or accepted by the owner. The build alone
never moves it to a later change.

The `REVIEW-LENS:` line of a review return names the objections that return filed. An id it names
with no `OBJECTION:` line in the build log is an open item that no ruling answers: append the
line the review result holds (`objections[].line`), or run the pass again.

A `set-aside` item has one answer: a `NOTICED:` line that names the request's id and that the gate
holds or lists. A pipeline note tracks nothing. The triage
decided that this round does not fix the request, so that line is all that tracks it. With the
line the item is gone, and the `noticed` item of that place is held and listed as any other.

A `contract-drift` item has two answers, and no tag but `rule-misfit` (the comparison read the
two signatures wrongly). When the code is right, the contract takes its signature:
`rf_contract_drift.py --root <root> --dossier <dossier> --amend --log <dossier>` writes it and
logs `CONTRACT-AMEND:`. When the contract is right, the code changes back. A member that the
code no longer has leaves `## Contract` by hand. What the comparison never reads as drift (a
line the formatter wrapped, the body of a function) is in the header of that script. A member
of a test file is not held once the build log has a `TESTS-SPLIT:` line: the tests branch has
the file.

A `follow-up` must name something a person will meet again. A tracker key or a URL is taken as
written. A dossier id (`W-<n>`) must be a dossier of this repository. A deferred id (`D-<n>`)
must be an item of this dossier's deferred record that is not `wontfix`
(`build_records.py deferred add` writes the item and prints its id), and it is refused when the
repository profile turns the deferred report off (`features.deferred: false`): nobody reads the
record there, so the id tracks nothing.

The change is what `--base..--head` wrote, measured from a later commit when one bounds it
better (`review_signals.change_base`): the newest `SYNC: merged <target>@<sha>` commit of the
build log, or the merge base when `--base` is a target branch that moved. The target's merged
code is never held against this change; a `NOTE   base:` line says when the base moved.

A `noticed` item with a line number holds the change only when its lines meet a hunk of
`git diff -U0` over the range: the file is new, or a changed line (a removed one too) lies within
three lines of the place. The hunks of every commit of the range count, not only those of the
head: a line number is of the head it was written on, and a later commit can move the line. A
`NOTICED:` line with no line number always holds. Every other item in a file of the change is pre-existing: it prints as `PRIOR`, it blocks nothing, and the PR
description lists it under `## Known issues`. A ruling or a `NOTICED-FIXED:` line still answers it,
and `--fix-noticed <key>` still adds it to the fix round.

A defect kind is one that names `bug`, `race`, `security`, `supply-chain`, `data-loss`,
`correctness`, `regression` or `leak`. A defect on lines this change wrote is fixed here, shown
not to be one, or accepted by the owner. The build alone never moves it to a later change.

Exit codes: 0 no item is open; 1 an item is open or a ruling is not valid; 2 unusable input.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import os
import pickle
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections import defaultdict
import threading
import time

import dossier_edit
import review_shards
import review_signals as rs

# What an agent's own branch can be held for (`--self`, `verify_return.py --facts`); the whole set needs the merged tree.
SELF_PRODUCERS = ("rf_suppressions", "rf_value_sets", "rf_dependencies", "rf_twins", "rf_observables", "rf_error_paths", "rf_duplicates")
PRODUCERS = SELF_PRODUCERS + ("rf_exports",)
KINDS = ("suppression", "value-set", "unused-dep", "twin", "swallowed-error", "long-function", "new-clone", "unused-export", "sibling-name", "noticed", "objection", "set-aside", "contract-drift")
# A run whose first `FACT-GATE:` line was logged before these kinds existed is mid-review: they are not held on it,
# because its reviewers and fix rounds never heard of them. `--log` writes KINDS_LINE before a run's first such line.
KINDS_LINE = "FACT-KINDS: new-clone unused-export sibling-name"
LATE_PRODUCERS = ("rf_duplicates", "rf_exports")
GATE_LINE = re.compile(r"^\s*[-*]?\s*FACT-(GATE|KINDS):", re.M)
# Kinds no producer measures any more: a build log written before may still rule on one, and that line is no error.
RETIRED_KINDS = ("discarded",)
DASH = r"(?:—|–|--)"
NOTICED = re.compile(r"^\s*-?\s*NOTICED:\s*(.+?)\s*$")
RULED = re.compile(r"^\s*-?\s*FACT-RULED:\s*(\S+)\s+(.+?)\s+" + DASH + r"\s+([A-Za-z-]+):\s*(.*?)\s*$")
KEPT = re.compile(r"^\s*[-*]?\s*`?FACT-KEPT:`?\s*(\S+)\s+(.+?)\s+" + DASH + r"\s+(.+?)\s*$")
FIXED = re.compile(r"^\s*-?\s*NOTICED-FIXED:\s*(.+?)\s+" + DASH + r"\s+([0-9a-f]{7,40})\b\s*(.*?)\s*$")
# What the review round's script writes for an `OBJECTION-n` section (workflows/phase7-review.js), and its answer by a change.
OBJECTION = re.compile(r"^\s*-?\s*OBJECTION:\s*(%s)\s+" % review_shards.OBJECTION_ID + DASH + r"\s+(\S+)\s+" + DASH + r"\s+(blocking|should-fix)\s+" + DASH + r"\s+(.+?)\s*$")
AMENDED = re.compile(r"^\s*-?\s*OBJECTION-AMENDED:\s*(%s)\s+" % review_shards.OBJECTION_ID + DASH + r"\s+([0-9a-f]{7,40})\b\s*(.*?)\s*$")
# An objection that a `REVIEW-LENS:` line names and that has no `OBJECTION:` line: nobody can read what it says.
LOST = ("filed by `%s`; its `OBJECTION:` line is not in the build log. Append the line the review result holds "
        "(`objections[].line`), or run the pass again. No ruling answers an objection nobody can read")
CATEGORY = re.compile(r"\[cat:\s*[a-z0-9][a-z0-9-]*\s*\]")
# A ledger line of a review round or of the closeout review, and the class its triage gave the request.
TRIAGED = re.compile(r"^\s*-?\s*(?:r\d+ [a-z]+|closeout):\s+((?:CR|DEFECT)-[a-z]+-\d+|CL-\d+)\b(.*)$")
TRIAGE_CLASS = re.compile(r"(?:accepted|retriaged|" + DASH + r")\s+(blocker|follow-up|escalate)\b")
SET_ASIDE = ("the ledger classes it `%s`, and no `NOTICED:` line that the gate holds or lists names it, so nothing tracks it. Log `NOTICED: <path:line> — <kind> — "
             "%s <issue>`, or fix it in this round and log it `retriaged blocker`")
LOCATION = re.compile(r"^`?([^\s`:]+)(?::(\d+)(?:[-–](\d+))?)?`?")
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
NEAR = 3  # a NOTICED line number is of the head it was written on: lines move a little before the gate reads it
ANCHOR = re.compile(r"[\w./@()\[\]-]+\.[A-Za-z0-9]+:\d+")
DECISION = re.compile(r"\bDR-\d+\b")
QUESTION = re.compile(r"\b[\w.-]*Q\d+\b")
TRACKER_KEY = re.compile(r"\b(?!DR-\d|D-\d|W-\d)[A-Z][A-Z0-9]*-\d+\b|https?://\S+")
DEFERRED_ID = re.compile(r"\bD-\d+\b")
DOSSIER_ID = re.compile(r"\bW-\d+\b")
DEFECT = re.compile(r"bug|race|security|supply-chain|data-loss|correctness|regression|leak")
EXCEPTIONS_HEADING = "## Kept exceptions"
ISSUES_HEADING = "## Known issues"

# tag -> (the kinds it is not for, what the reason must name)
TAGS = {
    "not-a-defect": (("contract-drift",), "a `path:line` that shows it"),
    "rule-misfit": (("objection",), "why, in four words or more"),
    "third-party": (("noticed", "contract-drift"), "which code or library, in four words or more"),
    "owner-accepted": (("contract-drift",), "a `DR-<n>` of this dossier or the id of an `OWNER-RULING` line"),
    "follow-up": (("suppression", "swallowed-error", "contract-drift"), "a tracker key, a dossier id, a deferred id or a URL"),
}
MERGED = re.compile(r"^\s*[-*]?\s*MERGE\b", re.M)  # from this line on `dossier_edit.py sync-contract` refuses
SPLIT = re.compile(r"^\s*[-*]?\s*TESTS-SPLIT:", re.M)
HELP = """Answer each OPEN item. Change the code so that the fact is gone, or add one build-log line:
  FACT-RULED: <kind> <key> — <tag>: <reason>
Tags: not-a-defect (name the path:line that shows it) | rule-misfit | third-party | owner-accepted (name the DR-<n> or the OWNER-RULING id) | follow-up (name the tracker key; never for a suppression, a swallowed error, a long function or a defect that this change wrote).
A NOTICED item that this change must fix: run again with `--crs FILE.md --fix-noticed <key>`, and the fix round takes the document.
A fixed NOTICED item closes with: NOTICED-FIXED: <path[:line]> — <commit> <what changed>
(a fix wave that names the dossier logs it; else: --noticed-fixed '<key>' --commit SHA)
An OBJECTION item: amend the contract, write the tests first, change the code, then log OBJECTION-AMENDED: <id> — <commit> <what changed> [cat: <slug>].
Or rule it: not-a-defect (name the path:line that shows the present form is right) | third-party | owner-accepted | follow-up (never for a blocking one).
A SIBLING-NAME item: the same thing: reuse theirs, and until their branch is in, rule it `follow-up` with their dossier id. Different things: rename yours.
A SET-ASIDE item: the triage classed the request `follow-up` or `escalate`. Log the NOTICED line that names its id (--no-fix-now <id> --round N), or fix it in this round.
A CONTRACT-DRIFT item: when the code is right, run `rf_contract_drift.py --root <root> --dossier <dossier> --amend --log <dossier>`; when the contract is right, change the code back. The one tag is rule-misfit."""


# What the fix round is asked for, per measured kind: (the requirement, the change, the rule at stake).
FIX = {
    "suppression": ("Remove the suppression at {where} and fix what the rule reports",
                    "Delete the suppression and change the code so that the rule passes. When the rule cannot fit this code, "
                    "change nothing here and say why in your return: the orchestrator rules it.",
                    "A rule that a change switches off needs a recorded reason (`fact_gate.py`, kind `suppression`)"),
    "value-set": ("Keep the list of values at {where} in one place",
                  "Import the list from the place that already holds it, or move it to a module that both places import, "
                  "and delete the second copy.",
                  "Duplicated knowledge: two places that must change together"),
    "unused-dep": ("Remove the dependency that nothing uses ({key})",
                   "Delete the entry from the manifest and update the lockfile with the repository's install command, "
                   "or use the package where this change needs it.",
                   "A dependency that the code does not use adds attack surface and install time, and no function"),
    "twin": ("Use the existing function in place of the copy at {where}",
             "Call the function that already exists (export it from its module when needed) and delete the copy.",
             "Duplicated knowledge: two places that must change together"),
    "swallowed-error": ("Handle the error that the handler at {where} drops",
                        "Name the error that the handler catches and carry it: return it in the failure value, log it with the "
                        "repository's logger, or throw with it as the `cause`. When the drop is right (a cleanup that must not "
                        "fail, a fallback that the contract names), change nothing and say so in your return with the "
                        "`path:line` that shows it: the orchestrator rules it.",
                        "A failure that leaves no trace: the handler hides the cause from the caller and from the log"),
    "long-function": ("Split the function at {where} into named steps",
                      "Extract the steps of the function into named functions of the same module, each at one level of detail, "
                      "until the body is under the limit. Keep the behaviour and every signature of the contract. When the function "
                      "is one flat list with no steps (a table, one switch over a closed set), change nothing and say so in your "
                      "return: the orchestrator rules it.",
                      "One altitude per function: a body past the limit mixes the steps with their detail (profile `review.function_lines`)"),
    "new-clone": ("Keep the block of code at {where} in one place",
                  "Call the code that already exists, or move the block into a function that both places import, and delete "
                  "the copy. When the two must change apart, change nothing and say so in your return: the orchestrator rules it.",
                  "Duplicated knowledge: two places that must change together"),
    "unused-export": ("Remove the export that nothing reads at {where}",
                      "Drop the `export`, and delete the declaration when its own file does not use it either. When a contract "
                      "member or a later change needs the export, change nothing and say so in your return: the orchestrator "
                      "rules it or keeps it in the dead-export configuration.",
                      "An export with no reader is surface that nobody needs and the dead-export gate refuses"),
}


# A long function that is older than this change: the change takes back what it added, and no more.
GROWN_FIX = ("Take the lines this change added out of the function at {where}",
             "Move what this change added to the function into named functions of the same module, so that the function is no "
             "longer than it was before this change. The older body is not this change's to split.",
             FIX["long-function"][2])
# The same for a `noticed` item that the triage made a blocker (`--fix-noticed`).
NOTICED_FIX = ("Fix the problem the build noticed at {where}",
               "Change the code so that the problem is gone. When the code is right as it is, change nothing and name in "
               "your return the `path:line` that shows it: the orchestrator rules it.",
               "A problem that the build saw in the code it wrote is fixed in the change that wrote it (`fact_gate.py`, kind `noticed`)")
ROUND_IDS = 1000  # round k numbers its requests from (k - 1) * ROUND_IDS + 1


def fix_of(item: dict) -> tuple[str, str, str]:
    """(the requirement, the change, the rule at stake) for ITEM."""
    if item["kind"] == "long-function" and not item.get("new", True):
        return GROWN_FIX
    return FIX.get(item["kind"], NOTICED_FIX)


def open_measured(res: dict) -> list[dict]:
    return sorted((i for i in res["items"] if i["state"] == "open" and i["kind"] in FIX),
                  key=lambda i: (KINDS.index(i["kind"]), i["key"]))


def open_noticed(res: dict) -> list[dict]:
    return [i for i in res["items"] if i["state"] == "open" and i["kind"] == "noticed"]


def noticed_to_fix(res: dict, asked: list[str]) -> tuple[list[str], list[str]]:
    """(the keys of the open or pre-existing `noticed` items that ASKED names, the entries of ASKED that name none).
    `all` names every open one, and no pre-existing one."""
    have = [i["key"] for i in open_noticed(res)]
    prior = [i["key"] for i in res["prior"]]
    want = [squeeze(a) for a in asked]
    named = [k for k in prior if k in want]
    unknown = [a for a in want if a != "all" and a not in have + prior]
    return (have if "all" in want else [k for k in have if k in want]) + named, unknown


def crs_document(res: dict, round_no: int = 1, noticed: tuple | list = ()) -> tuple[str, list[str]]:
    """(the open measured facts, and the open `noticed` items whose key is in NOTICED, as a change-request
    document; their ledger lines). ('', []) when there is none. The measured facts come first, so a later
    run that adds a `noticed` item keeps their numbers."""
    todo = open_measured(res) + [i for i in open_noticed(res) + res["prior"] if i["key"] in noticed]
    if not todo:
        return "", []
    doc = ["# Change requests — facts (round %d)" % round_no, ""]
    ledger = []
    for n, item in enumerate(todo, (round_no - 1) * ROUND_IDS + 1):
        title, required, rule = fix_of(item)
        title = title.format(where=item["where"], key=item["key"])
        where = item["where"]
        siblings = "the fact producers list every place in this change, each as its own request"
        if item["kind"] == "noticed":
            siblings = "the build log, which names this one place"
            if not re.search(r":\d", where):  # `check_crs.py` wants a line; the NOTICED line names the file only
                where += ":1 (the build log names the file, no line)"
        doc += ["## CR-%d: %s" % (n, title),
                "- Location: %s" % where,
                "- Observed: %s" % item["text"],
                "- Required: %s" % required,
                "- Behaviour held fixed: every test of the suite stays green and no contract member changes.",
                "- Rule: %s" % rule,
                "- Severity: blocking",
                "- Siblings: none (searched: %s)" % siblings,
                ""]
        ledger.append("r%d facts: CR-facts-%d %s — %s [cat: fact-%s] — accepted blocker" % (round_no, n, title, item["where"], item["kind"]))
    return "\n".join(doc), ledger


def squeeze(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("`", "")).strip()


def kept_in(report: str) -> dict[tuple[str, str], str]:
    """{(kind, key): reason} of the `FACT-KEPT: <kind> <key> — <reason>` lines of an agent's report: the
    open facts its author left in place and says are right. A claim for the orchestrator to rule, never
    a ruling: only a `FACT-RULED:` line of the build log closes a fact."""
    out: dict[tuple[str, str], str] = {}
    for line in report.splitlines():
        m = KEPT.match(line)
        if m and m.group(1) in KINDS:
            out[(m.group(1), squeeze(m.group(2)))] = m.group(3)
    return out


JOBS = 0  # producer processes at once; 0 is the CPU count, 1 runs them one after another in this process


def stopped(signum: int, _frame: object) -> None:
    """A SIGTERM or SIGHUP unwinds, so that `finally` blocks end the processes and remove the temporary files."""
    raise SystemExit(128 + signum)


def write_whole(path: str, text: str) -> None:
    """Write PATH in one step: a run that is killed, or a second run beside it, never leaves half a file."""
    if os.path.exists(path) and not os.path.isfile(path):  # a pipe or a device: nothing to replace
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return
    target = os.path.realpath(path)
    part = "%s.%d.tmp" % (target, os.getpid())
    try:
        with open(part, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(part, target)
    finally:
        if os.path.exists(part):
            os.remove(part)


def produce(name: str, root: str, base: str, head: str, out: str) -> int:
    """Run one producer in its own process and write its outcome to OUT."""
    signal.signal(signal.SIGTERM, stopped)  # so that subprocess.run ends the git it is waiting for
    mod = importlib.import_module(name)  # outside the try: the parent runs a module that does not import, and fails as it would
    try:
        got = ("items", mod.gated(root, base, head))
    except ValueError as err:
        try:
            pickle.loads(pickle.dumps(err))
        except Exception:
            err = ValueError(str(err))
        got = ("refused", err)
    except Exception as err:
        got = ("failed", (type(err).__name__, str(err)))
    with open(out, "wb") as fh:
        pickle.dump(got, fh)
    return 0


def in_processes(names: list[str], root: str, base: str, head: str, jobs: int) -> dict[str, tuple]:
    """{name: (kind, value, stdout, stderr)} of the producers, at most JOBS processes at once. A producer whose
    process left no outcome is absent: the caller runs it itself. The processes are ended with this one."""
    done: dict[str, tuple] = {}
    waiting, running = list(names), []
    caught = {}
    with tempfile.TemporaryDirectory() as tmp:
        try:
            if threading.current_thread() is threading.main_thread():
                for sig in (signal.SIGTERM, signal.SIGHUP):
                    if signal.getsignal(sig) == signal.SIG_DFL:  # an ignored SIGHUP stays ignored
                        caught[sig] = signal.signal(sig, stopped)
            while waiting or running:
                while waiting and len(running) < jobs:
                    name = waiting.pop(0)
                    out = os.path.join(tmp, name)
                    try:
                        with open(out + ".out", "wb") as stdout, open(out + ".err", "wb") as stderr:
                            running.append((name, out, subprocess.Popen(
                                [sys.executable, os.path.abspath(__file__), "--produce", name, root, base, head, out],
                                stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr)))
                    except OSError:
                        pass
                for entry in [e for e in running if e[2].poll() is not None]:
                    name, out, proc = entry
                    running.remove(entry)
                    if proc.returncode == 0 and os.path.isfile(out):
                        with open(out, "rb") as fh:
                            kind, value = pickle.load(fh)
                        said = []
                        for stream in (".out", ".err"):
                            with open(out + stream, encoding="utf-8", errors="replace") as fh:
                                said.append(fh.read())
                        done[name] = (kind, value, *said)
                if running:
                    time.sleep(0.02)
        finally:
            for _name, _out, proc in running:
                proc.terminate()
            for _name, _out, proc in running:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            for sig, was in caught.items():
                signal.signal(sig, was)
    return done


def measured(root: str, base: str, head: str, producers: tuple = SELF_PRODUCERS) -> tuple[list[dict], list[str]]:
    """(the gated items of every producer, one note per producer that could not measure). The producers only read
    the tree, and only one of them keeps a file between runs, so they run at the same time; their outcomes are
    taken in the order of PRODUCERS."""
    items: list[dict] = []
    notes: list[str] = []
    named = [p for p in producers if isinstance(p, str)]
    jobs = min(JOBS or os.cpu_count() or 1, len(named))
    ran = in_processes(named, root, base, head, jobs) if jobs > 1 else {}
    for name in producers:
        outcome = ran.get(name) if isinstance(name, str) else None
        if outcome is None:
            mod = importlib.import_module(name) if isinstance(name, str) else name
            label = getattr(mod, "__name__", str(name))
            try:
                got = mod.gated(root, base, head)
            except ValueError:
                raise
            except Exception as err:  # a producer that breaks must not open the gate silently
                notes.append(f"{label}: not measured — {type(err).__name__}: {err}")
                continue
        else:
            kind, got, stdout, stderr = outcome
            sys.stdout.write(stdout)
            sys.stderr.write(stderr)
            if kind == "refused":
                raise got
            if kind == "failed":
                notes.append(f"{name}: not measured — {got[0]}: {got[1]}")
                continue
        items += got
    return without_twice(items), notes


HEADER = 5  # a `twin` names the line of the signature, which can sit this far above the first copied line of the body


def without_twice(items: list[dict]) -> list[dict]:
    """A copied block that holds a `twin` or a `value-set` item is that item: one fact is answered once."""
    named = [i["where"].rsplit(":", 1) for i in items if i["kind"] in ("twin", "value-set") and ":" in i["where"]]

    def covered(item: dict) -> bool:
        return all(any(path == item["path"] and a - HEADER <= int(n) <= b for path, n in named) for a, b in item["spans"])

    return [i for i in items if i["kind"] != "new-clone" or not covered(i)]


def hunk_lines(root: str, base: str, head: str) -> dict[str, set[int]]:
    """Per path, the lines of HEAD that a hunk of BASE..HEAD covers. A hunk that only removes lines covers the two
    lines around the removal."""
    out: dict[str, set[int]] = defaultdict(set)
    cur = None
    for line in rs.git(root, "diff", "-U0", *rs.PLAIN_DIFF, "--diff-filter=d", f"{base}..{head}").splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
        elif cur:
            m = HUNK.match(line)
            if m:
                start, count = int(m.group(1)), int(m.group(2) or 1)
                out[cur].update(range(start, start + count) if count else (start, start + 1))
    return out


def written_lines(root: str, base: str, head: str) -> dict[str, set[int]]:
    """`hunk_lines`, joined over BASE..C for every commit C of the range. A `NOTICED:` line number is of the head it
    was written on: the hunks of that commit still hold it after a later commit moved the line."""
    out: dict[str, set[int]] = defaultdict(set)
    for sha in {head, *rs.git(root, "rev-list", "--ancestry-path", f"{base}..{head}").split()}:
        for path, lines in hunk_lines(root, base, sha).items():
            out[path] |= lines
    return out


def wrote(span: tuple[int, int] | None, added: set[int] | None, is_new: bool) -> bool:
    """True when the change wrote the place: a new file, no line number to check, or an added line within NEAR of SPAN."""
    if is_new or span is None or added is None:
        return True
    return any(span[0] - NEAR <= n <= span[1] + NEAR for n in added)


PIPELINE_PATH = re.compile(r"^(\.discovery|\.agent-staging)(/|$)")
FILE_NAME = re.compile(r"/|\.[A-Za-z][A-Za-z0-9]{0,7}(?=$|[\s,;:)`'\"])")
LINE_ANCHOR = re.compile(r"#L(\d+)(?:-L?(\d+))?")
NO_FILE = ("the path names no file of this repository, so nobody can tell whether this change wrote the place. Log the problem "
           "again with the right `path:line`, then rule this line `not-a-defect: <the right path:line>` — ")


def repo_path(root: str, path: str) -> str | None:
    """PATH as git names it in the repository of ROOT, "" for the directory of a worktree, None when it leaves the
    repository. An absolute or `../` path into any worktree counts, a removed package worktree (`<main>-...`) too."""
    if path.startswith("~"):
        return None
    norm = os.path.normpath(path)
    if not os.path.isabs(norm) and norm != ".." and not norm.startswith("../"):
        return norm
    full = os.path.realpath(os.path.join(os.path.realpath(root), norm))
    listed = rs.git(root, "worktree", "list", "--porcelain").splitlines()
    trees = [os.path.realpath(l[len("worktree "):]) for l in listed if l.startswith("worktree ")]
    for tree in sorted(trees, key=len, reverse=True):   # a worktree inside the main checkout wins over it
        if full == tree or full.startswith(tree + os.sep):
            return full[len(tree) + 1:]
    import repo_profile
    main = repo_profile.main_checkout(root)
    if full.startswith(main + "-"):
        return full[len(main) + 1:].partition(os.sep)[2]
    return None


def place_of(root: str, named: str, files: frozenset) -> tuple[str, bool] | None:
    """(the repository path that NAMED means, whether it is one of FILES), or None for a pipeline note."""
    path = repo_path(root, named)
    if not path or PIPELINE_PATH.match(path):
        return None
    if path in files:
        return path, True
    ends = [f for f in files if f.endswith("/" + path)]
    if len(ends) == 1:
        return ends[0], True
    return (path, False) if FILE_NAME.search(named) else None


def noticed_items(log: str, changed: set[str], added: dict[str, set[int]] | None = None, new_files: set[str] | None = None,
                  root: str = "", files: frozenset = frozenset()) -> tuple[list[dict], list[dict], list[dict]]:
    """(the NOTICED items the change holds, those in other files, the pipeline notes). A line without
    `<location> — <kind> — <issue>` is no item: it has no place to check. ADDED (the changed line numbers
    per path, `written_lines`) and NEW_FILES tell whether the change wrote the place (`written_here`); without them
    it did. ROOT and FILES (every path of the head, and those the change deleted) place each key (`place_of`);
    without ROOT a path is taken as written."""
    own: list[dict] = []
    outside: list[dict] = []
    remarks: list[dict] = []
    seen: set[str] = set()
    for line in log.splitlines():
        m = NOTICED.match(line)
        if not m or m.group(1).lower().startswith("none"):
            continue
        parts = re.split(r"\s+" + DASH + r"\s+", m.group(1), maxsplit=2)
        if len(parts) != 3:
            continue
        where = LINE_ANCHOR.sub(lambda a: ":" + "-".join(filter(None, a.groups())), parts[0].replace("\\", "/"))
        loc = LOCATION.match(where)
        if not loc or "/" not in loc.group(1) and "." not in loc.group(1):
            continue
        key = noticed_key(parts[0])
        if key in seen:
            continue
        seen.add(key)
        named = loc.group(1)
        span = (int(loc.group(2)), int(loc.group(3) or loc.group(2))) if loc.group(2) else None
        item = {"kind": "noticed", "key": key, "where": key, "path": named, "issue_kind": squeeze(parts[1]).lower(), "text": "%s — %s" % (squeeze(parts[1]), squeeze(parts[2]))}
        known = True
        if root:
            # A list of paths names no single file, whichever of them comes first.
            placed = place_of(root, where if "," in where else named, files)
            if placed is None:
                remarks.append(item)
                continue
            path, known = placed
            item["path"] = path
            if known and path != named:
                item["where"] = path + (":" + "-".join(filter(None, loc.group(2, 3))) if loc.group(2) else "")
        if not known:
            own.append(dict(item, text=NO_FILE + item["text"], written_here=True))
            continue
        path = item["path"]
        item["written_here"] = wrote(span, None if added is None else added.get(path, set()), new_files is None or path in new_files)
        (own if path in changed else outside).append(item)
    return own, outside, remarks


def noticed_key(location: str) -> str:
    """The key of a `NOTICED:` line: its location, without a remark in parentheses."""
    return squeeze(location.split(" (")[0])


def objection_items(log: str) -> list[dict]:
    """The OBJECTION items of the build LOG, one per id: a reviewer's finding whose fix moves a contract member, a
    behaviour or a test. The review round's script writes the line, so the item exists whether or not anybody rules it.
    An id that a `REVIEW-LENS:` line names and no `OBJECTION:` line holds is an item too, marked `lost`."""
    out: list[dict] = []
    seen: set[str] = set()
    for line in log.splitlines():
        m = OBJECTION.match(line)
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        claim = re.sub(r"\s*\(r\d+ [^()]*\)$", "", squeeze(m.group(4)))   # the pass that filed it, which the script appends
        out.append({"kind": "objection", "key": m.group(1), "where": m.group(2).strip("`"), "severity": m.group(3),
                    "text": "%s — %s" % (m.group(3), claim)})
    for oid, filed_by in review_shards.filed_objections(log):
        if oid not in seen:
            seen.add(oid)
            out.append({"kind": "objection", "key": oid, "where": "no-location", "severity": "blocking", "lost": True,
                        "text": LOST % filed_by})
    return out


def set_aside_items(log: str, tracked: set[str]) -> list[dict]:
    """The change requests whose newest ledger line classes them `follow-up` or `escalate` and that no `NOTICED:`
    line of a held or listed item (its key in TRACKED) names. The triage decided that this round does not fix them, and the `NOTICED:` line is what the gate
    holds and what the PR description lists: without it the request is tracked by nobody."""
    newest: dict[str, tuple[str, str]] = {}
    for line in log.splitlines():
        m = TRIAGED.match(line)
        classes = TRIAGE_CLASS.findall(m.group(2)) if m else []
        if classes:
            place = ANCHOR.search(m.group(2))
            newest[m.group(1)] = (classes[-1], place.group(0) if place else newest.get(m.group(1), ("", "no-location"))[1])
    noted = "\n".join(m.group(1) for m in map(NOTICED.match, log.splitlines())
                      if m and noticed_key(re.split(r"\s+" + DASH + r"\s+", m.group(1))[0]) in tracked)
    return [{"kind": "set-aside", "key": cr, "where": where, "lost": True, "text": SET_ASIDE % (triage, cr)}
            for cr, (triage, where) in newest.items()
            if triage != "blocker" and not re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(cr), noted)]


def contract_items(root: str, dossier_text: str, log: str) -> tuple[list[dict], list[str]]:
    """(the contract members whose signature the code does not carry, a note when the comparison could not run).
    None before the merge: until then `dossier_edit.py sync-contract` keeps the two equal."""
    if not MERGED.search(log):
        return [], []
    try:
        import rf_contract_drift
        held = rf_contract_drift.gated(root, dossier_text)
    except Exception as err:  # a comparison that breaks must not open the gate silently
        return [], ["rf_contract_drift: not measured — %s: %s" % (type(err).__name__, err)]
    split = bool(SPLIT.search(log))
    return [i for i in held if not (split and i["no_file"] and rs.TEST_PATH.search(i["path"]))], []


def older_run(log: str) -> bool:
    """True when the build log's first gate line was written by a version that did not know `KINDS_LINE`."""
    m = GATE_LINE.search(log)
    return bool(m) and m.group(1) == "GATE"


def known_rows(res: dict) -> list[str]:
    """The open measured facts, one row each: what the context map tells every pass not to report."""
    measured_kinds = KINDS[:KINDS.index("noticed")]
    return ["%s  %s  %s" % (i["kind"], i["where"], i["text"][:200]) for i in res["items"]
            if i["state"] == "open" and i["kind"] in measured_kinds]


# ------------------------------------------------------------------------------------- known-items.md
# What the run already raised, for the owner's review: `remove_worktree.py --keep-reviews` writes it beside the
# kept review documents. One row per item, from the build log, the review documents and the open measured facts.

ITEM_ID = re.compile(r"\b((?:CR|DEFECT)-[a-z]+-\d+|CL-\d+)\b")
ITEM_LINE = re.compile(r"^\s*-?\s*(?:r\d+(?: [a-z]+)?|closeout):\s+((?:CR|DEFECT)-[a-z]+-\d+|CL-\d+)\b\s*(.*)$")
SHA = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b")
DOC_SECTION = re.compile(r"^## ((?:CR|DEFECT)-[\w-]*\d)(?: follow-up)?:\s*(.*?)\s*$")
DOC_PLACE = re.compile(r"^\s*-\s*Location:\s*`?([^\s`]+)")


def _same_place(a: str, b: str) -> bool:
    one, two = LOCATION.match(a or ""), LOCATION.match(b or "")
    if not one or not two or one.group(1) != two.group(1):
        return False
    if not one.group(2) or not two.group(2):
        return not one.group(2) and not two.group(2)
    return abs(int(one.group(2)) - int(two.group(2))) <= NEAR


NOTICED_ID = re.compile(r"(?:CR|DEFECT)-[a-z]+-\d+")


def noticed_targets(log: str, target: str) -> list[str]:
    """The keys of the `NOTICED:` lines that TARGET names: a ledger id the line holds, or a location (the key itself,
    else the one place near it). [] when none does, several when the location is near more than one."""
    own, outside, _ = noticed_items(log, set())
    items = own + outside
    if NOTICED_ID.fullmatch(target):
        return [i["key"] for i in items if re.search(r"\b%s\b" % re.escape(target), i["text"])]
    want = noticed_key(target)
    exact = [i["key"] for i in items if want in (i["key"], i["where"])]
    return exact or [i["key"] for i in items if _same_place(i["key"], want)]


def fixed_line(root: str, key: str, sha: str) -> str:
    """The `NOTICED-FIXED:` line of KEY and the commit SHA, in the words of its subject."""
    short, _, subject = rs.git(root, "log", "-1", "--format=%h%x09%s", "--abbrev=10", sha).strip().partition("\t")
    return "NOTICED-FIXED: %s — %s %s" % (key, short, subject)


def fixed_by_commits(root: str, base: str, log: str, targets: list[str]) -> tuple[list[str], list[str]]:
    """For a fix wave whose return is verified: (the `NOTICED-FIXED:` lines of the TARGETS locations, the targets left
    without one). The commit of a line is the newest of BASE..HEAD that changes the file of the place."""
    lines: list[str] = []
    left: list[str] = []
    for target in targets:
        keys = noticed_targets(log, target)
        loc = LOCATION.match(keys[0]) if len(keys) == 1 else None
        path = loc.group(1) if loc else ""
        sha = rs.git(root, "log", "-1", "--format=%H", base + "..HEAD", "--", path, ":(glob)**/" + path).strip() if path else ""
        if sha:
            lines.append(fixed_line(root, keys[0], sha))
        else:
            left.append(target)
    return lines, left


def record_fixed(args, log: str) -> int:
    """`--noticed-fixed TARGET --commit SHA`."""
    root = os.path.abspath(args.root)
    with open(args.dossier, encoding="utf-8") as fh:
        base = args.base or dossier_edit.baseline_of(fh.read())
    if not base:
        print("fact_gate: the dossier has no baseline_commit: give --base", file=sys.stderr)
        return 2
    base = rs.change_base(root, base, args.head, log)
    found = subprocess.run(["git", "-C", root, "rev-parse", "--verify", "--quiet", args.commit + "^{commit}"],
                           capture_output=True, text=True).stdout.strip()
    if not found or not in_change(root, base, args.head, found):
        print("fact_gate: the commit %s is not in this change" % args.commit, file=sys.stderr)
        return 2
    lines = []
    for target in args.noticed_fixed:
        if args.doc and re.fullmatch(r"(?:CR|DEFECT)-\d+", target):
            import check_crs
            with open(args.doc, encoding="utf-8") as fh:
                text = fh.read()
            places = [check_crs.fields(text[a:b]).get("Location", "") for sid, a, b in check_crs.sections(text) if sid == target]
            target = places[0].replace("`", "").split()[0].rstrip(",;") if places and places[0].strip() else target
        keys = noticed_targets(log, target)
        if not keys or (not NOTICED_ID.fullmatch(target) and len(keys) > 1):
            own, outside, _ = noticed_items(log, set())
            print("fact_gate: %s names %s `NOTICED:` line. The keys: %s"
                  % (target, "more than one" if keys else "no", ", ".join(i["key"] for i in own + outside) or "none"), file=sys.stderr)
            return 2
        lines += [fixed_line(root, key, found) for key in keys]
    print("\n".join(lines))
    status = dossier_edit.log_or_say(args.dossier, lines)
    print(status)
    return 2 if "not written" in status else 0


def record_no_fix(args, log: str) -> int:
    """`--no-fix-now ID`: the `NOTICED:` line of a change request ruled follow-up or escalate, from its kept document."""
    import check_crs
    reviews = args.reviews or os.path.join(os.path.abspath(args.root), ".agent-staging", "reviews")
    lines = []
    noted = "\n".join(m.group(1) for m in map(NOTICED.match, log.splitlines()) if m)
    for ident in args.no_fix_now:
        if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(ident), noted):
            print("already noted: %s" % ident)
            continue
        try:
            _path, body, sid = check_crs.kept_section(reviews, args.round, ident)
        except (OSError, ValueError) as err:
            print("fact_gate: %s" % err, file=sys.stderr)
            return 2
        place = check_crs.fields(body).get("Location", "").replace("`", "").split()
        claim = squeeze(body.split("\n", 1)[0].partition(sid + ":")[2])[:300]
        if not place or not claim:
            print("fact_gate: the section of %s states no Location or no requirement" % ident, file=sys.stderr)
            return 2
        cats = [m.group(1) for line in log.splitlines() if re.search(r"\b%s\b" % re.escape(ident), line)
                for m in [re.search(r"\[cat:\s*([a-z0-9][a-z0-9-]*)\s*\]", line)] if m]
        kind = args.kind or (cats[-1] if cats else "bug")   # `bug` is the strict side: see ruling_problem
        lines.append("NOTICED: %s — %s — %s %s" % (place[0].rstrip(",;"), kind, ident, claim))
    if not lines:
        return 0
    print("\n".join(lines))
    status = dossier_edit.log_or_say(args.dossier, lines)
    print(status)
    return 2 if "not written" in status else 0


def _ledger_items(log: str, fix_commit) -> list[dict]:
    rows: dict[str, dict] = {}
    for line in log.splitlines():
        m = ITEM_LINE.match(line)
        if not m:
            continue
        ident, rest = m.group(1), m.group(2)
        row = rows.setdefault(ident, {"id": ident, "kind": "change request", "place": "", "text": "", "state": "open"})
        place = ANCHOR.search(rest)
        head = re.split(r"\s+" + DASH + r"\s+", rest, maxsplit=1)
        if place and not row["place"]:
            row["place"], row["text"] = place.group(0), head[0]
        row["text"] = row["text"] or rest
        fixed = re.search(r"(?<!not )\b(?:resolved|fixed)\b(.*)$", rest)
        if re.search(r"\bnot resolved\b", rest):
            row["state"] = "open"
        elif re.search(r"\b(?:demoted|not proven|rejected)\b", rest):
            row["state"] = "dropped"
        elif fixed and not place:
            sha = SHA.search(fixed.group(1))
            found = sha.group(0) if sha else fix_commit(ident)
            row["state"] = "fixed " + (found or "(no commit logged)")
    return list(rows.values())


def known_items(log: str, documents: list[tuple[str, str]], measured_rows: list[str], fix_commit=lambda ident: None) -> str:
    """The Markdown of `known-items.md`. DOCUMENTS are (name, text) of the kept review documents, MEASURED_ROWS
    the open measured facts (`known_rows`), FIX_COMMIT gives the commit whose message names an id, or None."""
    rows = _ledger_items(log, fix_commit)
    ruled = [(m.group(1), squeeze(m.group(2)), "ruled: %s — %s" % (m.group(3), m.group(4)))
             for m in (RULED.match(line) for line in log.splitlines()) if m]
    fixes = [(squeeze(m.group(1).split(" (")[0]), m.group(2))
             for m in (FIXED.match(line) for line in log.splitlines()) if m]

    def answered(kind: str, key: str) -> str:
        for k, other, state in ruled:
            if k == kind and (other == key or _same_place(other, key)):
                return state
        return "open"

    own, outside, _notes = noticed_items(log, set())
    for n, item in enumerate(own + outside, 1):
        state = next(("fixed " + sha for where, sha in fixes if where == item["key"] or _same_place(where, item["key"])),
                     None) or answered("noticed", item["key"])
        named = [r for r in rows if re.search(r"\b%s\b" % re.escape(r["id"]), item["text"])]
        for row in named:  # a follow-up request is tracked by its NOTICED line: one item, its state
            if row["state"] == "open":
                row["state"] = state
        if not named:
            rows.append({"id": "N-%d" % n, "kind": "noticed issue", "place": item["key"], "text": item["text"], "state": state})
    amended = {m.group(1): m.group(2) for m in (AMENDED.match(line) for line in log.splitlines()) if m}
    for m in (OBJECTION.match(line) for line in log.splitlines()):
        if m and not any(r["id"] == m.group(1) for r in rows):
            state = "fixed " + amended[m.group(1)] if m.group(1) in amended else answered("objection", m.group(1))
            rows.append({"id": m.group(1), "kind": "objection", "place": m.group(2), "text": m.group(4), "state": state})
    measured_kinds = KINDS[:KINDS.index("noticed")]
    facts = [(k, key, state) for k, key, state in ruled if k in measured_kinds]
    facts += [(p[0], p[1], "open") for p in (row.split("  ", 2) for row in measured_rows)
              if len(p) == 3 and answered(p[0], p[1]) == "open"]
    for n, (kind, key, state) in enumerate(facts, 1):
        text = next((r.split("  ", 2)[2] for r in measured_rows if r.startswith("%s  %s  " % (kind, key))), kind)
        rows.append({"id": "F-%d" % n, "kind": "measured fact", "place": key, "text": "%s: %s" % (kind, text), "state": state})
    for name, text in documents:
        section = None
        for line in text.splitlines():
            head, place = DOC_SECTION.match(line), DOC_PLACE.match(line)
            if line.startswith("## "):
                section = head
            if section and place:
                where = place.group(1).rstrip(",;")
                if not any(_same_place(r["place"], where) or r["id"] == section.group(1) for r in rows):
                    rows.append({"id": "%s#%s" % (name, section.group(1)), "kind": "change request", "place": where,
                                 "text": section.group(2), "state": "open"})
                section = None

    def cell(value: str) -> str:
        return squeeze(value).replace("|", "\\|")[:200]

    out = ["# Known items: what this run already raised", "", "| id | kind | place | what it says | state |",
           "|---|---|---|---|---|"]
    out += ["| %s |" % " | ".join(cell(r[k]) for k in ("id", "kind", "place", "text", "state")) for r in rows]
    return "\n".join(out) + "\n"


def write_known_items(dossier: str, tree: str, folder: str) -> str:
    """Write FOLDER/known-items.md for the run of the worktree TREE; its path. FOLDER holds the review documents."""
    with open(dossier, encoding="utf-8") as fh:
        log = dossier_edit.build_log_text(dossier_edit.split_front_matter(fh.read())[1])
    documents = []
    for base, _dirs, names in sorted(os.walk(folder)):
        for name in sorted(names):
            if name.endswith(".md") and name != "known-items.md":
                with open(os.path.join(base, name), encoding="utf-8", errors="replace") as fh:
                    documents.append((name[:-3], fh.read()))
    cache = known_file(tree, dossier)
    measured_rows: list[str] = []
    if os.path.isfile(cache):
        with open(cache, encoding="utf-8") as fh:
            measured_rows = json.load(fh)["rows"]

    def fix_commit(ident: str) -> str | None:
        p = subprocess.run(["git", "-C", tree, "log", "-n", "1", "--format=%h", "-E", "--grep", ident + "([^0-9]|$)"],
                           capture_output=True, text=True)
        return p.stdout.strip() or None

    path = os.path.join(folder, "known-items.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(known_items(log, documents, measured_rows, fix_commit))
    return path


def known_file(root: str, dossier: str) -> str:
    m = re.match(r"[A-Za-z]+-\d+", os.path.basename(dossier))
    return os.path.join(root, ".agent-staging", "review-context", (m.group(0) if m else "change") + ".known.json")


def save_known(root: str, dossier: str, head: str, res: dict) -> None:
    """Keep the rows of this run for `review_context.py`, under the commit they were measured on. Only in a
    repository that has `.agent-staging`: elsewhere the file would be one more file of the tree."""
    if not os.path.isdir(os.path.join(root, ".agent-staging")):
        return
    path = known_file(root, dossier)
    try:
        sha = rs.git(root, "rev-parse", head).strip()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_whole(path, json.dumps({"head": sha, "rows": known_rows(res)}))
    except (OSError, ValueError):
        pass  # a cache: without it the context map measures again


def sibling_items(root: str, base: str, head: str, dossier_text: str) -> tuple[list[dict], list[str]]:
    """(the new exports that a sibling dossier's branch adds too, a note when the comparison could not run)."""
    try:
        import rf_exports
        return rf_exports.siblings(root, base, head, dossier_text), []
    except Exception as err:  # a comparison that breaks must not open the gate silently
        return [], ["rf_exports: siblings not measured — %s: %s" % (type(err).__name__, err)]


def in_change(root: str, base: str, head: str, sha: str) -> bool:
    def ancestor(a: str, b: str) -> bool:
        return subprocess.run(["git", "-C", root, "merge-base", "--is-ancestor", a, b], capture_output=True).returncode == 0
    return ancestor(sha, head) and not ancestor(sha, base)


def tracking(root: str, dossier_id: str) -> dict:
    """What a `follow-up` may name besides a tracker key: {deferred, dossiers}. `deferred` is the ids of this
    dossier's deferred items that are not `wontfix`, or None when the profile turns the deferred report off.
    `dossiers` is the ids of the repository's dossiers. Both are read from ROOT and from its main checkout."""
    import glob
    import repo_profile
    homes = list(dict.fromkeys([os.path.realpath(root), repo_profile.main_checkout(root)]))
    try:
        on = bool(repo_profile.load(root)["features"]["deferred"])
    except Exception:  # a profile that does not load stops the session elsewhere
        on = True
    deferred: set[str] | None = set() if on else None
    dossiers: set[str] = set()
    for home in homes:
        for name in glob.glob(os.path.join(home, ".discovery", "dossiers", "W-*.md")):
            dossiers.update(DOSSIER_ID.findall(os.path.basename(name))[:1])
        if deferred is None or not dossier_id:
            continue
        try:
            with open(os.path.join(home, ".discovery", "deferred", dossier_id + ".yaml"), encoding="utf-8") as fh:
                rows = json.load(fh).get("items", [])
        except (OSError, ValueError, AttributeError):
            continue
        deferred.update(str(r.get("id")) for r in rows if isinstance(r, dict) and r.get("state") != "wontfix")
    return {"deferred": deferred, "dossiers": dossiers}


def follow_up_problem(reason: str, tracks: dict | None) -> str:
    """Why REASON names nothing that tracks the item, or "". TRACKS None checks the form only."""
    if TRACKER_KEY.search(reason):
        return ""
    deferred, dossiers = DEFERRED_ID.findall(reason), DOSSIER_ID.findall(reason)
    if not deferred and not dossiers:
        return "the reason must name %s" % TAGS["follow-up"][1]
    if tracks is None or any(d in tracks["dossiers"] for d in dossiers):
        return ""
    if deferred and tracks["deferred"] is None:
        return ("the repository profile turns the deferred report off (`features.deferred: false`), so %s tracks nothing: "
                "name a tracker key or a URL" % deferred[0])
    if any(d in tracks["deferred"] for d in deferred):
        return ""
    if deferred:
        return ("%s is not an open item of this dossier's deferred record: `build_records.py deferred add` writes the "
                "item and prints its id" % deferred[0])
    return "%s is not a dossier of this repository" % dossiers[0]


def ruling_problem(item: dict, tag: str, reason: str, dossier: str, log: str, tracks: dict | None = None) -> str:
    """Why this ruling does not answer the item, or "". TRACKS (`tracking`) lets a `follow-up` id be checked."""
    if tag not in TAGS:
        return "the tag `%s` is not one of %s" % (tag, ", ".join(TAGS))
    not_for, needs = TAGS[tag]
    kind = item["kind"]
    if kind in not_for:
        return "the tag `%s` is not for a %s item" % (tag, kind)
    if tag == "rule-misfit" and kind == "noticed" and DEFECT.search(item.get("issue_kind", "")) and item.get("written_here", True):
        return "a %s on lines this change wrote is fixed here, shown to be no defect (`not-a-defect`), or accepted by the owner: `rule-misfit` does not close it" % item["issue_kind"]
    if tag == "follow-up" and kind == "long-function" and item.get("new", True):
        return "a function that this change wrote is split here, or kept with a reason: `follow-up` does not close it"
    if tag == "follow-up" and kind == "objection" and item.get("severity") == "blocking":
        return "a blocking objection is amended here, shown wrong (`not-a-defect`), or accepted by the owner: `follow-up` does not close it"
    if tag == "follow-up" and kind == "noticed" and DEFECT.search(item.get("issue_kind", "")) and item.get("written_here", True):
        return "a %s on lines this change wrote is fixed here, shown to be no defect, or accepted by the owner: `follow-up` does not close it" % item["issue_kind"]
    if len(reason.split()) < 4:
        return "the reason is shorter than four words"
    ok = True
    if tag == "not-a-defect":
        ok = bool(ANCHOR.search(reason))
    elif tag == "owner-accepted":
        elsewhere = "\n".join(l for l in dossier.splitlines() if "FACT-RULED:" not in l)
        rulings = "\n".join(l for l in log.splitlines() if "OWNER-RULING" in l)
        ok = any(re.search(r"\b%s\b" % re.escape(d), elsewhere) for d in DECISION.findall(reason)) or any(q in rulings for q in QUESTION.findall(reason))
    elif tag == "follow-up":
        return follow_up_problem(reason, tracks)
    return "" if ok else "the reason must name %s" % needs


def judge(root: str, base: str, head: str, dossier_text: str, producers: tuple = PRODUCERS, tracks: dict | None = None) -> dict:
    """{items, prior, outside, remarks, bad, notes}: every item with its `state` (`open`, `ruled`, `fixed`) and `answer`.
    TRACKS replaces what `tracking` reads from the repository (the selftest passes it)."""
    fm, body = dossier_edit.split_front_matter(dossier_text)
    log = dossier_edit.build_log_text(body)
    if tracks is None:
        ids = [m.group(1) for m in (re.match(r"id:\s*[\"']?(W-\d+)", line) for line in fm) if m]
        tracks = tracking(root, ids[0] if ids else "")
    # A mid-run sync, or a target that moved, must not put other people's code on this change.
    given, base = base, rs.change_base(root, base, head, log)
    paths = rs.added_lines(root, base, head)[0]
    new_files = {p for p in rs.git(root, "diff", "--name-only", "--diff-filter=A", f"{base}..{head}").splitlines() if p}
    deleted = {p for p in rs.git(root, "diff", "--name-only", "--no-renames", "--diff-filter=D", f"{base}..{head}").splitlines() if p}
    files = frozenset(rs.git(root, "ls-tree", "-r", "--name-only", head).splitlines()) | deleted
    if older_run(log):
        producers = tuple(p for p in producers if p not in LATE_PRODUCERS)
    # before the merge of a tests split: afterwards the readers that are tests are on the other branch
    split = bool(SPLIT.search(log))
    items, notes = measured(root, base, head, producers)
    if split:
        items = [i for i in items if i["kind"] != "unused-export"]
    if base != given:
        notes.append("base: measured from %s, the sync commit or merge base, not from %s" % (base[:12], given[:24]))
    own, outside, remarks = noticed_items(log, set(paths) | deleted, written_lines(root, base, head), new_files | deleted, root, files)
    drifted, drift_notes = contract_items(root, dossier_text, log)
    same_names, sibling_notes = sibling_items(root, base, head, dossier_text) if "rf_exports" in producers else ([], [])
    items += own + objection_items(log) + set_aside_items(log, {i["key"] for i in own + outside}) + drifted + same_names
    notes += drift_notes + sibling_notes
    rulings: dict[tuple[str, str], tuple[str, str, str]] = {}
    # A change that answers an item, per kind: `NOTICED-FIXED` for a noticed item, `OBJECTION-AMENDED` for an objection.
    fixes: dict[tuple[str, str], tuple[str, str, str]] = {}
    for line in log.splitlines():
        m = RULED.match(line)
        if m:
            rulings[(m.group(1).lower(), squeeze(m.group(2)))] = (m.group(3).lower(), m.group(4), line.strip().lstrip("- "))
            continue
        for kind, pattern in (("noticed", FIXED), ("objection", AMENDED)):
            m = pattern.match(line)
            if m:
                fixes[(kind, squeeze(m.group(1)))] = (m.group(2), m.group(3), line.strip().lstrip("- "))
    bad: list[str] = []
    used: set[tuple[str, str]] = set()
    for item in items:
        item["state"], item["answer"] = "open", ""
        key = (item["kind"], squeeze(item["key"]))
        if item.get("lost"):
            if key in rulings:
                used.add(key)
                why = ("no `NOTICED:` line that the gate holds or lists names %s: log that line, and rule on the place it names" if item["kind"] == "set-aside"
                       else "the `OBJECTION:` line of %s is not in the build log: nobody can read what the ruling answers") % item["key"]
                bad.append("%s  (%s)" % (rulings[key][2], why))
            continue
        if key in fixes:
            sha, what, line = fixes[key]
            if not in_change(root, base, head, sha):
                bad.append("%s  (the commit %s is not in this change)" % (line, sha[:10]))
            elif item["kind"] == "objection" and not CATEGORY.search(what):
                # The answered objection is a finding of this run: Phase 8c counts its kind (`review_categories.py`).
                bad.append("%s  (name the kind of finding: end the line with `[cat: <slug>]`, a family of `review_categories.py families` or a new slug)" % line)
            else:
                item["state"], item["answer"] = "fixed", ("%s %s" % (sha[:10], what)).strip()
                continue
        if key in rulings:
            used.add(key)
            tag, reason, line = rulings[key]
            why = ruling_problem(item, tag, reason, dossier_text, log, tracks)
            if why:
                bad.append("%s  (%s)" % (line, why))
            else:
                item["state"], item["answer"], item["tag"] = "ruled", "%s: %s" % (tag, reason), tag
    # A place on lines this change did not write, which the build log does not answer, is older than the change.
    prior = [i for i in items if i["kind"] == "noticed" and not i["written_here"]
             and not any((i["kind"], squeeze(i["key"])) in answers for answers in (rulings, fixes))]
    items = [i for i in items if i not in prior]
    held_older = {squeeze(i["key"]): i for i in items if i["kind"] == "noticed" and not i["written_here"] and i["state"] == "open"}
    for n, line in enumerate(bad):
        for key, item in held_older.items():
            answer = rulings.get((item["kind"], key)) or fixes.get((item["kind"], key))
            if answer and line.startswith(answer[2]):
                bad[n] = line + "  (the item is older than this change, and an answer that is not valid holds it open: correct the line or delete it)"
    for key, (_tag, _reason, line) in rulings.items():
        if key not in used and key[0] not in KINDS + RETIRED_KINDS:
            bad.append("%s  (`%s` is not a kind: %s)" % (line, key[0], ", ".join(KINDS)))
    return {"items": items, "prior": prior, "outside": outside, "remarks": remarks, "bad": bad, "notes": notes}


def render(res: dict) -> tuple[list[str], str]:
    order = {"open": 0, "ruled": 1, "fixed": 2}
    lines = []
    for i in sorted(res["items"], key=lambda i: (order[i["state"]], KINDS.index(i["kind"]), i["key"])):
        if i["state"] != "open":
            tail = i["answer"]
        elif i["kind"] == "noticed":
            tail = i["text"]
        else:
            tail = "%s  %s" % (i["where"], i["text"])
        lines.append("%-6s %-12s %s  — %s" % (i["state"].upper(), i["kind"], i["key"], tail))
    lines += ["PRIOR  %-12s %s  — %s  (pre-existing: no hunk of this change meets the line)" % (i["kind"], i["key"], i["text"]) for i in res["prior"]]
    lines += ["INFO   %-12s %s  — pipeline note, not a product-code location: %s" % (i["kind"], i["key"], i["text"]) for i in res["remarks"]]
    lines += ["BAD    " + b for b in res["bad"]]
    lines += ["NOTE   " + n for n in res["notes"]]
    n_open = sum(1 for i in res["items"] if i["state"] == "open")
    if not res["items"] and not res["bad"]:
        return lines, "FACT-GATE: no item needs an answer"
    summary = "FACT-GATE: %d items, %d answered, %d open" % (len(res["items"]), len(res["items"]) - n_open, n_open)
    if res["bad"]:
        summary += ", %d rulings not valid" % len(res["bad"])
    return lines, summary


def branch_start(root: str) -> str:
    """The commit the current branch of ROOT started from: the oldest entry of its reflog. Raises ValueError."""
    branch = rs.git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    shas = [l for l in rs.git(root, "reflog", "show", "--format=%H", branch).splitlines() if l] if branch != "HEAD" else []
    if not shas:
        raise ValueError("no reflog tells where this branch started: give --base <sha>")
    return shas[-1]


# What `--self` adds for an implementer, which works in one package.
SELF_MORE = {"new-clone": " When the other place is in a file your package does not own and calling it needs a change there, do not "
                          "edit that file and do not move the copy elsewhere: keep what you have and report "
                          "`FACT-KEPT: new-clone <key> — <path:line of the existing code>`. The orchestrator rules it."}


def self_check(root: str, base: str, head: str = "HEAD", producers: tuple = SELF_PRODUCERS) -> tuple[list[str], int]:
    """(the lines for the agent that wrote the code, the count of open measured facts): no dossier, no ruling."""
    items, notes = measured(root, base, head, producers)
    lines = []
    for i in sorted(items, key=lambda i: (KINDS.index(i["kind"]), i["key"])):
        lines += ["OPEN   %-12s %s  — %s  %s" % (i["kind"], i["key"], i["where"], i["text"]), "       fix: " + fix_of(i)[1] + SELF_MORE.get(i["kind"], "")]
    lines += ["NOTE   " + n for n in notes]
    lines.append("FACT-SELF: %d open on the lines this branch wrote. Fix each one and commit. For code that is right as it is, "
                 "put `FACT-KEPT: <kind> <key> — <path:line that shows why>` in your report." % len(items) if items else "FACT-SELF: none")
    return lines, len(items)


def is_open(res: dict) -> bool:
    return bool(res["bad"]) or any(i["state"] == "open" for i in res["items"])


def pr_section(res: dict) -> str:
    """The Markdown the PR description carries: the facts and issues the build kept. "" when there is none."""
    kept = [i for i in res["items"] if i["state"] == "ruled" and i["kind"] != "noticed"]
    issues = [i for i in res["items"] if i["state"] == "ruled" and i["kind"] == "noticed"]
    out: list[str] = []
    if kept:
        out += [EXCEPTIONS_HEADING, "", "A check measured each of these on this change, or a reviewer objected to it. The build kept it, with this ruling.", ""]
        for i in sorted(kept, key=lambda i: (KINDS.index(i["kind"]), i["key"])):
            count = " (%d places)" % i["count"] if i.get("count", 1) > 1 else ""
            said = " — %s" % i["text"] if i["kind"] == "objection" else ""
            out.append("- **%s** `%s`%s, at `%s`%s — %s" % (i["kind"], i["key"], count, i["where"], said, i["answer"]))
        out.append("")
    if issues or res["prior"] or res["outside"] or res["remarks"]:
        out += [ISSUES_HEADING, ""]
        if issues:
            out += ["Seen in the files of this change, and kept:", ""]
            out += ["- `%s` — %s — %s" % (i["key"], i["text"], i["answer"]) for i in issues]
            out.append("")
        if res["prior"]:
            out += ["Older than this change, on lines it did not write:", ""]
            out += ["- `%s` — %s" % (i["key"], i["text"]) for i in res["prior"]]
            out.append("")
        if res["outside"]:
            out += ["Seen in files this change does not touch:", ""]
            out += ["- `%s` — %s" % (i["key"], i["text"]) for i in res["outside"]]
            out.append("")
        if res["remarks"]:
            out += ["Pipeline notes, not taken as product code:", ""]
            out += ["- `%s` — %s" % (i["key"], i["text"]) for i in res["remarks"]]
            out.append("")
    return "\n".join(out).rstrip() + ("\n" if out else "")


def pr_problems(res: dict, body: str) -> list[str]:
    """What stops the PR: an open item, a ruling that is not valid, or a description that hides what was kept."""
    out = []
    n_open = sum(1 for i in res["items"] if i["state"] == "open")
    if n_open or res["bad"]:
        out.append("fact_gate.py: %d open item(s) and %d ruling(s) that are not valid: run it and answer each" % (n_open, len(res["bad"])))
    kept = [i for i in res["items"] if i["state"] == "ruled" and i["kind"] != "noticed"]
    issues = [i for i in res["items"] if i["state"] == "ruled" and i["kind"] == "noticed"] + res["prior"] + res["outside"] + res["remarks"]
    flat = body.replace("`", "")
    for heading, group in ((EXCEPTIONS_HEADING, kept), (ISSUES_HEADING, issues)):
        if not group:
            continue
        if heading not in body:
            out.append("the PR description has no `%s` section: paste the output of `fact_gate.py --pr-section`" % heading)
            continue
        missing = [i["key"] for i in group if squeeze(i["key"]) not in squeeze(flat)]
        if missing:
            out.append("`%s` in the PR description does not list: %s" % (heading, "; ".join(missing[:6]) + (" (+%d more)" % (len(missing) - 6) if len(missing) > 6 else "")))
    return out


# ---------------------------------------------------------------- selftest

DOSSIER = """---
id: W-1
---

# T

## Approach

- DR-4: the worker keeps its own copy of the kinds, it must not import the API package.

## Build log

- first
"""


class Fake:
    """A producer with fixed gated items."""

    def __init__(self, name: str, items: list[dict]) -> None:
        self.__name__, self.items = name, items

    def gated(self, root: str, base: str, head: str) -> list[dict]:
        return [dict(i) for i in self.items]


class Broken(Fake):
    """A producer that cannot run."""

    def __init__(self) -> None:
        super().__init__("broken", [])

    def gated(self, root: str, base: str, head: str) -> list[dict]:
        raise RuntimeError("no parser")


def written_lines_selftest(tmp: str, check) -> None:
    """`--noticed-fixed`, `--no-fix-now` and `fixed_by_commits`: the build-log lines no model types."""
    repo = os.path.join(tmp, "repo")
    os.makedirs(os.path.join(repo, "api"))

    def git(*a: str) -> str:
        return subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                              capture_output=True, check=True, text=True).stdout.strip()

    def commit(rel: str, text: str, subject: str) -> str:
        with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
            fh.write(text)
        git("add", "-A")
        git("commit", "-q", "-m", subject)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    base = commit("api/auth.ts", "a\n", "base")
    commit("api/store.ts", "b\n", "change")
    wave = git("rev-parse", "HEAD")
    fix = commit("api/auth.ts", "c\n", "fix(auth): refuse the call during setup")
    dossier = os.path.join(tmp, "W-001.md")
    with open(dossier, "w", encoding="utf-8") as fh:
        fh.write("---\nid: W-001\nbaseline_commit: %s\n---\n# t\n\n## Build log\n\n"
                 "- NOTICED: api/auth.ts:12 — latent-bug — the call is not refused (P1)\n"
                 "- NOTICED: api/store.ts:4 — bug — CR-reuse-1 the row is lost (P2)\n"
                 "- NOTICED: api/store.ts:40 — duplication — two compares (P2)\n"
                 "- r1 design: CR-design-201 one way — api/store.ts:9 [cat: duplication] — accepted follow-up\n" % base)

    def call(*a: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = main(["--root", repo, "--dossier", dossier, *a])
        return rc, out.getvalue()

    def logged() -> str:
        with open(dossier, encoding="utf-8") as fh:
            return fh.read()

    short = git("rev-parse", "--short=10", fix)
    rc, out = call("--noticed-fixed", "api/auth.ts:13", "--commit", fix[:12])
    line = "NOTICED-FIXED: api/auth.ts:12 — %s fix(auth): refuse the call during setup" % short
    check("--noticed-fixed writes the key of the place, the commit and its subject", rc == 0 and "- " + line in logged(), out)
    check("the line it writes is one the gate reads", bool(FIXED.match(line)))
    rc, out = call("--noticed-fixed", "api/auth.ts:12", "--commit", fix)
    check("--noticed-fixed twice writes the line once", rc == 0 and logged().count("NOTICED-FIXED:") == 1, out)
    rc, out = call("--noticed-fixed", "CR-reuse-1", "--commit", fix)
    check("--noticed-fixed finds the line by a change-request id it names",
          rc == 0 and "NOTICED-FIXED: api/store.ts:4 — " in logged(), out)
    before = logged()
    rc, out = call("--noticed-fixed", "api/auth.ts:12", "--commit", base)
    check("--noticed-fixed refuses a commit that is not in the change", rc == 2 and "not in this change" in out and logged() == before, out)
    rc, out = call("--noticed-fixed", "api/none.ts:1", "--commit", fix)
    check("--noticed-fixed refuses a place no NOTICED line names, and lists the keys", rc == 2 and "api/auth.ts:12" in out, out)
    doc = os.path.join(tmp, "facts.md")
    with open(doc, "w", encoding="utf-8") as fh:
        fh.write("## CR-7: fix it\n- Location: api/store.ts:40 \n")
    rc, out = call("--noticed-fixed", "CR-7", "--doc", doc, "--commit", fix)
    check("--noticed-fixed takes a CR-n of a document by its Location", rc == 0 and "NOTICED-FIXED: api/store.ts:40 — " in logged(), out)
    log = dossier_edit.build_log_text(dossier_edit.split_front_matter(logged())[1])
    lines, left = fixed_by_commits(repo, wave, log, ["api/auth.ts:12", "api/store.ts:4", "api/none.ts:1"])
    check("a verified fix wave writes the line of a place whose file its commits changed, and no other",
          lines == [line] and left == ["api/store.ts:4", "api/none.ts:1"], (lines, left))
    reviews = os.path.join(repo, ".agent-staging", "reviews")
    os.makedirs(reviews)
    with open(os.path.join(reviews, "r1_design_s2.md"), "w", encoding="utf-8") as fh:
        fh.write("## CR-1: One way to compare\n- Location: `api/store.ts:9`\n- Severity: should-fix\n")
    rc, out = call("--no-fix-now", "CR-design-201")
    check("--no-fix-now writes the NOTICED line from the kept document, with the kind of its ledger line",
          rc == 0 and "- NOTICED: api/store.ts:9 — duplication — CR-design-201 One way to compare" in logged(), out)
    rc, out = call("--no-fix-now", "CR-design-201", "--kind", "architecture")
    check("--no-fix-now twice writes one line", rc == 0 and logged().count("CR-design-201 One way") == 1, out)
    dossier_edit.log_or_say(dossier, ["NOTICED: api/store.ts:9 — naming — CR-design-202 one thing (also CR-design-203)"])
    rc, out = call("--no-fix-now", "CR-design-203")
    check("--no-fix-now leaves a request that a group's NOTICED line names", rc == 0 and "already noted" in out, out)
    rc, out = call("--no-fix-now", "CR-design-9")
    check("--no-fix-now refuses an id no kept document holds", rc == 2 and "no document" in out, out)


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "api"))
        os.makedirs(os.path.join(repo, "ui"))

        def run(*args: str) -> str:
            return subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *args], capture_output=True, check=True, text=True).stdout

        def put(rel: str, text: str) -> None:
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        run("init", "-q")
        put("api/store.ts", "export const a = 1\n")
        put("ui/form.tsx", "export const f = 1\n")
        put("ui/reader.ts", "use(a, b, c)\n")  # the change's new exports have a reader
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        base = run("rev-parse", "HEAD").strip()
        put("api/store.ts", "export const a = 1\n// oxlint-disable-next-line acme/tenant-scope\nexport const b = 2\n")
        put("api/auth.ts", "export const c = 3\n")
        run("add", "-A")
        run("commit", "-q", "-m", "change")
        fix = run("rev-parse", "HEAD").strip()
        fakes = (importlib.import_module("rf_suppressions"),
                 Fake("values", [{"kind": "value-set", "key": "api/kinds.ts [active,closed,+2]", "where": "api/kinds.ts:3", "text": "[active, closed, done, open] (4 values) is also at web/kinds.ts:9"}]),
                 Fake("deps", [{"kind": "unused-dep", "key": "api/package.json left-pad", "where": "api/package.json", "text": "left-pad is new in dependencies and no import under api"}]),
                 Fake("copies", [{"kind": "twin", "key": "api/bind.ts bindChat", "where": "api/bind.ts:50", "count": 2, "text": "the body of bindChat() is also at api/chat.ts:9"}]),
                 Broken())

        def judged(*log: str) -> dict:
            return judge(repo, base, "HEAD", DOSSIER + "".join("- %s\n" % l for l in log), fakes)

        res = judged("NOTICED: api/auth.ts:153 — latent-bug — the call is not refused while the organisation is set up",
                     "NOTICED: api/store.ts:2-9 — duplication — two compares do the same",
                     "NOTICED: ui/form.tsx:37 — bug — the success message is blanked",
                     "NOTICED: none", "NOTICED (reviewer): a note in free text",
                     "NOTICED: api/auth.ts:153 — latent-bug — said twice")
        lines, summary = render(res)
        check("every producer's items and the NOTICED items of this change's files are open",
              summary == "FACT-GATE: 6 items, 0 answered, 6 open" and is_open(res), (summary, lines))
        check("a real producer is asked (the suppression the change added)",
              any(l.startswith("OPEN   suppression  api/store.ts acme/tenant-scope  — api/store.ts:2") for l in lines), lines)
        check("a NOTICED item in a file the change does not touch is listed apart, and never gated",
              [i["key"] for i in res["outside"]] == ["ui/form.tsx:37"] and not any("ui/form.tsx" in l for l in lines), res["outside"])
        check("a producer that cannot measure is a note, never silence", "NOTE   broken: not measured — RuntimeError: no parser" in lines, lines)

        res = judged("NOTICED: ../repo-W-1 — leftover — a sibling worktree is still there",
                     "NOTICED: .agent-staging contract staging — tooling — the staging area holds old payloads",
                     "NOTICED: .agent-staging/notes.md:3 — tooling — a pipeline file",
                     "NOTICED: /tmp/outside.ts:1 — tooling — a file outside the repository")
        lines, _summary = render(res)
        check("a NOTICED line whose key is a pipeline place is an INFO note, never an open item",
              not [i for i in res["items"] if i["kind"] == "noticed"] and not res["outside"] and len(res["remarks"]) == 4
              and sum(l.startswith("INFO   noticed") for l in lines) == 4, (res["items"], lines))
        res = judged("NOTICED: ./api/auth.ts:1-3 — bug — the index is missing",
                     "NOTICED: %s/api/store.ts:2 — bug — the index is missing" % repo)
        check("a tracked product file of the change is held, also as `./path` or as an absolute path under the root",
              [(i["path"], i["state"]) for i in res["items"] if i["kind"] == "noticed"] == [("api/auth.ts", "open"), ("api/store.ts", "open")]
              and not res["remarks"], (res["items"], res["remarks"]))

        res = judged("NOTICED: api/auth.ts:153 — latent-bug — the call is not refused",
                     "NOTICED: api/store.ts:2-9 — duplication — two compares do the same",
                     "NOTICED: ui/form.tsx:37 — bug — the success message is blanked",
                     "FACT-RULED: suppression api/store.ts acme/tenant-scope — rule-misfit: the table has no tenant column before the bind",
                     "FACT-RULED: value-set api/kinds.ts [active,closed,+2] — owner-accepted: DR-4 keeps the worker free of the API package",
                     "FACT-RULED: unused-dep api/package.json left-pad — not-a-defect: the worker entry loads it at api/worker.mjs:12 by name",
                     "FACT-RULED: twin `api/bind.ts bindChat` — not-a-defect: the loser of the bind is handled at api/bind.ts:58 by the delete",
                     "NOTICED-FIXED: api/auth.ts:153 — %s the call is refused while the organisation is set up" % fix[:10],
                     "FACT-RULED: noticed api/store.ts:2-9 — follow-up: ENG-123 moves both compares to one helper")
        lines, summary = render(res)
        check("each valid answer closes its item", summary == "FACT-GATE: 6 items, 6 answered, 0 open" and not is_open(res), (summary, lines))
        check("a fixed NOTICED item names its commit", any(l.startswith("FIXED  noticed      api/auth.ts:153  — %s the call is refused" % fix[:10]) for l in lines), lines)
        section = pr_section(res)
        check("the PR section lists the kept facts with their rulings",
              section.startswith(EXCEPTIONS_HEADING) and "- **suppression** `api/store.ts acme/tenant-scope`, at `api/store.ts:2` — rule-misfit: the table has no tenant column before the bind" in section
              and "- **twin** `api/bind.ts bindChat` (2 places), at `api/bind.ts:50` — not-a-defect:" in section, section)
        check("the PR section lists the kept issue and the one outside the change, and not the fixed one",
              ISSUES_HEADING in section and "- `api/store.ts:2-9` — duplication — two compares do the same — follow-up: ENG-123" in section
              and "- `ui/form.tsx:37` — bug — the success message is blanked" in section and "api/auth.ts:153" not in section, section)
        check("PR gate: a description without the sections is a problem",
              pr_problems(res, "## Summary\n\nx\n") == ["the PR description has no `## Kept exceptions` section: paste the output of `fact_gate.py --pr-section`",
                                                         "the PR description has no `## Known issues` section: paste the output of `fact_gate.py --pr-section`"], pr_problems(res, "x"))
        check("PR gate: the pasted section passes", pr_problems(res, "## Summary\n\nx\n\n" + section) == [], pr_problems(res, section))
        check("PR gate: a section that drops one item is a problem",
              pr_problems(res, section.replace("- **unused-dep** `api/package.json left-pad`", "- x"))
              == ["`## Kept exceptions` in the PR description does not list: api/package.json left-pad"], pr_problems(res, section.replace("- **unused-dep** `api/package.json left-pad`", "- x")))

        res = judged("NOTICED: api/auth.ts:153 — latent-bug — the call is not refused",
                     "NOTICED: api/store.ts:2-9 — duplication — two compares do the same",
                     "FACT-RULED: noticed api/auth.ts:153 — follow-up: ENG-124 refuses the call in a later change",
                     "FACT-RULED: suppression api/store.ts acme/tenant-scope — follow-up: ENG-125 removes the comment later on",
                     "FACT-RULED: value-set api/kinds.ts [active,closed,+2] — owner-accepted: DR-9 says the copy stays here",
                     "FACT-RULED: unused-dep api/package.json left-pad — not-a-defect: it is used somewhere in the worker",
                     "FACT-RULED: twin api/bind.ts bindChat — third-party: library",
                     "FACT-RULED: noticed api/store.ts:2-9 — later: we fix this in another change",
                     "FACT-RULED: smell api/x.ts y — not-a-defect: fine at api/x.ts:1 as it is")
        lines, summary = render(res)
        check("a ruling that is not valid closes nothing", summary == "FACT-GATE: 6 items, 0 answered, 6 open, 7 rulings not valid", (summary, lines))
        bad = "\n".join(res["bad"])
        check("a defect on lines the change wrote cannot be moved to a follow-up", "a latent-bug on lines this change wrote is fixed here" in bad, bad)
        check("a suppression cannot be a follow-up", "the tag `follow-up` is not for a suppression item" in bad, bad)
        check("owner-accepted needs a decision this dossier has", "the reason must name a `DR-<n>` of this dossier or the id of an `OWNER-RULING` line" in bad, bad)
        check("not-a-defect needs a path:line", "the reason must name a `path:line` that shows it" in bad, bad)
        check("a short third-party reason is not valid", "FACT-RULED: twin api/bind.ts bindChat — third-party: library  (the reason is shorter than four words)" in bad, bad)
        check("a ruling of a retired kind is no error", judged("FACT-RULED: discarded api/bind.ts bindChat — not-a-defect: handled at api/bind.ts:58")["bad"] == [])
        check("a swallowed error is a kind with a fix text, and never a follow-up",
              "swallowed-error" in KINDS and "swallowed-error" in FIX and "swallowed-error" in TAGS["follow-up"][0])
        check("every producer gives the gate its items",
              all(hasattr(importlib.import_module(p), "gated") for p in PRODUCERS))
        check("an unknown tag and an unknown kind are named", "the tag `later` is not one of" in bad and "`smell` is not a kind" in bad, bad)
        check("PR gate: open items stop the PR", pr_problems(res, "")[0] == "fact_gate.py: 6 open item(s) and 7 ruling(s) that are not valid: run it and answer each", pr_problems(res, ""))

        res = judged("NOTICED: api/auth.ts:2 — naming — the `-filters` suffix should hold query predicates",
                     "NOTICED: api/store.ts:2 — bug — the compare reads a stale value",
                     "FACT-RULED: noticed api/auth.ts:2 — rule-misfit: the unit alias file requires this suffix",
                     "FACT-RULED: noticed api/store.ts:2 — rule-misfit: the reviewer read the wrong compare")
        check("`rule-misfit` closes a noticed item that a producer flagged in error, but no defect on lines the change wrote",
              {i["key"]: i["state"] for i in res["items"] if i["kind"] == "noticed"} == {"api/auth.ts:2": "ruled", "api/store.ts:2": "open"}
              and len(res["bad"]) == 1 and "`rule-misfit` does not close it" in res["bad"][0], (res["items"], res["bad"]))

        res = judged("NOTICED: api/auth.ts:153 — race — two writers pass the gate",
                     "OWNER-RULING (2026-12-14): repo.W-1.Q2 — keep the race, the cap bounds it",
                     "FACT-RULED: noticed api/auth.ts:153 — owner-accepted: repo.W-1.Q2 the cap bounds the race",
                     "NOTICED-FIXED: api/auth.ts:153 — %s not this change" % base[:10])
        check("an OWNER-RULING id answers owner-accepted, and a commit outside the change fixes nothing",
              [i["state"] for i in res["items"] if i["kind"] == "noticed"] == ["ruled"] and any("is not in this change" in b for b in res["bad"]), (res["items"], res["bad"]))

        put("api/long.ts", "".join("export const l%d = %d\n" % (n, n) for n in range(1, 61)))
        run("add", "-A")
        run("commit", "-q", "-m", "a long file")
        long_base = run("rev-parse", "HEAD").strip()
        put("api/long.ts", "".join("export const l%d = %d\n" % (n, 0 if n == 10 else n) for n in range(1, 61) if n != 40))
        run("add", "-A")
        run("commit", "-q", "-m", "change line 10, remove line 40")

        def hunked(*log: str) -> dict:
            return judge(repo, long_base, "HEAD", DOSSIER + "".join("- %s\n" % l for l in log), (Fake("values", []),))

        res = hunked("NOTICED: api/long.ts:25 — bug — an older compare reads a stale value",
                     "NOTICED: api/long.ts:50-55 — size — the function was already long")
        lines, summary = render(res)
        check("a NOTICED key on a changed file outside every hunk is pre-existing and does not hold the PR",
              not res["items"] and not is_open(res) and [i["key"] for i in res["prior"]] == ["api/long.ts:25", "api/long.ts:50-55"]
              and summary == "FACT-GATE: no item needs an answer" and sum(l.startswith("PRIOR  noticed") for l in lines) == 2, (res["items"], lines))
        section = pr_section(res)
        check("the PR description lists a pre-existing item, and the PR gate asks for it",
              "- `api/long.ts:25` — bug — an older compare reads a stale value" in section and pr_problems(res, section) == []
              and "## Known issues" in pr_problems(res, "")[0], (section, pr_problems(res, "")))
        check("a pre-existing item joins the fix round only by its key",
              noticed_to_fix(res, ["all"]) == ([], []) and noticed_to_fix(res, ["api/long.ts:25"]) == (["api/long.ts:25"], [])
              and "CR-1" in crs_document(res, 1, ["api/long.ts:25"])[0])
        res = hunked("NOTICED: api/long.ts:10 — bug — the new compare reads a stale value",
                     "NOTICED: api/long.ts:2-9 — duplication — the range meets the hunk",
                     "NOTICED: api/long.ts:39 — race — the removed line guarded this",
                     "NOTICED: api/long.ts — race — two writers",
                     "FACT-RULED: noticed api/long.ts:10 — follow-up: ENG-130 fixes the new compare",
                     "FACT-RULED: noticed api/long.ts — follow-up: ENG-131 serialises the two writers")
        check("a NOTICED key inside a hunk, or with no line number, still holds the PR, and a defect there is no follow-up",
              [(i["key"], i["state"]) for i in res["items"]] == [(k, "open") for k in ("api/long.ts:10", "api/long.ts:2-9", "api/long.ts:39", "api/long.ts")]
              and not res["prior"] and sum("on lines this change wrote" in b for b in res["bad"]) == 2, (res["items"], res["prior"], res["bad"]))
        res = hunked("NOTICED: api/long.ts:25 — bug — an older compare reads a stale value",
                     "FACT-RULED: noticed api/long.ts:25 — follow-up: ENG-132 fixes the older compare")
        check("a ruling still answers a pre-existing item", [i["state"] for i in res["items"]] == ["ruled"] and not res["prior"] and not res["bad"], res)
        check("without the diff every NOTICED item counts as written by the change",
              noticed_items("- NOTICED: api/store.ts:40 — bug — x y z", {"api/store.ts"})[0][0]["written_here"] is True)
        run("reset", "-q", "--hard", fix)

        # what a follow-up names is checked: a deferred id against the record, a dossier id against the dossiers
        dup = "NOTICED: api/store.ts:40 — duplication — the older compare is written twice"

        def tracked(reason: str, tracks: dict | None = None) -> tuple[str, str]:
            got = judge(repo, base, "HEAD", DOSSIER + "- %s\n- FACT-RULED: noticed api/store.ts:40 — follow-up: %s\n" % (dup, reason),
                        (Fake("values", []),), tracks)
            return got["items"][0]["state"], "\n".join(got["bad"])
        check("a follow-up that names a deferred id no record holds closes nothing",
              tracked("D-3 moves both compares to one helper") == ("open", tracked("D-3 moves both compares to one helper")[1])
              and "D-3 is not an open item of this dossier's deferred record" in tracked("D-3 moves both compares to one helper")[1],
              tracked("D-3 moves both compares to one helper"))
        os.makedirs(os.path.join(repo, ".discovery", "deferred"))
        os.makedirs(os.path.join(repo, ".discovery", "dossiers"))
        put(".discovery/deferred/W-1.yaml", json.dumps({"items": [{"id": "D-3", "state": "open"}, {"id": "D-4", "state": "wontfix"}], "sources": []}))
        put(".discovery/dossiers/W-7-later.md", "---\nid: W-7\n---\n")
        check("tracking: the deferred items that are not wontfix, and the repository's dossiers",
              tracking(repo, "W-1") == {"deferred": {"D-3"}, "dossiers": {"W-7"}}, tracking(repo, "W-1"))
        check("a follow-up that names an item of the deferred record closes the item",
              tracked("D-3 moves both compares to one helper")[0] == "ruled", tracked("D-3 moves both compares to one helper"))
        check("a wontfix item tracks nothing", "D-4 is not an open item" in tracked("D-4 moves both compares to one helper")[1])
        check("a dossier of the repository tracks the item, an unknown dossier id does not",
              tracked("W-7 moves both compares to one helper")[0] == "ruled"
              and "W-9 is not a dossier of this repository" in tracked("W-9 moves both compares to one helper")[1])
        off = {"deferred": None, "dossiers": set()}
        check("with the deferred report off a deferred id tracks nothing, and a tracker key still does",
              "turns the deferred report off (`features.deferred: false`), so D-3 tracks nothing" in tracked("D-3 moves both compares to one helper", off)[1]
              and tracked("ENG-140 moves both compares to one helper", off)[0] == "ruled", tracked("D-3 moves both compares to one helper", off))
        check("a follow-up that names nothing says what it needs",
              "the reason must name a tracker key, a dossier id, a deferred id or a URL" in tracked("we fix this in a later change")[1])
        check("a decision id is not a tracker key", "the reason must name" in tracked("DR-4 covers this one as well")[1])

        clean = judge(repo, base, "HEAD", DOSSIER, (Fake("values", []),))
        check("nothing to answer", render(clean) == ([], "FACT-GATE: no item needs an answer") and not is_open(clean) and pr_section(clean) == "" and pr_problems(clean, "") == [])
        head_now = run("rev-parse", "HEAD").strip()
        synced = judge(repo, base, "HEAD", DOSSIER + "- SYNC: merged main@%s mid-run, 0 conflicts\n"
                       "- NOTICED: api/auth.ts:1 — bug — a problem in code the target merged in\n" % head_now[:10], (Fake("values", []),))
        check("after a logged sync the change is measured from the sync commit: merged code is not held against it",
              not is_open(synced) and [i["key"] for i in synced["outside"]] == ["api/auth.ts:1"]
              and any(n.startswith("base: measured from " + head_now[:12]) for n in synced["notes"]), (synced["notes"], synced["items"]))

        dos = os.path.join(repo, "W-1.md")
        put("W-1.md", DOSSIER)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["--root", repo, "--base", base, "--dossier", dos, "--log"])
        check("the command exits 1 while an item is open, prints the help and logs the summary",
              code == 1 and "Answer each OPEN item" in out.getvalue() and "- FACT-GATE: 1 items, 0 answered, 1 open" in open(dos, encoding="utf-8").read(), (code, out.getvalue()))
        crs_path = os.path.join(tmp, "facts.md")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["--root", repo, "--base", base, "--dossier", dos, "--crs", crs_path, "--log"])
        import check_crs
        crs_text = open(crs_path, encoding="utf-8").read()
        check("--crs writes the open measured fact as a change request that check_crs.py accepts",
              code == 1 and "FACT-CRS: 1 change request(s)" in out.getvalue()
              and check_crs.summary_lines(crs_text)[0] == "CR-1 ok" and "- Location: api/store.ts:" in crs_text, (out.getvalue(), crs_text))
        check("--crs with --log adds the request's ledger line",
              "- r1 facts: CR-facts-1 Remove the suppression at api/store.ts:" in open(dos, encoding="utf-8").read()
              and "[cat: fact-suppression] — accepted blocker" in open(dos, encoding="utf-8").read(), open(dos, encoding="utf-8").read())
        doc_none, ledger_none = crs_document(clean)
        check("no open measured fact, no document", doc_none == "" and ledger_none == [])

        longs = (Fake("observables", [{"kind": "long-function", "key": "api/big.ts build", "where": "api/big.ts:4", "new": True, "text": "the body of build is 140 lines, the limit is 100; this change wrote it"},
                                      {"kind": "long-function", "key": "api/old.ts render", "where": "api/old.ts:9", "new": False, "text": "the body of render is 300 lines, the limit is 100; this change made it 40 lines longer (it was 260)"}]),)
        lres = judge(repo, base, "HEAD", DOSSIER + "- FACT-RULED: long-function api/big.ts build — follow-up: ENG-150 splits the build function later\n"
                     "- FACT-RULED: long-function api/old.ts render — follow-up: ENG-151 splits the old render function\n", longs)
        check("a long function that this change wrote takes no follow-up; an old one that it made longer does",
              {i["key"]: i["state"] for i in lres["items"]} == {"api/big.ts build": "open", "api/old.ts render": "ruled"}
              and any("a function that this change wrote is split here" in b for b in lres["bad"]), (lres["items"], lres["bad"]))
        lres = judge(repo, base, "HEAD", DOSSIER + "- FACT-RULED: long-function api/big.ts build — rule-misfit: one flat switch over the event kinds\n", longs)
        ldoc, lledger = crs_document(lres)
        check("a long function is ruled with a reason, and the open one becomes a change request",
              [i["state"] for i in lres["items"]] == ["ruled", "open"] and check_crs.summary_lines(ldoc)[0] == "CR-1 ok"
              and "## CR-1: Take the lines this change added out of the function at api/old.ts:9" in ldoc and "[cat: fact-long-function] — accepted blocker" in lledger[0], (ldoc, lledger))

        lines_self, n_self = self_check(repo, base, "HEAD", (importlib.import_module("rf_suppressions"),) + longs)
        check("--self lists the measured facts with what to change, and needs no dossier",
              n_self == 3 and lines_self[0].startswith("OPEN   suppression  api/store.ts acme/tenant-scope") and lines_self[1].startswith("       fix: Delete the suppression")
              and lines_self[-1].startswith("FACT-SELF: 3 open on the lines this branch wrote"), lines_self)
        check("--self with nothing to answer", self_check(repo, base, "HEAD", (Fake("values", []),)) == (["FACT-SELF: none"], 0))
        kept = kept_in("Done.\n- `FACT-KEPT:` suppression `api/store.ts acme/tenant-scope` — api/store.ts:3 reads one tenant by its key\n"
                       "FACT-KEPT: twin api/a.ts  clamp -- lib/num.ts:4\nFACT-KEPT: mood api/a.ts x — y\nFACT-KEPT: twin no reason\n")
        check("a report's FACT-KEPT lines are read by kind and key; an unknown kind or a line with no reason is no claim",
              kept == {("suppression", "api/store.ts acme/tenant-scope"): "api/store.ts:3 reads one tenant by its key", ("twin", "api/a.ts clamp"): "lib/num.ts:4"}, kept)
        run("checkout", "-q", "-b", "pkg", base)
        put("api/extra.ts", "// oxlint-disable-next-line acme/tenant-scope\nexport const z = 1\n")
        run("add", "-A")
        run("commit", "-q", "-m", "package")
        check("--self finds where the branch started", branch_start(repo) == base, (branch_start(repo), base))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["--self", "--root", repo])
        check("the --self command exits 1 while a fact is open", code == 1 and "OPEN   suppression  api/extra.ts acme/tenant-scope" in out.getvalue() and "api/store.ts" not in out.getvalue(), out.getvalue())
        run("checkout", "-q", "-")
        put("W-1.md", DOSSIER + "- NOTICED: api/auth.ts:153 — latent-bug — the call is not refused\n- NOTICED: api/store.ts — duplication — two compares do the same\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["--root", repo, "--base", base, "--dossier", dos, "--crs", crs_path, "--fix-noticed", "`api/auth.ts:153`", "--log"])
        crs_text, log_now = open(crs_path, encoding="utf-8").read(), open(dos, encoding="utf-8").read()
        check("--fix-noticed adds the named noticed item after the measured facts, in the form check_crs.py accepts",
              code == 1 and "FACT-CRS: 2 change request(s)" in out.getvalue() and check_crs.summary_lines(crs_text)[:2] == ["CR-1 ok", "CR-2 ok"]
              and "## CR-2: Fix the problem the build noticed at api/auth.ts:153" in crs_text and "- Observed: latent-bug — the call is not refused" in crs_text
              and "api/store.ts — duplication" not in crs_text, (out.getvalue(), crs_text))
        check("its ledger line says what the triage decided",
              "- r1 facts: CR-facts-2 Fix the problem the build noticed at api/auth.ts:153 — api/auth.ts:153 [cat: fact-noticed] — accepted blocker" in log_now, log_now)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["--root", repo, "--base", base, "--dossier", dos, "--crs", crs_path, "--round", "2", "--fix-noticed", "all"])
        crs_text = open(crs_path, encoding="utf-8").read()
        check("`all` takes every open noticed item, a place with no line gets one, and round 2 numbers from 1001",
              check_crs.summary_lines(crs_text)[:3] == ["CR-1001 ok", "CR-1002 ok", "CR-1003 ok"]
              and "- Location: api/store.ts:1 (the build log names the file, no line)" in crs_text, crs_text)
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = main(["--root", repo, "--base", base, "--dossier", dos, "--crs", crs_path, "--fix-noticed", "api/none.ts:4"])
        check("a key that names no open noticed item is refused, with the open keys",
              code == 2 and out.getvalue() == "" and "names no open or pre-existing `noticed` item of this change. Open: api/auth.ts:153, api/store.ts" in err.getvalue(), (code, err.getvalue()))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            check("--fix-noticed without --crs is refused", main(["--root", repo, "--base", base, "--dossier", dos, "--fix-noticed", "all"]) == 2 and "give --crs" in err.getvalue())
        put("W-1.md", DOSSIER + "- NOTICED: api/auth.ts:153 — latent-bug — the call is not refused\n- NOTICED-FIXED: api/auth.ts:153 — %s the call is refused\n" % fix[:10])
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = main(["--root", repo, "--base", base, "--dossier", dos, "--crs", crs_path, "--fix-noticed", "api/auth.ts:153"])
        check("a fixed noticed item is no longer one to fix", code == 2 and "Open: none" in err.getvalue(), (code, err.getvalue()))
        # An objection is held from the line the review round's script wrote until the contract is amended or a ruling answers it.
        quiet = (Fake("none", []),)
        obj = ["OBJECTION: OBJECTION-design-1 — api/auth.ts:1 — should-fix — the mint returns expiresInSeconds, and no client reads it (r1 design s1)",
               "OBJECTION: OBJECTION-design-2 — api/store.ts:3 — blocking — the store retries, and the caller retries too (r1 design s1)",
               "OBJECTION: OBJECTION-design-1 — api/auth.ts:1 — should-fix — said twice (r1 design s1 rest)",
               "OBJECTION: a line in free text that names no id"]

        def objected(*more: str) -> dict:
            return judge(repo, base, "HEAD", DOSSIER + "".join("- %s\n" % l for l in obj + list(more)), quiet, {"deferred": None, "dossiers": set()})

        res = objected()
        lines, summary = render(res)
        check("every OBJECTION line of the build log is an open item, once per id",
              summary == "FACT-GATE: 2 items, 0 answered, 2 open"
              and lines[0] == "OPEN   objection    OBJECTION-design-1  — api/auth.ts:1  should-fix — the mint returns expiresInSeconds, and no client reads it", (summary, lines))
        res = objected("OBJECTION-AMENDED: OBJECTION-design-1 — %s the contract drops expiresInSeconds" % fix)
        check("an amendment that does not name the kind of finding does not answer",
              all(i["state"] == "open" for i in res["items"]) and len(res["bad"]) == 1 and "[cat: <slug>]" in res["bad"][0], res["bad"])
        res = objected("OBJECTION-AMENDED: OBJECTION-design-1 — %s the contract drops expiresInSeconds [cat: unused-member]" % fix,
                       "FACT-RULED: objection OBJECTION-design-2 — not-a-defect: the caller at api/store.ts:3 passes retries: 0, so one layer retries")
        check("an amended objection names its commit, and one shown wrong is ruled with the place that shows it",
              sorted((i["key"], i["state"]) for i in res["items"]) == [("OBJECTION-design-1", "fixed"), ("OBJECTION-design-2", "ruled")] and not res["bad"], (res["items"], res["bad"]))
        check("a kept objection is in the PR description with what the reviewer said and the ruling",
              "- **objection** `OBJECTION-design-2`, at `api/store.ts:3` — blocking — the store retries, and the caller retries too — not-a-defect: the caller at" in pr_section(res)
              and pr_problems(res, "no section") == ["the PR description has no `## Kept exceptions` section: paste the output of `fact_gate.py --pr-section`"], pr_section(res))
        res = objected("OBJECTION-AMENDED: OBJECTION-design-1 — %s a commit of the base" % base,
                       "FACT-RULED: objection OBJECTION-design-2 — follow-up: ENG-140 moves the retry to the caller")
        check("an amendment outside this change does not answer, and a blocking objection is never a follow-up",
              all(i["state"] == "open" for i in res["items"]) and len(res["bad"]) == 2 and any("is not in this change" in b for b in res["bad"])
              and any("a blocking objection is amended here" in b for b in res["bad"]), res["bad"])
        res = objected("FACT-RULED: objection OBJECTION-design-1 — follow-up: ENG-141 removes the field with the client change",
                       "FACT-RULED: objection OBJECTION-design-2 — rule-misfit: the reviewer did not see the caller")
        check("a should-fix objection may be a tracked follow-up, and `rule-misfit` is not an answer to an objection",
              {i["key"]: i["state"] for i in res["items"]} == {"OBJECTION-design-1": "ruled", "OBJECTION-design-2": "open"}
              and any("is not for a objection item" in b for b in res["bad"]), res["bad"])
        # The REVIEW-LENS line, which a script writes, names the objections of its return. One with no OBJECTION line is held.
        named = "REVIEW-LENS: r2 design s1@ab12cd — CHANGES-REQUIRED, 2 requests, 0 unreached, objections OBJECTION-design-2 OBJECTION-design-r2-7"
        res = objected(named, "FACT-RULED: objection OBJECTION-design-r2-7 — not-a-defect: the reader is at api/auth.ts:1 in the mint")
        lost = [i for i in res["items"] if i.get("lost")]
        check("an objection that a REVIEW-LENS line names and no OBJECTION line holds is open, and no ruling answers it",
              len(res["items"]) == 3 and [i["key"] for i in lost] == ["OBJECTION-design-r2-7"] and lost[0]["state"] == "open"
              and "filed by `r2 design s1@ab12cd`" in lost[0]["text"] and len(res["bad"]) == 1 and "nobody can read what the ruling answers" in res["bad"][0], (res["items"], res["bad"]))
        res = objected(named, "OBJECTION: OBJECTION-design-r2-7 — api/auth.ts:1 — should-fix — the grant is minted twice (r2 design s1)",
                       "FACT-RULED: objection OBJECTION-design-r2-7 — not-a-defect: the reader is at api/auth.ts:1 in the mint")
        check("with its OBJECTION line, a later round's objection is an item of its own and is ruled as any other",
              {i["key"]: i["state"] for i in res["items"]}.get("OBJECTION-design-r2-7") == "ruled" and not any(i.get("lost") for i in res["items"]) and not res["bad"], (res["items"], res["bad"]))
        # A request the triage set aside is tracked only by the NOTICED line that names it.
        aside = ["r1 design: CR-design-3 the mint needs a second exported member — api/auth.ts:1 [cat: contract-gap] — accepted escalate (owner Q2)",
                 "r1 design: CR-design-4 the store compares twice — api/store.ts:3 [cat: duplication] — accepted follow-up",
                 "r1 design: CR-design-5 a name that misleads — api/store.ts:9 [cat: naming] — accepted blocker",
                 "r1 design: CR-design-6 a helper that exists twice — api/store.ts:12 [cat: duplication] — accepted follow-up",
                 "r2 design: CR-design-6 retriaged blocker — the fix is two lines",
                 "closeout: CL-1 the retry has no limit — api/store.ts:3 — follow-up"]

        def triaged(*more: str) -> dict:
            return judge(repo, base, "HEAD", DOSSIER + "".join("- %s\n" % l for l in aside + list(more)), quiet, {"deferred": None, "dossiers": set()})

        res = triaged()
        held = {i["key"]: i for i in res["items"] if i["kind"] == "set-aside"}
        check("a request classed `follow-up` or `escalate` that no NOTICED line names is open, and a blocker is not",
              sorted(held) == ["CL-1", "CR-design-3", "CR-design-4"] and all(i["state"] == "open" for i in held.values())
              and held["CR-design-3"]["where"] == "api/auth.ts:1" and "classes it `escalate`" in held["CR-design-3"]["text"]
              and "NOTICED: <path:line> — <kind> — CR-design-3 <issue>" in held["CR-design-3"]["text"], res["items"])
        check("its line of the report names the request and the line to log",
              any(l.startswith("OPEN   set-aside    CR-design-4  — api/store.ts:3  the ledger classes it `follow-up`") for l in render(res)[0]), render(res)[0])
        res = triaged("NOTICED: api/auth.ts:1 — architecture — CR-design-3 the mint needs a second exported member",
                      "NOTICED: api/store.ts:3 — duplication — CR-design-4 the store compares twice; CL-1 the retry has no limit")
        check("with the NOTICED line that names it the request is a noticed item of that place",
              not [i for i in res["items"] if i["kind"] == "set-aside"]
              and sorted(i["key"] for i in res["items"] if i["kind"] == "noticed") == ["api/auth.ts:1", "api/store.ts:3"] and not res["bad"], (res["items"], res["bad"]))
        res = triaged("NOTICED: api/store.ts:3 — duplication — CR-design-40 another request", "FACT-RULED: set-aside CR-design-4 — follow-up: ENG-9 removes the second compare")
        check("a NOTICED line that names another id tracks nothing, and a ruling for the request is refused",
              "CR-design-4" in {i["key"] for i in res["items"] if i["kind"] == "set-aside"}
              and any("no `NOTICED:` line that the gate holds or lists names CR-design-4" in b for b in res["bad"]), (res["items"], res["bad"]))
        # After the merge the contract is amended by hand: a signature that the code does not carry is held.
        contract = ("\n## Contract\n\n### New: `api/auth.ts`\n\n```ts\n/** The count. */\nexport const c = 3\n\n"
                    "/** Mints. */\nexport function mint(id: string): Grant { … }\n```\n\n"
                    "### New: `api/testing/fake.ts`\n\n```ts\nexport function fake(): Grant { … }\n```\n\n## Build log\n")
        with_contract = DOSSIER.replace("\n## Build log\n", contract)
        put("api/auth.ts", "export const c = 3\n\nexport function mint(\n  id: string,\n  scope: string,\n): Grant {\n  return go(id, scope)\n}\n")

        def drifted(*log: str) -> dict:
            return judge(repo, base, "HEAD", with_contract + "".join("- %s\n" % l for l in log), quiet, {"deferred": None, "dossiers": set()})

        check("before the merge no contract member is held", not [i for i in drifted()["items"] if i["kind"] == "contract-drift"])
        res = drifted("MERGE P1 merged at abc1234")
        held = {i["key"]: i for i in res["items"] if i["kind"] == "contract-drift"}
        check("after the merge a signature the code does not carry is open, and so is a member the code does not have",
              sorted(held) == ["api/auth.ts mint", "api/testing/fake.ts fake"] and all(i["state"] == "open" for i in held.values())
              and held["api/auth.ts mint"]["where"] == "api/auth.ts:3" and "contract `" in held["api/auth.ts mint"]["text"], res["items"])
        check("its line of the report shows both signatures",
              any(l.startswith("OPEN   contract-drift api/auth.ts mint  — api/auth.ts:3  the code's signature is not the contract's: contract `")
                  for l in render(res)[0]), render(res)[0])
        res = drifted("MERGE P1 merged at abc1234", "TESTS-SPLIT: abc1234 moves 1 test files to feat/x-tests")
        check("a member of a test file is not held once the tests are split off",
              [i["key"] for i in res["items"] if i["kind"] == "contract-drift"] == ["api/auth.ts mint"], res["items"])
        res = drifted("MERGE P1 merged at abc1234", "TESTS-SPLIT: abc1234 moves 1 test files to feat/x-tests",
                      "FACT-RULED: contract-drift api/auth.ts mint — follow-up: ENG-9 updates the contract")
        check("no tag but rule-misfit answers a contract drift",
              any("the tag `follow-up` is not for a contract-drift item" in b for b in res["bad"]), res["bad"])
        res = drifted("MERGE P1 merged at abc1234", "TESTS-SPLIT: abc1234 moves 1 test files to feat/x-tests",
                      "FACT-RULED: contract-drift api/auth.ts mint — rule-misfit: the parser reads the overload as one member")
        check("rule-misfit closes it, and the PR section lists it",
              not is_open(res) and "**contract-drift** `api/auth.ts mint`" in pr_section(res), (res["items"], res["bad"]))
        put("api/auth.ts", "export const c = 3\n\nexport function mint(\n  id: string,\n): Grant {\n  return go(id)\n}\n")
        check("a signature that the formatter wrapped is no item",
              not [i for i in drifted("MERGE P1 merged at abc1234", "TESTS-SPLIT: abc1234 moves 1 test files to feat/x-tests")["items"] if i["kind"] == "contract-drift"])
        put("api/auth.ts", "export const c = 3\n")
        put("W-1.md", DOSSIER + "- FACT-RULED: suppression api/store.ts acme/tenant-scope — rule-misfit: the table has no tenant column yet\n")
        outp = os.path.join(tmp, "o.json")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["--root", repo, "--base", base, "--dossier", dos, "--out", outp])
        check("the command exits 0 when every item is answered, and --out writes them",
              code == 0 and "FACT-GATE: 1 items, 1 answered, 0 open" in out.getvalue() and json.load(open(outp))["items"][0]["state"] == "ruled", (code, out.getvalue()))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["--root", repo, "--base", base, "--dossier", dos, "--pr-section"])
        check("--pr-section prints only the Markdown", code == 0 and out.getvalue().startswith(EXCEPTIONS_HEADING), out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            check("an unknown base exits 2", main(["--root", repo, "--base", "nope", "--dossier", dos]) == 2)
            check("a missing dossier exits 2", main(["--root", repo, "--base", base, "--dossier", os.path.join(repo, "none.md")]) == 2)
    # a key that does not name a file as git does, a line that moved, and a developer's diff settings
    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)

        def run(*args: str) -> str:
            return subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *args], capture_output=True, check=True, text=True).stdout

        def put(rel: str, text: str) -> None:
            os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)

        def commit(message: str) -> str:
            run("add", "-A")
            run("commit", "-q", "-m", message)
            return run("rev-parse", "HEAD").strip()
        code_lines = ["const l%d = %d" % (n, n) for n in range(1, 61)]
        run("init", "-q")
        put("src/api/a.ts", "\n".join(code_lines) + "\n")
        put("src/api/old.ts", "export const gone = 1\n" * 5)
        put("src/web/far.ts", "export const far = 1\n")
        base = commit("base")
        code_lines[29] = "const bad = null!"
        put("src/api/a.ts", "\n".join(code_lines) + "\n")
        put(".agent-staging/tracked.md", "staged\n")
        os.remove(os.path.join(repo, "src/api/old.ts"))
        commit("change")
        run("worktree", "add", "-q", "--detach", os.path.join(tmp, "repo-W-1-P1"))

        def seen(*log: str) -> dict:
            return judge(repo, base, "HEAD", DOSSIER + "".join("- %s\n" % l for l in log), (Fake("values", []),), {"deferred": None, "dossiers": set()})

        def states(res: dict) -> list:
            return [(i["kind"], i["path"], i["state"]) for i in res["items"]]

        for key, path in (("api/a.ts:30", "src/api/a.ts"), ("a.ts:30", "src/api/a.ts"), ("src\\api\\a.ts:30", "src/api/a.ts"),
                          ("src/api/a.ts#L30", "src/api/a.ts"), ("./src/api/a.ts#L28-L31", "src/api/a.ts"),
                          (os.path.join(tmp, "repo-W-1-P1", "src/api/a.ts") + ":30", "src/api/a.ts"),
                          (os.path.join(tmp, "repo-W-1-P2", "src/api/a.ts") + ":30", "src/api/a.ts"),
                          ("src/api/old.ts", "src/api/old.ts"), ("src/api/old.ts:3", "src/api/old.ts"),
                          ("src/api/a.ts, src/api/b.ts", None), ("src/api/", None), ("src/api/typo.ts:4", None)):
            res = seen("NOTICED: %s — security — the tenant check is missing" % key)
            got = states(res)
            check("a NOTICED key that names or may name a file of the change holds the PR: %s" % key.replace(tmp, "<tmp>"),
                  len(got) == 1 and got[0][2] == "open" and not res["remarks"] and not res["outside"] and (path is None or got[0][1] == path), (got, res["remarks"], res["outside"]))
        res = seen("NOTICED: far.ts:1 — bug — an untouched file by its short name")
        check("a short name of an untouched file is listed apart as that file", [i["path"] for i in res["outside"]] == ["src/web/far.ts"] and not res["items"], res)
        notes = ["../elsewhere/x.ts:1", "/nonexistent/x.ts:1", ".discovery/dossiers/W-1.md", ".agent-staging/tracked.md:1",
                 ".agent-staging contract staging", "../repo-W-1-P1", os.path.join(tmp, "repo-W-1-P1", ".agent-staging/x.md")]
        res = seen(*("NOTICED: %s — tooling — a pipeline remark" % k for k in notes))
        check("a staging, discovery or out-of-repository key is a pipeline note", not res["items"] and not res["outside"] and len(res["remarks"]) == len(notes), (states(res), res["outside"]))
        section = pr_section(res)
        check("the PR section lists every pipeline note, and the PR gate asks for it",
              ISSUES_HEADING in section and all("`%s`" % i["key"] in section for i in res["remarks"]) and pr_problems(res, section) == []
              and pr_problems(res, "") != [], (section, pr_problems(res, "")))
        aside = "r1 design: CR-design-3 the check is missing — src/api/a.ts:30 [cat: authz] — accepted follow-up"
        res = seen(aside, "NOTICED: ../elsewhere/a.ts:30 — bug — CR-design-3 the tenant check is missing")
        check("a NOTICED line that is only a pipeline note does not answer a set-aside request", [i["key"] for i in res["items"]] == ["CR-design-3"], res["items"])
        res = seen(aside, "NOTICED: src/api/a.ts:30 — bug — CR-design-3 the tenant check is missing")
        check("a held NOTICED line answers it", [i["kind"] for i in res["items"]] == ["noticed"], res["items"])
        # an invalid ruling on a pre-existing item holds it, and the message says so
        res = seen("NOTICED: src/api/a.ts:5 — bug — an older compare reads a stale value", "FACT-RULED: noticed src/api/a.ts:5 — later: in another change")
        check("a ruling that is not valid on a pre-existing item holds it, and says why",
              states(res) == [("noticed", "src/api/a.ts", "open")] and "older than this change" in "\n".join(res["bad"]), res["bad"])

        # a developer's diff settings do not empty the hunk map
        run("config", "diff.noprefix", "true")
        res = seen("NOTICED: src/api/a.ts:30 — bug — the new line crashes", "NOTICED: src/api/a.ts:5 — bug — an older line")
        check("with diff.noprefix the written line still holds and the older one is still pre-existing",
              [i["key"] for i in res["items"]] == ["src/api/a.ts:30"] and [i["key"] for i in res["prior"]] == ["src/api/a.ts:5"], (res["items"], res["prior"]))
        check("review_signals.added_lines reads the diff with diff.noprefix set", rs.added_lines(repo, base, "HEAD")[1].get("src/api/a.ts") == {30},
              rs.added_lines(repo, base, "HEAD"))
        run("config", "--unset", "diff.noprefix")

        # a later commit moves the line: the key still names what the change wrote
        put("src/api/a.ts", "\n".join(["// header %d" % n for n in range(20)] + code_lines) + "\n")
        commit("a fix round adds a header")
        res = seen("NOTICED: src/api/a.ts:30 — bug — the new line crashes")
        check("a line that a later commit moved still holds the PR", states(res) == [("noticed", "src/api/a.ts", "open")] and not res["prior"], (res["items"], res["prior"]))
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args: str) -> str:
            return subprocess.run(["git", "-C", tmp, "-c", "user.email=t@t", "-c", "user.name=t", *args], capture_output=True, check=True, text=True).stdout

        def write(rel: str, text: str) -> None:
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w", encoding="utf-8") as fh:
                fh.write(text)

        def commit(message: str) -> None:
            git("add", "-A")
            git("commit", "-q", "-m", message)

        block = "".join("  const step%d = await run%d(input, step%d)\n" % (i, i, i) for i in range(10))
        git("init", "-q", "-b", "trunk")
        write("src/old.ts", "export async function old(input) {\n%s}\n" % block)
        write("src/use.ts", "import { old } from './old'\nold(1)\n")
        commit("base")
        start = git("rev-parse", "HEAD").strip()
        git("checkout", "-q", "-b", "feat/theirs")
        write("src/theirs.ts", "export const total = 1\n")
        commit("theirs")
        git("checkout", "-q", "-b", "feat/mine", start)
        write("src/copy.ts", "export async function fresh(input) {\n  begin(input)\n%s}\nexport const total = 2\n" % block)
        write("src/use.ts", "import { old } from './old'\nimport { fresh } from './copy'\nold(fresh)\n")
        commit("change")
        write(".discovery/dossiers/W-2-theirs.md", "---\nid: W-2\nstatus: building\nbranch: feat/theirs\n---\n")
        mine = DOSSIER.replace("id: W-1\n", "id: W-1\nstatus: building\nbranch: feat/mine\n")
        real = ("rf_duplicates", "rf_exports")
        none = {"deferred": None, "dossiers": {"W-2"}}

        def gate(*log: str) -> dict:
            return judge(tmp, start, "HEAD", mine + "".join("- %s\n" % l for l in log), real, none)

        res = gate()
        check("a copied block, an export nothing reads and a name a sibling branch adds are each one open item",
              [(i["kind"], i["key"], i["state"]) for i in sorted(res["items"], key=lambda i: KINDS.index(i["kind"]))]
              == [("new-clone", "src/copy.ts src/old.ts", "open"), ("unused-export", "src/copy.ts total", "open"), ("sibling-name", "src/copy.ts total", "open")], res)
        doc, _ledger = crs_document(res)
        check("the fix round gets the copy and the unused export, not the sibling name", doc.count("## CR-") == 2 and "sibling" not in doc.split("\n")[2], doc)
        res = gate("FACT-RULED: new-clone src/copy.ts src/old.ts — rule-misfit: the two loaders change apart",
                   "FACT-RULED: unused-export src/copy.ts total — not-a-defect: the loader reads it at src/use.ts:2 by name",
                   "FACT-RULED: sibling-name src/copy.ts total — follow-up: W-2 lands first and this imports its total")
        check("a ruling closes each of the three", not is_open(res) and [i["state"] for i in res["items"]] == ["ruled"] * 3, res)
        check("a package branch is not held for an export whose reader another package writes",
              {i["kind"] for i in measured(tmp, start, "HEAD")[0]} == {"new-clone"}, measured(tmp, start, "HEAD"))
        twin = Fake("twins", [{"kind": "twin", "key": "src/copy.ts fresh", "where": "src/copy.ts:1", "text": "x"}])
        check("a copied block that is also a twin item is answered once",
              [i["kind"] for i in measured(tmp, start, "HEAD", ("rf_duplicates", twin))[0]] == ["twin"])
        write("src/copy.ts", "import { old } from './old'\nexport async function fresh(input) {\n  return old(input)\n}\n")
        commit("reuse")
        res = gate()
        check("a code change closes each of the three", res["items"] == [] and not res["notes"], res)
        git("reset", "-q", "--hard", "HEAD~1")
        write(".discovery/dossiers/W-2-theirs.md", "---\nid: W-2\nstatus: building\nbranch: feat/theirs\n---\n")
        old_run = gate("FACT-GATE: no item needs an answer")
        check("a run whose first gate line is older than the kinds is not held for them", old_run["items"] == [], old_run)
        new_run = gate(KINDS_LINE, "FACT-GATE: no item needs an answer")
        check("a run that logged the kinds first is held for them", len(new_run["items"]) == 3, new_run)
        split_run = gate("TESTS-SPLIT: abc1234 moves 1 test files to feat/x-tests")
        check("after a tests split no export is held: its reader may have left with the tests",
              sorted(i["kind"] for i in split_run["items"]) == ["new-clone", "sibling-name"], split_run)
        check("--self tells an implementer what to do with a copy of a file it does not own",
              any("does not own" in l for l in self_check(tmp, start, "HEAD")[0]))
        dos = os.path.join(tmp, "W-1.md")
        write("W-1.md", mine)
        os.makedirs(os.path.join(tmp, ".agent-staging"), exist_ok=True)
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", tmp, "--base", start, "--dossier", dos, "--log"])
            main(["--root", tmp, "--base", start, "--dossier", dos, "--log"])
        logged = open(dos, encoding="utf-8").read()
        check("--log writes the kinds once, before the run's first gate line, and keeps the rows for the context map",
              logged.count(KINDS_LINE) == 1 and logged.index(KINDS_LINE) < logged.index("FACT-GATE:")
              and len(json.load(open(known_file(tmp, dos)))["rows"]) == 3, logged)

        def whole_run(jobs: int) -> tuple:
            """Everything one gate run writes: exit code, both streams, the JSON, the dossier and the kept files."""
            global JOBS
            write("W-1.md", mine)
            shutil.rmtree(os.path.join(tmp, ".agent-staging"))
            os.makedirs(os.path.join(tmp, ".agent-staging"))
            was, JOBS = JOBS, jobs
            out_json, shown, errors = os.path.join(tmp, "items.json"), io.StringIO(), io.StringIO()
            try:
                with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(errors):
                    code = main(["--root", tmp, "--base", start, "--dossier", dos, "--out", out_json, "--log"])
            finally:
                JOBS = was
            kept = {}
            for name in sorted(os.listdir(os.path.join(tmp, ".agent-staging", "review-context")) + ["clone-lines"]):
                path = os.path.join(tmp, ".agent-staging", "clone-lines.marshal" if name == "clone-lines" else os.path.join("review-context", name))
                kept[name] = open(path, "rb").read() if os.path.isfile(path) else None
            return code, shown.getvalue(), errors.getvalue(), open(out_json, "rb").read(), open(dos, "rb").read(), kept

        one, many = whole_run(1), whole_run(8)
        check("producers run at once write what producers run one after another write, byte for byte",
              one == many and one[0] == 1 and one[5]["clone-lines"], [k for k, (a, b) in enumerate(zip(one, many)) if a != b])

        mods = os.path.join(tmp, "producers")
        os.makedirs(mods)
        for name, body in (("fg_breaks", "raise RuntimeError('no parser')"), ("fg_refuses", "raise ValueError('no such revision')"),
                           ("fg_dies", "if '--produce' in sys.argv:\n        os._exit(9)\n    return []"),
                           ("fg_says", "print('a warning', file=sys.stderr)\n    return [{'kind': 'unused-dep', 'key': 'k', 'where': 'w', 'text': 't'}]")):
            with open(os.path.join(mods, name + ".py"), "w", encoding="utf-8") as fh:
                fh.write("import os\nimport sys\n\n\ndef gated(root, base, head):\n    %s\n" % body)

        def both(names: tuple) -> list:
            global JOBS
            got = []
            for jobs in (1, 8):
                was, JOBS = JOBS, jobs
                errors = io.StringIO()
                try:
                    with contextlib.redirect_stderr(errors):
                        got.append((measured(tmp, start, "HEAD", names), errors.getvalue()))
                except ValueError as err:
                    got.append(("refused", str(err)))
                finally:
                    JOBS = was
            return got

        sys.path.insert(0, mods)
        had = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = mods
        try:
            one, many = both(("fg_breaks", "fg_says", "fg_dies"))
            check("a producer that fails, one that writes to stderr and one whose process dies are reported alike",
                  one == many and one[0][1] == ["fg_breaks: not measured — RuntimeError: no parser"] and len(one[0][0]) == 1
                  and one[1] == "a warning\n", (one, many))
            one, many = both(("fg_says", "fg_refuses", "fg_breaks"))
            check("a producer's ValueError refuses the run either way", one[0] == "refused" and many == one, (one, many))
        finally:
            sys.path.remove(mods)
            os.environ.pop("PYTHONPATH") if had is None else os.environ.update(PYTHONPATH=had)

        kept_file = os.path.join(tmp, "whole.json")
        write_whole(kept_file, "old")
        try:
            write_whole(kept_file, "new\udcff")  # a lone surrogate does not encode: the write fails half way
        except UnicodeError:
            pass
        with open(kept_file, encoding="utf-8") as fh:
            left = fh.read()
        check("a write that fails leaves the file as it was, and no part file",
              left == "old" and not [n for n in os.listdir(tmp) if n.endswith(".tmp")], left)

        pid_file = os.path.join(mods, "pid")
        sleeper = "import os, sys, time; open(sys.argv[1], 'a').write(str(os.getpid()) + ' '); time.sleep(60)"
        for name in ("fg_sleeps", "fg_naps"):
            with open(os.path.join(mods, name + ".py"), "w", encoding="utf-8") as fh:
                fh.write("import subprocess\nimport sys\n\n\ndef gated(root, base, head):\n"
                         "    subprocess.run([sys.executable, '-c', %r, %r])\n    return []\n" % (sleeper, pid_file))
        here = os.path.dirname(os.path.abspath(__file__))
        temp = os.path.join(mods, "temp")
        os.makedirs(temp)
        parent = subprocess.Popen([sys.executable, "-c", "import sys, fact_gate; fact_gate.JOBS = 2; "
                                   "fact_gate.measured('.', 'x', 'HEAD', ('fg_sleeps', 'fg_naps'))"],
                                  env=dict(os.environ, PYTHONPATH=os.pathsep.join((mods, here)), TMPDIR=temp))

        def pids() -> list:
            if not os.path.isfile(pid_file):
                return []
            with open(pid_file, encoding="utf-8") as fh:
                return [int(word) for word in fh.read().split()]

        def alive(pid: int) -> bool:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            return True

        deadline = time.time() + 30
        while len(pids()) < 2 and time.time() < deadline:
            time.sleep(0.05)
        parent.terminate()
        rc = parent.wait(timeout=30)
        time.sleep(0.2)
        check("SIGTERM during a run ends the producers and what they started, and leaves no temporary folder",
              rc == 143 and len(pids()) == 2 and not any(alive(p) for p in pids()) and not os.listdir(temp),
              (rc, pids(), [alive(p) for p in pids()], os.listdir(temp)))
    log = "\n".join([
        "- r1 design: CR-design-1 split the loader — src/a.ts:10 [cat: size] — accepted blocker",
        "- r2 design: CR-design-1 resolved (abc1234)",
        "- r1 design: CR-design-2 name the flag — src/a.ts:40 — accepted follow-up",
        "- NOTICED: src/a.ts:40 — naming — CR-design-2 flag name",
        "- r1 defects: CR-defects-1 guess — src/a.ts:90 — demoted (no trigger)",
        "- NOTICED: src/b.ts:5 — bug — off by one",
        "- NOTICED-FIXED: src/b.ts:6 — def5678 bounds",
        "- NOTICED: src/c.ts:5 — bug — stale cache",
        "- FACT-RULED: noticed src/c.ts:5 — not-a-defect: the caller clears it",
        "- OBJECTION: OBJECTION-design-1 — src/d.ts:3 — should-fix — two readings (r1 design s1)",
        "- FACT-RULED: twin src/e.ts:2 — kept: two owners",
    ])
    docs = [("r1_design_s1", "## CR-1: split the loader\n- Location: src/a.ts:10\n## CR-2: dead branch\n- Location: `src/f.ts:7`\n")]
    table = known_items(log, docs, ["new-clone  src/g.ts:1  copied from h"])
    states = {line.split(" | ")[2]: line.split(" | ")[-1].rstrip(" |") for line in table.splitlines()[4:]}
    check("known-items: one row per raised item, each with its state",
          states == {"src/a.ts:10": "fixed abc1234", "src/a.ts:40": "open", "src/a.ts:90": "dropped",
                     "src/b.ts:5": "fixed def5678", "src/c.ts:5": "ruled: not-a-defect — the caller clears it",
                     "src/d.ts:3": "open", "src/e.ts:2": "ruled: kept — two owners", "src/g.ts:1": "open",
                     "src/f.ts:7": "open"} and len(table.splitlines()) == 4 + len(states), table)
    with tempfile.TemporaryDirectory() as tmp:
        written_lines_selftest(tmp, check)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--dossier", metavar="PATH")
    ap.add_argument("--pr-section", action="store_true", help="print the Markdown the PR description must carry")
    ap.add_argument("--crs", metavar="FILE.md", help="write the open measured facts as a change-request document for the fix round")
    ap.add_argument("--round", type=int, default=1, help="the review round the --crs document is for (default 1)")
    ap.add_argument("--fix-noticed", action="append", default=[], metavar="KEY",
                    help="with --crs: add this `noticed` item, open or pre-existing (PRIOR), to the document (repeatable; `all` takes every open one)")
    ap.add_argument("--out", metavar="FILE.json", help="write every item with its state as JSON")
    ap.add_argument("--log", action="store_true", help="append the summary line to the dossier's Build log")
    ap.add_argument("--self", dest="self_check", action="store_true",
                    help="for the agent that wrote the code: the measured facts on the lines its branch wrote, with no dossier")
    ap.add_argument("--noticed-fixed", action="append", default=[], metavar="TARGET",
                    help="write the NOTICED-FIXED line of a NOTICED item: its location, or a change-request id its line names "
                         "(or, with --doc, a CR-n of that document); repeatable")
    ap.add_argument("--commit", metavar="SHA", help="with --noticed-fixed: the commit of this change that fixed it")
    ap.add_argument("--doc", metavar="FILE.md", help="with --noticed-fixed: the change-request document a CR-n is of")
    ap.add_argument("--no-fix-now", action="append", default=[], metavar="ID",
                    help="write the NOTICED line of a change request ruled follow-up or escalate, from the kept review "
                         "document of --round (e.g. CR-reuse-1); repeatable")
    ap.add_argument("--kind", help="with --no-fix-now: the kind of finding (default: the [cat] of its ledger line, else bug)")
    ap.add_argument("--reviews", metavar="DIR", help="with --no-fix-now: the kept review documents (default <root>/.agent-staging/reviews)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.self_check:
        root = os.path.abspath(args.root or ".")
        try:
            lines, n = self_check(root, args.base or branch_start(root), args.head)
        except (OSError, ValueError) as err:
            print(f"fact_gate: {err}", file=sys.stderr)
            return 2
        print("\n".join(lines))
        return 1 if n else 0
    if args.noticed_fixed or args.no_fix_now:
        if not args.root or not args.dossier:
            print("fact_gate: --root and --dossier are required", file=sys.stderr)
            return 2
        if args.noticed_fixed and not args.commit:
            print("fact_gate: --noticed-fixed needs --commit SHA", file=sys.stderr)
            return 2
        try:
            log = dossier_edit.build_log_text(dossier_edit.split_front_matter(dossier_edit.read_overlaid(args.dossier))[1])
            return (record_fixed if args.noticed_fixed else record_no_fix)(args, log)
        except (OSError, ValueError, dossier_edit.Refused) as err:
            print(f"fact_gate: {err}", file=sys.stderr)
            return 2
    if not args.root or not args.base or not args.dossier:
        print("fact_gate: --root, --base and --dossier are required", file=sys.stderr)
        return 2
    if args.fix_noticed and not args.crs:
        print("fact_gate: --fix-noticed adds an item to the --crs document: give --crs FILE.md", file=sys.stderr)
        return 2
    try:
        text = dossier_edit.read_overlaid(args.dossier)
        res = judge(os.path.abspath(args.root), args.base, args.head, text)
    except (OSError, ValueError, dossier_edit.Refused) as err:
        print(f"fact_gate: {err}", file=sys.stderr)
        return 2
    if args.out:
        write_whole(args.out, json.dumps(res, indent=1))
    if args.pr_section:
        sys.stdout.write(pr_section(res))
        return 1 if is_open(res) else 0
    to_fix, unknown = noticed_to_fix(res, args.fix_noticed)
    if unknown:
        print("fact_gate: --fix-noticed %s names no open or pre-existing `noticed` item of this change. Open: %s"
              % (", ".join(unknown), ", ".join(i["key"] for i in open_noticed(res)) or "none"), file=sys.stderr)
        return 2
    save_known(os.path.abspath(args.root), args.dossier, args.head, res)
    lines, summary = render(res)
    print("\n".join(lines + [summary]))
    if is_open(res):
        print(HELP)
    log_now = dossier_edit.build_log_text(dossier_edit.split_front_matter(text)[1])
    to_log = ([] if GATE_LINE.search(log_now) else [KINDS_LINE]) + [summary]
    n_fixed_lines = len(to_log)
    if args.crs:
        doc, ledger = crs_document(res, args.round, to_fix)
        if doc:
            write_whole(args.crs, doc)
            print("FACT-CRS: %d change request(s) written to %s" % (len(ledger), args.crs))
            to_log += ledger
        else:
            print("FACT-CRS: none (no measured fact is open, and --fix-noticed names no item)")
    if args.log:
        print(dossier_edit.log_or_say(args.dossier, to_log))
    return 1 if is_open(res) else 0


if __name__ == "__main__":
    sys.exit(produce(*sys.argv[2:]) if sys.argv[1:2] == ["--produce"] else main())
