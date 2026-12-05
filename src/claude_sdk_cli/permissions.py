from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

READ_TOOLS = ("Read", "Glob", "Grep")
EDIT_TOOLS = ("Write", "Edit", "NotebookEdit")
SYSTEM_WRITE_ROOTS = tuple(Path(path) for path in (
    "/etc", "/usr", "/boot", "/lib", "/lib64", "/bin", "/sbin", "/root", "/run", "/var/lib",
))
SECRET_NAMES = (
    ".env*", "*.pem", "*.key", "api_key", "credentials.json", ".credentials.json",
    ".claude.json", ".netrc", ".npmrc", ".git-credentials", ".pypirc", "id_rsa*", "id_ed25519*",
)
SECRET_DIRS = (".ssh", ".aws", ".gnupg", ".kube")
# Home credential stores. The Bash sandbox can read the whole machine unless they are denied.
HOME_CREDENTIALS = (
    ".ssh", ".aws", ".gnupg", ".kube", ".docker", ".config/gh",
    ".netrc", ".git-credentials", ".npmrc", ".pypirc",
)
SAFE_DEVICES = tuple(Path(path) for path in ("/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr"))
PRIVILEGED = re.compile(
    r"(?:^|[\s;/|&(`])(?:sudo|doas|su|pkexec|mount|umount|mkfs[\w.]*|"
    r"fdisk|shutdown|reboot|chown|chmod)(?=$|[\s;|&)`])"
    r"|\brm\s+(?:[^\n;&|]*\s)?(?:--recursive|-[A-Za-z]*[rR])"
    r"|\b(?:find\b[^\n;&|]*-delete|git\s+clean\b|git\s+reset\s+--hard)"
)


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    scope: tuple[str, Path] | None = None


