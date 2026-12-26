#!/usr/bin/env python3
"""The context map: one page of pointers every Phase 7 pass gets, computed once per sweep.

A code reviewer that is handed the repository's documents reads them and has no steps left
for the code; one that is handed nothing never opens them at all (the recorded code-lens
runs made no documentation read and no navigation call). Published review benchmarks say
the same from the other side: context dumped flat into the prompt lowers the hit rate,
context the reviewer can fetch by name raises it. So this script hands over neither
documents nor nothing. For the files a change touched it lists WHERE the knowledge about
them is, each entry small enough to scan and precise enough to open with one tool call:

    diagrams          the architecture diagrams that anchor an element in a scope file
                      (open with `arch_find`, query = the path, diagram = the stem)
    product model     the sections of the product model (the profile's `product_model.path`,
                      else docs/product/model.md) that name a scope path or its directory
                      (open with `doc_section`)
    learned rules     the repository's learned rules tagged for Phase 7 or for every phase,
                      as id and title; the ones that name a scope path are starred
                      (open with `doc_section` and the id)
    review ledger     change requests earlier reviews filed on these paths that were demoted
                      or overruled, so nobody files them again (review_ledger.py, when present)
    mutants           the build log's mutation lines: a surviving or skipped mutant is a line
                      whose behaviour no test pins
    review packet     contract-diff and coupling-delta, when the visual-review graph exists
    facts             per `rf_*.py` producer present beside this script: its summary line, the
                      question sets it is for, and its first locations
    known items       the measured facts `fact_gate.py` holds open: the fix round has them, so no
                      pass files them again

Its first section is the map of the whole change, so a pass on one part knows what the other parts
hold: every shard of the plan with its files, and for each file the added lines and the members
they add or change. Then the other scope files.

It is written once, under `<root>/.agent-staging/review-context/<ID>.md`, and every pass of
every round gets the same path (`CONTEXT_MAP`). A second call with the same scope reuses
the file; it is rebuilt only when the list of scope files or the shard plan changed or
with `--force`. The `Known items` section alone is written again on every call, from what
`fact_gate.py` kept for this commit.

# Usage

    review_context.py --root DIR --dossier PATH --base SHA [--head HEAD]
                      [--scope-file FILE] [--out FILE] [--force] [--log]
    review_context.py --selftest

`--scope-file` is the SCOPE location list (`path :: member (changed)` or `path:line (caller)`
lines); its paths are added to the files `git diff --name-only base..head` names, so the
direct callers are covered too. `--log` appends the summary line to the dossier's
`## Build log`. Prints the summary line only:

    CONTEXT-MAP: <file> — 12 scope files; diagrams 3, product-model 4, rules 42 (5 starred), ledger 2, mutants 1, packet 2, facts 0
    CONTEXT-MAP: <file> — reused (scope unchanged)

Every section that has nothing says why (`none: no docs/architecture directory`), so a
missing source is visible and never reads as "nothing to know". Exit codes: 0 written or
reused, 2 unusable arguments.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS_DIR)

import dossier_edit  # noqa: E402

OUT_REL = os.path.join(".agent-staging", "review-context")
MODEL_REL = os.path.join("docs", "product", "model.md")
RULES_REL = os.path.join("docs", "learned-rules.md")
ARCH_REL = os.path.join("docs", "architecture")
SOURCE_EXT = (".rs", ".py", ".cs", ".ts", ".tsx", ".js", ".go", ".sql", ".sh")
# The pipeline's own records: part of the commit range, never part of what a lens reviews.
PIPELINE_DIRS = (".discovery/", ".agent-staging/", ".agentic/")
MAX_PER_SECTION = 40
HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
RULE_HEADING = re.compile(r"^###\s+(LRN-\d+):\s*(.*\S)\s*$")
PHASES_TAG = re.compile(r"<!--\s*phases:\s*([^>]*?)\s*-->")
SCOPE_LINE = re.compile(r"^\s*[-*]?\s*`?([\w./\-]+\.[A-Za-z0-9]+)`?\s*(?:::|:\d|\s|\()")
MUTANT_LINE = re.compile(r"^- (?:MUTATION|SURVIVED)\b|\bSURVIVED\b|\bmutants? (?:survived|skipped)\b", re.I)


def read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def git(root: str, *args: str) -> str:
    done = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise ValueError("git %s: %s" % (" ".join(args), done.stderr.strip()[:200]))
    return done.stdout


def dossier_id(path: str) -> str:
    """`W-117-some-title.md` -> `W-117`; a name with no such prefix is used whole."""
    name = os.path.splitext(os.path.basename(path))[0]
    match = re.match(r"^([A-Za-z]+-\d+)", name)
    return match.group(1) if match else name


def scope_paths(root: str, base: str, head: str, scope_file: str | None) -> list[str]:
    """The files the change touched plus every path the SCOPE list names, sorted, existing only."""
    paths = {p for p in git(root, "diff", "--name-only", "%s..%s" % (base, head)).splitlines() if p}
    if scope_file:
        for line in read(scope_file).splitlines():
            match = SCOPE_LINE.match(line)
            if match:
                paths.add(match.group(1))
    return sorted(p for p in paths if not p.startswith(PIPELINE_DIRS) and os.path.isfile(os.path.join(root, p)))


def scope_key(paths: list[str]) -> str:
    return hashlib.sha256("\n".join(paths).encode()).hexdigest()[:16]


# Past this many sharded files the map drops the member names, never a file.
MEMBER_FILES = 150
MEMBERS_PER_FILE = 6


def sweep_shards(root: str, base: str, head: str, shards_file: str | None) -> list[list[str]]:
    """The files of each shard: from the sweep's plan file (SHARDS_FILE, else the one Phase 7 writes), else the
    partition `review_shards.py` would make."""
    import review_shards
    for path in (shards_file, os.path.join(root, ".agent-staging", "reviews", "shards.json")):
        if not path or not os.path.isfile(path):
            continue
        try:
            plan = json.loads(read(path))
            if "key" not in plan:  # a delta plan holds a part of the change
                return [[str(f["path"]) for f in shard["files"]] for shard in plan["shards"]]
        except (ValueError, KeyError, TypeError):
            continue
    changed = review_shards.numstat(root, base, head)
    kept = {p: max(n, 0) for p, n in changed.items() if not review_shards.left_out_reason(p, n)}
    lines, files = review_shards.limits(root, None, None)
    return review_shards.partition(kept, files, lines)


def changed_members(root: str, head: str, path: str, lines: set[int]) -> list[str]:
    """The innermost items of PATH at HEAD that hold an added line; [] for a file no parser reads."""
    import code_nav
    import rf_observables
    if os.path.splitext(path)[1].lower() not in rf_observables.EXTS:
        return []
    try:
        lang, source, items = rf_observables.parse_text(path, git(root, "show", "%s:%s" % (head, path))[:code_nav.MAX_FILE_BYTES])
    except (ValueError, code_nav.Unusable, SyntaxError, IndexError, RecursionError):
        return []

    def walk(found: list) -> list[str]:
        out: list[str] = []
        for item in found:
            span = range(source.line(item.head), source.line(max(item.end - 1, item.head)) + 1)
            if lines.isdisjoint(span):
                continue
            out += walk(item.children) or [item.qname]
        return out

    return list(dict.fromkeys(walk(items)))


def change_map(root: str, base: str, head: str, shards_file: str | None) -> tuple[list[str], set[str]]:
    """(one row per sharded file: shard, path, added lines, members; the sharded paths)."""
    import review_signals
    shards = sweep_shards(root, base, head, shards_file)
    _paths, added = review_signals.added_lines(root, base, head)
    total = sum(len(group) for group in shards)
    rows = []
    for n, group in enumerate(shards, 1):
        for path in group:
            lines = added.get(path, set())
            names = changed_members(root, head, path, lines) if lines and total <= MEMBER_FILES else []
            shown = ", ".join(names[:MEMBERS_PER_FILE]) + (" (+%d)" % (len(names) - MEMBERS_PER_FILE) if len(names) > MEMBERS_PER_FILE else "")
            rows.append("s%d %s +%d%s%s" % (n, path, len(lines), " lines %s" % spans(lines) if lines else "",
                                            ": " + shown if shown else ""))
    return rows, {path for group in shards for path in group}


def spans(numbers: set[int], limit: int = 6) -> str:
    """`12-40,88`: the numbers as ranges, the first LIMIT shown."""
    out: list[list[int]] = []
    for n in sorted(numbers):
        if out and n - out[-1][1] <= 4:
            out[-1][1] = n
        else:
            out.append([n, n])
    shown = ",".join(str(a) if a == b else "%d-%d" % (a, b) for a, b in out[:limit])
    return shown + (",+%d more" % (len(out) - limit) if len(out) > limit else "")


def needles(paths: list[str]) -> dict[str, str]:
    """What a document must contain to count as naming a scope file: the path itself, or its
    directory when that is at least two components deep (`crates/harness/src/`), each mapped
    to the scope path it stands for. A one-component directory (`src/`) names everything."""
    out: dict[str, str] = {}
    for path in paths:
        if not path.endswith(SOURCE_EXT):
            continue
        out.setdefault(path, path)
        directory = os.path.dirname(path)
        if directory.count("/") >= 1:
            out.setdefault(directory + "/", path)
    return out


def hits(text: str, wanted: dict[str, str]) -> list[str]:
    """The scope paths `text` names, by full path or by directory."""
    return sorted({wanted[n] for n in wanted if n in text})


def more(rows: list[str], cap: int = MAX_PER_SECTION) -> list[str]:
    return rows if len(rows) <= cap else rows[:cap] + ["... %d more" % (len(rows) - cap)]


# ------------------------------------------------------------------------------------ sections


def diagrams(root: str, wanted: dict[str, str]) -> tuple[list[str], int]:
    directory = os.path.join(root, ARCH_REL)
    if not os.path.isdir(directory):
        return ["none: no %s directory" % ARCH_REL], 0
    stems: dict[str, set[str]] = {}
    for path in sorted(glob.glob(os.path.join(directory, "*.json")) + glob.glob(os.path.join(directory, "*.md"))):
        found = hits(read(path), wanted)
        if found:
            stems.setdefault(os.path.splitext(os.path.basename(path))[0], set()).update(found)
    if not stems:
        return ["none: no diagram anchors a scope file"], 0
    rows = ["%s — %s" % (stem, ", ".join(sorted(found)[:4]) + (" (+%d)" % (len(found) - 4) if len(found) > 4 else ""))
            for stem, found in sorted(stems.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
    return more(rows), len(stems)


def md_sections(text: str, levels: tuple[int, ...], own: bool = False) -> list[tuple[str, int, int, str]]:
    """(heading text, first line, last line, body) of every heading of the given levels; a
    section runs to the next heading of the same or a higher level, or with `own` to the
    next heading of any level (its own text, without its sub-sections)."""
    lines = text.splitlines()
    heads = [(i, len(m.group(1)), m.group(2)) for i, line in enumerate(lines) for m in [HEADING.match(line)] if m]
    out = []
    for k, (i, level, title) in enumerate(heads):
        if level not in levels:
            continue
        end = next((j for j, lv, _ in heads[k + 1:] if own or lv <= level), len(lines))
        out.append((title, i + 1, end, "\n".join(lines[i:end])))
    return out


def model_rel(root: str) -> str:
    """The product model's path: the repository profile's `product_model.path`, else the default."""
    try:
        import repo_profile
        return repo_profile.get(root, "product_model.path") or MODEL_REL
    except Exception:  # no profile, or one that does not load: validate_pipeline reports that elsewhere
        return MODEL_REL


def product_model(root: str, wanted: dict[str, str], ident: str) -> tuple[list[str], int]:
    MODEL_REL = model_rel(root)
    path = os.path.join(root, MODEL_REL)
    if not os.path.isfile(path):
        return ["none: no %s" % MODEL_REL], 0
    rows = []
    for title, first, last, body in md_sections(read(path), (2, 3), own=True):
        found = hits(body, wanted)
        named = re.search(r"\b%s\b" % re.escape(ident), body) is not None
        if found or named:
            why = ", ".join(found[:3]) + (" (+%d)" % (len(found) - 3) if len(found) > 3 else "")
            rows.append((len(found) + (5 if named else 0),
                         "%s:%d-%d  %s — %s" % (MODEL_REL, first, last, title[:80], why or "names %s" % ident)))
    if not rows:
        return ["none: no section of %s names a scope file (read its `## Product rules` when the change is user-visible)" % MODEL_REL], 0
    rows.sort(key=lambda r: -r[0])
    return more([r[1] for r in rows], 12), len(rows)


def learned_rules(root: str, wanted: dict[str, str]) -> tuple[list[str], int, int]:
    path = os.path.join(root, RULES_REL)
    if not os.path.isfile(path):
        return ["none: no %s" % RULES_REL], 0, 0
    starred, plain = [], []
    for title, _, _, body in md_sections(read(path), (3,)):
        head = RULE_HEADING.match("### " + title)
        tag = PHASES_TAG.search(body)
        if not head or not tag:
            continue
        phases = {p.strip() for p in tag.group(1).split(",")}
        if not phases & {"7", "all"}:
            continue
        if re.search(r"\b(superseded|retired)\b", body.splitlines()[min(2, len(body.splitlines()) - 1)], re.I):
            continue
        row = "%s  %s" % (head.group(1), head.group(2)[:90])
        (starred if hits(body, wanted) else plain).append(row)
    if not starred and not plain:
        return ["none: no rule in %s is tagged for Phase 7 or for every phase" % RULES_REL], 0, 0
    return ["* " + r for r in starred] + ["  " + r for r in plain], len(starred) + len(plain), len(starred)


def ledger(root: str, paths: list[str]) -> tuple[list[str], int]:
    script = os.path.join(SCRIPTS_DIR, "review_ledger.py")
    if not os.path.isfile(script):
        return ["none: review_ledger.py is not installed"], 0
    source = [p for p in paths if p.endswith(SOURCE_EXT)]
    if not source:
        return ["none: no source file in scope"], 0
    done = subprocess.run([sys.executable, script, "for-paths", "--root", root, "--paths", *source],
                          capture_output=True, text=True, timeout=120)
    lines = [l for l in done.stdout.splitlines() if l.strip()]
    if done.returncode != 0 or not lines:
        return ["none: review_ledger.py for-paths failed (%s)" % (done.stderr.strip()[:120] or "exit %d" % done.returncode)], 0
    count = re.search(r"REVIEW-LEDGER: (\d+) entries", lines[-1])
    return more(lines), int(count.group(1)) if count else 0


def mutants(dossier_text: str) -> tuple[list[str], int]:
    start = re.search(r"^## Build log\s*$", dossier_text, re.MULTILINE)
    if not start:
        return ["none: the dossier has no build log"], 0
    rows = [line[2:][:300] for line in dossier_text[start.end():].splitlines()
            if line.startswith("- ") and MUTANT_LINE.search(line)]
    if not rows:
        return ["none: the build log has no mutation line (the Phase 6 mutation check did not run or logged nothing)"], 0
    return more(rows, 12), len(rows)


def packet(root: str, ident: str, base: str, head: str, out_dir: str) -> tuple[list[str], int]:
    try:
        import review_packet
    except ImportError:
        return ["none: review_packet.py is not installed"], 0
    target = os.path.join(out_dir, ident + ".packet")
    results = review_packet.run(root, ident, ["contract-diff", "coupling-delta"], base, head, target)
    rows, written = [], 0
    for name, data in results.items():
        line = review_packet.receipt(name, data).replace("REVIEW-PACKET: ", "")
        if "skipped" in data:
            rows.append(line)
        else:
            written += 1
            rows.append("%s — %s" % (os.path.join(target, name + ".json"), line))
    return rows, written


# (script, extra arguments, the question sets the fact is for, takes a range)
PRODUCERS = (
    ("rf_contract_drift.py", [], "correctness, architecture", False),
    ("rf_coverage.py", [], "correctness", True),
    ("rf_lint.py", ["--group", "correctness"], "correctness", True),
    ("rf_lint.py", ["--group", "perf"], "performance", True),
    ("rf_lint.py", ["--group", "complexity"], "performance, style", True),
    ("rf_lint.py", ["--group", "style"], "style", True),
    ("rf_observables.py", [], "style, architecture", True),
    ("rf_duplicates.py", [], "architecture, simplicity", True),
    ("rf_twins.py", [], "architecture, simplicity", True),
    ("rf_value_sets.py", [], "architecture, simplicity", True),
    ("rf_suppressions.py", [], "architecture, security", True),
    ("rf_dependencies.py", [], "simplicity, security", True),
    ("rf_cochange.py", [], "architecture, simplicity", True),
)
FACT_ROWS = 12


def facts(root: str, base: str, head: str, dossier: str | None = None) -> tuple[list[str], int]:
    """Per rf_*.py producer installed: its summary line, tagged with the question sets it is for,
    then its first FACT_ROWS locations. A producer that cannot run says so; none blocks."""
    if not glob.glob(os.path.join(SCRIPTS_DIR, "rf_*.py")):
        return ["none: no rf_*.py producer is installed"], 0
    rows: list[str] = []
    count = 0
    for name, extra, lens, ranged in PRODUCERS:
        script = os.path.join(SCRIPTS_DIR, name)
        if not os.path.isfile(script):
            continue
        if not ranged and not dossier:
            continue
        where = ["--base", base, "--head", head] if ranged else ["--dossier", dossier or ""]
        label = name[3:-3] + ("".join(" " + e for e in extra[1:]) if extra else "")
        try:
            done = subprocess.run([sys.executable, script, "--root", root, *where, "--max", str(FACT_ROWS), *extra],
                                  capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            rows.append("[%s] %s: timed out after 300 s" % (lens, label))
            continue
        lines = [l for l in done.stdout.splitlines() if l.strip()]
        if not lines:
            rows.append("[%s] %s: no output (exit %d) %s" % (lens, label, done.returncode, done.stderr.strip()[:160]))
            continue
        count += 1
        rows.append("[%s] %s%s" % (lens, "(group %s) " % extra[1] if extra else "", lines[-1][:400]))
        rows.extend("  " + l[:300] for l in lines[:-1])
    return rows, count


def known_items(root: str, base: str, head: str, dossier: str) -> list[str]:
    """The open measured facts of `fact_gate.py`, one row each: what its last run on this commit kept, else a run
    now, kept for the next pass. What a reviewer or the build log raised stays out."""
    try:
        import fact_gate
        sha = git(root, "rev-parse", head).strip()
        try:
            kept = json.loads(read(fact_gate.known_file(root, dossier)))
        except (OSError, ValueError):
            kept = {}
        if kept.get("head") != sha:
            res = fact_gate.judge(root, base, head, read(dossier))
            fact_gate.save_known(root, dossier, head, res)
            kept = {"rows": fact_gate.known_rows(res)}
    except Exception as err:
        return ["not measured: %s: %s" % (type(err).__name__, str(err)[:160])]
    return more(kept["rows"]) if kept["rows"] else ["none"]


def block(title: str, how: str, rows: list[str]) -> str:
    return "## %s\n\n%s\n\n%s\n" % (title, how, "\n".join("- " + r if not r.startswith(("* ", "  ")) else r for r in rows))


KNOWN_HEADING = "## Known items"


def known_block(rows: list[str]) -> str:
    return block(KNOWN_HEADING[3:], "Scripts found these and the build answers each: do not report one again.", rows)


# ------------------------------------------------------------------------------------ assembly


def build(root: str, dossier: str, base: str, head: str, scope_file: str | None, out: str | None,
          force: bool = False, shards_file: str | None = None) -> tuple[str, str]:
    """Write (or reuse) the map; returns (path, summary line)."""
    root = os.path.abspath(root)
    ident = dossier_id(dossier)
    # After a mid-run sync, measure from the sync commit: the target's merged files are not this change.
    import review_signals
    base = review_signals.change_base(root, base, head, read(dossier) if os.path.isfile(dossier) else "")
    path = out or os.path.join(root, OUT_REL, ident + ".md")
    out_dir = os.path.dirname(os.path.abspath(path))  # the packet files sit beside the map
    paths = scope_paths(root, base, head, scope_file)
    mapped, sharded = change_map(root, base, head, shards_file)
    key = scope_key(paths + [row.split(" ", 2)[0] + " " + row.split(" ", 2)[1] for row in mapped])
    if not force and os.path.isfile(path) and ("<!-- scope: %s -->" % key) in read(path)[:400]:
        # Every round has other open facts, so this section alone is written again. Several passes compose at once.
        old = read(path)
        new = old.split("\n" + KNOWN_HEADING + "\n")[0] + "\n" + known_block(known_items(root, base, head, dossier))
        if new != old:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=out_dir, delete=False) as fh:
                fh.write(new)
            os.replace(fh.name, path)
        return path, "CONTEXT-MAP: %s — reused (scope unchanged)" % os.path.relpath(path, root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wanted = needles(paths)
    d_rows, d_n = diagrams(root, wanted)
    m_rows, m_n = product_model(root, wanted, ident)
    r_rows, r_n, r_star = learned_rules(root, wanted)
    l_rows, l_n = ledger(root, paths)
    u_rows, u_n = mutants(read(dossier))
    p_rows, p_n = packet(root, ident, base, head, out_dir)
    f_rows, f_n = facts(root, base, head, dossier)
    k_rows = known_items(root, base, head, dossier)

    text = "\n".join([
        "# Context map — %s" % ident,
        "<!-- scope: %s -->" % key,
        "",
        "Pointers, not documents: where the knowledge about this change's files is. Open an entry when a",
        "finding depends on it; cite what you opened. Nothing here is a finding, and a location outside",
        "`SCOPE` stays out of scope.",
        "",
        block("Scope files (%d)" % len(paths), "The map of the whole change: each file under its shard (`s<n>`), with its added "
              "lines and the members they add or change. Open any of them. A file with no shard (a test, a document, a caller "
              "`SCOPE` names) is listed last.", mapped + more([p for p in paths if p not in sharded])),
        block("Architecture diagrams", "Open with `arch_find` (query: the path or a symbol; diagram: the stem). "
              "A diagram shows the boundary and the call order a change must keep.", d_rows),
        block("Product model", "Open with `doc_section` on the path and the heading. The product's concepts, "
              "scenarios and rules: what a user or an operator is promised.", m_rows),
        block("Learned rules", "Open with `doc_section` on `%s` and the id. Rules this repository learned the hard way, "
              "tagged for review; `*` marks a rule that names a scope file. Cite a rule the way you cite a standard." % RULES_REL,
              r_rows),
        block("Review ledger", "Change requests earlier reviews filed on these paths that were demoted or overruled. "
              "Do not file one again unless the code changed in a way that answers the ruling; say so when you do.", l_rows),
        block("Mutants", "From the Phase 6 mutation check. A surviving or skipped mutant is behaviour no test pins.", u_rows),
        block("Review packet", "Mechanical facts from the change's graph: public signature changes and new dependencies. "
              "Read the JSON file with a line limit.", p_rows),
        block("Facts", "What the build measured on this change, each tagged with the question sets it is for: read the ones tagged with a set of yours (`QUESTION_SETS`). Each is a place to look, never a finding. A line that says no data or skipped means that check did not run, not that the code is clean.", f_rows),
        known_block(k_rows),
    ])
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    summary = ("CONTEXT-MAP: %s — %d scope files; diagrams %d, product-model %d, rules %d (%d starred), ledger %d, "
               "mutants %d, packet %d, facts %d%s" % (os.path.relpath(path, root), len(paths), d_n, m_n, r_n, r_star, l_n, u_n, p_n, f_n,
                                                      "; coverage: no data found" if any("no coverage data" in r for r in f_rows) else ""))
    return path, summary


def append_log(dossier: str, line: str) -> None:
    with dossier_edit.locked(dossier):
        text = read(dossier)
        if "## Build log" not in text:
            raise ValueError("%s has no `## Build log` section" % dossier)
        with open(dossier, "w", encoding="utf-8") as fh:
            fh.write(text.rstrip("\n") + "\n- " + line + "\n")


# ------------------------------------------------------------------------------------ selftest


def selftest() -> int:
    failures = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        print("%s  %s%s" % ("PASS" if ok else "FAIL", name, "" if ok else "  — " + detail[:300]))
        failures += 0 if ok else 1

    with tempfile.TemporaryDirectory() as td:
        def w(rel: str, text: str) -> None:
            full = os.path.join(td, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)

        def g(*args: str) -> str:
            return git(td, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args)

        g("init", "-q")
        w("crates/core/src/retry.rs", "pub fn retry() {}\n")
        w("crates/core/src/other.rs", "pub fn other() {}\n")
        w("docs/architecture/seq-retry.json", json.dumps({"nodes": [{"id": "n1", "evidence": ["crates/core/src/retry.rs:1"]}]}))
        w("docs/architecture/c1-context.json", json.dumps({"nodes": [{"id": "n1", "evidence": ["web/app.ts:1"]}]}))
        w("docs/product/model.md", "# Product model\n\n## Concepts\n\n### Retries (paths under crates/core/src/)\n\nA retry is bounded.\n\n"
          "### Billing\n\nNothing about the code.\n\n## Product rules\n\nNo rule.\n")
        w("docs/learned-rules.md", "# Rules\n\n### LRN-0001: Bound every retry\n<!-- phases: 4, 7 -->\n**must have** — see crates/core/src/retry.rs\n\n"
          "### LRN-0002: Name the worktree\n<!-- phases: 4 -->\n**must have** — x\n\n"
          "### LRN-0003: Never log a secret\n<!-- phases: all -->\n**must have** — everywhere\n")
        w(".discovery/dossiers/W-001-retry.md", "---\nid: W-001\n---\n## Problem\n\nx\n\n## Build log\n\n- SUITE: green\n"
          "- MUTATION: 4 killed, M3 SURVIVED at crates/core/src/retry.rs:1\n")
        g("add", "-A")
        g("commit", "-q", "-m", "base")
        base = g("rev-parse", "HEAD").strip()
        w("crates/core/src/retry.rs", "pub fn retry() { loop {} }\n")
        g("add", "-A")
        g("commit", "-q", "-m", "change")
        dossier = os.path.join(td, ".discovery/dossiers/W-001-retry.md")

        path, summary = build(td, dossier, base, "HEAD", None, None)
        text = read(path)
        check("the map is written under .agent-staging/review-context", path.endswith(os.path.join(OUT_REL, "W-001.md")), path)
        check("the summary counts each section", "1 scope files; diagrams 1, product-model 1, rules 2 (1 starred)" in summary
              and "mutants 1" in summary, summary)
        check("only the diagram that anchors a scope file is listed", "seq-retry — crates/core/src/retry.rs" in text and "c1-context" not in text, text)
        check("a product-model section is matched by directory", "Retries (paths under crates/core/src/)" in text and "Billing" not in text, text)
        check("phase-7 and all-phase rules are listed, the scope one starred",
              "* LRN-0001  Bound every retry" in text and "  LRN-0003  Never log a secret" in text and "LRN-0002" not in text, text)
        check("the map lists each file under its shard with its added lines and changed members",
              "- s1 crates/core/src/retry.rs +1 lines 1: retry" in text, text)
        check("the mutation line is carried without the rest of the build log", "M3 SURVIVED" in text and "SUITE: green" not in text, text)
        check("the known items section is written", "## Known items" in text and "not measured" not in text.split("## Known items")[1], text)
        check("a missing source says why", "review_ledger.py is not installed" in text or "REVIEW-LEDGER" in text, text)
        import fact_gate
        kept = fact_gate.known_file(td, dossier)
        with open(kept, "w", encoding="utf-8") as fh:
            json.dump({"head": g("rev-parse", "HEAD").strip(), "rows": ["twin  a.rs:1  the round's own item"]}, fh)
        _again, said = build(td, dossier, base, "HEAD", None, None)
        now = read(path)
        check("a reused map lists the known items of the current run, once, and keeps the other sections",
              "reused" in said and "the round's own item" in now and now.count("## Known items") == 1 and "## Facts" in now, now)
        check("the packet section reports a skip, never a crash", "contract-diff.json skipped" in text or "contract-diff.json " in text, text)

        _, again = build(td, dossier, base, "HEAD", None, None)
        check("an unchanged scope reuses the file", again.endswith("reused (scope unchanged)"), again)
        scope = os.path.join(td, "scope.txt")
        with open(scope, "w", encoding="utf-8") as fh:
            fh.write("crates/core/src/retry.rs :: retry (changed)\n- crates/core/src/other.rs:1 (caller)\nnot/there.rs :: f (caller)\n")
        _, wider = build(td, dossier, base, "HEAD", scope, None)
        check("a wider scope rebuilds, and a path that does not exist is dropped", "2 scope files" in wider, wider)
        check("needles skip a one-component directory", "src/" not in needles(["src/a.rs"]) and "a/b/" in needles(["a/b/c.rs"]))
        append_log(dossier, summary)
        check("--log appends the summary to the build log", read(dossier).rstrip().endswith(summary))

        os.remove(os.path.join(td, "docs/learned-rules.md"))
        _, bare = build(td, dossier, base, "HEAD", None, None, force=True)
        check("a repository with no learned rules still gets a map", "rules 0 (0 starred)" in bare
              and "none: no docs/learned-rules.md" in read(path), bare)
    print("selftest: %s" % ("PASS" if not failures else "%d FAILED" % failures))
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write the Phase 7 context map for one dossier.")
    ap.add_argument("--root", default=".")
    ap.add_argument("--dossier")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--scope-file")
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--log", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.dossier or not args.base:
        ap.print_usage(sys.stderr)
        print("review_context.py: --dossier and --base are required", file=sys.stderr)
        return 2
    try:
        _, summary = build(args.root, args.dossier, args.base, args.head, args.scope_file, args.out, args.force)
        if args.log and not summary.endswith("reused (scope unchanged)"):
            append_log(args.dossier, summary)
    except (OSError, ValueError) as err:
        print("review_context.py: %s" % err, file=sys.stderr)
        return 2
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
