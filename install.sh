#!/bin/sh
# Install claude-sdk-cli for the current user on Linux or macOS.
#
# From a checkout or extracted source archive:
#     ./install.sh [--skip-system]
# Without a checkout, the script downloads the source from GitHub itself:
#     curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh
#     curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --ref v0.3.2
#     curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --update-path
#
# Everything runs inside main(), so a shell reading this file from a pipe
# parses the whole script before it executes any of it.
set -eu

repo_url='https://github.com/sparrowzhou/claude-sdk-cli'
installer_url='https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh'
nl='
'

usage() {
    printf '%s\n' 'Usage: install.sh [--skip-system] [--ref REF] [--update-path]' \
        'Installs the client into your user account on Linux or macOS.' \
        'On Linux it also installs missing OS packages with sudo; macOS needs none.' \
        '' \
        '  --skip-system  Manage OS packages yourself (Linux only).' \
        '  --ref REF      Download and install this branch, tag, or commit from GitHub' \
        '                 instead of using a local checkout (same as CLAUDE_SDK_CLI_REF=REF).' \
        '                 When the script is piped from curl, the default is main.' \
        '  --update-path  If your shell cannot find claude-sdk-cli, add its directory to PATH' \
        '                 in your shell startup files. Without it, they are left alone.'
}

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }
is_source_dir() {
    [ -f "$1/pyproject.toml" ] && [ -f "$1/uv.lock" ] && [ -d "$1/src/claude_sdk_cli" ]
}

check_linux() {
    case "$(uname -m)" in
        x86_64|aarch64) ;;
        *) fail 'The bundled Claude engine requires a supported x86-64 or ARM64 Linux build.' ;;
    esac
    getconf GNU_LIBC_VERSION >/dev/null 2>&1 || fail 'The bundled engine requires glibc. On Alpine or other musl systems, use a glibc-based environment.'
}

linux_packages() {
    if ! has curl || ! has git || ! has bwrap || ! has socat || ! has bash || ! has tar || ! has gzip; then
        has sudo || fail 'Install curl, CA certificates, Git, Bash, tar, gzip, bubblewrap, and socat as an administrator, then use --skip-system.'
        set -- ca-certificates
        for entry in curl git bash tar gzip bwrap socat; do
            if ! has "$entry"; then
                [ "$entry" != bwrap ] || entry=bubblewrap
                set -- "$@" "$entry"
            fi
        done
        if has apt-get; then
            sudo apt-get update
            sudo apt-get install -y "$@"
        elif has dnf; then
            sudo dnf install -y "$@"
        elif has yum; then
            sudo yum install -y "$@"
        elif has pacman; then
            sudo pacman -S --needed --noconfirm "$@"
        elif has zypper; then
            sudo zypper --non-interactive install "$@"
        elif has xbps-install; then
            sudo xbps-install -Sy "$@"
        else
            fail 'Install curl, CA certificates, Git, Bash, tar, gzip, bubblewrap, and socat for your distribution, then use --skip-system.'
        fi
    fi
}

check_macos() {
    case "$(uname -m)" in
        x86_64|arm64) ;;
        *) fail 'The bundled Claude engine requires an Intel or Apple silicon Mac.' ;;
    esac
    # The SDK publishes macosx_11_0 wheels.
    version=$(sw_vers -productVersion 2>/dev/null) || version=''
    major=${version%%.*}
    case "$major" in
        ''|*[!0-9]*) fail 'Could not read the macOS version.' ;;
    esac
    [ "$major" -ge 11 ] || fail "The bundled Claude engine requires macOS 11 or later. This Mac runs $version."
    if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || true)" = 1 ]; then
        printf '%s\n' 'Note: this shell runs under Rosetta, so the Intel build will be installed.' \
            'Run the installer from a native Terminal to get the Apple silicon build.' >&2
    fi
}

