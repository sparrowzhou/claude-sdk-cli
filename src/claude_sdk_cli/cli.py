import argparse
import asyncio
from importlib.metadata import version
import logging
import os
from pathlib import Path
import shutil
import stat
import sys
import tomllib

from claude_agent_sdk import ClaudeSDKError

from .agent import Agent, macos, native_windows, sandbox_available
from .auth import AuthError, bundled_engine, conflicts, get_key, isolated_process, read_key
from .commands import dispatch
from .compat import enable_virtual_terminal, is_link
from .config import CONFIG_VAR, EFFORTS, KEY_SOURCES, Paths, load_config, model_name, setting_path
from . import maintenance
from .renderer import Renderer, clean_text
from .terminal import Terminal
from .usage import Usage


def arguments(argv):
    parser = argparse.ArgumentParser(prog="claude-sdk-cli", description="Terminal client for the Claude Agent SDK")
    parser.add_argument("--model", metavar="MODEL", help="opus, sonnet, haiku, or a full Claude model ID")
    parser.add_argument("--effort", choices=EFFORTS, help="reasoning effort")
    parser.add_argument("--cwd", type=Path,
                        help="project directory (default: [general] project_dir, else the current directory)")
    parser.add_argument("--config", type=Path, metavar="PATH",
                        help=f"config file to use instead of ~/.config/claude-sdk/config.toml (or set {CONFIG_VAR})")
    parser.add_argument("--api-key-source", choices=KEY_SOURCES,
                        help="where to read the API key for this launch (default: [auth] api_key_source)")
    parser.add_argument("--resume", metavar="SESSION", help="resume a session by number, title, or UUID")
    parser.add_argument("--no-color", action="store_true", help="disable color")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--doctor", action="store_true", help="check local configuration without API calls")
    action.add_argument("--update", action="store_true",
                        help="upgrade this client with the installer from GitHub (default: latest main)")
    action.add_argument("--uninstall", action="store_true",
                        help="remove this client, then ask whether to delete its saved data")
    parser.add_argument("--ref", metavar="REF", help="with --update: branch, tag, or commit to install")
    parser.add_argument("--purge", action="store_true",
                        help="with --uninstall: also delete config, API key file, sessions, and usage data")
    parser.add_argument("--yes", action="store_true",
                        help="with --uninstall: don't ask; keeps saved data unless --purge is given")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('claude-sdk-cli')}")
    args = parser.parse_args(argv)
    if args.ref is not None and not args.update:
        parser.error("--ref requires --update")
    if (args.purge or args.yes) and not args.uninstall:
        parser.error("--purge and --yes require --uninstall")
    return args


def configured_key_source(paths):
    """Read auth.api_key_source without creating or changing config.toml."""
    try:
        with open(paths.config_file, "rb") as stream:
            value = tomllib.load(stream).get("auth", {}).get("api_key_source", "auto")
    except (OSError, ValueError, AttributeError):
        return "auto"
    return value if value in KEY_SOURCES else "auto"


def doctor(paths):
    if native_windows() and hasattr(sys.stdout, "reconfigure"):
        # Piped output on Windows uses the ANSI code page, which may lack a character in
        # a path; show a replacement instead of failing the check.
        sys.stdout.reconfigure(errors="replace")
    print(f"Python {sys.version.split()[0]} · Claude Agent SDK {version('claude-agent-sdk')}")
    encoding = sys.stdout.encoding or "unknown"
    print(f"Terminal encoding: {encoding}")
    for target in (paths.config, paths.config_file, paths.key, paths.data,
                   paths.engine, paths.state, paths.state / "logs"):
        try:
            info = target.lstat()
        except FileNotFoundError:
            print(f"{target}: missing")
            continue
        if native_windows():
            # Windows keeps access in ACLs, and a profile folder is private to its user.
            print(f"{target} · {'link, not used' if is_link(info) else 'in your user profile'}")
            continue
        acceptable = not stat.S_ISLNK(info.st_mode) and not info.st_mode & 0o077 and info.st_uid == os.getuid()
        print(f"{target} · {stat.S_IMODE(info.st_mode):04o} · {'private' if acceptable else 'check permissions and ownership'}")
    try:
        preference = configured_key_source(paths)
        _, source = read_key(paths, os.environ, preference)
        print(f"API key: {source} (api_key_source {preference}). Local check only.")
    except (ValueError, OSError):
        print("API key: check file permissions or key format.")
    print(maintenance.command_on_path())
    names = conflicts(os.environ)
    print("Conflicting variables isolated: " + (", ".join(names) if names else "none"))
    try:
        print(f"SDK engine: {bundled_engine()}")
    except RuntimeError as exc:
        print(f"SDK engine: {exc}")
        return 1
    if native_windows():
        print(f"Windows shell for Bash: {git_bash() or 'Git Bash not found, commands run in PowerShell'}")
        print("Native Windows has no sandbox. Bash, PowerShell, skills, and MCP are available, "
              "and each call asks for approval. Use WSL 2 for the Linux sandbox.")
        return 0
    isolated = sandbox_available()
    if macos():
        missing = "sandbox-exec is missing, or this client already runs inside a sandbox"
        print(f"macOS subprocess isolation (Seatbelt): {'available' if isolated else missing}")
    else:
        print(f"Linux subprocess isolation: {'available' if isolated else 'missing bubblewrap, socat, or usable namespaces'}")
    if not isolated:
        print("File tools are available. Bash, skills, and MCP are disabled.")
    return 0


