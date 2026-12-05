"""Роутер ролей и матрицы доступа «роль × статус»."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, func, select

from ..auth import require_admin
from ..database import get_session
from ..models import Role, RoleStatusAccess, Status as DealStatus, User
from ..schemas import (
    RoleAccessItem,
    RoleAccessUpdate,
    RoleCreate,
    RoleRead,
    RoleUpdate,
)
from ..services.deal_access import ensure_role_access

router = APIRouter(prefix="/api/roles", tags=["roles"])


def _get_role(role_id: int, session: Session) -> Role:
    """Найти роль или вернуть 404."""
    role = session.get(Role, role_id)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found",
        )
    return role


@router.get("", response_model=list[RoleRead])
def list_roles(
    include_inactive: bool = False,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> list[Role]:
    """Список ролей для админ-панели."""
    statement = select(Role).order_by(Role.id)
    if not include_inactive:
        statement = statement.where(Role.is_active == True)  # noqa: E712
    return list(session.exec(statement).all())


@router.post("", response_model=RoleRead, status_code=status.HTTP_201_CREATED)
def create_role(
    payload: RoleCreate,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> Role:
    """Создать роль и заполнить для неё матрицу доступа."""
    name = payload.name.strip().lower()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Название роли не может быть пустым",
        )
    existing = session.exec(select(Role).where(Role.name == name)).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Роль с таким названием уже есть",
        )
    role = Role(
        name=name,
        description=payload.description.strip(),
        is_system=False,
    )
    session.add(role)
    session.commit()
    session.refresh(role)
    ensure_role_access(session, role)
    session.commit()
    session.refresh(role)
    return role


@router.patch("/{role_id}", response_model=RoleRead)
def update_role(
    role_id: int,
    payload: RoleUpdate,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> Role:
    """Обновить описание или активность роли.

    Имя системной роли менять нельзя: на него завязаны проверки admin/user.
    """
    role = _get_role(role_id, session)
    updates = payload.model_dump(exclude_unset=True)

    if "description" in updates:
        role.description = str(updates["description"]).strip()

    if "is_active" in updates:
        is_active = bool(updates["is_active"])
        if not is_active and role.is_system:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Системную роль нельзя отключить",
            )
        role.is_active = is_active

    session.add(role)
    session.commit()
    session.refresh(role)
    return role


@router.delete("/{role_id}")
def delete_role(
    role_id: int,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Удалить роль, если она не системная и не назначена пользователям."""
    role = _get_role(role_id, session)
    if role.is_system:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Системную роль нельзя удалить",
        )
    users_count = session.exec(
        select(func.count(User.id)).where(User.role_id == role.id)
    ).one()
    if users_count:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Роль назначена пользователям: сначала смените им роль",
        )
    rows = session.exec(
        select(RoleStatusAccess).where(RoleStatusAccess.role_id == role.id)
    ).all()
    for row in rows:
        session.delete(row)
    session.delete(role)
    session.commit()
    return {"ok": True}


@router.get("/{role_id}/access", response_model=list[RoleAccessItem])
def get_role_access(
    role_id: int,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> list[RoleAccessItem]:
    """Вернуть матрицу доступа роли ко всем статусам."""
    _get_role(role_id, session)
    statuses = session.exec(
        select(DealStatus).order_by(DealStatus.sort_order, DealStatus.id)
    ).all()
    result: list[RoleAccessItem] = []
    for status_row in statuses:
        access = session.get(RoleStatusAccess, (role_id, status_row.id))
        result.append(
            RoleAccessItem(
                status_id=status_row.id,
                can_view=access.can_view if access else False,
                can_edit=access.can_edit if access else False,
            )
        )
    return result


@router.put("/{role_id}/access", response_model=list[RoleAccessItem])
def save_role_access(
    role_id: int,
    payload: RoleAccessUpdate,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> list[RoleAccessItem]:
    """Сохранить матрицу доступа роли по присланным статусам."""
    _get_role(role_id, session)
    for item in payload.items:
        status_row = session.get(DealStatus, item.status_id)
        if status_row is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Status {item.status_id} not found",
            )
        access = session.get(RoleStatusAccess, (role_id, item.status_id))
        if access is None:
            access = RoleStatusAccess(
                role_id=role_id,
                status_id=item.status_id,
            )
        access.can_view = item.can_view
        access.can_edit = item.can_edit
        session.add(access)
    session.commit()
    return get_role_access(role_id, current_user, session)
