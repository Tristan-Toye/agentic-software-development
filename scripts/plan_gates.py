#!/usr/bin/env python3
"""Scripted checks for the plan-time and PR-time rules that read structure, never prose quality.

Each check returns a list of problem strings (empty = ok). `validate_pipeline.py` turns them into DEFECT lines
(`validate_dossier`, and `--pr-gate`); `plan_mechanics.py ready` reaches them through `validate_pipeline.py --ready`.

The plan-time checks run for a dossier created on or after `SINCE` (front matter `created:`), so a dossier planned
before the rules existed stays valid. They need the lines the rules already require:

  Size:               `## Approach` line, `Size: ~<n> production lines (...), budget <n>`; over the profile's
                      `plan.max_production_lines` it needs a DECIDE row in `## Decisions` that names the size.
                      For a dossier created on or after `REVIEW_SINCE`, while it is still a plan: the estimate is
                      first multiplied by what the repository's finished changes came to against their own
                      estimates (the median of the `SIZE: built` lines, from `HISTORY_MIN` changes on), and an
                      expected size over `OWNER_FACTOR` budgets needs the owner's ruling on that row
                      (`owner <date>: <answer>`), never the planner's own decision.
  Existing surfaces:  `## Approach` line, non-empty; `none` needs `— <reason>`.
  Built-in:           `## Approach` line, `Built-in: <capability> — default: <...>; gap: <...>` or `Built-in: none — <reason>`.
  touches_state:      front matter `true|false`; `true` needs `### State sources` in `## Approach` (see state_problems).
  Registries:         `## Contract` line, needed when the plan adds a table, route, page or permission:
                      `Registries: <path> — <what it lists>; ...` or `Registries: none — <what was grepped>`.
  (unproven):         at `ready`, a `## Contract` line marked `(unproven)` (a dependency failure-path promise with
                      no `PROBE:` output) is a defect.
  frame_review:       with `review.frame_reviewers` not empty, `ready` needs front matter `frame_review: required|not-needed`
                      (`not-needed` needs `frame_review_reason:`); `required` needs a `FRAME-REVIEW (<date>): <handle> —
                      approved|waived by owner` build-log line.

Warnings (`plan_warnings`, never a defect): an `export` member of the contract no `Importers:` line names, and a
behaviour-preserving move whose `## Contract` has no `KEPT: <behaviour> — base <path:line>` line, or a `KEPT:`
line with no `path:line`.

The PR-time checks (`pr_problems`) read the dossier, the PR description and `git diff --numstat`:

  Size line           the description's `Size:` line reports production and test lines apart, within 10 percent of the
                      count made here; over the budget the line says `over budget`. The gate writes the count to
                      the build log beside the plan's estimate (`SIZE: built <n> production lines (estimate <n>,
                      budget <n>)`): that line is the record the Size check of later plans reads.
  Why not the built-in  the section is required when the dossier's `Built-in:` line is not `none`.
  Test ratio          test lines per production line stay within the profile's `plan.max_test_ratio` (default 1.5);
                      over it, the description of the PR that carries the tests says `over ratio` and why.
  Moved criterion     every `MOVED-CRITERION:` build-log line carries the URL of its PR comment.
  Knowledge files     a changed file of the profile's `knowledge` directory has at most 80 lines.
  Measured facts      every item `fact_gate.py` holds has an answer (a suppression the change added, a value list
                      that exists twice, an unused dependency, a helper written a second time, a dropped outcome,
                      a function past the length limit, a `NOTICED:` line in a file of this change, and an
                      `OBJECTION:` line of a review pass), and the description lists what was kept
                      under `## Kept exceptions` and `## Known issues`. For every dossier, old or new: the items
                      come from the code and the build log, not from a line the plan had to write.
  Final head          the newest gate run on the final source tree is green and covered the whole change
                      (`final_run_problems`). The check reads only lines that scripts write: `GATES: run ...`
                      (`run_gates.py --build-log`), `SUITE: ci run ...` (`wait_ci.py --log`) and `SUITE: local ...`
                      (`run_tests.py --build-log`). A sentence in the build log does not answer a red line.
  Review coverage     every pass the shard plan asks for returned complete on every shard (`review_problems`).
                      The check reads the `REVIEW-SHARDS:` line (`review_shards.py --log`) and the `REVIEW-LENS:`
                      lines (`verify_wave.py`, one per return). A build log with no shard plan is a problem
                      for a dossier created on or after `REVIEW_SINCE`, and for any dossier whose passes wrote lines.
  Recurring findings  every kind of finding that the review accepted and that an earlier run already had has a
                      route (`category_problems`, `review_categories.py`): a check that exists, or a tracker issue.
                      A judgement is the owner's, in the profile's `review.judged`. For a dossier created on or
                      after `REVIEW_SINCE`.

Usage: plan_gates.py --selftest
       plan_gates.py size --root DIR [--dossier ID] [--estimate N]   the size record, and where an estimate lands
"""
from __future__ import annotations

import os
import shutil
import re
import statistics
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SINCE = "2026-12-13"
REVIEW_SINCE = "2026-12-18"
DEFAULT_BUDGET = 800
OWNER_FACTOR = 2    # an expected size over this many budgets is the owner's to rule, never the planner's own row
HISTORY_MIN = 5     # finished changes with a measured size before the record corrects an estimate
DEFAULT_TEST_RATIO = 1.5
KNOWLEDGE_MAX_LINES = 80
TOLERANCE = 0.10
WHY_NOT_HEADING = "## Why not the built-in / simplest option"
REASON_RE = re.compile(r"^none\s*[—–-]+\s*\S")
ANCHOR_RE = re.compile(r"[\w./-]+\.\w+:\d+")
URL_RE = re.compile(r"https?://\S+")
SIZE_BUILT = re.compile(r"^\s*-?\s*SIZE: built ([\d,]+) production lines \(estimate ([\d,]+)\b", re.M)
OWNER_RULING = re.compile(r"^(?:owner|approved)\s+\d{4}-\d{2}-\d{2}\b", re.I)


def applies(fm: dict) -> bool:
    """True for a dossier created on or after SINCE; one with no `created:` date is older."""
    return str(fm.get("created") or "") >= SINCE


def line_value(text: str, label: str) -> str | None:
    """The text after `<label>:` on the first line that starts with it (bold or plain), or None."""
    m = re.search(r"^\s*(?:\*\*)?%s:(?:\*\*)?[ \t]*(.*)$" % re.escape(label), text, re.M)
    return m.group(1).strip() if m else None


def decision_rows(decisions: str) -> list[tuple[str, str]]:
    """(kind, whole row text) of each table row of `## Decisions`."""
    rows = []
    for ln in decisions.splitlines():
        if not ln.strip().startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[1] in ("CONFIRM", "DECIDE", "FIX", "FYI"):
            rows.append((cells[1], ln))
    return rows


def ruling_of(row: str) -> str:
    """The `Ruling` cell (the sixth) of one row of `## Decisions`; empty when the row has fewer cells."""
    inner = row.strip()
    inner = inner[1:] if inner.startswith("|") else inner
    inner = inner[:-1] if inner.endswith("|") else inner
    cells = [c.strip() for c in inner.split("|")]
    return cells[5] if len(cells) >= 6 else ""


def _has_decide(decisions: str, pattern: str) -> bool:
    return any(k == "DECIDE" and re.search(pattern, row, re.I) for k, row in decision_rows(decisions))


# ---------------------------------------------------------------------------------------------- plan time


def estimate_of(approach: str) -> int | None:
    """The estimate of the `Size:` line of `## Approach`, in production lines; None when the line states none."""
    m = re.match(r"~?\s*([\d,]+)\b", line_value(approach, "Size") or "")
    return int(m.group(1).replace(",", "")) if m else None


def size_record(root: str, exclude: str | None = None) -> list[float]:
    """Built size over estimated size of every other dossier that records both: the newest `SIZE: built` line of
    its build log, which the PR gate writes from the diff (`size_built_line`)."""
    import review_categories
    record = []
    for text in review_categories.dossier_texts(root, exclude).values():
        found = SIZE_BUILT.findall(text)
        built, estimate = (int(x.replace(",", "")) for x in found[-1]) if found else (0, 0)
        if estimate:
            record.append(built / estimate)
    return record


def size_factor(record: list[float]) -> float:
    """What an estimate is multiplied by before it meets the budget: the median of RECORD. It is 1 while fewer
    than HISTORY_MIN changes are on record, and never under 1 (a record of generous estimates loosens nothing)."""
    return max(1.0, statistics.median(record)) if len(record) >= HISTORY_MIN else 1.0


