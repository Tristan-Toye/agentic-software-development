#!/usr/bin/env python3
"""Scripted checks for the plan-time and PR-time rules that read structure, never prose quality.

Each check returns a list of problem strings (empty = ok). `validate_pipeline.py` turns them into DEFECT lines
(`validate_dossier`, and `--pr-gate`); `plan_mechanics.py ready` reaches them through `validate_pipeline.py --ready`.

The plan-time checks run for a dossier created on or after `SINCE` (front matter `created:`), so a dossier planned
before the rules existed stays valid:

  touches_state:      front matter `true|false`; `true` needs `### State sources` in `## Approach` (see state_problems).
  (unproven):         at `ready`, a `## Contract` line marked `(unproven)` (a dependency failure-path promise with
                      no `PROBE:` output) is a defect.
  frame_review:       with `review.frame_reviewers` not empty, `ready` needs front matter `frame_review: required|not-needed`
                      (`not-needed` needs `frame_review_reason:`); `required` needs a `FRAME-REVIEW (<date>): <handle> —
                      approved|waived by owner` build-log line.
  split rule:         (from SHAPE_SINCE) a `Size:` estimate above the profile's `plan.split_lines` needs a `CONFIRM`
                      row marked `SPLIT:`; at `ready` its ruling is `keep whole — <reason>` (after a split the
                      estimate is the first slice's own).
  proof scenario:     (from SHAPE_SINCE) a criterion tagged `env: gui`, or a path that a package owns (test packages
                      apart) in the profile's `proofs.gui.paths`, needs `## Proof scenario` with its data set, an entity
                      row, journeys that each reach a second screen (`→`) and a `Phone width:` line. Any other screen
                      change is the plan reviewer's to find.

No check asks for an `Existing surfaces:`, `Built-in:` or `Registries:` line: a line that is present does not show
that the search was made. The plan reviewer reads what the plan wrote and opens the code
(`reviewer-lenses/plan.md`, lenses 11 and 12), and the measured facts below come from the code itself.

The size of a built change is a record: no PR check reads it against a number. When `## Approach` states an
estimate (`Size: ~<n> production lines`, optional), the PR gate writes what the change measured beside it
(`SIZE: built <n> production lines (estimate <n>)`, `built_line`), and `plan_gates.py size` tells a planner what the
estimates of this repository came to.

Warnings (`plan_warnings`, never a defect): an `export` member of the contract no `Importers:` line names, and a
behaviour-preserving move whose `## Contract` has no `KEPT: <behaviour> — base <path:line>` line, or a `KEPT:`
line with no `path:line`.

The PR-time checks (`pr_problems`) read the dossier, the PR description and `git diff --numstat`:

  Why not the built-in  the section is required when the dossier's `Built-in:` line is not `none`.
  Moved criterion     every `MOVED-CRITERION:` build-log line carries the URL of its PR comment.
  Measured facts      every item `fact_gate.py` holds has an answer (a suppression the change added, a value list
                      that exists twice, an unused dependency, a helper written a second time, a dropped outcome,
                      a function past the length limit, a `NOTICED:` line on a place this change wrote or on a
                      file that the gate cannot find, and an `OBJECTION:` line of a review pass), and the description lists what was kept
                      under `## Kept exceptions` and `## Known issues`. For every dossier, old or new: the items
                      come from the code and the build log, not from a line the plan had to write.
  Final head          the newest gate run on the final source tree is green and covered the whole change
                      (`final_run_problems`). The check reads only lines that scripts write: `GATES: run ...`
                      (`run_gates.py --build-log`), `SUITE: ci run ...` (`wait_ci.py --log`) and `SUITE: local ...`
                      (`run_tests.py --build-log`). A sentence in the build log does not answer a red line.
                      The full suite itself, by `SUITE-RUNNER:`: `local` needs a green `SUITE: local` line on
                      that tree (none when the log records no `SUITE-COMMAND` and no test gate), `ci` a CI run
                      there (or that local line when CI ran no check), `stub` a `SUITE: stub-deferred` line, a
                      green local line or a CI run with a passed check, each on that tree.
  Review coverage     every pass the shard plan asks for returned complete on every shard (`review_problems`).
                      The check reads the `REVIEW-SHARDS:` line (`review_shards.py --log`) and the `REVIEW-LENS:`
                      lines (`verify_wave.py`, one per return). A build log with no shard plan is a problem
                      for a dossier created on or after `REVIEW_SINCE`, and for any dossier whose passes wrote lines.
  Recurring findings  every kind of finding that the review accepted and that an earlier run already had has a
                      route (`category_problems`, `review_categories.py`): a check that exists, or a tracker issue.
                      A judgement is the owner's, in the profile's `review.judged`. For a dossier created on or
                      after `REVIEW_SINCE`.

Usage: plan_gates.py --selftest
       plan_gates.py size --root DIR [--dossier ID] [--estimate N]   what estimates here came to, and what to expect of one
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
SHAPE_SINCE = "2026-12-27"   # the split rule and the proof scenario; after the /plan runs in flight at the change
DEFAULT_SPLIT_LINES = 6000
HISTORY_MIN = 5     # finished changes with a measured size before the record says what to expect of an estimate
DEFAULT_TEST_RATIO = 1.5
WHY_NOT_HEADING = "## Why not the built-in / simplest option"
ANCHOR_RE = re.compile(r"[\w./-]+\.\w+:\d+")
URL_RE = re.compile(r"https?://\S+")
SIZE_BUILT = re.compile(r"^\s*-?\s*SIZE: built ([\d,]+) production lines \(estimate ([\d,]+)\b", re.M)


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
    """What to multiply an estimate by to say what the change will measure: the median of RECORD. It is 1 while
    fewer than HISTORY_MIN changes are on record."""
    return statistics.median(record) if len(record) >= HISTORY_MIN else 1.0


def size_built_line(built: int, approach: str) -> str | None:
    """The build-log line that records what a change measured beside what its plan estimated; None with no estimate.
    `size_record` reads it for the plans that come after."""
    estimate = estimate_of(approach)
    return None if estimate is None else f"SIZE: built {built} production lines (estimate {estimate})"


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


def split_problems(approach: str, decisions: str, limit: int | None, *, ready: bool) -> list[str]:
    """An estimate above `plan.split_lines` needs the `SPLIT:` row; at `ready`, kept whole with a reason."""
    estimate = estimate_of(approach)
    if limit is None or estimate is None or estimate <= limit:
        return []
    rows = [row for kind, row in decision_rows(decisions) if kind == "CONFIRM" and "SPLIT:" in row]
    over = f"the `Size:` estimate {estimate} is above `plan.split_lines` {limit}"
    if not rows:
        return [f"{over}: add a CONFIRM row `SPLIT: <slices along user journeys>` (`/plan` Phase 3, \"Scope\")"]
    if ready and not any(re.search(r"keep whole\s*[—–:-]+\s*[^\s|]", r.strip().strip("|").split("|")[-1]) for r in rows):
        return [f"{over}: split this dossier and restate its `Size:`, or record `owner <date>: keep whole — <reason>` "
                "in the `SPLIT:` row's Ruling"]
    return []


def screen_path(sec: dict, gui_paths: list[str]) -> str | None:
    """The first path a work package owns, test packages apart, that `proofs.gui.paths` names as a screen's file."""
    if not gui_paths:
        return None
    import driver_common
    import plan_flow
    import proof_run
    rows = driver_common.parse_package_rows(sec.get("## Work packages", ""))
    return next((p for r in rows if not plan_flow.is_test_row(r["label"]) for p in r["owned"]
                 if proof_run.glob_hit(p, gui_paths)), None)


