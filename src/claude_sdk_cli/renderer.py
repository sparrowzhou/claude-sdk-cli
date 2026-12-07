from collections import Counter
import json
import re
from time import monotonic

from rich.cells import cell_len
from rich.console import Console
from rich.markdown import Markdown
from rich.text import Text

from claude_agent_sdk import (
    AssistantMessage, StreamEvent, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage,
)

CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
API_KEY = re.compile(r"sk-ant-api[0-9]+-[A-Za-z0-9_-]+")
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
# Terminals that support synchronized output show each redraw as one frame; others ignore it.
SYNC_START, SYNC_END = "\x1b[?2026h", "\x1b[?2026l"
FRAME_INTERVAL = 0.08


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


class LiveRegion:
    """Keeps the lines of a streaming answer at the bottom of the terminal.

    The cursor stays at the start of the line below the region. A redraw moves up to the
    first line that changed and writes from there, so text that is already on screen is
    not erased and drawn again. Settled lines are written once and then left alone, which
    lets them scroll into the terminal's history like ordinary output.
    """

    def __init__(self, console):
        self.console = console
        self.shown = []

    def write(self, settled, region):
        """Write settled lines for good, followed by region lines that may still change.

        Each line is (text with style codes, width in cells, soft). A soft line is not
        wrapped by us, so the terminal wraps it and copying it gives back the whole line.
        """
        frame = settled + region
        old = self.shown
        same = 0
        while same < min(len(old), len(frame)) and frame[same][0] == old[same]:
            same += 1
        self.shown = [text for text, _, _ in region]
        if same == len(old) == len(frame):
            return
        width = max(1, self.console.width)
        parts = [SYNC_START, "\r"]
        if len(old) > same:
            parts.append(f"\x1b[{len(old) - same}A")
        for text, cells, soft in frame[same:]:
            if soft:
                # The terminal may wrap a soft line over several rows: clear them first.
                parts.append("\x1b[J")
            parts.append(text)
            if cells == 0 or cells % width:
                # Erase what is left of the old row. A full row needs nothing, and erasing
                # there would remove its last character.
                parts.append("\x1b[K")
            parts.append("\n")
        if len(frame) < len(old):
            parts.append("\x1b[J")
        parts.append(SYNC_END)
        self.output("".join(parts))

    def clear(self):
        if self.shown:
            self.output(f"{SYNC_START}\r\x1b[{len(self.shown)}A\x1b[J{SYNC_END}")
            self.shown = []

    def output(self, data):
        stream = self.console.file
        stream.write(data)
        stream.flush()


def split_point(text):
    """Offset of the last line that starts a new top-level Markdown block, or None.

    The line must follow a blank line, sit outside any code fence, and start at the left
    margin, so the text before it is a run of finished blocks. Two full lines must follow
    it, because the second line can still change what kind of block the first one starts
    (a table, or a heading underlined with === or ---), and with it the spacing above.
    """
    best = None
    fence = None
    blank = False
    content = False
    offset = 0
    for line in text.splitlines(keepends=True):
        if (fence is None and blank and content and line[:1] not in ("", " ", "\t", "\r", "\n")
                and text.count("\n", offset) >= 2):
            best = offset
        match = FENCE.match(line)
        if fence is None and match:
            fence = match.group(1)
        elif fence is not None and match and line.strip() == match.group(1) \
                and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
            fence = None
        blank = not line.strip()
        content = content or not blank
        offset += len(line)
    return best


def has_table(text):
    for line in text.splitlines():
        row = line.strip()
        if "|" in row and "-" in row and not row.strip("|:- \t"):
            return True
    return False


