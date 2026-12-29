"""行重解析：编辑提交后用新整行源码重新解析行（就地更新）。

依赖项：
- 标准库 copy
- parser._engine（_RE_CODE_FENCE / _RE_MATH_BLOCK）
- parser.block（_build_line）
- models（BlockType / Line / SegType / Segment）

对外接口：
- reparse_line(line, new_raw=None, *, extensions=None)：行重解析（编辑提交后调用）
- reparse_line_atomic(line, new_raw, *, notify=True, extensions=None)：原子化重解析（仅 1 次通知）
- reparse_document(document, *, extensions=None) -> int：按配置整篇重解析（切换扩展语法用）
- segment_raw(segments)：段列表拼回行源码
- staging_reparse(line, new_raw, *, extensions=None)：返回新 Line（不改原行，实时渲染）

设计要点：
- reparse_line_atomic 用 object.__setattr__ 绕过 Observable 逐字段 _notify，
  最后 line.notify() 触发唯一一次通知。专用于高频输入路径（handle_char_input /
  backspace_core / delete_core / handle_paste / indent_or_outdent）。
- staging_reparse 浅拷贝 + 重新赋值 segments，原 line.segments 不受影响。
"""

import copy

from cs_text_editor.models.document import BlockType, Document, Line, Segment, SegType
from cs_text_editor.parser._engine import (
    _RE_CODE_FENCE,
    _RE_FRONTMATTER_FENCE,
    _RE_HR,
    _RE_MATH_BLOCK,
)
from cs_text_editor.parser.block import (
    _build_line,
    apply_callout_body_nested,
    apply_callout_context,
    apply_text_align_context,
)
from cs_text_editor.parser.options import MarkdownExtensions


def _split_code_block(raw: str) -> tuple[str, str]:
    """从代码块 raw 中提取 (lang, body)。

    raw 形如 ```lang\\n...\\n```。围栏首行单独匹配，避免多行内容
    导致 `$` 锚点失效（曾引发"双重围栏"bug）。
    """
    first_line = raw.split("\n", 1)[0] if "\n" in raw else raw
    m = _RE_CODE_FENCE.match(first_line)
    if not m:
        return "", raw

    fence = m.group(2)
    lang = m.group(3)
    body = raw.split("\n", 1)[1] if "\n" in raw else ""
    # 去掉末行围栏
    tail = "\n" + fence[0] * len(fence)
    if body.endswith(tail):
        body = body[: -len(tail)]
    return lang, body


def _split_frontmatter(raw: str) -> str:
    """从 frontmatter raw 中提取 body（---\\n...\\n--- → ...）。

    raw 形如 ---\\nkey: value\\n---。提取首尾围栏之间的内容。
    无配对围栏时返回原始内容（降级处理）。
    """
    lines = raw.split("\n")
    if len(lines) >= 2 and _RE_FRONTMATTER_FENCE.match(lines[0]):
        # 去掉首行 --- 和末行 ---
        inner = lines[1:]
        if inner and _RE_FRONTMATTER_FENCE.match(inner[-1]):
            inner = inner[:-1]
        return "\n".join(inner)
    return raw


def reparse_line(
    line: Line,
    new_raw: str | None = None,
    *,
    extensions: MarkdownExtensions | None = None,
) -> None:
    """用新的整行源码重新解析该行（就地更新 block_type/level/segments）。

    保留代码块 / HR / MATH / TABLE 的特殊结构（整行为单位编辑，不拆段）。
    """
    if new_raw is not None:
        line.raw = new_raw
    raw = line.raw

    if line.block_type == BlockType.CODE:
        lang, body = _split_code_block(raw)
        line.lang = lang
        line.segments = [Segment(SegType.CODE, body, body)]
        return

    if line.block_type == BlockType.FRONTMATTER:
        body = _split_frontmatter(raw)
        line.segments = [Segment(SegType.CODE, body, body)]
        return

    # HR 行若已不匹配 HR 语法（被编辑过），落到下面的普通块重建（变为段落）
    if line.block_type == BlockType.HR and _RE_HR.match(raw):
        line.segments = [Segment(SegType.TEXT, raw, raw)]
        return

    if line.block_type == BlockType.MATH:
        m = _RE_MATH_BLOCK.match(raw)
        content = m.group(1).strip() if m else raw
        line.segments = [Segment(SegType.MATH, content, content)]
        return

    if line.block_type == BlockType.TABLE:
        line.segments = [Segment(SegType.TEXT, raw, raw)]
        return

    # 普通块：完整重建
    rebuilt = _build_line(raw, extensions)
    line.block_type = rebuilt.block_type
    line.level = rebuilt.level
    line.lang = ""
    line.task = rebuilt.task
    line.checked = rebuilt.checked
    line.segments = rebuilt.segments
    # 提示卡正文行：保持嵌套行级语法形态（任务 / 列表 / 标题）
    apply_callout_body_nested(line, extensions=extensions)


