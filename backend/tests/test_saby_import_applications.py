"""Импорт заявок из Saby как новых заказов (без назначенного, бейджик NEW)."""

import pytest

from app.services import saby_import


@pytest.fixture()
def fake_saby(monkeypatch):
    """Подменить загрузку документов Saby одной фейковой заявкой."""
    items = [
        {
            "id": "saby-doc-1",
            "type": "TransportOrder",
            "type_name": "Заказ на перевозку",
            "number": "101",
            "date": "01.12.2026",
            "state": "Новый",
            "name": "Заявка на перевозку",
            "party_name": "ООО Тест",
            "party_inn": "1234567890",
            "party_kpp": "123456789",
            "direction": "Входящий",
            "regulation": "",
        }
    ]
    monkeypatch.setattr(
        saby_import,
        "_load_documents",
        lambda period, code=None, directions=("Входящий",): list(items),
    )
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    monkeypatch.setattr(saby_import, "get_saby_token", lambda use_mock=False: "tok")
    monkeypatch.setattr(
        saby_import,
        "enrich_party",
        lambda token, party: {**party, "kind": "ЮЛ"},
    )
    return items


def _import(client, headers) -> dict:
    response = client.post(
        "/api/deals/import-saby-applications", headers=headers
    )
    assert response.status_code == 200
    return response.json()


def _find_deal(client, headers, saby_doc_id: str) -> dict:
    deals = client.get(
        "/api/deals?mine=false&open=false", headers=headers
    ).json()
    return next(deal for deal in deals if deal.get("saby_doc_id") == saby_doc_id)


def test_import_creates_unassigned_deal_with_new_badge(
    client, user_headers, fake_saby
):
    """Новая заявка Saby становится заказом NEW без назначенного."""
    result = _import(client, user_headers)
    assert result["created"] == 1

    deal = _find_deal(client, user_headers, "saby-doc-1")
    assert deal["source"] == "saby"
    assert deal["is_new"] is True
    assert deal["assigned_to_id"] is None
    assert deal["owner_email"] == "saby@system.local"
    assert "101" in deal["title"]

    # Контрагент заявки заполнился автоматически в разделе «Контрагенты».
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
    assert names == ["ООО Тест"]


def test_import_is_idempotent(client, user_headers, fake_saby):
    """Повторное обновление дубли не создаёт."""
    assert _import(client, user_headers)["created"] == 1
    second = _import(client, user_headers)
    assert second["created"] == 0
    assert second["skipped"] == 1


def test_assigning_clears_new_badge(client, admin_headers, user_headers, fake_saby):
    """Назначение сотруднику снимает NEW; обычный пользователь может назначить."""
    _import(client, user_headers)
    deal = _find_deal(client, user_headers, "saby-doc-1")

    assignable = client.get(
        "/api/users/assignable", headers=admin_headers
    ).json()
    assignee = next(u for u in assignable if u["email"] == "user@test.local")
    # Системный пользователь Saby не должен предлагаться к назначению.
    assert all(u["email"] != "saby@system.local" for u in assignable)

    patched = client.patch(
        f"/api/deals/{deal['id']}",
        json={"assigned_to_id": assignee["id"]},
        headers=user_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["is_new"] is False
