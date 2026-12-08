"""The /config command: change any setting that /status shows, and optionally save it."""
from dataclasses import dataclass
from pathlib import Path
import shlex

from .compat import windows
from .config import EFFORTS, KEY_SOURCES, POLICIES, SANDBOX_MODES, budget_value, model_name, save_setting

BOOLEAN = {"on": True, "true": True, "yes": True, "off": False, "false": False, "no": False}
SAVE = "save"
DEFAULT = "default"


@dataclass(frozen=True)
class Setting:
    section: str
    key: str
    description: str
    table: str = ""
    name: str = ""
    kind: str = "fixed"
    choices: tuple = ()
    startup: bool = False

    @property
    def fixed(self):
        return self.kind == "fixed"

    def values(self):
        if self.kind == "bool":
            return ("on", "off")
        if self.kind == "path":
            return (DEFAULT,)
        return self.choices


SETTINGS = (
    Setting("status", "project", "Project directory: a path, or default for the launch directory",
            "general", "project_dir", "path"),
    Setting("status", "config-file", "Chosen at launch with --config PATH or the CLAUDE_SDK_CONFIG variable"),
    Setting("status", "api-key-source", "Where the API key comes from: auto, environment, or file",
            "auth", "api_key_source", "choice", KEY_SOURCES, startup=True),
    Setting("status", "sdk-auth-source", "Reported by the SDK after it connects; the client only allows its API key"),
    Setting("status", "streaming", "Stream answers as they arrive", "agent", "streaming", "bool"),
    Setting("status", "color", "Use color in output", "ui", "color", "bool"),
    Setting("status", "markdown", "Render answers as Markdown", "ui", "markdown", "bool"),
    Setting("status", "show-tool-calls", "Show tool calls and results", "ui", "show_tool_calls", "bool"),
    Setting("model", "name", "Model: opus, sonnet, haiku, or a full Claude model ID",
            "model", "name", "model", ("opus", "sonnet", "haiku")),
    Setting("model", "resolved-model", "The model ID the API used for name; change name instead"),
    Setting("effort", "level", "Reasoning effort", "model", "effort", "choice", EFFORTS),
    Setting("permissions", "policy", "Tool approval policy", "agent", "permission_policy", "choice", POLICIES),
    Setting("permissions", "mode", "Set by /plan; leave plan mode by choosing a policy"),
    Setting("permissions", "sandbox", "Bash sandbox: auto, required, or off",
            "agent", "sandbox", "choice", SANDBOX_MODES),
    Setting("permissions", "bash-sandbox", "Shortcut for sandbox: on means required, off means off",
            "agent", "sandbox", "bool"),
    Setting("permissions", "subprocess-isolation",
            "Allow Bash, skills, and MCP when isolation is available; off disables them",
            "agent", "subprocess_isolation", "bool"),
    Setting("permissions", "load-project-settings", "Load enabled project skills",
            "agent", "load_project_settings", "bool"),
    Setting("skills", "enabled", "Change with /skills enable NAME or /skills disable NAME, which save"),
    Setting("mcp", "servers", "Change with /mcp edit, enable, disable, or remove NAME, which save"),
    Setting("budget", "max-usd", "Spending limit per connection in USD", "agent", "max_budget_usd", "number"),
    Setting("budget", "scope", "The SDK applies the budget to each connection"),
    Setting("prompt", "preset", "The SDK offers only the claude_code preset; add instructions with /prompt edit"),
    Setting("prompt", "custom-prompt-file", "Custom system prompt file: a path, or default",
            "prompt", "custom_prompt_file", "path"),
    Setting("sessions", "input-history", "Save input history between launches", "history", "enabled", "bool"),
    Setting("resume", "session-id", "Change with /resume, /new, or /branch"),
    Setting("usage", "show-usage", "Show token and cost usage after each answer", "ui", "show_usage", "bool"),
    Setting("usage", "persist-usage", "Keep usage records between launches", "history", "persist_usage", "bool"),
)
BY_KEY = {setting.key: setting for setting in SETTINGS}
SECTIONS = tuple(dict.fromkeys(setting.section for setting in SETTINGS))
CHANGEABLE = {setting.key: setting.description for setting in SETTINGS if not setting.fixed}


def options(words, section=None):
    """Return (value, description) pairs for the word after these /config words."""
    if section is None and words and words[0].lower() in SECTIONS:
        section, words = words[0].lower(), words[1:]
    if not words:
        return [(setting.key, setting.description) for setting in SETTINGS
                if not setting.fixed and section in (None, setting.section)]
    try:
        setting = BY_KEY[prefixed(words[0], [entry.key for entry in SETTINGS
                                             if section in (None, entry.section)], "setting")]
    except ValueError:
        return []
    if setting.fixed:
        return []
    if len(words) == 1:
        if setting.kind == "path":
            return [(DEFAULT, "Use the default location")]
        return [(value, f"Set {setting.key} to {value}") for value in setting.values()]
    if len(words) == 2:
        return [(SAVE, "Also save it to config.toml")]
    return []


