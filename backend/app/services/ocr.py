"""Распознавание текста из документов: OCR изображений/PDF и текст Word."""

import logging
import re
from pathlib import Path
from typing import Any

import pytesseract
from PIL import Image, ImageFilter, ImageOps

from .doc_signals import signal_score
from .doc_text import extract_doc_text, extract_docx_text

logger = logging.getLogger(__name__)

TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

OCR_LANG = "rus+eng"
PDF_DPI = 300

RASTER_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
WORD_SUFFIXES = {".doc", ".docx"}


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
    gray = ImageOps.grayscale(base)
    contrast = ImageOps.autocontrast(gray)

    first = _ocr_pass(base)
    if first["signals"] == 0 and len(first["text"]) >= 1000 and first["confidence"] >= 60:
        return first["text"]  # обычный длинный текст — дополнительные проходы не нужны

    binary: dict[int, Image.Image] = {
        threshold: gray.point(lambda value, t=threshold: 255 if value > t else 0)
        for threshold in (120, 140, 160)
    }
    cropped = _crop_to_content(gray)
    if cropped is not binary[140] and cropped.size != gray.size:
        binary_crop = cropped.point(lambda value: 255 if value > 140 else 0)
        binary[140] = binary_crop
    enlarged = binary[140].resize(
        (binary[140].width * 2, binary[140].height * 2)
    ).filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=3))
    # Крупное серое изображение без бинаризации: на цветных фото документов
    # (СТС, паспорт) бинаризация часто съедает тонкий шрифт.
    enlarged_gray = contrast.resize((contrast.width * 2, contrast.height * 2)).filter(
        ImageFilter.UnsharpMask(radius=2, percent=120, threshold=3)
    )

    variants = (
        ("base", base, None),
        ("contrast", contrast, None),
        ("thr120", binary[120], None),
        ("thr140", binary[140], None),
        ("thr160", binary[160], None),
        ("thr140_psm6", binary[140], "--psm 6"),
        ("thr140_psm11", binary[140], "--psm 11"),
        ("thr160_psm6", binary[160], "--psm 6"),
        ("thr160_psm11", binary[160], "--psm 11"),
        ("up2x_psm6", enlarged, "--psm 6"),
        ("up2x_psm11", enlarged, "--psm 11"),
        ("up2x_gray_psm6", enlarged_gray, "--psm 6"),
        ("up2x_gray_psm11", enlarged_gray, "--psm 11"),
        ("psm6", base, "--psm 6"),
        ("psm11", base, "--psm 11"),
        ("rot90", base.rotate(-90, expand=True), None),
        ("rot270", base.rotate(90, expand=True), None),
        ("rot90_psm6", base.rotate(-90, expand=True), "--psm 6"),
        ("rot270_psm6", base.rotate(90, expand=True), "--psm 6"),
        ("rot90_psm11", base.rotate(-90, expand=True), "--psm 11"),
        ("rot270_psm11", base.rotate(90, expand=True), "--psm 11"),
        ("up2x_gray_rot90_psm6", enlarged_gray.rotate(-90, expand=True), "--psm 6"),
        ("up2x_gray_rot270_psm6", enlarged_gray.rotate(90, expand=True), "--psm 6"),
        ("up2x_gray_rot90_psm11", enlarged_gray.rotate(-90, expand=True), "--psm 11"),
        ("up2x_gray_rot270_psm11", enlarged_gray.rotate(90, expand=True), "--psm 11"),
        ("rot180", base.rotate(180, expand=True), None),
        ("mirror", ImageOps.mirror(base), None),
    )

    best = first
    best_label = "base"
    for label, variant, config in variants[1:]:
        try:
            result = _ocr_pass(variant, config)
        except Exception:
            logger.warning("Проход OCR %s не удался", label, exc_info=True)
            continue
        if result["score"] > best["score"]:
            best, best_label = result, label
        # Не останавливаемся на проходе без полного «серия номер», если
        # текущий лучший его не содержит (например, срезана нижняя часть ВУ).
        if (
            best["signals"] >= 9
            and best["confidence"] >= 55
            and len(best["text"]) >= 120
            and (_DL_FULL_NUMBER_RE.search(best["text"]) or _DL_FULL_NUMBER_RE.search(first["text"]) is None)
        ):
            break

    logger.info(
        "OCR: выбран проход %s, длина %s, уверенность %.1f",
        best_label,
        len(best["text"]),
        best["confidence"],
    )
    return best["text"]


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


def _pdf_embedded_images(file_path: Path) -> list[Image.Image]:
    """Достать встроенные изображения PDF без пересэмплирования."""
    import io

    import pymupdf

    pages: list[Image.Image] = []
    with pymupdf.open(str(file_path)) as document:
        for page in document:
            images = page.get_images(full=True)
            if not images:
                continue
            # На странице может несколько изображений (например, логотип и
            # сам документ) — берём largest, а не первый попавшийся.
            xref = max(images, key=lambda item: item[2] * item[3])[0]
            raw = document.extract_image(xref)
            with Image.open(io.BytesIO(raw["image"])) as embedded:
                pages.append(embedded.convert("RGB"))
    return pages


def extract_text(file_path: Path) -> str:
    """Извлечь текст из изображения, PDF или файла Word.

    Для PDF со сканами страницы сначала рендерятся в изображения —
    встроенного текстового слоя у таких файлов нет. У Word текст берётся
    напрямую из XML (.docx) или piece table OLE2 (.doc), без OCR.
    Изображения распознаются адаптивно: несколько проходов, лучший по
    качеству текста (в том числе вторые страницы паспорта/СТС/ВУ).
    """
    suffix = file_path.suffix.lower()

    if suffix in RASTER_SUFFIXES:
        with Image.open(file_path) as image:
            text = _ocr_image(image.convert("RGB"))
    elif suffix == ".pdf":
        try:
            embedded_pages = _pdf_embedded_images(file_path)
        except Exception:
            logger.warning("Не удалось извлечь встроенные изображения, рендерим страницы", exc_info=True)
            embedded_pages = []
        embedded_text = (
            "\n".join(_ocr_image(page) for page in embedded_pages)
            if embedded_pages
            else ""
        )
        # Встроенное изображение обычно лучше для слабых сканов удостоверений,
        # но на длинных документах даёт только часть страницы. Если текста
        # мало и признаков типа почти нет, пробуем рендер страниц и берём
        # более содержательный результат.
        if embedded_text and signal_score(embedded_text) >= 12 and len(embedded_text) >= 800 * max(1, len(embedded_pages)):
            text = embedded_text
        else:
            try:
                rendered_pages = _pdf_pages(file_path)
                rendered_text = "\n".join(
                    _ocr_image(page) for page in rendered_pages
                )
            except Exception:
                logger.warning("Не удалось рендерить страницы PDF", exc_info=True)
                rendered_text = ""
            text = max(
                (embedded_text, rendered_text),
                key=lambda value: signal_score(value) * 10 + min(len(value), 5000) / 10,
            )
    elif suffix == ".docx":
        text = extract_docx_text(file_path)
    elif suffix == ".doc":
        text = extract_doc_text(file_path)
    else:
        raise ValueError(f"Неподдерживаемый формат: {suffix}")

    text = _clean_text(text)
    logger.info("Текст извлечён из %s, длина %s", file_path.name, len(text))
    return text
