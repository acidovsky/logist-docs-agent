"""Совместимые обёртки над чек-листом по полям сделки.

Единственный источник правил комплектности — `field_checklist`.
Этот модуль оставлен для вызовов по старым именам функций.
"""

from sqlmodel import Session

from . import field_checklist


def missing_documents(session: Session, deal_id: int) -> list[str]:
    """Вернуть названия незаполненных разделов."""
    return field_checklist.get_checklist(session, deal_id).missing


def is_complete(session: Session, deal_id: int) -> bool:
    """Проверить, что все разделы сделки заполнены."""
    return not field_checklist.get_checklist(session, deal_id).missing
