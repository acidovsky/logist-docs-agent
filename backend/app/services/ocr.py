"""Распознавание текста из документов: OCR изображений/PDF и текст Word."""

import io
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytesseract
from PIL import Image, ImageFilter, ImageOps

from .doc_signals import signal_score
from .doc_text import (
    extract_doc_images,
    extract_doc_text,
    extract_docx_images,
    extract_docx_text,
)

logger = logging.getLogger(__name__)

TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

OCR_LANG = "rus+eng"
PDF_DPI = 300

RASTER_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
WORD_SUFFIXES = {".doc", ".docx"}

# Порог текстового слоя страницы PDF, при котором страница считается
# цифровой (иначе её содержимое — скан, нужен OCR).
PDF_PAGE_TEXT_MIN = 80
# Картинка на текстовой странице PDF, занимающая от 15% до 95% площади, —
# кандидат на вложенный скан (паспорт/СТС в договоре); фон 100% и мелкие
# печати/логотипы пропускаем.
PDF_EMBEDDED_IMAGE_MIN_SHARE = 0.15
PDF_EMBEDDED_IMAGE_MAX_SHARE = 0.95
# Минимальный размер картинки из Word, чтобы OCR-ить её как скан
# (логотипы и иконки меньше).
WORD_IMAGE_MIN_SIDE = 300
# Длинный номер документа (паспорт/ВУ/ИНН/СТС) в OCR вложенной картинки.
_DOCUMENT_NUMBER_RE = re.compile(r"\d[\d\s\-]{9,}\d")

# Tesseract быстрее и точнее на разумном размере страницы: огромные фото
# (3000–5000 px) уменьшаем до OCR_MAX_SIDE, слишком мелкие — увеличиваем.
OCR_MAX_SIDE = 2400
OCR_MIN_SIDE = 1400
# Увеличение ×2 полезно только для небольших изображений.
OCR_ENLARGE_MAX_SIDE = 1700


def _clean_text(text: str) -> str:
    """Привести служебные символы к читаемому виду."""
    text = text.replace("\xa0", " ").replace("\r", "\n").replace("\x07", "\t")
    return "".join(
        char for char in text
        if char in "\n\t" or ord(char) >= 32
    ).strip()


def _ocr_pass(image: Image.Image, config: str | None = None) -> dict[str, Any]:
    """Один проход Tesseract: текст, средняя уверенность и качество слов."""
    data = pytesseract.image_to_data(
        image,
        lang=OCR_LANG,
        config=config or "",
        output_type=pytesseract.Output.DICT,
    )
    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []
    for index, word in enumerate(data.get("text", [])):
        token = str(word).strip()
        if not token:
            continue
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError, IndexError):
            continue
        if confidence <= 0:
            continue
        confidences.append(confidence)
        key = (
            int(data["block_num"][index]),
            int(data["par_num"][index]),
            int(data["line_num"][index]),
        )
        lines.setdefault(key, []).append(token)

    text = _clean_text("\n".join(" ".join(words) for words in lines.values()))
    mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0
    letters = sum(char.isalnum() for char in text)
    letter_share = letters / len(text) if text else 0.0
    # Уверенность и доля «настоящих» символов отсекают мусор, которого
    # часто много на слабых сканах. Признаки документа имеют важный вес.
    score = signal_score(text) * 100 + mean_confidence + letter_share * 30
    score += min(len(text), 1000) / 50
    # Полный «серия номер» на лицевой стороне важнее одной бинаризации:
    # проход, срезавший нижнюю часть ВУ, использовать нельзя.
    score += _dl_quality_bonus(text)
    if _is_title_only(text):
        score -= 50.0
    return {
        "text": text,
        "confidence": mean_confidence,
        "score": score,
        "signals": signal_score(text),
    }


