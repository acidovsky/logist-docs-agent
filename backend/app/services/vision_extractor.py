"""Распознавание полей бланков по изображению через DeepSeek (vision).

OCR и текстовая модель иногда не видят номер/марку на фото, хотя на бланке
поле стоит в стандартном месте. Для паспорта, ВУ и СТС отправляем картинку
(или страницы PDF) в vision-модель DeepSeek и берём оттуда недостающие поля.

Вызывается лениво: только если после OCR/LLM/шаблонов ключевое поле пустое.
Отключается переменной окружения ``DEEPSEEK_VISION=0``.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from PIL import Image

from ..field_schema import normalize_person_name
from . import field_extractor

logger = logging.getLogger(__name__)

SUPPORTED_TYPES = {"Паспорт", "ВУ", "СТС"}

_CYR_TO_LAT = str.maketrans(
    {
        "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M",
        "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T",
        "У": "Y", "Х": "X", "а": "A", "в": "B", "е": "E",
        "к": "K", "м": "M", "н": "H", "о": "O", "р": "P",
        "с": "C", "т": "T", "у": "Y", "х": "X",
    }
)
_LAT_TO_CYR_PLATE = str.maketrans(
    {
        "A": "А", "B": "В", "E": "Е", "K": "К", "M": "М",
        "H": "Н", "O": "О", "P": "Р", "C": "С", "T": "Т",
        "Y": "У", "X": "Х",
    }
)
_PLATE_RE = re.compile(r"^[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}$")
_TRAILER_PLATE_RE = re.compile(r"^[АВЕКМНОРСТУХ]{2}\d{4}\d{2,3}$")

_UNIVERSAL_PROMPT = (
    "На изображении может быть паспорт РФ, водительское удостоверение и/или "
    "свидетельство о регистрации ТС (СТС/ЭПТС), возможно несколько страниц. "
    "Верни СТРОГО JSON без пояснений и markdown: "
    '{"фио": "", "паспорт_серия_номер": "", "личный_код": "", '
    '"ву_серия_номер": "", "дата_выдачи_ву": "", '
    '"марка": "", "модель": "", "тип_тс": "", "вин": "", "госномер": "", '
    '"стс_машина": ""}. '
    "Заполни только те поля, которые реально видишь; остальные не включай. "
    "фио — Фамилия Имя Отчество полностью; паспорт_серия_номер — 4+6 цифр "
    "(например, 1804 542625); личный_код — только 10 цифр (6-2-2), не код "
    "подразделения; ву_серия_номер — 4+6 цифр (пункт 5, например 9914 310707); "
    "дата_выдачи_ву — пункт 4a (ДД.ММ.ГГГГ); марка и модель — из таблицы СТС "
    "(как написано на бланке, даже если это цифры/модель); тип_тс — например, "
    "Грузовой тягач седельный, Грузовой бортовой, Грузовой фургон, Фургон, "
    "Полуприцеп, Прицеп; вин — 17 символов; госномер — гос. рег. знак; "
    "стс_машина — серия и номер СТС (например, 99 64 088902)."
)


def enabled() -> bool:
    """Включён ли vision-разбор (переменная DEEPSEEK_VISION, по умолчанию да)."""
    return os.getenv("DEEPSEEK_VISION", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _render_images(file_path: str | Path, max_pages: int = 3) -> list[Image.Image]:
    """Картинки документа: изображение как есть или первые страницы PDF."""
    path = Path(file_path)
    if not path.is_file():
        return []
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            import pymupdf

            images: list[Image.Image] = []
            with pymupdf.open(str(path)) as document:
                for page in list(document)[:max_pages]:
                    pixmap = page.get_pixmap(dpi=150)
                    images.append(
                        Image.frombytes(
                            "RGB", (pixmap.width, pixmap.height), pixmap.samples
                        )
                    )
            return images
        except Exception:  # noqa: BLE001
            return []
    if suffix in {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}:
        try:
            with Image.open(path) as image:
                return [image.convert("RGB")]
        except Exception:  # noqa: BLE001
            return []
    return []


def _parse_json(raw: str) -> dict[str, Any]:
    """Вытащить JSON-объект из ответа модели."""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def normalize_vision_fields(data: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Привести ответ vision к полям заказа: {вкладка: {поле: значение}}."""
    drivers: dict[str, str] = {}
    vehicles: dict[str, str] = {}

    def text(key: str) -> str:
        value = data.get(key)
        if value is None:
            return ""
        return str(value).replace("\u00a0", " ").strip()

    fio = text("фио")
    if fio:
        drivers["Водитель_фио"] = normalize_person_name(fio)
    number = re.sub(r"\D", "", text("паспорт_серия_номер"))
    if len(number) >= 10:
        drivers["паспорт_серия_номер"] = f"{number[:4]} {number[4:10]}"
    personal = re.sub(r"\D", "", text("личный_код"))
    if len(personal) == 10:
        drivers["Водитель_инн"] = personal
    dl_number = re.sub(r"\D", "", text("ву_серия_номер"))
    if len(dl_number) >= 10:
        drivers["ву_серия_номер"] = (
            f"{dl_number[:2]} {dl_number[2:4]} {dl_number[4:10]}"
        )
    date = re.search(
        r"(\d{2})[.:\-/](\d{2})[.:\-/](\d{4})", text("дата_выдачи_ву")
    )
    if date:
        from .field_quality import is_valid_date

        value = f"{date.group(1)}.{date.group(2)}.{date.group(3)}"
        if is_valid_date(value):
            drivers["дата_выдачи_ву"] = value

    brand = text("марка")
    if brand and brand.casefold() not in {"отсутствует", "нет", "—", "-"}:
        brand = brand.strip(" .,:;-\"'«»")
        if len(brand) >= 2 and (
            re.search(r"[A-Za-zА-Яа-яЁё0-9]", brand)
        ):
            vehicles["марка"] = brand[:60]
    vehicle_type = text("тип_тс") or text("тип")
    if vehicle_type and re.search(r"[A-Za-zА-Яа-яЁё]", vehicle_type):
        vehicle_type = vehicle_type[:60]
        vehicles["тип_тс"] = vehicle_type
        vehicles["тип"] = vehicle_type
    vin = re.sub(r"[^A-Za-zА-Яа-я0-9]", "", text("вин")).translate(
        _CYR_TO_LAT
    ).upper().replace("O", "0").replace("Q", "0").replace("I", "1")
    if len(vin) == 17:
        vehicles["вин"] = vin
    plate = re.sub(r"\s+", "", text("госномер").upper()).translate(
        _LAT_TO_CYR_PLATE
    )
    if _PLATE_RE.match(plate) or _TRAILER_PLATE_RE.match(plate):
        vehicles["госномер"] = plate
    sts = re.sub(r"\D", "", text("стс_машина"))
    if 9 <= len(sts) <= 11:
        vehicles["стс_машина"] = (
            f"{sts[:2]} {sts[2:4]} {sts[4:10]}" if len(sts) >= 10 else sts
        )

    result: dict[str, dict[str, str]] = {}
    if drivers:
        result["drivers"] = drivers
    if vehicles:
        result["vehicles"] = vehicles
    return result


