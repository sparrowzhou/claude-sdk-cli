"""install.sh must judge PATH by what the caller's shell searches, not by its own PATH.

These tests run the real installer from this checkout with stand-ins for uv and the
platform checks, so they need no network and change nothing outside tmp_path.
"""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from claude_sdk_cli import maintenance

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.sh"

FAKE_UV = r"""#!/bin/sh
bin=${XDG_BIN_HOME:-$HOME/.local/bin}
case "$1 $2" in
    "tool dir") echo "$bin" ;;
    "tool install")
        mkdir -p "$bin"
        cat > "$bin/claude-sdk-cli" <<'EOF'
#!/bin/sh
case "$1" in
    --version) echo "claude-sdk-cli 0.0.0" ;;
    --doctor) echo "doctor PATH=$PATH" ;;
esac
EOF
        chmod +x "$bin/claude-sdk-cli" ;;
esac
"""

STUBS = {
    "uv": FAKE_UV,
    "uname": '#!/bin/sh\ncase "$1" in -m) echo x86_64 ;; *) echo Linux ;; esac\n',
    "getconf": "#!/bin/sh\necho glibc 2.39\n",
    "id": "#!/bin/sh\necho 1000\n",
}


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def stubs(tmp_path):
    directory = tmp_path / "stubs"
    directory.mkdir()
    for name, body in STUBS.items():
        (directory / name).write_text(body)
        (directory / name).chmod(0o755)
    return directory


def install(home, stubs, shell="/bin/bash", extra_path=(), args=(), env=None):
    caller_path = os.pathsep.join([*map(str, extra_path), str(stubs), "/usr/bin", "/bin"])
    environment = {"HOME": str(home), "SHELL": shell, "PATH": caller_path, "LC_ALL": "C"}
    environment.update(env or {})
    result = subprocess.run(["sh", str(INSTALLER), "--skip-system", *args], env=environment,
                            capture_output=True, text=True, check=False, timeout=60)
    assert result.returncode == 0, result.stderr
    return result


def test_warns_when_bin_dir_is_missing_from_callers_path(home, stubs):
    (home / ".bash_profile").write_text("# mine\n")
    result = install(home, stubs)
    bin_dir = home / ".local/bin"
    assert "~/.local/bin, which is not on your PATH" in result.stderr
    assert '    export PATH="$HOME/.local/bin:$PATH"' in result.stderr
    # Bash skips ~/.profile once ~/.bash_profile exists, so that is the file to name.
    assert "add that line to ~/.bash_profile and ~/.bashrc" in result.stderr
    assert "sh -s -- --update-path" in result.stderr
    assert "tmux" in result.stderr
    assert f"start it as {bin_dir}/claude-sdk-cli" in result.stdout
    # The doctor ran with the caller's PATH, not the installer's.
    assert f"doctor PATH={stubs}:" in result.stdout
    # Without --update-path, startup files are left alone.
    assert (home / ".bash_profile").read_text() == "# mine\n"
    assert not (home / ".bashrc").exists()


@pytest.mark.parametrize(("shell", "files", "named"), [
    ("/bin/bash", [".profile"], "~/.profile and ~/.bashrc"),
    ("/bin/bash", [".bash_login", ".profile"], "~/.bash_login and ~/.bashrc"),
    ("/bin/bash", [], "~/.bash_profile and ~/.bashrc"),
    ("/bin/zsh", [], "~/.zshrc"),
    ("/usr/local/bin/fish", [], "~/.config/fish/conf.d/claude-sdk-cli.fish"),
    ("/bin/dash", [], "~/.profile"),
    ("", [], "~/.profile"),
])
def test_names_the_startup_file_the_login_shell_reads(home, stubs, shell, files, named):
    for name in files:
        (home / name).write_text("")
    result = install(home, stubs, shell=shell)
    assert f"add that line to {named}," in result.stderr


def test_fish_gets_fish_syntax(home, stubs):
    result = install(home, stubs, shell="/usr/bin/fish")
    assert '    set -gx PATH "$HOME/.local/bin" $PATH' in result.stderr


def test_quiet_when_bin_dir_is_on_callers_path(home, stubs):
    bin_dir = home / ".local/bin"
    result = install(home, stubs, extra_path=[bin_dir])
    assert "Warning" not in result.stderr
    assert "Start from your project directory with claude-sdk-cli." in result.stdout


def test_literal_tilde_in_path_counts_for_bash(home, stubs):
    result = install(home, stubs, extra_path=["~/.local/bin"])
    assert "Warning" not in result.stderr


def test_warns_about_another_copy_first_on_path(home, stubs, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "claude-sdk-cli").write_text("#!/bin/sh\n")
    (other / "claude-sdk-cli").chmod(0o755)
    result = install(home, stubs, extra_path=[other, home / ".local/bin"])
    assert f"another claude-sdk-cli in {other} comes first" in result.stderr


def test_custom_bin_dir_outside_home(home, stubs, tmp_path):
    bin_dir = tmp_path / "bin"
    result = install(home, stubs, env={"XDG_BIN_HOME": str(bin_dir)})
    assert f'    export PATH="{bin_dir}:$PATH"' in result.stderr


