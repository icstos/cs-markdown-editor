"""Wiki 语法（双链 / 嵌入 / 标签）渲染与补全纯逻辑测试。"""

from __future__ import annotations

import types

import pytest

from cs_text_editor.knowledge.completion import (
    CompletionContext,
    CompletionItem,
    build_inserted_text,
    detect_completion,
    filter_choices,
)
from cs_text_editor.parser import parse_markdown
from cs_text_editor.utils.line_index import LineIndex
from cs_text_editor.utils.wiki_syntax import iter_wiki_pieces
from cs_text_editor.views._spans import build_raw_to_flat_map
from cs_text_editor.views.editor._completion import (
    CompletionState,
    build_completion,
    completion_popup_props,
    completion_trigger,
    live_cursor_offset,
    popup_height,
)
from cs_text_editor.views.key_bindings import KeyDispatcher
from cs_text_editor.views.pixel_layout import _line_raw_offsets_x
from cs_text_editor.views.segment_view import raw_to_visible_spans


class TestWikiPieces:
    @pytest.mark.parametrize(
        "raw",
        [
            "普通文本",
            "前 [[目标|别名]] 后",
            "![[嵌入#标题]]",
            "[[笔记#^block-1]] 文本",
            "[[笔记^block-2]]",
            "#标签 #父标签/子标签",
            "#2026 #- #a//b 无效",
            "未闭合 [[链接",
            "[[目标#标题|别名]] 和 #标签",
            "表情符号 😀 [[目标]] #标签",
        ],
    )
    def test_pieces_conserve_length(self, raw: str) -> None:
        pieces = iter_wiki_pieces(raw)
        assert "".join(piece.text for piece in pieces) == raw

    def test_link_alias_hides_target_in_browse(self) -> None:
        pieces = iter_wiki_pieces("[[目标|别名]]")
        assert [(p.kind, p.text, p.hidden) for p in pieces] == [
            ("marker", "[[", True),
            ("link", "目标", True),
            ("marker", "|", True),
            ("alias", "别名", False),
            ("marker", "]]", True),
        ]

    def test_embed_and_heading_kinds(self) -> None:
        pieces = iter_wiki_pieces("![[笔记#标题]]")
        assert [(p.kind, p.text, p.hidden) for p in pieces] == [
            ("marker", "![[", True),
            ("embed", "笔记", False),
            ("sep", "#", False),
            ("heading", "标题", False),
            ("marker", "]]", True),
        ]
        assert all(p.tooltip for p in pieces if p.kind in ("embed", "heading"))

    def test_tags_kind_and_invalid_tags_left_plain(self) -> None:
        pieces = iter_wiki_pieces("#标签 #2026")
        assert [(p.kind, p.text) for p in pieces] == [
            ("tag_hash", "#"),
            ("tag_name", "标签"),
            ("plain", " #2026"),
        ]


class TestWikiRendering:
    def _line(self, text: str):  # type: ignore[no-untyped-def]
        return parse_markdown(text + "\n").lines[0]

    def test_browse_mode_folds_markers_and_alias(self) -> None:
        line = self._line("看 [[目标笔记|别名]] 与 ![[嵌入]] 和 #标签")
        spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
        assert "".join(s.text for s in spans) == "看 别名 与 嵌入 和 #标签"

    def test_browse_mode_keeps_heading_separator(self) -> None:
        line = self._line("[[其他#标题]]")
        spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
        assert "".join(s.text for s in spans) == "其他#标题"
        colors = [s.style.color for s in spans]
        # 目标 / 标题链接色，分隔符弱化
        assert len(set(colors)) >= 2

    def test_active_mode_shows_full_raw_source(self) -> None:
        line = self._line("看 [[目标|别名]] 与 ![[嵌入]] 和 #标签")
        spans = raw_to_visible_spans(line, 16, cursor_raw_offset=5)
        assert "".join(s.text for s in spans) == line.raw

    def test_raw_to_flat_map_aligns_in_both_modes(self) -> None:
        line = self._line("看 [[目标|别名]] 与 [[其他#标题]] ![[嵌入]] #标签")
        browse = build_raw_to_flat_map(line, cursor_off=None)
        active = build_raw_to_flat_map(line, cursor_off=5)
        assert len(browse) == len(line.raw) + 1
        assert len(active) == len(line.raw) + 1
        assert all(browse[i] <= browse[i + 1] for i in range(len(browse) - 1))
        # 浏览态隐藏的标记零宽：第一个 [[ 的两个字符映射到同一 flat 位置
        assert browse[2] == browse[4]

    def test_pixel_offsets_length_preserved(self) -> None:
        line = self._line("[[目标|别名]] #标签")
        for cursor in (None, 0, 5):
            offsets = _line_raw_offsets_x(line, 16, cursor_raw_offset=cursor)
            assert len(offsets) == len(line.raw) + 1
            assert all(offsets[i] <= offsets[i + 1] + 1e-6 for i in range(len(offsets) - 1))


