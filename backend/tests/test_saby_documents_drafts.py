"""Черновики Saby (исходящие документы) в списке «Документы Saby»."""

from app.services import saby_import
from saby_incoming import fetch_documents


def test_fetch_documents_requests_both_directions(monkeypatch):
    calls: list[dict] = []

    def fake_call(token, method, params, **kwargs):
        filt = params["Фильтр"]
        calls.append(filt)
        return {
            "Документ": [
                {
                    "Идентификатор": f"id-{filt['Направление']}",
                    "Номер": "1",
                    "Дата": "14.12.2026",
                    "Направление": filt["Направление"],
                    "Состояние": {"Название": "Документ редактируется"},
                }
            ]
        }

    monkeypatch.setattr("saby_incoming.call_saby_method", fake_call)
    docs = fetch_documents(
        "token",
        "01.01.2026",
        "31.12.2026",
        direction=("Входящий", "Исходящий"),
        document_types={"ConsignmentNote": "Транспортная накладная"},
    )

    assert [call["Направление"] for call in calls] == ["Входящий", "Исходящий"]
    assert [doc["id"] for doc in docs] == ["id-Входящий", "id-Исходящий"]
    assert [doc["direction"] for doc in docs] == ["Входящий", "Исходящий"]


def test_list_documents_includes_outgoing_drafts(monkeypatch, db_session):
    saby_import._mem_cache.clear()
    seen_directions: list[tuple[str, ...]] = []

    def fake_fetch(date_from, date_to, type_code=None, directions=("Входящий",)):
        seen_directions.append(tuple(directions))
        return [
            {
                "id": "incoming-1",
                "type": "ConsignmentNote",
                "type_name": "Транспортная накладная",
                "number": "10",
                "date": "20.12.2026",
                "state": "Доставлен",
                "name": "Транспортная накладная № 10",
                "party_name": "ООО Заказчик",
                "party_inn": "7700000000",
                "party_kpp": "",
                "direction": "Входящий",
                "regulation": "",
            },
            {
                "id": "draft-1",
                "type": "ConsignmentNote",
                "type_name": "Транспортная накладная",
                "number": "1",
                "date": "14.12.2026",
                "state": "Документ редактируется",
                "name": "Транспортная накладная № 1",
                "party_name": "ООО Перевозчик",
                "party_inn": "7700000001",
                "party_kpp": "",
                "direction": "Исходящий",
                "regulation": "",
            },
        ]

    monkeypatch.setattr(saby_import, "has_real_credentials", lambda: True)
    monkeypatch.setattr(saby_import, "_fetch_documents", fake_fetch)

    items = saby_import.list_documents(
        "01.12.2026", "31.12.2026", None, refresh=True, session=db_session
    )

    assert seen_directions == [("Входящий", "Исходящий")]
    by_id = {item["id"]: item for item in items}
    assert set(by_id) == {"incoming-1", "draft-1"}
    assert by_id["draft-1"]["direction"] == "Исходящий"
    assert by_id["draft-1"]["state"] == "Документ редактируется"

    types = saby_import.list_document_types(
        "01.12.2026", "31.12.2026", refresh=False, session=db_session
    )
    counts = {item["code"]: item["documents_count"] for item in types}
    assert counts["ConsignmentNote"] == 2
