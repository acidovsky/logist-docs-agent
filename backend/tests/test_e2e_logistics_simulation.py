"""Сквозная симуляция полного логистического процесса заказа.

Создаём заказ из «Saby» и проводим его по всем шагам: назначение,
контрагенты тремя способами (вручную полями, импортом из Saby,
загрузкой документов), водитель и свой транспорт, груз и маршрут,
документы ЭЗЗ/ПЭ/ЭР/ЭТрН (+QR)/ДО, статусный воркфлоу до «Завершено».

Всё, что в жизни приходит со стороны Saby и контрагентов, эмулируется
подменой слоя Saby (monkeypatch): список документов, токен, реквизиты.
В конце — печатный отчёт о пробелах интерфейса, найденных по ходу.
"""

import shutil
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.models import TransportDocument
from app.services import saby_import
from conftest import USER_EMAIL, engine


@pytest.fixture()
def fake_saby(monkeypatch):
    """Эмулируемый Saby: заявки/документы добавляются тестом по ходу шагов."""
    items_by_code: dict[str, list[dict]] = {}

    def fake_load(period, code=None, directions=("Входящий",)):
        return [
            item
            for item in items_by_code.get(code or "", [])
            if not item.get("direction") or item["direction"] in directions
        ]

    monkeypatch.setattr(saby_import, "_load_documents", fake_load)
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    monkeypatch.setattr(saby_import, "get_saby_token", lambda use_mock=False: "tok")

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
                "Идентификатор": f"fake-created-{counter[0]}",
                "СсылкаДляНашаОрганизация": (
                    "https://online.sbis.ru/opendoc.html?guid=fake"
                ),
            }
        if "ПодготовитьДействие" in method:
            return {"Этап": [{"Вложение": [{"Идентификатор": "att-1"}]}]}
        return {}

    monkeypatch.setattr(saby_import, "call_saby_method", fake_call)
    # «Подписание в Saby» эмулируем утверждённым состоянием при обновлении.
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
    monkeypatch.setattr(
        saby_import,
        "enrich_party",
        lambda token, party: {**party, "kind": "ЮЛ" if party.get("kpp") else party.get("kind", "")},
    )
    return items_by_code


def _item(**kwargs) -> dict:
    base = {
        "id": "",
        "type": "",
        "type_name": "",
        "number": "",
        "date": "01.12.2026",
        "state": "Новый",
        "name": "",
        "party_name": "",
        "party_inn": "",
        "party_kpp": "",
        "direction": "Входящий",
        "regulation": "",
    }
    base.update(kwargs)
    return base


def _fields(client, headers, deal_id):
    data = client.get(f"/api/deals/{deal_id}/fields", headers=headers).json()
    return {tab["key"]: tab for tab in data["tabs"]}


def _patch(client, headers, deal_id, tab_key, row_id, field_key, value):
    response = client.patch(
        f"/api/deals/{deal_id}/fields/values",
        json={
            "tab": tab_key,
            "row_id": row_id,
            "field_key": field_key,
            "value": value,
        },
        headers=headers,
    )
    assert response.status_code == 200, (tab_key, field_key, response.text)


def _fill_first_row(client, headers, deal_id, tab_key, values: dict[str, str]):
    row_id = _fields(client, headers, deal_id)[tab_key]["rows"][0]["id"]
    for key, value in values.items():
        _patch(client, headers, deal_id, tab_key, row_id, key, value)


def _transport_docs(client, headers, deal_id):
    return client.get(
        f"/api/deals/{deal_id}/transport-documents", headers=headers
    ).json()


