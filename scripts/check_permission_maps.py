#!/usr/bin/env python3
"""Check sub-agent permission maps for shape, symmetry, and spawn readiness.

Three questions this script answers mechanically:

  1. Shape — every path map (read/edit/write) that allows anything must be an
     allow-list: specific allows plus a trailing "*": deny. A path map without
     the default deny admits everything a glob can reach, so blindness or
     scoping stated in prose is not enforced by the map.
  2. Symmetry — when an agent has both read and edit maps, every family the
     read map admits (except the staging area, which is orchestrator-owned
     input) must also be admitted by the edit map. A read-allowed, edit-denied
     family bricks a spawn: the author reads the existing file, refuses to
     write it, and returns empty — once per retry.
  3. Spawn readiness — given an agent file, a target worktree root, and the
     TEST_PATHS you are about to name, would every path land inside the edit
     map? Would every STYLE_PATHS-style read path land inside the read map?
     Answer before the spawn, not after an empty return.
  4. Negative controls — named canonical implementation paths (src/, lib/,
     internal/, cmd/, and the deploy/scripts bootstrap that a broad `*/scripts/*`
     read pattern used to admit) must stay denied. A widening pattern fails
     the plugin's own checks before it ships.
  5. The host — an agent card states two tool policies: its `permission:`
     maps (the blindness data: Claude Code ignores the key, the plugin's hooks
     and these checks read it), and the Claude Code tool list (the top-level
     `tools:` of the card under sub-agents/; there is no generated copy).
     The frontmatter tool list is what loads under Claude Code, and it is read FIRST: a read path validated against a body map
     that the tool list contradicts passes the map check and is still a dead
     letter at run time — worse than no check, because it reads as evidence.
     The recorded spawn printed `OK 2 read path(s) admitted` for an agent
     whose tools were `Write` alone; every one of those paths was unreachable.
     So `--read-paths` for a host whose tool list grants no Read is REFUSED,
     naming the frontmatter line; a `--test-paths` target that already exists
     on disk for an agent with neither Read nor Edit is a WARNING (a `Write`
     is whole-file and refuses a file the agent has not read — delete first
     with safe_revert.py --delete); and the two policies disagreeing about a
     tool — a blindness boundary the tool list grants anyway, or a flat grant
     the tool list withholds — is a defect in the agent file itself, reported
     by the scan. `--host claude` (the default) validates the tool list.
  6. Capability — the tool a payload field depends on (a drafter's `Write` for
     `TARGET_PATHS`, a scout's `Bash`; REQUIRED_TOOLS in check_payload.py) must
     be in the Claude tool list of `sub-agents/<kind>.md`, and not scalar-denied or deny-only in the
     permission map. An agent spawned without it returns its deliverable
     verbatim and the orchestrator lands bytes nobody self-checked.

Usage:
    check_permission_maps.py
        scan every sub-agents/*.md for shape, symmetry, negative controls,
        and frontmatter/map disagreement
    check_permission_maps.py --agent sub-agents/unit-test-author.md \\
        --host claude --root /abs/path/target-worktree \\
        --test-paths tests/unit/test_flush.py,tests/util/helpers.py \\
        --read-paths tests/unit/test_retry.py --expected-lines 620
        validate a spawn before it happens, against the agent's tool list
    check_permission_maps.py --agent sub-agents/unit-test-author.md \\
        --host claude --root /abs/path/target-worktree \\
        --test-paths tests/unit/test_flush.py
        the same spawn under Claude Code: the tool list is `Write`, so any
        --read-paths is refused and an existing TEST_PATH warns delete-first
    check_permission_maps.py --agent sub-agents/integration-test-author.md \\
        --root /abs/path/target-worktree \\
        --test-paths tests/integration/test_flow.py --flows 3 --expected-lines 700
        the size and split gates for an agent with no path map: warns when the
        flows outnumber the paths (one TEST_PATH per flow is the default) and
        past the single-write cap
    check_permission_maps.py --selftest

Exit codes:
    0  no findings (warnings may have printed)
    1  findings — fix the map, the split, or the payload before spawning
    2  unusable — unreadable agent file, unresolvable path. Never guessed
       around; fix the input.

Glob semantics: "*" in a pattern crosses directory separators, so "tests/*"
matches "tests/unit/test_x.py" — the payloads depend on it. A path is allowed
by a map when any allow pattern matches it; with the default deny verified by
the shape check, that is the whole rule.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from check_payload import HOOK_READ_FILES, HOOK_READ_SCOPE, REQUIRED_TOOLS, readable

PATH_TOOLS = ("read", "edit", "write")
STAGING_MARKERS = (".agent-staging/",)


def parse_permission(text: str) -> dict[str, object]:
    """Frontmatter text -> {tool: {pattern: verdict}} or {tool: "deny"}.

    Understands exactly the two shapes the plugin's agents use: a scalar
    verdict (`bash: deny`) or an indented pattern map under `permission:`.
    """
    m = re.search(r"^permission:\n((?:  .*\n?)+)", text, re.MULTILINE)
    if not m:
        return {}
    maps: dict[str, object] = {}
    open_map: dict[str, str] | None = None
    for line in m.group(1).rstrip("\n").split("\n"):
        if not line.startswith("  "):
            break
        body = line[2:]
        scalar = re.match(r"^([a-z]+):\s*(allow|deny)\s*$", body)
        if scalar:
            maps[scalar.group(1)] = scalar.group(2)
            open_map = None
            continue
        opener = re.match(r"^([a-z]+):\s*$", body)
        if opener:
            open_map = {}
            maps[opener.group(1)] = open_map
            continue
        entry = re.match(r'^\s*"(.*)":\s*"?(allow|deny)"?\s*$', body)
        if entry and open_map is not None:
            open_map[entry.group(1)] = entry.group(2)
    return maps


def compile_pattern(pattern: str) -> re.Pattern[str]:
    """A permission glob -> anchored regex; '*' crosses separators."""

    def one(ch: str) -> str:
        return ".*" if ch == "*" else re.escape(ch)

    return re.compile("^" + "".join(one(c) for c in pattern) + "$")


def is_allowed(amap: object, path: str) -> bool | None:
    """True/False under a pattern map; None when the tool is scalar-denied."""
    if not isinstance(amap, dict):
        return False if amap == "deny" else None
    return any(compile_pattern(p).match(path) for p, v in amap.items() if v == "allow")


def allow_families(amap: object) -> list[str]:
    if not isinstance(amap, dict):
        return []
    return [p for p, v in amap.items() if v == "allow"]


def shape_findings(agent: str, maps: Mapping[str, object]) -> list[str]:
    """Every path map with allows must carry the default deny."""
    out: list[str] = []
    for tool in PATH_TOOLS:
        amap = maps.get(tool)
        if amap is None:
            continue
        if not isinstance(amap, dict):
            if amap == "allow":
                out.append(
                    f"{agent}: {tool} is a flat allow — path maps must be allow-lists"
                )
            continue
        if allow_families(amap) and amap.get("*") != "deny":
            out.append(
                f"{agent}: {tool} map has allows but no '*': deny — "
                "everything a glob reaches is admitted"
            )
    return out


def symmetry_findings(agent: str, maps: Mapping[str, object]) -> list[str]:
    """Read-admitted families must be writable, except the staging area."""
    read_map, edit_map = maps.get("read"), maps.get("edit")
    if not (isinstance(read_map, dict) and isinstance(edit_map, dict)):
        return []
    out: list[str] = []
    for family in allow_families(read_map):
        if any(marker in family for marker in STAGING_MARKERS):
            continue
        if edit_map.get(family) != "allow":
            out.append(
                f"{agent}: read map admits '{family}' but the edit map does not — "
                "a spawn told to extend a file there reads it, refuses to write it, "
                "and returns empty"
            )
    return out


# Canonical paths per agent with the verdict each map must keep: a control
# names a path and, per tool, the boolean is_allowed must return. The blind
# author's implementation paths stay read-denied (and edit-denied except the
# deploy/scripts blind-write family); the document drafter, which reads
# freely but writes only its three families, keeps every code path
# write-denied while its own TARGET_PATHS stay write-allowed. These mirror
# the target repo's lib/negative_control.sh idea: the plugin asserts its own
# boundaries against named paths, so a widening pattern fails the plugin's
# checks before it ships.
NEGATIVE_CONTROLS: dict[str, list[tuple[str, dict[str, bool]]]] = {
    "unit-test-author.md": [
        ("src/flush.py", {"read": False, "edit": False}),
        ("lib/foo.py", {"read": False, "edit": False}),
        ("internal/bar.rs", {"read": False, "edit": False}),
        ("cmd/main.go", {"read": False, "edit": False}),
        ("deploy/scripts/openbao_bootstrap.sh", {"read": False, "edit": True}),
    ],
    "document-drafter.md": [
        ("src/flush.py", {"write": False}),
        ("lib/foo.py", {"write": False}),
        ("internal/bar.rs", {"write": False}),
        ("cmd/main.go", {"write": False}),
        ("docs/adr/0031-flush-drain-lock.md", {"write": True}),
        ("docs/adrs/202612061200-keep-one-tracker.md", {"write": True}),
        (".discovery/pr-draft-W-014.md", {"write": True}),
    ],
}


def negative_control_findings(agent: str, maps: Mapping[str, object]) -> list[str]:
    """Named control paths must keep their expected verdicts under the maps."""
    controls = NEGATIVE_CONTROLS.get(agent.rsplit("/", 1)[-1], [])
    out: list[str] = []
    for path, assertions in controls:
        for tool, expected in assertions.items():
            allowed = bool(is_allowed(maps.get(tool), path))
            if allowed != expected:
                out.append(
                    f"{agent}: negative control '{path}' is "
                    f"{tool.upper()}-{'ALLOWED' if allowed else 'DENIED'} — "
                    f"this path must stay {'allowed' if expected else 'denied'}"
                )
    return out


# permission key -> the Claude Code tool it governs. Mirrors the
# table of the cards' blindness guard.
CLAUDE_TOOL_OF: dict[str, str] = {
    "read": "Read",
    "edit": "Edit",
    "write": "Write",
    "bash": "Bash",
    "glob": "Glob",
    "grep": "Grep",
    "webfetch": "WebFetch",
    "websearch": "WebSearch",
    "task": "Agent",
    "todowrite": "TodoWrite",
}


def front_matter_lines(text: str) -> list[tuple[int, str]]:
    """(line number, line) for every line inside the front matter fence."""
    if not text.startswith("---\n"):
        return []
    out: list[tuple[int, str]] = []
    for number, line in enumerate(text.split("\n")[1:], 2):
        if line == "---":
            break
        out.append((number, line))
    return out


WIDEN_HEADER = "# Runs wider than the permission map, on purpose:"
WIDEN_LINE = re.compile(r"^#\s{3}(\w+) — (\S.*)$")


def parse_tools(text: str) -> tuple[list[str] | None, int, set[str]]:
    """The Claude Code tool list, the front matter line it sits on, and the
    permission keys widened on purpose.

    The card's top-level `tools:` line is what loads under Claude Code,
    whatever the body prose says. A tool the permission map withholds but the
    list grants is recorded in the card's header comment, one line per tool
    with its reason, under `# Runs wider than the permission map, on purpose:`
    (`#   Read — <reason>`); a record without a reason does not count.
    (None, 0, set()) when the card declares no tool list.
    """
    tools: list[str] | None = None
    line_no = 0
    widened: set[str] = set()
    key_of = {tool: key for key, tool in CLAUDE_TOOL_OF.items()}
    in_widen = False
    for number, line in front_matter_lines(text):
        if line == WIDEN_HEADER:
            in_widen = True
            continue
        if in_widen:
            record = WIDEN_LINE.match(line)
            if record:
                widened.add(key_of.get(record.group(1), record.group(1).lower()))
                continue
            in_widen = False
        top = re.match(r"^tools:\s*(.+)$", line)
        if top:
            tools = [t.strip() for t in top.group(1).split(",") if t.strip()]
            line_no = number
    return tools, line_no, widened


def footer_findings(agent: str, text: str, tools: list[str] | None, widened: set[str]) -> list[str]:
    """The card's closing "Under Claude Code" paragraph names the real tool list.

    It used to be generated from `tools:`; it is hand-edited text now, so this
    check holds it to the list: the tools it names equal the `tools:` line, and
    the "Wider than the permission map" bullets state every widened key (a bullet
    may also explain a grant that has no permission key, such as the nav tools).
    """
    if tools is None:
        return []
    body = text.split("\n---\n", 1)[1] if "\n---\n" in text else ""
    flat = " ".join(body.split())
    named = re.search(r"your tools are exactly: (.+?)\. Nothing else is available", flat)
    if not named:
        return [f"{agent}: the body has no 'your tools are exactly: ...' footer"]
    out: list[str] = []
    # the footer is wrapped at 76 columns, and a wrap may fall after a hyphen inside a tool name
    listed = [name.replace(" ", "") for name in re.findall(r"`([^`]+)`", named.group(1))]
    if listed != tools:
        out.append(
            f"{agent}: the footer names tools {', '.join(listed)}, but frontmatter tools "
            f"grants {', '.join(tools)} — the prose must state the real boundary"
        )
    tail = flat.split("Wider than the permission map, on purpose:", 1)
    bullets = set(re.findall(r"- `(\w+)` —", tail[1])) if len(tail) == 2 else set()
    if not widened <= bullets:
        out.append(
            f"{agent}: the header comment widens {sorted(widened - bullets)} with a reason, "
            "but the footer does not state it"
        )
    return out


def hosts_declared(maps: Mapping[str, object], tools: list[str] | None) -> list[str]:
    """Which hosts' policies an agent file states: claude when it has a tool list."""
    return ["claude"] if tools is not None else []