def scenario_problems(sec: dict, gui_paths: list[str]) -> list[str]:
    """A change a screen shows needs `## Proof scenario`: data, entity rows, journeys, phone width."""
    import review_shards
    screen = screen_path(sec, gui_paths)
    if not screen and not review_shards.gui_criterion("## Acceptance criteria\n" + sec.get("## Acceptance criteria", "")):
        return []
    text = sec.get("## Proof scenario")
    if text is None:
        why = f"a package owns the screen file `{screen}`" if screen else "a criterion is tagged `env: gui`"
        return [f"{why}: add `## Proof scenario` (`formats/dossier.md`)"]
    out = []
    if not line_value(text, "Data"):
        out.append("`## Proof scenario` has no `Data:` line that names the demo data set")
    table = [ln for ln in text.splitlines() if ln.strip().startswith("|") and not re.fullmatch(r"\s*\|[\s:|-]+\|?\s*", ln)]
    if len(table) < 2:
        out.append("`## Proof scenario` has no entity row (entity | what every screen that shows it must show)")
    journeys = re.findall(r"^\s*[-*]\s*(J\d+)\b(.*)$", text, re.M)
    if not journeys:
        out.append("`## Proof scenario` has no journey (`- J1 <name>: <screen> → <screen>`)")
    out += [f"journey {j} has no success path (`<screen> → <screen>`)" for j, rest in journeys if "→" not in rest]
    if not line_value(text, "Phone width"):
        out.append("`## Proof scenario` has no `Phone width:` line")
    return out