class TestCompletionDetection:
    def test_note_context(self) -> None:
        ctx = detect_completion("前文 [[首", 6)
        assert ctx == CompletionContext(kind="note", prefix="首", start=3, end=6)

    def test_embed_context(self) -> None:
        ctx = detect_completion("![[嵌", 4)
        assert ctx is not None and ctx.embed is True and ctx.prefix == "嵌"

    def test_heading_context(self) -> None:
        ctx = detect_completion("[[笔记#标", 6)
        assert ctx == CompletionContext(
            kind="heading", prefix="标", start=0, end=6, note_name="笔记"
        )

    def test_block_reference_does_not_complete_heading(self) -> None:
        assert detect_completion("[[笔记#^bl", 7) is None

    def test_tag_context(self) -> None:
        ctx = detect_completion("正文 #父/", 7)
        assert ctx is not None and ctx.kind == "tag" and ctx.prefix == "父/" and ctx.start == 3

    def test_inline_code_suppresses_completion(self) -> None:
        assert detect_completion("`[[笔记", 5) is None

    def test_closed_link_does_not_trigger(self) -> None:
        assert detect_completion("[[笔记]]", 6) is None

    def test_cursor_inside_existing_link_consumes_closing_brackets(self) -> None:
        raw = "[[笔]]"
        ctx = detect_completion(raw, 3)
        assert ctx is not None and (ctx.start, ctx.end) == (0, 5)

    def test_bare_hash_or_heading_does_not_trigger_tag(self) -> None:
        assert detect_completion("标题 #", 4) is None
        assert detect_completion("# 一级标题", 6) is None
        assert detect_completion("https://x/#abc", 16) is None


class TestCompletionChoices:
    def test_filter_ranking_and_limit(self) -> None:
        choices = [
            ("首页", "index", "index.md"),
            ("目标笔记", "目标笔记", "notes/目标笔记.md"),
            ("索引设计", "索引设计", "notes/索引设计.md"),
            ("其他", "其他", "notes/misc.md"),
        ]
        items = filter_choices(choices, "index", kind="note")
        assert [item.label for item in items] == ["首页"]
        items = filter_choices(choices, "目标", kind="note", limit=1)
        assert len(items) == 1 and items[0].insert == "目标笔记"
        items = filter_choices(choices, "笔记", kind="note")
        assert [item.label for item in items] == ["目标笔记"]
        assert filter_choices(choices, "不存在", kind="note") == []

    def test_build_inserted_text(self) -> None:
        item = CompletionItem(label="目标", insert="目标", detail="", kind="note")
        assert build_inserted_text(CompletionContext("note", "目", 0, 2), item) == "[[目标]]"
        assert (
            build_inserted_text(CompletionContext("note", "目", 0, 3, embed=True), item)
            == "![[目标]]"
        )
        heading = CompletionItem(label="标题", insert="标题", kind="heading")
        assert (
            build_inserted_text(CompletionContext("heading", "标", 0, 5, note_name="笔记"), heading)
            == "[[笔记#标题]]"
        )
        tag = CompletionItem(label="#标签", insert="标签", kind="tag")
        assert build_inserted_text(CompletionContext("tag", "标", 0, 2), tag) == "#标签"

    def test_popup_height(self) -> None:
        assert popup_height(0) < popup_height(3) < popup_height(8)


