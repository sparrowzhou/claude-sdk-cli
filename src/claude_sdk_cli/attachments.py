"""Expand @path references in a message into attached text files and images."""

import base64
from dataclasses import dataclass, field
import glob
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from .compat import windows
from .permissions import windows_path_problem
from .renderer import API_KEY

MAX_FILES = 20
MAX_MATCHES = 1000
MAX_TEXT_FILE = 256 * 1024
MAX_TEXT_TOTAL = 512 * 1024
# Base64 grows data by a third; this keeps each image under the API's 5 MB image limit.
MAX_IMAGE = 3_750_000
MAX_IMAGE_TOTAL = 20 * 1024 * 1024
CLIPBOARD = "clipboard"
GLOB_CHARS = frozenset("*?[")
# Punctuation that usually ends a sentence rather than a file name: "see @notes.md." or "(@a.py)".
TRAILING = ".,;:!?)]}>。，；：！？）、"
# "@@" stays a literal "@". A reference is @path, @"path with spaces" or @'path', and an
# unquoted path may escape a space with a backslash, as terminals do when a file is dropped in.
# Saves the clipboard image as PNG and prints it as base64, so no binary crosses the pipe.
WINDOWS_CLIPBOARD = (
    "Add-Type -AssemblyName System.Windows.Forms, System.Drawing; "
    "$image = [System.Windows.Forms.Clipboard]::GetImage(); "
    "if ($image) { $stream = New-Object System.IO.MemoryStream; "
    "$image.Save($stream, [System.Drawing.Imaging.ImageFormat]::Png); "
    "[Console]::Out.Write([Convert]::ToBase64String($stream.ToArray())) }"
)
REFERENCE = re.compile(r"""(?<![\w@])@(?:(@)|"([^"\n]+)"|'([^'\n]+)'|((?:\\.|[^\s"'\\])+))""")
IMAGE_TYPES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


@dataclass
class Attachment:
    label: str
    size: int
    media_type: str = "text/plain"
    text: str = ""
    data: bytes = b""
    outside: bool = False

    @property
    def image(self):
        return self.media_type.startswith("image/")

    def blocks(self):
        if self.image:
            return [
                {"type": "text", "text": f'<image path="{self.label}">'},
                {"type": "image", "source": {
                    "type": "base64", "media_type": self.media_type,
                    "data": base64.b64encode(self.data).decode("ascii"),
                }},
            ]
        end = "" if self.text.endswith("\n") else "\n"
        return [{"type": "text", "text": f'<file path="{self.label}">\n{self.text}{end}</file>'}]


@dataclass
class Expansion:
    text: str
    attachments: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    wildcard: bool = False

    @property
    def outside(self):
        return any(item.outside for item in self.attachments)

    @property
    def needs_confirmation(self):
        return self.wildcard or bool(self.notes) or self.outside

    def prompt(self):
        if not self.attachments:
            return self.text
        content = [{"type": "text", "text": self.text}]
        for item in self.attachments:
            content.extend(item.blocks())
        return content

    def summary(self):
        files = sum(not item.image for item in self.attachments)
        images = len(self.attachments) - files
        parts = [f"{count} {name}{'s' if count != 1 else ''}"
                 for count, name in ((files, "file"), (images, "image")) if count]
        total = sum(item.size for item in self.attachments)
        lines = [f"Attaching {' and '.join(parts)} ({human_size(total)}):"]
        for item in self.attachments:
            where = " · outside the project" if item.outside else ""
            lines.append(f"  {item.label}  {human_size(item.size)}{where}")
        return "\n".join(lines)


def human_size(size):
    for unit in ("B", "KiB", "MiB"):
        if size < 1024 or unit == "MiB":
            return f"{size} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


def image_type(data):
    for magic, media_type in IMAGE_TYPES:
        if data.startswith(magic):
            return media_type
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def has_glob(value):
    return any(char in GLOB_CHARS for char in value)


def label(path, root):
    """The name shown and sent for a file: relative with forward slashes inside the project."""
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)


def git_ignored(root, names):
    """Return the names Git ignores in this project, or an empty set outside a repository."""
    if not names or not shutil.which("git"):
        return set()
    try:
        result = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(root), "check-ignore", "-z", "--stdin"],
            input="\0".join(names).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if result.returncode not in (0, 1):
        return set()
    return set(filter(None, result.stdout.decode(errors="surrogateescape").split("\0")))