class Renderer:
    def __init__(self, config, secret="", console=None):
        self.config = config
        self.secret = secret
        self.owns_console = console is None
        self.console = console or self.make_console(config.color)
        self.begin()

    @staticmethod
    def make_console(color, file=None):
        return Console(file=file, no_color=not color, highlight=False,
                       color_system="auto" if color else None)

    def set_color(self, enabled):
        self.stop_live()
        if self.owns_console:
            self.console = self.make_console(enabled)
        else:
            self.console.no_color = not enabled

    def clean(self, value, partial=False):
        return clean_text(value, self.secret, partial)

    def line(self, value="", style=None):
        self.stop_live()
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
            self.live.clear()
            self.live = None

    def lines(self, text, soft=False):
        """Render text the way answer() prints it and return its lines with their widths."""
        with self.console.capture() as capture:
            self.console.print(self.rendered(text), soft_wrap=soft)
        rows = capture.get().split("\n")
        if rows and rows[-1] == "":
            rows.pop()
        return [(row, cell_len(ANSI.sub("", row)), soft) for row in rows]

    def markdown_split(self, rest, view):
        """Split finished blocks off the start of rest when they render as they will at the end.

        Returns (source offset, number of rendered lines) or None.
        """
        point = split_point(rest)
        if point is None:
            return None
        head, tail = self.lines(rest[:point]), self.lines(rest[point:])
        end = len(view) - len(tail)
        if end < len(head) or view[:len(head)] != head or view[end:] != tail:
            return None
        gap = view[len(head):end]
        if len(gap) > 2 or any(ANSI.sub("", text).strip() for text, _, _ in gap):
            return None
        return point, end

    def refresh(self, block):
        if not self.console.is_terminal:
            return
        now = monotonic()
        if self.live is not None and now - self.live_time < FRAME_INTERVAL:
            return
        self.live_time = now
        if self.live is None:
            if not self.had_answer:
                self.line("Claude", "bold")
                self.had_answer = True
            self.live = LiveRegion(self.console)
        block["drawn"] = True
        self.draw(block, final=False)

    def draw(self, block, final):
        """Show a text block that is still streaming, or its final text.

        Only the unfinished end of the answer stays in the live region. Finished parts are
        written once, so a long answer does not make the terminal redraw everything it shows.
        """
        text = self.clean(block["text"], partial=not final)
        markdown = self.config.markdown
        rest, forced = text[block["done"]:], block["forced"]
        if final:
            self.live.write(self.lines(rest, soft=not markdown)[forced:], [])
            return
        settled = []
        if not markdown:
            end = rest.rfind("\n")
            if end >= 0:
                settled = self.lines(rest[:end], soft=True)
                block["done"] += end + 1
                rest = rest[end + 1:]
            view = self.lines(rest) if rest else []
        else:
            view = self.lines(rest)
            split = self.markdown_split(rest, view)
            if split is not None:
                point, count = split
                settled = view[forced:count]
                block["done"] += point
                rest, view, forced = rest[point:], view[count:], max(0, forced - count)
        tail = view[forced:]
        limit = max(1, self.console.height - 1)
        if len(tail) > limit:
            if markdown and not has_table(rest):
                # Lines that no longer fit on screen are written for good, as they would be
                # by any program that prints a long text.
                extra = len(tail) - limit
                settled += tail[:extra]
                tail = tail[extra:]
                forced += extra
            else:
                # Keep plain text and tables whole for the final print and show their end.
                tail = tail[-limit:]
        block["forced"] = forced
        self.live.write(settled, tail)

    def answer(self, text):
        if not text:
            return
        self.stop_live()
        if not self.had_answer:
            self.line("Claude", "bold")
        self.had_answer = True
        self.console.print(self.rendered(self.clean(text)), soft_wrap=not self.config.markdown)

    def flush(self):
        for index in list(self.active):
            self.finish(index)
        self.stop_live()

    def finish(self, index):
        block = self.active.pop(index, None)
        if block is None:
            return
        if block["type"] == "text":
            text = block["text"]
            self.streamed[self.message_id, text] += 1
            if block.get("drawn") and text:
                # Replace the live region with the final text in place.
                if self.live is None:
                    self.live = LiveRegion(self.console)
                self.draw(block, final=True)
                self.live = None
            else:
                self.answer(text)
        elif block["type"] == "tool_use":
            try:
                fields = json.loads(block["json"]) if block["json"] else block.get("input", {})
            except (TypeError, ValueError):
                fields = {}
            self.tool(block.get("id"), block.get("name", "?"), fields)

    def tool_detail(self, name, fields):
        if name in ("Bash", "PowerShell"):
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
                    # done: characters already written for good; forced: rendered lines of the
                    # rest that scrolled off the live region before their block finished.
                    self.active[index] = {"type": "text", "text": block.get("text", ""),
                                          "done": 0, "forced": 0}
                elif block.get("type") == "tool_use":
                    self.active[index] = {**block, "json": ""}
            elif event_type == "content_block_delta" and index in self.active:
                delta, block = event.get("delta", {}), self.active[index]
                if delta.get("type") == "text_delta" and block["type"] == "text":
                    block["text"] += delta.get("text", "")
                    self.refresh(block)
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
