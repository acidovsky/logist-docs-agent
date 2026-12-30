"""Хранение и сборка полей сделки по вкладкам из ODS."""

import copy
import re
import uuid
from typing import Any, Optional

from sqlmodel import Session

from ..field_schema import (
    FIELD_TABS,
    SYSTEM_FIELD,
    TAB_BY_KEY,
    normalize_person_name,
)
from ..models import DealFields, Document, utcnow
from .field_extractor import extract_fields, is_legal_form
from .field_quality import sanitize_rows


def _empty_value() -> dict[str, Any]:
    """Пустое значение поля."""
    return {
        "value": None,
        "confidence": None,
        "source": "empty",
        "source_document_id": None,
    }


def _new_row(deal_id: int, placeholder: bool = False) -> dict[str, Any]:
    """Создать новую строку с системным идентификатором сделки.

    Заглушка — автоматически созданная пустая строка. Она видна только
    когда в разделе нет ни одной записи со значениями.
    """
    return {
        "id": uuid.uuid4().hex,
        "placeholder": placeholder,
        "values": {
            SYSTEM_FIELD: {
                "value": str(deal_id),
                "confidence": None,
                "source": "system",
                "source_document_id": None,
            }
        },
    }


def empty_payload(deal_id: int) -> dict[str, Any]:
    """Создать пустой набор вкладок с одной строкой-заглушкой в каждой."""
    return {
        "tabs": {
            tab["key"]: [_new_row(deal_id, placeholder=True)]
            for tab in FIELD_TABS
        }
    }


# Роль — положение стороны в сделке, а не форма регистрации. В договоре
# аренды две стороны: если одна — арендатор, вторая — арендодатель.
_COUNTERPARTY_ROLE = "контрагент_роль"
_COUNTERPARTY_TYPE = "контрагент_тип_лица"
_LEASE_ROLES = {"арендатор": "арендодатель", "арендодатель": "арендатор"}


def _role_key(value: Any) -> str:
    """Нормализовать роль для сравнения."""
    text = str(value or "").casefold().replace("ё", "е")
    return re.sub(r"[^a-zа-я]+", " ", text).strip()


def _clean_roles(payload: dict[str, Any]) -> None:
    """Перенести форму регистрации из роли в тип лица, не трогая ручные значения."""
    for row in payload.get("tabs", {}).get("counterparties", []):
        if not isinstance(row, dict) or row.get("placeholder"):
            continue
        values = row.get("values", {})
        entry = values.get(_COUNTERPARTY_ROLE)
        if (
            not isinstance(entry, dict)
            or entry.get("source") == "manual"
            or not is_legal_form(entry.get("value") or "")
        ):
            continue
        current_type = values.get(_COUNTERPARTY_TYPE)
        if not isinstance(current_type, dict) or not str(current_type.get("value") or "").strip():
            values[_COUNTERPARTY_TYPE] = dict(entry)
        del values[_COUNTERPARTY_ROLE]


def _infer_lease_roles(payload: dict[str, Any]) -> None:
    """Вычислить роль второй стороны договора аренды по роли первой."""
    rows = [
        row
        for row in payload.get("tabs", {}).get("counterparties", [])
        if isinstance(row, dict)
        and not row.get("placeholder")
        and _row_has_values(row)
    ]
    anchors = {
        role
        for row in rows
        if (role := _role_key(_value(row, _COUNTERPARTY_ROLE))) in _LEASE_ROLES
    }
    if len(anchors) != 1:
        return
    inferred = _LEASE_ROLES[next(iter(anchors))]
    for row in rows:
        entry = row.get("values", {}).get(_COUNTERPARTY_ROLE)
        if isinstance(entry, dict) and entry.get("source") == "manual":
            continue
        current = _role_key(_value(row, _COUNTERPARTY_ROLE))
        if current in _LEASE_ROLES:
            continue
        # Не перезаписываем осмысленную роль («Партнер», «Получатель» и т.п.):
        # роль второй стороны выводим только для пустой или ошибочной записи.
        if current and not is_legal_form(current):
            continue
        if not any(
            _value(row, key)
            for key in (_COUNTERPARTY_NAME, _COUNTERPARTY_FIO)
        ):
            continue
        row["values"][_COUNTERPARTY_ROLE] = {
            "value": inferred.capitalize(),
            "confidence": 0.8,
            "source": "derived",
            "source_document_id": (
                entry.get("source_document_id") if isinstance(entry, dict) else None
            ),
        }


_DRIVER_IDENTITY_KEYS = (
    "Водитель_инн",
    "паспорт_серия_номер",
    "ву_серия_номер",
    "Водитель_телефон",
)


def _clean_driver_conflicts(payload: dict[str, Any]) -> None:
    """Убрать невозможные совпадения номеров у водителей.

    Модель иногда записывает номер СТС/паспорта/ВУ в ИНН водителя или
    приписывает один паспорт двум разным ФИО. Ручные значения не трогаем.
    """
    tabs = payload.get("tabs", {})
    vehicle_ids: set[str] = set()
    for row in tabs.get("vehicles", []):
        if not isinstance(row, dict):
            continue
        for key in ("стс_машина", "стс_прицеп", "вин", "госномер"):
            digits = _digits(_value(row, key))
            if len(digits) >= 6:
                vehicle_ids.add(digits)

    drivers = [
        row for row in tabs.get("drivers", []) if isinstance(row, dict)
    ]
    if not drivers:
        return

    # 1. ИНН, равный номеру паспорта/ВУ/СТС — это номер документа, а не ИНН.
    for row in drivers:
        values = row.get("values", {})
        entry = values.get("Водитель_инн")
        if not isinstance(entry, dict) or entry.get("source") == "manual":
            continue
        inn = _digits(_value(row, "Водитель_инн"))
        if len(inn) < 6:
            continue
        if inn in vehicle_ids or any(
            _digits(_value(row, key)) == inn
            for key in ("паспорт_серия_номер", "ву_серия_номер")
        ):
            values.pop("Водитель_инн", None)

    # 2. Один паспорт/ВУ у двух разных ФИО: оставляем его у более
    # заполненной записи (с ручными значениями и другими полями).
    for key in ("паспорт_серия_номер", "ву_серия_номер"):
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in drivers:
            digits = _digits(_value(row, key))
            if len(digits) >= 10:
                groups.setdefault(digits, []).append(row)
        for rows in groups.values():
            if len(rows) < 2:
                continue
            owner = max(
                rows,
                key=lambda row: (
                    _manual_count(row),
                    _filled_count(row),
                    1 if row.get("doc_sets") else 0,
                ),
            )
            for row in rows:
                if row is owner:
                    continue
                entry = row.get("values", {}).get(key)
                if isinstance(entry, dict) and entry.get("source") != "manual":
                    row["values"].pop(key, None)

    # 3. OCR-строка только с ФИО (без идентификаторов) не нужна, если в
    # сделке есть полноценный водитель хотя бы с одним идентификатором.
    has_full_driver = any(
        any(_digits(_value(row, key)) for key in _DRIVER_IDENTITY_KEYS)
        for row in drivers
    )
    if has_full_driver:
        kept = []
        for row in drivers:
            values = row.get("values", {})
            has_manual = any(
                isinstance(entry, dict) and entry.get("source") == "manual"
                for entry in values.values()
            )
            has_id = any(
                _digits(_value(row, key)) for key in _DRIVER_IDENTITY_KEYS
            )
            has_name = bool(_value(row, "Водитель_фио"))
            has_ocr = any(
                isinstance(entry, dict) and entry.get("source") == "ocr"
                for entry in values.values()
            )
            if (
                row.get("placeholder")
                or has_manual
                or has_id
                or not has_name
                or not has_ocr
            ):
                kept.append(row)
        tabs["drivers"] = kept