def clipboard_image():
    """Read a PNG from the desktop clipboard of the machine this client runs on."""
    if windows():
        return windows_clipboard_image()
    if sys.platform == "darwin" and shutil.which("osascript"):
        command = ["osascript", "-e", "the clipboard as «class PNGf»"]
    elif os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        command = ["wl-paste", "--no-newline", "--type", "image/png"]
    elif os.environ.get("DISPLAY") and shutil.which("xclip"):
        command = ["xclip", "-selection", "clipboard", "-t", "image/png", "-o"]
    else:
        raise ValueError(
            "@clipboard needs a desktop session with wl-paste (Wayland) or xclip (X11). "
            "Over SSH, copy the image to this machine and attach it with @path."
        )
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Could not read the clipboard.") from None
    data = result.stdout
    if command[0] == "osascript":
        match = re.search(rb"\xc2\xabdata PNGf([0-9A-Fa-f]+)\xc2\xbb", data)
        data = bytes.fromhex(match.group(1).decode()) if match else b""
    if result.returncode or image_type(data) is None:
        raise ValueError("The clipboard has no image. Copy a screenshot first.")
    return data


def windows_clipboard_image():
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if not powershell:
        raise ValueError("@clipboard needs Windows PowerShell. Save the image and attach it with @path.")
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-STA", "-Command", WINDOWS_CLIPBOARD],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=20, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Could not read the clipboard.") from None
    try:
        data = base64.b64decode(result.stdout.strip(), validate=True)
    except ValueError:
        data = b""
    if result.returncode or image_type(data) is None:
        raise ValueError("The clipboard has no image. Copy a screenshot first.")
    return data


def separated(value):
    """Whether a reference names a path, not a bare word."""
    if windows():
        return "/" in value or "\\" in value or bool(os.path.splitdrive(value)[0])
    return "/" in value


