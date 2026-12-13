"""测试用图片字节构造器（纯标准库，不依赖 Pillow）。

尺寸解析只读文件头，所以这里的构造器分两档：

- **完整合法**：``png_bytes`` / ``bmp_bytes`` / ``dib_bytes``——顺手把像素数据也写全，
  落盘后就是能直接渲染的图片；
- **头部忠实**：``gif_bytes`` / ``jpeg_bytes`` / ``webp_bytes``——只构造到解析所需的
  头部字段（真实文件这些字段的位置与取值就是这样），测试断言的是解析结果，不是渲染。

用法::

    from tests._image_bytes import png_bytes
    assert image_size(png_bytes(10, 8)) == (10, 8)
"""

import struct
import zlib

__all__ = ["bmp_bytes", "dib_bytes", "gif_bytes", "jpeg_bytes", "png_bytes", "webp_bytes"]


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    """PNG 块：长度 + 类型 + 数据 + CRC32（覆盖类型与数据）。"""
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def png_bytes(width: int, height: int, color: tuple[int, int, int] = (255, 0, 0)) -> bytes:
    """完整合法的 8 位 RGB PNG。"""
    raw = b"".join(b"\x00" + bytes(color) * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw))
        + _png_chunk(b"IEND", b"")
    )


def gif_bytes(width: int, height: int) -> bytes:
    """GIF89a 头部 + 逻辑屏幕描述符（宽高在此，偏移 6）。"""
    return b"GIF89a" + struct.pack("<HHBBB", width, height, 0, 0, 0)


def bmp_bytes(width: int, height: int) -> bytes:
    """完整合法的 24bpp BMP（自下而上，行按 4 字节对齐）。"""
    row = (width * 3 + 3) // 4 * 4
    pixels = b"\x00" * (row * height)
    dib = struct.pack(
        "<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), 2835, 2835, 0, 0
    )
    file_header = b"BM" + struct.pack("<IHHI", 14 + len(dib) + len(pixels), 0, 0, 14 + len(dib))
    return file_header + dib + pixels


def dib_bytes(width: int, height: int) -> bytes:
    """无文件头的 DIB（Windows 剪贴板 CF_DIB）：BMP 去掉 14 字节文件头。"""
    return bmp_bytes(width, height)[14:]


def jpeg_bytes(width: int, height: int) -> bytes:
    """JPEG：SOI + APP0(JFIF) + SOF0（宽高在 SOFn，精度后紧跟高、宽）。"""
    app0 = b"JFIF\x00\x01\x01\x00" + struct.pack(">HH", 1, 1) + b"\x00\x00"
    sof = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    return (
        b"\xff\xd8"
        + b"\xff\xe0" + struct.pack(">H", 2 + len(app0)) + app0
        + b"\xff\xc0" + struct.pack(">H", 2 + len(sof)) + sof
        + b"\xff\xd9"
    )


def webp_bytes(width: int, height: int, kind: str = "VP8X") -> bytes:
    """WebP 头部：``VP8X``（扩展）/ ``VP8L``（无损）/ ``VP8``（有损）。"""
    if kind == "VP8X":
        payload = b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(
            3, "little"
        )
        fourcc = b"VP8X"
    elif kind == "VP8L":
        bits = (width - 1) | ((height - 1) << 14)
        payload = b"\x2f" + bits.to_bytes(4, "little")
        fourcc = b"VP8L"
    elif kind == "VP8":
        payload = b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", width, height)
        fourcc = b"VP8 "
    else:
        raise ValueError(f"未知的 WebP 类型：{kind}")
    body = fourcc + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body