def plan_problems(fm: dict, sec: dict, *, ready: bool, reviewers: list[str], split_lines: int | None = None,
                  gui_paths: list[str] | None = None) -> list[str]:
    """Every plan-time problem of one dossier. `sec` maps `## Heading` to its text."""
    if not applies(fm):
        return []
    approach, decisions = sec.get("## Approach", ""), sec.get("## Decisions", "")
    out = state_problems(fm, approach, decisions)
    if str(fm.get("created") or "") >= SHAPE_SINCE:
        out += split_problems(approach, decisions, split_lines, ready=ready) + scenario_problems(sec, gui_paths or [])
    if ready:
        out += unproven_problems(sec)
        out += frame_problems(fm, sec.get("## Build log", ""), reviewers)
    return out


MOVE_RE = re.compile(r"behaviou?r[- ]preserving|no behaviou?r change|pure (?:code )?move|without (?:any )?behaviou?r change", re.I)
EXPORT_RE = re.compile(r"^\s*export\s+(?:declare\s+)?(?:default\s+)?(?:async\s+)?(?:abstract\s+)?"
                       r"(?:const|let|function\*?|class|type|interface|enum)\s+([A-Za-z_$][\w$]*)", re.M)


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


def frame_reviewers(root: str) -> list[str]:
    """`review.frame_reviewers` of the repository profile; empty when the profile does not load
    (validate_pipeline reports a broken profile elsewhere)."""
    try:
        import repo_profile
        return list(repo_profile.load(root)["review"]["frame_reviewers"])
    except Exception:
        return []


def split_limit(root: str) -> int | None:
    """plan.split_lines of the repository profile (None: the rule is off); the default when the profile does not load."""
    try:
        import repo_profile
        return repo_profile.load(root)["plan"]["split_lines"]
    except Exception:
        return DEFAULT_SPLIT_LINES


def gui_paths(root: str) -> list[str]:
    """proofs.gui.paths of the repository profile: the globs of the files that are screens."""
    import review_shards
    return review_shards.gui_patterns(root)


def test_ratio(root: str) -> float:
    """plan.max_test_ratio of the repository profile; the default when the profile does not load. The test authors
    write to it and `split_tests_pr.py` prints it: no gate reads it."""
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


def fact_problems(root: str, base: str, head: str, dossier_text: str, body: str) -> list[str]:
    """What `fact_gate.py` still holds on this change, and what the description BODY does not show of what was kept."""
    import fact_gate
    return fact_gate.pr_problems(fact_gate.judge(root, base, head, dossier_text), body)


