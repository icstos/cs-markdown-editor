"""原生图片格式识别与尺寸读取（零第三方依赖，替代 Pillow）。

为什么自己读
------------
渲染层对图片只有两个问题：**这张图能不能显示**、**它多大**。两者都写在文件开头的
定长字段里——PNG 的 IHDR、JPEG 的 SOFn、GIF 的逻辑屏幕描述符、BMP 的 DIB 头、
WebP 的 VP8 / VP8L / VP8X——读几十个字节就够了。为此拖进一个带 C 扩展的图像库
（Pillow 启动约 17ms，且 `Image.open` 会顺带解码整帧）并不划算。

对外接口
--------
- :func:`image_format`   魔数识别：``png`` / ``jpeg`` / ``gif`` / ``bmp`` / ``dib`` / ``webp``
- :func:`image_size`     从字节流读 ``(宽, 高)``；识别不出或数据截断返回 None
- :func:`read_image_size` 本地路径 / http(s) URL，只读头部（解析失败才整读兜底）
- :func:`clipboard_image` 粘贴落盘用：``(可直接落盘的字节, 扩展名)``

支持范围 = Flet/Skia 能直接渲染的五种位图（PNG / JPEG / GIF / BMP / WebP），
外加 Windows 剪贴板常见的无文件头 DIB。其余格式（SVG / TIFF / ICO / AVIF …）一律
返回 None，与 Pillow「打不开就返回 None」一致——渲染层照旧走 `ft.Image` 自适应尺寸，
不会出现「量出尺寸却渲染不出来」的错配。

尺寸口径与 Pillow 一致：取图像自身的像素宽高，**不**套用 EXIF 旋转方向。
"""

from __future__ import annotations

import struct
import urllib.request

__all__ = ["clipboard_image", "image_format", "image_size", "read_image_size"]

# 头部读取上限：SOF / IHDR 几乎都在前几 KB；留足余量给带大 EXIF / ICC 的 JPEG。
_HEAD_BYTES = 64 * 1024
_URL_TIMEOUT = 5

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_GIF_MAGICS = (b"GIF87a", b"GIF89a")
_RIFF_MAGIC = b"RIFF"
_WEBP_MAGIC = b"WEBP"
_BMP_MAGIC = b"BM"

# DIB 头尺寸（BITMAPCOREHEADER / INFOHEADER / V2 / V3 / V4 / V5）
_DIB_HEADER_SIZES = frozenset({12, 40, 52, 56, 108, 124})
_BPP = frozenset({1, 4, 8, 16, 24, 32})

# JPEG：SOFn（n=0..15 中的 0/1/2/3/5/6/7/9/10/11/13/14/15）才带宽高；
# C4(DHT) / C8(JPG) / CC(DAC) 不带。D0-D7(RSTn) / 01 / D8(SOI) / D9(EOI) 无长度字段。
_JPEG_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)
_JPEG_STANDALONE = frozenset({0x01, 0xD8, 0xD9, *range(0xD0, 0xD8)})

# 粘贴落盘时的扩展名（与 _image.py 的 _IMG_EXTS 保持一致）
_CLIPBOARD_EXTS = {
    "png": ".png",
    "jpeg": ".jpg",
    "gif": ".gif",
    "webp": ".webp",
    "bmp": ".bmp",
    "dib": ".bmp",
}


# ---------------------------------------------------------------------------
# 格式识别
# ---------------------------------------------------------------------------
def image_format(data: bytes) -> str | None:
    """按魔数识别图片格式；不是受支持的位图返回 None。"""
    if data.startswith(_PNG_MAGIC):
        return "png" if data[12:16] == b"IHDR" else None
    if data.startswith(_GIF_MAGICS):
        return "gif"
    if data.startswith(b"\xff\xd8"):
        return "jpeg"
    if data.startswith(_BMP_MAGIC):
        return "bmp"
    if data.startswith(_RIFF_MAGIC) and data[8:12] == _WEBP_MAGIC:
        return "webp"
    return "dib" if _is_dib(data) else None


def _is_dib(data: bytes) -> bool:
    """无文件头的 DIB（Windows 剪贴板 CF_DIB）。

    没有魔数可认，只能靠「头部尺寸合法 + 字段合理」判定：planes 恒为 1，
    位深取常见值，且能读出非零宽高——避免把任意二进制误判成图片。
    """
    if len(data) < 12:
        return False
    header_size = struct.unpack_from("<I", data, 0)[0]
    if header_size not in _DIB_HEADER_SIZES:
        return False
    if header_size == 12:  # BITMAPCOREHEADER：planes@8 / bpp@10
        planes, bpp = struct.unpack_from("<HH", data, 8)
    elif len(data) >= 16:  # BITMAPINFOHEADER 及以上：planes@12 / bpp@14
        planes, bpp = struct.unpack_from("<HH", data, 12)
    else:
        return False
    return planes == 1 and bpp in _BPP and _dib_size(data) is not None


# ---------------------------------------------------------------------------
# 各格式的尺寸解析（入参保证已通过 image_format 识别）
# ---------------------------------------------------------------------------
def _png_size(data: bytes) -> tuple[int, int] | None:
    """IHDR 恒为首个块：签名(8) + 长度(4) + "IHDR"(4) + 宽(4, BE) + 高(4, BE)。"""
    if len(data) < 24:
        return None
    width, height = struct.unpack_from(">II", data, 16)
    return (width, height) if width and height else None


def _gif_size(data: bytes) -> tuple[int, int] | None:
    """逻辑屏幕描述符：签名(6) + 宽(2, LE) + 高(2, LE)。"""
    if len(data) < 10:
        return None
    width, height = struct.unpack_from("<HH", data, 6)
    return (width, height) if width and height else None


