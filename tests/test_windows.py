"""Native Windows support.

The pure checks run on every OS. The tests marked windows_only exercise the real
Windows path handling and only run there, in the Windows CI job.
"""
import os
from pathlib import Path, PureWindowsPath
import sys

import pytest

from claude_sdk_cli import compat
from claude_sdk_cli.permissions import (
    WINDOWS_PRIVILEGED, Permissions, windows_path_problem, windows_rule_path,
    windows_shell_words,
)

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="needs native Windows paths")


@pytest.mark.parametrize("raw", [
    r"\\server\share\file.txt", "//server/share/file.txt", r"\\?\C:\Users\me\.ssh\id_rsa",
    r"\\.\PhysicalDrive0", r"\??\C:\secret", "C:secret.txt", "D:..\\x",
    "notes.txt:hidden", r"C:\proj\CLAUDE.md:stream", r"C:\proj\CLAUDE.md.", "CLAUDE.md ",
    r"src\.claude.\x", "NUL", "nul.txt", r"src\COM1.log", "lpt\u00b9", "CONIN$", "a<b", "a|b",
    "what?.txt", "star*.py", "tab\there",
])
def test_windows_path_problem_refuses_ambiguous_paths(raw):
    assert windows_path_problem(raw)


@pytest.mark.parametrize("raw", [
    r"C:\Users\me\project\main.py", "C:/Users/me/project/main.py", r"src\app.py", "src/app.py",
    "..\\other\\file.txt", "./CLAUDE.md", "README", ".env.example", "con-notes.md", "nullable.py",
    "com10.txt", "~\\notes.md", "代码.py",
])
def test_windows_path_problem_accepts_ordinary_paths(raw):
    assert windows_path_problem(raw) is None


def test_windows_rule_path_matches_claude_code_form():
    assert windows_rule_path(PureWindowsPath(r"C:\Users\alice\.ssh")) == "/c/Users/alice/.ssh"
    assert windows_rule_path(PureWindowsPath(r"d:\data")) == "/d/data"
    assert windows_rule_path(PureWindowsPath(r"\\server\share\x")) is None


@pytest.mark.parametrize("command", [
    "runas /user:Administrator cmd", "takeown /f C:\\x", "icacls C:\\x /grant Everyone:F",
    "reg add HKLM\\Software\\X /v Y /d 1", "REG.EXE DELETE HKCU\\X", "net user bob pw /add",
    "net localgroup administrators bob /add", "Set-ExecutionPolicy Unrestricted",
    "Start-Process cmd -Verb RunAs", "Remove-Item -Recurse -Force build",
    "rmdir /s /q build", "rd /S build", "del /s *.tmp", "ri build -r",
    "powershell -enc SQBFAFgA", "pwsh.exe -NoProfile -EncodedCommand SQBFAFgA",
    "format D:", "bcdedit /set testsigning on", "Add-MpPreference -ExclusionPath C:\\",
    "diskpart", "vssadmin delete shadows /all",
])
def test_windows_privileged_commands(command):
    assert WINDOWS_PRIVILEGED.search(command)


@pytest.mark.parametrize("command", [
    "reg query HKCU\\Software", "Remove-Item build\\out.txt", "git log --format=%H",
    "python format.py", "dir /s src", "Get-ChildItem -Recurse src", "net view",
    "pwsh -NoProfile -Command Get-Date", "echo encode", "npm run format",
])
def test_windows_ordinary_commands_are_not_privileged(command):
    assert not WINDOWS_PRIVILEGED.search(command)


def test_windows_shell_words_expands_profile_variables(monkeypatch):
    monkeypatch.setenv("USERPROFILE", r"C:\Users\alice")
    monkeypatch.setenv("APPDATA", r"C:\Users\alice\AppData\Roaming")
    expanded = windows_shell_words(
        r"type %USERPROFILE%\.ssh\id_rsa; gc $env:APPDATA\gcloud\x; cat ${env:userprofile}/.aws/c"
        " ; cat /c/Users/alice/.netrc")
    assert r"C:/Users/alice\.ssh\id_rsa" in expanded
    assert r"C:/Users/alice/AppData/Roaming\gcloud\x" in expanded
    assert "C:/Users/alice/.aws/c" in expanded
    assert "C:/Users/alice/.netrc" in expanded
    # Switches such as /s are not drives.
    assert windows_shell_words("dir /s src") == "dir /s src"


def unsandboxed(root, paths, mode="full"):
    policy = Permissions(root, paths, mode, None, lambda *_: None,
                         subprocess_isolated=False, unsandboxed=True)
    policy.sandboxed_bash = False
    policy.skills = {"review"}
    policy.servers = {"local"}
    return policy