GATES_RUN = re.compile(r"^\s*-?\s*GATES: run (green|red) on ([0-9a-f]{7,40})\b(.*)$")
RUN_SCOPE = re.compile(r";\s*(full list|(?:affected|round check) since ([0-9a-f]{7,40})|part of the list)\s*$")
CI_RUN = re.compile(r"^\s*-?\s*SUITE: ci run (\S+) on ([0-9a-f]{7,40}) — (\d+) failed / (\d+) passed")
LOCAL_RUN = re.compile(r"^\s*-?\s*SUITE: local on ([0-9a-f]{7,40}),.*, (passed|exit \d+); ")
SUITE_RUNNER = re.compile(r"^\s*[-*]?\s*SUITE-RUNNER:\s*(ci|local|stub)\b", re.M)
STUB_DEFERRED = re.compile(r"^\s*-?\s*SUITE: stub-deferred on ([0-9a-f]{7,40})\b", re.M)
SUITE_COMMAND = re.compile(r"^\s*[-*]?\s*SUITE-COMMAND:\s*(\S.*)$", re.M)
GATES_FILE = re.compile(r"^\s*[-*]?\s*GATES:\s*(\S+)\s+—\s+\d+\s+gates?\b", re.M)
SUITE_HOW = ("run the recorded `SUITE-COMMAND` on the final head: `run_tests.py --log <file> --build-log <dossier> "
             "--suite-base <baseline> -- <command>`")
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


def no_suite(root: str, log: str) -> bool:
    """The dossier has no suite to run: no `SUITE-COMMAND` (or `none`), and `GATES: none` or a gates file with no
    test gate. A gates file that cannot be read counts as holding one."""
    commands = SUITE_COMMAND.findall(log)
    if commands and not commands[-1].lower().startswith("none"):
        return False
    if NO_GATES.search(log):
        return True
    files = GATES_FILE.findall(log)
    if not files:
        return False
    import repo_profile
    import run_gates
    for folder in (root, repo_profile.main_checkout(root)):
        try:
            with open(os.path.join(folder, files[-1]), encoding="utf-8") as fh:
                gates = run_gates.parse_gates(fh.read())
        except (OSError, run_gates.GateFileError):
            continue
        return not any(run_gates.infer_kind(g) == "test" or run_gates.runs_tests(g["command"]) for g in gates)
    return False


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
    runner = runners[-1] if runners else None
    ci_ok = bool(ci_here) and not ci_here[-1][2] and bool(ci_here[-1][3])
    if runner == "ci" and ci_ok:
        return out   # CI verified this tree, and the dossier names CI as its runner
    # The one full-suite run of the build. A red local or CI run is reported above already.
    if runner == "local" and not local_here and not no_suite(root, log):
        out.append(f"SUITE-RUNNER is local and the build log has no green full-suite run on the final source tree: {SUITE_HOW}")
    elif runner == "ci" and not local_here and not (ci_here and ci_here[-1][2]):
        out.append("SUITE-RUNNER is ci and the build log has no CI run with a passed check on the final source tree "
                   f"(`wait_ci.py --pr <N> --log <dossier>`). When CI runs no check, {SUITE_HOW}")
    elif (runner == "stub" and not local_here and not ci_ok and not (ci_here and ci_here[-1][2])
          and not on_final([(sha,) for sha in STUB_DEFERRED.findall(log)])):
        out.append("SUITE-RUNNER is stub and the build log has no suite line on the final source tree: log "
                   "`SUITE: stub-deferred on <sha> — ...; full suite deferred to /stub on <branch>`")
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


def review_problems(fm: dict, log: str, root: str = "", head: str = "HEAD") -> list[str]:
    """What the build LOG does not show of the review: a lens pass the shard plan asks for with no complete return,
    or a merge in ROOT after the sweep with no delta review.
    A dossier created before REVIEW_SINCE with no review line was built before the shard plan existed, and passes."""
    import review_shards
    required = str(fm.get("created") or "") >= REVIEW_SINCE or bool(re.search(r"^\s*-?\s*REVIEW-LENS: ", log, re.M))
    return review_shards.coverage_problems(log, required, root, head)


def category_problems(root: str, fm: dict, dossier_text: str) -> list[str]:
    """A kind of review finding that an earlier run already had, with no check and no route for it
    (`review_categories.py`). A dossier created before REVIEW_SINCE was built when that step counted by slug, and passes."""
    if str(fm.get("created") or "") < REVIEW_SINCE:
        return []
    import review_categories
    return review_categories.problems(root, dossier_text, str(fm.get("id") or "") or None)


