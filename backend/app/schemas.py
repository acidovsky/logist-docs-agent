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
    last_name: str = ""
    first_name: str = ""
    middle_name: str = ""
    position: str = ""
    phone: str = ""


class UserRead(UserBase):
    """Ответ с данными пользователя."""

    id: int
    is_active: bool
    role_id: Optional[int] = None
    role: str = "user"
    last_name: str = ""
    first_name: str = ""
    middle_name: str = ""
    position: str = ""
    phone: str = ""
    created_at: datetime

    model_config = {"from_attributes": True}


class UserOptionRead(BaseModel):
    """Короткая карточка пользователя для назначения на сделку."""

    id: int
    email: str
    last_name: str = ""
    first_name: str = ""
    middle_name: str = ""
    position: str = ""

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    """Атрибуты пользователя, редактируемые в админке или самом профиле."""

    last_name: Optional[str] = None
    first_name: Optional[str] = None
    middle_name: Optional[str] = None
    position: Optional[str] = None
    phone: Optional[str] = None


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


class DocumentCommentCreate(BaseModel):
    """Новый комментарий к документу сделки."""

    text: str


class DocumentCommentRead(BaseModel):
    """Комментарий сотрудника к документу."""

    id: int
    deal_id: int
    document_id: int
    author_id: int
    author_email: str = ""
    text: str
    created_at: datetime

    model_config = {"from_attributes": True}


class SyncErrorRead(BaseModel):
    """Неразрешённая ошибка синхронизации с Saby."""

    id: int
    deal_id: int
    transport_document_id: Optional[int] = None
    doc_type: str = ""
    field_key: str = ""
    # error — ошибка; warning — предупреждение (черновик в Saby ждёт подписи).
    kind: str = "error"
    message: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ValidationSettingsRead(BaseModel):
    """Правила ошибок валидации: глобальные проверки и переопределения по статусам."""

    checks: dict[str, bool] = {}
    by_status: dict[str, dict[str, bool]] = {}


class ValidationSettingsUpdate(BaseModel):
    """Полная замена правил ошибок (только администратор)."""

    checks: dict[str, bool] = {}
    by_status: dict[str, dict[str, bool]] = {}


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
    expeditor_side: Literal["", "external", "us"] = ""
    takes_ownership: bool = False
    # Дата заказа (по умолчанию — сейчас) и назначенный менеджер
    # (по умолчанию — создатель).
    created_at: Optional[datetime] = None
    assigned_to_id: Optional[int] = None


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
    expeditor_side: Optional[Literal["", "external", "us"]] = None
    takes_ownership: Optional[bool] = None
    created_at: Optional[datetime] = None


class TransportDocumentSummaryRead(BaseModel):
    """Краткая карточка транспортного документа для списка сделок."""

    doc_type: str
    status: str
    number: str = ""
    saby_doc_id: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class FleetVehicleRead(BaseModel):
    """Машина из автопарка компании (агрегат по полям всех сделок)."""

    plate: str = ""
    brand: str = ""
    vin: str = ""
    type: str = ""
    label: str = ""
    # Признак примера: настоящих машин в заказах ещё нет, показываем образцы.
    example: bool = False
    # Машина уже добавлена в текущий заказ (подсвечивать, а не дублировать).
    in_deal: bool = False
    # Id строки в текущем заказе — по нему машину можно убрать крестиком.
    row_id: str = ""
    # Полная строка полей вкладки «Назначенный транспорт» — её и переносим в заказ.
    values: dict[str, str] = {}
    # Проверка против требования заявки этого заказа (только если задан deal_id):
    # meets_requirement=True — соответствует; иначе requirement_warning — первое
    # предупреждение («тип кузова…», «грузоподъёмность ниже…»).
    meets_requirement: bool = False
    requirement_warning: str = ""


class FleetVehiclePick(BaseModel):
    """Выбор машины из автопарка в заказ."""

    values: dict[str, str] = {}


