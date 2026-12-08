"""Update or remove the installed client.

Both commands work on the copy that install.sh, or install.ps1 on Windows, puts in place
with `uv tool install`. --update runs the same installer again, so there is only one
install path to maintain per platform.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from .compat import windows

TOOL = "claude-sdk-cli"
REPO_URL = "https://github.com/sparrowzhou/claude-sdk-cli"
# The installer on main knows how to download and install any branch, tag, or commit.
INSTALLER_URL = "https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.sh"
WINDOWS_INSTALLER_URL = "https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1"
# install.ps1 starts with this line; anything else is not the installer.
WINDOWS_INSTALLER_HEADER = b"# claude-sdk-cli installer for Windows"
DEFAULT_REF = "main"
# Paths.discover() always ends each XDG directory with this name.
DATA_DIR_NAME = "claude-sdk"


def valid_ref(ref):
    """Accept the same refs install.sh accepts."""
    return (isinstance(ref, str) and bool(re.fullmatch(r"[A-Za-z0-9._/-]+", ref))
            and not ref.startswith("-") and ".." not in ref)


def find_uv():
    found = shutil.which("uv")
    if found:
        return found
    # install.sh puts uv in ${XDG_BIN_HOME:-$HOME/.local/bin} without changing PATH.
    directory = Path(os.environ.get("XDG_BIN_HOME") or Path.home() / ".local/bin")
    candidate = directory / ("uv.exe" if windows() else "uv")
    if directory.is_absolute() and candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None


def command_on_path(argv0=None, search=None):
    """Describe whether typing the command in this shell runs this copy.

    `argv0` is how this program was started (sys.argv[0]): a shell that found the
    command on PATH passes its full path, so its directory is the install's bin directory.
    """
    argv0 = sys.argv[0] if argv0 is None else argv0
    name = Path(argv0).name
    if windows() and name.lower().endswith(".exe"):
        name = name[:-4]
    here = Path(os.path.abspath(argv0)) if name == TOOL else None
    found = shutil.which(TOOL, path=search)
    if found and (here is None or same_file(found, here)):
        return f"Command on PATH: {found}"
    if found:
        return f"Command on PATH: {found} is another copy, not this one ({here}). Remove it or put {here.parent} first."
    if here is None:
        return f"Command on PATH: {TOOL} not found."
    return (f"Command on PATH: not found, so typing {TOOL} fails. Add {here.parent} to PATH, "
            "or run the installer with --update-path.")


def same_file(left, right):
    try:
        return Path(left).resolve() == Path(right).resolve()
    except OSError:
        return False


def tool_environment(uv):
    """Return the directory of the uv tool install, or None when uv can't say."""
    try:
        result = subprocess.run([uv, "tool", "dir"], capture_output=True, text=True, check=False)
    except OSError:
        return None
    directory = result.stdout.strip()
    if result.returncode != 0 or not directory:
        return None
    return Path(directory) / TOOL


def runs_from_tool_install(uv):
    environment = tool_environment(uv)
    if environment is None:
        return False
    try:
        return Path(sys.prefix).resolve() == environment.resolve()
    except OSError:
        return False


def interactive():
    return sys.stdin.isatty()


def confirm(question):
    try:
        answer = input(f"{question} [y/N] ")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer.strip().lower() in ("y", "yes")


def download_installer(destination):
    url = WINDOWS_INSTALLER_URL if windows() else INSTALLER_URL
    request = urllib.request.Request(url, headers={"User-Agent": TOOL})
    with urllib.request.urlopen(request, timeout=60) as response:
        content = response.read()
    if windows():
        if not content.startswith(WINDOWS_INSTALLER_HEADER):
            raise ValueError("The downloaded installer is not the PowerShell installer.")
    elif not content.startswith(b"#!/bin/sh"):
        raise ValueError("The downloaded installer is not a shell script.")
    destination.write_bytes(content)


def other_install_message():
    installer = "install.ps1" if windows() else "install.sh"
    return (f"This copy runs from {sys.prefix}, not from the copy {installer} manages. "
            "Update or remove it the way you installed it.")


def running_processes():
    """This client's process and the uv launcher that started it.

    Windows can't replace or delete a program while it runs, so changes to the install
    wait in a new console window until both have exited.
    """
    return [os.getpid(), os.getppid()]


def powershell_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def start_after_exit(arguments):
    """Start PowerShell with arguments in a new console window, which outlives this one."""
    return subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", *arguments],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), close_fds=True,
    )


def update_windows(ref):
    directory = Path(tempfile.mkdtemp(prefix="claude-sdk-cli-update-"))
    script = directory / "install.ps1"
    try:
        download_installer(script)
    except (OSError, ValueError) as exc:
        shutil.rmtree(directory, ignore_errors=True)
        print(f"Error: could not download the installer: {exc}", file=sys.stderr)
        return 2
    waits = [argument for pid in running_processes() for argument in ("--wait-pid", str(pid))]
    try:
        start_after_exit(["-File", str(script), "--ref", ref, *waits, "--pause", "--remove-self"])
    except OSError as exc:
        shutil.rmtree(directory, ignore_errors=True)
        print(f"Error: could not start the installer: {exc}", file=sys.stderr)
        return 2
    print("The installer opened in a new window. It finishes the update once this client exits.")
    return 0