def pr_problems(root: str, base: str, head: str, fm: dict, sec: dict, body: str,
                tests_head: str | None = None, tests_body: str | None = None, dossier_text: str | None = None) -> list[str]:
    """The PR-time problems. The Built-in check applies to a dossier created on or after SINCE.
    Stacked tests (`delivery.tests_pr`): BODY is the functional PR's, TESTS_HEAD the tests branch (it carries
    both), TESTS_BODY the tests PR's description. DOSSIER_TEXT (the whole dossier) turns on the checks that read
    the build log: measured facts, the final head, the review coverage and the kinds of finding that recur."""
    out = moved_criterion_problems(sec.get("## Build log", ""))
    if dossier_text is not None:
        out += fact_problems(root, base, head, dossier_text, body)
        out += final_run_problems(root, base, tests_head or head, sec.get("## Build log", ""),
                                  body="\n".join(b for b in (body, tests_body) if b))
        out += review_problems(fm, sec.get("## Build log", ""), root, head)
        out += category_problems(root, fm, dossier_text)
    if applies(fm):
        builtin = line_value(sec.get("## Approach", ""), "Built-in")
        if builtin and not builtin.lower().startswith("none") and WHY_NOT_HEADING not in body:
            out.append(f"the dossier records a built-in decision (`Built-in:`): the PR description opens with `{WHY_NOT_HEADING}`")
    return out


def built_line(root: str, base: str, head: str, fm: dict, sec: dict) -> str | None:
    """The `SIZE: built ...` line of a change (`size_built_line`): its production lines, counted from the diff
    (tests, documents, lock files and snapshots apart); None for a dossier with no estimate to set it beside."""
    import review_packet
    if not applies(fm):
        return None
    built = count_lines(review_packet.diff_files(root, base, head))["production"]
    return size_built_line(built, sec.get("## Approach", ""))