def _normalize_payload(payload: dict[str, Any], deal_id: int) -> dict[str, Any]:
    """Привести сохранённые данные к актуальной схеме."""
    tabs = payload.setdefault("tabs", {})
    for tab in FIELD_TABS:
        rows = tabs.get(tab["key"])
        if not isinstance(rows, list):
            rows = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if not isinstance(row.get("id"), str) or not row["id"]:
                row["id"] = uuid.uuid4().hex
            if not isinstance(row.get("values"), dict):
                row["values"] = {}
            row["values"].setdefault(
                SYSTEM_FIELD,
                {
                    "value": str(deal_id),
                    "confidence": None,
                    "source": "system",
                    "source_document_id": None,
                },
            )
        if not rows:
            rows = [_new_row(deal_id, placeholder=True)]
        for row in rows:
            doc_sets = row.get("doc_sets")
            if isinstance(doc_sets, str):
                doc_sets = [doc_sets]
            if not isinstance(doc_sets, list):
                doc_sets = []
            normalized_sets: list[str] = []
            for item in doc_sets:
                if not isinstance(item, str):
                    continue
                key = _document_set_key(item)
                if key and key not in normalized_sets:
                    normalized_sets.append(key)
            row["doc_sets"] = normalized_sets

        if tab["key"] == "drivers":
            for row in rows:
                values = row.get("values", {})
                old_series = _value(row, _OLD_DRIVER_DL_SERIES)
                old_number = _value(row, _OLD_DRIVER_DL_NUMBER)
                if old_series or old_number:
                    if not _value(row, _DRIVER_DL_FULL):
                        digits = _digits(old_series) + _digits(old_number)
                        if len(digits) >= 10:
                            values[_DRIVER_DL_FULL] = {
                                "value": f"{digits[:2]} {digits[2:4]} {digits[4:10]}",
                                "confidence": 0.8,
                                "source": "ocr",
                                "source_document_id": None,
                            }
                    values.pop(_OLD_DRIVER_DL_SERIES, None)
                    values.pop(_OLD_DRIVER_DL_NUMBER, None)
                entry = values.get(_DRIVER_FIO)
                if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                    entry["value"] = normalize_person_name(entry["value"])
        elif tab["key"] == "counterparties":
            for row in rows:
                entry = row.get("values", {}).get(_COUNTERPARTY_FIO)
                if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                    entry["value"] = normalize_person_name(entry["value"])
        rows = sanitize_rows(tab["key"], rows)
        if not rows:
            rows = [_new_row(deal_id, placeholder=True)]
        identity_fn, id_order = TAB_IDENTITIES[tab["key"]]
        rows = _consolidate_entities(rows, identity_fn, id_order)
        if tab["key"] == "drivers":
            rows = _drop_unlabeled_drivers(rows)
        if not rows:
            rows = [_new_row(deal_id, placeholder=True)]
        tabs[tab["key"]] = rows

    # Роль контрагента — это его положение в сделке, а не форма регистрации.
    _clean_roles(payload)
    _infer_lease_roles(payload)
    # Один номер не должен дублироваться в несвязанных полях/записях.
    _clean_driver_conflicts(payload)

    # Удаляем вкладки, которых больше нет в схеме.
    for key in list(tabs.keys()):
        if key not in TAB_BY_KEY:
            del tabs[key]
    return payload


def get_or_create(session: Session, deal_id: int) -> DealFields:
    """Получить хранилище полей сделки, создав его при первом обращении."""
    record = session.get(DealFields, deal_id)
    if record is None:
        record = DealFields(deal_id=deal_id, rows=empty_payload(deal_id))
        session.add(record)
        session.commit()
        session.refresh(record)
    else:
        original = copy.deepcopy(record.rows)
        changed = _normalize_payload(original, deal_id)
        if changed != record.rows:
            record.rows = changed
            session.add(record)
            session.commit()
    return record


def _row_has_values(row: dict[str, Any]) -> bool:
    """Проверить, что в строке есть заполненное поле кроме системного ID."""
    values = row.get("values", {})
    if not isinstance(values, dict):
        return False
    return any(
        key != SYSTEM_FIELD
        and isinstance(entry, dict)
        and isinstance(entry.get("value"), str)
        and bool(entry["value"].strip())
        for key, entry in values.items()
    )


def get_tab_counts(session: Session, deal_id: int) -> dict[str, int]:
    """Посчитать значимые записи по разделам для бейджей сделки.

    Пустые строки-заглушки не учитываются: зелёный бейдж означает, что в
    разделе есть хотя бы одна запись с заполненными полями.
    """
    counts = {tab["key"]: 0 for tab in FIELD_TABS}
    record = session.get(DealFields, deal_id)
    if record is None:
        return counts
    tabs = (record.rows or {}).get("tabs", {})
    if not isinstance(tabs, dict):
        return counts
    for key in counts:
        rows = tabs.get(key)
        if isinstance(rows, list):
            counts[key] = sum(1 for row in rows if _row_has_values(row))
    return counts