def update(ref=None):
    ref = ref or DEFAULT_REF
    if not valid_ref(ref):
        print(f"Error: invalid ref: {ref}", file=sys.stderr)
        return 2
    uv = find_uv()
    # Without uv the installer installs it, so there is nothing to compare against yet.
    if uv and tool_environment(uv) is not None and not runs_from_tool_install(uv):
        print("Error: " + other_install_message(), file=sys.stderr)
        return 2
    print(f"Updating {TOOL} to {ref} from {REPO_URL}")
    if windows():
        return update_windows(ref)
    with tempfile.TemporaryDirectory() as directory:
        script = Path(directory) / "install.sh"
        try:
            download_installer(script)
        except (OSError, ValueError) as exc:
            print(f"Error: could not download the installer: {exc}", file=sys.stderr)
            return 2
        # The installer replaces this program's environment; nothing runs here afterwards.
        result = subprocess.run(["sh", str(script), "--ref", ref], check=False)
    if result.returncode != 0:
        print("Error: the update did not finish. Run --update again, or use the install command in the README.",
              file=sys.stderr)
    return result.returncode


def data_directories(paths):
    return [path for path in (paths.config, paths.data, paths.state)
            if path.exists() or path.is_symlink()]


def remove_directory(path):
    """Remove one of the client's own XDG directories. A symlink is removed, not followed."""
    if path.name != DATA_DIR_NAME or not path.is_absolute():
        raise ValueError(f"Refusing to remove {path}")
    if getattr(path, "is_junction", lambda: False)():
        path.rmdir()  # A Windows junction: removes the link, not what it points to.
    elif path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def uninstall(paths, purge=False, assume_yes=False):
    uv = find_uv()
    if uv is None:
        print("Error: uv was not found on PATH or in ~/.local/bin. "
              f"If you installed {TOOL} another way, remove it the same way.", file=sys.stderr)
        return 2
    if not runs_from_tool_install(uv):
        print("Error: " + other_install_message(), file=sys.stderr)
        return 2
    if not assume_yes and not interactive():
        print("Error: run --uninstall in a terminal to confirm, or add --yes.", file=sys.stderr)
        return 2

    saved = data_directories(paths)
    remove_data = purge
    if not assume_yes:
        print(f"This removes {TOOL} from {sys.prefix}. Exit any other running {TOOL} first.")
        if purge and saved:
            print("It also deletes your config, API key file, sessions, input history, and usage data:")
            for path in saved:
                print(f"  {path}")
        if not confirm(f"Remove {TOOL}?"):
            print("Nothing was removed.")
            return 1
        if not purge and saved:
            print("Your config, API key file, sessions, input history, and usage data are in:")
            for path in saved:
                print(f"  {path}")
            remove_data = confirm("Delete them too? This cannot be undone.")

    if windows():
        return uninstall_windows(uv, saved if remove_data else [], saved if not remove_data else [])
    result = subprocess.run([uv, "tool", "uninstall", TOOL], check=False)
    if result.returncode != 0:
        print(f"Error: uv could not remove {TOOL}. Your saved data was kept.", file=sys.stderr)
        return result.returncode
    print(f"Removed {TOOL}.")

    status = 0
    if remove_data:
        for path in saved:
            try:
                remove_directory(path)
                print(f"Deleted {path}")
            except (OSError, ValueError) as exc:
                print(f"Error: could not delete {path}: {exc}", file=sys.stderr)
                status = 1
    elif saved:
        print("Kept your saved data in:")
        for path in saved:
            print(f"  {path}")
        print("Delete those directories yourself, or reinstall to use them again.")
    print("uv and the Python it installed were left in place for other tools.")
    return status


def uninstall_windows(uv, remove, keep):
    """Remove the client on Windows, where its files stay locked while it runs.

    Saved data is deleted here, as confirmed; uv removes the client itself in a new
    window once this process and its launcher have exited.
    """
    status = 0
    for path in remove:
        try:
            remove_directory(path)
            print(f"Deleted {path}")
        except (OSError, ValueError) as exc:
            print(f"Error: could not delete {path}: {exc}", file=sys.stderr)
            status = 1
    pids = ",".join(str(pid) for pid in running_processes())
    script = (
        f"Wait-Process -Id {pids} -ErrorAction SilentlyContinue; "
        f"& {powershell_quote(uv)} tool uninstall {TOOL}; "
        f"if ($LASTEXITCODE -eq 0) {{ Write-Host 'Removed {TOOL}.' }} "
        f"else {{ Write-Host 'Error: uv could not remove {TOOL}.' }}; "
        "Read-Host 'Press Enter to close this window'"
    )
    try:
        start_after_exit(["-Command", script])
    except OSError as exc:
        print(f"Error: could not start the removal: {exc}. Run `uv tool uninstall {TOOL}` "
              "after this client exits.", file=sys.stderr)
        return 2
    print(f"{TOOL} is removed in a new window once this client exits.")
    if keep:
        print("Kept your saved data in:")
        for path in keep:
            print(f"  {path}")
        print("Delete those directories yourself, or reinstall to use them again.")
    print("uv and the Python it installed were left in place for other tools.")
    return status
