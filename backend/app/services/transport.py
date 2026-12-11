"""Транспортные документы: сценарий, ЭТрН из полей, события, QR из Saby.

QR перевозчика мы не генерируем: его формирует Saby (ГИС ЭПД) и он
строго привязан к ЭТрН. Здесь только храним ссылку, если Saby её прислал.
"""

from __future__ import annotations

import copy
from typing import Any, Optional

from sqlmodel import Session, select

from ..models import Deal, DealFields, RoutePoint, TimelineEvent, TransportDocument
from ..transport_documents import (
    TRANSPORT_DOC_LABELS,
    scenario_document_types,
)


def required_types(deal: Deal) -> list[str]:
    """Набор типов документов для сценария заказа."""
    return scenario_document_types(deal.carrier_type, deal.has_expeditor)


def record_event(
    session: Session,
    deal_id: int,
    *,
    event_type: str,
    title: str,
    description: str = "",
    transport_document_id: Optional[int] = None,
    author_user_id: Optional[int] = None,
    payload: Optional[dict[str, Any]] = None,
) -> TimelineEvent:
    """Добавить событие таймлайна (вызывающий коммитит сессию)."""
    event = TimelineEvent(
        deal_id=deal_id,
        transport_document_id=transport_document_id,
        event_type=event_type,
        title=title,
        description=description,
        author_user_id=author_user_id,
        payload=payload or {},
    )
    session.add(event)
    return event


def _row_values(row: dict[str, Any]) -> dict[str, str]:
    """Значения одной строки полей в виде ключ -> строка."""
    values = row.get("values") if isinstance(row, dict) else None
    result: dict[str, str] = {}
    if not isinstance(values, dict):
        return result
    for key, entry in values.items():
        if isinstance(entry, dict):
            value = entry.get("value")
        else:
            value = entry
        if isinstance(value, str) and value.strip():
            result[str(key)] = value.strip()
    return result


def _tab_rows(session: Session, deal_id: int, tab_key: str) -> list[dict[str, str]]:
    """Все непустые строки вкладки полей заказа."""
    record = session.get(DealFields, deal_id)
    if record is None or not isinstance(record.rows, dict):
        return []
    rows = (record.rows.get("tabs") or {}).get(tab_key) or []
    result: list[dict[str, str]] = []
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict):
                values = _row_values(row)
                if values:
                    # id строки полезен как ссылка на перевозчика.
                    if row.get("id") is not None:
                        values.setdefault("_row_id", str(row["id"]))
                    result.append(values)
    return result


def build_payload(session: Session, deal_id: int) -> dict[str, Any]:
    """Снимок ключевых полей заказа для создания ЭТрН."""
    drivers = _tab_rows(session, deal_id, "drivers")
    cargo = _tab_rows(session, deal_id, "cargo")
    route = _tab_rows(session, deal_id, "route")
    cost = _tab_rows(session, deal_id, "cost")
    vehicles = _tab_rows(session, deal_id, "vehicles")
    counterparties = _tab_rows(session, deal_id, "counterparties")

    carrier = drivers[0] if drivers else {}
    first_route = route[0] if route else {}
    first_cargo = cargo[0] if cargo else {}
    first_cost = cost[0] if cost else {}
    return {
        "carrier_name": carrier.get("Водитель_фио", ""),
        "carrier_phone": carrier.get("Водитель_телефон", ""),
        "carrier_driver_row_id": carrier.get("_row_id"),
        "cargo": {
            key: first_cargo.get(key, "")
            for key in (
                "наименование",
                "масса_брутто",
                "масса_нетто",
                "количество_мест",
                "объем",
            )
        },
        "load_point": first_route.get("точка_загрузки", ""),
        "load_date": first_route.get("дата_погрузки", ""),
        "unload_date": first_route.get("дата_выгрузки", ""),
        "vehicle": (vehicles[0].get("госномер", "") if vehicles else ""),
        "cost": first_cost.get(
            "стоимость_сумма_с_ндс", first_cost.get("стоимость_сумма_без_ндс", "")
        ),
        "counterparties": [
            row.get("контрагент_название") or row.get("контрагент_фио", "")
            for row in counterparties
        ],
    }


def _unload_targets(session: Session, deal_id: int) -> list[dict[str, Any]]:
    """Пункты выгрузки: сначала RoutePoint, иначе строки вкладки «Маршрут»."""
    points = session.exec(
        select(RoutePoint)
        .where(RoutePoint.deal_id == deal_id, RoutePoint.kind == "unload")
        .order_by(RoutePoint.sort_order, RoutePoint.id)
    ).all()
    if points:
        return [
            {"route_point_id": point.id, "unload_point": point.address}
            for point in points
        ]

    targets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _tab_rows(session, deal_id, "route"):
        address = row.get("точка_выгрузки", "")
        if address and address not in seen:
            seen.add(address)
            targets.append({"route_point_id": None, "unload_point": address})
    return targets or [{"route_point_id": None, "unload_point": ""}]


