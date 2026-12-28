"""Схема полей сделки, перенесённая из таблицы 8n8_base.ods.

Каждый элемент FIELD_TABS соответствует одному листу (вкладке) исходной
таблицы. Ключи полей сохранены в том виде, в котором они заданы в ODS.
"""

from typing import Optional

SYSTEM_FIELD = "id_трн"

# Более читаемые подписи для полей, чьи ключи неочевидны.
LABEL_OVERRIDES = {
    "id_трн": "ID трн",
    "вин": "VIN",
    "стс_машина": "СТС (машина)",
    "стс_прицеп": "СТС (прицеп)",
    "контрагент_огрн_огрнип": "ОГРН / ОГРНИП",
    "контрагент_оператор_эдо": "Оператор ЭДО (роутинг)",
    "стоимость_сумма_без_ндс": "Сумма без НДС",
    "стоимость_сумма_с_ндс": "Сумма с НДС",
    "стоимость_сумма_ндс": "Сумма НДС",
    "стоимость_расчетный_счет": "Расчётный счёт",
    "паспорт_серия_номер": "Паспорт: серия и номер",
    "ву_серия_номер": "ВУ: серия и номер",
}


def normalize_person_name(value: str) -> str:
    """Привести ФИО к виду «Фамилия Имя Отчество» (первая буква заглавная)."""
    parts = value.split()
    return " ".join(
        "-".join(word[:1].upper() + word[1:].lower() for word in part.split("-") if word)
        for part in parts
    )


# Английские имена полей для JSON-документов и идентификаторов ИнфПол.
# Значения полей могут быть на русском, но имена полей — только латиница.
FIELD_KEY_EN: dict[str, str] = {
    "id_трн": "trn_id",
    # Перевозки
    "номер_трн": "trn_number",
    "дата_трн": "trn_date",
    "дата_создания": "created_date",
    "направление": "direction",
    "статус": "status",
    "тип_титула": "title_type",
    "последнее_действие": "last_action",
    # Контрагенты
    "контрагент_роль": "role",
    "контрагент_тип_лица": "person_type",
    "контрагент_название": "name",
    "контрагент_инн": "inn",
    "контрагент_кпп": "kpp",
    "контрагент_огрн_огрнип": "ogrn",
    "контрагент_фио": "full_name",
    "контрагент_адрес": "address",
    "контрагент_телефон": "phone",
    "контрагент_оператор_эдо": "edo_operator",
    # Водители
    "Водитель_фио": "driver_name",
    "Водитель_инн": "driver_inn",
    "Водитель_телефон": "driver_phone",
    "ву_серия_номер": "license_number",
    "дата_выдачи_ву": "license_issue_date",
    "паспорт_серия_номер": "passport_number",
    "признак": "attribute",
    # Требования к транспорту и транспорт
    "тип": "type",
    "тип_тс": "vehicle_type",
    "грузоподъемность": "capacity",
    "объем_кузова": "body_volume",
    "вин": "vin",
    "госномер": "plate_number",
    "марка": "brand",
    "стс_машина": "sts_vehicle",
    "стс_прицеп": "sts_trailer",
    "тип_владения": "ownership_type",
    # Груз
    "наименование": "name",
    "объем": "volume",
    "количество_мест": "places",
    "вид_тары": "package_type",
    "масса_брутто": "gross_weight",
    "масса_нетто": "net_weight",
    "габариты": "dimensions",
    "состояние_груза": "cargo_condition",
    "способ_упаковки": "packing_method",
    # Маршрут
    "точка_загрузки": "loading_point",
    "точка_выгрузки": "unloading_point",
    "дата_погрузки": "loading_date",
    "дата_выгрузки": "unloading_date",
    "широта_загрузки": "loading_latitude",
    "долгота_загрузки": "loading_longitude",
    "широта_выгрузки": "unloading_latitude",
    "долгота_выгрузки": "unloading_longitude",
    # Стоимость
    "стоимость_тип_операции": "operation_type",
    "стоимость_сумма_без_ндс": "amount_net",
    "стоимость_сумма_с_ндс": "amount_gross",
    "стоимость_сумма_ндс": "vat_amount",
    "стоимость_валюта": "currency",
    "стоимость_расчетный_счет": "bank_account",
    "стоимость_бик": "bank_bik",
    "стоимость_банк": "bank_name",
    "стоимость_статус_согласования": "approval_status",
    "стоимость_комментарий": "comment",
    # События
    "дата_время": "event_datetime",
    "тип_события": "event_type",
    "действие": "action",
    "исполнитель": "executor",
    "комментарий": "event_comment",
    "состояние": "state",
}


