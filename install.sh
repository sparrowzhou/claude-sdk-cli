#!/bin/sh
# Install claude-sdk-cli for the current user on Linux or macOS.
#
# From a checkout or extracted source archive:
#     ./install.sh [--skip-system]
# Without a checkout, the script downloads the source from GitHub itself:
#     curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh
#     curl -fsSL https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh | sh -s -- --ref v0.3.2
#
# Everything runs inside main(), so a shell reading this file from a pipe
# parses the whole script before it executes any of it.
set -eu

repo_url='https://github.com/sparrowzhou/claude-sdk-cli'

usage() {
    printf '%s\n' 'Usage: install.sh [--skip-system] [--ref REF]' \
        'Installs the client into your user account on Linux or macOS.' \
        'On Linux it also installs missing OS packages with sudo; macOS needs none.' \
        '' \
        '  --skip-system  Manage OS packages yourself (Linux only).' \
        '  --ref REF      Download and install this branch, tag, or commit from GitHub' \
        '                 instead of using a local checkout (same as CLAUDE_SDK_CLI_REF=REF).' \
        '                 When the script is piped from curl, the default is main.'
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

main() {
    skip_system=0
    ref="${CLAUDE_SDK_CLI_REF:-}"
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --help|-h) usage; exit 0 ;;
            --skip-system) skip_system=1 ;;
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
    cli="$(uv tool dir --bin)/claude-sdk-cli"
    "$cli" --version
    "$cli" --doctor
    printf '\nStart from your project directory with claude-sdk-cli.\n'
    if ! has claude-sdk-cli; then
        printf 'Your shell can also run %s\n' "$cli"
    fi
}

main "$@"
