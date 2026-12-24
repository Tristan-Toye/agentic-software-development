#!/usr/bin/env python3
"""Mechanical checks for the contract-first pipeline.

Two file kinds are checked: the dossier (.discovery/dossiers/*.md, local by
default, committed when the repository tracks it) and
the ADR (docs/adr/*.md, committed). See references/formats/dossier.md and
references/formats/adr.md for both formats, and references/formats/writing.md
for the ASD-STE100 subset enforced here.

The check that matters most is work-package path disjointness. Three kinds of
agent build concurrently against one contract, so two packages that own the same
file corrupt a merge and produce test failures with no diagnosable cause.

Usage:
    validate_pipeline.py --dossier W-014
    validate_pipeline.py --all
    validate_pipeline.py --write-index
    validate_pipeline.py --finalize-ids --base origin/development
    validate_pipeline.py --c3-gate --base origin/development
    validate_pipeline.py --diagram-gate --base origin/development [--dossier W-014] [--pr-body FILE]
    validate_pipeline.py --dossier W-014 --ready
    validate_pipeline.py --pr-gate --dossier W-014 --base origin/development --pr-body FILE [--tests-head REF --tests-body FILE]
    validate_pipeline.py --mode
    validate_pipeline.py --selftest

Exit status is 1 when any DEFECT is reported, 0 otherwise. A WARNING never
fails the run.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import fnmatch
import os
import ast
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import driver_common as dc  # noqa: E402
import repo_profile  # noqa: E402
import plan_gates  # noqa: E402
from dossier_pr import is_canonical as pr_is_canonical, normalize_repo as normalize_pr_repo  # noqa: E402

# --------------------------------------------------------------------------
# format constants (references/formats/dossier.md, references/formats/adr.md)
# --------------------------------------------------------------------------

DOSSIER_SECTIONS = [
    "## Problem",
    "## Approach",
    "## Contract",
    "## Work packages",
    "## Acceptance criteria",
    "## Build log",
]
# Dossiers planned by the /plan v9 flow carry `flow: 2`; `## Decisions` is new there.
DOSSIER_SECTIONS_FLOW2 = [
    "## Problem",
    "## Approach",
    "## Decisions",
    "## Contract",
    "## Work packages",
    "## Acceptance criteria",
    "## Build log",
]
ADR_SECTIONS = ["## Context", "## Decision", "## Consequences", "## Alternatives"]

DOSSIER_STATUSES = {
    "planned",
    "ready",
    "building",
    "review",
    "pr",
    "done",
    "dropped",
}
ADR_STATUSES = {"accepted", "superseded", "rejected"}

DOSSIER_KEYS = [
    "id",
    "title",
    "status",
    "created",
    "updated",
    "anchors",
    "baseline_commit",
    "planning_repo",
    "ticket",
    "branch",
    "worktree",
    "pr",
    "tests_pr",
    "blocked_by",
    "adrs",
    "flow",
    "contract_commit",
    "delivery",
    "delivery_gates",
    "batch",
    "parent",
    "touches_state",
    "frame_review",
    "frame_review_reason",
]
DOSSIER_OPTIONAL_KEYS = ["tests_pr", "planning_repo", "flow", "contract_commit", "delivery", "delivery_gates", "batch", "parent",
                         "touches_state", "frame_review", "frame_review_reason"]
# A `blocked_by` entry is a dossier id (`W-014`) or the key of a tracker ticket with no dossier yet (`ENG-783`);
# `parent:` is the key of the ticket's parent ticket. /plan writes the dossier id once a dossier for the ticket exists.
TICKET_KEY_RE = re.compile(r"[A-Z][A-Z0-9]*-\d+")
# `delivery:` names the flow a dossier ships through (absent = stub); `delivery_gates:` is the planner's block
# list of one `G2|G3|G4 pass|fail: <evidence>` line per gate that classify_delivery.py cannot count itself.
DELIVERY_VALUES = ("stub", "kanban")
# `ticket:` (a Jira or Linear key, or null) replaced `jira:`; a file written before the rename still validates.
TICKET_ALIASES = {"ticket": ("ticket", "jira")}
DELIVERY_GATE_RE = re.compile(r"G[234] (?:pass|fail): \S.*")
ADR_KEYS = [
    "id",
    "title",
    "status",
    "date",
    "ticket",
    "anchors",
    "supersedes",
    "superseded_by",
    "relates_to",
    "tags",
]

EVIDENCE_LABELS = ("FACT", "INFERENCE", "ASSUMPTION", "UNKNOWN")

# R1 — one term per concept. banned -> preferred
BANNED_TERMS = {
    "utilise": "use",
    "utilize": "use",
    "leverage": "use",
    "employ": "use",
    "begin": "start",
    "commence": "start",
    "initiate": "start",
    "cease": "stop",
    "halt": "stop",
    "terminate": "stop",
    "create": "make",
    "generate": "make",
    "produce": "make",
    "construct": "make",
    "modify": "change",
    "alter": "change",
    "adjust": "change",
    "tweak": "change",
    "revise": "change",
    "delete": "remove",
    "eliminate": "remove",
    "purge": "remove",
    "verify": "check",
    "validate": "check",
    "confirm": "check",
    "ensure": "check",
    "locate": "find",
    "discover": "find",
    "identify": "find",
    "resolve": "fix",
    "remediate": "fix",
    "issue": "problem",
    "defect": "problem",
    "flaw": "problem",
    "regarding": "about",
    "concerning": "about",
}

# R5 — no perfect tenses
PERFECT_RE = re.compile(
    r"\b(has|have|had)\s+(been\s+)?[a-z]+(ed|en|un|ne|de|wn|me|ad|lt)\b", re.I
)
# R8 — no unanchored pronoun as a bare subject
PRONOUN_RE = re.compile(
    r"^(This|That|These|Those|It|Which)\s+(is|are|was|were|"
    r"means|makes|gives|has|have|will|can|does|do|should)\b"
)
# R4 — passive voice heuristic
PASSIVE_RE = re.compile(
    r"\b(is|are|was|were|be|been|being)\s+(\w+ed|done|made|"
    r"given|taken|written|built|known|held|kept|sent|read)\b",
    re.I,
)
# R7 — noun cluster heuristic: 4+ consecutive lowercase words with no function word
FUNCTION_WORDS = {
    "the",
    "a",
    "an",
    "of",
    "in",
    "on",
    "to",
    "for",
    "with",
    "by",
    "from",
    "at",
    "and",
    "or",
    "but",
    "if",
    "as",
    "that",
    "than",
    "then",
    "so",
    "is",
    "are",
    "was",
    "were",
    "be",
    "not",
    "no",
    "it",
    "its",
    "this",
    "these",
    "each",
    "every",
    "any",
    "all",
    "one",
    "two",
    "three",
    "when",
    "where",
    "how",
    "why",
    "what",
    "who",
    "into",
    "over",
    "under",
    "after",
    "before",
    "during",
    "per",
    "do",
    "does",
    "did",
    "can",
    "may",
    "must",
    "will",
    "would",
    "should",
    "has",
    "have",
    "had",
    "run",
    "runs",
    "ran",
    "through",
    "across",
    "within",
    "without",
    "between",
    "against",
    "about",
    "above",
    "below",
    "beyond",
    "upon",
    "since",
    "until",
    "while",
    "because",
    "therefore",
    "such",
    "same",
    "other",
    "both",
    "only",
    "also",
    "still",
    "new",
    "old",
    "own",
    "more",
    "most",
    "less",
    "least",
    "many",
    "much",
}

# R7 — a word in a verb form breaks a noun cluster. The suffix test is crude,
# so R7 stays a WARNING and never fails a run.
VERBISH_RE = re.compile(r"(ed|ing|s)$")

# heuristic for a body inside the ## Contract section
BODY_RE = re.compile(r"^\s+(return|yield)\s+\S")
ASSIGN_RE = re.compile(r"^\s{2,}[A-Za-z_][\w.\[\]]*\s*(?<![=!<>+\-*/])=(?!=)\s*\S")
STUB_MARKERS = (
    "notimplemented",
    "todo!",
    "unimplemented!",
    "pass",
    "...",
    "abstract",
    "throw new notimplementedexception",
    "raise notimplementederror",
)


# --------------------------------------------------------------------------
# reporting
# --------------------------------------------------------------------------


@dataclass
class Report:
    defects: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def defect(self, where: str, msg: str) -> None:
        self.defects.append(f"DEFECT  {where}: {msg}")

    def warn(self, where: str, msg: str) -> None:
        self.warnings.append(f"WARNING {where}: {msg}")

    def merge(self, other: "Report") -> None:
        self.defects.extend(other.defects)
        self.warnings.extend(other.warnings)

    def emit(self) -> int:
        for line in self.defects:
            print(line)
        for line in self.warnings:
            print(line)
        n_d, n_w = len(self.defects), len(self.warnings)
        print(f"\n{'FAIL' if n_d else 'PASS'} — {n_d} defect(s), {n_w} warning(s)")
        return 1 if n_d else 0


# --------------------------------------------------------------------------
# front matter — a deliberately small parser for the flat subset used here
# --------------------------------------------------------------------------


def split_front_matter(text: str) -> tuple[dict[str, object], str, int]:
    """Return (front matter, body, body start line). Raises ValueError."""
    if not text.startswith("---\n"):
        raise ValueError("file does not start with a '---' front matter fence")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise ValueError("front matter is not closed by a '---' line")
    raw = text[4:end]
    body = text[end + 5 :]
    body_start = raw.count("\n") + 3
    return parse_front_matter(raw), body, body_start


def parse_front_matter(raw: str) -> dict[str, object]:
    data: dict[str, object] = {}
    key: str | None = None
    for line in raw.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith(("  - ", "- ")):
            if key is None:
                raise ValueError(f"list item with no key: {line!r}")
            data.setdefault(key, [])
            if not isinstance(data[key], list):
                data[key] = []
            data[key].append(line.split("- ", 1)[1].strip())  # type: ignore[union-attr]
            continue
        if ":" not in line:
            raise ValueError(f"cannot parse front matter line: {line!r}")
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if value == "":
            data[key] = []
        elif value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            data[key] = [p.strip() for p in inner.split(",") if p.strip()]
        elif value in ("null", "~", "None"):
            data[key] = None
        else:
            data[key] = value.strip("'\"")
    return data


def _fenced_lines(body: str) -> list[tuple[str, bool]]:
    """Each line paired with True when it sits inside a fenced code block.

    Fence delimiter lines count as fenced. A '## ' inside a fence is quoted
    text — a contract example, a pasted excerpt — never a document section.
    """
    out: list[tuple[str, bool]] = []
    in_fence = False
    for line in body.split("\n"):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            out.append((line, True))
            continue
        out.append((line, in_fence))
    return out


def sections(body: str) -> dict[str, str]:
    """Map '## Heading' -> its text. Fenced '## ' lines are content."""
    out: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    for line, fenced in _fenced_lines(body):
        if not fenced and line.startswith("## "):
            if current is not None:
                out[current] = "\n".join(buf)
            current = line.strip()
            buf = []
        elif current is not None:
            buf.append(line)
    if current is not None:
        out[current] = "\n".join(buf)
    return out


def heading_order(body: str) -> list[str]:
    return [
        ln.strip()
        for ln, fenced in _fenced_lines(body)
        if not fenced and ln.startswith("## ")
    ]


# --------------------------------------------------------------------------
# prose extraction — code fences, tables and the contract are exempt
# --------------------------------------------------------------------------


def prose_lines(text: str) -> list[tuple[int, str]]:
    """Lines that STE applies to, as (offset within text, line)."""
    out: list[tuple[int, str]] = []
    in_fence = False
    for i, line in enumerate(text.split("\n")):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped:
            continue
        if stripped.startswith(("|", "<!--", "#", ">")):
            continue
        if re.fullmatch(r"[-|:\s]+", stripped):
            continue
        out.append((i, line))
    return out


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z`\"'(])", text.strip())
    return [p.strip() for p in parts if p.strip()]


def strip_technical(sentence: str) -> str:
    """Remove Technical Names — R10 exempts them from every other rule."""
    s = re.sub(r"`[^`]*`", " TN ", sentence)
    s = re.sub(r"\b[\w./-]+\.(py|cs|rs|ts|js|java|go|md|yaml|yml)\b", " TN ", s)
    s = re.sub(r"\b[\w]+(?:_[\w]+)+\b", " TN ", s)  # snake_case
    s = re.sub(r"\b[a-z]+[A-Z][\w]*\b", " TN ", s)  # camelCase
    s = re.sub(r"\b[A-Z][a-z]+[A-Z][\w]*\b", " TN ", s)  # PascalCase
    s = re.sub(r"\b[A-Z]{2,}\b", " TN ", s)  # HTTP, ADR
    return s


def ste_detail() -> bool:
    """True when `ASD_STE_DETAIL=1`: the heuristic rules print each sentence, not one count line."""
    return os.environ.get("ASD_STE_DETAIL") == "1"


def check_ste(where: str, text: str, rep: Report) -> None:
    """R1 and R8 fail a run, one line each. R2-R5, R7 and R9 are heuristics: one count line for the section
    (`ASD_STE_DETAIL=1` prints each sentence). In the runs of 88 dossiers the per-sentence lines were 47% of
    all gate output (4,540 of 9,677 lines), and 72% of them were followed by no edit."""
    lines = prose_lines(text)
    if not lines:
        return
    blob = "\n".join(ln for _, ln in lines)
    detail = ste_detail()
    soft: dict[str, int] = {}

    def heuristic(rule: str, msg: str) -> None:
        soft[rule] = soft.get(rule, 0) + 1
        if detail:
            rep.warn(where, f"{rule} {msg}")

    for para in re.split(r"\n\s*\n", blob):
        if not para.strip():
            continue
        sents = split_sentences(para.replace("\n", " "))
        if len(sents) > 6:
            heuristic("R9", f"paragraph has {len(sents)} sentences (max 6)")

    for _, line in lines:
        for sentence in split_sentences(line):
            bare = strip_technical(sentence)
            words = re.findall(r"[A-Za-z']+", bare)
            n = len([w for w in words if w != "TN"])

            if n > 25:
                heuristic("R2", f"sentence has {n} words (max 25): {sentence[:70]}...")
            elif n > 20:
                heuristic("R2", f"sentence has {n} words (20 is the instruction limit): {sentence[:70]}...")

            low = [w.lower() for w in words]
            for w in low:
                if w in BANNED_TERMS:
                    rep.defect(
                        where,
                        f"R1 '{w}' is banned; use "
                        f"'{BANNED_TERMS[w]}': {sentence[:60]}...",
                    )
            if PERFECT_RE.search(bare):
                heuristic("R5", f"perfect tense: {sentence[:70]}...")
            if PRONOUN_RE.match(sentence.strip()):
                rep.defect(
                    where, f"R8 unanchored pronoun as subject: {sentence[:70]}..."
                )
            if PASSIVE_RE.search(bare):
                heuristic("R4", f"possible passive voice: {sentence[:70]}...")
            if " and " in bare.lower() and n > 18:
                heuristic("R3", f"long sentence joined by 'and'; consider a split: {sentence[:60]}...")

            run = 0
            for w in low:
                if w == "tn" or w in FUNCTION_WORDS or VERBISH_RE.search(w):
                    run = 0
                    continue
                run += 1
                if run >= 4:
                    heuristic("R7", f"noun cluster of 4 or more: {sentence[:70]}...")
                    break

    if soft and not detail:
        rep.warn(where, "STE heuristics, not blocking: " + ", ".join(f"{r} ×{n}" for r, n in sorted(soft.items()))
                 + " (ASD_STE_DETAIL=1 lists the sentences)")


# --------------------------------------------------------------------------
# shared checks
# --------------------------------------------------------------------------


def check_keys(where: str, fm: dict, required: list[str], rep: Report) -> None:
    for k in required:
        if not any(a in fm for a in TICKET_ALIASES.get(k, (k,))):
            rep.defect(where, f"front matter is missing '{k}'")


def check_headings(where: str, body: str, expected: list[str], rep: Report) -> None:
    found = heading_order(body)
    if found != expected:
        missing = [h for h in expected if h not in found]
        extra = [h for h in found if h not in expected]
        if missing:
            rep.defect(where, f"missing section(s): {', '.join(missing)}")
        if extra:
            rep.defect(where, f"unexpected section(s): {', '.join(extra)}")
        if not missing and not extra:
            rep.defect(
                where, f"sections are out of order; expected {' -> '.join(expected)}"
            )


def check_anchors(where: str, fm: dict, repo_root: Path, rep: Report, body: str = "", status: str = "",
                  resolve: bool = True) -> None:
    anchors = fm.get("anchors") or []
    if not isinstance(anchors, list):
        rep.defect(where, "'anchors' must be a list")
        return
    # A dossier planned in another checkout (#164): its anchors and baseline
    # were stamped against the planning repository. They are re-pointed at the
    # build repository at Phase 2; until then the mismatch is a warning that
    # names the re-point, never a DEFECT that fails validation.
    planning_repo = str(fm.get("planning_repo") or "").strip()
    for a in anchors if resolve else []:  # `resolve` off: plan_mechanics ready checks them at the baseline commit (#823)
        if ":" not in str(a):
            rep.defect(where, f"anchor '{a}' is not in path:line form")
            continue
        path_part, _, line_part = str(a).rpartition(":")
        target = repo_root / path_part
        if not target.exists():
            if planning_repo:
                rep.warn(
                    where,
                    f"anchor '{a}' does not resolve in the build repository — "
                    f"stamped against the planning repository ({planning_repo}); "
                    f"/work-on Phase 2 re-points it (a missing docs/research/ "
                    f"prefix is the recorded shape)",
                )
                continue
            rep.defect(where, f"anchor '{a}' points at a file that does not exist")
            continue
        if not line_part.isdigit():
            rep.defect(where, f"anchor '{a}' has a non-numeric line")
            continue
        n = len(target.read_text(errors="replace").split("\n"))
        if int(line_part) > n:
            rep.warn(
                where,
                f"anchor '{a}' is past the end of the file ({n} lines)"
                + (" — planned against another checkout" if planning_repo else ""),
            )
    # the cited symbol appears on or near the cited line; a dossier planned in another checkout is checked at
    # Phase 2, once its anchors are re-pointed
    if body and status in REVIEW_RULE_STATUSES and not planning_repo:
        for msg in anchor_symbol_findings(body, repo_root):
            _review_emit(rep, "anchor-symbol", where, msg)


ANCHOR_CITE_RE = re.compile(r"`?([\w./-]+\.\w{1,6}):(\d+)(?:[-–](\d+))?`?")
SYMBOL_TOKEN_RE = re.compile(r"`([A-Za-z_][\w:.]*)(?:\(\))?`")
ANCHOR_WINDOW = 8
ABSENCE_RE = re.compile(r"\b(?:no|not|never|absent|missing|without|lacks?|nothing|none|neither|nor|unused|today)\b", re.I)


def _is_symbol(tok: str) -> bool:
    """An identifier worth proving at the anchor: snake_case, CamelCase or a call; not a plain word or a label."""
    if tok in EVIDENCE_LABELS:
        return False
    return "_" in tok or bool(re.search(r"[a-z][A-Z]|^[A-Z][a-z]+[A-Z]", tok))


def _read_lines(root: Path, path: str) -> list[str] | None:
    target = root / path
    return target.read_text(errors="replace").split("\n") if target.is_file() else None


def anchor_symbol_findings(body: str, repo_root: Path, reader=_read_lines) -> list[str]:
    """A `path:line` citation in the prose sits in a sentence that names symbols in backticks: one of them must
    appear within ANCHOR_WINDOW lines of the cited line (the anchor then points at what the sentence claims)."""
    out: list[str] = []
    seen: set[tuple[str, str]] = set()
    for para in re.split(r"\n\s*\n|(?<=[.!?])\s+(?=[A-Z])|\n(?=\s*(?:[-*]|\d+[.)])\s)", body):
        cites = list(ANCHOR_CITE_RE.finditer(para))
        if not cites:
            continue
        if ABSENCE_RE.search(para):
            continue  # a sentence about what does NOT exist cites a line only for the surrounding code
        syms: list[str] = []
        for tok in SYMBOL_TOKEN_RE.findall(para):
            if ANCHOR_CITE_RE.fullmatch(tok) or "/" in tok:
                continue
            leaf = re.split(r"::|\.", tok)[-1]
            if len(leaf) >= 4 and _is_symbol(leaf) and leaf not in syms:
                syms.append(leaf)
        if not syms:
            continue
        for c in cites:
            path, a, b = c.group(1), int(c.group(2)), c.group(3)
            if (path, c.group(2)) in seen:
                continue
            seen.add((path, c.group(2)))
            lines = reader(repo_root, path)
            if lines is None or a > len(lines):
                continue
            hi = int(b) if b else a
            window = "\n".join(lines[max(0, a - 1 - ANCHOR_WINDOW): min(len(lines), hi + ANCHOR_WINDOW)])
            if not any(re.search(r"(?<![\w])" + re.escape(s) + r"(?![\w])", window) for s in syms):
                out.append(f"anchor '{path}:{a}' sits in a sentence that names {', '.join('`'+s+'`' for s in syms[:3])} "
                           f"but none appears within {ANCHOR_WINDOW} lines of that line")
    return out


def check_evidence(where: str, text: str, rep: Report) -> None:
    if not any(lbl in text for lbl in EVIDENCE_LABELS):
        rep.defect(
            where,
            "no evidence label found; every claim needs one of "
            + ", ".join(EVIDENCE_LABELS),
        )


# --------------------------------------------------------------------------
# dossier
# --------------------------------------------------------------------------


def parse_packages(text: str) -> list[tuple[str, list[str]]]:
    """(package label, owned paths) per row, read by header name (#589)."""
    return [(r["label"], r["owned"]) for r in dc.parse_package_rows(text)]


def implementer_packages(rows: list[tuple[str, list[str]]]) -> list[str]:
    """Names of the implementer rows: every row but the `UT` and `IT` test rows (G1 counts these)."""
    return [n for n, _ in rows if n.split(" ", 1)[0] not in ("UT", "IT")]


def check_disjoint(where: str, rows: list[tuple[str, list[str]]], rep: Report) -> None:
    if not rows:
        rep.defect(where, "## Work packages has no rows")
        return
    owner: dict[str, str] = {}
    for name, paths in rows:
        if not paths:
            rep.defect(where, f"package '{name}' owns no paths")
        for p in paths:
            norm = os.path.normpath(p)
            if norm in owner:
                rep.defect(
                    where,
                    f"path '{p}' is owned by both "
                    f"'{owner[norm]}' and '{name}' — owned paths "
                    f"must be disjoint",
                )
            else:
                owner[norm] = name
    # a directory owned by one row and a file under it owned by another
    for a_norm, a_name in owner.items():
        for b_norm, b_name in owner.items():
            if a_norm == b_norm or a_name == b_name:
                continue
            if b_norm.startswith(a_norm.rstrip("/") + os.sep):
                rep.defect(
                    where,
                    f"'{b_norm}' ({b_name}) is inside "
                    f"'{a_norm}' ({a_name}) — owned paths must "
                    f"be disjoint",
                )


# Review-finding clusters that recur across dossiers (owner-approved: a recurring finding becomes a checker
# rule). Each rule applies to a dossier that is not yet `done`/`dropped`, so a built dossier never breaks.
# Severity is per rule: "error" is a DEFECT, "warn" a WARNING (rules whose dry run over the real dossiers
# showed a high false-positive rate start as warnings; see the PR table and references/formats/dossier.md).
REVIEW_RULE_SEVERITY = {
    "contract-failure-doc": "warn",
    "contract-covers-paths": "error",
    "anchor-symbol": "warn",
    "package-guard": "error",
}
REVIEW_RULE_STATUSES = ("planned", "ready")

PATH_TOKEN_RE = re.compile(
    r"(?<![\w/.:-])((?:[\w.-]+/)+[\w.-]+\.(?:rs|py|cs|ts|tsx|js|go|java|kt|toml|ya?ml|json|md|sql|sh|tf|proto|csproj|sln))\b"
)


HEADER_PATH_RE = re.compile(r"^\s*(?://!?/?|#|--|/?\*+)?\s*(?:file:\s*)?" + PATH_TOKEN_RE.pattern.replace("(?<![\\w/.:-])", ""))


def _review_emit(rep: Report, rule: str, where: str, msg: str) -> None:
    text = f"[{rule}] {msg}"
    if REVIEW_RULE_SEVERITY.get(rule) == "error":
        rep.defect(where, text)
    else:
        rep.warn(where, text)


def _path_owned(path: str, owned: list[str]) -> bool:
    norm = os.path.normpath(path)
    for o in owned:
        o = o.strip().strip("`")  # a package table may wrap each path in backticks
        on = os.path.normpath(o.rstrip("*").rstrip("/")) if o.endswith(("*", "/")) else os.path.normpath(o)
        if norm == on or norm.startswith(on.rstrip("/") + os.sep):
            return True
        if any(ch in o for ch in "*?[") and fnmatch.fnmatch(norm, o):
            return True
    return False


def contract_path_findings(contract: str, criteria: str, rows: list[tuple[str, list[str]]]) -> list[str]:
    """Paths the contract block and the criteria's `(owner: <path>; ...)` annotations name that no package owns."""
    owned = [p for _, ps in rows for p in ps]
    named: dict[str, str] = {}
    for blk in re.findall(r"```[\w+-]*\n(.*?)```", contract, re.S):
        for ln in blk.split("\n"):
            # a file header line (`// path/to/file.rs — what changes`); a path in the middle of a sentence is a mention
            m = HEADER_PATH_RE.match(ln)
            if m:
                named.setdefault(m.group(1), "## Contract")
    # test files are owned by the UT/IT rows; a dossier with no test rows (kanban) names its tests elsewhere
    has_test_rows = any(n.split(" ", 1)[0] in ("UT", "IT") for n, _ in rows)
    for m in re.finditer(r"\(owner:\s*(%s)\s*;" % dc.OWNER_PATH_PATTERN, criteria if has_test_rows else ""):
        for p in re.split(r"[,\s]+", m.group(1)):
            if "/" in p and "." in p.rsplit("/", 1)[-1]:
                named.setdefault(p.strip("`"), "## Acceptance criteria")
    return [f"no package owns the file '{p}' named in {src}" for p, src in named.items() if not _path_owned(p, owned)]


def check_contract_covers_paths(where: str, contract: str, criteria: str, rows: list[tuple[str, list[str]]],
                                rep: Report) -> None:
    """Every path the contract or the criteria's owner annotations touch is under some work package's path."""
    for msg in contract_path_findings(contract, criteria, rows):
        _review_emit(rep, "contract-covers-paths", where, msg)


def sibling_test_names(path: str) -> list[str]:
    """The sibling test-file names that conventionally guard `path` (empty for a test file itself)."""
    stem, ext = os.path.splitext(os.path.basename(path))
    if not stem or re.search(r"(^test_|_tests?$|\.(test|spec)$)", stem):
        return []
    return [f"{stem}_test{ext}", f"test_{stem}{ext}", f"{stem}.test{ext}", f"{stem}_tests{ext}",
            f"{stem}.spec{ext}"]


def package_guard_findings(rows: list[tuple[str, list[str]]], repo_root: Path) -> list[str]:
    """LRN-0123, the exact core: a file a package changes whose sibling test exists in the checkout
    and is owned by no package. The caller of an ADDED file leaves no text to find; not checked."""
    flat = [p.strip().strip("`") for _, paths in rows for p in paths]
    out: list[str] = []
    for name, paths in rows:
        for raw in paths:
            path = raw.strip().strip("`")
            if not path or any(ch in path for ch in "*?[") or not (repo_root / path).is_file():
                continue
            for sibling in sibling_test_names(path):
                guard = os.path.join(os.path.dirname(path), sibling)
                if (repo_root / guard).is_file() and not _path_owned(guard, flat):
                    out.append(
                        f"package '{name}' changes {path} but its sibling test {guard} belongs to no "
                        f"package: a test that pins the file goes red after the fan-out. Give {guard} "
                        f"to the same package (LRN-0123)."
                    )
                    break
    return out


def check_package_guards(where: str, rows: list[tuple[str, list[str]]], repo_root: Path, rep: Report) -> None:
    for msg in package_guard_findings(rows, repo_root):
        _review_emit(rep, "package-guard", where, msg)


def check_contract(where: str, text: str, rep: Report) -> None:
    blocks = re.findall(r"```[\w+-]*\n(.*?)```", text, re.S)
    if not blocks:
        rep.defect(where, "## Contract has no fenced code block")
        return
    body_text = "\n".join(blocks)
    if not re.search(r"(///|//!|\*|\"\"\"|'''|<summary>|/\*\*|#)", body_text):
        rep.defect(
            where,
            "## Contract has no documentation comment; every "
            "member states its promise in the language's own "
            "documentation form",
        )
    in_doc = False
    for i, line in enumerate(body_text.split("\n"), 1):
        low = line.strip().lower()
        if low.count('"""') == 1 or low.count("'''") == 1:
            in_doc = not in_doc
            continue
        if in_doc or any(m in low for m in STUB_MARKERS):
            continue
        if BODY_RE.match(line) or ASSIGN_RE.match(line):
            rep.defect(
                where,
                f"## Contract line {i} looks like a body, not a "
                f"signature: {line.strip()[:60]} — bodies belong "
                f"to the implementer",
            )
    for block in re.findall(r"```rust\n(.*?)```", text, re.S):
        for line in block.split("\n"):
            m = re.match(r"\s*fn\s+(\w+)", line)
            if m and "pub" not in line:
                rep.warn(
                    where,
                    f"rust fn '{m.group(1)}' states no visibility — a test "
                    f"only reaches a 'pub' seam",
                )

FAILURE_DOC_RE = re.compile(
    r"\b(errors?|throws?|raises?|fails?|failures?|refus\w+|reject\w*|returns?\s+(?:`?(?:none|null|nothing|empty|false)`?|an?\s+empty)|"
    r"absent|missing|not found|unknown|no such|empty|nothing|`?none`?|`?null`?|`?err\b|panics?)\b",
    re.I,
)
FAILS_SIG_RE = re.compile(r"\bResult<|\bOption<|\bOptional\[|\|\s*None\b|\bthrows\b|\bTask<[^>]*\?|\w\?\s*[;{(]|\bnullable\b|\berror\b", re.I)
KEYED_PARAM_RE = re.compile(
    r"[(,]\s*(?:&?(?:mut\s+)?)?(?:self,\s*)?(?:[\w]+\s+)?(key|id|\w+_id|\w+_key|path|name|expected|prior|limit|token)\s*[:,)=]"
    r"|\b(?:string|int|long|Guid|Uri)\s+(?:key|id|\w+Id|\w+Key|path|name|expected|prior|limit|token)\b",
    re.I,
)
MEMBER_SIG_RE = re.compile(r"^\s*(?:pub(?:\([\w:]+\))?\s+)?(?:async\s+)?(?:fn|def|function|func)\s+(\w+)\s*[(<]"
                           r"|^\s*(?:public|internal|protected)\s+[\w<>\[\]?,. ]+\s+(\w+)\s*\(")


def contract_members(contract: str) -> list[tuple[str, str, str]]:
    """(name, signature, doc) for each member of every fenced block: `///`-style docs above, a docstring below."""
    out: list[tuple[str, str, str]] = []
    for blk in re.findall(r"```[\w+-]*\n(.*?)```", contract, re.S):
        lines = blk.split("\n")
        above: list[str] = []
        for i, ln in enumerate(lines):
            s = ln.strip()
            m = MEMBER_SIG_RE.match(ln)
            if m:
                sig = s
                j = i
                while j + 1 < len(lines) and sig.count("(") > sig.count(")") and j - i < 8:
                    j += 1
                    sig += " " + lines[j].strip()
                doc = list(above)
                k = j + 1
                if k < len(lines) and re.match(r"\s*(\"\"\"|''')", lines[k]):
                    q = lines[k].strip()[:3]
                    doc.append(lines[k])
                    if lines[k].strip().count(q) < 2:
                        k += 1
                        while k < len(lines) and q not in lines[k]:
                            doc.append(lines[k])
                            k += 1
                        if k < len(lines):
                            doc.append(lines[k])
                out.append((m.group(1) or m.group(2), sig, " ".join(doc)))
                above = []
            elif s.startswith(("///", "//", "*", "/**", "#", "[")) or s.endswith("*/"):
                above.append(s)
            elif not s:
                above = [] if not above else above
            else:
                above = []
    return out


def contract_failure_findings(contract: str) -> list[str]:
    out: list[str] = []
    for name, sig, doc in contract_members(contract):
        fails = bool(FAILS_SIG_RE.search(sig)) or bool(re.search(r"\b(throws?|raises?|errors?)\b", doc, re.I))
        keyed = bool(KEYED_PARAM_RE.search(sig))
        if (fails or keyed) and not FAILURE_DOC_RE.search(doc):
            why = "can fail" if fails else "takes a key/id/path argument"
            out.append(f"contract member '{name}' {why} but its doc comment states no failure or absent case "
                       f"(an Errors/Throws/Returns-none/Absent sentence)")
    return out


def check_contract_failure_doc(where: str, contract: str, rep: Report) -> None:
    """A member that can fail or takes a key/id documents its failure or absent case."""
    for msg in contract_failure_findings(contract):
        _review_emit(rep, "contract-failure-doc", where, msg)



# --------------------------------------------------------------------------
# contract shape checks (#851, #862) and the profile-driven ones (#855, #873, #854), run before the fan-out
# --------------------------------------------------------------------------

TS_LANGS = {"ts", "tsx", "typescript", "js", "jsx", "javascript", "mts", "cts", ""}
ANNOTATED_FRAMEWORK_RE = re.compile(r"^\s*export\s+const\s+(\w+)\s*:\s*((?:Pg|MySql|SQLite)Table|InngestFunction)\b")
OBJ_MEMBER_START_RE = re.compile(r"\s*(?:readonly\s+)?[\w$]+\??\s*:")
OBJ_MEMBER_RE = re.compile(r"^(?:readonly\s+)?([\w$]+)(\??)\s*:\s*(.+)$", re.S)
DOC_KEEPALIVE_TAG_RE = re.compile(r"@(?:internal|public|alpha|beta|knipignore)\b")


def contract_code_blocks(contract: str) -> list[tuple[str, int, list[str]]]:
    """(fence language, 1-based contract line of the first body line, body lines) of each fenced block."""
    out: list[tuple[str, int, list[str]]] = []
    lines = contract.split("\n")
    i = 0
    while i < len(lines):
        m = re.match(r"\s*```([\w+-]*)", lines[i])
        if m:
            j = next((k for k in range(i + 1, len(lines)) if lines[k].strip().startswith("```")), len(lines))
            out.append((m.group(1).lower(), i + 2, lines[i + 1:j]))
            i = j
        i += 1
    return out


def _match_brace(text: str, i: int) -> int:
    depth = 0
    for k in range(i, len(text)):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return k
    return -1


def _object_members(inner: str) -> list[str]:
    """The members of an object type literal's inside, split at depth 0 on `;`, `,` and on a newline that starts a
    new `name:` member; whitespace collapsed."""
    parts: list[str] = []
    depth = 0
    cur: list[str] = []
    for k, ch in enumerate(inner):
        if ch in "{([<":
            depth += 1
        elif ch in "})]>" and not (ch == ">" and k and inner[k - 1] == "="):
            depth -= 1
        if depth == 0 and (ch in ";," or (ch == "\n" and OBJ_MEMBER_START_RE.match(inner, k + 1))):
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [re.sub(r"\s+", " ", x).strip() for x in parts if x.strip()]


def repeated_object_literals(contract: str) -> list[tuple[str, int, int]]:
    """(normalised literal, first contract line, count) for each object type literal of two or more members that
    appears in more than one place of the contract's TypeScript/JavaScript blocks (#851). A `type X = {...}`
    declaration, an `interface`, a `class` and a value (`= {...}`) are the one place a shape is named, not a repeat."""
    seen: dict[str, list[int]] = {}
    for lang, first, body in contract_code_blocks(contract):
        if lang not in TS_LANGS:
            continue
        text = "\n".join(re.sub(r"(?<![:\w])//.*$", "", ln) for ln in body)
        text = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
        for i, ch in enumerate(text):
            if ch != "{":
                continue
            before = text[:i].rstrip()
            if not before or not (before[-1] in ":<|&,[" or before.endswith("=>")):
                continue
            j = _match_brace(text, i)
            if j < 0:
                continue
            members = _object_members(text[i + 1:j])
            parsed = [OBJ_MEMBER_RE.match(x) for x in members]
            if len(members) < 2 or not all(parsed):
                continue
            key = "{ " + "; ".join(sorted(f"{m.group(1)}{m.group(2)}: {re.sub(r' +', ' ', m.group(3)).strip()}" for m in parsed)) + " }"
            seen.setdefault(key, []).append(first + text.count("\n", 0, i))
    return [(k, v[0], len(v)) for k, v in seen.items() if len(v) > 1]


def annotated_framework_findings(contract: str) -> list[tuple[int, str, str]]:
    """(contract line, name, annotation) of each `export const x: PgTable` / `: InngestFunction` (#862): the
    annotation erases the column types and type arguments the consumers read, so the stub cannot be faithful."""
    out = []
    for lang, first, body in contract_code_blocks(contract):
        if lang not in TS_LANGS:
            continue
        for k, ln in enumerate(body):
            m = ANNOTATED_FRAMEWORK_RE.match(ln)
            if m:
                out.append((first + k, m.group(1), m.group(2)))
    return out


def contract_shape_findings(contract: str) -> list[str]:
    out = []
    for line, name, ann in annotated_framework_findings(contract):
        form = "inngest.createFunction(...)" if ann == "InngestFunction" else "pgTable(...)"
        out.append(f"contract line {line}: `export const {name}: {ann}` erases the shape every importer reads and the "
                   f"stub cannot be written faithfully; declare it by its initializer, `export const {name} = {form}`, "
                   f"with its column list or options, so the inferred type is the contract")
    for lit, line, n in repeated_object_literals(contract):
        out.append(f"contract line {line}: the object type literal `{lit[:90]}` appears {n} times; declare it once as an "
                   f"exported `type` alias in the module that owns it and name that alias in every member")
    return out


def check_contract_shapes(where: str, contract: str, rep: Report) -> None:
    for msg in contract_shape_findings(contract):
        rep.defect(where, f"[contract-shape] {msg}")


def doc_tag_keepalive_findings(contract: str) -> list[str]:
    """A contract doc comment that carries prose and an `@internal`/`@public` tag: under `strip_before_push` the
    strip removes it with the prose, so a keep-alive written there never reaches the dead-export gate (#855)."""
    out = []
    for lang, first, body in contract_code_blocks(contract):
        if lang not in TS_LANGS:
            continue
        text = "\n".join(body)
        for m in re.finditer(r"/\*\*(.*?)\*/", text, re.S):
            doc = m.group(1)
            tag = DOC_KEEPALIVE_TAG_RE.search(doc)
            rest = re.sub(r"[\s*]+", " ", DOC_KEEPALIVE_TAG_RE.sub("", doc)).strip()
            if tag and rest:
                out.append(f"contract line {first + text.count(chr(10), 0, m.start())}: `{tag.group(0)}` in a doc comment "
                           f"keeps nothing alive under `contract_docs: strip_before_push` (the strip removes the comment "
                           f"before the dead-export gate runs); name the export and its first reader in the repository's "
                           f"dead-export configuration, in a work package that owns that file")
    return out


TAG_LINE_RE = re.compile(r"@(external-contract|invariant)\b(.*)$")
DEFAULT_TAG_SHAPES = {
    "external-contract": (re.compile(r"^(?://|#) @external-contract \S+: \S.*$"),
                          "`// @external-contract <topic>: <text>`, one whole line, a one-token topic"),
    "invariant": (re.compile(r"^(?://|#) @invariant \S.*$"), "`// @invariant <text>`, one whole line"),
}


def tag_comment_findings(contract: str, shape: str | None = None) -> list[str]:
    """Each `@external-contract` / `@invariant` tag of the contract as the strip writes it (one whole line,
    `// @tag text`) against the allowed shape: the profile's `contract_lint.tag_shape`, else the built-in one (#873)."""
    out = []
    custom = re.compile(shape) if shape else None
    for lang, first, body in contract_code_blocks(contract):
        for k, ln in enumerate(body):
            m = TAG_LINE_RE.search(ln)
            if not m or not ln.strip().startswith(("//", "*", "/**", "#")):
                continue
            tag = m.group(1)
            text = re.sub(r"\s*\*/\s*$", "", m.group(2)).strip()
            comment = "#" if lang in ("py", "python") else "//"
            kept = f"{comment} @{tag} {text}"
            rx, allowed = (custom, f"the profile's contract_lint.tag_shape /{shape}/") if custom else DEFAULT_TAG_SHAPES[tag]
            if not rx.search(kept):
                out.append(f"contract line {first + k}: the kept tag `{kept[:80]}` breaks the comment lint; the allowed shape is {allowed}")
    return out


def layer_rule_findings(contract: str, rules: list[dict], worktree: Path | None) -> list[str]:
    """Each line of a contract block (and of its stub file under `worktree`) that a profile layer rule forbids (#854)."""
    import fnmatch
    import dossier_edit
    if not rules:
        return []
    lines = contract.split("\n")
    try:
        blocks = dossier_edit.contract_blocks(["## Contract", *lines])
    except dossier_edit.Refused:
        return []
    out = []
    for path, a, b in blocks:
        for rule in rules:
            if not fnmatch.fnmatch(path, rule["paths"]):
                continue
            rx = re.compile(rule["forbid"])
            for k, ln in enumerate(lines[a - 1:b - 1]):
                if rx.search(ln):
                    out.append(f"contract line {a + k}: `{path}` holds `{ln.strip()[:70]}`, which the layer rule forbids: {rule['rule']}")
            stub = (worktree / path) if worktree else None
            if stub and stub.is_file():
                for n, ln in enumerate(stub.read_text(encoding="utf-8", errors="replace").split("\n"), 1):
                    if rx.search(ln):
                        out.append(f"{path}:{n} holds `{ln.strip()[:70]}`, which the layer rule forbids: {rule['rule']}")
    return out


def check_contract_lint(path: Path, text: str, root: Path, worktree: Path | None) -> int:
    """The contract checks that need no agent, run before the fan-out: repeated object literals and annotated
    framework objects (#851, #862), and under the repository profile the doc-tag keep-alive (#855), the kept tag
    comment shape (#873) and the layer rules (#854). A DEFECT per finding."""
    contract = sections(text).get("## Contract", "")
    if not contract:
        return 0
    findings = contract_shape_findings(contract)
    try:
        strip = repo_profile.get(str(root), "contract_docs") == "strip_before_push"
        shape = repo_profile.get(str(root), "contract_lint.tag_shape")
        rules = repo_profile.get(str(root), "contract_lint.layer_rules") or []
    except (repo_profile.ProfileError, KeyError):
        strip, shape, rules = False, None, []
    if strip:
        findings += doc_tag_keepalive_findings(contract)
        findings += tag_comment_findings(contract, shape)
    findings += layer_rule_findings(contract, rules, worktree)
    for msg in findings:
        print(f"DEFECT  {path.name}: {msg}")
    if not findings:
        print(f"ok      {path.name}: the contract's shapes, kept tags and layers pass the pre-fan-out lint")
    return 1 if findings else 0


CRITERION_OWNER_RE = dc.CRITERION_OWNER_RE  # the shared owner/env grammar (driver_common, issue #852)


CHECK_LINE_RE = re.compile(r"\bCheck:(?P<rest>.*?)(?:\(owner:|$)")


def flow2_criterion_defect(item: str) -> str | None:
    """The DEFECT text for one flow-2 criterion, or None: an optional `Check: `<command>`` fitness function must
    name a command. No check reads the shape of the sentence."""
    num = re.match(r"^(\d+)", item)
    label = f"criterion {num.group(1)}" if num else "criterion"
    chk = CHECK_LINE_RE.search(item)
    if chk and not re.search(r"`[^`\s][^`]*`", chk.group("rest")):
        return f"{label} has 'Check:' with no command; write Check: `<command>`: {item[:70]}"
    return None


def check_criteria(where: str, text: str, rep: Report, flow2: bool = False, review: bool = False) -> None:
    items = [ln.strip() for ln in text.split("\n") if re.match(r"^\s*\d+[.)]\s+\S", ln)]
    if not items:
        rep.defect(where, "## Acceptance criteria has no numbered items")
        return
    for item in items:
        low = item.lower()
        if flow2:
            problem = flow2_criterion_defect(item)
            if problem:
                rep.defect(where, problem)
        concrete = bool(re.search(r"\d", item) or "`" in item)
        if review:
            # the list number and the owner annotation carry digits of their own; judge the claim alone
            claim = CRITERION_OWNER_RE.sub("", re.sub(r"^\s*\d+[.)]\s+", "", item))
            concrete = bool(re.search(r"\d", claim) or "`" in claim)
        if not concrete:
            rep.warn(
                where, f"criterion names no concrete value or identifier: {item[:70]}"
            )
        if "unverifiable-locally" in low and not re.search(
            r"\b(via|substitute|defer)", low
        ):
            rep.defect(
                where,
                f"criterion is UNVERIFIABLE-LOCALLY with no "
                f"substitute named: {item[:70]}",
            )
        if not CRITERION_OWNER_RE.search(item):
            rep.defect(
                where,
                f"criterion names no owner test file and no run "
                f"environment; append '(owner: <test path>; "
                f"env: <where it runs>)': {item[:70]}",
            )


def _records():
    """build_records.py, beside this script (the one reader of the record formats)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import build_records

    return build_records


CONTRACT_HEADING_LABEL_RE = re.compile(r"^(?:new|changed|modified|added|updated|existing)\s*:\s*", re.I)


def contract_paths(contract: str) -> list[str]:
    """The files the contract names: each `### <path>` heading under `## Contract`
    (`### Definitions` is prose, not a file). A leading `New:` / `Changed:` label and a trailing
    parenthetical are not part of the path: ``### New: `src/a.py` (stubs)`` names `src/a.py` (#723)."""
    out = []
    for m in re.finditer(r"^###[ \t]+([^\n]*)$", contract, re.M):
        head = CONTRACT_HEADING_LABEL_RE.sub("", m.group(1).strip(), count=1)
        tick = re.match(r"`([^`]+)`", head)
        path = tick.group(1).strip() if tick else (head.split() or [""])[0].strip("`")
        path = re.sub(r"\s*\([^)]*\)$", "", path).strip()
        if path and not path.lower().startswith("definitions"):
            out.append(path)
    return out


CONTRACT_MEMBER_RE = re.compile(r"\b(?:def|fn|func|function)\s+([A-Za-z_]\w*)")


CHECKLIST_ID_RE = re.compile(r"^(?:[A-Z]+\d+(?:\.\d+)*\s+)?(?:\[[^\]]*\]\s+)*")


def checklist_member_name(member: str) -> str:
    """The member a checklist line names, read after its `<PREFIX><n>.<m>` id and any `[tag]`
    (`NU1.1 [whole-value] escaped_path_text` -> `escaped_path_text`), last `.`/`:`/`#` segment."""
    bare = CHECKLIST_ID_RE.sub("", member.strip(), count=1) or member
    return re.split(r"[.:#]", bare)[-1].strip().strip("()")


def check_checklist(where: str, path: Path, fm: dict, contract: str, log: str, status: str, rep: Report) -> None:
    """The promise checklist is an artefact, `.discovery/checklists/<ID>.md`, not a log mention.
    It must exist once the build is past planning, and its members must be in the contract.
    A contract member (def/fn/func/function) with no checklist line is a WARNING: a member with
    no stated promise legitimately has none."""
    if status not in {"building", "review", "pr", "done"}:
        return
    sev = rep.warn if status == "building" else rep.defect
    f = path.parent.parent / "checklists" / f"{fm.get('id')}.md"
    if not f.is_file():
        if "PROMISE_CHECKLIST" in log:
            rep.warn(where, f"promise checklist only named in the Build log (legacy); write {f.name} with "
                            f"`build_records.py checklist write {fm.get('id')} --from-file F`")
            return
        sev(where, f"status is '{status}' but there is no promise checklist artefact "
                   f".discovery/checklists/{fm.get('id')}.md (`build_records.py checklist write`)")
        return
    members = _records().checklist_members(f.read_text(encoding="utf-8"))
    if not members:
        rep.defect(where, f"checklist {f.name} holds no `<member> — <category>: <promise>` line")
        return
    phantom = [m for m in members if not re.search(r"(?<![\w])" + re.escape(checklist_member_name(m)) + r"(?![\w])", contract)]
    if phantom:
        rep.defect(where, f"checklist {f.name} names members the contract does not: {', '.join(phantom)}")
    tails = {checklist_member_name(m) for m in members}
    uncovered = sorted({m for m in CONTRACT_MEMBER_RE.findall(contract) if m not in tails and m not in members})
    if uncovered:
        rep.warn(where, f"contract members with no checklist line (fine when the docs state no promise): "
                        f"{', '.join(uncovered)}")


def check_deferred_record(where: str, path: Path, fm: dict, log: str, status: str, rep: Report) -> None:
    """The deferred ledger is a record, `.discovery/deferred/<ID>.yaml`: items (possibly none)
    plus `sources`. Status `done` needs it; a record that exists is checked at any status."""
    f = path.parent.parent / "deferred" / f"{fm.get('id')}.yaml"
    if f.is_file():
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError as exc:
            rep.defect(where, f"{f.name} is not readable: {exc}")
            return
        for problem in _records().validate_deferred(data if isinstance(data, dict) else {}):
            rep.defect(where, f"deferred record {f.name}: {problem}")
        return
    if status == "done":
        if "DEFERRED" in log:
            rep.warn(where, "deferred ledger only in the Build log (legacy); "
                            "`build_records.py deferred add|none` writes the record")
        else:
            rep.defect(
                where,
                "status is 'done' but there is no deferred record "
                f".discovery/deferred/{fm.get('id')}.yaml; /work-on Phase 9 writes it "
                "(`build_records.py deferred add`, or `deferred none --source ...` when nothing was left)",
            )


ROW3_RE = re.compile(r"^\W*ARBITRATION\b[^\n]*?\brows?\s*3\b", re.M)


def check_contract_fix_lessons(where: str, fm: dict, contract: str, repo_root: Path, status: str, rep: Report,
                               log: str = "") -> None:
    """A row-3 arbitration (the contract was ambiguous) is fixed by a commit that names its lesson in a
    `Lesson:` git trailer. Each row-3 ARBITRATION line in the build log needs one such commit after
    `contract_commit` touching a contract file. Implementer bodies and row-1/2 fixes touch the same
    files and need no trailer, so only the count is checked. Silent without git, a worktree, or a
    recorded contract commit."""
    if status not in {"building", "review", "pr", "done"}:
        return
    row3 = len(ROW3_RE.findall(log))
    base = str(fm.get("contract_commit") or "").strip()
    paths = contract_paths(contract)
    wt = str(fm.get("worktree") or "").strip()
    cwd = (repo_root / wt).resolve() if wt else repo_root
    if not row3 or not base or not paths or not cwd.is_dir():
        return
    try:
        out = git_out(cwd, "log", "--no-merges", "--format=%H%x00%B%x01", f"{base}..HEAD", "--", *paths)
    except RuntimeError:
        return
    lessons = sum(
        1 for chunk in out.split("\x01")
        if chunk.strip() and re.search(r"^Lesson:\s*\S", chunk.partition("\x00")[2], re.M)
    )
    if lessons < row3:
        rep.defect(
            where,
            f"{row3} row-3 arbitration(s) in the build log but {lessons} commit(s) after the contract "
            f"commit {base[:8]} carry a `Lesson:` trailer; a contract fix names the lesson in its commit message",
        )


SYNC_LOG_RE = re.compile(r"^\W*(SYNC|CENSUS-SYNC|SUITE|GATES(?=: run )):(?P<rest>.*)$", re.M)
LIB_EVIDENCE_RE = re.compile(r"\blib=(\S+)")
LIB_EVIDENCE_OK_RE = re.compile(r"^[^\s:@]+:\d+(?:-\d+)?@[^\s,;)]+$")


def check_census_after_sync(where: str, rep: Report, log: str = "") -> None:
    """A `SYNC: merged ...` line (a mid-build base sync that brought files in) followed by a `SUITE:` or
    `GATES: run` line with no `CENSUS-SYNC:` between them is a WARNING (#647): the merged-in files were never searched for
    the Phase 3 census pins. `SYNC: target unmoved` brought nothing in and needs none."""
    pending = False
    for m in SYNC_LOG_RE.finditer(log):
        kind, rest = m.group(1), m.group("rest")
        if kind == "SYNC":
            pending = "unmoved" not in rest.lower()
        elif kind == "CENSUS-SYNC":
            pending = False
        elif pending:
            rep.warn(
                where,
                "a `SYNC: merged` line is followed by a `SUITE:` or `GATES: run` line with no `CENSUS-SYNC:` between them; "
                "re-run the Phase 3 census over the merged-in files and log "
                "`CENSUS-SYNC: <files> — <literal searched> — <hits and owner | none>`",
            )
            pending = False


def check_arbitration_lib(where: str, rep: Report, log: str = "") -> None:
    """A row-3 `ARBITRATION:` line that carries `lib=` carries it as `<path>:<line>@<version>` (#643):
    the library's source at the pinned version, read before the contract sentence was rewritten."""
    for m in ROW3_RE.finditer(log):
        line = log[m.start():].split("\n", 1)[0]
        for lib in LIB_EVIDENCE_RE.findall(line):
            if not LIB_EVIDENCE_OK_RE.match(lib):
                rep.warn(where, f"row-3 ARBITRATION `lib={lib}` is not `<path>:<line>@<version>` (the library at the pinned version)")


SETTLED_SITE_RE = re.compile(
    r"^\W*(?:AMBIGUITY-SETTLED|PROVISIONAL-RULING)\b[^\n]*?\bsite=([^\s:]+)::(\S+?)(?=[\s,;)]|$)", re.M)
# The first `CONTRACT-REVIEW:` (or `ROUTE:`) line of the /work-on run. A settle line above it was logged by
# /plan (plan-time); one below it was logged by this run's Phase 3 (build-time) (#722, #723).
RUN_MARKER_RE = re.compile(r"^\W*(?:CONTRACT-REVIEW|ROUTE)\s*:", re.M)


def _site_pathspec(path: str) -> str:
    """The git pathspec of a settled site. A bare file name (`Foo.cs`) matches in any directory (#722)."""
    return f":(glob)**/{path}" if "/" not in path else path


def _fork_point(cwd: Path, fm: dict) -> str:
    """Where this branch left its base: the merge-base with the first of origin/HEAD, origin/production,
    origin/main, production, main, master that is not HEAD itself, else `baseline_commit`. '' = unknown."""
    for ref in ("origin/HEAD", "origin/production", "origin/main", "production", "main", "master"):
        try:
            mb = git_out(cwd, "merge-base", ref, "HEAD").strip()
            head = git_out(cwd, "rev-parse", "HEAD").strip()
        except RuntimeError:
            continue
        if mb and mb != head:
            return mb
    base = str(fm.get("baseline_commit") or "").strip()
    if re.fullmatch(r"[0-9a-f]{7,40}", base):
        try:
            return git_out(cwd, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}").strip()
        except RuntimeError:
            return ""
    return ""


def _site_touched(diff: str, name: str) -> bool:
    for hunk in re.split(r"^@@", diff, flags=re.M)[1:]:
        lines = hunk.splitlines()
        changed = any(ln[:1] in "+-" for ln in lines[1:])
        if changed and re.search(rf"\b{re.escape(name)}\b", hunk):
            return True
    return False


def check_settled_sites(where: str, fm: dict, repo_root: Path, status: str, rep: Report, log: str = "") -> None:
    """Every settled ambiguity writes its reading into the doc comment, so the stub diff must touch the
    settled SITE: a changed hunk of `<path>` whose lines (changed, or the one line beside them) name the
    member. A `site=<path>::<member>` on an `AMBIGUITY-SETTLED` or `PROVISIONAL-RULING` line is the key; a
    log line with no `site=` (an older dossier) is not checked. Silent without git or a worktree.

    * A bare file name (`site=Foo.cs::Bar`) matches the file in any directory (#722).
    * A plan-time settle (logged above the run's first `CONTRACT-REVIEW:` / `ROUTE:` line) was committed
      by /plan, at or before `contract_review`; it is checked over `<fork point>..HEAD`, and skipped when
      the fork point is unknown (#723).
    * A build-time settle is checked over `contract_review..HEAD`; with no recorded sha it is skipped.
    * A site whose file no longer exists at HEAD is a WARNING, not a defect (the file was redesigned away)."""
    if status not in {"building", "review", "pr", "done"}:
        return
    marker = RUN_MARKER_RE.search(log)
    cut = marker.start() if marker else len(log)
    plan_sites = {(m.group(1), m.group(2)) for m in SETTLED_SITE_RE.finditer(log) if m.start() < cut}
    build_sites = {(m.group(1), m.group(2)) for m in SETTLED_SITE_RE.finditer(log) if m.start() >= cut}
    base = str(fm.get("contract_review") or "").strip()
    wt = str(fm.get("worktree") or "").strip()
    cwd = (repo_root / wt).resolve() if wt else repo_root
    if not (plan_sites or build_sites) or not cwd.is_dir():
        return
    if not re.fullmatch(r"[0-9a-f]{7,40}", base):
        base = ""
    fork = _fork_point(cwd, fm) if plan_sites else ""
    jobs = [(site, fork, "fork point") for site in sorted(plan_sites)] + \
           [(site, base, "contract review") for site in sorted(build_sites - plan_sites)]
    for (path, member), start, what in jobs:
        if not start:
            continue
        name = re.split(r"[.#:]+", member)[-1].strip("()")
        spec = _site_pathspec(path)
        try:
            if not git_out(cwd, "ls-files", "--", spec).strip():
                rep.warn(where, f"settled site {path}::{member}: no file {path} at HEAD; "
                                "was it renamed or removed by a redesign?")
                continue
            diff = git_out(cwd, "diff", "-U1", f"{start}..HEAD", "--", spec)
        except RuntimeError:
            return
        if not _site_touched(diff, name):
            rep.defect(
                where,
                f"settled site {path}::{member} but the stub diff {start[:8]}..HEAD ({what}) of {path} touches no "
                f"documentation comment of `{name}`; a settled ambiguity writes the chosen reading into the "
                "doc comment as a statement (a ruling that only cites the dossier does not count)",
            )


# --------------------------------------------------------------------------
# visual review gate (VR-05)
# --------------------------------------------------------------------------

# The gate applies to a dossier whose front matter carries a `visual_review:` field. The Phase 3
# visual-review step writes it (`dossier_edit.py set <dossier> 'visual_review=required'`) before it
# runs, so a build that started before this step existed - including one still running when the
# plugin updates - is never flagged retroactively.
VISUAL_REVIEW_RE = re.compile(r"^\s*[-*]?\s*VISUAL-REVIEW:\s*(.+?)\s*$", re.M)
VISUAL_REVIEW_APPROVED_RE = re.compile(
    r"^approved\b.*?\bL0\s+(\d+)\b(?:.*?\bL1\s+(\d+)\b)?.*?\bL2\s+(\d+)\b", re.I)
# `seq <n>`: the number of sequence diagrams the owner approved (seq-preview/ auto-drafts plus arch drafts of view seq).
# Required on a line without `L1` (the Flow view is no review tab since PR #657); `arch seq-<stem> <n>` is an arch entry, not this.
VISUAL_REVIEW_SEQ_RE = re.compile(r"(?<!arch )\bseq\s+(\d+)\b", re.I)
VISUAL_REVIEW_ARCH_RE = re.compile(r"\barch\s+([A-Za-z0-9][A-Za-z0-9_-]*)\s+(\d+)\b", re.I)
VISUAL_REVIEW_CHANGES_RE = re.compile(r"^changes requested\b.*\S", re.I)
# `skipped — <reason>`: the step does not apply (an unsupported repository) or the owner said go on without
# diagrams. `skipped-error` has no whitespace after `skipped`, so it never matches.
# `skipped-<kind> — <reason>` (e.g. `skipped-unsupported`, `skipped-language`) is the same record with a kind.
VISUAL_REVIEW_SKIPPED_RE = re.compile(r"^skipped(?:-(?!error\b)[a-z]\w*\s*|\s+)[—–-]+\s*\S", re.I)
VISUAL_REVIEW_SKIPPED_ERROR_RE = re.compile(r"^skipped-error\b", re.I)
VISUAL_REVIEW_VIEWS = (("l0.json", "L0"), ("l1.json", "L1"), ("l2.json", "L2"))
# The decision flow (decision.json) is a fourth reviewed diagram, there only when the change has branches. Its entry
# on the approved line is `decision <n>` (the node count); `decision none — <reason>` records that the branch rule
# matched on wording alone (no condition in the changed behaviour) and no diagram was drawn.
VISUAL_REVIEW_DECISION_RE = re.compile(r"\bdecision\s+(\d+)\b", re.I)
VISUAL_REVIEW_DECISION_NONE_RE = re.compile(r"\bdecision\s+none\s*[—–-]+\s*\S", re.I)
# The branch rule, mechanical and read from the dossier's `## Acceptance criteria` only: the change has branches
# when a criterion names a condition, an error end or a retry. vr_prepare (PR F) refines it with the code's branches.
BRANCH_RE = re.compile(
    r"\b(if|else|otherwise|unless|retr(?:y|ies|ied)|falls? back|fallback|on (?:error|failure|timeout)|"
    r"errors?|fail(?:s|ed|ure|ures)?|reject(?:s|ed)?|invalid|timeouts?)\b", re.I)


def branch_markers(dossier_text: str) -> list[str]:
    """The distinct branch words (lower case, sorted) of the dossier's `## Acceptance criteria`; [] = no branches."""
    crit = sections(dossier_text).get("## Acceptance criteria", "")
    return sorted({m.group(1).lower() for m in BRANCH_RE.finditer(crit)})


def decision_needed(dossier_text: str) -> bool:
    """The branch rule: True when the change has branches, so Phase 3 draws decision.json for the owner."""
    return bool(branch_markers(dossier_text))


def _dossier_text(*roots: Path | None, dossier_id: str) -> str:
    for r in roots:
        ddir = r / ".discovery" / "dossiers" if r else None
        files = sorted(ddir.glob(f"{dossier_id}-*.md")) + sorted(ddir.glob(f"{dossier_id}.md")) if ddir and ddir.is_dir() else []
        if files:
            try:
                return files[0].read_text(encoding="utf-8")
            except OSError:
                return ""
    return ""


def visual_review_applies(fm: dict) -> bool:
    return "visual_review" in fm


def visual_review_problems(fm: dict, log: str, root: Path, worktree: Path | None = None) -> list[str]:
    """What is wrong with a dossier's visual review, [] when it is fine or does not apply.

    Needs, for a dossier the gate applies to (``visual_review_applies``): a ``VISUAL-REVIEW:`` line
    in the build log, the last one being ``approved — L0 <n>, L2 <n>, seq <n>[, decision <n>][, arch <stem> <n> ...]`` (a line from
    before the Flow view left the review carries ``L1 <n>`` instead of ``seq <n>`` and is still accepted) (a ``changes
    requested — <ids>`` line sends Phase 3 back to the contract; it is history, not a pass), and
    ``.discovery/visual-review/<ID>/l0.json``, ``l1.json`` and ``l2.json``, each valid under
    ``vr_graph.py validate`` with the view its name says, whose node counts equal the line's (l1.json is the hidden
    input of the sequence drafts: its count is checked only on a line that names ``L1``). ``seq <n>`` must equal the
    number of sequence diagrams (``vr_graph.sequence_count``) and be at least 1. Every ``Diagrams new:`` stem of the dossier needs its draft
    ``arch/<stem>.json`` (valid, node count equal to its ``arch <stem> <n>`` entry), and every draft present
    needs an entry; a dossier with no stems and no drafts keeps the older line without arch entries. (The PR
    gate's ``Diagram <stem> not added:`` escape concerns docs/architecture at PR time and does not excuse a
    missing draft here.)

    A skip is a valid record and needs no view files: a front-matter ``visual_review`` that starts with
    ``skipped`` (Phase 3 sets ``skipped — <reason>`` for a repository the review does not support, today
    anything without a ``Cargo.toml``), or a last line ``skipped — <reason>`` (also what the orchestrator
    records when the owner said to go on without diagrams). ``skipped-error — <step>`` is not a record: it
    is a failure to report, so the orchestrator asks the owner, then records ``skipped — <reason>``."""
    if not visual_review_applies(fm):
        return []
    if str(fm.get("visual_review") or "").strip().lower().startswith("skipped"):
        return []
    lines = VISUAL_REVIEW_RE.findall(log)
    if not lines:
        return ["no VISUAL-REVIEW: line in ## Build log. Phase 3 runs the diagram step on every build: "
                "`VISUAL-REVIEW: approved — L0 <n>, L2 <n>, seq <n>, arch <stem> <n> (<dashboard link>)` "
                "(the arch entries: one per `Diagrams new:` stem, none when the dossier lists none)"]
    last = lines[-1]
    if VISUAL_REVIEW_SKIPPED_RE.match(last):
        return []
    if VISUAL_REVIEW_SKIPPED_ERROR_RE.match(last):
        return ["the last VISUAL-REVIEW: line is 'skipped-error': the diagram step failed. Report it and ask the "
                "owner; if the owner says go on without diagrams, record `VISUAL-REVIEW: skipped — <reason>`"]
    approved = VISUAL_REVIEW_APPROVED_RE.match(last)
    if not approved:
        if VISUAL_REVIEW_CHANGES_RE.match(last):
            return ["the last VISUAL-REVIEW: line is 'changes requested': revise the contract in Phase 3, "
                    "run the diagram step again and record 'approved'"]
        return [f"the last VISUAL-REVIEW: line is not well formed: {last[:80]!r}. Use "
                "`approved — L0 <n>, L2 <n>, seq <n>[, arch <stem> <n>]`, `changes requested — <element ids>` or `skipped — <reason>`"]
    dossier_id = str(fm.get("id") or "").strip()
    base = None
    for cand in (worktree, root):
        if cand and (cand / ".discovery" / "visual-review" / dossier_id).is_dir():
            base = cand
            break
    if base is None:
        return [f".discovery/visual-review/{dossier_id}/ is missing: the diagram step wrote no l0.json, l1.json, l2.json"]
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import vr_graph
    except ImportError:
        return ["vr_graph.py is not beside this script; the visual-review files cannot be validated"]
    problems: list[str] = []
    for (name, view), claimed in zip(VISUAL_REVIEW_VIEWS, approved.groups()):
        f = base / ".discovery" / "visual-review" / dossier_id / name
        if not f.is_file():
            problems.append(f"{f.relative_to(base)} is missing")
            continue
        try:
            graph = vr_graph.load(str(f))
        except (OSError, ValueError) as exc:
            problems.append(f"{name} is not readable: {exc}")
            continue
        for issue in vr_graph.validate(graph, root=str(base)):
            problems.append(f"{name}: {issue.get('code')} {issue.get('path')}: {issue.get('message')}")
        if isinstance(graph, dict) and graph.get("view") != view:
            problems.append(f"{name}: view is {graph.get('view')!r}, expected {view!r}")
        used = vr_graph.budget(graph).get("used") if isinstance(graph, dict) else None
        if claimed is None:
            continue  # l1.json on a line without L1: validated above, its count is not on the line
        if used is not None and used != int(claimed):
            problems.append(f"{name}: the VISUAL-REVIEW: line says {view} {claimed}, the file holds {used}")
    seq = VISUAL_REVIEW_SEQ_RE.search(last)
    vdir = base / ".discovery" / "visual-review" / dossier_id
    if seq is None and approved.group(2) is None:
        problems.append("the approved line names neither `seq <n>` nor `L1 <n>`: record `seq <n>`, the number of sequence diagrams the owner approved")
    elif seq is not None:
        have = vr_graph.sequence_count(str(vdir))
        if have < 1:
            problems.append("the approved line says seq " + seq.group(1) + " but the review has no sequence diagram: the sequence part is mandatory")
        elif have != int(seq.group(1)):
            problems.append(f"the VISUAL-REVIEW: line says seq {seq.group(1)}, the review holds {have} sequence diagram(s)")
    problems.extend(_visual_review_arch_problems(last, base, root, dossier_id, vr_graph))
    problems.extend(_visual_review_decision_problems(last, base, root, dossier_id, vr_graph))
    problems.extend(_visual_review_parts_problems(base, root, dossier_id, vr_graph))
    return problems


def _visual_review_parts_problems(base: Path, root: Path, dossier_id: str, vr_graph) -> list[str]:
    """Stage 3 shows EVERY diagram part: decision, sequence, architecture affected and new are each content or a stated reason
    (parts.json). A review from before this rule (no parts.json, no `plan` in it) is not flagged: only a dossier whose review
    wrote parts.json is held to it, so a build running while the plugin updates is never flagged retroactively."""
    vdir = base / ".discovery" / "visual-review" / dossier_id
    if not (vdir / "parts.json").is_file():
        return []
    text = _dossier_text(base, root, dossier_id=dossier_id)
    new = parse_diagrams_new(DIAGRAMS_NEW_RE.search(text).group(1)) if DIAGRAMS_NEW_RE.search(text) else []
    info = affected_diagrams_stage3(base if (base / "docs").exists() else root, "HEAD~0", dossier_id)
    decision = "yes" if decision_needed(text) else "no"
    # affected: the plan the author recorded must cover the dossier's stems that exist; anchors-derived ones are the author's to add
    aff = [a["stem"] for a in info["affected"] if "dossier" in a["why"]]
    return [f"visual review part {i.get('path')}: {i.get('message')}"
            for i in vr_graph.parts_issues(str(vdir), decision=decision, new=new, affected=aff)]


def _visual_review_decision_problems(line: str, base: Path, root: Path, dossier_id: str, vr_graph) -> list[str]:
    """The `decision <n>` entry of an approved line against decision.json, the branch rule and the owner's verdicts.

    decision.json present: valid, view `decision`, node count equal to the entry, and every node `ok` in review.json on
    the current hash (an approved decision verdict, like L0/L1/L2). Absent: an entry needs a file, and a dossier whose
    criteria carry branch words needs the file or `decision none — <reason>`. No file and no branches: as before."""
    vdir = base / ".discovery" / "visual-review" / dossier_id
    head = line.split("(", 1)[0]
    m = VISUAL_REVIEW_DECISION_RE.search(head)
    f = vdir / "decision.json"
    if not f.is_file():
        if m:
            return [f"the VISUAL-REVIEW: line has `decision {m.group(1)}`, but there is no decision.json"]
        if VISUAL_REVIEW_DECISION_NONE_RE.search(head):
            return []
        words = branch_markers(_dossier_text(base, root, dossier_id=dossier_id))
        if words:
            return ["decision.json is missing: the dossier's acceptance criteria name branches "
                    f"({', '.join(words[:5])}), so Phase 3 draws the decision flow and the owner approves it "
                    "(`decision <n>` on the line); only when the words are no condition of the changed behaviour, "
                    "record `decision none — <reason>`"]
        return []
    if not m:
        return ["decision.json exists but the VISUAL-REVIEW: line has no `decision <n>` entry"]
    try:
        graph = vr_graph.load(str(f))
    except (OSError, ValueError) as exc:
        return [f"decision.json is not readable: {exc}"]
    problems = [f"decision.json: {i.get('code')} {i.get('path')}: {i.get('message')}"
                for i in vr_graph.validate(graph, root=str(base))]
    if not isinstance(graph, dict):
        return problems
    if graph.get("view") != "decision":
        problems.append(f"decision.json: view is {graph.get('view')!r}, expected 'decision'")
    used = len([n for n in (graph.get("nodes") or []) if isinstance(n, dict)])
    if used != int(m.group(1)):
        problems.append(f"decision.json: the VISUAL-REVIEW: line says decision {m.group(1)}, the file holds {used}")
    try:
        import vr_promote
        review = json.loads((vdir / "review.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, ImportError):
        review = None
    ids = [n["id"] for n in graph.get("nodes") or [] if isinstance(n, dict) and isinstance(n.get("id"), str)]
    if review is None:
        problems.append("decision.json has no owner verdicts: review.json is missing or unreadable; the owner "
                        "approves the decision flow on the dashboard like L0, L1 and L2")
    else:
        _, bad = vr_promote.approve(graph, review, ids, "decision", "decision.json")
        problems.extend("decision.json: " + b for b in bad[:5])
    return problems


def _visual_review_arch_problems(line: str, base: Path, root: Path, dossier_id: str, vr_graph) -> list[str]:
    """The ``arch <stem> <n>`` entries of an approved line against ``arch/<stem>.json`` and ``Diagrams new:``."""
    claimed: dict[str, int] = {}
    for stem, n in VISUAL_REVIEW_ARCH_RE.findall(line.split("(", 1)[0]):
        claimed[stem] = int(n)
    stems = dossier_new_diagrams(base, dossier_id) or dossier_new_diagrams(root, dossier_id)
    arch = base / ".discovery" / "visual-review" / dossier_id / "arch"
    drafts = {f.stem: f for f in sorted(arch.glob("*.json"))} if arch.is_dir() else {}
    problems: list[str] = []
    for stem in stems:
        if stem not in drafts:
            problems.append(f"arch/{stem}.json is missing: the dossier's `Diagrams new:` lists {stem}, so Phase 3 "
                            "writes its draft (diagram-author for c1-/c4-, `vr_promote.py --preview` for seq-)")
    for stem in sorted(drafts):
        if stem not in claimed:
            problems.append(f"arch/{stem}.json exists but the VISUAL-REVIEW: line has no `arch {stem} <n>` entry")
    for stem, n in claimed.items():
        f = drafts.get(stem)
        if f is None:
            if stem not in stems:
                problems.append(f"the VISUAL-REVIEW: line has `arch {stem} {n}`, but there is no arch/{stem}.json")
            continue
        try:
            graph = vr_graph.load(str(f))
        except (OSError, ValueError) as exc:
            problems.append(f"arch/{stem}.json is not readable: {exc}")
            continue
        for issue in vr_graph.validate(graph, root=str(base)):
            problems.append(f"arch/{stem}.json: {issue.get('code')} {issue.get('path')}: {issue.get('message')}")
        used = len([x for x in (graph.get("nodes") or []) if isinstance(x, dict)]) if isinstance(graph, dict) else None
        if used is not None and used != n:
            problems.append(f"arch/{stem}.json: the VISUAL-REVIEW: line says arch {stem} {n}, the file holds {used}")
    return problems


def check_visual_review(where: str, path: Path, fm: dict, log: str, status: str, rep: Report) -> None:
    """Past the review (status review, pr, done) a dossier the gate applies to carries its record.
    The same check runs before the fan-out in ``check_pre_fanout``."""
    if status not in {"review", "pr", "done"}:
        return
    root = path.resolve().parents[2]
    wt = str(fm.get("worktree") or "").strip()
    worktree = (root / wt).resolve() if wt and (root / wt).is_dir() else None
    for problem in visual_review_problems(fm, log, root, worktree):
        rep.defect(where, problem)


PROOFS_LINE = re.compile(r"^\W*PROOFS:\s*(.*)$", re.M)


def proofs_enabled(root: Path) -> bool | None:
    """`features.proofs` of the repository profile at `root`; None when the profile does not load."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import repo_profile
        return repo_profile.feature(str(root), "proofs")
    except Exception:
        return None


def proofs_problem(log: str) -> str | None:
    """What is wrong with the build log's `PROOFS:` record, None when the last one is acceptable."""
    found = PROOFS_LINE.findall(log)
    if not found:
        return ("no `PROOFS:` line in ## Build log; the proof phase (references/work-on/phase-proofs.md) writes "
                "`PROOFS: attached — ...` (`proof_run.py attach --log`) or `PROOFS: skipped — <reason>` "
                "(`proof_run.py skip`) before status pr")
    last = found[-1].strip()
    if last.startswith("attached"):
        return None
    m = re.match(r"skipped\s*[—-]+\s*(\S.*)$", last)
    if m:
        return None
    if last.startswith("blocked"):
        return (f"the proof is blocked ({last[:120]}): the PR waits until the proof runs and `PROOFS: attached` is "
                "logged, or the owner rules a skip (`proof_run.py skip --owner-ruling`)")
    return f"the last `PROOFS:` line is neither `attached — ...` nor `skipped — <reason>`: {last[:80]}"


def check_proofs(where: str, path: Path, log: str, status: str, rep: Report) -> None:
    """A dossier at status pr or done, in a repository whose profile turns `features.proofs` on, carries its record."""
    if status not in {"pr", "done"}:
        return
    root = path.resolve().parents[2]
    enabled = proofs_enabled(root)
    if enabled is None:
        rep.warn(where, "the repository profile does not load, so the PROOFS: gate was not checked")
        return
    if enabled:
        problem = proofs_problem(log)
        if problem:
            rep.defect(where, problem)


def check_build_log(where: str, text: str, status: str, rep: Report, path: Path | None = None,
                    fm: dict | None = None, contract: str = "") -> None:
    """The gates read facts: the checklist artefact, the deferred record, the `Lesson:` trailers.
    The build log is the human view; nothing here greps it for a fact except the legacy fallbacks."""
    if path is None or fm is None:
        return
    check_checklist(where, path, fm, contract, text, status, rep)
    check_deferred_record(where, path, fm, text, status, rep)
    check_visual_review(where, path, fm, text, status, rep)
    check_proofs(where, path, text, status, rep)


def check_contract_id(where: str, dossier_id: str, contract: str, rep: Report) -> None:
    """The dossier's own id inside `## Contract` is a DEFECT (#233) in local mode: /work-on copies the contract into
    source files, so the gitignored id would reach the contract commit as code text. In committed mode the id is
    public and this check does not run. The id anywhere else in the dossier raises nothing."""
    if not dossier_id:
        return
    pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(dossier_id) + r"(?![0-9])", re.I)
    for i, line in enumerate(contract.splitlines(), 1):
        if pat.search(line):
            rep.defect(where, f"line {i} names the dossier's own id {dossier_id}; the contract is copied into source "
                       "files, so the id would reach the contract commit. Describe the behaviour, or cite the ticket key")
            return


def check_pr_field(where: str, text: str, rep: Report) -> None:
    """`pr:` is `null` or a flow list of full PR URLs (scripts/dossier_pr.py); legacy shapes still read, but are found."""
    for key in ("pr", "tests_pr"):
        m = re.search(rf"^{key}:[ \t]*(.*)$", text.split("\n---\n", 1)[0], re.M)
        if m and not pr_is_canonical(m.group(1)):
            rep.warn(where, f"`{key}: {m.group(1).strip()}` is not canonical; write `{key}: null`, or a list of full PR URLs "
                     f"like `{key}: [https://github.com/o/r/pull/83]` (bottom of a stack first). "
                     + ("`validate_pipeline.py --normalize-pr` rewrites it" if key == "pr" else "write the full URL"))


def validate_dossier(path: Path, repo_root: Path, anchor_root: Path | None = None, ready: bool = False,
                     resolve_anchors: bool = True) -> Report:
    # `anchor_root`: the tree the dossier's `path:line` anchors resolve against. The dossier file is read from
    # `repo_root` (local mode keeps `.discovery/` in the main checkout), but the code it cites lives in the
    # build worktree, and the main checkout may sit on another branch.
    rep = Report()
    where = path.name
    try:
        fm, body, _ = split_front_matter(path.read_text())
    except ValueError as exc:
        rep.defect(where, str(exc))
        return rep

    check_keys(
        where, fm, [k for k in DOSSIER_KEYS if k not in DOSSIER_OPTIONAL_KEYS], rep
    )
    status = fm.get("status")
    if status not in DOSSIER_STATUSES:
        rep.defect(where, f"status '{status}' is not one of {sorted(DOSSIER_STATUSES)}")
    if not re.fullmatch(r"W-\d{3,}", str(fm.get("id", ""))):
        rep.defect(where, f"id '{fm.get('id')}' must look like W-014")
    if len(str(fm.get("title", "")).split()) < 4:
        rep.warn(where, "title is very short; state the subject and the change")

    flow2 = str(fm.get("flow")) == "2"
    if "flow" in fm and not flow2:
        rep.defect(where, f"flow '{fm.get('flow')}' must be the integer 2 (or absent)")
    cc = fm.get("contract_commit")
    if cc is not None and not re.fullmatch(r"[0-9a-fA-F]{7,40}", str(cc)):
        rep.defect(where, f"contract_commit '{cc}' must be a git sha (7-40 hex) or null")
    delivery = fm.get("delivery")
    if delivery is not None and delivery not in DELIVERY_VALUES:
        rep.defect(where, f"delivery '{delivery}' must be one of {list(DELIVERY_VALUES)} (or absent)")
    kanban = delivery == "kanban"
    batch = fm.get("batch")
    if batch is not None and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", str(batch)):
        rep.defect(where, f"batch '{batch}' must be lowercase words joined by dashes (or absent)")
    blockers = fm.get("blocked_by") or []
    for b in blockers if isinstance(blockers, list) else [blockers]:
        if not TICKET_KEY_RE.fullmatch(str(b)):
            rep.defect(where, f"blocked_by entry '{b}' must be a dossier id (W-014) or a ticket key (ENG-783)")
    parent = fm.get("parent")
    if parent is not None and not TICKET_KEY_RE.fullmatch(str(parent)):
        rep.defect(where, f"parent '{parent}' must be a ticket key such as ENG-700 (or absent)")
    gates = fm.get("delivery_gates") or []
    if not isinstance(gates, list):
        gates = []
    for g in gates:
        if not DELIVERY_GATE_RE.fullmatch(str(g)):
            rep.defect(where, f"delivery_gates line must read 'G2|G3|G4 pass|fail: <evidence>': {str(g)[:60]}")
        elif kanban and " fail:" in str(g):
            rep.defect(where, f"delivery is kanban but a gate failed: {str(g)[:60]}")
    expected = DOSSIER_SECTIONS_FLOW2 if flow2 else DOSSIER_SECTIONS
    if kanban and "## Decisions" not in heading_order(body):
        # K5: a kanban dossier is sized to the change; `## Decisions` is optional (none to record).
        expected = DOSSIER_SECTIONS
    if "## Proof scenario" in heading_order(body):
        # Optional: only a change that a screen shows has one (plan_gates.scenario_problems asks for it).
        expected = expected[:-1] + ["## Proof scenario", expected[-1]]
    check_headings(where, body, expected, rep)
    check_anchors(where, fm, anchor_root or repo_root, rep, body, str(status), resolve_anchors)
    check_pr_field(where, path.read_text(), rep)

    sec = sections(body)
    review_rules = str(status) in REVIEW_RULE_STATUSES  # a built (`done`) or dropped dossier is never re-linted
    if "## Problem" in sec:
        check_evidence(f"{where} ## Problem", sec["## Problem"], rep)
    if "## Approach" in sec:
        if "ASSUMPTION" in sec["## Approach"]:
            rep.defect(
                f"{where} ## Approach",
                "a load-bearing ASSUMPTION blocks 'ready'; check it and "
                "promote it to FACT, or move it to a stated risk",
            )
    if review_rules or ready:
        # plan_gates.py: the plan rules, for a dossier created on or after plan_gates.SINCE;
        # `ready` (plan_mechanics.py ready, --ready) adds the checks that need the owner's and the reviewer's answers.
        reviewers = plan_gates.frame_reviewers(str(repo_root))
        for msg in plan_gates.plan_problems(fm, sec, ready=ready or status == "ready", reviewers=reviewers,
                                            split_lines=plan_gates.split_limit(str(repo_root)),
                                            gui_paths=plan_gates.gui_paths(str(repo_root))):
            rep.defect(f"{where} ## Approach", f"[plan-gate] {msg}")
        for msg in plan_gates.plan_warnings(fm, sec):
            rep.warn(f"{where} ## Contract", msg)
    if str(status) in ("review", "pr", "done"):
        for msg in plan_gates.moved_criterion_problems(sec.get("## Build log", "")):
            rep.defect(f"{where} ## Build log", f"[moved-criterion] {msg}")
    if "## Contract" in sec:
        check_contract(f"{where} ## Contract", sec["## Contract"], rep)
        if review_rules:
            check_contract_failure_doc(f"{where} ## Contract", sec["## Contract"], rep)
            check_contract_shapes(f"{where} ## Contract", sec["## Contract"], rep)
        # Only where the id is local (#233): in committed mode dossiers are tracked and their ids are public, and a
        # repository that cites them in source is following its own habit, not leaking a gitignored name.
        if discovery_mode(repo_root)[0] != "committed":
            check_contract_id(f"{where} ## Contract", str(fm.get("id", "")), sec["## Contract"], rep)
    if "## Work packages" in sec:
        rows = parse_packages(sec["## Work packages"])
        check_disjoint(f"{where} ## Work packages", rows, rep)
        if review_rules and "## Contract" in sec:
            check_contract_covers_paths(f"{where} ## Work packages", sec["## Contract"],
                                        sec.get("## Acceptance criteria", ""), rows, rep)
        if review_rules:
            check_package_guards(f"{where} ## Work packages", rows, repo_root, rep)
        if status in ("planned", "ready"):
            try:
                for f, kind, loc in byte_pin_findings(path.read_text(), anchor_root or repo_root):
                    rep.defect(f"{where} ## Work packages", byte_pin_message("the plan", f, kind, loc))
            except (OSError, RuntimeError):
                pass
        n = len(implementer_packages(rows))
        if kanban and n != 1:
            rep.defect(f"{where} ## Work packages", f"a kanban dossier has exactly one implementer package, found {n}")
    if "## Acceptance criteria" in sec:
        check_criteria(
            f"{where} ## Acceptance criteria", sec["## Acceptance criteria"], rep, flow2, review_rules
        )
    if "## Build log" in sec:
        check_build_log(f"{where} ## Build log", sec["## Build log"], str(status), rep,
                        path, fm, sec.get("## Contract", ""))
    check_contract_fix_lessons(where, fm, sec.get("## Contract", ""), repo_root, str(status), rep,
                               sec.get("## Build log", ""))
    check_settled_sites(where, fm, repo_root, str(status), rep, sec.get("## Build log", ""))
    check_census_after_sync(where, rep, sec.get("## Build log", ""))
    check_arbitration_lib(where, rep, sec.get("## Build log", ""))

    if status == "ready" and not fm.get("baseline_commit"):
        rep.defect(
            where,
            "status is 'ready' but baseline_commit is empty; /plan stamps it last",
        )
    elif fm.get("baseline_commit") and not str(fm.get("planning_repo") or "").strip():
        # #164: a baseline that resolves in no repository of the build checkout
        # was stamped against the planning one; /work-on forks from the target
        # tip and re-stamps. Recorded separately, it is a warning, not a DEFECT.
        sha = str(fm.get("baseline_commit"))
        probe = (
            subprocess.run(
                ["git", "-C", str(repo_root), "cat-file", "-e", f"{sha}^{{commit}}"],
                capture_output=True,
            )
            if (repo_root / ".git").exists()
            else None
        )
        if probe is not None and probe.returncode != 0:
            rep.warn(
                where,
                f"baseline_commit '{sha[:12]}' is not a commit in this repository — "
                "stamped against the planning checkout; record `planning_repo:` or "
                "re-stamp against the build repository (/work-on Phase 2 forks from "
                "the target tip)",
            )

    for name in ("## Problem", "## Approach", "## Consequences"):
        if name in sec:
            check_ste(f"{where} {name}", sec[name], rep)
    return rep


# --------------------------------------------------------------------------
# ADR
# --------------------------------------------------------------------------

DECISION_VERBS = (
    "use",
    "reject",
    "keep",
    "remove",
    "move",
    "split",
    "merge",
    "replace",
    "add",
    "drop",
    "coalesce",
    "defer",
    "adopt",
    "stop",
    "start",
    "make",
    "change",
    "fix",
    "hold",
    "cache",
    "batch",
    "isolate",
    "expose",
    "hide",
)


def validate_adr(path: Path, repo_root: Path) -> Report:
    rep = Report()
    where = path.name
    try:
        fm, body, _ = split_front_matter(path.read_text())
    except ValueError as exc:
        rep.defect(where, str(exc))
        return rep

    check_keys(where, fm, ADR_KEYS, rep)
    if fm.get("status") not in ADR_STATUSES:
        rep.defect(
            where, f"status '{fm.get('status')}' is not one of {sorted(ADR_STATUSES)}"
        )
    if not re.fullmatch(r"ADR-\d{4}", str(fm.get("id", ""))):
        rep.defect(where, f"id '{fm.get('id')}' must look like ADR-0007")

    title = str(fm.get("title", ""))
    if (
        not any(re.search(rf"\b{v}\w*\b", title, re.I) for v in DECISION_VERBS)
        and ";" not in title
    ):
        rep.warn(
            where,
            f"title may state only the subject: '{title}' — a title "
            f"must state the subject AND the decision, because the "
            f"index is the only file a future agent scans",
        )

    if fm.get("status") == "superseded" and not fm.get("superseded_by"):
        rep.defect(where, "status is 'superseded' but superseded_by is empty")
    if fm.get("superseded_by") and fm.get("status") != "superseded":
        rep.defect(where, "superseded_by is set but status is not 'superseded'")

    check_headings(where, body, ADR_SECTIONS, rep)
    check_anchors(where, fm, repo_root, rep)

    sec = sections(body)
    if "## Context" in sec:
        check_evidence(f"{where} ## Context", sec["## Context"], rep)
    if "## Decision" in sec:
        sents = split_sentences(
            " ".join(ln for _, ln in prose_lines(sec["## Decision"]))
        )
        if not sents:
            rep.defect(f"{where} ## Decision", "section is empty")
        else:
            n = len(re.findall(r"[A-Za-z']+", strip_technical(sents[0])))
            if n > 25:
                rep.defect(
                    f"{where} ## Decision",
                    f"the first sentence is the decision and has {n} "
                    f"words; state one decision in one sentence",
                )
    if "## Alternatives" in sec and not re.search(
        r"^\s*[-*]\s+\S", sec["## Alternatives"], re.M
    ):
        rep.warn(
            f"{where} ## Alternatives",
            "no rejected option recorded; an ADR with no alternative "
            "usually means no choice was made",
        )
    if "## Consequences" in sec and len(sec["## Consequences"].strip()) < 40:
        rep.warn(
            f"{where} ## Consequences",
            "very short; state the constraint a future change must "
            "respect, not a summary of the work",
        )

    for name in ADR_SECTIONS:
        if name in sec:
            check_ste(f"{where} {name}", sec[name], rep)
    return rep


# --------------------------------------------------------------------------
# ADR, the repository's own format (profile `adr.format: envoy-bin-adr`)
# --------------------------------------------------------------------------

# `bin/adr new "<title>"` writes `<adr.dir>/<YYYYMMDDHHMM>-<slug>.md`: an H1 `# <ts> — <title>`, a `- **Status:**`
# and a `- **Date:**` line, then Context / Decision / Consequences. No front matter and no Alternatives section:
# rejected options go inside Decision. Spec: references/formats/adr.md, "The repository's own ADR tool".
ENVOY_ADR_NAME = re.compile(r"^(\d{12})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
ENVOY_ADR_SECTIONS = ["## Context", "## Decision", "## Consequences"]
ENVOY_ADR_STATUSES = ("Proposed", "Accepted", "Superseded", "Deprecated", "Rejected")
ENVOY_ADR_SKIP_FILES = {"INDEX.md", "README.md"}


def adr_settings(root: Path) -> tuple[str, Path]:
    """(`adr.format`, the ADR directory) from the repository profile. Raises repo_profile.ProfileError."""
    prof = repo_profile.load(str(root))
    return prof["adr"]["format"], root / prof["adr"]["dir"]


def validate_envoy_adr(path: Path, repo_root: Path) -> Report:
    """One ADR in the `bin/adr` format. The pipeline runs it on the ADRs a branch adds: a published record is
    never rewritten, so the older, free-form records are not held to the scaffold."""
    rep = Report()
    where = path.name
    text = path.read_text()
    m = ENVOY_ADR_NAME.match(path.name)
    if not m:
        rep.defect(where, "the file name is not `<YYYYMMDDHHMM>-<slug>.md`; create the ADR with `bin/adr new`")
    if text.startswith("---\n"):
        rep.defect(where, "the ADR has front matter; the `bin/adr` format has none")
    h1 = re.search(r"^# (.+)$", text, re.M)
    ts = m.group(1) if m else None
    if not h1 or not ts or not re.match(rf"{ts} [—–-] \S", h1.group(1)):
        rep.defect(where, f"the H1 is not `# {ts or '<timestamp>'} — <title>`")
    status = re.search(r"^- \*\*Status:\*\*\s*(\S+)", text, re.M)
    if not status or status.group(1).strip("*`") not in ENVOY_ADR_STATUSES:
        rep.defect(where, f"no `- **Status:** <{' | '.join(ENVOY_ADR_STATUSES)}>` line")
    if not re.search(r"^- \*\*Date:\*\*\s*\d{4}-\d{2}-\d{2}\b", text, re.M):
        rep.defect(where, "no `- **Date:** YYYY-MM-DD` line")
    body = text
    found = heading_order(body)
    if "## Alternatives" in found:
        rep.defect(where, "an `## Alternatives` section; the rejected options go inside `## Decision`")
    core = [h for h in found if h in ENVOY_ADR_SECTIONS]
    if core != ENVOY_ADR_SECTIONS:
        missing = [h for h in ENVOY_ADR_SECTIONS if h not in found]
        rep.defect(where, f"missing section(s): {', '.join(missing)}" if missing
                   else f"sections are out of order; expected {' -> '.join(ENVOY_ADR_SECTIONS)}")
    if "<!--" in text:
        rep.defect(where, "a scaffold comment of `bin/adr new` is still in the file; replace it with the content")
    sec = sections(body)
    if "## Decision" in sec and not prose_lines(sec["## Decision"]):
        rep.defect(f"{where} ## Decision", "section is empty")
    if "## Consequences" in sec and len(sec["## Consequences"].strip()) < 40:
        rep.warn(f"{where} ## Consequences", "very short; state the constraint a future change must respect, "
                 "not a summary of the work")
    return rep


def uncommitted_adds(root: Path, rel_dir: str) -> set[str]:
    """Files under `rel_dir` the working tree adds to HEAD and no commit holds: untracked, staged and intent-to-add (#882)."""
    out = set(git_out(root, "ls-files", "--others", "--exclude-standard", "--", rel_dir).splitlines())
    out |= set(git_out(root, "diff", "--name-only", "--diff-filter=A", "HEAD", "--", rel_dir).splitlines())
    return {x for x in out if x}


def envoy_adr_targets(root: Path, adr_dir: Path, base: str | None) -> list[Path]:
    """The ADRs this branch added under `adr_dir` (relative to `base`), committed or not (#882: an untracked,
    staged or intent-to-add file counts, a stacked branch writes its ADRs before it commits them); every record
    when there is no base."""
    if not adr_dir.exists():
        return []
    rel_dir = adr_dir.relative_to(root).as_posix()
    if base:
        try:
            own = own_added(root, base, branch_tip(root), rel_dir) | uncommitted_adds(root, rel_dir)
            return [root / r for r in sorted(own) if Path(r).name not in ENVOY_ADR_SKIP_FILES and r.endswith(".md")]
        except RuntimeError:
            pass
    return [p for p in sorted(adr_dir.glob("[0-9]*.md")) if p.name not in ENVOY_ADR_SKIP_FILES]


def envoy_adr_skipped(root: Path, adr_dir: Path, targets: list[Path]) -> list[str]:
    """ADR files under `adr_dir` that are new to HEAD (untracked, added, renamed in) and are not among `targets`:
    a silent "nothing to check" over them reads as a pass (#882)."""
    if not adr_dir.exists():
        return []
    rel_dir = adr_dir.relative_to(root).as_posix()
    try:
        status = git_out(root, "status", "--porcelain", "--untracked-files=all", "--", rel_dir)
    except RuntimeError:
        return []
    have = {t.relative_to(root).as_posix() for t in targets}
    out = []
    for ln in status.splitlines():
        name = ln[3:].split(" -> ")[-1].strip().strip('"')
        if not set(ln[:2]) & set("?AR"):
            continue
        if name.endswith(".md") and Path(name).name not in ENVOY_ADR_SKIP_FILES and name not in have:
            out.append(name)
    return sorted(out)


def check_envoy_adr_ids(targets: list[Path], rep: Report) -> None:
    """#808: `bin/adr new` takes its id from the clock to the minute, so two ADRs the branch added in one minute
    share an id and `bin/adr link` cannot tell them apart. Each added ADR needs its own minute."""
    by_id: dict[str, list[str]] = {}
    for p in targets:
        m = ENVOY_ADR_NAME.match(p.name)
        if m:
            by_id.setdefault(m.group(1), []).append(p.name)
    for ts, names in sorted(by_id.items()):
        if len(names) > 1:
            rep.defect(ts, f"{len(names)} ADRs share the id {ts} ({', '.join(sorted(names))}); create each ADR in its "
                       "own minute: delete the later scaffold, wait for the minute to turn and run `bin/adr new` again")


# --------------------------------------------------------------------------
# index
# --------------------------------------------------------------------------


# Non-ADR documents that may legitimately live in docs/adr/: the index, and
# the rules file phase-8.md 8b itself recommends creating there.
ADR_SKIP_FILES = {"index.md", "RULES.md"}


def adr_targets(adr_dir: Path) -> list[Path]:
    """Every ADR under `adr_dir`; the index and RULES.md are not ADRs
    (#165: phase-8.md 8b recommends `docs/adr/RULES.md` for a repository's
    rules file, and a rules file there was failed as a fence-less ADR)."""
    if not adr_dir.exists():
        return []
    return [p for p in sorted(adr_dir.glob("*.md")) if p.name not in ADR_SKIP_FILES]


def adr_rows(adr_dir: Path) -> list[tuple[str, str, str]]:
    rows = []
    for p in sorted(adr_dir.glob("*.md")):
        if p.name in ADR_SKIP_FILES:
            continue
        try:
            fm, _, _ = split_front_matter(p.read_text())
        except ValueError:
            continue
        rows.append(
            (
                str(fm.get("id", "?")),
                str(fm.get("status", "?")),
                str(fm.get("title", "?")),
            )
        )
    return sorted(rows)


def render_index(rows: list[tuple[str, str, str]]) -> str:
    out = [
        "# ADR index",
        "",
        "<!-- generated by scripts/validate_pipeline.py --write-index; "
        "never hand-edit a row -->",
        "",
        "| ID | Status | Title |",
        "|---|---|---|",
    ]
    out += [f"| {i} | {s} | {t} |" for i, s, t in rows]
    return "\n".join(out) + "\n"


def check_index(adr_dir: Path, rep: Report) -> None:
    index = adr_dir / "index.md"
    rows = adr_rows(adr_dir)
    if not index.exists():
        if rows:
            rep.defect(
                "adr/index.md", "the index is missing; regenerate it with --write-index"
            )
        return
    if index.read_text() != render_index(rows):
        rep.defect(
            "adr/index.md",
            "the index does not match the ADR front "
            "matter; regenerate it with --write-index",
        )


# --------------------------------------------------------------------------
# finalize ids (--finalize-ids)
# --------------------------------------------------------------------------

ADR_FILE_RE = re.compile(r"^(\d{4})-")
LRN_HEADER_LINE_RE = re.compile(r"^### (LRN-\d{4}): .*$", re.MULTILINE)
LRN_ID_RE = re.compile(r"LRN-\d{4}")


def git_out(root: Path, *args: str) -> str:
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def git_show(root: Path, rev: str, path: str) -> str:
    p = subprocess.run(
        ["git", "-C", str(root), "show", f"{rev}:{path}"],
        capture_output=True,
        text=True,
    )
    return p.stdout if p.returncode == 0 else ""


def branch_tip(root: Path) -> str:
    """The commit that holds only this branch's own work.

    After the sync merge, HEAD is the merge commit and HEAD^ is the branch's
    last own commit. On an unmerged branch, HEAD itself is the tip.
    """
    line = git_out(root, "rev-list", "--parents", "-n", "1", "HEAD").split()
    return "HEAD^" if len(line) > 2 else "HEAD"


def own_added(
    root: Path, base: str, tip: str, pathspec: str, diff_filter: str = "A"
) -> set[str]:
    """Files this branch added (or, with `diff_filter="AM"`, added or modified)
    under `pathspec`, as repo-relative names, relative to `merge-base(base, tip)`
    — taken before the merge commit, so a sync merge never widens ownership.
    """
    mb = git_out(root, "merge-base", base, tip).strip()
    out = git_out(
        root,
        "diff",
        "--name-only",
        f"--diff-filter={diff_filter}",
        mb,
        tip,
        "--",
        pathspec,
    )
    return {x for x in out.splitlines() if x}


def own_added_adrs(root: Path, base: str, tip: str) -> set[str]:
    """ADR paths this branch added, as repo-relative names."""
    return own_added(root, base, tip, "docs/adr")


def collect_adr_ids(adr_dir: Path) -> dict[str, list[Path]]:
    by_id: dict[str, list[Path]] = {}
    for p in sorted(adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md")):
        fm, _, _ = split_front_matter(p.read_text())
        aid = str(fm.get("id", "?"))
        by_id.setdefault(aid, []).append(p)
    return by_id


# A blocker taken out of `blocked_by` is justified by a fact: the blocker dossier is `done`, or
# `.discovery/blocker-removals/<ID>.yaml` holds a `{blocker, reason}` row (written by
# `dossier_edit.py ... --reason`). The legacy `BLOCKER-REMOVED: W-079 — <reason>` build-log line
# still justifies a removal in a dossier written before the record existed.
BLOCKER_REMOVED_RE = re.compile(r"BLOCKER-REMOVED:\s*([A-Z][A-Z0-9]*-\d+)\s*[—-]+\s*\S")
WID_RE = re.compile(r"[A-Z][A-Z0-9]*-\d+")   # a dossier id or a ticket key


def default_base(root: Path) -> str | None:
    """The ref a branch is measured against when --base is not given:
    `origin/HEAD` (the remote's default branch), or None when there is none."""
    p = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", "origin/HEAD"],
        capture_output=True,
        text=True,
    )
    return "origin/HEAD" if p.returncode == 0 else None


def ticket_dossiers(dossier_dir: Path) -> dict[str, str]:
    """Ticket key (`ticket:` or `jira:`) -> the id of the dossier that carries it."""
    out: dict[str, str] = {}
    for p in sorted(dossier_dir.glob("W-*.md")):
        try:
            fm, _, _ = split_front_matter(p.read_text())
        except (ValueError, OSError):
            continue
        for key in (fm.get("ticket"), fm.get("jira")):
            if key and fm.get("id"):
                out.setdefault(str(key), str(fm["id"]))
    return out


def blocker_removal_facts(path: Path, then: set[str]) -> set[str]:
    """The ids of `then` whose removal from the dossier at `path` is justified by a fact."""
    ok: set[str] = set()
    disc = path.parent.parent
    try:
        fm, _, _ = split_front_matter(path.read_text())
        rec = json.loads((disc / "blocker-removals" / f"{fm.get('id')}.yaml").read_text())
        ok |= {str(r.get("blocker")) for r in rec.get("removals", []) if str(r.get("reason") or "").strip()}
    except (ValueError, OSError, AttributeError):
        pass
    for wid in then - ok:
        for q in sorted(path.parent.glob(f"{wid}*.md")):
            try:
                qfm, _, _ = split_front_matter(q.read_text())
            except (ValueError, OSError):
                continue
            if qfm.get("id") == wid and qfm.get("status") == "done":
                ok.add(wid)
    return ok


def check_blocker_removals(
    root: Path, paths: list[Path], base: str | None, rep: Report
) -> None:
    """A blocker never silently leaves `blocked_by`.

    `blocked_by` is the dossier graph as well as a gate: a done blocker records
    what the dossier builds on. A recorded `/plan` run dropped a done blocker
    because it no longer gated anything, and cut that dossier out of the graph.
    For each dossier, compare its `blocked_by` with the dossier at
    `merge-base(base, HEAD)`; an id there and not here is a DEFECT unless
    `## Build log` holds `BLOCKER-REMOVED: <id> — <reason>`. Outside git, with
    no base, or for a dossier the base does not have, the check is silent.
    """
    if base is None:
        return
    try:
        mb = git_out(root, "merge-base", base, "HEAD").strip()
    except RuntimeError:
        return
    for p in paths:
        try:
            rel = p.resolve().relative_to(root.resolve()).as_posix()
            fm_now, body, _ = split_front_matter(p.read_text())
        except (ValueError, OSError):
            continue
        before = git_show(root, mb, rel)
        if not before:
            continue
        try:
            fm_then, _, _ = split_front_matter(before)
        except ValueError:
            continue
        # a ticket key that became its dossier's id is the same blocker, not a drop
        by_ticket = ticket_dossiers(p.parent)
        then = {by_ticket.get(x, x) for x in WID_RE.findall(str(fm_then.get("blocked_by") or ""))}
        now = {by_ticket.get(x, x) for x in WID_RE.findall(str(fm_now.get("blocked_by") or ""))}
        justified = blocker_removal_facts(p, then - now) | set(BLOCKER_REMOVED_RE.findall(body))
        for wid in sorted(then - now - justified):
            rep.defect(
                p.name,
                f"blocked_by drops {wid}, which it holds at {base}, and {wid} is not done. "
                f"Remove it with `dossier_edit.py remove ... blocked_by={wid} --reason '<why>'`, "
                f"which records the reason.",
            )


def collect_dossier_ids(dossier_dir: Path) -> dict[str, list[Path]]:
    """Front-matter id -> the dossier files that carry it."""
    by_id: dict[str, list[Path]] = {}
    for p in sorted(dossier_dir.glob("W-*.md")):
        try:
            fm, _, _ = split_front_matter(p.read_text())
        except ValueError:
            continue
        by_id.setdefault(str(fm.get("id", "?")), []).append(p)
    return by_id


def check_dossier_ids(dossier_dir: Path, rep: Report) -> None:
    """Two dossiers with one id, or a file named for another id, is a DEFECT.

    In committed mode two plan PRs can land the same number
    (formats/evidence-and-ids.md §4).
    Nothing else catches it: each file validates on its own, and /work-on
    would build whichever one it read first.
    """
    for did, files in sorted(collect_dossier_ids(dossier_dir).items()):
        if len(files) > 1:
            names = ", ".join(p.name for p in files)
            rep.defect(
                "dossiers",
                f"{did} is the id of two dossiers: {names} — a plan collision "
                "that landed; the later one renumbers in its own PR "
                "(--finalize-ids)",
            )
        for p in files:
            if not p.name.startswith(f"{did}-"):
                rep.defect(
                    p.name,
                    f"file is named for another id than its front matter ({did})",
                )


def plan_renumber(
    by_id: dict[str, list[str]], own: set[str], taken: list[int], fmt: str, mint=None
) -> tuple[dict[str, str], list[str]]:
    """Plan fresh ids for the branch's own files inside duplicate-id groups.

    `by_id` maps front-matter id to repo-relative file names, `own` is the
    set of files this branch added, `taken` holds every id number in use
    after the merge, and `fmt` renders a number as an id (`ADR-{:04d}`,
    `W-{:03d}`). A group with no own claimant means the base itself is
    broken; a group with two own claimants means this branch minted one id
    twice. Both are DEFECTs: this tool renumbers merge collisions only.
    `mint`, when given, returns a fresh id claimed from the repository's
    central ledger (claim_id.py), or None to fall back to the next number
    above `taken`.
    """
    nxt = max(taken) + 1 if taken else 1
    renames: dict[str, str] = {}
    defects: list[str] = []
    for aid, files in sorted(by_id.items()):
        if len(files) < 2:
            continue
        own_files = [f for f in files if f in own]
        if not own_files:
            defects.append(f"{aid}: duplicate id, but no file came from this branch")
            continue
        if len(own_files) > 1:
            defects.append(f"{aid}: this branch minted the id twice")
            continue
        claimed = mint() if mint else None
        if claimed:
            renames[own_files[0]] = claimed
            continue
        renames[own_files[0]] = fmt.format(nxt)
        nxt += 1
    return renames, defects


def ledger_minter(root: Path, kind: str, label: str):
    """A `mint` for plan_renumber that claims from the central ID ledger
    (scripts/claim_id.py, branch asd/ids on ASD_ID_REMOTE, default origin),
    or None when the remote has no ledger or ASD_ID_LEDGER=0: a repository
    that never claimed keeps the next-number rule."""
    if os.environ.get("ASD_ID_LEDGER", "1") == "0":
        return None
    remote = os.environ.get("ASD_ID_REMOTE", "origin")
    p = subprocess.run(
        ["git", "-C", str(root), "ls-remote", "--heads", remote, "asd/ids"],
        capture_output=True, text=True,
    )
    if p.returncode != 0 or not p.stdout.strip():
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import claim_id  # noqa: E402

    def mint():
        try:
            return claim_id.claim(str(root), remote, kind, label)
        except RuntimeError as exc:
            print(f"NOTICE  ID ledger claim failed ({exc}); next free number used")
            return None

    return mint


def plan_adr_renumber(
    by_id: dict[str, list[str]], own: set[str], taken: list[int]
) -> tuple[dict[str, str], list[str]]:
    return plan_renumber(by_id, own, taken, "ADR-{:04d}")


def rewrite_ids(text: str, id_map: dict[str, str]) -> str:
    """Single-pass id replacement: no id is rewritten twice (no chaining)."""
    if not id_map:
        return text
    pattern = re.compile("|".join(sorted(id_map, key=len, reverse=True)))
    return pattern.sub(lambda m: id_map[m.group(0)], text)


def rewrite_dossier_ids(text: str, id_map: dict[str, str]) -> str:
    """Like rewrite_ids, but W-015 never matches inside W-0150 or W-0157."""
    if not id_map:
        return text
    pattern = re.compile(
        r"(?<!\d)(?:"
        + "|".join(sorted(map(re.escape, id_map), key=len, reverse=True))
        + r")(?!\d)"
    )
    return pattern.sub(lambda m: id_map[m.group(0)], text)


def rewrite_dossier_front_matter(text: str, id_map: dict[str, str]) -> str:
    """Rewrite `id_map` occurrences inside a dossier's front matter only.

    The front matter holds the live references to a renamed ADR — the
    `adrs:` list and any anchor naming the renamed file. The body, including
    `## Build log` prose that quotes an id as history, is never touched: a
    dossier this branch owns may still narrate, verbatim, what an id used to
    be.
    """
    if not id_map or not text.startswith("---\n"):
        return text
    end = text.find("\n---\n", 4)
    if end == -1:
        return text
    fm = text[: end + 5]
    body = text[end + 5 :]
    return rewrite_ids(fm, id_map) + body


def lrn_numbered_headers(text: str) -> list[tuple[int, str]]:
    return [
        (int(m.group(1)[-4:]), m.group(0)) for m in LRN_HEADER_LINE_RE.finditer(text)
    ]


def plan_lrn_renumber(
    merged: dict[str, str], tips: dict[str, str], bases: dict[str, str]
) -> tuple[dict[str, str], dict[str, set[str]]]:
    """Plan fresh numbers for the branch's own colliding LRN headers.

    A header is this branch's own when its full text ('### LRN-NNNN: title')
    sits in the branch tip ledger but not in the merge-base ledger and its
    number is not in the merge base either (a same-id heading with changed text
    is an amendment) — sibling titles differ, so a same-numbered sibling
    section is never mistaken for own. `merged` is the current working-tree text per ledger, `tips` and
    `bases` come from git. Returns the id map and, per ledger, the set of
    own header lines.
    """
    own_by_ledger: dict[str, set[str]] = {}
    foreign_nums: set[int] = set()
    for rel, text in merged.items():
        merged_headers = {h for _, h in lrn_numbered_headers(text)}
        base_headers = {h for _, h in lrn_numbered_headers(bases.get(rel, ""))}
        # #446: an id the merge base already holds is an amendment (heading text may
        # have changed), never minted by this branch, so it is never renumbered.
        base_nums = {n for n, _ in lrn_numbered_headers(bases.get(rel, ""))}
        own = {
            h
            for n, h in lrn_numbered_headers(tips.get(rel, ""))
            if h not in base_headers and n not in base_nums and h in merged_headers
        }
        own_by_ledger[rel] = own
        for num, header in lrn_numbered_headers(text):
            if header not in own:
                foreign_nums.add(num)
    own_nums = {
        num
        for own in own_by_ledger.values()
        for num, _ in lrn_numbered_headers("".join(h + "\n" for h in own))
    }
    taken = sorted(
        {
            int(m.group(0)[-4:])
            for text in merged.values()
            for m in LRN_ID_RE.finditer(text)
        }
    )
    nxt = taken[-1] + 1 if taken else 1
    id_map: dict[str, str] = {}
    for num in sorted(own_nums & foreign_nums):
        id_map[f"LRN-{num:04d}"] = f"LRN-{nxt:04d}"
        nxt += 1
    return id_map, own_by_ledger


def apply_lrn_renumber(
    text: str, own_headers: set[str], id_map: dict[str, str], tip_text: str
) -> str:
    """Rewrite own LRN sections and own lines outside them.

    Inside an own section ('### LRN-...' up to the next heading) every id
    occurrence is rewritten, header included. Outside sections, a line is
    rewritten only when it also existed verbatim in the branch tip ledger —
    mirror-table and family-map rows the branch added. Sibling lines never
    existed in the tip, so they stay untouched.
    """
    if not id_map:
        return text
    lines = text.splitlines(keepends=True)
    tip_lines = set(tip_text.splitlines(keepends=True))
    headers = {
        i: ln.rstrip("\n") for i, ln in enumerate(lines) if LRN_HEADER_LINE_RE.match(ln)
    }
    in_own = set()
    for i, header in headers.items():
        if header not in own_headers:
            continue
        end = len(lines)
        for j in range(i + 1, len(lines)):
            if lines[j].startswith("#"):
                end = j
                break
        in_own.update(range(i, end))
    out = []
    for i, ln in enumerate(lines):
        if i in in_own or ln in tip_lines:
            out.append(rewrite_ids(ln, id_map))
        else:
            out.append(ln)
    return "".join(out)


def run_finalize(root: Path, base: str) -> int:
    print(f"finalize: base ref {base}")
    try:
        tip = branch_tip(root)
        own = own_added_adrs(root, base, tip)
    except RuntimeError as exc:
        print(f"DEFECT  {exc}")
        return 1
    mb = git_out(root, "merge-base", base, tip).strip()
    print(f"finalize: branch tip {tip}, merge base {mb[:12]}")

    defects: list[str] = []
    summary: list[str] = []
    id_map: dict[str, str] = {}

    adr_dir = root / "docs" / "adr"
    try:
        adr_format = adr_settings(root)[0]
    except repo_profile.ProfileError as exc:
        print(f"DEFECT  {exc}")
        return 1
    if adr_format != "asd":
        print("finalize: ADR ids skipped — disabled by repo profile (adr.format); the timestamp of bin/adr is the id")
    elif adr_dir.exists():
        by_id = collect_adr_ids(adr_dir)
        rel_by_id = {
            aid: [f"docs/adr/{p.name}" for p in files] for aid, files in by_id.items()
        }
        taken = [
            int(aid.replace("ADR-", ""))
            for aid in by_id
            if re.fullmatch(r"ADR-\d{4}", aid)
        ]
        renames, defects = plan_renumber(
            rel_by_id, own, taken, "ADR-{:04d}",
            ledger_minter(root, "ADR", "finalize " + tip[:12]),
        )
        for rel, new_id in renames.items():
            old_id = f"ADR-{rel.split('/')[-1][:4]}"
            id_map[old_id] = new_id
            summary.append(f"{old_id} -> {new_id} ({rel})")
        if id_map:
            for p in sorted(adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md")):
                if f"docs/adr/{p.name}" in own:
                    p.write_text(rewrite_ids(p.read_text(), id_map))
            for rel, new_id in sorted(renames.items()):
                p = root / rel
                p.replace(adr_dir / f"{new_id.replace('ADR-', '')}{p.name[4:]}")

    ledgers = ["docs/learned-rules.md", "docs/learned-rules-evidence.md"]
    merged = {rel: (root / rel).read_text() for rel in ledgers if (root / rel).exists()}
    if merged:
        tips = {rel: git_show(root, tip, rel) for rel in merged}
        bases = {rel: git_show(root, mb, rel) for rel in merged}
        lrn_map, own_by_ledger = plan_lrn_renumber(merged, tips, bases)
        for old, new in sorted(lrn_map.items()):
            summary.append(f"{old} -> {new}")
        for rel, text in merged.items():
            new_text = apply_lrn_renumber(text, own_by_ledger[rel], lrn_map, tips[rel])
            if new_text != text:
                (root / rel).write_text(new_text)

    dossier_dir = root / ".discovery" / "dossiers"
    if id_map and dossier_dir.exists():
        # Own = added or modified by this branch relative to the merge-base,
        # taken before the merge commit. A dossier the base branch owns is
        # never rewritten, even when it mentions the moving id.
        own_dossiers = own_added(
            root, base, tip, ".discovery/dossiers", diff_filter="AM"
        )
        moving_re = re.compile("|".join(sorted(id_map, key=len, reverse=True)))
        for p in sorted(dossier_dir.glob("*.md")):
            text = p.read_text()
            rel = f".discovery/dossiers/{p.name}"
            if rel in own_dossiers:
                new_text = rewrite_dossier_front_matter(text, id_map)
                if new_text != text:
                    p.write_text(new_text)
                    print(f"updated dossier {p.name}")
            elif moving_re.search(text):
                print(
                    f"NOTICE  {p.name} mentions a renumbered id "
                    f"({', '.join(sorted(id_map))}) but this branch does "
                    f"not own it — left untouched"
                )

    # Dossiers collide the same way when .discovery/ is committed: two plan
    # branches mint one number against the same base tip. Own files only.
    dossier_map: dict[str, str] = {}
    if dossier_dir.exists():
        own_d = own_added(root, base, tip, ".discovery/dossiers")
        by_did = collect_dossier_ids(dossier_dir)
        rel_by_did = {
            did: [f".discovery/dossiers/{p.name}" for p in files]
            for did, files in by_did.items()
        }
        numbered = [did for did in by_did if re.fullmatch(r"W-\d{3,}", did)]
        taken_d = [int(did[2:]) for did in numbered]
        width = max((len(did[2:]) for did in numbered), default=3)
        renames_d, defects_d = plan_renumber(
            rel_by_did, own_d, taken_d, "W-{:0" + str(width) + "d}",
            ledger_minter(root, "W", "finalize " + tip[:12]),
        )
        defects += defects_d
        for rel, new_id in sorted(renames_d.items()):
            old_id = next(did for did, rels in rel_by_did.items() if rel in rels)
            dossier_map[old_id] = new_id
            summary.append(f"{old_id} -> {new_id} ({rel})")
        if dossier_map:
            for p in sorted(dossier_dir.glob("*.md")):
                if f".discovery/dossiers/{p.name}" in own_d:
                    p.write_text(rewrite_dossier_ids(p.read_text(), dossier_map))
            for rel, new_id in sorted(renames_d.items()):
                p = root / rel
                old_id = next(k for k, v in dossier_map.items() if v == new_id)
                p.replace(dossier_dir / (new_id + p.name[len(old_id) :]))

    if not summary:
        print("no collisions — nothing to renumber")
    for line in summary:
        print(f"renumbered: {line}")

    if id_map or dossier_map:
        full_map = dict(id_map)
        full_map.update(dossier_map)
        if full_map:
            pattern = "|".join(sorted(full_map, key=len, reverse=True))
            p = subprocess.run(
                ["git", "-C", str(root), "grep", "-l", "-E", pattern],
                capture_output=True,
                text=True,
            )
            if p.returncode not in (0, 1):
                print(f"WARNING  leak scan failed: {p.stderr.strip()}")
            for path in p.stdout.splitlines():
                if path.startswith(("docs/adr/", ".discovery/")) or path in ledgers:
                    continue
                print(f"WARNING  {path} still mentions a renumbered id; update it")

    if defects:
        for d in defects:
            print(f"DEFECT  {d}")
        return 1

    if adr_dir.exists():
        (adr_dir / "index.md").write_text(render_index(adr_rows(adr_dir)))
        print("regenerated docs/adr/index.md")
        print("restore the index before you commit: git restore docs/adr/index.md")
    return 0


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

GOOD_DOSSIER = """---
id: W-014
title: Coalesce concurrent flush calls in FlushQueue
status: ready
created: 2026-08-10
updated: 2026-08-10
anchors:
  - src/flush.py:3
baseline_commit: 3f2611f
jira: PROJ-142
branch: fix/PROJ-142-flush-coalescing
worktree: ../repo-W-014
pr: null
blocked_by: []
adrs: []
---

## Problem

FACT: two threads call `flush` at the same time (`src/flush.py:3`).
INFERENCE: the store writes one item two times, from the fact above.

## Approach

The queue drains behind one lock, so parallel callers share one drain.

Rejected options: one lock per caller, which still writes one item two times. A queue per thread, which loses the oldest-first order.

## Contract

```python
class FlushQueue:
    def flush(self, batch_size: int) -> int:
        \"\"\"Drain queued items to the store, oldest first.

        Drains at most `batch_size` items per call. Parallel calls share one
        drain, so each queued item reaches the store one time. Returns the
        count of items written. Returns 0 for an empty queue. Raises
        ValueError when `batch_size` is less than 1.
        \"\"\"
        raise NotImplementedError
```

## Work packages

| Package | Owned paths | Depends on |
|---|---|---|
| P1 drain lock | src/flush.py | — |
| UT unit tests | tests/unit/test_flush.py | — |
| IT flow tests | tests/integration/test_flush_flow.py | — |

## Acceptance criteria

1. With 3 parallel `flush(batch_size=10)` calls and 5 queued items, the store receives each item one time. (owner: tests/integration/test_flush_flow.py; env: local)
2. `flush(batch_size=0)` raises ValueError. (owner: tests/unit/test_flush.py; env: local)

## Build log
"""

GOOD_ADR = """---
id: ADR-0007
title: Coalesce concurrent flush calls behind one drain
status: accepted
date: 2026-08-10
jira: PROJ-142
anchors:
  - src/flush.py:3
supersedes: []
superseded_by: null
relates_to: []
tags: [concurrency]
---

## Context

FACT: two threads reach `flush` at the same time (`src/flush.py:3`).

## Decision

One lock guards the drain, so parallel callers share one pass over the queue.

## Consequences

A new caller goes through `flush`. A direct write to the store skips the lock,
so the store keeps no ordering promise for such a write.

## Alternatives

- **A queue per thread** — the store then loses the global order of items.
"""


FINALIZE_ADR = """---
id: ADR-{num}
title: {title}
status: accepted
date: 2026-09-11
---

## Context

{title}.

## Decision

Decided.

## Consequences

Accepted.

## Alternatives

- None.
"""


ENVOY_GOOD_ADR = """# 202612061200 — Keep the ticket layer behind one tracker script

- **Status:** Proposed
- **Date:** 2026-12-06

## Context

The pipeline talks to two ticket systems, and each one has its own API.

## Decision

Use one script per call site. Rejected: a client per phase, because each phase would carry its own auth.

## Consequences

A new ticket system adds one backend to the script and changes no phase prose at all.
"""


def selftest_owner_grammar() -> bool:
    """Issue #852: one `(owner: PATH; env: E)` grammar, shared by every script that reads it; a PATH may hold
    `(`, `)`, `[` and `]` (route groups and dynamic segments), and stops only at `;` and whitespace."""
    import importlib
    ok = True

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        print(f"{'PASS' if cond else 'FAIL'} — {name}" + (f": {detail}" if detail and not cond else ""))
        ok = ok and cond

    print("\n--- selftest: the shared criterion owner grammar (#852) ---")
    path = "app/(group)/[slug]/page.spec.tsx"
    tail = f"1. When the page opens, the list shall show 3 rows. (owner: {path}; env: local)"
    m = dc.CRITERION_OWNER_RE.search(tail)
    check("owner path with ( ) [ ] parses", bool(m) and m.group(1) == path and m.group(2) == "local",
          repr(m.groups() if m else None))
    check("path stops at ';' and whitespace", dc.CRITERION_OWNER_RE.search("(owner: a b.py; env: local)") is None)
    check("plain path still parses", dc.CRITERION_OWNER_RE.search("(owner: tests/test_a.py; env: ci)").group(1)
          == "tests/test_a.py")
    for mod, attr in (("validate_pipeline", "CRITERION_OWNER_RE"), ("proof_run", "CRITERION_ENV"),
                      ("review_packet", "CRITERION_OWNER_RE"), ("review_packet", "OWNER_PARTS"),
                      ("classify_delivery", "OWNER_RE"), ("plan_mechanics", "CRIT_OWNER_RE"),
                      ("driver_common", "OWNER_PATH")):
        try:
            got = getattr(importlib.import_module(mod), attr)
        except Exception as e:  # noqa: BLE001
            got = e
        check(f"{mod}.{attr} is the shared grammar", got is dc.CRITERION_OWNER_RE, repr(got))
    rep = Report()
    check_criteria("selftest", tail + "\n", rep)
    check("check_criteria accepts the bracketed owner", not any("no owner test file" in d for d in rep.defects),
          "; ".join(rep.defects))
    found = contract_path_findings("", tail, [("P1 page", ["app/"]), ("UT tests", ["tests/"])])
    check("contract_path_findings reads the bracketed owner whole", found == [], "; ".join(found))
    found = contract_path_findings("", tail, [("P1 page", ["src/"]), ("UT tests", ["tests/"])])
    check("an unowned bracketed owner is named whole", any(f"'{path}'" in f for f in found), "; ".join(found))
    return ok


def selftest_envoy_adr() -> bool:
    """The `bin/adr` ADR format and the `ticket:` field: the profile switches the ADR checks, the defaults keep them."""
    ok = True

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        print(f"{'PASS' if cond else 'FAIL'} — {name}" + (f": {detail}" if detail and not cond else ""))
        ok = ok and cond

    print("\n--- selftest: adr.format envoy-bin-adr, and the ticket: field ---")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        adrs = root / "docs" / "adrs"
        adrs.mkdir(parents=True)
        good = adrs / "202612061200-keep-the-ticket-layer-behind-one-tracker-script.md"
        good.write_text(ENVOY_GOOD_ADR)
        check("a bin/adr ADR with the three sections is clean", not validate_envoy_adr(good, root).defects,
              str(validate_envoy_adr(good, root).defects))
        bad = adrs / "202612061201-bad.md"
        bad.write_text("---\nid: ADR-0001\n---\n# Bad\n\n## Context\n\n<!-- Situation -->\n\n## Decision\n\nx\n\n"
                       "## Alternatives\n\n- y\n")
        d = validate_envoy_adr(bad, root).defects
        for want in ("front matter", "H1", "Status", "Date", "Alternatives", "Consequences", "scaffold comment"):
            check(f"a bad bin/adr ADR is caught: {want}", any(want in x for x in d), str(d))
        twin = Path(tmp) / "202612061200-second-decision.md"
        dup = Report()
        check_envoy_adr_ids([good, twin], dup)
        check("two ADRs of one minute are a DEFECT (#808)", any("share the id 202612061200" in x for x in dup.defects), str(dup.defects))
        other = Report()
        check_envoy_adr_ids([good, adrs / "202612061201-bad.md"], other)
        check("ADRs of different minutes are clean (#808)", not other.defects, str(other.defects))
        (adrs / "INDEX.md").write_text("# ADR Index\n")
        prof = root / "envoy.json"
        prof.write_text(json.dumps({"adr": {"format": "envoy-bin-adr", "dir": "docs/adrs"}}))
        old = os.environ.get("ASD_PROFILE")
        os.environ["ASD_PROFILE"] = str(prof)
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc_index = main(["--root", tmp, "--write-index"])
            check("--write-index is skipped under envoy-bin-adr and writes nothing",
                  rc_index == 0 and "disabled by repo profile (adr.format)" in out.getvalue()
                  and (adrs / "INDEX.md").read_text() == "# ADR Index\n" and not (root / "docs" / "adr").exists(),
                  out.getvalue())
            bad.unlink()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc_all = main(["--root", tmp, "--all"])
            check("--all checks the bin/adr ADRs in adr.dir, not docs/adr", rc_all == 0 and "1 ADR(s)" in out.getvalue(),
                  out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc_one = main(["--root", tmp, "--adr", "202612061200"])
            check("--adr takes the bin/adr timestamp", rc_one == 0 and "1 ADR(s)" in out.getvalue(), out.getvalue())
        finally:
            if old is None:
                os.environ.pop("ASD_PROFILE", None)
            else:
                os.environ["ASD_PROFILE"] = old

    # #882: a stacked branch's untracked and intent-to-add ADRs are checked, not "nothing to check"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _git_fixture(root)
        adrs = root / "docs" / "adrs"
        adrs.mkdir(parents=True)
        (adrs / "202612010000-old-decision.md").write_text(ENVOY_GOOD_ADR)
        git_out(root, "add", "-A")
        git_out(root, "commit", "-qm", "base")
        git_out(root, "branch", "feature-base")
        git_out(root, "checkout", "-q", "-b", "stacked")
        new_a = adrs / "202612170900-new-one.md"
        new_b = adrs / "202612170901-new-two.md"
        new_a.write_text(ENVOY_GOOD_ADR)
        new_b.write_text(ENVOY_GOOD_ADR)
        got = envoy_adr_targets(root, adrs, "feature-base")
        check("an untracked new ADR on a stacked branch is a target (#882)", got == [new_a, new_b], str(got))
        git_out(root, "add", "-N", "docs/adrs/202612170900-new-one.md")
        got = envoy_adr_targets(root, adrs, "feature-base")
        check("an intent-to-add ADR is a target too", got == [new_a, new_b], str(got))
        check("nothing new is skipped silently", envoy_adr_skipped(root, adrs, got) == [])
        check("a new ADR missing from the targets is reported as skipped",
              envoy_adr_skipped(root, adrs, [new_a]) == ["docs/adrs/202612170901-new-two.md"])
        prof = root / "envoy.json"
        prof.write_text(json.dumps({"adr": {"format": "envoy-bin-adr", "dir": "docs/adrs"}}))
        old_p = os.environ.get("ASD_PROFILE")
        os.environ["ASD_PROFILE"] = str(prof)
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main(["--root", tmp, "--base", "feature-base"])
            check("--base on the stacked branch reports both new ADRs checked", "2 ADR(s)" in out.getvalue()
                  and "nothing to check" not in out.getvalue(), out.getvalue())
        finally:
            if old_p is None:
                os.environ.pop("ASD_PROFILE", None)
            else:
                os.environ["ASD_PROFILE"] = old_p

    for label, fm, want in (("ticket: ENG-12", {"ticket": "ENG-12"}, False), ("the old jira: PROJ-1", {"jira": "PROJ-1"}, False),
                            ("neither ticket: nor jira:", {}, True)):
        r = Report()
        check_keys("W-1", fm, ["ticket"], r)
        check(f"dossier front matter with {label}", bool(r.defects) == want, str(r.defects))
    return ok


def selftest_finalize() -> bool:
    print("\n--- selftest: the finalize planner (pure cases) ---")
    ok = True

    renames, defects = plan_adr_renumber(
        {
            "ADR-0001": ["docs/adr/0001-base.md"],
            "ADR-0100": ["docs/adr/0100-own.md", "docs/adr/0100-sib.md"],
            "ADR-0200": ["docs/adr/0200-a.md", "docs/adr/0200-b.md"],
            "ADR-0300": ["docs/adr/0300-a.md", "docs/adr/0300-b.md"],
        },
        {"docs/adr/0100-own.md", "docs/adr/0200-a.md", "docs/adr/0200-b.md"},
        [1, 100, 200, 300],
    )
    case = renames == {"docs/adr/0100-own.md": "ADR-0301"} and len(defects) == 2
    ok &= case
    print(
        f"{'PASS' if case else 'FAIL'} — ADR planner: own file renumbered, "
        f"base-broken and self-collision groups are DEFECTs"
    )
    print(f"  renames={renames} defects={defects}")

    no_chain = rewrite_ids(
        "x ADR-0100 y ADR-0101", {"ADR-0100": "ADR-0101", "ADR-0101": "ADR-0102"}
    )
    case = no_chain == "x ADR-0101 y ADR-0102"
    ok &= case
    print(f"{'PASS' if case else 'FAIL'} — rewrite is single-pass: {no_chain}")

    minted = plan_renumber(
        {"W-015": ["a/W-015-own.md", "a/W-015-sib.md"], "W-016": ["a/W-016-own.md", "a/W-016-sib.md"]},
        {"a/W-015-own.md", "a/W-016-own.md"},
        [15, 16],
        "W-{:03d}",
        iter(["W-171", None]).__next__,
    )[0]
    case = minted == {"a/W-015-own.md": "W-171", "a/W-016-own.md": "W-017"}
    ok &= case
    print(f"{'PASS' if case else 'FAIL'} — renumber takes a ledger claim, else the next free number: {minted}")

    renames_d, defects_d = plan_renumber(
        {"W-014": ["a/W-014-one.md"], "W-015": ["a/W-015-own.md", "a/W-015-sib.md"]},
        {"a/W-015-own.md"},
        [14, 15],
        "W-{:03d}",
    )
    bounded = rewrite_dossier_ids("W-015 W-0150 W-0157 W-015.", {"W-015": "W-016"})
    case = (
        renames_d == {"a/W-015-own.md": "W-016"}
        and not defects_d
        and bounded == "W-016 W-0150 W-0157 W-016."
    )
    ok &= case
    print(
        f"{'PASS' if case else 'FAIL'} — dossier planner and bounded rewrite: {renames_d} / {bounded}"
    )

    merged = {
        "docs/learned-rules.md": (
            "### LRN-0001: base rule\n\nBase.\n\n"
            "### LRN-0002: sibling rule\n\nSibling.\n\n"
            "### LRN-0002: own rule\n\nOwn cites LRN-0002.\n"
        )
    }
    tips = {
        "docs/learned-rules.md": (
            "### LRN-0001: base rule\n\nBase.\n\n"
            "### LRN-0002: own rule\n\nOwn cites LRN-0002.\n"
        )
    }
    bases = {"docs/learned-rules.md": "### LRN-0001: base rule\n\nBase.\n"}
    lrn_map, own_by_ledger = plan_lrn_renumber(merged, tips, bases)
    case = lrn_map == {"LRN-0002": "LRN-0003"} and own_by_ledger[
        "docs/learned-rules.md"
    ] == {"### LRN-0002: own rule"}
    ok &= case
    print(
        f"{'PASS' if case else 'FAIL'} — LRN planner: own header renumbered, "
        f"sibling kept; map={lrn_map}"
    )

    applied = apply_lrn_renumber(
        merged["docs/learned-rules.md"],
        own_by_ledger["docs/learned-rules.md"],
        lrn_map,
        tips["docs/learned-rules.md"],
    )
    case = (
        "### LRN-0003: own rule" in applied
        and "### LRN-0002: sibling rule" in applied
        and "### LRN-0002: own rule" not in applied
        and "Own cites LRN-0003." in applied
    )
    ok &= case
    print(
        f"{'PASS' if case else 'FAIL'} — LRN apply: own section rewritten, "
        f"sibling section untouched"
    )

    amend_lrn, _ = plan_lrn_renumber(
        {"l": "### LRN-0001: new title\n\nx\n\n### LRN-0001: sibling\n\ny\n"},
        {"l": "### LRN-0001: new title\n\nx\n"},
        {"l": "### LRN-0001: old title\n\nx\n"},
    )
    case = amend_lrn == {}
    ok &= case
    print(f"{'PASS' if case else 'FAIL'} — LRN planner: an amended rule (same id, new heading text) is not renumbered (#446): {amend_lrn}")

    print("\n--- selftest: finalize end-to-end on a fixture repository ---")
    if not shutil.which("git"):
        print("SKIP  git not found; the repository scenario was not run")
        return ok
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        root.mkdir()
        try:
            git_out(root, "init", "-q", "-b", "main")
            git_out(root, "config", "user.email", "selftest@example.invalid")
            git_out(root, "config", "user.name", "selftest")

            adr = root / "docs" / "adr"
            rules = root / "docs" / "learned-rules.md"
            evidence = root / "docs" / "learned-rules-evidence.md"
            dossiers = root / ".discovery" / "dossiers"
            adr.mkdir(parents=True)
            dossiers.mkdir(parents=True)
            (root / ".gitattributes").write_text("docs/learned-rules*.md merge=union\n")

            (adr / "0001-base.md").write_text(
                FINALIZE_ADR.format(num="0001", title="Base decision")
            )
            rules.write_text(
                "# Learned rules\n\n## Mirror\n\n"
                "| Rule | Title |\n|---|---|\n| LRN-0001 | base rule |\n\n"
                "## Ratified rules\n\n### LRN-0001: base rule\n\nBase body.\n"
            )
            evidence.write_text(
                "# Evidence\n\n### LRN-0001: base rule\n\nBase evidence.\n"
            )
            dossier = dossiers / "W-0901-finalize.md"
            dossier.write_text("---\nid: W-0901\nadrs: []\n---\n\n## Problem\n\nP.\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "base")

            git_out(root, "checkout", "-q", "-b", "feat")
            (adr / "0002-own.md").write_text(
                FINALIZE_ADR.format(num="0002", title="Own decision")
            )
            (dossiers / "W-0902-own.md").write_text(
                "---\nid: W-0902\nadrs: []\nblocked_by: [W-0901]\n---\n\n"
                "## Problem\n\nOwn plan W-0902 cites W-0901.\n"
            )
            with rules.open("a") as f:
                f.write("\n### LRN-0002: own rule\n\nOwn body cites LRN-0002 once.\n")
                f.write("| LRN-0002 | own rule |\n")
            with evidence.open("a") as f:
                f.write("\n### LRN-0002: own rule\n\nOwn evidence LRN-0002.\n")
            dossier.write_text(
                "---\nid: W-0901\nadrs: [ADR-0002]\n---\n\n## Problem\n\nP.\n\n"
                "## Build log\n\n"
                "- note: earlier this branch wrote adrs: [ADR-0002] here by "
                "mistake, restored by hand\n"
            )
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "own")

            git_out(root, "checkout", "-q", "main")
            (adr / "0002-sib.md").write_text(
                FINALIZE_ADR.format(num="0002", title="Sibling decision")
            )
            (dossiers / "W-0902-sib.md").write_text(
                "---\nid: W-0902\nadrs: []\n---\n\n## Problem\n\nSibling plan.\n"
            )
            (dossiers / "W-0900-foreign.md").write_text(
                "---\nid: W-0900\nadrs: []\n---\n\n## Build log\n\n"
                "- note: see ADR-0002 (the sibling's own decision) for "
                "background\n"
            )
            with rules.open("a") as f:
                f.write(
                    "\n### LRN-0002: sibling rule\n\nSibling body.\n"
                    "| LRN-0002 | sibling rule |\n"
                )
            with evidence.open("a") as f:
                f.write("\n### LRN-0002: sibling rule\n\nSibling evidence.\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "sibling")

            git_out(root, "checkout", "-q", "feat")
            git_out(root, "merge", "-q", "--no-edit", "main")
        except RuntimeError as exc:
            print(f"FAIL  fixture repository could not be built: {exc}")
            return False

        sib_before = (dossiers / "W-0902-sib.md").read_bytes()
        foreign_before = (dossiers / "W-0900-foreign.md").read_bytes()

        buf1 = io.StringIO()
        with contextlib.redirect_stdout(buf1):
            rc = run_finalize(root, "main")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc2 = run_finalize(root, "main")
        rules_text = rules.read_text()
        evidence_text = evidence.read_text()
        index_text = (adr / "index.md").read_text()
        checks = {
            "exit code 0": rc == 0,
            "own ADR renamed to 0003": (adr / "0003-own.md").exists()
            and not (adr / "0002-own.md").exists()
            and "id: ADR-0003" in (adr / "0003-own.md").read_text(),
            "sibling ADR untouched": "id: ADR-0002"
            in (adr / "0002-sib.md").read_text(),
            "own LRN renumbered, sibling kept": "### LRN-0003: own rule" in rules_text
            and "### LRN-0002: own rule" not in rules_text
            and "### LRN-0002: sibling rule" in rules_text,
            "own mirror row rewritten": "| LRN-0003 | own rule |" in rules_text
            and "| LRN-0002 | own rule |" not in rules_text
            and "| LRN-0002 | sibling rule |" in rules_text,
            "own body id rewritten": "Own body cites LRN-0003 once." in rules_text,
            "evidence ledger follows": "### LRN-0003: own rule" in evidence_text
            and "Own evidence LRN-0003." in evidence_text,
            "dossier adrs updated": "adrs: [ADR-0003]" in dossier.read_text(),
            "own dossier build-log quote unchanged": (
                "wrote adrs: [ADR-0002] here by mistake" in dossier.read_text()
            ),
            "sibling dossier byte-identical": (dossiers / "W-0902-sib.md").read_bytes()
            == sib_before,
            "foreign dossier untouched, NOTICE printed": (
                dossiers / "W-0900-foreign.md"
            ).read_bytes()
            == foreign_before
            and "W-0900-foreign.md" in buf1.getvalue()
            and "NOTICE" in buf1.getvalue(),
            "own dossier renumbered to W-0903": (dossiers / "W-0903-own.md").exists()
            and not (dossiers / "W-0902-own.md").exists()
            and "id: W-0903" in (dossiers / "W-0903-own.md").read_text()
            and "Own plan W-0903 cites W-0901."
            in (dossiers / "W-0903-own.md").read_text(),
            "sibling dossier untouched": "id: W-0902"
            in (dossiers / "W-0902-sib.md").read_text(),
            "index regenerated": index_text == render_index(adr_rows(adr))
            and "| ADR-0003 |" in index_text
            and index_text.count("| ADR-0002 |") == 1,
            "second run is a no-op": rc2 == 0
            and "nothing to renumber" in buf.getvalue(),
        }
        for name, passed in checks.items():
            ok &= passed
            print(f"{'PASS' if passed else 'FAIL'} — {name}")
    return ok


def selftest_flow2() -> bool:
    print("\n--- selftest: flow-2 dossiers (sections, front matter, criteria) ---")
    ok = True
    own = " (owner: tests/unit/test_flush.py; env: local)"
    crit_start = GOOD_DOSSIER.index("1. With 3 parallel")
    crit_end = GOOD_DOSSIER.index("## Build log")
    base = GOOD_DOSSIER[:crit_start] + "{CRIT}\n\n" + GOOD_DOSSIER[crit_end:]
    base = base.replace("adrs: []\n---", "adrs: []\nflow: 2\ncontract_commit: null\n---")
    base = base.replace(
        "## Contract\n", "## Decisions\n\nD1: one lock guards the drain.\n\n## Contract\n", 1
    )
    cases = [
        ("flow-2 with Decisions passes", base, f"1. The queue shall drain once per batch of 10.{own}", True),
        ("a criterion of any sentence shape passes", base, f"1. With 3 calls, the queue drains 1 time.{own}", True),
        ("contract_commit sha accepted", base.replace("contract_commit: null", "contract_commit: 3f2611f"),
         f"1. The queue shall drain 10 items.{own}", True),
        ("contract_commit junk fails", base.replace("contract_commit: null", "contract_commit: zzz"),
         f"1. The queue shall drain 10 items.{own}", False),
        ("Check with command passes", base, f"1. The queue shall drain 10 items. Check: `pytest -q`{own}", True),
        ("Check with empty command fails", base, f"1. The queue shall drain 10 items. Check: ``{own}", False),
        ("Check with no command fails", base, f"1. The queue shall drain 10 items. Check:{own}", False),
        ("flow-2 criterion without owner still fails", base, "1. The queue shall drain 10 items.", False),
    ]
    no_decisions = base.replace("## Decisions\n\nD1: one lock guards the drain.\n\n", "")
    cases.append(
        ("flow-2 missing Decisions fails", no_decisions,
         f"1. The queue shall drain 10 items.{own}", False)
    )
    okcrit = f"1. The queue shall drain 10 items.{own}"
    one = "| UT unit tests | tests/unit/test_flush.py | — |\n| IT flow tests | tests/integration/test_flush_flow.py | — |\n"
    base1 = base.replace(one, "")
    kan = base1.replace("## Decisions\n\nD1: one lock guards the drain.\n\n", "").replace("flow: 2\n", "flow: 2\ndelivery: kanban\n")
    gate = "delivery_gates:\n  - G2 pass: no member used outside the package\n"
    cases += [
        ("kanban without Decisions passes", kan, okcrit, True),
        ("kanban with Decisions passes", base1.replace("flow: 2\n", "flow: 2\ndelivery: kanban\n"), okcrit, True),
        ("delivery stub without Decisions still fails", no_decisions.replace("flow: 2\n", "flow: 2\ndelivery: stub\n"), okcrit, False),
        ("delivery other than stub|kanban fails", base.replace("flow: 2\n", "flow: 2\ndelivery: fast\n"), okcrit, False),
        ("kanban with two implementer packages fails",
         kan.replace("## Acceptance criteria", "| second | src/other.py |\n\n## Acceptance criteria"), okcrit, False),
        ("kanban with P1 only plus UT/IT rows passes", base.replace("flow: 2\n", "flow: 2\ndelivery: kanban\n"), okcrit, True),
        ("passing delivery_gates line accepted", base.replace("adrs: []\n", "adrs: []\n" + gate), okcrit, True),
        ("malformed delivery_gates line fails",
         base.replace("adrs: []\n", "adrs: []\ndelivery_gates:\n  - G2 maybe\n"), okcrit, False),
        ("kanban with a failed gate fails",
         kan.replace("adrs: []\n", "adrs: []\ndelivery_gates:\n  - G3 fail: drops a table\n"), okcrit, False),
        ("batch: lowercase words joined by dashes accepted", base.replace("flow: 2\n", "flow: 2\nbatch: product-a\n"), okcrit, True),
        ("batch: an invalid name fails", base.replace("flow: 2\n", "flow: 2\nbatch: Product_A\n"), okcrit, False),
        ("blocked_by: a ticket key accepted", base.replace("blocked_by: []", "blocked_by: [W-001, ENG-783]"), okcrit, True),
        ("blocked_by: a malformed entry fails", base.replace("blocked_by: []", "blocked_by: [eng783]"), okcrit, False),
        ("parent: a ticket key accepted", base.replace("flow: 2\n", "flow: 2\nparent: ENG-700\n"), okcrit, True),
        ("parent: a malformed value fails", base.replace("flow: 2\n", "flow: 2\nparent: nope\n"), okcrit, False),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "src").mkdir()
        (root / "src" / "flush.py").write_text("a\nb\nc\nd\n")
        dd = root / ".discovery" / "dossiers"
        dd.mkdir(parents=True)
        for name, text, crit, want_pass in cases:
            f = dd / "W-014-flow2.md"
            f.write_text(text.replace("{CRIT}", crit))
            rep = validate_dossier(f, root)
            passed = (not rep.defects) == want_pass
            ok = ok and passed
            print(f"{'ok  ' if passed else 'FAIL'}  flow-2: {name}")
            if not passed:
                print("      " + "; ".join(rep.defects))
        f = dd / "W-014-old.md"
        f.write_text(GOOD_DOSSIER)
        rep = validate_dossier(f, root)
        passed = not rep.defects
        ok = ok and passed
        print(f"{'ok  ' if passed else 'FAIL'}  flow-2: old dossier without Decisions still passes")
        f.write_text(GOOD_DOSSIER.replace("adrs: []\n---", "adrs: []\nflow: 3\n---"))
        passed = bool(validate_dossier(f, root).defects)
        ok = ok and passed
        print(f"{'ok  ' if passed else 'FAIL'}  flow-2: flow other than 2 fails")
    return ok


def selftest() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "src").mkdir()
        (root / "src" / "flush.py").write_text("a\nb\nc\nd\n")
        d = root / ".discovery" / "dossiers"
        a = root / "docs" / "adr"
        d.mkdir(parents=True)
        a.mkdir(parents=True)
        (d / "W-014-flush.md").write_text(GOOD_DOSSIER)
        (a / "0007-flush.md").write_text(GOOD_ADR)
        (a / "index.md").write_text(render_index(adr_rows(a)))

        # #164: a dossier planned in another checkout validates in the build
        # repository — anchors and baseline warn and name the re-point, they do
        # not fail; without planning_repo the old defects stand.
        planned_elsewhere = (
            GOOD_DOSSIER.replace("id: W-014", "id: W-015")
            .replace(
                "baseline_commit: 3f2611f",
                "baseline_commit: 7a1486b\nplanning_repo: https://github.com/org/planning-checkout",
            )
            .replace(
                "  - src/flush.py:3",
                "  - docs/research/podcast-plan.md:12\n  - src/flush.py:3",
            )
        )
        (d / "W-015-planned.md").write_text(planned_elsewhere)
        rep2 = Report()
        rep2.merge(validate_dossier(d / "W-015-planned.md", root))
        checks_164 = {
            "planned elsewhere: no anchor DEFECT": not rep2.defects
            or not any("anchor" in x for x in rep2.defects),
            "planned elsewhere: the unresolvable anchor warns and names the re-point": any(
                "planning repository" in w for w in rep2.warnings
            ),
        }
        (d / "W-016-noplanning.md").write_text(
            planned_elsewhere.replace(
                "\nplanning_repo: https://github.com/org/planning-checkout", ""
            )
            .replace("  - docs/research/podcast-plan.md:12\n", "")
            .replace("id: W-015", "id: W-016")
        )
        rep3 = Report()
        rep3.merge(validate_dossier(d / "W-016-noplanning.md", root))
        checks_164[
            "without planning_repo an unresolvable baseline only warns (a tempdir is no git repository; the probe is skipped)"
        ] = not rep3.defects
        # #589: a `package | ID | depends on | Owned` header validates like the canonical one
        (d / "W-017-altheader.md").write_text(
            GOOD_DOSSIER.replace("id: W-014", "id: W-017").replace(
                "| Package | Owned paths | Depends on |\n|---|---|---|\n| P1 drain lock | src/flush.py | — |\n"
                "| UT unit tests | tests/unit/test_flush.py | — |\n| IT flow tests | tests/integration/test_flush_flow.py | — |\n",
                "| package | ID | depends on | Owned |\n|---|---|---|---|\n| drain lock | P1 | — | src/flush.py |\n"
                "| unit tests | UT | — | tests/unit/test_flush.py |\n| flow tests | IT | — | tests/integration/test_flush_flow.py |\n",
            )
        )
        alt = parse_packages(sections((d / "W-017-altheader.md").read_text()).get("## Work packages", ""))
        rep_alt = Report()
        rep_alt.merge(validate_dossier(d / "W-017-altheader.md", root))
        checks_164["#589: the `package | ID | depends on | Owned` header reads as labelled rows of paths"] = (
            alt == [("P1 drain lock", ["src/flush.py"]), ("UT unit tests", ["tests/unit/test_flush.py"]),
                    ("IT flow tests", ["tests/integration/test_flush_flow.py"])]
        )
        checks_164["#589: a dossier with that header raises no work-packages DEFECT"] = not any(
            "Work packages" in x for x in rep_alt.defects
        )
        (d / "W-017-altheader.md").unlink()  # the id-uniqueness checks below read this folder
        for name, passed in checks_164.items():
            print(f"{'PASS' if passed else 'FAIL'} — {name}")
        if not all(checks_164.values()):
            return 1
        # `pr:` is null or a list of full PR URLs; every legacy shape is a warning naming the canonical form
        pr_url = "https://github.com/o/r/pull/83"
        pr_checks = {}
        for label, val, canon in [
            ("null", "null", True),
            ("one URL list", f"[{pr_url}]", True),
            ("two URL list", f"[{pr_url}, https://github.com/o/r/pull/84]", True),
            ("bare URL", pr_url, False),
            ("number", "79", False),
            ("number list", "[79, 80]", False),
            ("comma-joined URLs", f"{pr_url}, https://github.com/o/r/pull/84", False),
            ("empty", "", False),
        ]:
            r_pr = Report()
            check_pr_field("W-014", GOOD_DOSSIER.replace("pr: null", f"pr: {val}".rstrip()), r_pr)
            pr_checks[f"pr field {label}: {'accepted' if canon else 'warns with the canonical form'}"] = (
                not r_pr.warnings if canon else any("pr: [https://" in w for w in r_pr.warnings)
            ) and not r_pr.defects
        r_tp = Report()
        check_pr_field("W-014", GOOD_DOSSIER.replace("pr: null", "pr: null\ntests_pr: [https://github.com/o/r/pull/84]"), r_tp)
        pr_checks["tests_pr: a list of full URLs is accepted"] = not r_tp.warnings and not r_tp.defects
        r_tp = Report()
        check_pr_field("W-014", GOOD_DOSSIER.replace("pr: null", "pr: null\ntests_pr: 84"), r_tp)
        pr_checks["tests_pr: a bare number warns"] = any("tests_pr" in w for w in r_tp.warnings)
        r_tp = Report()
        (d / "W-099-tp.md").write_text(GOOD_DOSSIER.replace("W-014", "W-099").replace("pr: null", "pr: null\ntests_pr: null"))
        pr_checks["tests_pr is a known optional front-matter key"] = "tests_pr" in DOSSIER_KEYS and "tests_pr" in DOSSIER_OPTIONAL_KEYS
        (d / "W-099-tp.md").unlink()
        with tempfile.TemporaryDirectory() as ntmp:
            nd = Path(ntmp) / ".discovery" / "dossiers"
            nd.mkdir(parents=True)
            subprocess.run(["git", "-C", ntmp, "init", "-q"], check=True, capture_output=True)
            subprocess.run(["git", "-C", ntmp, "remote", "add", "origin", "https://github.com/o/r.git"], check=True, capture_output=True)
            (nd / "W-014-x.md").write_text(GOOD_DOSSIER.replace("pr: null", "pr: 79"))
            proc = subprocess.run([sys.executable, os.path.abspath(__file__), "--normalize-pr", "--root", ntmp],
                                  capture_output=True, text=True)
            pr_checks["--normalize-pr rewrites a number to its URL list through origin, in place"] = (
                proc.returncode == 0
                and (nd / "W-014-x.md").read_text() == GOOD_DOSSIER.replace("pr: null", "pr: [https://github.com/o/r/pull/79]")
            )
        for name, passed in pr_checks.items():
            print(f"{'PASS' if passed else 'FAIL'} — {name}")
        if not all(pr_checks.values()):
            return 1
        (d / "W-015-planned.md").unlink()
        (d / "W-016-noplanning.md").unlink()

        # #233: the dossier's own id inside ## Contract is a DEFECT; in ## Build log it is fine.
        (d / "W-017-idcontract.md").write_text(
            GOOD_DOSSIER.replace("id: W-014", "id: W-017").replace(
                "Drain queued items to the store, oldest first.", "Drain queued items (see w-017) to the store, oldest first."))
        (d / "W-018-idlog.md").write_text(GOOD_DOSSIER.replace("id: W-014", "id: W-018") + "\nW-018: noted in the log.\n")
        r17, r18 = Report(), Report()
        r17.merge(validate_dossier(d / "W-017-idcontract.md", root))
        r18.merge(validate_dossier(d / "W-018-idlog.md", root))
        # In committed mode (the repository tracks .discovery/) the id is public: no DEFECT.
        croot = root / "committed"
        (croot / ".discovery" / "dossiers").mkdir(parents=True)
        (croot / "src").mkdir()
        (croot / "src" / "flush.py").write_text("a\nb\nc\nd\n")
        (croot / ".discovery" / "dossiers" / "W-017-idcontract.md").write_text((d / "W-017-idcontract.md").read_text())
        for args in (["init", "-q"], ["add", ".discovery"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "x"]):
            subprocess.run(["git", "-C", str(croot), *args], capture_output=True, check=False)
        r19 = Report()
        r19.merge(validate_dossier(croot / ".discovery" / "dossiers" / "W-017-idcontract.md", croot))
        checks_233 = {
            "the dossier's own id inside ## Contract is a DEFECT naming the id": any("## Contract" in x and "W-017" in x for x in r17.defects),
            "the dossier's own id outside ## Contract raises nothing": not any("own id" in x for x in r18.defects),
            "in committed mode the id inside ## Contract raises nothing": not any("own id" in x for x in r19.defects),
        }
        for name, passed in checks_233.items():
            print(f"{'PASS' if passed else 'FAIL'} — {name}")
        if not all(checks_233.values()):
            return 1
        # anchors resolve against the build worktree when given, not the checkout the dossier is read from
        bare = root / "bare-checkout"
        bare.mkdir()
        r_main = validate_dossier(d / "W-018-idlog.md", bare)
        r_wt = validate_dossier(d / "W-018-idlog.md", bare, croot)
        checks_anchor = {
            "anchors missing in the checkout are a DEFECT": any("does not exist" in x for x in r_main.defects),
            "anchors found in the given worktree are not": not any("does not exist" in x for x in r_wt.defects),
        }
        for name, passed in checks_anchor.items():
            print(f"{'PASS' if passed else 'FAIL'} — {name}")
        if not all(checks_anchor.values()):
            return 1
        (d / "W-017-idcontract.md").unlink()
        (d / "W-018-idlog.md").unlink()

        rep = Report()
        rep.merge(validate_dossier(d / "W-014-flush.md", root))
        rep.merge(validate_adr(a / "0007-flush.md", root))
        check_index(a, rep)
        print("--- selftest: the reference dossier and ADR ---")
        rc = rep.emit()

        print("\n--- selftest: overlapping owned paths must be a DEFECT ---")
        bad = GOOD_DOSSIER.replace(
            "| UT unit tests | tests/unit/test_flush.py",
            "| UT unit tests | src/flush.py",
        )
        (d / "W-015-bad.md").write_text(bad.replace("W-014", "W-015"))
        bad_rep = validate_dossier(d / "W-015-bad.md", root)
        caught = any("disjoint" in x for x in bad_rep.defects)
        print("\n".join(bad_rep.defects) or "(no defects)")
        print(
            f"\n{'PASS' if caught else 'FAIL'} — overlap "
            f"{'detected' if caught else 'NOT detected'}"
        )

        print("\n--- selftest: a fenced '## ' in the build log is not a section ---")
        fenced = GOOD_DOSSIER.replace(
            "## Build log\n",
            "## Build log\n\n"
            "- r1 style: CR-style-1 accepted — quoted excerpt below\n\n"
            "```markdown\n"
            "## CR-1: rename the drain lock\n"
            "```\n",
        )
        (d / "W-016-fenced.md").write_text(fenced.replace("W-014", "W-016"))
        fenced_rep = validate_dossier(d / "W-016-fenced.md", root)
        clean = not any("section" in x for x in fenced_rep.defects)
        print("\n".join(fenced_rep.defects) or "(no defects)")
        print(
            f"\n{'PASS' if clean else 'FAIL'} — fenced heading "
            f"{'ignored' if clean else 'treated as a section'}"
        )

        print("\n--- selftest: review status without a checklist artefact is a DEFECT ---")
        nocheck = GOOD_DOSSIER.replace("status: ready", "status: review")
        (d / "W-017-nocheck.md").write_text(nocheck.replace("W-014", "W-017"))
        nocheck_rep = validate_dossier(d / "W-017-nocheck.md", root)
        caught_pcl = any("checklist artefact" in x for x in nocheck_rep.defects)
        # a Build log mention is not a checklist
        (d / "W-017-nocheck.md").write_text(
            nocheck.replace("W-014", "W-017").replace("## Build log\n", "## Build log\n\nPROMISE_CHECKLIST: flush — return meaning.\n")
        )
        mention_rep = validate_dossier(d / "W-017-nocheck.md", root)
        caught_pcl = caught_pcl and not any("PROMISE_CHECKLIST" in x for x in mention_rep.defects) and any(
            "legacy" in x for x in mention_rep.warnings
        )
        # the artefact must name contract members
        ck = root / ".discovery" / "checklists"
        ck.mkdir(parents=True, exist_ok=True)
        (ck / "W-017.md").write_text("ghost_member — return meaning: gives 3\n")
        ghost_rep = validate_dossier(d / "W-017-nocheck.md", root)
        caught_pcl = caught_pcl and any("ghost_member" in x for x in ghost_rep.defects)
        (ck / "W-017.md").write_text("flush — return meaning: gives 3\n")
        ok_rep = validate_dossier(d / "W-017-nocheck.md", root)
        caught_pcl = caught_pcl and not any("checklist" in x for x in ok_rep.defects)
        print("\n".join(nocheck_rep.defects + ghost_rep.defects) or "(no defects)")
        print(
            f"\n{'PASS' if caught_pcl else 'FAIL'} — missing checklist artefact "
            f"{'detected, a log mention is not one, phantom members refused' if caught_pcl else 'NOT detected'}"
        )

        # #462 #459 #444: an id-prefixed (and tagged) checklist line names its member after the id, for a Python contract too
        (ck / "W-017.md").write_text("FA1.1 [whole-value] flush — return meaning: gives 3\nIS1.2 flush — return: gives 4\n")
        idp_rep = validate_dossier(d / "W-017-nocheck.md", root)
        (ck / "W-017.md").write_text("FA1.1 ghost_member — return meaning: gives 3\n")
        idg_rep = validate_dossier(d / "W-017-nocheck.md", root)
        (ck / "W-017.md").write_text("flush — return meaning: gives 3\n")
        py_contract = "def select_one_binary(x):\n    \"\"\"pick\"\"\"\n"
        id_ok = (checklist_member_name("NU1.1 escaped_path_text") == "escaped_path_text"
                 and checklist_member_name("FA1.11 [whole-value] select_one_binary") == "select_one_binary"
                 and checklist_member_name("mod.flush") == "flush" and checklist_member_name("flush()") == "flush")
        id_ok = id_ok and not any("checklist" in x for x in idp_rep.defects) \
            and any("ghost_member" in x for x in idg_rep.defects) \
            and "select_one_binary" in CONTRACT_MEMBER_RE.findall(py_contract)
        print(f"{'PASS' if id_ok else 'FAIL'} — checklist id prefix and [tag] are not part of the member name")
        caught_pcl = caught_pcl and id_ok

        print("\n--- selftest: a criterion with no owner/env is a DEFECT ---")
        noowner = GOOD_DOSSIER.replace(
            "2. `flush(batch_size=0)` raises ValueError. "
            "(owner: tests/unit/test_flush.py; env: local)",
            "2. `flush(batch_size=0)` raises ValueError.",
        )
        (d / "W-019-noowner.md").write_text(noowner.replace("W-014", "W-019"))
        noowner_rep = validate_dossier(d / "W-019-noowner.md", root)
        caught_owner = any("owner" in x for x in noowner_rep.defects)
        print("\n".join(noowner_rep.defects) or "(no defects)")
        print(
            f"\n{'PASS' if caught_owner else 'FAIL'} — ownerless criterion "
            f"{'detected' if caught_owner else 'NOT detected'}"
        )

        print("\n--- selftest: a contract-fix commit without a Lesson trailer is a DEFECT ---")
        caught_lesson = selftest_contract_lessons()
        caught_review_rules = selftest_review_rules()
        caught_receipts = selftest_receipts()
        caught_sites = (selftest_settled_sites() and selftest_settle_flow() and selftest_stub_ownership() and selftest_ste_counts() and selftest_contract_facts()
                        and selftest_byte_pins())

        print("\n--- selftest: done without a deferred record is a DEFECT ---")
        nodeferred = GOOD_DOSSIER.replace("status: ready", "status: done")
        (d / "W-020-nodeferred.md").write_text(nodeferred.replace("W-014", "W-020"))
        nodeferred_rep = validate_dossier(d / "W-020-nodeferred.md", root)
        caught_deferred = any("no deferred record" in x for x in nodeferred_rep.defects)
        legacy = nodeferred.replace("W-014", "W-020").replace("## Build log\n", "## Build log\n\nDEFERRED: none — sources: own reads.\n")
        (d / "W-020-nodeferred.md").write_text(legacy)
        legacy_rep = validate_dossier(d / "W-020-nodeferred.md", root)
        caught_deferred = caught_deferred and not any("deferred record" in x for x in legacy_rep.defects)
        dr = root / ".discovery" / "deferred"
        dr.mkdir(parents=True, exist_ok=True)
        (dr / "W-020.yaml").write_text('{"items": [], "sources": []}')
        empty_rep = validate_dossier(d / "W-020-nodeferred.md", root)
        caught_deferred = caught_deferred and any("sources" in x for x in empty_rep.defects)
        (dr / "W-020.yaml").unlink()
        print("\n".join(nodeferred_rep.defects) or "(no defects)")
        print(
            f"\n{'PASS' if caught_deferred else 'FAIL'} — missing deferred "
            f"record {'detected' if caught_deferred else 'NOT detected'}"
        )

        print("\n--- selftest: done with a deferred record is clean ---")
        deferred = GOOD_DOSSIER.replace("status: ready", "status: done").replace("W-014", "W-021")
        (d / "W-021-deferred.md").write_text(deferred)
        (ck / "W-021.md").write_text("flush — return meaning: gives 3\n")
        (dr / "W-021.yaml").write_text('{"items": [], "sources": ["own reads", "NOTICED harvest"]}')
        deferred_rep = validate_dossier(d / "W-021-deferred.md", root)
        deferred_clean = not any("deferred record" in x or "checklist" in x for x in deferred_rep.defects)
        print("\n".join(deferred_rep.defects) or "(no defects)")
        print(
            f"\n{'PASS' if deferred_clean else 'FAIL'} — deferred record "
            f"{'accepted' if deferred_clean else 'rejected'}"
        )
        print("\n--- selftest: two dossiers with one id is a DEFECT ---")
        (d / "W-014-twin.md").write_text(GOOD_DOSSIER)
        dup_rep = Report()
        check_dossier_ids(d, dup_rep)
        caught_dup = any("two dossiers" in x for x in dup_rep.defects)
        (d / "W-014-twin.md").unlink()
        clean_rep = Report()
        check_dossier_ids(d, clean_rep)
        caught_dup = caught_dup and not clean_rep.defects
        print("\n".join(dup_rep.defects) or "(no defects)")
        print(
            f"\n{'PASS' if caught_dup else 'FAIL'} — duplicate dossier id "
            f"{'detected, distinct ids clean' if caught_dup else 'NOT handled'}"
        )

        finalize_ok = selftest_finalize()
        flow2_ok = selftest_flow2()
        pre_fanout_ok = selftest_pre_fanout() and selftest_census_gates()
        pre_fanout_local_ok = selftest_pre_fanout_local()
        contract_lint_ok = selftest_contract_lint()
        visual_ok = selftest_visual_review()
        c3_ok = selftest_c3_gate()
        diagram_ok = selftest_diagram_gate()
        mode_ok = selftest_mode()
        blockers_ok = selftest_blocker_removal()
        proofs_ok = selftest_proofs()
        plan_gates_ok = selftest_plan_gate_wiring() and plan_gates.selftest() == 0
        envoy_adr_ok = selftest_envoy_adr()
        owner_grammar_ok = selftest_owner_grammar()
        lookup_ok = selftest_dossier_lookup()
        return (
            rc
            if (
                caught
                and clean
                and caught_pcl
                and caught_lesson
                and caught_review_rules
                and caught_receipts
                and caught_sites
                and caught_owner
                and caught_deferred
                and deferred_clean
                and caught_dup
                and finalize_ok
                and flow2_ok
                and pre_fanout_ok
                and pre_fanout_local_ok
                and contract_lint_ok
                and visual_ok
                and c3_ok
                and diagram_ok
                and plan_gates_ok
                and mode_ok
                and blockers_ok
                and proofs_ok
                and envoy_adr_ok
                and owner_grammar_ok
                and lookup_ok
            )
            else 1
        )


def selftest_contract_lint() -> bool:
    """#851 #862 #855 #873 #854: the pre-fan-out contract lint, and the plan-time shape defects."""
    ok = True

    def check(name: str, cond: bool, detail: object = "") -> None:
        nonlocal ok
        print(f"{'PASS' if cond else 'FAIL'} — {name}" + (f": {detail}" if detail and not cond else ""))
        ok = ok and cond

    print("\n--- selftest: the contract lint before the fan-out ---")
    fence = "```"

    def contract(*blocks: str) -> str:
        return "\n".join(f"{fence}ts\n{b}\n{fence}\n" for b in blocks)

    twice = contract(
        "/** Lists. */\nexport function list(args: { orgId: string; limit?: number }): Promise<string[]>",
        "/** Counts. */\nexport function count(args: {\n  limit?: number\n  orgId: string\n}): Promise<number>",
    )
    found = repeated_object_literals(twice)
    check("one object literal repeated across two members is flagged (order and layout ignored)",
          len(found) == 1 and found[0][2] == 2, found)
    aliased = contract(
        "/** The args. */\nexport type ListArgs = { orgId: string; limit?: number }\n"
        "/** Lists. */\nexport function list(args: ListArgs): Promise<string[]>\n"
        "/** Counts. */\nexport function count(args: ListArgs): Promise<number>",
    )
    check("an alias used by two members is clean", not repeated_object_literals(aliased))
    once = contract("/** Lists. */\nexport function list(args: { orgId: string; limit?: number }): Promise<string[]>\n"
                    "export interface A { orgId: string; limit?: number }\nexport type B = { orgId: string; limit?: number }")
    check("one use beside an interface and a type declaration is not a repeat", not repeated_object_literals(once))
    check("a one-member literal is never flagged", not repeated_object_literals(contract(
        "export function a(x: { id: string }): void\nexport function b(x: { id: string }): void")))
    rep = Report()
    check_contract_shapes("W-1 ## Contract", twice, rep)
    check("check_contract_shapes reports the repeat as a DEFECT", len(rep.defects) == 1 and "type` alias" in rep.defects[0], rep.defects)

    table = contract("/** Orders. */\nexport const orders: PgTable /* columns: id */\nexport const job: InngestFunction")
    found_t = contract_shape_findings(table)
    check("`: PgTable` and `: InngestFunction` annotations are DEFECTs naming the line and the initializer form",
          len(found_t) == 2 and "line 3" in found_t[0] and "= pgTable(" in found_t[0] and "inngest.createFunction(" in found_t[1], found_t)
    check("an initializer-declared table is clean",
          not contract_shape_findings(contract("export const orders = pgTable('orders', { id: uuid('id') })")))

    kept = contract("/**\n * Reads the rows.\n * @internal\n */\nexport function rows(): number")
    check("a prose doc comment carrying @internal is flagged under strip_before_push", len(doc_tag_keepalive_findings(kept)) == 1)
    check("a doc comment that is only @internal survives the strip and is not flagged",
          not doc_tag_keepalive_findings(contract("/** @internal */\nexport function rows(): number")))

    bad_topic = contract("/**\n * Reads it.\n * @external-contract SAP Ariba Supplier Data API: amounts are cents\n */\nexport function f(): number")
    t_bad = tag_comment_findings(bad_topic)
    check("a two-word topic breaks the allowed shape, naming the line and the shape",
          len(t_bad) == 1 and "line 4" in t_bad[0] and "one-token topic" in t_bad[0], t_bad)
    in_doc = contract("/**\n * Reads it.\n * @external-contract ariba: amounts are cents\n * @invariant never negative\n */\nexport function f(): number")
    check("a well-formed tag inside a doc comment is rewritten by the strip to the allowed shape", not tag_comment_findings(in_doc))
    check("a whole-line // tag with a one-token topic is clean",
          not tag_comment_findings(contract("// @external-contract ariba: cents\nexport function f(): number")))
    check("a topic with no colon is refused", len(tag_comment_findings(contract("// @external-contract ariba cents\nexport const a = 1"))) == 1)
    check("a profile tag_shape replaces the built-in one",
          len(tag_comment_findings(contract("// @invariant fine\nexport const a = 1"), r"^// @invariant \[[A-Z]+\] ")) == 1
          and not tag_comment_findings(contract("// @invariant [OK] fine\nexport const a = 1"), r"^// @invariant \[[A-Z]+\] "))

    rules = [{"paths": "src/repository/*", "forbid": r"from ['\"]inngest", "rule": "the data layer never imports the event library"}]
    layered = "### New: `src/repository/orders.ts`\n\n" + fence + "ts\nimport { inngest } from 'inngest'\nexport function write(): void\n" + fence + "\n\n" \
        "### New: `src/features/orders.ts`\n\n" + fence + "ts\nimport { inngest } from 'inngest'\nexport function ok(): void\n" + fence + "\n"
    lf = layer_rule_findings(layered, rules, None)
    check("a contract stub that imports across a forbidden layer is flagged, a file outside the rule is not",
          len(lf) == 1 and "src/repository/orders.ts" in lf[0] and "never imports the event library" in lf[0], lf)
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp)
        (wt / "src" / "repository").mkdir(parents=True)
        (wt / "src" / "repository" / "orders.ts").write_text("import x from 'inngest'\n")
        clean = "### New: `src/repository/orders.ts`\n\n" + fence + "ts\nexport function write(): void\n" + fence + "\n"
        lw = layer_rule_findings(clean, rules, wt)
        check("the stub file in the worktree is checked too", len(lw) == 1 and "orders.ts:1" in lw[0], lw)

    # the whole --pre-fanout path, with a profile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        prof_file = root / "profile.json"
        prof_file.write_text(json.dumps({
            "contract_docs": "strip_before_push",
            "contract_lint": {"layer_rules": rules}}))
        old_profile = os.environ.get("ASD_PROFILE")
        os.environ["ASD_PROFILE"] = str(prof_file)
        try:
            dossier = (RECEIPTS_FM + "# T\n\n## Contract\n\n" + bad_topic + "\n" + kept + "\n" + twice + "\n" + table + "\n"
                       + "## Build log\n")
            f = root / "d.md"
            f.write_text(dossier, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                rc = check_contract_lint(f, dossier, root, None)
            out = buf.getvalue()
            check("--pre-fanout refuses the tag, keep-alive, repeat and annotation findings", rc == 1 and all(
                w in out for w in ("allowed shape", "keeps nothing alive", "appears 2 times", "erases the shape")), out)
            clean_doc = RECEIPTS_FM + "# T\n\n## Contract\n\n" + aliased + "\n## Build log\n"
            f.write_text(clean_doc, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc_ok = check_contract_lint(f, clean_doc, root, None)
            check("a clean contract passes", rc_ok == 0)
        finally:
            if old_profile is None:
                os.environ.pop("ASD_PROFILE", None)
            else:
                os.environ["ASD_PROFILE"] = old_profile
    return ok


def selftest_receipts() -> bool:
    """check_receipts: hooks and contract_review live in front matter; a stale SHA is refused."""
    if not shutil.which("git"):
        print("SKIP  git not found; the receipts scenario was not run")
        return True
    body = "## Contract\n\n### src/flush.py\n\n```python\ndef flush(): ...\n```\n"

    def doc(extra: str) -> str:
        return f"---\nid: W-9\nstatus: building\n{extra}---\n\n{body}"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            git_out(root, "init", "-q", "-b", "main")
            git_out(root, "config", "user.email", "selftest@example.invalid")
            git_out(root, "config", "user.name", "selftest")
            (root / "src").mkdir()
            (root / "src" / "flush.py").write_text("def flush(): ...\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "contract")
            first = git_out(root, "rev-parse", "HEAD").strip()
            (root / "src" / "flush.py").write_text("def flush():  # returns the count\n")
            git_out(root, "commit", "-q", "-am", "contract moved")
            second = git_out(root, "rev-parse", "HEAD").strip()
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False

        def run(extra: str) -> int:
            f = root / "dossier.md"
            f.write_text(doc(extra), encoding="utf-8")
            return check_receipts(f, f.read_text(encoding="utf-8"), root, None)

        cases = [
            ("current SHA passes", run(f"hooks: none\ncontract_review: {second}\n") == 0),
            ("stale SHA is refused", run(f"hooks: none\ncontract_review: {first}\n") == 1),
            ("missing hooks is refused", run(f"contract_review: {second}\n") == 1),
            ("missing review is refused", run("hooks: none\n") == 1),
            ("skipped with a reason passes", run("hooks: none\ncontract_review: skipped \u2014 tiny\n") == 0),
            ("skipped without a reason is refused", run("hooks: none\ncontract_review: skipped\n") == 1),
        ]
    ok = True
    for name, passed in cases:
        print(f"{'ok  ' if passed else 'FAIL'}  receipts: {name}")
        ok &= passed
    return ok


def selftest_review_rules() -> bool:
    """The review-cluster rules: each fires on its defect and stays silent on its negative control."""
    def rep_of(fn, *a) -> Report:
        r = Report()
        fn("w", *a, r)
        return r

    sloppy = "```python\nclass Store:\n    def get(self, key: str) -> int | None:\n        \"\"\"Read one item.\"\"\"\n        ...\n```\n"
    sound = sloppy.replace("Read one item.", "Read one item. Returns None when the key is absent.")
    plain = "```python\nclass Store:\n    def size(self) -> int:\n        \"\"\"Count the items.\"\"\"\n        ...\n```\n"
    rust = "```rust\n/// Look the row up.\npub fn find(id: u32) -> Result<Row, Error>;\n```\n"
    rows = [("P1 store", ["src/store.py"]), ("UT tests", ["tests/unit/"])]
    contract = "```python\n# src/store.py - new\nclass Store: ...\n# src/other.py - new\nclass Other: ...\n```\n"
    mention = "```python\n# note: reuses `src/other.py` as is\nclass Store: ...\n```\n"
    crit = "1. It works for `a`. (owner: tests/unit/test_s.py; env: local)\n"
    crit_bad = "1. It works for `a`. (owner: tests/other/test_s.py; env: local)\n"
    # a repo file for the anchor rule: the cited symbol sits on line 3, a decoy sits far away
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "src").mkdir()
        (root / "src" / "a.py").write_text("x = 1\ny = 2\ndef flush_all():\n    pass\n" + "z = 0\n" * 40)
        near = "FACT: the drain is `flush_all` (`src/a.py:3`)."
        far = "FACT: the drain is `flush_all` (`src/a.py:40`)."
        absent = "FACT: nothing named `flush_all` is there (`src/a.py:40`)."
        plain_word = "FACT: the loop is a `drain` (`src/a.py:40`)."
        anchor_cases = [
            ("the symbol on the cited line passes", not anchor_symbol_findings(near, root)),
            ("the symbol far from the cited line is found", len(anchor_symbol_findings(far, root)) == 1),
            ("a sentence about an absence is not checked", not anchor_symbol_findings(absent, root)),
            ("a plain word is not a symbol", not anchor_symbol_findings(plain_word, root)),
        ]
    gtmp = tempfile.TemporaryDirectory()
    guard_root = Path(gtmp.name)
    (guard_root / "src").mkdir()
    for fname in ("store.py", "test_store.py", "other.py"):
        (guard_root / "src" / fname).write_text("x = 1\n")
    cases = anchor_cases + [
        ("a keyed member with no absent case warns", len(rep_of(check_contract_failure_doc, sloppy).warnings) == 1),
        ("a documented absent case is silent", not rep_of(check_contract_failure_doc, sound).warnings),
        ("a member that cannot fail needs nothing", not rep_of(check_contract_failure_doc, plain).warnings),
        ("a Result member with a bare doc warns", len(rep_of(check_contract_failure_doc, rust).warnings) == 1),
        ("a path the contract names and no package owns", len(rep_of(check_contract_covers_paths, contract, "", rows).defects)
         == 1),
        ("owned paths are silent", not rep_of(check_contract_covers_paths, contract.replace("src/other.py", "src/store.py"),
                                              crit, rows).defects),
        ("a path mentioned in a sentence is no ownership demand", not rep_of(check_contract_covers_paths, mention, "",
                                                                         rows).defects),
        ("a backticked owned path counts as owned", not rep_of(check_contract_covers_paths, "```x\n```\n", crit_bad,
                                                             [(n, [f"`{p}`" for p in ps] + ["`tests/other/test_s.py`"])
                                                              for n, ps in rows]).defects),
        ("an owner annotation outside every package", len(rep_of(check_contract_covers_paths, "```x\n```\n", crit_bad,
                                                                    rows).defects) == 1),
        ("a changed file whose sibling test is owned by nobody is a defect",
         len(rep_of(check_package_guards, [("P1 store", ["src/store.py"])], guard_root).defects) == 1),
        ("the sibling test owned by a row is silent",
         not rep_of(check_package_guards, [("P1 store", ["src/store.py"]), ("UT", ["src/test_store.py"])], guard_root).defects),
        ("a file with no sibling test on disk is silent",
         not rep_of(check_package_guards, [("P1 other", ["src/other.py"])], guard_root).defects),
        ("a new file (absent on disk) is silent",
         not rep_of(check_package_guards, [("P1 new", ["src/fresh.py"])], guard_root).defects),
        ("a test file owned alone is not its own subject",
         not rep_of(check_package_guards, [("UT", ["src/test_store.py"])], guard_root).defects),
        ("every rule applies only to a not-yet-done dossier", "done" not in REVIEW_RULE_STATUSES),
    ]
    # end to end: the reference dossier stays clean of the review rules
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "src").mkdir()
        (root / "src" / "flush.py").write_text("a\nb\nc\nd\n")
        dd = root / ".discovery" / "dossiers"
        dd.mkdir(parents=True)
        (dd / "W-014-flush.md").write_text(GOOD_DOSSIER)
        good = validate_dossier(dd / "W-014-flush.md", root)
    cases += [
        ("the reference dossier stays clean of the review rules", not [x for x in good.defects + good.warnings
                                                                        if any(r in x for r in REVIEW_RULE_SEVERITY)]),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    return all(p for _, p in cases)


def selftest_contract_lessons() -> bool:
    """Each row-3 arbitration needs one `Lesson:`-trailed commit to a contract file after the contract commit."""
    if not shutil.which("git"):
        print("SKIP  git not found; the contract-fix scenario was not run")
        return True
    contract = "### src/flush.py\n\n```python\ndef flush(): ...\n```\n"
    one = "ARBITRATION 1 — row 3 (contract ambiguous).\n"
    two = one + "- ARBITRATION: test_flush red — contract ambiguous, row 3\n"
    fm = {"worktree": "", "contract_commit": ""}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            git_out(root, "init", "-q", "-b", "main")
            git_out(root, "config", "user.email", "selftest@example.invalid")
            git_out(root, "config", "user.name", "selftest")
            (root / "src").mkdir()
            (root / "src" / "flush.py").write_text("def flush(): ...\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "contract")
            fm["contract_commit"] = git_out(root, "rev-parse", "HEAD").strip()
            (root / "src" / "flush.py").write_text("def flush():\n    return 0\n")
            git_out(root, "commit", "-q", "-am", "implement flush")
            body = Report()
            check_contract_fix_lessons("w", fm, contract, root, "building", body, "")
            bad = Report()
            check_contract_fix_lessons("w", fm, contract, root, "building", bad, one)
            (root / "src" / "flush.py").write_text("def flush():  # returns the count\n    return 0\n")
            git_out(root, "commit", "-q", "-am", "fix the contract\n\nLesson: name the return meaning")
            good = Report()
            check_contract_fix_lessons("w", fm, contract, root, "building", good, one)
            short = Report()
            check_contract_fix_lessons("w", fm, contract, root, "building", short, two)
            planned = Report()
            check_contract_fix_lessons("w", fm, contract, root, "ready", planned, two)
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False
    cases = [
        ("an implementer body with no row 3 needs no trailer", not body.defects),
        ("a row 3 with no Lesson commit is refused", len(bad.defects) == 1 and "Lesson" in bad.defects[0]),
        ("a Lesson commit covers one row 3", not good.defects),
        ("two row 3s need two Lesson commits", len(short.defects) == 1),
        ("a ready dossier is not checked", not planned.defects),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    return all(p for _, p in cases)


def selftest_settled_sites() -> bool:
    """A settled ambiguity's SITE must be touched by the stub diff after the contract review."""
    if not shutil.which("git"):
        print("SKIP  git not found; the settled-site scenario was not run")
        return True
    log = ("- CONTRACT-REVIEW: partial — flush, drain\n"
           "- AMBIGUITY-SETTLED site=src/flush.py::flush — returns the count (dossier § Approach)\n"
           "- PROVISIONAL-RULING site=src/flush.py::drain, simpler reading, reverse by editing the doc\n")
    fm: dict = {"worktree": "", "contract_review": ""}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            git_out(root, "init", "-q", "-b", "main")
            git_out(root, "config", "user.email", "selftest@example.invalid")
            git_out(root, "config", "user.name", "selftest")
            (root / "src").mkdir()
            src = ("def flush():\n    \"\"\"Drains the queue.\"\"\"\n    ...\n\n\n"
                   "def drain():\n    \"\"\"Empties it.\"\"\"\n    ...\n")
            (root / "src" / "flush.py").write_text(src)
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "contract")
            fm["contract_review"] = git_out(root, "rev-parse", "HEAD").strip()
            none = Report()
            check_settled_sites("w", fm, root, "building", none, log)
            (root / "src" / "flush.py").write_text(src.replace("Drains the queue.", "Drains the queue and returns the count."))
            git_out(root, "commit", "-q", "-am", "settle flush")
            half = Report()
            check_settled_sites("w", fm, root, "building", half, log)
            (root / "src" / "flush.py").write_text(
                src.replace("Drains the queue.", "Drains the queue and returns the count.").replace("Empties it.", "Empties it, oldest first."))
            git_out(root, "commit", "-q", "-am", "settle drain")
            full = Report()
            check_settled_sites("w", fm, root, "building", full, log)
            legacy = Report()
            check_settled_sites("w", fm, root, "building", legacy, "- AMBIGUITY-SETTLED: flush — returns the count\n")
            planned = Report()
            check_settled_sites("w", fm, root, "ready", planned, log)
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False
    cases = [
        ("two settled sites with no stub change are two defects", len(none.defects) == 2),
        ("only the touched site passes, the other is refused", len(half.defects) == 1 and "drain" in half.defects[0]),
        ("both sites touched passes", not full.defects),
        ("a log line with no site= is not checked", not legacy.defects),
        ("a ready dossier is not checked", not planned.defects),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    return all(p for _, p in cases)


def _git_fixture(root: Path) -> None:
    git_out(root, "init", "-q", "-b", "main")
    git_out(root, "config", "user.email", "selftest@example.invalid")
    git_out(root, "config", "user.name", "selftest")


def selftest_settle_flow() -> bool:
    """#722/#723: bare-name sites, plan-time versus build-time settles, a settle commit after the review,
    and `### New:` / `### Changed:` contract headings."""
    if not shutil.which("git"):
        print("SKIP  git not found; the settle-flow scenario was not run")
        return True
    heads = ("### New: `src/flush.py` (stubs)\n\n### Changed: `lib/Rules.cs`\n\n### Definitions\n\n"
             "### `src/plain.py` — prose\n")
    paths_ok = contract_paths(heads) == ["src/flush.py", "lib/Rules.cs", "src/plain.py"]
    src = ("def flush():\n    \"\"\"Drains the queue.\"\"\"\n    ...\n\n\n"
           "def drain():\n    \"\"\"Empties it.\"\"\"\n    ...\n")
    plan_log = ("- AMBIGUITY-SETTLED site=flush.py::flush — plan-time, bare file name\n"
                "- AMBIGUITY-SETTLED site=gone.py::vanish — file redesigned away\n")
    run_log = "- CONTRACT-REVIEW: partial — drain\n- AMBIGUITY-SETTLED site=flush.py::drain — this run\n"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            _git_fixture(root)
            (root / "src").mkdir()
            (root / "src" / "flush.py").write_text(src)
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "base")
            git_out(root, "checkout", "-q", "-b", "work")
            # /plan settles flush and records contract_review at the settle commit
            (root / "src" / "flush.py").write_text(src.replace("Drains the queue.", "Drains the queue, returns the count."))
            git_out(root, "commit", "-q", "-am", "plan settle flush")
            plan_sha = git_out(root, "rev-parse", "HEAD").strip()
            fm = {"worktree": "", "contract_review": plan_sha}
            plan_only = Report()
            check_settled_sites("w", fm, root, "building", plan_only, plan_log)
            both = Report()
            check_settled_sites("w", fm, root, "building", both, plan_log + run_log)
            (root / "src" / "flush.py").write_text(
                src.replace("Drains the queue.", "Drains the queue, returns the count.").replace("Empties it.", "Empties it, oldest first."))
            git_out(root, "commit", "-q", "-am", "settle drain")
            settle_sha = git_out(root, "rev-parse", "HEAD").strip()
            built = Report()
            check_settled_sites("w", fm, root, "building", built, plan_log + run_log)

            # the stale-review check: the reviewer read plan_sha, a doc-only settle commit followed
            dossier = ("---\nid: W-9\nstatus: building\nhooks: none\ncontract_review: %s\n---\n\n"
                       "## Contract\n\n### New: `src/flush.py` (stubs)\n\n```python\ndef flush(): ...\n```\n\n"
                       "## Build log\n\n%s")
            f = root / "dossier.md"

            def receipts(sha: str, log: str) -> tuple[int, str]:
                f.write_text(dossier % (sha, log), encoding="utf-8")
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = check_receipts(f, f.read_text(encoding="utf-8"), root, None)
                return rc, buf.getvalue()

            rc_settle, _ = receipts(plan_sha, run_log)
            rc_nolog, out_nolog = receipts(plan_sha, "- nothing settled\n")
            (root / "src" / "flush.py").write_text(
                (root / "src" / "flush.py").read_text().replace("    ...\n\n\ndef drain", "    return 1\n\n\ndef drain"))
            git_out(root, "commit", "-q", "-am", "implement flush")
            rc_code, out_code = receipts(plan_sha, run_log)
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False
    cases = [
        ("`### New:` / `### Changed:` labels and parentheticals are not part of the path", paths_ok),
        ("a plan-time bare-name site passes over the fork point range, though contract_review..HEAD is empty; a missing file only warns",
         not plan_only.defects and len(plan_only.warnings) == 1),
        ("a build-time settle with no commit after contract_review is refused", len(both.defects) == 1 and "drain" in both.defects[0]),
        ("a build-time settle is passed once its doc comment is edited", not built.defects),
        ("a doc-only settle commit after the reviewed sha is not a stale review", rc_settle == 0),
        ("the same commit with no logged settle is a stale review", rc_nolog == 1 and "stale contract review" in out_nolog),
        ("a code change after the reviewed sha is a stale review", rc_code == 1 and "stale contract review" in out_code),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    return all(p for _, p in cases)


def selftest_contract_facts() -> bool:
    """A contract that writes a value list a second time is refused before the fan-out, and a `FACT-RULED:`
    line answers it."""
    if not shutil.which("git"):
        print("SKIP  git not found; the contract-facts scenario was not run")
        return True
    kinds = '"call_started", "call_ended", "code_sent", "code_failed"'
    dossier = ("---\nid: W-9\nstatus: building\n---\n\n## Contract\n\n### New: `src/events.ts`\n\n"
               "## Work packages\n\n| Package | Owned paths | Depends on |\n|---|---|---|\n| P1 | `src/events.ts` | \u2014 |\n\n## Build log\n\n")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            _git_fixture(root)
            (root / "src").mkdir()
            (root / "src" / "schema.ts").write_text(f"export const eventKinds = [{kinds}] as const;\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "base")
            import branches
            git_out(root, "branch", "-M", branches.base(str(root)))
            git_out(root, "checkout", "-q", "-b", "feat/contract")
            f = root / "dossier.md"

            def run(text: str) -> tuple[int, str]:
                f.write_text(text, encoding="utf-8")
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = check_contract_facts(f, text, root, None)
                return rc, buf.getvalue()

            (root / "src" / "other.ts").write_text(f"export const stackedKinds = [{kinds}] as const;\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "the dossier this one is stacked on")
            (root / "src" / "events.ts").write_text(f"export type EventKind = {kinds.replace(', ', ' | ')};\n"
                                                    "export function record(kind: EventKind): void {\n  throw new Error('not implemented');\n}\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "contract")
            rc_copy, out_copy = run(dossier)
            key = re.search(r"value-set (.+?) at src/", out_copy)
            rc_ruled, out_ruled = run(dossier + f"- FACT-RULED: value-set {key.group(1) if key else 'x'} \u2014 not-a-defect: "
                                      "the union is the public type and the array is the column's, src/schema.ts:1\n")
            (root / "src" / "events.ts").write_text("import { eventKinds } from './schema';\nexport type EventKind = (typeof eventKinds)[number];\n"
                                                    "export function record(kind: EventKind): void {\n  throw new Error('not implemented');\n}\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "contract: one list")
            rc_one, out_one = run(dossier)
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False
    cases = [
        ("a contract that writes a value list a second time is refused before the fan-out",
         rc_copy == 1 and "value-set" in out_copy and "src/events.ts" in out_copy and "FACT-RULED" in out_copy),
        ("a copy in a file of the dossier it is stacked on is not this contract's", out_copy.count("DEFECT") == 1),
        ("a FACT-RULED line of the build log answers it", rc_ruled == 0 and "DEFECT" not in out_ruled),
        ("a contract that derives the type from the one list passes", rc_one == 0 and out_one.startswith("ok ")),
        ("the contract's files are read under its heading, not after the first sentence that mentions it",
         _dossier_contract_paths("## Decisions\n\n| DR-1 | FIX | settled by ## Contract, see below | w | x | y |\n\n### R-STAGES\n\n"
                                 "## Contract\n\n### New: `src/events.ts`\n\n## Build log\n") == ["src/events.ts"]),
        ("the build log starts at its heading, not at the first sentence that mentions it",
         split_build_log("## Approach\n\nThe ## Build log records it.\n\n## Build log\n\n- GATES: none\n")
         == ("## Approach\n\nThe ## Build log records it.\n\n", "\n- GATES: none\n") and split_build_log("## Approach\n") is None),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    if not all(p for _, p in cases):
        print(out_copy, out_ruled, out_one, sep="\n---\n")
    return all(p for _, p in cases)


def selftest_stub_ownership() -> bool:
    """#715/#714: a placeholder body in a file no package owns is refused, naming file and member; an empty
    placeholder constant whose doc names members is warned."""
    if not shutil.which("git"):
        print("SKIP  git not found; the stub-ownership scenario was not run")
        return True
    rs = ("/// Counts rows.\npub fn count() -> usize {\n    unimplemented!()\n}\n\n"
          "/// The check names a run reports: `record` and `replay`.\npub const CONFORMANCE_CHECKS: &[&str] = &[];\n\n"
          "/// How many retries.\npub const RETRIES: usize = 0;\n")
    err = "impl Display for StoreError {\n    fn fmt(&self, f: &mut Formatter) -> Result {\n        todo!()\n    }\n}\n"
    py = "def lookup():\n    raise NotImplementedError\n"
    dossier = ("---\nid: W-9\nstatus: building\nhooks: none\ncontract_review: skipped — selftest\n---\n\n"
               "## Contract\n\n### `src/lib.rs`\n\n### New: `src/error.rs`\n\n### `src/lookup.py`\n\n"
               "## Work packages\n\n| Package | Owned paths | Depends on |\n|---|---|---|\n"
               "| P1 count | `src/lib.rs`, `src/lookup.py` | — |\n\n## Build log\n\n")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            _git_fixture(root)
            (root / "src").mkdir()
            (root / "src" / "lib.rs").write_text(rs)
            (root / "src" / "error.rs").write_text(err)
            (root / "src" / "lookup.py").write_text(py)
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "contract")
            f = root / "dossier.md"

            def run(text: str) -> tuple[int, str]:
                f.write_text(text, encoding="utf-8")
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = check_contract_stub_bodies(f, text, root, None)
                return rc, buf.getvalue()

            rc_bad, out_bad = run(dossier)
            owned = dossier.replace("`src/lookup.py` |", "`src/lookup.py`, `src/error.rs` |")
            rc_ok, out_ok = run(owned)
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False
    stub = "export function {0}(): string {{\n  throw new Error('not implemented: {0}');\n}}\n"
    several = ("---\nid: W-9\nstatus: building\n---\n\n## Contract\n\n### New: `src/lib.ts`\n\n### New: `src/error.ts`\n\n"
               "## Work packages\n\n| Package | Owned paths | Depends on |\n|---|---|---|\n| P1 count | `src/lib.ts` | \u2014 |\n\n"
               "P1 fills `count`.\n\n## Build log\n\n")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            _git_fixture(root)
            (root / "README.md").write_text("base\n")
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "base")
            import branches
            git_out(root, "branch", "-M", branches.base(str(root)))
            git_out(root, "checkout", "-q", "-b", "feat/contract")
            (root / "src").mkdir()
            for name, member, subject in (("other.ts", "stacked", "the dossier this one is stacked on"),
                                          ("error.ts", "fmt", "contract: the error surface"),
                                          ("lib.ts", "count", "contract: the count surface")):
                (root / "src" / name).write_text(stub.format(member))
                git_out(root, "add", "-A")
                git_out(root, "commit", "-q", "-m", subject)
            f = root / "dossier.md"
            f.write_text(several, encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_several = check_contract_stub_bodies(f, several, root, None)
            out_several = buf.getvalue()
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False
    cases = [
        ("a placeholder body in a file no package owns is refused", rc_bad == 1),
        ("the refusal names the file and the member", "src/error.rs" in out_bad and "`fmt`" in out_bad),
        ("a placeholder body in an owned file is not refused, and the package text need not name the member",
         rc_ok == 0 and "DEFECT" not in out_ok),
        ("an empty placeholder const whose doc names members is warned",
         "CONFORMANCE_CHECKS" in out_ok and out_ok.count("WARNING") == 1),
        ("an empty const with no member named in its doc is not warned", "RETRIES" not in out_ok),
        ("a contract written over several commits is read whole: a body of an earlier commit is refused",
         rc_several == 1 and "src/error.ts" in out_several and "`fmt`" in out_several),
        ("a body in a file of the dossier this one is stacked on is another contract's",
         "src/other.ts" not in out_several and "`count`" not in out_several),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    return all(p for _, p in cases)


def selftest_ste_counts() -> bool:
    """The heuristic STE rules print one count line for a section; `ASD_STE_DETAIL=1` prints each sentence.
    R1 and R8 print their own lines in both modes."""
    long = ("The gate reads the whole record of the run and the whole list of the open items and the whole list "
            "of the closed items and then it writes one line.")
    text = long + "\n\nThis is wrong.\n"
    old = os.environ.pop("ASD_STE_DETAIL", None)
    try:
        rep = Report()
        check_ste("W-9 ## Problem", text, rep)
        os.environ["ASD_STE_DETAIL"] = "1"
        detail = Report()
        check_ste("W-9 ## Problem", text, detail)
    finally:
        os.environ.pop("ASD_STE_DETAIL", None)
        if old is not None:
            os.environ["ASD_STE_DETAIL"] = old
    cases = [
        ("the heuristic STE rules print one count line for a section",
         len(rep.warnings) == 1 and "STE heuristics, not blocking:" in rep.warnings[0] and "R2 ×1" in rep.warnings[0]
         and "R3 ×1" in rep.warnings[0]),
        ("a rule that fails the run still prints its own line", any("R8 unanchored pronoun" in d for d in rep.defects)),
        ("ASD_STE_DETAIL=1 prints each sentence and no count line",
         len(detail.warnings) >= 2 and any("R2 sentence has 31 words" in w for w in detail.warnings)
         and not any("STE heuristics" in w for w in detail.warnings)),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    return all(p for _, p in cases)


def selftest_byte_pins() -> bool:
    """#736: a checksum manifest, mirror copy or byte-identity test of a file a package changes is refused
    when no package owns it, at plan time (`validate_dossier`) and before the fan-out."""
    if not shutil.which("git"):
        print("SKIP  git not found; the byte-pin scenario was not run")
        return True
    plan = GOOD_DOSSIER
    flush_row = "| P1 drain lock | src/flush.py | — |"
    if flush_row not in plan:
        print("FAIL  fixture: GOOD_DOSSIER has no P1 row to extend")
        return False
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            _git_fixture(root)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "mirror").mkdir()
            body = "a\nb\nc\nd\n"
            (root / "src" / "flush.py").write_text(body)
            (root / "mirror" / "flush.py").write_text(body)
            (root / "src" / "SHA256SUMS").write_text("0" * 64 + "  flush.py\n")
            (root / "tests" / "test_identity.py").write_text(
                "import filecmp\nassert filecmp.cmp('src/flush.py', 'mirror/flush.py')\n")
            dd = root / ".discovery" / "dossiers"
            dd.mkdir(parents=True)
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "base")
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False
        f = dd / "W-014-flush.md"

        def pre(text: str) -> tuple[int, str]:
            f.write_text(text, encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = check_byte_pins(f, text, root, None)
            return rc, buf.getvalue()

        def plan_defects(text: str) -> list[str]:
            f.write_text(text, encoding="utf-8")
            return [d for d in validate_dossier(f, root).defects if "no package owns that path" in d]

        rc_bad, out_bad = pre(plan)
        owns = plan.replace(flush_row, "| P1 drain lock | src/flush.py, src/SHA256SUMS, mirror/flush.py, tests/test_identity.py | — |")
        rc_ok, out_ok = pre(owns)
        part = plan.replace(flush_row, "| P1 drain lock | src/flush.py, src/SHA256SUMS | — |")
        rc_part, out_part = pre(part)
        cleared = plan.replace("## Build log\n", "## Build log\n\n- PIN-OK: src/SHA256SUMS — the manifest is generated in CI\n"
                               "- PIN-OK: mirror/flush.py — a fixture the test rewrites\n"
                               "- PIN-OK: tests/test_identity.py — compares to a golden, not the file\n", 1)
        rc_clear, _ = pre(cleared)
        log = ("## Build log\n- PAYLOAD-LINT: 5 payloads, 1 defect fixed — P1\n"
               "- SUITE-RUNNER: ci — .github/workflows/ci.yml, on push; push and draft PR: yes\n"
               "- GATES: g.txt — 3 gates; axes: default\n- CENSUS: none — grepped for X\n"
               "- CHECKLIST-IDS: none — no coverage script\n")
        wp = "## Work packages\n\n| Package | Owned paths | Depends on |\n|---|---|---|\n| P1 x | {} | — |\n\n"
        f.write_text(RECEIPTS_FM + wp.format("src/flush.py") + log, encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            fan_bad = check_pre_fanout(f, root)
        f.write_text(RECEIPTS_FM + wp.format("src/flush.py, src/SHA256SUMS, mirror/flush.py, tests/test_identity.py") + log,
                     encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            fan_ok = check_pre_fanout(f, root)
        plan_bad = plan_defects(plan)
        plan_ok = plan_defects(owns)
        building = plan_defects(plan.replace("status: ready", "status: done"))
    cases = [
        ("a changed file with a manifest line, a mirror and an identity test, none owned, is refused", rc_bad == 1),
        ("the refusal names the manifest, the mirror and the test",
         "src/SHA256SUMS" in out_bad and "mirror/flush.py" in out_bad and "tests/test_identity.py" in out_bad),
        ("the refusal says which kind of pin each is",
         "checksum manifest" in out_bad and "same bytes" in out_bad and "byte-identity test" in out_bad),
        ("owning the manifest, the mirror and the test passes", rc_ok == 0 and "DEFECT" not in out_ok),
        ("owning only the manifest still refuses the mirror and the test",
         rc_part == 1 and "src/SHA256SUMS" not in out_part and "mirror/flush.py" in out_part),
        ("PIN-OK lines with a reason clear the pins", rc_clear == 0),
        ("--pre-fanout refuses unowned pins", fan_bad == 1 and "no package owns that path" in buf.getvalue()),
        ("--pre-fanout passes once the pins are owned", fan_ok == 0),
        ("the plan-time check refuses a ready dossier with unowned pins", len(plan_bad) == 3),
        ("the plan-time check passes once every pin has an owner", not plan_ok),
        ("the plan-time check skips a finished dossier", not building),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    return all(p for _, p in cases)


def selftest_blocker_removal() -> bool:
    """A blocker dropped on a branch is a defect unless the build log justifies it."""
    print("\n--- selftest: a blocker never silently leaves blocked_by ---")
    if not shutil.which("git"):
        print("SKIP  git not found; the blocker scenario was not run")
        return True
    dossier = (
        "---\nid: W-0002\nstatus: planned\nblocked_by: {blockers}\n---\n\n"
        "## Problem\n\nx\n\n## Build log\n\n- seeded{extra}\n"
    )
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        d = root / ".discovery" / "dossiers"
        d.mkdir(parents=True)
        path = d / "W-0002-b.md"
        try:
            git_out(root, "init", "-q", "-b", "main")
            git_out(root, "config", "user.email", "selftest@example.invalid")
            git_out(root, "config", "user.name", "selftest")
            path.write_text(dossier.format(blockers="[W-0001]", extra=""))
            git_out(root, "add", "-A")
            git_out(root, "commit", "-q", "-m", "base")
            git_out(root, "checkout", "-q", "-b", "plan/x")
        except RuntimeError as exc:
            print(f"FAIL  fixture: {exc}")
            return False

        def defects(blockers: str, extra: str = "") -> list[str]:
            path.write_text(dossier.format(blockers=blockers, extra=extra))
            rep = Report()
            check_blocker_removals(root, [path], "main", rep)
            return rep.defects

        cases = [
            ("a dropped blocker is refused", bool(defects("[]"))),
            ("the defect names the blocker", any("W-0001" in x for x in defects("[]"))),
            ("a kept blocker passes", not defects("[W-0001]")),
            ("an added blocker passes", not defects("[W-0001, W-0003]")),
            (
                "a legacy log line still justifies a removal",
                not defects("[]", "\n- BLOCKER-REMOVED: W-0001 — the dependency was wrong"),
            ),
            (
                "a legacy log line without a reason is refused",
                bool(defects("[]", "\n- BLOCKER-REMOVED: W-0001 —")),
            ),
        ]
        rec_dir = root / ".discovery" / "blocker-removals"
        rec_dir.mkdir()
        (rec_dir / "W-0002.yaml").write_text('{"removals": [{"blocker": "W-0001", "reason": "wrong"}]}')
        cases.append(("a recorded reason justifies a removal", not defects("[]")))
        (rec_dir / "W-0002.yaml").write_text('{"removals": [{"blocker": "W-0001", "reason": ""}]}')
        cases.append(("a recorded row without a reason does not", bool(defects("[]"))))
        (rec_dir / "W-0002.yaml").unlink()
        (d / "W-0001-a.md").write_text("---\nid: W-0001\nstatus: done\n---\n\n## Build log\n")
        cases.append(("a done blocker leaves without a reason", not defects("[]")))
        (d / "W-0001-a.md").write_text("---\nid: W-0001\nstatus: building\n---\n\n## Build log\n")
        cases.append(("a building blocker does not", bool(defects("[]"))))
        rep = Report()
        check_blocker_removals(root, [path], None, rep)
        cases.append(("no base, no check", not rep.defects))
        # a ticket-key blocker: dropped it is refused; replaced by the id of the dossier that carries the ticket it is not
        (d / "W-0001-a.md").write_text("---\nid: W-0001\nticket: ENG-5\nstatus: building\n---\n\n## Build log\n")
        path.write_text(dossier.format(blockers="[ENG-5]", extra=""))
        git_out(root, "add", "-A")
        git_out(root, "commit", "-q", "-m", "ticket key")
        cases.append(("a dropped ticket-key blocker is refused", bool(defects("[]"))))
        cases.append(("a ticket key replaced by its dossier id passes", not defects("[W-0001]")))
        for name, passed in cases:
            print(f"{'PASS' if passed else 'FAIL'}  {name}")
            ok = ok and passed
    return ok


# --------------------------------------------------------------------------
# pre-fan-out obligations
# --------------------------------------------------------------------------

# The contract review and the hook policy are front matter facts, not log lines: `contract_review:`
# holds the SHA the review read (or `skipped — <reason>`), `hooks:` holds `none` or `<hook> — <policy>`.
# See check_receipts.
# `PAYLOAD-LINT: <N> payloads, <N> defects ...`: every payload was a file and
# went through check_payload.py before the fan-out message. A payload that was
# never a file was never linted.
PAYLOAD_LINT_RE = re.compile(
    r"^\s*[-*]?\s*PAYLOAD-LINT:\s*(\d+)\s+payloads?\b.*?(\d+)\s+defects?\b",
    re.MULTILINE,
)
# `SUITE-RUNNER: ci — <workflow>, <trigger>`, `SUITE-RUNNER: local — <reason>` or
# `SUITE-RUNNER: stub — <policy>; target <stub branch>`:
# which runner produces the orchestrator's suite verdicts (work-on.md Phase 2).
# CI is eligible only when it covers the required integrated suite; partial
# CI can retain its gates while `local` supplies the full verdict. Repository
# policy and required coverage determine the choice, recorded with a reason. Decided before the fan-out because `ci` and `stub` need
# the user's yes for the Phase 6 push and draft PR, and a yes asked after the
# agents have returned stalls the run with a merged tree waiting on a question.
SUITE_RUNNER_RE = re.compile(
    r"^\s*[-*]?\s*SUITE-RUNNER:\s*(ci|local|stub)\b(?P<rest>.*)$", re.MULTILINE
)
# `CENSUS: <path>:<line> — <owner>` or `CENSUS: none — <what was grepped>`: the
# Phase 3 grep for count/list pins a migration, table, counted-file or moved-
# file change shifts (a table-name census, a `(1..=N)` migration count, an
# inventory row count), each given an owner before the fan-out.
CENSUS_RE = re.compile(r"^\s*[-*]?\s*CENSUS:\s*(none|\S.*)$", re.MULTILINE)
# `SHAPE-CHANGE: <old-shape pattern> -> <new shape>` in the dossier (## Contract) marks a contract that changes
# the shape of a string-valued identifier BY RULE (work keys, stored names, labels). The census of such a
# contract is built from a literal search of the old shape, not only from compile errors (compiled-but-stale
# test literals): the build log then carries `CENSUS-LITERAL: <pattern> — <N> hits, <M> rows` (#466).
SHAPE_CHANGE_RE = re.compile(r"^\s*[-*]?\s*SHAPE-CHANGE:\s*(\S.*)$", re.MULTILINE)
CENSUS_LITERAL_RE = re.compile(r"^\s*[-*]?\s*CENSUS-LITERAL:\s*(none\s+[—–-]+\s*\S.*|\S.*\b\d+\s+hits?\b.*)$",
                               re.MULTILINE | re.IGNORECASE)
# `DEFAULT-FLIP: <behaviour>` at the start of a `## Decisions` row's Choice marks a contract that turns an
# always-on behaviour into one a config must turn on (absent = off). Its census searches the outputs the
# behaviour emits, not only the config constructors: `CENSUS-EMITTED: <searched> — <hits and owner | none — ...>` (#676).
DEFAULT_FLIP_RE = re.compile(r"\bDEFAULT-FLIP:\s*(\S[^|\n]*)")
CENSUS_EMITTED_RE = re.compile(r"^\s*[-*]?\s*CENSUS-EMITTED:\s*(none\s+[—–-]+\s*\S.*|\S.*)$", re.MULTILINE)
# `CHECKLIST-IDS: <script> parsed <N>/<N> lines` or `CHECKLIST-IDS: none — no
# coverage script`: the draft PROMISE_CHECKLIST ran through the repo's own
# promise-coverage script, in its own id grammar, before the fan-out.
CHECKLIST_IDS_RE = re.compile(
    r"^\s*[-*]?\s*CHECKLIST-IDS:\s*(none|\S.*)$", re.MULTILINE
)
# A script that parses zero promise lines ("no promise lines found") means
# the checklist ids do not match the script's grammar — a Phase 3 defect to
# fix by re-deriving the ids, never a line to record and move past.
CHECKLIST_IDS_ZERO_RE = re.compile(r"\bparsed\s+0\s*/\s*\d+")

# `GATES: <file> — <N> gates; axes: <...>` or `GATES: none — <reason>`: the
# gate list read once from CI's workflows at Phase 2 (one command per feature
# axis CI compiles, plus its doc and lint gates). The contract commit, the
# first push and every fix round run this same list, never a narrower one.
GATES_RE = re.compile(
    r"^\s*[-*]?\s*GATES:\s*(none\s+—\s+\S.*|\S+\s+—\s+\d+\s+gates?\b.*)$",
    re.MULTILINE,
)
# `DOSSIER-ONLY-TERMS: <term>, <term>`: `### Definitions` terms deliberately
# kept out of the stubs' documentation.
DOSSIER_ONLY_RE = re.compile(r"^\s*[-*]?\s*DOSSIER-ONLY-TERMS:\s*(.+)$", re.MULTILINE)
DEFINITION_TERM_RE = re.compile(r"^\s*(?:[-*]\s*)?\*\*([^*]+?)\*\*", re.MULTILINE)


def definition_terms(contract: str) -> list[str]:
    """The terms `### Definitions` under `## Contract` defines: the leading
    `**term**` of each line in that subsection. Prose defined elsewhere in
    `## Contract` is not extracted; /plan puts definitions in the list."""
    m = re.search(
        r"^### Definitions[ \t]*\n(.*?)(?=^#{2,3} |\Z)", contract, re.M | re.S
    )
    if not m:
        return []
    return [t.strip().rstrip(":.,") for t in DEFINITION_TERM_RE.findall(m.group(1))]


def check_definitions(
    path: Path, text: str, build_log: str, root: Path, worktree: Path | None = None
) -> int:
    """Every `### Definitions` term appears in an owned file that exists (the
    stubs), or is logged `DOSSIER-ONLY-TERMS:`. An owned path that is a
    directory is walked — every file under it is a stub (#169). Owned paths
    resolve against `worktree` when given, else `root`: in local mode the
    dossier is validated from the main checkout while the stubs live only in
    the package worktree X (#157, #161). Returns 1 on a missing term."""
    secs = sections(text)
    terms = definition_terms(secs.get("## Contract", ""))
    if not terms:
        return 0
    skip = {
        t.strip().lower()
        for m in DOSSIER_ONLY_RE.finditer(build_log)
        # an em dash starts the line's reason; only the term list is terms
        for t in m.group(1).split("\u2014")[0].split(",")
    }
    stub_root = worktree if worktree is not None else root
    stub_text = ""
    for _, paths in parse_packages(secs.get("## Work packages", "")):
        for rel in paths:
            target = stub_root / rel.strip("`")
            files = (
                sorted(p for p in target.rglob("*") if p.is_file())
                if target.is_dir()
                else ([target] if target.is_file() else [])
            )
            for f in files:
                stub_text += (
                    f.read_text(encoding="utf-8", errors="replace").lower() + "\n"
                )
    rc = 0
    for term in terms:
        if term.lower() in skip or term.lower() in stub_text:
            continue
        print(
            f"DEFECT  {path.name}: Definitions term {term!r} is in no owned stub "
            f"file. Place it in the documentation of the members that use it, or "
            f"log DOSSIER-ONLY-TERMS: {term}"
        )
        rc = 1
    if not rc:
        print(
            f"ok      {path.name}: {len(terms)} Definitions terms placed or dossier-only"
        )
    return rc


PROSE_ENV_RE = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]*[A-Z0-9]\b")
PROSE_ENV_CUE_RE = re.compile(
    r"\b(env|environment|variables?|vars?|secrets?|reads?|set)\b", re.I
)
PROSE_ROUTE_RE = re.compile(
    r"\b(?:GET|POST|PUT|PATCH|DELETE|mounts?|mounted at|routes?|endpoints?)\s+`?(/[\w.{}:/-]*\w)"
)
PROSE_BIN_RE = re.compile(r"\bbin/([\w.-]+)|`([\w.-]+)`\s+binary\b")


def _command_names() -> set[str]:
    """Slash-command names of this plugin (commands/*.md stems), never routes."""
    base = Path(__file__).resolve().parent.parent
    return {
        f.stem
        for d in ("commands", "primary-agents")
        for f in (base / d).glob("*.md")
    }


def prose_promises(contract: str) -> list[tuple[str, str]]:
    """The (token, sentence) promises in `## Contract` prose, outside fenced
    code blocks and table rows: an ALL_CAPS_UNDERSCORE env var (the sentence
    also has a cue word: env, variable, secret, reads, set), a route after
    GET/POST/PUT/PATCH/DELETE/mount/route/endpoint, or a binary (`bin/x`,
    "the `x` binary"). Plugin command names (/work-on) are never routes."""
    prose = re.sub(r"^```.*?^```[ \t]*$", "", contract, flags=re.M | re.S)
    commands = _command_names()
    found: list[tuple[str, str]] = []
    for line in prose.splitlines():
        if line.lstrip().startswith("|"):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            tokens = []
            if PROSE_ENV_CUE_RE.search(sentence):
                tokens += PROSE_ENV_RE.findall(sentence)
            tokens += [
                r for r in PROSE_ROUTE_RE.findall(sentence) if r.lstrip("/") not in commands
            ]
            tokens += [
                re.sub(r"\.\w+$", "", a or b)
                for a, b in PROSE_BIN_RE.findall(sentence)
            ]
            found += [(t, sentence.strip()) for t in tokens]
    return found


def check_prose_promises(path: Path, text: str) -> int:
    """Every prose promise in `## Contract` names a token that some
    `## Acceptance criteria` item also contains; one with none is a
    pre-fan-out WARNING (#337), never blocking. Prints `PROSE-PROMISES: N, M without a criterion`."""
    secs = sections(text)
    promises = prose_promises(secs.get("## Contract", ""))
    if not promises:
        return 0
    criteria = secs.get("## Acceptance criteria", "")
    seen: set[str] = set()
    missing = []
    for token, sentence in promises:
        if token in seen:
            continue
        seen.add(token)
        if token not in criteria:
            missing.append((token, sentence))
    print(f"PROSE-PROMISES: {len(seen)}, {len(missing)} without a criterion")
    for token, sentence in missing:
        print(
            f"WARNING {path.name}: ## Contract prose promises {token!r} "
            f"({sentence[:80]!r}) but no acceptance criterion names it. "
            f"Add a criterion that names {token!r}, or state why none is needed."
        )
    return 0


def _payload_field(text: str, name: str) -> str:
    """One payload field's whole text: its inline value plus every indented line after it."""
    out: list[str] = []
    grab = False
    for line in text.splitlines():
        if grab:
            if line.strip() and line[:1] not in (" ", "\t"):
                break
            out.append(line)
        elif line.startswith(name + ":"):
            grab = True
            rest = line[len(name) + 1 :].strip()
            if rest and rest != "|":
                out.append(rest)
    return "\n".join(out)


def check_it_slice_carried(path: Path, text: str, root: Path) -> int:
    """#533: every `[IT]` line of `.discovery/checklists/<ID>.md` is carried by the
    PROMISE_CHECKLIST of at least one integration-test-author payload of the wave
    (`<root>/.agent-staging/payloads/`: the files a `kind=integration-test-author`
    manifest line names, plus any payload whose DOSSIER is an `<ID>.excerpt.md`).
    A line no payload carries is a DEFECT: it reaches Phase 5 as a promise with no
    test. Silent when there is no `[IT]` line, no checklist or no payload directory."""
    try:
        fm, _, _ = split_front_matter(text)
    except ValueError:
        fm = {}
    did = str(fm.get("id") or path.stem)
    cl = None
    for base in (path.resolve().parent.parent / "checklists", root / ".discovery" / "checklists"):
        if (base / f"{did}.md").is_file():
            cl = base / f"{did}.md"
            break
    pdir = root / ".agent-staging" / "payloads"
    if cl is None or not pdir.is_dir():
        return 0
    tagged = [
        " ".join(l.split())
        for l in cl.read_text(encoding="utf-8").splitlines()
        if "[IT]" in l and not l.lstrip().startswith("#")
    ]
    if not tagged:
        return 0
    files: set[Path] = set()
    for man in pdir.glob("*.txt"):
        for l in man.read_text(encoding="utf-8").splitlines():
            if l.lstrip().startswith("#"):
                continue
            kind = re.search(r"\bkind=(\S+)", l)
            pay = re.search(r"\bpayload=(\S+)", l)
            if kind and pay and kind.group(1) == "integration-test-author":
                files.add(Path(pay.group(1)))
    for f in pdir.glob("*.md"):
        if re.search(r"\.excerpt\.md", _payload_field(f.read_text(encoding="utf-8"), "DOSSIER")):
            files.add(f)
    carried = " ".join(
        " ".join(_payload_field(f.read_text(encoding="utf-8"), "PROMISE_CHECKLIST").split())
        for f in sorted(files)
        if f.is_file()
    )
    missing = [l for l in tagged if l not in carried]
    if not missing:
        print(f"ok      {path.name}: IT-SLICE {len(tagged)} `[IT]` line(s) carried by an integration-test-author payload")
        return 0
    print(
        f"DEFECT  {path.name}: IT-SLICE {len(missing)} of {len(tagged)} `[IT]` line(s) in "
        f"{cl.name} are carried by no integration-test-author payload "
        f"(first: {missing[0][:80]!r}). Put them in a payload's PROMISE_CHECKLIST "
        f"(compose_payloads.py --kind integration-test-author fills them), or spawn the author "
        f"that owns them; the Phase 5 strength gate finds them without a test otherwise."
    )
    return 1


PRE_FANOUT_LINES = (
    (
        "PAYLOAD-LINT",
        PAYLOAD_LINT_RE,
        "Every payload is written to a file and linted before the fan-out "
        "message; a payload that was never a file was never linted.",
        ("PAYLOAD-LINT: <N> payloads, <N> defects fixed — <agent ids>",),
    ),
    (
        "SUITE-RUNNER",
        SUITE_RUNNER_RE,
        "The suite runner is decided by required coverage at the contract "
        "commit — complete CI, local with a reason, or stub with the "
        "deferral; partial CI keeps its gates.",
        (
            "SUITE-RUNNER: ci — <workflow>, <trigger>; push and draft PR: yes",
            "SUITE-RUNNER: local — <reason>",
            "SUITE-RUNNER: stub — <policy source>; target <stub branch>; "
            "integrated verdict deferred to the /stub run; push and draft PR: yes",
        ),
    ),
    (
        "GATES",
        GATES_RE,
        "The gate list (one command per CI feature axis, plus CI's doc and "
        "lint gates) is read from CI once and run at every commit class.",
        (
            "GATES: <gates file> — <N> gates; axes: <default, ...>",
            "GATES: none — <reason>",
        ),
    ),
    (
        "CENSUS",
        CENSUS_RE,
        "The contract's migration, table, counted-file or moved-file change "
        "shifts a census pin somewhere in the tree; each pin gets an owner "
        "before the fan-out, or the grep that found none is named.",
        (
            "CENSUS: <path>:<line> — <owner package or criterion>",
            "CENSUS: none — <what was grepped>",
        ),
    ),
    (
        "CHECKLIST-IDS",
        CHECKLIST_IDS_RE,
        "The draft PROMISE_CHECKLIST runs through the repo's own promise-"
        "coverage script, in its id grammar, before the fan-out.",
        (
            "CHECKLIST-IDS: <script> parsed <N>/<N> lines",
            "CHECKLIST-IDS: none — no coverage script",
        ),
    ),
)


def front_matter_worktree(text: str, root: Path) -> Path | None:
    """The dossier's `worktree:` front-matter field, resolved against `root`
    (it is written relative to the main checkout, e.g. `../repo-W-014`), or
    None. In local mode the stubs live in that worktree, not in the checkout
    the dossier is validated from."""
    try:
        fm, _, _ = split_front_matter(text)
    except ValueError:
        return None
    value = fm.get("worktree")
    if not isinstance(value, str) or not value.strip():
        return None
    wt = (root / value.strip()).resolve()
    return wt if wt.is_dir() else None


def _dossier_contract_paths(text: str) -> list[str]:
    """The files the `## Contract` section names. The section is the one under the heading: a sentence that
    mentions `## Contract` earlier in the dossier is not where the contract starts."""
    return contract_paths(sections(text).get("## Contract", ""))


def split_build_log(text: str) -> tuple[str, str] | None:
    """(the dossier before its `## Build log` heading, the log under it); None with no such heading. The
    heading is the last line that starts with it: a sentence that mentions `## Build log` is not the heading."""
    found = list(re.finditer(r"(?m)^## Build log\b[^\n]*\n?", text))
    return (text[:found[-1].start()], text[found[-1].end():]) if found else None


def contract_commit_sha(cwd: Path, fm: dict, paths: list[str]) -> str:
    """The contract commit: the last commit that touches a contract file, else the `contract_commit:`
    front matter field. '' when neither resolves."""
    current = ""
    if paths:
        try:
            current = git_out(cwd, "log", "-1", "--format=%H", "--", *paths).strip()
        except RuntimeError:
            current = ""
    if not current and str(fm.get("contract_commit") or "").strip():
        try:
            current = git_out(cwd, "rev-parse", "--verify", "--quiet", f"{fm['contract_commit']}^{{commit}}").strip()
        except RuntimeError:
            current = ""
    return current


COMMENT_LINE_RE = re.compile(r"^\s*(?:///?|//!|#(?![\[!])|--|/\*+|\*+/?(?:\s|$)|<!--)")


def doc_line_numbers(path: str, source: str) -> set[int]:
    """1-based numbers of the lines of `source` that are documentation: comment lines, blank lines, and for
    Python the lines of a module, class or function docstring."""
    out = {n for n, ln in enumerate(source.splitlines(), 1) if not ln.strip() or COMMENT_LINE_RE.match(ln)}
    if path.endswith(".py"):
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return out
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                first = node.body[0]
                if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)):
                    out.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return out


HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)


def settle_only_since(cwd: Path, reviewed: str, current: str, paths: list[str], log: str) -> bool:
    """True when the contract moved after the review only by settling logged ambiguities: the log holds an
    `AMBIGUITY-SETTLED` / `PROVISIONAL-RULING` line with `site=`, `reviewed` is an ancestor of `current`, and
    every changed line of the contract files between them is documentation (a comment line, a blank line or a
    docstring line). A settle is one doc-comment edit with no second review round (Phase 3), so its commit
    does not make the review stale (#722)."""
    if not paths or not SETTLED_SITE_RE.search(log):
        return False
    try:
        git_out(cwd, "merge-base", "--is-ancestor", reviewed, current)
        diff = git_out(cwd, "diff", "-U0", reviewed, current, "--", *paths)
    except RuntimeError:
        return False
    for chunk in re.split(r"^diff --git ", diff, flags=re.M)[1:]:
        m = re.search(r"^\+\+\+ b/(.+)$", chunk, re.M) or re.search(r"^--- a/(.+)$", chunk, re.M)
        if not m or "Binary files" in chunk:
            return False
        fpath = m.group(1).strip()
        try:
            old_doc = doc_line_numbers(fpath, git_out(cwd, "show", f"{reviewed}:{fpath}"))
            new_doc = doc_line_numbers(fpath, git_out(cwd, "show", f"{current}:{fpath}"))
        except RuntimeError:
            return False  # the file was added or removed: code moved, not a settle
        for h in HUNK_RE.finditer(chunk):
            old_n, old_c = int(h.group(1)), int(h.group(2) if h.group(2) is not None else 1)
            new_n, new_c = int(h.group(3)), int(h.group(4) if h.group(4) is not None else 1)
            if any(i not in old_doc for i in range(old_n, old_n + old_c)):
                return False
            if any(i not in new_doc for i in range(new_n, new_n + new_c)):
                return False
    return True


def check_receipts(path: Path, text: str, root: Path, worktree: Path | None) -> int:
    """The pre-fan-out facts that live in front matter:

    * ``hooks: none | <hook> — <policy>`` — the hook policy, decided at the contract commit.
    * ``contract_review: <sha> | skipped — <reason>`` — the contract commit the review read. A SHA
      that is not the current contract commit (the last commit touching a contract file) is a stale
      review: the contract moved after it was read. ``skipped`` stays allowed with its reason.

    Write them with ``dossier_edit.py set DOSSIER hooks=... contract_review=<sha>``. Returns 0 or 1."""
    try:
        fm, _, _ = split_front_matter(text)
    except ValueError:
        fm = {}
    rc = 0
    if not str(fm.get("hooks") or "").strip():
        print(f"DEFECT  {path.name}: no `hooks:` front matter field. The hook policy is decided at the "
              f"contract commit, never at an implementer's commit step. Record `hooks: none` or "
              f"`hooks: <hook> — <policy>` (dossier_edit.py set).")
        rc = 1
    else:
        print(f"ok      {path.name}: hooks recorded ({fm['hooks']})")
    review = str(fm.get("contract_review") or "").strip()
    if not review:
        print(f"DEFECT  {path.name}: no `contract_review:` front matter field. The contract review runs on "
              f"every build and has no size gate. Record the contract commit SHA it read, or "
              f"`contract_review: skipped — <reason>` (dossier_edit.py set).")
        return 1
    if review.startswith("skipped"):
        if not re.match(r"skipped\s*[—–-]+\s*\S", review):
            print(f"DEFECT  {path.name}: `contract_review: skipped` names no reason; write "
                  f"`skipped — <reason>`.")
            return 1
        print(f"ok      {path.name}: contract review skipped ({review})")
        return rc
    cwd = worktree or root
    try:
        reviewed = git_out(cwd, "rev-parse", "--verify", "--quiet", f"{review}^{{commit}}").strip()
    except RuntimeError:
        print(f"DEFECT  {path.name}: contract_review {review!r} is not a commit in {cwd}.")
        return 1
    paths = _dossier_contract_paths(text)
    current = contract_commit_sha(cwd, fm, paths)
    if not current:
        print(f"DEFECT  {path.name}: cannot tell which commit is the contract commit (no contract file has "
              f"a commit in {cwd}, and no `contract_commit:` field); commit the contract first.")
        return 1
    if reviewed != current and settle_only_since(cwd, reviewed, current, paths, text.partition("## Build log")[2]):
        print(f"ok      {path.name}: contract review read {reviewed[:8]}; the commits to {current[:8]} only "
              f"settle logged sites in doc comments")
        return rc
    if reviewed != current:
        print(f"DEFECT  {path.name}: stale contract review: it read {reviewed[:8]} but the contract commit "
              f"is {current[:8]}. The contract changed after the review; run the review again and "
              f"record the new SHA.")
        return 1
    print(f"ok      {path.name}: contract review read the current contract commit ({reviewed[:8]})")
    return rc


# --------------------------------------------------------------------------
# contract stub bodies and constants (#715, #714)
# --------------------------------------------------------------------------

STUB_CODE_EXTS = (".rs", ".py", ".cs", ".ts", ".tsx", ".js", ".jsx", ".go", ".java", ".kt")
# The placeholder kinds of the repo's languages; `<root>/.agentic/stubs.json` adds the repo's own.
PLACEHOLDER_PATTERNS = [
    r"\bunimplemented!\s*[(\[{]", r"\btodo!\s*[(\[{]", r"\bNotImplementedError\b", r"\bNotImplementedException\b",
    r"\bNotSupportedException\b", r"\bthrow\s+new\s+Error\s*\(\s*[\"'`]not implemented",
]
MEMBER_DEF_RE = re.compile(r"\b(?:def|fn|func|function)\s+([A-Za-z_]\w*)")
MEMBER_CALL_RE = re.compile(r"\b([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\(")
NOT_MEMBERS = {"if", "for", "while", "switch", "match", "return", "new", "throw", "catch", "using", "lock",
               "unimplemented", "todo", "NotImplementedError", "NotImplementedException", "Error", "assert"}


def placeholder_regex(root: Path) -> re.Pattern:
    """The placeholder bodies a stub can hold: the built-in kinds plus each `placeholder` of the repo's
    `.agentic/stubs.json` (text before `{name}`, escaped)."""
    pats = list(PLACEHOLDER_PATTERNS)
    try:
        data = json.loads((root / ".agentic" / "stubs.json").read_text(encoding="utf-8"))
        for prof in data.values() if isinstance(data, dict) else []:
            ph = str(prof.get("placeholder", "")).split("{name}")[0].strip() if isinstance(prof, dict) else ""
            if len(ph) >= 5:
                pats.append(re.escape(ph))
    except (OSError, ValueError):
        pass
    return re.compile("|".join(pats))


def _stub_member_at(lines: list[str], idx: int) -> tuple[str, int]:
    """(member, its line index) of the body that holds line `idx` (0-based): the nearest signature above it."""
    for i in range(idx, max(idx - 40, -1), -1):
        ln = lines[i]
        if ln.lstrip().startswith(("//", "#", "*", "/*")):
            continue
        m = MEMBER_DEF_RE.search(ln)
        if m:
            return m.group(1), i
        for c in MEMBER_CALL_RE.finditer(ln):
            if c.group(1) not in NOT_MEMBERS:
                return c.group(1), i
    return "?", idx


def _stub_member(lines: list[str], idx: int) -> str:
    """The member whose body holds line `idx` (0-based): the nearest signature above it."""
    return _stub_member_at(lines, idx)[0]


def diff_added_lines(diff: str) -> dict[str, list[int]]:
    """{path: new line numbers added} of one `-U0` diff, code files only."""
    out: dict[str, list[int]] = {}
    for chunk in re.split(r"^diff --git ", diff, flags=re.M)[1:]:
        m = re.search(r"^\+\+\+ b/(.+)$", chunk, re.M)
        if not m or not m.group(1).endswith(STUB_CODE_EXTS):
            continue
        nums: list[int] = []
        for h in HUNK_RE.finditer(chunk):
            start, count = int(h.group(3)), int(h.group(4) if h.group(4) is not None else 1)
            nums += list(range(start, start + count))
        if nums:
            out[m.group(1).strip()] = nums
    return out


def commit_added_lines(cwd: Path, sha: str) -> dict[str, list[int]]:
    """{path: new line numbers added} of one commit (`git show -U0`), code files only."""
    return diff_added_lines(git_out(cwd, "show", "--format=", "-U0", sha))


def contract_base(cwd: Path, root: Path, sha: str) -> tuple[str, str]:
    """(where the branch of the contract commit `sha` left the repository's base branch, that branch's name):
    the merge base of `origin/<base>`, else of the local `<base>`, with `sha`. The first is '' when neither
    resolves."""
    import branches
    name = branches.base(str(root))
    for ref in ("origin/" + name, name):
        got = subprocess.run(["git", "-C", str(cwd), "merge-base", ref, sha], capture_output=True, text=True)
        if got.returncode == 0 and got.stdout.strip():
            return got.stdout.strip(), name
    return "", name


def contract_added_lines(cwd: Path, root: Path, sha: str, paths: list[str]) -> dict[str, list[int]]:
    """{path: new line numbers} of the contract at the commit `sha`: the lines that `sha` adds, plus the lines
    that the branch adds to the files `## Contract` names (`paths`) between the repository's base branch and
    `sha`. A contract written over several commits is read whole. The branch can hold the lines of a stub or
    of a dossier it is stacked on: those files are another contract's, so only `paths` count there. With no
    base branch to measure from, the lines of `sha` alone."""
    added = commit_added_lines(cwd, sha)
    try:
        base = contract_base(cwd, root, sha)[0]
    except Exception:  # a profile that does not load is the profile check's finding; this one reads the commit
        base = ""
    if base and base != sha and paths:
        for fpath, nums in diff_added_lines(git_out(cwd, "diff", "-U0", base, sha, "--", *paths)).items():
            added[fpath] = sorted(set(added.get(fpath, [])) | set(nums))
    return added


def stub_bodies(cwd: Path, root: Path, sha: str, added: dict[str, list[int]]) -> list[tuple[str, str]]:
    """(file, member) of each placeholder body among the `added` lines of the contract, read at the commit
    `sha`. Listed once each."""
    pat = placeholder_regex(root)
    found: list[tuple[str, str]] = []
    for fpath, nums in added.items():
        try:
            lines = git_out(cwd, "show", f"{sha}:{fpath}").splitlines()
        except RuntimeError:
            continue
        for n in nums:
            if 0 < n <= len(lines) and pat.search(lines[n - 1]):
                item = (fpath, _stub_member(lines, n - 1))
                if item not in found:
                    found.append(item)
    return found


def unowned_stub_bodies(cwd: Path, root: Path, sha: str, rows: list[tuple[str, list[str]]],
                        added: dict[str, list[int]]) -> list[tuple[str, str]]:
    """(file, member) of each placeholder body the contract writes (its `added` lines, read at `sha`) in a
    file no work package owns (#715). Each member is listed once."""
    owned = [p for _, ps in rows for p in ps]
    found: list[tuple[str, str]] = []
    for fpath, member in stub_bodies(cwd, root, sha, added):
        if not _path_owned(fpath, owned) and (fpath, member) not in found:
            found.append((fpath, member))
    return found


EMPTY_VALUE = (r"(?:&\s*\[\s*\]|\[\s*\]|\{\s*\}|\(\s*\)|\"\"|''|0|None|null|vec!\s*\[\s*\]|String::new\(\)|"
               r"new\s+[\w<>]+\s*\[\s*0\s*\]|Array\.Empty<[\w<>]+>\(\)|new\s*\[\s*\]\s*\{\s*\})")
EMPTY_CONST_RES = [
    re.compile(rf"\b(?:const|static)\b[^=;\n]*?\b([A-Za-z_]\w*)\s*(?::[^=;\n]+)?=\s*{EMPTY_VALUE}\s*;?\s*$"),
    re.compile(rf"^([A-Z][A-Z0-9_]+)\s*(?::[^=\n]+)?=\s*{EMPTY_VALUE}\s*$"),
]
DOC_NAMES_MEMBERS_RE = re.compile(r"`[^`\n]+`|\"[^\"\n]+\"")


def empty_placeholder_consts(cwd: Path, sha: str, added: dict[str, list[int]]) -> list[tuple[str, str]]:
    """(file, const) of each constant the contract adds (its `added` lines, read at `sha`) with an empty
    placeholder value while its doc comment names members (a backticked or quoted name): the promise is in
    the doc, the value is not (#714)."""
    found: list[tuple[str, str]] = []
    for fpath, nums in added.items():
        try:
            lines = git_out(cwd, "show", f"{sha}:{fpath}").splitlines()
        except RuntimeError:
            continue
        for n in nums:
            if not 0 < n <= len(lines):
                continue
            m = next((r.search(lines[n - 1]) for r in EMPTY_CONST_RES if r.search(lines[n - 1])), None)
            if not m:
                continue
            doc: list[str] = []
            i = n - 2
            while i >= 0 and (COMMENT_LINE_RE.match(lines[i]) or lines[i].lstrip().startswith(("@", "[", "#["))):
                doc.append(lines[i])
                i -= 1
            if DOC_NAMES_MEMBERS_RE.search("\n".join(doc)):
                found.append((fpath, m.group(1)))
    return found


def check_contract_stub_bodies(path: Path, text: str, root: Path, worktree: Path | None) -> int:
    """Two checks over the lines the contract adds, before the fan-out:

    * every placeholder body (`unimplemented!`, `todo!`, `NotImplementedError`, `throw new Error('not
      implemented')`, the repo's placeholder) sits in a file some work package owns; a body in a file no
      package owns is a DEFECT naming file and member, since no implementer will fill it (#715). The check
      reads the whole contract (`contract_added_lines`: every commit of it), because no return check sees a
      file that no package owns. A body in an owned file needs no line in the package text:
      `verify_return.py` counts the bodies an owner leaves (`STUBS_LEFT`);
    * a contract constant added with an empty placeholder value whose doc comment names members is a WARNING:
      a constant described by content is written at its final value (#714).

    Silent without git, without contract files, or when the contract commit cannot be told. Returns 0 or 1."""
    try:
        fm, _, _ = split_front_matter(text)
    except ValueError:
        fm = {}
    cwd = worktree or root
    paths = _dossier_contract_paths(text)
    if not paths or not cwd.is_dir():
        return 0
    sha = contract_commit_sha(cwd, fm, paths)
    rows = parse_packages(sections(text).get("## Work packages", ""))
    if not sha or not rows:
        return 0
    rc = 0
    try:
        added = contract_added_lines(cwd, root, sha, paths)
        for fpath, member in unowned_stub_bodies(cwd, root, sha, rows, added):
            print(f"DEFECT  {path.name}: the contract commit {sha[:8]} writes a placeholder body for `{member}` in "
                  f"{fpath}, a file no work package owns. Add the file to a package's owned paths, or remove "
                  f"the stub.")
            rc = 1
        for fpath, const in empty_placeholder_consts(cwd, sha, added):
            print(f"WARNING {path.name}: contract constant `{const}` in {fpath} holds an empty placeholder, but its "
                  f"doc comment names members. Write it at its final value in the contract commit, and test its "
                  f"binding, not its literal.")
    except RuntimeError:
        return rc
    if not rc:
        print(f"ok      {path.name}: every contract stub body sits in an owned file")
    return rc


PIN_OK_RE = re.compile(r"^\s*[-*]?\s*PIN-OK:\s*(\S+)\s*[—-]\s*\S", re.M)
MAX_PIN_FILES = 200


def byte_pin_findings(text: str, root: Path) -> list[tuple[str, str, str]]:
    """(changed file, kind, pin location) of each byte-identity pin of a file the dossier's packages change
    that no package owns (#736). The scan is `plan_flow.scan_byte_pins`, the same one `plan_flow.py pins`
    prints. The changed files are the tracked files under the owned paths and the contract's files; a
    `PIN-OK: <pin path> — <reason>` line in the build log clears one pin judged a false positive."""
    import plan_flow  # noqa: E402  (a sibling script; the scan lives there)

    secs = sections(text)
    rows = parse_packages(secs.get("## Work packages", ""))
    owned = [p for _, ps in rows for p in ps]
    if not owned or not root.is_dir():
        return []
    git_out(root, "rev-parse", "--is-inside-work-tree")  # raises outside a work tree: the scan reads tracked files
    files = plan_flow.tracked_files(str(root))
    changed = [f for f in files if _path_owned(f, owned)]
    for c in _dossier_contract_paths(text):
        if c in files and c not in changed:
            changed.append(c)
    cleared = set(PIN_OK_RE.findall(secs.get("## Build log", "")))
    found: list[tuple[str, str, str]] = []
    for f in changed[:MAX_PIN_FILES]:
        for kind, where, _ in plan_flow.scan_byte_pins(str(root), f, files):
            pin = where.split(":")[0]
            if _path_owned(pin, owned) or pin in cleared or (f, kind, where) in found:
                continue
            found.append((f, kind, where))
    return found


def byte_pin_message(name: str, f: str, kind: str, where: str) -> str:
    what = {"checksum": "a checksum manifest lists it", "mirror": "a tracked copy holds the same bytes",
            "identity-test": "a byte-identity test names it"}.get(kind, kind)
    return (f"{name}: a work package changes `{f}`, {what} at `{where}`, and no package owns that path. A stale "
            f"copy or hash fails CI after the merge. Add `{where.split(':')[0]}` to the package that edits `{f}` "
            f"(and say in the contract that it changes), or log `PIN-OK: {where.split(':')[0]} — <why it stays valid>`.")


def check_byte_pins(path: Path, text: str, root: Path, worktree: Path | None) -> int:
    """A DEFECT for each checksum manifest, mirror copy or byte-identity test of a file a package changes
    when no package owns the pin (#736). A defect, not a warning: the dossier claims to edit the file, so the
    manifest line, copy or test is stale the moment the edit lands. Silent without git or a tree."""
    try:
        found = byte_pin_findings(text, worktree or root)
    except (OSError, RuntimeError):
        return 0
    for f, kind, where in found:
        print(f"DEFECT  {byte_pin_message(path.name, f, kind, where)}")
    if not found:
        print(f"ok      {path.name}: every byte-identity pin of a changed file has an owner")
    return 1 if found else 0


CONTRACT_FACTS = ("rf_value_sets", "rf_suppressions")  # what a contract can hold before any body exists


def check_contract_facts(path: Path, text: str, root: Path, worktree: Path | None) -> int:
    """The measured facts of the contract, before the fan-out (`fact_gate.py`): a value list that a contract
    file writes and another place already holds, and a rule that a contract file switches off. Every package
    builds on the contract, so a copy made here is in all of them. An item is answered as at the PR gate: the
    contract changes, or the build log carries its `FACT-RULED:` line.

    Measures what the branch holds beyond the repository's base branch, up to the contract commit, and keeps
    the items in the files that `## Contract` names. The branch can hold the lines of a stub or of a dossier
    it is stacked on: those files are another contract's. Silent without git or when the contract commit
    cannot be told. Returns 0 or 1."""
    try:
        fm, _, _ = split_front_matter(text)
    except ValueError:
        fm = {}
    cwd = worktree or root
    paths = _dossier_contract_paths(text)
    if not paths or not cwd.is_dir():
        return 0
    sha = contract_commit_sha(cwd, fm, paths)
    if not sha:
        return 0
    try:
        import fact_gate
        base, name = contract_base(cwd, root, sha)
        if not base:
            print(f"ok      {path.name}: the facts of the contract at {sha[:8]} were not measured (no `origin/{name}` or `{name}` to measure from)")
            return 0
        if base == sha:
            return 0
        res = fact_gate.judge(str(cwd), base, sha, text, producers=CONTRACT_FACTS)
    except Exception as err:  # a tree the producers cannot read must not stop the fan-out: Phase 7 measures again
        print(f"ok      {path.name}: the facts of the contract at {sha[:8]} were not measured ({type(err).__name__}: {err})")
        return 0
    held = [i for i in res["items"] if i["state"] == "open" and i["kind"] in ("value-set", "suppression")
            and _path_owned(re.sub(r":\d+(?:-\d+)?$", "", i["where"]), paths)]
    for i in held:
        print(f"DEFECT  {path.name}: the contract at {sha[:8]} writes a measured fact: {i['kind']} {i['key']} at "
              f"{i['where']} ({i['text'][:160]}).\n"
              f"        {fact_gate.fix_of(i)[1].rstrip('.')}. Every package builds on the contract, so fix it before the "
              f"fan-out, or log `FACT-RULED: {i['kind']} {i['key']} \u2014 <tag>: <reason>` (`fact_gate.py` lists the tags).")
    if not held:
        print(f"ok      {path.name}: the contract at {sha[:8]} copies no value list and switches off no rule")
    return 1 if held else 0


def check_pre_fanout(
    path: Path, root: Path | None = None, worktree: Path | None = None
) -> int:
    """Check the obligations that must hold before /work-on Phase 4 fans out.

    Two facts in front matter (``hooks:`` and ``contract_review:``, see
    ``check_receipts``) and five lines in ``## Build log``, each recording a
    decision the orchestrator otherwise makes silently — or forgets, which
    reads the same:

    * ``PAYLOAD-LINT: <N> payloads, <N> defects ...`` — every payload went
      through ``check_payload.py`` as a file.
    * ``SUITE-RUNNER: ci — ... | local — <reason> | stub — <policy>; target
      <stub branch>`` — which runner produces the
      suite verdicts from Phase 6 on, decided once at the contract commit.
    * ``GATES: <file> — <N> gates; axes: ... | none — <reason>`` — the CI
      gate list, run at every commit class.
    * ``CENSUS: <path>:<line> — <owner> | none — <what was grepped>`` — every
      count or list pin the contract shifts has an owner before the fan-out.
    * ``CHECKLIST-IDS: <script> parsed <N>/<N> lines | none — no coverage
      script`` — the draft checklist parses in the repo's own promise-line
      grammar; a ``parsed 0/`` line is refused, not recorded.

    Also refuses a checksum manifest, mirror copy or byte-identity test of a
    file a package changes when no package owns it (``check_byte_pins``, #736).

    Also refuses a contract that copies a value list or switches a rule off
    with no ``FACT-RULED:`` line (``check_contract_facts``).

    Also refuses a ``## Contract`` prose promise (env var, route, binary) that
    no ``## Acceptance criteria`` item names (a WARNING, ``PROSE-PROMISES:``), and a ``### Definitions`` term (under ``## Contract``) found in no
    owned stub file and not listed in ``DOSSIER-ONLY-TERMS:``.

    Returns 0 when every obligation is recorded, 1 otherwise.
    """
    text = path.read_text(encoding="utf-8")
    if root is None:
        root = path.resolve().parents[2]
    worktree = worktree or front_matter_worktree(text, root)
    body = split_build_log(text)
    if body is None:
        print(f"DEFECT  {path.name}: no '## Build log' section to check")
        return 1

    rc = 0
    for token, pattern, why, shapes in PRE_FANOUT_LINES:
        match = pattern.search(body[1])
        if not match:
            shape_lines = "\n".join(f"          {s}" for s in shapes)
            print(
                f"DEFECT  {path.name}: no {token}: line in ## Build log.\n"
                f"        {why}\n"
                f"        Record one of:\n{shape_lines}"
            )
            rc = 1
            continue
        print(f"ok      {path.name}: {token} recorded ({match.group(1)})")

    shape = SHAPE_CHANGE_RE.search(body[0])
    if shape and not CENSUS_LITERAL_RE.search(body[1]):
        print(
            f"DEFECT  {path.name}: the contract changes an identifier shape by rule "
            f"(SHAPE-CHANGE: {shape.group(1)[:80]}) but the build log has no CENSUS-LITERAL: line. "
            "The census must include every file holding a literal of the old shape (a pattern search), "
            "not only the files a build error names. Record one of:\n"
            "          CENSUS-LITERAL: <old-shape pattern> — <N> hits, <M> census rows\n"
            "          CENSUS-LITERAL: none — <pattern searched, zero hits>"
        )
        rc = 1
    elif shape:
        print(f"ok      {path.name}: CENSUS-LITERAL recorded for the by-rule shape change")

    flip = DEFAULT_FLIP_RE.search(sections(text).get("## Decisions", ""))
    if flip and not CENSUS_EMITTED_RE.search(body[1]):
        print(
            f"DEFECT  {path.name}: ## Decisions holds a default flip (DEFAULT-FLIP: {flip.group(1)[:80]}) but the "
            "build log has no CENSUS-EMITTED: line. Search the tree for the codes or messages the behaviour "
            "emits and for every expected-defaults dump, then record one of:\n"
            "          CENSUS-EMITTED: <codes, messages, defaults dumps searched> — <hits and owner>\n"
            "          CENSUS-EMITTED: none — <what was searched, zero hits>"
        )
        rc = 1
    elif flip:
        print(f"ok      {path.name}: CENSUS-EMITTED recorded for the default flip")

    rc |= check_receipts(path, text, root, worktree)
    rc |= check_definitions(path, text, body[1], root, worktree)
    rc |= check_contract_stub_bodies(path, text, root, worktree)
    rc |= check_contract_facts(path, text, root, worktree)
    rc |= check_byte_pins(path, text, root, worktree)
    rc |= check_prose_promises(path, text)
    rc |= check_it_slice_carried(path, text, root)
    rc |= check_contract_lint(path, text, root, worktree)

    checklist_ids = CHECKLIST_IDS_RE.search(body[1])
    if checklist_ids and CHECKLIST_IDS_ZERO_RE.search(checklist_ids.group(1)):
        print(
            f"DEFECT  {path.name}: CHECKLIST-IDS reports 'parsed 0/...' — the "
            f"checklist ids don't match the coverage script's promise-line "
            f"grammar. This is a Phase 3 defect: read the script's regex and "
            f"re-derive the ids in it, never a Phase 5 manual-diff fallback."
        )
        rc = 1

    try:
        fm_vr, _, _ = split_front_matter(text)
    except ValueError:
        fm_vr = {}
    for problem in visual_review_problems(fm_vr, body[1], root, worktree):
        print(f"DEFECT  {path.name}: {problem}")
        rc = 1
    return rc


RECEIPTS_FM = (
    "---\nid: W-9\nstatus: building\nhooks: none\n"
    "contract_review: skipped — two-member contract, reviewed by hand\n---\n\n"
)


def selftest_pre_fanout_local() -> bool:
    """#157/#161/#169/#165: directory owned paths walked, stubs resolved in
    the live worktree (flag and front matter), the em-dash reason, RULES.md."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        full = (
            "## Build log\n"
            "- PAYLOAD-LINT: 5 payloads, 1 defect fixed — P1 P2 UT-A UT-B IT\n"
            "- SUITE-RUNNER: local — no CI in this repository\n"
            "- GATES: none — no CI workflow builds anything\n"
            "- CENSUS: none — grepped for table censuses and migration counts\n"
            "- CHECKLIST-IDS: none — no coverage script\n"
        )
        dossier = (
            "## Contract\n\n### Definitions\n\n"
            "- **window start** — the first instant a flush covers.\n"
            "- **track rows** — the rows of one track, oldest first.\n\n"
            "```python\ndef flush(): ...\n```\n\n"
            "## Work packages\n\n| Package | Owned paths |\n|---|---|\n"
            "| P1 | src/flush.py |\n\n"
        )
        ok = True
        # #169: a package that owns a directory has every file under it walked.
        (root / "Engine").mkdir()
        (root / "Engine" / "PlanValidator.cs").write_text(
            "/// <summary>The plan window is the first instant a plan covers.</summary>\n",
            encoding="utf-8",
        )
        dir_dossier = dossier.replace(
            "| P1 | src/flush.py |", "| P1 | Engine/ |"
        ).replace(
            "### Definitions\n\n"
            "- **window start** — the first instant a flush covers.\n"
            "- **track rows** — the rows of one track, oldest first.\n\n",
            "### Definitions\n\n"
            "- **plan window** — the first instant a plan covers.\n"
            "- **track rows** — the rows of one track, oldest first.\n\n",
        )
        (root / "def-dir.md").write_text(RECEIPTS_FM + dir_dossier + full, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as dirbuf:
            dir_rc = check_pre_fanout(root / "def-dir.md", root)
        ok &= (
            dir_rc == 1
            and "'track rows'" in dirbuf.getvalue()
            and "'plan window'" not in dirbuf.getvalue()
        )

        # #157/#161: local mode — the dossier is validated from the main
        # checkout, the stubs live only in the worktree X.
        x = Path(tmp) / "X-stubs"
        (x / "src").mkdir(parents=True)
        (x / "src" / "flush.py").write_text(
            '"""Flush.\n\nThe window start and the track rows are documented here."""\n',
            encoding="utf-8",
        )
        (root / "src").mkdir(exist_ok=True)
        (root / "src" / "flush.py").write_text(
            '"""Flush — the stubs are not here in local mode."""\n', encoding="utf-8"
        )
        (root / "def-wt.md").write_text(RECEIPTS_FM + dossier + full, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as wbuf:
            wt_rc = check_pre_fanout(root / "def-wt.md", root, x)
        ok &= wt_rc == 0 and "is in no owned stub file" not in wbuf.getvalue()
        # the front-matter `worktree:` field resolves the same way when the flag is absent
        (root / "def-fmwt.md").write_text(
            RECEIPTS_FM.replace("---\nid:", "---\nworktree: X-stubs\nid:", 1) + dossier + full, encoding="utf-8"
        )
        with contextlib.redirect_stdout(io.StringIO()) as fbuf:
            fm_rc = check_pre_fanout(root / "def-fmwt.md", root)
        ok &= fm_rc == 0 and "is in no owned stub file" not in fbuf.getvalue()
        # without the worktree, in local mode, every term is missing
        with contextlib.redirect_stdout(io.StringIO()) as nobuf:
            no_rc = check_pre_fanout(root / "def-wt.md", root)
        ok &= no_rc == 1

        # #466: a by-rule shape change needs a literal-search census line
        shaped = dossier + "SHAPE-CHANGE: `^work-\\d+$` -> `^w/\\d+$`\n\n"
        (root / "shape-no.md").write_text(RECEIPTS_FM + shaped + full, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as sbuf:
            shape_rc = check_pre_fanout(root / "shape-no.md", root, x)
        ok &= shape_rc == 1 and "no CENSUS-LITERAL: line" in sbuf.getvalue()
        (root / "shape-yes.md").write_text(
            RECEIPTS_FM + shaped + full + "- CENSUS-LITERAL: `work-[0-9]+` — 14 hits, 6 census rows\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as sbuf2:
            ok &= check_pre_fanout(root / "shape-yes.md", root, x) == 0
        (root / "shape-none.md").write_text(
            RECEIPTS_FM + shaped + full + "- CENSUS-LITERAL: none — grepped `work-[0-9]+`, zero hits\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            ok &= check_pre_fanout(root / "shape-none.md", root, x) == 0

        # #169: a DOSSIER-ONLY-TERMS line may carry its reason after an em dash.
        (root / "def-dash.md").write_text(
            RECEIPTS_FM + dossier
            + full
            + "- DOSSIER-ONLY-TERMS: Track Rows — kept in the dossier for the operators\n",
            encoding="utf-8",
        )
        ok &= check_pre_fanout(root / "def-dash.md", root, x) == 0

        # #165: docs/adr/RULES.md is a rules file, not a fence-less ADR.
        adr = root / "docs" / "adr"
        adr.mkdir(parents=True)
        (adr / "RULES.md").write_text(
            RECEIPTS_FM + "# Rules\n\nNo front matter: a rules file.\n", encoding="utf-8"
        )
        (adr / "index.md").write_text(RECEIPTS_FM + "# Index\n", encoding="utf-8")
        (adr / "0007-flush.md").write_text(
            RECEIPTS_FM + "---\nid: ADR-0007\nstatus: accepted\ntitle: Coalesce flush calls\n---\n\nBody.\n",
            encoding="utf-8",
        )
        ok &= [p.name for p in adr_targets(adr)] == ["0007-flush.md"]
        print(
            f"{'PASS' if ok else 'FAIL'} — directory owned paths walked, local-mode stubs resolved in the live worktree, the em-dash reason, RULES.md skipped"
        )
        return bool(ok)


def selftest_visual_review() -> bool:
    """The visual-review gate: gated by the `visual_review:` field the Phase 3 step sets, never otherwise."""
    import copy

    def node(i: str, kind: str) -> dict:
        return {"id": i, "label": i, "kind": kind, "status": "added",
                "evidence": [{"tier": "inferred", "note": "selftest"}], "label_source": "llm"}

    def graph(view: str, kind: str, n: int) -> dict:
        return {"schema_version": "1.0.0", "view": view, "title": f"{view} selftest",
                "meta": {"repo": "t", "commit": "0", "generated_by": "agent", "tools": []},
                "nodes": [node(f"n{i}", kind) for i in range(n)], "edges": []}

    good = {"l0.json": graph("L0", "feature", 3), "l1.json": graph("L1", "step", 4),
            "l2.json": graph("L2", "module", 5)}
    approved = "- VISUAL-REVIEW: approved — L0 3, L1 4, L2 5 (dashboard link)\n"  # the legacy line (before PR #657), still accepted
    with_seq = {**good, "seq-preview/seq-auto-a.json": graph("seq", "participant", 2)}
    new_fm = "---\nid: W-9\nstatus: building\ncreated: 2026-11-12\nvisual_review: required\n---\n\n"
    unmarked_fm = "---\nid: W-9\nstatus: building\ncreated: 2026-11-12\n---\n\n"
    old_fm = "---\nid: W-9\nstatus: building\ncreated: 2026-08-10\n---\n\n"
    optin_fm = "---\nid: W-9\nstatus: building\ncreated: 2026-08-10\nvisual_review: required\n---\n\n"

    def run(fm: str, log: str, files: dict | None, mutate=None) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".discovery" / "dossiers").mkdir(parents=True)
            if files is not None:
                out = root / ".discovery" / "visual-review" / "W-9"
                out.mkdir(parents=True)
                for name, g in copy.deepcopy(files).items():
                    if mutate:
                        mutate(name, g)
                    (out / name).parent.mkdir(parents=True, exist_ok=True)
                    (out / name).write_text(json.dumps(g), encoding="utf-8")
            fmd, _, _ = split_front_matter(fm + "## Build log\n")
            return visual_review_problems(fmd, log, root)

    def dup(name: str, g: dict) -> None:
        if name == "l1.json":
            g["nodes"][1]["id"] = g["nodes"][0]["id"]

    def no_evidence(name: str, g: dict) -> None:
        if name == "l0.json":
            g["nodes"][0]["evidence"] = []

    def wrong_view(name: str, g: dict) -> None:
        if name == "l2.json":
            g["view"] = "L1"

    cases = [
        ("old dossier, no line: not flagged", run(old_fm, "## Build log\n", None), False),
        ("new dossier the step never marked: not flagged", run(unmarked_fm, "no line\n", None), False),
        ("new dossier, no line: flagged", run(new_fm, "no line\n", good), True),
        ("new dossier, line and files: clean", run(new_fm, approved, good), False),
        ("seq line (no L1) with one sequence diagram: clean",
         run(new_fm, "- VISUAL-REVIEW: approved — L0 3, L2 5, seq 1 (dashboard link)\n", with_seq), False),
        ("seq line counts preview and arch seq drafts: clean",
         run(new_fm, "- VISUAL-REVIEW: approved — L0 3, L2 5, seq 2, arch seq-login 2\n",
             {**with_seq, "arch/seq-login.json": graph("seq", "participant", 2)}), False),
        ("seq count differs from the review: flagged",
         run(new_fm, "- VISUAL-REVIEW: approved — L0 3, L2 5, seq 2\n", with_seq), True),
        ("seq line but no sequence diagram: flagged",
         run(new_fm, "- VISUAL-REVIEW: approved — L0 3, L2 5, seq 1\n", good), True),
        ("line with neither seq nor L1: flagged",
         run(new_fm, "- VISUAL-REVIEW: approved — L0 3, L2 5\n", with_seq), True),
        ("seq line still needs l1.json (hidden input): flagged",
         run(new_fm, "- VISUAL-REVIEW: approved — L0 3, L2 5, seq 1\n",
             {k: v for k, v in with_seq.items() if k != "l1.json"}), True),
        ("opt-in field on an old dossier: flagged", run(optin_fm, "no line\n", None), True),
        ("changes requested last: flagged", run(new_fm, "- VISUAL-REVIEW: changes requested — n1 n2\n", good), True),
        ("changes requested, then approved: clean",
         run(new_fm, "- VISUAL-REVIEW: changes requested — n1\n" + approved, good), False),
        ("malformed line: flagged", run(new_fm, "- VISUAL-REVIEW: fine\n", good), True),
        ("folder missing: flagged", run(new_fm, approved, None), True),
        ("l2.json missing: flagged", run(new_fm, approved, {k: v for k, v in good.items() if k != "l2.json"}), True),
        ("counts differ from the line: flagged",
         run(new_fm, "- VISUAL-REVIEW: approved — L0 3, L1 4, L2 6\n", good), True),
        ("duplicate id in a file: flagged", run(new_fm, approved, good, dup), True),
        ("element without evidence: flagged", run(new_fm, approved, good, no_evidence), True),
        ("file with the wrong view: flagged", run(new_fm, approved, good, wrong_view), True),
        ("skipped last, no view files: clean",
         run(new_fm, "- VISUAL-REVIEW: skipped \u2014 unsupported repository (no Cargo.toml)\n", None), False),
        ("skipped-<kind> last (language the extractor cannot read), visual_review set: clean",
         run(new_fm, "- VISUAL-REVIEW: skipped-unsupported \u2014 python target, vr_extract reads Rust only\n", None), False),
        ("skipped-language last, visual_review set: clean",
         run(new_fm, "- VISUAL-REVIEW: skipped-language \u2014 C# target\n", None), False),
        ("skipped-<kind> with no reason: flagged",
         run(new_fm, "- VISUAL-REVIEW: skipped-unsupported\n", None), True),
        ("skipped-error last: flagged",
         run(new_fm, "- VISUAL-REVIEW: skipped-error \u2014 extract-before\n", None), True),
        ("front matter skipped, no line, no files: clean",
         run("---\nid: W-9\nstatus: building\ncreated: 2026-11-12\nvisual_review: skipped \u2014 unsupported repository\n---\n\n",
             "no line\n", None), False),
    ]
    err = run(new_fm, "- VISUAL-REVIEW: skipped-error \u2014 extract-before\n", None)
    cases.append(("skipped-error message tells the orchestrator to ask the owner",
                  err, True))
    ok_msg = bool(err) and "ask the" in err[0] and "skipped \u2014 <reason>" in err[0]
    # architecture drafts: one `arch <stem> <n>` entry per draft, one draft per `Diagrams new:` stem
    def arch_graph(n: int) -> dict:
        g = graph("c4", "class", n)
        g["meta"]["base_sha"] = "0000000"
        return g

    def run_arch(log: str, stems: str, drafts: dict[str, int]) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ddir = root / ".discovery" / "dossiers"
            ddir.mkdir(parents=True)
            line = f"Diagrams new: {stems}\n" if stems else ""
            (ddir / "W-9-x.md").write_text(new_fm + "## Approach\n" + line, encoding="utf-8")
            out = root / ".discovery" / "visual-review" / "W-9"
            (out / "arch").mkdir(parents=True)
            for name, g in good.items():
                (out / name).write_text(json.dumps(g), encoding="utf-8")
            for stem, n in drafts.items():
                (out / "arch" / f"{stem}.json").write_text(json.dumps(arch_graph(n)), encoding="utf-8")
            fmd, _, _ = split_front_matter(new_fm + "## Build log\n")
            return visual_review_problems(fmd, log, root)

    base_line = "- VISUAL-REVIEW: approved — L0 3, L1 4, L2 5"
    cases += [
        ("arch: stem with draft and matching entry: clean",
         run_arch(base_line + ", arch c4-q 2 (link)\n", "c4-q \u2014 the types", {"c4-q": 2}), False),
        ("arch: two drafts, two entries: clean",
         run_arch(base_line + ", arch c4-q 2, arch c4-r 3 (link)\n", "c4-q \u2014 a, c4-r \u2014 b",
                  {"c4-q": 2, "c4-r": 3}), False),
        ("arch: no stems, no drafts, old line: clean", run_arch(base_line + " (link)\n", "none", {}), False),
        ("arch: count differs from the draft: flagged",
         run_arch(base_line + ", arch c4-q 3 (link)\n", "c4-q \u2014 the types", {"c4-q": 2}), True),
        ("arch: draft present, no entry: flagged",
         run_arch(base_line + " (link)\n", "c4-q \u2014 the types", {"c4-q": 2}), True),
        ("arch: listed stem without a draft: flagged",
         run_arch(base_line + ", arch c4-q 2 (link)\n", "c4-q \u2014 a, c4-r \u2014 b", {"c4-q": 2}), True),
        ("arch: entry for a stem with no draft and no listing: flagged",
         run_arch(base_line + ", arch c4-z 2 (link)\n", "none", {}), True),
    ]
    # the decision flow: decision.json is a fourth reviewed diagram, required when the criteria carry branch words
    fix = Path(__file__).resolve().parent.parent / "references" / "visual-review" / "fixtures" / "decision-retry.json"
    dec = json.loads(fix.read_text(encoding="utf-8"))
    for part in dec["nodes"] + dec["edges"]:  # the fixture's source anchors point into no repository here
        part["evidence"] = [{"tier": "inferred", "note": "selftest"}]
    n_dec = len(dec["nodes"])
    plain_crit = "## Acceptance criteria\n\n1. The report lists 3 rows.\n"
    branch_crit = "## Acceptance criteria\n\n1. If the send fails, retry up to 3 times, otherwise park it.\n"

    def run_dec(log: str, crit: str, decision: dict | None, verdict: str | None = "ok") -> list[str]:
        import vr_promote
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ddir = root / ".discovery" / "dossiers"
            ddir.mkdir(parents=True)
            (ddir / "W-9-x.md").write_text(new_fm + crit, encoding="utf-8")
            out = root / ".discovery" / "visual-review" / "W-9"
            out.mkdir(parents=True)
            for name, g in good.items():
                (out / name).write_text(json.dumps(g), encoding="utf-8")
            if decision is not None:
                (out / "decision.json").write_text(json.dumps(decision), encoding="utf-8")
                if verdict:
                    h = vr_promote.graph_hash(decision)
                    lines = [{"anchor": {"diagram": "decision", "element": n["id"], "graph_hash": h},
                              "verdict": verdict if i == 0 else "ok", "comment": "", "ts": "t"}
                             for i, n in enumerate(decision["nodes"])]
                    (out / "review.json").write_text(json.dumps({"schema_version": "1.0.0", "dossier": "W-9",
                                                                 "updated": "t", "lines": lines}), encoding="utf-8")
            fmd, _, _ = split_front_matter(new_fm + "## Build log\n")
            return visual_review_problems(fmd, log, root)

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    dline = base_line + f", decision {n_dec} (link)\n"
    cases += [
        ("decision: branches in the criteria, no decision.json: flagged", run_dec(base_line + " (link)\n", branch_crit, None), True),
        ("decision: no branches, no decision.json (the old behaviour): clean", run_dec(base_line + " (link)\n", plain_crit, None), False),
        ("decision: branches, `decision none — reason`: clean",
         run_dec(base_line + ", decision none \u2014 'if' only names the input format (link)\n", branch_crit, None), False),
        ("decision: file, entry, every node ok: clean", run_dec(dline, branch_crit, dec), False),
        ("decision: file present though the criteria have no branches, approved: clean", run_dec(dline, plain_crit, dec), False),
        ("decision: file but no entry on the line: flagged", run_dec(base_line + " (link)\n", branch_crit, dec), True),
        ("decision: entry count differs from the file: flagged",
         run_dec(base_line + f", decision {n_dec + 1} (link)\n", branch_crit, dec), True),
        ("decision: entry but no file: flagged", run_dec(dline, plain_crit, None), True),
        ("decision: a node marked change: flagged", run_dec(dline, branch_crit, dec, "change"), True),
        ("decision: no owner verdicts: flagged", run_dec(dline, branch_crit, dec, None), True),
    ]
    ok = ok_msg
    print(f"{'ok  ' if ok_msg else 'FAIL'}    visual review: skipped-error message names the owner and the skipped record")
    words = branch_markers(branch_crit)
    br_ok = decision_needed(branch_crit) and "retry" in words and not decision_needed(plain_crit)
    ok &= br_ok
    print(f"{'ok  ' if br_ok else 'FAIL'}    visual review: the branch rule reads conditions, retries and errors from the criteria only")
    for name, problems, expect in cases:
        passed = bool(problems) == expect
        ok &= passed
        print(f"{'ok  ' if passed else 'FAIL'}    visual review: {name}" + (f" ({problems[0][:70]})" if problems else ""))

    # the same gate through the two entry points
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".discovery" / "dossiers").mkdir(parents=True)
        d = root / ".discovery" / "dossiers" / "W-9.md"
        d.write_text(new_fm + "## Build log\n- hooks: none\n", encoding="utf-8")
        rep = Report()
        check_visual_review("W-9", d, {"id": "W-9", "created": "2026-11-12", "visual_review": "required"}, "- x\n", "review", rep)
        ok &= bool(rep.defects)
        rep = Report()
        check_visual_review("W-9", d, {"id": "W-9", "created": "2026-11-12", "visual_review": "required"}, "- x\n", "building", rep)
        ok &= not rep.defects  # mid-build: the pre-fan-out check owns that state
        rc = check_pre_fanout(d, root)
        ok &= rc == 1
        out = root / ".discovery" / "visual-review" / "W-9"
        out.mkdir(parents=True)
        for name, g in good.items():
            (out / name).write_text(json.dumps(g), encoding="utf-8")
    print(f"{'PASS' if ok else 'FAIL'} — visual-review gate")
    return ok


def selftest_proofs() -> bool:
    """The PROOFS: gate: only with features.proofs on, only at status pr or done."""
    ok = True

    def case(name: str, cond: bool) -> None:
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + "proofs: " + name)
        ok = ok and cond

    case("no line is a problem", proofs_problem("- started\n") is not None)
    case("attached passes", proofs_problem("- PROOFS: attached — 4 files to ENG-1; PR x ## Proofs (ticket-links)\n") is None)
    case("skipped with a reason passes", proofs_problem("- PROOFS: skipped — no GUI and no integration test\n") is None)
    case("skipped without a reason fails", proofs_problem("- PROOFS: skipped —\n") is not None)
    case("blocked fails, naming the way out", "owner rules a skip" in (proofs_problem("- PROOFS: blocked — node\n") or ""))
    case("the last line decides", proofs_problem("- PROOFS: attached — x\n- PROOFS: failed — y\n") is not None)
    saved = os.environ.get("ASD_PROFILE")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".discovery" / "dossiers").mkdir(parents=True)
        dossier = root / ".discovery" / "dossiers" / "W-9-x.md"
        prof = root / "profile.json"
        try:
            os.environ["ASD_PROFILE"] = str(prof)
            prof.write_text(json.dumps({"features": {"proofs": True}}))
            for status, log, want in (("pr", "- started\n", 1), ("review", "- started\n", 0),
                                      ("done", "- PROOFS: skipped — backend only\n", 0)):
                rep = Report()
                check_proofs("x", dossier, log, status, rep)
                case(f"proofs on, status {status}: {want} defect(s)", len(rep.defects) == want)
            prof.write_text(json.dumps({}))
            rep = Report()
            check_proofs("x", dossier, "- started\n", "pr", rep)
            case("proofs off (the default): no defect", not rep.defects)
        finally:
            if saved is None:
                os.environ.pop("ASD_PROFILE", None)
            else:
                os.environ["ASD_PROFILE"] = saved
    return ok


def selftest_plan_gate_wiring() -> bool:
    """validate_dossier applies plan_gates.py to a dossier created on or after plan_gates.SINCE, `--ready` adds the
    reviewer-frame answer, and a MOVED-CRITERION line needs its comment URL from `review` on."""
    ok = True

    def case(name: str, cond: bool) -> None:
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + "plan gates: " + name)
        ok = ok and cond

    saved = os.environ.get("ASD_PROFILE")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "src").mkdir()
        (root / "src" / "flush.py").write_text("a\nb\nc\nd\n")
        dd = root / ".discovery" / "dossiers"
        dd.mkdir(parents=True)
        prof = root / "profile.json"
        try:
            os.environ["ASD_PROFILE"] = str(prof)
            prof.write_text(json.dumps({}))
            new = GOOD_DOSSIER.replace("created: 2026-08-10", "created: " + plan_gates.SINCE, 1).replace("status: ready", "status: planned", 1)
            path = dd / "W-014-flush.md"

            def defects(text: str, ready: bool = False) -> list[str]:
                path.write_text(text)
                return [d for d in validate_dossier(path, root, ready=ready).defects if "[plan-gate]" in d or "[moved-criterion]" in d]

            case("an older dossier is not held to the plan rules", not defects(GOOD_DOSSIER))
            got = defects(new)
            case("a new dossier says whether it touches state; no other line is asked for", len(got) == 1 and "touches_state" in got[0])
            lines = "Size: ~40 production lines (P1 40)\n\n"
            full = new.replace("Rejected options:", lines + "Rejected options:", 1).replace("adrs: []\n---", "adrs: []\ntouches_state: false\n---", 1)
            case("a new dossier with the state answer passes", not defects(full))
            prof.write_text(json.dumps({"review": {"frame_reviewers": ["rik"]}}))
            case("frame reviewers listed: planned is not held to the answer", not defects(full))
            case("frame reviewers listed: --ready needs frame_review", any("frame_review" in d for d in defects(full, ready=True)))
            ready_ok = full.replace("touches_state: false\n", "touches_state: false\nframe_review: not-needed\nframe_review_reason: a bug fix\n", 1)
            case("frame_review: not-needed with a reason passes --ready", not defects(ready_ok, ready=True))
            case("an estimate of any size is no defect: this dossier predates the split rule",
                 not defects(full.replace("Size: ~40 production lines (P1 40)", "Size: ~9000 production lines (P1 9000)", 1)))
            case("a plan with no estimate is no defect", not defects(full.replace("Size: ~40 production lines (P1 40)\n", "", 1)))
            prof.write_text(json.dumps({}))
            later = full.replace("created: " + plan_gates.SINCE, "created: " + plan_gates.SHAPE_SINCE, 1)
            big = later.replace("~40 production lines (P1 40)", "~9000 production lines (P1 9000)", 1)
            case("a new estimate above the split limit needs the SPLIT row", any("plan.split_lines" in d for d in defects(big)))
            prof.write_text(json.dumps({"plan": {"split_lines": None}}))
            case("plan.split_lines null turns the split rule off", not defects(big))
            prof.write_text(json.dumps({}))
            gui = later.replace("env: local", "env: gui", 1)
            case("a gui criterion with no proof scenario is refused", any("Proof scenario" in d for d in defects(gui)))
            path.write_text(gui.replace("## Build log", "## Proof scenario\n\nData: demo\n\n## Build log", 1))
            case("the proof scenario section is accepted before the build log",
                 not any("section" in d for d in validate_dossier(path, root).defects))
            prof.write_text(json.dumps({"proofs": {"gui": {"paths": ["**/*.py"]}}}))
            case("an owned path in proofs.gui.paths needs the proof scenario", any("screen file" in d for d in defects(later)))
            prof.write_text(json.dumps({}))
            moved = full.replace("status: planned", "status: review", 1).replace("## Build log\n", "## Build log\n\n- MOVED-CRITERION: 3 → W-020\n", 1)
            case("a MOVED-CRITERION line with no URL is refused at review", any("moved-criterion" in d for d in defects(moved)))
            case("the same line with its comment URL passes", not defects(moved.replace("W-020", "W-020 — https://github.com/o/r/pull/1#issuecomment-2", 1)))
            case("the same line at planned is not checked", not any("moved-criterion" in d for d in defects(moved.replace("status: review", "status: planned", 1))))
        finally:
            if saved is None:
                os.environ.pop("ASD_PROFILE", None)
            else:
                os.environ["ASD_PROFILE"] = saved
    return ok


def selftest_census_gates() -> bool:
    """#647 / #643: the post-sync census warning and the row-3 library evidence shape."""
    sync = "- SYNC: merged production@abc1234 mid-run, 0 conflicts\n"
    suite = "- SUITE: ci run https://x/1 on def5678 — 3 failed\n"
    census = "- CENSUS-SYNC: tests/a.py, scripts/b.sh — TF_VAR_ — none\n"
    def warns(log: str) -> list[str]:
        r = Report()
        check_census_after_sync("w", r, log)
        return r.warnings
    def lib(line: str) -> list[str]:
        r = Report()
        check_arbitration_lib("w", r, line)
        return r.warnings
    cases = [
        ("SYNC then SUITE with no CENSUS-SYNC warns", len(warns(sync + suite)) == 1),
        ("SYNC, CENSUS-SYNC, SUITE is silent", not warns(sync + census + suite)),
        ("an unmoved SYNC needs no census", not warns("- SYNC: target unmoved at abc1234\n" + suite)),
        ("a SUITE with no SYNC is silent", not warns(suite)),
        ("SYNC then a round's GATES: run line with no CENSUS-SYNC warns",
         len(warns(sync + "- GATES: run green on def5678 — 3 passed, 0 failed, 0 skipped; part of the list\n")) == 1),
        ("a row-3 lib=path:line@version is silent", not lib("- ARBITRATION: lifetime red, row 3 site=a.py::f lib=node_modules/oidc/src/t.js:88@5.1.0\n")),
        ("a row-3 lib= with no version warns", len(lib("- ARBITRATION: lifetime red, row 3 site=a.py::f lib=README\n")) == 1),
        ("a row-3 line with no lib= is silent", not lib("- ARBITRATION: flush red, row 3 site=a.py::f\n")),
    ]
    for name, passed in cases:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    return all(p for _, p in cases)


def selftest_pre_fanout() -> bool:
    """The pre-fan-out check refuses each missing line and passes a full log."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        full = (
            "## Build log\n"
            "- PAYLOAD-LINT: 5 payloads, 1 defect fixed — P1 P2 UT-A UT-B IT\n"
            "- SUITE-RUNNER: ci — .github/workflows/ci.yml, on push; push and draft PR: yes\n"
            "- GATES: .discovery/analysis/gates-W-1.txt — 3 gates; axes: default, fault-inject\n"
            "- CENSUS: none — grepped for PROTECTED_TABLES, EXPECTED_TABLES, migration counts\n"
            "- CHECKLIST-IDS: scripts/check_promise_coverage.py parsed 8/8 lines\n"
            # Claude Code spawn, workflow and return lines carry agent and run IDs
            # (phase-4.md, "resume instead of re-spawn"); none of them is a pre-fan-out
            # obligation, and none may be mistaken for one.
            "- SPAWNED: P1 (agent a1b2c3d4) — implementer, wave 1\n"
            "- WORKFLOW: phase4-wave wave1 run run-77 — P1, UT-A\n"
            "- P1 (agent a1b2c3d4) RETURNED: 3f2a1b9 on feat/x-p1, lib.rs +2/-2 only, 0 unimplemented left, hash stable, tree exact\n"
        )
        ok = True
        (root / "full.md").write_text(RECEIPTS_FM + full, encoding="utf-8")
        ok &= check_pre_fanout(root / "full.md") == 0
        for token in (
            "PAYLOAD-LINT",
            "SUITE-RUNNER",
            "GATES",
            "CENSUS",
            "CHECKLIST-IDS",
        ):
            partial = "\n".join(
                line for line in full.splitlines() if not line.startswith(f"- {token}:")
            )
            (root / f"no-{token}.md").write_text(RECEIPTS_FM + partial + "\n", encoding="utf-8")
            ok &= check_pre_fanout(root / f"no-{token}.md") == 1
        (root / "none.md").write_text(
            RECEIPTS_FM + "## Build log\n- PAYLOAD-LINT: 2 payloads, 0 defects — P1 UT\n- SUITE-RUNNER: local — no CI in this repository\n- GATES: none — no CI workflow builds anything\n- CENSUS: none — grepped for table censuses and migration counts\n- CHECKLIST-IDS: none — no coverage script\n",
            encoding="utf-8",
        )
        ok &= check_pre_fanout(root / "none.md") == 0

        # A `DEFAULT-FLIP:` decision needs a CENSUS-EMITTED line (#676).
        flip_decisions = (
            "## Decisions\n\n| ID | Kind | Choice | Why | Trigger or where | Ruling |\n|---|---|---|---|---|---|\n"
            "| D-01 | CONFIRM | DEFAULT-FLIP: continuity repair is opt-in | absent = off | one-way | — |\n\n"
        )
        (root / "flip-no.md").write_text(RECEIPTS_FM + flip_decisions + full, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as fbuf:
            flip_rc = check_pre_fanout(root / "flip-no.md")
        ok &= flip_rc == 1 and "no CENSUS-EMITTED: line" in fbuf.getvalue()
        (root / "flip-yes.md").write_text(
            RECEIPTS_FM + flip_decisions + full + "- CENSUS-EMITTED: codes CONT-*, compiled-defaults dumps — 4 hits, owners P2\n",
            encoding="utf-8")
        ok &= check_pre_fanout(root / "flip-yes.md") == 0

        # A CHECKLIST-IDS line that parsed zero promise lines is refused, not
        # recorded — it means the checklist ids do not match the script's
        # grammar (a Phase 3 defect), never a fallback to record and move past.
        zero = full.replace(
            "- CHECKLIST-IDS: scripts/check_promise_coverage.py parsed 8/8 lines\n",
            "- CHECKLIST-IDS: scripts/check_promise_coverage.py parsed 0/8 lines\n",
        )
        (root / "zero.md").write_text(RECEIPTS_FM + zero, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as zbuf:
            zero_rc = check_pre_fanout(root / "zero.md")
        ok &= zero_rc == 1 and "parsed 0/" in zbuf.getvalue()

        # A `### Definitions` term must reach an owned stub file or be logged
        # dossier-only; a log with no Definitions subsection is untouched.
        (root / "src").mkdir()
        (root / "src" / "flush.py").write_text(
            '"""Flush.\n\nThe window start is the first instant a flush covers."""\n',
            encoding="utf-8",
        )
        dossier = (
            "## Contract\n\n### Definitions\n\n"
            "- **window start** — the first instant a flush covers.\n"
            "- **track rows** — the rows of one track, oldest first.\n\n"
            "```python\ndef flush(): ...\n```\n\n"
            "## Work packages\n\n| Package | Owned paths |\n|---|---|\n"
            "| P1 | src/flush.py |\n\n"
        )
        (root / "def-missing.md").write_text(RECEIPTS_FM + dossier + full, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as dbuf:
            miss = check_pre_fanout(root / "def-missing.md", root)
        ok &= (
            miss == 1
            and "'track rows'" in dbuf.getvalue()
            and "'window start'" not in dbuf.getvalue()
        )
        (root / "def-skipped.md").write_text(
            RECEIPTS_FM + dossier + full + "- DOSSIER-ONLY-TERMS: Track Rows\n", encoding="utf-8"
        )
        ok &= check_pre_fanout(root / "def-skipped.md", root) == 0
        (root / "src" / "flush.py").write_text(
            '"""Flush: window start; track rows are one track\'s rows."""\n',
            encoding="utf-8",
        )
        (root / "def-placed.md").write_text(RECEIPTS_FM + dossier + full, encoding="utf-8")
        ok &= check_pre_fanout(root / "def-placed.md", root) == 0
        # #337: a prose promise (env var, route, binary) needs a criterion.
        pp = (
            "## Contract\n\nThe runner reads ASD_RUNNER_MAX_LIVE and mounts `/api/runs`.\n\n"
            "```sh\nexport HIDDEN_CODE_VAR=1\n```\n\n"
            "## Acceptance criteria\n\n1. {crit}\n\n"
        )
        (root / "pp-none.md").write_text(
            RECEIPTS_FM + pp.format(crit="It starts.") + full, encoding="utf-8"
        )
        with contextlib.redirect_stdout(io.StringIO()) as pbuf:
            pp_rc = check_pre_fanout(root / "pp-none.md")
        out = pbuf.getvalue()
        ok &= (
            pp_rc == 0
            and "PROSE-PROMISES: 2, 2 without" in out
            and "WARNING" in out
            and "'ASD_RUNNER_MAX_LIVE'" in out
            and "HIDDEN_CODE_VAR" not in out
        )
        (root / "pp-ok.md").write_text(
            RECEIPTS_FM + pp.format(crit="ASD_RUNNER_MAX_LIVE=2 caps spawns; GET `/api/runs` lists.")
            + full,
            encoding="utf-8",
        )
        ok &= check_pre_fanout(root / "pp-ok.md") == 0

        # #533: an `[IT]` checklist line no integration-test-author payload carries is a defect.
        (root / ".discovery" / "checklists").mkdir(parents=True)
        (root / ".agent-staging" / "payloads").mkdir(parents=True)
        itfm = RECEIPTS_FM.replace("id: W-9", "id: W-533")
        (root / ".discovery" / "dossiers").mkdir(parents=True, exist_ok=True)
        itd = root / ".discovery" / "dossiers" / "W-533.md"
        itd.write_text(itfm + full, encoding="utf-8")
        clf = root / ".discovery" / "checklists" / "W-533.md"
        pay = root / ".agent-staging" / "payloads" / "IT1.md"
        (root / ".agent-staging" / "payloads" / "wave1.txt").write_text(
            f"kind=integration-test-author payload={pay}\n", encoding="utf-8"
        )
        clf.write_text("- Flush.add \u2014 return: gives 3 [UT]\n- Flush.run \u2014 flow: drains [IT]\n", encoding="utf-8")
        pay.write_text("DOSSIER: x/W-533.excerpt.md\nPROMISE_CHECKLIST: |\n  - Flush.add \u2014 return: gives 3 [UT]\nTEST_PATHS: t\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as ibuf:
            it_rc = check_pre_fanout(itd, root)
        ok &= it_rc == 1 and "IT-SLICE 1 of 1" in ibuf.getvalue() and "Flush.run" in ibuf.getvalue()
        pay.write_text("DOSSIER: x/W-533.excerpt.md\nPROMISE_CHECKLIST: |\n  - Flush.run \u2014 flow: drains [IT]\nTEST_PATHS: t\n", encoding="utf-8")
        ok &= check_pre_fanout(itd, root) == 0
        clf.write_text("- Flush.add \u2014 return: gives 3 [UT]\n", encoding="utf-8")
        pay.write_text("DOSSIER: x/W-533.excerpt.md\nPROMISE_CHECKLIST: none (UT1)\n", encoding="utf-8")
        ok &= check_pre_fanout(itd, root) == 0
        # A GET/POST route without backticks is a promise too.
        (root / "pp-route.md").write_text(
            RECEIPTS_FM + "## Contract\n\nThe server answers GET /health. Run /work-on next. "
            "See TIMED_OUT.\n\n| `/patches` | SOME_KEY reads |\n\n"
            "## Acceptance criteria\n\n1. It starts.\n\n" + full,
            encoding="utf-8",
        )
        with contextlib.redirect_stdout(io.StringIO()) as rbuf:
            route_rc = check_pre_fanout(root / "pp-route.md")
        ok &= (
            route_rc == 0
            and "PROSE-PROMISES: 1, 1 without" in rbuf.getvalue()
            and "/health" in rbuf.getvalue()
        )
        # A malformed GATES line (no gate count) is refused like a missing one.
        bad = full.replace("— 3 gates; axes: default, fault-inject", "— several")
        (root / "gates-bad.md").write_text(RECEIPTS_FM + bad, encoding="utf-8")
        ok &= check_pre_fanout(root / "gates-bad.md", root) == 1

        print(
            f"\n{'PASS' if ok else 'FAIL'} — pre-fan-out lines each refused when missing, accepted when present"
        )
        return bool(ok)


# --------------------------------------------------------------------------
# the two modes of .discovery/  (references/formats/README.md § "Two modes")
# --------------------------------------------------------------------------

# One probe per path that stays local in committed mode. `git check-ignore`
# answers from the patterns alone, so the probe file never has to exist.
LOCAL_ONLY_PROBES = (
    (".discovery/analysis/", ".discovery/analysis/open-work.html"),
    (".discovery/pr-draft-*.md", ".discovery/pr-draft-probe.md"),
    (".discovery/deferred-ledger.md", ".discovery/deferred-ledger.md"),
)
DOSSIER_PROBE = ".discovery/dossiers/probe.md"


def _ignored(root: Path, path: str) -> bool:
    p = subprocess.run(
        ["git", "-C", str(root), "check-ignore", "-q", path], capture_output=True
    )
    return p.returncode == 0


def discovery_mode(root: Path) -> tuple[str, list[str]]:
    """`local`, `committed`, `conflict` or `no-git`, plus the notes to print.

    The definition is `git ls-files -- .discovery`: any tracked file means
    committed. Two checks ride on it. A tracked `.discovery/` whose
    `.gitignore` also ignores a new dossier is a repository in two minds
    (`conflict`): the dossier `/plan` writes would vanish from its PR. In
    committed mode the three local-only paths must stay ignored, and each
    one that is not is a WARNING. In local mode a missing `.discovery/`
    gitignore line is a WARNING — `/plan`'s gitignore guarantee adds it.
    """
    p = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--", ".discovery"],
        capture_output=True,
        text=True,
    )
    if p.returncode != 0:
        return "no-git", [f"UNUSABLE {p.stderr.strip() or 'git ls-files failed'}"]
    tracked = [line for line in p.stdout.splitlines() if line.strip()]
    notes: list[str] = []
    if not tracked:
        if not _ignored(root, DOSSIER_PROBE):
            notes.append(
                "WARNING .discovery/ is not gitignored; /plan adds the line "
                "(the gitignore guarantee)"
            )
        return "local", notes
    if _ignored(root, DOSSIER_PROBE):
        return "conflict", [
            f"DEFECT  {len(tracked)} tracked file(s) under .discovery/ while "
            ".gitignore ignores a new dossier — a repository in two minds. "
            "Show the user the .gitignore line; never pick a side."
        ]
    for pattern, probe in LOCAL_ONLY_PROBES:
        if not _ignored(root, probe):
            notes.append(
                f"WARNING {pattern} is not gitignored; it stays local in committed "
                "mode — add the pattern (in the plan worktree, so the PR carries it)"
            )
    notes.insert(0, f"ok      {len(tracked)} tracked file(s) under .discovery/")
    return "committed", notes


def run_mode(root: Path) -> int:
    mode, notes = discovery_mode(root)
    print(f"mode: {mode}")
    for note in notes:
        print(note)
    return {"local": 0, "committed": 0, "conflict": 1}.get(mode, 2)


def selftest_mode() -> bool:
    """Each of the three answers on a fixture repository."""
    print("\n--- selftest: the two modes of .discovery/ ---")
    if not shutil.which("git"):
        print("SKIP  git not found; the mode scenario was not run")
        return True
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        (root / ".discovery" / "dossiers").mkdir(parents=True)
        try:
            git_out(root, "init", "-q", "-b", "main")
            git_out(root, "config", "user.email", "selftest@example.invalid")
            git_out(root, "config", "user.name", "selftest")
        except RuntimeError as exc:
            print(f"FAIL  fixture repository could not be built: {exc}")
            return False
        (root / ".discovery" / "dossiers" / "W-001-a.md").write_text(
            "---\nid: W-001\n---\n"
        )

        mode, notes = discovery_mode(root)
        case = mode == "local" and any("not gitignored" in n for n in notes)
        ok &= case
        print(
            f"{'PASS' if case else 'FAIL'} — untracked, no .gitignore: local with a warning"
        )

        (root / ".gitignore").write_text(".discovery/\n")
        mode, notes = discovery_mode(root)
        case = mode == "local" and not notes
        ok &= case
        print(f"{'PASS' if case else 'FAIL'} — untracked and ignored: local, clean")

        (root / ".gitignore").unlink()
        git_out(root, "add", "-A")
        git_out(root, "commit", "-q", "-m", "track dossiers")
        mode, notes = discovery_mode(root)
        case = mode == "committed" and sum("not gitignored" in n for n in notes) == 3
        ok &= case
        print(
            f"{'PASS' if case else 'FAIL'} — tracked, no local-only patterns: committed with 3 warnings"
        )

        (root / ".gitignore").write_text(
            ".discovery/analysis/\n.discovery/pr-draft-*.md\n.discovery/deferred-ledger.md\n"
        )
        mode, notes = discovery_mode(root)
        case = mode == "committed" and not any("WARNING" in n for n in notes)
        ok &= case
        print(
            f"{'PASS' if case else 'FAIL'} — tracked with the three patterns: committed, clean"
        )

        (root / ".gitignore").write_text(".discovery/\n")
        mode, notes = discovery_mode(root)
        case = mode == "conflict" and run_mode(root) == 1
        ok &= case
        print(f"{'PASS' if case else 'FAIL'} — tracked yet ignored: conflict, exit 1")

        mode, _ = discovery_mode(Path(tmp))
        case = mode == "no-git"
        ok &= case
        print(f"{'PASS' if case else 'FAIL'} — outside a repository: no-git")
    return bool(ok)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# c3 gate (--c3-gate): a Rust repo's architecture diagrams must match the code
# --------------------------------------------------------------------------

C3_FILE_RE = re.compile(r"^docs/architecture/c3-components-(.+)\.md$")
C3_CRATE_PATH_RE = re.compile(r"^crates/([^/]+)/")


def c3_gate_run(root: Path, base: str, have_cargo_modules=None, agree=None, fresh=None) -> tuple[list[str], list[str]]:
    """(problems, notes) for the c3 gate. A problem fails Phase 9; a note says what was skipped and why.

    The gate applies to a repository that holds ``docs/architecture/c3-components-<crate>.md`` files.
    It checks ONLY the crates this branch's diff against ``base`` touched (a path under
    ``crates/<crate>/``) that have such a file: for each, the module graph ``cargo modules`` derives
    must agree with the c3 diagram at 95 percent or better (``vr_c3_agree.py``), and the diagram must
    equal what the repository's own generator prints (``scripts/module_graph.py check``).
    A crate below threshold is repaired, never excused: regenerate the file with
    ``module_graph.py regen``, or fix the generator. The threshold is not an argument.

    Skips are visible, never silent: no c3 files, no ``cargo-modules``, no touched crate with a file,
    no generator in the repository. ``have_cargo_modules``, ``agree`` and ``fresh`` are the test seams."""
    problems: list[str] = []
    notes: list[str] = []
    c3 = sorted(p.name for p in (root / "docs" / "architecture").glob("c3-components-*.md")) \
        if (root / "docs" / "architecture").is_dir() else []
    if not c3:
        return problems, ["SKIP c3 gate: no docs/architecture/c3-components-*.md in this repository"]
    have = have_cargo_modules() if have_cargo_modules else shutil.which("cargo-modules") is not None
    if not have:
        return problems, ["SKIP c3 gate: cargo-modules is not installed (cargo install cargo-modules --version 0.27.0); "
                          "the c3 diagrams were NOT compared with the code"]
    try:
        merge_base = git_out(root, "merge-base", base, "HEAD").strip()
        changed = git_out(root, "diff", "--name-only", f"{merge_base}..HEAD").splitlines()
    except RuntimeError as exc:
        return [f"c3 gate: cannot list the branch diff against {base}: {exc}"], notes
    touched = sorted({m.group(1) for m in map(C3_CRATE_PATH_RE.match, changed) if m})
    have_c3 = {C3_FILE_RE.match("docs/architecture/" + n).group(1) for n in c3}  # type: ignore[union-attr]
    skipped = [t for t in touched if t not in have_c3]
    if skipped:
        notes.append("SKIP c3 gate for crates with no c3 file: " + ", ".join(skipped))
    todo = [t for t in touched if t in have_c3]
    if not todo:
        notes.append("c3 gate: this diff touches no crate that has a c3 file; nothing to check")
        return problems, notes
    if agree is None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import vr_c3_agree

        def agree(repo: str, crate: str) -> dict:
            return vr_c3_agree.check(repo, crate)

        agree_error: tuple = (vr_c3_agree.AgreeError,)
    else:
        agree_error = (RuntimeError,)
    generator = root / "scripts" / "module_graph.py"
    if fresh is None:
        def fresh(repo: Path, c3_file: Path) -> tuple[int, str]:
            p = subprocess.run([sys.executable, str(generator), "check", "--root", str(repo), "--against", str(c3_file)],
                               capture_output=True, text=True)
            return p.returncode, (p.stdout + p.stderr).strip()
    if not generator.is_file():
        notes.append("SKIP c3 freshness check: scripts/module_graph.py is not in this repository")
    for crate in todo:
        c3_file = root / "docs" / "architecture" / f"c3-components-{crate}.md"
        fix = f"regenerate it with `python3 scripts/module_graph.py regen docs/architecture/c3-components-{crate}.md`, or repair scripts/module_graph.py"
        try:
            r = agree(str(root), crate)
        except agree_error as exc:
            problems.append(f"c3 gate, crate {crate}: {exc}")
            continue
        if not r["ok"]:
            problems.append(
                f"c3 gate, crate {crate}: the diagram agrees with cargo-modules at {r['agreement']:.2f}%, "
                f"threshold {r['threshold']:.0f}%. Missing from the diagram: {', '.join(r['missing_edges'][:5]) or 'none'}. "
                f"Not in the code: {', '.join(r['extra_edges'][:5]) or 'none'}. Fix: {fix}. Never lower the threshold.")
        else:
            notes.append(f"c3 gate, crate {crate}: {r['agreement']:.2f}% agreement")
        if generator.is_file():
            rc, out = fresh(root, c3_file)
            if rc != 0:
                problems.append(f"c3 gate, crate {crate}: the diagram is not what scripts/module_graph.py prints "
                                f"for the current sources ({out.splitlines()[0] if out else 'exit ' + str(rc)}). Fix: {fix}.")
    return problems, notes


def run_c3_gate(root: Path, base: str) -> int:
    problems, notes = c3_gate_run(root, base)
    for n in notes:
        print(n)
    for p in problems:
        print(f"DEFECT  {p}")
    return 1 if problems else 0


def selftest_c3_gate() -> bool:
    print("\n--- selftest: the c3 gate (touched crates only, visible skips, no threshold escape) ---")
    fails: list[str] = []

    def ok(name: str, cond: bool, detail: object = "") -> None:
        if not cond:
            fails.append(f"{name} {detail}")

    def git(d: Path, *a: str) -> None:
        subprocess.run(["git", "-C", str(d), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                       check=True, capture_output=True)

    def agree_with(table: dict):
        def agree(repo: str, crate: str) -> dict:
            if crate not in table:
                raise RuntimeError("no stub answer for " + crate)
            return table[crate]
        return agree

    good = {"ok": True, "agreement": 100.0, "threshold": 95.0, "missing_edges": [], "extra_edges": []}
    bad = {"ok": False, "agreement": 80.0, "threshold": 95.0, "missing_edges": ["a::x -> a::y"], "extra_edges": ["a::x -> a::z"]}
    fresh_ok = lambda repo, f: (0, "")  # noqa: E731
    fresh_stale = lambda repo, f: (1, "--- stale\n+++ fresh")  # noqa: E731
    yes = lambda: True  # noqa: E731
    no = lambda: False  # noqa: E731

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        git(d, "init", "-q", "-b", "main")
        (d / "docs").mkdir()
        (d / "crates" / "alpha" / "src").mkdir(parents=True)
        (d / "crates" / "beta" / "src").mkdir(parents=True)
        (d / "crates" / "gamma" / "src").mkdir(parents=True)
        (d / "scripts").mkdir()
        (d / "scripts" / "module_graph.py").write_text("")
        for c in ("alpha", "beta", "gamma"):
            (d / "crates" / c / "src" / "lib.rs").write_text("")
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "base")
        git(d, "branch", "-q", "base")
        git(d, "checkout", "-q", "-b", "work")

        # no c3 files: a visible skip, exit clean
        p, n = c3_gate_run(d, "base", yes, agree_with({}), fresh_ok)
        ok("no c3 files skips visibly", not p and any(x.startswith("SKIP") and "no docs/architecture" in x for x in n), (p, n))

        arch = d / "docs" / "architecture"
        arch.mkdir()
        for c in ("alpha", "beta"):
            (arch / f"c3-components-{c}.md").write_text("x")
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "c3")
        git(d, "branch", "-q", "-f", "base")

        # cargo-modules missing: visible skip
        (d / "crates" / "alpha" / "src" / "lib.rs").write_text("pub fn a() {}\n")
        git(d, "commit", "-qam", "touch alpha")
        p, n = c3_gate_run(d, "base", no, agree_with({"alpha": bad}), fresh_stale)
        ok("missing cargo-modules skips visibly", not p and any("cargo-modules is not installed" in x for x in n), (p, n))

        # touched crate at threshold and fresh: passes; the untouched crate is never looked at
        p, n = c3_gate_run(d, "base", yes, agree_with({"alpha": good}), fresh_ok)
        ok("touched crate that agrees passes", not p and any("crate alpha: 100.00%" in x for x in n), (p, n))
        ok("an untouched crate is not checked", not any("beta" in x for x in n + p), (p, n))

        # below threshold: a defect that names the repair, and no way to lower it
        p, n = c3_gate_run(d, "base", yes, agree_with({"alpha": bad}), fresh_ok)
        ok("below threshold fails", len(p) == 1 and "80.00%" in p[0] and "regen" in p[0] and "Never lower the threshold" in p[0], p)

        # stale diagram with full agreement: the freshness check fails it on its own
        p, n = c3_gate_run(d, "base", yes, agree_with({"alpha": good}), fresh_stale)
        ok("stale diagram fails the freshness check", len(p) == 1 and "not what scripts/module_graph.py prints" in p[0], p)

        # a touched crate with no c3 file is named in a skip, not ignored
        (d / "crates" / "gamma" / "src" / "lib.rs").write_text("pub fn g() {}\n")
        git(d, "commit", "-qam", "touch gamma")
        p, n = c3_gate_run(d, "base", yes, agree_with({"alpha": good}), fresh_ok)
        ok("crate without c3 file skips visibly", not p and any("no c3 file: gamma" in x for x in n), (p, n))

        # only a crate with no file is touched: nothing to check, said out loud
        git(d, "checkout", "-q", "-B", "work2", "base")
        (d / "crates" / "gamma" / "src" / "lib.rs").write_text("pub fn g2() {}\n")
        git(d, "commit", "-qam", "gamma only")
        p, n = c3_gate_run(d, "base", yes, agree_with({}), fresh_ok)
        ok("no touched crate with a c3 file", not p and any("nothing to check" in x for x in n), (p, n))

        # an unreadable base fails closed
        p, n = c3_gate_run(d, "no-such-ref", yes, agree_with({}), fresh_ok)
        ok("unknown base fails", len(p) == 1 and "cannot list the branch diff" in p[0], p)

        # exit codes through the public entry
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_bad = run_c3_gate(d, "no-such-ref")
        ok("run_c3_gate exits 1 on a defect", rc_bad == 1 and "DEFECT" in buf.getvalue(), buf.getvalue())

    for f in fails:
        print("FAIL  " + f)
    print(f"{'PASS' if not fails else 'FAIL'} — c3 gate {'behaves' if not fails else 'misbehaves'}")
    return not fails


# --------------------------------------------------------------------------
# diagram gate (--diagram-gate): architecture diagrams follow the branch's code changes
# --------------------------------------------------------------------------

DIAGRAMS_AFFECTED_RE = re.compile(r"^\s*Diagrams affected:\s*(.*?)\s*$", re.M | re.I)
DIAGRAMS_NEW_RE = re.compile(r"^\s*Diagrams new:\s*(.*?)\s*$", re.M | re.I)
_STEM_TOKEN_RE = re.compile(r"^[A-Za-z0-9][\w.\-]*$")
_STEM_PREFIX_RE = re.compile(r"^(seq|c[1-4])-", re.I)
_DESC_SEP_RE = re.compile(r"\s+(?:\u2014|\u2013|--|-)\s+|\s*[\u2014\u2013]\s*")


def parse_diagrams_new(text: str) -> list[str]:
    """Stems of a `Diagrams new: <stem> \u2014 <flow>, <stem> \u2014 <flow>` value; `none` and empty give [].
    A comma inside a description is not a separator: a piece is a new stem when it has a ` \u2014 ` (or ` - `,
    ` -- `) description after a single stem token, is a bare stem token after a bare stem, or is a bare token
    that starts `seq-`/`cN-`; anything else continues the previous description."""
    stems: list[str] = []
    prev_bare = True
    for piece in text.split(","):
        piece = piece.strip()
        if not piece:
            continue
        parts = _DESC_SEP_RE.split(piece, maxsplit=1)
        head = parts[0].strip().strip("`").strip()
        head = re.sub(r"\.(json|md)$", "", head)
        has_desc = len(parts) > 1
        if _STEM_TOKEN_RE.match(head) and (has_desc or prev_bare or _STEM_PREFIX_RE.match(head)):
            if head.lower() != "none":
                stems.append(head)
            prev_bare = not has_desc
        # else: continuation of the previous description
    return stems


def pr_gate_dossier(root: Path, value: str) -> Path:
    """The dossier file of one `--dossier` VALUE, for the PR gate, the diagram gate and plain validation. A VALUE that
    names a file (absolute, or relative to the working directory) is read as given; an ID resolves in ROOT and in its
    main checkout (`driver_common.resolve_dossier`): in local mode a build worktree holds no `.discovery/`. ROOT comes
    first, so its own copy wins a tie. Raises dc.Surprise."""
    if value.endswith(".md") or os.sep in value:
        if not os.path.isfile(value):
            raise dc.Surprise(f"no dossier file at {value}")
        return Path(value).resolve()
    return Path(dc.resolve_dossier(str(root), value, also=(dc.main_checkout(str(root)),))).resolve()


def find_dossier(root: Path, value: str | None) -> tuple[Path | None, str]:
    """(`pr_gate_dossier`, "") or (None, why there is none), for a reader that only notes a missing dossier."""
    if not value:
        return None, ""
    try:
        return pr_gate_dossier(root, value), ""
    except dc.Surprise as exc:
        return None, str(exc)


def dossier_checkout(path: Path) -> Path | None:
    """The checkout of a `<tree>/.discovery/dossiers/<file>` PATH; None for a file kept anywhere else."""
    if path.parent.name == "dossiers" and path.parent.parent.name == ".discovery":
        return path.parents[2]
    return None


def dossier_new_diagrams(root: Path, dossier_id: str | None) -> list[str]:
    """Stems the dossier's `Diagrams new:` line lists; [] for `none`, no dossier or no line (an older dossier has none)."""
    path, _ = find_dossier(root, dossier_id)
    if not path:
        return []
    m = DIAGRAMS_NEW_RE.search(path.read_text())
    return parse_diagrams_new(m.group(1)) if m else []


def diagram_anchor_index(arch: Path) -> dict[str, set[str]]:
    """{diagram stem: repo paths its evidence anchors (tier source) point at}; non-graph JSON is skipped."""
    out: dict[str, set[str]] = {}
    for f in sorted(arch.glob("*.json")):
        try:
            g = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(g, dict) or not isinstance(g.get("nodes"), list):
            continue
        paths: set[str] = set()
        for part in list(g["nodes"]) + list(g.get("edges") or []):
            if not isinstance(part, dict):
                continue
            for ev in part.get("evidence") or []:
                if isinstance(ev, dict) and ev.get("tier") == "source" and isinstance(ev.get("path"), str):
                    paths.add(ev["path"])
        out[f.stem] = paths
    return out


def diagram_base(stem: str) -> str:
    """`seq-x.2` is block 2 of diagram `seq-x`."""
    return re.sub(r"\.\d+$", "", stem)


def parse_diagrams_affected(value: str) -> list[str]:
    """Stems of a `Diagrams affected:` value. `none`, bare or with a reason (`none \u2014 <why>`, whose reason may hold commas), is []; a
    list is `stem, stem`, each piece optionally followed by ` \u2014 <what>`."""
    v = value.strip().strip("`").strip()
    if not v or re.match(r"none\b", v, re.I):
        return []
    out: list[str] = []
    for piece in v.split(","):
        head = _DESC_SEP_RE.split(piece.strip(), maxsplit=1)[0].strip().strip("`").strip()
        head = re.sub(r"\.(json|md)$", "", head)
        if head and head.lower() != "none" and _STEM_TOKEN_RE.match(head):
            out.append(head)
    return out


def diagrams_none_reason(value: str) -> str:
    """The reason after `none \u2014` / `none -` of a `Diagrams affected:` / `Diagrams new:` value; "" for a bare `none` or a list (an older
    dossier: the diagram author then supplies the reason in parts.json)."""
    m = re.match(r"\s*`?none`?\s*(?:\u2014|\u2013|--|-|:)\s*(.+?)\s*$", value, re.I)
    return m.group(1) if m else ""


def dossier_diagrams(root: Path, dossier_id: str | None) -> tuple[list[str] | None, str]:
    """(stems the dossier's `Diagrams affected:` line lists, note). None = no dossier or no line; [] = `none`."""
    if not dossier_id:
        return None, ""
    path, why = find_dossier(root, dossier_id)
    if not path:
        return None, f"diagram gate: {why}; its `Diagrams affected:` line was not read"
    m = DIAGRAMS_AFFECTED_RE.search(path.read_text())
    if not m:
        return None, f"diagram gate: {path.name} has no `Diagrams affected:` line"
    return parse_diagrams_affected(m.group(1)), ""


DRAFTABLE_VIEWS = ("c1", "c4", "seq")


def _dossier_line(root: Path, dossier_id: str | None, rx) -> str | None:
    path, _ = find_dossier(root, dossier_id)
    if not path:
        return None
    m = rx.search(path.read_text())
    return m.group(1) if m else None


def affected_diagrams_stage3(root: Path, base: str, dossier_id: str | None = None) -> dict:
    """The existing docs/architecture diagrams a change touches, for the stage-3 visual review (the "affected" part).

    The dossier's `Diagrams affected:` stems that exist in docs/architecture, plus every diagram whose source evidence anchors point
    into a file `git diff --name-only base...HEAD` lists (the contract and stub commits; the same anchor index and the same rule as
    the Phase 9 diagram gate). Each entry: stem, view, why (`dossier` and/or `anchors <path>`), draftable (a seq, c1 or c4 diagram with
    a plain stem: the author drafts its update; any other, like a c3 or a block file `seq-x.2`, can only be answered `unchanged`).
    Also the dossier's new stems and the reason an older or newer dossier gives after `none \u2014`."""
    arch = root / "docs" / "architecture"
    index = diagram_anchor_index(arch) if arch.is_dir() else {}
    out: dict = {"architecture": bool(index), "affected": [], "new": dossier_new_diagrams(root, dossier_id), "note": ""}
    aff_line = _dossier_line(root, dossier_id, DIAGRAMS_AFFECTED_RE)
    new_line = _dossier_line(root, dossier_id, DIAGRAMS_NEW_RE)
    out["affected_none_reason"] = diagrams_none_reason(aff_line) if aff_line is not None else ""
    out["new_none_reason"] = diagrams_none_reason(new_line) if new_line is not None else ""
    if not index:
        out["note"] = "no docs/architecture/*.json in this repository"
        return out
    try:
        changed = set(git_out(root, "diff", "--name-only", f"{base}...HEAD").splitlines())
    except RuntimeError as exc:
        changed = set()
        out["note"] = f"cannot list the diff against {base}: {exc}"
    code_changed = {p for p in changed if not p.startswith("docs/architecture/")}
    why: dict[str, list[str]] = {}
    for stem in parse_diagrams_affected(aff_line or ""):
        if stem in index:
            why.setdefault(stem, []).append("dossier")
    for stem, paths in sorted(index.items()):
        for path in sorted(paths & code_changed):
            why.setdefault(stem, []).append("anchors " + path)
    for stem in sorted(why):
        try:
            view = json.loads((arch / f"{stem}.json").read_text()).get("view")
        except (OSError, ValueError, AttributeError):
            view = None
        out["affected"].append({"stem": stem, "view": view, "why": why[stem],
                                "draftable": view in DRAFTABLE_VIEWS and "." not in stem})
    return out


def stage3_settlements(root: Path, dossier_id: str | None) -> tuple[dict[str, str], set[str]]:
    """({stem: reason} the stage-3 review settled as `unchanged`, {stems} with a draft of the existing diagram) of a dossier's
    `.discovery/visual-review/<ID>/` (parts.json and arch/*.json with meta.updates_existing), in ROOT or else in the dossier's
    checkout. Empty when there was no stage-3 review."""
    if not dossier_id:
        return {}, set()
    path, _ = find_dossier(root, dossier_id)
    if path:
        found = re.match(r"W-\d+", path.name)
        dossier_id = found.group(0) if found else dossier_id
    vdir = root / ".discovery" / "visual-review" / dossier_id
    home = dossier_checkout(path) if path else None
    if home and not vdir.is_dir():
        vdir = home / ".discovery" / "visual-review" / dossier_id
    unchanged: dict[str, str] = {}
    drafts: set[str] = set()
    try:
        parts = json.loads((vdir / "parts.json").read_text())
        for u in parts.get("unchanged") or []:
            if isinstance(u, dict) and isinstance(u.get("stem"), str):
                unchanged[u["stem"]] = str(u.get("reason") or "")
    except (OSError, ValueError, AttributeError):
        pass
    for f in sorted((vdir / "arch").glob("*.json")) if (vdir / "arch").is_dir() else []:
        try:
            g = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(g, dict) and isinstance(g.get("meta"), dict) and g["meta"].get("updates_existing") is True:
            drafts.add(f.stem)
    return unchanged, drafts


def flow_coverage_gate(root: Path, base: str, run=None) -> tuple[list[str], list[str]]:
    """(problems, notes) of the flow-coverage part of the diagram gate (Phase 9). Always runs.

    A repository with no docs/architecture/seq-*.json: one SKIP note. Otherwise ``flow_coverage.py --repo ROOT
    --changed BASE --json`` runs; each new uncovered, non-exempt entry point in a changed file is a problem that says
    to anchor it in a seq diagram or exempt it with a `why`. A run that fails (exit 2, a crash, unreadable JSON) is a
    problem. ``run(root, base) -> (exit code, stdout)`` is the test seam."""
    if not list((root / "docs" / "architecture").glob("seq-*.json")):
        return [], ["SKIP flow-coverage: no docs/architecture/seq-*.json in this repository"]
    if run is None:
        def run(repo: Path, ref: str) -> tuple[int, str]:
            script = Path(__file__).resolve().parent / "flow_coverage.py"
            q = subprocess.run([sys.executable, str(script), "--repo", str(repo), "--changed", ref, "--json"],
                               capture_output=True, text=True)
            return q.returncode, q.stdout if q.returncode in (0, 1) else (q.stderr + q.stdout).strip()
    try:
        rc, out = run(root, base)
        if rc not in (0, 1):
            raise RuntimeError(f"flow_coverage.py exit {rc}: {' '.join(out.split())[:200]}")
        rep = json.loads(out)
        entries = {e["entry"]: e for e in rep.get("entries", [])}
        failing = [entries.get(k) or {"entry": k, "path": k.split("::")[0], "line": 0} for k in rep.get("failing", [])]
        return [f"diagram gate: new entry point {e['entry']} ({e['path']}:{e['line']}) has no sequence diagram; add a "
                "docs/architecture/seq-*.json that anchors it (`path:line`), or exempt it with a `why` in "
                "docs/architecture/flow-coverage.json" for e in failing], []
    except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
        return [f"diagram gate: flow-coverage could not run: {str(exc)[:200]}"], []


def diagram_gate_run(root: Path, base: str, dossier_id: str | None = None, pr_text: str | None = None,
                     check=None, fc_run=None) -> tuple[list[str], list[str]]:
    """(problems, notes) for the diagram gate. A problem (DEFECT) fails Phase 9; a note is printed as is
    (``REVIEW:`` lines are notes that ask for an action).

    (a) ``vr_mermaid.py check docs/architecture`` must pass (a block that differs from its JSON, or an
    unmarked Mermaid block, is a DEFECT); the repository with no docs/architecture JSON gets a SKIP line.
    (b) Every diagram whose source evidence anchors point into a file this branch changed
    (``git diff --name-only base...HEAD``), and whose own JSON the branch did not touch, is listed as
    ``REVIEW: <diagram> anchors <path>``: update the JSON and sync, or say in the PR description why it holds.
    (c) A diagram the dossier's ``Diagrams affected:`` line lists and the branch did not touch is a DEFECT
    when ``pr_text`` is given and does not mention it, else a REVIEW line.
    (d) A stem the dossier's ``Diagrams new:`` line lists with no ``docs/architecture/<stem>.json`` (or
    ``<stem>.N.json`` block) on the branch is a DEFECT once ``pr_text`` is given, unless it says
    ``Diagram <stem> not added: <why>``; without ``pr_text`` it is a REVIEW line. ``check`` is the test seam.
    (e) Flow coverage: a new uncovered entry point in a changed file is a DEFECT; see ``flow_coverage_gate``."""
    problems: list[str] = []
    notes: list[str] = []
    arch = root / "docs" / "architecture"
    index = diagram_anchor_index(arch) if arch.is_dir() else {}
    new_stems = dossier_new_diagrams(root, dossier_id)
    missing_new = [st for st in new_stems
                   if not (arch / f"{st}.json").is_file() and not any(arch.glob(f"{st}.[0-9]*.json"))]

    def settle_new() -> None:
        for st in missing_new:
            if pr_text is not None and f"Diagram {st} not added:" in pr_text:
                notes.append(f"diagram gate: new diagram {st} not added, PR description says why")
            elif pr_text is not None:
                problems.append(f"diagram gate: the dossier lists new diagram {st} (`Diagrams new:`) and docs/architecture/{st}.json "
                                f"is not on the branch; add it, or write `Diagram {st} not added: <why>` in the PR description")
            else:
                notes.append(f"REVIEW: dossier lists new diagram {st} and docs/architecture/{st}.json is not on the branch")

    if not index:
        settle_new()
        fp, fn = flow_coverage_gate(root, base, fc_run)
        return problems + fp, ["SKIP diagram gate: no docs/architecture/*.json in this repository"] + notes + fn
    if check is None:
        def check(repo: Path) -> tuple[int, str]:
            script = Path(__file__).resolve().parent / "vr_mermaid.py"
            p = subprocess.run([sys.executable, str(script), "check", "docs/architecture"], cwd=str(repo),
                               capture_output=True, text=True)
            return p.returncode, (p.stdout + p.stderr).strip()
    rc, out = check(root)
    if rc != 0:
        first = "; ".join(out.splitlines()[:3]) if out else f"exit {rc}"
        problems.append(f"diagram gate: vr_mermaid.py check docs/architecture failed ({first}). "
                        "Fix: a block that differs only in anchor line numbers: `vr_mermaid.py adopt-anchors docs/architecture`; "
                        "any other difference: edit the diagram's JSON, run `vr_mermaid.py sync docs/architecture`; commit")
    try:
        changed = set(git_out(root, "diff", "--name-only", f"{base}...HEAD").splitlines())
    except RuntimeError as exc:
        problems.append(f"diagram gate: cannot list the branch diff against {base}: {exc}")
        return problems, notes
    touched_bases = {diagram_base(Path(p).stem) for p in changed
                     if p.startswith("docs/architecture/") and p.endswith((".json", ".md"))}
    code_changed = {p for p in changed if not p.startswith("docs/architecture/")}
    unchanged3, drafts3 = stage3_settlements(root, dossier_id)
    named = find_dossier(root, dossier_id)[0]
    found = re.match(r"W-\d+", named.name) if named else None
    promote_id = found.group(0) if found else dossier_id

    def settled(stem: str, what: str) -> bool:
        """A REVIEW the stage-3 visual review already answered: `unchanged` (the owner saw the statement) or an approved draft."""
        if stem in unchanged3:
            notes.append(f"SETTLED at stage 3: diagram {stem} unchanged: {unchanged3[stem]}")
            return True
        if stem in drafts3:
            notes.append(f"REVIEW: {stem} {what}; the owner approved an update at stage 3: apply it "
                         f"(`vr_promote.py --dossier-id {promote_id} --stem {stem} --repo .`; DIVERGED, STALE-ANCHOR or STALE-APPROVAL "
                         "means the code moved since: the owner approves the updated draft again)")
            return True
        return False

    seen_review: set[str] = set()
    for stem, paths in sorted(index.items()):
        if diagram_base(stem) in touched_bases:
            continue
        hit = sorted(paths & code_changed)
        if not hit:
            continue
        seen_review.add(stem)
        if not settled(stem, f"anchors {hit[0]}"):
            notes.extend(f"REVIEW: {stem} anchors {path}" for path in hit)
    stale = []
    listed, note = dossier_diagrams(root, dossier_id)
    if note:
        notes.append(note)
    for stem in listed or []:
        if stem not in index and not any(diagram_base(k) == stem for k in index):
            notes.append(f"REVIEW: dossier lists diagram {stem}, which is not in docs/architecture")
        elif diagram_base(stem) not in touched_bases:
            stale.append(stem)
    for stem in stale:
        if stem in seen_review:
            continue
        if settled(stem, "is listed as affected and the branch did not modify it"):
            continue
        if pr_text is not None and stem not in pr_text:
            problems.append(f"diagram gate: the dossier lists diagram {stem} as affected, the branch did not modify it "
                            "and the PR description does not say why it still holds")
        else:
            notes.append(f"REVIEW: dossier lists diagram {stem} as affected and the branch did not modify it")
    settle_new()
    fp, fn = flow_coverage_gate(root, base, fc_run)
    problems += fp
    notes += fn
    if not any(n.startswith("REVIEW") for n in notes) and not problems:
        notes.append("diagram gate: vr_mermaid.py check passes; no diagram anchors a changed file without being updated")
    return problems, notes


def run_diagram_gate(root: Path, base: str, dossier_id: str | None = None, pr_body: str | None = None) -> int:
    pr_text = None
    if pr_body:
        try:
            pr_text = Path(pr_body).read_text()
        except OSError as exc:
            print(f"DEFECT  --pr-body {pr_body}: {exc}")
            return 1
    problems, notes = diagram_gate_run(root, base, dossier_id, pr_text)
    for n in notes:
        print(n)
    for p in problems:
        print(f"DEFECT  {p}")
    return 1 if problems else 0


def selftest_diagram_gate() -> bool:
    print("\n--- selftest: the diagram gate (check, anchors into changed files, dossier line) ---")
    fails: list[str] = []

    def ok(name: str, cond: bool, detail: object = "") -> None:
        if not cond:
            fails.append(f"{name} {detail}")

    def git(d: Path, *a: str) -> None:
        subprocess.run(["git", "-C", str(d), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                       check=True, capture_output=True)

    def graph(path: str) -> str:
        return json.dumps({"nodes": [{"id": "n", "label": "N", "kind": "class",
                                      "evidence": [{"tier": "source", "path": path, "line": 1}, {"tier": "inferred", "note": "x"}]}],
                           "edges": []})

    passes = lambda repo: (0, "")  # noqa: E731
    fails_check = lambda repo: (1, "c4-a.md: block differs from c4-a.json")  # noqa: E731

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        git(d, "init", "-q", "-b", "main")
        (d / "src").mkdir()
        (d / "src" / "a.rs").write_text("")
        (d / "src" / "b.rs").write_text("")
        p, n = diagram_gate_run(d, "main", None, None, passes)
        ok("no docs/architecture: visible skip", not p and n and n[0].startswith("SKIP diagram gate"), (p, n))
        arch = d / "docs" / "architecture"
        arch.mkdir(parents=True)
        (arch / "c4-a.json").write_text(graph("src/a.rs"))
        (arch / "seq-b.1.json").write_text(graph("src/b.rs"))
        (arch / "seq-b.2.json").write_text(graph("src/other.rs"))
        (arch / "seq-c.json").write_text(graph("src/c.rs"))
        (arch / "manifest.json").write_text('{"schema": "x"}')
        (arch / "broken.json").write_text("{nope")
        (d / ".discovery" / "dossiers").mkdir(parents=True)
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "base")
        git(d, "branch", "-q", "base")
        git(d, "checkout", "-q", "-b", "work")

        p, n = diagram_gate_run(d, "base", None, None, passes)
        ok("an unchanged branch is clean", not p and not any(x.startswith("REVIEW") for x in n), (p, n))
        (d / "src" / "a.rs").write_text("fn a() {}\n")
        (d / "src" / "b.rs").write_text("fn b() {}\n")
        git(d, "commit", "-qam", "code")
        p, n = diagram_gate_run(d, "base", None, None, passes)
        ok("anchored changed files give REVIEW lines", not p and "REVIEW: c4-a anchors src/a.rs" in n and "REVIEW: seq-b.1 anchors src/b.rs" in n, (p, n))
        p, n = diagram_gate_run(d, "base", None, None, fails_check)
        ok("a failing check is a DEFECT", len(p) == 1 and "vr_mermaid.py check" in p[0], p)

        # editing a block's JSON clears the REVIEW for the diagram and its sibling blocks
        (arch / "seq-b.2.json").write_text(graph("src/other.rs") + "\n")
        (arch / "c4-a.json").write_text(graph("src/a.rs") + "\n")
        git(d, "commit", "-qam", "diagrams")
        p, n = diagram_gate_run(d, "base", None, None, passes)
        ok("a modified diagram needs no REVIEW", not p and not any(x.startswith("REVIEW") for x in n), (p, n))

        # the dossier line
        (d / ".discovery" / "dossiers" / "W-001-x.md").write_text("# T\n\n## Approach\n\nx\nDiagrams affected: c4-a, seq-c\n")
        p, n = diagram_gate_run(d, "base", "W-001", None, passes)
        ok("a listed untouched diagram is REVIEW without PR text", not p and "REVIEW: dossier lists diagram seq-c as affected and the branch did not modify it" in n, (p, n))
        p, n = diagram_gate_run(d, "base", "W-001", "Nothing else changed.", passes)
        ok("with PR text that is silent, a DEFECT", len(p) == 1 and "seq-c" in p[0], (p, n))
        p, n = diagram_gate_run(d, "base", "W-001", "seq-c still holds: only a comment moved.", passes)
        ok("PR text that explains the diagram clears it", not p, (p, n))
        (d / ".discovery" / "dossiers" / "W-001-x.md").write_text("Diagrams affected: none\n")
        p, n = diagram_gate_run(d, "base", "W-001", None, passes)
        ok("`none` lists nothing", not p, (p, n))
        p, n = diagram_gate_run(d, "no-such-ref", None, None, passes)
        ok("unknown base fails", len(p) == 1 and "cannot list the branch diff" in p[0], p)

        # the `Diagrams new:` line
        ok("parse: none", parse_diagrams_new("none") == [] and parse_diagrams_new("") == [])
        ok("parse: stem with description", parse_diagrams_new("seq-x \u2014 the flow") == ["seq-x"])
        ok("parse: comma list with descriptions and a comma inside one",
           parse_diagrams_new("seq-x \u2014 a, b and c, seq-y \u2014 d, c1-ext") == ["seq-x", "seq-y", "c1-ext"],
           parse_diagrams_new("seq-x \u2014 a, b and c, seq-y \u2014 d, c1-ext"))
        ok("parse: bare list and backticks", parse_diagrams_new("`seq-x.json`, seq-y") == ["seq-x", "seq-y"])
        (d / ".discovery" / "dossiers" / "W-002-n.md").write_text(
            "## Approach\n\nx\nDiagrams affected: none\nDiagrams new: seq-new \u2014 a to b, seq-c \u2014 exists\n")
        p, n = diagram_gate_run(d, "base", "W-002", None, passes)
        ok("a missing new diagram is REVIEW without PR text", not p and "REVIEW: dossier lists new diagram seq-new and docs/architecture/seq-new.json is not on the branch" in n, (p, n))
        p, n = diagram_gate_run(d, "base", "W-002", "Nothing about it.", passes)
        ok("with silent PR text a missing new diagram is a DEFECT", len(p) == 1 and "seq-new" in p[0], (p, n))
        p, n = diagram_gate_run(d, "base", "W-002", "Diagram seq-new not added: no new flow after all.", passes)
        ok("`Diagram <stem> not added: why` clears it", not p, (p, n))
        (arch / "seq-new.json").write_text(graph("src/a.rs"))
        git(d, "add", "-A")
        git(d, "commit", "-qm", "new diagram")
        p, n = diagram_gate_run(d, "base", "W-002", "x", passes)
        ok("an added new diagram passes", not p and not any("seq-new" in x for x in n), (p, n))
        (d / ".discovery" / "dossiers" / "W-002-n.md").write_text("Diagrams new: none\n")
        p, n = diagram_gate_run(d, "base", "W-002", "x", passes)
        ok("`Diagrams new: none` lists nothing", not p, (p, n))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_diagram_gate(d, "no-such-ref")
        ok("run_diagram_gate exits 1 on a defect", rc == 1 and "DEFECT" in buf.getvalue(), buf.getvalue())

        # the flow-coverage gate (a fake flow_coverage run: the real one has its own selftest)
        def fake(failing, rc=1, entries=None):
            ents = entries if entries is not None else [
                {"entry": "src/a.rs::main", "path": "src/a.rs", "line": 3, "status": "covered", "exempt": False},
                {"entry": "src/b.rs::serve_x_requests", "path": "src/b.rs", "line": 9, "status": "uncovered", "exempt": False}]
            return lambda repo, ref: (rc, json.dumps({"entries": ents, "failing": failing, "review": []}))
        bad = fake(["src/b.rs::serve_x_requests"])
        good = fake([], rc=0, entries=[{"entry": "src/a.rs::main", "path": "src/a.rs", "line": 3, "status": "covered", "exempt": False}])
        crash = lambda repo, ref: (2, "flow-coverage: config error: exemption has no `why`")  # noqa: E731
        (d / ".discovery" / "dossiers" / "W-003-f.md").write_text("Diagrams affected: none\n")
        p, n = diagram_gate_run(d, "base", "W-003", "x", passes, bad)
        ok("flow gate: an uncovered entry is a DEFECT that says what to do",
           len(p) == 1 and "src/b.rs:9" in p[0] and "seq" in p[0] and "`why`" in p[0], (p, n))
        p, n = diagram_gate_run(d, "base", "W-003", "x", passes, good)
        ok("flow gate: all covered is clean", not p, (p, n))
        p, n = diagram_gate_run(d, "base", "W-003", "x", passes, crash)
        ok("flow gate: a crash is a problem", len(p) == 1 and "could not run" in p[0], (p, n))
        (d / "docs" / "architecture" / "seq-b.1.json").rename(d / "docs" / "architecture" / "b-1.json")
        for nm in ("seq-b.2.json", "seq-c.json", "seq-new.json"):
            (d / "docs" / "architecture" / nm).rename(d / "docs" / "architecture" / ("x-" + nm))
        p, n = diagram_gate_run(d, "base", "W-003", "x", passes, bad)
        ok("flow gate: no seq diagram is a SKIP note", not [x for x in p if "flow-coverage" in x] and "SKIP flow-coverage: no docs/architecture/seq-*.json in this repository" in n, (p, n))

    # stage 3: bare `none`, `none \u2014 <why>` and lists parse; the reason is read when given
    ok("affected: bare none", parse_diagrams_affected("none") == [] and diagrams_none_reason("none") == "")
    ok("affected: none with a reason holding commas", parse_diagrams_affected("none \u2014 only a helper, no flow") == []
       and diagrams_none_reason("none \u2014 only a helper, no flow") == "only a helper, no flow")
    ok("affected: list with descriptions", parse_diagrams_affected("c4-a, seq-b \u2014 the boot flow") == ["c4-a", "seq-b"])
    # the stage-3 gate: an `unchanged` statement or an approved draft settles a REVIEW line
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        git(d, "init", "-q", "-b", "main")
        (d / "src").mkdir()
        (d / "src" / "a.rs").write_text("")
        (d / "src" / "b.rs").write_text("")
        arch = d / "docs" / "architecture"
        arch.mkdir(parents=True)
        (arch / "c4-a.json").write_text(graph("src/a.rs").replace('"nodes"', '"view": "c4", "nodes"'))
        (arch / "c4-b.json").write_text(graph("src/b.rs").replace('"nodes"', '"view": "c4", "nodes"'))
        git(d, "add", "-A")
        git(d, "commit", "-qm", "base")
        git(d, "branch", "base")
        (d / "src" / "a.rs").write_text("x")
        (d / "src" / "b.rs").write_text("x")
        git(d, "add", "-A")
        git(d, "commit", "-qm", "change")
        (d / ".discovery" / "dossiers").mkdir(parents=True)
        (d / ".discovery" / "dossiers" / "W-007-x.md").write_text("## Approach\nDiagrams affected: c4-a\nDiagrams new: none \u2014 no new flow\n")
        info = affected_diagrams_stage3(d, "base", "W-007")
        ok("stage3 affected: dossier stem plus anchored diagram", [a["stem"] for a in info["affected"]] == ["c4-a", "c4-b"]
           and info["affected"][0]["draftable"] and info["new_none_reason"] == "no new flow", info)
        p, n = diagram_gate_run(d, "base", "W-007", None, passes)
        ok("no stage 3 answer: both are REVIEW lines", sum(x.startswith("REVIEW") for x in n) >= 2, n)
        vr = d / ".discovery" / "visual-review" / "W-007"
        (vr / "arch").mkdir(parents=True)
        (vr / "parts.json").write_text(json.dumps({"unchanged": [{"stem": "c4-a", "reason": "only a body moved"}]}))
        (vr / "arch" / "c4-b.json").write_text(json.dumps({"view": "c4", "meta": {"updates_existing": True}, "nodes": []}))
        p, n = diagram_gate_run(d, "base", "W-007", None, passes)
        ok("stage 3 unchanged settles c4-a", any(x.startswith("SETTLED at stage 3: diagram c4-a unchanged") for x in n)
           and not any(x == "REVIEW: c4-a anchors src/a.rs" for x in n), n)
        ok("stage 3 draft: apply the approved update", any(x.startswith("REVIEW: c4-b") and "approved an update at stage 3" in x for x in n), n)
        ok("stage 3 settlements read back", stage3_settlements(d, "W-007") == ({"c4-a": "only a body moved"}, {"c4-b"}))
        # the pre-fanout parts check: only a review that wrote parts.json is held to it
        class _G:  # the real vr_graph is imported inside the function under test
            pass
        import vr_graph as _vg
        ok("parts check: missing parts are problems", len(_visual_review_parts_problems(d, d, "W-007", _vg)) >= 3,
           _visual_review_parts_problems(d, d, "W-007", _vg))
        ok("parts check: no parts.json is not flagged (old review)", _visual_review_parts_problems(d, d, "W-404", _vg) == [])

    for f in fails:
        print("FAIL  " + f)
    print(f"{'PASS' if not fails else 'FAIL'} — diagram gate {'behaves' if not fails else 'misbehaves'}")
    return not fails


def selftest_dossier_lookup() -> bool:
    """--pr-gate, plain --dossier, --pre-fanout, --diagram-gate and --branch-rule from a build worktree with no `.discovery/`: an ID
    resolves in the main checkout, a path is read as given. A line only that dossier holds proves which file was read."""
    print("\n--- selftest: the gates and validation find their dossier ---")
    if not shutil.which("git"):
        print("SKIP  git not found; the PR gate scenario was not run")
        return True
    ok = True

    def case(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + "dossier lookup: " + name + ("" if cond else f"\n{detail}"))
        ok = ok and cond

    with tempfile.TemporaryDirectory() as tmp:
        main_tree, wt = Path(tmp) / "main", Path(tmp) / "wt"
        main_tree.mkdir()

        def git(*a: str) -> None:
            subprocess.run(["git", "-C", str(main_tree), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                           check=True, capture_output=True)

        git("init", "-q", "-b", "main")
        (main_tree / ".gitignore").write_text(".discovery/\n")
        git("add", "-A")
        git("commit", "-qm", "base")
        git("worktree", "add", "-q", "-b", "work", str(wt))
        dd = main_tree / ".discovery" / "dossiers"
        dd.mkdir(parents=True)
        dossier = dd / "W-014-flush.md"
        dossier.write_text(GOOD_DOSSIER.replace("## Build log\n", "## Build log\n\n- MOVED-CRITERION: 3 → W-020\n", 1))
        body = Path(tmp) / "pr.md"
        body.write_text("A change.\n")

        def gate(value: str) -> str:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                try:
                    main(["--root", str(wt), "--pr-gate", "--dossier", value, "--base", "main", "--pr-body", str(body)])
                except Exception as exc:  # a crash is a failed case, not a failed selftest run
                    print(f"CRASH {type(exc).__name__}: {exc}")
            return buf.getvalue()

        got = gate("W-014")
        case("an ID resolves to the main checkout's dossier", "[moved-criterion]" in got or "MOVED-CRITERION" in got, got)
        got = gate(str(dossier))
        case("an absolute dossier path is read as given", "MOVED-CRITERION" in got and "CRASH" not in got, got)
        got = gate(os.path.relpath(dossier))
        case("a relative dossier path is read as given", "MOVED-CRITERION" in got, got)
        got = gate(str(dd / "W-099-none.md"))
        case("a path with no file is a defect that names it", "DEFECT" in got and "W-099-none.md" in got and "CRASH" not in got, got)
        got = gate("W-099")
        case("an unknown ID is a defect", "DEFECT" in got and "W-099" in got, got)

        def run(*argv: str) -> str:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                try:
                    main(["--root", str(wt), *argv])
                except Exception as exc:
                    print(f"CRASH {type(exc).__name__}: {exc}")
            return buf.getvalue()

        for label, value in (("an ID", "W-014"), ("an absolute path", str(dossier))):
            got = run("--dossier", value)
            case(f"plain --dossier takes {label}", "checked 1 dossier(s)" in got, got)
        got = run("--dossier", "W-099")
        case("plain --dossier: an unknown ID is a defect", "DEFECT" in got and "W-099" in got and "CRASH" not in got, got)

        # --pre-fanout from the worktree runs as it does from the main checkout: that root, this worktree
        seen: list = []
        real = globals()["check_pre_fanout"]
        globals()["check_pre_fanout"] = lambda *a: seen.append(a) or 0
        other = Path(tmp) / "other"
        git("worktree", "add", "-q", "-b", "other", str(other))
        theirs = other / ".discovery" / "dossiers" / "W-014-flush.md"
        theirs.parent.mkdir(parents=True)
        theirs.write_text(dossier.read_text())
        try:
            got = run("--dossier", "W-014", "--pre-fanout")
            case("--pre-fanout takes the dossier's checkout as root and --root as the worktree",
                 seen == [(dossier.resolve(), main_tree.resolve(), wt.resolve())], f"{seen}\n{got}")
            seen.clear()
            got = run("--root", str(main_tree), "--dossier", str(theirs), "--pre-fanout")
            case("--pre-fanout from the main checkout never passes it as the build worktree",
                 seen == [(theirs.resolve(), other.resolve(), None)], f"{seen}\n{got}")
        finally:
            globals()["check_pre_fanout"] = real

        # the diagram gate: the dossier's line and its stage-3 answers both live in the main checkout
        arch = wt / "docs" / "architecture"
        arch.mkdir(parents=True)
        (arch / "c4-a.json").write_text(json.dumps({"nodes": [], "edges": []}))
        dossier.write_text(GOOD_DOSSIER.replace("## Build log", "Diagrams affected: c4-a, c4-zz\n\n## Build log", 1))
        vr = main_tree / ".discovery" / "visual-review" / "W-014"
        vr.mkdir(parents=True)
        (vr / "parts.json").write_text(json.dumps({"unchanged": [{"stem": "c4-a", "reason": "only a body moved"}]}))
        for label, value in (("an ID", "W-014"), ("an absolute path", str(dossier))):
            got = run("--diagram-gate", "--base", "main", "--dossier", value)
            case(f"the diagram gate takes {label}: the dossier's line is read", "dossier lists diagram c4-zz" in got, got)
            case(f"the diagram gate takes {label}: the stage-3 answer is found",
                 "SETTLED at stage 3: diagram c4-a unchanged" in got, got)
        got = run("--diagram-gate", "--base", "main", "--dossier", "W-099")
        case("the diagram gate says an unknown ID was not read", "W-099" in got and "was not read" in got, got)

        # --branch-rule: the answer is read from that dossier, and no dossier is never a "no"
        dossier.write_text(dossier.read_text().replace("## Acceptance criteria\n",
                                                       "## Acceptance criteria\n\n- A failed flush is retried once.\n", 1))
        for label, value in (("an ID", "W-014"), ("an absolute path", str(dossier))):
            got = run("--branch-rule", "--dossier", value)
            case(f"--branch-rule takes {label}", "DECISION: yes" in got, got)
        for label, extra in (("an unknown ID", ["--dossier", "W-099"]), ("no --dossier", [])):
            got = run("--branch-rule", *extra)
            case(f"--branch-rule with {label} says why and gives no answer",
                 "DEFECT" in got and "DECISION:" not in got, got)

        # committed mode: with build logs of equal length, --root's own copy is the one read
        own = wt / ".discovery" / "dossiers"
        own.mkdir(parents=True)
        (own / "W-014-flush.md").write_text(dossier.read_text().replace("c4-zz", "c4-own"))
        got = run("--diagram-gate", "--base", "main", "--dossier", "W-014")
        case("--root's copy wins a tie with the main checkout's", "c4-own" in got and "c4-zz" not in got, got)
    return ok


def run_pr_gate(root: Path, base: str, dossier_id: str, pr_body: str,
                tests_head: str | None = None, tests_body: str | None = None) -> int:
    """Phase 9, before the PR is marked ready: the PR-time checks of plan_gates.py on the dossier and the description.
    It also records the size it measured in the build log (`SIZE: built ...`), a record and never a rule:
    `plan_gates.py size` reads it to tell a later plan what the estimates of this repository came to."""
    rep = Report()
    try:
        path = pr_gate_dossier(root, dossier_id)
        dossier_text = path.read_text()
        fm, body, _ = split_front_matter(dossier_text)
        text = Path(pr_body).read_text()
        tests_text = Path(tests_body).read_text() if tests_body else None
        problems = plan_gates.pr_problems(str(root), base, "HEAD", fm, sections(body), text, tests_head, tests_text,
                                          dossier_text=dossier_text)
        size = plan_gates.built_line(str(root), base, "HEAD", fm, sections(body))
    except Exception as exc:
        print(f"DEFECT  --pr-gate: {exc}")
        return 1
    if size:
        import dossier_edit
        print(f"{size} ({dossier_edit.log_or_say(str(path), [size])})")
    for msg in problems:
        rep.defect(f"{fm.get('id') or dossier_id} PR", f"[pr-gate] {msg}")
    return rep.emit()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--root", default=".", help="repository root (default: .)")
    ap.add_argument("--dossier", help="one dossier, e.g. W-014, or its file path")
    ap.add_argument("--adr", help="one ADR ID, e.g. ADR-0007")
    ap.add_argument("--all", action="store_true", help="every dossier and ADR")
    ap.add_argument(
        "--write-index",
        action="store_true",
        help="regenerate docs/adr/index.md and exit",
    )
    ap.add_argument(
        "--finalize-ids",
        action="store_true",
        help="renumber this branch's colliding ADR, LRN and dossier ids after "
        "the sync merge; requires --base",
    )
    ap.add_argument(
        "--base",
        metavar="REF",
        help="the ref this branch syncs against, e.g. origin/development "
        "(used by --finalize-ids, and by the dossier checks to catch a blocker "
        "dropped from blocked_by; default for those: origin/HEAD)",
    )
    ap.add_argument(
        "--pre-fanout",
        action="store_true",
        help="check the pre-fan-out obligations for --dossier: the build log "
        "must carry `hooks:` and `contract_review:` (current contract commit SHA, "
        "or skipped — reason) front matter, and record PAYLOAD-LINT: (payload and defect counts) and GATES: "
        "(the CI gate list) lines, and every ### Definitions term of "
        "## Contract must reach a stub file or be in DOSSIER-ONLY-TERMS:",
    )
    ap.add_argument(
        "--worktree",
        help="the worktree X that holds the code, when it is not --root: with --pre-fanout "
        "the stubs, and for a plain --dossier check the tree the dossier's anchors resolve "
        "against (local mode validates the dossier from the main "
        "checkout while the stubs live in X; the dossier's `worktree:` front-"
        "matter field is used when the flag is not given)",
    )
    ap.add_argument(
        "--skip-anchors",
        action="store_true",
        help="do not resolve the dossier's `path:line` anchors in --root: the caller resolves them at the "
        "baseline commit of the build repository (plan_mechanics.py ready --build-repo)",
    )
    ap.add_argument(
        "--c3-gate",
        action="store_true",
        help="the Phase 9 close gate for a Rust repo with docs/architecture/c3-components-*.md: every "
        "touched crate's c3 diagram must agree with cargo-modules (95 percent) and be fresh; "
        "requires --base",
    )
    ap.add_argument(
        "--diagram-gate",
        action="store_true",
        help="the Phase 9 close gate for architecture diagrams: vr_mermaid.py check must pass, and every "
        "diagram anchored in a file the branch changed (and not itself modified) is listed as REVIEW; "
        "--dossier W-NNN adds the dossier's `Diagrams affected:` stems, --pr-body FILE the PR text; "
        "requires --base",
    )
    ap.add_argument(
        "--pr-body",
        metavar="FILE",
        help="with --diagram-gate: the PR description; a diagram the dossier lists but the branch left alone "
        "is a DEFECT when this text does not mention it",
    )
    ap.add_argument(
        "--ready",
        action="store_true",
        help="with --dossier: check as `ready` although the status is still `planned` (plan_mechanics.py ready): the "
        "reviewer-frame answer is then required too",
    )
    ap.add_argument(
        "--pr-gate",
        action="store_true",
        help="the Phase 9 gate before the PR is marked ready: --dossier W-NNN, --base REF and --pr-body FILE; the "
        "why-not-built-in section when the dossier records one and a PR comment for every "
        "MOVED-CRITERION line (plan_gates.py)",
    )
    ap.add_argument(
        "--tests-head",
        metavar="REF",
        help="with --pr-gate under `delivery.tests_pr: stacked`: the tests branch (it carries the functional "
        "change and the tests); the final gate run is checked on base..REF",
    )
    ap.add_argument(
        "--tests-body",
        metavar="FILE",
        help="with --pr-gate and --tests-head: the tests PR's description, read with the functional PR's",
    )
    ap.add_argument(
        "--mode",
        action="store_true",
        help="print which mode .discovery/ is in for --root — local, committed "
        "or conflict (exit 1) — and the gitignore checks that mode relies on",
    )
    ap.add_argument(
        "--normalize-pr",
        action="store_true",
        help="rewrite legacy `pr:` values in --root's .discovery/dossiers/*.md to the canonical URL list, in place "
        "(only the `pr:` line; numbers become URLs through the origin remote)",
    )
    ap.add_argument(
        "--branch-rule",
        action="store_true",
        help="with --dossier: print `DECISION: yes|no` (and the matched words) from the dossier's acceptance "
        "criteria: yes = the change has branches, so Phase 3 draws decision.json (the diagram-author payload's DECISION field)",
    )
    ap.add_argument(
        "--affected-stage3",
        action="store_true",
        help="with --dossier and --base: print the diagram-author payload's AFFECTED field (one `<stem> \u2014 <why>` per existing "
        "docs/architecture diagram the change touches: the dossier's `Diagrams affected:` stems plus the diagrams anchored in files "
        "the contract commit touches), or `none`",
    )
    ap.add_argument(
        "--selftest",
        action="store_true",
        help="check this script against a reference pair",
    )
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    root = Path(args.root).resolve()
    dossier_dir = root / ".discovery" / "dossiers"
    try:
        adr_format, adr_dir = adr_settings(root)
    except repo_profile.ProfileError as exc:
        print(f"DEFECT  {exc}")
        return 1
    envoy_adr = adr_format == "envoy-bin-adr"

    if args.mode:
        return run_mode(root)

    if args.affected_stage3:
        info = affected_diagrams_stage3(root, args.base or "HEAD", args.dossier or None)
        for a in info["affected"]:
            print(f"{a['stem']} \u2014 {'; '.join(a['why'])}")
        if not info["affected"]:
            print("none" + (f" \u2014 {info['note']}" if info["note"] else ""))
        return 0

    if args.branch_rule:
        path, why = find_dossier(root, args.dossier)
        if not path:
            print(f"DEFECT  --branch-rule: {why or 'requires --dossier'}; no DECISION")
            return 1
        words = branch_markers(path.read_text(encoding="utf-8"))
        print("DECISION: " + ("yes" if words else "no") + (" (" + ", ".join(words) + ")" if words else ""))
        return 0

    if args.normalize_pr:
        return normalize_pr_repo(str(root))

    if args.write_index and envoy_adr:
        print("--write-index skipped — disabled by repo profile (adr.format); run `bin/adr index` instead")
        return 0
    if args.write_index:
        adr_dir.mkdir(parents=True, exist_ok=True)
        (adr_dir / "index.md").write_text(render_index(adr_rows(adr_dir)))
        print(f"wrote {adr_dir / 'index.md'}")
        return 0

    if args.c3_gate:
        if not args.base:
            print("DEFECT  --c3-gate requires --base <ref>")
            return 1
        return run_c3_gate(root, args.base)

    if args.diagram_gate:
        if not args.base:
            print("DEFECT  --diagram-gate requires --base <ref>")
            return 1
        return run_diagram_gate(root, args.base, args.dossier, args.pr_body)

    if args.pr_gate:
        if not (args.base and args.dossier and args.pr_body):
            print("DEFECT  --pr-gate requires --dossier, --base <ref> and --pr-body FILE")
            return 1
        return run_pr_gate(root, args.base, args.dossier, args.pr_body, args.tests_head, args.tests_body)

    if args.finalize_ids:
        if not args.base:
            print("DEFECT  --finalize-ids requires --base <ref>")
            return 1
        return run_finalize(root, args.base)

    rep = Report()
    targets_d: list[Path] = []
    targets_a: list[Path] = []

    if args.dossier:
        try:
            targets_d = [pr_gate_dossier(root, args.dossier)]
        except dc.Surprise as exc:
            print(f"DEFECT  {exc}")
            return 1
        if args.pre_fanout:
            worktree = Path(args.worktree).resolve() if args.worktree else None
            home = dossier_checkout(targets_d[0])
            if home and home != root:  # the dossier lives in another checkout than --root
                linked = dc.toplevel(str(root)) not in (None, dc.main_checkout(str(root)))
                return check_pre_fanout(targets_d[0], home, worktree or (root if linked else None))
            return check_pre_fanout(targets_d[0], root, worktree)
    elif args.pre_fanout:
        print("DEFECT  --pre-fanout requires --dossier <ID>")
        return 1
    if args.adr:
        num = args.adr.replace("ADR-", "")
        if envoy_adr:
            num = Path(args.adr).name.removesuffix(".md")
            targets_a = sorted(adr_dir.glob(f"{num}*.md"))
        else:
            targets_a = sorted(adr_dir.glob(f"{num}-*.md"))
        if not targets_a:
            print(f"DEFECT  no ADR matches '{args.adr}' in {adr_dir}")
            return 1
    if args.all or (not args.dossier and not args.adr):
        targets_d = sorted(dossier_dir.glob("*.md")) if dossier_dir.exists() else []
        targets_a = (envoy_adr_targets(root, adr_dir, args.base or default_base(root)) if envoy_adr
                     else adr_targets(adr_dir))
        if envoy_adr:
            skipped = envoy_adr_skipped(root, adr_dir, targets_a)
            if skipped:
                print(f"DEFECT  {adr_dir}: {len(skipped)} ADR file(s) changed since the base were not checked: "
                      f"{', '.join(skipped)}; check each with --adr <id>")
                return 1
        if not targets_d and not targets_a:
            print(f"nothing to check under {dossier_dir} or {adr_dir}")
            return 0

    for p in targets_d:
        rep.merge(validate_dossier(p, root, Path(args.worktree).resolve() if args.worktree else None,
                                   ready=bool(args.ready and args.dossier),
                                   resolve_anchors=not args.skip_anchors))
    check_blocker_removals(root, targets_d, args.base or default_base(root), rep)
    for p in targets_a:
        rep.merge(validate_envoy_adr(p, root) if envoy_adr else validate_adr(p, root))
    if envoy_adr:
        check_envoy_adr_ids(targets_a, rep)
    if adr_dir.exists() and not envoy_adr and (args.all or args.adr or not args.dossier):
        check_index(adr_dir, rep)
    if dossier_dir.exists() and (args.all or not (args.dossier or args.adr)):
        check_dossier_ids(dossier_dir, rep)

    print(f"checked {len(targets_d)} dossier(s), {len(targets_a)} ADR(s)\n")
    return rep.emit()


if __name__ == "__main__":
    sys.exit(main())
