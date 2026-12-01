#!/usr/bin/env python3
"""Check the flow documents' cross-references against the files they name.

Two inconsistencies lived in this repository for months because nothing
mechanical read the documents the way an agent does: `/plan` cited
`formats.md §4` for a section that did not exist, and four documents named a
command (`/open-work`) that no file provided. Both were dangling references
— the cheapest class of defect to catch and the most expensive to leave,
because an agent that follows a pointer into nothing improvises.

Four kinds of reference, each resolved against the repository:

1. Section references — `formats/dossier.md §1`, `payloads/reviewer.md §
   "SCOPE"`. The file token is resolved relative to `references/` and may
   include a subdirectory (`formats/dossier.md`, `payloads/reviewer.md`) or
   name a top-level file bare (`time-logging.md`); a `${PLUGIN_ROOT}/
   references/` or `references/` prefix baked into the same backtick token
   is stripped first. No file named (default: references/formats/README.md)
   falls back to the bare-name lookup too. The resolved file must carry a
   heading that starts with the given number, or whose title starts with the
   quoted text (case-insensitive, whitespace-normalised, backticks ignored).
   DEFECT when the file cannot be resolved under `references/`, or when it
   has no such heading.
2. Command mentions — a backticked `/plan`, `/work-on W-014`, `/deferred`.
   The command must exist as commands/<name>.md or primary-agents/<name>.md.
   DEFECT when it does not.
3. Plugin paths — `${PLUGIN_ROOT}/…`, and bare `scripts/…`, `references/…`,
   `sub-agents/…`, `primary-agents/…`, `commands/…`, `skills/…`. A
   `${PLUGIN_ROOT}` path that does not exist is a DEFECT; a bare path that
   does not exist is a WARNING, because a target repository's own
   `scripts/…` may be meant.
4. Phase references — `/plan Phase 3`, `work-on.md Phase 6` (DEFECT when the
   owner has no such heading), and a bare `Phase 8b` inside a file that has
   phase headings of its own (WARNING when that file lacks it: name the
   owner).

5. Script commands — `python3 scripts/X.py --flag …`, `python3
   ${PLUGIN_ROOT}/scripts/X.py …` (also `${CLAUDE_PLUGIN_ROOT}` and `<S>/X.py`).
   The script must exist, and every `--flag` on the same line (up to the
   closing backtick of an inline span, or a `|`, `;`, `&&` or `#`) must appear
   as a string literal in that script (or in `driver_common.py` for a driver).
   DEFECT when the script is missing or a flag is not one of its own: the
   agent that copies the command gets an argparse error and a wasted turn.

Prose only for 1, 2 and 4 — a code fence quotes text. Paths (3) are checked
inside fences too, because that is where the commands live. Generated files
under claude/ are not read: they mirror their sources.

Usage:
    check_docs.py              check every flow document
    check_docs.py --selftest   check the checker

Exit codes: 0 clean, 1 at least one DEFECT, 2 unusable input.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DOC_GLOBS = (
    "README.md",
    "references/**/*.md",
    "commands/*.md",
    "primary-agents/*.md",
    "sub-agents/*.md",
    "skills/**/*.md",
)
DEFAULT_SECTION_FILE = "formats/README.md"
SCRIPT_CMD_RE = re.compile(
    r"(?:\$\{(?:CLAUDE_)?PLUGIN_ROOT\}/|(?<![\w/.-])|<S>/)(?:scripts/)?(?P<script>[a-z][a-z0-9_]*\.py)(?P<rest>[^`\n]*)"
)
FLAG_RE = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]*)")
FLAG_LITERAL_RE = re.compile(r"""["'](--[a-z][a-z0-9-]*)""")
# A script that hands part of its command line to another one: that one's flags count too.
DELEGATES = {"vr_map.py": ("vr_refresh.py",)}
WORD_LITERAL_RE = re.compile(r"""["']([a-z][a-z0-9-]*)["']""")
PATH_ROOTS = ("scripts", "references", "sub-agents", "primary-agents", "commands", "skills")
# A backticked `/name` that is a filesystem root, not a command.
NOT_A_COMMAND = {
    "tmp", "dev", "usr", "bin", "etc", "var", "opt", "home", "root", "abs",
    "path", "private", "users",
}

