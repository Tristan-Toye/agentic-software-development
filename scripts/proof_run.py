#!/usr/bin/env python3
"""Proofs: bring up the repository's local stack, prove a change with integration tests and GUI captures,
check the proofs, and attach them to the PR and the ticket.

    proof_run.py applies --root R --dossier ID [--base REV]       does the proof phase apply; is it a GUI dossier
    proof_run.py stack up|down|url|status --root R                 the local stack, from the profile's commands
    proof_run.py capture --root R --dossier ID --phase before|after [--steps F] [--out DIR] [--keep-stack] [--no-warmup] [--no-preflight]
                         [--since [REV]]      retake only the flows a change since the bundle's head (or REV) can affect
                         [--retake-all]       with --since: retake every flow (the demo data or the seed changed)
    proof_run.py itest   --root R --dossier ID [--tests a,b] [--out DIR] [--with-stack]
    proof_run.py verify  --root R --dossier ID [--bundle DIR] [--log DOSSIER]
    proof_run.py vrt     --root R (--local | --pr URL) [--log DOSSIER]
    proof_run.py replay  --root R --dossier ID --out DIR [--no-warmup]  rerun the saved proofs on this checkout
    proof_run.py attach  --root R --dossier ID --bundle DIR [--pr URL] [--log DOSSIER] [--dry-run]
    proof_run.py put-uploads --manifest F                          PUT each file of a manifest to its signed URL (MCP trackers)
    proof_run.py skip    --root R --dossier ID --log DOSSIER --reason TEXT [--owner-ruling REF]
                                       record `PROOFS: skipped — <reason>`: only when there is nothing to prove
    proof_run.py blocked --log DOSSIER --reason TEXT               record `PROOFS: blocked — <what failed, what was tried>`
    proof_run.py --selftest

Every command comes from the repository profile (`proofs.*`, references/formats/repo-profile.md); this
script holds no repository's names. The phase is references/work-on/phase-proofs.md. Where things live:

- `<main checkout>/.discovery/proofs/<ID>/` (`--proofs-dir` replaces it): `steps.json`, the saved proof
  script (a JSON step list the generic driver `scripts/proof_driver.mjs` runs with Playwright); `itest.json`,
  the integration tests the proof ran; and the bundles `before/` and `after/`, each a directory of PNG and
  WebM files, each screenshot with its page text (`.txt`), with `manifest.json` and, once checked, `verify.json`.
  `attached.json` records the last upload to the ticket.
- `<root>/.agent-staging/proof-stack.json`: the stack this script started (process group, log), so `down`
  stops only what `up` started.

Exit codes: 0 done, 1 a failure the output names, 2 bad input (a missing profile key, no steps file).
A one-use login URL is a credential: it travels to the driver in its environment only, and no file, log or
output line of this script holds it.

No third-party imports: Playwright is the target repository's, run through node.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fnmatch
import hashlib
import http.server
import io
import json
import os
import re
import selectors
import shlex
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import git_host  # noqa: E402  (the git host, GitHub or Bitbucket, comes from the repository profile)

import proof_checks  # noqa: E402
import repo_profile  # noqa: E402

DRIVER = os.path.join(HERE, "proof_driver.mjs")
SECTION_MARK = "<!-- asd-proofs -->"
URL_RE = re.compile(r"https?://[^\s'\"<>]+")
FLOW_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
ACTIONS = {"goto", "click", "fill", "press", "hover", "select", "check", "wait_for", "wait_for_url", "wait",
           "expect_text", "screenshot", "scroll_to", "upload"}
# #811: a wait or scroll selector sits inside the page's main region, never page-wide.
MAIN_REGION = re.compile(r"^(?:css=)?(?:main|\[role=[\"']?main[\"']?\]|role=main|#main(?:-content)?)(?=$|[\s>\[.:#]|\s*>>)")
from driver_common import CRITERION_OWNER_RE as CRITERION_ENV  # noqa: E402  the shared grammar (issue #852)
CRITERION_NUM = re.compile(r"^\s*(\d+)\.\s")


class Failure(Exception):
    """Exit 1: a step failed, and the message says which."""


class BadInput(Exception):
    """Exit 2: the profile or the arguments do not allow the step."""


# ---------------------------------------------------------------------------------------------------------
# the dossier, the profile and the paths
# ---------------------------------------------------------------------------------------------------------

def profile(root: str) -> dict:
    try:
        return repo_profile.load(root)
    except repo_profile.ProfileError as e:
        raise BadInput(f"profile error: {e}")


def proofs_conf(root: str) -> dict:
    return profile(root)["proofs"]


def find_dossier(root: str, did: str) -> str | None:
    for base in dict.fromkeys((os.path.abspath(root), repo_profile.main_checkout(root))):
        d = os.path.join(base, ".discovery", "dossiers")
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if f.endswith(".md") and (f == did + ".md" or f.startswith(did + "-")):
                return os.path.join(d, f)
    return None


def dossier_text(root: str, did: str) -> str:
    path = find_dossier(root, did)
    if not path:
        raise BadInput(f"no dossier {did} under .discovery/dossiers/ of {root} or its main checkout")
    with open(path, encoding="utf-8") as f:
        return f.read()


def front_matter(text: str) -> dict:
    out: dict = {}
    if not text.startswith("---"):
        return out
    for line in text.split("\n")[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*?)\s*(?:#.*)?$", line)
        if m:
            value = m.group(2).strip().strip("'\"")
            out[m.group(1)] = None if value in ("", "null", "~") else value
    return out


def ticket_key(text: str) -> str | None:
    fm = front_matter(text)
    return fm.get("ticket") or fm.get("jira")


def section(text: str, heading: str) -> str:
    out, inside, fence = [], False, False
    for line in text.split("\n"):
        if line.startswith("```"):
            fence = not fence
        if not fence and line.startswith("## "):
            if inside:
                break
            inside = line.strip() == heading
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


def criteria(text: str) -> list[dict]:
    """Each acceptance criterion: number, owner, env, first line."""
    items: list[dict] = []
    current: list[str] = []

    def close():
        if current:
            joined = " ".join(s.strip() for s in current)
            n = CRITERION_NUM.match(current[0])
            m = CRITERION_ENV.search(joined)
            items.append({"n": n.group(1) if n else str(len(items) + 1), "owner": m.group(1) if m else None,
                          "env": m.group(2) if m else None, "text": joined[:200]})

    for line in section(text, "## Acceptance criteria").split("\n"):
        if CRITERION_NUM.match(line):
            close()
            current = [line]
        elif current and line.strip():
            current.append(line)
    close()
    return items


def owned_paths(text: str) -> list[str]:
    try:
        import driver_common
        rows = driver_common.parse_package_rows(section(text, "## Work packages"))
    except Exception:
        return []
    return [p for r in rows for p in r.get("owned", [])]


def glob_hit(path: str, patterns: list[str]) -> str | None:
    for pattern in patterns:
        if fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path, pattern.replace("**/", "")):
            return pattern
    return None


def proofs_dir(root: str, did: str, override: str | None = None) -> str:
    if override:
        return os.path.abspath(override)
    return os.path.join(repo_profile.main_checkout(root), ".discovery", "proofs", did)


def git(root: str, *args: str) -> str:
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise Failure(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def read_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


PROOF_SECTION = re.compile(r"^## PROOF-(\d+):[ \t]*(.*)$", re.M)


def review_lines(text: str) -> list[str]:
    """The `PROOF-REVIEW:` line of each `## PROOF-n` section of a proof lens's return."""
    heads = list(PROOF_SECTION.finditer(text))
    lines = []
    for i, head in enumerate(heads):
        body = text[head.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]

        def field(name: str) -> str:
            found = re.search(r"^- " + name + r":[ \t]*(.+)$", body, re.M)
            return re.sub(r"\s+", " ", found.group(1).replace("`", "")).strip() if found else ""
        said = re.sub(r"\s+", " ", head.group(2)).strip()
        if not said or said.startswith("{{"):
            continue
        kind = (field("Kind").split() or ["unclassified"])[0].strip(".,;")
        severity = (field("Severity").split() or ["blocking"])[0].strip(".,;").lower()
        lines.append("PROOF-REVIEW: PROOF-%s %s — %s — %s — %s" % (head.group(1), kind, field("Capture") or "no capture named",
                                                               said[:200], severity))
    return lines


def review_log(dossier: str, returned: str) -> int:
    """`review-log`: append the proof lens's findings to the Build log, from its return in the file RETURNED (`-` reads
    stdin: the SubagentStop hook)."""
    if returned == "-":
        text = sys.stdin.read()
    else:
        with open(returned, encoding="utf-8") as fh:
            text = fh.read()
    lines = review_lines(text)
    if not lines:
        print("review-log: no `## PROOF-n` section; nothing to log")
        return 0
    print("\n".join(lines))
    log_lines(dossier, lines)
    return 0


def log_lines(dossier: str | None, lines: list[str]) -> None:
    if not dossier:
        return
    import dossier_edit
    print(dossier_edit.log_or_say(dossier, lines))


# ---------------------------------------------------------------------------------------------------------
# applies
# ---------------------------------------------------------------------------------------------------------

def applies(root: str, did: str, base: str | None = None) -> dict:
    """Mechanical: the phase runs when `features.proofs` is on; GUI captures are due when a criterion says
    `env: gui`, or an owned path (Phase 1/2) or a changed path (`--base`, later phases) matches `proofs.gui.paths`."""
    prof = profile(root)
    text = dossier_text(root, did)
    conf = prof["proofs"]
    out = {"enabled": bool(prof["features"]["proofs"]), "gui": False, "gui_criteria": [], "gui_paths": [],
           "itest": bool(conf["integration_tests"]), "ticket": ticket_key(text), "reasons": []}
    if not out["enabled"]:
        out["reasons"].append("disabled by repo profile (features.proofs)")
        return out
    out["gui_criteria"] = [c["n"] for c in criteria(text) if (c["env"] or "").lower() == "gui"]
    paths = list(owned_paths(text))
    if base:
        try:
            paths += git(root, "diff", "--name-only", f"{base}...HEAD").split("\n")
        except Failure as e:
            out["reasons"].append(f"diff not read: {e}")
    patterns = conf["gui"]["paths"]
    out["gui_paths"] = sorted({p for p in paths if p and glob_hit(p, patterns)})
    out["gui"] = bool(out["gui_criteria"] or out["gui_paths"])
    if out["gui_criteria"]:
        out["reasons"].append("criteria tagged env: gui: " + ", ".join(out["gui_criteria"]))
    if out["gui_paths"]:
        out["reasons"].append(f"{len(out['gui_paths'])} path(s) match proofs.gui.paths")
    if not out["gui"]:
        out["reasons"].append("no criterion tagged env: gui and no path matches proofs.gui.paths")
    return out


# ---------------------------------------------------------------------------------------------------------
# the stack
# ---------------------------------------------------------------------------------------------------------

def state_file(root: str) -> str:
    return os.path.join(os.path.abspath(root), ".agent-staging", "proof-stack.json")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


EXTRA_TOOL_DIRS = ("~/.local/share/mise/shims", "/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "~/.local/bin")
_TOOLCHAIN: dict[str, dict] = {}


def base_tool_path() -> str:
    """The caller's PATH with the usual tool directories appended: a proof never depends on the calling shell
    having run `brew shellenv` or `mise activate` (an agent's non-interactive shell runs neither)."""
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    for d in EXTRA_TOOL_DIRS:
        d = os.path.expanduser(d)
        if os.path.isdir(d) and d not in parts:
            parts.append(d)
    return os.pathsep.join(parts)


def mise_bin() -> str | None:
    return shutil.which("mise", path=base_tool_path())


def toolchain_env(root: str) -> dict:
    """os.environ with the checkout's pinned toolchain first on PATH. With mise installed, `mise env` in the
    checkout gives the exact versions its config pins (Envoy: node and pnpm in mise.toml); the shims, Homebrew
    and ~/.local/bin follow. Every command a proof runs (stack, login, tests, the driver) gets this env."""
    key = os.path.abspath(root)
    if key not in _TOOLCHAIN:
        env = dict(os.environ, PATH=base_tool_path())
        mise = mise_bin()
        if mise:
            try:
                r = subprocess.run([mise, "env", "--json"], cwd=key, capture_output=True, text=True, timeout=60, env=env)
                if r.returncode == 0:
                    pinned = json.loads(r.stdout).get("PATH")
                    if pinned:
                        seen = pinned.split(os.pathsep)
                        env["PATH"] = os.pathsep.join(seen + [p for p in env["PATH"].split(os.pathsep) if p not in seen])
            except (OSError, subprocess.TimeoutExpired, ValueError):
                pass
        _TOOLCHAIN[key] = env
    return dict(_TOOLCHAIN[key])


def tool(root: str, name: str) -> str | None:
    return shutil.which(name, path=toolchain_env(root)["PATH"])


PW_PROBE = r"""
const {createRequire} = require('module'); const fs = require('fs'); const os = require('os'); const path = require('path')
const [from, wantVideo] = [process.argv[1], process.argv[2] === '1']
const r = createRequire(path.join(from, 'package.json'))
const out = {playwright: null, cli: null, browser: null, video: null, error: ''}
let pw
for (const n of ['playwright', 'playwright-core', '@playwright/test']) {
  try { pw = r(n); if (pw && pw.chromium) { out.playwright = n; break } } catch {}
}
// The CLI by its package directory: a package's `exports` may hide `cli.js` from require.resolve.
for (const n of [out.playwright, 'playwright', 'playwright-core'].filter(Boolean)) {
  try { const c = path.join(path.dirname(r.resolve(n + '/package.json')), 'cli.js'); if (fs.existsSync(c)) { out.cli = c; break } } catch {}
}
const done = () => { console.log(JSON.stringify(out)); process.exit(0) }
if (!pw) { out.error = 'no playwright in node_modules from ' + from; done() }
;(async () => {
  let b
  try { b = await pw.chromium.launch() } catch (e1) {
    try { b = await pw.chromium.launch({channel: 'chrome'}) } catch (e2) { out.browser = false; out.error = String(e1.message || e1).split('\n')[0]; return done() }
  }
  out.browser = true
  if (wantVideo) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'asd-pw-video-'))
    try { const c = await b.newContext({recordVideo: {dir}}); await c.newPage(); await c.close(); out.video = true }
    catch (e) { out.video = false; out.error = String(e.message || e).split('\n')[0] }
    fs.rmSync(dir, {recursive: true, force: true})
  }
  await b.close(); done()
})().catch((e) => { out.error = String(e && e.message || e); done() })
"""


def playwright_probe(root: str, from_dir: str, video: bool) -> dict:
    node = tool(root, "node")
    if not node:
        return {"playwright": None, "browser": None, "video": None, "cli": None,
                "error": "node is not found (PATH, mise env in the checkout, mise shims, Homebrew)"}
    r = subprocess.run([node, "-e", PW_PROBE, from_dir, "1" if video else "0"], capture_output=True, text=True,
                       timeout=300, env=toolchain_env(root))
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"playwright": None, "browser": None, "video": None, "cli": None,
                "error": (r.stderr.strip() or "the probe printed nothing")[:300]}


def ensure_playwright(root: str, from_dir: str, video: bool) -> dict:
    """Make the GUI capture runnable, never skip it for the machine's sake: the repository's Playwright must load,
    a browser must launch (the downloaded chromium, else the installed Chrome), and a video flow needs Playwright's
    ffmpeg. A missing browser or ffmpeg is installed with the repository's own Playwright CLI (into Playwright's
    user cache, never the checkout) and probed again. Anything still missing raises Failure with what was tried."""
    probe = playwright_probe(root, from_dir, video)
    tried: list[str] = []
    if probe.get("playwright") is None:
        raise Failure(f"GUI capture cannot run: {probe.get('error')}. Install the repository's dependencies "
                      f"(its Playwright lives under {from_dir}/node_modules)")
    needs = (["chromium"] if not probe.get("browser") else []) + (["ffmpeg"] if video and not probe.get("video") else [])
    if needs and probe.get("cli"):
        for what in needs:
            r = subprocess.run([tool(root, "node") or "node", probe["cli"], "install", what], capture_output=True,
                               text=True, timeout=1800, env=toolchain_env(root), cwd=from_dir)
            tried.append(f"`playwright install {what}` exit {r.returncode}")
        probe = playwright_probe(root, from_dir, video)
    missing = (["a browser"] if not probe.get("browser") else []) + (["video recording"] if video and not probe.get("video") else [])
    if missing:
        raise Failure(f"GUI capture cannot run: no {' and no '.join(missing)} ({probe.get('error')}); tried: "
                      f"{', '.join(tried) or 'nothing (no Playwright CLI found)'}")
    probe["installed"] = tried
    return probe


def shell(root: str, command: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/bash", "-c", command], cwd=root, capture_output=True, text=True, timeout=timeout,
                          env=toolchain_env(root))


def base_url(root: str, conf: dict) -> str:
    cmd = conf["stack"]["url"]
    if not cmd:
        raise BadInput("proofs.stack.url is not set: the profile names no command that prints the stack's URL")
    r = shell(root, cmd)
    found = URL_RE.findall(r.stdout)
    if r.returncode != 0 or not found:
        raise Failure(f"proofs.stack.url printed no URL (exit {r.returncode}): {(r.stderr or r.stdout).strip()[:200]}")
    return found[-1]


def reachable(url: str) -> bool:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False  # a local stack serves a local certificate
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(url, timeout=5, context=ctx) as resp:
            return resp.status < 500
    except urllib.error.HTTPError as e:
        return e.code < 500
    except (urllib.error.URLError, OSError, ValueError):
        return False


