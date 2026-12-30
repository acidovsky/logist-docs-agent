"""Модели SQLModel: пользователь, сделка, документ, поля сделки."""

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Column, UniqueConstraint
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
    # Нормальные атрибуты пользователя помимо email.
    last_name: str = ""
    first_name: str = ""
    middle_name: str = ""
    position: str = ""
    phone: str = ""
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
    # Сценарий перевозки: own | hired | mixed.
    carrier_type: str = "own"
    # Есть ли в сделке экспедитор (влияет на набор ПЭ/ЭР).
    has_expeditor: bool = False
    # Кто экспедитор в сделке: external — внешняя компания (ПЭ исходящее,
    # ЭР входящее), us — мы сами для клиента (наоборот), "" — не выбрано.
    expeditor_side: str = ""
    # Принимаем ли груз во владение.
    takes_ownership: bool = False
    # Источник заказа: "" — создан вручную, "saby" — импортированная
    # заявка из Saby (владелец тогда системный пользователь Saby).
    source: str = ""
    saby_doc_id: Optional[str] = Field(default=None, index=True)
    # Мягкое удаление: заказ в корзине, данные и файлы не трогаем.
    deleted_at: Optional[datetime] = None
    # Сквозной номер заказа: назначается при создании, не переиспользуется.
    number: Optional[int] = Field(default=None, index=True, unique=True)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"onupdate": utcnow},
    )


class RoutePoint(SQLModel, table=True):
    """Пункт маршрута сделки: загрузка или выгрузка."""

    id: Optional[int] = Field(default=None, primary_key=True)
    deal_id: int = Field(foreign_key="deal.id", index=True)
    # load | unload.
    kind: str = "load"
    address: str = ""
    planned_at: Optional[datetime] = None
    contact: str = ""
    comment: str = ""
    sort_order: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"onupdate": utcnow},
    )


class TransportDocument(SQLModel, table=True):
    """Электронный транспортный документ сделки (ЭТрН, заявка, ДО и т.п.)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    deal_id: int = Field(foreign_key="deal.id", index=True)
    # EZZ | EPL | ETRN | PE | ER | DO.
    doc_type: str = Field(index=True)
    # created | sent_to_saby | corrected.
    status: str = "created"
    # ЭТрН создаётся отдельно на каждый пункт выгрузки.
    route_point_id: Optional[int] = Field(
        default=None, foreign_key="routepoint.id", index=True
    )
    number: str = ""
    saby_doc_id: Optional[str] = None
    # Перевозчик из справочника водителей: id строки, ФИО и телефон.
    carrier_driver_row_id: Optional[str] = None
    carrier_name: str = ""
    carrier_phone: str = ""
    # QR перевозчика приходит готовым из Saby (ГИС ЭПД), мы его не генерируем.
    saby_qr_url: str = ""
    # Снимок полей заказа, из которых собран документ (для превью и аудита).
    payload: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"onupdate": utcnow},
    )


class TimelineEvent(SQLModel, table=True):
    """Событие таймлайна исполнения сделки."""

    id: Optional[int] = Field(default=None, primary_key=True)
    deal_id: int = Field(foreign_key="deal.id", index=True)
    transport_document_id: Optional[int] = Field(
        default=None, foreign_key="transportdocument.id", index=True
    )
    # Машинный код события: created | sent_to_saby | corrected | note.
    event_type: str = ""
    title: str = ""
    description: str = ""
    occurred_at: datetime = Field(default_factory=utcnow)
    author_user_id: Optional[int] = Field(default=None, foreign_key="user.id")
    payload: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )


class DocumentComment(SQLModel, table=True):
    """Комментарий сотрудника к загруженному документу сделки."""

    id: Optional[int] = Field(default=None, primary_key=True)
    deal_id: int = Field(foreign_key="deal.id", index=True)
    document_id: int = Field(foreign_key="document.id", index=True)
    author_id: int = Field(foreign_key="user.id", index=True)
    author_email: str = ""
    text: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class SyncError(SQLModel, table=True):
    """Ошибка или предупреждение синхронизации с Saby по заказу.

    kind: "error" — настоящая ошибка (конфликт, невалидные поля, Saby отказал);
    "warning" — не блокирующее уведомление об ограничении/действии
    пользователя (например, документ создан в Saby черновиком и ждёт подписи).
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    deal_id: int = Field(foreign_key="deal.id", index=True)
    transport_document_id: Optional[int] = Field(
        default=None, foreign_key="transportdocument.id", index=True
    )
    doc_type: str = ""
    field_key: str = ""
    # error — настоящая ошибка; warning — уведомление об ограничении/действии.
    kind: str = "error"
    message: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    resolved_at: Optional[datetime] = None


class AppSettings(SQLModel, table=True):
    """Глобальные настройки приложения одним JSON-документом по ключу.

    Сейчас используется для правил ошибок валидации
    (key='validation_rules'): какие проверки считаются ошибками
    и их переопределения по статусам сделок.
    """

    key: str = Field(primary_key=True)
    data: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    updated_at: datetime = Field(default_factory=utcnow)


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


class SabyCacheEntry(SQLModel, table=True):
    """Кэш ответов Saby (списки документов, контрагенты, карточки).

    Ключ описывает запрос (тип данных и период), payload — нормализованный
    ответ. Записи переживают перезапуск backend, поэтому страница
    «Документы Saby» открывается сразу, а устаревший кэш обновляется
    в фоновом потоке (см. services.saby_import).
    """

    cache_key: str = Field(primary_key=True)
    payload: Any = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    fetched_at: datetime = Field(default_factory=utcnow)


class AutocompleteValue(SQLModel, table=True):
    """Значение списка автодополнения для поля заказа.

    source: "saby" — собрано из документов Saby, "manual" — добавлено
    администратором, "default" — стартовый список.
    """

    __table_args__ = (
        UniqueConstraint("field_key", "value", name="uq_autocomplete_field_value"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    field_key: str = Field(index=True)
    value: str
    source: str = Field(default="manual")
    usage_count: int = Field(default=0)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