def reparse_line_atomic(
    line: Line,
    new_raw: str,
    *,
    notify: bool = True,
    extensions: MarkdownExtensions | None = None,
) -> None:
    """原子化重解析：所有字段批量更新，仅触发一次 observable 通知。

    用 object.__setattr__ 绕过 Observable.__setattr__ 的逐字段 _notify，
    最后 line.notify() 触发唯一一次通用通知。替代 reparse_line(line, new_raw)
    在高频编辑路径（handle_char_input / backspace_core / delete_core /
    handle_paste / indent_or_outdent）中的调用，将 2-7 次通知合并为 1 次。

    实现要点：
    - object.__setattr__ 仅更新 __dict__ 不触发 _notify（已验证 Flet Observable 源码）
    - segments 设为纯 list（不经 _wrap_if_collection 包裹为 ObservableList）：
      项目代码从不 append/extend/remove line.segments（仅替换引用），安全
    - line.notify() 是 Observable 的公共方法，触发 _notify(None) 通用通知
    - notify=False：跳过 line.notify()，供调用方在紧接的 document.notify() 中
      统一触发唯一一次重渲染（如 on_submit 行分割：reparse 旧行 + insert 新行
      原本触发 2 次通知，合并为 1 次）。静默更新后由 line_raw_version prop 检测变化

    与 reparse_line 的区别：后者保留用于低频路径（toggle_task / change_lang /
    撤销重做），通知次数不敏感。本函数专用于高频输入路径。
    """
    # 静默更新 raw（不触发通知）
    object.__setattr__(line, "raw", new_raw)
    raw = new_raw

    if line.block_type == BlockType.CODE:
        lang, body = _split_code_block(raw)
        object.__setattr__(line, "lang", lang)
        object.__setattr__(line, "segments", [Segment(SegType.CODE, body, body)])
        if notify:
            line.notify()
        return

    if line.block_type == BlockType.FRONTMATTER:
        body = _split_frontmatter(raw)
        object.__setattr__(line, "segments", [Segment(SegType.CODE, body, body)])
        if notify:
            line.notify()
        return

    # HR 行若已不匹配 HR 语法（被编辑过），落到下面的普通块重建（变为段落）
    if line.block_type == BlockType.HR and _RE_HR.match(raw):
        object.__setattr__(line, "segments", [Segment(SegType.TEXT, raw, raw)])
        if notify:
            line.notify()
        return

    if line.block_type == BlockType.MATH:
        m = _RE_MATH_BLOCK.match(raw)
        content = m.group(1).strip() if m else raw
        object.__setattr__(line, "segments", [Segment(SegType.MATH, content, content)])
        if notify:
            line.notify()
        return

    if line.block_type == BlockType.TABLE:
        object.__setattr__(line, "segments", [Segment(SegType.TEXT, raw, raw)])
        if notify:
            line.notify()
        return

    # 普通块：完整重建（6 字段静默更新 + 1 次 notify）
    rebuilt = _build_line(raw, extensions)
    object.__setattr__(line, "block_type", rebuilt.block_type)
    object.__setattr__(line, "level", rebuilt.level)
    object.__setattr__(line, "lang", "")
    object.__setattr__(line, "task", rebuilt.task)
    object.__setattr__(line, "checked", rebuilt.checked)
    object.__setattr__(line, "segments", rebuilt.segments)
    # 提示卡正文行：保持嵌套行级语法形态（任务 / 列表 / 标题）
    apply_callout_body_nested(line, extensions=extensions)
    if notify:
        line.notify()


def segment_raw(segments: list[Segment]) -> str:
    """由段列表拼回行源码。"""
    return "".join(s.raw for s in segments)


def staging_reparse(
    line: Line,
    new_raw: str,
    *,
    extensions: MarkdownExtensions | None = None,
) -> Line:
    """返回一个新的 Line（不修改原 line），用于 ActiveLineView 实时渲染。

    Typora 式 WYSIWYG：每次 on_change_draft 触发本地 staging reparse，
    避免 @ft.observable 的 document.line 被频繁修改导致整文档重渲染。
    提交时（blur/跨行/块操作）才由 editor.commit_active 写回 document.line。

    安全性：reparse_line 对 line.segments 是赋值新 list（line.segments = ...），
    不会修改原 line.segments 中的 Segment 对象。浅拷贝（copy.copy）足够隔离。
    """
    staging = copy.copy(line)        # 浅拷贝：line.segments 引用仍指向原 list
    staging.segments = []            # reparse_line 会赋新 list，原 line.segments 不受影响
    reparse_line(staging, new_raw, extensions=extensions)
    return staging


def reparse_document(
    document: Document, *, extensions: MarkdownExtensions | None = None
) -> int:
    """按扩展语法配置整篇重新解析（切换上标 / 下标开关时调用）。

    保留行对象（``line.uid`` / 行号 / 行源码不变）、不改脏标记，仅刷新每行
    ``segments``（关闭后对应语法退回字面文本段，重新开启则恢复语义段）。
    全部行静默更新后只发一次 ``document.notify()``，避免逐行触发重渲染。

    Returns:
        处理的行数。
    """
    count = 0
    for line in document.lines:
        reparse_line_atomic(line, line.raw, notify=False, extensions=extensions)
        count += 1
    apply_text_align_context(document.lines, extensions=extensions)
    apply_callout_context(document.lines, extensions=extensions)
    if count:
        document.notify()
    return count
