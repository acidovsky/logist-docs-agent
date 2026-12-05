"""Модели SQLModel: пользователь, сделка, документ, поля сделки."""

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel

from .field_schema import OTHER_TAB_KEY, tab_label as resolve_tab_label


def utcnow() -> datetime:
    """Текущее время в UTC с часовым поясом."""
    return datetime.now(timezone.utc)


class Role(SQLModel, table=True):
    """Роль пользователя. Стартовый набор: admin и user."""

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    description: str = ""
    # Системные роли нельзя удалить и переименовать.
    is_system: bool = False
    is_active: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class Status(SQLModel, table=True):
    """Статус сделки. Один статус общий для всех сделок."""

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    # Технический код для системных статусов: open | complete.
    code: Optional[str] = Field(default=None, unique=True)
    sort_order: int = 0
    color: str = "#64748b"
    is_active: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class RoleStatusAccess(SQLModel, table=True):
    """Права роли на статус: просмотр и редактирование сделок."""

    role_id: int = Field(primary_key=True, foreign_key="role.id")
    status_id: int = Field(primary_key=True, foreign_key="status.id")
    can_view: bool = False
    can_edit: bool = False


class User(SQLModel, table=True):
    """Пользователь сервиса."""

    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(index=True, unique=True)
    hashed_password: str
    is_active: bool = True
    # Ссылка на роль. Строка role остаётся зеркалом имени роли для
    # совместимости со старыми проверками и ответами API.
    role_id: Optional[int] = Field(default=None, foreign_key="role.id", index=True)
    role: str = "user"
    created_at: datetime = Field(default_factory=utcnow)


class UserSettings(SQLModel, table=True):
    """Настройки отображения пользователя (фильтры, видимость колонок)."""

    user_id: int = Field(primary_key=True, foreign_key="user.id")
    data: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    updated_at: datetime = Field(default_factory=utcnow)


class Deal(SQLModel, table=True):
    """Сделка — один пакет документов."""

    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    # Техническое зеркало комплектности: open | complete. Нужно для чек-листа
    # и старых фильтров; канонический статус хранится в status_id.
    status: str = "open"
    status_id: Optional[int] = Field(default=None, foreign_key="status.id", index=True)
    owner_id: int = Field(foreign_key="user.id", index=True)
    # Пользователь, которому назначена сделка. Назначать может владелец или админ.
    assigned_to_id: Optional[int] = Field(
        default=None, foreign_key="user.id", index=True
    )
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"onupdate": utcnow},
    )


class Document(SQLModel, table=True):
    """Документ внутри сделки."""

    id: Optional[int] = Field(default=None, primary_key=True)
    deal_id: int = Field(foreign_key="deal.id", index=True)
    doc_type: Optional[str] = None
    filename: str
    file_path: str
    # Ключ раздела полей, к которому привязан документ. Пустое значение —
    # старые документы и документы, загруженные в раздел «Другое».
    tab_key: Optional[str] = None
    ocr_text: Optional[str] = None
    confidence: Optional[float] = None
    # Источник авто-классификации: ocr, filename, header, context, llm, manual.
    doc_type_source: Optional[str] = "ocr"
    # Ручной тип не должен перезаписываться повторной классификацией.
    doc_type_manual: bool = False
    uploaded_at: datetime = Field(default_factory=utcnow)

    @property
    def tab_label(self) -> str:
        """Подпись раздела для ответа API."""
        return resolve_tab_label(self.tab_key or OTHER_TAB_KEY)


class DealFields(SQLModel, table=True):
    """Распознанные и вручную заполненные поля сделки.

    Данные хранятся одним JSON-документом: вкладка -> список строк -> значения.
    Такой формат позволяет добавлять несколько записей на вкладку
    (например, несколько транспортных средств) без жёсткой схемы БД.
    """

    deal_id: int = Field(primary_key=True, foreign_key="deal.id")
    rows: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    updated_at: datetime = Field(default_factory=utcnow)
