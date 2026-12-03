"""Роутер управления сделками."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, func, select

from ..auth import get_current_user
from ..database import get_session
from ..field_schema import OTHER_TAB_KEY
from ..models import Deal, DealFields, Document, User, utcnow
from ..schemas import DealCreate, DealRead, DealUpdate
from ..services import deal_fields, field_checklist

router = APIRouter(prefix="/api/deals", tags=["deals"])

ALLOWED_STATUSES = {"open", "complete"}


def _get_deal(deal_id: int, session: Session) -> Deal:
    """Найти сделку по идентификатору."""
    deal = session.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Deal not found",
        )
    return deal


def _get_deal_for_read(
    deal_id: int,
    current_user: User,
    session: Session,
) -> Deal:
    """Любая авторизованная сделка доступна для просмотра."""
    return _get_deal(deal_id, session)


def _get_owned_deal(
    deal_id: int,
    current_user: User,
    session: Session,
) -> Deal:
    """Изменить сделку может её владелец или администратор."""
    deal = _get_deal(deal_id, session)
    if deal.owner_id != current_user.id and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет прав доступа к сделке",
        )
    return deal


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
    """Добавить в ответ данные о владельце и правах текущего пользователя."""
    owner = session.get(User, deal.owner_id)
    return DealRead(
        id=deal.id,
        title=deal.title,
        status=deal.status,
        owner_id=deal.owner_id,
        owner_email=owner.email if owner else "",
        is_owner=deal.owner_id == current_user.id,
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
    """Список сделок с фильтрами «мои» и «открытые»."""
    statement = select(Deal)
    if mine:
        statement = statement.where(Deal.owner_id == current_user.id)
    if open:
        statement = statement.where(Deal.status == "open")
    statement = statement.order_by(Deal.created_at.desc())

    deals = session.exec(statement).all()
    return [_to_read(deal, current_user, session) for deal in deals]


@router.post("", response_model=DealRead, status_code=status.HTTP_201_CREATED)
def create_deal(
    payload: DealCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealRead:
    """Создать сделку."""
    deal = Deal(
        title=payload.title,
        owner_id=current_user.id,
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
    """Обновить сделку может только владелец."""
    deal = _get_owned_deal(deal_id, current_user, session)
    updates = payload.model_dump(exclude_unset=True)

    if "status" in updates:
        new_status = updates["status"]
        if new_status not in ALLOWED_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid status",
            )
        # Комплектной можно отметить только сделку со всеми заполненными
        # разделами по ключевым полям.
        if new_status == "complete":
            missing = field_checklist.get_checklist(session, deal.id).missing
            if missing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Не хватает заполненных разделов: " + ", ".join(missing),
                )

    for field, value in updates.items():
        setattr(deal, field, value)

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
    """Удалить сделку может только владелец."""
    deal = _get_owned_deal(deal_id, current_user, session)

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
    session.delete(deal)
    session.commit()

    # Пустая папка сделки больше не нужна.
    deal_dir = Path("uploads") / str(deal_id)
    try:
        deal_dir.rmdir()
    except OSError:
        pass

    return {"ok": True}
