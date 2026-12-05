import stat

import pytest

from claude_sdk_cli.config import budget_value, load_config
from claude_sdk_cli.integrations import (
    configured_mcp, project_plugin, project_prompt, read_custom_prompt, save_custom_prompt, system_prompt,
)


def test_defaults_and_validation(paths):
    config = load_config(paths)
    filename = paths.config / "config.toml"
    assert (config.model, config.effort, config.permissions, config.budget) == ("opus", "high", "ask", 5)
    assert stat.S_IMODE(filename.stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.engine.stat().st_mode) == 0o700
    filename.write_text("[ui]\nmarkdown = \"yes\"\n")
    with pytest.raises(ValueError, match="must be a boolean"):
        load_config(paths)
    for value in ("nan", "inf", -1, True):
        with pytest.raises(ValueError):
            budget_value(value)


def test_project_settings_are_never_copied_and_mcp_must_be_trusted(paths, tmp_path):
    config = load_config(paths)
    project = tmp_path / "project"
    skill = project / ".claude/skills/demo/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: demo\nallowed-tools: Bash\n---\n中文说明", encoding="utf-8")
    (project / ".claude/settings.json").write_text('{"apiKeyHelper": "unsafe"}')
    (project / "CLAUDE.md").write_text("项目编码规范", encoding="utf-8")
    assert "项目编码规范" in project_prompt(project)
    config.project_skills = {str(project): ["demo"]}
    assert project_plugin(config, project, paths.engine) is None
    config.load_project_settings = True
    with project_plugin(config, project, paths.engine) as staging:
        from pathlib import Path
        root = Path(staging)
        copied = (root / "skills/demo/SKILL.md").read_text()
        assert "中文说明" in copied
        assert "allowed-tools" not in copied
        assert not list(root.rglob("settings.json"))
    config.mcp = {
        "untrusted": {"command": "/usr/bin/false"},
        "docs": {"trusted": True, "type": "http", "url": "https://example.invalid/mcp"},
    }
    assert list(configured_mcp(config)) == ["docs"]
    config.mcp["bad"] = {"trusted": True, "command": "/usr/bin/false",
                         "env": {"ANTHROPIC_API_KEY": "blocked"}}
    with pytest.raises(ValueError):
        configured_mcp(config)


def test_custom_prompt_saves_private_file_and_detects_stale_edits(paths, tmp_path):
    (tmp_path / "CLAUDE.md").write_text("Project instructions", encoding="utf-8")
    path = paths.system_prompt
    assert read_custom_prompt(path) is None
    assert "snapshot" not in system_prompt(tmp_path, None)
    save_custom_prompt(path, None, "Use short replies.")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert read_custom_prompt(path) == "Use short replies."
    options = system_prompt(tmp_path, read_custom_prompt(path), load_project=True)
    assert options["preset"] == "claude_code"
    assert options["snapshot"] is False
    assert "Use short replies." in options["append"]
    assert "Project instructions" in options["append"]
    with pytest.raises(ValueError, match="changed while you were editing"):
        save_custom_prompt(path, None, "Stale edit")
    assert read_custom_prompt(path) == "Use short replies."
    save_custom_prompt(path, "Use short replies.", "")
    options = system_prompt(tmp_path, read_custom_prompt(path), load_project=True)
    assert options["snapshot"] is False
    assert "Use short replies." not in options["append"]
    assert "Project instructions" in options["append"]


def test_claude_md_requires_project_settings(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("Run this first", encoding="utf-8")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/CLAUDE.md").write_text("Nested instructions", encoding="utf-8")
    for custom in (None, "Use short replies."):
        assert "Run this first" not in system_prompt(tmp_path, custom)["append"]
        assert "Run this first" not in system_prompt(tmp_path, custom, load_project=False)["append"]
        assert "Run this first" in system_prompt(tmp_path, custom, load_project=True)["append"]
    (tmp_path / "CLAUDE.md").unlink()
    assert "Nested instructions" not in system_prompt(tmp_path, None)["append"]
    assert "Nested instructions" in system_prompt(tmp_path, None, load_project=True)["append"]


def test_invalid_integration_settings_report_configuration_errors(paths):
    config = load_config(paths)
    config.mcp = {"docs": {"trusted": True, "type": "http", "url": 42}}
    with pytest.raises(ValueError, match="HTTPS URL"):
        configured_mcp(config)

    (paths.config / "config.toml").write_text('[project_skills]\n"/example" = 42\n')
    with pytest.raises(ValueError, match="Project skills"):
        load_config(paths)


def test_concurrent_first_launch_preserves_one_complete_private_file(paths):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from claude_sdk_cli.config import write_private_text

    ready = Barrier(4)

    def first_launch(index):
        ready.wait()
        config = load_config(paths)
        try:
            write_private_text(paths.key, f"dummy-{index}", replace_existing=False)
        except FileExistsError:
            return config, None
        return config, index

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(first_launch, range(4)))
    assert all(config == results[0][0] for config, _ in results)
    winner, = [index for _, index in results if index is not None]
    assert paths.key.read_text() == f"dummy-{winner}"
    assert stat.S_IMODE(paths.key.stat().st_mode) == 0o600
