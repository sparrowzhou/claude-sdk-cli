import re

from .config import EFFORTS, MODELS, POLICIES, budget_value, model_name
from .session import session_description, session_title
from . import settings

HELP = {
    "/help": "Show commands and keyboard shortcuts",
    "/model": "Show or change the model",
    "/effort": "Show or change reasoning effort",
    "/prompt": "Show or edit the custom system prompt",
    "/plan": "Enter read-only planning mode with an optional task",
    "/new": "Start a session with an optional title",
    "/branch": "Branch the current conversation into a new session",
    "/sessions": "List sessions for this project",
    "/resume": "List sessions or resume by number, title, or UUID",
    "/status": "Show the running configuration; /status SETTING VALUE [save] changes it",
    "/usage": "Show the activity calendar, session tokens and costs",
    "/budget": "Show or change the connection budget",
    "/permissions": "Show or change the tool approval policy and sandbox settings",
    "/config": "List settings, or change one: /config SETTING VALUE [save]",
    "/context": "Show context window usage",
    "/compact": "Summarize conversation context with an optional focus",
    "/clear": "Clear the screen",
    "/skills": "Manage project skills",
    "/mcp": "Manage MCP servers",
    "/commit": "Preview and commit staged Git changes: /commit MESSAGE",
    "/rollback": "Preview and reverse a Git commit: /rollback REVISION",
    "/exit": "Exit the client",
}

CHOICES = {
    "/model": {name: f"Use Claude {name.title()}" for name in MODELS},
    "/effort": {
        name: "Use the model default" if name == "default" else f"Set reasoning effort to {name}"
        for name in EFFORTS
    },
    "/permissions": {
        "read": "Allow project reads and searches",
        "ask": "Ask before editing files or running commands",
        "edit": "Allow ordinary project edits and ask before running commands",
        "full": "Auto-approve project edits, sandboxed Bash, enabled skills and trusted MCP tools",
    },
    "/skills": {"list": "List project skills", "edit": "Create or edit SKILL.md by name",
                "enable": "Enable a project skill by name", "disable": "Disable a skill and keep its file",
                "remove": "Remove the project skill and its SKILL.md"},
    "/mcp": {"list": "List configured servers", "edit": "Create or edit a server by name",
             "enable": "Trust and enable a server", "disable": "Disable a server", "remove": "Remove a server entry"},
    "/prompt": {
        "show": "Show the custom system prompt",
        "edit": "Create or edit the custom system prompt",
    },
}

FILTERS = {
    "include": "Show lines that match a regular expression",
    "exclude": "Hide lines that match a regular expression",
}
FILTER_COMMANDS = frozenset({
    "/help", "/status", "/usage", "/sessions", "/resume", "/model", "/effort", "/permissions", "/budget",
    "/config",
})
# Commands whose arguments can name a setting from the /status section of the same name.
SETTING_SECTIONS = {"/config": None, "/status": "status", "/permissions": "permissions"}
TEXT_COMMANDS = frozenset({"/commit", "/new", "/resume", "/plan", "/compact", "/branch"})
DEFAULT_ACTIONS = {
    "/model": "Show the current model",
    "/effort": "Show the current reasoning effort",
    "/prompt": "Show the custom system prompt",
    "/resume": "List sessions for this project",
    "/budget": "Show the current connection budget",
    "/permissions": "Show the current tool approval policy",
    "/config": "List settings and where they are saved",
    "/status": "Show the running configuration",
}


def setting_arguments(command, value):
    """Return /config arguments for a settings change, or None for the command's own forms."""
    if command == "/config":
        return value
    words = value.split()
    if command == "/permissions":
        policies = matching_names(words[0], dict.fromkeys(POLICIES))
        if len(policies) == 1 and len(words) == 1:
            return None
        if len(policies) == 1 and len(words) == 2 and words[1].lower() == settings.SAVE:
            return f"permissions policy {policies[0]} {settings.SAVE}"
    return f"{SETTING_SECTIONS[command]} {value}"


def matching_names(prefix, choices):
    prefix = prefix.lower()
    if prefix in choices:
        return [prefix]
    return [name for name in choices if name.startswith(prefix)]


def expand_name(value, choices, kind):
    matches = matching_names(value, choices)
    if len(matches) > 1:
        raise ValueError(f"Ambiguous {kind} {value}: {', '.join(matches)}")
    return matches[0] if matches else value


