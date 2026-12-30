"""Извлечение полей сделки из распознанного текста документов через DeepSeek."""

import copy
import hashlib
import json
import logging
import os
import re
import time
from typing import Any

from openai import APIStatusError, OpenAI

from ..field_schema import (
    FIELD_TABS,
    SYSTEM_FIELD,
    TAB_BY_KEY,
    extractable_fields,
    normalize_person_name,
    resolve_field,
    resolve_tab,
)
from .field_quality import sanitize_rows

logger = logging.getLogger(__name__)

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-chat"

# Локальный резерв: если облачная модель недоступна (нет баланса, сети),
# поля может извлечь модель в Ollama. По умолчанию резерв выключен: рабочая
# модель — DeepSeek, а локальная включается переменной OLLAMA_ENABLED=1.
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
OLLAMA_ENABLED = os.getenv("OLLAMA_ENABLED", "0").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
}

# Ответы кэшируются на время процесса: одинаковые тексты (копии документов
# в тестовых сделках) не отправляются модели повторно.
_EXTRACTION_CACHE: dict[str, dict[str, list[dict[str, dict[str, Any]]]]] = {}
# Если облако ответило ошибкой доступа/баланса, не дёргаем его для каждого
# документа подряд, но через несколько минут пробуем снова (баланс могли
# пополнить без перезапуска сервера).
_DEEPSEEK_PAUSE_SECONDS = 300
_deepseek_unavailable_until = 0.0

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
        'не заполняй "марка" этим значением. '
        '"грузоподъемность" для СТС/ПТС — разница между технически '
        'допустимой максимальной массой и массой в снаряжённом состоянии '
        'в тоннах (например, 3500 − 1800 = 1.5), а не масса брутто.\n'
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
# Оборот ВУ: крупно напечатан только номер (ровно 6 цифр) без серии и слов.
_DL_BACK_NUMBER_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")


def _get_client() -> OpenAI:
    """Создать клиента OpenAI, настроенного на DeepSeek."""
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("Не задан DEEPSEEK_API_KEY")
    return OpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)


def deepseek_configured() -> bool:
    """Задан ли ключ DeepSeek в окружении."""
    return bool(os.getenv("DEEPSEEK_API_KEY"))