SECTION_RE = re.compile(r'§\s*(?:(?P<num>\d+)|"(?P<title>[^"]+)")')
MD_TOKEN_RE = re.compile(r"`[^`]*?([\w./-]+\.md)`")
COMMAND_RE = re.compile(r"(?<![`\w])`(/[a-z][a-z0-9-]*)((?:\s[^`]*)?)`")
PATH_RE = re.compile(
    r"(?:(?P<root>\$\{PLUGIN_ROOT\}/)|(?<![\w/.-]))"
    r"(?P<path>(?:" + "|".join(PATH_ROOTS) + r")/[\w./*<>-]+)"
)
OWNED_PHASE_RE = re.compile(
    r"(?:`?(?P<cmd>/(?:plan|work-on))`?|`?(?P<file>[\w-]+\.md)`?)\s+Phase\s+(?P<num>\d+[a-z]?)\b"
)
BARE_PHASE_RE = re.compile(r"\bPhase\s+(?P<num>\d+[a-z]?)\b")
PHASE_HEADING_RE = re.compile(r"^(?:Phase\s+)?(?P<num>\d+[a-z]?)\b")


class Report:
    def __init__(self) -> None:
        self.defects: list[str] = []
        self.warnings: list[str] = []

    def defect(self, where: str, msg: str) -> None:
        self.defects.append(f"DEFECT  {where}: {msg}")

    def warn(self, where: str, msg: str) -> None:
        self.warnings.append(f"WARNING {where}: {msg}")


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------


def docs(repo: Path) -> list[Path]:
    out: list[Path] = []
    for pattern in DOC_GLOBS:
        out.extend(sorted(p for p in repo.glob(pattern) if p.is_file()))
    return out


def lines_with_fence(text: str) -> list[tuple[int, str, bool]]:
    """(1-based line number, line, inside a code fence) for every line."""
    out: list[tuple[int, str, bool]] = []
    fence = False
    for number, line in enumerate(text.split("\n"), 1):
        if line.strip().startswith("```"):
            fence = not fence
            out.append((number, line, True))
            continue
        out.append((number, line, fence))
    return out


def paragraphs(text: str) -> list[tuple[int, str]]:
    """Prose paragraphs joined onto one line, with their first line number."""
    out: list[tuple[int, str]] = []
    start = 0
    buf: list[str] = []
    for number, line, fenced in lines_with_fence(text):
        if fenced or not line.strip():
            if buf:
                out.append((start, " ".join(buf)))
                buf = []
            continue
        if not buf:
            start = number
        buf.append(line.strip())
    if buf:
        out.append((start, " ".join(buf)))
    return out


def headings(path: Path) -> list[str]:
    """Heading texts outside code fences, with the `#` marks stripped."""
    out: list[str] = []
    for _, line, fenced in lines_with_fence(path.read_text(encoding="utf-8")):
        if not fenced and line.startswith("#"):
            out.append(line.lstrip("#").strip())
    return out


def normalise(text: str) -> str:
    text = re.sub(r"^\d+\.\s*", "", text.strip())
    text = text.replace("`", "")
    return " ".join(text.split()).lower()


def command_names(repo: Path) -> set[str]:
    names: set[str] = set()
    for folder in ("commands", "primary-agents"):
        names.update(p.stem for p in (repo / folder).glob("*.md"))
    return names


def known_doc(repo: Path, name: str) -> Path | None:
    for candidate in docs(repo):
        if candidate.name == name:
            return candidate
    return None


def resolve_section_doc(repo: Path, token: str) -> Path | None:
    """A section reference's file token, resolved relative to `references/`.
    The token may carry a subdirectory (`formats/dossier.md`,
    `payloads/reviewer.md`) or name a top-level file bare
    (`time-logging.md`); a `${PLUGIN_ROOT}/references/` or `references/`
    prefix baked into the same backtick token is stripped first. A bare
    name with no subdirectory falls back to a search under `references/`,
    and only a single match resolves — an ambiguous bare name (the same
    file name in two subdirectories) is refused, not guessed."""
    rel = token.rsplit("references/", 1)[-1].lstrip("/")
    candidate = repo / "references" / rel
    if candidate.is_file():
        return candidate
    if "/" not in rel:
        matches = sorted(repo.glob(f"references/**/{rel}"))
        if len(matches) == 1:
            return matches[0]
    return None


