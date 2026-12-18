"""Настройки правил ошибок валидации (что считается ошибкой и когда).

Хранятся одним JSON-документом в AppSettings (key='validation_rules'):

    {
      "checks": {"format_inn": true, "empty_cargo": false, ...},
      "by_status": {"3": {"format_date": false}, ...}
    }

Проверка включена, если для текущего статуса нет переопределения,
а глобальное значение true (по умолчанию все проверки включены —
поведение как раньше, до появления настроек).
"""

from typing import Any, Optional

from sqlmodel import Session

from ..models import AppSettings

SETTINGS_KEY = "validation_rules"

# Все проверки включены по умолчанию (прежнее поведение системы).
DEFAULT_CHECKS: dict[str, bool] = {
    "format_inn": True,
    "format_phone": True,
    "format_bik": True,
    "format_account": True,
    "format_plate": True,
    "format_date": True,
    "empty_transportations": True,
    "empty_counterparties": True,
    "empty_drivers": True,
    "empty_vehicles": True,
    "empty_cargo": True,
    "empty_route": True,
    "empty_cost": True,
    "empty_events": True,
}


def default_data() -> dict[str, Any]:
    """Настройки по умолчанию: все проверки включены на всех статусах."""
    return {"checks": dict(DEFAULT_CHECKS), "by_status": {}}


def load_data(session: Session) -> dict[str, Any]:
    """Текущие настройки; отсутствующие проверки дополняются значениями по умолчанию."""
    row = session.get(AppSettings, SETTINGS_KEY)
    data = default_data()
    if row is not None and isinstance(row.data, dict):
        checks = row.data.get("checks")
        if isinstance(checks, dict):
            for key in DEFAULT_CHECKS:
                if key in checks:
                    data["checks"][key] = bool(checks[key])
        by_status = row.data.get("by_status")
        if isinstance(by_status, dict):
            cleaned: dict[str, Any] = {}
            for status_key, overrides in by_status.items():
                if isinstance(overrides, dict):
                    cleaned[str(status_key)] = {
                        key: bool(value)
                        for key, value in overrides.items()
                        if key in DEFAULT_CHECKS
                    }
            data["by_status"] = cleaned
    return data


def save_data(session: Session, data: dict[str, Any]) -> dict[str, Any]:
    """Сохранить настройки (только известные ключи проверок)."""
    cleaned = load_data(session)
    checks = data.get("checks") if isinstance(data, dict) else None
    if isinstance(checks, dict):
        for key in DEFAULT_CHECKS:
            if key in checks:
                cleaned["checks"][key] = bool(checks[key])
    by_status = data.get("by_status") if isinstance(data, dict) else None
    if isinstance(by_status, dict):
        cleaned_by_status: dict[str, Any] = {}
        for status_key, overrides in by_status.items():
            if isinstance(overrides, dict):
                cleaned_by_status[str(status_key)] = {
                    key: bool(value)
                    for key, value in overrides.items()
                    if key in DEFAULT_CHECKS
                }
        cleaned["by_status"] = cleaned_by_status
    row = session.get(AppSettings, SETTINGS_KEY)
    if row is None:
        row = AppSettings(key=SETTINGS_KEY, data=cleaned)
    else:
        row.data = cleaned
    session.add(row)
    session.commit()
    session.refresh(row)
    return cleaned


def is_enabled(
    data: dict[str, Any],
    check_key: str,
    status_id: Optional[int] = None,
) -> bool:
    """Включена ли проверка для статуса (переопределение статуса важнее глобальной)."""
    if status_id is not None:
        overrides = (data.get("by_status") or {}).get(str(status_id))
        if isinstance(overrides, dict) and check_key in overrides:
            return bool(overrides[check_key])
    return bool((data.get("checks") or {}).get(check_key, True))
