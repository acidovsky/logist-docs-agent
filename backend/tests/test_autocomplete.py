"""Автодополнение полей заказа: списки, права доступа и сбор из Saby."""

from urllib.parse import quote

from app.services import saby_import

ETRN_XML = """<?xml version="1.0" encoding="utf-8"?>
<Документ xmlns="urn:test:etrn">
  <СодИнфГО>
    <ОпГруз НаимГруз="Кирпич" ВидТар="8A" СпУпак="Стрейч-пленка"
            СостГруз="Проверено"/>
    <СвТС Тип="Тент" ТипКузов="Тентованный" Марка="MAN"/>
  </СодИнфГО>
</Документ>
""".encode("utf-8")


def _suggestions(client, headers, field_key: str, q: str = "") -> list[str]:
    """Запросить подсказки (поле в пути кодируется как на фронтенде)."""
    response = client.get(
        f"/api/autocomplete/suggestions/{quote(field_key)}",
        params={"q": q},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_defaults_lists_and_suggestions(client, admin_headers, user_headers):
    """У всех шести полей есть стартовые значения; подсказки доступны всем."""
    forbidden = client.get("/api/autocomplete/lists", headers=user_headers)
    assert forbidden.status_code == 403

    response = client.get("/api/autocomplete/lists", headers=admin_headers)
    assert response.status_code == 200
    lists = response.json()
    assert {item["field_key"] for item in lists} == {
        "тип_тс",
        "тип_владения",
        "марка",
        "вид_тары",
        "способ_упаковки",
        "состояние_груза",
    }
    for item in lists:
        assert item["label"]
        assert item["values"], item["field_key"]
        assert all(value["source"] == "default" for value in item["values"])

    suggestions = _suggestions(client, user_headers, "вид_тары", "пал")
    assert suggestions == ["Паллет"]

    # Неизвестное поле — 404.
    missing = client.get(
        f"/api/autocomplete/suggestions/{quote('нет_такого')}",
        headers=user_headers,
    )
    assert missing.status_code == 404


def test_add_duplicate_delete_value(client, admin_headers, user_headers):
    """Ручное добавление без дублей, удаление только администратором."""
    created = client.post(
        "/api/autocomplete/values/марка",
        json={"value": "  Тестовая марка  "},
        headers=admin_headers,
    )
    assert created.status_code == 200
    value = created.json()
    assert value["value"] == "Тестовая марка"
    assert value["source"] == "manual"

    duplicate = client.post(
        "/api/autocomplete/values/марка",
        json={"value": "тестовая марка"},
        headers=admin_headers,
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == value["id"]

    assert "Тестовая марка" in _suggestions(
        client, user_headers, "марка", "тестовая"
    )

    # Пользователь не может добавлять и удалять значения.
    denied_add = client.post(
        "/api/autocomplete/values/марка",
        json={"value": "Нельзя"},
        headers=user_headers,
    )
    assert denied_add.status_code == 403
    denied_delete = client.delete(
        f"/api/autocomplete/values/{value['id']}", headers=user_headers
    )
    assert denied_delete.status_code == 403

    deleted = client.delete(
        f"/api/autocomplete/values/{value['id']}", headers=admin_headers
    )
    assert deleted.status_code == 204
    assert client.delete(
        f"/api/autocomplete/values/{value['id']}", headers=admin_headers
    ).status_code == 404

    empty = client.post(
        "/api/autocomplete/values/марка",
        json={"value": "   "},
        headers=admin_headers,
    )
    assert empty.status_code == 400
    unknown = client.post(
        "/api/autocomplete/values/нет_такого",
        json={"value": "X"},
        headers=admin_headers,
    )
    assert unknown.status_code == 400


def _deal_with_values(client, headers) -> None:
    """Создать заказ с заполненными маркой и видом тары."""
    created = client.post(
        "/api/deals", json={"title": "TEST autocomplete"}, headers=headers
    )
    assert created.status_code == 201
    deal = created.json()
    fields = client.get(
        f"/api/deals/{deal['id']}/fields", headers=headers
    ).json()

    def patch(tab_key: str, field_key: str, value: str) -> None:
        tab = next(item for item in fields["tabs"] if item["key"] == tab_key)
        row_id = tab["rows"][0]["id"]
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

    patch("vehicles", "марка", "СвояФура")
    patch("cargo", "вид_тары", "Короб Свой")


def test_sync_saby_collects_xml_and_local_values(
    client, admin_headers, db_session, monkeypatch
):
    """Синхронизация берёт значения из XML ЭТрН и локальных полей сделок."""
    _deal_with_values(client, admin_headers)

    manual = client.post(
        "/api/autocomplete/values/марка",
        json={"value": "Ручная марка"},
        headers=admin_headers,
    )
    assert manual.status_code == 200

    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    monkeypatch.setattr(
        saby_import,
        "list_documents",
        lambda *args, **kwargs: [{"id": "doc-1", "type": "ConsignmentNote"}],
    )
    monkeypatch.setattr(
        saby_import, "_download_forwarder_xml", lambda doc_id: ETRN_XML
    )

    response = client.post(
        "/api/autocomplete/sync-saby",
        json={
            "date_from": "01.01.2024",
            "date_to": "29.12.2026",
            "limit_documents": 5,
        },
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["saby_error"] is None
    assert result["documents_processed"] == 1
    assert result["created"]["вид_тары"] >= 1
    assert result["created"]["способ_упаковки"] >= 1
    assert result["created"]["состояние_груза"] >= 1
    assert result["created"]["тип_тс"] >= 1
    assert result["created"]["марка"] >= 1

    assert _suggestions(client, admin_headers, "вид_тары", "8a") == ["8A"]
    assert "Стрейч-пленка" in _suggestions(
        client, admin_headers, "способ_упаковки", "стрейч"
    )
    assert "Проверено" in _suggestions(
        client, admin_headers, "состояние_груза", "провер"
    )
    assert "Тент" in _suggestions(client, admin_headers, "тип_тс", "тен")

    # Локальные значения из сделки тоже попали в списки.
    assert "Короб Свой" in _suggestions(
        client, admin_headers, "вид_тары", "короб"
    )
    assert "СвояФура" in _suggestions(
        client, admin_headers, "марка", "своя"
    )
    # Ручное значение не потерялось и осталось manual.
    lists = client.get("/api/autocomplete/lists", headers=admin_headers).json()
    marks = next(item for item in lists if item["field_key"] == "марка")
    manual_row = next(
        value for value in marks["values"] if value["value"] == "Ручная марка"
    )
    assert manual_row["source"] == "manual"


def test_sync_without_saby_still_collects_local(
    client, admin_headers, db_session, monkeypatch
):
    """Без ключей Saby синхронизация не падает и сохраняет локальные значения."""
    _deal_with_values(client, admin_headers)
    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: False)

    response = client.post(
        "/api/autocomplete/sync-saby", json={}, headers=admin_headers
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["saby_error"]
    assert result["documents_processed"] == 0
    assert result["created"]["марка"] >= 1
    assert "СвояФура" in _suggestions(
        client, admin_headers, "марка", "своя"
    )
