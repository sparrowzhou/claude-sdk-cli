from contextlib import suppress
from dataclasses import dataclass, field
from math import isfinite
import os
from pathlib import Path
import re
import stat
import tomllib
import tempfile

import tomlkit

from .compat import is_link, lock, open_flags, owned_privately, windows

EFFORTS = ("default", "low", "medium", "high", "xhigh", "max")
POLICIES = ("read", "ask", "edit", "full")
MODELS = ("opus", "sonnet", "haiku")
SANDBOX_MODES = ("auto", "required", "off")
KEY_SOURCES = ("auto", "environment", "file")
CONFIG_VAR = "CLAUDE_SDK_CONFIG"


def model_name(value):
    if isinstance(value, str) and (value in MODELS or re.fullmatch(r"claude-[a-z0-9.-]+", value)):
        return value
    raise ValueError("Use opus, sonnet, haiku, or a full Claude model ID.")


def validate_skill_names(names):
    if not isinstance(names, list) or not all(
        isinstance(name, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) for name in names
    ):
        raise ValueError("Project skills must be listed explicitly by lowercase name.")


def budget_value(value):
    if isinstance(value, bool):
        raise ValueError("Budget must be a positive, finite number.")
    try:
        amount = float(value)
    except (ValueError, TypeError, OverflowError):
        amount = 0
    if not isfinite(amount) or amount <= 0:
        raise ValueError("Budget must be a positive, finite number.")
    return amount


def setting_path(value, name):
    """Return an absolute Path for a configured path, or None for the empty default."""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string.")
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{name} must be an absolute path or start with ~.")
    return path


