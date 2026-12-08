import sys

import pytest

from claude_sdk_cli.config import Paths

# These drive a POSIX terminal, run install.sh, or fake Linux and macOS sandboxes.
# tests/test_windows.py covers the native Windows behavior instead.
collect_ignore = (["test_terminal_pty.py", "test_install_path.py", "test_platform.py"]
                  if sys.platform == "win32" else [])
# Windows has no POSIX file modes, owners or Bash sandbox temp directory.
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes, owners or sandbox")


def private_mode(path, mode):
    """Whether path has this POSIX mode; Windows keeps access in ACLs instead."""
    import stat

    return sys.platform == "win32" or stat.S_IMODE(path.stat().st_mode) == mode

DUMMY_KEY = "sk-ant-api03-offline-test-secret"


@pytest.fixture
def paths(tmp_path):
    result = Paths(tmp_path / "config", tmp_path / "data", tmp_path / "state")
    result.prepare()
    return result