def size_problems(approach: str, decisions: str, budget: int, record: list[float] | None = None, *,
                  owner_rules: bool = False, ready: bool = False) -> list[str]:
    """The size rule. RECORD (`size_record`) corrects the estimate by what this repository's changes came to.
    OWNER_RULES, for a dossier created on or after REVIEW_SINCE: an expected size over OWNER_FACTOR budgets needs
    the owner's ruling on the row that names the size, and that row says `production lines`. READY: a CONFIRM
    row still waiting for its ruling no longer passes."""
    value = line_value(approach, "Size")
    if value is None:
        return ["## Approach has no `Size:` line (`Size: ~<n> production lines (<per package>), budget <n>`)"]
    n = estimate_of(approach)
    if n is None:
        return [f"`Size:` line does not start with the estimate in lines: {value[:60]!r}"]
    factor = size_factor(record or [])
    expected = round(n * factor)
    if expected <= budget:
        return []
    said = f"`Size:` estimates {n} production lines"
    if factor > 1:
        said += (f". The last {len(record or [])} finished changes of this repository came to {factor:.1f} times "
                 f"their estimate (median), so expect about {expected}")
    if not owner_rules:
        if _has_decide(decisions, r"\bsize\b|\bbudget\b|production lines"):
            return []
        return [f"{said}, over the budget of {budget}, and no DECIDE row in "
                "`## Decisions` names the size: split the dossier, or add the row that says why it stays whole"]
    rows = [(kind, ruling_of(row)) for kind, row in decision_rows(decisions)
            if kind in ("CONFIRM", "DECIDE") and re.search(r"production lines", row, re.I)]
    if expected <= OWNER_FACTOR * budget:
        if rows:
            return []
        return [f"{said}, over the budget of {budget}, and no DECIDE row in `## Decisions` names the size in "
                "production lines: split the dossier, or add the row that says why it stays whole"]
    if any(OWNER_RULING.match(ruling) for _kind, ruling in rows) or (not ready and any(kind == "CONFIRM" for kind, _ in rows)):
        return []
    return [f"{said}, over {OWNER_FACTOR} budgets of {budget}. A change this large stays whole only by the owner's "
            "ruling: split the dossier, or make the row of `## Decisions` that names the size in production lines a "
            "CONFIRM row, put it on the plan's card, and write the answer in its `Ruling` (`owner <date>: <answer>`)"]


def size_built_line(built: int, approach: str, budget: int) -> str | None:
    """The build-log line that records what a change measured beside what its plan estimated; None with no estimate.
    `size_record` reads it for the plans that come after."""
    estimate = estimate_of(approach)
    return None if estimate is None else f"SIZE: built {built} production lines (estimate {estimate}, budget {budget})"


def census_problems(approach: str) -> list[str]:
    value = line_value(approach, "Existing surfaces")
    if value is None or not value:
        return ["## Approach has no `Existing surfaces:` line (what the change extends and what it adds, or `none — <what was searched>`)"]
    if value.lower().startswith("none") and not REASON_RE.match(value):
        return ["`Existing surfaces: none` needs `— <what was searched>`"]
    return []


def builtin_problems(approach: str) -> list[str]:
    value = line_value(approach, "Built-in")
    if value is None or not value:
        return ["## Approach has no `Built-in:` line (`Built-in: <capability> — default: <what it provides>; gap: <what is missing>` or `Built-in: none — <reason>`)"]
    if value.lower().startswith("none"):
        return [] if REASON_RE.match(value) else ["`Built-in: none` needs `— <reason>`"]
    if not (re.search(r"\bdefault:", value, re.I) and re.search(r"\bgap:", value, re.I)):
        return ["a `Built-in:` line that is not `none` names `default:` and `gap:`"]
    return []


def state_sources(approach: str) -> tuple[bool, list[list[str]]]:
    """(the `### State sources` heading exists, its table rows as cells)."""
    m = re.search(r"^###\s+State sources\s*$(.*?)(?=^#{1,3}\s|\Z)", approach, re.M | re.S)
    if not m:
        return False, []
    rows = []
    for ln in m.group(1).splitlines():
        s = ln.strip()
        if s.startswith("|") and not re.fullmatch(r"\|[\s:|-]+\|?", s):
            rows.append([c.strip() for c in s.strip("|").split("|")])
    return True, rows[1:] if rows else []  # the first row is the header


def state_problems(fm: dict, approach: str, decisions: str) -> list[str]:
    """`touches_state: true` needs the inventory; a layered or disagreeing design needs the way-out DECIDE row.

    Table columns: state | kind (stored, derived, derived-new) | where (path:line) | guards that read it."""
    flag = str(fm.get("touches_state") or "").lower()
    if flag not in ("true", "false"):
        return ["front matter needs `touches_state: true|false` (true when the change adds or changes a status, stage, mode or other user-visible state)"]
    if flag == "false":
        return []
    found, rows = state_sources(approach)
    if not found:
        return ["`touches_state: true` needs a `### State sources` section in `## Approach`: every stored field and derived expression for the entity, its parents and children, with `path:line` and the guards that read them"]
    out = []
    if not rows:
        out.append("`### State sources` has no table row (state | kind | where | guards)")
    kinds = []
    for r in rows:
        kind = (r[1] if len(r) > 1 else "").lower()
        kinds.append(kind)
        if kind not in ("stored", "derived", "derived-new"):
            out.append(f"`### State sources` row {r[0][:30]!r}: kind is `stored`, `derived` or `derived-new`, not {kind!r}")
        if not ANCHOR_RE.search(r[2] if len(r) > 2 else ""):
            out.append(f"`### State sources` row {r[0][:30]!r} has no `path:line`")
    guards = line_value(approach, "Guards")
    if guards is None or not re.match(r"(agree|disagree)\b", guards, re.I):
        out.append("`### State sources` ends with `Guards: agree` or `Guards: disagree — <which state blocks what the other allows>`")
    layered = "derived-new" in kinds and kinds.count("stored") >= 2
    disagree = bool(guards) and guards.lower().startswith("disagree")
    if (layered or disagree) and not _has_decide(decisions, r"remodel|layer"):
        out.append("the change derives a new state over two or more stored states, or the guards disagree: "
                   "add a DECIDE row that says `remodel first` (a separate dossier) or why to layer on top")
    return out


def frame_problems(fm: dict, log: str, reviewers: list[str]) -> list[str]:
    """Only for `ready`, and only when the profile lists frame reviewers."""
    if not reviewers:
        return []
    value = str(fm.get("frame_review") or "").lower()
    if value not in ("required", "not-needed"):
        return ["the profile lists `review.frame_reviewers`: front matter needs `frame_review: required|not-needed`"]
    if value == "not-needed":
        return [] if str(fm.get("frame_review_reason") or "").strip() else ["`frame_review: not-needed` needs `frame_review_reason:`"]
    for ln in log.splitlines():
        m = re.search(r"FRAME-REVIEW \(\d{4}-\d{2}-\d{2}\):\s*(\S+)\s*[—–-]+\s*(approved|waived by owner)\b", ln)
        if m and m.group(1).lstrip("@") in [r.lstrip("@") for r in reviewers]:
            return []
    return ["`frame_review: required` needs a build-log line `FRAME-REVIEW (<date>): <handle> — approved` "
            "(or `waived by owner`) from a handle of `review.frame_reviewers`"]


def plan_problems(fm: dict, sec: dict, *, ready: bool, budget: int, reviewers: list[str], root: str | None = None) -> list[str]:
    """Every plan-time problem of one dossier. `sec` maps `## Heading` to its text. With ROOT, the size record of
    the repository corrects the estimate of a dossier that is still a plan: a `ready` dossier passed that check,
    and a record that grew since must not turn it down."""
    if not applies(fm):
        return []
    approach, decisions = sec.get("## Approach", ""), sec.get("## Decisions", "")
    newer = str(fm.get("created") or "") >= REVIEW_SINCE
    record = size_record(root, str(fm.get("id") or "") or None) if root and newer and str(fm.get("status")) != "ready" else []
    out = size_problems(approach, decisions, budget, record, owner_rules=newer, ready=ready)
    out += census_problems(approach) + builtin_problems(approach)
    out += state_problems(fm, approach, decisions)
    out += registry_problems(sec)
    if ready:
        out += unproven_problems(sec)
        out += frame_problems(fm, sec.get("## Build log", ""), reviewers)
    return out


