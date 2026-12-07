import os
from pathlib import Path
import re
import sys

from prompt_toolkit import PromptSession
from prompt_toolkit.application import run_in_terminal
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.enums import DEFAULT_BUFFER
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.patch_stdout import patch_stdout

from .attachments import CLIPBOARD, GLOB_CHARS, human_size
from .compat import windows
from .commands import CHOICES, FILTER_COMMANDS, FILTERS, HELP, SETTING_SECTIONS, enter_hint, matching_names
from . import settings
from .config import private_open
from .permissions import SECRET_DIRS, SECRET_NAMES
from .session import session_description, session_title


MAX_PATH_COMPLETIONS = 100


def path_completions(word, root):
    """Complete an @path word with entries relative to the project, or absolute and ~ paths."""
    prefix = word[1:]
    if prefix.startswith(("@", '"', "'")) or any(char in GLOB_CHARS for char in prefix):
        return
    if CLIPBOARD.startswith(prefix) and prefix:
        yield Completion("@" + CLIPBOARD, -len(word), display=CLIPBOARD,
                         display_meta="Image from the desktop clipboard")
    # Windows takes either separator, and the file system ignores case.
    name = re.split(r"[\\/]", prefix)[-1] if windows() else prefix.rpartition("/")[2]
    directory = prefix[:len(prefix) - len(name)]
    try:
        base = Path(directory).expanduser() if directory else Path()
        base = base if base.is_absolute() else root / base
        entries = sorted(os.scandir(base), key=lambda entry: entry.name)
    except (OSError, RuntimeError, ValueError):
        return
    shown = 0
    for entry in entries:
        matches = (entry.name.casefold().startswith(name.casefold()) if windows()
                   else entry.name.startswith(name))
        if not matches or (entry.name.startswith(".") and not name.startswith(".")):
            continue
        if ((entry.name.casefold() if windows() else entry.name) in SECRET_DIRS
                or any(Path(entry.name).match(p) for p in SECRET_NAMES)):
            continue
        try:
            folder = entry.is_dir()
            meta = "directory" if folder else human_size(entry.stat().st_size)
        except OSError:
            continue
        value = directory + entry.name + ("/" if folder else "")
        text = f'@"{value}"' if any(char.isspace() for char in value) else "@" + value
        yield Completion(text, -len(word), display=entry.name + ("/" if folder else ""), display_meta=meta)
        shown += 1
        if shown >= MAX_PATH_COMPLETIONS:
            return


class Commands(Completer):
    def __init__(self, sessions, root=None):
        self.sessions = sessions
        self.root = root

    def get_completions(self, document, complete_event):
        word = document.get_word_before_cursor(WORD=True)
        if self.root is not None and word.startswith("@"):
            yield from path_completions(word, self.root)
            return
        if "\n" in document.text or not document.is_cursor_at_the_end:
            return
        text = document.text_before_cursor.lstrip()
        if text and not text.startswith("/"):
            return
        head, pipe, tail = text.partition("|")
        fields = head.split(maxsplit=1)
        token = fields[0] if fields else ""
        names = matching_names(token, HELP)
        if pipe:
            prefix = tail.lstrip()
            if len(fields) == 1 and len(names) == 1 and names[0] in FILTER_COMMANDS:
                if not any(char.isspace() for char in prefix):
                    separator = "" if tail else " "
                    for method in matching_names(prefix, FILTERS):
                        yield Completion(separator + method + " ", -len(prefix), display=f"| {method}",
                                         display_meta=FILTERS[method])
            return
        if len(names) != 1 or (text == token and token != names[0]):
            for name in names:
                yield Completion(name, -len(text), display_meta=HELP[name])
            return
        command = names[0]
        argument = fields[1] if len(fields) == 2 else ""
        separator = " " if text == token else ""

        def option(value, description):
            display = f"{command} {value}"
            if command == token:
                return Completion(separator + value, -len(argument), display=display, display_meta=description)
            return Completion(display, -len(text), display=display, display_meta=description)

        if command in SETTING_SECTIONS:
            words = argument.split()
            current = "" if not argument or argument[-1].isspace() else words.pop()
            pairs = settings.options(words, SETTING_SECTIONS[command])
            if command == "/permissions" and not words:
                pairs = [*CHOICES[command].items(), *pairs]
            for value, description in pairs:
                if not value.startswith(current.lower()):
                    continue
                full = " ".join([command, *words, value])
                if command == token:
                    yield Completion(separator + value, -len(current), display=full, display_meta=description)
                else:
                    yield Completion(full, -len(text), display=full, display_meta=description)
            return
        choices = CHOICES.get(command)
        if command == "/resume":
            sessions = self.sessions()
            if sessions or argument:
                for number, info in enumerate(sessions, 1):
                    selector = str(number)
                    if not selector.startswith(argument):
                        if info.session_id.startswith(argument.lower()):
                            selector = info.session_id
                        elif not session_title(info).casefold().startswith(argument.casefold()):
                            continue
                    yield option(selector, session_description(info))
                return
        if choices is not None:
            if any(character.isspace() for character in argument):
                return
            for value in matching_names(argument, choices):
                yield option(value, choices[value])
        elif not text or text == command:
            yield Completion(command, -len(command), display_meta=HELP[command])


class SafeHistory(FileHistory):
    """Input history that is read from and saved to a private file only while enabled."""

    def __init__(self, path, clean, enabled=True):
        self.clean = clean
        self.enabled = enabled
        super().__init__(str(path))
        if enabled:
            self.create()

    def create(self):
        with private_open(self.filename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, "a"):
            pass

    def load_history_strings(self):
        if self.enabled:
            yield from super().load_history_strings()

    def store_string(self, string):
        if self.enabled:
            self.create()
            super().store_string(string)

    def append_string(self, string):
        super().append_string(self.clean(string))