class TestCompletionApply:
    def _fake_ctx(self, raw: str, cursor: int, context: CompletionContext, items: tuple):  # type: ignore[no-untyped-def]
        document = parse_markdown(raw + "\n")
        line = document.lines[0]
        line_index = LineIndex()
        line_index.reset(document.lines)
        recorded: dict[str, object] = {
            "history": [],
            "dirty": 0,
            "cursor": None,
            "completion": None,
        }
        state = CompletionState(context=context, items=items, index=0, line_uid=line.uid, line=line)

        ctx = types.SimpleNamespace(
            document=document,
            line_index=line_index,
            completion=state,
            completion_ref=types.SimpleNamespace(current=state),
            completion_dismissed_ref=types.SimpleNamespace(current=None),
            completion_sync_ref=types.SimpleNamespace(current=0.0),
            completion_tick=0,
            set_completion_tick=lambda _value: None,
            raw_mode=False,
            outward_sel=None,
            cursor_li=0,
            undo_push_pending=types.SimpleNamespace(current=False),
            push_line_edit=lambda li, old: recorded["history"].append((li, old)),
            mark_dirty=lambda: recorded.__setitem__("dirty", recorded["dirty"] + 1),
            set_cursor=lambda li, off: recorded.__setitem__("cursor", (li, off)),
            set_completion=lambda value: (
                recorded.__setitem__("completion", value),
                setattr(ctx, "completion", value),
            ),
        )
        return ctx, recorded

    def _dispatch(self, callback, *args):  # type: ignore[no-untyped-def]
        return callback(*args)

    def test_accept_note_inserts_link_and_moves_cursor(self) -> None:
        raw = "前文 [[目标"
        ctx, recorded = self._fake_ctx(
            raw,
            8,
            CompletionContext(kind="note", prefix="目标", start=3, end=8),
            (CompletionItem(label="目标笔记", insert="目标笔记", detail="", kind="note"),),
        )
        callbacks = build_completion(ctx)
        callbacks["completion_accept"]()
        assert ctx.document.lines[0].raw == "前文 [[目标笔记]]"
        assert recorded["history"] == [(0, raw)]
        assert recorded["dirty"] == 1
        assert recorded["completion"] is None
        assert recorded["cursor"] == (0, len("前文 [[目标笔记]]"))

    def test_accept_heading_keeps_note_name(self) -> None:
        raw = "![[笔记#标"
        ctx, recorded = self._fake_ctx(
            raw,
            7,
            CompletionContext(
                kind="heading", prefix="标", start=0, end=7, embed=True, note_name="笔记"
            ),
            (CompletionItem(label="标题一", insert="标题一", detail="H1", kind="heading"),),
        )
        callbacks = build_completion(ctx)
        callbacks["completion_accept"]()
        assert ctx.document.lines[0].raw == "![[笔记#标题一]]"
        assert recorded["cursor"] == (0, len("![[笔记#标题一]]"))

    def test_accept_tag_adds_trailing_space(self) -> None:
        raw = "正文 #标"
        ctx, recorded = self._fake_ctx(
            raw,
            5,
            CompletionContext(kind="tag", prefix="标", start=3, end=5),
            (CompletionItem(label="#标签", insert="标签", detail="", kind="tag"),),
        )
        callbacks = build_completion(ctx)
        callbacks["completion_accept"]()
        assert ctx.document.lines[0].raw == "正文 #标签 "
        assert recorded["cursor"] == (0, len("正文 #标签 "))

    def test_move_and_pick_and_cancel(self) -> None:
        items = (
            CompletionItem(label="A", insert="A", kind="note"),
            CompletionItem(label="B", insert="B", kind="note"),
        )
        ctx, _recorded = self._fake_ctx(
            "[[", 2, CompletionContext(kind="note", prefix="", start=0, end=2), items
        )
        callbacks = build_completion(ctx)
        callbacks["completion_move"](1)
        assert ctx.completion.index == 1
        callbacks["completion_cancel"]()
        assert ctx.completion is None
        # 重新设置状态后 pick 第二项
        ctx.completion = CompletionState(
            context=CompletionContext(kind="note", prefix="", start=0, end=2),
            items=items,
            index=0,
            line_uid=ctx.document.lines[0].uid,
            line=ctx.document.lines[0],
        )
        callbacks["completion_pick"](1)
        assert ctx.document.lines[0].raw == "[[B]]"


