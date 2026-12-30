"""Извлечение текста из файлов Word (.docx и legacy .doc).

.docx — обычный ZIP с XML, читается стандартной библиотекой.
.doc  — составной OLE2-файл; текст лежит в потоке WordDocument и разбирается
через таблицу кусков (piece table) из потока 0Table/1Table.
"""

import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

# Картинки, которые Word умеет отдавать как обычные растровые файлы
# (EMF/WMF без дополнительных плагинов Pillow не открывает).
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif", ".webp"}
_JPEG_START = b"\xff\xd8\xff"
_PNG_START = b"\x89PNG\r\n\x1a\n"
_PNG_END = b"IEND\xaeB`\x82"

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DOCX_PARTS = (
    "word/document.xml",
    "word/footnotes.xml",
    "word/endnotes.xml",
    "word/header1.xml",
    "word/header2.xml",
    "word/footer1.xml",
    "word/footer2.xml",
)


def extract_docx_text(file_path: Path) -> str:
    """Достать абзацы из .docx, включая сноски и колонтитулы."""
    lines: list[str] = []
    with zipfile.ZipFile(file_path) as archive:
        names = set(archive.namelist())
        parts = [name for name in DOCX_PARTS if name in names]
        parts += [
            name for name in sorted(names)
            if (name.startswith("word/header") or name.startswith("word/footer"))
            and name.endswith(".xml") and name not in parts
        ]
        for part in parts:
            root = ET.fromstring(archive.read(part))
            for paragraph in root.iter(W_NS + "p"):
                line = "".join(node.text or "" for node in paragraph.iter(W_NS + "t"))
                if line.strip():
                    lines.append(line)
    return "\n".join(lines)


def extract_docx_images(file_path: Path) -> list[bytes]:
    """Достать растровые картинки из .docx (word/media).

    В Word-документ часто вставляют сканы паспорта, СТС или ВУ — их нужно
    распознать отдельно, даже если рядом есть текст.
    """
    images: list[bytes] = []
    with zipfile.ZipFile(file_path) as archive:
        for name in archive.namelist():
            if not name.startswith("word/media/"):
                continue
            if Path(name).suffix.lower() not in IMAGE_SUFFIXES:
                continue
            try:
                data = archive.read(name)
            except Exception:  # noqa: BLE001 — одна битая картинка не критична
                continue
            if data:
                images.append(data)
    return images


def _find_embedded_images(data: bytes) -> list[bytes]:
    """Найти в бинарном потоке .doc встроенные JPEG/PNG."""
    images: list[bytes] = []
    max_size = 30 * 1024 * 1024
    position = 0
    while True:
        jpeg_at = data.find(_JPEG_START, position)
        png_at = data.find(_PNG_START, position)
        starts = [value for value in (jpeg_at, png_at) if value >= 0]
        if not starts:
            break
        start = min(starts)
        if data.startswith(_PNG_START, start):
            end = data.find(_PNG_END, start)
            if end < 0:
                break
            end += len(_PNG_END)
        else:
            end = data.find(b"\xff\xd9", start + 3)
            if end < 0:
                break
            end += 2
        if end - start > max_size:
            position = end
            continue
        images.append(data[start:end])
        position = end
    return images


def extract_doc_images(file_path: Path) -> list[bytes]:
    """Достать встроенные картинки из legacy .doc (OLE2)."""
    import olefile  # установлен в requirements.txt

    images: list[bytes] = []
    with olefile.OleFileIO(str(file_path)) as ole:
        for entry in ole.listdir():
            name = "/".join(entry)
            lowered = name.lower()
            if lowered in ("worddocument", "data") or lowered.startswith("wordmedia"):
                try:
                    stream = ole.openstream(entry).read()
                except Exception:  # noqa: BLE001
                    continue
                images.extend(_find_embedded_images(stream))
    return images


def _piece_table(word: bytes, table: bytes) -> list[str]:
    """Разобрать piece table из FIB .doc и вернуть текстовые куски."""
    csw = struct.unpack_from("<H", word, 32)[0]
    pos = 34 + csw * 2
    cslw = struct.unpack_from("<H", word, pos)[0]
    pos += 2 + cslw * 4
    cb_rg_fc_lcb = struct.unpack_from("<H", word, pos)[0]
    pos += 2

    if cb_rg_fc_lcb <= 33:
        raise ValueError("В FIB нет описателя CLX")
    fc_clx, lcb_clx = struct.unpack_from("<II", word, pos + 33 * 8)
    if lcb_clx == 0 or fc_clx + lcb_clx > len(table):
        # Резервный путь для старых версий FIB.
        fc_clx, lcb_clx = struct.unpack_from("<II", word, 0x01A2)
    clx = table[fc_clx:fc_clx + lcb_clx]

    # В начале CLX могут идти таблицы форматирования (Prc, байт 0x01).
    offset = 0
    while offset < len(clx) and clx[offset] == 0x01:
        cb = struct.unpack_from("<H", clx, offset + 1)[0]
        offset += 3 + cb
    if offset >= len(clx) or clx[offset] != 0x02:
        raise ValueError("В CLX не найден Pcdt")
    lcb_plc = struct.unpack_from("<I", clx, offset + 1)[0]
    plc = clx[offset + 5:offset + 5 + lcb_plc]
    if len(plc) < 4:
        raise ValueError("Пустая piece table")

    pieces = (len(plc) - 4) // 12
    if pieces <= 0 or 4 * (pieces + 1) + 8 * pieces > len(plc):
        raise ValueError("Корректная piece table не собралась")

    cps = struct.unpack_from("<" + "I" * (pieces + 1), plc, 0)
    pcd_start = 4 * (pieces + 1)
    chunks: list[str] = []
    for index in range(pieces):
        fc = struct.unpack_from("<I", plc, pcd_start + index * 8 + 2)[0]
        compressed = bool(fc & 0x40000000)
        position = fc & 0x3FFFFFFF
        count = cps[index + 1] - cps[index]
        if count <= 0:
            continue
        if compressed:
            raw = word[position // 2:position // 2 + count]
            chunks.append(raw.decode("cp1252", errors="replace"))
        else:
            raw = word[position:position + count * 2]
            chunks.append(raw.decode("utf-16-le", errors="replace"))
    return chunks


def extract_doc_text(file_path: Path) -> str:
    """Достать текст из legacy .doc (Word 97—2003, OLE2)."""
    import olefile  # установлен в requirements.txt

    with olefile.OleFileIO(str(file_path)) as ole:
        if not ole.exists("WordDocument"):
            raise ValueError("В .doc нет потока WordDocument")
        word = ole.openstream("WordDocument").read()
        flags = struct.unpack_from("<H", word, 10)[0]
        preferred = "1Table" if flags & 0x0200 else "0Table"
        candidates = [preferred, "1Table" if preferred == "0Table" else "0Table"]
        chunks: list[str] = []
        for name in candidates:
            if not ole.exists(name):
                continue
            try:
                chunks = _piece_table(word, ole.openstream(name).read())
                if chunks:
                    break
            except (ValueError, struct.error):
                continue

    if not chunks:
        raise ValueError("Не удалось прочитать текст .doc")
    text = "".join(chunks)
    return text.replace("\r", "\n").replace("\x07", "\t").replace("\x0c", "\n")
