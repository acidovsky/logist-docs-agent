"""Pydantic-схемы запросов и ответов."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel


class UserBase(BaseModel):
    """Базовые поля пользователя."""

    email: str


class UserCreate(UserBase):
    """Регистрация пользователя."""

    password: str


class UserRead(UserBase):
    """Ответ с данными пользователя."""

    id: int
    is_active: bool
    role_id: Optional[int] = None
    role: str = "user"
    created_at: datetime

    model_config = {"from_attributes": True}


class UserOptionRead(BaseModel):
    """Короткая карточка пользователя для назначения на сделку."""

    id: int
    email: str

    model_config = {"from_attributes": True}


class UserRoleUpdate(BaseModel):
    """Смена роли пользователя администратором."""

    role_id: int


class RoleRead(BaseModel):
    """Роль пользователя."""

    id: int
    name: str
    description: str = ""
    is_system: bool = False
    is_active: bool = True
    created_at: datetime

    model_config = {"from_attributes": True}


class RoleCreate(BaseModel):
    """Создание роли."""

    name: str
    description: str = ""


class RoleUpdate(BaseModel):
    """Частичное обновление роли."""

    description: Optional[str] = None
    is_active: Optional[bool] = None


class StatusRead(BaseModel):
    """Статус сделки."""

    id: int
    name: str
    code: Optional[str] = None
    sort_order: int = 0
    color: str = "#64748b"
    is_active: bool = True
    created_at: datetime

    model_config = {"from_attributes": True}


class StatusCreate(BaseModel):
    """Создание статуса."""

    name: str
    color: str = "#64748b"
    sort_order: Optional[int] = None


class StatusUpdate(BaseModel):
    """Частичное обновление статуса."""

    name: Optional[str] = None
    color: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class RoleAccessItem(BaseModel):
    """Одна ячейка матрицы «роль × статус»."""

    status_id: int
    can_view: bool = False
    can_edit: bool = False


class RoleAccessUpdate(BaseModel):
    """Полная матрица доступа для одной роли."""

    items: list[RoleAccessItem]


class ChecklistRead(BaseModel):
    """Результат проверки комплектности по полям сделки."""

    present: list[str]
    missing: list[str]
    present_keys: list[str] = []
    missing_keys: list[str] = []


class DealBase(BaseModel):
    """Базовые поля сделки."""

    title: str


class DealCreate(DealBase):
    """Создание заказа."""

    carrier_type: Literal["own", "hired", "mixed"] = "own"
    has_expeditor: bool = False
    takes_ownership: bool = False


class DealUpdate(BaseModel):
    """Частичное обновление заказа."""

    title: Optional[str] = None
    # Устаревшее поле комплектности: open | complete.
    status: Optional[str] = None
    status_id: Optional[int] = None
    # None означает «снять назначение».
    assigned_to_id: Optional[int] = None
    # Сценарий перевозки (нужен только системе, не главному экрану).
    carrier_type: Optional[Literal["own", "hired", "mixed"]] = None
    has_expeditor: Optional[bool] = None
    takes_ownership: Optional[bool] = None


class DealRead(DealBase):
    """Ответ со сделкой."""

    id: int
    status: str
    status_id: Optional[int] = None
    status_name: str = ""
    status_color: str = ""
    owner_id: int
    owner_email: str = ""
    is_owner: bool = True
    assigned_to_id: Optional[int] = None
    assigned_to_email: str = ""
    is_assigned: bool = False
    can_edit: bool = False
    can_assign: bool = False
    # Сценарий перевозки.
    carrier_type: str = "own"
    has_expeditor: bool = False
    takes_ownership: bool = False
    checklist: ChecklistRead
    # Количество документов с типом «Другое» (как в таблице документов).
    other_count: int = 0
    # Число записей со значениями по каждому разделу полей сделки.
    tab_counts: dict[str, int] = {}
    # Названия документов по разделам. Ключ 'other' — документы без раздела.
    documents: dict[str, list[str]] = {}
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DocumentRead(BaseModel):
    """Ответ с документом."""

    id: int
    deal_id: int
    doc_type: Optional[str] = None
    filename: str
    file_path: str
    tab_key: Optional[str] = None
    tab_label: str = "Без раздела"
    ocr_text: Optional[str] = None
    confidence: Optional[float] = None
    doc_type_source: Optional[str] = "ocr"
    doc_type_manual: bool = False
    uploaded_at: datetime

    model_config = {"from_attributes": True}


class DocumentTypeUpdate(BaseModel):
    """Ручная смена типа документа."""

    doc_type: str


class DocumentTabUpdate(BaseModel):
    """Перенос документа в другой раздел (или в «Другое» — 'other')."""

    tab: str


class DocumentTextRead(BaseModel):
    """Распознанный текст документа."""

    document_id: int
    ocr_text: str


class UserLogin(BaseModel):
    """Вход пользователя."""

    email: str
    password: str


class Token(BaseModel):
    """Ответ с токеном доступа."""

    access_token: str
    token_type: str


class TokenData(BaseModel):
    """Данные, извлечённые из токена."""

    email: str


class FieldValueRead(BaseModel):
    """Значение одного поля в строке."""

    key: str
    label: str
    value: Optional[str] = None
    confidence: Optional[float] = None
    source: str = "empty"  # ocr | manual | system | saby | empty
    source_document_id: Optional[int] = None


class FieldRowRead(BaseModel):
    """Одна строка (запись) внутри вкладки."""

    id: str
    values: list[FieldValueRead]


class FieldTabRead(BaseModel):
    """Вкладка с набором строк."""

    key: str
    label: str
    rows: list[FieldRowRead]


class DealFieldsRead(BaseModel):
    """Все поля сделки по вкладкам."""

    deal_id: int
    tabs: list[FieldTabRead]


class FieldValuePatch(BaseModel):
    """Ручное обновление одного поля."""

    tab: str
    row_id: str
    field_key: str
    value: Optional[str] = None


class FieldRowCreate(BaseModel):
    """Запрос на добавление строки во вкладку."""

    tab: str


class SabyDocumentRead(BaseModel):
    """Входящий документ Saby, из которого получен контрагент."""

    id: str
    type: str
    type_name: str
    number: str
    date: str
    state: str


class SabyCounterpartyRead(BaseModel):
    """Контрагент из входящих документов Saby."""

    inn: str
    kpp: str
    name: str
    full_name: str
    address: str
    kind: str
    edo_id: str
    documents_count: int
    document_types: dict[str, int]
    last_document_date: str
    documents: list[SabyDocumentRead]


class SabyImportRequest(BaseModel):
    """Запрос на перенос контрагентов в сделку."""

    inns: list[str]
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    refresh: bool = False


class SabyTypeRead(BaseModel):
    """Тип документа Saby, доступный приложению."""

    code: str
    name: str
    documents_count: int


class SabyDocumentItemRead(BaseModel):
    """Строка списка документов Saby (по всем доступным типам)."""

    id: str
    type: str
    type_name: str
    number: str
    date: str
    state: str
    name: str
    party_name: str = ""
    party_inn: str = ""


class SabyDocumentDetailRead(BaseModel):
    """Карточка документа Saby с реквизитами и ссылками на файлы."""

    id: str
    type: str
    type_name: str
    number: str
    date: str
    state: str
    name: str
    pdf_url: str = ""
    archive_url: str = ""
    party_name: str = ""
    party_inn: str = ""
    raw: dict


class TestRunDealRead(BaseModel):
    """Состояние обработки одной тестовой сделки."""

    id: int
    title: str
    document_count: int = 0
    state: str = "pending"
    documents: Optional[int] = None
    documents_failed: int = 0
    type_changes: int = 0
    restored_manual: int = 0
    extracted_fields: int = 0
    rolled_back: bool = False
    before: dict[str, int] = {}
    after: dict[str, int] = {}
    error: Optional[str] = None


class TestRunDeepSeekRead(BaseModel):
    """Доступность модели извлечения полей."""

    configured: bool = False
    retry_in: int = 0
    ollama_enabled: bool = False


class TestRunJobRead(BaseModel):
    """Состояние фонового тестового прогона."""

    status: str = "idle"
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    total_deals: int = 0
    processed_deals: int = 0
    current_deal_id: Optional[int] = None
    current_deal_title: str = ""
    current_message: str = ""
    current_stage: str = ""
    current_document: Optional[str] = None
    current_document_index: Optional[int] = None
    current_document_total: Optional[int] = None
    deals: list[TestRunDealRead] = []
    error: Optional[str] = None


class TestRunRead(BaseModel):
    """Ответ страницы администрирования с прогоном."""

    job: TestRunJobRead
    targets: list[TestRunDealRead] = []
    deepseek: TestRunDeepSeekRead


class ScenarioRead(BaseModel):
    """Сценарий перевозки заказа и требуемый набор документов."""

    deal_id: int
    carrier_type: str = "own"
    has_expeditor: bool = False
    takes_ownership: bool = False
    required_types: list[str] = []


class RoutePointCreate(BaseModel):
    """Пункт маршрута: загрузка или выгрузка."""

    kind: Literal["load", "unload"] = "load"
    address: str = ""
    planned_at: Optional[datetime] = None
    contact: str = ""
    comment: str = ""
    sort_order: int = 0


class RoutePointRead(BaseModel):
    """Ответ с пунктом маршрута."""

    id: int
    deal_id: int
    kind: str = "load"
    address: str = ""
    planned_at: Optional[datetime] = None
    contact: str = ""
    comment: str = ""
    sort_order: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class TransportDocumentCreate(BaseModel):
    """Создание электронного транспортного документа."""

    doc_type: Literal["EZZ", "EPL", "ETRN", "PE", "ER", "DO"]
    route_point_id: Optional[int] = None
    number: str = ""
    carrier_driver_row_id: Optional[str] = None
    carrier_name: str = ""
    carrier_phone: str = ""


class TransportDocumentRead(BaseModel):
    """Ответ с электронным транспортным документом."""

    id: int
    deal_id: int
    doc_type: str
    status: str = "created"
    route_point_id: Optional[int] = None
    number: str = ""
    saby_doc_id: Optional[str] = None
    carrier_driver_row_id: Optional[str] = None
    carrier_name: str = ""
    carrier_phone: str = ""
    saby_qr_url: str = ""
    payload: dict = {}
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class TransportQrRead(BaseModel):
    """QR перевозчика — только то, что прислал Saby; мы его не генерируем."""

    available: bool = False
    qr_url: str = ""
    message: str = ""


class TimelineEventRead(BaseModel):
    """Событие таймлайна заказа."""

    id: int
    deal_id: int
    transport_document_id: Optional[int] = None
    event_type: str = ""
    title: str = ""
    description: str = ""
    occurred_at: datetime
    author_user_id: Optional[int] = None

    model_config = {"from_attributes": True}
