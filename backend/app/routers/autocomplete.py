"""API автодополнения полей заказа и управления списками значений.

Подсказки доступны любому авторизованному пользователю; просмотр всех
списков, ручное добавление/удаление и сбор из Saby — только администратору.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlmodel import Session

from ..auth import get_current_user, require_admin
from ..database import get_session
from ..models import User
from ..schemas import (
    AutocompleteAdd,
    AutocompleteListRead,
    AutocompleteSyncRead,
    AutocompleteSyncRequest,
    AutocompleteValueRead,
)
from ..services import autocomplete as autocomplete_service

router = APIRouter(prefix="/api/autocomplete", tags=["autocomplete"])


@router.get("/suggestions/{field_key}", response_model=list[str])
def get_suggestions(
    field_key: str,
    q: str = "",
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[str]:
    """Подсказки для поля с фильтрацией по введённому тексту."""
    try:
        return autocomplete_service.get_suggestions(session, field_key, q, limit)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc


@router.get("/lists", response_model=list[AutocompleteListRead])
def get_lists(
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> list[dict]:
    """Все списки автодополнения по полям заказа (только администратор)."""
    return autocomplete_service.list_all(session)


@router.post("/values/{field_key}", response_model=AutocompleteValueRead)
def add_value(
    field_key: str,
    payload: AutocompleteAdd,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """Добавить значение в список поля вручную (только администратор)."""
    try:
        return autocomplete_service.add_value(
            session, field_key, payload.value, source="manual"
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.delete(
    "/values/{value_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_value(
    value_id: int,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> Response:
    """Удалить значение из списка (только администратор)."""
    if not autocomplete_service.delete_value(session, value_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Значение не найдено",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sync-saby", response_model=AutocompleteSyncRead)
def sync_saby(
    payload: AutocompleteSyncRequest | None = None,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    """Собрать значения из локальных сделок и XML документов Saby."""
    options = payload or AutocompleteSyncRequest()
    return autocomplete_service.sync_from_saby(
        session,
        date_from=options.date_from,
        date_to=options.date_to,
        limit_documents=options.limit_documents,
    )
