import pytest

from claude_sdk_cli.config import Paths

DUMMY_KEY = "sk-ant-api03-offline-test-secret"


@pytest.fixture
def paths(tmp_path):
    result = Paths(tmp_path / "config", tmp_path / "data", tmp_path / "state")
    result.prepare()
    return result