def _dib_size(data: bytes, offset: int = 0) -> tuple[int, int] | None:
    """DIB 头里的宽高；``offset`` = 14（BMP 文件）或 0（裸 DIB）。

    BITMAPCOREHEADER（12）的宽高是 2 字节无符号；其余是 4 字节有符号，
    负高度表示自上而下存储，取绝对值。
    """
    if len(data) < offset + 12:
        return None
    if struct.unpack_from("<I", data, offset)[0] == 12:
        width, height = struct.unpack_from("<HH", data, offset + 4)
    else:
        if len(data) < offset + 12:
            return None
        width, height = struct.unpack_from("<ii", data, offset + 4)
        height = abs(height)
    return (width, height) if width > 0 and height > 0 else None


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """逐段扫描标记，遇到首个 SOFn 取出宽高（高度在前）。"""
    n = len(data)
    i = 2  # 跳过 SOI
    while i + 1 < n:
        if data[i] != 0xFF:  # 段间填充字节：跳过
            i += 1
            continue
        marker = data[i + 1]
        if marker == 0xFF:  # 连续的 0xFF 填充
            i += 1
            continue
        if marker in _JPEG_STANDALONE:
            i += 2
            continue
        if i + 4 > n:
            return None
        seg_len = struct.unpack_from(">H", data, i + 2)[0]
        if seg_len < 2:
            return None
        if marker in _JPEG_SOF_MARKERS:
            if i + 9 > n:
                return None
            height, width = struct.unpack_from(">HH", data, i + 5)
            return (width, height) if width and height else None
        i += 2 + seg_len
    return None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    """三种 WebP：VP8X（画布）/ VP8L（无损）/ VP8（有损），尺寸均为 14 位。"""
    fourcc = data[12:16]
    body = 20  # RIFF(4) + 长度(4) + "WEBP"(4) + 块标识(4) + 块长度(4)
    if fourcc == b"VP8X":
        if len(data) < body + 10:
            return None
        width = int.from_bytes(data[body + 4 : body + 7], "little") + 1
        height = int.from_bytes(data[body + 7 : body + 10], "little") + 1
        return (width, height)
    if fourcc == b"VP8L":
        if len(data) < body + 5 or data[body] != 0x2F:
            return None
        bits = int.from_bytes(data[body + 1 : body + 5], "little")
        return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    if fourcc == b"VP8 ":
        if len(data) < body + 10 or data[body + 3 : body + 6] != b"\x9d\x01\x2a":
            return None
        width = struct.unpack_from("<H", data, body + 6)[0] & 0x3FFF
        height = struct.unpack_from("<H", data, body + 8)[0] & 0x3FFF
        return (width, height) if width and height else None
    return None


_SIZE_PARSERS = {
    "png": _png_size,
    "gif": _gif_size,
    "jpeg": _jpeg_size,
    "webp": _webp_size,
    "bmp": lambda data: _dib_size(data, 14),
    "dib": _dib_size,
}


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------
def image_size(data: bytes) -> tuple[int, int] | None:
    """从字节流读 ``(宽, 高)``；不是受支持的位图或数据被截断时返回 None。"""
    fmt = image_format(data)
    if fmt is None:
        return None
    try:
        return _SIZE_PARSERS[fmt](data)
    except (struct.error, IndexError):
        return None


def read_image_size(src: str) -> tuple[int, int] | None:
    """读图片 ``(宽, 高)``：本地路径或 http(s) URL；读不到 / 不是图片返回 None。

    先只读头部（``_HEAD_BYTES``）：绝大多数图片在头部就够解析；极少数头部
    特别大的 JPEG 才整读兜底——省掉大图 / 远程图的整帧下载。
    """
    try:
        if src.startswith(("http://", "https://")):
            with urllib.request.urlopen(src, timeout=_URL_TIMEOUT) as resp:
                head = resp.read(_HEAD_BYTES)
                size = image_size(head)
                return size if size is not None else image_size(head + resp.read())
        with open(src, "rb") as f:
            head = f.read(_HEAD_BYTES)
            size = image_size(head)
            return size if size is not None else image_size(head + f.read())
    except Exception:
        return None


def clipboard_image(data: bytes) -> tuple[bytes, str] | None:
    """剪贴板字节流 → ``(可直接落盘的字节, 扩展名)``；识别不出格式返回 None。

    **不解码、不重编码**：PNG / JPEG / GIF / WebP / BMP 原样落盘，格式与字节
    都不变（截图不会因二次编码而变大或掉质量）；无文件头的 DIB 补上 14 字节
    BITMAPFILEHEADER 后存成 ``.bmp``。
    """
    fmt = image_format(data)
    if fmt is None:
        return None
    if fmt == "dib":
        return _bmp_file_header(data) + data, _CLIPBOARD_EXTS[fmt]
    return data, _CLIPBOARD_EXTS[fmt]


def _bmp_file_header(dib: bytes) -> bytes:
    """给裸 DIB 补 BITMAPFILEHEADER（14 字节），像素数据偏移按头 + 调色板推算。"""
    header_size = struct.unpack_from("<I", dib, 0)[0]
    palette = 0
    if header_size == 12:  # BITMAPCOREHEADER：调色板项 3 字节
        bpp = struct.unpack_from("<H", dib, 10)[0]
        palette = (1 << bpp) * 3 if bpp <= 8 else 0
    else:
        bpp = struct.unpack_from("<H", dib, 14)[0]
        compression = struct.unpack_from("<I", dib, 16)[0]
        if bpp <= 8:
            palette = (1 << bpp) * 4
        elif compression == 3 and header_size == 40:  # BI_BITFIELDS：掩码紧跟头后
            palette = 12
    pixel_offset = 14 + header_size + palette
    return b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, pixel_offset)