def test_full_logistics_simulation(
    client, admin_headers, user_headers, fake_saby, monkeypatch
):
    gaps: list[str] = []

    # --- Шаг 1. Заявка приходит из Saby ---------------------------------
    fake_saby["TransportOrder"] = [
        _item(
            id="saby-app-1",
            type="TransportOrder",
            type_name="Заказ на перевозку",
            number="777",
            party_name="ООО Клиент",
            party_inn="7701234567",
            party_kpp="770101001",
        )
    ]
    imported = client.post(
        "/api/deals/import-saby-applications", headers=user_headers
    )
    assert imported.status_code == 200
    assert imported.json()["created"] == 1

    deals = client.get("/api/deals?mine=false&open=false", headers=user_headers).json()
    deal = next(d for d in deals if d.get("saby_doc_id") == "saby-app-1")
    deal_id = deal["id"]
    # Открытие карточки НЕ сбрасывает NEW.
    viewed = client.get(f"/api/deals/{deal_id}", headers=user_headers).json()
    assert viewed["is_new"] is True
    assert viewed["owner_email"] == "saby@system.local"
    assert viewed["assigned_to_id"] is None
    # Заявка — она же внутренний документ ЭЗЗ этого заказа (одна сущность).
    assert any(
        d["doc_type"] == "EZZ" and d["saby_doc_id"] == "saby-app-1"
        for d in _transport_docs(client, user_headers, deal_id)
    )

    # --- Шаг 2. Назначение сотруднику снимает NEW ------------------------
    assignable = client.get("/api/users/assignable", headers=admin_headers).json()
    me = next(u for u in assignable if u["email"] == USER_EMAIL)
    assigned = client.patch(
        f"/api/deals/{deal_id}",
        json={"assigned_to_id": me["id"]},
        headers=user_headers,
    )
    assert assigned.status_code == 200
    assert assigned.json()["is_new"] is False

    # --- Шаг 3. Контрагенты тремя способами ------------------------------
    # 3a. Вручную полями: перевозчик №1.
    before_ids = {
        row["id"] for row in _fields(client, user_headers, deal_id)["counterparties"]["rows"]
    }
    added = client.post(
        f"/api/deals/{deal_id}/fields/rows",
        json={"tab": "counterparties"},
        headers=user_headers,
    )
    assert added.status_code == 200
    after_ids = {
        row["id"] for row in _fields(client, user_headers, deal_id)["counterparties"]["rows"]
    }
    manual_row = next(iter(after_ids - before_ids))
    _patch(client, user_headers, deal_id, "counterparties", manual_row, "контрагент_роль", "Перевозчик")
    _patch(client, user_headers, deal_id, "counterparties", manual_row, "контрагент_название", "ООО Перевозчик Ручной")
    _patch(client, user_headers, deal_id, "counterparties", manual_row, "контрагент_инн", "7707654321")

    # 3b. Импортом из Saby: перевозчик №2.
    monkeypatch.setattr(
        saby_import,
        "list_counterparties",
        lambda *a, **k: [
            {
                "inn": "7709998887",
                "kpp": "770901001",
                "name": "ООО Перевозчик Импорт",
                "full_name": "ООО Перевозчик Импорт",
                "address": "г. Москва",
                "kind": "ЮЛ",
                "edo_id": "",
            }
        ],
    )
    imported_cp = client.post(
        f"/api/deals/{deal_id}/saby/counterparties",
        json={"inns": ["7709998887"]},
        headers=user_headers,
    )
    assert imported_cp.status_code == 200

    # 3c. Загрузкой документов: перевозчик №3 (OCR/извлечение эмулируем).
    from app.routers import documents as documents_router
    from app.services import deal_fields as deal_fields_service

    monkeypatch.setattr(
        documents_router.ocr,
        "extract_text",
        lambda path: "ООО Перевозчик Документы ИНН 7701112223",
    )

    def fake_extract(text, doc_type, tab_key=None):
        return {
            "counterparties": [
                {
                    "контрагент_роль": {"value": "Перевозчик", "confidence": 0.9},
                    "контрагент_название": {
                        "value": "ООО Перевозчик Документы",
                        "confidence": 0.9,
                    },
                    "контрагент_инн": {"value": "7701112223", "confidence": 0.9},
                }
            ]
        }

    monkeypatch.setattr(deal_fields_service, "extract_fields", fake_extract)
    uploads_dir = Path("uploads") / str(deal_id)
    try:
        uploaded = client.post(
            f"/api/deals/{deal_id}/documents",
            params={"tab": "counterparties"},
            files={
                "files": (
                    "Реквизиты.pdf",
                    b"%PDF-fake",
                    "application/pdf",
                )
            },
            headers=user_headers,
        )
        assert uploaded.status_code == 201, uploaded.text
    finally:
        shutil.rmtree(uploads_dir, ignore_errors=True)

    cp_names = [
        value["value"]
        for row in _fields(client, user_headers, deal_id)["counterparties"]["rows"]
        for value in row["values"]
        if value["key"] == "контрагент_название" and value["value"]
    ]
    assert "ООО Клиент" in cp_names
    assert "ООО Перевозчик Ручной" in cp_names
    assert "ООО Перевозчик Импорт" in cp_names
    assert "ООО Перевозчик Документы" in cp_names

    # --- Шаг 4. Сценарий: смешанная перевозка, мы экспедитор -------------
    scenario = client.patch(
        f"/api/deals/{deal_id}",
        json={
            "carrier_type": "mixed",
            "has_expeditor": True,
            "expeditor_side": "us",
            "takes_ownership": True,
        },
        headers=user_headers,
    )
    assert scenario.status_code == 200

    # Своя машина из автопарка (на чистой базе это примеры) + водитель.
    fleet = client.get(
        f"/api/deals/vehicles/fleet?deal_id={deal_id}", headers=user_headers
    ).json()
    picked = client.post(
        f"/api/deals/{deal_id}/vehicles/from-fleet",
        json={"values": fleet[0]["values"]},
        headers=user_headers,
    )
    assert picked.status_code == 200
    assert any(v["in_deal"] for v in picked.json()["vehicles"])

    _fill_first_row(
        client, user_headers, deal_id, "drivers",
        {
            "Водитель_фио": "Сидоров Сидор Сидорович",
            "Водитель_инн": "1234567890",
            "ву_серия_номер": "12 34 567890",
        },
    )

    # --- Шаг 5. Груз, маршрут, стоимость, перевозка, события -------------
    _fill_first_row(
        client, user_headers, deal_id, "cargo",
        {"наименование": "Трубы", "масса_брутто": "1000", "количество_мест": "10"},
    )
    _fill_first_row(
        client, user_headers, deal_id, "route",
        {
            "точка_загрузки": "Москва",
            "точка_выгрузки": "Казань",
            "дата_погрузки": "10.12.2026",
            "дата_выгрузки": "12.12.2026",
        },
    )
    _fill_first_row(
        client, user_headers, deal_id, "cost",
        {
            "стоимость_тип_операции": "Перевозка",
            "стоимость_сумма_с_ндс": "100000",
            "стоимость_валюта": "RUB",
            "стоимость_бик": "044525225",
            "стоимость_расчетный_счет": "40702810000000000001",
        },
    )
    _fill_first_row(
        client, user_headers, deal_id, "transportations",
        {"номер_трн": "ТРН-777", "дата_трн": "01.12.2026", "направление": "Прямое"},
    )
    _fill_first_row(
        client, user_headers, deal_id, "events",
        {
            "дата_время": "01.12.2026 10:00",
            "тип_события": "Погрузка",
            "действие": "Груз погружен",
        },
    )

    # --- Шаг 6. Точки выгрузки --------------------------------------------
    point_ids = []
    for address in ("Казань, Склад 1", "Казань, Склад 2"):
        created_point = client.post(
            f"/api/deals/{deal_id}/route-points",
            json={"kind": "unload", "address": address},
            headers=user_headers,
        )
        assert created_point.status_code == 201
        point_ids.append(created_point.json()["id"])

    # --- Шаг 7. ЭЗЗ из Saby ------------------------------------------------
    fake_saby["TransportOrder"].append(
        _item(
            id="saby-ezz-1",
            type="TransportOrder",
            type_name="Заказ на перевозку",
            number="ЭЗЗ-101",
            party_name="ООО Клиент",
            party_inn="7701234567",
            party_kpp="770101001",
        )
    )
    synced = client.post(
        f"/api/deals/{deal_id}/transport-documents/sync-saby",
        json={"doc_types": ["EZZ"]},
        headers=user_headers,
    )
    # Исходная заявка уже стала ЭЗЗ заказа при импорте — sync создаёт
    # только новый документ ЭЗЗ-101, дубля по saby-app-1 нет.
    assert synced.status_code == 200 and synced.json()["created"] == 1
    assert any(
        d["saby_doc_id"] == "saby-ezz-1"
        for d in _transport_docs(client, user_headers, deal_id)
    )

    # --- Шаг 8. ПЭ и ЭР из Saby (мы экспедитор: ПЭ входящее, ЭР исходящее)
    fake_saby["ForwarderESD"] = [
        _item(
            id="saby-pe-1",
            type="ForwarderESD",
            number="ПЭ-1",
            regulation="Поручение экспедитору",
            direction="Входящий",
            party_name="ООО Клиент",
            party_inn="7701234567",
        ),
        _item(
            id="saby-er-1",
            type="ForwarderESD",
            number="ЭР-1",
            regulation="Экспедиторская расписка",
            direction="Исходящий",
            party_name="ООО Клиент",
            party_inn="7701234567",
        ),
    ]
    synced_pe = client.post(
        f"/api/deals/{deal_id}/transport-documents/sync-saby-expeditor",
        headers=user_headers,
    )
    assert synced_pe.status_code == 200 and synced_pe.json()["created"] == 2
    gaps.append(
        "Прогресс подписания ПЭ/ЭР контрагентом не обновляется в карточке: "
        "sync только создаёт документ, ход титулов виден лишь на странице Saby."
    )

    # --- Шаг 9. Путевой лист (EPL) из Saby и договор перевозки вручную ---
    fake_saby["Waybill"] = [
        _item(
            id="saby-epl-1",
            type="Waybill",
            number="ПЛ-1",
            party_name="ООО Клиент",
            party_inn="7701234567",
        )
    ]
    synced_epl = client.post(
        f"/api/deals/{deal_id}/transport-documents/sync-saby",
        json={"doc_types": ["EPL"]},
        headers=user_headers,
    )
    assert synced_epl.status_code == 200 and synced_epl.json()["created"] == 1

    created_do = client.post(
        f"/api/deals/{deal_id}/transport-documents",
        json={"doc_type": "DO"},
        headers=user_headers,
    )
    assert created_do.status_code == 201

    # --- Шаг 10. ЭТрН на каждую выгрузку + эмуляция QR из Saby -----------
    generated = client.post(
        f"/api/deals/{deal_id}/transport-documents/generate-etrn",
        headers=user_headers,
    )
    assert generated.status_code == 200
    etrns = [d for d in generated.json() if d["doc_type"] == "ETRN"]
    assert len(etrns) == 2
    assert {d["route_point_id"] for d in etrns} == set(point_ids)
    gaps.append(
        "QR приходит только из Saby при создании документа: обновить QR "
        "после регистрации титулов через интерфейс нельзя (нет запроса к Saby)."
    )

    with Session(engine) as session:
        docs = session.exec(
            select(TransportDocument).where(
                TransportDocument.deal_id == deal_id,
                TransportDocument.doc_type == "ETRN",
            )
        ).all()
        for index, doc in enumerate(docs, start=1):
            doc.saby_qr_url = f"https://saby.example/qr/{index}"
            session.add(doc)
        session.commit()

    for etrn in etrns:
        qr = client.get(
            f"/api/transport-documents/{etrn['id']}/qr", headers=user_headers
        )
        assert qr.status_code == 200 and qr.json()["available"] is True
        sent = client.post(
            f"/api/transport-documents/{etrn['id']}/send-to-saby",
            headers=user_headers,
        )
        assert sent.status_code == 200
        assert sent.json()["status"] == "sent_to_saby"
    gaps.append(
        "«Отправить в Saby» — локальная заглушка: реального создания "
        "документа в Saby нет (receive-only), ответ Saby эмулируется."
    )

    # Гейт «Завершено»: пока документы не приняты в Saby — завершить нельзя,
    # даже при полностью заполненных полях.
    statuses_early = client.get("/api/statuses", headers=user_headers).json()
    complete_id = next(
        s["id"] for s in statuses_early if s.get("code") == "complete"
    )
    blocked = client.patch(
        f"/api/deals/{deal_id}",
        json={"status_id": complete_id},
        headers=user_headers,
    )
    assert blocked.status_code == 400, blocked.text
    assert "Saby" in blocked.json()["detail"]

    # Остальные документы: реальная отправка создаёт их черновиками в Saby
    # (подпись УКЭП недоступна приложению) — это успешный 200 с сообщением
    # о черновике; затем «подписание в Saby» эмулируем обновлением из Saby.
    for doc in _transport_docs(client, user_headers, deal_id):
        if doc["status"] == "sent_to_saby":
            continue
        attempt = client.post(
            f"/api/transport-documents/{doc['id']}/send-to-saby",
            headers=user_headers,
        )
        assert attempt.status_code == 200, (doc["doc_type"], attempt.text)
        assert "черновиком" in attempt.json()["send_message"]
        refreshed = client.post(
            f"/api/transport-documents/{doc['id']}/refresh-saby",
            headers=user_headers,
        )
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["status"] == "sent_to_saby"

    # --- Шаг 11. Воркфлоу статусов до завершения ---------------------------
    gaps.append(
        "Подтверждение перевозчиком/клиентом фиксируется только ручной "
        "сменой статуса менеджером: отдельного действия «контрагент подтвердил» "
        "и события от контрагента в карточке заказа нет."
    )
    checklist = client.get(
        f"/api/deals/{deal_id}/checklist", headers=user_headers
    ).json()
    assert checklist["missing"] == [], checklist["missing"]

    statuses = client.get("/api/statuses", headers=user_headers).json()
    by_code = {s["code"]: s["id"] for s in statuses if s.get("code")}
    for code in (
        "expeditor_docs",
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
    gaps.append(
        "Гейт «Завершено» теперь требует принятые в Saby документы по каждому "
        "типу и каждой точке выгрузки, но «принят» — локальный статус "
        "sent_to_saby заглушки, а не реальное подтверждение ГИС ЭПД/Saby."
    )

    # --- Шаг 12. История целиком -------------------------------------------
    timeline = client.get(
        f"/api/deals/{deal_id}/timeline-events", headers=user_headers
    ).json()
    titles = " | ".join(event["title"] for event in timeline)
    assert "Создан заказ" in titles or "из заявки Saby" in titles
    assert "Изменено поле" in titles
    assert "машина из автопарка" in titles.lower() or "автопа" in titles.lower()

    print("\n=== ПРОБЕЛЫ, НАЙДЕННЫЕ СИМУЛЯЦИЕЙ ===")
    for gap in gaps:
        print("ПРОБЕЛ:", gap)
    print(f"Итого событий в истории: {len(timeline)}")