def field_key_en(key: str) -> str:
    """Английское имя поля для JSON и ИнфПол (только латиница)."""
    return FIELD_KEY_EN.get(str(key), str(key))


def has_cyrillic(value: object) -> bool:
    """Есть ли в строке кириллица (для проверки имён полей JSON)."""
    return any(
        "а" <= char.lower() <= "я" or char == "ё" for char in str(value)
    )


def assert_ascii_json_keys(value: object, path: str = "") -> None:
    """Проверить, что все ключи JSON-объекта — латиница (значения любые).

    Бросает ValueError с путём к полю, чтобы русское имя поля не попало
    в JSON-документ или вложение для Saby.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if has_cyrillic(key):
                where = f"{path}.{key}" if path else str(key)
                raise ValueError(f"Русское имя поля JSON: {where}")
            assert_ascii_json_keys(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            assert_ascii_json_keys(item, f"{path}[{index}]")


def make_label(key: str) -> str:
    """Сформировать подпись поля из его ключа."""
    if key in LABEL_OVERRIDES:
        return LABEL_OVERRIDES[key]
    return key.replace("_", " ").strip().capitalize()


def _fields(*keys: str) -> list[dict[str, str]]:
    """Создать список описаний полей из их ключей."""
    return [{"key": key, "label": make_label(key)} for key in keys]


FIELD_TABS: list[dict] = [
    {
        "key": "transportations",
        "label": "Перевозки",
        "identity_field": "номер_трн",
        "fields": _fields(
            "id_трн",
            "номер_трн",
            "дата_трн",
            "дата_создания",
            "направление",
            "статус",
            "тип_титула",
            "последнее_действие",
        ),
    },
    {
        "key": "counterparties",
        "label": "Контрагенты",
        "identity_field": "контрагент_инн",
        "fields": _fields(
            "id_трн",
            "контрагент_роль",
            "контрагент_тип_лица",
            "контрагент_название",
            "контрагент_инн",
            "контрагент_кпп",
            "контрагент_огрн_огрнип",
            "контрагент_фио",
            "контрагент_адрес",
            "контрагент_телефон",
            "контрагент_оператор_эдо",
        ),
    },
    {
        "key": "drivers",
        "label": "Водители",
        "identity_field": "Водитель_инн",
        "fields": _fields(
            "id_трн",
            "Водитель_фио",
            "Водитель_инн",
            "Водитель_телефон",
            "ву_серия_номер",
            "дата_выдачи_ву",
            "паспорт_серия_номер",
            "признак",
        ),
    },
    {
        # Требование к транспорту из заявки (например, из Saby):
        # только чтение, не фактическая машина. См. vehicle_requirements ниже.
        "key": "vehicle_requirements",
        "label": "Требования к транспорту",
        "identity_field": "тип_тс",
        "fields": _fields(
            "id_трн",
            "тип",
            "тип_тс",
            "грузоподъемность",
            "объем_кузова",
        ),
    },
    {
        # Фактически назначенный транспорт (Свой транспорт, СТС из OCR и т.п.).
        # Значения требований из заявки показываются подсказками у его полей,
        # отдельной вкладкой в интерфейсе требования не выводятся.
        "key": "vehicles",
        "label": "Транспорт",
        "identity_field": "вин",
        "fields": _fields(
            "id_трн",
            "тип",
            "вин",
            "госномер",
            "марка",
            "тип_тс",
            "грузоподъемность",
            "объем_кузова",
            "стс_машина",
            "стс_прицеп",
            "тип_владения",
        ),
    },
    {
        "key": "cargo",
        "label": "Груз",
        "identity_field": "наименование",
        "fields": _fields(
            "id_трн",
            "наименование",
            "объем",
            "количество_мест",
            "вид_тары",
            "масса_брутто",
            "масса_нетто",
            "габариты",
            "состояние_груза",
            "способ_упаковки",
        ),
    },
    {
        "key": "route",
        "label": "Маршрут",
        "identity_field": "точка_загрузки",
        "fields": _fields(
            "id_трн",
            "точка_загрузки",
            "точка_выгрузки",
            "дата_погрузки",
            "дата_выгрузки",
            "широта_загрузки",
            "долгота_загрузки",
            "широта_выгрузки",
            "долгота_выгрузки",
        ),
    },
    {
        "key": "cost",
        "label": "Стоимость",
        "identity_field": "стоимость_тип_операции",
        "fields": _fields(
            "id_трн",
            "стоимость_тип_операции",
            "стоимость_сумма_без_ндс",
            "стоимость_сумма_с_ндс",
            "стоимость_сумма_ндс",
            "стоимость_валюта",
            "стоимость_расчетный_счет",
            "стоимость_бик",
            "стоимость_банк",
            "стоимость_статус_согласования",
            "стоимость_комментарий",
        ),
    },
    {
        "key": "events",
        "label": "События",
        "identity_field": "дата_время",
        "fields": _fields(
            "id_трн",
            "дата_время",
            "тип_события",
            "действие",
            "исполнитель",
            "комментарий",
            "состояние",
        ),
    },
]

# Ключевые поля для чек-листа комплектности. Внутренний список — альтернативы:
# достаточно заполнить любое поле из группы (например, название или ФИО).
REQUIRED_FIELD_GROUPS: dict[str, list[list[str]]] = {
    "transportations": [["номер_трн"], ["дата_трн"], ["направление"]],
    "counterparties": [
        ["контрагент_роль"],
        ["контрагент_название", "контрагент_фио"],
        ["контрагент_инн"],
    ],
    "drivers": [
        ["Водитель_фио"],
        ["Водитель_инн"],
        ["ву_серия_номер"],
    ],
    "vehicles": [["вин"], ["госномер"], ["марка"]],
    "cargo": [
        ["наименование"],
        ["масса_брутто", "масса_нетто"],
        ["количество_мест"],
    ],
    "route": [
        ["точка_загрузки"],
        ["точка_выгрузки"],
        ["дата_погрузки"],
        ["дата_выгрузки"],
    ],
    "cost": [
        ["стоимость_тип_операции"],
        ["стоимость_сумма_без_ндс", "стоимость_сумма_с_ндс"],
        ["стоимость_валюта"],
    ],
    "events": [["дата_время"], ["тип_события"], ["действие"]],
}

# Псевдовкладка для документов, загруженных без привязки к разделу.
OTHER_TAB_KEY = "other"
OTHER_TAB_LABEL = "Другое"


def required_field_groups(tab_key: str) -> list[list[str]]:
    """Вернуть группы ключевых полей раздела."""
    return REQUIRED_FIELD_GROUPS.get(tab_key, [])


def tab_label(tab_key: str) -> str:
    """Подпись раздела по ключу, включая псевдовкладку «Другое»."""
    if tab_key == OTHER_TAB_KEY:
        return OTHER_TAB_LABEL
    tab = TAB_BY_KEY.get(tab_key)
    return tab["label"] if tab else tab_key


TAB_BY_KEY: dict[str, dict] = {tab["key"]: tab for tab in FIELD_TABS}
TAB_BY_LABEL: dict[str, dict] = {tab["label"].lower(): tab for tab in FIELD_TABS}
# Старое название раздела «Транспорт» продолжаем понимать как назначенный
# транспорт (OCR и старые документы могли ссылаться по прежней подписи).
TAB_BY_LABEL.setdefault("транспорт", TAB_BY_KEY["vehicles"])


def resolve_tab(value: str) -> Optional[dict]:
    """Найти вкладку по ключу или подписи (без учёта регистра)."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if cleaned in TAB_BY_KEY:
        return TAB_BY_KEY[cleaned]
    return TAB_BY_LABEL.get(cleaned.lower())


def resolve_field(tab: dict, value: str) -> Optional[str]:
    """Найти ключ поля внутри вкладки по ключу или подписи."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    allowed = {field["key"]: field["key"] for field in tab["fields"]}
    if cleaned in allowed:
        return allowed[cleaned]
    for field in tab["fields"]:
        if field["label"].lower() == cleaned.lower():
            return field["key"]
    return None


def extractable_fields(tab: dict) -> list[dict[str, str]]:
    """Поля, которые может заполнить распознавание (без системного ID)."""
    return [field for field in tab["fields"] if field["key"] != SYSTEM_FIELD]
