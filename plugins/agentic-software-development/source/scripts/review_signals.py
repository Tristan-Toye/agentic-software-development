#!/usr/bin/env python3
"""Mark the changed lines a Phase 7 reviewer should look at for failure handling, logging and security.

The reviewer has one pass, spent on what `SCOPE` names. Three questions it is worst at
finding unaided are shapes a pattern can point at: an error that is swallowed or loses its
cause, an external call with no timeout, a retry loop with no bound, a log line that tells an
operator nothing (or tells an attacker a secret), and a change that reaches a trust boundary
at all. This script finds those shapes on the lines a build added between `--base` and
`--head`, and reports each as a location (`path:line`, the line as it reads now). A marker
is a reason to look, never a verdict: the reviewer judges it, and an unjudged marker is not
a change request.

# Usage

    review_signals.py --root DIR --base SHA [--head HEAD] [--max N=40] [--field] [--log DOSSIER]
    review_signals.py --selftest

Prints one line per marker, `path:line  <group>/<kind>  <the line, cut at 120 chars>`, at
most `--max` of them (the rest are counted on a `... <n> more` line, never dropped
silently), then three summary lines for the build log:

    FAILURE-SIGNALS: <n> markers in <k> files (swallow 2, timeout 1) | none in <m> files
    LOG-SIGNALS: <n> markers in <k> files (bare-log 1) | none in <m> files
    SECURITY-TRIGGERS: secrets 2 (deploy/secrets/a.sh, ...), ci 1 (...) | none

With `--log`, the range starts at the build log's newest `SYNC: merged <target>@<sha>` commit
when one lies between `--base` and `--head` (`change_base`): from the older base the range also
holds the target's merged changes. The other scripts that read the dossier share that rule.

`--field` prints the same as one `SIGNALS: |` payload block (`compose_payloads.py --review-base
SHA` runs this itself, for one review shard). The reviewer's `security` question set is due on a
shard when the `SECURITY-TRIGGERS` line names a category there (`security_hits`); a
`secret-in-log` marker is a `secrets` trigger.

# Kinds

Scanned: source files the build added or changed (Rust, Python, shell, Go, TypeScript and
JavaScript: `.ts .tsx .mts .cts .js .jsx .mjs .cjs`) and its image build files (`Dockerfile*`,
`Containerfile*`, `*.dockerfile`), outside tests (`tests/`, `test/`, `testing/`, `test-support/`,
`__tests__/`, `__mocks__/`, `e2e/`, `spec/`, `*_test.*`, `test_*.py`, `*.spec.*`, `*.test.*`,
`*.stories.*`), on added lines only. Comment lines are skipped and string literals are
blanked before a code pattern is matched. When no changed file is of a kind this script
reads, the two signal lines say `not measured` and name the extensions it saw: a blind run
never reads as a clean one.

failure/
- `swallow` — an error dropped on the floor: Rust `let _ = call(..)`, `.ok();`,
  `Err(_) =>` into anything but another `Err`, `.unwrap_or_default()` on a call; Python a bare `except:`, an `except` whose
  body is `pass` or `...`, `contextlib.suppress(`; shell `|| true`; TypeScript a `catch` block
  that neither throws nor names the error it caught (`catch {` included), and
  `.catch(() => null)` (or `undefined`, `{}`, `[]`, `false`). `rf_error_paths.py` gives the TypeScript and
  JavaScript markers to `fact_gate.py`, which holds them (kind `swallowed-error`).
- `cause-dropped` — an error converted with its cause thrown away: Rust `map_err(|_|`,
  `Err(_) => Err(..)`,
  Python `raise ... from None` (a plain `raise` inside `except` keeps the cause); TypeScript a
  `catch` block that throws without naming the caught error and without `cause`.
- `timeout` — an external call with no bound: `reqwest::Client::new()`, `reqwest::get(`,
  `TcpStream::connect(` outside `timeout(`, Python `requests.<verb>(` or `urlopen(` without
  `timeout=`, `subprocess.run/check_output/check_call(` without `timeout=`, `curl` without
  `--max-time`/`-m`; TypeScript `fetch(` whose call names no `signal`, `timeout` or abort
  (a call that passes its options as one variable is not marked: they are elsewhere).
- `retry` — a `loop {` / `while True:` / `while true` / `while (true)` / `for (;;)` whose next
  20 lines retry (`retry`, `backoff`, `attempt`) with no bound in sight (`max`, `limit`,
  `attempts <`, `for _ in`).

logging/
- `print-log` — `println!`/`eprintln!` in library code (not `src/bin/`, `main.rs`,
  `build.rs`), or `print(` in a Python module that imports `logging`, or `console.log/info/debug(`
  in TypeScript outside `scripts/`, `bin/`, `tools/` and `cli/`.
- `bare-log` — an `error`/`warn` log call whose whole argument list is one literal: no
  field, no placeholder, nothing an operator can act on.
- `error-not-logged` — an `error`/`warn` log inside an `Err(e)` arm, an `except ... as
  e:` block or a `catch (e)` block that never names the error.
- `secret-in-log` — a log or print call that names a secret-looking identifier
  (`token`, `secret`, `password`, `api_key`, `credential`, `private_key`, `bearer`) and no
  redaction (`redact`, `mask`, `len()`, `is_some`, `is_empty`).

security/ (by path, plus the content kinds)
- `secrets`, `auth`, `ci`, `infra`, `deps`, `migrations` — a changed path that matches the
  category's globs (below), after the repo's own table.
- `exec` — a process or shell started from code: `Command::new(`, `subprocess.run(`
  (and `Popen`/`call`/`check_*`),
  `os.system(`, `sh -c`, `eval `; TypeScript `execSync(`/`spawnSync(`, `exec(`/`spawn(` in a
  file that imports `child_process`, `eval(`, `new Function(`.
- `sql` — SQL built by formatting: `format!(`, an f-string, `%` or `.format(` on a line
  holding SELECT/INSERT/UPDATE/DELETE; TypeScript a template literal with `${` on such a line
  that is not a tagged `sql` template, and `sql.raw(`, `$queryRawUnsafe(`, `.unsafe(`.
- `html` — markup built from a value: `dangerouslySetInnerHTML`, `.innerHTML =`,
  `.outerHTML =`, `insertAdjacentHTML(`, `document.write(`.
- `token-decode` — a signed token read without its signature check: `decodeJwt(`,
  `jwtDecode(`, `jwt.decode(` (TypeScript), or a base64url decode (`"base64url"`, `atob(`) in a
  file that splits a value on `"."`.
- `fast-hash` — a fast unsalted hash next to a short secret: `createHash("md5"|"sha1"|
  "sha256"|"sha512")` or `hashlib.<the same>(` with `password`, `passcode`, `pin`, `otp` or
  `code` on the line or the two lines around it.
- `supply-chain` — an image build that installs what no lockfile pins or runs what it just
  downloaded: `npm install` (not `npm ci`), `pnpm install`/`yarn install` without
  `--frozen-lockfile`/`--immutable`, `pip install` of a bare name, `curl`/`wget` piped into a
  shell, `FROM <image>:latest` or with no tag.

Documentation (`*.md`, `*.pdf`, `docs/`, `.discovery/`) and test paths never trigger a
security category: a doc or a test about secrets is not a trust boundary. `*token*` is
deliberately not an `auth` glob (an LLM codebase counts tokens everywhere); a repo whose
tokens are credentials adds it in its table.

# The repo's trigger table

`.review-triggers.md` at the root of `--root`, a Markdown table: every row is
`| glob | category | why |`. A row adds its glob to the category; category `exempt`
removes every path the glob matches from all categories. A glob is an `fnmatch` pattern
on the repo-relative path (`*` crosses `/`). A row with an empty `why` is refused: the
table records rulings, and a ruling has a reason.

Exit codes: 0 the report printed (markers or none); 2 unusable input (not a git
repository, an unknown base, a table row without a reason).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import io
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict

TS_EXT = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
SOURCE_EXT = {".rs", ".py", ".sh", ".bash", ".go", *TS_EXT}
BUILD_FILE = re.compile(r"(^|/)(Dockerfile|Containerfile)[^/]*$|\.dockerfile$", re.I)
TEST_PATH = re.compile(r"(^|/)(tests?|testing|test-support|test_support|spec|__tests__|__mocks__|e2e)/|_test\.[a-z]+$"
                       r"|(^|/)test_[^/]*\.py$|\.(spec|test|stories)\.[a-z]+$")
STORY_PATH = re.compile(r"\.stories\.[a-z]+$")


def moves_with_tests(path: str) -> bool:
    """True for a file the stacked tests PR takes: every `TEST_PATH` file except a story. A story is not production
    code (no size and no signal counts it), and it stays with the screen it shows: the visual checks read it there."""
    return bool(TEST_PATH.search(path)) and not STORY_PATH.search(path)


SCRIPT_PATH = re.compile(r"(^|/)(scripts?|bin|tools|cli)/")
DOC_PATH = re.compile(r"\.(md|pdf|txt|rst)$|(^|/)(docs|\.discovery|\.agent-staging)/")
BIN_PATH = re.compile(r"(^|/)src/bin/|(^|/)(main|build)\.rs$")

SECURITY_GLOBS: dict[str, list[str]] = {
    "secrets": ["*secret*", "*.sops.*", ".sops.yaml", "*vault*", "*openbao*", "*.pem", "*.key",
                ".env*", "*/.env*", "*credential*", "*keyring*"],
    "auth": ["*auth*", "*session*", "*permission*", "*acl*", "*rbac*", "*policy*",
             "*login*", "*jwt*", "*nkey*"],
    "ci": [".github/workflows/*", ".gitlab-ci.yml", "Jenkinsfile", "*/Jenkinsfile", "lefthook.yml",
           ".pre-commit-config.yaml", "bitbucket-pipelines.yml"],
    "infra": ["*.tf", "*.tfvars", "*Dockerfile*", "*compose*.yml", "*compose*.yaml", "deploy/*",
              "infra/*", "*/k8s/*", "*/helm/*"],
    "deps": ["Cargo.toml", "*/Cargo.toml", "Cargo.lock", "package.json", "*/package.json",
             "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "requirements*.txt",
             "pyproject.toml", "poetry.lock", "uv.lock", "go.mod", "go.sum", "deny.toml"],
    "migrations": ["*/migrations/*", "*.sql"],
}
TABLE = ".review-triggers.md"

SECRET_WORD = re.compile(r"\b\w*(token|secret|password|passwd|api_?key|credential|private_key|bearer)\w*\b", re.I)
REDACTED = re.compile(r"redact|mask|\.len\(\)|len\(|is_some|is_none|is_empty|\bhash", re.I)
RUST_LOG = re.compile(r"\b(?:tracing::|log::)?(error|warn|info|debug|trace)!\s*\(")
PY_LOG = re.compile(r"\b(?:log|logger|logging|LOG|_log|_logger)\.(error|warning|warn|exception|info|debug|critical)\s*\(")
PRINT_RS = re.compile(r"\b(e?println)!\s*\(")
PRINT_PY = re.compile(r"(?<![\w.])print\s*\(")
TS_LOG = re.compile(r"\b(?:console|log|logger|this\.log|this\.logger)\.(error|warn|fatal|info|debug|trace)\s*\(")
PRINT_TS = re.compile(r"\bconsole\.(log|info|debug)\s*\(")
TS_CATCH = re.compile(r"\bcatch\s*(?:\(\s*(\w+)[^)]*\))?\s*\{")
TS_CATCH_DEFAULT = re.compile(r"\.catch\(\s*(?:\(\s*\w*\s*\)|\w+)\s*(?::\s*[\w<>\[\]| ]+?)?\s*=>\s*"
                              r"(?:\{\s*\}|undefined|null|void 0|\[\]|false|\"\"|''|0)\s*\)")
SHORT_SECRET = re.compile(r"password|passcode|\bpin\b|otp|\bcode\b", re.I)


def blank_strings(line: str) -> str:
    """String literals emptied, so a word inside a message is not code."""
    out = re.sub(r'r#*"[^"]*"#*', '""', line)
    out = re.sub(r'"(?:\\.|[^"\\])*"', '""', out)
    return re.sub(r"'(?:\\.|[^'\\])*'", "''", out)


def is_comment(line: str, ext: str) -> bool:
    s = line.lstrip()
    if ext in (".rs", ".go") or ext in TS_EXT:
        return s.startswith("//") or s.startswith("*") or s.startswith("/*")
    return s.startswith("#")


def scannable(path: str) -> bool:
    """A file this script has patterns for: source by extension, or an image build file."""
    return os.path.splitext(path)[1] in SOURCE_EXT or BUILD_FILE.search(path) is not None


def block_after(lines: list[str], i: int, col: int, limit: int = 40) -> str | None:
    """The `{...}` block whose brace opens at lines[i][col], strings blanked and `//` comments
    cut, without its braces; None when it does not close within `limit` lines."""
    depth, parts = 0, []
    for k, line in enumerate(lines[i:i + limit]):
        code = re.sub(r"//.*$", "", blank_strings(line))
        seg = code[col:] if k == 0 else code
        for j, c in enumerate(seg):
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    parts.append(seg[:j])
                    return "\n".join(parts)[1:]
        parts.append(seg)
    return None


def call_text(lines: list[str], i: int, limit: int = 15) -> str:
    """The call starting on line i, joined until its parentheses balance."""
    depth, parts = 0, []
    for line in lines[i:i + limit]:
        parts.append(line)
        depth += line.count("(") - line.count(")")
        if depth <= 0:
            break
    return " ".join(p.strip() for p in parts)


def log_args(call: str) -> str:
    start = call.find("(")
    return call[start + 1: call.rfind(")")] if start >= 0 else ""


def error_bound_above(lines: list[str], i: int, ext: str) -> str | None:
    """The error variable an enclosing `Err(e)` arm or `except ... as e:` binds, if one
    sits within 6 lines above."""
    for line in reversed(lines[max(0, i - 6):i]):
        if ext == ".rs":
            m = re.search(r"Err\((\w+)\)", line)
        elif ext in TS_EXT:
            m = re.search(r"\bcatch\s*\(\s*(\w+)", line)
        else:
            m = re.search(r"except\b.*\bas\s+(\w+)\s*:", line)
        if m and m.group(1) != "_":
            return m.group(1)
    return None


def build_file_markers(lines: list[str], added: set[int]) -> list[tuple[int, str, str]]:
    """The supply-chain shapes of an image build file, on its added lines. A `RUN` that
    continues over several lines is read as one command, and marked on the line that holds
    the shape."""
    out: list[tuple[int, str, str]] = []
    for n in sorted(added):
        if n < 1 or n > len(lines):
            continue
        raw = lines[n - 1]
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        hit = False
        if re.search(r"\bnpm\s+(install|i)\b(?!\s+(-g|--global)\b)", s) and "npm ci" not in s:
            hit = True
        elif re.search(r"\b(pnpm|yarn)\s+install\b", s) and not re.search(r"--frozen-lockfile|--immutable", s):
            hit = True
        elif re.search(r"\bpip3?\s+install\b", s) and not re.search(r"\s-r\s|--requirement|--require-hashes|==|\s\.(\s|$)|\s-e\s", s):
            hit = True
        elif re.search(r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z)?sh\b", s):
            hit = True
        else:
            m = re.match(r"FROM\s+(?:--platform=\S+\s+)?(\S+)", s, re.I)
            if m and "@sha256:" not in m.group(1) and m.group(1).lower() != "scratch" and not m.group(1).startswith("$"):
                image = m.group(1)
                tag = image.rsplit(":", 1)[1] if ":" in image.rsplit("/", 1)[-1] else ""
                # `FROM build` names an earlier stage, never an image to pull
                stage = any(re.match(r"FROM\s+.*\bAS\s+%s\s*$" % re.escape(image), l.strip(), re.I) for l in lines[:n - 1])
                hit = not stage and tag in ("", "latest")
        if hit:
            out.append((n, "security/supply-chain", s))
    return out


def markers_for(path: str, lines: list[str], added: set[int]) -> list[tuple[int, str, str]]:
    """(line number, group/kind, line) for every marker on an added line of one file."""
    ext = os.path.splitext(path)[1]
    if BUILD_FILE.search(path):
        return build_file_markers(lines, added)
    out: list[tuple[int, str, str]] = []
    imports_logging = ext == ".py" and any(re.match(r"\s*(import logging|from logging )", l) for l in lines)
    ts = ext in TS_EXT
    child_process = ts and any("child_process" in l for l in lines)
    splits_on_dot = ts and any(re.search(r"\.split\(\s*[\"']\.[\"']\s*\)", l) for l in lines)
    for n in sorted(added):
        if n < 1 or n > len(lines):
            continue
        raw = lines[n - 1]
        if not raw.strip() or is_comment(raw, ext):
            continue
        code = blank_strings(raw)

        def mark(kind: str) -> None:
            out.append((n, kind, raw.strip()))

        if ext == ".rs":
            if re.search(r"\bErr\(\s*_\s*\)\s*=>\s*(return\s+)?Err\(", code) or re.search(r"map_err\(\s*\|\s*_\s*\|", code):
                mark("failure/cause-dropped")
            elif re.search(r"\blet\s+_\s*=\s*[^;]*\(", code) or re.search(r"\.ok\(\)\s*;", code) \
                    or re.search(r"\bErr\(\s*_\s*\)\s*=>", code) or re.search(r"\)\s*\.unwrap_or_default\(\)", code):
                mark("failure/swallow")
            if re.search(r"reqwest::(Client::new\(\)|get\()", code) or \
                    (re.search(r"TcpStream::connect\(", code) and "timeout(" not in code):
                mark("failure/timeout")
        elif ext == ".py":
            nxt = blank_strings(lines[n]).strip() if n < len(lines) else ""
            if re.match(r"\s*except\s*:", code) or "contextlib.suppress(" in code or \
                    (re.match(r"\s*except\b", code) and (re.search(r":\s*(pass|\.\.\.)\s*$", code) or nxt in ("pass", "..."))):
                mark("failure/swallow")
            if re.search(r"\braise\b.*\bfrom\s+None\b", code):
                bound = error_bound_above(lines, n - 1, ext)
                if not (bound and re.search(r"\b%s\b" % re.escape(bound), raw)):
                    mark("failure/cause-dropped")  # unless the message carries the error itself
            call = blank_strings(call_text(lines, n - 1))
            if (re.search(r"\brequests\.(get|post|put|delete|patch|head|request)\s*\(", code) or re.search(r"\burlopen\s*\(", code)
                    or re.search(r"\bsubprocess\.(run|check_output|check_call)\s*\(", code)) and "timeout" not in call:
                mark("failure/timeout")
        elif ext in (".sh", ".bash"):
            if re.search(r"\|\|\s*true\b", code):
                mark("failure/swallow")
            if re.search(r"(^\s*|[;&|]\s*|\$\(\s*|\bthen\s+|\bdo\s+)curl\s", code) and not re.search(r"--max-time|\s-m\s|--connect-timeout", raw):
                mark("failure/timeout")
        elif ts:
            caught = TS_CATCH.search(code)
            body = block_after(lines, n - 1, caught.end() - 1) if caught else None
            if body is not None:
                bound = caught.group(1)
                names = bool(bound) and re.search(r"\b%s\b" % re.escape(bound), body) is not None
                throws = re.search(r"\bthrow\b", body) is not None
                if throws and not names and "cause" not in body:
                    mark("failure/cause-dropped")
                elif not throws and not names:
                    mark("failure/swallow")
            if TS_CATCH_DEFAULT.search(code):
                mark("failure/swallow")
            if re.search(r"(?<![\w.$])fetch\s*\(", code):
                call = blank_strings(call_text(lines, n - 1))
                # fetch(url, init): the options are a variable, so the bound is not on this call
                opaque = re.search(r",\s*[\w.]+\s*,?\s*\)\s*[;,)]*\s*$", call) is not None
                if not opaque and not re.search(r"signal|timeout|abort", call, re.I):
                    mark("failure/timeout")
        if re.search(r"^\s*(loop\s*\{|while\s+(True|true)\b|while\s*\(\s*true\s*\)|for\s*\(\s*;\s*;\s*\))", code):
            window = " ".join(blank_strings(l) for l in lines[n:n + 20])
            if re.search(r"retry|retries|backoff|attempt", window, re.I) and \
                    not re.search(r"\bmax\w*|MAX_\w+|limit|attempts?\s*[<>]=?|for\s+_\s+in|\btake\(", window):
                mark("failure/retry")

        log = RUST_LOG.search(code) if ext == ".rs" else PY_LOG.search(code) if ext == ".py" else TS_LOG.search(code) if ts else None
        printed = PRINT_RS.search(code) if ext == ".rs" else PRINT_PY.search(code) if ext == ".py" else PRINT_TS.search(code) if ts else None
        if printed and ((ext == ".rs" and not BIN_PATH.search(path)) or (ext == ".py" and imports_logging)
                        or (ts and not SCRIPT_PATH.search(path))):
            mark("logging/print-log")
        if log or printed:
            call = call_text(lines, n - 1)
            args = blank_strings(log_args(call))
            if ts:
                args = re.sub(r"`[^`$]*`", '""', args)  # a template literal with no placeholder is one literal
            level = log.group(1) if log else ""
            if level in ("error", "warn", "warning", "exception", "critical", "fatal"):
                only_literal = re.fullmatch(r'\s*(""|\'\')\s*,?\s*', args) is not None
                placeholder = re.search(r"\{[^}]*\}|%[sdrf]", log_args(call)) is not None
                if only_literal and not placeholder:
                    mark("logging/bare-log")
                bound = error_bound_above(lines, n - 1, ext)
                if bound and not re.search(r"\b%s\b" % re.escape(bound), log_args(call)) and level != "exception":
                    mark("logging/error-not-logged")
            if SECRET_WORD.search(args) and not REDACTED.search(args):
                mark("logging/secret-in-log")

        if ts:
            if re.search(r"\b(?:execSync|execFileSync|spawnSync)\s*\(|(?<![\w.])eval\s*\(|\bnew\s+Function\s*\(", code) or \
                    (child_process and re.search(r"(?<![\w.])(?:exec|execFile|spawn|fork)\s*\(", code)):
                mark("security/exec")
            if (re.search(r"\b(SELECT|INSERT INTO|UPDATE|DELETE FROM)\b", raw) and "${" in raw
                    and not re.search(r"\b(?:sql|Prisma\.sql)\s*(?:<[^>]*>)?`", raw)) or \
                    re.search(r"\bsql\.raw\s*\(|\$(?:query|execute)RawUnsafe\s*\(|\.unsafe\s*\(", code):
                mark("security/sql")
            if re.search(r"dangerouslySetInnerHTML|\.(?:inner|outer)HTML\s*=(?!=)|\binsertAdjacentHTML\s*\(|\bdocument\.write\s*\(", code):
                mark("security/html")
            if re.search(r"\b(?:decodeJwt|jwtDecode|jwt_decode)\s*\(|\bjwt\.decode\s*\(", code) or \
                    (splits_on_dot and re.search(r"[\"']base64url[\"']|(?<![\w.])atob\s*\(", raw)):
                mark("security/token-decode")
        else:
            if re.search(r"\bCommand::new\(|\bsubprocess\.(run|Popen|call|check_output|check_call)\(|\bos\.system\(|\bsh\s+-c\b|^\s*eval\s", code if ext != ".sh" else raw):
                mark("security/exec")
            if re.search(r"\b(SELECT|INSERT|UPDATE|DELETE)\b", raw) and \
                    re.search(r"format!\(|\bf[\"']|\.format\(|[\"']\s*%\s*[\w(]", raw):
                mark("security/sql")
        if re.search(r"createHash\(\s*[\"'](?:md5|sha1|sha256|sha512)[\"']|\bhashlib\.(?:md5|sha1|sha256|sha512)\s*\(", raw) and \
                SHORT_SECRET.search(" ".join(lines[max(0, n - 3):n + 2])):
            mark("security/fast-hash")
    return out


def load_table(root: str) -> tuple[dict[str, list[str]], list[str]]:
    """Category globs after the repo's `.review-triggers.md`, and its exempt globs."""
    globs = {k: list(v) for k, v in SECURITY_GLOBS.items()}
    exempt: list[str] = []
    path = os.path.join(root, TABLE)
    if not os.path.isfile(path):
        return globs, exempt
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            cells = [c.strip().strip("`") for c in raw.strip().strip("|").split("|")]
            if not raw.lstrip().startswith("|") or len(cells) < 3 or set(cells[0]) <= {"-", ":", " "} or cells[0].lower() == "glob":
                continue
            glob, cat, why = cells[0], cells[1].lower(), cells[2]
            if not why:
                raise ValueError(f"{TABLE}: the row for {glob} has no reason")
            if cat == "exempt":
                exempt.append(glob)
            else:
                globs.setdefault(cat, []).append(glob)
    return globs, exempt


