"""Журнал действий пользователя по заказу.

Все значимые действия сотрудников (и часть системных событий транспорта)
пишутся в TimelineEvent и показываются в «Истории изменений» карточки
заказа. Хелпер только добавляет событие в сессию — коммитит вызывающий код
(у сервисов коммит уже может стоять внутри, тогда роутер коммитит после).
"""

from typing import Any, Optional

from sqlmodel import Session

from ..models import TimelineEvent, User


def user_display_name(user: Optional[User]) -> str:
    """Человекочитаемое имя пользователя: ФИО одной строкой или email."""
    if user is None:
        return ""
    parts = [
        (user.last_name or "").strip(),
        (user.first_name or "").strip(),
        (user.middle_name or "").strip(),
    ]
    name = " ".join(part for part in parts if part)
    return name or (user.email or "")


def _short(text: str, limit: int = 240) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def log_activity(
    session: Session,
    deal_id: int,
    user: Optional[User],
    *,
    title: str,
    description: str = "",
    event_type: str = "user_action",
    payload: Optional[dict[str, Any]] = None,
    transport_document_id: Optional[int] = None,
) -> TimelineEvent:
    """Добавить запись в журнал заказа (вызывающий коммитит сессию)."""
    event = TimelineEvent(
        deal_id=deal_id,
        transport_document_id=transport_document_id,
        event_type=event_type,
        title=_short(title, 200),
        description=_short(description),
        author_user_id=user.id if user is not None else None,
        payload=payload or {},
    )
    session.add(event)
    return event
