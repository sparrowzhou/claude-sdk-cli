import asyncio
from io import StringIO
import json
import re
from types import SimpleNamespace
from uuid import uuid4

from claude_agent_sdk import SessionMessage
from rich.console import Console

from claude_sdk_cli import agent as module
from claude_sdk_cli.auth import isolated_process
from claude_sdk_cli.commands import dispatch
from claude_sdk_cli.config import Config
from claude_sdk_cli.history import recent_exchanges, show_recent, trim
from claude_sdk_cli.renderer import Renderer
from claude_sdk_cli.usage import Usage
from conftest import DUMMY_KEY
from test_session import MockClient


def user(content):
    return ("user", content)


def assistant(*content):
    return ("assistant", list(content))


def text(value):
    return {"type": "text", "text": value}


def tool_use(name="Read"):
    return {"type": "tool_use", "id": f"toolu_{uuid4().hex[:8]}", "name": name, "input": {}}


def tool_result():
    return [{"type": "tool_result", "tool_use_id": "toolu_x", "content": "file body"}]


def messages(*items):
    return [SessionMessage(kind, str(uuid4()), "s", {"role": kind, "content": content})
            for kind, content in items]


def write_transcript(paths, root, identifier, items):
    """Write a linked SDK transcript so get_session_messages can walk the chain."""
    directory = paths.engine / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", str(root))
    directory.mkdir(parents=True, exist_ok=True)
    parent = None
    lines = []
    for kind, content in items:
        uuid = str(uuid4())
        lines.append(json.dumps({
            "type": kind, "uuid": uuid, "parentUuid": parent, "cwd": str(root),
            "sessionId": identifier, "message": {"role": kind, "content": content},
        }, ensure_ascii=False))
        parent = uuid
    (directory / f"{identifier}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def conversation(rounds):
    items = []
    for number in range(1, rounds + 1):
        items += [user(f"问题 {number}"), assistant(text(f"回答 {number}"))]
    return items


def test_exchanges_skip_tool_results_commands_and_narration():
    compacted, exchanges = recent_exchanges(messages(
        user("第一问"),
        assistant(text("Let me look."), tool_use(), tool_use("Grep")),
        user(tool_result()),
        assistant({"type": "thinking", "thinking": "hidden"}, text("Final answer.")),
        user("<command-name>/compact</command-name>"),
        user("[Request interrupted by user]"),
        user([text("Summarize these"), text('<file path="a.py">\nprint(1)\n</file>'),
              text('<image path="shot.png">'), {"type": "image", "source": {}}]),
        assistant(text("Two files.")),
        user([text('<file path="b.py">\nx\n</file>')]),
        assistant(text("Read b.py.")),
    ))
    assert not compacted
    assert [(item.prompt, item.attachments, item.tools, item.reply()) for item in exchanges] == [
        ("第一问", 0, 2, "Final answer."),
        ("Summarize these", 2, 0, "Two files."),
        ("", 1, 0, "Read b.py."),
    ]


def test_only_the_last_exchanges_are_kept_and_narration_is_a_fallback():
    _, exchanges = recent_exchanges(messages(*conversation(5)), 3)
    assert [item.prompt for item in exchanges] == ["问题 3", "问题 4", "问题 5"]
    _, exchanges = recent_exchanges(messages(user("q"), assistant(text("Checking."), tool_use())))
    assert exchanges[0].reply() == "Checking."
    assert recent_exchanges(messages(*conversation(2)), 0) == (False, [])


def test_compaction_note_only_when_every_later_exchange_is_shown():
    summary = user("This session is being continued from a previous conversation that ran out of context.")
    compacted, exchanges = recent_exchanges(messages(summary, *conversation(2)))
    assert compacted and [item.prompt for item in exchanges] == ["问题 1", "问题 2"]
    compacted, exchanges = recent_exchanges(messages(summary, *conversation(4)))
    assert not compacted and len(exchanges) == 3


def test_trim_keeps_whole_lines_and_counts_hidden_ones():
    assert trim("one\ntwo", 4, 100) == ("one\ntwo", 0, False)
    assert trim("\n".join(map(str, range(20))), 12, 1000) == ("\n".join(map(str, range(12))), 8, True)
    shown, hidden, cut = trim("x" * 50 + "\nsecond", 4, 10)
    assert (shown, hidden, cut) == ("x" * 10, 1, True)
    assert trim("a\n\n\n\nb", 4, 100)[0] == "a\n\nb"


def test_show_recent_prints_trimmed_history_and_redacts(paths, tmp_path):
    identifier = str(uuid4())
    long_reply = "\n".join(f"第 {n} 行" for n in range(1, 31))
    write_transcript(paths, tmp_path, identifier, [
        *conversation(3),
        user(f"key is {DUMMY_KEY}"), assistant(text("Noted."), tool_use(), text(long_reply)),
    ])
    output = StringIO()
    render = Renderer(Config(), DUMMY_KEY, Console(file=output, width=120))
    with isolated_process(paths.engine):
        assert show_recent(render, tmp_path, identifier) == 3
        shown = output.getvalue()
        assert "问题 1" not in shown and "❯ 问题 2" in shown and "回答 3" in shown
        assert DUMMY_KEY not in shown and "key is [redacted]" in shown
        assert "● 1 tool call" in shown and "Noted." not in shown
        assert "第 8 行" in shown and "第 9 行" not in shown and "… (22 more lines)" in shown
        assert shown.startswith("── Last 3 exchanges ──") and "── End of history ──" in shown
        assert "\x1b[" not in shown

        output.truncate(0), output.seek(0)
        show_recent(render, tmp_path, identifier, show_tools=False)
        assert "tool call" not in output.getvalue()

        output.truncate(0), output.seek(0)
        assert show_recent(render, tmp_path, str(uuid4())) == 0
        assert show_recent(render, tmp_path, "not-a-uuid") == 0
        assert output.getvalue() == ""


def test_resume_command_shows_history_after_the_resumed_line(paths, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "ClaudeSDKClient", MockClient)
    output = StringIO()
    config = Config()
    agent = module.Agent(config, paths, tmp_path, DUMMY_KEY, "test", "/unused",
                         Renderer(config, DUMMY_KEY, Console(file=output, width=120)), SimpleNamespace(),
                         Usage(paths.data / "usage.jsonl", False))
    identifier = str(uuid4())
    write_transcript(paths, tmp_path, identifier, [user("Release notes"), assistant(text("Drafted."))])

    async def run():
        await dispatch(f"/resume {identifier}", agent, None)
        await agent.close()

    with isolated_process(paths.engine):
        asyncio.run(run())
    shown = output.getvalue()
    assert shown.index("Resumed: Release notes") < shown.index("── Last exchange ──")
    assert "❯ Release notes" in shown and "Drafted." in shown
