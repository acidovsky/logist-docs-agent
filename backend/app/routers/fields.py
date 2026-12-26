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
from ..field_schema import SYSTEM_FIELD, TAB_BY_KEY
from ..services import activity, deal_access, deal_fields, transport

router = APIRouter(prefix="/api/deals/{deal_id}/fields", tags=["fields"])

# Разделы, которые заполняются только из заявки (Saby) и не правятся вручную.
READONLY_TABS = {"vehicle_requirements"}


def _require_writable(tab: str) -> None:
    """Запретить ручное изменение строк раздела «Требования к транспорту»."""
    if tab in READONLY_TABS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Раздел «Требования к транспорту» берётся из заявки и не редактируется вручную",
        )


def _get_deal_for_read(deal_id: int, current_user: User, session: Session) -> Deal:
    """Просмотр полей разрешает сервис доступа."""
    return deal_access.require_view(deal_id, current_user, session)


def _get_owned_deal(
    deal_id: int,
    current_user: User,
    session: Session,
) -> Deal:
    """Изменение полей разрешает сервис доступа (владелец, назначенный, admin)."""
    return deal_access.require_edit(deal_id, current_user, session)


def _tab_label(tab_key: str) -> str:
    """Подпись вкладки для журнала."""
    tab = TAB_BY_KEY.get(tab_key)
    return tab["label"] if tab else tab_key


def _field_label(tab_key: str, field_key: str) -> str:
    """Подпись поля для журнала."""
    tab = TAB_BY_KEY.get(tab_key)
    if tab:
        for field in tab.get("fields", []):
            if field.get("key") == field_key:
                return str(field.get("label") or field_key)
    return field_key


def _current_value(
    session: Session, deal_id: int, tab_key: str, row_id: str, field_key: str
) -> str:
    """Текущее значение поля (до изменения) — для записи «было → стало»."""
    record = deal_fields.get_or_create(session, deal_id)
    rows = ((record.rows or {}).get("tabs") or {}).get(tab_key) or []
    for row in rows:
        if isinstance(row, dict) and row.get("id") == row_id:
            entry = (row.get("values") or {}).get(field_key)
            if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                return entry["value"]
            return ""
    return ""


def _row_summary(session: Session, deal_id: int, tab_key: str, row_id: str) -> str:
    """Короткая подпись строки (первые заполненные значения) — для журнала."""
    record = deal_fields.get_or_create(session, deal_id)
    rows = ((record.rows or {}).get("tabs") or {}).get(tab_key) or []
    for row in rows:
        if isinstance(row, dict) and row.get("id") == row_id:
            parts: list[str] = []
            for key, entry in (row.get("values") or {}).items():
                if key == SYSTEM_FIELD:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                    value = entry["value"].strip()
                    if value:
                        parts.append(value)
                if len(parts) >= 3:
                    break
            return " · ".join(parts)
    return ""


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
    _require_writable(payload.tab)
    _get_owned_deal(deal_id, current_user, session)
    old_value = _current_value(
        session, deal_id, payload.tab, payload.row_id, payload.field_key
    )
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
    new_value = (payload.value or "").strip()
    changed = new_value != old_value.strip()
    if changed:
        activity.log_activity(
            session, deal_id, current_user,
            title=(
                f"Изменено поле «{_field_label(payload.tab, payload.field_key)}»"
                f" в разделе «{_tab_label(payload.tab)}»"
            ),
            description=f"«{old_value.strip() or '—'}» → «{new_value or '—'}»",
            payload={
                "tab": payload.tab,
                "field_key": payload.field_key,
                "old": old_value,
                "new": new_value,
            },
        )
        session.commit()
    # Закончили редактирование поля — пересчитываем проверки ЭТрН и
    # помечаем черновики Saby к фоновому обновлению (если значение изменилось).
    transport.on_deal_changed(session, deal_id, mark_dirty=changed)
    return _response(deal_id, session)


@router.post("/rows", response_model=DealFieldsRead)
def create_row(
    deal_id: int,
    payload: FieldRowCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealFieldsRead:
    """Добавить строку во вкладку."""
    _require_writable(payload.tab)
    _get_owned_deal(deal_id, current_user, session)
    if not deal_fields.add_row(session, deal_id, payload.tab):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Вкладка не найдена",
        )
    activity.log_activity(
        session, deal_id, current_user,
        title=f"Добавлена строка в раздел «{_tab_label(payload.tab)}»",
        payload={"tab": payload.tab},
    )
    session.commit()
    transport.on_deal_changed(session, deal_id)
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
    _require_writable(tab)
    _get_owned_deal(deal_id, current_user, session)
    summary = _row_summary(session, deal_id, tab, row_id)
    if not deal_fields.delete_row(session, deal_id, tab, row_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Строка не найдена",
        )
    activity.log_activity(
        session, deal_id, current_user,
        title=f"Удалена строка из раздела «{_tab_label(tab)}»",
        description=summary,
        payload={"tab": tab},
    )
    session.commit()
    transport.on_deal_changed(session, deal_id)
    return _response(deal_id, session)