class FleetPickResultRead(BaseModel):
    """Результат выбора машины: обновлённый автопарк + предупреждения.

    Предупреждения — несоответствие требованию заявки (тип кузова,
    грузоподъёмность). Они не блокируют назначение, только показывают ⚠.
    """

    vehicles: list[FleetVehicleRead] = []
    warnings: list[str] = []


class DealRead(DealBase):
    """Ответ со сделкой."""

    id: int
    number: Optional[int] = None
    status: str
    status_id: Optional[int] = None
    status_name: str = ""
    status_code: str = ""
    status_color: str = ""
    owner_id: int
    owner_email: str = ""
    owner_name: str = ""
    is_owner: bool = True
    assigned_to_id: Optional[int] = None
    assigned_to_email: str = ""
    is_assigned: bool = False
    can_edit: bool = False
    can_assign: bool = False
    # Источник заказа: "" — вручную, "saby" — импортированная заявка.
    # is_new: бейджик NEW — заказ от Saby ещё не назначен и в начальном статусе;
    # открытие карточки его не сбрасывает.
    source: str = ""
    saby_doc_id: Optional[str] = None
    is_new: bool = False
    # Сценарий перевозки.
    carrier_type: str = "own"
    has_expeditor: bool = False
    expeditor_side: str = ""
    takes_ownership: bool = False
    deleted_at: Optional[datetime] = None
    required_transport_types: list[str] = []
    transport_documents: list[TransportDocumentSummaryRead] = []
    # «Требуется: тент → Назначен: Свой (А123ВС)» или «… → Не назначен».
    transport_summary: str = ""
    section_items: dict[str, list[str]] = {}
    checklist: ChecklistRead
    # Вопросы перед отправкой: пустые ключевые поля + ошибки формата
    # (как в летающем блоке ошибок карточки заказа).
    problems_count: int = 0
    format_problems_count: int = 0
    # Ключ первого раздела с проблемой — куда вести из списка заказов.
    first_problem_tab: str = ""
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
    # Долгоживущий токен обновления: по нему клиент сам получает новый
    # access-токен, когда прежний истёк (без повторного входа).
    refresh_token: Optional[str] = None


class RefreshRequest(BaseModel):
    """Запрос обновления access-токена по refresh-токену."""

    refresh_token: str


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


class SendWarningRead(BaseModel):
    """Предупреждение нашей проверки перед отправкой в Saby."""

    field_key: str
    field_label: str = ""
    message: str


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
    # Реальное состояние документа в Saby и признак несохранённых изменений.
    saby_state: str = ""
    saby_unsynced: bool = False
    payload: dict = {}
    # Предупреждения нашей проверки при отправке (не блокируют Saby).
    send_warnings: list[SendWarningRead] = []
    # Ответ/сообщение Saby по последней отправке.
    send_message: str = ""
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
    # Кем совершено действие (для журнала действий сотрудников).
    author_name: str = ""
    author_email: str = ""
    payload: dict = {}

    model_config = {"from_attributes": True}


class AutocompleteValueRead(BaseModel):
    """Значение списка автодополнения поля заказа."""

    id: int
    field_key: str
    value: str
    source: str
    usage_count: int

    model_config = {"from_attributes": True}


class AutocompleteListRead(BaseModel):
    """Все значения одного поля для админ-страницы."""

    field_key: str
    label: str
    values: list[AutocompleteValueRead]


class AutocompleteAdd(BaseModel):
    """Ручное добавление значения в список поля."""

    value: str


class AutocompleteSyncRequest(BaseModel):
    """Параметры сбора значений из Saby."""

    date_from: Optional[str] = None
    date_to: Optional[str] = None
    limit_documents: int = 12


class AutocompleteSyncRead(BaseModel):
    """Итог синхронизации списков автодополнения."""

    created: dict[str, int] = {}
    total: dict[str, int] = {}
    documents_processed: int = 0
    saby_error: Optional[str] = None
    message: str = ""
