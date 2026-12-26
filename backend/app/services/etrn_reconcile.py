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


def parse_etrn_xml(data: bytes) -> dict[str, str]:
    """Разобрать XML титула Т1 в плоский словарь полей для сверки."""
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return {}
    sod = _first(root, "СодИнфГО")
    if sod is None:
        return {}
    result: dict[str, str] = {}

    # --- Груз ---
    cargo_wrap = _first(sod, "СвГруз")
    cargo = _first(cargo_wrap, "ОпГруз") if cargo_wrap is not None else None
    if cargo is not None:
        for xml_attr, key in (
            ("НаимГруз", "cargo.наименование"),
            ("КолМестГр", "cargo.количество_мест"),
            ("Объем", "cargo.объем"),
            ("ВидТар", "cargo.вид_тары"),
            ("СостГруз", "cargo.состояние_груза"),
            ("СпУпак", "cargo.способ_упаковки"),
        ):
            value = _attr(cargo, xml_attr)
            if value:
                result[key] = value
        mass = _child(cargo, "ПлМасГруз")
        mass_value = _attr(mass, "МасБрутЗнач")
        if mass_value:
            result["cargo.масса_брутто"] = mass_value
        dims = _child(cargo, "Габар")
        if dims is not None:
            parts = [
                _attr(dims, name)
                for name in ("ДлЗнач", "ШирЗнач", "ВысЗнач")
                if _attr(dims, name)
            ]
            if parts:
                result["cargo.габариты"] = " × ".join(parts)

    # --- Водитель ---
    driver = _first(sod, "СвВодит")
    if driver is not None:
        inn = _attr(driver, "ИННФЛ")
        if inn:
            result["drivers.Водитель_инн"] = inn
        fio = _fio_text(_child(driver, "ФИО"))
        if fio:
            result["drivers.Водитель_фио"] = fio
        phone = _phone_text(driver)
        if phone:
            result["drivers.Водитель_телефон"] = phone
        series = _attr(driver, "СерВУ")
        number = _attr(driver, "НомВУ")
        vu = " ".join(part for part in (series, number) if part).strip()
        if vu:
            result["drivers.ву_серия_номер"] = vu
        issue_date = _attr(driver, "ДатаВыдВУ")
        if issue_date:
            result["drivers.дата_выдачи_ву"] = issue_date

    # --- Транспортное средство ---
    ts_wrap = _first(sod, "СвТС")
    ts = _child(ts_wrap, "ТС") if ts_wrap is not None else None
    if ts is not None:
        plate = _attr(ts, "РегНомер")
        if plate:
            result["vehicles.госномер"] = plate
        vin = _attr(ts, "НомерВИН")
        if vin:
            result["vehicles.вин"] = vin
        park = _child(ts, "ПарТС")
        if park is not None:
            for xml_attr, key in (
                ("Марка", "vehicles.марка"),
                ("Тип", "vehicles.тип_тс"),
                ("Грузопод", "vehicles.грузоподъемность"),
                ("Вместим", "vehicles.объем_кузова"),
            ):
                value = _attr(park, xml_attr)
                if value:
                    result[key] = value

    # --- Маршрут ---
    loading = _first(sod, "СвПогруз")
    if loading is not None:
        load_addr_el = _first(loading, "ФАдресПогр")
        load_addr = _first(load_addr_el, "АдресИнф") if load_addr_el is not None else None
        load_text = _attr(load_addr, "АдрТекст")
        if load_text:
            result["route.точка_загрузки"] = load_text
        load_dt = _attr(loading, "ФДатВрПриб") or _attr(loading, "ЗаявПогр")
        if load_dt:
            result["route.дата_погрузки"] = load_dt.split("T", 1)[0].strip()
        unload_dt = _attr(loading, "ФДатВрУбыт")
        if unload_dt:
            result["route.дата_выгрузки"] = unload_dt.split("T", 1)[0].strip()
    gp = _first(sod, "СвГП")
    if gp is not None:
        delivery_el = _first(gp, "АдресДостГр")
        delivery = _first(delivery_el, "АдресИнф") if delivery_el is not None else None
        unload_text = _attr(delivery, "АдрТекст")
        if unload_text:
            result["route.точка_выгрузки"] = unload_text

    # --- Контрагент (грузоотправитель в титуле Т1) ---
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
            if name:
                result["counterparties.контрагент_название"] = name
            if inn:
                result["counterparties.контрагент_инн"] = inn
        addr_wrap = _first(go_party, "Адрес")
        addr_inf = _first(addr_wrap, "АдрИнф") if addr_wrap is not None else None
        address = _attr(addr_inf, "АдрТекст")
        if address:
            result["counterparties.контрагент_адрес"] = address
        contact = _child(go_party, "Контакт")
        phone = _phone_text(contact)
        if phone and phone != "-":
            result["counterparties.контрагент_телефон"] = phone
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


def _local_rows(session: Session, deal_id: int) -> dict[str, dict[str, str]]:
    from . import transport

    rows: dict[str, dict[str, str]] = {}
    for tab in ("cargo", "drivers", "vehicles", "route", "counterparties"):
        tab_rows = transport._tab_rows(session, deal_id, tab)
        if tab == "counterparties" and tab_rows:
            chosen = tab_rows[0]
            for row in tab_rows:
                role = (row.get("контрагент_роль") or "").casefold()
                if any(
                    word in role for word in ("заказчик", "клиент", "грузоотправитель")
                ) and (row.get("контрагент_инн") or "").strip():
                    chosen = row
                    break
            rows[tab] = chosen
        else:
            rows[tab] = tab_rows[0] if tab_rows else {}
    return rows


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
            local = str((local_rows.get(tab) or {}).get(field_key) or "").strip()
            if not local:
                continue
            etrn = str(etrn_fields.get(etrn_key) or "").strip()
            local_norm = _normalize(local, kind)
            etrn_norm = _normalize(etrn, kind)
            if not local_norm:
                continue
            if not etrn_norm:
                status = "missing"
                message = (
                    f"Поле «{field_label}» заполнено в заказе, но в ЭТрН пусто — "
                    "сохраните черновик в Saby"
                )
            elif local_norm == etrn_norm:
                status = "match"
                message = f"Поле «{field_label}» совпадает с ЭТрН"
            else:
                status = "mismatch"
                message = (
                    f"Поле «{field_label}» не совпадает с ЭТрН: "
                    f"в заказе «{local}», в ЭТрН «{etrn}»"
                )
            entries.append(
                {
                    "tab": tab,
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
            f"{DISCREPANCY_PREFIX}{entry['tab']}:{entry['field_key']}": entry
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
