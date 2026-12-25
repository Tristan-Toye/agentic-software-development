#!/usr/bin/env python3
"""Lint a spawn payload before it reaches an agent.

Nineteen failure modes this catches, each of which cost a real build:

1. **A misnamed or missing field.** `references/payloads/README.md` names a misnamed
   field the likeliest silent failure in the pipeline: an agent halts on a
   MISSING field only when it cannot proceed without it, and a MISNAMED field
   is simply ignored. A misspelled `OWNED_PATHS` is the worst case, because the
   agent then writes wherever it likes and corrupts a concurrent agent's work.
   A field left out is just as silent: a unit author shipped with no style
   sample and the run paid a `GAP:` return for it.

2. **A path that is not there.** An agent told to read a path that does not
   exist either halts or goes looking. A build twice told an agent to read
   credentials from a gitignored file "in your worktree root"; a fresh worktree
   never carries one, the agent searched sibling checkouts, and printed a live
   credential into its report.

3. **An unexpanded `${PLUGIN_ROOT}`.** The skeletons write it for brevity; an
   agent cannot resolve a variable it was never given, so what ships must be
   the expanded absolute path.

4. **A credential in the payload at all.** A verification that needs a secret
   is the orchestrator's to run. A literal password in a payload is a defect
   even when it is correct, because the payload lands in a transcript on disk.

5. **A dossier that is not the run's live copy.** `.discovery/` has two modes
   (references/formats/README.md § "Two modes"); in both, the dossier an agent may
   read is the one inside the tree the payload names as `WORKTREE_DIR`. A
   `DOSSIER` inside some other checkout's `.discovery/` is the stale copy by
   design — the main checkout's, while the live one sits in the worktree.

6. **A command verb that contradicts the script's shebang.** `TEST_COMMAND:
   python3 scripts/check.sh` names an existing file, so every other check
   passes — and the command dies at its first run. When a command field
   names a script that carries a shebang, the verb must be the same
   interpreter family; the recorded payload wrote the verb from memory
   instead of copying the verified invocation.

7. **A checklist that names a surface the author cannot see.** A
   `PROMISE_CHECKLIST` line whose assertion constructs or calls a type found
   in neither `CONTRACT` nor `SUPPORT_PATHS` (nor the payload's own
   `FIXTURES` and `SHARED_IDIOM`) — read whole, including a `SUPPORT_PATHS`
   file resolved against `--worktree` when it is not absolute — is a `GAP:`
   waiting to happen: a blind author cannot invent `RepoGrant::mint` from a
   docstring that names it. The recorded run paid three round trips before
   the surface was staged. A `DEFECT`, naming which checklist line names the
   missing surface; applies to `unit-test-author` always and to
   `integration-test-author` whenever it carries a routed `PROMISE_CHECKLIST`
   (work-on.md Phase 4).

8. **An unexpanded `@@TOKEN@@` template placeholder.** A payload assembled
   from a template — `@@CONTRACT@@`, `@@STYLE_SAMPLE@@` substituted into a
   src file to make the final under `.agent-staging/payloads/` — ships only
   from the final, re-read in the turn that composes the spawn message. The
   recorded fan-out pasted three of five prompts from the src directory while
   the substituted finals sat on disk; every agent disclosed and recovered,
   but a weaker one satisfies the placeholder by guessing. A token left in
   the payload is a transmission defect whether or not the agent recovers.

9. **A path handed to an agent that cannot read — in a field or in prose.**
   `--host claude` reads the target agent's frontmatter tool list from
   `sub-agents/<kind>.md`. When it grants no `Read`, every absolute path
   in the payload other than `TEST_PATHS` is a dead letter, wherever it sits:
   a `CONTRACT:` staged path, a `STYLE_PATHS:` sample, a `SUPPORT_PATHS:`
   surface, or a sentence in `FIXTURES` saying "read the sibling test file
   first". The recorded run handed a `Write`-only author paths three times in
   one wave; two authors built from `PROMISE_CHECKLIST` alone and guessed
   the rest — 20 compile errors — and one returned `GAP:` asking for `Read`,
   the request that must always be refused. Under a Read-less agent the
   pasted fields carry the content: `CONTRACT` inline, `STYLE_SAMPLE` for
   `STYLE_PATHS`, `SUPPORT` for `SUPPORT_PATHS`. A `TEST_PATHS` file that
   already exists is refused too: `Write` is whole-file and refuses a file
   the agent has not read, so the spawn returns `GAP:` with its draft
   undelivered — delete first with `safe_revert.py --delete`, then lint.
   A read-verb sentence ("read the …", "open its …") is a WARNING: the lint
   cannot see a path in it, but the instruction is a dead letter regardless.

10. **A path whose read cannot be bounded.** An agent that HAS `Read`, handed
    a file with an instruction to read part of it — "read `## Problem` and
    `## Approach`, never `## Build log`" — can reach every byte regardless: a
    do-not-read instruction is not blindness. The recorded read returned a
    paged view that carried the forbidden section anyway, and the author's
    output had to be recorded as implementation-aware. A field naming a path
    beside a partial-read phrase is refused; the permitted part is extracted
    to its own file under `.agent-staging/` first. For the integration
    author, a `DOSSIER` under `.discovery/` at all is that defect: the
    excerpt is the only shape that bounds the read.

11. **A stale dossier excerpt.** The integration author's `DOSSIER` is a
    derived file — `## Problem`, `## Approach` and `## Acceptance criteria`
    of the live dossier — and it drifts like any derived state: the recorded
    excerpt was written before an owner ruling moved one criterion from
    three shapes to five, and shipped saying "three" beside a contract
    saying five. With `--live-dossier <the run's live copy>` the three
    sections are compared byte for byte and any difference is refused; a
    payload of this kind linted without the flag warns that the excerpt was
    not compared.

12. **A whole-value checklist line with no assertion form** (DEFECT when the line names a
    result literal in backticks, "gives exactly `[A, B]`", LRN-0144; WARNING for the looser
    "exactly" wording). A
    `PROMISE_CHECKLIST` line that states the whole result — "gives exactly",
    "returns `[A, B]`" — is one equality over the whole value, and the line
    says so with a `[whole-value]` tag (or `[member]` for membership of the
    whole element). Untagged, a blind author reads "exactly" as description
    and writes `len() == 2` plus an `any(...)`: green on the correct body,
    survives the mutant, and costs a delete-first rewrite round. Six
    survivors from three authors in one recorded build, every one on such a
    line.

12b. **A negative checklist line with no isolating input** (WARNING). A
    `PROMISE_CHECKLIST` line whose expected outcome is negative — refused,
    rejected, skipped, `None`, `Ok(None)`, no event — carries an `input:`
    that every other guard on that path admits. Without one the author picks
    an input a different guard also rejects: a green test that leaves the
    guard under test a mutation survivor.

12c. **A property line the author cannot write as one** (WARNING). A
    `PROMISE_CHECKLIST` line tagged `[property: <kind>]` names one of the
    kinds a contract line can justify (invariant, round-trip, metamorphic,
    model, error-domain) and the `domain:` its generator builds by
    construction, and travels only beside a `PROPERTY_LIBRARY` that names a
    library. Without a domain the author filters a broad generator and the
    property runs on trivial cases (QuickCheck's ordered-insert example: 19
    of 100 cases non-trivial); without a library the tag is a dead letter.

12d. **A unit-author package past the size gate** (DEFECT, #433). A
    `PROMISE_CHECKLIST` of more than 20 lines is split before the spawn: the
    harness file first, then one author per further `TEST_PATHS` file, run
    concurrently once they share no file. One package of 48 lines over three
    files returned with fixture gaps, then wrote nothing (`GAP:` deliverable
    too large), and cost two more waves.

12e. **A payload with no `PAYLOAD-END` sentinel** (DEFECT, #460, #465, every
    kind). The last non-empty line is `PAYLOAD-END: <file stem> <8-hex hash>`
    (sha256 over `<stem>\n` and the text above it); a hand-written payload
    gets it from `compose_payloads.py --seal PAYLOAD`. Without it the agent
    refuses the payload as `PAYLOAD-UNREAD` and writes nothing. A commit step
    without the hook's toolchain PATH is a WARNING for an implementer whose
    `HOOKS` name a toolchain (#458).

13. **A relative path in a path-valued field.** `CONTRACT` (when it names a
    path, never when it pastes text), `TEST_PATHS`, `STYLE_PATHS`,
    `SUPPORT_PATHS`, `WORKTREE_DIR`, `DOSSIER`, `STANDARDS`, `CONTEXT_DOCS`
    and `TARGET_PATHS` are absolute in every payload — a relative path
    resolves against the subagent's cwd, which is the HOST SESSION's working
    directory, never the worktree the payload names. A canary test author
    once resolved a relative path against the main checkout and wrote its
    test file there. `OWNED_PATHS` and `CONTRACT_PATHS` are deliberately
    relative-to-worktree and are not checked here.

14. **An environment-variable or fixture-mechanism claim with no
    verification note** (WARNING). A prose line naming an upper-snake env
    var or fixture and stating what it does — "targets", "points",
    "connects", "is the same", "uses", "returns" — is either backed by a
    `verified: <command run>` note on the same or the next line, or written
    as a discovery instruction ("discover ...", "check ...", "run ...",
    "find ..."). A blind agent cannot check the claim itself; the recorded
    failure shipped a false claim about which database an env var targeted
    and cost a wasted VM suite round.

15. **A field that appears twice.** Payload surgery between rounds can leave a
    second `DELIVERY_CHANGE:` block beside the first; the agent honors the
    stale one and returns an empty file it believes it delivered (two empty
    author returns in one recorded build). No payload kind repeats a field on
    purpose, so any repeat is refused, naming both lines.

16. **An agent spawned without the tool its payload needs.** Under `--host
    claude` the frontmatter tool list is known: a `document-drafter` with
    `TARGET_PATHS` needs `Write`, a `blast-radius-scout` needs `Bash` (REQUIRED_TOOLS
    below). Without it the deliverable comes back verbatim and the
    orchestrator lands bytes the agent never self-checked.

17. **A commit that skips the hook, named in a payload** (LRN-0088). `--no-verify`
    or `git commit -n` outside a line that forbids it: only the orchestrator
    skips the pre-commit hook (the Phase 2 contract commit).

18. **A one-crate `BUILD_CHECK` on a stub-materialiser** (LRN-0032). `cargo check
    -p <crate>` without `--workspace`: a shared type is constructed in tests
    that check never visits, and the contract commit is every fork's base.

19. **An integration excerpt that carries the `## Build log`** (LRN-0023). A
    `DOSSIER` file that exists and holds the heading has leaked the run's
    rulings, whatever its path: one Read returns the whole file.

20. **A line that sends an agent to obtain a credential** (LRN-0024). An
    instruction verb (find, read, get, fetch, copy...) followed by an API key,
    password, secret, credential or access token, outside a negation: an
    agent sent hunting copies the live secret into its transcript.

Verbatim prose is exempt from two heuristics. Fields that paste text the
orchestrator did not write (VERBATIM_FIELDS: `CRITERIA`, `CONTRACT`, the
excerpt fields, ...) are skipped by the unexpanded-`${VAR}` check and by the
name-based secret-assignment check, since a spec may legitimately discuss
`${HOME}` or quote a test line `token: a`. A secret-shaped value (a known
key prefix, or a long random string) is still refused there, and path and
`@@TOKEN@@` checks are unchanged.

A field name may carry a parenthetical — `CRITERIA (15 verbatim): |`,
`RULES (narrowed per lens): |` — and lints as the bare name. Authors
annotate naturally, and the annotation is harmless; a genuinely misnamed
field (`RULE:` for `RULES:`) is still refused.

# Usage

    check_payload.py PAYLOAD_FILE --kind implementer [--worktree DIR]
                     [--allow-path PATH ...] [--allow-token TOKEN ...]
                     [--host claude]
                     [--live-dossier FILE]
    check_payload.py --selftest

List fields (`TEST_PATHS`, `STYLE_PATHS`, `SUPPORT_PATHS`, `TARGET_PATHS`) take
entries separated by commas, whitespace, or both. An absolute path inside the
remote command of a `limactl shell`, `ssh` or `docker exec` line resolves in
the VM or container, not here, and is not checked for existence.

`--kind` is one of the agent kinds in FIELDS. Omit it and the field checks are
skipped; the path, variable and credential checks still run. `--host` names
the harness the spawn runs under: `claude` reads the agent's tool list from
`sub-agents/<kind>.md` and refuses every path a Read-less agent is handed;
A test-author payload linted with no `--host` warns.

Exit codes: 0 clean; 1 at least one defect; 2 the inputs could not be read.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import os
import re
import subprocess
import sys
import tempfile

# Required and optional fields per agent kind, derived from the skeletons in
# references/payloads/*.md. A skeleton says "fill every line, delete nothing", so
# every field it shows is required unless its own text says "omit when".
# Mode- and lens-dependent requirements live in CONDITIONAL below.
FIELDS: dict[str, dict[str, set[str]]] = {
    "unit-test-author": {
        "required": {
            "CONTRACT", "PROMISE_CHECKLIST", "TEST_PATHS", "TEST_FRAMEWORK",
            "MAX_SINGLE_EDIT", "CITATION", "CONVENTIONS",
            "NAMING", "VOCABULARY", "FIXTURES", "CONTRACT_HASH",
        },
        # STYLE_PATHS names files the agent may read; STYLE_SAMPLE pastes
        # one for a Read-less agent. One of the two is required (GROUPS below).
        # SUPPORT is the pasted form of SUPPORT_PATHS.
        "optional": {
            "SHARED_IDIOM", "SEAM_FACTS", "STYLE_PATHS", "STYLE_SAMPLE", "SUPPORT_PATHS", "BASE_LINES",
            "SUPPORT", "DELIVERY_CHANGE", "FAILURES", "CORRECTION", "CENSUS",
            "BASELINE_COUNTS_FROM", "TEST_FORM_RULES", "PROPERTY_LIBRARY",
            # the layered standards, staged under .agent-staging/ (skills/standards/packs/README.md)
            "STANDARDS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "COMMENT_RULE",
        },
    },
    "integration-test-author": {
        "required": {
            "WORKTREE_DIR", "DOSSIER", "CONTRACT", "TEST_PATHS",
            "TEST_FRAMEWORK", "HARNESS", "STYLE_SAMPLE", "BOUNDARIES",
            "CONTRACT_HASH",
        },
        # PROMISE_CHECKLIST travels here only when this Read + Write author is
        # the routed shape for a unit surface (work-on.md Phase 4); SUPPORT_PATHS
        # / SUPPORT then travel with it, same rule as the unit author's. FAILURES
        # / CORRECTION are the corrective-round pair for a Phase 6 row-1 ruling
        # on a pre-existing test (issue #82) — never folded into DELIVERY_CHANGE.
        "optional": {
            "SHARED_IDIOM", "SEAM_FACTS", "BASE_LINES", "DELIVERY_CHANGE", "PROMISE_CHECKLIST",
            "SUPPORT_PATHS", "SUPPORT", "FAILURES", "CORRECTION", "CENSUS",
            "BASELINE_COUNTS_FROM", "CITATION", "CI_ENVIRONMENT", "TEST_FORM_RULES",
            "PROPERTY_LIBRARY", "SUPPORT_DIGEST", "STANDARDS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "VOCABULARY",
            "COMMENT_RULE",
        },
    },
    "implementer": {
        "required": {
            "WORKTREE_DIR", "BRANCH", "MODE", "CONTRACT", "OWNED_PATHS",
            "TEST_COMMAND", "STANDARDS", "HOOKS",
        },
        # TICKET_KEY is the ticket field (Jira or Linear); JIRA_KEY is its old name, still read
        # from a payload composed before the rename. GROUPS requires one of the two.
        "optional": {
            "PACKAGE", "CRITERIA", "CRS", "CR_EXCERPTS", "FAILURES", "SHARED_IDIOM",
            "VERIFY_EMBEDDED", "BASELINE_COUNTS_FROM", "COMMIT_ENV", "COMMIT_SUBJECT", "SELF_CHECK",
            # layers 2 and 3 of the standards, and the profile's glossary
            "PACKS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "VOCABULARY",
            "TICKET_KEY", "JIRA_KEY", "COMMENT_RULE", "LINT_COMMAND",
        },
    },
    "reviewer": {
        "required": {"LENS", "WORKTREE_DIR", "STANDARDS", "ROUND"},
        "optional": {
            "LENS_DOC", "DOSSIER", "SCOPE", "CONTRACT", "RUN_EVIDENCE", "CRITERIA",
            "CONTEXT_DOCS", "ARBITRATIONS", "PRIOR_CRS", "RULES", "SIGNALS",
            # a pass over product code: the question sets it must answer, its context map and its diff file
            "QUESTION_SETS", "CONTEXT_MAP", "DIFF",
            # what the change is for; for a pass over the whole change its journeys, their page texts, the
            # dossier's REUSE lines and the sibling branches' changes
            "BRIEF", "JOURNEY", "PAGE_TEXTS", "REUSE", "SIBLINGS",
            # a /fix-pr-comments round: the list of the owner's findings the pass gives a verdict on
            "FINDINGS",
            # LENS: proof (and ux, optionally) — the captures, the base captures and the customer-data level
            "CAPTURES", "BEFORE", "DATA_CHECK", "SCENARIO",
            # LENS: plan, the /plan Phase 7 product-coherence review
            "PRODUCT_MODEL", "ADR_INDEX", "RELATED_DOSSIERS", "READER",
            # layers 2 and 3 of the standards, and the profile's glossary (a pass that asks the style set)
            "PACKS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "VOCABULARY",
        },
    },
    "contract-reviewer": {
        "required": {"WORKTREE_DIR", "CONTRACT_PATHS", "CRITERIA", "CHECKLIST_RULES"},
        "optional": {"BASE_TEMPLATES", "CRITERIA_NOT_FOR_STUBS"},
    },
    "stub-materialiser": {
        "required": {"WORKTREE_DIR", "CONTRACT", "OWNED_PATHS", "STUB_STYLE", "BUILD_CHECK"},
        "optional": {"DEFINITIONS"},
    },
    # sub-agents/blast-radius-scout.md "Payload": the file list is one shard of the review plan
    # (review_shards.py --out), never a list the scout makes.
    "blast-radius-scout": {
        "required": {"WORKTREE_DIR", "BASELINE", "HEAD", "SHARD_FILE", "SHARD", "HINT"},
        "optional": set(),
    },
    "document-drafter": {
        "required": {"MODE", "FORMAT", "TARGET_PATHS", "SCRUB"},
        "optional": {"DECISIONS", "DOSSIER-EXCERPTS", "ADR_FORMAT"},
    },
    # sub-agents/diagram-author.md "Payload". DIAGRAMS_NEW is `none` when the dossier
    # has no `Diagrams new:` line; ERRORS only travels on a repair attempt.
    "diagram-author": {
        "required": {
            "DOSSIER_ID", "PROBLEM", "APPROACH", "CONTRACT", "WORK_DIR", "OUT_DIR",
            "SCRIPTS_DIR", "REPO", "DIAGRAMS_NEW",
        },
        "optional": {"ERRORS", "DECISION", "AFFECTED"},
    },
}

# kind -> groups where at least one field is required, unconditionally.
GROUPS: dict[str, list[set[str]]] = {
    "unit-test-author": [{"STYLE_PATHS", "STYLE_SAMPLE"}],
    "implementer": [{"TICKET_KEY", "JIRA_KEY"}],
}

# The pasted CONTRACT names each file: compose_payloads.py puts a `# path:` line
# before every pasted file (#184).
CONTRACT_PATH_LINE = re.compile(r"^\s*# path: \S", re.M)


# A live service a stack-backed test reaches (#313): what the integration
# author's HARNESS / TEST_FRAMEWORK / BOUNDARIES text names when the tests need one.
LIVE_SERVICE = re.compile(
    r"\b(postgres(?:ql)?|mysql|mariadb|mongo(?:db)?|redis|kafka|rabbitmq|nats|"
    r"elasticsearch|opensearch|clickhouse|sqlite server|testcontainers?|"
    r"docker[- ]compose|compose stack|compose file|database|broker|"
    r"message queue|live stack|full stack|local stack)\b", re.IGNORECASE)
CI_ENV_LINES = ("services", "skip", "guard")
REPO_CONFIG_DIR = ".agent-pipeline"


def repo_test_forms(root: str | None) -> list[str]:
    """The `refused -> use instead` lines of the target repo's
    `.agent-pipeline/test-forms.txt` (#301); [] when there is no root or file."""
    if not root:
        return []
    path = os.path.join(root, REPO_CONFIG_DIR, "test-forms.txt")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [ln.strip() for ln in fh if "->" in ln and not ln.lstrip().startswith("#")]


def environment_findings(lines: list[str], kind: str | None, root: str | None) -> list[str]:
    """Two declarations a blind test author cannot discover, refused when absent:
    CI_ENVIRONMENT on an integration payload whose tests reach a live service
    (#313), and TEST_FORM_RULES on either test author's payload when the target
    repository declares refused forms (#301)."""
    if kind not in ("unit-test-author", "integration-test-author"):
        return []
    defects: list[str] = []
    names = {name for _, name, _ in field_lines(lines)}
    if kind == "integration-test-author":
        text = "\n".join(field_body(lines, f) or field_value(lines, f)
                         for f in ("HARNESS", "TEST_FRAMEWORK", "BOUNDARIES"))
        hit = LIVE_SERVICE.search(text)
        if hit and "CI_ENVIRONMENT" not in names:
            defects.append(
                "the tests reach a live service (%r in HARNESS/TEST_FRAMEWORK/BOUNDARIES) but "
                "the payload has no CI_ENVIRONMENT: name the services the target repository's CI "
                "runner has, the skip/opt-out tokens it sets and the guard line a stack-backed "
                "test opens with (compose_payloads.py fills it from "
                "%s/ci-environment.txt). Without it the tests pass on the local stack and fail on "
                "CI's first environment read." % (hit.group(0), REPO_CONFIG_DIR))
        elif "CI_ENVIRONMENT" in names:
            body = (field_body(lines, "CI_ENVIRONMENT") or field_value(lines, "CI_ENVIRONMENT")).lower()
            if not body.strip().startswith("none") and not all(
                    re.search(r"^\s*%s\s*:" % k, body, re.M) for k in CI_ENV_LINES):
                defects.append(
                    "CI_ENVIRONMENT must carry `services:`, `skip:` and `guard:` lines (write "
                    "`none` for a line with nothing, or the whole field as `none` when the tests "
                    "reach no live service).")
    forms = repo_test_forms(root)
    if forms:
        if "TEST_FORM_RULES" not in names:
            defects.append(
                "the target repository declares %d refused test form(s) in %s/test-forms.txt "
                "but the payload has no TEST_FORM_RULES: its gate would refuse the test only "
                "after the suite is green. Compose it with compose_payloads.py."
                % (len(forms), REPO_CONFIG_DIR))
        elif "none declared" in (field_body(lines, "TEST_FORM_RULES")
                                 or field_value(lines, "TEST_FORM_RULES")).lower():
            defects.append("TEST_FORM_RULES says `none declared` but the target repository "
                           "declares forms in %s/test-forms.txt." % REPO_CONFIG_DIR)
    return defects


CENSUS_ROW = re.compile(r"^\s*[-*]?\s*(\S+?)(?::(\d+(?:-\d+)?))?\s+[—-]+\s+\S")


def census_rows(lines: list[str]) -> list[str]:
    """The paths of the `<path>:<line> — <change>` rows of a payload's CENSUS block."""
    out: list[str] = []
    for row in field_body(lines, "CENSUS").splitlines():
        m = CENSUS_ROW.match(row)
        if m:
            out.append(m.group(1))
    return out


def census_findings(lines: list[str]) -> list[str]:
    """#392: a CENSUS payload bounds a scoped in-place edit. It needs at least one row, and every
    TEST_PATHS file must be named by a row (the Edit scope is the rows, never a path no row names)."""
    rows = census_rows(lines)
    if not rows:
        return ["CENSUS carries no `<path>:<line> — <what changes there>` row: the census rows are the "
                "author's whole edit list, so a CENSUS with none bounds nothing."]
    out: list[str] = []
    for number in sorted(field_line_numbers(lines, "TEST_PATHS")):
        for m in ABS_PATH.finditer(lines[number - 1]):
            path = m.group(1)
            if not any(path == r or path.endswith("/" + r.lstrip("./")) for r in rows):
                out.append("line %d: TEST_PATHS %s is named by no CENSUS row: under a CENSUS payload the "
                           "author edits only the census paths." % (number, path))
    return out


def skeleton_findings(lines: list[str], kind: str | None) -> tuple[list[str], list[str]]:
    """Fields the test-author skeletons carry beyond the plain field list:
    a unit CONTRACT without path lines (#184, warning), an integration
    PROMISE_CHECKLIST without CITATION (#185, LRN-0074, defect), and a unit TEST_PATHS
    naming an existing file without CORRECTION (#198, defect)."""
    defects: list[str] = []
    warnings: list[str] = []
    names = {name for _, name, _ in field_lines(lines)}
    if kind == "unit-test-author":
        body = field_body(lines, "CONTRACT")
        if "\n" in body.strip() and not CONTRACT_PATH_LINE.search(body):
            warnings.append(
                "CONTRACT carries no `# path:` line: the author cannot name the module under "
                "test. Compose it with compose_payloads.py --contract-paths, which prefixes "
                "each pasted file with `# path:` (and `# import:` for a Python package)."
            )
        # #392: a CENSUS payload (the Phase 3 `CENSUS:` rows) is the other admitted round on an
        # existing file: the author edits only the rows' lines, in place, with Edit.
        if "CORRECTION" not in names and "CENSUS" not in names:
            for number in sorted(field_line_numbers(lines, "TEST_PATHS")):
                hit = next((m.group(1) for m in ABS_PATH.finditer(lines[number - 1])
                            if os.path.isfile(m.group(1))), None)
                if hit:
                    defects.append(
                        "line %d: TEST_PATHS %s already exists but the payload has no "
                        "CORRECTION: a round on an existing test file names what to change "
                        "(FAILURES + CORRECTION) and the author changes only that."
                        % (number, hit)
                    )
                    break
    if kind in ("unit-test-author", "integration-test-author") and "CENSUS" in names:
        defects.extend(census_findings(lines))
    # #802: COMMENT_RULE is set only for a repository whose lint refuses prose comments. A CITATION
    # that still asks for a comment shape then costs a gate round to strip it by hand.
    if kind in ("unit-test-author", "integration-test-author") and "COMMENT_RULE" in names and "CITATION" in names:
        citation = field_body(lines, "CITATION").strip()
        if not citation.lower().startswith("none") and re.search(r"//|promise:", citation, re.I):
            warnings.append(
                "CITATION asks for a citation comment, but COMMENT_RULE says this repository's lint refuses prose "
                "comments: the author's comments will fail the gate. Compose it again with compose_payloads.py, "
                "or set `CITATION: none` and cite the checklist id in the test's title."
            )
    if (kind == "integration-test-author" and "PROMISE_CHECKLIST" in names
            and "CITATION" not in names
            and not field_value(lines, "PROMISE_CHECKLIST").strip().lower().startswith("none")):
        defects.append(
            "PROMISE_CHECKLIST is given but there is no CITATION: the Phase 5 index is built "
            "by grepping citations across the new test files, so the author needs the shape "
            "(add `CITATION: |` with the exact comment shape, its position relative to the "
            "test attribute, and the rule that each identifier appears on exactly one line) "
            "(LRN-0074)."
        )
    return defects, warnings


# Path-valued fields of the unit author, and the pasted field that replaces
# each one for an agent whose tool list grants no Read.
PASTED_FORM = {
    "CONTRACT": "paste the contract text inline under `CONTRACT: |`",
    "STYLE_PATHS": "paste one existing test verbatim under `STYLE_SAMPLE: |`",
    "SUPPORT_PATHS": "paste the staged signature surface under `SUPPORT: |`",
}

# A sentence that tells an agent to read something. Under a Read-less agent
# the instruction is a dead letter whether or not a path follows it.
READ_VERB = re.compile(
    r"\b(read|re-read|open|inspect|consult)\s+(the|its|your|each|this|that|an|a)\b",
    re.IGNORECASE,
)
# An instruction to read only part of a file: the read cannot be bounded.
PARTIAL_READ = re.compile(
    r"(\b(do not|don't|never|must not)\s+read\b|\bread\s+only\b|\bonly\s+(the\s+)?"
    r"(three|two|four|\d+)?\s*sections?\b|\b(skip|ignore|except|without|not|never)\s+"
    r"(the\s+)?(##|section|build log)|##\s*[\w ]+?\s+only\b)",
    re.IGNORECASE,
)
EXCERPT_SECTIONS = ("## Problem", "## Approach", "## Acceptance criteria")
# A checklist line that states the whole result, and the tags that name its
# assertion form.
WHOLE_VALUE_HINT = re.compile(r"\bexactly\b|\b(gives|returns|yields)\s+`")
ASSERTION_TAG = re.compile(r"\[(whole-value|member)\]")
# The exact core of the hint (LRN-0144): a result LITERAL in backticks after the verb.
# "raises exactly once" stays a warning; "gives exactly `[A, B]`" is a defect.
WHOLE_VALUE_LITERAL = re.compile(r"\b(gives|returns|yields)\s+(exactly\s+)?`|\bexactly\s+`")
# A checklist line the unit author writes as a property test, and the kinds a
# contract line can justify (references/formats/dossier.md, property lines).
PROPERTY_TAG = re.compile(r"\[property(?::\s*([\w-]*))?\]")
PROPERTY_KINDS = ("invariant", "round-trip", "metamorphic", "model", "error-domain")
PROPERTY_DOMAIN = re.compile(r"\bdomain:\s*\S")
# `<member> — <category>: <promise>`: a new checklist entry; any other line in
# the field continues the entry above it
CHECKLIST_ENTRY = re.compile(r"^\s*(PROMISE_CHECKLIST:\s*)?[-*]?\s*[^\s—:][^—:]*?\s+—\s+[^:]+?:")
NEGATIVE_HINT = re.compile(
    r"\b(refus\w*|reject\w*|skipp?\w*)\b|`(Ok\()?None\)?`|\bno event\b", re.I)
ISOLATING_INPUT = re.compile(r"\binput:")

# (kind, discriminator field, value) -> (fields that become required,
#                                        groups where at least one is required)
CONDITIONAL: dict[tuple[str, str, str], tuple[set[str], list[set[str]]]] = {
    ("implementer", "MODE", "build"): ({"PACKAGE", "CRITERIA"}, []),
    ("implementer", "MODE", "fix"): (set(), [{"CRS", "FAILURES"}]),
    ("reviewer", "LENS", "plan"): ({"DOSSIER", "CRITERIA", "CONTEXT_DOCS"}, []),
    ("reviewer", "LENS", "tests"): (
        {"SCOPE", "CONTRACT", "RUN_EVIDENCE", "CRITERIA", "CONTEXT_DOCS", "ARBITRATIONS",
         "RULES"}, []),
    # The proof lens judges captures against criteria; the code and the change stay out of it.
    ("reviewer", "LENS", "proof"): ({"CRITERIA", "CAPTURES", "DATA_CHECK"}, []),
    ("document-drafter", "MODE", "adr"): ({"DECISIONS"}, []),
    ("document-drafter", "MODE", "pr"): ({"DOSSIER-EXCERPTS"}, []),
}


def _load_script(name: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py"))
    if spec is None or spec.loader is None:
        raise OSError("cannot load %s" % name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# A pass over product code reads the change of its part: the diff, the dossier and the context map are its
# subject matter, SIGNALS are the places the scripts marked, and QUESTION_SETS says what it must answer.
# The passes are the rows of review_shards' tables; a pass added there is a lens here.
PASS_FIELDS = frozenset({
    "SCOPE", "CONTRACT", "RUN_EVIDENCE", "CRITERIA", "CONTEXT_DOCS", "ARBITRATIONS", "RULES",
    "DOSSIER", "DIFF", "CONTEXT_MAP", "SIGNALS", "QUESTION_SETS",
})
_SHARDS = _load_script("review_shards")
PASS_LENSES: tuple[str, ...] = tuple(_SHARDS.PASS_LENSES)
QUESTION_SET_NAMES: tuple[str, ...] = tuple(_SHARDS.ALL_SETS)
for _lens in PASS_LENSES:
    CONDITIONAL[("reviewer", "LENS", _lens)] = (set(PASS_FIELDS), [])

# A field line at the start of a line: NAME: value  /  NAME: |  — and the
# annotated forms NAME (note): value / NAME(note): |, which lint as NAME.
FIELD_LINE = re.compile(
    r"^(?P<name>[A-Z][A-Z0-9_-]{2,})(?:\s*\([^)]*\))?:(?P<rest>\s.*|\s*\|\s*)?$"
)
# A block field: NAME: | — every following line that is indented or blank is
# the block's body, never a field, however it is shaped (`CR-1:` in a CRS
# block, a `TODO:` in a pasted contract). A line at column 0 ends the block.
BLOCK_OPEN = re.compile(r"^[A-Z][A-Z0-9_-]{2,}(?:\s*\([^)]*\))?:\s*\|\s*$")


def field_lines(lines: list[str]) -> list[tuple[int, str, str]]:
    """Yield (line number, field name, rest) for every top-level field line."""
    found: list[tuple[int, str, str]] = []
    in_block = False
    for number, line in enumerate(lines, 1):
        if in_block:
            if line.strip() == "" or line[:1] in (" ", "\t"):
                continue
            in_block = False
        match = FIELD_LINE.match(line)
        if not match or match.group("name") == "PAYLOAD-END":
            continue  # #403: the sentinel line is the payload's end marker, not a field
        found.append((number, match.group("name"), (match.group("rest") or "").strip()))
        if BLOCK_OPEN.match(line):
            in_block = True
    return found

# An absolute path. Kept deliberately narrow: two or more word-bearing segments.
# #773: a `)`, `]` or `@` before the slash means the text is the tail of a route path
# (`(app)/[org]/x/y.ts`) or a `@/lib/x` specifier, never an absolute path; ROUTE_PATH reads the whole.
ABS_PATH = re.compile(r"(?<![\w/$}*;>)\]@])(/[\w.@+-]+(?:/[\w.@+-]+)+)")

# #773: a repository path with a Next.js `(group)` or `[param]` / `[...param]` segment, as one token.
_ROUTE_SEG = r"(?:[\w.@+-]|\([\w.-]+\)|\[(?:\.\.\.)?[\w.-]+\])+"
ROUTE_PATH = re.compile(r"(?<![\w/@$}*;>.)\]-])(/?%s(?:/%s)+)" % (_ROUTE_SEG, _ROUTE_SEG))

# A command that runs the rest of its line somewhere else: a path after it
# resolves in the VM, host or container, never on this machine.
REMOTE_PREFIX = re.compile(
    r"\b(?:limactl\s+shell|docker\s+exec|kubectl\s+exec|ssh\s+(?:-\S+\s+)*[\w.@-]+)\s"
)


def route_path_exists(token: str, worktree: str | None) -> bool:
    """#773: a route path exists when it does, or its tail (two or more segments) does, under the
    worktree or the working directory: the payload names it from the app root, a package root or the repo."""
    if os.path.exists(token):
        return True
    parts = [p for p in token.split("/") if p]
    roots = [r for r in (worktree, os.getcwd()) if r]
    for i in range(max(len(parts) - 1, 1)):
        rel = os.path.join(*parts[i:])
        if any(os.path.exists(os.path.join(r, rel)) for r in roots):
            return True
    return False


def mask_remote(line: str) -> str:
    """The line with every remote command blanked out: from the end of a
    `limactl shell` / `docker exec` / `ssh host` prefix to the next unquoted
    `&&`, `||`, `;` or `|`, or the end of the line (issue #94)."""
    out = line
    for match in REMOTE_PREFIX.finditer(line):
        quote = ""
        end = len(line)
        for index in range(match.end(), len(line)):
            char = line[index]
            if quote:
                quote = "" if char == quote else quote
            elif char in "'\"":
                quote = char
            elif char in ";|" or line.startswith("&&", index):
                end = index
                break
        out = out[:match.end()] + " " * (end - match.end()) + out[end:]
    return out


UNEXPANDED = re.compile(r"\$\{[A-Z_][A-Z0-9_]*\}")
# `@@CONTRACT@@`: a template placeholder no substitution reached. No whitespace
# inside, so a unified-diff hunk header (`@@ -1,4 +1,5 @@`) never matches.
TEMPLATE_TOKEN = re.compile(r"@@[A-Za-z_][A-Za-z0-9_-]*@@")

SECRET_NAME = re.compile(
    r"\b(pass|passwd|password|secret|token|api[_-]?key|credential)\b", re.IGNORECASE
)
# `pass`, `passed`, `passes` are shell-tally names as often as credential
# ones (`pass=0`, `pass=$((pass + 1))`, `passes=N`); only a quoted string
# value on one of these three exact names is still a credential finding —
# `password` is not in this family and is unaffected.
PASS_FAMILY = {"pass", "passed", "passes"}
QUOTED_VALUE = re.compile(r"^([\"'`]).*\1$")
# A value that is obviously not a live secret.
PLACEHOLDER = re.compile(
    r"^(|<.*>|\*+|x+|placeholder|redacted|none|null|changeme|\$\{.*\}|.*-placeholder)$",
    re.IGNORECASE,
)
ASSIGNMENT = re.compile(r"\b(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*(?P<value>\S+)")

# Fields whose body is pasted text the orchestrator did not write: acceptance
# criteria, contract text, dossier excerpts, style/support samples, test output,
# change requests. Such text may discuss `${HOME}` or quote `token: a`.
VERBATIM_FIELDS = (
    "CRITERIA", "CONTRACT", "DOSSIER-EXCERPTS", "STYLE_SAMPLE", "SUPPORT",
    "FAILURES", "CRS", "CR_EXCERPTS", "PRIOR_CRS", "RUN_EVIDENCE", "CHECKLIST_RULES", "FORMAT",
    "PROBLEM", "APPROACH", "ERRORS", "BASE_LINES", "BRIEF", "JOURNEY", "SCENARIO", "REUSE",
)
# #362: the fields whose text is quoted material (verbatim contract text, evidence, excerpts):
# neither the path-existence check nor the partial-read heuristic reads it as an instruction.
QUOTED_FIELDS = VERBATIM_FIELDS + ("DECISIONS",)

# A shell variable in front of a path (`$HOME/x`, `${HOME}/x`, `"$HOME"/x`): the path after it
# cannot be resolved here, so it is never tested as an absolute path of its own.
VAR_PREFIX = re.compile(r"\$\{?[A-Za-z_]\w*\}?[\"']?(?=/)")


def unvar(line: str) -> str:
    return VAR_PREFIX.sub("$", line)

# A secret by its shape alone, whatever it is named: a known key prefix, or a
# long mixed letter-and-digit string. Active everywhere, verbatim blocks included.
STRONG_SECRET = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}"
    r"|xox[abpr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,}|glpat-[\w-]{20,}"
    r"|eyJ[\w-]{15,}\.[\w-]{10,})"
)
LONG_RANDOM = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9+/=_-]{24,}$")