def disagreement_findings(
    agent: str,
    maps: Mapping[str, object],
    tools: list[str] | None,
    tools_line: int,
    widened: set[str],
) -> list[str]:
    """The two declared policies of one file must agree, tool by tool.

    A blindness boundary in a map — a scalar deny, or an allow-list closed by
    `"*": deny` — that the tool list grants anyway is a boundary that holds
    in the map only. A flat grant — scalar allow, or a map whose
    default is allow — that the tool list withholds is a capability lost
    silently under Claude Code. A `#   <Tool> — <reason>` record under the
    card's "Runs wider than the permission map" comment exempts a key on
    purpose, with its reason.
    """
    if tools is None:
        return []
    out: list[str] = []
    for key, tool in CLAUDE_TOOL_OF.items():
        policy = maps.get(key)
        if policy is None or key in widened:
            continue
        granted = tool in tools
        boundary = policy == "deny" or (
            isinstance(policy, dict) and policy.get("*") == "deny"
        )
        flat_allow = policy == "allow" or (
            isinstance(policy, dict) and policy.get("*") == "allow"
        )
        if boundary and granted:
            out.append(
                f"{agent}: frontmatter tools (line {tools_line}) grants {tool}, but "
                f"the {key} policy is a blindness boundary ('*': deny) — the boundary "
                f"holds on one host only; withhold {tool}, or record the widening "
                f"in the card's 'Runs wider than the permission map' comment, with its reason"
            )
        elif flat_allow and not granted:
            out.append(
                f"{agent}: the {key} policy is a flat allow, but frontmatter tools "
                f"(line {tools_line}) withholds {tool} — a capability lost silently "
                "under Claude Code; grant it, or deny it in the map too"
            )
    return out


