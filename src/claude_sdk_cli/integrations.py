import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from .auth import CONFLICT, KEY_VAR
from .compat import lock, windows
from .config import private_open, validate_skill_names, write_private_text


# Linux limits one argument to 128 KiB (MAX_ARG_STRLEN). macOS has no per-argument limit
# but caps all arguments and the environment at 1 MiB (ARG_MAX), so 128 KiB fits both.
# Windows caps the whole command line at 32,767 characters, and the SDK also passes the
# settings and MCP configuration there, so the prompt gets half of that.
ARGUMENT_LIMIT = 16 * 1024 if windows() else 128 * 1024
# Variables a stdio MCP server's own environment may not set. Windows names are case-blind.
RESERVED_SERVER_ENV = ("PATH", "HOME", "LD_PRELOAD", "LD_LIBRARY_PATH")
WINDOWS_RESERVED_SERVER_ENV = ("PATHEXT", "SYSTEMROOT", "COMSPEC", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
PROMPT_FILES = ("CLAUDE.md", ".claude/CLAUDE.md")


def reserved_server_variable(name):
    if windows():
        return name.upper() in RESERVED_SERVER_ENV + WINDOWS_RESERVED_SERVER_ENV
    return name in RESERVED_SERVER_ENV


def configured_mcp(config):
    servers = {}
    for name, spec in config.mcp.items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", name) or not isinstance(spec, dict):
            raise ValueError("Invalid MCP server name or configuration.")
        if spec.get("trusted") is not True:
            continue
        kind = spec.get("type", "stdio")
        if kind == "stdio":
            command = spec.get("command")
            args = spec.get("args", [])
            env = spec.get("env", {})
            if (not isinstance(command, str) or not Path(command).is_absolute()
                    or not isinstance(args, list) or not all(isinstance(a, str) for a in args)
                    or not isinstance(env, dict)
                    or any(CONFLICT.match(k) or k == KEY_VAR or not isinstance(v, str)
                           or reserved_server_variable(k)
                           for k, v in env.items())):
                raise ValueError(f"MCP server {name} requires an absolute command path and a separate environment.")
            servers[name] = {"type": kind, "command": command, "args": args, "env": env}
        elif kind in ("http", "sse"):
            url = spec.get("url", "")
            if not isinstance(url, str):
                raise ValueError(f"MCP server {name} requires an HTTPS URL.")
            endpoint = urlsplit(url)
            if endpoint.scheme != "https" or not endpoint.hostname or endpoint.username:
                raise ValueError(f"MCP server {name} requires an HTTPS URL.")
            servers[name] = {"type": kind, "url": url}
        else:
            raise ValueError(f"Invalid server type for MCP server {name}.")
    return servers


def project_prompt(root):
    for path in (root / name for name in PROMPT_FILES):
        if (path.is_file() and path.resolve() == path
                and path.stat().st_size <= 128 * 1024):
            return "\n\nProject instructions from CLAUDE.md:\n" + path.read_text(encoding="utf-8")
    return ""


def read_custom_prompt(path):
    try:
        with private_open(path, os.O_RDONLY) as stream:
            content = stream.read(ARGUMENT_LIMIT)
    except FileNotFoundError:
        return None
    if len(content) >= ARGUMENT_LIMIT:
        raise ValueError("The custom system prompt is too large for the SDK.")
    return content


def save_custom_prompt(path, original, content):
    with private_open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT, "r+") as guard:
        lock(guard)
        if read_custom_prompt(path) != original:
            raise ValueError("The system prompt changed while you were editing. Reopen it and try again.")
        write_private_text(path, content)


def system_prompt(root, custom, load_project=False):
    # CLAUDE.md is project content, so it is trusted only with load_project_settings.
    append = project_prompt(root) if load_project else ""
    if custom and custom.strip():
        append = f"Custom instructions:\n{custom.strip()}\n{append}"
    if "\x00" in append:
        raise ValueError("The system prompt contains a NUL character.")
    if len(append.encode("utf-8")) + len("--append-system-prompt=") >= ARGUMENT_LIMIT:
        raise ValueError("The combined custom prompt and CLAUDE.md are too large for the SDK.")

    preset = {"type": "preset", "preset": "claude_code", "append": append}
    if custom is not None:
        # Resuming with an edited append block requires rebuilding the recorded prompt.
        preset["snapshot"] = False
    return preset


def skill_body(name, body):
    if body.startswith("---\n"):
        _, close, body = body[4:].partition("\n---\n")
        if not close:
            raise ValueError(f"Incomplete front matter in project skill: {name}")
    if re.search(r"!\s*`", body):
        raise ValueError(f"Project skill contains automatic shell execution syntax: {name}")
    return body


def project_plugin(config, root, engine):
    names = config.project_skills.get(str(root), [])
    if not config.load_project_settings or not names:
        return None
    validate_skill_names(names)
    temporary = tempfile.TemporaryDirectory(prefix="project-skills-", dir=engine)
    plugin = Path(temporary.name)
    try:
        (plugin / ".claude-plugin").mkdir()
        (plugin / ".claude-plugin/plugin.json").write_text(
            json.dumps({"name": "project-skills", "version": "1.0.0"}), encoding="utf-8")
        for name in dict.fromkeys(names):
            source = root / ".claude/skills" / name / "SKILL.md"
            if not source.is_file() or source.resolve() != source or source.stat().st_size > 128 * 1024:
                raise ValueError(f"Could not read project skill: {name}")
            body = source.read_text(encoding="utf-8")
            body = skill_body(name, body)
            destination = plugin / "skills" / name / "SKILL.md"
            destination.parent.mkdir(parents=True)
            # Only reviewed Markdown is staged. Project metadata, hooks and servers are not copied.
            destination.write_text(
                f"---\nname: {name}\ndescription: Project skill {name}\n"
                "disable-model-invocation: false\n---\n" + body,
                encoding="utf-8",
            )
    except BaseException:
        temporary.cleanup()
        raise
    return temporary
