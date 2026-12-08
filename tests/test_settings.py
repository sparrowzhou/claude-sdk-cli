import asyncio
from dataclasses import replace
from io import StringIO
import os
from pathlib import Path
import sys
import tomllib

from prompt_toolkit.document import Document
import pytest
from rich.console import Console

from claude_sdk_cli import agent as module
from claude_sdk_cli.auth import AuthError, get_key, read_key
from claude_sdk_cli.commands import dispatch, enter_hint, parse_command
from claude_sdk_cli.config import load_config, private_open, save_setting
from claude_sdk_cli.permissions import Permissions, windows_rule_path
from claude_sdk_cli.renderer import Renderer
from claude_sdk_cli.settings import SETTINGS
from claude_sdk_cli.terminal import Commands, SafeHistory
from claude_sdk_cli.usage import Usage
from conftest import DUMMY_KEY


def make_agent(paths, root, monkeypatch, isolation=True):
    monkeypatch.setattr(module, "sandbox_available", lambda: isolation)
    config = load_config(paths)
    output = StringIO()
    render = Renderer(config, DUMMY_KEY, Console(file=output, width=1000))
    agent = module.Agent(config, paths, root, DUMMY_KEY, "saved file", "/unused", render, None,
                         Usage(paths.data / "usage.jsonl", config.persist_usage))
    return agent, output


def saved(paths):
    with open(paths.config_file, "rb") as stream:
        return tomllib.load(stream)


def test_every_status_line_is_listed_as_a_setting(paths, tmp_path, monkeypatch):
    agent, _ = make_agent(paths, tmp_path, monkeypatch)
    agent.planning = True
    keys = {setting.key for setting in SETTINGS}
    sections = {}
    for block in agent.running_config().split("\n!\n")[1:-1]:
        title, *lines = block.splitlines()
        sections[title] = [line.split()[0] for line in lines]
    for section in ("status", "model", "effort", "permissions", "budget", "prompt", "sessions", "resume", "usage"):
        for key in sections[section]:
            assert key in keys, (section, key)


def test_new_settings_have_defaults_and_are_validated(paths):
    config = load_config(paths)
    assert (config.project_dir, config.api_key_source, config.prompt_file) == ("", "auto", "")
    assert config.subprocess_isolation is True
    document = saved(paths)
    assert document["auth"]["api_key_source"] == "auto"
    assert document["agent"]["subprocess_isolation"] is True
    for text, message in (
        ('[auth]\napi_key_source = "keychain"\n', "api_key_source"),
        ('[general]\nproject_dir = "relative/dir"\n', "absolute"),
        ('[agent]\nsubprocess_isolation = "no"\n', "boolean"),
    ):
        paths.config_file.write_text(text)
        with pytest.raises(ValueError, match=message):
            load_config(paths)


def test_save_setting_keeps_comments_and_other_values(paths):
    load_config(paths)
    paths.config_file.write_text("# my notes\n[ui]\ncolor = true # keep\nmarkdown = true\n")
    save_setting(paths.config_file, "ui", "markdown", False)
    project = os.path.abspath("/srv/project")  # C:\srv\project on Windows
    save_setting(paths.config_file, "general", "project_dir", project)
    text = paths.config_file.read_text()
    assert "# my notes" in text and "# keep" in text
    assert saved(paths)["ui"] == {"color": True, "markdown": False}
    assert load_config(paths).project_dir == project


def test_custom_config_file_path(tmp_path, monkeypatch):
    from claude_sdk_cli.config import Paths
    monkeypatch.setenv("CLAUDE_SDK_CONFIG", str(tmp_path / "other.toml"))
    paths = Paths.discover()
    assert paths.config_file == tmp_path / "other.toml"
    assert Paths.discover(tmp_path / "flag.toml").config_file == tmp_path / "flag.toml"
    monkeypatch.chdir(tmp_path)
    assert Paths.discover(Path("relative.toml")).config_file == Path.cwd() / "relative.toml"


def test_command_forms(paths):
    assert parse_command("/status color off save")[:2] == ("/config", "status color off save")
    assert parse_command("/permissions sandbox off")[:2] == ("/config", "permissions sandbox off")
    assert parse_command("/permissions full save")[:2] == ("/config", "permissions policy full save")
    assert parse_command("/permissions ed")[:2] == ("/permissions", "edit")
    assert parse_command("/config show-tool off")[:2] == ("/config", "show-tool off")
    assert parse_command("/status | include color")[0] == "/status"
    assert enter_hint("/status color off save") == "Set color and save it to config.toml"
    assert enter_hint("/permissions sandbox") == "Show sandbox"
    for text, message in (
        ("/status color maybe", "on or off"),
        ("/permissions color off", "Unknown setting"),
        ("/config sdk-auth-source file", "can't be set"),
        ("/config session-id x", "can't be set"),
        ("/config max-usd -1", "positive"),
        ("/config project relative/dir", "absolute"),
        ("/config color save", "Give a value"),
    ):
        with pytest.raises(ValueError, match=message):
            parse_command(text)