class Expander:
    def __init__(self, root, policy, secret=""):
        self.root = root
        self.policy = policy
        self.secret = secret

    def expand(self, text):
        expansion = Expansion(text)
        pieces, position, seen = [], 0, set()
        for match in REFERENCE.finditer(text):
            pieces.append(text[position:match.start()])
            position = match.end()
            literal, double, single, bare = match.groups()
            if literal:
                pieces.append("@")
                continue
            pieces.append(match.group(0))
            if bare is not None:
                # On Windows a backslash separates folders; elsewhere it escapes a space.
                if not windows():
                    bare = re.sub(r"\\(.)", r"\1", bare)
                candidates = list(dict.fromkeys((bare, bare.rstrip(TRAILING))))
            else:
                candidates = [double or single]
            for item in self.reference(candidates, expansion):
                if item.label not in seen:
                    seen.add(item.label)
                    expansion.attachments.append(item)
        pieces.append(text[position:])
        expansion.text = "".join(pieces)
        self.check_limits(expansion.attachments)
        return expansion

    def reference(self, candidates, expansion):
        candidates = [value for value in candidates if value]
        for index, value in enumerate(candidates):
            # Windows drops a trailing dot, so "@notes.md." at the end of a sentence would
            # open notes.md under a name the policy refuses; try it without the dot instead.
            if windows() and index < len(candidates) - 1 and windows_path_problem(value):
                continue
            if value == CLIPBOARD:
                data = clipboard_image()
                if len(data) > MAX_IMAGE:
                    raise ValueError(f"The clipboard image is {human_size(len(data))}; "
                                     f"the limit is {human_size(MAX_IMAGE)}.")
                return [Attachment(CLIPBOARD, len(data), image_type(data), data=data)]
            path = self.path(value)
            if path is not None and os.path.lexists(path):
                return [self.load(path, value, explicit=True)]
        # Prefer the pattern without trailing punctuation: "@src/*.py?" means src/*.py.
        for value in reversed(candidates):
            if has_glob(value):
                expansion.wildcard = True
                return self.wildcard(value, expansion)
        if not candidates:
            return []
        value = candidates[-1]
        if separated(value) or value.startswith("~"):
            raise ValueError(f"@{value}: no such file.")
        if "." in value.strip("."):
            expansion.notes.append(f"@{value} matches no file and is sent as text.")
        return []

    def path(self, value):
        try:
            path = Path(value).expanduser()
        except RuntimeError:
            return None
        return path if path.is_absolute() else self.root / path

    def wildcard(self, pattern, expansion):
        decision = self.policy.decide("Glob", {"pattern": pattern})
        if decision.action != "allow":
            if (pattern.startswith(("/", "~", "\\")) or ".." in Path(pattern).parts
                    or (windows() and os.path.splitdrive(pattern)[0])):
                raise ValueError(f"@{pattern}: wildcards work only inside the project.")
            raise ValueError(f"@{pattern}: {decision.reason}")
        names = []
        for name in glob.iglob(pattern, root_dir=self.root, recursive=True):
            name = name.replace(os.sep, "/")
            if (self.root / name).is_file():
                names.append(name)
                if len(names) > MAX_MATCHES:
                    raise ValueError(f"@{pattern} matches more than {MAX_MATCHES} files. Use a narrower pattern.")
        ignored = git_ignored(self.root, names)
        names = sorted(name for name in names if name not in ignored)
        if not names:
            raise ValueError(f"@{pattern} matches no files.")
        if len(names) > MAX_FILES:
            raise ValueError(
                f"@{pattern} matches {len(names)} files; at most {MAX_FILES} can be attached. "
                "Use a narrower pattern."
            )
        attached, skipped = [], []
        for name in names:
            try:
                attached.append(self.load(self.root / name, name, explicit=False))
            except ValueError as exc:
                skipped.append(f"{name} ({exc})")
        if skipped:
            expansion.notes.append(f"@{pattern} skipped " + "; ".join(skipped) + ".")
        if not attached:
            raise ValueError(f"@{pattern} matched no attachable files.")
        return attached

    def load(self, path, value, *, explicit):
        """Read one file the way the Read tool would be allowed to, or raise ValueError."""
        def refuse(reason):
            raise ValueError(f"@{value}: {reason}." if explicit else reason)

        if path.is_dir():
            base = value.rstrip("/\\" if windows() else "/")
            refuse(f"is a directory; use @{base}/* or @{base}/**/* to attach the files in it")
        decision = self.policy.decide("Read", {"file_path": str(path)})
        if decision.action == "deny":
            refuse(decision.reason.rstrip(".").lower()
                   if not explicit else decision.reason.rstrip("."))
        try:
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError):
            refuse("cannot be resolved")
        outside = not resolved.is_relative_to(self.root)
        if outside and not explicit:
            refuse("links outside the project")
        if not resolved.is_file():
            refuse("is not a regular file")
        try:
            size = resolved.stat().st_size
            with open(resolved, "rb") as stream:
                data = stream.read(max(MAX_IMAGE, MAX_TEXT_FILE) + 1)
        except OSError as exc:
            refuse(f"cannot be read ({exc.strerror or exc})")
        shown = str(resolved) if outside else label(path, self.root)
        media_type = image_type(data)
        if media_type:
            if size > MAX_IMAGE:
                refuse(f"image is {human_size(size)}, over the {human_size(MAX_IMAGE)} limit")
            return Attachment(shown, size, media_type, data=data, outside=outside)
        if size > MAX_TEXT_FILE:
            refuse(f"file is {human_size(size)}, over the {human_size(MAX_TEXT_FILE)} limit")
        try:
            if b"\0" in data:
                raise UnicodeError
            content = data.decode("utf-8-sig")
        except UnicodeError:
            refuse("binary file; only UTF-8 text and PNG, JPEG, GIF or WebP images can be attached")
        if (self.secret and self.secret in content) or API_KEY.search(content):
            refuse("contains an Anthropic API key")
        return Attachment(shown, size, text=content, outside=outside)

    @staticmethod
    def check_limits(attachments):
        if len(attachments) > MAX_FILES:
            raise ValueError(f"A message can attach at most {MAX_FILES} files; this one has {len(attachments)}.")
        text = sum(item.size for item in attachments if not item.image)
        if text > MAX_TEXT_TOTAL:
            raise ValueError(f"Attached text totals {human_size(text)}; the limit is {human_size(MAX_TEXT_TOTAL)}.")
        images = sum(item.size for item in attachments if item.image)
        if images > MAX_IMAGE_TOTAL:
            raise ValueError(f"Attached images total {human_size(images)}; the limit is {human_size(MAX_IMAGE_TOTAL)}.")


async def prepare(text, agent, terminal):
    """Return the prompt to send for text, or None if the user chose not to send it."""
    expansion = Expander(agent.root, agent.permission, agent.key).expand(text)
    render = agent.render
    for note in expansion.notes:
        render.line(note, "yellow")
    if expansion.attachments:
        render.line(expansion.summary(), "dim")
    if expansion.needs_confirmation:
        outside = expansion.outside
        answer = await terminal.confirm("Send? [y/N] " if outside else "Send? [Y/n] ", default=not outside)
        if answer is None and outside:
            render.line("Files outside the project can be attached only at an interactive terminal.", "red")
            return None
        if answer is False:
            render.line("Message not sent.")
            return None
    return expansion.prompt()