def create_document(
    session: Session,
    deal: Deal,
    *,
    doc_type: str,
    author_user_id: Optional[int] = None,
    route_point_id: Optional[int] = None,
    number: str = "",
    carrier_driver_row_id: Optional[str] = None,
    carrier_name: str = "",
    carrier_phone: str = "",
    payload: Optional[dict[str, Any]] = None,
    status: str = "created",
    event_title: str = "",
) -> TransportDocument:
    """Создать документ и событие таймлайна; вызывающий коммитит."""
    label = TRANSPORT_DOC_LABELS.get(doc_type, doc_type)
    document = TransportDocument(
        deal_id=deal.id,
        doc_type=doc_type,
        status=status,
        route_point_id=route_point_id,
        number=number,
        carrier_driver_row_id=carrier_driver_row_id,
        carrier_name=carrier_name,
        carrier_phone=carrier_phone,
        payload=payload or {},
    )
    session.add(document)
    session.flush()
    suffix = f" — {payload['unload_point']}" if payload and payload.get("unload_point") else ""
    record_event(
        session,
        deal.id,
        event_type="created",
        title=event_title or f"{label} создан",
        description=suffix.lstrip(" —"),
        transport_document_id=document.id,
        author_user_id=author_user_id,
    )
    return document


def generate_etrn(
    session: Session, deal: Deal, author_user_id: Optional[int] = None
) -> list[TransportDocument]:
    """Создать ЭТрН отдельно на каждый пункт выгрузки из полей заказа."""
    base = build_payload(session, deal.id)
    targets = _unload_targets(session, deal.id)

    existing = session.exec(
        select(TransportDocument).where(
            TransportDocument.deal_id == deal.id,
            TransportDocument.doc_type == "ETRN",
        )
    ).all()
    existing_keys = {
        (
            doc.route_point_id
            if doc.route_point_id is not None
            else (doc.payload or {}).get("unload_point", "")
        )
        for doc in existing
    }

    created: list[TransportDocument] = []
    for index, target in enumerate(targets, start=1):
        key = (
            target["route_point_id"]
            if target["route_point_id"] is not None
            else target["unload_point"]
        )
        if key in existing_keys:
            continue
        payload = copy.deepcopy(base)
        payload["unload_point"] = target["unload_point"]
        document = create_document(
            session,
            deal,
            doc_type="ETRN",
            author_user_id=author_user_id,
            route_point_id=target["route_point_id"],
            number=f"{deal.id}-{index}",
            carrier_driver_row_id=base.get("carrier_driver_row_id"),
            carrier_name=base.get("carrier_name", ""),
            carrier_phone=base.get("carrier_phone", ""),
            payload=payload,
        )
        created.append(document)
        existing_keys.add(key)

    session.commit()
    for document in created:
        session.refresh(document)
    return list(
        session.exec(
            select(TransportDocument)
            .where(
                TransportDocument.deal_id == deal.id,
                TransportDocument.doc_type == "ETRN",
            )
            .order_by(TransportDocument.created_at, TransportDocument.id)
        ).all()
    )


def send_to_saby(
    session: Session,
    document: TransportDocument,
    author_user_id: Optional[int] = None,
) -> TransportDocument:
    """Заглушка отправки в Saby: только смена статуса и событие."""
    label = TRANSPORT_DOC_LABELS.get(document.doc_type, document.doc_type)
    if document.status != "corrected":
        document.status = "sent_to_saby"
    else:
        payload = dict(document.payload or {})
        payload["sent_to_saby"] = True
        document.payload = payload
    session.add(document)
    session.flush()
    record_event(
        session,
        document.deal_id,
        event_type="sent_to_saby",
        title=f"{label} отправлен в Saby",
        transport_document_id=document.id,
        author_user_id=author_user_id,
    )
    session.commit()
    session.refresh(document)
    return document


def create_correction(
    session: Session,
    document: TransportDocument,
    author_user_id: Optional[int] = None,
) -> TransportDocument:
    """Создать корректировку документа (отдельная запись со статусом corrected)."""
    deal = session.get(Deal, document.deal_id)
    if deal is None:
        raise ValueError("Заказ не найден")
    payload = copy.deepcopy(document.payload or {})
    payload["correction_of"] = document.id
    payload.pop("sent_to_saby", None)
    correction = create_document(
        session,
        deal,
        doc_type=document.doc_type,
        author_user_id=author_user_id,
        route_point_id=document.route_point_id,
        number=f"{document.number}-корр" if document.number else "",
        carrier_driver_row_id=document.carrier_driver_row_id,
        carrier_name=document.carrier_name,
        carrier_phone=document.carrier_phone,
        payload=payload,
        status="corrected",
        event_title=f"{TRANSPORT_DOC_LABELS.get(document.doc_type, document.doc_type)} — корректировка создана",
    )
    session.commit()
    session.refresh(correction)
    return correction


def qr_for(document: TransportDocument) -> dict[str, Any]:
    """QR только из Saby; локально ничего не генерируем."""
    if document.saby_qr_url:
        return {
            "available": True,
            "qr_url": document.saby_qr_url,
            "message": "",
        }
    return {
        "available": False,
        "qr_url": "",
        "message": (
            "QR ещё не прислал Saby: его формирует Saby (ГИС ЭПД) "
            "после регистрации титулов ЭТрН. Мы QR не генерируем."
        ),
    }