def dead_letter_notes(
    agent: str, maps: Mapping[str, object], tools: list[str] | None, tools_line: int
) -> list[str]:
    """Allow-list maps the tool list makes unreachable: not a defect (the
    generator withholds the tool on purpose), but every path the map admits
    is a dead letter under Claude Code, and the scan says so."""
    if tools is None:
        return []
    out: list[str] = []
    for key in PATH_TOOLS:
        policy = maps.get(key)
        tool = CLAUDE_TOOL_OF[key]
        if isinstance(policy, dict) and allow_families(policy) and tool not in tools:
            out.append(
                f"{agent}: the {key} map admits {len(allow_families(policy))} "
                f"families, but frontmatter tools (line {tools_line}: "
                f"{', '.join(tools)}) grants no {tool} — the map cannot scope a tool there; "
                f"under Claude Code every path it admits is a dead letter, so the "
                "payload pastes the content instead"
            )
    return out


def resolve(root: Path, path: str) -> str | None:
    """A path against a root -> repository-relative, or None when outside."""
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    try:
        p.relative_to(root.resolve())
    except ValueError:
        return None
    return p.relative_to(root.resolve()).as_posix()


MAX_SINGLE_EDIT_LINES = 400


def spawn_validation(
    agent_file: Path,
    root: Path,
    test_paths: list[str],
    read_paths: list[str],
    expected_lines: int | None = None,
    flows: int | None = None,
    host: str | None = None,
) -> int:
    try:
        text = agent_file.read_text()
    except OSError as exc:
        print(f"UNUSABLE  cannot read the agent file: {exc}")
        return 2
    maps = parse_permission(text)
    tools, tools_line, _widened = parse_tools(text)
    declared = hosts_declared(maps, tools)
    if not declared:
        print(
            f"UNUSABLE  {agent_file} declares no tools list — "
            "nothing to validate a spawn against"
        )
        return 2
    hosts = declared if host is None else [host]
    for wanted in hosts:
        if wanted not in declared:
            print(
                f"UNUSABLE  --host {wanted} asked, but {agent_file} declares no "
                "tool list for it"
            )
            return 2
    if expected_lines is not None and expected_lines > MAX_SINGLE_EDIT_LINES:
        print(
            f"WARNING  expected deliverable ~{expected_lines} lines exceeds the "
            f"~{MAX_SINGLE_EDIT_LINES}-line cap for one write: name the split in "
            "the payload — more files, or one file in staged sections",
            file=sys.stderr,
        )
    if flows is not None and flows > len(test_paths):
        print(
            f"WARNING  {flows} flows over {len(test_paths)} TEST_PATHS: name one "
            "path per flow — a GAP: or a vacuous test then re-spawns one flow, not "
            "the whole set, and no single Write runs long",
            file=sys.stderr,
        )
    for raw in test_paths + read_paths:
        if resolve(root, raw) is None:
            print(f"UNUSABLE  '{raw}' is not inside the root {root}")
            return 2

    findings: list[str] = []
    notes: list[str] = []

    # The Claude Code host: the tool list is read first, and it is the whole
    # boundary — no map narrows or widens it.
    if "claude" in hosts:
        assert tools is not None
        granted = ", ".join(tools)
        if read_paths and "Read" not in tools:
            findings.append(
                f"host claude: frontmatter tools (line {tools_line}: {granted}) "
                f"grants no Read — {len(read_paths)} read path(s) are dead letters: "
                f"{', '.join(read_paths)}. Every payload field naming a path is "
                "unreachable for this agent; paste the content instead (CONTRACT "
                "inline, STYLE_SAMPLE, SUPPORT)"
            )
        kind = agent_file.stem
        if "Read" in tools and kind in HOOK_READ_SCOPE:
            for raw in read_paths:
                rel = resolve(root, raw) or raw
                if not readable("/" + str(rel), kind):
                    findings.append(
                        f"host claude: read path '{rel}' is outside the plugin hook's "
                        f"read scope for {kind} ({', '.join(HOOK_READ_SCOPE[kind])}): "
                        "the Read is refused. Stage it under .agent-staging/ or paste it"
                    )
        if ("Read" in tools or "Edit" in tools) and kind in HOOK_READ_SCOPE:
            # The write side admits the path; the hook's read boundary (the same one an Edit is held
            # to) refuses the Read or Edit of an EXISTING file outside it, so the author returns 0
            # files written (#440). A new file needs no Read; the first Write is admitted.
            for raw in test_paths:
                rel = resolve(root, raw) or raw
                if (root / rel).exists() and not readable("/" + str(rel), kind):
                    findings.append(
                        f"host claude: TEST_PATH '{rel}' exists but is outside the plugin hook's "
                        f"read boundary for {kind} ({', '.join(HOOK_READ_SCOPE[kind])}, "
                        f"{', '.join(HOOK_READ_FILES)}): the Read and the Edit of it are refused. "
                        "Route it to the integration-test-author or stage its content under "
                        ".agent-staging/ and have the author write a new file"
                    )
        if test_paths and "Write" not in tools and "Edit" not in tools:
            findings.append(
                f"host claude: frontmatter tools (line {tools_line}: {granted}) "
                "grants neither Write nor Edit — no TEST_PATH can be written"
            )
        elif "Edit" not in tools:
            for raw in test_paths:
                rel = resolve(root, raw) or raw
                if not (root / rel).exists():
                    continue
                if "Read" not in tools:
                    print(
                        f"WARNING  host claude: TEST_PATH '{rel}' already exists and "
                        f"the agent has no Edit and no Read (tools: {granted}): a "
                        "Write is whole-file and refuses a file the agent has not "
                        "read, so the spawn returns GAP: with the file undelivered. "
                        "Delete it first with safe_revert.py --delete, then spawn "
                        "for a fresh whole-file Write (work-on.md Phase 4)",
                        file=sys.stderr,
                    )
                else:
                    notes.append(
                        f"host claude: TEST_PATH '{rel}' exists; with Read and no "
                        "Edit the agent re-reads it and rewrites it whole"
                    )
        if not read_paths and "Read" not in tools:
            notes.append(
                f"host claude: no read paths named, and none could be — tools "
                f"(line {tools_line}) are {granted}"
            )

    for note in notes:
        print(f"NOTE      {note}")
    for f in findings:
        print(f"REFUSED   {f}")
    if findings:
        print(
            "\nexit 1 — fix the split, stage or paste the content; never widen a "
            "map or a tool list to work around a refused path"
        )
        return 1
    print(
        f"OK        {len(test_paths)} test path(s), {len(read_paths)} read path(s) "
        f"admitted on {' and '.join(hosts)}"
    )
    return 0


