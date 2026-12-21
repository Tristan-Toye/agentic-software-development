"""Smoke-test a generated distribution with a clean Codex profile and project."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import tomllib
from setup_codex import ASD, MARKET, configure, install


def check(home, project, dist):
    os.environ["CODEX_HOME"] = str(home)
    home.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (home / "config.toml").write_text(
        f'[projects."{project}"]\ntrust_level = "trusted"\n'
    )
    install(home, dist)
    cached = home / "plugins/cache" / MARKET / ASD / "local"
    expected = dist / "plugins" / ASD
    for card in (expected / "skills").glob("*/SKILL.md"):
        assert (cached / card.relative_to(expected)).read_bytes() == card.read_bytes()

    def servers():
        data = subprocess.check_output(["codex", "mcp", "list", "--json"], cwd=project)
        return {s["name"] for s in json.loads(data) if s["enabled"]}

    assert not servers()
    configure(home, project, ["runs"])
    assert servers() == {"runs"}
    configure(home, project, ["nav", "runs"])
    assert servers() == {"nav", "runs"}
    for name, server in tomllib.loads((project / ".codex/config.toml").read_text())[
        "mcp_servers"
    ].items():
        result = subprocess.run(
            [server["command"], *server["args"]],
            cwd=server["cwd"],
            env={**os.environ, **server.get("env", {})},
            check=True,
            timeout=20,
            input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n',
            text=True,
            capture_output=True,
        )
        tools = {t["name"] for t in json.loads(result.stdout)["result"]["tools"]}
        assert ("code_outline" if name == "nav" else "runs_overview") in tools, tools
        print(name, len(tools))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(
            Path(tmp).resolve() / "home",
            Path(tmp).resolve() / "project",
            Path(sys.argv[1]).resolve(),
        )
