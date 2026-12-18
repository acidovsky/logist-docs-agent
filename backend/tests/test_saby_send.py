"""Реальная отправка в Saby: создание документа и отправка черновика ЭТрН.

Сеть Saby подменена фейком call_saby_method (как в живых пробах на
тестовой организации «Тахион»): ЗаписатьДокумент возвращает идентификатор,
ПодготовитьДействие — вложение, ВыполнитьДействие — пустой успех.
"""

import pytest

from app.services import saby_import


@pytest.fixture()
def fake_saby_send(monkeypatch):
    calls: list[str] = []
    params_seen: list[dict] = []

    def fake_call(token, method, params, use_mock=False):
        calls.append(method)
        params_seen.append(params)
        if "ЗаписатьДокумент" in method:
            return {
                "Идентификатор": "fake-real-1",
                "СсылкаДляНашаОрганизация": "https://online.sbis.ru/opendoc.html?guid=fake-real-1",
            }
        if "ПодготовитьДействие" in method:
            return {"Этап": [{"Вложение": [{"Идентификатор": "att-1"}]}]}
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


def test_send_ezz_creates_draft_in_saby(client, user_headers, fake_saby_send, ):
    calls, _params = fake_saby_send
    """ЭЗЗ: документ реально создаётся в Saby черновиком и в ответе — 400 с черновиком."""
    deal = _deal_with_counterparty(client, user_headers)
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
    assert sent.status_code == 400
    assert "черновиком" in sent.json()["detail"]
    assert calls == ["СБИС.ЗаписатьДокумент"]

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    doc = docs[0]
    assert doc["saby_doc_id"] == "fake-real-1"
    assert doc["status"] == "created"  # черновик ещё не подписан/не принят

    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    draft_issue = next(e for e in errors if e["field_key"] == "saby_send")
    # Черновик в Saby — предупреждение (нужно действие пользователя), не ошибка.
    assert draft_issue["kind"] == "warning"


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
        "СБИС.ЗаписатьДокумент",
        "СБИС.ПодготовитьДействие",
        "СБИС.ВыполнитьДействие",
    ]
    # Получатель черновика уходит ключом «СледующийЭтап» (без пробела) —
    # с пробелом Saby его игнорировал и отвечал «Не указан получатель черновика».
    execute_action = params_seen[-1]["Документ"]["Этап"]["Действие"]
    assert "СледующийЭтап" in execute_action
    assert "Следующий этап" not in execute_action