def categorise(paths: list[str], globs: dict[str, list[str]], exempt: list[str]) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = defaultdict(list)
    for p in paths:
        if DOC_PATH.search(p) or TEST_PATH.search(p) or any(fnmatch.fnmatch(p, g) for g in exempt):
            continue
        for cat, gs in globs.items():
            if any(fnmatch.fnmatch(p, g) or fnmatch.fnmatch(os.path.basename(p), g) for g in gs):
                hits[cat].append(p)
    return hits


def git(root: str, *args: str) -> str:
    proc = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise ValueError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


# The flags of every diff that is parsed: a developer's `diff.noprefix`, `diff.mnemonicprefix`, colour or external
# diff tool must not change its form.
PLAIN_DIFF = ("--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/")
SYNC_MERGED = re.compile(r"^\s*-?\s*SYNC: merged \S+?@([0-9a-f]{7,40})\b", re.M)


def change_base(root: str, base: str, head: str = "HEAD", log: str = "") -> str:
    """The commit a change is measured from: BASE, or a later commit that bounds the change better.

    After a mid-run sync, the range from BASE also holds the target's merged changes, and a check
    would file them on this change. The newest `SYNC: merged <target>@<sha>` commit of the build
    LOG that lies between BASE and HEAD replaces BASE. A BASE that is not an ancestor of HEAD (the
    target branch, moved since the sync) is replaced by the merge base. BASE comes back unchanged
    when git cannot tell."""
    def ancestor(older: str, newer: str) -> bool:
        return subprocess.run(["git", "-C", root, "merge-base", "--is-ancestor", older, newer],
                              capture_output=True).returncode == 0

    best = base
    if not ancestor(base, head):
        try:
            best = git(root, "merge-base", base, head).strip() or base
        except ValueError:
            return base
    for sha in reversed(SYNC_MERGED.findall(log)):
        if ancestor(best, sha) and ancestor(sha, head):
            try:
                return git(root, "rev-parse", "--verify", "--quiet", sha + "^{commit}").strip() or best
            except ValueError:
                continue
    return best


