"""Извлечение полей сделки из распознанного текста документов через DeepSeek."""

import json
import logging
import os
import re
from typing import Any

from openai import OpenAI

from ..field_schema import (
    FIELD_TABS,
    SYSTEM_FIELD,
    TAB_BY_KEY,
    extractable_fields,
    normalize_person_name,
    resolve_field,
    resolve_tab,
)

logger = logging.getLogger(__name__)

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-chat"

# Уточнения для полей, которые часто путаются при извлечении из сканов.
TAB_HINTS = {
    "vehicles": (
        "Для «Транспорт»: "
        '"госномер" — государственный регистрационный знак. Его обычный формат: '
        'буква, три цифры, две буквы, две цифры (например, О774ОР98). '
        'Если OCR дал число с точками или пробелами (например, "77490.98"), '
        'исправь очевидные ошибки распознавания и верни номер в этом формате, '
        'используя кириллические буквы. '
        'Если в тексте есть "Тип ТС" / "Tun TC" и явно указан тип '
        '(грузовой, легковой, прицеп и т.п.), заполни этим значением '
        'и "тип", и "тип_тс". Не подставляй туда марку, модель или имя '
        'владельца. "марка" — марка и модель ТС. '
        '"стс_машина" — номер свидетельства о регистрации ТС '
        '(например, "99 94 152225"), а не фамилия владельца. '
        'Если в тексте вместо марки указано имя или фамилия владельца, '
        'не заполняй "марка" этим значением.\n'
    ),
    "counterparties": (
        "Для «Контрагенты»: "
        '"контрагент_роль" — это роль стороны в сделке '
        '(«Арендодатель», «Арендатор», «Покупатель», «Продавец», '
        '«Поставщик», «Заказчик», «Перевозчик» и т.п.), а НЕ форма регистрации. '
        'Никогда не записывай в роль «ИП», «Индивидуальный предприниматель», '
        '«ООО», «физическое лицо», «юридическое лицо» — это форма регистрации, '
        'они относятся к полю «контрагент_тип_лица».\n'
        "В договоре аренды всегда две стороны: арендодатель сдаёт имущество, "
        'арендатор снимает его и платит. Найди в тексте фразы вида '
        '«ИП Иванов, именуемый в дальнейшем «Арендодатель»» и '
        '«ИП Петров, именуемый в дальнейшем «Арендатор»» и заполни роль '
        'каждому контрагенту в соответствии с текстом договора. '
        'Если одна сторона явно названа «Арендатор», вторая в этом же '
        'договоре — «Арендодатель», и наоборот.\n'
    ),
    "drivers": (
        "Для «Водители»: "
        '"Водитель_фио" — фамилия, имя и отчество полностью. '
        '"Водитель_инн" — личный код/ИНН (10 цифр). В паспорте он может быть '
        'подписан как "Личный код" или искажён OCR (например, "Амчный Koa") '
        'и разбит на группы: "581918 80 15" означает "5819188015". '
        'Запиши только цифры без пробелов. '
        '"ву_серия_номер" — серия и номер удостоверения ОДНОЙ строкой: '
        'на второй странице "99 80" — это серия, "433436" — номер, '
        'итого "99 80 433436". Отдельных полей серии и номера ВУ больше нет, '
        'не выдумывай их.\n'
        '"паспорт_серия_номер" — серия и номер паспорта ОДНОЙ строкой. '
        'Серия — четыре цифры, номер — шесть цифр; OCR может разбивать их '
        'пробелами: "54 03 815482" исправь на "5403 815482". '
        'Личный код из 10 цифр — это "Водитель_инн", а не серия паспорта.\n'
    ),
}


# Латинские буквы, которые OCR/модель часто подменяет кириллическими.
_LATIN_TO_CYRILLIC = str.maketrans(
    {
        "A": "А", "B": "В", "E": "Е", "H": "Н", "K": "К",
        "M": "М", "O": "О", "P": "Р", "C": "С", "T": "Т",
        "X": "Х", "a": "а", "e": "е", "o": "о", "p": "р",
        "c": "с", "x": "х",
    }
)

# Личный код в паспорте часто пишется группами 6-2-2.
_PERSONAL_CODE_RE = re.compile(r"(?<!\d)(\d{6})[\s\-]?(\d{2})[\s\-]?(\d{2})(?!\d)")
# Серия и номер документа часто разбиты пробелами: «54 03 815482».
_DOC_NUMBER_RE = re.compile(r"(?<!\d)(\d{2})\s*(\d{2})\s*(\d{6})(?!\d)")


def _get_client() -> OpenAI:
    """Создать клиента OpenAI, настроенного на DeepSeek."""
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("Не задан DEEPSEEK_API_KEY")
    return OpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)


def _build_schema_description(tabs: list[dict]) -> str:
    """Описать переданные вкладки и поля для промпта."""
    lines: list[str] = []
    for tab in tabs:
        fields = ", ".join(
            f'{field["key"]} ({field["label"]})'
            for field in extractable_fields(tab)
        )
        lines.append(f'- {tab["key"]} («{tab["label"]}»): {fields}')
    return "\n".join(lines)


