"""Сверка полей заказа с фактическими данными ЭТрН из Saby.

Читаем формализованный XML титула Т1 (вложение документа Saby), разбираем
груз/водителя/ТС/маршрут/контрагента и сравниваем с заполненными полями
заказа. Расхождения сохраняются как SyncError (warning) с ключом
``etrn_discrepancy:<вкладка>:<поле>`` и показываются в «Вопросах» и в
ярлычке «Расхождения» у полей.
"""

from __future__ import annotations

import base64
import datetime as dt
import re
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Optional

from sqlmodel import Session, select

from ..models import SyncError, TransportDocument, utcnow

DISCREPANCY_PREFIX = "etrn_discrepancy:"

# Короткие коды вкладок для идентификаторов информационных полей XML ЭТрН
# (Идентиф ограничен 50 символами). Используются и при записи, и при сверке.
TAB_CODES: dict[str, str] = {
    "transportations": "trn",
    "counterparties": "cp",
    "drivers": "drv",
    "vehicle_requirements": "req",
    "vehicles": "veh",
    "cargo": "cgo",
    "route": "rte",
    "cost": "cst",
    "events": "evt",
}
CODE_TO_TAB = {code: tab for tab, code in TAB_CODES.items()}
# Идентификаторы ИнфПол — только латиница/цифры; старый русский префикс
# «ДЗ:» читаем для совместимости со старыми вложениями XML.
INF_POL_PREFIX = "DZ:"
LEGACY_INF_POL_PREFIX = "ДЗ:"


def inf_pol_key(tab: str, index: int, field_key: str) -> str:
    """Идентификатор информационного поля для записи вкладки/строки/поля."""
    from ..field_schema import field_key_en

    return (
        f"{INF_POL_PREFIX}{TAB_CODES.get(tab, tab)}:"
        f"{index}:{field_key_en(field_key)}"
    )


def inf_pol_entries(session: Any, deal_id: int) -> list[dict[str, Any]]:
    """Все заполненные поля всех строк заказа как ИнфПол XML титула Т1.

    Формат ЭТрН 5.01 позволяет неограниченно повторять только водителей
    (СвВодит) и описания груза (ОпГруз); ТС, маршрут, контрагенты и прочие
    разделы в титуле единственны. Дополнительные записи передаются в
    информационных полях, чтобы в Saby попадали все строки заказа, а сверка
    могла сверить каждую из них.
    """
    from . import transport

    entries: list[dict[str, Any]] = []
    for tab, _code in TAB_CODES.items():
        for index, row in enumerate(transport._tab_rows(session, deal_id, tab)):
            for field_key, value in sorted(row.items()):
                if field_key == "_row_id":
                    continue
                text = str(value or "").strip()
                if not text:
                    continue
                entries.append(
                    {
                        "ТекстИнф": [
                            {
                                "Идентиф": inf_pol_key(tab, index, field_key),
                                "Значение": text[:2000],
                            }
                        ]
                    }
                )
    return entries


def discrepancy_key(tab: str, field_key: str, row_index: int = 0) -> str:
    """Ключ предупреждения о расхождении (для первой строки — без индекса)."""
    if row_index > 0:
        return f"{DISCREPANCY_PREFIX}{tab}#{row_index}:{field_key}"
    return f"{DISCREPANCY_PREFIX}{tab}:{field_key}"