def added_lines(root: str, base: str, head: str) -> tuple[list[str], dict[str, set[int]]]:
    """Every path the range touched (deletions excluded), and the added line numbers per path."""
    paths = [p for p in git(root, "diff", "--name-only", "-z", "--diff-filter=d", f"{base}..{head}").split("\0") if p]
    added: dict[str, set[int]] = defaultdict(set)
    cur = None
    for line in git(root, "-c", "core.quotePath=false", "diff", "-U0", *PLAIN_DIFF, "--diff-filter=d",
                    f"{base}..{head}").splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@") and cur:
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if m:
                start, count = int(m.group(1)), int(m.group(2) or 1)
                added[cur].update(range(start, start + count))
    return paths, added



def scan(root: str, base: str, head: str) -> tuple[list[str], list[tuple[str, int, str, str]], int]:
    """(every path the range touched, the markers as (path, line, kind, text), the count of files read)."""
    paths, added = added_lines(root, base, head)
    markers = []
    scanned = 0
    for p in paths:
        if not scannable(p) or TEST_PATH.search(p) or p not in added:
            continue
        scanned += 1
        try:
            text = git(root, "show", f"{head}:{p}")
        except ValueError:
            continue
        for n, kind, line in markers_for(p, text.splitlines(), added[p]):
            markers.append((p, n, kind, line))
    return paths, markers, scanned


