"""Роутер настроек правил ошибок валидации.

GET доступен любому авторизованному пользователю: правила нужны фронтенду
для подсветки ошибок в карточке заказа. PUT — только администратору.
"""

from fastapi import APIRouter, Depends
from sqlmodel import Session

from ..auth import get_current_user, require_admin
from ..database import get_session
from ..models import User
from ..schemas import ValidationSettingsRead, ValidationSettingsUpdate
from ..services import validation_settings

router = APIRouter(prefix="/api/admin", tags=["admin-settings"])


@router.get(
    "/validation-settings", response_model=ValidationSettingsRead
)
def get_validation_settings(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Текущие правила ошибок (глобальные + переопределения по статусам)."""
    return validation_settings.load_data(session)


@router.put(
    "/validation-settings", response_model=ValidationSettingsRead
)
def update_validation_settings(
    payload: ValidationSettingsUpdate,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    """Сохранить правила ошибок (только администратор)."""
    return validation_settings.save_data(
        session,
        {"checks": payload.checks, "by_status": payload.by_status},
    )