# A credential inside a connection URL: scheme://user:secret@host. No field name
# on such a line says "password", so the name-based check cannot see it.
URL_CREDENTIAL = re.compile(
    r"\b[a-zA-Z][a-zA-Z0-9+.-]*://(?P<user>[^:/@\s]+):(?P<secret>[^@/\s]+)@"
)

# Paths a payload legitimately names that will not exist yet: a path the agent
# is told to CREATE, or the drafter's target files.
CREATE_HINT = re.compile(r"\b(TEST_PATHS|OWNED_PATHS|TARGET_PATHS)\b")
# A log a command will write (`run_tests.py --log FILE`, `run_gates.py
# --log-dir DIR`) is an output, absent until the run: never checked for existence.
LOG_OUTPUT = re.compile(r"--log(?:-dir)?[ =]\S+")

# The tool each agent kind's payload depends on, keyed by the payload field
# that makes it so: (tool, field). Without the tool the deliverable comes back
# verbatim and the orchestrator lands bytes the agent never self-checked
# (issue #104). check_permission_maps.py asserts the same pairs against the
# agent files' own tool lists.
REQUIRED_TOOLS: dict[str, tuple[tuple[str, str], ...]] = {
    "document-drafter": (("Write", "TARGET_PATHS"),),
    "blast-radius-scout": (("Bash", "BASELINE"),),
    "stub-materialiser": (("Write", "OWNED_PATHS"), ("Bash", "BUILD_CHECK")),
    "implementer": (("Bash", "TEST_COMMAND"),),
    "unit-test-author": (("Write", "TEST_PATHS"), ("Edit", "CENSUS")),
    "integration-test-author": (("Write", "TEST_PATHS"), ("Edit", "CENSUS")),
}


def missing_tool_findings(present: list[str], kind: str | None,
                          tools: list[str] | None) -> list[str]:
    """A payload field that needs a tool the agent's frontmatter withholds."""
    if kind is None or tools is None:
        return []
    out: list[str] = []
    for tool, field in REQUIRED_TOOLS.get(kind, ()):
        if field in present and tool not in tools:
            out.append(
                "%s is in this %s payload, but %s's frontmatter under this host "
                "grants no %s (tools: %s): the deliverable cannot land the way the "
                "payload says. Grant %s in the agent file, or spawn an agent that "
                "has it." % (field, kind, kind, tool, ", ".join(tools), tool)
            )
    return out

# Fields whose inline value is a single path (or `none`), never prose, and
# is absolute in every payload (references/payloads/README.md, "Every path
# in a payload is absolute"). `OWNED_PATHS` and `CONTRACT_PATHS` are the
# deliberate exception — relative to WORKTREE_DIR by design — and are not
# checked here. `CONTRACT` joins this set only when it names a path, never
# when it pastes text under `CONTRACT: |`.
LIST_SEPARATOR = re.compile(r"[,\s]+")
PATH_VALUED_FIELDS = (
    "TEST_PATHS", "STYLE_PATHS", "SUPPORT_PATHS", "SUPPORT_DIGEST", "WORKTREE_DIR", "DOSSIER",
    "STANDARDS", "PACKS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "CONTEXT_DOCS", "TARGET_PATHS",
    "REPO", "WORK_DIR", "OUT_DIR", "SCRIPTS_DIR",
)
NOT_A_PATH_VALUE = re.compile(r"^(|none|null|n/a)$", re.IGNORECASE)


def support_digest_findings(lines: list[str], kind: str | None) -> list[str]:
    """SUPPORT_DIGEST (the integration author's signatures-and-docs digest, support_digest.py)
    must be the staged file: it exists, carries the generator's marker, and names no path the
    read policy beside it (`.agent-staging/sealed-paths.txt`) seals."""
    if kind != "integration-test-author":
        return []
    path = field_value(lines, "SUPPORT_DIGEST")
    if not path or NOT_A_PATH_VALUE.match(path):
        return []
    try:
        sd = _load_script("support_digest")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        return ["SUPPORT_DIGEST: cannot read %s (%s): run compose_payloads.py again, it writes the "
                "digest" % (path, exc.strerror)]
    if sd.MARKER not in text:
        return ["SUPPORT_DIGEST: %s was not written by support_digest.py (marker missing); never "
                "hand-write one: a digest holds signatures and doc comments only" % path]
    root = os.path.dirname(os.path.dirname(os.path.abspath(path)))
    try:
        sealed = sd.sealed_in_digest(text, root)
    except sd.Refused as exc:
        return ["SUPPORT_DIGEST: %s" % exc]
    return ["SUPPORT_DIGEST: %s covers %s, which the integration author's read policy seals; "
            "rebuild it with support_digest.py build" % (path, p) for p in sealed]


def relative_path_findings(lines: list[str]) -> list[str]:
    """A path-valued field carrying a relative path: it resolves against the
    subagent's cwd — the HOST SESSION's working directory — never against
    WORKTREE_DIR (issue #77)."""
    out: list[str] = []
    for number, name, rest in field_lines(lines):
        if name != "CONTRACT" and name not in PATH_VALUED_FIELDS:
            continue
        if not rest or rest == "|":
            continue  # a pasted block, not a path value
        value = rest.split("#", 1)[0].strip()
        value = value.split()[0] if value.split() else value
        for token in LIST_SEPARATOR.split(value.rstrip(";")):
            if NOT_A_PATH_VALUE.match(token) or token.startswith("${") \
                    or TEMPLATE_TOKEN.match(token) or "://" in token:
                continue
            if not token.startswith("/"):
                out.append(
                    "line %d: %s names the relative path %r. A relative path "
                    "resolves against the subagent's cwd, which is the HOST "
                    "SESSION's working directory, not WORKTREE_DIR; ship the "
                    "absolute path." % (number, name, token)
                )
    return out

# Fields that carry a command the agent will run verbatim.
COMMAND_FIELDS = ("TEST_COMMAND", "BUILD_CHECK", "LINT_COMMAND")
# Interpreter verb -> family. A verb outside this table (pytest, cargo, make)
# is a runner, not an interpreter, and the check does not apply.
VERB_FAMILY = {
    "python": "python", "python2": "python", "python3": "python", "pypy": "python",
    "pypy3": "python",
    "bash": "shell", "sh": "shell", "zsh": "shell", "dash": "shell", "ksh": "shell",
    "node": "node", "nodejs": "node", "deno": "node", "bun": "node",
    "ruby": "ruby", "perl": "perl",
}
ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def interpreter_family(token: str) -> str | None:
    """`/usr/bin/python3.12` -> python; `bash` -> shell; `pytest` -> None."""
    name = os.path.basename(token.strip("\"'"))
    return VERB_FAMILY.get(name) or VERB_FAMILY.get(re.sub(r"[\d.]+$", "", name))


def shebang_family(path: str) -> tuple[str | None, str]:
    """(family, shebang line) of a script, or (None, '') when it has none."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            first = handle.readline().rstrip("\n")
    except OSError:
        return None, ""
    if not first.startswith("#!"):
        return None, ""
    tokens = first[2:].split()
    if not tokens:
        return None, first
    interpreter = tokens[0]
    if os.path.basename(interpreter) == "env":
        rest = [t for t in tokens[1:] if not t.startswith("-") and not ENV_ASSIGNMENT.match(t)]
        interpreter = rest[0] if rest else ""
    return interpreter_family(interpreter), first


def field_body(lines: list[str], name: str) -> str:
    """A field's whole text: its inline value, or every line of its block."""
    for number, found, rest in field_lines(lines):
        if found != name:
            continue
        if rest and rest != "|":
            return rest
        body: list[str] = []
        for line in lines[number:]:
            if line.strip() and line[:1] not in (" ", "\t"):
                break
            body.append(line)
        return "\n".join(body)
    return ""


# A type a checklist line constructs or calls: `RepoGrant::mint`, `TrackId.new(`,
# `CredentialRef(`, or any CamelCase word of two or more humps.
TYPE_REF = re.compile(r"\b([A-Z][A-Za-z0-9]*)(?=::|\.[a-z_]\w*\(|\()")
CAMEL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b")
# Words a checklist line uses as prose or as the language's own vocabulary.
NOT_A_SURFACE = {
    "Returns", "Raises", "Drains", "With", "The", "None", "Some", "Ok", "Err",
    "True", "False", "Result", "Option", "Vec", "String", "Self", "Box", "Arc",
    "Rc", "HashMap", "BTreeMap", "BTreeSet", "HashSet", "Debug", "Clone",
    "PartialEq", "Eq", "Default", "Send", "Sync", "Task", "Exception", "Error",
}


# A whole path segment in brackets is a file-system route folder (Next.js `[orgSlug]`, `[...slug]`, `[[...slug]]`,
# SvelteKit `[id]`), a literal directory name, not a glob character class.
ROUTE_SEGMENT_RE = re.compile(r"^\[{1,2}(?:\.\.\.)?[A-Za-z_][\w-]*\]{1,2}$")


def _literal_route_segments(path: str) -> str:
    """The path with every bracketed route-folder segment removed, for the glob test."""
    return "/".join("" if ROUTE_SEGMENT_RE.match(seg) else seg for seg in path.split("/"))


def owned_path_findings(lines: list[str], kind: str | None) -> list[str]:
    """#490: an implementer's OWNED_PATHS entry is a literal path, never a glob
    (a glob owns every file it matches, so the post-wave ownership check could
    not catch a stray write)."""
    if kind != "implementer":
        return []
    owned = [p.strip().strip("`") for l in field_body(lines, "OWNED_PATHS").split("\n")
             if not l.strip().startswith("#") for p in l.split(",") if p.strip() and p.strip() != "|"]
    globs = ["OWNED_PATHS: %r is a glob; own literal paths or a directory, not a pattern (a CR's Siblings "
             "search note is not ownership)" % p for p in owned if any(ch in _literal_route_segments(p) for ch in "*?[")]
    # #588: a package label (`P2`, `P2 reload guard`) where a path belongs
    labels = ["OWNED_PATHS: %r is a package label, not a path; list the paths of its `## Work packages` row" % p
              for p in owned if re.match(r"^[A-Za-z]{1,3}\d+\b", p) and "/" not in p and not re.search(r"\.\w+$", p)]
    return globs + labels