def capability_findings(
    agent: str,
    kind: str,
    maps: Mapping[str, object],
    tools: list[str] | None,
    tools_line: int,
) -> list[str]:
    """The tools a payload of this agent kind depends on, against both
    policies the file states: the Claude tool list, and the permission map
    (a scalar deny, or a map whose parsed verdicts are all deny)."""
    out: list[str] = []
    for tool, field in REQUIRED_TOOLS.get(kind, ()):
        if tools is not None and tool not in tools:
            out.append(
                f"{agent}: frontmatter tools (line {tools_line}: {', '.join(tools)}) "
                f"grants no {tool}, but a {kind} payload's {field} depends on it — "
                f"the deliverable would come back verbatim; grant {tool}"
            )
        key = tool.lower()
        if key in maps and not is_allowed_anywhere(maps[key]):
            out.append(
                f"{agent}: the {key} permission map admits nothing, but a {kind} "
                f"payload's {field} depends on {tool}; allow it"
            )
    return out


def is_allowed_anywhere(policy: object) -> bool:
    """False for a scalar deny, or a pattern map whose every parsed verdict is
    deny. An empty map is read as unknown: parse_permission skips entries whose
    verdict is quoted ("git diff*": "allow"), so it cannot prove a refusal."""
    if isinstance(policy, dict):
        return not policy or any(v == "allow" for v in policy.values())
    return policy != "deny"


HOOK_SCRIPT = "shared/claude/bash-rules.ts"
BASH_ENTRY = re.compile(r'^ {4}"(?:[^"\\]|\\.)+"\s*:\s*"?(?:allow|deny)"?\s*(?:#.*)?$')


def bash_block(text: str) -> list[str] | None:
    """The lines under `bash:` in the card's permission map; None when it has no `bash:` key.

    A scalar (`bash: deny`) comes back as [] ; the lines of a map come back raw.
    """
    m = re.search(r"^permission:\n((?:  .*\n?|\n)+)", text, re.MULTILINE)
    if not m:
        return None
    lines = m.group(1).split("\n")
    for i, line in enumerate(lines):
        if re.match(r"^  bash:", line):
            if line.strip() != "bash:":
                return []
            block: list[str] = []
            for nxt in lines[i + 1 :]:
                if nxt.strip() == "" or nxt.lstrip().startswith("#"):
                    continue
                if not nxt.startswith("   "):
                    break
                block.append(nxt)
            return block
    return None


