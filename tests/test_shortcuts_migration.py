"""快捷键默认键位迁移：旧版 settings.json 的编辑态「原文模式」Ctrl+Enter → Ctrl+/。

背景：应用会把默认快捷键整层写进 settings.json，并在加载时深合并保留用户值。
因此「把编辑态 toggle_raw 的默认值从 Ctrl+Enter 改成 Ctrl+/」光改
``DEFAULT_SHORTCUTS`` 不够——老文件里仍存着 ``"ctrl+enter"``。这里守的是
``settings._migrate_shortcuts`` 这条一次性迁移：

- 旧版（无 ``shortcuts_schema``）且编辑态 toggle_raw 仍是旧默认 ``ctrl+enter``
  → 迁到新默认 ``ctrl+/``；
- 用户自定义过的其它键位不动；
- 迁移过一次（``shortcuts_schema`` 已是当前版本）后，用户再显式绑定
  ``ctrl+enter`` 也尊重（不再反复覆盖）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.services.shortcuts import DEFAULT_SHORTCUTS, ShortcutManager


@pytest.fixture
def settings_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 SETTINGS_PATH 指到临时文件，不读写项目根 settings.json。"""
    path = tmp_path / "settings.json"
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(path))
    return path


def _load(settings_file: Path, data: dict) -> dict:
    settings_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return cs.load_settings()


def test_legacy_edit_ctrl_enter_migrates_to_ctrl_slash(settings_file: Path) -> None:
    """旧版编辑态默认 Ctrl+Enter → 迁到 Ctrl+/（浏览层本来已是 Ctrl+/）。"""
    settings = _load(
        settings_file, {"shortcuts": {"edit": {"toggle_raw": "ctrl+enter"}}}
    )
    assert settings["shortcuts"]["edit"]["toggle_raw"] == "ctrl+/"
    assert settings["shortcuts"]["browse"]["toggle_raw"] == "ctrl+/"
    assert settings["shortcuts_schema"] == cs.SHORTCUTS_SCHEMA_VERSION
    mgr = ShortcutManager(settings, lambda k, v: None)
    assert mgr.shortcut("edit", "toggle_raw") == "ctrl+/"


def test_migration_matches_case_and_whitespace_variant(settings_file: Path) -> None:
    """旧值写成 ``Ctrl+Enter`` / 带空格也同样按旧默认迁移。"""
    settings = _load(
        settings_file, {"shortcuts": {"edit": {"toggle_raw": " Ctrl+Enter "}}}
    )
    assert settings["shortcuts"]["edit"]["toggle_raw"] == "ctrl+/"


def test_legacy_custom_toggle_raw_is_kept(settings_file: Path) -> None:
    """用户自定义过的键位（不是旧默认值）不被迁移覆盖。"""
    settings = _load(
        settings_file, {"shortcuts": {"edit": {"toggle_raw": "ctrl+alt+r"}}}
    )
    assert settings["shortcuts"]["edit"]["toggle_raw"] == "ctrl+alt+r"


def test_migrated_schema_keeps_explicit_ctrl_enter(settings_file: Path) -> None:
    """已迁移过的配置（schema=2）里用户显式绑回 Ctrl+Enter 时不再被强制改掉。"""
    settings = _load(
        settings_file,
        {
            "shortcuts_schema": cs.SHORTCUTS_SCHEMA_VERSION,
            "shortcuts": {"edit": {"toggle_raw": "ctrl+enter"}},
        },
    )
    assert settings["shortcuts"]["edit"]["toggle_raw"] == "ctrl+enter"


def test_legacy_settings_without_toggle_raw_gets_new_default(
    settings_file: Path,
) -> None:
    """缺失条目补默认值时拿到的是新默认（两层都是 Ctrl+/）。"""
    settings = _load(settings_file, {"shortcuts": {"edit": {}}})
    assert settings["shortcuts"]["edit"]["toggle_raw"] == "ctrl+/"
    assert DEFAULT_SHORTCUTS["edit"]["toggle_raw"] == "ctrl+/"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
