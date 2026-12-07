import asyncio
import base64
import shutil
import subprocess
from types import SimpleNamespace

from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
import pytest

from claude_sdk_cli.attachments import MAX_FILES, Expander, prepare
from claude_sdk_cli.permissions import Permissions
from claude_sdk_cli.terminal import Commands
from conftest import DUMMY_KEY

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "src/pkg").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src/a.py").write_text("print('a')\n", newline="\n")
    (root / "src/b.py").write_text("print('b')\n")
    (root / "src/pkg/c.py").write_text("print('c')\n")
    (root / "src/.hidden.py").write_text("hidden\n")
    (root / "docs/说明.md").write_text("# 说明\n", encoding="utf-8")
    (root / "shot.png").write_bytes(PNG)
    return root


def expander(root, paths, mode="ask"):
    return Expander(root, Permissions(root, paths, mode, None, lambda *_: None), DUMMY_KEY)


def test_plain_messages_are_unchanged(project, paths):
    expand = expander(project, paths).expand
    for text in ("hello", "mail me at a@b.com", "use @property here", "@@src/a.py stays literal"):
        result = expand(text)
        assert result.attachments == [] and not result.needs_confirmation
    assert expand("@@src/a.py stays literal").prompt() == "@src/a.py stays literal"
    assert expand("mail a@b.com").prompt() == "mail a@b.com"


def test_explicit_file_and_trailing_punctuation(project, paths):
    result = expander(project, paths).expand("Explain @src/a.py, then @docs/说明.md.")
    assert [item.label for item in result.attachments] == ["src/a.py", "docs/说明.md"]
    assert not result.needs_confirmation
    content = result.prompt()
    assert content[0] == {"type": "text", "text": "Explain @src/a.py, then @docs/说明.md."}
    assert content[1]["text"] == '<file path="src/a.py">\nprint(\'a\')\n</file>'


def test_wildcards_match_files_and_ask_before_sending(project, paths):
    expand = expander(project, paths).expand
    result = expand("Review @src/*.py")
    assert [item.label for item in result.attachments] == ["src/a.py", "src/b.py"]
    assert result.wildcard and result.needs_confirmation
    result = expand("Review @**/*.py and @src/a.py")
    assert [item.label for item in result.attachments] == ["src/a.py", "src/b.py", "src/pkg/c.py"]
    assert "src/.hidden.py" not in result.summary()
    assert "Attaching 3 files" in result.summary()
    with pytest.raises(ValueError, match="matches no files"):
        expand("@src/*.rs")


def test_wildcards_stay_inside_the_project(project, paths):
    expand = expander(project, paths).expand
    for pattern in ("@/etc/*", "@~/*", "@../*", "@src/../../*"):
        with pytest.raises(ValueError, match="only inside the project"):
            expand(pattern)
    (project / "src/link.py").symlink_to(project.parent / "outside.py")
    (project.parent / "outside.py").write_text("secret\n")
    result = expand("@src/*.py")
    assert "src/link.py" not in [item.label for item in result.attachments]
    assert any("link.py (links outside the project)" in note for note in result.notes)


def test_images_become_image_blocks(project, paths):
    result = expander(project, paths).expand("What is in @shot.png?")
    item, = result.attachments
    assert item.image and item.media_type == "image/png"
    label, image = result.prompt()[1:]
    assert label["text"] == '<image path="shot.png">'
    assert image["source"] == {"type": "base64", "media_type": "image/png",
                               "data": base64.b64encode(PNG).decode()}