_DRIVER_FIO = "Водитель_фио"
_DRIVER_INN = "Водитель_инн"
_DRIVER_DL_FULL = "ву_серия_номер"
_DRIVER_PASSPORT = "паспорт_серия_номер"
_OLD_DRIVER_DL_SERIES = "серия_ву"
_OLD_DRIVER_DL_NUMBER = "номер_ву"

_VEHICLE_VIN = "вин"
_VEHICLE_PLATE = "госномер"
_VEHICLE_STS = "стс_машина"
_VEHICLE_STS_TRAILER = "стс_прицеп"
_VEHICLE_MODEL = "марка"

# OCR часто подменяет кириллические буквы в госномере латинскими.
_PLATE_TRANSLATE = str.maketrans(
    {
        "A": "А", "B": "В", "E": "Е", "H": "Н", "K": "К",
        "M": "М", "O": "О", "P": "Р", "C": "С", "T": "Т",
        "X": "Х", "a": "а", "e": "е", "o": "о", "p": "р",
        "c": "с", "x": "х",
    }
)


def _value(row: dict[str, Any], key: str) -> str:
    """Вернуть строковое значение поля строки."""
    entry = row.get("values", {}).get(key)
    if isinstance(entry, dict) and isinstance(entry.get("value"), str):
        return entry["value"].strip()
    return ""


def _digits(value: str) -> str:
    """Оставить только цифры."""
    return re.sub(r"\D", "", value)


def _document_set_key(filename: str) -> str:
    """Ключ комплекта документов по имени файла.

    Файлы «СТС779 ОР 193 1.jpeg» и «СТС779 ОР 193 2.jpeg», «Допог 1 стр»
    и «Допог 2 стр» — страницы одного документа, поэтому их строки можно
    смело дополнять друг друга. Номер страницы отбрасывается, остальное
    название сохраняется. Порядковые номера в скобках, наоборот,
    сохраняются: «PHOTO (4)» и «PHOTO (5)» — разные фотографии.
    """
    stem = re.sub(r"\.[^.]+$", "", (filename or "").casefold()).strip()
    # Имя файла может уже содержать префикс времени от предыдущей загрузки.
    stem = re.sub(r"^\d{14,}_?", "", stem)
    # «1 стр», «стр. 2», «page 3», «л. 2» — явные номера страниц.
    stem = re.sub(
        r"\b(?:стр|страница|страницы|page|pages|л|лист)\.?\s*\d{1,2}\b",
        "",
        stem,
    )
    stem = re.sub(
        r"\b\d{1,2}\s*(?:стр|страница|страницы|page|pages|лист)\.?\b",
        "",
        stem,
    )
    stem = re.sub(r"(?<=[a-zа-я])\d{1,2}(?=\s|$)", "", stem)
    # «СТС 1» на конце имени тоже номер страницы.
    stem = re.sub(r"\s+\d{1,2}\s*$", "", stem.strip())
    stem = re.sub(r"[\s_\-]+", "", stem)
    # Уже сохранённый ключ мог склеить номер и страницу: «стс779ор1931».
    stem = re.sub(r"(?<=[a-zа-я])(\d{3})(\d{1,2})$", r"\1", stem)
    return stem


def _row_doc_sets(row: dict[str, Any]) -> set[str]:
    """Наборы документов, из которых собрана строка."""
    values = row.get("doc_sets")
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        return set()
    return {item for item in values if isinstance(item, str) and item}


def _norm_text(value: str) -> str:
    """Привести текст к нижнему регистру и убрать пунктуацию."""
    text = (value or "").casefold().replace("ё", "е")
    text = re.sub(r"[^0-9a-zа-я]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_LEGAL_PREFIXES = (
    "индивидуальный предприниматель",
    "индивидуальныйпредприниматель",
    "ооо",
    "оао",
    "пао",
    "ао",
    "ип",
)


def _entity_name(value: str) -> str:
    """Название контрагента или ФИО без префикса организационно-правовой формы."""
    text = _norm_text(value)
    for prefix in _LEGAL_PREFIXES:
        if text.startswith(prefix + " "):
            return text[len(prefix) :].strip()
    return text


def _edit_distance(left: str, right: str, limit: int) -> int:
    """Расстояние Левенштейна с ранним выходом при превышении лимита."""
    if left == right:
        return 0
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    previous = list(range(len(right) + 1))
    for row_index, left_char in enumerate(left, 1):
        current = [row_index]
        row_min = row_index
        for col_index, right_char in enumerate(right, 1):
            cost = 0 if left_char == right_char else 1
            value = min(
                previous[col_index] + 1,
                current[col_index - 1] + 1,
                previous[col_index - 1] + cost,
            )
            current.append(value)
            row_min = min(row_min, value)
        if row_min > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _labels_match(left_labels: set[str], right_labels: set[str]) -> bool:
    """Сравнить подписи с учётом опечаток OCR («Варанов» — «Баранов»)."""
    for left in left_labels:
        for right in right_labels:
            if left == right:
                return True
            shortest = min(len(left), len(right))
            if shortest < 6:
                continue
            limit = 2 if shortest >= 10 else 1
            if _edit_distance(left, right, limit) <= limit:
                return True
    return False


def _ids_related(kind: str, left: str, right: str) -> bool:
    """Сравнить номера: OCR часто теряет или подменяет 1-2 символа."""
    if not left or not right:
        return False
    if left == right:
        return True
    shortest = min(len(left), len(right))
    if shortest >= 4 and (
        left.endswith(right)
        or right.endswith(left)
        or left.startswith(right)
        or right.startswith(left)
    ):
        return True
    if shortest >= 6 and _edit_distance(left, right, 2) <= 2:
        return True
    return False


def _identity(
    labels: set[str],
    ids: dict[str, set[str]],
    doc_sets: set[str],
    label_merge: bool = True,
) -> dict[str, Any]:
    """Признаки записи для объединения дублей.

    `label_merge=False` означает, что совпадение подписи само по себе не
    достаточно: так сравниваются груз, маршрут, ТС и события, где одинаковое
    название может относиться к разным объектам.
    """
    return {
        "labels": labels,
        "ids": ids,
        "doc_sets": doc_sets,
        "label_merge": label_merge,
    }


