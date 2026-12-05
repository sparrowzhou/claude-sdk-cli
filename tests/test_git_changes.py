import asyncio
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from claude_sdk_cli.commands import dispatch


def test_git_workflow_is_local_staged_and_confirmed(tmp_path):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), *args], text=True
        ).strip()

    git("init", "-q")
    git("config", "user.name", "Offline")
    git("config", "user.email", "test@example.invalid")
    git("config", "commit.gpgsign", "false")
    git("config", "core.hooksPath", "/dev/null")
    file = tmp_path / "notes"
    file.write_text("before")
    git("add", "notes")
    git("commit", "-qm", "base")
    file.write_text("staged")
    git("add", "notes")
    file.write_text("not staged")
    lines = []
    agent = SimpleNamespace(
        root=tmp_path,
        config=SimpleNamespace(permissions="ask"),
        render=SimpleNamespace(line=lines.append),
    )
    term = SimpleNamespace(approve=AsyncMock(return_value="n"))

    def cmd(text):
        asyncio.run(dispatch(text, agent, term))

    cmd("/commit test")
    assert git("rev-list", "--count", "HEAD") == "1"
    term.approve.return_value = "y"
    cmd("/commit staged | changes")
    assert git("show", "HEAD:notes") == "staged"
    assert file.read_text() == "not staged"
    with pytest.raises(ValueError, match="clean"):
        cmd("/rollback HEAD")
    git("restore", "notes")
    cmd("/rollback HEAD")
    assert file.read_text() == "before" and git("rev-list", "--count", "HEAD") == "3"