ENUM_ADD_RE = re.compile(r"\b(?:new|adds?|added|introduces?)\s+(?:[\w-]+\s+){0,2}(?:tables?|routes?|pages?|permissions?)\b"
                         r"|\bCREATE TABLE\b|\b(?:pgTable|sqliteTable|mysqlTable)\(", re.I)
MOVE_RE = re.compile(r"behaviou?r[- ]preserving|no behaviou?r change|pure (?:code )?move|without (?:any )?behaviou?r change", re.I)
EXPORT_RE = re.compile(r"^\s*export\s+(?:declare\s+)?(?:default\s+)?(?:async\s+)?(?:abstract\s+)?"
                       r"(?:const|let|function\*?|class|type|interface|enum)\s+([A-Za-z_$][\w$]*)", re.M)


def registry_problems(sec: dict) -> list[str]:
    """A plan that adds a table, route, page or permission names every whole-kind registry (the files that list
    all members of that kind) on one `Registries:` line of `## Contract`."""
    contract = sec.get("## Contract", "")
    if not ENUM_ADD_RE.search(contract + "\n" + sec.get("## Work packages", "")):
        return []
    value = line_value(contract, "Registries")
    if not value:
        return ["the plan adds a table, route, page or permission: `## Contract` needs a `Registries: <path> — <what it lists>; ...` "
                "line (grep a sibling's identifier; every file that holds it as one entry of a list or map is a registry) "
                "or `Registries: none — <what was grepped>`"]
    if value.lower().startswith("none") and not REASON_RE.match(value):
        return ["`Registries: none` needs `— <what was grepped>`"]
    return []


def unproven_problems(sec: dict) -> list[str]:
    """Only for `ready`: a contract line still marked `(unproven)` has no `PROBE:` output."""
    return [f"`## Contract` line `{ln.strip()[:70]}` is marked `(unproven)`: run the probe against the locked version, "
            "add its `PROBE:` output, and drop the mark (or drop the promise)"
            for ln in sec.get("## Contract", "").splitlines() if "(unproven)" in ln]


def export_warnings(sec: dict) -> list[str]:
    """An `export` member of the contract that no `Importers:` line names (or covers with `unused-export ignore`)."""
    contract = sec.get("## Contract", "")
    names = sorted(set(EXPORT_RE.findall(contract)))
    if not names:
        return []
    lines = "\n".join(ln for ln in contract.splitlines() if re.match(r"\s*(?:[-*]\s*)?(?:\*\*)?(Importers|Unused-export ignore):", ln))
    return [f"[unused-export] exported member `{n}` has no non-test importer named: add it to an `Importers: {n} — <production path>` line, "
            f"make it module-local, or name its `Unused-export ignore: {n}`" for n in names
            if not re.search(r"(?<![\w$])%s(?![\w$])" % re.escape(n), lines)]


def move_warnings(sec: dict) -> list[str]:
    """A behaviour-preserving move cites the base body: every `KEPT:` line carries a `path:line`."""
    contract = sec.get("## Contract", "")
    if not MOVE_RE.search(sec.get("## Approach", "")):
        return []
    kept = [ln for ln in contract.splitlines() if re.match(r"\s*(?:[-*]\s*)?(?:\*\*)?KEPT:", ln)]
    if not kept:
        return ["[move-citation] the approach promises no behaviour change but `## Contract` has no `KEPT: <behaviour> — base <path:line>` line"]
    return [f"[move-citation] `{ln.strip()[:70]}` has no base `path:line` citation: a sentence with none is not a promise"
            for ln in kept if not ANCHOR_RE.search(ln)]


def plan_warnings(fm: dict, sec: dict) -> list[str]:
    """Warnings of the plan-time rules (a dossier created on or after SINCE); they never fail the check."""
    if not applies(fm):
        return []
    return export_warnings(sec) + move_warnings(sec)


def moved_criterion_problems(log: str) -> list[str]:
    return [f"`{ln.strip()[:70]}` carries no PR comment URL: post the comment (primary-agents/work-on.md, \"Say where a moved criterion went\") and log its URL"
            for ln in log.splitlines() if "MOVED-CRITERION:" in ln and not URL_RE.search(ln)]


# ---------------------------------------------------------------------------------------------- profile


def profile_values(root: str) -> tuple[int, list[str], str | None]:
    """(plan.max_production_lines, review.frame_reviewers, knowledge dir) of the repository profile; the defaults
    when the profile does not load (validate_pipeline reports a broken profile elsewhere)."""
    try:
        import repo_profile
        p = repo_profile.load(root)
        return int(p["plan"]["max_production_lines"]), list(p["review"]["frame_reviewers"]), p.get("knowledge")
    except Exception:
        return DEFAULT_BUDGET, [], None


def test_ratio(root: str) -> float:
    """plan.max_test_ratio of the repository profile; the default when the profile does not load."""
    try:
        import repo_profile
        return float(repo_profile.load(root)["plan"]["max_test_ratio"])
    except Exception:
        return DEFAULT_TEST_RATIO


# ---------------------------------------------------------------------------------------------- PR time

DOCS_RE = re.compile(r"(\.(md|mdx|rst|txt)$)|(^|/)docs/")
GENERATED_RE = re.compile(r"(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock|Cargo\.lock|poetry\.lock|uv\.lock|go\.sum)$|\.snap$|(^|/)__snapshots__/")


def count_lines(files: list[tuple[str, int, int]]) -> dict[str, int]:
    """Added lines by kind from (path, added, deleted) rows: production, test, docs (lock files and snapshots are not counted)."""
    import review_packet
    out = {"production": 0, "test": 0, "docs": 0}
    for path, added, _deleted in files:
        if GENERATED_RE.search(path):
            continue
        if review_packet.TESTISH.search(path):
            out["test"] += added
        elif DOCS_RE.search(path):
            out["docs"] += added
        else:
            out["production"] += added
    return out


def size_line(counts: dict[str, int], budget: int) -> str:
    """The `Size:` line of the PR description as the diff counts it: the line to paste, so nobody types a count."""
    line = f"Size: +{counts['production']} production, +{counts['test']} test, +{counts['docs']} docs (budget {budget})"
    return line + (", over budget: <the decision row that kept the dossier whole>" if counts["production"] > budget else "")


def size_line_problems(body: str, counts: dict[str, int], budget: int) -> list[str]:
    line = next((ln for ln in body.splitlines() if re.match(r"\s*(?:\*\*)?Size:", ln)), None)
    paste = f". Paste this line: `{size_line(counts, budget)}`"
    if line is None:
        return ["the PR description has no `Size:` line" + paste]
    low = line.lower()
    if "production" not in low or "test" not in low:
        return ["the `Size:` line reports production and test lines apart" + paste]
    m = re.search(r"\+?([\d,]+)\s+production", line)
    out = []
    if m:
        said = int(m.group(1).replace(",", ""))
        if abs(said - counts["production"]) > max(10, TOLERANCE * counts["production"]):
            out.append(f"the `Size:` line says {said} production lines; the diff has {counts['production']}" + paste)
    else:
        out.append("the `Size:` line gives no `+<n> production` count" + paste)
    if counts["production"] > budget and not re.search(r"over (the )?budget", low):
        out.append(f"{counts['production']} production lines is over the budget of {budget}: the `Size:` line says `over budget` and names the decision row that kept the dossier whole")
    return out


def ratio_problems(counts: dict[str, int], ratio: float, body: str) -> list[str]:
    """Test lines per production line against the ratio. COUNTS holds the whole change (functional and tests).
    Over the ratio the description says `over ratio` and gives the reason; no production lines, no ratio."""
    prod, test = counts["production"], counts["test"]
    if prod <= 0 or test <= prod * ratio:
        return []
    if re.search(r"over (the )?ratio", body.lower()):
        return []
    return [f"{test} test lines for {prod} production lines is {test / prod:.1f} per line, over the ratio of {ratio:g} "
            f"(`plan.max_test_ratio`): the description says `over ratio` and why the tests need the lines "
            f"(or cut the tests: table-driven cases, no repeats, no library behaviour)"]


def knowledge_problems(root: str, base: str, head: str, knowledge: str | None) -> list[str]:
    if not knowledge:
        return []
    kdir = knowledge.strip("/") + "/"
    proc = subprocess.run(["git", "-C", root, "diff", "--name-only", "--no-renames", f"{base}..{head}"], capture_output=True, text=True)
    out = []
    for rel in proc.stdout.split():
        if rel.startswith(kdir) and rel.endswith(".md") and os.path.basename(rel) != "README.md":
            try:
                n = len(open(os.path.join(root, rel), encoding="utf-8").read().splitlines())
            except OSError:
                continue
            if n > KNOWLEDGE_MAX_LINES:
                out.append(f"knowledge file {rel} has {n} lines; the limit is {KNOWLEDGE_MAX_LINES} (formats/repo-knowledge.md): trim it or split it by area")
    return out