def _crop_to_content(gray: Image.Image, threshold: int = 200) -> Image.Image:
    """Обрезать пустые поля, если документ занимает небольшую часть листа."""
    mask = gray.point(lambda value: 255 if value < threshold else 0)
    box = mask.getbbox()
    if not box:
        return gray
    width, height = gray.size
    if (box[2] - box[0]) * (box[3] - box[1]) > width * height * 0.9:
        return gray  # почти весь лист занят — обрезка ничего не даст
    margin = int(min(width, height) * 0.02)
    return gray.crop(
        (
            max(0, box[0] - margin),
            max(0, box[1] - margin),
            min(width, box[2] + margin),
            min(height, box[3] + margin),
        )
    )


# Полный номер ВУ (серия + номер) крупно на лицевой стороне; у паспортов
# такой же формат у серии и номера, поэтому вес даём общий для документов.
# Серия может читаться без пробела между парами: «5221 386478».
_DL_FULL_NUMBER_RE = re.compile(r"(?<!\d)\d{2}(?:\s*\d{2})?[\s\-]+\d{6}(?!\d)")
# Фраза «ВОДИТЕЛЬСКОЕ УДОСТОВЕРЕНИЕ» в бинаризации может быть единственным
# словом на странице (остальной текст срезан) — такой проход не должен
# выигрывать только за счёт сигнала и средней уверенности.
_DL_TITLE_ONLY = {"водительское удостоверение"}


def _dl_quality_bonus(text: str) -> float:
    """Бонус проходу, в котором виден полный номер ВУ/паспорта."""
    if _DL_FULL_NUMBER_RE.search(text):
        return 30.0
    return 0.0


def _is_title_only(text: str) -> bool:
    return text.strip().casefold() in _DL_TITLE_ONLY


