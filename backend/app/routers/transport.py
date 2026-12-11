"""Роутер сценария, маршрута, транспортных документов и таймлайна."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from ..auth import get_current_user
from ..database import get_session
from ..models import RoutePoint, TimelineEvent, TransportDocument, User
from ..schemas import (
    RoutePointCreate,
    RoutePointRead,
    ScenarioRead,
    TimelineEventRead,
    TransportDocumentCreate,
    TransportDocumentRead,
    TransportQrRead,
)
from ..services import deal_access, transport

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
    session.commit()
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
    session.delete(point)
    session.commit()
    return {"ok": True}


@router.get(
    "/deals/{deal_id}/transport-documents",
    response_model=list[TransportDocumentRead],
)
def list_transport_documents(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[TransportDocument]:
    _deal(deal_id, current_user, session)
    return list(
        session.exec(
            select(TransportDocument)
            .where(TransportDocument.deal_id == deal_id)
            .order_by(TransportDocument.created_at, TransportDocument.id)
        ).all()
    )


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
) -> TransportDocument:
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
        payload=transport.build_payload(session, deal.id)
        if payload.doc_type == "ETRN"
        else {},
    )
    session.commit()
    session.refresh(document)
    return document


@router.post(
    "/deals/{deal_id}/transport-documents/generate-etrn",
    response_model=list[TransportDocumentRead],
)
def generate_etrn(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[TransportDocument]:
    """ЭТрН отдельно на каждый пункт выгрузки, из заполненных полей."""
    deal = _deal(deal_id, current_user, session, edit=True)
    return transport.generate_etrn(session, deal, author_user_id=current_user.id)


@router.post(
    "/transport-documents/{document_id}/send-to-saby",
    response_model=TransportDocumentRead,
)
def send_to_saby(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TransportDocument:
    """Заглушка: реальная интеграция с Saby будет позже."""
    document = _document(document_id, current_user, session, edit=True)
    return transport.send_to_saby(session, document, author_user_id=current_user.id)


@router.post(
    "/transport-documents/{document_id}/correct",
    response_model=TransportDocumentRead,
    status_code=status.HTTP_201_CREATED,
)
def correct_document(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TransportDocument:
    document = _document(document_id, current_user, session, edit=True)
    try:
        return transport.create_correction(
            session, document, author_user_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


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
) -> list[TimelineEvent]:
    _deal(deal_id, current_user, session)
    events = session.exec(
        select(TimelineEvent)
        .where(TimelineEvent.deal_id == deal_id)
        .order_by(TimelineEvent.occurred_at.desc(), TimelineEvent.id.desc())
    ).all()
    return list(events[:50])