def fact_problems(root: str, base: str, head: str, dossier_text: str, body: str) -> list[str]:
    """What `fact_gate.py` still holds on this change, and what the description BODY does not show of what was kept."""
    import fact_gate
    return fact_gate.pr_problems(fact_gate.judge(root, base, head, dossier_text), body)


GATES_RUN = re.compile(r"^\s*-?\s*GATES: run (green|red) on ([0-9a-f]{7,40})\b(.*)$")
RUN_SCOPE = re.compile(r";\s*(full list|(?:affected|round check) since ([0-9a-f]{7,40})|part of the list)\s*$")
CI_RUN = re.compile(r"^\s*-?\s*SUITE: ci run (\S+) on ([0-9a-f]{7,40}) — (\d+) failed / (\d+) passed")
LOCAL_RUN = re.compile(r"^\s*-?\s*SUITE: local on ([0-9a-f]{7,40}),.*, (passed|exit \d+); ")
SUITE_RUNNER = re.compile(r"^\s*[-*]?\s*SUITE-RUNNER:\s*(ci|local|stub)\b", re.M)
NO_GATES = re.compile(r"^\s*[-*]?\s*GATES:\s*none\b", re.M)
FINAL_RUN_HOW = ("run the gates over the whole change on the final head: `run_gates.py <gates file> --root <X> --round "
                 "--affected-since <baseline_commit> --round-tests <the new and affected test gates> --build-log <dossier>` "
                 "(or the full list, with no `--round`)")


EVIDENCE_HOW = ("`run_gates.py ... --build-log <dossier>` signs its own line with the key of this machine (`evidence.py keygen`, "
                "once for each machine); a typed line is not evidence")


def evidence_signed(root: str) -> bool:
    """delivery.evidence of the repository profile is `signed`: a local gate run counts only with a signature."""
    try:
        import repo_profile
        return repo_profile.load(root)["delivery"]["evidence"] == "signed"
    except Exception:
        return False


def evidence_problems(log: str, line: str, body: str | None) -> list[str]:
    """What is missing of the signed evidence for the gate run LINE: a good `EVIDENCE:` line in the build LOG, and the
    same line in the PR description BODY (None: no description to read yet)."""
    import evidence
    good, why = evidence.find(log, line)
    if not good:
        return [f"the gate run on the final source tree (`{line}`) has no signed evidence in the build log: {why}. {EVIDENCE_HOW}"]
    if body is not None and not evidence.find(body, line)[0]:
        return ["the PR description does not carry the signed evidence of the gate run on the final source tree: copy the "
                f"`GATES: run` line and its `EVIDENCE:` line from the build log under `## Local verdict` (`{line}`)"]
    return []


def final_run_problems(root: str, base: str, head: str, log: str, body: str | None = None, signed: bool | None = None) -> list[str]:
    """What the build log does not show about the final head. HEAD is the commit whose tree was verified (the tests
    branch under stacked tests). A run counts for HEAD when the commit it names differs from HEAD in no source
    file: a dossier, an ADR or another document committed after the run does not make it stale."""
    import review_signals

    def git(*args: str) -> tuple[int, str]:
        proc = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
        return proc.returncode, proc.stdout

    seen: dict[str, list[str] | None] = {}

    def moved(sha: str) -> list[str] | None:
        """The source files that differ between SHA and HEAD; None when the repository has no such commit."""
        if sha not in seen:
            code, out = git("diff", "--name-only", sha, head, "--")
            seen[sha] = None if code else [p for p in out.splitlines() if p and not review_signals.DOC_PATH.search(p)]
        return seen[sha]

    def on_final(rows: list[tuple]) -> list[tuple]:
        return [r for r in rows if moved(r[0]) == []]

    gates: list[tuple] = []   # (sha, verdict, scope, since, line)
    ci: list[tuple] = []      # (sha, url, failed, passed)
    local: list[tuple] = []   # (sha, verdict)
    for raw in log.splitlines():
        m = GATES_RUN.match(raw)
        if m:
            scope = RUN_SCOPE.search(m.group(3))
            gates.append((m.group(2), m.group(1), scope.group(1) if scope else "", scope.group(2) if scope else None, raw.strip().lstrip("- ")))
            continue
        m = CI_RUN.match(raw)
        if m:
            ci.append((m.group(2), m.group(1), int(m.group(3)), int(m.group(4))))
            continue
        m = LOCAL_RUN.match(raw)
        if m:
            local.append((m.group(1), m.group(2)))
    out: list[str] = []
    ci_here = on_final(ci)
    if ci_here and ci_here[-1][2]:
        out.append(f"the newest CI run on the final source tree has {ci_here[-1][2]} failed check(s) ({ci_here[-1][1]}): fix them, or show with the base's run that the change did not cause them and log that run")
    local_here = on_final(local)
    if local_here and local_here[-1][1] != "passed":
        out.append(f"the newest local suite run on the final source tree ended `{local_here[-1][1]}`: a green run of the same command replaces it, a sentence does not")
    runners = SUITE_RUNNER.findall(log)
    if runners and runners[-1] == "ci" and ci_here and not ci_here[-1][2] and ci_here[-1][3]:
        return out   # CI verified this tree, and the dossier names CI as its runner
    if not gates and NO_GATES.search(log):
        return out   # the dossier recorded that the repository has nothing to gate
    here = on_final(gates)
    if not here:
        if not gates:
            why = "the build log has no `GATES: run` line"
        elif moved(gates[-1][0]) is None:
            why = f"the newest `GATES: run` line names {gates[-1][0]}, a commit this repository does not have"
        else:
            files = moved(gates[-1][0]) or []
            why = (f"no gate run is on the final source tree: the newest is on {gates[-1][0]}, and {len(files)} source file(s) changed after it "
                   f"({', '.join(files[:3])}{', ...' if len(files) > 3 else ''})")
        return out + [f"{why}: {FINAL_RUN_HOW}"]
    sha, verdict, scope, since, line = here[-1]
    if verdict != "green":
        return out + [f"the newest gate run on the final source tree is red (`{line}`): change the code, or the gate's command when it reads files that "
                      "are not part of the change, and run it again; a red gate is not closed by a line that explains it"]
    if evidence_signed(root) if signed is None else signed:
        out += evidence_problems(log, line, body)
    whole = scope == "full list"
    if since and not whole:
        code, fork = git("merge-base", base, head)
        whole = not code and not git("merge-base", "--is-ancestor", since, fork.strip())[0]
    if not whole:
        return out + [f"the newest gate run on the final source tree covered {scope or 'an unknown part of the list'} (`{line}`): {FINAL_RUN_HOW}"]
    return out


def review_problems(fm: dict, log: str) -> list[str]:
    """What the build LOG does not show of the review: a lens pass the shard plan asks for with no complete return.
    A dossier created before REVIEW_SINCE with no review line was built before the shard plan existed, and passes."""
    import review_shards
    required = str(fm.get("created") or "") >= REVIEW_SINCE or bool(re.search(r"^\s*-?\s*REVIEW-LENS: ", log, re.M))
    return review_shards.coverage_problems(log, required)


def category_problems(root: str, fm: dict, dossier_text: str) -> list[str]:
    """A kind of review finding that an earlier run already had, with no check and no route for it
    (`review_categories.py`). A dossier created before REVIEW_SINCE was built when that step counted by slug, and passes."""
    if str(fm.get("created") or "") < REVIEW_SINCE:
        return []
    import review_categories
    return review_categories.problems(root, dossier_text, str(fm.get("id") or "") or None)


