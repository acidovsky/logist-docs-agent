"""Импорт контрагентов из входящих документов Saby в поля сделки.

Модули saby_client и saby_incoming лежат в корне репозитория, поэтому
добавляем корень в sys.path: backend запускается из каталога backend.
"""

from __future__ import annotations

import datetime as dt
import sys
import time
from pathlib import Path
from typing import Any

from sqlmodel import Session

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from saby_client import SabyError, get_saby_token, has_real_credentials  # noqa: E402
from saby_incoming import collect_counterparties, default_period  # noqa: E402

from . import deal_fields  # noqa: E402

TAB_KEY = "counterparties"
CACHE_TTL_SECONDS = 15 * 60
_cache: dict[str, Any] = {"key": None, "at": 0.0, "items": []}


def parse_period(date_from: str | None, date_to: str | None) -> tuple[str, str]:
    """Проверить и вернуть период в формате Saby (ДД.ММ.ГГГГ)."""
    fallback_from, fallback_to = default_period()
    values = (date_from or fallback_from, date_to or fallback_to)
    for value in values:
        try:
            dt.datetime.strptime(value, "%d.%m.%Y")
        except ValueError as exc:
            raise ValueError("Даты должны быть в формате ДД.ММ.ГГГГ") from exc
    return values


def list_counterparties(
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Получить контрагентов входящих документов с коротким кэшем."""
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")

    period = parse_period(date_from, date_to)
    key = "|".join(period)
    fresh = (
        not refresh
        and _cache["key"] == key
        and time.monotonic() - _cache["at"] < CACHE_TTL_SECONDS
    )
    if fresh:
        return _cache["items"]

    token = get_saby_token(use_mock=False)
    items = collect_counterparties(token, period[0], period[1], enrich=True)
    _cache.update({"key": key, "at": time.monotonic(), "items": items})
    return items


def to_deal_row(party: dict[str, Any]) -> dict[str, str]:
    """Преобразовать данные Saby в значения полей вкладки «Контрагенты»."""
    kind = party.get("kind") or ""
    name = party.get("name") or ""
    full_name = party.get("full_name") or ""
    # Для ИП и физлиц ФИО хранится отдельно от названия организации.
    is_company = kind == "ЮЛ" or bool(party.get("kpp"))
    return {
        "контрагент_тип_лица": kind,
        "контрагент_название": name or full_name if is_company else "",
        "контрагент_фио": "" if is_company else (full_name or name),
        "контрагент_инн": party.get("inn") or "",
        "контрагент_кпп": party.get("kpp") or "",
        "контрагент_адрес": party.get("address") or "",
        "контрагент_телефон": party.get("phone") or "",
    }


def import_to_deal(
    session: Session,
    deal_id: int,
    inns: list[str],
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
) -> int:
    """Добавить выбранных контрагентов в сделку, вернуть число записей."""
    wanted = {str(inn).strip() for inn in inns if str(inn).strip()}
    if not wanted:
        return 0

    candidates = list_counterparties(date_from, date_to, refresh)
    rows = [to_deal_row(party) for party in candidates if party.get("inn") in wanted]
    if not rows:
        return 0
    return deal_fields.merge_external_rows(session, deal_id, TAB_KEY, rows)
