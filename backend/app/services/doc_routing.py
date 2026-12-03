"""Маршрутизация документа в раздел сделки по его типу.

Используется для полуавтоматической подсказки раздела в интерфейсе и для
скрипта автомаршрутизации при тестировании. Обычная загрузка по-прежнему
идёт в выбранный пользователем раздел — эта карта её не подменяет.
"""

import re

# Типы, для которых раздел однозначен. «Договор» сюда не входит: это может
# быть и трудовой договор водителя, и договор с контрагентом.
TYPE_TO_TAB: dict[str, str] = {
    "СТС": "vehicles",
    "ВУ": "drivers",
    "Паспорт": "drivers",
    "ДОПОГ": "drivers",
    "Анкета": "drivers",
    "ТТН": "transportations",
    "CMR": "transportations",
    "Счёт": "cost",
    "Реквизиты": "counterparties",
    "Выписка ЕГРН": "counterparties",
    "Уведомление": "counterparties",
}

# Признаки трудового договора в тексте (в отличие от договора аренды/перевозки).
_LABOR_CONTRACT_RE = re.compile(
    r"трудов\S*\s+договор|труд\s*дог|при[её]м\s+на\s+работу|работник\s|работодател",
    re.IGNORECASE,
)


def route_for_document(doc_type: str | None, ocr_text: str | None) -> str | None:
    """Вернуть раздел, к которому относится документ, или None.

    Для «Договора» смотрим внутрь текста: трудовой договор относится к
    водителю, обычный — к контрагенту. Если текст пустой, раздел не угадываем.
    """
    if not doc_type:
        return None

    if doc_type == "Договор":
        text = (ocr_text or "").strip()
        if not text:
            return None
        if _LABOR_CONTRACT_RE.search(text):
            return "drivers"
        return "counterparties"

    return TYPE_TO_TAB.get(doc_type)