def pr_problems(root: str, base: str, head: str, fm: dict, sec: dict, body: str,
                tests_head: str | None = None, tests_body: str | None = None, dossier_text: str | None = None) -> list[str]:
    """The PR-time problems. The Size, Built-in and ratio checks apply to a dossier created on or after SINCE.
    Stacked tests (`delivery.tests_pr`): BODY is the functional PR's, TESTS_HEAD the tests branch (it carries
    both), TESTS_BODY the tests PR's description, where the ratio reason belongs. DOSSIER_TEXT (the whole
    dossier) turns on the checks that read the build log: measured facts, the final head, the review coverage
    and the kinds of finding that recur."""
    import review_packet
    budget, _reviewers, knowledge = profile_values(root)
    out = moved_criterion_problems(sec.get("## Build log", ""))
    out += knowledge_problems(root, base, head, knowledge)
    if dossier_text is not None:
        out += fact_problems(root, base, head, dossier_text, body)
        out += final_run_problems(root, base, tests_head or head, sec.get("## Build log", ""),
                                  body="\n".join(b for b in (body, tests_body) if b))
        out += review_problems(fm, sec.get("## Build log", ""))
        out += category_problems(root, fm, dossier_text)
    if applies(fm):
        counts = count_lines(review_packet.diff_files(root, base, head))
        out += size_line_problems(body, counts, budget)
        whole = count_lines(review_packet.diff_files(root, base, tests_head)) if tests_head else counts
        out += ratio_problems(whole, test_ratio(root), tests_body if tests_head and tests_body is not None else body)
        builtin = line_value(sec.get("## Approach", ""), "Built-in")
        if builtin and not builtin.lower().startswith("none") and WHY_NOT_HEADING not in body:
            out.append(f"the dossier records a built-in decision (`Built-in:`): the PR description opens with `{WHY_NOT_HEADING}`")
    return out


def built_line(root: str, base: str, head: str, fm: dict, sec: dict) -> str | None:
    """The `SIZE: built ...` line of a change (`size_built_line`), measured from the diff as the Size check
    measures it; None for a dossier with no estimate to set it beside."""
    import review_packet
    if not applies(fm):
        return None
    built = count_lines(review_packet.diff_files(root, base, head))["production"]
    return size_built_line(built, sec.get("## Approach", ""), profile_values(root)[0])


