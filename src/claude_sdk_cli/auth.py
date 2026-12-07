from contextlib import contextmanager
from importlib.metadata import files
import os
from pathlib import Path
import re
import sys

from .compat import windows
from .config import CONFIG_VAR, private_open, write_private_text

KEY_VAR = "CLAUDE_SDK_API_KEY"
AMBIENT = frozenset("""
HOME USER LOGNAME PATH SHELL TERM TERMINFO TERMINFO_DIRS COLORTERM LANG LANGUAGE
LC_ALL LC_CTYPE LC_MESSAGES LC_COLLATE LC_MONETARY LC_NUMERIC LC_TIME
TMUX TMUX_PANE SSH_TTY COLUMNS LINES TMPDIR NO_COLOR
XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_CACHE_HOME XDG_RUNTIME_DIR
""".split())
# Windows programs, the engine and its shells included, need these to start and find the
# user's folders. os.environ spells every name in capitals on Windows.
WINDOWS_AMBIENT = frozenset("""
SYSTEMROOT WINDIR SYSTEMDRIVE COMSPEC PATHEXT TEMP TMP USERPROFILE HOMEDRIVE HOMEPATH
APPDATA LOCALAPPDATA PROGRAMDATA ALLUSERSPROFILE PUBLIC PROGRAMFILES PROGRAMFILES(X86)
PROGRAMW6432 COMMONPROGRAMFILES COMMONPROGRAMFILES(X86) COMMONPROGRAMW6432
USERNAME USERDOMAIN COMPUTERNAME OS PROCESSOR_ARCHITECTURE PROCESSOR_IDENTIFIER
NUMBER_OF_PROCESSORS PSMODULEPATH WT_SESSION TERM_PROGRAM
CLAUDE_CODE_GIT_BASH_PATH
""".split())
CONFLICT = re.compile(r"^(ANTHROPIC|CLAUDE|AWS_|GOOGLE_|GCLOUD_|AZURE_|VERTEX_|BEDROCK_|"
                      r"HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|NODE_|SSL_CERT|CURL_CA|BASH_ENV|ENV$)", re.I)


class AuthError(ValueError):
    pass


def ambient():
    return AMBIENT | WINDOWS_AMBIENT if windows() else AMBIENT


def conflicts(environment):
    kept = ambient()
    return sorted(name for name in environment
                  if name not in (KEY_VAR, CONFIG_VAR) and name not in kept and CONFLICT.match(name))


def validate_key(raw):
    key = raw.strip()
    if key.startswith("\x1b[200~") and key.endswith("\x1b[201~"):
        key = key[6:-6].strip()
    if not key:
        raise AuthError("Enter the complete API key from the Anthropic Console.")
    if (not re.fullmatch(r"[!-~]{1,4096}", key)
            or key.startswith(("ANTHROPIC_API_KEY=", f"{KEY_VAR}=", "'", '"'))):
        raise AuthError("Paste the API key on one line without quotes or a variable name.")
    return key


def read_key(paths, environment, source="auto"):
    """Read the key from the sources that auth.api_key_source allows, in order."""
    if source != "file" and KEY_VAR in environment:
        return validate_key(environment[KEY_VAR]), "environment"
    if source == "environment":
        return None, "not configured"
    try:
        with private_open(paths.key, os.O_RDONLY) as stream:
            return validate_key(stream.read(4098)), "saved file"
    except FileNotFoundError:
        return None, "not configured"


def get_key(paths, preference="auto"):
    key, source = read_key(paths, os.environ, preference)
    if key:
        return key, source
    if preference == "environment":
        raise AuthError(f"auth.api_key_source is environment, but {KEY_VAR} is not set.")
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise AuthError("API key missing. Set CLAUDE_SDK_API_KEY or start claude-sdk-cli in a terminal.")
    try:
        raw = input("Anthropic API key: ")
        try:
            key = validate_key(raw)
        except AuthError as exc:
            raise AuthError(f"Invalid input: {exc}") from None
        save = input("Save the API key? [y/N] ").strip().lower() == "y"
    except EOFError:
        raise AuthError("API key setup canceled. Input closed.") from None
    if not save:
        print("Using the key for this run.")
        return key, "this run"

    try:
        write_private_text(paths.key, key + "\n", replace_existing=False)
    except FileExistsError:
        raise AuthError(f"Could not save the API key. {paths.key} already exists.") from None
    except OSError as exc:
        raise AuthError(f"Could not save the API key to {paths.key}: {exc.strerror or type(exc).__name__}.") from None
    print(f"Saved to {paths.key}")
    return key, "saved file"


@contextmanager
def isolated_process(engine):
    # The SDK merges options.env over os.environ and its session helpers read
    # CLAUDE_CONFIG_DIR from the process. Limit both code paths in this CLI process.
    previous = dict(os.environ)
    kept = ambient()
    clean = {name: value for name, value in previous.items() if name in kept}
    clean["CLAUDE_CONFIG_DIR"] = str(engine)
    old_umask = os.umask(0o077)
    try:
        os.environ.clear()
        os.environ.update(clean)
        yield
    finally:
        os.environ.clear()
        os.environ.update(previous)
        os.umask(old_umask)


def engine_env(paths, key, *, scrub_subprocess_env):
    env = {
        "CLAUDE_CONFIG_DIR": str(paths.engine),
        "ANTHROPIC_API_KEY": key,
        "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
        "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1" if scrub_subprocess_env else "0",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_GLOB_HIDDEN": "false",
    }
    # On Windows the engine finds Git Bash itself, or runs commands in PowerShell.
    if not windows():
        env["SHELL"] = "/bin/bash"
    return env


def engine_name():
    return "claude.exe" if windows() else "claude"


def bundled_engine():
    name = engine_name()
    for item in files("claude-agent-sdk") or ():
        if tuple(item.parts[-2:]) == ("_bundled", name):
            path = Path(item.locate())
            if path.is_file() and os.access(path, os.X_OK):
                return path
    raise RuntimeError("The Claude Agent SDK installation is missing its executable Claude engine.")
