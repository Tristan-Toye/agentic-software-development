#!/usr/bin/env python3
"""Scripted checks for the plan-time and PR-time rules that read structure, never prose quality.

Each check returns a list of problem strings (empty = ok). `validate_pipeline.py` turns them into DEFECT lines
(`validate_dossier`, and `--pr-gate`); `plan_mechanics.py ready` reaches them through `validate_pipeline.py --ready`.

The plan-time checks run for a dossier created on or after `SINCE` (front matter `created:`), so a dossier planned
before the rules existed stays valid. They need the lines the rules already require:

  Size:               `## Approach` line, `Size: ~<n> production lines (...), budget <n>`; over the profile's
                      `plan.max_production_lines` it needs a DECIDE row in `## Decisions` that names the size.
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
                      count made here; over the budget the line says `over budget`.
  Why not the built-in  the section is required when the dossier's `Built-in:` line is not `none`.
  Test ratio          test lines per production line stay within the profile's `plan.max_test_ratio` (default 1.5);
                      over it, the description of the PR that carries the tests says `over ratio` and why.
  Moved criterion     every `MOVED-CRITERION:` build-log line carries the URL of its PR comment.
  Knowledge files     a changed file of the profile's `knowledge` directory has at most 80 lines.

Usage: plan_gates.py --selftest
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SINCE = "2026-12-13"
DEFAULT_BUDGET = 800
DEFAULT_TEST_RATIO = 1.5
KNOWLEDGE_MAX_LINES = 80
TOLERANCE = 0.10
WHY_NOT_HEADING = "## Why not the built-in / simplest option"
REASON_RE = re.compile(r"^none\s*[—–-]+\s*\S")
ANCHOR_RE = re.compile(r"[\w./-]+\.\w+:\d+")
URL_RE = re.compile(r"https?://\S+")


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


def size_problems(approach: str, decisions: str, budget: int) -> list[str]:
    value = line_value(approach, "Size")
    if value is None:
        return ["## Approach has no `Size:` line (`Size: ~<n> production lines (<per package>), budget <n>`)"]
    m = re.match(r"~?\s*([\d,]+)\b", value)
    if not m:
        return [f"`Size:` line does not start with the estimate in lines: {value[:60]!r}"]
    n = int(m.group(1).replace(",", ""))
    if n > budget and not _has_decide(decisions, r"\bsize\b|\bbudget\b|production lines"):
        return [f"`Size:` estimates {n} production lines, over the budget of {budget}, and no DECIDE row in "
                "`## Decisions` names the size: split the dossier, or add the row that says why it stays whole"]
    return []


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


def plan_problems(fm: dict, sec: dict, *, ready: bool, budget: int, reviewers: list[str]) -> list[str]:
    """Every plan-time problem of one dossier. `sec` maps `## Heading` to its text."""
    if not applies(fm):
        return []
    approach, decisions = sec.get("## Approach", ""), sec.get("## Decisions", "")
    out = size_problems(approach, decisions, budget) + census_problems(approach) + builtin_problems(approach)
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


def size_line_problems(body: str, counts: dict[str, int], budget: int) -> list[str]:
    line = next((ln for ln in body.splitlines() if re.match(r"\s*(?:\*\*)?Size:", ln)), None)
    if line is None:
        return ["the PR description has no `Size:` line (`Size: +<p> production, +<t> test, +<d> docs (budget <n>)`)"]
    low = line.lower()
    if "production" not in low or "test" not in low:
        return ["the `Size:` line reports production and test lines apart"]
    m = re.search(r"\+?([\d,]+)\s+production", line)
    out = []
    if m:
        said = int(m.group(1).replace(",", ""))
        if abs(said - counts["production"]) > max(10, TOLERANCE * counts["production"]):
            out.append(f"the `Size:` line says {said} production lines; the diff has {counts['production']}")
    else:
        out.append("the `Size:` line gives no `+<n> production` count")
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


def pr_problems(root: str, base: str, head: str, fm: dict, sec: dict, body: str,
                tests_head: str | None = None, tests_body: str | None = None) -> list[str]:
    """The PR-time problems. The Size, Built-in and ratio checks apply to a dossier created on or after SINCE.
    Stacked tests (`delivery.tests_pr`): BODY is the functional PR's, TESTS_HEAD the tests branch (it carries
    both), TESTS_BODY the tests PR's description, where the ratio reason belongs."""
    import review_packet
    budget, _reviewers, knowledge = profile_values(root)
    out = moved_criterion_problems(sec.get("## Build log", ""))
    out += knowledge_problems(root, base, head, knowledge)
    if applies(fm):
        counts = count_lines(review_packet.diff_files(root, base, head))
        out += size_line_problems(body, counts, budget)
        whole = count_lines(review_packet.diff_files(root, base, tests_head)) if tests_head else counts
        out += ratio_problems(whole, test_ratio(root), tests_body if tests_head and tests_body is not None else body)
        builtin = line_value(sec.get("## Approach", ""), "Built-in")
        if builtin and not builtin.lower().startswith("none") and WHY_NOT_HEADING not in body:
            out.append(f"the dossier records a built-in decision (`Built-in:`): the PR description opens with `{WHY_NOT_HEADING}`")
    return out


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

    print(f"selftest: {len(bad)} failure(s)")
    for b in bad:
        print("  FAIL", b)
    return 1 if bad else 0


def frame_problems_at(ready: bool) -> list[str]:
    fm = {"created": SINCE, "touches_state": "false"}
    sec = {"## Approach": ("Existing surfaces: none — x\nBuilt-in: none — x\nSize: ~1 production lines\n"), "## Decisions": "", "## Build log": ""}
    return plan_problems(fm, sec, ready=ready, budget=800, reviewers=["rik"])


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        sys.exit(selftest())
    print(__doc__)
