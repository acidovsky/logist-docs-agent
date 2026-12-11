"""Роутер управления сделками."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, func, or_, select

from ..auth import get_current_user
from ..database import get_session
from ..field_schema import OTHER_TAB_KEY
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
from ..schemas import DealCreate, DealRead, DealUpdate
from ..services import deal_access, deal_fields, field_checklist

router = APIRouter(prefix="/api/deals", tags=["deals"])

ALLOWED_STATUSES = {"open", "complete"}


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
    return DealRead(
        id=deal.id,
        title=deal.title,
        status=deal.status,
        status_id=status_row.id if status_row is not None else deal.status_id,
        status_name=status_name,
        status_color=status_color,
        owner_id=deal.owner_id,
        owner_email=owner.email if owner else "",
        is_owner=deal.owner_id == current_user.id,
        assigned_to_id=deal.assigned_to_id,
        assigned_to_email=assigned.email if assigned else "",
        is_assigned=deal.assigned_to_id == current_user.id,
        can_edit=permissions.can_edit,
        can_assign=permissions.can_assign,
        carrier_type=deal.carrier_type or "own",
        has_expeditor=bool(deal.has_expeditor),
        takes_ownership=bool(deal.takes_ownership),
        checklist=field_checklist.get_checklist(session, deal.id),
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
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[DealRead]:
    """Список сделок с фильтрами «мои/назначенные» и «открытые»."""
    statement = select(Deal)
    if mine:
        statement = statement.where(
            or_(
                Deal.owner_id == current_user.id,
                Deal.assigned_to_id == current_user.id,
            )
        )
    if open:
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
    deal = Deal(
        title=payload.title,
        owner_id=current_user.id,
        status="open",
        status_id=status_row.id if status_row is not None else None,
        carrier_type=payload.carrier_type,
        has_expeditor=payload.has_expeditor,
        takes_ownership=payload.takes_ownership,
    )
    session.add(deal)
    session.commit()
    session.refresh(deal)
    return _to_read(deal, current_user, session)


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
    deal = _get_owned_deal(deal_id, current_user, session)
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
            missing = field_checklist.get_checklist(session, deal.id).missing
            if missing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Не хватает заполненных разделов: " + ", ".join(missing),
                )
        deal.status_id = status_row.id
        # Кастомные статусы не меняют технический флаг комплектности.
        deal.status = "complete" if status_row.code == "complete" else "open"

    if has_legacy_status:
        new_status = updates.pop("status")
        if new_status not in ALLOWED_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid status",
            )
        if new_status == "complete":
            missing = field_checklist.get_checklist(session, deal.id).missing
            if missing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Не хватает заполненных разделов: " + ", ".join(missing),
                )
        status_row = _status_by_code(new_status, session)
        deal.status = new_status
        if status_row is not None:
            deal.status_id = status_row.id

    if "title" in updates:
        deal.title = updates["title"]

    # Сценарий перевозки влияет только на набор запрашиваемых документов.
    for field in ("carrier_type", "has_expeditor", "takes_ownership"):
        if field in updates and updates[field] is not None:
            setattr(deal, field, updates[field])

    deal.updated_at = utcnow()
    session.add(deal)
    session.commit()
    session.refresh(deal)
    return _to_read(deal, current_user, session)


@router.delete("/{deal_id}")
def delete_deal(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Удалить сделку может только владелец или администратор."""
    deal = deal_access.require_delete(deal_id, current_user, session)

    # Удаляем документы вместе с файлами, чтобы после повторного создания
    # сделки с тем же id не оставались старые файлы и записи.
    documents = session.exec(
        select(Document).where(Document.deal_id == deal_id)
    ).all()
    for document in documents:
        file_path = Path(document.file_path)
        if file_path.is_file():
            file_path.unlink()
        session.delete(document)

    fields = session.get(DealFields, deal_id)
    if fields is not None:
        session.delete(fields)
    for model in (TransportDocument, RoutePoint, TimelineEvent):
        for row in session.exec(
            select(model).where(model.deal_id == deal_id)  # type: ignore[attr-defined]
        ).all():
            session.delete(row)
    session.delete(deal)
    session.commit()

    # Пустая папка сделки больше не нужна.
    deal_dir = Path("uploads") / str(deal_id)
    try:
        deal_dir.rmdir()
    except OSError:
        pass

    return {"ok": True}
