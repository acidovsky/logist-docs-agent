"""Реальная отправка в Saby: создание документа и отправка черновика ЭТрН.

Сеть Saby подменена фейком call_saby_method (как в живых пробах на
тестовой организации «Тахион»): ЗаписатьДокумент возвращает идентификатор,
ПодготовитьДействие — вложение, ВыполнитьДействие — пустой успех.
"""

import base64
import xml.etree.ElementTree as ET

import pytest

from app.services import saby_import


@pytest.fixture()
def fake_saby_send(monkeypatch):
    calls: list[str] = []
    params_seen: list[dict] = []

    def fake_call(token, method, params, use_mock=False):
        calls.append(method)
        params_seen.append(params)
        if "СгенерироватьВложение" in method:
            return {
                "Вложение": [
                    {
                        "Файл": {
                            "ДвоичныеДанные": "base64",
                            "Имя": "ON_TRNACLGROT_test.xml",
                        }
                    }
                ]
            }
        if "ЗаписатьДокумент" in method:
            return {
                "Идентификатор": "fake-real-1",
                "СсылкаДляНашаОрганизация": "https://online.sbis.ru/opendoc.html?guid=fake-real-1",
            }
        if "ПодготовитьДействие" in method:
            return {"Этап": [{"Вложение": [{"Идентификатор": "att-1"}]}]}
        if "СписокНашихОрганизаций" in method:
            return {
                "НашаОрганизация": [
                    {
                        "ДокументооборотПодключен": "Да",
                        "Тип": "ЮЛ",
                        "СвЮЛ": {
                            "ИНН": "3665833368",
                            "КПП": "366601001",
                            "Название": "Тахион, ООО",
                        },
                    }
                ]
            }
        return {}

    monkeypatch.setattr(saby_import, "call_saby_method", fake_call)
    monkeypatch.setattr(saby_import, "get_saby_token", lambda use_mock=False: "tok")
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    return calls, params_seen


def _deal_with_counterparty(client, headers) -> dict:
    created = client.post(
        "/api/deals", json={"title": "TEST send"}, headers=headers
    )
    assert created.status_code == 201
    deal = created.json()
    fields = client.get(f"/api/deals/{deal['id']}/fields", headers=headers).json()
    counterparties = next(
        tab for tab in fields["tabs"] if tab["key"] == "counterparties"
    )
    row_id = counterparties["rows"][0]["id"]
    for key, value in (
        ("контрагент_роль", "Заказчик"),
        ("контрагент_название", "ООО Клиент"),
        ("контрагент_инн", "7701234567"),
    ):
        patched = client.patch(
            f"/api/deals/{deal['id']}/fields/values",
            json={
                "tab": "counterparties",
                "row_id": row_id,
                "field_key": key,
                "value": value,
            },
            headers=headers,
        )
        assert patched.status_code == 200, patched.text
    return deal