def deepseek_retry_in() -> int:
    """Сколько секунд осталось до следующей попытки DeepSeek.

    Ноль означает, что облако не на паузе после ошибки доступа или баланса.
    """
    return max(0, int(round(_deepseek_unavailable_until - time.monotonic())))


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
    normalized = (doc_type or "").casefold()
    if "выписк" in normalized and ("егр" in normalized or "егрип" in normalized):
        return (
            "Для выписки из реестра (ЕГРН/ЕГРИП/ИНН): это данные конкретного "
            "лица или ИП. Заполни «Контрагенты»: ФИО или название, ИНН, "
            "ОГРН/ОГРНИП, адрес. Роль стороны в сделке не выдумывай, если её "
            "нет в тексте. Фамилию пиши в виде «Фамилия Имя Отчество».\n"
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


def _strip_code_fence(raw: str) -> str:
    """Убрать markdown-обёртку вокруг JSON."""
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text


def _repair_json(raw: str) -> str:
    """Достроить незакрытые скобки и кавычки в обрезанном ответе модели."""
    text = _strip_code_fence(raw)
    start = text.find("{")
    if start < 0:
        return text
    text = text[start:]
    # Модели иногда оставляют запятую перед закрывающей скобкой.
    text = re.sub(r",\s*([}\]])", r"\1", text)

    out: list[str] = []
    stack: list[str] = []
    in_string = False
    escaped = False
    for char in text:
        out.append(char)
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char == "}" and stack and stack[-1] == "{":
            stack.pop()
        elif char == "]" and stack and stack[-1] == "[":
            stack.pop()

    if in_string:
        out.append('"')
    for char in reversed(stack):
        out.append("}" if char == "{" else "]")
    return "".join(out)


def _loads_json(raw: str) -> Any:
    """Разобрать JSON, по возможности восстановив обрезанный ответ."""
    text = _strip_code_fence(raw)
    candidates = [text]
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        candidates.append(match.group(0))

    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    repaired = _repair_json(text)
    try:
        return json.loads(repaired)
    except json.JSONDecodeError:
        pass

    # Если ответ оборвался посреди последней записи, отбрасываем её и
    # закрываем оставшиеся скобки — лучше сохранить предыдущие строки.
    trimmed = text.rstrip()
    cut_at = max(trimmed.rfind("}"), trimmed.rfind("]"))
    if cut_at > 0:
        try:
            return json.loads(_repair_json(trimmed[: cut_at + 1]))
        except json.JSONDecodeError:
            pass

    raise ValueError("Не удалось распарсить JSON полей")


def _parse_response(
    raw: str,
    allowed_keys: set[str] | None = None,
) -> dict[str, list[dict[str, dict[str, Any]]]]:
    """Разобрать и нормализовать ответ модели."""
    data = _loads_json(raw)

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


_COUNTERPARTY_ID_LENGTHS = {
    "контрагент_инн": {10, 12},
    "контрагент_кпп": {9},
    "контрагент_огрн_огрнип": {13, 15},
}


def _drop_invalid_counterparty_ids(row: dict[str, dict[str, Any]]) -> None:
    """Убрать номера, которые модель перепутала с индексом или телефоном."""
    for key, lengths in _COUNTERPARTY_ID_LENGTHS.items():
        entry = row.get(key)
        if not isinstance(entry, dict):
            continue
        digits = _digits(str(entry.get("value") or ""))
        if digits and len(digits) not in lengths:
            del row[key]
    phone = row.get("контрагент_телефон")
    if isinstance(phone, dict):
        digits = _digits(str(phone.get("value") or ""))
        if digits and len(digits) < 10:
            del row["контрагент_телефон"]


_STS_FULL_MASS_RE = re.compile(
    r"(технически\s+допусти\w*"
    r"|разреш[её]нн\w*\s+максимальн\w*"
    r"|полная\s+мас)",
    re.IGNORECASE,
)
_STS_CURB_MASS_RE = re.compile(
    r"(снаряж[её]нн|без\s+нагрузки)",
    re.IGNORECASE,
)


def _parse_mass_number(text: str) -> float | None:
    """Первое правдоподобное значение массы (кг) из строки СТС/ПТС."""
    for match in re.finditer(r"\d[\d\s]{2,6}\d|\d{3,5}", text or ""):
        raw = re.sub(r"\s+", "", match.group(0))
        try:
            value = float(raw)
        except ValueError:
            continue
        if 300 <= value <= 60000:
            return value
    return None


def _mass_after_match(lines: list[str], index: int, match_end: int) -> float | None:
    """Число массы после подписи: в той же строке или в следующих 3 строках.

    В ЭПТС значение стоит на отдельной строке под подписью, а в СТС —
    рядом с подписью (иногда обе массы в одной строке).
    """
    value = _parse_mass_number(lines[index][match_end:])
    if value is not None:
        return value
    for offset in range(1, 4):
        next_index = index + offset
        if next_index >= len(lines):
            break
        next_line = lines[next_index]
        if _STS_FULL_MASS_RE.search(next_line) or _STS_CURB_MASS_RE.search(next_line):
            break
        value = _parse_mass_number(next_line)
        if value is not None:
            return value
    return None


def _sts_capacity(ocr_text: str) -> str:
    """Грузоподъёмность из СТС/ПТС: полная масса минус снаряжённая, в тоннах.

    Модель обычно не видит в СТС слова «грузоподъёмность», но на бланке
    есть «Технически допустимая максимальная масса» и «Масса в снаряжённом
    состоянии». Разница в тоннах и есть грузоподъёмность (1.5 и т.п.).
    """
    lines = [line.strip() for line in (ocr_text or "").splitlines() if line.strip()]
    full: float | None = None
    curb: float | None = None
    for index, line in enumerate(lines):
        if full is None:
            full_match = _STS_FULL_MASS_RE.search(line)
            if full_match:
                full = _mass_after_match(lines, index, full_match.end())
        if curb is None:
            curb_match = _STS_CURB_MASS_RE.search(line)
            if curb_match:
                curb = _mass_after_match(lines, index, curb_match.end())
    if not full or not curb:
        return ""
    diff = full - curb
    if diff < 300:
        return ""
    return f"{diff / 1000.0:.3f}".rstrip("0").rstrip(".")


def template_fields(
    ocr_text: str, doc_type: str | None
) -> dict[str, dict[str, str]]:
    """Шаблонные поля документа (паспорт/ВУ/СТС) по OCR-тексту.

    Возвращает {вкладка: {поле: значение}}; используется как страховка,
    когда LLM не увидела номер/марку/тип в OCR.
    """
    from . import doc_templates

    normalized = (doc_type or "").casefold()
    text = ocr_text or ""
    if "паспорт" in normalized:
        fields = doc_templates.extract_passport_fields(text)
        return {"drivers": fields} if fields else {}
    if "ву" in normalized or "водительск" in normalized:
        fields = doc_templates.extract_dl_fields(text)
        return {"drivers": fields} if fields else {}
    if "стс" in normalized or "свидетельство о регистрации" in text.casefold():
        fields = doc_templates.extract_sts_fields(text)
        return {"vehicles": fields} if fields else {}
    return {}


def _apply_template_fields(
    result: dict[str, list[dict[str, dict[str, Any]]]],
    ocr_text: str,
    allowed_keys: set[str],
    doc_type: str | None,
) -> None:
    """Дополнить ответ модели шаблонными полями (только пустые места)."""
    template = template_fields(ocr_text, doc_type)
    for tab_key, values in template.items():
        if tab_key not in allowed_keys or not values:
            continue
        rows = result.setdefault(tab_key, [])
        if not isinstance(rows, list):
            rows = []
            result[tab_key] = rows
        if not rows:
            rows.append({})
        if tab_key == "drivers":
            target = next(
                (row for row in rows if isinstance(row, dict) and row.get("Водитель_фио")),
                rows[0],
            )
            for key, value in values.items():
                if not isinstance(value, str) or not value:
                    continue
                if key == "Водитель_инн" and any(
                    isinstance(row.get("Водитель_инн"), dict)
                    and row["Водитель_инн"].get("value")
                    for row in rows
                ):
                    continue
                existing = target.get(key)
                if isinstance(existing, dict) and existing.get("value"):
                    continue
                target[key] = {"value": value, "confidence": 0.85}
            rows[:] = [row for row in rows if row]
        else:
            target = rows[0]
            for key, value in values.items():
                if not isinstance(value, str) or not value:
                    continue
                existing = target.get(key)
                if isinstance(existing, dict) and existing.get("value"):
                    # Неверный VIN (не 17 символов) заменяем шаблонным.
                    if key == "вин" and len(str(existing["value"])) != 17:
                        target[key] = {"value": value, "confidence": 0.85}
                    continue
                target[key] = {"value": value, "confidence": 0.85}


def _normalize_result(
    result: dict[str, list[dict[str, dict[str, Any]]]],
    ocr_text: str,
    allowed_keys: set[str],
    doc_type: str | None = None,
) -> dict[str, list[dict[str, dict[str, Any]]]]:
    """Донастроить значения, которые модель регулярно записывает не так."""
    if "counterparties" in allowed_keys:
        _clean_roles(result)
        for row in result.get("counterparties", []):
            _drop_invalid_counterparty_ids(row)

    if "vehicles" in allowed_keys:
        for row in result.get("vehicles", []):
            entry = row.get("госномер")
            if isinstance(entry, dict):
                entry["value"] = _normalize_plate(entry["value"])
        # Грузоподъёмность из масс СТС/ПТС: считаем сами, а не доверяем
        # модели вычитать числа из скана.
        capacity = _sts_capacity(ocr_text)
        if capacity:
            vehicle_rows = result.get("vehicles", [])
            if len(vehicle_rows) == 1:
                vehicle_rows[0]["грузоподъемность"] = {
                    "value": capacity,
                    "confidence": 0.9,
                }
            elif vehicle_rows:
                for row in vehicle_rows:
                    if "грузоподъемность" not in row:
                        row["грузоподъемность"] = {
                            "value": capacity,
                            "confidence": 0.7,
                        }
                        break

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
                elif not _digits(combined["value"]):
                    number_match = _DOC_NUMBER_RE.search(ocr_text)
                    if number_match:
                        combined["value"] = "{} {}".format(
                            "".join(number_match.groups()[:2]),
                            number_match.group(3),
                        )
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
                else:
                    # Оборот ВУ: в OCR только номер. Серию возьмём из лицевой
                    # стороны при слиянии — здесь сохраняем номер как есть,
                    # чтобы merge_document мог дополнить его серией соседа.
                    stripped = re.sub(r"[^0-9a-zа-я]+", " ", ocr_text.casefold()).strip()
                    if re.fullmatch(r"\d{6}", stripped):
                        row["ву_серия_номер"] = {
                            "value": stripped,
                            "confidence": 0.7,
                        }

    _apply_template_fields(result, ocr_text, allowed_keys, doc_type)

    for key in list(result):
        result[key] = sanitize_rows(key, result[key])
        if not result[key]:
            del result[key]
    return result


def _call_model(provider: str, prompt: str) -> str:
    """Отправить промпт в облачную или локальную модель."""
    if provider == "deepseek":
        client = _get_client()
        model = DEEPSEEK_MODEL
    else:
        client = OpenAI(
            api_key="ollama",
            base_url=OLLAMA_BASE_URL,
            timeout=300,
        )
        model = OLLAMA_MODEL

    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=3000,
    )
    return response.choices[0].message.content or ""


