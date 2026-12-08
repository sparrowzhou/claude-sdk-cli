<div align="center">

# claude-sdk-cli

<p><b>English</b> | <a href="README.zh-CN.md">简体中文</a></p>

<p>A lightweight Linux, macOS, and Windows CLI for the Claude Agent SDK with streaming chat, named sessions, tool approvals, and local usage tracking.</p>

<img src="https://img.shields.io/badge/TOML-9C4121.svg?style=default&logo=TOML&logoColor=white" alt="TOML">
<img src="https://img.shields.io/badge/Rich-FAE742.svg?style=default&logo=Rich&logoColor=black" alt="Rich">
<img src="https://img.shields.io/badge/GNU%20Bash-4EAA25.svg?style=default&logo=GNU-Bash&logoColor=white" alt="GNU%20Bash">
<img src="https://img.shields.io/badge/Python-3776AB.svg?style=default&logo=Python&logoColor=white" alt="Python">
<img src="https://img.shields.io/badge/uv-DE5FE9.svg?style=default&logo=uv&logoColor=white" alt="uv">

</div>

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Getting Started](#getting-started)
  - [Installation](#installation)
  - [Compatibility](#compatibility)
  - [First session](#first-session)
  - [API key](#api-key)
  - [Update and uninstall](#update-and-uninstall)
- [Command reference](#keyboard-and-command-reference)
- [Skills and MCP](#project-instructions-skills-and-mcp)
- [Usage dashboard](#usage-dashboard)
- [Claude API credits](#costs-and-credits)
- [Troubleshooting](#troubleshoot-and-uninstall)
- [Project Structure](#project-structure)
- [Development](#development)

## Overview

Run Claude from a regular Linux, macOS, or Windows terminal, SSH session, or tmux pane. The client uses an Anthropic API key and the official Agent SDK. Eligible monthly Claude API credits can cover these requests once linked to the Claude Console organization that issued the key. [Claude Platform credit policy](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers)

## Features

- Streaming Markdown, UTF-8 input, and inline command completion.
- Attach files and images with `@path`, including wildcards such as `@src/*.py`.
- Named sessions, branching, context inspection and compaction, and configurable tool approvals.
- Local cost estimates, per-session token counts, and a 12-month activity chart.
- Project Skills, trusted MCP servers, custom prompts, and confirmed Git commit and revert commands.

## Getting Started

### Installation

Run this as your regular user. No clone or manual build is needed:

```sh
curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh
```

On Linux, the installer installs missing prerequisites through the system package manager using sudo. On macOS it needs no extra packages and never uses sudo. It then downloads the source from GitHub, then installs uv, Python 3.12 if needed, and the client for the current user. Run the same command again to upgrade.

The client goes into `~/.local/bin` (or `$XDG_BIN_HOME`). At the end, the installer checks whether the shell you ran it from finds `claude-sdk-cli` there. If it doesn't, the installer says so and prints the `export PATH=...` line for the current terminal and the startup file your shell reads: `~/.bash_profile` (or `~/.bash_login` or `~/.profile`, whichever Bash reads at login) and `~/.bashrc` for Bash, `~/.zshrc` for zsh, which is the macOS default, `~/.config/fish/conf.d/claude-sdk-cli.fish` for fish, and `~/.profile` otherwise. By default it leaves those files alone; add `--update-path` to have it add the line once. Terminals and tmux sessions that are already open keep their old PATH, so run the `export` line there or open a new one.

Pass options after `sh -s --`:

```sh
# Install a specific branch, tag, or commit instead of main
curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --ref <branch|tag|commit>
# Linux: skip OS packages when an administrator already provides them
curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --skip-system
# Add ~/.local/bin to PATH in your shell's startup file if your shell can't find the command
curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --update-path
```

`CLAUDE_SDK_CLI_REF=<ref>` works the same as `--ref`. Each [GitHub Release](https://github.com/sparrowzhou/claude-sdk-cli/releases) is named after its tag, such as `v0.3.3`, so `--ref v0.3.3` installs exactly that release. To read the script before running it, download it with `curl -fsSLO https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh`, then run `sh install.sh`.

You can also install from a clone or an extracted ZIP of this repository. Running `./install.sh` there installs that local copy instead of downloading one; add `--ref` to download a different version.

#### Windows

On native Windows, run this in PowerShell as your regular user:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1 | iex"
```

It downloads the source from GitHub, installs uv, Python 3.12 if needed, and the client for the current user, the same way `install.sh` does. It needs no administrator rights and installs no system packages. The client goes into `%USERPROFILE%\.local\bin`. If new terminals won't find `claude-sdk-cli` there, the installer says so and prints the line that adds it to PATH in the current terminal. Pass `--update-path` to add the folder to your user PATH once, so new terminals find it. Options work as a script block:

```powershell
# Install a specific branch, tag, or commit instead of main
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1))) --ref <branch|tag|commit>
# Add %USERPROFILE%\.local\bin to your user PATH if new terminals can't find the command
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1))) --update-path
```

`CLAUDE_SDK_CLI_REF=<ref>` works the same as `--ref`. From a clone, run `powershell -ExecutionPolicy Bypass -File .\install.ps1` to install that local copy.

### Compatibility

#### Linux

| Linux family | Package manager |
|---|---|
| Debian, Ubuntu, and derivatives | apt |
| Fedora, RHEL, Rocky Linux, AlmaLinux, CentOS Stream | dnf or yum |
| Arch and Manjaro | pacman |
| openSUSE | zypper |
| Void Linux (glibc edition) | xbps |

The bundled SDK requires x86-64 or ARM64 with glibc. Alpine and other musl-based systems need a glibc-based environment. Package availability depends on enabled repositories, especially on older enterprise distributions. The installer needs access to package repositories, GitHub, and PyPI. Use `claude-sdk-cli --doctor` to check whether the kernel allows the namespaces needed for Bash, Skills, and MCP. On Ubuntu, systems that restrict unprivileged user namespaces may require a dedicated AppArmor profile for bubblewrap. [Anthropic sandbox setup](https://code.claude.com/docs/en/sandboxing#add-an-apparmor-profile-for-bubblewrap)

#### macOS

macOS 11 or later on Apple silicon or Intel. The installer uses the system's curl, tar, and Bash, and needs access to GitHub and PyPI. Bash, Skills, and MCP use the Seatbelt sandbox built into macOS (`/usr/bin/sandbox-exec`), the same mechanism Claude Code uses there, so there is nothing else to install. Git is only needed for `/commit` and `/rollback`; install it with `xcode-select --install` or Homebrew. Run the installer from a native Terminal on Apple silicon: a shell running under Rosetta installs the Intel build. Seatbelt sandboxes cannot be nested, so if you start the client inside another sandbox, `--doctor` reports isolation as unavailable and Bash, Skills, and MCP stay disabled.

#### Windows

Windows 10 version 1809 or later, or Windows Server 2019 or later, on x64 or ARM64. The SDK publishes no Windows ARM64 build, so on ARM64 the installer uses x64 Python, which Windows runs through emulation. The installer needs access to GitHub, PyPI, and the uv download site. [Git for Windows](https://git-scm.com/downloads/win) is optional: with it, Claude runs commands in Git Bash, and without it, in PowerShell. `/commit` and `/rollback` need Git either way.

Claude Code has no sandbox on native Windows, and neither does this client. Bash, PowerShell, Skills, and MCP stay available, but they run with your own access to the machine, so each command, skill, and MCP call asks for approval, also in `full` mode, and `a` is not offered for commands. File tools work as on Linux and macOS, including the protected paths and `full` mode's automatic project edits. For the sandbox, install the client inside [WSL 2](https://learn.microsoft.com/windows/wsl/install) with `install.sh` and run it there. See [Tool permissions](#tool-permissions) for the details.

### First session

On a server where the client is already installed, start it from the project you want Claude to work on.

```bash
cd ~/projects/my-project
claude-sdk-cli
```

On the first launch, paste your Anthropic API key at the visible key prompt. Enter `y` to save it for future runs. Setup and local commands such as `/help` and `/status` work offline. Sending a message starts a model request.

```text
/new Release review
/permissions read
Summarize the changes in this project.
/sessions
/exit
```

Next time, launch from the same directory and enter `/resume Release review`. Use `?` on an empty prompt to discover commands, or type `/permissions ` and press Tab to list modes with descriptions.

### Startup options

```sh
claude-sdk-cli --version
claude-sdk-cli --model sonnet
claude-sdk-cli --model opus --effort max
claude-sdk-cli --cwd ~/projects/my-project --no-color
claude-sdk-cli --config ~/work/claude-sdk.toml --api-key-source file
```

`--cwd` picks the project for one launch; without it the client uses `[general] project_dir`, or the current directory when that is empty. `--config PATH` (or the `CLAUDE_SDK_CONFIG` variable) reads and saves settings in another file instead of `~/.config/claude-sdk/config.toml`. `--api-key-source` overrides `[auth] api_key_source` for one launch.

### API key

Create an API key in the Claude Console organization linked to your subscription credits. By default (`[auth] api_key_source = "auto"`) the client checks `CLAUDE_SDK_API_KEY` first, then its saved key file. Set `api_key_source = "environment"` to use only the variable, or `"file"` to ignore the variable and use only the saved file. If neither is configured, it prompts for the key and asks whether to save it. The key is visible while you type it. Paste the key itself at the prompt, without shell syntax or quotes. Noninteractive startup requires a configured key.

| Default XDG path | Purpose |
|---|---|
| `~/.config/claude-sdk/config.toml` | Settings |
| `~/.config/claude-sdk/api_key` | Saved API key |
| `~/.config/claude-sdk/system_prompt.md` | Custom instructions for the client |
| `~/.local/share/claude-sdk/engine/` | SDK state and native sessions |
| `~/.local/share/claude-sdk/history` | UTF-8 input history |
| `~/.local/share/claude-sdk/usage.jsonl` | Local token and cost records |
| `~/.local/share/claude-sdk/approvals/` | Tool approvals given with `a`, per session |
| `~/.local/state/claude-sdk/logs/` | Private diagnostics directory |

On Windows these paths are under `%USERPROFILE%`, such as `%USERPROFILE%\.config\claude-sdk\config.toml`, and stay private through the default access control of your user profile. Private directories use mode `700` and private files use `600` on Linux and macOS. The SDK receives the API key, the official Anthropic API endpoint, and its own `CLAUDE_CONFIG_DIR`. The client removes inherited OAuth tokens, provider credentials, proxies, and other conflicting variables. The SDK uses `setting_sources=[]` to isolate the standard Claude Code user settings. System-managed policies still apply. `--doctor` checks configuration locally. Use the Claude Console to check key validity, organization, and credit usage. [SDK Python reference](https://code.claude.com/docs/en/agent-sdk/python) · [Settings scopes](https://code.claude.com/docs/en/settings)

### Update and uninstall

```sh
# Upgrade to the latest main
claude-sdk-cli --update
# Install a specific branch, tag, or commit instead
claude-sdk-cli --update --ref <branch|tag|commit>
# Remove the client, then choose whether to delete your saved data
claude-sdk-cli --uninstall
```

`--update` downloads `install.sh` from main and runs it with `--ref`, so it does exactly what the curl install command does, including installing missing OS packages with sudo on Linux. Both commands work on the copy the installer put in place and refuse to touch a development checkout or a copy installed another way.

On Windows `--update` downloads `install.ps1` instead. Windows can't replace or delete a program while it runs, so the installer, or `uv tool uninstall` for `--uninstall`, opens in a new window and finishes once the client has exited. `--uninstall` on Windows deletes the saved data you chose to delete right away.

`--uninstall` asks before it removes the client. It then lists the XDG directories above and asks separately whether to delete them, which removes your settings, saved API key file, sessions, input history, and usage records. Answer no to keep them for a later reinstall. A config file you chose with `--config` or `CLAUDE_SDK_CONFIG` outside these directories is left in place. Add `--purge` to delete them as part of the first confirmation. In scripts, `--yes` skips the questions and keeps your data unless `--purge` is also given. uv and the Python it installed stay in place for other tools.

## Configuration

The client creates `config.toml` on first use. Edit the file to change startup defaults. Startup flags apply to one launch. The prompt editor saves your custom instructions, the Skills editor saves project files, and the MCP editor saves server definitions. Those edits persist across launches.

```toml
[general]
project_dir = ""            # empty: the directory you start the client in

[auth]
api_key_source = "auto"     # auto, environment, or file

[model]
name = "opus"
effort = "high"

[agent]
permission_policy = "ask"
max_budget_usd = 5.0
streaming = true
load_project_settings = false
sandbox = "auto"            # auto, required, or off
subprocess_isolation = true # false turns off Bash, skills, and MCP

[ui]
color = true
markdown = true
show_tool_calls = true
show_usage = true

[prompt]
custom_prompt_file = ""     # empty: ~/.config/claude-sdk/system_prompt.md

[history]
enabled = true
persist_usage = true
```

### Changing settings while the client runs

Every setting that `/status` shows can be changed from the prompt. `/config` lists them with their current values and the `config.toml` entry each one is saved in. Change one with `/config SETTING VALUE`, which applies to the running client only, or add `save` to also write it to `config.toml` (comments and other entries stay as they are). The setting names are the ones `/status` prints, and `/status` and `/permissions` accept the settings of their own section directly:

```text
/status color off             # this run only
/status markdown off save     # this run, and saved for next time
/permissions sandbox required save
/permissions full save        # same as /config policy full save
/config budget max-usd 10 save
/config project ~/projects/other
/config custom-prompt-file default save
```

Tab completes setting names, values, and `save`. Notes on some settings:

- `project` closes the current session and continues in the new directory with a new session. `default` means the directory you started the client in.
- `api-key-source` applies at launch, so it must be saved: `/status api-key-source file save` takes effect the next time you start the client.
- `sandbox` and `bash-sandbox` set the same option. `bash-sandbox on` means `required`. `sandbox required` fails when isolation is unavailable. With the sandbox off, every Bash command asks first, also in `full` mode.
- `subprocess-isolation off` turns off Bash, skills, and MCP. `on` uses isolation only where it is available; it can't be forced on.
- `custom-prompt-file` can't point at the API key file or a credential or protected location, because its text is sent to the model. Like `config.toml`, the chosen file is protected from the agent's file tools and the Bash sandbox, wherever it is.
- `color on` has no effect while `NO_COLOR` or `--no-color` is set.

These entries are shown but not set with `/config`: `config-file` is chosen at launch with `--config` or `CLAUDE_SDK_CONFIG`; `sdk-auth-source` is what the SDK reports after connecting (the client only accepts its own API key); `resolved-model` is the ID the API used for `name`; `mode` is set by `/plan`; `scope` and `preset` are fixed by the SDK; `session-id` changes with `/resume`, `/new`, and `/branch`; and skills and MCP servers are managed with `/skills` and `/mcp`, which already save.

## Keyboard and command reference

Enter submits a prompt. Alt+Enter or Ctrl+J adds a line. On macOS, Alt+Enter needs the terminal's "Use Option as Meta key" setting; Ctrl+J always works. Use the arrow keys to edit text or browse history. Tab fills in a unique match and prints the completed command with its description. When several candidates match, Tab prints one per line with a description and returns you to the same input. Press `?` on an empty line to list all commands, or after a slash command or prefix for contextual help. The full-width question mark works too. The question-mark shortcut leaves the input intact. Ctrl+C clears input or interrupts a running turn. At an empty prompt, Ctrl+C or Ctrl+D exits.

The terminal supports Unicode input and multiline paste. Rich renders streaming Markdown and keeps completed output in the normal terminal scrollback. Set `NO_COLOR` or pass `--no-color` to disable color. Piped input is processed line by line and tools that require interactive approval are denied.

| Command | Action |
|---|---|
| `/help` | Show commands and keyboard shortcuts |
| `/model [opus, sonnet, haiku, or full ID]` | Show the configured model or change it silently |
| `/effort [default, low, medium, high, xhigh, or max]` | Show or change reasoning effort |
| `/skills [list]`, `/skills edit\|enable\|disable\|remove NAME` | Manage project skills |
| `/mcp [list]`, `/mcp edit\|enable\|disable\|remove NAME` | Manage private MCP server settings |
| `/prompt [show or edit]` | View, create, or edit the custom system prompt |
| `/plan [TASK]` | Enter read-only planning mode and optionally start planning a task |
| `/new [TITLE]` | Start a session with an optional title |
| `/branch [TITLE]` | Copy the current conversation into a new session |
| `/sessions` | List numbered sessions for this project |
| `/resume [NUMBER, TITLE, or UUID]` | List sessions or resume the selected session |
| `/status [SETTING VALUE [save]]` | Show the running configuration, grouped by command, or change a `status` setting |
| `/config [SETTING [VALUE] [save]]` | List settings and where they are saved, or change one; `save` also writes `config.toml` |
| `/usage` | Show the 12-month activity calendar, lifetime and per-session tokens, and costs |
| `/budget [USD]` | Show or change the connection budget |
| `/permissions [read, ask, edit, or full] [save]`, `/permissions SETTING VALUE [save]` | Show or change the tool approval policy and sandbox settings |
| `/context` | Show context usage through the SDK, which may send token-counting requests |
| `/compact [FOCUS]` | Summarize prior messages in the current session through the SDK |
| `/commit MESSAGE` | Preview staged Git changes and confirm a local commit |
| `/rollback REVISION` | Preview a commit and confirm a local Git revert |
| `/clear` | Clear the screen |
| `/exit` | Exit the client |

### Attaching files and images

Type `@` and a path anywhere in a message to send that file's contents with it. Paths are relative to the project, and `~/` and absolute paths work too. Tab completes paths after `@`.

```text
Explain @src/claude_sdk_cli/agent.py
Compare @src/*.py with @README.md
Summarize @docs/**/*.md
What is wrong in @screenshot.png?
Describe @clipboard
```

- **Wildcards:** `*`, `?` and `[...]` match files, and `**` matches any number of directories. Wildcards work inside the project only, skip hidden files and files Git ignores, and attach at most 20 files. The client lists the matched files and asks `Send? [Y/n]` before sending.
- **Images:** PNG, JPEG, GIF and WebP files are sent as images, up to 3.75 MB each. `@clipboard` attaches an image copied to the desktop clipboard (needs `wl-paste` on Wayland or `xclip` on X11, a Mac, or Windows, where it uses Windows PowerShell). Over SSH there is no desktop clipboard, so copy the screenshot to the server and use its path.
- **Text:** other files must be UTF-8 text, up to 256 KiB each and 512 KiB per message. Other binary files are refused.
- **Paths with spaces:** quote them, as in `@"My Notes.md"`, or escape the space with a backslash, as terminals do when a file is dragged in. On Windows a backslash separates folders, as in `@src\app.py`, so quote paths with spaces there.
- **Literal `@`:** write `@@` to send a plain `@`. Words such as `@property` that are not files stay as text, and email addresses are left alone.

Attachments follow the same rules as Claude's Read tool. Protected paths such as `~/.ssh`, `~/.aws`, `.env` and key files are refused, as are files containing an Anthropic API key. A file outside the project is refused in `read` mode and otherwise shown as outside the project with `Send? [y/N]`. Piped input sends wildcard matches without asking and refuses files outside the project.

### Sessions and model settings

Model changes use the SDK's `set_model()` and retain context. Changes to effort, permissions, or budget reconnect using the same session UUID. Each session has an exclusive client lock. If a turn fails midstream, review its state before retrying. The service determines which models and effort levels are available.

Use `/new Database migration` to name a new session. The title is saved with the SDK transcript when the first exchange is recorded. Run `/resume` to list titles, last activity, and UUIDs, with the most recent session first. Use `/resume 1` to open the first item in that list, or use its title or UUID. If titles repeat, use the number or UUID. Running `/resume` without arguments or `/sessions` refreshes the numbering. After `/resume NUMBER, TITLE, or UUID` or `--resume`, the client prints the last three exchanges of that session, dimmed, so you can see where you left off. Each shows your prompt and Claude's final reply for that turn, trimmed to 8 lines; tool calls are summarized as a count when `show_tool_calls` is on, and attachments as a count. If the session was compacted and fewer exchanges remain, a note says so.

`/plan Review the migration path` starts a read-only planning turn. Use `/permissions ask` or `/permissions edit` when you are ready to make changes. `/compact Keep decisions and test results` condenses a conversation with enough history and can incur an API charge. `/branch Alternative design` creates and switches to a named copy of the conversation locally. Both sessions share the same project files, and the original remains available under `/resume`.

### Shortcuts and filtered output

Use unique prefixes for commands and fixed arguments. For example, `/sta` runs `/status` and `/mo son` selects Sonnet. If a prefix is ambiguous, the CLI lists the matches. The `<cr>` row in contextual help describes what Enter will do at the current input.

`/status` shows the active configuration in command sections separated by `!`. Filter local listings with `| include REGEX` or `| exclude REGEX`. For example, `/status | include ^model$|name` shows the model section heading and its name, and `/sessions | include Release` preserves the original session numbers. The expressions are case-sensitive. Filters work on `/status`, `/config`, `/sessions`, `/resume` without a selector, `/help`, `/usage`, and the read-only forms of `/model`, `/effort`, `/permissions`, and `/budget`.

### Custom system prompt

`/prompt` and `/prompt show` display your custom instructions. `/prompt edit` opens an inline editor that starts with the saved text. Enter adds a line, Ctrl+S saves, and Ctrl+C cancels. Save an empty prompt to clear the custom instructions. The SDK appends the saved text to the official Claude Code preset alongside project instructions. The next turn reconnects to the same session if the instructions changed. Reconnecting starts a new connection budget, and rebuilding the system prompt can invalidate its previous cache. [SDK prompt customization](https://code.claude.com/docs/en/agent-sdk/modifying-system-prompts)

## Local Git commands

Stage the intended files with `git add`. In a writable permission mode, enter `/commit Fix startup diagnostics` to see the staged diff. Enter `y` to create the local commit. The client checks the index and HEAD again after confirmation.

To undo a commit, use `/rollback HEAD` or supply its hash. The client shows the selected commit and asks before running `git revert`. This creates a new commit and preserves history. Rollback requires a clean index and clean tracked files. For a conflict, use `git revert --continue` after resolving the files or `git revert --abort` to cancel. For merge commits use native Git to choose the mainline parent. Both local commands require interactive confirmation even in `full` mode.

## Tool permissions

- `read` allows Read, Glob, and Grep within the current project. PreToolUse checks enforce the path restrictions.
- `ask` allows ordinary project reads. Edits, access outside the project, Bash, and MCP calls require approval. Enter `y` to allow once, or `a` to allow what the prompt names for the rest of the session:
  - a project file edit covers edits to all ordinary project files;
  - a Bash command covers later commands made only of the same programs, such as `pytest` or `git status` (subcommands count for tools like `git`, `npm` and `uv`). A command with substitutions, subshells, background jobs or wrappers like `bash -c` is approved as that exact text only;
  - an MCP tool, project skill, or file or directory outside the project covers that tool, skill or path;
  - a file in the Bash sandbox's temp directory (`$TMPDIR`, `/tmp/claude-<uid>`) covers every file in it, so scripts the agent writes there ask once.

  Session approvals survive `/permissions` changes, `/plan` and reconnects, carry over to `/branch`, and are restored by `/resume`; `/new` starts with none. The safety checks below still run first, so an approval never unlocks protected files, `.git`, high-risk commands or sandbox bypasses, and changes to `CLAUDE.md`, `.claude/` and `.mcp.json` ask every time.
- `full` automatically approves ordinary project edits, sandboxed Bash commands passing the policy checks, enabled project skills, and calls to trusted MCP servers. Trusted servers may modify external data. While the Bash sandbox is on, file tools also get what sandboxed Bash already has: reads outside the project (a Glob or Grep whose tree holds protected files still asks) and edits in the sandbox's temp directory. Edits elsewhere outside the project still ask. Protected file rules and isolation requirements still apply. Select it for this run with `/permissions full`, or keep it with `/permissions full save`.
- `edit` allows validated project edits. Changes to project tool settings, access outside the project, and Bash still require approval.
- On native Windows there is no sandbox. Claude Code runs commands through its Bash tool in Git Bash, or its PowerShell tool, and the client checks both the same way. Every command asks for approval in every mode except `read`, which denies it, and `a` is not offered because an earlier approval says nothing about the next command. Enabled skills and trusted MCP tools ask too, also in `full` mode. The client still denies commands that name protected paths, including `%USERPROFILE%`, `$env:APPDATA` and Git Bash `/c/...` spellings, and refuses Windows commands that raise privileges, change access control or system settings, delete recursively, or run encoded PowerShell. The SDK still scrubs credentials from the environment of Bash, hooks, and stdio MCP servers. Without a sandbox, an approved command can read and change anything your Windows account can, so read each one before you approve it.

PreToolUse checks apply even when the SDK would automatically approve an operation. The checks restrict sensitive paths, symlink writes, high-risk commands, background commands, and sandbox bypasses. On Windows, path checks ignore case, accept either separator, and refuse paths that Windows would read differently from how they look: network and device paths (`\\server\share`, `\\?\`), drive-relative paths such as `C:file`, alternate data streams (`file:stream`), names ending in a dot or space, and device names such as `NUL` or `COM1`. Protected paths on Windows also include the Credential Manager, DPAPI, and vault folders under `%APPDATA%` and `%LOCALAPPDATA%`, the gcloud and GitHub CLI folders there, `_netrc`, and `~/.azure`; writes under `%SystemRoot%`, `%ProgramFiles%`, and `%ProgramData%` are blocked. A Bash command that needs approval is limited to 1,800 characters so it can be reviewed; in `full` mode a sandboxed command may be up to 64 KiB, and the text of a quoted heredoc (`<<'EOF'`) fed to a program other than a shell is treated as data for the high-risk command check, though its paths are still checked. Values of `--exclude=` and `--exclude-dir=` are patterns and are not checked as paths. The sandbox blocks Unix sockets, so tools that open one in `$TMPDIR`, such as `tsx`'s command-line runner, fail there; `node --import tsx script.ts` works. Same-user programs can still have access to private data. When subprocess isolation is available, the SDK scrubs credentials from Bash, hooks, and stdio MCP subprocesses. The Bash sandbox (bubblewrap on Linux, Seatbelt on macOS) also limits network and filesystem access: no network, and no access to the client's own config and data, `~/.claude`, or common credential stores such as `~/.ssh`, `~/.aws`, and `~/.config/gh` (plus `~/Library/Keychains` on macOS). Set `sandbox = "required"` to require the sandbox at startup. With `auto`, the client keeps chat and file tools available when isolation is unavailable and disables Bash, skills, and MCP. On macOS the sandbox works out of the box. Its limits differ slightly from Linux. On Linux the client also denies `/proc`, `/sys`, and `/dev` and Bash runs in its own PID namespace. macOS has no `/proc` or `/sys`, so instead the SDK's Seatbelt profile limits device access and keeps sandboxed commands from inspecting processes outside the sandbox. Seatbelt still lets commands talk to the macOS keychain service, so the client can't rule out access to keychain items that macOS releases without a prompt. On Ubuntu, enabling isolation may require an administrator to install `bubblewrap` and `socat` and configure a dedicated AppArmor profile for `/usr/bin/bwrap`. [Ubuntu sandbox setup](https://code.claude.com/docs/en/sandboxing#add-an-apparmor-profile-for-bubblewrap) · [SDK permissions](https://code.claude.com/docs/en/agent-sdk/permissions)

## Project instructions, skills, and MCP

### Project Skills

Use `/skills edit review` to create or edit `.claude/skills/review/SKILL.md` in the current project. Ctrl+S saves and Ctrl+C cancels. Run `/skills enable review` to activate it or `/skills disable review` to keep the file for later. Use `/skills remove review` to delete its `SKILL.md` and clear the project selection after confirmation. Other files in the skill directory are kept. Skill selections are saved in the private client configuration.

The client includes the project-root `CLAUDE.md` or `.claude/CLAUDE.md` in the Claude Code system prompt. To enable a project skill, set `load_project_settings = true` in your existing `[agent]` table and list the approved skill names for the project. The client stages the selected Markdown through an SDK plugin. Project settings, hooks, shell interpolation, plugin code, and project MCP settings are excluded.

```toml
[project_skills]
"/home/me/demo" = ["review"]
```

### MCP servers

Use `/mcp edit docs` to edit the server definition in TOML. Ctrl+S saves and Ctrl+C cancels. Run `/mcp enable docs` when you trust the server, or set `trusted = true` in its definition. Use `/mcp disable docs` to keep the entry for later, or `/mcp remove docs` to delete it. The commands work offline. Changes apply to the next SDK connection.

You can also add servers directly to the client's private configuration. A local stdio server requires an absolute command path. HTTP and SSE servers require HTTPS. An approved server can start or exchange initialization data when the SDK connects. Tool calls require approval in ask and edit modes.

```toml
[mcp.local_example]
trusted = true
type = "stdio"
command = "/home/me/bin/my-mcp-server"
args = []

[mcp.remote_example]
trusted = true
type = "http"
url = "https://example.com/mcp"
```

## Usage dashboard

Run `/usage` to open the local usage report across projects. The overview covers the current UTC month and the previous eleven. Each column is a week, with Monday through Sunday down the left and month names across the top. A square represents one UTC day. Active days are shaded relative to the busiest complete day in the displayed period. Empty days are muted, and future dates are blank. Monochrome terminals use different glyphs. Narrow terminals split the calendar into bands. Totals for months with records appear below the calendar.

**Lifetime tokens** includes all recorded input, output, cache-read and cache-write tokens, including records older than the calendar. The sessions section lists the title, full UUID and recorded token total for each conversation. A session with a ledger entry but no remaining transcript is listed by UUID. A transcript with no ledger entries is marked `not recorded`. Missing counters appear as `unknown` or as a known subtotal plus `unknown`. Resuming or branching a conversation does not add the earlier turns again.

The report shows the latest recorded turn for the selected session. At startup it reads the most recent turn from local history. Session and turn estimates refer to that same record. Run cost starts at zero on each launch. A missing SDK counter is labeled `not reported`; a missing cost estimate or comparison baseline is explained below the totals. The short summary still prints after each turn when `show_usage` is enabled. For a quick lookup, use `/usage | include Lifetime` or filter by a session UUID. Usage comes from this client's ledger. In streaming sessions the SDK reports token counts for the main agent loop. Subagent tokens can be excluded even when their spend is included in the cost estimate. With `persist_usage = false`, the dashboard covers the current run only.

## Costs and credits

Eligible Claude Max, Ultra, and Team plans include monthly API credits. Anthropic currently lists **$100 per month for Max** and **$200 per month for Ultra**. The credits cover Agent SDK requests. Link an eligible subscription to a Claude Console organization, claim the credits, and create an API key in that organization. Enter that key when this client starts. Usage and credit balances are determined by the linked organization. [Claude Platform credit policy](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers)

1. Open Billing in the linked organization and check the amount and expiration under **Promotional credits**. Turn off **Auto-reload** if you want to avoid automatic purchases. [Claude Console Billing](https://platform.claude.com/settings/billing)
2. Open Spend limits, select your workspace under **Workspace limits**, and set a **Monthly spend limit**. Create your API key in that workspace. [Workspace spend limits](https://platform.claude.com/docs/en/manage-claude/workspaces)

`max_budget_usd` limits estimated new spend on the current streaming SDK connection. Reconnecting starts a new budget period. The budget is an SDK stop condition. Use the Console for billing controls. The client computes turn cost from the difference in cumulative SDK costs, and shows `unknown` when it lacks a usable baseline or complete result. Token counts come from the SDK's per-turn usage. [SDK cost tracking](https://code.claude.com/docs/en/agent-sdk/cost-tracking)

## Troubleshoot and uninstall

- Run `claude-sdk-cli --doctor` for a local check of Python, SDK, whether `claude-sdk-cli` on PATH is this copy, key configuration, terminal encoding, file permissions, and subprocess isolation. The check makes no model request.
- If the install finished but `claude-sdk-cli` says `command not found`, `~/.local/bin` isn't on your PATH. This happens, for example, on Ubuntu servers with a `~/.bash_profile`, because Bash then skips the `~/.profile` that would add it. Run `export PATH="$HOME/.local/bin:$PATH"` in that terminal, and rerun the install command with `--update-path` (or add that line to your startup file yourself) so new terminals find it. `--update` reports the same problem.
- On Windows, if `claude-sdk-cli` is not recognized, run the line the installer printed, such as `$env:Path = "$HOME\.local\bin;$env:Path"`, and rerun the install command with `--update-path` so new terminals find it. If the client asks for a UTF-8 terminal, set `PYTHONUTF8=1` and start it again. Windows Terminal is recommended.
- If text is garbled, run `claude-sdk-cli --doctor` and `locale charmap`. Use UTF-8 in your terminal, SSH session, and tmux, and choose a font with the glyphs you need.
- For a 401, check whether the API key is complete, revoked, or expired. For a 403, check the organization, workspace, role, and model. [Claude API errors](https://platform.claude.com/docs/en/api/errors)
- If the SDK reports a bubblewrap error, restart the updated client and use `claude-sdk-cli --doctor` to check isolation support.
- On macOS, if `--doctor` reports isolation as unavailable, check that `/usr/bin/sandbox-exec` exists and that the client isn't running inside another sandbox, such as an app's built-in terminal that sandboxes its children.
- On macOS, the client uses the same XDG paths as on Linux (`~/.config/claude-sdk`, `~/.local/share/claude-sdk`, `~/.local/state/claude-sdk`), not `~/Library`.
- If a key file has the wrong permissions, check its owner and set its mode with `chmod 600 ~/.config/claude-sdk/api_key`.
- Run `claude-sdk-cli --uninstall` to uninstall. Exit all other client instances first. It asks before deleting saved state, which includes session history. If the command itself no longer starts, run `uv tool uninstall claude-sdk-cli` and remove the XDG directories listed above yourself.

## Project Structure

```text
└── claude-sdk-cli/
    ├── .github
    │   └── workflows
    │       ├── ci.yml
    │       └── release.yml
    ├── README.md
    ├── README.zh-CN.md
    ├── install.ps1
    ├── install.sh
    ├── packaging
    │   └── bwrap.apparmor
    ├── pyproject.toml
    ├── src
    │   └── claude_sdk_cli
    ├── tests
    │   └── test_usage.py
    └── uv.lock
```

## Development

```sh
uv sync --locked
uv run --locked claude-sdk-cli
```

`pyproject.toml` defines the package and `uv.lock` pins its dependencies. The implementation is in `src/claude_sdk_cli/` and tests are in `tests/`. The runtime uses four direct Python dependencies.

| Package | Locked version | Purpose |
|---|---|---|
| claude-agent-sdk | 0.2.190 | Claude sessions, bundled engine, tools and permissions |
| prompt-toolkit | 3.0.53 | Input editing, history, completion and approvals |
| rich | 15.0.0 | Terminal output, Markdown and syntax highlighting |
| tomlkit | 0.15.3 | Save configuration edits while preserving TOML comments |

The development group adds pytest 9.2.0. Hatchling builds the distribution. Use `uv tree --locked --no-dev` for the runtime dependency tree or `uv tree --locked` to include the test dependencies.

Run `uv run --locked pytest -q` for the default suite. It runs on Linux, macOS, and Windows. On Linux and macOS it includes Chinese input, editing and multiline paste through a pseudo-terminal, plus session handling, tool permissions, Git commands and usage accounting. On Windows it skips the pseudo-terminal, `install.sh`, and sandbox tests and runs `tests/test_windows.py`, which checks the Windows path and command rules on real Windows paths. CI also runs `install.ps1` with Windows PowerShell 5.1 at each pull request's commit.

On Linux with working bubblewrap, run the bundled Claude engine check with outbound networking disabled. The test uses a temporary project and a dummy key to check Skill discovery and local MCP startup.

```sh
(
  test_root=$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/claude-sdk-check-XXXXXX") || exit 1
  trap 'rmdir -- "$test_root"' EXIT
  bwrap --unshare-net --dev-bind / / --tmpfs "$test_root" --setenv SDK_CLI_OFFLINE_ENGINES 1 \
    -- .venv/bin/python -m pytest --basetemp="$test_root/work" -q
)
```

On macOS there is no unprivileged way to take the network away from a whole process tree without wrapping it in Seatbelt, and Seatbelt can't be nested, so the engine's own Bash sandbox would then be unavailable. Run the same check without network isolation instead. It uses a dummy API key, so no model request can succeed or be billed.

```sh
SDK_CLI_OFFLINE_ENGINES=1 uv run --locked pytest tests/test_installed_claude.py -q
```

### Cutting a release

Pushing a tag of the form `vX.Y.Z` runs `.github/workflows/release.yml`. The workflow checks that the tag matches `version` in `pyproject.toml`, builds the wheel and sdist, and publishes a GitHub Release titled with the tag. The release notes start with the one-line install command for that tag, followed by notes GitHub generates from the merged pull requests and commits since the previous tag.

1. Set `version` in `pyproject.toml`, run `uv lock` so `uv.lock` records it, and commit both to `main`.
2. Tag that commit and push the tag:

   ```sh
   git tag -a v0.4.1 -m "v0.4.1"
   git push origin v0.4.1
   ```

If the tag and `pyproject.toml` disagree, the workflow fails and publishes nothing. Delete the tag, fix the version, and tag again. To publish a Release for a tag that already exists, open the Release workflow on the Actions tab, choose **Run workflow**, and enter the tag.

## Acknowledgments

The README layout was generated in ReadmeAI's offline mode and edited for this project. [ReadmeAI](https://github.com/eli64s/readme-ai)