def private_dir(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or is_link(info) or not owned_privately(info):
        raise ValueError(f"Directory must be private and owned by the current user: {path}")


def private_open(path, flags, mode="r"):
    if windows():
        # Windows has no O_NOFOLLOW, so refuse a symlink or junction before opening it.
        try:
            if is_link(os.lstat(path)):
                raise ValueError(f"File must be private and owned by the current user: {path}")
        except FileNotFoundError:
            pass
    fd = os.open(path, flags | open_flags(), 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or not owned_privately(info):
        os.close(fd)
        raise ValueError(f"File must be private and owned by the current user: {path}")
    return os.fdopen(fd, mode, encoding="utf-8")


def write_private_text(path, content, *, replace_existing=True):
    """Publish a complete UTF-8 file with private permissions on the same filesystem."""
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        with private_open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, "w") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if replace_existing:
            os.replace(staged, path)
        else:
            os.link(staged, path)


@dataclass(frozen=True)
class Paths:
    config: Path
    data: Path
    state: Path
    # Set with --config or CLAUDE_SDK_CONFIG, and [prompt] custom_prompt_file.
    config_file_override: Path | None = None
    prompt_file_override: Path | None = None

    @classmethod
    def discover(cls, config_file=None):
        home = Path.home()
        def xdg(name, default):
            value = Path(os.environ.get(name) or default)
            return value if value.is_absolute() else default
        config_file = config_file or os.environ.get(CONFIG_VAR) or None
        if config_file is not None:
            config_file = Path(config_file).expanduser()
            config_file = config_file if config_file.is_absolute() else Path.cwd() / config_file
        return cls(
            xdg("XDG_CONFIG_HOME", home / ".config") / "claude-sdk",
            xdg("XDG_DATA_HOME", home / ".local/share") / "claude-sdk",
            xdg("XDG_STATE_HOME", home / ".local/state") / "claude-sdk",
            config_file,
        )

    @property
    def config_file(self):
        return self.config_file_override or self.config / "config.toml"

    @property
    def engine(self):
        return self.data / "engine"

    @property
    def key(self):
        return self.config / "api_key"

    @property
    def system_prompt(self):
        return self.prompt_file_override or self.config / "system_prompt.md"

    def prepare(self):
        for path in (self.config, self.data, self.state, self.engine, self.state / "logs"):
            private_dir(path)


CONFIG_FIELDS = {
    "general": {"project_dir": "project_dir"},
    "auth": {"api_key_source": "api_key_source"},
    "model": {"name": "model", "effort": "effort"},
    "agent": {"permission_policy": "permissions", "max_budget_usd": "budget",
              "streaming": "streaming", "load_project_settings": "load_project_settings",
              "sandbox": "sandbox", "subprocess_isolation": "subprocess_isolation"},
    "ui": {name: name for name in ("color", "markdown", "show_tool_calls", "show_usage")},
    "prompt": {"custom_prompt_file": "prompt_file"},
    "history": {"enabled": "history", "persist_usage": "persist_usage"},
}


@dataclass
class Config:
    model: str = "opus"
    effort: str = "high"
    permissions: str = "ask"
    budget: float = 5.0
    streaming: bool = True
    load_project_settings: bool = False
    color: bool = True
    markdown: bool = True
    show_tool_calls: bool = True
    show_usage: bool = True
    history: bool = True
    persist_usage: bool = True
    mcp: dict = field(default_factory=dict)
    project_skills: dict = field(default_factory=dict)
    sandbox: str = "auto"
    subprocess_isolation: bool = True
    project_dir: str = ""
    api_key_source: str = "auto"
    prompt_file: str = ""
    # NO_COLOR or --no-color keeps color off whatever the setting says. Not saved.
    color_locked: bool = False


def load_config(paths):
    path = paths.config_file
    config = Config()
    if paths.config_file_override and not path.parent.is_dir():
        raise ValueError(f"The directory for the config file does not exist: {path.parent}")
    if not path.exists():
        defaults = {section: {key: getattr(config, attr) for key, attr in mapping.items()}
                    for section, mapping in CONFIG_FIELDS.items()}
        with suppress(FileExistsError):
            write_private_text(path, tomlkit.dumps(defaults), replace_existing=False)
    with private_open(path, os.O_RDONLY) as stream:
        try:
            document = tomllib.loads(stream.read())
        except tomllib.TOMLDecodeError:
            raise ValueError("Invalid TOML in config.toml.") from None

    for section, mapping in CONFIG_FIELDS.items():
        values = document.get(section, {})
        if not isinstance(values, dict):
            raise ValueError(f"[{section}] must be a TOML table.")
        for name, attr in mapping.items():
            if name not in values:
                continue
            value = values[name]
            if isinstance(getattr(config, attr), bool) and type(value) is not bool:
                raise ValueError(f"{section}.{name} must be a boolean.")
            setattr(config, attr, value)
    config.model = model_name(config.model)
    config.budget = budget_value(config.budget)
    if (config.effort not in EFFORTS or config.permissions not in POLICIES
            or config.sandbox not in SANDBOX_MODES):
        raise ValueError("Invalid effort, permission_policy, or sandbox value.")
    if config.api_key_source not in KEY_SOURCES:
        raise ValueError("auth.api_key_source must be auto, environment, or file.")
    setting_path(config.project_dir, "general.project_dir")
    setting_path(config.prompt_file, "prompt.custom_prompt_file")
    config.mcp = document.get("mcp", {})
    config.project_skills = document.get("project_skills", {})
    if not isinstance(config.mcp, dict) or not isinstance(config.project_skills, dict):
        raise ValueError("mcp and project_skills must be TOML tables.")
    for names in config.project_skills.values():
        validate_skill_names(names)
    return config


def save_setting(path, table, key, value):
    """Write one validated setting to config.toml, keeping comments and other entries."""
    with private_open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT, "r+") as guard:
        lock(guard)
        with private_open(path, os.O_RDONLY) as stream:
            document = tomlkit.parse(stream.read())
        section = document.get(table)
        if section is None:
            section = tomlkit.table()
            document[table] = section
        elif not isinstance(section, dict):
            raise ValueError(f"[{table}] must be a TOML table.")
        section[key] = value
        write_private_text(path, tomlkit.dumps(document))
