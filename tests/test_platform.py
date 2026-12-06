"""Platform-specific sandbox detection and policy. These run on any OS by faking sys.platform."""

from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from claude_sdk_cli import agent as module
from claude_sdk_cli.config import Config
from claude_sdk_cli.permissions import Permissions
from claude_sdk_cli.renderer import Renderer
from claude_sdk_cli.usage import Usage
from conftest import DUMMY_KEY


def fake_run(returncode, calls):
    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=returncode)
    return run


@pytest.mark.parametrize("returncode, expected", [(0, True), (1, False)])
def test_macos_probe_uses_sandbox_exec(tmp_path, monkeypatch, returncode, expected):
    calls = []
    sandbox_exec = tmp_path / "sandbox-exec"
    sandbox_exec.write_text("")
    sandbox_exec.chmod(0o700)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(module, "SANDBOX_EXEC", str(sandbox_exec))
    monkeypatch.setattr(module.shutil, "which", lambda name: pytest.fail("bubblewrap lookup on macOS"))
    monkeypatch.setattr(module.subprocess, "run", fake_run(returncode, calls))

    assert module.sandbox_available() is expected
    assert calls and calls[0][:2] == [str(sandbox_exec), "-p"]


def test_macos_probe_without_sandbox_exec_or_on_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(module, "SANDBOX_EXEC", str(tmp_path / "missing"))
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **k: pytest.fail("probe without sandbox-exec"))
    assert module.sandbox_available() is False

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 3)

    sandbox_exec = tmp_path / "sandbox-exec"
    sandbox_exec.write_text("")
    sandbox_exec.chmod(0o700)
    monkeypatch.setattr(module, "SANDBOX_EXEC", str(sandbox_exec))
    monkeypatch.setattr(module.subprocess, "run", timeout)
    assert module.sandbox_available() is False


def test_linux_probe_still_needs_bubblewrap_and_socat(monkeypatch):
    calls = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    monkeypatch.setattr(module.subprocess, "run", fake_run(0, calls))
    assert module.sandbox_available() is False
    assert not calls

    monkeypatch.setattr(module.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert module.sandbox_available() is True
    assert calls[0][:2] == ["/usr/bin/bwrap", "--unshare-user"]


def make_agent(paths, root, config):
    return module.Agent(
        config, paths, root, DUMMY_KEY, "test", "/unused", Renderer(config),
        SimpleNamespace(), Usage(paths.data / "usage.jsonl", False),
    )


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_sandbox_filesystem_rules_per_platform(paths, tmp_path, monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(module, "sandbox_available", lambda: True)
    options = make_agent(paths, tmp_path, Config()).options(resume=False)

    assert "Bash" in options.tools
    assert options.env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"
    assert options.sandbox["allowUnsandboxedCommands"] is False
    assert options.sandbox["network"]["allowedDomains"] == []
    filesystem = options.sandbox["filesystem"]
    for name in (".ssh", ".aws", ".config/gh", ".claude"):
        assert str((Path.home() / name).resolve()) in filesystem["denyRead"]
    assert str(paths.config.resolve()) in filesystem["denyWrite"]
    assert str(tmp_path / "CLAUDE.md") in filesystem["denyWrite"]
    keychains = str((Path.home() / "Library/Keychains").resolve())
    if platform == "darwin":
        # Denying /dev under Seatbelt would also deny /dev/null to every command.
        for device_tree in ("/dev", "/proc", "/sys"):
            assert device_tree not in filesystem["denyRead"]
            assert device_tree not in filesystem["denyWrite"]
        assert keychains in filesystem["denyRead"]
    else:
        for device_tree in ("/dev", "/proc", "/sys"):
            assert device_tree in filesystem["denyRead"]
        assert keychains not in filesystem["denyRead"]


@pytest.mark.parametrize("platform, needs", [
    ("darwin", "sandbox-exec"), ("linux", "bubblewrap, socat"),
])
def test_required_sandbox_names_the_platform_mechanism(paths, tmp_path, monkeypatch, platform, needs):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(module, "sandbox_available", lambda: False)
    with pytest.raises(ValueError, match=needs):
        make_agent(paths, tmp_path, Config(sandbox="required"))


def test_auto_sandbox_without_isolation_keeps_file_tools_only(paths, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(module, "sandbox_available", lambda: False)
    options = make_agent(paths, tmp_path, Config()).options(resume=False)
    assert "Bash" not in options.tools and options.sandbox is None
    assert options.env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "0"


def test_macos_system_directories_and_keychains(paths, tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setattr(sys, "platform", "darwin")
    policy = Permissions(root, paths, "edit", None, lambda *_: None)
    for target in ("/Library/LaunchDaemons/x.plist", "/System/x", "/Applications/x",
                   "/opt/homebrew/bin/python3"):
        decision = policy.decide("Write", {"file_path": target})
        assert decision.action == "deny", target
    keychain = str(Path.home() / "Library/Keychains/login.keychain-db")
    assert policy.decide("Read", {"file_path": keychain}).action == "deny"
    assert policy.decide("Bash", {"command": f"cat {keychain}"}).action == "deny"

    monkeypatch.setattr(sys, "platform", "linux")
    policy = Permissions(root, paths, "edit", None, lambda *_: None)
    assert policy.decide("Write", {"file_path": "/Library/LaunchDaemons/x.plist"}).action == "ask"
    assert policy.decide("Read", {"file_path": keychain}).action == "ask"