# ---------------------------------------------------------------------------------------------- selftest


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("PASS  " if ok else "FAIL  ") + name)
        if not ok:
            bad.append(name + (f" — {detail}" if detail else ""))

    good_approach = ("Use the default.\n\nExisting surfaces: extends the approval card.\n"
                     "Built-in: none — the framework has no such thing.\nSize: ~300 production lines (P1 300), budget 800\n")
    check("a complete approach passes", not size_problems(good_approach, "", 800) + census_problems(good_approach) + builtin_problems(good_approach))
    check("no Size line", len(size_problems("x", "", 800)) == 1)
    check("a Size line with no number", len(size_problems("Size: big", "", 800)) == 1)
    over = "Size: ~1200 production lines (P1 1200), budget 800"
    check("over budget with no DECIDE row", len(size_problems(over, "", 800)) == 1)
    row = "| DR-2 | DECIDE | one dossier at ~1200 production lines | a split breaks the schema | — | |"
    check("over budget with a DECIDE row naming the size", not size_problems(over, row, 800))
    check("a CONFIRM row is not the way out", len(size_problems(over, row.replace("DECIDE", "CONFIRM"), 800)) == 1)
    check("under budget passes", not size_problems("Size: ~800 production lines", "", 800))

    # The record of built sizes and the owner's ruling (a dossier created on or after REVIEW_SINCE).
    record = [1.0, 2.0, 2.4, 2.6, 3.0]
    check("size: the record corrects by its median, from five changes on", size_factor(record) == 2.4 and size_factor(record[:4]) == 1.0)
    check("size: a record of generous estimates loosens nothing", size_factor([0.5] * 6) == 1.0)
    small = "Size: ~500 production lines (P1 500), budget 800"
    got = size_problems(small, "", 800, record, owner_rules=True)
    check("size: an estimate within the budget is over it by the record",
          len(got) == 1 and "5 finished changes" in got[0] and "2.4 times" in got[0] and "expect about 1200" in got[0], str(got))
    check("size: within two budgets the planner's own row keeps the change whole", not size_problems(small, row, 800, record, owner_rules=True))
    check("size: a row about another size is no size row",
          len(size_problems(small, "| R-BOUNDS | DECIDE | page size 500, inside the request budget | cap | — | — |", 800, record, owner_rules=True)) == 1)
    large = "Size: ~900 production lines (P1 900), budget 800"
    got = size_problems(large, row, 800, record, owner_rules=True)
    check("size: over two budgets the planner's own row is not enough", len(got) == 1 and "only by the owner's ruling" in got[0], str(got))
    asked = "| DR-2 | CONFIRM | one dossier at ~900 production lines | a split breaks the schema | once the build starts | — |"
    check("size: a CONFIRM row waits for the plan's card, until `ready`",
          not size_problems(large, asked, 800, record, owner_rules=True) and len(size_problems(large, asked, 800, record, owner_rules=True, ready=True)) == 1)
    ruled = asked.replace("| — |", "| owner 2026-12-18: a, keep it whole |")
    check("size: the owner's ruling keeps it whole, on a CONFIRM row and on a DECIDE row",
          not size_problems(large, ruled, 800, record, owner_rules=True, ready=True)
          and not size_problems(large, ruled.replace("CONFIRM", "DECIDE"), 800, record, owner_rules=True, ready=True))
    check("size: `owner may overturn` in the trigger cell is no ruling",
          len(size_problems(large, "| DR-2 | DECIDE | one dossier at ~900 production lines | why | owner may overturn it ||", 800, record, owner_rules=True, ready=True)) == 1
          and ruling_of("| DR-2 | DECIDE | c | w | owner 2026-12-18: x ||") == "")
    check("size: with no record, two budgets by the estimate alone need the owner too",
          len(size_problems("Size: ~1700 production lines, budget 800", row, 800, [], owner_rules=True)) == 1
          and not size_problems("Size: ~1600 production lines, budget 800", row, 800, [], owner_rules=True))
    check("size: the build-log line of a built change", size_built_line(2180, "Size: ~815 production lines, budget 800", 800)
          == "SIZE: built 2180 production lines (estimate 815, budget 800)" and size_built_line(5, "no line", 800) is None)
    with tempfile.TemporaryDirectory() as td:
        folder = os.path.join(td, ".discovery", "dossiers")
        os.makedirs(folder)
        for i, built in enumerate((500, 1000, 1200, 1300, 1500), 1):
            with open(os.path.join(folder, f"W-00{i}-x.md"), "w", encoding="utf-8") as fh:
                fh.write(f"---\nid: W-00{i}\n---\n## Build log\n- SIZE: built 9 production lines (estimate 500, budget 800)\n"
                         f"- SIZE: built {built} production lines (estimate 500, budget 800)\n")
        with open(os.path.join(folder, "W-006-x.md"), "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-006\n---\n## Build log\n- SIZE: built 9000 production lines (estimate 500, budget 800)\n- GATES: none\n")
        check("size: the record reads the newest line of every other dossier", sorted(size_record(td, "W-006")) == record, str(sorted(size_record(td, "W-006"))))
        plan = {"## Approach": "Existing surfaces: none — x\nBuilt-in: none — x\n" + small + "\n", "## Decisions": "", "## Build log": ""}
        new_fm = {"id": "W-006", "created": REVIEW_SINCE, "touches_state": "false", "status": "planned"}
        got = plan_problems(new_fm, plan, ready=False, budget=800, reviewers=[], root=td)
        check("size: a plan meets the record of its repository", len(got) == 1 and "expect about 1200" in got[0], str(got))
        check("size: a `ready` dossier passed that check, and a record that grew does not turn it down",
              not plan_problems(dict(new_fm, status="ready"), plan, ready=True, budget=800, reviewers=[], root=td))
        check("size: a dossier planned before the record existed keeps the first rule",
              not plan_problems(dict(new_fm, created=SINCE), plan, ready=False, budget=800, reviewers=[], root=td))
    check("census: line missing", len(census_problems("x")) == 1)
    check("census: empty line", len(census_problems("Existing surfaces:\n")) == 1)
    check("census: none with a reason", not census_problems("Existing surfaces: none — searched the UI for approval cards"))
    check("census: bare none", len(census_problems("Existing surfaces: none")) == 1)
    check("built-in: missing", len(builtin_problems("x")) == 1)
    check("built-in: default and gap", not builtin_problems("Built-in: lockout — default: auth lib locks after 5; gap: none per ip"))
    check("built-in: no gap", len(builtin_problems("Built-in: lockout — default: auth lib locks")) == 1)
    check("built-in: bare none", len(builtin_problems("Built-in: none")) == 1)

    fm = {"touches_state": "true"}
    inv = ("### State sources\n\n| state | kind | where | guards |\n|---|---|---|---|\n"
           "| rfqs.lifecycleStatus | stored | db/schema.ts:10 | edit.ts:5 |\n"
           "| chats.archivedAt | stored | db/schema.ts:40 | edit.ts:9 |\n"
           "| rfqOutcome | derived-new | lib/outcome.ts:1 | none |\n\nGuards: agree\n")
    check("state: no flag", len(state_problems({}, "x", "")) == 1)
    check("state: false needs nothing", not state_problems({"touches_state": "false"}, "x", ""))
    check("state: true without the section", len(state_problems(fm, "x", "")) == 1)
    check("state: a layered state needs the DECIDE row", len(state_problems(fm, inv, "")) == 1)
    way = "| DR-3 | DECIDE | remodel first, in a separate dossier | the states contradict | — | |"
    check("state: the remodel DECIDE row is the way out", not state_problems(fm, inv, way))
    one = inv.replace("| chats.archivedAt | stored | db/schema.ts:40 | edit.ts:9 |\n", "")
    check("state: one stored state needs no row", not state_problems(fm, one, ""))
    check("state: disagreeing guards need the row", len(state_problems(fm, one.replace("Guards: agree", "Guards: disagree — archive blocks edit, close does not"), "")) == 1)
    check("state: a row with no path:line", any("path:line" in p for p in state_problems(fm, inv.replace("db/schema.ts:10", "db"), way)))
    check("state: a bad kind", any("kind" in p for p in state_problems(fm, inv.replace("derived-new", "computed"), way)))
    check("state: missing Guards line", any("Guards" in p for p in state_problems(fm, inv.replace("\nGuards: agree\n", ""), way)))

    rv = ["rik"]
    log = "- FRAME-REVIEW (2026-12-13): rik — approved\n"
    check("frame: no reviewers, no rule", not frame_problems({}, "", []))
    check("frame: reviewers and no field", len(frame_problems({}, "", rv)) == 1)
    check("frame: not-needed without a reason", len(frame_problems({"frame_review": "not-needed"}, "", rv)) == 1)
    check("frame: not-needed with a reason", not frame_problems({"frame_review": "not-needed", "frame_review_reason": "a bug fix"}, "", rv))
    check("frame: required without the log line", len(frame_problems({"frame_review": "required"}, "", rv)) == 1)
    check("frame: required, approved", not frame_problems({"frame_review": "required"}, log, rv))
    check("frame: required, waived by owner", not frame_problems({"frame_review": "required"}, log.replace("approved", "waived by owner"), rv))
    check("frame: changes is not a pass", len(frame_problems({"frame_review": "required"}, log.replace("approved", "changes"), rv)) == 1)
    check("frame: another handle is not the reviewer", len(frame_problems({"frame_review": "required"}, log.replace("rik", "bob"), rv)) == 1)

    sec = {"## Approach": "x", "## Decisions": "", "## Build log": ""}
    check("an older dossier is exempt", not plan_problems({"created": "2026-12-12"}, sec, ready=True, budget=800, reviewers=rv))
    check("a dossier with no created date is exempt", not plan_problems({}, sec, ready=True, budget=800, reviewers=rv))
    check("a new dossier is held to every line", len(plan_problems({"created": SINCE, "touches_state": "false"}, sec, ready=False, budget=800, reviewers=[])) == 3)
    check("frame review only at ready", not frame_problems_at(False))

    reg_sec = {"## Contract": "New table `chat_drafts` in db/schema.ts.\n", "## Work packages": ""}
    check("registries: a new table with no line", len(registry_problems(reg_sec)) == 1)
    check("registries: a Registries line passes", not registry_problems({"## Contract": reg_sec["## Contract"] + "Registries: db/seed.ts — every table\n"}))
    check("registries: none needs a reason", len(registry_problems({"## Contract": reg_sec["## Contract"] + "Registries: none\n"})) == 1)
    check("registries: none with a reason passes", not registry_problems({"## Contract": reg_sec["## Contract"] + "Registries: none — grepped `drafts`, one hit\n"}))
    check("registries: a plan adding no member needs none", not registry_problems({"## Contract": "Renames `flush`.\n"}))
    check("registries: a new route in the packages counts", len(registry_problems({"## Contract": "x", "## Work packages": "adds a new settings page"})) == 1)
    check("registries: reached by plan_problems", any("Registries" in p for p in plan_problems(
        {"created": SINCE, "touches_state": "false"}, {**sec, **reg_sec}, ready=False, budget=800, reviewers=[])))
    probe = {"## Contract": "Returns the typed error.\nThe broker refusal surfaces from `publish` (unproven)\n"}
    check("unproven: a marked line is named", len(unproven_problems(probe)) == 1)
    check("unproven: a probed line passes", not unproven_problems({"## Contract": "PROBE: publish -> Ok(()) on enqueue (async-nats 0.38)\n"}))
    check("unproven: only a ready check refuses", not any("unproven" in p for p in plan_problems(
        {"created": SINCE, "touches_state": "false"}, {**sec, **probe}, ready=False, budget=800, reviewers=[]))
          and any("unproven" in p for p in plan_problems({"created": SINCE, "touches_state": "false"}, {**sec, **probe}, ready=True, budget=800, reviewers=[])))
    exp = {"## Contract": "```ts\nexport const PAGE_SIZE = 20;\nexport function load(): void;\n```\nImporters: load — src/app/page.ts\n"}
    got = export_warnings(exp)
    check("exports: a member with no importer is named, one with an importer is not", len(got) == 1 and "PAGE_SIZE" in got[0], str(got))
    check("exports: an ignore line covers a member", not export_warnings({"## Contract": exp["## Contract"] + "Unused-export ignore: PAGE_SIZE — read by tests only\n"}))
    check("exports: a contract with no export is silent", not export_warnings({"## Contract": "def load(): ..."}))
    mv = {"## Approach": "A pure move. No behaviour changes.", "## Contract": "KEPT: retire first, then register — base src/old.rs:40\nKEPT: error text unchanged\n"}
    got = move_warnings(mv)
    check("move: a KEPT line with no citation is named", len(got) == 1 and "error text" in got[0], str(got))
    check("move: no KEPT line at all", len(move_warnings({**mv, "## Contract": "x"})) == 1)
    check("move: a dossier that is no move is silent", not move_warnings({"## Approach": "Add a flag.", "## Contract": "x"}))
    check("move: warnings reach plan_warnings only for a new dossier", len(plan_warnings({"created": SINCE}, mv)) == 1 and not plan_warnings({"created": "2026-12-12"}, mv))

    check("moved criterion without a URL", len(moved_criterion_problems("- MOVED-CRITERION: 19 → W-012\n")) == 1)
    check("moved criterion with a URL", not moved_criterion_problems("- MOVED-CRITERION: 19 → W-012 — https://github.com/o/r/pull/5#issuecomment-1\n"))
    check("no moved criterion", not moved_criterion_problems("- started\n"))

    files = [("src/a.ts", 500, 3), ("src/a.test.ts", 200, 0), ("docs/x.md", 30, 0), ("pnpm-lock.yaml", 900, 1), ("web/b.tsx", 400, 10)]
    counts = count_lines(files)
    check("count: production, test, docs apart; lock files out", counts == {"production": 900, "test": 200, "docs": 30}, str(counts))
    body = "Size: +900 production, +200 test, +30 docs (budget 800) — over budget: DR-2 keeps one dossier\n"
    check("size line: right and over budget says so", not size_line_problems(body, counts, 800))
    check("size line: missing", len(size_line_problems("x", counts, 800)) == 1)
    check("size line: the refusal carries the line to paste, counted from the diff",
          f"Paste this line: `Size: +{counts['production']} production, +{counts['test']} test, +{counts['docs']} docs (budget 800)"
          in size_line_problems("x", counts, 800)[0], size_line_problems("x", counts, 800)[0])
    check("size line: wrong count", any("diff has" in p for p in size_line_problems(body.replace("+900", "+300"), counts, 800)))
    check("size line: over budget unsaid", any("over the budget" in p for p in size_line_problems(body.split(" —")[0], counts, 800)))
    check("ratio: within", not ratio_problems({"production": 100, "test": 150, "docs": 0}, 1.5, "x"))
    check("ratio: over, unsaid", len(ratio_problems({"production": 100, "test": 151, "docs": 0}, 1.5, "x")) == 1)
    check("ratio: over, said", not ratio_problems({"production": 100, "test": 400, "docs": 0}, 1.5, "Size: ... over ratio: a parser with 40 cases"))
    check("ratio: no production lines, no ratio", not ratio_problems({"production": 0, "test": 50, "docs": 0}, 1.5, "x"))
    check("size line: no test split", len(size_line_problems("Size: +900 production", counts, 800)) == 1)

    with tempfile.TemporaryDirectory() as td:
        def git(*a: str) -> None:
            subprocess.run(["git", "-C", td, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
        git("init", "-q")
        os.makedirs(os.path.join(td, "know"))
        open(os.path.join(td, "know", "a.md"), "w").write("x\n")
        git("add", "-A"); git("commit", "-qm", "base")
        base = subprocess.run(["git", "-C", td, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        open(os.path.join(td, "know", "a.md"), "w").write("fact\n" * 90)
        open(os.path.join(td, "know", "b.md"), "w").write("fact\n" * 10)
        git("add", "-A"); git("commit", "-qm", "head")
        got = knowledge_problems(td, base, "HEAD", "know")
        check("knowledge: only the file over 80 lines is named", len(got) == 1 and "know/a.md" in got[0], str(got))
        check("knowledge: no knowledge dir, no check", not knowledge_problems(td, base, "HEAD", None))
        dossier_sec = {"## Approach": good_approach.replace("none — the framework has no such thing", "lockout — default: locks; gap: per ip"), "## Build log": ""}
        os.makedirs(os.path.join(td, "src"))
        open(os.path.join(td, "src", "x.py"), "w").write("a\n" * 20)
        git("add", "-A"); git("commit", "-qm", "code")
        head_fm = {"created": SINCE}
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, "Size: +20 production, +0 test, +100 docs (budget 800)\n")
        check("pr: a built-in decision needs the why-not section", any("Why not" in p for p in got), str(got))
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, WHY_NOT_HEADING + "\n\nSize: +20 production, +0 test, +100 docs (budget 800)\n")
        check("pr: section and size line present", not got, str(got))
        os.makedirs(os.path.join(td, "tests"), exist_ok=True)
        open(os.path.join(td, "tests", "x.test.py"), "w").write("t\n" * 60)
        git("add", "-A"); git("commit", "-qm", "tests")
        ok_body = WHY_NOT_HEADING + "\n\nSize: +20 production, +60 test, +100 docs (budget 800)\n"
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, ok_body)
        check("pr: tests over the ratio need the reason", any("ratio" in p for p in got), str(got))
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, ok_body + "over ratio: a table of 40 cases\n")
        check("pr: the reason clears it", not got, str(got))
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, ok_body, tests_head="HEAD", tests_body="Tests for #1: 60 lines\n")
        check("pr: stacked, the reason belongs in the tests PR", any("ratio" in p for p in got), str(got))
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, ok_body, tests_head="HEAD", tests_body="over ratio: a table of 40 cases\n")
        check("pr: stacked, the tests PR gives it", not got, str(got))
        check("pr: an older dossier skips size and built-in", not pr_problems(td, base, "HEAD", {"created": "2026-01-01"}, dossier_sec, "x"), "")
        check("pr: the built size is measured from the diff, tests and docs apart, beside the plan's estimate",
              built_line(td, base, "HEAD", head_fm, dossier_sec) == "SIZE: built 20 production lines (estimate 300, budget 800)"
              and built_line(td, base, "HEAD", {"created": "2026-01-01"}, dossier_sec) is None, str(built_line(td, base, "HEAD", head_fm, dossier_sec)))
        def rev(name: str = "HEAD") -> str:
            return subprocess.run(["git", "-C", td, "rev-parse", "--short=12", name], capture_output=True, text=True).stdout.strip()
        before = rev()
        open(os.path.join(td, "src", "y.ts"), "w").write("// eslint-disable-next-line no-console\nconsole.log(1)\n")
        git("add", "-A"); git("commit", "-qm", "a suppression")
        final = rev()
        os.makedirs(os.path.join(td, "docs"))
        open(os.path.join(td, "docs", "adr.md"), "w").write("a decision\n")
        git("add", "-A"); git("commit", "-qm", "a document after the last run")

        def final_run(*log: str) -> list[str]:
            return final_run_problems(td, base, "HEAD", "".join("- %s\n" % l for l in log))
        green = "GATES: run green on %s — 12 passed, 0 failed, 1 skipped (4 reused); " % final
        got = final_run()
        check("final head: no gate run is a problem, and it names the command", len(got) == 1 and "has no `GATES: run` line" in got[0] and "--affected-since <baseline_commit>" in got[0], str(got))
        check("final head: a dossier that recorded no gates needs no run", not final_run("GATES: none — the repository has no CI"))
        check("final head: a green full run, and only a document committed after it", not final_run(green + "full list"))
        got = final_run("GATES: run green on %s — 12 passed, 0 failed, 0 skipped; full list" % before)
        check("final head: a run before the last source change is stale, and the changed file is named",
              len(got) == 1 and "no gate run is on the final source tree: the newest is on %s, and 1 source file(s) changed after it (src/y.ts)" % before in got[0], str(got))
        red = "GATES: run red on %s — 12 passed, 1 failed, 0 skipped (7 reused); round check since %s" % (final, base[:12])
        got = final_run(red, "GATE-NOISE: the format gate is red only on the staging files, not a code defect")
        check("final head: a red run is not closed by a line that explains it", len(got) == 1 and "is red" in got[0] and "not closed by a line that explains it" in got[0], str(got))
        check("final head: the newest run on the tree decides", not final_run(red, green + "full list") and len(final_run(green + "full list", red)) == 1)
        check("final head: a round check over the whole change counts", not final_run(green + "round check since " + base[:12]) and not final_run(green + "affected since " + base[:12]))
        got = final_run(green + "round check since " + before)
        check("final head: a round check since a commit of the branch covers one round only", len(got) == 1 and "covered round check since " + before in got[0], str(got))
        got = final_run(green + "part of the list")
        check("final head: a part of the list is not the whole change", len(got) == 1 and "covered part of the list" in got[0], str(got))
        got = final_run(green.rstrip("; "))
        check("final head: a line that names no scope is not taken as the whole change", len(got) == 1 and "an unknown part of the list" in got[0], str(got))
        got = final_run("GATES: run green on 0123456789ab — 1 passed, 0 failed, 0 skipped; full list")
        check("final head: an unknown commit is named", len(got) == 1 and "a commit this repository does not have" in got[0], str(got))
        ci_green = "SUITE: ci run https://github.com/o/r/actions/runs/7 on %s — 0 failed / 3 passed" % final
        check("final head: under the ci runner a CI run with passed checks on the tree stands in",
              not final_run("SUITE-RUNNER: ci — .github/workflows/ci.yml, on pull_request; push and draft PR: yes", ci_green))
        check("final head: under the stub runner CI does not stand in for the gates",
              len(final_run("SUITE-RUNNER: stub — profile; target feature/x; integrated verdict deferred", ci_green)) == 1)
        hollow = ci_green.replace("3 passed", "0 passed") + "; no check ran: not a verdict"
        check("final head: a CI run in which no check passed verifies nothing",
              len(final_run("SUITE-RUNNER: ci — .github/workflows/ci.yml, on pull_request; push and draft PR: yes", hollow)) == 1)
        got = final_run(green + "full list", ci_green.replace("0 failed", "2 failed"))
        check("final head: a failed CI check on the tree is a problem under every runner", len(got) == 1 and "2 failed check(s)" in got[0], str(got))
        import evidence
        if shutil.which("ssh-keygen"):
            old_keys = os.environ.get("ASD_KEYS_DIR")
            os.environ["ASD_KEYS_DIR"] = os.path.join(td, ".keys")
            try:
                stmt = green + "full list"
                got = final_run_problems(td, base, "HEAD", "- %s\n" % stmt, signed=True)
                check("evidence: under `signed` a gate line with no signature is a problem, and it names keygen",
                      len(got) == 1 and "has no signed evidence in the build log" in got[0] and "evidence.py keygen" in got[0], str(got))
                check("evidence: without `signed` the same line passes", not final_run_problems(td, base, "HEAD", "- %s\n" % stmt, signed=False))
                evidence.keygen()
                ev = evidence.sign(stmt) or ""
                check("evidence: the signed line of the run clears it", not final_run_problems(td, base, "HEAD", "- %s\n- %s\n" % (stmt, ev), signed=True))
                got = final_run_problems(td, base, "HEAD", "- %s\n- %s\n" % (stmt, ev.replace("12 passed", "13 passed")), signed=True)
                check("evidence: a signature for other counts does not clear it", len(got) == 1 and "no signed evidence" in got[0], str(got))
                got = final_run_problems(td, base, "HEAD", "- %s\n- %s\n" % (stmt, ev), body="## Summary\n", signed=True)
                check("evidence: the PR description carries the same line", len(got) == 1 and "## Local verdict" in got[0], str(got))
                check("evidence: a description with both lines passes",
                      not final_run_problems(td, base, "HEAD", "- %s\n- %s\n" % (stmt, ev), body="## Local verdict\n\n%s\n%s\n" % (stmt, ev), signed=True))
            finally:
                if old_keys is None:
                    os.environ.pop("ASD_KEYS_DIR", None)
                else:
                    os.environ["ASD_KEYS_DIR"] = old_keys
        local_red = "SUITE: local on %s, base unknown — 5 passed, 3 failed, 0 skipped, exit 1; /tmp/s.log" % final
        got = final_run(green + "full list", local_red)
        check("final head: a red local suite run on the tree is a problem", len(got) == 1 and "ended `exit 1`" in got[0], str(got))
        check("final head: a green run of the suite after it clears that", not final_run(green + "full list", local_red, local_red.replace("3 failed", "0 failed").replace("exit 1", "passed")))
        check("final head: the tests branch is the verified tree when the tests are stacked",
              len(final_run_problems(td, base, before, "- %sfull list\n" % green)) == 1 and not final_run_problems(td, base, final, "- %sfull list\n" % green))
        dossier_sec["## Build log"] = "- %sfull list\n" % green
        old_fm = {"created": "2026-01-01"}
        text = "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- NOTICED: src/x.py:3 — bug — the loop drops the last row\n"
        got = pr_problems(td, base, "HEAD", old_fm, dossier_sec, "x", dossier_text=text)
        check("pr: an open measured fact and an open NOTICED item stop the PR, for an older dossier too",
              len(got) == 1 and "2 open item(s)" in got[0], str(got))
        ruled = (text + "- FACT-RULED: suppression src/y.ts no-console — rule-misfit: the script prints its result on purpose\n"
                 "- OWNER-RULING (2026-12-14): repo.W-1.Q1 — keep the loop, the last row is a header\n"
                 "- FACT-RULED: noticed src/x.py:3 — owner-accepted: repo.W-1.Q1 the last row is a header\n")
        got = pr_problems(td, base, "HEAD", old_fm, dossier_sec, "x", dossier_text=ruled)
        check("pr: what was kept must be in the description", len(got) == 2 and "## Kept exceptions" in got[0] and "## Known issues" in got[1], str(got))
        import fact_gate
        shown = fact_gate.pr_section(fact_gate.judge(td, base, "HEAD", ruled))
        check("pr: the pasted sections clear it", not pr_problems(td, base, "HEAD", old_fm, dossier_sec, "x\n\n" + shown, dossier_text=ruled), shown)
        check("pr: without the dossier text the facts are not judged", not pr_problems(td, base, "HEAD", old_fm, dossier_sec, "x"))
        dossier_sec["## Build log"] = "- %s\n" % red
        got = pr_problems(td, base, "HEAD", old_fm, dossier_sec, "x\n\n" + shown, dossier_text=ruled)
        check("pr: a red newest gate run stops the PR, for an older dossier too", len(got) == 1 and "is red" in got[0], str(got))
        plan_line = "- REVIEW-SHARDS: 1 shard, 2 files, 9 added lines (limit 25 files, 1500 lines); security s1; ux none; passes defects design\n"
        lenses = "".join("- REVIEW-LENS: r1 %s s1 — PASS, 0 requests, 0 unreached\n" % lens for lens in ("defects", "design"))
        dossier_sec["## Build log"] = "- %sfull list\n" % green + plan_line + lenses
        check("pr: a review that returned complete on every shard is no problem",
              not pr_problems(td, base, "HEAD", old_fm, dossier_sec, "x\n\n" + shown, dossier_text=ruled))
        dossier_sec["## Build log"] = "- %sfull list\n" % green + plan_line + lenses.replace("- REVIEW-LENS: r1 design s1 — PASS, 0 requests, 0 unreached\n", "")
        got = pr_problems(td, base, "HEAD", old_fm, dossier_sec, "x\n\n" + shown, dossier_text=ruled)
        check("pr: a pass the shard plan asks for with no return stops the PR, for an older dossier too",
              len(got) == 1 and "design s1 (no return in the build log)" in got[0], str(got))
        check("pr: without the dossier text the review is not judged", not pr_problems(td, base, "HEAD", old_fm, dossier_sec, "x"))
    check("review: a dossier built before the shard plan existed passes with no review line", not review_problems({"created": "2026-12-17"}, "- GATES: none\n"))
    check("review: a newer dossier needs the shard plan", len(review_problems({"created": REVIEW_SINCE}, "- GATES: none\n")) == 1
          and "no `REVIEW-SHARDS:` line" in review_problems({"created": REVIEW_SINCE}, "- GATES: none\n")[0])
    check("review: lens lines with no shard plan are a problem for an older dossier too",
          len(review_problems({"created": "2026-12-01"}, "- REVIEW-LENS: r1 style — PASS, 0 requests, 0 unreached\n")) == 1)
    check("review: a change with no file to review owes no lens", not review_problems({"created": REVIEW_SINCE}, "- REVIEW-SHARDS: none — no file to review among the 2 changed files (docs 2)\n"))

    with tempfile.TemporaryDirectory() as td:
        folder = os.path.join(td, ".discovery", "dossiers")
        os.makedirs(folder)
        finding = "- r1 performance: CR-performance-1 bound the query — a.ts:3 [cat: unbounded-query] — accepted blocker\n"
        with open(os.path.join(folder, "W-001-a.md"), "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-001\ncreated: 2026-12-01\n---\n## Build log\n" + finding)
        text = "---\nid: W-002\ncreated: %s\n---\n## Build log\n%s" % (REVIEW_SINCE, finding)
        with open(os.path.join(folder, "W-002-b.md"), "w", encoding="utf-8") as fh:
            fh.write(text)
        new_fm = {"id": "W-002", "created": REVIEW_SINCE}
        got = category_problems(td, new_fm, text)
        check("categories: a kind of finding that an earlier run had, with no route, stops the PR",
              len(got) == 1 and "the review found `unbounded-query` again (1 in this run, 1 earlier run)" in got[0], str(got))
        check("categories: a route answers it", not category_problems(td, new_fm, text + "- CHECKER-GATE: unbounded-query runs=2 -> tracked ENG-77 a lint rule for a query with no limit\n"))
        check("categories: a judgement in the build log does not", len(category_problems(td, new_fm, text + "- CHECKER-GATE: unbounded-query runs=2 -> judgement: it needs a reader\n")) == 2)
        check("categories: an older dossier is exempt", not category_problems(td, {"id": "W-002", "created": "2026-12-17"}, text))

    print(f"selftest: {len(bad)} failure(s)")
    for b in bad:
        print("  FAIL", b)
    return 1 if bad else 0