def probe(url: str) -> str | None:
    """None when the URL answers (below 500), else the reason it does not. Insecure TLS is accepted."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(url, timeout=5, context=ctx) as resp:
            return None if resp.status < 500 else f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        return None if e.code < 500 else f"HTTP {e.code}"
    except (urllib.error.URLError, OSError, ValueError) as e:
        return str(getattr(e, "reason", None) or e)[:200]


def ensure_route(root: str, conf: dict, url: str) -> None:
    """Right before a capture: re-run `proofs.stack.register` (the route a sibling stack or a worktree removal may
    have deleted since `up` logged success), then probe the URL. An unreachable URL fails at once, precisely."""
    cmd = conf["stack"].get("register")
    if cmd:
        try:
            r = shell(root, cmd, timeout=120)
        except subprocess.TimeoutExpired:
            raise Failure(f"PROOF-CAPTURE: blocked — proofs.stack.register timed out after 120 s: {cmd[:80]}")
        if r.returncode != 0:
            raise Failure(f"PROOF-CAPTURE: blocked — proofs.stack.register failed (exit {r.returncode}): "
                          f"{(r.stderr or r.stdout).strip()[:200]}")
    err = probe(url)
    if err:
        raise Failure(f"PROOF-CAPTURE: blocked — {url} unreachable" + (" after re-register" if cmd else "")
                      + f": {err}")


def stack_status(root: str) -> dict:
    path = state_file(root)
    if not os.path.isfile(path):
        return {"up": False}
    st = read_json(path)
    st["up"] = alive(int(st.get("pid", 0)))
    return st


def tail(path: str, n: int = 15) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return ""


def stack_up(root: str) -> dict:
    conf = proofs_conf(root)
    st = stack_status(root)
    if st.get("up"):
        st["started"] = False
        return st
    cmd = conf["stack"]["up"]
    if not cmd:
        raise BadInput("proofs.stack.up is not set: the profile names no command that starts the local stack")
    os.makedirs(os.path.dirname(state_file(root)), exist_ok=True)
    log = os.path.join(os.path.dirname(state_file(root)), "proof-stack.log")
    with open(log, "w") as out:
        proc = subprocess.Popen(["/bin/bash", "-c", cmd], cwd=root, stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True, env=toolchain_env(root))
    st = {"pid": proc.pid, "log": log, "command": cmd, "since": now(), "up": True, "started": True}
    write_json(state_file(root), {k: v for k, v in st.items() if k not in ("up", "started")})
    deadline = time.time() + int(conf["stack"]["ready_timeout"])
    url = None
    while time.time() < deadline:
        if proc.poll() is not None:
            stack_down(root)
            raise Failure(f"the stack exited ({proc.returncode}) before it was ready; log {log}:\n{tail(log)}")
        if not conf["stack"]["url"]:
            if time.time() > deadline - int(conf["stack"]["ready_timeout"]) + 5:
                break
        else:
            try:
                url = base_url(root, conf)
                if reachable(url):
                    break
            except Failure:
                pass
        time.sleep(2)
    else:
        stack_down(root)
        raise Failure(f"the stack was not ready in {conf['stack']['ready_timeout']} s; log {log}:\n{tail(log)}")
    st["url"] = url
    seed = seed_check(root, conf)
    st["seed"] = seed
    if seed.get("refused"):
        stack_down(root)
        raise Failure(seed["refused"])
    return st


def seed_check(root: str, conf: dict) -> dict:
    """The data the stack was seeded from must be one of `proofs.stack.allowed_dumps` when that list is set."""
    allowed = conf["stack"]["allowed_dumps"]
    cmd = conf["stack"]["seed_source"]
    if not allowed:
        return {"checked": False, "reason": "proofs.stack.allowed_dumps is empty"}
    if not cmd:
        return {"checked": False, "reason": "proofs.stack.seed_source is not set; the seed data is not checked"}
    r = shell(root, cmd)
    names = [w for w in r.stdout.split() if w]
    if r.returncode != 0 or not names:
        return {"checked": False, "refused": f"proofs.stack.seed_source failed (exit {r.returncode}); the stack is "
                f"stopped because its data source is unknown"}
    bad = [n for n in names if n not in allowed]
    if bad:
        return {"checked": True, "source": names, "refused": f"the stack was seeded from {', '.join(bad)}, which is "
                f"not in proofs.stack.allowed_dumps ({', '.join(allowed)}); the stack is stopped"}
    return {"checked": True, "source": names}


def stack_reset(root: str, conf: dict) -> str | None:
    """Put the stack's data back to its seed with `proofs.stack.reset`. None when it worked, else why it failed,
    naming the command and how it ended. The seed guard runs again after it: a reset is one more way to load data,
    and data outside `allowed_dumps` stops the stack and the capture."""
    cmd = conf["stack"]["reset"]
    try:
        r = shell(root, cmd, timeout=RESET_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return f"proofs.stack.reset did not finish in {RESET_TIMEOUT_S} s: {cmd}"
    if r.returncode != 0:
        said = (r.stderr or r.stdout).strip()[-200:]
        return f"proofs.stack.reset failed (exit {r.returncode}): {cmd}" + (f": {said}" if said else "")
    seed = seed_check(root, conf)
    if seed.get("refused"):
        stack_down(root)
        raise Failure(seed["refused"])
    return None


def stack_down(root: str) -> dict:
    conf = proofs_conf(root)
    out = {"down_command": None, "stopped": False}
    if conf["stack"]["down"]:
        r = shell(root, conf["stack"]["down"], timeout=300)
        out["down_command"] = r.returncode
    path = state_file(root)
    if os.path.isfile(path):
        pid = int(read_json(path).get("pid", 0))
        if pid and alive(pid):
            for sig, wait in ((signal.SIGTERM, 15), (signal.SIGKILL, 5)):
                try:
                    os.killpg(pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                end = time.time() + wait
                while time.time() < end and alive(pid):
                    time.sleep(0.2)
                    try:
                        os.waitpid(pid, os.WNOHANG)
                    except ChildProcessError:
                        pass
                if not alive(pid):
                    break
            out["stopped"] = not alive(pid)
        os.remove(path)
    return out


# ---------------------------------------------------------------------------------------------------------
# capture
# ---------------------------------------------------------------------------------------------------------

def load_steps(path: str) -> dict:
    if not os.path.isfile(path):
        raise BadInput(f"no proof script at {path}: write the step list first (references/work-on/phase-proofs.md)")
    try:
        spec = read_json(path)
    except ValueError as e:
        raise BadInput(f"{path}: not valid JSON ({e})")
    problems = steps_problems(spec)
    if problems:
        raise BadInput(f"{path}: " + "; ".join(problems))
    return spec


def steps_problems(spec) -> list[str]:
    out: list[str] = []
    if not isinstance(spec, dict) or not isinstance(spec.get("flows"), list) or not spec["flows"]:
        return ["the step list is an object with a non-empty `flows` list"]
    names = set()
    for i, flow in enumerate(spec["flows"], 1):
        if not isinstance(flow, dict):
            out.append(f"flow {i} is not an object")
            continue
        name = flow.get("name")
        if not isinstance(name, str) or not FLOW_NAME.match(name):
            out.append(f"flow {i}: `name` is lower-case letters, digits and dashes")
        elif name in names:
            out.append(f"flow {name} is named twice")
        names.add(name)
        phases = flow.get("phases", ["before", "after"])
        if not isinstance(phases, list) or not phases or set(phases) - {"before", "after"}:
            out.append(f"flow {name}: `phases` is a non-empty list of before, after")
        before = flow.get("before")
        if before is not None and not any(isinstance(s, dict) and (s.get("screenshot") == before or (
                isinstance(s.get("screenshot"), dict) and s["screenshot"].get("name") == before)) for s in flow.get("steps") or []):
            out.append(f"flow {name}: `before` names no screenshot step")
        if flow.get("criterion") is None:
            out.append(f"flow {name}: `criterion` names the acceptance criterion it proves")
        steps = flow.get("steps")
        if not isinstance(steps, list) or not steps:
            out.append(f"flow {name}: `steps` is a non-empty list")
            continue
        for j, step in enumerate(steps, 1):
            if not isinstance(step, dict) or len(step) != 1 or next(iter(step)) not in ACTIONS:
                out.append(f"flow {name} step {j}: one of {', '.join(sorted(ACTIONS))}")
            elif "upload" in step:
                problem = upload_problem(step["upload"])
                if problem:
                    out.append(f"flow {name} step {j}: {problem}")
        out += steps_lint(name, steps)
        for key in ("expect", "forbid", "agreement_ok", "paths", "hide"):
            value = flow.get(key, [])
            if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
                out.append(f"flow {name}: `{key}` is a list of non-empty strings")
    return out


def upload_problem(value) -> str | None:
    """An `upload` step is `[selector, file]`: the file input's selector and a fixture path relative to the proofs
    folder (the folder of steps.json), never absolute and never outside it, so a proof only ever sends a file the
    proofs folder holds."""
    if not (isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) and v.strip() for v in value)):
        return "`upload` is [selector, file] with the file relative to the proofs folder"
    rel = value[1]
    if os.path.isabs(rel) or os.path.normpath(rel).startswith(".."):
        return f"`upload` file {rel!r} is not inside the proofs folder"
    return None


def steps_lint(name, steps: list) -> list[str]:
    """#811: a shot is framed on the criterion's element. Every `wait_for` and `scroll_to` selector sits inside the
    main region (`main >> ...`, `[role=main] ...`), and every shot, the flow's last one included, follows a
    `wait_for` since the previous shot: a `wait` (a timeout) alone never counts."""
    out: list[str] = []
    waited = False   # a scoped wait_for since the previous shot
    pending = False  # a step since the previous shot that changed the page
    for j, step in enumerate(steps, 1):
        if not isinstance(step, dict) or len(step) != 1:
            continue
        action, value = next(iter(step.items()))
        if action in ("wait_for", "scroll_to"):
            sel = value if isinstance(value, str) else ""
            if not MAIN_REGION.match(sel.strip()):
                out.append(f"flow {name} step {j}: `{action}` selector {sel!r} is not scoped to the main region "
                           "(start it with `main >> ` or `[role=main] `; a page-wide text or role selector can match a sidebar)")
            elif action == "wait_for":
                waited = True
        elif action == "screenshot":
            if not waited:
                out.append(f"flow {name} step {j}: a screenshot with no `wait_for` of the criterion's element before it "
                           "since the previous shot (a `wait` timeout alone is refused)")
            waited = False
            pending = False
        elif action in ("goto", "click", "fill", "press", "select", "check", "hover", "upload"):
            pending = True
            waited = False if action != "hover" else waited
    if pending and not waited and not any(isinstance(s, dict) and "screenshot" in s for s in steps[-1:]):
        out.append(f"flow {name}: the flow ends with no `wait_for` of the criterion's element before its closing shot")
    return out


def login_process(root: str, conf: dict) -> tuple[str | None, subprocess.Popen | None]:
    """Start the login command and read its one-use URL; the process stays alive until the driver is done."""
    cmd = conf["login"]
    if not cmd:
        return None, None
    proc = subprocess.Popen(["/bin/bash", "-c", cmd], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL, text=True, start_new_session=True, env=toolchain_env(root))
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    deadline = time.time() + 120
    try:
        while time.time() < deadline:
            if not sel.select(timeout=1):
                if proc.poll() is not None:
                    break
                continue
            line = proc.stdout.readline()
            if not line:
                break
            found = URL_RE.search(line)
            if found:
                return found.group(0), proc
    finally:
        sel.close()
    stop(proc)
    raise Failure("proofs.login printed no URL within 120 s")


def stop(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def fresh_bundle(out: str, keep: tuple[str, ...] = ()) -> None:
    """An earlier bundle in `out` is replaced whole, but for the files `keep` names; a directory that is not a
    bundle is refused."""
    if os.path.isdir(out) and os.listdir(out):
        if not os.path.isfile(os.path.join(out, "manifest.json")):
            raise BadInput(f"{out} holds files and no manifest.json: name an empty directory or a bundle")
        for name in os.listdir(out):
            if name in keep:
                continue
            p = os.path.join(out, name)
            if os.path.isdir(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
    os.makedirs(out, exist_ok=True)


WARMUP_BUDGET_MS = 300000
WARMUP_URL_TIMEOUT_MS = 90000
STEP_TIMEOUT_MS = 30000
# A flow that fails after its page reloaded itself runs again. Each run compiles at least one more lazy part,
# so this is also how many of them one flow can meet cold.
RELOAD_RETRIES = 3
RESET_TIMEOUT_S = 600
DRIVER_TIMEOUT_S = 1800
GLOB_CHARS = set("*?{}[]()|\\^$+")
def reload_hints(manifest: dict) -> list[str]:
    """One hint per flow that has a failed step on the first viewport it ran and passes on a later one: the
    sign of a cold dev server, not yet of an intermittent failure. One hint per flow that ran again on data the
    failed run had saved, because a difference or an error there can come from that data."""
    order = [v["name"] for v in manifest.get("viewports", [])]
    failed = {(e.get("flow"), e.get("viewport")) for e in manifest.get("errors", []) if e.get("step")}
    ran: dict = {}
    for f in manifest.get("files", []):
        ran.setdefault(f.get("flow"), set()).add(f.get("viewport"))
    out = []
    for flow, seen in ran.items():
        views = [v for v in order if v in seen or (flow, v) in failed]
        if views and (flow, views[0]) in failed and any((flow, v) not in failed for v in views[1:]):
            out.append(f"flow {flow} failed on the first viewport ({views[0]}) only: check for a dev-server "
                       "compile reload before you rule it intermittent")
    for flow in dict.fromkeys(r.get("flow") for r in manifest.get("retries", []) if not r.get("data_reset")):
        out.append(f"flow {flow} ran again on the data its failed run saved: set proofs.stack.reset, or make the flow "
                   "safe to run twice")
    return out


def warmup_urls(flows: list[dict], phase: str, seen: set[str] | None = None,
                actions: tuple[str, ...] = ("goto", "wait_for_url")) -> list[str]:
    """The URLs a throwaway pass visits before recording, so a dev server compiles each route once, outside
    the step timeouts: the `goto` targets and the concrete `wait_for_url` targets (no glob or regex
    characters) of the flows that run in `phase` (replay runs the `after` flows), in step order, each once.
    A `before` flow counts only up to its `before` screenshot. `seen` is the set already warmed in this
    process; it is updated."""
    seen = set() if seen is None else seen
    ph = "after" if phase == "replay" else phase
    out: list[str] = []
    for flow in flows:
        if isinstance(flow.get("phases"), list) and ph not in flow["phases"]:
            continue
        steps = list(flow.get("steps") or [])
        if ph == "before" and flow.get("before"):
            for i, s in enumerate(steps):
                shot = s.get("screenshot")
                if shot == flow["before"] or (isinstance(shot, dict) and shot.get("name") == flow["before"]):
                    steps = steps[:i + 1]
                    break
        for step in steps:
            action, arg = next(iter(step.items()))
            if action not in actions or not isinstance(arg, str):
                continue
            target = arg.split("#", 1)[0].strip()
            if not (target.startswith("/") or re.match(r"^https?://", target)) or target.startswith("//"):
                continue
            if action == "wait_for_url" and GLOB_CHARS & set(target.split("?", 1)[0]):
                continue
            if target not in seen:
                seen.add(target)
                out.append(target)
    return out


SIGN_IN_RE = re.compile(r"/(sign-?in|log-?in|sign-?up|auth|sso|session/new)(/|$|\?)", re.I)
NOT_FOUND_RE = re.compile(r"\b404\b|not found|could not be found|doesn'?t exist|does not exist", re.I)
TITLE_RE = re.compile(r"<(title|h1)[^>]*>(.*?)</\1>", re.I | re.S)


def route_problem(status: int, final_url: str, body: str, asked: str) -> str | None:
    """Why a fetched route is not the page a proof wants: an HTTP error (404 first), a redirect to a sign-in page
    the route is not, or a not-found page served with status 200 (its title or heading says so). None when it
    is a page."""
    if status >= 400:
        return f"HTTP {status}"
    if SIGN_IN_RE.search(final_url) and not SIGN_IN_RE.search(asked):
        return f"redirected to sign-in: the proof login does not reach it"
    for m in TITLE_RE.finditer(body[:200000]):
        text = " ".join(re.sub(r"<[^>]+>", " ", m.group(2)).split())
        if NOT_FOUND_RE.search(text):
            return f"the not-found page (status {status}, {m.group(1).lower()} {text[:60]!r})"
    return None


def preflight(base: str, login_url: str | None, flows: list[dict], phase: str) -> list[str]:
    """Request each `goto` of the phase's flows once, with the session the proof login creates, before any
    screenshot. Returns one problem per route that is a 404, a sign-in redirect or a not-found page, each naming
    the route, the status and the final URL; [] when every route is a page."""
    import http.cookiejar
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                         urllib.request.HTTPSHandler(context=ctx))

    def fetch(target: str) -> tuple[int, str, str]:
        try:
            with opener.open(target, timeout=30) as resp:
                return resp.status, resp.geturl(), resp.read(200000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.geturl() or target, ""

    try:
        if login_url:
            fetch(login_url)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return [f"the proof login URL could not be requested: {str(getattr(e, 'reason', None) or e)[:120]}"]
    problems = []
    for route in warmup_urls(flows, phase, actions=("goto",)):
        target = route if route.startswith("http") else base.rstrip("/") + route
        try:
            status, final, body = fetch(target)
        except (urllib.error.URLError, OSError, ValueError) as e:
            problems.append(f"{route}: unreachable ({str(getattr(e, 'reason', None) or e)[:120]})")
            continue
        why = route_problem(status, final, body, target)
        if why:
            problems.append(f"{route}: {why}; HTTP {status}, final URL {final}")
    return problems


def run_driver(argv: list[str], root: str, env: dict, on_reset) -> subprocess.CompletedProcess:
    """Run the driver and answer it: a `{"need": "reset"}` line on its stdout gets `on_reset()` as one JSON line on
    its stdin. Its last other line is the result. The time limit does not count the resets."""
    with tempfile.TemporaryFile("w+") as err:
        proc = subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                text=True)
        left, last, late = DRIVER_TIMEOUT_S, "", threading.Event()

        def expire() -> None:
            late.set()
            proc.kill()

        def arm() -> tuple[threading.Timer, float]:
            timer = threading.Timer(left, expire)
            timer.start()
            return timer, time.time()

        timer, since = arm()
        try:
            for line in proc.stdout:
                if not line.startswith('{"need":'):
                    last = line.strip() or last
                    continue
                timer.cancel()
                left -= time.time() - since
                answer = on_reset()
                timer, since = arm()
                proc.stdin.write(json.dumps(answer) + "\n")
                proc.stdin.flush()
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            try:
                proc.stdin.close()
            except OSError:
                pass
        if late.is_set():
            raise Failure(f"the driver did not finish in {DRIVER_TIMEOUT_S} s")
        err.seek(0)
        return subprocess.CompletedProcess(argv, proc.returncode, last, err.read())


def flow_record(flow: dict) -> dict:
    """What the manifest keeps of a flow: its digest (a changed flow is retaken) and the rules `verify` checks."""
    return {"sha": hashlib.sha256(json.dumps(flow, sort_keys=True).encode()).hexdigest(),
            **{k: flow[k] for k in ("expect", "forbid", "agreement_ok") if flow.get(k)}}


UI_KEYS = ("hide_selectors", "pin_storage", "pin_cookies")


def ui_settings(conf: dict) -> dict:
    """The profile keys that change how every capture looks: in the driver's spec, and in the manifest."""
    return {k: conf[k] for k in UI_KEYS if conf.get(k)}


def affected(flows: list[dict], old: dict, bundle: str, changed: list[str], conf: dict) -> tuple[list[dict], str]:
    """The flows `--since` takes again, and why when it is all of them. A flow is kept only when everything says its
    captures still hold: it names `paths`, none of them changed, its definition and its files are as recorded, and
    it had no error. A changed file of `proofs.stack.seed_paths` retakes all, and so does a changed file of
    `proofs.gui.paths` that no flow's `paths` names."""
    if any(glob_hit(c, conf["stack"]["seed_paths"]) for c in changed):
        return flows, "the seed data changed"
    if old.get("viewports") != conf["gui"]["viewports"]:
        return flows, "the viewports changed"
    if (old.get("ui") or {}) != ui_settings(conf):
        return flows, "the pinned UI state or the hidden selectors changed"
    claimed = [p for flow in flows for p in flow.get("paths") or []]
    lost = next((c for c in changed if glob_hit(c, conf["gui"]["paths"]) and not glob_hit(c, claimed)), None)
    if lost:
        return flows, f"no flow's `paths` names the changed GUI file {lost}"
    records = old.get("flows") or {}
    failed = {e.get("flow") for e in old.get("errors", []) + old.get("page_errors", [])}
    run = []
    for flow in flows:
        name = flow["name"]
        entries = [f for f in old.get("files", []) if f.get("flow") == name]
        complete = entries and all(f.get("kind") != "error-image" and all(
            os.path.isfile(os.path.join(bundle, f[k])) for k in ("file", "text") if f.get(k)) for f in entries)
        if (not flow.get("paths") or name in failed or not complete
                or (records.get(name) or {}).get("sha") != flow_record(flow)["sha"]
                or any(glob_hit(c, flow["paths"]) for c in changed)):
            run.append(flow)
    return run, ""


