"""Шаблонное извлечение полей паспорта, ВУ и СТС из OCR-текста.

LLM не всегда видит номер/марку в «сыром» OCR, хотя на бланках поля стоят
в стандартных местах. Эти правила страхуют извлечение:
- паспорт: серия/номер (2+2+6 цифр, в т.ч. разбитые строками) и личный код;
- ВУ: серия/номер (в т.ч. слитные «9919 994142») и дата выдачи (4a);
- СТС/ПТС: VIN строго из 17 символов (в т.ч. из строки «Шасси»), марка,
  тип ТС и госномер.
"""

from __future__ import annotations

import datetime as dt
import re

# Кириллица, которую OCR/модель путают с латиницей (для VIN).
_CYR_TO_LAT = str.maketrans(
    {
        "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M",
        "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T",
        "У": "Y", "Х": "X", "а": "A", "в": "B", "е": "E",
        "к": "K", "м": "M", "н": "H", "о": "O", "р": "P",
        "с": "C", "т": "T", "у": "Y", "х": "X",
    }
)

# Серия (2+2 цифры) и номер (6 цифр): «18 08 223875», «18\n08\n223875».
# Разделители обязательны: иначе любые 10 слитных цифр (личный код или
# обрезанный номер) склеились бы в «паспорт».
_NUMBER_226 = re.compile(r"(?<!\d)(\d{2})[ \t\n]+(\d{2})[ \t\n]+(?:№\s*)?(\d{6})(?!\d)")
# Слитная серия: «9919 994142», «1804 542625».
_NUMBER_46 = re.compile(r"(?<!\d)(\d{4})[ \t\n]+(\d{6})(?!\d)")
# OCR переставил части: «24 483735 49» (должно быть «49 24 483735»).
_NUMBER_262 = re.compile(r"(?<!\d)(\d{2})[ \t\n]+(\d{6})[ \t\n]+(\d{2})(?!\d)")
# Личный код в паспорте: 6 цифр + 2 + 2 («369640 60 05»).
_PERSONAL_CODE = re.compile(r"(?<!\d)(\d{6})[ \t\-]+(\d{2})[ \t\-]+(\d{2})(?!\d)")
# Дата выдачи ВУ: «4a) 18.12.2019», «4a) 26:04:2021».
_DL_ISSUE_DATE = re.compile(
    r"4\s*a\s*[\)\.]?\s*(\d{2})[.:\-](\d{2})[.:\-](\d{4})", re.IGNORECASE
)
# 17-символьный токен VIN (латиница/кириллица/цифры, не часть слова).
_VIN_TOKEN = re.compile(r"(?<![A-Za-zА-Яа-я0-9])([A-Za-zА-Яа-я0-9]{17})(?![A-Za-zА-Яа-я0-9])")
_VIN_STRICT = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
# Госномер РФ (легковой или прицеп).
_PLATE_RE = re.compile(r"^[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}$")
_TRAILER_PLATE_RE = re.compile(r"^[АВЕКМНОРСТУХ]{2}\d{4}\d{2,3}$")


def _flat(text: str) -> str:
    """Убрать мусорные разделители OCR, сохранив переводы строк."""
    value = (text or "").replace("\u00a0", " ").replace("|", " ")
    return re.sub(r"[ \t]+", " ", value)


def _valid_date(day: str, month: str, year: str) -> str:
    """Вернуть дату «ДД.ММ.ГГГГ», если она существует в календаре."""
    try:
        parsed = dt.datetime(int(year), int(month), int(day))
    except (TypeError, ValueError):
        return ""
    if not (1900 <= parsed.year <= 2100):
        return ""
    return f"{day}.{month}.{year}"


def _without_personal_code(flat: str) -> str:
    """Убрать из текста личные коды 6-2-2, чтобы не принять их за паспорт."""
    return _PERSONAL_CODE.sub(" ", flat)


def find_document_number(text: str, *, skip_personal: bool = True) -> str:
    """Серия и номер документа (паспорт/ВУ/СТС): «12 34 567890»."""
    flat = _flat(text)
    if skip_personal:
        flat = _without_personal_code(flat)
    for match in _NUMBER_226.finditer(flat):
        series = match.group(1) + match.group(2)
        return f"{series[:2]} {series[2:]} {match.group(3)}"
    for match in _NUMBER_46.finditer(flat):
        series = match.group(1)
        return f"{series[:2]} {series[2:]} {match.group(2)}"
    for match in _NUMBER_262.finditer(flat):
        return f"{match.group(3)} {match.group(1)} {match.group(2)}"
    return ""