def security_hits(root: str, paths: list[str], markers: list[tuple[str, int, str, str]]) -> dict[str, list[str]]:
    """Category -> the paths and `path:line` places that trigger it, each once. The `security`
    question set is due where this is not empty; a secret named in a log call is a `secrets` trigger."""
    globs, exempt = load_table(root)
    sec = categorise(paths, globs, exempt)
    for p, n, k, _ in markers:
        if k.startswith("security/"):
            sec[k.split("/")[1]].append(f"{p}:{n}")
        elif k == "logging/secret-in-log":
            sec["secrets"].append(f"{p}:{n}")
    return {cat: list(dict.fromkeys(sec[cat])) for cat in sorted(sec)}


def report(root: str, base: str, head: str, cap: int, only: set[str] | None = None) -> tuple[list[str], list[str]]:
    """(marker lines, summary lines). `only` keeps the marker lines in these paths (one review
    shard). The failure and logging summaries always count every group over the whole range,
    and with `only` they add how many of those markers are in the shard. The security line
    covers `only` when it is given: the security question set is due on a shard that holds a
    trigger place, so a shard that holds none must read `none`."""
    paths, markers, scanned = scan(root, base, head)
    shown = [m for m in markers if only is None or m[0] in only]
    lines = [f"{p}:{n}  {k}  {l[:120] + ('…' if len(l) > 120 else '')}" for p, n, k, l in shown[:cap]]
    if len(shown) > cap:
        lines.append(f"... {len(shown) - cap} more (raise --max to list them)")

    def summary(group: str, label: str) -> str:
        mine = [m for m in markers if m[2].startswith(group + "/")]
        if not scanned and paths:  # an empty range has nothing a blind run could miss
            return f"{label}: not measured — {unread_note(paths)}"
        if not mine:
            return f"{label}: none in {scanned} files"
        kinds = Counter(m[2].split("/")[1] for m in mine)
        files = len({m[0] for m in mine})
        here = f"; {sum(1 for m in mine if m[0] in only)} in this shard" if only is not None else ""
        return f"{label}: {len(mine)} markers in {files} files (" + ", ".join(f"{k} {v}" for k, v in kinds.most_common()) + ")" + here

    sec = security_hits(root, paths, markers)
    elsewhere = ""
    if only is not None:
        whole = ", ".join(f"{cat} {len(uniq)}" for cat, uniq in sec.items())
        sec = {cat: [u for u in uniq if place_path(u) in only] for cat, uniq in sec.items()}
        sec = {cat: uniq for cat, uniq in sec.items() if uniq}
        elsewhere = f" in this shard (elsewhere in the change: {whole})" if whole and not sec else ""
    if sec:
        parts = []
        for cat, uniq in sec.items():
            shown_places = ", ".join(uniq[:4]) + (f", +{len(uniq) - 4}" if len(uniq) > 4 else "")
            parts.append(f"{cat} {len(uniq)} ({shown_places})")
        sec_line = "SECURITY-TRIGGERS: " + "; ".join(parts)
    else:
        sec_line = "SECURITY-TRIGGERS: none" + elsewhere
    return lines, [summary("failure", "FAILURE-SIGNALS"), summary("logging", "LOG-SIGNALS"), sec_line]


