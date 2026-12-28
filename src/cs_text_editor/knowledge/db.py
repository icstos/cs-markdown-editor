"""知识库数据库层：SQLModel 模型、引擎初始化、PRAGMA 与 FTS5 全文索引基础设施。

设计要点：
- 原始 Markdown 文件是唯一真值；本层只保存索引元数据与倒排索引，数据库可随时删除重建。
- 引擎每条连接默认开启 SQLite WAL 日志、外键约束、忙等待超时（见 ``_apply_pragmas``）。
- ``NoteFTS`` 为 FTS5 虚拟表（SQLModel 无法声明虚拟表，DDL 在这里集中维护）。
  FTS5 使用 ``unicode61`` 分词器；中文/日文/韩文由 :func:`segment_text` 逐字切分后写入，
  查询侧用同样的切分规则拼成短语查询，从而支持任意长度的中文子串检索。
- 数据库文件固定在软件数据目录（``data/index.db``），不落在用户打开的笔记文件夹内。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from sqlalchemy import REAL, Engine, Text, UniqueConstraint, event, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Field, SQLModel, create_engine

from cs_text_editor._paths import knowledge_db_path

log = logging.getLogger(__name__)

__all__ = [
    "FTS_TABLE",
    "Embed",
    "Link",
    "Note",
    "Tag",
    "create_db_engine",
    "default_db_path",
    "init_db",
    "segment_text",
    "tokenize_text",
]

#: FTS5 虚拟表名（rowid 与 ``note.id`` 一一对应）
FTS_TABLE = "notefts"

#: 中/日/韩表意文字与假名、谚文：逐字符切分为独立词元
_CJK_CLASS = (
    "\u3040-\u30ff"  # 平假名 / 片假名
    "\u3400-\u4dbf"  # CJK 扩展 A
    "\u4e00-\u9fff"  # CJK 基本区
    "\uf900-\ufaff"  # CJK 兼容表意文字
    "\uac00-\ud7af"  # 谚文音节
    "\U00020000-\U0002fa1f"  # CJK 扩展 B~F
)

#: 词元：单个 CJK 字符，或一串非 CJK 的「单词字符」（字母/数字/下划线，含 Unicode 字母）
_TOKEN_RE = re.compile(rf"[{_CJK_CLASS}]|(?:(?![{_CJK_CLASS}])[\w])+", re.UNICODE)

#: FTS5 虚拟表 DDL（title 权重高于 body，见 query.search_notes 的 bm25 权重）
_FTS_DDL = (
    f"CREATE VIRTUAL TABLE IF NOT EXISTS {FTS_TABLE} USING fts5("
    "title, body, tokenize='unicode61 remove_diacritics 2')"
)


# --------------------------------------------------------------------------- #
# 方言辅助：全文检索分词
# --------------------------------------------------------------------------- #
def tokenize_text(text_: str) -> list[str]:
    """把任意文本切成检索词元列表（与写入 FTS5 的分词口径完全一致）。

    - CJK 字符（中文/日文假名/韩文）逐字成词，使短语查询可匹配任意子串；
    - 连续的字母、数字、下划线合并为一个词并转小写（与 unicode61 的折叠行为对齐）；
    - 其余标点、空白、Markdown 标记均视为分隔符丢弃。
    """
    return [match.group(0).lower() for match in _TOKEN_RE.finditer(text_)]


def segment_text(text_: str) -> str:
    """把文本转换为写入 FTS5 ``body``/``title`` 列的空格分隔词元串。"""
    return " ".join(tokenize_text(text_))


# --------------------------------------------------------------------------- #
# SQLModel 表模型
# --------------------------------------------------------------------------- #
class Note(SQLModel, table=True):
    """笔记主表：索引到的每个可检索文件一行，``relative_path`` 是唯一标识。

    覆盖三类内容：
    - Markdown 笔记（``kind='markdown'``，解析双链 / 嵌入 / 标签）；
    - 其他可编辑文本文件（``kind='text'``，仅进全文索引，不解析笔记语法）；
    - 快捷方式 ``.lnk``：``relative_path`` 为 .lnk 自身路径，内容取自解析后的目标文件，
      ``source_path`` 存目标绝对路径（普通文件为空串，直接用 ``relative_path`` 定位）。
    """

    __tablename__ = "note"

    id: int | None = Field(default=None, primary_key=True)
    #: 相对知识库根目录的 POSIX 风格路径（唯一标识）
    relative_path: str = Field(index=True, unique=True, sa_type=Text)
    #: 文件名（含扩展名）
    file_name: str = Field(index=True, sa_type=Text)
    #: 展示标题：首个一级标题，缺省为文件名（不含扩展名）
    title: str = Field(default="", sa_type=Text)
    #: 内容 SHA-256 十六进制摘要，用于变更校验
    file_hash: str = Field(default="", sa_type=Text)
    #: 内容文件修改时间戳（秒；快捷方式取目标与 .lnk 自身较新者）
    modified_at: float = Field(default=0.0, sa_type=REAL)
    #: 最后索引时间戳（秒）
    indexed_at: float = Field(default=0.0, sa_type=REAL)
    #: 文件字节大小，配合 modified_at 做免读盘快速跳过
    size: int = Field(default=0)
    #: 快捷方式目标绝对路径；普通文件为空串（内容就在库内 relative_path）
    source_path: str = Field(default="", sa_type=Text)
    #: 内容类型："markdown"（解析笔记语法并可被双链解析）/ "text"（仅全文检索）
    kind: str = Field(default="markdown", sa_type=Text)


class Link(SQLModel, table=True):
    """双向链接表：正文中每个 ``[[...]]`` 出现一次一行（不含 ``![[...]]`` 嵌入）。

    ``target_id`` 是按 Obsidian 解析规则（完整相对路径 → 文件名 / 最短路径）回填的
    目标笔记；指向尚未创建笔记的链接保持 ``NULL``（「待建 / 未解析」）。
    """

    __tablename__ = "link"

    id: int | None = Field(default=None, primary_key=True)
    #: 链接所在笔记
    source_id: int = Field(foreign_key="note.id", index=True)
    #: 解析后的目标笔记；未解析为 NULL
    target_id: int | None = Field(default=None, foreign_key="note.id", index=True)
    #: 链接里书写的原始目标名（去掉 #标题 / ^区块 / 别名）
    target_name: str = Field(default="", sa_type=Text)
    #: 归一化目标名（casefold、正斜杠、去掉 .md），用于解析匹配
    target_key: str = Field(default="", index=True, sa_type=Text)
    #: ``[[笔记#标题]]`` 的标题部分（不含 #）
    heading: str | None = Field(default=None, sa_type=Text)
    #: ``[[笔记#^区块]]`` 或 ``[[笔记^区块]]`` 的区块标记
    block: str | None = Field(default=None, sa_type=Text)
    #: ``[[笔记|显示别名]]`` 竖线右侧的显示别名
    alias: str | None = Field(default=None, sa_type=Text)
    #: 出现行号（1 开始）
    line: int = Field(default=1)


class Embed(SQLModel, table=True):
    """内容嵌入表：正文中每个 ``![[...]]`` 出现一次一行，结构与 Link 对称。"""

    __tablename__ = "embed"

    id: int | None = Field(default=None, primary_key=True)
    source_id: int = Field(foreign_key="note.id", index=True)
    target_id: int | None = Field(default=None, foreign_key="note.id", index=True)
    target_name: str = Field(default="", sa_type=Text)
    target_key: str = Field(default="", index=True, sa_type=Text)
    heading: str | None = Field(default=None, sa_type=Text)
    block: str | None = Field(default=None, sa_type=Text)
    alias: str | None = Field(default=None, sa_type=Text)
    line: int = Field(default=1)


class Tag(SQLModel, table=True):
    """内联标签表：一篇笔记里同一个标签只存一行（记录首次出现的行号）。"""

    __tablename__ = "tag"
    __table_args__ = (UniqueConstraint("note_id", "name", name="uq_tag_note_name"),)

    id: int | None = Field(default=None, primary_key=True)
    note_id: int = Field(foreign_key="note.id", index=True)
    #: 标签名（不含 #），层级用 ``/`` 分隔，如 ``父标签/子标签``
    name: str = Field(index=True, sa_type=Text)
    #: 首次出现行号（1 开始）
    line: int = Field(default=1)


# --------------------------------------------------------------------------- #
# 引擎与初始化
# --------------------------------------------------------------------------- #
def default_db_path() -> Path:
    """返回默认索引数据库路径：``<软件根>/data/index.db``。"""
    return knowledge_db_path()


def _apply_pragmas(engine: Engine) -> None:
    """为引擎的每条新连接设置 SQLite PRAGMA：WAL、外键约束、忙等待、同步级别。"""

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()


def create_db_engine(db_path: str | Path | None = None) -> Engine:
    """创建并初始化索引数据库引擎（自动建目录、建表、建 FTS5 虚拟表）。

    :param db_path: 数据库文件路径；``None`` 时使用 :func:`default_db_path`。
    """
    path = Path(db_path) if db_path is not None else default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    _apply_pragmas(engine)
    init_db(engine)
    log.info("知识库索引数据库已就绪：%s", path)
    return engine


def init_db(engine: Engine) -> None:
    """创建 SQLModel 表与 FTS5 虚拟表（幂等），并为旧库补齐新增列。"""
    SQLModel.metadata.create_all(engine)
    _ensure_note_columns(engine)
    try:
        with engine.begin() as connection:
            connection.execute(text(_FTS_DDL))
    except OperationalError as exc:
        raise RuntimeError("当前 SQLite 不支持 FTS5，无法启用知识库全文检索") from exc


#: 旧索引库缺失的 note 列（可删库重建，但开发期旧库平滑升级更友好）
_NOTE_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("source_path", "TEXT NOT NULL DEFAULT ''"),
    ("kind", "TEXT NOT NULL DEFAULT 'markdown'"),
)


def _ensure_note_columns(engine: Engine) -> None:
    """为既有旧库 ALTER TABLE 补列（幂等；新库 create_all 已含全部列）。"""
    with engine.begin() as connection:
        columns = {str(row[1]) for row in connection.execute(text("PRAGMA table_info(note)")).all()}
        for name, ddl in _NOTE_MIGRATIONS:
            if name not in columns:
                connection.execute(text(f"ALTER TABLE note ADD COLUMN {name} {ddl}"))
