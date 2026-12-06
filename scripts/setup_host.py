#!/usr/bin/env python3
"""Set up this plugin on a host, or check the setup: one command, safe to repeat.

    setup_host.py [options]            run every step whose check says `missing`
    setup_host.py doctor [options]     run only the checks; write nothing; exit 1 when a step is missing
    setup_host.py --only STEP ...      run one step
    setup_host.py --selftest

Steps, in this order (README.md, "Setting up on a new host"):

    tools      git, curl, claude and gh are named when absent (never installed);
               bun is installed (macOS: Homebrew; Linux: the pinned release of
               config/host-tools.json, sha256 checked before it is unpacked);
               the gh login is checked; the gh extension `stack` is installed
    plugin     the marketplace and the plugin, through `claude plugin`; the plugin
               is installed at user scope, so every --repo gets it (an install
               for one other project, or a disabled one, does not count)
    rules      config/claude/CLAUDE.md becomes <claude dir>/CLAUDE.md when that
               file is absent; an existing file is never changed
    dashboard  the service that keeps the dashboard running (launchd on macOS,
               a systemd user unit on Linux)
    repos      each --repo is added to ~/.agentic/active-repos.json
    accounts   ~/.agentic/accounts.json is written when absent
    telemetry  with --otel only: the telemetry receiver service

Options:
    --repo PATH            main checkout of a target repository; repeat for several
    --slack-user ID        Slack member id for the dashboard (optional)
    --claude-dir DIR       the Claude Code config dir (default ~/.claude)
    --marketplace SOURCE   what `claude plugin marketplace add` gets (default: the
                           GitHub repository of this clone's `origin`, else the clone)
    --otel                 also install the telemetry receiver service

The setup never starts a login, never calls sudo and never pipes a remote
script into a shell. Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLUGIN = "agentic-software-development"
PLUGIN_ID = f"{PLUGIN}@{PLUGIN}"
STEPS = ("tools", "plugin", "rules", "dashboard", "repos", "accounts", "telemetry")
QUESTIONS_LABEL = "dev.tristan.asd-questions"
OTEL_LABEL = "dev.tristan.asd-otel"


class Missing(Exception):
    """A step that cannot go on; the text says what the owner must do."""


def home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


def os_name() -> str:
    return os.environ.get("ASD_SETUP_OS") or platform.system()


def arch() -> str:
    m = (os.environ.get("ASD_SETUP_ARCH") or platform.machine()).lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def must(cmd: list[str], what: str) -> subprocess.CompletedProcess:
    r = run(cmd)
    if r.returncode != 0:
        tail = (r.stdout + r.stderr).strip().splitlines()[-3:]
        raise Missing(f"{what} failed (exit {r.returncode}): " + " | ".join(tail))
    return r


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- tools

def tools_lock() -> dict:
    return json.loads((REPO / "config" / "host-tools.json").read_text())["bun"]


def local_bin() -> Path:
    return home() / ".local" / "bin"


def gh_stack_present() -> bool:
    r = run(["gh", "extension", "list"])
    return r.returncode == 0 and "gh-stack" in r.stdout


def tools_check(opt) -> str | None:
    for cmd, hint in (
        ("git", "install git"),
        ("curl", "install curl"),
        ("claude", "install Claude Code (https://claude.com/claude-code), then log in once with `claude`"),
        ("gh", "install the GitHub CLI (https://cli.github.com)"),
    ):
        if not have(cmd):
            return f"{cmd}: {hint}"
    if not have("bun"):
        return "bun"
    if run(["gh", "auth", "status"]).returncode != 0:
        return "gh login: run `gh auth login`"
    if not gh_stack_present():
        return "gh extension stack"
    return None


def install_bun_linux() -> None:
    lock = tools_lock()
    row = lock["linux"].get(arch())
    if row is None:
        raise Missing(f"bun: config/host-tools.json has no row for linux {arch()}; install bun by hand")
    version = lock["version"]
    dest = home() / ".local" / "share" / "asd" / "tools" / "bun" / version
    link = local_bin() / "bun"
    if link.exists() or link.is_symlink():
        if not (link.is_symlink() and str(dest) in os.readlink(link)):
            raise Missing(f"bun: {link} exists and this setup did not make it; remove it or put it on PATH")
    url = f"https://github.com/oven-sh/bun/releases/download/bun-v{version}/{row['file']}"
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / row["file"]
    must(["curl", "--proto", "=https", "--tlsv1.2", "-fsSL", "--connect-timeout", "30",
          "--max-time", "1800", "-o", str(archive), url], "bun download")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != row["sha256"]:
        archive.unlink()
        raise Missing(f"bun: sha256 of {row['file']} is {digest}, the lock says {row['sha256']}; nothing was unpacked")
    with zipfile.ZipFile(archive) as z:
        name = next((n for n in z.namelist() if n.endswith("/bun") or n == "bun"), None)
        if name is None:
            raise Missing(f"bun: {row['file']} holds no file named bun")
        binary = dest / "bun"
        binary.write_bytes(z.read(name))
        binary.chmod(0o755)
    archive.unlink()
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink():
        link.unlink()
    link.symlink_to(binary)
    if not have("bun"):
        raise Missing(f"bun is installed at {link}; add {link.parent} to PATH and run the command again")


def tools_apply(opt) -> None:
    reason = tools_check(opt)
    if reason and reason != "bun" and not reason.startswith(("gh login", "gh extension")):
        raise Missing(reason)
    if not have("bun"):
        if os_name() == "Darwin":
            if not have("brew"):
                raise Missing("bun: Homebrew is absent (https://brew.sh); install it, or install bun by hand")
            must(["brew", "install", "oven-sh/bun/bun"], "brew install bun")
        else:
            install_bun_linux()
    if run(["gh", "auth", "status"]).returncode != 0:
        raise Missing("gh login: run `gh auth login`, then run the command again")
    if not gh_stack_present():
        must(["gh", "extension", "install", "github/gh-stack"], "gh extension install")


# ---------------------------------------------------------------- plugin

def claude_env(opt) -> dict:
    env = dict(os.environ)
    if Path(opt.claude_dir) != home() / ".claude":
        env["CLAUDE_CONFIG_DIR"] = str(opt.claude_dir)
    return env


def claude_json(opt, *args: str):
    r = run(["claude", "plugin", *args, "--json"], env=claude_env(opt))
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def plugin_check(opt) -> str | None:
    if not have("claude"):
        return "claude"
    markets = claude_json(opt, "marketplace", "list")
    if not any(isinstance(m, dict) and m.get("name") == PLUGIN for m in markets or []):
        return "marketplace"
    plugins = [p for p in claude_json(opt, "list") or [] if isinstance(p, dict) and p.get("id") == PLUGIN_ID]
    if not plugins:
        return "plugin"
    if any(p.get("scope") == "user" and p.get("enabled") is not False for p in plugins):
        return None
    # No user-scope install: each --repo needs its own enabled project or local install.
    covered = {os.path.realpath(p["projectPath"]) for p in plugins
               if p.get("enabled") is not False and isinstance(p.get("projectPath"), str)}
    if not opt.repo:
        return None if covered else "plugin (installed for no project; install at user scope)"
    for r in opt.repo:
        if os.path.realpath(r) not in covered:
            where = ", ".join(sorted(covered)) or "nowhere enabled"
            return f"plugin (not installed for {r}; installed for {where})"
    return None


def default_marketplace() -> str:
    r = run(["git", "-C", str(REPO), "remote", "get-url", "origin"])
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?\s*$", r.stdout if r.returncode == 0 else "")
    return m.group(1) if m else str(REPO)


def plugin_apply(opt) -> None:
    if not have("claude"):
        raise Missing("claude: install Claude Code first")
    env = claude_env(opt)
    if plugin_check(opt) == "marketplace":
        r = run(["claude", "plugin", "marketplace", "add", opt.marketplace or default_marketplace()], env=env)
        if r.returncode != 0:
            raise Missing("claude plugin marketplace add failed: " + (r.stdout + r.stderr).strip()[-300:])
    if (plugin_check(opt) or "").startswith("plugin"):
        r = run(["claude", "plugin", "install", PLUGIN_ID, "--scope", "user"], env=env)
        if r.returncode != 0:
            raise Missing("claude plugin install failed: " + (r.stdout + r.stderr).strip()[-300:])


# ---------------------------------------------------------------- rules

def rules_check(opt) -> str | None:
    return None if (Path(opt.claude_dir) / "CLAUDE.md").exists() else "CLAUDE.md"


def rules_apply(opt) -> None:
    target = Path(opt.claude_dir) / "CLAUDE.md"
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO / "config" / "claude" / "CLAUDE.md", target)


# ---------------------------------------------------------------- services

def service_file(label: str, unit: str) -> Path:
    if os_name() == "Darwin":
        return home() / "Library" / "LaunchAgents" / f"{label}.plist"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or home() / ".config")
    return base / "systemd" / "user" / unit


def port_answers(port: int, path: str = "/") -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3):
            return True
    except urllib.error.HTTPError:
        return True
    except (OSError, ValueError):
        return False


def questions_port() -> int:
    return int(os.environ.get("ASD_QUESTIONS_PORT") or 7317)


def otel_port() -> int:
    return int(os.environ.get("ASD_OTEL_PORT") or 4318)


def wait_port(port: int, seconds: int = 20) -> bool:
    import time
    end = time.time() + seconds
    while time.time() < end:
        if port_answers(port):
            return True
        time.sleep(0.5)
    return port_answers(port)


def dashboard_check(opt) -> str | None:
    if not service_file(QUESTIONS_LABEL, "asd-questions.service").exists():
        return "service"
    if not port_answers(questions_port()):
        return f"no answer on port {questions_port()}"
    return None


def dashboard_apply(opt) -> None:
    cmd = ["bash", str(REPO / "scripts" / "install_questions_agent.sh")]
    if opt.slack_user:
        cmd += ["--slack-user", opt.slack_user]
    must(cmd, "install_questions_agent.sh")
    if not wait_port(questions_port()):
        raise Missing(f"the dashboard service is installed but nothing answers on port {questions_port()}; read its log")


def telemetry_check(opt) -> str | None:
    if not opt.otel:
        return None
    if not service_file(OTEL_LABEL, "asd-otel.service").exists():
        return "service"
    if not port_answers(otel_port(), "/health"):
        return f"no answer on port {otel_port()}"
    return None


def telemetry_apply(opt) -> None:
    if not opt.otel:
        return
    must(["bash", str(REPO / "scripts" / "install_otel_agent.sh")], "install_otel_agent.sh")
    if not wait_port(otel_port()):
        raise Missing(f"the telemetry service is installed but nothing answers on port {otel_port()}; read its log")


# ---------------------------------------------------------------- repos, accounts

def agentic() -> Path:
    return home() / ".agentic"


def active_roots() -> set[str]:
    j = read_json(agentic() / "active-repos.json") or {}
    return {os.path.realpath(v) for v in (j.get("repos") or {}).values() if isinstance(v, str)}


def repos_check(opt) -> str | None:
    have_roots = active_roots()
    for r in opt.repo:
        if not (Path(r) / ".git").exists():
            return f"{r} is not a main checkout"
        if os.path.realpath(r) not in have_roots:
            return r
    return None


def repos_apply(opt) -> None:
    for r in opt.repo:
        if not (Path(r) / ".git").exists():
            raise Missing(f"--repo {r}: no git checkout there; clone it first")
        if os.path.realpath(r) not in active_roots():
            must([sys.executable, str(REPO / "scripts" / "run_dossier.py"), "active", "--add", "--root", r],
                 "run_dossier.py active --add")


def accounts_check(opt) -> str | None:
    j = read_json(agentic() / "accounts.json")
    return None if isinstance(j, dict) and j.get("accounts") else "accounts.json"


def accounts_apply(opt) -> None:
    if accounts_check(opt) is None:
        return
    d = str(Path(opt.claude_dir))
    h = str(home())
    if d.startswith(h):
        d = "~" + d[len(h):]
    agentic().mkdir(parents=True, exist_ok=True)
    (agentic() / "accounts.json").write_text(json.dumps({"accounts": [{"name": "main", "dir": d}]}, indent=2) + "\n")


CHECK = {"tools": tools_check, "plugin": plugin_check, "rules": rules_check, "dashboard": dashboard_check,
         "repos": repos_check, "accounts": accounts_check, "telemetry": telemetry_check}
APPLY = {"tools": tools_apply, "plugin": plugin_apply, "rules": rules_apply, "dashboard": dashboard_apply,
         "repos": repos_apply, "accounts": accounts_apply, "telemetry": telemetry_apply}


# ---------------------------------------------------------------- driver

class Options:
    def __init__(self) -> None:
        self.doctor = False
        self.only: str | None = None
        self.repo: list[str] = []
        self.slack_user = ""
        self.claude_dir = str(home() / ".claude")
        self.marketplace = ""
        self.otel = False


def parse(argv: list[str]) -> Options:
    o = Options()
    it = iter(argv)

    def value(flag: str) -> str:
        v = next(it, None)
        if v is None or v.startswith("--"):
            raise SystemExit(f"setup_host: {flag} needs a value")
        return v

    for a in it:
        if a == "doctor":
            o.doctor = True
        elif a == "--only":
            o.only = value(a)
            if o.only not in STEPS:
                raise SystemExit(f"setup_host: unknown step {o.only}; the steps are: {', '.join(STEPS)}")
        elif a == "--repo":
            o.repo.append(os.path.abspath(os.path.expanduser(value(a))))
        elif a == "--slack-user":
            o.slack_user = value(a)
            if not re.fullmatch(r"[A-Za-z0-9]+", o.slack_user):
                raise SystemExit("setup_host: --slack-user takes a Slack member id (letters and digits)")
        elif a == "--claude-dir":
            o.claude_dir = os.path.abspath(os.path.expanduser(value(a)))
        elif a == "--marketplace":
            o.marketplace = value(a)
        elif a == "--otel":
            o.otel = True
        else:
            raise SystemExit(f"setup_host: unknown argument {a}")
    return o


def main(argv: list[str]) -> int:
    if argv[:1] == ["--selftest"]:
        return selftest()
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__)
        return 0
    opt = parse(argv)
    if os_name() == "Linux":
        lb = str(local_bin())
        if lb not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = lb + os.pathsep + os.environ.get("PATH", "")
    steps = (opt.only,) if opt.only else STEPS
    if opt.doctor:
        bad = 0
        for s in steps:
            reason = CHECK[s](opt)
            print(f"{s}: " + ("ok" if reason is None else f"missing: {reason}"))
            bad += reason is not None
        return 1 if bad else 0
    for s in steps:
        reason = CHECK[s](opt)
        if reason is None:
            print(f"{s}: ok")
            continue
        try:
            APPLY[s](opt)
        except Missing as e:
            print(f"{s}: stopped: {e}", file=sys.stderr)
            return 1
        after = CHECK[s](opt)
        if after is not None:
            print(f"{s}: stopped: still missing after the step ran: {after}", file=sys.stderr)
            return 1
        print(f"{s}: done")
    return 0


# ---------------------------------------------------------------- selftest

STUB = r'''#!/usr/bin/env python3
import json, os, sys
name = os.path.basename(sys.argv[0]); a = sys.argv[1:]
state = os.environ["ASD_STUB_STATE"]
with open(os.path.join(state, "calls.log"), "a") as f:
    f.write(name + " " + " ".join(a) + "\n")
def flag(n): return os.path.exists(os.path.join(state, n))
def touch(n): open(os.path.join(state, n), "w").close()
if name == "gh":
    if a[:2] == ["auth", "status"]: sys.exit(0 if flag("gh-login") else 1)
    if a[:2] == ["extension", "list"]: print("gh stack\tgithub/gh-stack\tv0.1.0" if flag("gh-stack") else ""); sys.exit(0)
    if a[:2] == ["extension", "install"]: touch("gh-stack"); sys.exit(0)
if name == "claude":
    if a[:3] == ["plugin", "marketplace", "list"]:
        print(json.dumps([{"name": "agentic-software-development"}] if flag("market") else [])); sys.exit(0)
    if a[:3] == ["plugin", "marketplace", "add"]: touch("market"); sys.exit(0)
    if a[:2] == ["plugin", "list"]:
        out = []
        if flag("plugin"): out.append({"id": "agentic-software-development@agentic-software-development", "scope": "user", "enabled": True})
        if flag("plugin-other"): out.append({"id": "agentic-software-development@agentic-software-development", "scope": "local", "enabled": True, "projectPath": "/elsewhere"})
        print(json.dumps(out)); sys.exit(0)
    if a[:2] == ["plugin", "install"]: touch("plugin"); sys.exit(0)
if name == "curl":
    import shutil
    shutil.copyfile(os.environ["ASD_STUB_BUN_ZIP"], a[a.index("-o") + 1]); sys.exit(0)
if name == "brew":
    dst = os.path.join(os.path.dirname(sys.argv[0]), "bun")
    open(dst, "w").write("#!/bin/sh\nexit 0\n"); os.chmod(dst, 0o755); sys.exit(0)
sys.exit(0)
'''


def selftest() -> int:
    import tempfile
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = str(srv.server_address[1])
    me = str(Path(__file__).resolve())
    failed: list[str] = []
    cases = 0

    def expect(cond: bool, label: str) -> None:
        nonlocal cases
        cases += 1
        print(("ok:   " if cond else "FAIL: ") + label)
        if not cond:
            failed.append(label)

    def world(tmp: Path, osname: str, stubs: tuple[str, ...]):
        h = tmp / "home"
        b = tmp / "bin"
        st = tmp / "state"
        for d in (h, b, st):
            d.mkdir(parents=True)
        for s in stubs:
            (b / s).write_text(STUB)
            (b / s).chmod(0o755)
        for real in ("git", "bash", "python3", "uname", "dirname", "id", "mkdir", "cat", "rm"):
            src = shutil.which(real)
            if src and not (b / real).exists():
                (b / real).symlink_to(src)
        z = tmp / "bun.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("bun-linux-x64/bun", "#!/bin/sh\nexit 0\n")
        env = {"HOME": str(h), "PATH": str(b), "ASD_SETUP_OS": osname, "ASD_SETUP_ARCH": "x86_64",
               "ASD_STUB_STATE": str(st), "ASD_STUB_BUN_ZIP": str(z), "ASD_QUESTIONS_PORT": port,
               "ASD_OTEL_PORT": port, "ASD_ACTIVE_REPOS_FILE": str(h / ".agentic" / "active-repos.json")}
        return h, b, st, z, env

    def go(env: dict, *args: str):
        r = subprocess.run([sys.executable, me, *args], env=env, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def calls(st: Path) -> list[str]:
        p = st / "calls.log"
        return p.read_text().splitlines() if p.exists() else []

    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        # --- Linux, from nothing
        h, b, st, z, env = world(tmp / "linux", "Linux", ("gh", "claude", "curl", "systemctl"))
        repo = tmp / "linux" / "target"
        (repo / ".git").mkdir(parents=True)
        args = ("--repo", str(repo), "--marketplace", "owner/repo")
        rc, out = go(env, "doctor", *args)
        expect(rc == 1 and "tools: missing: bun" in out and "plugin: missing: marketplace" in out
               and "accounts: missing" in out and "telemetry: ok" in out, "doctor on an empty host names what is missing and exits 1")
        expect(not (h / ".agentic").exists() and not (h / ".claude").exists()
               and not any(" install" in c or " add" in c for c in calls(st)), "doctor writes nothing and installs nothing")
        rc, out = go(env, *args)
        expect(rc == 1 and "sha256" in out and "nothing was unpacked" in out
               and not (h / ".local" / "bin" / "bun").exists(), "a bun archive whose sha256 differs from the lock is never unpacked")
        lock = json.loads((REPO / "config" / "host-tools.json").read_text())
        fake_repo_lock = dict(lock)
        fake_repo_lock["bun"] = dict(lock["bun"], linux={"x86_64": {"file": "bun-linux-x64.zip",
                                                                     "sha256": hashlib.sha256(z.read_bytes()).hexdigest()}})
        env["ASD_SETUP_TOOLS_LOCK"] = str(tmp / "lock.json")
        (tmp / "lock.json").write_text(json.dumps(fake_repo_lock))
        rc, out = go(env, *args)
        expect(rc == 1 and "gh login" in out and (h / ".local" / "bin" / "bun").is_symlink(),
               "bun is installed from the pinned archive, then the run stops at the absent gh login")
        (st / "gh-login").touch()
        rc, out = go(env, *args)
        expect(rc == 0, "with the login the run finishes: " + out.strip().replace("\n", " / ")[-200:])
        unit = h / ".config" / "systemd" / "user" / "asd-questions.service"
        expect(unit.exists() and "ExecStart=" in unit.read_text() and "server.ts" in unit.read_text(),
               "Linux gets the systemd user unit of the dashboard")
        expect(any(c.startswith("systemctl --user enable asd-questions.service") for c in calls(st)), "the unit is enabled")
        expect(any(c == "claude plugin marketplace add owner/repo" for c in calls(st))
               and any(c == f"claude plugin install {PLUGIN_ID} --scope user" for c in calls(st)),
               "the marketplace and the plugin (at user scope) are installed through claude")
        expect((h / ".claude" / "CLAUDE.md").read_text() == (REPO / "config" / "claude" / "CLAUDE.md").read_text(),
               "the global rules file is installed when absent")
        acc = read_json(h / ".agentic" / "accounts.json")
        expect(acc == {"accounts": [{"name": "main", "dir": "~/.claude"}]}, "accounts.json names the one login")
        act = read_json(h / ".agentic" / "active-repos.json") or {}
        expect(os.path.realpath(str(repo)) in {os.path.realpath(v) for v in (act.get("repos") or {}).values()},
               "the target repository is in active-repos.json")
        n = len([c for c in calls(st) if " install" in c or " add" in c or "enable" in c or c.startswith("curl")])
        (h / ".claude" / "CLAUDE.md").write_text("mine\n")
        rc, out = go(env, *args)
        n2 = len([c for c in calls(st) if " install" in c or " add" in c or "enable" in c or c.startswith("curl")])
        expect(rc == 0 and n2 == n and out.count(": ok") == len(STEPS), "a second run changes nothing")
        expect((h / ".claude" / "CLAUDE.md").read_text() == "mine\n", "an existing rules file is never changed")
        rc, out = go(env, "doctor", *args)
        expect(rc == 0, "doctor is green on the finished host")
        rc, out = go(env, "doctor", "--otel", *args)
        expect(rc == 1 and "telemetry: missing: service" in out, "with --otel doctor asks for the telemetry service")
        rc, out = go(env, "--only", "telemetry", "--otel")
        expect(rc == 0 and (h / ".config" / "systemd" / "user" / "asd-otel.service").exists(), "--only telemetry installs that one service")
        # --- an install for one other project only does not count
        h2, b2, st2, z2, env2 = world(tmp / "other", "Linux", ("gh", "claude", "curl", "systemctl"))
        repo2 = tmp / "other" / "target"
        (repo2 / ".git").mkdir(parents=True)
        (st2 / "market").touch()
        (st2 / "plugin-other").touch()
        rc, out = go(env2, "doctor", "--repo", str(repo2), "--only", "plugin")
        expect(rc == 1 and "plugin: missing: plugin (not installed for" in out and "/elsewhere" in out,
               "doctor: a plugin installed only for another project is missing for this --repo: " + out.strip()[-200:])
        rc, out = go(env2, "--repo", str(repo2), "--only", "plugin")
        expect(rc == 0 and any(c == f"claude plugin install {PLUGIN_ID} --scope user" for c in calls(st2)),
               "the step then installs it at user scope: " + out.strip()[-200:])
        # --- macOS
        h, b, st, z, env = world(tmp / "mac", "Darwin", ("gh", "claude", "curl", "launchctl"))
        (st / "gh-login").touch()
        rc, out = go(env, "--marketplace", "owner/repo")
        expect(rc == 1 and "Homebrew is absent" in out, "macOS without Homebrew: the step names it and installs nothing")
        (b / "brew").write_text(STUB)
        (b / "brew").chmod(0o755)
        rc, out = go(env, "--marketplace", "owner/repo", "--slack-user", "U123")
        plist = h / "Library" / "LaunchAgents" / f"{QUESTIONS_LABEL}.plist"
        expect(rc == 0 and plist.exists() and "<string>U123</string>" in plist.read_text(),
               "macOS gets the LaunchAgent, with the Slack member id: " + out.strip().replace("\n", " / ")[-160:])
        expect(any(c == "brew install oven-sh/bun/bun" for c in calls(st)), "macOS installs bun with Homebrew")
        # --- arguments
        rc, out = go(env, "--only", "nothing")
        expect(rc != 0 and "unknown step" in out, "an unknown step is refused")
        rc, out = go(env, "--slack-user", "a;b")
        expect(rc != 0 and "Slack member id" in out, "a Slack id with other characters is refused")
    srv.shutdown()
    print(f"----\n{cases - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if os.environ.get("ASD_SETUP_TOOLS_LOCK"):
    _lock_path = Path(os.environ["ASD_SETUP_TOOLS_LOCK"])

    def tools_lock() -> dict:  # noqa: F811  (the selftest's lock)
        return json.loads(_lock_path.read_text())["bun"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
