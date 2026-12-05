"""Роутер статусов сделок и матрицы доступа."""

import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, func, select

from ..auth import get_current_user, require_admin
from ..database import get_session
from ..models import Status as DealStatus, User
from ..schemas import StatusCreate, StatusRead, StatusUpdate
from ..services.deal_access import SYSTEM_STATUS_CODES, ensure_status_access

router = APIRouter(prefix="/api/statuses", tags=["statuses"])

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _get_status(status_id: int, session: Session) -> DealStatus:
    """Найти статус или вернуть 404."""
    row = session.get(DealStatus, status_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Status not found",
        )
    return row


def _validate_color(color: str) -> str:
    """Проверить цвет в формате #rrggbb."""
    value = color.strip()
    if not HEX_COLOR.match(value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Цвет должен быть в формате #rrggbb",
        )
    return value.lower()


def _name_taken(name: str, session: Session, exclude_id: int | None = None) -> bool:
    """Проверить, занято ли имя статуса (без учёта регистра)."""
    statement = select(DealStatus).where(
        func.lower(DealStatus.name) == name.strip().lower()
    )
    if exclude_id is not None:
        statement = statement.where(DealStatus.id != exclude_id)
    return session.exec(statement).first() is not None


@router.get("", response_model=list[StatusRead])
def list_statuses(
    include_inactive: bool = False,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[DealStatus]:
    """Список статусов. Неактивные видит только администратор."""
    if include_inactive and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Требуются права администратора",
        )
    statement = select(DealStatus).order_by(DealStatus.sort_order, DealStatus.id)
    if not include_inactive:
        statement = statement.where(DealStatus.is_active == True)  # noqa: E712
    return list(session.exec(statement).all())


@router.post("", response_model=StatusRead, status_code=status.HTTP_201_CREATED)
def create_status(
    payload: StatusCreate,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> DealStatus:
    """Создать статус и заполнить для него матрицу доступа."""
    name = payload.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Название статуса не может быть пустым",
        )
    if _name_taken(name, session):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Статус с таким названием уже есть",
        )

    sort_order = payload.sort_order
    if sort_order is None:
        current_max = session.exec(select(func.max(DealStatus.sort_order))).one()
        sort_order = (current_max or 0) + 10

    row = DealStatus(
        name=name,
        color=_validate_color(payload.color),
        sort_order=sort_order,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    ensure_status_access(session, row)
    session.commit()
    session.refresh(row)
    return row


@router.patch("/{status_id}", response_model=StatusRead)
def update_status(
    status_id: int,
    payload: StatusUpdate,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> DealStatus:
    """Переименовать статус, изменить цвет, порядок или активность."""
    row = _get_status(status_id, session)
    updates = payload.model_dump(exclude_unset=True)

    if "name" in updates:
        name = str(updates["name"]).strip()
        if not name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Название статуса не может быть пустым",
            )
        if _name_taken(name, session, exclude_id=row.id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Статус с таким названием уже есть",
            )
        row.name = name

    if "color" in updates:
        row.color = _validate_color(str(updates["color"]))

    if "sort_order" in updates:
        row.sort_order = int(updates["sort_order"])

    if "is_active" in updates:
        is_active = bool(updates["is_active"])
        if not is_active and row.code in SYSTEM_STATUS_CODES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Системный статус нельзя отключить",
            )
        if not is_active:
            active_count = session.exec(
                select(func.count(DealStatus.id)).where(
                    DealStatus.is_active == True  # noqa: E712
                )
            ).one()
            if active_count <= 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Должен остаться хотя бы один активный статус",
                )
        row.is_active = is_active

    session.add(row)
    session.commit()
    session.refresh(row)
    return row


@router.delete("/{status_id}")
def delete_status(
    status_id: int,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Мягко удалить статус: is_active = false.

    Системные open/complete не отключаем, иначе сломается чек-лист.
    """
    row = _get_status(status_id, session)
    if row.code in SYSTEM_STATUS_CODES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Системный статус нельзя удалить",
        )
    if row.is_active:
        active_count = session.exec(
            select(func.count(DealStatus.id)).where(
                DealStatus.is_active == True  # noqa: E712
            )
        ).one()
        if active_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Должен остаться хотя бы один активный статус",
            )
        row.is_active = False
        session.add(row)
        session.commit()
    return {"ok": True}
