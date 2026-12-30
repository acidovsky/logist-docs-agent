"""Списки автодополнения полей заказа: хранение и сбор значений.

У Saby нет JSON-RPC метода справочников видов тары / способов упаковки /
типов кузова / состояния груза (проверено на реальном API). Поэтому списки
собираются из уже заведённых документов Saby (XML вложений ЭТрН: атрибуты
``ОпГруз`` и ``СвТС``) и из локальных полей сделок, а администратор может
дополнять и удалять значения вручную.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from typing import Any, Optional

from sqlmodel import Session, select

from ..models import AutocompleteValue, DealFields
from . import saby_import

# Поля заказа с автодополнением и их подписи (порядок показа в админке).
AUTOCOMPLETE_FIELDS: dict[str, str] = {
    "тип_тс": "Тип ТС / кузов",
    "тип_владения": "Тип владения",
    "марка": "Марка",
    "вид_тары": "Вид тары",
    "способ_упаковки": "Способ упаковки",
    "состояние_груза": "Состояние груза",
}

# Стартовые значения, чтобы подсказки работали до первой синхронизации с Saby.
# Для вида тары и способа упаковки Saby подставляет коды («00», «Отсутствует»),
# поэтому базовые варианты заданы словами.
DEFAULT_VALUES: dict[str, tuple[str, ...]] = {
    "тип_тс": (
        "Седельный тягач",
        "Тентованный",
        "Рефрижератор",
        "Изотермический",
        "Цистерна",
        "Самосвал",
        "Контейнеровоз",
        "Платформа",
        "Бортовой",
        "Фургон",
    ),
    "тип_владения": ("Свой транспорт", "Аренда", "Лизинг"),
    "марка": (
        "MAN",
        "Газель",
        "ДонгФенг",
        "Ситрак",
        "Фотон",
        "КамАЗ",
        "Volvo",
        "Scania",
    ),
    "вид_тары": ("Без тары", "Паллет", "Короб", "Мешок", "Бочка", "Ящик"),
    "способ_упаковки": ("Отсутствует", "В таре", "Поддоны", "Короб", "Мешок"),
    "состояние_груза": ("Новая", "Новое", "Без замечаний", "Упакован"),
}

# Максимальная длина значения подсказки: длинные абзацы в подсказках не нужны.
MAX_VALUE_LENGTH = 300

# Дата начала сбора по умолчанию: в аккаунте могут быть документы за прошлые годы.
DEFAULT_SYNC_DATE_FROM = "01.01.2024"


def is_supported_field(field_key: str) -> bool:
    """Поддерживается ли автодополнение для поля."""
    return field_key in AUTOCOMPLETE_FIELDS


def _normalize_value(value: Any) -> str:
    """Убрать лишние пробелы и неразрывные пробелы, обрезать слишком длинное."""
    text = " ".join(str(value or "").replace("\u00a0", " ").split())
    return text[:MAX_VALUE_LENGTH].strip()


def _value_key(value: str) -> str:
    """Ключ сравнения значений без учёта регистра."""
    return value.casefold()


def _ensure_defaults_for_field(session: Session, field_key: str) -> None:
    """Заполнить пустой список поля стартовыми значениями."""
    existing = session.exec(
        select(AutocompleteValue.id)
        .where(AutocompleteValue.field_key == field_key)
        .limit(1)
    ).first()
    if existing is not None:
        return
    for value in DEFAULT_VALUES.get(field_key, ()):
        session.add(
            AutocompleteValue(field_key=field_key, value=value, source="default")
        )
    session.commit()


def ensure_defaults(session: Session) -> int:
    """Заполнить стартовыми значениями все пустые списки."""
    added = 0
    for field_key in AUTOCOMPLETE_FIELDS:
        before = session.exec(
            select(AutocompleteValue.id)
            .where(AutocompleteValue.field_key == field_key)
            .limit(1)
        ).first()
        if before is not None:
            continue
        for value in DEFAULT_VALUES.get(field_key, ()):
            session.add(
                AutocompleteValue(field_key=field_key, value=value, source="default")
            )
            added += 1
    if added:
        session.commit()
    return added


def get_suggestions(
    session: Session,
    field_key: str,
    query: str = "",
    limit: int = 50,
) -> list[str]:
    """Подсказки для поля: сначала начинающиеся с введённого, потом частые."""
    if not is_supported_field(field_key):
        raise ValueError(f"Неизвестное поле автодополнения: {field_key}")
    _ensure_defaults_for_field(session, field_key)

    needle = (query or "").strip().casefold()
    rows = session.exec(
        select(AutocompleteValue).where(AutocompleteValue.field_key == field_key)
    ).all()

    matched: list[tuple[int, int, str, str]] = []
    for row in rows:
        key = _value_key(row.value)
        if needle and needle not in key:
            continue
        rank = 0 if key.startswith(needle) else 1
        matched.append((rank, -row.usage_count, key, row.value))
    matched.sort()
    return [item[3] for item in matched[:limit]]


def list_values(session: Session, field_key: str) -> list[AutocompleteValue]:
    """Все значения поля для админки (с источником и частотой)."""
    if not is_supported_field(field_key):
        raise ValueError(f"Неизвестное поле автодополнения: {field_key}")
    _ensure_defaults_for_field(session, field_key)
    rows = session.exec(
        select(AutocompleteValue).where(AutocompleteValue.field_key == field_key)
    ).all()
    return sorted(rows, key=lambda row: (row.value.casefold(), row.id or 0))


def list_all(session: Session) -> list[dict[str, Any]]:
    """Все поля с их значениями для страницы администрирования."""
    ensure_defaults(session)
    result: list[dict[str, Any]] = []
    for field_key, label in AUTOCOMPLETE_FIELDS.items():
        result.append(
            {
                "field_key": field_key,
                "label": label,
                "values": list_values(session, field_key),
            }
        )
    return result


def add_value(
    session: Session,
    field_key: str,
    value: str,
    source: str = "manual",
) -> AutocompleteValue:
    """Добавить значение в список поля; точный дубликат не создаётся."""
    if not is_supported_field(field_key):
        raise ValueError(f"Неизвестное поле автодополнения: {field_key}")
    normalized = _normalize_value(value)
    if not normalized:
        raise ValueError("Значение не может быть пустым")

    key = _value_key(normalized)
    rows = session.exec(
        select(AutocompleteValue).where(AutocompleteValue.field_key == field_key)
    ).all()
    for row in rows:
        if _value_key(row.value) == key:
            return row

    created = AutocompleteValue(
        field_key=field_key, value=normalized, source=source
    )
    session.add(created)
    session.commit()
    session.refresh(created)
    return created


def delete_value(session: Session, value_id: int) -> bool:
    """Удалить значение по id. Возвращает False, если такого нет."""
    row = session.get(AutocompleteValue, value_id)
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


def _collect_from_deals(session: Session) -> dict[str, set[str]]:
    """Собрать уже сохранённые значения полей из всех сделок."""
    collected: dict[str, set[str]] = {field_key: set() for field_key in AUTOCOMPLETE_FIELDS}
    deals = session.exec(select(DealFields)).all()
    for deal_fields in deals:
        payload = deal_fields.rows or {}
        tabs = payload.get("tabs") if isinstance(payload, dict) else None
        if not isinstance(tabs, dict):
            continue
        for rows in tabs.values():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                values = row.get("values")
                if not isinstance(values, dict):
                    continue
                for field_key in AUTOCOMPLETE_FIELDS:
                    entry = values.get(field_key)
                    if not isinstance(entry, dict):
                        continue
                    text = _normalize_value(entry.get("value"))
                    if text:
                        collected[field_key].add(text)
    return collected


def _element_attr(element: ET.Element, name: str) -> str:
    """Значение атрибута элемента XML (без учёта пространства имён)."""
    for attr_name, attr_value in element.attrib.items():
        if saby_import._local_tag(attr_name) == name:
            return _normalize_value(attr_value)
    return ""


def parse_etrn_xml(data: bytes) -> dict[str, set[str]]:
    """Достать значения полей заказа из XML вложения ЭТрН.

    Вид тары, способ упаковки и состояние груза лежат в атрибутах ``ОпГруз``;
    тип кузова и марка — в атрибутах ``СвТС``. Битый XML — пустой результат.
    """
    collected: dict[str, set[str]] = {field_key: set() for field_key in AUTOCOMPLETE_FIELDS}
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return collected

    for element in root.iter():
        tag = saby_import._local_tag(element.tag)
        if tag == "ОпГруз":
            mapping = (
                ("ВидТар", "вид_тары"),
                ("СпУпак", "способ_упаковки"),
                ("СостГруз", "состояние_груза"),
            )
        elif tag == "СвТС":
            mapping = (
                ("Тип", "тип_тс"),
                ("ТипКузов", "тип_тс"),
                ("Марка", "марка"),
            )
        else:
            continue
        for xml_attr, field_key in mapping:
            value = _element_attr(element, xml_attr)
            if value:
                collected[field_key].add(value)
    return collected


def _collect_from_saby(
    session: Session,
    date_from: str,
    date_to: str,
    limit_documents: int,
) -> tuple[dict[str, set[str]], int, Optional[str]]:
    """Собрать значения из XML вложений ЭТрН Saby за период.

    Возвращает (значения по полям, сколько документов разобрано, текст ошибки).
    """
    collected: dict[str, set[str]] = {field_key: set() for field_key in AUTOCOMPLETE_FIELDS}
    if not saby_import.has_real_credentials():
        return collected, 0, "Нет ключей Saby: заполните saby/.saby.local.json"

    try:
        documents = saby_import.list_documents(
            date_from, date_to, "ConsignmentNote", refresh=True, session=session
        )
    except Exception as exc:  # noqa: BLE001 — ошибку Saby показываем в админке
        return collected, 0, " ".join(str(exc).split())[:200]

    processed = 0
    for document in documents[: max(limit_documents, 0)]:
        doc_id = str(document.get("id") or "")
        if not doc_id:
            continue
        try:
            xml_data = saby_import._download_forwarder_xml(doc_id)
        except Exception:  # noqa: BLE001 — один проблемный документ не валит сбор
            continue
        if not xml_data:
            continue
        processed += 1
        parsed = parse_etrn_xml(xml_data)
        for field_key, values in parsed.items():
            collected[field_key].update(values)
    return collected, processed, None


def default_date_to() -> str:
    """Сегодняшняя дата в формате Saby «ДД.ММ.ГГГГ»."""
    return date.today().strftime("%d.%m.%Y")


def sync_from_saby(
    session: Session,
    date_from: str | None = None,
    date_to: str | None = None,
    limit_documents: int = 12,
) -> dict[str, Any]:
    """Собрать значения из локальных сделок и XML документов Saby.

    Ручные значения (source="manual") не перезаписываются и не удаляются;
    новые значения получают source="saby". Если Saby недоступен, локальные
    значения всё равно сохраняются, а текст ошибки возвращается в ответе.
    """
    ensure_defaults(session)
    collected = _collect_from_deals(session)

    saby_error: Optional[str] = None
    documents_processed = 0
    try:
        saby_collected, documents_processed, saby_error = _collect_from_saby(
            session,
            date_from or DEFAULT_SYNC_DATE_FROM,
            date_to or default_date_to(),
            limit_documents,
        )
        for field_key, values in saby_collected.items():
            collected[field_key].update(values)
    except Exception as exc:  # noqa: BLE001 — локальные значения сохраняем в любом случае
        saby_error = str(exc)[:200]

    created: dict[str, int] = {}
    total: dict[str, int] = {}
    for field_key in AUTOCOMPLETE_FIELDS:
        added = 0
        rows = session.exec(
            select(AutocompleteValue).where(AutocompleteValue.field_key == field_key)
        ).all()
        existing_keys = {_value_key(row.value) for row in rows}
        for value in sorted(collected[field_key]):
            if not value:
                continue
            key = _value_key(value)
            if key in existing_keys:
                continue
            existing_keys.add(key)
            session.add(
                AutocompleteValue(field_key=field_key, value=value, source="saby")
            )
            added += 1
        created[field_key] = added
        total[field_key] = len(rows) + added
    session.commit()

    added_sum = sum(created.values())
    message = f"Добавлено новых значений: {added_sum}"
    if documents_processed:
        message += f", разобрано документов Saby: {documents_processed}"
    if saby_error:
        message += f". Saby: {saby_error}"
    return {
        "created": created,
        "total": total,
        "documents_processed": documents_processed,
        "saby_error": saby_error,
        "message": message,
    }
