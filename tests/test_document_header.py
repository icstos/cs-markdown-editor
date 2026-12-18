"""文档头文件（YAML frontmatter）服务与格式化接入测试。

覆盖：
1. 服务纯函数：标准 9 字段顺序、缺失添加、已存在且内容改动时刷新更新时间、
   无改动不触碰、已有头文件其它字段/顺序保留、多选/布尔/预置值计算；
2. 设置默认值与深合并（旧 settings.json 缺键回填默认，用户删空保留空列表）；
3. 格式化动作接入：开关关闭保持旧行为；开启时缺失头文件则添加；已存在且本次
   格式化改动了内容则刷新更新时间；无改动不写回、不推历史；原文模式同样生效。
"""

import os
import re
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cs_markdown_editor.config.settings import DEFAULT_SETTINGS, load_settings
from cs_markdown_editor.models.document import Document
from cs_markdown_editor.parser import parse_markdown, serialize
from cs_markdown_editor.services.frontmatter import (
    BOOL_FIELDS,
    DEFAULT_PRESETS,
    HEADER_FIELDS,
    MULTI_FIELDS,
    SUMMARY_FIELD_SEP,
    SUMMARY_FIELDS,
    SUMMARY_VALUE_SEP,
    TIME_FIELDS,
    apply_header,
    build_header,
    file_times,
    format_bool_value,
    format_multi_value,
    format_timestamp,
    has_header,
    header_span,
    normalize_presets,
    parse_bool_value,
    parse_multi_value,
    presets_from_settings,
    summary_segments,
    summary_text,
)
from cs_markdown_editor.views.editor._format import build_format

CREATED = "2026-01-01 00:00:00"
UPDATED = "2026-02-02 00:00:00"
NOW = "2026-12-17 19:00:00"

_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


# ---------------------------------------------------------------------------
# 1. 服务纯函数
# ---------------------------------------------------------------------------

def test_header_fields_are_the_required_nine_in_order():
    assert HEADER_FIELDS == (
        "类型", "标签", "系列", "创建时间", "更新时间",
        "是否可评论", "是否附带版权", "短链接", "摘要",
    )
    assert MULTI_FIELDS == ("类型", "标签", "系列")
    assert TIME_FIELDS == ("创建时间", "更新时间")
    assert BOOL_FIELDS == ("是否可评论", "是否附带版权")


def test_build_header_exact_layout():
    block = build_header(CREATED, UPDATED)
    lines = block.split("\n")
    assert lines[0] == "---" and lines[-1] == "---"
    assert len(lines) == len(HEADER_FIELDS) + 2
    # 顺序与值：时间为参数给定，其余字段空值写 `key:`（无尾随空格）
    assert lines[1:10] == [
        "类型:", "标签:", "系列:",
        f"创建时间: {CREATED}", f"更新时间: {UPDATED}",
        "是否可评论:", "是否附带版权:", "短链接:", "摘要:",
    ]


def test_build_header_accepts_extra_values():
    block = build_header(CREATED, UPDATED, {"标签": "[技术, 生活]", "摘要": "一句摘要"})
    assert "标签: [技术, 生活]" in block
    assert "摘要: 一句摘要" in block


def test_apply_header_adds_when_absent():
    out = apply_header("标题text  \n", created_at=CREATED, updated_at=UPDATED, now=NOW)
    assert out.startswith("---\n类型:\n")
    assert out.endswith("---\n标题text  \n")
    assert f"创建时间: {CREATED}" in out
    assert f"更新时间: {UPDATED}" in out
    assert has_header(out)


def test_apply_header_strips_leading_blank_lines_when_adding():
    out = apply_header("\n\n正文\n", created_at=CREATED, updated_at=UPDATED, now=NOW)
    assert out.endswith("---\n正文\n")


def test_apply_header_existing_sets_file_mtime_when_body_unchanged():
    """无内容改动：更新时间改为文件最后修改时间；目标值相同则原样返回。"""
    text = f"---\n类型:\n标签:\n系列:\n创建时间: {CREATED}\n更新时间: {UPDATED}\n---\n正文\n"
    same = apply_header(text, created_at="x", updated_at=UPDATED, now=NOW, changed=False)
    assert same == text

    mtime_text = "2026-05-06 07:08:09"
    out = apply_header(text, created_at="x", updated_at=mtime_text, now=NOW, changed=False)
    assert f"更新时间: {mtime_text}" in out
    assert f"创建时间: {CREATED}" in out
    assert "更新时间: y" not in out and NOW not in out