class Terminal:
    def __init__(self, config, path, renderer, sessions, root=None):
        self.render = renderer
        self.interactive = sys.stdin.isatty() and sys.stdout.isatty()
        self.prompt = None
        self.approval_prompt = None
        self.history = None
        self.commands = None
        if not self.interactive:
            return
        keys = KeyBindings()
        commands = self.commands = Commands(sessions, root)

        def show_candidates(event, *, complete):
            buffer = event.current_buffer
            choices = list(commands.get_completions(buffer.document, CompleteEvent(completion_requested=True)))
            if len(choices) == 1 and complete:
                buffer.apply_completion(choices[0])
                if choices[0].text.startswith("@"):
                    return
            rows = [(choice.display_text, choice.display_meta_text) for choice in choices]
            hint = None if complete else enter_hint(buffer.text)
            if hint:
                rows.append(("<cr>", hint))
            if rows:
                width = max(len(label) for label, _ in rows)
                candidates = "\n".join(
                    f"{label:<{width}}  {description}" for label, description in rows
                )
            elif not complete:
                fields = buffer.text.strip().split(maxsplit=1)
                names = matching_names(fields[0], HELP) if fields else []
                if "|" in buffer.text:
                    candidates = "Use | include REGEX or | exclude REGEX."
                elif len(names) == 1:
                    candidates = f"{names[0]}  {HELP[names[0]]}"
                else:
                    candidates = "No matching commands."
            else:
                return
            run_in_terminal(lambda: self.render.line(candidates), render_cli_done=True)

        @keys.add("tab")
        def complete(event):
            show_candidates(event, complete=True)

        @keys.add("?")
        @keys.add("？")
        def contextual_help(event):
            buffer = event.current_buffer
            text = buffer.text.lstrip()
            if ("\n" not in buffer.text and buffer.document.is_cursor_at_the_end
                    and (not text or text.startswith("/"))):
                show_candidates(event, complete=False)
            else:
                buffer.insert_text(event.data)

        @keys.add("enter")
        def submit(event):
            event.current_buffer.validate_and_handle()

        @keys.add("escape", "enter")
        @keys.add("c-j")
        def newline(event):
            event.app.layout.get_buffer_by_name(DEFAULT_BUFFER).insert_text("\n")

        @keys.add("c-c")
        def cancel_input_or_exit(event):
            if event.current_buffer.text:
                event.current_buffer.reset()
            else:
                event.app.exit(exception=EOFError())

        @keys.add("c-d")
        def eof(event):
            buffer = event.app.current_buffer
            if buffer.text:
                buffer.delete()
            else:
                event.app.exit(exception=EOFError())

        depth = None if config.color else ColorDepth.DEPTH_1_BIT
        history = self.history = SafeHistory(path, renderer.clean, config.history)
        self.prompt = PromptSession(multiline=True, history=history, key_bindings=keys,
                                    color_depth=depth, prompt_continuation="  ")
        self.approval_prompt = PromptSession(color_depth=depth)

    def set_color(self, enabled):
        depth = None if enabled else ColorDepth.DEPTH_1_BIT
        for session in (self.prompt, self.approval_prompt):
            if session is not None:
                session.color_depth = depth

    def set_history(self, enabled):
        if self.history is not None:
            self.history.enabled = enabled

    def set_root(self, root):
        if self.commands is not None:
            self.commands.root = root

    async def read(self):
        if self.prompt:
            return await self.prompt.prompt_async("❯ ", handle_sigint=False)
        text = sys.stdin.readline()
        if not text:
            raise EOFError
        return text.rstrip("\n")

    async def edit_text(self, title, content):
        if self.prompt is None:
            raise ValueError("Editing requires an interactive terminal.")
        keys = KeyBindings()

        @keys.add("c-s")
        def save(event):
            event.current_buffer.validate_and_handle()

        editor = PromptSession(multiline=True, key_bindings=keys, color_depth=self.prompt.color_depth)
        self.render.line(f"Edit {title} · Enter adds a line · Ctrl+S saves · Ctrl+C cancels")
        try:
            return await editor.prompt_async("prompt> ", default=content, handle_sigint=False)
        except (EOFError, KeyboardInterrupt):
            self.render.line("Edit canceled.")
            return None

    async def approve(self, name, fields, reason, scope_label):
        self.render.stop_live()
        self.render.line(f"Approval required: {name}. {reason}", "yellow")
        detail = self.render.clean(self.render.tool_detail(name, fields))
        self.render.line(detail[:2000])
        if not self.approval_prompt:
            self.render.line("Tool denied because there is no interactive terminal.")
            return "n"
        choices = (f"[y] Allow once  [a] {self.render.clean(scope_label)}  [N] Deny" if scope_label
                   else "[y] Allow once  [N] Deny")
        try:
            with patch_stdout(raw=True):
                answer = await self.approval_prompt.prompt_async(f"{choices} ")
            return answer.strip().lower()
        except (KeyboardInterrupt, EOFError):
            return "n"

    async def confirm(self, question, default):
        """Ask a yes/no question. None means there is no interactive terminal to ask at."""
        if not self.approval_prompt:
            return None
        try:
            with patch_stdout(raw=True):
                answer = (await self.approval_prompt.prompt_async(question)).strip().lower()
        except (KeyboardInterrupt, EOFError):
            return False
        return default if not answer else answer in ("y", "yes")

    def clear(self):
        if self.prompt is not None:
            output = self.prompt.output
            output.erase_screen()
            output.cursor_goto(0, 0)
            output.flush()
