"""Роутер управления сделками."""

from datetime import datetime, timezone

import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, func, or_, select

from ..auth import get_current_user
from ..database import get_session
from ..field_schema import (
    FIELD_TABS,
    OTHER_TAB_KEY,
    SYSTEM_FIELD,
    required_field_groups,
)
from ..models import (
    Deal,
    DealFields,
    Document,
    RoutePoint,
    Status as DealStatus,
    TimelineEvent,
    TransportDocument,
    User,
    utcnow,
)
from ..schemas import (
    DealCreate,
    DealRead,
    DealUpdate,
    FleetVehiclePick,
    FleetVehicleRead,
    FleetPickResultRead,
)
from ..services import (
    activity,
    deal_access,
    deal_fields,
    field_checklist,
    saby_import as saby_import_service,
    transport as transport_service,
    validation_settings as validation_settings_service,
)

router = APIRouter(prefix="/api/deals", tags=["deals"])

ALLOWED_STATUSES = {"open", "complete"}


def _to_utc(value: datetime) -> datetime:
    """Привести дату к aware UTC, как хранятся остальные даты."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _short_person_name(text: str) -> str:
    """«Фамилия Имя Отчество» -> «Фамилия И.О.»; пусто, если не похоже на ФИО."""
    parts = [part.strip(",") for part in (text or "").split()]
    if not (2 <= len(parts) <= 4):
        return ""
    if not all(part.replace("-", "").isalpha() for part in parts):
        return ""
    initials = ".".join(part[0].upper() for part in parts[1:]) + "."
    return f"{parts[0]} {initials}"


def _short_name(name: str) -> str:
    """Короткое имя для списка: организациям — без правовой формы,
    физлицам — «Фамилия И.О.» вместо полного ФИО, ИП — с маркером «ИП»."""
    text = (name or "").strip()
    if not text:
        return ""
    lowered = text.casefold()
    # ИП: маркер сохраняем («ИП Баранова А.А.»), ФИО сокращаем.
    for prefix in ("индивидуальный предприниматель", "ип"):
        if lowered == prefix or lowered.startswith(prefix + " "):
            rest = text[len(prefix) :].strip()
            person = _short_person_name(rest)
            if person:
                return f"ИП {person}"
            return f"ИП {rest}" if rest else "ИП"
    was_quoted = len(text) >= 2 and text[0] in '«"“' and text[-1] in '»"”'
    had_prefix = False
    for prefix in (
        "общество с ограниченной ответственностью",
        "публичное акционерное общество",
        "акционерное общество",
        "ооо",
        "пао",
        "ао",
        "зао",
        "оао",
    ):
        if lowered.startswith(prefix):
            text = text[len(prefix) :].strip()
            had_prefix = True
            break
    text = re.sub(r"\s+(ооо|пао|ао|зао|оао)$", "", text, flags=re.IGNORECASE).strip()
    if len(text) >= 2 and text[0] in '«"“' and text[-1] in '»"”':
        text = text[1:-1].strip()
        was_quoted = True
    if had_prefix or was_quoted:
        return text
    return _short_person_name(text) or text


def _is_valid_date_value(value: str) -> bool:
    """Дата или дата-время и существует в календаре.

    Допустимы ДД.ММ.ГГГГ, ГГГГ-ММ-ДД, а также дата с временем после
    пробела или «T»: «01.12.2026 10:00», «2026-12-01T10:00:00» —
    именно так лежат события (поле «дата_время» раздела «События»).
    """
    match = re.fullmatch(
        r"(\d{2})\.(\d{2})\.(\d{4})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?", value
    ) or re.fullmatch(
        r"(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?", value
    )
    if match is None:
        return False
    first, second, third = (int(part) for part in match.groups()[:3])
    day, month, year = (
        (third, second, first) if len(match.group(1)) == 4 else (first, second, third)
    )
    hour = int(match.group(4)) if match.group(4) else 0
    minute = int(match.group(5)) if match.group(5) else 0
    second = int(match.group(6)) if match.group(6) else 0
    try:
        datetime(year, month, day, hour, minute, second)
    except ValueError:
        return False
    return True


def _format_problem_key(field_key: str, value: str) -> str | None:
    """Ключ проверки формата, которую нарушило значение, или None (зеркало фронта)."""
    digits = re.sub(r"\D", "", value)
    key = field_key.lower()
    if "инн" in key and len(digits) not in (10, 12):
        return "format_inn"
    if "телефон" in key and len(digits) < 10:
        return "format_phone"
    if "бик" in key and len(digits) != 9:
        return "format_bik"
    if "расчетный" in key and len(digits) != 20:
        return "format_account"
    if field_key == "госномер" and not re.fullmatch(
        r"[А-ЯA-Z]\d{3}[А-ЯA-Z]{2}\d{2,3}([А-ЯA-Z]{2,3})?",
        re.sub(r"\s", "", value),
        flags=re.IGNORECASE,
    ):
        return "format_plate"
    if (key.startswith("дата_") or key == "дата_создания") and not _is_valid_date_value(
        value.strip()
    ):
        return "format_date"
    return None


def _problems_count(session: Session, deal_id: int) -> tuple[int, int, str]:
    """(пустые ключевые поля, ошибки формата, первый раздел с проблемой).

    Учитывает настройки правил ошибок: проверка считается проблемой,
    только если включена глобально или переопределена для статуса заказа.
    """
    record = session.get(DealFields, deal_id)
    if record is None or not isinstance(record.rows, dict):
        return 0, 0, ""
    deal = session.get(Deal, deal_id)
    status_id = deal.status_id if deal is not None else None
    rules = validation_settings_service.load_data(session)
    tabs_data = record.rows.get("tabs") or {}
    empty_count = 0
    format_count = 0
    first_tab = ""
    for tab in FIELD_TABS:
        rows = tabs_data.get(tab["key"]) or []
        if not isinstance(rows, list):
            continue
        field_keys = [
            field["key"]
            for field in tab["fields"]
            if field["key"] != SYSTEM_FIELD
        ]
        groups = required_field_groups(tab["key"])
        empty_enabled = validation_settings_service.is_enabled(
            rules, f"empty_{tab['key']}", status_id
        )
        for row in rows:
            if not isinstance(row, dict):
                continue
            stored = row.get("values") or {}
            values: dict[str, str] = {}
            for field_key in field_keys:
                entry = stored.get(field_key)
                raw = entry.get("value") if isinstance(entry, dict) else None
                values[field_key] = raw.strip() if isinstance(raw, str) else ""
            has_any = any(values.values())
            for field_key in field_keys:
                value = values[field_key]
                if value:
                    check_key = _format_problem_key(field_key, value)
                    if check_key and validation_settings_service.is_enabled(
                        rules, check_key, status_id
                    ):
                        format_count += 1
                        first_tab = first_tab or tab["key"]
                elif has_any and empty_enabled:
                    group = next(
                        (candidate for candidate in groups if field_key in candidate),
                        None,
                    )
                    if group and not any(values.get(key, "") for key in group):
                        empty_count += 1
                        first_tab = first_tab or tab["key"]
    return empty_count, format_count, first_tab


def _section_items(deal_id: int, session: Session) -> dict[str, list[str]]:
    """Человекочитаемые строки по разделам для списка сделок.

    В списке вместо бейджей «Контрагенты (2)» сразу видно, кто это:
    фамилии контрагентов и водителя, госномер/марка, груз, маршрут, сумму.
    """
    items: dict[str, list[str]] = {}

    def add(tab: str, text: str) -> None:
        text = (text or "").strip()
        if text:
            items.setdefault(tab, []).append(text)

    def joined(*parts: str) -> str:
        return " · ".join(part.strip() for part in parts if part and part.strip())

    for row in transport_service._tab_rows(session, deal_id, "transportations"):
        add(
            "transportations",
            joined(
                f"№ {row['номер_трн']}" if row.get("номер_трн") else "",
                row.get("дата_трн", ""),
                row.get("статус", ""),
            ),
        )
    for row in transport_service._tab_rows(session, deal_id, "counterparties"):
        name = row.get("контрагент_название") or row.get("контрагент_фио") or ""
        add("counterparties", _short_name(name))
    for row in transport_service._tab_rows(session, deal_id, "drivers"):
        add("drivers", _short_name(row.get("Водитель_фио", "")))
    for row in transport_service._tab_rows(session, deal_id, "vehicle_requirements"):
        add(
            "vehicle_requirements",
            joined(
                row.get("тип_тс", "") or row.get("тип", ""),
                row.get("грузоподъемность", ""),
            ),
        )
    for row in transport_service._tab_rows(session, deal_id, "vehicles"):
        add(
            "vehicles",
            joined(row.get("госномер", ""), row.get("марка", ""))
            or row.get("вин", ""),
        )
    for row in transport_service._tab_rows(session, deal_id, "cargo"):
        add(
            "cargo",
            joined(
                row.get("наименование", ""),
                f"{row['масса_брутто']} кг" if row.get("масса_брутто") else "",
            ),
        )
    for row in transport_service._tab_rows(session, deal_id, "route"):
        load = row.get("точка_загрузки", "")
        unload = row.get("точка_выгрузки", "")
        add("route", f"{load} → {unload}" if load and unload else load or unload)
    for row in transport_service._tab_rows(session, deal_id, "cost"):
        amount = row.get("стоимость_сумма_с_ндс") or row.get(
            "стоимость_сумма_без_ндс", ""
        )
        add("cost", joined(amount, row.get("стоимость_валюта", "")))
    for row in transport_service._tab_rows(session, deal_id, "events"):
        add(
            "events",
            joined(
                row.get("действие", "") or row.get("тип_события", ""),
                row.get("дата_время", ""),
            ),
        )
    return items


def _get_deal_for_read(
    deal_id: int,
    current_user: User,
    session: Session,
) -> Deal:
    """Сделка доступна, если разрешает матрица или пользователь её участник."""
    return deal_access.require_view(deal_id, current_user, session)


def _get_owned_deal(
    deal_id: int,
    current_user: User,
    session: Session,
) -> Deal:
    """Изменять сделку могут владелец, назначенный, admin или матрица."""
    return deal_access.require_edit(deal_id, current_user, session)


def _default_status(session: Session) -> DealStatus | None:
    """Статус для новой сделки: системная «Открыта», иначе первый активный."""
    opened = session.exec(
        select(DealStatus).where(DealStatus.code == "open")
    ).first()
    if opened is not None:
        return opened
    return session.exec(
        select(DealStatus)
        .where(DealStatus.is_active == True)  # noqa: E712
        .order_by(DealStatus.sort_order, DealStatus.id)
    ).first()


def _status_by_code(code: str, session: Session) -> DealStatus | None:
    """Найти системный статус по техническому коду."""
    return session.exec(select(DealStatus).where(DealStatus.code == code)).first()


def _other_document_count(deal_id: int, session: Session) -> int:
    """Посчитать документы с типом «Другое» — как в таблице документов."""
    return session.exec(
        select(func.count(Document.id)).where(
            Document.deal_id == deal_id,
            Document.doc_type == "Другое",
        )
    ).one()


def _documents_by_tab(deal_id: int, session: Session) -> dict[str, list[str]]:
    """Сгруппировать названия документов сделки по разделам.

    Ключ OTHER_TAB_KEY («other») собирает документы без привязки к разделу —
    так называемое «Другое». Остальные ключи совпадают с разделами полей.
    """
    grouped: dict[str, list[str]] = {}
    documents = session.exec(
        select(Document)
        .where(Document.deal_id == deal_id)
        .order_by(Document.uploaded_at)
    ).all()
    for document in documents:
        key = document.tab_key or OTHER_TAB_KEY
        grouped.setdefault(key, []).append(document.filename)
    return grouped


def _accepted_in_saby(document: TransportDocument) -> bool:
    """Документ принят в Saby: отправлен туда (или принятая при sync копия)."""
    if document.status == "sent_to_saby":
        return True
    return document.status == "corrected" and bool(
        (document.payload or {}).get("sent_to_saby")
    )


def _complete_blockers(session: Session, deal: Deal) -> list[str]:
    """Что мешает статусу «Завершено»: незаполненные разделы и непринятые в Saby документы.

    «Завершено» означает: полный комплект полей заполнен, а по каждому
    требуемому сценарием документу в Saby есть принятый документ
    (для ЭТрН — по каждой точке выгрузки своя принятая ЭТрН).
    """
    from ..transport_documents import TRANSPORT_DOC_LABELS

    blockers: list[str] = []
    missing = field_checklist.get_checklist(session, deal.id).missing
    if missing:
        blockers.append("не заполнены разделы: " + ", ".join(missing))

    documents = session.exec(
        select(TransportDocument).where(TransportDocument.deal_id == deal.id)
    ).all()
    for doc_type in transport_service.required_types(deal):
        label = TRANSPORT_DOC_LABELS.get(doc_type, doc_type)
        typed = [doc for doc in documents if doc.doc_type == doc_type]
        if doc_type == "ETRN":
            targets = [
                target
                for target in transport_service._unload_targets(session, deal.id)
                if target["route_point_id"] is not None or target["unload_point"]
            ]
            if targets:
                for target in targets:
                    matched = [
                        doc
                        for doc in typed
                        if (
                            doc.route_point_id == target["route_point_id"]
                            if target["route_point_id"] is not None
                            else (doc.payload or {}).get("unload_point")
                            == target["unload_point"]
                        )
                    ]
                    where = target["unload_point"] or "точка выгрузки"
                    if not matched:
                        blockers.append(f"нет ЭТрН для выгрузки «{where}»")
                    elif not any(_accepted_in_saby(doc) for doc in matched):
                        blockers.append(f"ЭТрН ещё не принят в Saby («{where}»)")
                continue
        if not typed:
            blockers.append(f"нет документа: {label}")
        elif not any(_accepted_in_saby(doc) for doc in typed):
            blockers.append(f"не принят в Saby: {label}")
    return blockers


def _to_read(deal: Deal, current_user: User, session: Session) -> DealRead:
    """Добавить в ответ данные о владельце, статусе и правах пользователя."""
    owner = session.get(User, deal.owner_id)
    assigned = (
        session.get(User, deal.assigned_to_id)
        if deal.assigned_to_id is not None
        else None
    )
    status_row = (
        session.get(DealStatus, deal.status_id)
        if deal.status_id is not None
        else None
    )
    if status_row is None:
        # Совместимость со старыми записями и сделками без статуса.
        status_row = _status_by_code(deal.status or "open", session)
    if status_row is not None:
        status_name = status_row.name
        status_color = status_row.color
    else:
        status_name = "Завершено" if deal.status == "complete" else "Новый заказ"
        status_color = "#16a34a" if deal.status == "complete" else "#f59e0b"

    permissions = deal_access.get_permissions(current_user, deal, session)
    status_code = (status_row.code if status_row is not None else None) or deal.status or ""
    transport_docs = session.exec(
        select(TransportDocument)
        .where(TransportDocument.deal_id == deal.id)
        .order_by(TransportDocument.created_at, TransportDocument.id)
    ).all()
    empty_problems, format_problems, first_problem_tab = _problems_count(
        session, deal.id
    )
    return DealRead(
        id=deal.id,
        number=deal.number,
        title=deal.title,
        status=deal.status,
        status_id=status_row.id if status_row is not None else deal.status_id,
        status_name=status_name,
        status_code=status_code,
        status_color=status_color,
        owner_id=deal.owner_id,
        owner_email=owner.email if owner else "",
        owner_name=(
            " ".join(
                part
                for part in (
                    (owner.last_name or "").strip() if owner else "",
                    (owner.first_name or "").strip() if owner else "",
                    (owner.middle_name or "").strip() if owner else "",
                )
                if part
            )
            or (owner.email if owner else "")
        ),
        is_owner=deal.owner_id == current_user.id,
        assigned_to_id=deal.assigned_to_id,
        assigned_to_email=assigned.email if assigned else "",
        is_assigned=deal.assigned_to_id == current_user.id,
        can_edit=permissions.can_edit,
        can_assign=permissions.can_assign,
        source=deal.source or "",
        saby_doc_id=deal.saby_doc_id,
        # NEW: заказ от Saby ещё не назначен и в начальном статусе.
        # Назначение сотрудника или смена статуса бейджик снимают;
        # простое открытие карточки — нет.
        is_new=(
            (deal.source or "") == "saby"
            and deal.assigned_to_id is None
            and status_code == "open"
        ),
        carrier_type=deal.carrier_type or "own",
        has_expeditor=bool(deal.has_expeditor),
        expeditor_side=deal.expeditor_side or "",
        takes_ownership=bool(deal.takes_ownership),
        deleted_at=deal.deleted_at,
        required_transport_types=transport_service.required_types(deal),
        transport_documents=transport_docs,
        transport_summary=transport_service.transport_summary(session, deal.id),
        section_items=_section_items(deal.id, session),
        checklist=field_checklist.get_checklist(session, deal.id),
        problems_count=empty_problems + format_problems,
        format_problems_count=format_problems,
        first_problem_tab=first_problem_tab,
        other_count=_other_document_count(deal.id, session),
        tab_counts=deal_fields.get_tab_counts(session, deal.id),
        documents=_documents_by_tab(deal.id, session),
        created_at=deal.created_at,
        updated_at=deal.updated_at,
    )


@router.get("", response_model=list[DealRead])
def list_deals(
    mine: bool = Query(True, description="Только сделки текущего пользователя"),
    open: bool = Query(True, description="Только открытые сделки"),
    trash: bool = Query(False, description="Только удалённые (корзина) сделки"),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[DealRead]:
    """Список сделок с фильтрами «мои/назначенные» и «открытые»."""
    statement = select(Deal)
    if trash:
        statement = statement.where(Deal.deleted_at.is_not(None))
    else:
        statement = statement.where(Deal.deleted_at.is_(None))
    if mine and not trash:
        statement = statement.where(
            or_(
                Deal.owner_id == current_user.id,
                Deal.assigned_to_id == current_user.id,
            )
        )
    if open and not trash:
        statement = statement.where(Deal.status == "open")
    statement = statement.order_by(Deal.created_at.desc())

    deals = session.exec(statement).all()
    # Матрица доступа проверяется отдельно: будущие роли могут скрывать статусы.
    visible = [
        deal
        for deal in deals
        if deal_access.get_permissions(current_user, deal, session).can_view
    ]
    return [_to_read(deal, current_user, session) for deal in visible]


@router.post("", response_model=DealRead, status_code=status.HTTP_201_CREATED)
def create_deal(
    payload: DealCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealRead:
    """Создать сделку в первом активном статусе."""
    status_row = _default_status(session)
    assigned_to_id = payload.assigned_to_id
    if assigned_to_id is not None:
        target = session.get(User, assigned_to_id)
        if target is None or not target.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Пользователь для назначения не найден или отключён",
            )
    else:
        # По умолчанию менеджер — сам создатель.
        assigned_to_id = current_user.id
    # Сквозная нумерация: следующий свободный номер, без переиспользования.
    next_number = (session.exec(select(func.max(Deal.number))).one() or 0) + 1
    deal = Deal(
        title=payload.title,
        number=next_number,
        owner_id=current_user.id,
        assigned_to_id=assigned_to_id,
        created_at=_to_utc(payload.created_at) if payload.created_at else utcnow(),
        status="open",
        status_id=status_row.id if status_row is not None else None,
        carrier_type=payload.carrier_type,
        has_expeditor=payload.has_expeditor,
        expeditor_side=payload.expeditor_side,
        takes_ownership=payload.takes_ownership,
    )
    session.add(deal)
    session.commit()
    session.refresh(deal)
    carrier_labels = {"own": "Свой транспорт", "hired": "Новый перевозчик", "mixed": "Смешанный"}
    activity.log_activity(
        session, deal.id, current_user,
        title=f"Создан заказ № {next_number}",
        description=(
            f"{payload.title} · {carrier_labels.get(deal.carrier_type, deal.carrier_type)}"
            + (" · экспедитор" if deal.has_expeditor else "")
        ),
        event_type="user_action",
    )
    session.commit()
    return _to_read(deal, current_user, session)


@router.post("/import-saby-applications")
def import_saby_applications(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Проверить Saby и импортировать новые заявки как заказы.

    Кнопка «Обновить из Saby» в интерфейсе: новые TransportOrder становятся
    заказами без назначенного (бейджик NEW), уже импортированные пропускаются.
    """
    try:
        return saby_import_service.import_application_deals(session, current_user)
    except saby_import_service.SabyError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc


@router.post("/import-saby-forwarder-orders")
def import_saby_forwarder_orders(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Проверить Saby и создать заказы по новым поручениям экспедитору.

    Вызывается при заходе на страницу «Документы Saby»: каждое новое
    поручение экспедитору (ForwarderESD, регламент «Поручение экспедитору»)
    становится заказом с внутренним документом ПЭ и заполненными полями.
    Если заказ по этому документу уже есть, новый не создаётся.
    """
    try:
        return saby_import_service.import_forwarder_order_deals(
            session, current_user
        )
    except saby_import_service.SabyError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc


# Образцы автопарка, пока в заказах нет ни одной настоящей машины:
# при выборе «Свой транспорт» сразу видно, как выглядит выбор, и можно
# кликнуть пример — поля заполнятся, дальше их правит сотрудник.
EXAMPLE_FLEET: list[dict[str, str]] = [
    {
        "госномер": "А123ВС 77",
        "марка": "КАМАЗ 65115",
        "вин": "XTC651151N1234567",
        "тип_тс": "Бортовой",
        "грузоподъемность": "15000",
        "тип_владения": "Свой транспорт",
    },
    {
        "госномер": "В456ОР 97",
        "марка": "ГАЗель Next",
        "вин": "X96300000N1234567",
        "тип_тс": "Фургон",
        "грузоподъемность": "1500",
        "тип_владения": "Свой транспорт",
    },
    {
        "госномер": "Е789КХ 50",
        "марка": "Volvo FH",
        "вин": "YV2A0A0A0N1234567",
        "тип_тс": "Седельный тягач",
        "грузоподъемность": "20000",
        "тип_владения": "Свой транспорт",
    },
    {
        "госномер": "К012МН 77",
        "марка": "MAN TGS",
        "вин": "WMA06SZZ0N1234567",
        "тип_тс": "Седельный тягач",
        "грузоподъемность": "21000",
        "тип_владения": "Свой транспорт",
    },
    {
        "госномер": "М345СТ 99",
        "марка": "Hyundai HD78",
        "вин": "X7FHDBWS0N1234567",
        "тип_тс": "Тентованный",
        "грузоподъемность": "5000",
        "тип_владения": "Свой транспорт",
    },
]


def _fleet_item(
    values: dict[str, str],
    *,
    example: bool = False,
    in_deal: bool = False,
    requirement_warnings: list[str] | None = None,
) -> dict:
    """Собрать карточку машины автопарка из строки полей «Транспорт»."""
    plate = values.get("госномер", "")
    brand = values.get("марка", "")
    vin = values.get("вин", "")
    label = " · ".join(part for part in (plate, brand) if part) or vin
    if values.get("тип_тс"):
        label = f"{label} · {values['тип_тс']}" if label else values["тип_тс"]
    return {
        "plate": plate,
        "brand": brand,
        "vin": vin,
        "type": values.get("тип_тс", ""),
        "label": label,
        "example": example,
        "in_deal": in_deal,
        # Соответствие требованию заявки текущего заказа: предупреждения
        # считаются вызывающим только если требование в заказе есть.
        # Пустой тип/грузоподъёмность машины — сравнивать не с чем,
        # поэтому «соответствует» не ставим.
        "meets_requirement": requirement_warnings is not None
        and not requirement_warnings
        and bool(
            values.get("тип_тс") or values.get("тип") or values.get("грузоподъемность")
        ),
        "requirement_warning": "\n".join(requirement_warnings or []),
        "row_id": values.get("_row_id", "") if in_deal else "",
        "values": {
            key: value
            for key, value in values.items()
            if key not in ("_row_id", "id_трн") and value
        },
    }


def _vehicle_key(values: dict[str, str]) -> str:
    """Ключ дедупликации машины: госномер, иначе VIN, СТС или марка."""
    for key in ("госномер", "вин", "стс_машина", "марка"):
        value = (values.get(key) or "").strip()
        if value:
            return value.casefold().replace(" ", "").replace("-", "")
    return ""


@router.get("/vehicles/fleet", response_model=list[FleetVehicleRead])
def list_fleet_vehicles(
    deal_id: int | None = Query(
        default=None, description="Текущий заказ — его машины показать первыми"
    ),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    """Автопарк компании: уникальные машины из полей всех сделок.

    Используется, чтобы при выборе «Свой транспорт» сразу предложить
    уже известные машины вместо ручного ввода. Машины текущего заказа
    идут первыми с пометкой in_deal; если настоящих машин ещё нет —
    возвращаем примеры (example=True), чтобы список не был пустым.
    """
    items: list[dict] = []
    seen: set[str] = set()
    # Требование заявки текущего заказа — для бейджей соответствия в пикере.
    requirements = (
        transport_service._tab_rows(session, deal_id, "vehicle_requirements")
        if deal_id is not None
        else []
    )

    def collect(values: dict[str, str], *, in_deal: bool = False) -> None:
        key = _vehicle_key(values)
        if not key or key in seen or len(items) >= 20:
            return
        seen.add(key)
        warnings: list[str] | None = None
        if requirements:
            warnings = []
            for requirement in requirements:
                for warning in transport_service.vehicle_requirement_warnings(
                    requirement, values
                ):
                    if warning not in warnings:
                        warnings.append(warning)
        items.append(
            _fleet_item(values, in_deal=in_deal, requirement_warnings=warnings)
        )

    if deal_id is not None:
        for row in transport_service._tab_rows(session, deal_id, "vehicles"):
            collect(row, in_deal=True)
    for record in session.exec(select(DealFields)).all():
        if len(items) >= 20:
            break
        for row in transport_service._tab_rows(session, record.deal_id, "vehicles"):
            collect(row)
    if not items:
        items = [_fleet_item(values, example=True) for values in EXAMPLE_FLEET]
    return items


@router.post("/{deal_id}/vehicles/from-fleet", response_model=FleetPickResultRead)
def pick_fleet_vehicle(
    deal_id: int,
    payload: FleetVehiclePick,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Добавить выбранную машину автопарка в заказ (без дублей по госномеру/VIN).

    Машина уходит только в «Назначенный транспорт»; требование заявки при
    этом не трогаем. Несоответствие требованию возвращается предупреждениями,
    но назначение не блокирует.
    """
    deal = _get_owned_deal(deal_id, current_user, session)
    values = {
        key: (value or "").strip()
        for key, value in (payload.values or {}).items()
        if isinstance(value, str) and value.strip()
    }
    values.pop("id_трн", None)
    values.setdefault("тип_владения", "Свой транспорт")
    key = _vehicle_key(values)
    already = any(
        _vehicle_key(row) == key
        for row in transport_service._tab_rows(session, deal.id, "vehicles")
    ) if key else False
    label = " · ".join(
        part
        for part in (values.get("госномер", ""), values.get("марка", ""))
        if part
    ) or values.get("вин", "") or "машина автопарка"
    warnings = transport_service.check_vehicle_against_requirements(
        session, deal.id, values
    )
    if already:
        activity.log_activity(
            session, deal.id, current_user,
            title=f"Машина «{label}» уже в заказе",
            description="Выбор из автопарка: дубль не создан.",
        )
        session.commit()
    else:
        changed = deal_fields.merge_external_rows(
            session, deal.id, "vehicles", [values], source="fleet"
        )
        activity.log_activity(
            session, deal.id, current_user,
            title=f"Выбрана машина из автопарка: {label}",
            description=(
                (
                    "Добавлена в раздел «Транспорт»."
                    if changed
                    else "Строка уже была в заказе без изменений."
                )
                + (f" Внимание: {'; '.join(warnings)}" if warnings else "")
            ),
            payload={"vehicle": values, "requirement_warnings": warnings},
        )
        session.commit()
        if changed:
            transport_service.on_deal_changed(session, deal.id)
    return {
        "vehicles": list_fleet_vehicles(
            deal_id=deal.id, current_user=current_user, session=session
        ),
        "warnings": warnings,
    }


@router.get("/{deal_id}", response_model=DealRead)
def get_deal(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealRead:
    """Получить сделку по идентификатору (доступна всем пользователям)."""
    deal = _get_deal_for_read(deal_id, current_user, session)
    return _to_read(deal, current_user, session)


@router.patch("/{deal_id}", response_model=DealRead)
def update_deal(
    deal_id: int,
    payload: DealUpdate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealRead:
    """Обновить сделку, её статус или назначение."""
    # Обычный PATCH требует права редактирования, но заказ от Saby
    # (владелец — системный пользователь) вправе назначить любой сотрудник:
    # ему разрешён только запрос с одним полем assigned_to_id.
    deal = _get_deal_for_read(deal_id, current_user, session)
    _permissions = deal_access.get_permissions(current_user, deal, session)
    if not _permissions.can_edit:
        requested = set(payload.model_dump(exclude_unset=True))
        if not (_permissions.can_assign and requested <= {"assigned_to_id"}):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Нет прав на редактирование заказа",
            )

    def _status_name(target: Deal) -> str:
        row = session.get(DealStatus, target.status_id) if target.status_id else None
        if row is not None:
            return row.name
        return "Завершено" if target.status == "complete" else "Новый заказ"

    def _assigned_email(target: Deal) -> str:
        user = session.get(User, target.assigned_to_id) if target.assigned_to_id else None
        return user.email if user else "не назначена"

    before = {
        "title": deal.title or "",
        "status_name": _status_name(deal),
        "assigned": _assigned_email(deal),
        "carrier_type": deal.carrier_type or "own",
        "has_expeditor": bool(deal.has_expeditor),
        "expeditor_side": deal.expeditor_side or "",
        "takes_ownership": bool(deal.takes_ownership),
        "created_on": deal.created_at.date().isoformat() if deal.created_at else "",
    }
    updates = payload.model_dump(exclude_unset=True)

    # Назначение — отдельное право: только владелец сделки или admin.
    if "assigned_to_id" in updates:
        permissions = deal_access.get_permissions(current_user, deal, session)
        if not permissions.can_assign:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Назначать сделку может только владелец или администратор",
            )
        assigned_to_id = updates.pop("assigned_to_id")
        if assigned_to_id is not None:
            target = session.get(User, assigned_to_id)
            if target is None or not target.is_active:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Пользователь для назначения не найден или отключён",
                )
        deal.assigned_to_id = assigned_to_id

    if "created_at" in updates:
        created_at = updates.pop("created_at")
        if created_at is not None:
            deal.created_at = _to_utc(created_at)

    _before_status_row = (
        session.get(DealStatus, deal.status_id) if deal.status_id else None
    )
    _before_status_code = (
        _before_status_row.code if _before_status_row is not None else (deal.status or "")
    )
    entered_cargo_sent = False

    has_status_id = "status_id" in updates
    has_legacy_status = "status" in updates
    if has_status_id and has_legacy_status:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Передайте только status_id (поле status устарело)",
        )

    if has_status_id:
        status_id = updates.pop("status_id")
        status_row = (
            session.get(DealStatus, status_id) if status_id is not None else None
        )
        if status_row is None or not status_row.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Статус не найден или отключён",
            )
        if status_row.code == "complete":
            blockers = _complete_blockers(session, deal)
            if blockers:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Нельзя завершить заказ: " + "; ".join(blockers),
                )
        deal.status_id = status_row.id
        # Кастомные статусы не меняют технический флаг комплектности.
        deal.status = "complete" if status_row.code == "complete" else "open"
        if status_row.code == "cargo_sent" and _before_status_code != "cargo_sent":
            entered_cargo_sent = True

    if has_legacy_status:
        new_status = updates.pop("status")
        if new_status not in ALLOWED_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid status",
            )
        if new_status == "complete":
            blockers = _complete_blockers(session, deal)
            if blockers:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Нельзя завершить заказ: " + "; ".join(blockers),
                )
        status_row = _status_by_code(new_status, session)
        deal.status = new_status
        if status_row is not None:
            deal.status_id = status_row.id

    if "title" in updates:
        deal.title = updates["title"]

    # Сценарий перевозки влияет только на набор запрашиваемых документов.
    for field in ("carrier_type", "has_expeditor", "expeditor_side", "takes_ownership"):
        if field in updates and updates[field] is not None:
            setattr(deal, field, updates[field])

    deal.updated_at = utcnow()
    session.add(deal)

    # Журнал: что именно изменилось в заказе (одно событие на сохранение).
    carrier_labels = {"own": "Свой транспорт", "hired": "Новый перевозчик", "mixed": "Смешанный"}
    side_labels = {"": "не выбрано", "external": "Внешняя компания", "us": "Мы (Тахион)"}
    def _yn(value: bool) -> str:
        return "вкл" if value else "выкл"
    after = {
        "title": deal.title or "",
        "status_name": _status_name(deal),
        "assigned": _assigned_email(deal),
        "carrier_type": deal.carrier_type or "own",
        "has_expeditor": bool(deal.has_expeditor),
        "expeditor_side": deal.expeditor_side or "",
        "takes_ownership": bool(deal.takes_ownership),
        "created_on": deal.created_at.date().isoformat() if deal.created_at else "",
    }
    changes: list[str] = []
    if after["title"] != before["title"]:
        changes.append(f"название: «{before['title']}» → «{after['title']}»")
    if after["status_name"] != before["status_name"]:
        changes.append(f"статус: {before['status_name']} → {after['status_name']}")
    if after["assigned"] != before["assigned"]:
        changes.append(f"назначена: {before['assigned']} → {after['assigned']}")
    if after["carrier_type"] != before["carrier_type"]:
        changes.append(
            f"перевозка: {carrier_labels.get(before['carrier_type'], before['carrier_type'])}"
            f" → {carrier_labels.get(after['carrier_type'], after['carrier_type'])}"
        )
    if after["has_expeditor"] != before["has_expeditor"]:
        changes.append(f"экспедитор: {_yn(before['has_expeditor'])} → {_yn(after['has_expeditor'])}")
    if after["expeditor_side"] != before["expeditor_side"]:
        changes.append(
            f"кто экспедитор: {side_labels.get(before['expeditor_side'], before['expeditor_side'])}"
            f" → {side_labels.get(after['expeditor_side'], after['expeditor_side'])}"
        )
    if after["takes_ownership"] != before["takes_ownership"]:
        changes.append(f"владение грузом: {_yn(before['takes_ownership'])} → {_yn(after['takes_ownership'])}")
    if after["created_on"] != before["created_on"]:
        changes.append(f"дата заказа: {before['created_on']} → {after['created_on']}")
    if changes:
        activity.log_activity(
            session, deal.id, current_user,
            title="Изменён заказ",
            description="; ".join(changes),
            payload={"changes": changes},
        )

    # Полуавтоматика: при переходе в «Груз отправлен» сами отправляем
    # черновики ЭТрН перевозчикам через Saby. Ошибка по одному документу
    # не блокирует смену статуса — она видна в ошибках синхронизации.
    if entered_cargo_sent:
        etrn_docs = session.exec(
            select(TransportDocument).where(
                TransportDocument.deal_id == deal.id,
                TransportDocument.doc_type == "ETRN",
            )
        ).all()
        for etrn_doc in etrn_docs:
            if _accepted_in_saby(etrn_doc):
                continue
            try:
                transport_service.send_to_saby(
                    session, etrn_doc, author_user_id=current_user.id
                )
            except Exception as exc:
                activity.log_activity(
                    session,
                    deal.id,
                    current_user,
                    title="Автоотправка ЭТрН в Saby не удалась",
                    description=f"{etrn_doc.number or etrn_doc.id}: {exc}",
                    event_type="error",
                    transport_document_id=etrn_doc.id,
                )

    session.commit()
    session.refresh(deal)
    return _to_read(deal, current_user, session)


@router.delete("/{deal_id}")
def delete_deal(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Поместить сделку в корзину (мягкое удаление). Только владелец или админ."""
    deal = deal_access.require_delete(deal_id, current_user, session)
    deal.deleted_at = utcnow()
    deal.updated_at = utcnow()
    session.add(deal)
    activity.log_activity(
        session, deal.id, current_user,
        title="Заказ помещён в корзину",
        description=deal.title or "",
    )
    session.commit()
    return {"ok": True}


@router.post("/{deal_id}/restore")
def restore_deal(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Восстановить сделку из корзины. Только владелец или администратор."""
    deal = deal_access.require_delete(deal_id, current_user, session)
    deal.deleted_at = None
    deal.updated_at = utcnow()
    session.add(deal)
    activity.log_activity(
        session, deal.id, current_user,
        title="Заказ восстановлен из корзины",
        description=deal.title or "",
    )
    session.commit()
    return {"ok": True}