def _ocr_image(image: Image.Image) -> str:
    """Распознать страницу, выбирая лучший проход по качеству текста.

    Сканы часто бывают низкоконтрастными: обычный проход Tesseract даёт
    пустоту или мусор. Дополнительно пробуются бинаризация, обрезка пустых
    полей, PSM 6/11/12, поворот и зеркало. Лучшим считается проход с
    высокой уверенностью и признаками документа, а не просто самый длинный.
    """
    # Телефонные фото часто сохранены с поворотом в EXIF или сняты боком:
    # без выравнивания Tesseract видит только мусор.
    base = ImageOps.exif_transpose(image).convert("RGB")
    # Нормализуем размер: гигантские фото (3000–5000 px) Tesseract
    # обрабатывает минутами, а при увеличении ×2 — ещё медленнее.
    longest = max(base.size)
    if longest > OCR_MAX_SIDE:
        scale = OCR_MAX_SIDE / longest
        base = base.resize(
            (
                max(1, round(base.width * scale)),
                max(1, round(base.height * scale)),
            ),
            Image.Resampling.LANCZOS,
        )
    elif longest < OCR_MIN_SIDE:
        scale = OCR_MIN_SIDE / longest
        base = base.resize(
            (
                max(1, round(base.width * scale)),
                max(1, round(base.height * scale)),
            ),
            Image.Resampling.LANCZOS,
        )
    gray = ImageOps.grayscale(base)
    contrast = ImageOps.autocontrast(gray)

    first = _ocr_pass(base)
    if first["signals"] == 0 and len(first["text"]) >= 1000 and first["confidence"] >= 60:
        return first["text"]  # обычный длинный текст — дополнительные проходы не нужны
    # Первый проход уже надёжный: дополнительные варианты ничего не улучшат.
    if (
        first["signals"] >= 9
        and first["confidence"] >= 55
        and len(first["text"]) >= 120
    ):
        return first["text"]

    binary_140 = gray.point(lambda value: 255 if value > 140 else 0)
    cropped = _crop_to_content(gray)
    if cropped.size != gray.size:
        binary_140 = cropped.point(lambda value: 255 if value > 140 else 0)

    # Ограниченный набор проходов (раньше было 27): основные исправления
    # дают контраст/бинаризация и PSM 6, а перебор всех поворотов и
    # масштабов занимал десятки секунд на слабых сканах.
    variants: list[tuple[str, Image.Image, str | None]] = [
        ("base", base, None),
        ("contrast", contrast, None),
        ("thr140", binary_140, None),
        ("thr140_psm6", binary_140, "--psm 6"),
        ("thr140_psm11", binary_140, "--psm 11"),
        ("psm6", base, "--psm 6"),
        ("psm11", base, "--psm 11"),
        ("rot90_psm6", base.rotate(-90, expand=True), "--psm 6"),
        ("rot270_psm6", base.rotate(90, expand=True), "--psm 6"),
        ("rot90_psm11", base.rotate(-90, expand=True), "--psm 11"),
        ("rot270_psm11", base.rotate(90, expand=True), "--psm 11"),
        ("mirror", ImageOps.mirror(base), None),
    ]
    if longest <= OCR_ENLARGE_MAX_SIDE:
        enlarged_gray = contrast.resize(
            (contrast.width * 2, contrast.height * 2)
        ).filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=3))
        variants.append(("up2x_gray_psm6", enlarged_gray, "--psm 6"))
        variants.append(("up2x_gray_psm11", enlarged_gray, "--psm 11"))

    # Tesseract запускается отдельными процессами, поэтому проходы можно
    # выполнять параллельно: на слабых сканах вместо минут ожидания —
    # несколько секунд. Порядок вариантов сохраняем для стабильного выбора.
    rest = variants[1:]
    max_workers = min(3, os.cpu_count() or 1)
    results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {
            pool.submit(_ocr_pass, variant, config): label
            for label, variant, config in rest
        }
        for future, label in future_map.items():
            try:
                results[label] = future.result()
            except Exception:
                logger.warning("Проход OCR %s не удался", label, exc_info=True)

    candidates: list[tuple[str, dict[str, Any]]] = [("base", first)] + [
        (label, results[label]) for label, _v, _c in rest if label in results
    ]
    # Длинные «мусорные» проходы с низкой уверенностью не смешиваем с
    # полезным текстом (на увеличении Tesseract часто выдаёт шум).
    usable = [
        (label, res)
        for label, res in candidates
        if not (len(res["text"]) > 1500 and res["confidence"] < 45)
    ] or candidates
    best_label, best = max(usable, key=lambda item: item[1]["score"])
    chosen: list[tuple[str, str]] = [(best_label, best["text"])]
    chosen_lines = {
        line.strip().casefold()
        for line in best["text"].splitlines()
        if line.strip()
    }

    def _fresh_part(text: str) -> str:
        return "\n".join(
            line
            for line in text.splitlines()
            if line.strip() and line.strip().casefold() not in chosen_lines
        )

    def _digit_weight(text: str) -> int:
        return sum(len(match) for match in re.findall(r"\d{4,}", text))

    def _cyrillic_weight(text: str) -> int:
        return len(re.findall(r"[А-Яа-яЁё]{2,}", text))

    # Один проход редко даёт всё: на фото паспорта один распознаёт ФИО,
    # другой — серию/номер. Добавляем только качественные проходы
    # (уверенность ≥ 55, без длинного мусора) с новыми цифрами или
    # кириллическими словами.
    for weight in (_digit_weight, _cyrillic_weight):
        extra_label = ""
        extra_text = ""
        extra_key = (0, 0.0)
        for label, res in usable:
            if label == best_label or not res["text"].strip():
                continue
            if res["confidence"] < 55 or len(res["text"]) > 600:
                continue
            fresh = _fresh_part(res["text"])
            key = (weight(fresh), res["confidence"])
            if key > extra_key:
                extra_key = key
                extra_label, extra_text = label, res["text"]
        if extra_label and extra_key[0] > 0:
            chosen.append((extra_label, extra_text))
            chosen_lines.update(
                line.strip().casefold()
                for line in extra_text.splitlines()
                if line.strip()
            )

    merged_lines: list[str] = []
    seen: set[str] = set()
    for _label, text in chosen:
        for line in text.splitlines():
            key = line.strip().casefold()
            if not key or key in seen:
                continue
            seen.add(key)
            merged_lines.append(line)
    merged = "\n".join(merged_lines)
    logger.info(
        "OCR: проходы %s, длина %s, уверенность %.1f",
        [label for label, _text in chosen],
        len(merged),
        best["confidence"],
    )
    return merged


