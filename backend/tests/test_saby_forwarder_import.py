"""Импорт новых поручений экспедитору из Saby как заказов."""

import base64
import json
import re
import xml.etree.ElementTree as ET

import pytest

from app.services import saby_import

PE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Файл ВерсФорм="5.01">
  <Документ КНД="1110486">
    <СодИнфКлнт НомДок="1" ДатаДок="14.12.2026">
      <СвГруз ДатОтгрС="15.12.2026" ДатДостГрС="17.12.2026">
        <ОпГруз НаимГруз="Мебель" КолМестГр="8" Объем="12">
          <ВесГруз ВесБрутто="150" ВесНетто="140"/>
        </ОпГруз>
        <СвТС ВидТС="1" ТипКузов="тент"/>
        <АдрГруз>
          <АдрПриемГруз>
            <Адрес><АдрИнф АдрТекст="г. Москва, ул. Складская, д. 1"/></Адрес>
          </АдрПриемГруз>
        </АдрГруз>
        <АдрПунктНазн>
          <АдрВыдГруз АдрКоммент="г. Казань, ул. Выгрузочная, д. 2">
            <Адрес><АдрИнф АдрТекст="г. Казань, ул. Выгрузочная, д. 2"/></Адрес>
          </АдрВыдГруз>
        </АдрПунктНазн>
      </СвГруз>
    </СодИнфКлнт>
  </Документ>
