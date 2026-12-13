"""utils/image_size 单元测试（原生图片格式识别与尺寸读取）。

守的是**解析器自身的正确性**，不依赖 Pillow（产品已彻底移除该依赖）：

- 魔数识别：png / jpeg / gif / bmp / dib / webp，认不出的一律 None；
- 各格式宽高：PNG IHDR、GIF 逻辑屏幕描述符、JPEG SOFn、BMP/DIB 头、WebP 三种块；
- 截断 / 垃圾数据不抛异常，返回 None；
- 粘贴落盘：原样返回字节 + 正确扩展名，DIB 补 BMP 文件头；
- 读取入口：本地文件只读头部，URL 头部不足时整读兜底。
"""

from __future__ import annotations

import struct

import pytest

from cs_markdown_editor.utils.image_size import (
    clipboard_image,
    image_format,
    image_size,
    read_image_size,
)
from tests._image_bytes import (
    bmp_bytes,
    dib_bytes,
    gif_bytes,
    jpeg_bytes,
    png_bytes,
    webp_bytes,
)


# ---------------- 格式识别 ----------------
@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (png_bytes(4, 3), "png"),
        (jpeg_bytes(4, 3), "jpeg"),
        (gif_bytes(4, 3), "gif"),
        (bmp_bytes(4, 3), "bmp"),
        (dib_bytes(4, 3), "dib"),
        (webp_bytes(4, 3), "webp"),
    ],
)
def test_image_format_recognizes_each_kind(data: bytes, expected: str):
    assert image_format(data) == expected


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not-an-image",
        b"<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'/>",
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 8,  # PNG 签名后没有 IHDR
        struct.pack("<I", 40) + b"\x00" * 12,  # 头尺寸像 DIB，但字段不合理
    ],
)
def test_image_format_rejects_unknown(data: bytes):
    assert image_format(data) is None


def test_image_format_accepts_gif87a():
    assert image_format(b"GIF87a" + struct.pack("<HH", 7, 9)) == "gif"


# ---------------- 尺寸解析 ----------------
@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (png_bytes(100, 80), (100, 80)),
        (jpeg_bytes(100, 80), (100, 80)),
        (gif_bytes(100, 80), (100, 80)),
        (bmp_bytes(100, 80), (100, 80)),
        (dib_bytes(100, 80), (100, 80)),
        (webp_bytes(100, 80), (100, 80)),
        (webp_bytes(100, 80, "VP8L"), (100, 80)),
        (webp_bytes(100, 80, "VP8"), (100, 80)),
        (png_bytes(1, 1), (1, 1)),
        (png_bytes(3000, 2000), (3000, 2000)),
    ],
)
def test_image_size_reads_width_height(data: bytes, expected: tuple[int, int]):
    assert image_size(data) == expected


def test_image_size_handles_top_down_bmp():
    """负高度表示自上而下存储，宽高取绝对值（与 Pillow 一致）。"""
    dib = struct.pack("<IiiHHIIiiII", 40, 64, -32, 1, 24, 0, 0, 2835, 2835, 0, 0)
    data = b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, 14 + len(dib)) + dib
    assert image_size(data) == (64, 32)


def test_image_size_reads_bitmapcore_header():
    """BITMAPCOREHEADER（12 字节）：宽高是 2 字节无符号。"""
    dib = struct.pack("<IHHHH", 12, 20, 10, 1, 24)
    assert image_size(dib) == (20, 10)


@pytest.mark.parametrize("cut", [1, 8, 16, 23])
def test_image_size_truncated_png_returns_none(cut: int):
    """头部被截断（下载只拿到一部分）→ None，不抛异常。"""
    assert image_size(png_bytes(10, 8)[:cut]) is None


def test_image_size_truncated_jpeg_returns_none():
    assert image_size(jpeg_bytes(10, 8)[:12]) is None


def test_image_size_unknown_webp_chunk_returns_none():
    data = b"RIFF" + struct.pack("<I", 12) + b"WEBP" + b"XXXX" + struct.pack("<I", 0)
    assert image_format(data) == "webp"  # 容器认得出
    assert image_size(data) is None  # 但没有可读的尺寸块


