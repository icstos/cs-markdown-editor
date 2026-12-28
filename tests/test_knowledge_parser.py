"""知识库语法解析器测试：链接 / 嵌入 / 标签语法覆盖与代码块、行内代码、注释排除。"""

from __future__ import annotations

from cs_text_editor.knowledge.parser import ParsedNote, decode_text, parse_note


def _targets(result: ParsedNote) -> list[str]:
    return [link.target for link in result.links]


class TestWikiLinks:
    def test_basic_link_forms(self) -> None:
        text = (
            "一行内：[[笔记名]]、[[目标|显示别名]]、[[标题目标#一级标题]]、"
            "[[区块目标#^blk-1]]、[[简写区块^blk-2]]"
        )
        result = parse_note(text)
        assert [(link.target, link.heading, link.block, link.alias) for link in result.links] == [
            ("笔记名", None, None, None),
            ("目标", None, None, "显示别名"),
            ("标题目标", "一级标题", None, None),
            ("区块目标", None, "blk-1", None),
            ("简写区块", None, "blk-2", None),
        ]

    def test_alias_follows_obsidian_convention(self) -> None:
        # Obsidian：竖线左侧是链接目标，右侧是显示别名
        result = parse_note("[[首页|回到第一页]]")
        assert result.links[0].target == "首页"
        assert result.links[0].alias == "回到第一页"

    def test_alias_with_heading(self) -> None:
        result = parse_note("[[目标#章节|别名]]")
        assert result.links[0].target == "目标"
        assert result.links[0].heading == "章节"
        assert result.links[0].alias == "别名"

    def test_nested_heading_path_kept(self) -> None:
        result = parse_note("[[笔记#一级标题#二级标题]]")
        assert result.links[0].heading == "一级标题#二级标题"

    def test_line_numbers_are_one_based(self) -> None:
        text = "第一行\n\n[[第二行后的链接]]\n第三行 [[链接B]]\n"
        result = parse_note(text)
        assert [(link.target, link.line) for link in result.links] == [
            ("第二行后的链接", 3),
            ("链接B", 4),
        ]

    def test_unclosed_or_multiline_link_ignored(self) -> None:
        result = parse_note("[[没有闭合\n[[跨行\n目标]]")
        assert result.links == ()

    def test_empty_target_ignored(self) -> None:
        assert parse_note("[[]] [[   ]] [[|别名]]").links == ()

    def test_same_note_heading_link_has_no_target(self) -> None:
        # [[#标题]] 只指向本文标题，不产生指向其他笔记的链接
        assert parse_note("[[#标题]]").links == ()

    def test_wiki_heading_not_parsed_as_tag(self) -> None:
        result = parse_note("[[笔记#一级标题]]")
        assert result.tags == ()


class TestWikiEmbeds:
    def test_embed_forms(self) -> None:
        text = "![[嵌入A]]\n![[嵌入B#章节]]\n![[嵌入C#^blk]]"
        result = parse_note(text)
        assert result.links == ()
        assert [(e.target, e.heading, e.block, e.line) for e in result.embeds] == [
            ("嵌入A", None, None, 1),
            ("嵌入B", "章节", None, 2),
            ("嵌入C", None, "blk", 3),
        ]

    def test_escaped_bang_turns_embed_into_plain_link(self) -> None:
        result = parse_note(r"\![[不是嵌入]]")
        assert result.embeds == ()
        assert _targets(result) == ["不是嵌入"]

    def test_escaped_bracket_prevents_link(self) -> None:
        result = parse_note(r"\[[不是链接]]")
        assert result.links == ()
        assert result.embeds == ()

    def test_escaped_backslash_then_link_is_parsed(self) -> None:
        result = parse_note(r"\\[[是链接]]")
        assert _targets(result) == ["是链接"]


class TestTags:
    def test_flat_and_hierarchical_tags(self) -> None:
        result = parse_note("正文 #标签 和 #父标签/子标签，还有 #a/b/c。")
        assert [(t.name, t.line) for t in result.tags] == [
            ("标签", 1),
            ("父标签/子标签", 1),
            ("a/b/c", 1),
        ]

    def test_tag_at_line_start_and_after_punctuation(self) -> None:
        result = parse_note("#开头标签\n（#括号内标签）#结尾标签\n")
        assert [t.name for t in result.tags] == ["开头标签", "括号内标签", "结尾标签"]

    def test_invalid_tags_rejected(self) -> None:
        text = "#2026 #2025/01 ##标题 C# #- #a//b #/"
        assert parse_note(text).tags == ()

    def test_trailing_punctuation_terminates_tag(self) -> None:
        result = parse_note("#标签。 #第二个，结束")
        assert [t.name for t in result.tags] == ["标签", "第二个"]

    def test_heading_is_not_tag(self) -> None:
        assert parse_note("# 一级标题\n## 二级标题").tags == ()

    def test_tag_after_word_char_rejected(self) -> None:
        assert parse_note("abc#notatag 123#notatag").tags == ()

    def test_url_fragment_not_tag(self) -> None:
        assert parse_note("https://example.com/page/#section").tags == ()

    def test_markdown_link_destination_not_tag(self) -> None:
        text = "[跳到标题](#标题)\n[跳到小节](./a.md#小节)\n[普通链接](https://x.com/a)"
        assert parse_note(text).tags == ()

    def test_html_tag_attribute_not_tag(self) -> None:
        assert parse_note('<div id="#anchor" data-x="#y">正文</div>').tags == ()

    def test_tag_inside_wiki_link_not_tag(self) -> None:
        result = parse_note("[[笔记#标题]]")
        assert result.tags == ()

    def test_duplicate_tags_all_returned(self) -> None:
        result = parse_note("#标签\n\n#标签")
        assert [(t.name, t.line) for t in result.tags] == [("标签", 1), ("标签", 3)]


