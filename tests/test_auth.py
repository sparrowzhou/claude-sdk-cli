import os
import stat

import pytest

from claude_sdk_cli.auth import AuthError, engine_env, get_key, isolated_process, read_key
from claude_sdk_cli.config import private_open
from conftest import DUMMY_KEY, posix_only, private_mode


def test_no_fallback_to_original_credentials(paths, monkeypatch):
    monkeypatch.delenv("CLAUDE_SDK_API_KEY", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "legacy")
    monkeypatch.setenv("ANTHROPIC_API_KEY", DUMMY_KEY)
    assert read_key(paths, os.environ) == (None, "not configured")
    with pytest.raises(AuthError, match="API key missing"):
        get_key(paths)


@posix_only
def test_priority_and_secret_file_permissions(paths):
    with private_open(paths.key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, "w") as output:
        output.write(DUMMY_KEY + "\n")
    assert stat.S_IMODE(paths.key.stat().st_mode) == 0o600
    assert read_key(paths, {})[0] == DUMMY_KEY
    assert read_key(paths, {"CLAUDE_SDK_API_KEY": DUMMY_KEY + "2"})[0] == DUMMY_KEY + "2"
    with pytest.raises(AuthError):
        read_key(paths, {"CLAUDE_SDK_API_KEY": ""})
    paths.key.chmod(0o644)
    with pytest.raises(ValueError):
        read_key(paths, {})


def test_isolation_restores_environment_and_does_not_write_original(paths, monkeypatch, tmp_path):
    original = tmp_path / "original"
    original.mkdir()
    original_file = original / ".credentials.json"
    original_file.write_text("original contents")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(original))
    credentials = {
        "CLAUDE_CODE_OAUTH_TOKEN": "bad",
        "ANTHROPIC_AUTH_TOKEN": "bad",
        "ANTHROPIC_BASE_URL": "https://example.invalid",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "AWS_SECRET_ACCESS_KEY": "bad",
        "HTTPS_PROXY": "https://example.invalid",
        "ANTHROPIC_CUSTOM_HEADERS": "bad",
        "CLAUDE_SDK_API_KEY": DUMMY_KEY,
    }
    for name, value in credentials.items():
        monkeypatch.setenv(name, value)
    with isolated_process(paths.engine):
        assert not credentials.keys() & os.environ.keys()
        child = dict(os.environ) | engine_env(paths, DUMMY_KEY, scrub_subprocess_env=True)
        assert child["ANTHROPIC_BASE_URL"] == "https://api.anthropic.com"
        assert child["ANTHROPIC_API_KEY"] == DUMMY_KEY
        assert child["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"
        assert child["CLAUDE_CONFIG_DIR"] == str(paths.engine)
    assert os.environ["CLAUDE_CONFIG_DIR"] == str(original)
    assert original_file.read_text() == "original contents"


def test_visible_input_and_private_save(paths, monkeypatch):
    import builtins
    import sys
    from claude_sdk_cli import auth

    monkeypatch.delenv(auth.KEY_VAR, raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    opaque_key = "example-opaque-console-key"
    answers = iter([f" {opaque_key} ", "y"])
    prompts = []

    def input_value(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(builtins, "input", input_value)
    assert get_key(paths) == (opaque_key, "saved file")
    assert prompts[0] == "Anthropic API key: "
    assert private_mode(paths.key, 0o600)
    assert read_key(paths, {})[0] == opaque_key


@pytest.mark.parametrize("raw", ["", "foo bar", "ANTHROPIC_API_KEY=example", "foo\nbar"])
def test_local_input_errors_are_distinct_from_api_authentication(raw):
    from claude_sdk_cli.auth import validate_key

    with pytest.raises(AuthError, match="Enter the complete API key|Paste the API key on one line"):
        validate_key(raw)


def test_local_save_failure_has_details(paths, monkeypatch):
    import builtins
    import errno
    import sys

    monkeypatch.delenv("CLAUDE_SDK_API_KEY", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    answers = iter(["\x1b[200~" + DUMMY_KEY + "\x1b[201~", "y"])
    monkeypatch.setattr(builtins, "input", lambda _: next(answers))

    def filesystem_error(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "link", filesystem_error)
    with pytest.raises(AuthError, match="Could not save the API key.*No space left on device") as failure:
        get_key(paths)
    assert DUMMY_KEY not in str(failure.value)
    assert not paths.key.exists()
