"""Роутер полей сделки: вкладки, строки и значения из документов."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session

from ..auth import get_current_user
from ..database import get_session
from ..models import Deal, User
from ..schemas import (
    DealFieldsRead,
    FieldRowCreate,
    FieldValuePatch,
)
from ..services import deal_fields

router = APIRouter(prefix="/api/deals/{deal_id}/fields", tags=["fields"])


def _get_deal_for_read(deal_id: int, current_user: User, session: Session) -> Deal:
    """Просмотр полей доступен любому авторизованному пользователю."""
    deal = session.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Deal not found",
        )
    return deal


def _get_owned_deal(
    deal_id: int,
    current_user: User,
    session: Session,
) -> Deal:
    """Изменить поля может только владелец сделки."""
    deal = _get_deal_for_read(deal_id, current_user, session)
    if deal.owner_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет прав доступа к сделке",
        )
    return deal


def _response(deal_id: int, session: Session) -> DealFieldsRead:
    """Вернуть актуальные поля сделки."""
    record = deal_fields.get_or_create(session, deal_id)
    return deal_fields.build_response(deal_id, record.rows)


@router.get("", response_model=DealFieldsRead)
def get_fields(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealFieldsRead:
    """Получить все вкладки и поля сделки."""
    _get_deal_for_read(deal_id, current_user, session)
    return _response(deal_id, session)


@router.patch("/values", response_model=DealFieldsRead)
def patch_value(
    deal_id: int,
    payload: FieldValuePatch,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealFieldsRead:
    """Сохранить вручную введённое значение поля."""
    _get_owned_deal(deal_id, current_user, session)
    updated = deal_fields.update_value(
        session,
        deal_id,
        payload.tab,
        payload.row_id,
        payload.field_key,
        payload.value,
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Поле или строка не найдены",
        )
    return _response(deal_id, session)


@router.post("/rows", response_model=DealFieldsRead)
def create_row(
    deal_id: int,
    payload: FieldRowCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealFieldsRead:
    """Добавить строку во вкладку."""
    _get_owned_deal(deal_id, current_user, session)
    if not deal_fields.add_row(session, deal_id, payload.tab):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Вкладка не найдена",
        )
    return _response(deal_id, session)


@router.delete("/rows/{row_id}", response_model=DealFieldsRead)
def delete_row(
    deal_id: int,
    row_id: str,
    tab: str = Query(..., description="Ключ вкладки"),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealFieldsRead:
    """Удалить строку вкладки."""
    _get_owned_deal(deal_id, current_user, session)
    if not deal_fields.delete_row(session, deal_id, tab, row_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Строка не найдена",
        )
    return _response(deal_id, session)