def test_sensitive_binary_and_secret_files_are_refused(project, paths):
    expand = expander(project, paths).expand
    (project / ".env").write_text("TOKEN=1\n")
    (project / "conf").mkdir()
    (project / "conf/server.pem").write_text("-----BEGIN-----\n")
    (project / "conf/app.toml").write_text("name = 'x'\n")
    (project / "conf/blob.bin").write_bytes(b"\0\1\2")
    (project / "key.txt").write_text(f"key={DUMMY_KEY}\n")
    paths.key.write_text("not a real key\n")
    for text, message in (
        ("@.env", "credentials and protected files"),
        ("@conf/server.pem", "credentials and protected files"),
        ("@conf/blob.bin", "binary file"),
        ("@key.txt", "API key"),
        ("@src", "is a directory"),
        ("@missing/file.py", "no such file"),
        (f"@{paths.key}", "credentials and protected files"),
    ):
        with pytest.raises(ValueError, match=message):
            expand(text)
    result = expand("@conf/*")
    assert [item.label for item in result.attachments] == ["conf/app.toml"]
    assert "server.pem" in result.notes[0] and "blob.bin (binary file" in result.notes[0]
    with pytest.raises(ValueError, match="sensitive"):
        expand("@**/.env*")


def test_files_outside_the_project_follow_the_permission_policy(project, paths):
    outside = project.parent / "notes.md"
    outside.write_text("notes\n")
    result = expander(project, paths, "ask").expand(f"@{outside}")
    assert result.outside and result.needs_confirmation
    assert result.attachments[0].label == str(outside)
    with pytest.raises(ValueError, match="Read-only mode"):
        expander(project, paths, "read").expand(f"@{outside}")


def test_limits(project, paths):
    for number in range(MAX_FILES + 1):
        (project / "docs" / f"{number}.txt").write_text("x")
    with pytest.raises(ValueError, match="at most"):
        expander(project, paths).expand("@docs/*.txt")
    (project / "big.txt").write_text("x" * (300 * 1024))
    with pytest.raises(ValueError, match="over the"):
        expander(project, paths).expand("@big.txt")


@pytest.mark.skipif(not shutil.which("git"), reason="git is not installed")
def test_wildcards_skip_git_ignored_files(project, paths):
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / ".gitignore").write_text("build/\n")
    (project / "build").mkdir()
    (project / "build/gen.py").write_text("generated\n")
    labels = [item.label for item in expander(project, paths).expand("@**/*.py").attachments]
    assert "build/gen.py" not in labels and "src/a.py" in labels
    assert expander(project, paths).expand("@build/gen.py").attachments[0].label == "build/gen.py"


def test_prepare_lists_and_confirms(project, paths):
    lines = []
    answers = []

    class FakeTerminal:
        async def confirm(self, question, default):
            answers.append(question)
            return False

    agent = SimpleNamespace(root=project, key=DUMMY_KEY,
                            permission=Permissions(project, paths, "ask", None, lambda *_: None),
                            render=SimpleNamespace(line=lambda text, style=None: lines.append(text)))
    assert asyncio.run(prepare("@src/*.py", agent, FakeTerminal())) is None
    assert answers == ["Send? [Y/n] "] and "Message not sent." in lines
    assert asyncio.run(prepare("plain", agent, FakeTerminal())) == "plain"
    assert asyncio.run(prepare("@src/a.py", agent, FakeTerminal()))[1]["type"] == "text"


def test_tab_completes_paths(project):
    commands = Commands(lambda: [], project)

    def complete(text):
        return [item.text for item in commands.get_completions(Document(text), CompleteEvent())]

    assert complete("look at @sr") == ["@src/"]
    assert complete("look at @src/") == ["@src/a.py", "@src/b.py", "@src/pkg/"]
    assert complete("@src/.h") == ["@src/.hidden.py"]
    assert complete("@cl") == ["@clipboard"]
    assert complete("@src/*") == []
    (project / ".ssh").mkdir()
    assert complete("@.s") == []
    assert complete("/sta") == ["/status"]


def test_content_blocks_are_sent_as_one_user_message():
    from claude_sdk_cli.agent import user_message

    async def collect():
        return [message async for message in user_message([{"type": "text", "text": "hi"}])]

    assert asyncio.run(collect()) == [{
        "type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "hi"}]},
        "parent_tool_use_id": None,
    }]
