"""Вариант сквозной симуляции: свой транспорт, без экспедитора.

Второй сценарий после смешанного с экспедитором: проверяем, что процесс
полностью проходится и в интерфейсе/API, и что состав документов другой
(ЭЗЗ/путевой/ЭТрН, без ПЭ/ЭР и договора).
"""

import pytest

from app.services import saby_import


@pytest.fixture()
def fake_saby(monkeypatch):
    counter = [0]

    def fake_call(token, method, params, use_mock=False):
        if "СгенерироватьВложение" in method:
            return {
                "Вложение": [
                    {"Файл": {"ДвоичныеДанные": "base64", "Имя": "etrn.xml"}}
                ]
            }
        if "ЗаписатьДокумент" in method:
            counter[0] += 1
            return {
                "Идентификатор": f"fake-variant-{counter[0]}",
                "СсылкаДляНашаОрганизация": "https://online.sbis.ru/opendoc.html?guid=fake",
            }
        if "ПодготовитьДействие" in method:
            return {"Этап": [{"Вложение": [{"Идентификатор": "att-1"}]}]}
        return {}

    monkeypatch.setattr(saby_import, "call_saby_method", fake_call)
    monkeypatch.setattr(saby_import, "get_saby_token", lambda use_mock=False: "tok")
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    monkeypatch.setattr(
        saby_import,
        "get_document_detail",
        lambda document_id, refresh=False, session=None: {
            "state": "Утверждён",
            "number": "",
            "date": "",
            "raw": {"Событие": []},
        },
    )


def _fields(client, headers, deal_id):
    data = client.get(f"/api/deals/{deal_id}/fields", headers=headers).json()
    return {tab["key"]: tab for tab in data["tabs"]}


def _fill(client, headers, deal_id, tab_key, values):
    row_id = _fields(client, headers, deal_id)[tab_key]["rows"][0]["id"]
    for key, value in values.items():
        response = client.patch(
            f"/api/deals/{deal_id}/fields/values",
            json={"tab": tab_key, "row_id": row_id, "field_key": key, "value": value},
            headers=headers,
        )
        assert response.status_code == 200, (tab_key, key, response.text)


def test_variant_own_transport_without_expeditor(
    client, user_headers, fake_saby
):
    created = client.post(
        "/api/deals",
        json={
            "title": "TEST variant own no expeditor",
            "carrier_type": "own",
            "has_expeditor": False,
        },
        headers=user_headers,
    )
    assert created.status_code == 201
    deal = created.json()
    deal_id = deal["id"]

    scenario = client.get(
        f"/api/deals/{deal_id}/scenario", headers=user_headers
    ).json()
    assert scenario["required_types"] == ["EZZ", "EPL", "ETRN"]

    _fill(client, user_headers, deal_id, "counterparties", {
        "контрагент_роль": "Заказчик",
        "контрагент_название": "ООО Клиент",
        "контрагент_инн": "7701234567",
    })
    _fill(client, user_headers, deal_id, "drivers", {
        "Водитель_фио": "Сидоров Сидор Сидорович",
        "Водитель_инн": "1234567890",
        "ву_серия_номер": "12 34 567890",
    })
    _fill(client, user_headers, deal_id, "cargo", {
        "наименование": "Трубы",
        "масса_брутто": "1000",
        "количество_мест": "10",
    })
    _fill(client, user_headers, deal_id, "route", {
        "точка_загрузки": "Москва",
        "точка_выгрузки": "Казань",
        "дата_погрузки": "10.12.2026",
        "дата_выгрузки": "12.12.2026",
    })
    _fill(client, user_headers, deal_id, "cost", {
        "стоимость_тип_операции": "Перевозка",
        "стоимость_сумма_с_ндс": "100000",
        "стоимость_валюта": "RUB",
        "стоимость_бик": "044525225",
        "стоимость_расчетный_счет": "40702810000000000001",
    })
    _fill(client, user_headers, deal_id, "transportations", {
        "номер_трн": "ТРН-1",
        "дата_трн": "01.12.2026",
        "направление": "Прямое",
    })
    _fill(client, user_headers, deal_id, "events", {
        "дата_время": "01.12.2026 10:00",
        "тип_события": "Погрузка",
        "действие": "Груз погружен",
    })

    fleet = client.get(
        f"/api/deals/vehicles/fleet?deal_id={deal_id}", headers=user_headers
    ).json()
    picked = client.post(
        f"/api/deals/{deal_id}/vehicles/from-fleet",
        json={"values": fleet[0]["values"]},
        headers=user_headers,
    )
    assert picked.status_code == 200

    for doc_type in ("EZZ", "EPL"):
        created_doc = client.post(
            f"/api/deals/{deal_id}/transport-documents",
            json={"doc_type": doc_type},
            headers=user_headers,
        )
        assert created_doc.status_code == 201

    generated = client.post(
        f"/api/deals/{deal_id}/transport-documents/generate-etrn",
        headers=user_headers,
    )
    assert generated.status_code == 200
    assert len([d for d in generated.json() if d["doc_type"] == "ETRN"]) == 1

    # Отправка: ЭТрН уходит черновиком контрагенту, остальные — черновики
    # в Saby до подписания там; после «подписания» (refresh) все приняты.
    docs = client.get(
        f"/api/deals/{deal_id}/transport-documents", headers=user_headers
    ).json()
    for doc in docs:
        attempt = client.post(
            f"/api/transport-documents/{doc['id']}/send-to-saby",
            headers=user_headers,
        )
        if doc["doc_type"] == "ETRN":
            assert attempt.status_code == 200, attempt.text
        else:
            assert attempt.status_code == 200, (doc["doc_type"], attempt.text)
            assert "черновиком" in attempt.json()["send_message"]
            refreshed = client.post(
                f"/api/transport-documents/{doc['id']}/refresh-saby",
                headers=user_headers,
            )
            assert refreshed.status_code == 200, refreshed.text
            assert refreshed.json()["status"] == "sent_to_saby"

    statuses = client.get("/api/statuses", headers=user_headers).json()
    by_code = {s["code"]: s["id"] for s in statuses if s.get("code")}
    for code in (
        "carrier_invited",
        "carrier_confirmed",
        "approved",
        "cargo_sent",
        "unloading",
        "etrn_sent",
        "complete",
    ):
        moved = client.patch(
            f"/api/deals/{deal_id}",
            json={"status_id": by_code[code]},
            headers=user_headers,
        )
        assert moved.status_code == 200, (code, moved.text)
        assert moved.json()["status_code"] == code
