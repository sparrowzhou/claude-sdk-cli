import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from claude_sdk_cli.commands import dispatch
from claude_sdk_cli.config import load_config
from claude_sdk_cli.permissions import Permissions
from conftest import private_mode


def client(paths, root):
    return SimpleNamespace(paths=paths, config=load_config(paths), root=root, key="fake-api-key",
                           terminal=SimpleNamespace(edit_text=AsyncMock()), render=SimpleNamespace(line=print),
                           client=None, plugin=None, subprocess_isolated=False,
                           external_tools_available=False, mcp={})


def run(agent, command):
    asyncio.run(dispatch(command, agent, agent.terminal))


def test_skill_lifecycle(paths, tmp_path):
    agent = client(paths, tmp_path)
    agent.terminal.edit_text.return_value = "Review the tests."
    run(agent, "/skills edit review")
    skill = tmp_path / ".claude/skills/review/SKILL.md"
    assert skill.read_text() == "Review the tests."
    run(agent, "/skills enable review")
    fresh = load_config(paths)
    assert fresh.load_project_settings and fresh.project_skills[str(tmp_path)] == ["review"]
    run(agent, "/skills disable review")
    assert not load_config(paths).project_skills[str(tmp_path)] and skill.exists()
    agent.terminal.edit_text.return_value = None
    run(agent, "/skills edit review")
    assert skill.read_text() == "Review the tests."
    with pytest.raises(ValueError):
        run(agent, "/skills edit ../escape")
    (skill.parent.parent / "linked").symlink_to(skill.parent)
    with pytest.raises(OSError):
        run(agent, "/skills edit linked")


def test_mcp_lifecycle_preserves_config_and_working_values(paths, tmp_path):
    agent = client(paths, tmp_path)
    path = paths.config / "config.toml"
    with path.open("a") as stream:
        stream.write('\n# Preserve this comment\n[extra]\nother = 4\n')
    agent.config.model = "haiku"
    agent.terminal.edit_text.return_value = 'trusted = true\ntype = "http"\nurl = "https://example.invalid/mcp"'
    run(agent, "/mcp edit docs")
    assert "docs" in agent.mcp and agent.config.model == "haiku"
    assert load_config(paths).mcp["docs"]["trusted"]
    assert "Preserve this comment" in path.read_text() and private_mode(path, 0o600)
    run(agent, "/mcp disable docs")
    assert not agent.mcp and not load_config(paths).mcp["docs"]["trusted"]
    run(agent, "/mcp enable docs")
    agent.terminal.edit_text.return_value = 'type = "stdio"\ncommand = "relative"'
    with pytest.raises(ValueError):
        run(agent, "/mcp edit docs")
    assert load_config(paths).mcp["docs"]["type"] == "http"
    run(agent, "/mcp remove docs")
    assert not load_config(paths).mcp


def test_full_policy(paths, tmp_path):
    policy = Permissions(tmp_path, paths, "full", None, lambda *_: None)
    policy.skills = {"project-skills:review"}
    policy.servers = {"docs"}
    assert policy.decide("Write", {"file_path":"src.py"}).action == "allow"
    assert policy.decide("Bash", {"command":"pytest"}).action == "ask"
    policy.sandboxed_bash = True
    assert policy.decide("Bash", {"command":"pytest"}).action == "allow"
    assert policy.decide("Bash", {"command":"sudo ls"}).action == "deny"
    assert policy.decide("Read", {"file_path":".env"}).action == "deny"
    assert policy.decide("mcp__docs__search", {}).action == "allow"
    assert policy.decide("mcp__unknown__search", {}).action == "ask"
    assert policy.decide("Skill", {"skill":"project-skills:review"}).action == "allow"
    policy.subprocess_isolated = False
    assert policy.decide("mcp__docs__search", {}).action == "deny"
    assert policy.decide("Bash", {"command":"pytest"}).action == "deny"

def test_skill_remove_confirms_and_preserves_sibling_files(paths, tmp_path):
    agent = client(paths, tmp_path)
    agent.terminal.edit_text.return_value = "Original text"
    run(agent, "/skills edit review")
    run(agent, "/skills enable review")
    skill = tmp_path / ".claude/skills/review/SKILL.md"
    sibling = skill.with_name("notes.md")
    sibling.write_text("keep")
    agent.terminal.approve = AsyncMock(return_value="n")
    run(agent, "/skills remove review")
    assert skill.exists() and "review" in load_config(paths).project_skills[str(tmp_path)]

    async def concurrent_edit(*args):
        skill.write_text("New text")
        return "y"

    agent.terminal.approve.side_effect = concurrent_edit
    with pytest.raises(ValueError, match="changed"):
        run(agent, "/skills remove review")
    assert skill.read_text() == "New text"
    agent.terminal.approve = AsyncMock(return_value="y")
    run(agent, "/skills remove review")
    assert not skill.exists() and sibling.read_text() == "keep"
    assert not load_config(paths).project_skills[str(tmp_path)]
    assert not agent.config.project_skills[str(tmp_path)]
    skill.symlink_to(sibling)
    with pytest.raises(OSError):
        run(agent, "/skills remove review")
    assert sibling.read_text() == "keep"