def run_with(home, shell_command):
    return subprocess.run(["sh", "-c", shell_command], env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                          capture_output=True, text=True, check=False).stdout.strip()


def test_update_path_fixes_bash_with_bash_profile(home, stubs):
    (home / ".bash_profile").write_text("export EDITOR=vi")  # no trailing newline
    (home / ".profile").write_text("# never read by Bash now\n")
    result = install(home, stubs, args=["--update-path"])
    assert "Added it to PATH in ~/.bash_profile." in result.stderr
    assert "Added it to PATH in ~/.bashrc." in result.stderr
    assert "New terminals and logins will find claude-sdk-cli." in result.stderr
    assert '    export PATH="$HOME/.local/bin:$PATH"' in result.stderr
    profile = (home / ".bash_profile").read_text()
    assert profile.startswith("export EDITOR=vi\n")
    assert (home / ".profile").read_text() == "# never read by Bash now\n"

    cli = str(home / ".local/bin/claude-sdk-cli")
    assert run_with(home, ". ~/.bash_profile; command -v claude-sdk-cli") == cli
    # Sourcing it twice, as when ~/.bash_profile also sources ~/.bashrc, adds it once.
    assert run_with(home, '. ~/.bash_profile; . ~/.bashrc; echo "$PATH"') == f"{home}/.local/bin:/usr/bin:/bin"
    if shutil.which("bash"):
        login = subprocess.run(["bash", "--noprofile", "-c", ". ~/.bash_profile; command -v claude-sdk-cli"],
                               env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                               capture_output=True, text=True, check=False)
        assert login.stdout.strip() == cli

    # Running it again does not add the line twice.
    again = install(home, stubs, args=["--update-path"])
    assert "~/.bash_profile already adds it to PATH." in again.stderr
    assert (home / ".bash_profile").read_text() == profile


def test_update_path_zsh_uses_zdotdir(home, stubs, tmp_path):
    zdotdir = tmp_path / "zdot"
    install(home, stubs, shell="/bin/zsh", args=["--update-path"], env={"ZDOTDIR": str(zdotdir)})
    assert not (home / ".zshrc").exists()
    assert run_with(home, f". {zdotdir}/.zshrc; command -v claude-sdk-cli") == str(home / ".local/bin/claude-sdk-cli")
    if shutil.which("zsh"):
        login = subprocess.run(["zsh", "-f", "-c", f"source {zdotdir}/.zshrc; whence -p claude-sdk-cli"],
                               env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                               capture_output=True, text=True, check=False)
        assert login.stdout.strip() == str(home / ".local/bin/claude-sdk-cli")


def test_update_path_fish(home, stubs):
    install(home, stubs, shell="/usr/bin/fish", args=["--update-path"])
    conf = home / ".config/fish/conf.d/claude-sdk-cli.fish"
    assert 'contains -- "$HOME/.local/bin" $PATH; or set -gx PATH "$HOME/.local/bin" $PATH' in conf.read_text()
    if shutil.which("fish"):
        found = subprocess.run(["fish", "--no-config", "-c", f"source {conf}; command -v claude-sdk-cli"],
                               env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                               capture_output=True, text=True, check=False)
        assert found.stdout.strip() == str(home / ".local/bin/claude-sdk-cli")


def test_update_path_changes_nothing_when_already_on_path(home, stubs):
    result = install(home, stubs, extra_path=[home / ".local/bin"], args=["--update-path"])
    assert "already on your PATH, so no startup file was changed" in result.stdout
    assert not (home / ".bash_profile").exists() and not (home / ".bashrc").exists()


def test_update_path_refuses_unsafe_directory(home, stubs, tmp_path):
    bin_dir = tmp_path / "a$b"
    result = install(home, stubs, args=["--update-path"], env={"XDG_BIN_HOME": str(bin_dir)})
    assert "contains characters that shells treat specially" in result.stderr
    assert not (home / ".bash_profile").exists()


# --doctor reports the same problem from Python.

def executable(directory):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "claude-sdk-cli"
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def test_doctor_line_when_on_path(tmp_path):
    cli = executable(tmp_path / "bin")
    line = maintenance.command_on_path(str(cli), str(tmp_path / "bin"))
    assert line == f"Command on PATH: {cli}"


def test_doctor_line_when_missing(tmp_path):
    cli = executable(tmp_path / "bin")
    line = maintenance.command_on_path(str(cli), "/usr/bin:/bin")
    assert "not found" in line and f"Add {tmp_path / 'bin'} to PATH" in line and "--update-path" in line


def test_doctor_line_when_another_copy_comes_first(tmp_path):
    cli = executable(tmp_path / "bin")
    other = executable(tmp_path / "other")
    line = maintenance.command_on_path(str(cli), f"{tmp_path / 'other'}:{tmp_path / 'bin'}")
    assert f"{other} is another copy" in line


def test_doctor_line_follows_symlinked_install(tmp_path):
    real = executable(tmp_path / "tools/claude-sdk-cli/bin")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/claude-sdk-cli").symlink_to(real)
    line = maintenance.command_on_path(str(tmp_path / "bin/claude-sdk-cli"), str(tmp_path / "bin"))
    assert line == f"Command on PATH: {tmp_path / 'bin/claude-sdk-cli'}"
