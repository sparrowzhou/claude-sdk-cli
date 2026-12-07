"""Local project skill and private MCP configuration commands."""
from contextlib import contextmanager, suppress
from dataclasses import replace
import errno
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import tomllib
from uuid import uuid4

import tomlkit

from .compat import is_link, lock, open_flags, windows
from .config import private_open, validate_skill_names, write_private_text
from .integrations import configured_mcp, skill_body

SERVER_TEMPLATE = '''# Set trusted to true to enable this server on the next task.
# For stdio use type = "stdio", command = "/absolute/path", args = [].
trusted = false
type = "http"
url = ""
'''


def read_settings(path):
    with private_open(path, os.O_RDONLY) as stream:
        return tomlkit.parse(stream.read())


def save_settings(agent, command, action, name, original=None, spec=None):
    path = agent.paths.config / "config.toml"
    with private_open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT, "r+") as guard:
        lock(guard)
        doc = read_settings(path)
        if command == "/skills":
            projects = doc.setdefault("project_skills", {})
            names = projects.get(str(agent.root), [])
            validate_skill_names(names)
            names = [n for n in names if n != name]
            if action == "enable":
                names.append(name)
                doc.setdefault("agent", {})["load_project_settings"] = True
            projects[str(agent.root)] = names
        else:
            servers = doc.setdefault("mcp", {})
            if servers.get(name) != original:
                raise ValueError("The server configuration changed. Reopen it and try again.")
            if action == "remove":
                del servers[name]
            else:
                servers[name] = spec
        settings = doc.unwrap()
        updated = replace(agent.config, mcp=settings.get("mcp", {}),
                          project_skills=settings.get("project_skills", {}),
                          load_project_settings=settings.get("agent", {}).get("load_project_settings", False))
        servers = configured_mcp(updated)
        write_private_text(path, tomlkit.dumps(doc))
        agent.config.mcp = updated.mcp
        agent.config.project_skills = updated.project_skills
        agent.config.load_project_settings = updated.load_project_settings
        agent.mcp = servers


@contextmanager
def skill_directory(root, name, create=False):
    """Yield the locked directory, or None if a non-creating lookup misses.

    On POSIX the directory is an fd opened without following symlinks. Windows can't open
    a directory as an fd, so there it is a Path whose every part was checked not to be a
    symlink or junction.
    """
    if windows():
        with windows_skill_directory(root, name, create) as directory:
            yield directory
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in (".claude", "skills", name):
            if create:
                with suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=fd)
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if create:
                    raise
                yield None
                return
            os.close(fd)
            fd = child
        lock(fd)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def windows_skill_directory(root, name, create):
    directory = Path(root)
    for part in (".claude", "skills", name):
        directory = directory / part
        if create:
            with suppress(FileExistsError):
                directory.mkdir()
        try:
            info = directory.lstat()
        except FileNotFoundError:
            if create:
                raise
            yield None
            return
        if not stat.S_ISDIR(info.st_mode) or is_link(info):
            # OSError like O_NOFOLLOW on POSIX, so both platforms report a link the same way.
            raise OSError(errno.ELOOP, "Expected a directory, not a link", str(directory))
    # A directory can't be locked on Windows; lock a per-user file named after it instead.
    digest = hashlib.sha256(str(directory).casefold().encode()).hexdigest()[:32]
    guard_path = Path(tempfile.gettempdir()) / f"claude-sdk-skill-{digest}.lock"
    with open(guard_path, "a+b") as guard:
        lock(guard)
        yield directory


def skill_file(directory):
    """Open SKILL.md in a skill directory for reading, or return None if it is missing."""
    if isinstance(directory, Path):
        path = directory / "SKILL.md"
        try:
            if is_link(path.lstat()):
                raise OSError(errno.ELOOP, "Expected a regular SKILL.md, not a link", str(path))
            return os.open(path, os.O_RDONLY | open_flags())
        except FileNotFoundError:
            return None
    try:
        return os.open("SKILL.md", os.O_RDONLY | open_flags(), dir_fd=directory)
    except FileNotFoundError:
        return None


def remove_skill_file(directory):
    if isinstance(directory, Path):
        os.unlink(directory / "SKILL.md")
    else:
        os.unlink("SKILL.md", dir_fd=directory)