def capture(root: str, did: str, phase: str, steps: str | None = None, out: str | None = None,
            keep_stack: bool = False, pdir: str | None = None, driver_env: dict | None = None,
            warmup: bool = True, check_routes: bool = True, since: str | None = None, retake_all: bool = False) -> dict:
    conf = proofs_conf(root)
    home = proofs_dir(root, did, pdir)
    steps = steps or os.path.join(home, "steps.json")
    spec = load_steps(steps)
    out = os.path.abspath(out or os.path.join(home, phase))
    flows = [f for f in spec["flows"] if ("after" if phase == "replay" else phase) in f.get("phases", ["before", "after"])]
    run, kept, old, why = flows, [], None, ""
    if since is not None:
        mpath = os.path.join(out, "manifest.json")
        if phase != "after" or not os.path.isfile(mpath):
            raise BadInput("--since retakes part of an earlier `after` bundle: capture without it")
        old = read_json(mpath)
        changed = git(root, "ls-files", "--others", "--exclude-standard").split("\n")
        if since:
            changed += git(root, "diff", "--name-only", "--no-renames", since).split("\n")
        # always from the bundle's head too: a later REV must not keep a capture an earlier commit made stale
        try:
            if not old.get("head"):
                raise Failure("no head")
            changed += git(root, "diff", "--name-only", "--no-renames", old["head"]).split("\n")
            run, why = affected(flows, old, out, [c for c in changed if c], conf)
        except Failure:
            run, why = flows, "the bundle's head is not in this checkout"
        if retake_all:
            run, why = flows, "--retake-all"
        elif not conf["stack"]["seed_paths"]:
            print("note: proofs.stack.seed_paths is not set, so --since cannot see a seed change; pass --retake-all "
                  "when the demo data or the seed changed", file=sys.stderr)
        keep = {f["name"] for f in flows} - {f["name"] for f in run}
        kept = [dict(f, kept=f.get("kept") or old.get("head")) for f in old.get("files", []) if f.get("flow") in keep]
    result: dict = {}
    # `itest` writes into this bundle before the capture does: its record and log of this head stay
    head = git(root, "rev-parse", "HEAD")
    mpath = os.path.join(out, "manifest.json")
    tested = read_json(mpath).get("itest") if os.path.isfile(mpath) else None
    if tested and tested.get("head") != head:
        tested = None
    if old is None:
        fresh_bundle(out, keep=("itest.log",) if tested else ())
        if tested:  # written at once, so a capture that fails does not lose the record
            write_json(mpath, {"version": 1, "dossier": did, "phase": phase, "head": head, "created": now(),
                               "files": [], "page_errors": [], "console_errors": [], "itest": tested,
                               "errors": [{"flow": "capture", "viewport": "-", "step": 0,
                                           "message": "the capture did not finish"}]})
    else:
        # the old verdict no longer describes the bundle; the files of every flow taken again go
        if os.path.isfile(os.path.join(out, "verify.json")):
            os.remove(os.path.join(out, "verify.json"))
        for entry in old.get("files", []):
            if entry.get("flow") not in {f.get("flow") for f in kept}:
                for name in (entry.get("file"), entry.get("text")):
                    if name and os.path.isfile(os.path.join(out, name)):
                        os.remove(os.path.join(out, name))
    if run:
        node = tool(root, "node")
        if not node:
            raise Failure("node is not found (PATH, `mise env` in the checkout, mise shims, Homebrew): "
                          "the capture driver runs on node with the repository's Playwright")
        ensure_playwright(root, os.path.join(os.path.abspath(root), conf["gui"]["playwright_from"]),
                          any(f.get("video") for f in run))
        st = stack_up(root)
        login_proc = None
        try:
            url = st.get("url") or base_url(root, conf)
            ensure_route(root, conf, url)
            env = dict(toolchain_env(root), **(driver_env or {}))
            if check_routes:
                # a login URL is one-use: the preflight takes its own, the driver's stays unspent
                pre_url, pre_proc = login_process(root, conf) if spec.get("login", True) else (None, None)
                try:
                    bad_routes = preflight(url, pre_url, run, phase)
                finally:
                    stop(pre_proc)
                if bad_routes:
                    raise Failure("PROOF-PREFLIGHT: blocked before any screenshot; fix the route in steps.json, or raise "
                                  "the proof login's role in the worktree's own database for the capture (restore it "
                                  "afterwards, log it as a ruling):\n  " + "\n  ".join(bad_routes))
            if spec.get("login", True):
                login_url, login_proc = login_process(root, conf)
                if login_url:
                    env["ASD_PROOF_LOGIN_URL"] = login_url
            run_spec = {"base_url": url, "out": out, "viewports": conf["gui"]["viewports"],
                        "playwright_from": os.path.join(os.path.abspath(root), conf["gui"]["playwright_from"]),
                        "login": spec.get("login", True), "flows": run, "phase": phase,
                        "files_dir": os.path.dirname(os.path.abspath(steps)),
                        "warmup": warmup_urls(run, phase) if warmup else [],
                        "warmup_budget_ms": WARMUP_BUDGET_MS, "warmup_url_timeout_ms": WARMUP_URL_TIMEOUT_MS,
                        "step_timeout_ms": STEP_TIMEOUT_MS, "reload_retries": RELOAD_RETRIES,
                        "reset": bool(conf["stack"]["reset"]), **ui_settings(conf)}
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump(run_spec, f)
                spec_file = f.name

            def on_reset() -> dict:
                """What the driver asks for between a failed run and its rerun."""
                nonlocal login_proc
                error = stack_reset(root, conf)
                if error:
                    return {"ok": False, "error": error}
                # The reset may have ended the session of the first login, and a login URL is one-use.
                login_url = None
                if spec.get("login", True):
                    stop(login_proc)
                    login_url, login_proc = login_process(root, conf)
                return {"ok": True, "login_url": login_url}

            try:
                r = run_driver([node, DRIVER, "--spec", spec_file], root, env, on_reset)
            finally:
                os.remove(spec_file)
            try:
                result = json.loads((r.stdout.strip().split("\n") or ["{}"])[-1])
            except ValueError:
                raise Failure(f"the driver printed no result (exit {r.returncode}): {r.stderr.strip()[:300]}")
            if result.get("fatal"):
                raise Failure(f"the driver did not run: {result['fatal']}")
            for line in result.get("warmup_log", []):
                print(f"warmup: {line}", file=sys.stderr)
            for r in result.get("retries", []):
                data = "data reset" if r.get("data_reset") else "data not reset"
                print(f"retry: flow {r['flow']} ({r['viewport']}) step {r['step']}: {r['reason']}; {data}", file=sys.stderr)
        finally:
            stop(login_proc)
            if st.get("started") and not keep_stack:
                stack_down(root)
    with open(steps, "rb") as f:
        steps_sha = hashlib.sha256(f.read()).hexdigest()
    manifest = {"version": 1, "dossier": did, "phase": phase, "head": head,
                "created": now(), "steps_sha256": steps_sha, "viewports": conf["gui"]["viewports"],
                "flows": {f["name"]: flow_record(f) for f in flows}, "ui": ui_settings(conf),
                "files": kept + result.get("files", []), "errors": result.get("errors", []),
                "page_errors": result.get("page_errors", []), "console_errors": result.get("console_errors", []),
                "retries": result.get("retries", [])}
    if tested:
        manifest["itest"] = tested
    if old is not None:
        names = {f.get("flow") for f in kept}
        manifest["console_errors"] += [e for e in old.get("console_errors", []) if e.get("flow") in names]
        manifest["retries"] += [r for r in old.get("retries", []) if r.get("flow") in names]
    write_json(os.path.join(out, "manifest.json"), manifest)
    res = {"bundle": out, "files": len(manifest["files"]), "errors": manifest["errors"],
           "page_errors": len(manifest["page_errors"]), "retries": manifest["retries"],
           "hints": reload_hints(manifest)}
    if old is not None:
        res.update(retaken=[f["name"] for f in run], kept=len(kept), **({"all_because": why} if why else {}))
    return res


# ---------------------------------------------------------------------------------------------------------
# integration tests
# ---------------------------------------------------------------------------------------------------------

def default_tests(root: str, did: str) -> list[str]:
    text = dossier_text(root, did)
    seen: list[str] = []
    for c in criteria(text):
        owner = c["owner"]
        if owner and owner not in seen and os.path.exists(os.path.join(root, owner)):
            seen.append(owner)
    return seen


def itest(root: str, did: str, tests: list[str] | None = None, out: str | None = None, with_stack: bool = False,
          pdir: str | None = None) -> dict:
    conf = proofs_conf(root)
    cmd = conf["integration_tests"]
    if not cmd:
        raise BadInput("proofs.integration_tests is not set: the profile names no integration-test command")
    home = proofs_dir(root, did, pdir)
    tests = tests if tests else default_tests(root, did)
    if not tests:
        raise BadInput("no tests to run: pass --tests, or give the criteria `owner:` test files that exist")
    quoted = " ".join(shlex.quote(t) for t in tests)
    command = cmd.replace("{tests}", quoted) if "{tests}" in cmd else f"{cmd} {quoted}"
    out = os.path.abspath(out or os.path.join(home, "after"))
    os.makedirs(out, exist_ok=True)
    log = os.path.join(out, "itest.log")
    st = stack_up(root) if with_stack else {}
    try:
        with open(log, "w") as f:
            started = time.time()
            r = subprocess.run(["/bin/bash", "-c", command], cwd=root, stdout=f, stderr=subprocess.STDOUT,
                               timeout=3600, env=toolchain_env(root))
    finally:
        if st.get("started"):
            stack_down(root)
    record = {"command": command, "tests": tests, "exit": r.returncode, "log": "itest.log", "head": git(root, "rev-parse", "HEAD"),
              "seconds": round(time.time() - started, 1), "summary": tail(log, 12)[-1500:]}
    mpath = os.path.join(out, "manifest.json")
    manifest = read_json(mpath) if os.path.isfile(mpath) else {
        "version": 1, "dossier": did, "phase": os.path.basename(out), "head": git(root, "rev-parse", "HEAD"),
        "created": now(), "files": [], "errors": [], "page_errors": [], "console_errors": []}
    manifest["itest"] = record
    write_json(mpath, manifest)
    write_json(os.path.join(home, "itest.json"), {"tests": tests})
    return {"bundle": out, "exit": r.returncode, "tests": tests, "log": log}


# ---------------------------------------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------------------------------------