# ---------------- 粘贴落盘 ----------------
@pytest.mark.parametrize(
    ("data", "ext"),
    [
        (png_bytes(10, 8), ".png"),
        (jpeg_bytes(10, 8), ".jpg"),
        (gif_bytes(10, 8), ".gif"),
        (bmp_bytes(10, 8), ".bmp"),
        (webp_bytes(10, 8), ".webp"),
    ],
)
def test_clipboard_image_keeps_bytes_untouched(data: bytes, ext: str):
    """不解码、不重编码：字节与格式都原样保留。"""
    payload, got_ext = clipboard_image(data)
    assert payload == data
    assert got_ext == ext


def test_clipboard_image_prepends_bmp_file_header_for_dib():
    dib = dib_bytes(10, 8)
    payload, ext = clipboard_image(dib)
    assert ext == ".bmp"
    assert payload.startswith(b"BM")
    assert payload[14:] == dib  # DIB 原样保留在文件头之后
    assert image_size(payload) == (10, 8)  # 补头后可直接读尺寸
    # 像素数据偏移 = 14 + 头 40 + 调色板 0
    assert struct.unpack_from("<I", payload, 10)[0] == 54


def test_clipboard_image_rejects_invalid_data():
    assert clipboard_image(b"not-an-image-bytes") is None


# ---------------- 读取入口 ----------------
def test_read_image_size_local_file(tmp_path):
    p = tmp_path / "a.png"
    p.write_bytes(png_bytes(120, 60))
    assert read_image_size(str(p)) == (120, 60)


def test_read_image_size_missing_file_returns_none(tmp_path):
    assert read_image_size(str(tmp_path / "nope.png")) is None


def test_read_image_size_garbage_file_returns_none(tmp_path):
    p = tmp_path / "a.png"
    p.write_bytes(b"definitely not a png")
    assert read_image_size(str(p)) is None


class _FakeResponse:
    """最小 urlopen 替身：记录读了多少字节，用于验证「只读头部」。"""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self.read_bytes = 0

    def read(self, n: int = -1) -> bytes:
        if n < 0:
            chunk = self._data[self.read_bytes :]
        else:
            chunk = self._data[self.read_bytes : self.read_bytes + n]
        self.read_bytes += len(chunk)
        return chunk

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def test_read_image_size_url_reads_head_only(monkeypatch):
    """大图只读头部：不再整张下载。"""
    from cs_markdown_editor.utils import image_size as mod

    data = png_bytes(10, 8) + b"\x00" * (300 * 1024)
    resp = _FakeResponse(data)
    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda url, timeout=None: resp)

    assert read_image_size("https://example.com/a.png") == (10, 8)
    assert resp.read_bytes <= mod._HEAD_BYTES


def test_read_image_size_url_falls_back_to_full_read(monkeypatch):
    """头部超大（SOF 在 64KB 之外）→ 整读兜底仍能拿到尺寸。

    JPEG 单段长度上限 65535，所以用多段 APP1 把 SOF 顶到头部窗口之外。
    """
    from cs_markdown_editor.utils import image_size as mod

    filler = b"\x00" * (60 * 1024)
    padding = (b"\xff\xe1" + struct.pack(">H", 2 + len(filler)) + filler) * 3
    data = b"\xff\xd8" + padding + jpeg_bytes(30, 20)[2:]
    resp = _FakeResponse(data)
    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda url, timeout=None: resp)

    assert read_image_size("https://example.com/a.jpg") == (30, 20)
    assert resp.read_bytes == len(data)


def test_read_image_size_url_error_returns_none(monkeypatch):
    from cs_markdown_editor.utils import image_size as mod

    def _boom(url, timeout=None):
        raise OSError("网络不通")

    monkeypatch.setattr(mod.urllib.request, "urlopen", _boom)
    assert read_image_size("https://example.com/a.png") is None