def test_send_ezz_creates_draft_in_saby(client, user_headers, fake_saby_send):
    calls, params_seen = fake_saby_send
    """ЭЗЗ: документ реально создаётся в Saby черновиком — это успех, не ошибка."""
    deal = _deal_with_counterparty(client, user_headers)
    fields = client.get(
        f"/api/deals/{deal['id']}/fields", headers=user_headers
    ).json()
    row_ids = {
        tab["key"]: tab["rows"][0]["id"] for tab in fields["tabs"]
    }
    for tab, key, value in (
        ("cargo", "наименование", "Мебель"),
        ("cargo", "количество_мест", "8"),
        ("cargo", "масса_брутто", "1.5"),
        ("route", "точка_загрузки", "Москва"),
        ("route", "точка_выгрузки", "Казань"),
        ("route", "дата_погрузки", "10.12.2026"),
    ):
        patched = client.patch(
            f"/api/deals/{deal['id']}/fields/values",
            json={
                "tab": tab,
                "row_id": row_ids[tab],
                "field_key": key,
                "value": value,
            },
            headers=user_headers,
        )
        assert patched.status_code == 200, patched.text

    created_doc = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "EZZ"},
        headers=user_headers,
    )
    assert created_doc.status_code == 201

    sent = client.post(
        f"/api/transport-documents/{created_doc.json()['id']}/send-to-saby",
        headers=user_headers,
    )
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert "черновиком" in body["send_message"]
    assert body["saby_doc_id"] == "fake-real-1"
    assert body["status"] == "created"  # черновик ещё не подписан/не принят
    assert calls == ["СБИС.ЗаписатьДокумент"]
    document_params = params_seen[0]["Документ"]
    assert document_params["НашаОрганизация"]["СвЮЛ"]["ИНН"] == "3665833368"
    assert document_params["НашаОрганизация"]["СвЮЛ"]["КПП"] == "366601001"

    # В Saby уходит официальный XML ЗаказЗаявка (КНД 1110361, 5.01)
    # в формате Файл — не самодельный JSON.
    attachment = params_seen[0]["Документ"]["Вложение"][0]
    assert attachment["Тип"] == "ЗаказЗаявка"
    assert attachment["Подтип"] == "1110361"
    assert attachment["ВерсияФормата"] == "5.01"
    filename = attachment["Файл"]["Имя"]
    assert filename.startswith("ON_ZAKZVGO_") and filename.endswith(".xml")
    xml = base64.b64decode(attachment["Файл"]["ДвоичныеДанные"]).decode("cp1251")
    root = ET.fromstring(xml)
    assert root.tag == "Файл"
    document = root.find("Документ")
    assert document is not None and document.get("КНД") == "1110361"
    sod = document.find("СодИнфГО")
    assert sod is not None
    assert sod.get("КонПунктМрш") == "Казань"
    assert sod.find("ОпГруз").get("НаимГруз") == "Мебель"
    assert sod.find("ОпГруз/МасГруз").get("МасБрутЗнач") == "1.5"
    adr = sod.find("ПунктПод/АдрПунктПод/Адрес/АдрИнф")
    assert adr is not None and adr.get("АдрТекст") == "Москва"
    assert sod.find("СвГО/ИдСв/СвЮЛУч").get("НаимОрг") == "ООО Клиент"

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    doc = docs[0]
    assert doc["saby_doc_id"] == "fake-real-1"
    assert doc["status"] == "created"
    assert doc["payload"]["saby_last_send"]["ok"] is True

    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    # Создание черновика — нормальный результат, не замечание и не ошибка.
    assert not [e for e in errors if e["field_key"] == "saby_send"]


def test_qr_only_for_etrn(client, user_headers, db_session):
    """Saby отдаёт QR только для ЭТрН; у остальных документов QR нет."""
    from app.models import TransportDocument
    from app.services.saby_import import _find_qr_url

    deal = _deal_with_counterparty(client, user_headers)
    created = {}
    for doc_type in ("EZZ", "PE", "ETRN"):
        response = client.post(
            f"/api/deals/{deal['id']}/transport-documents",
            json={"doc_type": doc_type},
            headers=user_headers,
        )
        assert response.status_code == 201, response.text
        created[doc_type] = response.json()["id"]

    for doc_type in ("EZZ", "PE"):
        qr = client.get(
            f"/api/transport-documents/{created[doc_type]}/qr",
            headers=user_headers,
        )
        assert qr.status_code == 200, qr.text
        assert qr.json()["available"] is False
        assert qr.json()["qr_url"] == ""
        assert "только для ЭТрН" in qr.json()["message"]

    etrn = db_session.get(TransportDocument, created["ETRN"])
    etrn.saby_qr_url = "https://saby.example/qr.png"
    db_session.add(etrn)
    db_session.commit()
    qr = client.get(
        f"/api/transport-documents/{created['ETRN']}/qr",
        headers=user_headers,
    )
    assert qr.status_code == 200
    assert qr.json() == {
        "available": True,
        "qr_url": "https://saby.example/qr.png",
        "message": "",
    }

    # Обычная ссылка на вложение со случайными буквами «qr» — не QR.
    assert _find_qr_url({"Ссылка": "https://disk.sbis.ru/x?qr=1"}) == ""
    assert (
        _find_qr_url({"СсылкаНаQR": "https://saby.example/qr.png"})
        == "https://saby.example/qr.png"
    )


