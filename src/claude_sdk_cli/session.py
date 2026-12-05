from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
from time import time
from uuid import UUID

from claude_agent_sdk import get_session_info, list_sessions

from .config import private_dir, private_open


def session_id(raw):
    try:
        return str(UUID(raw))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Enter the full session UUID.") from None


def local_session(root, identifier):
    info = get_session_info(identifier, directory=str(root))
    if info is None or not info.cwd or Path(info.cwd).resolve() != root:
        return None
    return info


def local_sessions(root):
    return [
        info for info in list_sessions(directory=str(root), include_worktrees=False)
        if info.cwd and Path(info.cwd).resolve() == root
    ]


class SessionList:
    def __init__(self, root):
        self.root = root
        self._entries = None

    def entries(self, *, refresh=False):
        if refresh or not self._entries:
            self._entries = local_sessions(self.root)
        return self._entries

    def resolve(self, selector):
        selector = selector.strip()
        if selector.isascii() and selector.isdecimal():
            entries = self.entries()
            number = int(selector)
            if not 1 <= number <= len(entries):
                raise ValueError("Session number out of range. Run /resume to list sessions.")
            return entries[number - 1].session_id

        try:
            return session_id(selector)
        except ValueError:
            matches = [
                entry.session_id for entry in local_sessions(self.root)
                if session_title(entry).casefold() == selector.casefold()
            ]
            if len(matches) > 1:
                raise ValueError("More than one session has that title. Use its number or UUID.") from None
            if not matches:
                raise ValueError("Session not found. Run /resume to list sessions.") from None
            return matches[0]



def validate_session_title(title):
    if title and len(title.splitlines()) != 1:
        raise ValueError("Enter a session title on one line.")



@contextmanager
def lock_session(data, identifier):
    directory = data / "locks"
    private_dir(directory)
    with private_open(directory / session_id(identifier), os.O_RDWR | os.O_CREAT, "r+") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("This session is in use by another claude-sdk-cli process.") from None
        yield


def session_title(info):
    title = info.custom_title or info.summary or info.first_prompt or ""
    return " ".join(title.splitlines()).strip() or "Untitled"


def session_age(info):
    elapsed = max(0, int(time() - info.last_modified / 1000))
    for seconds, unit in ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second")):
        if elapsed >= seconds:
            count = elapsed // seconds
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"


def session_description(info):
    return f"{session_title(info)}  |  {session_age(info)}  |  {info.session_id}"
