from collections import Counter
import json
import re
from time import monotonic

from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.text import Text

from claude_agent_sdk import (
    AssistantMessage, StreamEvent, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage,
)

CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
API_KEY = re.compile(r"sk-ant-api[0-9]+-[A-Za-z0-9_-]+")


def clean_text(value, secret="", partial=False):
    text = CONTROL.sub("", str(value))
    if secret:
        text = text.replace(secret, "[redacted]")
        if partial:
            for length in range(min(len(secret) - 1, len(text)), 5, -1):
                if text.endswith(secret[:length]):
                    text = text[:-length] + "…"
                    break
    return API_KEY.sub("[redacted]", text)


class Renderer:
    def __init__(self, config, secret="", console=None):
        self.config = config
        self.secret = secret
        self.console = console or Console(no_color=not config.color, highlight=False,
                                          color_system="auto" if config.color else None)
        self.begin()

    def clean(self, value, partial=False):
        return clean_text(value, self.secret, partial)

    def line(self, value="", style=None):
        self.console.print(Text(self.clean(value), style=style or ""))

    def usage_report(self, report):
        palette = {"·": "bright_black", "▫": "bright_black", "░": "#4c8990",
                   "▒": "#379fa6", "▓": "#22b8bb", "█": "#10d0c6", "?": "yellow"}
        color = (self.config.color and not self.console.no_color
                 and self.console.color_system in ("256", "truecolor"))
        for line in self.clean(report).splitlines():
            if color and (line.startswith(("Mon  ", "Tue  ", "Wed  ", "Thu  ", "Fri  ", "Sat  ", "Sun  ",
                                          "     Less  "))):
                styled = Text()
                for ch in line:
                    if ch in palette:
                        styled.append(ch if ch in ("?", "▫") else "■", style=palette[ch])
                    else:
                        styled.append(ch)
                self.console.print(styled)
            else:
                self.line(line)

    def begin(self):
        self.active = {}
        self.streamed = Counter()
        self.tool_ids = set()
        self.result_ids = set()
        self.message_id = None
        self.live = None
        self.live_time = 0.0
        self.had_answer = False
        self.visible_errors = set()
        self.error_details = []

    def rendered(self, text):
        if self.config.markdown and self.console.is_terminal:
            return Markdown(text, code_theme="monokai", hyperlinks=False)
        return Text(text)

    def stop_live(self):
        if self.live is not None:
            self.live.stop()
            self.live = None

    def refresh(self, text):
        if not self.console.is_terminal:
            return
        if self.live is None:
            self.live = Live(Text(), console=self.console, screen=False, transient=True,
                             auto_refresh=False, redirect_stdout=False, redirect_stderr=False)
            self.live.start()
            self.live_time = 0.0
        now = monotonic()
        if now - self.live_time >= 0.08:
            self.live.update(self.rendered(self.clean(text, partial=True)), refresh=True)
            self.live_time = now

    def answer(self, text):
        if not text:
            return
        self.stop_live()
        if not self.had_answer:
            self.line("Claude", "bold")
        self.had_answer = True
        self.console.print(self.rendered(self.clean(text)), soft_wrap=not self.config.markdown)

    def flush(self):
        self.stop_live()
        for index in list(self.active):
            self.finish(index)

    def finish(self, index):
        block = self.active.pop(index, None)
        if block is None:
            return
        if block["type"] == "text":
            text = block["text"]
            self.streamed[self.message_id, text] += 1
            self.answer(text)
        elif block["type"] == "tool_use":
            try:
                fields = json.loads(block["json"]) if block["json"] else block.get("input", {})
            except (TypeError, ValueError):
                fields = {}
            self.tool(block.get("id"), block.get("name", "?"), fields)

    def tool_detail(self, name, fields):
        if name == "Bash":
            return fields.get("command", "")
        if name in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
            return fields.get("file_path") or fields.get("notebook_path") or ""
        if name in ("Glob", "Grep"):
            return " ".join(str(fields[k]) for k in ("pattern", "path") if k in fields)
        if name == "Skill":
            return fields.get("skill", "")
        # Give users useful approval context without embedding entire file bodies.
        return json.dumps(fields, ensure_ascii=False, default=str) if fields else ""

    def tool(self, identifier, name, fields):
        if not self.config.show_tool_calls or (identifier and identifier in self.tool_ids):
            return
        if identifier:
            self.tool_ids.add(identifier)
        self.stop_live()
        detail = self.clean(self.tool_detail(name, fields if isinstance(fields, dict) else {}))
        self.line(f"● {name} {detail[:500]}".rstrip(), "cyan")

    def tool_result(self, block):
        if not self.config.show_tool_calls or block.tool_use_id in self.result_ids:
            return
        self.result_ids.add(block.tool_use_id)
        self.stop_live()
        content = block.content
        if isinstance(content, list):
            content = " ".join(
                str(item.get("text", "")) for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            )
        summary = " ".join(self.clean(content or "").split())
        label = "Failed" if block.is_error else "Done"
        self.line(f"  ↳ {label}" + (f" · {summary[:180]}" if summary else ""), "dim")

    def event(self, message):
        if isinstance(message, StreamEvent):
            if message.parent_tool_use_id:
                return
            event = message.event
            event_type, index = event.get("type"), event.get("index", -1)
            if event_type == "message_start":
                self.flush()
                self.message_id = event.get("message", {}).get("id")
            elif event_type == "content_block_start":
                block = event.get("content_block", {})
                if block.get("type") == "text":
                    self.active[index] = {"type": "text", "text": block.get("text", "")}
                elif block.get("type") == "tool_use":
                    self.active[index] = {**block, "json": ""}
            elif event_type == "content_block_delta" and index in self.active:
                delta, block = event.get("delta", {}), self.active[index]
                if delta.get("type") == "text_delta" and block["type"] == "text":
                    block["text"] += delta.get("text", "")
                    self.refresh(block["text"])
                elif delta.get("type") == "input_json_delta" and block["type"] == "tool_use":
                    block["json"] += delta.get("partial_json", "")
            elif event_type == "content_block_stop":
                self.finish(index)
        elif isinstance(message, (AssistantMessage, UserMessage)) and isinstance(message.content, list):
            if isinstance(message, AssistantMessage) and message.error:
                self.visible_errors.add(message.error)
                self.error_details.extend(block.text for block in message.content if isinstance(block, TextBlock))
                return
            for block in message.content:
                if isinstance(block, TextBlock) and isinstance(message, AssistantMessage):
                    if message.parent_tool_use_id:
                        continue
                    identity = message.message_id if message.message_id is not None else self.message_id
                    self.flush()
                    token = (identity, block.text)
                    if self.streamed[token]:
                        self.streamed[token] -= 1
                    else:
                        self.answer(block.text)
                elif isinstance(block, ToolUseBlock):
                    self.tool(block.id, block.name, block.input)
                elif isinstance(block, ToolResultBlock):
                    self.tool_result(block)