def extract_fields(
    ocr_text: str,
    doc_type: str | None,
    tab_key: str | None = None,
) -> dict:
    """Извлечь поля из текста документа.

    Если указан `tab_key`, модель видит и заполняет только этот раздел.
    Сначала используется DeepSeek. Если включён локальный резерв
    (``OLLAMA_ENABLED``) и облако недоступно — используется Ollama.
    При ошибке возвращается пустой набор полей.
    """
    if not ocr_text or not ocr_text.strip():
        return {}

    # Оборот ВУ: модель по одному номеру строку водителя не строит.
    # Отдаём номер напрямую — серию дополнит merge_document из лицевой стороны.
    if doc_type == "ВУ" and tab_key in (None, "drivers"):
        stripped = re.sub(
            r"[^0-9a-zа-я]+", " ", ocr_text.casefold()
        ).strip()
        if re.fullmatch(r"\d{6}", stripped):
            return {
                "drivers": [
                    {"ву_серия_номер": {"value": stripped, "confidence": 0.7}}
                ]
            }

    selected = TAB_BY_KEY.get(tab_key) if tab_key else None
    tabs = [selected] if selected else FIELD_TABS
    allowed_keys = {tab["key"] for tab in tabs}

    digest = hashlib.sha256(ocr_text.encode("utf-8")).hexdigest()
    cache_key = f"{digest}:{doc_type or ''}:{tab_key or ''}"
    cached = _EXTRACTION_CACHE.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached)

    global _deepseek_unavailable_until
    prompt = _build_prompt(ocr_text, doc_type, tabs)
    providers: list[str] = []
    if time.monotonic() >= _deepseek_unavailable_until:
        providers.append("deepseek")
    if OLLAMA_ENABLED:
        providers.append("ollama")

    for provider in providers:
        try:
            raw = _call_model(provider, prompt)
            parsed = _parse_response(raw, allowed_keys)
            result = _normalize_result(parsed, ocr_text, allowed_keys, doc_type)
            _EXTRACTION_CACHE[cache_key] = result
            return copy.deepcopy(result)
        except Exception as exc:
            logger.warning(
                "Не удалось извлечь поля через %s: %s", provider, exc
            )
            if provider == "deepseek" and isinstance(exc, APIStatusError):
                if exc.status_code in {401, 402, 403}:
                    # Нет доступа или баланса: пауза, чтобы не слать запросы
                    # по каждому документу, но с возможностью восстановиться.
                    _deepseek_unavailable_until = (
                        time.monotonic() + _DEEPSEEK_PAUSE_SECONDS
                    )
    return {}
