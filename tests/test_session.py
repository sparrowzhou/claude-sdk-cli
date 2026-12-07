import asyncio
from io import StringIO
import json
import os
from pathlib import Path
import re
from time import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock, get_session_messages
from rich.console import Console

from claude_sdk_cli import agent as module
from claude_sdk_cli.auth import AuthError, isolated_process
from claude_sdk_cli.commands import dispatch
from claude_sdk_cli.config import Config
from claude_sdk_cli.renderer import Renderer
from claude_sdk_cli.session import local_session, local_sessions, lock_session, session_title
from claude_sdk_cli.usage import Usage
from conftest import DUMMY_KEY, posix_only


def transcript(paths, root, identifier, prompt="历史对话"):
    directory = paths.engine / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", str(root))
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / f"{identifier}.jsonl"
    file.write_text(json.dumps({
        "type": "user", "cwd": str(root), "sessionId": identifier, "uuid": str(uuid4()),
        "message": {"role": "user", "content": prompt},
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    return file


def test_sdk_lists_project_history_and_rejects_concurrent_access(paths, tmp_path):
    identifier = str(uuid4())
    transcript(paths, tmp_path, identifier)
    with isolated_process(paths.engine):
        assert [s.session_id for s in local_sessions(tmp_path)] == [identifier]
        assert session_title(local_session(tmp_path, identifier)) == "历史对话"
        assert local_session(tmp_path / "elsewhere", identifier) is None
        with lock_session(paths.data, identifier):
            with pytest.raises(ValueError, match="in use"):
                with lock_session(paths.data, identifier):
                    pass


class MockClient:
    def __init__(self, options):
        self.options = options
        self.identifier = options.resume or options.session_id
        self.model = options.model
        self.closed = False
        self.interrupted = asyncio.Event()
        self.sent = []

    async def connect(self):
        pass

    async def get_server_info(self):
        return {}

    async def query(self, prompt):
        self.sent.append(prompt)

    async def receive_response(self):
        prompt = self.sent[-1]
        if prompt == "网络断开":
            raise ConnectionError("传输断开")
        yield SystemMessage("init", {"session_id": self.identifier, "model": self.model})
        if prompt == "等待中断":
            await self.interrupted.wait()
        aborted = self.interrupted.is_set()
        self.interrupted.clear()
        if not aborted:
            yield AssistantMessage([TextBlock("你好，SDK。")], self.model)
        status = {"错误密钥": 401, "无权限": 403}.get(prompt)
        yield ResultMessage(
            subtype="success", duration_ms=0, duration_api_ms=0, is_error=status is not None,
            num_turns=1, session_id=self.identifier, total_cost_usd=len(self.sent) / 10,
            api_error_status=status,
            errors=[f"provider detail {status} {DUMMY_KEY} req_test"] if status else None,
            terminal_reason="aborted_streaming" if aborted else "completed",
        )

    async def set_model(self, model):
        self.model = model

    async def interrupt(self):
        self.interrupted.set()

    async def disconnect(self):
        self.closed = True

    async def get_context_usage(self):
        return {"totalTokens": 10, "maxTokens": 100}


def test_plan_and_compact_use_read_only_mode_and_the_current_session(paths, tmp_path, monkeypatch):
    clients = []
    output = StringIO()

    class PlanningClient(MockClient):
        async def query(self, prompt):
            if self.options.resume is None:
                transcript(paths, tmp_path, self.identifier, prompt)
            await super().query(prompt)

        async def receive_response(self):
            if self.sent[-1].startswith("/compact"):
                yield SystemMessage("compact_boundary", {"compact_metadata": {"trigger": "manual"}})
            async for message in super().receive_response():
                yield message

    def create(options):
        clients.append(PlanningClient(options))
        return clients[-1]

    monkeypatch.setattr(module, "ClaudeSDKClient", create)
    monkeypatch.setattr(module, "sandbox_available", lambda: True)
    config = Config(permissions="edit")
    agent = module.Agent(config, paths, tmp_path, DUMMY_KEY, "test", "/unused",
                         Renderer(config, DUMMY_KEY, Console(file=output, legacy_windows=False)), None,
                         Usage(paths.data / "usage.jsonl", False))

    async def run():
        with pytest.raises(ValueError, match="before compacting"):
            await dispatch("/compact", agent, None)
        await dispatch("/plan", agent, None)
        assert not clients
        await dispatch("/plan Review the migration", agent, None)
        identifier = agent.identifier
        assert clients[0].options.permission_mode == "plan"
        assert set(clients[0].options.tools) == {"Read", "Glob", "Grep"}
        assert agent.permission.decide("Write", {"file_path": "file.py"}).action == "deny"
        assert "Create an implementation plan" in clients[0].sent[-1]
        await dispatch("/compact Keep decisions and tests", agent, None)
        assert clients[0].sent[-1] == "/compact Keep decisions and tests"
        assert "Context compacted." in output.getvalue()
        assert agent.identifier == identifier
        await dispatch("/permissions edit", agent, None)
        assert clients[1].options.resume == identifier
        assert clients[1].options.permission_mode == "default"
        assert "Write" in clients[1].options.tools
        await agent.close()

    with isolated_process(paths.engine):
        asyncio.run(run())


def test_branch_copies_transcript_locally_and_switches_sessions(paths, tmp_path, monkeypatch):
    identifier = str(uuid4())
    original = transcript(paths, tmp_path, identifier, "Original conversation")
    original_contents = original.read_bytes()
    clients = []
    output = StringIO()

    def create(options):
        clients.append(MockClient(options))
        return clients[-1]

    monkeypatch.setattr(module, "ClaudeSDKClient", create)
    config = Config()
    agent = module.Agent(config, paths, tmp_path, DUMMY_KEY, "test", "/unused",
                         Renderer(config, DUMMY_KEY, Console(file=output, legacy_windows=False)), None,
                         Usage(paths.data / "usage.jsonl", False))

    async def run():
        with pytest.raises(ValueError, match="before branching"):
            await dispatch("/branch", agent, None)
        await agent.resume(identifier)
        pytest_scope = agent.permission.decide("Write", {"file_path": "notes.md"}).scope
        agent.permission.grant(pytest_scope)
        await dispatch("/branch Alternative design", agent, None)
        branch_id = agent.identifier
        assert agent.permission.granted(pytest_scope)
        assert branch_id != identifier
        assert len(clients) == 1 and clients[0].closed
        assert agent.client is None
        assert original.read_bytes() == original_contents
        assert local_session(tmp_path, branch_id).custom_title == "Alternative design"
        branch_messages = get_session_messages(branch_id, directory=str(tmp_path))
        assert "Original conversation" in str(branch_messages[0].message)
        assert "Branched: Alternative design" in output.getvalue()
        await agent.turn("Try another approach.")
        assert clients[1].options.resume == branch_id
        await agent.resume(identifier)
        assert clients[2].options.resume == identifier
        assert agent.permission.granted(pytest_scope)
        await dispatch("/new", agent, None)
        assert not agent.permission.granted(pytest_scope)
        await agent.close()

    with isolated_process(paths.engine):
        asyncio.run(run())


def test_named_session_title_is_saved_to_the_sdk_transcript(paths, tmp_path, monkeypatch):
    output = StringIO()
    clients = []

    class RecordingClient(MockClient):
        async def get_server_info(self):
            return {"account": {"apiKeySource": "ANTHROPIC_API_KEY"}} if len(clients) == 1 else {}

        async def query(self, prompt):
            transcript(paths, tmp_path, self.identifier, prompt)
            await super().query(prompt)

    def create(options):
        clients.append(RecordingClient(options))
        return clients[-1]

    monkeypatch.setattr(module, "ClaudeSDKClient", create)
    config = Config()
    agent = module.Agent(config, paths, tmp_path, DUMMY_KEY, "test", "/unused",
                         Renderer(config, DUMMY_KEY, Console(file=output, legacy_windows=False)), SimpleNamespace(),
                         Usage(paths.data / "usage.jsonl", False))

    async def run():
        await dispatch("/new Database migration", agent, None)
        assert not clients
        await agent.turn("First message")
        identifier = agent.identifier
        assert local_session(tmp_path, identifier).custom_title == "Database migration"
        await dispatch("/resume", agent, None)
        row = next(line for line in output.getvalue().splitlines() if line.startswith("1. Database migration  |  "))
        assert row.endswith(f"  |  {identifier}")
        assert agent.auth == "API key"
        await dispatch("/new", agent, None)
        await dispatch("/resume Database migration", agent, None)
        assert agent.auth == "unconfirmed"
        assert clients[-1].options.resume == identifier
        assert f"Resumed: Database migration  |  {identifier}" in output.getvalue()
        await agent.close()

    with isolated_process(paths.engine):
        asyncio.run(run())


def test_session_number_uses_the_last_list_until_refreshed(paths, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "ClaudeSDKClient", MockClient)
    output = StringIO()
    config = Config()
    agent = module.Agent(config, paths, tmp_path, DUMMY_KEY, "test", "/unused",
                         Renderer(config, DUMMY_KEY, Console(file=output, legacy_windows=False)), SimpleNamespace(),
                         Usage(paths.data / "usage.jsonl", False))

    async def run():
        ids = [str(uuid4()) for _ in range(12)]
        now = time()
        for number, identifier in enumerate(ids, 1):
            file = transcript(paths, tmp_path, identifier, f"Project notes {number}")
            modified = now - number * 61
            os.utime(file, (modified, modified))
        await dispatch("/resume", agent, None)
        rows = output.getvalue().splitlines()
        assert [row.split(". ", 1)[0] for row in rows[:12]] == [str(n) for n in range(1, 13)]
        assert rows[0] == f"1. Project notes 1  |  1 minute ago  |  {ids[0]}"
        assert rows[9].endswith(ids[9])

        newest = str(uuid4())
        transcript(paths, tmp_path, newest, "New project notes")
        await dispatch("/resume 1", agent, None)
        assert agent.identifier == ids[0]
        await dispatch("/sessions", agent, None)
        await dispatch("/resume 1", agent, None)
        assert agent.identifier == newest
        await agent.close()

    with isolated_process(paths.engine):
        asyncio.run(run())


def test_model_effort_resume_interrupt_failures_and_disconnect(paths, tmp_path, monkeypatch):
    created = []
    output = StringIO()

    def create(options):
        client = MockClient(options)
        created.append(client)
        return client

    monkeypatch.setattr(module, "ClaudeSDKClient", create)
    config = Config()
    render = Renderer(config, DUMMY_KEY, Console(file=output, legacy_windows=False))
    terminal = SimpleNamespace()
    usage = Usage(paths.data / "usage.jsonl", True)
    agent = module.Agent(config, paths, tmp_path, DUMMY_KEY, "test", "/unused", render, terminal, usage)

    async def run():
        await agent.turn("首轮")
        original = agent.identifier
        transcript(paths, tmp_path, original)
        await agent.turn("次轮")
        await dispatch("/model sonnet", agent, terminal)
        assert len(created) == 1
        assert created[0].model == "sonnet"
        await dispatch("/effort max", agent, terminal)
        assert created[0].closed and created[1].options.resume == original
        assert created[1].options.effort == "max"
        assert created[1].options.setting_sources == [] and created[1].options.strict_mcp_config
        assert created[1].options.env["ANTHROPIC_API_KEY"] == DUMMY_KEY
        assert created[1].options.max_budget_usd == 5
        await dispatch("/context", agent, terminal)
        asyncio.get_running_loop().call_later(0.03, agent.request_interrupt)
        await asyncio.wait_for(agent.turn("等待中断"), timeout=2)
        await agent.turn("继续")
        assert created[1].sent == ["等待中断", "继续"]
        await agent.turn("网络断开")
        assert created[1].closed
        assert created[1].sent.count("网络断开") == 1
        await agent.turn("恢复后继续")
        assert created[2].options.resume == original
        assert "网络断开" not in created[2].sent
        await agent.turn("无权限")
        assert "HTTP 403" in output.getvalue()
        assert "provider detail 403" in output.getvalue()
        with pytest.raises(AuthError, match="rejected the API key") as failure:
            await agent.turn("错误密钥")
        assert "HTTP 401" in str(failure.value)
        assert "provider detail 401" in str(failure.value)
        assert DUMMY_KEY not in str(failure.value)
        await agent.close()
        assert all(client.closed for client in created)
        assert "Interrupted." in output.getvalue()
        assert "Context: 10 / 100" in output.getvalue()
        assert DUMMY_KEY not in output.getvalue()

    with isolated_process(paths.engine):
        asyncio.run(run())


def test_resume_failure_has_no_fallback(paths, tmp_path, monkeypatch):
    identifier = str(uuid4())
    transcript(paths, tmp_path, identifier)
    called = []

    class Failing(MockClient):
        async def connect(self):
            called.append(self.options)
            self.options.stderr(f"engine diagnostic: config missing, credential={DUMMY_KEY}")
            raise ConnectionError("cannot resume")

    monkeypatch.setattr(module, "ClaudeSDKClient", Failing)
    config = Config()
    agent = module.Agent(config, paths, tmp_path, DUMMY_KEY, "test", "/unused",
                         Renderer(config, DUMMY_KEY), SimpleNamespace(),
                         Usage(paths.data / "usage.jsonl", True))

    async def run():
        with pytest.raises(RuntimeError, match="Could not resume session") as failure:
            await agent.resume(identifier)
        assert "engine diagnostic: config missing" in str(failure.value)
        assert DUMMY_KEY not in str(failure.value)
        assert len(called) == 1 and called[0].resume == identifier
        await agent.close()

    with isolated_process(paths.engine):
        asyncio.run(run())


@posix_only
@pytest.mark.parametrize("isolation_available", [False, True])
def test_subprocess_tools_require_isolation(paths, tmp_path, monkeypatch, isolation_available):
    monkeypatch.setattr(module, "sandbox_available", lambda: isolation_available)
    config = Config(
        mcp={"offline": {"trusted": True, "command": "/usr/bin/true"}},
        project_skills={str(tmp_path): ["example"]},
    )
    agent = module.Agent(
        config, paths, tmp_path, DUMMY_KEY, "test", "/unused", Renderer(config),
        SimpleNamespace(), Usage(paths.data / "usage.jsonl", False),
    )
    agent.plugin = SimpleNamespace(name="/unused-plugin")

    options = agent.options(resume=False)

    assert options.env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == ("1" if isolation_available else "0")
    assert options.env["ANTHROPIC_API_KEY"] == DUMMY_KEY
    assert options.env["ANTHROPIC_BASE_URL"] == "https://api.anthropic.com"
    assert options.setting_sources == [] and options.strict_mcp_config
    assert {"Read", "Write", "Edit", "Glob", "Grep"} <= set(options.tools)
    assert ("Bash" in options.tools) == isolation_available
    assert bool(options.sandbox) == isolation_available
    if isolation_available:
        filesystem = options.sandbox["filesystem"]
        for name in (".ssh", ".aws", ".config/gh", ".docker", ".netrc", ".git-credentials"):
            assert str((Path.home() / name).resolve()) in filesystem["denyRead"]
        assert str(tmp_path / "CLAUDE.md") in filesystem["denyWrite"]
        assert str(tmp_path / ".claude/CLAUDE.md") in filesystem["denyWrite"]
    assert bool(options.mcp_servers) == isolation_available
    assert bool(options.plugins) == isolation_available
    assert bool(options.skills) == isolation_available
    status = agent.running_config()
    assert status.startswith("Current configuration\n!\nstatus\n")
    assert "\n!\nmodel\n name opus\n!\neffort\n level high\n" in status
    assert "\n!\npermissions\n policy ask\n" in status
    assert "\n!\nprompt\n preset claude_code\n" in status
    assert status.endswith("\n!\nend")
    assert DUMMY_KEY not in status
    if not isolation_available:
        assert {"Bash", "Skill"} <= set(options.disallowed_tools)
        assert agent.permission.decide("Bash", {"command": "true"}).action == "deny"
        assert agent.permission.decide("Skill", {"skill": "example"}).action == "deny"
        assert agent.permission.decide("mcp__offline__example", {}).action == "deny"
        assert agent.permission.decide("Agent", {}).action == "deny"


def test_prompt_edit_reconnects_on_next_turn_with_current_session(paths, tmp_path, monkeypatch):
    clients = []
    output = StringIO()

    class RecordingClient(MockClient):
        async def query(self, prompt):
            if self.options.resume is None:
                transcript(paths, tmp_path, self.identifier, prompt)
            await super().query(prompt)

    def create(options):
        clients.append(RecordingClient(options))
        return clients[-1]

    edits = iter(["Use short replies.", "Show commands first.", None])
    originals = []

    async def edit_text(title, original):
        assert title == "system prompt"
        originals.append(original)
        return next(edits)

    monkeypatch.setattr(module, "ClaudeSDKClient", create)
    config = Config()
    terminal = SimpleNamespace(edit_text=edit_text)
    agent = module.Agent(config, paths, tmp_path, DUMMY_KEY, "test", "/unused",
                         Renderer(config, DUMMY_KEY, Console(file=output, legacy_windows=False)), terminal,
                         Usage(paths.data / "usage.jsonl", False))

    async def run():
        await dispatch("/prompt", agent, terminal)
        assert "No custom system prompt." in output.getvalue()
        await dispatch("/prompt edit", agent, terminal)
        assert not clients
        await dispatch("/prompt show", agent, terminal)
        assert "Use short replies." in output.getvalue()
        await agent.turn("First message")
        identifier = agent.identifier
        assert "Use short replies." in clients[0].options.system_prompt["append"]
        await dispatch("/prompt edit", agent, terminal)
        assert clients[0].closed and len(clients) == 1
        await dispatch("/prompt edit", agent, terminal)
        assert originals == ["", "Use short replies.", "Show commands first."]
        await agent.turn("Follow up")
        assert clients[1].options.resume == identifier
        assert clients[1].options.system_prompt["snapshot"] is False
        assert "Show commands first." in clients[1].options.system_prompt["append"]
        assert "Use short replies." not in clients[1].options.system_prompt["append"]
        await agent.close()

    with isolated_process(paths.engine):
        asyncio.run(run())