def extract_fields(file_path: str | Path, doc_type: str | None = None) -> dict[str, dict[str, str]]:
    """Распознать все видимые поля бланка по изображению (DeepSeek vision).

    Возвращает {вкладка: {поле: значение}}; при ошибке/отсутствии файла — {}.
    """
    if doc_type is not None and doc_type not in SUPPORTED_TYPES:
        return {}
    images = _render_images(file_path)
    if not images:
        return {}
    content: list[dict[str, Any]] = [{"type": "text", "text": _UNIVERSAL_PROMPT}]
    for image in images:
        copy = image.copy()
        copy.thumbnail((1600, 1600))
        buffer = io.BytesIO()
        copy.save(buffer, format="JPEG", quality=85)
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
            }
        )
    try:
        client = field_extractor._get_client()
        response = client.chat.completions.create(
            model=field_extractor.DEEPSEEK_MODEL,
            messages=[{"role": "user", "content": content}],
            temperature=0,
            max_tokens=400,
        )
        raw = response.choices[0].message.content or ""
    except Exception as exc:  # noqa: BLE001 — vision не должен ломать импорт
        logger.warning("Vision-разбор %s не удался: %s", doc_type, exc)
        return {}
    return normalize_vision_fields(_parse_json(raw))


def needs_vision(
    payload: dict[str, Any],
    extracted: dict[str, list[dict[str, dict[str, Any]]]],
    doc_type: str,
) -> bool:
    """Есть ли смысл звать vision: ключевое поле ещё не заполнено."""

    def filled(tab_key: str, field_key: str) -> bool:
        for row in extracted.get(tab_key, []):
            entry = row.get(field_key)
            if isinstance(entry, dict) and entry.get("value"):
                return True
        for row in (payload.get("tabs", {}).get(tab_key) or []):
            if not isinstance(row, dict):
                continue
            entry = (row.get("values") or {}).get(field_key)
            if isinstance(entry, dict) and entry.get("value"):
                return True
        return False

    if doc_type == "Паспорт":
        return not filled("drivers", "паспорт_серия_номер")
    if doc_type == "ВУ":
        return not filled("drivers", "ву_серия_номер")
    if doc_type == "СТС":
        return not (filled("vehicles", "марка") and (
            filled("vehicles", "тип_тс") or filled("vehicles", "тип")
        ))
    return False