# ---------------------------------------------------------------------------------------------- selftest


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("PASS  " if ok else "FAIL  ") + name)
        if not ok:
            bad.append(name + (f" — {detail}" if detail else ""))

    good_approach = ("Use the default.\n\nExisting surfaces: extends the approval card.\n"
                     "Built-in: none — the framework has no such thing.\nSize: ~300 production lines (P1 300)\n")
    # With no limit, no estimate, a large one and a record of low estimates are no problem.
    record = [1.0, 2.0, 2.4, 2.6, 3.0]
    check("size: the record says what to expect by its median, from five changes on", size_factor(record) == 2.4 and size_factor(record[:4]) == 1.0)
    check("size: a record of generous estimates says so", size_factor([0.5] * 6) == 0.5)
    check("size: the build-log line of a built change", size_built_line(2180, "Size: ~815 production lines")
          == "SIZE: built 2180 production lines (estimate 815)" and size_built_line(5, "no line") is None)
    with tempfile.TemporaryDirectory() as td:
        folder = os.path.join(td, ".discovery", "dossiers")
        os.makedirs(folder)
        for i, built in enumerate((500, 1000, 1200, 1300, 1500), 1):
            with open(os.path.join(folder, f"W-00{i}-x.md"), "w", encoding="utf-8") as fh:
                fh.write(f"---\nid: W-00{i}\n---\n## Build log\n- SIZE: built 9 production lines (estimate 500, budget 800)\n"
                         f"- SIZE: built {built} production lines (estimate 500{', budget 800' if i % 2 else ''})\n")
        with open(os.path.join(folder, "W-006-x.md"), "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-006\n---\n## Build log\n- SIZE: built 9000 production lines (estimate 500)\n- GATES: none\n")
        check("size: the record reads the newest line of every other dossier, with or without a budget in it",
              sorted(size_record(td, "W-006")) == record, str(sorted(size_record(td, "W-006"))))
        got = size_report(td, "W-006", 500)
        check("size: the report says what the estimates came to and what to expect of one",
              "5 finished changes came to 2.4 times their estimate" in got and "an estimate of 500 is about 1200 production lines built" in got
              and "budget" not in got, got)
        check("size: with too few changes on record the report says so and corrects nothing",
              "0 finished changes on record" in size_report(os.path.join(td, "none"), None, 500) and "about 500 production lines" in size_report(os.path.join(td, "none"), None, 500))
        new_fm = {"id": "W-006", "created": REVIEW_SINCE, "touches_state": "false", "status": "planned"}
        for size in ("", "Size: ~9000 production lines (P1 9000)\n"):
            plan = {"## Approach": size, "## Decisions": "", "## Build log": ""}
            check("size: a plan with " + ("a large estimate" if size else "no estimate") + " is no problem",
                  not plan_problems(new_fm, plan, ready=False, reviewers=[]), str(plan_problems(new_fm, plan, ready=False, reviewers=[])))

    shaped = {"created": SHAPE_SINCE, "touches_state": "false"}
    row = "| DR-1 | CONFIRM | SPLIT: list first, then edit | large | the build opens the branch | %s |"

    def split(n: int, decisions: str = "", *, ready: bool = False, limit: int | None = 6000, fm: dict = shaped) -> list[str]:
        plan = {"## Approach": f"Size: ~{n} production lines (P1 {n})\n", "## Decisions": decisions}
        return plan_problems(fm, plan, ready=ready, reviewers=[], split_lines=limit)

    check("split: at the limit needs nothing, above it needs the row", not split(6000) and len(split(6001)) == 1)
    check("split: a null limit turns the rule off", not split(9000, limit=None))
    check("split: an older dossier is exempt", not split(9000, fm={**shaped, "created": SINCE}))
    check("split: the row is enough before ready", not split(9000, row % ""))
    check("split: at ready an unanswered row is refused", len(split(9000, row % "—", ready=True)) == 1)
    check("split: keep whole with no reason is refused", len(split(9000, row % "owner 2026-12-25: keep whole", ready=True)) == 1)
    check("split: a split ruling over an estimate still above the limit is refused", len(split(9000, row % "owner 2026-12-25: split", ready=True)) == 1)
    check("split: keep whole with a reason passes ready", not split(9000, row % "owner 2026-12-25: keep whole — one migration", ready=True))
    check("split: a row with no SPLIT mark does not answer", len(split(9000, "| DR-1 | CONFIRM | c | w | t | keep whole — x |")) == 1)

    gui = "1. The list shows the total (owner: tests/e2e/x.ts; env: gui)\n"
    scenario = ("Data: demo\n| Entity | What every screen that shows it must show |\n|---|---|\n| Invoice | Total: 10 |\n"
                "Journeys:\n- J1 pay: list → invoice\nPhone width: invoice; J1\n")

    def proof(text: str | None, criteria: str = gui) -> list[str]:
        plan = {"## Approach": "x", "## Acceptance criteria": criteria}
        return plan_problems(shaped, plan if text is None else {**plan, "## Proof scenario": text}, ready=False, reviewers=[])

    check("scenario: a gui criterion needs the section", len(proof(None)) == 1)
    check("scenario: no gui criterion needs none", not proof(None, gui.replace("env: gui", "env: local")))
    check("scenario: a whole section passes", not proof(scenario), str(proof(scenario)))
    for name, old in (("data set", "Data: demo\n"), ("entity row", "| Invoice | Total: 10 |\n"),
                      ("journey", "- J1 pay: list → invoice\n"), ("success path", " → invoice"), ("phone width", "Phone width: invoice; J1\n")):
        got = proof(scenario.replace(old, ""))
        check(f"scenario: a missing {name} is one problem", len(got) == 1, str(got))

    def owned(package: str, path: str, globs: list[str]) -> list[str]:
        plan = {"## Approach": "x", "## Work packages": f"| Package | Owned paths | Depends on |\n|---|---|---|\n| {package} | `{path}` | — |\n"}
        return plan_problems(shaped, plan, ready=False, reviewers=[], gui_paths=globs)

    screens = ["web/**/*.tsx"]
    check("scenario: an owned screen file needs the section, with no tag", len(owned("P1 list", "web/app/list.tsx", screens)) == 1)
    check("scenario: an owned file that is no screen needs none", not owned("P1 list", "web/app/list.ts", screens))
    check("scenario: a test package's screen test needs none", not owned("UT", "web/app/list.test.tsx", screens))
    check("scenario: a profile that names no screen paths needs none", not owned("P1 list", "web/app/list.tsx", []))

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
    check("an older dossier is exempt", not plan_problems({"created": "2026-12-12"}, sec, ready=True, reviewers=rv))
    check("a dossier with no created date is exempt", not plan_problems({}, sec, ready=True, reviewers=rv))
    check("a new dossier with no state change needs no line", not plan_problems({"created": SINCE, "touches_state": "false"}, sec, ready=False, reviewers=[]))
    check("a new dossier says whether it touches state", len(plan_problems({"created": SINCE}, sec, ready=False, reviewers=[])) == 1)
    check("frame review only at ready", not frame_problems_at(False))

    probe = {"## Contract": "Returns the typed error.\nThe broker refusal surfaces from `publish` (unproven)\n"}
    check("unproven: a marked line is named", len(unproven_problems(probe)) == 1)
    check("unproven: a probed line passes", not unproven_problems({"## Contract": "PROBE: publish -> Ok(()) on enqueue (async-nats 0.38)\n"}))
    check("unproven: only a ready check refuses", not any("unproven" in p for p in plan_problems(
        {"created": SINCE, "touches_state": "false"}, {**sec, **probe}, ready=False, reviewers=[]))
          and any("unproven" in p for p in plan_problems({"created": SINCE, "touches_state": "false"}, {**sec, **probe}, ready=True, reviewers=[])))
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
        dossier_sec = {"## Approach": good_approach.replace("none — the framework has no such thing", "lockout — default: locks; gap: per ip"), "## Build log": ""}
        os.makedirs(os.path.join(td, "src"))
        open(os.path.join(td, "src", "x.py"), "w").write("a\n" * 20)
        git("add", "-A"); git("commit", "-qm", "code")
        head_fm = {"created": SINCE}
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, "A change.\n")
        check("pr: a built-in decision needs the why-not section", any("Why not" in p for p in got), str(got))
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, WHY_NOT_HEADING + "\n\nA change.\n")
        check("pr: with the section the description passes, and no size line is asked for", not got, str(got))
        os.makedirs(os.path.join(td, "tests"), exist_ok=True)
        open(os.path.join(td, "tests", "x.test.py"), "w").write("t\n" * 60)
        git("add", "-A"); git("commit", "-qm", "tests")
        got = pr_problems(td, base, "HEAD", head_fm, dossier_sec, WHY_NOT_HEADING + "\n", tests_head="HEAD", tests_body="Tests for #1\n")
        check("pr: three test lines for each production line are no problem, in one PR or stacked", not got, str(got))
        check("pr: an older dossier skips the built-in check", not pr_problems(td, base, "HEAD", {"created": "2026-01-01"}, dossier_sec, "x"), "")
        check("pr: the built size is measured from the diff, tests and docs apart, beside the plan's estimate",
              built_line(td, base, "HEAD", head_fm, dossier_sec) == "SIZE: built 20 production lines (estimate 300)"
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
        hollow = ci_green.replace("3 passed", "0 passed") + "; no check ran: not a verdict"
        deferred = "SUITE: stub-deferred on %s — CI green, new tests 3 passed, mutation skipped; full suite deferred to /stub on feature/x" % final
        stub = "SUITE-RUNNER: stub — profile; target feature/x; integrated verdict deferred"
        check("final head: under the stub runner CI does not stand in for the gates",
              len(final_run(stub, deferred, ci_green)) == 1)
        got = final_run(stub, green + "full list")
        check("final head: under the stub runner the deferral line is required", len(got) == 1 and "SUITE: stub-deferred" in got[0], str(got))
        check("final head: under the stub runner the gates and the deferral line pass", not final_run(stub, green + "full list", deferred))
        stale = deferred.replace(final, before)
        check("final head: under the stub runner a deferral line on an older head does not count",
              len(final_run(stub, green + "full list", stale)) == 1)
        stub_local = "SUITE: local on %s, base 0123456789ab — 812 passed, 0 failed, 3 skipped, passed; /tmp/suite.log" % final
        check("final head: under the stub runner a green local suite line passes", not final_run(stub, green + "full list", stub_local))
        check("final head: under the stub runner a CI run with a passed check passes", not final_run(stub, green + "full list", ci_green))
        check("final head: under the stub runner a CI run that ran no check does not", len(final_run(stub, green + "full list",
              ci_green.replace("3 passed", "0 passed") + "; no check ran: not a verdict")) == 1)
        in_flight = ("SUITE-RUNNER: stub — profile; target feature/x; integrated verdict deferred to the /stub run; push and draft PR: yes",
                     "SUITE-COMMAND: pnpm test", "GATES: .discovery/analysis/gates-W-1.txt — 6 gates; axes: default",
                     green + "round check since " + base[:12], stub_local)
        check("final head: the build log of an in-flight stub dossier, with no stub-deferred line, passes", not final_run(*in_flight), str(final_run(*in_flight)))
        local = "SUITE-RUNNER: local — no CI in this repository"
        local_green = "SUITE: local on %s, base unknown — 8 passed, 0 failed, 0 skipped, passed; /tmp/s.log" % final
        whole_round = green + "round check since " + base[:12]
        got = final_run(local, whole_round)
        check("final head: under the local runner a green round check without the full suite is refused",
              len(got) == 1 and "no green full-suite run" in got[0], str(got))
        check("final head: under the local runner the full-suite line passes it", not final_run(local, whole_round, local_green))
        check("final head: a full-suite line on an older head does not count",
              len(final_run(local, whole_round, local_green.replace(final, before))) == 1)
        check("final head: `GATES: none` does not waive a recorded suite command",
              len(final_run(local, "SUITE-COMMAND: pytest -q", "GATES: none — no linter")) == 1
              and not final_run(local, "SUITE-COMMAND: pytest -q", "GATES: none — no linter", local_green))
        os.makedirs(os.path.join(td, ".agent-staging"), exist_ok=True)
        for name, text in (("lint.txt", "lint: oxlint .\n"), ("tests.txt", "lint: oxlint .\nunit: pytest -q\n")):
            with open(os.path.join(td, ".agent-staging", name), "w") as fh:
                fh.write(text)

        def listed(name: str) -> str:
            return "GATES: .agent-staging/%s — 2 gates; axes: default" % name
        check("final head: local with no SUITE-COMMAND and no test gate owes no full-suite line",
              not final_run(local, "GATES: none — no tests, no linter") and not final_run(local, "SUITE-COMMAND: none — no test suite", "GATES: none — x")
              and not final_run(local, listed("lint.txt"), whole_round))
        check("final head: a SUITE-COMMAND, a test gate or an unreadable gates file still owes the line",
              len(final_run(local, "SUITE-COMMAND: pytest -q", "GATES: none — x")) == 1
              and len(final_run(local, listed("tests.txt"), whole_round)) == 1
              and len(final_run(local, listed("gone.txt"), whole_round)) == 1)
        ci = "SUITE-RUNNER: ci — .github/workflows/ci.yml, on pull_request; push and draft PR: yes"
        got = final_run(ci, whole_round)
        check("final head: under the ci runner green gates without CI's run are refused", len(got) == 1 and "no CI run" in got[0], str(got))
        check("final head: a CI run in which no check passed verifies nothing", len(final_run(ci, hollow)) == 2)
        check("final head: when CI ran no check, the local full run and the gates stand in",
              not final_run(ci, hollow, whole_round, local_green) and len(final_run(ci, hollow, whole_round)) == 1)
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
    sec = {"## Approach": "Size: ~1 production lines\n", "## Decisions": "", "## Build log": ""}
    return plan_problems(fm, sec, ready=ready, reviewers=["rik"])


def size_report(root: str, exclude: str | None, estimate: int | None) -> str:
    """What `plan_gates.py size` prints: what the estimates of the repository came to, and what to expect of ESTIMATE."""
    record = size_record(root, exclude)
    factor = size_factor(record)
    if len(record) < HISTORY_MIN:
        out = [f"SIZE-RECORD: {len(record)} finished changes on record (it says what to expect of an estimate from {HISTORY_MIN} on)"]
    else:
        out = [f"SIZE-RECORD: {len(record)} finished changes came to {statistics.median(record):.1f} times their estimate "
               f"(median; {min(record):.1f} to {max(record):.1f})"]
    if estimate is not None:
        out.append(f"SIZE-EXPECTED: an estimate of {estimate} is about {round(estimate * factor)} production lines built")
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