def png_size(path: str) -> tuple[int, int] | None:
    with open(path, "rb") as f:
        head = f.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def check_video(path: str) -> list[str]:
    """ffprobe must read a video stream with a duration, and ffmpeg must decode every frame, both silently."""
    problems: list[str] = []
    bins = {t: shutil.which(t, path=base_tool_path()) for t in ("ffprobe", "ffmpeg")}
    for name, found in bins.items():
        if not found:
            return [f"{os.path.basename(path)}: {name} is not installed (brew install ffmpeg), so the video is not verified"]
    r = subprocess.run([bins["ffprobe"], "-v", "error", "-show_streams", "-show_format", path], capture_output=True,
                       text=True, timeout=120)
    if r.returncode != 0 or r.stderr.strip():
        problems.append(f"{os.path.basename(path)}: ffprobe: {(r.stderr.strip() or 'exit %d' % r.returncode)[:200]}")
    elif "codec_type=video" not in r.stdout:
        problems.append(f"{os.path.basename(path)}: ffprobe finds no video stream")
    else:
        durations = [float(m) for m in re.findall(r"^duration=([0-9.]+)$", r.stdout, re.M)]
        if not durations or max(durations) <= 0:
            problems.append(f"{os.path.basename(path)}: ffprobe reads no duration")
    r = subprocess.run([bins["ffmpeg"], "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True, text=True,
                       timeout=600)
    if r.returncode != 0 or r.stderr.strip():
        problems.append(f"{os.path.basename(path)}: ffmpeg decode: {(r.stderr.strip() or 'exit %d' % r.returncode)[:200]}")
    return problems


def verify(root: str, did: str, bundle: str | None = None, pdir: str | None = None) -> dict:
    home = proofs_dir(root, did, pdir)
    bundle = os.path.abspath(bundle or os.path.join(home, "after"))
    mpath = os.path.join(bundle, "manifest.json")
    if not os.path.isfile(mpath):
        raise BadInput(f"no manifest.json in {bundle}")
    m = read_json(mpath)
    problems: list[str] = []
    warnings: list[str] = []
    widths = {v["name"]: v["width"] for v in m.get("viewports", [])}
    images = videos = 0
    for entry in m.get("files", []):
        path = os.path.join(bundle, entry["file"])
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            problems.append(f"{entry['file']}: missing or empty")
            continue
        if entry["kind"] in ("image", "error-image"):
            size = png_size(path)
            if not size:
                problems.append(f"{entry['file']}: not a PNG")
                continue
            images += entry["kind"] == "image"
            want = widths.get(entry.get("viewport"))
            if want and size[0] % want and not entry.get("element"):
                problems.append(f"{entry['file']}: {size[0]} px wide, not a multiple of the {entry['viewport']} "
                                f"viewport's {want} px")
            if os.path.getsize(path) < 1500:
                warnings.append(f"{entry['file']}: {os.path.getsize(path)} bytes, possibly a blank page")
        elif entry["kind"] == "video":
            videos += 1
            problems.extend(check_video(path))
    for e in m.get("errors", []):
        problems.append(f"flow {e.get('flow')} ({e.get('viewport')}) step {e.get('step')}: {e.get('message')}")
    waivers = proofs_conf(root).get("waived_page_errors") or []
    waived = []
    for e in m.get("page_errors", []):
        w = next((w for w in waivers if w["match"] in str(e.get("message") or "")), None)
        if w:   # the owner ruled this exact error a known issue outside the change: kept in the bundle, named, not a failure
            waived.append({"flow": e.get("flow"), "viewport": e.get("viewport"), "message": e.get("message"), "reason": w["reason"]})
            warnings.append(f"waived page error in {e.get('flow')} ({e.get('viewport')}): {w['reason']}")
            continue
        problems.append(f"uncaught page error in {e.get('flow')} ({e.get('viewport')}): {e.get('message')}")
    for e in m.get("console_errors", [])[:10]:
        warnings.append(f"console error in {e.get('flow')} ({e.get('viewport')}): {e.get('message')}")
    it = m.get("itest")
    if it is not None and it.get("exit") != 0:
        problems.append(f"integration tests failed (exit {it.get('exit')}): {it.get('command')}")
    if m.get("phase") == "after":
        before = os.path.join(home, "before", "manifest.json")
        if os.path.isfile(before):
            base = read_json(before)
            if (base.get("ui") or {}) != (m.get("ui") or {}):
                warnings.append("the before and after bundles were captured with different pinned UI state or hidden "
                                "selectors: capture the base again in a throwaway worktree")
            have = {(f.get("flow"), f.get("shot"), f.get("viewport")) for f in base.get("files", [])
                    if f.get("kind") == "image"}
            for f in m.get("files", []):
                if f.get("kind") == "image" and (f.get("flow"), f.get("shot"), f.get("viewport")) not in have:
                    warnings.append(f"{f['file']}: no before capture of the same flow, shot and viewport")
        elif any(f.get("kind") == "image" for f in m.get("files", [])):
            warnings.append("no before bundle: the after captures have nothing to compare with")
    if not m.get("files") and it is None:
        problems.append("the bundle holds no capture and no integration-test run")
    dossier = find_dossier(root, did)  # a quick fix has none
    rows = proof_checks.scenario_rows(section(dossier_text(root, did), "## Proof scenario")) if dossier else []
    set_bad, set_warn = proof_checks.set_problems(bundle, m, proofs_conf(root)["forbid_text"], rows,
                                                  None if m.get("phase") == "before" else os.path.join(home, "before"))
    problems += set_bad
    warnings += set_warn
    result = {"ok": not problems, "bundle": bundle, "phase": m.get("phase"), "head": m.get("head"),
              "images": images, "videos": videos, "itest": None if it is None else ("green" if it.get("exit") == 0 else "red"),
              "problems": problems, "warnings": warnings, "waived": waived, "retries": m.get("retries", []), "hints": reload_hints(m), "checked": now()}
    write_json(os.path.join(bundle, "verify.json"), result)
    return result


def retry_note(retries: list[dict]) -> str:
    """The part of the PROOF-VERIFY line that names each flow and viewport the driver ran again, and says when a
    rerun met the data of the failed run."""
    count: dict = {}
    for r in retries:
        key = f"{r.get('flow')} {r.get('viewport')}"
        count[key] = count.get(key, 0) + 1
    if not count:
        return ""
    unreset = "" if all(r.get("data_reset") for r in retries) else " (data not reset: set proofs.stack.reset)"
    return ", retried after a page reload: " + ", ".join(f"{k} x{n}" for k, n in count.items()) + unreset


def verify_line(v: dict) -> str:
    head = (v.get("head") or "")[:10]
    what = f"{v['images']} images, {v['videos']} videos, itest {v['itest'] or 'not run'}"
    again = retry_note(v.get("retries", []))
    if v["ok"]:
        return f"PROOF-VERIFY: ok on {head} ({v['phase']}) — {what}{again}"
    return f"PROOF-VERIFY: failed on {head} ({v['phase']}) — {what}{again}; " + "; ".join(v["problems"][:3] + v.get("hints", [])[:2])


# ---------------------------------------------------------------------------------------------------------
# VRT: the local tag check, and CI's result
# ---------------------------------------------------------------------------------------------------------

def gh_cmd() -> list[str]:
    return shlex.split(os.environ["ASD_GH"]) if os.environ.get("ASD_GH") else git_host.command(".")


def gh(*args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(gh_cmd() + list(args), capture_output=True, text=True, timeout=timeout)


def vrt(root: str, local: bool = False, pr: str | None = None) -> tuple[dict, int]:
    conf = proofs_conf(root)["vrt"]
    if local:
        if not conf["local_check"]:
            return {"local": "skipped — proofs.vrt.local_check is not set"}, 0
        r = shell(root, conf["local_check"], timeout=900)
        return {"local": "green" if r.returncode == 0 else "red", "exit": r.returncode,
                "output": (r.stdout + r.stderr).strip()[-1500:]}, 0 if r.returncode == 0 else 1
    if not pr:
        raise BadInput("vrt needs --local or --pr URL")
    if not conf["ci_check"] and not conf["comment_marker"]:
        return {"state": "skipped — proofs.vrt.ci_check and comment_marker are not set"}, 0
    out: dict = {"pr": pr, "check": None, "comment": None}
    if conf["ci_check"]:
        r = gh("pr", "checks", pr, "--json", "name,state,link,bucket")
        if r.returncode not in (0, 8):  # 8: some checks pending
            return {"error": f"gh pr checks: {r.stderr.strip()[:200]}"}, 1
        try:
            checks = json.loads(r.stdout or "[]")
        except ValueError:
            return {"error": "gh pr checks printed no JSON"}, 1
        hits = [c for c in checks if fnmatch.fnmatchcase(c.get("name", ""), conf["ci_check"])]
        out["check"] = hits[-1] if hits else None
    if conf["comment_marker"]:
        r = gh("pr", "view", pr, "--json", "comments")
        if r.returncode != 0:
            return {"error": f"gh pr view: {r.stderr.strip()[:200]}"}, 1
        try:
            comments = json.loads(r.stdout or "{}").get("comments", [])
        except ValueError:
            return {"error": "gh pr view printed no JSON"}, 1
        bodies = [c.get("body", "") for c in comments if conf["comment_marker"] in c.get("body", "")]
        if bodies:
            body = bodies[-1]
            links = re.findall(r"\]\((https?://[^)\s]+)\)", body) or URL_RE.findall(body)
            out["comment"] = {"report_url": links[0] if links else None, "excerpt": body[:1500]}
    bucket = (out["check"] or {}).get("bucket")
    if out["check"] is None and out["comment"] is None:
        out["state"] = "absent"
    elif bucket in ("pending",) or (out["check"] is None and conf["ci_check"]):
        out["state"] = "pending"
    elif bucket == "skipping":
        out["state"] = "skipped"
    else:
        out["state"] = "fail" if bucket in ("fail", "cancel") else "pass"
    return out, 0 if out["state"] in ("pass", "fail", "skipped") else 2


def vrt_line(res: dict) -> str:
    if "local" in res:
        return f"VRT-LOCAL: {res['local']}"
    if "state" in res and "pr" not in res:
        return f"VRT: {res['state']}"
    url = (res.get("comment") or {}).get("report_url") or (res.get("check") or {}).get("link") or "no report link"
    name = (res.get("check") or {}).get("name", "no check")
    return f"VRT: {res['state']} — {name} — {url}"


# ---------------------------------------------------------------------------------------------------------
# replay and attach
# ---------------------------------------------------------------------------------------------------------

def replay(root: str, did: str, out: str, pdir: str | None = None, driver_env: dict | None = None,
           warmup: bool = True) -> dict:
    """The saved proofs of one dossier, run again on this checkout (a combined batch branch): the GUI steps, the
    integration tests the proof ran, then the checks. The bundle lands in `out` with its manifest."""
    home = proofs_dir(root, did, pdir)
    conf = proofs_conf(root)
    out = os.path.abspath(out)
    result: dict = {"bundle": out, "dossier": did}
    ran = False
    if os.path.isfile(os.path.join(home, "steps.json")):
        result["capture"] = capture(root, did, "replay", out=out, keep_stack=False, pdir=pdir, driver_env=driver_env,
                                   warmup=warmup)
        ran = True
    else:
        fresh_bundle(out)
    saved = os.path.join(home, "itest.json")
    if conf["integration_tests"] and os.path.isfile(saved):
        result["itest"] = itest(root, did, read_json(saved)["tests"], out=out, pdir=pdir)
        ran = True
    if not ran:
        raise BadInput(f"no saved proof for {did} in {home}: neither steps.json nor itest.json")
    m = read_json(os.path.join(out, "manifest.json"))
    m["phase"] = "replay"
    write_json(os.path.join(out, "manifest.json"), m)
    result["verify"] = verify(root, did, out, pdir)
    return result


def tracker_script() -> str:
    return os.environ.get("ASD_TRACKER_SCRIPT") or os.path.join(HERE, "tracker.py")


def tracker(root: str, *args: str) -> tuple[int, str]:
    script = tracker_script()
    if not os.path.isfile(script):
        return 3, "scripts/tracker.py is not installed"
    r = subprocess.run([sys.executable, script, *args, "--root", root], capture_output=True, text=True, timeout=300)
    return r.returncode, (r.stdout.strip() if r.returncode == 0 else (r.stderr or r.stdout).strip()[:300])


def pr_body_with(body: str, section_text: str) -> str:
    """`body` with the section that has `section_text`'s heading (`## Proofs`, or `## Proofs — <ID>` for one member
    of a batch) replaced by `section_text`, or with it put first: the proof images are the top of the PR body, where a
    reviewer looks first. Other members' sections are kept."""
    lines = body.split("\n")
    heading = section_text.split("\n", 1)[0].strip()
    start = next((i for i, l in enumerate(lines) if l.strip() == heading), None)
    if start is None:
        return section_text.rstrip("\n") + ("\n\n" + body.lstrip("\n") if body.strip() else "\n")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[:start] + section_text.rstrip("\n").split("\n") + [""] + lines[end:]).rstrip("\n") + "\n"


def section_markdown(bundles: list[tuple[str, dict, dict]], links: dict, method: str, ticket: str | None,
                     ticket_note: str, vrt_text: str | None, member: str | None = None,
                     inline_refs: dict | None = None) -> str:
    """`inline_refs` ({(side, file): staged file name}) is set for `pr-inline`: each capture then shows as
    `![alt](./<staged name>)`, which `gh pr edit --attach` rewrites to the uploaded asset URL."""
    out = [f"## Proofs — {member}" if member else "## Proofs", SECTION_MARK, ""]
    after = next((m for _, m, _ in bundles if m.get("phase") in ("after", "replay")), None) or bundles[-1][1]
    ver = next((v for _, m, v in bundles if m is after), {})
    it = after.get("itest")
    if it:
        state = "green" if it.get("exit") == 0 else "red"
        out.append(f"- Integration tests: **{state}** — `{it['command']}` ({len(it.get('tests', []))} test files, "
                   f"{it.get('seconds')} s), on `{(after.get('head') or '')[:10]}`.")
    else:
        out.append("- Integration tests: not part of this proof.")
    out.append(f"- Checks: {ver.get('images', 0)} screenshots and {ver.get('videos', 0)} videos checked "
               "(PNG size per viewport; each video read by ffprobe and decoded whole by ffmpeg); "
               f"{'no problem' if ver.get('ok') else 'problems: ' + '; '.join(ver.get('problems', [])[:3])}.")
    for reason in dict.fromkeys(w["reason"] for w in ver.get("waived") or []):
        n = sum(1 for w in ver["waived"] if w["reason"] == reason)
        out.append(f"- Waived page error ({n} capture{'s' if n != 1 else ''}, owner ruling in the repository profile): {reason}")
    if vrt_text:
        out.append(f"- Visual regression (CI): {vrt_text}")
    if inline_refs:
        where = "attached to this PR" + (f" and ticket {ticket}" if ticket and links else "")
    else:
        where = f"ticket {ticket}" if method in ("ticket-links", "pr-inline") and ticket else method
    out.append(f"- Captures: {where}. {ticket_note}".rstrip())
    rows = {}
    for _, m, _ in bundles:
        for f in m.get("files", []):
            if f.get("kind") not in ("image", "video"):
                continue
            key = (str(f.get("criterion")), f.get("flow"), f.get("shot") or "video", f.get("viewport"))
            rows.setdefault(key, {})["before" if m.get("phase") == "before" else "after"] = f
    if rows:
        out += ["", "| Criterion | Flow | Shot | Viewport | Before | After |", "|---|---|---|---|---|---|"]
        for (crit, flow, shot, vp), pair in sorted(rows.items()):
            cells = []
            for side in ("before", "after"):
                f = pair.get(side)
                if not f:
                    cells.append("—")
                    continue
                ref = (inline_refs or {}).get((side, f["file"]))
                link = links.get((side, f["file"]))
                if ref:
                    alt = re.sub(r"[\[\]|\n]", " ", f"{side} {crit} {flow} {shot} {vp}")
                    cells.append(f"![{alt}](./{ref})")
                else:
                    cells.append(f"[{f['file']}]({link})" if link else f"`{f['file']}` (not uploaded)")
                if f.get("kept"):
                    cells[-1] += f" (kept from `{f['kept'][:10]}`)"
            out.append(f"| {crit} | {flow} | {shot} | {vp} | {cells[0]} | {cells[1]} |")
    return "\n".join(out) + "\n"


def repo_web(root: str) -> str | None:
    r = gh("repo", "view", "--json", "url", "-q", ".url")
    return r.stdout.strip() or None if r.returncode == 0 else None


def attach_bundles(root: str, did: str, bundle: str, pdir: str | None, member: bool) -> tuple[str, list]:
    """The verified bundle to attach and the bundles it shows: the before bundle (when there is one), then it."""
    if member and not os.path.isfile(os.path.join(bundle, "manifest.json")) and os.path.isdir(os.path.join(bundle, did)):
        bundle = os.path.join(bundle, did)
    home = proofs_dir(root, did, pdir)
    bundle = os.path.abspath(bundle)
    vpath = os.path.join(bundle, "verify.json")
    if not os.path.isfile(vpath):
        raise BadInput(f"{bundle} is not verified: run `proof_run.py verify` first")
    v = read_json(vpath)
    if not v.get("ok"):
        raise Failure(f"{bundle} failed its checks; fix the proof before it is attached: " + "; ".join(v["problems"][:3]))
    bundles = []
    before = os.path.join(home, "before")
    m = read_json(os.path.join(bundle, "manifest.json"))
    if m.get("phase") == "after" and os.path.isfile(os.path.join(before, "manifest.json")) and before != bundle:
        bv = os.path.join(before, "verify.json")
        base = read_json(os.path.join(before, "manifest.json"))
        shown = proof_checks.forbidden_problems(proof_checks.shots(before, base), proofs_conf(root)["forbid_text"])[0]
        if shown:
            raise Failure("the before bundle is published too; fix it before anything is attached: " + "; ".join(shown[:3]))
        bundles.append((before, base, read_json(bv) if os.path.isfile(bv) else {}))
    bundles.append((bundle, m, v))
    return bundle, bundles


def upload_list(root: str, did: str, bundle: str, pdir: str | None = None, member: bool = False) -> list[dict]:
    """`uploads`: the captures `attach` puts on the ticket, for a tracker the session reaches through MCP tools
    (`tracker.via: mcp`): one {key, path, title, contentType, size} per image or video. The session uploads each one
    and passes {key: url} back to `attach --ticket-urls`."""
    import mimetypes
    bundle, bundles = attach_bundles(root, did, bundle, pdir, member)
    out = []
    for d, man, _ in bundles:
        side = "before" if man.get("phase") == "before" else "after"
        for f in man.get("files", []):
            if f.get("kind") in ("image", "video"):
                path = os.path.join(d, f["file"])
                out.append({"key": f"{side}/{f['file']}", "path": path, "title": f"proof {side}: {f['file']}",
                            "contentType": mimetypes.guess_type(path)[0] or "application/octet-stream",
                            "size": os.path.getsize(path)})
    return out


def put_uploads(manifest: str) -> tuple[list[str], bool]:
    """`put-uploads`: PUT every file of a JSON manifest (a list of {path, url, headers}: the file, the signed URL and
    the request headers `prepare_attachment_upload` returned) with the standard library. One line per file, `OK <path>`
    or `FAIL <path>: <status or error>`. A failed file never stops the others; the flag is True when all went through."""
    entries = read_json(manifest)
    if not isinstance(entries, list):
        raise BadInput(f"--manifest {manifest} is not a JSON list of {{path, url, headers}}")
    lines, all_ok = [], True
    for e in entries:
        path = e.get("path") if isinstance(e, dict) else None
        try:
            if not isinstance(path, str) or not isinstance(e.get("url"), str):
                raise ValueError("entry needs a string path and url")
            hdrs = e.get("headers") or {}
            if isinstance(hdrs, list):  # a list of {name|key, value} pairs, as an MCP result may give it
                hdrs = {h.get("name") or h.get("key"): h.get("value") for h in hdrs if isinstance(h, dict)}
            with open(path, "rb") as fh:
                data = fh.read()
            req = urllib.request.Request(e["url"], data=data, method="PUT",
                                         headers={str(k): str(v) for k, v in hdrs.items()})
            with urllib.request.urlopen(req, timeout=300) as resp:
                status = resp.status
            if 200 <= status < 300:
                lines.append(f"OK {path}")
            else:
                raise ValueError(f"status {status}")
        except urllib.error.HTTPError as ex:
            all_ok = False
            lines.append(f"FAIL {path}: status {ex.code}")
        except (OSError, ValueError, urllib.error.URLError) as ex:
            all_ok = False
            lines.append(f"FAIL {path}: {ex}")
    return lines, all_ok


ASSET_URL = re.compile(r"https://github\.com/user-attachments/assets/[0-9A-Za-z-]+")
PR_INLINE_MAX = 50


def gh_run(*args: str, timeout: int = 180, env: dict | None = None, cwd: str | None = None) -> subprocess.CompletedProcess:
    """`gh`, but a timeout is a result (exit 124), not an exception: the upload of `--attach` can succeed while the
    final GraphQL save times out, so the caller must go and look at the PR instead of trusting the exit code."""
    try:
        return subprocess.run(gh_cmd() + list(args), capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, **(env or {})}, cwd=cwd)
    except subprocess.TimeoutExpired as e:
        return subprocess.CompletedProcess(args, 124, "", f"timed out after {timeout} s: {e}")


def gh_has_attach() -> bool:
    r = gh_run("pr", "edit", "--help", timeout=30)
    return "--attach" in (r.stdout + r.stderr)


def pr_inline_publish(pr: str, section: str, staged: dict, refs: dict, stage_dir: str, alts: dict) -> tuple[bool, str]:
    """Save the PR body with `section` (its `![alt](./name)` references) and upload the staged captures through
    `gh pr edit --attach`. Verified by reading the body back: every capture must show as a
    github.com/user-attachments/assets URL and no `./` reference may be left. A save that timed out is retried once
    with `GH_DEBUG=api`; if it times out again, the uploaded asset URLs are read from that debug output and the body
    is saved through REST. Returns (ok, how or the reason)."""
    names = list(staged)
    need = len(names)

    def read_body() -> str | None:
        r = gh_run("pr", "view", pr, "--json", "body", "-q", ".body", timeout=60)
        return r.stdout.rstrip("\n") if r.returncode == 0 else None

    def verified(body: str | None) -> bool:
        return bool(body) and len(set(ASSET_URL.findall(body))) >= need \
            and not any(f"](./{n})" in body for n in names)

    def edit(env: dict | None) -> subprocess.CompletedProcess:
        cur = read_body()
        if cur is None:
            return subprocess.CompletedProcess([], 1, "", "gh pr view: could not read the PR body")
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(pr_body_with(cur, section))
            body_file = f.name
        try:
            args = ["pr", "edit", pr, "--body-file", body_file]
            for n in names:
                args += ["--attach", f"./{n}#{alts[n]}"]
            return gh_run(*args, env=env, cwd=stage_dir)
        finally:
            os.remove(body_file)

    r = edit(None)
    if verified(read_body()):
        return True, "gh pr edit --attach"
    first = (r.stderr or r.stdout).strip()[:120]
    r = edit({"GH_DEBUG": "api"})
    if verified(read_body()):
        return True, "gh pr edit --attach (second try)"
    urls = list(dict.fromkeys(ASSET_URL.findall(r.stderr + r.stdout)))
    if len(urls) == need:
        cur = read_body()
        m = re.search(r"github\.com/([^/]+)/([^/]+)/pull/(\d+)", pr)
        if not m:
            v = gh_run("pr", "view", pr, "--json", "url", "-q", ".url", timeout=60)
            m = re.search(r"github\.com/([^/]+)/([^/]+)/pull/(\d+)", v.stdout)
        if cur is not None and m:
            body = pr_body_with(cur, section)
            for n, u in zip(names, urls):
                body = body.replace(f"](./{n})", f"]({u})")
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
                f.write(body)
                body_file = f.name
            try:
                gh_run("api", "-X", "PATCH", f"repos/{m[1]}/{m[2]}/pulls/{m[3]}", "-F", f"body=@{body_file}", "--silent", timeout=120)
            finally:
                os.remove(body_file)
            if verified(read_body()):
                return True, "uploaded by gh --attach, body saved through the REST API after the GraphQL save timed out"
    return False, (f"the PR body does not show {need} uploaded captures after `gh pr edit --attach` "
                   f"(twice) and the REST fallback: {first or (r.stderr or r.stdout).strip()[:120]}")


def attach(root: str, did: str, bundle: str, pr: str | None = None, dry_run: bool = False,
           pdir: str | None = None, vrt_text: str | None = None, member: bool = False,
           ticket_urls: dict | None = None) -> dict:
    """Attach one dossier's verified bundle. A batch passes its combined directory (one replay bundle per member,
    `<dir>/<ID>`) as `bundle` with `member=True`: this dossier's sub-bundle is used, and its PR section is
    `## Proofs — <ID>`, so every member of the batch keeps its own section on the one pull request.
    `ticket_urls` ({"after/<file>": url}, from `uploads` and the session's MCP uploads) replaces the uploads through
    tracker.py, and the ticket comment is then written to `<bundle>/ticket-comment.md` for the session to post."""
    prof = profile(root)
    method = prof["proofs"]["attach"]
    bundle, bundles = attach_bundles(root, did, bundle, pdir, member)
    text = dossier_text(root, did)
    fallback_note = ""
    if method == "pr-inline" and pr and not dry_run:
        n_caps = sum(1 for _, man, _ in bundles for f in man.get("files", []) if f.get("kind") in ("image", "video"))
        if n_caps > PR_INLINE_MAX:
            method, fallback_note = "ticket-links", f"Inline PR images unavailable: {n_caps} captures exceed gh's {PR_INLINE_MAX}-file limit per command."
        elif not gh_has_attach():
            method, fallback_note = "ticket-links", "Inline PR images unavailable: the installed gh has no `--attach` (needs gh 2.100 or later)."
    ticket = ticket_key(text)
    links: dict = {}
    uploads: list[dict] = []
    ticket_note = ""
    errors: list[str] = []
    files = [(d, man, f) for d, man, _ in bundles for f in man.get("files", []) if f.get("kind") in ("image", "video")]
    if not ticket:
        ticket_note = "Not uploaded to a ticket: the dossier names no ticket."
    elif dry_run:
        ticket_note = "Dry run: nothing uploaded."
    elif ticket_urls is not None:
        for d, man, f in files:
            side = "before" if man.get("phase") == "before" else "after"
            url = ticket_urls.get(f"{side}/{f['file']}")
            if not url:
                errors.append(f"--ticket-urls has no url for {side}/{f['file']} (run `uploads` for the list)")
                continue
            links[(side, f["file"])] = url
            uploads.append({"file": f["file"], "side": side, "url": url})
    else:
        for d, man, f in files:
            side = "before" if man.get("phase") == "before" else "after"
            title = f"proof {side}: {f['file']}"
            rc, out = tracker(root, "attach", "--ticket", ticket, "--file", os.path.join(d, f["file"]), "--title", title)
            if rc == 3:
                ticket_note = f"Not uploaded to the ticket: {out or 'the tracker kind has no attachments'}."
                break
            if rc != 0:
                errors.append(f"tracker attach {f['file']}: {out}")
                continue
            try:
                url = json.loads(out)["url"]
            except (ValueError, KeyError):
                errors.append(f"tracker attach {f['file']}: no url in {out[:100]}")
                continue
            links[(side, f["file"])] = url
            uploads.append({"file": f["file"], "side": side, "url": url})
    if method.startswith("commit:"):
        rel_dir = method[len("commit:"):].strip("/")
        label = ticket or re.sub(r"[^A-Za-z0-9._-]+", "-", git(root, "rev-parse", "--abbrev-ref", "HEAD"))
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
        web = None if dry_run else repo_web(root)
        added = []
        for d, man, f in files:
            side = "before" if man.get("phase") == "before" else "after"
            rel = f"{rel_dir}/{label}/{side}/{f['file']}"
            dest = os.path.join(root, rel)
            if not dry_run:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copyfile(os.path.join(d, f["file"]), dest)
            added.append(rel)
            links[(side, f["file"])] = f"{web}/blob/{branch}/{rel}?raw=true" if web else rel
        if added and not dry_run:
            git(root, "add", "--", *added)
            subject = (f"{ticket}: add the proof captures" if ticket and prof["commits"]["subject"] == "key-prefix"
                       else "docs(proofs): add the proof captures")
            r = subprocess.run(["git", "-C", root, "commit", "-m", subject, "--", *added], capture_output=True, text=True)
            if r.returncode != 0:
                errors.append(f"git commit of the captures: {(r.stderr or r.stdout).strip()[:200]}")
    if fallback_note:
        ticket_note = (ticket_note + " " + fallback_note).strip()
    # The tracker cannot remove an upload, so the new comment says which earlier ones are out of date.
    record = os.path.join(proofs_dir(root, did, pdir), "attached.json")
    created = bundles[-1][1].get("created")
    prior = read_json(record) if os.path.isfile(record) else None
    if uploads and prior and prior["created"] != created:
        ticket_note = (f"{ticket_note} These replace the {prior['count']} captures uploaded {prior['at']} "
                       f"(head `{(prior.get('head') or '')[:10]}`).").strip()
    body = section_markdown(bundles, links, method, ticket, ticket_note, vrt_text, did if member else None)
    result = {"method": method, "ticket": ticket, "uploads": uploads, "ticket_note": ticket_note, "errors": errors,
              "pr": pr, "section": body}
    if method == "pr-inline" and pr and not dry_run and not errors:
        stage = tempfile.mkdtemp(prefix="proof-inline-")
        try:
            refs, staged, alts = {}, {}, {}
            for d, man, f in files:
                side = "before" if man.get("phase") == "before" else "after"
                name = f"{side}-{f['file']}"
                shutil.copyfile(os.path.join(d, f["file"]), os.path.join(stage, name))
                refs[(side, f["file"])] = name
                staged[name] = os.path.join(stage, name)
                alts[name] = re.sub(r"[#\[\]]", " ", f"{side} {f.get('flow') or ''} {f.get('shot') or 'video'} {f.get('viewport') or ''}").strip()
            pr_section = section_markdown(bundles, links, method, ticket, ticket_note, vrt_text,
                                          did if member else None, inline_refs=refs)
            ok, how = pr_inline_publish(pr, pr_section, staged, refs, stage, alts)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        if ok:
            result["pr_updated"] = True
            result["pr_inline"] = how
            result["section"] = pr_section
        else:
            errors.append(f"pr-inline: {how}")
    elif pr and not dry_run and not errors:
        r = gh("pr", "view", pr, "--json", "body", "-q", ".body")
        if r.returncode != 0:
            errors.append(f"gh pr view: {r.stderr.strip()[:200]}")
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
                f.write(pr_body_with(r.stdout.rstrip("\n"), body))
                body_file = f.name
            try:
                r = gh("pr", "edit", pr, "--body-file", body_file)
            finally:
                os.remove(body_file)
            if r.returncode != 0:
                errors.append(f"gh pr edit: {r.stderr.strip()[:200]}")
            else:
                result["pr_updated"] = True
    if ticket and not dry_run and not errors and uploads and ticket_urls is not None:
        cpath = os.path.join(bundle, "ticket-comment.md")
        with open(cpath, "w", encoding="utf-8") as f:
            f.write(body.replace(SECTION_MARK + "\n", "") + (f"\nPR: {pr}\n" if pr else ""))
        result["ticket_comment"] = (f"post with the tracker's MCP tool (Linear: mcp__linear-server__save_comment, "
                                    f"issueId {ticket}, body = the text of {cpath})")
        result["ticket_comment_file"] = cpath
    elif ticket and not dry_run and not errors and uploads:
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(body.replace(SECTION_MARK + "\n", "") + (f"\nPR: {pr}\n" if pr else ""))
            note = f.name
        try:
            rc, out = tracker(root, "comment", "--ticket", ticket, "--body-file", note)
        finally:
            os.remove(note)
        result["ticket_comment"] = "posted" if rc == 0 else ("skipped: " + out if rc == 3 else "failed: " + out)
        if rc not in (0, 3):
            errors.append(f"tracker comment: {out}")
    result["ok"] = not errors
    if uploads and not dry_run and not errors:
        write_json(record, {"created": created, "head": bundles[-1][1].get("head"), "at": now(), "count": len(uploads)})
    if not dry_run:
        write_json(os.path.join(bundle, "attach.json"), {k: v for k, v in result.items() if k != "section"})
    return result


