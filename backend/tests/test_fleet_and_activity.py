"""Автопарк своего транспорта и журнал действий (история изменений)."""

from conftest import USER_EMAIL


def _create_deal(client, headers) -> dict:
    response = client.post(
        "/api/deals", json={"title": "TEST fleet/activity"}, headers=headers
    )
    assert response.status_code == 201
    return response.json()


def test_fleet_examples_when_empty(client, user_headers):
    """Пока в заказах нет машин, автопарк отдаёт примеры."""
    response = client.get("/api/deals/vehicles/fleet", headers=user_headers)
    assert response.status_code == 200
    fleet = response.json()
    assert fleet
    assert all(vehicle["example"] for vehicle in fleet)


def test_pick_vehicle_adds_without_duplicate(client, user_headers):
    """Выбор машины из автопарка добавляет её в заказ ровно один раз."""
    deal = _create_deal(client, user_headers)
    values = {
        "госномер": "А100АА 77",
        "марка": "TEST ГАЗель",
        "вин": "TESTVIN0000000001",
        "тип_тс": "Фургон",
    }
    payload = {"values": values}

    first = client.post(
        f"/api/deals/{deal['id']}/vehicles/from-fleet",
        json=payload,
        headers=user_headers,
    )
    assert first.status_code == 200
    picked = [v for v in first.json()["vehicles"] if v["in_deal"]]
    assert picked and picked[0]["row_id"]

    second = client.post(
        f"/api/deals/{deal['id']}/vehicles/from-fleet",
        json=payload,
        headers=user_headers,
    )
    assert second.status_code == 200

    fields = client.get(
        f"/api/deals/{deal['id']}/fields", headers=user_headers
    ).json()
    vehicles = next(tab for tab in fields["tabs"] if tab["key"] == "vehicles")
    plates = [
        value["value"]
        for row in vehicles["rows"]
        for value in row["values"]
        if value["key"] == "госномер" and value["value"]
    ]
    assert len(plates) == 1


def test_activity_log_records_user_actions(client, user_headers):
    """Создание заказа и правка поля попадают в историю с автором."""
    deal = _create_deal(client, user_headers)

    fields = client.get(
        f"/api/deals/{deal['id']}/fields", headers=user_headers
    ).json()
    vehicles = next(tab for tab in fields["tabs"] if tab["key"] == "vehicles")
    row_id = vehicles["rows"][0]["id"]
    patched = client.patch(
        f"/api/deals/{deal['id']}/fields/values",
        json={
            "tab": "vehicles",
            "row_id": row_id,
            "field_key": "госномер",
            "value": "В200ВВ 77",
        },
        headers=user_headers,
    )
    assert patched.status_code == 200

    timeline = client.get(
        f"/api/deals/{deal['id']}/timeline-events", headers=user_headers
    ).json()
    titles = [event["title"] for event in timeline]
    assert any("Создан заказ" in title for title in titles)
    assert any("Изменено поле" in title for title in titles)
    assert all(
        event["author_name"] == "Тестов Пользователь"
        for event in timeline
        if event["author_user_id"] is not None
    )
    assert USER_EMAIL
