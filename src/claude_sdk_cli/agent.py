from collections import deque
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from uuid import uuid4

from claude_agent_sdk import (
    AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher,
    ResultError, ResultMessage, StreamEvent, SystemMessage, fork_session, rename_session,
)

from .auth import AuthError, engine_env
from .config import setting_path
from .history import show_recent
from .integrations import (
    PROMPT_FILES, configured_mcp, project_plugin, read_custom_prompt, save_custom_prompt,
    system_prompt,
)
from .permissions import EDIT_TOOLS, READ_TOOLS, Permissions
from .session import (
    SessionList, local_session, lock_session, validate_session_title,
)


SANDBOX_EXEC = "/usr/bin/sandbox-exec"
# Seatbelt has no /proc or /sys, and denying /dev would also deny /dev/null and /dev/tty
# to every sandboxed command. The SDK's macOS profile already limits device access.
MACOS_UNSANDBOXABLE = tuple(Path(path) for path in ("/proc", "/sys", "/dev"))


def macos():
    return sys.platform == "darwin"


def native_windows():
    return sys.platform == "win32"


def sandbox_available():
    # Claude Code has no sandbox on native Windows; WSL 2 runs the Linux one.
    if native_windows():
        return False
    return seatbelt_available() if macos() else bubblewrap_available()