class Permissions:
    def __init__(self, root, paths, mode, approval, show_tool, *, subprocess_isolated=True):
        self.root = root
        self.mode = mode
        self.subprocess_isolated = subprocess_isolated
        self.approval = approval
        self.show_tool = show_tool
        self.approved = set()
        self.sandboxed_bash = False
        self.skills = set()
        self.servers = set()
        self.protected = tuple(p.resolve() for p in (
            paths.config, paths.data, paths.state, Path.home() / ".claude",
            Path.home() / ".config/gcloud", Path.home() / ".local/share/keyrings",
            Path("/proc"), Path("/sys"), Path("/dev"),
            *(Path.home() / name for name in HOME_CREDENTIALS),
        ))

    def sensitive(self, path):
        return (
            any(path.is_relative_to(p) for p in self.protected)
            or any(part in SECRET_DIRS for part in path.parts)
            or any(path.match(pattern) for pattern in SECRET_NAMES)
            or path in (Path("/etc/shadow"), Path("/etc/gshadow"))
        )

    def bash_paths(self, command):
        """Yield (normalized, resolved) paths for each shell word, or None if one cannot be resolved."""
        try:
            lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&`")
            lexer.whitespace_split = True
            words = list(lexer)
        except ValueError:
            words = re.split(r"[\s;()<>|&`'\"]+", command)
        home = str(Path.home())
        for word in words:
            for part in word.split("="):
                if not part:
                    continue
                part = re.sub(r"^\$(?:\{HOME\}|HOME(?!\w))", lambda _: home, part)
                try:
                    path = Path(part)
                    try:
                        path = path.expanduser()
                    except RuntimeError:
                        pass
                    path = path if path.is_absolute() else self.root / path
                    yield Path(os.path.normpath(path)), path.resolve()
                except (OSError, RuntimeError, ValueError):
                    yield None

    def bash_protected(self, command):
        for paths in self.bash_paths(command):
            if paths is None:
                return True
            if paths[0] in SAFE_DEVICES:
                continue
            if any(path.is_relative_to(p) for path in paths for p in self.protected):
                return True
        return False

    def rules(self):
        patterns = [f"**/{p}" for p in SECRET_NAMES]
        patterns += [f"**/{p}/**" for p in SECRET_DIRS]
        patterns += [f"/{p}/**" for p in self.protected]
        return [
            f"{tool}({pattern})"
            for tool in ("Read", "Edit")
            for pattern in patterns
        ]

    def decide(self, name, fields):
        if self.mode == "read" and name not in READ_TOOLS:
            return Decision("deny", "This tool is disabled in read-only mode.")
        if not self.subprocess_isolated and name not in READ_TOOLS + EDIT_TOOLS:
            return Decision("deny", "Only file tools are available without subprocess isolation.")
        if name == "Bash":
            command = fields.get("command", "")
            if (not isinstance(command, str) or not command or len(command) > 1800
                    or PRIVILEGED.search(command)
                    or fields.get("dangerouslyDisableSandbox")
                    or fields.get("run_in_background")
                    or self.bash_protected(command)
                    or re.search(r"\b(?:ANTHROPIC_API_KEY|CLAUDE_SDK_API_KEY)\b", command)):
                return Decision("deny", "Blocked: high-risk command, background execution, sensitive path, or sandbox bypass.")
            if self.mode == "full" and self.sandboxed_bash and not any(
                    paths[0].name == "CLAUDE.md" for paths in self.bash_paths(command)):
                return Decision("allow", "Sandboxed Bash in full mode.")
            return Decision("ask", "Each Bash command requires approval.")
        if name == "Skill":
            if self.mode == "full" and fields.get("skill") in self.skills:
                return Decision("allow", "Enabled project skill in full mode.")
            return Decision("ask", "Loading a project skill requires approval.")
        if self.mode == "full" and name.startswith("mcp__"):
            parts = name.split("__", 2)
            if len(parts) == 3 and parts[1] in self.servers and parts[2]:
                return Decision("allow", "Trusted MCP server in full mode.")
        if name not in READ_TOOLS + EDIT_TOOLS:
            return Decision("ask", "External and unknown tools require approval.")

        if name in ("Glob", "Grep"):
            raw = fields.get("path", str(self.root))
            pattern = fields.get("pattern" if name == "Glob" else "glob") or ""
            if not isinstance(pattern, str):
                return Decision("deny", "Invalid search scope.")
            if name == "Glob" and (
                pattern.startswith(("/", "~")) or ".." in Path(pattern).parts
            ):
                return Decision("deny", "Glob pattern must stay within the search directory.")
            if any(part in pattern for part in SECRET_DIRS + (".env", "api_key", "credentials.json")):
                return Decision("deny", "Searching sensitive files is blocked.")
        else:
            raw = fields.get("file_path") or fields.get("notebook_path")
        if not isinstance(raw, str) or not raw or raw.startswith(("//", "\\\\")):
            return Decision("deny", "Missing or invalid path.")
        try:
            original = Path(raw).expanduser()
            original = original if original.is_absolute() else self.root / original
            path = original.resolve()
        except (OSError, RuntimeError, ValueError):
            return Decision("deny", "Could not resolve the path safely.")
        if self.sensitive(path) or self.sensitive(original):
            return Decision("deny", "Access to credentials and protected files is blocked.")
        if name in EDIT_TOOLS:
            if original != path:
                return Decision("deny", "Write paths must be canonical and free of symlinks.")
            if any(path.is_relative_to(base) for base in SYSTEM_WRITE_ROOTS):
                return Decision("deny", "Writes to system directories are blocked.")
        if not path.is_relative_to(self.root):
            if self.mode == "read":
                return Decision("deny", "Read-only mode restricts access to this project.")
            return Decision("ask", "Access outside the project requires approval.")
        if name not in ("Glob", "Grep") and path.exists() and not path.is_file():
            return Decision("deny", "This tool accepts regular files only.")
        if name in READ_TOOLS:
            return Decision("allow", "Read within the project.")
        if path.is_relative_to(self.root / ".git"):
            return Decision("deny", "Changes to Git internal files are blocked.")
        if ".claude" in path.relative_to(self.root).parts or path.name in (".mcp.json", "CLAUDE.md"):
            return Decision("ask", "Changing project tool or agent configuration requires approval.")
        scope = (name, path)
        if self.mode in ("edit", "full") or scope in self.approved:
            return Decision("allow", "Verified edit within the project.")
        return Decision("ask", "Editing project files requires approval.", scope)

    async def pre_tool(self, data, tool_id, context):
        name, fields = data["tool_name"], data["tool_input"]
        self.show_tool(tool_id, name, fields)
        decision = self.decide(name, fields)
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision.action,
            "permissionDecisionReason": decision.reason,
        }}

    async def can_use(self, name, fields, context):
        decision = self.decide(name, fields)
        if decision.action == "deny":
            return PermissionResultDeny(message=decision.reason)
        if self.mode == "read":
            return PermissionResultDeny(message="Read-only mode enforces SDK approval rules.")
        response = await self.approval(name, fields, context.decision_reason or decision.reason,
                                       decision.scope is not None)
        if response == "a" and decision.scope is not None:
            self.approved.add(decision.scope)
            return PermissionResultAllow()
        if response == "y":
            return PermissionResultAllow()
        return PermissionResultDeny(message="The user denied the tool call.")