class TestExclusions:
    def test_fenced_code_block_excluded(self) -> None:
        text = "前\n```python\n[[代码链接]] #代码标签\n```\n后 [[正常链接]] #正常标签"
        result = parse_note(text)
        assert _targets(result) == ["正常链接"]
        assert [t.name for t in result.tags] == ["正常标签"]

    def test_tilde_fence_excluded(self) -> None:
        text = "~~~\n[[波浪链接]] #波浪标签\n~~~\n![[波浪嵌入]]"
        result = parse_note(text)
        assert result.links == ()
        assert result.tags == ()
        assert [e.target for e in result.embeds] == ["波浪嵌入"]

    def test_long_fence_can_contain_shorter_fence(self) -> None:
        text = "````\n```\n[[仍在代码块内]] #标签\n```\n````\n[[外部链接]]"
        result = parse_note(text)
        assert _targets(result) == ["外部链接"]
        assert result.tags == ()

    def test_unclosed_fence_masks_to_end(self) -> None:
        text = "```\n[[代码块一]]\n[[代码块二]] #标签"
        result = parse_note(text)
        assert result.links == ()
        assert result.tags == ()

    def test_inline_code_excluded(self) -> None:
        text = "`[[行内链接]] #行内标签` 和 ``[[双反引号]] #标签2`` 以及 [[真实链接]]"
        result = parse_note(text)
        assert _targets(result) == ["真实链接"]
        assert result.tags == ()

    def test_inline_code_may_span_lines_inside_paragraph(self) -> None:
        text = "开始 `行内跨行\n[[跨行链接]]` 结束\n[[段落后链接]]"
        result = parse_note(text)
        assert _targets(result) == ["段落后链接"]

    def test_unmatched_backtick_is_literal(self) -> None:
        result = parse_note("一个 ` 未闭合的反引号\n[[后面的链接]] #标签")
        assert _targets(result) == ["后面的链接"]
        assert [t.name for t in result.tags] == ["标签"]

    def test_html_comment_excluded_multiline(self) -> None:
        text = "前 <!-- [[注释链接]]\n#注释标签\n-->\n后 [[正常链接]]"
        result = parse_note(text)
        assert _targets(result) == ["正常链接"]
        assert result.tags == ()

    def test_obsidian_comment_excluded_multiline(self) -> None:
        text = "前 %% [[注释链接]]\n#注释标签 %% 后\n[[正常链接]] #正常标签"
        result = parse_note(text)
        assert _targets(result) == ["正常链接"]
        assert [t.name for t in result.tags] == ["正常标签"]

    def test_unclosed_comment_masks_to_end(self) -> None:
        assert parse_note("<!-- 未闭合\n[[链接]] #标签").links == ()
        assert parse_note("%% 未闭合\n[[链接]] #标签").links == ()

    def test_frontmatter_excluded(self) -> None:
        text = '---\ntags: [x]\nlink: "[[配置里的链接]]"\n#配置里的标签\n---\n# 标题\n[[正文链接]] #正文标签'
        result = parse_note(text)
        assert _targets(result) == ["正文链接"]
        assert [t.name for t in result.tags] == ["正文标签"]
        assert result.title == "标题"

    def test_escaped_tag_not_parsed(self) -> None:
        assert parse_note(r"\#标签").tags == ()

    def test_indented_code_block_excluded(self) -> None:
        text = "段落\n\n    [[缩进代码链接]] #缩进代码标签\n\n[[外部链接]]"
        result = parse_note(text)
        assert _targets(result) == ["外部链接"]
        assert result.tags == ()

    def test_list_continuation_is_not_indented_code(self) -> None:
        text = "- 列表项\n\n    列表续行 #列表内标签\n\n[[外部链接]]"
        result = parse_note(text)
        assert [t.name for t in result.tags] == ["列表内标签"]
        assert _targets(result) == ["外部链接"]

    def test_paragraph_then_indented_line_is_not_code(self) -> None:
        # CommonMark：缩进代码块不能打断段落（中间无空行）
        result = parse_note("普通段落\n    [[仍是普通文本]] #仍是标签")
        assert _targets(result) == ["仍是普通文本"]
        assert [t.name for t in result.tags] == ["仍是标签"]


class TestTitleAndMisc:
    def test_first_h1_becomes_title(self) -> None:
        result = parse_note("## 二级\n# 一级标题 ##\n# 第二个一级")
        assert result.title == "一级标题"

    def test_h1_in_code_block_ignored(self) -> None:
        result = parse_note("```\n# 代码里的标题\n```\n# 真实标题")
        assert result.title == "真实标题"

    def test_no_h1_title_is_none(self) -> None:
        assert parse_note("正文内容\n## 二级标题").title is None

    def test_crlf_line_numbers(self) -> None:
        result = parse_note("第一行\r\n[[第二行]]\r\n#第三行标签")
        assert [(link.target, link.line) for link in result.links] == [("第二行", 2)]
        assert [(t.name, t.line) for t in result.tags] == [("第三行标签", 3)]

    def test_empty_text(self) -> None:
        result = parse_note("")
        assert result == ParsedNote()

    def test_bom_stripped(self) -> None:
        result = parse_note("\ufeff# 标题\n[[链接]]")
        assert result.title == "标题"
        assert _targets(result) == ["链接"]

    def test_decode_text_utf8_bom_and_gbk(self) -> None:
        assert decode_text("\ufeff中文".encode()) == "中文"
        assert decode_text("中文".encode("gb18030")) == "中文"
        assert decode_text(b"\xff\xfe\x00") != ""