def frame_problems_at(ready: bool) -> list[str]:
    fm = {"created": SINCE, "touches_state": "false"}
    sec = {"## Approach": ("Existing surfaces: none — x\nBuilt-in: none — x\nSize: ~1 production lines\n"), "## Decisions": "", "## Build log": ""}
    return plan_problems(fm, sec, ready=ready, budget=800, reviewers=["rik"])


def size_report(root: str, exclude: str | None, estimate: int | None) -> str:
    """What `plan_gates.py size` prints: the record of the repository, and where ESTIMATE lands against the budget."""
    record, budget = size_record(root, exclude), profile_values(root)[0]
    factor = size_factor(record)
    if len(record) < HISTORY_MIN:
        out = [f"SIZE-RECORD: {len(record)} finished changes on record (it corrects an estimate from {HISTORY_MIN} on); budget {budget}"]
    else:
        out = [f"SIZE-RECORD: {len(record)} finished changes came to {statistics.median(record):.1f} times their estimate "
               f"(median; {min(record):.1f} to {max(record):.1f}); budget {budget}"]
    if estimate is not None:
        expected = round(estimate * factor)
        verdict = ("within the budget" if expected <= budget else
                   "over the budget: split, or a DECIDE row that names the size in production lines" if expected <= OWNER_FACTOR * budget else
                   f"over {OWNER_FACTOR} budgets: split, or the owner rules on a CONFIRM row that names the size in production lines")
        out.append(f"SIZE-EXPECTED: an estimate of {estimate} is about {expected} production lines built — {verdict}")
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        sys.exit(selftest())
    if len(sys.argv) > 1 and sys.argv[1] == "size":
        import argparse
        ap = argparse.ArgumentParser(prog="plan_gates.py size")
        ap.add_argument("--root", default=".")
        ap.add_argument("--dossier", help="the dossier being planned (its own line is left out of the record)")
        ap.add_argument("--estimate", type=int, help="an estimate in production lines, to see where it lands")
        a = ap.parse_args(sys.argv[2:])
        print(size_report(a.root, a.dossier, a.estimate))
        sys.exit(0)
    print(__doc__)