def bash_hook_findings(
    agent: str,
    text: str,
    maps: Mapping[str, object],
    tools: list[str] | None,
    widened: set[str],
    hooks_json: str | None,
    scope: list[str],
) -> list[str]:
    """A card whose `bash:` map denies something must be enforced by the Bash-rules hook.

    Claude Code cannot scope Bash in an agent file; shared/claude/bash-rules.ts applies the card's own map at call
    time. So for a card that grants Bash and denies some command: the map's lines must parse the way the hook
    parses them (a pattern in quotes, a verdict allow or deny), the hook must be registered on Bash in
    hooks/hooks.json, and the agent must be in `bash_rules_agents` of shared/context-guard.yaml. A card that
    records its Bash as wider than the map on purpose (`# Runs wider ...`) is exempt, as it is from the
    disagreement check.
    """
    policy = maps.get("bash")
    has_deny = policy == "deny" or (isinstance(policy, dict) and "deny" in policy.values())
    block = bash_block(text)
    if block is None or (tools is not None and "Bash" not in tools) or "bash" in widened:
        return []
    bad = [ln.strip() for ln in block if not BASH_ENTRY.match(ln)]
    out = [
        f"{agent}: the bash: map has a line the hook cannot read: `{ln[:80]}` "
        "(a pattern in double quotes, then allow or deny)"
        for ln in bad
    ]
    if not (has_deny or bad):
        return out
    registered = False
    try:
        for entry in json.loads(hooks_json or "{}").get("hooks", {}).get("PreToolUse", []):
            matcher = entry.get("matcher", "")
            if re.fullmatch(".*" if matcher == "*" else matcher, "Bash") and any(
                HOOK_SCRIPT in h.get("command", "") for h in entry.get("hooks", [])
            ):
                registered = True
    except (ValueError, AttributeError, re.error):
        pass
    if not registered:
        out.append(f"{agent}: the bash: map denies a command but hooks/hooks.json registers no PreToolUse hook running {HOOK_SCRIPT} on Bash — nothing enforces it")
    if agent.removesuffix(".md").split("/")[-1] not in scope:
        out.append(f"{agent}: the bash: map denies a command but the agent is not in bash_rules_agents of shared/context-guard.yaml — the hook skips it; list it, or record Bash as wider than the map")
    return out


def bash_rules_scope(guard_yaml: str) -> list[str]:
    m = re.search(r"^bash_rules_agents:\s*\[([^\]]*)\]", guard_yaml, re.MULTILINE)
    return [a.strip().strip("'\"") for a in m.group(1).split(",") if a.strip()] if m else []


def scan(sub_agents: Path) -> int:
    findings: list[str] = []
    checked = 0
    root = sub_agents.parent
    try:
        hooks_json = (root / "hooks" / "hooks.json").read_text()
    except OSError:
        hooks_json = None
    try:
        scope = bash_rules_scope((root / "shared" / "context-guard.yaml").read_text())
    except OSError:
        scope = []
    for agent in sorted(sub_agents.glob("*.md")):
        try:
            text = agent.read_text()
        except OSError as exc:
            print(f"UNUSABLE  cannot read {agent}: {exc}")
            return 2
        maps = parse_permission(text)
        if not maps:
            continue
        checked += 1
        name = f"sub-agents/{agent.name}"
        tools, tools_line, widened = parse_tools(text)
        findings += capability_findings(name, agent.stem, maps, tools, tools_line)
        findings += shape_findings(name, maps)
        findings += symmetry_findings(name, maps)
        findings += negative_control_findings(name, maps)
        findings += disagreement_findings(name, maps, tools, tools_line, widened)
        findings += footer_findings(name, text, tools, widened)
        findings += bash_hook_findings(name, text, maps, tools, widened, hooks_json, scope)
        for note in dead_letter_notes(name, maps, tools, tools_line):
            print(f"NOTE      {note}")
    for f in findings:
        print(f"REFUSED   {f}")
    verdict = "PASS" if not findings else "FAIL"
    print(f"\n{verdict} — {checked} agent(s) with permission maps checked")
    return 1 if findings else 0


