from io import StringIO

from claude_agent_sdk import AssistantMessage, StreamEvent, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage
from rich.console import Console

from claude_sdk_cli.config import Config
from claude_sdk_cli.renderer import Renderer
from conftest import DUMMY_KEY


def test_streamed_chinese_text_and_tools_are_committed_once():
    output = StringIO()
    render = Renderer(Config(), DUMMY_KEY, Console(file=output, width=120))

    def event(kind, **fields):
        render.event(StreamEvent("e", "sid", {"type": kind, **fields}))

    event("message_start", message={"id": "m1"})
    event("content_block_start", index=0, content_block={"type": "text", "text": ""})
    for text in ("你好", " Python🐈！"):
        event("content_block_delta", index=0, delta={"type": "text_delta", "text": text})
    event("content_block_stop", index=0)
    event("content_block_start", index=1, content_block={"type": "tool_use", "name": "Read", "id": "t1"})
    event("content_block_delta", index=1, delta={"type": "input_json_delta", "partial_json": '{"file_path":"文件.py"}'})
    event("content_block_stop", index=1)
    render.event(AssistantMessage([TextBlock("你好 Python🐈！"), ToolUseBlock("t1", "Read", {})],
                                  "opus", message_id="m1"))
    render.event(UserMessage([ToolResultBlock("t1", "\x1b]52;payload\x07" + DUMMY_KEY + "汉字" * 300)]))
    render.flush()
    printed = output.getvalue()
    assert printed.count("你好 Python🐈！") == 1
    assert printed.count("Read 文件.py") == 1
    assert DUMMY_KEY not in printed
    assert "\x1b" not in printed and "\x07" not in printed
    assert "Done" in printed and len(printed) < 400


def test_no_stream_fallback_and_secret_replacement():
    output = StringIO()
    render = Renderer(Config(), DUMMY_KEY, Console(file=output))
    render.event(AssistantMessage([TextBlock(f"中文：{DUMMY_KEY}")], "sonnet"))
    render.line(f"诊断 {DUMMY_KEY}")
    assert output.getvalue().count("[redacted]") == 2


def test_markdown_and_code_blocks_in_terminal():
    output = StringIO()
    console = Console(file=output, force_terminal=True, color_system="standard", width=90)
    render = Renderer(Config(), console=console)
    render.answer("**中文标题**\n\n```python\nprint('你好')\n```")
    printed = output.getvalue()
    assert "中文标题" in printed and "你好" in printed
    assert "```" not in printed
    assert "\x1b[" in printed


def test_activity_chart_keeps_intensity_when_color_is_disabled():
    for mode, no_color in [(None, True), ("256", True), ("256", False), ("truecolor", False)]:
        out = StringIO()
        console = Console(file=out, force_terminal=bool(mode), color_system=mode, no_color=no_color)
        renderer = Renderer(Config(color=True), console=console)
        renderer.usage_report("Mon  ·░▒▓█")
        text = out.getvalue()
        if no_color:
            assert "·░▒▓█" in text and "\x1b" not in text
        else:
            assert text.count("■") == 5 and "\x1b" in text
