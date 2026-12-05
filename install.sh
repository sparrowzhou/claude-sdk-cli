#!/bin/sh
set -eu

usage() {
    printf '%s\n' 'Usage: ./install.sh [--skip-system]' \
        'Installs the client into your user account and installs Linux prerequisites when needed.' \
        'Use --skip-system to manage OS packages yourself.'
}

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

case "${1:-}" in
    --help|-h) usage; exit 0 ;;
    --skip-system) skip_system=1; shift ;;
    '') skip_system=0 ;;
    *) usage >&2; exit 2 ;;
esac
[ "$#" -eq 0 ] || { usage >&2; exit 2; }
[ "$(uname -s)" = Linux ] || fail 'This installer supports Linux.'
[ "$(id -u)" -ne 0 ] || fail 'Run as your regular user. The script uses sudo only for OS packages.'
case "$(uname -m)" in
    x86_64|aarch64) ;;
    *) fail 'The bundled Claude engine requires a supported x86-64 or ARM64 Linux build.' ;;
esac
getconf GNU_LIBC_VERSION >/dev/null 2>&1 || fail 'The bundled engine requires glibc. On Alpine or other musl systems, use a glibc-based environment.'

cd -- "$(dirname -- "$0")"
[ -f pyproject.toml ] && [ -f uv.lock ] && [ -d src/claude_sdk_cli ] ||
    fail 'Run install.sh from a complete checkout or extracted source archive.'

if [ "$skip_system" -eq 0 ] &&
    { ! has curl || ! has git || ! has bwrap || ! has socat || ! has bash; }; then
    has sudo || fail 'Install curl, CA certificates, Git, Bash, bubblewrap, and socat as an administrator, then use --skip-system.'
    set -- ca-certificates
    for entry in curl git bash bwrap socat; do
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
        fail 'Install curl, CA certificates, Git, Bash, bubblewrap, and socat for your distribution, then use --skip-system.'
    fi
fi

uv_bin="${XDG_BIN_HOME:-$HOME/.local/bin}"
case "$uv_bin" in /*) ;; *) fail 'The uv binary directory must be absolute.' ;; esac
export PATH="$uv_bin:$PATH"
work=$(mktemp -d)
trap 'unlink "$work/uv-install.sh" 2>/dev/null || true; unlink "$work/constraints.txt" 2>/dev/null || true; rmdir "$work"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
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
