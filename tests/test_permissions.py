import asyncio
from pathlib import Path

from claude_agent_sdk import ToolPermissionContext

from claude_sdk_cli.permissions import Permissions, bash_programs


def test_path_and_tool_policy(paths, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "outside").symlink_to(tmp_path / "external")
    (root / "credentials").symlink_to(paths.key)
    policy = Permissions(root, paths, "read", None, lambda *_: None)
    assert policy.decide("Read", {"file_path": "代码.py"}).action == "allow"
    for tool, data in (
        ("Read", {"file_path": "../external"}),
        ("Read", {"file_path": "outside"}),
        ("Read", {"file_path": "credentials"}),
        ("Read", {"file_path": ".env.production"}),
        ("Glob", {"pattern": "../*"}),
        ("Grep", {"path": "../external", "pattern": "x"}),
        ("Bash", {"command": "ls"}),
        ("Edit", {"file_path": "代码.py"}),
        ("mcp__demo__send", {}),
    ):
        assert policy.decide(tool, data).action == "deny"
    policy.mode = "edit"
    assert policy.decide("Edit", {"file_path": "代码.py"}).action == "allow"
    assert policy.decide("Edit", {"file_path": "../external"}).action == "deny"
    assert policy.decide("Edit", {"file_path": ".claude/settings.json"}).action == "ask"
    assert policy.decide("Write", {"file_path": str(tmp_path / "external")}).action == "ask"
    assert policy.decide("Bash", {"command": "pytest -q"}).action == "ask"
    assert policy.decide("Bash", {"command": "sudo ls"}).action == "deny"
    assert policy.decide("Bash", {"command": "rm -rf /"}).action == "deny"
    assert policy.decide("Bash", {"command": "ls", "dangerouslyDisableSandbox": True}).action == "deny"


def test_hook_catches_autoapprovable_calls_and_approval_is_scoped(paths, tmp_path):
    approvals = iter(["a", "y", "n"])

    async def prompt(*_):
        return next(approvals)

    policy = Permissions(tmp_path, paths, "ask", prompt, lambda *_: None)

    async def run():
        context = ToolPermissionContext()
        bash = {"command": "ls"}
        hook = await policy.pre_tool({"tool_name": "Bash", "tool_input": bash}, "tool1", None)
        assert hook["hookSpecificOutput"]["permissionDecision"] == "ask"
        approved = await policy.can_use("Edit", {"file_path": "a"}, context)
        assert approved.behavior == "allow"
        assert policy.decide("Edit", {"file_path": "a"}).action == "allow"
        assert policy.decide("Write", {"file_path": "src/b"}).action == "allow"
        assert policy.decide("Edit", {"file_path": ".claude/settings.json"}).action == "ask"
        assert policy.decide("Edit", {"file_path": "CLAUDE.md"}).action == "ask"
        assert policy.decide("Edit", {"file_path": ".git/config"}).action == "deny"
        assert policy.decide("Edit", {"file_path": ".env"}).action == "deny"
        assert policy.decide("Edit", {"file_path": str(tmp_path.parent / "elsewhere")}).action == "ask"
        assert (await policy.can_use("Bash", bash, context)).behavior == "allow"
        assert (await policy.can_use("Bash", bash, context)).behavior == "deny"
        policy.mode = "read"
        assert (await policy.can_use("Edit", {"file_path": "a"}, context)).behavior == "deny"

    asyncio.run(run())


