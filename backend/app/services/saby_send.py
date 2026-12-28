"""Реальная отправка документов в Saby (этап 4).

Поток: создать документ в Saby через СБИС.ЗаписатьДокумент (черновик
с вложением-сводкой заказа), для ЭТрН попытаться отправить черновик
контрагенту (действие «Отправить черновик», подпись не требуется).
Подписанная отправка требует УКЭП (приватного ключа), которого у
приложения нет, — такие документы остаются черновиками в Saby до
подписания в интерфейсе Saby; после этого статус подтягивается
кнопкой «Обновить из Saby» (refresh_document_from_saby).

Отправка выполняется всегда при наличии ключей Saby.
"""

import base64
import datetime as dt
import json
import re
import uuid
import xml.etree.ElementTree as ET
from typing import Any, Optional

from sqlmodel import Session

from ..models import Deal, TransportDocument, utcnow
from ..transport_documents import TRANSPORT_DOC_LABELS
from . import etrn_reconcile, saby_import, transport

# Локальный тип -> (тип документа Saby, название регламента).
DOC_SPECS: dict[str, tuple[str, str]] = {
    "EZZ": ("TransportOrder", "Заказ на перевозку"),
    "ETRN": ("ConsignmentNote", "Транспортная накладная"),
    "EPL": ("Waybill", "Путевой лист"),
    "PE": ("ForwarderESD", "Поручение экспедитору"),
    "ER": ("ForwarderESD", "Экспедиторская расписка"),
    "DO": ("ДоговорДок", "Договор"),
}


class SabySendError(Exception):
    """Отправка в Saby не выполнена (нет ключей, нет ИНН, ошибка Saby и т.п.)."""


def _short_error(exc: Exception) -> str:
    """Короткая человеческая суть ошибки Saby без URL и JSON-техники.

    Полный текст остаётся в логах/исходной ошибке, а пользователю показываем
    только суть («не указан получатель», «HTTP 500» и т.п.), чтобы сообщение
    читалось в ошибках синхронизации и истории.
    """
    import json
    import re

    text = str(exc)
    # HTTP-ошибка Saby: в конце текста JSON с error.message — берём его.
    brace = text.find("{")
    if brace >= 0:
        try:
            data = json.loads(text[brace:])
            error = data.get("error") if isinstance(data, dict) else None
            if isinstance(error, dict) and error.get("message"):
                return str(error["message"])[:180]
            if isinstance(error, str) and error:
                return error[:180]
        except Exception:
            pass
    # "Ошибка Saby при вызове метода X: <message> (код N)" — суть после ": " перед кодом.
    match = re.search(
        r"при (?:вызове метода|авторизации)[^:]*:\s*(.+?)(?:\s*\(код\s*-?\d+\))?$",
        text,
    )
    core = match.group(1) if match else text
    core = re.sub(r"https?://\S+", "", core)
    core = re.sub(r"\{.*\}", "", core, flags=re.DOTALL)
    core = re.sub(r"\s+", " ", core).strip(" .")
    return (core or text)[:180]