def git_bash():
    """The Git Bash that Claude Code on Windows runs Bash commands in, if it can find one."""
    configured = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if configured:
        return configured if Path(configured).is_file() else None
    git = shutil.which("git")
    if git:
        for candidate in (Path(git).parent.parent / "bin/bash.exe", Path(git).parent / "bash.exe"):
            if candidate.is_file():
                return str(candidate)
    return None


async def run(args, config, paths, root, key, source, engine):
    from .attachments import prepare

    render = Renderer(config, key)
    terminal = Terminal(config, paths.data / "history", render, lambda: agent.sessions.entries(), root)
    usage = Usage(paths.data / "usage.jsonl", config.persist_usage)
    agent = Agent(config, paths, root, key, source, engine, render, terminal, usage)
    try:
        if args.resume:
            await agent.resume(args.resume)
        agent.status()
        if args.resume:
            agent.show_history()
        render.line("Press ? or Tab for commands. Use /help for shortcuts.")
        while True:
            try:
                text = await terminal.read()
            except EOFError:
                return 0
            if not text.strip():
                continue
            if key in text:
                render.line("Input contains an API key and was blocked.", "red")
                continue
            try:
                if text.lstrip().startswith("/"):
                    if not await dispatch(text, agent, terminal):
                        return 0
                else:
                    prompt = await prepare(text, agent, terminal)
                    if prompt is not None:
                        await agent.turn(prompt)
            except AuthError:
                raise
            except (ValueError, RuntimeError, OSError, ClaudeSDKError) as exc:
                render.line(render.clean(exc)[:700], "red")
    finally:
        await agent.close()


def main(argv=None):
    args = arguments(argv)
    try:
        paths = Paths.discover(args.config)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if args.doctor:
        return doctor(paths)
    if args.update:
        return maintenance.update(args.ref)
    if args.uninstall:
        return maintenance.uninstall(paths, purge=args.purge, assume_yes=args.yes)
    key = ""
    try:
        paths.prepare()
        config = load_config(paths)
        project = args.cwd.expanduser() if args.cwd else setting_path(config.project_dir, "general.project_dir")
        root = (project or Path.cwd()).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("The project path must be a directory.")
        if args.model:
            config.model = model_name(args.model)
        if args.effort:
            config.effort = args.effort
        if args.api_key_source:
            config.api_key_source = args.api_key_source
        config.color_locked = args.no_color or "NO_COLOR" in os.environ
        config.color = config.color and not config.color_locked
        if not all((stream.encoding or "").lower().replace("-", "") == "utf8"
                   for stream in (sys.stdin, sys.stdout)):
            if native_windows():
                raise ValueError("A UTF-8 terminal is required. Restart with PYTHONUTF8=1 set.")
            locale_name = "en_US.UTF-8" if macos() else "C.UTF-8"
            raise ValueError(f"A UTF-8 terminal is required. Restart with LANG={locale_name}.")
        enable_virtual_terminal()
        engine = bundled_engine()
        key, source = get_key(paths, config.api_key_source)
        # SDK exceptions and subprocess diagnostics are shown through the redacting renderer.
        sdk_log = logging.getLogger("claude_agent_sdk")
        previous_level = sdk_log.level
        try:
            sdk_log.setLevel(logging.CRITICAL + 1)
            with isolated_process(paths.engine):
                return asyncio.run(run(args, config, paths, root, key, source, engine))
        finally:
            sdk_log.setLevel(previous_level)
    except (AuthError, ValueError, RuntimeError, OSError, EOFError, ClaudeSDKError) as exc:
        print("Error: " + clean_text(exc, key)[:700], file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
