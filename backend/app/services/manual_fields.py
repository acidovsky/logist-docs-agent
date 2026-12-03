"""Сохранение ручных значений полей при пересборке данных сделки.

Используется скриптами обслуживания (автомаршрутизация, повторное OCR):
перед пересборкой запоминаем поля с source='manual', после — возвращаем их
в подходящие строки, не создавая дублей сущностей.
"""

import copy
from typing import Any

from sqlmodel import Session

from ..field_schema import TAB_BY_KEY
from ..models import DealFields
from . import deal_fields

# Дополнительные признаки строки помимо её identity-поля.
IDENTITY_HINTS = (
    "Водитель_фио",
    "Водитель_инн",
    "ву_серия_номер",
    "паспорт_серия_номер",
    "госномер",
    "вин",
    "стс_машина",
    "марка",
)


def capture_manual(
    record: DealFields | None,
) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Собрать ручные значения полей до пересборки данных сделки."""
    captured: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    if record is None:
        return captured
    for tab_key, rows in (record.rows or {}).get("tabs", {}).items():
        if tab_key not in TAB_BY_KEY or not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            manual = {
                key: copy.deepcopy(entry)
                for key, entry in row.get("values", {}).items()
                if isinstance(entry, dict) and entry.get("source") == "manual"
            }
            if manual:
                captured.append((tab_key, copy.deepcopy(row), manual))
    return captured


def _signature(tab_key: str, row: dict[str, Any]) -> set[str]:
    """Признаки строки, по которым можно найти её после пересборки."""
    signature: set[str] = set()
    values = row.get("values", {})
    if isinstance(values, dict):
        keys = [TAB_BY_KEY[tab_key]["identity_field"], *IDENTITY_HINTS]
        for key in keys:
            entry = values.get(key)
            if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                value = entry["value"].strip().casefold()
                if value:
                    signature.add(f"{key}:{value}")
    doc_sets = row.get("doc_sets")
    if isinstance(doc_sets, list):
        signature.update(f"set:{item}" for item in doc_sets if isinstance(item, str))
    return signature


def restore_manual(
    session: Session,
    deal_id: int,
    captured: list[tuple[str, dict[str, Any], dict[str, Any]]],
) -> int:
    """Вернуть ручные значения в пересобранные строки, не создавая дубли."""
    if not captured:
        return 0
    record = deal_fields.get_or_create(session, deal_id)
    payload = deal_fields._normalize_payload(copy.deepcopy(record.rows), deal_id)
    restored = 0
    for tab_key, old_row, manual in captured:
        rows = payload["tabs"].setdefault(tab_key, [])
        old_signature = _signature(tab_key, old_row)
        candidates = [
            (len(old_signature & _signature(tab_key, row)), row)
            for row in rows
        ]
        candidates.sort(key=lambda item: item[0], reverse=True)
        target = candidates[0][1] if candidates and candidates[0][0] else None
        if target is None:
            target = deal_fields._new_row(deal_id)
            target["doc_sets"] = list(old_row.get("doc_sets") or [])
            rows.append(target)
        for key, entry in manual.items():
            target["values"][key] = entry
            restored += 1
    record.rows = payload
    record.updated_at = deal_fields.utcnow()
    session.add(record)
    session.commit()
    return restored