def attach_line(res: dict) -> str:
    n = len(res["uploads"])
    where = f"{n} files to {res['ticket']}" if n else (res["ticket_note"] or "no ticket upload")
    pr = f"PR {res['pr']} ## Proofs" if res.get("pr_updated") else "PR body not updated"
    return f"PROOFS: attached — {where}; {pr} ({res['method']})"


# ---------------------------------------------------------------------------------------------------------
# selftest
# ---------------------------------------------------------------------------------------------------------

DOSSIER = """---
id: W-901
title: Show the saved banner on the settings page
status: building
ticket: ENG-12
---

## Problem

x

## Work packages

| Package | Owned paths | Depends on |
|---|---|---|
| P1 settings | `web/src/settings/page.tsx` | — |
| IT tests | `tests/it_settings.py` | — |

## Acceptance criteria

1. When the owner saves the settings, the page shall show the saved banner. (owner: tests/it_settings.py;
   env: gui)
2. The settings API shall store the value. (owner: tests/it_settings.py; env: local)

## Build log

- started
"""


def _fake(path: str, body: str) -> None:
    with open(path, "w") as f:
        f.write("#!/bin/bash\n" + body)
    os.chmod(path, 0o755)


def _png(path: str, width: int, height: int = 10) -> None:
    import zlib
    raw = b"".join(b"\x00" + bytes(width * 3) for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _playwright_ok(from_dir: str | None) -> str | None:
    """None when the driver can run here (node, Playwright, a browser, video), after the same preflight a capture
    runs (it installs a missing browser or ffmpeg); else why the smoke case cannot run."""
    if not from_dir:
        return "ASD_PROOF_PLAYWRIGHT_FROM is not set (a directory whose node_modules hold Playwright)"
    try:
        ensure_playwright(from_dir, from_dir, True)
    except Failure as e:
        return str(e)
    return None


def _reload_smoke(repo: str, home: str, check) -> None:
    """The real driver against a page that reloads itself on the first use of each lazy part, as a dev server
    does after it compiles one. `/broken` never shows the part and never reloads."""
    global RELOAD_RETRIES, STEP_TIMEOUT_MS
    compiled: set = set()
    page = ("<main><h1>Lazy</h1><button id='a' onclick=\"lazy('a')\">A</button>"
            "<button id='b' onclick=\"lazy('b')\">B</button><div id='out'></div></main><script>"
            "async function lazy(k){const r=await fetch('/c/'+k);if(await r.text()==='cold'){location.reload();return}"
            "const p=document.createElement('p');p.id='panel-'+k;p.textContent=k;out.appendChild(p)}</script>")

    class _Lazy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = page
            if self.path.startswith("/c/"):
                body = "warm" if self.path in compiled else "cold"
                compiled.add(self.path)
            elif self.path == "/broken":
                body = "<main><h1>Broken</h1><button id='a'>A</button></main>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body.encode())

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Lazy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def run(path: str, parts: str) -> tuple[dict, list]:
        compiled.clear()
        steps = [{"goto": base + path}, {"wait_for": "main >> h1"}, {"screenshot": "start"}]
        for k in parts:
            steps += [{"click": "#" + k}, {"wait_for": "main >> #panel-" + k}]
        write_json(os.path.join(home, "steps.json"),
                   {"login": False, "flows": [{"name": "lazy", "criterion": 1, "steps": steps + [{"screenshot": "done"}]}]})
        res = capture(repo, "W-901", "after")
        return res, sorted(f["file"] for f in read_json(os.path.join(res["bundle"], "manifest.json"))["files"])

    saved = RELOAD_RETRIES, STEP_TIMEOUT_MS
    clean = sorted(f"lazy-{s}-{v}.png" for s in ("start", "done") for v in ("desktop", "mobile"))
    try:
        STEP_TIMEOUT_MS = 3000
        res, shots = run("/", "a")
        check("reload retry: one reload mid-flow costs one recorded retry and the capture passes",
              not res["errors"] and shots == clean and [(r["viewport"], r["step"]) for r in res["retries"]] == [("desktop", 5)],
              json.dumps(res)[:400] + str(shots))
        v = verify(repo, "W-901", res["bundle"])
        check("reload retry: verify passes and its line names the retry",
              v["ok"] and "retried after a page reload: lazy desktop x1" in verify_line(v), verify_line(v))
        res, shots = run("/", "ab")
        check("reload retry: a second lazy part costs a second retry", not res["errors"] and shots == clean
              and len(res["retries"]) == 2, json.dumps(res)[:400] + str(shots))
        res, _ = run("/broken", "a")
        check("reload retry: a failure with no reload is not retried",
              res["retries"] == [] and [e["step"] for e in res["errors"]] == [5, 5], json.dumps(res)[:400])
        RELOAD_RETRIES = 0
        res, _ = run("/", "a")
        check("reload retry: with no retry the same page fails on the first viewport",
              res["retries"] == [] and [(e["viewport"], e["step"]) for e in res["errors"]] == [("desktop", 5)]
              and len(res["hints"]) == 1, json.dumps(res)[:400])
    finally:
        RELOAD_RETRIES, STEP_TIMEOUT_MS = saved
        srv.shutdown()


def _reset_smoke(repo: str, home: str, td: str, prof_path: str, profile_doc: dict, seed: str, check) -> None:
    """The real driver against a flow that saves a record and then meets a reload: the rerun passes only when
    `proofs.stack.reset` removed the record first. The reset also ends every session, so the rerun must log in again."""
    global STEP_TIMEOUT_MS
    data, sessions, resets = (os.path.join(td, n) for n in ("data.txt", "sessions.txt", "resets.txt"))
    compiled: set = set()
    page = ("<main><h1>Data</h1><button id='a' onclick=\"add()\">A</button><div id='out'></div></main><script>"
            "async function add(){if(await(await fetch('/save')).text()==='exists'){out.textContent='already exists';return}"
            "if(await(await fetch('/c')).text()==='cold'){location.reload();return}"
            "const p=document.createElement('p');p.id='panel';p.textContent='added';out.appendChild(p)}</script>")

    def lines(path: str) -> list[str]:
        if not os.path.isfile(path):
            return []
        with open(path) as f:
            return f.read().split()

    class _Data(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body, cookie = page, None
            sid = (self.headers.get("Cookie") or "").partition("sid=")[2]
            if self.path == "/login":
                cookie = f"s{len(lines(sessions))}-{len(lines(resets))}"
                with open(sessions, "a") as f:
                    f.write(cookie + "\n")
                body = "<main><h1>In</h1></main>"
            elif self.path == "/save":
                body = "exists" if lines(data) else "ok"
                with open(data, "a") as f:
                    f.write("record\n")
            elif self.path == "/c":
                body = "warm" if self.path in compiled else "cold"
                compiled.add(self.path)
            elif sid not in lines(sessions):
                body = "<main><h1>Locked out</h1></main>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            if cookie:
                self.send_header("Set-Cookie", f"sid={cookie}; Path=/")
            self.end_headers()
            self.wfile.write(body.encode())

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Data)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    flows = [{"name": "add", "criterion": 1, "viewports": ["desktop"], "steps": [
        {"goto": base + "/data"}, {"wait_for": "main >> #a"}, {"click": "#a"}, {"wait_for": "main >> #panel"},
        {"screenshot": "done"}]}]
    later = {"name": "later", "criterion": 1, "viewports": ["desktop"], "steps": [
        {"goto": base + "/login"}, {"wait_for": "main >> h1"}, {"screenshot": "in"}]}

    def run(reset: str | None, more: list | None = None) -> dict:
        write_json(os.path.join(home, "steps.json"), {"flows": flows + (more or [])})
        compiled.clear()
        for path in (data, sessions, resets):
            if os.path.exists(path):
                os.remove(path)
        doc = json.loads(json.dumps(profile_doc))
        doc["proofs"]["login"] = f"echo {base}/login; sleep 30"
        doc["proofs"]["stack"]["reset"] = reset
        write_json(prof_path, doc)
        return capture(repo, "W-901", "after", check_routes=False, warmup=False)

    def names(res: dict) -> list[str]:
        return sorted(f["file"] for f in read_json(os.path.join(res["bundle"], "manifest.json"))["files"])

    saved = STEP_TIMEOUT_MS
    wipe = f"rm -f {shlex.quote(data)} {shlex.quote(sessions)} && echo x >> {shlex.quote(resets)}"
    try:
        STEP_TIMEOUT_MS = 3000
        res = run(wipe)
        check("reset: it runs once between the failed run and its rerun, which passes on seed data",
              not res["errors"] and names(res) == ["add-done-desktop.png"] and lines(resets) == ["x"]
              and [r.get("data_reset") for r in res["retries"]] == [True], json.dumps(res)[:500])
        line = verify_line(verify(repo, "W-901", res["bundle"]))
        check("reset: the verify line names the retry and no missing reset",
              "add desktop x1" in line and "data not reset" not in line, line)
        res = run(None)
        line = verify_line(verify(repo, "W-901", res["bundle"]))
        check("reset: with none set the rerun meets the saved record and the line says the data was not reset",
              [r.get("data_reset") for r in res["retries"]] == [False] and [e["step"] for e in res["errors"]] == [4]
              and "add desktop x1 (data not reset: set proofs.stack.reset)" in line, line + json.dumps(res)[:300])
        res = run("echo boom >&2; exit 3", [later])
        said = " ".join(e["message"] for e in res["errors"])
        check("reset: a failing reset stops the retry, keeps the failed run and names the command and exit code",
              res["retries"] == [] and [e["step"] for e in res["errors"]][:2] == [4, 0]
              and "proofs.stack.reset" in said and "echo boom >&2; exit 3" in said and "exit 3" in said
              and names(res) == ["add-error-desktop.png"], json.dumps(res)[:500])
        check("reset: after a failing reset no later flow runs, and each one it skips is an error",
              [(e["flow"], e["step"]) for e in res["errors"]][2:] == [("later", 0)]
              and "half reset" in res["errors"][-1]["message"], json.dumps(res["errors"])[:500])
        try:
            run(f"echo customer-prod > {shlex.quote(seed)}")
            check("reset: data outside allowed_dumps after a reset is refused", False)
        except Failure as e:
            check("reset: data outside allowed_dumps after a reset is refused and the stack stopped",
                  "allowed_dumps" in str(e) and not stack_status(repo)["up"], str(e))
    finally:
        STEP_TIMEOUT_MS = saved
        with open(seed, "w") as f:
            f.write("demo\n")
        write_json(prof_path, profile_doc)
        srv.shutdown()


def _settle_smoke(repo: str, home: str, prof_path: str, profile_doc: dict, check) -> None:
    """The real driver against pages that are not ready when their step ends: a late result, a late image, a
    state that never ends, dev overlays, a scroll panel, and UI state read from a cookie and localStorage."""
    global STEP_TIMEOUT_MS
    png = os.path.join(home, "dot.png")
    _png(png, 40, 40)
    with open(png, "rb") as f:
        dot = f.read()
    seen: list[str] = []
    pages = {
        "/late": "<main><h1>Late</h1><p id='s'>Loading orders…</p></main><script>setTimeout(async()=>{"
                 "await fetch('/slow');s.textContent='42 orders';const i=new Image();i.src='/slow.png';"
                 "i.onload=()=>fetch('/seen?image');document.querySelector('main').append(i)},700)</script>",
        "/never": "<main><h1>Never</h1><div aria-busy='true'>Saving…</div></main>",
        "/overlay": "<style>.in{opacity:0;animation:in 5s forwards}@keyframes in{to{opacity:1}}</style><main>"
                    "<h1 class='in'>Overlay</h1></main><nextjs-portal>1 Issue</nextjs-portal>"
                    "<div id='pill'>Ask the assistant</div><div class='flow-pill'>Flow pill</div>",
        "/panel": "<style>body{margin:0}main{height:100vh;overflow:auto}</style><main><h1>Panel</h1>"
                  "<div style='height:2000px'></div></main>",
        "/noop": "<main><h1>Noop</h1><div id='nothing'>Nothing</div><div style='height:3000px'></div>"
                 "<section style='width:200px;height:100px'>Card</section></main>",
        "/state": "<main><h1>State</h1><p id='s'></p></main><script>s.textContent='storage='+"
                  "localStorage.getItem('sidebar')+' cookie='+document.cookie</script>",
    }

    class _Slow(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            path = self.path.partition("?")[0]
            if path.startswith("/seen"):
                seen.append(self.path)
            if path.startswith("/slow"):
                time.sleep(0.6)
            body = dot if path.endswith(".png") else ("<!doctype html>" + pages.get(path, "ok")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if path.endswith(".png") else "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def flow(name, path, shot="done", **extra):
        return {"name": name, "criterion": 1, "viewports": ["desktop"], **extra, "steps": [
            {"goto": path}, {"wait_for": "main >> h1"}, {"screenshot": shot}]}

    flows = [flow("late", "/late"), flow("never", "/never"), flow("meant", "/never", {"name": "done", "busy": True}),
             flow("overlay", "/overlay", hide=[".flow-pill"]), flow("panel", "/panel"), flow("state", "/state")]
    flows.append({"name": "noop", "criterion": 1, "viewports": ["desktop"], "steps": [
        {"goto": "/noop"}, {"wait_for": "main >> h1"}, {"screenshot": "first"}, {"click": "main >> #nothing"},
        {"wait_for": "main >> h1"}, {"screenshot": "second"}, {"wait_for": "main >> h1"},
        {"screenshot": {"name": "card", "element": "main >> section"}}]})
    proofs = profile_doc["proofs"]
    saved_proofs, saved_timeout = dict(proofs), STEP_TIMEOUT_MS
    proofs.update(login=None, stack={"up": "true", "url": f"echo http://127.0.0.1:{srv.server_address[1]}/"},
                  hide_selectors=["#pill"], pin_storage={"sidebar": "collapsed"},
                  pin_cookies={"sidebar_state": "false"})
    try:
        with open(prof_path, "w") as f:
            json.dump(profile_doc, f)
        write_json(os.path.join(home, "steps.json"), {"login": False, "flows": flows})
        STEP_TIMEOUT_MS = 10000
        for phase in ("before", "after"):
            shutil.rmtree(os.path.join(home, phase), ignore_errors=True)
            res = capture(repo, "W-901", phase, check_routes=False, warmup=False)
            man = read_json(os.path.join(res["bundle"], "manifest.json"))
            entries = {f["flow"]: f for f in man["files"] if f["flow"] != "noop"}
            noop = {f["shot"]: f for f in man["files"] if f["flow"] == "noop"}
            check(f"settle {phase}: a shot records the changing steps before it; an element shot is the element's size",
                  noop["second"]["actions"] == ["click"] and noop["card"]["actions"] == []
                  and png_size(os.path.join(res["bundle"], noop["card"]["file"]))[0] == 200, json.dumps(noop))

            def text(name):
                with open(os.path.join(res["bundle"], entries[name]["text"]), encoding="utf-8") as f:
                    return f.read()

            def height(name):
                return png_size(os.path.join(res["bundle"], entries[name]["file"]))[1]

            said = json.dumps([res["errors"], man["files"]])[:900]
            check(f"settle {phase}: every flow ran", not res["errors"] and len(entries) == len(flows) - 1, said)
            check(f"settle {phase}: busy text, the request and the late image are waited for",
                  "42 orders" in text("late") and "Loading" not in text("late") and "settle" not in entries["late"]
                  and any("image" in s for s in seen), said)
            check(f"settle {phase}: a state that never ends is recorded on the shot",
                  any("Saving" in w for w in entries["never"].get("settle", [])), said)
            check(f"settle {phase}: a shot marked busy does not wait for it", "settle" not in entries["meant"], said)
            check(f"settle {phase}: dev overlays and hidden selectors are not shown, a long animation ends at once",
                  text("overlay").strip() == "Overlay" and "settle" not in entries["overlay"], text("overlay"))
            check(f"settle {phase}: a full-page shot shows the whole scroll panel", height("panel") > 2000,
                  str(height("panel")))
            check(f"pin {phase}: localStorage and the cookie are set before the page runs",
                  "storage=collapsed cookie=sidebar_state=false" in text("state"), text("state"))
        v = verify(repo, "W-901", os.path.join(home, "before"))
        check("settle: verify fails the bundle for the unsettled shot and the click that changed nothing",
              [p.split(":")[0] for p in v["problems"]]
              == ["never-done-desktop.png", "noop-first-desktop.png and noop-second-desktop.png"], json.dumps(v["problems"]))
    finally:
        STEP_TIMEOUT_MS = saved_timeout
        profile_doc["proofs"] = saved_proofs
        with open(prof_path, "w") as f:
            json.dump(profile_doc, f)
        srv.shutdown()


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            bad.append(name + (f" — {detail}" if detail else ""))

    # preflight: a 200 route, a 404 route, a not-found page served with 200, a sign-in redirect; the login cookie is kept
    class _H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            ok = "sid=1" in (self.headers.get("Cookie") or "")
            if self.path.startswith("/login"):
                self.send_response(200)
                self.send_header("Set-Cookie", "sid=1; Path=/")
                self.end_headers()
                self.wfile.write(b"<title>ok</title>")
            elif self.path == "/ok":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<title>Settings</title><h1>Members</h1>")
            elif self.path == "/soft":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<title>404: This page could not be found.</title>")
            elif self.path == "/admin" and not ok:
                self.send_response(302)
                self.send_header("Location", "/sign-in")
                self.end_headers()
            elif self.path == "/sign-in":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<title>Sign in</title>")
            elif self.path == "/admin":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<title>Admin</title>")
            else:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"<title>x</title>")

    srv = http.server.HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def pf(routes, login=True):
        return preflight(base, base + "/login" if login else None,
                         [{"name": "a", "steps": [{"goto": r} for r in routes] + [{"screenshot": "s"}]}], "after")

    try:
        check("preflight: a 200 route and a route behind the login pass", pf(["/ok", "/admin"]) == [], str(pf(["/ok", "/admin"])))
        p404 = pf(["/ok", "/missing"])
        check("preflight: a 404 route is named with its status", len(p404) == 1 and p404[0].startswith("/missing: HTTP 404"), str(p404))
        psoft = pf(["/soft"])
        check("preflight: a not-found page served with 200 is refused", len(psoft) == 1 and "not-found page" in psoft[0]
              and "status 200" in psoft[0], str(psoft))
        pred = pf(["/admin"], login=False)
        check("preflight: a redirect to sign-in is refused", len(pred) == 1 and "sign-in" in pred[0] and "/sign-in" in pred[0], str(pred))
    finally:
        srv.shutdown()

    body0 = "Intro\n\n## Proofs — W-1\nold one\n\n## Notes\nkeep"
    b1 = pr_body_with(body0, "## Proofs — W-2\nnew two\n")
    b2 = pr_body_with(b1, "## Proofs — W-1\nnew one\n")
    check("batch members keep their own PR sections", "new two" in b2 and "new one" in b2 and "old one" not in b2
          and "## Notes\nkeep" in b2, b2)
    check("a new proofs section goes to the top of the body",
          pr_body_with("## Summary\nx\n", "## Proofs\nnew\n").startswith("## Proofs\nnew\n\n## Summary")
          and pr_body_with("", "## Proofs\nnew\n") == "## Proofs\nnew\n")
    check("a single dossier still replaces `## Proofs`",
          pr_body_with("x\n\n## Proofs\nold\n", "## Proofs\nnew\n").count("## Proofs") == 1)
    saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_PROFILES_DIR", "ASD_GH", "ASD_TRACKER_SCRIPT", "PATH")}
    with tempfile.TemporaryDirectory() as td:
        try:
            td = os.path.realpath(td)
            repo = os.path.join(td, "repo")
            os.makedirs(os.path.join(repo, ".discovery", "dossiers"))
            os.makedirs(os.path.join(repo, "tests"))
            env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}
            subprocess.run(["git", "init", "-q", repo], check=True, env=env)
            for key, val in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
                subprocess.run(["git", "-C", repo, "config", key, val], check=True)
            with open(os.path.join(repo, ".discovery", "dossiers", "W-901-saved-banner.md"), "w") as f:
                f.write(DOSSIER)
            with open(os.path.join(repo, "tests", "it_settings.py"), "w") as f:
                f.write("# test\n")
            with open(os.path.join(repo, ".gitignore"), "w") as f:
                f.write(".discovery/\n.agent-staging/\n")
            subprocess.run(["git", "-C", repo, "add", "."], check=True, env=env)
            subprocess.run(["git", "-C", repo, "commit", "-q", "-m", "init"], check=True, env=env)
            prof_path = os.path.join(td, "profile.json")
            os.environ["ASD_PROFILE"] = prof_path
            with open(prof_path, "w") as f:
                json.dump({}, f)
            a = applies(repo, "W-901")
            check("defaults: the phase is off and says why", a["enabled"] is False and "features.proofs" in a["reasons"][0])

            site = os.path.join(td, "site")
            os.makedirs(site)
            with open(os.path.join(site, "index.html"), "w") as f:
                f.write("<html><body><main><h1>Settings</h1><button id='save' onclick=\"document.getElementById('msg')"
                        ".textContent='Saved'\">Save</button><p id='msg'></p><input type='file' id='file' onchange=\"document."
                        "getElementById('picked').textContent=this.files[0].name\"><p id='picked'></p></main></body></html>")
            port_probe = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
            port = port_probe.server_address[1]
            port_probe.server_close()
            bindir = os.path.join(td, "bin")
            os.makedirs(bindir)
            seed = os.path.join(td, "seed.txt")
            with open(seed, "w") as f:
                f.write("demo\n")
            profile_doc = {"features": {"proofs": True}, "proofs": {
                "stack": {"up": f"exec {shlex.quote(sys.executable)} -m http.server {port} --bind 127.0.0.1 "
                                f"--directory {shlex.quote(site)}",
                          "url": f"echo http://127.0.0.1:{port}/", "ready_timeout": 30,
                          "seed_source": f"cat {shlex.quote(seed)}", "allowed_dumps": ["demo"]},
                "login": None,
                "integration_tests": f"{shlex.quote(sys.executable)} -c 'import sys; print(\"ran\", sys.argv[1:]); "
                                     "sys.exit(0)' {tests}",
                "gui": {"paths": ["web/**/*.tsx"]},
                "vrt": {"local_check": "echo tags ok", "ci_check": "*Visual Regression*", "comment_marker": "<!-- reg-comment -->"}}}
            with open(prof_path, "w") as f:
                json.dump(profile_doc, f)
            a = applies(repo, "W-901")
            check("applies: an env: gui criterion makes a GUI dossier", a["enabled"] and a["gui"] and a["gui_criteria"] == ["1"])
            check("applies: an owned path matching proofs.gui.paths is named", a["gui_paths"] == ["web/src/settings/page.tsx"])
            check("applies: the ticket comes from the front matter", a["ticket"] == "ENG-12")

            st = stack_up(repo)
            check("stack up: ready, URL read, seed checked", st.get("url", "").startswith("http://127.0.0.1")
                  and st["seed"].get("checked") and stack_status(repo)["up"], json.dumps(st)[:200])
            check("stack up twice reuses the running stack", stack_up(repo).get("started") is False)
            marker = os.path.join(td, "registered")
            rconf = {"stack": {"register": f"echo x >> {shlex.quote(marker)}"}}
            st2 = stack_up(repo)
            ensure_route(repo, rconf, f"http://127.0.0.1:{port}/")
            check("ensure_route: runs register, then the URL answers", os.path.isfile(marker))
            dead = socket.socket()
            dead.bind(("127.0.0.1", 0))
            dport = dead.getsockname()[1]
            dead.close()
            try:
                ensure_route(repo, rconf, f"http://127.0.0.1:{dport}/")
                check("ensure_route: an unreachable URL fails fast", False)
            except Failure as e:
                check("ensure_route: an unreachable URL fails fast with the precise reason",
                      str(e).startswith(f"PROOF-CAPTURE: blocked — http://127.0.0.1:{dport}/ unreachable after re-register: "), str(e))
            try:
                ensure_route(repo, {"stack": {"register": "echo boom >&2; exit 3"}}, f"http://127.0.0.1:{port}/")
                check("ensure_route: a failing register blocks", False)
            except Failure as e:
                check("ensure_route: a failing register blocks", "register failed (exit 3): boom" in str(e), str(e))
            check("ensure_route: no register still probes", ensure_route(repo, {"stack": {}}, f"http://127.0.0.1:{port}/") is None)
            down = stack_down(repo)
            check("stack down stops what up started", down["stopped"] and not stack_status(repo)["up"])
            with open(seed, "w") as f:
                f.write("customer-prod\n")
            try:
                stack_up(repo)
                check("a seed outside allowed_dumps is refused", False)
            except Failure as e:
                check("a seed outside allowed_dumps is refused and the stack stopped",
                      "allowed_dumps" in str(e) and not stack_status(repo)["up"])
            with open(seed, "w") as f:
                f.write("demo\n")

            home = proofs_dir(repo, "W-901")
            check("the proofs live under the main checkout's .discovery", home == os.path.join(repo, ".discovery", "proofs", "W-901"))
            r = itest(repo, "W-901")
            man = read_json(os.path.join(home, "after", "manifest.json"))
            check("itest: the criteria owners run through the profile command", r["exit"] == 0
                  and man["itest"]["tests"] == ["tests/it_settings.py"] and "ran" in man["itest"]["summary"])
            check("itest: the tests are saved for a replay", read_json(os.path.join(home, "itest.json"))["tests"] == ["tests/it_settings.py"])

            # verify with a fake ffprobe and ffmpeg, and hand-made PNGs.
            after = os.path.join(home, "after")
            _png(os.path.join(after, "save-done-desktop.png"), 1440)
            _png(os.path.join(after, "save-done-mobile.png"), 391)
            with open(os.path.join(after, "save-desktop.webm"), "wb") as f:
                f.write(b"\x1aE\xdf\xa3fake")
            man["viewports"] = [{"name": "desktop", "width": 1440, "height": 900}, {"name": "mobile", "width": 390, "height": 844}]
            man["files"] = [{"kind": "image", "file": "save-done-desktop.png", "flow": "save", "shot": "done", "viewport": "desktop", "criterion": 1},
                            {"kind": "image", "file": "save-done-mobile.png", "flow": "save", "shot": "done", "viewport": "mobile", "criterion": 1},
                            {"kind": "video", "file": "save-desktop.webm", "flow": "save", "viewport": "desktop", "criterion": 1}]
            write_json(os.path.join(after, "manifest.json"), man)
            os.environ["PATH"] = bindir + os.pathsep + os.environ["PATH"]
            _fake(os.path.join(bindir, "ffprobe"), 'echo "codec_type=video"; echo "duration=2.5"\n')
            _fake(os.path.join(bindir, "ffmpeg"), "exit 0\n")
            v = verify(repo, "W-901")
            check("verify: a PNG of the wrong width is a problem", not v["ok"] and any("391 px" in p for p in v["problems"]), json.dumps(v["problems"]))
            _png(os.path.join(after, "save-done-mobile.png"), 390)
            v = verify(repo, "W-901")
            check("verify: ok with PNGs per viewport and a video that decodes", v["ok"] and v["videos"] == 1 and v["images"] == 2,
                  json.dumps(v["problems"]))
            check("verify: no before bundle is a warning", any("no before bundle" in w for w in v["warnings"]))
            check("verify: the line for the build log", verify_line(v).startswith("PROOF-VERIFY: ok on"))
            _fake(os.path.join(bindir, "ffmpeg"), "echo 'Invalid data found when processing input' >&2; exit 1\n")
            v = verify(repo, "W-901")
            check("verify: a video ffmpeg cannot decode fails", not v["ok"] and any("ffmpeg decode" in p for p in v["problems"]))
            _fake(os.path.join(bindir, "ffmpeg"), "exit 0\n")
            _fake(os.path.join(bindir, "ffprobe"), 'echo "codec_type=audio"\n')
            v = verify(repo, "W-901")
            check("verify: a file with no video stream fails (no slideshow stands in)", any("no video stream" in p for p in v["problems"]))
            _fake(os.path.join(bindir, "ffprobe"), 'echo "codec_type=video"; echo "duration=2.5"\n')
            check("verify: ok again", verify(repo, "W-901")["ok"])
            # an owner-waived page error: kept in the bundle, named, not a failure; an unwaived one still fails
            man["page_errors"] = [{"flow": "save", "viewport": "mobile", "message": "Hydration failed because the server rendered HTML didn't match the client."}]
            write_json(os.path.join(after, "manifest.json"), man)
            v = verify(repo, "W-901")
            check("verify: an uncaught page error fails without a waiver", not v["ok"] and any("uncaught page error" in p for p in v["problems"]))
            pj = read_json(prof_path)
            pj.setdefault("proofs", {})["waived_page_errors"] = [{"match": "Hydration failed", "reason": "main's sidebar bug ENG-795, fixed by #4043"}]
            write_json(prof_path, pj)
            v = verify(repo, "W-901")
            check("verify: a waived page error is no problem, is named with its reason, and stays in the manifest",
                  v["ok"] and v["waived"] and v["waived"][0]["reason"].startswith("main's sidebar") and any("waived page error" in w for w in v["warnings"])
                  and read_json(os.path.join(after, "manifest.json"))["page_errors"], json.dumps(v))
            sec = section_markdown([(after, man, v)], {}, "ticket-links", None, "", None)
            check("the proof section names the waiver and its reason", "Waived page error (1 capture" in sec and "ENG-795" in sec, sec)
            man["page_errors"].append({"flow": "save", "viewport": "desktop", "message": "TypeError: x is undefined"})
            write_json(os.path.join(after, "manifest.json"), man)
            check("verify: a page error the waiver does not match still fails", not verify(repo, "W-901")["ok"])
            pj["proofs"]["waived_page_errors"] = []
            write_json(prof_path, pj)
            man["page_errors"] = []
            write_json(os.path.join(after, "manifest.json"), man)

            # vrt: local tag check and CI's result through a fake gh.
            res, rc = vrt(repo, local=True)
            check("vrt --local runs the profile's tag check", rc == 0 and res["local"] == "green")
            gh_log = os.path.join(td, "gh.log")
            pr_body = os.path.join(td, "pr-body.md")
            with open(pr_body, "w") as f:
                f.write("## Summary\n\nx\n\n## Proofs\nold\n\n## Rulings to review\n\ny\n")
            _fake(os.path.join(bindir, "fakegh"), f"""echo "$@" >> {shlex.quote(gh_log)}
case "$1 $2" in
  "pr checks") echo '[{{"name":"📸 Visual Regression","state":"SUCCESS","link":"https://ci/1","bucket":"pass"}}]';;
  "pr view")
    if [ "$5" = "comments" ]; then
      echo '{{"comments":[{{"body":"<!-- reg-comment -->\\n## Visual review\\n1 changed · 0 new\\n[Open slider report](https://vrt.example/abc/index.html)"}}]}}'
    else cat {shlex.quote(pr_body)}; fi;;
  "pr edit") cp "$5" {shlex.quote(pr_body)};;
  "repo view") echo https://github.com/o/r;;
esac
""")
            os.environ["ASD_GH"] = os.path.join(bindir, "fakegh")
            res, rc = vrt(repo, pr="https://github.com/o/r/pull/5")
            check("vrt --pr reads the check and the report link", rc == 0 and res["state"] == "pass"
                  and res["comment"]["report_url"] == "https://vrt.example/abc/index.html", json.dumps(res)[:300])
            check("vrt line", vrt_line(res) == "VRT: pass — 📸 Visual Regression — https://vrt.example/abc/index.html")

            # attach: a fake tracker, then a tracker that has no attachments, then commit mode.
            calls = os.path.join(td, "tracker.log")
            fake_tracker = os.path.join(td, "tracker.py")
            with open(fake_tracker, "w") as f:
                f.write(f"""import sys, json
open({calls!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "attach":
    print(json.dumps({{"url": "https://tracker/" + sys.argv[sys.argv.index("--file") + 1].rsplit("/", 1)[1]}}))
""")
            os.environ["ASD_TRACKER_SCRIPT"] = fake_tracker
            os.makedirs(os.path.join(home, "before"))
            _png(os.path.join(home, "before", "save-done-desktop.png"), 1440)
            write_json(os.path.join(home, "before", "manifest.json"), {
                "version": 1, "dossier": "W-901", "phase": "before", "head": "abc", "viewports": man["viewports"],
                "files": [{"kind": "image", "file": "save-done-desktop.png", "flow": "save", "shot": "done", "viewport": "desktop", "criterion": 1}]})
            verify(repo, "W-901", os.path.join(home, "before"))
            verify(repo, "W-901")
            res = attach(repo, "W-901", os.path.join(home, "after"), pr="https://github.com/o/r/pull/5", vrt_text="pass")
            with open(pr_body) as f:
                body = f.read()
            check("attach: every file of both bundles goes to the ticket", res["ok"] and len(res["uploads"]) == 4,
                  json.dumps(res.get("errors")))
            check("attach: the PR's ## Proofs section is replaced, the next section kept",
                  body.count("## Proofs") == 1 and "old" not in body and "## Rulings to review" in body
                  and "https://tracker/save-done-desktop.png" in body and SECTION_MARK in body, body)
            check("attach: before and after share one table row", "| 1 | save | done | desktop | [save-done-desktop.png]"
                  "(https://tracker/save-done-desktop.png) | [save-done-desktop.png](https://tracker/save-done-desktop.png) |" in body, body)
            check("attach: the ticket gets one comment", open(calls).read().count("comment --ticket ENG-12") == 1)
            check("attach: the build-log line", attach_line(res).startswith("PROOFS: attached — 4 files to ENG-12; PR"))
            check("attach: a first upload replaces nothing", "replace the" not in body)
            man["created"] = "2026-01-01T00:00:00Z"
            write_json(os.path.join(after, "manifest.json"), man)
            res = attach(repo, "W-901", os.path.join(home, "after"))
            check("attach: after a re-capture the comment says which uploads it replaces",
                  "These replace the 4 captures uploaded" in res["section"], res["section"])
            check("attach: the dossier id stays out of the PR body", "W-901" not in body and ".discovery" not in body)
            pj = read_json(prof_path)
            pj["proofs"]["forbid_text"] = ["jo@example.test"]
            write_json(prof_path, pj)
            base_path = os.path.join(home, "before", "manifest.json")
            base_man = read_json(base_path)
            base_man["files"][0]["text"] = "shown.txt"
            write_json(base_path, base_man)
            with open(os.path.join(home, "before", "shown.txt"), "w") as f:
                f.write("Signed in as jo@example.test")
            try:
                attach(repo, "W-901", os.path.join(home, "after"), dry_run=True)
                check("attach: a before capture that shows forbidden text is refused", False)
            except Failure as e:
                check("attach: a before capture that shows forbidden text is refused", "before bundle" in str(e), str(e))
            del pj["proofs"]["forbid_text"]
            write_json(prof_path, pj)
            with open(fake_tracker, "w") as f:
                f.write("import sys\nprint('tracker kind none', file=sys.stderr)\nsys.exit(3)\n")
            res = attach(repo, "W-901", os.path.join(home, "after"), pr="https://github.com/o/r/pull/5")
            check("attach: tracker exit 3 skips the ticket with the reason and still updates the PR",
                  res["ok"] and not res["uploads"] and "tracker kind none" in res["ticket_note"] and res.get("pr_updated"),
                  json.dumps(res)[:300])
            ups = upload_list(repo, "W-901", os.path.join(home, "after"))
            check("uploads: one entry per capture with a key, a content type and a size",
                  ups and all(u["key"].startswith(("after/", "before/")) and u["size"] > 0 and "/" in u["contentType"]
                              for u in ups), json.dumps(ups)[:300])
            n_calls = len(open(calls).read().splitlines()) if os.path.exists(calls) else 0
            res = attach(repo, "W-901", os.path.join(home, "after"), pr="https://github.com/o/r/pull/5",
                         ticket_urls={u["key"]: "https://linear/" + u["key"] for u in ups})
            n_after = len(open(calls).read().splitlines()) if os.path.exists(calls) else 0
            cfile = res.get("ticket_comment_file") or ""
            check("attach --ticket-urls: the links come from the map, tracker.py is not called, the comment is a file",
                  res["ok"] and len(res["uploads"]) == len(ups) and "https://linear/after/" in res["section"]
                  and n_after == n_calls and os.path.isfile(cfile) and "save_comment" in res["ticket_comment"],
                  json.dumps({k: v for k, v in res.items() if k != "section"})[:400])
            res = attach(repo, "W-901", os.path.join(home, "after"), ticket_urls={})
            check("attach --ticket-urls: a capture without a url is an error, never a silent gap",
                  not res["ok"] and "has no url" in " ".join(res["errors"]))
            os.environ["ASD_TRACKER_SCRIPT"] = os.path.join(td, "absent.py")
            res = attach(repo, "W-901", os.path.join(home, "after"), dry_run=True)
            check("attach --dry-run uploads nothing", res["ok"] and not res["uploads"])
            # pr-inline: a gh without --attach falls back to ticket links, with the reason.
            profile_doc["proofs"]["attach"] = "pr-inline"
            with open(prof_path, "w") as f:
                json.dump(profile_doc, f)
            res = attach(repo, "W-901", os.path.join(home, "after"), pr="https://github.com/o/r/pull/5")
            check("attach pr-inline: a gh without --attach falls back to ticket-links and says why",
                  res["ok"] and res["method"] == "ticket-links" and "no `--attach`" in res["section"], json.dumps(res.get("errors")))
            # pr-inline: the upload works but the GraphQL save times out twice; the body is saved through REST.
            inl_state = os.path.join(td, "inline-body.md")
            inl_log = os.path.join(td, "inline.log")
            with open(inl_state, "w") as f:
                f.write("## Summary\n\nx\n")
            _fake(os.path.join(bindir, "fakegh_inline"), f"""echo "$@" >> {shlex.quote(inl_log)}
case "$1 $2" in
  "pr view") if [ "$4" = url ]; then echo https://github.com/o/r/pull/5; else cat {shlex.quote(inl_state)}; fi;;
  "pr edit")
    if [ "$3" = "--help" ]; then echo "      --attach file   Attach an image"; exit 0; fi
    if [ "$GH_DEBUG" = api ]; then
      for i in 1 2 3 4; do echo '  "url": "https://github.com/user-attachments/assets/00000000-0000-0000-0000-00000000000'$i'"' >&2; done
    fi
    echo "read: operation timed out" >&2; exit 1;;
  "api -X") for a in "$@"; do case "$a" in body=@*) cp "${{a#body=@}}" {shlex.quote(inl_state)};; esac; done;;
esac
""")
            os.environ["ASD_GH"] = os.path.join(bindir, "fakegh_inline")
            profile_doc["proofs"]["attach"] = "pr-inline"
            with open(prof_path, "w") as f:
                json.dump(profile_doc, f)
            res = attach(repo, "W-901", os.path.join(home, "after"), pr="https://github.com/o/r/pull/5")
            with open(inl_state) as f:
                body = f.read()
            glog = open(inl_log).read()
            check("attach pr-inline: the saved body shows every capture as an uploaded asset, no ./ reference left",
                  res["ok"] and res.get("pr_updated") and len(set(re.findall(r"user-attachments/assets/[0-9a-f-]+", body))) == 4
                  and "](./" not in body and "## Summary" in body and body.startswith("## Proofs"), body + json.dumps(res.get("errors")))
            check("attach pr-inline: the save was retried with --attach per capture and then went through REST",
                  glog.count("pr edit https://github.com/o/r/pull/5 --body-file") == 2 and glog.count("--attach ./") >= 8
                  and "after-save-done-desktop.png#after" in glog and "api -X PATCH repos/o/r/pulls/5" in glog, glog)
            check("attach pr-inline: the build-log line names the method", attach_line(res).endswith("(pr-inline)"))
            # a save that never lands is an error, never a success
            os.remove(inl_state)
            with open(inl_state, "w") as f:
                f.write("## Summary\n")
            _fake(os.path.join(bindir, "fakegh_inline"), f"""case "$1 $2" in
  "pr view") cat {shlex.quote(inl_state)};;
  "pr edit") if [ "$3" = "--help" ]; then echo "--attach"; exit 0; fi; echo "read: operation timed out" >&2; exit 1;;
  *) exit 1;;
esac
""")
            res = attach(repo, "W-901", os.path.join(home, "after"), pr="https://github.com/o/r/pull/5")
            check("attach pr-inline: no verified upload is an error", not res["ok"] and not res.get("pr_updated")
                  and any("pr-inline" in e for e in res["errors"]), json.dumps(res.get("errors")))
            os.environ["ASD_GH"] = os.path.join(bindir, "fakegh")
            profile_doc["proofs"]["attach"] = "commit:docs/proofs"
            with open(prof_path, "w") as f:
                json.dump(profile_doc, f)
            res = attach(repo, "W-901", os.path.join(home, "after"))
            tracked = git(repo, "ls-files", "docs/proofs")
            check("attach commit:<dir> commits the captures under the directory",
                  res["ok"] and "docs/proofs/ENG-12/after/save-done-mobile.png" in tracked
                  and "docs/proofs/ENG-12/before/save-done-desktop.png" in tracked, tracked + json.dumps(res.get("errors")))
            check("attach commit:<dir> links the files on the branch",
                  "https://github.com/o/r/blob/" in res["section"] and "?raw=true" in res["section"])
            v = read_json(os.path.join(after, "verify.json"))
            v["ok"] = False
            v["problems"] = ["x"]
            write_json(os.path.join(after, "verify.json"), v)
            try:
                attach(repo, "W-901", after)
                check("attach refuses a bundle that failed its checks", False)
            except Failure:
                pass

            # the set checks reach verify, and `--since` keeps what a change cannot affect
            since_dir = os.path.join(home, "after")
            flows = [{"name": "save", "criterion": 1, "paths": ["web/save/*"], "expect": ["Saved"], "steps": [{"goto": "/s"}]},
                     {"name": "list", "criterion": 1, "paths": ["web/list/*"], "steps": [{"goto": "/l"}]},
                     {"name": "any", "criterion": 1, "steps": [{"goto": "/a"}]}]
            conf = proofs_conf(repo)
            conf["stack"]["seed_paths"] = ["seed/*"]
            old = {"viewports": conf["gui"]["viewports"], "flows": {f["name"]: flow_record(f) for f in flows},
                   "files": [{"kind": "image", "file": "save-done-desktop.png", "flow": n} for n in ("save", "list", "any")]}

            def retaken(changed, old=old, conf=conf, flows=flows):
                return [f["name"] for f in affected(flows, old, since_dir, changed, conf)[0]]

            check("since: the flows whose paths changed, and the flows without paths",
                  retaken(["web/list/page.tsx"]) == ["list", "any"] and retaken(["docs/x.md"]) == ["any"])
            check("since: a change of the pinned UI state retakes all",
                  retaken([], conf={**conf, "pin_cookies": {"a": "1"}}) == ["save", "list", "any"])
            check("since: changed seed data retakes all", retaken(["seed/demo.sql"]) == ["save", "list", "any"])
            unset = {**conf, "stack": {**conf["stack"], "seed_paths": []}}
            check("since: with no seed_paths only the affected flows are retaken",
                  retaken(["web/list/page.tsx"], conf=unset) == ["list", "any"]
                  and retaken(["seed/demo.sql"], conf=unset) == ["any"])
            edited = [dict(flows[0], expect=["Stored"]), *flows[1:]]
            check("since: a changed GUI file that no flow names retakes all",
                  retaken(["web/layout.tsx"], conf={**conf, "gui": {**conf["gui"], "paths": ["web/*"]}})
                  == ["save", "list", "any"])
            check("since: a changed flow is retaken", retaken([], flows=edited) == ["save", "any"])
            check("since: a flow that had an error is retaken",
                  retaken([], old={**old, "page_errors": [{"flow": "list"}]}) == ["list", "any"])
            check("steps: `paths` and `expect` are lists", any("`paths`" in p for p in steps_problems(
                {"flows": [{"name": "a", "criterion": 1, "paths": "web/*", "steps": [{"goto": "/"}]}]})))

            man = read_json(os.path.join(since_dir, "manifest.json"))
            man["flows"] = {"save": {"expect": ["Saved"]}}
            man["files"][0]["text"] = "save-done-desktop.txt"
            with open(os.path.join(since_dir, "save-done-desktop.txt"), "w") as f:
                f.write("Settings not stored")
            write_json(os.path.join(since_dir, "manifest.json"), man)
            _fake(os.path.join(bindir, "ffmpeg"), "exit 0\n")
            bad_set = verify(repo, "W-901")
            check("verify: the set checks fail the bundle",
                  not bad_set["ok"] and any("expected `Saved`" in p for p in bad_set["problems"]), json.dumps(bad_set["problems"]))

            # a --since run with nothing to retake needs no stack and no driver, and keeps every capture
            profile_doc["proofs"]["stack"]["seed_paths"] = ["seed/*"]
            with open(prof_path, "w") as f:
                json.dump(profile_doc, f)
            spec_flows = [{"name": "save", "criterion": 1, "paths": ["web/save/*"],
                           "steps": [{"goto": "/s"}, {"wait_for": "main >> h1"}, {"screenshot": "done"}]}]
            write_json(os.path.join(home, "steps.json"), {"flows": spec_flows})
            man.update(phase="after", head=git(repo, "rev-parse", "HEAD"), flows={"save": flow_record(spec_flows[0])},
                       viewports=proofs_conf(repo)["gui"]["viewports"], errors=[], page_errors=[])
            man["files"] = man["files"][:1]
            write_json(os.path.join(since_dir, "manifest.json"), man)
            real_tool, globals()["tool"] = tool, lambda root, name: "/bin/false"
            try:
                res = capture(repo, "W-901", "after", since="")
            finally:
                globals()["tool"] = real_tool
            kept = read_json(os.path.join(since_dir, "manifest.json"))
            check("since: an unaffected capture is kept, marked, and its old verdict removed",
                  res["retaken"] == [] and res["kept"] == 1 and kept["files"][0]["kept"] == man["head"]
                  and os.path.isfile(os.path.join(since_dir, "save-done-desktop.txt"))
                  and not os.path.exists(os.path.join(since_dir, "verify.json")), json.dumps(res))
            profile_doc["proofs"]["stack"]["seed_paths"] = []
            with open(prof_path, "w") as f:
                json.dump(profile_doc, f)
            note = io.StringIO()
            with contextlib.redirect_stderr(note):
                res = capture(repo, "W-901", "after", since="")
            check("since: with no seed_paths the captures are kept and one note says a seed change cannot be seen",
                  res["kept"] == 1 and note.getvalue().count("cannot see a seed change") == 1, note.getvalue())
            conf_all = []
            real_stack, globals()["stack_up"] = stack_up, lambda root: conf_all.append(1) or (_ for _ in ()).throw(Failure("stop"))
            real_tool, globals()["tool"] = tool, lambda root, name: "/bin/false"
            real_pw, globals()["ensure_playwright"] = ensure_playwright, lambda *a: {}
            try:
                capture(repo, "W-901", "after", since="", retake_all=True)
            except Failure:
                pass
            finally:
                globals()["stack_up"], globals()["tool"], globals()["ensure_playwright"] = real_stack, real_tool, real_pw
            check("since: --retake-all takes an unaffected flow again",
                  conf_all == [1] and not os.path.exists(os.path.join(since_dir, "save-done-desktop.txt")))
            profile_doc["proofs"]["stack"]["seed_paths"] = ["seed/*"]
            with open(prof_path, "w") as f:
                json.dump(profile_doc, f)
            check("the proof section marks a kept capture",
                  "(kept from `" in section_markdown([(since_dir, kept, {})], {}, "ticket-links", None, "", None))
            # the phase runs `itest` before the after capture: the capture keeps the record and log of this head
            # (a flow of the base only, so neither capture needs the driver)
            write_json(os.path.join(home, "steps.json"), {"flows": [dict(spec_flows[0], phases=["before"])]})
            itest(repo, "W-901")
            for since, how in ((None, "a full capture"), ("", "--since")):
                capture(repo, "W-901", "after", since=since)
                got = read_json(os.path.join(since_dir, "manifest.json")).get("itest")
                check(f"itest: {how} keeps the record and the log of the same head",
                      bool(got) and got["exit"] == 0 and os.path.isfile(os.path.join(since_dir, "itest.log")), repr(got))
            def no_stack(root):
                raise Failure("stop")

            def stopped(since):
                real = stack_up, tool, ensure_playwright
                globals().update(stack_up=no_stack, tool=lambda root, name: "/bin/false", ensure_playwright=lambda *a: {})
                try:
                    capture(repo, "W-901", "after", since=since)
                    return False
                except Failure:
                    return True
                finally:
                    globals().update(zip(("stack_up", "tool", "ensure_playwright"), real))

            write_json(os.path.join(home, "steps.json"), {"flows": spec_flows})
            itest(repo, "W-901")
            stopped(None)
            left = read_json(os.path.join(since_dir, "manifest.json"))
            check("itest: a capture that fails keeps the record, and the bundle does not verify",
                  "itest" in left and not verify(repo, "W-901")["ok"], json.dumps(left))
            # a commit after the bundle, then `--since HEAD`: the bundle's own head still counts
            left.update(errors=[], flows={"save": flow_record(spec_flows[0])}, viewports=proofs_conf(repo)["gui"]["viewports"],
                        files=[{"kind": "image", "file": "itest.log", "flow": "save"}])
            write_json(os.path.join(since_dir, "manifest.json"), left)
            os.makedirs(os.path.join(repo, "web", "save"), exist_ok=True)
            with open(os.path.join(repo, "web", "save", "page.tsx"), "w") as f:
                f.write("x\n")
            git(repo, "add", "web")
            git(repo, "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", "page")
            check("since: a later REV does not keep a capture an earlier commit changed", stopped("HEAD"))
            write_json(os.path.join(home, "steps.json"), {"flows": [dict(spec_flows[0], phases=["before"])]})
            stale = read_json(os.path.join(since_dir, "manifest.json"))
            stale["itest"] = dict(stale.get("itest") or {}, head="0" * 40)
            write_json(os.path.join(since_dir, "manifest.json"), stale)
            capture(repo, "W-901", "after")
            check("itest: a capture drops the record and the log of another head",
                  "itest" not in read_json(os.path.join(since_dir, "manifest.json"))
                  and not os.path.exists(os.path.join(since_dir, "itest.log")))
            os.remove(os.path.join(home, "steps.json"))

            # steps validation and the capture without a driver
            check("steps: a flow with no criterion is refused", any("criterion" in p for p in steps_problems(
                {"flows": [{"name": "a", "steps": [{"goto": "/"}]}]})))
            check("steps: `before` must name a screenshot step", any("before" in p for p in steps_problems(
                {"flows": [{"name": "a", "criterion": 1, "before": "x", "steps": [{"goto": "/"}]}]})))
            check("steps: an unknown phase is refused", any("phases" in p for p in steps_problems(
                {"flows": [{"name": "a", "criterion": 1, "phases": ["during"], "steps": [{"goto": "/"}]}]})))
            wf = [{"name": "a", "steps": [{"goto": "/x"}, {"wait_for_url": "/y?z=1#h"}, {"wait_for_url": "**/glob/*"},
                                          {"goto": "x"}, {"click": "a"}, {"goto": "/x"}, {"goto": "//evil.test/"},
                                          {"goto": "https://h.test/p"}, {"screenshot": "s1"}, {"goto": "/late"}],
                   "before": "s1"},
                  {"name": "b", "phases": ["after"], "steps": [{"goto": "/b"}, {"goto": "/y?z=1"}]}]
            check("warmup: goto and concrete wait_for_url, once each, no globs or relative paths",
                  warmup_urls(wf, "after") == ["/x", "/y?z=1", "https://h.test/p", "/late", "/b"], str(warmup_urls(wf, "after")))
            check("warmup: before phase stops at the before shot and skips after-only flows",
                  warmup_urls(wf, "before") == ["/x", "/y?z=1", "https://h.test/p"], str(warmup_urls(wf, "before")))
            check("warmup: replay warms the after flows", warmup_urls(wf, "replay") == warmup_urls(wf, "after"))
            warmed = {"/x"}
            check("warmup: a URL already warmed in this process is skipped",
                  "/x" not in warmup_urls(wf, "after", warmed) and "/late" in warmed)
            cold = {"viewports": [{"name": "desktop", "width": 1440}, {"name": "mobile", "width": 390}],
                    "files": [{"flow": "add", "viewport": "desktop", "kind": "error-image", "file": "d.png"},
                              {"flow": "add", "viewport": "mobile", "kind": "image", "file": "m.png"}],
                    "errors": [{"flow": "add", "viewport": "desktop", "step": 3, "message": "Timeout"}]}
            check("hint: a failure on the first viewport only names the compile reload",
                  len(reload_hints(cold)) == 1 and "compile reload" in reload_hints(cold)[0], str(reload_hints(cold)))
            later = dict(cold, errors=[dict(cold["errors"][0], viewport="mobile")])
            both = dict(cold, errors=cold["errors"] + later["errors"])
            check("hint: none when the later viewport fails, or both fail",
                  reload_hints(later) == [] and reload_hints(both) == [] and reload_hints(dict(cold, errors=[])) == [])
            cold_dir = os.path.join(td, "cold")
            os.makedirs(cold_dir)
            write_json(os.path.join(cold_dir, "manifest.json"), dict(cold, phase="after"))
            v = verify(repo, "W-901", cold_dir)
            check("hint: verify and its log line carry it",
                  len(v["hints"]) == 1 and "compile reload" in verify_line(v), verify_line(v))
            again = [{"flow": "add", "viewport": "desktop", "step": 3}] * 2
            check("retry: the log line names each retried flow and viewport",
                  "retried after a page reload: add desktop x2" in verify_line(dict(v, retries=again))
                  and "retried" not in verify_line(v), verify_line(dict(v, retries=again)))
            check("retry: a rerun without a data reset says so, and how to fix it",
                  verify_line(dict(v, retries=[dict(r, data_reset=False) for r in again])).count(
                      "add desktop x2 (data not reset: set proofs.stack.reset)") == 1, verify_line(dict(v, retries=again)))
            reset_done = [dict(r, data_reset=True) for r in again]
            check("retry: a rerun after a data reset carries no such note",
                  "data not reset" not in verify_line(dict(v, retries=reset_done)), verify_line(dict(v, retries=reset_done)))
            unreset = reload_hints({"retries": [dict(r, data_reset=False) for r in again]})
            check("hint: a rerun on saved data is explained once per flow",
                  len(unreset) == 1 and "proofs.stack.reset" in unreset[0] and "add" in unreset[0], str(unreset))
            check("hint: none after a data reset", reload_hints({"retries": reset_done}) == [])
            check("steps: an unknown action is refused", any("step 1" in p for p in steps_problems(
                {"flows": [{"name": "a", "criterion": 1, "steps": [{"drag": "x"}]}]})))
            up = [{"goto": "/x"}, {"upload": ["input[type=file]", "fixtures/bom.xlsx"]},
                  {"wait_for": "main >> table"}, {"screenshot": "a"}]
            check("steps: an upload of a proofs-folder fixture is accepted",
                  not steps_problems({"flows": [{"name": "a", "criterion": 1, "steps": up}]}))
            for wrong in (["input", "/etc/passwd"], ["input", "../x.xlsx"], "input", ["input", ""]):
                check(f"steps: upload {wrong!r} is refused", any("upload" in p for p in steps_problems(
                    {"flows": [{"name": "a", "criterion": 1, "steps": [{"goto": "/x"}, {"upload": wrong},
                                                                         {"wait_for": "main >> t"}, {"screenshot": "a"}]}]})))
            check("steps: a shot after an upload needs a wait_for", any("wait_for" in p for p in steps_problems(
                {"flows": [{"name": "a", "criterion": 1, "steps": [{"goto": "/x"}, {"wait_for": "main >> t"},
                                                                     {"upload": ["i", "f.csv"]}, {"screenshot": "a"}]}]})))
            # #811: the steps.json lint
            def lint(steps):
                return steps_problems({"flows": [{"name": "a", "criterion": 1, "steps": steps}]})
            check("lint: a shot after a wait_for scoped to main passes",
                  lint([{"goto": "/x"}, {"wait_for": "main >> role=button[name='Save']"}, {"screenshot": "s"}]) == [])
            check("lint: [role=main] and css=main scopes pass",
                  lint([{"goto": "/x"}, {"wait_for": "[role=main] .card"}, {"scroll_to": "css=main button"}, {"screenshot": "s"}]) == [])
            check("lint: a shot whose only wait is a timeout is refused",
                  any("wait_for" in p and "timeout" in p for p in lint([{"goto": "/x"}, {"wait": 2000}, {"screenshot": "s"}])))
            check("lint: a page-wide text selector is refused",
                  any("not scoped" in p for p in lint([{"goto": "/x"}, {"wait_for": "text=Waiting for Ann"}, {"screenshot": "s"}])))
            check("lint: a bare role selector is refused",
                  any("not scoped" in p for p in lint([{"goto": "/x"}, {"wait_for": "role=heading[name='Settings']"}, {"screenshot": "s"}])))
            check("lint: a scroll_to outside main is refused",
                  any("scroll_to" in p for p in lint([{"goto": "/x"}, {"wait_for": "main >> h1"}, {"scroll_to": "#sidebar"}, {"screenshot": "s"}])))
            check("lint: each shot needs its own wait_for",
                  len(lint([{"goto": "/x"}, {"wait_for": "main >> h1"}, {"screenshot": "a"}, {"click": "#b"}, {"screenshot": "b"}])) == 1)
            check("lint: a flow ending on a click with no wait_for is refused",
                  any("closing shot" in p for p in lint([{"goto": "/x"}, {"wait_for": "main >> h1"}, {"screenshot": "a"}, {"click": "#b"}])))
            check("lint: `main` is not matched by a longer tag name",
                  any("not scoped" in p for p in lint([{"goto": "/x"}, {"wait_for": "mainframe >> h1"}, {"screenshot": "s"}])))
            try:
                capture(repo, "W-901", "before")
                check("capture without steps.json is bad input", False)
            except BadInput as e:
                check("capture without steps.json names the file", "steps.json" in str(e))

            # skip line
            dossier = find_dossier(repo, "W-901")
            import dossier_edit
            dossier_edit.log_or_say(dossier, [skip_line("no GUI and no integration test touch this change")])
            check("skip writes PROOFS: skipped — <reason>", "PROOFS: skipped — no GUI" in open(dossier).read())
            why = skip_refusal(repo, "W-901", None)
            check("skip is refused when the proof applies (GUI or integration tests due)",
                  why is not None and "blocked" in why, str(why))
            check("an owner ruling allows the skip", skip_refusal(repo, "W-901", "OWNER-RULING W-901 2026-12-06") is None)

            # The toolchain: `mise env` in the checkout puts its pinned node first, whatever the caller's PATH.
            pinned = os.path.join(td, "pinned-bin")
            os.makedirs(pinned)
            _fake(os.path.join(pinned, "node"), "echo pinned-node\n")
            _fake(os.path.join(bindir, "mise"), "echo '{\"PATH\": \"%s\"}'\n" % pinned)
            _TOOLCHAIN.clear()
            check("toolchain: node comes from `mise env` in the checkout", tool(repo, "node") == os.path.join(pinned, "node"),
                  str(tool(repo, "node")))
            check("toolchain: the caller's PATH stays behind the pinned tools",
                  toolchain_env(repo)["PATH"].split(os.pathsep)[0] == pinned and bindir in toolchain_env(repo)["PATH"])
            os.remove(os.path.join(bindir, "mise"))
            _TOOLCHAIN.clear()
            real_node = tool(repo, "node")
            if real_node and real_node != os.path.join(pinned, "node"):
                empty = os.path.join(td, "no-playwright")
                os.makedirs(empty)
                try:
                    ensure_playwright(repo, empty, True)
                    check("preflight: no Playwright is a failure, never a skip", False)
                except Failure as e:
                    check("preflight: no Playwright is a failure, never a skip", "no playwright" in str(e), str(e))

            # The real driver against the static page: only where node, Playwright and a browser are present.
            why = _playwright_ok(os.environ.get("ASD_PROOF_PLAYWRIGHT_FROM"))
            if why:
                print(f"SKIP  playwright smoke: {why}")
            else:
                profile_doc["proofs"]["gui"]["playwright_from"] = os.path.relpath(
                    os.environ["ASD_PROOF_PLAYWRIGHT_FROM"], repo)
                with open(prof_path, "w") as f:
                    json.dump(profile_doc, f)
                write_json(os.path.join(home, "steps.json"), {"login": False, "flows": [{
                    "name": "save", "criterion": 1, "before": "start", "steps": [
                        {"goto": "/index.html"}, {"wait_for": "main >> h1"}, {"screenshot": "start"}, {"click": "#save"},
                        {"wait_for": "main >> #msg:has-text('Saved')"}, {"screenshot": "done"}]}]})
                res = capture(repo, "W-901", "before")
                m = read_json(os.path.join(res["bundle"], "manifest.json"))
                shots = sorted(f["file"] for f in m["files"])
                check("playwright smoke: the before run stops at the flow's before shot", not m["errors"] and shots == [
                    "save-start-desktop.png", "save-start-mobile.png"], json.dumps(m["errors"]) + str(shots))
                res = capture(repo, "W-901", "after")
                m = read_json(os.path.join(res["bundle"], "manifest.json"))
                shots = sorted(f["file"] for f in m["files"])
                check("playwright smoke: the after run takes every shot per viewport, no error", not m["errors"] and shots == [
                    "save-done-desktop.png", "save-done-mobile.png", "save-start-desktop.png", "save-start-mobile.png"],
                      json.dumps(m["errors"]) + str(shots))
                check("playwright smoke: the stack is down again", not stack_status(repo)["up"])
                texts = [t for _, t in proof_checks.shots(res["bundle"], m)]
                check("playwright smoke: each shot has its page text", len(texts) == 4 and all(t and "Settings" in t for t in texts),
                      repr(texts))
                two = {"login": False, "flows": [{
                    "name": n, "criterion": 1, "paths": [f"web/{n}/*"], "viewports": ["desktop"], "steps": [
                        {"goto": "/index.html"}, {"wait_for": "main >> h1"},
                        {"screenshot": {"name": "page", "unchanged": n == "two"}}]} for n in ("one", "two")]}
                write_json(os.path.join(home, "steps.json"), two)
                capture(repo, "W-901", "after")
                os.makedirs(os.path.join(repo, "web", "one"))
                with open(os.path.join(repo, "web", "one", "page.tsx"), "w") as f:
                    f.write("x\n")
                res = capture(repo, "W-901", "after", since="")
                m = read_json(os.path.join(res["bundle"], "manifest.json"))
                check("playwright smoke: --since retakes the affected flow and keeps the other",
                      res["retaken"] == ["one"] and res["kept"] == 1 and not m["errors"]
                      and sorted((f["flow"], bool(f.get("kept")), bool(f.get("unchanged"))) for f in m["files"])
                      == [("one", False, False), ("two", True, True)]
                      and verify(repo, "W-901", res["bundle"])["ok"], json.dumps(res) + json.dumps(m["files"]))
                shutil.rmtree(os.path.join(repo, "web"))
                write_json(os.path.join(home, "steps.json"), {"login": False, "flows": [{
                    "name": "save", "criterion": 1, "before": "start", "steps": [
                        {"goto": "/index.html"}, {"wait_for": "main >> h1"}, {"screenshot": "start"}, {"click": "#save"},
                        {"wait_for": "main >> #msg:has-text('Saved')"}, {"screenshot": "done"}]}]})
                rep = replay(repo, "W-901", os.path.join(td, "replay"))
                check("replay: the saved steps and tests run into a new bundle",
                      read_json(os.path.join(td, "replay", "manifest.json"))["phase"] == "replay"
                      and rep["itest"]["exit"] == 0 and rep["capture"]["files"] == 4, json.dumps(rep)[:300])
                os.makedirs(os.path.join(home, "fixtures"), exist_ok=True)
                with open(os.path.join(home, "fixtures", "bom.csv"), "w") as f:
                    f.write("sku,qty\n0687794,2\n")
                write_json(os.path.join(home, "steps.json"), {"login": False, "flows": [{
                    "name": "upload", "criterion": 1, "viewports": ["desktop"], "steps": [
                        {"goto": "/index.html"}, {"upload": ["#file", "fixtures/bom.csv"]},
                        {"wait_for": "main >> #picked:has-text('bom.csv')"}, {"screenshot": "picked"}]}]})
                res = capture(repo, "W-901", "after")
                m = read_json(os.path.join(res["bundle"], "manifest.json"))
                check("playwright smoke: an upload step sets the proofs-folder fixture on the file input",
                      not m["errors"] and [f["file"] for f in m["files"]] == ["upload-picked-desktop.png"],
                      json.dumps(m["errors"]))
                write_json(os.path.join(home, "steps.json"), {"login": False, "flows": [{
                    "name": "timing", "criterion": 1, "video": True, "viewports": ["desktop"], "steps": [
                        {"goto": "/index.html"}, {"click": "#save"}, {"wait": 300}, {"wait_for": "main >> #msg"}]}]})
                res = capture(repo, "W-901", "after")
                m = read_json(os.path.join(res["bundle"], "manifest.json"))
                kinds = sorted(f["kind"] for f in m["files"])
                check("playwright smoke: a video flow saves a video, or names why it could not",
                      "video" in kinds or any("video" in e["message"] for e in m["errors"]), json.dumps(m)[:300])
                if "video" in kinds:
                    vids = [f["file"] for f in m["files"] if f["kind"] == "video"]
                    print("      video recorded: " + ", ".join(vids))
                    if shutil.which("ffprobe") and shutil.which("ffmpeg"):
                        probs = [q for v in vids for q in check_video(os.path.join(res["bundle"], v))]
                        check("playwright smoke: the recorded video has a stream, a duration and decodes whole",
                              probs == [], "; ".join(probs))
                        v = verify(repo, "W-901", res["bundle"])
                        check("playwright smoke: verify passes the bundle with its real video",
                              v["ok"] and v["videos"] == len(vids), json.dumps(v)[:300])
                    else:
                        print("SKIP  playwright smoke: ffprobe/ffmpeg not on PATH, the recorded video is not decoded")
                _reload_smoke(repo, home, check)
                _reset_smoke(repo, home, td, prof_path, profile_doc, seed, check)
                _settle_smoke(repo, home, prof_path, profile_doc, check)
        finally:
            try:
                stack_down(repo)
            except Exception:
                pass
            for k, val in saved.items():
                if val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = val
    # put-uploads: a local server takes PUTs; a failing file does not stop the others.
    with tempfile.TemporaryDirectory() as ptd:
        got: dict = {}

        class _Put(http.server.BaseHTTPRequestHandler):
            def do_PUT(self):
                got[self.path] = (self.rfile.read(int(self.headers.get("Content-Length", 0))), self.headers.get("x-test"))
                self.send_response(500 if self.path == "/bad" else 200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Put)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            fa, fb = os.path.join(ptd, "a.png"), os.path.join(ptd, "b.png")
            for fp, c in ((fa, b"AAA"), (fb, b"BBB")):
                with open(fp, "wb") as fh:
                    fh.write(c)
            man = os.path.join(ptd, "m.json")
            with open(man, "w") as fh:
                json.dump([{"path": fa, "url": base + "/bad", "headers": {"x-test": "1"}},
                           {"path": os.path.join(ptd, "missing.png"), "url": base + "/m", "headers": {}},
                           {"path": fb, "url": base + "/ok", "headers": [{"name": "x-test", "value": "2"}]}], fh)
            lines, ok = put_uploads(man)
            check("put-uploads: a failed file does not stop the others and the result is a failure",
                  not ok and len(lines) == 3 and lines[0].startswith("FAIL ") and "status 500" in lines[0]
                  and lines[1].startswith("FAIL ") and lines[2] == f"OK {fb}", json.dumps(lines))
            check("put-uploads: the body and the headers reach the URL",
                  got.get("/ok") == (b"BBB", "2") and got.get("/bad") == (b"AAA", "1"), repr(got))
        finally:
            srv.shutdown()
            srv.server_close()
    said = ("CHANGES-REQUIRED\n\n## PROOF-1: The button is cut off.\n- Capture: `after/list-390.png`\n- Criterion: AC-1\n"
            "- Kind: broken-ui\n- Severity: blocking\n\n## PROOF-2: No capture of the empty state\n- Capture: none\n"
            "- Kind: missing-proof\n- Severity: warn\n\nUNREACHED: none\nNOTICED: none\n")
    want = ["PROOF-REVIEW: PROOF-1 broken-ui — after/list-390.png — The button is cut off. — blocking",
            "PROOF-REVIEW: PROOF-2 missing-proof — none — No capture of the empty state — warn"]
    if review_lines(said) != want or review_lines("PASS\nnotes") != []:
        bad.append("review-log: one PROOF-REVIEW line per finding, none for a PASS: %r" % review_lines(said))
    with tempfile.TemporaryDirectory() as tmp:
        dossier, reply = (os.path.join(tmp, n) for n in ("W-1.md", "reply.txt"))
        for path, content in ((dossier, "---\nid: W-1\n---\n\n## Build log\n\n- first\n"), (reply, said)):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
        with contextlib.redirect_stdout(io.StringIO()):
            review_log(dossier, reply)
            review_log(dossier, reply)
        with open(dossier, encoding="utf-8") as fh:
            text = fh.read()
        if [l[2:] for l in text.splitlines() if l.startswith("- PROOF-REVIEW")] != want:
            bad.append("review-log: the return's lines are appended once: %r" % text)
    for b in bad:
        print(f"FAIL  {b}")
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


def skip_line(reason: str) -> str:
    return f"PROOFS: skipped — {reason.strip()}"


def skip_refusal(root: str, did: str, ruling: str | None) -> str | None:
    """A skip is for a change with nothing to prove. When `applies` finds GUI or integration proofs due, a proof
    that cannot run is `blocked` (an owner question), never skipped, unless the owner ruled the skip."""
    if ruling:
        return None
    a = applies(root, did)
    if a.get("enabled") and (a.get("gui") or a.get("itest")):
        return ("the proof applies here (" + "; ".join(a.get("reasons") or []) + "): a proof that cannot run is "
                "`proof_run.py blocked` and an owner question, not a skip. Only an owner ruling "
                "(--owner-ruling OWNER-RULING-REF) records a skip for it")
    return None


# ---------------------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------------------

def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, dossier=True):
        p.add_argument("--root", default=".", help="the checkout the proof runs in")
        if dossier:
            p.add_argument("--dossier", required=True, help="the dossier ID, e.g. W-014")
        p.add_argument("--proofs-dir", help="replaces <main checkout>/.discovery/proofs/<ID>")

    p = sub.add_parser("applies")
    common(p)
    p.add_argument("--base", help="also read the paths this branch changed since REV")
    p = sub.add_parser("stack")
    p.add_argument("action", choices=("up", "down", "url", "status"))
    common(p, dossier=False)
    p = sub.add_parser("capture")
    common(p)
    p.add_argument("--phase", required=True, choices=("before", "after"))
    p.add_argument("--steps")
    p.add_argument("--out")
    p.add_argument("--keep-stack", action="store_true")
    p.add_argument("--since", nargs="?", const="", metavar="REV",
                   help="after only: retake the flows whose `paths` match a file changed since the head of the bundle (or "
                        "since REV, if earlier), and the flows without `paths`; keep the other captures")
    p.add_argument("--retake-all", action="store_true",
                   help="with --since: retake every flow, when the demo data or the seed changed")
    p.add_argument("--no-warmup", action="store_true", help="skip the throwaway pass that compiles dev-server routes")
    p.add_argument("--no-preflight", action="store_true",
                   help="skip the route check (each goto requested once under the proof login before any screenshot)")
    p = sub.add_parser("itest")
    common(p)
    p.add_argument("--tests", help="comma list; default: the criteria's owner test files")
    p.add_argument("--out")
    p.add_argument("--with-stack", action="store_true")
    p = sub.add_parser("verify")
    common(p)
    p.add_argument("--bundle")
    p.add_argument("--log", help="the live dossier: write the PROOF-VERIFY: line")
    p = sub.add_parser("vrt")
    common(p, dossier=False)
    p.add_argument("--local", action="store_true")
    p.add_argument("--pr")
    p.add_argument("--log")
    p = sub.add_parser("replay")
    common(p)
    p.add_argument("--out", required=True)
    p.add_argument("--no-warmup", action="store_true")
    p = sub.add_parser("attach")
    common(p)
    p.add_argument("--bundle", required=True)
    p.add_argument("--pr")
    p.add_argument("--vrt", help="the VRT result line to quote in the section")
    p.add_argument("--log")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--member", action="store_true",
                   help="a batch member: --bundle may be the batch's directory (<dir>/<ID>), and the PR section is "
                        "`## Proofs — <ID>`")
    p.add_argument("--ticket-urls", help="tracker.via mcp: a JSON file {\"after/<file>\": url, ...} of the uploads "
                                         "the session made with the MCP tools (the keys `uploads` prints)")
    p = sub.add_parser("uploads")
    common(p)
    p.add_argument("--bundle", required=True)
    p.add_argument("--member", action="store_true")
    p = sub.add_parser("put-uploads")
    p.add_argument("--manifest", required=True,
                   help="a JSON list of {path, url, headers}: the file, and the signed URL and request headers "
                        "`prepare_attachment_upload` returned for it")
    p = sub.add_parser("skip")
    common(p)
    p.add_argument("--log", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--owner-ruling", help="the owner's ruling that skips a proof that applies")
    p = sub.add_parser("review-log")
    p.add_argument("--log", required=True, help="the live dossier: write the PROOF-REVIEW: lines")
    p.add_argument("--return", dest="returned", metavar="FILE", required=True, help="the lens's return; - reads stdin")
    p = sub.add_parser("blocked")
    p.add_argument("--log", required=True)
    p.add_argument("--reason", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "applies":
            print(json.dumps(applies(a.root, a.dossier, a.base), indent=2))
        elif a.cmd == "stack":
            if a.action == "up":
                print(json.dumps(stack_up(a.root)))
            elif a.action == "down":
                print(json.dumps(stack_down(a.root)))
            elif a.action == "url":
                print(base_url(a.root, proofs_conf(a.root)))
            else:
                print(json.dumps(stack_status(a.root)))
        elif a.cmd == "capture":
            res = capture(a.root, a.dossier, a.phase, a.steps, a.out, a.keep_stack, a.proofs_dir,
                          warmup=not a.no_warmup, check_routes=not a.no_preflight, since=a.since, retake_all=a.retake_all)
            print(json.dumps(res, indent=2))
            return 0 if not res["errors"] else 1
        elif a.cmd == "itest":
            tests = [t for t in (a.tests or "").split(",") if t]
            res = itest(a.root, a.dossier, tests, a.out, a.with_stack, a.proofs_dir)
            print(json.dumps(res, indent=2))
            return 0 if res["exit"] == 0 else 1
        elif a.cmd == "verify":
            res = verify(a.root, a.dossier, a.bundle, a.proofs_dir)
            print(json.dumps(res, indent=2))
            log_lines(a.log, [verify_line(res)])
            return 0 if res["ok"] else 1
        elif a.cmd == "vrt":
            res, rc = vrt(a.root, a.local, a.pr)
            print(json.dumps(res, indent=2))
            if rc in (0, 1) and "error" not in res:
                log_lines(a.log, [vrt_line(res)])
            return rc
        elif a.cmd == "replay":
            res = replay(a.root, a.dossier, a.out, a.proofs_dir, warmup=not a.no_warmup)
            print(json.dumps(res, indent=2))
            return 0 if res["verify"]["ok"] else 1
        elif a.cmd == "attach":
            urls = read_json(a.ticket_urls) if a.ticket_urls else None
            if a.ticket_urls and not isinstance(urls, dict):
                raise BadInput(f"--ticket-urls {a.ticket_urls} is not a JSON object of key -> url")
            res = attach(a.root, a.dossier, a.bundle, a.pr, a.dry_run, a.proofs_dir, a.vrt, a.member, urls)
            print(json.dumps({k: v for k, v in res.items() if k != "section"}, indent=2))
            if a.dry_run:
                print(res["section"])
            elif res["ok"]:
                log_lines(a.log, [attach_line(res)])
            return 0 if res["ok"] else 1
        elif a.cmd == "uploads":
            print(json.dumps(upload_list(a.root, a.dossier, a.bundle, a.proofs_dir, a.member), indent=2))
            return 0
        elif a.cmd == "put-uploads":
            lines, ok = put_uploads(a.manifest)
            print("\n".join(lines))
            return 0 if ok else 1
        elif a.cmd == "skip":
            if not a.reason.strip():
                raise BadInput("--reason is empty")
            why = skip_refusal(a.root, a.dossier, a.owner_ruling)
            if why:
                raise BadInput(why)
            reason = a.reason.strip() + (f" ({a.owner_ruling})" if a.owner_ruling else "")
            log_lines(a.log, [skip_line(reason)])
        elif a.cmd == "review-log":
            return review_log(a.log, a.returned)
        elif a.cmd == "blocked":
            if not a.reason.strip():
                raise BadInput("--reason is empty")
            log_lines(a.log, [f"PROOFS: blocked — {a.reason.strip()}"])
    except BadInput as e:
        print(f"proof_run: {e}", file=sys.stderr)
        return 2
    except (Failure, subprocess.TimeoutExpired) as e:
        print(f"proof_run: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
