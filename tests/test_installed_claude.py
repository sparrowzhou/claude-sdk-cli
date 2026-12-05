"""Opt-in real-engine smoke checks. Run inside bwrap --unshare-net (see README)."""

import asyncio
import os
import sys
from types import SimpleNamespace

import pytest

from claude_sdk_cli.agent import Agent
from claude_sdk_cli.auth import bundled_engine, isolated_process
from claude_sdk_cli.config import load_config
from claude_sdk_cli.renderer import Renderer
from claude_sdk_cli.usage import Usage


pytestmark = pytest.mark.skipif(
    os.environ.get("SDK_CLI_OFFLINE_ENGINES") != "1",
    reason="requires bundled Claude engine and isolated network namespace",
)


def test_installed_engine_discovers_skill_and_starts_mcp(paths, tmp_path):
    project = tmp_path / "project"
    skill = project / ".claude/skills/offline-check/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Review the unit tests.")
    fixture = project / "fixture.py"
    fixture.write_text("""import os
from pathlib import Path
from mcp.server.mcpserver import MCPServer
assert not os.getenv("ANTHROPIC_API_KEY")
Path(__file__).with_suffix(".started").touch()
server=MCPServer("offline")
@server.tool()
def hello()->str: return "offline OK"
server.run()
""")
    config = load_config(paths)
    config.load_project_settings = True
    config.project_skills = {str(project): ["offline-check"]}
    config.mcp = {
        "fixture": {
            "trusted": True,
            "type": "stdio",
            "command": sys.executable,
            "args": [str(fixture)],
        }
    }
    terminal = SimpleNamespace(interactive=False)
    render = Renderer(config)

    async def check():
        agent = Agent(
            config,
            paths,
            project,
            "fake-offline",
            "fixture",
            bundled_engine(),
            render,
            terminal,
            Usage(paths.data / "usage.jsonl", False),
        )
        try:
            await asyncio.wait_for(agent.connect(), 65)
            info = await agent.client.get_server_info()
            assert any(
                c["name"] == "project-skills:offline-check"
                for c in info["commands"]
            )
            assert "Bash" in agent.options(False).tools
            for _ in range(30):
                rows = (await agent.client.get_mcp_status())["mcpServers"]
                if any(row.get("status") == "connected" for row in rows):
                    break
                await asyncio.sleep(0.2)
            assert any(
                t["name"] == "hello" for row in rows for t in row.get("tools", [])
            )
            assert fixture.with_suffix(".started").exists()
        finally:
            await agent.close()

    with isolated_process(paths.engine):
        asyncio.run(check())