def selftest() -> int:
    cases: list[tuple[str, bool, bool]] = []

    def check(name: str, want: bool, got: bool) -> None:
        cases.append((name, want, got))

    # Glob semantics
    check(
        "tests/* matches nested",
        True,
        bool(compile_pattern("tests/*").match("tests/unit/test_x.py")),
    )
    check(
        "tests/* does not match sibling",
        False,
        bool(compile_pattern("tests/*").match("src/x.py")),
    )
    check(
        "*/tests/* needs a leading dir",
        True,
        bool(compile_pattern("*/tests/*").match("pkg/tests/x.py")),
    )
    check(
        "*/tests/* rejects bare tests/",
        False,
        bool(compile_pattern("*/tests/*").match("tests/x.py")),
    )
    check(
        "dot directories stay literal",
        True,
        bool(compile_pattern(".agent-staging/*").match(".agent-staging/contract.md")),
    )
    check(
        "escaped dot is not a wildcard",
        False,
        bool(compile_pattern(".agent-staging/*").match("xagent-staging/contract.md")),
    )

    good_read = {
        ".agent-staging/*": "allow",
        "*/.agent-staging/*": "allow",
        "tests/*": "allow",
        "*/tests/*": "allow",
        "*": "deny",
    }
    good_edit = {
        "tests/*": "allow",
        "*/tests/*": "allow",
        "fixtures/*": "allow",
        "*": "deny",
    }

    # Shape
    check(
        "shape: allow-list passes",
        False,
        bool(shape_findings("a", {"read": good_read})),
    )
    check(
        "shape: missing default deny fails",
        True,
        bool(
            shape_findings(
                "a", {"read": {k: v for k, v in good_read.items() if k != "*"}}
            )
        ),
    )
    check(
        "shape: flat allow fails", True, bool(shape_findings("a", {"write": "allow"}))
    )
    check("shape: flat deny passes", False, bool(shape_findings("a", {"bash": "deny"})))

    # Symmetry
    symmetric_edit = dict(good_edit)
    symmetric_edit.update({"scripts/*": "allow", "*/scripts/*": "allow"})
    check(
        "symmetry: read family editable passes",
        False,
        bool(symmetry_findings("a", {"read": good_read, "edit": symmetric_edit})),
    )
    check(
        "symmetry: staging exempt",
        False,
        bool(symmetry_findings("a", {"read": good_read, "edit": good_edit})),
    )
    broken = {"read": good_read, "edit": {"tests/*": "allow", "*": "deny"}}
    check("symmetry: missing family fails", True, bool(symmetry_findings("a", broken)))

    # parse_permission on the real agent
    repo = Path(__file__).resolve().parent.parent
    real = parse_permission((repo / "sub-agents" / "unit-test-author.md").read_text())
    real_read, real_edit = real.get("read"), real.get("edit")
    check(
        "parse: unit-test-author read map found",
        True,
        isinstance(real_read, dict),
    )
    check(
        "parse: read map carries its families",
        True,
        isinstance(real_read, dict) and len(allow_families(real_read)) >= 5,
    )
    check(
        "parse: read admits a nested test path",
        True,
        bool(is_allowed(real_read, "tests/unit/test_x.py")),
    )
    check(
        "parse: edit map carries its families",
        True,
        isinstance(real_edit, dict) and len(allow_families(real_edit)) >= 5,
    )
    check("parse: real agent symmetric", False, bool(symmetry_findings("real", real)))
    check(
        "parse: implementation path read-denied",
        False,
        bool(is_allowed(real_read, "src/flush.py")),
    )

    # Negative controls: the real map must pass them, a widened map must fail
    check(
        "controls: real agent passes",
        False,
        bool(negative_control_findings("sub-agents/unit-test-author.md", real)),
    )
    assert isinstance(real_read, dict) and isinstance(real_edit, dict)
    widened = dict(real)
    widened["read"] = dict(real_read, **{"scripts/*": "allow", "*/scripts/*": "allow"})
    check(
        "controls: scripts/* re-widened read map fails",
        True,
        bool(negative_control_findings("sub-agents/unit-test-author.md", widened)),
    )
    writable_impl = dict(real)
    writable_impl["edit"] = dict(real_edit, **{"src/*": "allow"})
    findings = negative_control_findings(
        "sub-agents/unit-test-author.md", writable_impl
    )
    check("controls: implementation path edit-allowed fails", True, bool(findings))
    check(
        "controls: deploy suite stays edit-allowed without a finding",
        True,
        bool(is_allowed(real_edit, "deploy/scripts/openbao_bootstrap.sh")),
    )

    # Document drafter: write map denies code paths, admits its own targets
    drafter = parse_permission(
        (repo / "sub-agents" / "document-drafter.md").read_text()
    )
    drafter_write = drafter.get("write")
    check(
        "drafter: write map found",
        True,
        isinstance(drafter_write, dict),
    )
    check(
        "drafter: real agent passes its controls",
        False,
        bool(negative_control_findings("sub-agents/document-drafter.md", drafter)),
    )
    assert isinstance(drafter_write, dict)
    writable_code = dict(drafter, write=dict(drafter_write, **{"src/*": "allow"}))
    check(
        "drafter: code path write-allowed fails",
        True,
        bool(
            negative_control_findings("sub-agents/document-drafter.md", writable_code)
        ),
    )
    check(
        "drafter: TARGET_PATHS under docs/adr stays write-allowed",
        True,
        bool(is_allowed(drafter_write, "docs/adr/0031-flush-drain-lock.md")),
    )
    check(
        "drafter: TARGET_PATHS under .discovery stays write-allowed",
        True,
        bool(is_allowed(drafter_write, ".discovery/pr-draft-W-014.md")),
    )

    # The integration author has no path map: size and split gates only.
    it_author = repo / "sub-agents" / "integration-test-author.md"

    def gate(paths: list[str], lines: int | None, flows: int | None) -> tuple[int, str]:
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            rc = spawn_validation(it_author, repo, paths, [], lines, flows)
        return rc, err.getvalue()

    rc, warned = gate(["tests/integration/test_flow.py"], 700, None)
    check("it author: 700 lines warns past the cap", True, rc == 0 and "exceeds" in warned)
    rc, warned = gate(["tests/integration/test_flow.py"], 250, None)
    check("it author: 250 lines is quiet", True, rc == 0 and "exceeds" not in warned)
    rc, warned = gate(["tests/integration/test_flow.py"], None, 3)
    check("it author: three flows over one path warns", True, rc == 0 and "3 flows over 1" in warned)
    rc, warned = gate(["tests/integration/a.py", "tests/integration/b.py", "tests/integration/c.py"], None, 3)
    check("it author: one path per flow is quiet", True, rc == 0 and "flows over" not in warned)
    rc, _ = gate(["/etc/outside.py"], None, None)
    check("it author: a path outside the root is unusable", True, rc == 2)

    # The frontmatter tool list is read first: host-aware spawn validation.
    with tempfile.TemporaryDirectory() as tmp:
        troot = Path(tmp)
        (troot / "tests" / "unit").mkdir(parents=True)
        (troot / "tests" / "unit" / "test_retry.py").write_text("def test_x(): pass\n")
        source = troot / "unit-source.md"
        source.write_text(
            "---\nname: u\ntools: Write\nmodel: haiku\npermission:\n  read:\n    \"*\": deny\n"
            "    \".agent-staging/*\": allow\n    \"tests/*\": allow\n"
            "  edit:\n    \"*\": deny\n    \"tests/*\": allow\n---\nbody\n"
        )

        def spawn(agent: Path, host: str | None, tests: list[str], reads: list[str]) -> tuple[int, str]:
            err, out = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                rc = spawn_validation(agent, troot, tests, reads, None, None, host)
            return rc, out.getvalue() + err.getvalue()

        new, style = ["tests/unit/test_flush.py"], ["tests/unit/test_retry.py"]
        tools, line, _ = parse_tools(source.read_text())
        check("tools: the card's top-level tools parsed", True, tools == ["Write"] and line == 3)
        tools, line, widened = parse_tools(
            "---\n# Runs wider than the permission map, on purpose:\n#   Read — staging only\n"
            "# a header comment the widening parser must skip\nname: w\ntools: Read\n---\n"
        )
        check("tools: a widening record is parsed with its tool key", True, widened == {"read"} and tools == ["Read"] and line == 6)
        rc, out = spawn(source, "claude", new, style)
        check(
            "host claude: a read path for a Read-less agent is refused, naming the line",
            True,
            rc == 1 and "grants no Read" in out and "line 3" in out and "test_retry.py" in out,
        )
        rc, out = spawn(source, None, new, style)
        check("host inferred: a card with a tool list refuses on claude", True, rc == 1 and "host claude" in out)
        rc, out = spawn(source, "claude", new, [])
        check("host claude: no read paths, new test path — admitted", True, rc == 0)
        rc, out = spawn(source, "claude", style, [])
        check(
            "host claude: an existing TEST_PATH for an agent with no Edit and no Read warns delete-first",
            True,
            rc == 0 and "safe_revert.py --delete" in out,
        )
        confined = troot / "unit-test-author.md"
        confined.write_text("---\nname: unit-test-author\ntools: Read, Write\nmodel: haiku\n---\nbody\n")
        rc, out = spawn(confined, "claude", new, style)
        check("host claude: the hook-confined Read admits a test-family read path", True, rc == 0)
        rc, out = spawn(confined, "claude", new, ["src/lib.rs"])
        check("host claude: the hook-confined Read refuses a source read path", True, rc == 1 and "read scope" in out)
        # #440/#463: an existing TEST_PATH must be inside the hook's read boundary, not only the write side
        (troot / "deploy" / "scripts").mkdir(parents=True)
        (troot / "deploy" / "scripts" / "foo.sh").write_text("echo hi\n")
        (troot / "deploy" / "scripts" / "foo_test.sh").write_text("echo test\n")
        (troot / "deploy" / "scripts" / "check_it.sh").write_text("echo check\n")
        rc, out = spawn(confined, "claude", ["deploy/scripts/foo_test.sh"], [])
        check("host claude: an existing co-located *_test.sh TEST_PATH is admitted (#463)", True, rc == 0)
        rc, out = spawn(confined, "claude", ["deploy/scripts/check_it.sh"], [])
        check("host claude: an existing TEST_PATH outside the hook's read boundary is refused (#440)", True,
              rc == 1 and "read boundary" in out and "check_it.sh" in out)
        rc, out = spawn(confined, "claude", ["deploy/scripts/new_check.sh"], [])
        check("host claude: a NEW TEST_PATH outside the read boundary is still admitted (first Write)", True, rc == 0)
        rc, out = spawn(confined, "claude", [], ["deploy/scripts/foo.sh"])
        check("host claude: the implementation beside a *_test.sh stays unreadable (#463)", True, rc == 1 and "read scope" in out)

    # Frontmatter/map disagreement is a defect in the agent file itself.
    def disagreement(text: str) -> list[str]:
        tools, line, widened = parse_tools(text)
        return disagreement_findings("fixture", parse_permission(text), tools, line, widened)

    boundary_granted = (
        "---\nname: c\npermission:\n  read:\n    \"*\": deny\n    \"tests/*\": allow\n"
        "tools: Read, Write\n---\n"
    )
    found = disagreement(boundary_granted)
    check("disagreement: a blindness boundary the tool list grants is a defect", True, bool(found) and "boundary" in found[0])
    flat_lost = "---\nname: c\npermission:\n  read: allow\ntools: Write\n---\n"
    found = disagreement(flat_lost)
    check("disagreement: a flat allow the tool list withholds is a defect", True, bool(found) and "lost silently" in found[0])
    widened_ok = boundary_granted.replace("---\nname: c\n", "---\n# Runs wider than the permission map, on purpose:\n#   Read — reads its own targets\nname: c\n")
    check("disagreement: a widening record exempts the key", False, bool(disagreement(widened_ok)))
    consistent = "---\nname: c\npermission:\n  read:\n    \"*\": deny\n    \"tests/*\": allow\n  bash: deny\ntools: Write\n---\n"
    check("disagreement: an allow-list withheld on claude is consistent", False, bool(disagreement(consistent)))
    check(
        "disagreement: an allow-list withheld on claude is a dead-letter note",
        True,
        bool(dead_letter_notes("fixture", parse_permission(consistent), ["Write"], 9)),
    )
    for name in ("unit-test-author.md", "integration-test-author.md", "document-drafter.md", "implementer.md", "reviewer.md"):
        text = (repo / "sub-agents" / name).read_text()
        check(f"disagreement: real {name} is consistent", False, bool(disagreement(text)))
        tools, _line, widened = parse_tools(text)
        check(f"footer: real {name} names its real tool list", False, bool(footer_findings(name, text, tools, widened)))
    card = (
        "---\nname: c\ntools: Write, Edit\n---\nBody.\n\n---\n\n**Under Claude Code.** x. Here the "
        "boundary is the tool list, and your tools are exactly: `Write`, `Edit`. Nothing else is\navailable to you.\n"
    )
    check("footer: a footer matching the tool list is clean", False, bool(footer_findings("c", card, ["Write", "Edit"], set())))
    check("footer: a footer naming a tool the list lacks is refused", True, bool(footer_findings("c", card, ["Write"], set())))
    check("footer: a card with no footer is refused", True, bool(footer_findings("c", "---\nname: c\n---\nBody\n", ["Write"], set())))
    check("footer: a widening record the footer does not state is refused", True, bool(footer_findings("c", card, ["Write", "Edit"], {"edit"})))

    # Bash hook coverage: a card whose bash: map denies a command is enforced by shared/claude/bash-rules.ts
    hooks_ok = json.dumps({"hooks": {"PreToolUse": [
        {"matcher": "*", "hooks": [{"command": "python3 x.py"}]},
        {"matcher": "Bash", "hooks": [{"command": 'bun "${CLAUDE_PLUGIN_ROOT}/shared/claude/bash-rules.ts"'}]},
    ]}})
    hooks_missing = json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "bun no-poll.ts"}]}]}})
    hooks_wrong_tool = json.dumps({"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [{"command": "bun shared/claude/bash-rules.ts"}]}]}})
    bash_card = '---\nname: c\ntools: Read, Bash\npermission:\n  bash:\n    "*": "allow"\n    "git push": "deny"\n---\n'

    def bash_cov(text: str, hooks: str | None, scope: list[str], widened: set[str] | None = None) -> list[str]:
        tools, _line, _w = parse_tools(text)
        return bash_hook_findings("c", text, parse_permission(text), tools, widened or set(), hooks, scope)

    check("bash hook: a covered card (registered, in scope, parses) is clean", False, bool(bash_cov(bash_card, hooks_ok, ["c"])))
    check("bash hook: no registration is refused", True, bool(bash_cov(bash_card, hooks_missing, ["c"])))
    check("bash hook: a registration on another tool is refused", True, bool(bash_cov(bash_card, hooks_wrong_tool, ["c"])))
    check("bash hook: no hooks.json is refused", True, bool(bash_cov(bash_card, None, ["c"])))
    check("bash hook: an agent outside bash_rules_agents is refused", True, bool(bash_cov(bash_card, hooks_ok, ["other"])))
    check("bash hook: a pattern without quotes does not parse", True, bool(bash_cov(bash_card.replace('"git push"', "git push"), hooks_ok, ["c"])))
    check("bash hook: a verdict that is neither allow nor deny does not parse", True, bool(bash_cov(bash_card.replace('"deny"', '"nope"'), hooks_ok, ["c"])))
    check("bash hook: a Bash recorded as wider on purpose is exempt", False, bool(bash_cov(bash_card, None, [], {"bash"})))
    check("bash hook: a card without the Bash tool is exempt", False, bool(bash_cov(bash_card.replace("Read, Bash", "Read"), None, [])))
    check("bash hook: a map with no deny needs no hook", False, bool(bash_cov(bash_card.replace('    "git push": "deny"\n', ""), None, [])))
    check("bash hook: a scalar bash deny on a Bash card needs the hook", True, bool(bash_cov("---\nname: c\ntools: Bash\npermission:\n  bash: deny\n---\n", None, [])))
    check("bash hook: bash_rules_agents is read from the yaml", True, bash_rules_scope("a: 1\nbash_rules_agents: [x, 'y']\n") == ["x", "y"])
    for name in ("implementer.md", "stub-materialiser.md"):
        real = (repo / "sub-agents" / name).read_text()
        rmaps = parse_permission(real)
        rtools, _line, rwide = parse_tools(real)
        rhooks = (repo / "hooks" / "hooks.json").read_text()
        rscope = bash_rules_scope((repo / "shared" / "context-guard.yaml").read_text())
        check(f"bash hook: real {name} is covered", False, bool(bash_hook_findings(name, real, rmaps, rtools, rwide, rhooks, rscope)))
        check(f"bash hook: real {name} bash map has a deny", True, "deny" in (rmaps.get("bash") or {}).values())

    # Capability: the tool a payload field depends on
    drafter_maps = {"write": {"docs/adr/*": "allow", "*": "deny"}, "bash": "deny"}
    check(
        "capability: drafter without Write is refused",
        True,
        bool(capability_findings("d", "document-drafter", drafter_maps, ["Read"], 4)),
    )
    check(
        "capability: drafter with Write is clean",
        False,
        bool(capability_findings("d", "document-drafter", drafter_maps, ["Read", "Write"], 4)),
    )
    check(
        "capability: scout without Bash is refused",
        True,
        bool(capability_findings("s", "blast-radius-scout", {}, ["Read", "Grep"], 4)),
    )
    check(
        "capability: scout with a scalar-denied bash is refused",
        True,
        bool(capability_findings("s", "blast-radius-scout", {"bash": "deny"}, ["Bash"], 4)),
    )
    check(
        "capability: scout with an allow-listed bash is clean",
        False,
        bool(capability_findings(
            "s", "blast-radius-scout", {"bash": {"git diff*": "allow", "*": "deny"}}, ["Bash"], 4
        )),
    )
    check(
        "capability: a kind with no requirement is clean",
        False,
        bool(capability_findings("r", "reviewer", {}, ["Read"], 4)),
    )
    check(
        "capability: a file with only a permission map (no tool list) is not refused on tools",
        False,
        bool(capability_findings("d", "document-drafter", drafter_maps, None, 0)),
    )

    ok = all(w == g for _, w, g in cases)
    for name, want, got in cases:
        print(f"{'PASS' if want == got else 'FAIL'}  {name}: want {want}, got {got}")
    print(f"\n{'PASS' if ok else 'FAIL'} — {len(cases)} case(s)")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--agent", metavar="FILE", help="agent file whose maps gate the spawn"
    )
    ap.add_argument(
        "--root",
        default=".",
        help="target worktree the spawn paths resolve against (default: .)",
    )
    ap.add_argument(
        "--test-paths",
        default="",
        help="comma-separated TEST_PATHS to check against the edit map",
    )
    ap.add_argument(
        "--read-paths",
        default="",
        help="comma-separated paths (STYLE_PATHS and kin) to check against the read map",
    )
    ap.add_argument(
        "--expected-lines",
        type=int,
        help="expected deliverable size; warns past the single-edit cap",
    )
    ap.add_argument(
        "--flows",
        type=int,
        help="flows (or criteria groups) the spawn covers; warns when they "
        "outnumber --test-paths — one path per flow is the default",
    )
    ap.add_argument(
        "--host",
        choices=("claude",),
        default=None,
        help="the host the spawn runs under: claude validates the frontmatter tool "
        "list (the default)",
    )
    ap.add_argument(
        "--selftest", action="store_true", help="run the built-in negative controls"
    )
    args = ap.parse_args()

    if args.selftest:
        return selftest()
    if args.agent:
        test_paths = [p for p in args.test_paths.split(",") if p]
        read_paths = [p for p in args.read_paths.split(",") if p]
        if not test_paths and not read_paths:
            print("UNUSABLE  --agent needs --test-paths and/or --read-paths")
            return 2
        return spawn_validation(
            Path(args.agent),
            Path(args.root),
            test_paths,
            read_paths,
            args.expected_lines,
            args.flows,
            args.host,
        )
    repo = Path(__file__).resolve().parent.parent
    return scan(repo / "sub-agents")


if __name__ == "__main__":
    sys.exit(main())
