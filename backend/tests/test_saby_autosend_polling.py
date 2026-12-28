"""Автоотправка ЭТрН при статусе «Груз отправлен» и опрос ожидающих документов."""

import pytest
from sqlmodel import Session

from app.models import TransportDocument
from app.services import saby_import
from conftest import engine


@pytest.fixture()
def fake_saby_calls(monkeypatch):
    calls: list[str] = []

    def fake_call(token, method, params, use_mock=False):
        calls.append(method)
        if "СгенерироватьВложение" in method:
            return {
                "Вложение": [
                    {"Файл": {"ДвоичныеДанные": "base64", "Имя": "etrn.xml"}}
                ]
            }
        if "ЗаписатьДокумент" in method:
            return {
                "Идентификатор": "fake-auto-1",
                "СсылкаДляНашаОрганизация": "https://online.sbis.ru/opendoc.html?guid=fake-auto-1",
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
    return calls


def _deal_with_etrn(client, headers) -> tuple[dict, dict]:
    created = client.post(
        "/api/deals", json={"title": "TEST autosend"}, headers=headers
    )
    assert created.status_code == 201
    deal = created.json()
    fields = client.get(f"/api/deals/{deal['id']}/fields", headers=headers).json()
    tabs = {tab["key"]: tab for tab in fields["tabs"]}

    def patch(tab_key, field_key, value):
        row_id = tabs[tab_key]["rows"][0]["id"]
        response = client.patch(
            f"/api/deals/{deal['id']}/fields/values",
            json={
                "tab": tab_key,
                "row_id": row_id,
                "field_key": field_key,
                "value": value,
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text

    patch("counterparties", "контрагент_название", "ООО Клиент")
    patch("counterparties", "контрагент_инн", "7701234567")
    patch("cargo", "наименование", "Трубы")
    patch("route", "точка_загрузки", "Москва")
    patch("route", "точка_выгрузки", "Казань")

    created_doc = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=headers,
    )
    assert created_doc.status_code == 201
    return deal, created_doc.json()


def test_cargo_sent_status_auto_sends_etrn(client, user_headers, fake_saby_calls):
    """Переход в «Груз отправлен» сам отправляет черновик ЭТрН в Saby."""
    deal, etrn = _deal_with_etrn(client, user_headers)
    statuses = client.get("/api/statuses", headers=user_headers).json()
    cargo_sent_id = next(s["id"] for s in statuses if s.get("code") == "cargo_sent")

    moved = client.patch(
        f"/api/deals/{deal['id']}",
        json={"status_id": cargo_sent_id},
        headers=user_headers,
    )
    assert moved.status_code == 200, moved.text
    assert fake_saby_calls == [
        "СБИС.СгенерироватьВложение",
        "СБИС.СписокНашихОрганизаций",
        "СБИС.ЗаписатьДокумент",
        "СБИС.ПодготовитьДействие",
        "СБИС.ВыполнитьДействие",
    ]

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    doc = next(d for d in docs if d["id"] == etrn["id"])
    assert doc["status"] == "sent_to_saby"
    assert doc["saby_doc_id"] == "fake-auto-1"


def test_polling_refreshes_pending_documents(client, user_headers, monkeypatch):
    """Опрос подхватывает подписанный в Saby документ без нажатия кнопки."""
    created = client.post(
        "/api/deals", json={"title": "TEST polling"}, headers=user_headers
    )
    assert created.status_code == 201
    deal = created.json()
    with Session(engine) as session:
        doc = TransportDocument(
            deal_id=deal["id"],
            doc_type="EZZ",
            status="created",
            number="ЭЗЗ-1",
            saby_doc_id="saby-poll-1",
            payload={},
        )
        session.add(doc)
        session.commit()

    monkeypatch.setattr(
        saby_import,
        "get_document_detail",
        lambda document_id, refresh=False, session=None: {
            "state": "Утверждён",
            "number": "ЭЗЗ-1",
            "date": "",
            "raw": {"Событие": []},
        },
    )

    with Session(engine) as session:
        scanned = saby_import.refresh_pending_documents(session)
    assert scanned >= 1

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    assert docs[0]["status"] == "sent_to_saby"
