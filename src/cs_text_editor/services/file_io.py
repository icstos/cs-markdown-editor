"""文件读写工具。

依赖项：标准库（os / tempfile / hashlib）。
对外接口：
- read_text(path: str) -> str：UTF-8 读取文本
- read_text_auto(path: str) -> tuple[str, str]：编码探测读取（任意用户文本文件），
  返回 (正文, 换行符)；正文的换行已归一为 "\n"
- read_text_detailed(path: str) -> tuple[str, str, str]：同上，另返回实际使用的编码
  （跨文件替换要按原编码写回，否则 GBK 文件会被写成 UTF-8）
- detect_eol(text: str) -> str：识别换行风格（保存时还原用）
- write_text(path: str, text: str, encoding="utf-8") -> None：直接写入（配置等
  非关键文件；文档落盘走 write_text_atomic）
- write_text_atomic(path: str, text: str, encoding="utf-8") -> None：
  原子写入（临时文件 → 校验 → 替换）；encoding 供纯文本文档按原编码写回

设计要点：
- write_text_atomic 采用「临时文件写入 → fsync → 完整性校验 → os.replace 替换原文件」
  方案，避免写入中断（崩溃 / 磁盘满 / 断电）导致原文件损坏。
- 临时文件与目标文件位于同一目录同一文件系统，保证 os.replace 是原子操作。
- 完整性校验：写入后立即重新读取临时文件并比对内容长度与 SHA256，确保落盘数据
  与内存一致（防止磁盘错误 / 写缓存未刷盘导致内容缺失）。
- Windows 占用兜底：os.replace 被短暂占用（预览窗格 / 同步盘 / 杀毒扫描 / 同进程
  并发保存）挡住时先退避重试，仍失败且目标可写则退化为原地覆盖写入（写后校验）。
  只读属性会提前给出明确提示，不做无谓重试。
- 失败兜底：任一步骤异常时立即删除临时文件，原文件保持不变（用户数据安全优先）。
- 大文件优化：单次 write+read 即可，避免分段写入；fsync 仅对临时文件调用一次。
- 并发保护：同一路径的写入在进程内串行化（自动保存 / 手动保存可能同时写同一文件）。
"""


import contextlib
import hashlib
import logging
import os
import tempfile
import threading
import time

log = logging.getLogger(__name__)

# ---- Windows 原子替换被占用时的退避重试与兜底 ----
# os.replace 在 Windows 上是 MoveFileExW(REPLACE_EXISTING)：目标文件只要被别的
# 进程/线程打开且未允许删除共享（资源管理器预览窗格、同步盘、杀毒扫描、本程序
# 其它线程读取原文件做备份），就会抛 PermissionError（WinError 5/32/33）。
# 这类占用多数在几十到数百毫秒内释放，所以先短退避重试；仍失败且目标可写时
# 退化为「原地覆盖」（等价用户手动点「强制保存」），确保编辑内容能落盘。
_REPLACE_RETRY_DELAYS: tuple[float, ...] = (0.02, 0.05, 0.1, 0.15, 0.2)
# ERROR_ACCESS_DENIED / ERROR_SHARING_VIOLATION / ERROR_LOCK_VIOLATION
_TRANSIENT_REPLACE_WINERRORS: frozenset[int] = frozenset({5, 32, 33})

# 同路径并发写入串行化：自动保存（异步线程）与手动/同步保存可能同时写同一文件，
# 两个线程同时走「读原文件备份 → os.replace」会互相挡住对方的替换句柄。
# 键为归一化绝对路径，条目数 = 本会话保存过的不同路径数（有界且极小）。
_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.RLock] = {}


def _path_lock(path: str) -> threading.RLock:
    """取目标路径的进程内互斥锁（按 normcase 绝对路径归一，大小写不敏感）。"""
    key = os.path.normcase(os.path.abspath(path))
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


def _is_readonly(path: str) -> bool:
    """目标文件是否存在且带只读属性（Windows 上 os.access W_OK 即查该属性）。"""
    try:
        return os.path.exists(path) and not os.access(path, os.W_OK)
    except OSError:
        return False


def _is_transient_replace_error(exc: OSError) -> bool:
    """异常是否属于 Windows「目标文件被占用」类可重试失败。

    非 Windows 一律 False（POSIX 的 PermissionError 是目录/文件权限问题，重试无意义）。
    """
    if os.name != "nt":
        return False
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in _TRANSIENT_REPLACE_WINERRORS
    return isinstance(exc, PermissionError)


def _replace_with_retry(tmp_path: str, path: str) -> None:
    """os.replace 原子替换；Windows 短暂占用时退避重试（总等待约 0.5 秒）。"""
    delays = _REPLACE_RETRY_DELAYS
    for attempt in range(len(delays) + 1):
        try:
            os.replace(tmp_path, path)
            return
        except OSError as exc:
            if attempt >= len(delays) or not _is_transient_replace_error(exc):
                raise
            log.debug(
                "原子替换被占用，%.0fms 后重试 path=%s attempt=%d error=%s",
                delays[attempt] * 1000, path, attempt + 1, exc,
            )
            time.sleep(delays[attempt])