# (вкладка, ключ поля, подпись, ключ в разобранных данных ЭТрН, тип сравнения)
MAPPED_FIELDS: list[tuple[str, str, str, str, str]] = [
    ("cargo", "наименование", "Наименование груза", "cargo.наименование", "text"),
    ("cargo", "количество_мест", "Количество мест", "cargo.количество_мест", "number"),
    ("cargo", "объем", "Объём", "cargo.объем", "number"),
    ("cargo", "масса_брутто", "Масса брутто", "cargo.масса_брутто", "number"),
    ("cargo", "вид_тары", "Вид тары", "cargo.вид_тары", "text"),
    ("cargo", "состояние_груза", "Состояние груза", "cargo.состояние_груза", "text"),
    ("cargo", "способ_упаковки", "Способ упаковки", "cargo.способ_упаковки", "text"),
    ("cargo", "габариты", "Габариты", "cargo.габариты", "dims"),
    ("drivers", "Водитель_фио", "Водитель: ФИО", "drivers.Водитель_фио", "text"),
    ("drivers", "Водитель_инн", "Водитель: ИНН", "drivers.Водитель_инн", "digits"),
    ("drivers", "Водитель_телефон", "Водитель: телефон", "drivers.Водитель_телефон", "phone"),
    ("drivers", "ву_серия_номер", "ВУ: серия и номер", "drivers.ву_серия_номер", "vu"),
    ("drivers", "дата_выдачи_ву", "Дата выдачи ВУ", "drivers.дата_выдачи_ву", "date"),
    ("vehicles", "госномер", "Госномер", "vehicles.госномер", "plate"),
    ("vehicles", "вин", "VIN", "vehicles.вин", "text"),
    ("vehicles", "марка", "Марка", "vehicles.марка", "text"),
    ("vehicles", "тип_тс", "Тип тс", "vehicles.тип_тс", "text"),
    ("vehicles", "грузоподъемность", "Грузоподъёмность", "vehicles.грузоподъемность", "number"),
    ("vehicles", "объем_кузова", "Объём кузова", "vehicles.объем_кузова", "number"),
    ("route", "точка_загрузки", "Точка загрузки", "route.точка_загрузки", "text"),
    ("route", "точка_выгрузки", "Точка выгрузки", "route.точка_выгрузки", "text"),
    ("route", "дата_погрузки", "Дата погрузки", "route.дата_погрузки", "date"),
    ("route", "дата_выгрузки", "Дата выгрузки", "route.дата_выгрузки", "date"),
    ("counterparties", "контрагент_название", "Контрагент: название", "counterparties.контрагент_название", "text"),
    ("counterparties", "контрагент_инн", "Контрагент: ИНН", "counterparties.контрагент_инн", "digits"),
    ("counterparties", "контрагент_адрес", "Контрагент: адрес", "counterparties.контрагент_адрес", "text"),
    ("counterparties", "контрагент_телефон", "Контрагент: телефон", "counterparties.контрагент_телефон", "phone"),
]

# Дополняем явный список всеми остальными полями схемы: раз все записи
# уходят в ИнфПол, сверять можно каждое заполненное поле заказа, а не только
# поля титула Т1.
from ..field_schema import FIELD_TABS, SYSTEM_FIELD, field_key_en, make_label

_EXPLICIT_FIELDS = {
    (tab, field_key): (label, etrn_key, kind)
    for tab, field_key, label, etrn_key, kind in MAPPED_FIELDS
}


def _comparison_kind(field_key: str) -> str:
    if "дата" in field_key or "время" in field_key:
        return "date"
    if "инн" in field_key:
        return "digits"
    if "телефон" in field_key:
        return "phone"
    if field_key == "ву_серия_номер":
        return "vu"
    if field_key == "госномер":
        return "plate"
    if any(
        word in field_key
        for word in (
            "масса", "объем", "грузоподъемность", "количество", "сумма",
            "широта", "долгота",
        )
    ):
        return "number"
    return "text"


MAPPED_FIELDS = [
    (
        tab["key"],
        field["key"],
        *_EXPLICIT_FIELDS.get(
            (tab["key"], field["key"]),
            (
                make_label(field["key"]),
                f"{tab['key']}.{field['key']}",
                _comparison_kind(field["key"]),
            ),
        ),
    )
    for tab in FIELD_TABS
    for field in tab["fields"]
    if field["key"] != SYSTEM_FIELD
]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _first(root: ET.Element, name: str) -> Optional[ET.Element]:
    for element in root.iter():
        if _local(element.tag) == name:
            return element
    return None