class TestLiveCursorOffset:
    """回归：IME / 连续键入期间 cursor_off state 滞后，补全必须读 cursor_ref 实时偏移。"""

    def _ctx(self, raw: str, *, state_off: int, live_base: int | None):  # type: ignore[no-untyped-def]
        document = parse_markdown(raw + "\n")
        line = document.lines[0]
        cursor_ref = types.SimpleNamespace(
            current=(
                types.SimpleNamespace(base=live_base, extent=live_base)
                if live_base is not None
                else None
            )
        )
        ctx = types.SimpleNamespace(
            document=document,
            cursor_li=0,
            cursor_off=state_off,
            cursor_ref=cursor_ref,
            raw_mode=False,
            outward_sel=None,
            body_font_size=16,
            content_width=800,
            line_height=1.6,
            paragraph_spacing=0.0,
            estimate_line_offset=lambda _li: 0.0,
            scroll_offset_ref=types.SimpleNamespace(current=0.0),
            content_padding_top=24,
            content_padding=36,
            viewport_w=900,
            viewport_w_ref=types.SimpleNamespace(current=900.0),
            viewport_h_ref=types.SimpleNamespace(current=600.0),
        )
        return ctx, line

    def test_live_cursor_offset_prefers_cursor_ref(self) -> None:
        ctx, _line = self._ctx("前文 [[张", state_off=2, live_base=6)
        assert live_cursor_offset(ctx) == 6
        ctx, _line = self._ctx("前文 [[张", state_off=2, live_base=None)
        assert live_cursor_offset(ctx) == 2
        ctx, _line = self._ctx("短", state_off=99, live_base=None)
        assert live_cursor_offset(ctx) == 1  # 钳制到行长度

    def test_popup_and_detection_follow_live_cursor_while_state_is_stale(self) -> None:
        raw = "前文 [[张"
        ctx, line = self._ctx(raw, state_off=2, live_base=len(raw))
        live_off = live_cursor_offset(ctx)
        context = detect_completion(line.raw, live_off)
        assert context is not None
        assert context.kind == "note" and context.prefix == "张"
        assert (context.start, context.end) == (3, len(raw))
        state = CompletionState(
            context=context,
            items=(CompletionItem(label="张三", insert="张三", detail="张三.md", kind="note"),),
            index=0,
            line_uid=line.uid,
            line=line,
        )
        ctx.completion = state
        live_props = completion_popup_props(ctx)
        assert live_props is not None
        assert live_props.items[0].label == "张三"
        assert live_props.left > 36  # 光标列在行内（含页面左留白）

        # 光标 ref 缺失时回退到滞后 state（偏移 2 已在触发区间 3..6 之外）：
        # 「光标不在语法内 → 弹层消失」，此时不该显示（旧实现会画在旧位置上）
        ctx.cursor_ref = types.SimpleNamespace(current=None)
        assert completion_popup_props(ctx) is None

    def test_popup_hidden_when_state_belongs_to_another_line(self) -> None:
        ctx, line = self._ctx("[[张", state_off=3, live_base=3)
        context = detect_completion(line.raw, 3)
        assert context is not None
        ctx.completion = CompletionState(
            context=context,
            items=(CompletionItem(label="张三", insert="张三", kind="note"),),
            line_uid=line.uid + 999,
            line=line,
        )
        assert completion_popup_props(ctx) is None


class TestCompletionKeyDispatch:
    def _dispatcher(self) -> KeyDispatcher:
        return object.__new__(KeyDispatcher)

    def _actions(self) -> types.SimpleNamespace:
        calls: list[tuple[str, object]] = []
        return types.SimpleNamespace(
            completion_active=True,
            completion_move=lambda delta: calls.append(("move", delta)),
            completion_accept=lambda: calls.append(("accept", None)),
            completion_cancel=lambda: calls.append(("cancel", None)),
            calls=calls,
        )

    def _event(self, **kwargs):  # type: ignore[no-untyped-def]
        base = {"ctrl": False, "alt": False, "meta": False, "shift": False}
        base.update(kwargs)
        return types.SimpleNamespace(**base)

    def test_tab_accepts_and_arrows_move(self) -> None:
        dispatcher = self._dispatcher()
        actions = self._actions()
        assert dispatcher._handle_completion_keys(actions, self._event(), "tab") is True
        assert dispatcher._handle_completion_keys(actions, self._event(), "arrowdown") is True
        assert dispatcher._handle_completion_keys(actions, self._event(), "arrowup") is True
        assert dispatcher._handle_completion_keys(actions, self._event(), "escape") is True
        assert actions.calls == [("accept", None), ("move", 1), ("move", -1), ("cancel", None)]

    def test_plain_enter_and_modified_tab_not_consumed(self) -> None:
        dispatcher = self._dispatcher()
        actions = self._actions()
        assert dispatcher._handle_completion_keys(actions, self._event(), "enter") is False
        assert dispatcher._handle_completion_keys(actions, self._event(shift=True), "tab") is False
        assert dispatcher._handle_completion_keys(actions, self._event(ctrl=True), "tab") is False
        assert actions.calls == []

    def test_inactive_returns_false(self) -> None:
        dispatcher = self._dispatcher()
        actions = self._actions()
        actions.completion_active = False
        assert dispatcher._handle_completion_keys(actions, self._event(), "tab") is False