def _driver_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Собрать опознавательные признаки одной записи водителя."""
    name = _entity_name(_value(row, _DRIVER_FIO))
    ids: dict[str, set[str]] = {}
    for kind, key in (
        ("inn", _DRIVER_INN),
        ("passport", _DRIVER_PASSPORT),
        ("vu", _DRIVER_DL_FULL),
    ):
        value = _digits(_value(row, key))
        if value:
            ids.setdefault(kind, set()).add(value)
    return _identity({name} if name else set(), ids, _row_doc_sets(row))


def _vehicle_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Собрать опознавательные признаки одной записи транспорта."""
    model = _norm_text(_value(row, _VEHICLE_MODEL))
    ids: dict[str, set[str]] = {}
    vin = re.sub(r"[^A-Z0-9]", "", _value(row, _VEHICLE_VIN).upper())
    if vin:
        ids["vin"] = {vin}

    plate = _value(row, _VEHICLE_PLATE).upper().translate(_PLATE_TRANSLATE)
    plate = re.sub(r"[^А-Я0-9]", "", plate)
    if plate:
        ids["plate"] = {plate}

    for key in (_VEHICLE_STS, _VEHICLE_STS_TRAILER):
        number = _digits(_value(row, key))
        if number:
            ids.setdefault("sts", set()).add(number)

    # Две разные машины могут быть одной марки, поэтому подпись не слипает.
    return _identity(
        {model} if model else set(), ids, _row_doc_sets(row), label_merge=False
    )


def _vehicle_requirement_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Требование к транспорту определяет тип кузова плюс грузоподъёмность.

    Повторный импорт одной и той же заявки должен обновлять ту же строку
    требования, а не плодить дубли с теми же параметрами.
    """
    body = _norm_text(_value(row, "тип_тс")) or _norm_text(_value(row, "тип"))
    capacity = _digits(_value(row, "грузоподъемность"))
    signature = "|".join(part for part in (body, capacity) if part)
    ids = {"requirement": {signature}} if signature else {}
    return _identity(
        {body} if body else set(), ids, _row_doc_sets(row), label_merge=False
    )


_COUNTERPARTY_FIO = "контрагент_фио"
_COUNTERPARTY_NAME = "контрагент_название"
_COUNTERPARTY_INN = "контрагент_инн"
_COUNTERPARTY_KPP = "контрагент_кпп"
_COUNTERPARTY_OGRN = "контрагент_огрн_огрнип"
_COUNTERPARTY_PHONE = "контрагент_телефон"


def _counterparty_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Объединить ИП и физлицо, названия и ФИО одного контрагента."""
    labels = {
        name
        for key in (_COUNTERPARTY_FIO, _COUNTERPARTY_NAME)
        if (name := _entity_name(_value(row, key)))
    }
    ids: dict[str, set[str]] = {}
    for kind, key in (
        ("inn", _COUNTERPARTY_INN),
        ("ogrn", _COUNTERPARTY_OGRN),
        ("kpp", _COUNTERPARTY_KPP),
    ):
        value = _digits(_value(row, key))
        if value:
            ids.setdefault(kind, set()).add(value)
    phone = _digits(_value(row, _COUNTERPARTY_PHONE))
    if len(phone) >= 10:
        ids["phone"] = {phone[-10:]}
    return _identity(labels, ids, _row_doc_sets(row))


_TRN_NUMBER = "номер_трн"


def _transportation_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Перевозку определяет номер ТРН, а не направление."""
    ids: dict[str, set[str]] = {}
    number = _norm_text(_value(row, _TRN_NUMBER))
    if number:
        ids["trn"] = {number}
    return _identity(set(), ids, _row_doc_sets(row), label_merge=False)


_CARGO_NAME = "наименование"
_CARGO_MASS_B = "масса_брутто"
_CARGO_MASS_N = "масса_нетто"
_CARGO_PLACES = "количество_мест"
_CARGO_TARE = "вид_тары"


def _cargo_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Одинаковое название груза само по себе не означает один и тот же груз."""
    name = _norm_text(_value(row, _CARGO_NAME))
    mass = _digits(_value(row, _CARGO_MASS_B)) or _digits(_value(row, _CARGO_MASS_N))
    places = _digits(_value(row, _CARGO_PLACES))
    tare = _norm_text(_value(row, _CARGO_TARE))
    ids: dict[str, set[str]] = {}
    if name and (mass or places or tare):
        ids["cargo"] = {"|".join((name, mass, places, tare))}
    return _identity(
        {name} if name else set(), ids, _row_doc_sets(row), label_merge=False
    )


_ROUTE_LOAD = "точка_загрузки"
_ROUTE_UNLOAD = "точка_выгрузки"


def _route_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Маршрут определяют точки загрузки и выгрузки."""
    pair = "|".join(
        part
        for key in (_ROUTE_LOAD, _ROUTE_UNLOAD)
        if (part := _norm_text(_value(row, key)))
    )
    ids = {"route": {pair}} if pair else {}
    return _identity(
        {pair} if pair else set(), ids, _row_doc_sets(row), label_merge=False
    )


_COST_TYPE = "стоимость_тип_операции"
_COST_SUM_NET = "стоимость_сумма_без_ндс"
_COST_SUM_GROSS = "стоимость_сумма_с_ндс"
_COST_SUM_NDS = "стоимость_сумма_ндс"


def _cost_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Стоимость определяют тип операции плюс суммы, а не только тип."""
    operation = _norm_text(_value(row, _COST_TYPE))
    sums = [_digits(_value(row, key)) for key in (_COST_SUM_NET, _COST_SUM_GROSS, _COST_SUM_NDS)]
    signature = "|".join([operation, *sums]).strip("|")
    ids = {"cost": {signature}} if signature else {}
    return _identity(
        {operation} if operation else set(),
        ids,
        _row_doc_sets(row),
        label_merge=False,
    )


_EVENT_DATE = "дата_время"
_EVENT_TYPE = "тип_события"
_EVENT_ACTION = "действие"