def test_apply_header_existing_changed_refreshes_only_updated_time():
    text = (
        "---\n"
        "类型: 文章\n"
        "标签: [技术, 生活]\n"
        "系列:\n"
        "自定义: 保留我\n"
        f"创建时间: {CREATED}\n"
        f"更新时间: {UPDATED}\n"
        "是否可评论: 是\n"
        "是否附带版权: 否\n"
        "短链接:\n"
        "摘要:\n"
        "---\n正文\n"
    )
    out = apply_header(text, created_at="x", updated_at="y", now=NOW, changed=True)
    assert f"更新时间: {NOW}" in out
    assert f"创建时间: {CREATED}" in out
    assert "自定义: 保留我" in out
    assert "标签: [技术, 生活]" in out
    assert "创建时间: y" not in out  # 创建时间不随格式化刷新
    assert out.index("创建时间") < out.index("更新时间")


def test_apply_header_existing_changed_without_updated_line_inserts_before_fence():
    text = "---\ntitle: hi\n---\n正文\n"
    out = apply_header(text, created_at="x", updated_at="y", now=NOW, changed=True)
    assert f"title: hi\n更新时间: {NOW}\n---\n正文" in out
    # 原键保留且顺序不变（更新时间补在闭合围栏前）
    assert out.index("title: hi") < out.index("更新时间") < out.index("正文")


def test_header_span_requires_paired_fence():
    assert header_span("---\na: 1\n---\n") == (0, 2)
    assert header_span("---\n没有闭合\n") is None
    assert header_span("正文\n---\n") is None
    assert not has_header("---\n没有闭合\n")


def test_multi_value_parse_and_format_roundtrip():
    for raw, expected in [
        ("", []),
        ("[技术, 生活]", ["技术", "生活"]),
        ("【技术、生活】", ["技术", "生活"]),
        ("技术，生活；读书", ["技术", "生活", "读书"]),
        ("技术, 技术,  生活", ["技术", "生活"]),
    ]:
        assert parse_multi_value(raw) == expected
    assert format_multi_value(["技术", "生活"]) == "[技术, 生活]"
    assert format_multi_value([]) == ""
    assert parse_multi_value(format_multi_value(["A", "B"])) == ["A", "B"]


def test_summary_follows_field_order_and_separators():
    """折叠态摘要：类型/标签/系列/短链接，字段间「 | 」，多项「，」，其它字段不进摘要。"""
    pairs = [
        ("摘要", "一段摘要"),
        ("短链接", "https://example.com/a"),
        ("系列", "[通用, 专题]"),
        ("更新时间", UPDATED),
        ("标签", "[技术，生活]"),
        ("类型", "[笔记, 教程]"),
    ]
    assert SUMMARY_FIELDS == ("类型", "标签", "系列", "短链接")
    assert SUMMARY_FIELD_SEP == " | "
    assert SUMMARY_VALUE_SEP == "，"
    assert summary_segments(pairs) == [
        ("类型", "笔记，教程"),
        ("标签", "技术，生活"),
        ("系列", "通用，专题"),
        ("短链接", "https://example.com/a"),
    ]
    assert summary_text(pairs) == (
        "类型：笔记，教程 | 标签：技术，生活 | 系列：通用，专题 | 短链接：https://example.com/a"
    )


def test_summary_skips_empty_fields_and_ignores_other_fields():
    assert summary_segments([("类型", ""), ("标签", "[技术]"), ("摘要", "x")]) == [
        ("标签", "技术")
    ]
    assert summary_text([("类型", ""), ("短链接", "https://a.b")]) == "短链接：https://a.b"
    assert summary_segments([]) == []
    assert summary_text([]) == ""
    # 空值 / 多余空白：不产生孤立分隔符或空段
    assert summary_text([("类型", "  "), ("标签", "")]) == ""
    assert summary_segments([("类型", "笔记"), ("短链接", "")]) == [("类型", "笔记")]


def test_bool_value_parse_and_format():
    for raw in ("是", "true", "YES", "1", "允许"):
        assert parse_bool_value(raw) is True
    for raw in ("否", "false", "no", "0", "", "随便"):
        assert parse_bool_value(raw) is False
    assert format_bool_value(True) == "是"
    assert format_bool_value(False) == "否"


def test_format_timestamp_and_file_times(tmp_path):
    ts = 1700000000.0
    text = format_timestamp(ts)
    assert _TIMESTAMP_RE.match(text)

    p = tmp_path / "doc.md"
    p.write_text("hi", encoding="utf-8")
    created, updated = file_times(str(p))
    assert _TIMESTAMP_RE.match(created) and _TIMESTAMP_RE.match(updated)

    fallback_created, fallback_updated = file_times(None, now=ts)
    assert fallback_created == text == fallback_updated
    missing_created, missing_updated = file_times(str(tmp_path / "nope.md"), now=ts)
    assert missing_created == text == missing_updated


