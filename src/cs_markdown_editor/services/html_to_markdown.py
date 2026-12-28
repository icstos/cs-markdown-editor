"""HTML 转 Markdown 转换器。

基于标准库 html.parser.HTMLParser，将剪贴板 HTML Format 内容转为 Markdown。

支持转换的 HTML 标签：
- 行内格式：<b>/<strong> → **, <i>/<em> → *, <del>/<s> → ~~, <code> → `
- 链接：<a href="url">text</a> → [text](url)
- 图片：<img src="url" alt="alt"> → ![alt](url)；
  带 width / height 属性时保留为 HTML <img src alt width height>
- 标题：<h1>~<h6> → #~######
- 段落/换行：<p>, <br>, <div>（空块 / <br> 产出空行，块之间只换行不加空行）
- 列表：<ul>/<ol>/<li>（支持嵌套）
- 引用：<blockquote> → >
- 代码块：<pre> → ```
- 分割线：<hr> → ---
- 表格：<table>/<tr>/<td>/<th>

空行口径（外部内容粘贴的关键）：
- 块内空段落（`<p><br></p>` / `<p>&nbsp;</p>` / 空 `<p></p>` / 空 `<div></div>`，
  包括 Word 的 `<p><o:p>&nbsp;</o:p></p>`）各产出一个空行，连续空块逐个保留；
- 块内的 `<br>` 是真实换行，段尾的 `<br>`（`<p>a<br></p>`）也留下一空行；
- 相邻块之间只保一个换行，不凭空插空行（源里没有空行就不多出空段落）。

依赖项：html.parser（标准库）。
"""

import re
from html.parser import HTMLParser

from cs_markdown_editor.html_image import format_html_image

# 行内格式标签 → Markdown 包裹符
_INLINE_FORMAT = {
    "b": "**",
    "strong": "**",
    "i": "*",
    "em": "*",
    "del": "~~",
    "s": "~~",
    "strike": "~~",
    "code": "`",
    "mark": "==",
    "u": "",
    "span": "",
    "sub": "",
    "sup": "",
}

# 需要忽略的标签（脚本/样式/头部）
_IGNORE_TAGS = frozenset({
    "script", "style", "head", "meta", "link", "title", "noscript",
})

# 块级容器标签：各自占一段（可能多行），结束时需要收尾换行
_BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "header", "footer",
    "h1", "h2", "h3", "h4", "h5", "h6",
})

# 零宽字符：占位用、不可见，不应当作块内容
_ZERO_WIDTH_RE = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")


class _BlockFrame:
    """块级容器帧：记录该块自己产出的行内容，决定块结束时怎么收尾。"""

    __slots__ = ("block", "br", "line_open", "tag", "visible")

    def __init__(self, tag: str):
        self.tag = tag
        self.visible = False    # 块内直接写过可见行内内容（文字 / 图片）
        self.br = 0             # 块内直接出现的 <br> 次数
        self.block = False      # 块内嵌了子块（p / div / pre / 表格 …）
        self.line_open = False  # 该块最后一行还没被终止（需自己补换行）