def test_correction_only_supported_for_etrn(client, user_headers):
    """Saby API не поддерживает корректировку ПЭ/ЭР/др. — только ЭТрН."""
    deal = _deal_with_counterparty(client, user_headers)
    created_ids = {}
    for doc_type in ("PE", "ER", "ETRN"):
        response = client.post(
            f"/api/deals/{deal['id']}/transport-documents",
            json={"doc_type": doc_type},
            headers=user_headers,
        )
        assert response.status_code == 201, response.text
        created_ids[doc_type] = response.json()["id"]

    for doc_type in ("PE", "ER"):
        attempt = client.post(
            f"/api/transport-documents/{created_ids[doc_type]}/correct",
            headers=user_headers,
        )
        assert attempt.status_code == 400, attempt.text
        assert "Saby API не предусматривает" in attempt.json()["detail"]
        if doc_type == "PE":
            assert "отзыв" in attempt.json()["detail"].lower()

    etrn = client.post(
        f"/api/transport-documents/{created_ids['ETRN']}/correct",
        headers=user_headers,
    )
    assert etrn.status_code == 201, etrn.text
    assert etrn.json()["status"] == "corrected"


def test_send_etrn_sends_draft_to_counterparty(
    client, user_headers, fake_saby_send
):
    calls, params_seen = fake_saby_send
    """ЭТрН: создание + отправка черновика контрагенту проходит успешно."""
    deal = _deal_with_counterparty(client, user_headers)
    fields = client.get(f"/api/deals/{deal['id']}/fields", headers=user_headers).json()
    cargo_row = next(t for t in fields["tabs"] if t["key"] == "cargo")["rows"][0]["id"]
    route_row = next(t for t in fields["tabs"] if t["key"] == "route")["rows"][0]["id"]
    for tab, row_id, key, value in (
        ("cargo", cargo_row, "наименование", "Трубы"),
        ("route", route_row, "точка_загрузки", "Москва"),
        ("route", route_row, "точка_выгрузки", "Казань"),
    ):
        patched = client.patch(
            f"/api/deals/{deal['id']}/fields/values",
            json={"tab": tab, "row_id": row_id, "field_key": key, "value": value},
            headers=user_headers,
        )
        assert patched.status_code == 200, patched.text

    created_doc = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    assert created_doc.status_code == 201

    sent = client.post(
        f"/api/transport-documents/{created_doc.json()['id']}/send-to-saby",
        headers=user_headers,
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent_to_saby"
    assert calls == [
        "СБИС.СгенерироватьВложение",
        "СБИС.ЗаписатьДокумент",
        "СБИС.ПодготовитьДействие",
        "СБИС.ВыполнитьДействие",
    ]
    # Получатель черновика уходит ключом «СледующийЭтап» (без пробела) —
    # с пробелом Saby его игнорировал и отвечал «Не указан получатель черновика».
    execute_action = params_seen[-1]["Документ"]["Этап"]["Действие"]
    assert "СледующийЭтап" in execute_action
    assert "Следующий этап" not in execute_action


def test_send_etrn_warnings_do_not_block_saby(client, user_headers, fake_saby_send):
    """Незаполненные поля ЭТрН — только предупреждения: запрос в Saby уходит."""
    calls, _params = fake_saby_send
    deal = _deal_with_counterparty(client, user_headers)
    # Убираем ИНН: проверка должна стать предупреждением, а не блокировкой.
    fields = client.get(f"/api/deals/{deal['id']}/fields", headers=user_headers).json()
    cp_row = next(t for t in fields["tabs"] if t["key"] == "counterparties")["rows"][0]["id"]
    cleared = client.patch(
        f"/api/deals/{deal['id']}/fields/values",
        json={
            "tab": "counterparties",
            "row_id": cp_row,
            "field_key": "контрагент_инн",
            "value": "",
        },
        headers=user_headers,
    )
    assert cleared.status_code == 200, cleared.text

    created_doc = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    assert created_doc.status_code == 201

    sent = client.post(
        f"/api/transport-documents/{created_doc.json()['id']}/send-to-saby",
        headers=user_headers,
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent_to_saby"
    assert calls == [
        "СБИС.СгенерироватьВложение",
        "СБИС.ЗаписатьДокумент",
        "СБИС.ПодготовитьДействие",
        "СБИС.ВыполнитьДействие",
    ]
    warning_keys = {w["field_key"] for w in sent.json()["send_warnings"]}
    assert {
        "наименование",
        "точка_загрузки",
        "точка_выгрузки",
        "контрагент_инн",
    } <= warning_keys

    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    precheck = [e for e in errors if e["field_key"] in warning_keys]
    assert precheck, errors
    assert all(e["kind"] == "warning" for e in precheck)


def test_send_etrn_saby_error_is_structured(
    client, user_headers, fake_saby_send, monkeypatch
):
    """Saby вернул ошибку при создании ЭТрН: отдельный статус «Ошибка Saby»."""
    deal = _deal_with_counterparty(client, user_headers)
    created_doc = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    assert created_doc.status_code == 201
    doc_id = created_doc.json()["id"]

    def failing_call(token, method, params, use_mock=False):
        if "СгенерироватьВложение" in method:
            return {
                "Вложение": [
                    {"Файл": {"ДвоичныеДанные": "base64", "Имя": "etrn.xml"}}
                ]
            }
        if "ЗаписатьДокумент" in method:
            raise RuntimeError(
                "Ошибка Saby при вызове метода СБИС.ЗаписатьДокумент: "
                "HTTP 500 Недоступен сервис"
            )
        return {}

    monkeypatch.setattr(saby_import, "call_saby_method", failing_call)

    sent = client.post(
        f"/api/transport-documents/{doc_id}/send-to-saby",
        headers=user_headers,
    )
    assert sent.status_code == 400, sent.text
    detail = sent.json()["detail"]
    assert isinstance(detail, dict), detail
    assert detail["status"] == "Ошибка Saby"
    assert "HTTP 500 Недоступен сервис" in detail["saby_message"]
    assert detail["document_id"] == doc_id
    assert detail["doc_type"] == "ETRN"
    assert detail["field_key"] == "saby_send"
    assert {"наименование", "точка_загрузки", "точка_выгрузки"} <= {
        w["field_key"] for w in detail["warnings"]
    }

    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    saby_issue = next(e for e in errors if e["field_key"] == "saby_send")
    assert saby_issue["kind"] == "error"
    assert "HTTP 500 Недоступен сервис" in saby_issue["message"]


def test_send_etrn_draft_send_saby_error_is_structured(
    client, user_headers, fake_saby_send, monkeypatch
):
    """Документ создан, но Saby упал на отправке черновика — «Ошибка Saby»."""
    deal = _deal_with_counterparty(client, user_headers)
    created_doc = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    assert created_doc.status_code == 201
    doc_id = created_doc.json()["id"]

    def failing_action(token, method, params, use_mock=False):
        if "СгенерироватьВложение" in method:
            return {
                "Вложение": [
                    {"Файл": {"ДвоичныеДанные": "base64", "Имя": "etrn.xml"}}
                ]
            }
        if "ЗаписатьДокумент" in method:
            return {
                "Идентификатор": "fake-real-1",
                "СсылкаДляНашаОрганизация": "https://online.sbis.ru/opendoc.html?guid=fake-real-1",
            }
        if "ПодготовитьДействие" in method:
            return {"Этап": [{"Вложение": [{"Идентификатор": "att-1"}]}]}
        if "ВыполнитьДействие" in method:
            raise RuntimeError(
                "Ошибка Saby при вызове метода СБИС.ВыполнитьДействие: "
                "Не указан получатель черновика"
            )
        return {}

    monkeypatch.setattr(saby_import, "call_saby_method", failing_action)

    sent = client.post(
        f"/api/transport-documents/{doc_id}/send-to-saby",
        headers=user_headers,
    )
    assert sent.status_code == 400, sent.text
    detail = sent.json()["detail"]
    assert isinstance(detail, dict), detail
    assert detail["status"] == "Ошибка Saby"
    assert "Не указан получатель черновика" in detail["saby_message"]
    assert detail["document_id"] == doc_id
    assert detail["field_label"] == "Отправка черновика ЭТрН"
    assert detail["warnings"]

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    assert docs[0]["saby_doc_id"] == "fake-real-1"
    assert docs[0]["status"] == "created"

    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    saby_issue = next(e for e in errors if e["field_key"] == "saby_send")
    assert saby_issue["kind"] == "error"
    assert "Не указан получатель черновика" in saby_issue["message"]