def test_normalize_presets_defaults_and_sanitize():
    defaults = normalize_presets(None)
    assert defaults == {k: list(v) for k, v in DEFAULT_PRESETS.items()}

    # 已有合法列表（含空列表）保留；脏值清洗去重
    raw = {"类型": ["  文章 ", "文章", "", 3], "标签": [], "系列": ["专题"]}
    got = normalize_presets(raw)
    assert got == {"类型": ["文章"], "标签": [], "系列": ["专题"]}

    # 缺键回退默认
    partial = normalize_presets({"类型": ["文章"]})
    assert partial["类型"] == ["文章"]
    assert partial["标签"] == DEFAULT_PRESETS["标签"]


def test_presets_from_settings():
    got = presets_from_settings({"frontmatter_presets": {"类型": ["文章"]}})
    assert got["类型"] == ["文章"]
    assert got["标签"] == DEFAULT_PRESETS["标签"]
    assert presets_from_settings({}) == {k: list(v) for k, v in DEFAULT_PRESETS.items()}


def test_default_settings_include_frontmatter_config():
    assert DEFAULT_SETTINGS["format_frontmatter"] is True
    assert DEFAULT_SETTINGS["frontmatter_collapsed"] is True
    assert DEFAULT_SETTINGS["frontmatter_presets"] == {
        k: list(v) for k, v in DEFAULT_PRESETS.items()
    }


def test_load_settings_deep_merges_old_settings_without_frontmatter_keys(tmp_path, monkeypatch):
    old = {"format_frontmatter": False, "shortcuts": {}}
    path = tmp_path / "settings.json"
    path.write_text(__import__("json").dumps(old, ensure_ascii=False), encoding="utf-8")
    import cs_markdown_editor.config.settings as cs

    monkeypatch.setattr(cs, "SETTINGS_PATH", str(path))
    loaded = load_settings()
    assert loaded["format_frontmatter"] is False  # 用户值保留
    assert loaded["frontmatter_collapsed"] is True  # 旧设置缺键 → 默认收起
    assert loaded["frontmatter_presets"] == {k: list(v) for k, v in DEFAULT_PRESETS.items()}

    # 部分字段配置：已配字段保留（空列表也保留），缺的字段补默认
    path.write_text(
        __import__("json").dumps({"frontmatter_presets": {"类型": [], "标签": ["技术"]}},
                                 ensure_ascii=False),
        encoding="utf-8",
    )
    loaded = load_settings()
    assert loaded["frontmatter_presets"] == {
        "类型": [],
        "标签": ["技术"],
        "系列": DEFAULT_PRESETS["系列"],
    }


# ---------------------------------------------------------------------------
# 3. 格式化动作接入
# ---------------------------------------------------------------------------

class _Ref:
    def __init__(self, value=None):
        self.current = value


def _make_ctx(doc: Document, *, settings: dict, file_path: str | None = None,
              raw_mode: bool = False, raw_draft: str = ""):
    calls: list = []
    ctx = types.SimpleNamespace(
        restoring=_Ref(False),
        raw_mode=raw_mode,
        raw_draft=raw_draft,
        document=doc,
        file_path=file_path,
        settings=settings,
        push_history=lambda: calls.append("push_history"),
        set_raw_draft=lambda v: calls.append(("set_raw_draft", v)),
        mark_dirty=lambda: calls.append("mark_dirty"),
        set_cursor_li=lambda v: calls.append(("set_cursor_li", v)),
        set_cursor_off=lambda v: calls.append(("set_cursor_off", v)),
        set_nav_seq=lambda v: calls.append(("set_nav_seq", v)),
        nav_seq=5,
    )
    return ctx, calls


def _fmt(ctx):
    build_format(ctx)["format_document"]()


def test_format_off_does_not_add_header():
    doc = parse_markdown("标题text  ")
    ctx, _calls = _make_ctx(doc, settings={"format_frontmatter": False})
    _fmt(ctx)
    text = serialize(doc)
    assert not has_header(text)
    assert text.startswith("标题 text")


def test_format_adds_header_when_absent():
    doc = parse_markdown("标题text  ")
    ctx, calls = _make_ctx(doc, settings={})  # 缺省开启
    _fmt(ctx)
    text = serialize(doc)
    assert has_header(text)
    lines = text.split("\n")
    assert lines[0] == "---"
    assert lines[1] == "类型:"
    assert "标题 text" in text
    assert doc.lines[0].block_type.value == "frontmatter"
    assert "push_history" in calls and "mark_dirty" in calls