def extract_passport_fields(ocr_text: str) -> dict[str, str]:
    """Поля паспорта из OCR: серия/номер и личный код (если есть)."""
    flat = _flat(ocr_text)
    result: dict[str, str] = {}
    number = find_document_number(flat, skip_personal=True)
    if number:
        digits = re.sub(r"\D", "", number)
        if len(digits) >= 10:
            # Канонический формат паспорта: 4 цифры серии + 6 номера.
            result["паспорт_серия_номер"] = f"{digits[:4]} {digits[4:10]}"
    match = _PERSONAL_CODE.search(flat)
    if match:
        result["Водитель_инн"] = "".join(match.groups())
    return result


# Строки ВУ, где 10 цифр — это не номер удостоверения, а стаж/замена.
_DL_NOISE = re.compile(r"стаж|замена|дата\s+выдачи|действительн", re.IGNORECASE)


def extract_dl_fields(ocr_text: str) -> dict[str, str]:
    """Поля водительского удостоверения: серия/номер и дата выдачи."""
    flat = _flat(ocr_text)
    result: dict[str, str] = {}
    lines = flat.splitlines()
    # Сначала ищем номер в строке пункта 5 бланка («5. 99 14 310707»).
    ordered = sorted(
        range(len(lines)),
        key=lambda index: 0
        if re.search(r"(?:^|\s)5\s*[.,]|№\s*5\b", lines[index])
        else 1,
    )
    for index in ordered:
        # Смотрим и соседние строки: «СТАЖ/ЗАМЕНА» часто строкой выше,
        # а номер предыдущего ВУ — отдельной строкой ниже.
        window = " ".join(lines[max(0, index - 2): index + 3])
        if _DL_NOISE.search(window):
            continue
        number = find_document_number(lines[index], skip_personal=False)
        if number:
            result["ву_серия_номер"] = number
            break
    match = _DL_ISSUE_DATE.search(flat)
    if match:
        date = _valid_date(match.group(1), match.group(2), match.group(3))
        if date:
            result["дата_выдачи_ву"] = date
    return result


def _normalize_vin_token(token: str) -> str:
    """Привести 17-символьный токен к VIN; иначе пустая строка."""
    text = token.translate(_CYR_TO_LAT).upper()
    text = text.replace("O", "0").replace("Q", "0").replace("I", "1")
    if not _VIN_STRICT.match(text):
        return ""
    # В VIN должны быть и цифры (обычно 3+), и буквы: английские слова вроде
    # «IMMATRICULATION» из шапки бланка — не VIN.
    if sum(ch.isdigit() for ch in text) < 3 or not any(
        ch.isalpha() for ch in text
    ):
        return ""
    return text


def _find_vin(flat: str) -> str:
    """Найти VIN: после подписи (VIN) или 17-символьный токен в тексте."""
    # Сначала ищем рядом с подписью VIN.
    for match in re.finditer(r"(?:VIN|Идентификационный номер|фикационный номер)", flat, re.IGNORECASE):
        window = flat[match.end():match.end() + 60]
        for token_match in _VIN_TOKEN.finditer(window):
            vin = _normalize_vin_token(token_match.group(1))
            if vin:
                return vin
    # Затем — любой 17-символьный токен (например, в строке «Шасси (рама)»).
    for token_match in _VIN_TOKEN.finditer(flat):
        vin = _normalize_vin_token(token_match.group(1))
        if vin:
            return vin
    return ""


def _line_value(flat: str, labels: tuple[str, ...]) -> str:
    """Значение после подписи: остаток строки (до следующей подписи)."""
    for line in flat.splitlines():
        stripped = line.strip()
        for label in labels:
            match = re.search(rf"{label}\s*[:.]?\s*(.*)$", stripped, re.IGNORECASE)
            if not match:
                continue
            value = match.group(1).strip()
            # Обрезаем по следующей известной подписи бланка.
            value = re.split(
                r"\s{2,}|(?:Категория|Год выпуска|Шасси|Кузов|Цвет|Модель|Тип|Tun\s*TC|TC)\b",
                value,
                flags=re.IGNORECASE,
            )[0].strip(" .,:;-\"'«»")
            if value and value.casefold() not in {"отсутствует", "нет", "—", "-"}:
                return value
    return ""


# Ключевые слова настоящих типов ТС (отсекают мусор OCR вроде «а ТС №...»).
_TYPE_KEYWORDS = (
    "полуприцеп", "прицеп", "тягач", "седельн", "седепьн", "грузов",
    "легков", "фургон", "бортов", "тентован", "тент", "цистерн",
    "самосвал", "платформ", "контейнеровоз", "рефрижератор",
    "изотерм", "минивэн", "автобус", "седан", "хэтчбек", "универсал",
    "мини",
)
_TYPE_NOISE = re.compile(r"^(?:а\s+|tc\s+|тс\s+|№\s*[a-zа-я0-9.\-]*\s*)+", re.IGNORECASE)