def _call_saby(method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Вызвать метод Saby, обернув ошибки в SabySendError с текстом для UI."""
    try:
        token = saby_import.get_saby_token(use_mock=False)
        return saby_import.call_saby_method(
            token, method, params, use_mock=False
        )
    except Exception as exc:
        raise SabySendError(_short_error(exc)) from exc


def _party_object(inn: str, kpp: str, name: str) -> dict[str, Any]:
    """Объект контрагента для ЗаписатьДокумент (СвЮЛ для 10 цифр, СвФЛ для 12)."""
    digits = "".join(ch for ch in inn if ch.isdigit())
    if len(digits) == 12:
        parts = (name or "").split()
        return {
            "СвФЛ": {
                "ИНН": digits,
                "Фамилия": parts[0] if parts else name,
                "Имя": parts[1] if len(parts) > 1 else "",
            }
        }
    party: dict[str, Any] = {"ИНН": digits, "Название": name}
    if kpp:
        party["КПП"] = kpp
    return {"СвЮЛ": party}


def _counterparty(
    rows: list[dict[str, str]], role_words: tuple[str, ...]
) -> dict[str, str]:
    """Найти контрагента по роли (подстроки), иначе первую строку с ИНН."""

    def inn_of(row: dict[str, str]) -> str:
        return "".join(ch for ch in row.get("контрагент_инн", "") if ch.isdigit())

    for row in rows:
        role = (row.get("контрагент_роль") or "").casefold()
        if any(word in role for word in role_words) and inn_of(row):
            return row
    for row in rows:
        if inn_of(row):
            return row
    return rows[0] if rows else {}


def _summary_attachment(session: Session, document: TransportDocument) -> tuple[str, str]:
    """Имя файла и JSON-снимок заказа для вложения Saby (UTF-8 → base64).

    Имена полей — только английские (ключи JSON), значения могут быть на
    русском. В JSON попадают все заполненные поля всех разделов заказа.
    """
    number = document.number or str(document.id)
    payload = transport.build_document_payload(
        session, document.deal_id, document.doc_type
    )
    payload["document"] = {
        "id": document.id,
        "doc_type": document.doc_type,
        "number": document.number,
        "status": document.status,
    }
    from ..field_schema import assert_ascii_json_keys

    assert_ascii_json_keys(payload)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    encoded = base64.b64encode(text.encode("utf-8")).decode()
    return f"{document.doc_type}_{number}.json", encoded


def etrn_precheck_warnings(
    session: Session, document: TransportDocument
) -> list[dict[str, str]]:
    """Наши проверки реквизитов ЭТрН перед Saby: только предупреждения.

    Ничего не блокируют — возвращаются в ответе отправки, сохраняются
    как SyncError(kind="warning") и показываются отдельно от ошибок Saby.
    """
    snapshot = transport.build_payload(session, document.deal_id)
    stored = document.payload or {}
    route_rows = transport._tab_rows(session, document.deal_id, "route")
    route_addresses = [
        str(row.get("точка_выгрузки") or "").strip()
        for row in route_rows
        if str(row.get("точка_выгрузки") or "").strip()
    ]
    if document.route_point_id is not None:
        from ..models import RoutePoint

        point = session.get(RoutePoint, document.route_point_id)
        unload_point = (point.address or "").strip() if point else ""
    else:
        stored_point = str(stored.get("unload_point") or "").strip()
        if stored_point and stored_point in route_addresses:
            unload_point = stored_point
        elif len(route_addresses) <= 1:
            # Одно поле «Точка выгрузки» в маршруте: берём актуальное значение
            # (если поле очистили — пусто, а не старый снимок документа).
            unload_point = route_addresses[0] if route_addresses else ""
        else:
            unload_point = stored_point or route_addresses[0]
    checks = [
        (
            "наименование",
            "Наименование груза",
            (snapshot.get("cargo") or {}).get("наименование", ""),
            "Не заполнено наименование груза",
        ),
        (
            "точка_загрузки",
            "Точка загрузки",
            snapshot.get("load_point", ""),
            "Не заполнена точка загрузки",
        ),
        (
            "точка_выгрузки",
            "Точка выгрузки",
            unload_point,
            "Не заполнена точка выгрузки",
        ),
    ]
    warnings: list[dict[str, str]] = [
        {"field_key": key, "field_label": label, "message": message}
        for key, label, value, message in checks
        if not str(value).strip()
    ]

    rows = transport._tab_rows(session, document.deal_id, "counterparties")
    client_row = _counterparty(rows, ("заказчик", "клиент", "грузоотправитель"))
    carrier_row = _counterparty(rows, ("перевозчик",))
    recipient_row = carrier_row or client_row
    recipient_inn = "".join(
        ch for ch in recipient_row.get("контрагент_инн", "") if ch.isdigit()
    )
    if len(recipient_inn) not in (10, 12):
        warnings.append(
            {
                "field_key": "контрагент_инн",
                "field_label": "ИНН контрагента",
                "message": (
                    "Не указан ИНН контрагента для отправки в Saby: "
                    "заполните реквизиты контрагента в заказе"
                ),
            }
        )
    return warnings


def _split_fio(value: str) -> dict[str, str]:
    """ФИО одной строкой → Фамилия / Имя / Отчество."""
    parts = [part for part in str(value or "").split() if part]
    return {
        "Фамилия": parts[0] if parts else "",
        "Имя": parts[1] if len(parts) > 1 else "",
        "Отчество": " ".join(parts[2:]) if len(parts) > 2 else "",
    }


def _digits(value: object) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _party_inn_block(party: dict[str, str]) -> dict[str, str]:
    inn = _digits(party.get("контрагент_инн", ""))
    if not inn:
        return {}
    if len(inn) == 12:
        return {"ИННФЛ": inn}
    return {"ИННЮЛ": inn}


def _etrn_org(party: dict[str, str]) -> dict[str, Any]:
    """Реквизиты организации/лица для подстановки ЭТрН."""
    inn = _digits(party.get("контрагент_инн", ""))
    name = (party.get("контрагент_название") or party.get("контрагент_фио") or "").strip()
    kpp = (party.get("контрагент_кпп") or "").strip()
    if len(inn) == 12:
        fio = _split_fio(name)
        if (party.get("контрагент_тип_лица") or "").strip().casefold() == "ип":
            sv: dict[str, Any] = {"ИННФЛ": inn, "ФИО": fio}
            ogrn = (party.get("контрагент_огрн_огрнип") or "").strip()
            if ogrn:
                sv["ОГРНИП"] = ogrn
            id_sv: dict[str, Any] = {"СвИП": sv}
        else:
            id_sv = {"СвФЛ": {"ИННФЛ": inn, "ФИО": fio}}
    else:
        sv = {"НаимОрг": name}
        if inn:
            sv["ИННЮЛ"] = inn
        if kpp:
            sv["КПП"] = kpp
        id_sv = {"СвЮЛУч": sv}
    result: dict[str, Any] = {"ИдСв": id_sv}
    address = (party.get("контрагент_адрес") or "").strip() or "-"
    result["Адрес"] = {"АдрИнф": {"АдрТекст": address, "КодСтр": "643"}}
    phone = (party.get("контрагент_телефон") or "").strip() or "-"
    result["Контакт"] = {"Тлф": [{"value": phone}]}
    return result


def _parse_etrn_date(value: object) -> dt.date | None:
    text = str(value or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return dt.datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _etrn_date(value: object) -> str:
    parsed = _parse_etrn_date(value) or dt.date.today()
    return parsed.strftime("%d.%m.%Y")


def _etrn_datetime(value: object, time_part: str = "09:00:00") -> str:
    parsed = _parse_etrn_date(value) or dt.date.today()
    return f"{parsed.strftime('%d.%m.%Y')}T{time_part}+03:00"


def _parse_dimensions(value: str) -> dict[str, str] | None:
    numbers = re.findall(r"\d+(?:[.,]\d+)?", value or "")
    if len(numbers) < 3:
        return None
    length, width, height = (number.replace(",", ".") for number in numbers[:3])
    return {"ДлЗнач": length, "ШирЗнач": width, "ВысЗнач": height}


def _etrn_unload_point(session: Session, document: TransportDocument) -> str:
    """Актуальная точка выгрузки документа (RoutePoint или поле маршрута)."""
    if document.route_point_id is not None:
        from ..models import RoutePoint

        point = session.get(RoutePoint, document.route_point_id)
        if point is not None and (point.address or "").strip():
            return point.address.strip()
    route_rows = transport._tab_rows(session, document.deal_id, "route")
    addresses = [
        str(row.get("точка_выгрузки") or "").strip()
        for row in route_rows
        if str(row.get("точка_выгрузки") or "").strip()
    ]
    stored = str((document.payload or {}).get("unload_point") or "").strip()
    if stored:
        return stored
    return addresses[0] if addresses else ""


def _etrn_cargo_item(row: dict[str, str]) -> dict[str, Any]:
    item: dict[str, Any] = {
        "ВидТар": (row.get("вид_тары") or "").strip() or "00",
        "КолМестГр": (row.get("количество_мест") or "").strip() or "1",
        "НаимГруз": (row.get("наименование") or "").strip() or "Не указано",
        "Объем": (row.get("объем") or "").strip() or "0",
        "СостГруз": (row.get("состояние_груза") or "").strip() or "Новая",
        "СпУпак": (row.get("способ_упаковки") or "").strip() or "Отсутствует",
        "Марк": [{"value": "Отсутствует"}],
        "ПлМасГруз": {
            "МасБрутЗнач": (row.get("масса_брутто") or "").strip() or "0"
        },
    }
    dimensions = _parse_dimensions(row.get("габариты", ""))
    if dimensions:
        item["Габар"] = dimensions
    return item


def _etrn_cargos(session: Session, deal_id: int) -> list[dict[str, Any]]:
    """Все записи груза (ОпГруз допускает множественность в ЭТрН 5.01)."""
    rows = transport._tab_rows(session, deal_id, "cargo")
    if not rows:
        return [_etrn_cargo_item({})]
    return [_etrn_cargo_item(row) for row in rows]


def _etrn_total(cargos: list[dict[str, Any]], key: str, mass: bool = False) -> str:
    """Суммарное число мест или масса всех грузов для СвПогруз."""
    values = []
    for cargo in cargos:
        raw = (
            cargo["ПлМасГруз"]["МасБрутЗнач"] if mass else cargo["КолМестГр"]
        )
        try:
            values.append(float(str(raw).replace(",", ".")))
        except ValueError:
            continue
    if not values:
        return "0" if mass else "1"
    total = sum(values)
    if total == int(total):
        return str(int(total))
    return f"{total:.6f}".rstrip("0").rstrip(".")


def _split_vu(value: str) -> tuple[str, str]:
    """«52 21 386478» / «5221 386478» → (серия, номер) для ЭТрН."""
    groups = re.findall(r"\d+", value or "")
    if not groups:
        return "", ""
    if len(groups) >= 3:
        return " ".join(groups[:-1]), groups[-1]
    if len(groups) == 2:
        return groups[0], groups[1]
    digits = groups[0]
    if len(digits) > 6:
        return digits[:-6], digits[-6:]
    return "", digits


def _etrn_driver_item(row: dict[str, str]) -> dict[str, Any]:
    driver: dict[str, Any] = {
        "Тлф": [{"value": (row.get("Водитель_телефон") or "").strip() or "-"}],
        "ФИО": _split_fio(row.get("Водитель_фио", "")),
    }
    inn = _digits(row.get("Водитель_инн", ""))
    if inn:
        driver["ИННФЛ"] = inn
    vu_series, vu_number = _split_vu(row.get("ву_серия_номер", ""))
    vu_date = (row.get("дата_выдачи_ву") or "").strip()
    if vu_series and vu_number:
        driver["СерВУ"] = vu_series
        driver["НомВУ"] = vu_number
        if vu_date:
            driver["ДатаВыдВУ"] = _etrn_date(vu_date)
    return driver


def _etrn_drivers(session: Session, deal_id: int) -> list[dict[str, Any]]:
    """Все записи водителей (СвВодит допускает множественность в ЭТрН 5.01)."""
    return [
        _etrn_driver_item(row)
        for row in transport._tab_rows(session, deal_id, "drivers")
    ]


def _etrn_ts_params(row: dict[str, str]) -> dict[str, Any]:
    vehicle: dict[str, Any] = {}
    plate = (row.get("госномер") or "").strip()
    vin = (row.get("вин") or "").strip()
    if plate:
        vehicle["РегНомер"] = plate
    if vin:
        vehicle["НомерВИН"] = vin
    park: dict[str, str] = {}
    if (row.get("марка") or "").strip():
        park["Марка"] = row["марка"].strip()
    if (row.get("тип_тс") or "").strip():
        park["Тип"] = row["тип_тс"].strip()
    if (row.get("грузоподъемность") or "").strip():
        park["Грузопод"] = row["грузоподъемность"].strip()
    if (row.get("объем_кузова") or "").strip():
        park["Вместим"] = row["объем_кузова"].strip()
    if park:
        vehicle["ПарТС"] = park
    return vehicle


def _is_trailer(row: dict[str, str]) -> bool:
    text = " ".join(
        str(row.get(key) or "").casefold()
        for key in ("тип", "тип_тс", "марка")
    )
    return "прицеп" in text or "полуприцеп" in text


def _etrn_vehicle(session: Session, deal_id: int) -> dict[str, Any]:
    """СвТС: первое ТС, прицепы из дополнительных строк, остальное — в ИнфПол."""
    rows = transport._tab_rows(session, deal_id, "vehicles")
    row = rows[0] if rows else {}
    ownership = (row.get("тип_владения") or "").casefold()
    vehicle: dict[str, Any] = {
        "ТипВлад": "2" if any(word in ownership for word in ("аренд", "лизинг")) else "1"
    }
    vehicle.update(_etrn_ts_params(row))
    block: dict[str, Any] = {"ТС": vehicle}
    trailers = [_etrn_ts_params(item) for item in rows[1:] if _is_trailer(item)]
    if trailers:
        block["Прицеп"] = trailers
    return block


def _etrn_substitution(session: Session, document: TransportDocument) -> dict[str, Any]:
    """Подстановка для СБИС.СгенерироватьВложение (Т1, КНД 1110339)."""
    rows = transport._tab_rows(session, document.deal_id, "counterparties")
    client_row = _counterparty(rows, ("заказчик", "клиент", "грузоотправитель"))
    carrier_row = _counterparty(rows, ("перевозчик",))
    recipient_row = carrier_row or client_row

    cargos = _etrn_cargos(session, document.deal_id)
    cargo = cargos[0]
    route_rows = transport._tab_rows(session, document.deal_id, "route")
    route = route_rows[0] if route_rows else {}
    load_point = (route.get("точка_загрузки") or "").strip() or "-"
    unload_point = _etrn_unload_point(session, document) or "-"
    load_date = route.get("дата_погрузки", "")
    unload_date = route.get("дата_выгрузки", "") or load_date
    load_dt = _etrn_datetime(load_date, "09:00:00")
    unload_dt = _etrn_datetime(unload_date, "10:00:00")

    payload = document.payload if isinstance(document.payload, dict) else {}
    saby_info = payload.get("saby") if isinstance(payload.get("saby"), dict) else {}
    number = str(saby_info.get("number") or document.number or document.id)
    doc_date = _etrn_date(saby_info.get("date") or "")

    inn_block = _party_inn_block(client_row)
    client_phone = (client_row.get("контрагент_телефон") or "").strip() or "-"
    inf_go: dict[str, Any] = {
        "ДатаТрН": doc_date,
        "НомерТрН": number,
        "СвГО": {"ГОЭксп": "0", "РекИдентГО": _etrn_org(client_row)},
        "СвГП": {
            "РекИдентГП": _etrn_org(client_row),
            "АдресДостГр": {
                "АдресИнф": {"АдрТекст": unload_point, "КодСтр": "643"}
            },
        },
        "СвГруз": {"ОпГруз": cargos},
        "УказГО": {
            "ЗапрПерегруз": "1",
            "УкНормПрвз": "Отсутствуют",
            "СвПА": {
                "ЛицоПА": "Грузоотправитель",
                "СпосПерУкПА": "Электронное уведомление перевозчика о переадресовке",
                "КонтПА": {"Тлф": [{"value": client_phone}]},
            },
        },
        "СвПер": _etrn_org(recipient_row),
        "СвТС": _etrn_vehicle(session, document.deal_id),
        "СвПогруз": {
            "ЗаявПогр": load_dt,
            "КолМестПрием": _etrn_total(cargos, "КолМестГр"),
            "МасБрутОтгр": _etrn_total(cargos, "МасБрутЗнач", mass=True),
            "МетОпрМасс": "01",
            "НалКоорТочВрЗаяв": "1",
            "НалКоорТочВрФПогр": "1",
            "НалКоорТочВрФУбыт": "1",
            "ФДатВрПриб": load_dt,
            "ФДатВрУбыт": unload_dt,
            "ФАдресПогр": {
                "АдресИнф": {"АдрТекст": load_point, "КодСтр": "643"}
            },
        },
    }
    if inn_block:
        inf_go["СвПогруз"]["СвЛицПогрГр"] = {
            "СовпГОП": "1",
            "ИдентРекГО": inn_block,
        }
        inf_go["СвПогруз"]["ВладИнфр"] = {
            "СовпГОВ": "1",
            "ИдентРекГО": inn_block,
        }
    drivers = _etrn_drivers(session, document.deal_id)
    if drivers:
        inf_go["СвВодит"] = drivers
    # Формат ЭТрН 5.01 допускает повтор только для водителей и грузов;
    # все дополнительные записи и поля остальных разделов передаём в ИнфПол,
    # чтобы в Saby попадали все строки заказа и сверка видела каждую из них.
    inf_pol = etrn_reconcile.inf_pol_entries(session, document.deal_id)
    if inf_pol:
        inf_go["ИнфПол"] = inf_pol
    return {
        "1110339": {
            "Файл": {
                "Документ": {
                    "СодИнфГО": inf_go,
                }
            }
        }
    }


def _generate_etrn_attachment(
    session: Session, document: TransportDocument
) -> list[dict[str, Any]]:
    """Сгенерировать формализованный XML титула Т1 с данными полей заказа."""
    substitution = _etrn_substitution(session, document)
    result = _call_saby(
        "СБИС.СгенерироватьВложение",
        {
            "Документ": {
                "Вложение": {
                    "Тип": "ЭТрН",
                    "Подтип": "1110339",
                    "ВерсияФормата": "5.01",
                    "Подстановка": substitution,
                }
            }
        },
    )
    attachments = result.get("Вложение") or []
    if isinstance(attachments, dict):
        attachments = [attachments]
    if not attachments:
        raise SabySendError("Saby не вернул вложение ЭТрН")
    return list(attachments)


def _state_from_saby_result(result: dict[str, Any]) -> str:
    """Название состояния документа из ответа Saby, если оно там есть."""
    state = result.get("Состояние")
    if isinstance(state, dict):
        name = str(state.get("Название") or "").strip()
        if name:
            return name
    return ""


def _party_by_role(rows: list[dict[str, str]], words: tuple[str, ...]) -> dict[str, str]:
    for row in rows:
        role = (row.get("контрагент_роль") or "").casefold()
        if any(word in role for word in words):
            return row
    return {}


_our_org_cache: dict[str, dict[str, Any]] = {}


def _clean_our_org_object(org: dict[str, Any]) -> dict[str, Any]:
    """Оставить в объекте «НашаОрганизация» только реквизиты для API."""
    if not isinstance(org, dict):
        return {}
    legal = org.get("СвЮЛ")
    if isinstance(legal, dict) and legal:
        attrs = {
            key: str(legal.get(key) or "").strip()
            for key in (
                "ИНН",
                "КПП",
                "Название",
                "НазваниеПолное",
                "АдресЮридический",
                "КодСтраны",
            )
            if str(legal.get(key) or "").strip()
        }
        if attrs:
            return {"СвЮЛ": attrs, "Тип": str(org.get("Тип") or "ЮЛ")}
    person = org.get("СвФЛ")
    if isinstance(person, dict) and person:
        attrs = {
            key: str(person.get(key) or "").strip()
            for key in (
                "ИНН",
                "Фамилия",
                "Имя",
                "Отчество",
                "АдресЮридический",
                "КодСтраны",
            )
            if str(person.get(key) or "").strip()
        }
        if attrs:
            return {"СвФЛ": attrs, "Тип": str(org.get("Тип") or "ФЛ")}
    return {}


def _our_organization_object(
    session: Session, document: TransportDocument
) -> dict[str, Any]:
    """Объект «НашаОрганизация» для СБИС.ЗаписатьДокумент.

    Берём организацию из карточки документа Saby, а если документ ещё не
    создан — автоматически запрашиваем список наших организаций из Saby
    (подключённую к ЭДО, иначе первую).
    """
    if document.saby_doc_id:
        try:
            from . import saby_import

            detail = saby_import.get_document_detail(
                document.saby_doc_id, refresh=False, session=session
            )
            raw = detail.get("raw") if isinstance(detail, dict) else None
            card_org = raw.get("НашаОрганизация") if isinstance(raw, dict) else None
            cleaned = _clean_our_org_object(card_org or {})
            if cleaned:
                return cleaned
        except Exception:  # noqa: BLE001 — пробуем список организаций
            pass
    cached = _our_org_cache.get("default")
    if cached is not None:
        return dict(cached)
    try:
        result = _call_saby("СБИС.СписокНашихОрганизаций", {"Фильтр": {}})
        organizations = result.get("НашаОрганизация") or []
        if isinstance(organizations, dict):
            organizations = [organizations]
        organizations = [item for item in organizations if isinstance(item, dict)]
        if organizations:
            chosen = next(
                (
                    item
                    for item in organizations
                    if str(item.get("ДокументооборотПодключен") or "") == "Да"
                ),
                organizations[0],
            )
            cleaned = _clean_our_org_object(chosen)
            if cleaned:
                _our_org_cache["default"] = cleaned
                return dict(cleaned)
    except Exception:  # noqa: BLE001 — пусть Saby сам сообщит об ошибке
        pass
    return {}


def _our_organization_row(session: Session, document: TransportDocument) -> dict[str, str]:
    """Строка полей «Наша организация» из карточки/списка Saby."""
    org = _our_organization_object(session, document)
    info = org.get("СвЮЛ") if isinstance(org.get("СвЮЛ"), dict) else {}
    if not info:
        info = org.get("СвФЛ") if isinstance(org.get("СвФЛ"), dict) else {}
    if not info:
        return {}
    return {
        "контрагент_название": str(info.get("Название") or info.get("НазваниеПолное") or ""),
        "контрагент_фио": " ".join(
            part
            for part in (
                info.get("Фамилия"),
                info.get("Имя"),
                info.get("Отчество"),
            )
            if part
        ),
        "контрагент_инн": str(info.get("ИНН") or ""),
        "контрагент_кпп": str(info.get("КПП") or ""),
        "контрагент_огрн_огрнип": str(info.get("ОГРН") or info.get("ОГРНИП") or ""),
        "контрагент_адрес": str(info.get("АдресЮридический") or info.get("Адрес") or ""),
        "контрагент_телефон": str(org.get("Телефон") or ""),
        "контрагент_роль": "Экспедитор",
    }


def _append_party_xml(
    parent: ET.Element,
    tag: str,
    row: dict[str, str],
    *,
    contact_tag: str = "Конт",
    with_contact: bool = True,
) -> ET.Element:
    element = ET.SubElement(parent, tag)
    idsv = ET.SubElement(element, "ИдСв")
    inn = _digits(row.get("контрагент_инн", ""))
    name = (row.get("контрагент_название") or row.get("контрагент_фио") or "-").strip()
    kpp = (row.get("контрагент_кпп") or "").strip()
    ogrn = (row.get("контрагент_огрн_огрнип") or "").strip()
    if len(inn) == 12:
        person_tag = (
            "СвИП"
            if (row.get("контрагент_тип_лица") or "").strip().casefold() == "ип"
            else "СвФЛ"
        )
        person = ET.SubElement(idsv, person_tag, {"ИННФЛ": inn})
        fio = _split_fio(name)
        ET.SubElement(person, "ФИО", {key: value for key, value in fio.items() if value})
        if ogrn and person_tag == "СвИП":
            person.set("ОГРНИП", ogrn)
    else:
        ul = ET.SubElement(idsv, "СвЮЛУч", {"НаимОрг": name})
        if inn:
            ul.set("ИННЮЛ", inn)
        if kpp:
            ul.set("КПП", kpp)
        if ogrn:
            ul.set("ОГРН", ogrn)
    address = (row.get("контрагент_адрес") or "").strip() or "-"
    addr = ET.SubElement(element, "Адрес")
    ai = ET.SubElement(addr, "АдрИнф", {"АдрТекст": address, "КодСтр": "643"})
    if with_contact:
        contact = ET.SubElement(element, contact_tag)
        phone = ET.SubElement(contact, "Тлф")
        phone.text = (row.get("контрагент_телефон") or "").strip() or "-"
    return element


def _append_address_xml(
    parent: ET.Element, tag: str, address: str, *, country: bool = False
) -> ET.Element:
    addr = ET.SubElement(parent, tag)
    attrs = {"АдрТекст": (address or "").strip() or "-", "КодСтр": "643"}
    if country:
        attrs["НаимСтр"] = "Россия"
    ET.SubElement(addr, "АдрИнф", attrs)
    return addr


def _append_coords_xml(parent: ET.Element, route: dict[str, str], suffix: str) -> None:
    latitude = (route.get(f"широта_{suffix}") or "").strip()
    longitude = (route.get(f"долгота_{suffix}") or "").strip()
    if latitude and longitude:
        ET.SubElement(parent, "Коорд", {"Широта": latitude, "Долгота": longitude})


def _vehicle_kind_code(value: str) -> str:
    text = (value or "").casefold()
    if "желез" in text:
        return "4"
    if "воздух" in text:
        return "3"
    if "внутр" in text:
        return "2"
    if "мор" in text:
        return "5"
    return "1"


def _file_id(prefix: str) -> str:
    now = dt.datetime.now()
    return f"{prefix}___0_{now.strftime('%Y%m%d')}_{uuid.uuid4()}"


def _party_name(row: dict[str, str]) -> str:
    return (
        row.get("контрагент_название")
        or row.get("контрагент_фио")
        or "-"
    ).strip()


def _build_ezz_xml(
    session: Session, document: TransportDocument
) -> tuple[str, bytes]:
    """Официальный XML ЗаказЗаявка (КНД 1110361, 5.01) из полей заказа."""
    rows = transport._tab_rows(session, document.deal_id, "counterparties")
    client = _party_by_role(rows, ("заказчик", "клиент", "грузоотправитель"))
    carrier = _party_by_role(rows, ("экспедитор", "перевозчик"))
    if not client:
        client = next(
            (row for row in rows if _digits(row.get("контрагент_инн", ""))),
            rows[0] if rows else {},
        )
    if not carrier:
        carrier = _our_organization_row(session, document) or client
    route_rows = transport._tab_rows(session, document.deal_id, "route")
    route = route_rows[0] if route_rows else {}
    cargo_rows = transport._tab_rows(session, document.deal_id, "cargo")
    req_rows = transport._tab_rows(session, document.deal_id, "vehicle_requirements")
    requirement = req_rows[0] if req_rows else {}
    number = document.number or str(document.id)
    now = dt.datetime.now()
    today = now.strftime("%d.%m.%Y")
    prefix = _file_id("ON_ZAKZVGO")
    load_point = (route.get("точка_загрузки") or "").strip() or "-"
    unload_point = (route.get("точка_выгрузки") or "").strip() or "-"
    load_date = _etrn_date(route.get("дата_погрузки") or today)
    load_dt = _etrn_datetime(route.get("дата_погрузки") or today, "09:00:00")

    root = ET.Element(
        "Файл",
        {"ВерсПрог": "LogistDocsAgent", "ВерсФорм": "5.01", "ИдФайл": prefix},
    )
    dok = ET.SubElement(
        root,
        "Документ",
        {
            "ВрИнфГО": now.strftime("%H:%M:%S"),
            "ДатИнфГО": today,
            "КНД": "1110361",
            "НаимЭкСубСост": _party_name(client),
            "Функция": "Заказ",
        },
    )
    sod = ET.SubElement(
        dok,
        "СодИнфГО",
        {
            "ДатаЗак": load_date,
            "НомЗак": number,
            "КонПунктМрш": unload_point,
            "ПрвзПищПрод": "Отсутствуют",
            "СодОпер": (
                "Предоставление заказа и заявки на перевозку груза "
                "автомобильным транспортом"
            ),
            "УкНормПрвз": "Отсутствуют",
        },
    )
    _append_party_xml(sod, "СвГО", client, contact_tag="Конт")
    _append_party_xml(sod, "СвПрв", carrier, contact_tag="Конт")

    punkt = ET.SubElement(
        sod,
        "ПунктПод",
        {"ДатВрПод": load_dt, "НалКоорТочВрПод": "1"},
    )
    adr_pod = ET.SubElement(punkt, "АдрПунктПод")
    _append_coords_xml(adr_pod, route, "загрузки")
    _append_address_xml(adr_pod, "Адрес", load_point)
    adr_point = ET.SubElement(
        sod,
        "АдрПункт",
        {"Опер": "Погрузка", "ПорНомПункт": "1", "НалКоорТочВрОпер": "1"},
    )
    adr_point_wrap = ET.SubElement(adr_point, "АдресПункт")
    _append_coords_xml(adr_point_wrap, route, "загрузки")
    _append_address_xml(adr_point_wrap, "Адрес", load_point)
    ET.SubElement(
        adr_point,
        "ОргВладИнфр",
        {
            "ИННВладИнфр": _digits(client.get("контрагент_инн", "")),
            "НаимВладИнфр": _party_name(client),
        },
    )

    if not cargo_rows:
        cargo_rows = [{}]
    for cargo in cargo_rows:
        opis = ET.SubElement(
            sod,
            "ОпГруз",
            {
                "ВидТар": cargo.get("вид_тары") or "00",
                "ДелГр": "0",
                "КолГрМест": cargo.get("количество_мест") or "1",
                "МетОпрМасс": "01",
                "НаимГруз": cargo.get("наименование") or "Не указано",
                "Объем": cargo.get("объем") or "0",
                "РаспрГр": "1",
                "СостГруз": cargo.get("состояние_груза") or "Новая",
            },
        )
        ET.SubElement(
            opis,
            "МасГруз",
            {"МасБрутЗнач": cargo.get("масса_брутто") or "0"},
        )
        dims = _parse_dimensions(cargo.get("габариты", ""))
        if dims:
            ET.SubElement(opis, "РазмерГрМест", dims)

    if requirement:
        params: dict[str, str] = {
            "Тип": (requirement.get("тип") or "").strip() or "Грузовой",
            "ТипКуз": (requirement.get("тип_тс") or "").strip(),
            "ТипПогр": "задняя",
        }
        if (requirement.get("грузоподъемность") or "").strip():
            params["Грузопод"] = requirement["грузоподъемность"].strip()
        if (requirement.get("объем_кузова") or "").strip():
            params["Вместим"] = requirement["объем_кузова"].strip()
        ET.SubElement(sod, "ПарТСПрвз", params)

    podp = ET.SubElement(
        dok, "ПодпИнфГО", {"Должн": "ДИРЕКТОР", "СпосПодтПолном": "1"}
    )
    ET.SubElement(podp, "ФИО")
    xml_bytes = b'<?xml version="1.0" encoding="WINDOWS-1251" ?>' + ET.tostring(
        root, encoding="unicode"
    ).encode("cp1251")
    return prefix + ".xml", xml_bytes


def _build_pe_xml(
    session: Session, document: TransportDocument
) -> tuple[str, bytes]:
    """Официальный XML ПоручениеЭкспедитору (КНД 1110486, 5.01)."""
    rows = transport._tab_rows(session, document.deal_id, "counterparties")
    client = _party_by_role(rows, ("заказчик", "клиент", "грузоотправитель"))
    expeditor = _party_by_role(rows, ("экспедитор", "перевозчик"))
    our_org = _our_organization_row(session, document)
    payload = document.payload if isinstance(document.payload, dict) else {}
    saby_info = payload.get("saby") if isinstance(payload.get("saby"), dict) else {}
    direction = str(saby_info.get("direction") or "")
    if direction == "Исходящий":
        client = client or our_org or next(
            (row for row in rows if _digits(row.get("контрагент_инн", ""))), {}
        )
        expeditor = expeditor or next(
            (row for row in rows if _digits(row.get("контрагент_инн", ""))), {}
        )
    else:
        client = client or next(
            (row for row in rows if _digits(row.get("контрагент_инн", ""))), {}
        )
        expeditor = expeditor or our_org or client

    route_rows = transport._tab_rows(session, document.deal_id, "route")
    route = route_rows[0] if route_rows else {}
    cargo_rows = transport._tab_rows(session, document.deal_id, "cargo")
    req_rows = transport._tab_rows(session, document.deal_id, "vehicle_requirements")
    requirement = req_rows[0] if req_rows else {}
    number = document.number or str(document.id)
    now = dt.datetime.now()
    today = now.strftime("%d.%m.%Y")
    prefix = _file_id("ON_POREXPKLT")
    load_point = (route.get("точка_загрузки") or "").strip() or "-"
    unload_point = (route.get("точка_выгрузки") or "").strip() or "-"
    load_date = _etrn_date(route.get("дата_погрузки") or today)
    unload_date = _etrn_date(route.get("дата_выгрузки") or load_date)

    root = ET.Element(
        "Файл",
        {
            "ВерсПрог": "LogistDocsAgent",
            "ВерсФорм": "5.01",
            "ИдФайл": prefix,
        },
    )
    dok = ET.SubElement(
        root,
        "Документ",
        {
            "ВрИнфКлнт": now.strftime("%H:%M:%S"),
            "ДатИнфКлнт": today,
            "КНД": "1110486",
            "НаимДок": (
                "электронное поручение экспедитору, информация клиента"
            ),
        },
    )
    sod = ET.SubElement(
        dok,
        "СодИнфКлнт",
        {
            "ДатаДок": today,
            "ДокГруз": "0",
            "НомДок": number,
            "СодОпер": "представление электронного поручения экспедитору",
            "УИД_ПорЭксп": str(uuid.uuid4()),
        },
    )
    gruz = ET.SubElement(
        sod,
        "СвГруз",
        {
            "ВрДостГр": "10:00-10:30+03:00",
            "ВрОтгр": "09:00-09:30+03:00",
            "ДатДостГрПо": unload_date,
            "ДатДостГрС": unload_date,
            "ДатОтгрПо": load_date,
            "ДатОтгрС": load_date,
            "МаршСлГруз": f"{load_point} — {unload_point}",
            "ПрУведСторон": "0",
            "ПрзПрвз": "0",
        },
    )
    _append_party_xml(gruz, "СвГП", client, with_contact=False)
    _append_party_xml(gruz, "СвГО", client, with_contact=False)
    if requirement:
        ET.SubElement(
            gruz,
            "СвТС",
            {
                "ВидТС": _vehicle_kind_code(requirement.get("тип", "")),
                "ТипКузов": (requirement.get("тип_тс") or "").strip(),
            },
        )
    if not cargo_rows:
        cargo_rows = [{}]
    for cargo in cargo_rows:
        volume = (cargo.get("объем") or "").strip()
        opis = ET.SubElement(
            gruz,
            "ОпГруз",
            {
                "ЗапрПерегруз": "1",
                "КолМестГр": cargo.get("количество_мест") or "1",
                "НаимГруз": cargo.get("наименование") or "Не указано",
                "НалКодТовНом": "0",
                "НалУпак": "0",
                "Объем": volume or "0",
                "ПрзИзъятВещ": "0",
                "ПрзОпаснГруз": "0",
                "УказОбъем": "1" if volume else "0",
                "УчГосСист": "0",
            },
        )
        mark = ET.SubElement(opis, "Марк")
        mark.text = "Отсутствует"
        ET.SubElement(
            opis,
            "СвСтрПроисх",
            {"КодСтр": "643", "НаимСтран": "Россия"},
        )
        weight = ET.SubElement(opis, "ВесГруз")
        weight.set("ВесБрутто", (cargo.get("масса_брутто") or "").strip() or "0")
        if (cargo.get("масса_нетто") or "").strip():
            weight.set("ВесНетто", cargo["масса_нетто"].strip())
    adr_gruz = ET.SubElement(gruz, "АдрГруз")
    priem = ET.SubElement(adr_gruz, "АдрПриемГруз")
    _append_address_xml(priem, "Адрес", load_point, country=True)
    adr_nazn = ET.SubElement(gruz, "АдрПунктНазн")
    vydacha = ET.SubElement(adr_nazn, "АдрВыдГруз")
    _append_address_xml(vydacha, "Адрес", unload_point, country=True)

    _append_party_xml(sod, "СвКлнт", client, contact_tag="Контакт")
    _append_party_xml(sod, "СвЭксп", expeditor or client, contact_tag="Контакт")
    ET.SubElement(sod, "ДогТрЭксп")
    podp = ET.SubElement(
        dok, "ПодпИнфКлнт", {"Должн": "ДИРЕКТОР", "СпосПодтПолном": "1"}
    )
    ET.SubElement(podp, "ФИО")
    xml_bytes = (
        b'<?xml version="1.0" encoding="UTF-8" ?>'
        + ET.tostring(root, encoding="unicode").encode("utf-8")
    )
    return prefix + ".xml", xml_bytes


def _build_er_xml(
    session: Session, document: TransportDocument
) -> tuple[str, bytes]:
    """Официальный XML ЭкспедиторскаяРасписка (КНД 1110489, 5.01)."""
    rows = transport._tab_rows(session, document.deal_id, "counterparties")
    client = _party_by_role(rows, ("заказчик", "клиент", "грузоотправитель"))
    expeditor = _party_by_role(rows, ("экспедитор", "перевозчик"))
    our_org = _our_organization_row(session, document)
    if not client:
        client = next(
            (row for row in rows if _digits(row.get("контрагент_инн", ""))), {}
        )
    expeditor = expeditor or our_org or client
    route_rows = transport._tab_rows(session, document.deal_id, "route")
    route = route_rows[0] if route_rows else {}
    cargo_rows = transport._tab_rows(session, document.deal_id, "cargo")
    number = document.number or str(document.id)
    now = dt.datetime.now()
    today = now.strftime("%d.%m.%Y")
    prefix = _file_id("ON_EXPRASP")
    load_date = _etrn_date(route.get("дата_погрузки") or today)
    load_point = (route.get("точка_загрузки") or "").strip() or "-"
    if not cargo_rows:
        cargo_rows = [{}]

    def total(key: str) -> str:
        total_value = 0.0
        for cargo in cargo_rows:
            try:
                total_value += float(
                    str(cargo.get(key) or "0").replace(",", ".").replace(" ", "")
                )
            except ValueError:
                continue
        return f"{total_value:.3f}".rstrip("0").rstrip(".") or "0"

    places_total = total("количество_мест")
    net_total = total("масса_нетто") if any(
        str(c.get("масса_нетто") or "").strip() for c in cargo_rows
    ) else total("масса_брутто")
    gross_total = total("масса_брутто")

    root = ET.Element(
        "Файл",
        {"ИдФайл": prefix, "ВерсПрог": "LogistDocsAgent", "ВерсФорм": "5.01"},
    )
    dok = ET.SubElement(
        root,
        "Документ",
        {
            "КНД": "1110489",
            "НаимДок": "электронная экспедиторская расписка",
            "ДатИнфЭксп": today,
            "ВрИнфЭксп": now.strftime("%H:%M:%S"),
        },
    )
    sod = ET.SubElement(
        dok,
        "СодИнфЭксп",
        {
            "СодОпер": "груз принят во владение экспедитором",
            "НомДок": number,
            "ДатаДок": today,
            "УИД_ПорЭксп": str(uuid.uuid4()),
            "ФДатПол": load_date,
            "ВозмУкОбщСтГруз": "1",
            "ФВрПол": "09:00:00",
            "КолМестГрВсего": places_total,
        },
    )
    ET.SubElement(
        sod,
        "ВесГрВсего",
        {"ВесНетто": net_total, "ВесБрутто": gross_total},
    )
    gruz = ET.SubElement(
        sod,
        "СвГруз",
        {
            "ПрзПрвз": "0",
            "ВозмУкСтПарт": "1",
            "НомПартГруз": "1",
            "ИдентПартГруз": str(uuid.uuid4()),
            "КолМестПарт": places_total,
        },
    )
    ET.SubElement(
        gruz,
        "ВесГрузПарт",
        {"ВесНетто": net_total, "ВесБрутто": gross_total},
    )
    usl = ET.SubElement(
        gruz,
        "УслПрием",
        {
            "ФСостГруз": "Груз принят в исправном состоянии",
            "ФСостУп": "Упаковка не нарушена",
            "ФСостПломб": "Пломбы не нарушены",
        },
    )
    for obligation in (
        "Организовать перевозку груза до пункта назначения",
        "Обеспечить сохранность груза при перевозке",
    ):
        ET.SubElement(usl, "ОбязЭксп").text = obligation
    for cargo in cargo_rows:
        volume = (cargo.get("объем") or "").strip()
        opis = ET.SubElement(
            gruz,
            "ОпГруз",
            {
                "НаимГруз": cargo.get("наименование") or "Не указано",
                "КолМестГр": cargo.get("количество_мест") or "1",
                "СпДостГруз": "Автомобильным транспортом",
                "УказОбъем": "1" if volume else "0",
                "Отмет": "Отсутствует",
                "ПрзОпаснГруз": "0",
                "ПрзИзъятВещ": "0",
                "НалУпак": "0",
                "УчГосСист": "0",
                "ВозмУкСтГруз": "1",
                "НалКодТовНом": "0",
                "Объем": volume or "0",
            },
        )
        ET.SubElement(opis, "Марк").text = "Отсутствует"
        ET.SubElement(
            opis, "СвСтрПроисх", {"КодСтр": "643", "НаимСтран": "Россия"}
        )
        weight = ET.SubElement(opis, "ВесГруз")
        weight.set("ВесБрутто", (cargo.get("масса_брутто") or "").strip() or "0")
        if (cargo.get("масса_нетто") or "").strip():
            weight.set("ВесНетто", cargo["масса_нетто"].strip())
    adr_priem = ET.SubElement(sod, "АдрПриемГруз")
    _append_address_xml(adr_priem, "Адрес", load_point, country=True)
    _append_party_xml(sod, "СвКлнт", client, with_contact=False)
    _append_party_xml(sod, "СвЭксп", expeditor, with_contact=False)
    _append_party_xml(sod, "СвГО", client, with_contact=False)
    ET.SubElement(sod, "ДогТрЭксп")
    podp = ET.SubElement(
        dok,
        "ПодпИнфЭксп",
        {"СпосПодтПолном": "1", "Должн": "ГЕНЕРАЛЬНЫЙ ДИРЕКТОР"},
    )
    ET.SubElement(podp, "ФИО")
    xml_bytes = (
        b'<?xml version="1.0" encoding="UTF-8" ?>'
        + ET.tostring(root, encoding="unicode").encode("utf-8")
    )
    return prefix + ".xml", xml_bytes


def _document_write_request(
    session: Session, document: TransportDocument
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Параметры СБИС.ЗаписатьДокумент для документа заказа и получатель."""
    spec = DOC_SPECS.get(document.doc_type)
    if spec is None:
        raise SabySendError(f"Неподдерживаемый тип документа: {document.doc_type}")
    saby_type, regulation_name = spec

    rows = transport._tab_rows(session, document.deal_id, "counterparties")
    client_row = _counterparty(rows, ("заказчик", "клиент", "грузоотправитель"))
    carrier_row = _counterparty(rows, ("перевозчик",))
    if document.doc_type in ("EZZ", "ETRN", "EPL"):
        recipient_row = carrier_row or client_row
    else:
        recipient_row = client_row or carrier_row

    def party_of(row: dict[str, str]) -> dict[str, Any]:
        return _party_object(
            row.get("контрагент_инн", ""),
            row.get("контрагент_кпп", ""),
            row.get("контрагент_название") or row.get("контрагент_фио") or "",
        )

    recipient_inn = "".join(
        ch for ch in recipient_row.get("контрагент_инн", "") if ch.isdigit()
    )
    if len(recipient_inn) not in (10, 12) and document.doc_type != "ETRN":
        # Для ЭТрН это предупреждение (см. etrn_precheck_warnings), запрос в Saby
        # всё равно отправляем; остальные типы документов проверяем как раньше.
        raise SabySendError(
            "Не указан ИНН контрагента для отправки в Saby: "
            "заполните реквизиты контрагента в заказе"
        )

    if document.doc_type == "ETRN":
        # Формализованный титул Т1 (XML) с грузом, водителем, ТС и маршрутом.
        attachments = _generate_etrn_attachment(session, document)
    elif document.doc_type == "EZZ":
        # Официальный формат Saby/ФНС: ЗаказЗаявка, КНД 1110361, 5.01.
        filename, xml_bytes = _build_ezz_xml(session, document)
        attachments = [
            {
                "Тип": "ЗаказЗаявка",
                "Подтип": "1110361",
                "ВерсияФормата": "5.01",
                "Файл": {
                    "Имя": filename,
                    "ДвоичныеДанные": base64.b64encode(xml_bytes).decode(),
                },
            }
        ]
    elif document.doc_type == "PE":
        # Официальный формат Saby/ФНС: ПоручениеЭкспедитору, КНД 1110486.
        filename, xml_bytes = _build_pe_xml(session, document)
        attachments = [
            {
                "Тип": "ПоручениеЭкспедитору",
                "Подтип": "1110486",
                "ВерсияФормата": "5.01",
                "Файл": {
                    "Имя": filename,
                    "ДвоичныеДанные": base64.b64encode(xml_bytes).decode(),
                },
            }
        ]
    elif document.doc_type == "ER":
        # Официальный формат Saby/ФНС: ЭкспедиторскаяРасписка, КНД 1110489.
        filename, xml_bytes = _build_er_xml(session, document)
        attachments = [
            {
                "Тип": "ЭкспедиторскаяРасписка",
                "Подтип": "1110489",
                "ВерсияФормата": "5.01",
                "Файл": {
                    "Имя": filename,
                    "ДвоичныеДанные": base64.b64encode(xml_bytes).decode(),
                },
            }
        ]
    else:
        filename, encoded = _summary_attachment(session, document)
        # Saby принимает вложение только в формате {"Файл": {...}};
        # плоский объект {"Имя", "ДвоичныеДанные"} Saby молча игнорировал.
        attachments = [
            {"Файл": {"Имя": filename, "ДвоичныеДанные": encoded}}
        ]
    doc_params: dict[str, Any] = {
        "Тип": saby_type,
        "Регламент": {"Название": regulation_name},
        "Контрагент": party_of(recipient_row),
        "Вложение": attachments,
    }
    our_org = _our_organization_object(session, document)
    if our_org:
        doc_params["НашаОрганизация"] = our_org
    if document.doc_type == "ETRN":
        doc_params["Грузоотправитель"] = party_of(client_row)
        doc_params["ТранспортнаяКомпания"] = party_of(carrier_row or recipient_row)
        doc_params["Грузополучатель"] = party_of(client_row)
    return doc_params, party_of(recipient_row)


def update_document_in_saby(
    session: Session, document: TransportDocument
) -> dict[str, Any]:
    """Обновить существующий черновик Saby данными заказа.

    Вызывается автоматически после правок полей/документов заказа. Новый
    документ не создаётся и черновик повторно не отправляется: СБИС.ЗаписатьДокумент
    перезаписывает текущую редакцию по её Идентификатору.
    """
    if not saby_import.has_real_credentials():
        raise SabySendError("Нет ключей Saby: заполните .saby.local.json")
    if not document.saby_doc_id:
        raise SabySendError("У документа нет Saby ID — обновлять нечего")

    doc_params, _recipient_party = _document_write_request(session, document)
    doc_params["Идентификатор"] = document.saby_doc_id
    result = _call_saby("СБИС.ЗаписатьДокумент", {"Документ": doc_params})

    payload = dict(document.payload or {})
    saby_info = (
        dict(payload.get("saby") or {})
        if isinstance(payload.get("saby"), dict)
        else {}
    )
    state = (
        _state_from_saby_result(result)
        or str(saby_info.get("state") or "").strip()
        or "Документ редактируется"
    )
    link = str(
        result.get("СсылкаДляНашаОрганизация")
        or (
            payload.get("saby_draft", {}).get("link")
            if isinstance(payload.get("saby_draft"), dict)
            else ""
        )
        or ""
    )
    saby_info.update(
        {
            "id": document.saby_doc_id,
            "state": state,
            "link": link,
            "last_sync_at": utcnow().isoformat(),
        }
    )
    if result.get("Номер"):
        saby_info["number"] = str(result["Номер"])
    if result.get("Дата"):
        saby_info["date"] = str(result["Дата"])
    if document.doc_type == "ETRN":
        etrn_fields = etrn_reconcile.etrn_fields_from_attachments(
            doc_params.get("Вложение") or []
        )
        if etrn_fields:
            saby_info["etrn_fields"] = etrn_fields
    payload["saby"] = saby_info
    draft_info = (
        dict(payload.get("saby_draft") or {})
        if isinstance(payload.get("saby_draft"), dict)
        else {}
    )
    draft_info.update(
        {
            "id": document.saby_doc_id,
            "link": link,
            "sent_mode": draft_info.get("sent_mode") or "draft",
        }
    )
    payload["saby_draft"] = draft_info
    payload["saby_unsynced"] = False
    payload["saby_last_update"] = {
        "ok": True,
        "message": "Черновик обновлён в Saby.",
        "saby_id": document.saby_doc_id,
        "link": link,
        "at": utcnow().isoformat(),
    }
    document.payload = payload
    session.add(document)
    session.commit()
    session.refresh(document)
    return {
        "ok": True,
        "state": state,
        "link": link,
        "message": "Черновик обновлён в Saby.",
    }


def send_document_to_saby(session: Session, document: TransportDocument) -> dict[str, Any]:
    """Создать документ в Saby и (для ЭТрН) попытаться отправить черновик.

    Возвращает {"created_id", "state", "link", "sent", "message", "saby_error"}.
    sent=True только когда Saby подтвердил отправку черновика (ЭТрН). В остальных
    случаях документ создан в Saby черновиком: его подписывают/отправляют в Saby,
    а состояние подтягивается из Saby.
    """
    if not saby_import.has_real_credentials():
        raise SabySendError("Нет ключей Saby: заполните .saby.local.json")

    payload = dict(document.payload or {})
    created_id = document.saby_doc_id or ""
    link = ""
    if payload.get("saby_draft") and isinstance(payload["saby_draft"], dict):
        link = str(payload["saby_draft"].get("link") or "")
    state = ""
    if isinstance(payload.get("saby"), dict):
        state = str(payload["saby"].get("state") or "")

    doc_params, recipient_party = _document_write_request(session, document)

    if not created_id:
        result = _call_saby("СБИС.ЗаписатьДокумент", {"Документ": doc_params})
        created_id = str(
            result.get("Идентификатор")
            or (result.get("Документ") or {}).get("Идентификатор")
            or ""
        )
        if not created_id:
            raise SabySendError(
                f"Saby не вернул идентификатор документа: {list(result.keys())}"
            )
        link = str(result.get("СсылкаДляНашаОрганизация") or "")
        state = _state_from_saby_result(result) or "Документ редактируется"
        document.saby_doc_id = created_id
        payload["saby_draft"] = {
            "id": created_id,
            "link": link,
            "sent_mode": "draft",
        }
        saby_info = (
            dict(payload.get("saby") or {})
            if isinstance(payload.get("saby"), dict)
            else {}
        )
        saby_info.update(
            {
                "id": created_id,
                "state": state,
                "link": link,
                "last_sync_at": utcnow().isoformat(),
            }
        )
        if result.get("Номер"):
            saby_info["number"] = str(result["Номер"])
        if result.get("Дата"):
            saby_info["date"] = str(result["Дата"])
        if document.doc_type == "ETRN":
            etrn_fields = etrn_reconcile.etrn_fields_from_attachments(
                doc_params.get("Вложение") or []
            )
            if etrn_fields:
                saby_info["etrn_fields"] = etrn_fields
        payload["saby"] = saby_info
        payload["saby_unsynced"] = False
        document.payload = payload
        session.add(document)
        session.commit()

    message = (
        "Документ создан в Saby черновиком (ссылка — в карточке документа). "
        "Подпишите и отправьте его в Saby — принятый статус подтянется автоматически."
    )
    sent = False
    draft_send_failed = False
    saby_error = ""

    if document.doc_type == "ETRN":
        try:
            prepared = _call_saby(
                "СБИС.ПодготовитьДействие",
                {
                    "Документ": {
                        "Идентификатор": created_id,
                        "Этап": {
                            "Название": "Отправка",
                            "Действие": {"Название": "Отправить черновик"},
                        },
                    }
                },
            )
            attachment_id = ""
            stage_id = ""
            try:
                stage_first = prepared["Этап"][0]
                stage_id = str(stage_first.get("Идентификатор") or "")
                attachment_id = str(stage_first["Вложение"][0]["Идентификатор"] or "")
            except Exception:
                attachment_id = ""
                stage_id = ""
            # Проверено живым вызовом на тестовой организации Saby: ключ —
            # «СледующийЭтап» без пробела, иначе Saby игнорирует получателя
            # и возвращает ошибку «Не указан получатель черновика».
            action: dict[str, Any] = {
                "Название": "Отправить черновик",
                "СледующийЭтап": [
                    {"Исполнитель": {"Контрагент": recipient_party}}
                ],
            }
            if attachment_id:
                action["Вложение"] = {"Идентификатор": attachment_id}
            stage_obj: dict[str, Any] = {"Название": "Отправка", "Действие": action}
            if stage_id:
                stage_obj["Идентификатор"] = stage_id
            _call_saby(
                "СБИС.ВыполнитьДействие",
                {
                    "Документ": {
                        "Идентификатор": created_id,
                        "Этап": stage_obj,
                    }
                },
            )
            sent = True
            message = "Черновик ЭТрН отправлен контрагенту через Saby."
        except SabySendError as exc:
            # Документ создан, но отправка черновика упала (например, HTTP 500) —
            # это уже ошибка Saby, а не просто предупреждение о черновике.
            draft_send_failed = True
            saby_error = _short_error(exc) or "Saby вернул ошибку"
            message = (
                "Документ создан в Saby черновиком (ссылка — в карточке документа), "
                f"но Saby вернул ошибку при отправке черновика: {saby_error}. "
                "Подпишите его в Saby — принятый статус подтянется автоматически."
            )

    return {
        "created_id": created_id,
        "state": state,
        "link": link,
        "sent": sent,
        "draft_send_failed": draft_send_failed,
        "saby_error": saby_error,
        "message": message,
    }
