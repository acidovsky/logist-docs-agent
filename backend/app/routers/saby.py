"""Роутер импорта контрагентов из Saby в сделки."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session

from ..auth import get_current_user
from ..database import get_session
from ..models import Deal, User
from ..schemas import (
    DealFieldsRead,
    SabyCounterpartyRead,
    SabyImportRequest,
)
from ..services import deal_fields, saby_import

router = APIRouter(tags=["saby"])
SabyError = saby_import.SabyError


def _get_owned_deal(
    deal_id: int,
    current_user: User,
    session: Session,
) -> Deal:
    """Изменить контрагентов может только владелец сделки."""
    deal = session.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deal not found")
    if deal.owner_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет прав доступа к сделке",
        )
    return deal


def _check_credentials() -> None:
    if not saby_import.has_real_credentials():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нет ключей Saby: заполните .saby.local.json",
        )


@router.get("/api/saby/counterparties", response_model=list[SabyCounterpartyRead])
def get_counterparties(
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    """Контрагенты из входящих документов Saby за период."""
    _check_credentials()
    try:
        return saby_import.list_counterparties(date_from, date_to, refresh)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except SabyError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.post("/api/deals/{deal_id}/saby/counterparties", response_model=DealFieldsRead)
def import_counterparties(
    deal_id: int,
    payload: SabyImportRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealFieldsRead:
    """Добавить выбранных контрагентов в сделку."""
    _get_owned_deal(deal_id, current_user, session)
    _check_credentials()
    try:
        saby_import.import_to_deal(
            session,
            deal_id,
            payload.inns,
            payload.date_from,
            payload.date_to,
            payload.refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except SabyError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    record = deal_fields.get_or_create(session, deal_id)
    return deal_fields.build_response(deal_id, record.rows)