def parse_command(text):
    text = text.strip()
    head, pipe, tail = text.partition("|")
    command, *args = head.strip().split(maxsplit=1)
    command = expand_name(command, HELP, "command")
    if command not in HELP:
        raise ValueError("Unknown command. Use /help to list commands.")
    value = args[0] if args else None
    output_filter = None
    if pipe:
        if command in TEXT_COMMANDS and (command != "/resume" or value) and len(text.split(maxsplit=1)) == 2:
            value = text.split(maxsplit=1)[1]
        elif command in FILTER_COMMANDS and value is None:
            parts = tail.split(maxsplit=1)
            method = expand_name(parts[0], FILTERS, "filter") if parts else ""
            if len(parts) != 2 or method not in FILTERS:
                raise ValueError("Use | include REGEX or | exclude REGEX.")
            try:
                output_filter = (method, re.compile(parts[1]))
            except re.error as exc:
                raise ValueError(f"Invalid filter expression: {exc}") from None
        else:
            raise ValueError("Output filters require a read-only listing command.")
    if command in ("/commit", "/rollback"):
        if not value or (command == "/rollback" and len(value.split()) != 1):
            raise ValueError(HELP[command])
    elif value and command in SETTING_SECTIONS and setting_arguments(command, value) is not None:
        value = setting_arguments(command, value)
        command = "/config"
        settings.parse(value)
    elif command in ("/skills", "/mcp"):
        parts = (value or "list").split()
        action = expand_name(parts[0], CHOICES[command], "action")
        if action not in CHOICES[command] or len(parts) != (1 if action == "list" else 2):
            raise ValueError(f"Use {command} list or {command} ACTION NAME. Press ? for actions.")
        value = " ".join([action, *parts[1:]])
    elif value and command not in TEXT_COMMANDS:
        if command not in {*CHOICES, "/budget"} or len(value.split()) != 1:
            raise ValueError(f"Invalid number of arguments for {command}.")
        if command in CHOICES:
            value = expand_name(value, CHOICES[command], "argument")
        if command == "/model":
            value = model_name(value)
        if command == "/effort" and value not in EFFORTS:
            raise ValueError("Available effort levels: " + ", ".join(EFFORTS))
        if command == "/permissions" and value not in POLICIES:
            raise ValueError("Permission policy must be read, ask, edit, or full.")
        if command == "/prompt" and value not in CHOICES[command]:
            raise ValueError("Usage: /prompt [show|edit]")
        if command == "/budget":
            budget_value(value)
    return command, value, output_filter


def enter_hint(text):
    if not text.strip():
        return None
    try:
        command, value, output_filter = parse_command(text)
    except ValueError:
        return None
    if output_filter:
        return "Show filtered output"
    if command == "/config" and value is not None:
        setting, parsed, save = settings.parse(value)
        if parsed is None:
            return f"Show {setting.key}"
        return f"Set {setting.key}" + (" and save it to config.toml" if save else " for this run")
    if value is None:
        return DEFAULT_ACTIONS.get(command, HELP[command])
    return CHOICES.get(command, {}).get(value, HELP[command])


def filter_output(write, method, pattern):
    def line(text):
        for entry in text.splitlines():
            if bool(pattern.search(entry)) == (method == "include"):
                write(entry)
    return line


async def dispatch(text, agent, terminal):
    command, value, output_filter = parse_command(text)
    line = agent.render.line
    if output_filter:
        line = filter_output(line, *output_filter)
    if command == "/exit":
        return False
    if command == "/help":
        for name, help_text in HELP.items():
            line(f"{name:<14} {help_text}")
        line("Enter submits · Alt+Enter adds a line · Tab completes · ? shows contextual help")
        line("Ctrl+C interrupts or clears input. At an empty prompt, Ctrl+C or Ctrl+D exits.")
        line("Type @path to attach a file or image. Wildcards such as @src/*.py attach several files.")
        line("Unique prefixes execute directly. Use | include REGEX or | exclude REGEX on listing commands.")
    elif command == "/model":
        if value is None:
            line(f"Model: {agent.config.model}")
        else:
            await agent.set_model(value)
    elif command == "/effort":
        if value is not None:
            await agent.reconfigure("effort", value)
        line(f"Effort: {agent.config.effort}")
    elif command == "/prompt":
        if value in (None, "show"):
            agent.show_prompt()
        else:
            await agent.edit_prompt()
    elif command == "/budget":
        if value is not None:
            await agent.reconfigure("budget", budget_value(value))
        line(f"Budget: ${agent.config.budget:g} per connection")
    elif command == "/permissions":
        if value is not None:
            await agent.reconfigure("permissions", value)
        line(f"Permissions: {agent.config.permissions}")
    elif command in ("/skills", "/mcp"):
        from .management import manage
        await manage(agent, command, *value.split())
    elif command in ("/commit", "/rollback"):
        from .git_changes import change
        await change(agent, terminal, command, value)
    elif command == "/plan":
        await agent.plan(value)
    elif command == "/new":
        await agent.new(value)
        line(f"New session: {value}" if value else "New session")
    elif command == "/branch":
        info = await agent.branch(value)
        line(f"Branched: {session_title(info)}  |  {info.session_id}")
    elif command == "/resume" and value:
        info = await agent.resume(value)
        line(f"Resumed: {session_title(info)}  |  {info.session_id}")
        agent.show_history()
    elif command in ("/sessions", "/resume"):
        sessions = agent.sessions.entries(refresh=True)
        if not sessions:
            line("This project has no saved sessions.")
        for number, info in enumerate(sessions, 1):
            line(f"{number}. {session_description(info)}")
        if sessions and command == "/resume":
            line("Use /resume with a number, title, or UUID.")
    elif command == "/status":
        line(agent.running_config())
    elif command == "/config":
        await settings.run(agent, value, line)
    elif command == "/usage":
        from claude_agent_sdk import list_sessions
        titles = {info.session_id: session_title(info) for info in list_sessions()}
        report = agent.usage.overview(titles, width=agent.render.console.width,
                                      active_session=agent.identifier)
        if output_filter:
            line(report)
        else:
            agent.render.usage_report(report)
    elif command == "/context":
        if agent.client is None:
            line("There is no active session.")
        else:
            getter = getattr(agent.client, "get_context_usage", None)
            if getter is None:
                line("This SDK does not support context usage queries.")
            else:
                data = await getter()
                used, maximum = data.get("totalTokens"), data.get("maxTokens")
                if type(used) is int and type(maximum) is int and maximum > 0:
                    line(f"Context: {used:,} / {maximum:,} ({used / maximum:.1%})")
                else:
                    line("The SDK returned no usable context statistics.")
    elif command == "/compact":
        await agent.compact(value)
    elif command == "/clear":
        terminal.clear()
    return True
