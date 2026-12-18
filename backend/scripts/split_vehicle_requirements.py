"""Перенести требования к транспорту из «Назначенного транспорта» в отдельную вкладку.

Запуск (из каталога backend):

    .venv\\Scripts\\python.exe scripts\\split_vehicle_requirements.py [--dry-run]

Правило: строка вкладки vehicles без госномера/VIN/марки/СТС, но с типом,
типом кузова, грузоподъёмностью или объёмом — это требование из заявки
(раньше импорт Saby писал его в «Транспорт»). Такие строки переносятся
в вкладку vehicle_requirements. Строки с госномером/VIN остаются
фактически назначенным транспортом. Идемпотентно: повторный запуск
ничего не переносит.
"""

import copy
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from sqlmodel import Session, select  # noqa: E402

from app.database import engine  # noqa: E402
from app.models import DealFields  # noqa: E402

IDENTITY_KEYS = ("госномер", "вин", "марка", "стс_машина")
REQUIREMENT_KEYS = ("id_трн", "тип", "тип_тс", "грузоподъемность", "объем_кузова")


def _value(row: dict, key: str) -> str:
    entry = (row.get("values") or {}).get(key)
    if isinstance(entry, dict):
        value = entry.get("value")
        return value.strip() if isinstance(value, str) else ""
    return entry.strip() if isinstance(entry, str) else ""


def _is_requirement(row: dict) -> bool:
    return (not any(_value(row, key) for key in IDENTITY_KEYS)) and any(
        _value(row, key) for key in REQUIREMENT_KEYS if key != "id_трн"
    )


def _requirement_row(row: dict) -> dict:
    """Оставить в перенесённой строке только поля требования."""
    cleaned = copy.deepcopy(row)
    values = cleaned.get("values") or {}
    cleaned["values"] = {
        key: entry for key, entry in values.items() if key in REQUIREMENT_KEYS
    }
    return cleaned


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    moved_total = 0
    changed_deals = 0
    with Session(engine) as session:
        records = session.exec(select(DealFields)).all()
        for record in records:
            rows = copy.deepcopy(record.rows or {})
            tabs = rows.get("tabs") or {}
            vehicles = tabs.get("vehicles") or []
            if not isinstance(vehicles, list) or not vehicles:
                continue
            kept = [row for row in vehicles if not _is_requirement(row)]
            moved = [row for row in vehicles if _is_requirement(row)]
            if not moved:
                continue
            changed_deals += 1
            moved_total += len(moved)
            print(
                f"deal {record.deal_id}: перенесено требований — {len(moved)}"
            )
            if dry_run:
                continue
            tabs["vehicles"] = kept
            requirements = tabs.get("vehicle_requirements") or []
            requirements.extend(_requirement_row(row) for row in moved)
            tabs["vehicle_requirements"] = requirements
            rows["tabs"] = tabs
            record.rows = rows
            session.add(record)
        if not dry_run and changed_deals:
            session.commit()
    suffix = " (dry-run, ничего не записано)" if dry_run else ""
    print(
        f"Итого: заказов затронуто — {changed_deals}, "
        f"требований перенесено — {moved_total}{suffix}"
    )


if __name__ == "__main__":
    main()
