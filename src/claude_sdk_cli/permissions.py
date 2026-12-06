import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import sys
from uuid import UUID

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from .config import private_dir, private_open, write_private_text

READ_TOOLS = ("Read", "Glob", "Grep")
EDIT_TOOLS = ("Write", "Edit", "NotebookEdit")
SYSTEM_WRITE_ROOTS = tuple(Path(path) for path in (
    "/etc", "/usr", "/boot", "/lib", "/lib64", "/bin", "/sbin", "/root", "/run", "/var/lib",
))
# macOS system locations. /opt/homebrew is user-writable, so writes there would change
# the tools every later command runs; /usr above already covers /usr/local.
MACOS_SYSTEM_WRITE_ROOTS = tuple(Path(path) for path in (
    "/System", "/Library", "/Applications", "/private/etc", "/private/var/db", "/opt/homebrew",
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
# macOS keeps login keychains here instead of ~/.local/share/keyrings.
MACOS_HOME_CREDENTIALS = ("Library/Keychains",)
SAFE_DEVICES = tuple(Path(path) for path in ("/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr"))
PRIVILEGED = re.compile(
    r"(?:^|[\s;/|&(`])(?:sudo|doas|su|pkexec|mount|umount|mkfs[\w.]*|"
    r"fdisk|shutdown|reboot|chown|chmod)(?=$|[\s;|&)`])"
    r"|\brm\s+(?:[^\n;&|]*\s)?(?:--recursive|-[A-Za-z]*[rR])"
    r"|\b(?:find\b[^\n;&|]*-delete|git\s+clean\b|git\s+reset\s+--hard)"
)


# Programs whose session approval would cover arbitrary other commands, and shell keywords.
SHELL_WRAPPERS = frozenset({
    "sh", "bash", "zsh", "dash", "ksh", "fish", "busybox", "env", "eval", "exec", "source", ".",
    "command", "builtin", "xargs", "nohup", "timeout", "time", "nice", "ionice", "stdbuf",
    "setsid", "script", "watch", "parallel", "alias", "trap", "sudo", "doas", "su", "pkexec",
    "if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case", "esac",
    "select", "function", "coproc",
})
# Programs approved per subcommand, so approving `git status` does not cover `git push`.
SUBCOMMAND_TOOLS = frozenset({
    "git", "npm", "pnpm", "yarn", "npx", "bun", "uv", "uvx", "pip", "pip3", "poetry", "cargo",
    "go", "docker", "podman", "kubectl", "make", "gh",
})
OPERATORS = frozenset(";&|<>()")
SEPARATORS = frozenset({";", "&&", "||", "|", "|&"})
REDIRECTS = frozenset({"<", ">", ">>", ">|", "<>", "&>", "&>>", ">&", "<&", "<<<"})
PROGRAM = re.compile(r"[A-Za-z0-9_][\w.+/-]*")
SUBCOMMAND = re.compile(r"[A-Za-z0-9][\w.:-]*")
SCOPE_KINDS = frozenset({"edit-project", "edit", "read", "bash", "bash-exact", "skill", "tool"})


@dataclass(frozen=True)
class Scope:
    """What an "always allow" answer grants for the rest of the session, as the prompt shows it."""
    keys: tuple[tuple[str, ...], ...]
    label: str


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    scope: Scope | None = None


def bash_programs(command):
    """Return the (program[, subcommand]) of each simple command in a plain command list.

    None means the command uses syntax a program-level approval could not account for
    (substitution, subshells, background jobs, keywords, wrappers, assignments, newlines).
    """
    if any(char in command for char in "\n\r`") or re.search(r"[$<>]\(", command):
        return None
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()")
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        return None
    programs, words, target = [], [], False
    for token in [*tokens, ";"]:
        if not set(token) <= OPERATORS:
            if target:
                target = False
            else:
                words.append(token)
            continue
        if target:
            return None
        if token in REDIRECTS:
            target = True
            continue
        if token not in SEPARATORS or not words:
            return None
        program = words[0]
        if (not PROGRAM.fullmatch(program) or program.isdigit()
                or program in SHELL_WRAPPERS or Path(program).name in SHELL_WRAPPERS):
            return None
        if program in SUBCOMMAND_TOOLS:
            if len(words) < 2 or not SUBCOMMAND.fullmatch(words[1]):
                return None
            programs.append((program, words[1]))
        else:
            programs.append((program,))
        words = []
    return programs


def approval_file(data, identifier):
    return data / "approvals" / f"{UUID(identifier)}.json"


def valid_key(key):
    return (isinstance(key, list) and 2 <= len(key) <= 3 and key[0] in SCOPE_KINDS
            and all(isinstance(part, str) and part for part in key))


class Permissions:
    def __init__(self, root, paths, mode, approval, show_tool, *, subprocess_isolated=True):
        self.root = root
        self.mode = mode
        self.subprocess_isolated = subprocess_isolated
        self.macos = sys.platform == "darwin"
        self.approval = approval
        self.show_tool = show_tool
        self.approved = set()
        self.store = None
        self.prompt_lock = asyncio.Lock()
        self.sandboxed_bash = False
        self.skills = set()
        self.servers = set()
        self.protected = tuple(p.resolve() for p in (
            paths.config, paths.data, paths.state, Path.home() / ".claude",
            Path.home() / ".config/gcloud", Path.home() / ".local/share/keyrings",
            Path("/proc"), Path("/sys"), Path("/dev"),
            *(Path.home() / name for name in HOME_CREDENTIALS),
            *(Path.home() / name for name in (MACOS_HOME_CREDENTIALS if self.macos else ())),
        ))
        self.system_write_roots = SYSTEM_WRITE_ROOTS + (MACOS_SYSTEM_WRITE_ROOTS if self.macos else ())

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
            # Bash only starts a comment at the start of a word; shlex would also drop
            # everything after "x#", hiding the rest of the command.
            lexer.commenters = ""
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

    def load(self, data, identifier, inherited=()):
        """Use the approvals saved for this session, plus any inherited from its parent."""
        self.approved = set()
        self.store = approval_file(data, identifier)
        try:
            with private_open(self.store, os.O_RDONLY) as stream:
                saved = json.load(stream)
        except (OSError, ValueError):
            saved = []
        if isinstance(saved, list):
            self.approved.update(tuple(key) for key in saved if valid_key(key))
        if inherited:
            self.approved.update(inherited)
            self.save()

    def save(self):
        if self.store is None:
            return
        try:
            private_dir(self.store.parent)
            write_private_text(self.store, json.dumps(sorted(self.approved)))
        except (OSError, ValueError):
            pass

    def grant(self, scope):
        self.approved.update(scope.keys)
        self.save()

    def granted(self, scope):
        if scope is None:
            return False
        for key in scope.keys:
            if key[0] == "read":
                if not any(kind == "read" and Path(key[1]).is_relative_to(Path(path))
                           for kind, path, *_ in self.approved):
                    return False
            elif key not in self.approved:
                return False
        return True

    def ask(self, reason, scope=None):
        if self.granted(scope):
            return Decision("allow", "Approved earlier in this session.")
        return Decision("ask", reason, scope)

    def bash_scope(self, command):
        if any(paths is not None and paths[0].name == "CLAUDE.md" for paths in self.bash_paths(command)):
            return None
        programs = bash_programs(command)
        if not programs:
            return Scope((("bash-exact", command),), "Always allow this exact command in this session")
        names = ", ".join(dict.fromkeys(f"`{' '.join(program)}`" for program in programs))
        return Scope(tuple(dict.fromkeys(("bash", *program) for program in programs)),
                     f"Always allow {names} commands in this session")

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
            return self.ask("Running a Bash command requires approval.", self.bash_scope(command))
        if name == "Skill":
            skill = fields.get("skill")
            if self.mode == "full" and skill in self.skills:
                return Decision("allow", "Enabled project skill in full mode.")
            scope = (Scope((("skill", skill),), f"Always allow the {skill} skill in this session")
                     if isinstance(skill, str) and skill else None)
            return self.ask("Loading a project skill requires approval.", scope)
        if self.mode == "full" and name.startswith("mcp__"):
            parts = name.split("__", 2)
            if len(parts) == 3 and parts[1] in self.servers and parts[2]:
                return Decision("allow", "Trusted MCP server in full mode.")
        if name not in READ_TOOLS + EDIT_TOOLS:
            return self.ask("External and unknown tools require approval.",
                            Scope((("tool", name),), f"Always allow {name} in this session"))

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
            if any(path.is_relative_to(base) for base in self.system_write_roots):
                return Decision("deny", "Writes to system directories are blocked.")
        if not path.is_relative_to(self.root):
            if self.mode == "read":
                return Decision("deny", "Read-only mode restricts access to this project.")
            if name in READ_TOOLS:
                what = f"reading files under {path}" if path.is_dir() else f"reading {path}"
                scope = Scope((("read", str(path)),), f"Always allow {what} in this session")
            else:
                scope = Scope((("edit", str(path)),), f"Always allow edits to {path} in this session")
            return self.ask("Access outside the project requires approval.", scope)
        if name not in ("Glob", "Grep") and path.exists() and not path.is_file():
            return Decision("deny", "This tool accepts regular files only.")
        if name in READ_TOOLS:
            return Decision("allow", "Read within the project.")
        if path.is_relative_to(self.root / ".git"):
            return Decision("deny", "Changes to Git internal files are blocked.")
        if ".claude" in path.relative_to(self.root).parts or path.name in (".mcp.json", "CLAUDE.md"):
            return Decision("ask", "Changing project tool or agent configuration requires approval.")
        if self.mode in ("edit", "full"):
            return Decision("allow", "Verified edit within the project.")
        scope = Scope((("edit-project", str(self.root)),),
                      "Always allow edits to project files in this session")
        return self.ask("Editing project files requires approval.", scope)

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
        before = self.decide(name, fields)
        if before.action == "deny":
            return PermissionResultDeny(message=before.reason)
        # One prompt at a time, so a call queued behind an "always allow" answer can use it.
        async with self.prompt_lock:
            decision = self.decide(name, fields)
            if decision.action == "deny":
                return PermissionResultDeny(message=decision.reason)
            if self.mode == "read":
                return PermissionResultDeny(message="Read-only mode enforces SDK approval rules.")
            if before.action == "ask" and decision.action == "allow":
                return PermissionResultAllow()
            scope = decision.scope
            response = await self.approval(name, fields, context.decision_reason or decision.reason,
                                           scope.label if scope else None)
            if response == "a" and scope is not None:
                self.grant(scope)
                return PermissionResultAllow()
        if response == "y":
            return PermissionResultAllow()
        return PermissionResultDeny(message="The user denied the tool call.")
