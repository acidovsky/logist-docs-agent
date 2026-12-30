"""Проверки качества извлечённых полей.

Сканы паспортов, СТС и ВУ часто распознаются частично: вместо ФИО модель
видит обрывки латиницы («Hg Bp»), вместо госномера — набор цифр. Такие
значения нельзя превращать в записи разделов: карточка сделки заполняется
мусором, а список сделок показывает несуществующие документы.

Функции модуля чистят значения и отбрасывают строки, в которых не осталось
ни одного надёжного признака объекта.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

SYSTEM_FIELD = "id_трн"

_FIO = "Водитель_фио"
_INN = "Водитель_инн"
_DL = "ву_серия_номер"
_PASSPORT = "паспорт_серия_номер"

_CP_NAME = "контрагент_название"
_CP_FIO = "контрагент_фио"
_CP_INN = "контрагент_инн"
_CP_KPP = "контрагент_кпп"
_CP_OGRN = "контрагент_огрн_огрнип"
_CP_PHONE = "контрагент_телефон"

_VIN = "вин"
_PLATE = "госномер"
_STS_KEYS = ("стс_машина", "стс_прицеп")

# Латинские буквы, которые OCR/модель часто подменяет кириллическими
# (для госномеров), и обратное преобразование (для VIN).
_LATIN_TO_CYRILLIC = str.maketrans(
    {
        "A": "А", "B": "В", "E": "Е", "H": "Н", "K": "К",
        "M": "М", "O": "О", "P": "Р", "C": "С", "T": "Т",
        "X": "Х", "Y": "У", "a": "а", "e": "е", "o": "о",
        "p": "р", "c": "с", "x": "х", "y": "у",
    }
)
_CYRILLIC_TO_LATIN = str.maketrans(
    {
        "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M",
        "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T",
        "У": "Y", "Х": "X", "а": "A", "в": "B", "е": "E",
        "к": "K", "м": "M", "н": "H", "о": "O", "р": "P",
        "с": "C", "т": "T", "у": "Y", "х": "X",
    }
)

_PLATE_RE = re.compile(r"^[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}$")
_TRAILER_PLATE_RE = re.compile(r"^[АВЕКМНОРСТУХ]{2}\d{4}\d{2,3}$")

# OCR-подписи полей, которые модель иногда принимает за значение.
_VEHICLE_NOISE = {
    "tun tc",
    "тип тс",
    "тип",
    "type",
    "категория",
    "категория тс",
    "марка",
    "модель",
}

_CP_ID_LENGTHS = {
    _CP_INN: {10, 12},
    _CP_KPP: {9},
    _CP_OGRN: {13, 15},
}

# Минимум полей, по которым запись вообще можно считать объектом раздела.
_TAB_ANCHORS = {
    "transportations": ("номер_трн",),
    "cargo": ("наименование",),
    "route": ("точка_загрузки", "точка_выгрузки"),
    "cost": (
        "стоимость_тип_операции",
        "стоимость_сумма_без_ндс",
        "стоимость_сумма_с_ндс",
        "стоимость_сумма_ндс",
    ),
    "events": ("дата_время", "тип_события"),
}


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def _values(row: dict[str, Any]) -> dict[str, Any]:
    """Поля строки: у сохранённой строки они в ``values``, у новой — снаружи."""
    values = row.get("values")
    return values if isinstance(values, dict) else row


def _entry(values: dict[str, Any], key: str) -> dict[str, Any] | None:
    entry = values.get(key)
    return entry if isinstance(entry, dict) else None


def _text(values: dict[str, Any], key: str) -> str:
    entry = _entry(values, key)
    if entry is None or not isinstance(entry.get("value"), str):
        return ""
    return entry["value"].strip()


def _is_manual(values: dict[str, Any], key: str) -> bool:
    entry = _entry(values, key)
    return entry is not None and entry.get("source") == "manual"


def _drop(values: dict[str, Any], key: str) -> None:
    if not _is_manual(values, key):
        values.pop(key, None)


def _set(values: dict[str, Any], key: str, value: str) -> None:
    entry = _entry(values, key)
    if entry is not None and not _is_manual(values, key):
        entry["value"] = value


def _has_filled(row: dict[str, Any]) -> bool:
    values = _values(row)
    return any(
        key != SYSTEM_FIELD
        and isinstance(entry, dict)
        and isinstance(entry.get("value"), str)
        and entry["value"].strip()
        for key, entry in values.items()
    )


# Слова-подписи бланка, которые модель иногда принимает за ФИО.
_NAME_NOISE = {
    "личный",
    "код",
    "личныйкод",
    "фамилия",
    "имя",
    "отчество",
    "подпись",
    "дата",
    "выдачи",
    "паспорт",
    "амчный",
    "коя",
    "коа",
    "пол",
    "рождения",
}


def looks_like_person_name(value: str) -> bool:
    """Похоже ли значение на ФИО, а не на обрывок OCR или топоним."""
    text = (value or "").replace("ё", "е")
    cyrillic = re.findall(r"[А-Яа-я][А-Яа-я\-]{1,}", text)
    latin = re.findall(r"[A-Za-z][A-Za-z\-]{1,}", text)
    cyrillic = [word for word in cyrillic if word.casefold() not in _NAME_NOISE]
    latin = [word for word in latin if word.casefold() not in _NAME_NOISE]
    if len(cyrillic) >= 2:
        return True
    if len(cyrillic) >= 1 and len(latin) >= 1:
        return True
    return len(latin) >= 3


def looks_like_org_name(value: str) -> bool:
    """Есть ли в названии контрагента осмысленное слово."""
    text = (value or "").strip()
    return bool(re.search(r"[A-Za-zА-Яа-яЁё0-9]{2,}", text))


def normalize_vin(value: str) -> str:
    """Привести VIN к латинским символам или вернуть пустую строку.

    Допускаем 16 символов: OCR иногда теряет один знак, но запись всё равно
    относится к конкретному автомобилю.
    """
    text = (value or "").translate(_CYRILLIC_TO_LATIN).upper()
    # В VIN букв O, I, Q не бывает — OCR часто путает их с 0/1.
    text = text.replace("O", "0").replace("Q", "0").replace("I", "1")
    text = re.sub(r"[^A-Z0-9]", "", text)
    # VIN — строго 17 символов; обрезанные 15-значные номера (часто это
    # номер шасси/кузова) за VIN не принимаем.
    if len(text) != 17:
        return ""
    return text


def normalize_plate(value: str) -> str:
    """Привести госномер к формату без пробелов или вернуть пустую строку."""
    text = (value or "").strip().upper().translate(_LATIN_TO_CYRILLIC)
    text = re.sub(r"[\s.\-]+", "", text)
    if _PLATE_RE.match(text) or _TRAILER_PLATE_RE.match(text):
        return text
    return ""


def is_valid_document_number(value: str) -> bool:
    """Серия и номер паспорта/ВУ: не меньше 10 цифр."""
    return len(_digits(value)) >= 10


def is_valid_sts(value: str) -> bool:
    """Номер свидетельства о регистрации ТС состоит из 9–11 цифр."""
    return 9 <= len(_digits(value)) <= 11


def _normalize_phone_value(values: dict[str, Any], key: str) -> None:
    """Оставить в телефоне только цифры; короткий/битый номер убрать."""
    phone = _text(values, key)
    if not phone:
        return
    digits = _digits(phone)
    if len(digits) not in {10, 11}:
        _drop(values, key)
        return
    _set(values, key, digits)


def is_valid_date(value: str) -> bool:
    """Дата в формате ДД.ММ.ГГГГ и существующая в календаре."""
    text = (value or "").strip()
    if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", text):
        return False
    try:
        parsed = dt.datetime.strptime(text, "%d.%m.%Y")
    except ValueError:
        return False
    return 1900 <= parsed.year <= 2100


def _sanitize_dates(values: dict[str, Any]) -> None:
    """Убрать невалидные даты (например, «14.14.2018» от OCR/модели)."""
    for key in list(values.keys()):
        if "дата" not in key.casefold():
            continue
        value = _text(values, key)
        if value and not is_valid_date(value):
            _drop(values, key)


def _sanitize_counterparty(values: dict[str, Any]) -> None:
    _sanitize_dates(values)
    name = _text(values, _CP_NAME)
    if name and not looks_like_org_name(name):
        _drop(values, _CP_NAME)
    fio = _text(values, _CP_FIO)
    if fio and not looks_like_person_name(fio):
        _drop(values, _CP_FIO)
    for key, lengths in _CP_ID_LENGTHS.items():
        digits = _digits(_text(values, key))
        if digits and len(digits) not in lengths:
            _drop(values, key)
    _normalize_phone_value(values, _CP_PHONE)


def _sanitize_driver(values: dict[str, Any]) -> None:
    _sanitize_dates(values)
    fio = _text(values, _FIO)
    if fio and not looks_like_person_name(fio):
        _drop(values, _FIO)
    inn = _digits(_text(values, _INN))
    if inn and len(inn) not in {10, 12}:
        _drop(values, _INN)
    elif inn:
        _set(values, _INN, inn)
    for key in (_PASSPORT, _DL):
        value = _text(values, key)
        if not value:
            continue
        digits = _digits(value)
        if len(digits) < 10:
            _drop(values, key)
            continue
        # Единый формат: паспорт «1234 567890», ВУ «12 34 567890».
        if key == _PASSPORT:
            _set(values, key, f"{digits[:4]} {digits[4:10]}")
        else:
            _set(values, key, f"{digits[:2]} {digits[2:4]} {digits[4:10]}")
    _normalize_phone_value(values, "Водитель_телефон")
    # ИНН не может совпадать с номером паспорта или ВУ — модель часто
    # записывает номер документа в ИНН водителя.
    inn = _digits(_text(values, _INN))
    if inn and any(
        _digits(_text(values, key)) == inn for key in (_PASSPORT, _DL)
    ):
        _drop(values, _INN)


def _sanitize_vehicle(values: dict[str, Any]) -> None:
    _sanitize_dates(values)
    for key in ("тип", "тип_тс", "марка", "модель"):
        value = _text(values, key)
        if not value:
            continue
        if value.casefold() in _VEHICLE_NOISE:
            _drop(values, key)
        elif not re.search(r"[A-Za-zА-Яа-яЁё]", value):
            digits = _digits(value)
            if key in ("марка", "модель"):
                # Цифровая марка/модель бывает на бланке (например,
                # «28188-0000010», «270700»), но не длинный номер документа.
                if len(digits) >= 9 and not re.search(r"[^0-9\s]", value):
                    _drop(values, key)
            else:
                # В типе ТС только цифр быть не может.
                _drop(values, key)
    vin = _text(values, _VIN)
    if vin:
        normalized = normalize_vin(vin)
        if normalized:
            _set(values, _VIN, normalized)
        else:
            _drop(values, _VIN)
    plate = _text(values, _PLATE)
    if plate:
        normalized = normalize_plate(plate)
        if normalized:
            _set(values, _PLATE, normalized)
        else:
            _drop(values, _PLATE)
    for key in _STS_KEYS:
        value = _text(values, key)
        if value and not is_valid_sts(value):
            _drop(values, key)


def _has_anchor(tab_key: str, values: dict[str, Any]) -> bool:
    anchors = _TAB_ANCHORS.get(tab_key)
    if anchors is None:
        return True
    return any(_text(values, key) for key in anchors)


def _has_manual(values: dict[str, Any]) -> bool:
    return any(
        isinstance(entry, dict) and entry.get("source") == "manual"
        for entry in values.values()
    )


def sanitize_rows(
    tab_key: str,
    rows: list[Any],
) -> list[dict[str, Any]]:
    """Почистить строки раздела и убрать записи без надёжных признаков."""
    result: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        stored = isinstance(row.get("values"), dict)
        values = _values(row)
        if _has_manual(values):
            # Ручные значения не трогаем и не выбрасываем их строку.
            result.append(row)
            continue
        had_ocr = any(
            isinstance(entry, dict) and entry.get("source") == "ocr"
            for entry in values.values()
        )

        if tab_key == "counterparties":
            _sanitize_counterparty(values)
            keep = any(
                _text(values, key)
                for key in (_CP_NAME, _CP_FIO, _CP_INN, _CP_OGRN)
            )
        elif tab_key == "drivers":
            _sanitize_driver(values)
            keep = any(
                _text(values, key)
                for key in (_FIO, _INN, _PASSPORT, _DL)
            )
        elif tab_key == "vehicles":
            _sanitize_vehicle(values)
            keep = any(
                _text(values, key)
                for key in (_VIN, _PLATE, *_STS_KEYS)
            )
        else:
            keep = _has_anchor(tab_key, values)

        if stored:
            # Пустые строки-заглушки и строки, добавленные пользователем,
            # сохраняем. Запись, ставшую пустой после чистки OCR, убираем.
            if keep or row.get("placeholder") or not had_ocr:
                result.append(row)
        elif keep:
            result.append(row)
    return result
