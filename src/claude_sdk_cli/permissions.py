import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import stat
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
# Bash commands are shown in full when they need approval, so prompts keep the short limit.
# In full mode a sandboxed command runs without a prompt; long heredocs are ordinary there.
PROMPT_COMMAND_LIMIT = 1800
SANDBOXED_COMMAND_LIMIT = 64 * 1024
# Options whose value is a pattern to skip, not a file the command opens.
EXCLUDE_OPTIONS = ("--exclude=", "--exclude-dir=")
HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|(\\?)([A-Za-z_][\w.-]*))")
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


def sandbox_temp_alias():
    """The per-user directory the engine points $TMPDIR at for sandboxed Bash.

    Claude Code appends claude-<uid> to CLAUDE_CODE_TMPDIR, which defaults to /tmp on macOS
    and to the process temp directory elsewhere. The client strips CLAUDE_CODE_TMPDIR from
    the engine's environment, so the default always applies.
    """
    base = "/tmp" if sys.platform == "darwin" else (os.environ.get("TMPDIR") or "/tmp")
    return Path(os.path.normpath(base)) / f"claude-{os.getuid()}"


def heredoc_split(command):
    """Return (shell text, data bodies) for a command.

    A data body is the text of a heredoc with a quoted delimiter on a line that runs no
    shell, so the shell neither expands nor runs it. The scan follows quotes and comments
    across lines; anything it cannot follow keeps the whole command as shell text.
    """
    if "$'" in command or '$"' in command:
        return command, []
    shell, data, pending = [], [], []
    quote, index, size = None, 0, len(command)
    while index < size:
        char = command[index]
        if quote == "'":
            quote = None if char == "'" else quote
        elif quote == '"':
            if char == "\\":
                shell.append(command[index:index + 2])
                index += 2
                continue
            quote = None if char == '"' else quote
        elif char == "\\":
            shell.append(command[index:index + 2])
            index += 2
            continue
        elif char in "'\"":
            quote = char
        elif char == "#" and (index == 0 or command[index - 1] in " \t\n;&|()"):
            end = command.find("\n", index)
            end = size if end < 0 else end
            shell.append(command[index:end])
            index = end
            continue
        elif char == "<":
            match = HEREDOC.match(command, index)
            if match and (index == 0 or command[index - 1] != "<"):
                pending.append(match)
                shell.append(match.group(0))
                index = match.end()
                continue
        elif char == "\n" and pending:
            text = "".join(shell)
            line = text[text.rfind("\n") + 1:]
            runs_shell = any(Path(word).name in SHELL_WRAPPERS
                             for word in re.split(r"[\s;&|()<>]+", line) if word)
            shell.append(char)
            index += 1
            for match in pending:
                strip = match.group(1)
                delimiter = match.group(2) or match.group(3) or match.group(5)
                quoted = bool(match.group(2) or match.group(3) or match.group(4))
                body = []
                while True:
                    if index >= size:
                        return command, []
                    end = command.find("\n", index)
                    end = size if end < 0 else end
                    current = command[index:end]
                    index = end + 1
                    if (current.lstrip("\t") if strip else current) == delimiter:
                        break
                    body.append(current)
                if quoted and not runs_shell:
                    data.extend(body)
                else:
                    shell.append("\n".join(body) + "\n")
                shell.append(current + "\n")
            pending = []
            continue
        shell.append(char)
        index += 1
    if quote or pending:
        return command, []
    return "".join(shell), data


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
        self.temp_alias = sandbox_temp_alias()
        self.protect(paths)
        self.system_write_roots = SYSTEM_WRITE_ROOTS + (MACOS_SYSTEM_WRITE_ROOTS if self.macos else ())

    def protect(self, paths):
        """Block the client's own files, wherever --config or [prompt] put them."""
        own_files = (paths.config_file, paths.system_prompt)
        self.protected = tuple(dict.fromkeys(p.resolve() for p in (
            paths.config, paths.data, paths.state, Path.home() / ".claude",
            Path.home() / ".config/gcloud", Path.home() / ".local/share/keyrings",
            Path("/proc"), Path("/sys"), Path("/dev"),
            *(Path.home() / name for name in HOME_CREDENTIALS),
            *(Path.home() / name for name in (MACOS_HOME_CREDENTIALS if self.macos else ())),
            *own_files, *(path.with_suffix(".lock") for path in own_files),
        )))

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
            if word.startswith(EXCLUDE_OPTIONS):
                continue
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

    def sandbox_temp(self):
        """Return (alias, real path) of the sandbox temp directory, or None.

        Only a directory this user owns, that no one else can write to and that is not
        itself a symlink, counts. It is checked on each call because the engine creates it.
        """
        if not self.sandboxed_bash:
            return None
        try:
            info = self.temp_alias.lstat()
            real = self.temp_alias.resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o022 or real.name != self.temp_alias.name):
            return None
        return self.temp_alias, real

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
            if key[0] in ("read", "edit"):
                # A directory approval covers everything under it.
                if not any(kind == key[0] and Path(key[1]).is_relative_to(Path(path))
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
        # Single files, such as a config file chosen with --config, need an exact rule too.
        patterns += [f"/{p}" for p in self.protected if not p.is_dir()]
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
            unattended = self.mode == "full" and self.sandboxed_bash
            limit = SANDBOXED_COMMAND_LIMIT if unattended else PROMPT_COMMAND_LIMIT
            if not isinstance(command, str) or not command or len(command) > limit:
                return Decision("deny", f"Blocked: Bash commands are limited to {limit} characters. "
                                        "Write long scripts to a file first.")
            if (PRIVILEGED.search(heredoc_split(command)[0])
                    or fields.get("dangerouslyDisableSandbox")
                    or fields.get("run_in_background")
                    or self.bash_protected(command)
                    or re.search(r"\b(?:ANTHROPIC_API_KEY|CLAUDE_SDK_API_KEY)\b", command)):
                return Decision("deny", "Blocked: high-risk command, background execution, sensitive path, or sandbox bypass.")
            touches_prompt = any(paths[0].name == "CLAUDE.md" for paths in self.bash_paths(command))
            if unattended and not touches_prompt:
                return Decision("allow", "Sandboxed Bash in full mode.")
            if len(command) > PROMPT_COMMAND_LIMIT:
                return Decision("deny", f"Blocked: Bash commands that need approval are limited to "
                                        f"{PROMPT_COMMAND_LIMIT} characters so they can be reviewed.")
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
        outside = not path.is_relative_to(self.root)
        temp = self.sandbox_temp() if outside else None
        in_temp = temp is not None and path.is_relative_to(temp[1])
        if name in EDIT_TOOLS:
            # The sandbox temp directory may be reached through a symlinked parent such
            # as /tmp -> /private/tmp on macOS; nothing below the directory may be a link.
            alias_of_path = in_temp and original == temp[0] / path.relative_to(temp[1])
            if original != path and not alias_of_path:
                return Decision("deny", "Write paths must be canonical and free of symlinks.")
            if any(path.is_relative_to(base) for base in self.system_write_roots):
                return Decision("deny", "Writes to system directories are blocked.")
        if outside:
            if self.mode == "read":
                return Decision("deny", "Read-only mode restricts access to this project.")
            if name not in ("Glob", "Grep") and path.exists() and not path.is_file():
                return Decision("deny", "This tool accepts regular files only.")
            # Sandboxed Bash, which full mode runs without asking, can already read these
            # paths and write the sandbox temp directory. File tools get the same reach.
            unattended = self.mode == "full" and self.sandboxed_bash
            if in_temp:
                if name in EDIT_TOOLS:
                    if path == temp[1]:
                        return Decision("deny", "This tool accepts regular files only.")
                    try:
                        if path.lstat().st_nlink > 1:
                            return Decision("deny", "Files with several hard links are blocked.")
                    except FileNotFoundError:
                        pass
                    except OSError:
                        return Decision("deny", "Could not resolve the path safely.")
                if unattended:
                    return Decision("allow", "Sandbox temp directory in full mode.")
                kind, what = (("read", "reading files under") if name in READ_TOOLS
                              else ("edit", "edits to files under"))
                scope = Scope(((kind, str(temp[1])),),
                              f"Always allow {what} {temp[0]} in this session")
                return self.ask("Access outside the project requires approval.", scope)
            if unattended and name in READ_TOOLS and not (
                    name in ("Glob", "Grep")
                    and any(p.is_relative_to(path) for p in self.protected)):
                return Decision("allow", "Sandboxed Bash can already read this in full mode.")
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
