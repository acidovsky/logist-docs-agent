"""Черновики Saby: состояние из Saby, несохранённые правки и автообновление."""

import pytest

from app.services import saby_import, transport


def _deal_with_counterparty(client, headers) -> dict:
    created = client.post("/api/deals", json={"title": "TEST draft sync"}, headers=headers)
    assert created.status_code == 201
    deal = created.json()
    fields = client.get(f"/api/deals/{deal['id']}/fields", headers=headers).json()
    cp_row = next(t for t in fields["tabs"] if t["key"] == "counterparties")["rows"][0]["id"]
    for key, value in (
        ("контрагент_роль", "Перевозчик"),
        ("контрагент_название", "ООО Перевозчик"),
        ("контрагент_инн", "7701234567"),
    ):
        patched = client.patch(
            f"/api/deals/{deal['id']}/fields/values",
            json={"tab": "counterparties", "row_id": cp_row, "field_key": key, "value": value},
            headers=headers,
        )
        assert patched.status_code == 200, patched.text
    return deal


def _patch_field(client, headers, deal_id: int, tab: str, key: str, value: str) -> None:
    fields = client.get(f"/api/deals/{deal_id}/fields", headers=headers).json()
    row_id = next(t for t in fields["tabs"] if t["key"] == tab)["rows"][0]["id"]
    patched = client.patch(
        f"/api/deals/{deal_id}/fields/values",
        json={"tab": tab, "row_id": row_id, "field_key": key, "value": value},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text


@pytest.fixture()
def fake_saby(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def fake_call(token, method, params, use_mock=False):
        calls.append((method, params))
        if "СгенерироватьВложение" in method:
            return {
                "Вложение": [
                    {"Файл": {"ДвоичныеДанные": "base64", "Имя": "etrn.xml"}}
                ]
            }
        if "ЗаписатьДокумент" in method:
            return {
                "Идентификатор": "saby-draft-1",
                "СсылкаДляНашаОрганизация": "https://online.sbis.ru/opendoc.html?guid=saby-draft-1",
            }
        if "ПодготовитьДействие" in method:
            return {"Этап": [{"Вложение": [{"Идентификатор": "att-1"}]}]}
        return {}

    monkeypatch.setattr(saby_import, "call_saby_method", fake_call)
    monkeypatch.setattr(saby_import, "get_saby_token", lambda use_mock=False: "tok")
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    return calls


def _send_etrn(client, headers, deal_id: int) -> dict:
    created_doc = client.post(
        f"/api/deals/{deal_id}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=headers,
    )
    assert created_doc.status_code == 201
    sent = client.post(
        f"/api/transport-documents/{created_doc.json()['id']}/send-to-saby",
        headers=headers,
    )
    assert sent.status_code == 200, sent.text
    return sent.json()


def test_sent_etrn_shows_saby_draft_state(client, user_headers, fake_saby):
    deal = _deal_with_counterparty(client, user_headers)
    sent = _send_etrn(client, user_headers, deal["id"])
    assert sent["saby_state"] == "Документ редактируется"
    assert sent["saby_unsynced"] is False

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    assert docs[0]["saby_state"] == "Документ редактируется"
    assert docs[0]["saby_unsynced"] is False


def test_field_change_marks_draft_unsynced(client, user_headers, fake_saby, db_session):
    deal = _deal_with_counterparty(client, user_headers)
    sent = _send_etrn(client, user_headers, deal["id"])
    assert sent["saby_unsynced"] is False

    _patch_field(client, user_headers, deal["id"], "cargo", "наименование", "Мебель")

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    assert docs[0]["saby_unsynced"] is True
    assert docs[0]["saby_state"] == "Документ редактируется"

    # Фоновая синхронизация (в тесте вызываем напрямую) обновляет тот же
    # черновик по существующему Идентификатору, без создания нового документа.
    saby_calls_before = len(fake_saby)
    processed = transport.sync_dirty_saby_drafts(db_session, deal["id"])
    assert processed == 1
    update_calls = [
        (method, params)
        for method, params in fake_saby[saby_calls_before:]
        if "ЗаписатьДокумент" in method
    ]
    assert len(update_calls) == 1
    assert update_calls[0][1]["Документ"]["Идентификатор"] == "saby-draft-1"
    # Повторной отправки черновика при автообновлении нет.
    assert not any(
        "ПодготовитьДействие" in method or "ВыполнитьДействие" in method
        for method, _params in fake_saby[saby_calls_before:]
    )

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    assert docs[0]["saby_unsynced"] is False
    assert docs[0]["saby_state"] == "Документ редактируется"
    assert docs[0]["payload"]["cargo"]["наименование"] == "Мебель"


def test_etrn_draft_gets_formalized_xml_with_cargo_and_driver(
    client, user_headers, fake_saby
):
    deal = _deal_with_counterparty(client, user_headers)
    _patch_field(client, user_headers, deal["id"], "cargo", "наименование", "Мебель")
    _patch_field(client, user_headers, deal["id"], "cargo", "масса_брутто", "1.5")
    _patch_field(client, user_headers, deal["id"], "cargo", "количество_мест", "8")
    _patch_field(
        client, user_headers, deal["id"], "drivers", "Водитель_фио",
        "Баранов Андрей Алексеевич",
    )
    _patch_field(
        client, user_headers, deal["id"], "drivers", "Водитель_инн", "130801871139"
    )
    _patch_field(client, user_headers, deal["id"], "vehicles", "госномер", "А123ВС77")
    _patch_field(client, user_headers, deal["id"], "route", "точка_загрузки", "Москва")
    _patch_field(client, user_headers, deal["id"], "route", "точка_выгрузки", "Казань")
    _patch_field(client, user_headers, deal["id"], "route", "дата_погрузки", "17.12.2026")

    created = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    doc_id = created.json()["id"]
    sent = client.post(
        f"/api/transport-documents/{doc_id}/send-to-saby", headers=user_headers
    )
    assert sent.status_code == 200, sent.text

    generate_call = next(
        params for method, params in fake_saby if "СгенерироватьВложение" in method
    )
    substitution = generate_call["Документ"]["Вложение"]["Подстановка"]
    inf_go = substitution["1110339"]["Файл"]["Документ"]["СодИнфГО"]
    assert inf_go["СвГруз"]["ОпГруз"][0]["НаимГруз"] == "Мебель"
    assert inf_go["СвГруз"]["ОпГруз"][0]["КолМестГр"] == "8"
    assert inf_go["СвВодит"]["ФИО"] == {
        "Фамилия": "Баранов",
        "Имя": "Андрей",
        "Отчество": "Алексеевич",
    }
    assert inf_go["СвВодит"]["ИННФЛ"] == "130801871139"
    assert inf_go["СвТС"]["ТС"]["РегНомер"] == "А123ВС77"
    assert inf_go["СвПогруз"]["ФАдресПогр"]["АдресИнф"]["АдрТекст"] == "Москва"
    assert inf_go["СвГП"]["АдресДостГр"]["АдресИнф"]["АдрТекст"] == "Казань"

    write_call = next(
        params for method, params in fake_saby if "ЗаписатьДокумент" in method
    )
    attachment = write_call["Документ"]["Вложение"][0]
    assert "Файл" in attachment and "ДвоичныеДанные" in attachment["Файл"]

    # Принудительная кнопка «Сохранить»: тот же черновик обновляется по ID.
    calls_before = len(fake_saby)
    saved = client.post(
        f"/api/transport-documents/{doc_id}/save-draft", headers=user_headers
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["saby_unsynced"] is False
    write_after = [
        params
        for method, params in fake_saby[calls_before:]
        if "ЗаписатьДокумент" in method
    ]
    assert len(write_after) == 1
    assert write_after[0]["Документ"]["Идентификатор"] == "saby-draft-1"


def test_failed_draft_sync_keeps_badge_and_records_error(
    client, user_headers, monkeypatch, db_session
):
    calls = {"fail": False}

    def fake_call(token, method, params, use_mock=False):
        if "СгенерироватьВложение" in method:
            return {
                "Вложение": [
                    {"Файл": {"ДвоичныеДанные": "base64", "Имя": "etrn.xml"}}
                ]
            }
        if "ЗаписатьДокумент" in method:
            if calls["fail"]:
                raise RuntimeError("Ошибка Saby: сервис недоступен")
            return {"Идентификатор": "saby-draft-1"}
        if "ПодготовитьДействие" in method:
            return {"Этап": [{"Вложение": [{"Идентификатор": "att-1"}]}]}
        return {}

    monkeypatch.setattr(saby_import, "call_saby_method", fake_call)
    monkeypatch.setattr(saby_import, "get_saby_token", lambda use_mock=False: "tok")
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)

    deal = _deal_with_counterparty(client, user_headers)
    _send_etrn(client, user_headers, deal["id"])
    _patch_field(client, user_headers, deal["id"], "cargo", "наименование", "Мебель")

    calls["fail"] = True
    assert transport.sync_dirty_saby_drafts(db_session, deal["id"]) == 1

    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    assert docs[0]["saby_unsynced"] is True

    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    sync_issue = next(e for e in errors if e["field_key"] == "saby_sync")
    assert sync_issue["kind"] == "error"
    assert "Не удалось обновить черновик в Saby" in sync_issue["message"]

    # Успешная повторная попытка снимает подсветку и закрывает ошибку.
    calls["fail"] = False
    assert transport.sync_dirty_saby_drafts(db_session, deal["id"]) == 1
    docs = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    assert docs[0]["saby_unsynced"] is False
    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    assert not [e for e in errors if e["field_key"] == "saby_sync"]
