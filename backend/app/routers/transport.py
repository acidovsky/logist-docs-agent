"""Роутер сценария, маршрута, транспортных документов и таймлайна."""

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlmodel import Session, select

from ..auth import get_current_user
from ..database import get_session
from ..models import RoutePoint, SyncError, TimelineEvent, TransportDocument, User, utcnow
from ..transport_documents import CORRECTABLE_DOC_TYPES, TRANSPORT_DOC_LABELS
from ..schemas import (
    RoutePointCreate,
    RoutePointRead,
    ScenarioRead,
    SendWarningRead,
    SyncErrorRead,
    TimelineEventRead,
    TransportDocumentCreate,
    TransportDocumentRead,
    TransportQrRead,
)
from ..services import activity, deal_access, deal_fields, transport
from ..services import saby_import as saby_import_service
from ..services.saby_import import SabyError

router = APIRouter(prefix="/api", tags=["transport"])


def _deal(deal_id: int, user: User, session: Session, *, edit: bool = False):
    if edit:
        return deal_access.require_edit(deal_id, user, session)
    return deal_access.require_view(deal_id, user, session)


def _document(document_id: int, user: User, session: Session, *, edit: bool = False):
    document = session.get(TransportDocument, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Транспортный документ не найден")
    _deal(document.deal_id, user, session, edit=edit)
    return document


def _document_read(document: TransportDocument) -> TransportDocumentRead:
    """Ответ документа с состоянием Saby и признаком несохранённых изменений."""
    payload = document.payload if isinstance(document.payload, dict) else {}
    saby_info = payload.get("saby") if isinstance(payload.get("saby"), dict) else {}
    response = TransportDocumentRead.model_validate(document)
    return response.model_copy(
        update={
            "saby_state": str(saby_info.get("state") or ""),
            "saby_unsynced": bool(payload.get("saby_unsynced")),
        }
    )


@router.get("/deals/{deal_id}/scenario", response_model=ScenarioRead)
def get_scenario(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ScenarioRead:
    """Сценарий заказа и требуемые типы документов."""
    deal = _deal(deal_id, current_user, session)
    return ScenarioRead(
        deal_id=deal.id,
        carrier_type=deal.carrier_type,
        has_expeditor=deal.has_expeditor,
        takes_ownership=deal.takes_ownership,
        required_types=transport.required_types(deal),
    )


@router.get("/deals/{deal_id}/route-points", response_model=list[RoutePointRead])
def list_route_points(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[RoutePoint]:
    _deal(deal_id, current_user, session)
    return list(
        session.exec(
            select(RoutePoint)
            .where(RoutePoint.deal_id == deal_id)
            .order_by(RoutePoint.sort_order, RoutePoint.id)
        ).all()
    )


@router.post(
    "/deals/{deal_id}/route-points",
    response_model=RoutePointRead,
    status_code=status.HTTP_201_CREATED,
)
def create_route_point(
    deal_id: int,
    payload: RoutePointCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> RoutePoint:
    _deal(deal_id, current_user, session, edit=True)
    point = RoutePoint(deal_id=deal_id, **payload.model_dump())
    session.add(point)
    kind_label = "Выгрузка" if payload.kind == "unload" else "Загрузка"
    activity.log_activity(
        session, deal_id, current_user,
        title=f"Добавлен пункт маршрута: {kind_label}",
        description=payload.address or "—",
    )
    session.commit()
    transport.on_deal_changed(session, deal_id)
    session.refresh(point)
    return point


@router.delete("/route-points/{point_id}")
def delete_route_point(
    point_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    point = session.get(RoutePoint, point_id)
    if point is None:
        raise HTTPException(status_code=404, detail="Пункт маршрута не найден")
    _deal(point.deal_id, current_user, session, edit=True)
    deal_id = point.deal_id
    kind_label = "Выгрузка" if point.kind == "unload" else "Загрузка"
    address = point.address or "—"
    session.delete(point)
    activity.log_activity(
        session, deal_id, current_user,
        title=f"Удалён пункт маршрута: {kind_label}",
        description=address,
    )
    session.commit()
    transport.on_deal_changed(session, deal_id)
    return {"ok": True}


@router.get(
    "/deals/{deal_id}/transport-documents",
    response_model=list[TransportDocumentRead],
)
def list_transport_documents(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[TransportDocumentRead]:
    _deal(deal_id, current_user, session)
    documents = session.exec(
        select(TransportDocument)
        .where(TransportDocument.deal_id == deal_id)
        .order_by(TransportDocument.created_at, TransportDocument.id)
    ).all()
    return [_document_read(document) for document in documents]


@router.post(
    "/deals/{deal_id}/transport-documents",
    response_model=TransportDocumentRead,
    status_code=status.HTTP_201_CREATED,
)
def create_transport_document(
    deal_id: int,
    payload: TransportDocumentCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TransportDocumentRead:
    deal = _deal(deal_id, current_user, session, edit=True)
    document = transport.create_document(
        session,
        deal,
        doc_type=payload.doc_type,
        author_user_id=current_user.id,
        route_point_id=payload.route_point_id,
        number=payload.number,
        carrier_driver_row_id=payload.carrier_driver_row_id,
        carrier_name=payload.carrier_name,
        carrier_phone=payload.carrier_phone,
        payload=transport.build_document_payload(
            session, deal.id, payload.doc_type
        ),
    )
    session.commit()
    session.refresh(document)
    return _document_read(document)


@router.post("/deals/{deal_id}/transport-documents/sync-saby-expeditor")
def sync_expeditor_documents(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Подтянуть экспедиторские документы контрагентов сделки из Saby."""
    deal = _deal(deal_id, current_user, session, edit=True)
    try:
        result = transport.sync_expeditor_from_saby(
            session, deal, author_user_id=current_user.id
        )
    except SabyError as exc:
        activity.log_activity(
            session, deal.id, current_user,
            title="Ошибка получения экспедиторских документов из Saby",
            description=str(exc),
            event_type="error",
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    activity.log_activity(
        session, deal.id, current_user,
        title="Запрошены экспедиторские документы из Saby",
        description=(
            f"Найдено: {result.get('found', 0)} · создано: {result.get('created', 0)}"
            f" · уже в заказе: {result.get('skipped', 0)}"
        ),
        payload=result,
    )
    session.commit()
    return result


@router.post("/deals/{deal_id}/transport-documents/sync-saby")
def sync_documents_from_saby(
    deal_id: int,
    payload: dict | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Подтянуть транспортные документы контрагентов сделки из Saby по типам."""
    deal = _deal(deal_id, current_user, session, edit=True)
    doc_types = (payload or {}).get("doc_types") or None
    try:
        result = transport.sync_documents_from_saby(
            session, deal, author_user_id=current_user.id, doc_types=doc_types
        )
    except SabyError as exc:
        activity.log_activity(
            session, deal.id, current_user,
            title="Ошибка получения документов из Saby",
            description=str(exc),
            event_type="error",
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    types_label = (
        ", ".join(TRANSPORT_DOC_LABELS.get(t, t) for t in doc_types)
        if doc_types
        else "все типы"
    )
    activity.log_activity(
        session, deal.id, current_user,
        title=f"Запрошены документы из Saby ({types_label})",
        description=(
            f"Найдено: {result.get('found', 0)} · создано: {result.get('created', 0)}"
            f" · уже в заказе: {result.get('skipped', 0)}"
        ),
        payload=result,
    )
    session.commit()
    return result


@router.post(
    "/deals/{deal_id}/transport-documents/generate-etrn",
    response_model=list[TransportDocumentRead],
)
def generate_etrn(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[TransportDocumentRead]:
    """ЭТрН отдельно на каждый пункт выгрузки, из заполненных полей."""
    deal = _deal(deal_id, current_user, session, edit=True)
    before_count = len(
        session.exec(
            select(TransportDocument).where(
                TransportDocument.deal_id == deal.id,
                TransportDocument.doc_type == "ETRN",
            )
        ).all()
    )
    documents = transport.generate_etrn(session, deal, author_user_id=current_user.id)
    created_count = len(documents) - before_count
    if created_count <= 0:
        activity.log_activity(
            session, deal.id, current_user,
            title="ЭТрН уже сгенерированы",
            description=f"Новых ЭТрН не создано (всего в заказе: {len(documents)}).",
        )
        session.commit()
    return [_document_read(document) for document in documents]


@router.post(
    "/transport-documents/{document_id}/send-to-saby",
    response_model=TransportDocumentRead,
)
def send_to_saby(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TransportDocumentRead:
    """Отправить документ в Saby.

    Проверки ЭТрН на нашей стороне возвращаются предупреждениями и не
    блокируют запрос в Saby. Если Saby вернул ошибку — отдаём её отдельно
    структурированным ответом «Ошибка Saby» вместе с предупреждениями.
    """
    document = _document(document_id, current_user, session, edit=True)
    doc_pk = document.id
    doc_type = document.doc_type
    try:
        sent = transport.send_to_saby(
            session, document, author_user_id=current_user.id
        )
    except transport.SabySendFailure as exc:
        label = TRANSPORT_DOC_LABELS.get(doc_type, doc_type)
        activity.log_activity(
            session, document.deal_id, current_user,
            title=f"Ошибка Saby при отправке {label}",
            description=exc.saby_message,
            event_type="error",
            transport_document_id=doc_pk,
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "kind": "saby_error",
                "status": "Ошибка Saby",
                "message": exc.message,
                "saby_message": exc.saby_message,
                "transport_document_id": doc_pk,
                "document_id": doc_pk,
                "doc_type": doc_type,
                "field_key": exc.field_key,
                "field_label": exc.field_label,
                "warnings": exc.warnings,
            },
        ) from exc
    except ValueError as exc:
        label = TRANSPORT_DOC_LABELS.get(doc_type, doc_type)
        activity.log_activity(
            session, document.deal_id, current_user,
            title=f"Не удалось отправить {label} в Saby",
            description=str(exc),
            event_type="error",
            transport_document_id=doc_pk,
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    warnings = transport.etrn_precheck_warnings(session, sent)
    payload = sent.payload if isinstance(sent.payload, dict) else {}
    last_send = payload.get("saby_last_send")
    send_message = ""
    if isinstance(last_send, dict):
        send_message = str(last_send.get("message") or "")
    response = _document_read(sent)
    return response.model_copy(
        update={
            "send_warnings": [SendWarningRead(**warning) for warning in warnings],
            "send_message": send_message,
        }
    )


@router.post(
    "/transport-documents/{document_id}/save-draft",
    response_model=TransportDocumentRead,
)
def save_draft_to_saby(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TransportDocumentRead:
    """Принудительно сохранить поля заказа в черновик документа Saby."""
    document = _document(document_id, current_user, session, edit=True)
    doc_pk = document.id
    doc_type = document.doc_type
    try:
        saved = transport.save_draft_to_saby(
            session, document, author_user_id=current_user.id
        )
    except transport.SabySendFailure as exc:
        label = TRANSPORT_DOC_LABELS.get(doc_type, doc_type)
        activity.log_activity(
            session, document.deal_id, current_user,
            title=f"Ошибка Saby при сохранении черновика {label}",
            description=exc.saby_message,
            event_type="error",
            transport_document_id=doc_pk,
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "kind": "saby_error",
                "status": "Ошибка Saby",
                "message": exc.message,
                "saby_message": exc.saby_message,
                "transport_document_id": doc_pk,
                "document_id": doc_pk,
                "doc_type": doc_type,
                "field_key": exc.field_key,
                "field_label": exc.field_label,
                "warnings": exc.warnings,
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    warnings = transport.etrn_precheck_warnings(session, saved)
    return _document_read(saved).model_copy(
        update={
            "send_warnings": [SendWarningRead(**warning) for warning in warnings],
            "send_message": "Черновик обновлён в Saby.",
        }
    )


@router.post("/transport-documents/{document_id}/refresh-saby")
def refresh_document_from_saby(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Обновить документ из Saby: состояние, ход подписания, QR.

    Новые события хода (подписания сторон) пишутся в историю заказа;
    подтверждение заявки перевозчиком автоматически двигает заказ
    в статус «Перевозчик подтвердил».
    """
    document = _document(document_id, current_user, session, edit=True)
    try:
        return saby_import_service.refresh_document_from_saby(session, document)
    except SabyError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.post("/deals/{deal_id}/sync-conflicts/resolve")
def resolve_sync_conflict(
    deal_id: int,
    payload: dict | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Разрешить конфликт с Saby: оставить наше значение или принять из Saby."""
    deal = _deal(deal_id, current_user, session, edit=True)
    field_key = str((payload or {}).get("field_key") or "")
    choice = str((payload or {}).get("choice") or "")
    if field_key not in ("контрагент_название", "контрагент_фио", "контрагент_инн"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Неподдерживаемое поле конфликта",
        )
    if choice not in ("keep", "saby"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="choice должно быть keep или saby",
        )

    applied_value: str | None = None
    if choice == "saby":
        period = saby_import_service.parse_period(None, None)
        items = saby_import_service._load_documents(period, "TransportOrder")
        item = next(
            (entry for entry in items if str(entry.get("id") or "") == (deal.saby_doc_id or "")),
            None,
        )
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Заявка Saby для этого заказа не найдена",
            )
        party = {
            "inn": str(item.get("party_inn") or ""),
            "kpp": str(item.get("party_kpp") or ""),
            "name": str(item.get("party_name") or ""),
            "full_name": str(item.get("party_name") or ""),
            "address": "",
            "kind": "ЮЛ" if item.get("party_kpp") else "",
            "edo_id": "",
        }
        try:
            token = saby_import_service.get_saby_token(use_mock=False)
            party = saby_import_service.enrich_party(token, party)
        except Exception:
            pass
        fresh_row = saby_import_service.to_deal_row(party)
        applied_value = (
            fresh_row.get(field_key)
            or fresh_row.get("контрагент_название")
            or fresh_row.get("контрагент_фио")
            or ""
        )
        record = deal_fields.get_or_create(session, deal.id)
        rows = ((record.rows or {}).get("tabs") or {}).get("counterparties") or []
        target_row_id = ""
        for row in rows:
            if not isinstance(row, dict):
                continue
            role = ""
            role_entry = (row.get("values") or {}).get("контрагент_роль")
            if isinstance(role_entry, dict):
                role = str(role_entry.get("value") or "")
            if role.strip().casefold() == "заказчик":
                target_row_id = str(row.get("id") or "")
                break
            if not target_row_id and row.get("values"):
                target_row_id = str(row.get("id") or "")
        if not target_row_id or not applied_value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Не удалось определить строку контрагента или значение из Saby",
            )
        if not deal_fields.update_value(
            session, deal.id, "counterparties", target_row_id, field_key, applied_value
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Не удалось применить значение из Saby",
            )

    for sync_error in session.exec(
        select(SyncError).where(
            SyncError.deal_id == deal.id,
            SyncError.field_key == field_key,
            SyncError.resolved_at.is_(None),
        )
    ).all():
        sync_error.resolved_at = utcnow()
        session.add(sync_error)

    activity.log_activity(
        session,
        deal.id,
        current_user,
        title="Разрешён конфликт с Saby",
        description=(
            f"Поле «{field_key}»: "
            + ("принято значение из Saby" if choice == "saby" else "оставлено наше значение")
        ),
    )
    session.commit()
    if applied_value is not None:
        transport.on_deal_changed(session, deal.id)
    return {"resolved": True, "applied_value": applied_value}


@router.get("/deals/{deal_id}/etrn-reconciliation")
def get_etrn_reconciliation(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Сверка заполненных полей заказа с фактическими данными ЭТрН из Saby.

    Пока черновики Saby перезаписываются после правки полей, возвращаем
    pending=True без сверки — фронт не показывает ложное «не совпадает»,
    а после сохранения пересчитывает и показывает актуальный результат.
    """
    _deal(deal_id, current_user, session)
    if transport.is_saby_draft_sync_running(deal_id):
        return {"fields": [], "pending": True}
    transport.refresh_etrn_precheck(session, deal_id)
    from ..services import etrn_reconcile

    entries, _changed = etrn_reconcile.reconcile_etrn_fields(
        session, deal_id, persist=False
    )
    return {"fields": entries, "pending": False}


@router.get("/deals/{deal_id}/sync-errors", response_model=list[SyncErrorRead])
def list_sync_errors(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[SyncError]:
    """Неразрешённые ошибки синхронизации сделки с Saby."""
    _deal(deal_id, current_user, session)
    # Проверки ЭТрН пересчитываются по актуальным полям при каждом чтении,
    # чтобы старые предупреждения не висели после заполнения полей.
    transport.refresh_etrn_precheck(session, deal_id)
    return list(
        session.exec(
            select(SyncError)
            .where(SyncError.deal_id == deal_id, SyncError.resolved_at.is_(None))
            .order_by(SyncError.created_at.desc(), SyncError.id.desc())
        ).all()
    )


@router.post(
    "/transport-documents/{document_id}/correct",
    response_model=TransportDocumentRead,
    status_code=status.HTTP_201_CREATED,
)
def correct_document(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TransportDocumentRead:
    document = _document(document_id, current_user, session, edit=True)
    if document.doc_type not in CORRECTABLE_DOC_TYPES:
        label = TRANSPORT_DOC_LABELS.get(document.doc_type, document.doc_type)
        detail = (
            f"Корректировка недоступна для документа «{label}»: "
            "Saby API не предусматривает создание корректировки."
        )
        if document.doc_type == "PE":
            detail += (
                " Поручение экспедитору можно изменить в черновике до отправки "
                "или отозвать (титул отзыва, КНД 1110488)."
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=detail
        )
    try:
        correction = transport.create_correction(
            session, document, author_user_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _document_read(correction)


@router.get("/transport-documents/{document_id}/qr", response_model=TransportQrRead)
def get_qr(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """QR только из Saby; локальной генерации нет."""
    document = _document(document_id, current_user, session)
    return transport.qr_for(document)


@router.get("/deals/{deal_id}/timeline-events", response_model=list[TimelineEventRead])
def list_timeline_events(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[TimelineEventRead]:
    """Полная история заказа: действия сотрудников + события транспорта.

    Лимит поднят до 200: журнал по заказу должен показывать не только
    последние документы, но и всю ручную работу за день.
    """
    _deal(deal_id, current_user, session)
    events = session.exec(
        select(TimelineEvent)
        .where(TimelineEvent.deal_id == deal_id)
        .order_by(TimelineEvent.occurred_at.desc(), TimelineEvent.id.desc())
    ).all()
    result: list[TimelineEventRead] = []
    authors: dict[int, User | None] = {}
    for event in events[:200]:
        if event.author_user_id is not None and event.author_user_id not in authors:
            authors[event.author_user_id] = session.get(User, event.author_user_id)
        author = authors.get(event.author_user_id) if event.author_user_id else None
        result.append(
            TimelineEventRead(
                id=event.id,
                deal_id=event.deal_id,
                transport_document_id=event.transport_document_id,
                event_type=event.event_type,
                title=event.title,
                description=event.description,
                occurred_at=event.occurred_at,
                author_user_id=event.author_user_id,
                author_name=activity.user_display_name(author),
                author_email=author.email if author else "",
                payload=event.payload or {},
            )
        )
    return result