# --------------------------------------------------------------------------
# the four checks
# --------------------------------------------------------------------------


def heading_matches(heads: list[str], num: str | None, title: str | None) -> bool:
    for head in heads:
        if num is not None and re.match(rf"^{re.escape(num)}\.", head.strip()):
            return True
        if title is not None and normalise(head).startswith(normalise(title)):
            return True
    return False


def check_sections(rel: str, text: str, repo: Path, rep: Report) -> None:
    for number, para in paragraphs(text):
        for match in SECTION_RE.finditer(para):
            named = MD_TOKEN_RE.findall(para[: match.start()])
            file_name = named[-1] if named else DEFAULT_SECTION_FILE
            target = resolve_section_doc(repo, file_name)
            where = f"{rel}:{number}"
            if target is None:
                rep.defect(
                    where,
                    f"section reference names '{file_name}', which does not resolve "
                    "under references/",
                )
                continue
            num, title = match.group("num"), match.group("title")
            if not heading_matches(headings(target), num, title):
                shown = f"§{num}" if num else f'§ "{title}"'
                rep.defect(
                    where,
                    f"{shown} has no heading in {target.relative_to(repo).as_posix()}",
                )


def check_commands(rel: str, text: str, repo: Path, rep: Report) -> None:
    names = command_names(repo)
    for number, para in paragraphs(text):
        for match in COMMAND_RE.finditer(para):
            name, rest = match.group(1)[1:], match.group(2)
            if "/" in rest or name in NOT_A_COMMAND:
                continue
            if name not in names:
                rep.defect(
                    f"{rel}:{number}",
                    f"`/{name}` is not a command; the commands are "
                    + ", ".join(f"/{n}" for n in sorted(names)),
                )


def check_paths(rel: str, text: str, repo: Path, rep: Report) -> None:
    for number, line, _ in lines_with_fence(text):
        for match in PATH_RE.finditer(line):
            path = match.group("path").rstrip(".,;:)")
            if any(ch in path for ch in "<>*"):
                continue  # a placeholder or a glob, not a file
            target = repo / path
            exists = target.is_dir() if path.endswith("/") else target.exists()
            if exists:
                continue
            where = f"{rel}:{number}"
            if match.group("root"):
                rep.defect(where, f"${{PLUGIN_ROOT}}/{path} does not exist")
            else:
                rep.warn(where, f"{path} does not exist in this plugin (a target repository's own file?)")


def script_flags(repo: Path, script: str, cache: dict[str, set[str] | None]) -> set[str] | None:
    """Every `--flag` literal the script (and driver_common.py, for a driver) spells; None when it does not exist."""
    if script in cache:
        return cache[script]
    path = repo / "scripts" / script
    flags: set[str] | None = None
    if path.is_file():
        src = path.read_text(encoding="utf-8")
        flags = set(FLAG_LITERAL_RE.findall(src)) | {"--help"}
        if re.search(r"""["']--["']\s*\+""", src):  # flags built as "--" + name in a loop: any word literal may be one
            flags |= {"--" + w for w in WORD_LITERAL_RE.findall(src)}
        for other in DELEGATES.get(script, ()):
            flags |= script_flags(repo, other, cache) or set()
        if "driver_common" in src and (repo / "scripts" / "driver_common.py").is_file():
            flags |= set(FLAG_LITERAL_RE.findall((repo / "scripts" / "driver_common.py").read_text(encoding="utf-8")))
    cache[script] = flags
    return flags