</Файл>""".encode("utf-8")


@pytest.fixture()
def fake_saby(monkeypatch):
    items = [
        {
            "id": "saby-pe-1",
            "type": "ForwarderESD",
            "type_name": "Экспедиторские документы (ПЭ/ЭР)",
            "number": "1",
            "date": "14.12.2026",
            "state": "Документ редактируется",
            "name": "Экспедиторский документ № 1",
            "party_name": "ООО Клиент",
            "party_inn": "7701234567",
            "party_kpp": "770101001",
            "direction": "Входящий",
            "regulation": "Поручение экспедитору",
        },
        {
            "id": "saby-pe-2",
            "type": "ForwarderESD",
            "type_name": "Экспедиторские документы (ПЭ/ЭР)",
            "number": "2",
            "date": "15.12.2026",
            "state": "Документ редактируется",
            "name": "Экспедиторский документ № 2",
            "party_name": "ООО Тест",
            "party_inn": "7700000016",
            "party_kpp": "770100001",
            "direction": "Исходящий",
            "regulation": "Поручение экспедитору",
        },
        {
            "id": "saby-er-3",
            "type": "ForwarderESD",
            "type_name": "Экспедиторские документы (ПЭ/ЭР)",
            "number": "3",
            "date": "15.12.2026",
            "state": "Документ редактируется",
            "name": "Экспедиторский документ № 3",
            "party_name": "ООО Тест",
            "party_inn": "7700000016",
            "party_kpp": "770100001",
            "direction": "Исходящий",
            "regulation": "Экспедиторская расписка",
        },
    ]
    calls: list[tuple[str | None, tuple[str, ...]]] = []

    def fake_load(period, code=None, directions=("Входящий",)):
        calls.append((code, tuple(directions)))
        return [
            item
            for item in items
            if item["direction"] in directions
        ]

    monkeypatch.setattr(saby_import, "_load_documents", fake_load)
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    monkeypatch.setattr(saby_import, "get_saby_token", lambda use_mock=False: "tok")
    monkeypatch.setattr(
        saby_import,
        "enrich_party",
        lambda token, party: {**party, "kind": "ЮЛ"},
    )
    monkeypatch.setattr(
        saby_import,
        "_download_forwarder_xml",
        lambda document_id: PE_XML if document_id == "saby-pe-1" else None,
    )

    def fake_call(token, method, params, use_mock=False):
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
                            "НазваниеПолное": 'ООО "ТАХИОН"',
                            "АдресЮридический": "г. Воронеж, ул. Березовая роща, 24",
                        },
                    }
                ]
            }
        return {}

    monkeypatch.setattr(saby_import, "call_saby_method", fake_call)
    return {"items": items, "calls": calls}


def _import(client, headers) -> dict:
    response = client.post(
        "/api/deals/import-saby-forwarder-orders", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _deals(client, headers) -> list[dict]:
    return client.get("/api/deals?mine=false&open=false", headers=headers).json()


def _fields(client, headers, deal_id: int) -> dict[str, dict]:
    data = client.get(f"/api/deals/{deal_id}/fields", headers=headers).json()
    return {tab["key"]: tab for tab in data["tabs"]}


def _values(tab: dict) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for row in tab["rows"]:
        for value in row["values"]:
            if value.get("value"):
                result.setdefault(value["key"], []).append(value["value"])
    return result


def test_parse_forwarder_order_xml_reads_cargo_route_requirements():
    parsed = saby_import.parse_forwarder_order_xml(PE_XML)
    assert parsed["cargo"][0]["наименование"] == "Мебель"
    assert parsed["cargo"][0]["количество_мест"] == "8"
    assert parsed["cargo"][0]["объем"] == "12"
    assert parsed["cargo"][0]["масса_брутто"] == "150"
    assert parsed["cargo"][0]["масса_нетто"] == "140"
    route = parsed["route"][0]
    assert route["точка_загрузки"] == "г. Москва, ул. Складская, д. 1"
    assert route["точка_выгрузки"] == "г. Казань, ул. Выгрузочная, д. 2"
    assert route["дата_погрузки"] == "15.12.2026"
    assert route["дата_выгрузки"] == "17.12.2026"
    requirements = parsed["vehicle_requirements"][0]
    assert requirements["тип"] == "автомобильный"
    assert requirements["тип_тс"] == "тент"
    assert saby_import.parse_forwarder_order_xml(b"<broken") == {}


def test_parse_forwarder_xml_reads_parties_contacts_and_requirements():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<Файл><Документ><СодИнфКлнт НомДок="4" ДатаДок="28.12.2026">
  <СвГруз ДатОтгрС="28.12.2026" ДатДостГрС="28.12.2026">
    <ОпГруз НаимГруз="Офисная мебель" КолМестГр="35" Объем="10"/>
    <СвТС ВидТС="1" ТипКузов="1т, 12м3, Закрытый кузов"/>
  </СвГруз>
  <СвКлнт>
    <ИдСв><СвЮЛУч ИННЮЛ="3663177625" КПП="366301001"
      НаимОрг="ООО РОМАШКА" ОГРН="1263600006075"/></ИдСв>
    <Адрес><АдрИнф АдрТекст="г. Воронеж, ул. Тестовая, 1"/></Адрес>
    <Контакт><Тлф>+7 (920) 416-48-70</Тлф></Контакт>
  </СвКлнт>
  <СвЭксп>
    <ИдСв><СвЮЛУч ИННЮЛ="3665833368" КПП="366601001"
      НаимОрг="ООО ТАХИОН"/></ИдСв>
    <Адрес><АдрИнф АдрТекст="г. Воронеж, ул. Березовая, 24"/></Адрес>
  </СвЭксп>
</СодИнфКлнт></Документ></Файл>""".encode("utf-8")
    parsed = saby_import.parse_forwarder_order_xml(xml)
    parties = parsed["counterparties"]
    assert parties[0]["контрагент_роль"] == "Заказчик"
    assert parties[0]["контрагент_название"] == "ООО РОМАШКА"
    assert parties[0]["контрагент_инн"] == "3663177625"
    assert parties[0]["контрагент_кпп"] == "366301001"
    assert parties[0]["контрагент_огрн_огрнип"] == "1263600006075"
    assert parties[0]["контрагент_адрес"] == "г. Воронеж, ул. Тестовая, 1"
    assert parties[0]["контрагент_телефон"] == "+7 (920) 416-48-70"
    assert parties[0]["контрагент_тип_лица"] == "ЮЛ"
    assert parties[1]["контрагент_роль"] == "Экспедитор"
    assert parties[1]["контрагент_инн"] == "3665833368"
    requirements = parsed["vehicle_requirements"][0]
    assert requirements["тип"] == "автомобильный"
    assert requirements["тип_тс"] == "1т, 12м3, Закрытый кузов"
    assert requirements["грузоподъемность"] == "1"
    assert requirements["объем_кузова"] == "12"