# macOS ships curl, tar, gzip, Bash, and sandbox-exec, so nothing is installed here.
macos_prerequisites() {
    for entry in curl tar gzip bash; do
        has "$entry" || fail "macOS is missing $entry. Reinstall the system command or put it on PATH."
    done
    [ -x /usr/bin/sandbox-exec ] ||
        printf '%s\n' 'Warning: /usr/bin/sandbox-exec is missing, so Bash, Skills, and MCP will be disabled.' >&2
    # /usr/bin/git is only a stub until the Command Line Tools are installed, and running
    # it then opens an install dialog. Git is used only for /commit and /rollback.
    git_path=$(command -v git 2>/dev/null) || git_path=''
    if [ -z "$git_path" ] || { [ "$git_path" = /usr/bin/git ] && ! xcode-select -p >/dev/null 2>&1; }; then
        printf '%s\n' 'Note: Git is not installed. /commit and /rollback need it.' \
            'Install it with xcode-select --install, or with Homebrew, at any time.' >&2
    fi
}

# --- Is the installed command reachable from the caller's shell? ---------------
#
# The installer puts the uv bin directory on its own PATH, so it must not judge by
# its own PATH. These helpers look at the PATH the caller started it with instead.

# The caller's login shell, such as bash, zsh, or fish.
login_shell() {
    name=${SHELL:-sh}
    name=${name##*/}
    printf '%s' "${name#-}"
}

# Prints the first directory in search path $1 that holds an executable
# claude-sdk-cli. Relative entries are skipped: they depend on the current directory.
find_on_path() {
    rest=$1:
    while [ -n "$rest" ]; do
        entry=${rest%%:*}
        rest=${rest#*:}
        # Bash, unlike other shells, expands a literal ~ that ended up in PATH.
        if [ "$(login_shell)" = bash ]; then
            case "$entry" in
                \~) entry=$HOME ;;
                \~/*) entry=$HOME/${entry#\~/} ;;
            esac
        fi
        case "$entry" in /*) ;; *) continue ;; esac
        if [ -f "$entry/claude-sdk-cli" ] && [ -x "$entry/claude-sdk-cli" ]; then
            printf '%s\n' "$entry"
            return 0
        fi
    done
    return 1
}

same_dir() {
    left=$(cd -P -- "$1" 2>/dev/null && pwd -P) || return 1
    right=$(cd -P -- "$2" 2>/dev/null && pwd -P) || return 1
    [ "$left" = "$right" ]
}

# $1 with a leading $HOME/ written as ~/, for display.
tilde() {
    case "$1" in
        "$HOME"/*) printf '~/%s' "${1#"$HOME"/}" ;;
        *) printf '%s' "$1" ;;
    esac
}

# $1 with a leading $HOME/ written as $HOME/, for lines that a shell reads.
home_relative() {
    case "$1" in
        "$HOME"/*) printf '$HOME/%s' "${1#"$HOME"/}" ;;
        *) printf '%s' "$1" ;;
    esac
}

# Calls "$1 FILE" for each startup file that new shells of the caller's login
# shell read. For Bash that is the first login file Bash actually reads (it skips
# ~/.profile once ~/.bash_profile or ~/.bash_login exists) plus ~/.bashrc, which
# non-login shells such as most desktop terminal tabs read instead.
for_each_startup_file() {
    case "$(login_shell)" in
        bash)
            login_file=$HOME/.bash_profile
            for candidate in "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"; do
                if [ -f "$candidate" ]; then
                    login_file=$candidate
                    break
                fi
            done
            "$1" "$login_file"
            "$1" "$HOME/.bashrc"
            ;;
        zsh) "$1" "${ZDOTDIR:-$HOME}/.zshrc" ;;
        fish) "$1" "${XDG_CONFIG_HOME:-$HOME/.config}/fish/conf.d/claude-sdk-cli.fish" ;;
        *) "$1" "$HOME/.profile" ;;
    esac
}

# The line for the current terminal, and the line saved in startup files, for $1.
export_line() {
    if [ "$(login_shell)" = fish ]; then
        printf 'set -gx PATH "%s" $PATH' "$(home_relative "$1")"
    else
        printf 'export PATH="%s:$PATH"' "$(home_relative "$1")"
    fi
}
startup_line() {
    dir=$(home_relative "$1")
    if [ "$(login_shell)" = fish ]; then
        printf 'contains -- "%s" $PATH; or set -gx PATH "%s" $PATH' "$dir" "$dir"
    else
        printf 'case ":$PATH:" in *":%s:"*) ;; *) export PATH="%s:$PATH" ;; esac' "$dir" "$dir"
    fi
}

list_startup_file() {
    if [ -z "$startup_list" ]; then
        startup_list=$(tilde "$1")
    else
        startup_list="$startup_list and $(tilde "$1")"
    fi
}

# Appends the PATH line to startup file $1 unless the file already has it.
add_to_startup_file() {
    if [ -f "$1" ] && grep -qxF -- "$path_line" "$1"; then
        printf '%s already adds it to PATH.\n' "$(tilde "$1")"
        return 0
    fi
    mkdir -p -- "$(dirname -- "$1")" || { path_failed=1; return 0; }
    if [ -s "$1" ] && [ -n "$(tail -c 1 -- "$1")" ]; then
        printf '\n' >> "$1" || { path_failed=1; return 0; }
    fi
    if printf '\n# Added by the claude-sdk-cli installer (--update-path)\n%s\n' "$path_line" >> "$1"; then
        printf 'Added it to PATH in %s.\n' "$(tilde "$1")"
    else
        path_failed=1
    fi
}

# Reports whether the caller's shell finds the command in bin directory $1, and
# with --update-path makes new shells find it.
check_path() {
    bin_dir=$1
    cli=$bin_dir/claude-sdk-cli
    found=$(find_on_path "$caller_path") || found=''
    if [ -n "$found" ] && same_dir "$found" "$bin_dir"; then
        [ "$update_path" -eq 0 ] ||
            printf '\n%s is already on your PATH, so no startup file was changed.\n' "$(tilde "$bin_dir")"
        printf '\nStart from your project directory with claude-sdk-cli.\n'
        return 0
    fi
    if [ -n "$found" ]; then
        printf '\nWarning: another claude-sdk-cli in %s comes first on your PATH, so typing\n' "$found" >&2
        printf 'claude-sdk-cli runs that copy, not this one. Remove the other copy, or run\n%s\n' "$cli" >&2
        [ "$update_path" -eq 0 ] || printf '%s\n' '--update-path left your startup files unchanged.' >&2
        return 0
    fi

    startup_list=''
    for_each_startup_file list_startup_file
    current=$(export_line "$bin_dir")
    path_line=$(startup_line "$bin_dir")
    printf '\nWarning: claude-sdk-cli is installed in %s, which is not on your PATH,\n' "$(tilde "$bin_dir")" >&2
    printf '%s\n' 'so typing claude-sdk-cli in your shell reports "command not found".' >&2
    if [ "$update_path" -eq 1 ]; then
        case "$bin_dir" in
            *'"'*|*'$'*|*'`'*|*'\'*|*"$nl"*)
                printf 'Not changing startup files: %s contains characters that shells treat specially.\n' "$bin_dir" >&2
                path_failed=1 ;;
            *)
                path_failed=0
                printf '\n' >&2
                for_each_startup_file add_to_startup_file >&2 ;;
        esac
        if [ "$path_failed" -eq 0 ]; then
            printf '%s\n' 'New terminals and logins will find claude-sdk-cli.' >&2
        else
            printf 'Add this line to %s yourself:\n    %s\n' "$startup_list" "$path_line" >&2
        fi
        printf '\nTo use it in this terminal now, run:\n    %s\n' "$current" >&2
    else
        printf '\nTo use it in this terminal now, run:\n    %s\n' "$current" >&2
        printf 'So that new terminals find it, add that line to %s,\n' "$startup_list" >&2
        printf 'or run the installer again with --update-path to add it for you:\n' >&2
        printf '    curl -fsSL %s | sh -s -- --update-path\n' "$installer_url" >&2
    fi
    printf '%s\n' 'Terminals and tmux sessions that are already open keep their old PATH until you' \
        'run the line above in them or open new ones.' >&2
    printf '\nUntil then, start it as %s\n' "$cli"
}

main() {
    # Saved before anything changes PATH: this is what the caller's shell searches.
    caller_path=$PATH
    skip_system=0
    update_path=0
    ref="${CLAUDE_SDK_CLI_REF:-}"
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --help|-h) usage; exit 0 ;;
            --skip-system) skip_system=1 ;;
            --update-path) update_path=1 ;;
            --ref) [ "$#" -ge 2 ] || { usage >&2; exit 2; }; ref=$2; shift ;;
            --ref=*) ref=${1#--ref=} ;;
            *) usage >&2; exit 2 ;;
        esac
        shift
    done
    case "$ref" in
        *[!A-Za-z0-9._/-]*|-*|*..*) fail "Invalid ref: $ref" ;;
    esac

    os=$(uname -s)
    case "$os" in
        Linux|Darwin) ;;
        *) fail 'This installer supports Linux and macOS.' ;;
    esac
    [ "$(id -u)" -ne 0 ] || fail 'Run as your regular user. The script uses sudo only for OS packages.'
    if [ "$os" = Darwin ]; then
        check_macos
    else
        check_linux
    fi

    # Use the checkout this script lives in, unless a ref was requested. When the
    # script is read from a pipe ($0 is then the shell) or saved on its own, it
    # downloads the source instead.
    src=''
    if [ -z "$ref" ] && [ "$(basename -- "$0")" = install.sh ] && [ -f "$0" ]; then
        src=$(cd -- "$(dirname -- "$0")" && pwd)
        is_source_dir "$src" || src=''
    fi
    [ -n "$src" ] || [ -n "$ref" ] || ref=main

    if [ "$os" = Darwin ]; then
        macos_prerequisites
    elif [ "$skip_system" -eq 0 ]; then
        linux_packages
    fi

    uv_bin="${XDG_BIN_HOME:-$HOME/.local/bin}"
    case "$uv_bin" in /*) ;; *) fail 'The uv binary directory must be absolute.' ;; esac
    export PATH="$uv_bin:$PATH"
    work=$(mktemp -d)
    case "$work" in /?*) [ -d "$work" ] || fail 'Could not create a temporary directory.' ;;
        *) fail 'Could not create a temporary directory.' ;; esac
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    if [ -z "$src" ]; then
        has curl || fail 'Install curl first.'
        has tar || fail 'Install tar first.'
        has gzip || fail 'Install gzip first.'
        printf 'Downloading claude-sdk-cli %s from %s\n' "$ref" "$repo_url"
        curl --proto '=https' --tlsv1.2 -fsSL "$repo_url/archive/$ref.tar.gz" -o "$work/source.tar.gz" ||
            fail "Could not download $ref. Check that the branch, tag, or commit exists."
        mkdir "$work/source"
        tar -xzf "$work/source.tar.gz" -C "$work/source" --strip-components=1
        src="$work/source"
        is_source_dir "$src" || fail "The archive for $ref is not a claude-sdk-cli source tree."
    fi
    cd -- "$src"

    if ! has uv; then
        has curl || fail 'Install curl or uv first.'
        curl --proto '=https' --tlsv1.2 -fsSL https://astral.sh/uv/install.sh -o "$work/uv-install.sh"
        UV_NO_MODIFY_PATH=1 UV_INSTALL_DIR="$uv_bin" sh "$work/uv-install.sh"
    fi

    uv export --locked --no-dev --no-hashes --no-emit-project > "$work/constraints.txt"
    uv tool install --force --python "${CLAUDE_SDK_PYTHON:-3.12}" \
        --no-build-package claude-agent-sdk --constraints "$work/constraints.txt" .
    bin_dir=$(uv tool dir --bin)
    "$bin_dir/claude-sdk-cli" --version
    # With the caller's PATH, so the doctor sees what the caller's shell will see.
    PATH=$caller_path "$bin_dir/claude-sdk-cli" --doctor
    check_path "$bin_dir"
}

main "$@"