def check_script_commands(rel: str, text: str, repo: Path, rep: Report) -> None:
    cache: dict[str, set[str] | None] = {}
    for number, line, fenced in lines_with_fence(text):
        for match in SCRIPT_CMD_RE.finditer(line):
            before = line[: match.start()]
            full = match.group(0)
            # Only a command: `python3 …/X.py`, `<S>/X.py`, `scripts/X.py` or a ${PLUGIN_ROOT} path, not a bare file mention.
            is_cmd = (before.rstrip(' "').endswith("python3") or full.startswith(("${", "<S>/", "scripts/"))
                      or line.lstrip().startswith(f"{match.group('script')} "))
            if not is_cmd:
                continue
            script = match.group("script")
            flags = script_flags(repo, script, cache)
            where = f"{rel}:{number}"
            if flags is None:
                if full.startswith(("${", "scripts/")) or before.rstrip(' "').endswith("python3"):
                    # a target repository's own scripts/X.py is meant when no ${PLUGIN_ROOT} names it
                    if full.startswith(("${CLAUDE_", "<S>/")):  # ${PLUGIN_ROOT} paths are check_paths' job
                        rep.defect(where, f"scripts/{script} does not exist")
                continue
            rest = match.group("rest")
            if not fenced:
                rest = rest.split("`")[0]
            rest = re.split(r"\s#\s|\||;|&&", rest)[0]
            for flag in FLAG_RE.findall(rest):
                if flag not in flags:
                    rep.defect(where, f"{script} does not accept {flag}")


def phase_headings(path: Path) -> list[str]:
    """Phase numbers a file's headings carry: `## Phase 4 — …` and, in a
    file that has such headings, the lettered sub-steps `### 8a — …`. A
    numbered section (`# 4. ID minting`) is not a phase."""
    heads = headings(path)
    if not any(head.startswith("Phase ") for head in heads):
        return []
    out: list[str] = []
    for head in heads:
        match = PHASE_HEADING_RE.match(head)
        if match and (head.startswith("Phase ") or re.match(r"^\d+[a-z]\b", head)):
            out.append(match.group("num"))
    return out


# A command whose phases live one file per phase: a phase file names the other
# phases of its command bare, so its bare references resolve against the owner.
PHASE_FILE_OWNERS = {
    "references/work-on/": "primary-agents/work-on.md",
    "references/plan/": "primary-agents/plan.md",
}


def check_phases(rel: str, text: str, repo: Path, rep: Report) -> None:
    own = phase_headings(repo / rel) if (repo / rel).exists() else []
    for prefix, owner in PHASE_FILE_OWNERS.items():
        if rel.startswith(prefix) and (repo / owner).exists():
            own = own + phase_headings(repo / owner)
    for number, para in paragraphs(text):
        owned_spans: list[tuple[int, int]] = []
        for match in OWNED_PHASE_RE.finditer(para):
            owned_spans.append(match.span())
            cmd, file_name, num = match.group("cmd"), match.group("file"), match.group("num")
            target = (
                repo / "primary-agents" / f"{cmd[1:]}.md" if cmd else known_doc(repo, file_name or "")
            )
            where = f"{rel}:{number}"
            if target is None or not target.exists():
                rep.defect(where, f"Phase {num} of '{cmd or file_name}', which is not a flow document")
                continue
            if num not in phase_headings(target):
                rep.defect(
                    where,
                    f"Phase {num} has no heading in {target.relative_to(repo).as_posix()}",
                )
        if not own:
            continue
        for match in BARE_PHASE_RE.finditer(para):
            if any(a <= match.start() < b for a, b in owned_spans):
                continue
            num = match.group("num")
            if num not in own:
                rep.warn(
                    f"{rel}:{number}",
                    f"bare 'Phase {num}' has no heading in this file; name the owner",
                )


PHASE_DOC_RE = re.compile(r"^references/(plan|work-on)/phase-\d+\.md$")
READS_RE = re.compile(r"^<!--\s*Reads:\s*(.*?)\s*-->\s*$")
DOSSIER_SECTIONS = ("Problem", "Approach", "Decisions", "Contract", "Work packages", "Acceptance criteria", "Build log")


def check_reads(rel: str, text: str, rep: Report) -> None:
    """A phase doc names the dossier sections its phase reads, `<!-- Reads: A, B -->` (or `none`) in its head: the
    runner's resume pack (`resume_pack.py`) gives a fresh session exactly those, so a missing line or a name that is
    not one of the dossier's fixed headings is a defect."""
    if not PHASE_DOC_RE.match(rel):
        return
    for line in text.split("\n")[:12]:
        m = READS_RE.match(line.strip())
        if not m:
            continue
        names = [x.strip() for x in m.group(1).split(",") if x.strip()]
        if not names:
            rep.defect(rel, "the Reads line is empty; write `none` for a phase that reads no dossier section")
        for name in names if [n.lower() for n in names] != ["none"] else []:
            if name not in DOSSIER_SECTIONS:
                rep.defect(rel, f"Reads names '{name}', which is not a dossier section ({', '.join(DOSSIER_SECTIONS)})")
        return
    rep.defect(rel, "no `<!-- Reads: ... -->` line in the first 12 lines (the dossier sections the phase reads, or `none`)")