class HTMLToMarkdown(HTMLParser):
    """HTML 转 Markdown 转换器。

    用法：converter = HTMLToMarkdown(); converter.feed(html_str); md = converter.result()
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []        # 输出缓冲
        self._fmt_stack: list[str] = []   # 行内格式栈（包裹符）
        self._link_stack: list[str] = []  # 链接栈（href）
        self._list_stack: list[dict] = [] # 列表栈 [{type: "ul"|"ol", counter: int}]
        self._in_pre = 0                  # <pre> 嵌套深度（保留原始空白）
        self._in_code = 0                 # <code> 嵌套深度
        self._in_ignore = 0               # 忽略标签嵌套深度
        self._block_pending = False       # 块级元素结束待输出换行
        self._in_table = False
        self._table_rows: list[list[str]] = []
        self._current_row: list[str] = []
        self._current_cell: list[str] = []
        self._in_cell = False
        self._pre_lang = ""               # <pre> 代码块语言标识
        self._pre_written = False         # <pre> ``` 围栏是否已写入
        self._quote_depth = 0             # <blockquote> 嵌套深度（续行自动补 > 前缀）
        self._prefix_line = False          # 当前行是否只有本转换器写出的块级前缀
        self._frames: list[_BlockFrame] = []  # 块级容器帧栈（决定块结束怎么收尾）

    def result(self) -> str:
        """返回转换后的 Markdown 文本。

        不压缩连续空行：来源 HTML 里的每个空行（VS Code 的 ``<div><br></div>``、
        富文本的 ``<p><br></p>`` / ``<p>&nbsp;</p>`` / 空 ``<div></div>``）都要
        原样保留。
        """
        while self._frames:  # 防御性：未闭合的块补收尾，避免丢换行 / 空行
            self._finish_block_frame()
        text = "".join(self._out)
        if not text.strip():
            return ""
        return text.strip() + "\n"

    # ---- 标签处理 ----

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        tag = tag.lower()
        if tag in _IGNORE_TAGS:
            self._in_ignore += 1
            return
        if self._in_ignore:
            return
        if self._in_cell:
            # 单元格内只收文本（见 handle_data），块标签 / 行内格式不参与输出
            return

        # <pre> 代码块：进入原始模式，延迟写入 ``` 围栏（等 <code class> 取语言）
        if tag == "pre":
            self._flush_block()
            self._break_before_block()
            self._mark_block()
            self._in_pre += 1
            self._pre_lang = ""  # 待 <code> starttag 或 handle_data 时确定
            # 尝试从 <pre> 自身 class 读取语言
            for k, v in attrs:
                if k == "class" and v:
                    m = re.search(r"language-(\S+)", v)
                    if m:
                        self._pre_lang = m.group(1)
                    else:
                        m = re.search(
                            r"(python|javascript|js|java|c|cpp|go|rust|html|css|json|yaml|sql|bash|shell)\b",
                            v,
                        )
                        if m:
                            self._pre_lang = m.group(1)
            return

        # <code> 标签
        if tag == "code":
            if self._in_pre > 0:
                # <pre> 内的 <code>：读取 class 语言标识（覆盖 <pre> 的 class）
                if not self._pre_written:
                    for k, v in attrs:
                        if k == "class" and v:
                            m = re.search(r"language-(\S+)", v)
                            if m:
                                self._pre_lang = m.group(1)
                            else:
                                m = re.search(
                                    r"(python|javascript|js|java|c|cpp|go|rust|html|css|json|yaml|sql|bash|shell)\b",
                                    v,
                                )
                                if m:
                                    self._pre_lang = m.group(1)
                    self._write_pre_start()
            else:
                # 行内 code
                self._ensure_block_prefix()
                self._fmt_stack.append("`")
                self._out.append("`")
                self._prefix_line = False
                self._in_code += 1
            return

        # 行内格式
        if tag in _INLINE_FORMAT:
            wrapper = _INLINE_FORMAT[tag]
            if wrapper:
                self._ensure_block_prefix()
                self._fmt_stack.append(wrapper)
                self._out.append(wrapper)
                self._prefix_line = False
            return

        # 链接：starttag 写 [，endtag 写 ](href)，中间文本由 handle_data 写入
        if tag == "a":
            href = ""
            for k, v in attrs:
                if k == "href" and v:
                    href = v
                    break
            self._link_stack.append(href)
            self._ensure_block_prefix()
            self._out.append("[")
            self._prefix_line = False
            return

        # 图片
        if tag == "img":
            src = alt = ""
            width = height = 0
            for k, v in attrs:
                if k == "src" and v:
                    src = v
                elif k == "alt" and v:
                    alt = v
                elif k == "width" and v and v.strip().isdigit():
                    width = int(v.strip())
                elif k == "height" and v and v.strip().isdigit():
                    height = int(v.strip())
            if src:
                self._ensure_block_prefix()
                if width > 0 or height > 0:
                    self._out.append(
                        format_html_image(src, alt, width or None, height or None)
                    )
                else:
                    self._out.append(f"![{alt}]({src})")
                self._prefix_line = False
                self._mark_inline()
            return

        # 标题
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._close_implied_blocks(tag)
            self._flush_block()
            self._break_before_block()
            self._ensure_block_prefix()
            level = int(tag[1])
            self._out.append("#" * level + " ")
            self._prefix_line = False
            self._frames.append(_BlockFrame(tag))
            return

        # 段落 / div：每个块一帧，结束时按自身内容收尾换行（空块 ⇄ 一个空行）
        if tag in _BLOCK_TAGS:
            self._close_implied_blocks(tag)
            self._flush_block()
            self._break_before_block()
            self._ensure_block_prefix()
            self._frames.append(_BlockFrame(tag))
            return

        # 换行 <br>：Markdown 行内换行（单 \n，块内分行）
        # 清除前面多余空格避免行尾空格干扰
        if tag == "br":
            self._strip_trailing_spaces()
            self._out.append("\n")
            self._prefix_line = False
            self._mark_br()
            return

        # 分割线
        if tag == "hr":
            self._flush_block()
            self._break_before_block()
            self._ensure_block_prefix()
            self._mark_block()
            self._out.append("---\n")
            self._prefix_line = False
            self._block_pending = True
            return

        # 列表
        if tag in ("ul", "ol"):
            self._list_stack.append({"type": tag, "counter": 0})
            self._frames.append(_BlockFrame(tag))  # 列表范围：止住 li 的隐式闭合
            return

        if tag == "li":
            self._close_implied_blocks(tag)
            self._flush_block()
            self._break_before_block()
            self._ensure_quote_prefix()
            if self._list_stack:
                item = self._list_stack[-1]
                indent = "  " * (len(self._list_stack) - 1)
                if item["type"] == "ol":
                    item["counter"] += 1
                    self._out.append(f"{indent}{item['counter']}. ")
                else:
                    self._out.append(f"{indent}- ")
                self._prefix_line = True
            self._frames.append(_BlockFrame(tag))
            return

        # 引用：进入时只累计深度，前缀由 _ensure_quote_prefix 按当前行补齐；
        # 块内的后续段落 / 列表项新起一行时会自动带 > 前缀（Typora / Obsidian 效果）
        if tag == "blockquote":
            self._close_implied_blocks(tag)
            self._flush_block()
            self._break_before_block()
            self._quote_depth += 1
            self._ensure_quote_prefix()
            self._frames.append(_BlockFrame(tag))
            return

        # 表格
        if tag == "table":
            self._flush_block()
            self._in_table = True
            self._table_rows = []
            return

        if tag == "tr":
            self._current_row = []
            return

        if tag in ("td", "th"):
            self._in_cell = True
            self._current_cell = []
            return

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if tag in _IGNORE_TAGS:
            if self._in_ignore:
                self._in_ignore -= 1
            return
        if self._in_ignore:
            return

        # <pre> 代码块结束
        if tag == "pre":
            if self._in_pre > 0:
                self._in_pre -= 1
                # 确保 ``` 开始围栏已写入（空 <pre> 或仅有标签无数据时）
                if not self._pre_written:
                    self._write_pre_start()
                self._ensure_newline()
                self._out.append("```\n")
                self._prefix_line = False
                self._pre_written = False
                self._pre_lang = ""
                self._block_pending = True
                self._clear_line_open()
            return

        # <code> 行内代码结束
        if tag == "code":
            if self._in_pre == 0 and self._fmt_stack and self._fmt_stack[-1] == "`":
                wrapper = self._fmt_stack.pop()
                self._out.append(wrapper)
                if self._in_code > 0:
                    self._in_code -= 1
            return

        # 行内格式结束
        if tag in _INLINE_FORMAT:
            wrapper = _INLINE_FORMAT.get(tag, "")
            if wrapper and self._fmt_stack and self._fmt_stack[-1] == wrapper:
                self._fmt_stack.pop()
                self._out.append(wrapper)
            return

        # 链接结束：写 ](href)（[ 和文本已在 starttag/handle_data 写入）
        if tag == "a":
            if self._link_stack:
                href = self._link_stack.pop()
                if href:
                    self._out.append(f"]({href})")
                else:
                    # 无 href 的 <a>：去除已写的 [，仅保留文本
                    if self._out and self._out[-1] == "[":
                        # 空链接：移除 [
                        self._out.pop()
                    elif self._out:
                        # 有文本但无 href：找最后一个 [ 移除
                        for i in range(len(self._out) - 1, -1, -1):
                            if self._out[i] == "[":
                                del self._out[i]
                                break
            return

        # 标题 / 段落 / div 结束：收尾本块所在行；空块产出一个空行（见 _finish_block_frame）
        if tag in _BLOCK_TAGS:
            if self._in_cell:
                return
            self._finish_until_tag(tag)
            self._block_pending = True
            return

        # 列表项结束：不设 _block_pending（避免项间空行）
        if tag == "li":
            if self._in_cell:
                return
            self._finish_until_tag(tag)
            return

        # 列表结束
        if tag in ("ul", "ol"):
            if self._list_stack:
                self._list_stack.pop()
            self._finish_until_tag(tag)
            self._block_pending = True
            return

        # 引用结束
        if tag == "blockquote":
            if self._in_cell:
                return
            self._finish_until_tag(tag)  # 仍在引用深度内收尾，空行也带 > 前缀
            if self._quote_depth > 0:
                self._quote_depth -= 1
            self._block_pending = True
            return

        # 表格单元格结束
        if tag in ("td", "th"):
            self._in_cell = False
            cell_text = "".join(self._current_cell).strip().replace("\n", " ")
            self._current_row.append(cell_text)
            self._current_cell = []
            return

        if tag == "tr":
            if self._current_row:
                self._table_rows.append(self._current_row)
            self._current_row = []
            return

        if tag == "table":
            self._in_table = False
            self._render_table()
            self._table_rows = []
            self._block_pending = True
            return

    def handle_data(self, data: str):
        if self._in_ignore:
            return

        # <pre> 内保留原始内容（不处理空白），首次写入前补 ``` 围栏
        if self._in_pre:
            if not self._pre_written:
                self._write_pre_start()
            self._out.append(data)
            self._prefix_line = False
            return

        # 表格单元格内收集文本
        if self._in_cell:
            # 单元格内换行合并为空格
            self._current_cell.append(re.sub(r"\s+", " ", data))
            return

        # 普通文本：所有空白（含 \n \r \t）合并为单个空格
        # HTML 文本节点中的换行是源码格式化空白，不是显示换行
        # 真正的换行由 <br> / <p> / <div> 等标签触发
        if data:
            text = _ZERO_WIDTH_RE.sub("", re.sub(r"\s+", " ", data))
            visible = bool(text.strip())
            if visible:
                # 行首（含引用块 / 列表项内换行后）补上下文前缀
                self._ensure_block_prefix()
            if text != " " or not self._out:
                # 跳过纯空格且输出已有内容的情况（避免多余空格）
                # 但保留有意义的空格（如句间空格）
                self._out.append(text)
                if visible:
                    self._prefix_line = False
            if visible:
                self._mark_inline()

    def _flush_block(self):
        """刷新待输出的块级换行：块之间只保证**一个**换行。

        不凭空插入空行：来源里的空行（VS Code ``<div><br></div>``、
        富文本 ``<p><br></p>`` / ``<p>&nbsp;</p>`` / 空 ``<div></div>``）
        由 ``<br>`` 或空块本身产生换行，会原样保留（见 _finish_block_frame）；
        标题 / 段落相邻但源里没有空行时，粘贴后也不会多出空段落。
        """
        if not self._block_pending:
            return
        self._block_pending = False
        if not self._out:
            return
        self._break_before_block()

    # ---- 块帧：收尾换行 / 空行 ----

    def _close_implied_blocks(self, tag: str):
        """HTML 隐式闭合：新块开始时，先结束语义上已被自动关闭的内层块。

        典型：``<li>a<li>b``（新列表项隐式结束上一项）、``<p>a<div>…``
        （新块结束上一段），否则会丢换行 / 多出未闭合的帧。
        """
        # 新列表项隐式结束上一项（含未闭合段）；块级元素不能嵌在段内，先结束上一段
        closable = ("p", "li") if tag == "li" else ("p",)
        while self._frames and self._frames[-1].tag in closable:
            self._finish_block_frame()

    def _mark_inline(self):
        """块内写入了可见行内内容（文字 / 图片）：该块结束时要收尾本行。"""
        if self._frames:
            frame = self._frames[-1]
            frame.visible = True
            frame.line_open = True

    def _mark_br(self):
        """块内写入了 ``<br>``：记一次换行，块结束时据此保留空行。"""
        if self._frames:
            frame = self._frames[-1]
            frame.br += 1
            frame.line_open = True

    def _mark_block(self):
        """块内嵌入了自带换行的块（pre / hr / 表格）：该块不再算空块。"""
        if self._frames:
            self._frames[-1].block = True

    def _finish_until_tag(self, tag: str):
        """收尾到匹配的块帧为止（容忍未闭合的内层块，如 ``<li>a<p>b</li>``）"""
        if not any(frame.tag == tag for frame in self._frames):
            return
        while self._frames:
            top_tag = self._frames[-1].tag
            self._finish_block_frame()
            if top_tag == tag:
                return

    def _clear_line_open(self):
        """当前行已由块边界收尾：各层块不再需要自己补换行。"""
        for frame in self._frames:
            frame.line_open = False

    def _finish_block_frame(self):
        """块结束：收尾该块最后一行；空块产出一个空行（丢失空行的修复点）。

        - 块内直接写过可见文字 → 收尾当前行（末尾的 ``<br>`` 也会留下一空行）；
        - 只写了一个 ``<br>``（``<p><br></p>`` 空段落占位）→ 该 ``<br>`` 已是空行；
        - 完全空块（``<p></p>`` / ``<p>&nbsp;</p>`` / ``<div></div>``）→ 补一个空行；
        - 只嵌了子块（如 ``<div>`` 包 ``<p>``）→ 子块已收尾，本块不再补换行。
        """
        if not self._frames:
            return
        frame = self._frames.pop()
        if self._frames:
            self._frames[-1].block = True  # 父块有子块内容，不算空块
        if frame.visible:
            if frame.line_open:
                self._ensure_block_prefix()
                self._strip_trailing_spaces()
                self._out.append("\n")
        elif frame.br == 1:
            pass  # <p><br></p>：编辑器写空段落的占位写法，<br> 已产出空行
        elif frame.br >= 2:
            self._out.append("\n")
        elif not frame.block:
            self._ensure_block_prefix()
            self._strip_empty_block_spaces()
            self._out.append("\n")
        self._prefix_line = False  # 块已收尾，新行不再处于「只有前缀」状态
        self._clear_line_open()

    def _current_line(self) -> str:
        """当前未结束行的文本（最后一个换行之后的内容）。"""
        for i in range(len(self._out) - 1, -1, -1):
            piece = self._out[i]
            j = piece.rfind("\n")
            if j >= 0:
                return piece[j + 1:] + "".join(self._out[i + 1:])
        return "".join(self._out)

    @staticmethod
    def _is_prefix_only(line: str) -> bool:
        """该行是否只有块级前缀标记（> / - / 1. 等），还没有正文。"""
        s = line.strip()
        while s:
            if s.startswith(">"):
                s = s[1:].lstrip()
                continue
            m = re.match(r"(?:[-*+]|\d+[.)])(?:\s+|$)", s)
            if m:
                s = s[m.end():].lstrip()
                continue
            return False
        return True

    @staticmethod
    def _is_quote_only(line: str) -> bool:
        """该行是否只有引用前缀（> / > > …），还没有正文或其他标记。"""
        s = line.strip()
        while s:
            if s.startswith(">"):
                s = s[1:].lstrip()
            else:
                return False
        return True

    def _break_before_block(self):
        """新块开始前结束上一行：只有当前行有正文时才补换行。

        当前行若只是块级前缀（如 ``> `` / ``- `` / ``1. ``），说明源 HTML 的
        块（``<p>`` / ``<div>``）就嵌在该引用 / 列表项内部，前缀与正文必须留在
        同一行——否则会出现 ``>\n引用``、``-\n项`` 这类断裂的 Markdown。
        """
        if not self._out:
            return
        line = self._current_line()
        if not line.strip():
            return
        if self._prefix_line and self._is_prefix_only(line):
            return
        self._strip_trailing_spaces()
        if not "".join(self._out[-6:]).endswith("\n"):
            self._out.append("\n")
            self._prefix_line = False
            self._clear_line_open()

    def _ensure_quote_prefix(self):
        """当前行（空行或仅引用前缀）补齐尚未写出的 ``> `` 前缀。"""
        if self._quote_depth <= 0:
            return
        line = self._current_line()
        if line.strip() and not self._is_quote_only(line):
            return
        existing = 0
        s = line.strip()
        while s.startswith(">"):
            existing += 1
            s = s[1:].lstrip()
        missing = self._quote_depth - existing
        if missing > 0:
            self._out.append("> " * missing)
            self._prefix_line = True

    def _ensure_block_prefix(self):
        """在块内容开始前补齐上下文前缀：引用 > 与列表续行缩进（幂等）。"""
        self._ensure_quote_prefix()
        if not self._list_stack:
            return
        line = self._current_line()
        quote_prefix = "> " * self._quote_depth
        if not line.startswith(quote_prefix):
            return
        remainder = line[len(quote_prefix):]
        if remainder.strip():
            # 已有列表标记 / 正文（如 ``- 项``、``> - 项``）→ 不加续行缩进
            return
        indent = "  " * len(self._list_stack)
        if len(remainder) < len(indent):
            self._out.append(indent[len(remainder):])
            self._prefix_line = True

    def _ensure_newline(self):
        """确保输出末尾是一个换行（清掉尾随空格；空输出不加）。"""
        if not self._out:
            return
        self._strip_trailing_spaces()
        if not self._out:
            return
        tail = "".join(self._out[-6:])
        if not tail.endswith("\n"):
            self._out.append("\n")
            self._prefix_line = False
            self._clear_line_open()

    def _strip_empty_block_spaces(self):
        """空块收尾：引用行去尾随空格（``> `` → ``>``）；列表空项保留 ``- ``。

        列表标记后的空格是 Markdown 语法的一部分（``- `` 是空列表项，``-`` 会退化成
        普通段落），不能按普通行尾空格去掉。
        """
        line = self._current_line()
        if line.strip() and self._is_prefix_only(line) and not self._is_quote_only(line):
            return
        self._strip_trailing_spaces()

    def _strip_trailing_spaces(self):
        """去除 _out 末尾元素的尾部空格/制表符（不触碰换行符）。"""
        while self._out:
            last = self._out[-1]
            stripped = last.rstrip(" \t")
            if stripped == last:
                return
            if stripped:
                self._out[-1] = stripped
            else:
                self._out.pop()

    def _write_pre_start(self):
        """写入 <pre> 代码块的 ``` 开始围栏（含语言标识）。"""
        lang = self._pre_lang or ""
        self._break_before_block()
        self._ensure_block_prefix()
        self._out.append(f"```{lang}\n")
        self._prefix_line = False
        self._pre_written = True

    def _render_table(self):
        """将收集的表格行渲染为 Markdown 表格。"""
        if not self._table_rows:
            return
        self._mark_block()
        # 第一行作为表头
        header = self._table_rows[0]
        body = self._table_rows[1:]
        col_count = len(header)
        if col_count == 0:
            return
        # 表头行
        self._break_before_block()
        self._ensure_block_prefix()
        self._out.append("| " + " | ".join(header) + " |\n")
        self._prefix_line = False
        # 分隔行
        self._out.append("| " + " | ".join(["---"] * col_count) + " |\n")
        # 数据行
        for row in body:
            # 补齐列数
            while len(row) < col_count:
                row.append("")
            self._out.append("| " + " | ".join(row[:col_count]) + " |\n")


def html_to_markdown(html_str: str) -> str:
    """将 HTML 字符串转换为 Markdown。

    自动处理 HTML 实体（&amp; &lt; &nbsp; 等）。
    """
    if not html_str or not html_str.strip():
        return ""
    converter = HTMLToMarkdown()
    converter.feed(html_str)
    converter.close()
    return converter.result()
