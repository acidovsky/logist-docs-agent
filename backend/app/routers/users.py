"""Роутер пользователей, ролей и настроек отображения."""

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlmodel import Session, func, select

from ..auth import get_current_user, require_admin
from ..database import get_session
from ..models import Role, User, UserSettings, utcnow
from ..schemas import UserOptionRead, UserProfileUpdate, UserRead, UserRoleUpdate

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


@router.get("/assignable", response_model=list[UserOptionRead])
def list_assignable_users(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[User]:
    """Активные пользователи для выбора «Назначить сделку» (без системного Saby)."""
    from ..services.deal_access import SABY_SYSTEM_EMAIL

    return list(
        session.exec(
            select(User)
            .where(User.is_active == True)  # noqa: E712
            .where(User.email != SABY_SYSTEM_EMAIL)
            .order_by(User.email)
        ).all()
    )


@router.get("", response_model=list[UserRead])
def list_users(
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> list[User]:
    """Список всех пользователей для админ-панели."""
    return list(session.exec(select(User).order_by(User.email)).all())


@router.patch("/me/profile", response_model=UserRead)
def update_my_profile(
    payload: UserProfileUpdate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> User:
    """Изменить свои ФИО, должность и телефон."""
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(current_user, field, (value or "").strip())
    session.add(current_user)
    session.commit()
    session.refresh(current_user)
    return current_user


@router.patch("/{user_id}", response_model=UserRead)
def update_user_profile(
    user_id: int,
    payload: UserProfileUpdate,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> User:
    """Изменить ФИО, должность и телефон пользователя (админка)."""
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(user, field, (value or "").strip())
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


@router.patch("/{user_id}/role", response_model=UserRead)
def update_user_role(
    user_id: int,
    payload: UserRoleUpdate,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> User:
    """Сменить роль пользователя.

    Нельзя снять роль admin с последнего активного администратора, иначе
    в системе не останется того, кто может управлять ролями и статусами.
    """
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    role = session.get(Role, payload.role_id)
    if role is None or not role.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Роль не найдена или отключена",
        )

    admin_role = session.exec(select(Role).where(Role.name == "admin")).first()
    if (
        admin_role is not None
        and user.role_id == admin_role.id
        and role.id != admin_role.id
    ):
        admins_count = session.exec(
            select(func.count(User.id)).where(
                User.role_id == admin_role.id,
                User.is_active == True,  # noqa: E712
            )
        ).one()
        if admins_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Нельзя снять роль с последнего администратора",
            )

    user.role_id = role.id
    user.role = role.name
    session.add(user)
    session.commit()
    session.refresh(user)
    return user