def check_manifest(repo: Path, rep: Report) -> None:
    """The manifest registers the hand-edited cards, so it must match them.

    Claude Code rejects a directory under `agents` (explicit files only), so the
    list is maintained by hand: one entry per `sub-agents/*.md`, no entry without
    a file. No `version` (Claude Code then versions by commit SHA). Every card
    has the keys Claude Code reads; a command card carries a description.
    """
    manifest = repo / ".claude-plugin" / "plugin.json"
    if not manifest.exists():
        return
    where = ".claude-plugin/plugin.json"
    try:
        data = json.loads(manifest.read_text())
    except ValueError as exc:
        rep.defect(where, f"not valid JSON: {exc}")
        return
    if "version" in data:
        rep.defect(where, "sets `version`: leave it out, Claude Code versions by commit SHA")
    listed = {a.removeprefix("./") for a in data.get("agents", [])}
    on_disk = {p.relative_to(repo).as_posix() for p in (repo / "sub-agents").glob("*.md")}
    for missing in sorted(on_disk - listed):
        rep.defect(where, f"`agents` does not list {missing}")
    for stale in sorted(listed - on_disk):
        rep.defect(where, f"`agents` lists {stale}, which does not exist")
    for entry in data.get("commands", []):
        if not (repo / entry).is_dir():
            rep.defect(where, f"`commands` entry {entry} is not a directory")
    for rel in sorted(on_disk):
        head = (repo / rel).read_text().split("\n---\n", 1)[0]
        for key in ("name", "description", "tools", "model", "permission"):
            if not re.search(rf"^{key}:", head, re.MULTILINE):
                rep.defect(rel, f"front matter has no `{key}:`")
        if re.search(r"^name:\s*(\S+)", head, re.MULTILINE) and (
            re.search(r"^name:\s*(\S+)", head, re.MULTILINE).group(1) != Path(rel).stem
        ):
            rep.defect(rel, "`name:` is not the file's name")
    for entry in data.get("commands", []):
        for card in sorted((repo / entry).glob("*.md")):
            head = card.read_text().split("\n---\n", 1)[0]
            if not re.search(r"^description:", head, re.MULTILINE):
                rep.defect(card.relative_to(repo).as_posix(), "front matter has no `description:`")


def check_repo(repo: Path) -> Report:
    rep = Report()
    check_manifest(repo, rep)
    for path in docs(repo):
        rel = path.relative_to(repo).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            rep.defect(rel, f"cannot read: {exc}")
            continue
        check_sections(rel, text, repo, rep)
        check_commands(rel, text, repo, rep)
        check_paths(rel, text, repo, rep)
        check_script_commands(rel, text, repo, rep)
        check_phases(rel, text, repo, rep)
        check_reads(rel, text, rep)
    return rep


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

_FORMATS_README = """# Formats

## Two modes for `.discovery/`

Text.
"""

_FORMATS_DOSSIER = """# 1. The dossier

## Front matter

#### The observability checklist
"""

_FORMATS_IDS = """# 4. ID minting
"""

_PLAN = """---
description: plan
---

# /plan — a description in

## Phase 0 — Mode

## Phase 1 — Intake

## Phase 7 — Write `ready`
"""

_GOOD = """Read `formats/evidence-and-ids.md` §4 and
`${PLUGIN_ROOT}/references/formats/dossier.md` § "The observability
checklist". Then `/plan W-014` runs `/plan` Phase 1 and hands off to
`/work-on W-014`; `formats/README.md` § "Two modes" says why.
Run `python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --root .` and read
`/abs/path/repo` and `/tmp`. A bare Phase 7 is fine here.

A paragraph with no file named at all — a bare § "Two modes" — falls back
to the default file.

```bash
python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --all
```
"""

