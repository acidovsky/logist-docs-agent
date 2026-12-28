"""Справочники транспортных документов и правила выбора сценария.

Типы документов перевозки отличаются от типов загруженных файлов
(``document_types.py``): здесь описаны электронные документы, которые
логист создаёт и отправляет в Saby.
"""

from __future__ import annotations

# Сценарий перевозки. Значение хранится в Deal.carrier_type.
CARRIER_TYPES: dict[str, str] = {
    "own": "Свой транспорт",
    "hired": "Новый перевозчик",
    "mixed": "Смешанный",
}

# Типы транспортных документов в порядке отображения.
TRANSPORT_DOC_TYPES: list[dict[str, object]] = [
    {"code": "EZZ", "label": "Заказ-заявка (ЭЗЗ)", "order": 10},
    {"code": "EPL", "label": "Путевой лист", "order": 20},
    {"code": "ETRN", "label": "ЭТрН", "order": 30},
    {"code": "PE", "label": "Поручение экспедитору", "order": 40},
    {"code": "ER", "label": "Экспедиторская расписка", "order": 50},
    {"code": "DO", "label": "Договор перевозки", "order": 60},
]

TRANSPORT_DOC_LABELS: dict[str, str] = {
    str(item["code"]): str(item["label"]) for item in TRANSPORT_DOC_TYPES
}

# Типы документов, для которых Saby API предусматривает корректировку
# (действие «Изменение»). Для ForwarderESD (ПЭ/ЭР), ЭПЛ и договора
# корректировка не предусмотрена: ПЭ можно обновить в черновике или
# отозвать отдельным титулом (КНД 1110488).
CORRECTABLE_DOC_TYPES: set[str] = {"ETRN"}

TRANSPORT_DOC_ORDER: dict[str, int] = {
    str(item["code"]): int(item["order"]) for item in TRANSPORT_DOC_TYPES
}

# Статусы транспортного документа.
TRANSPORT_DOC_STATUSES: dict[str, str] = {
    "created": "Создан",
    "sent_to_saby": "Отправлен",
    "corrected": "Скорректирован",
}

TRANSPORT_DOC_STATUS_ORDER: dict[str, int] = {
    code: index for index, code in enumerate(TRANSPORT_DOC_STATUSES)
}

# Виды пунктов маршрута.
ROUTE_POINT_KINDS: dict[str, str] = {
    "load": "Загрузка",
    "unload": "Выгрузка",
}


def scenario_document_types(carrier_type: str, has_expeditor: bool) -> list[str]:
    """Набор типов документов, который требуется для сценария сделки.

    Базово нужны заявка, путевой лист и ЭТрН. Договор перевозки добавляется
    для наёмного и смешанного сценария, поручение и расписка — при участии
    экспедитора (в том числе в смешанном сценарии).
    """
    types = ["EZZ", "EPL", "ETRN"]
    if carrier_type in {"hired", "mixed"}:
        types.append("DO")
    if carrier_type == "mixed" or has_expeditor:
        types.extend(["PE", "ER"])

    # Убираем повторы, сохраняя порядок появления.
    seen: set[str] = set()
    ordered: list[str] = []
    for code in types:
        if code not in seen:
            seen.add(code)
            ordered.append(code)
    return ordered
