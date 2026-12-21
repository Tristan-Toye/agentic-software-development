"""Install a CI-built ASD plugin and opt individual projects into its MCP servers."""

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import tomllib

ASD = "agentic-software-development"
MARKET = "asd-local"
LABEL = "dev.tristan.asd-codex-sync"
REMOTE = "https://github.com/Tristan-Toye/agentic-software-development.git"


def install(home, dist):
    market = home / "asd-marketplace"
    staged = home / "asd-marketplace.next"
    previous = home / "asd-marketplace.previous"
    if staged.exists():
        shutil.rmtree(staged)
    shutil.copytree(dist, staged, ignore=shutil.ignore_patterns(".git"))
    if previous.exists():
        shutil.rmtree(previous)
    if market.exists():
        market.rename(previous)
    staged.rename(market)
    try:
        subprocess.run(
            ["codex", "plugin", "marketplace", "add", str(market)],
            check=True,
            timeout=90,
        )
        subprocess.run(
            ["codex", "plugin", "add", f"{ASD}@{MARKET}"], check=True, timeout=90
        )
    except Exception:
        market.rename(staged)
        if previous.exists():
            previous.rename(market)
        raise


def configure(home, repo, names):
    repo = repo.resolve(strict=True)
    config = repo / ".codex/config.toml"
    original = config.read_text() if config.exists() else ""
    start, end = "# ASD servers\n", "# End ASD servers\n"
    before, marker, tail = original.partition(start)
    if marker and end not in tail:
        raise ValueError(f"Incomplete generated section in {config}")
    market = home / "asd-marketplace"
    servers = json.loads((market / "servers.json").read_text())
    lines = []
    for name in names:
        server = servers[name]
        script = server["args"][0].replace(
            "${PLUGIN_ROOT}", str(market / "plugins" / ASD)
        )
        if not Path(script).is_file():
            raise FileNotFoundError(script)
        lines.extend(
            [
                f"[mcp_servers.{name}]",
                f"command = {json.dumps(server['command'])}",
                f"args = {json.dumps([script])}",
                f"cwd = {json.dumps(str(repo))}",
            ]
        )
        if name == "runs":
            common = subprocess.check_output(
                ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                cwd=repo,
                text=True,
            ).strip()
            lines.append("[mcp_servers.runs.env]")
            lines.append(f"ASD_RUNS_MCP_REPOS = {json.dumps(Path(common).parent.name)}")
    updated = (
        before.rstrip()
        + "\n"
        + start
        + "\n".join(lines)
        + "\n"
        + end
        + tail.partition(end)[2]
    )
    tomllib.loads(updated)
    config.parent.mkdir(exist_ok=True)
    config.write_text(updated)


def sync(home):
    sha = subprocess.check_output(
        ["git", "ls-remote", "--exit-code", REMOTE, "refs/heads/codex-dist"],
        text=True,
        timeout=45,
    ).split()[0]
    state = home / "asd-marketplace/.installed"
    if state.exists() and state.read_text() == sha:
        return
    import tempfile

    with tempfile.TemporaryDirectory() as dist:
        subprocess.run(
            ["git", "clone", "-q", "--depth=1", "--branch", "codex-dist", REMOTE, dist],
            check=True,
            timeout=120,
        )
        actual = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=dist, text=True
        ).strip()
        install(home, Path(dist))
        state.write_text(actual)


def install_agent():
    """Keep the login job independent of the branch checked out in Documents."""
    home = Path.home()
    runtime = home / ".local/share/asd/codex"
    runtime.mkdir(parents=True, exist_ok=True)
    script = runtime / "setup_codex.py"
    shutil.copyfile(__file__, script)
    log = str(home / "Library/Logs" / f"{LABEL}.log")
    path = home / "Library/LaunchAgents" / f"{LABEL}.plist"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        plistlib.dumps(
            {
                "Label": LABEL,
                "RunAtLoad": True,
                "StartInterval": 300,
                "ProgramArguments": [sys.executable, str(script), "--sync"],
                "EnvironmentVariables": {
                    "PATH": f"{home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                    "GIT_TERMINAL_PROMPT": "0",
                    "GIT_SSH_COMMAND": "ssh -o BatchMode=yes",
                },
                "StandardOutPath": log,
                "StandardErrorPath": log,
            }
        )
    )
    domain = f"gui/{os.getuid()}"
    subprocess.run(
        ["launchctl", "bootout", f"{domain}/{LABEL}"], check=False, capture_output=True
    )
    subprocess.run(["launchctl", "bootstrap", domain, str(path)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install-agent", action="store_true")
    mode.add_argument("--sync", action="store_true")
    mode.add_argument("--dist", type=Path)
    mode.add_argument("--project", type=Path)
    parser.add_argument("--servers", nargs="+", choices=["nav", "runs"])
    args = parser.parse_args()
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
    home.mkdir(parents=True, exist_ok=True)
    if args.install_agent:
        install_agent()
    elif args.sync:
        sync(home)
    elif args.dist:
        install(home, args.dist)
    elif args.servers:
        configure(home, args.project, args.servers)
    else:
        parser.error("--project requires --servers")


if __name__ == "__main__":
    main()
