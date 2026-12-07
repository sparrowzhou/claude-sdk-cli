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

from .compat import is_link, open_flags, owned_privately, windows

EFFORTS = ("default", "low", "medium", "high", "xhigh", "max")
POLICIES = ("read", "ask", "edit", "full")
MODELS = ("opus", "sonnet", "haiku")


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

    @classmethod
    def discover(cls):
        home = Path.home()
        def xdg(name, default):
            value = Path(os.environ.get(name) or default)
            return value if value.is_absolute() else default
        return cls(
            xdg("XDG_CONFIG_HOME", home / ".config") / "claude-sdk",
            xdg("XDG_DATA_HOME", home / ".local/share") / "claude-sdk",
            xdg("XDG_STATE_HOME", home / ".local/state") / "claude-sdk",
        )

    @property
    def engine(self):
        return self.data / "engine"

    @property
    def key(self):
        return self.config / "api_key"

    @property
    def system_prompt(self):
        return self.config / "system_prompt.md"

    def prepare(self):
        for path in (self.config, self.data, self.state, self.engine, self.state / "logs"):
            private_dir(path)


CONFIG_FIELDS = {
    "model": {"name": "model", "effort": "effort"},
    "agent": {"permission_policy": "permissions", "max_budget_usd": "budget",
              "streaming": "streaming", "load_project_settings": "load_project_settings",
              "sandbox": "sandbox"},
    "ui": {name: name for name in ("color", "markdown", "show_tool_calls", "show_usage")},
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


def load_config(paths):
    path = paths.config / "config.toml"
    config = Config()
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
            or config.sandbox not in ("auto", "required", "off")):
        raise ValueError("Invalid effort, permission_policy, or sandbox value.")
    config.mcp = document.get("mcp", {})
    config.project_skills = document.get("project_skills", {})
    if not isinstance(config.mcp, dict) or not isinstance(config.project_skills, dict):
        raise ValueError("mcp and project_skills must be TOML tables.")
    for names in config.project_skills.values():
        validate_skill_names(names)
    return config
