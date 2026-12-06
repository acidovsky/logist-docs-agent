"""Финансовая цепочка сделки.

Шаги повторяют финансовую цепочку Saby (см. SABY_STRUCTURE.md):
договор → счёт входящий → поступление / УПД → корректировка → акт сверки.
Статус шага вычисляется автоматически по документам, приложенным к сделке.
"""

from sqlmodel import Session, select

from ..models import Document

# Типы документов, которые закрывают каждый шаг цепочки.
CHAIN_STEPS: list[dict[str, object]] = [
    {"key": "contract", "label": "Договор", "doc_types": ("Договор",)},
    {"key": "invoice", "label": "Счёт входящий", "doc_types": ("Счёт",)},
    {"key": "upd", "label": "Поступление / УПД", "doc_types": ("УПД",)},
    {"key": "correction", "label": "Корректировка", "doc_types": ("Корректировка",)},
    {"key": "reconciliation", "label": "Акт сверки", "doc_types": ("Акт сверки",)},
]


def build_chain(session: Session, deal_id: int) -> list[dict[str, object]]:
    """Вернуть шаги цепочки со статусом и именами документов."""
    documents = session.exec(
        select(Document).where(Document.deal_id == deal_id)
    ).all()
    by_type: dict[str, list[str]] = {}
    for document in documents:
        if document.doc_type:
            by_type.setdefault(document.doc_type, []).append(document.filename)

    steps: list[dict[str, object]] = []
    for step in CHAIN_STEPS:
        filenames = [
            filename
            for doc_type in step["doc_types"]  # type: ignore[union-attr]
            for filename in by_type.get(doc_type, [])
        ]
        steps.append(
            {
                "key": step["key"],
                "label": step["label"],
                "status": "done" if filenames else "pending",
                "count": len(filenames),
                "filenames": filenames,
            }
        )
    return steps
