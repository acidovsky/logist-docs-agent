"""Формат даты и даты-времени в проверках полей (раздел «События»)."""

import pytest

from app.routers.deals import _format_problem_key, _is_valid_date_value
from app.services.saby_import import _parse_saby_date


@pytest.mark.parametrize(
    "value",
    [
        "01.12.2026",
        "2026-12-01",
        # Дата и время события: именно так «дата_время» лежит в заказах.
        "01.12.2026 10:00",
        "01.12.2026 10:00:45",
        "2026-12-01 10:00",
        "2026-12-01T10:00",
        "2026-12-01T10:00:45",
    ],
)
def test_valid_dates_and_datetimes(value):
    assert _is_valid_date_value(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "31.02.2026",
        "2026-13-01",
        "01.12.2026 25:00",
        "01.12.2026 10:60",
        "01.12.2026 10:00:60",
        "01/12/2026",
        "01.12",
        "abc",
    ],
)
def test_invalid_dates_and_datetimes(value):
    assert _is_valid_date_value(value) is False


@pytest.mark.parametrize(
    "value",
    [
        "01.12.2026",
        "01.12.2026 10:00:45",
        "01.12.2026 10:00",
        "2026-12-01",
        "2026-12-01T10:00:45",
        "2026-12-01T10:00",
        "2026-12-01 10:00:45",
    ],
)
def test_parse_saby_date_accepts_saby_variants(value):
    """Приём из Saby разбирает его даты — с секундами и без."""
    parsed = _parse_saby_date(value)
    assert parsed is not None
    assert (parsed.year, parsed.month, parsed.day) == (2026, 12, 1)


def test_event_datetime_is_not_a_format_problem():
    """Событие с временем не должно фейлить проверку формата даты."""
    assert _format_problem_key("дата_время", "01.12.2026 10:00") is None
    assert _format_problem_key("дата_время", "01.12.2026") is None
    assert _format_problem_key("дата_время", "01.12.2026 25:00") == "format_date"
    assert _format_problem_key("дата_погрузки", "30.02.2026") == "format_date"
