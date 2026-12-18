"""Чек-лист комплектности по заполненным полям сделки."""

from typing import Any

from sqlmodel import Session

from ..field_schema import (
    FIELD_TABS,
    make_label,
    required_field_groups,
)
from ..models import DealFields
from ..schemas import ChecklistRead


def _has_value(values: dict[str, Any], key: str) -> bool:
    """Проверить, что поле заполнено непустым значением."""
    entry = values.get(key)
    if not isinstance(entry, dict):
        return False
    value = entry.get("value")
    return isinstance(value, str) and bool(value.strip())


def _tab_is_filled(rows: list[Any], groups: list[list[str]]) -> bool:
    """Проверить раздел: каждая группа ключевых полей есть хотя бы в одной строке.

    Данные одного водителя/ТС могут прийти из разных документов и оказаться
    в разных строках, поэтому группы объединяются по всему разделу, а не
    только внутри одной строки. Одно произвольное поле по-прежнему
    недостаточно — требуются все группы.
    """
    present: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        values = row.get("values", {})
        if not isinstance(values, dict):
            continue
        present.update(
            key for group in groups for key in group if _has_value(values, key)
        )
    return all(any(key in present for key in group) for group in groups)


def filled_tabs(payload: dict[str, Any]) -> set[str]:
    """Найти разделы, в которых заполнены все группы ключевых полей."""
    tabs = payload.get("tabs", {})
    filled: set[str] = set()
    for tab in FIELD_TABS:
        groups = required_field_groups(tab["key"])
        if not groups:
            continue
        rows = tabs.get(tab["key"], [])
        if isinstance(rows, list) and _tab_is_filled(rows, groups):
            filled.add(tab["key"])
    return filled


def _checklist_tabs() -> list[dict]:
    """Разделы, участвующие в чек-листе комплектности.

    Информационные разделы без ключевых групп (например, «Требования
    к транспорту» из заявки) в чек-лист не входят: иначе они навсегда
    висели бы в «не заполнено» и блокировали завершение заказа.
    """
    return [tab for tab in FIELD_TABS if required_field_groups(tab["key"])]


def checklist_from_payload(payload: dict[str, Any]) -> ChecklistRead:
    """Собрать чек-лист из сохранённых полей сделки."""
    filled = filled_tabs(payload)
    tabs = _checklist_tabs()
    return ChecklistRead(
        present=[tab["label"] for tab in tabs if tab["key"] in filled],
        missing=[tab["label"] for tab in tabs if tab["key"] not in filled],
        present_keys=[tab["key"] for tab in tabs if tab["key"] in filled],
        missing_keys=[tab["key"] for tab in tabs if tab["key"] not in filled],
    )


def get_checklist(session: Session, deal_id: int) -> ChecklistRead:
    """Получить чек-лист сделки из базы."""
    record = session.get(DealFields, deal_id)
    return checklist_from_payload(record.rows if record else {})


def checklist_details(session: Session, deal_id: int) -> list[dict[str, Any]]:
    """Подробности по разделам для экспорта в CSV."""
    record = session.get(DealFields, deal_id)
    payload = record.rows if record else {}
    filled = filled_tabs(payload)
    rows = payload.get("tabs", {})

    details: list[dict[str, Any]] = []
    for tab in _checklist_tabs():
        groups = required_field_groups(tab["key"])
        is_filled = tab["key"] in filled
        missing_labels: list[str] = []
        if not is_filled:
            for group in groups:
                if not any(
                    isinstance(row, dict)
                    and _has_value(row.get("values", {}), key)
                    for row in rows.get(tab["key"], [])
                    for key in group
                ):
                    missing_labels.extend(make_label(key) for key in group)
        details.append(
            {
                "label": tab["label"],
                "status": "заполнено" if is_filled else "не заполнено",
                "missing_fields": ", ".join(dict.fromkeys(missing_labels)),
            }
        )
    return details
