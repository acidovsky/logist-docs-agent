"""Обновление документов из Saby (ход подписания) и конфликты импорта."""

import pytest
from sqlmodel import Session

from app.models import TransportDocument
from app.services import saby_import
from conftest import USER_EMAIL, engine


@pytest.fixture()
def fake_app(monkeypatch):
    """Эмулируемая заявка Saby с изменяемыми реквизитами."""
    items = [
        {
            "id": "saby-app-1",
            "type": "TransportOrder",
            "type_name": "Заказ на перевозку",
            "number": "777",
            "date": "01.12.2026",
            "state": "Новый",
            "name": "Заявка",
            "party_name": "ООО Клиент",
            "party_inn": "7701234567",
            "party_kpp": "770101001",
            "direction": "Входящий",
            "regulation": "",
        }
    ]
    monkeypatch.setattr(
        saby_import,
        "_load_documents",
        lambda period, code=None, directions=("Входящий",): [
            item
            for item in items
            if (code is None or item["type"] == code)
            and (not item.get("direction") or item["direction"] in directions)
        ],
    )
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    monkeypatch.setattr(saby_import, "get_saby_token", lambda use_mock=False: "tok")
    monkeypatch.setattr(
        saby_import,
        "enrich_party",
        lambda token, party: {**party, "kind": "ЮЛ"},
    )
    return items


def _import(client, headers):
    response = client.post(
        "/api/deals/import-saby-applications", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _find_deal(client, headers) -> dict:
    deals = client.get("/api/deals?mine=false&open=false", headers=headers).json()
    return next(d for d in deals if d.get("saby_doc_id") == "saby-app-1")


def _assign_to_me(client, admin_headers, user_headers, deal) -> dict:
    assignable = client.get("/api/users/assignable", headers=admin_headers).json()
    me = next(u for u in assignable if u["email"] == USER_EMAIL)
    patched = client.patch(
        f"/api/deals/{deal['id']}",
        json={"assigned_to_id": me["id"]},
        headers=user_headers,
    )
    assert patched.status_code == 200, patched.text
    return patched.json()


def test_refresh_document_progress_and_auto_status(
    client, user_headers, monkeypatch
):
    """Обновление из Saby: статус, одноразовые события хода, автостатус."""
    created = client.post(
        "/api/deals", json={"title": "TEST refresh"}, headers=user_headers
    )
    assert created.status_code == 201
    deal = created.json()

    statuses = client.get("/api/statuses", headers=user_headers).json()
    invited_id = next(s["id"] for s in statuses if s.get("code") == "carrier_invited")
    moved = client.patch(
        f"/api/deals/{deal['id']}", json={"status_id": invited_id}, headers=user_headers
    )
    assert moved.status_code == 200

    with Session(engine) as session:
        doc = TransportDocument(
            deal_id=deal["id"],
            doc_type="EZZ",
            status="created",
            number="ЭЗЗ-9",
            saby_doc_id="saby-doc-9",
            payload={},
        )
        session.add(doc)
        session.commit()
        session.refresh(doc)
        doc_id = doc.id

    monkeypatch.setattr(
        saby_import,
        "get_document_detail",
        lambda document_id, refresh=False, session=None: {
            "state": "Утверждён",
            "raw": {
                "Событие": [
                    {
                        "Название": "Заявка подтверждена перевозчиком",
                        "Действие": {"Название": "Подтверждено"},
                        "Состояние": {"Название": "Утверждён"},
                        "ДатаВремя": "02.12.2026 10:00",
                        "Исполнитель": {"Фамилия": "Иванов", "Имя": "И."},
                        "Комментарий": "",
                    },
                    {
                        "Название": "ГИС ЭПД",
                        "Действие": {},
                        "Состояние": {},
                        "ДатаВремя": "02.12.2026 09:00",
                    },
                ]
            },
        },
    )

    refreshed = client.post(
        f"/api/transport-documents/{doc_id}/refresh-saby", headers=user_headers
    )
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["status"] == "sent_to_saby"
    assert body["new_events"] == 1
    assert body["auto_moved_to"] == "carrier_confirmed"

    deal_now = client.get(f"/api/deals/{deal['id']}", headers=user_headers).json()
    assert deal_now["status_code"] == "carrier_confirmed"

    timeline = client.get(
        f"/api/deals/{deal['id']}/timeline-events", headers=user_headers
    ).json()
    progress = [e for e in timeline if e["event_type"] == "saby_progress"]
    assert progress and any("Подтверждено" in e["title"] for e in progress)

    again = client.post(
        f"/api/transport-documents/{doc_id}/refresh-saby", headers=user_headers
    )
    assert again.status_code == 200
    assert again.json()["new_events"] == 0


def test_import_conflict_and_resolution(
    client, admin_headers, user_headers, fake_app
):
    """Расхождение Saby vs заказ — конфликт-ошибка, пользователь выбирает сам."""
    assert _import(client, user_headers)["created"] == 1
    deal = _find_deal(client, user_headers)
    _assign_to_me(client, admin_headers, user_headers, deal)

    fake_app[0]["party_name"] = "ООО Клиент Новый"
    repeated = _import(client, user_headers)
    assert repeated["created"] == 0
    assert repeated["conflicts"] >= 1

    errors = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    conflict = next(e for e in errors if e["field_key"] == "контрагент_название")
    assert "ООО Клиент Новый" in conflict["message"]

    # Оставляем наше значение: конфликт закрыт, поле не изменилось.
    resolved = client.post(
        f"/api/deals/{deal['id']}/sync-conflicts/resolve",
        json={"field_key": "контрагент_название", "choice": "keep"},
        headers=user_headers,
    )
    assert resolved.status_code == 200, resolved.text
    errors_after = client.get(
        f"/api/deals/{deal['id']}/sync-errors", headers=user_headers
    ).json()
    assert all(e["field_key"] != "контрагент_название" for e in errors_after)

    # Новое расхождение — принимаем значение из Saby.
    fake_app[0]["party_name"] = "ООО Клиент Третий"
    assert _import(client, user_headers)["conflicts"] >= 1
    resolved_saby = client.post(
        f"/api/deals/{deal['id']}/sync-conflicts/resolve",
        json={"field_key": "контрагент_название", "choice": "saby"},
        headers=user_headers,
    )
    assert resolved_saby.status_code == 200, resolved_saby.text
    assert resolved_saby.json()["applied_value"] == "ООО Клиент Третий"

    fields = client.get(
        f"/api/deals/{deal['id']}/fields", headers=user_headers
    ).json()
    counterparties = next(
        tab for tab in fields["tabs"] if tab["key"] == "counterparties"
    )
    names = [
        value["value"]
        for row in counterparties["rows"]
        for value in row["values"]
        if value["key"] == "контрагент_название" and value["value"]
    ]
    assert "ООО Клиент Третий" in names
