"""Правила ошибок валидации: хранение, права доступа и влияние на счётчики."""

from app.services.validation_settings import DEFAULT_CHECKS, is_enabled


def test_defaults_all_enabled(client, user_headers):
    """Без настроек все проверки включены (прежнее поведение)."""
    response = client.get("/api/admin/validation-settings", headers=user_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["checks"] == DEFAULT_CHECKS
    assert data["by_status"] == {}


def test_put_requires_admin(client, user_headers, admin_headers):
    """Менять правила может только администратор."""
    payload = {"checks": {"format_date": False}, "by_status": {}}
    forbidden = client.put(
        "/api/admin/validation-settings", json=payload, headers=user_headers
    )
    assert forbidden.status_code == 403

    saved = client.put(
        "/api/admin/validation-settings", json=payload, headers=admin_headers
    )
    assert saved.status_code == 200
    assert saved.json()["checks"]["format_date"] is False


def test_is_enabled_status_override_wins():
    """Переопределение статуса важнее глобального значения."""
    data = {
        "checks": {"format_date": True},
        "by_status": {"7": {"format_date": False}},
    }
    assert is_enabled(data, "format_date", status_id=7) is False
    assert is_enabled(data, "format_date", status_id=8) is True
    assert is_enabled(data, "format_plate", status_id=7) is True


def _deal_with_bad_plate(client, headers) -> dict:
    """Создать заказ и испортить госномер в разделе «Транспорт»."""
    created = client.post(
        "/api/deals", json={"title": "TEST problems"}, headers=headers
    )
    assert created.status_code == 201
    deal = created.json()

    fields = client.get(f"/api/deals/{deal['id']}/fields", headers=headers).json()
    vehicles = next(tab for tab in fields["tabs"] if tab["key"] == "vehicles")
    row_id = vehicles["rows"][0]["id"]
    patched = client.patch(
        f"/api/deals/{deal['id']}/fields/values",
        json={
            "tab": "vehicles",
            "row_id": row_id,
            "field_key": "госномер",
            "value": "123",
        },
        headers=headers,
    )
    assert patched.status_code == 200
    return deal


def _list_problems(client, headers, deal_id: int) -> dict:
    deals = client.get(
        "/api/deals?mine=false&open=false", headers=headers
    ).json()
    return next(deal for deal in deals if deal["id"] == deal_id)


def test_disabled_check_removes_problem_from_list(
    client, user_headers, admin_headers
):
    """Выключенная проверка перестаёт считаться ошибкой в списке заказов."""
    deal = _deal_with_bad_plate(client, user_headers)
    before = _list_problems(client, user_headers, deal["id"])
    assert before["format_problems_count"] >= 1
    assert before["first_problem_tab"] == "vehicles"

    saved = client.put(
        "/api/admin/validation-settings",
        json={"checks": {"format_plate": False}, "by_status": {}},
        headers=admin_headers,
    )
    assert saved.status_code == 200

    after = _list_problems(client, user_headers, deal["id"])
    assert after["format_problems_count"] == 0


def test_status_override_reenables_check(client, user_headers, admin_headers):
    """Переопределение статуса может обратно включить проверку только для него."""
    deal = _deal_with_bad_plate(client, user_headers)
    status_id = deal["status_id"]

    saved = client.put(
        "/api/admin/validation-settings",
        json={
            "checks": {"format_plate": False},
            "by_status": {str(status_id): {"format_plate": True}},
        },
        headers=admin_headers,
    )
    assert saved.status_code == 200

    after = _list_problems(client, user_headers, deal["id"])
    assert after["format_problems_count"] >= 1