_BAD = """See `formats/dossier.md` §5 and `formats/dossier.md` § "ASD-STE200".
Then `/open-work` reports, and `/plan` Phase 9 never runs. Read
`${PLUGIN_ROOT}/scripts/nope.py` and `scripts/maybe.py`; `plan.md Phase 3`
is not a heading either. A bare Phase 12 has no heading. See
`payloads/README.md` §9 for a file that does not resolve under references/.
"""


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool) -> None:
        if not cond:
            failures.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        for folder in ("references", "references/formats", "commands", "primary-agents", "scripts"):
            (repo / folder).mkdir()
        (repo / "references" / "formats" / "README.md").write_text(_FORMATS_README)
        (repo / "references" / "formats" / "dossier.md").write_text(_FORMATS_DOSSIER)
        (repo / "references" / "formats" / "evidence-and-ids.md").write_text(_FORMATS_IDS)
        (repo / "commands" / "deferred.md").write_text("# /deferred\n")
        (repo / "primary-agents" / "plan.md").write_text(_PLAN)
        (repo / "primary-agents" / "work-on.md").write_text("# /work-on\n\n## Phase 4 — Fan out\n")
        (repo / "scripts" / "validate_pipeline.py").write_text('"--root" "--all" "--selftest"\n')
        (repo / "README.md").write_text(_GOOD)

        rep = check_repo(repo)
        check("good doc has no defects: " + "; ".join(rep.defects), not rep.defects)
        check("good doc has no warnings: " + "; ".join(rep.warnings), not rep.warnings)

        (repo / "README.md").write_text(_BAD)
        rep = check_repo(repo)
        joined = "\n".join(rep.defects)
        check("§5 caught", "§5 has no heading" in joined)
        check("quoted title caught", '§ "ASD-STE200" has no heading' in joined)
        check("unknown command caught", "`/open-work` is not a command" in joined)
        check("owned phase caught", "Phase 9 has no heading in primary-agents/plan.md" in joined)
        check("plan.md phase caught", "Phase 3 has no heading in primary-agents/plan.md" in joined)
        check("plugin path caught", "${PLUGIN_ROOT}/scripts/nope.py does not exist" in joined)
        check("bare path is a warning", any("scripts/maybe.py" in w for w in rep.warnings))
        check("unresolved section file caught", "does not resolve under references/" in joined)
        check(f"defect count is 7, got {len(rep.defects)}", len(rep.defects) == 7)

        # A bare phase inside a file with phase headings warns; the README has none.
        (repo / "primary-agents" / "plan.md").write_text(_PLAN + "\nA bare Phase 12 here.\n")
        rep = check_repo(repo)
        check("bare phase in plan.md warns", any("Phase 12" in w for w in rep.warnings))

        # A work-on phase file resolves bare phases against work-on.md, not itself.
        (repo / "references" / "work-on").mkdir()
        (repo / "references" / "work-on" / "phase-6.md").write_text(
            "## Phase 6 — Run the tests\n\nAfter Phase 4 merged. Phase 13 does not exist.\n"
        )
        rep = check_repo(repo)
        phase_file = [w for w in rep.warnings if "references/work-on/phase-6.md" in w]
        check("phase file: owner's Phase 4 resolves", not any("Phase 4" in w for w in phase_file))
        check("phase file: missing phase still warns", any("Phase 13" in w for w in phase_file))
        check("phase file: no Reads line is a defect", any("phase-6.md" in d and "Reads" in d for d in rep.defects))
        wo = repo / "references" / "work-on"
        (wo / "phase-6.md").write_text("<!-- /work-on, Phase 6. -->\n<!-- Reads: Contract, Build log -->\n\n## Phase 6 — Run the tests\n")
        (wo / "phase-7.md").write_text("<!-- Reads: Contract, Buildlog -->\n\n## Phase 7 — Review\n")
        (wo / "phase-0.md").write_text("<!-- Reads: none -->\n\n## Phase 0 — Select\n")
        (wo / "phase-6-conditional.md").write_text("# /work-on Phase 6 — triggered parts\n")
        reads = [d for d in check_repo(repo).defects if "Reads" in d]
        check(f"Reads: a valid line and `none` pass, an unknown section is caught, a triggered-parts file needs none: {reads}",
              len(reads) == 1 and "phase-7.md" in reads[0] and "'Buildlog'" in reads[0])
        for name in ("phase-7.md", "phase-0.md", "phase-6-conditional.md"):
            (wo / name).unlink()

        # The manifest registers the hand-edited cards.
        (repo / "sub-agents").mkdir()
        (repo / ".claude-plugin").mkdir()
        card = "---\nname: a\ndescription: d\ntools: Read\nmodel: haiku\npermission:\n  bash: deny\n---\nbody\n"
        (repo / "sub-agents" / "a.md").write_text(card)
        (repo / ".claude-plugin" / "plugin.json").write_text(
            '{"commands": ["./commands/", "./primary-agents/"], "agents": ["./sub-agents/a.md"]}'
        )
        check("manifest: a matching list is clean", not any("plugin.json" in d or "sub-agents" in d for d in check_repo(repo).defects))
        (repo / "sub-agents" / "b.md").write_text(card.replace("name: a", "name: b"))
        check("manifest: an unlisted card is caught", any("does not list sub-agents/b.md" in d for d in check_repo(repo).defects))
        (repo / "sub-agents" / "b.md").write_text(card.replace("name: a", "name: z").replace("tools: Read\n", ""))
        flagged = "\n".join(check_repo(repo).defects)
        check("manifest: a card without tools and with a foreign name is caught", "no `tools:`" in flagged and "not the file's name" in flagged)
        (repo / "sub-agents" / "b.md").unlink()
        (repo / ".claude-plugin" / "plugin.json").write_text('{"version": "1", "agents": ["./sub-agents/a.md", "./sub-agents/gone.md"]}')
        flagged = "\n".join(check_repo(repo).defects)
        check("manifest: a version and a stale entry are caught", "sets `version`" in flagged and "gone.md, which does not exist" in flagged)
        (repo / ".claude-plugin" / "plugin.json").unlink()
        (repo / "sub-agents" / "a.md").unlink()

        # Script commands: the script must exist and accept every flag the line shows.
        (repo / "scripts" / "foo.py").write_text('ap.add_argument("--known")\nap.add_argument("--build-log")\n')
        (repo / "README.md").write_text(
            "Run `python3 scripts/foo.py --known x --build-log <dossier>` and then:\n\n```\n"
            "python3 ${PLUGIN_ROOT}/scripts/foo.py --known 1 | tee out --other\n"
            "python3 ${CLAUDE_PLUGIN_ROOT}/scripts/foo.py --stale\n```\n\n"
            "Also `python3 scripts/foo.py --gone` (inline) and `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/ghost.py --x`.\n"
            "A bare mention of foo.py --anything is not a command.\n"
        )
        rep = check_repo(repo)
        flagged = "\n".join(rep.defects)
        check("script flags: known flags pass", "--known" not in flagged and "--build-log" not in flagged)
        check("script flags: text after a pipe is not the script's", "--other" not in flagged)
        check("script flags: stale flag in a fence caught", "foo.py does not accept --stale" in flagged)
        check("script flags: stale flag in an inline span caught", "foo.py does not accept --gone" in flagged)
        check("script flags: missing plugin script caught", "scripts/ghost.py does not exist" in flagged)
        check("script flags: a bare mention is skipped", "--anything" not in flagged)

    for item in failures:
        print(f"SELFTEST FAIL  {item}")
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(REPO), help="plugin checkout (default: this one)")
    ap.add_argument("--selftest", action="store_true", help="check the checker")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    repo = Path(args.root).resolve()
    if not (repo / "references").is_dir():
        print(f"UNUSABLE  {repo} has no references/ directory", file=sys.stderr)
        return 2
    rep = check_repo(repo)
    for item in rep.defects + rep.warnings:
        print(item)
    print(
        f"{'FAIL' if rep.defects else 'PASS'} — {len(docs(repo))} document(s), "
        f"{len(rep.defects)} defect(s), {len(rep.warnings)} warning(s)"
    )
    return 1 if rep.defects else 0


if __name__ == "__main__":
    sys.exit(main())