def _write_in_place_verified(path: str, data: bytes, src_digest: str) -> None:
    """退化写入：直接覆盖目标文件（不经 rename），写后重读校验 SHA256。

    用于 os.replace 被占用阻挡、而目标文件本身仍可写的情况（某些占用只阻止
    删除/改名，不阻止写入）。任一步失败都抛异常，由调用方翻译成友好提示。
    """
    with open(path, "r+b") as f:
        f.seek(0)
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())
    with open(path, "rb") as f:
        written = f.read()
    if hashlib.sha256(written).hexdigest() != src_digest:
        raise OSError("写入完整性校验失败：目标文件内容与原文不匹配")


def _blocked_replace_error(
    exc: OSError, path: str, fallback_exc: Exception
) -> PermissionError:
    """把「重试 + 原地覆盖都失败」的权限错误翻译成用户能照着做的提示。"""
    return PermissionError(
        f"无法写入 {path}：文件正被其他程序占用（如资源管理器预览窗格、同步盘或"
        f"另一编辑器），或目录无写权限。请关闭占用它的程序后重试。"
        f"（原始错误：{exc}；直接覆盖也失败：{fallback_exc}）"
    )


def read_text(path: str) -> str:
    """UTF-8 读取文本文件。失败抛出异常由调用方处理。"""
    with open(path, encoding="utf-8") as f:
        return f.read()


# 编码回退顺序：BOM 由 read_text_auto 先行识别，这里只列"无 BOM"的候选。
# gb18030 是 GBK/GB2312 的超集：中文 Windows 上大量 .txt / .py 仍是这种编码，
# 用 utf-8 硬读会 UnicodeDecodeError（用户看到的提示是"打开失败"，但文件没坏）。
_ENCODINGS = ("utf-8", "gb18030")


def detect_eol(text: str) -> str:
    """文本的换行风格（"\\r\\n" 或 "\\n"）。

    只用于**保存时还原**：编辑器内部统一用 "\\n"（代码块按 "\\n" 切行），
    写回 CRLF 文件时不还原就会把整个文件的换行改掉（git diff 全红）。
    """
    return "\r\n" if "\r\n" in text else "\n"


def read_text_auto(path: str) -> tuple[str, str]:
    """按编码探测读取文本，返回 (正文, 换行符)。

    与 `read_text` 的区别：`read_text` 是"已知 UTF-8"场景下的严格读取（Markdown
    文档、备份等），本函数面向**任意用户文本文件**，必须容错：

    1. BOM 优先（utf-8-sig / utf-16）：BOM 是作者明确声明，直接照它解；
    2. 依次尝试 utf-8 → gb18030；任一成功即用（gb18030 覆盖中文 Windows 的
       历史编码）；
    3. 全部失败才用 utf-8 + replace 兜底 —— 宁可显示几个替换字符，也不要把
       "能读出来的文件"报成打不开；
    4. 正文统一成 "\\n"（换行符原样返回，供保存时还原）。

    二进制文件（含 NUL 字节且不是带 BOM 的 UTF-16）抛 ValueError：这类文件
    就算硬解也是一屏乱码，交给系统默认程序更合适。
    """
    text, eol, _encoding = read_text_detailed(path)
    return text, eol


def read_text_detailed(path: str) -> tuple[str, str, str]:
    """同 `read_text_auto`，额外返回实际使用的编码（读改写场景要按原编码写回）。

    编码选择与 read_text_auto 完全一致（本函数就是它的实现主体）。
    """
    with open(path, "rb") as f:
        raw = f.read()

    # ---- BOM 优先 ----
    if raw.startswith(b"\xff\xfe\x00\x00") or raw.startswith(b"\x00\x00\xfe\xff"):
        # UTF-32：极少见，但 BOM 明确时照解（否则下面的 NUL 判定会误杀）
        encoding = "utf-32"
        text = raw.decode(encoding, errors="replace")
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
        text = raw.decode(encoding, errors="replace")
    elif raw.startswith(b"\xef\xbb\xbf"):
        # 写回时用带 BOM 的编码名，BOM 才不会在往返中丢掉
        encoding = "utf-8-sig"
        text = raw.decode(encoding, errors="replace")
    else:
        if b"\x00" in raw[:8192]:
            raise ValueError("二进制文件（含 NUL 字节），不是文本格式")
        text = ""
        encoding = "utf-8"
        for candidate in _ENCODINGS:
            try:
                text = raw.decode(candidate)
                encoding = candidate
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", errors="replace")

    eol = detect_eol(text)
    # 统一内部换行：\r\n 与孤立 \r 都归一成 \n（否则代码块会把 \r 当成可见字符）
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text, eol, encoding



