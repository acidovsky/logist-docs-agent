"""Проверки ЭТрН пересчитываются после правки полей: старые не висят."""

from app.models import SyncError
from tests.test_saby_send import _deal_with_counterparty


def _precheck(errors: list[dict]) -> dict[str, dict]:
    keys = {"наименование", "точка_загрузки", "точка_выгрузки", "контрагент_инн"}
    return {e["field_key"]: e for e in errors if e["field_key"] in keys}


def _patch(client, headers, deal_id, tab, row_id, key, value):
    response = client.patch(
        f"/api/deals/{deal_id}/fields/values",
        json={"tab": tab, "row_id": row_id, "field_key": key, "value": value},
        headers=headers,
    )
    assert response.status_code == 200, response.text


def test_etrn_precheck_updates_after_field_edits(client, user_headers):
    deal = _deal_with_counterparty(client, user_headers)
    deal_id = deal["id"]
    created = client.post(
        f"/api/deals/{deal_id}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    assert created.status_code == 201

    # Пока поля пустые — в вопросах есть предупреждения (не ошибки).
    errors = client.get(
        f"/api/deals/{deal_id}/sync-errors", headers=user_headers
    ).json()
    precheck = _precheck(errors)
    assert {"наименование", "точка_загрузки", "точка_выгрузки"} <= set(precheck)
    assert all(e["kind"] == "warning" for e in precheck.values())

    # Заполняем поля — старые предупреждения должны исчезнуть.
    fields = client.get(
        f"/api/deals/{deal_id}/fields", headers=user_headers
    ).json()
    cargo_row = next(t for t in fields["tabs"] if t["key"] == "cargo")["rows"][0]["id"]
    route_row = next(t for t in fields["tabs"] if t["key"] == "route")["rows"][0]["id"]
    for tab, row_id, key, value in (
        ("cargo", cargo_row, "наименование", "Трубы"),
        ("route", route_row, "точка_загрузки", "Москва"),
        ("route", route_row, "точка_выгрузки", "Казань"),
    ):
        _patch(client, user_headers, deal_id, tab, row_id, key, value)

    errors = client.get(
        f"/api/deals/{deal_id}/sync-errors", headers=user_headers
    ).json()
    assert _precheck(errors) == {}

    # Снимок данных ЭТрН тоже освежился — старые «Не заполнено» не висят.
    docs = client.get(
        f"/api/deals/{deal_id}/transport-documents", headers=user_headers
    ).json()
    payload = docs[0]["payload"]
    assert payload["cargo"]["наименование"] == "Трубы"
    assert payload["load_point"] == "Москва"
    assert payload["unload_point"] == "Казань"

    # Очистили поле обратно — предупреждение вернулось.
    _patch(client, user_headers, deal_id, "cargo", cargo_row, "наименование", "")
    errors = client.get(
        f"/api/deals/{deal_id}/sync-errors", headers=user_headers
    ).json()
    assert "наименование" in _precheck(errors)


def test_precheck_ignores_empty_placeholder_rows(client, user_headers):
    """Строка-заглушка (только id_трн) не перекрывает заполненные данные."""
    deal = _deal_with_counterparty(client, user_headers)
    deal_id = deal["id"]
    for tab, fields in (
        ("cargo", [("наименование", "Мебель")]),
        (
            "route",
            [("точка_загрузки", "Воронеж"), ("точка_выгрузки", "Семилуки")],
        ),
    ):
        created = client.post(
            f"/api/deals/{deal_id}/fields/rows",
            json={"tab": tab},
            headers=user_headers,
        )
        assert created.status_code == 200, created.text
        rows = next(t for t in created.json()["tabs"] if t["key"] == tab)["rows"]
        for key, value in fields:
            _patch(client, user_headers, deal_id, tab, rows[-1]["id"], key, value)

    created_doc = client.post(
        f"/api/deals/{deal_id}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    assert created_doc.status_code == 201
    errors = client.get(
        f"/api/deals/{deal_id}/sync-errors", headers=user_headers
    ).json()
    assert _precheck(errors) == {}
    docs = client.get(
        f"/api/deals/{deal_id}/transport-documents", headers=user_headers
    ).json()
    assert docs[0]["payload"]["cargo"]["наименование"] == "Мебель"
    assert docs[0]["payload"]["load_point"] == "Воронеж"
    assert docs[0]["payload"]["unload_point"] == "Семилуки"


def test_legacy_stale_error_resolved_on_read(client, user_headers, db_session):
    deal = _deal_with_counterparty(client, user_headers)
    deal_id = deal["id"]
    created = client.post(
        f"/api/deals/{deal_id}/transport-documents",
        json={"doc_type": "ETRN"},
        headers=user_headers,
    )
    doc_id = created.json()["id"]
    fields = client.get(
        f"/api/deals/{deal_id}/fields", headers=user_headers
    ).json()
    cargo_row = next(t for t in fields["tabs"] if t["key"] == "cargo")["rows"][0]["id"]
    _patch(client, user_headers, deal_id, "cargo", cargo_row, "наименование", "Трубы")

    # Старая блокирующая ошибка (kind=error) по уже заполненному полю.
    stale = SyncError(
        deal_id=deal_id,
        transport_document_id=doc_id,
        doc_type="ETRN",
        field_key="наименование",
        kind="error",
        message="Не заполнено наименование груза",
    )
    db_session.add(stale)
    db_session.commit()
    db_session.refresh(stale)
    stale_id = stale.id

    errors = client.get(
        f"/api/deals/{deal_id}/sync-errors", headers=user_headers
    ).json()
    assert "наименование" not in _precheck(errors)

    db_session.expire_all()
    assert db_session.get(SyncError, stale_id).resolved_at is not None
