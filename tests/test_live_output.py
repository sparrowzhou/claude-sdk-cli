"""Streaming output in a terminal: what is redrawn while an answer streams, and what stays on screen."""
from io import StringIO
from itertools import count
import re

from claude_agent_sdk import StreamEvent
from rich.cells import cell_len
from rich.console import Console
from rich.markdown import Markdown
from rich.text import Text

from claude_sdk_cli import renderer as renderer_module
from claude_sdk_cli.config import Config
from claude_sdk_cli.renderer import Renderer

WIDTH, HEIGHT = 60, 20
CONTROL = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])|\r|\n")


class Screen:
    """A small terminal: enough of xterm to replay what the renderer writes.

    It keeps every row, scrollback included, and fails if the cursor is moved above the
    top of the visible screen, where a real terminal could not follow.
    """

    def __init__(self, width, height):
        self.width, self.height = width, height
        self.rows = [[]]
        self.row = self.col = 0
        self.pending = False

    def top(self):
        return max(0, len(self.rows) - self.height)

    def line_feed(self):
        self.row += 1
        if self.row == len(self.rows):
            self.rows.append([])

    def put(self, char):
        size = cell_len(char)
        if self.pending or self.col + size > self.width:
            self.line_feed()
            self.col, self.pending = 0, False
        cells = self.rows[self.row]
        cells.extend([" "] * (self.col + size - len(cells)))
        cells[self.col] = char
        if size == 2:
            cells[self.col + 1] = ""
        self.col += size
        if self.col >= self.width:
            self.col, self.pending = self.width - 1, True

    def feed(self, data):
        position = 0
        for match in CONTROL.finditer(data):
            for char in data[position:match.start()]:
                self.put(char)
            position = match.end()
            token = match.group(0)
            if token == "\r":
                self.col, self.pending = 0, False
            elif token == "\n":
                # A terminal in normal mode turns a line feed into a new line at column 0.
                self.line_feed()
                self.col, self.pending = 0, False
            else:
                argument, command = match.groups()
                if command == "A":
                    self.row -= int(argument or 1)
                    self.pending = False
                    assert self.row >= self.top(), "cursor moved above the visible screen"
                elif command == "K":
                    del self.rows[self.row][self.col:]
                elif command == "J":
                    del self.rows[self.row][self.col:]
                    for row in self.rows[self.row + 1:]:
                        row.clear()
                elif command in ("m", "h", "l"):
                    pass
                else:
                    raise AssertionError(f"unexpected control {token!r}")
        for char in data[position:]:
            self.put(char)

    def transcript(self):
        return "\n".join("".join(row).rstrip() for row in self.rows).rstrip("\n ")


class Recorder(StringIO):
    def __init__(self):
        super().__init__()
        self.writes = []

    def write(self, data):
        self.writes.append(data)
        return super().write(data)


def console(stream):
    return Console(file=stream, force_terminal=True, color_system=None, width=WIDTH, height=HEIGHT,
                   highlight=False)


def stream_answer(monkeypatch, text, *, markdown=True, size=5, between=None):
    """Stream text in small deltas, with each delta late enough to draw a new frame."""
    clock = count(0, 0.1)
    monkeypatch.setattr(renderer_module, "monotonic", lambda: next(clock))
    output = Recorder()
    render = Renderer(Config(markdown=markdown), console=console(output))

    def event(kind, **fields):
        render.event(StreamEvent("e", "sid", {"type": kind, **fields}))

    event("message_start", message={"id": "m1"})
    event("content_block_start", index=0, content_block={"type": "text", "text": ""})
    frames = []
    for start in range(0, len(text), size):
        if between and start == between[0]:
            between[1](render)
        before = len(output.writes)
        event("content_block_delta", index=0, delta={"type": "text_delta", "text": text[start:start + size]})
        frames.append("".join(output.writes[before:]))
    event("content_block_stop", index=0)
    render.flush()
    screen = Screen(WIDTH, HEIGHT)
    screen.feed(output.getvalue())
    return screen.transcript(), [frame for frame in frames if frame], output.getvalue()


def printed(*items, soft=False):
    """The screen after printing items in one go, as answer() prints a finished reply."""
    output = StringIO()
    target = console(output)
    target.print(Text("Claude", style="bold"))
    for item in items:
        target.print(item, soft_wrap=soft)
    screen = Screen(WIDTH, HEIGHT)
    screen.feed(output.getvalue())
    return screen.transcript()


def long_markdown():
    sections = []
    for number in range(1, 5):
        sections.append(
            f"## Section {number}\n\nA paragraph long enough to wrap over more than one line, "
            f"with **bold** text and `code`. 中文内容也会换行显示。\n\n"
            "- first item\n- second item\n\n1. one\n2. two\n\n"
            "```python\n" + "".join(f"value_{n} = {n} * {number}\n" for n in range(8)) + "```\n\n"
            "| Name | Value |\n|------|-------|\n" + "".join(f"| row{n} | {n * number} |\n" for n in range(3))
        )
    return "# Report\n\n" + "\n\n".join(sections) + "\n\nThe end."


def test_long_markdown_stream_redraws_only_changed_lines(monkeypatch):
    text = long_markdown()
    transcript, frames, raw = stream_answer(monkeypatch, text)
    assert transcript == printed(Markdown(text, code_theme="monokai", hyperlinks=False))
    assert transcript.count("Claude") == 1 and transcript.count("Section 3") == 1
    # Nothing is erased whole line by line, and a frame rewrites about the last line only.
    assert "\x1b[2K" not in raw
    rows = [frame.count("\n") for frame in frames]
    assert len(frames) > 100
    assert sum(rows) / len(rows) < 4
    assert max(len(frame) for frame in frames) < WIDTH * HEIGHT
    # Each redraw is one synchronized update, so supporting terminals show it as one frame.
    assert all(frame.count("\x1b[?2026h") == frame.count("\x1b[?2026l") == 1 for frame in frames)
    assert all(frame.endswith("\x1b[?2026l") for frame in frames)


def test_plain_text_stream_keeps_soft_wrapped_lines(monkeypatch):
    text = "\n".join(f"第{n}行 " + "word " * (n % 30) for n in range(80)) + "\n"
    transcript, frames, _ = stream_answer(monkeypatch, text, markdown=False, size=7)
    assert transcript == printed(Text(text), soft=True)
    rows = [frame.count("\n") for frame in frames]
    assert sum(rows) / len(rows) < 4


def test_blocks_taller_than_the_screen_print_whole(monkeypatch):
    text = ("Before\n\n| Key | Value |\n|-----|-------|\n"
            + "".join(f"| key{n} | {'x' * (n % 13)} |\n" for n in range(45))
            + "\n```text\n" + "".join(f"line {n}\n" for n in range(45)) + "```\n\nAfter")
    transcript, _, _ = stream_answer(monkeypatch, text, size=9)
    assert transcript == printed(Markdown(text, code_theme="monokai", hyperlinks=False))
    long_line = "很长的一行 " * 400
    transcript, _, _ = stream_answer(monkeypatch, long_line, markdown=False, size=11)
    assert transcript == printed(Text(long_line), soft=True)


def test_line_printed_while_streaming_appears_once(monkeypatch):
    note = (10, lambda render: render.line("A note"))
    transcript, _, _ = stream_answer(monkeypatch, "First part of the answer, then the rest.", between=note)
    assert transcript.splitlines() == ["Claude", "A note", "First part of the answer, then the rest."]