def place_path(place: str) -> str:
    """The file of a security trigger place, which is `path` or `path:line`."""
    head, _, tail = place.rpartition(":")
    return head if head and tail.isdigit() else place


def unread_note(paths: list[str]) -> str:
    """Why a run measured nothing: what the range changed, by extension. Shared by the fact
    producers, so a run that read no file never prints the line a clean run prints."""
    kept = [p for p in paths if not TEST_PATH.search(p) and not DOC_PATH.search(p)]
    if not kept:
        return f"no source file among the {len(paths)} changed files"
    exts = Counter(os.path.splitext(p)[1] or os.path.basename(p) for p in kept)
    shown = ", ".join(f"{e} {n}" for e, n in exts.most_common(4))
    return f"no file this check reads among the {len(kept)} changed non-test files ({shown})"


def field_block(lines: list[str], summaries: list[str]) -> str:
    """The `SIGNALS` payload block: the three summary lines, then the marked lines."""
    body = summaries + (["Marked lines (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
    return "SIGNALS: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest

def selftest() -> int:
    failures = []

    def check(name, cond, detail=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    rs = [
        'fn a() {',
        '    let _ = fs::remove_file(&p);',
        '    let x = parse(s).ok();',
        '    match r { Err(_) => return None, Ok(v) => v }',
        '    let v = load().unwrap_or_default();',
        '    let e = r.map_err(|_| Error::Bad)?;',
        '    match r { Err(_) => Err(Error::Bad), Ok(v) => Ok(v) }',
        '    let c = reqwest::Client::new();',
        '    tracing::warn!("failed");',
        '    tracing::warn!(error = %e, "failed to load {path}");',
        '    println!("debug {x}");',
        '    tracing::info!(token = %token, "sent");',
        '    tracing::info!(token_len = token.len(), "sent");',
        '    // let _ = ignored(); in a comment',
        '    let msg = "let _ = not code()";',
        '    match r {',
        '        Err(err) => {',
        '            tracing::error!(path = %p, "could not open");',
        '        }',
        '    }',
        '    let q = format!("SELECT * FROM t WHERE id = {id}");',
        '    Command::new("sh").arg("-c");',
        '    loop {',
        '        if try_send().is_ok() { break }',
        '        retry_delay();',
        '    }',
        '}',
    ]
    got = {(n, k) for n, k, _ in markers_for("crates/x/src/lib.rs", rs, set(range(1, len(rs) + 1)))}
    want = {(2, "failure/swallow"), (3, "failure/swallow"), (4, "failure/swallow"), (5, "failure/swallow"),
            (6, "failure/cause-dropped"), (7, "failure/cause-dropped"), (8, "failure/timeout"),
            (9, "logging/bare-log"), (11, "logging/print-log"), (12, "logging/secret-in-log"),
            (18, "logging/error-not-logged"), (21, "security/sql"), (22, "security/exec"), (23, "failure/retry")}
    check("rust: every shape marked, nothing else", got == want, sorted(got ^ want))
    check("rust: only added lines are marked",
          {n for n, _, _ in markers_for("crates/x/src/lib.rs", rs, {2})} == {2})
    check("rust: println in a binary is not a print-log",
          not any(k == "logging/print-log" for _, k, _ in markers_for("crates/x/src/bin/tool.rs", rs, {11})))
    bounded = ['loop {', '    attempts += 1;', '    if attempts >= MAX_ATTEMPTS { break }', '    retry();', '}']
    check("rust: a bounded retry loop is not marked", not markers_for("a.rs", bounded, {1}))

    py = [
        'import logging, subprocess, requests',
        'log = logging.getLogger(__name__)',
        'try:',
        '    go()',
        'except Exception:',
        '    pass',
        'try:',
        '    go()',
        'except OSError as e:',
        '    log.error("could not go")',
        '    raise RuntimeError("bad") from None',
        'requests.get(url)',
        'requests.get(url, timeout=5)',
        'subprocess.run(["x"],',
        '               check=True)',
        'print("done")',
        'log.warning("token %s", api_token)',
    ]
    got = {(n, k) for n, k, _ in markers_for("scripts/tool.py", py, set(range(1, len(py) + 1)))}
    want = {(5, "failure/swallow"), (11, "failure/cause-dropped"), (10, "logging/bare-log"),
            (10, "logging/error-not-logged"), (12, "failure/timeout"), (14, "failure/timeout"),
            (14, "security/exec"), (16, "logging/print-log"), (17, "logging/secret-in-log")}
    check("python: every shape marked, nothing else", got == want, sorted(got ^ want))

    sh = ['rm -rf "$d" || true', 'curl -fsS "$u"', 'curl --max-time 10 "$u"', 'pkgs=(curl python3)']
    got = {(n, k) for n, k, _ in markers_for("deploy/x.sh", sh, {1, 2, 3, 4})}
    check("shell: swallow and an unbounded curl", got == {(1, "failure/swallow"), (2, "failure/timeout")}, got)

    tsx = [
        'import { spawn } from "node:child_process"',
        'export async function load(id: string) {',
        '  try {',
        '    return JSON.parse(raw)',
        '  } catch {',
        '    return null',
        '  }',
        '  try {',
        '    await save(id)',
        '  } catch (error) {',
        '    throw new Error("save failed")',
        '  }',
        '  try {',
        '    await save(id)',
        '  } catch (error) {',
        '    throw new Error("save failed", { cause: error })',
        '  }',
        '  const body = await res.json().catch(() => null)',
        '  const res = await fetch(url, { method: "POST" })',
        '  await fetch(url, { signal: AbortSignal.timeout(5000) })',
        '  await fetch(url, init)',
        '  console.log("loaded", id)',
        '  logger.error("could not load")',
        '  logger.warn({ apiKey }, "sent")',
        '  spawn("sh", ["-c", cmd])',
        '  const q = `SELECT * FROM t WHERE id = ${id}`',
        '  const safe = sql`SELECT * FROM t WHERE id = ${id}`',
        '  el.innerHTML = body.html',
        '  const claims = decodeJwt(token)',
        '  return createHash("sha256").update(code).digest("hex")',
        '  while (true) {',
        '    if (await trySend()) break',
        '    await backoff()',
        '  }',
        '  try {',
        '    await go()',
        '  } catch (err) {',
        '    logger.error("go failed")',
        '  }',
        '}',
    ]
    got = {(n, k) for n, k, _ in markers_for("apps/web/lib/x.tsx", tsx, set(range(1, len(tsx) + 1)))}
    want = {(5, "failure/swallow"), (10, "failure/cause-dropped"), (18, "failure/swallow"), (19, "failure/timeout"),
            (22, "logging/print-log"), (23, "logging/bare-log"), (24, "logging/secret-in-log"), (25, "security/exec"),
            (26, "security/sql"), (28, "security/html"), (29, "security/token-decode"), (30, "security/fast-hash"),
            (31, "failure/retry"), (37, "failure/swallow"), (38, "logging/bare-log"), (38, "logging/error-not-logged")}
    check("typescript: every shape marked, nothing else", got == want, sorted(got ^ want))
    check("typescript: console.log in a script is not a print-log",
          not any(k == "logging/print-log" for _, k, _ in markers_for("scripts/seed.ts", tsx, {22})))
    hand = ['const parts = capability.split(".")', 'return JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"))']
    check("typescript: a hand-decoded token payload is a token-decode",
          {(n, k) for n, k, _ in markers_for("src/api.ts", hand, {1, 2})} == {(2, "security/token-decode")})
    check("typescript: a .catch with a typed default is a swallow",
          [k for _, k, _ in markers_for("a.ts", ["return res.json().catch((): unknown => undefined)"], {1})] == ["failure/swallow"])
    check("test paths: spec, test and stories files are tests",
          all(TEST_PATH.search(x) for x in ("a/b.spec.ts", "a/b.db.spec.tsx", "a/b.test.mjs", "a/b.stories.tsx", "a/__mocks__/x.ts", "e2e/x.ts"))
          and not any(TEST_PATH.search(x) for x in ("a/spectrum.ts", "a/inspect.ts", "a/contest.py")))
    check("the tests PR takes spec files and test helpers; a story and production code stay",
          all(moves_with_tests(x) for x in ("a/b.spec.ts", "a/testing/fake.ts", "a/__mocks__/x.ts", "e2e/x.ts"))
          and not any(moves_with_tests(x) for x in ("a/b.stories.tsx", "a/b.ts", "a/testing.ts")))

    df = ['FROM node:24-slim AS build', 'RUN npm install --no-audit', 'RUN npm ci', 'RUN curl -fsSL https://x.sh | sh',
          'FROM node', 'FROM build', 'FROM node:24@sha256:abc', 'RUN pnpm install --frozen-lockfile',
          'RUN pip install requests', 'RUN pip install -r requirements.txt', '# RUN npm install']
    got = {(n, k) for n, k, _ in markers_for("apps/worker/Dockerfile", df, set(range(1, len(df) + 1)))}
    check("image build: unlocked installs, pipe to shell and an untagged base",
          got == {(n, "security/supply-chain") for n in (2, 4, 5, 9)}, sorted(got))

    with tempfile.TemporaryDirectory() as tmp:
        globs, exempt = load_table(tmp)
        cats = categorise(["deploy/secrets/seed.sh", ".github/workflows/ci.yml", "Cargo.lock",
                           "docs/adr/0001-auth.md", "crates/protocol/migrations/0003.sql", "src/lib.rs",
                           "crates/platform/tests/nats_auth_live_test.rs", "src/token_ledger.rs"], globs, exempt)
        check("paths land in their categories, docs never",
              cats == {"secrets": ["deploy/secrets/seed.sh"], "infra": ["deploy/secrets/seed.sh"],
                       "ci": [".github/workflows/ci.yml"], "deps": ["Cargo.lock"],
                       "migrations": ["crates/protocol/migrations/0003.sql"]}, dict(cats))
        with open(os.path.join(tmp, TABLE), "w") as fh:
            fh.write("| glob | category | why |\n|---|---|---|\n"
                     "| crates/sandbox-tool/* | auth | the sandbox is a trust boundary |\n"
                     "| deploy/fake-llm/* | exempt | a test double, never deployed |\n")
        globs, exempt = load_table(tmp)
        cats = categorise(["crates/sandbox-tool/src/run.rs", "deploy/fake-llm/app.py"], globs, exempt)
        check("the repo table adds and exempts", cats == {"auth": ["crates/sandbox-tool/src/run.rs"]}, dict(cats))
        with open(os.path.join(tmp, TABLE), "a") as fh:
            fh.write("| src/* | auth |  |\n")
        try:
            load_table(tmp)
            check("a row without a reason is refused", False)
        except ValueError:
            check("a row without a reason is refused", True)

        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "src"))
        run = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, check=True)
        run("init", "-q")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
        with open(os.path.join(repo, "src", "lib.rs"), "w") as fh:
            fh.write("fn a() {\n    let _ = go();\n}\n")
        os.makedirs(os.path.join(repo, "tests"))
        with open(os.path.join(repo, "tests", "a_test.rs"), "w") as fh:
            fh.write("fn t() { let _ = go(); }\n")
        with open(os.path.join(repo, "Cargo.toml"), "w") as fh:
            fh.write("[package]\n")
        run("add", "-A")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "change")
        lines, sums = report(repo, "HEAD~1", "HEAD", 40)
        check("a range: the source marker, tests skipped", lines == ["src/lib.rs:2  failure/swallow  let _ = go();"], lines)
        check("a range: the summaries", sums == ["FAILURE-SIGNALS: 1 markers in 1 files (swallow 1)",
                                                 "LOG-SIGNALS: none in 1 files",
                                                 "SECURITY-TRIGGERS: deps 1 (Cargo.toml)"], sums)
        block = field_block(lines, sums)
        check("the payload field is one block", block.startswith("SIGNALS: |\n  FAILURE-SIGNALS:") and "  src/lib.rs:2" in block, block)
        lines, _ = report(repo, "HEAD~1", "HEAD", 0)
        check("a cap never drops silently", lines == ["... 1 more (raise --max to list them)"], lines)
        # a TypeScript range: the source file and the image build file are read, the spec is not
        os.makedirs(os.path.join(repo, "web"))
        with open(os.path.join(repo, "web", "a.ts"), "w") as fh:
            fh.write("export function a() {\n  try { go() } catch {\n    return null\n  }\n}\n")
        with open(os.path.join(repo, "web", "a.spec.ts"), "w") as fh:
            fh.write("try { go() } catch {\n}\n")
        with open(os.path.join(repo, "web", "Dockerfile"), "w") as fh:
            fh.write("FROM node:24\nRUN npm install\n")
        run("add", "-A")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "ts")
        ts_lines, ts_sums = report(repo, "HEAD~1", "HEAD", 40)
        check("a TypeScript range: the catch and the image build, the spec skipped",
              ts_lines == ["web/Dockerfile:2  security/supply-chain  RUN npm install", "web/a.ts:2  failure/swallow  try { go() } catch {"], ts_lines)
        check("a TypeScript range: the summaries",
              ts_sums == ["FAILURE-SIGNALS: 1 markers in 1 files (swallow 1)", "LOG-SIGNALS: none in 2 files",
                          "SECURITY-TRIGGERS: infra 1 (web/Dockerfile); supply-chain 1 (web/Dockerfile:2)"], ts_sums)
        ts_block = field_block(ts_lines, ts_sums)
        check("the payload block carries the three summary lines, then every marked line",
              [l.strip().split(":")[0] for l in ts_block.splitlines()[1:4]] == ["FAILURE-SIGNALS", "LOG-SIGNALS", "SECURITY-TRIGGERS"]
              and "web/Dockerfile:2  security/supply-chain" in ts_block and "web/a.ts:2  failure/swallow" in ts_block, ts_block)
        ts_paths, ts_markers, _n = scan(repo, "HEAD~1", "HEAD")
        hits = security_hits(repo, ts_paths, ts_markers)
        check("security_hits: each category with its places", hits == {"infra": ["web/Dockerfile"], "supply-chain": ["web/Dockerfile:2"]}, hits)
        # one review shard: the security line is the shard's own, the other two stay the whole range's
        in_lines, in_sums = report(repo, "HEAD~1", "HEAD", 40, {"web/Dockerfile"})
        check("a shard that holds the trigger places names them, and counts its own failure markers",
              in_sums == ["FAILURE-SIGNALS: 1 markers in 1 files (swallow 1); 0 in this shard", ts_sums[1], ts_sums[2]]
              and in_lines == ["web/Dockerfile:2  security/supply-chain  RUN npm install"], (in_lines, in_sums))
        out_lines, out_sums = report(repo, "HEAD~1", "HEAD", 40, {"web/a.ts"})
        check("a shard that holds no trigger place says none, and what the change has elsewhere",
              out_sums == ["FAILURE-SIGNALS: 1 markers in 1 files (swallow 1); 1 in this shard", ts_sums[1],
                           "SECURITY-TRIGGERS: none in this shard (elsewhere in the change: infra 1, supply-chain 1)"]
              and out_lines == ["web/a.ts:2  failure/swallow  try { go() } catch {"], (out_lines, out_sums))
        _, bare_sums = report(repo, "HEAD~2", "HEAD~1", 40, {"src/lib.rs"})
        check("a shard filter on a path beside the trigger file: the manifest is elsewhere",
              bare_sums[2] == "SECURITY-TRIGGERS: none in this shard (elsewhere in the change: deps 1)", bare_sums)
        check("place_path: a place with a line, a bare path, a path with a colon and no line",
              (place_path("web/a.ts:12"), place_path("web/Dockerfile"), place_path("a:b")) == ("web/a.ts", "web/Dockerfile", "a:b"))
        hits = security_hits(repo, ["src/a.ts"], [("src/a.ts", 3, "logging/secret-in-log", "log(token)")])
        check("a secret named in a log call is a secrets trigger", hits == {"secrets": ["src/a.ts:3"]}, hits)
        with open(os.path.join(repo, "web", "b.kt"), "w") as fh:
            fh.write("fun b() {}\n")
        run("add", "-A")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "kt")
        _, kt_sums = report(repo, "HEAD~1", "HEAD", 40)
        check("a range with no file this script reads says not measured, never none",
              kt_sums[0] == "FAILURE-SIGNALS: not measured — no file this check reads among the 1 changed non-test files (.kt 1)"
              and kt_sums[1].startswith("LOG-SIGNALS: not measured"), kt_sums)
        run("reset", "-q", "--hard", "HEAD~2")
        dos = os.path.join(repo, "W-1.md")
        with open(dos, "w", encoding="utf-8") as fh:
            fh.write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--root", repo, "--base", "HEAD~1", "--log", dos])
        got = open(dos, encoding="utf-8").read()
        check("--log appends the three summary lines, as printed", all(f"- {x}\n" in got for x in sums), got)
        check("--log says it wrote them", "build log: 3 line(s) written" in out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--root", repo, "--base", "HEAD~1", "--log", dos])
        check("--log run twice adds nothing", open(dos, encoding="utf-8").read() == got)

    # change_base: a mid-run sync and a moved target must not put other people's code in the range
    with tempfile.TemporaryDirectory() as repo:
        def g(*a):
            return subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                  check=True, capture_output=True, text=True).stdout.strip()

        def put(rel, text, msg):
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
            g("add", "-A")
            g("commit", "-q", "-m", msg)
            return g("rev-parse", "HEAD")

        g("init", "-q", "-b", "target")
        c0 = put("seed.ts", "export const seed = 1\n", "seed")
        g("checkout", "-q", "-b", "work")
        put("mine.ts", "export const mine = 1\n", "mine")
        g("checkout", "-q", "target")
        t1 = put("other.ts", "export const other = 1\n", "another change lands on the target")
        g("checkout", "-q", "work")
        g("merge", "-q", "--no-edit", "target")
        put("mine2.ts", "export const mine2 = 1\n", "mine2")
        g("checkout", "-q", "target")
        t2 = put("later.ts", "export const later = 1\n", "the target moves again")
        g("checkout", "-q", "work")
        sync = "- SYNC: target unmoved at %s\n- SYNC: merged target@%s mid-run, 0 conflicts\n" % (c0[:9], t1[:9])
        check("change_base: no sync line and an ancestor base keep the base", change_base(repo, c0, "HEAD", "") == c0)
        check("change_base: the range from the baseline holds the target's merged file",
              "other.ts" in added_lines(repo, c0, "HEAD")[0])
        moved = change_base(repo, c0, "HEAD", sync)
        check("change_base: after a logged sync the change is measured from the merged target commit",
              moved == t1 and added_lines(repo, moved, "HEAD")[0] == ["mine.ts", "mine2.ts"], (moved, t1))
        check("change_base: a target that moved since the sync is replaced by the merge base",
              change_base(repo, "target", "HEAD", "") == t1 and added_lines(repo, change_base(repo, "target", "HEAD"), "HEAD")[0] == ["mine.ts", "mine2.ts"])
        check("change_base: a sync commit that is not in the head is ignored",
              change_base(repo, c0, "HEAD", "- SYNC: merged target@%s mid-run, 1 conflicts\n" % t2[:9]) == c0)
        check("change_base: an unknown base comes back unchanged", change_base(repo, "nosuchref", "HEAD", sync) == "nosuchref")
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--field", action="store_true", help="print the SIGNALS payload block")
    ap.add_argument("--log", metavar="DOSSIER", help="append the three summary lines to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("review_signals: --root and --base are required", file=sys.stderr)
        return 2
    root, base = os.path.abspath(args.root), args.base
    if args.log and os.path.isfile(args.log):
        with open(args.log, encoding="utf-8") as fh:
            base = change_base(root, base, args.head, fh.read())
    try:
        lines, sums = report(root, base, args.head, args.max)
    except ValueError as err:
        print(f"review_signals: {err}", file=sys.stderr)
        return 2
    print(field_block(lines, sums) if args.field else "\n".join(lines + sums))
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, sums))
    return 0


if __name__ == "__main__":
    sys.exit(main())
