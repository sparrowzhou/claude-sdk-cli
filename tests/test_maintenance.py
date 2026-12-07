from types import SimpleNamespace

import pytest

from claude_sdk_cli import cli, maintenance
from claude_sdk_cli.config import Paths


@pytest.fixture
def xdg(tmp_path):
    result = Paths(tmp_path / "config/claude-sdk", tmp_path / "data/claude-sdk", tmp_path / "state/claude-sdk")
    result.prepare()
    (result.key).write_text("placeholder")
    return result


@pytest.fixture
def calls(monkeypatch):
    recorded = []

    def run(command, **kwargs):
        recorded.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(maintenance.subprocess, "run", run)
    # The POSIX flow by default, on every OS; the Windows tests below switch it on.
    monkeypatch.setattr(maintenance, "windows", lambda: False)
    monkeypatch.setattr(maintenance, "start_after_exit",
                        lambda arguments: recorded.append(["powershell.exe", *arguments]))
    monkeypatch.setattr(maintenance, "find_uv", lambda: "/opt/uv")
    monkeypatch.setattr(maintenance, "tool_environment", lambda uv: maintenance.Path("/tools/claude-sdk-cli"))
    monkeypatch.setattr(maintenance, "runs_from_tool_install", lambda uv: True)
    monkeypatch.setattr(maintenance, "interactive", lambda: True)
    return recorded


def answers(monkeypatch, *replies):
    queue = list(replies)
    monkeypatch.setattr("builtins.input", lambda prompt: queue.pop(0))
    return queue


@pytest.mark.parametrize("ref", ["main", "v0.3.3", "feature/x", "e3c74c7"])
def test_valid_refs(ref):
    assert maintenance.valid_ref(ref)


@pytest.mark.parametrize("ref", ["", "-x", "a..b", "a b", "a;b", "$(id)", None])
def test_invalid_refs(ref):
    assert not maintenance.valid_ref(ref)


def fake_download(destination):
    destination.write_text("#!/bin/sh\n")


def test_update_runs_installer_for_ref(monkeypatch, calls):
    monkeypatch.setattr(maintenance, "download_installer", fake_download)
    assert maintenance.update("v0.3.3") == 0
    assert calls[0][0] == "sh" and calls[0][1].endswith("install.sh")
    assert calls[0][2:] == ["--ref", "v0.3.3"]


def test_update_defaults_to_main(monkeypatch, calls):
    monkeypatch.setattr(maintenance, "download_installer", fake_download)
    assert maintenance.update(None) == 0
    assert calls[0][2:] == ["--ref", "main"]


def test_update_rejects_bad_ref(calls):
    assert maintenance.update("--skip-system") == 2
    assert not calls


def test_update_refuses_other_installs(monkeypatch, calls):
    monkeypatch.setattr(maintenance, "runs_from_tool_install", lambda uv: False)
    assert maintenance.update("main") == 2
    assert not calls


def test_update_reports_download_failure(monkeypatch, calls):
    def fail(destination):
        raise OSError("offline")
    monkeypatch.setattr(maintenance, "download_installer", fail)
    assert maintenance.update("main") == 2
    assert not calls


def test_update_passes_installer_failure(monkeypatch, calls):
    monkeypatch.setattr(maintenance, "download_installer", fake_download)
    monkeypatch.setattr(maintenance.subprocess, "run", lambda command, **kwargs: SimpleNamespace(returncode=1))
    assert maintenance.update("main") == 1


def test_uninstall_keeps_data_when_declined(monkeypatch, calls, xdg):
    queue = answers(monkeypatch, "y", "n")
    assert maintenance.uninstall(xdg) == 0
    assert calls == [["/opt/uv", "tool", "uninstall", "claude-sdk-cli"]]
    assert xdg.key.exists() and xdg.data.exists() and xdg.state.exists()
    assert not queue


def test_uninstall_deletes_data_when_confirmed(monkeypatch, calls, xdg):
    answers(monkeypatch, "y", "yes")
    assert maintenance.uninstall(xdg) == 0
    assert not xdg.config.exists() and not xdg.data.exists() and not xdg.state.exists()
    assert xdg.config.parent.exists()


def test_uninstall_cancelled(monkeypatch, calls, xdg):
    answers(monkeypatch, "n")
    assert maintenance.uninstall(xdg) == 1
    assert not calls and xdg.key.exists()


def test_purge_asks_once(monkeypatch, calls, xdg):
    queue = answers(monkeypatch, "y")
    assert maintenance.uninstall(xdg, purge=True) == 0
    assert not queue and not xdg.config.exists()


def test_yes_keeps_data_without_purge(calls, xdg):
    assert maintenance.uninstall(xdg, assume_yes=True) == 0
    assert calls and xdg.key.exists()