def test_generated_etrn_and_manual_documents_contain_all_order_fields(
    client, user_headers, admin_headers, fake_saby
):
    assert _import(client, user_headers)["created"] == 2
    deal = next(
        d for d in _deals(client, user_headers)
        if d.get("saby_doc_id") == "saby-pe-1"
    )
    deal_id = deal["id"]

    # Ручное создание ПЭ/ЭР/путевого: payload содержит все поля заказа.
    for doc_type in ("PE", "ER", "EPL"):
        created = client.post(
            f"/api/deals/{deal_id}/transport-documents",
            json={"doc_type": doc_type},
            headers=admin_headers,
        )
        assert created.status_code == 201, created.text
        payload = created.json()["payload"]
        assert payload["cargo"]["name"] == "Мебель"
        assert payload["load_point"] == "г. Москва, ул. Складская, д. 1"
        assert payload["fields"]["cargo"][0]["gross_weight"] == "150"
        assert payload["fields"]["vehicle_requirements"][0]["vehicle_type"] == "тент"
        assert payload["fields"]["counterparties"][0]["name"] == "ООО Клиент"

    generated = client.post(
        f"/api/deals/{deal_id}/transport-documents/generate-etrn",
        headers=admin_headers,
    )
    assert generated.status_code == 200, generated.text
    etrn = next(doc for doc in generated.json() if doc["doc_type"] == "ETRN")
    payload = etrn["payload"]
    assert payload["cargo"]["name"] == "Мебель"
    assert payload["load_point"] == "г. Москва, ул. Складская, д. 1"
    assert payload["unload_point"] == "г. Казань, ул. Выгрузочная, д. 2"
    assert payload["fields"]["cargo"][0]["name"] == "Мебель"
    assert payload["fields"]["route"][0]["unloading_point"] == (
        "г. Казань, ул. Выгрузочная, д. 2"
    )
    assert payload["fields"]["vehicle_requirements"][0]["vehicle_type"] == "тент"
    assert any(doc["doc_type"] == "PE" for doc in payload["documents"])


def test_import_forwarder_orders_creates_deals_only_for_pe(
    client, user_headers, fake_saby
):
    result = _import(client, user_headers)
    assert result["found"] == 2
    assert result["created"] == 2
    assert result["skipped"] == 0
    assert any(
        code == "ForwarderESD" and "Входящий" in directions and "Исходящий" in directions
        for code, directions in fake_saby["calls"]
    )

    deals = [d for d in _deals(client, user_headers) if d.get("source") == "saby"]
    by_doc = {d["saby_doc_id"]: d for d in deals}
    assert set(by_doc) == {"saby-pe-1", "saby-pe-2"}
    assert "saby-er-3" not in by_doc

    incoming = by_doc["saby-pe-1"]
    assert "1" in incoming["title"]
    assert incoming["has_expeditor"] is True
    assert incoming["expeditor_side"] == "us"
    assert incoming["is_new"] is True
    assert incoming["assigned_to_id"] is None
    outgoing = by_doc["saby-pe-2"]
    assert outgoing["has_expeditor"] is True
    assert outgoing["expeditor_side"] == "external"

    # Внутренний документ «Поручение экспедитору» создан и привязан к Saby ID.
    docs = client.get(
        f"/api/deals/{incoming['id']}/transport-documents", headers=user_headers
    ).json()
    pe_doc = next(doc for doc in docs if doc["doc_type"] == "PE")
    assert pe_doc["saby_doc_id"] == "saby-pe-1"
    assert pe_doc["number"] == "1"
    assert pe_doc["saby_state"] == "Документ редактируется"

    # Контрагент и поля из XML (груз, маршрут, требования) заполнены.
    fields = _fields(client, user_headers, incoming["id"])
    assert _values(fields["counterparties"])["контрагент_название"] == ["ООО Клиент"]
    assert _values(fields["counterparties"])["контрагент_роль"] == ["Заказчик"]
    assert _values(fields["cargo"])["наименование"] == ["Мебель"]
    assert _values(fields["cargo"])["масса_брутто"] == ["150"]
    assert _values(fields["route"])["точка_выгрузки"] == [
        "г. Казань, ул. Выгрузочная, д. 2"
    ]
    assert _values(fields["route"])["дата_погрузки"] == ["15.12.2026"]
    assert _values(fields["vehicle_requirements"])["тип_тс"] == ["тент"]
    assert _values(fields["vehicle_requirements"])["тип"] == ["автомобильный"]

    # У исходящего поручения контрагент — экспедитор.
    outgoing_fields = _fields(client, user_headers, outgoing["id"])
    assert _values(outgoing_fields["counterparties"])["контрагент_роль"] == [
        "Экспедитор"
    ]