def test_completion_offers_settings_values_and_save():
    complete = Commands(lambda: [])

    def texts(text):
        return [item.text for item in complete.get_completions(Document(text), None)]

    assert texts("/status col") == ["color"]
    assert texts("/permissions sandbox ") == ["auto", "required", "off"]
    assert texts("/config color off ") == ["save"]
    assert texts("/config custom-prompt-file ") == ["default"]
    assert {"read", "full", "sandbox", "subprocess-isolation"} <= set(texts("/permissions "))


def test_runtime_changes_and_save(paths, tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    agent, output = make_agent(paths, root, monkeypatch)

    async def run():
        await dispatch("/status markdown off", agent, None)
        assert agent.config.markdown is False
        assert saved(paths)["ui"]["markdown"] is True
        await dispatch("/status show-tool-calls off save", agent, None)
        assert agent.config.show_tool_calls is False
        assert saved(paths)["ui"]["show_tool_calls"] is False
        await dispatch("/config usage persist-usage off", agent, None)
        assert agent.usage.persistent is False
        await dispatch("/status streaming off save", agent, None)
        assert agent.options(resume=False).include_partial_messages is False
        await dispatch("/config name sonnet save", agent, None)
        assert agent.config.model == "sonnet" and saved(paths)["model"]["name"] == "sonnet"
        await dispatch("/config level max", agent, None)
        assert agent.config.effort == "max"
        await dispatch("/config budget max-usd 12.5 save", agent, None)
        assert saved(paths)["agent"]["max_budget_usd"] == 12.5
        await dispatch("/permissions full save", agent, None)
        assert agent.permission.mode == "full" and saved(paths)["agent"]["permission_policy"] == "full"
        await dispatch("/status color off", agent, None)
        assert agent.render.console.no_color

    asyncio.run(run())
    assert "Saved [ui] show_tool_calls to" in output.getvalue()


def test_sandbox_and_isolation_settings(paths, tmp_path, monkeypatch):
    agent, output = make_agent(paths, tmp_path, monkeypatch)

    async def run():
        assert agent.sandbox_supported and agent.options(resume=False).sandbox
        await dispatch("/permissions bash-sandbox off save", agent, None)
        assert agent.config.sandbox == "off" and not agent.sandbox_supported
        assert saved(paths)["agent"]["sandbox"] == "off"
        assert agent.options(resume=False).sandbox is None
        assert "Every Bash command now asks first" in output.getvalue()
        await dispatch("/permissions sandbox required", agent, None)
        assert agent.sandbox_supported
        await dispatch("/permissions sandbox auto", agent, None)
        await dispatch("/permissions subprocess-isolation off", agent, None)
        options = agent.options(resume=False)
        assert "Bash" not in options.tools and "Bash" in options.disallowed_tools
        assert agent.permission.decide("Bash", {"command": "true"}).action == "deny"
        with pytest.raises(ValueError, match="subprocess_isolation = true"):
            await dispatch("/permissions sandbox required", agent, None)
        assert agent.config.sandbox == "auto"
        await dispatch("/permissions subprocess-isolation on", agent, None)
        assert "Bash" in agent.options(resume=False).tools
        await dispatch("/permissions load-project-settings on save", agent, None)
        assert saved(paths)["agent"]["load_project_settings"] is True

    asyncio.run(run())


def test_isolation_cannot_be_required_where_it_is_missing(paths, tmp_path, monkeypatch):
    agent, _ = make_agent(paths, tmp_path, monkeypatch, isolation=False)
    with pytest.raises(ValueError, match="The sandbox requires"):
        asyncio.run(dispatch("/permissions sandbox required", agent, None))
    assert agent.config.sandbox == "auto"


def test_project_and_prompt_file(paths, tmp_path, monkeypatch):
    root = tmp_path / "project"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    agent, output = make_agent(paths, root, monkeypatch)
    prompt = root / "notes/prompt.md"
    prompt.parent.mkdir()
    with private_open(prompt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, "w") as stream:
        stream.write("Answer briefly.")

    async def run():
        await dispatch(f"/config custom-prompt-file {prompt} save", agent, None)
        assert agent.paths.system_prompt == prompt
        assert saved(paths)["prompt"]["custom_prompt_file"] == str(prompt)
        assert "Answer briefly." in str(agent.options(resume=False).system_prompt)
        # The client's own prompt file is protected like the default one.
        assert agent.permission.decide("Read", {"file_path": str(prompt)}).action == "deny"
        assert agent.permission.decide("Edit", {"file_path": str(prompt)}).action == "deny"
        with pytest.raises(ValueError, match="credential or protected"):
            await dispatch("/config custom-prompt-file ~/.ssh/id_ed25519", agent, None)
        with pytest.raises(ValueError, match="credential or protected"):
            await dispatch(f"/config custom-prompt-file {paths.key}", agent, None)
        await dispatch("/config custom-prompt-file default", agent, None)
        assert agent.paths.system_prompt == paths.config / "system_prompt.md"
        await dispatch(f'/status project "{other}" save', agent, None)
        assert agent.root == other.resolve() and agent.permission.root == other.resolve()
        assert agent.sessions.root == other.resolve()
        assert saved(paths)["general"]["project_dir"] == str(other)
        with pytest.raises(ValueError, match="does not exist"):
            await dispatch(f"/status project {tmp_path / 'missing'}", agent, None)

    asyncio.run(run())
    assert f"Project: {other.resolve()}. Started a new session." in output.getvalue()


def test_custom_config_file_is_protected(tmp_path):
    from claude_sdk_cli.config import Paths
    root = (tmp_path / "project").resolve()
    root.mkdir()
    paths = Paths(tmp_path / "config", tmp_path / "data", tmp_path / "state", root / "settings.toml")
    paths.prepare()
    load_config(paths)
    policy = Permissions(root, paths, "full", None, lambda *_: None)
    assert policy.decide("Edit", {"file_path": str(root / "settings.toml")}).action == "deny"
    assert policy.decide("Read", {"file_path": str(root / "settings.lock")}).action == "deny"
    file = root / "settings.toml"
    # Claude Code matches Windows paths as /c/Users/x.
    rule = windows_rule_path(file) if sys.platform == "win32" else str(file)
    assert f"Edit(/{rule})" in policy.rules()


def test_api_key_source_setting(paths, tmp_path, monkeypatch):
    with private_open(paths.key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, "w") as output:
        output.write(DUMMY_KEY + "\n")
    environment = {"CLAUDE_SDK_API_KEY": DUMMY_KEY + "env"}
    assert read_key(paths, environment) == (DUMMY_KEY + "env", "environment")
    assert read_key(paths, environment, "file") == (DUMMY_KEY, "saved file")
    assert read_key(paths, {}, "environment") == (None, "not configured")
    monkeypatch.delenv("CLAUDE_SDK_API_KEY", raising=False)
    with pytest.raises(AuthError, match="api_key_source is environment"):
        get_key(paths, "environment")

    agent, output = make_agent(paths, tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="applies at launch"):
        asyncio.run(dispatch("/status api-key-source file", agent, None))
    asyncio.run(dispatch("/status api-key-source file save", agent, None))
    assert saved(paths)["auth"]["api_key_source"] == "file"
    assert "It applies from the next launch." in output.getvalue()
    assert "api-key-source saved file (setting file)" in agent.running_config()


def test_input_history_can_be_turned_on_and_off(tmp_path):
    path = tmp_path / "history"
    history = SafeHistory(path, str, enabled=False)
    history.append_string("not saved")
    assert not path.exists()
    history.enabled = True
    history.append_string("saved")
    assert "saved" in path.read_text() and "not saved" not in path.read_text()
    assert list(SafeHistory(path, str, enabled=False).load_history_strings()) == []
    assert "saved" in list(SafeHistory(path, str).load_history_strings())


def test_config_listing(paths, tmp_path, monkeypatch):
    agent, _ = make_agent(paths, tmp_path, monkeypatch)
    lines = []
    agent.render = replace_line(agent.render, lines)
    asyncio.run(dispatch("/config", agent, None))
    text = "\n".join(lines)
    assert " color" in text and "[ui] color" in text
    assert " sdk-auth-source" in text and "read-only" in text
    lines.clear()
    asyncio.run(dispatch("/config | include ^ policy", agent, None))
    assert len(lines) == 1 and "[agent] permission_policy" in lines[0]


def replace_line(render, lines):
    render.line = lambda value="", style=None: lines.extend(str(value).splitlines())
    return render
