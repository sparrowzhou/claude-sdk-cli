import asyncio
from types import SimpleNamespace

import pytest
from claude_agent_sdk import SDKSessionInfo
from prompt_toolkit.document import Document

from claude_sdk_cli.commands import HELP, dispatch, enter_hint, parse_command
from claude_sdk_cli.terminal import Commands


def test_command_completion_and_local_dispatch():
    identifier = "2d7e8c8c-5cf0-4067-b012-f512ca3bd775"
    complete = Commands(lambda: [SDKSessionInfo(identifier, "Release notes", 0)])
    assert {item.text for item in complete.get_completions(Document(""), None)} == set(HELP)
    assert {item.text for item in complete.get_completions(Document("/"), None)} == set(HELP)
    assert [item.text for item in complete.get_completions(Document("/model"), None)] == [
        " opus", " sonnet", " haiku",
    ]
    assert [item.text for item in complete.get_completions(Document("/model so"), None)] == ["sonnet"]
    assert [item.text for item in complete.get_completions(Document("/mo so"), None)] == ["/model sonnet"]
    assert [item.display_text for item in complete.get_completions(Document("/sta | "), None)] == [
        "| include", "| exclude",
    ]
    assert [item.text for item in complete.get_completions(Document("/effort x"), None)] == ["xhigh"]
    assert not list(complete.get_completions(Document("你好 SDK"), None))
    by_uuid, = complete.get_completions(Document("/resume 2d"), None)
    assert by_uuid.text == identifier
    by_title, = complete.get_completions(Document("/resume Release n"), None)
    assert by_title.text == "1"
    assert by_title.display_text == "/resume 1"
    assert "Release notes" in by_title.display_meta_text
    assert identifier in by_title.display_meta_text
    lines = []
    agent = SimpleNamespace(render=SimpleNamespace(line=lines.append))

    async def run():
        assert await dispatch("/help", agent, None) is True
        assert any("At an empty prompt, Ctrl+C or Ctrl+D exits." in line for line in lines)
        assert await dispatch("/exit", agent, None) is False
        with pytest.raises(ValueError):
            await dispatch("/not-a-command", agent, None)

    asyncio.run(run())


def test_model_change_is_silent_and_query_shows_one_value():
    lines = []
    config = SimpleNamespace(model="opus")

    async def set_model(model):
        config.model = model

    agent = SimpleNamespace(
        render=SimpleNamespace(line=lines.append), config=config, set_model=set_model,
    )

    async def run():
        await dispatch("/mo hai", agent, None)
        assert config.model == "haiku"
        assert not lines
        await dispatch("/model", agent, None)
        assert lines == ["Model: haiku"]

    asyncio.run(run())


def test_ios_shorthand_and_enter_help():
    assert parse_command("/model son")[:2] == ("/model", "sonnet")
    assert parse_command("/new Plan A|Plan B")[:2] == ("/new", "Plan A|Plan B")
    assert parse_command("/pla Compare A | B")[:2] == ("/plan", "Compare A | B")
    assert parse_command("/comp Keep test results")[:2] == ("/compact", "Keep test results")
    assert parse_command("/bra Alternative design")[:2] == ("/branch", "Alternative design")
    assert enter_hint("/sta") == "Show the running configuration"
    assert parse_command("/us")[0] == "/usage"
    with pytest.raises(ValueError, match="Unknown command"):
        parse_command("/cost")
    assert enter_hint("/model ") == "Show the current model"
    assert enter_hint("/model son") == "Use Claude Sonnet"
    assert enter_hint("/status | include opus") == "Show filtered output"
    assert enter_hint("/model does-not-exist") is None
    assert enter_hint("/sessions | include") is None
    assert enter_hint("/s") is None
    with pytest.raises(ValueError, match="Ambiguous command /s: /sessions, /status"):
        parse_command("/s")


def test_listing_filters_preserve_session_numbers_and_block_mutations():
    first = SDKSessionInfo("uuid-one", "Planning", 0)
    second = SDKSessionInfo("uuid-two", "Release notes", 0)
    lines = []
    agent = SimpleNamespace(
        render=SimpleNamespace(line=lines.append),
        sessions=SimpleNamespace(entries=lambda **_: [first, second]),
        running_config=lambda: "Current configuration\n!\nmodel\n name opus\n!\nend",
    )

    async def run():
        await dispatch("/sess | inc Release", agent, None)
        assert len(lines) == 1 and lines[0].startswith("2. Release notes")
        lines.clear()
        await dispatch("/resume | exclude Release", agent, None)
        assert lines[0].startswith("1. Planning")
        assert not any("Release" in line for line in lines)
        lines.clear()
        await dispatch("/sta | include ^model$|opus", agent, None)
        assert lines == ["model", " name opus"]
        with pytest.raises(ValueError, match="Invalid filter expression"):
            await dispatch("/status | include [", agent, None)
        with pytest.raises(ValueError, match="read-only"):
            await dispatch("/model haiku | include haiku", agent, None)

    asyncio.run(run())