def _doc_type_hint(doc_type: str | None) -> str:
    """Уточнить извлечение полей для специфических типов документов."""
    if doc_type == "ДОПОГ":
        return (
            "Для «ДОПОГ»: это свидетельство о подготовке водителей, а не "
            "паспорт и не водительское удостоверение. Переноси в «Водители» "
            "только явно указанные фамилию, имя и отчество; из даты действия, "
            "номера свидетельства и классов транспорта не выводи ИНН, паспорт "
            "или серию ВУ. Если ФИО нет — не создавай строку водителя.\n"
        )
    return ""


def _build_prompt(text: str, doc_type: str | None, tabs: list[dict]) -> str:
    """Сформировать промпт для извлечения полей выбранных вкладок."""
    return (
        "Ты — сервис извлечения структурированных данных из логистических документов.\n"
        f"Тип документа: {doc_type or 'не определён'}.\n"
        "Извлеки из текста все найденные поля и верни СТРОГО JSON без пояснений "
        "и без markdown в формате:\n"
        '{"<ключ вкладки>": [{"<ключ поля>": '
        '{"value": "<значение>", "confidence": <число от 0 до 1>}}]}\n\n'
        "Правила:\n"
        "- Ключи вкладок и полей используй ТОЛЬКО из списка ниже.\n"
        f"- Поле {SYSTEM_FIELD} не извлекай.\n"
        "- Если поле в тексте не найдено — не включай его в ответ.\n"
        "- Если вкладка не найдена — не включай её в ответ.\n"
        "- Каждый найденный объект — отдельная строка массива "
        "(например, три разных транспортных средства — три строки в «Транспорт»).\n"
        "- ФИО пиши в виде «Фамилия Имя Отчество»: первая буква каждой части "
        "заглавная, остальные строчные (например, «Косарев Максим Юрьевич»).\n"
        "- confidence отражает уверенность: 0.9-1.0 для явного текста, "
        "ниже — для косвенного.\n"
        "- Если подходящих данных нет — верни {}.\n\n"
        f"Доступные вкладки ({len(tabs)}): "
        + ", ".join(f'{tab["key"]}' for tab in tabs)
        + ".\n"
        "Используй ТОЛЬКО перечисленные вкладки.\n\n"
        "Доступные вкладки и поля:\n"
        f"{_build_schema_description(tabs)}\n\n"
        + _doc_type_hint(doc_type)
        + "".join(TAB_HINTS[tab["key"]] for tab in tabs if tab["key"] in TAB_HINTS)
        + f"\nТекст документа:\n{text[:6000]}"
    )


def _parse_response(
    raw: str,
    allowed_keys: set[str] | None = None,
) -> dict[str, list[dict[str, dict[str, Any]]]]:
    """Разобрать и нормализовать ответ модели."""
    data: Any = None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
            except json.JSONDecodeError:
                data = None

    if not isinstance(data, dict):
        raise ValueError("Не удалось распарсить JSON полей")

    result: dict[str, list[dict[str, dict[str, Any]]]] = {}
    for raw_tab_key, raw_rows in data.items():
        tab = resolve_tab(raw_tab_key)
        if tab is None:
            continue
        if allowed_keys is not None and tab["key"] not in allowed_keys:
            continue
        if isinstance(raw_rows, dict):
            raw_rows = [raw_rows]
        if not isinstance(raw_rows, list):
            continue

        normalized_rows: list[dict[str, dict[str, Any]]] = []
        for raw_row in raw_rows:
            if not isinstance(raw_row, dict):
                continue
            row: dict[str, dict[str, Any]] = {}
            for raw_key, raw_entry in raw_row.items():
                field_key = resolve_field(tab, raw_key)
                if field_key is None or field_key == SYSTEM_FIELD:
                    continue
                if isinstance(raw_entry, dict):
                    raw_value = raw_entry.get("value")
                    raw_confidence = raw_entry.get("confidence")
                else:
                    raw_value = raw_entry
                    raw_confidence = None

                if raw_value is None:
                    continue
                value = str(raw_value).strip()
                if not value:
                    continue

                try:
                    confidence = float(raw_confidence)
                    confidence = max(0.0, min(1.0, confidence))
                except (TypeError, ValueError):
                    confidence = 0.8

                row[field_key] = {"value": value, "confidence": confidence}

            if row:
                normalized_rows.append(row)

        if normalized_rows:
            result[tab["key"]] = normalized_rows

    return result


def _normalize_plate(value: str) -> str:
    """Привести госномер к компактному Uppercase-виду."""
    cleaned = value.strip().upper().translate(_LATIN_TO_CYRILLIC)
    return re.sub(r"[\s.]+", "", cleaned)


def _digits(value: str) -> str:
    """Оставить только цифры из значения поля."""
    return re.sub(r"\D", "", value)


_ROLE_FIELD = "контрагент_роль"
_PERSON_TYPE_FIELD = "контрагент_тип_лица"