def split_words(value):
    try:
        lexer = shlex.shlex(value or "", posix=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        if windows():
            # A backslash separates folders in a Windows path, so it escapes nothing.
            lexer.escape = ""
        return list(lexer)
    except ValueError as exc:
        raise ValueError(f"Invalid quoting: {exc}") from None


def prefixed(word, names, kind):
    word = word.lower()
    if word in names:
        return word
    matches = [name for name in names if name.startswith(word)]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ValueError(f"Ambiguous {kind} {word}: {', '.join(matches)}")
    raise ValueError(f"Unknown {kind} {word}. Use /config to list settings.")


def parse(value):
    """Return (setting or None, value or None, save) from /config arguments."""
    words = split_words(value)
    if not words:
        return None, None, False
    if words[0].lower() in SECTIONS and len(words) > 1:
        section = words.pop(0).lower()
        keys = [setting.key for setting in SETTINGS if setting.section == section]
        setting = BY_KEY[prefixed(words[0], keys, "setting")]
    else:
        setting = BY_KEY[prefixed(words[0], list(BY_KEY), "setting")]
    words = words[1:]
    save = bool(words) and words[-1].lower() == SAVE
    if save:
        words = words[:-1]
    if len(words) > 1:
        raise ValueError("Use /config SETTING [VALUE] [save]. Quote paths that contain spaces.")
    if save and not words:
        raise ValueError(f"Give a value to save, for example /config {setting.key} VALUE save.")
    raw = words[0] if words else None
    if raw is None:
        return setting, None, False
    if setting.fixed:
        raise ValueError(f"{setting.key} can't be set here. {setting.description}.")
    return setting, convert(setting, raw), save


def convert(setting, raw):
    if setting.kind == "bool":
        try:
            return BOOLEAN[prefixed(raw, list(BOOLEAN), "value")]
        except ValueError:
            raise ValueError(f"{setting.key} must be on or off.") from None
    if setting.kind == "choice":
        try:
            return prefixed(raw, list(setting.choices), "value")
        except ValueError:
            raise ValueError(f"{setting.key} must be one of: {', '.join(setting.choices)}.") from None
    if setting.kind == "model":
        matches = [choice for choice in setting.choices if choice.startswith(raw.lower())]
        return model_name(matches[0] if len(matches) == 1 else raw)
    if setting.kind == "number":
        return budget_value(raw)
    if raw.lower() == DEFAULT:
        return ""
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{setting.key} must be an absolute path, a path starting with ~, or default.")
    return str(path)


def shown(agent, setting):
    """The value /status shows for a setting."""
    for line in agent.running_config().splitlines():
        if line.startswith(f" {setting.key} "):
            return line[len(setting.key) + 2:]
        if setting.key == "servers" and line == "mcp":
            return "see /mcp list"
    return "none"


def stored(setting, value):
    """The config.toml value for a parsed value."""
    if setting.key == "bash-sandbox":
        return "required" if value else "off"
    return value


async def apply(agent, setting, value):
    """Change the running client. Return a note for the user, or None."""
    config = agent.config
    key = setting.key
    if key == "project":
        root = Path(value) if value else Path.cwd()
        try:
            root = root.resolve(strict=True)
        except OSError:
            raise ValueError(f"The project directory does not exist: {root}") from None
        changed = await agent.switch_project(root)
        config.project_dir = value
        return f"Project: {root}. Started a new session." if changed else None
    if key == "name":
        await agent.set_model(value)
    elif key == "level":
        await agent.reconfigure("effort", value)
    elif key == "policy":
        await agent.reconfigure("permissions", value)
    elif key == "max-usd":
        await agent.reconfigure("budget", value)
    elif key in ("sandbox", "bash-sandbox"):
        mode = stored(setting, value)
        await agent.reconfigure("sandbox", mode)
        if mode == "off" and agent.subprocess_isolated:
            return "The Bash sandbox is off. Every Bash command now asks first, also in full mode."
    elif key == "subprocess-isolation":
        await agent.reconfigure("subprocess_isolation", value)
        if value and not agent.external_tools_available:
            return "Subprocess isolation is unavailable here, so Bash, skills, and MCP stay disabled."
    elif key in ("streaming", "load-project-settings"):
        await agent.reconfigure(key.replace("-", "_"), value)
    elif key == "color":
        if not agent.set_color(value) and value:
            return "Color stays off because NO_COLOR or --no-color is set."
    elif key == "custom-prompt-file":
        await agent.set_prompt_file(value)
    elif key == "input-history":
        config.history = value
        if agent.terminal is not None and hasattr(agent.terminal, "set_history"):
            agent.terminal.set_history(value)
    elif key == "persist-usage":
        config.persist_usage = value
        agent.usage.persistent = value
    elif key in ("markdown", "show-tool-calls", "show-usage"):
        setattr(config, key.replace("-", "_"), value)
    return None


async def run(agent, value, line):
    setting, parsed, save = parse(value)
    if setting is None:
        width = max(len(key) for key in BY_KEY)
        for section in SECTIONS:
            line(section)
            for item in (entry for entry in SETTINGS if entry.section == section):
                where = f"[{item.table}] {item.name}" if not item.fixed else "read-only"
                line(f" {item.key:<{width}}  {shown(agent, item):<14} {where}")
        line("Use /config SETTING VALUE to change a setting now, and add save to keep it in config.toml.")
        return
    if parsed is None:
        line(f"{setting.key}: {shown(agent, setting)}")
        line(setting.description + ("" if setting.fixed else f". Saved as [{setting.table}] {setting.name}."))
        return
    if setting.startup and not save:
        raise ValueError(f"{setting.key} applies at launch. Add save to use it from the next launch.")
    if setting.startup:
        agent.config.api_key_source = parsed
        note = None
    else:
        note = await apply(agent, setting, parsed)
    if save:
        save_setting(agent.paths.config_file, setting.table, setting.name, stored(setting, parsed))
    if not setting.startup:
        line(f"{setting.key}: {shown(agent, setting)}")
    if note:
        line(note, "yellow")
    if save:
        later = " It applies from the next launch." if setting.startup else ""
        line(f"Saved [{setting.table}] {setting.name} to {agent.paths.config_file}.{later}")
