import errno
import os
from pathlib import Path
import pty
import re
import select
import signal
import sys
import termios
import time

from conftest import DUMMY_KEY

# macOS has no C.UTF-8 locale.
UTF8_LOCALE = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"

PROGRAM = """
import json
import sys
from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock
from claude_sdk_cli import agent, cli

class OfflineClient:
    def __init__(self, options):
        self.session_id = options.session_id
    async def connect(self):
        pass
    async def get_server_info(self):
        return {}
    async def query(self, prompt):
        self.prompt = prompt
    async def receive_response(self):
        import asyncio
        if self.prompt == '等待中断':
            self.stopped = asyncio.Event()
            print('TEST_WAITING', flush=True)
            await self.stopped.wait()
        else:
            text = 'Model echo:' + json.dumps(self.prompt, ensure_ascii=False)
            yield StreamEvent('a', self.session_id, {'type':'message_start', 'message':{'id':'m1'}})
            yield StreamEvent('b', self.session_id, {'type':'content_block_start', 'index':0,
                                                   'content_block':{'type':'text', 'text':''}})
            yield StreamEvent('c', self.session_id, {'type':'content_block_delta', 'index':0,
                                                   'delta':{'type':'text_delta', 'text':text}})
            yield StreamEvent('d', self.session_id, {'type':'content_block_stop', 'index':0})
            yield AssistantMessage([TextBlock(text)], 'opus', message_id='m1')
        yield ResultMessage('success', 0, 0, False, 1, self.session_id)
    async def interrupt(self):
        self.stopped.set()
    async def disconnect(self):
        pass

agent.ClaudeSDKClient = OfflineClient
sys.exit(cli.main(['--cwd', sys.argv[1], '--no-color']))
"""


def test_pty_paste_cursor_history_alt_enter_and_interrupt(tmp_path):
    config_root = tmp_path / "config"
    config_dir = config_root / "claude-sdk"
    config_dir.mkdir(mode=0o700, parents=True)
    settings = config_dir / "config.toml"
    settings.write_text("[ui]\nmarkdown = false\ncolor = false\n")
    settings.chmod(0o600)
    env = {
        **os.environ, "TERM": "xterm-256color", "LANG": UTF8_LOCALE, "LC_ALL": UTF8_LOCALE,
        "XDG_CONFIG_HOME": str(config_root), "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": str(tmp_path / "state"), "CLAUDE_SDK_API_KEY": DUMMY_KEY,
    }
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(sys.executable, [sys.executable, "-c", PROGRAM, str(tmp_path)], env)
    termios.tcsetwinsize(fd, (35, 140))
    done = False
    output = bytearray()

    def expect(needle, start=0):
        limit = time.monotonic() + 7
        while time.monotonic() < limit:
            position = output.find(needle.encode(), start)
            if position >= 0:
                return position + len(needle.encode())
            if not select.select([fd], [], [], 0.1)[0]:
                continue
            try:
                chunk = os.read(fd, 65536)
                output.extend(chunk)
                if b"\x1b[6n" in chunk:
                    os.write(fd, b"\x1b[30;1R")
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                break
        raise AssertionError(f"PTY did not show {needle!r}\n{output[-3500:].decode(errors='replace')}")

    def send(text):
        os.write(fd, text.encode())

    try:
        cursor = expect("❯")
        send("你坏好\x1b[D\x7f🐈\x1b[C English?？\x1b\r下一行\r")
        cursor = expect('Model echo:"你🐈好 English?？\\n下一行"', cursor)
        cursor = expect("❯", expect("Turn:", cursor))
        send("\x1b[200~粘贴第一行\nprint('中文')\x1b[201~\r")
        cursor = expect('Model echo:"粘贴第一行\\nprint(\'中文\')"', cursor)
        cursor = expect("❯", expect("Turn:", cursor))
        send("\x1b[A\r")
        cursor = expect('Model echo:"粘贴第一行\\nprint(\'中文\')"', cursor)
        cursor = expect("❯", expect("Turn:", cursor))
        send("清空这行\x03等待中断\r")
        cursor = expect("TEST_WAITING", cursor)
        send("\x03")
        cursor = expect("Interrupted.", cursor)
        cursor = expect("❯", expect("Turn:", cursor))
        send("?")
        cursor = expect("Show commands and keyboard shortcuts", cursor)
        cursor = expect("❯", cursor)
        send("/s？")
        cursor = expect("List sessions for this project", cursor)
        cursor = expect("Show the running configuration", cursor)
        cursor = expect("❯", cursor)
        send("ta\t")
        cursor = expect("/status  Show the running configuration", cursor)
        cursor = expect("❯", cursor)
        send("\r")
        cursor = expect("Current configuration", cursor)
        cursor = expect("max-usd 5", cursor)
        cursor = expect("❯", cursor)
        send("/model ?")
        cursor = expect("Show the current model", cursor)
        cursor = expect("❯", cursor)
        send("\r")
        cursor = expect("Model: opus", cursor)
        cursor = expect("❯", cursor)
        send("/permissions\t")
        cursor = expect("Allow project reads and searches", cursor)
        cursor = expect("Allow ordinary project edits", cursor)
        cursor = expect("❯", cursor)
        send(" ed\t")
        cursor = expect("/permissions edit  Allow ordinary project edits", cursor)
        cursor = expect("❯", cursor)
        send("\r")
        cursor = expect("Permissions: edit", cursor)
        cursor = expect("❯", cursor)
        send("/pr\t")
        cursor = expect("/prompt  Show or edit the custom system prompt", cursor)
        cursor = expect("❯", cursor)
        send(" edit\r")
        cursor = expect("prompt>", cursor)
        send("Check tests before editing.\rKeep replies short.\x13")
        cursor = expect("Saved to", cursor)
        cursor = expect("❯", cursor)
        send("/skills edit test\r")
        cursor = expect("Ctrl+S saves", cursor)
        cursor = expect("prompt>", cursor)
        send("Review tests.\x13")
        cursor = expect("Saved to", cursor)
        assert (tmp_path / ".claude/skills/test/SKILL.md").read_text() == "Review tests."
        cursor = expect("❯", cursor)
        send("/usage | include Lifetime\r")
        cursor = expect("Lifetime tokens:", cursor)
        cursor = expect("❯", cursor)
        send("/prompt show\r")
        cursor = expect("Keep replies short.", cursor)
        cursor = expect("❯", cursor)
        send("/prompt edit\r")
        cursor = expect("Keep replies short.", cursor)
        send(" Draft\x03")
        cursor = expect("Edit canceled.", cursor)
        expect("❯", cursor)
        send("\x03")
        until = time.monotonic() + 5
        while time.monotonic() < until:
            child, status = os.waitpid(pid, os.WNOHANG)
            if child:
                done = True
                assert os.waitstatus_to_exitcode(status) == 0
                break
            time.sleep(0.03)
        assert done
        assert b"\x1b[?1049h" not in output
        assert re.search(rb"<cr> +Show the current model", output)
        assert re.search(
            rb"/sessions +List sessions for this project\r?\n/status +Show the running configuration",
            output,
        )
        assert DUMMY_KEY.encode() not in output
        history = Path(env["XDG_DATA_HOME"]) / "claude-sdk/history"
        assert "粘贴第一行" in history.read_text(encoding="utf-8")
        assert (config_dir / "system_prompt.md").read_text() == "Check tests before editing.\nKeep replies short."
        assert "Keep replies short." not in history.read_text(encoding="utf-8")
    finally:
        if not done:
            try:
                os.kill(pid, signal.SIGTERM)
            finally:
                os.waitpid(pid, 0)
        os.close(fd)