# Формы регистрации, которые модель иногда ошибочно пишет в поле роли.
_LEGAL_FORM_WORDS = (
    "ип",
    "индивидуальный предприниматель",
    "индивидуальныйпредприниматель",
    "ооо",
    "оао",
    "пао",
    "ао",
    "физическое лицо",
    "физлицо",
    "юридическое лицо",
    "юрлицо",
    "самозанятый",
)


def is_legal_form(value: str) -> bool:
    """Проверить, является ли значение формой регистрации, а не ролью."""
    text = (value or "").casefold().replace("ё", "е")
    text = re.sub(r"[^0-9a-zа-я]+", " ", text).strip()
    return text in {word.replace("ё", "е") for word in _LEGAL_FORM_WORDS}


def _clean_roles(result: dict[str, list[dict[str, dict[str, Any]]]]) -> None:
    """Убрать форму регистрации из роли контрагента.

    Роль — это положение стороны в сделке (арендодатель, арендатор и т.п.).
    «ИП», «ООО» и подобные значения переносятся в тип лица. Роль останется
    пустой и будет вычислена по другой стороне договора, если это возможно.
    """
    for row in result.get("counterparties", []):
        role = row.get(_ROLE_FIELD)
        if not isinstance(role, dict) or not is_legal_form(role["value"]):
            continue
        if _PERSON_TYPE_FIELD not in row:
            row[_PERSON_TYPE_FIELD] = dict(role)
        del row[_ROLE_FIELD]


def _format_dl(series: str, number: str) -> tuple[str, str] | None:
    """Привести серию/номер ВУ к виду «99 80» и «433436»."""
    all_digits = _digits(series) + _digits(number)
    if len(all_digits) < 10:
        return None
    return f"{all_digits[:2]} {all_digits[2:4]}", all_digits[4:10]


def _normalize_result(
    result: dict[str, list[dict[str, dict[str, Any]]]],
    ocr_text: str,
    allowed_keys: set[str],
    doc_type: str | None = None,
) -> dict[str, list[dict[str, dict[str, Any]]]]:
    """Донастроить значения, которые модель регулярно записывает не так."""
    if "counterparties" in allowed_keys:
        _clean_roles(result)

    if "vehicles" in allowed_keys:
        for row in result.get("vehicles", []):
            entry = row.get("госномер")
            if isinstance(entry, dict):
                entry["value"] = _normalize_plate(entry["value"])

    if "drivers" in allowed_keys:
        rows = result.setdefault("drivers", [])

        # Если модель не нашла личный код, берём его из OCR напрямую.
        personal_match = _PERSONAL_CODE_RE.search(ocr_text)
        if personal_match:
            personal_code = "".join(personal_match.groups())
            for row in rows:
                if "Водитель_инн" not in row:
                    row["Водитель_инн"] = {
                        "value": personal_code,
                        "confidence": 0.7,
                    }
                    break

        for row in rows:
            fio = row.get("Водитель_фио")
            if isinstance(fio, dict):
                fio["value"] = normalize_person_name(fio["value"])

            passport = row.get("паспорт_серия_номер")
            if isinstance(passport, dict):
                digits = _digits(passport["value"])
                if len(digits) >= 10:
                    passport["value"] = f"{digits[:4]} {digits[4:10]}"
            elif doc_type and "паспорт" in doc_type.casefold():
                number_match = _DOC_NUMBER_RE.search(ocr_text)
                if number_match:
                    row["паспорт_серия_номер"] = {
                        "value": "{} {}".format(
                            "".join(number_match.groups()[:2]),
                            number_match.group(3),
                        ),
                        "confidence": 0.7,
                    }

            combined = row.get("ву_серия_номер")
            if isinstance(combined, dict):
                formatted = _format_dl(combined["value"], "")
                if formatted:
                    series, number = formatted
                    combined["value"] = f"{series} {number}"
            elif doc_type and (
                "ву" in doc_type.casefold() or "водител" in doc_type.casefold()
            ):
                number_match = _DOC_NUMBER_RE.search(ocr_text)
                if number_match:
                    row["ву_серия_номер"] = {
                        "value": "{} {}".format(
                            "".join(number_match.groups()[:2]),
                            number_match.group(3),
                        ),
                        "confidence": 0.7,
                    }

    return result


def extract_fields(
    ocr_text: str,
    doc_type: str | None,
    tab_key: str | None = None,
) -> dict:
    """Извлечь поля из текста документа.

    Если указан `tab_key`, модель видит и заполняет только этот раздел.
    При ошибке возвращается пустой набор полей.
    """
    if not ocr_text or not ocr_text.strip():
        return {}

    selected = TAB_BY_KEY.get(tab_key) if tab_key else None
    tabs = [selected] if selected else FIELD_TABS
    allowed_keys = {tab["key"] for tab in tabs}

    try:
        client = _get_client()
        response = client.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": _build_prompt(ocr_text, doc_type, tabs),
                }
            ],
            temperature=0,
            max_tokens=3000,
        )
        raw = response.choices[0].message.content or ""
        parsed = _parse_response(raw, allowed_keys)
        return _normalize_result(parsed, ocr_text, allowed_keys, doc_type)
    except Exception:
        logger.exception("Ошибка извлечения полей из документа")
        return {}
