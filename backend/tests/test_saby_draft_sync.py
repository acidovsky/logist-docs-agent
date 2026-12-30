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
    _patch_field(
        client, user_headers, deal["id"], "drivers", "ву_серия_номер", "52 21 386478"
    )
    _patch_field(
        client, user_headers, deal["id"], "drivers", "дата_выдачи_ву", "04.12.2014"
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
    assert inf_go["СвВодит"][0]["ФИО"] == {
        "Фамилия": "Баранов",
        "Имя": "Андрей",
        "Отчество": "Алексеевич",
    }
    assert inf_go["СвВодит"][0]["ИННФЛ"] == "130801871139"
    assert inf_go["СвВодит"][0]["СерВУ"] == "52 21"
    assert inf_go["СвВодит"][0]["НомВУ"] == "386478"
    assert inf_go["СвВодит"][0]["ДатаВыдВУ"] == "04.12.2014"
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


def test_etrn_reconciliation_reports_and_clears_discrepancies(
    client, user_headers, db_session
):
    deal = _deal_with_counterparty(client, user_headers)
    _patch_field(client, user_headers, deal["id"], "cargo", "наименование", "Мебель")
    _patch_field(
        client, user_headers, deal["id"], "drivers", "Водитель_фио",
        "Баранов Андрей Алексеевич",
    )
    _patch_field(
        client, user_headers, deal["id"], "drivers", "Водитель_инн", "130801871139"
    )
    _patch_field(
        client, user_headers, deal["id"], "drivers", "ву_серия_номер", "52 21 386478"
    )
    _patch_field(
        client, user_headers, deal["id"], "drivers", "дата_выдачи_ву", "04.12.2014"
    )
    created = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    doc_id = created.json()["id"]

    from app.models import TransportDocument

    doc = db_session.get(TransportDocument, doc_id)
    doc.saby_doc_id = "saby-recon-1"
    payload = dict(doc.payload or {})
    payload["saby"] = {
        "id": "saby-recon-1",
        "state": "Документ редактируется",
        "etrn_fields": {
            "cargo.наименование": "Мебель",
            "drivers.Водитель_фио": "Баранов Андрей Алексеевич",
            "drivers.Водитель_инн": "130801871139",
            "drivers.ву_серия_номер": "",
            "counterparties.контрагент_роль": "Перевозчик",
            "counterparties.контрагент_название": "ООО Перевозчик",
            "counterparties.контрагент_инн": "7701234567",
        },
    }
    doc.payload = payload
    db_session.add(doc)
    db_session.commit()

    result = client.get(
        f"/api/deals/{deal['id']}/etrn-reconciliation", headers=user_headers
    )
    assert result.status_code == 200, result.text
    by_key = {
        (item["tab"], item["field_key"]): item for item in result.json()["fields"]
    }
    assert by_key[("cargo", "наименование")]["status"] == "match"
    assert by_key[("drivers", "Водитель_фио")]["status"] == "match"
    assert by_key[("drivers", "Водитель_инн")]["status"] == "match"
    assert by_key[("drivers", "ву_серия_номер")]["status"] == "missing"
    assert by_key[("drivers", "дата_выдачи_ву")]["status"] == "missing"

    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    discrepancy_keys = {
        e["field_key"]
        for e in errors
        if e["field_key"].startswith("etrn_discrepancy:")
    }
    assert "etrn_discrepancy:drivers:ву_серия_номер" in discrepancy_keys
    assert "etrn_discrepancy:cargo:наименование" not in discrepancy_keys

    db_session.refresh(doc)
    payload = dict(doc.payload or {})
    payload["saby"] = {
        **payload["saby"],
        "etrn_fields": {
            "cargo.наименование": "Мебель",
            "drivers.Водитель_фио": "Баранов Андрей Алексеевич",
            "drivers.Водитель_инн": "130801871139",
            "drivers.ву_серия_номер": "52 21 386478",
            "drivers.дата_выдачи_ву": "04.12.2014",
            "counterparties.контрагент_роль": "Перевозчик",
            "counterparties.контрагент_название": "ООО Перевозчик",
            "counterparties.контрагент_инн": "7701234567",
        },
    }
    doc.payload = payload
    db_session.add(doc)
    db_session.commit()

    result = client.get(
        f"/api/deals/{deal['id']}/etrn-reconciliation", headers=user_headers
    )
    by_key = {
        (item["tab"], item["field_key"]): item
        for item in result.json()["fields"]
    }
    assert by_key[("drivers", "ву_серия_номер")]["status"] == "match"
    assert by_key[("drivers", "дата_выдачи_ву")]["status"] == "match"
    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    remaining = [
        (e["id"], e["field_key"], e["message"])
        for e in errors
        if e["field_key"].startswith("etrn_discrepancy:")
    ]
    assert not remaining, remaining


def test_parse_etrn_xml_reads_cargo_driver_and_vehicle():
    from app.services.etrn_reconcile import parse_etrn_xml

    xml = """<?xml version="1.0" encoding="WINDOWS-1251"?>
<Файл><Документ><СодИнфГО>
  <СвГруз><ОпГруз НаимГруз="Мебель" КолМестГр="8" Объем="12">
    <ПлМасГруз МасБрутЗнач="1.5"/><Габар ДлЗнач="2" ШирЗнач="1.5" ВысЗнач="1"/>
  </ОпГруз></СвГруз>
  <СвВодит ИННФЛ="130801871139" СерВУ="52 21" НомВУ="386478" ДатаВыдВУ="04.12.2014">
    <Тлф>+7 (900) 000-00-00</Тлф>
    <ФИО Фамилия="Баранов" Имя="Андрей" Отчество="Алексеевич"/>
  </СвВодит>
  <СвТС><ТС РегНомер="А123ВС77" НомерВИН="X123"><ПарТС Марка="ГАЗель" Тип="тент"/></ТС></СвТС>
  <СвПогруз ФДатВрПриб="17.12.2026T09:00:00+03:00">
    <ФАдресПогр><АдресИнф АдрТекст="Москва"/></ФАдресПогр>
  </СвПогруз>
  <СвГП><АдресДостГр><АдресИнф АдрТекст="Казань"/></АдресДостГр></СвГП>
</СодИнфГО></Документ></Файл>"""
    fields = parse_etrn_xml(xml.encode("cp1251"))
    assert fields["cargo.name"] == "Мебель"
    assert fields["cargo.places"] == "8"
    assert fields["cargo.gross_weight"] == "1.5"
    assert fields["cargo.dimensions"] == "2 × 1.5 × 1"
    assert fields["drivers.driver_name"] == "Баранов Андрей Алексеевич"
    assert fields["drivers.license_number"] == "52 21 386478"
    assert fields["drivers.license_issue_date"] == "04.12.2014"
    assert fields["vehicles.plate_number"] == "А123ВС77"
    assert fields["vehicles.vehicle_type"] == "тент"
    assert fields["route.loading_point"] == "Москва"
    assert fields["route.unloading_point"] == "Казань"
    assert fields["route.loading_date"] == "17.12.2026"
    # Имена полей в снимке — только латиница.
    assert all(
        not any("а" <= ch.lower() <= "я" or ch == "ё" for ch in key)
        for key in fields
    )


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


def _add_row(client, headers, deal_id: int, tab: str) -> str:
    before = client.get(f"/api/deals/{deal_id}/fields", headers=headers).json()
    row = next(t for t in before["tabs"] if t["key"] == tab)["rows"][-1]
    response = client.post(
        f"/api/deals/{deal_id}/fields/rows",
        json={"tab": tab},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    rows = next(t for t in response.json()["tabs"] if t["key"] == tab)["rows"]
    assert len(rows) == len(
        next(t for t in before["tabs"] if t["key"] == tab)["rows"]
    ) + 1
    assert rows[-1]["id"] != row["id"]
    return rows[-1]["id"]


def _patch_row(client, headers, deal_id: int, tab: str, row_id: str, key: str, value: str):
    response = client.patch(
        f"/api/deals/{deal_id}/fields/values",
        json={"tab": tab, "row_id": row_id, "field_key": key, "value": value},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_manual_duplicate_rows_survive_autosave(client, user_headers):
    """Вручную добавленная вторая запись не склеивается с первой при правках."""
    deal = _deal_with_counterparty(client, user_headers)
    first_driver = next(
        t for t in client.get(f"/api/deals/{deal['id']}/fields", headers=user_headers).json()["tabs"]
        if t["key"] == "drivers"
    )["rows"][0]["id"]
    second_driver = _add_row(client, user_headers, deal["id"], "drivers")
    for row_id in (first_driver, second_driver):
        for key, value in (
            ("Водитель_фио", "Баранов Андрей Алексеевич"),
            ("Водитель_инн", "130801871139"),
            ("ву_серия_номер", "52 21 386478"),
        ):
            _patch_row(client, user_headers, deal["id"], "drivers", row_id, key, value)

    first_cargo = next(
        t for t in client.get(f"/api/deals/{deal['id']}/fields", headers=user_headers).json()["tabs"]
        if t["key"] == "cargo"
    )["rows"][0]["id"]
    second_cargo = _add_row(client, user_headers, deal["id"], "cargo")
    for row_id in (first_cargo, second_cargo):
        _patch_row(client, user_headers, deal["id"], "cargo", row_id, "наименование", "Мебель")

    fields = client.get(f"/api/deals/{deal['id']}/fields", headers=user_headers).json()
    drivers = next(t for t in fields["tabs"] if t["key"] == "drivers")["rows"]
    cargos = next(t for t in fields["tabs"] if t["key"] == "cargo")["rows"]
    assert len(drivers) == 2
    assert len(cargos) == 2
    assert {row["id"] for row in drivers} == {first_driver, second_driver}
    assert all(
        any(
            entry.get("key") == "Водитель_фио"
            and entry.get("value") == "Баранов Андрей Алексеевич"
            for entry in row["values"]
        )
        for row in drivers
    )
    assert {row["id"] for row in cargos} == {first_cargo, second_cargo}


def test_etrn_substitution_includes_all_additional_rows(client, user_headers, fake_saby):
    """Все добавленные записи уходят в XML ЭТрН (СвВодит/ОпГруз/ИнфПол)."""
    deal = _deal_with_counterparty(client, user_headers)
    _patch_field(client, user_headers, deal["id"], "drivers", "Водитель_фио", "Баранов Андрей Алексеевич")
    _patch_field(client, user_headers, deal["id"], "cargo", "наименование", "Мебель")
    _patch_field(client, user_headers, deal["id"], "cargo", "количество_мест", "8")
    _patch_field(client, user_headers, deal["id"], "cargo", "масса_брутто", "1.5")

    extra_driver = _add_row(client, user_headers, deal["id"], "drivers")
    _patch_row(client, user_headers, deal["id"], "drivers", extra_driver, "Водитель_фио", "Иванов Иван Иванович")
    extra_cargo = _add_row(client, user_headers, deal["id"], "cargo")
    _patch_row(client, user_headers, deal["id"], "cargo", extra_cargo, "наименование", "Офисные стулья")
    _patch_row(client, user_headers, deal["id"], "cargo", extra_cargo, "количество_мест", "3")
    _patch_row(client, user_headers, deal["id"], "cargo", extra_cargo, "масса_брутто", "0.5")
    extra_vehicle = _add_row(client, user_headers, deal["id"], "vehicles")
    _patch_row(client, user_headers, deal["id"], "vehicles", extra_vehicle, "госномер", "Б123ВС77")
    extra_route = _add_row(client, user_headers, deal["id"], "route")
    _patch_row(client, user_headers, deal["id"], "route", extra_route, "точка_выгрузки", "Тула")

    _send_etrn(client, user_headers, deal["id"])
    generate_call = next(
        params for method, params in fake_saby if "СгенерироватьВложение" in method
    )
    inf_go = generate_call["Документ"]["Вложение"]["Подстановка"]["1110339"]["Файл"]["Документ"]["СодИнфГО"]
    assert len(inf_go["СвВодит"]) == 2
    assert inf_go["СвВодит"][1]["ФИО"]["Фамилия"] == "Иванов"
    assert len(inf_go["СвГруз"]["ОпГруз"]) == 2
    assert inf_go["СвГруз"]["ОпГруз"][1]["НаимГруз"] == "Офисные стулья"
    assert inf_go["СвПогруз"]["КолМестПрием"] == "11"
    assert inf_go["СвПогруз"]["МасБрутОтгр"] == "2"

    inf_pol = {
        item["ТекстИнф"][0]["Идентиф"]: item["ТекстИнф"][0]["Значение"]
        for item in inf_go.get("ИнфПол", [])
    }
    assert inf_pol["DZ:drv:0:driver_name"] == "Баранов Андрей Алексеевич"
    assert inf_pol["DZ:drv:1:driver_name"] == "Иванов Иван Иванович"
    assert inf_pol["DZ:cgo:1:name"] == "Офисные стулья"
    assert inf_pol["DZ:veh:0:plate_number"] == "Б123ВС77"
    assert inf_pol["DZ:rte:0:unloading_point"] == "Тула"
    # Идентификаторы ИнфПол — только латиница/цифры.
    assert all(
        not any("а" <= ch.lower() <= "я" or ch == "ё" for ch in key)
        for key in inf_pol
    )


def test_parse_etrn_xml_reads_multiple_rows_and_inf_pol():
    from app.services.etrn_reconcile import parse_etrn_xml

    xml = """<?xml version="1.0" encoding="WINDOWS-1251"?>
<Файл><Документ><СодИнфГО>
  <СвГруз>
    <ОпГруз НаимГруз="Мебель" КолМестГр="8"/>
    <ОпГруз НаимГруз="Офисные стулья" КолМестГр="3"/>
  </СвГруз>
  <СвВодит ИННФЛ="130801871139" СерВУ="52 21" НомВУ="386478">
    <ФИО Фамилия="Баранов" Имя="Андрей" Отчество="Алексеевич"/>
  </СвВодит>
  <СвВодит ИННФЛ="770000000000">
    <ФИО Фамилия="Иванов" Имя="Иван" Отчество="Иванович"/>
  </СвВодит>
  <ИнфПол><ТекстИнф Идентиф="DZ:veh:1:plate_number" Значение="Б123ВС77"/></ИнфПол>
  <!-- Старый идентификатор с «ДЗ:» и русским полем тоже читаем. -->
  <ИнфПол><ТекстИнф Идентиф="ДЗ:rte:1:точка_выгрузки" Значение="Тула"/></ИнфПол>
</СодИнфГО></Документ></Файл>"""
    fields = parse_etrn_xml(xml.encode("cp1251"))
    assert fields["cargo.name"] == "Мебель"
    assert fields["cgo:1:name"] == "Офисные стулья"
    assert fields["cgo:1:places"] == "3"
    assert fields["drivers.driver_name"] == "Баранов Андрей Алексеевич"
    assert fields["drv:1:driver_name"] == "Иванов Иван Иванович"
    assert fields["veh:1:plate_number"] == "Б123ВС77"
    assert fields["rte:1:unloading_point"] == "Тула"


def test_reconciliation_checks_every_row(client, user_headers, db_session):
    deal = _deal_with_counterparty(client, user_headers)
    _patch_field(client, user_headers, deal["id"], "drivers", "Водитель_фио", "Баранов Андрей Алексеевич")
    extra = _add_row(client, user_headers, deal["id"], "drivers")
    _patch_row(client, user_headers, deal["id"], "drivers", extra, "Водитель_фио", "Иванов Иван Иванович")

    created = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    from app.models import TransportDocument

    doc = db_session.get(TransportDocument, created.json()["id"])
    doc.saby_doc_id = "saby-recon-multi"
    payload = dict(doc.payload or {})
    payload["saby"] = {
        "id": "saby-recon-multi",
        "state": "Документ редактируется",
        "etrn_fields": {
            "drv:0:Водитель_фио": "Баранов Андрей Алексеевич",
            "drv:1:Водитель_фио": "Петров Пётр Петрович",
            "cp:0:контрагент_роль": "Перевозчик",
            "cp:0:контрагент_название": "ООО Перевозчик",
            "cp:0:контрагент_инн": "7701234567",
        },
    }
    doc.payload = payload
    db_session.add(doc)
    db_session.commit()

    result = client.get(
        f"/api/deals/{deal['id']}/etrn-reconciliation", headers=user_headers
    )
    rows = [
        item for item in result.json()["fields"]
        if item["tab"] == "drivers" and item["field_key"] == "Водитель_фио"
    ]
    assert len(rows) == 2
    assert rows[0]["status"] == "match"
    assert rows[1]["status"] == "mismatch"
    assert rows[1]["row_id"] == extra
    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    assert any(
        e["field_key"] == "etrn_discrepancy:drivers#1:Водитель_фио" for e in errors
    )


def test_saby_document_types_include_forwarder_documents():
    from saby_incoming import DOCUMENT_TYPES

    assert DOCUMENT_TYPES["ForwarderESD"] == "Экспедиторские документы (ПЭ/ЭР)"
    assert DOCUMENT_TYPES["Waybill"] == "Путевой лист"


def test_saby_load_documents_forwarder_esd_uses_regulation(monkeypatch):
    from app.services import saby_import

    raw_doc = {
        "id": "pe-1",
        "type": "ForwarderESD",
        "type_name": "Экспедиторские документы (ПЭ/ЭР)",
        "number": "1",
        "date": "14.12.2026",
        "state": "Документ редактируется",
        "direction": "Исходящий",
        "party": {"inn": "7700000016", "name": "ООО Тест"},
        "raw": {
            "Название": "Экспедиторский документ № 1 от 14.12.2026",
            "Регламент": {"Название": "Поручение экспедитору"},
        },
    }
    monkeypatch.setattr(
        saby_import, "_fetch_documents", lambda *args, **kwargs: [raw_doc]
    )
    items = saby_import._load_documents(
        ("01.12.2026", "31.12.2026"), "ForwarderESD", ("Входящий", "Исходящий")
    )
    assert len(items) == 1
    assert items[0]["type_name"] == "Поручение экспедитору"
    assert items[0]["regulation"] == "Поручение экспедитору"
    assert items[0]["direction"] == "Исходящий"


def test_sync_expeditor_loads_both_directions_and_creates_pe_er(
    client, user_headers, monkeypatch, fake_saby
):
    calls: list[tuple[str | None, tuple[str, ...]]] = []

    def fake_load(period, code=None, directions=("Входящий",)):
        calls.append((code, tuple(directions)))
        if code != "ForwarderESD":
            return []
        assert "Исходящий" in directions
        base = {
            "type": "ForwarderESD",
            "type_name": "Экспедиторские документы (ПЭ/ЭР)",
            "date": "15.12.2026",
            "state": "Документ редактируется",
            "party_name": "ООО Перевозчик",
            "party_inn": "7701234567",
            "party_kpp": "",
            "direction": "Исходящий",
        }
        return [
            {
                **base,
                "id": "saby-pe-out-1",
                "number": "1",
                "name": "Экспедиторский документ № 1",
                "regulation": "Поручение экспедитору",
            },
            {
                **base,
                "id": "saby-pe-out-2",
                "number": "2",
                "name": "Экспедиторский документ № 2",
                "regulation": "Поручение экспедитору",
            },
            {
                **base,
                "id": "saby-er-out-3",
                "number": "3",
                "name": "Экспедиторский документ № 3",
                "regulation": "Экспедиторская расписка",
            },
        ]

    monkeypatch.setattr("app.services.saby_import._load_documents", fake_load)
    deal = _deal_with_counterparty(client, user_headers)
    response = client.post(
        f"/api/deals/{deal['id']}/transport-documents/sync-saby-expeditor",
        headers=user_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] == 3
    assert ("ForwarderESD", ("Входящий", "Исходящий")) in calls
    documents = client.get(
        f"/api/deals/{deal['id']}/transport-documents", headers=user_headers
    ).json()
    by_number = {doc["number"]: doc for doc in documents}
    assert by_number["1"]["doc_type"] == "PE"
    assert by_number["2"]["doc_type"] == "PE"
    assert by_number["3"]["doc_type"] == "ER"


def test_reconciliation_pending_while_draft_sync_runs(
    client, user_headers, db_session, monkeypatch
):
    """Пока черновики Saby перезаписываются, сверка отдаётся как pending."""
    deal = _deal_with_counterparty(client, user_headers)
    _patch_field(client, user_headers, deal["id"], "cargo", "наименование", "Мебель")
    created = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    from app.models import TransportDocument

    doc = db_session.get(TransportDocument, created.json()["id"])
    doc.saby_doc_id = "saby-pending-1"
    payload = dict(doc.payload or {})
    payload["saby"] = {
        "id": "saby-pending-1",
        "state": "Документ редактируется",
        "etrn_fields": {"cargo.name": "Старое"},
    }
    doc.payload = payload
    db_session.add(doc)
    db_session.commit()

    monkeypatch.setattr(
        transport, "is_saby_draft_sync_running", lambda deal_id: True
    )
    pending = client.get(
        f"/api/deals/{deal['id']}/etrn-reconciliation", headers=user_headers
    )
    assert pending.status_code == 200, pending.text
    assert pending.json() == {"fields": [], "pending": True}

    monkeypatch.setattr(
        transport, "is_saby_draft_sync_running", lambda deal_id: False
    )
    done = client.get(
        f"/api/deals/{deal['id']}/etrn-reconciliation", headers=user_headers
    )
    assert done.json()["pending"] is False
    by_key = {
        (item["tab"], item["field_key"]): item
        for item in done.json()["fields"]
    }
    assert by_key[("cargo", "наименование")]["status"] == "mismatch"


def test_reconciliation_matches_after_draft_saved_to_saby(
    client, user_headers, fake_saby, db_session, monkeypatch
):
    """После перезаписи черновика в Saby сверка показывает совпадение."""
    from app.services import etrn_reconcile

    deal = _deal_with_counterparty(client, user_headers)
    _patch_field(client, user_headers, deal["id"], "cargo", "наименование", "Старое")
    sent = _send_etrn(client, user_headers, deal["id"])
    doc_id = sent["id"]

    from app.models import TransportDocument

    doc = db_session.get(TransportDocument, doc_id)
    payload = dict(doc.payload or {})
    saby_info = dict(payload.get("saby") or {})
    saby_info["etrn_fields"] = {"cargo.name": "Старое"}
    payload["saby"] = saby_info
    doc.payload = payload
    db_session.add(doc)
    db_session.commit()

    _patch_field(client, user_headers, deal["id"], "cargo", "наименование", "Мебель")
    before = client.get(
        f"/api/deals/{deal['id']}/etrn-reconciliation", headers=user_headers
    ).json()
    before_by_key = {
        (item["tab"], item["field_key"]): item for item in before["fields"]
    }
    assert before_by_key[("cargo", "наименование")]["status"] == "mismatch"

    # Saby вернул XML с актуальным значением — снимок ЭТрН обновляется.
    monkeypatch.setattr(
        etrn_reconcile,
        "etrn_fields_from_attachments",
        lambda attachments: {"cargo.name": "Мебель"},
    )
    processed = transport.sync_dirty_saby_drafts(db_session, deal["id"])
    assert processed == 1

    after = client.get(
        f"/api/deals/{deal['id']}/etrn-reconciliation", headers=user_headers
    ).json()
    by_key = {
        (item["tab"], item["field_key"]): item for item in after["fields"]
    }
    assert by_key[("cargo", "наименование")]["status"] == "match"

