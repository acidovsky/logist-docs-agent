"""Роутер пользовательских настроек отображения."""

from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlmodel import Session

from ..auth import get_current_user
from ..database import get_session
from ..models import User, UserSettings, utcnow

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/me/settings")
def get_my_settings(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Вернуть сохранённые настройки отображения текущего пользователя."""
    record = session.get(UserSettings, current_user.id)
    return record.data if record else {}


@router.put("/me/settings")
def save_my_settings(
    payload: dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Сохранить раздел настроек, не стирая остальные.

    Страницы «Сделки» и «Документы Saby» присылают только свой раздел,
    поэтому верхнеуровневые ключи объединяются с уже сохранёнными.
    """
    record = session.get(UserSettings, current_user.id)
    if record is None:
        record = UserSettings(user_id=current_user.id, data=payload)
        session.add(record)
    else:
        record.data = {**(record.data or {}), **payload}
        record.updated_at = utcnow()
    session.commit()
    session.refresh(record)
    return record.data