def test_yes_with_purge_deletes_data(calls, xdg):
    assert maintenance.uninstall(xdg, purge=True, assume_yes=True) == 0
    assert not xdg.data.exists()


def test_uninstall_needs_terminal_or_yes(monkeypatch, calls, xdg):
    monkeypatch.setattr(maintenance, "interactive", lambda: False)
    assert maintenance.uninstall(xdg) == 2
    assert not calls and xdg.key.exists()


def test_uninstall_keeps_data_if_uv_fails(monkeypatch, calls, xdg):
    monkeypatch.setattr(maintenance.subprocess, "run", lambda command, **kwargs: SimpleNamespace(returncode=1))
    assert maintenance.uninstall(xdg, purge=True, assume_yes=True) == 1
    assert xdg.key.exists()


def test_uninstall_refuses_other_installs(monkeypatch, calls, xdg):
    monkeypatch.setattr(maintenance, "runs_from_tool_install", lambda uv: False)
    assert maintenance.uninstall(xdg, purge=True, assume_yes=True) == 2
    assert not calls and xdg.key.exists()


def test_symlinked_data_directory_is_unlinked_not_followed(calls, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep").write_text("x")
    link = tmp_path / "data/claude-sdk"
    link.parent.mkdir()
    link.symlink_to(target)
    paths = Paths(tmp_path / "config/claude-sdk", link, tmp_path / "state/claude-sdk")
    assert maintenance.uninstall(paths, purge=True, assume_yes=True) == 0
    assert not link.is_symlink() and (target / "keep").exists()


def test_remove_directory_only_removes_client_directories(tmp_path):
    other = tmp_path / "config"
    other.mkdir()
    with pytest.raises(ValueError):
        maintenance.remove_directory(other)
    assert other.exists()


@pytest.mark.parametrize("argv", [["--ref", "main"], ["--purge"], ["--yes"], ["--update", "--uninstall"],
                                  ["--doctor", "--update"], ["--update", "--purge"]])
def test_option_combinations_rejected(argv):
    with pytest.raises(SystemExit):
        cli.arguments(argv)


def test_update_and_uninstall_dispatch(monkeypatch):
    seen = []
    monkeypatch.setattr(maintenance, "update", lambda ref: seen.append(("update", ref)) or 0)
    monkeypatch.setattr(maintenance, "uninstall",
                        lambda paths, purge, assume_yes: seen.append(("uninstall", purge, assume_yes)) or 0)
    assert cli.main(["--update", "--ref", "v0.3.3"]) == 0
    assert cli.main(["--uninstall", "--purge", "--yes"]) == 0
    assert seen == [("update", "v0.3.3"), ("uninstall", True, True)]


def test_windows_update_runs_the_powershell_installer_after_exit(monkeypatch, calls):
    monkeypatch.setattr(maintenance, "windows", lambda: True)
    monkeypatch.setattr(maintenance, "running_processes", lambda: [111, 222])
    monkeypatch.setattr(maintenance, "download_installer",
                        lambda destination: destination.write_bytes(maintenance.WINDOWS_INSTALLER_HEADER))
    assert maintenance.update("v0.3.3") == 0
    [command] = calls
    script = maintenance.Path(command[command.index("-File") + 1])
    try:
        assert command[0] == "powershell.exe" and script.name == "install.ps1" and script.exists()
        assert command[command.index("--ref") + 1] == "v0.3.3"
        assert command.count("--wait-pid") == 2 and "111" in command and "222" in command
        assert "--pause" in command and "--remove-self" in command
    finally:
        maintenance.shutil.rmtree(script.parent)


def test_windows_uninstall_deletes_data_and_removes_the_client_after_exit(monkeypatch, calls, xdg):
    monkeypatch.setattr(maintenance, "windows", lambda: True)
    monkeypatch.setattr(maintenance, "running_processes", lambda: [111, 222])
    monkeypatch.setattr(maintenance, "find_uv", lambda: r"C:\Users\o'neil\.local\bin\uv.exe")
    assert maintenance.uninstall(xdg, purge=True, assume_yes=True) == 0
    [command] = calls
    assert command[:2] == ["powershell.exe", "-Command"]
    script = command[2]
    assert "Wait-Process -Id 111,222" in script
    assert r"& 'C:\Users\o''neil\.local\bin\uv.exe' tool uninstall claude-sdk-cli" in script
    assert not xdg.config.exists() and not xdg.data.exists()


def test_windows_command_on_path_accepts_the_exe_launcher(monkeypatch, tmp_path):
    monkeypatch.setattr(maintenance, "windows", lambda: True)
    launcher = tmp_path / "claude-sdk-cli.exe"
    message = maintenance.command_on_path(str(launcher), search=str(tmp_path / "empty"))
    assert str(tmp_path) in message and "not found" in message