def _events_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Событие определяют дата, тип и действие."""
    signature = "|".join(
        part
        for key in (_EVENT_DATE, _EVENT_TYPE, _EVENT_ACTION)
        if (part := _norm_text(_value(row, key)))
    )
    ids = {"event": {signature}} if signature else {}
    return _identity(
        {signature} if signature else set(),
        ids,
        _row_doc_sets(row),
        label_merge=False,
    )


TAB_IDENTITIES: dict[str, tuple[Any, tuple[str, ...]]] = {
    "transportations": (_transportation_identity, ("trn",)),
    "counterparties": (_counterparty_identity, ("inn", "ogrn", "kpp", "phone")),
    "drivers": (_driver_identity, ("inn", "passport", "vu")),
    "vehicles": (_vehicle_identity, ("vin", "plate", "sts")),
    "vehicle_requirements": (_vehicle_requirement_identity, ("requirement",)),
    "cargo": (_cargo_identity, ("cargo",)),
    "route": (_route_identity, ("route",)),
    "cost": (_cost_identity, ("cost",)),
    "events": (_events_identity, ("event",)),
}


def _related(left: str, right: str) -> bool:
    """Сравнить номера: шесть цифр могут быть частью полного номера ВУ."""
    return _ids_related("vu", left, right)


def _ids_conflict(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Проверить, что записи явно описывают разные объекты."""
    for kind, left_values in left["ids"].items():
        right_values = right["ids"].get(kind, set())
        if not left_values or not right_values:
            continue
        if not any(
            _ids_related(kind, a, b) for a in left_values for b in right_values
        ):
            return True
    return False


