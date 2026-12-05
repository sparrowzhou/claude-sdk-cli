import asyncio
from pathlib import Path

from claude_agent_sdk import ToolPermissionContext

from claude_sdk_cli.permissions import Permissions


def test_path_and_tool_policy(paths, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "outside").symlink_to(tmp_path / "external")
    (root / "credentials").symlink_to(paths.key)
    policy = Permissions(root, paths, "read", None, lambda *_: None)
    assert policy.decide("Read", {"file_path": "代码.py"}).action == "allow"
    for tool, data in (
        ("Read", {"file_path": "../external"}),
        ("Read", {"file_path": "outside"}),
        ("Read", {"file_path": "credentials"}),
        ("Read", {"file_path": ".env.production"}),
        ("Glob", {"pattern": "../*"}),
        ("Grep", {"path": "../external", "pattern": "x"}),
        ("Bash", {"command": "ls"}),
        ("Edit", {"file_path": "代码.py"}),
        ("mcp__demo__send", {}),
    ):
        assert policy.decide(tool, data).action == "deny"
    policy.mode = "edit"
    assert policy.decide("Edit", {"file_path": "代码.py"}).action == "allow"
    assert policy.decide("Edit", {"file_path": "../external"}).action == "deny"
    assert policy.decide("Edit", {"file_path": ".claude/settings.json"}).action == "ask"
    assert policy.decide("Write", {"file_path": str(tmp_path / "external")}).action == "ask"
    assert policy.decide("Bash", {"command": "pytest -q"}).action == "ask"
    assert policy.decide("Bash", {"command": "sudo ls"}).action == "deny"
    assert policy.decide("Bash", {"command": "rm -rf /"}).action == "deny"
    assert policy.decide("Bash", {"command": "ls", "dangerouslyDisableSandbox": True}).action == "deny"


def test_hook_catches_autoapprovable_calls_and_approval_is_scoped(paths, tmp_path):
    approvals = iter(["a", "y", "n"])

    async def prompt(*_):
        return next(approvals)

    policy = Permissions(tmp_path, paths, "ask", prompt, lambda *_: None)

    async def run():
        context = ToolPermissionContext()
        bash = {"command": "ls"}
        hook = await policy.pre_tool({"tool_name": "Bash", "tool_input": bash}, "tool1", None)
        assert hook["hookSpecificOutput"]["permissionDecision"] == "ask"
        approved = await policy.can_use("Edit", {"file_path": "a"}, context)
        assert approved.behavior == "allow"
        assert policy.decide("Edit", {"file_path": "a"}).action == "allow"
        assert policy.decide("Edit", {"file_path": "b"}).action == "ask"
        assert (await policy.can_use("Bash", bash, context)).behavior == "allow"
        assert (await policy.can_use("Bash", bash, context)).behavior == "deny"
        policy.mode = "read"
        assert (await policy.can_use("Edit", {"file_path": "a"}, context)).behavior == "deny"

    asyncio.run(run())


def test_bash_protected_paths_are_matched_as_paths(paths, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    policy = Permissions(root, paths, "full", None, lambda *_: None)
    policy.sandboxed_bash = True
    for command in (
        "ls 2>/dev/null",
        "cmd &>/dev/null && ls",
        "echo done >/dev/stderr",
        "cat src/processor.py",
        "python src/system_check.py",
        "grep -r devices docs/",
    ):
        assert policy.decide("Bash", {"command": command}).action == "allow", command
    for command in (
        "cat /proc/self/environ",
        "cat /proc/self/environ;echo",
        "echo `cat /sys/kernel/x`",
        "x=$(cat /dev/sda)",
        'cat "/pr""oc/self/environ"',
        "grep --file=/proc/self/environ a",
        "cat /dev/../proc/self/environ",
        "cat ~/.ssh/id_ed25519",
        "cat $HOME/.aws/credentials",
        "cat ${HOME}/.config/gh/hosts.yml",
        "cat ~/.docker/config.json ~/.netrc",
        f"ls {paths.config}",
    ):
        assert policy.decide("Bash", {"command": command}).action == "deny", command


def test_credentials_and_project_prompt_are_protected(paths, tmp_path):
    policy = Permissions(tmp_path, paths, "full", None, lambda *_: None)
    policy.sandboxed_bash = True
    for name in (".ssh", ".aws", ".config/gh", ".docker", ".netrc", ".git-credentials"):
        assert (Path.home() / name).resolve() in policy.protected
    assert policy.decide("Read", {"file_path": str(Path.home() / ".docker/config.json")}).action == "deny"
    assert policy.decide("Edit", {"file_path": "CLAUDE.md"}).action == "ask"
    assert policy.decide("Write", {"file_path": "docs/CLAUDE.md"}).action == "ask"
    assert policy.decide("Write", {"file_path": "README.md"}).action == "allow"
    assert policy.decide("Bash", {"command": "echo hi >> CLAUDE.md"}).action == "ask"
    assert policy.decide("Bash", {"command": "echo hi >> README.md"}).action == "allow"
