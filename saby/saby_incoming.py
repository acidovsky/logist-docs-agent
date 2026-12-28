"""Входящие документы Saby и контрагенты из них.

Модуль не зависит от приложения и от внешних библиотек: его можно
использовать как самостоятельно, так и из backend при синхронизации.
"""

from __future__ import annotations

import collections
import datetime as dt
from typing import Any

from saby_client import SabyError, call_saby_method

# Типы документов, которые реально встречаются во входящих этого аккаунта.
DOCUMENT_TYPES: dict[str, str] = {
    "ConsignmentNote": "Транспортная накладная",
    "TransportOrder": "Заказ на перевозку",
    "ForwarderESD": "Экспедиторские документы (ПЭ/ЭР)",
    "Waybill": "Путевой лист",
    "ДокОтгрВх": "УПД входящий",
    "СчетВх": "Счёт входящий",
    "КоррВх": "Корректировка входящая",
    "АктСверкиДок": "Акт сверки",
    "ДоговорДок": "Договор",
}


def default_period() -> tuple[str, str]:
    """Возвращает период по умолчанию: последние 12 месяцев."""
    today = dt.date.today()
    return (
        (today - dt.timedelta(days=365)).strftime("%d.%m.%Y"),
        today.strftime("%d.%m.%Y"),
    )


def fetch_documents(
    token: str,
    date_from: str,
    date_to: str,
    direction: str | tuple[str, ...] = "Входящий",
    document_types: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Собирает документы выбранных типов за период.

    ``direction`` — одно направление или несколько (например, входящие и
    исходящие: в исходящих лежат собственные черновики Saby).

    Возвращает нормализованные словари: идентификатор, тип, номер, дата,
    состояние, направление, контрагент и исходный ответ Saby.
    """
    types = DOCUMENT_TYPES if document_types is None else document_types
    directions = (direction,) if isinstance(direction, str) else tuple(direction)
    documents: list[dict[str, Any]] = []

    for code, type_name in types.items():
        for dir_name in directions:
            try:
                result = call_saby_method(
                    token,
                    "СБИС.СписокДокументов",
                    {
                        "Фильтр": {
                            "Тип": code,
                            "Направление": dir_name,
                            "ДатаС": date_from,
                            "ДатаПо": date_to,
                        }
                    },
                    use_mock=False,
                )
            except SabyError:
                # Если тип недоступен приложению, остальные типы всё равно собираем.
                continue

            found = result.get("Документ") or []
            if isinstance(found, dict):
                found = [found]
            for raw in found:
                documents.append(
                    {
                        "id": raw.get("Идентификатор", ""),
                        "type": code,
                        "type_name": type_name,
                        "number": raw.get("Номер", ""),
                        "date": raw.get("Дата", ""),
                        "state": (raw.get("Состояние") or {}).get("Название", ""),
                        "direction": raw.get("Направление") or dir_name,
                        "party": party_from_document(raw),
                        "raw": raw,
                    }
                )
    return documents


def party_from_document(document: dict[str, Any]) -> dict[str, str]:
    """Достаёт контрагента из карточки документа (ЮЛ, ИП или физлицо)."""
    counterparty = document.get("Контрагент") or {}
    for field, kind in (("СвЮЛ", "ЮЛ"), ("СвФЛ", "ИП")):
        info = counterparty.get(field) or {}
        inn = info.get("ИНН")
        if not inn:
            continue
        return {
            "inn": inn,
            "kpp": info.get("КПП") or "",
            "name": info.get("Название") or info.get("НазваниеПолное") or "",
            "full_name": info.get("НазваниеПолное") or "",
            "address": info.get("АдресЮридический") or "",
            "kind": kind,
            "edo_id": counterparty.get("Идентификатор") or "",
        }
    return {}


def enrich_party(token: str, party: dict[str, str]) -> dict[str, str]:
    """Уточняет реквизиты контрагента через СБИС.ИнформацияОКонтрагенте.

    При ошибке возвращает исходные данные из документа — синхронизация
    не должна прерываться из-за одного контрагента.
    """
    field = "СвЮЛ" if party.get("kind") == "ЮЛ" else "СвФЛ"
    participant = {"ИНН": party["inn"]}
    if party.get("kpp"):
        participant["КПП"] = party["kpp"]

    try:
        info = call_saby_method(
            token,
            "СБИС.ИнформацияОКонтрагенте",
            {"Участник": {field: participant}},
            use_mock=False,
        )
    except SabyError:
        return dict(party)

    legal = info.get("СвЮЛ") or info.get("СвФЛ") or {}
    return {
        "inn": legal.get("ИНН") or party["inn"],
        "kpp": legal.get("КПП") or party.get("kpp", ""),
        "name": legal.get("Название") or party.get("name", ""),
        "full_name": legal.get("НазваниеПолное") or party.get("full_name", ""),
        "address": legal.get("АдресЮридический") or party.get("address", ""),
        "kind": info.get("Тип") or party.get("kind", ""),
        "edo_id": info.get("Идентификатор") or party.get("edo_id", ""),
    }


def group_counterparties(
    documents: list[dict[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Группирует документы по контрагенту (ИНН + КПП)."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}

    for document in documents:
        party = document.get("party") or {}
        inn = party.get("inn")
        if not inn:
            continue
        key = (inn, party.get("kpp", ""))
        entry = groups.setdefault(key, {**party, "documents": []})
        entry["documents"].append(
            {
                "id": document.get("id", ""),
                "type": document.get("type", ""),
                "type_name": document.get("type_name", ""),
                "number": document.get("number", ""),
                "date": document.get("date", ""),
                "state": document.get("state", ""),
            }
        )
    return groups


def collect_counterparties(
    token: str, date_from: str, date_to: str, enrich: bool = True
) -> list[dict[str, Any]]:
    """Возвращает контрагентов входящих документов с количеством документов."""
    documents = fetch_documents(token, date_from, date_to)
    groups = group_counterparties(documents)
    result: list[dict[str, Any]] = []

    for key, entry in groups.items():
        party = enrich_party(token, entry) if enrich else dict(entry)
        types = collections.Counter(doc["type"] for doc in entry["documents"])
        result.append(
            {
                **party,
                "documents_count": len(entry["documents"]),
                "document_types": dict(types),
                "last_document_date": max(
                    (doc["date"] for doc in entry["documents"] if doc["date"]), default=""
                ),
                "documents": entry["documents"],
            }
        )

    result.sort(key=lambda item: (-item["documents_count"], item.get("name", "")))
    return result