def _child(root: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if root is None:
        return None
    for element in list(root):
        if _local(element.tag) == name:
            return element
    return None


def _attr(element: Optional[ET.Element], name: str) -> str:
    if element is None:
        return ""
    return str(element.attrib.get(name) or "").strip()


def _text_value(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    text = (element.text or "").strip()
    if text:
        return text
    return str(element.attrib.get("value") or "").strip()


def _fio_text(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    return " ".join(
        part
        for part in (
            _attr(element, "Фамилия"),
            _attr(element, "Имя"),
            _attr(element, "Отчество"),
        )
        if part
    ).strip()


def _phone_text(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    for child in element.iter():
        if _local(child.tag) == "Тлф":
            value = _text_value(child)
            if value:
                return value
    return ""


def _children(parent: Optional[ET.Element], name: str) -> list[ET.Element]:
    if parent is None:
        return []
    return [el for el in list(parent) if _local(el.tag) == name]


def _put(
    result: dict[str, str],
    tab: str,
    index: int,
    field_key: str,
    value: str,
) -> None:
    """Сохранить значение и в индексированном, и в плоском (первая строка) виде."""
    text = str(value or "").strip()
    if not text:
        return
    key = field_key_en(field_key)
    result[f"{TAB_CODES[tab]}:{index}:{key}"] = text
    if index == 0:
        flat = f"{tab}.{key}"
        if flat not in result:
            result[flat] = text


def _cargo_fields(cargo: ET.Element) -> dict[str, str]:
    fields: dict[str, str] = {}
    for xml_attr, key in (
        ("НаимГруз", "наименование"),
        ("КолМестГр", "количество_мест"),
        ("Объем", "объем"),
        ("ВидТар", "вид_тары"),
        ("СостГруз", "состояние_груза"),
        ("СпУпак", "способ_упаковки"),
    ):
        fields[key] = _attr(cargo, xml_attr)
    mass = _child(cargo, "ПлМасГруз")
    fields["масса_брутто"] = _attr(mass, "МасБрутЗнач")
    dims = _child(cargo, "Габар")
    if dims is not None:
        parts = [
            _attr(dims, name)
            for name in ("ДлЗнач", "ШирЗнач", "ВысЗнач")
            if _attr(dims, name)
        ]
        if parts:
            fields["габариты"] = " × ".join(parts)
    return fields


def _driver_fields(driver: ET.Element) -> dict[str, str]:
    series = _attr(driver, "СерВУ")
    number = _attr(driver, "НомВУ")
    phone = _phone_text(driver)
    return {
        "Водитель_инн": _attr(driver, "ИННФЛ"),
        "Водитель_фио": _fio_text(_child(driver, "ФИО")),
        "Водитель_телефон": "" if phone == "-" else phone,
        "ву_серия_номер": " ".join(part for part in (series, number) if part).strip(),
        "дата_выдачи_ву": _attr(driver, "ДатаВыдВУ"),
    }


def _vehicle_fields(ts: ET.Element) -> dict[str, str]:
    fields: dict[str, str] = {
        "госномер": _attr(ts, "РегНомер"),
        "вин": _attr(ts, "НомерВИН"),
    }
    park = _child(ts, "ПарТС")
    if park is not None:
        for xml_attr, key in (
            ("Марка", "марка"),
            ("Тип", "тип_тс"),
            ("Грузопод", "грузоподъемность"),
            ("Вместим", "объем_кузова"),
        ):
            fields[key] = _attr(park, xml_attr)
    return fields


def parse_etrn_xml(data: bytes) -> dict[str, str]:
    """Разобрать XML титула Т1 в словарь полей для сверки.

    Ключи ``<-tab>.<field>`` сохраняются для первой записи (совместимость),
    ключи ``<код_вкладки>:<индекс>:<поле>`` — для каждой записи, включая
    дополнительные водителей, грузы, ТС, маршруты и контрагентов.
    """
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return {}
    sod = _first(root, "СодИнфГО")
    if sod is None:
        return {}
    result: dict[str, str] = {}

    cargo_wrap = _first(sod, "СвГруз")
    for index, cargo in enumerate(_children(cargo_wrap, "ОпГруз")):
        for key, value in _cargo_fields(cargo).items():
            _put(result, "cargo", index, key, value)

    for index, driver in enumerate(_children(sod, "СвВодит")):
        for key, value in _driver_fields(driver).items():
            _put(result, "drivers", index, key, value)

    ts_wrap = _first(sod, "СвТС")
    vehicles = _children(ts_wrap, "ТС") + _children(ts_wrap, "Прицеп")
    for index, ts in enumerate(vehicles):
        for key, value in _vehicle_fields(ts).items():
            _put(result, "vehicles", index, key, value)

    loading = _first(sod, "СвПогруз")
    if loading is not None:
        load_addr_el = _first(loading, "ФАдресПогр")
        load_addr = _first(load_addr_el, "АдресИнф") if load_addr_el is not None else None
        load_dt = _attr(loading, "ФДатВрПриб") or _attr(loading, "ЗаявПогр")
        unload_dt = _attr(loading, "ФДатВрУбыт")
        _put(result, "route", 0, "точка_загрузки", _attr(load_addr, "АдрТекст"))
        _put(result, "route", 0, "дата_погрузки", load_dt.split("T", 1)[0].strip())
        _put(result, "route", 0, "дата_выгрузки", unload_dt.split("T", 1)[0].strip())
    gp = _first(sod, "СвГП")
    if gp is not None:
        delivery_el = _first(gp, "АдресДостГр")
        delivery = _first(delivery_el, "АдресИнф") if delivery_el is not None else None
        _put(result, "route", 0, "точка_выгрузки", _attr(delivery, "АдрТекст"))

    # Контрагент (грузоотправитель в титуле Т1).
    go = _first(sod, "СвГО")
    go_party = _first(go, "РекИдентГО") if go is not None else None
    if go_party is not None:
        id_sv = _first(go_party, "ИдСв")
        if id_sv is not None:
            ul = _first(id_sv, "СвЮЛУч")
            if ul is not None:
                name = _attr(ul, "НаимОрг")
                inn = _attr(ul, "ИННЮЛ")
            else:
                person = _first(id_sv, "СвФЛ") or _first(id_sv, "СвИП")
                if person is None:
                    person = id_sv
                name = _fio_text(_first(person, "ФИО"))
                inn = _attr(person, "ИННФЛ") or _attr(person, "ИННЮЛ")
            _put(result, "counterparties", 0, "контрагент_название", name)
            _put(result, "counterparties", 0, "контрагент_инн", inn)
        addr_wrap = _first(go_party, "Адрес")
        addr_inf = _first(addr_wrap, "АдрИнф") if addr_wrap is not None else None
        _put(result, "counterparties", 0, "контрагент_адрес", _attr(addr_inf, "АдрТекст"))
        phone = _phone_text(_child(go_party, "Контакт"))
        if phone != "-":
            _put(result, "counterparties", 0, "контрагент_телефон", phone)

    # Информационные поля несут все остальные записи и поля всех разделов.
    for element in root.iter():
        if _local(element.tag) != "ТекстИнф":
            continue
        ident = _attr(element, "Идентиф")
        prefix = ""
        for candidate in (INF_POL_PREFIX, LEGACY_INF_POL_PREFIX):
            if ident.startswith(candidate):
                prefix = candidate
                break
        if not prefix:
            continue
        parts = ident[len(prefix):].split(":", 2)
        if len(parts) != 3:
            continue
        code, index_text, field_key = parts
        tab = CODE_TO_TAB.get(code)
        if tab is None:
            continue
        try:
            index = int(index_text)
        except ValueError:
            continue
        _put(result, tab, index, field_key, _attr(element, "Значение"))
    return result


def etrn_fields_from_attachments(attachments: Any) -> dict[str, str]:
    """Разобрать XML из сгенерированного вложения ЭТрН (base64)."""
    if isinstance(attachments, dict):
        attachments = [attachments]
    if not isinstance(attachments, list):
        return {}
    for attachment in attachments:
        if not isinstance(attachment, dict):
            continue
        file_info = attachment.get("Файл") if isinstance(attachment.get("Файл"), dict) else attachment
        data = file_info.get("ДвоичныеДанные") if isinstance(file_info, dict) else ""
        if not isinstance(data, str) or not data:
            continue
        try:
            raw = base64.b64decode(data)
        except Exception:  # noqa: BLE001
            continue
        fields = parse_etrn_xml(raw)
        if fields:
            return fields
    return {}


def fetch_etrn_fields_from_detail(detail: dict[str, Any]) -> dict[str, str]:
    """Скачать активное XML-вложение ЭТрН из карточки Saby и разобрать поля."""
    raw = detail.get("raw") if isinstance(detail.get("raw"), dict) else detail
    attachments = raw.get("Вложение") if isinstance(raw, dict) else []
    if isinstance(attachments, dict):
        attachments = [attachments]
    if not isinstance(attachments, list):
        return {}
    active = [
        item
        for item in attachments
        if isinstance(item, dict)
        and item.get("Удален") != "Да"
        and isinstance(item.get("Файл"), dict)
        and item["Файл"].get("Ссылка")
    ]
    if not active:
        return {}
    attachment = next(
        (item for item in active if item.get("Тип") in ("ЭТрН", None)),
        active[0],
    )
    url = str(attachment["Файл"].get("Ссылка") or "")
    if not url:
        return {}
    try:
        from . import saby_import

        token = saby_import.get_saby_token(use_mock=False)
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0", "X-SBISAccessToken": token},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read()
    except Exception:  # noqa: BLE001 — сверка не должна ломать карточку
        return {}
    return parse_etrn_xml(data)


def _get_etrn_fields(session: Session, document: TransportDocument) -> dict[str, str]:
    payload = document.payload if isinstance(document.payload, dict) else {}
    saby_info = payload.get("saby") if isinstance(payload.get("saby"), dict) else {}
    cached = saby_info.get("etrn_fields")
    if isinstance(cached, dict) and cached:
        return {str(k): str(v) for k, v in cached.items()}
    if not document.saby_doc_id:
        return {}
    try:
        from . import saby_import

        if not saby_import.has_real_credentials():
            return {}
        detail = saby_import.get_document_detail(
            document.saby_doc_id, refresh=False, session=session
        )
        fields = fetch_etrn_fields_from_detail(detail)
    except Exception:  # noqa: BLE001
        return {}
    if fields:
        new_payload = dict(payload)
        new_saby = dict(saby_info)
        new_saby["etrn_fields"] = fields
        new_payload["saby"] = new_saby
        document.payload = new_payload
        session.add(document)
    return fields


def _parse_date(value: str) -> str:
    text = str(value or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return dt.datetime.strptime(text[:10], fmt).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return ""


def _norm_text(value: str) -> str:
    text = str(value or "").replace("ё", "е").replace("Ё", "Е")
    return re.sub(r"\s+", " ", text).strip().casefold()


def _normalize(value: str, kind: str) -> str:
    text = str(value or "").strip()
    if text == "-":
        return ""
    if kind in ("digits", "phone", "vu"):
        return "".join(ch for ch in text if ch.isdigit())
    if kind == "plate":
        return re.sub(r"\s+", "", text).upper()
    if kind == "date":
        return _parse_date(text) or _norm_text(text)
    if kind == "number":
        match = re.search(r"\d+(?:[.,]\d+)?", text.replace(" ", "").replace("\u00a0", ""))
        if match:
            try:
                num = float(match.group(0).replace(",", "."))
                return f"{num:.6f}".rstrip("0").rstrip(".")
            except ValueError:
                pass
        return _norm_text(text)
    if kind == "dims":
        numbers = re.findall(r"\d+(?:[.,]\d+)?", text)
        normalized = []
        for number in numbers:
            try:
                normalized.append(
                    f"{float(number.replace(',', '.')):.6f}".rstrip("0").rstrip(".")
                )
            except ValueError:
                normalized.append(number)
        return "x".join(normalized) if normalized else _norm_text(text)
    return _norm_text(text)


def _local_rows(session: Session, deal_id: int) -> dict[str, list[dict[str, str]]]:
    from . import transport

    return {
        tab: transport._tab_rows(session, deal_id, tab) for tab in TAB_CODES
    }


def _latest_etrn_document(
    session: Session, deal_id: int
) -> Optional[TransportDocument]:
    documents = list(
        session.exec(
            select(TransportDocument)
            .where(
                TransportDocument.deal_id == deal_id,
                TransportDocument.doc_type == "ETRN",
            )
            .order_by(TransportDocument.created_at, TransportDocument.id)
        ).all()
    )
    for document in reversed(documents):
        if document.saby_doc_id:
            return document
    return None


def reconcile_etrn_fields(
    session: Session, deal_id: int, *, persist: bool = True
) -> tuple[list[dict[str, str]], bool]:
    """Сверить заполненные поля заказа с данными ЭТрН из Saby.

    Возвращает (список проверок, были ли изменения в ошибках синхронизации).
    """
    document = _latest_etrn_document(session, deal_id)
    etrn_fields = _get_etrn_fields(session, document) if document is not None else {}
    local_rows = _local_rows(session, deal_id)

    entries: list[dict[str, str]] = []
    if document is not None and etrn_fields:
        for tab, field_key, field_label, etrn_key, kind in MAPPED_FIELDS:
            for index, row in enumerate(local_rows.get(tab) or []):
                local = str(row.get(field_key) or "").strip()
                if not local:
                    continue
                local_norm = _normalize(local, kind)
                if not local_norm:
                    continue
                key_en = field_key_en(field_key)
                indexed_key = f"{TAB_CODES[tab]}:{index}:{key_en}"
                legacy_indexed = f"{TAB_CODES[tab]}:{index}:{field_key}"
                etrn = str(
                    etrn_fields.get(indexed_key)
                    or etrn_fields.get(legacy_indexed)
                    or ""
                ).strip()
                if not etrn and index == 0:
                    # Старые снимки ЭТрН хранили плоские ключи с русскими
                    # именами полей (cargo.наименование и т.п.).
                    etrn = str(
                        etrn_fields.get(f"{tab}.{key_en}")
                        or etrn_fields.get(etrn_key)
                        or etrn_fields.get(f"{tab}.{field_key}")
                        or ""
                    ).strip()
                etrn_norm = _normalize(etrn, kind)
                if not etrn_norm:
                    status = "missing"
                    message = (
                        f"Запись {index + 1}: поле «{field_label}» заполнено в заказе, "
                        "но в ЭТрН пусто — сохраните черновик в Saby"
                        if index > 0
                        else f"Поле «{field_label}» заполнено в заказе, но в ЭТрН пусто — "
                        "сохраните черновик в Saby"
                    )
                elif local_norm == etrn_norm:
                    status = "match"
                    message = f"Поле «{field_label}» совпадает с ЭТрН"
                else:
                    status = "mismatch"
                    prefix = f"Запись {index + 1}: " if index > 0 else ""
                    message = (
                        f"{prefix}Поле «{field_label}» не совпадает с ЭТрН: "
                        f"в заказе «{local}», в ЭТрН «{etrn}»"
                    )
                entries.append(
                    {
                        "tab": tab,
                        "row_index": index,
                        "row_id": str(row.get("_row_id") or ""),
                        "field_key": field_key,
                        "field_label": field_label,
                        "status": status,
                        "local": local,
                        "etrn": etrn,
                        "message": message,
                    }
                )

    changed = False
    if persist:
        existing = list(
            session.exec(
                select(SyncError).where(
                    SyncError.deal_id == deal_id,
                    SyncError.resolved_at.is_(None),
                )
            ).all()
        )
        existing = [
            issue
            for issue in existing
            if issue.field_key.startswith(DISCREPANCY_PREFIX)
        ]
        desired = {
            discrepancy_key(entry["tab"], entry["field_key"], entry["row_index"]): entry
            for entry in entries
            if entry["status"] != "match"
        }
        kept: set[str] = set()
        for issue in existing:
            want = desired.get(issue.field_key)
            if (
                want is not None
                and issue.kind == "warning"
                and issue.message == want["message"]
                and issue.field_key not in kept
            ):
                kept.add(issue.field_key)
                continue
            issue.resolved_at = utcnow()
            session.add(issue)
            changed = True
        for key, entry in desired.items():
            if key in kept:
                continue
            session.add(
                SyncError(
                    deal_id=deal_id,
                    transport_document_id=document.id if document is not None else None,
                    doc_type="ETRN",
                    field_key=key,
                    kind="warning",
                    message=entry["message"],
                )
            )
            changed = True
        if changed:
            session.commit()
    return entries, changed