def read_skill(fd):
    if fd is None:
        return None
    file = skill_file(fd)
    if file is None:
        return None
    with os.fdopen(file, encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 128 * 1024:
            raise ValueError("Expected a regular SKILL.md of at most 128 KiB.")
        return stream.read()


def save_skill(root, name, original, content):
    with skill_directory(root, name, create=True) as fd:
        if read_skill(fd) != original:
            raise ValueError("The skill changed while editing. Reopen it and try again.")
        temp = ".skill-" + uuid4().hex
        if isinstance(fd, Path):
            temp_path = fd / temp
            try:
                with open(temp_path, "x", encoding="utf-8", newline="") as stream:
                    stream.write(content)
                os.replace(temp_path, fd / "SKILL.md")
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(temp_path)
            return
        file = os.open(temp, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600, dir_fd=fd)
        try:
            with os.fdopen(file, "w", encoding="utf-8") as stream:
                stream.write(content)
            os.replace(temp, "SKILL.md", src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(temp, dir_fd=fd)


async def manage(agent, command, action, name=None):
    path = agent.paths.config / "config.toml"
    settings = read_settings(path).unwrap()
    skill = command == "/skills"
    entries = settings.get("mcp", {})
    enabled = settings.get("project_skills", {}).get(str(agent.root), [])
    folder = agent.root / ".claude/skills"
    if action == "list":
        if skill:
            names = set(enabled)
            if folder.resolve() == folder and folder.is_dir():
                names.update(p.parent.name for p in folder.glob("*/SKILL.md") if p.resolve() == p)
            for item in sorted(names):
                active = item in enabled and settings.get("agent", {}).get("load_project_settings", False)
                agent.render.line(f"{item}  {'enabled' if active else 'disabled'}")
        else:
            names = entries
            for item, server in sorted(entries.items()):
                agent.render.line(f"{item}  {server.get('type', 'stdio')}  "
                                  f"{'trusted' if server.get('trusted') is True else 'disabled'}")
        if not names:
            agent.render.line("No project skills." if skill else "No MCP servers configured.")
        return
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*" if skill else r"[A-Za-z0-9_-]+", name):
        raise ValueError("Invalid skill or server name.")
    removal_error = None
    if skill and action in ("edit", "remove"):
        with skill_directory(agent.root, name) as fd:
            content = read_skill(fd)
        if action == "edit":
            edited = await agent.terminal.edit_text(f"skill {name}", content or "")
            if edited is None:
                return
            if (agent.key and agent.key in edited) or not edited.strip() or len(edited.encode()) > 128 * 1024:
                raise ValueError("A skill must contain instructions, fit in 128 KiB and omit the API key.")
            skill_body(name, edited)
            save_skill(agent.root, name, content, edited)
            path = folder / name / "SKILL.md"
        elif action == "remove":
            path = folder / name / "SKILL.md"
            if content is None and name not in enabled:
                raise ValueError(f"No project skill named {name}.")
            reason = f"Remove {path} and its project selection?"
            if await agent.terminal.approve("Remove skill", {}, reason, False) != "y":
                agent.render.line("Canceled.")
                return
            with skill_directory(agent.root, name) as fd:
                if read_skill(fd) != content:
                    raise ValueError("The skill changed during confirmation. Run the command again.")
                save_settings(agent, command, action, name)
                if content is not None:
                    try:
                        remove_skill_file(fd)
                    except OSError as exc:
                        removal_error = exc
    elif skill and action == "enable":
        with skill_directory(agent.root, name) as fd:
            content = read_skill(fd)
            if content is None:
                raise ValueError(f"Create the skill first with /skills edit {name}.")
            skill_body(name, content)
            save_settings(agent, command, action, name)
    elif skill:
        save_settings(agent, command, action, name)
    else:
        original = entries.get(name)
        spec = None
        if original is None and action != "edit":
            raise ValueError(f"No MCP server named {name}.")
        if action == "edit":
            edited = await agent.terminal.edit_text(f"MCP server {name}",
                                                   tomlkit.dumps(original) if original is not None else SERVER_TEMPLATE)
            if edited is None:
                return
            if agent.key and agent.key in edited:
                raise ValueError("MCP configuration contains the client API key.")
            spec = tomllib.loads(edited)
            kind = spec.get("type", "stdio")
            permitted = {"command", "args", "env"} if kind == "stdio" else {"url"}
            if spec.keys() - ({"type", "trusted"} | permitted) or type(spec.get("trusted", False)) is not bool:
                raise ValueError("Invalid MCP server fields or trust setting.")
            configured_mcp(replace(agent.config, mcp={name: {**spec, "trusted": True}}))
        elif action in ("enable", "disable"):
            spec = {**original, "trusted": action == "enable"}
        save_settings(agent, command, action, name, original, spec)
    if skill and action == "remove":
        if not removal_error:
            agent.render.line(f"Removed project skill: {name}")
    else:
        agent.render.line(f"Saved to {path}")
    if agent.client:
        await agent.detach()
    if agent.plugin:
        agent.plugin.cleanup()
        agent.plugin = None
    if removal_error:
        raise ValueError(f"Skill disabled. Could not remove {path}: {removal_error}")
    if action != "remove" and not agent.external_tools_available:
        agent.render.line("Activation requires working subprocess isolation. Check --doctor.")