def bubblewrap_available():
    bubblewrap = shutil.which("bwrap")
    if not bubblewrap or not shutil.which("socat"):
        return False
    try:
        result = subprocess.run(
            [bubblewrap, "--unshare-user", "--unshare-net", "--ro-bind", "/", "/",
             "--", "/bin/true"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def seatbelt_available():
    # The SDK sandboxes Bash on macOS with sandbox-exec. Seatbelt profiles cannot be
    # nested, so the probe also fails when this client already runs inside a sandbox.
    if not os.access(SANDBOX_EXEC, os.X_OK):
        return False
    try:
        result = subprocess.run(
            [SANDBOX_EXEC, "-p", "(version 1)(allow default)(deny network*)", "/usr/bin/true"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def sandbox_requirements():
    if native_windows():
        return "Linux or macOS; native Windows has no sandbox, so run the client in WSL 2 for one"
    if macos():
        return "macOS sandbox-exec (Seatbelt), which is unavailable when the client already runs inside another sandbox"
    return "bubblewrap, socat, and unprivileged user and network namespaces"


ERRORS = {
    "authentication_failed": "Anthropic rejected the API key. Check the key in the Claude Console.",
    "permission_error": "The API key lacks access. Check the organization, workspace, role, and model.",
    "billing_error": "Anthropic reported a billing or credit issue. Check the Claude Console.",
    "rate_limit": "Anthropic rate limit reached.",
    "invalid_request": "Anthropic rejected the request. Check model, effort, and parameter compatibility.",
    "server_error": "Anthropic API or network error.",
    "error_max_budget_usd": "Connection budget reached. Use /budget to start a new budget period.",
}


async def user_message(content):
    """Wrap content blocks (text and images) as one streamed user message."""
    yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}


class Agent:
    def __init__(self, config, paths, root, key, key_source, engine, render, terminal, usage):
        self.config = config
        self.paths = paths
        self.root = root
        self.key = key
        self.key_source = key_source
        self.engine = engine
        self.render = render
        self.terminal = terminal
        self.usage = usage
        self.client = None
        self.identifier = None
        self.sessions = SessionList(root)
        self.pending_title = None
        self.lock = None
        self.plugin = None
        self.persisted = False
        self.planning = False
        self.actual_model = None
        self.auth = "unconfirmed"
        self.interrupted = False
        self.interrupt_task = None
        self.owner = None
        self.approval_lock = asyncio.Lock()
        self.engine_errors = deque(maxlen=3)
        self.isolation_available = sandbox_available()
        # Native Windows has no sandbox, like Claude Code itself there. Bash, PowerShell,
        # skills and MCP stay available while subprocess_isolation is on, but every call
        # asks, also in full mode.
        self.native_windows = native_windows()
        self.subprocess_isolated, self.sandbox_supported = self.isolation(
            config.sandbox, config.subprocess_isolation)
        self.permission = Permissions(
            root, paths, config.permissions, self.approve, render.tool,
            subprocess_isolated=self.subprocess_isolated, unsandboxed=self.unsandboxed_tools,
        )
        self.paths = replace(paths, prompt_file_override=self.prompt_path(config.prompt_file))
        self.permission.protect(self.paths)
        self.mcp = configured_mcp(config)

    @property
    def unsandboxed_tools(self):
        """Bash, PowerShell, skills and MCP run outside any sandbox: native Windows only."""
        return self.native_windows and self.config.subprocess_isolation

    @property
    def external_tools_available(self):
        return self.subprocess_isolated or self.unsandboxed_tools

    def isolation(self, sandbox, enabled):
        """Return (subprocess isolation, Bash sandbox) for these settings, or raise."""
        isolated = enabled and self.isolation_available
        supported = sandbox != "off" and isolated
        if sandbox == "required" and not supported:
            if not enabled:
                raise ValueError("sandbox = required needs subprocess_isolation = true.")
            raise ValueError(f"The sandbox requires {sandbox_requirements()}.")
        return isolated, supported

    def prompt_path(self, value):
        """Check a configured custom prompt file. None means the default file."""
        path = setting_path(value, "prompt.custom_prompt_file")
        if path is None:
            return None
        real = path.resolve()
        config_dir = self.paths.config.resolve()
        # The prompt is sent to the model, so it must not be a key or credential file.
        if (real == self.paths.key.resolve()
                or (self.permission.sensitive(real) and not real.is_relative_to(config_dir))):
            raise ValueError("The custom prompt file can't be a credential or protected file.")
        if not path.parent.is_dir():
            raise ValueError(f"The directory for the custom prompt file does not exist: {path.parent}")
        content = read_custom_prompt(path)
        if content and self.key and self.key in content:
            raise ValueError("The custom prompt file contains the API key.")
        return path

    def options(self, resume):
        read_only = self.config.permissions == "read"
        external_tools = self.external_tools_available and not read_only
        shells = ("Bash", "PowerShell") if self.native_windows else ("Bash",)
        tools = list(READ_TOOLS)
        denied = []
        if read_only:
            denied.extend(EDIT_TOOLS)
        else:
            tools.extend(EDIT_TOOLS)
        skills = [f"project-skills:{name}" for name in self.config.project_skills.get(str(self.root), [])] if self.plugin and external_tools else []
        self.permission.sandboxed_bash = self.sandbox_supported
        self.permission.servers = set(self.mcp) if external_tools else set()
        self.permission.skills = set(skills)
        if external_tools:
            tools.extend(shells)
            if skills:
                tools.append("Skill")
        else:
            denied.extend((*shells, "Skill"))
        sandbox = None
        if self.sandbox_supported:
            protected = [path for path in self.permission.protected
                         if not (macos() and path in MACOS_UNSANDBOXABLE)]
            sandbox = {
                "enabled": True, "autoAllowBashIfSandboxed": False,
                "allowUnsandboxedCommands": False, "failIfUnavailable": True,
                "network": {"allowedDomains": [], "allowAllUnixSockets": False},
                "filesystem": {
                    "denyRead": [str(path) for path in protected],
                    "denyWrite": [str(path) for path in protected]
                                 + [str(self.root / name) for name in PROMPT_FILES],
                },
            }
        return ClaudeAgentOptions(
            system_prompt=system_prompt(self.root, read_custom_prompt(self.paths.system_prompt),
                                        self.config.load_project_settings),
            cwd=self.root, cli_path=self.engine, model=self.config.model,
            effort=None if self.config.effort == "default" else self.config.effort,
            env=engine_env(self.paths, self.key, scrub_subprocess_env=self.external_tools_available),
            setting_sources=[], strict_mcp_config=True,
            settings=json.dumps({
                "permissions": {"deny": self.permission.rules(), "disableBypassPermissionsMode": "disable"},
                "disableClaudeAiConnectors": True,
            }),
            permission_mode="plan" if self.planning else "default",
            can_use_tool=self.permission.can_use, disallowed_tools=denied,
            hooks={"PreToolUse": [HookMatcher(hooks=[self.permission.pre_tool], on_failure="block", timeout=20)]},
            tools=tools, include_partial_messages=self.config.streaming,
            skills=skills,
            stderr=self.capture_engine_error,
            max_budget_usd=self.config.budget, sandbox=sandbox,
            mcp_servers=self.mcp if external_tools else {},
            plugins=[{"type": "local", "path": self.plugin.name}] if self.plugin and external_tools else [],
            resume=self.identifier if resume else None, session_id=None if resume else self.identifier,
        )

    async def approve(self, name, fields, reason, scope_label):
        async with self.approval_lock:
            if self.interrupted:
                return "n"
            try:
                return await self.terminal.approve(name, fields, reason, scope_label)
            except KeyboardInterrupt:
                self.request_interrupt()
                return "n"

    def status(self):
        self.render.line(
            "claude-sdk-cli\n"
            f"Auth: API key from {self.key_source} | SDK source: {self.auth}\n"
            f"Model: {self.actual_model or self.config.model}\n"
            f"Effort: {self.config.effort} | Permissions: {self.config.permissions}\n"
            f"Project: {self.root}\nSession: {self.identifier or 'none'}\n"
            f"Budget: ${self.config.budget:g} per connection | "
            f"Bash sandbox: {'on' if self.sandbox_supported else 'off'}"
        )
        if self.native_windows and self.external_tools_available:
            self.render.line("Native Windows has no sandbox: Bash, PowerShell, skills, and MCP run "
                             "with your access, so each call asks, also in full mode.", "yellow")
        elif not self.subprocess_isolated:
            reason = "is unavailable" if self.config.subprocess_isolation else "is turned off"
            self.render.line(f"Bash, skills, and MCP are disabled because subprocess isolation {reason}.", "yellow")

    def show_history(self):
        """Print the last exchanges of the current session so a resumed session has context."""
        if self.identifier:
            show_recent(self.render, self.root, self.identifier, show_tools=self.config.show_tool_calls)

    def running_config(self):
        def on_off(value):
            return "on" if value else "off"

        model = [f"name {self.config.model}"]
        if self.actual_model and self.actual_model != self.config.model:
            model.append(f"resolved-model {self.actual_model}")
        sections = {
            "status": [
                f"project {self.root}",
                f"config-file {self.paths.config_file}",
                f"api-key-source {self.key_source}" + (
                    f" (setting {self.config.api_key_source})" if self.config.api_key_source != "auto" else ""),
                f"sdk-auth-source {self.auth}",
                f"streaming {on_off(self.config.streaming)}",
                f"color {on_off(self.config.color)}",
                f"markdown {on_off(self.config.markdown)}",
                f"show-tool-calls {on_off(self.config.show_tool_calls)}",
            ],
            "model": model,
            "effort": [f"level {self.config.effort}"],
            "permissions": [
                f"policy {self.config.permissions}",
                f"sandbox {self.config.sandbox}",
                f"bash-sandbox {on_off(self.sandbox_supported)}",
                f"subprocess-isolation {on_off(self.subprocess_isolated)}",
                f"load-project-settings {on_off(self.config.load_project_settings)}",
            ],
            "skills": [f"enabled {name}" for name in self.config.project_skills.get(str(self.root), [])] or ["none"],
            "mcp": [f"{name} {'trusted' if name in self.mcp else 'disabled'}" for name in self.config.mcp] or ["none"],
            "budget": [f"max-usd {self.config.budget:g}", "scope connection"],
            "prompt": ["preset claude_code", f"custom-prompt-file {self.paths.system_prompt}"],
            "sessions": [f"input-history {on_off(self.config.history)}"],
            "resume": [f"session-id {self.identifier or 'none'}"],
            "usage": [
                f"show-usage {on_off(self.config.show_usage)}",
                f"persist-usage {on_off(self.config.persist_usage)}",
            ],
        }
        if self.planning:
            sections["permissions"].insert(1, "mode plan")
        blocks = ("\n".join((command, *(f" {setting}" for setting in settings)))
                  for command, settings in sections.items())
        return "Current configuration\n!\n" + "\n!\n".join(blocks) + "\n!\nend"

    def claim(self, identifier, persisted, inherited=()):
        guard = lock_session(self.paths.data, identifier)
        guard.__enter__()
        self.lock = guard
        self.identifier = identifier
        self.persisted = persisted
        self.permission.load(self.paths.data, identifier, inherited)
        self.actual_model = None

    def capture_engine_error(self, line):
        line = self.render.clean(line, partial=True).strip()
        if line:
            self.engine_errors.append(line[:420])

    def engine_detail(self, exc):
        details = dict.fromkeys([self.render.clean(exc), *self.engine_errors])
        return " · ".join(filter(None, details))[:700]

    async def connect(self):
        if self.client is not None:
            return
        self.engine_errors.clear()
        if self.identifier is None:
            self.claim(str(uuid4()), False)
        if self.external_tools_available and not self.plugin and self.config.permissions != "read":
            self.plugin = project_plugin(self.config, self.root, self.paths.engine)
        client = ClaudeSDKClient(options=self.options(self.persisted))
        try:
            await client.connect()
            info = await client.get_server_info()
            account = (info or {}).get("account") or {}
            source = str(account.get("apiKeySource") or "")
            provider = account.get("apiProvider")
            if (provider and provider != "firstParty") or source in {
                "oauth", "apiKeyHelper", "oauthToken", "/login managed key",
            }:
                raise AuthError("The SDK reported an unexpected authentication source. Connection closed.")
            if source == "ANTHROPIC_API_KEY":
                self.auth = "API key"
            self.usage.start(self.identifier, self.persisted)
        except BaseException:
            await client.disconnect()
            raise
        self.client = client

    async def detach(self):
        client, self.client = self.client, None
        self.auth = "unconfirmed"
        if client is not None:
            await client.disconnect()
        self.sync_session_metadata()

    def sync_session_metadata(self):
        if not self.identifier or (self.persisted and not self.pending_title):
            return
        if local_session(self.root, self.identifier) is None:
            return
        self.persisted = True
        if self.pending_title:
            try:
                rename_session(self.identifier, self.pending_title, directory=str(self.root))
            except (OSError, ValueError) as exc:
                self.render.line(f"Could not save the session title: {exc}", "red")
            else:
                self.pending_title = None

    async def close(self):
        try:
            await self.detach()
        finally:
            if self.plugin:
                self.plugin.cleanup()
                self.plugin = None
            if self.lock:
                self.lock.__exit__(None, None, None)
                self.lock = None

    async def new(self, title=None):
        validate_session_title(title)
        await self.close()
        self.identifier = None
        self.actual_model = None
        self.permission.approved.clear()
        self.permission.store = None
        self.persisted = False
        self.pending_title = title
        self.usage.start(None, False)

    async def resume(self, raw, *, connect_now=True, inherited=()):
        identifier = self.sessions.resolve(raw)
        info = local_session(self.root, identifier)
        if info is None:
            raise ValueError("Session not found in this project.")
        if identifier != self.identifier:
            await self.new()
            self.claim(identifier, True, inherited)
        else:
            self.persisted = True
        if not connect_now:
            return info
        try:
            await self.connect()
        except AuthError:
            raise
        except Exception as exc:
            raise RuntimeError(
                f"Could not resume session {identifier}: {self.engine_detail(exc)}"
            ) from None
        return info

    async def branch(self, title=None):
        validate_session_title(title)
        if self.identifier is None:
            raise ValueError("Start a conversation before branching.")
        await self.detach()
        if not self.persisted or local_session(self.root, self.identifier) is None:
            raise ValueError("Start a conversation before branching.")
        branch = fork_session(self.identifier, title=title, directory=str(self.root))
        # A branch continues this conversation, so it keeps the approvals given so far.
        return await self.resume(branch.session_id, connect_now=False,
                                 inherited=set(self.permission.approved))

    async def plan(self, task=None):
        await self.reconfigure("permissions", "read", planning=True)
        self.render.line("Plan mode is read-only. Use /permissions ask or /permissions edit to proceed.")
        if task:
            await self.turn(f"Create an implementation plan for this task without editing files:\n\n{task}")

    async def compact(self, focus=None):
        if not self.persisted:
            raise ValueError("Start a conversation before compacting its context.")
        await self.turn(f"/compact {focus}" if focus else "/compact", compact=True)

    async def set_model(self, model):
        if model == self.config.model:
            return
        if self.client:
            await self.client.set_model(model)
        self.config.model = model
        self.actual_model = None

    def show_prompt(self):
        content = read_custom_prompt(self.paths.system_prompt)
        self.render.line(content.rstrip() if content and content.strip()
                         else "No custom system prompt. Use /prompt edit to add one.")

    async def edit_prompt(self):
        path = self.paths.system_prompt
        original = read_custom_prompt(path)
        edited = await self.terminal.edit_text("system prompt", original or "")
        if edited is None:
            return
        if self.key and self.key in edited:
            raise ValueError("The system prompt contains the API key.")
        if edited == original:
            self.render.line("System prompt unchanged.")
            return
        system_prompt(self.root, edited, self.config.load_project_settings)
        save_custom_prompt(path, original, edited)
        if self.client is not None and (original or "").strip() != edited.strip():
            await self.detach()
        self.render.line(f"Saved to {path}")

    async def reconfigure(self, field, value, *, planning=False):
        changing_mode = field == "permissions" and planning != self.planning
        if getattr(self.config, field) == value and field != "budget" and not changing_mode:
            return
        isolation = None
        if field in ("sandbox", "subprocess_isolation"):
            isolation = self.isolation(
                value if field == "sandbox" else self.config.sandbox,
                value if field == "subprocess_isolation" else self.config.subprocess_isolation,
            )
        if self.client is not None:
            await self.detach()
        if self.identifier is not None and self.persisted and not local_session(self.root, self.identifier):
            raise RuntimeError("Could not restore the SDK session from disk. Settings were kept.")
        setattr(self.config, field, value)
        if field == "permissions":
            self.planning = planning
            self.permission.mode = value
        if isolation is not None:
            self.subprocess_isolated, self.sandbox_supported = isolation
            self.permission.subprocess_isolated = self.subprocess_isolated
            self.permission.unsandboxed = self.unsandboxed_tools
        if field in ("load_project_settings", "sandbox", "subprocess_isolation") and self.plugin:
            # The staged skills depend on these settings. connect() stages them again.
            self.plugin.cleanup()
            self.plugin = None
        if self.identifier is not None:
            try:
                await self.connect()
            except AuthError:
                raise
            except Exception as exc:
                state = "resume the session" if self.persisted else "connect to the session"
                raise RuntimeError(f"Could not {state}: {self.engine_detail(exc)}") from None

    async def set_prompt_file(self, value):
        path = self.prompt_path(value)
        if self.client is not None:
            await self.detach()
        self.paths = replace(self.paths, prompt_file_override=path)
        self.permission.protect(self.paths)
        self.config.prompt_file = value

    def set_color(self, enabled):
        self.config.color = enabled
        shown = enabled and not self.config.color_locked
        self.render.set_color(shown)
        if self.terminal is not None and hasattr(self.terminal, "set_color"):
            self.terminal.set_color(shown)
        return shown

    async def switch_project(self, root):
        """Close the current session and continue in another project directory."""
        if not root.is_dir():
            raise ValueError("The project path must be a directory.")
        if root == self.root:
            return False
        await self.new()
        self.root = root
        self.sessions = SessionList(root)
        self.permission.root = root
        if self.terminal is not None and hasattr(self.terminal, "set_root"):
            self.terminal.set_root(root)
        return True

    def request_interrupt(self):
        if self.owner and self.interrupt_task is None:
            self.interrupted = True
            self.interrupt_task = asyncio.create_task(self.interrupt())

    async def interrupt(self):
        try:
            if self.client:
                async with asyncio.timeout(5):
                    await self.client.interrupt()
        except Exception:
            pass
        await asyncio.sleep(8)
        if self.owner:
            self.owner.cancel()

    def verify_session(self, actual):
        if actual and actual != self.identifier:
            raise RuntimeError("The SDK returned an unexpected session ID. Connection closed.")

    def report_sdk_error(self, status, kind, details, result):
        detected = next((name for name in ERRORS if name in self.render.visible_errors), None)
        detected = {
            400: "invalid_request", 401: "authentication_failed", 402: "billing_error",
            403: "permission_error", 404: "invalid_request", 429: "rate_limit",
        }.get(status, "server_error" if status and status >= 500 else detected)
        summary = ERRORS.get(detected) or ERRORS.get(kind) or "The SDK reported a failed task."
        code = f"[HTTP {status}] " if status is not None else f"[{kind}] "
        messages = [result, *(details or ()), *self.render.error_details]
        cleaned = dict.fromkeys(self.render.clean(message).strip() for message in messages if message)
        detail = " · ".join(filter(None, cleaned)) or "The SDK supplied no error details."
        message = f"{code}{summary}\nDetails: {detail[:440]}"
        if status == 401 or (status is None and detected == "authentication_failed"):
            raise AuthError(message)
        self.render.line(message, "red")

    def report_result(self, result, *, compacted=False):
        if result.api_error_status == 401 or (
            result.api_error_status is None and "authentication_failed" in self.render.visible_errors
        ):
            self.report_sdk_error(result.api_error_status, result.subtype, result.errors, result.result)
        if result.terminal_reason in ("aborted_streaming", "aborted_tools") or self.interrupted:
            self.render.line("Interrupted.", "yellow")
            return
        if not result.is_error:
            if compacted:
                self.render.line("Context compacted.")
            elif not self.render.had_answer and result.result:
                self.render.answer(result.result)
            return
        kind = "error_max_budget_usd" if result.terminal_reason == "max_budget_usd" else result.subtype
        self.report_sdk_error(result.api_error_status, kind, result.errors, result.result)

    async def turn(self, prompt, *, compact=False):
        self.render.begin()
        self.engine_errors.clear()
        self.render.line("◌ Compacting context..." if compact else "◌ Working...", "dim")
        self.owner = asyncio.current_task()
        self.interrupted = False
        loop = asyncio.get_running_loop()
        previous_handler = signal.getsignal(signal.SIGINT)
        try:
            loop.add_signal_handler(signal.SIGINT, self.request_interrupt)
            loop_handler = True
        except NotImplementedError:
            # Windows event loops have no signal handlers; a plain handler wakes the loop.
            signal.signal(signal.SIGINT, lambda *_: loop.call_soon_threadsafe(self.request_interrupt))
            loop_handler = False
        submitted = False
        recorded = False
        try:
            await self.connect()
            if self.interrupted:
                self.render.line("Interrupted.")
                return
            submitted = True
            await self.client.query(prompt if isinstance(prompt, str) else user_message(prompt))
            result = None
            compacted = False
            async for message in self.client.receive_response():
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    self.verify_session(message.data.get("session_id"))
                    self.actual_model = message.data.get("model") or self.actual_model
                elif compact and isinstance(message, SystemMessage) and message.subtype == "compact_boundary":
                    compacted = True
                elif isinstance(message, AssistantMessage) and not message.parent_tool_use_id and not message.error:
                    self.actual_model = message.model or self.actual_model
                elif isinstance(message, StreamEvent):
                    self.verify_session(message.session_id)
                elif isinstance(message, ResultMessage):
                    result = message
                self.render.event(message)
            if result is None:
                raise RuntimeError("The SDK connection closed before returning a complete result.")
            self.verify_session(result.session_id)
            self.render.flush()
            self.sync_session_metadata()
            amount = result.total_cost_usd
            if result.is_error and amount == 0:
                amount = None
            self.usage.record(self.identifier, amount, result.usage, result.uuid)
            recorded = True
            self.report_result(result, compacted=compacted)
            if self.config.show_usage:
                self.render.line(self.usage.summary(), "dim")
        except asyncio.CancelledError:
            if not self.interrupted:
                raise
            await self.handle_interruption(submitted and not recorded)
        except AuthError:
            raise
        except Exception as exc:
            if self.interrupted:
                await self.handle_interruption(submitted and not recorded)
                return
            await self.detach()
            if submitted and not recorded:
                data = exc.data if isinstance(exc, ResultError) and exc.session_id == self.identifier else {}
                self.usage.record(self.identifier, data.get("total_cost_usd") or None,
                                  data.get("usage"), data.get("uuid"))
            if isinstance(exc, ResultError):
                self.report_sdk_error(exc.api_error_status, exc.subtype or type(exc).__name__,
                                      exc.errors, exc.result or str(exc))
            else:
                self.render.line(f"Task failed: {type(exc).__name__}: {self.engine_detail(exc)}", "red")
            self.render.line("Check the session before retrying.", "yellow")
        finally:
            self.owner = None
            if self.interrupt_task:
                self.interrupt_task.cancel()
                await asyncio.gather(self.interrupt_task, return_exceptions=True)
                self.interrupt_task = None
            if loop_handler:
                loop.remove_signal_handler(signal.SIGINT)
            signal.signal(signal.SIGINT, previous_handler)
            self.render.flush()

    async def handle_interruption(self, record_usage):
        if record_usage:
            self.usage.record(self.identifier, None, None)
        await self.detach()
        self.render.line("Interrupted. Ready for input.", "yellow")