def test_unsandboxed_tools_always_ask_even_in_full_mode(paths, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    policy = unsandboxed(root, paths)
    decision = policy.decide("Bash", {"command": "git status"})
    assert decision.action == "ask" and decision.scope is None
    assert "no sandbox" in decision.reason
    # An "always allow" granted earlier does not carry over without a sandbox.
    policy.approved.add(("bash", "git", "status"))
    assert policy.decide("Bash", {"command": "git status"}).action == "ask"
    assert policy.decide("Skill", {"skill": "review"}).action == "ask"
    assert policy.decide("mcp__local__search", {}).action == "ask"
    # File tools are unchanged.
    assert policy.decide("Edit", {"file_path": "main.py"}).action == "allow"
    assert policy.decide("Read", {"file_path": "main.py"}).action == "allow"


def test_unsandboxed_read_mode_still_denies_commands(paths, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    policy = unsandboxed(root, paths, mode="read")
    assert policy.decide("Bash", {"command": "git status"}).action == "deny"
    assert policy.decide("mcp__local__search", {}).action == "deny"


def test_lock_excludes_a_second_holder(tmp_path):
    path = tmp_path / "guard.lock"
    with open(path, "a+b") as first, open(path, "a+b") as second:
        compat.lock(first)
        with pytest.raises(BlockingIOError):
            compat.lock(second, blocking=False)


@windows_only
def test_windows_protected_paths_ignore_case_and_separators(paths, tmp_path, monkeypatch):
    home = Path.home()
    root = tmp_path / "project"
    root.mkdir()
    policy = Permissions(root, paths, "full", None, lambda *_: None,
                         subprocess_isolated=False, unsandboxed=True)
    appdata = Path(os.environ["APPDATA"])
    for raw in (
        str(home / ".ssh" / "id_rsa"), str(home / ".SSH" / "config"),
        str(home / ".ssh").upper() + "\\known_hosts", str(home).replace("\\", "/") + "/.aws/credentials",
        str(appdata / "Microsoft" / "Credentials" / "x"), str(appdata / "gcloud" / "x"),
        str(home / ".claude" / "settings.json"), str(home / ".Claude" / "x"),
        str(root / ".ENV"), str(root / "Secrets" / ".Kube" / "config"),
    ):
        assert policy.decide("Read", {"file_path": raw}).action == "deny", raw
    for raw in (r"\\localhost\c$\Windows\win.ini", str(root / "notes.txt:hidden"),
                str(root / "CLAUDE.md."), str(root / "nul")):
        assert policy.decide("Write", {"file_path": raw}).action == "deny", raw
    assert policy.decide("Write", {"file_path": str(Path(os.environ["SYSTEMROOT"]) / "x.txt")}).action == "deny"
    assert policy.decide("Edit", {"file_path": str(root / "Claude.MD")}).action == "ask"
    assert policy.decide("Edit", {"file_path": str(root / ".CLAUDE" / "settings.json")}).action == "ask"
    assert policy.decide("Glob", {"pattern": "C:/Users/**"}).action == "deny"
    assert policy.decide("Glob", {"pattern": "**/.SSH/*"}).action == "deny"
    for rule in policy.rules():
        assert ":" not in rule and "\\" not in rule, rule


@windows_only
def test_windows_shell_commands_cannot_reach_protected_paths(paths, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    policy = Permissions(root, paths, "full", None, lambda *_: None,
                         subprocess_isolated=False, unsandboxed=True)
    home = Path.home()
    for name, command in (
        ("PowerShell", r"Get-Content $env:USERPROFILE\.ssh\id_rsa"),
        ("PowerShell", r"Get-Content ~\.aws\credentials"),
        ("PowerShell", f"Get-Content '{home}\\.SSH\\config'"),
        ("PowerShell", "Remove-Item -Recurse build"),
        ("Bash", r"type %USERPROFILE%\.ssh\id_rsa"),
        ("Bash", "cat " + "/" + str(home)[0].lower() + str(home)[2:].replace("\\", "/") + "/.ssh/id_rsa"),
        ("Bash", "cat ~/.claude/settings.json"),
        ("PowerShell", "echo $env:ANTHROPIC_API_KEY"),
    ):
        assert policy.decide(name, {"command": command}).action == "deny", command
    for name, command in (
        ("PowerShell", "Get-ChildItem -Recurse src"), ("PowerShell", "git status"),
        ("Bash", "dir /s src"), ("Bash", "echo hi > nul"), ("Bash", "ls -la 2>/dev/null"),
        ("PowerShell", "python -m pytest -q"), ("Bash", "curl -s https://example.com"),
    ):
        decision = policy.decide(name, {"command": command})
        assert decision.action == "ask" and decision.scope is None, command


@windows_only
def test_native_windows_offers_shells_mcp_and_skills_behind_approval(paths, tmp_path):
    from types import SimpleNamespace

    from claude_sdk_cli import agent as module
    from claude_sdk_cli.config import Config
    from claude_sdk_cli.renderer import Renderer
    from claude_sdk_cli.usage import Usage
    from conftest import DUMMY_KEY

    config = Config(
        mcp={"offline": {"trusted": True, "command": sys.executable}},
        project_skills={str(tmp_path): ["example"]},
    )
    agent = module.Agent(
        config, paths, tmp_path, DUMMY_KEY, "test", "/unused", Renderer(config),
        SimpleNamespace(), Usage(paths.data / "usage.jsonl", False),
    )
    agent.plugin = SimpleNamespace(name="/unused-plugin")

    options = agent.options(resume=False)

    assert options.env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"
    assert {"Bash", "PowerShell", "Skill"} <= set(options.tools)
    assert not options.sandbox
    assert "offline" in options.mcp_servers and options.plugins
    for name in ("Bash", "PowerShell"):
        assert agent.permission.decide(name, {"command": "git status"}).action == "ask"