def hook_output_findings(lines: list[str], kind: str | None) -> list[str]:
    """The implementer's `EXPECTED_HOOK_OUTPUTS:` sub-list inside HOOKS: one
    `<hook step>: <glob>` per line, a relative glob that is not the whole tree,
    and not a path this payload's own OWNED_PATHS names (a hook output is by
    definition outside them). Another package's OWNED_PATHS is not in this
    payload, so that overlap is the orchestrator's to check at Phase 2."""
    if kind != "implementer":
        return []
    body = field_body(lines, "HOOKS").split("\n")
    start = next((n for n, l in enumerate(body) if l.strip() == "EXPECTED_HOOK_OUTPUTS:"), None)
    if start is None:
        return []
    indent = len(body[start]) - len(body[start].lstrip())
    entries = []
    for line in body[start + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        if line.strip():
            entries.append(line.strip())
    owned = [
        p.strip() for l in field_body(lines, "OWNED_PATHS").split("\n") if not l.strip().startswith("#")
        for p in l.split(",") if p.strip() and p.strip() != "|"
    ]
    found: list[str] = []
    if not entries:
        found.append("HOOKS: EXPECTED_HOOK_OUTPUTS is empty; give `<hook step>: <glob>` lines or drop it")
    for entry in entries:
        step, sep, glob = (part.strip() for part in entry.partition(":"))
        if not sep or not step or not glob:
            found.append("HOOKS: EXPECTED_HOOK_OUTPUTS line %r is not `<hook step>: <glob>`" % entry)
        elif glob.startswith("/") or ".." in glob.split("/") or glob.strip("*/") == "":
            found.append("HOOKS: EXPECTED_HOOK_OUTPUTS glob %r must be relative to the worktree, "
                         "inside it, and narrower than the whole tree" % glob)
        else:
            clash = [o for o in owned if fnmatch.fnmatch(o, glob)]
            if clash:
                found.append("HOOKS: EXPECTED_HOOK_OUTPUTS glob %r matches OWNED_PATHS %s; a path the "
                             "package owns is not a hook output" % (glob, ", ".join(clash)))
    return found


DECL_KEYWORDS = r"(?:class|record|struct|enum|interface|trait|type|union)"
SOURCE_EXTS = (".cs", ".rs", ".py", ".ts", ".tsx", ".go", ".java", ".kt", ".swift")
SKIP_DIRS = {".git", ".agent-staging", ".discovery", "node_modules", "target", "bin", "obj", "dist", "__pycache__",
             ".venv", "venv"}
PASCAL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+\b")


def candidate_files(worktree: str) -> list[str]:
    """#621: the worktree's files, repo-relative: tracked and untracked-but-not-ignored, so a git-ignored
    directory (a Python `.venv`, a build cache) never yields a finding. Outside a git work tree (or with git
    missing) it walks the tree, skipping SKIP_DIRS."""
    try:
        proc = subprocess.run(["git", "-C", worktree, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                              capture_output=True, text=True, check=False)
    except OSError:
        proc = None
    if proc is not None and proc.returncode == 0:
        return [r for r in proc.stdout.split("\0")
                if r and not set(r.split("/")[:-1]) & SKIP_DIRS and os.path.isfile(os.path.join(worktree, r))]
    out: list[str] = []
    for dirpath, dirnames, files in os.walk(worktree):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        out.extend(os.path.relpath(os.path.join(dirpath, name), worktree) for name in files)
    return out


def closure_findings(lines: list[str], kind: str | None, worktree: str | None) -> list[str]:
    """#534: a blind unit author's world holds every repo type its staged signatures reach,
    transitively. A PascalCase name a signature of CONTRACT or SUPPORT reaches (#825: through the
    staged declarations that name leads to, one declaration at a time, never a whole staged
    file) that no staged text declares, but a source file of the worktree does (a record
    parameter, a property type, a generic argument), is a DEFECT: the spawn would return
    `GAP: <Type>`. Names only the repository declares count."""
    if kind != "unit-test-author" or not worktree or not os.path.isdir(worktree):
        return []
    seeds: list[str] = []
    decl: list[str] = []
    for field in ("CONTRACT", "SUPPORT_PATHS", "SUPPORT", "STYLE_SAMPLE", "FIXTURES", "SHARED_IDIOM"):
        body = field_body(lines, field)
        texts = [body]
        for token in LIST_SEPARATOR.split(body):
            path = token.strip(";")
            cand = path if os.path.isabs(path) else os.path.join(worktree, path)
            if path and os.path.isfile(cand):
                try:
                    with open(cand, encoding="utf-8", errors="replace") as handle:
                        texts.append(handle.read())
                except OSError:
                    pass
        decl.extend(texts)
        if field in ("CONTRACT", "SUPPORT"):
            seeds.extend(texts)
    # #825: per symbol, not per file. Only the names a signature of CONTRACT / SUPPORT reaches, through
    # the declarations of the staged text (a SUPPORT_PATHS file is a pool, never a seed), are required.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from stage_surface import reach
    names, _declared = reach(seeds, decl)
    world = "\n".join(decl)
    names = {n for n in names if n not in NOT_A_SURFACE
             and not re.search(r"\b%s\s+%s\b" % (DECL_KEYWORDS, re.escape(n)), world)}
    if not names:
        return []
    pattern = re.compile(r"\b%s\s+(%s)\b" % (DECL_KEYWORDS, "|".join(sorted(map(re.escape, names)))))
    found: dict[str, str] = {}
    scanned = 0
    for rel in candidate_files(worktree):
        if not rel.endswith(SOURCE_EXTS) or scanned >= 20000:
            continue
        scanned += 1
        full = os.path.join(worktree, rel)
        try:
            if os.path.getsize(full) > 1_000_000:
                continue
            with open(full, encoding="utf-8", errors="replace") as handle:
                for m in pattern.finditer(handle.read()):
                    found.setdefault(m.group(1), rel)
        except OSError:
            continue
    return ["SUPPORT: %s is reached by a staged signature and declared in %s, but in neither CONTRACT nor "
            "SUPPORT / SUPPORT_PATHS: stage it too (transitively: record parameters, property types, generic "
            "arguments), or the spawn returns GAP: %s" % (n, found[n], n) for n in sorted(found)]


def collaborator_findings(lines: list[str], kind: str | None, worktree: str | None) -> list[str]:
    """#857: a blind unit author's world holds the signature of every existing function or const a
    contract file imports from another repository file, because the unit's tests mock it. The CONTRACT
    field's `# path:` sections are read for TS/JS named imports and Python from-imports that resolve to
    a worktree file other than a contract file; a function or const declared there that no staged text
    (CONTRACT, SUPPORT, SUPPORT_PATHS files, ...) declares is a DEFECT: the spawn would return
    `GAP: cannot mock <name>`. compose_payloads.py stages these as `# collaborator` blocks in SUPPORT."""
    if kind != "unit-test-author" or not worktree or not os.path.isdir(worktree):
        return []
    contract = field_body(lines, "CONTRACT")
    sections: dict[str, str] = {}
    current = None
    for line in contract.splitlines():
        m = re.match(r"^\s*# path: (\S+)\s*$", line)
        if m:
            current = m.group(1)
            sections[current] = ""
        elif current is not None:
            sections[current] += line + "\n"
    if not sections:
        return []
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import stage_surface as ss

    def read(rel: str) -> str:
        try:
            with open(os.path.join(worktree, rel), encoding="utf-8", errors="replace") as handle:
                return handle.read()
        except OSError:
            return ""
    world: list[str] = [contract]
    for field in ("SUPPORT_PATHS", "SUPPORT", "STYLE_SAMPLE", "FIXTURES", "SHARED_IDIOM"):
        body = field_body(lines, field)
        world.append(body)
        for token in LIST_SEPARATOR.split(body):
            path = token.strip(";")
            cand = path if os.path.isabs(path) else os.path.join(worktree, path)
            if path and os.path.isfile(cand):
                world.append(read(os.path.relpath(cand, worktree)))
    staged = "\n".join(world)
    out: list[str] = []
    seen: set[str] = set()
    configs: dict = {}
    for rel, text in sections.items():
        lang = ss.language_of(rel)
        if lang is None:
            continue
        for spec, names in ss.imported_names(text, lang):
            hit = ss.resolve_module(spec, lang, rel, read, configs)
            if hit is None or hit[0] in sections:
                continue
            for name in names:
                if name in seen or not ss.signature_of(hit[1], name, lang) or ss.signature_of(staged, name, lang):
                    continue
                seen.add(name)
                out.append("SUPPORT: %s is imported by %s from %s and mocked by the unit's tests, but its signature is "
                           "in neither CONTRACT nor SUPPORT / SUPPORT_PATHS: stage it (compose_payloads.py adds a "
                           "`# collaborator` block), or the spawn returns GAP: cannot mock %s" % (name, rel, hit[0], name))
    return out


def integration_slice_findings(lines: list[str], kind: str | None, worktree: str | None) -> list[str]:
    """#533: an integration-test-author with no PROMISE_CHECKLIST while the run's
    `.discovery/checklists/<ID>.md` holds `[IT]`-tagged lines is a DEFECT: the
    integration slice reaches an author or the Phase 5 gate finds lines without a
    test. An author deliberately given none writes `PROMISE_CHECKLIST: none (<who owns the [IT] lines>)`."""
    if kind != "integration-test-author" or not worktree or field_body(lines, "PROMISE_CHECKLIST").strip():
        return []
    m = re.search(r"([\w.-]+?)\.excerpt\.md", field_body(lines, "DOSSIER"))
    path = os.path.join(worktree, ".discovery", "checklists", "%s.md" % m.group(1)) if m else ""
    try:
        text = open(path, encoding="utf-8").read() if path else ""
    except OSError:
        return []
    tagged = [l for l in text.splitlines() if "[IT]" in l]
    if not tagged:
        return []
    return ["PROMISE_CHECKLIST is missing: %s holds %d `[IT]` line(s) (the integration slice). Give them to this "
            "author, or write `PROMISE_CHECKLIST: none (<the payload that carries them>)`" % (os.path.relpath(path, worktree), len(tagged))]


def surface_findings(lines: list[str], kind: str | None, worktree: str | None) -> list[str]:
    """Checklist types the author's world does not carry: a DEFECT, naming
    which checklist line names the surface. Applies to unit-test-author
    always, and to integration-test-author whenever it carries a routed
    PROMISE_CHECKLIST (work-on.md Phase 4, issue #78)."""
    if kind not in ("unit-test-author", "integration-test-author"):
        return []
    checklist = field_body(lines, "PROMISE_CHECKLIST")
    if not checklist:
        return []
    known: list[str] = []
    for field in ("CONTRACT", "SUPPORT_PATHS", "SUPPORT", "STYLE_SAMPLE", "FIXTURES",
                  "SHARED_IDIOM"):
        body = field_body(lines, field)
        known.append(body)
        for token in LIST_SEPARATOR.split(body):
            path = token.strip(";")
            candidates = [path] if os.path.isabs(path) else (
                [os.path.join(worktree, path)] if worktree else []
            )
            for candidate in candidates:
                if os.path.isfile(candidate):
                    try:
                        with open(candidate, encoding="utf-8", errors="replace") as handle:
                            known.append(handle.read())
                    except OSError:
                        continue
    world = "\n".join(known)
    out: list[str] = []
    for number in sorted(field_line_numbers(lines, "PROMISE_CHECKLIST")):
        line = lines[number - 1]
        names = set(TYPE_REF.findall(line)) | set(CAMEL.findall(line))
        missing = sorted(
            n for n in names
            if n not in NOT_A_SURFACE and not re.search(r"\b%s\b" % re.escape(n), world)
        )
        for name in missing:
            out.append(
                "checklist line %d names %s, found in neither CONTRACT nor "
                "SUPPORT_PATHS / SUPPORT (nor STYLE_SAMPLE, FIXTURES, SHARED_IDIOM): "
                "%r. A blind author cannot invent a type's API: stage its "
                "signature surface under .agent-staging/contract-support/ and name "
                "it in SUPPORT_PATHS — or paste it under SUPPORT for a Read-less "
                "host — or the spawn returns GAP:."
                % (number, name, line.strip()[:80])
            )
    return out


SEAM_FACTS_MAX = 8
# `<function> refuses|requires <X> (path:line)`: a rule about code the tests must use, never its body.
SEAM_FACT = re.compile(r"^[A-Za-z_][\w.:#<>]*(?:\(\))?\s+(?:refuses|requires)\s+\S.*\s\((?:[\w.\-]+/)*[\w.\-]+:\d+\)$")
SEAM_EXAMPLE = re.compile(r"^EXAMPLE_TEST:\s+(\S+)$")
# What a line of code looks like and a rule never does.
SEAM_CODE = re.compile(
    r"```|[{};]|=>|\s=\s|:=|^(?:fn|def|let|const|var|return|if|else|for|while|class|struct|impl|pub|public|private|"
    r"import|using|from|assert\w*|await|new)\b"
)


def seam_facts_findings(lines: list[str], kind: str | None) -> list[str]:
    """Optional SEAM_FACTS of a test author: a rule about existing code the tests must use, whose doc
    comment says nothing about it. Each line is `<function> refuses|requires <X> (path:line)`, at most
    one more line is `EXAMPLE_TEST: <path>` (a path only, to copy the setup from). A code block, a
    line that looks like code, a line past the cap or one that matches neither shape is a DEFECT:
    the blind author is handed a rule, never a body."""
    if kind not in ("unit-test-author", "integration-test-author"):
        return []
    body = field_body(lines, "SEAM_FACTS")
    if not body.strip():
        return []
    out: list[str] = []
    facts = examples = 0
    for raw in body.split("\n"):
        line = raw.strip()
        if not line or line == "|" or line.startswith("#"):
            continue
        shown = line[:80]
        if SEAM_CODE.search(line):
            out.append("SEAM_FACTS: %r looks like code (a block, a statement or a body); a seam fact is one rule, "
                       "`<function> refuses|requires <X> (path:line)`, never a body." % shown)
        elif SEAM_EXAMPLE.match(line):
            examples += 1
            if examples > 1:
                out.append("SEAM_FACTS: more than one EXAMPLE_TEST; name the one existing test to copy the setup from.")
        elif len(line) > 200 or not SEAM_FACT.match(line):
            out.append("SEAM_FACTS: %r is not `<function> refuses|requires <X> (path:line)` (at most 200 characters) "
                       "or `EXAMPLE_TEST: <path>`." % shown)
        else:
            facts += 1
    if facts > SEAM_FACTS_MAX:
        out.append("SEAM_FACTS has %d fact lines, past the cap of %d: keep only what the contract docs leave silent." % (facts, SEAM_FACTS_MAX))
    return out


def field_command(lines: list[str], name: str) -> tuple[int, str]:
    """(line number, command text) of a command field — its inline value, or
    the first body line of a `NAME: |` block. (0, '') when absent."""
    for number, found, rest in field_lines(lines):
        if found != name:
            continue
        if rest and rest != "|":
            return number, rest.split("#", 1)[0].strip()
        for offset, line in enumerate(lines[number:], number + 1):
            if line.strip():
                return offset, line.strip().split("#", 1)[0].strip()
        return number, ""
    return 0, ""


def simple_commands(command: str) -> list[list[str]]:
    """The simple commands of a one-line command, split on `&&`, `||`, `;` and
    `|` (not quote-aware: a command field holds a plain invocation, and a
    separator inside quotes only yields an extra harmless fragment)."""
    return [c.split() for c in re.split(r"&&|\|\||;|\|", command) if c.split()]


def unwrap_run_tests(tokens: list[str]) -> list[str]:
    """`python3 .../run_tests.py --log F -- bash a.sh` -> `bash a.sh`: the
    wrapper's own options end at the first `--`, and what follows is the shell
    command it runs, not arguments of python3 (issue #363). Tokens unchanged
    when this is not a run_tests wrapper or it has no `--`."""
    for index, token in enumerate(tokens[:2]):
        if re.fullmatch(r"run_tests(\.py)?", os.path.basename(token.strip("\"'"))):
            if "--" in tokens[index + 1:]:
                return tokens[tokens.index("--", index + 1) + 1:]
            return tokens
    return tokens


def verb_findings(lines: list[str], worktree: str | None) -> list[str]:
    """A command field whose verb contradicts the named script's shebang."""
    out: list[str] = []
    for field in COMMAND_FIELDS:
        number, command = field_command(lines, field)
        if not command:
            continue
        found = False
        for simple in simple_commands(command):
            tokens = [t for t in simple if not ENV_ASSIGNMENT.match(t)]
            if tokens and os.path.basename(tokens[0]) == "env":
                tokens = tokens[1:]
            tokens = unwrap_run_tests(tokens)
            tokens = [t for t in tokens if not ENV_ASSIGNMENT.match(t)]
            if not tokens:
                continue
            verb_family = interpreter_family(tokens[0])
            if verb_family is None:
                continue
            for token in tokens[1:]:
                if token.startswith("-") or not ("/" in token or re.search(r"\.\w+$", token)):
                    continue
                candidates = [token] if os.path.isabs(token) else [
                    os.path.join(worktree, token) if worktree else token
                ]
                path = next((c for c in candidates if os.path.isfile(c)), None)
                if path is None:
                    continue
                family, shebang = shebang_family(path)
                if family is None or family == verb_family:
                    continue
                out.append(
                    "line %d: %s runs %s with %r, but its shebang says %r (%s). A verb "
                    "that contradicts the shebang lints clean and dies at run time; "
                    "copy the verified invocation." % (number, field, token, tokens[0], shebang, family)
                )
                found = True
                break
            if found:
                break
    return out


def read_lines(path: str) -> list[str]:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().splitlines()
    except OSError as err:
        print("check_payload: cannot read %s: %s" % (path, err), file=sys.stderr)
        raise SystemExit(2)


def field_value(lines: list[str], name: str) -> str:
    for _, found, rest in field_lines(lines):
        if found == name:
            return rest.split()[0] if rest else ""
    return ""


def field_line_numbers(lines: list[str], name: str) -> set[int]:
    """Every line number a field occupies: its own line plus its block body."""
    out: set[int] = set()
    for number, found, rest in field_lines(lines):
        if found != name:
            continue
        out.add(number)
        if rest == "|":
            for offset, line in enumerate(lines[number:], number + 1):
                if line.strip() and line[:1] not in (" ", "\t"):
                    break
                out.add(offset)
    return out


def agent_tools(kind: str, host: str) -> list[str] | None:
    """The target agent's tool list under a host, read from the file that
    loads there: `sub-agents/<kind>.md`'s top-level `tools:`."""
    if host != "claude":
        return None
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(repo, "sub-agents", kind + ".md")
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as err:
        print("check_payload: cannot read the agent file %s: %s" % (path, err),
              file=sys.stderr)
        raise SystemExit(2)
    if not text.startswith("---\n"):
        print("check_payload: %s has no front matter" % path, file=sys.stderr)
        raise SystemExit(2)
    for line in text.split("\n")[1:]:
        if line == "---":
            break
        match = re.match(r"^tools:\s*(.+)$", line)
        if match:
            return [t.strip() for t in match.group(1).split(",") if t.strip()]
    print("check_payload: %s declares no tools: line" % path, file=sys.stderr)
    raise SystemExit(2)


def section_text(text: str, heading: str) -> str | None:
    """A `## ` section's lines, heading included, up to the next heading of level 1 or 2. A `## ` line
    inside a code fence is text of the section, not a heading."""
    lines = text.splitlines()
    heads = _load_script("dossier_edit").headings(lines)
    start = next((i for i, _level, _title in heads if lines[i].rstrip() == heading), None)
    if start is None:
        return None
    end = next((i for i, level, _title in heads if i > start and level <= 2), len(lines))
    return "\n".join(lines[start:end]).rstrip("\n")


# Agents whose Claude Code Read is confined by the plugin's PreToolUse hook
# (shared/blind-read.ts): a path is readable only when one of these directory
# names is a segment of it. shared/test/shared.test.ts keeps the two lists equal.
HOOK_READ_SCOPE = {
    "unit-test-author": (".agent-staging", "tests", "test", "__tests__", "spec", "test-support", "testing"),
}


# Co-located test files the hook admits by basename (mirrors BLIND_READ_FILES in shared/blind-read.ts).
HOOK_READ_FILES = ("*_test.sh", "*_test.py", "*_test.go", "*.test.ts", "*.test.tsx", "*.test.js", "*.test.jsx", "*.spec.ts", "*.spec.tsx", "*.spec.js", "*.spec.jsx")


def round_relaxes_signals(kind: str | None, round_value: str | None, prior_crs: bool) -> bool:
    """True for a Phase 7 check round: ROUND > 1 with PRIOR_CRS carries no
    SIGNALS (round 1 established them; later rounds review change requests
    against what round 1 saw — phase-7.md, compose_payloads.py)."""
    if kind != "reviewer":
        return False
    value = (round_value or "1").strip()
    return value.isdigit() and int(value) > 1 and prior_crs


TEST_FRAMEWORK_REF = re.compile(r"Microsoft\.NET\.Test\.Sdk|xunit|nunit|MSTest|TUnit", re.I)


TEST_PROJECT_DIR = re.compile(r"(?:^|/)[^/]+\.(?:Unit|Integration)?Tests/")  # #515, mirrors blind-read.ts


def in_test_project(path: str) -> bool:
    """True when the nearest ancestor directory holding a csproj holds one that references
    a test framework: a test project of the target repository whatever it is named
    (mirrors `inTestProject` in shared/blind-read.ts)."""
    d = os.path.dirname(os.path.abspath(path))
    if TEST_PROJECT_DIR.search(d + "/"):
        return True
    while True:
        try:
            for f in os.listdir(d):
                if f.endswith(".csproj"):
                    with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                        if TEST_FRAMEWORK_REF.search(fh.read()):
                            return True
        except OSError:
            pass
        parent = os.path.dirname(d)
        if parent == d:
            return False
        d = parent


def readable(path: str, kind: str | None) -> bool:
    """Whether a Read-granted agent may open the path under Claude Code."""
    scope = HOOK_READ_SCOPE.get(kind or "")
    if scope is None or any(seg in scope for seg in path.split("/")[:-1]):
        return True
    base = path.rsplit("/", 1)[-1]
    if kind in HOOK_READ_SCOPE and any(len(base) > len(g) - 1 and base.endswith(g[1:]) for g in HOOK_READ_FILES):
        return True
    return in_test_project(path)


def dead_letter_findings(lines: list[str], kind: str | None,
                         tools: list[str] | None,
                         allow_paths: list[str] | None = None) -> tuple[list[str], list[str]]:
    """Paths and read instructions handed to an agent that cannot read them:
    every one is a dead letter, in a field or in prose. That is every path when
    the tool list grants no Read, and every path outside the hook's read scope
    when it grants a confined Read."""
    if tools is None:
        return [], []
    scoped = "Read" in tools and (kind or "") in HOOK_READ_SCOPE
    if "Read" in tools and not scoped:
        return [], []
    granted = ", ".join(tools)
    if scoped:
        granted += "; Read confined to " + ", ".join(HOOK_READ_SCOPE[kind or ""])
    defects: list[str] = []
    warnings: list[str] = []
    test_lines = field_line_numbers(lines, "TEST_PATHS")
    field_of: dict[int, str] = {}
    for name in PASTED_FORM:
        for number in field_line_numbers(lines, name):
            field_of[number] = name
    for number, line in enumerate(lines, 1):
        if number in test_lines:
            continue
        # #156: an inline-code span is prose (a log group name, a route shape),
        # not a path handed to the agent — match outside the backticks.
        for match in ABS_PATH.finditer(CODE_SPAN.sub("` `", unvar(line))):
            token = match.group(1)
            if scoped and readable(token, kind):
                continue
            if token in (allow_paths or ()):
                continue  # named by --allow-path: the author vouches for it
            field = field_of.get(number)
            if field:
                defects.append(
                    "line %d: %s names the path %s, but %s cannot read it under this "
                    "host (tools: %s) — a dead letter; %s."
                    % (number, field, token, kind or "the agent", granted, PASTED_FORM[field])
                )
            else:
                defects.append(
                    "line %d: the path %s is handed to an agent that cannot read it "
                    "(tools: %s) — a dead letter in prose as much as "
                    "in a field; paste the content the path was meant to carry."
                    % (number, token, granted)
                )
        if READ_VERB.search(line) and not scoped:
            warnings.append(
                "line %d: %r tells an agent with no Read (tools: %s) to read "
                "something. The instruction is a dead letter; paste what it should "
                "see, or drop the sentence." % (number, line.strip()[:80], granted)
            )
    if "Edit" not in tools:
        for number in sorted(test_lines):
            for match in ABS_PATH.finditer(lines[number - 1]):
                path = match.group(1)
                if os.path.exists(path) and not (scoped and readable(path, kind)):
                    defects.append(
                        "line %d: TEST_PATHS %s already exists, and the agent has "
                        "neither Read nor Edit (tools: %s): Write is whole-file and "
                        "refuses a file the agent has not read, so the spawn returns "
                        "GAP: with its draft undelivered. Delete it first with "
                        "safe_revert.py --delete, then lint the spawn-time state "
                        "(work-on.md Phase 4)." % (number, path, granted)
                    )
    return defects, warnings


# A system binary path counts as a path only where it starts a command line or
# a code span (`/bin/bash x.sh`); in prose it names an interpreter, not a file.
SYSTEM_BIN = re.compile(r"/(?:usr/)?(?:local/)?s?bin/")
CODE_SPAN = re.compile(r"`[^`]*`")
COMMAND_SHAPED = re.compile(r"(?:^|\n)[ \t]*$|`$")


def bounded_read_findings(lines: list[str], kind: str | None,
                          tools: list[str] | None) -> list[str]:
    """A path an agent with Read may only partly see cannot be bounded by an
    instruction: the permitted part is extracted to its own file first."""
    if tools is not None and "Read" not in tools:
        return []
    out: list[str] = []
    for number, name, rest in field_lines(lines):
        if name in QUOTED_FIELDS:
            continue  # quoted material, not an instruction (#362)
        body = field_body(lines, name)
        paths = [m.group(1) for m in ABS_PATH.finditer(unvar(body))
                 if not SYSTEM_BIN.match(m.group(1)) or COMMAND_SHAPED.search(body[:m.start()])]
        if not paths:
            continue
        phrase = PARTIAL_READ.search(body)
        if phrase:
            out.append(
                "line %d: %s names %s beside %r — a read that cannot be bounded: an "
                "agent with Read reaches every byte of the file whatever the "
                "instruction says. Extract the permitted part to its own file under "
                ".agent-staging/ and name that." % (number, name, paths[0], phrase.group(0))
            )
        elif kind == "integration-test-author" and name == "DOSSIER" and "/.discovery/" in paths[0]:
            out.append(
                "line %d: DOSSIER %s is a dossier under .discovery/, not an excerpt. "
                "The integration author may see ## Problem, ## Approach and "
                "## Acceptance criteria only, and a Read with no limit returns the "
                "whole file, ## Build log included: generate the excerpt under "
                ".agent-staging/ and name that." % (number, paths[0])
            )
    return out


DIAGRAM_STEM = re.compile(r"^(?:seq|c1|c4)-[A-Za-z0-9][A-Za-z0-9_-]{0,75}$")  # vr_promote.STEM_RE plus the three prefixes


def _under(child: str, parent: str) -> bool:
    child, parent = os.path.realpath(child), os.path.realpath(parent)
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def diagram_author_findings(lines: list[str], kind: str | None,
                            live_dossier: str | None) -> tuple[list[str], list[str]]:
    """The diagram author's DIAGRAMS_NEW must be the stems of the dossier's
    `Diagrams new:` line (reusing validate_pipeline.parse_diagrams_new), or
    `none`; each stem starts seq-, c1- or c4- (what vr_promote promotes and the
    dashboard's arch tab shows). OUT_DIR sits under REPO and WORK_DIR under
    OUT_DIR: the agent writes only there."""
    if kind != "diagram-author":
        return [], []
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from validate_pipeline import (DIAGRAMS_AFFECTED_RE, DIAGRAMS_NEW_RE, branch_markers, parse_diagrams_affected,
                                   parse_diagrams_new)
    defects: list[str] = []
    warnings: list[str] = []
    body = field_body(lines, "DIAGRAMS_NEW")
    if body.strip():
        text = ",".join(piece.strip() for piece in body.splitlines() if piece.strip())
        stems = parse_diagrams_new(text)
        if not stems and text.strip().strip("`").lower() != "none":
            defects.append(
                "DIAGRAMS_NEW %r names no stem: write `none`, or one `<stem> \u2014 <what>` "
                "per line, verbatim from the dossier's `Diagrams new:` line." % text[:60])
        for stem in stems:
            if not DIAGRAM_STEM.match(stem):
                defects.append(
                    "DIAGRAMS_NEW stem %r is not valid: a stem starts seq-, c1- or c4- and holds "
                    "letters, digits, `_` and `-` only (vr_promote refuses any other)." % stem)
    else:
        stems = []
    repo, out_dir, work_dir = (field_value(lines, n) for n in ("REPO", "OUT_DIR", "WORK_DIR"))
    if repo and out_dir and out_dir.startswith("/") and not _under(out_dir, repo):
        defects.append("OUT_DIR %s is not under REPO %s: the agent writes only inside the repo's "
                       ".discovery/visual-review/<ID>/." % (out_dir, repo))
    if out_dir and work_dir and work_dir.startswith("/") and not _under(work_dir, out_dir):
        defects.append("WORK_DIR %s is not under OUT_DIR %s: vr_prepare writes `work/` inside it."
                       % (work_dir, out_dir))
    dossier = live_dossier
    dossier_id = field_value(lines, "DOSSIER_ID")
    if dossier is None and repo and dossier_id:
        ddir = os.path.join(repo, ".discovery", "dossiers")
        if os.path.isdir(ddir):
            found = sorted(f for f in os.listdir(ddir)
                           if f.startswith(dossier_id + "-") and f.endswith(".md"))
            dossier = os.path.join(ddir, found[0]) if found else None
    if dossier and os.path.isfile(dossier):
        try:
            with open(dossier, encoding="utf-8") as handle:
                dossier_text = handle.read()
                match = DIAGRAMS_NEW_RE.search(dossier_text)
        except OSError as err:
            print("check_payload: cannot read %s" % err, file=sys.stderr)
            raise SystemExit(2)
        expected = parse_diagrams_new(match.group(1)) if match else []
        # DECISION: the branch rule (validate_pipeline.py --branch-rule) over the criteria; yes means decision.json is written
        words = branch_markers(dossier_text)
        decision = (field_value(lines, "DECISION") or "").strip().strip("`").lower().split(" ")[0]
        if decision not in ("", "yes", "no"):
            defects.append("DECISION %r is not `yes` or `no`: copy the branch rule's answer "
                           "(`validate_pipeline.py --dossier <ID> --branch-rule`)." % decision)
        elif words and decision != "yes":
            defects.append(
                "the dossier's acceptance criteria name branches (%s) but the payload has DECISION %s: a change "
                "with branches needs decision.json, so write `DECISION: yes`." % (", ".join(words[:5]), decision or "(absent)"))
        elif not words and decision == "yes":
            defects.append("DECISION: yes but the branch rule finds no branch word in the dossier's acceptance criteria: "
                           "write `DECISION: no` (the author would draw a decision flow nothing asks for).")
        # AFFECTED: the existing diagrams the change touches (the dossier's `Diagrams affected:` stems plus the diagrams anchored in
        # files the contract commit touches, from validate_pipeline.affected_diagrams_stage3): one `<stem> \u2014 <why>` per line, or `none`.
        # The author drafts the update of each (stage 3 shows every diagram part). A bare `none` on the dossier line is old but valid.
        aff_match = DIAGRAMS_AFFECTED_RE.search(dossier_text)
        aff_expected = parse_diagrams_affected(aff_match.group(1)) if aff_match else []
        aff_body = field_body(lines, "AFFECTED")
        aff_text = ",".join(x.strip() for x in aff_body.splitlines() if x.strip())
        aff_stems = [x for x in parse_diagrams_affected(aff_text)] if aff_text.strip().strip("`").lower() != "none" else []
        if aff_expected and not set(aff_expected) <= set(aff_stems):
            defects.append(
                "AFFECTED names %s but the dossier's `Diagrams affected:` line lists %s: the author drafts (or states `unchanged`) "
                "every diagram on that line; add the missing stems (`<stem> \u2014 <why>`)."
                % (", ".join(aff_stems) or ("none" if aff_body.strip() else "(absent)"), ", ".join(aff_expected)))
        if stems != expected:
            defects.append(
                "DIAGRAMS_NEW names %s, the dossier's `Diagrams new:` line lists %s. The author writes "
                "a draft per stem it is told; a stem the dossier does not list is an unreviewed tab, "
                "a stem left out is a Phase 3 defect."
                % (", ".join(stems) or "none", ", ".join(expected) or "none"))
    else:
        warnings.append(
            "DIAGRAMS_NEW was not compared with a dossier (none found under REPO/.discovery/dossiers "
            "for %s): pass --live-dossier <the run's live copy>." % (dossier_id or "DOSSIER_ID"))
    return defects, warnings


def excerpt_findings(lines: list[str], kind: str | None,
                     live_dossier: str | None) -> tuple[list[str], list[str]]:
    """The integration author's DOSSIER excerpt must equal the live dossier's
    three sections byte for byte at the moment the payload ships."""
    if kind != "integration-test-author":
        return [], []
    excerpt = field_value(lines, "DOSSIER")
    if not excerpt or "/.discovery/" in excerpt or not os.path.isfile(excerpt):
        return [], []
    if live_dossier is None:
        return [], [
            "DOSSIER %s was not compared against the live dossier: pass "
            "--live-dossier <the run's live copy> so a criterion edited after the "
            "excerpt was written is refused instead of shipped." % excerpt
        ]
    try:
        with open(excerpt, encoding="utf-8") as handle:
            excerpt_text = handle.read()
        with open(live_dossier, encoding="utf-8") as handle:
            live_text = handle.read()
    except OSError as err:
        print("check_payload: cannot read %s" % err, file=sys.stderr)
        raise SystemExit(2)
    defects: list[str] = []
    # compose_payloads.py swaps the dossier id for the ticket key in the excerpt
    # (#197); the live dossier is compared the same way. `ticket:` wins, `jira:` is the old name.
    fm_id = re.search(r"^id:\s*(\S+)\s*$", live_text, re.M)
    fm_jira = (re.search(r"^ticket:\s*(\S+)\s*$", live_text, re.M)
               or re.search(r"^jira:\s*(\S+)\s*$", live_text, re.M))
    if fm_id:
        live_text = re.sub(re.escape(fm_id.group(1)), fm_jira.group(1) if fm_jira else "", live_text)
    for heading in EXCERPT_SECTIONS:
        ours, theirs = section_text(excerpt_text, heading), section_text(live_text, heading)
        if theirs is None:
            defects.append("the live dossier %s has no %r section." % (live_dossier, heading))
        elif ours is None:
            defects.append(
                "DOSSIER %s lacks the %r section the live dossier carries." % (excerpt, heading)
            )
        elif ours != theirs:
            defects.append(
                "DOSSIER %s: %r differs from the live dossier's. The excerpt is derived "
                "state — regenerate it from %s in the turn that spawns, after every "
                "dossier edit." % (excerpt, heading, live_dossier)
            )
    return defects, []


# An UPPER_SNAKE token that plausibly names an env var or a fixture handle.
ENV_NAME = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
ENV_KEYWORD = re.compile(r"URL|DATABASE|DB|HOST|DSN|PATH|DIR|USER|POOL")
# A verb that states what the env var / fixture DOES, not merely names it.
BEHAVIOUR_VERB = re.compile(
    r"\b(targets|points|connects|is the same|uses|returns)\b", re.IGNORECASE
)
# A sentence phrased as an instruction to discover the fact, never a claim.
INSTRUCTION_START = re.compile(r"^\s*(discover|check|run|find)\b", re.IGNORECASE)
VERIFIED_NOTE = re.compile(r"\bverified\s*:", re.IGNORECASE)


def env_claim_findings(lines: list[str]) -> list[str]:
    """A prose line stating what an env var or fixture mechanism does, with
    no `verified: <command run>` note on this line or the next, and not
    phrased as a discovery instruction (issue #75) — a WARNING: an
    orchestrator can check this empirically, but a blind agent cannot check
    it at all, so an unverified claim ships only as an instruction to look."""
    out: list[str] = []
    for number, line in enumerate(lines, 1):
        if INSTRUCTION_START.match(line):
            continue
        names = [n for n in ENV_NAME.findall(line) if ENV_KEYWORD.search(n)]
        if not names or not BEHAVIOUR_VERB.search(line):
            continue
        nearby = line if number >= len(lines) else line + "\n" + lines[number]
        if VERIFIED_NOTE.search(nearby):
            continue
        out.append(
            "line %d: %r states what %s does, with no `verified: <command run>` "
            "note on this line or the next. Verify it in a shell and paste the "
            "command beside the claim, or rewrite the sentence as a discovery "
            "instruction (references/payloads/README.md, the env-claim field "
            "rule)." % (number, line.strip()[:80], ", ".join(names))
        )
    return out


def unproven_findings(lines: list[str], kind: str | None) -> list[str]:
    """#806: a test author gets no contract line marked `(unproven)`: its dependency failure-path promise has no
    `PROBE:` output yet. Run the probe, or drop the promise, before the fan-out."""
    if kind not in ("unit-test-author", "integration-test-author"):
        return []
    return ["line %d: %r is marked `(unproven)`: a promise about a dependency's failure path with no `PROBE:` output "
            "is never handed to a test author. Run the probe against the locked version and paste its output, or "
            "drop the promise (references/plan/phase-4.md, `## Contract`)." % (n, ln.strip()[:80])
            for n, ln in enumerate(lines, 1) if "(unproven)" in ln]


def assertion_form_findings(lines: list[str], kind: str | None, strict: bool = False) -> list[str]:
    """A checklist line that states the whole result names its assertion form.

    `strict` returns only the lines that state a result literal (a defect, LRN-0144); the
    default returns the looser "exactly" lines, which stay a warning."""
    if kind != "unit-test-author":
        return []
    out: list[str] = []
    for number in sorted(field_line_numbers(lines, "PROMISE_CHECKLIST")):
        line = lines[number - 1]
        hit = WHOLE_VALUE_LITERAL if strict else WHOLE_VALUE_HINT
        if strict is False and WHOLE_VALUE_LITERAL.search(line):
            continue  # reported as a defect by the strict pass
        if hit.search(line) and not ASSERTION_TAG.search(line):
            out.append(
                "checklist line %d states a whole result with no assertion-form tag: "
                "%r. Tag it [whole-value] — one equality over the whole value, never "
                "a length or membership check — or [member] for membership of the "
                "whole element (references/formats/dossier.md, the observability checklist)."
                % (number, line.strip()[:80])
            )
    return out


def property_line_findings(lines: list[str], kind: str | None) -> list[str]:
    """A `[property: <kind>]` checklist line names a known kind and its
    generator's `domain:`, and travels beside a PROPERTY_LIBRARY that names a
    library (12c)."""
    if kind not in ("unit-test-author", "integration-test-author"):
        return []
    numbers = sorted(field_line_numbers(lines, "PROMISE_CHECKLIST"))
    # a wrapped checklist line continues on the next indented line, so a tag or
    # a domain on the continuation counts for the line it continues
    entries: list[tuple[int, str]] = []
    for number in numbers:
        line = lines[number - 1]
        if entries and not CHECKLIST_ENTRY.match(line):
            entries[-1] = (entries[-1][0], entries[-1][1] + "\n" + line)
        else:
            entries.append((number, line))
    out: list[str] = []
    tagged = 0
    for number, text in entries:
        m = PROPERTY_TAG.search(text)
        if not m:
            continue
        tagged += 1
        head = text.strip().splitlines()[0][:80]
        if (m.group(1) or "") not in PROPERTY_KINDS:
            out.append(
                "checklist line %d: %r names property kind %r; use one of %s, or drop the tag "
                "and keep the line an example test (references/formats/dossier.md, property lines)."
                % (number, head, m.group(1) or "", ", ".join(PROPERTY_KINDS)))
        if not PROPERTY_DOMAIN.search(text):
            out.append(
                "checklist line %d: %r is a property line with no `domain:` — name the inputs "
                "its generator builds by construction, boundaries included, so the property "
                "never runs on filtered, trivial cases." % (number, head))
    if tagged:
        lib = (field_value(lines, "PROPERTY_LIBRARY") or "").strip()
        if not lib or lib.lower().startswith("none"):
            out.append(
                "%d checklist line(s) carry [property: ...] but PROPERTY_LIBRARY names no "
                "library: the author cannot add one, so drop the tags (example tests only) "
                "or name the library the repository declares." % tagged)
    return out


DOC_QUOTE = re.compile(r'\bdoc:\s*["\u201c]([^"\u201d]+)["\u201d]')
_COMMENT_LEAD = re.compile(r"^\s*(?:///?!?|//!|\*+/?|#+|--|;+|\"{3}|\'{3})\s?")


def _comment_text(text: str) -> str:
    """Stub text with comment markers dropped and whitespace collapsed, so a
    verbatim phrase wrapped over several comment lines still matches."""
    kept = [_COMMENT_LEAD.sub("", line).rstrip() for line in text.splitlines()]
    return " ".join(" ".join(kept).split())


def stripped_contract_text(worktree: str | None, live_dossier: str | None) -> tuple[str, str]:
    """(text, note). The text is the dossier's `## Contract` section when the profile strips contract
    docs (`contract_docs: strip_before_push`): after the strip it is the only place that holds the doc
    lines (#922). The dossier is `--live-dossier`, else the one of the worktree's run. The note ends the
    refusal of a quote and says where else it was looked for, or why the dossier did not count; it is ""
    under any other setting. Any error gives no text, so the quote is refused."""
    if not worktree:
        return "", (" The dossier was not read: no --worktree. Under contract_docs: strip_before_push, lint "
                    "with --worktree.")
    try:
        if _load_script("repo_profile").get(worktree, "contract_docs") != "strip_before_push":
            return "", ""
        path = live_dossier
        if not path:
            surface = _load_script("contract_surface")
            dc = surface.dc
            top = dc.toplevel(worktree) or worktree
            ident, how = surface.current_dossier(top)
            path = dc.resolve_dossier(top, ident, required=False, also=(dc.main_checkout(top),))
            if not path:
                why = "no .discovery/dossiers/%s.md or %s-*.md" % (ident, ident) if ident else how
                return "", " The profile strips contract docs, and the dossier was not found: %s." % why
        with open(path, encoding="utf-8") as handle:
            section = section_text(handle.read(), "## Contract")
    except Exception as exc:  # noqa: BLE001
        return "", " The dossier was not found or not read: %s." % exc
    if not section:
        return "", " The profile strips contract docs, and %s has no `## Contract` section." % path
    return section, " It is not in the `## Contract` of %s." % path


def doc_quote_findings(lines: list[str], kind: str | None, worktree: str | None,
                       live_dossier: str | None = None) -> tuple[list[str], list[str]]:
    """Item 4 of the contract-quality sweep: a checklist line quotes the doc
    comment it derives from, `doc: "<verbatim phrase>"`, and the phrase is a
    substring of the contract text the author reads. A quote found nowhere is
    a defect (the orchestrator reworded or invented the promise). Under
    `contract_docs: strip_before_push` the dossier's `## Contract` counts too. Once any line
    of the checklist quotes, a line with no quote is one aggregated warning:
    the writer has adopted the form, and a bare line is its own reading."""
    if kind not in ("unit-test-author", "integration-test-author"):
        return [], []
    numbers = sorted(field_line_numbers(lines, "PROMISE_CHECKLIST"))
    entries: list[tuple[int, str]] = []
    for number in numbers:
        line = lines[number - 1]
        if not line.strip() or line.strip().startswith("PROMISE_CHECKLIST"):
            continue
        if entries and not CHECKLIST_ENTRY.match(line):
            entries[-1] = (entries[-1][0], entries[-1][1] + "\n" + line)
        else:
            entries.append((number, line))
    entries = [(n, e) for n, e in entries if CHECKLIST_ENTRY.match(e.splitlines()[0])]
    if not entries:
        return [], []
    body = field_body(lines, "CONTRACT")
    source = body
    one = body.split()
    # A staged CONTRACT reads `<path> (staged — read it whole, ...)`: the path is the first token.
    if one and not body.lstrip().startswith("|") and (len(one) == 1 or os.path.isfile(
            one[0] if os.path.isabs(one[0]) or not worktree else os.path.join(worktree, one[0]))):
        path = one[0]
        if worktree and not os.path.isabs(path):
            path = os.path.join(worktree, path)
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8", errors="replace") as handle:
                    source = handle.read()
            except OSError:
                source = body
    haystack = _comment_text(source)
    stripped: tuple[str, str] | None = None  # read only when a quote is not in the stub
    defects: list[str] = []
    missing = quoted = 0
    for number, text in entries:
        quotes = DOC_QUOTE.findall(text)
        if not quotes:
            missing += 1
            continue
        quoted += 1
        for quote in quotes:
            wanted = " ".join(quote.split())
            if wanted not in haystack:
                if stripped is None:
                    text_, note = stripped_contract_text(worktree, live_dossier)
                    stripped = _comment_text(text_), note
                if wanted in stripped[0]:
                    continue
                defects.append(
                    "checklist line %d quotes doc: %r, which is not in the stub's doc comments. "
                    "A checklist line is derived from a documented promise: copy the phrase "
                    "verbatim, or fix the doc comment first (contract-quality item 4).%s"
                    % (number, quote[:80], stripped[1]))
    warnings = []
    if missing and quoted and haystack:
        warnings.append(
            "%d checklist line(s) carry no `doc: \"<verbatim phrase>\"` quote of the doc comment "
            "they derive from; the line is then the orchestrator's reading, not the contract's "
            "(references/formats/dossier.md, the observability checklist)." % missing)
    return defects, warnings


def negative_input_findings(lines: list[str], kind: str | None) -> list[str]:
    """A negative checklist line names the isolating input every other guard admits."""
    if kind not in ("unit-test-author", "integration-test-author"):
        return []
    out: list[str] = []
    for number in sorted(field_line_numbers(lines, "PROMISE_CHECKLIST")):
        line = lines[number - 1]
        if NEGATIVE_HINT.search(line) and not ISOLATING_INPUT.search(line):
            out.append(
                "checklist line %d has a negative outcome with no isolating input: "
                "%r. Add `input: <value>` that every other guard on that path admits, "
                "so only the guard under test refuses it (work-on phase 3, promise "
                "checklist derivation)." % (number, line.strip()[:80])
            )
    return out


# #433: the unit-author gate: a PROMISE_CHECKLIST past this many lines is split before the spawn.
UNIT_CHECKLIST_MAX = 20


def unit_size_findings(lines: list[str], kind: str | None) -> list[str]:
    """#433: a unit-test-author package past the size gate is split before the
    spawn, not after a GAP: the harness file first, then one author per further
    file once they share no file."""
    if kind != "unit-test-author":
        return []
    out: list[str] = []
    checklist = [n for n in field_line_numbers(lines, "PROMISE_CHECKLIST") if lines[n - 1].strip() and lines[n - 1][:1] in (" ", "\t")]
    files = [p for p in re.split(r"[,\s]+", field_body(lines, "TEST_PATHS")) if p and not p.endswith("/")]
    if len(checklist) > UNIT_CHECKLIST_MAX:
        split = ("split it by test file: the harness file first, then one author per further file, "
                 "run concurrently once they share no file" if len(files) > 1
                 else "split the package by behaviour into more test files")
        out.append("PROMISE_CHECKLIST has %d lines, past the unit-author gate of %d (%d TEST_PATHS file(s)): %s."
                   % (len(checklist), UNIT_CHECKLIST_MAX, len(files), split))
    return out


TOOLCHAIN_HOOK = re.compile(r"\b(cargo|clippy|rustfmt|npm|npx|yarn|pnpm|prettier|eslint|dotnet|gofmt|go (?:fmt|vet)|black|ruff|mypy)\b")


def commit_env_findings(lines: list[str], kind: str | None) -> list[str]:
    """#458: a hook that runs toolchain binaries refuses every commit with exit
    127 when the agent's shell lacks them on PATH; the commit step carries the
    run's `--path-prepend` as COMMIT_ENV."""
    if kind != "implementer" or field_body(lines, "COMMIT_ENV").strip():
        return []
    hooks = field_body(lines, "HOOKS")
    if hooks.strip().startswith("none") or not TOOLCHAIN_HOOK.search(hooks):
        return []
    return ["HOOKS names a toolchain step but the payload has no COMMIT_ENV: the hook exits 127 (command not "
            "found) when the agent's shell lacks the toolchain on PATH. Add the run's `--path-prepend` as "
            "COMMIT_ENV (compose_payloads.py --path-prepend DIR), e.g. export PATH=\"$HOME/.cargo/bin:$PATH\"."]


def sentinel_findings(path: str) -> list[str]:
    """#460/#465: every payload, of every kind, ends in `PAYLOAD-END: <file stem>
    <8-hex hash>`; the hash is sha256 over `<stem>\n` + the text before that line,
    as compose_payloads.payload_sentinel writes it."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return []
    stripped = text.rstrip()
    start = stripped.rfind("\n") + 1
    last = stripped[start:].strip()
    label = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.splitext(os.path.basename(path))[0]).strip("-") or "payload"
    how = "seal it with `compose_payloads.py --seal %s`" % path
    match = re.fullmatch(r"PAYLOAD-END: (\S+) ([0-9a-f]{8})", last)
    if not match:
        return ["the last non-empty line is not `PAYLOAD-END: %s <8-hex hash>`: the agent refuses a payload "
                "without its sentinel as PAYLOAD-UNREAD and writes nothing; %s." % (label, how)]
    want = hashlib.sha256((label + "\n" + text[:start]).encode("utf-8")).hexdigest()[:8]
    if match.group(1) != label or match.group(2) != want:
        return ["the PAYLOAD-END sentinel does not match this file (expected `PAYLOAD-END: %s %s`): the payload was "
                "edited after sealing or sealed under another name; %s." % (label, want, how)]
    return []

# LRN-0088: a commit that skips the hook is the orchestrator's; no payload or resume message carries it.
NO_VERIFY = re.compile(r"--no-verify\b|\bgit\s+commit\b[^\n`]*\s-[a-zA-Z]*n\b")
NEGATED = re.compile(r"\b(never|not|don't|do not|no|without)\b", re.IGNORECASE)


def no_verify_findings(lines: list[str]) -> list[str]:
    """LRN-0088: a sub-agent's permission decisions are made in its own session, so a payload
    that says to skip the commit hook is refused there, or obeyed where it should not be. Only the
    orchestrator skips the hook (the Phase 2 contract commit); a line that forbids it passes."""
    out: list[str] = []
    for number, line in enumerate(lines, 1):
        found = NO_VERIFY.search(line)
        if found and not NEGATED.search(line[:found.start()]):
            out.append("line %d names a commit that skips the hook (%r): only the orchestrator skips the "
                       "pre-commit hook, never a payload or resume message; delete the line (LRN-0088)."
                       % (number, found.group(0)[:30]))
    return out


# LRN-0024: a payload never sends an agent to obtain a secret. The exact core: an
# instruction verb, then a credential noun in the same sentence ("read the API key from .env").
# A bare "token" is not a noun here (LLM tokens); a line that forbids it passes.
SECRET_HUNT = re.compile(
    r"\b(find|obtain|discover|look\s+up|locate|retrieve|fetch|grab|copy|get|read|search\s+for|"
    r"hunt\s+for|ask\s+for|export|source)\b[^.\n]{0,60}?"
    r"\b(api[ _-]?keys?|(?:access|auth|bearer|login|session|api)\s+tokens?|passwords?|"
    r"secrets?(?![-\w])|credentials?|private\s+keys?)\b",
    re.IGNORECASE,
)


def secret_hunt_findings(lines: list[str]) -> list[str]:
    """A line that tells an agent to obtain a credential (LRN-0024)."""
    out: list[str] = []
    for number, line in enumerate(lines, 1):
        found = SECRET_HUNT.search(line)
        if found and not NEGATED.search(line[:found.end()]):
            out.append(
                "line %d tells an agent to obtain a secret (%r): an agent sent hunting copies the "
                "live credential into its transcript. State a credential the orchestrator already "
                "used, name the exact command that materialises one, or run the verification that "
                "needs it in your own shell (LRN-0024)." % (number, found.group(0)[:50])
            )
    return out


# LRN-0032: the stub-materialiser's BUILD_CHECK gates the contract commit every implementer forks from.
SINGLE_CRATE = re.compile(r"\bcargo\b[^\n]*\s(?:-p|--package)[\s=]")
WORKSPACE_FORM = re.compile(r"--workspace|--all\b")


def build_check_findings(lines: list[str], kind: str | None) -> list[str]:
    """LRN-0032: `cargo check -p <crate>` proves one package; a shared type is constructed in
    distant tests that check never visits, and the contract commit is the base of every fork."""
    if kind != "stub-materialiser":
        return []
    command = field_command(lines, "BUILD_CHECK")[1]
    if SINGLE_CRATE.search(command) and not WORKSPACE_FORM.search(command):
        return ["BUILD_CHECK %r checks one crate: a shared type is constructed in tests this check never "
                "visits. Use the workspace form (cargo check --workspace --all-targets --locked) before "
                "the contract commit (LRN-0032)." % command[:80]]
    return []


# LRN-0023: an excerpt that carries the live dossier's `## Build log` is not blind, whatever its path.
def excerpt_leak_findings(lines: list[str], kind: str | None) -> list[str]:
    """LRN-0023: the Build log accumulates rulings and workarounds during the run; one Read returns
    the whole file, so a DOSSIER that holds the heading has leaked it. Extract the permitted sections."""
    if kind != "integration-test-author":
        return []
    path = field_value(lines, "DOSSIER")
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return []
    if re.search(r"^##\s+Build log\b", text, re.M):
        return ["DOSSIER %s carries a `## Build log` section: the author can read the run's rulings and "
                "workarounds. Write only `## Problem`, `## Approach` and `## Acceptance criteria` to the "
                "excerpt (LRN-0023)." % path]
    return []


def lint(lines: list[str], kind: str | None, worktree: str | None,
         allow_paths: list[str], host: str | None = None,
         tools: list[str] | None = None,
         live_dossier: str | None = None,
         allow_tokens: list[str] | None = None) -> tuple[list[str], list[str], list[str]]:
    defects: list[str] = []
    warnings: list[str] = []

    # 1. field names — misnamed, missing, and mode/lens-conditional
    present: list[str] = []
    first_seen: dict[str, int] = {}
    for number, name, _rest in field_lines(lines):
        if name in first_seen:
            defects.append(
                "line %d: %s appears twice (first at line %d); keep exactly one. "
                "The agent honors whichever block it reads, and a stale one from "
                "payload surgery returns an empty deliverable."
                % (number, name, first_seen[name])
            )
        first_seen.setdefault(name, number)
        present.append(name)
        if kind is None:
            continue
        known = FIELDS[kind]["required"] | FIELDS[kind]["optional"]
        if name not in known:
            near = sorted(
                f for f in known
                if f[:4] == name[:4] or f.replace("_", "") == name.replace("_", "")
            )
            hint = (" did you mean %s?" % ", ".join(near)) if near else ""
            defects.append(
                "line %d: %r is not a field of %s.%s "
                "A misnamed field is IGNORED, never refused."
                % (number, name, kind, hint)
            )
    if kind is not None:
        required = set(FIELDS[kind]["required"])
        groups: list[set[str]] = list(GROUPS.get(kind, []))
        for (k, disc, value), (more, any_of) in CONDITIONAL.items():
            if k == kind and field_value(lines, disc) == value:
                required |= more
                groups.extend(any_of)
        if round_relaxes_signals(kind, field_value(lines, "ROUND"), "PRIOR_CRS" in present):
            required.discard("SIGNALS")
        for name in sorted(required - set(present)):
            defects.append(
                "%s is missing from this %s payload. A field left out is silent: "
                "the agent halts only when it cannot proceed, and otherwise "
                "guesses." % (name, kind)
            )
        for group in groups:
            if not group & set(present):
                defects.append(
                    "one of %s is required in this %s payload and none is present."
                    % (" / ".join(sorted(group)), kind)
                )
        if "FAILURES" in present and "BASELINE_COUNTS_FROM" not in present:
            defects.append(
                "FAILURES carries suite counts, but BASELINE_COUNTS_FROM is missing. "
                "Name the tree they came from (the sha, or `pre-change tree re-run`): "
                "after any merge or sync lands on the branch, an earlier phase's "
                "counts are stale by construction."
            )
        if kind == "reviewer" and field_value(lines, "LENS") == "proof":
            for name in ("DIFF", "SCOPE", "CONTRACT", "RUN_EVIDENCE"):
                if name in present:
                    defects.append(
                        "%s is in a proof-lens payload. The proof lens judges the captures against the "
                        "criteria and never sees the code or the change (references/reviewer-lenses/proof.md)."
                        % name
                    )
        if kind == "reviewer" and "QUESTION_SETS" in present:
            lens = field_value(lines, "LENS")
            named = next((rest for _n, found, rest in field_lines(lines) if found == "QUESTION_SETS"), "").replace(",", " ").split()
            unknown = [name for name in named if name not in QUESTION_SET_NAMES]
            if lens not in PASS_LENSES:
                defects.append(
                    "QUESTION_SETS is in a %s-lens payload. Only a pass over product code (%s) takes question sets."
                    % (lens, ", ".join(PASS_LENSES))
                )
            elif unknown or not named:
                defects.append(
                    "QUESTION_SETS names %s; a question set is one of %s. The reviewer reads one file per set "
                    "(references/reviewer-lenses/<set>.md), so a set that does not exist is a pass that asks nothing."
                    % (", ".join(unknown) or "no set", ", ".join(QUESTION_SET_NAMES))
                )
        for disc in ("MODE", "LENS"):
            wanted = {v for (k, d, v) in CONDITIONAL if k == kind and d == disc}
            if wanted and disc in present and field_value(lines, disc) not in wanted:
                defects.append(
                    "%s is %r; a %s payload takes one of %s."
                    % (disc, field_value(lines, disc), kind, ", ".join(sorted(wanted)))
                )

    # 2. unexpanded variables and template placeholders
    verbatim_lines: set[int] = set()
    for field in VERBATIM_FIELDS:
        verbatim_lines |= field_line_numbers(lines, field)
    token_allowed = set(allow_tokens or [])
    token_used: set[str] = set()
    for number, line in enumerate(lines, 1):
        for match in UNEXPANDED.finditer(line):
            if number in verbatim_lines:
                continue  # pasted prose may discuss ${HOME}; it is not an instruction
            if match.group(0) in token_allowed:
                token_used.add(match.group(0))
                continue
            defects.append(
                "line %d: %s is unexpanded. An agent cannot resolve a variable it "
                "was never given; ship the absolute path." % (number, match.group(0))
            )
        for match in TEMPLATE_TOKEN.finditer(line):
            defects.append(
                "line %d: %s is an unexpanded template token. This payload was "
                "pasted from a src template, not from the assembled final: re-read "
                "the final under .agent-staging/payloads/ in this turn and ship "
                "its bytes." % (number, match.group(0))
            )

    for stale in sorted(token_allowed - token_used):
        defects.append(
            "--allow-token %s matched no unexpanded token in this payload. A stale "
            "exemption hides the next real one." % stale
        )

    # 3. paths that do not exist
    owned_lines = {
        number for number, line in enumerate(lines, 1) if CREATE_HINT.search(line)
    }
    allowed = set(allow_paths)
    allowed_used: set[str] = set()
    quoted_lines: set[int] = set()
    for field in QUOTED_FIELDS:
        quoted_lines |= field_line_numbers(lines, field)
    for number, line in enumerate(lines, 1):
        if number in owned_lines:
            continue  # a path the agent is told to create
        if number in quoted_lines:
            for match in ABS_PATH.finditer(unvar(line)):
                if match.group(1) in allowed:
                    allowed_used.add(match.group(1))  # vouched for, though quoted text is not checked
            continue  # quoted evidence or contract text: a path in a VM or a log, not an instruction (#362)
        # #156: an inline-code span is prose, not a path handed to the agent.
        for match in ABS_PATH.finditer(LOG_OUTPUT.sub("--log", CODE_SPAN.sub("` `", mask_remote(unvar(line))))):
            path = match.group(1)
            if os.path.exists(path):
                continue
            if worktree and os.path.exists(os.path.join(worktree, path.lstrip("/"))):
                continue
            if path in allowed:
                allowed_used.add(path)
                continue
            defects.append(
                "line %d: the path %s does not exist. An agent told to read a "
                "path that is not there either halts or goes looking." % (number, path)
            )
        # #773: a route path with a (group) or [param] segment is one path, checked by its tail.
        masked = LOG_OUTPUT.sub("--log", CODE_SPAN.sub("` `", mask_remote(unvar(line))))
        for match in ROUTE_PATH.finditer(masked):
            path = match.group(1)
            if not re.search(r"[(\[]", path):
                continue
            if route_path_exists(path, worktree):
                continue
            if path in allowed:
                allowed_used.add(path)
                continue
            defects.append(
                "line %d: the route path %s does not exist, nor does its tail under the root. An agent told "
                "to read a path that is not there either halts or goes looking." % (number, path)
            )
    for stale in sorted(allowed - allowed_used):
        defects.append(
            "--allow-path %s matched no missing path in this payload. A stale "
            "exemption hides the next real one." % stale
        )

    # 4. credential literals
    for number, line in enumerate(lines, 1):
        for match in URL_CREDENTIAL.finditer(line):
            secret = match.group("secret")
            if PLACEHOLDER.match(secret) or secret.startswith("$"):
                continue
            defects.append(
                "line %d: a connection URL carries a password for user %r. A "
                "payload never carries a live secret, and a URL hides one from "
                "any check that keys on a field name." % (number, match.group("user"))
            )
        flagged = False
        if SECRET_NAME.search(line):
            for match in ASSIGNMENT.finditer(line):
                name, value = match.group("name"), match.group("value")
                if not SECRET_NAME.search(name):
                    continue
                if name.lower() in PASS_FAMILY and not QUOTED_VALUE.match(value):
                    continue  # a tally/counter (pass=0, pass=$((pass + 1)), passes=N)
                value = value.strip("\"'`,;")
                if PLACEHOLDER.match(value):
                    continue
                if number in verbatim_lines and not (
                        STRONG_SECRET.search(value) or LONG_RANDOM.match(value)):
                    continue  # quoted test text (`token: a`) is not a credential
                flagged = True
                defects.append(
                    "line %d: %s carries what looks like a live secret. A payload "
                    "never carries one: run the step that needs it yourself." % (number, name)
                )
        if not flagged:
            strong = STRONG_SECRET.search(line)
            if strong:
                defects.append(
                    "line %d: a string shaped like a live secret (%s...). A payload "
                    "never carries one, a verbatim block included."
                    % (number, strong.group(0)[:3])
                )

    # 5. a command verb that contradicts the script's shebang
    defects.extend(verb_findings(lines, worktree))
    defects.extend(build_check_findings(lines, kind))
    defects.extend(no_verify_findings(lines))
    defects.extend(secret_hunt_findings(lines))
    defects.extend(excerpt_leak_findings(lines, kind))

    # 7. a checklist surface the author's world does not carry
    defects.extend(surface_findings(lines, kind, worktree))
    defects.extend(closure_findings(lines, kind, worktree))
    defects.extend(collaborator_findings(lines, kind, worktree))
    defects.extend(integration_slice_findings(lines, kind, worktree))

    # 13. a relative path in a path-valued field
    defects.extend(relative_path_findings(lines))
    defects.extend(support_digest_findings(lines, kind))

    # 14. an unverified env-var / fixture-mechanism claim
    warnings.extend(env_claim_findings(lines))

    # 14b. #806: a contract promise still marked `(unproven)`
    defects.extend(unproven_findings(lines, kind))

    # 15. a malformed or owned-path-overlapping EXPECTED_HOOK_OUTPUTS sub-list
    defects.extend(hook_output_findings(lines, kind))
    defects.extend(owned_path_findings(lines, kind))

    # 19. #774: a planned numeric budget in a spec a test pins by measurement
    warnings.extend(budget_pin_findings(lines))

    # 9. a path, or a read instruction, handed to an agent with no Read
    if host is None and kind in ("unit-test-author", "integration-test-author"):
        warnings.append(
            "no --host given: paths were not checked against %s's tool list. Under "
            "Claude Code unit-test-author has Write alone and every path in its "
            "payload is a dead letter; pass --host claude." % kind
        )
    defects.extend(missing_tool_findings(present, kind, tools))
    dead, dead_warnings = dead_letter_findings(lines, kind, tools, allow_paths)
    defects.extend(dead)
    warnings.extend(dead_warnings)

    # 17. the target repository's CI environment and refused test forms
    defects.extend(environment_findings(lines, kind, worktree or field_value(lines, "WORKTREE_DIR")))

    # 16. skeleton fields: contract path lines, citation, correction rounds
    skel_defects, skel_warnings = skeleton_findings(lines, kind)
    defects.extend(skel_defects)
    warnings.extend(skel_warnings)

    # 10. a path whose read cannot be bounded
    defects.extend(bounded_read_findings(lines, kind, tools))

    # 11. a stale dossier excerpt
    stale, stale_warnings = excerpt_findings(lines, kind, live_dossier)
    defects.extend(stale)
    warnings.extend(stale_warnings)

    # 18. the diagram author's DIAGRAMS_NEW against the dossier's `Diagrams new:` line
    da_defects, da_warnings = diagram_author_findings(lines, kind, live_dossier)
    defects.extend(da_defects)
    warnings.extend(da_warnings)

    # 12. a whole-value checklist line with no assertion form
    defects.extend(unit_size_findings(lines, kind))
    defects.extend(seam_facts_findings(lines, kind))
    warnings.extend(commit_env_findings(lines, kind))
    defects.extend(assertion_form_findings(lines, kind, strict=True))
    warnings.extend(assertion_form_findings(lines, kind))
    warnings.extend(negative_input_findings(lines, kind))
    # 12c. a property line the author cannot write as one
    warnings.extend(property_line_findings(lines, kind))
    # item 4: a checklist line quotes its doc comment
    dq_defects, dq_warnings = doc_quote_findings(lines, kind, worktree, live_dossier)
    defects.extend(dq_defects)
    warnings.extend(dq_warnings)

    # 6. a dossier path that is not the run's live copy
    dossier, worktree_dir = field_value(lines, "DOSSIER"), field_value(lines, "WORKTREE_DIR")
    if (
        dossier
        and worktree_dir
        and "/.discovery/" in dossier
        and not dossier.startswith(worktree_dir.rstrip("/") + "/")
    ):
        defects.append(
            "DOSSIER %s sits in a .discovery/ that is not WORKTREE_DIR's (%s). The "
            "live dossier is the copy inside the run's own tree; another checkout's "
            "copy is stale by design." % (dossier, worktree_dir)
        )

    return present, defects, warnings


BUDGET_SPEC = re.compile(r"[\w./-]*budget[\w./-]*\.(?:spec|test)\b|\btest_[\w-]*budget[\w-]*|[\w./-]*budget[\w-]*_test\b",
                         re.IGNORECASE)
BUDGET_NUMBER = re.compile(r"\b\d[\d,_.]*\s*(?:k\s*)?(?:tokens?|bytes?|kb|kib|mb|chars?|characters|queries|lines|rows)\b"
                           r"|\bbudget\b[^\n]{0,30}?\b\d[\d,_.]*\b", re.IGNORECASE)


def budget_pin_findings(lines: list[str]) -> list[str]:
    """#774: a size, token, byte or query budget that a test pins is a measured value: the package that
    changes the measured artifact sets it at merge. A line that names a `*budget*` spec beside a number
    carries a guess, so it is a warning (a legitimate fixed limit stays possible)."""
    out: list[str] = []
    for number, line in enumerate(lines, 1):
        if BUDGET_SPEC.search(line) and BUDGET_NUMBER.search(BUDGET_SPEC.sub(" ", line)):
            out.append(
                "line %d: a numeric budget beside a budget spec. A value a test pins by measurement is never "
                "planned: the work package that changes the measured artifact sets it from a measurement of "
                "the merged code (write `measure at merge`)." % number
            )
    return out


def report(payload: str, kind: str | None, present: list[str],
           defects: list[str], warnings: list[str]) -> int:
    print("payload lint: %s" % payload)
    if kind:
        print("  kind: %s, %d field(s) present" % (kind, len(present)))
    for item in defects:
        print("  DEFECT   %s" % item)
    for item in warnings:
        print("  WARNING  %s" % item)
    print("%s — %d defect(s), %d warning(s)"
          % ("FAIL" if defects else "PASS", len(defects), len(warnings)))
    return 1 if defects else 0


def selftest() -> int:
    return _selftest_cases()


def _selftest_cases() -> int:
    failures: list[str] = []
    groups = 0

    def case(name: str, text: str, kind: str | None, expect_defect: bool,
             must_mention: str = "", must_warn: str | None = None,
             host: str | None = None, tools: list[str] | None = None,
             live: str | None = None, worktree: bool = False,
             allow_tokens: list[str] | None = None,
             allow_paths: list[str] | None = None,
             repo_files: dict[str, str] | None = None) -> None:
        nonlocal groups
        groups += 1
        with tempfile.TemporaryDirectory() as tmp:
            real = os.path.join(tmp, "repo-W-014")
            os.makedirs(os.path.join(real, "tests", "unit"))
            os.makedirs(os.path.join(real, ".discovery", "dossiers"))
            os.makedirs(os.path.join(real, "scripts"))
            os.makedirs(os.path.join(real, ".agent-staging", "contract-support"))
            with open(os.path.join(real, ".agent-staging", "contract-support", "grant.rs"), "w") as fh:
                fh.write("pub struct RepoGrant;\nimpl RepoGrant { pub fn mint() {} }\n")
            with open(os.path.join(real, "scripts", "check.sh"), "w") as fh:
                fh.write("#!/usr/bin/env bash\necho ok\n")
            with open(os.path.join(real, "scripts", "check.py"), "w") as fh:
                fh.write("#!/usr/bin/env python3\nprint('ok')\n")
            with open(os.path.join(real, "tests", "unit", "test_retry.py"), "w") as fh:
                fh.write("def test_x(): pass\n")
            dossier_text = (
                "---\nid: W-014\n---\n## Problem\nqueues drop\n\n## Approach\nflush\n\n"
                "## Contract\nfn flush()\n\n## Acceptance criteria\n1. three shapes\n\n"
                "## Build log\n- secret\n"
            )
            with open(os.path.join(real, ".discovery", "dossiers", "W-014-x.md"), "w") as fh:
                fh.write(dossier_text)
            with open(os.path.join(real, ".agent-staging", "W-014.excerpt.md"), "w") as fh:
                fh.write("## Problem\nqueues drop\n\n## Approach\nflush\n\n"
                         "## Acceptance criteria\n1. three shapes\n")
            with open(os.path.join(real, ".agent-staging", "W-014.stale.md"), "w") as fh:
                fh.write("## Problem\nqueues drop\n\n## Approach\nflush\n\n"
                         "## Acceptance criteria\n1. five shapes\n")
            for rel, content in (repo_files or {}).items():
                os.makedirs(os.path.dirname(os.path.join(real, rel)), exist_ok=True)
                with open(os.path.join(real, rel), "w") as fh:
                    fh.write(content)
            body = text.replace("{REAL}", real)
            live_path = live.replace("{REAL}", real) if live else None
            wt = real if worktree else None
            _, defects, warnings = lint(body.splitlines(), kind, wt, allow_paths or [], host, tools, live_path,
                                         allow_tokens)
            got = bool(defects)
            if got != expect_defect:
                failures.append("%s: expected defect=%s, got %s: %s"
                                % (name, expect_defect, got, defects))
            elif must_mention and not any(must_mention in d for d in defects):
                failures.append("%s: no defect mentions %r: %s" % (name, must_mention, defects))
            if must_warn is not None:
                if must_warn == "" and warnings:
                    failures.append("%s: expected no warning, got %s" % (name, warnings))
                elif must_warn and not any(must_warn in w for w in warnings):
                    failures.append("%s: no warning mentions %r: %s" % (name, must_warn, warnings))

    unit_ok = (
        "CONTRACT: {REAL}/tests/unit/test_retry.py\n"
        "PROMISE_CHECKLIST: |\n  flush — return meaning: count\n"
        "TEST_PATHS: {REAL}/tests/unit/test_flush.py\n"
        "TEST_FRAMEWORK: pytest\nMAX_SINGLE_EDIT: 350 lines\nCITATION: |\n  // promise: x\n"
        "CONVENTIONS: |\n  Derive Debug\nSTYLE_PATHS: {REAL}/tests/unit/test_retry.py\n"
        "NAMING: Subject_State_Expected\nVOCABULARY: drain\nFIXTURES: |\n  FlushQueue()\n"
        "CONTRACT_HASH: 3f2611f0a91c4d8e\n"
    )
    case("unit author clean", unit_ok, "unit-test-author", False, host="claude")
    # --- #806: an `(unproven)` contract promise is never handed to a test author ---
    case("unproven: a marked contract line is a defect", unit_ok.replace(
         "flush — return meaning: count\n", "flush — error: surfaces the broker refusal (unproven)\n"),
         "unit-test-author", True, "unproven", host="claude")
    # --- contract-quality item 4: a checklist line quotes its doc comment ---
    inline_contract = ("CONTRACT: |\n  # path: src/flush.py\n  def flush(queue):\n"
                       "      # Returns the number of items written, oldest first.\n"
                       "      raise NotImplementedError\n")
    dq_base = unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py\n", inline_contract)
    case("item 4: a verbatim doc quote passes", dq_base.replace(
         "flush — return meaning: count\n",
         "flush — return meaning: count doc: \"number of items written, oldest first\"\n"),
         "unit-test-author", False, host="claude", must_warn="")
    case("item 4: a doc quote absent from the stub is a defect", dq_base.replace(
         "flush — return meaning: count\n",
         "flush — return meaning: count doc: \"half-up rounding\"\n"),
         "unit-test-author", True, "half-up", host="claude")
    case("item 4: a bare line beside a quoted one warns once", dq_base.replace(
         "flush — return meaning: count\n",
         "flush — return meaning: count doc: \"number of items written, oldest first\"\n"
         "  flush — empty case: returns 0\n"),
         "unit-test-author", False, host="claude", must_warn="verbatim phrase")
    # --- #922: after `contract_docs: strip_before_push` a quote may come from the dossier's `## Contract` ---
    stripped_stub = ("CONTRACT: |\n  # path: src/flush.py\n  def flush(queue):\n"
                     "      raise NotImplementedError\n")
    proof = unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py\n", stripped_stub).replace(
        "flush — return meaning: count\n",
        "flush — return meaning: count doc: \"number of items written, oldest first\"\n")
    strip_files = {
        ".agentic/profile.json": '{"contract_docs": "strip_before_push"}',
        ".discovery/dossiers/W-014-x.md": (
            "---\nid: W-014\n---\n## Contract\n\n### src/flush.py\n\n```python\ndef flush(queue):\n"
            "    # Returns the number of items written,\n    # oldest first.\n```\n\n## Build log\n- half-up rounding\n"),
    }
    dossier_path = "{REAL}/.discovery/dossiers/W-014-x.md"
    case("#922: after the strip a quote found in the dossier contract passes", proof, "unit-test-author", False,
         host="claude", worktree=True, live=dossier_path, repo_files=strip_files, must_warn="")
    case("#922: without the strip a quote found only in the dossier is refused", proof, "unit-test-author", True,
         "not in the stub", host="claude", worktree=True, live=dossier_path,
         repo_files={**strip_files, ".agentic/profile.json": '{"contract_docs": "persistent"}'})
    case("#922: a quote in neither place is refused (the Build log is not the contract)",
         proof.replace("number of items written, oldest first", "half-up rounding"), "unit-test-author", True,
         "half-up", host="claude", worktree=True, live=dossier_path, repo_files=strip_files)
    with tempfile.TemporaryDirectory() as tmp:  # no --live-dossier: the branch name gives the dossier
        groups += 1
        for rel, content in strip_files.items():
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w", encoding="utf-8") as fh:
                fh.write(content)
        subprocess.run(["git", "init", "-q", "-b", "build/W-014", tmp], check=True)
        subprocess.run(["git", "-C", tmp, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                        "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m", "base"], check=True)
        saved = {k: os.environ.pop(k) for k in ("ASD_DOSSIER", "ASD_RUN_KEY", "ASD_PROFILE") if k in os.environ}
        try:
            found = doc_quote_findings(proof.splitlines(), "unit-test-author", tmp)[0]
        finally:
            os.environ.update(saved)
        if found:
            failures.append("#922: the run's own dossier is not found without --live-dossier: %s" % found)

    fenced = {**strip_files, ".discovery/dossiers/W-014-x.md": (
        "---\nid: W-014\n---\n## Contract\n\n### docs/x.md\n\n```markdown\n## Usage\n```\n\n### src/flush.py\n\n"
        "```python\ndef flush(queue):\n## Returns the number of items written, oldest first.\n```\n\n## Build log\n")}
    case("#922: a `## ` line inside a code fence does not end the dossier contract", proof, "unit-test-author", False,
         host="claude", worktree=True, live=dossier_path, repo_files=fenced, must_warn="")
    with tempfile.TemporaryDirectory() as tmp:  # why the dossier did not count
        groups += 1
        os.makedirs(os.path.join(tmp, ".agentic"))
        with open(os.path.join(tmp, ".agentic", "profile.json"), "w", encoding="utf-8") as fh:
            fh.write(strip_files[".agentic/profile.json"])
        saved = {k: os.environ.pop(k) for k in ("ASD_DOSSIER", "ASD_RUN_KEY", "ASD_PROFILE") if k in os.environ}
        try:
            for label, tree, live, env, why in (
                    ("no --worktree", None, None, "", "no --worktree"),
                    ("no dossier", tmp, None, "", "the dossier was not found"),
                    ("an unknown ID", tmp, None, "W-999", "W-999"),
                    ("an unreadable --live-dossier", tmp, os.path.join(tmp, "gone.md"), "", "gone.md"),
                    ("two dossiers of one ID", tmp, None, "W-014", "W-014-b.md")):
                os.environ.pop("ASD_DOSSIER", None)
                if env:
                    os.environ["ASD_DOSSIER"] = env
                if label.startswith("two"):
                    os.makedirs(os.path.join(tmp, ".discovery", "dossiers"))
                    for name in ("W-014-a.md", "W-014-b.md"):
                        with open(os.path.join(tmp, ".discovery", "dossiers", name), "w", encoding="utf-8") as fh:
                            fh.write("## Contract\n")
                    subprocess.run(["git", "init", "-q", tmp], check=True)
                found = "\n".join(doc_quote_findings(proof.splitlines(), "unit-test-author", tree, live)[0])
                if why not in found:
                    failures.append("#922: the refusal with %s does not say why the dossier did not count: %s" % (label, found))
        finally:
            os.environ.pop("ASD_DOSSIER", None)
            os.environ.update(saved)

    # --- #534: the transitive closure of the staged signatures ---
    closure_src = {"src/Review.cs": "public record WorkOutputRevision(string Id);\npublic sealed class Unrelated {}\n"}
    closure_sup = ("SUPPORT: |\n  public record ReviewSnapshot(IReadOnlyDictionary<string, WorkOutputRevision> Outputs);\n"
                   "  // see Unrelated for the history\n")
    case("#534: a type reached through a generic argument and declared in the repo is a defect",
         unit_ok + closure_sup, "unit-test-author", True, "WorkOutputRevision", host="claude",
         repo_files=closure_src, worktree=True)
    case("#534: the closure is clean once the reached type is staged too",
         unit_ok + closure_sup + "  public record WorkOutputRevision(string Id);\n", "unit-test-author", False,
         host="claude", repo_files=closure_src, worktree=True)
    # --- #825: the closure is per symbol, bounded to the declarations the surface reaches ---
    groups += 1
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "-C", tmp, "init", "-q"], capture_output=True, check=False)
        os.makedirs(os.path.join(tmp, "src"))
        # a large shared file: one used type, one unused export whose type reaches a 60-file import tree
        shared = ("import { ChainRoot } from './tree0';\n"
                  "export type UsedId = 'a' | 'b';\n"
                  "export type UnusedExport = ChainRoot;\n")
        files = {"src/shared.ts": shared}
        for i in range(60):
            nxt = "ChainRoot%d" % (i + 1) if i < 59 else "string"
            files["src/tree%d.ts" % i] = "export type %s = %s;\n" % ("ChainRoot" if i == 0 else "ChainRoot%d" % i, nxt)
        files["src/Lone.ts"] = "export interface LoneHolder { x: UsedLeaf }\nexport interface UsedLeaf { y: number }\n"
        for rel, content in files.items():
            with open(os.path.join(tmp, rel), "w") as fh:
                fh.write(content)
        base = (unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py\n", "")
                + "CONTRACT: |\n  export function load(id: UsedId): number;\n"
                + "SUPPORT_PATHS: src/shared.ts\n")
        got = closure_findings(base.replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if got:
            failures.append("#825: an unused export reaching a 60-file tree must not be required: %s" % got)
        deep = base.replace("load(id: UsedId)", "load(id: UsedId, h: LoneHolder)")
        got = closure_findings(deep.replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if not any("LoneHolder" in g for g in got):
            failures.append("#825: a type the surface names and no staged text declares is a finding: %s" % got)
        staged = deep + "SUPPORT: |\n  export interface LoneHolder { x: UsedLeaf }\n"
        got = closure_findings(staged.replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if not any("UsedLeaf" in g for g in got) or any("ChainRoot" in g for g in got):
            failures.append("#534 via #825: a type reached only through a staged signature must still fail, "
                            "and only that one: %s" % got)
    # --- #857: the signature of a collaborator a contract file imports is staged, or the lint flags it ---
    groups += 1
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "src"))
        with open(os.path.join(tmp, "src", "repo.ts"), "w") as fh:
            fh.write("export async function fetchOrder(id: string): Promise<number> {\n  return 1\n}\n")
        collab = (unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py\n", "")
                  + "CONTRACT: |\n  # path: src/orders.ts\n  import { fetchOrder } from \"./repo\"\n"
                  + "  export function placeOrder(id: string): Promise<number>;\n")
        got = collaborator_findings(collab.replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if not any("fetchOrder" in g and "GAP" in g for g in got):
            failures.append("#857: an imported repository function with no staged signature is a finding: %s" % got)
        staged_c = collab + "SUPPORT: |\n  # collaborator fetchOrder\n  export async function fetchOrder(id: string): Promise<number> { ... }\n"
        got = collaborator_findings(staged_c.replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if got:
            failures.append("#857: a staged collaborator signature clears the finding: %s" % got)
        if collaborator_findings(collab.replace("{REAL}", tmp).splitlines(), "integration-test-author", tmp):
            failures.append("#857: only the unit-test-author is held to the collaborator closure")
    # --- #621: a git-ignored directory (a Python .venv) never feeds the closure check ---
    groups += 1
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "-C", tmp, "init", "-q"], capture_output=True, check=False)
        for rel, content in ((".gitignore", ".venv/\n"), ("src/Other.cs", "public sealed class Other {}\n"),
                             (".venv/lib/Review.cs", "public record WorkOutputRevision(string Id);\n")):
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)) or tmp, exist_ok=True)
            with open(os.path.join(tmp, rel), "w") as fh:
                fh.write(content)
        got = closure_findings((unit_ok + closure_sup).replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if got:
            failures.append("#621: a type declared only under an ignored .venv is a finding: %s" % got)
        with open(os.path.join(tmp, "src", "Review.cs"), "w") as fh:
            fh.write(closure_src["src/Review.cs"])
        got = closure_findings((unit_ok + closure_sup).replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if not any("WorkOutputRevision" in g and "src/Review.cs" in g for g in got):
            failures.append("#621: an untracked, not-ignored source file must still count: %s" % got)
    # --- #713: outside git, a .venv / venv site-packages tree never feeds the closure check ---
    groups += 1
    with tempfile.TemporaryDirectory() as tmp:
        for env in (".venv", "venv"):
            site = os.path.join(tmp, env, "lib", "python3.12", "site-packages", "lib")
            os.makedirs(site, exist_ok=True)
            with open(os.path.join(site, "kinds.py"), "w") as fh:
                fh.write("class WorkOutputRevision:\n    pass\n")
        got = closure_findings((unit_ok + closure_sup).replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if got:
            failures.append("#713: a type declared only under .venv/venv site-packages is a finding: %s" % got)
        os.makedirs(os.path.join(tmp, "src"))
        with open(os.path.join(tmp, "src", "kinds.py"), "w") as fh:
            fh.write("class WorkOutputRevision:\n    pass\n")
        got = closure_findings((unit_ok + closure_sup).replace("{REAL}", tmp).splitlines(), "unit-test-author", tmp)
        if not any("WorkOutputRevision" in g and "src/kinds.py" in g for g in got):
            failures.append("#713: a repository source file must still count: %s" % got)
    # --- #773: route-group, dynamic-segment paths and `@/` specifiers are one path each ---
    route_files = {"apps/web/app/(app)/[orgSlug]/inbox/_components/inbox-detail.tsx": "export {}\n",
                   "apps/web/app/(app)/[...rest]/page.tsx": "export {}\n"}
    route_ok = ("NOTE: edit apps/web/app/(app)/[orgSlug]/inbox/_components/inbox-detail.tsx and import "
                "@/lib/db/repositories/x from it, beside apps/web/app/(app)/[...rest]/page.tsx\n")
    case("#773: a route-group path, a [param] path and an @/ specifier lint clean without allow-path",
         route_ok, None, False, repo_files=route_files, worktree=True)
    case("#773: an absolute route path that exists lints clean",
         "NOTE: read {REAL}/apps/web/app/(app)/[orgSlug]/inbox/_components/inbox-detail.tsx\n",
         None, False, repo_files=route_files, worktree=True)
    case("#773: a path whose tail exists under the root is accepted",
         "NOTE: edit packages/ui/(app)/[orgSlug]/inbox/_components/inbox-detail.tsx\n",
         None, False, repo_files={"(app)/[orgSlug]/inbox/_components/inbox-detail.tsx": "x\n"}, worktree=True)
    case("#773: a truly missing route path is still refused",
         "NOTE: edit apps/web/app/(app)/[orgSlug]/vendors/actions.ts\n",
         None, True, "route path", repo_files=route_files, worktree=True)
    case("#773: a missing absolute route path is refused",
         "NOTE: read {REAL}/apps/web/app/(app)/[orgSlug]/vendors/actions.ts\n",
         None, True, "route path", repo_files=route_files, worktree=True)
    case("#773: --allow-path vouches for a missing route path",
         "NOTE: edit apps/web/app/(app)/[orgSlug]/vendors/actions.ts\n",
         None, False, repo_files=route_files, worktree=True,
         allow_paths=["apps/web/app/(app)/[orgSlug]/vendors/actions.ts"])
    # --- #774: a planned numeric budget beside a *budget* spec warns ---
    budget_line = "NOTE: tool-definition-budget.spec.ts pins the budget at 12000 tokens\n"
    case("#774: a numeric budget beside a budget spec warns", budget_line, None, False, must_warn="measure at merge")
    case("#774: `measure at merge` beside a budget spec is quiet",
         "NOTE: tool-definition-budget.spec.ts pins the budget, value: measure at merge\n", None, False, must_warn="")
    case("#774: a number beside a spec that is no budget spec is quiet",
         "NOTE: retry.spec.ts expects 3 retries and a 12000 byte body\n", None, False, must_warn="")
    # --- #238: the contract reviewer may be shown the base class a stub extends ---
    cr_ok = ("WORKTREE_DIR: {REAL}\nCONTRACT_PATHS: src/flush.py\nCRITERIA: |\n  AC-1 flush returns the count\n"
             "CHECKLIST_RULES: |\n  return meaning, named error, order, empty case, invalid case, concurrency\n")
    case("contract reviewer clean", cr_ok, "contract-reviewer", False)
    case("contract reviewer: BASE_TEMPLATES is a known field", cr_ok + "BASE_TEMPLATES: src/base.py:40-88\n", "contract-reviewer", False)
    case("#403: the PAYLOAD-END sentinel is not an unknown field", cr_ok + "PAYLOAD-END: CR1 1a2b3c4d\n", "contract-reviewer", False)
    case("contract reviewer: CRITERIA_NOT_FOR_STUBS is a known field",
         cr_ok + "CRITERIA_NOT_FOR_STUBS: |\n  2 — owner tests/integration/test_x.py, env vm\n", "contract-reviewer", False)
    case("contract reviewer: an unknown field is still refused", cr_ok + "PLAN: the dossier\n", "contract-reviewer", True)
    # --- #198: a unit-author round on an existing test file needs CORRECTION ---
    unit_existing = unit_ok.replace("TEST_PATHS: {REAL}/tests/unit/test_flush.py",
                                    "TEST_PATHS: {REAL}/tests/unit/test_retry.py")
    case("unit author: an existing TEST_PATHS file without CORRECTION is refused",
         unit_existing, "unit-test-author", True, "CORRECTION", host="claude")
    case("unit author: FAILURES + CORRECTION lint clean on an existing file",
         unit_existing + "FAILURES: |\n  test_retry: expected 3, got 2\nBASELINE_COUNTS_FROM: pre-change tree re-run\n"
         "CORRECTION: |\n  Change only the expected count in test_retry.\n",
         "unit-test-author", False, host="claude")
    # --- #184: a multi-line unit CONTRACT with no `# path:` line warns ---
    unit_paths = unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py\n",
                                 "CONTRACT: |\n  fn flush()\n  fn drain()\n")
    case("unit author: a pasted CONTRACT with no path line warns", unit_paths,
         "unit-test-author", False, must_warn="# path:", host="claude")
    fix_body = (
        "WORKTREE_DIR: {REAL}\nBRANCH: b\nMODE: fix\nCONTRACT: |\n  fn flush()\n"
        "CRS: |\n  CR-1: x\nFAILURES: |\n  === 1 failed, 7 passed ===\n"
        "OWNED_PATHS: src/a.py\nTEST_COMMAND: pytest -q\nHOOKS: none\n"
        "STANDARDS: {REAL}/scripts/check.py\nJIRA_KEY: X-1\n"
    )
    case("#149: FAILURES without BASELINE_COUNTS_FROM is a defect naming the tree rule",
         fix_body, "implementer", True, "BASELINE_COUNTS_FROM", host="claude")
    case("#149: FAILURES with BASELINE_COUNTS_FROM lints clean",
         fix_body + "BASELINE_COUNTS_FROM: 7a1486b\n", "implementer", False, host="claude")
    design = (
        "LENS: design\nQUESTION_SETS: architecture simplicity style performance\n"
        "DOSSIER: {REAL}/scripts/check.py\nDIFF: {REAL}/scripts/check.py\nCONTEXT_MAP: {REAL}/scripts/check.py\n"
        "WORKTREE_DIR: {REAL}\nSCOPE: |\n  src/a.rs :: f (changed)\n"
        "CONTRACT: |\n  fn f()\nRUN_EVIDENCE: 3 passed\nCRITERIA: |\n  1. x\n"
        "STANDARDS: {REAL}/scripts/check.py\nRULES: none\nCONTEXT_DOCS: none\n"
        "ARBITRATIONS: none\nROUND: 1\n"
    )
    signals = "SIGNALS: |\n  FAILURE-SIGNALS: none\n"
    case("#159: a pass over product code requires SIGNALS in round 1",
         design, "reviewer", True, "SIGNALS", host="claude")
    case("a pass with its signals lints clean", design + signals, "reviewer", False, host="claude")
    case("a findings round: the pass takes FINDINGS",
         design + signals + "FINDINGS: {REAL}/scripts/check.py\n", "reviewer", False, host="claude")
    case("#159: a check round with PRIOR_CRS needs no SIGNALS",
         design.replace("ROUND: 1", "ROUND: 2") + "PRIOR_CRS: |\n  CR-1: x\n",
         "reviewer", False, host="claude")
    case("#159: round 2 without PRIOR_CRS still requires SIGNALS",
         design.replace("ROUND: 1", "ROUND: 2"), "reviewer", True, "SIGNALS", host="claude")
    case("a proof scenario may name routes and a shell variable: it is pasted dossier text",
         design + signals + "SCENARIO: |\n  Open /invoices/new, post to /api/invoices/pay with ${TOKEN}.\n",
         "reviewer", False, host="claude")
    for lens in PASS_LENSES:
        case("every pass of the layout table is a lens: %s" % lens,
             design.replace("LENS: design", "LENS: %s" % lens) + signals, "reviewer", False, host="claude")
    case("a pass names the question sets it must answer",
         design.replace("QUESTION_SETS: architecture simplicity style performance\n", "") + signals,
         "reviewer", True, "QUESTION_SETS is missing", host="claude")
    case("a question set that does not exist is refused",
         design.replace("simplicity style", "simplicity taste") + signals,
         "reviewer", True, "QUESTION_SETS names taste", host="claude")
    case("a lens of the old one-lens-per-pass layout is refused",
         design.replace("LENS: design", "LENS: correctness") + signals,
         "reviewer", True, "takes one of", host="claude")
    case("unit author without a host warns that paths went unchecked",
         unit_ok, "unit-test-author", False, must_warn="no --host")
    case("unit author needs a style sample in one of its two forms",
         unit_ok.replace("STYLE_PATHS: {REAL}/tests/unit/test_retry.py\n", ""),
         "unit-test-author", True, "STYLE_PATHS / STYLE_SAMPLE")
    pasted = (
        unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py", "CONTRACT: |\n  fn flush() -> usize")
        .replace("STYLE_PATHS: {REAL}/tests/unit/test_retry.py", "STYLE_SAMPLE: |\n  def test_x(): pass")
        + "SUPPORT: |\n  pub struct RepoGrant;\n"
    )
    write_only = ["Write"]
    case("host claude: the pasted form lints clean for a Write-only author",
         pasted, "unit-test-author", False, host="claude", tools=write_only, must_warn="")
    case("host claude: a STYLE_PATHS path for a Read-less author is a defect naming the pasted form",
         unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py", "CONTRACT: |\n  fn flush()"),
         "unit-test-author", True, "STYLE_SAMPLE", host="claude", tools=write_only)
    prose_fragment = unit_ok.replace(
        "CONTRACT: {REAL}/tests/unit/test_retry.py",
        "CONTRACT: |\n  fn flush() reads projects/*/secrets/*/versions/latest")
    rw = ["Read", "Write"]
    case("a resource-name fragment in contract prose is not a path token",
         prose_fragment, "unit-test-author", False, host="claude", tools=rw)
    mount = unit_ok.replace(
        "CONTRACT: {REAL}/tests/unit/test_retry.py",
        "CONTRACT: |\n  fn flush() reads the mount /var/run/xsecrets/token")
    case("an unreadable prose path stays a defect without --allow-path",
         mount, "unit-test-author", True, "/var/run/xsecrets/token", host="claude", tools=rw)
    case("--allow-path clears the unit author's unreadable prose path",
         mount, "unit-test-author", False, host="claude", tools=rw,
         allow_paths=["/var/run/xsecrets/token"])
    log_group = unit_ok.replace(
        "CONTRACT: {REAL}/tests/unit/test_retry.py",
        "CONTRACT: |\n  fn flush() logs to the group `/aws/staging-podcast/ingest` (quoted)")
    case("#156: a log-group name inside a code span in contract prose is not a path",
         log_group, "unit-test-author", False, host="claude", tools=rw)
    escaped = unit_ok.replace(
        "CONTRACT: {REAL}/tests/unit/test_retry.py",
        "CONTRACT: |\n  the publisher archive &gt;/aws/staging-podcast/archive is read-only")
    case("#156: a path after an HTML-escaped angle bracket is not handed to the agent",
         escaped, "unit-test-author", False, host="claude", tools=rw)
    bash_prose = unit_ok.replace(
        "CONVENTIONS: |\n  Derive Debug\n",
        "CONVENTIONS: |\n  Derive Debug; never read the file twice; scripts run under /bin/bash\n")
    case("/bin/bash in prose beside 'never read' is no unbounded read",
         bash_prose, "unit-test-author", False, host="claude")
    case("a command-shaped /bin/bash line beside 'never read' still fails",
         bash_prose.replace("scripts run under /bin/bash", "\n  /bin/bash x.sh"),
         "unit-test-author", True, "cannot be bounded", host="claude")
    case("host claude: a staged CONTRACT path is a dead letter",
         unit_ok, "unit-test-author", True, "CONTRACT names the path", host="claude", tools=write_only)
    case("host claude: a SUPPORT_PATHS path is a dead letter",
         pasted + "SUPPORT_PATHS: {REAL}/.agent-staging/contract-support/grant.rs\n",
         "unit-test-author", True, "SUPPORT_PATHS names the path", host="claude", tools=write_only)
    case("host claude: a path in free prose is a dead letter, token quoted",
         pasted.replace("FIXTURES: |\n  FlushQueue()\n",
                        "FIXTURES: |\n  FlushQueue()\n  match the idiom in {REAL}/tests/unit/test_retry.py\n"),
         "unit-test-author", True, "/tests/unit/test_retry.py is handed", host="claude", tools=write_only)
    with tempfile.TemporaryDirectory() as ttd:
        tproj = os.path.join(ttd, "Source", "Twipe.Podcast.Runtime.Tests")
        os.makedirs(tproj)
        with open(os.path.join(tproj, "Runtime.Tests.csproj"), "w") as fh:
            fh.write('<Project><ItemGroup><PackageReference Include="xunit.v3" /></ItemGroup></Project>')
        sproj = os.path.join(ttd, "Source", "Twipe.Podcast.Runtime")
        os.makedirs(sproj)
        with open(os.path.join(sproj, "Runtime.csproj"), "w") as fh:
            fh.write("<Project></Project>")
        groups += 1
        if not (readable("/r/deploy/scripts/foo_test.sh", "unit-test-author")
                and readable("/r/web/a.test.ts", "unit-test-author")
                and not readable("/r/deploy/scripts/foo.sh", "unit-test-author")
                and not readable("/r/deploy/scripts/_test.sh", "unit-test-author")):
            failures.append("a co-located *_test.sh is readable, the script beside it is not (#463)")
        groups += 1
        if not all(readable("/r/web/a.%s.%s" % (fam, ext), "unit-test-author")
                   for fam in ("test", "spec") for ext in ("ts", "tsx", "js", "jsx")):
            failures.append("every *.spec.* family the *.test.* family admits is readable, *.spec.tsx included (#856)")
        if not readable(os.path.join(tproj, "FooTests.cs"), "unit-test-author"):
            failures.append("a file in a test project named by no family must be readable")
        groups += 1
        if readable(os.path.join(sproj, "Foo.cs"), "unit-test-author"):
            failures.append("a file in a non-test project must stay outside the read scope")
    case("host claude: a read-verb sentence warns",
         pasted.replace("FIXTURES: |\n  FlushQueue()\n",
                        "FIXTURES: |\n  FlushQueue()\n  read the sibling test file first and match its idiom\n"),
         "unit-test-author", False, must_warn="tells an agent with no Read", host="claude", tools=write_only)
    case("host claude: an existing TEST_PATHS file for a Write-only author is refused",
         pasted.replace("TEST_PATHS: {REAL}/tests/unit/test_flush.py", "TEST_PATHS: {REAL}/tests/unit/test_retry.py"),
         "unit-test-author", True, "safe_revert.py --delete", host="claude", tools=write_only)
    case("host claude: a SUPPORT_PATHS path lints clean for the generated author file",
         unit_ok + "SUPPORT_PATHS: {REAL}/.agent-staging/contract-support/grant.rs\n",
         "unit-test-author", False, host="claude")
    case("host claude: a Read + Write author may be handed paths",
         unit_ok, "unit-test-author", False, host="claude", tools=["Read", "Write"])
    case("host claude: the hook-confined Read admits a staged SUPPORT_PATHS path",
         pasted + "SUPPORT_PATHS: {REAL}/.agent-staging/contract-support/grant.rs\n",
         "unit-test-author", False, host="claude", tools=["Read", "Write"])
    case("host claude: the hook-confined Read refuses a source path",
         pasted + "SUPPORT_PATHS: {REAL}/src/grant.rs\n",
         "unit-test-author", True, "cannot read it", host="claude", tools=["Read", "Write"])
    case("host claude: an existing TEST_PATHS file is fine once the author can Read it",
         pasted.replace("TEST_PATHS: {REAL}/tests/unit/test_flush.py", "TEST_PATHS: {REAL}/tests/unit/test_retry.py")
         + "CORRECTION: |\n  Change only what FAILURES names.\n",
         "unit-test-author", False, host="claude", tools=["Read", "Write"])
    # --- #392: a CENSUS payload admits an existing TEST_PATHS file for an agent that has Edit ---
    census_unit = (pasted.replace("TEST_PATHS: {REAL}/tests/unit/test_flush.py", "TEST_PATHS: {REAL}/tests/unit/test_retry.py")
                   + "CENSUS: |\n  tests/unit/test_retry.py:12 — expected table count 17 becomes 18\n")
    edit_tools = ["Read", "Write", "Edit"]
    case("#392 host claude: an existing TEST_PATHS file with CENSUS and no CORRECTION lints clean",
         census_unit, "unit-test-author", False, host="claude", tools=edit_tools)
    case("#392 host claude: CENSUS for an agent with no Edit is refused",
         census_unit, "unit-test-author", True, "grants no Edit", host="claude", tools=["Read", "Write"])
    case("#392 host claude: a CENSUS payload naming a TEST_PATHS file no row names is refused",
         census_unit.replace("tests/unit/test_retry.py:12", "tests/unit/test_other.py:12"),
         "unit-test-author", True, "named by no CENSUS row", host="claude", tools=edit_tools)
    case("#392 host claude: a CENSUS with no row is refused",
         census_unit.split("CENSUS:")[0] + "CENSUS: |\n  see the dossier\n",
         "unit-test-author", True, "no `<path>:<line>", host="claude", tools=edit_tools)
    case("#392 host claude: an existing TEST_PATHS file with neither CORRECTION nor CENSUS is still refused",
         pasted.replace("TEST_PATHS: {REAL}/tests/unit/test_flush.py", "TEST_PATHS: {REAL}/tests/unit/test_retry.py"),
         "unit-test-author", True, "CORRECTION", host="claude", tools=edit_tools)
    case("#392 integration author: CENSUS is a known field and admits an existing file",
         "WORKTREE_DIR: {REAL}\nDOSSIER: {REAL}/.agent-staging/W-014.excerpt.md\nCONTRACT: |\n  fn flush()\n"
         "TEST_PATHS: {REAL}/scripts/check.sh\nTEST_FRAMEWORK: bash\nHARNESS: none\nSTYLE_SAMPLE: |\n  echo ok\n"
         "BOUNDARIES: none\nCONTRACT_HASH: 3f2611f0a91c4d8e\n"
         "CENSUS: |\n  scripts/check.sh:3 — the expected count becomes 18\n",
         "integration-test-author", False, host="claude", tools=["Read", "Grep", "Glob", "Write", "Edit"])
    case("assertion form: a result literal with no tag is a defect (LRN-0144)",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                        "PROMISE_CHECKLIST: |\n  flush — order: gives exactly `[A, B]`\n"),
         "unit-test-author", True, "assertion-form tag", host="claude", tools=write_only)
    case("assertion form: the looser `exactly` wording with no literal only warns",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                        "PROMISE_CHECKLIST: |\n  flush — retry: raises exactly once\n"),
         "unit-test-author", False, must_warn="assertion-form tag", host="claude", tools=write_only)
    case("assertion form: a tagged whole-value line is quiet",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                        "PROMISE_CHECKLIST: |\n  flush — order: gives exactly `[A, B]` [whole-value]\n"),
         "unit-test-author", False, must_warn="", host="claude", tools=write_only)
    prop_line = ("PROMISE_CHECKLIST: |\n  flush — order: oldest first → the store receives the queued "
                 "items in queue order [property: model]\n    domain: 0..20 distinct items, built in order\n")
    with_lib = "PROPERTY_LIBRARY: hypothesis (declared in pyproject.toml)\n"
    case("property line: kind, wrapped domain: and a library are quiet",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n", prop_line + with_lib),
         "unit-test-author", False, must_warn="", host="claude", tools=write_only)
    case("property line: no domain: warns",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                        prop_line.replace("    domain: 0..20 distinct items, built in order\n", "") + with_lib),
         "unit-test-author", False, must_warn="no `domain:`", host="claude", tools=write_only)
    case("property line: an unknown kind warns",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                        prop_line.replace("[property: model]", "[property: oracle]") + with_lib),
         "unit-test-author", False, must_warn="names property kind 'oracle'", host="claude", tools=write_only)
    case("property line: no library warns",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                        prop_line + "PROPERTY_LIBRARY: none declared (no property-testing library)\n"),
         "unit-test-author", False, must_warn="names no library", host="claude", tools=write_only)
    case("negative line: a refusal with no input: warns",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                        "PROMISE_CHECKLIST: |\n  flush — invalid case: refused with `Err(Empty)`\n"),
         "unit-test-author", False, must_warn="isolating input", host="claude", tools=write_only)
    case("negative line: a refusal with input: is quiet",
         pasted.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                        "PROMISE_CHECKLIST: |\n  flush — invalid case: refused with `Err(Empty)` → input: [\"a\"], passes every other guard\n"),
         "unit-test-author", False, must_warn="", host="claude", tools=write_only)
    case("unit author missing checklist",
         unit_ok.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n", ""),
         "unit-test-author", True, "PROMISE_CHECKLIST is missing")
    case("unit author optional shared idiom",
         unit_ok + "SHARED_IDIOM: |\n  fn make() -> Item\n", "unit-test-author", False)
    seam_ok = "SEAM_FACTS: |\n  Queue::flush refuses an empty batch with `Err(Empty)` (src/flush.py:12)\n  EXAMPLE_TEST: {REAL}/tests/unit/test_retry.py\n"
    case("seam facts: a rule line and one example test pass", unit_ok + seam_ok, "unit-test-author", False)
    case("seam facts: a code block is a defect",
         unit_ok + "SEAM_FACTS: |\n  ```rust\n  Queue::flush refuses an empty batch (src/flush.py:12)\n", "unit-test-author", True, "looks like code")
    case("seam facts: a body-looking line is a defect",
         unit_ok + "SEAM_FACTS: |\n  if batch.is_empty() { return Err(Empty); }\n", "unit-test-author", True, "looks like code")
    case("seam facts: an assignment is a defect",
         unit_ok + "SEAM_FACTS: |\n  Queue::flush requires limit = 5 (src/flush.py:12)\n", "unit-test-author", True, "looks like code")
    case("seam facts: a line without its path:line is a defect",
         unit_ok + "SEAM_FACTS: |\n  Queue::flush refuses an empty batch\n", "unit-test-author", True, "is not `<function>")
    case("seam facts: two example tests are a defect",
         unit_ok + seam_ok + "  EXAMPLE_TEST: {REAL}/tests/unit/other_test.py\n", "unit-test-author", True, "more than one EXAMPLE_TEST")
    case("seam facts: past the cap is a defect",
         unit_ok + "SEAM_FACTS: |\n" + "".join("  F%d refuses x (src/a.py:%d)\n" % (i, i) for i in range(1, 10)), "unit-test-author", True, "past the cap")
    case("misnamed field",
         unit_ok.replace("TEST_PATHS:", "TEST_PATH:"), "unit-test-author", True,
         "'TEST_PATH' is not a field")
    case("missing path",
         unit_ok.replace("STYLE_PATHS: {REAL}/tests/unit/test_retry.py",
                         "STYLE_PATHS: {REAL}/tests/unit/absent.py"),
         "unit-test-author", True, "does not exist")
    case("unexpanded variable",
         unit_ok + "STANDARDS: ${PLUGIN_ROOT}/skills/standards/engineering-standards.md\n",
         "unit-test-author", True, "unexpanded")
    case("unexpanded template token in an inline field",
         unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py", "CONTRACT: @@CONTRACT@@"),
         "unit-test-author", True, "template token")
    case("unexpanded template token in a block body",
         unit_ok + "SHARED_IDIOM: |\n  @@SHARED_IDIOM@@\n",
         "unit-test-author", True, "@@SHARED_IDIOM@@")
    case("url credential", unit_ok.replace("FlushQueue()", "postgres://app:hunter2@db/x"),
         "unit-test-author", True, "carries a password")
    case("secret placeholder ok", unit_ok.replace("FlushQueue()", "password: <redacted>"),
         "unit-test-author", False)
    case("checklist names only contract members: quiet", unit_ok, "unit-test-author", False,
         must_warn="", host="claude")
    grant = unit_ok.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                            "PROMISE_CHECKLIST: |\n  flush — invalid case: RepoGrant::mint(bad) raises\n")
    case("checklist names an unstaged surface: a defect naming the line", grant,
         "unit-test-author", True, "RepoGrant")
    case("staged support surface silences the defect",
         grant + "SUPPORT_PATHS: {REAL}/.agent-staging/contract-support/grant.rs\n",
         "unit-test-author", False, must_warn="", host="claude")
    case("a delivery change is a legal resume field",
         unit_ok + "DELIVERY_CHANGE: |\n  land the file as one Write plus Edits under the cap\n",
         "unit-test-author", False)

    # --- issue #78: relative SUPPORT_PATHS-shaped tokens in prose resolve
    # against --worktree, not only absolute ones ---
    grant_in_prose = grant.replace(
        "FIXTURES: |\n  FlushQueue()\n",
        "FIXTURES: |\n  FlushQueue()\n  see .agent-staging/contract-support/grant.rs for the shape\n",
    )
    case("a relative support path in prose is unresolved with no --worktree",
         grant_in_prose, "unit-test-author", True, "RepoGrant")
    case("a relative support path in prose is resolved against --worktree",
         grant_in_prose, "unit-test-author", False, worktree=True)

    # --- issue #77: a relative path in a path-valued field is refused ---
    case("relative TEST_PATHS is refused",
         unit_ok.replace("TEST_PATHS: {REAL}/tests/unit/test_flush.py",
                         "TEST_PATHS: tests/unit/test_flush.py"),
         "unit-test-author", True, "relative path")
    case("relative CONTRACT path is refused",
         unit_ok.replace("CONTRACT: {REAL}/tests/unit/test_retry.py",
                         "CONTRACT: tests/unit/test_retry.py"),
         "unit-test-author", True, "relative path")
    case("a pasted CONTRACT block is not checked for relative-ness",
         pasted, "unit-test-author", False, host="claude", tools=write_only, must_warn="")

    # --- issue #79: a shell tally is never a credential finding ---
    case("pass=0 shell tally is not a credential",
         unit_ok + "SHARED_IDIOM: |\n  pass=0\n", "unit-test-author", False)
    case("pass counter increment is not a credential",
         unit_ok + "SHARED_IDIOM: |\n  pass=$((pass + 1))\n", "unit-test-author", False)
    case("passed= with no value is not a credential",
         unit_ok + "SHARED_IDIOM: |\n  passed=\n", "unit-test-author", False)
    case("passes=N counter is not a credential",
         unit_ok + "SHARED_IDIOM: |\n  passes=N\n", "unit-test-author", False)
    case("password literal is still a credential",
         unit_ok + "SHARED_IDIOM: |\n  password=\"hunter2\"\n", "unit-test-author", True,
         "carries what looks like a live secret")

    # --- issue #75: an unverified env-var / fixture-mechanism claim warns ---
    case("an unverified env-var claim warns",
         unit_ok + "SHARED_IDIOM: |\n  NIGHTWATCH_APP_DATABASE_URL targets the same "
                   "database the fixture pools use.\n",
         "unit-test-author", False, must_warn="verified", host="claude")
    case("a verified note on the next line silences the env-claim warning",
         unit_ok + "SHARED_IDIOM: |\n  NIGHTWATCH_APP_DATABASE_URL targets the shared "
                   "POSTGRES_DB.\n  verified: echo $NIGHTWATCH_APP_DATABASE_URL\n",
         "unit-test-author", False, must_warn="", host="claude")
    case("a discovery instruction never claims the fact, so it is quiet",
         unit_ok + "SHARED_IDIOM: |\n  discover which database NIGHTWATCH_APP_DATABASE_URL "
                   "targets before writing the fixture.\n",
         "unit-test-author", False, must_warn="", host="claude")

    integ = (
        "WORKTREE_DIR: {REAL}\nDOSSIER: {REAL}/.agent-staging/W-014.excerpt.md\n"
        "CONTRACT: |\n  fn flush()\nTEST_PATHS: {REAL}/tests/integration/test_flow.py\n"
        "TEST_FRAMEWORK: pytest\nHARNESS: |\n  app_client\nSTYLE_SAMPLE: |\n  def test_y(): pass\n"
        "BOUNDARIES: IClock\nCONTRACT_HASH: 3f2611f0a91c4d8e\n"
    )
    rw = ["Read", "Grep", "Glob", "Write"]
    case("integration author: a fresh excerpt matches the live dossier",
         integ, "integration-test-author", False, host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md", must_warn="")
    case("integration author: a stale excerpt is refused, section named",
         integ.replace("W-014.excerpt.md", "W-014.stale.md"), "integration-test-author", True,
         "Acceptance criteria", host="claude", tools=rw, live="{REAL}/.discovery/dossiers/W-014-x.md")
    case("integration author: an excerpt not compared warns",
         integ, "integration-test-author", False, host="claude", tools=rw, must_warn="not compared")
    case("integration author: the live dossier as DOSSIER cannot be bounded",
         integ.replace("DOSSIER: {REAL}/.agent-staging/W-014.excerpt.md",
                       "DOSSIER: {REAL}/.discovery/dossiers/W-014-x.md"),
         "integration-test-author", True, "not an excerpt", host="claude", tools=rw)
    case("integration author: a routed unit surface may carry PROMISE_CHECKLIST",
         integ + "PROMISE_CHECKLIST: |\n  flush — return meaning: count\nCITATION: |\n  // promise: x\n",
         "integration-test-author", False, host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")

    case("integration author: PROMISE_CHECKLIST without CITATION is a defect (LRN-0074)",
         integ + "PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
         "integration-test-author", True, "no CITATION", host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")
    case("integration author: `PROMISE_CHECKLIST: none` needs no CITATION (nothing to cite)",
         integ + "PROMISE_CHECKLIST: none (IT-2 carries them)\n",
         "integration-test-author", False, host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")
    case("integration author: PROMISE_CHECKLIST with CITATION does not warn",
         integ + "PROMISE_CHECKLIST: |\n  flush — return meaning: count\n"
         "CITATION: |\n  // promise: x\n",
         "integration-test-author", False, host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")

    # --- #802: a repository whose lint refuses prose comments (COMMENT_RULE) gets no citation comment ---
    rule = "COMMENT_RULE: |\n  This repository's lint refuses prose comments. Write no comment of your own.\n"
    case("#802: COMMENT_RULE with a `// promise:` CITATION warns",
         integ + "PROMISE_CHECKLIST: |\n  flush — return meaning: count\nCITATION: |\n  // promise: x\n" + rule,
         "integration-test-author", False, must_warn="lint refuses prose comments", host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")
    case("#802: COMMENT_RULE with `CITATION: none` does not warn",
         integ + "PROMISE_CHECKLIST: |\n  flush — return meaning: count\nCITATION: |\n  none: cite the id in the title\n" + rule,
         "integration-test-author", False, must_warn="", host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")
    case("#802: no COMMENT_RULE, a `// promise:` CITATION does not warn (the repo allows comments)",
         integ + "PROMISE_CHECKLIST: |\n  flush — return meaning: count\nCITATION: |\n  // promise: x\n",
         "integration-test-author", False, must_warn="", host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")

    # --- issue #78: a routed checklist is checked the same way as the unit
    # author's, SUPPORT_PATHS included ---
    # --- #313: CI_ENVIRONMENT for tests that reach a live service ---
    stack = integ.replace("HARNESS: |\n  app_client\n",
                          "HARNESS: |\n  app_client against a throwaway Postgres from testcontainers\n")
    ci_env = ("CI_ENVIRONMENT: |\n  services: none (CI has no postgres)\n"
              "  skip: SKIP_STACK_TESTS=1\n  guard: require_stack!();\n")
    case("integration author: a service-backed test with no CI_ENVIRONMENT is refused",
         stack, "integration-test-author", True, "no CI_ENVIRONMENT", host="claude", tools=rw)
    case("integration author: a service-backed test with CI_ENVIRONMENT passes",
         stack + ci_env, "integration-test-author", False, host="claude", tools=rw, live="{REAL}/.discovery/dossiers/W-014-x.md", must_warn="")
    case("integration author: a CI_ENVIRONMENT without a guard line is refused",
         stack + "CI_ENVIRONMENT: |\n  services: none\n  skip: none\n", "integration-test-author",
         True, "`guard:`", host="claude", tools=rw)
    case("integration author: no live service and no CI_ENVIRONMENT passes",
         integ, "integration-test-author", False, host="claude", tools=rw, live="{REAL}/.discovery/dossiers/W-014-x.md", must_warn="")
    # --- #533: the [IT] slice of the promise checklist reaches an integration author ---
    itcl = {".discovery/checklists/W-014.md": "- Flush.add — return: gives 3 [UT]\n- Flush.run — flow: drains [IT]\n"}
    case("#533: an integration author with no PROMISE_CHECKLIST while [IT] lines exist is refused",
         integ, "integration-test-author", True, "[IT]",
         host="claude", tools=rw, worktree=True, repo_files=itcl)
    case("#533: an explicit `none (owner)` is accepted",
         integ + "PROMISE_CHECKLIST: none (IT-2 carries them)\n",
         "integration-test-author", False, host="claude", tools=rw, worktree=True, repo_files=itcl)
    # --- #301: TEST_FORM_RULES when the repository declares refused forms ---
    forms = {".agent-pipeline/test-forms.txt": "# refused\nenv!(\"CARGO_MANIFEST_DIR\") -> testsupport::root()\n"}
    case("integration author: a repo that declares refused forms, payload without the field, is refused",
         integ, "integration-test-author", True, "no TEST_FORM_RULES", host="claude", tools=rw,
         worktree=True, repo_files=forms)
    case("integration author: TEST_FORM_RULES present passes",
         integ + "TEST_FORM_RULES: |\n  env!(\"CARGO_MANIFEST_DIR\") -> testsupport::root()\n",
         "integration-test-author", False, host="claude", tools=rw, worktree=True, repo_files=forms,
         live="{REAL}/.discovery/dossiers/W-014-x.md", must_warn="")
    case("integration author: `none declared` against a repo that declares forms is refused",
         integ + "TEST_FORM_RULES: none declared\n", "integration-test-author", True,
         "none declared", host="claude", tools=rw, worktree=True, repo_files=forms)
    case("integration author: a repo with no test-forms file needs no TEST_FORM_RULES",
         integ, "integration-test-author", False, host="claude", tools=rw, worktree=True, live="{REAL}/.discovery/dossiers/W-014-x.md", must_warn="")
    dg_mark = "# support_digest.py: signatures and doc comments only; bodies replaced by \u2026\n"
    dg_line = "SUPPORT_DIGEST: {REAL}/.agent-staging/support-digest.md\n"
    dg_files = {".agent-staging/sealed-paths.txt": "# sealed\nsrc/flush.py\n",
                ".agent-staging/support-digest.md": dg_mark + "\n## tests/support/harness.py (python, 3 lines)\n"}
    case("integration author: a staged SUPPORT_DIGEST that names no sealed path is quiet",
         integ + dg_line, "integration-test-author", False, host="claude", tools=rw, worktree=True,
         repo_files=dg_files, live="{REAL}/.discovery/dossiers/W-014-x.md", must_warn="")
    case("integration author: a SUPPORT_DIGEST that covers a sealed path is refused",
         integ + dg_line, "integration-test-author", True, "read policy seals", host="claude", tools=rw,
         worktree=True, repo_files={**dg_files, ".agent-staging/support-digest.md":
                                    dg_mark + "\n## src/flush.py (python, 3 lines)\n"})
    case("integration author: a hand-written SUPPORT_DIGEST (no generator marker) is refused",
         integ + dg_line, "integration-test-author", True, "marker missing", host="claude", tools=rw,
         worktree=True, repo_files={**dg_files, ".agent-staging/support-digest.md": "def f(): return 1\n"})
    case("unit author: a repo that declares refused forms, payload without the field, is refused",
         unit_ok, "unit-test-author", True, "no TEST_FORM_RULES", host="claude", worktree=True,
         repo_files=forms)

    integ_grant = integ + ("PROMISE_CHECKLIST: |\n  flush — invalid case: RepoGrant::mint(bad) raises\n"
                           "CITATION: |\n  // promise: x\n")
    case("integration author with a routed checklist: an unstaged surface is a defect",
         integ_grant, "integration-test-author", True, "RepoGrant", host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")
    case("integration author with a routed checklist: a staged SUPPORT_PATHS is quiet",
         integ_grant + "SUPPORT_PATHS: {REAL}/.agent-staging/contract-support/grant.rs\n",
         "integration-test-author", False, host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")

    # --- issue #82: FAILURES + CORRECTION, the corrective-round pair for a
    # Phase 6 row-1 ruling on a pre-existing test ---
    corrective = integ + (
        "FAILURES: |\n  assert census == 18, got 17\n"
        "BASELINE_COUNTS_FROM: 9c2f1ab\n"
        "CORRECTION: |\n  1. Update EXPECTED_TABLES to 17 entries.\n"
        "  Read the whole file, then Write it back with exactly this change, "
        "nothing else.\n"
    )
    case("integration author: FAILURES + CORRECTION lints clean",
         corrective, "integration-test-author", False, host="claude", tools=rw,
         live="{REAL}/.discovery/dossiers/W-014-x.md")
    case("integration author: an unknown field is still refused beside FAILURES/CORRECTION",
         corrective.replace("CORRECTION:", "CORRECTON:"), "integration-test-author", True,
         "not a field", host="claude", tools=rw, live="{REAL}/.discovery/dossiers/W-014-x.md")

    impl = (
        "WORKTREE_DIR: {REAL}\nBRANCH: fix/x-p1\nMODE: build\nCONTRACT: |\n  fn a()\n"
        "PACKAGE: P1 thing\nOWNED_PATHS: src/flush.py\nCRITERIA: |\n  1. x\n"
        "TEST_COMMAND: pytest -q\nHOOKS: none\nSTANDARDS: {REAL}/tests/unit/test_retry.py\nJIRA_KEY: PROJ-1\n"
    )
    case("implementer build clean", impl, "implementer", False)
    hooked = impl.replace("HOOKS: none\n", "HOOKS: |\n  the anchor fixer rewrites docs\n  EXPECTED_HOOK_OUTPUTS:\n    anchor-fixer: docs/architecture/*.md\n")
    case("implementer expected hook outputs clean", hooked, "implementer", False)
    case("expected hook outputs: a step with no glob",
         hooked.replace("anchor-fixer: docs/architecture/*.md", "anchor-fixer"), "implementer", True, "not `<hook step>: <glob>`")
    case("expected hook outputs: an absolute glob",
         hooked.replace("docs/architecture/*.md", "/docs/*.md"), "implementer", True, "relative to the worktree")
    case("expected hook outputs: the whole tree",
         hooked.replace("docs/architecture/*.md", "**/*"), "implementer", True, "narrower than the whole tree")
    case("expected hook outputs: a glob over an owned path",
         hooked.replace("docs/architecture/*.md", "src/*.py"), "implementer", True, "matches OWNED_PATHS")
    case("#588: a package label in OWNED_PATHS is a defect",
         impl.replace("OWNED_PATHS: src/flush.py", "OWNED_PATHS: src/flush.py, P2 reload guard"), "implementer", True, "is a package label")
    route_impl = ["OWNED_PATHS: apps/web/app/(app)/[orgSlug]/settings/page.tsx, apps/web/app/[[...slug]]/page.tsx"]
    check_ok = not [f for f in owned_path_findings(route_impl, "implementer") if "is a glob" in f]
    print(f"{'ok  ' if check_ok else 'FAIL'}  #490: a bracketed route folder ([orgSlug], [[...slug]]) in OWNED_PATHS is literal, not a glob")
    if not check_ok:
        failures.append("route bracket")
    still = [f for f in owned_path_findings(["OWNED_PATHS: src/[ab]x.py"], "implementer") if "is a glob" in f]
    print(f"{'ok  ' if still else 'FAIL'}  #490: a bracket class inside a file name stays a glob")
    if not still:
        failures.append("bracket class")
    case("#490: a glob in OWNED_PATHS is a defect",
         impl.replace("OWNED_PATHS: src/flush.py", "OWNED_PATHS: src/flush.py, crates/*/src/*.rs"), "implementer", True, "is a glob")
    case("implementer hooks required",
         impl.replace("HOOKS: none\n", ""), "implementer", True, "HOOKS is missing")
    case("implementer block body is not a field",
         impl.replace("MODE: build", "MODE: fix").replace("PACKAGE: P1 thing\n", "")
         .replace("CRITERIA: |\n  1. x\n", "CRS: |\n  CR-1: rename x\n  TODO: y\n\n  CR-2: hoist z\n"),
         "implementer", False)
    case("implementer build missing package",
         impl.replace("PACKAGE: P1 thing\n", ""), "implementer", True, "PACKAGE is missing")
    fix = impl.replace("MODE: build", "MODE: fix").replace("PACKAGE: P1 thing\n", "").replace("CRITERIA: |\n  1. x\n", "")
    case("implementer fix takes CR_EXCERPTS, quoted code with ${HOME} is not a variable",
         fix + "CRS: |\n  CR-1: x\nCR_EXCERPTS: |\n  # src/a.sh:1-2 (CR-1)\n  1: cd ${HOME}/x\n", "implementer", False)
    case("implementer fix needs crs or failures", fix, "implementer", True, "CRS / FAILURES")
    case("implementer fix with failures", fix + "FAILURES: |\n  assert x\nBASELINE_COUNTS_FROM: pre-change tree re-run\n", "implementer", False)
    case("implementer fix: several failing tests of one package travel in one FAILURES block",
         fix + "FAILURES: |\n  test_flush_retry\n    expected 3, got 2\n  test_reload_empty\n    KeyError: 'x'\n"
         "  test_flush_order\n    assert a == b\nBASELINE_COUNTS_FROM: pre-change tree re-run\n", "implementer", False)
    case("a diff hunk header is not a template token",
         fix + "FAILURES: |\n  @@ -1,4 +1,5 @@\n  -assert x\n  +assert y\nBASELINE_COUNTS_FROM: pre-change tree re-run\n", "implementer", False)
    case("implementer bad mode", impl.replace("MODE: build", "MODE: repair"), "implementer", True, "takes one of")
    case("implementer misnamed owned paths",
         impl.replace("OWNED_PATHS:", "OWNED_PATH:"), "implementer", True, "did you mean OWNED_PATHS")
    case("test command verb contradicts a bash shebang",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: python3 {REAL}/scripts/check.sh"),
         "implementer", True, "shebang says")
    case("test command verb matches the shebang",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: bash {REAL}/scripts/check.sh --fast"),
         "implementer", False)
    case("test command bash verb over a python script",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: RUST_LOG=x sh {REAL}/scripts/check.py"),
         "implementer", True, "shebang says")
    case("a run_tests wrapper over a chain of bash scripts is shell, not python3 arguments (#363)",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: python3 run_tests.py --log x.log -- bash {REAL}/scripts/check.sh && bash {REAL}/scripts/check.sh"),
         "implementer", False)
    case("a run_tests wrapper still checks the script behind it (#363)",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: python3 run_tests.py --log x.log -- python3 {REAL}/scripts/check.sh && bash {REAL}/scripts/check.sh"),
         "implementer", True, "shebang says")
    case("a bad verb after && is still caught (#363)",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: bash {REAL}/scripts/check.sh && python3 {REAL}/scripts/check.sh"),
         "implementer", True, "shebang says")
    case("test command as a block field",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: |\n  python3 {REAL}/scripts/check.sh"),
         "implementer", True, "shebang says")

    plan = (
        "LENS: plan\nDOSSIER: {REAL}/tests/unit/test_retry.py\nWORKTREE_DIR: {REAL}\n"
        "CRITERIA: |\n  1. x\nSTANDARDS: {REAL}/tests/unit/test_retry.py\n"
        "CONTEXT_DOCS: {REAL}/tests/unit/test_retry.py\nROUND: 1\n"
    )
    case("reviewer plan clean", plan, "reviewer", False)
    case("a pass over product code needs its scope",
         plan.replace("LENS: plan", "LENS: defects"), "reviewer", True, "SCOPE is missing")
    case("the plan lens takes no question sets",
         plan + "QUESTION_SETS: style\n", "reviewer", True, "QUESTION_SETS is in a plan-lens payload")

    bare = (
        "LENS: defects\nQUESTION_SETS: correctness\nWORKTREE_DIR: {REAL}\nSCOPE: |\n  src/flush.py :: flush (changed)\n"
        "CONTRACT: |\n  fn flush()\nRUN_EVIDENCE: |\n  3 passed\nCRITERIA: |\n  1. x\n"
        "STANDARDS: {REAL}/tests/unit/test_retry.py\n"
        "RULES: |\n  #### Resource Management\n  Prefer `with` over manual close.\n"
        "CONTEXT_DOCS: {REAL}/tests/unit/test_retry.py\nARBITRATIONS: none\nROUND: 1\n"
        "SIGNALS: |\n  FAILURE-SIGNALS: none\n"
    )
    case("a pass over product code needs its diff, the dossier and the context map",
         bare, "reviewer", True, "DIFF is missing")
    style = (bare + "DOSSIER: {REAL}/tests/unit/test_retry.py\nDIFF: {REAL}/tests/unit/test_retry.py\n"
             "CONTEXT_MAP: {REAL}/tests/unit/test_retry.py\n")
    case("reviewer defects pass clean", style, "reviewer", False)
    proof = ("LENS: proof\nWORKTREE_DIR: {REAL}\nSTANDARDS: {REAL}/tests/unit/test_retry.py\nROUND: 1\n"
             "CRITERIA: |\n  1. x (owner: t.py; env: gui)\nCAPTURES: {REAL}/tests/unit/test_retry.py\nDATA_CHECK: warn\n")
    case("reviewer proof clean", proof, "reviewer", False)
    case("the proof lens needs its captures", proof.replace("CAPTURES: {REAL}/tests/unit/test_retry.py\n", ""),
         "reviewer", True, "CAPTURES is missing")
    case("the proof lens never gets the diff", proof + "DIFF: {REAL}/tests/unit/test_retry.py\n",
         "reviewer", True, "never sees the code")
    case("a pass over product code needs rules",
         style.replace("RULES: |\n  #### Resource Management\n  Prefer `with` over manual close.\n", ""),
         "reviewer", True, "RULES is missing")
    case("a parenthetical after the field name lints as the field",
         style.replace("RULES: |", "RULES (narrowed per lens): |")
         .replace("CRITERIA: |", "CRITERIA(3 verbatim): |"),
         "reviewer", False)
    case("a misnamed field is still refused beside a parenthetical",
         style.replace("RULES: |", "RULE (narrowed per lens): |"),
         "reviewer", True, "'RULE' is not a field")
    case("reviewer plan takes no rules",
         plan + "RULES: none\n", "reviewer", False)
    case("reviewer plan takes the product-coherence fields",
         plan + "PRODUCT_MODEL: none\nADR_INDEX: {REAL}/tests/unit/test_retry.py\n"
         "RELATED_DOSSIERS: none\nREADER: second\n", "reviewer", False)
    live = plan.replace("DOSSIER: {REAL}/tests/unit/test_retry.py",
                        "DOSSIER: {REAL}/.discovery/dossiers/W-014-x.md")
    case("reviewer plan dossier inside its worktree", live, "reviewer", False)
    case("bounded read: a path beside a partial-read instruction is refused",
         live.replace("DOSSIER: {REAL}/.discovery/dossiers/W-014-x.md",
                      "DOSSIER: {REAL}/.discovery/dossiers/W-014-x.md — read ## Problem only, never ## Build log"),
         "reviewer", True, "cannot be bounded", host="claude", tools=["Read", "Grep", "Glob"])
    case("reviewer plan dossier from another checkout",
         live.replace("WORKTREE_DIR: {REAL}\n", "WORKTREE_DIR: {REAL}/tests\n"),
         "reviewer", True, "not WORKTREE_DIR's")

    drafter = (
        "MODE: pr\nDOSSIER-EXCERPTS: |\n  ## Problem\nFORMAT: |\n  shape\n"
        "TARGET_PATHS: {REAL}/.discovery/pr-draft.md\nSCRUB: W-014\n"
    )
    case("drafter pr clean, hyphen field accepted", drafter, "document-drafter", False)
    adr = drafter.replace("MODE: pr", "MODE: adr").replace(
        "DOSSIER-EXCERPTS: |\n  ## Problem\n",
        "DECISIONS: |\n  evidence: the socket is '/var/run/docker.sock' and auth in $HOME/.docker/config.json\n")
    case("#362: quoted DECISIONS evidence with a VM path and a $HOME path lints clean",
         adr, "document-drafter", False)
    case("#362: a $VAR/ path in an instruction field is not tested as /...",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: cat $HOME/.docker/config.json"),
         "implementer", False)
    case("#362: a real missing absolute path in an instruction field still fails",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: cat /no/such/place/here"),
         "implementer", True, "does not exist")
    case("#362: a contract sentence beside a path is not a partial-read instruction",
         live.replace("CONTRACT: |\n", "CONTRACT: |\n  status is read only that one time, see {REAL}/tests/unit/test_retry.py\n")
         if "CONTRACT: |\n" in live else
         "WORKTREE_DIR: {REAL}\nCONTRACT: |\n  status is read only that one time, see {REAL}/tests/unit/test_retry.py\n",
         None, False)
    case("drafter adr needs decisions",
         drafter.replace("MODE: pr", "MODE: adr"), "document-drafter", True, "DECISIONS is missing")
    da_dossier = ("---\nid: W-014\n---\n## Approach\nflush\n"
                  "Diagrams new: seq-flush \u2014 the flush flow, c4-queue \u2014 queue types\n")
    da = (
        "DOSSIER_ID: W-014\nPROBLEM: |\n  queues drop\nAPPROACH: |\n  flush\n"
        "CONTRACT: |\n  fn flush()\nWORK_DIR: {REAL}/.discovery/visual-review/W-014/work\n"
        "OUT_DIR: {REAL}/.discovery/visual-review/W-014\nSCRIPTS_DIR: {REAL}/scripts\n"
        "REPO: {REAL}\nDIAGRAMS_NEW: |\n  seq-flush \u2014 the flush flow\n  c4-queue \u2014 queue types\n"
    )
    da_files = {".discovery/dossiers/W-014-x.md": da_dossier,
                ".discovery/visual-review/W-014/work/summary.json": "{}"}
    case("diagram author clean", da, "diagram-author", False, repo_files=da_files, must_warn="")
    case("diagram author: ERRORS is optional", da + "ERRORS: |\n  l1.json: x\n", "diagram-author", False,
         repo_files=da_files)
    case("diagram author: missing field", da.replace("REPO: {REAL}\n", ""), "diagram-author", True,
         "REPO is missing", repo_files=da_files)
    case("diagram author: DIAGRAMS_NEW differs from the dossier",
         da.replace("  c4-queue \u2014 queue types\n", ""), "diagram-author", True,
         "Diagrams new:", repo_files=da_files)
    case("diagram author: none against a dossier that lists stems",
         da.replace("DIAGRAMS_NEW: |\n  seq-flush \u2014 the flush flow\n  c4-queue \u2014 queue types\n",
                    "DIAGRAMS_NEW: none\n"), "diagram-author", True, "Diagrams new:", repo_files=da_files)
    case("diagram author: a bad stem prefix",
         da.replace("c4-queue", "foo-queue"), "diagram-author", True, "not valid",
         repo_files={**da_files, ".discovery/dossiers/W-014-x.md": da_dossier.replace("c4-queue", "foo-queue")})
    case("diagram author: none with no dossier line is clean",
         da.replace("DIAGRAMS_NEW: |\n  seq-flush \u2014 the flush flow\n  c4-queue \u2014 queue types\n",
                    "DIAGRAMS_NEW: none\n"), "diagram-author", False,
         repo_files={**da_files, ".discovery/dossiers/W-014-x.md": "---\nid: W-014\n---\n## Approach\nflush\n"})
    # stage 3: AFFECTED carries every affected existing diagram; a bare `none` on the dossier line (an older dossier) stays valid
    da_aff = {".discovery/dossiers/W-014-x.md": da_dossier + "Diagrams affected: c4-ports, seq-boot\n",
              ".discovery/visual-review/W-014/work/summary.json": "{}"}
    case("diagram author: affected diagrams, AFFECTED absent", da, "diagram-author", True, "AFFECTED", repo_files=da_aff)
    case("diagram author: AFFECTED misses a stem", da + "AFFECTED: |\n  c4-ports \u2014 the port set\n", "diagram-author", True,
         "seq-boot", repo_files=da_aff)
    case("diagram author: AFFECTED lists every stem (and more)",
         da + "AFFECTED: |\n  c4-ports \u2014 the port set\n  seq-boot \u2014 boot\n  c1-ctx \u2014 anchored in a stub\n", "diagram-author", False,
         repo_files=da_aff)
    case("diagram author: bare `Diagrams affected: none` needs no AFFECTED",
         da, "diagram-author", False,
         repo_files={**da_files, ".discovery/dossiers/W-014-x.md": da_dossier + "Diagrams affected: none\n"})
    case("diagram author: `none \u2014 why` on the dossier line needs no AFFECTED",
         da, "diagram-author", False,
         repo_files={**da_files, ".discovery/dossiers/W-014-x.md": da_dossier + "Diagrams affected: none \u2014 no diagram shows this, helper only\n"})
    case("diagram author: OUT_DIR outside the repo",
         da.replace("OUT_DIR: {REAL}/.discovery/visual-review/W-014", "OUT_DIR: {REAL}/../elsewhere"),
         "diagram-author", True, "not under REPO", repo_files=da_files)
    # the branch rule: DECISION is the rule's answer over the criteria
    da_branch = {".discovery/dossiers/W-014-x.md": da_dossier + "## Acceptance criteria\n\n1. If the flush fails, retry 3 times.\n",
                 ".discovery/visual-review/W-014/work/summary.json": "{}"}
    case("diagram author: criteria with branches, DECISION: yes is clean", da + "DECISION: yes\n", "diagram-author", False,
         repo_files=da_branch)
    case("diagram author: criteria with branches, no DECISION field", da, "diagram-author", True, "DECISION", repo_files=da_branch)
    case("diagram author: criteria with branches, DECISION: no", da + "DECISION: no\n", "diagram-author", True,
         "name branches", repo_files=da_branch)
    case("diagram author: no branches, DECISION: yes", da + "DECISION: yes\n", "diagram-author", True,
         "no branch word", repo_files=da_files)
    case("diagram author: DECISION: no without branches is clean", da + "DECISION: no\n", "diagram-author", False, repo_files=da_files)
    case("diagram author: DECISION must be yes or no", da + "DECISION: maybe\n", "diagram-author", True, "yes` or `no", repo_files=da_files)
    # a field that appears twice (issue #107)
    delivery = "DELIVERY_CHANGE: |\n  one Write, then Edits\n"
    case("one DELIVERY_CHANGE block is clean", unit_ok + delivery, "unit-test-author", False)
    case("two DELIVERY_CHANGE blocks are refused",
         unit_ok + delivery + delivery, "unit-test-author", True, "appears twice")
    case("a repeated field is refused with no kind too",
         "A_FIELD: 1\nA_FIELD: 2\n", None, True, "first at line 1")
    integ = (
        "WORKTREE_DIR: {REAL}\nDOSSIER: {REAL}/.agent-staging/W-014.excerpt.md\n"
        "CONTRACT: |\n  fn flush()\nTEST_PATHS: {REAL}/tests/integration/test_flow.py\n"
        "TEST_FRAMEWORK: pytest\nHARNESS: |\n  conftest\nSTYLE_SAMPLE: |\n  def test_x(): pass\n"
        "BOUNDARIES: |\n  none\nCONTRACT_HASH: 3f2611f0a91c4d8e\n"
    )
    case("CORRECTION plus DELIVERY_CHANGE is clean",
         integ + "CORRECTION: |\n  fix the assert\n" + delivery, "integration-test-author", False,
         host="claude")

    # VM-side paths and comma-separated lists (issue #94)
    vm = "limactl shell nightwatch -- bash -lc 'CARGO_TARGET_DIR=/var/tmp/nonexistent-x cargo test'"
    case("a limactl-wrapped command with a VM-only path is clean",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: " + vm), "implementer", False)
    case("an ssh remote command is not checked for existence",
         "NOTE: ssh build-host 'ls /srv/nonexistent-x/out'\n", None, False)
    case("a docker exec command is not checked for existence",
         "NOTE: docker exec ci cat /srv/nonexistent-x/out\n", None, False)
    case("a local path after a remote command is still checked",
         "NOTE: ssh host 'true' && cat /no/such/place/here\n", None, True, "does not exist")
    case("a log the command will write is not checked for existence",
         impl.replace("TEST_COMMAND: pytest -q",
                      "TEST_COMMAND: run_tests --log /var/tmp/nonexistent-x.log -- pytest -q"),
         "implementer", False)
    case("a missing local path is still a defect",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: cat /var/tmp/nonexistent-x"),
         "implementer", True, "does not exist")
    support = ("SUPPORT_PATHS: {REAL}/.agent-staging/contract-support/grant.rs,"
               "{REAL}/tests/unit/test_retry.py\n")
    case("a comma-only SUPPORT_PATHS list resolves every entry",
         unit_ok + support, "unit-test-author", False, host="claude")
    case("a comma list still checks every entry for existence",
         "SUPPORT_PATHS: {REAL}/tests/unit/test_retry.py,/no/such/place/here\n", None, True,
         "does not exist")
    case("a comma list is checked for a relative entry",
         "SUPPORT_PATHS: {REAL}/tests/unit/test_retry.py,rel/b.rs\n", None, True, "relative path")

    # verbatim prose is exempt from the token and weak-secret heuristics (issue #101)
    case("${HOME} in CRITERIA is clean",
         impl.replace("CRITERIA: |\n  1. x", "CRITERIA: |\n  1. expands ${HOME} and ~"),
         "implementer", False)
    case("${HOME} in an instruction field is refused",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: ls ${HOME}"),
         "implementer", True, "is unexpanded")
    case("--allow-token clears an intended ${HOME}",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: ls ${HOME}"),
         "implementer", False, allow_tokens=["${HOME}"])
    case("a stale --allow-token is refused", impl, "implementer", True,
         "--allow-token ${HOME} matched no", allow_tokens=["${HOME}"])
    case("token: a quoted in CRITERIA is no secret finding",
         impl.replace("CRITERIA: |\n  1. x", "CRITERIA: |\n  1. run `login --token: a` and expect 401"),
         "implementer", False)
    case("a secret assignment in an instruction field is still flagged",
         impl.replace("TEST_COMMAND: pytest -q", "TEST_COMMAND: pytest -q  # token: hunter2hunter2"),
         "implementer", True, "live secret")
    case("a key-shaped value inside CRITERIA is still flagged",
         impl.replace("CRITERIA: |\n  1. x", "CRITERIA: |\n  1. api_key: Zq81xLm20PfWv93nKd47TyRs55"),
         "implementer", True, "live secret")
    case("a known key prefix is flagged in a verbatim block with no assignment",
         impl.replace("CRITERIA: |\n  1. x", "CRITERIA: |\n  1. sees sk-abcdefghijklmnop1234"),
         "implementer", True, "shaped like a live secret")

    # a payload field whose tool the agent lacks (issue #104)
    scout = "WORKTREE_DIR: {REAL}\nBASELINE: 3f2611f\nHEAD: e09ab77\nSHARD_FILE: {REAL}\nSHARD: 1\nHINT: |\n  flush\n"
    case("drafter without Write is refused", drafter, "document-drafter", True, "grants no Write",
         host="claude", tools=["Read", "Grep", "Glob"])
    case("drafter with Write is clean", drafter, "document-drafter", False,
         host="claude", tools=["Read", "Grep", "Glob", "Write"])
    case("scout without Bash is refused", scout, "blast-radius-scout", True, "grants no Bash",
         host="claude", tools=["Read", "Grep", "Glob"])
    case("scout with Bash is clean", scout, "blast-radius-scout", False,
         host="claude", tools=["Read", "Grep", "Glob", "Bash"])

    case("no kind still checks paths", "X: /no/such/place/here\n", None, True, "does not exist")

    # --- #458: a toolchain hook with no COMMIT_ENV warns; with one, or with no toolchain, it is quiet ---
    cargo_hook = impl.replace("HOOKS: none\n", "HOOKS: |\n  the pre-commit hook runs cargo fmt and cargo clippy --fix\n")
    case("#458: a cargo hook and no COMMIT_ENV warns", cargo_hook, "implementer", False, must_warn="COMMIT_ENV")
    case("#458: a cargo hook with COMMIT_ENV is quiet", cargo_hook.replace(
        "STANDARDS:", "COMMIT_ENV: |\n  export PATH=\"$HOME/.cargo/bin:$PATH\"\nSTANDARDS:"), "implementer", False, must_warn="")
    case("#458: HOOKS none is quiet", impl, "implementer", False, must_warn="")

    # --- #433: a unit-author checklist past the gate is refused with the split named ---
    big = unit_ok.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                          "PROMISE_CHECKLIST: |\n" + "".join("  line %d — return meaning: count\n" % i for i in range(21)))
    small = unit_ok.replace("PROMISE_CHECKLIST: |\n  flush — return meaning: count\n",
                            "PROMISE_CHECKLIST: |\n" + "".join("  line %d — return meaning: count\n" % i for i in range(20)))
    two = ("TEST_PATHS: {REAL}/tests/unit/test_flush.py,{REAL}/tests/unit/test_retry.py\n")
    case("#433: 21 checklist lines are refused", big, "unit-test-author", True, "unit-author gate", host="claude")
    case("#433: the refusal names the split by test file", big.replace(
        "TEST_PATHS: {REAL}/tests/unit/test_flush.py\n", two), "unit-test-author", True, "harness file first", host="claude")
    case("#433: 20 checklist lines pass the gate", small, "unit-test-author", False, host="claude")

    # --- LRN-0088, LRN-0032, LRN-0023: orchestrator-only hook skip, workspace contract check, excerpt leak ---
    case("LRN-0088: a payload that tells the agent to skip the hook is refused",
         impl.replace("HOOKS: none\n", "HOOKS: |\n  commit with git commit --no-verify when clippy fails\n"), "implementer", True, "--no-verify")
    case("LRN-0088: git commit -n is the same skip",
         impl.replace("HOOKS: none\n", "HOOKS: |\n  run git commit -n -m x\n"), "implementer", True, "skips the hook")
    case("LRN-0088: a line that forbids the skip passes",
         impl.replace("HOOKS: none\n", "HOOKS: |\n  never use --no-verify here\n"), "implementer", False)
    case("LRN-0024: a line that sends the agent to read a key is refused",
         impl.replace("HOOKS: none\n", "HOOKS: |\n  read the API key from .env and call the service\n"), "implementer", True, "LRN-0024")
    case("LRN-0024: a line that forbids reading the password passes",
         impl.replace("HOOKS: none\n", "HOOKS: |\n  never read the password from the vault\n"), "implementer", False)
    case("LRN-0024: a bare token count is no credential",
         impl.replace("HOOKS: none\n", "HOOKS: |\n  get the token count from the response\n"), "implementer", False)
    stub = ("WORKTREE_DIR: {REAL}\nCONTRACT: |\n  fn a()\nOWNED_PATHS: src/flush.py\n"
            "STUB_STYLE: |\n  unimplemented!()\nBUILD_CHECK: cargo check --locked\n")
    case("LRN-0032: a workspace-wide BUILD_CHECK passes",
         stub.replace("cargo check --locked", "cargo check --workspace --all-targets --locked -p core"), "stub-materialiser", False)
    case("LRN-0032: a one-crate BUILD_CHECK is refused",
         stub.replace("cargo check --locked", "cargo check -p core"), "stub-materialiser", True, "one crate")
    case("LRN-0032: a repo-default check with no -p passes", stub, "stub-materialiser", False)
    leak_repo = {".agent-staging/W-014.leak.md": "## Problem\nq\n\n## Build log\n- ruling: use X\n"}
    case("LRN-0023: an excerpt that carries the Build log is refused",
         integ.replace("W-014.excerpt.md", "W-014.leak.md"), "integration-test-author", True, "Build log",
         host="claude", tools=rw, repo_files=leak_repo)
    case("LRN-0023: a clean excerpt passes", integ, "integration-test-author", False, host="claude", tools=rw,
         repo_files=leak_repo)

    # --- #460, #465: every kind ends in a matching PAYLOAD-END sentinel ---
    def seal_for(path: str, body: str) -> str:
        label = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.splitext(os.path.basename(path))[0]).strip("-")
        return "PAYLOAD-END: %s %s\n" % (label, hashlib.sha256((label + "\n" + body).encode("utf-8")).hexdigest()[:8])

    with tempfile.TemporaryDirectory() as tmp:
        groups += 1
        path = os.path.join(tmp, "DD-1.md")
        body = "MODE: adr\nTARGET_PATHS: /x\n"
        for name, text, want in (
            ("no sentinel", body, True), ("a sealed payload", body + seal_for(path, body), False),
            ("an edited sealed payload", body + "EXTRA: y\n" + seal_for(path, body), True),
            ("trailing blank lines after the sentinel", body + seal_for(path, body) + "\n\n", False),
            ("a sentinel under another name", body + seal_for(os.path.join(tmp, "other.md"), body), True),
        ):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            got = sentinel_findings(path)
            if bool(got) != want or (want and "PAYLOAD-END" not in got[0]):
                failures.append("#460/#465: %s: expected defect=%s, got %s" % (name, want, got))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(body)
        rc = subprocess.run([sys.executable, os.path.abspath(__file__), path, "--kind", "document-drafter"],
                            capture_output=True, text=True, check=False)
        if rc.returncode != 1 or "PAYLOAD-END" not in rc.stdout:
            failures.append("#460/#465: the CLI does not refuse a payload without a sentinel: %s" % rc.stdout[-200:])

    for item in failures:
        print("SELFTEST FAIL  %s" % item)
    print("selftest: %d case group(s), %d failure(s)" % (groups, len(failures)))
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("payload", nargs="?")
    parser.add_argument("--kind", choices=sorted(FIELDS), default=None)
    parser.add_argument("--worktree", default=None,
                        help="resolve a relative path against this directory as well")
    parser.add_argument(
        "--allow-path", action="append", default=[], metavar="PATH",
        help="a path that exists somewhere this checker cannot reach (inside a VM "
        "or a container image) and that the orchestrator has verified by listing "
        "it there. Repeatable. An --allow-path that matches no path in the payload "
        "is itself a defect, so a stale exemption cannot linger.",
    )
    parser.add_argument(
        "--allow-token", action="append", default=[], metavar="TOKEN",
        help="an unexpanded token such as '${HOME}' that is meant literally in an "
        "instruction field (pasted verbatim fields are exempt already). "
        "Repeatable. An --allow-token that matches no token in the payload is "
        "itself a defect, so a stale exemption cannot linger.",
    )
    parser.add_argument(
        "--host", choices=("claude",), default=None,
        help="the harness the spawn runs under. claude reads the agent's tool list "
        "from sub-agents/<kind>.md and refuses every path handed to an agent "
        "with no Read.",
    )
    parser.add_argument(
        "--live-dossier", default=None, metavar="FILE",
        help="the run's live dossier; an integration author's DOSSIER excerpt is "
        "compared against its three sections byte for byte.",
    )
    parser.add_argument("--selftest", action="store_true", help="check the checker")
    args = parser.parse_args()

    if args.selftest:
        return selftest()
    if not args.payload:
        parser.error("PAYLOAD_FILE is required unless --selftest")
    if args.host and not args.kind:
        parser.error("--host needs --kind to find the agent file")

    lines = read_lines(args.payload)
    tools = agent_tools(args.kind, args.host) if args.host else None
    present, defects, warnings = lint(
        lines, args.kind, args.worktree, args.allow_path, args.host, tools, args.live_dossier,
        args.allow_token
    )
    defects.extend(sentinel_findings(args.payload))
    return report(args.payload, args.kind, present, defects, warnings)


if __name__ == "__main__":
    sys.exit(main())