def _same_entity(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Решить, относятся ли две записи к одному объекту."""
    label_match = _labels_match(left["labels"], right["labels"])
    if left["labels"] and right["labels"] and not label_match:
        return False
    if (
        label_match
        and left.get("label_merge", True)
        and right.get("label_merge", True)
    ):
        # Одинаковое ФИО/название надёжнее расхождений в OCR-номерах.
        return True
    if _ids_conflict(left, right):
        return False
    if left["doc_sets"] & right["doc_sets"]:
        return True
    return any(
        _ids_related(kind, a, b)
        for kind, left_values in left["ids"].items()
        for a in left_values
        for b in right["ids"].get(kind, set())
    )


def _component_identity(identities: list[dict[str, Any]]) -> dict[str, Any]:
    """Собрать признаки группы уже объединённых записей."""
    labels: set[str] = set()
    doc_sets: set[str] = set()
    ids: dict[str, set[str]] = {}
    for item in identities:
        labels.update(item["labels"])
        doc_sets.update(item["doc_sets"])
        for kind, values in item["ids"].items():
            ids.setdefault(kind, set()).update(values)
    return {
        "labels": labels,
        "ids": ids,
        "doc_sets": doc_sets,
        "label_merge": all(item.get("label_merge", True) for item in identities),
    }


def _row_has_manual(row: dict[str, Any]) -> bool:
    """Заполнялась ли строка вручную (в том числе добавленная пользователем)."""
    return any(
        isinstance(entry, dict) and entry.get("source") == "manual"
        for entry in (row.get("values") or {}).values()
    )


def _manual_count(row: dict[str, Any]) -> int:
    """Сколько полей строки заполнено вручную."""
    return sum(
        1
        for entry in row.get("values", {}).values()
        if isinstance(entry, dict) and entry.get("source") == "manual"
    )


def _filled_count(row: dict[str, Any]) -> int:
    """Сколько полей строки заполнено."""
    return sum(
        1
        for entry in row.get("values", {}).values()
        if isinstance(entry, dict)
        and entry.get("source") != "system"
        and isinstance(entry.get("value"), str)
        and entry["value"].strip()
    )


def _merge_values(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Дополнить целевую запись данными другой записи того же объекта."""
    doc_sets = _row_doc_sets(target) | _row_doc_sets(source)
    if doc_sets:
        target["doc_sets"] = list(doc_sets)

    for key, entry in source.get("values", {}).items():
        if key == SYSTEM_FIELD or not isinstance(entry, dict):
            continue
        current = target["values"].get(key)
        if isinstance(current, dict) and current.get("source") == "manual":
            continue
        if not isinstance(current, dict) or not current.get("value"):
            target["values"][key] = entry
        elif entry.get("source") == "manual":
            # Ручное значение из любой записи имеет приоритет над OCR.
            target["values"][key] = entry


def _consolidate_entities(
    rows: list[Any],
    identity_fn,
    id_order: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Свести записи одной сущности из разных документов в одну строку.

    Правила одинаковы для всех разделов: совпадение ФИО/названия, номера или
    комплекта документов (вторая страница). Запись без подписи (только номер)
    может дополнить единственную подписанную запись, если номер не
    противоречит найденным. Разные грузы/маршруты с одинаковым названием не
    сливаются без совпадения номеров или комплекта документов.
    """
    rows = [row for row in rows if isinstance(row, dict)]
    placeholders = [row for row in rows if row.get("placeholder")]
    items = [row for row in rows if not row.get("placeholder")]
    if len(items) < 2:
        return rows

    identities = [identity_fn(row) for row in items]
    # Строки, в которых пользователь вручную заполнил хотя бы одно поле,
    # никогда не склеиваются: добавленная вторая запись не должна исчезать
    # при автосохранении, даже если у неё совпало ФИО/ИНН/название с первой.
    manual = [_row_has_manual(row) for row in items]
    parent = list(range(len(items)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    def groups() -> dict[int, list[int]]:
        result: dict[int, list[int]] = {}
        for index in range(len(items)):
            result.setdefault(find(index), []).append(index)
        return result

    for left in range(len(items)):
        for right in range(left + 1, len(items)):
            if manual[left] or manual[right]:
                continue
            if _same_entity(identities[left], identities[right]):
                union(left, right)

    grouped = groups()
    summaries = {
        root: _component_identity([identities[index] for index in indexes])
        for root, indexes in grouped.items()
    }
    labeled_roots = [
        root for root, summary in summaries.items() if summary["labels"]
    ]
    orphan_roots = [
        root
        for root, summary in summaries.items()
        if not summary["labels"]
        and any(summary["ids"].values())
    ]

    if len(labeled_roots) == 1:
        labeled_root = labeled_roots[0]
        manual_roots = {
            root: any(manual[index] for index in indexes)
            for root, indexes in grouped.items()
        }
        orphans_by_type: dict[str, list[int]] = {}
        for root in orphan_roots:
            summary = summaries[root]
            kind = next(
                (kind for kind in id_order if summary["ids"].get(kind)),
                None,
            )
            if kind is None:
                continue
            orphans_by_type.setdefault(kind, []).append(root)

        for roots in orphans_by_type.values():
            if len(roots) != 1:
                continue
            orphan_root = roots[0]
            if manual_roots.get(labeled_root) or manual_roots.get(orphan_root):
                continue
            current = _component_identity(
                [identities[index] for index in groups()[find(labeled_root)]]
            )
            if not _ids_conflict(current, summaries[orphan_root]):
                union(labeled_root, orphan_root)
        grouped = groups()

    merged: list[dict[str, Any]] = []
    for indexes in grouped.values():
        target_index = max(
            indexes,
            key=lambda index: (
                _manual_count(items[index]),
                _filled_count(items[index]),
                -index,
            ),
        )
        target = items[target_index]
        for index in indexes:
            if index != target_index:
                _merge_values(target, items[index])
        merged.append(target)

    order = {id(row): index for index, row in enumerate(items)}
    merged.sort(key=lambda row: order[id(row)])
    return placeholders + merged


def _consolidate_drivers(rows: list[Any]) -> list[dict[str, Any]]:
    """Свести записи одного водителя в одну."""
    return _consolidate_entities(
        rows, _driver_identity, ("inn", "passport", "vu")
    )


def _consolidate_vehicles(rows: list[Any]) -> list[dict[str, Any]]:
    """Свести записи одного транспортного средства в одну."""
    return _consolidate_entities(
        rows, _vehicle_identity, ("vin", "plate", "sts")
    )


def _visible_rows(rows: list[Any], deal_id: int) -> list[dict[str, Any]]:
    """Скрыть пустые строки-заглушки, если в разделе есть значимые записи.

    Строки, добавленные вручную, остаются видимыми даже пустыми — пользователь
    может их заполнить. Если значимых записей нет, показываем одну заглушку
    с прочерками.
    """
    rows = [row for row in rows if isinstance(row, dict)]
    if not rows:
        return [_new_row(deal_id, placeholder=True)]

    meaningful = [row for row in rows if _row_has_values(row)]
    user_added_empty = [
        row
        for row in rows
        if not row.get("placeholder", True) and not _row_has_values(row)
    ]
    if meaningful:
        return meaningful + user_added_empty

    placeholders = [row for row in rows if row.get("placeholder", True)]
    return (placeholders[:1] + user_added_empty) or [rows[0]]


def build_response(deal_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Собрать ответ для фронтенда по точной схеме из ODS."""
    tabs = payload.get("tabs", {})
    response_tabs: list[dict[str, Any]] = []

    for tab in FIELD_TABS:
        response_rows: list[dict[str, Any]] = []
        for row in _visible_rows(tabs.get(tab["key"], []), deal_id):
            stored = row.get("values", {})
            values: list[dict[str, Any]] = []
            for field in tab["fields"]:
                entry = stored.get(field["key"])
                if not isinstance(entry, dict):
                    entry = _empty_value()
                values.append(
                    {
                        "key": field["key"],
                        "label": field["label"],
                        "value": entry.get("value"),
                        "confidence": entry.get("confidence"),
                        "source": entry.get("source", "empty"),
                        "source_document_id": entry.get("source_document_id"),
                    }
                )
            response_rows.append({"id": row["id"], "values": values})
        response_tabs.append(
            {"key": tab["key"], "label": tab["label"], "rows": response_rows}
        )

    return {"deal_id": deal_id, "tabs": response_tabs}


def _find_row(rows: list[dict[str, Any]], row_id: str) -> Optional[dict[str, Any]]:
    """Найти строку по идентификатору."""
    for row in rows:
        if row.get("id") == row_id:
            return row
    return None


_LABEL_FIELDS = {
    "counterparties": ("контрагент_название", "контрагент_фио"),
    "drivers": ("Водитель_фио",),
}


def _row_label(tab_key: str, values: dict[str, Any]) -> str:
    """Подпись записи (название контрагента или ФИО), если она есть."""
    for key in _LABEL_FIELDS.get(tab_key, ()):
        entry = values.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("value"), str):
            label = _entity_name(entry["value"])
            if label:
                return label
    return ""


def _drop_unlabeled_drivers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Убрать OCR-записи водителей, у которых не распознано ФИО.

    Паспорт без имени не позволяет понять, чей это номер. Если запись не
    слилась с водителем, у которого есть ФИО, показывать её как отдельного
    водителя нельзя. Ручные строки сохраняются.
    """
    result: list[dict[str, Any]] = []
    for row in rows:
        values = row.get("values", {})
        if (
            row.get("placeholder")
            or _row_label("drivers", values)
            or any(
                isinstance(entry, dict) and entry.get("source") == "manual"
                for entry in values.values()
            )
        ):
            result.append(row)
            continue
        if not any(
            isinstance(entry, dict) and entry.get("source") == "ocr"
            for entry in values.values()
        ):
            result.append(row)
    return result


_DRIVER_DL_FIELD = "ву_серия_номер"


def _dl_digits(value: Any) -> str:
    """Цифры значения поля ВУ без пробелов."""
    return re.sub(r"\D", "", str(value or ""))


_DL_FULL_NUMBER_RE = re.compile(r"(?<!\d)(\d{2})\s*(\d{2})?[\s\-]+(\d{6})(?!\d)")


def _find_dl_series_in_documents(session: Session, deal_id: int, number: str) -> str:
    """Найти серию по полному номеру ВУ в OCR уже загруженных документов сделки."""
    docs = session.exec(
        select(Document).where(
            Document.deal_id == deal_id,
            Document.doc_type == "ВУ",
        )
    ).all()
    for doc in docs:
        for match in _DL_FULL_NUMBER_RE.finditer(doc.ocr_text or ""):
            if match.group(3) == number:
                return f"{match.group(1)}{match.group(2) or ''}"
    return ""


def _complete_dl_from_front(
    session: Session,
    deal_id: int,
    payload: dict[str, Any],
    incoming_row: dict[str, Any],
) -> None:
    """Дополнить номер с оборота ВУ серией из лицевой стороны того же удостоверения.

    На обороте крупно печатается только номер (6 цифр). Серию берём сначала
    из уже сохранённой записи водителя с таким же полным номером, иначе —
    из OCR лицевой стороны документа ВУ этой же сделки.
    """
    entry = incoming_row.get(_DRIVER_DL_FIELD)
    if not isinstance(entry, dict):
        return
    value = str(entry.get("value") or "").strip()
    digits = _dl_digits(value)
    if len(digits) != 6:
        return
    for row in payload.get("tabs", {}).get("drivers", []):
        if not isinstance(row, dict) or row.get("placeholder"):
            continue
        existing = (row.get("values") or {}).get(_DRIVER_DL_FIELD)
        if not isinstance(existing, dict):
            continue
        existing_digits = _dl_digits(existing.get("value"))
        if len(existing_digits) == 10 and existing_digits[4:] == digits:
            series = f"{existing_digits[:2]} {existing_digits[2:4]}"
            entry["value"] = f"{series} {digits}"
            return
    series_digits = _find_dl_series_in_documents(session, deal_id, digits)
    if series_digits:
        entry["value"] = f"{series_digits[:2]} {series_digits[2:]} {digits}"


def merge_document(
    session: Session,
    deal_id: int,
    document: Document,
    tab_key: str | None = None,
) -> None:
    """Извлечь поля документа в указанный раздел (или во все, если не задан)."""
    extracted = extract_fields(document.ocr_text or "", document.doc_type, tab_key)
    record = get_or_create(session, deal_id)
    payload = _normalize_payload(copy.deepcopy(record.rows), deal_id)

    # Вкладки, добавленные vision (например, СТС из составного PDF, которое
    # классифицировано как ВУ): их тоже нужно обработать, а не отбрасывать.
    vision_tabs: set[str] = set()
    # Для паспорта, ВУ и СТС дополнительно распознаём бланк по изображению
    # (DeepSeek vision): даже если одно поле заполнено, на скане могут быть
    # другие документы (составной PDF, паспорт на фото «ВУ» и т.п.).
    if document.doc_type in {"Паспорт", "ВУ", "СТС"}:
        try:
            from . import vision_extractor

            if vision_extractor.enabled():
                vision_fields = vision_extractor.extract_fields(
                    document.file_path, document.doc_type
                )
                name = (document.filename or "").casefold()
                allow_drivers = document.doc_type in {"Паспорт", "ВУ"} or any(
                    marker in name for marker in ("паспорт", "вод", "ву")
                )
                allow_vehicles = document.doc_type == "СТС" or "стс" in name
                existing_drivers = [
                    (row, _value(row, "Водитель_фио"))
                    for row in (payload.get("tabs", {}).get("drivers") or [])
                    if isinstance(row, dict) and _value(row, "Водитель_фио")
                ]
                for vtab, vvals in vision_fields.items():
                    if vtab == "drivers" and not allow_drivers:
                        continue
                    if vtab == "vehicles" and not allow_vehicles:
                        continue
                    if vtab == "drivers" and len(existing_drivers) == 1:
                        existing_row, fio_value = existing_drivers[0]
                        needs_passport = "паспорт" in (
                            document.doc_type.casefold() + " " + name
                        )
                        needs_dl = document.doc_type == "ВУ" or "вод" in name
                        target_field = (
                            "паспорт_серия_номер"
                            if needs_passport
                            else ("ву_серия_номер" if needs_dl else "")
                        )
                        if target_field and not _value(
                            existing_row, target_field
                        ):
                            # Привязываем паспорт/ВУ к уже существующему
                            # водителю, а не создаём нового по ФИО с фото.
                            vvals["Водитель_фио"] = fio_value
                    rows = extracted.setdefault(vtab, [])
                    if not rows or not isinstance(rows[0], dict):
                        rows.insert(0, {})
                    if vtab != tab_key:
                        vision_tabs.add(vtab)
                    for field_key, value in vvals.items():
                        existing = rows[0].get(field_key)
                        if isinstance(existing, dict) and existing.get("value"):
                            # Номер СТС из vision надёжнее: LLM иногда пишет
                            # туда номер кузова, и страницы СТС не сливаются.
                            if (
                                field_key == "стс_машина"
                                and _digits(str(existing["value"]))
                                != _digits(value)
                            ):
                                rows[0][field_key] = {
                                    "value": value,
                                    "confidence": 0.95,
                                }
                            continue
                        rows[0][field_key] = {
                            "value": value,
                            "confidence": 0.9,
                        }
        except Exception:  # noqa: BLE001 — vision не должен ломать импорт
            logger.exception(
                "Vision-разбор документа %s не удался", document.filename
            )

    if not extracted:
        return

    for extracted_tab_key, extracted_rows in extracted.items():
        # Дополнительная защита: даже если модель вернула другие вкладки,
        # документ заполняет только выбранный раздел.
        if (
            tab_key
            and extracted_tab_key != tab_key
            and extracted_tab_key not in vision_tabs
        ):
            continue
        tab = TAB_BY_KEY.get(extracted_tab_key)
        if tab is None:
            continue
        rows = payload["tabs"].setdefault(extracted_tab_key, [])
        identity_field = tab["identity_field"]

        for extracted_row in extracted_rows:
            cleaned: dict[str, dict[str, Any]] = {}
            for key, entry in extracted_row.items():
                if key == SYSTEM_FIELD or key not in {
                    field["key"] for field in tab["fields"]
                }:
                    continue
                if not isinstance(entry, dict) or not isinstance(
                    entry.get("value"), str
                ):
                    continue
                value = entry["value"].strip()
                if not value:
                    continue
                cleaned[key] = {
                    "value": value,
                    "confidence": entry.get("confidence"),
                    "source": "ocr",
                    "source_document_id": document.id,
                }
            if not cleaned:
                continue

            if extracted_tab_key == "drivers" and document.doc_type == "ВУ":
                _complete_dl_from_front(session, deal_id, payload, cleaned)

            # Оборот ВУ без ФИО: если серия дополнилась из лицевой стороны,
            # номер относится к уже существующей записи этого водителя —
            # не создаём отдельную безымянную строку (её потом уберёт
            # _drop_unlabeled_drivers вместе с номером).
            if extracted_tab_key == "drivers" and _DRIVER_DL_FIELD in cleaned:
                merged_digits = _dl_digits(
                    cleaned[_DRIVER_DL_FIELD].get("value")
                )
                if len(merged_digits) == 10:
                    dl_target = None
                    for row in rows:
                        if row.get("placeholder"):
                            continue
                        current = (
                            (row.get("values") or {})
                            .get(_DRIVER_DL_FIELD, {})
                            .get("value")
                        )
                        if (
                            isinstance(current, str)
                            and _dl_digits(current) == merged_digits
                        ):
                            dl_target = row
                            break
                    if dl_target is not None:
                        target = dl_target
                        doc_key = _document_set_key(document.filename or "")
                        if doc_key:
                            target.setdefault("doc_sets", [])
                            if doc_key not in target["doc_sets"]:
                                target["doc_sets"].append(doc_key)
                        for key, entry in cleaned.items():
                            existing = target["values"].get(key)
                            if isinstance(existing, dict) and (
                                existing.get("source") == "manual"
                                or existing.get("value")
                            ):
                                continue
                            target["values"][key] = entry
                        continue

            identity_value = cleaned.get(identity_field, {}).get("value")
            incoming_label = _row_label(extracted_tab_key, cleaned)
            target = None
            if identity_value:
                needle = identity_value.casefold()
                for row in rows:
                    current = row["values"].get(identity_field, {}).get("value")
                    if not isinstance(current, str) or current.casefold() != needle:
                        continue
                    # Одинаковый номер при разных названиях/ФИО — это две
                    # разные стороны договора, а не одна запись.
                    current_label = _row_label(
                        extracted_tab_key, row.get("values", {})
                    )
                    if (
                        incoming_label
                        and current_label
                        and not _labels_match(
                            {incoming_label}, {current_label}
                        )
                    ):
                        continue
                    target = row
                    break
            if target is None:
                target = _new_row(deal_id)
                rows.append(target)

            # Помечаем строку комплектом документов: страницы одного СТС
            # или паспорта должны дополнять друг друга, а не создавать
            # отдельные записи.
            doc_key = _document_set_key(document.filename or "")
            if doc_key:
                target.setdefault("doc_sets", [])
                if doc_key not in target["doc_sets"]:
                    target["doc_sets"].append(doc_key)

            for key, entry in cleaned.items():
                existing = target["values"].get(key)
                if isinstance(existing, dict) and (
                    existing.get("source") == "manual"
                    or existing.get("value")
                ):
                    # Не перезаписываем ручные и уже найденные значения:
                    # локальная модель может распознать хуже, чем предыдущая.
                    continue
                target["values"][key] = entry

    # Поля из второй страницы могли попасть в отдельную строку: сливаем
    # дубли сразу, не дожидаясь следующего чтения сделки.
    payload = _normalize_payload(payload, deal_id)
    record.rows = payload
    record.updated_at = utcnow()
    session.add(record)
    session.commit()


def update_value(
    session: Session,
    deal_id: int,
    tab_key: str,
    row_id: str,
    field_key: str,
    value: Optional[str],
) -> bool:
    """Сохранить ручное значение поля. Вернуть False, если запись не найдена."""
    tab = TAB_BY_KEY.get(tab_key)
    if tab is None:
        return False
    allowed = {field["key"] for field in tab["fields"]}
    if field_key not in allowed or field_key == SYSTEM_FIELD:
        return False
    # Оператор ЭДО контрагента выбирается из справочника операторов.
    if (
        field_key == "контрагент_оператор_эдо"
        and value
        and value.strip() not in {"СБИС", "Диадок", "Астрал", "Такском"}
    ):
        return False

    record = get_or_create(session, deal_id)
    payload = _normalize_payload(copy.deepcopy(record.rows), deal_id)
    row = _find_row(payload["tabs"].get(tab_key, []), row_id)
    if row is None:
        return False

    cleaned = value.strip() if isinstance(value, str) else ""
    if cleaned and field_key == _DRIVER_FIO:
        cleaned = normalize_person_name(cleaned)
    if cleaned:
        row["values"][field_key] = {
            "value": cleaned,
            "confidence": None,
            "source": "manual",
            "source_document_id": None,
        }
    else:
        row["values"].pop(field_key, None)

    record.rows = payload
    record.updated_at = utcnow()
    session.add(record)
    session.commit()
    return True


def add_row(session: Session, deal_id: int, tab_key: str) -> bool:
    """Добавить пустую строку во вкладку."""
    if tab_key not in TAB_BY_KEY:
        return False
    record = get_or_create(session, deal_id)
    payload = _normalize_payload(copy.deepcopy(record.rows), deal_id)
    payload["tabs"].setdefault(tab_key, []).append(_new_row(deal_id))
    record.rows = payload
    record.updated_at = utcnow()
    session.add(record)
    session.commit()
    return True


def delete_row(session: Session, deal_id: int, tab_key: str, row_id: str) -> bool:
    """Удалить строку вкладки. Последнюю строку только очищаем."""
    if tab_key not in TAB_BY_KEY:
        return False
    record = get_or_create(session, deal_id)
    payload = _normalize_payload(copy.deepcopy(record.rows), deal_id)
    rows = payload["tabs"].setdefault(tab_key, [])
    row = _find_row(rows, row_id)
    if row is None:
        return False

    if len(rows) > 1:
        rows.remove(row)
    else:
        row["values"] = dict(row["values"])
        for key in list(row["values"].keys()):
            if key != SYSTEM_FIELD:
                del row["values"][key]

    record.rows = payload
    record.updated_at = utcnow()
    session.add(record)
    session.commit()
    return True


def merge_external_rows(
    session: Session,
    deal_id: int,
    tab_key: str,
    rows: list[dict[str, str]],
    source: str = "saby",
) -> int:
    """Добавить строки из внешнего источника, не перетирая ручные значения.

    Возвращает количество изменённых записей. Ищет свою строку по полю
    идентичности вкладки (для контрагентов — по ИНН).
    """
    tab = TAB_BY_KEY.get(tab_key)
    if tab is None:
        return 0
    allowed = {field["key"] for field in tab["fields"]} - {SYSTEM_FIELD}
    identity_field = tab["identity_field"]

    record = get_or_create(session, deal_id)
    payload = _normalize_payload(copy.deepcopy(record.rows), deal_id)
    tab_rows = payload["tabs"].setdefault(tab_key, [])
    changed_rows = 0

    for incoming in rows:
        cleaned = {
            key: value.strip()
            for key, value in incoming.items()
            if key in allowed and isinstance(value, str) and value.strip()
        }
        if not cleaned:
            continue

        identity = cleaned.get(identity_field, "").casefold()
        target = None
        if identity:
            for row in tab_rows:
                current = row.get("values", {}).get(identity_field, {}).get("value")
                if isinstance(current, str) and current.casefold() == identity:
                    target = row
                    break
        if target is None:
            target = _new_row(deal_id)
            target["placeholder"] = False
            tab_rows.append(target)

        changed = False
        for key, value in cleaned.items():
            existing = target["values"].get(key)
            if isinstance(existing, dict) and existing.get("source") == "manual":
                continue
            if isinstance(existing, dict) and existing.get("value") == value:
                continue
            target["values"][key] = {
                "value": value,
                "confidence": 1.0,
                "source": source,
                "source_document_id": None,
            }
            changed = True
        if changed:
            changed_rows += 1

    if not changed_rows:
        return 0

    payload = _normalize_payload(payload, deal_id)
    record.rows = payload
    record.updated_at = utcnow()
    session.add(record)
    session.commit()
    return changed_rows