class TestCompletionGate:
    """弹层可见性闸门（completion_trigger）：选区 / 光标离开语法 → 不显示也不接管键盘。"""

    def _ctx(self, raw: str, cursor: int, *, start: int, end: int):  # type: ignore[no-untyped-def]
        document = parse_markdown(raw + "\n")
        line = document.lines[0]
        state = CompletionState(
            context=CompletionContext(kind="note", prefix=raw[start:end], start=start, end=end),
            items=(CompletionItem(label="张三", insert="张三", kind="note"),),
            line_uid=line.uid,
            line=line,
        )
        ctx = types.SimpleNamespace(
            document=document,
            cursor_li=0,
            cursor_off=cursor,
            cursor_ref=types.SimpleNamespace(current=types.SimpleNamespace(base=cursor)),
            completion=state,
            completion_ref=types.SimpleNamespace(current=state),
            completion_dismissed_ref=types.SimpleNamespace(current=None),
            completion_tick=0,
            completion_visible_ref=types.SimpleNamespace(current=True),
            set_completion_tick=lambda _value: None,
            raw_mode=False,
            outward_sel=None,
            body_font_size=16,
            content_width=800,
            line_height=1.6,
            paragraph_spacing=0.0,
            estimate_line_offset=lambda _li: 0.0,
            scroll_offset_ref=types.SimpleNamespace(current=0.0),
            content_padding_top=24,
            content_padding=36,
            viewport_w=900,
            viewport_w_ref=types.SimpleNamespace(current=900.0),
            viewport_h_ref=types.SimpleNamespace(current=600.0),
        )
        return ctx

    def test_cursor_inside_trigger_range_shows_popup(self) -> None:
        ctx = self._ctx("前文 [[张", 6, start=3, end=6)
        assert completion_trigger(ctx) is ctx.completion
        assert completion_popup_props(ctx) is not None

    def test_cursor_left_the_syntax_hides_popup(self) -> None:
        ctx = self._ctx("前文 [[张", 2, start=3, end=6)  # 光标移到 [[ 之前
        assert completion_trigger(ctx) is None
        assert completion_popup_props(ctx) is None

    def test_cursor_just_past_context_end_stays_active(self) -> None:
        """键入新字符的那一帧：state 的 context 还是上一帧的（end=旧光标）。

        只看下界 → 仍算「在补全中」，``completion_active`` 保持 True：这期间按
        Esc / Tab 仍由补全接管（否则 Esc 关不掉弹层、Tab 变成缩进）。
        """
        ctx = self._ctx("前文 [[张", 6, start=3, end=5)  # 光标 6 > 旧 end 5
        assert completion_trigger(ctx) is ctx.completion

    def test_outward_selection_hides_popup(self) -> None:
        ctx = self._ctx("前文 [[张", 6, start=3, end=6)
        ctx.outward_sel = (0, 0, 0, 2)  # 用户拖选了一段文本
        assert completion_trigger(ctx) is None
        assert completion_popup_props(ctx) is None

    def test_refresh_position_ticks_only_when_popup_visible(self) -> None:
        ctx = self._ctx("前文 [[张", 6, start=3, end=6)
        ticks: list[int] = []
        ctx.set_completion_tick = lambda value: ticks.append(value)
        callbacks = build_completion(ctx)
        callbacks["refresh_completion_position"]()
        assert ticks == [1]  # 弹层可见：滚动触发一次重算

        ctx.completion_visible_ref.current = False
        callbacks["refresh_completion_position"]()
        assert ticks == [1]  # 弹层不可见：零开销返回

    def test_pick_falls_back_to_snapshot_after_blur_cleared_state(self) -> None:
        """失焦先把 completion 清成 None，候选项按下事件仍按快照插入。"""
        ctx = self._ctx("前文 [[张", 6, start=3, end=6)
        ctx.line_index = LineIndex()
        ctx.line_index.reset(ctx.document.lines)
        ctx.undo_push_pending = types.SimpleNamespace(current=False)
        ctx.push_line_edit = lambda _li, _old: None
        ctx.mark_dirty = lambda: None
        ctx.set_cursor = lambda _li, _off: None
        ctx.set_completion = lambda value: setattr(ctx, "completion", value)
        callbacks = build_completion(ctx)
        ctx.completion = None  # 失焦已取消补全
        callbacks["completion_pick"](0)
        assert ctx.document.lines[0].raw == "前文 [[张三]]"
        assert ctx.completion_ref.current is None  # 已消费，重复事件不会二次插入