def test_import_forwarder_orders_is_idempotent_and_skips_existing(
    client, user_headers, fake_saby
):
    assert _import(client, user_headers)["created"] == 2
    second = _import(client, user_headers)
    assert second["created"] == 0
    assert second["skipped"] == 2
    assert len(
        [d for d in _deals(client, user_headers) if d.get("source") == "saby"]
    ) == 2


def test_created_ezz_document_has_full_payload_from_pe(
    client, user_headers, admin_headers, fake_saby
):
    assert _import(client, user_headers)["created"] == 2
    deal = next(
        d for d in _deals(client, user_headers)
        if d.get("saby_doc_id") == "saby-pe-1"
    )
    created = client.post(
        f"/api/deals/{deal['id']}/transport-documents",
        json={"doc_type": "EZZ"},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    payload = created.json()["payload"]
    assert payload, "созданный вручную ЭЗЗ не должен быть пустым"
    # Ключевые поля заказа (как у ЭТрН).
    assert payload["cargo"]["name"] == "Мебель"
    assert payload["load_point"] == "г. Москва, ул. Складская, д. 1"
    assert payload["unload_point"] == "г. Казань, ул. Выгрузочная, д. 2"
    assert payload["counterparties"] == ["ООО Клиент"]
    # Все строки всех вкладок, включая данные из поручения экспедитору.
    assert payload["fields"]["cargo"][0]["gross_weight"] == "150"
    assert payload["fields"]["route"][0]["unloading_date"] == "17.12.2026"
    assert payload["fields"]["vehicle_requirements"][0]["vehicle_type"] == "тент"
    assert payload["fields"]["counterparties"][0]["name"] == "ООО Клиент"
    # Связанный документ-источник (ПЭ) с реквизитами Saby.
    pe_doc = next(doc for doc in payload["documents"] if doc["doc_type"] == "PE")
    assert pe_doc["saby"]["id"] == "saby-pe-1"
    assert pe_doc["saby"]["regulation"] == "Поручение экспедитору"
    assert payload["deal"]["title"] == deal["title"]


def _assert_ascii_keys(value, path: str = "") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            assert not re.search(r"[А-Яа-яЁё]", str(key)), (
                f"русское имя поля JSON: {path}.{key}"
            )
            _assert_ascii_keys(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _assert_ascii_keys(item, f"{path}[{index}]")


def test_all_schema_fields_have_english_json_names():
    from app.field_schema import (
        FIELD_KEY_EN,
        FIELD_TABS,
        SYSTEM_FIELD,
        assert_ascii_json_keys,
    )

    for tab in FIELD_TABS:
        for field in tab["fields"]:
            if field["key"] == SYSTEM_FIELD:
                continue
            assert field["key"] in FIELD_KEY_EN, field["key"]
    for key, english in FIELD_KEY_EN.items():
        assert re.fullmatch(r"[a-z0-9_]+", english), (key, english)
    # Проверка ловит русские имена полей, но разрешает русские значения.
    assert_ascii_json_keys({"name": "Мебель", "fields": {"cargo": [{"name": "Мебель"}]}})
    with pytest.raises(ValueError):
        assert_ascii_json_keys({"наименование": "Мебель"})


def test_document_json_and_saby_attachment_have_ascii_field_names(
    client, user_headers, admin_headers, fake_saby, db_session
):
    from app.models import TransportDocument
    from app.services import saby_send

    assert _import(client, user_headers)["created"] == 2
    deal = next(
        d for d in _deals(client, user_headers)
        if d.get("saby_doc_id") == "saby-pe-1"
    )
    deal_id = deal["id"]

    created_docs = []
    for doc_type in ("EZZ", "PE", "ER", "EPL"):
        response = client.post(
            f"/api/deals/{deal_id}/transport-documents",
            json={"doc_type": doc_type},
            headers=admin_headers,
        )
        assert response.status_code == 201, response.text
        created_docs.append(response.json())
    generated = client.post(
        f"/api/deals/{deal_id}/transport-documents/generate-etrn",
        headers=admin_headers,
    )
    assert generated.status_code == 200, generated.text
    created_docs.extend(generated.json())

    for document in created_docs:
        payload = document["payload"]
        _assert_ascii_keys(payload)
        # Значения при этом могут быть на русском.
        assert payload["cargo"]["name"] == "Мебель"
        assert payload["fields"]["counterparties"][0]["name"] == "ООО Клиент"

    # Неформализованное вложение-сводка (для ЭР/ЭПЛ/договора) — JSON
    # с английскими ключами и в формате Файл; значения могут быть русскими.
    epl = next(doc for doc in created_docs if doc["doc_type"] == "EPL")
    epl_row = db_session.get(TransportDocument, epl["id"])
    filename, encoded = saby_send._summary_attachment(db_session, epl_row)
    assert filename.endswith(".json")
    attachment_payload = json.loads(base64.b64decode(encoded).decode("utf-8"))
    _assert_ascii_keys(attachment_payload)
    assert attachment_payload["cargo"]["name"] == "Мебель"
    assert attachment_payload["fields"]["vehicle_requirements"][0]["vehicle_type"] == "тент"
    _params, _recipient = saby_send._document_write_request(db_session, epl_row)
    assert _params["Вложение"][0]["Файл"]["Имя"].endswith(".json")


def test_saby_attachments_are_official_formalized_xml_with_order_data(
    client, user_headers, admin_headers, fake_saby, db_session
):
    """ЭЗЗ и ПЭ уходят в Saby официальным XML (не самодельным JSON)."""
    from app.models import TransportDocument
    from app.services import saby_send

    assert _import(client, user_headers)["created"] == 2
    deal = next(
        d for d in _deals(client, user_headers)
        if d.get("saby_doc_id") == "saby-pe-1"
    )
    created = {}
    for doc_type in ("EZZ", "PE", "ER"):
        response = client.post(
            f"/api/deals/{deal['id']}/transport-documents",
            json={"doc_type": doc_type},
            headers=admin_headers,
        )
        assert response.status_code == 201, response.text
        created[doc_type] = db_session.get(
            TransportDocument, response.json()["id"]
        )

    # ЭЗЗ → ЗаказЗаявка, КНД 1110361.
    params, _ = saby_send._document_write_request(db_session, created["EZZ"])
    assert params["НашаОрганизация"]["СвЮЛ"]["ИНН"] == "3665833368"
    assert params["НашаОрганизация"]["СвЮЛ"]["КПП"] == "366601001"
    att = params["Вложение"][0]
    assert att["Тип"] == "ЗаказЗаявка"
    assert att["Подтип"] == "1110361"
    assert att["ВерсияФормата"] == "5.01"
    assert att["Файл"]["Имя"].startswith("ON_ZAKZVGO_")
    assert att["Файл"]["Имя"].endswith(".xml")
    xml_text = base64.b64decode(att["Файл"]["ДвоичныеДанные"]).decode("cp1251")
    assert not xml_text.lstrip().startswith("{")
    root = ET.fromstring(xml_text)
    assert root.tag == "Файл"
    dok = root.find("Документ")
    assert dok is not None and dok.get("КНД") == "1110361"
    sod = dok.find("СодИнфГО")
    assert sod is not None
    assert sod.get("НомЗак") == str(created["EZZ"].id)
    assert sod.get("КонПунктМрш") == "г. Казань, ул. Выгрузочная, д. 2"
    assert sod.find("СвГО/ИдСв/СвЮЛУч").get("НаимОрг") == "ООО Клиент"
    assert sod.find("ОпГруз").get("НаимГруз") == "Мебель"
    assert sod.find("ОпГруз/МасГруз").get("МасБрутЗнач") == "150"
    assert sod.find("ПунктПод/АдрПунктПод/Адрес/АдрИнф").get("АдрТекст") == (
        "г. Москва, ул. Складская, д. 1"
    )
    assert sod.find("ПарТСПрвз").get("ТипКуз") == "тент"

    # ПЭ → ПоручениеЭкспедитору, КНД 1110486.
    params, _ = saby_send._document_write_request(db_session, created["PE"])
    att = params["Вложение"][0]
    assert att["Тип"] == "ПоручениеЭкспедитору"
    assert att["Подтип"] == "1110486"
    assert att["ВерсияФормата"] == "5.01"
    assert att["Файл"]["Имя"].startswith("ON_POREXPKLT_")
    assert att["Файл"]["Имя"].endswith(".xml")
    xml_text = base64.b64decode(att["Файл"]["ДвоичныеДанные"]).decode("utf-8")
    assert not xml_text.lstrip().startswith("{")
    root = ET.fromstring(xml_text)
    assert root.tag == "Файл"
    dok = root.find("Документ")
    assert dok is not None and dok.get("КНД") == "1110486"
    sod = dok.find("СодИнфКлнт")
    assert sod is not None
    assert sod.find("СвГруз/ОпГруз").get("НаимГруз") == "Мебель"
    assert sod.find("СвГруз/ОпГруз/ВесГруз").get("ВесБрутто") == "150"
    assert sod.find("СвГруз/АдрГруз/АдрПриемГруз/Адрес/АдрИнф").get(
        "АдрТекст"
    ) == "г. Москва, ул. Складская, д. 1"
    assert sod.find("СвГруз/АдрПунктНазн/АдрВыдГруз/Адрес/АдрИнф").get(
        "АдрТекст"
    ) == "г. Казань, ул. Выгрузочная, д. 2"
    assert sod.find("СвГруз/СвТС").get("ТипКузов") == "тент"
    assert sod.find("СвКлнт/ИдСв/СвЮЛУч").get("НаимОрг") == "ООО Клиент"

    # ЭР → ЭкспедиторскаяРасписка, КНД 1110489.
    params, _ = saby_send._document_write_request(db_session, created["ER"])
    att = params["Вложение"][0]
    assert att["Тип"] == "ЭкспедиторскаяРасписка"
    assert att["Подтип"] == "1110489"
    assert att["ВерсияФормата"] == "5.01"
    assert att["Файл"]["Имя"].startswith("ON_EXPRASP_")
    assert att["Файл"]["Имя"].endswith(".xml")
    xml_text = base64.b64decode(att["Файл"]["ДвоичныеДанные"]).decode("utf-8")
    assert not xml_text.lstrip().startswith("{")
    root = ET.fromstring(xml_text)
    assert root.tag == "Файл"
    dok = root.find("Документ")
    assert dok is not None and dok.get("КНД") == "1110489"
    sod = dok.find("СодИнфЭксп")
    assert sod is not None
    assert sod.find("СвГруз/ОпГруз").get("НаимГруз") == "Мебель"
    assert sod.find("СвГруз/ОпГруз/ВесГруз").get("ВесБрутто") == "150"
    assert sod.find("АдрПриемГруз/Адрес/АдрИнф").get("АдрТекст") == (
        "г. Москва, ул. Складская, д. 1"
    )
    assert sod.find("СвКлнт/ИдСв/СвЮЛУч").get("НаимОрг") == "ООО Клиент"


def test_existing_pe_document_in_deal_prevents_new_deal(
    client, user_headers, fake_saby, db_session
):
    from app.models import Deal
    from app.services import transport

    other = client.post(
        "/api/deals", json={"title": "Существующий заказ"}, headers=user_headers
    ).json()
    deal_row = db_session.get(Deal, other["id"])
    transport.create_document(
        db_session,
        deal_row,
        doc_type="PE",
        number="1",
        saby_doc_id="saby-pe-1",
        event_title="Поручение экспедитору получено из Saby",
    )
    db_session.commit()

    result = _import(client, user_headers)
    assert result["found"] == 2
    assert result["created"] == 1
    assert result["skipped"] == 1
    deals = _deals(client, user_headers)
    assert not any(d.get("saby_doc_id") == "saby-pe-1" for d in deals)
    assert any(d.get("saby_doc_id") == "saby-pe-2" for d in deals)
