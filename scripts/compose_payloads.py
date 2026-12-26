#!/usr/bin/env python3
"""Compose one Phase 4 spawn payload with every mechanical field filled in.

Why: `/work-on` Phase 4's orchestrator hand-writes every spawn payload —
5-20 KB each, 5+ per wave — and its biggest reasoning spikes (up to 24k
output tokens, `references/payloads/README.md`) are exactly these
compositions, even though most fields are mechanical: copied verbatim from
the dossier's front matter and sections, from the contract files on disk, or
from command-line facts already known before the spawn. Only a few fields
per kind need judgement (a test's fixtures, a review's blast-radius scope,
the concrete assertions a checklist makes). This script fills every
mechanical field itself and leaves every judgement field as an explicit
`@@FILL_<FIELD>@@` placeholder — `check_payload.py` refuses any `@@TOKEN@@`
left in a payload (its check 8), so a payload this script writes can never
ship with an unfilled judgement field silently guessed at.

It reuses `check_payload.py`'s own `FIELDS`/`CONDITIONAL`/`GROUPS` tables (by
importing the module, never copying them) to know which fields a kind takes
and which become required under `MODE`/`LENS`, and `dossier_edit.py`'s own
`section()` / `split_front_matter()` to read the dossier without a bespoke
parser.

# Mechanical vs judgement (see the field-by-field notes beside each `compose_*`
function below for the exact reasoning per field)

Mechanical, always derived, never a placeholder: WORKTREE_DIR, BRANCH, MODE
(default `build`), CONTRACT (+ CONTRACT_HASH), OWNED_PATHS (with a stub-location
aid appended: `member -> path:line`, the member's declaration in a contract
file the package owns), PACKAGE,
CRITERIA, STANDARDS, TICKET_KEY (JIRA_KEY is its old name; `--set JIRA_KEY=` still
works), COMMIT_SUBJECT (with no ticket key, or always under the profile's
`commits.subject: conventional`), DOSSIER (the integration author's excerpt, or
the reviewer's build-log-free copy, generated and written under
`.agent-staging/` by this script — never the live dossier itself),
TEST_COMMAND/HOOKS (from the flags; an implementer MODE=fix gets `run_gates.py`
over the run's gates file — the dossier's newest `GATES:` line, else
`.discovery/analysis/gates-<ID>.txt` — followed by `&& <--test-command>`, the
test subset the orchestrator runs itself, so a fix round never runs a narrower or
stricter list than CI's; only `--set TEST_COMMAND=` replaces it whole; a
`--test-command` is wrapped in `run_tests.py --log <tmp>/run_tests-<ID>-<pkg>.log
-- bash -c '<cmd>'`, so it runs once and the implementer greps the log),
MAX_SINGLE_EDIT, CITATION and NAMING
(fixed process conventions, from the skeletons, overridable with --set),
ROUND (default 1); ARBITRATIONS is always a fill. The layered standards
(skills/standards/packs/README.md) are mechanical too: STANDARDS (the core; a
staged slice for a test author), PACKS and REPO_STANDARDS (only when not
empty) and VOCABULARY from the profile's `glossary` (`none` for the unit test
author when there is no glossary); `--standards-for ROLE`
prints the same layers for a payload this script does not compose.

Judgement, `@@FILL_<FIELD>@@` unless given with --set: PROMISE_CHECKLIST,
TEST_PATHS, TEST_FRAMEWORK, CONVENTIONS, FIXTURES, STYLE_PATHS /
STYLE_SAMPLE, SUPPORT_PATHS / SUPPORT (optional — omitted unless given),
HARNESS, BOUNDARIES, SCOPE, RUN_EVIDENCE, RULES, CONTEXT_DOCS, CRS / FAILURES
(implementer MODE=fix), LENS (reviewer — must be given with --set; there is
no safe default). SHARED_IDIOM / VERIFY_EMBEDDED / DELIVERY_CHANGE / PRIOR_CRS
are optional judgement fields, included only when given with --set. So are
the integration author's FAILURES / CORRECTION (issue #82's corrective-round
pair for a Phase 6 row-1 ruling on a pre-existing test) — included only when
given with --set, same as SHARED_IDIOM / DELIVERY_CHANGE for that kind.
SEAM_FACTS (both test authors, optional) is the rule an existing function the
tests must use enforces and its doc comment never states, one short line each:
`<function> refuses|requires <X> (path:line)`, plus at most one
`EXAMPLE_TEST: <absolute path>` of an existing test to copy the setup from. Never
a body or a code block (check_payload.py refuses one). The orchestrator fills it
only when the contract docs are silent; when they state it, the author finds it
with code_item in contract mode.
CENSUS (both test authors, #392) is the Phase 3 `CENSUS:` rows of a package that
edits existing test files (`<path>:<line> — <change>`, one per line): given with
--set it admits an existing TEST_PATHS file without CORRECTION, and the author
changes only those rows, in place, with Edit.

# Usage

    compose_payloads.py --kind implementer --dossier LIVE_DOSSIER --root X \\
        --host claude --out FILE --package P1 \\
        --contract-paths src/flush.py [--test-command CMD] [--hooks TEXT] \\
        [--set FIELD=VALUE ...] [--plugin-root DIR] [--manifest FILE] [--force]
        [--failures-from LOG] [--excerpt FILE:A-B ... --excerpt-field FIELD]
        [--hook-outputs STEP:GLOB ...] [--no-stub-hints]
    compose_payloads.py --kind implementer --dossier LIVE_DOSSIER --root X --host claude \\
        --crs DOC[,DOC...] --out WAVE_ARGS.json [--assign ID=PKG ...] [--base SHA] \\
        [--group-conflicts] [--package-worktrees] [--test-command CMD] [--hooks TEXT]
    compose_payloads.py --emit-prompt PAYLOAD
    compose_payloads.py --refresh-contract PAYLOAD [PAYLOAD ...] --root X \\
        --contract-paths src/flush.py
    compose_payloads.py --selftest

`--crs DOC[,DOC...]` (implementer) is the Phase 7 fix round in one call: DOC are the
round's kept change-request documents (check_crs.py's `--drop ... --out` form). Each
section's Location paths are matched to the `## Work packages` row that owns them
(a path equal to an owned entry, under an owned directory, or matching an owned
glob), one linted `MODE: fix` payload per owning package is written beside `--out`
(`fix-<ID>-<package>.md`; its CRS is the sections routed to it, byte for byte, under
each document's own title), and `--out` receives the `phase4-wave` args array
(`base` is `--base`, default `git rev-parse HEAD` in X). A section whose Location no
package owns, or two packages own, is printed `UNROUTED: <id> <path> — <why>` and
nothing is written: the orchestrator rules and re-runs with `--assign ID=PKG`
(repeatable; the id as printed — `<document stem>/CR-n` when several documents).
One fix payload per package carries every CR of the round routed to it, from every lens, so a package
is never spawned twice in one round. Each payload also carries `CR_EXCERPTS`: the lines now at each CR's
Location (a few before, a few after, line-numbered, bounded), read from the tree under --root, so the
fix implementer opens the spot instead of searching for it; `CRS` stays the authority.
A Location path may hold `[ ] ( )` (Next.js `app/(app)/[orgSlug]/page.tsx:177`): `footprint_paths.py` reads it as one literal path (#822).
Each fix package's OWNED_PATHS is its row plus every Location path its CRs name (#217; #620: never a
Siblings entry, which is a search note) ; a path two fix packages would both own prints `CONFLICT: ...` and
nothing is written. A CR's `- Tests:` entries (the proving test's file or project directory) are owned too.
`--group-conflicts` turns such a CONFLICT into one package (`GROUPED: P2 into P1 ...`). `--package-worktrees`
gives each fix package its own worktree `<X>-<CODE>` on branch `<branch>-<code>` (the /work-on shape; the wave
args carry that root and branch, so phase4-wave runs the packages concurrently) and merge_packages.py
`--wave-args` merges them back. It does so for two or more packages when no path is owned by two of them and X
holds no uncommitted work they need; otherwise, and for a package whose worktree is not created or cannot be
brought to X's head, the implementer works in X and a `SEQUENTIAL:` line says why. Fix payloads' TEST_COMMAND runs `run_gates.py --affected-since <base>` only;
`{tests}` in `--test-command` becomes the package's `Tests:` paths.
Exit 0 written and every payload linted clean; 1 unrouted, refused or a lint failure.

`--refresh-contract` re-reads the contract files and rewrites the pasted
CONTRACT block and, where the kind has one, CONTRACT_HASH in each named payload
in place — the Phase 3 contract fix after a payload was composed: it prints
`CONTRACT_HASH old -> new` per payload and touches no other byte. It never
composes, so it needs only `--root` and `--contract-paths`.

Where CONTRACT comes from depends on the phase. The Phase 4 kinds (both test
authors, the integration author, an implementer in MODE build) paste the
`--contract-paths` files, which are still stubs. A reviewer's pass and an
implementer in MODE fix run after the merge, when those files hold the
implementation, so their CONTRACT is the dossier's `## Contract` section,
byte for byte (an empty section is refused) and `--contract-paths` is refused
for them: the files are not their authority. `--contract-ref REF` reads the
`--contract-paths` at that commit instead of the working tree (a test author
composed after the merge; default: the dossier's `contract_review` SHA once its
build log has a MERGE line). Both test authors' SUPPORT also gets an elided view
of every existing type the contract reads, and each payload ends in a
`PAYLOAD-END: <label> <hash>` sentinel line. `--no-stub-hints` leaves the
`# stub locations` aid out of OWNED_PATHS.

The composing call also lints what it wrote, with prepare_wave.py's checks (a `--batch` as one wave),
records each hash and prints one line per payload: `ready kind=K sha256=H payload=P`, or
`pending kind=K payload=P fill: A,B` (or `needs: worktree W`, its package worktree not created yet), or `FAIL` and one FIX LIST (section and repair of every defect;
exit 1). A `--batch` line may be followed by indented `FIELD: value` / `FIELD: |` blocks, its --set
values; without `--manifest` the batch rewrites `<batch file>.manifest` and one payload writes `<out>.manifest`. `--log` appends PAYLOAD-LINT.

`--finish MANIFEST --root X` is the one call after fields were edited
in: it applies the lossless repairs (a relative path made absolute, the sentinel moved to the end),
seals, lints and hashes every payload.

`--seal PAYLOAD` ends a hand-written payload of any kind (a document-drafter one,
which this script cannot compose) with its `PAYLOAD-END` line, replacing a stale
one. `--path-prepend DIR` / `--env-script FILE` (implementer, the values the run
passes to run_tests.py) fill COMMIT_ENV, the lines run before `git commit`.

`--hook-outputs STEP:GLOB` (implementer, repeatable) appends an
`EXPECTED_HOOK_OUTPUTS:` sub-list to HOOKS: the paths a named commit-hook step
rewrites on every commit, which the implementer commits through and lists under
TOUCHED_BEYOND as hook output (references/payloads/implementer.md).

`--emit-prompt PAYLOAD` prints the spawn prompt for a linted final under Claude
Code: the file's bytes, then a `PAYLOAD_SHA256:` line carrying their hash (the
one prepare_wave.py records). Paste it as the spawn prompt, a one-line task
statement above it if you like; scripts/hooks/spawn_guard.py accepts it.

Every write re-reads the payload and compares each pasted verbatim block
(CONTRACT, CRITERIA, the `--excerpt-field` field) with the text meant to be
pasted; a mismatch, or a verbatim block that is empty, is refused and the file
removed. `--excerpt` lines that are all blank are refused for the same reason.

`--failures-from LOG` fills FAILURES (implementer `--set MODE=fix`, or the
integration author) with run_tests.py's digest of LOG — totals, capped failing
tests with their detail lines, every line cut — instead of a hand-pasted log.
`--excerpt FILE:A-B` (repeatable; FILE relative to --root, or absolute under it, which is
normalised to relative; an absolute path outside --root is refused) pastes
those 1-based inclusive lines, at most 200 in all, into the field named by
`--excerpt-field FIELD` (SUPPORT, CONVENTIONS, ...), each under a `# FILE:A-B`
line; the field must not also be given with `--set`.

A field value of more than one line is always written as a `NAME: |` block, and
a field given with `--set` that the kind's order does not list is appended, not
dropped. Before this, a multi-line `--test-command` or `--set CRITERIA=...` was
written with its second line at column 0 (a bare TEST_COMMAND, a CRITERIA the
orchestrator then repaired by pasting a second block), and `--set` of a field
outside the order vanished. A dossier holding two `## Acceptance criteria`
headings is refused rather than read at the first.

Exit codes: 0 written; 1 refused (missing section, package row, or contract
file); 2 unusable input (bad arguments, unreadable files).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
import shutil
import tempfile
import textwrap

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))


if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)  # driver_common is a sibling script


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS_DIR, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module  # a module with @dataclass classes needs to be findable while it loads
    spec.loader.exec_module(module)
    return module


cp = _load("check_payload")   # FIELDS, CONDITIONAL, GROUPS — the field tables
de = _load("dossier_edit")    # section(), split_front_matter(), KEY_RE, Refused
cc = _load("check_crs")      # sections(), fields(): the change-request document reader
pw = _load("prepare_wave")   # lint_row, wave_findings, record_hashes: the wave lint, run by the composing call
ss = _load("stage_surface")  # the import reader and signature extractor shared with check_payload.py (#857)
dc = _load("driver_common")   # parse_package_rows(): the one work-packages table parser (#589)
pwh = _load("payload_hash")   # the one CONTRACT_HASH recipe, shared with verify_return.py
sdg = _load("support_digest")  # SUPPORT_DIGEST: signatures + doc comments of the readable support code
rp = _load("repo_profile")    # the repository profile: commits.subject
fpp = _load("footprint_paths")  # footprints(): the one `path:line` reader; `[ ] ( )` are literal path characters (#822)

MARKER = "# compose_payloads.py: generated payload — re-run with --force to overwrite by hand"


class Refusal(Exception):
    """A missing section, package row or contract file. Exit 1."""


# ---------------------------------------------------------------------------
# Dossier reading — all of it goes through dossier_edit.py, never a bespoke
# read of the whole file into a fresh parser.
# ---------------------------------------------------------------------------

def read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError as err:
        print("compose_payloads: cannot read %s: %s" % (path, err), file=sys.stderr)
        raise SystemExit(2)


def front_matter(text: str) -> dict[str, str]:
    """Scalar front-matter fields (id, ticket, branch, worktree, ...). List
    fields (adrs, anchors, blocked_by) are skipped — nothing here needs them."""
    try:
        fm_lines, _body = de.split_front_matter(text)
    except de.Refused as err:
        raise Refusal(str(err))
    out: dict[str, str] = {}
    for line in fm_lines:
        m = de.KEY_RE.match(line)
        if not m:
            continue
        value = m.group("rest").split(" #", 1)[0].strip()
        if value == "":
            continue  # a list field's own line is blank; its items follow indented
        out[m.group("key")] = value
    return out


def strip_line_numbers(numbered: str) -> str:
    """dossier_edit.section() prefixes every line `N\\t...` for a human
    reader; undo that for programmatic use."""
    return "\n".join(line.partition("\t")[2] for line in numbered.splitlines())


def section_body(text: str, heading: str, drop_heading: bool = True) -> str:
    """One section's text via dossier_edit.section(), heading and line
    numbers stripped, blank edges trimmed."""
    try:
        numbered = de.section(text, heading)
    except de.Refused as err:
        raise Refusal(str(err))
    want = heading.lstrip("#").strip().strip("`").lower()
    count = sum(1 for _i, _lv, title in de.headings(text.split("\n")) if title.strip("`").lower() == want)
    if count > 1:
        # de.section() would quietly use the first; a second copy of a section
        # (a restated Acceptance criteria) is how a block lands in a payload twice.
        raise Refusal("the dossier has %d `%s` headings; keep one" % (count, heading))
    lines = strip_line_numbers(numbered).splitlines()
    if drop_heading and lines:
        lines = lines[1:]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def excerpt(text: str, headings: tuple[str, ...]) -> str:
    """Two or three whole sections, headings included, verbatim and
    concatenated — the shape the integration author's DOSSIER excerpt and
    the reviewer's build-log-free plan copy both are."""
    parts = []
    for heading in headings:
        parts.append(section_body(text, heading, drop_heading=False))
    return "\n\n".join(parts) + "\n"


def dossier_minus_build_log(text: str) -> str:
    """The whole dossier, `## Build log` excised — the reviewer's `LENS: plan`
    DOSSIER copy (references/payloads/reviewer.md: "a copy without
    `## Build log`", because a Read with no limit returns the whole file)."""
    match = re.search(r"^## Build log\s*$", text, re.MULTILINE)
    return text if not match else text[: match.start()].rstrip("\n") + "\n"


def dossier_for_review(text: str) -> str:
    """The dossier a reviewer of the merged code reads for what the change is for: no `## Build log`, and no
    `## Contract` body, because the payload hands the contract over as `CONTRACT` and a second copy is read twice
    (the contract is three quarters of a typical dossier)."""
    text = dossier_minus_build_log(text)
    match = re.search(r"^## Contract[ \t]*$", text, re.MULTILINE)
    if not match:
        return text
    after = re.search(r"^## ", text[match.end():], re.MULTILINE)
    rest = text[match.end() + after.start():] if after else ""
    return text[: match.end()] + "\n\nThe contract is the `CONTRACT` field of your payload.\n\n" + rest


def work_packages(text: str) -> list[list[str]]:
    """Each `## Work packages` row as [package label, owned cell, depends cell], the columns found by
    header name (#589: `| package | ID | depends on | Owned |` reads like the canonical table)."""
    return [r["cells"] for r in dc.parse_package_rows(section_body(text, "## Work packages", drop_heading=True))]


def find_package_row(text: str, package: str) -> list[str]:
    for cells in work_packages(text):
        name = cells[0]
        if name == package or name.split()[0] == package:
            return cells
    raise Refusal(
        "no `## Work packages` row matches --package %r (rows: %s)"
        % (package, ", ".join(c[0] for c in work_packages(text)) or "none")
    )


# ---------------------------------------------------------------------------
# The contract: verbatim bytes, always pasted (README's `CONTRACT` rule: the
# same bytes reach every author of a fan-out, and the pasted form is the one
# every host and every kind can carry) — never a path, so CONTRACT_HASH
# always stamps exactly what the field carries.
# ---------------------------------------------------------------------------

def git_out(root: str, *argv: str) -> tuple[int, str]:
    proc = subprocess.run(["git", "-C", root, *argv], capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout


def check_ref(root: str, ref: str) -> None:
    rc, _ = git_out(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    if rc != 0:
        raise Refusal("--contract-ref %s is not a commit in %s" % (ref, root))


def contract_bytes(paths: list[str], root: str, ref: str | None = None) -> str:
    """The contract files' bytes. With `ref` (#404) each path is read at that
    commit, never from the working tree: after the implementer merge the files
    hold bodies, and the commit is the only place the stubs still are. A path
    absent at `ref` refuses by name."""
    if not paths:
        raise Refusal("CONTRACT is required and --contract-paths was not given")
    if ref:
        check_ref(root, ref)
    texts = []
    absent = []
    for raw in paths:
        path = raw if os.path.isabs(raw) else os.path.join(root, raw)
        if ref:
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            rc, body = git_out(root, "show", "%s:%s" % (ref, rel))
            if rc != 0:
                absent.append(rel)
                continue
            import restore_contract_docs   # a later round: the stub with the comments as the contract has them now
            body = restore_contract_docs.view(root, rel, body)
            texts.append(pwh.contract_file_text(path, raw, root, body))
            continue
        if not os.path.isfile(path):
            raise Refusal("contract file not found: %s" % path)
        texts.append(pwh.contract_file_text(path, raw, root, read_text(path)))
    if absent:
        raise Refusal("contract path(s) not present at --contract-ref %s: %s" % (ref, ", ".join(absent)))
    return "\n\n".join(texts)


MERGE_LINE = re.compile(r"\bMERGE\b")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


def contract_ref_for(args: argparse.Namespace, dossier_text: str, fm: dict[str, str]) -> str | None:
    """The commit --contract-paths are read at: --contract-ref when given, else
    the dossier's `contract_review:` SHA once a MERGE line is in its build log
    (the contract files hold implementation bodies from then on), else None (the
    working tree, the stubs as written)."""
    explicit = getattr(args, "contract_ref", None)
    if explicit:
        return explicit
    sha = fm.get("contract_review", "").strip()
    if not SHA_RE.match(sha):
        return None
    try:
        log = section_body(dossier_text, "## Build log")
    except Refusal:
        return None
    return sha if any(MERGE_LINE.search(l) for l in log.splitlines()) else None


# CONTRACT_HASH is payload_hash.py's canonical block recipe — the same helper
# verify_return.py re-derives, so the stamp and the check cannot drift apart.
# PAYLOAD_SHA256 stays a raw sha256 (pwh.raw_sha256): it proves the payload
# file's bytes, which must never be canonicalised.
contract_hash = pwh.contract_hash

# The read guard's whole-read limit (shared/read-guard.ts): a payload bigger
# than this cannot be read whole to be pasted, so its large fields travel as
# staged paths instead (stage_oversized, below).
READ_GUARD_BYTES = 20_000
STAGE_MARGIN = 512
STAGE_NOTE = "staged — read it whole, in parts with offset and limit if Read refuses the whole file"
STAGEABLE_FIELDS = {
    "CONTRACT", "CRITERIA", "CRS", "FAILURES", "RUN_EVIDENCE", "HARNESS",
    "STYLE_SAMPLE", "SUPPORT", "SCOPE", "RULES", "ARBITRATIONS", "PRIOR_CRS",
    "PROMISE_CHECKLIST", "CONVENTIONS", "FIXTURES", "CONTEXT_DOCS", "CORRECTION",
    "CR_EXCERPTS", "CHECKLIST_RULES",
}
# --stage-blocks leaves a block this small in the payload: a path costs about as much to paste.
STAGE_MIN_BYTES = 600
# TEST_PATHS and its siblings are written absolute under --root: a relative
# entry resolves against the composer's cwd here and the subagent's cwd there.
ABS_LIST_FIELDS = ("TEST_PATHS", "SUPPORT_PATHS", "STYLE_PATHS")


def contract_subsection(dossier_text: str, heading: str) -> str:
    """One `### <heading>` subsection of `## Contract`, heading included,
    verbatim — the non-code contract surface (a Terraform table, a state
    machine) that no stub file can carry."""
    body = section_body(dossier_text, "### " + heading, drop_heading=False)
    if not body.strip():
        raise Refusal("the dossier's `## Contract` has no `### %s` subsection "
                      "(--contract-extra)" % heading)
    return body


def contract_text_for(ctx: dict) -> str:
    """CONTRACT for a stub-file spawn: the contract files' bytes plus every
    `--contract-extra` subsection of the dossier's `## Contract`, so the
    non-code sections reach the authors that own them (#163). CONTRACT_HASH
    covers the combined text, so it stays identical across every author given
    the same files and extras."""
    args, root = ctx["args"], ctx["root"]
    # #209: a test author re-spawned after the merge takes CONTRACT from the
    # dossier alone, since the contract files then hold implementation bodies
    # (phase-6.md row 1, phase-7.md test CRs). --contract-extra without
    # --contract-paths is that route; CONTRACT_HASH covers the subsections.
    if not args.contract_paths and args.contract_extra and args.kind in ("unit-test-author", "integration-test-author"):
        return "\n\n".join(contract_subsection(ctx["dossier_text"], h) for h in args.contract_extra)
    ctx["contract_ref"] = contract_ref_for(args, ctx["dossier_text"], ctx["fm"])
    text = contract_bytes(args.contract_paths, root, ctx["contract_ref"])
    for heading in args.contract_extra:
        text = text + "\n\n" + contract_subsection(ctx["dossier_text"], heading)
    return text


def absolute_value(name: str, value: str, base: str) -> str:
    """VALUE, an inline path list of field NAME, with each relative entry joined under BASE: a
    TEST_PATHS sibling always (#170), any other path field only when the path exists there, so there
    is one possible meaning. The value unchanged when there is nothing to join."""
    tokens = [t.strip() for t in value.split(",")]
    fixed = []
    for token in tokens:
        if token and not token.startswith(("/", "$", "`")) and " " not in token and "://" not in token \
                and token.lower() not in ("none", "n/a", "-"):
            joined = os.path.normpath(os.path.join(base, token))
            if name in ABS_LIST_FIELDS or os.path.exists(joined):
                token = keep_slash(token, joined)
        fixed.append(token)
    return value if fixed == tokens else ", ".join(fixed)


def absolutise_path_fields(fields: list[Field], root: str) -> None:
    """The inline path fields the composer did not already make absolute (CONTEXT_DOCS, RULES, ...):
    the lint refuses them relative."""
    base = next((f.value.strip() for f in fields if f.name == "WORKTREE_DIR"), root)
    for field in fields:
        if field.name not in cp.PATH_VALUED_FIELDS or field.name in ABS_LIST_FIELDS + ("WORKTREE_DIR",) \
                or field.block or "\n" in field.value or "#" in field.value or is_placeholder(field.value):
            continue
        field.value = absolute_value(field.name, field.value, base)


def keep_slash(raw: str, resolved: str) -> str:
    """#419: a TEST_PATHS entry ending in `/` names an owned directory; normpath
    drops the slash, so the author would write one file at that path instead."""
    return resolved + "/" if raw.endswith("/") and not resolved.endswith("/") else resolved


def absolutise_list_field(field: Field, root: str) -> None:
    """TEST_PATHS and its siblings leave absolute: each comma-or-line entry
    that is relative is joined under --root (#170), so check_payload.py and
    prepare_wave.py admit the payload and the manifest unchanged. Comment
    lines and template tokens pass through untouched."""
    if is_placeholder(field.value):
        return
    out_lines = []
    for line in field.value.split("\n"):
        tokens = line.split(",")
        rebuilt = ",".join(
            token if (not token.strip()
                      or token.strip().startswith(("#", "@@"))
                      or os.path.isabs(token.strip()))
            else keep_slash(token.strip(), os.path.normpath(os.path.join(root, token.strip())))
            for token in tokens)
        out_lines.append(rebuilt)
    field.value = "\n".join(out_lines)


def stage_oversized(fields: list, out_path: str, root: str, always: bool = False) -> None:
    """Fields that push the payload past the read guard's whole-read limit
    travel as staged paths (#146): the largest block field is written under
    .agent-staging/contract-support/ and the field names that absolute path
    with a read-it-whole note, again and again until the payload fits; the
    small fields stay pasted. CONTRACT's staged file holds the contract text
    itself, and verify_return.py resolves the staged form, so CONTRACT_HASH
    still verifies. With `always` (--stage-blocks) every stageable block of
    STAGE_MIN_BYTES or more is staged, whatever the size of the payload: a spawn
    that is not sent through a workflow carries the payload in its prompt, and
    the orchestrator types that prompt."""
    def rendered() -> str:
        return MARKER + "\n" + "".join(render_field(f) for f in fields)

    if not always and len(rendered().encode("utf-8")) <= READ_GUARD_BYTES - STAGE_MARGIN:
        return
    staging = os.path.join(os.path.abspath(root), ".agent-staging", "contract-support")
    os.makedirs(staging, exist_ok=True)
    stem = re.sub(r"[^\w.-]+", "_", os.path.basename(out_path))
    staged = []
    while always or len(rendered().encode("utf-8")) > READ_GUARD_BYTES - STAGE_MARGIN:
        candidates = [f for f in fields
                      if f.name in STAGEABLE_FIELDS and f.block and not is_placeholder(f.value)
                      and (not always or len(f.value.encode("utf-8")) >= STAGE_MIN_BYTES)]
        if not candidates:
            break
        biggest = max(candidates, key=lambda f: len(f.value.encode("utf-8")))
        path = os.path.join(staging, "%s-%s.md" % (stem, biggest.name.lower()))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(biggest.value)
        with open(path, encoding="utf-8") as fh:
            if fh.read() != biggest.value:
                raise Refusal("staged %s does not carry its bytes; nothing was written" % path)
        biggest.value = "%s (%s)" % (path, STAGE_NOTE)
        biggest.block = False
        staged.append("%s -> %s" % (biggest.name, path))
    if staged:
        print("staged %s: " % ("by --stage-blocks" if always else "over the read guard's whole-read limit") + "; ".join(staged))


def dossier_contract(dossier_text: str, args: argparse.Namespace, who: str) -> str:
    """CONTRACT for a spawn that runs after the merge (a reviewer's pass, an
    implementer in MODE fix): the dossier's `## Contract` section, verbatim. The
    contract files then hold the implementation, which is not what the field is
    the authority on, so naming them is refused rather than quietly ignored."""
    if args.contract_paths:
        raise Refusal(
            "%s takes CONTRACT from the dossier's `## Contract`, not from files: after the "
            "merge the contract files hold the implementation. Drop --contract-paths" % who
        )
    if args.contract_extra:
        raise Refusal(
            "%s pastes the whole `## Contract` section, so --contract-extra subsections "
            "are already in it" % who
        )
    text = section_body(dossier_text, "## Contract")
    if not text.strip():
        raise Refusal("the dossier's `## Contract` section is empty; %s needs it as CONTRACT" % who)
    return text


# A member name a contract signature declares: an identifier immediately
# before `(`. The contract holds signatures and doc comments only (no
# bodies — references/formats/dossier.md, "## Contract"), so almost every
# such identifier in it names something callable; the stoplist removes the
# handful of language keywords that also precede `(`.
MEMBER_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
KEYWORDS = {
    "if", "for", "while", "switch", "catch", "return", "match", "fn", "def",
    "function", "class", "struct", "impl", "pub", "void", "new", "print",
    "raise", "throw", "assert", "with", "except", "async", "await", "lambda",
    "yield", "self", "this", "super", "static", "public", "private",
    "protected", "override", "virtual", "abstract", "interface", "enum",
    "trait", "use", "import", "from", "as", "let", "var", "const", "type",
    "typeof", "instanceof", "in", "is", "and", "or", "not", "true", "false",
    "null", "none", "nil", "case", "default", "do", "else", "elif", "finally",
    "try",
}
COMMENT_PREFIX = ("#", "//", "*", "///", "'''", '"""')


def contract_members(contract_text: str) -> list[str]:
    names: list[str] = []
    for line in contract_text.splitlines():
        stripped = line.strip()
        if stripped.startswith(COMMENT_PREFIX):
            continue
        for m in MEMBER_RE.finditer(line):
            name = m.group(1)
            if name.lower() in KEYWORDS or name in names:
                continue
            names.append(name)
    return names


# Files whose text is prose or data: a member name there is a mention, never a
# declaration (the recorded hint pointed an implementer into a docs file).
NON_CODE_SUFFIXES = (".md", ".rst", ".txt", ".sql", ".json", ".yaml", ".yml", ".toml", ".csv")
DECLARATION_KEYWORDS = r"(?:fn|def|function|struct|enum|trait|impl|class|interface|type)"


def declaration_pattern(name: str) -> re.Pattern:
    """`fn name`, `def name`, `class name`, ... — a declaration, not a call
    site. A Go `func (r *T) name` carries its receiver between the two."""
    return re.compile(
        r"\b(?:%s\s+|func\s+(?:\([^)]*\)\s*)?)%s\b" % (DECLARATION_KEYWORDS, re.escape(name))
    )


def stub_locations(members: list[str], owned_paths: list[str], contract_paths: list[str], root: str) -> list[str]:
    """`member -> path:line` for every contract member declared in a contract
    file this package owns — the TARGETS-style aid so the implementer does not
    spend steps orienting. Silent (no line) for an owned path that is not a
    contract file (docs, SQL), a non-code file, a file not yet materialised, and
    a member with no declaration there: a call site is never a stub."""
    def absolute(rel: str) -> str:
        return os.path.normpath(rel if os.path.isabs(rel) else os.path.join(root, rel))

    owned = [absolute(p) for p in owned_paths]
    out: list[str] = []
    for rel in contract_paths:
        path = absolute(rel)
        if path.lower().endswith(NON_CODE_SUFFIXES) or not os.path.isfile(path):
            continue
        if not any(path == o or path.startswith(o.rstrip("/") + "/") for o in owned):
            continue
        lines = read_text(path).splitlines()
        for name in members:
            pattern = declaration_pattern(name)
            for number, line in enumerate(lines, 1):
                if pattern.search(line):
                    out.append("%s -> %s:%d" % (name, rel, number))
                    break
    return out


# ---------------------------------------------------------------------------
# Placeholders and rendering
# ---------------------------------------------------------------------------

def placeholder(field: str, hint: str) -> str:
    """`@@FILL_<FIELD>@@ <hint>` — the token half matches check_payload.py's
    TEMPLATE_TOKEN (`@@[A-Za-z_][A-Za-z0-9_-]*@@`, no whitespace inside) so
    an unfilled judgement field is refused (its check 8), not merely noted;
    the trailing hint is free text the lint does not need to parse."""
    return "@@FILL_%s@@ %s" % (field, hint)


def is_placeholder(value: str) -> bool:
    return "@@FILL_" in value


class Field:
    __slots__ = ("name", "value", "block")

    def __init__(self, name: str, value: str, block: bool = False):
        self.name = name
        self.value = value
        self.block = block


def render_field(field: Field) -> str:
    # A value with a newline is always a block: written as `NAME: value` its
    # second line would sit at column 0, where check_payload.py reads it as a
    # stray field line (a bare TEST_COMMAND, a CRITERIA written twice by hand
    # to repair it). Whatever the caller said, such a value is a `NAME: |` block.
    if field.block or "\n" in field.value.strip("\n"):
        lines = field.value.split("\n") if field.value.strip() else [""]
        while len(lines) > 1 and not lines[-1].strip():
            lines.pop()
        body = "\n".join(("  " + l if l.strip() else "") for l in lines)
        return "%s: |\n%s\n" % (field.name, body)
    return "%s: %s\n" % (field.name, field.value)


# ---------------------------------------------------------------------------
# Per-kind composition. Each function returns the ordered field list, the
# root context is a dict of the parsed dossier plus the CLI's flags.
# ---------------------------------------------------------------------------

MAX_SINGLE_EDIT_DEFAULT = (
    "350 lines — the cap for one Write or Edit; a larger deliverable is "
    "named as a split at spawn, never improvised"
)
CITATION_DEFAULT = (
    "// promise: <member>/<category>\n"
    "One comment per test, the line above the test, in exactly this shape — "
    "`promise: <checklist id>/<category>`. One citation vocabulary per "
    "build; authors inventing their own shape diverge per file."
)
NAMING_DEFAULT = (
    "Subject_StateUnderTest_ExpectedBehavior — Subject is the public member "
    "under test, e.g. Flush_EmptyQueue_ReturnsZero"
)


def apply_overrides(fields: dict[str, Field], sets: dict[str, str], blocks: set[str]) -> None:
    for name, value in sets.items():
        fields[name] = Field(name, value, block=name in blocks)


def ordered(fields: dict[str, Field], order: list[str]) -> list[Field]:
    """The kind's fields in its fixed order. A field that is not in `order` —
    given with --set, --excerpt-field or --failures-from for a kind or MODE whose
    order does not list it — is appended, never dropped: the old comprehension
    silently lost it, and the orchestrator then pasted it in by hand beside the
    composed one (the duplicate block)."""
    return [fields[n] for n in order if n in fields] + [f for n, f in fields.items() if n not in order]


def hook_outputs_block(specs: list[str]) -> str:
    """The `EXPECTED_HOOK_OUTPUTS:` sub-list of HOOKS, one `<step>: <glob>` line
    per `--hook-outputs STEP:GLOB`. The globs are relative to the worktree: an
    absolute one, or one that climbs out with `..`, can only mean a mistake."""
    lines = ["EXPECTED_HOOK_OUTPUTS:"]
    for spec in specs:
        step, sep, glob = (part.strip() for part in spec.partition(":"))
        if not sep or not step or not glob:
            raise Refusal("--hook-outputs expects STEP:GLOB (hook step name, then a path glob), got %r" % spec)
        if glob.startswith("/") or ".." in glob.split("/"):
            raise Refusal("--hook-outputs glob %r must be relative to the worktree, with no `..`" % glob)
        lines.append("  %s: %s" % (step, glob))
    return "\n".join(lines)


def gates_test_command(root: str, dossier_text: str, dossier_id: str, since: str = "",
                       run_root: str = "", kinds: str = "compile,lint", path_prepend: list[str] | None = None,
                       env_script: str = "") -> str | None:
    """MODE fix, no --test-command: the run's gates file as one command that runs the
    implementer's share only: compile, lint and the tests of its own paths
    (`run_gates.py FILE --root X --round --round-kinds compile,lint --affected-since REV`).
    The full list is CI's. The file is driver_common.dossier_gates_file's (the newest `GATES:`
    line); None (the placeholder stays) when that names none or the file is not on disk."""
    path = dc.dossier_gates_file(dossier_text, dossier_id, [root])
    if path is None:
        return None
    cmd = "python3 %s %s --root %s" % (
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_gates.py"), path, run_root or root)
    # An implementer runs compile, lint and the gates its own changed paths touch (its package's tests);
    # the round check and the full list are the orchestrator's and CI's (run_gates.py, "The round check").
    cmd += " --round --round-kinds " + kinds
    # The run's toolchain reaches the gates as it reaches run_tests.py: without it a gate such as the
    # typecheck exits 127 in the implementer's shell and the round is run again.
    for d in path_prepend or []:
        cmd += " --path-prepend %s" % shlex.quote(d)
    if env_script:
        cmd += " --env-script %s" % shlex.quote(env_script)
    return cmd + " --affected-since %s" % since if since else cmd


def round_since(args: argparse.Namespace) -> str:
    """The commit a fix implementer's own changes start at: its package worktree's HEAD when the payload is
    composed (the wave forks or fast-forwards it to X's head first), else --base. An older --base, such as the
    build's baseline, makes every path changed since then count as the package's, and the implementer runs the
    gates of packages it does not own (W-143: six fix implementers each ran the geometry suite)."""
    pkg = getattr(args, "pkg_root", None) or ""
    if pkg:
        rc, out = git_out(pkg, "rev-parse", "HEAD")
        if rc == 0 and out.strip():
            return out.strip()
    return getattr(args, "base", None) or ""


def self_check_command(root: str, base: str = "") -> str:
    """SELF_CHECK: the command an implementer runs before it reports, the measured facts on the lines
    its branch wrote (`fact_gate.py --self`). The same measurement meets its return
    (`verify_return.py --facts`). BASE is given in MODE fix, where the branch is older than the round;
    without it the script measures from the commit the branch started at."""
    cmd = "python3 %s --self --root %s" % (
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "fact_gate.py"), shlex.quote(root))
    return cmd + " --base %s" % base if base else cmd


def logged_test_command(cmd: str, dossier_id: str, tag: str) -> str:
    """An implementer's --test-command, run once through run_tests.py: the full
    output goes to a log the implementer greps, and only a digest (counts and
    the failing tests) reaches its context. Recorded runs re-ran the same suite
    with no edit between in a quarter of the implementers' test calls, only to
    read the output through another `tail` or `grep`. A command that already
    goes through run_tests.py or run_gates.py stays as it is."""
    if re.search(r"\brun_(tests|gates)\.py\b", cmd):
        return cmd
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", "%s-%s" % (dossier_id or "run", tag)).strip("-").lower()
    log = os.path.join(tempfile.gettempdir(), "run_tests-%s.log" % slug)
    return "python3 %s --log %s -- bash -c %s" % (
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_tests.py"), log, shlex.quote(cmd))


REPO_CONFIG_DIR = ".agent-pipeline"
TEST_FORMS_FILE = "test-forms.txt"
CI_ENV_FILE = "ci-environment.txt"
CI_ENV_KEYS = ("services", "skip", "guard")


def repo_config_lines(root: str, name: str) -> list[str] | None:
    """The target repository's own `.agent-pipeline/<name>`: its non-blank,
    non-`#` lines, stripped; None when the file is not there."""
    path = os.path.join(root, REPO_CONFIG_DIR, name)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return [ln.strip() for ln in fh if ln.strip() and not ln.strip().startswith("#")]


def test_form_rules(root: str) -> str:
    """TEST_FORM_RULES (#301): the repository's refused test-code forms, one
    `refused form -> use instead` line each, read from
    `.agent-pipeline/test-forms.txt` and pasted as written. A repository with no
    such file (or an empty one) gets the explicit `none declared` sentence, never
    an omitted field, so the author can tell "no rule" from "nobody looked"."""
    lines = repo_config_lines(root, TEST_FORMS_FILE)
    if not lines:
        return ("none declared (no %s/%s in the repository)" % (REPO_CONFIG_DIR, TEST_FORMS_FILE))
    for ln in lines:
        if "->" not in ln or not ln.split("->", 1)[0].strip() or not ln.split("->", 1)[1].strip():
            raise Refusal("%s/%s: line %r is not `refused form -> use instead`"
                          % (REPO_CONFIG_DIR, TEST_FORMS_FILE, ln))
    return "\n".join(lines)


# PROPERTY_LIBRARY: the property-testing libraries a blind author may use, by
# the manifest that declares them. The author cannot add a dependency, so only
# a library the repository already declares is ever named.
PROPERTY_LIBRARIES: tuple[tuple[str, tuple[str, ...], re.Pattern], ...] = (
    ("hypothesis", ("pyproject.toml", "setup.cfg", "setup.py", "Pipfile", "requirements*.txt"),
     re.compile(r"""(^|["'\s,\[])hypothesis\b""", re.M)),
    ("fast-check", ("package.json",), re.compile(r'"(@fast-check/[\w-]+|fast-check)"\s*:')),
    ("proptest", ("Cargo.toml",), re.compile(r"^\s*proptest\s*=", re.M)),
    ("quickcheck", ("Cargo.toml",), re.compile(r"^\s*quickcheck\s*=", re.M)),
    ("FsCheck", ("*.csproj", "*.fsproj", "Directory.Packages.props"), re.compile(r'Include="FsCheck[\w.]*"')),
    ("CsCheck", ("*.csproj", "Directory.Packages.props"), re.compile(r'Include="CsCheck"')),
    ("jqwik", ("pom.xml", "build.gradle", "build.gradle.kts"), re.compile(r"\bjqwik\b")),
    ("kotest-property", ("build.gradle.kts", "build.gradle", "pom.xml"), re.compile(r"kotest-property")),
    ("rapid", ("go.mod",), re.compile(r"pgregory\.net/rapid\b")),
)
PROPERTY_SCAN_SKIP = {".git", "node_modules", "target", "bin", "obj", ".venv", "venv",
                      "dist", "build", ".agent-staging", ".discovery", "vendor"}


def manifest_matches(root: str, specs, max_depth: int = 3) -> dict[str, str]:
    """The one manifest scan (PROPERTY_LIBRARY and the technology packs): for each
    `(name, basename globs, regex)` in `specs`, the first manifest at the root or up to
    `max_depth` directories down whose text matches, as {name: manifest path relative to root}."""
    found: dict[str, str] = {}
    root = os.path.abspath(root)
    for here, dirs, files in os.walk(root):
        depth = here[len(root):].count(os.sep)
        dirs[:] = sorted(d for d in dirs if d not in PROPERTY_SCAN_SKIP and depth < max_depth)
        for name, patterns, rx in specs:
            if name in found:
                continue
            for f in sorted(files):
                if not any(fnmatch.fnmatch(f, p) for p in patterns):
                    continue
                try:
                    with open(os.path.join(here, f), encoding="utf-8", errors="replace") as fh:
                        text = fh.read(400_000)
                except OSError:
                    continue
                if rx.search(text):
                    found[name] = os.path.relpath(os.path.join(here, f), root)
                    break
    return found


def property_library(root: str, max_depth: int = 3) -> str:
    """PROPERTY_LIBRARY: every property-testing library the repository's own
    manifests declare (root and up to `max_depth` directories down), with the
    manifest that declares it — or the explicit `none declared` sentence, so
    the author can tell "no library" from "nobody looked" and writes example
    tests only."""
    found = manifest_matches(root, PROPERTY_LIBRARIES, max_depth)
    if not found:
        return ("none declared (no property-testing library in the repository's "
                "manifests): write example tests only, and never add a dependency")
    return "; ".join("%s (declared in %s)" % (n, p) for n, p in found.items())


# ---------------------------------------------------------------------------
# Layered standards (skills/standards/packs/README.md). Layer 1 is the plugin core
# (STANDARDS), layer 2 the technology packs a repository's manifests and the change's
# scope select (PACKS), layer 3 the repository's own files from the profile's
# `standards` (REPO_STANDARDS). The profile is read through repo_profile.load, never
# looked up here. With no profile and no pack that applies, a payload carries only
# STANDARDS, as before.
# ---------------------------------------------------------------------------

rp = _load("repo_profile")
PACK_ROLES = ("implementer", "unit-test-author", "integration-test-author", "plan", "reviewer")
TEST_AUTHOR_ROLES = ("unit-test-author", "integration-test-author")
PRECEDENCE_LINE = ("Precedence, highest first: ARBITRATIONS > CONTEXT_DOCS (the repository's ADRs) > "
                   "REPO_STANDARDS and REPO_KNOWLEDGE > PACKS > STANDARDS (the plugin core) > RULES. A repository rule may "
                   "tighten a core security or isolation rule; it loosens one only through an ADR or an "
                   "arbitration. Set a pack rule aside for a repository rule in one line: "
                   "`PACK-SET-ASIDE: <pack> <rule id> — <repo file>: <why>`.")


def _fm_items(raw: str) -> list[str]:
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        return [x.strip().strip("\"'") for x in raw[1:-1].split(",") if x.strip()]
    return [raw] if raw else []


def _join_flow_lists(head: str) -> str:
    """Front matter as a formatter such as Prettier writes it: a `[a, b]` list that does not
    fit on its line is broken over several lines (`key:` then `  [`, one item per line, `  ]`).
    Joins each such list back onto its key's line, so the line parser reads both shapes."""
    out: list[str] = []
    buf: list[str] | None = None
    for line in head.splitlines():
        s = line.strip()
        if buf is not None:
            buf.append(s)
            if s.startswith("]"):
                out[-1] = out[-1].rstrip() + " " + " ".join(buf).replace("[ ", "[").replace(", ]", "]").replace(",]", "]")
                buf = None
            continue
        if s.startswith("[") and not s.endswith("]") and out and re.match(r"^[a-z]+:\s*$", out[-1]):
            buf = [s]
            continue
        if s.startswith("[") and s.endswith("]") and out and re.match(r"^[a-z]+:\s*$", out[-1]):
            out[-1] = out[-1].rstrip() + " " + s
            continue
        out.append(line)
    return "\n".join(out)


def parse_pack(text: str, name: str) -> dict:
    """A pack file's front matter (pack, summary, detect, diff, roles) and its body.
    Refuses a pack whose front matter does not follow skills/standards/packs/README.md."""
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        raise Refusal("pack %s: no front matter" % name)
    head, body = text[4:].split("\n---\n", 1)
    head = _join_flow_lists(head)
    meta: dict[str, object] = {}
    key = None
    for line in head.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and key in ("detect", "diff", "roles"):
            value = item.group(1).strip()
            if key != "detect" and len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            meta[key].append(value)  # type: ignore[union-attr]
            continue
        kv = re.match(r"^([a-z]+):\s*(.*)$", line)
        if not kv:
            raise Refusal("pack %s: front-matter line %r is not `key: value`" % (name, line))
        key, value = kv.group(1), kv.group(2)
        meta[key] = _fm_items(value) if key in ("detect", "diff", "roles") else value.strip()
    if meta.get("pack") != name:
        raise Refusal("pack %s: `pack:` is %r, not the file name" % (name, meta.get("pack")))
    detect = []
    for spec in meta.get("detect", []):  # type: ignore[union-attr]
        if " :: " not in spec:
            raise Refusal("pack %s: detect line %r is not `<manifest glob> :: <regex>`" % (name, spec))
        glob, rx = spec.split(" :: ", 1)
        try:
            detect.append((name, tuple(g.strip() for g in glob.split(",")), re.compile(rx.strip(), re.M)))
        except re.error as err:
            raise Refusal("pack %s: detect regex %r: %s" % (name, rx, err))
    roles = list(meta.get("roles", []))  # type: ignore[arg-type]
    bad = [r for r in roles if r.split(":", 1)[0] not in PACK_ROLES]
    if not roles or bad:
        raise Refusal("pack %s: roles %s; a role is one of %s or reviewer:<lens>"
                      % (name, bad or "missing", ", ".join(PACK_ROLES)))
    return {"name": name, "summary": meta.get("summary", ""), "detect": detect,
            "diff": meta["diff"] if "diff" in meta else None, "roles": roles, "body": body.strip("\n")}


def load_packs(plugin_root: str) -> list[dict]:
    packs_dir = os.path.join(plugin_root, "skills", "standards", "packs")
    if not os.path.isdir(packs_dir):
        return []
    out = []
    for f in sorted(os.listdir(packs_dir)):
        if f.endswith(".md") and f != "README.md":
            pack = parse_pack(read_text(os.path.join(packs_dir, f)), f[:-3])
            pack["path"] = os.path.join(packs_dir, f)
            out.append(pack)
    return out


def pass_sets(lens: str | None) -> tuple[str, ...]:
    """Every question set the reviewer pass LENS can be asked (`review_shards.pass_sets`, the one table of the
    passes); empty when LENS is not a pass over product code."""
    return _load("review_shards").pass_sets(lens)


def role_takes(pack_roles: list[str], role: str, depth: str | None = None) -> bool:
    """`reviewer` in a pack reaches every lens; `plan` also reaches the plan lens; `reviewer:<set>`
    reaches the pass that answers that question set or holds its rules (`review_shards.rule_sets`);
    the orchestrator, who writes the contract, reads every pack that applies."""
    if role == "orchestrator":
        return True
    lens_of = role.split(":", 1)[1] if role.startswith("reviewer:") else None
    mine = _load("review_shards").rule_sets(lens_of, depth)
    for r in pack_roles:
        if r == role or (lens_of and r == "reviewer") or (lens_of == "plan" and r == "plan"):
            return True
        if r.startswith("reviewer:") and r.split(":", 1)[1] in mine:
            return True
    return False


def _path_hits(path: str, globs: list[str], root: str) -> bool:
    p = path.strip().strip("`").strip()
    while p.startswith("./"):
        p = p[2:]
    if os.path.isabs(p):
        p = os.path.relpath(p, root)
    p = p.rstrip("/")

    def hit(candidate: str) -> bool:
        return any(fnmatch.fnmatch(candidate, g) or (g.startswith("**/") and fnmatch.fnmatch(candidate, g[3:]))
                   for g in globs)
    if hit(p) or hit(p + "/"):
        return True
    full = os.path.join(root, p)
    if os.path.isdir(full):  # an owned directory: any file under it
        seen = 0
        for here, dirs, files in os.walk(full):
            dirs[:] = [d for d in dirs if d not in PROPERTY_SCAN_SKIP]
            for f in files:
                seen += 1
                if hit(os.path.relpath(os.path.join(here, f), root)):
                    return True
                if seen > 5000:
                    return False
    return False


def scope_paths(ctx: dict) -> list[str]:
    """The change's scope for a pack's `diff:` globs: the --package row's owned paths (else
    every work-package row's), the contract paths, and a TEST_PATHS given with --set."""
    args, text = ctx["args"], ctx["dossier_text"]
    rows = [find_package_row(text, args.package)] if getattr(args, "package", None) else work_packages(text)
    out = [p.strip().strip("`") for row in rows if len(row) > 1 for p in row[1].split(",") if p.strip()]
    out += list(getattr(args, "contract_paths", None) or [])
    out += [p for p in LIST_SPLIT.split(ctx["sets"].get("TEST_PATHS", "")) if p and not is_placeholder(p)]
    out += fix_review_paths(ctx)
    return out


def fix_review_paths(ctx: dict) -> list[str]:
    """The paths a fix or review payload reaches beyond the work-package rows (#750): the
    Location and Tests paths of the CRS text, the files of a given SCOPE (`path :: member`
    lines), and the files `git diff --name-only <review base>..HEAD` lists. They gate the
    profile's `knowledge` area files, so a fix implementer and a reviewer read the same facts
    as a first-wave payload."""
    root, args, sets = ctx["root"], ctx["args"], ctx["sets"]
    out: list[str] = []
    crs = sets.get("CRS", "")
    if crs and not is_placeholder(crs):
        for _sid, start, end in cc.sections(crs):
            out += cr_named_paths(crs[start:end], root)
    scope = sets.get("SCOPE", "")
    if scope and not is_placeholder(scope):
        for line in scope.splitlines():
            head = line.split("::")[0].strip().strip("`-* ")
            if head and ("/" in head or re.search(r"\.\w+$", head)) and " " not in head:
                out.append(head)
    base = getattr(args, "review_base", None)
    if base:
        rc, shown = git_out(root, "diff", "--name-only", "%s..HEAD" % base)
        if rc == 0:
            out += [l.strip() for l in shown.splitlines() if l.strip()]
    return list(dict.fromkeys(out))


LIST_SPLIT = re.compile(r"[,\s]+")


def load_profile(root: str) -> dict:
    try:
        return rp.load(root)
    except rp.ProfileError as err:
        raise Refusal("repo profile: %s (repo_profile.py check)" % err)


def select_standards(root: str, plugin_root: str, role: str, scope: list[str], profile: dict) -> dict:
    """The layered standards of one role: {"packs": [pack, ...], "repo": [abs path, ...],
    "why": {pack name: reason}}. A pack applies when the profile enables it or a manifest
    matches its `detect:`, the profile does not disable it, its `roles:` take this role and
    its `diff:` (when it has one) matches a scope path. An overridden pack is replaced by
    its repository files, which join REPO_STANDARDS."""
    conf = profile.get("packs", {})
    enabled, disabled = set(conf.get("enable", [])), set(conf.get("disable", []))
    overrides = conf.get("override", {})
    packs = load_packs(plugin_root)
    detected = manifest_matches(root, [spec for p in packs for spec in p["detect"]])
    chosen, repo_files, why = [], [], {}
    for pack in packs:
        name = pack["name"]
        if name in disabled or not role_takes(pack["roles"], role, profile.get("review", {}).get("depth")):
            continue
        if name not in enabled and name not in detected:
            continue
        if pack["diff"] is not None and not any(_path_hits(s, pack["diff"], root) for s in scope):
            continue
        if name in overrides:
            repo_files += overrides[name]
            why[name] = "replaced by the repository's own file (packs.override)"
            continue
        why[name] = "enabled by the profile" if name in enabled else "declared in %s" % detected[name]
        chosen.append(pack)
    lens_role = role.split(":", 1)[0]
    std = profile.get("standards", {})
    named = list(std.get(role, [])) + (list(std.get(lens_role, [])) if lens_role != role else [])
    if role.startswith("reviewer:"):
        # A pass reads what the profile names for each of its question sets.
        sets = _load("review_shards").rule_sets(role.split(":", 1)[1], profile.get("review", {}).get("depth"))
        named += [rel for name in sets for rel in std.get("reviewer:" + name, [])]
        named = list(dict.fromkeys(named))
    out_repo: list[str] = []
    for rel in named + repo_files:
        path = rel if os.path.isabs(rel) else os.path.join(root, rel)
        if not os.path.isfile(path):
            raise Refusal("repo profile: standards file %s (for %s) does not exist under %s" % (rel, role, root))
        if path not in out_repo:
            out_repo.append(path)
    return {"packs": chosen, "repo": out_repo, "why": why}



# ---------------------------------------------------------------------------
# Repository knowledge (references/formats/repo-knowledge.md): facts about the
# repository, kept apart from the instructions above. The profile's `knowledge` names a
# directory of area files; a file loads for a role its `roles:` take, when its `paths:`
# (none: every change) match a scope path. It fills REPO_KNOWLEDGE.
# ---------------------------------------------------------------------------

def parse_knowledge(text: str, name: str) -> dict:
    """An area file's front matter (area, summary, paths, roles) and its body. Refuses a file
    whose front matter does not follow references/formats/repo-knowledge.md."""
    what = "knowledge file %s.md" % name
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        raise Refusal("%s: no front matter" % what)
    head, body = text[4:].split("\n---\n", 1)
    head = _join_flow_lists(head)
    meta: dict[str, object] = {}
    key = None
    for line in head.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and key in ("paths", "roles"):
            value = item.group(1).strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            meta[key].append(value)  # type: ignore[union-attr]
            continue
        kv = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if not kv or kv.group(1) not in ("area", "summary", "paths", "roles", "prose_comments"):
            raise Refusal("%s: front-matter line %r is not one of area, summary, paths, roles, prose_comments" % (what, line))
        key, value = kv.group(1), kv.group(2)
        meta[key] = _fm_items(value) if key in ("paths", "roles") else value.strip()
    if meta.get("area") != name:
        raise Refusal("%s: `area:` is %r, not the file name" % (what, meta.get("area")))
    roles = list(meta.get("roles", []))  # type: ignore[arg-type]
    bad = [r for r in roles if r.split(":", 1)[0] not in PACK_ROLES]
    if not roles or bad:
        raise Refusal("%s: roles %s; a role is one of %s or reviewer:<lens>"
                      % (what, bad or "missing", ", ".join(PACK_ROLES)))
    comments = meta.get("prose_comments", "allowed")
    if comments not in ("allowed", "refused"):
        raise Refusal("%s: `prose_comments:` is %r; write `refused` or leave the key out" % (what, comments))
    paths = meta.get("paths")
    if paths is not None and not paths:
        raise Refusal("%s: `paths:` is empty; leave the key out for a file that applies to every change" % what)
    return {"name": name, "summary": meta.get("summary", ""), "paths": paths, "roles": roles,
            "prose_comments": comments, "prose_comments_set": "prose_comments" in meta, "body": body.strip("\n")}


_WARNED: set[str] = set()


def warn_once(message: str) -> None:
    """One `WARN:` line on stderr per distinct message, however many payloads a run composes."""
    if message not in _WARNED:
        _WARNED.add(message)
        print("compose_payloads: WARN: %s" % message, file=sys.stderr)


def knowledge_dir(root: str, profile: dict) -> str | None:
    """The profile's knowledge directory, or None for no knowledge. A `knowledge` key whose directory
    is absent from the build tree (removed on the target, or a stacked base that predates it) means
    no knowledge to inject: one WARN line, no refusal (#877)."""
    rel = profile.get("knowledge")
    if not rel:
        return None
    path = rel if os.path.isabs(rel) else os.path.join(root, rel)
    if not os.path.isdir(path):
        warn_once("repo profile key `knowledge` names %s, which does not exist under %s; composing with no "
                  "repository knowledge" % (rel, root))
        return None
    return path


def glossary_path(root: str, profile: dict) -> str | None:
    """The profile's glossary file, or None for no glossary. A `glossary` key whose file is absent from the build
    tree (deleted or renamed there) never stops a build: one WARN line, no VOCABULARY from it."""
    path, warning = rp.glossary_file(root, profile)
    if warning:
        warn_once("%s; composing with no VOCABULARY from it" % warning)
    return path


COMMENT_RULE_TEXT = (
    "This repository's lint refuses prose comments (knowledge area `%s`). Write no comment of your "
    "own: no citation comment, no criterion-number comment, no doc comment on a new helper. Say it in "
    "names and test titles. Only the comment kinds the lint admits may stay; REPO_KNOWLEDGE names them."
)
CITATION_NO_COMMENTS = (
    "none: write no citation comment (COMMENT_RULE). Put the checklist id in the test's own title as "
    "`<member>/<category>`, so a grep for it still finds the test. One title vocabulary per build."
)


COMMENT_LINT_NAMES = re.compile(r"restrict-comments|no[ -]prose[ -]comments|prose[ -]code[ -]comments", re.I)


def prose_comment_rule(root: str, profile: dict) -> str | None:
    """The COMMENT_RULE text when a knowledge area file of the profile's `knowledge` directory
    says `prose_comments: refused` (the repository's lint refuses prose comments), else None.
    Repo-wide: the file's `paths:` and `roles:` do not gate it (#802). An area file whose body
    names a comment-refusing lint (`restrict-comments`, `no prose comments`, `prose code
    comments`) but has no `prose_comments` key gets a WARN naming the file and the key (#872)."""
    kdir = knowledge_dir(root, profile)
    if kdir is None:
        return None
    rule = None
    for f in sorted(os.listdir(kdir)):
        if f.endswith(".md") and f != "README.md":
            area = parse_knowledge(read_text(os.path.join(kdir, f)), f[:-3])
            if area["prose_comments"] == "refused":
                rule = rule or COMMENT_RULE_TEXT % area["name"]
            elif not area["prose_comments_set"] and COMMENT_LINT_NAMES.search(area["body"]):
                warn_once("knowledge file %s documents a lint that refuses prose comments but its front matter has no "
                          "`prose_comments: refused`; no payload carries COMMENT_RULE until it does"
                          % os.path.relpath(os.path.join(kdir, f), root))
    return rule


def select_knowledge(root: str, role: str, scope: list[str], profile: dict) -> list[dict]:
    """The area files one role reads for this change: [{"path", "name", "why", "body"}]."""
    kdir = knowledge_dir(root, profile)
    if kdir is None:
        return []
    out = []
    for f in sorted(os.listdir(kdir)):
        if not f.endswith(".md") or f == "README.md":
            continue
        path = os.path.join(kdir, f)
        area = parse_knowledge(read_text(path), f[:-3])
        if not role_takes(area["roles"], role, profile.get("review", {}).get("depth")):
            continue
        if area["paths"] is None:
            why = "every change"
        else:
            hit = next((s for s in scope if _path_hits(s, area["paths"], root)), None)
            if hit is None:
                continue
            why = "the change touches %s" % hit.strip().strip("`")
        out.append({"path": path, "name": area["name"], "why": why, "body": area["body"]})
    return out

def core_test_slice(core_text: str) -> str:
    """The test authors' slice of the core: `## How they apply`, the citable rules whose ID
    starts with 4 (the test rules) and the `### Tests` part of `## Plugin rules`."""
    parts = []
    how = section_body(core_text, "## How they apply", drop_heading=False) if "\n## How they apply" in core_text else ""
    if how:
        parts.append(how.strip("\n"))
    lines = core_text.splitlines()
    table, in_cite = [], False
    for line in lines:
        if line.startswith("## "):
            in_cite = line.startswith("## Citable rules")
            continue
        if in_cite and line.startswith("|") and (line.startswith("| ID") or line.startswith("|---")
                                                  or re.match(r"^\|\s*4\d{3}", line)):
            table.append(line)
    if len(table) > 2:
        parts.append("## Citable rules (tests)\n\n" + "\n".join(table))
    tests, on = [], False
    for line in lines:
        if line.startswith("### Tests"):
            on = True
        elif on and (line.startswith("## ") or line.startswith("### ")):
            break
        if on:
            tests.append(line)
    if tests:
        parts.append("\n".join(tests).strip("\n"))
    return "\n\n".join(parts)


def stage_text(root: str, name: str, text: str) -> str:
    staging = os.path.join(root, ".agent-staging")
    os.makedirs(staging, exist_ok=True)
    path = os.path.join(staging, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


# The bytes of area-file text one free reader's payload carries inline (#750). The payload as a whole
# stays under READ_GUARD_BYTES (stage_oversized); this share keeps the knowledge from crowding out the
# contract and the CRs. A file past it is named by path, in the section.
KNOWLEDGE_INLINE_BYTES = 6_000


def knowledge_section(root: str, role: str, knowledge: list[dict], budget: int | None) -> tuple[str, list[dict]]:
    """The `# Repository knowledge for the <role>` section: the text of each area file, lint-rules files
    first (a rule the lint enforces is the fact an agent breaks most). `budget` is the most bytes of
    area-file text to inline (None: all, for a staged copy); a file that does not fit is listed by path and
    the section says so. Returns the section and the files left as paths."""
    ordered = sorted(knowledge, key=lambda k: 0 if "lint" in k["name"] else 1)
    inlined, left, used = [], [], 0
    for k in ordered:
        size = len(k["body"].encode("utf-8"))
        if budget is None or (not left and used + size <= budget):
            inlined.append(k)
            used += size
        else:
            left.append(k)
    out = ["# Repository knowledge for the %s" % role, "",
           "Facts about this repository (references/formats/repo-knowledge.md), staged by "
           "compose_payloads.py. A fact the code contradicts is reported, never followed: "
           "`KNOWLEDGE-STALE: <file> <fact> — <what the code shows>`."]
    for k in inlined:
        out += ["", "<!-- knowledge: %s (%s) -->" % (os.path.relpath(k["path"], root), k["why"]), k["body"]]
    if left:
        out += ["", "These area files did not fit the %d-byte share of this payload; read each before you act:"
                % budget]
        out += ["- %s (%s)" % (k["path"], k["why"]) for k in left]
    return "\n".join(out), left


def add_standards(ctx: dict, fields: dict, role: str, staged: bool) -> None:
    """Fill STANDARDS, PACKS, REPO_STANDARDS, REPO_KNOWLEDGE and VOCABULARY for one role.

    An agent that reads freely (implementer, reviewer) gets paths: STANDARDS stays the core
    file, PACKS and REPO_STANDARDS are added only when not empty. A test author reads only
    `.agent-staging/` and test files, so it gets staged copies: STANDARDS is its slice of the
    core plus its packs, REPO_STANDARDS the repository files' text. VOCABULARY is the profile's
    `glossary` (staged for a test author), unless --set gives it; with no glossary, or no file at its
    path, the unit author's VOCABULARY is `none`. REPO_KNOWLEDGE is the
    profile's `knowledge` area files that reach this role and change: paths, or one staged
    copy for a test author."""
    root, plugin_root, sets = ctx["root"], ctx["plugin_root"], ctx["sets"]
    profile = load_profile(root)
    scope = scope_paths(ctx)
    sel = select_standards(root, plugin_root, role, scope, profile)
    knowledge = select_knowledge(root, role, scope, profile)
    core = os.path.join(plugin_root, "skills", "standards", "engineering-standards.md")
    tag = role.replace(":", "-")
    if staged:
        text = ["# Standards for the %s" % role, "",
                "Staged by compose_payloads.py from the plugin core (layer 1) and the technology packs "
                "(layer 2) that apply to this change. %s" % PRECEDENCE_LINE, "",
                "<!-- core: %s -->" % core, core_test_slice(read_text(core))]
        for pack in sel["packs"]:
            text += ["", "<!-- pack: %s (%s) -->" % (pack["path"], sel["why"][pack["name"]]), pack["body"]]
        fields["STANDARDS"] = Field("STANDARDS", stage_text(root, "standards-%s.md" % tag, "\n".join(text) + "\n"))
        if sel["repo"]:
            repo = ["# Repository standards for the %s" % role, "",
                    "The repository's own rules (layer 3). They win over STANDARDS on the same point. %s"
                    % PRECEDENCE_LINE]
            for path in sel["repo"]:
                repo += ["", "<!-- repo: %s -->" % os.path.relpath(path, root), read_text(path).strip("\n")]
            fields["REPO_STANDARDS"] = Field("REPO_STANDARDS",
                                             stage_text(root, "repo-standards-%s.md" % tag, "\n".join(repo) + "\n"))
        if knowledge:
            kn, _rest = knowledge_section(root, role, knowledge, None)
            fields["REPO_KNOWLEDGE"] = Field("REPO_KNOWLEDGE",
                                             stage_text(root, "repo-knowledge-%s.md" % tag, kn + "\n"))
    else:
        fields["STANDARDS"] = Field("STANDARDS", core)
        if sel["packs"]:
            fields["PACKS"] = Field("PACKS", "\n".join(p["path"] for p in sel["packs"]), block=True)
        if sel["repo"]:
            fields["REPO_STANDARDS"] = Field("REPO_STANDARDS", "\n".join(sel["repo"]), block=True)
        if knowledge:
            kn, _rest = knowledge_section(root, role, knowledge, KNOWLEDGE_INLINE_BYTES)
            fields["REPO_KNOWLEDGE"] = Field("REPO_KNOWLEDGE", kn, block=True)
    rule = prose_comment_rule(root, profile)
    if rule and (role in TEST_AUTHOR_ROLES or (role == "implementer" and sets.get("MODE") == "fix")):
        fields["COMMENT_RULE"] = Field("COMMENT_RULE", rule, block=True)
        if role in TEST_AUTHOR_ROLES and "CITATION" not in sets:
            fields["CITATION"] = Field("CITATION", CITATION_NO_COMMENTS, block=True)
    glossary = profile.get("glossary")
    wants_vocab = (role in TEST_AUTHOR_ROLES or role == "implementer"
                   or (role.startswith("reviewer:") and "style" in pass_sets(role.split(":", 1)[1])))
    gpath = glossary_path(root, profile) if glossary and wants_vocab and "VOCABULARY" not in sets else None
    if wants_vocab and "VOCABULARY" not in sets and not gpath and "VOCABULARY" in fields:
        # #931: no glossary, or one whose file is gone, is a normal repository, never an open fill; the
        # field stays out of a payload that has it only with a glossary
        fields["VOCABULARY"] = Field("VOCABULARY", "none")
    if gpath:
        if staged:
            gpath = stage_text(root, "glossary.md", read_text(gpath))
            fields["VOCABULARY"] = Field("VOCABULARY", "the terms of the project glossary, %s; a term it "
                                         "lacks takes the contract's own word" % gpath)
        else:
            fields["VOCABULARY"] = Field("VOCABULARY", gpath)


def standards_report(root: str, plugin_root: str, role: str, scope: list[str]) -> str:
    """`--standards-for ROLE`: the layered standards one role reads, one line each (for /plan,
    the orchestrator's own reads and the hand-written document-drafter payload)."""
    profile = load_profile(root)
    sel = select_standards(root, plugin_root, role, scope, profile)
    lines = ["core: %s" % os.path.join(plugin_root, "skills", "standards", "engineering-standards.md"),
             "core: %s" % os.path.join(plugin_root, "references", "design-principles.md")]
    lines += ["pack: %s — %s" % (p["path"], sel["why"][p["name"]]) for p in sel["packs"]]
    lines += ["pack-replaced: %s — %s" % (n, w) for n, w in sel["why"].items() if "replaced" in w]
    lines += ["repo: %s" % p for p in sel["repo"]]
    lines += ["knowledge: %s — %s" % (k["path"], k["why"]) for k in select_knowledge(root, role, scope, profile)]
    glossary = glossary_path(root, profile)
    if glossary:
        lines.append("glossary: %s" % glossary)
    lines.append("precedence: " + PRECEDENCE_LINE)
    return "\n".join(lines) + "\n"


def ci_environment(root: str) -> str | None:
    """CI_ENVIRONMENT (#313): what the target repository's CI runner has, read
    from `.agent-pipeline/ci-environment.txt` — three `key: value` lines,
    `services:` (the live services CI provides, `none` when it has none),
    `skip:` (the opt-out / skip tokens CI sets, `none` when it sets none) and
    `guard:` (the line a stack-backed test opens with). None when the file is
    not there: the caller leaves the `@@FILL_CI_ENVIRONMENT@@` marker."""
    lines = repo_config_lines(root, CI_ENV_FILE)
    if lines is None:
        return None
    seen = {ln.split(":", 1)[0].strip().lower(): ln for ln in lines if ":" in ln}
    missing = [k for k in CI_ENV_KEYS if k not in seen or not seen[k].split(":", 1)[1].strip()]
    if missing:
        raise Refusal("%s/%s lacks a value for: %s (write `none` when there is nothing)"
                      % (REPO_CONFIG_DIR, CI_ENV_FILE, ", ".join(missing)))
    return "\n".join(seen[k] for k in CI_ENV_KEYS)


def checked_out_branch(root: str) -> str:
    """The branch checked out in ROOT, or "" (not a git worktree, detached HEAD, git missing)."""
    try:
        out = subprocess.run(["git", "-C", root, "branch", "--show-current"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""

NO_KEY_SUBJECT = ("a conventional-commit subject with no ticket key and no dossier ID: `feat: <what>`, "
                  "`fix: <what>` or `chore: <what>`; the dossier ID is local and never appears in a commit")
# The profile's `commits.subject: conventional`: the subject never carries the key; the PR body names it.
CONVENTIONAL_SUBJECT = ("a Conventional Commits subject, `type(scope): summary` (type one of feat, fix, refactor, "
                        "test, docs, chore, perf, build, ci), with no ticket key and no dossier ID in the subject; "
                        "the PR body names the ticket")


def ticket_key(fm: dict[str, str]) -> str | None:
    """The dossier's ticket key: `ticket:`, or `jira:` in a dossier written before the rename. None when absent;
    a `null`/`none`/`~` value comes back as written, so the caller decides what no ticket means."""
    for key in ("ticket", "jira"):
        if key in fm:
            return fm[key]
    return None


def no_ticket(value: str | None) -> bool:
    return value is not None and value.strip().lower() in ("null", "none", "~")


def commit_subject_form(root: str) -> str:
    """`key-prefix` (the default) or `conventional`, from the repository profile."""
    try:
        return rp.get(root, "commits.subject")
    except (rp.ProfileError, KeyError) as err:
        raise Refusal("the repository profile does not load: %s" % err)


def compose_implementer(ctx: dict) -> list[Field]:
    """WORKTREE_DIR/BRANCH: mechanical — build mode forks a per-package
    worktree and branch suffix (`references/payloads/implementer.md`,
    `references/work-on/phase-4.md`: `git worktree add ../<repo>-<ID>-P1 -b
    <branch>-p1`); fix mode reuses the base worktree and branch unchanged.
    MODE: mechanical, default `build`. CONTRACT/CONTRACT_HASH: mechanical,
    pasted bytes + their hash. OWNED_PATHS: mechanical, the --package row's
    Owned paths, with a stub-location aid appended (grepped member ->
    path:line) so the implementer does not spend steps orienting — this is
    the TARGETS-style aid the design calls for, attached here rather than to
    a new field. PACKAGE: mechanical, the row's own Package cell.
    CRITERIA: mechanical, the whole `## Acceptance criteria` section verbatim
    (build mode only — fix mode is scoped by CRS/FAILURES instead). In fix mode
    CONTRACT is the dossier's `## Contract` (the files hold the merged code).
    STANDARDS/TICKET_KEY: mechanical, from --plugin-root and the dossier's
    `ticket:` (or the old `jira:`). COMMIT_SUBJECT: mechanical, with no ticket
    key, or always under the profile's `commits.subject: conventional`.
    TEST_COMMAND/HOOKS: mechanical when the flag is given (MODE fix without
    --test-command: `run_gates.py` over the run's gates file, see
    `gates_test_command`), else judgement
    (the orchestrator verifies these in its own shell first —
    `references/work-on/phase-4.md`) — @@FILL. SELF_CHECK: mechanical, the
    `fact_gate.py --self` command over the agent's worktree (`self_check_command`;
    MODE fix names the commit the round starts at). CRS/FAILURES (fix mode): pure
    judgement (the merged review change requests, or a failing test's
    output) — always @@FILL unless given with --set. SHARED_IDIOM/
    VERIFY_EMBEDDED: optional judgement, included only when --set names
    them."""
    root, dossier_text, fm, args, sets = ctx["root"], ctx["dossier_text"], ctx["fm"], ctx["args"], ctx["sets"]
    mode = sets.get("MODE", "build")
    if mode not in ("build", "fix"):
        raise Refusal("MODE must be build or fix, got %r" % mode)
    branch = fm.get("branch")
    if not branch:
        raise Refusal("dossier front matter has no `branch:`")

    fields: dict[str, Field] = {}
    owned_paths: list[str] | None = None
    if mode == "build":
        if not args.package:
            raise Refusal("implementer MODE=build needs --package")
        row = find_package_row(dossier_text, args.package)
        code = args.package.split()[0]
        # The per-package suffix applies to the derived value only: an explicit
        # --set WORKTREE_DIR=... is used unchanged (apply_overrides, below).
        if "WORKTREE_DIR" not in sets:
            fields["WORKTREE_DIR"] = Field("WORKTREE_DIR", "%s-%s" % (root.rstrip("/"), code.upper()))
        fields["BRANCH"] = Field("BRANCH", "%s-%s" % (branch, code.lower()))
        owned_paths = [p.strip().strip("`") for p in row[1].split(",") if p.strip()]
        fields["PACKAGE"] = Field("PACKAGE", row[0])
        criteria = section_body(dossier_text, "## Acceptance criteria")
        fields["CRITERIA"] = Field("CRITERIA", criteria, block=True)
    else:
        fields["WORKTREE_DIR"] = Field("WORKTREE_DIR", root)
        # Fix mode works in the worktree as it is: its checked-out branch, which differs from the
        # dossier's `branch:` in a /fix-deferred stack (fix/<ID>-deferred) — the implementer checks it.
        fields["BRANCH"] = Field("BRANCH", checked_out_branch(root) or branch)
        if args.package:
            row = find_package_row(dossier_text, args.package)
            owned_paths = [p.strip().strip("`") for p in row[1].split(",") if p.strip()]
        if "CRS" not in sets and "FAILURES" not in sets:
            fields["CRS"] = Field("CRS", placeholder(
                "CRS", "the merged change-request documents from the review passes, "
                "verbatim, plus any user arbitration that overrides one"), block=True)
    fields["MODE"] = Field("MODE", mode)

    # implementer has no CONTRACT_HASH field (check_payload.py's FIELDS table
    # gives that field to the two test authors only, whose re-spawn rule
    # depends on it — README, "CONTRACT_HASH stamps which contract an author
    # saw"); the implementer's CONTRACT is still pasted verbatim.
    contract_text = (dossier_contract(dossier_text, args, "an implementer in MODE fix") if mode == "fix"
                     else contract_text_for(ctx))
    fields["CONTRACT"] = Field("CONTRACT", contract_text, block=True)

    if owned_paths is None:
        fields["OWNED_PATHS"] = Field("OWNED_PATHS", placeholder(
            "OWNED_PATHS", "the owned paths for this package, from ## Work packages "
            "(pass --package to fill this mechanically)"), block=True)
    else:
        aid = [] if args.no_stub_hints else stub_locations(
            contract_members(contract_text), owned_paths, args.contract_paths, root)
        body = "\n".join(owned_paths)
        if aid:
            body += "\n# stub locations (grepped from CONTRACT members):\n" + "\n".join(
                "#   " + line for line in aid
            )
        fields["OWNED_PATHS"] = Field("OWNED_PATHS", body, block=True)

    # MODE fix: the whole gates list first, then the test subset the orchestrator
    # runs itself (--test-command, e.g. the VM suite), never one in place of the other.
    since = round_since(args) if mode == "fix" else ""
    toolchain = {"path_prepend": getattr(args, "path_prepend", None) or [], "env_script": getattr(args, "env_script", None) or ""}
    gates_cmd = gates_test_command(
        root, dossier_text, fm.get("id", ""), since=since,
        run_root=getattr(args, "pkg_root", None) or "", **toolchain) if mode == "fix" else None
    test_cmd = logged_test_command(
        args.test_command, fm.get("id", ""), args.package.split()[0] if args.package else mode
    ) if args.test_command else None
    if gates_cmd and test_cmd:
        gates_cmd = "%s && %s" % (gates_cmd, test_cmd)
    fields["TEST_COMMAND"] = Field(
        "TEST_COMMAND",
        gates_cmd or test_cmd or placeholder(
            "TEST_COMMAND", "the EXISTING suite's invocation, verified in your own shell "
            "first, and its known-red shape if the baseline is not green"),
    )
    # #879: a fix implementer runs the repository's lint over the files it changed before it commits; the
    # command is the gates list's lint entries, scoped to the paths changed since the base.
    lint_cmd = gates_test_command(
        root, dossier_text, fm.get("id", ""), since=since,
        run_root=getattr(args, "pkg_root", None) or "", kinds="lint", **toolchain) if mode == "fix" else None
    if lint_cmd:
        fields["LINT_COMMAND"] = Field("LINT_COMMAND", lint_cmd)
    # MODE fix names the commit the round starts at: the branch is older than the round, and the
    # agent answers only for the lines it writes now.
    work_root = getattr(args, "pkg_root", None) or sets.get("WORKTREE_DIR") or fields["WORKTREE_DIR"].value
    fix_base = (getattr(args, "base", None) or git_out(root, "rev-parse", "HEAD")[1].strip()) if mode == "fix" else ""
    fields["SELF_CHECK"] = Field("SELF_CHECK", self_check_command(work_root, fix_base))
    fields["HOOKS"] = Field(
        "HOOKS", args.hooks if args.hooks else placeholder(
            "HOOKS", "what this repo's commit hooks do to a partly migrated tree, or "
            "`none` when verified there are none"), block=True,
    )
    commit_env = ['export PATH="%s:$PATH"' % d for d in getattr(args, "path_prepend", None) or []]
    if getattr(args, "env_script", None):
        commit_env.append('. "%s"' % args.env_script)
    if commit_env:
        # #458: the hook runs toolchain binaries; the agent's shell may not have them on PATH
        fields["COMMIT_ENV"] = Field("COMMIT_ENV", "\n".join(commit_env), block=True)
    add_standards(ctx, fields, "implementer", staged=False)
    key = ticket_key(fm)
    if key is None:
        key = placeholder("TICKET_KEY", "the dossier's ticket: front-matter field")
    conventional = commit_subject_form(root) == "conventional"
    if no_ticket(key):
        # #431: no ticket by the owner's ruling; the subject form is stated, never left to a fallback
        fields["TICKET_KEY"] = Field("TICKET_KEY", "none")
        fields["COMMIT_SUBJECT"] = Field("COMMIT_SUBJECT", CONVENTIONAL_SUBJECT if conventional else NO_KEY_SUBJECT)
    else:
        fields["TICKET_KEY"] = Field("TICKET_KEY", key)
        if conventional:
            fields["COMMIT_SUBJECT"] = Field("COMMIT_SUBJECT", CONVENTIONAL_SUBJECT)
    if "JIRA_KEY" in sets:
        # the old field name: an override under it sets TICKET_KEY, so one payload never carries both
        sets = dict(sets)
        sets.setdefault("TICKET_KEY", sets.pop("JIRA_KEY"))

    apply_overrides(fields, sets, blocks={"CRS", "CR_EXCERPTS", "FAILURES", "SHARED_IDIOM", "VERIFY_EMBEDDED", "HOOKS", "CONTRACT"})
    if "LINT_COMMAND" in fields and mode != "fix":
        del fields["LINT_COMMAND"]
    if "FAILURES" in fields and not is_placeholder(fields["FAILURES"].value) \
            and "BASELINE_COUNTS_FROM" not in fields:
        # #149: counts without a named tree inherit an earlier phase's numbers;
        # the field forces the composer (or the orchestrator) to say which tree.
        fields["BASELINE_COUNTS_FROM"] = Field("BASELINE_COUNTS_FROM", placeholder(
            "BASELINE_COUNTS_FROM", "the sha the FAILURES counts were taken at, or "
            "`pre-change tree re-run` — never an earlier phase's numbers"))
    if args.hook_outputs:
        hooks = fields["HOOKS"]
        hooks.value = hooks.value.rstrip("\n") + "\n" + hook_outputs_block(args.hook_outputs)
        hooks.block = True

    order = (["WORKTREE_DIR", "BRANCH", "MODE", "CONTRACT"]
             + (["PACKAGE", "SHARED_IDIOM", "OWNED_PATHS", "CRITERIA"] if mode == "build"
                else ["CRS", "CR_EXCERPTS", "FAILURES", "OWNED_PATHS"])
             + ["TEST_COMMAND", "LINT_COMMAND", "SELF_CHECK", "HOOKS", "COMMIT_ENV", "VERIFY_EMBEDDED", "STANDARDS", "PACKS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "COMMENT_RULE", "VOCABULARY",
                "TICKET_KEY", "COMMIT_SUBJECT"])
    return ordered(fields, order)


# ---------------------------------------------------------------------------
# #401: the existing types a contract member reads. A blind test author sees
# only CONTRACT and SUPPORT, so a record a handler deserialises or a port it
# calls must be in one of them. The names are taken from the contract's
# signatures, its `cref`/backtick/`{@link}` references and its "reads X" prose,
# resolved against the tree at the contract commit, and pasted into SUPPORT as
# elided views (declaration, doc comments, member signatures, bodies elided).
# A name no declaration can be found for is listed by name, never dropped.
# ---------------------------------------------------------------------------

TYPE_SOURCE_EXTS = (".cs", ".py", ".ts", ".tsx", ".java", ".kt", ".go", ".rs", ".scala", ".swift", ".fs", ".js")
TYPE_SKIP_DIRS = {".git", "node_modules", "bin", "obj", "target", "dist", "build", ".agent-staging",
                  ".discovery", "__pycache__", ".venv", "venv", ".idea"}
TYPE_MAX_FILE_BYTES = 400_000
TYPE_VIEW_MAX_LINES = 120
TYPE_VIEW_MAX_TYPES = 25
TYPE_DECL_KEYWORDS = r"(?:class|record|interface|struct|enum|trait|type|protocol|union)"
TYPE_DECL_RE = re.compile(r"\b" + TYPE_DECL_KEYWORDS + r"\s+(?:(?:struct|class)\s+)?([A-Z]\w*)")
# Names every language already provides: never a project type to paste.
TYPE_STOPLIST = {
    "String", "Int", "Int16", "Int32", "Int64", "UInt", "Long", "Short", "Byte", "Bool", "Boolean", "Char", "Float",
    "Double", "Decimal", "Object", "Void", "Task", "ValueTask", "List", "Dict", "Dictionary", "Set", "HashSet", "Map",
    "Array", "Tuple", "Optional", "Union", "Any", "None", "True", "False", "Self", "Type", "Callable", "Iterable",
    "Iterator", "IEnumerable", "IList", "IDictionary", "ICollection", "IReadOnlyList", "IReadOnlyCollection",
    "IReadOnlyDictionary", "IAsyncEnumerable", "Action", "Func", "Exception", "ArgumentException",
    "ArgumentNullException", "InvalidOperationException", "NotImplementedException", "KeyNotFoundException",
    "CancellationToken", "Guid", "DateTime", "DateTimeOffset", "TimeSpan", "Uri", "Stream", "Nullable", "Result",
    "Error", "Promise", "Record", "Partial", "Readonly", "Sequence", "Mapping", "Literal", "Final", "ClassVar",
    "Returns", "Param", "Params", "Throws", "Raises", "See", "Summary", "Remarks", "Example", "Note", "Todo",
    "NotImplementedError", "ValueError", "TypeError", "KeyError", "RuntimeError", "IOError", "OSError", "Path",
    "Number", "Date", "Buffer", "Vec", "Box", "Arc", "Rc", "Option", "Err", "Ok", "Some",
}
TYPE_COMMENT_START = ("///", "//", "#", "*", "/*", "<!--", '"""', "'''")
TYPE_CREF = re.compile(r"""(?:cref=["']|\{@(?:link|see)\s+|:(?:class|py:class|mod):`~?\.?|`)([A-Za-z_][\w.<>,]*)""")
TYPE_READS = re.compile(
    r"\b(?:reads?|calls?|invokes?|consults?|checks?|resolves?|queries|persists?|publishes|emits|sends?|deserialis(?:es|ed?)|deserializ(?:es|ed?)|uses?|derives?|loads?|writes?|stores?|"
    r"via|from|through|takes?|given|against|of)\s+(?:the\s+|a\s+|an\s+|each\s+|every\s+)?`?([A-Z][A-Za-z0-9_]*)", re.I)
TYPE_IDENT = re.compile(r"\b([A-Z][A-Za-z0-9_]*[a-z0-9][A-Za-z0-9_]*)\b")


def referenced_type_names(contract_text: str) -> list[str]:
    """Candidate type names, in first-seen order, that the contract reads without
    declaring: PascalCase identifiers in the code lines (signatures), names in
    cref / backtick / {@link} references and in "reads X"-style doc prose. Names
    the contract itself declares and the language-provided ones are left out."""
    declared = set(TYPE_DECL_RE.findall(contract_text))
    found: dict[str, None] = {}

    def add(name: str) -> None:
        for part in re.split(r"[.<>,\s]+", name):
            if part and part[0].isupper() and part not in declared and part not in TYPE_STOPLIST \
                    and len(part) > 1 and re.search(r"[a-z]", part):
                found.setdefault(part)

    for line in contract_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# path:") or stripped.startswith("# import:"):
            continue
        is_comment = stripped.startswith(TYPE_COMMENT_START)
        if not is_comment:
            for m in TYPE_IDENT.finditer(re.sub(r'"[^"]*"|\'[^\']*\'', "", line)):
                if not line[m.end():].lstrip().startswith("("):  # a member's own name, not a type
                    add(m.group(1))
        for m in TYPE_CREF.finditer(line):
            add(m.group(1))
        if is_comment or '"""' in line:
            for m in TYPE_READS.finditer(line):
                add(m.group(1))
    return list(found)


def tree_source_files(root: str, ref: str | None, skip: set[str]) -> list[str]:
    """Repo-relative source files: at `ref` via git, else the working tree."""
    if ref:
        rc, out = git_out(root, "ls-tree", "-r", "--name-only", ref)
        names = out.splitlines() if rc == 0 else []
    else:
        names = []
        for here, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in TYPE_SKIP_DIRS]
            for f in files:
                names.append(os.path.relpath(os.path.join(here, f), root).replace(os.sep, "/"))
    return sorted(n for n in names if n.endswith(TYPE_SOURCE_EXTS) and n not in skip
                  and not (TYPE_SKIP_DIRS & set(n.split("/")[:-1])))


_CAT_FILE: dict[str, subprocess.Popen] = {}
_TREE_CACHE: dict[tuple[str, str, str], str] = {}


def _cat_file_read(root: str, spec: str) -> str | None:
    """One blob through a long-lived `git cat-file --batch` per root: a type scan reads thousands of files, and a
    `git show` process per file cost minutes per payload. None when git cannot serve it (the caller falls back)."""
    proc = _CAT_FILE.get(root)
    try:
        if proc is None or proc.poll() is not None:
            proc = subprocess.Popen(["git", "-C", root, "cat-file", "--batch"], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            _CAT_FILE[root] = proc
        proc.stdin.write(spec.encode("utf-8") + b"\n")
        proc.stdin.flush()
        header = proc.stdout.readline().decode("utf-8", "replace").split()
        if len(header) < 3 or header[-1] == "missing":
            return ""
        size = int(header[2])
        data = proc.stdout.read(size)
        proc.stdout.read(1)  # the newline after each object
        if header[1] != "blob" or size > TYPE_MAX_FILE_BYTES:
            return ""
        return data.decode("utf-8", "replace")
    except (OSError, ValueError):
        _CAT_FILE.pop(root, None)
        return None


def tree_read(root: str, ref: str | None, rel: str) -> str:
    if ref:
        key = (root, ref, rel)
        if key in _TREE_CACHE:
            return _TREE_CACHE[key]
        out = _cat_file_read(root, "%s:%s" % (ref, rel))
        if out is None:
            rc, out = git_out(root, "show", "%s:%s" % (ref, rel))
            out = out if rc == 0 and len(out) <= TYPE_MAX_FILE_BYTES else ""
        _TREE_CACHE[key] = out
        return out
    path = os.path.join(root, rel)
    try:
        if os.path.getsize(path) > TYPE_MAX_FILE_BYTES:
            return ""
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def type_view(text: str, name: str, rel: str = "") -> str:
    """The declaration of `name` in `text`, its leading doc comments and
    attributes included, member bodies elided; "" when it is not declared.
    A TS/JS file (by `rel`) is read by stage_surface's scanner view, every
    other language by its body spans. A source that cannot be read that way
    gives the declaration's first line only, never a body."""
    if ss.language_of(rel) == "ts":
        view = ss.ts_view(text, name).split("\n")
        if len(view) > TYPE_VIEW_MAX_LINES:
            view = view[:TYPE_VIEW_MAX_LINES] + ["// ... view cut at %d lines; the file holds the rest" % TYPE_VIEW_MAX_LINES]
        return "\n".join(view)
    lines = text.split("\n")
    readable = True
    try:
        ranges = ss.type_ranges(text, rel).get(name)
        if not ranges:
            return ""
        start, end = ranges[0]
        spans = ss.body_spans(text, rel)
        first = text.count("\n", 0, start)
    except ss.Unreadable:
        pattern = re.compile(r"\b" + TYPE_DECL_KEYWORDS + r"\s+(?:(?:struct|class)\s+)?" + re.escape(name) + r"\b")
        first = next((n for n, l in enumerate(lines) if pattern.search(l) and not l.lstrip().startswith(TYPE_COMMENT_START)), None)
        if first is None:
            return ""
        readable = False
    head = first
    while head > 0 and lines[head - 1].strip().startswith(("///", "//", "#", "[", "@", "*", "/**", "/*")):
        head -= 1
    if readable:
        lo = sum(len(l) + 1 for l in lines[:head])
        try:
            view = ss.elided(text, spans, lo, end).split("\n")
        except ss.Unreadable:
            readable = False
    if not readable:
        view = lines[head:first] + [re.split(r"[{=]", lines[first])[0].rstrip(), "// ... view not read; the file holds the declaration"]
    if len(view) > TYPE_VIEW_MAX_LINES:
        view = view[:TYPE_VIEW_MAX_LINES] + ["// ... view cut at %d lines; the file holds the rest" % TYPE_VIEW_MAX_LINES]
    return "\n".join(view)


def resolve_referenced_types(contract_text: str, root: str, ref: str | None, contract_paths: list[str]) -> tuple[list[tuple[str, str, str]], list[str]]:
    """([(type name, repo-relative file, elided view)], [names no declaration
    was found for]) for every type the contract reads."""
    names = referenced_type_names(contract_text)
    if not names:
        return [], []
    skip = {os.path.relpath(p if os.path.isabs(p) else os.path.join(root, p), root).replace(os.sep, "/")
            for p in contract_paths}
    wanted = re.compile(r"\b" + TYPE_DECL_KEYWORDS + r"\s+(?:(?:struct|class)\s+)?(" + "|".join(re.escape(n) for n in names) + r")\b")
    where: dict[str, str] = {}
    texts: dict[str, str] = {}
    for rel in tree_source_files(root, ref, skip):
        if len(where) == len(names):
            break
        body = tree_read(root, ref, rel)
        if not body:
            continue
        for m in wanted.finditer(body):
            if m.group(1) not in where and not body[:m.start()].rsplit("\n", 1)[-1].lstrip().startswith(TYPE_COMMENT_START):
                where[m.group(1)] = rel
                texts[rel] = body
    found = []
    for name in names:
        if name in where:
            view = type_view(texts[where[name]], name, where[name])
            if view:
                found.append((name, where[name], view))
    got = {f[0] for f in found}
    return found[:TYPE_VIEW_MAX_TYPES], [n for n in names if n not in got]


def referenced_types_block(found: list[tuple[str, str, str]], unresolved: list[str]) -> str:
    parts = []
    for name, rel, view in found:
        parts.append("# type %s (existing, %s; member bodies elided)\n%s" % (name, rel, view))
    if unresolved:
        parts.append("# UNRESOLVED-TYPES: no declaration found for %s; name each in the GAP "
                     "return or add its view with --set SUPPORT" % ", ".join(unresolved))
    return "\n\n".join(parts)


def add_referenced_types(ctx: dict, fields: dict[str, Field], contract_text: str) -> list[tuple[str, str]]:
    """Append the elided views of the existing types the contract reads to
    SUPPORT (after anything --set gave), and warn on stdout for each name that
    could not be resolved. CONTRACT stays the contract files' bytes, so
    CONTRACT_HASH is unchanged. Returns the (file, name) of each view."""
    args = ctx["args"]
    found, unresolved = resolve_referenced_types(contract_text, ctx["root"], ctx.get("contract_ref"), args.contract_paths)
    block = referenced_types_block(found, unresolved)
    if not block:
        return []
    if unresolved:
        print("compose_payloads: WARNING — type(s) the contract reads not found in the tree: %s" % ", ".join(unresolved))
    mine = fields.get("SUPPORT")
    value = (mine.value.rstrip("\n") + "\n\n" if mine and mine.value.strip() else "") + block
    fields["SUPPORT"] = Field("SUPPORT", value, block=True)
    return [(rel, name) for name, rel, _view in found]


PRIVATE_SOURCES_MAX = 40


def add_private_sources(ctx: dict, fields: dict[str, Field], roots: list[tuple[str, str]]) -> None:
    """Append the source text of each module-private declaration that a staged type reaches to SUPPORT
    (#929), e.g. the `const` behind `export type X = z.infer<typeof privateShape>`, with what it names
    in turn. No import can name it, so the block says it is a read-only reference. A type whose whole
    closure is exported adds nothing. A name that cannot be followed gives an `UNRESOLVED:` line."""
    root, ref = ctx["root"], ctx.get("contract_ref")
    contract = {os.path.relpath(p if os.path.isabs(p) else os.path.join(root, p), root).replace(os.sep, "/")
                for p in ctx["args"].contract_paths}
    read = lambda rel: tree_read(root, ref, rel)
    missing: list[str] = []
    found = [n for n in ss.private_closure(roots, read, unresolved=missing) if n[0] not in contract]
    blocks = ["# type-source %s (%s; existing, %s)\n%s"
              % (name, ss.PRIVATE_MARK if private else "exported; staged because no other view shows this shape",
                 rel, text)
              for rel, name, private, _kind, text in found[:PRIVATE_SOURCES_MAX]]
    if len(found) > PRIVATE_SOURCES_MAX:
        blocks.append("# type-source: %d more declaration(s) not staged: %s"
                      % (len(found) - PRIVATE_SOURCES_MAX, ", ".join(n[1] for n in found[PRIVATE_SOURCES_MAX:])))
    blocks += ["# " + line for line in missing]
    if not blocks:
        return
    mine = fields.get("SUPPORT")
    value = (mine.value.rstrip("\n") + "\n\n" if mine and mine.value.strip() else "") + "\n\n".join(blocks)
    fields["SUPPORT"] = Field("SUPPORT", value, block=True)


COLLABORATORS_MAX = 40


def collaborator_signatures(root: str, ref: str | None, contract_paths: list[str]) -> list[tuple[str, str, str]]:
    """[(name, repo-relative file, signature)] for every existing function, const or class a contract file
    imports from another repository file (#857): the collaborators a unit under test calls and its test
    must mock. Read at `ref` (the contract commit), never from a package body in the working tree; TS/JS
    named imports and Python from-imports are followed, a package import and a name the contract itself
    declares are not. Signatures only: a function's body is never staged."""
    rels = []
    for raw in contract_paths:
        rel = os.path.relpath(raw if os.path.isabs(raw) else os.path.join(root, raw), root).replace(os.sep, "/")
        rels.append(rel)
    bodies = {rel: tree_read(root, ref, rel) for rel in rels}
    own = "\n".join(bodies.values())
    read = lambda rel: tree_read(root, ref, rel)
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    configs: dict = {}
    for rel in rels:
        lang = ss.language_of(rel)
        if lang is None:
            continue
        for spec, names in ss.imported_names(bodies[rel], lang):
            hit = ss.resolve_module(spec, lang, rel, read, configs)
            if hit is None or hit[0] in rels:
                continue
            for name in names:
                if name in seen or ss.signature_of(own, name, lang) or ss.declares_type(own, name):
                    continue
                sig = ss.signature_of(hit[1], name, lang) or type_view(hit[1], name, hit[0])
                if sig:
                    seen.add(name)
                    out.append((name, hit[0], sig))
    return out[:COLLABORATORS_MAX]


def add_collaborators(ctx: dict, fields: dict[str, Field]) -> list[tuple[str, str]]:
    """Append `# collaborator` signature blocks to SUPPORT for what the contract files import and the
    unit's tests must mock (#857), after anything --set or the type views already put there. Returns the
    (file, name) of each collaborator."""
    found = collaborator_signatures(ctx["root"], ctx.get("contract_ref"), ctx["args"].contract_paths)
    mine = fields.get("SUPPORT")
    have = mine.value if mine else ""
    blocks = ["# collaborator %s (existing, %s; signature only, from the contract commit)\n%s" % (n, rel, sig)
              for n, rel, sig in found
              if not re.search(r"\b(?:function|def|const|class|interface|type|enum)\s+%s\b" % re.escape(n), have)]
    roots = [(rel, n) for n, rel, _sig in found]
    if not blocks:
        return roots
    value = (have.rstrip("\n") + "\n\n" if have.strip() else "") + "\n\n".join(blocks)
    fields["SUPPORT"] = Field("SUPPORT", value, block=True)
    return roots


def compose_unit_test_author(ctx: dict) -> list[Field]:
    """CONTRACT/CONTRACT_HASH: mechanical, pasted bytes + hash — always
    pasted (README: "the pasted fields ... carry what the
    path was meant to carry"; pasting is the only valid form under Claude
    Code). MAX_SINGLE_EDIT/CITATION/NAMING: mechanical fixed process
    conventions from the skeleton (overridable with --set when a repo's own
    convention differs). PROMISE_CHECKLIST/TEST_PATHS/TEST_FRAMEWORK/
    CONVENTIONS/FIXTURES/STYLE_PATHS or STYLE_SAMPLE: judgement —
    the checklist's concrete assertions, where the test file lands, the
    repo's own verified conventions and a real existing test to match — none
    of this is derivable from the dossier or the contract alone, so all
    become @@FILL unless given with --set. SUPPORT_PATHS/SUPPORT/
    SHARED_IDIOM/DELIVERY_CHANGE: optional judgement, included only when
    --set names them. VOCABULARY: add_standards (the glossary, else `none`)."""
    sets, host = ctx["sets"], ctx["host"]
    contract_text = contract_text_for(ctx)
    fields: dict[str, Field] = {
        "CONTRACT": Field("CONTRACT", contract_text, block=True),
        "CONTRACT_HASH": Field("CONTRACT_HASH", contract_hash(contract_text)),
        "PROMISE_CHECKLIST": Field("PROMISE_CHECKLIST", placeholder(
            "PROMISE_CHECKLIST", "one line per member per category, the concrete "
            "assertion (never a topic), [whole-value]/[member] tags on lines that "
            "state the whole result — references/formats/dossier.md, the "
            "observability checklist"), block=True),
        "TEST_PATHS": Field("TEST_PATHS", placeholder(
            "TEST_PATHS", "the absolute path this author writes, inside the base "
            "worktree, per the Phase 3 split")),
        "TEST_FRAMEWORK": Field("TEST_FRAMEWORK", placeholder(
            "TEST_FRAMEWORK", "the framework, assertion style, and the exact command "
            "that runs this file's suite")),
        "MAX_SINGLE_EDIT": Field("MAX_SINGLE_EDIT", MAX_SINGLE_EDIT_DEFAULT),
        "CITATION": Field("CITATION", CITATION_DEFAULT, block=True),
        "CONVENTIONS": Field("CONVENTIONS", placeholder(
            "CONVENTIONS", "repo facts a blind author cannot discover — derives to "
            "add, spelling-checker tokens, id shapes — each verified against the "
            "repo itself"), block=True),
        "NAMING": Field("NAMING", NAMING_DEFAULT),
        "TEST_FORM_RULES": Field("TEST_FORM_RULES", test_form_rules(ctx["root"]), block=True),
        "PROPERTY_LIBRARY": Field("PROPERTY_LIBRARY", property_library(ctx["root"])),
        "VOCABULARY": Field("VOCABULARY", "none"),
        "FIXTURES": Field("FIXTURES", placeholder(
            "FIXTURES", "how to build every value the checklist's assertions "
            "construct or call"), block=True),
    }
    fields["STYLE_SAMPLE"] = Field("STYLE_SAMPLE", placeholder(
        "STYLE_SAMPLE", "one existing test from this repo, pasted verbatim"), block=True)
    add_standards(ctx, fields, "unit-test-author", staged=True)

    apply_overrides(fields, sets, blocks={
        "CONTRACT", "PROMISE_CHECKLIST", "CONVENTIONS", "FIXTURES", "STYLE_SAMPLE",
        "SUPPORT", "SHARED_IDIOM", "SEAM_FACTS", "DELIVERY_CHANGE", "CITATION", "FAILURES", "CORRECTION",
        "CENSUS", "TEST_FORM_RULES",
    })
    staged_types = add_referenced_types(ctx, fields, contract_text)
    add_private_sources(ctx, fields, staged_types + add_collaborators(ctx, fields))
    if "FAILURES" in fields and not is_placeholder(fields["FAILURES"].value) \
            and "BASELINE_COUNTS_FROM" not in fields:
        fields["BASELINE_COUNTS_FROM"] = Field("BASELINE_COUNTS_FROM", placeholder(
            "BASELINE_COUNTS_FROM", "the sha the FAILURES counts were taken at, or "
            "`pre-change tree re-run` — never an earlier phase's numbers"))
    # #392: under Claude Code the author now has Edit, so a correction or census round on an existing
    # test file is a run of scoped in-place edits under the default cap; the #361 whole-file cap
    # raise (one Write of a long file) is gone.
    order = ["CONTRACT", "PROMISE_CHECKLIST", "TEST_PATHS", "TEST_FRAMEWORK",
             "MAX_SINGLE_EDIT", "CITATION", "COMMENT_RULE", "CONVENTIONS",
             "STYLE_PATHS", "STYLE_SAMPLE", "SUPPORT_PATHS", "SUPPORT",
             "NAMING", "STANDARDS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "TEST_FORM_RULES", "PROPERTY_LIBRARY", "VOCABULARY", "FIXTURES",
             "SHARED_IDIOM", "SEAM_FACTS", "DELIVERY_CHANGE", "FAILURES", "CORRECTION", "CENSUS",
             "BASELINE_COUNTS_FROM", "CONTRACT_HASH"]
    return ordered(fields, order)


# The test families of shared/blind-read.ts `BLIND_READ_DIRS` (without .agent-staging), plus the
# usual test file names. A path in one of them is a test, never an implementation file.
TEST_DIR_SEGMENTS = {"tests", "test", "__tests__", "spec", "test-support", "testing"}
TEST_FILE_RE = re.compile(r"(^test_.*\.py$|_test\.[A-Za-z]+$|\.(test|spec)\.[A-Za-z]+$|Tests?\.cs$)")


def is_test_path(rel: str, root: str | None = None) -> bool:
    """True for a repo-relative path in a test family, with a test file name, or (when `root` is
    given) inside a .NET test project (check_payload.py `in_test_project`)."""
    parts = rel.replace("\\", "/").split("/")
    if any(seg in TEST_DIR_SEGMENTS for seg in parts[:-1]) or TEST_FILE_RE.search(parts[-1]):
        return True
    return bool(root) and cp.in_test_project(os.path.join(root, rel))


def own_test_paths(value: str, root: str) -> list[str]:
    """#418: the repo-relative entries of a payload's own TEST_PATHS (a trailing
    `/` marks a directory), for the seal to leave out."""
    out = []
    for token in re.split(r"[,\n]", value):
        token = token.strip()
        if not token or token.startswith(("#", "@@")):
            continue
        rel = os.path.relpath(token, root) if os.path.isabs(token) else os.path.normpath(token)
        out.append(rel + "/" if token.endswith("/") else rel)
    return out


def is_own_path(path: str, own: list[str]) -> bool:
    return any(path == o or (o.endswith("/") and path.startswith(o)) for o in own)


TEST_ROW_RE = re.compile(r"^(ut|it|ft|st|fl|flow|stack)\b|\b(unit|integration|flow|stack|shell)[ -]?tests?\b",
                         re.IGNORECASE)


def section_body_owned(payload: str) -> str:
    """The OWNED_PATHS field's text of a composed payload (selftest aid)."""
    m = re.search(r"^OWNED_PATHS:(.*?)(?=^[A-Z_]+:)", payload, re.S | re.M)
    return m.group(1) if m else ""


def is_test_package(name: str) -> bool:
    """#524: a `## Work packages` row of a test author (UT, IT, flow, stack)."""
    return bool(TEST_ROW_RE.search(name.strip()))


def write_sealed_paths(staging: str, dossier_text: str, contract_paths: list[str],
                       own_tests: list[str] = ()) -> None:
    """The files the integration test author's hook refuses to Read or Edit
    (shared/blind-read.ts `sealedRead`): every work package's implementation
    paths plus the --contract-paths files, one repo-relative path per line.
    A test file a work package lists is never sealed: it is the file the author
    may have to extend (W-173.Q2), and neither is any path in the payload's own
    TEST_PATHS (#418: `own_tests`, repo-relative, a trailing `/` a directory).
    #524: nor is any path a test-author row of the wave owns (the sealed file
    is shared by every concurrent author); only implementation paths seal.
    Rewritten on each compose."""
    root = os.path.dirname(staging)
    sealed: list[str] = []
    rows = [c for c in work_packages(dossier_text) if len(c) >= 2]
    wave_tests = list(own_tests)
    for cells in rows:
        if is_test_package(cells[0]):
            wave_tests += [p.strip().strip("`") for p in cells[1].split(",") if p.strip()]
    for cells in rows:
        if is_test_package(cells[0]):
            continue
        for p in cells[1].split(","):
            p = p.strip().strip("`")
            if p and p not in sealed and not is_test_path(p, root) and not is_own_path(p, wave_tests):
                sealed.append(p)
    for p in contract_paths:
        if p not in sealed and not is_own_path(p, wave_tests):
            sealed.append(p)
    with open(os.path.join(staging, "sealed-paths.txt"), "w", encoding="utf-8") as fh:
        fh.write("# sealed: implementation files the integration test author may not Read or Edit "
                 "(its payload's CONTRACT holds the signatures); written by compose_payloads.py\n")
        fh.write("".join(p + "\n" for p in sealed))


IT_TAG = re.compile(r"\[IT\]")


def integration_checklist(ctx: dict, dossier_id: str) -> str:
    """#533 #486: the PROMISE_CHECKLIST an integration author carries, from
    `.discovery/checklists/<ID>.md` (beside the dossier, or under --root). Every
    line tagged `[IT]` is the integration slice. With no tagged line, a
    test-only change (every contract path inside the payload's own TEST_PATHS,
    or no implementation row in `## Work packages`) hands the author the whole
    checklist: its test file holds the contract members. Otherwise empty."""
    root, sets = ctx["root"], ctx["sets"]
    here = os.path.dirname(os.path.dirname(os.path.abspath(ctx["args"].dossier)))
    text = ""
    for base in (os.path.join(here, "checklists"), os.path.join(root, ".discovery", "checklists")):
        path = os.path.join(base, dossier_id + ".md")
        if os.path.isfile(path):
            text = read_text(path)
            break
    lines = [l.rstrip() for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    tagged = [l for l in lines if IT_TAG.search(l)]
    if tagged:
        return "\n".join(tagged)
    own = own_test_paths(sets.get("TEST_PATHS", ""), root)
    contract = ctx["args"].contract_paths
    rows = [c for c in work_packages(ctx["dossier_text"]) if len(c) >= 2]
    impl_rows = [c for c in rows if not is_test_package(c[0])]
    if lines and ((contract and own and all(is_own_path(p, own) for p in contract)) or not impl_rows):
        return "\n".join(lines)
    return ""


def compose_integration_test_author(ctx: dict) -> list[Field]:
    """WORKTREE_DIR: mechanical, --root. DOSSIER: mechanical — this script
    generates the excerpt itself (`## Problem`, `## Approach`,
    `## Acceptance criteria`, verbatim, nothing else) under
    `.agent-staging/` inside --root and names that file, regenerated fresh
    every run so it can never go stale by construction (the rule in
    `check_payload.py`'s check 11 and `references/payloads/
    integration-test-author.md`). CONTRACT/CONTRACT_HASH: mechanical, pasted
    bytes + hash (this author always has Read, but CONTRACT is still pasted,
    never a path, so the byte-identical rule across the whole fan-out holds
    regardless of host). TEST_PATHS/TEST_FRAMEWORK/HARNESS/STYLE_SAMPLE/
    BOUNDARIES: judgement — which flows get which file, the harness fixture,
    a real style sample, and which boundaries are substituted are all
    decisions only the orchestrator can make; @@FILL unless --set.
    PROMISE_CHECKLIST/SHARED_IDIOM/DELIVERY_CHANGE/SUPPORT_PATHS/SUPPORT/
    FAILURES/CORRECTION: optional, included only when --set names them.
    SUPPORT_DIGEST: mechanical (support_digest.py), the path of
    `.agent-staging/support-digest.md`: signatures and doc comments of the test
    support the author may read, built from sealed-paths.txt; omitted when no
    support file qualifies."""
    root, dossier_text, sets = ctx["root"], ctx["dossier_text"], ctx["sets"]
    fm = ctx["fm"]
    dossier_id = fm.get("id")
    if not dossier_id:
        raise Refusal("dossier front matter has no `id:`")
    staging = os.path.join(root, ".agent-staging")
    os.makedirs(staging, exist_ok=True)
    excerpt_path = os.path.join(staging, "%s.excerpt.md" % dossier_id)
    jira = ticket_key(fm) or ""
    excerpt_text_ = excerpt(dossier_text, ("## Problem", "## Approach", "## Acceptance criteria"))
    # #197: the dossier id is local and gitignored; a test that cites it leaks
    # a planning id into the repo. The ticket key replaces it, or it is dropped.
    excerpt_text_ = re.sub(re.escape(dossier_id), jira, excerpt_text_)
    with open(excerpt_path, "w", encoding="utf-8") as fh:
        fh.write(excerpt_text_)

    own_tests = own_test_paths(sets.get("TEST_PATHS", ""), root)
    write_sealed_paths(staging, dossier_text, ctx["args"].contract_paths, own_tests)
    # The digest is built from the sealed-paths.txt just written (the hook's read policy), so it can
    # never cover a file the author may not read. One text per wave: every compose writes the same
    # bytes, and an unchanged digest is left untouched.
    try:
        support_digest = sdg.write_digest(root, exclude=own_tests)
    except (sdg.Refused, OSError):
        support_digest = None
    contract_text = contract_text_for(ctx)
    fields: dict[str, Field] = {
        "WORKTREE_DIR": Field("WORKTREE_DIR", root),
        "DOSSIER": Field("DOSSIER", excerpt_path),
        "CONTRACT": Field("CONTRACT", contract_text, block=True),
        "TEST_PATHS": Field("TEST_PATHS", placeholder(
            "TEST_PATHS", "one absolute path per flow — the default, not a hint")),
        "TEST_FRAMEWORK": Field("TEST_FRAMEWORK", placeholder(
            "TEST_FRAMEWORK", "the framework and the exact command that runs this "
            "suite")),
        "HARNESS": Field("HARNESS", placeholder(
            "HARNESS", "the fixture that stands up the real app/system and how to "
            "seed it; then `PARSED-FORMS:` lines, one accepted literal for each composed "
            "value (id, slug, cron, decimal text) that this change defines or changes"), block=True),
        "STYLE_SAMPLE": Field("STYLE_SAMPLE", placeholder(
            "STYLE_SAMPLE", "one existing integration test, pasted verbatim"), block=True),
        "CITATION": Field("CITATION", CITATION_DEFAULT + "\n" + (
            "Where a file names its ticket, cite the ticket key `%s`; never a planning id." % jira
            if jira else "Never cite a planning id (a dossier id) in a test file."), block=True),
        "TEST_FORM_RULES": Field("TEST_FORM_RULES", test_form_rules(root), block=True),
        "CI_ENVIRONMENT": Field("CI_ENVIRONMENT", ci_environment(root) or placeholder(
            "CI_ENVIRONMENT", "the services this repo's CI runner has, the skip/opt-out "
            "tokens it sets, and the guard line a stack-backed test opens with — "
            "`services:`/`skip:`/`guard:` lines, or write the repo's "
            ".agent-pipeline/ci-environment.txt; `none` when the tests reach no live "
            "service"), block=True),
        "BOUNDARIES": Field("BOUNDARIES", placeholder(
            "BOUNDARIES", "which two or three seams are substituted (e.g. IClock, an "
            "external API) — everything else runs for real")),
        "CONTRACT_HASH": Field("CONTRACT_HASH", contract_hash(contract_text)),
    }
    if support_digest:
        fields["SUPPORT_DIGEST"] = Field("SUPPORT_DIGEST", support_digest)
    add_standards(ctx, fields, "integration-test-author", staged=True)
    checklist = integration_checklist(ctx, dossier_id)
    if checklist:
        fields["PROMISE_CHECKLIST"] = Field("PROMISE_CHECKLIST", checklist, block=True)
    apply_overrides(fields, sets, blocks={
        "CONTRACT", "HARNESS", "STYLE_SAMPLE", "PROMISE_CHECKLIST", "SHARED_IDIOM", "SEAM_FACTS",
        "DELIVERY_CHANGE", "SUPPORT", "FAILURES", "CORRECTION", "CENSUS", "CITATION",
        "CI_ENVIRONMENT", "TEST_FORM_RULES",
    })
    add_private_sources(ctx, fields, add_referenced_types(ctx, fields, contract_text))
    if "FAILURES" in fields and not is_placeholder(fields["FAILURES"].value) \
            and "BASELINE_COUNTS_FROM" not in fields:
        fields["BASELINE_COUNTS_FROM"] = Field("BASELINE_COUNTS_FROM", placeholder(
            "BASELINE_COUNTS_FROM", "the sha the FAILURES counts were taken at, or "
            "`pre-change tree re-run` — never an earlier phase's numbers"))
    order = ["WORKTREE_DIR", "DOSSIER", "CONTRACT", "PROMISE_CHECKLIST", "TEST_PATHS",
             "TEST_FRAMEWORK", "CITATION", "COMMENT_RULE", "HARNESS", "CI_ENVIRONMENT", "STANDARDS", "REPO_STANDARDS", "REPO_KNOWLEDGE",
             "VOCABULARY", "TEST_FORM_RULES",
             "STYLE_SAMPLE", "SUPPORT_DIGEST", "SUPPORT_PATHS", "SUPPORT",
             "BOUNDARIES", "SHARED_IDIOM", "SEAM_FACTS", "DELIVERY_CHANGE", "FAILURES", "CORRECTION", "CENSUS",
             "CONTRACT_HASH"]
    return ordered(fields, order)


REVIEW_DIFF_SKIP = re.compile(
    r"(^|/)(Cargo\.lock|package-lock\.json|bun\.lockb?|yarn\.lock|poetry\.lock|uv\.lock|packages\.lock\.json)$"
    r"|\.(snap|svg|png|jpg|jpeg|gif|pdf|min\.js|map)$|(^|/)(\.discovery|\.agent-staging|\.agentic)/")
REVIEW_DIFF_TEST = re.compile(r"(^|/)(tests?|__tests__|[^/]*Tests?)/|(^|/)test_[^/]*$|_tests?\.[a-z]+$|\.(test|spec)\.[a-z]+$")


def review_diff(root: str, base: str, only: list[str] | None = None, across: bool = False) -> str:
    """The change a review pass reads, as one file it can read in parts: source
    files first, then tests; lock files, snapshots, images and the pipeline's own records
    left out. It opens with an index (path, added and removed lines, the line range of that
    file's hunks in this file), because a large change cannot be read in one Read. `only`
    keeps these paths, the files of one review shard: a lens that is handed the whole of a
    large change reads a part of it."""
    def git(*argv: str) -> str:
        done = subprocess.run(["git", "-C", root, *argv], capture_output=True, text=True)
        if done.returncode != 0:
            raise ValueError("git %s: %s" % (" ".join(argv[:2]), done.stderr.strip()[:200]))
        return done.stdout
    stat = [l.split("\t") for l in git("diff", "--numstat", "--no-renames", "%s..HEAD" % base).splitlines() if l.count("\t") == 2]
    kept = [(path, added, removed) for added, removed, path in stat if added != "-" and not REVIEW_DIFF_SKIP.search(path)
            and (only is None or path in only)]
    kept.sort(key=lambda row: (bool(REVIEW_DIFF_TEST.search(row[0])), row[0]))
    left_out = len(stat) - len(kept)
    parts = [git("diff", "--no-color", "--no-renames", "%s..HEAD" % base, "--", path) for path, _a, _r in kept]
    head = 4 + len(kept)
    index, at = [], head + 1
    for (path, added, removed), part in zip(kept, parts):
        size = part.count("\n")
        index.append("# %s  +%s -%s  lines %d-%d%s" % (path, added, removed, at, at + size - 1,
                                                      "  (test)" if REVIEW_DIFF_TEST.search(path) else ""))
        at += size
    if across:
        only_title = ("# Change %s..HEAD, the files of every shard: %d of the %d changed files. A test file is in no shard: "
                      "open it in the worktree when a claim depends on it." % (base, len(kept), len(stat)))
    title = only_title if across else ("# Change %s..HEAD: %d files, source first, then tests. %d left out (lock files, snapshots, "
             "images, pipeline records)." % (base, len(kept), left_out) if only is None else
             "# Change %s..HEAD, one review shard: %d of the %d changed files. The other files are another "
             "shard's. A test file is in no shard: open it in the worktree when a claim depends on it."
             % (base, len(kept), len(stat)))
    lines = [title, "# Read a file's hunks with Read offset/limit from the line range below.", "#", *index, "#"]
    return "\n".join(lines) + "\n" + "".join(parts)


def review_shard(spec: str, lens: str = "") -> dict:
    """What `FILE.json:N` of the file `review_shards.py --out` wrote names for the pass LENS: shard N, or, when the
    plan lists LENS under `across`, pass N of that name, which holds the files of every shard."""
    path, _, number = spec.rpartition(":")
    if not path or not number.isdigit():
        raise Refusal("--review-shard takes FILE.json:N: the file review_shards.py --out wrote, and the shard number")
    try:
        with open(path, encoding="utf-8") as fh:
            whole = json.load(fh)
        shards = whole["shards"]
        across = [p for p in whole.get("across", []) if p["lens"] == lens]
        if lens in _load("review_shards").ACROSS:
            found = [{"n": p["n"], "across": True, "files": [f for shard in shards for f in shard["files"]],
                      "sets": p["sets"], "passes": {lens: p["sets"]}, "journeys": [str(j) for j in p["journeys"]]}
                     for p in across if p["n"] == int(number)]
        else:
            found = [shard for shard in shards if shard["n"] == int(number)]
        for shard in found:
            shard["files"] = [{"path": str(f["path"]), "gui": bool(f.get("gui")), "why": str(f.get("why") or "")} for f in shard["files"]]
            # Set by a delta plan only (`--delta`): its callers and callees, and its diff file.
            shard["locations"] = [str(line) for line in shard.get("locations", [])]
            shard["diff"] = str(shard.get("diff") or "")
            shard["sets"] = [str(name) for name in shard.get("sets", [])]
            shard["passes"] = {str(lens): [str(name) for name in names] for lens, names in shard.get("passes", {}).items()}
            # The id of the plan the shard is a part of: the payload's SCOPE names it, so the lens return counts
            # for that plan only (review_shards.coverage).
            shard["plan"] = str(whole.get("id") or "")
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise Refusal("--review-shard: %s is not a file review_shards.py --out wrote (%s)" % (path, err))
    if not found:
        if lens in _load("review_shards").ACROSS:
            raise Refusal("--review-shard: %s has no `%s` pass %s over the whole change (its `across` list has %d of them)"
                          % (path, lens, number, len(across)))
        raise Refusal("--review-shard: %s has no shard %s (it has %d)" % (path, number, len(shards)))
    if found[0]["diff"] and not os.path.isfile(found[0]["diff"]):
        raise Refusal("--review-shard: the diff file of this delta shard is gone (%s): run review_shards.py --delta again" % found[0]["diff"])
    return found[0]


def line_ranges(numbers: set[int], limit: int = 8) -> str:
    """`12-40, 88`: the numbers as ranges, two ranges at most three lines apart joined, the first LIMIT shown."""
    spans: list[list[int]] = []
    for n in sorted(numbers):
        if spans and n - spans[-1][1] <= 4:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    shown = ", ".join(str(a) if a == b else "%d-%d" % (a, b) for a, b in spans[:limit])
    return shown + (", +%d more" % (len(spans) - limit) if len(spans) > limit else "")


def shard_scope(root: str, base: str, shard: dict, paths: list[str], extra: list[str]) -> str:
    """The SCOPE of one shard: every one of PATHS with the lines the range wrote there, then the
    EXTRA locations (direct callers the orchestrator adds). Locations only, never a hunk. A shard of a
    delta names why each file is in it, and its own callers and callees."""
    header = _load("review_shards").scope_header(shard["n"], plan=shard.get("plan", ""), across=bool(shard.get("across")))
    if shard.get("across"):
        return "\n".join([header, "  every file CONTEXT_MAP `## Scope files` lists under a shard, on the lines it names there",
                          *("  " + line.strip() for line in extra), "Change requests must stay inside it."])
    if shard.get("diff"):
        why = {f["path"]: f["why"] for f in shard["files"]}
        label = {"conflict": "conflicted in the merge", "both": "changed on both sides of the merge",
                 "edit": "edited by hand in the merge",
                 "range": "changed in the new commits"}
        lines = [header, *("  %s (%s)" % (path, label[why[path]]) for path in paths if why[path] in label)]
        lines.extend("  " + line.strip() for line in [*shard["locations"], *extra])
        lines.append("Change requests must stay inside it.")
        return "\n".join(lines)
    signals = _load("review_signals")
    try:
        _all, added = signals.added_lines(root, base, "HEAD")
        new = set(signals.git(root, "diff", "--name-only", "--no-renames", "--diff-filter=A", "%s..HEAD" % base).split("\n"))
    except ValueError as err:
        raise Refusal("review_signals: %s" % err)
    lines = [header]
    for path in paths:
        if path in new:
            lines.append("  %s (new file)" % path)
        elif added.get(path):
            lines.append("  %s :: lines %s (changed)" % (path, line_ranges(added[path])))
        else:
            lines.append("  %s (changed: lines removed only)" % path)
    lines.extend("  " + line.strip() for line in extra)
    lines.append("Change requests must stay inside it.")
    return "\n".join(lines)


def rest_scope(root: str, shard: dict, lens: str, value: str, log: str) -> tuple[str, list[str]]:
    """The SCOPE of a rest pass, and the files it names: the locations (VALUE, one per line) that this lens's
    pass on the shard did not reach. Refused unless the build LOG holds such a pass: the first pass of a lens
    on a shard reads the whole shard."""
    shards = _load("review_shards")
    seen = shards.passes(log, shard.get("plan", "")).get((lens, shard["n"]))
    if not seen or seen["done"] or seen["partial"] is None:
        raise Refusal("--scope-rest: the build log has no %s pass on shard %d that left locations unread (a `REVIEW-LENS: r<n> %s s%d — "
                      "..., <k> unreached` line with k above 0%s). The first pass of a lens on a shard reads the whole shard: "
                      "compose it with --review-shard alone" % (lens, shard["n"], lens, shard["n"],
                                                                "; that pass is complete" if seen and seen["done"] else ""))
    lines, files = [], []
    for raw in value.splitlines():
        line = raw.strip().lstrip("-* ").strip()
        if not line:
            continue
        token = re.sub(r":\d+(?:-\d+)?$", "", line.split()[0].strip("`,;"))
        if not os.path.isfile(os.path.join(root, token)):
            raise Refusal("--scope-rest: `%s` names no file of the worktree. Copy the locations of the return's `unreached` list, one "
                          "per line; when that list names no location, run the whole shard again with --review-shard alone" % line[:120])
        lines.append("  " + line)
        files.append(token)
    if not lines:
        raise Refusal("--scope-rest needs the unreached locations in --set SCOPE, one per line")
    return "\n".join([shards.scope_header(shard["n"], rest=True, plan=shard.get("plan", ""), across=bool(shard.get("across"))), *lines,
                      "Change requests must stay inside it."]), list(dict.fromkeys(files))


# Every lens of the reviewer. `plan`, `tests` and `proof` each have a file under references/reviewer-lenses/.
# The passes over product code (`review_shards.PASS_LENSES`: `defects`, `reuse`, ...) share one, `code.md`:
# a pass is a reviewer with a focus, the question sets it must answer.
PASS_LENSES = tuple(_load("review_shards").PASS_LENSES)
REVIEW_LENSES = ("plan", *PASS_LENSES, "tests", "proof")


def question_sets(value: str | None, shard: dict | None, lens: str, log: str = "", depth: str = "standard") -> list[str]:
    """The question sets of one pass over product code: `--set QUESTION_SETS=...` when given, else what the shard
    plan names for this pass, else the sets of the pass that are due on every change, in the layout LOG's plan
    line or DEPTH names (a check round, a fix with a hand-written SCOPE). Refused on an unknown name, so a typed set is never silently skipped."""
    shards = _load("review_shards")
    if value:
        names = value.replace(",", " ").split()
    elif shard:
        names = list(shard.get("passes", {}).get(lens, []))
        if not names:
            raise Refusal("shard %d of the plan has no pass `%s` (its passes: %s): compose the pass the plan names"
                          % (shard["n"], lens, ", ".join(shard.get("passes", {})) or "none"))
    else:
        names = list(shards.unsharded_sets(lens, log, depth))
    bad = [n for n in names if n not in shards.ALL_SETS]
    if bad or not names:
        raise Refusal("QUESTION_SETS: %s; a set is one of %s" % (", ".join(bad) or "empty", ", ".join(shards.ALL_SETS)))
    return [n for n in shards.ALL_SETS if n in names]


# The characters of `## Problem` and of `## Approach` a pass gets inline as `BRIEF`.
BRIEF_BUDGET = 1200
BRIEF_JOURNEYS = 16
PAGE_TEXT_CAP = 40
# The characters of one `REUSE:` line and of one journey a pass gets inline.
REUSE_LINE_CAP = 500
JOURNEY_CAP = 1000


def optional_section(dossier: str, heading: str) -> str:
    """The body of HEADING in DOSSIER, `` when it has no such section."""
    title = heading.lstrip("#").strip().lower()
    if not any(found.strip("`").lower() == title for _i, _level, found in de.headings(dossier.split("\n"))):
        return ""
    return section_body(dossier, heading)


def first_paragraphs(text: str, budget: int = BRIEF_BUDGET) -> str:
    """The first paragraphs of TEXT, whole ones up to BUDGET characters; the first is cut when it alone is longer.
    Headings, tables, fenced blocks, comments and `REUSE:` lines are left out."""
    text = re.sub(r"^```.*?^```[ \t]*$|<!--.*?-->", "", text, flags=re.M | re.S)
    kept: list[str] = []
    used = 0
    for block in re.split(r"\n[ \t]*\n", text):
        block = "\n".join(line for line in block.split("\n")
                          if not line.lstrip().startswith(("#", "|")) and not re.match(r"\s*(?:[-*]\s+)?REUSE:", line)).strip()
        if not block:
            continue
        if len(block) > budget - used:
            if not kept:
                kept.append(block[:budget].rsplit(" ", 1)[0] + " ...")
            break
        kept.append(block)
        used += len(block)
    return "\n\n".join(kept)


def feature_brief(dossier: str) -> str:
    """What the change is for, in the dossier's own words: the start of its problem and approach, and its journeys."""
    parts = []
    for title, heading in (("Problem", "## Problem"), ("Approach", "## Approach")):
        body = first_paragraphs(optional_section(dossier, heading))
        if body:
            parts.append("%s:\n%s" % (title, body))
    listed = _load("review_shards").journeys(dossier)
    if listed:
        rows = ["- " + j[:300] for j in listed[:BRIEF_JOURNEYS]]
        if len(listed) > BRIEF_JOURNEYS:
            rows.append("- and %d more in DOSSIER" % (len(listed) - BRIEF_JOURNEYS))
        parts.append("Journeys:\n" + "\n".join(rows))
    return "\n\n".join(parts) or "none: the dossier states no problem, approach or journey"


def reuse_lines(dossier: str) -> str:
    """The dossier's `REUSE:` lines: what planning found to use or extend, and what it searched for in vain."""
    found = [line.strip().lstrip("-* ")[:REUSE_LINE_CAP] for line in dossier_minus_build_log(dossier).split("\n")
             if re.match(r"\s*(?:[-*]\s+)?REUSE:", line)]
    return "\n".join(found[:PAGE_TEXT_CAP]) or "none"


def page_texts(root: str, dossier_id: str, journeys: list[str]) -> str:
    """The saved page texts of the `after` captures for JOURNEYS: the flows whose name holds a journey's id
    (`j1-...`), or every flow when a journey has none such or none is listed. `` without captures."""
    import proof_run
    bundle = os.path.join(proof_run.proofs_dir(root, dossier_id), "after")
    try:
        with open(os.path.join(bundle, "manifest.json"), encoding="utf-8") as fh:
            files = json.load(fh)["files"]
    except (OSError, ValueError, KeyError):
        return ""
    shots: dict[tuple, dict] = {}
    for entry in files:
        if entry.get("kind") == "image" and entry.get("text") and os.path.isfile(os.path.join(bundle, entry["text"])):
            shots.setdefault((entry.get("flow"), entry.get("shot")), entry)
    rows = list(shots.values())
    ids = [m.group(1).lower() if m else "" for m in (re.match(r"[\W_]*([A-Za-z]+\d+)(?![A-Za-z0-9])", j) for j in journeys)]
    mine = [[e for e in rows if ident in re.split(r"[-_]", str(e.get("flow")).lower())] for ident in ids]
    if mine and all(mine):
        rows = [e for e in rows if any(e in group for group in mine)]
    out = ["flow %s, criterion %s: %s" % (e.get("flow"), e.get("criterion"), os.path.join(bundle, e["text"]))
           for e in rows[:PAGE_TEXT_CAP]]
    if len(rows) > PAGE_TEXT_CAP:
        out.append("%d more in %s" % (len(rows) - PAGE_TEXT_CAP, os.path.join(bundle, "manifest.json")))
    return "\n".join(out)


# The characters of all sibling branches' changes a reuse question is handed, shared evenly, and of one diff line.
SIBLING_BUDGET = 200_000
SIBLING_LINE_CAP = 500


def sibling_changes(root: str, dossier_text: str) -> str:
    """What the in-flight sibling dossiers' branches add, as one diff to search: the product files each changed since
    it forked from HEAD. `` when no sibling branch holds any."""
    import rf_exports
    shards = _load("review_shards")

    def git(*argv: str) -> str:
        done = subprocess.run(["git", "-C", root, *argv], capture_output=True, text=True, errors="replace")
        return done.stdout if done.returncode == 0 else ""

    parts = []
    for other in sorted(rf_exports.sibling_dossiers(root, dossier_text), key=lambda d: d["id"]):
        ref = rf_exports.resolve(root, other["branch"])
        fork = git("merge-base", "HEAD", ref).strip() if ref else ""
        if not fork or fork == ref:  # no such branch, or one HEAD already holds
            continue
        paths = [p for p in git("diff", "--name-only", "--diff-filter=d", "%s..%s" % (fork, ref)).splitlines()
                 if not shards.left_out_reason(p)]
        if not paths:
            continue
        lines = [line[:SIBLING_LINE_CAP]
                 for line in git("diff", "--no-color", "%s..%s" % (fork, ref), "--", *paths).splitlines()]
        parts.append("# %s, branch %s\n%s\n" % (other["id"], other["branch"], "\n".join(lines)))
    share = SIBLING_BUDGET // max(len(parts), 1)
    return "".join(p if len(p) <= share else "%s\n# cut after %d characters of %d\n" % (p[:share], share, len(p))
                   for p in parts)


def adr_index_path(root: str) -> str:
    """The ADR index: `index.md`, in any case, in the repository profile's `adr.dir` (default `docs/adr`).
    The default path when the folder holds none, so the caller's file test gives `none`."""
    folder = os.path.join(root, load_profile(root)["adr"]["dir"])
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    return os.path.join(folder, next((n for n in names if n.lower() == "index.md"), "index.md"))


def plan_product_fields(root: str, dossier: str, reader: str) -> dict[str, Field]:
    """The `LENS: plan` product-coherence fields (/plan Phase 7): the product model and the ADR index
    when they exist (`none` otherwise), the dossiers `plan_flow.py overlap` finds, one path per line,
    and the reader. The four are facts of the tree; only the reader is the orchestrator's call."""
    if reader not in ("first", "second"):
        raise Refusal("READER is first or second, not %r" % reader)
    model = os.path.join(root, _load("review_context").model_rel(root))
    index = adr_index_path(root)
    plan_flow = _load("plan_flow")
    found = io.StringIO()
    try:
        with contextlib.redirect_stdout(found):
            plan_flow.cmd_overlap(argparse.Namespace(root=root, dossier=dossier, files=None, terms=None))
    except plan_flow.Fail as err:
        raise Refusal("plan_flow overlap: %s" % err)
    related: list[str] = []
    for line in found.getvalue().splitlines():
        hit = re.match(r"(?:file|concept|deferred) (\S+) \(", line)
        if not hit:
            continue
        try:
            path = os.path.abspath(plan_flow.resolve(root, hit.group(1)))
        except plan_flow.Fail:
            continue  # a deferred-ledger row names no dossier
        if path not in related:
            related.append(path)
    return {
        "PRODUCT_MODEL": Field("PRODUCT_MODEL", model if os.path.isfile(model) else "none"),
        "ADR_INDEX": Field("ADR_INDEX", index if os.path.isfile(index) else "none"),
        "RELATED_DOSSIERS": Field("RELATED_DOSSIERS", "\n".join(related) or "none", block=True),
        "READER": Field("READER", reader),
    }


RULING_LINE = re.compile(r"^\W*(?:ARBITRATION|OWNER-RULING|PROVISIONAL-RULING)\b")


def logged_rulings(dossier_text: str) -> str:
    """ARBITRATIONS from the build log: every ruling line the run wrote, in order, or `none`.
    Asking for it is the decision that `none` is right when the log holds no ruling."""
    lines = [l.rstrip() for l in section_body(dossier_text, "## Build log").splitlines() if RULING_LINE.match(l)]
    return "\n".join(lines) or "none"


def run_evidence_digest(log: str, root: str) -> str:
    """RUN_EVIDENCE from a run_tests.py log: its digest body, never the raw log. A pass sees a green run only."""
    path = log if os.path.isabs(log) else os.path.join(root, log)
    if not os.path.isfile(path):
        raise Refusal("--run-evidence-from log not found: %s" % path)
    _kind, _totals, failures = _load("run_tests").parse_log(read_text(path))
    if failures:
        raise Refusal("--run-evidence-from %s holds %d failing test(s): a reviewer gets the green run" % (log, len(failures)))
    return failures_digest(log, root)


def compose_reviewer(ctx: dict) -> list[Field]:
    """LENS: pure judgement at the CLI level — there is no safe default, so
    it must arrive via --set LENS=... or the payload cannot be composed at
    all (refused, exit 1) since every other required field depends on it.
    WORKTREE_DIR: mechanical, --root. STANDARDS: mechanical, --plugin-root.
    ROUND: mechanical, default `1`. DOSSIER (LENS=plan): mechanical — the
    whole live dossier with `## Build log` excised, generated under
    `.agent-staging/` (a Read with no limit returns the whole file
    otherwise — `references/payloads/reviewer.md`). CRITERIA: mechanical,
    the whole `## Acceptance criteria` section verbatim. CONTRACT
    (a pass and `tests`): mechanical, the dossier's `## Contract` verbatim — never the
    contract files, which hold the merged implementation by then. ARBITRATIONS: judgement, never
    defaulted — the rulings accumulate across rounds, so `none` must be a
    decision, not a default. SCOPE/RUN_EVIDENCE/RULES/CONTEXT_DOCS/PRIOR_CRS: pure
    judgement — the blast radius, the green run's output, the resolved OCR
    rules, and which doc is relevant are all decisions only the
    orchestrator makes; @@FILL unless --set. A pass lens (LENS=defects,
    LENS=journey, ...) is one reviewer of the change with a focus. QUESTION_SETS,
    SCOPE, DIFF and SIGNALS are mechanical with --review-shard and
    --review-base."""
    root, dossier_text, args, sets = ctx["root"], ctx["dossier_text"], ctx["args"], ctx["sets"]
    lens = sets.get("LENS")
    if lens not in REVIEW_LENSES:
        raise Refusal("reviewer needs --set LENS=" + "|".join(REVIEW_LENSES))
    if args.review_base:
        # After a mid-run sync the range from the baseline also holds the target's merged changes.
        args.review_base = _load("review_signals").change_base(
            root, args.review_base, "HEAD", section_body(dossier_text, "## Build log"))

    fields: dict[str, Field] = {
        "LENS": Field("LENS", lens),
        "WORKTREE_DIR": Field("WORKTREE_DIR", root),
        "ROUND": Field("ROUND", sets.get("ROUND", "1")),
        # The lens's own instructions live in a file, so a spawn carries only its lens.
        "LENS_DOC": Field("LENS_DOC", os.path.join(
            ctx["plugin_root"], "references", "reviewer-lenses", ("code" if lens in PASS_LENSES else lens) + ".md")),
    }
    if lens == "plan":
        staging = os.path.join(root, ".agent-staging")
        os.makedirs(staging, exist_ok=True)
        dossier_id = ctx["fm"].get("id", "dossier")
        copy_path = os.path.join(staging, "%s.plan-copy.md" % dossier_id)
        with open(copy_path, "w", encoding="utf-8") as fh:
            fh.write(dossier_minus_build_log(dossier_text))
        fields["DOSSIER"] = Field("DOSSIER", copy_path)
        fields["CRITERIA"] = Field("CRITERIA", section_body(dossier_text, "## Acceptance criteria"), block=True)
        fields["CONTEXT_DOCS"] = Field("CONTEXT_DOCS", placeholder(
            "CONTEXT_DOCS", "the ADR(s) this plan should be checked against, if any"))
        fields.update(plan_product_fields(root, args.dossier, sets.get("READER", "first")))
    elif lens == "proof":
        # The proof lens sees captures and criteria, never the code or the change
        # (references/reviewer-lenses/proof.md). DATA_CHECK is the profile's level.
        fields["CRITERIA"] = Field("CRITERIA", section_body(dossier_text, "## Acceptance criteria"), block=True)
        fields["CAPTURES"] = Field("CAPTURES", sets.get("CAPTURES") or placeholder(
            "CAPTURES", "the after bundle's manifest.json (proof_run.py capture --phase after)"))
        if re.search(r"^## Proof scenario\s*$", dossier_text, re.M):
            fields["SCENARIO"] = Field("SCENARIO", section_body(dossier_text, "## Proof scenario"), block=True)
        if sets.get("BEFORE"):
            fields["BEFORE"] = Field("BEFORE", sets["BEFORE"])
        level = sets.get("DATA_CHECK")
        if not level:
            try:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                import repo_profile
                level = repo_profile.load(root)["proofs"]["data_check"]
            except Exception as err:  # a broken profile stops the session start; here it is a refusal
                raise Refusal("proof lens: the repository profile does not load: %s" % err)
        fields["DATA_CHECK"] = Field("DATA_CHECK", level)
    else:
        contract_text = dossier_contract(dossier_text, args, "a reviewer's pass")
        scope_hint = ("the test files this build added or changed, each with its "
                      "FLAKE-RISK marked lines and any test STABILITY saw flip — never a diff"
                      if lens == "tests" else
                      "the blast radius as a location list (file :: member (changed) "
                      "/ (direct caller, unchanged)); the change itself is the DIFF file")
        fields["SCOPE"] = Field("SCOPE", placeholder("SCOPE", scope_hint), block=True)
        # One shard of a change (review_shards.py): SCOPE, SIGNALS and DIFF hold that shard's files
        # only, and SCOPE is written here, complete by construction: a file it leaves out is read
        # by nobody. The first line of that SCOPE is what makes the return count for the shard
        # (review_shards.lens_line), so it is never written by hand.
        shard, shard_all = None, None
        extra = list(getattr(args, "scope_add", None) or [])
        rest = bool(getattr(args, "scope_rest", False))
        if getattr(args, "review_shard", None):
            shard = review_shard(args.review_shard, lens)
            if lens == "tests":
                raise Refusal("--review-shard: the tests lens is not sharded; its SCOPE is the build's test files")
            if not args.review_base:
                raise Refusal("--review-shard needs --review-base: the shard's lines are read from that range")
            shard_all = [f["path"] for f in shard["files"]]
            mine = list(shard_all)
            if rest:
                if extra:
                    raise Refusal("--scope-add goes with a whole shard; with --scope-rest write every location in --set SCOPE")
                # A rest pass: the locations a part-read pass left, named by the orchestrator from the return.
                sets["SCOPE"], shard_all = rest_scope(root, shard, lens, sets.get("SCOPE", ""), section_body(dossier_text, "## Build log"))
            elif "SCOPE" in sets:
                raise Refusal("with --review-shard the shard fills SCOPE: every file of shard %d, with the lines the change wrote. "
                              "Add a direct caller with --scope-add. After a pass that left locations unread, compose the "
                              "follow-up with --scope-rest and --set SCOPE=<those locations>" % shard["n"])
            else:
                fields["SCOPE"] = Field("SCOPE", shard_scope(root, args.review_base, shard, mine, extra), block=True)
        elif extra or rest:
            raise Refusal("%s needs --review-shard: it %s" % (
                ("--scope-add", "adds locations to the SCOPE a shard fills") if extra else
                ("--scope-rest", "names the locations a lens did not reach on one shard")))
        fields["CONTRACT"] = Field("CONTRACT", contract_text, block=True)
        if getattr(args, "run_evidence_from", None):
            if "RUN_EVIDENCE" in sets:
                raise Refusal("RUN_EVIDENCE is given twice: --set and --run-evidence-from")
            fields["RUN_EVIDENCE"] = Field("RUN_EVIDENCE", run_evidence_digest(args.run_evidence_from, root), block=True)
        else:
            fields["RUN_EVIDENCE"] = Field("RUN_EVIDENCE", placeholder(
                "RUN_EVIDENCE", "the green run's digest: --run-evidence-from <run_tests log>"), block=True)
        fields["CRITERIA"] = Field("CRITERIA", section_body(dossier_text, "## Acceptance criteria"), block=True)
        fields["RULES"] = Field("RULES", placeholder(
            "RULES", "the resolved OCR checklist for the files in SCOPE, or `none`"), block=True)
        fields["CONTEXT_DOCS"] = Field("CONTEXT_DOCS", placeholder(
            "CONTEXT_DOCS", "the ADR(s) relevant to these files, if any"))
        # What the change is for: the dossier without its build log and without the contract body
        # (CONTRACT has it), as a path. The problem and the non-goals bound a change request.
        staging = os.path.join(root, ".agent-staging")
        os.makedirs(staging, exist_ok=True)
        dossier_id = ctx["fm"].get("id", "dossier")
        copy_path = os.path.join(staging, "%s.review-copy.md" % dossier_id)
        with open(copy_path, "w", encoding="utf-8") as fh:
            fh.write(dossier_for_review(dossier_text))
        fields["DOSSIER"] = Field("DOSSIER", copy_path)
        across = bool(shard and shard.get("across"))
        if lens in PASS_LENSES:
            fields["BRIEF"] = Field("BRIEF", feature_brief(dossier_text), block=True)
            sets_due = pass_sets(lens)
            if across and "journey" in sets_due:
                listed = shard["journeys"]
                fields["JOURNEY"] = Field("JOURNEY", "\n".join(j[:JOURNEY_CAP] for j in listed) or "none listed: the acceptance criteria as a whole", block=True)
                if optional_section(dossier_text, "## Proof scenario"):
                    fields["SCENARIO"] = Field("SCENARIO", optional_section(dossier_text, "## Proof scenario"), block=True)
                texts = page_texts(root, dossier_id, listed)
                if texts:
                    fields["PAGE_TEXTS"] = Field("PAGE_TEXTS", texts, block=True)
            if across and "simplicity" in sets_due:
                fields["REUSE"] = Field("REUSE", reuse_lines(dossier_text), block=True)
                theirs = sibling_changes(root, dossier_text)
                if theirs:
                    fields["SIBLINGS"] = Field("SIBLINGS", stage_text(root, "%s.review.siblings.diff" % dossier_id, theirs))
        # Mechanical with --review-base: the context map (pointers to the diagrams, product
        # model sections, learned rules and earlier rulings on the scope files), written once
        # per sweep and reused by every pass and round while the scope files stay the same.
        if args.review_base:
            try:
                plan_file = getattr(args, "review_shard", None)
                map_path, _summary = _load("review_context").build(
                    root, os.path.abspath(args.dossier), args.review_base, "HEAD", None, None,
                    shards_file=plan_file.rpartition(":")[0] if plan_file else None)
            except (OSError, ValueError) as err:
                raise Refusal("review_context: %s" % err)
            fields["CONTEXT_MAP"] = Field("CONTEXT_MAP", map_path)
        else:
            fields["CONTEXT_MAP"] = Field("CONTEXT_MAP", placeholder(
                "CONTEXT_MAP", "the file review_context.py wrote for this sweep, or pass --review-base"))
        if lens in PASS_LENSES:
            if shard and "QUESTION_SETS" in sets:
                raise Refusal("with --review-shard the shard plan names the question sets (review_shards.py: `passes` of shard %d); "
                              "drop --set QUESTION_SETS" % shard["n"])
            due = question_sets(sets.pop("QUESTION_SETS", None), shard, lens,
                                optional_section(dossier_text, "## Build log"), _load("review_shards").layout_name(root))
            fields["QUESTION_SETS"] = Field("QUESTION_SETS", " ".join(due))
            # The change of this part. The diff is a file, never payload text: it can be large.
            if shard and shard.get("diff"):
                fields["DIFF"] = Field("DIFF", shard["diff"])   # a delta: the resolution of a merge, or the new commits
            elif args.review_base:
                part = "" if not shard else (".%s%d" % (lens, shard["n"]) if across else ".s%d" % shard["n"])
                diff_path = os.path.join(staging, "%s.review%s.diff" % (dossier_id, part))
                try:
                    text = review_diff(root, args.review_base, shard_all, across)
                except ValueError as err:
                    raise Refusal(str(err))
                with open(diff_path, "w", encoding="utf-8") as fh:
                    fh.write(text)
                fields["DIFF"] = Field("DIFF", diff_path)
            else:
                fields["DIFF"] = Field("DIFF", placeholder(
                    "DIFF", "a file holding `git diff <baseline>..HEAD`, or pass --review-base"))
        if lens in PASS_LENSES:
            # #159: a check round (ROUND > 1 with PRIOR_CRS) carries no SIGNALS —
            # round 1 established them; later rounds review change requests
            # against what round 1 saw. phase-7.md says the same.
            round_value = sets.get("ROUND", "1")
            check_round = round_value.isdigit() and int(round_value) > 1 and "PRIOR_CRS" in sets
            if check_round:
                pass
            # Mechanical: the markers review_signals.py finds on the build's lines, as
            # current-state locations. Without --review-base the field stays @@FILL.
            elif args.review_base:
                signals = _load("review_signals")
                try:
                    marks, sums = signals.report(root, args.review_base, "HEAD", 60,
                                                 set(shard_all) if shard_all is not None else None)
                except ValueError as err:
                    raise Refusal("review_signals: %s" % err)
                block = signals.field_block(marks, sums)
                fields["SIGNALS"] = Field("SIGNALS", "\n".join(l[2:] for l in block.splitlines()[1:]), block=True)
            else:
                fields["SIGNALS"] = Field("SIGNALS", placeholder(
                    "SIGNALS", "review_signals.py --root X --base <baseline> --field, or pass --review-base"), block=True)
        # Never defaulted: the rulings accumulate across rounds and go into
        # every later spawn, so a silent `none` could drop a real one.
        if getattr(args, "arbitrations_from_log", False):
            if "ARBITRATIONS" in sets:
                raise Refusal("ARBITRATIONS is given twice: --set and --arbitrations-from-log")
            fields["ARBITRATIONS"] = Field("ARBITRATIONS", logged_rulings(dossier_text), block=True)
        else:
            fields["ARBITRATIONS"] = Field("ARBITRATIONS", placeholder(
                "ARBITRATIONS", "every Phase 6 ruling so far, one per line, or `none`; or --arbitrations-from-log"), block=True)

    add_standards(ctx, fields, "reviewer:%s" % lens, staged=False)
    apply_overrides(fields, sets, blocks={
        "DOSSIER", "CRITERIA", "SCOPE", "CONTRACT", "RUN_EVIDENCE", "RULES",
        "ARBITRATIONS", "PRIOR_CRS", "SIGNALS", "PACKS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "SCENARIO",
        "BRIEF", "JOURNEY", "PAGE_TEXTS", "REUSE",
    })
    order = ["LENS", "LENS_DOC", "QUESTION_SETS", "BRIEF", "JOURNEY", "PAGE_TEXTS", "REUSE", "SIBLINGS", "DOSSIER", "DIFF", "FINDINGS", "WORKTREE_DIR", "SCOPE", "CONTRACT", "RUN_EVIDENCE",
             "CRITERIA", "STANDARDS", "PACKS", "REPO_STANDARDS", "REPO_KNOWLEDGE", "VOCABULARY", "RULES", "SIGNALS", "CONTEXT_MAP", "CAPTURES", "SCENARIO", "CONTEXT_DOCS",
             "PRODUCT_MODEL", "ADR_INDEX", "RELATED_DOSSIERS", "READER", "ARBITRATIONS",
             "PRIOR_CRS", "ROUND"]
    return ordered(fields, order)


def check_round_footprint(fields: list[Field], root: str) -> list[str] | None:
    """#893: the files of a check round (ROUND above 1 with PRIOR_CRS), None for any other payload. They are the
    files PRIOR_CRS and SCOPE name (the SCOPE of a check round is the footprint of its change requests): a
    slash-separated path with an extension, or a file under ROOT. The orchestrator pastes the printed list into the
    `footprint` of the phase7-review item, so it never rebuilds it. An excerpt's `# FILE:A-B` header names no file."""
    got = {f.name: f.value for f in fields}
    round_value = got.get("ROUND", "").strip()
    if "PRIOR_CRS" not in got or not (round_value.isdigit() and int(round_value) > 1):
        return None
    out: list[str] = []
    for name in ("PRIOR_CRS", "SCOPE"):
        value = got.get(name, "")
        if is_placeholder(value):
            continue
        for line in value.splitlines():
            if re.match(r"\s*# \S+:\d+(?:-\d+)?\s*$", line):
                continue
            for token in re.split(r"""[\s,;|`'"*<>]+""", line.replace("](", " ")):
                path = re.sub(r"[:#].*$", "", _unbracket(token))
                path = os.path.relpath(path, root) if os.path.isabs(path) else path
                path = (path[2:] if path.startswith("./") else path).rstrip("./")
                if not path or path.startswith("..") or path in out:
                    continue
                if re.search(r"/[^/]*\.[A-Za-z0-9]+$", path) or os.path.isfile(os.path.join(root, path)):
                    out.append(path)
    return out


def _unbracket(token: str) -> str:
    """TOKEN without the punctuation and unmatched or wrapping brackets around it; a `(app)` or `[id]` segment stays."""
    before = None
    while before != token:
        before = token
        token = token.rstrip(".:!?")
        for opening, closing in ("()", "[]", "{}"):
            if token.startswith(opening) and token.count(opening) > token.count(closing):
                token = token[1:]
            if token.endswith(closing) and token.count(closing) > token.count(opening):
                token = token[:-1]
            inner = token[1:-1]
            if (token.startswith(opening) and token.endswith(closing)
                    and inner.find(closing) >= inner.find(opening)):
                token = inner
    return token


def compose_contract_reviewer(ctx: dict) -> list[Field]:
    """The independent check of the stub files, from the dossier's acceptance criteria and the dossier
    format's observability checklist, the same split `plan_mechanics.py review-payload` makes for /plan.
    WORKTREE_DIR: mechanical, --root. CONTRACT_PATHS: --contract-paths as given (relative to --root).
    CRITERIA / CRITERIA_NOT_FOR_STUBS / CHECKLIST_RULES: mechanical. BASE_TEMPLATES: judgement,
    `--set BASE_TEMPLATES=path:A-B` for a base class outside the contract that a stub extends."""
    root, dossier_text, args, sets = ctx["root"], ctx["dossier_text"], ctx["args"], ctx["sets"]
    if not args.contract_paths:
        raise Refusal("contract-reviewer needs --contract-paths '<stub files>'")
    pm = _load("plan_mechanics")
    criteria = section_body(dossier_text, "## Acceptance criteria").rstrip("\n").split("\n")
    if not any(l.strip() for l in criteria):
        raise Refusal("the dossier has no acceptance criteria")
    kept, away = pm.split_criteria(criteria, pm.integration_paths(dossier_text))
    if not any(l.strip() for l in kept):
        kept = ["none: every criterion is owned by an integration test or the stack (see CRITERIA_NOT_FOR_STUBS)"]
    fields = {
        "WORKTREE_DIR": Field("WORKTREE_DIR", root),
        "CONTRACT_PATHS": Field("CONTRACT_PATHS", ", ".join(args.contract_paths)),
        "CRITERIA": Field("CRITERIA", "\n".join(kept), block=True),
        "CHECKLIST_RULES": Field("CHECKLIST_RULES", "\n".join(pm.checklist_rules()), block=True),
    }
    if away:
        fields["CRITERIA_NOT_FOR_STUBS"] = Field(
            "CRITERIA_NOT_FOR_STUBS", "\n".join("%s — owner %s, env %s" % row for row in away), block=True)
    apply_overrides(fields, sets, blocks=set())
    return ordered(fields, ["WORKTREE_DIR", "CONTRACT_PATHS", "CRITERIA", "CRITERIA_NOT_FOR_STUBS", "BASE_TEMPLATES", "CHECKLIST_RULES"])


COMPOSERS = {
    "implementer": compose_implementer,
    "unit-test-author": compose_unit_test_author,
    "integration-test-author": compose_integration_test_author,
    "reviewer": compose_reviewer,
    "contract-reviewer": compose_contract_reviewer,
}


# ---------------------------------------------------------------------------
# Required-field check against check_payload.py's own tables — imported, not
# duplicated, so a rule added there is honoured here without a second edit.
# ---------------------------------------------------------------------------

def required_fields(kind: str, present: dict[str, Field]) -> set[str]:
    required = set(cp.FIELDS[kind]["required"])
    for (k, disc, value), (more, _groups) in cp.CONDITIONAL.items():
        if k == kind and present.get(disc) and present[disc].value == value:
            required |= more
    round_field = present.get("ROUND")
    if cp.round_relaxes_signals(kind, round_field.value if round_field else None,
                                "PRIOR_CRS" in present):
        required.discard("SIGNALS")
    return required


def missing_after_compose(kind: str, fields: list[Field]) -> list[str]:
    present = {f.name: f for f in fields}
    required = required_fields(kind, present)
    for group in cp.GROUPS.get(kind, []):
        if not (group & set(present)):
            required.add(sorted(group)[0])  # at least name the first as missing
    return sorted(required - set(present))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def parse_sets(pairs: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep:
            raise SystemExit("compose_payloads: --set expects FIELD=VALUE, got %r" % pair)
        out[key.strip()] = value
    return out


EXCERPT_RE = re.compile(r"^(?P<file>.+):(?P<a>\d+)-(?P<b>\d+)$")
MAX_EXCERPT_LINES = 200


def excerpt_text(specs: list[str], root: str) -> str:
    """`FILE:A-B` specs (1-based, inclusive, FILE absolute or relative to --root)
    -> one block: a `# FILE:A-B` line, then those lines verbatim, per spec.
    Bounded: at most MAX_EXCERPT_LINES lines in all."""
    parts: list[str] = []
    total = 0
    for spec in specs:
        m = EXCERPT_RE.match(spec)
        if not m:
            raise Refusal("--excerpt expects FILE:A-B (line numbers), got %r" % spec)
        a, b = int(m.group("a")), int(m.group("b"))
        name = m.group("file")
        if os.path.isabs(name):
            rel = os.path.relpath(os.path.realpath(name), os.path.realpath(root))
            if rel == ".." or rel.startswith(".." + os.sep):
                raise Refusal("--excerpt %s is outside --root %s; stage the file under --root first" % (name, root))
            name = rel
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            raise Refusal("excerpt file not found: %s" % path)
        lines = read_text(path).split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        if not 1 <= a <= b <= len(lines):
            raise Refusal("excerpt %s: lines %d-%d are outside the file (1-%d)" % (name, a, b, len(lines)))
        if not any(l.strip() for l in lines[a - 1 : b]):
            raise Refusal("excerpt %s:%d-%d is all blank lines; an empty excerpt is a stager defect" % (name, a, b))
        total += b - a + 1
        if total > MAX_EXCERPT_LINES:
            raise Refusal("excerpts total %d lines; the cap is %d" % (total, MAX_EXCERPT_LINES))
        parts.append("# %s:%d-%d\n%s" % (name, a, b, "\n".join(lines[a - 1 : b])))
    return "\n\n".join(parts)


# CI workspace prefixes (#210): GitHub Actions on Linux (/home/runner/work/<repo>/<repo>/),
# in a container (/__w/<repo>/<repo>/), on macOS (/Users/runner/work/<repo>/<repo>/), on
# Windows (D:\\a\\<repo>\\<repo>\\ or D:/a/<repo>/<repo>/), and GitLab (/builds/<group>/<repo>/).
CI_PREFIX = re.compile(
    r"(?:/home/runner/work|/Users/runner/work|/__w)/([^/\s]+)/\1/"
    r"|[A-Za-z]:[\\/]a[\\/]([^\\/\s]+)[\\/]\2[\\/]"
    r"|/builds/[^/\s]+/[^/\s]+/")


def relative_ci_paths(text: str) -> str:
    """FAILURES with every CI workspace prefix stripped, so a stack trace copied
    from a CI log names repo-relative paths check_payload.py can find."""
    return CI_PREFIX.sub("", text)


def failures_digest(log: str, root: str) -> str:
    """The FAILURES field for a log: run_tests.py's own digest body (totals,
    capped failures with their detail lines, every line cut), not the raw log."""
    path = log if os.path.isabs(log) else os.path.join(root, log)
    if not os.path.isfile(path):
        raise Refusal("--failures-from log not found: %s" % path)
    rt = _load("run_tests")
    text = read_text(path)
    parser, totals, failures = rt.parse_log(text)
    return "\n".join(rt.format_body(parser, totals, failures, 10, 15, 300, text))


def refresh_contract(args: argparse.Namespace) -> int:
    """Re-read the contract and rewrite CONTRACT (and CONTRACT_HASH, where the
    kind has it) in each named payload in place; every other byte stays.

    #171: when --dossier is given and its status is `review` (the Phase 5
    merge has landed), the contract files hold implementation bodies, so a
    test author's CONTRACT (a payload with a CONTRACT_HASH field) is rewritten
    from the dossier's `## Contract` — the `MODE: fix` route — never from
    --contract-paths; an empty section refuses. Implementer payloads (no hash
    field) keep the files route either way."""
    if not args.root:
        raise Refusal("--refresh-contract needs --root (the contract files resolve against it)")
    ref = None
    if args.dossier:
        dtext = read_text(args.dossier)
        ref = contract_ref_for(args, dtext, front_matter(dtext))
    elif getattr(args, "contract_ref", None):
        ref = args.contract_ref
    text = contract_bytes(args.contract_paths, os.path.abspath(args.root), ref)
    new_hash = contract_hash(text)
    review = bool(args.dossier) and front_matter(read_text(args.dossier)).get("status") == "review"
    dossier_section = None
    if review:
        dossier_section = section_body(read_text(args.dossier), "## Contract")
        if not dossier_section.strip():
            raise Refusal("the dossier's `## Contract` section is empty; a test author "
                          "after the merge has nothing to refresh from")
    new_block = render_field(Field("CONTRACT", text, block=True)).rstrip("\n").split("\n")
    code = 0
    for path in args.refresh_contract:
        lines = read_text(path).split("\n")
        start = next((n for n, l in enumerate(lines) if re.match(r"^CONTRACT:\s*\|\s*$", l)), None)
        if start is None:
            print("%s: no pasted `CONTRACT: |` block; left alone" % os.path.basename(path))
            code = 1
            continue
        end = start + 1
        while end < len(lines) and (not lines[end].strip() or lines[end][:1] in (" ", "\t")):
            end += 1
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1  # blank lines after the block belong to the file, not to it
        current = [l[2:] if l.startswith("  ") else l for l in lines[start + 1 : end]]
        has_hash = any(re.match(r"^CONTRACT_HASH:", l) for l in lines)
        if has_hash and dossier_section is not None:
            refresh_text = dossier_section
            new_hash_here = contract_hash(dossier_section)
            new_block_here = render_field(Field("CONTRACT", dossier_section, block=True)).rstrip("\n").split("\n")
        elif has_hash and review:
            print("%s: REFUSED — a test author after the merge takes CONTRACT from the "
                  "dossier's `## Contract`, not from --contract-paths (the files hold "
                  "implementation bodies now)" % os.path.basename(path), file=sys.stderr)
            return 1
        else:
            refresh_text, new_hash_here, new_block_here = text, new_hash, new_block
        same = current == refresh_text.rstrip("\n").split("\n")
        lines[start:end] = new_block_here
        old_hash = None
        for n, l in enumerate(lines):
            m = re.match(r"^CONTRACT_HASH:\s*(\S*)\s*$", l)
            if m:
                old_hash = m.group(1)
                lines[n] = "CONTRACT_HASH: %s" % new_hash_here
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        shown = ("CONTRACT_HASH %s -> %s" % ((old_hash or "")[:8], new_hash_here[:8])) if old_hash is not None else "no CONTRACT_HASH field"
        print("%s: CONTRACT %s; %s" % (os.path.basename(path), "already current" if same else "refreshed", shown))
    return code


def compose(args: argparse.Namespace) -> tuple[list[Field], str]:
    composer = COMPOSERS.get(args.kind)
    if composer is None:
        raise Refusal("no composer for --kind %s (supported: %s)" % (
            args.kind, ", ".join(sorted(COMPOSERS))))
    dossier_text = read_text(args.dossier)
    fm = front_matter(dossier_text)
    sets = parse_sets(args.set)
    root = os.path.abspath(args.root)
    if args.failures_from:
        if args.kind not in ("implementer", "integration-test-author"):
            raise Refusal("--failures-from fills FAILURES, which only the implementer (MODE=fix) and the integration author take")
        if args.kind == "implementer" and sets.get("MODE", "build") != "fix":
            raise Refusal("--failures-from needs --set MODE=fix (a build-mode implementer has no FAILURES)")
        if "FAILURES" in sets:
            raise Refusal("FAILURES is given twice: --set FAILURES=... and --failures-from")
        sets["FAILURES"] = failures_digest(args.failures_from, root)
    if "FAILURES" in sets:
        # #210: a CI log's absolute workspace paths become repo-relative ones the agent can open.
        sets["FAILURES"] = relative_ci_paths(sets["FAILURES"])
    if args.hook_outputs and args.kind != "implementer":
        raise Refusal("--hook-outputs fills HOOKS, which only the implementer takes")
    if args.excerpt:
        if not args.excerpt_field:
            raise Refusal("--excerpt needs --excerpt-field FIELD (the field the excerpt is pasted into)")
        if args.excerpt_field in sets:
            raise Refusal("%s is given twice: --set and --excerpt" % args.excerpt_field)
        sets[args.excerpt_field] = excerpt_text(args.excerpt, root)
    elif args.excerpt_field:
        raise Refusal("--excerpt-field %s has no --excerpt FILE:A-B" % args.excerpt_field)
    ctx = {
        "root": root,
        "dossier_text": dossier_text,
        "fm": fm,
        "args": args,
        "sets": sets,
        "host": args.host,
        "plugin_root": os.path.abspath(args.plugin_root),
    }
    fields = composer(ctx)
    missing = missing_after_compose(args.kind, fields)
    if missing:
        raise Refusal("%s still missing after compose: %s (pass --set to fill)" % (
            args.kind, ", ".join(missing)))
    return fields, ctx["root"]


VERBATIM_FIELDS = ("CONTRACT", "CRITERIA")


def parsed_field(text: str, name: str) -> str | None:
    """One field's value as written, the rendering's indentation undone: the
    inline text, or the lines of a `NAME: |` block (blank edges trimmed). None
    when the payload has no such field."""
    lines = text.split("\n")
    for n, line in enumerate(lines):
        if line == name + ":" or line.startswith(name + ": "):
            rest = line[len(name) + 1 :].strip()
            if rest != "|":
                return rest
            body: list[str] = []
            for follow in lines[n + 1 :]:
                if follow.strip() and follow[:1] not in (" ", "\t"):
                    break
                body.append(follow[2:] if follow.startswith("  ") else follow)
            while body and not body[-1].strip():
                body.pop()
            return "\n".join(body)
    return None


def meant_value(value: str) -> str:
    """What render_field is meant to preserve of a value: every byte, except
    that trailing blank lines and the whitespace of an all-blank line go."""
    lines = value.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(l if l.strip() else "" for l in lines)


def verbatim_findings(text: str, fields: list[Field], names: tuple[str, ...]) -> list[str]:
    """Per pasted verbatim block: empty, or not the bytes that were meant to be
    pasted (the stager defects of issue #100: `\\n` escapes, empty excerpts, a
    garbled name). Compared after the rendering's own indentation is undone."""
    found: list[str] = []
    for f in fields:
        if f.name not in names or is_placeholder(f.value):
            continue
        if not f.value.strip():
            found.append("%s is empty" % f.name)
            continue
        got = parsed_field(text, f.name)
        meant = meant_value(f.value)
        if not (f.block or "\n" in f.value.strip("\n")):
            meant = meant.strip()  # written inline: `NAME: value`, edges trimmed by the reader
        if got != meant:
            found.append("%s differs from the text meant to be pasted (written %d bytes, meant %d)" % (
                f.name, len((got or "").encode("utf-8")), len(meant.encode("utf-8"))))
    return found


PAYLOAD_END = "PAYLOAD-END:"


def payload_sentinel(path: str, body: str) -> str:
    """#403: the payload's last line, `PAYLOAD-END: <label> <short hash>`. The
    label is the payload file's stem and the hash covers label and body, so the
    whole line is in no other field: a quote of any other line, or of a value
    another field shares (a Jira key, the branch name), cannot stand for it.
    A body that already carries the marker is refused."""
    if re.search(r"^\s*" + re.escape(PAYLOAD_END), body, re.M):
        raise Refusal("a field carries a line starting %s, which only the payload's last line may" % PAYLOAD_END)
    label = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.splitext(os.path.basename(path))[0]).strip("-") or "payload"
    return "%s %s %s" % (PAYLOAD_END, label, hashlib.sha256((label + "\n" + body).encode("utf-8")).hexdigest()[:8])


def seal_payload(path: str) -> str:
    """#460, #465: end a hand-written payload (any kind, e.g. a document-drafter
    one) with its sentinel. A sentinel already last is replaced, so a payload
    edited after sealing is sealed again. Returns the sentinel line."""
    text = read_text(path)
    lines = text.rstrip().split("\n")
    if lines and lines[-1].startswith(PAYLOAD_END):
        lines.pop()
    body = "\n".join(lines).rstrip("\n") + "\n"
    sentinel = payload_sentinel(path, body)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body + sentinel + "\n")
    return sentinel


def write_payload(path: str, fields: list[Field], force: bool, verbatim: tuple[str, ...] = VERBATIM_FIELDS) -> None:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            first_line = fh.readline().rstrip("\n")
        if first_line != MARKER and not force:
            raise Refusal(
                "%s exists and is not a previous output of this script "
                "(pass --force to overwrite)" % path
            )
    names = [f.name for f in fields]
    repeated = sorted({n for n in names if names.count(n) > 1})
    if repeated:
        raise Refusal("field(s) composed twice: %s" % ", ".join(repeated))
    empty = [f.name for f in fields if f.name in verbatim and not is_placeholder(f.value) and not f.value.strip()]
    if empty:
        raise Refusal("verbatim block(s) empty: %s" % ", ".join(empty))
    text = MARKER + "\n" + "".join(render_field(f) for f in fields)
    text += payload_sentinel(path, text) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    with open(path, encoding="utf-8") as fh:
        written = fh.read()
    mismatched = verbatim_findings(written, fields, verbatim)
    if mismatched:
        os.remove(path)  # a corrupt payload must not be left for a later lint to miss
        raise Refusal("payload not written, the file does not carry its pasted blocks byte for byte: " + "; ".join(mismatched))


def emit_prompt(path: str) -> str:
    """The spawn prompt for a linted final under Claude Code: the file's bytes,
    then the `PAYLOAD_SHA256:` line carrying their hash (what prepare_wave.py
    records, so the two can be compared). A payload with an `@@TOKEN@@` left in
    it was never linted clean and is refused."""
    text = read_text(path)
    left = sorted(set(cp.TEMPLATE_TOKEN.findall(text)))
    if left:
        raise Refusal("%s still carries template token(s) %s; compose and lint it first" % (path, ", ".join(left)))
    if not text.endswith("\n"):
        text += "\n"
    return "%sPAYLOAD_SHA256: %s\n" % (text, pwh.raw_sha256(text))


def path_list(raw: str) -> str:
    """A path field as one comma list: comment lines and backticks dropped."""
    return ",".join(e.strip().strip("`") for line in raw.split("\n") if not line.strip().startswith("#")
                    for e in line.split(",") if e.strip().strip("`") not in ("", "|", "none"))


def manifest_text(row: dict[str, str]) -> str:
    """A prepare_wave.py row as its manifest line; a value is quoted only when shlex needs it."""
    keys = ["kind", "payload"] + sorted(k for k in row if k not in ("kind", "payload", "line"))
    return " ".join("%s=%s" % (k, shlex.quote(row[k]) if re.search(r"""[\s'"\\]""", row[k]) else row[k]) for k in keys)


def gate_keys(kind: str, value) -> dict[str, str]:
    """The manifest keys a payload's own fields decide; `value(NAME)` reads a field."""
    keys: dict[str, str] = {}
    if kind in pw.TEST_AUTHORS:
        test_paths = value("TEST_PATHS")
        if test_paths and not is_placeholder(test_paths) and path_list(test_paths):
            keys["test-paths"] = path_list(test_paths)
    if kind == "unit-test-author":
        style = value("STYLE_PATHS")
        if style and not is_placeholder(style) and path_list(style):
            keys["read-paths"] = path_list(style)
    return keys


def manifest_line(args: argparse.Namespace, out_path: str, fields: list[Field]) -> str:
    by_name = {f.name: f.value for f in fields}
    row = {"kind": args.kind, "payload": os.path.abspath(out_path)}
    row.update(gate_keys(args.kind, by_name.get))
    if args.kind == "integration-test-author":
        row["live-dossier"] = os.path.abspath(args.dossier)
    for key in ("expected-lines", "flows"):
        given = getattr(args, key.replace("-", "_"), None)
        if given:
            row[key] = given
    if args.allow_path:
        row["allow-path"] = ",".join(args.allow_path)
    return manifest_text(row)


def append_manifest(path: str, line: str) -> dict[str, str]:
    """One line per payload: composing it again replaces its line and keeps the keys only the old one had,
    except allow-path: a lint exemption holds only while the call names it. Returns the row as written."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    new = pw.parse_manifest(line)[0]
    lines = read_text(path).splitlines() if os.path.exists(path) else []
    for number, old in enumerate(lines):
        try:
            row = pw.parse_manifest(old)[0]
        except ValueError:
            continue
        if row["payload"] == new["payload"]:
            kept = {k: v for k, v in row.items() if k != "allow-path"}
            merged = manifest_text({**kept, **new} if row["kind"] == new["kind"] else new)
            if merged == old:
                return row
            lines[number] = merged
            break
    else:
        number = len(lines)
        lines.append(line)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(x + "\n" for x in lines))
    return pw.parse_manifest(lines[number])[0]


# ---------------------------------------------------------------------------
# seal, repair, lint and hash in the composing call
# ---------------------------------------------------------------------------

SCRIPT = os.path.join(SCRIPTS_DIR, "compose_payloads.py")
_WAVE: list | None = None  # --batch collects its payloads here and lints them once, as one wave


def payload_text_field(text: str):
    return lambda name: pw.payload_field(text, name)


def relative_to_absolute(text: str, root: str) -> tuple[str, list[str]]:
    """absolute_value over the inline path fields of a payload's text; returns (text, fields changed)."""
    base = pw.payload_field(text, "WORKTREE_DIR").rstrip("/") or root
    lines = text.split("\n")
    changed: list[str] = []
    for number, name, rest in cp.field_lines(lines):
        if name not in cp.PATH_VALUED_FIELDS or name == "WORKTREE_DIR" or not rest or rest == "|" or "#" in rest or "@@" in rest:
            continue
        fixed = absolute_value(name, rest, base)
        if fixed != rest:
            lines[number - 1] = "%s: %s" % (name, fixed)
            changed.append(name)
    return "\n".join(lines), changed


def repair_payload(path: str, root: str) -> list[str]:
    """The repairs that have one possible result and lose nothing, then the seal: paths made absolute,
    a sentinel that is no longer the last line moved to the end, trailing blank space dropped.
    Returns what was repaired. A payload that cannot be sealed is left as it was."""
    text = read_text(path)
    label = payload_sentinel(path, "").split()[1]
    sentinel_line = r"(?m)^PAYLOAD-END: %s [0-9a-f]{8}[ \t]*(?:\n|$)" % re.escape(label)
    last = text.rstrip().split("\n")[-1]
    moved = bool(re.search(sentinel_line, text)) and not re.match(sentinel_line, last)
    lines = re.sub(sentinel_line, "", text).rstrip().split("\n")
    if lines[-1].startswith(PAYLOAD_END):
        lines.pop()  # a last sentinel under another name (a copied payload) is replaced, as --seal does
    body, changed = relative_to_absolute("\n".join(lines), root)
    body = body.rstrip() + "\n"
    sealed = body + payload_sentinel(path, body) + "\n"  # refuses before anything is written
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(sealed)
    done = ["%s made absolute" % ", ".join(changed)] if changed else []
    return done + (["PAYLOAD-END moved to the end"] if moved else [])


def section_of(payload: str, kind: str, defect: str) -> str:
    """The payload section a defect is about, "" when it names none."""
    known = cp.FIELDS.get(kind, {})
    names = set(known.get("required", ())) | set(known.get("optional", ()))
    if re.search(r"\bchecklist line \d+", defect):
        return "PROMISE_CHECKLIST"
    at = re.search(r"\bline (\d+):", defect)
    if at and os.path.isfile(payload):
        above = [name for number, name, _ in cp.field_lines(read_text(payload).split("\n")) if number <= int(at.group(1))]
        if above:
            return above[-1]
    for word in re.findall(r"\b[A-Z][A-Z0-9_]{2,}\b", defect):
        if word in names:
            return word
    return ""


def repair_hint(defect: str, section: str, payload: str) -> str:
    known = pw.fix_hint(defect, payload, os.path.dirname(SCRIPTS_DIR))
    if known:
        return known
    if not section:
        return "edit %s" % payload
    if "is missing from this" in defect:
        return "add the line `%s: <value>` to %s" % (section, payload)
    if section == "WORKTREE_DIR" or "does not exist" in defect:
        return "section %s of %s: create the named path (a package worktree: wave_worktrees.py) or correct it" % (section, payload)
    return "correct section %s in %s" % (section, payload)


MISSING_PATH = re.compile(r"\bthe path (\S+) does not exist\.")


def missing_worktree(row: dict[str, str], defects: list[str], root: str) -> str:
    """The implementer's package worktree (<root>-<P>) when it is not created yet and every defect
    is a path that creating it supplies; "" otherwise."""
    if row["kind"] != "implementer" or not defects:
        return ""
    tree = pw.payload_field(read_text(row["payload"]), "WORKTREE_DIR").rstrip("/")
    if not tree.startswith(root.rstrip("/") + "-") or os.path.exists(tree):
        return ""
    for defect in defects:
        match = MISSING_PATH.search(defect)
        path = match.group(1).rstrip("/") if match else ""
        if path != tree and not (path.startswith(tree + "/") and os.path.exists(root + path[len(tree):])):
            return ""
    return tree


def lint_wave(rows: list[tuple[dict[str, str], list[str]]], root: str, host: str, log: str, finish: str,
              manifest: str, final: bool = False, refused: bool = False) -> int:
    """Lint the composed payloads as one wave and print one line per payload:
    `ready kind=K sha256=H payload=P`, `pending ... fill: A,B` (not yet filled) or
    `pending ... needs: worktree W` (not yet created; a defect when FINAL), or FAIL with the repair of
    every defect of every payload. `rows` pairs a manifest row with its unfilled fields; the wave
    checks read every row of the manifest. REFUSED: a payload of this wave was not composed."""
    ns = argparse.Namespace(plugin_root=os.path.dirname(SCRIPTS_DIR), host=host, root=root, log=log)
    failures: list[tuple[str, str, str]] = []  # (payload, kind, defect)
    passed: list[dict[str, str]] = []
    pending = 0
    for row, unfilled in rows:
        ok, out = pw.lint_row(row, ns)
        path, name = row["payload"], os.path.basename(row["payload"])
        defects = [i for i in out if (i.startswith(("DEFECT", "REFUSED", "FAIL", "ERROR", "error:")) or " DEFECT " in i)
                   and not re.search(r"\d+ defect\(s\), \d+ warning", i)]  # not the checker's own total
        # what is wrong besides the unfilled fields, so that filling them is the only round left
        other = [d for d in defects if "@@" not in d and section_of(path, row["kind"], d) not in unfilled] \
            if unfilled else defects
        tree = "" if final or ok else missing_worktree(row, other, root)
        if unfilled or tree:
            pending += 1
            needs = (["fill: %s" % ",".join(unfilled)] if unfilled else []) + (["needs: worktree %s" % tree] if tree else [])
            print("pending kind=%s payload=%s %s" % (row["kind"], path, " ".join(needs)))
            failures += [] if tree else [(path, row["kind"], d) for d in other]
        elif ok:
            passed.append(row)
            for item in out:
                print("      %s: %s" % (name, item))
        else:
            print("FAIL  %s  %s" % (row["kind"], name))
            failures += [(path, row["kind"], d) for d in (defects or out)]
    wave = {row["payload"]: row for row, _ in rows}
    try:
        wave = {**wave, **{row["payload"]: row for row in pw.parse_manifest(read_text(manifest))}}
    except ValueError as err:
        failures.append((rows[0][0]["payload"], "wave", "%s: %s" % (manifest, err)))
    wave_defects, wave_warnings = pw.wave_findings(list(wave.values()))
    for item in wave_warnings:
        print("      %s" % item)
    failures += [(rows[0][0]["payload"], "wave", d) for d in wave_defects]
    broken_wave = any(kind == "wave" for _, kind, _ in failures)
    if not broken_wave:
        if passed:
            pw.record_hashes(root, [row["payload"] for row in passed])
        for row in passed:
            with open(row["payload"], "rb") as fh:
                print("ready kind=%s sha256=%s payload=%s" % (row["kind"], hashlib.sha256(fh.read()).hexdigest(), row["payload"]))
    if failures:
        print("FIX LIST — %d defect(s) across %d payload(s); fix them all in the payload files "
              "(composing again discards edits made there), then run once: %s" % (
                  len(failures), len({p for p, _, _ in failures}), finish))
        for number, (path, kind, defect) in enumerate(failures, 1):
            text = re.sub(r"^(DEFECT|REFUSED|FAIL|ERROR|error:)\s*", "", defect).strip()
            if kind == "wave":
                print("  %d. wave: %s" % (number, text))
                continue
            section = section_of(path, kind, text)
            print("  %d. %s%s: %s\n          FIX: %s" % (
                number, os.path.basename(path), " [section %s]" % section if section else "", text,
                repair_hint(text, section, path)))
    elif pending:
        print("compose_payloads: %d payload(s) pending (composing again discards edits made in the payload files); "
              "do what their lines name, then run once: %s" % (pending, finish))
    if pending == len(rows) and not failures:
        return 0
    fixed = pw.defects_fixed(root, len(failures))
    complete = {row["payload"] for row, unfilled in rows if not unfilled}
    if broken_wave or any(path in complete for path, _, _ in failures):
        return 1
    if not pending and not refused:
        line = "PAYLOAD-LINT: %d payloads, %d defects fixed — %s" % (
            len(rows), fixed, ", ".join(os.path.splitext(os.path.basename(r["payload"]))[0] for r, _ in rows))
        if log:
            pw.append(ns, [line])
        print(line)
    return 0


def finish_command(manifest: str, root: str, dossier: str | None, log: bool) -> str:
    parts = ["python3", SCRIPT, "--finish", manifest, "--root", root]
    if dossier and log:
        parts += ["--dossier", dossier, "--log"]
    return " ".join(shlex.quote(p) for p in parts)


def finish_main(args: argparse.Namespace) -> int:
    """--finish: after the judgement fields were edited in: repair, seal, lint and hash every payload of
    a manifest in one call."""
    if not args.root:
        print("compose_payloads: --finish needs --root: --finish <wave manifest> --root <X>", file=sys.stderr)
        return 2
    given = [flag for flag, value in (("--allow-path", args.allow_path), ("--flows", args.flows),
                                      ("--expected-lines", args.expected_lines), ("--kind", args.kind)) if value]
    if given:
        print("compose_payloads: REFUSED — --finish takes no %s: it lints what each manifest line says "
              "(kind=, allow-path=, flows=, expected-lines=); edit the line" % ", ".join(given), file=sys.stderr)
        return 2
    root = os.path.abspath(args.root)
    manifest = os.path.abspath(args.finish)
    if not os.path.isfile(manifest):
        print("compose_payloads: no manifest at %s — --finish <wave manifest> --root <X>; the composing call "
              "writes the manifest and prints this command" % args.finish, file=sys.stderr)
        return 2
    first = next((l.strip() for l in read_text(manifest).splitlines() if l.strip() and not l.strip().startswith("#")), "")
    try:
        if not first.startswith("kind="):
            raise ValueError("not a wave manifest (lines `kind=<agent> payload=<path>`)")
        rows = pw.parse_manifest(read_text(manifest))
    except ValueError as err:
        print("compose_payloads: REFUSED — %s: %s; the form: --finish <wave manifest> --root <X>" % (args.finish, err),
              file=sys.stderr)
        return 2
    for row in rows:
        if not os.path.isfile(row["payload"]):
            print("compose_payloads: no file at %s, named by line %s of %s: remove that line, or compose it again: "
                  "--kind %s --dossier <D> --root <X> --out %s" % (
                      row["payload"], row["line"], manifest, row["kind"], row["payload"]), file=sys.stderr)
            return 2
    checked: list[tuple[dict[str, str], list[str]]] = []
    for row in rows:
        path = row["payload"]
        try:
            repaired = repair_payload(path, root)
        except Refusal as err:
            print("compose_payloads: REFUSED — %s: %s" % (path, err), file=sys.stderr)
            return 1
        if repaired:
            print("repaired %s: %s" % (os.path.basename(path), "; ".join(repaired)))
        text = read_text(path)
        row.update(gate_keys(row["kind"], payload_text_field(text)))
        if row["kind"] == "integration-test-author" and args.dossier:
            row.setdefault("live-dossier", os.path.abspath(args.dossier))
        row = append_manifest(manifest, manifest_text(row))
        checked.append((row, sorted(set(re.findall(r"@@FILL_([A-Z0-9_]+)@@", text)))))
    log = os.path.abspath(args.dossier) if args.log and args.dossier else ""
    rc = lint_wave(checked, root, args.host, log, finish_command(manifest, root, args.dossier, args.log), manifest,
                   final=True)
    return 1 if rc or any(unfilled for _, unfilled in checked) else 0


def no_payload(flag: str, path: str) -> int:
    print("compose_payloads: no file at %s — %s takes a file already on disk; compose it first: "
          "--kind <agent> --dossier <D> --root <X> --out %s" % (path, flag, path), file=sys.stderr)
    return 2


def _owns(entry: str, path: str) -> bool:
    entry = entry.strip().strip("`")
    if not entry:
        return False
    entry = entry[2:] if entry.startswith("./") else entry
    if path == entry or path.startswith(entry.rstrip("/") + "/"):
        return True  # #822: a literal entry first, so `app/[id]/page.tsx` owns itself, not a character class
    if any(ch in entry for ch in "*?["):
        return fnmatch.fnmatchcase(path, entry)
    return False


def cr_test_paths(body: str) -> list[str]:
    """The CR's `- Tests:` entries: where the proving test lives (a file, or a test project
    directory with a trailing `/`), written by fix_deferred_prep.py. The fix package owns
    them, so its implementer may write the failing test the CR asks for first."""
    value = re.sub(r"(?<!\S)\([^)]*\)(?=\s|,|;|$)", " ", cc.fields(body).get("Tests", ""))  # a note, never a `(app)/` segment (#822)
    return [t for t in (x.strip().strip("`'\"") for x in re.split(r"[\s,;]+", value))
            if t and t.lower() not in ("none", "n/a", "-")]


def cr_named_paths(body: str, root: str) -> list[str]:
    """#217: every repo path one CR section owns — its Location's path:line
    entries and its `- Tests:` entries. #620 (a regression of #490): never its
    Siblings, which are a search note of where else the pattern was looked for,
    and never a path named in the remedy prose. A Location token is a full repository path: one
    with a `/`, or a bare name only when that file exists at the root, so the bare file name in a
    parenthetical (`(calls helper in read-headers.ts:12)`) never becomes an owned path (#881).
    Repo-relative, in order."""
    fs = cc.fields(body)
    out: list[str] = []
    def add(raw: str, located: bool = False) -> None:
        raw = raw.strip().strip("`'\"")
        raw = re.sub(r":\d+(?:-\d+)?$", "", raw)
        if not raw or raw.lower() in ("none", "n/a", "-") or not ("/" in raw or re.search(r"\.\w+$", raw)):
            return
        if located and "/" not in raw and not os.path.isfile(os.path.join(root, raw)):
            return
        rel = os.path.relpath(raw, root) if os.path.isabs(raw) else raw
        rel = rel[2:] if rel.startswith("./") else rel
        if rel not in out and not rel.startswith(".."):
            out.append(rel)
    for raw, _a, _b in fpp.footprints(fs.get("Location", "")):
        add(raw, located=True)
    for raw in cr_test_paths(body):
        add(raw)
    return out


CR_EXCERPT_BEFORE = 2
CR_EXCERPT_AFTER = 7
CR_EXCERPT_MAX_LINES = 120


def cr_excerpts(crs: list[tuple[str, str]], root: str) -> str:
    """One fix package's CR_EXCERPTS: for each `path:line` (or `path:A-B`) in a
    routed CR's Location, the lines now at that spot (a few before, a few after),
    read from the tree under ROOT and headed `# path:A-B (CR id)`, so the fix
    implementer opens the place instead of re-exploring for it. Pure mechanics,
    no judgement: a path that is not a file under ROOT, or a line past its end,
    is skipped, and the CRS text stays the authority. Overlapping windows of one
    file merge; the whole field is bounded at CR_EXCERPT_MAX_LINES lines."""
    windows: dict[str, list[list]] = {}
    order: list[str] = []
    for _stem, body in crs:
        head = re.search(r"^##\s+(\S+?):", body, re.M)
        cid = head.group(1) if head else "CR"
        loc = cc.fields(body).get("Location", "")
        for raw, a, b in fpp.footprints(loc):
            rel = os.path.relpath(raw, root) if os.path.isabs(raw) else raw
            rel = rel[2:] if rel.startswith("./") else rel
            if rel.startswith(".."):
                continue
            first, last = a, b
            lo, hi = max(1, first - CR_EXCERPT_BEFORE), last + CR_EXCERPT_AFTER
            hi = min(hi, lo + 24)
            if rel not in windows:
                windows[rel] = []
                order.append(rel)
            for w in windows[rel]:
                if lo <= w[1] + 1 and hi >= w[0] - 1:
                    w[0], w[1] = min(w[0], lo), max(w[1], hi)
                    if cid not in w[2]:
                        w[2].append(cid)
                    break
            else:
                windows[rel].append([lo, hi, [cid]])
    out: list[str] = []
    total = 0
    for rel in order:
        full = os.path.join(root, rel)
        try:
            with open(full, encoding="utf-8") as fh:
                lines = fh.read().split("\n")
        except (OSError, UnicodeDecodeError):
            continue
        for lo, hi, ids in sorted(windows[rel]):
            hi = min(hi, len(lines))
            if lo > hi or total + (hi - lo + 1) > CR_EXCERPT_MAX_LINES:
                continue
            chunk = lines[lo - 1:hi]
            if not any(l.strip() for l in chunk):
                continue
            out.append("# %s:%d-%d (%s)" % (rel, lo, hi, ", ".join(ids)))
            out.extend("%d: %s" % (lo + i, l) for i, l in enumerate(chunk))
            total += hi - lo + 1
    return "\n".join(out)


def fix_owned_paths(routed: dict[str, list[tuple[str, str]]], packages: list[list[str]],
                    root: str) -> tuple[dict[str, list[str]], list[str]]:
    """#217: a fix package owns every path its routed CRs name, across projects:
    its ## Work packages row plus each Location (and `Tests:`) path the row does
    not cover; never a Siblings path (#620). Returns ({package: added paths}, conflict lines). A path two fix
    packages of this wave would both own is a conflict: merge them or re-route
    the CR (--assign) before the spawn, so the fix packages stay disjoint."""
    rows = {c[0]: [e.strip().strip("`") for e in c[1].split(",") if e.strip()] for c in packages}
    added: dict[str, list[str]] = {}
    for pkg, crs in routed.items():
        own = rows.get(pkg, [])
        extra: list[str] = []
        for _stem, body in crs:
            for path in cr_named_paths(body, root):
                if not any(_owns(e, path) for e in own) and path not in extra:
                    extra.append(path)
        added[pkg] = extra
    conflicts: list[str] = []
    pkgs = sorted(routed)
    for i, a in enumerate(pkgs):
        mine = rows.get(a, []) + added[a]
        for b in pkgs[i + 1:]:
            theirs = rows.get(b, []) + added[b]
            both = sorted({p for p in added[a] if any(_owns(e, p) for e in theirs)}
                          | {p for p in added[b] if any(_owns(e, p) for e in mine)})
            for path in both:
                conflicts.append("CONFLICT: %s is named by CRs routed to %s and %s — merge the two fix "
                                 "packages or re-route the CR with --assign" % (path, a.split()[0], b.split()[0]))
    return added, conflicts


def route_crs(docs: list[tuple[str, str]], packages: list[list[str]], root: str,
              assign: dict[str, str]) -> tuple[dict[str, list[tuple[str, str]]], list[str]]:
    """Map every CR / follow-up / DEFECT section of DOCS [(stem, text)] to the one package
    owning its Location paths. Returns ({package: [(stem, text slice)]}, UNROUTED lines).
    A section with no Location, a path no package owns, or paths two packages own is
    unrouted, unless --assign names its package; nothing is guessed."""
    routed: dict[str, list[tuple[str, str]]] = {}
    unrouted: list[str] = []
    names = {c[0].split()[0]: c[0] for c in packages}
    for key, pkg in assign.items():
        if pkg not in names:
            raise Refusal("--assign %s=%s: no such package (rows: %s)" % (key, pkg, ", ".join(sorted(names))))
    used: set[str] = set()
    for stem, text in docs:
        for sid, start, end in cc.sections(text):
            body = text[start:end]
            key = sid if len(docs) == 1 else "%s/%s" % (stem, sid)
            if key in assign:
                used.add(key)
                routed.setdefault(names[assign[key]], []).append((stem, body))
                continue
            loc = cc.fields(body).get("Location", "")
            paths = []
            for raw, _a, _b in fpp.footprints(loc):
                rel = os.path.relpath(raw, root) if os.path.isabs(raw) else raw
                paths.append(rel[2:] if rel.startswith("./") else rel)
            shown = paths[0] if paths else (loc or "-")
            if not paths:
                unrouted.append("UNROUTED: %s %s — no path:line in its Location" % (key, shown))
                continue
            owners: set[str] = set()
            for path in paths:
                hit = {c[0].split()[0] for c in packages
                       if any(_owns(e.strip("`"), path) for e in c[1].split(","))}
                if not hit:
                    unrouted.append("UNROUTED: %s %s — no package owns it" % (key, path))
                    owners = set()
                    break
                owners |= hit
            else:
                if len(owners) == 1:
                    routed.setdefault(names[next(iter(owners))], []).append((stem, body))
                else:
                    unrouted.append("UNROUTED: %s %s — owned by %s" % (key, shown, " and ".join(sorted(owners))))
    unknown = sorted(set(assign) - used)
    if unknown:
        raise Refusal("--assign names no section: %s" % ", ".join(unknown))
    return routed, unrouted


def unique_absolute(paths: list[str], root: str) -> list[str]:
    """#432: each owned path once, resolved against --root (a trailing `/` kept)."""
    out: list[str] = []
    for raw in paths:
        full = keep_slash(raw, os.path.normpath(raw if os.path.isabs(raw) else os.path.join(root, raw)))
        if full not in out:
            out.append(full)
    return out


def group_conflicting(routed: dict[str, list[tuple[str, str]]], packages: list[list[str]],
                      root: str) -> tuple[dict[str, list[tuple[str, str]]], list[str]]:
    """--group-conflicts: two fix packages that would both own a path become ONE package (the first
    in the table's order takes the other's CRs), repeated until the owned paths are disjoint. Returns
    (routed, `GROUPED:` lines). Packages that touch the same files must never run side by side."""
    order = [c[0] for c in packages]
    notes: list[str] = []
    while True:
        _added, conflicts = fix_owned_paths(routed, packages, root)
        if not conflicts:
            return routed, notes
        m = re.match(r"CONFLICT: (\S+) is named by CRs routed to (\S+) and (\S+) ", conflicts[0])
        if not m:
            return routed, notes
        names = {n.split()[0]: n for n in routed}
        a, b = sorted((names[m.group(2)], names[m.group(3)]), key=lambda n: order.index(n) if n in order else 99)
        routed[a] = routed[a] + routed.pop(b)
        notes.append("GROUPED: %s into %s (both own %s)" % (b.split()[0], a.split()[0], m.group(1)))


# the pipeline's own working folders: untracked files there are no package's code
PIPELINE_DIRS = (".agent-staging/", ".discovery/")


def uncommitted(tree: str, owned: list[str] | None = None) -> list[str]:
    """The paths of TREE with uncommitted work outside PIPELINE_DIRS. An untracked one counts only under OWNED,
    when that is given."""
    rc, shown = git_out(tree, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
    if rc != 0:
        raise Refusal("git status fails in %s" % tree)
    found = []
    for entry in filter(None, shown.split("\0")):
        state, path = entry[:2], entry[3:]
        if path.startswith(PIPELINE_DIRS):
            continue
        if state == "??" and owned is not None and not any(_owns(o, path) for o in owned):
            continue
        found.append(path)
    return found


def shared_path(rows: dict[str, list[str]]) -> str:
    """The first path two packages of ROWS {package: owned entries} both own, as `A and B both own P`, else ""."""
    pkgs = sorted(rows)
    for i, a in enumerate(pkgs):
        for b in pkgs[i + 1:]:
            for mine in rows[a]:
                for theirs in rows[b]:
                    if _owns(mine, theirs) or _owns(theirs, mine):
                        return "%s and %s both own %s" % (a.split()[0], b.split()[0], theirs)
    return ""


def package_worktree(root: str, code: str, branch: str, base: str) -> tuple[str, str]:
    """(path, branch) of one fix package's own worktree, `<root>-<CODE>` on `<branch>-<code>` forked
    from BASE, exactly as /work-on's Phase 4 forks `<X>-P1`. An existing worktree is reused, never
    recreated: it is refused when it holds uncommitted work and fast-forwarded to BASE when it is older
    (Phase 4 forks the same names). A registration whose directory is gone is dropped first. The repository's
    executable `.worktree-setup.sh <root> <path>` runs for a new one."""
    path = root.rstrip("/") + "-" + code.upper()
    pkg_branch = "%s-%s" % (branch, code.lower())
    rc, listing = git_out(root, "worktree", "list", "--porcelain")
    known = {os.path.realpath(l[9:]) for l in listing.splitlines() if l.startswith("worktree ")} if rc == 0 else set()
    if os.path.realpath(path) in known and not os.path.isdir(path):
        git_out(root, "worktree", "remove", "--force", path)  # the directory is gone: only the registration is left
    elif os.path.realpath(path) in known:
        left = uncommitted(path)
        if left:
            raise Refusal("%s holds uncommitted work (%s)" % (path, ", ".join(left[:3])))
        at_base(path, pkg_branch, base)
        restored(root, path)  # the fast-forward wrote files as they are committed, without the comments
        return path, pkg_branch
    if os.path.exists(path):
        raise Refusal("%s exists and is not a worktree of this repository" % path)
    have = git_out(root, "rev-parse", "--verify", "--quiet", "refs/heads/" + pkg_branch)[0] == 0
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import worktree_cmd   # the repository's worktree.create when its profile names one, else git worktree add
    try:
        path = worktree_cmd.add(root, path, pkg_branch, None if have else base, kind="package")
    except worktree_cmd.WorktreeError as e:
        raise Refusal("%s: %s" % (path, e))
    try:
        at_base(path, pkg_branch, base)
    except Refusal:
        git_out(root, "worktree", "remove", path)  # just added, so nothing is in it
        raise
    setup = os.path.join(root, ".worktree-setup.sh")
    if os.access(setup, os.X_OK):
        subprocess.run([setup, root, path], capture_output=True, text=True, check=False)
    restored(root, path)
    return path, pkg_branch


def restored(root: str, path: str) -> None:
    """PATH's working tree holds the contract comments that ROOT's holds, a no-op where ROOT has none; else Refusal."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import restore_contract_docs
    try:
        restore_contract_docs.restore_like(root, path)
    except Exception as e:
        raise Refusal("%s: the contract comments could not be restored: %s" % (path, e))


def at_base(path: str, branch: str, base: str) -> None:
    """PATH has BRANCH checked out and BRANCH contains BASE, fast-forwarding a clean older one; else Refusal."""
    rc, shown = git_out(path, "branch", "--show-current")
    if rc != 0 or shown.strip() != branch:
        raise Refusal("%s does not have %s checked out" % (path, branch))
    if git_out(path, "merge-base", "--is-ancestor", base, "HEAD")[0] == 0:
        return
    dirty = git_out(path, "status", "--porcelain", "--untracked-files=no")[1].strip()
    if dirty or git_out(path, "merge", "--ff-only", base)[0] != 0:
        raise Refusal("%s does not contain %s and cannot fast-forward to it" % (path, base))


def noticed_places(crs: list[tuple[str, str]]) -> list[str]:
    """The places of the NOTICED items among routed sections, as `fact_gate.py --crs --fix-noticed` wrote them: the
    wave's verify step logs each one's NOTICED-FIXED line."""
    places = []
    for _stem, body in crs:
        if "the build log, which names this one place" not in body:
            continue
        found = re.search(r"^- Location:[ \t]*(.+)$", body, re.M)
        if found:
            place = re.sub(r"(?::1)? \(the build log names the file, no line\)", "", found.group(1)).replace("`", "").strip()
            places.append(place)
    return places


def proof_side_file(fields: list[Field], dossier: str) -> None:
    """Beside a proof lens's CAPTURES manifest, the live dossier: the SubagentStop hook reads it, from the CAPTURES line
    of the pasted prompt, to log the return's PROOF-REVIEW: lines."""
    said = {f.name: f.value.strip() for f in fields}
    captures = said.get("CAPTURES", "").strip("`")
    if said.get("LENS") == "proof" and os.path.isabs(captures) and os.path.isfile(captures):
        with open(captures + ".build-log", "w", encoding="utf-8") as fh:
            fh.write(os.path.abspath(dossier) + "\n")


def route_main(args: argparse.Namespace) -> int:
    """`--crs`: route, compose one fix payload per package, lint, write the wave args."""
    import copy
    try:
        docs = []
        for path in [p for p in args.crs.split(",") if p]:
            docs.append((os.path.splitext(os.path.basename(path))[0], read_text(path)))
        assign = {}
        for pair in args.assign:
            key, sep, pkg = pair.partition("=")
            if not sep:
                raise Refusal("--assign expects ID=PKG, got %r" % pair)
            assign[key.strip()] = pkg.strip()
        if args.kind != "implementer":
            raise Refusal("--crs routes to implementer fix payloads; --kind implementer")
        if args.package:
            raise Refusal("--crs picks the package itself; drop --package")
        if not docs:
            raise Refusal("--crs names no document")
        dossier_text = read_text(args.dossier)
        fm = front_matter(dossier_text)
        root = os.path.abspath(args.root)
        routed, unrouted = route_crs(docs, work_packages(dossier_text), root, assign)
        total = sum(len(v) for v in routed.values())
        if unrouted:
            print("\n".join(unrouted))
            print("ROUTED: %d CR to %d package(s); UNROUTED: %d; nothing written — rule, then re-run with --assign ID=PKG"
                  % (total, len(routed), len(unrouted)))
            return 1
        grouped: list[str] = []
        if args.group_conflicts:
            routed, grouped = group_conflicting(routed, work_packages(dossier_text), root)
        added, conflicts = fix_owned_paths(routed, work_packages(dossier_text), root)
        if conflicts:
            print("\n".join(conflicts))
            print("ROUTED: %d CR to %d package(s); CONFLICT: %d; nothing written — the fix packages must stay disjoint"
                  % (total, len(routed), len(conflicts)))
            return 1
        base = args.base
        if not base:
            proc = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
            base = proc.stdout.strip()
            if proc.returncode or not base:
                raise Refusal("no --base and `git rev-parse HEAD` failed in %s" % root)
        branch = fm.get("branch", "").strip().strip("`")
        if branch.lower() in ("", "null", "none", "~"):
            # #432: the dossier has no branch yet, so the worktree's own is the wave's
            rc, shown = git_out(root, "branch", "--show-current")
            branch = shown.strip() if rc == 0 else ""
            if not branch:
                raise Refusal("the dossier has no `branch:` and `git branch --show-current` names none in %s" % root)
        own_trees, head = False, ""
        if args.package_worktrees and len(routed) > 1:
            listed = {c[0]: [e.strip().strip("`") for e in c[1].split(",") if e.strip()] for c in work_packages(dossier_text)}
            rows = {p: listed.get(p, []) + added.get(p, []) for p in routed}
            why = shared_path(rows)
            if not why:
                # a package worktree forks from X's head, so work X holds uncommitted would be missing from it
                left = uncommitted(root, [o for r in rows.values() for o in r])
                why = "%s has uncommitted work (%s)" % (root, ", ".join(left[:3])) if left else ""
            if why:
                grouped.append("SEQUENTIAL: %s; the implementers run one after another in %s" % (why, root))
            else:
                own_trees, head = True, git_out(root, "rev-parse", "HEAD")[1].strip()
        outdir = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(outdir, exist_ok=True)
        titles = {stem: text[:cc.sections(text)[0][1]] if cc.sections(text) else "" for stem, text in docs}
        items, lines, broken = [], [], []
        for pkg in sorted(routed):
            code = pkg.split()[0]
            crs, seen = "", set()
            for stem, body in routed[pkg]:
                if stem not in seen:
                    seen.add(stem)
                    crs += titles[stem]
                crs += body
            ns = copy.copy(args)
            ns.package = pkg
            ns.out = os.path.join(outdir, "fix-%s-%s.md" % (fm.get("id", "run"), code))
            pkg_root, pkg_branch = root, branch
            if own_trees:
                try:
                    pkg_root, pkg_branch = package_worktree(root, code, checked_out_branch(root) or branch, head)
                except Exception as err:  # a Refusal, or a profile that does not load: the package still runs
                    grouped.append("SEQUENTIAL: %s — no package worktree (%s); its implementer runs in %s"
                                   % (code, " ".join(str(err).split())[:200], root))
            ns.base, ns.pkg_root = base, pkg_root if pkg_root != root else ""
            ns.set = list(args.set) + ["MODE=fix", "CRS=" + crs]
            if pkg_root != root:
                ns.set += ["WORKTREE_DIR=" + pkg_root, "BRANCH=" + pkg_branch]
                if ns.test_command:
                    # a command that names X runs in the package's worktree instead
                    ns.test_command = re.sub(re.escape(root) + r"(?![\w.-])", lambda _m: pkg_root, ns.test_command)
            if ns.test_command and "{tests}" in ns.test_command:
                # the package's own proving tests, so the implementer runs only those
                tests = [t for _stem, body in routed[pkg] for t in cr_test_paths(body)]
                ns.test_command = ns.test_command.replace("{tests}", " ".join(dict.fromkeys(tests)))
            excerpts = cr_excerpts(routed[pkg], root)
            if excerpts and not any(x.startswith("CR_EXCERPTS=") for x in args.set):
                ns.set.append("CR_EXCERPTS=" + excerpts)
            ns.contract_paths = []
            ns.excerpt, ns.failures_from = [], None
            fields, _ = compose(ns)
            for field in fields:
                if field.name == "OWNED_PATHS" and added.get(pkg):
                    # #217: the CRs' other paths join the row's, before the stub-hint comments.
                    body = field.value.split("\n")
                    at = next((i for i, l in enumerate(body) if l.lstrip().startswith("#")), len(body))
                    field.value = "\n".join(body[:at] + added[pkg] + body[at:])
                if field.name in ABS_LIST_FIELDS:
                    absolutise_list_field(field, root)
            stage_oversized(fields, ns.out, root)
            write_payload(ns.out, fields, True, VERBATIM_FIELDS + ("CRS",))
            rc, out = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), ns.out,
                            "--kind", "implementer", "--host", args.host, "--worktree", pkg_root])
            if rc != 0:
                broken.append("LINT FAIL %s %s\n%s" % (code, ns.out, "\n".join(pw.findings(out.splitlines()) or out.splitlines()[-6:])))
                continue
            with open(ns.out, "rb") as fh:
                sha = hashlib.sha256(fh.read()).hexdigest()
            owned = unique_absolute(
                [e.strip().strip("`") for e in find_package_row(dossier_text, pkg)[1].split(",") if e.strip()] + added.get(pkg, []), pkg_root)
            items.append({"agentType": "agentic-software-development:implementer", "label": "FIX-" + code,
                          "payloadPath": ns.out, "payloadSha256": sha, "root": pkg_root,
                          "branch": pkg_branch, "base": base, "owned": owned,
                          "kind": "implementer", "mode": "fix", "pluginRoot": os.path.abspath(args.plugin_root)})
            if noticed_places(routed[pkg]):
                items[-1]["noticed"] = noticed_places(routed[pkg])
            lines.append("%s %d CR -> %s sha %s%s" % (code, len(routed[pkg]), ns.out, sha[:12],
                                                     " (+owns %s)" % ", ".join(added[pkg]) if added.get(pkg) else ""))
        if broken:
            print("\n".join(broken))
            return 1
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(items, fh, indent=1)
    except Refusal as err:
        print("compose_payloads: REFUSED — %s" % err, file=sys.stderr)
        return 1
    print("\n".join(grouped + lines))
    for item in items:
        print("ready kind=implementer sha256=%s payload=%s" % (item["payloadSha256"], item["payloadPath"]))
    print("ROUTED: %d CR to %d payload(s), all linted clean; UNROUTED: 0; wave args: %s" % (total, len(items), args.out))
    return 0


BATCH_FIELD = re.compile(r"^([ \t]*)([A-Z][A-Z0-9_]*):(?:[ \t]+(.*?))?[ \t]*$")


def batch_lines(text: str) -> list[list[str]]:
    """One argument list per payload line of a --batch file. `FIELD: value` and `FIELD: |` blocks
    (indented further than their FIELD line) below a payload line are that payload's --set values."""
    rows: list[list[str]] = []
    lines = text.split("\n")
    at = 0
    while at < len(lines):
        raw = lines[at]
        at += 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        field = BATCH_FIELD.match(raw)
        if field:
            if not rows:
                raise Refusal("--batch line %d: %s: comes before any payload line (--kind ... --out ...)" % (at, field.group(2)))
            value = field.group(3) or ""
            if value == "|":
                body: list[str] = []
                while at < len(lines) and (not lines[at].strip()
                                           or len(lines[at]) - len(lines[at].lstrip()) > len(field.group(1))):
                    body.append(lines[at])
                    at += 1
                value = textwrap.dedent("\n".join(body)).strip("\n")
            rows[-1] += ["--set", "%s=%s" % (field.group(2), value)]
            continue
        try:
            row = shlex.split(raw.split(" #", 1)[0].strip())
        except ValueError as err:
            raise Refusal("--batch line %d: %s; give a value of several lines as a `FIELD: |` block under the line" % (at, err))
        if row:
            rows.append(row)
    return rows


def option_value(argv: list[str], flag: str) -> str:
    """The value argparse would take for FLAG in ARGV (the last one wins), "" without it."""
    value = ""
    for i, tok in enumerate(argv):
        if tok == flag and i + 1 < len(argv):
            value = argv[i + 1]
        elif tok.startswith(flag + "="):
            value = tok.split("=", 1)[1]
    return value


def batch_main(path: str, argv: list[str]) -> int:
    """--batch: compose every line in this one process, the shared arguments first so a line's own value wins;
    then lint the composed payloads as one wave and write its manifest."""
    global _WAVE
    common: list[str] = []
    skip = False
    for tok in argv:
        if skip:
            skip = False
        elif tok == "--batch":
            skip = True
        elif not tok.startswith("--batch="):
            common.append(tok)
    try:
        with open(path, encoding="utf-8") as fh:
            rows = batch_lines(fh.read())
    except Refusal as err:
        print("compose_payloads: REFUSED — %s" % err, file=sys.stderr)
        return 1
    except OSError as err:
        print("compose_payloads: REFUSED — cannot read --batch %s: %s" % (path, err), file=sys.stderr)
        return 1
    if not rows:
        print("compose_payloads: REFUSED — --batch %s names no payload" % path, file=sys.stderr)
        return 1
    outs: dict[str, int] = {}
    for number, row in enumerate(rows, 1):
        out = option_value(common + row, "--out")
        if not out:
            continue
        first_line = outs.setdefault(os.path.abspath(out), number)
        if first_line != number:
            print("compose_payloads: REFUSED — --batch %s: payload lines %d and %d have the same --out %s; "
                  "give each payload its own file" % (path, first_line, number, out), file=sys.stderr)
            return 1
    manifest = "" if option_value(common, "--manifest") else os.path.abspath(path) + ".manifest"
    if manifest and os.path.exists(manifest):
        os.remove(manifest)  # this file's lines are the wave: a removed or renamed payload leaves no line
    bad = 0
    _WAVE = []
    try:
        for number, row in enumerate(rows, 1):
            try:
                rc = main((["--manifest", manifest] if manifest else []) + common + row)
            except SystemExit as err:  # argparse error or an unreadable file on this line
                rc = err.code if isinstance(err.code, int) else 2
            if rc != 0:
                bad += 1
                print("compose_payloads: batch line %d failed (exit %s): %s" % (number, rc, " ".join(row[:6])), file=sys.stderr)
        composed, _WAVE = _WAVE, None
        lint_rc = 0
        if composed:
            _, first, _ = composed[0]
            root = os.path.abspath(first.root)
            log = os.path.abspath(first.dossier) if first.log else ""
            finish = finish_command(os.path.abspath(first.manifest), root, first.dossier, first.log)
            lint_rc = lint_wave([(r, unfilled) for r, _, unfilled in composed], root, first.host,
                                "" if bad else log, finish, os.path.abspath(first.manifest), refused=bool(bad))
    finally:
        _WAVE = None
    print("compose_payloads: batch %d payload(s), %d failed%s" % (len(rows), bad, "; the lint failed, see FIX LIST" if lint_rc else ""))
    return 1 if bad or lint_rc else 0


COMMON_FLAGS = "--dossier <live dossier> --root <X> --host claude --out <X>/.agent-staging/payloads/<id>.md"
KIND_USAGE = {
    "implementer": (
        "required: " + COMMON_FLAGS + " --package <P> --contract-paths '<f1,f2>'",
        "optional: --test-command --hooks --manifest --set FIELD=VALUE --path-prepend --env-script --hook-outputs; fix round: --set MODE=fix --crs",
        "example: compose_payloads.py --kind implementer --dossier D.md --root X --host claude --out X/.agent-staging/payloads/P1.md --package P1 --contract-paths 'src/a.py' --test-command 'pytest'",
    ),
    "unit-test-author": (
        "required: " + COMMON_FLAGS + " --contract-paths '<f1,f2>'",
        "optional: --test-command --hooks --manifest --set FIELD=VALUE (SEAM_FACTS, CENSUS)",
        "example: compose_payloads.py --kind unit-test-author --dossier D.md --root X --host claude --out X/.agent-staging/payloads/UT1.md --contract-paths 'src/a.py'",
    ),
    "integration-test-author": (
        "required: " + COMMON_FLAGS + " --contract-paths '<f1,f2>'",
        "optional: --test-command --hooks --manifest --set FIELD=VALUE (SEAM_FACTS)",
        "example: compose_payloads.py --kind integration-test-author --dossier D.md --root X --host claude --out X/.agent-staging/payloads/IT1.md --contract-paths 'src/a.py'",
    ),
    "reviewer": (
        "required: " + COMMON_FLAGS + " --set LENS=<pass>",
        "optional: --review-base <sha> --review-shard FILE.json:N --failures-from LOG --manifest --set FIELD=VALUE",
        "example: compose_payloads.py --kind reviewer --dossier D.md --root X --host claude --out X/.agent-staging/payloads/R1.md --set LENS=style --review-base <sha>",
        "a pass: --run-evidence-from <run_tests log> --arbitrations-from-log; LENS=plan: --set READER=second (the product fields are filled)",
    ),
    "contract-reviewer": (
        "required: " + COMMON_FLAGS + " --contract-paths '<stub files, relative to --root>'",
        "optional: --set BASE_TEMPLATES=path:A-B (a base class outside the contract that a stub extends)",
        "example: compose_payloads.py --kind contract-reviewer --dossier D.md --root X --host claude --out X/.agent-staging/payloads/CR.md --contract-paths 'src/a.py'",
    ),
}
FILE_FORMS = {
    "--seal": "--seal <payload> [<payload> ...]",
    "--emit-prompt": "--emit-prompt <composed payload>",
    "--finish": "--finish <wave manifest> --root <X>",
    "--batch": "--batch <file> --dossier <D> --root <X>",
}
KINDS_LINE = "kinds: " + ", ".join(sorted(KIND_USAGE)) + "; other modes: --finish MANIFEST, --batch FILE, --seal PAYLOAD, --emit-prompt PAYLOAD, --standards-for ROLE, --refresh-contract PAYLOAD"
ARG_REFUSAL = re.compile(r"needs --|requires --|was not given|is required|needs --set|--set \w+=")


HELP_TEXT = """compose_payloads.py: compose one spawn payload with every mechanical field filled.
The call seals and lints what it composes. Per payload: wrote <path> kind=<kind> fill: <fields>, then
ready kind=<kind> sha256=<hash> payload=<path> (spawn it), pending ... (--finish later), or the FIX LIST.
A call with a missing flag prints the usage of that kind on stderr and exits 2 or 1.

Compose one payload (all kinds):
  --kind K --dossier <live dossier> --root <X> --host claude --out <path>
K = implementer | unit-test-author | integration-test-author | reviewer | contract-reviewer
  implementer:             --package <P> --contract-paths '<f1,f2>' [--test-command C] [--hooks H]
  unit-test-author:        --contract-paths '<f1,f2>' [--test-command C] [--hooks H]
  integration-test-author: --contract-paths '<f1,f2>' [--test-command C] [--hooks H]
  reviewer:                --set LENS=<pass> [--review-base SHA] [--review-shard FILE.json:N]
                           [--run-evidence-from LOG] [--arbitrations-from-log]
  contract-reviewer:       --contract-paths '<f1,f2>' [--set BASE_TEMPLATES=path:A-B]
Common optional: --manifest FILE (append the prepare_wave.py line), --set FIELD=VALUE (repeat;
  quote the value), --force (overwrite), --verbose (list filled fields), --stage-blocks (large blocks
  as staged files: a short pasted prompt), --plugin-root DIR,
  --contract-ref REF, --contract-extra HEADING, --excerpt FILE:A-B with --excerpt-field F,
  --no-stub-hints.
Implementer only: --path-prepend DIR, --env-script FILE, --hook-outputs STEP:GLOB,
  --failures-from LOG (fix round).
Reviewer only: --scope-rest, --scope-add LOCATION (both with --review-shard).

Other forms:
  --batch FILE [shared flags]       compose a wave: one payload per line of FILE, `FIELD: |` blocks
                                    under it; exit 1 if any line failed
  --finish MANIFEST --root X        seal, lint and hash a wave after its fields were edited
  --seal PAYLOAD...                 append the PAYLOAD-END sentinel to a hand-written payload
  --emit-prompt PAYLOAD             print the payload and its PAYLOAD_SHA256 line
  --standards-for ROLE --root X [--dossier D]   list the standards ROLE reads
  --refresh-contract PAYLOAD...  --root X --contract-paths '<f1,f2>'   re-read the contract
  --crs DOC[,DOC] [--assign ID=PKG] [--group-conflicts] [--package-worktrees] [--base SHA]
                                    route change requests to one fix payload per package
  --selftest                        run the built-in checks
Details: references/work-on/phase-4.md and references/payloads/<kind>.md."""

def usage_text(kind: str | None) -> str:
    """At most 12 lines: the usage for KIND, or the kind list when KIND is unknown."""
    if kind in KIND_USAGE:
        return "\n".join(("usage for --kind %s:" % kind,) + KIND_USAGE[kind] + ("see --help for every flag",))
    return "\n".join((KINDS_LINE, "every kind needs: " + COMMON_FLAGS, "see --help for every flag"))


class UsageParser(argparse.ArgumentParser):
    """An argument error prints the usage of the kind in the call, on stderr."""

    def error(self, message: str) -> None:
        kind = None
        argv = self.compose_argv
        for i, tok in enumerate(argv):
            if tok == "--kind" and i + 1 < len(argv):
                kind = argv[i + 1]
            elif tok.startswith("--kind="):
                kind = tok.split("=", 1)[1]
        print("compose_payloads: %s" % message, file=sys.stderr)
        form = next((v for k, v in FILE_FORMS.items() if ("argument %s:" % k) in message), "")
        print("the form: compose_payloads.py %s" % form if form else usage_text(kind), file=sys.stderr)
        sys.exit(2)


def main(argv: list[str]) -> int:
    parser = UsageParser(description=__doc__.split("\n")[0], add_help=False)
    parser.compose_argv = argv
    parser.add_argument("-h", "--help", action="store_true")
    parser.add_argument("--kind", choices=sorted(COMPOSERS))
    parser.add_argument("--dossier", help="the run's live dossier")
    parser.add_argument("--root", help="X — the base worktree the payload's paths resolve against")
    parser.add_argument("--host", choices=("claude",), default="claude")
    parser.add_argument("--out", help="where to write the composed payload")
    parser.add_argument("--package", help="the ## Work packages row (implementer)")
    parser.add_argument("--contract-paths", default="",
                        help="comma-separated contract files, absolute or relative to --root")
    parser.add_argument("--contract-ref", metavar="REF",
                        help="read each --contract-paths file at this commit instead of the working tree "
                             "(default: the dossier's contract_review SHA once its build log has a MERGE line)")
    parser.add_argument("--test-command")
    parser.add_argument("--hooks")
    parser.add_argument("--path-prepend", action="append", default=[], metavar="DIR",
                        help="implementer: a toolchain dir the run passes to run_tests.py --path-prepend; "
                        "the payload's COMMIT_ENV exports it before `git commit` (#458); repeatable")
    parser.add_argument("--env-script", metavar="FILE",
                        help="implementer: the run's run_tests.py --env-script; COMMIT_ENV sources it before `git commit`")
    parser.add_argument("--seal", metavar="PAYLOAD", nargs="+",
                        help="append the PAYLOAD-END sentinel to a hand-written payload (any kind) and exit; "
                        "re-seals a payload whose sentinel is stale (#460, #465)")
    parser.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE")
    parser.add_argument("--plugin-root", default=os.path.dirname(SCRIPTS_DIR))
    parser.add_argument("--manifest", help="append this spawn's prepare_wave.py manifest line")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--refresh-contract", nargs="+", metavar="PAYLOAD",
                        help="re-read --contract-paths and rewrite CONTRACT + CONTRACT_HASH in these payloads, in place")
    parser.add_argument("--review-base", metavar="SHA",
                        help="reviewer passes over product code and the tests lens: write the context map (CONTEXT_MAP) for SHA..HEAD; "
                             "a pass also gets SIGNALS from review_signals.py and the diff file (DIFF)")
    parser.add_argument("--review-shard", metavar="FILE.json:N",
                        help="reviewer passes over product code, with --review-base: shard N of the file review_shards.py --out wrote. SCOPE is "
                             "filled with the shard's files and the lines the change wrote in each; SIGNALS and DIFF hold "
                             "that shard's files only; a --set SCOPE that leaves a file of the shard out is refused")
    parser.add_argument("--scope-rest", action="store_true",
                        help="with --review-shard and --set SCOPE=<locations, one per line>: the follow-up pass over the locations "
                             "a lens did not reach on that shard. Refused unless the build log holds that part-read pass")
    parser.add_argument("--scope-add", action="append", default=[], metavar="LOCATION",
                        help="with --review-shard: one more SCOPE location, e.g. 'src/store.py :: Store.write_batch "
                             "(direct caller, unchanged)'; repeatable")
    parser.add_argument("--failures-from", metavar="LOG", help="fill FAILURES from run_tests.py's digest of LOG")
    parser.add_argument("--stage-blocks", action="store_true",
                        help="stage every large verbatim block (CRITERIA, CONTRACT, ...) as a file the payload names, so a spawn "
                             "that is not sent through a workflow pastes a short prompt")
    parser.add_argument("--run-evidence-from", metavar="LOG",
                        help="reviewer pass over product code: fill RUN_EVIDENCE from run_tests.py's digest of LOG (refused when the run failed)")
    parser.add_argument("--arbitrations-from-log", action="store_true",
                        help="reviewer pass over product code: fill ARBITRATIONS with every ARBITRATION, OWNER-RULING and "
                             "PROVISIONAL-RULING line of the dossier's build log, or `none` when it holds none")
    parser.add_argument("--excerpt", action="append", default=[], metavar="FILE:A-B",
                        help="paste lines A-B of FILE (bounded) into --excerpt-field; repeatable")
    parser.add_argument("--excerpt-field", metavar="FIELD", help="the payload field --excerpt fills")
    parser.add_argument("--hook-outputs", action="append", default=[], metavar="STEP:GLOB",
                        help="implementer: a path glob a named commit-hook step rewrites on every commit; repeatable")
    parser.add_argument("--contract-extra", action="append", default=[], metavar="HEADING",
                        help="append this `### HEADING` subsection of the dossier's `## Contract` "
                             "to CONTRACT (a Terraform table, a state machine the stub files "
                             "cannot carry); repeatable")
    parser.add_argument("--crs", metavar="DOC[,DOC...]", nargs="+",
                        help="implementer: route these change-request documents to one fix payload per owning package; --out is the phase4-wave args file")
    parser.add_argument("--assign", action="append", default=[], metavar="ID=PKG",
                        help="--crs: the package the orchestrator ruled for an UNROUTED id; repeatable")
    parser.add_argument("--group-conflicts", action="store_true",
                        help="--crs: fix packages that would own the same path become one package, not a CONFLICT")
    parser.add_argument("--package-worktrees", action="store_true",
                        help="--crs: two or more fix packages with no path in common get one worktree each "
                             "(<root>-<CODE>, branch <branch>-<code>), so the implementers run concurrently; "
                             "merge with merge_packages.py --wave-args")
    parser.add_argument("--base", metavar="SHA", help="--crs: the sha the fix round forks from (default HEAD of --root)")
    parser.add_argument("--no-stub-hints", action="store_true", help="leave the `# stub locations` aid out of OWNED_PATHS")
    parser.add_argument("--emit-prompt", metavar="PAYLOAD",
                        help="print PAYLOAD's bytes and its PAYLOAD_SHA256 line: the Claude Code spawn prompt")
    parser.add_argument("--finish", metavar="MANIFEST",
                        help="the wave manifest: repair, seal, lint and hash its payloads after edits")
    parser.add_argument("--log", action="store_true", help="append the PAYLOAD-LINT line to --dossier's build log")
    parser.add_argument("--expected-lines", help="test author: the manifest line's expected-lines")
    parser.add_argument("--flows", help="integration author: the manifest line's flows")
    parser.add_argument("--allow-path", action="append", default=[], help="the manifest line's allow-path; repeatable")
    parser.add_argument("--batch", metavar="FILE",
                        help="compose a whole wave in one call: FILE holds one payload per line (`#` comments), each line "
                             "the per-payload arguments (--kind, --out, --package, --test-command, --set ...) as shell words; "
                             "every other argument given here (--dossier, --root, --host, --manifest, ...) applies to all lines, "
                             "a line's own value wins. Every line runs; exit 1 when any was refused")
    parser.add_argument("--verbose", action="store_true", help="print every filled field name and the manifest line (default: one summary line)")
    parser.add_argument("--standards-for", metavar="ROLE",
                        help="print the layered standards ROLE reads (core, packs, repository files, glossary) for the "
                             "change in --dossier (or the whole repository without one) and exit; roles as in "
                             "skills/standards/packs/README.md, e.g. plan, implementer, reviewer:style, document-drafter")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)

    if args.help:
        print(HELP_TEXT)
        return 0
    if args.selftest:
        return selftest()
    if args.batch:
        return batch_main(args.batch, argv)
    if args.finish:
        return finish_main(args)
    if args.seal:
        for path in args.seal:
            if not os.path.isfile(path):
                return no_payload("--seal", path)
            try:
                print(seal_payload(path))
            except (Refusal, OSError) as err:
                print("compose_payloads: REFUSED — %s" % err, file=sys.stderr)
                return 1
        return 0
    if args.emit_prompt:
        if not os.path.isfile(args.emit_prompt):
            return no_payload("--emit-prompt", args.emit_prompt)
        try:
            sys.stdout.write(emit_prompt(args.emit_prompt))
        except Refusal as err:
            print("compose_payloads: REFUSED — %s" % err, file=sys.stderr)
            return 1
        return 0
    if args.standards_for:
        if not args.root:
            parser.error("--standards-for needs --root")
        root = os.path.abspath(args.root)
        args.contract_paths = [p for p in args.contract_paths.split(",") if p]
        try:
            text = read_text(args.dossier) if args.dossier else ""
            scope = scope_paths({"args": args, "dossier_text": text, "sets": {}}) if text else ["."]
            sys.stdout.write(standards_report(root, os.path.abspath(args.plugin_root), args.standards_for, scope))
        except Refusal as err:
            print("compose_payloads: REFUSED — %s" % err, file=sys.stderr)
            return 1
        return 0
    if args.refresh_contract:
        args.contract_paths = [p for p in args.contract_paths.split(",") if p]
        try:
            return refresh_contract(args)
        except Refusal as err:
            print("compose_payloads: REFUSED — %s" % err, file=sys.stderr)
            return 1

    missing_cli = [name for name, value in (
        ("--kind", args.kind), ("--dossier", args.dossier), ("--root", args.root),
        ("--host", args.host), ("--out", args.out),
    ) if not value]
    if missing_cli:
        parser.error("%s required unless --selftest" % ", ".join(missing_cli))
    args.contract_paths = [p for p in args.contract_paths.split(",") if p]
    if args.crs:
        args.crs = ",".join(args.crs)
        return route_main(args)

    try:
        fields, _root = compose(args)
        for field in fields:
            if field.name in ABS_LIST_FIELDS:
                absolutise_list_field(field, args.root)
        footprint = check_round_footprint(fields, os.path.abspath(args.root))  # before a large field is staged
        absolutise_path_fields(fields, os.path.abspath(args.root))
        stage_oversized(fields, args.out, args.root, args.stage_blocks)
        write_payload(args.out, fields, args.force,
                      VERBATIM_FIELDS + ((args.excerpt_field,) if args.excerpt else ()))
        if args.kind == "reviewer":
            proof_side_file(fields, args.dossier)
    except Refusal as err:
        print("compose_payloads: REFUSED — %s" % err, file=sys.stderr)
        if ARG_REFUSAL.search(str(err)):
            print(usage_text(args.kind), file=sys.stderr)
        return 1

    filled = [f.name for f in fields if not is_placeholder(f.value)]
    left = [f.name for f in fields if is_placeholder(f.value)]
    # Compact by default (one line a spawn): the filled names and the manifest
    # line echo are 200 calls' worth of context; --verbose prints them.
    if args.verbose:
        print("wrote %s" % os.path.abspath(args.out))
        print("filled: %s" % (", ".join(filled) or "none"))
    print("wrote %s kind=%s fill: %s" % (os.path.abspath(args.out), args.kind, ",".join(left) or "none"))
    if footprint:
        print("footprint: %s" % json.dumps(footprint))
    elif footprint is not None:
        print("footprint: none — PRIOR_CRS and SCOPE name no file: write each request's path in them and compose again")
    line = manifest_line(args, args.out, fields)
    named = bool(args.manifest)
    if not named:  # a single payload is a wave of one, with its own manifest for --finish
        args.manifest = os.path.abspath(args.out) + ".manifest"
        if os.path.exists(args.manifest):
            os.remove(args.manifest)
    row = append_manifest(args.manifest, line)
    if named:
        print("manifest: %s" % (line if args.verbose else "appended to " + args.manifest))
    if _WAVE is not None:
        _WAVE.append((row, args, left))
        return 0
    log = os.path.abspath(args.dossier) if args.log else ""
    root = os.path.abspath(args.root)
    manifest = os.path.abspath(args.manifest)
    finish = finish_command(manifest, root, args.dossier, args.log)
    return lint_wave([(row, left)], root, args.host, log, finish, manifest)


# ---------------------------------------------------------------------------
# --selftest
# ---------------------------------------------------------------------------

DOSSIER_FIXTURE = """---
id: W-014
title: Coalesce concurrent flush calls in FlushQueue
status: ready
created: 2026-08-10
updated: 2026-08-10
anchors:
  - src/flush.py:41
baseline_commit: 3f2611f
jira: PROJ-142
branch: fix/PROJ-142-flush-coalescing
worktree: ../repo-W-014
pr: null
blocked_by: []
adrs: []
---

## Problem

Concurrent flush() calls each open their own drain, so queued items reach the
store more than once (src/flush.py:41).

## Approach

Coalesce concurrent flush() calls behind a single drain.

Rejected: a global lock around the whole queue — serialises unrelated callers.

## Contract

see src/flush.py

## Work packages

| Package | Owned paths | Depends on |
|---|---|---|
| P1 flush coalescing | src/flush.py | — |
| P2 reload guard | src/reload.py | P1 |

## Acceptance criteria

1. With 3 parallel flush(batch_size=10) calls and 5 queued items, the store
   receives each item one time. (owner: tests/integration/test_flush_flow.py; env: local)
2. flush() on an empty queue returns 0 and writes nothing. (owner: tests/unit/test_flush.py; env: local)

## Build log

- secret build-log line that must never reach a blind author
"""

CONTRACT_FIXTURE = """class FlushQueue:
    def flush(self, batch_size: int) -> int:
        \"\"\"Drains the queue. Returns the count written.\"\"\"

    def _drain(self) -> None:
        \"\"\"Coalesces concurrent callers behind one drain.\"\"\"
"""


def _run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout + proc.stderr


PLACEHOLDER_FILL = {
    # judgement fields -> a plausible value used to check the FILLED payload
    # lints clean. Path-shaped fields get a real fixture path; everything
    # else gets descriptive text.
    "TEST_COMMAND": "pytest -q",
    "HOOKS": "none",
    "CI_ENVIRONMENT": "none",
    "OWNED_PATHS": "src/flush.py",
    "TICKET_KEY": "PROJ-142",
    "PROMISE_CHECKLIST": "flush — return meaning: with 3 items queued, assert the "
                          "return value equals 3",
    "TEST_FRAMEWORK": "pytest; plain assert; run with `pytest tests/unit -q`",
    "CONVENTIONS": "Derive Debug on every constructed type.",
    "VOCABULARY": "drain, coalesce, batch",
    "FIXTURES": "FlushQueue(store=FakeStore())",
    "STYLE_PATHS": "__STYLE_PATH__",
    "STYLE_SAMPLE": "def test_x():\\n    pass",
    "HARNESS": "the app_client fixture stands up the real app",
    "BOUNDARIES": "IClock",
    "CONTEXT_DOCS": "__STYLE_PATH__",
    "SCOPE": "src/flush.py :: FlushQueue.flush (changed)",
    "RUN_EVIDENCE": "3 passed",
    "RULES": "none",
    "CRS": "CR-1: rename x",
    "TEST_PATHS": "__NEW_TEST_PATH__",
}


def _fill_placeholders(text: str, real_style_path: str, new_test_path: str) -> str:
    def repl(match: re.Match) -> str:
        field = match.group(1)
        value = PLACEHOLDER_FILL.get(field, "a plausible value")
        value = value.replace("__STYLE_PATH__", real_style_path).replace("__NEW_TEST_PATH__", new_test_path)
        return value
    return re.sub(r"@@FILL_([A-Z_]+)@@[^\n]*", repl, text)


def selftest_blind_inputs(failures: list[str]) -> None:
    """#401 referenced types in SUPPORT, #403 the PAYLOAD-END sentinel, #404
    --contract-ref. Everything lives in one throwaway git repo under a temp dir."""
    import contextlib
    import io

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            failures.append("%s%s" % (name, (": " + detail) if detail else ""))

    def git(root: str, *argv: str) -> str:
        rc, out = git_out(root, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *argv)
        return out.strip()

    stub = ("/// <summary>Reads each <see cref=\"DecisionRecord\"/> from <see cref=\"IRevisionStore\"/>, derives keys "
            "via KeyHelper and consults MissingThing.</summary>\n"
            "public sealed class Handler\n{\n"
            "    public Task<int> Handle(DecisionRecord record, IRevisionStore store) { throw new NotImplementedException(); }\n}\n")
    merged = stub.replace("throw new NotImplementedException();", "return SECRETBODY;")
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(root, "src"))
        git(root, "init", "-q")
        with open(os.path.join(root, "src", "Records.cs"), "w", encoding="utf-8") as fh:
            fh.write("/// <summary>A QC decision.</summary>\npublic record DecisionRecord(string Id, int Score);\n\n"
                     "public interface IRevisionStore\n{\n    Task<DecisionRecord> Load(string id);\n}\n\n"
                     "public static class KeyHelper\n{\n    public static string Key(string id)\n    {\n"
                     "        return \"k\" + id; // KEYBODY\n    }\n}\n")
        with open(os.path.join(root, "src", "Handler.cs"), "w", encoding="utf-8") as fh:
            fh.write(stub)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "contract")
        sha = git(root, "rev-parse", "HEAD")
        with open(os.path.join(root, "src", "Handler.cs"), "w", encoding="utf-8") as fh:
            fh.write(merged)
        git(root, "commit", "-q", "-am", "merge")
        plugin_root = os.path.join(tmp, "plugin")
        os.makedirs(os.path.join(plugin_root, "skills", "standards"))
        with open(os.path.join(plugin_root, "skills", "standards", "engineering-standards.md"), "w", encoding="utf-8") as fh:
            fh.write("# standards\n")
        pre = os.path.join(tmp, "pre.md")
        post = os.path.join(tmp, "post.md")
        with open(pre, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("worktree: ../repo-W-014", "worktree: ../repo"))
        with open(post, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("adrs: []\n", "adrs: []\ncontract_review: %s\n" % sha, 1)
                     .rstrip("\n") + "\n- MERGE P1 merged at %s\n" % git(root, "rev-parse", "HEAD"))

        def compose_to(name: str, dossier: str, extra: list[str], kind: str = "unit-test-author") -> tuple[int, str, str]:
            out = os.path.join(tmp, name)
            err = io.StringIO()
            with contextlib.redirect_stdout(err), contextlib.redirect_stderr(err):
                rc = main(["--kind", kind, "--dossier", dossier, "--root", root, "--out", out, "--host", "claude",
                           "--plugin-root", plugin_root, "--force", "--contract-paths", "src/Handler.cs"] + extra)
            return rc, (read_text(out) if os.path.isfile(out) else ""), err.getvalue()

        # --- #401 ---
        rc, text, out = compose_to("UT-types.md", pre, [])
        support = parsed_field(text, "SUPPORT") or ""
        check("#401: the record the handler reads is pasted into SUPPORT", rc == 0 and "record DecisionRecord(string Id, int Score);" in support, support[:300])
        check("#401: the port is pasted into SUPPORT", "interface IRevisionStore" in support and "Task<DecisionRecord> Load(string id);" in support)
        for label, rel, name, source, keep in ss.BODY_CASES:
            view = type_view(source, name, rel)
            check("type view, %s: no body, shape kept" % label, "SECRET" not in view and all(k in view for k in keep), view)
        view = type_view("pub trait T {\n    fn f() { SECRET \"\n", "T", "a.rs")
        check("type view of a source that cannot be read: the first line only", view.startswith("pub trait T\n") and "SECRET" not in view, view)
        check("#401: the key helper named in prose is pasted, its body elided", "class KeyHelper" in support and "public static string Key(string id)" in support and "{ ... }" in support and "KEYBODY" not in support, support)
        check("#401: a type no declaration exists for is listed by name, not dropped",
              "UNRESOLVED-TYPES" in support and "MissingThing" in support and "MissingThing" in out, support)
        check("#401: CONTRACT stays the contract file's bytes", "class Handler" in (parsed_field(text, "CONTRACT") or "") and "DecisionRecord(string Id" not in (parsed_field(text, "CONTRACT") or ""))
        rc, itext, _ = compose_to("IT-types.md", pre, [], kind="integration-test-author")
        check("#401: the integration author gets the same types", rc == 0 and "interface IRevisionStore" in (parsed_field(itext, "SUPPORT") or ""))
        rc, mtext, _ = compose_to("UT-set.md", pre, ["--set", "SUPPORT=hand note"])
        check("#401: a hand-set SUPPORT is kept, the views follow it", "hand note" in (parsed_field(mtext, "SUPPORT") or "") and "record DecisionRecord" in (parsed_field(mtext, "SUPPORT") or ""))
        check("#401: names a contract declares itself are not looked up", "Handler" not in support.replace("class Handler", ""), support)
        py_names = referenced_type_names("class Flush:\n    def run(self, rec: DecisionRow, port: StorePort) -> None:\n        \"\"\"Reads the Ledger.\"\"\"\n")
        check("#401: python signatures and doc prose name their types", py_names[:3] == ["DecisionRow", "StorePort", "Ledger"], str(py_names))

        # --- #857: the signatures of the existing collaborators a contract file imports reach SUPPORT ---
        ts_files = {
            "src/orders.ts": "import { fetchOrder, type Row } from \"./repo\"\nimport { z } from \"zod\"\n"
                             "import { notify } from \"./notify\"\n"
                             "export function placeOrder(id: string): Promise<Row> { throw new Error(\"todo\") }\n",
            "src/repo.ts": "export async function fetchOrder(id: string, tx?: Tx): Promise<Row | null> {\n  return REPOBODY\n}\n"
                           "export interface Row { id: string }\n",
            "src/notify.ts": "export const notify = (to: string, body: string): Promise<void> => {\n  return NOTIFYBODY\n}\n",
        }
        for rel, body in ts_files.items():
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(body)
        rc, ctext, _ = compose_to("UT-collab.md", pre, ["--contract-paths", "src/orders.ts"])
        csupport = parsed_field(ctext, "SUPPORT") or ""
        check("#857: an imported repository function is staged as a signature in SUPPORT",
              rc == 0 and "# collaborator fetchOrder (existing, src/repo.ts" in csupport
              and "export async function fetchOrder(id: string, tx?: Tx): Promise<Row | null> { ... }" in csupport, csupport)
        check("#857: an imported arrow const is staged with its signature", "export const notify = (to: string, body: string): Promise<void> =>" in csupport, csupport)
        check("#857: a collaborator's body is never staged", "REPOBODY" not in csupport and "NOTIFYBODY" not in csupport, csupport)
        check("#857: a package import and the contract's own member are not staged", "zod" not in csupport and "placeOrder" not in csupport, csupport)
        for rel in ts_files:
            os.remove(os.path.join(root, rel))

        # --- #929: a collaborator behind a tsconfig path alias ---
        alias_files = {
            "tsconfig.json": '{ // aliases\n  "compilerOptions": {"paths": {"@/*": ["./src/*"]},},\n}\n',
            "src/orders.ts": "import { fetchOrder } from \"@/repo\"\n"
                             "export function placeOrder(id: string): void { throw new Error(\"todo\") }\n",
            "src/repo.ts": "export async function fetchOrder(id: string): Promise<void> {\n  return REPOBODY\n}\n",
        }
        for rel, body in alias_files.items():
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(body)
        _TREE_CACHE.clear()
        rc, ctext, out = compose_to("UT-alias.md", pre, ["--contract-paths", "src/orders.ts"])
        csupport = parsed_field(ctext, "SUPPORT") or ""
        check("#929: a collaborator imported through a path alias is staged as a signature",
              rc == 0 and "# collaborator fetchOrder (existing, src/repo.ts" in csupport and "REPOBODY" not in csupport, csupport or out)
        for rel in alias_files:
            os.remove(os.path.join(root, rel))

        # --- #929: the module-private schemas behind an exported type reach SUPPORT ---
        zod_files = {
            "src/price.ts": "import { CostModel, Plain } from \"./model\";\n"
                            "export function price(model: CostModel, plain: Plain): number { throw new Error(\"todo\"); }\n",
            "src/model.ts": "import { type CostModelDefinition } from \"./definition\";\n"
                            "export interface CostModel { definition: CostModelDefinition }\n"
                            "export interface Plain { id: PlainId }\nexport type PlainId = string;\n",
            "src/definition.ts": "import { z } from \"zod\";\nimport { moneySchema as money } from \"./money\";\n\n"
                                 "const rowSchema = z.object({ amount: money, label: z.string() });\n\n"
                                 "/** The stored shape. */\n"
                                 "const definitionShape = z.strictObject({\n  rows: z.array(rowSchema),\n"
                                 "  total: z.number(),\n});\n\n"
                                 "export type CostModelDefinition = z.infer<typeof definitionShape>;\n",
            "src/money.ts": "import { z } from \"zod\";\n\n"
                            "const currency = z.enum([\"EUR\"]);\n"
                            "export const moneySchema = z.object({ cents: z.number(), currency });\n",
        }
        for rel, body in zod_files.items():
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(body)
        for kind, name in (("unit-test-author", "UT-zod.md"), ("integration-test-author", "IT-zod.md")):
            rc, ztext, out = compose_to(name, pre, ["--contract-paths", "src/price.ts"], kind=kind)
            zsupport = parsed_field(ztext, "SUPPORT") or ""
            marked = ["# type-source %s (%s; existing, src/%s)" % (n, ss.PRIVATE_MARK, f)
                      for n, f in (("definitionShape", "definition.ts"), ("rowSchema", "definition.ts"),
                                   ("currency", "money.ts"))]
            check("#929: %s gets the private shape and the schemas it composes, each marked module-private" % kind,
                  rc == 0 and all(m in zsupport for m in marked) and "const definitionShape = z.strictObject({" in zsupport
                  and "/** The stored shape. */" in zsupport and "const rowSchema = z.object(" in zsupport,
                  zsupport or out)
            check("#929: %s gets the exported declarations on the way, not marked" % kind,
                  "# type-source CostModelDefinition (exported;" in zsupport
                  and "# type-source moneySchema (exported;" in zsupport, zsupport)
        for rel, body in {"src/price.ts": "import { Plain } from \"./model\";\n"
                                          "export function price(plain: Plain): number { throw new Error(\"todo\"); }\n"}.items():
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(body)
        _TREE_CACHE.clear()
        rc, ztext, _ = compose_to("UT-plain.md", pre, ["--contract-paths", "src/price.ts"])
        zsupport = parsed_field(ztext, "SUPPORT") or ""
        check("#929: a type whose whole closure is exported stages no source excerpt",
              rc == 0 and "interface Plain" in zsupport and "type-source" not in zsupport
              and ss.PRIVATE_MARK not in zsupport, zsupport)
        for rel in zod_files:
            os.remove(os.path.join(root, rel))

        # --- #929 review: a class view holds no body, and an import that cannot be followed is named ---
        leak_files = {
            "src/use.ts": "import { Meter } from \"./meter\";\n"
                          "export function use(meter: Meter): number { throw new Error(\"todo\"); }\n",
            "src/meter.ts": "import { Unit } from \"@/unit\";\n"
                            "export class Meter {\n  read(unit: Unit): number {\n    return SECRET_BODY;\n  }\n}\n",
        }
        for rel, body in leak_files.items():
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(body)
        _TREE_CACHE.clear()
        rc, ztext, out = compose_to("UT-leak.md", pre, ["--contract-paths", "src/use.ts"])
        zsupport = parsed_field(ztext, "SUPPORT") or ""
        check("#929: a class in SUPPORT keeps its method signatures and no body",
              rc == 0 and "read(unit: Unit): number { ... }" in zsupport and "SECRET_BODY" not in zsupport, zsupport or out)
        check("#929: an alias import that cannot be followed is named in SUPPORT",
              "# UNRESOLVED: Unit " in zsupport, zsupport)
        for rel in leak_files:
            os.remove(os.path.join(root, rel))

        # --- #403 ---
        lines = [l for l in text.split("\n") if l.strip()]
        check("#403: the last non-empty line is PAYLOAD-END: <label> <hash>", re.fullmatch(r"PAYLOAD-END: UT-types [0-9a-f]{8}", lines[-1]) is not None, lines[-1])
        check("#403: the sentinel appears nowhere else in the payload", text.count(lines[-1]) == 1 and text.count("PAYLOAD-END") == 1)
        rc, text2, _ = compose_to("UT-other.md", pre, [])
        check("#403: two payloads have two sentinels", [l for l in text2.split("\n") if l.strip()][-1] != lines[-1])
        rc, _t, out = compose_to("UT-clash.md", pre, ["--set", "CONVENTIONS=x\n  PAYLOAD-END: fake"])
        check("#403: a field carrying a sentinel-shaped line is refused", rc == 1 and "PAYLOAD-END" in out, out[-200:])

        # --- #404 ---
        rc, t, out = compose_to("UT-head.md", pre, [])
        check("a pre-merge dossier reads the working tree (baseline)", rc == 0 and "SECRETBODY" in (parsed_field(t, "CONTRACT") or ""))
        rc, t, out = compose_to("UT-ref.md", pre, ["--contract-ref", sha])
        c = parsed_field(t, "CONTRACT") or ""
        check("#404: --contract-ref pastes the stub at that commit", rc == 0 and "SECRETBODY" not in c and "NotImplementedException" in c, c)
        rc, t, out = compose_to("UT-merge.md", post, [])
        c = parsed_field(t, "CONTRACT") or ""
        check("#404: after a MERGE line the contract_review SHA is the default ref", rc == 0 and "SECRETBODY" not in c and "NotImplementedException" in c, c)
        rc, _t, out = compose_to("UT-bad.md", pre, ["--contract-ref", "deadbeefdeadbeef"])
        check("#404: an unknown ref is refused", rc == 1 and "--contract-ref" in out, out[-200:])
        rc, _t, out = compose_to("UT-gone.md", pre, ["--contract-ref", sha, "--contract-paths", "src/Handler.cs,src/Later.cs"])
        check("#404: a path absent at the ref is refused by name", rc == 1 and "src/Later.cs" in out, out[-200:])
        rc, _t, out = compose_to("UT-ref2.md", post, ["--contract-ref", sha], kind="integration-test-author")
        check("#404: the integration author reads at the ref too", rc == 0 and "SECRETBODY" not in _t)


CORE_FIXTURE = """# core fixture

## How they apply

- They bind generation and review.

## Citable rules

| ID | Priority | Rule |
|---|---|---|
| 1002 | critical | Never select star. |
| 4001 | must | Tests are deterministic. |

## Plugin rules

| ID | Priority | Rule |
|---|---|---|
| ASD 1 | must | Expected failures are values. |

### Tests

| ID | Priority | Rule |
|---|---|---|
| ASD 9 | must | Replay the committed migrations. |

## Security

- secure fixture line
"""

PACK_FIXTURES = {
    "uipack": "---\npack: uipack\nsummary: ui\ndetect:\n  - package.json :: \"react\"\\s*:\ndiff:\n  - \"**/*.tsx\"\n"
              "roles: [implementer, unit-test-author, reviewer:style]\n---\n\n# UI\n\n- **UI 1.** ui rule body.\n",
    "pypack": "---\npack: pypack\nsummary: py\ndetect:\n  - pyproject.toml, requirements*.txt :: ^\\s*sqlx\\b\ndiff:\n  - \"src/**\"\n"
              "roles: [reviewer, integration-test-author, unit-test-author]\n---\n\n# PY\n\n- **PY 1.** py rule body.\n",
    "optin": "---\npack: optin\nsummary: opt-in only\ndetect: []\nroles: [implementer, plan]\n---\n\n# OPT\n\n- **OPT 1.** opt rule.\n",
}


def selftest_standards(failures: list[str]) -> None:
    """The layered standards: pack parsing, detection, diff gating, role slicing, the profile's
    enable/disable/override, REPO_STANDARDS, the test authors' staged STANDARDS, the glossary,
    and the repository knowledge (REPO_KNOWLEDGE)."""
    import contextlib
    import io

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            failures.append("standards: %s%s" % (name, (": " + str(detail)[:600]) if detail else ""))

    # The shipped packs: each parses, stays short, names its own file, and names no one company's repo.
    real_root = os.path.dirname(SCRIPTS_DIR)
    try:
        shipped = load_packs(real_root)
        check("the plugin ships packs", len(shipped) >= 5, [p["name"] for p in shipped])
        for pack in shipped:
            n = read_text(pack["path"]).count("\n")
            check("pack %s is at most 80 lines" % pack["name"], n <= 80, n)
            check("pack %s has a summary" % pack["name"], bool(pack["summary"]))
    except Refusal as err:
        check("every shipped pack parses", False, err)
    for rel in ("skills/standards/engineering-standards.md", "skills/standards/packs"):
        full = os.path.join(real_root, rel)
        files = [full] if os.path.isfile(full) else [os.path.join(full, f) for f in os.listdir(full)]
        for f in files:
            check("%s names no source repository" % os.path.relpath(f, real_root),
                  "envoy" not in read_text(f).lower())
    try:
        parse_pack("---\npack: x\nroles: [wizard]\n---\nbody", "x")
        check("a pack with an unknown role is refused", False)
    except Refusal as err:
        check("a pack with an unknown role names it", "wizard" in str(err), err)

    saved_env = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR")}
    saved_dir = rp.PACKS_DIR
    try:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = os.path.join(tmp, "plugin")
            packs_dir = os.path.join(plugin, "skills", "standards", "packs")
            os.makedirs(packs_dir)
            with open(os.path.join(plugin, "skills", "standards", "engineering-standards.md"), "w") as fh:
                fh.write(CORE_FIXTURE)
            for name, text in PACK_FIXTURES.items():
                with open(os.path.join(packs_dir, name + ".md"), "w") as fh:
                    fh.write(text)
            os.makedirs(os.path.join(plugin, "references", "reviewer-lenses"))
            for lens_name in ("code",):
                with open(os.path.join(plugin, "references", "reviewer-lenses", lens_name + ".md"), "w") as fh:
                    fh.write("## LENS: %s\n" % lens_name)
            rp.PACKS_DIR = packs_dir
            os.environ.pop("ASD_PROFILE", None)
            os.environ["ASD_PROFILES_DIR"] = os.path.join(tmp, "no-profiles")
            root = os.path.join(tmp, "repo")
            for d in ("web", "src", "docs", "tests"):
                os.makedirs(os.path.join(root, d))
            with open(os.path.join(root, "web", "package.json"), "w") as fh:
                fh.write('{"dependencies": {"react": "19"}}')
            for rel, text in (("src/flush.py", CONTRACT_FIXTURE), ("web/App.tsx", "export {}\n"),
                              ("docs/ui.md", "# repo UI rules\n- REPO UI 1.\n"),
                              ("docs/review.md", "# repo review rules\n"), ("GLOSSARY.md", "# Glossary\n**Drain**: ...\n")):
                with open(os.path.join(root, rel), "w") as fh:
                    fh.write(text)
            dossier = os.path.join(root, "W-014.md")
            with open(dossier, "w") as fh:
                fh.write(DOSSIER_FIXTURE.replace("| P2 reload guard | src/reload.py | P1 |",
                                                 "| P2 reload guard | src/reload.py | P1 |\n| P3 panel | web/ | — |"))
            no_profile = rp.load(root)

            def sel(role, scope, profile=None):
                return select_standards(root, plugin, role, scope, profile or no_profile)

            names = lambda r: [p["name"] for p in r["packs"]]
            check("detected and in scope: the ui pack reaches the implementer",
                  names(sel("implementer", ["web/App.tsx"])) == ["uipack"], names(sel("implementer", ["web/App.tsx"])))
            check("diff gating: a backend-only scope does not load the ui pack",
                  names(sel("implementer", ["src/flush.py"])) == [])
            check("an owned directory matches the files under it", names(sel("implementer", ["web/"])) == ["uipack"])
            check("roles: the architecture lens takes no style-only pack",
                  names(sel("reviewer:architecture", ["web/App.tsx"])) == [])
            check("roles: reviewer:style takes it", names(sel("reviewer:style", ["web/App.tsx"])) == ["uipack"])
            check("roles: a pack for one question set reaches the passes that ask it, and no other pass",
                  names(sel("reviewer:design", ["web/App.tsx"])) == ["uipack"] and names(sel("reviewer:surface", ["web/App.tsx"])) == ["uipack"]
                  and names(sel("reviewer:defects", ["web/App.tsx"])) == ["uipack"] and names(sel("reviewer:simplicity", ["web/App.tsx"])) == [])
            check("not detected: the py pack stays out", names(sel("reviewer:architecture", ["src/flush.py"])) == [])
            with open(os.path.join(root, "requirements-dev.txt"), "w") as fh:
                fh.write("sqlx==1\n")
            check("a second manifest glob detects the py pack, for every lens",
                  names(sel("reviewer:correctness", ["src/flush.py"])) == ["pypack"])
            check("no detect line: an opt-in pack stays out without the profile",
                  names(sel("implementer", ["src/flush.py"])) == [])

            prof_path = os.path.join(tmp, "profile.json")

            def with_profile(doc):
                with open(prof_path, "w") as fh:
                    json.dump(doc, fh)
                os.environ["ASD_PROFILE"] = prof_path
                return rp.load(root)

            prof = with_profile({"packs": {"enable": ["optin"], "disable": ["pypack"],
                                           "override": {"uipack": ["docs/ui.md"]}},
                                 "standards": {"reviewer": ["docs/review.md"], "reviewer:style": ["docs/ui.md"]},
                                 "glossary": "GLOSSARY.md"})
            check("profile enable: the opt-in pack loads, for plan too",
                  names(sel("implementer", ["src/flush.py"], prof)) == ["optin"]
                  and names(sel("reviewer:plan", [], prof)) == ["optin"])
            check("profile disable: the detected py pack is gone",
                  names(sel("reviewer:correctness", ["src/flush.py"], prof)) == [])
            r = sel("implementer", ["web/App.tsx"], prof)
            check("profile override: the repo file replaces the pack",
                  "uipack" not in names(r) and r["repo"] == [os.path.join(root, "docs", "ui.md")], r["repo"])
            r = sel("reviewer:style", ["web/App.tsx"], prof)
            check("REPO_STANDARDS: lens role first, then every lens, override once",
                  r["repo"] == [os.path.join(root, "docs", "ui.md"), os.path.join(root, "docs", "review.md")], r["repo"])
            bad = with_profile({"standards": {"implementer": ["docs/missing.md"]}})
            try:
                sel("implementer", [], bad)
                check("a missing repo standard is refused", False)
            except Refusal as err:
                check("a missing repo standard is named", "docs/missing.md" in str(err), err)

            # End to end, through main(): the payload fields each role gets.
            def compose_to(name, argv):
                out_path = os.path.join(root, ".agent-staging", "payloads", name)
                out_io, err_io = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
                    rc = main(argv + ["--dossier", dossier, "--root", root, "--out", out_path,
                                      "--plugin-root", plugin, "--force"])
                return rc, (read_text(out_path) if rc == 0 else out_io.getvalue() + err_io.getvalue())

            os.environ.pop("ASD_PROFILE", None)
            rc, text = compose_to("impl-none.md", ["--kind", "implementer", "--package", "P1", "--contract-paths",
                                                   "src/flush.py", "--test-command", "pytest -q", "--hooks", "none"])
            check("no profile, no pack in scope: the implementer payload carries STANDARDS only",
                  rc == 0 and "STANDARDS: %s" % os.path.join(plugin, "skills", "standards", "engineering-standards.md") in text
                  and "PACKS" not in text and "REPO_STANDARDS" not in text and "VOCABULARY" not in text, text)
            check("a build payload's SELF_CHECK measures the package's own worktree from where its branch started (no --base)",
                  rc == 0 and ("fact_gate.py --self --root %s-P1\n" % root) in text, text)
            rc, text = compose_to("impl-ui.md", ["--kind", "implementer", "--package", "P3", "--contract-paths",
                                                 "src/flush.py", "--test-command", "pytest -q", "--hooks", "none"])
            check("a package that owns UI paths gets the ui pack in PACKS",
                  rc == 0 and "PACKS: |" in text and os.path.join(packs_dir, "uipack.md") in text, text)
            rc, text = compose_to("ut.md", ["--kind", "unit-test-author", "--contract-paths", "src/flush.py"])
            staged = os.path.join(root, ".agent-staging", "standards-unit-test-author.md")
            check("the unit author gets a staged STANDARDS", rc == 0 and "STANDARDS: %s" % staged in text, text)
            slice_text = read_text(staged) if os.path.isfile(staged) else ""
            check("the unit author's slice: how they apply, the 4xxx rows, the Tests part, its packs",
                  "They bind generation" in slice_text and "| 4001 |" in slice_text and "ASD 9" in slice_text
                  and "PY 1" in slice_text and "Precedence" in slice_text, slice_text)
            check("the unit author's slice leaves out the rest of the core",
                  "| 1002 |" not in slice_text and "ASD 1 |" not in slice_text and "secure fixture" not in slice_text,
                  slice_text)
            rc, text = compose_to("it.md", ["--kind", "integration-test-author", "--contract-paths", "src/flush.py"])
            check("the integration author gets a staged STANDARDS too", rc == 0 and
                  "STANDARDS: %s" % os.path.join(root, ".agent-staging", "standards-integration-test-author.md") in text, text)
            with_profile({"standards": {"unit-test-author": ["docs/review.md"]}, "glossary": "GLOSSARY.md"})
            rc, text = compose_to("ut2.md", ["--kind", "unit-test-author", "--contract-paths", "src/flush.py"])
            repo_staged = os.path.join(root, ".agent-staging", "repo-standards-unit-test-author.md")
            check("the unit author's REPO_STANDARDS is a staged copy",
                  rc == 0 and "REPO_STANDARDS: %s" % repo_staged in text
                  and "repo review rules" in (read_text(repo_staged) if os.path.isfile(repo_staged) else ""), text)
            check("the glossary fills the unit author's VOCABULARY from a staged copy",
                  "VOCABULARY: the terms of the project glossary, %s" % os.path.join(root, ".agent-staging", "glossary.md")
                  in text and "@@FILL_VOCABULARY@@" not in text, text)
            rc, text = compose_to("ut3.md", ["--kind", "unit-test-author", "--contract-paths", "src/flush.py",
                                             "--set", "VOCABULARY=drain, batch"])
            check("--set VOCABULARY wins over the glossary", rc == 0 and "VOCABULARY: drain, batch" in text, text)
            rc, text = compose_to("rv-style.md", ["--kind", "reviewer", "--set", "LENS=design"])
            check("the pass that asks the style set gets the glossary path as VOCABULARY",
                  rc == 0 and "VOCABULARY: %s" % os.path.join(root, "GLOSSARY.md") in text, text)
            rc, text = compose_to("rv-arch.md", ["--kind", "reviewer", "--set", "LENS=architecture"])
            check("a pass without the style set gets no VOCABULARY", rc == 0 and "VOCABULARY" not in text, text)
            # --- #931: no glossary composes with VOCABULARY none, without --set ---
            for label, doc in (("no glossary key", {}), ("an absent glossary file", {"glossary": "NOWHERE.md"})):
                with_profile(doc)
                rc, text = compose_to("ut-vocab.md", ["--kind", "unit-test-author", "--contract-paths", "src/flush.py"])
                check("#931: %s gives the unit author VOCABULARY none" % label,
                      rc == 0 and "\nVOCABULARY: none\n" in text and "@@FILL_VOCABULARY@@" not in text, text)
                lint = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "check_payload.py"),
                                       os.path.join(root, ".agent-staging", "payloads", "ut-vocab.md"),
                                       "--kind", "unit-test-author", "--host", "claude"], capture_output=True, text=True)
                check("#931: %s: check_payload.py has no VOCABULARY finding" % label,
                      "VOCABULARY" not in lint.stdout + lint.stderr, lint.stdout + lint.stderr)
                rc, text = compose_to("impl-vocab.md", ["--kind", "implementer", "--package", "P1", "--contract-paths",
                                                        "src/flush.py", "--test-command", "pytest -q", "--hooks", "none"])
                check("#931: %s leaves the implementer's optional VOCABULARY out" % label,
                      rc == 0 and "VOCABULARY" not in text, text)
            # A glossary the repository deleted never stops a build: composed as with no glossary, one warning.
            with_profile({"glossary": "docs/gone.md"})
            for name, argv, role in (("gone-ut.md", ["--kind", "unit-test-author", "--contract-paths", "src/flush.py"], "unit author"),
                                     ("gone-impl.md", ["--kind", "implementer", "--package", "P1", "--contract-paths",
                                                       "src/flush.py", "--test-command", "pytest -q", "--hooks", "none"],
                                      "implementer"),
                                     ("gone-rv.md", ["--kind", "reviewer", "--set", "LENS=design"], "style pass")):
                _WARNED.clear()
                err_w = io.StringIO()
                out_path = os.path.join(root, ".agent-staging", "payloads", name)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_w):
                    rc = main(argv + ["--dossier", dossier, "--root", root, "--out", out_path,
                                      "--plugin-root", plugin, "--force"])
                text = read_text(out_path) if rc == 0 else ""
                vocab = ("\nVOCABULARY: none\n" in text) if name == "gone-ut.md" else "VOCABULARY" not in text
                check("a missing glossary composes the %s payload as with no glossary" % role,
                      rc == 0 and vocab and "gone.md" not in text, err_w.getvalue() + text)
                check("a missing glossary warns the %s, naming the profile key and the path" % role,
                      "WARN:" in err_w.getvalue() and "`glossary`" in err_w.getvalue()
                      and "docs/gone.md" in err_w.getvalue(), err_w.getvalue())
            _WARNED.clear()
            err_w = io.StringIO()
            with contextlib.redirect_stderr(err_w):
                report = standards_report(root, plugin, "implementer", [])
            check("--standards-for lists no missing glossary and warns",
                  "glossary:" not in report and "docs/gone.md" in err_w.getvalue(), report + err_w.getvalue())
            with open(prof_path, "w") as fh:
                json.dump({"packs": {"enable": ["nope"]}}, fh)
            os.environ["ASD_PROFILE"] = prof_path
            rc, text = compose_to("bad.md", ["--kind", "reviewer", "--set", "LENS=design"])
            check("a profile that does not load refuses the compose", rc == 1 and "repo profile" in text, text)
            # Repository knowledge: area files gated by paths and roles, apart from the standards.
            kdir = os.path.join(root, "docs", "agent-knowledge")
            os.makedirs(kdir)
            for name, text in (
                    ("overview", "---\narea: overview\nsummary: commands\nroles: [implementer, reviewer, "
                                 "unit-test-author]\n---\n\n# Overview\n\n- **Dev.** `make dev`. Source: `Makefile`.\n"),
                    ("web-ui", "---\narea: web-ui\nsummary: ui\npaths:\n  - \"web/**\"\nroles: [implementer, "
                               "reviewer:style]\n---\n\n# Web\n\n- **Shell.** Pages live in `web/`. Source: `web/App.tsx`.\n"),
                    ("lib-core", "---\narea: lib-core\nsummary: lint\npaths:\n  - \"lib/**\"\nroles: [implementer, "
                                 "reviewer:style]\n---\n\n# Lib\n\n- **Lint.** No prose comments. Source: `lint.json`.\n"),
                    ("README", "# index, never loaded\n")):
                with open(os.path.join(kdir, name + ".md"), "w") as fh:
                    fh.write(text)
            kprof = with_profile({"knowledge": "docs/agent-knowledge"})
            kn = lambda role, scope: [(k["name"], k["why"]) for k in select_knowledge(root, role, scope, kprof)]
            check("knowledge: a file with no paths loads for every change",
                  kn("implementer", ["src/flush.py"]) == [("overview", "every change")], kn("implementer", ["src/flush.py"]))
            check("knowledge: paths gate an area file, and the reason names the hit",
                  kn("implementer", ["web/App.tsx"]) == [("overview", "every change"),
                                                          ("web-ui", "the change touches web/App.tsx")],
                  kn("implementer", ["web/App.tsx"]))
            check("knowledge: roles slice it (`reviewer` reaches every lens, a lens only its own)",
                  [n for n, _ in kn("reviewer:architecture", ["web/App.tsx"])] == ["overview"]
                  and [n for n, _ in kn("reviewer:style", ["web/App.tsx"])] == ["overview", "web-ui"])
            check("knowledge: style rules reach the standard defects pass, which reads every line of its shard",
                  [n for n, _ in kn("reviewer:defects", ["web/App.tsx"])] == ["overview", "web-ui"])
            styled = with_profile({"standards": {"reviewer:style": ["src/flush.py"]}})
            deep_styled = with_profile({"standards": {"reviewer:style": ["src/flush.py"]}, "review": {"depth": "deep"}})
            check("standards: the file named for reviewer:style reaches defects in the standard layout, surface in deep",
                  [sel("reviewer:defects", [], styled)["repo"] != [], sel("reviewer:defects", [], deep_styled)["repo"] != [],
                   sel("reviewer:surface", [], deep_styled)["repo"] != []] == [True, False, True])
            kprof = with_profile({"knowledge": "docs/agent-knowledge"})
            check("knowledge: the integration author takes no file whose roles leave it out",
                  kn("integration-test-author", ["web/App.tsx"]) == [])
            rc, text = compose_to("impl-kn.md", ["--kind", "implementer", "--package", "P3", "--contract-paths",
                                                 "src/flush.py", "--test-command", "pytest -q", "--hooks", "none"])
            check("knowledge: the implementer gets REPO_KNOWLEDGE paths, apart from REPO_STANDARDS",
                  rc == 0 and "REPO_KNOWLEDGE: |" in text and "Pages live in `web/`" in text
                  and "REPO_STANDARDS" not in text and "README.md" not in text, text)
            cr_doc = ("# Change requests\n\n## CR-1: drop the comment\n- Location: lib/core/x.ts:12\n"
                      "- Problem: p\n- Fix: f\n")
            rc, text = compose_to("impl-kn-fix.md", ["--kind", "implementer", "--set", "MODE=fix", "--set",
                                                      "CRS=" + cr_doc, "--test-command", "pytest -q",
                                                      "--hooks", "none"])
            check("knowledge (#750): a fix-mode implementer payload CONTAINS the facts of the area file its CR paths reach",
                  rc == 0 and "REPO_KNOWLEDGE: |" in text and "# Repository knowledge for the implementer" in text
                  and "No prose comments." in text, text)
            rc, text = compose_to("rv-kn-style.md", ["--kind", "reviewer", "--set", "LENS=design", "--set",
                                                     "SCOPE=lib/core/x.ts :: run (changed)"])
            check("knowledge (#750): the payload of the pass that asks the style set CONTAINS the facts of the area files its footprint reaches",
                  rc == 0 and "REPO_KNOWLEDGE: |" in text and "# Repository knowledge for the reviewer:design" in text
                  and "No prose comments." in text and "`make dev`" in text, text)
            rc, text = compose_to("rv-kn-arch.md", ["--kind", "reviewer", "--set", "LENS=architecture", "--set",
                                                    "SCOPE=lib/core/x.ts :: run (changed)"])
            check("knowledge (#750): a pass takes only the files whose roles reach one of its question sets",
                  rc == 0 and "`make dev`" in text and "No prose comments." not in text, text)
            fake = [{"path": "/k/%s.md" % n, "name": n, "why": "every change", "body": b}
                    for n, b in (("a-web", "- **Web.** %s" % ("w" * 40)), ("z-lint-rules", "- **Lint.** no prose"),
                                 ("b-api", "- **Api.** %s" % ("x" * 400)))]
            sec, left = knowledge_section("/k", "reviewer:style", fake, 120)
            check("knowledge (#750): over the byte share, lint-rules files are inlined first and the rest listed as paths",
                  "no prose" in sec and "**Web.**" in sec and "**Api.**" not in sec
                  and [k["name"] for k in left] == ["b-api"] and "- /k/b-api.md (every change)" in sec
                  and "did not fit" in sec, sec)
            sec, left = knowledge_section("/k", "reviewer:style", fake, None)
            check("knowledge (#750): with no byte share every file is inlined and none is listed",
                  not left and "**Api.**" in sec and "did not fit" not in sec, sec)
            for kind_name, fname in (("implementer", "impl-kn-fix.md"), ("reviewer", "rv-kn-style.md")):
                lint = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "check_payload.py"),
                                       os.path.join(root, ".agent-staging", "payloads", fname),
                                       "--kind", kind_name, "--host", "claude"], capture_output=True, text=True)
                check("knowledge (#750): check_payload.py finds no defect in the %s payload's inlined section (only the unfilled tokens of the test)" % kind_name,
                      not [l for l in lint.stdout.splitlines() if "DEFECT" in l and "@@FILL_" not in l],
                      lint.stdout + lint.stderr)
            rc, text = compose_to("ut-kn.md", ["--kind", "unit-test-author", "--contract-paths", "src/flush.py"])
            kstaged = os.path.join(root, ".agent-staging", "repo-knowledge-unit-test-author.md")
            ktext = read_text(kstaged) if os.path.isfile(kstaged) else ""
            check("knowledge: the unit author gets one staged copy with the stale-fact line",
                  rc == 0 and "REPO_KNOWLEDGE: %s" % kstaged in text and "`make dev`" in ktext
                  and "KNOWLEDGE-STALE:" in ktext and "Shell." not in ktext, ktext or text)
            # --- #802: a repository whose lint refuses prose comments tells every code-writing agent ---
            def comment_cases(label: str, refuses: bool) -> None:
                kinds = (("ut", ["--kind", "unit-test-author", "--contract-paths", "src/flush.py"]),
                         ("it", ["--kind", "integration-test-author", "--contract-paths", "src/flush.py"]),
                         ("fix", ["--kind", "implementer", "--set", "MODE=fix", "--set", "CRS=" + cr_doc,
                                  "--test-command", "pytest -q", "--hooks", "none"]),
                         ("build", ["--kind", "implementer", "--package", "P1", "--contract-paths", "src/flush.py",
                                    "--test-command", "pytest -q", "--hooks", "none"]))
                for tag, argv in kinds:
                    rc, text = compose_to("cm-%s-%s.md" % (label, tag), argv)
                    has = "COMMENT_RULE: |" in text and "lint refuses prose comments" in text
                    if tag == "build":
                        check("#802 (%s): a build-mode implementer, whose contract docs are expected, gets no COMMENT_RULE" % label,
                              rc == 0 and "COMMENT_RULE" not in text, text)
                        continue
                    check("#802 (%s): the %s payload %s the rule" % (label, tag, "states" if refuses else "omits"),
                          rc == 0 and has == refuses, text[-700:])
                    if tag in ("ut", "it"):
                        cit = "// promise:" in text
                        check("#802 (%s): the %s payload %s a citation comment" % (label, tag, "asks for no" if refuses else "asks for"),
                              rc == 0 and cit != refuses and (not refuses or "CITATION: |\n  none:" in text), text[-900:])
            comment_cases("lint allows comments", False)
            with open(os.path.join(kdir, "lint-rules.md"), "w") as fh:
                fh.write("---\narea: lint-rules\nsummary: the lint\nprose_comments: refused\nroles: [implementer]\n---\n\n"
                         "# Lint\n\n- **Comments.** Only `@invariant` and `@external-contract`. Source: `lint.json`.\n")
            comment_cases("lint refuses comments", True)
            for bad in ("maybe", ""):
                try:
                    parse_knowledge("---\narea: x\nprose_comments: %s\nroles: [plan]\n---\nx" % bad, "x")
                    check("#802: prose_comments %r is refused" % bad, False)
                except Refusal as err:
                    check("#802: prose_comments %r is refused" % bad, "prose_comments" in str(err), err)
            os.remove(os.path.join(kdir, "lint-rules.md"))
            check("knowledge: --standards-for lists the area files",
                  "knowledge: %s — every change" % os.path.join(kdir, "overview.md")
                  in standards_report(root, plugin, "implementer", []))
            wrapped = ("---\narea: x\npaths:\n  - \"web/**\"\nroles:\n  [\n    implementer,\n    reviewer:tests,\n  ]\n"
                       "---\n\n# X\n\n- **A.** b. Source: `web/App.tsx`.\n")
            try:
                got = parse_knowledge(wrapped, "x")
                check("knowledge: a list a formatter broke over several lines parses",
                      got["roles"] == ["implementer", "reviewer:tests"] and got["paths"] == ["web/**"], got)
            except Refusal as err:
                check("knowledge: a list a formatter broke over several lines parses", False, err)
            for bad_text, why in (("---\narea: other\nroles: [implementer]\n---\nx", "not the file name"),
                                  ("---\narea: x\nroles: [wizard]\n---\nx", "wizard"),
                                  ("---\narea: x\npaths: []\nroles: [plan]\n---\nx", "leave the key out"),
                                  ("---\narea: x\ndetect: []\nroles: [plan]\n---\nx", "not one of"),
                                  ("# no front matter", "no front matter")):
                try:
                    parse_knowledge(bad_text, "x")
                    check("knowledge: a bad file is refused (%s)" % why, False)
                except Refusal as err:
                    check("knowledge: a bad file is refused (%s)" % why, why in str(err), err)
            _WARNED.clear()
            err_w = io.StringIO()
            with contextlib.redirect_stderr(err_w):
                missing_k = select_knowledge(root, "implementer", [], with_profile({"knowledge": "docs/missing"}))
                select_knowledge(root, "implementer", [], with_profile({"knowledge": "docs/missing"}))
            check("#877: a missing knowledge directory injects nothing", missing_k == [], missing_k)
            check("#877: it warns once, naming the profile key and the directory",
                  err_w.getvalue().count("WARN:") == 1 and "`knowledge`" in err_w.getvalue() and "docs/missing" in err_w.getvalue(),
                  err_w.getvalue())
            with open(os.path.join(kdir, "lint-rules.md"), "w") as fh:
                fh.write("---\narea: lint-rules\nsummary: the lint\nroles: [implementer]\n---\n\n"
                         "# Lint\n\n- **Comments.** The `restrict-comments` rule admits only `@invariant`.\n")
            _WARNED.clear()
            err_w = io.StringIO()
            with contextlib.redirect_stderr(err_w):
                none_rule = prose_comment_rule(root, kprof)
            check("#872: a comment-lint area with no prose_comments key warns, naming the file and the key",
                  none_rule is None and "WARN:" in err_w.getvalue() and "lint-rules.md" in err_w.getvalue()
                  and "prose_comments: refused" in err_w.getvalue(), err_w.getvalue())
            os.remove(os.path.join(kdir, "lint-rules.md"))
            os.environ.pop("ASD_PROFILE", None)
            report = standards_report(root, plugin, "plan", [])
            check("--standards-for lists the core and the precedence", "core: " in report and "precedence:" in report,
                  report)
    finally:
        rp.PACKS_DIR = saved_dir
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def selftest_call_help(failures: list[str]) -> None:
    """The error usage, the short --help and the one-line output (token levers)."""
    import contextlib
    import io

    def call(argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = main(argv)
        except SystemExit as exit_:
            rc = exit_.code if isinstance(exit_.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    for kind in sorted(KIND_USAGE):
        rc, _out, err = call(["--kind", kind, "--dossier", "x"])
        lines = err.splitlines()
        usage = err[err.index("usage for"):] if "usage for" in err else ""
        if not (rc != 0 and "usage for --kind %s:" % kind in err and "required:" in err
                and "optional:" in err and "example:" in err and len(usage.splitlines()) <= 12):
            failures.append("A: missing flags for %s print its usage on stderr (rc=%s): %s" % (kind, rc, err))
    rc, _out, err = call(["--kind", "bogus"])
    if not (rc != 0 and "kinds:" in err and len(err.splitlines()) <= 12):
        failures.append("A: an unknown kind prints the kind list on stderr: %s" % err)
    rc, _out, err = call(["--kind", "reviewer", "--nosuchflag"])
    if not (rc != 0 and "usage for --kind reviewer:" in err):
        failures.append("A: an unknown flag prints the usage of the kind: %s" % err)
    rc, out, _err = call(["--help"])
    if not (rc == 0 and len(out.splitlines()) <= 45 and all(k in out for k in KIND_USAGE) and "--seal" in out and "--batch" in out):
        failures.append("B: --help is at most 45 lines and names every kind, --seal and --batch (%d lines)" % len(out.splitlines()))
    with tempfile.TemporaryDirectory() as tmp:
        dossier = os.path.join(tmp, "d.md")
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\nbranch: b\n---\n")
        rc, out, err = call(["--kind", "reviewer", "--dossier", dossier, "--root", tmp, "--host", "claude",
                             "--out", os.path.join(tmp, "p.md")])
        if not (rc != 0 and "usage for --kind reviewer:" in err and "LENS" in err):
            failures.append("A: a refusal that names a missing flag adds the usage (rc=%s): %s" % (rc, err))


def selftest_wave(failures: list[str]) -> None:
    """One call per wave: seal, lint, hash and manifest, the FIX LIST, --finish and the usage errors."""

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            failures.append("wave: %s%s" % (name, (": " + detail[-1500:]) if detail else ""))

    def call(argv: list[str]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                rc = main(argv)
            except SystemExit as exit_:
                rc = exit_.code if isinstance(exit_.code, int) else 2
        return rc, out.getvalue()

    check("a batch field block becomes --set, dedented, its # lines kept",
          batch_lines("# c\n--kind x --out a\n  ROUND: 2\n  CRS: |\n    # a\n\n    b\n--kind y\n")
          == [["--kind", "x", "--out", "a", "--set", "ROUND=2", "--set", "CRS=# a\n\nb"], ["--kind", "y"]])
    for bad in ("ROUND: 2\n", "--kind x --set 'A=one\ntwo'\n"):
        try:
            batch_lines(bad)
            check("batch file refused: %r" % bad, False)
        except Refusal as err:
            check("a batch refusal names the line", "line 1" in str(err), str(err))

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(os.path.realpath(tmp), "repo")
        for sub in ("src", "tests/unit", ".agent-staging/payloads"):
            os.makedirs(os.path.join(root, sub))
        os.makedirs(root + "-P1")
        for name, body in (("src/flush.py", CONTRACT_FIXTURE), ("AGENTS.md", "rules\n"),
                           ("tests/unit/test_retry.py", "def test_retry():\n    pass\n"),
                           ("dossier.md", DOSSIER_FIXTURE)):
            with open(os.path.join(root, name), "w", encoding="utf-8") as fh:
                fh.write(body)
        dossier = os.path.join(root, "dossier.md")
        pay = os.path.join(root, ".agent-staging", "payloads")
        manifest = os.path.join(pay, "wave1.txt")
        shared = ["--dossier", dossier, "--root", root, "--contract-paths", "src/flush.py",
                  "--test-command", "pytest -q", "--hooks", "none"]

        def sha(path: str) -> str:
            with open(path, "rb") as fh:
                return hashlib.sha256(fh.read()).hexdigest()

        good = os.path.join(pay, "P1.md")
        rc, out = call(shared + ["--kind", "implementer", "--package", "P1", "--out", good, "--manifest", manifest])
        check("a complete payload is sealed, linted and hashed by the composing call",
              rc == 0 and "ready kind=implementer sha256=%s payload=%s" % (sha(good), good) in out
              and "PAYLOAD-LINT: 1 payloads" in out, out)
        check("the hash is recorded in wave.hashes", sha(good) in read_text(os.path.join(root, ".agent-staging", "wave.hashes")))
        rc, out = call(["--emit-prompt"])
        check("--emit-prompt without a payload prints its form", rc == 2 and "--emit-prompt <composed payload>" in out, out)
        fixed, changed = relative_to_absolute("WORKTREE_DIR: %s\nCONTEXT_DOCS: AGENTS.md, gone.md\nTEST_PATHS: t/a.py\n" % root, root)
        check("a relative path is made absolute only where it has one meaning",
              "CONTEXT_DOCS: %s, gone.md" % os.path.join(root, "AGENTS.md") in fixed
              and "TEST_PATHS: %s" % os.path.join(root, "t", "a.py") in fixed and changed == ["CONTEXT_DOCS", "TEST_PATHS"], fixed)

        # one batch call: a pending payload, a failing one, and every problem of both in one FIX LIST
        ut = os.path.join(pay, "UT1.md")
        batch = os.path.join(pay, "wave2.batch")
        with open(batch, "w", encoding="utf-8") as fh:
            fh.write("--kind implementer --package P1 --out %s\n"
                     "--kind implementer --package P2 --out %s/P2.md\n"
                     "--kind unit-test-author --out %s\n" % (good, pay, ut))
        rc, out = call(shared + ["--batch", batch, "--force"])
        p2 = os.path.join(pay, "P2.md")
        check("a package worktree not created yet is pending, exit 0, with no hash for it",
              rc == 0 and "pending kind=implementer payload=%s needs: worktree %s-P2\n" % (p2, root) in out
              and not any(l.endswith("payload=" + p2) for l in out.splitlines())
              and "FIX LIST" not in out and "PAYLOAD-LINT" not in out, out)
        check("one pending payload does not hide the others' results",
              "ready kind=implementer sha256=%s payload=%s" % (sha(good), good) in out
              and "pending kind=unit-test-author payload=%s fill: " % ut in out, out)
        check("a pending payload reports nothing about its unfilled fields", "UT1.md [section" not in out, out)
        check("a batch without --manifest writes one beside the batch file and names --finish",
              os.path.isfile(batch + ".manifest") and "--finish %s " % (batch + ".manifest") in out + " ", out)
        with open(batch + ".other", "w", encoding="utf-8") as fh:
            fh.write("--kind implementer --package P2 --out %s/P2x.md --set CONTEXT_DOCS=/no/such/doc.md\n" % pay)
        rc, out = call(shared + ["--batch", batch + ".other", "--force"])
        check("a missing worktree hides no other defect", rc == 1 and "FAIL  implementer  P2x.md" in out
              and "/no/such/doc.md" in out, out)
        rc, out = call(["--finish", batch + ".manifest", "--root", root])
        check("--finish exits 1 while the package worktree is missing",
              rc == 1 and "P2.md [section WORKTREE_DIR]" in out and "FIX: " in out and "compose again" not in out, out)

        bad_batch = os.path.join(pay, "wave3.batch")
        with open(bad_batch, "w", encoding="utf-8") as fh:
            fh.write("--kind implementer --package P1 --out %s\n--kind implementer --package NOPE --out %s/N.md\n" % (good, pay))
        rc, out = call(shared + ["--batch", bad_batch, "--force"])
        check("a refused batch line leaves no PAYLOAD-LINT", rc == 1 and "PAYLOAD-LINT" not in out, out)
        with open(bad_batch, "w", encoding="utf-8") as fh:
            fh.write("--kind implementer --package P1 --out %s\n--kind implementer --package P2 --out %s\n" % (good, good))
        before = read_text(good)
        rc, out = call(shared + ["--batch", bad_batch, "--force"])
        check("a repeated --out is refused before anything is written",
              rc == 1 and "lines 1 and 2" in out and read_text(good) == before, out)

        twin = os.path.join(pay, "P1b.md")
        twins = os.path.join(pay, "twins.txt")
        for path in (good, twin):
            rc, out = call(shared + ["--kind", "implementer", "--package", "P1", "--out", path, "--manifest", twins,
                                     "--force"])
        check("a single composing call runs the wave checks over every row of the manifest",
              rc == 1 and "wave: " in out and "ready kind" not in out, out)

        lone = os.path.join(pay, "lone.md")
        rc, out = call(shared + ["--kind", "implementer", "--package", "P1", "--out", lone, "--force",
                                 "--allow-path", "/no/such/thing"])
        rc, out = call(shared + ["--kind", "implementer", "--package", "P1", "--out", lone, "--force",
                                 "--manifest", lone + ".other"])
        with open(lone + ".other", "w", encoding="utf-8") as fh:
            fh.write("kind=implementer payload=%s allow-path=/no/such/thing\n" % lone)
        rc, out = call(shared + ["--kind", "implementer", "--package", "P1", "--out", lone, "--force",
                                 "--manifest", lone + ".other"])
        check("allow-path is not carried over to a recomposed row",
              rc == 0 and "allow-path" not in read_text(lone + ".other"), out + read_text(lone + ".other"))

        # an integration author's excerpt that drifted from the live dossier, through the printed command
        it = os.path.join(pay, "IT1.md")
        rc, out = call(shared + ["--kind", "integration-test-author", "--out", it])
        check("a single payload writes <out>.manifest and prints the manifest form of --finish",
              os.path.isfile(it + ".manifest") and "live-dossier=%s" % dossier in read_text(it + ".manifest")
              and "--finish %s --root %s" % (it + ".manifest", root) in out, out)
        printed = shlex.split(out[out.index("run once: ") + len("run once: "):].split("\n")[0])[2:]
        flow_test = os.path.join(root, "tests", "unit", "test_flow_new.py")
        filled = _fill_placeholders(read_text(it), os.path.join(root, "tests", "unit", "test_retry.py"), flow_test)
        with open(it, "w", encoding="utf-8") as fh:
            fh.write(filled)
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("## Acceptance criteria\n", "## Acceptance criteria\n- [ ] A later one.\n"))
        rc, out = call(printed)
        check("the drifted excerpt is refused through the printed command",
              rc == 1 and "differs from the live dossier" in out and "ready kind" not in out, out)
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE)

        # the judgement fields edited in by hand, then one --finish call
        new_test = os.path.join(root, "tests", "unit", "test_flush_new.py")
        filled = _fill_placeholders(read_text(ut), os.path.join(root, "tests", "unit", "test_retry.py"), new_test)
        with open(ut, "w", encoding="utf-8") as fh:
            fh.write(filled.replace("TEST_PATHS: %s" % new_test, "TEST_PATHS: tests/unit/test_flush_new.py") + "\n\n")
        wave2 = os.path.join(pay, "wave2.txt")
        with open(wave2, "w", encoding="utf-8") as fh:
            fh.write("kind=implementer payload=%s\nkind=unit-test-author payload=%s\n" % (good, ut))
        rc, out = call(["--finish", wave2, "--root", root])
        check("--finish repairs, seals, lints and hashes every payload of the manifest",
              rc == 0 and "ready kind=unit-test-author sha256=%s payload=%s" % (sha(ut), ut) in out
              and "ready kind=implementer sha256=%s payload=%s" % (sha(good), good) in out
              and "PAYLOAD-LINT: 2 payloads" in out, out)
        check("--finish made TEST_PATHS absolute and gave the manifest its test-paths",
              "TEST_PATHS: %s" % new_test in read_text(ut) and "test-paths=%s" % new_test in read_text(wave2),
              out + read_text(wave2))
        with open(ut, "a", encoding="utf-8") as fh:
            fh.write("SEAM_FACTS: flush refuses a negative size (src/flush.py:2)\n")
        rc, out = call(["--finish", wave2, "--root", root])
        check("a sentinel with a field appended after it is moved to the end, and says so",
              rc == 0 and "repaired UT1.md: PAYLOAD-END moved to the end" in out
              and read_text(ut).count("PAYLOAD-END:") == 1
              and read_text(ut).rstrip().split("\n")[-1].startswith("PAYLOAD-END:"), out)
        with open(ut, "a", encoding="utf-8") as fh:
            fh.write("  PAYLOAD-END: quoted\n")
        before = read_text(ut)
        rc, out = call(["--finish", wave2, "--root", root])
        check("a payload that cannot be sealed is left as it was", rc == 1 and read_text(ut) == before, out)
        with open(ut, "w", encoding="utf-8") as fh:
            fh.write(before.replace("  PAYLOAD-END: quoted\n", ""))

        # isolation: --finish still refuses what the lint refuses
        ut2 = os.path.join(pay, "UT2.md")
        with open(ut2, "w", encoding="utf-8") as fh:
            fh.write(read_text(ut).replace("MAX_SINGLE_EDIT:", "DOSSIER: %s\nMAX_SINGLE_EDIT:" % dossier))
        wave4 = os.path.join(pay, "wave4.txt")
        with open(wave4, "w", encoding="utf-8") as fh:
            fh.write("kind=unit-test-author payload=%s\n" % ut2)
        rc, out = call(["--finish", wave4, "--root", root])
        check("a dossier handed to a blind author still fails, with no ready line",
              rc == 1 and "[section DOSSIER]" in out and "ready kind" not in out, out)
        rc, out = call(["--finish", ut2, "--root", root])
        check("--finish takes a manifest, not a payload", rc == 2 and "--finish <wave manifest> --root <X>" in out, out)
        for flag in ("--allow-path", "--flows", "--expected-lines", "--kind"):
            rc, out = call(["--finish", wave4, "--root", root, flag, "implementer"])
            check("--finish refuses %s" % flag, rc == 2 and len(out.splitlines()) == 1 and flag in out, out)
        with open(wave4, "a", encoding="utf-8") as fh:
            fh.write("kind=implementer payload=%s\n" % os.path.join(pay, "gone.md"))
        rc, out = call(["--finish", wave4, "--root", root])
        check("a removed payload's line is named", rc == 2 and "line 2 of %s" % wave4 in out, out)
        with open(batch, "w", encoding="utf-8") as fh:
            fh.write("--kind implementer --package P1 --out %s\n" % good)
        rc, out = call(shared + ["--batch", batch, "--force"])
        check("a batch rewrites its own manifest: a removed payload leaves no line",
              rc == 0 and read_text(batch + ".manifest").splitlines() == ["kind=implementer payload=%s" % good],
              out + read_text(batch + ".manifest"))

        missing = os.path.join(pay, "nope.md")
        for flag in ("--seal", "--emit-prompt"):
            rc, out = call([flag, missing])
            check("%s on a missing file says the right form in one line" % flag,
                  rc == 2 and len(out.splitlines()) == 1 and "--kind" in out and "--out %s" % missing in out, out)
        rc, out = call(["--finish", "--root", root])
        check("--finish without a file prints its form", rc == 2 and "--finish <wave manifest> --root <X>" in out, out)
        rc, out = call(["--seal", good, ut])
        check("--seal takes several payloads, one sentinel line each", rc == 0 and out.count("PAYLOAD-END:") == 2, out)


def selftest() -> int:
    import contextlib
    import io

    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            failures.append("%s%s" % (name, (": " + detail) if detail else ""))

    # the composing cases below run on bare fixtures; selftest_wave covers the lint the call runs
    real_lint, pw.lint_row = pw.lint_row, lambda row, ns: (True, [])

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "repo-W-014")
        os.makedirs(os.path.join(root, "src"))
        os.makedirs(os.path.join(root, "tests", "unit"))
        os.makedirs(os.path.join(root, "tests", "integration"))
        with open(os.path.join(root, "src", "flush.py"), "w", encoding="utf-8") as fh:
            fh.write(CONTRACT_FIXTURE)
        style_path = os.path.join(root, "tests", "unit", "test_retry.py")
        with open(style_path, "w", encoding="utf-8") as fh:
            fh.write("def test_retry():\n    pass\n")
        dossier_path = os.path.join(root, "W-014-flush-coalescing.md")
        with open(dossier_path, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE)
        # a package worktree exists by the time the fan-out spawns (Phase 4
        # forks it before this script runs) — simulate it so WORKTREE_DIR
        # resolves for the lint, exactly as it would in a real run.
        os.makedirs(root + "-P1", exist_ok=True)

        plugin_root = tmp
        os.makedirs(os.path.join(plugin_root, "skills", "standards"), exist_ok=True)
        with open(os.path.join(plugin_root, "skills", "standards", "engineering-standards.md"),
                  "w", encoding="utf-8") as fh:
            fh.write("# engineering standards fixture\n")
        os.makedirs(os.path.join(plugin_root, "references", "reviewer-lenses"), exist_ok=True)
        for lens_name in ("plan", "code", "tests", "proof"):
            with open(os.path.join(plugin_root, "references", "reviewer-lenses", lens_name + ".md"),
                      "w", encoding="utf-8") as fh:
                fh.write("## LENS: %s\n" % lens_name)

        def run_compose(out_name: str, extra: list[str]) -> tuple[int, str, str]:
            out_path = os.path.join(root, ".agent-staging", "payloads", out_name)
            argv = ["--kind", extra[0], "--dossier", dossier_path, "--root", root,
                    "--out", out_path, "--plugin-root", plugin_root] + extra[1:]
            buf_out, buf_err = [], []
            import io, contextlib
            out_io, err_io = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
                rc = main(argv)
            return rc, out_path, out_io.getvalue() + err_io.getvalue()

        # --- implementer, MODE=build, --package P1 ---
        rc, impl_path, out = run_compose("P1.md", [
            "implementer", "--host", "claude", "--package", "P1",
            "--contract-paths", "src/flush.py",
            "--test-command", "pytest -q", "--hooks", "none",
        ])
        check("implementer compose exit 0", rc == 0, out)
        impl_text = read_text(impl_path) if rc == 0 else ""

        # --- --batch: a whole wave in one call, shared args first, a line's own value wins ---
        batch_dir = os.path.join(root, ".agent-staging", "payloads")
        batch_file = os.path.join(tmp, "batch.txt")
        with open(batch_file, "w", encoding="utf-8") as fh:
            fh.write("# wave 1\n--kind implementer --package P1 --out %s/B1.md\n"
                     "--kind implementer --package P1 --out %s/B2.md --set 'TICKET_KEY=PROJ-142'  # same package twice\n"
                     "--kind implementer --package NOPE --out %s/B3.md\n" % (batch_dir, batch_dir, batch_dir))
        out_io, err_io = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
            rc_b = main(["--batch", batch_file, "--dossier", dossier_path, "--root", root, "--host", "claude",
                         "--plugin-root", plugin_root, "--contract-paths", "src/flush.py",
                         "--test-command", "pytest -q", "--hooks", "none", "--force"])
        check("--batch composes every line, in one process", os.path.exists(os.path.join(batch_dir, "B1.md"))
              and os.path.exists(os.path.join(batch_dir, "B2.md")), out_io.getvalue() + err_io.getvalue())
        check("--batch exits 1 when a line is refused but still runs the rest, naming the line",
              rc_b == 1 and "batch line 3 failed" in err_io.getvalue() and "batch 3 payload(s), 1 failed" in out_io.getvalue(),
              out_io.getvalue() + err_io.getvalue())
        check("a batch payload matches its single-call twin", read_text(os.path.join(batch_dir, "B1.md")).count("BRANCH: ") == impl_text.count("BRANCH: "))
        check("implementer WORKTREE_DIR is the P1 worktree",
              ("WORKTREE_DIR: %s-P1" % root) in impl_text)
        rc_w, wt_path, out_w = run_compose("P1w.md", [
            "implementer", "--host", "claude", "--package", "P1",
            "--contract-paths", "src/flush.py", "--test-command", "pytest -q", "--hooks", "none",
            "--set", "WORKTREE_DIR=%s-P1" % root,
        ])
        wt_text = read_text(wt_path) if rc_w == 0 else ""
        check("an explicit WORKTREE_DIR passes through unchanged, no second suffix",
              ("WORKTREE_DIR: %s-P1\n" % root) in wt_text and "-P1-P1" not in wt_text, out_w)
        check("implementer BRANCH carries the -p1 suffix",
              "BRANCH: fix/PROJ-142-flush-coalescing-p1" in impl_text)
        check("implementer TICKET_KEY verbatim from the dossier's old jira: field", "TICKET_KEY: PROJ-142" in impl_text)
        check("implementer PACKAGE verbatim from the table row",
              "PACKAGE: P1 flush coalescing" in impl_text)
        check("implementer OWNED_PATHS carries the stub-location aid",
              "flush -> src/flush.py:" in impl_text and "_drain -> src/flush.py:" in impl_text)
        check("implementer has no CONTRACT_HASH field (not one of its fields)",
              "CONTRACT_HASH" not in impl_text)
        check("implementer CRITERIA is the acceptance-criteria section verbatim",
              "receives each item one time" in impl_text and "Build log" not in impl_text)
        check("implementer has no @@FILL left (every field was given)",
              "@@FILL_" not in impl_text)
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"),
                          impl_path, "--kind", "implementer", "--host", "claude",
                          "--worktree", root])
        check("implementer payload lints clean", rc2 == 0, out2)

        # --- unit-test-author ---
        rc, ut_cl_path, out = run_compose("UT1-claude.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
        ])
        check("unit-test-author compose exit 0", rc == 0, out)
        ut_cl_text = read_text(ut_cl_path) if rc == 0 else ""
        check("unit-test-author uses STYLE_SAMPLE, not STYLE_PATHS",
              "STYLE_SAMPLE:" in ut_cl_text and "STYLE_PATHS:" not in ut_cl_text)
        check("unit-test-author has judgement fields as @@FILL",
              "@@FILL_PROMISE_CHECKLIST@@" in ut_cl_text and "@@FILL_TEST_PATHS@@" in ut_cl_text)
        check("unit-test-author MAX_SINGLE_EDIT is the fixed constant",
              "MAX_SINGLE_EDIT: 350 lines" in ut_cl_text)

        new_test_path = os.path.join(root, "tests", "unit", "test_flush_new.py")
        for label, path, host in (("claude", ut_cl_path, "claude"),):
            filled = _fill_placeholders(read_text(path), style_path, new_test_path)
            filled_path = path + ".filled.md"
            with open(filled_path, "w", encoding="utf-8") as fh:
                fh.write(filled)
            seal_payload(filled_path)  # a hand-filled payload is re-sealed, as the orchestrator does
            rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"),
                              filled_path, "--kind", "unit-test-author", "--host", host,
                              "--worktree", root])
            check("unit-test-author (%s) filled payload lints clean" % label, rc2 == 0, out2)

        # --- unit-test-author, claude, correction round on a long existing test file (#361) ---
        long_test = os.path.join(root, "tests", "unit", "test_long.py")
        with open(long_test, "w", encoding="utf-8") as fh:
            fh.write("".join("# line %d\n" % i for i in range(470)))
        rc, ut_corr_path, out = run_compose("UT1-correction.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
            "--set", "TEST_PATHS=%s" % long_test, "--set", "CORRECTION=add an assert to test_a",
        ])
        ut_corr = read_text(ut_corr_path) if rc == 0 else ""
        check("unit-test-author (claude) correction on a 470-line file keeps the default cap (in-place Edit, #392)",
              rc == 0 and "MAX_SINGLE_EDIT: 350 lines" in ut_corr and "520" not in ut_corr, out)
        rc, ut_short_path, out = run_compose("UT1-correction-short.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
            "--set", "TEST_PATHS=%s" % style_path, "--set", "CORRECTION=add an assert to test_a",
        ])
        check("unit-test-author (claude) correction on a short file keeps the default cap",
              rc == 0 and "MAX_SINGLE_EDIT: 350 lines" in read_text(ut_short_path), out)

        # --- #392: a CENSUS round on an existing test file, no CORRECTION ---
        rc, ut_census_path, out = run_compose("UT1-census.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
            "--set", "TEST_PATHS=%s" % long_test, "--set", "CENSUS=tests/unit/test_long.py:12 — count 17 becomes 18",
        ])
        ut_census = read_text(ut_census_path) if rc == 0 else ""
        check("#392 unit-test-author (claude) CENSUS round carries the rows and no whole-file cap raise",
              rc == 0 and "CENSUS: |" in ut_census and "test_long.py:12" in ut_census and "MAX_SINGLE_EDIT: 350 lines" in ut_census, out)
        if rc == 0:
            rc3, out3 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), ut_census_path,
                              "--kind", "unit-test-author", "--host", "claude", "--worktree", root])
            check("#392 a CENSUS payload on an existing test file is not refused for a missing CORRECTION",
                  "CORRECTION" not in out3, out3)

        # --- SEAM_FACTS: optional, composed only when given, in both test authors ---
        seam = "Queue::flush refuses an empty batch with Err(Empty) (src/flush.py:12)"
        rc, ut_seam_path, out = run_compose("UT1-seam.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py", "--set", "SEAM_FACTS=" + seam,
        ])
        ut_seam = read_text(ut_seam_path) if rc == 0 else ""
        check("SEAM_FACTS given with --set lands as a block in the unit author's payload",
              rc == 0 and "SEAM_FACTS: |" in ut_seam and seam in ut_seam, out)
        check("SEAM_FACTS is absent from a payload that was not given it", "SEAM_FACTS" not in ut_census)

        # --- integration-test-author ---
        rc, it_path, out = run_compose("IT1.md", [
            "integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
        ])
        check("integration-test-author compose exit 0", rc == 0, out)
        it_text = read_text(it_path) if rc == 0 else ""
        excerpt_path = os.path.join(root, ".agent-staging", "W-014.excerpt.md")
        sealed_file = os.path.join(root, ".agent-staging", "sealed-paths.txt")
        sealed_lines = read_text(sealed_file).splitlines() if os.path.exists(sealed_file) else []
        check("integration-test-author compose writes sealed-paths.txt with the contract file",
              "src/flush.py" in sealed_lines and sealed_lines[:1] and sealed_lines[0].startswith("#"), repr(sealed_lines))
        pkg_paths = [p.strip() for c in work_packages(DOSSIER_FIXTURE) for p in c[1].split(",") if p.strip()]
        check("integration-test-author sealed-paths.txt lists every work package path",
              bool(pkg_paths) and all(p in sealed_lines for p in pkg_paths), repr((pkg_paths, sealed_lines)))
        check("integration-test-author sealed-paths.txt has no duplicates",
              len(sealed_lines) == len(set(sealed_lines)))
        # --- SUPPORT_DIGEST: signatures and docs of the readable support code only ---
        os.makedirs(os.path.join(root, "tests", "support"), exist_ok=True)
        with open(os.path.join(root, "tests", "support", "harness.py"), "w", encoding="utf-8") as fh:
            fh.write('def stand_up(app):\n    """Stand the app up."""\n    return "DIGESTBODYLEAK"\n')
        rc, itd_path, out = run_compose("IT-digest.md", [
            "integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
        ])
        itd_text = read_text(itd_path) if rc == 0 else ""
        digest_file = os.path.join(root, ".agent-staging", "support-digest.md")
        digest_text = read_text(digest_file) if os.path.exists(digest_file) else ""
        check("integration-test-author payload carries SUPPORT_DIGEST: the staged digest path",
              "SUPPORT_DIGEST: %s" % digest_file in itd_text, out)
        check("the digest holds the support signature and doc, never the body",
              "def stand_up(app):" in digest_text and "Stand the app up." in digest_text
              and "DIGESTBODYLEAK" not in digest_text, digest_text)
        check("the digest covers no sealed path",
              not sdg.sealed_in_digest(digest_text, root), digest_text)
        os.remove(os.path.join(root, "tests", "support", "harness.py"))
        os.rmdir(os.path.join(root, "tests", "support"))
        rc, _p, out = run_compose("IT-nodigest.md", [
            "integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
        ])
        check("no support file: no SUPPORT_DIGEST field and no stale digest",
              rc == 0 and "SUPPORT_DIGEST" not in read_text(_p) and not os.path.exists(digest_file), out)
        check("is_test_path: test families and test file names are tests, source is not",
              all(is_test_path(x) for x in ("crates/platform/tests/nats_auth_live_test.rs", "tests/unit/test_retry.py",
                                            "src/a.test.ts", "web/__tests__/b.ts", "pkg/x_test.go", "App.Tests/FooTests.cs"))
              and not any(is_test_path(x) for x in ("src/flush.py", "crates/platform/src/nats_auth.rs",
                                                     "src/lib/x.rs")))
        st = tempfile.mkdtemp()
        os.makedirs(os.path.join(st, ".agent-staging"))
        write_sealed_paths(os.path.join(st, ".agent-staging"),
                           "## Work packages\n\n| Package | Owned paths | Depends on |\n|---|---|---|\n"
                           "| WP1 | `src/impl.rs`, `tests/live_test.rs` | x |\n", ["src/api.rs"])
        sl = read_text(os.path.join(st, ".agent-staging", "sealed-paths.txt")).splitlines()[1:]
        check("W-173.Q2: a work package's test file is not sealed; its implementation file is",
              sl == ["src/impl.rs", "src/api.rs"], repr(sl))
        write_sealed_paths(os.path.join(st, ".agent-staging"),
                           "## Work packages\n\n| Package | Owned paths | Depends on |\n|---|---|---|\n"
                           "| P1 core | `src/impl.sh` | x |\n| UT shell | `scripts/check_a.sh` | x |\n"
                           "| IT flow | `ops/flow_b.sh`, `qa/` | x |\n", ["src/api.rs"])
        sl = read_text(os.path.join(st, ".agent-staging", "sealed-paths.txt")).splitlines()[1:]
        check("#524: no test-author row's own path is sealed in a concurrent wave",
              sl == ["src/impl.sh", "src/api.rs"], repr(sl))
        cl_dir = os.path.join(root, ".discovery", "checklists")
        os.makedirs(cl_dir, exist_ok=True)
        cl_path = os.path.join(cl_dir, "W-014.md")
        with open(cl_path, "w", encoding="utf-8") as fh:
            fh.write("- Flush.add \u2014 return: gives 3 [UT]\n- Flush.run \u2014 flow: drains once [IT]\n")
        rc, p_it, out = run_compose("IT-cl.md", ["integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py"])
        t_it = read_text(p_it) if rc == 0 else ""
        check("#533: an integration author carries the [IT] slice of the checklist, not the [UT] lines",
              "PROMISE_CHECKLIST: |" in t_it and "Flush.run" in t_it and "Flush.add" not in t_it, out + t_it[:300])
        with open(cl_path, "w", encoding="utf-8") as fh:
            fh.write("- helper.a \u2014 return: x\n- helper.b \u2014 error: y\n")
        rc, p_it, out = run_compose("IT-own.md", ["integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
                                                  "--set", "TEST_PATHS=src/flush.py"])
        t_it = read_text(p_it) if rc == 0 else ""
        check("#486: when every contract path is the author's own TEST_PATHS it carries the whole checklist and CITATION",
              "helper.a" in t_it and "helper.b" in t_it and "CITATION: |" in t_it, out + t_it[:300])
        rc, p_it, out = run_compose("IT-none.md", ["integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py"])
        check("an untagged checklist on a change with implementation packages adds no PROMISE_CHECKLIST",
              rc == 0 and "helper.a" not in read_text(p_it), out)
        os.remove(cl_path)
        check("integration-test-author DOSSIER names the generated excerpt",
              ("DOSSIER: %s" % excerpt_path) in it_text)
        import io, contextlib
        base_impl = ["implementer", "--host", "claude", "--package", "P1", "--contract-paths", "src/flush.py", "--hooks", "none"]
        check("integration-test-author payload carries CITATION with the Jira key (#185, #197)",
              "CITATION: |" in it_text and "cite the ticket key `PROJ-142`" in it_text)
        id_dossier = os.path.join(root, "W-014-idleak.md")
        with open(id_dossier, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("## Approach\n", "## Approach\nSee W-014 for the history.\n", 1))
        id_out = os.path.join(root, ".agent-staging", "payloads", "IT-id.md")
        with contextlib.redirect_stdout(io.StringIO()):
            rc_id = main(["--kind", "integration-test-author", "--dossier", id_dossier, "--root", root,
                          "--out", id_out, "--plugin-root", plugin_root, "--host", "claude",
                          "--contract-paths", "src/flush.py"])
        id_excerpt = read_text(excerpt_path)
        check("the integration excerpt swaps the dossier id for the Jira key (#197)",
              rc_id == 0 and "See PROJ-142 for the history." in id_excerpt and "W-014" not in id_excerpt)
        with open(id_dossier, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE)
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--kind", "integration-test-author", "--dossier", dossier_path, "--root", root,
                  "--out", id_out, "--plugin-root", plugin_root, "--host", "claude",
                  "--contract-paths", "src/flush.py"])
        # --- #184: each pasted contract file is prefixed with its path and import ---
        os.makedirs(os.path.join(root, "pkg", "sub"), exist_ok=True)
        for rel in ("pkg/__init__.py", "pkg/sub/__init__.py"):
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write("")
        with open(os.path.join(root, "pkg", "sub", "mod.py"), "w", encoding="utf-8") as fh:
            fh.write("def run(x):\n    \"\"\"Runs.\"\"\"\n\n\ndef _hidden():\n    pass\n\n\nclass Box:\n    pass\n")
        pasted_c = contract_bytes(["pkg/sub/mod.py", os.path.join(root, "src", "flush.py")], root)
        check("a pasted contract file carries # path: and, under a package, # import: (#184)",
              pasted_c.startswith("# path: pkg/sub/mod.py\n# import: from pkg.sub.mod import run, Box\ndef run")
              and "\n\n# path: src/flush.py\n" in pasted_c and "# import: from src" not in pasted_c)
        # --- #194: --excerpt takes an absolute path under --root, refuses one outside ---
        rc, ab_path, out = run_compose("EXabs.md", base_impl + [
            "--test-command", "pytest -q", "--excerpt", os.path.join(root, "src", "flush.py") + ":1-2",
            "--excerpt-field", "SUPPORT"])
        check("--excerpt normalises an absolute path under --root",
              rc == 0 and "  # src/flush.py:1-2\n" in read_text(ab_path), out)
        rc, _p, _o = run_compose("EXout.md", base_impl + [
            "--test-command", "pytest -q", "--excerpt", "/etc/hosts:1-1", "--excerpt-field", "SUPPORT"])
        check("--excerpt refuses an absolute path outside --root", rc == 1)
        check("integration-test-author excerpt has the three sections, not Build log",
              os.path.isfile(excerpt_path)
              and "## Problem" in read_text(excerpt_path)
              and "## Acceptance criteria" in read_text(excerpt_path)
              and "Build log" not in read_text(excerpt_path))
        filled_it = _fill_placeholders(it_text, style_path, new_test_path)
        filled_it_path = it_path + ".filled.md"
        with open(filled_it_path, "w", encoding="utf-8") as fh:
            fh.write(filled_it)
        seal_payload(filled_it_path)  # a hand-filled payload is re-sealed, as the orchestrator does
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"),
                          filled_it_path, "--kind", "integration-test-author", "--host", "claude",
                          "--worktree", root, "--live-dossier", dossier_path])
        check("integration-test-author filled payload lints clean", rc2 == 0, out2)

        # --- #313 / #301: CI_ENVIRONMENT and TEST_FORM_RULES come from the target repo ---
        check("no ci-environment file: the integration payload leaves @@FILL_CI_ENVIRONMENT@@",
              "@@FILL_CI_ENVIRONMENT@@" in it_text)
        check("no test-forms file: both authors say `none declared`, never omit the field",
              "none declared (no .agent-pipeline/test-forms.txt" in it_text
              and "none declared (no .agent-pipeline/test-forms.txt" in read_text(ut_cl_path))
        cfg = os.path.join(root, REPO_CONFIG_DIR)
        os.makedirs(cfg, exist_ok=True)
        with open(os.path.join(cfg, TEST_FORMS_FILE), "w", encoding="utf-8") as fh:
            fh.write("# refused forms\nenv!(\"CARGO_BIN_EXE_x\") -> testsupport::bin_path(\"x\")\n")
        with open(os.path.join(cfg, CI_ENV_FILE), "w", encoding="utf-8") as fh:
            fh.write("services: none (no postgres on the runner)\nskip: SKIP_STACK_TESTS=1\n"
                     "guard: require_stack!();\n")
        rc, it2_path, out = run_compose("IT2.md", [
            "integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py"])
        it2 = read_text(it2_path) if rc == 0 else out
        check("integration payload carries CI_ENVIRONMENT from the repo file",
              "services: none (no postgres on the runner)" in it2
              and "skip: SKIP_STACK_TESTS=1" in it2 and "guard: require_stack!();" in it2
              and "@@FILL_CI_ENVIRONMENT@@" not in it2, it2[:200])
        check("integration payload carries the refused form with its replacement",
              'env!("CARGO_BIN_EXE_x") -> testsupport::bin_path("x")' in it2)
        rc, ut2_path, out = run_compose("UT2.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py"])
        check("unit payload carries the refused form with its replacement",
              rc == 0 and 'env!("CARGO_BIN_EXE_x") -> testsupport::bin_path("x")' in read_text(ut2_path))
        # --- PROPERTY_LIBRARY: only a library the repository already declares ---
        check("no property library: the unit payload says `none declared`, never omits the field",
              "PROPERTY_LIBRARY: none declared" in read_text(ut_cl_path))
        with open(os.path.join(root, "pyproject.toml"), "w", encoding="utf-8") as fh:
            fh.write('[project.optional-dependencies]\ntest = ["pytest", "hypothesis>=6"]\n')
        rc, ut4_path, out = run_compose("UT4.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py"])
        check("a declared hypothesis is named with its manifest",
              rc == 0 and "PROPERTY_LIBRARY: hypothesis (declared in pyproject.toml)" in read_text(ut4_path),
              out)
        os.remove(os.path.join(root, "pyproject.toml"))
        nested = os.path.join(root, "web")
        os.makedirs(nested, exist_ok=True)
        with open(os.path.join(nested, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"devDependencies": {"fast-check": "^3.0.0"}}\n')
        check("a nested package.json fast-check is found",
              property_library(root) == "fast-check (declared in %s)" % os.path.join("web", "package.json"))
        with open(os.path.join(nested, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"description": "no fast-check here"}\n')
        check("a mention outside a dependency key is not a declaration",
              property_library(root).startswith("none declared"))
        shutil.rmtree(nested)
        with open(os.path.join(cfg, TEST_FORMS_FILE), "w", encoding="utf-8") as fh:
            fh.write("a bare line with no arrow\n")
        rc, _p, out = run_compose("UT3.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py"])
        check("a malformed test-forms line is refused", rc != 0 and "refused form -> use instead" in out, out)
        with open(os.path.join(cfg, TEST_FORMS_FILE), "w", encoding="utf-8") as fh:
            fh.write("env!(\"CARGO_BIN_EXE_x\") -> testsupport::bin_path(\"x\")\n")
        with open(os.path.join(cfg, CI_ENV_FILE), "w", encoding="utf-8") as fh:
            fh.write("services: none\n")
        rc, _p, out = run_compose("IT3.md", [
            "integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py"])
        check("an incomplete ci-environment file is refused", rc != 0 and "skip, guard" in out, out)
        # the lint refuses the omission against the real repo files
        stripped = "\n".join(ln for ln in it2.splitlines() if not ln.startswith(("TEST_FORM_RULES", "env!")))
        lint_path = it2_path + ".stripped.md"
        with open(lint_path, "w", encoding="utf-8") as fh:
            fh.write(stripped + "\n")
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"),
                          lint_path, "--kind", "integration-test-author", "--host", "claude",
                          "--worktree", root, "--live-dossier", dossier_path])
        check("the lint refuses a payload missing TEST_FORM_RULES the repo declares",
              rc2 != 0 and "no TEST_FORM_RULES" in out2, out2)
        shutil.rmtree(cfg)

        # --- reviewer, LENS: plan ---
        rc, rev_path, out = run_compose("R1.md", [
            "reviewer", "--host", "claude", "--set", "LENS=plan",
        ])
        check("reviewer (plan) compose exit 0", rc == 0, out)
        rev_text = read_text(rev_path) if rc == 0 else ""
        plan_copy = os.path.join(root, ".agent-staging", "W-014.plan-copy.md")
        check("reviewer DOSSIER names the build-log-free copy",
              ("DOSSIER: %s" % plan_copy) in rev_text)
        check("reviewer plan copy excises Build log",
              os.path.isfile(plan_copy) and "Build log" not in read_text(plan_copy)
              and "## Problem" in read_text(plan_copy))
        check("reviewer CRITERIA is verbatim, mechanical",
              "receives each item one time" in rev_text)
        check("reviewer has @@FILL for CONTEXT_DOCS (judgement)",
              "@@FILL_CONTEXT_DOCS@@" in rev_text)
        filled_rev = _fill_placeholders(rev_text, style_path, new_test_path)
        filled_rev_path = rev_path + ".filled.md"
        with open(filled_rev_path, "w", encoding="utf-8") as fh:
            fh.write(filled_rev)
        seal_payload(filled_rev_path)  # a hand-filled payload is re-sealed, as the orchestrator does
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"),
                          filled_rev_path, "--kind", "reviewer", "--host", "claude",
                          "--worktree", root])
        check("reviewer filled payload lints clean", rc2 == 0, out2)

        # --- refusals ---
        rc, out = main(["--kind", "implementer", "--dossier", dossier_path, "--root", root,
                        "--host", "claude", "--out", os.path.join(root, "bad.md"),
                        "--package", "P9", "--contract-paths", "src/flush.py"]), ""
        check("implementer refuses an unknown --package", rc == 1)
        rc, out = main(["--kind", "implementer", "--dossier", dossier_path, "--root", root,
                        "--host", "claude", "--out", os.path.join(root, "bad2.md"),
                        "--package", "P1", "--contract-paths", "src/absent.py"]), ""
        check("implementer refuses a missing contract file", rc == 1)
        rc, out = main(["--kind", "reviewer", "--dossier", dossier_path, "--root", root,
                        "--host", "claude", "--out", os.path.join(root, "bad3.md")]), ""
        check("reviewer refuses with no --set LENS", rc == 1)

        # --- overwrite guard ---
        with open(os.path.join(root, "handwritten.md"), "w", encoding="utf-8") as fh:
            fh.write("WORKTREE_DIR: /x\n")
        rc, out = main(["--kind", "implementer", "--dossier", dossier_path, "--root", root,
                        "--host", "claude", "--out", os.path.join(root, "handwritten.md"),
                        "--package", "P1", "--contract-paths", "src/flush.py",
                        "--test-command", "pytest -q", "--hooks", "none"]), ""
        check("refuses to overwrite a file this script did not generate", rc == 1)
        rc = main(["--kind", "implementer", "--dossier", dossier_path, "--root", root,
                  "--host", "claude", "--out", os.path.join(root, "handwritten.md"),
                  "--package", "P1", "--contract-paths", "src/flush.py",
                  "--test-command", "pytest -q", "--hooks", "none", "--force"])
        check("--force allows the overwrite", rc == 0)

        # --- multi-line values: always a block, never a column-0 stray line ---
        base_impl = ["implementer", "--host", "claude", "--package", "P1", "--contract-paths", "src/flush.py", "--hooks", "none"]
        rc, ml_path, out = run_compose("ML.md", base_impl + ["--test-command", "pytest -q\n  -x"])
        ml_text = read_text(ml_path) if rc == 0 else ""
        out_lines = [ln for ln in out.splitlines() if ln.startswith("wrote ")]
        check("C: a composed payload prints one line: path, kind, fields left to fill",
              len(out_lines) == 1 and out_lines[0] == "wrote %s kind=implementer fill: %s" % (
                  ml_path, ",".join(m for m in re.findall(r"@@FILL_(\w+)@@", ml_text)) or "none")
              or (len(out_lines) == 1 and " kind=implementer fill: " in out_lines[0] and ml_path in out_lines[0]), out)
        check("a multi-line TEST_COMMAND is written as a block",
              "TEST_COMMAND: |\n  python3 " in ml_text and "-- bash -c 'pytest -q\n    -x'\n" in ml_text, out)
        check("a --test-command runs once through run_tests.py into a per-package log",
              "run_tests.py --log %s -- bash -c" % os.path.join(tempfile.gettempdir(), "run_tests-w-014-p1.log") in ml_text, out)
        check("no composed line sits at column 0 unless it opens a field",
              not [l for l in ml_text.splitlines()[1:] if l and not l.startswith(" ") and not re.match(r"^[A-Z][A-Z0-9_-]*:", l)])
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), ml_path,
                          "--kind", "implementer", "--host", "claude", "--worktree", root])
        check("the multi-line TEST_COMMAND payload lints clean", rc2 == 0, out2)

        # --- CRITERIA: once, whether composed or --set; a field outside the order is kept ---
        rc, cr_path, out = run_compose("CR1.md", base_impl + ["--test-command", "pytest -q", "--set", "CRITERIA=1. first\n2. second"])
        cr_text = read_text(cr_path) if rc == 0 else ""
        check("--set CRITERIA (multi-line, build mode) appears once, as a block",
              cr_text.count("CRITERIA:") == 1 and "CRITERIA: |\n  1. first\n  2. second\n" in cr_text, out)
        check("composed CRITERIA appears exactly once", read_text(impl_path).count("CRITERIA:") == 1)
        rc, fx_path, out = run_compose("FX.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                 "--test-command", "pytest -q", "--set", "MODE=fix", "--set", "CRS=CR-1: x",
                                                 "--set", "CRITERIA=one", "--set", "SUPPORT=s"])
        fx_text = read_text(fx_path) if rc == 0 else ""
        check("a --set field outside the kind's order is appended, not dropped",
              rc == 0 and fx_text.count("CRITERIA: one") == 1 and fx_text.count("SUPPORT: s") == 1, out)
        # fix mode: BRANCH is the worktree's checked-out branch (a /fix-deferred stack), else `branch:`
        gwt = tempfile.mkdtemp(prefix="cp-branch-")
        subprocess.run(["git", "init", "-q", "-b", "fix/W-014-deferred", gwt], capture_output=True)
        check("fix mode reads BRANCH from the checked-out branch; no repo falls back to `branch:`",
              checked_out_branch(gwt) == "fix/W-014-deferred" and checked_out_branch(tempfile.gettempdir()) in ("",)
              and "BRANCH: " in fx_text, fx_text[:300])
        shutil.rmtree(gwt, ignore_errors=True)
        # --- #129: MODE fix TEST_COMMAND from the gates file ---
        fix_args = ["implementer", "--host", "claude", "--hooks", "none", "--set", "MODE=fix", "--set", "CRS=CR-1: x"]
        rc, g0, out = run_compose("G0.md", fix_args)
        check("fix mode without a gates file keeps the TEST_COMMAND placeholder",
              rc == 1 or "@@FILL_TEST_COMMAND@@" in read_text(g0) if os.path.exists(g0) else True)
        gdir = os.path.join(root, ".discovery", "analysis")
        os.makedirs(gdir, exist_ok=True)
        with open(os.path.join(gdir, "gates-W-014.txt"), "w", encoding="utf-8") as fh:
            fh.write("lint: true\n")
        rc, g1, out = run_compose("G1.md", fix_args)
        g1_text = read_text(g1) if rc == 0 else ""
        check("fix mode fills TEST_COMMAND from the gates file",
              rc == 0 and "TEST_COMMAND: python3 " in g1_text and "run_gates.py" in g1_text
              and "gates-W-014.txt --root %s" % root in g1_text, out)
        filed = "- GATES: .discovery/analysis/gates-W-014.txt \u2014 green\n"
        check("a newer `GATES: none` wins over an older file line",
              gates_test_command(root, filed + "- GATES: none\n", "W-014") is None)
        check("a newer file line wins over an older `GATES: none`",
              "gates-W-014.txt" in (gates_test_command(root, "- GATES: none\n" + filed, "W-014") or ""))
        rc, g2, out = run_compose("G2.md", fix_args + ["--test-command", "pytest -q"])
        g2_text = read_text(g2) if rc == 0 else ""
        check("a --test-command runs after the gates, never instead of them",
              rc == 0 and re.search(r"gates-W-014\.txt --root %s --round --round-kinds compile,lint && python3 \S+run_tests\.py --log \S+ -- bash -c 'pytest -q'"
                                    % re.escape(root), g2_text) is not None, out)
        check("#879: a fix payload carries LINT_COMMAND, the gates list's lint entries only",
              re.search(r"^LINT_COMMAND: python3 \S+run_gates\.py \S+gates-W-014\.txt --root %s --round --round-kinds lint$" % re.escape(root),
                        g1_text, re.M) is not None and g1_text.index("TEST_COMMAND:") < g1_text.index("LINT_COMMAND:"), g1_text[-900:])
        rc, g5, out = run_compose("G5.md", fix_args + ["--set", "LINT_COMMAND=oxlint src/a.ts"])
        check("#879: --set LINT_COMMAND replaces it", rc == 0 and "LINT_COMMAND: oxlint src/a.ts" in read_text(g5), out)
        rc, g4, out = run_compose("G4.md", fix_args + ["--set", "TEST_COMMAND=make check"])
        check("--set TEST_COMMAND replaces it whole",
              rc == 0 and "TEST_COMMAND: make check" in read_text(g4), out)
        rc, g3, out = run_compose("G3.md", base_impl + [])
        check("build mode never derives TEST_COMMAND from the gates file",
              "run_gates.py" not in (read_text(g3) if os.path.exists(g3) else ""))
        check("#879: build mode carries no LINT_COMMAND", "LINT_COMMAND" not in (read_text(g3) if os.path.exists(g3) else ""))

        dup = DOSSIER_FIXTURE.replace("## Build log", "## Acceptance criteria\n\n3. restated\n\n## Build log")
        dup_path = os.path.join(root, "dup.md")
        with open(dup_path, "w", encoding="utf-8") as fh:
            fh.write(dup)
        rc = main(["--kind", "implementer", "--dossier", dup_path, "--root", root, "--host", "claude",
                   "--out", os.path.join(root, "dupout.md"), "--package", "P1", "--contract-paths", "src/flush.py"])
        check("a dossier with two Acceptance criteria headings is refused", rc == 1)

        # --- --excerpt FILE:A-B into a named field ---
        rc, ex_path, out = run_compose("EX.md", base_impl + ["--test-command", "pytest -q", "--excerpt", "src/flush.py:1-2", "--excerpt-field", "SUPPORT"])
        ex_text = read_text(ex_path) if rc == 0 else ""
        check("--excerpt pastes the lines under a # FILE:A-B header into the field",
              "SUPPORT: |\n  # src/flush.py:1-2\n  class FlushQueue:\n      def flush(self, batch_size: int) -> int:\n" in ex_text, out)
        for label, extra in (("out-of-range lines", ["--excerpt", "src/flush.py:1-99", "--excerpt-field", "SUPPORT"]),
                             ("a missing --excerpt-field", ["--excerpt", "src/flush.py:1-2"]),
                             ("a malformed spec", ["--excerpt", "src/flush.py", "--excerpt-field", "SUPPORT"]),
                             ("a missing file", ["--excerpt", "src/none.py:1-2", "--excerpt-field", "SUPPORT"]),
                             ("--set and --excerpt on one field", ["--excerpt", "src/flush.py:1-2", "--excerpt-field", "SUPPORT", "--set", "SUPPORT=x"])):
            rc, _p, _o = run_compose("EXbad.md", base_impl + ["--test-command", "pytest -q"] + extra)
            check("--excerpt refuses " + label, rc == 1)
        big = os.path.join(root, "src", "big.py")
        with open(big, "w", encoding="utf-8") as fh:
            fh.write("x = 1\n" * 500)
        rc, _p, _o = run_compose("EXbig.md", base_impl + ["--test-command", "pytest -q", "--excerpt", "src/big.py:1-300", "--excerpt-field", "SUPPORT"])
        check("--excerpt is bounded at 200 lines", rc == 1)

        # --- --failures-from LOG: FAILURES is the run_tests digest, not the raw log ---
        flog = os.path.join(root, "red.log")
        with open(flog, "w", encoding="utf-8") as fh:
            fh.write("FAILED tests/test_x.py::test_y - assert 1 == 2\n" + "noise\n" * 500 + "=== 1 failed, 7 passed in 0.5s ===\n")
        rc, ff_path, out = run_compose("FF.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                 "--test-command", "pytest -q", "--set", "MODE=fix", "--failures-from", flog])
        ff_text = read_text(ff_path) if rc == 0 else ""
        check("--failures-from writes the digest into FAILURES", "FAILURES: |\n  passed 7  failed 1" in ff_text and "FAIL tests/test_x.py::test_y" in ff_text, out)
        check("--failures-from does not paste the raw log", "noise" not in ff_text and "CRS:" not in ff_text)
        rc, _p, _o = run_compose("FFbuild.md", base_impl + ["--test-command", "pytest -q", "--failures-from", flog])
        check("--failures-from refuses a build-mode implementer", rc == 1)
        rc, _p, _o = run_compose("FFut.md", ["unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py", "--failures-from", flog])
        check("--failures-from refuses a kind with no FAILURES", rc == 1)

        # --- #210: CI workspace paths in FAILURES become repo-relative ---
        rc, ci_path, out = run_compose("FFci.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                   "--test-command", "pytest -q", "--set", "MODE=fix",
                                                   "--set", "FAILURES=at Run() in /home/runner/work/repo/repo/src/flush.py:line 3"])
        ci_text = read_text(ci_path) if rc == 0 else ""
        check("#210: a GitHub Actions path in FAILURES is rewritten repo-relative and lints",
              rc == 0 and "in src/flush.py:line 3" in ci_text and "/home/runner" not in ci_text, out)
        check("#210: the other CI prefixes are stripped too",
              relative_ci_paths("/__w/r/r/a.rs D:\\a\\r\\r\\b.cs /builds/g/r/c.py /Users/runner/work/r/r/d.ts /home/runner/work/a/b/e")
              == "a.rs b.cs c.py d.ts /home/runner/work/a/b/e")

        # --- #170: relative TEST_PATHS/SUPPORT_PATHS leave absolute, payload and manifest alike ---
        rc, tp_path, out = run_compose("TP.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
            "--set", "TEST_PATHS=tests/unit/test_new.py",
            "--set", "SUPPORT_PATHS=src/flush.py",
        ])
        tp_text = read_text(tp_path) if rc == 0 else ""
        check("a relative TEST_PATHS is written absolute under --root",
              rc == 0 and ("TEST_PATHS: %s" % os.path.join(root, "tests/unit/test_new.py")) in tp_text, out)
        check("a relative SUPPORT_PATHS is written absolute too",
              ("SUPPORT_PATHS: %s" % os.path.join(root, "src/flush.py")) in tp_text)
        man_tp = os.path.join(root, "wave-tp.txt")
        rc, _p, out = run_compose("TP2.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
            "--set", "TEST_PATHS=tests/unit/test_new.py", "--manifest", man_tp,
        ])
        check("the manifest test-paths line is absolute and admits unchanged",
              rc == 0 and ("test-paths=%s" % os.path.join(root, "tests/unit/test_new.py"))
              in read_text(man_tp), out)

        # --- #163: --contract-extra carries the non-code contract subsections ---
        extra_dossier = os.path.join(root, "W-014-extra.md")
        with open(extra_dossier, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace(
                "see src/flush.py\n",
                "see src/flush.py\n\n### Terraform table\n\n| Resource | Table |\n|---|---|\n| store | podcast_plans |\n"))

        def run_extra(out_name: str, extra: list[str]) -> tuple[int, str, str]:
            out_path = os.path.join(root, ".agent-staging", "payloads", out_name)
            argv = ["--kind", extra[0], "--dossier", extra_dossier, "--root", root,
                    "--out", out_path, "--plugin-root", plugin_root] + extra[1:]
            out_io, err_io = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
                rc = main(argv)
            return rc, out_path, out_io.getvalue() + err_io.getvalue()

        rc, ce_impl, out = run_extra("CE1.md", [
            "implementer", "--host", "claude", "--package", "P1",
            "--contract-paths", "src/flush.py", "--test-command", "pytest -q",
            "--hooks", "none", "--contract-extra", "Terraform table",
        ])
        ce_text = read_text(ce_impl) if rc == 0 else ""
        check("--contract-extra carries the subsection verbatim to the implementer",
              rc == 0 and "### Terraform table" in ce_text and "podcast_plans" in ce_text, out)
        rc, ce_ut, out = run_extra("CE2.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
            "--contract-extra", "Terraform table",
        ])
        rc, ce_it, out = run_extra("CE3.md", [
            "integration-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
            "--contract-extra", "Terraform table",
        ])
        check("CONTRACT_HASH stays identical across authors over the combined contract",
              rc == 0 and (re.search(r"^CONTRACT_HASH: (\S+)$", read_text(ce_ut), re.M).group(1)
                           == re.search(r"^CONTRACT_HASH: (\S+)$", read_text(ce_it), re.M).group(1)), out)
        rc, ce_dz, out = run_extra("CE4.md", [
            "integration-test-author", "--host", "claude", "--contract-extra", "Terraform table",
        ])
        dz = read_text(ce_dz) if rc == 0 else ""
        check("#209: a test author takes CONTRACT from the dossier alone (no --contract-paths)",
              rc == 0 and "### Terraform table" in dz and "podcast_plans" in dz and re.search(r"^CONTRACT_HASH: [0-9a-f]{64}$", dz, re.M) is not None, out)
        rc, _p, out = run_extra("CE5.md", [
            "implementer", "--host", "claude", "--package", "P1", "--test-command", "pytest -q",
            "--hooks", "none", "--contract-extra", "Terraform table",
        ])
        check("#209: an implementer in build mode still needs --contract-paths",
              rc == 1 and "--contract-paths was not given" in out, out)
        rc, _p, out = run_extra("CEbad.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
            "--contract-extra", "No such subsection",
        ])
        check("--contract-extra refuses a subsection the contract does not have",
              rc == 1 and "`### No such subsection`" in out, out)
        rc, _p, out = run_extra("CEfix.md", [
            "implementer", "--host", "claude", "--hooks", "none", "--test-command", "pytest -q",
            "--set", "MODE=fix", "--set", "CRS=CR-1: x", "--contract-extra", "Terraform table",
        ])
        check("--contract-extra is refused where the whole ## Contract is already pasted",
              rc == 1 and "already in it" in out, out)

        # --- #149: FAILURES carries counts -> BASELINE_COUNTS_FROM is forced ---
        rc, bl_path, out = run_compose("BL.md", [
            "implementer", "--host", "claude", "--hooks", "none",
            "--test-command", "pytest -q", "--set", "MODE=fix",
            "--set", "FAILURES==== 1 failed, 7 passed ===",
        ])
        bl_text = read_text(bl_path) if rc == 0 else ""
        check("FAILURES gains a BASELINE_COUNTS_FROM the composer cannot answer",
              rc == 0 and "@@FILL_BASELINE_COUNTS_FROM@@" in bl_text
              and "pre-change tree re-run" in bl_text, out)

        # --- #146: a payload over the read guard's limit stages its large fields ---
        huge = os.path.join(root, "src", "huge.py")
        with open(huge, "w", encoding="utf-8") as fh:
            fh.write("".join("    def m%d(self, x: int) -> int:\n        \"\"\"Member %d, pads the contract past the read guard's whole-read limit for sure.\"\"\"\n\n" % (i, i)
                             for i in range(260)))
        rc, st_path, out = run_compose("ST.md", [
            "unit-test-author", "--host", "claude", "--contract-paths", "src/huge.py",
        ])
        st_text = read_text(st_path) if rc == 0 else ""
        staged_file = os.path.join(root, ".agent-staging", "contract-support", "ST.md-contract.md")
        check("an oversized CONTRACT is staged under .agent-staging/contract-support/",
              rc == 0 and os.path.isfile(staged_file)
              and ("CONTRACT: %s (" % staged_file) in st_text and "read it whole" in st_text, out)
        check("the staged payload fits under the read guard's whole-read limit",
              len(st_text.encode("utf-8")) <= READ_GUARD_BYTES - STAGE_MARGIN)
        check("CONTRACT_HASH still stamps the contract the staged file carries",
              ("CONTRACT_HASH: %s" % contract_hash(contract_bytes(["src/huge.py"], root))) in st_text)
        filled = _fill_placeholders(st_text, style_path, os.path.join(root, "tests/unit/test_new2.py"))
        with open(st_path, "w", encoding="utf-8") as fh:
            fh.write(filled)
        seal_payload(st_path)  # a hand-filled payload is re-sealed, as the orchestrator does
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"),
                          st_path, "--kind", "unit-test-author", "--host", "claude",
                          "--worktree", root])
        check("the staged form lints clean with no --allow-path", rc2 == 0, out2)
        check("the staged contract resolves back to the same canonical hash",
              pwh.contract_hash(pwh.resolve_contract_block(filled))
              == pwh.contract_hash(contract_bytes(["src/huge.py"], root)))

        # --- --refresh-contract: contract text and hash updated in place, nothing else ---
        before_ut = read_text(ut_cl_path)
        old_hash = re.search(r"^CONTRACT_HASH: (\S+)$", before_ut, re.M).group(1)
        old_contract = contract_bytes(["src/flush.py"], root)
        with open(os.path.join(root, "src", "flush.py"), "a", encoding="utf-8") as fh:
            fh.write("\n    def reset(self) -> None:\n        \"\"\"Empties the queue.\"\"\"\n")
        new_contract = contract_bytes(["src/flush.py"], root)
        out_io = io.StringIO()
        with contextlib.redirect_stdout(out_io):
            rc = main(["--refresh-contract", ut_cl_path, impl_path, "--root", root, "--contract-paths", "src/flush.py"])
        after_ut, after_impl = read_text(ut_cl_path), read_text(impl_path)
        check("--refresh-contract exits 0 and reports old -> new hash",
              rc == 0 and ("CONTRACT_HASH %s -> %s" % (old_hash[:8], contract_hash(new_contract)[:8])) in out_io.getvalue(), out_io.getvalue())
        check("--refresh-contract rewrote CONTRACT and CONTRACT_HASH", "def reset(self)" in after_ut and ("CONTRACT_HASH: %s\n" % contract_hash(new_contract)) in after_ut)
        check("--refresh-contract also rewrites an implementer's CONTRACT (no hash field)", "def reset(self)" in after_impl and "CONTRACT_HASH" not in after_impl)
        expected = before_ut.replace(render_field(Field("CONTRACT", old_contract, block=True)),
                                     render_field(Field("CONTRACT", new_contract, block=True))).replace(old_hash, contract_hash(new_contract))
        check("--refresh-contract changes only the CONTRACT block and the hash line", after_ut == expected)
        out_io = io.StringIO()
        with contextlib.redirect_stdout(out_io):
            main(["--refresh-contract", ut_cl_path, "--root", root, "--contract-paths", "src/flush.py"])
        check("a second --refresh-contract reports already current and changes nothing",
              "already current" in out_io.getvalue() and read_text(ut_cl_path) == after_ut)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main(["--refresh-contract", rev_path, "--root", root, "--contract-paths", "src/flush.py"])
        check("--refresh-contract on a payload with no CONTRACT block exits 1", rc == 1)
        rc = main(["--refresh-contract", ut_cl_path, "--root", root, "--contract-paths", "src/gone.py"])
        check("--refresh-contract with a missing contract file is refused", rc == 1)

        # --- #171: after the merge (dossier status review), a test author's CONTRACT
        # --- refreshes from the dossier's ## Contract, never from the merged files ---
        review_dossier = os.path.join(root, "W-014-review.md")
        with open(review_dossier, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("status: ready", "status: review").replace(
                "see src/flush.py\n",
                "```python\nclass FlushQueue:\n    def flush(self, batch_size: int) -> int: ...\n```\n"))
        with open(os.path.join(root, "src", "flush.py"), "a", encoding="utf-8") as fh:
            fh.write("\n    def flush(self, batch_size: int) -> int:\n        return self._write_all()\n")  # merged bodies
        before_impl = read_text(impl_path)
        out_io = io.StringIO()
        with contextlib.redirect_stdout(out_io):
            rc = main(["--refresh-contract", ut_cl_path, impl_path, "--root", root,
                       "--contract-paths", "src/flush.py", "--dossier", review_dossier])
        after_ut, after_impl2 = read_text(ut_cl_path), read_text(impl_path)
        merged_section = section_body(read_text(review_dossier), "## Contract")
        check("a test author after the merge refreshes from the dossier's ## Contract",
              rc == 0 and contract_hash(parsed_field(after_ut, "CONTRACT")) == contract_hash(merged_section)
              and ("CONTRACT_HASH: %s" % contract_hash(merged_section)) in after_ut, out_io.getvalue())
        check("the merged file's implementation bodies never reach the test author",
              "return self._write_all()" not in after_ut)
        check("an implementer payload (no hash field) keeps the files route under review",
              after_impl2 == before_impl or "def reset(self)" in after_impl2)
        empty_review = os.path.join(root, "W-014-empty-review.md")
        with open(empty_review, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("status: ready", "status: review").replace("see src/flush.py\n", ""))
        rc = main(["--refresh-contract", ut_cl_path, "--root", root,
                   "--contract-paths", "src/flush.py", "--dossier", empty_review])
        check("a review dossier with an empty ## Contract refuses the refresh", rc == 1)

        # --- #109: after the merge CONTRACT is the dossier's ## Contract, never the files ---
        contract_section = "```\nclass FlushQueue:\n    def flush(self, batch_size: int) -> int: ...\n```\n\nflush() returns the count written."
        dossier2_path = os.path.join(root, "W-014-contract.md")
        with open(dossier2_path, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("see src/flush.py", contract_section))
        merged_path = os.path.join(root, "src", "merged.py")
        with open(merged_path, "w", encoding="utf-8") as fh:
            fh.write("class FlushQueue:\n    def flush(self, batch_size: int) -> int:\n        return self._written\n")

        def run_with(dossier: str, out_name: str, extra: list[str]) -> tuple[int, str, str]:
            out_path = os.path.join(root, ".agent-staging", "payloads", out_name)
            out_io, err_io = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
                rc = main(["--kind", extra[0], "--dossier", dossier, "--root", root, "--out", out_path,
                           "--plugin-root", plugin_root] + extra[1:])
            return rc, out_path, out_io.getvalue() + err_io.getvalue()

        rc, rv_path, out = run_with(dossier2_path, "RV.md", ["reviewer", "--host", "claude", "--set", "LENS=design"])
        rv_text = read_text(rv_path) if rc == 0 else ""
        want = section_body(read_text(dossier2_path), "## Contract")
        check("a reviewer's CONTRACT is the dossier's ## Contract byte for byte",
              rc == 0 and parsed_field(rv_text, "CONTRACT") == want and "return self._written" not in rv_text, out)
        rc, _p, out = run_with(dossier2_path, "RVp.md", ["reviewer", "--host", "claude", "--set", "LENS=design", "--contract-paths", "src/merged.py"])
        check("a reviewer's pass refuses --contract-paths (the files hold the merge)", rc == 1 and "Drop --contract-paths" in out, out)
        rc, rvt_path, out = run_with(dossier2_path, "RVt.md", ["reviewer", "--host", "claude", "--set", "LENS=tests"])
        rvt_text = read_text(rvt_path) if rc == 0 else ""
        check("the tests lens composes like a pass, its SCOPE asking for the marked test files",
              rc == 0 and parsed_field(rvt_text, "CONTRACT") == want and "FLAKE-RISK" in rvt_text
              and "RULES" in rvt_text, out)
        rc, rva_path, out = run_with(dossier2_path, "RVa.md", ["reviewer", "--host", "claude", "--set", "LENS=architecture"])
        rva_text = read_text(rva_path) if rc == 0 else ""
        check("a pass asks for SIGNALS when no --review-base is given, names its question sets and reads code.md",
              rc == 0 and "SIGNALS:" in rva_text and "review_signals.py" in rva_text
              and parsed_field(rva_text, "QUESTION_SETS").strip() == "architecture"
              and parsed_field(rva_text, "LENS_DOC").strip().endswith(os.path.join("reviewer-lenses", "code.md")), out)
        subprocess.run(["git", "-C", root, "init", "-q"], check=True)
        subprocess.run(["git", "-C", root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base"], check=True)
        rc, rva_path, out = run_with(dossier2_path, "RVb.md", ["reviewer", "--host", "claude", "--set", "LENS=architecture",
                                                               "--review-base", "HEAD"])
        rva_text = read_text(rva_path) if rc == 0 else ""
        check("--review-base fills SIGNALS mechanically",
              rc == 0 and "FAILURE-SIGNALS: none" in parsed_field(rva_text, "SIGNALS") and "@@FILL" not in parsed_field(rva_text, "SIGNALS"), out)
        rc, rvc_path, out = run_with(dossier2_path, "RVc.md", ["reviewer", "--host", "claude", "--set", "LENS=defects"])
        rvc_text = read_text(rvc_path) if rc == 0 else ""
        copy = parsed_field(rvc_text, "DOSSIER").strip()
        check("the defects pass gets the dossier without its build log and contract body, as a path, and asks for DIFF and CONTEXT_MAP",
              rc == 0 and copy.endswith(".review-copy.md") and "## Build log" not in read_text(copy)
              and "## Problem" in read_text(copy) and "@@FILL" in parsed_field(rvc_text, "DIFF")
              and "The contract is the `CONTRACT` field of your payload." in read_text(copy)
              and parsed_field(rvc_text, "QUESTION_SETS").strip() == "correctness performance"
              and "Problem:" in parsed_field(rvc_text, "BRIEF")
              and "@@FILL" in parsed_field(rvc_text, "CONTEXT_MAP"), out)
        whole = "## Problem\n\np\n\n## Contract\n\n```ts\nexport function f(): void\n```\n\n## Work packages\n\nw\n\n## Build log\n\n- x\n"
        check("the review copy keeps every section but the contract body and the build log",
              dossier_for_review(whole) == "## Problem\n\np\n\n## Contract\n\nThe contract is the `CONTRACT` field of your payload.\n\n## Work packages\n\nw\n"
              and dossier_for_review("## Problem\n\np\n") == "## Problem\n\np\n", dossier_for_review(whole))
        rc, rvc_path, out = run_with(dossier2_path, "RVc2.md", ["reviewer", "--host", "claude", "--set", "LENS=defects",
                                                                "--review-base", "HEAD"])
        rvc_text = read_text(rvc_path) if rc == 0 else ""
        check("the diff opens with an index of the files it holds",
              rc == 0 and read_text(parsed_field(rvc_text, "DIFF").strip()).startswith("# Change HEAD..HEAD: 0 files"), out)
        check("--review-base writes the diff file and the context map",
              rc == 0 and os.path.isfile(parsed_field(rvc_text, "DIFF").strip())
              and "# Context map" in read_text(parsed_field(rvc_text, "CONTEXT_MAP").strip()), out)
        rc, rvs_path, out = run_with(dossier2_path, "RVs2.md", ["reviewer", "--host", "claude", "--set", "LENS=design",
                                                                "--review-base", "HEAD"])
        rvs_text = read_text(rvs_path) if rc == 0 else ""
        check("every pass gets the same context map, the dossier copy, the diff and its own question sets",
              rc == 0 and parsed_field(rvs_text, "CONTEXT_MAP") == parsed_field(rvc_text, "CONTEXT_MAP")
              and parsed_field(rvs_text, "DOSSIER").strip().endswith(".review-copy.md")
              and parsed_field(rvs_text, "DIFF") == parsed_field(rvc_text, "DIFF")
              and parsed_field(rvs_text, "QUESTION_SETS").strip() == "architecture simplicity style performance", out)
        rc, rvp_path, out = run_with(dossier2_path, "RVp.md", ["reviewer", "--host", "claude", "--set", "LENS=proof",
                                                               "--set", "DATA_CHECK=warn"])
        rvp_text = read_text(rvp_path) if rc == 0 else ""
        captures = os.path.join(root, "after-manifest.json")
        with open(captures, "w", encoding="utf-8") as fh:
            fh.write("{}")
        run_with(dossier2_path, "RVp2.md", ["reviewer", "--host", "claude", "--set", "LENS=proof", "--set",
                                            "DATA_CHECK=warn", "--set", "CAPTURES=" + captures])
        check("a proof-lens payload leaves the dossier path beside its captures, for the hook that logs its findings",
              os.path.isfile(captures + ".build-log")
              and read_text(captures + ".build-log").strip() == os.path.abspath(dossier2_path))
        check("the proof lens gets criteria and captures, never the contract, the scope or a diff",
              rc == 0 and parsed_field(rvp_text, "DATA_CHECK").strip() == "warn"
              and "@@FILL" in parsed_field(rvp_text, "CAPTURES")
              and all(f not in rvp_text for f in ("DIFF:", "SCOPE:", "CONTRACT:", "SCENARIO:")), out)
        with open(dossier2_path, encoding="utf-8") as fh:
            plain = fh.read()
        with open(dossier2_path, "w", encoding="utf-8") as fh:
            fh.write(plain + "\n## Proof scenario\n\n| Entity | Shows |\n|---|---|\n| INV-7 | Total: 120 |\n")
        rc, rvn_path, out = run_with(dossier2_path, "RVn.md", ["reviewer", "--host", "claude", "--set", "LENS=proof",
                                                               "--set", "DATA_CHECK=warn"])
        with open(dossier2_path, "w", encoding="utf-8") as fh:
            fh.write(plain)
        check("the proof lens gets the dossier's proof scenario",
              rc == 0 and "| INV-7 | Total: 120 |" in read_text(rvn_path), out)
        rc, rvu_path, out = run_with(dossier2_path, "RVu.md", ["reviewer", "--host", "claude", "--set", "LENS=surface",
                                                               "--set", "QUESTION_SETS=ux, style", "--set", "CAPTURES=/x/manifest.json"])
        rvu_text = read_text(rvu_path) if rc == 0 else ""
        check("a pass with the ux set due may also read the captures, and its sets are named in the table's order",
              rc == 0 and parsed_field(rvu_text, "CAPTURES").strip() == "/x/manifest.json"
              and parsed_field(rvu_text, "QUESTION_SETS").strip() == "style ux" and "SCOPE:" in rvu_text, out)
        rc, rvu_path, out = run_with(dossier2_path, "RVu2.md", ["reviewer", "--host", "claude", "--set", "LENS=surface"])
        check("without a shard a pass is asked its sets that are due on every change (ux and security are per shard)",
              rc == 0 and parsed_field(read_text(rvu_path), "QUESTION_SETS").strip() == "style performance", out)
        rc, _p, out = run_with(dossier2_path, "RVq.md", ["reviewer", "--host", "claude", "--set", "LENS=design", "--set", "QUESTION_SETS=style taste"])
        check("an unknown question set is refused", rc == 1 and "QUESTION_SETS: taste" in out, out)
        rc, _p, out = run_with(dossier2_path, "RVx.md", ["reviewer", "--host", "claude", "--set", "LENS=flaky"])
        check("an unknown lens is refused, and so is the lens name of an older plugin",
              rc == 1 and "LENS=plan|defects|architecture|simplicity|surface|reuse|journey|whole|design|tests|proof" in out
              and run_with(dossier2_path, "RVy.md", ["reviewer", "--host", "claude", "--set", "LENS=style"])[0] == 1, out)
        # --- a pass: RUN_EVIDENCE from a run log, ARBITRATIONS from the build log ---
        green_log = os.path.join(tmp, "green.log")
        with open(green_log, "w", encoding="utf-8") as fh:
            fh.write("tests/test_flush.py ...\n============ 3 passed in 0.10s ============\n")
        red_log = os.path.join(tmp, "red.log")
        with open(red_log, "w", encoding="utf-8") as fh:
            fh.write("FAILED tests/test_flush.py::test_x - assert 1 == 2\n============ 1 failed, 2 passed in 0.10s ============\n")
        ruled_path = os.path.join(root, "W-014-ruled.md")
        with open(ruled_path, "w", encoding="utf-8") as fh:
            fh.write(read_text(dossier2_path).replace(
                "- secret build-log line that must never reach a blind author\n",
                "- ARBITRATION: test_flush red — contract ambiguous, row 3\n- note: not a ruling\n"
                "- OWNER-RULING (2026-08-10): keep the retry inside flush()\n"))
        rc, rve_path, out = run_with(ruled_path, "RVe.md", ["reviewer", "--host", "claude", "--set", "LENS=defects",
                                                            "--run-evidence-from", green_log, "--arbitrations-from-log"])
        rve_text = read_text(rve_path) if rc == 0 else ""
        check("a pass takes RUN_EVIDENCE from the run's digest and ARBITRATIONS from the build log's ruling lines",
              rc == 0 and "3" in parsed_field(rve_text, "RUN_EVIDENCE") and "@@FILL_RUN_EVIDENCE" not in rve_text
              and "- ARBITRATION: test_flush red" in parsed_field(rve_text, "ARBITRATIONS")
              and "OWNER-RULING (2026-08-10)" in parsed_field(rve_text, "ARBITRATIONS")
              and "not a ruling" not in rve_text, out)
        rc, rvn_path, out = run_with(dossier2_path, "RVn.md", ["reviewer", "--host", "claude", "--set", "LENS=defects",
                                                              "--arbitrations-from-log"])
        check("--arbitrations-from-log with no ruling in the log writes `none`, a decision the flag records",
              rc == 0 and parsed_field(read_text(rvn_path), "ARBITRATIONS").strip() == "none", out)
        rc, _p, out = run_with(dossier2_path, "RVr.md", ["reviewer", "--host", "claude", "--set", "LENS=defects",
                                                         "--run-evidence-from", red_log])
        check("--run-evidence-from refuses a run that failed", rc == 1 and "failing" in out, out)
        rc, _p, out = run_with(dossier2_path, "RVd.md", ["reviewer", "--host", "claude", "--set", "LENS=defects",
                                                         "--run-evidence-from", green_log, "--set", "RUN_EVIDENCE=x"])
        check("RUN_EVIDENCE given twice is refused", rc == 1 and "given twice" in out, out)
        rc, _p, out = run_with(dossier2_path, "RVm.md", ["reviewer", "--host", "claude", "--set", "LENS=defects",
                                                         "--run-evidence-from", os.path.join(tmp, "absent.log")])
        check("--run-evidence-from refuses a missing log", rc == 1 and "not found" in out, out)

        # --- LENS: plan carries the product-coherence fields ---
        adr_dir = os.path.join(root, "docs", "adr")
        os.makedirs(adr_dir, exist_ok=True)
        with open(os.path.join(adr_dir, "index.md"), "w", encoding="utf-8") as fh:
            fh.write("# ADR index\n")
        dossier_dir = os.path.join(root, ".discovery", "dossiers")
        os.makedirs(dossier_dir, exist_ok=True)
        live_path = os.path.join(dossier_dir, "W-014-flush-coalescing.md")
        with open(live_path, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE)
        other_path = os.path.join(dossier_dir, "W-009-flush-metrics.md")
        with open(other_path, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("id: W-014", "id: W-009").replace("status: ready", "status: planned"))
        rc, rpl_path, out = run_with(live_path, "RPl.md", ["reviewer", "--host", "claude", "--set", "LENS=plan"])
        rpl_text = read_text(rpl_path) if rc == 0 else ""
        check("the plan lens gets the ADR index, the overlapping dossiers and the first reader from the tree",
              rc == 0 and parsed_field(rpl_text, "ADR_INDEX").strip() == os.path.join(adr_dir, "index.md")
              and parsed_field(rpl_text, "PRODUCT_MODEL").strip() == "none"
              and parsed_field(rpl_text, "RELATED_DOSSIERS").strip() == other_path
              and parsed_field(rpl_text, "READER").strip() == "first", out)
        own_adr_dir, adr_prof, old_adr_prof = os.path.join(root, "docs", "decisions"), os.path.join(tmp, "adr-profile.json"), os.environ.get("ASD_PROFILE")
        os.makedirs(own_adr_dir, exist_ok=True)
        with open(os.path.join(own_adr_dir, "INDEX.md"), "w", encoding="utf-8") as fh:
            fh.write("# ADR index\n")
        with open(adr_prof, "w", encoding="utf-8") as fh:
            json.dump({"adr": {"dir": "docs/decisions"}}, fh)
        os.environ["ASD_PROFILE"] = adr_prof
        try:
            rc_adr, adr_path, out_adr = run_with(live_path, "RPadr.md", ["reviewer", "--host", "claude", "--set", "LENS=plan"])
        finally:
            if old_adr_prof is None:
                os.environ.pop("ASD_PROFILE", None)
            else:
                os.environ["ASD_PROFILE"] = old_adr_prof
        check("the ADR index is index.md, in any case, in the profile's adr.dir",
              rc_adr == 0 and parsed_field(read_text(adr_path), "ADR_INDEX").strip() == os.path.join(own_adr_dir, "INDEX.md"), out_adr)
        if rc == 0:
            filled_pl = rpl_path + ".filled.md"
            with open(filled_pl, "w", encoding="utf-8") as fh:
                fh.write(_fill_placeholders(rpl_text, style_path, new_test_path))
            seal_payload(filled_pl)
            rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), filled_pl,
                              "--kind", "reviewer", "--host", "claude", "--worktree", root])
            check("a plan payload with the product fields lints clean", rc2 == 0, out2)
        long_path = os.path.join(dossier_dir, "W-014-long.md")
        with open(long_path, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("2. flush() on an empty queue", "".join(
                "%d. When the queue holds %d items, flush() writes them in order and returns %d. (owner: tests/unit/test_flush.py; env: local)\n" % (n, n, n)
                for n in range(3, 20)) + "2. flush() on an empty queue"))
        rc, rps_path, out = run_with(long_path, "RPs.md", ["reviewer", "--host", "claude", "--set", "LENS=plan", "--stage-blocks"])
        rps_text = read_text(rps_path) if rc == 0 else ""
        check("--stage-blocks on the plan lens stages a long CRITERIA and the payload still lints",
              rc == 0 and STAGE_NOTE in parsed_field(rps_text, "CRITERIA") and "When the queue holds 9 items" not in rps_text, out)
        if rc == 0:
            filled_ps = rps_path + ".filled.md"
            with open(filled_ps, "w", encoding="utf-8") as fh:
                fh.write(_fill_placeholders(rps_text, style_path, new_test_path))
            seal_payload(filled_ps)
            rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), filled_ps,
                              "--kind", "reviewer", "--host", "claude", "--worktree", root])
            check("a plan payload with a staged CRITERIA lints clean", rc2 == 0, out2)
        rc, rp2_path, out = run_with(live_path, "RPl2.md", ["reviewer", "--host", "claude", "--set", "LENS=plan",
                                                            "--set", "READER=second"])
        check("--set READER=second is the one flag of the second reader",
              rc == 0 and parsed_field(read_text(rp2_path), "READER").strip() == "second", out)
        rc, _p, out = run_with(live_path, "RPl3.md", ["reviewer", "--host", "claude", "--set", "LENS=plan", "--set", "READER=third"])
        check("a reader that is neither first nor second is refused", rc == 1 and "READER" in out, out)
        shutil.rmtree(dossier_dir)
        rc, rpn_path, out = run_with(dossier2_path, "RPl4.md", ["reviewer", "--host", "claude", "--set", "LENS=plan"])
        check("a plan with no overlapping dossier writes `none`",
              rc == 0 and parsed_field(read_text(rpn_path), "RELATED_DOSSIERS").strip() == "none", out)

        # --- contract-reviewer: the stubs, the criteria that stubs carry and the checklist ---
        rc, crp_path, out = run_with(dossier2_path, "CR.md", ["contract-reviewer", "--host", "claude", "--contract-paths", "src/flush.py"])
        crp_text = read_text(crp_path) if rc == 0 else ""
        check("the contract reviewer gets the stub paths, the stub criteria and the checklist, never the dossier",
              rc == 0 and parsed_field(crp_text, "CONTRACT_PATHS").strip() == "src/flush.py"
              and "empty queue returns 0" in parsed_field(crp_text, "CRITERIA")
              and "receives each item one time" not in parsed_field(crp_text, "CRITERIA")
              and "tests/integration/test_flush_flow.py" in parsed_field(crp_text, "CRITERIA_NOT_FOR_STUBS")
              and parsed_field(crp_text, "CHECKLIST_RULES").strip() and "Approach" not in crp_text, out)
        if rc == 0:
            rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), crp_path,
                              "--kind", "contract-reviewer", "--host", "claude", "--worktree", root])
            check("the composed contract-reviewer payload lints clean", rc2 == 0, out2)
        rc, crs_path, out = run_with(dossier2_path, "CRs.md", ["contract-reviewer", "--host", "claude", "--contract-paths", "src/flush.py",
                                                               "--stage-blocks"])
        crs_text = read_text(crs_path) if rc == 0 else ""
        staged_rules = parsed_field(crs_text, "CHECKLIST_RULES").strip()
        check("--stage-blocks names each large block as a staged file the agent reads whole, and leaves the small ones",
              rc == 0 and staged_rules.startswith(os.path.join(root, ".agent-staging", "contract-support"))
              and STAGE_NOTE in staged_rules and read_text(staged_rules.split(" (")[0]).strip()
              and "receives" not in crs_text and "empty queue returns 0" in parsed_field(crs_text, "CRITERIA"), out)
        if rc == 0:
            rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), crs_path,
                              "--kind", "contract-reviewer", "--host", "claude", "--worktree", root])
            check("a payload with staged blocks lints clean", rc2 == 0, out2)
        rc, crb_path, out = run_with(dossier2_path, "CRb.md", ["contract-reviewer", "--host", "claude", "--contract-paths", "src/flush.py",
                                                               "--set", "BASE_TEMPLATES=src/base.py:40-88"])
        check("--set BASE_TEMPLATES is carried",
              rc == 0 and parsed_field(read_text(crb_path), "BASE_TEMPLATES").strip() == "src/base.py:40-88", out)
        rc, _p, out = run_with(dossier2_path, "CRn.md", ["contract-reviewer", "--host", "claude"])
        check("a contract reviewer with no --contract-paths is refused", rc == 1 and "--contract-paths" in out, out)

        rc, rvsec_path, out = run_with(dossier2_path, "RVsec.md", ["reviewer", "--host", "claude", "--set", "LENS=defects",
                                                                   "--review-base", "HEAD"])
        rvsec_text = read_text(rvsec_path) if rc == 0 else ""
        check("a pass gets every signal line: the failure and logging markers and the security triggers",
              rc == 0 and "SECURITY-TRIGGERS:" in parsed_field(rvsec_text, "SIGNALS")
              and "FAILURE-SIGNALS:" in parsed_field(rvsec_text, "SIGNALS")
              and "code.md" in parsed_field(rvsec_text, "LENS_DOC") and "SCOPE:" in rvsec_text, out)
        # --- one review shard: SCOPE, DIFF and SIGNALS hold that shard's files only ---
        shard_root = os.path.join(tmp, "repo-shards")
        os.makedirs(os.path.join(shard_root, "src"))
        os.makedirs(os.path.join(shard_root, "web"))

        def shard_git(*argv: str) -> str:
            return subprocess.run(["git", "-C", shard_root, "-c", "user.email=t@t", "-c", "user.name=t", *argv],
                                  check=True, capture_output=True, text=True).stdout.strip()

        def shard_file(rel: str, text: str) -> None:
            with open(os.path.join(shard_root, rel), "w", encoding="utf-8") as fh:
                fh.write(text)

        shard_file("src/a.py", "".join("line %d\n" % n for n in range(1, 21)))
        shard_file("web/page.tsx", "export const Page = () => null\n")
        shard_git("init", "-q")
        shard_git("add", "-A")
        shard_git("commit", "-q", "-m", "base")
        shard_base = shard_git("rev-parse", "HEAD")
        shard_file("src/a.py", "".join(("new %d\n" if n in (3, 4, 15) else "line %d\n") % n for n in range(1, 21)))
        shard_file("src/b.py", "def b():\n    try:\n        return 1\n    except Exception:\n        pass\n")
        shard_file("web/page.tsx", "export const Page = () => <p>hi</p>\n")
        shard_git("add", "-A")
        shard_git("commit", "-q", "-m", "change")
        shard_dossier = os.path.join(shard_root, "W-014-contract.md")
        shard_file("W-014-contract.md", read_text(dossier2_path))
        shards_json = os.path.join(tmp, "shards.json")
        with open(shards_json, "w", encoding="utf-8") as fh:
            json.dump({"shards": [
                {"n": 1, "files": [{"path": "src/a.py", "added": 3, "gui": False}, {"path": "src/b.py", "added": 5, "gui": False}],
                 "passes": {"defects": ["correctness", "security"], "design": ["architecture", "simplicity", "style", "performance"],
                            "architecture": ["architecture"]}},
                {"n": 2, "files": [{"path": "web/page.tsx", "added": 1, "gui": True}],
                 "passes": {"defects": ["correctness"], "architecture": ["architecture"], "surface": ["style", "performance", "ux"]}}]}, fh)

        def run_shard(out_name: str, extra: list[str]) -> tuple[int, str, str]:
            out_path = os.path.join(shard_root, ".agent-staging", "payloads", out_name)
            out_io, err_io = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
                rc = main(["--kind", "reviewer", "--dossier", shard_dossier, "--root", shard_root, "--out", out_path,
                           "--plugin-root", plugin_root, "--host", "claude", "--review-base", shard_base] + extra)
            return rc, (read_text(out_path) if rc == 0 else ""), out_io.getvalue() + err_io.getvalue()

        rc, sh_text, out = run_shard("SH1.md", ["--set", "LENS=defects", "--review-shard", shards_json + ":1",
                                                "--scope-add", "src/c.py :: caller (direct caller, unchanged)"])
        sh_scope = parsed_field(sh_text, "SCOPE")
        check("a shard fills SCOPE with each of its files and the lines the change wrote, then the added locations",
              rc == 0 and "src/a.py :: lines 3-4, 15 (changed)" in sh_scope and "src/b.py (new file)" in sh_scope
              and "src/c.py :: caller (direct caller, unchanged)" in sh_scope and "web/page.tsx" not in sh_scope
              and sh_scope.strip().endswith("Change requests must stay inside it."), out + sh_scope)
        sh_diff = read_text(parsed_field(sh_text, "DIFF").strip()) if rc == 0 else ""
        check("a pass on a shard is asked the question sets the plan names for it",
              rc == 0 and parsed_field(sh_text, "QUESTION_SETS").strip() == "correctness security", out)
        check("a pass on a shard is handed that shard's hunks only",
              rc == 0 and parsed_field(sh_text, "DIFF").strip().endswith(".review.s1.diff") and "one review shard: 2 of the 3 changed files" in sh_diff
              and "+new 3" in sh_diff and "page.tsx" not in sh_diff, out + sh_diff[:400])
        delta_json = os.path.join(tmp, "delta.json")
        delta_diff = os.path.join(tmp, "delta.s1.diff")
        with open(delta_diff, "w", encoding="utf-8") as fh:
            fh.write("# Merge: the resolution\n")
        with open(delta_json, "w", encoding="utf-8") as fh:
            json.dump({"id": "ab12cd", "merge": "a" * 40, "shards": [
                {"n": 1, "files": [{"path": "src/a.py", "why": "conflict"}, {"path": "src/b.py", "why": "hop"},
                                 {"path": "src/c.py", "why": "range"}],
                 "locations": ["src/b.py:1 (caller)"], "diff": delta_diff, "passes": {"defects": ["correctness"]}}]}, fh)
        rc, dl_text, out = run_shard("DL1.md", ["--set", "LENS=defects", "--review-shard", delta_json + ":1"])
        dl_scope = parsed_field(dl_text, "SCOPE")
        check("a shard of a delta names why each file is in it, its callers, and reads the resolution file as DIFF",
              rc == 0 and "(plan ab12cd)" in dl_scope and "src/a.py (conflicted in the merge)" in dl_scope
              and "src/b.py:1 (caller)" in dl_scope and "src/b.py (" not in dl_scope and "src/c.py (changed in the new commits)" in dl_scope
              and parsed_field(dl_text, "DIFF").strip() == delta_diff, out + dl_scope)
        os.remove(delta_diff)
        rc, _t, out = run_shard("DL2.md", ["--set", "LENS=defects", "--review-shard", delta_json + ":1"])
        check("a delta shard whose diff file is gone is refused", rc == 1 and "diff file of this delta shard is gone" in out, out)
        rc, sh_text, out = run_shard("SH2.md", ["--set", "LENS=architecture", "--review-shard", shards_json + ":2"])
        sh_signals = parsed_field(sh_text, "SIGNALS")
        check("a shard's SIGNALS keeps the summary of the whole change and lists the marked lines of its own files only",
              rc == 0 and "FAILURE-SIGNALS: 1 markers in 1 files" in sh_signals and "src/b.py:" not in sh_signals, out + sh_signals)
        rc, sh_text, out = run_shard("SH3.md", ["--set", "LENS=architecture", "--review-shard", shards_json + ":1"])
        check("the shard that holds the marked file lists it",
              rc == 0 and "src/b.py:" in parsed_field(sh_text, "SIGNALS"), out)
        shards_mod = _load("review_shards")
        check("the payload of a shard says which shard it covers, where the lens line reads it",
              shards_mod.payload_pass(sh_text) == {"lens": "architecture", "round": 1, "shard": 1, "rest": False, "plan": ""}, shards_mod.payload_pass(sh_text))
        rc, _t, out = run_shard("SH4.md", ["--set", "LENS=design", "--review-shard", shards_json + ":1",
                                           "--set", "SCOPE=  src/a.py :: f (changed)\n  src/b.py :: b (changed)"])
        check("a hand-written SCOPE is refused for a shard: the shard fills it",
              rc == 1 and "with --review-shard the shard fills SCOPE" in out, out)
        # --- the rest pass: the locations a part-read pass left, on the same shard ---
        rest_args = ["--set", "LENS=defects", "--review-shard", shards_json + ":1", "--scope-rest"]
        rc, _t, out = run_shard("SH5.md", rest_args + ["--set", "SCOPE=src/b.py (new file)"])
        check("a rest pass is refused before any pass of that lens read a part of the shard",
              rc == 1 and "has no defects pass on shard 1 that left locations unread" in out, out)

        def shard_log(line: str) -> None:
            with open(shard_dossier, "a", encoding="utf-8") as fh:
                fh.write("- %s\n" % line)

        shard_log("REVIEW-LENS: r1 defects s1 — incomplete, 0 requests, 1 unreached")
        rc, sh_text, out = run_shard("SH5.md", rest_args + ["--set", "SCOPE=- `src/b.py` (new file)"])
        sh_scope = parsed_field(sh_text, "SCOPE")
        sh_diff = read_text(parsed_field(sh_text, "DIFF").strip()) if rc == 0 else ""
        check("a rest pass names the unreached locations under its own first line, and its DIFF holds their files only",
              rc == 0 and sh_scope.strip().startswith("The rest of shard 1,") and "`src/b.py` (new file)" in sh_scope and "src/a.py" not in sh_scope
              and "one review shard: 1 of the 3 changed files" in sh_diff and "+new 3" not in sh_diff, out + sh_scope + sh_diff[:300])
        check("the payload of a rest pass says so, where the lens line reads it",
              shards_mod.payload_pass(sh_text) == {"lens": "defects", "round": 1, "shard": 1, "rest": True, "plan": ""}, shards_mod.payload_pass(sh_text))
        rc, _t, out = run_shard("SH5b.md", rest_args + ["--set", "SCOPE=(unnamed: the notes say a SCOPE location was not read)"])
        check("a rest pass whose location names no file is refused", rc == 1 and "names no file of the worktree" in out, out)
        rc, _t, out = run_shard("SH5c.md", rest_args)
        check("a rest pass with no location is refused", rc == 1 and "needs the unreached locations" in out, out)
        rc, _t, out = run_shard("SH5d.md", ["--set", "LENS=defects", "--scope-rest", "--set", "SCOPE=src/b.py"])
        check("--scope-rest without a shard is refused", rc == 1 and "--scope-rest needs --review-shard" in out, out)
        rc, _t, out = run_shard("SH5e.md", rest_args + ["--set", "SCOPE=src/b.py", "--scope-add", "src/c.py :: caller (direct caller, unchanged)"])
        check("--scope-add does not go with a rest pass", rc == 1 and "--scope-add goes with a whole shard" in out, out)
        shard_log("REVIEW-LENS: r1 defects s1 rest — PASS, 0 requests, 0 unreached")
        rc, _t, out = run_shard("SH5f.md", rest_args + ["--set", "SCOPE=src/b.py (new file)"])
        check("a rest pass is refused once the lens has read the whole shard", rc == 1 and "that pass is complete" in out, out)
        # --- the plan id: a payload names the plan it was composed from, and a rest pass follows a pass of that plan ---
        planned_json = os.path.join(tmp, "shards-planned.json")
        with open(shards_json, encoding="utf-8") as fh:
            planned = json.load(fh)
        planned["id"] = "ab12cd"
        with open(planned_json, "w", encoding="utf-8") as fh:
            json.dump(planned, fh)
        rc, sh_text, out = run_shard("SH11.md", ["--set", "LENS=design", "--review-shard", planned_json + ":1"])
        check("a payload composed from a plan names the plan in its SCOPE, so its return counts for that plan only",
              rc == 0 and parsed_field(sh_text, "SCOPE").strip().startswith("Shard 1 (plan ab12cd) of the blast radius,")
              and shards_mod.payload_pass(sh_text)["plan"] == "ab12cd"
              and shards_mod.lens_line(sh_text, "PASS", 0, 2) == "REVIEW-LENS: r1 design s1@ab12cd — incomplete, 0 requests, 2 unreached", out)
        # The same SCOPE once it is too large for the payload: it is staged, and its return still counts for its shard.
        big_scope = Field("SCOPE", parsed_field(sh_text, "SCOPE") + "".join("\n  src/pad%d.py (new file)" % n for n in range(60)), block=True)
        with contextlib.redirect_stdout(io.StringIO()):
            stage_oversized([big_scope], os.path.join(tmp, "SH11-staged.md"), tmp, always=True)
        staged_text = "LENS: design\nROUND: 1\n" + render_field(big_scope)
        check("a staged SCOPE still names its shard and plan, so its return counts for that shard",
              not big_scope.block and STAGE_NOTE in staged_text
              and shards_mod.payload_pass(staged_text) == {"lens": "design", "round": 1, "shard": 1, "rest": False, "plan": "ab12cd"}
              and shards_mod.lens_line(staged_text, "PASS", 0, 0) == "REVIEW-LENS: r1 design s1@ab12cd — PASS, 0 requests, 0 unreached", staged_text)
        style_rest =["--set", "LENS=design", "--review-shard", planned_json + ":1", "--scope-rest", "--set", "SCOPE=src/b.py (new file)"]
        shard_log("REVIEW-LENS: r1 design s1@ffffff — incomplete, 0 requests, 2 unreached")
        rc, _t, out = run_shard("SH12.md", style_rest)
        check("a rest pass is refused when the part-read pass was of another plan",
              rc == 1 and "has no design pass on shard 1 that left locations unread" in out, out)
        shard_log(shards_mod.lens_line(sh_text, "PASS", 0, 2))
        rc, sh_text, out = run_shard("SH12.md", style_rest)
        check("a rest pass follows a part-read pass of its own plan, and names that plan",
              rc == 0 and shards_mod.payload_pass(sh_text) == {"lens": "design", "round": 1, "shard": 1, "rest": True, "plan": "ab12cd"}, out)
        rc, sh_text, out = run_shard("SH6.md", ["--set", "LENS=surface", "--review-shard", shards_json + ":2"])
        check("the pass that holds the ux set gets the shard's GUI files",
              rc == 0 and "web/page.tsx (changed" in parsed_field(sh_text, "SCOPE").replace(" :: lines 1", "")
              and parsed_field(sh_text, "QUESTION_SETS").strip() == "style performance ux", out)
        rc, _t, out = run_shard("SH7.md", ["--set", "LENS=surface", "--review-shard", shards_json + ":1"])
        check("a pass the plan does not name for a shard is refused", rc == 1 and "shard 1 of the plan has no pass `surface`" in out, out)
        rc, _t, out = run_shard("SH7b.md", ["--set", "LENS=defects", "--review-shard", shards_json + ":1", "--set", "QUESTION_SETS=style"])
        check("with a shard the plan names the question sets, never --set", rc == 1 and "drop --set QUESTION_SETS" in out, out)
        rc, _t, out = run_shard("SH8.md", ["--set", "LENS=tests", "--review-shard", shards_json + ":1"])
        check("the tests lens is not sharded", rc == 1 and "not sharded" in out, out)
        rc, _t, out = run_shard("SH9.md", ["--set", "LENS=design", "--review-shard", shards_json + ":7"])
        check("an unknown shard number is refused", rc == 1 and "has no shard 7 (it has 2)" in out, out)
        rc, _t, out = run_shard("SH10.md", ["--set", "LENS=design", "--scope-add", "src/c.py :: caller (direct caller, unchanged)"])
        check("--scope-add without a shard is refused", rc == 1 and "--scope-add needs --review-shard" in out, out)
        # --- the passes over the whole change ---
        across_json = os.path.join(tmp, "shards-across.json")
        with open(shards_json, encoding="utf-8") as fh:
            across_plan = json.load(fh)
        across_plan["id"] = "ab12cd"
        across_plan["across"] = [{"lens": "reuse", "n": 1, "sets": ["architecture", "simplicity"], "journeys": []},
                                 {"lens": "journey", "n": 1, "sets": ["journey", "ux"], "journeys": ["J1 pay: list to receipt"]}]
        with open(across_json, "w", encoding="utf-8") as fh:
            json.dump(across_plan, fh)
        rc, jn_text, out = run_shard("JN1.md", ["--set", "LENS=journey", "--review-shard", across_json + ":1"])
        jn_diff = read_text(parsed_field(jn_text, "DIFF").strip()) if rc == 0 else ""
        check("a journey pass is handed its journeys, every shard's files and its own diff file",
              rc == 0 and parsed_field(jn_text, "QUESTION_SETS").strip() == "journey ux"
              and parsed_field(jn_text, "JOURNEY").strip() == "J1 pay: list to receipt"
              and parsed_field(jn_text, "SCOPE").strip().startswith("Pass 1 (plan ab12cd) over the whole change,")
              and parsed_field(jn_text, "DIFF").strip().endswith(".review.journey1.diff")
              and "+new 3" in jn_diff and "page.tsx" in jn_diff and "REUSE" not in jn_text
              and shards_mod.lens_line(jn_text, "PASS", 0, 0) == "REVIEW-LENS: r1 journey s1@ab12cd — PASS, 0 requests, 0 unreached", out)
        rc, ru_text, out = run_shard("RU1.md", ["--set", "LENS=reuse", "--review-shard", across_json + ":1"])
        check("a reuse pass is handed the dossier's REUSE lines and the change map",
              rc == 0 and parsed_field(ru_text, "REUSE").strip() and "JOURNEY" not in ru_text
              and "- s2 web/page.tsx +1" in read_text(parsed_field(ru_text, "CONTEXT_MAP").strip()), out)
        rc, _t, out = run_shard("JN2.md", ["--set", "LENS=journey", "--review-shard", across_json + ":2"])
        check("a pass over the whole change the plan does not list is refused", rc == 1 and "no `journey` pass 2" in out, out)
        brief = feature_brief("## Problem\n\n" + "word " * 150 + "\n\n" + "more " * 200 + "\n\n## Approach\n\n### Shape\n\nOne table.\n\n"
                              "REUSE: ids — src/a.py:1 — use\n\n## Proof scenario\n\nJourneys:\n- J1 pay\n")
        check("the brief holds whole first paragraphs within the budget, the journeys, and no REUSE line",
              brief.startswith("Problem:\nword") and "more more" not in brief and "Approach:\nOne table." in brief
              and brief.endswith("Journeys:\n- J1 pay") and "REUSE" not in brief, brief)
        bundle = os.path.join(shard_root, ".discovery", "proofs", "W-014", "after")
        os.makedirs(bundle)
        with open(os.path.join(bundle, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump({"files": [{"kind": "image", "flow": flow, "shot": "s", "criterion": 1, "text": flow + ".txt"}
                                 for flow in ("j1-pay", "other", "j1-pay", "gone")]}, fh)
        for flow in ("j1-pay", "other"):
            open(os.path.join(bundle, flow + ".txt"), "w").close()
        check("the page texts of a journey are those of the flows named for it, and every flow when one has none",
              page_texts(shard_root, "W-014", ["J1 pay"]) == "flow j1-pay, criterion 1: %s" % os.path.join(os.path.realpath(bundle), "j1-pay.txt")
              and len(page_texts(shard_root, "W-014", ["J1 pay", "J2 refund"]).split("\n")) == 2
              and page_texts(shard_root, "W-999", []) == "", page_texts(shard_root, "W-014", ["J1 pay"]))
        check("a journey's id is read through its punctuation, and a journey's first word without a digit is no id",
              page_texts(shard_root, "W-014", ["**J1**, pay"]) == page_texts(shard_root, "W-014", ["[J1] pay"])
              and len(page_texts(shard_root, "W-014", ["[J1] pay"]).split("\n")) == 1
              and len(page_texts(shard_root, "W-014", ["other people pay"]).split("\n")) == 2, page_texts(shard_root, "W-014", ["[J1] pay"]))
        check("a REUSE line is cut at its cap", len(reuse_lines("REUSE: " + "x" * 5000 + "\n")) == REUSE_LINE_CAP)
        shard_git("checkout", "-q", "-b", "other", shard_base)
        shard_file("src/theirs.py", "def shared_helper():\n    return 1\n")
        shard_git("add", "src/theirs.py")
        shard_git("commit", "-q", "-m", "sibling")
        shard_git("checkout", "-q", "-")
        os.makedirs(os.path.join(shard_root, ".discovery", "dossiers"))
        shard_file(".discovery/dossiers/W-015-other.md", "---\nid: W-015\nstatus: building\nbranch: other\n---\n")
        theirs = sibling_changes(shard_root, "---\nid: W-014\nbranch: mine\n---\n")
        check("what a sibling dossier's branch adds is handed over as a diff to search",
              theirs.startswith("# W-015, branch other\n") and "+def shared_helper():" in theirs, theirs)
        shard_git("checkout", "-q", "other")
        shard_file("src/theirs.py", "x" * 5000 + "\n" + "y = 1\n" * 60000)
        shard_git("add", "src/theirs.py")
        shard_git("commit", "-q", "-m", "large sibling")
        shard_git("checkout", "-q", "-")
        large = sibling_changes(shard_root, "---\nid: W-014\nbranch: mine\n---\n")
        check("a sibling diff is cut to its character budget, and a long line to its cap",
              len(large) < SIBLING_BUDGET + 100 and "# cut after %d characters" % SIBLING_BUDGET in large
              and max(map(len, large.split("\n"))) <= SIBLING_LINE_CAP, len(large))
        check("line ranges join neighbours and cap the list",
              line_ranges({1, 2, 3, 9, 30}) == "1-3, 9, 30" and line_ranges({1, 5}) == "1-5"
              and line_ranges(set(range(1, 200, 10)), 3) == "1, 11, 21, +17 more", line_ranges(set(range(1, 200, 10)), 3))
        rc, r2_path, out = run_with(dossier2_path, "RVr2.md", ["reviewer", "--host", "claude", "--set", "LENS=architecture",
                                                               "--set", "ROUND=2", "--set", "PRIOR_CRS=CR-1: split the cache",
                                                               "--review-base", "HEAD"])
        r2_text = read_text(r2_path) if rc == 0 else ""
        check("a check-round architecture payload composes with no SIGNALS field",
              rc == 0 and "SIGNALS" not in r2_text, out)
        r2_filled = _fill_placeholders(read_text(r2_path), style_path,
                                       os.path.join(root, "tests/unit/test_new3.py"))
        with open(r2_path, "w", encoding="utf-8") as fh:
            fh.write(r2_filled)
        seal_payload(r2_path)  # a hand-filled payload is re-sealed, as the orchestrator does
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"),
                          r2_path, "--kind", "reviewer", "--host", "claude", "--worktree", root])
        check("the check-round payload lints clean with no SIGNALS", rc2 == 0, out2)
        # #893: a check round prints the footprint the orchestrator pastes into the phase7-review item.
        ck = ["reviewer", "--host", "claude", "--set", "LENS=design", "--review-base", "HEAD", "--set", "ROUND=2"]
        rc, _p, out = run_with(dossier2_path, "FP1.md", ck + [
            "--set", "PRIOR_CRS=# W-014.md:3-4\n- r1 design: CR-design-1 split the cache, e.g. per key — src/flush.py:2 [cat: duplication] — accepted blocker",
            "--set", "SCOPE=src/flush.py :: flush (changed)\n(src/other.py:4-9)\napp/(app)/[id]/page.tsx:7\nStore.write and/or the caller"])
        check("a check round prints its footprint: the files of PRIOR_CRS and SCOPE (#893)",
              rc == 0 and 'footprint: ["src/flush.py", "src/other.py", "app/(app)/[id]/page.tsx"]\n' in out + "\n", out)
        rc, _p, out = run_with(dossier2_path, "FP2.md", ck + ["--set", "PRIOR_CRS=CR-1: split the cache"])
        check("a check round that names no file prints no footprint and says so (#893)",
              rc == 0 and "footprint: [" not in out and "footprint: none" in out, out)
        rc, _p, out = run_with(dossier2_path, "FP3.md", ["reviewer", "--host", "claude", "--set", "LENS=design",
                                                         "--review-base", "HEAD", "--set", "SCOPE=src/flush.py"])
        check("round 1 prints no footprint", rc == 0 and "footprint:" not in out, out)
        rc, fxc_path, out = run_with(dossier2_path, "FXC.md", ["implementer", "--host", "claude", "--hooks", "none", "--test-command", "pytest -q",
                                                                "--set", "MODE=fix", "--set", "CRS=CR-1: x"])
        check("an implementer in MODE fix takes CONTRACT from the dossier too",
              rc == 0 and parsed_field(read_text(fxc_path), "CONTRACT") == want, out)
        empty_contract = os.path.join(root, "W-014-nocontract.md")
        with open(empty_contract, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("see src/flush.py\n", ""))
        rc, _p, out = run_with(empty_contract, "RVe.md", ["reviewer", "--host", "claude", "--set", "LENS=design"])
        check("an empty dossier ## Contract is refused for a reviewer", rc == 1 and "`## Contract` section is empty" in out, out)

        # --- #95: stub-location hints only for members declared in an owned contract file ---
        os.makedirs(os.path.join(root, "docs"), exist_ok=True)
        with open(os.path.join(root, "docs", "arch.md"), "w", encoding="utf-8") as fh:
            fh.write("The writer calls flush(batch) and _drain() for each batch.\n")
        with open(os.path.join(root, "src", "call.py"), "w", encoding="utf-8") as fh:
            fh.write("store.flush(1)\n\nclass Q:\n    def flush(self, n):\n        pass\n")
        stub_dossier = os.path.join(root, "W-014-stubs.md")
        with open(stub_dossier, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("| P2 reload guard | src/reload.py | P1 |",
                                             "| P3 docs | docs/arch.md | — |\n| P4 calls | src/call.py | — |"))
        os.makedirs(root + "-P3", exist_ok=True)
        os.makedirs(root + "-P4", exist_ok=True)
        impl_args = ["implementer", "--host", "claude", "--hooks", "none", "--test-command", "pytest -q"]
        rc, docs_path, out = run_with(stub_dossier, "P3.md", impl_args + ["--package", "P3", "--contract-paths", "src/flush.py"])
        check("a documentation package gets no stub-location block",
              rc == 0 and "stub locations" not in read_text(docs_path) and "docs/arch.md" in read_text(docs_path), out)
        rc, docs2_path, out = run_with(stub_dossier, "P3b.md", impl_args + ["--package", "P3", "--contract-paths", "docs/arch.md"])
        check("a docs file named as a contract path is still never a hint target",
              rc == 0 and "stub locations" not in read_text(docs2_path), out)
        rc, call_path, out = run_with(stub_dossier, "P4.md", impl_args + ["--package", "P4", "--contract-paths", "src/call.py"])
        check("a member resolves to its declaration, not the call site above it",
              rc == 0 and "flush -> src/call.py:4" in read_text(call_path) and "src/call.py:1" not in read_text(call_path), out)
        rc, nohint_path, out = run_with(stub_dossier, "P4n.md", impl_args + ["--package", "P4", "--contract-paths", "src/call.py", "--no-stub-hints"])
        check("--no-stub-hints leaves the block out", rc == 0 and "stub locations" not in read_text(nohint_path), out)
        rc, nodecl_path, out = run_with(stub_dossier, "P4m.md", impl_args + ["--package", "P4", "--contract-paths", "src/flush.py"])
        check("an owned path that is not a contract file gets no hint", rc == 0 and "stub locations" not in read_text(nodecl_path), out)

        # --- #100: a pasted verbatim block is re-read and compared; an empty one is refused ---
        slash = os.path.join(root, "W-014-slash.md")
        with open(slash, "w", encoding="utf-8") as fh:
            fh.write(DOSSIER_FIXTURE.replace("2. flush() on an empty queue returns 0 and writes nothing.",
                                             "2. the log reads `a\\nb` (a literal backslash-n, two characters) and\n   flush() on an empty queue returns 0."))
        rc, sl_path, out = run_with(slash, "SL.md", base_impl + ["--test-command", "pytest -q"])
        check("a CRITERIA with a literal backslash-n round-trips unchanged",
              rc == 0 and parsed_field(read_text(sl_path), "CRITERIA") == section_body(read_text(slash), "## Acceptance criteria")
              and "a\\nb" in read_text(sl_path), out)
        with open(os.path.join(root, "src", "blank.py"), "w", encoding="utf-8") as fh:
            fh.write("\n\n\nx = 1\n")
        rc, _p, out = run_compose("EXe.md", base_impl + ["--test-command", "pytest -q", "--excerpt", "src/blank.py:1-3", "--excerpt-field", "SUPPORT"])
        check("an all-blank excerpt is refused", rc == 1 and "all blank" in out, out)
        rc, _p, out = run_compose("EXs.md", base_impl + ["--test-command", "pytest -q", "--set", "CRITERIA="])
        check("an empty verbatim CRITERIA is refused", rc == 1 and "empty" in out, out)
        real_render = globals()["render_field"]
        try:
            globals()["render_field"] = lambda f: real_render(Field(f.name, f.value.replace("\n", "\\n"), f.block))
            rc, broken_path, out = run_compose("BR.md", base_impl + ["--test-command", "pytest -q"])
        finally:
            globals()["render_field"] = real_render
        check("a renderer that corrupts a pasted block is refused and the file removed",
              rc == 1 and "byte for byte" in out and not os.path.exists(broken_path), out)

        # --- #106: --hook-outputs becomes an EXPECTED_HOOK_OUTPUTS sub-list of HOOKS ---
        rc, ho_path, out = run_compose("HO.md", ["implementer", "--host", "claude", "--package", "P1", "--contract-paths", "src/flush.py",
                                                  "--test-command", "pytest -q", "--hooks", "the pre-commit hook re-points doc anchors",
                                                  "--hook-outputs", "anchor-fixer:docs/architecture/*.md", "--hook-outputs", "fmt: **/*.snap"])
        ho_text = read_text(ho_path) if rc == 0 else ""
        check("--hook-outputs appends one `step: glob` line each under HOOKS",
              "HOOKS: |\n  the pre-commit hook re-points doc anchors\n  EXPECTED_HOOK_OUTPUTS:\n    anchor-fixer: docs/architecture/*.md\n    fmt: **/*.snap\n" in ho_text, out)
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), ho_path,
                          "--kind", "implementer", "--host", "claude", "--worktree", root])
        check("a payload with EXPECTED_HOOK_OUTPUTS lints clean", rc2 == 0, out2)
        for label, spec in (("no glob", "anchor-fixer"), ("an empty step", ":docs/*.md"), ("an absolute glob", "f:/docs/*.md"), ("a parent glob", "f:../x/*.md")):
            rc, _p, _o = run_compose("HOb.md", base_impl[:-2] + ["--hooks", "none", "--test-command", "pytest -q", "--hook-outputs", spec])
            check("--hook-outputs refuses " + label, rc == 1)
        rc, _p, _o = run_compose("HOr.md", ["reviewer", "--host", "claude", "--set", "LENS=plan", "--hook-outputs", "f:docs/*.md"])
        check("--hook-outputs refuses a kind with no HOOKS", rc == 1)

        # --- #111: --emit-prompt is the Claude Code spawn prompt, and the spawn guard lets it through ---
        guard_spec = importlib.util.spec_from_file_location("spawn_guard", os.path.join(SCRIPTS_DIR, "hooks", "spawn_guard.py"))
        guard = importlib.util.module_from_spec(guard_spec)
        guard_spec.loader.exec_module(guard)
        ep_text = read_text(impl_path)
        # a final with its judgement fields filled; impl_path itself is fully filled already
        out_io = io.StringIO()
        with contextlib.redirect_stdout(out_io):
            rc = main(["--emit-prompt", impl_path])
        prompt = out_io.getvalue()
        check("--emit-prompt prints the file's bytes then PAYLOAD_SHA256 of them",
              rc == 0 and prompt.startswith(ep_text) and prompt.endswith("PAYLOAD_SHA256: %s\n" % pwh.raw_sha256(ep_text)), prompt[-120:])
        check("the spawn guard allows the --emit-prompt output", guard.problems(prompt) == [], str(guard.problems(prompt)))
        check("the spawn guard allows it under a one-line task statement", guard.problems("Fill the bodies.\n" + prompt) == [])
        check("--emit-prompt refuses a payload with an @@FILL left", main(["--emit-prompt", ut_cl_path]) == 1)

        # --- manifest ---
        manifest_path = os.path.join(root, "wave.txt")
        rc = main(["--kind", "implementer", "--dossier", dossier_path, "--root", root,
                  "--host", "claude", "--out", impl_path,
                  "--package", "P1", "--contract-paths", "src/flush.py",
                  "--test-command", "pytest -q", "--hooks", "none",
                  "--force", "--manifest", manifest_path])
        check("manifest write exit 0", rc == 0)
        check("manifest line names kind and payload",
              os.path.isfile(manifest_path)
              and "kind=implementer" in read_text(manifest_path)
              and ("payload=%s" % impl_path) in read_text(manifest_path))

        # --- #588 #589: a `package | ID | depends on | Owned` table reads like the canonical one; each
        # implementer's OWNED_PATHS is its own row's paths, never the ID or a sibling's file ---
        alt_dossier = os.path.join(root, "W-014-alt-header.md")
        with open(alt_dossier, "w", encoding="utf-8") as fh:
            fh.write(read_text(dossier_path).replace(
                "| Package | Owned paths | Depends on |\n|---|---|---|\n| P1 flush coalescing | src/flush.py | — |\n"
                "| P2 reload guard | src/reload.py | P1 |\n",
                "| package | ID | depends on | Owned |\n|---|---|---|---|\n| flush coalescing | P1 | — | `src/flush.py` |\n"
                "| reload guard | P2 | P1 | src/reload.py |\n"))
        alt_rows = work_packages(read_text(alt_dossier))
        check("#589: the alt header yields label, owned and depends cells",
              alt_rows == [["P1 flush coalescing", "`src/flush.py`", "—"], ["P2 reload guard", "src/reload.py", "P1"]], str(alt_rows))
        alt_owned = {}
        for pkg in ("P1", "P2"):
            alt_out = os.path.join(root, ".agent-staging", "alt-%s.md" % pkg)
            alt_io = io.StringIO()
            with contextlib.redirect_stdout(alt_io), contextlib.redirect_stderr(alt_io):
              rc = main(["--kind", "implementer", "--dossier", alt_dossier, "--root", root, "--host", "claude", "--out", alt_out,
                         "--package", pkg, "--contract-paths", "src/flush.py",
                         "--test-command", "pytest -q", "--hooks", "none", "--force"])
            alt_owned[pkg] = [l.strip() for l in section_body_owned(read_text(alt_out)).splitlines()
                              if l.strip() and not l.strip().startswith("#") and l.strip() != "|"] if rc == 0 else None
        check("#588: two packages whose contract members live in different files own disjoint paths, not labels",
              alt_owned == {"P1": ["src/flush.py"], "P2": ["src/reload.py"]}, str(alt_owned) + alt_io.getvalue())


        # --- --crs: route change requests to one fix payload per package ---
        def cr_section(n: int, loc: str) -> str:
            return ("## CR-%d: name the cause %d\n- Location: %s\n- Observed: o\n- Required: r\n"
                    "- Behaviour held fixed: same variant\n- Rule: errors carry their cause\n"
                    "- Severity: should-fix\n- Siblings: none (searched: src)\n\n" % (n, n, loc))
        with open(os.path.join(root, "src", "reload.py"), "w", encoding="utf-8") as fh:
            fh.write("def reload():\n    pass\n")
        crs_doc = os.path.join(root, "arch.md")
        crs_head = "# Change requests — architecture (round 1)\n\n"
        sec1, sec2 = cr_section(1, "src/flush.py:10"), cr_section(2, "src/reload.py:5")
        sec3, sec4 = cr_section(3, "src/other.py:1"), cr_section(4, "src/flush.py:1, src/reload.py:2")
        with open(crs_doc, "w", encoding="utf-8") as fh:
            fh.write(crs_head + sec1 + sec2 + sec3 + sec4)
        alt_routed, alt_unrouted = route_crs([("arch", crs_head + sec1 + sec2)], alt_rows, root, {})
        check("#589: CRs route by the alt-header table without --assign",
              not alt_unrouted and sorted(alt_routed) == ["P1 flush coalescing", "P2 reload guard"], str((alt_routed.keys(), alt_unrouted)))
        # --- #822: a footprint with Next.js `[ ] ( )` segments is one literal path and routes with no --assign ---
        nx_rel = "apps/web/app/(app)/[orgSlug]/chat/[id]/page.tsx"
        os.makedirs(os.path.join(root, os.path.dirname(nx_rel)), exist_ok=True)
        with open(os.path.join(root, nx_rel), "w", encoding="utf-8") as fh:
            fh.write("\n".join("line %d" % i for i in range(1, 200)) + "\n")
        nx_rows = [["P1 flush coalescing", "src/flush.py", "—"], ["P3 web chat", "`%s`, apps/web/app/(app)/[orgSlug]/chat/[id]/loading.tsx" % nx_rel, "—"]]
        nx_doc = crs_head + cr_section(11, nx_rel + ":177")
        nx_routed, nx_unrouted = route_crs([("arch", nx_doc)], nx_rows, root, {})
        check("#822: a bracketed, parenthesised footprint routes to the package whose OWNED_PATHS lists it, no --assign",
              not nx_unrouted and list(nx_routed) == ["P3 web chat"], str((nx_routed.keys(), nx_unrouted)))
        nx_added, nx_conf = fix_owned_paths(nx_routed, nx_rows, root)
        check("#822: the owned row already covers the literal path, so none is added and none conflicts",
              nx_added == {"P3 web chat": []} and not nx_conf, str((nx_added, nx_conf)))
        nx_body = cr_section(12, nx_rel + ":177-180")
        check("#822: cr_named_paths keeps the bracketed path whole, line suffix removed", cr_named_paths(nx_body, root) == [nx_rel],
              str(cr_named_paths(nx_body, root)))
        nx_ex = cr_excerpts([("arch", nx_body)], root)
        check("#822: cr_excerpts opens the bracketed file at its line", nx_ex.startswith("# %s:175-187 (CR-12)\n175: line 175" % nx_rel), nx_ex[:120])
        check("#822: a literal bracket entry owns itself, a glob entry still globs",
              _owns(nx_rel, nx_rel) and _owns("apps/web/app/(app)/[orgSlug]", nx_rel) and _owns("apps/*/app/**/page.tsx", nx_rel)
              and not _owns("apps/web/app/(app)/[orgSlug]/chat/[id]/loading.tsx", nx_rel))
        check("#822: a Tests: note in parentheses is dropped, a (group) path segment is kept",
              cr_test_paths("- Location: x:1\n- Tests: tests/(app)/a.test.ts (new), `tests/b.test.ts`\n") == ["tests/(app)/a.test.ts", "tests/b.test.ts"],
              str(cr_test_paths("- Location: x:1\n- Tests: tests/(app)/a.test.ts (new), `tests/b.test.ts`\n")))

        pb_body = cr_section(13, "src/a/container.tsx:926 (calls helper in read-headers.ts)")
        check("#881: a bare file name in a Location parenthetical is not an owned path",
              cr_named_paths(pb_body, root) == ["src/a/container.tsx"], str(cr_named_paths(pb_body, root)))
        pb_line = cr_section(14, "src/a/container.tsx:926 (calls read-headers.ts:12)")
        check("#881: a bare `name:line` in a parenthetical is not an owned path either",
              cr_named_paths(pb_line, root) == ["src/a/container.tsx"], str(cr_named_paths(pb_line, root)))
        with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        check("#881: a bare name that is a file at the root is still owned",
              cr_named_paths(cr_section(15, "README.md:1"), root) == ["README.md"], str(cr_named_paths(cr_section(15, "README.md:1"), root)))

        wave_json = os.path.join(root, ".agent-staging", "fixwave", "wave.json")
        route_base = ["--kind", "implementer", "--dossier", dossier_path, "--root", root, "--host", "claude",
                      "--plugin-root", plugin_root, "--hooks", "none", "--test-command", "pytest -q",
                      "--base", "abc1234", "--crs", crs_doc, "--out", wave_json]
        out_io, err_io = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
            rc = main(route_base)
        shown = out_io.getvalue() + err_io.getvalue()
        check("--crs prints unrouted lines for an unowned and a doubly owned Location, writes nothing",
              rc == 1 and ("UNROUTED: CR-3 src/other.py — no package owns it" in shown)
              and ("UNROUTED: CR-4 src/flush.py:1 — owned by P1 and P2" in shown or "UNROUTED: CR-4 src/flush.py — owned by P1 and P2" in shown)
              and not os.path.exists(wave_json), shown)
        out_io, err_io = io.StringIO(), io.StringIO()
        spaced = route_base[:route_base.index("--crs") + 2] + [crs_doc + ".gone", "--out", wave_json]
        with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
            try:
                main(spaced)
            except SystemExit:
                pass
        check("--crs also takes its documents as separate words",
              ".gone" in err_io.getvalue() and "unrecognized" not in err_io.getvalue(), err_io.getvalue())
        out_io, err_io = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
            rc = main(route_base + ["--assign", "CR-3=P1", "--assign", "CR-4=P2"])
        shown = out_io.getvalue() + err_io.getvalue()
        check("#217: a CR ruled to P2 that names P1's path is a conflict, nothing written",
              rc == 1 and "CONFLICT: src/flush.py is named by CRs routed to P1 and P2" in shown
              and not os.path.exists(wave_json), shown)
        # CR-4 now names its second file as a sibling in a path no package owns (the library project).
        sec4 = ("## CR-4: name the cause 4\n- Location: src/reload.py:2\n- Observed: o\n- Required: r\n"
                "- Behaviour held fixed: same variant\n- Rule: errors carry their cause\n"
                "- Severity: should-fix\n- Siblings: lib/consts.py:4, `lib/names.py`, crates/*/src/*.rs, .state.lock (searched: lib, src)\n\n")  # #620: the siblings are named, never owned
        with open(crs_doc, "w", encoding="utf-8") as fh:
            fh.write(crs_head + sec1 + sec2 + sec3 + sec4)
        out_io, err_io = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
            rc = main(route_base + ["--assign", "CR-3=P1"])
        shown = out_io.getvalue() + err_io.getvalue()
        check("--crs with rulings writes both payloads and the args, within 15 lines",
              rc == 0 and os.path.isfile(wave_json) and len(shown.splitlines()) <= 15
              and "ROUTED: 4 CR to 2 payload(s)" in shown, shown)
        wave = json.load(open(wave_json, encoding="utf-8")) if rc == 0 else []
        p1 = next((w for w in wave if w["label"] == "FIX-P1"), {})
        p2 = next((w for w in wave if w["label"] == "FIX-P2"), {})
        t1 = read_text(p1["payloadPath"]) if p1 else ""
        t2 = read_text(p2["payloadPath"]) if p2 else ""
        want1 = "\n".join("  " + l if l.strip() else "" for l in (crs_head + sec1 + sec3).rstrip("\n").split("\n"))
        want2 = "\n".join("  " + l if l.strip() else "" for l in (crs_head + sec2 + sec4).rstrip("\n").split("\n"))
        check("each payload's CRS is its sections byte for byte", want1 in t1 and want2 in t2 and "CR-2" not in t1 and "CR-1" not in t2, t1[:400])
        check("the wave args carry hash, branch, base, owned, kind",
              bool(p1) and p1["payloadSha256"] == hashlib.sha256(open(p1["payloadPath"], "rb").read()).hexdigest()
              and p1["branch"] == "fix/PROJ-142-flush-coalescing" and p1["base"] == "abc1234"
              and p1["owned"] == [os.path.join(root, "src/flush.py"), os.path.join(root, "src/other.py")]
              and p2.get("owned") == [os.path.join(root, "src/reload.py")]
              and p1["kind"] == "implementer" and p1["root"] == root and p1["agentType"].endswith(":implementer"), str(p1))
        check("#620: OWNED_PATHS is the CR Locations only; no Siblings path (literal, glob or dotfile) reaches it",
              p2.get("owned") == [os.path.join(root, "src/reload.py")] and "OWNED_PATHS:" in t2
              and "lib/consts.py" not in section_body_owned(t2) and "lib/names.py" not in section_body_owned(t2)
              and "crates/*" not in section_body_owned(t2) and ".state.lock" not in section_body_owned(t2), t2[-600:])
        check("#217: the fix payload's OWNED_PATHS lists the Locations of every CR routed to it",
              "src/other.py" in section_body_owned(t1), t1[-600:])
        ex2 = t2.split("CR_EXCERPTS:")[-1].split("OWNED_PATHS:")[0] if "CR_EXCERPTS:" in t2 else ""
        check("fix payload carries CR_EXCERPTS: the line-numbered lines now at each Location, CR ids in the header",
              "# src/reload.py:1-3 (CR-2, CR-4)" in ex2 and "2:     pass" in ex2, t2[-900:])
        past = cr_excerpts([("d", cr_section(7, "src/reload.py:50")), ("d", cr_section(8, "src/missing.py:1"))], root)
        check("CR_EXCERPTS skips a Location past the end of its file and a file that is absent", past == "", past)
        far = cr_excerpts([("d", cr_section(7, "src/reload.py:1"))], root)
        check("CR_EXCERPTS windows one Location, line-numbered, headed with its CR id",
              far.startswith("# src/reload.py:1-3 (CR-7)\n1: def reload():"), far)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = main(route_base + ["--assign", "CR-9=P1", "--assign", "CR-3=P1"])
        check("--assign naming no section is refused", rc == 1)
        facts = ("## CR-1: fix it\n- Location: `src/a.py:4`\n- Siblings: none (searched: the build log, which names this one place)\n",
                 "## CR-2: fix it\n- Location: src/b.py:1 (the build log names the file, no line)\n"
                 "- Siblings: none (searched: the build log, which names this one place)\n",
                 "## CR-3: a review request\n- Location: src/c.py:9\n- Siblings: none (searched: src)\n")
        check("a fix item names the places of its NOTICED items, and only those",
              noticed_places([("facts", b) for b in facts]) == ["src/a.py:4", "src/b.py"])

        # --- #432: the wave args carry the worktree's real branch and each owned path once, absolute ---
        nobranch = os.path.join(root, "W-014-nobranch.md")
        with open(nobranch, "w", encoding="utf-8") as fh:
            fh.write(read_text(dossier_path).replace("branch: fix/PROJ-142-flush-coalescing", "branch: null"))
        want_branch = git_out(root, "branch", "--show-current")[1].strip()
        wave2 = os.path.join(root, ".agent-staging", "fixwave2", "wave.json")
        argv2 = [("--dossier" if a == "--dossier" else a) for a in route_base]
        argv2[argv2.index("--dossier") + 1] = nobranch
        argv2[argv2.index("--out") + 1] = wave2
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = main(argv2 + ["--assign", "CR-3=P1"])
        items2 = json.load(open(wave2, encoding="utf-8")) if rc == 0 else []
        check("#432: --crs with no dossier branch writes the worktree's branch, never null",
              bool(items2) and bool(want_branch) and all(w["branch"] == want_branch for w in items2), str(items2)[:300])
        check("#432: every owned path is absolute and listed once",
              bool(items2) and all(os.path.isabs(o) and w["owned"].count(o) == 1 for w in items2 for o in w["owned"]))
        check("#432: unique_absolute resolves a relative path and drops its absolute twin",
              unique_absolute(["src/a.py", os.path.join(root, "src/a.py"), "d/"], root) == [os.path.join(root, "src/a.py"), os.path.join(root, "d") + "/"])

        # --- /fix-deferred: a Tests: path is owned, conflicts group, packages get worktrees, gates run affected-only ---
        sec_t = ("## CR-5: name the cause 5\n- Location: src/flush.py:10\n- Observed: o\n- Required: r\n"
                 "- Behaviour held fixed: same variant\n- Rule: errors carry their cause\n"
                 "- Severity: should-fix\n- Siblings: none (searched: src)\n- Tests: tests/unit/test_flush_cause.py\n\n")
        grp_doc = os.path.join(root, "grp.md")
        with open(grp_doc, "w", encoding="utf-8") as fh:
            fh.write(crs_head + sec_t + cr_section(6, "src/reload.py:5")
                     + sec_t.replace("CR-5", "CR-7").replace("src/flush.py:10", "src/reload.py:2"))  # both own the one proving test
        grp_json = os.path.join(root, ".agent-staging", "fixgrp", "wave.json")
        grp_argv = ["--kind", "implementer", "--dossier", dossier_path, "--root", root, "--host", "claude",
                    "--plugin-root", plugin_root, "--hooks", "none", "--base", "abc1234",
                    "--test-command", "pytest -q {tests}", "--crs", grp_doc, "--out", grp_json]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc_plain = main(grp_argv)
        check("without --group-conflicts a path two packages would own is still refused", rc_plain == 1)
        out_io = io.StringIO()
        with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(out_io):
            rc = main(grp_argv + ["--group-conflicts"])
        grp = json.load(open(grp_json, encoding="utf-8")) if rc == 0 else []
        grp_text = read_text(grp[0]["payloadPath"]) if grp else ""
        check("--group-conflicts makes the two packages one, and says so",
              rc == 0 and len(grp) == 1 and grp[0]["label"] == "FIX-P1" and "GROUPED: P2 into P1" in out_io.getvalue(), out_io.getvalue())
        check("the grouped package owns the proving test and both rows' paths",
              bool(grp) and os.path.join(root, "tests/unit/test_flush_cause.py") in grp[0]["owned"]
              and os.path.join(root, "src/reload.py") in grp[0]["owned"], str(grp)[:300])
        check("{tests} in --test-command becomes the package's Tests: paths",
              "pytest -q tests/unit/test_flush_cause.py" in grp_text, grp_text[-700:])
        subprocess.run(["git", "-C", root, "add", "-A"], capture_output=True)
        subprocess.run(["git", "-C", root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "wip",
                        "--allow-empty", "--no-verify"], capture_output=True)
        head = git_out(root, "rev-parse", "HEAD")[1].strip()
        if os.path.isdir(root + "-P1") and not os.listdir(root + "-P1"):
            os.rmdir(root + "-P1")
        # --- a fix wave takes package worktrees from two disjoint packages on ---
        gates_file = os.path.join(root, ".discovery", "analysis", "gates-W-014.txt")
        os.makedirs(os.path.dirname(gates_file), exist_ok=True)
        with open(gates_file, "w", encoding="utf-8") as fh:
            fh.write("lint: true\n")

        def git_run(where: str, *args: str) -> str:
            return subprocess.run(["git", "-C", where, "-c", "user.email=t@t", "-c", "user.name=t", *args],
                                  capture_output=True, text=True).stdout.strip()

        def commit(msg: str) -> str:
            git_run(root, "add", "-A", "--", "src", "lib")
            git_run(root, "commit", "-q", "-m", msg, "--allow-empty", "--no-verify")
            return git_run(root, "rev-parse", "HEAD")

        def drop_trees(codes: tuple = ("P1", "P2", "P3")) -> None:
            branch = git_run(root, "branch", "--show-current")
            for code in codes:
                git_run(root, "worktree", "remove", "--force", root + "-" + code)
                shutil.rmtree(root + "-" + code, ignore_errors=True)
                git_run(root, "worktree", "prune")
                git_run(root, "branch", "-D", "%s-%s" % (branch, code.lower()))

        three = os.path.join(root, "W-014-three.md")
        with open(three, "w", encoding="utf-8") as fh:
            fh.write(read_text(dossier_path).replace("| P2 reload guard | src/reload.py | P1 |",
                                                     "| P2 reload guard | src/reload.py | P1 |\n| P3 names | lib/names.py | — |"))
        crs3 = os.path.join(root, "three.md")
        with open(crs3, "w", encoding="utf-8") as fh:
            fh.write(crs_head + sec1 + sec2 + cr_section(5, "lib/names.py:1"))
        two = os.path.join(root, "two.md")
        with open(two, "w", encoding="utf-8") as fh:
            fh.write(crs_head + sec1 + sec2)
        one = os.path.join(root, "one.md")
        with open(one, "w", encoding="utf-8") as fh:
            fh.write(crs_head + sec1)

        def wave_of(dossier: str, crs: str, tag: str, base: str, extra: list, test_command: bool = True) -> tuple:
            out = os.path.join(root, ".agent-staging", tag, "wave.json")
            shown = io.StringIO()
            argv = ["--kind", "implementer", "--dossier", dossier, "--root", root, "--host", "claude",
                    "--plugin-root", plugin_root, "--hooks", "none", "--base", base, "--crs", crs, "--out", out,
                    "--package-worktrees"] + extra
            if test_command:
                argv += ["--test-command", "pytest -q %s/tests" % root]
            with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
                rc = main(argv)
            return rc, json.load(open(out, encoding="utf-8")) if rc == 0 else [], shown.getvalue()

        def roots(got: list) -> list:
            return [w["root"] for w in got]

        in_trees = [root + "-P1", root + "-P2", root + "-P3"]
        drop_trees()
        os.makedirs(os.path.join(root, "lib"), exist_ok=True)
        with open(os.path.join(root, "lib", "names.py"), "w", encoding="utf-8") as fh:
            fh.write("NAMES = 1\n")
        head = commit("round")
        rc, got, shown = wave_of(three, two, "two", head, [], test_command=False)
        wt_text = read_text(got[0]["payloadPath"]) if got else ""
        check("--package-worktrees: two packages each run in their own worktree, on their own branch, forked from X's head",
              rc == 0 and roots(got) == in_trees[:2] and got[0]["branch"].endswith("-p1") and "SEQUENTIAL" not in shown
              and git_run(root + "-P1", "rev-parse", "HEAD") == head and ("WORKTREE_DIR: %s-P1" % root) in wt_text
              and all(o.startswith(root + "-P1/") for o in got[0]["owned"]), shown + str(got)[:300])
        check("a fix payload's TEST_COMMAND runs the gates affected since the base, in the package's worktree",
              ("gates-W-014.txt --root %s-P1 --round --round-kinds compile,lint --affected-since %s" % (root, head)) in wt_text, wt_text[-900:])
        check("a fix payload's SELF_CHECK measures the package's worktree from the base of the round",
              ("fact_gate.py --self --root %s-P1 --base %s\n" % (root, head)) in wt_text, wt_text[-900:])
        check("a fix payload in the base worktree names the base too",
              "fact_gate.py --self --root %s --base abc1234\n" % root in t1, t1[-900:])
        rc, got, shown = wave_of(three, one, "one", head, [])
        check("one fix package works in X, with nothing to say about it",
              rc == 0 and roots(got) == [root] and "SEQUENTIAL" not in shown, shown)
        rc, got, shown = wave_of(three, crs3, "three", head, [])
        check("three disjoint fix packages get one worktree each", rc == 0 and roots(got) == in_trees, shown)
        check("a --test-command that names X runs in the package's worktree",
              bool(got) and ("%s-P2/tests" % root) in read_text(got[1]["payloadPath"]), shown)
        newer = commit("next round")
        rc, got, shown = wave_of(three, crs3, "again", head, [])
        check("a worktree left by an earlier wave is fast-forwarded to X's head, not to an older --base",
              rc == 0 and roots(got) == in_trees and git_run(root + "-P1", "rev-parse", "HEAD") == newer, shown)
        again_text = read_text(got[0]["payloadPath"]) if got else ""
        check("a fix payload's gates start at the package worktree's head, not at an older --base",
              ("--affected-since %s" % newer) in again_text and ("--affected-since %s" % head) not in again_text, again_text[-900:])
        env_sh = os.path.join(root, ".agent-staging", "toolchain-env.sh")
        with open(env_sh, "w", encoding="utf-8") as fh:
            fh.write("true\n")
        rc, got, shown = wave_of(three, crs3, "toolchain", newer, ["--path-prepend", "$HOME/.cargo/bin", "--env-script", env_sh],
                                 test_command=False)
        tc_text = read_text(got[0]["payloadPath"]) if got else ""
        check("a fix payload's gates get the run's --path-prepend and --env-script",
              rc == 0 and tc_text.count("--path-prepend '$HOME/.cargo/bin' --env-script %s --affected-since" % env_sh) == 2, tc_text[-1200:])
        with open(os.path.join(root + "-P1", "half.py"), "w", encoding="utf-8") as fh:
            fh.write("half = 1\n")
        rc, got, shown = wave_of(three, crs3, "dirty", newer, [])
        check("a left worktree with uncommitted work is not reused",
              rc == 0 and roots(got) == [root] + in_trees[1:] and "SEQUENTIAL: P1" in shown and "half.py" in shown, shown)
        os.remove(os.path.join(root + "-P1", "half.py"))
        shutil.rmtree(root + "-P2")
        rc, got, shown = wave_of(three, crs3, "gone", newer, [])
        check("a registration whose directory is gone is replaced by a worktree at X's head",
              rc == 0 and roots(got) == in_trees and git_run(root + "-P2", "rev-parse", "HEAD") == newer, shown)
        git_run(root + "-P2", "checkout", "-q", "-b", "elsewhere")
        rc, got, shown = wave_of(three, crs3, "branch", newer, [])
        check("a left worktree on another branch is not used",
              rc == 0 and roots(got) == [in_trees[0], root, in_trees[2]] and "SEQUENTIAL: P2" in shown, shown)
        drop_trees()
        branch = git_run(root, "branch", "--show-current")
        wave_of(three, crs3, "seed", newer, [])
        git_run(root + "-P3", "commit", "-q", "--allow-empty", "-m", "left behind", "--no-verify")
        newest = commit("moved on")
        rc, got, shown = wave_of(three, crs3, "diverged", newest, [])
        check("a diverged left worktree is not used",
              rc == 0 and roots(got) == in_trees[:2] + [root] and "cannot fast-forward" in shown, shown)
        drop_trees()
        git_run(root, "branch", branch + "-p3", head)
        git_run(root, "checkout", "-q", "-b", "side", head)
        git_run(root, "commit", "-q", "--allow-empty", "-m", "side", "--no-verify")
        git_run(root, "branch", "-f", branch + "-p3", "side")
        git_run(root, "checkout", "-q", branch)
        rc, got, shown = wave_of(three, crs3, "stalebranch", newest, [])
        check("a diverged package branch with no worktree leaves none registered",
              rc == 0 and roots(got) == in_trees[:2] + [root] and not os.path.exists(root + "-P3"), shown)
        drop_trees()
        os.makedirs(os.path.join(root + "-P3", "taken"))
        rc, got, shown = wave_of(three, crs3, "fail", newest, [])
        check("a package whose worktree is not created runs in X, and the wave says so",
              rc == 0 and roots(got) == in_trees[:2] + [root] and "SEQUENTIAL: P3" in shown, shown)
        drop_trees()
        with open(os.path.join(root, "src", "reload.py"), "a", encoding="utf-8") as fh:
            fh.write("# pending\n")
        rc, got, shown = wave_of(three, crs3, "tracked", newest, [])
        check("uncommitted tracked work in X keeps the wave in X",
              rc == 0 and roots(got) == [root] * 3 and "has uncommitted work (src/reload.py)" in shown, shown)
        git_run(root, "checkout", "-q", "--", "src/reload.py")
        with open(os.path.join(root, "lib", "names.py.new"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        rc, got, shown = wave_of(three, crs3, "elsewhere", newest, [])
        check("an untracked file no package owns does not keep the wave in X", rc == 0 and roots(got) == in_trees, shown)
        drop_trees()
        os.remove(os.path.join(root, "lib", "names.py.new"))
        git_run(root, "rm", "-q", "--cached", "lib/names.py")
        git_run(root, "commit", "-q", "-m", "drop", "--no-verify")
        rc, got, shown = wave_of(three, crs3, "owned", git_run(root, "rev-parse", "HEAD"), [])
        check("an untracked file a package owns keeps the wave in X",
              rc == 0 and roots(got) == [root] * 3 and "has uncommitted work (lib/names.py)" in shown, shown)
        commit("names back")
        overlap = os.path.join(root, "W-014-overlap.md")
        with open(overlap, "w", encoding="utf-8") as fh:
            fh.write(read_text(three).replace("| P3 names | lib/names.py |", "| P3 names | lib/names.py, src/reload.py |"))
        crs_o = os.path.join(root, "overlap.md")
        with open(crs_o, "w", encoding="utf-8") as fh:
            fh.write(crs_head + sec1 + sec2 + cr_section(5, "lib/names.py:1"))
        rc, got, shown = wave_of(overlap, crs_o, "overlap", head, ["--assign", "CR-2=P2"])
        check("rows that share a path keep the whole wave in X",
              rc == 0 and roots(got) == [root] * 3 and "P2 and P3 both own" in shown, shown)
        drop_trees()
        os.makedirs(root + "-P1", exist_ok=True)

        # --- #419: a TEST_PATHS directory entry keeps its trailing slash ---
        dir_field = Field("TEST_PATHS", "tests/fakes/x/a/,tests/unit/test_a.py", block=False)
        absolutise_list_field(dir_field, root)
        check("#419: a TEST_PATHS directory entry keeps its trailing slash",
              dir_field.value == os.path.join(root, "tests/fakes/x/a") + "/," + os.path.join(root, "tests/unit/test_a.py"), dir_field.value)
        rc, ut_dir, out = run_with(dossier_path, "UTD.md", ["unit-test-author", "--host", "claude", "--contract-paths", "src/flush.py",
                                                            "--set", "TEST_PATHS=tests/fakes/x/a/"])
        check("#419: the composed payload carries the directory entry with its slash",
              rc == 0 and ("TEST_PATHS: " + os.path.join(root, "tests/fakes/x/a") + "/\n") in read_text(ut_dir), out)

        # --- #418: a test author's own TEST_PATHS are never sealed ---
        sealed_dir = os.path.join(root, ".agent-staging")
        write_sealed_paths(sealed_dir, read_text(dossier_path), ["src/flush.py"],
                           own_test_paths(os.path.join(root, "src/flush.py") + ",lib/names.py,lib/fakes/", root))
        sealed_now = read_text(os.path.join(sealed_dir, "sealed-paths.txt")).splitlines()
        check("#418: an own TEST_PATHS file is left out of sealed-paths.txt, other packages' paths stay",
              "src/flush.py" not in sealed_now and "lib/names.py" not in sealed_now and "src/reload.py" in sealed_now, str(sealed_now))
        check("#418: a directory entry unseals everything under it",
              is_own_path("lib/fakes/a.py", ["lib/fakes/"]) and not is_own_path("lib/fakes2/a.py", ["lib/fakes/"]))

        # --- #431: no Jira key -> the subject rule, no key, no dossier ID ---
        nojira = os.path.join(root, "W-014-nojira.md")
        with open(nojira, "w", encoding="utf-8") as fh:
            fh.write(read_text(dossier_path).replace("jira: PROJ-142", "jira: null"))
        rc, nj_path, out = run_with(nojira, "NJ.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                      "--test-command", "pytest -q", "--package", "P1", "--contract-paths", "src/flush.py"])
        nj_text = read_text(nj_path) if rc == 0 else ""
        check("#431: a dossier with no ticket key gets TICKET_KEY none and a COMMIT_SUBJECT rule",
              "TICKET_KEY: none\n" in nj_text and "COMMIT_SUBJECT:" in nj_text and "feat: <what>" in nj_text, out)
        rc, jk_path, out = run_with(dossier_path, "JK.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                            "--test-command", "pytest -q", "--package", "P1", "--contract-paths", "src/flush.py"])
        check("#431: a dossier with a ticket key carries no COMMIT_SUBJECT", rc == 0 and "COMMIT_SUBJECT" not in read_text(jk_path), out)

        # --- the ticket: field (Linear or Jira) wins over the old jira: field; the old --set name still works ---
        tk = os.path.join(root, "W-014-ticket.md")
        with open(tk, "w", encoding="utf-8") as fh:
            fh.write(read_text(dossier_path).replace("jira: PROJ-142", "ticket: ENG-77"))
        rc, tk_path, out = run_with(tk, "TK.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                 "--test-command", "pytest -q", "--package", "P1", "--contract-paths", "src/flush.py"])
        tk_text = read_text(tk_path) if rc == 0 else ""
        check("ticket: ENG-77 reaches TICKET_KEY", "TICKET_KEY: ENG-77\n" in tk_text and "JIRA_KEY" not in tk_text, out)
        rc, sj_path, out = run_with(dossier_path, "SJ.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                            "--test-command", "pytest -q", "--package", "P1",
                                                            "--contract-paths", "src/flush.py", "--set", "JIRA_KEY=OLD-9"])
        sj_text = read_text(sj_path) if rc == 0 else ""
        check("--set JIRA_KEY= (the old name) sets TICKET_KEY, never both",
              "TICKET_KEY: OLD-9\n" in sj_text and "JIRA_KEY" not in sj_text, out)
        # --- commits.subject: conventional -> COMMIT_SUBJECT on every implementer payload, key or none ---
        prof = os.path.join(root, "conventional-profile.json")
        with open(prof, "w", encoding="utf-8") as fh:
            json.dump({"commits": {"subject": "conventional"}}, fh)
        old_prof = os.environ.get("ASD_PROFILE")
        os.environ["ASD_PROFILE"] = prof
        try:
            rc, cv_path, out = run_with(tk, "CV.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                     "--test-command", "pytest -q", "--package", "P1", "--contract-paths", "src/flush.py"])
        finally:
            if old_prof is None:
                os.environ.pop("ASD_PROFILE", None)
            else:
                os.environ["ASD_PROFILE"] = old_prof
        cv_text = read_text(cv_path) if rc == 0 else ""
        check("commits.subject conventional: a keyed dossier still gets the type(scope) COMMIT_SUBJECT",
              "TICKET_KEY: ENG-77\n" in cv_text and "type(scope): summary" in cv_text, out)

        # --- #458: the run's --path-prepend / --env-script reach the commit step as COMMIT_ENV ---
        rc, ce_path, out = run_with(dossier_path, "CE.md", ["implementer", "--host", "claude", "--hooks", "the hook runs cargo fmt",
                                                            "--test-command", "pytest -q", "--package", "P1", "--contract-paths", "src/flush.py",
                                                            "--path-prepend", "$HOME/.cargo/bin", "--env-script", "/w/env.sh"])
        ce_text = read_text(ce_path) if rc == 0 else ""
        check("#458: COMMIT_ENV carries the PATH export and the env script",
              'COMMIT_ENV: |\n  export PATH="$HOME/.cargo/bin:$PATH"\n  . "/w/env.sh"\n' in ce_text, ce_text[-500:])
        rc, ne_path, out = run_with(dossier_path, "NE.md", ["implementer", "--host", "claude", "--hooks", "none",
                                                            "--test-command", "pytest -q", "--package", "P1", "--contract-paths", "src/flush.py"])
        check("#458: no --path-prepend, no COMMIT_ENV", rc == 0 and "COMMIT_ENV" not in read_text(ne_path), out)

        # --- #460, #465: --seal ends a hand-written payload with its sentinel; a stale one is replaced ---
        hand = os.path.join(root, ".agent-staging", "DD-hand.md")
        with open(hand, "w", encoding="utf-8") as fh:
            fh.write("MODE: adr\nTARGET_PATHS: /x\n")
        rc = main(["--seal", hand])
        sealed_text = read_text(hand)
        check("#460: --seal appends one PAYLOAD-END: <stem> <hash> last line",
              rc == 0 and re.fullmatch(r"PAYLOAD-END: DD-hand [0-9a-f]{8}", sealed_text.rstrip().split("\n")[-1]) is not None
              and sealed_text.count("PAYLOAD-END") == 1, sealed_text)
        with open(hand, "a", encoding="utf-8") as fh:
            fh.write("\n")
        first = sealed_text.rstrip().split("\n")[-1]
        with open(hand, "w", encoding="utf-8") as fh:
            fh.write(sealed_text.replace("MODE: adr", "MODE: pr"))
        main(["--seal", hand])
        resealed = read_text(hand)
        check("#460: --seal on an edited payload replaces the stale sentinel", resealed.count("PAYLOAD-END") == 1
              and resealed.rstrip().split("\n")[-1] != first and "MODE: pr" in resealed, resealed)
        rc2, out2 = _run([sys.executable, os.path.join(SCRIPTS_DIR, "check_payload.py"), hand, "--kind", "document-drafter"])
        check("#460: check_payload accepts the sealed payload's sentinel", "PAYLOAD-END" not in out2, out2)

    selftest_blind_inputs(failures)
    selftest_standards(failures)
    selftest_call_help(failures)
    pw.lint_row = real_lint
    selftest_wave(failures)

    for item in failures:
        print("SELFTEST FAIL  %s" % item)
    print("selftest: %d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