def test_bash_protected_paths_are_matched_as_paths(paths, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    policy = Permissions(root, paths, "full", None, lambda *_: None)
    policy.sandboxed_bash = True
    for command in (
        "ls 2>/dev/null",
        "cmd &>/dev/null && ls",
        "echo done >/dev/stderr",
        "cat src/processor.py",
        "python src/system_check.py",
        "grep -r devices docs/",
    ):
        assert policy.decide("Bash", {"command": command}).action == "allow", command
    for command in (
        "cat /proc/self/environ",
        "cat /proc/self/environ;echo",
        "echo `cat /sys/kernel/x`",
        "x=$(cat /dev/sda)",
        'cat "/pr""oc/self/environ"',
        "grep --file=/proc/self/environ a",
        "cat /dev/../proc/self/environ",
        "cat ~/.ssh/id_ed25519",
        "cat $HOME/.aws/credentials",
        "cat ${HOME}/.config/gh/hosts.yml",
        "cat ~/.docker/config.json ~/.netrc",
        "cat x#;cat /proc/self/environ",
        f"ls {paths.config}",
    ):
        assert policy.decide("Bash", {"command": command}).action == "deny", command


def test_credentials_and_project_prompt_are_protected(paths, tmp_path):
    policy = Permissions(tmp_path, paths, "full", None, lambda *_: None)
    policy.sandboxed_bash = True
    for name in (".ssh", ".aws", ".config/gh", ".docker", ".netrc", ".git-credentials"):
        assert (Path.home() / name).resolve() in policy.protected
    assert policy.decide("Read", {"file_path": str(Path.home() / ".docker/config.json")}).action == "deny"
    assert policy.decide("Edit", {"file_path": "CLAUDE.md"}).action == "ask"
    assert policy.decide("Write", {"file_path": "docs/CLAUDE.md"}).action == "ask"
    assert policy.decide("Write", {"file_path": "README.md"}).action == "allow"
    assert policy.decide("Bash", {"command": "echo hi >> CLAUDE.md"}).action == "ask"
    assert policy.decide("Bash", {"command": "echo hi >> README.md"}).action == "allow"


def test_bash_programs_only_reads_plain_command_lists():
    assert bash_programs("pytest -q") == [("pytest",)]
    assert bash_programs("git status --short") == [("git", "status")]
    assert bash_programs("cd src && pytest -q 2>&1 | tail -n 5") == [("cd",), ("pytest",), ("tail",)]
    assert bash_programs('git commit -m "fix; then | curl x"') == [("git", "commit")]
    assert bash_programs("ls > out.txt; wc -l < out.txt") == [("ls",), ("wc",)]
    for command in (
        "pytest\ncurl example.com",
        "echo `curl example.com`",
        "echo $(curl example.com)",
        "diff <(ls a) <(ls b)",
        "(curl example.com)",
        "pytest & curl example.com",
        "FOO=1 curl example.com",
        "2>/dev/null curl example.com",
        "bash -c 'curl example.com'",
        "/usr/bin/env curl example.com",
        "xargs curl < urls",
        "if true; then curl example.com; fi",
        "git -C repo push",
        "$CMD example.com",
        "pytest;;",
        "cat <<EOF",
        "echo 'unterminated",
        "pytest#; curl example.com",
    ):
        assert bash_programs(command) is None, command


def test_always_allow_bash_covers_the_approved_programs_only(paths, tmp_path):
    answers = []

    async def prompt(name, fields, reason, label):
        answers.append(label)
        return "a"

    policy = Permissions(tmp_path, paths, "ask", prompt, lambda *_: None)
    context = ToolPermissionContext()

    async def run():
        assert (await policy.can_use("Bash", {"command": "git status"}, context)).behavior == "allow"
        assert answers == ["Always allow `git status` commands in this session"]
        assert policy.decide("Bash", {"command": "git status --short"}).action == "allow"
        assert policy.decide("Bash", {"command": "git push"}).action == "ask"
        assert policy.decide("Bash", {"command": "git status && curl example.com"}).action == "ask"
        assert (await policy.can_use("Bash", {"command": "cd src && pytest -q"}, context)).behavior == "allow"
        assert policy.decide("Bash", {"command": "pytest tests/test_x.py"}).action == "allow"
        assert policy.decide("Bash", {"command": "cd docs; git status"}).action == "allow"
        # Safety denials win over anything approved for the session.
        for command in (
            "pytest; rm -rf build", "sudo pytest", "pytest ~/.ssh/id_rsa", "git status /proc/self/environ",
            "pytest $ANTHROPIC_API_KEY", "pytest x#;cat /proc/self/environ",
        ):
            assert policy.decide("Bash", {"command": command}).action == "deny", command
        assert policy.decide("Bash", {"command": "pytest", "dangerouslyDisableSandbox": True}).action == "deny"
        assert policy.decide("Bash", {"command": "pytest", "run_in_background": True}).action == "deny"
        # Commands that touch CLAUDE.md are never covered.
        claude_md = policy.decide("Bash", {"command": "pytest > CLAUDE.md"})
        assert claude_md.action == "ask" and claude_md.scope is None
        # Commands a program approval cannot describe are approved as exact text.
        exact = "echo $(date)"
        assert (await policy.can_use("Bash", {"command": exact}, context)).behavior == "allow"
        assert answers[-1] == "Always allow this exact command in this session"
        assert policy.decide("Bash", {"command": exact}).action == "allow"
        assert policy.decide("Bash", {"command": "echo $(whoami)"}).action == "ask"
        policy.mode = "read"
        assert policy.decide("Bash", {"command": "git status"}).action == "deny"

    asyncio.run(run())


def test_session_approvals_for_tools_skills_and_outside_reads(paths, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    shared = tmp_path / "shared"
    (shared / "docs").mkdir(parents=True)
    (shared / "docs" / "guide.md").write_text("x")
    (shared / ".env").write_text("x")
    policy = Permissions(root, paths, "ask", None, lambda *_: None)
    for name, fields in (
        ("mcp__demo__search", {}),
        ("Skill", {"skill": "project-skills:review"}),
        ("Grep", {"path": str(shared / "docs"), "pattern": "x"}),
        ("Write", {"file_path": str(shared / "notes.md")}),
    ):
        decision = policy.decide(name, fields)
        assert decision.action == "ask" and decision.scope is not None
        policy.grant(decision.scope)
        assert policy.decide(name, fields).action == "allow"
    assert policy.decide("mcp__demo__send", {}).action == "ask"
    assert policy.decide("Skill", {"skill": "project-skills:deploy"}).action == "ask"
    assert policy.decide("Read", {"file_path": str(shared / "docs" / "guide.md")}).action == "allow"
    assert policy.decide("Read", {"file_path": str(shared / "other.md")}).action == "ask"
    assert policy.decide("Read", {"file_path": str(shared / ".env")}).action == "deny"
    assert policy.decide("Write", {"file_path": str(shared / "other.md")}).action == "ask"
    assert policy.decide("Read", {"file_path": str(paths.key)}).action == "deny"


def test_concurrent_requests_wait_for_one_answer(paths, tmp_path):
    calls = []

    async def prompt(*args):
        calls.append(args)
        await asyncio.sleep(0.01)
        return "a"

    policy = Permissions(tmp_path, paths, "ask", prompt, lambda *_: None)
    context = ToolPermissionContext()

    async def run():
        results = await asyncio.gather(*(
            policy.can_use("Write", {"file_path": f"file{n}.py"}, context) for n in range(4)
        ))
        assert [result.behavior for result in results] == ["allow"] * 4
        assert len(calls) == 1

    asyncio.run(run())


def test_approvals_are_saved_per_session_and_can_be_inherited(paths, tmp_path):
    first, second = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    policy = Permissions(tmp_path, paths, "ask", None, lambda *_: None)
    policy.load(paths.data, first)
    policy.grant(policy.decide("Bash", {"command": "pytest -q"}).scope)
    reloaded = Permissions(tmp_path, paths, "ask", None, lambda *_: None)
    reloaded.load(paths.data, first)
    assert reloaded.decide("Bash", {"command": "pytest"}).action == "allow"
    reloaded.load(paths.data, second)
    assert reloaded.decide("Bash", {"command": "pytest"}).action == "ask"
    reloaded.load(paths.data, second, inherited=policy.approved)
    reloaded.load(paths.data, second)
    assert reloaded.decide("Bash", {"command": "pytest"}).action == "allow"
    stored = paths.data / "approvals" / f"{second}.json"
    assert stored.stat().st_mode & 0o077 == 0
    stored.write_text('[["bash", "curl"], ["anything", "x"], "junk", ["bash", 1]]')
    reloaded.load(paths.data, second)
    assert reloaded.approved == {("bash", "curl")}
    stored.write_text("not json")
    reloaded.load(paths.data, second)
    assert reloaded.approved == set()
