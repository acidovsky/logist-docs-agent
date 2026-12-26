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
from typing import Any, Optional

from sqlmodel import Session

from ..models import Deal, TransportDocument, utcnow
from ..transport_documents import TRANSPORT_DOC_LABELS
from . import saby_import, transport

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
    """Имя файла и текст вложения-сводки заказа (cp1251 → base64)."""
    deal = session.get(Deal, document.deal_id)
    snapshot = transport.build_payload(session, document.deal_id)
    label = TRANSPORT_DOC_LABELS.get(document.doc_type, document.doc_type)
    number = document.number or str(document.id)
    lines = [
        f"{label} № {number}",
        f"Заказ: {deal.title if deal else ''} (№ {deal.number if deal else ''})",
        f"Перевозчик: {snapshot.get('carrier_name', '')} {snapshot.get('carrier_phone', '')}",
        f"ТС: {snapshot.get('vehicle', '')}",
        f"Загрузка: {snapshot.get('load_point', '')} ({snapshot.get('load_date', '')})",
        f"Выгрузка: {snapshot.get('unload_date', '')}",
        f"Груз: {(snapshot.get('cargo') or {}).get('наименование', '')}",
        f"Контрагенты: {', '.join(snapshot.get('counterparties') or [])}",
    ]
    text = "\n".join(line for line in lines if line.strip())
    encoded = base64.b64encode(text.encode("cp1251", errors="replace")).decode()
    return f"{document.doc_type}_{number}.txt", encoded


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


def _state_from_saby_result(result: dict[str, Any]) -> str:
    """Название состояния документа из ответа Saby, если оно там есть."""
    state = result.get("Состояние")
    if isinstance(state, dict):
        name = str(state.get("Название") or "").strip()
        if name:
            return name
    return ""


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

    filename, encoded = _summary_attachment(session, document)
    doc_params: dict[str, Any] = {
        "Тип": saby_type,
        "Регламент": {"Название": regulation_name},
        "Контрагент": party_of(recipient_row),
        "Вложение": [{"Имя": filename, "ДвоичныеДанные": encoded}],
    }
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