def _clean_type(value: str) -> str:
    """Очистить тип ТС от мусора OCR; пусто, если это не тип."""
    text = _TYPE_NOISE.sub("", (value or "").strip()).strip(" .,:;-\"'")
    text = text.replace("седепьный", "седельный").replace("седепьн", "седельный")
    lowered = text.casefold()
    if not text or not any(word in lowered for word in _TYPE_KEYWORDS):
        return ""
    # «TC Полуприцеп прочее» → «Полуприцеп прочее»; длинные хвосты обрезаем.
    return text[:40].strip()


def _brand_from_line(value: str) -> str:
    """Очистить марку; пусто для «Отсутствует» и мусора без букв."""
    text = (value or "").strip().strip(" .,:;-\"'«»—")
    text = _TYPE_NOISE.sub("", text).strip()
    if not text or len(text) < 2:
        return ""
    lowered = text.casefold()
    if lowered in {"отсутствует", "нет", "тс", "tc"} or any(
        word in lowered for word in ("паспорт", "категория", "свидетельство")
    ):
        return ""
    if not re.search(r"[A-Za-zА-Яа-яЁё]", text):
        return ""
    # Подчёркивания — явный OCR-мусор («gonibgo_FH_TRUCK»).
    if "_" in text:
        return ""
    return text[:60]


def _extract_type(flat: str) -> str:
    """Тип ТС: после подписи «Тип ТС»/«Тип» или по известной фразе."""
    value = _line_value(
        flat, (r"Тип\s*ТС", r"Тип\s*ТC", r"Tun\s*TC", r"Тип")
    )
    cleaned = _clean_type(value)
    if cleaned:
        return cleaned
    # Фраза без подписи (например, на обороте СТС: «ПОЛУПРИЦЕП ФУРГОН»).
    upper = flat.upper()
    for phrase, canonical in (
        ("ПОЛУПРИЦЕП ФУРГОН", "Фургон"),
        ("ГРУЗОВОЙ ФУРГОН", "Грузовой фургон"),
        ("ГРУЗОВОЙ БОРТОВОЙ", "Грузовой бортовой"),
        ("ГРУЗОВОЙ ТЯГАЧ СЕДЕЛЬНЫЙ", "Грузовой тягач седельный"),
        ("СЕДЕЛЬНЫЙ ТЯГАЧ", "Седельный тягач"),
    ):
        if phrase in upper:
            return canonical
    return ""


def extract_sts_fields(ocr_text: str) -> dict[str, str]:
    """Поля СТС/ПТС: VIN, марка, тип ТС, госномер, номер СТС."""
    flat = _flat(ocr_text)
    result: dict[str, str] = {}
    vin = _find_vin(flat)
    if vin:
        result["вин"] = vin

    sts_number = find_document_number(flat, skip_personal=True)
    if sts_number:
        result["стс_машина"] = sts_number

    brand = _brand_from_line(
        _line_value(flat, (r"[МM][аa][рp][кk][аa]", r"Марка", r"Mapka"))
    )
    if not brand:
        # Иногда «Марка» не распознана, а модель содержит марку (VOLVO ...).
        brand = _brand_from_line(_line_value(flat, (r"Модель",)))
    if brand:
        result["марка"] = brand

    vehicle_type = _extract_type(flat)
    if vehicle_type:
        result["тип_тс"] = vehicle_type
        result["тип"] = vehicle_type

    plate_line = ""
    for line in flat.splitlines():
        if re.search(r"регистрационный\s*номер|рег\.?\s*знак|HUB\s*знак", line, re.IGNORECASE):
            plate_line = line
            break
    if plate_line:
        compact = plate_line.upper().replace(" ", "")
        for token in re.findall(r"[АВЕКМНОРСТУХA-Z0-9]{6,9}", compact):
            # Латиницу в госномере приводим к кириллице.
            translated = token.translate(
                str.maketrans(
                    {"A": "А", "B": "В", "E": "Е", "K": "К", "M": "М",
                     "H": "Н", "O": "О", "P": "Р", "C": "С", "T": "Т",
                     "Y": "У", "X": "Х"}
                )
            )
            if _PLATE_RE.match(translated) or _TRAILER_PLATE_RE.match(translated):
                result["госномер"] = translated
                break

    return result
