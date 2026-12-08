<div align="center">

# claude-sdk-cli

<p><a href="README.md">English</a> | <b>简体中文</b></p>

<p>一个基于 Claude Agent SDK 的轻量级 Linux、macOS 和 Windows 命令行客户端，支持流式对话、命名会话、工具审批和本地用量统计。</p>

<img src="https://img.shields.io/badge/TOML-9C4121.svg?style=default&logo=TOML&logoColor=white" alt="TOML">
<img src="https://img.shields.io/badge/Rich-FAE742.svg?style=default&logo=Rich&logoColor=black" alt="Rich">
<img src="https://img.shields.io/badge/GNU%20Bash-4EAA25.svg?style=default&logo=GNU-Bash&logoColor=white" alt="GNU%20Bash">
<img src="https://img.shields.io/badge/Python-3776AB.svg?style=default&logo=Python&logoColor=white" alt="Python">
<img src="https://img.shields.io/badge/uv-DE5FE9.svg?style=default&logo=uv&logoColor=white" alt="uv">

</div>

## 目录

- [概述](#概述)
- [功能](#功能)
- [快速开始](#快速开始)
  - [安装](#安装)
  - [兼容性](#兼容性)
  - [第一次会话](#第一次会话)
  - [API 密钥](#api-密钥)
  - [升级与卸载](#升级与卸载)
- [命令参考](#键盘与命令参考)
- [Skills 与 MCP](#项目指令skills-和-mcp)
- [用量面板](#用量面板)
- [Claude API 额度](#费用与额度)
- [故障排查](#故障排查与卸载)
- [项目结构](#项目结构)
- [开发](#开发)

## 概述

在普通的 Linux、macOS 或 Windows 终端、SSH 会话或 tmux 窗格中运行 Claude。客户端使用 Anthropic API 密钥和官方 Agent SDK。符合条件的每月 Claude API 额度在关联到签发该密钥的 Claude Console 组织后，可以用来支付这些请求。[Claude Platform 额度政策](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers)

## 功能

- 流式 Markdown 输出、UTF-8 输入和行内命令补全。
- 用 `@path` 附加文件和图片，支持 `@src/*.py` 这样的通配符。
- 命名会话、会话分支、上下文查看与压缩，以及可配置的工具审批。
- 本地费用估算、按会话统计的 token 数，以及 12 个月的活动图。
- 项目 Skills、受信任的 MCP 服务器、自定义提示词，以及需要确认的 Git 提交和回滚命令。

## 快速开始

### 安装

用普通用户身份运行下面的命令，无需克隆仓库或手动构建：

```sh
curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh
```

在 Linux 上，安装脚本会通过系统包管理器并使用 sudo 安装缺少的前置依赖。在 macOS 上它不需要额外的包，也从不使用 sudo。随后它会从 GitHub 下载源码，再为当前用户安装 uv、所需的 Python 3.12 以及客户端本身。再次运行同一条命令即可升级。

客户端会安装到 `~/.local/bin`（或 `$XDG_BIN_HOME`）。最后，安装脚本会检查你运行它的那个 shell 能否在那里找到 `claude-sdk-cli`。如果找不到，它会提示你，并打印出当前终端可用的 `export PATH=...` 命令行，以及你的 shell 读取的启动文件：Bash 是 `~/.bash_profile`（或 `~/.bash_login`、`~/.profile`，取 Bash 登录时读取的那个）和 `~/.bashrc`，zsh（macOS 默认 shell）是 `~/.zshrc`，fish 是 `~/.config/fish/conf.d/claude-sdk-cli.fish`，其他 shell 是 `~/.profile`。默认情况下它不会修改这些文件；加上 `--update-path` 可以让它把这一行添加一次。已经打开的终端和 tmux 会话仍使用旧的 PATH，请在其中运行那条 `export` 命令，或者新开一个终端。

在 `sh -s --` 后面传入选项：

```sh
# Install a specific branch, tag, or commit instead of main
curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --ref <branch|tag|commit>
# Linux: skip OS packages when an administrator already provides them
curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --skip-system
# Add ~/.local/bin to PATH in your shell's startup file if your shell can't find the command
curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --update-path
```

`CLAUDE_SDK_CLI_REF=<ref>` 的作用与 `--ref` 相同。每个 [GitHub Release](https://github.com/sparrowzhou/claude-sdk-cli/releases) 都以其标签命名，例如 `v0.3.3`，因此 `--ref v0.3.3` 会安装该版本。如果想先阅读脚本再运行，可以用 `curl -fsSLO https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh` 下载，然后运行 `sh install.sh`。

你也可以从本仓库的克隆或解压后的 ZIP 安装。在那里运行 `./install.sh` 会安装这份本地副本，而不是另外下载一份；加上 `--ref` 则会下载其他版本。

#### Windows

在原生 Windows 上，以普通用户身份在 PowerShell 中运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1 | iex"
```

它和 `install.sh` 一样，从 GitHub 下载源码，并为当前用户安装 uv、所需的 Python 3.12 以及客户端本身。它不需要管理员权限，也不安装任何系统软件包。客户端会安装到 `%USERPROFILE%\.local\bin`。如果新终端在那里找不到 `claude-sdk-cli`，安装脚本会提示你，并打印出在当前终端把它加入 PATH 的命令行。传入 `--update-path` 可以把该文件夹一次性加入你的用户 PATH，让新终端也能找到它。选项要以脚本块的方式传入：

```powershell
# Install a specific branch, tag, or commit instead of main
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1))) --ref <branch|tag|commit>
# Add %USERPROFILE%\.local\bin to your user PATH if new terminals can't find the command
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1))) --update-path
```

`CLAUDE_SDK_CLI_REF=<ref>` 的作用与 `--ref` 相同。在克隆的仓库中运行 `powershell -ExecutionPolicy Bypass -File .\install.ps1` 会安装这份本地副本。

### 兼容性

#### Linux

| Linux 发行版系列 | 包管理器 |
|---|---|
| Debian、Ubuntu 及其衍生版 | apt |
| Fedora、RHEL、Rocky Linux、AlmaLinux、CentOS Stream | dnf 或 yum |
| Arch 和 Manjaro | pacman |
| openSUSE | zypper |
| Void Linux（glibc 版） | xbps |

内置的 SDK 需要 x86-64 或 ARM64 架构以及 glibc。Alpine 和其他基于 musl 的系统需要一个基于 glibc 的环境。软件包能否安装取决于已启用的软件源，在较旧的企业发行版上尤其如此。安装脚本需要能访问软件源、GitHub 和 PyPI。用 `claude-sdk-cli --doctor` 检查内核是否允许 Bash、Skills 和 MCP 所需的命名空间。在 Ubuntu 上，如果系统限制了非特权用户命名空间，可能需要为 bubblewrap 配置专用的 AppArmor 配置文件。[Anthropic 沙箱设置](https://code.claude.com/docs/en/sandboxing#add-an-apparmor-profile-for-bubblewrap)

#### macOS

需要 macOS 11 或更高版本，Apple 芯片或 Intel 均可。安装脚本使用系统自带的 curl、tar 和 Bash，需要能访问 GitHub 和 PyPI。Bash、Skills 和 MCP 使用 macOS 内置的 Seatbelt 沙箱（`/usr/bin/sandbox-exec`），也就是 Claude Code 在 macOS 上使用的同一机制，所以无需另外安装任何东西。只有 `/commit` 和 `/rollback` 需要 Git；可以用 `xcode-select --install` 或 Homebrew 安装。在 Apple 芯片的 Mac 上，请从原生终端运行安装脚本：在 Rosetta 下运行的 shell 会安装 Intel 版本。Seatbelt 沙箱不能嵌套，所以如果你在另一个沙箱内启动客户端，`--doctor` 会报告隔离不可用，Bash、Skills 和 MCP 会保持禁用。

#### Windows

需要 Windows 10 1809 或更高版本，或 Windows Server 2019 或更高版本，x64 或 ARM64 均可。SDK 没有发布 Windows ARM64 版本，所以在 ARM64 上安装脚本会使用 x64 的 Python，由 Windows 通过模拟运行。安装脚本需要能访问 GitHub、PyPI 和 uv 的下载站点。[Git for Windows](https://git-scm.com/downloads/win) 是可选的：装了它，Claude 在 Git Bash 中运行命令；没装则在 PowerShell 中运行。无论哪种情况，`/commit` 和 `/rollback` 都需要 Git。

Claude Code 在原生 Windows 上没有沙箱，本客户端也没有。Bash、PowerShell、Skills 和 MCP 仍然可用，但它们以你自己对这台机器的权限运行，所以每条命令、每个 Skill 和每次 MCP 调用都会请求审批，`full` 模式下也是如此，而且命令不提供 `a` 选项。文件工具的行为与 Linux 和 macOS 相同，包括受保护路径和 `full` 模式下自动批准的项目编辑。如需沙箱，请在 [WSL 2](https://learn.microsoft.com/windows/wsl/install) 中用 `install.sh` 安装客户端并在那里运行。详情见[工具权限](#工具权限)。

### 第一次会话

在已经安装好客户端的服务器上，从你想让 Claude 处理的项目目录启动它。

```bash
cd ~/projects/my-project
claude-sdk-cli
```

首次启动时，在显示明文的密钥提示处粘贴你的 Anthropic API 密钥。输入 `y` 保存，以后运行时就不用再输入。设置以及 `/help`、`/status` 等本地命令可以离线使用。发送消息时才会发起模型请求。

```text
/new Release review
/permissions read
Summarize the changes in this project.
/sessions
/exit
```

下次从同一目录启动，然后输入 `/resume Release review`。在空提示符下输入 `?` 可以查看可用命令，或者输入 `/permissions ` 后按 Tab，列出各模式及其说明。

### 启动选项

```sh
claude-sdk-cli --version
claude-sdk-cli --model sonnet
claude-sdk-cli --model opus --effort max
claude-sdk-cli --cwd ~/projects/my-project --no-color
claude-sdk-cli --config ~/work/claude-sdk.toml --api-key-source file
```

`--cwd` 为单次启动指定项目；不带它时，客户端使用 `[general] project_dir`，该项为空时使用当前目录。`--config PATH`（或 `CLAUDE_SDK_CONFIG` 变量）改为在另一个文件中读取和保存设置，而不是 `~/.config/claude-sdk/config.toml`。`--api-key-source` 为单次启动覆盖 `[auth] api_key_source`。

### API 密钥

在关联了订阅额度的 Claude Console 组织中创建 API 密钥。默认情况下（`[auth] api_key_source = "auto"`），客户端先检查 `CLAUDE_SDK_API_KEY`，再检查它保存的密钥文件。设置 `api_key_source = "environment"` 只使用该变量，设置为 `"file"` 则忽略该变量，只使用保存的文件。如果两者都没有配置，它会提示你输入密钥，并询问是否保存。输入时密钥是可见的。在提示处粘贴密钥本身，不要带 shell 语法或引号。非交互式启动需要事先配置好密钥。

| 默认 XDG 路径 | 用途 |
|---|---|
| `~/.config/claude-sdk/config.toml` | 设置 |
| `~/.config/claude-sdk/api_key` | 保存的 API 密钥 |
| `~/.config/claude-sdk/system_prompt.md` | 客户端的自定义指令 |
| `~/.local/share/claude-sdk/engine/` | SDK 状态和原生会话 |
| `~/.local/share/claude-sdk/history` | UTF-8 输入历史 |
| `~/.local/share/claude-sdk/usage.jsonl` | 本地 token 和费用记录 |
| `~/.local/share/claude-sdk/approvals/` | 用 `a` 给出的工具审批，按会话保存 |
| `~/.local/state/claude-sdk/logs/` | 私有诊断目录 |

在 Windows 上，这些路径位于 `%USERPROFILE%` 下，例如 `%USERPROFILE%\.config\claude-sdk\config.toml`，并依靠用户配置文件默认的访问控制保持私有。在 Linux 和 macOS 上，私有目录的权限是 `700`，私有文件是 `600`。SDK 会收到 API 密钥、官方 Anthropic API 端点以及它自己的 `CLAUDE_CONFIG_DIR`。客户端会移除继承来的 OAuth 令牌、其他服务商的凭据、代理设置以及其他会冲突的变量。SDK 使用 `setting_sources=[]` 来隔离标准的 Claude Code 用户设置。系统管理的策略仍然生效。`--doctor` 只在本地检查配置。密钥是否有效、所属组织和额度使用情况，请到 Claude Console 查看。[SDK Python 参考](https://code.claude.com/docs/en/agent-sdk/python) · [设置作用域](https://code.claude.com/docs/en/settings)

### 升级与卸载

```sh
# Upgrade to the latest main
claude-sdk-cli --update
# Install a specific branch, tag, or commit instead
claude-sdk-cli --update --ref <branch|tag|commit>
# Remove the client, then choose whether to delete your saved data
claude-sdk-cli --uninstall
```

`--update` 会从 main 下载 `install.sh` 并带上 `--ref` 运行，所以它做的事情和 curl 安装命令完全一样，包括在 Linux 上用 sudo 安装缺少的系统软件包。这两个命令只作用于安装脚本放置的那份副本，不会动开发用的检出目录或用其他方式安装的副本。

在 Windows 上，`--update` 改为下载 `install.ps1`。Windows 无法替换或删除正在运行的程序，所以安装脚本（`--uninstall` 时则是 `uv tool uninstall`）会在新窗口中打开，并在客户端退出后完成。在 Windows 上，`--uninstall` 会立即删除你选择删除的已保存数据。

`--uninstall` 会先询问再移除客户端。然后它会列出上面的 XDG 目录，并单独询问是否删除它们；删除会清掉你的设置、保存的 API 密钥文件、会话、输入历史和用量记录。回答 no 可以保留它们，方便以后重新安装。用 `--config` 或 `CLAUDE_SDK_CONFIG` 指定、位于这些目录之外的配置文件会保留在原处。加上 `--purge` 会在第一次确认时一并删除这些目录。在脚本中，`--yes` 会跳过所有询问，并保留你的数据，除非同时给了 `--purge`。uv 和它安装的 Python 会保留，供其他工具使用。

## 配置

客户端在首次使用时创建 `config.toml`。编辑这个文件可以修改启动默认值。启动参数只对单次启动生效。提示词编辑器保存你的自定义指令，Skills 编辑器保存项目文件，MCP 编辑器保存服务器定义。这些修改在多次启动之间都会保留。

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

### 在客户端运行时修改设置

`/status` 显示的每一项设置都可以在提示符下修改。`/config` 列出这些设置、它们的当前值，以及每项保存在 `config.toml` 中的哪个条目。用 `/config SETTING VALUE` 修改一项，只作用于正在运行的客户端；加上 `save` 则同时写入 `config.toml`（注释和其他条目保持不变）。设置名称就是 `/status` 打印的那些名称，而 `/status` 和 `/permissions` 可以直接修改各自分节中的设置：

```text
/status color off             # this run only
/status markdown off save     # this run, and saved for next time
/permissions sandbox required save
/permissions full save        # same as /config policy full save
/config budget max-usd 10 save
/config project ~/projects/other
/config custom-prompt-file default save
```

Tab 可以补全设置名称、取值和 `save`。部分设置的说明：

- `project` 会关闭当前会话，并在新目录中以新会话继续。`default` 表示你启动客户端时所在的目录。
- `api-key-source` 在启动时生效，所以必须保存：`/status api-key-source file save` 会在下次启动客户端时生效。
- `sandbox` 和 `bash-sandbox` 设置的是同一个选项。`bash-sandbox on` 等同于 `required`。`sandbox required` 在隔离不可用时会失败。沙箱关闭时，每条 Bash 命令都会先询问，`full` 模式下也是如此。
- `subprocess-isolation off` 会关闭 Bash、Skills 和 MCP。`on` 只在隔离可用的地方使用隔离，无法强制开启。
- `custom-prompt-file` 不能指向 API 密钥文件或凭据、受保护的位置，因为它的文本会发送给模型。和 `config.toml` 一样，所选文件无论在哪里，都受到保护，agent 的文件工具和 Bash 沙箱都无法访问。
- 设置了 `NO_COLOR` 或 `--no-color` 时，`color on` 不起作用。

以下条目会显示，但不能用 `/config` 设置：`config-file` 在启动时用 `--config` 或 `CLAUDE_SDK_CONFIG` 选择；`sdk-auth-source` 是 SDK 连接后报告的来源（客户端只接受它自己的 API 密钥）；`resolved-model` 是 API 实际为 `name` 使用的 ID；`mode` 由 `/plan` 设置；`scope` 和 `preset` 由 SDK 固定；`session-id` 会随 `/resume`、`/new` 和 `/branch` 变化；Skills 和 MCP 服务器用 `/skills` 和 `/mcp` 管理，它们本身就会保存。

## 键盘与命令参考

Enter 提交提示。Alt+Enter 或 Ctrl+J 换行。在 macOS 上，Alt+Enter 需要在终端里打开“将 Option 键用作 Meta 键”设置；Ctrl+J 始终可用。用方向键编辑文本或浏览历史。Tab 会补全唯一的匹配项，并打印补全后的命令及其说明。有多个候选项时，Tab 会逐行打印它们及其说明，然后回到原来的输入。在空行上按 `?` 列出所有命令，在斜杠命令或前缀后按 `?` 则显示上下文帮助。全角问号同样有效。问号快捷键不会改动已输入的内容。Ctrl+C 清空输入或中断正在进行的对话轮次。在空提示符下，Ctrl+C 或 Ctrl+D 退出。

终端支持 Unicode 输入和多行粘贴。Rich 渲染流式 Markdown，并把已完成的输出保留在终端正常的回滚缓冲区里。设置 `NO_COLOR` 或传入 `--no-color` 可以关闭颜色。管道输入按行处理，需要交互审批的工具会被拒绝。

| 命令 | 作用 |
|---|---|
| `/help` | 显示命令和键盘快捷键 |
| `/model [opus, sonnet, haiku, or full ID]` | 显示当前配置的模型，或静默切换模型 |
| `/effort [default, low, medium, high, xhigh, or max]` | 显示或修改推理强度 |
| `/skills [list]`, `/skills edit\|enable\|disable\|remove NAME` | 管理项目 Skills |
| `/mcp [list]`, `/mcp edit\|enable\|disable\|remove NAME` | 管理私有的 MCP 服务器设置 |
| `/prompt [show or edit]` | 查看、创建或编辑自定义系统提示词 |
| `/plan [TASK]` | 进入只读规划模式，可选择立即开始规划某个任务 |
| `/new [TITLE]` | 新建会话，可选填标题 |
| `/branch [TITLE]` | 把当前对话复制到一个新会话 |
| `/sessions` | 列出本项目的编号会话 |
| `/resume [NUMBER, TITLE, or UUID]` | 列出会话，或恢复所选会话 |
| `/status [SETTING VALUE [save]]` | 按命令分组显示当前运行配置，或修改 `status` 中的某项设置 |
| `/config [SETTING [VALUE] [save]]` | 列出各项设置及其保存位置，或修改其中一项；`save` 同时写入 `config.toml` |
| `/usage` | 显示 12 个月活动日历、累计和各会话的 token 数以及费用 |
| `/budget [USD]` | 显示或修改连接预算 |
| `/permissions [read, ask, edit, or full] [save]`, `/permissions SETTING VALUE [save]` | 显示或修改工具审批策略和沙箱设置 |
| `/context` | 通过 SDK 显示上下文用量，可能会发送 token 计数请求 |
| `/compact [FOCUS]` | 通过 SDK 总结当前会话中之前的消息 |
| `/commit MESSAGE` | 预览已暂存的 Git 改动，并确认后创建本地提交 |
| `/rollback REVISION` | 预览某个提交，并确认后在本地执行 Git revert |
| `/clear` | 清屏 |
| `/exit` | 退出客户端 |

### 附加文件和图片

在消息中任意位置输入 `@` 加路径，就会把该文件的内容随消息一起发送。路径相对于项目目录，也可以用 `~/` 和绝对路径。在 `@` 后按 Tab 可以补全路径。

```text
Explain @src/claude_sdk_cli/agent.py
Compare @src/*.py with @README.md
Summarize @docs/**/*.md
What is wrong in @screenshot.png?
Describe @clipboard
```

- **通配符：** `*`、`?` 和 `[...]` 匹配文件，`**` 匹配任意层级的目录。通配符只在项目内生效，会跳过隐藏文件和被 Git 忽略的文件，一次最多附加 20 个文件。客户端会列出匹配到的文件，并在发送前询问 `Send? [Y/n]`。
- **图片：** PNG、JPEG、GIF 和 WebP 文件作为图片发送，每个最大 3.75 MB。`@clipboard` 会附加复制到桌面剪贴板的图片（Wayland 上需要 `wl-paste`，X11 上需要 `xclip`，Mac 上直接可用；Windows 上通过 Windows PowerShell 读取）。通过 SSH 连接时没有桌面剪贴板，请把截图复制到服务器上，然后使用它的路径。
- **文本：** 其他文件必须是 UTF-8 文本，每个最大 256 KiB，每条消息合计最大 512 KiB。其他二进制文件会被拒绝。
- **含空格的路径：** 用引号括起来，例如 `@"My Notes.md"`，或者像把文件拖进终端时那样，用反斜杠转义空格。在 Windows 上反斜杠用来分隔文件夹，例如 `@src\app.py`，所以在那里请用引号括起含空格的路径。
- **字面 `@`：** 写 `@@` 来发送一个普通的 `@`。`@property` 这类不是文件的词会保留为文本，电子邮件地址也不受影响。

附件遵循与 Claude 的 Read 工具相同的规则。`~/.ssh`、`~/.aws`、`.env` 和密钥文件等受保护路径会被拒绝，包含 Anthropic API 密钥的文件也会被拒绝。项目外的文件在 `read` 模式下会被拒绝，其他模式下会标明它在项目外，并询问 `Send? [y/N]`。管道输入时，通配符匹配的文件不经询问直接发送，项目外的文件则会被拒绝。

### 会话与模型设置

切换模型使用 SDK 的 `set_model()`，会保留上下文。修改推理强度、权限或预算会用同一个会话 UUID 重新连接。每个会话都有一个独占的客户端锁。如果某一轮在中途失败，请先检查它的状态再重试。可用的模型和推理强度由服务端决定。

用 `/new Database migration` 给新会话命名。标题会在记录第一轮对话时随 SDK 记录一起保存。运行 `/resume` 会列出标题、最后活动时间和 UUID，最近的会话排在最前。用 `/resume 1` 打开列表中的第一项，也可以用它的标题或 UUID。如果标题重复，请用编号或 UUID。不带参数运行 `/resume` 或运行 `/sessions` 会刷新编号。执行 `/resume NUMBER, TITLE, or UUID` 或 `--resume` 后，客户端会以暗色打印该会话最近的三轮对话，方便你看到上次停在哪里。每一轮显示你的提示和 Claude 在该轮的最终回复，截取到 8 行；开启 `show_tool_calls` 时，工具调用汇总为一个数量，附件也汇总为数量。如果会话被压缩过、剩下的轮次不足三轮，会有提示说明。

`/plan Review the migration path` 开始一个只读的规划轮次。准备好修改时，使用 `/permissions ask` 或 `/permissions edit`。`/compact Keep decisions and test results` 会压缩历史足够长的对话，可能产生 API 费用。`/branch Alternative design` 会在本地创建对话的一个命名副本并切换过去。两个会话共享同一份项目文件，原会话仍可通过 `/resume` 打开。

### 简写与输出过滤

命令和固定参数可以使用唯一前缀。例如 `/sta` 会运行 `/status`，`/mo son` 会选择 Sonnet。如果前缀有歧义，CLI 会列出所有匹配项。上下文帮助中的 `<cr>` 行说明在当前输入下按 Enter 会做什么。

`/status` 按命令分节显示当前配置，各节之间用 `!` 分隔。用 `| include REGEX` 或 `| exclude REGEX` 过滤本地列表。例如，`/status | include ^model$|name` 显示 model 一节的标题和其中的 name，`/sessions | include Release` 会保留原来的会话编号。表达式区分大小写。过滤适用于 `/status`、`/config`、`/sessions`、不带选择参数的 `/resume`、`/help`、`/usage`，以及 `/model`、`/effort`、`/permissions` 和 `/budget` 的只读形式。

### 自定义系统提示词

`/prompt` 和 `/prompt show` 显示你的自定义指令。`/prompt edit` 打开一个行内编辑器，初始内容是已保存的文本。Enter 换行，Ctrl+S 保存，Ctrl+C 取消。保存空内容即可清除自定义指令。SDK 会把保存的文本与项目指令一起附加到官方 Claude Code 预设提示词之后。如果指令有变化，下一轮会重新连接到同一个会话。重新连接会开始新的连接预算，而重建系统提示词可能使之前的缓存失效。[SDK 提示词定制](https://code.claude.com/docs/en/agent-sdk/modifying-system-prompts)

## 本地 Git 命令

先用 `git add` 暂存要提交的文件。在可写的权限模式下，输入 `/commit Fix startup diagnostics` 查看已暂存的 diff。输入 `y` 创建本地提交。确认之后，客户端会再次检查索引和 HEAD。

要撤销一个提交，使用 `/rollback HEAD` 或提供它的哈希。客户端会显示所选提交，并在运行 `git revert` 前询问。这会创建一个新提交并保留历史。回滚要求索引和已跟踪文件都是干净的。遇到冲突时，解决文件后用 `git revert --continue` 继续，或用 `git revert --abort` 取消。合并提交请用原生 Git 选择主线父提交。即使在 `full` 模式下，这两个本地命令也都需要交互确认。

## 工具权限

- `read` 允许在当前项目内使用 Read、Glob 和 Grep。路径限制由 PreToolUse 检查强制执行。
- `ask` 允许普通的项目读取。编辑、访问项目外内容、Bash 和 MCP 调用都需要审批。输入 `y` 允许一次，或输入 `a`，在本会话剩余时间内允许提示中所指的那一类操作：
  - 编辑一个项目文件，会放行对所有普通项目文件的编辑；
  - 一条 Bash 命令，会放行之后只由相同程序组成的命令，例如 `pytest` 或 `git status`（对于 `git`、`npm` 和 `uv` 这类工具，子命令也算在内）。包含替换、子 shell、后台任务或 `bash -c` 这类包装的命令，只按那段确切文本放行；
  - 一个 MCP 工具、项目 Skill，或项目外的文件或目录，会放行该工具、Skill 或路径；
  - Bash 沙箱临时目录（`$TMPDIR`、`/tmp/claude-<uid>`）中的一个文件，会放行该目录下的所有文件，因此 agent 在那里写的脚本只会询问一次。

  会话审批在 `/permissions` 切换、`/plan` 和重新连接后依然有效，会带入 `/branch`，并由 `/resume` 恢复；`/new` 则从零开始。下面的安全检查始终先执行，所以审批永远不会解锁受保护文件、`.git`、高风险命令或绕过沙箱的操作，而对 `CLAUDE.md`、`.claude/` 和 `.mcp.json` 的修改每次都会询问。
- `full` 自动批准普通的项目编辑、通过策略检查的沙箱内 Bash 命令、已启用的项目 Skills，以及对受信任 MCP 服务器的调用。受信任的服务器可能会修改外部数据。Bash 沙箱开启时，文件工具也获得沙箱内 Bash 已有的权限：读取项目外内容（Glob 或 Grep 的搜索范围内含有受保护文件时仍会询问），以及在沙箱临时目录中编辑。在项目外其他位置的编辑仍会询问。受保护文件规则和隔离要求依然适用。用 `/permissions full` 为本次运行选择该模式，或用 `/permissions full save` 保留该设置。
- `edit` 允许经过校验的项目编辑。修改项目工具设置、访问项目外内容和 Bash 仍需审批。
- 原生 Windows 上没有沙箱。Claude Code 通过其 Bash 工具在 Git Bash 中运行命令，或通过其 PowerShell 工具运行，客户端对两者做同样的检查。除 `read` 模式会拒绝命令外，每种模式下每条命令都会请求审批，而且不提供 `a`，因为之前的审批说明不了下一条命令。已启用的 Skills 和受信任的 MCP 工具也会询问，`full` 模式下同样如此。客户端仍会拒绝涉及受保护路径的命令，包括 `%USERPROFILE%`、`$env:APPDATA` 和 Git Bash 的 `/c/...` 写法，并拒绝提升权限、修改访问控制或系统设置、递归删除或运行编码 PowerShell 的 Windows 命令。SDK 仍会从 Bash、hooks 和 stdio MCP 服务器的环境中清除凭据。没有沙箱时，获批的命令可以读取和修改你的 Windows 账户能访问的任何内容，所以批准前请逐条阅读。

即使 SDK 会自动批准某个操作，PreToolUse 检查仍然生效。这些检查会限制敏感路径、通过符号链接写入、高风险命令、后台命令和绕过沙箱的操作。在 Windows 上，路径检查不区分大小写，两种分隔符都接受，并拒绝 Windows 实际解读方式与表面不同的路径：网络和设备路径（`\\server\share`、`\\?\`）、`C:file` 这类相对于驱动器的路径、备用数据流（`file:stream`）、以点或空格结尾的名称，以及 `NUL`、`COM1` 这类设备名。Windows 上的受保护路径还包括 `%APPDATA%` 和 `%LOCALAPPDATA%` 下的凭据管理器、DPAPI 和保管库文件夹，那里的 gcloud 和 GitHub CLI 文件夹，`_netrc`，以及 `~/.azure`；对 `%SystemRoot%`、`%ProgramFiles%` 和 `%ProgramData%` 下的写入会被阻止。需要审批的 Bash 命令最长 1,800 个字符，以便审阅；在 `full` 模式下，沙箱内的命令最长可达 64 KiB，而且传给 shell 以外程序的带引号 heredoc（`<<'EOF'`）文本，在高风险命令检查中按数据处理，但其中的路径仍会检查。`--exclude=` 和 `--exclude-dir=` 的值是匹配模式，不作为路径检查。沙箱会阻止 Unix 套接字，所以在 `$TMPDIR` 中打开套接字的工具（例如 `tsx` 的命令行运行器）在沙箱中会失败；`node --import tsx script.ts` 可以正常运行。同一用户的其他程序仍可能访问私有数据。在子进程隔离可用时，SDK 会从 Bash、hooks 和 stdio MCP 子进程中清除凭据。Bash 沙箱（Linux 上是 bubblewrap，macOS 上是 Seatbelt）还会限制网络和文件系统访问：没有网络，也不能访问客户端自己的配置和数据、`~/.claude`，以及 `~/.ssh`、`~/.aws`、`~/.config/gh` 等常见凭据存储（macOS 上还有 `~/Library/Keychains`）。设置 `sandbox = "required"` 可以要求启动时必须有沙箱。设为 `auto` 时，如果隔离不可用，客户端仍保留对话和文件工具，但会禁用 Bash、Skills 和 MCP。在 macOS 上沙箱开箱即用，其限制与 Linux 略有不同。在 Linux 上，客户端还会拒绝访问 `/proc`、`/sys` 和 `/dev`，并让 Bash 在独立的 PID 命名空间中运行。macOS 没有 `/proc` 或 `/sys`，因此改由 SDK 的 Seatbelt 配置限制设备访问，并阻止沙箱内的命令查看沙箱外的进程。Seatbelt 仍允许命令与 macOS 钥匙串服务通信，所以客户端无法排除访问那些 macOS 不弹出提示就会放行的钥匙串条目。在 Ubuntu 上，启用隔离可能需要管理员安装 `bubblewrap` 和 `socat`，并为 `/usr/bin/bwrap` 配置专用的 AppArmor 配置文件。[Ubuntu 沙箱设置](https://code.claude.com/docs/en/sandboxing#add-an-apparmor-profile-for-bubblewrap) · [SDK 权限](https://code.claude.com/docs/en/agent-sdk/permissions)

## 项目指令、Skills 和 MCP

### 项目 Skills

用 `/skills edit review` 在当前项目中创建或编辑 `.claude/skills/review/SKILL.md`。Ctrl+S 保存，Ctrl+C 取消。运行 `/skills enable review` 启用它，或用 `/skills disable review` 先保留文件、暂不启用。用 `/skills remove review` 在确认后删除它的 `SKILL.md` 并清除项目中的选择。Skill 目录中的其他文件会保留。Skill 的选择保存在客户端的私有配置中。

客户端会把项目根目录的 `CLAUDE.md` 或 `.claude/CLAUDE.md` 加入 Claude Code 系统提示词。要启用项目 Skill，请在现有的 `[agent]` 表中设置 `load_project_settings = true`，并列出该项目已批准的 Skill 名称。客户端通过一个 SDK 插件加载所选的 Markdown。项目设置、hooks、shell 插值、插件代码和项目 MCP 设置都不会加载。

```toml
[project_skills]
"/home/me/demo" = ["review"]
```

### MCP 服务器

用 `/mcp edit docs` 以 TOML 格式编辑服务器定义。Ctrl+S 保存，Ctrl+C 取消。信任该服务器时运行 `/mcp enable docs`，或在其定义中设置 `trusted = true`。用 `/mcp disable docs` 保留条目以后再用，或用 `/mcp remove docs` 删除它。这些命令可以离线使用。修改在下一次 SDK 连接时生效。

你也可以直接把服务器添加到客户端的私有配置中。本地 stdio 服务器需要使用绝对路径的命令。HTTP 和 SSE 服务器必须使用 HTTPS。已批准的服务器在 SDK 连接时可以启动或交换初始化数据。在 ask 和 edit 模式下，工具调用需要审批。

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

## 用量面板

运行 `/usage` 打开跨项目的本地用量报告。概览覆盖当前 UTC 月份和之前的十一个月。每一列是一周，左侧从上到下是周一到周日，顶部是月份名称。每个方块代表一个 UTC 日。有活动的日子按其相对于所示期间内最繁忙的完整一天来着色。没有活动的日子颜色较淡，未来的日期留空。单色终端使用不同的字形表示。窄终端会把日历拆成几段显示。有记录的月份的合计显示在日历下方。

**Lifetime tokens**（累计 token）包含所有记录在案的输入、输出、缓存读取和缓存写入 token，也包括比日历更早的记录。会话部分列出每个对话的标题、完整 UUID 和记录的 token 合计。有账本记录但已没有对话记录的会话按 UUID 列出。没有账本记录的对话记录会标为 `not recorded`。缺失的计数显示为 `unknown`，或显示为已知小计加上 `unknown`。恢复或分支对话不会重复计入之前的轮次。

报告显示所选会话最近一次记录的轮次。启动时，它从本地历史中读取最近的一轮。会话和单轮的估算都针对同一条记录。本次运行的费用在每次启动时从零开始。缺失的 SDK 计数标为 `not reported`；缺失的费用估算或对比基准会在合计下方说明。启用 `show_usage` 时，每轮结束后仍会打印简短摘要。想快速查看，可以用 `/usage | include Lifetime` 或按会话 UUID 过滤。用量数据来自本客户端的账本。在流式会话中，SDK 报告的是主 agent 循环的 token 数。即使子 agent 的花费已计入费用估算，它们的 token 也可能不在统计之内。设置 `persist_usage = false` 时，面板只覆盖当前这次运行。

## 费用与额度

符合条件的 Claude Max、Ultra 和 Team 套餐包含每月 API 额度。Anthropic 目前列出的是 **Max 每月 100 美元**、**Ultra 每月 200 美元**。这些额度可用于 Agent SDK 请求。把符合条件的订阅关联到一个 Claude Console 组织，领取额度，并在该组织中创建 API 密钥。启动本客户端时输入这个密钥。用量和额度余额以关联的组织为准。[Claude Platform 额度政策](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers)

1. 在关联的组织中打开 Billing，在 **Promotional credits** 下查看额度金额和到期时间。如果不想自动购买，请关闭 **Auto-reload**。[Claude Console 账单](https://platform.claude.com/settings/billing)
2. 打开 Spend limits，在 **Workspace limits** 下选择你的工作区，并设置 **Monthly spend limit**。在该工作区中创建你的 API 密钥。[工作区花费上限](https://platform.claude.com/docs/en/manage-claude/workspaces)

`max_budget_usd` 限制当前流式 SDK 连接上新增的估算花费。重新连接会开始一个新的预算周期。这个预算是 SDK 的停止条件。账单控制请使用 Console。客户端根据 SDK 累计费用的差值计算每轮费用，在缺少可用基准或完整结果时显示 `unknown`。token 数来自 SDK 每轮报告的用量。[SDK 费用追踪](https://code.claude.com/docs/en/agent-sdk/cost-tracking)

## 故障排查与卸载

- 运行 `claude-sdk-cli --doctor` 在本地检查 Python、SDK、PATH 上的 `claude-sdk-cli` 是否就是这份副本、密钥配置、终端编码、文件权限和子进程隔离。该检查不会发起模型请求。
- 如果安装完成了，但 `claude-sdk-cli` 提示 `command not found`，说明 `~/.local/bin` 不在你的 PATH 中。例如在有 `~/.bash_profile` 的 Ubuntu 服务器上就会这样，因为 Bash 这时会跳过本来会添加它的 `~/.profile`。在该终端中运行 `export PATH="$HOME/.local/bin:$PATH"`，然后带上 `--update-path` 重新运行安装命令（或者自己把这一行加到启动文件中），让新终端也能找到它。`--update` 也会报告同样的问题。
- 在 Windows 上，如果系统无法识别 `claude-sdk-cli`，运行安装脚本打印的那一行，例如 `$env:Path = "$HOME\.local\bin;$env:Path"`，然后带上 `--update-path` 重新运行安装命令，让新终端也能找到它。如果客户端要求使用 UTF-8 终端，设置 `PYTHONUTF8=1` 后重新启动。推荐使用 Windows Terminal。
- 如果文字显示乱码，运行 `claude-sdk-cli --doctor` 和 `locale charmap`。在终端、SSH 会话和 tmux 中都使用 UTF-8，并选择包含所需字形的字体。
- 遇到 401 时，检查 API 密钥是否完整、是否已被吊销或过期。遇到 403 时，检查组织、工作区、角色和模型。[Claude API 错误](https://platform.claude.com/docs/en/api/errors)
- 如果 SDK 报告 bubblewrap 错误，请重启升级后的客户端，并用 `claude-sdk-cli --doctor` 检查隔离支持。
- 在 macOS 上，如果 `--doctor` 报告隔离不可用，请确认 `/usr/bin/sandbox-exec` 存在，并且客户端没有运行在另一个沙箱内，例如某个会把子进程放进沙箱的应用内置终端。
- 在 macOS 上，客户端使用与 Linux 相同的 XDG 路径（`~/.config/claude-sdk`、`~/.local/share/claude-sdk`、`~/.local/state/claude-sdk`），而不是 `~/Library`。
- 如果密钥文件权限不对，检查它的所有者，并用 `chmod 600 ~/.config/claude-sdk/api_key` 设置权限。
- 运行 `claude-sdk-cli --uninstall` 卸载。请先退出其他所有客户端实例。删除已保存的状态（包括会话历史）之前它会询问。如果命令本身已经无法启动，运行 `uv tool uninstall claude-sdk-cli`，并自行删除上面列出的 XDG 目录。

## 项目结构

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

## 开发

```sh
uv sync --locked
uv run --locked claude-sdk-cli
```

`pyproject.toml` 定义软件包，`uv.lock` 锁定其依赖版本。实现代码在 `src/claude_sdk_cli/`，测试在 `tests/`。运行时有四个直接的 Python 依赖。

| 软件包 | 锁定版本 | 用途 |
|---|---|---|
| claude-agent-sdk | 0.2.190 | Claude 会话、内置引擎、工具和权限 |
| prompt-toolkit | 3.0.53 | 输入编辑、历史、补全和审批 |
| rich | 15.0.0 | 终端输出、Markdown 和语法高亮 |
| tomlkit | 0.15.3 | 保存配置修改时保留 TOML 注释 |

开发依赖组另外加入 pytest 9.2.0。分发包由 Hatchling 构建。用 `uv tree --locked --no-dev` 查看运行时依赖树，或用 `uv tree --locked` 同时包含测试依赖。

运行 `uv run --locked pytest -q` 执行默认测试套件。它可在 Linux、macOS 和 Windows 上运行。在 Linux 和 macOS 上，它通过伪终端测试中文输入、编辑和多行粘贴，还覆盖会话处理、工具权限、Git 命令和用量统计。在 Windows 上，它跳过伪终端、`install.sh` 和沙箱测试，改为运行 `tests/test_windows.py`，在真实的 Windows 路径上检查 Windows 的路径和命令规则。CI 还会在每个 pull request 的提交上用 Windows PowerShell 5.1 运行 `install.ps1`。

在 bubblewrap 可用的 Linux 上，可以在禁用出站网络的情况下运行内置 Claude 引擎检查。该测试使用临时项目和一个假密钥，检查 Skill 发现和本地 MCP 启动。

```sh
(
  test_root=$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/claude-sdk-check-XXXXXX") || exit 1
  trap 'rmdir -- "$test_root"' EXIT
  bwrap --unshare-net --dev-bind / / --tmpfs "$test_root" --setenv SDK_CLI_OFFLINE_ENGINES 1 \
    -- .venv/bin/python -m pytest --basetemp="$test_root/work" -q
)
```

在 macOS 上，没有非特权的方式能在不套一层 Seatbelt 的情况下断开整个进程树的网络，而 Seatbelt 不能嵌套，那样引擎自己的 Bash 沙箱就会不可用。因此请在不隔离网络的情况下运行同样的检查。它使用假的 API 密钥，所以任何模型请求都不会成功，也不会产生费用。

```sh
SDK_CLI_OFFLINE_ENGINES=1 uv run --locked pytest tests/test_installed_claude.py -q
```

### 发布版本

推送形如 `vX.Y.Z` 的标签会运行 `.github/workflows/release.yml`。该工作流检查标签是否与 `pyproject.toml` 中的 `version` 一致，构建 wheel 和 sdist，并发布一个以标签为标题的 GitHub Release。发布说明开头是该标签对应的一行安装命令，后面是 GitHub 根据上一个标签以来合并的 pull request 和提交自动生成的说明。

1. 在 `pyproject.toml` 中设置 `version`，运行 `uv lock` 让 `uv.lock` 记录它，然后把两者一起提交到 `main`。
2. 给该提交打标签并推送标签：

   ```sh
   git tag -a v0.4.1 -m "v0.4.1"
   git push origin v0.4.1
   ```

如果标签与 `pyproject.toml` 不一致，工作流会失败，不发布任何内容。删除该标签，修正版本号，然后重新打标签。要为已存在的标签发布 Release，请在 Actions 标签页打开 Release 工作流，选择 **Run workflow**，然后输入该标签。

## 致谢

本 README 的版式由 ReadmeAI 的离线模式生成，并针对本项目做了编辑。[ReadmeAI](https://github.com/eli64s/readme-ai)
