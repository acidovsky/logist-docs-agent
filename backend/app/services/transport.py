"""Транспортные документы: сценарий, ЭТрН из полей, события, QR из Saby.

QR перевозчика мы не генерируем: его формирует Saby (ГИС ЭПД) и он
строго привязан к ЭТрН. Здесь только храним ссылку, если Saby её прислал.
"""

from __future__ import annotations

import copy
import os
import re
import threading
import time
from typing import Any, Optional

from sqlmodel import Session, select

from ..field_schema import (
    FIELD_TABS,
    SYSTEM_FIELD,
    assert_ascii_json_keys,
    field_key_en,
)
from ..models import (
    Deal,
    DealFields,
    RoutePoint,
    SyncError,
    TimelineEvent,
    TransportDocument,
    utcnow,
)
from ..transport_documents import (
    CORRECTABLE_DOC_TYPES,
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
        if str(key) == SYSTEM_FIELD:
            # Служебный id строки не считается заполненным значением:
            # строка-заглушка (только id_трн) не должна перекрывать данные.
            continue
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


# --- Требования к транспорту и их проверка при назначении ---
# Канонические типы кузова: подстрока исходного значения -> каноническое имя.
_BODY_TYPE_SYNONYMS = (
    ("седельн", "седельный тягач"),
    ("тент", "тентованный"),
    ("рефрижер", "рефрижератор"),
    ("изотерм", "изотермический"),
    ("цистерн", "цистерна"),
    ("самосвал", "самосвал"),
    ("контейнер", "контейнеровоз"),
    ("платформ", "платформа"),
    ("борт", "бортовой"),
    ("фургон", "фургон"),
)


def _normalize_body_type(value: str) -> str:
    """Привести тип кузова к каноническому виду («тент» → «тентованный»)."""
    text = re.sub(r"[^0-9a-zа-я]+", " ", (value or "").casefold().replace("ё", "е"))
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    for needle, canonical in _BODY_TYPE_SYNONYMS:
        if needle in text:
            return canonical
    return text


def _parse_capacity_kg(value: str) -> Optional[float]:
    """Грузоподъёмность в кг из свободной записи («20 т», «15000», «15 000 кг»).

    Голое маленькое число (< 200) считаем тоннами: так люди пишут «20»,
    а голое число ≥ 200 — уже килограммы, как в автопарке (15000, 1500).
    """
    text = (value or "").casefold().replace("\u00a0", " ")
    match = re.search(r"\d{1,3}(?: \d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?", text)
    if not match:
        return None
    number = float(match.group(0).replace(" ", "").replace(",", "."))
    if "кг" in text:
        return number
    if re.search(r"тонн|(?<![а-яa-z])т(?![а-яa-z])", text):
        return number * 1000
    return number * 1000 if number < 200 else number


def _format_kg(value: float) -> str:
    """Число с пробелами между тысячами: 20000 → «20 000»."""
    return f"{int(value):,}".replace(",", " ")


def vehicle_requirement_warnings(
    requirement: dict[str, str], vehicle: dict[str, str]
) -> list[str]:
    """Короткие названия параметров, по которым машина не подходит под требование.

    Пустое значение с любой стороны не считается несоответствием:
    сравнивать нечего. Предупреждения не блокируют назначение.
    """
    warnings: list[str] = []
    required_body_raw = (requirement.get("тип_тс") or requirement.get("тип") or "").strip()
    vehicle_body_raw = (vehicle.get("тип_тс") or vehicle.get("тип") or "").strip()
    required_body = _normalize_body_type(required_body_raw)
    vehicle_body = _normalize_body_type(vehicle_body_raw)
    if required_body and vehicle_body and required_body != vehicle_body:
        warnings.append("тип кузова")
    required_capacity = _parse_capacity_kg(requirement.get("грузоподъемность", ""))
    vehicle_capacity = _parse_capacity_kg(vehicle.get("грузоподъемность", ""))
    if (
        required_capacity is not None
        and vehicle_capacity is not None
        and vehicle_capacity < required_capacity
    ):
        warnings.append("грузоподъёмность")
    return warnings


def check_vehicle_against_requirements(
    session: Session, deal_id: int, vehicle: dict[str, str]
) -> list[str]:
    """Проверить машину против всех требований заявки этого заказа."""
    warnings: list[str] = []
    for requirement in _tab_rows(session, deal_id, "vehicle_requirements"):
        for warning in vehicle_requirement_warnings(requirement, vehicle):
            if warning not in warnings:
                warnings.append(warning)
    return warnings


def _requirement_label(row: dict[str, str]) -> str:
    """Короткая подпись требования для списка сделок."""
    label = (row.get("тип_тс") or row.get("тип") or "").strip()
    if label:
        return label
    capacity = (row.get("грузоподъемность") or "").strip()
    return f"грузоподъёмность {capacity}" if capacity else ""


def _assigned_label(row: dict[str, str]) -> str:
    """Короткая подпись назначенного транспорта для списка сделок."""
    plate = (row.get("госномер") or "").strip()
    ownership = (row.get("тип_владения") or "").strip()
    if plate and "свой" in ownership.casefold():
        return f"Свой ({plate})"
    if plate:
        return plate
    vin = (row.get("вин") or "").strip()
    if vin:
        return f"VIN {vin}"
    return (row.get("марка") or "").strip()


def transport_summary(session: Session, deal_id: int) -> str:
    """Строка «Требуется: … → Назначен: …» для списка и карточки сделки."""
    requirements = _tab_rows(session, deal_id, "vehicle_requirements")
    assigned_rows = _tab_rows(session, deal_id, "vehicles")
    # Первая строка может быть служебной заглушкой (только id_трн) — ищем
    # первую строку с содержательной подписью.
    required_label = ""
    for row in requirements:
        required_label = _requirement_label(row)
        if required_label:
            break
    assigned_label = ""
    for row in assigned_rows:
        assigned_label = _assigned_label(row)
        if assigned_label:
            break
    if required_label and assigned_label:
        return f"Требуется: {required_label} → Назначен: {assigned_label}"
    if required_label:
        return f"Требуется: {required_label} → Не назначен"
    if assigned_label:
        return f"Назначен: {assigned_label}"
    return ""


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


def _translate_etrn_field_key(key: str) -> str:
    """Перевести ключ снимка ЭТрН в английский вид (cargo.name, cgo:0:name)."""
    text = str(key)
    if "." in text:
        tab, field = text.split(".", 1)
        return f"{tab}.{field_key_en(field)}"
    parts = text.split(":")
    if len(parts) == 3:
        code, index, field = parts
        return f"{code}:{index}:{field_key_en(field)}"
    return field_key_en(text)


def normalize_document_payload_keys(payload: dict[str, Any]) -> dict[str, Any]:
    """Оставить в JSON-документе только английские (латинские) имена полей.

    Значения полей (текст, адреса, суммы) могут быть на русском — переводим
    только ключи: cargo, rows во fields и снимок полей ЭТрН в saby.
    """
    result = dict(payload)
    cargo = result.get("cargo")
    if isinstance(cargo, dict):
        result["cargo"] = {field_key_en(key): value for key, value in cargo.items()}
    fields = result.get("fields")
    if isinstance(fields, dict):
        normalized: dict[str, Any] = {}
        for tab, rows in fields.items():
            if isinstance(rows, list):
                normalized[tab] = [
                    (
                        {field_key_en(key): value for key, value in row.items()}
                        if isinstance(row, dict)
                        else row
                    )
                    for row in rows
                ]
            else:
                normalized[tab] = rows
        result["fields"] = normalized
    saby = result.get("saby")
    if isinstance(saby, dict) and isinstance(saby.get("etrn_fields"), dict):
        new_saby = dict(saby)
        new_saby["etrn_fields"] = {
            _translate_etrn_field_key(key): value
            for key, value in saby["etrn_fields"].items()
        }
        result["saby"] = new_saby
    return result


def build_document_payload(
    session: Session, deal_id: int, doc_type: str = ""
) -> dict[str, Any]:
    """Полный снимок заказа для внутреннего транспортного документа.

    Используется для ЭЗЗ/путевого/ПЭ/ЭР/договора, чтобы созданный вручную
    документ не был пустым: в payload попадают ключевые поля, все строки
    всех вкладок (включая данные из поручения экспедитору: контрагенты,
    груз, маршрут, требования к транспорту) и сведения о связанных
    документах заказа (например, входящем ПЭ из Saby).
    """
    payload = build_payload(session, deal_id)
    route_rows = _tab_rows(session, deal_id, "route")
    if route_rows and not payload.get("unload_point"):
        payload["unload_point"] = route_rows[0].get("точка_выгрузки", "")

    deal = session.get(Deal, deal_id)
    if deal is not None:
        payload["deal"] = {
            "id": deal.id,
            "title": deal.title,
            "number": deal.number,
            "source": deal.source,
            "saby_doc_id": deal.saby_doc_id,
            "carrier_type": deal.carrier_type,
            "has_expeditor": deal.has_expeditor,
            "expeditor_side": deal.expeditor_side,
        }

    fields: dict[str, list[dict[str, str]]] = {}
    for tab in FIELD_TABS:
        tab_rows: list[dict[str, str]] = []
        for row in _tab_rows(session, deal_id, tab["key"]):
            cleaned = {
                key: value
                for key, value in row.items()
                if key not in ("_row_id", SYSTEM_FIELD)
                and str(value or "").strip()
            }
            if cleaned:
                tab_rows.append(cleaned)
        if tab_rows:
            fields[tab["key"]] = tab_rows
    payload["fields"] = fields

    documents = session.exec(
        select(TransportDocument)
        .where(TransportDocument.deal_id == deal_id)
        .order_by(TransportDocument.created_at, TransportDocument.id)
    ).all()
    linked: list[dict[str, Any]] = []
    for document in documents:
        if doc_type and document.doc_type == doc_type and not document.saby_doc_id:
            # Сам создаваемый локальный документ (если он уже в сессии) не
            # дублируем в списке источников.
            continue
        info: dict[str, Any] = {
            "id": document.id,
            "doc_type": document.doc_type,
            "number": document.number,
            "status": document.status,
        }
        doc_payload = document.payload if isinstance(document.payload, dict) else {}
        saby = doc_payload.get("saby")
        if isinstance(saby, dict):
            info["saby"] = {
                key: saby[key]
                for key in (
                    "id",
                    "number",
                    "date",
                    "state",
                    "regulation",
                    "direction",
                    "type_name",
                    "party_inn",
                    "party_name",
                )
                if saby.get(key)
            }
        linked.append(info)
    if linked:
        payload["documents"] = linked
    payload = normalize_document_payload_keys(payload)
    # Страховка: имена полей JSON/вложения — только латиница.
    assert_ascii_json_keys(payload)
    return payload


_SABY_PAYLOAD_KEYS = {
    "saby",
    "saby_draft",
    "saby_seen_events",
    "saby_unsynced",
    "saby_sync_version",
    "saby_last_update",
}


def refresh_document_payload_snapshot(
    session: Session,
    document: TransportDocument,
    *,
    overwrite: bool = True,
) -> bool:
    """Обновить снимок полей заказа в payload документа.

    Сохраняет блоки Saby (saby, saby_draft и т.п.). Для ЭТрН не перетираем
    существующие поля (у каждого ЭТрН своя точка выгрузки) — только
    добавляем недостающие ключи. Возвращает True, если payload изменился.
    """
    original = dict(document.payload or {})
    payload = normalize_document_payload_keys(original)
    snapshot = build_document_payload(
        session, document.deal_id, document.doc_type
    )
    allow_overwrite = overwrite and document.doc_type != "ETRN"
    changed = payload != original
    for key, value in snapshot.items():
        if key in _SABY_PAYLOAD_KEYS:
            continue
        if not allow_overwrite and key in payload:
            continue
        if payload.get(key) != value:
            payload[key] = value
            changed = True
    if changed:
        document.payload = payload
        session.add(document)
    return changed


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
    saby_doc_id: Optional[str] = None,
) -> TransportDocument:
    """Создать документ и событие таймлайна; вызывающий коммитит."""
    label = TRANSPORT_DOC_LABELS.get(doc_type, doc_type)
    document = TransportDocument(
        deal_id=deal.id,
        doc_type=doc_type,
        status=status,
        route_point_id=route_point_id,
        number=number,
        saby_doc_id=saby_doc_id,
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
    base = build_document_payload(session, deal.id, "ETRN")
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


class SabySendFailure(ValueError):
    """Saby вернул ошибку при отправке документа.

    Несёт структурированные детали для UI (общий статус «Ошибка Saby»,
    текст ошибки Saby, документ/поле и отдельно предупреждения нашей
    проверки, которые отправку не блокировали).
    """

    def __init__(
        self,
        message: str,
        *,
        saby_message: str = "",
        field_key: str = "saby_send",
        field_label: str = "Отправка документа в Saby",
        warnings: Optional[list[dict[str, str]]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.saby_message = saby_message or message
        self.field_key = field_key
        self.field_label = field_label
        self.warnings = warnings or []


PRECHECK_FIELD_KEYS = (
    "наименование",
    "точка_загрузки",
    "точка_выгрузки",
    "контрагент_инн",
)


def etrn_precheck_warnings(
    session: Session, document: TransportDocument
) -> list[dict[str, str]]:
    """Наши проверки перед отправкой ЭТрН в Saby — только предупреждения."""
    if document.doc_type != "ETRN":
        return []
    from .saby_send import etrn_precheck_warnings as collect

    return collect(session, document)


def refresh_etrn_precheck(session: Session, deal_id: int) -> None:
    """Пересчитать проверки ЭТрН по актуальным полям заказа.

    Вызывается после правки полей и при чтении списка ошибок: устаревшие
    предупреждения (поле уже заполнили) закрываются, недостающие — заводятся
    заново. Также освежает снимок данных ЭТрН, чтобы отметки «Не заполнено»
    в документе не висели со старых значений.

    Пока черновики Saby перезаписываются в фоне, сверку не пересчитываем:
    иначе по старому снимку ЭТрН на мгновение появится ложное «не совпадает».
    """
    if is_saby_draft_sync_running(deal_id):
        return
    documents = list(
        session.exec(
            select(TransportDocument).where(
                TransportDocument.deal_id == deal_id,
                TransportDocument.doc_type == "ETRN",
            )
        ).all()
    )
    changed = False

    # Свежий снимок полей заказа в payload ЭТрН (старые снимки могут быть пустыми).
    snapshot = build_payload(session, deal_id)
    route_rows = _tab_rows(session, deal_id, "route")
    for document in documents:
        payload = dict(document.payload or {})
        before = copy.deepcopy(payload)
        for key in (
            "carrier_name",
            "carrier_phone",
            "carrier_driver_row_id",
            "cargo",
            "load_point",
            "load_date",
            "unload_date",
            "vehicle",
            "cost",
            "counterparties",
        ):
            payload[key] = copy.deepcopy(snapshot.get(key))
        if document.route_point_id is not None:
            point = session.get(RoutePoint, document.route_point_id)
            payload["unload_point"] = (point.address or "").strip() if point else ""
        elif len(documents) == 1:
            payload["unload_point"] = next(
                (
                    str(row.get("точка_выгрузки") or "").strip()
                    for row in route_rows
                    if str(row.get("точка_выгрузки") or "").strip()
                ),
                "",
            )
        if payload != before:
            document.payload = payload
            session.add(document)
            changed = True

    desired: dict[tuple[Optional[int], str], dict[str, str]] = {}
    for document in documents:
        for warning in etrn_precheck_warnings(session, document):
            desired[(document.id, warning["field_key"])] = warning

    existing = list(
        session.exec(
            select(SyncError).where(
                SyncError.deal_id == deal_id,
                SyncError.doc_type == "ETRN",
                SyncError.resolved_at.is_(None),
                SyncError.field_key.in_(PRECHECK_FIELD_KEYS),
            )
        ).all()
    )
    kept: set[tuple[Optional[int], str]] = set()
    for issue in existing:
        key = (issue.transport_document_id, issue.field_key)
        want = desired.get(key)
        if (
            issue.kind == "warning"
            and want is not None
            and issue.message == want["message"]
            and key not in kept
        ):
            kept.add(key)
            continue
        issue.resolved_at = utcnow()
        session.add(issue)
        changed = True

    for key, warning in desired.items():
        if key in kept:
            continue
        session.add(
            SyncError(
                deal_id=deal_id,
                transport_document_id=key[0],
                doc_type="ETRN",
                field_key=warning["field_key"],
                kind="warning",
                message=warning["message"],
            )
        )
        changed = True

    from . import etrn_reconcile

    _entries, discrepancies_changed = etrn_reconcile.reconcile_etrn_fields(
        session, deal_id, persist=True
    )
    changed = changed or discrepancies_changed

    if changed:
        session.commit()


def saby_state(document: TransportDocument) -> str:
    """Состояние документа в Saby из сохранённого снимка payload."""
    payload = document.payload if isinstance(document.payload, dict) else {}
    info = payload.get("saby")
    if isinstance(info, dict):
        return str(info.get("state") or "").strip()
    return ""


def is_saby_draft_state(state: object) -> bool:
    """Состояние Saby означает редактируемый черновик."""
    text = str(state or "").casefold()
    return "редактир" in text or "черновик" in text


def is_saby_draft(document: TransportDocument) -> bool:
    """Документ существует в Saby и находится там в состоянии черновика."""
    return bool(document.saby_doc_id) and is_saby_draft_state(saby_state(document))


def mark_saby_drafts_dirty(session: Session, deal_id: int) -> list[int]:
    """Пометить черновики Saby по заказу несохранёнными после правок.

    Возвращает id документов, которые нужно обновить в Saby. Вызывающий
    коммитит сессию (или это делает on_deal_changed).
    """
    documents = session.exec(
        select(TransportDocument).where(TransportDocument.deal_id == deal_id)
    ).all()
    marked: list[int] = []
    for document in documents:
        if not is_saby_draft(document):
            continue
        payload = dict(document.payload or {})
        payload["saby_unsynced"] = True
        payload["saby_sync_version"] = int(payload.get("saby_sync_version") or 0) + 1
        document.payload = payload
        session.add(document)
        marked.append(document.id)
    return marked


_draft_sync_lock = threading.Lock()
_draft_sync_running: set[int] = set()
_draft_sync_generation: dict[int, int] = {}


def is_saby_draft_sync_running(deal_id: int) -> bool:
    """Идёт ли сейчас фоновая перезапись черновиков Saby по заказу."""
    with _draft_sync_lock:
        return deal_id in _draft_sync_running


def schedule_saby_draft_sync(deal_id: int) -> None:
    """Запустить фоновое (с задержкой) обновление черновиков Saby по заказу."""
    if os.environ.get("SABY_DRAFT_AUTOSYNC", "1") == "0":
        return
    with _draft_sync_lock:
        _draft_sync_generation[deal_id] = _draft_sync_generation.get(deal_id, 0) + 1
        if deal_id in _draft_sync_running:
            return
        _draft_sync_running.add(deal_id)
    threading.Thread(
        target=_saby_draft_sync_worker,
        args=(deal_id,),
        daemon=True,
        name=f"saby-draft-sync-{deal_id}",
    ).start()


def _short_saby_error(exc: Exception) -> str:
    """Короткий текст ошибки Saby для пункта вопросов/ошибок."""
    try:
        from .saby_send import _short_error

        return _short_error(exc) or str(exc)
    except Exception:
        return str(exc)


def _saby_sync_error_upsert(
    session: Session, document: TransportDocument, message: str
) -> None:
    existing = session.exec(
        select(SyncError).where(
            SyncError.transport_document_id == document.id,
            SyncError.field_key == "saby_sync",
            SyncError.resolved_at.is_(None),
        )
    ).first()
    if existing is not None:
        existing.message = message
        session.add(existing)
        return
    session.add(
        SyncError(
            deal_id=document.deal_id,
            transport_document_id=document.id,
            doc_type=document.doc_type,
            field_key="saby_sync",
            kind="error",
            message=message,
        )
    )


def _resolve_saby_sync_errors(session: Session, document_id: int) -> None:
    errors = session.exec(
        select(SyncError).where(
            SyncError.transport_document_id == document_id,
            SyncError.field_key == "saby_sync",
            SyncError.resolved_at.is_(None),
        )
    ).all()
    for error in errors:
        error.resolved_at = utcnow()
        session.add(error)


def sync_dirty_saby_drafts(session: Session, deal_id: int) -> int:
    """Обновить в Saby все помеченные несохранёнными черновики заказа.

    Ошибка по одному документу не прерывает остальные: она попадает в
    SyncError (field_key="saby_sync"), а флаг несохранённых изменений
    остаётся до следующего успешного обновления.
    """
    from .saby_send import update_document_in_saby

    documents = list(
        session.exec(
            select(TransportDocument).where(TransportDocument.deal_id == deal_id)
        ).all()
    )
    processed = 0
    for document in documents:
        payload = document.payload if isinstance(document.payload, dict) else {}
        if not payload.get("saby_unsynced") or not is_saby_draft(document):
            continue
        processed += 1
        try:
            update_document_in_saby(session, document)
        except Exception as exc:  # noqa: BLE001 — ошибка Saby остаётся в вопросах
            message = (
                "Не удалось обновить черновик в Saby: "
                f"{_short_saby_error(exc)}"
            )
            _saby_sync_error_upsert(session, document, message)
            session.commit()
            continue
        _resolve_saby_sync_errors(session, document.id)
        session.commit()
    return processed


def save_draft_to_saby(
    session: Session,
    document: TransportDocument,
    author_user_id: Optional[int] = None,
) -> TransportDocument:
    """Принудительно сохранить текущие данные заказа в черновик Saby."""
    if not document.saby_doc_id or not is_saby_draft_state(saby_state(document)):
        raise ValueError("Документ не является черновиком Saby")
    refresh_etrn_precheck(session, document.deal_id)
    warnings = etrn_precheck_warnings(session, document) if document.doc_type == "ETRN" else []
    from .saby_send import SabySendError, update_document_in_saby

    try:
        update_document_in_saby(session, document)
    except SabySendError as exc:
        text = str(exc) or "Saby вернул ошибку"
        message = f"Не удалось сохранить черновик в Saby: {text}"
        payload = dict(document.payload or {})
        payload["saby_unsynced"] = True
        payload["saby_sync_version"] = int(payload.get("saby_sync_version") or 0) + 1
        document.payload = payload
        session.add(document)
        _saby_sync_error_upsert(session, document, message)
        session.commit()
        raise SabySendFailure(
            message,
            saby_message=text,
            field_key="saby_sync",
            field_label="Сохранение черновика в Saby",
            warnings=warnings,
        ) from exc

    _resolve_saby_sync_errors(session, document.id)
    label = TRANSPORT_DOC_LABELS.get(document.doc_type, document.doc_type)
    record_event(
        session,
        document.deal_id,
        event_type="saby_progress",
        title=f"{label} — черновик сохранён в Saby",
        description="Данные заказа обновлены в черновике Saby.",
        transport_document_id=document.id,
        author_user_id=author_user_id,
    )
    session.commit()
    # Черновик уже перезаписан в Saby — пересчитываем сверку по свежему снимку.
    refresh_etrn_precheck(session, document.deal_id)
    session.commit()
    session.refresh(document)
    return document


def _saby_draft_sync_worker(deal_id: int) -> None:
    """Фоновый работник: ждёт небольшую задержку и сохраняет черновики."""
    from ..database import engine

    try:
        delay = float(os.environ.get("SABY_DRAFT_SYNC_DELAY_SECONDS", "2"))
    except ValueError:
        delay = 2.0
    while True:
        with _draft_sync_lock:
            generation = _draft_sync_generation.get(deal_id, 0)
        if delay > 0:
            time.sleep(delay)
        try:
            with Session(engine) as session:
                sync_dirty_saby_drafts(session, deal_id)
        except Exception:  # noqa: BLE001 — фоновый поток не должен падать
            pass
        finished = False
        with _draft_sync_lock:
            if _draft_sync_generation.get(deal_id, 0) == generation:
                _draft_sync_running.discard(deal_id)
                _draft_sync_generation.pop(deal_id, None)
                finished = True
        if finished:
            # Черновики Saby перезаписаны — пересчитываем сверку по свежему
            # снимку ЭТрН, чтобы «≠» не оставалось после сохранения.
            try:
                with Session(engine) as session:
                    refresh_etrn_precheck(session, deal_id)
                    session.commit()
            except Exception:  # noqa: BLE001 — фоновый поток не должен падать
                pass
            return


def on_deal_changed(
    session: Session, deal_id: int, *, mark_dirty: bool = True
) -> None:
    """Заказ изменился (поля, водители, документы, маршрут).

    Помечает черновики Saby несохранёнными, пересчитывает проверки ЭТрН и
    запускает фоновое обновление этих черновиков в Saby.
    """
    marked = mark_saby_drafts_dirty(session, deal_id) if mark_dirty else []
    if marked:
        session.commit()
    # Сначала запускаем перезапись черновиков Saby (пока она идёт, сверка
    # отдаётся как pending), и только потом пересчитываем проверки ЭТрН.
    if marked:
        schedule_saby_draft_sync(deal_id)
    refresh_etrn_precheck(session, deal_id)


def send_to_saby(
    session: Session,
    document: TransportDocument,
    author_user_id: Optional[int] = None,
) -> TransportDocument:
    """Отправить документ в Saby.

    Для ЭТрН наши проверки полей не блокируют отправку: они возвращаются
    и сохраняются как предупреждения. Запрос в Saby уходит всегда, а ошибка
    Saby поднимается отдельно (SabySendFailure) со своими деталями.
    """
    label = TRANSPORT_DOC_LABELS.get(document.doc_type, document.doc_type)
    warnings: list[dict[str, str]] = []
    if document.doc_type == "ETRN":
        # Актуализируем проверки и свежий снимок полей перед отправкой
        # (устаревшие предупреждения закрываются).
        refresh_etrn_precheck(session, document.deal_id)
        warnings = etrn_precheck_warnings(session, document)

    # Реальная отправка в Saby (этап 4): создать документ в Saby; для ЭТрН —
    # попытаться отправить черновик. Подписанная отправка требует УКЭП,
    # поэтому черновик в Saby — это частичный результат с честным сообщением.
    from .saby_send import SabySendError, send_document_to_saby

    try:
        send_result = send_document_to_saby(session, document)
    except SabySendError as exc:
        saby_text = str(exc) or "Saby вернул ошибку"
        if document.doc_type == "ETRN":
            message = f"Не удалось отправить документ в Saby: {saby_text}"
            session.add(
                SyncError(
                    deal_id=document.deal_id,
                    transport_document_id=document.id,
                    doc_type=document.doc_type,
                    field_key="saby_send",
                    kind="error",
                    message=message,
                )
            )
            session.commit()
            raise SabySendFailure(
                message,
                saby_message=saby_text,
                field_key="saby_send",
                field_label="Отправка документа в Saby",
                warnings=warnings,
            ) from exc
        session.add(
            SyncError(
                deal_id=document.deal_id,
                transport_document_id=document.id,
                doc_type=document.doc_type,
                field_key="saby_send",
                message=saby_text,
            )
        )
        session.commit()
        raise ValueError(saby_text) from exc
    if (
        not send_result["sent"]
        and document.doc_type == "ETRN"
        and send_result.get("draft_send_failed")
    ):
        # Документ создан, но Saby упал на отправке черновика — это ошибка.
        saby_text = str(send_result.get("saby_error") or send_result["message"])
        message = (
            "Черновик создан в Saby, но Saby вернул ошибку при его отправке: "
            f"{saby_text}"
        )
        session.add(
            SyncError(
                deal_id=document.deal_id,
                transport_document_id=document.id,
                doc_type=document.doc_type,
                field_key="saby_send",
                kind="error",
                message=message,
            )
        )
        session.commit()
        raise SabySendFailure(
            message,
            saby_message=saby_text,
            field_key="saby_send",
            field_label="Отправка черновика ЭТрН",
            warnings=warnings,
        )

    # Успешное создание черновика (ПЭ/ЭР/путевой/ЭЗЗ/договор остаются в
    # Saby черновиком до подписания — это нормальный результат, не ошибка)
    # или успешная отправка ЭТрН закрывают прошлые ошибки этого документа,
    # но оставляют предупреждения нашей проверки (поля ещё не заполнены).
    sent_ok = bool(send_result["sent"])
    for sync_error in session.exec(
        select(SyncError).where(
            SyncError.transport_document_id == document.id,
            SyncError.resolved_at.is_(None),
        )
    ).all():
        if (
            sync_error.kind == "warning"
            and sync_error.field_key in PRECHECK_FIELD_KEYS
        ):
            continue
        sync_error.resolved_at = utcnow()
        session.add(sync_error)

    payload = dict(document.payload or {})
    if sent_ok:
        if document.status != "corrected":
            document.status = "sent_to_saby"
        else:
            payload["sent_to_saby"] = True
    # После успешной записи в Saby локальные изменения считаются сохранёнными.
    payload["saby_unsynced"] = False
    payload["saby_last_send"] = {
        "ok": True,
        "message": str(
            send_result.get("message")
            or (
                "Документ отправлен в Saby."
                if sent_ok
                else "Документ создан в Saby черновиком."
            )
        ),
        "saby_id": document.saby_doc_id or "",
        "link": str((send_result.get("link") or "")),
        "at": utcnow().isoformat(),
    }
    document.payload = payload
    session.add(document)
    session.flush()
    record_event(
        session,
        document.deal_id,
        event_type="sent_to_saby",
        title=(
            f"{label} отправлен в Saby"
            if sent_ok
            else f"{label} создан в Saby"
        ),
        description=str(send_result.get("message") or ""),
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
    if document.doc_type not in CORRECTABLE_DOC_TYPES:
        label = TRANSPORT_DOC_LABELS.get(document.doc_type, document.doc_type)
        raise ValueError(
            f"Saby API не предусматривает корректировку для документа «{label}»"
        )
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
    """QR только для ЭТрН из Saby; локально ничего не генерируем."""
    if document.doc_type != "ETRN":
        return {
            "available": False,
            "qr_url": "",
            "message": "QR-код предусмотрен Saby только для ЭТрН.",
        }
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
            "после регистрации титулов ЭТрН."
        ),
    }


def _expeditor_doc_type(item: dict[str, Any]) -> Optional[str]:
    """Тип локального документа по регламенту/названию из Saby."""
    text = f"{item.get('regulation', '')} {item.get('name', '')}".casefold()
    if "складск" in text:
        return None
    if "поручение" in text:
        return "PE"
    if "расписка" in text:
        return "ER"
    return None


def sync_documents_from_saby(
    session: Session,
    deal: Deal,
    author_user_id: Optional[int] = None,
    doc_types: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Подтянуть документы контрагентов сделки из Saby по типам.

    Соответствие локальных типов кодам Saby: ЭЗЗ — TransportOrder,
    ЭТрН — ConsignmentNote, путевой — Waybill, ПЭ/ЭР — ForwarderESD
    (по регламенту). Договор перевозки кода Saby не имеет — пропускается.
    Сопоставление — по ИНН контрагентов из полей сделки, без дублей
    по Saby ID. Для ПЭ/ЭР дополнительно учитывается направление по
    стороне экспедитора сделки.
    """
    from . import saby_import  # локальный импорт: избегаем цикла модулей

    mapping: dict[str, tuple[str, Optional[str]]] = {
        "EZZ": ("TransportOrder", None),
        "ETRN": ("ConsignmentNote", None),
        "EPL": ("Waybill", None),
        "PE": ("ForwarderESD", "PE"),
        "ER": ("ForwarderESD", "ER"),
    }
    requested = doc_types or list(mapping)

    party_inns = {
        digits
        for row in _tab_rows(session, deal.id, "counterparties")
        if (digits := "".join(ch for ch in row.get("контрагент_инн", "") if ch.isdigit()))
    }
    period = saby_import.parse_period(None, None)
    side = deal.expeditor_side or ""

    existing_saby_ids = {
        doc.saby_doc_id
        for doc in session.exec(
            select(TransportDocument).where(TransportDocument.deal_id == deal.id)
        ).all()
        if doc.saby_doc_id
    }

    found = 0
    skipped = 0
    created: list[TransportDocument] = []
    items_by_code: dict[str, list[dict[str, Any]]] = {}
    for doc_type in requested:
        spec = mapping.get(doc_type)
        if spec is None:
            continue
        code, marker = spec
        if code not in items_by_code:
            # ПЭ/ЭР бывают и входящими, и исходящими (зависит от того, кто
            # экспедитор), поэтому запрашиваем оба направления. Остальные
            # документы сделки приходят входящими.
            directions = (
                ("Входящий", "Исходящий")
                if code == "ForwarderESD"
                else ("Входящий",)
            )
            items_by_code[code] = saby_import._load_documents(
                period, code, directions
            )
        for item in items_by_code[code]:
            if marker in ("PE", "ER"):
                if _expeditor_doc_type(item) != doc_type:
                    continue
                expected_direction = ""
                if side == "external":
                    expected_direction = "Исходящий" if doc_type == "PE" else "Входящий"
                elif side == "us":
                    expected_direction = "Входящий" if doc_type == "PE" else "Исходящий"
                item_direction = str(item.get("direction") or "")
                if expected_direction and item_direction and item_direction != expected_direction:
                    continue
            inn = "".join(ch for ch in str(item.get("party_inn") or "") if ch.isdigit())
            if party_inns and inn not in party_inns:
                continue
            found += 1
            saby_id = str(item.get("id") or "")
            if not saby_id or saby_id in existing_saby_ids:
                skipped += 1
                continue
            state_name = str(item.get("state") or "")
            lowered = state_name.casefold()
            status = (
                "sent_to_saby"
                if any(word in lowered for word in ("утвержд", "заверш", "выполнено успешно"))
                else "created"
            )
            document = create_document(
                session,
                deal,
                doc_type=doc_type,
                author_user_id=author_user_id,
                number=str(item.get("number") or ""),
                carrier_name=str(item.get("party_name") or ""),
                payload={
                    "saby": {
                        "id": saby_id,
                        "number": item.get("number", ""),
                        "date": item.get("date", ""),
                        "regulation": item.get("regulation", ""),
                        "direction": item.get("direction", ""),
                        "state": state_name,
                        "party_inn": item.get("party_inn", ""),
                        "party_name": item.get("party_name", ""),
                        "link": item.get("link", ""),
                    }
                },
                status=status,
                event_title=f"{TRANSPORT_DOC_LABELS.get(doc_type, doc_type)} получен из Saby",
                saby_doc_id=saby_id,
            )
            refresh_document_payload_snapshot(session, document)
            created.append(document)
            existing_saby_ids.add(saby_id)

    session.commit()
    for document in created:
        session.refresh(document)
    return {
        "found": found,
        "created": len(created),
        "skipped": skipped,
        "expeditor_side": side,
    }


def sync_expeditor_from_saby(
    session: Session,
    deal: Deal,
    author_user_id: Optional[int] = None,
) -> dict[str, Any]:
    """Подтянуть только экспедиторские документы (ПЭ/ЭР) контрагентов сделки."""
    return sync_documents_from_saby(session, deal, author_user_id, ["PE", "ER"])