def test_format_added_header_uses_file_times(tmp_path):
    p = tmp_path / "doc.md"
    p.write_text("内容text  \n", encoding="utf-8")
    os.utime(p, (1700000000.0, 1700000000.0))
    expected_created, expected_updated = file_times(str(p))

    # 正文已规范（本次格式化不改内容）→ 更新时间取文件最后修改时间
    doc = parse_markdown("内容 text")
    ctx, _ = _make_ctx(doc, settings={}, file_path=str(p))
    _fmt(ctx)
    text = serialize(doc)
    assert f"创建时间: {expected_created}" in text
    assert f"更新时间: {expected_updated}" in text

    # 正文被格式化改动 → 更新时间改为当前时间
    doc2 = parse_markdown("内容text  ")
    ctx2, _ = _make_ctx(doc2, settings={}, file_path=str(p))
    _fmt(ctx2)
    text2 = serialize(doc2)
    m = re.search(r"更新时间: (.+)", text2)
    assert m and _TIMESTAMP_RE.match(m.group(1).strip())
    assert m.group(1).strip() != expected_updated


def test_format_existing_header_body_changed_refreshes_updated_time():
    old_updated = "2000-01-01 00:00:00"
    md = (
        "---\n"
        "类型: 文章\n"
        "标签: [技术, 生活]\n"
        "系列:\n"
        f"创建时间: {CREATED}\n"
        f"更新时间: {old_updated}\n"
        "是否可评论: 是\n"
        "是否附带版权: 否\n"
        "短链接:\n"
        "摘要:\n"
        "---\n"
        "标题text  \n"
    )
    doc = parse_markdown(md)
    ctx, calls = _make_ctx(doc, settings={})
    _fmt(ctx)
    text = serialize(doc)
    assert "标题 text" in text
    assert f"更新时间: {old_updated}" not in text
    m = re.search(r"更新时间: (.+)", text)
    assert m and _TIMESTAMP_RE.match(m.group(1).strip())
    assert f"创建时间: {CREATED}" in text
    assert "标签: [技术, 生活]" in text
    assert "是否可评论: 是" in text
    assert "push_history" in calls


def test_format_existing_header_no_content_change_uses_file_mtime(tmp_path):
    """无内容改动：更新时间改为文件最后修改时间；与文件 mtime 一致时零写回。"""
    p = tmp_path / "doc.md"
    p.write_text("x", encoding="utf-8")
    ts = 1_700_000_000.0
    os.utime(p, (ts, ts))
    _created, mtime_text = file_times(str(p))

    md = (
        "---\n"
        "类型: 文章\n"
        "创建时间: 2020-01-01 00:00:00\n"
        "更新时间: 2020-01-01 00:00:00\n"
        "---\n"
        "正文 text\n"
    )
    doc = parse_markdown(md)
    ctx, calls = _make_ctx(doc, settings={}, file_path=str(p))
    _fmt(ctx)
    text = serialize(doc)
    assert f"更新时间: {mtime_text}" in text
    assert "更新时间: 2020-01-01 00:00:00" not in text
    assert "创建时间: 2020-01-01 00:00:00" in text
    assert "push_history" in calls

    # 已与文件 mtime 一致：再格式化应是零写回
    calls.clear()
    ctx2, calls2 = _make_ctx(doc, settings={}, file_path=str(p))
    _fmt(ctx2)
    assert serialize(doc) == text
    assert "push_history" not in calls2
    assert "mark_dirty" not in calls2


def test_format_raw_mode_adds_and_updates_header():
    ctx, calls = _make_ctx(Document(lines=[]), settings={}, raw_mode=True, raw_draft="标题text  ")
    _fmt(ctx)
    drafted = [c[1] for c in calls if isinstance(c, tuple) and c[0] == "set_raw_draft"][-1]
    assert has_header(drafted)
    assert "标题 text" in drafted

    # 原文模式：已有头文件、本次正文改动 → 更新时间刷新
    existing = f"---\n创建时间: {CREATED}\n更新时间: 2000-01-01 00:00:00\n---\n标题text  \n"
    ctx2, calls2 = _make_ctx(Document(lines=[]), settings={}, raw_mode=True, raw_draft=existing)
    _fmt(ctx2)
    drafted2 = [c[1] for c in calls2 if isinstance(c, tuple) and c[0] == "set_raw_draft"][-1]
    assert "更新时间: 2000-01-01 00:00:00" not in drafted2
    assert f"创建时间: {CREATED}" in drafted2


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