def write_text(path: str, text: str, encoding: str = "utf-8") -> None:
    """直接写入文本（保留供不要求原子性的场景使用）。

    保存主路径请改用 write_text_atomic 以获得崩溃安全保障。
    `encoding` 用于纯文本文档「按原编码写回」（GBK 的 .py 不能被改成 UTF-8，
    否则文件里的 `# -*- coding: gbk -*-` 会让 Python 判语法错误）。
    """
    with open(path, "w", encoding=encoding, newline="") as f:
        f.write(text)


def write_text_atomic(path: str, text: str, encoding: str = "utf-8") -> None:
    """原子写入：临时文件 → fsync → 完整性校验 → os.replace 替换原文件。

    流程：
    1. 在目标文件同目录创建临时文件（ NamedTemporaryFile 保留扩展名便于排查）。
    2. 写入文本并 flush+fsync，确保数据刷盘（系统断电后仍可恢复）。
    3. 关闭临时文件后立即重新读取并校验 SHA256 与原文一致。
    4. 校验通过后用 os.replace 原子替换原文件（POSIX/Windows 均为原子操作）；
       Windows 上被短暂占用时退避重试，仍被阻挡且目标仍可写则退化为原地
       覆盖写入（写后校验 SHA256），用户数据优先落盘。
    5. 任一步骤失败：立即删除临时文件，原文件保持不变，向上抛出异常
       （只读属性 / 持续被占用会给出可操作的提示文案）。

    编码：先 `text.encode(encoding)` 成字节，再全程按**字节**写入与校验。
    这样既不会被平台换行转换污染（内存文本里的 \\r 原样落盘），也天然覆盖
    非 UTF-8 文件（gb18030 / utf-8-sig / utf-16 的 BOM 都由编码器自己带）。

    并发：同一路径的调用在进程内串行化，避免自动保存与手动保存同时写同一
    文件时互相挡住对方的替换句柄。

    异常策略：与 write_text 一致，失败时抛出异常由调用方处理（保存失败时上层
    会触发兜底备份，确保数据不丢失）。
    """
    with _path_lock(path):
        _write_text_atomic_locked(path, text, encoding)


def _write_text_atomic_locked(path: str, text: str, encoding: str) -> None:
    """write_text_atomic 的实现主体（调用方已持有同路径互斥锁）。"""
    target_dir = os.path.dirname(os.path.abspath(path))
    if not target_dir:
        target_dir = os.getcwd()
    # 确保目录存在（保存到不存在的目录时给出明确错误）
    if not os.path.isdir(target_dir):
        raise FileNotFoundError(f"目标目录不存在：{target_dir}")
    # 只读属性会稳定导致替换/写入失败，提前给明确提示（不必白等重试）
    if _is_readonly(path):
        raise PermissionError(
            f"无法写入 {path}：文件带只读属性，请去掉只读属性后重试"
        )

    data = text.encode(encoding)
    src_digest = hashlib.sha256(data).hexdigest()

    tmp_fd, tmp_path = tempfile.mkstemp(
        prefix=".md-tmp-",
        suffix=".tmp",
        dir=target_dir,
    )
    try:
        # 二进制写入：不做任何换行转换，字节级 round-trip 才可能与 src_digest 相等
        with os.fdopen(tmp_fd, "wb") as f:
            f.write(data)
            f.flush()
            # fsync 确保数据写入物理磁盘（系统断电后仍可恢复）
            os.fsync(f.fileno())

        # 完整性校验：重读临时文件并比对 SHA256，防止写缓存异常。
        with open(tmp_path, "rb") as f:
            verified = f.read()
        if hashlib.sha256(verified).hexdigest() != src_digest:
            raise OSError("写入完整性校验失败：临时文件内容与原文不匹配")

        # 原子替换：os.replace 在同文件系统下是原子操作（POSIX rename / Win MoveFileEx）。
        # Windows 上目标被其它进程/线程占用（未允许删除共享）时会报 WinError 5/32/33，
        # 先退避重试；仍被占用则退化为原地覆盖（目标已存在且仍可写时）。
        try:
            _replace_with_retry(tmp_path, path)
        except OSError as exc:
            if not _is_transient_replace_error(exc) or not os.path.isfile(path):
                raise
            try:
                _write_in_place_verified(path, data, src_digest)
            except Exception as fallback_exc:
                raise _blocked_replace_error(exc, path, fallback_exc) from exc
            log.warning(
                "原子替换被占用，已退化为原地覆盖写入 path=%s error=%s", path, exc
            )
    finally:
        # 成功时临时文件已被 replace 消费（remove 抛 FileNotFoundError 即忽略）；
        # 其余路径兜底清理临时文件，原文件要么未动、要么已完整替换/原地写入。
        with contextlib.suppress(OSError):
            os.remove(tmp_path)
