"""Build a portable Codex marketplace from the tracked Claude plugin files."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "agentic-software-development"
MARKET = "asd-local"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def build(out):
    manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
    assert manifest["name"] == NAME
    plugin = out / "plugins" / NAME
    source = plugin / "source"
    source.mkdir(parents=True)
    files = subprocess.check_output(
        [
            "git",
            "ls-files",
            "-z",
            "--",
            "commands",
            "primary-agents",
            "skills",
            "sub-agents",
            "references",
            "scripts",
            "shared",
            "config",
            "workflows",
            "README.md",
            ".claude-plugin",
            ".mcp.json",
            "hooks",
            "visual-review",
        ],
        cwd=ROOT,
    )
    for path in files.decode().split("\0"):
        if path:
            target = source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, target)
            target.chmod(0o755 if (ROOT / path).stat().st_mode & 0o111 else 0o644)
    for agent in manifest["agents"]:
        assert (source / agent).is_file(), agent
    cards = {}
    for folder in manifest["commands"] + manifest["skills"]:
        assert (source / folder).is_dir(), folder
        if folder in manifest["commands"]:
            cards.update({p.stem: p for p in (source / folder).glob("*.md")})
        else:
            cards.update(
                {p.parent.name: p for p in (source / folder).glob("*/SKILL.md")}
            )
    assert {"plan", "work-on", "standards"} <= cards.keys()
    for name, card in cards.items():
        dest = plugin / "skills" / name / "SKILL.md"
        dest.parent.mkdir(parents=True)
        header = card.read_text().split("---\n", 2)[1]
        desc = header.split("description:", 1)[1].split("\nargument-hint:", 1)[0]
        desc = " ".join(desc.strip(" >-|\n").split())[:850]
        assert desc, card
        dest.write_text(f"""---
name: {name}
description: {json.dumps(desc)}
---

Read and follow `../../source/{card.relative_to(source)}` relative to this SKILL.md.
Resolve links from that original file. Treat the absolute path of `../../source`
as CLAUDE_PLUGIN_ROOT and the user's request as $ARGUMENTS. Use the matching
nav and runs MCP tools by operation name. Read agent cards from the source
sub-agents directory. Report missing Claude hooks, models or workflows before
proceeding past a gate that requires them.
""")
    mcp = json.loads((source / ".mcp.json").read_text())["mcpServers"]
    assert set(mcp) == {"nav", "runs"}, "Review new MCP servers before publishing"
    for server in mcp.values():
        server.pop("alwaysLoad", None)
        assert set(server) == {"command", "args"} and server["command"] == "bun"
        (script,) = server["args"]
        assert script.startswith("${CLAUDE_PLUGIN_ROOT}/")
        path = script.split("/", 1)[1]
        assert (source / path).is_file(), path
        server["args"] = ["${PLUGIN_ROOT}/source/" + path]
    write(out / "servers.json", mcp)
    write(
        plugin / ".codex-plugin/plugin.json",
        {
            **{k: manifest[k] for k in ("name", "description", "author")},
            "skills": "./skills/",
        },
    )
    write(
        out / ".agents/plugins/marketplace.json",
        {
            "name": MARKET,
            "interface": {"displayName": "ASD"},
            "plugins": [
                {
                    "name": NAME,
                    "source": {"source": "local", "path": f"./plugins/{NAME}"},
                    "policy": {
                        "installation": "AVAILABLE",
                        "authentication": "ON_INSTALL",
                    },
                    "category": "Developer Tools",
                }
            ],
        },
    )
    (out / "REVISION").write_bytes(
        subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT)
    )
    print(f"Built {len(cards)} skills and {len(mcp)} servers")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