def _pdf_pages(file_path: Path) -> list[Image.Image]:
    """Развернуть страницы PDF в изображения для OCR.

    Primary path — PyMuPDF: он рендерит страницы сам и не требует poppler.
    Если PyMuPDF недоступен, используется pdf2image.
    """
    try:
        import pymupdf

        pages: list[Image.Image] = []
        with pymupdf.open(str(file_path)) as document:
            for page in document:
                pixmap = page.get_pixmap(dpi=PDF_DPI)
                image = Image.frombytes(
                    "RGB", (pixmap.width, pixmap.height), pixmap.samples
                )
                pages.append(image)
        return pages
    except ImportError:
        from pdf2image import convert_from_path

        return convert_from_path(str(file_path), dpi=PDF_DPI)


def _ocr_image_bytes(data: bytes) -> str:
    """OCR картинки из байтов; битые/неподдерживаемые — пустая строка."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            return _ocr_image(image.convert("RGB"))
    except Exception:  # noqa: BLE001 — одна картинка не должна валить документ
        return ""


def _pdf_largest_page_image(document: Any, page: Any) -> bytes | None:
    """Байты самой большой встроенной картинки страницы (скан/фото)."""
    try:
        images = page.get_images(full=True)
    except Exception:  # noqa: BLE001
        return None
    if not images:
        return None
    # На странице может быть несколько картинок (логотип и сам документ) —
    # берём самую большую.
    largest = max(images, key=lambda item: item[2] * item[3])
    try:
        raw = document.extract_image(largest[0])
    except Exception:  # noqa: BLE001
        return None
    return raw.get("image")


def _pdf_page_images(document: Any, page: Any) -> list[bytes]:
    """Крупные вложенные картинки на странице (доля площади 15–95%)."""
    try:
        page_area = float(page.rect.width * page.rect.height)
        infos = page.get_image_info(xrefs=True)
    except Exception:  # noqa: BLE001
        return []
    if page_area <= 0:
        return []
    result: list[bytes] = []
    for info in infos:
        xref = info.get("xref") or 0
        bbox = info.get("bbox")
        if not xref or not bbox:
            continue
        share = (
            max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1]) / page_area
        )
        if not (
            PDF_EMBEDDED_IMAGE_MIN_SHARE <= share <= PDF_EMBEDDED_IMAGE_MAX_SHARE
        ):
            continue
        try:
            raw = document.extract_image(xref)
        except Exception:  # noqa: BLE001
            continue
        data = raw.get("image")
        if data:
            result.append(data)
    return result


def _has_new_document_number(image_text: str, page_text: str) -> bool:
    """Есть ли в OCR картинки длинный номер, которого нет в тексте страницы.

    Так вложенное фото паспорта/СТС/ВУ в договоре отличается от подложки,
    дублирующей текст страницы (её OCR только добавляет ошибки).
    """
    page_digits = {
        re.sub(r"\D", "", match.group(0))
        for match in _DOCUMENT_NUMBER_RE.finditer(page_text)
    }
    page_digits = {value for value in page_digits if len(value) >= 10}
    for match in _DOCUMENT_NUMBER_RE.finditer(image_text):
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) < 10:
            continue
        if not any(
            digits == existing or digits in existing or existing in digits
            for existing in page_digits
        ):
            return True
    return False


def _extract_pdf_text(file_path: Path) -> str:
    """Текст PDF постранично: текстовый слой или OCR страницы-скана.

    В одном PDF могут сочетаться цифровые страницы и сканы (фото паспорта,
    СТС, договора); каждую страницу разбираем отдельно, чтобы текст соседней
    страницы не «прятал» скан. На текстовой странице крупные вложенные
    картинки тоже OCR-ятся, но добавляются, только если дают новый номер
    документа.
    """
    import pymupdf

    parts: list[str] = []
    with pymupdf.open(str(file_path)) as document:
        for page in document:
            page_text = _clean_text(page.get_text() or "")
            if len(page_text) >= PDF_PAGE_TEXT_MIN:
                parts.append(page_text)
                for data in _pdf_page_images(document, page):
                    image_text = _clean_text(_ocr_image_bytes(data))
                    if image_text and _has_new_document_number(
                        image_text, page_text
                    ):
                        parts.append(image_text)
                continue
            # Страница без текстового слоя — скан: OCR встроенной картинки
            # (крупнейшей), а если её нет — рендер страницы.
            scan = _pdf_largest_page_image(document, page)
            if scan:
                page_ocr = _ocr_image_bytes(scan)
            else:
                try:
                    pixmap = page.get_pixmap(dpi=PDF_DPI)
                    image = Image.frombytes(
                        "RGB", (pixmap.width, pixmap.height), pixmap.samples
                    )
                    page_ocr = _ocr_image(image)
                except Exception:  # noqa: BLE001
                    page_ocr = ""
            if page_ocr:
                parts.append(_clean_text(page_ocr))
    return "\n".join(part for part in parts if part)


def _append_word_image_text(text: str, images: list[bytes]) -> str:
    """Добавить к тексту Word OCR крупных встроенных картинок (сканов)."""
    parts = [text] if text.strip() else []
    for data in images:
        try:
            with Image.open(io.BytesIO(data)) as image:
                if (
                    image.width < WORD_IMAGE_MIN_SIDE
                    or image.height < WORD_IMAGE_MIN_SIDE
                ):
                    continue  # логотип/иконка
                ocr_text = _ocr_image(image.convert("RGB"))
        except Exception:  # noqa: BLE001
            continue
        if ocr_text:
            parts.append(ocr_text)
    return "\n".join(parts)


def extract_text(file_path: Path) -> str:
    """Извлечь текст из изображения, PDF или файла Word.

    PDF разбирается постранично: где есть текстовый слой — берётся он,
    страницы-сканы и крупные вложенные картинки OCR-ятся. В Word (.docx и
    .doc) к тексту добавляется OCR крупных встроенных картинок — внутри
    документа тоже могут лежать сканы паспорта/СТС/ВУ. Изображения
    распознаются адаптивно: несколько проходов, лучший по качеству текста.
    """
    suffix = file_path.suffix.lower()

    if suffix in RASTER_SUFFIXES:
        with Image.open(file_path) as image:
            text = _ocr_image(image.convert("RGB"))
    elif suffix == ".pdf":
        try:
            text = _extract_pdf_text(file_path)
        except Exception:
            logger.warning(
                "Не удалось разобрать PDF постранично, рендерим страницы",
                exc_info=True,
            )
            try:
                rendered_pages = _pdf_pages(file_path)
                text = "\n".join(_ocr_image(page) for page in rendered_pages)
            except Exception:
                logger.warning("Не удалось рендерить страницы PDF", exc_info=True)
                text = ""
    elif suffix == ".docx":
        text = _append_word_image_text(
            extract_docx_text(file_path), extract_docx_images(file_path)
        )
    elif suffix == ".doc":
        text = _append_word_image_text(
            extract_doc_text(file_path), extract_doc_images(file_path)
        )
    else:
        raise ValueError(f"Неподдерживаемый формат: {suffix}")

    text = _clean_text(text)
    logger.info("Текст извлечён из %s, длина %s", file_path.name, len(text))
    return text
