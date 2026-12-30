"""Проверка консистентности полей: реестр проверок с условиями и статистикой.

Читает карту «папка -> сделка» (.reload_test_data_run.json), запрашивает у
backend поля и документы каждой сделки и проверяет условия:
  - паспорт загружен -> серия/номер паспорта заполнены и в формате;
  - ВУ загружено -> серия/номер ВУ заполнены и в формате;
  - СТС загружен -> транспорт заполнен, а грузоподъёмность = полная масса −
    снаряжённая (в тоннах);
  - карточка/данные водителя -> телефон найден и нормального формата;
  - форматы дат, ИНН, КПП, ОГРН, госномеров, VIN, номеров СТС;
  - одно значение не дублируется в несвязанных полях и разных записях;
  - документы типов Паспорт/ВУ/СТС попали в раздел (tab_key).

Для сравнения «до/после» можно указать --range 19-31 (старые тестовые
сделки) или взять новые сделки из файла прогона.

Запуск (из каталога backend):
    .venv\\Scripts\\python.exe scripts\\check_test_data_consistency.py
    .venv\\Scripts\\python.exe scripts\\check_test_data_consistency.py --range 19-31
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.field_extractor import _sts_capacity  # noqa: E402

BASE = "http://localhost:8000/api"
RESULT_PATH = Path(__file__).with_name(".reload_test_data_run.json")
REPORT_PATH = Path(__file__).with_name(".consistency_report.json")
COMPUTER_EMAIL = "computer@example.com"
COMPUTER_PASSWORD = "computer123"

PASSPORT_RE = re.compile(r"^\d{4} \d{6}$")
DL_RE = re.compile(r"^\d{2} \d{2} \d{6}$")
PLATE_RE = re.compile(r"^[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}$")
TRAILER_PLATE_RE = re.compile(r"^[АВЕКМНОРСТУХ]{2}\d{4}\d{2,3}$")
VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

# (id, условие проверки)
CHECKS: list[tuple[str, str]] = [
    (
        "passport_present",
        "Загружен паспорт (тип «Паспорт» или имя файла содержит «паспорт») "
        "→ у водителя заполнены серия и номер паспорта",
    ),
    (
        "passport_format",
        "Серия и номер паспорта — формат «1234 567890» (10 цифр)",
    ),
    (
        "dl_present",
        "Загружено ВУ → у водителя заполнены серия и номер ВУ",
    ),
    (
        "dl_format",
        "Серия и номер ВУ — формат «12 34 567890»",
    ),
    (
        "sts_present",
        "Загружен СТС → в разделе «Транспорт» есть запись "
        "(номер СТС / VIN / госномер)",
    ),
    (
        "sts_capacity",
        "В OCR СТС есть полная и снаряжённая масса → грузоподъёмность ТС "
        "= разница в тоннах",
    ),
    (
        "driver_card_phone",
        "Загружена карточка/данные водителя → у водителя найден телефон "
        "(10–11 цифр)",
    ),
    (
        "driver_phone_format",
        "Телефоны водителей — только цифры, 10–11 знаков",
    ),
    (
        "driver_inn_format",
        "ИНН водителя — 10 или 12 цифр",
    ),
    (
        "dates_format",
        "Даты — формат ДД.ММ.ГГГГ и существующая дата",
    ),
    (
        "counterparty_ids",
        "Реквизиты контрагента: ИНН 10/12, КПП 9, ОГРН/ОГРНИП 13/15, "
        "телефон 10–11 цифр",
    ),
    (
        "plate_format",
        "Госномер — формат РФ (легковой/прицеп)",
    ),
    (
        "vin_format",
        "VIN — 17 символов, латиница/цифры без I/O/Q",
    ),
    (
        "sts_number_format",
        "Номер СТС (стс_машина / стс_прицеп) — 9–11 цифр",
    ),
    (
        "vehicle_brand_type",
        "При наличии СТС у ТС заполнены марка (не мусор) и тип",
    ),
    (
        "no_duplicates",
        "Одно значение не дублируется в несвязанных полях и разных записях "
        "(паспорт ≠ ВУ ≠ ИНН ≠ телефон ≠ СТС ≠ госномер ≠ VIN)",
    ),
    (
        "document_tab",
        "Документы типа Паспорт/ВУ/СТС попали в раздел (tab_key задан)",
    ),
]
CHECK_TITLES = dict(CHECKS)

# Поля-идентификаторы: одинаковое значение в разных полях — ошибка
# распознавания (кроме ИНН водителя-ИП и контрагента — это одно лицо).
ID_FIELDS = [
    ("drivers", "паспорт_серия_номер", "паспорт"),
    ("drivers", "ву_серия_номер", "ВУ"),
    ("drivers", "Водитель_инн", "ИНН водителя"),
    ("drivers", "Водитель_телефон", "телефон водителя"),
    ("vehicles", "стс_машина", "СТС (машина)"),
    ("vehicles", "стс_прицеп", "СТС (прицеп)"),
    ("vehicles", "вин", "VIN"),
    ("vehicles", "госномер", "госномер"),
    ("counterparties", "контрагент_инн", "ИНН контрагента"),
    ("counterparties", "контрагент_кпп", "КПП"),
    ("counterparties", "контрагент_огрн_огрнип", "ОГРН/ОГРНИП"),
    ("counterparties", "контрагент_телефон", "телефон контрагента"),
    ("transportations", "номер_трн", "номер ТРН"),
]
NON_DIGIT_FIELDS = {"вин", "госномер"}


def request(
    method: str,
    path: str,
    token: str | None = None,
    payload: dict | None = None,
    timeout: int = 180,
) -> tuple[int, object]:
    headers = {"Content-Type": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(body)
        except json.JSONDecodeError:
            pass
        return error.code, body


def login() -> str:
    status, data = request(
        "POST",
        "/auth/login",
        payload={"email": COMPUTER_EMAIL, "password": COMPUTER_PASSWORD},
    )
    if status != 200:
        raise RuntimeError(f"Не удалось войти: {status} {data}")
    return data["access_token"]


def digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def normalized_id(field_key: str, value: str) -> str:
    if field_key in NON_DIGIT_FIELDS:
        return re.sub(r"\s+", "", (value or "").upper())
    return digits(value)


def is_valid_date(value: str) -> bool:
    text = (value or "").strip()
    if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", text):
        return False
    try:
        parsed = dt.datetime.strptime(text, "%d.%m.%Y")
    except ValueError:
        return False
    return 1900 <= parsed.year <= 2100


def to_tons(value: str) -> float | None:
    text = (value or "").replace(",", ".").strip()
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return None
    number = float(match.group(0))
    if number > 200:  # значение в кг
        number /= 1000.0
    return number


def collect_fields(payload: dict) -> dict[str, list[dict[str, dict]]]:
    """Поля сделки по вкладкам: только заполненные значения."""
    result: dict[str, list[dict[str, dict]]] = {}
    for tab in payload.get("tabs", []):
        rows: list[dict[str, dict]] = []
        for row in tab.get("rows", []):
            values: dict[str, dict] = {}
            for field in row.get("values", []):
                value = (field.get("value") or "").strip()
                if value and field.get("source") not in (None, "empty", "system"):
                    values[field["key"]] = {
                        "value": value,
                        "source": field.get("source"),
                        "doc_id": field.get("source_document_id"),
                    }
            if values:
                rows.append(values)
        result[tab["key"]] = rows
    return result


class Audit:
    """Накопитель результатов проверок по одной сделке."""

    def __init__(self) -> None:
        self.checks: dict[str, dict] = {
            check_id: {
                "title": title,
                "total": 0,
                "passed": 0,
                "errors": [],
                "warnings": [],
                "skipped": 0,
            }
            for check_id, title in CHECKS
        }

    def add(
        self,
        check_id: str,
        ok: bool,
        detail: str = "",
        *,
        warning: bool = False,
    ) -> None:
        check = self.checks[check_id]
        check["total"] += 1
        if ok:
            check["passed"] += 1
        elif warning:
            check["warnings"].append(detail)
        else:
            check["errors"].append(detail)

    def skip(self, check_id: str, detail: str = "") -> None:
        check = self.checks[check_id]
        check["skipped"] += 1
        if detail:
            check["warnings"].append(detail)


def is_driver_card(filename: str) -> bool:
    """Имя файла похоже на карточку/данные водителя."""
    name = (filename or "").casefold()
    if "карточк" in name and "водител" in name:
        return True
    if "данные на водител" in name or "даныые водител" in name:
        return True
    if "водитель авто" in name:
        return True
    return "анкета" in name and "водител" in name


def audit_deal(token: str, folder: str, deal_id: int) -> dict:
    status, fields_payload = request("GET", f"/deals/{deal_id}/fields", token)
    if status != 200:
        return {"folder": folder, "deal_id": deal_id, "error": f"{status}", "audit": Audit()}
    status_docs, documents = request("GET", f"/deals/{deal_id}/documents", token)
    if status_docs != 200 or not isinstance(documents, list):
        documents = []
    fields = collect_fields(fields_payload)
    audit = Audit()
    drivers = fields.get("drivers", [])
    vehicles = fields.get("vehicles", [])
    counterparties = fields.get("counterparties", [])

    # ---- Документы: паспорт, ВУ, СТС, карточка водителя ----
    passport_docs = [
        d
        for d in documents
        if d.get("doc_type") == "Паспорт"
        or "паспорт" in (d.get("filename") or "").casefold()
    ]
    dl_docs = [
        d
        for d in documents
        if d.get("doc_type") == "ВУ" or "вод" in (d.get("filename") or "").casefold()
    ]
    # ВУ считаем по типу документа (иначе «водитель» в имени ловит анкеты).
    dl_type_docs = [d for d in documents if d.get("doc_type") == "ВУ"]
    sts_docs = [
        d
        for d in documents
        if d.get("doc_type") == "СТС" or "стс" in (d.get("filename") or "").casefold()
    ]

    if passport_docs:
        has_passport = any(
            row.get("паспорт_серия_номер", {}).get("value") for row in drivers
        )
        audit.add(
            "passport_present",
            has_passport,
            f"в сделке есть паспорт ({len(passport_docs)} док.), но серия/номер "
            "паспорта не заполнены ни у одного водителя",
        )
    if dl_type_docs:
        has_dl = any(row.get("ву_серия_номер", {}).get("value") for row in drivers)
        audit.add(
            "dl_present",
            has_dl,
            f"в сделке есть ВУ ({len(dl_type_docs)} док.), но серия/номер ВУ "
            "не заполнены ни у одного водителя",
        )
    if sts_docs:
        has_sts = any(
            row.get(key, {}).get("value")
            for row in vehicles
            for key in ("стс_машина", "стс_прицеп", "вин", "госномер")
        )
        audit.add(
            "sts_present",
            has_sts,
            f"в сделке есть СТС ({len(sts_docs)} док.), но транспорт не заполнен "
            "(нет номера СТС/VIN/госномера)",
        )

    card_docs = [d for d in documents if is_driver_card(d.get("filename") or "")]
    if card_docs:
        phone_ok = any(
            10 <= len(digits(row.get("Водитель_телефон", {}).get("value", ""))) <= 11
            for row in drivers
        )
        audit.add(
            "driver_card_phone",
            phone_ok,
            f"есть карточка/данные водителя ({', '.join(d.get('filename') or '' for d in card_docs[:2])}), "
            "но телефон водителя не найден/не в формате 10–11 цифр",
        )

    # ---- Форматы значений ----
    for row in drivers:
        passport = row.get("паспорт_серия_номер", {}).get("value", "")
        if passport:
            audit.add(
                "passport_format",
                bool(PASSPORT_RE.match(passport)),
                f"паспорт «{passport}» (ожидается 1234 567890)",
            )
        dl = row.get("ву_серия_номер", {}).get("value", "")
        if dl:
            audit.add(
                "dl_format",
                bool(DL_RE.match(dl)),
                f"ВУ «{dl}» (ожидается 12 34 567890)",
            )
        inn = row.get("Водитель_инн", {}).get("value", "")
        if inn:
            audit.add(
                "driver_inn_format",
                len(digits(inn)) in {10, 12},
                f"ИНН водителя «{inn}»",
            )
        phone = row.get("Водитель_телефон", {}).get("value", "")
        if phone:
            audit.add(
                "driver_phone_format",
                phone == digits(phone) and len(digits(phone)) in {10, 11},
                f"телефон водителя «{phone}» (нужны только цифры, 10–11 знаков)",
            )
        for key, entry in row.items():
            value = entry.get("value", "")
            if "дата" in key.casefold() and value:
                audit.add(
                    "dates_format",
                    is_valid_date(value),
                    f"{key} = «{value}»",
                )

    for row in vehicles:
        plate = row.get("госномер", {}).get("value", "")
        if plate:
            audit.add(
                "plate_format",
                bool(PLATE_RE.match(plate) or TRAILER_PLATE_RE.match(plate)),
                f"госномер «{plate}»",
            )
        vin = row.get("вин", {}).get("value", "")
        if vin:
            audit.add(
                "vin_format",
                len(vin) == 17 and bool(VIN_RE.match(vin.upper())),
                f"VIN «{vin}» (длина {len(vin)})",
                warning=len(vin) != 17 and bool(VIN_RE.match(vin.upper())),
            )
        for key in ("стс_машина", "стс_прицеп"):
            value = row.get(key, {}).get("value", "")
            if value:
                audit.add(
                    "sts_number_format",
                    9 <= len(digits(value)) <= 11,
                    f"{key} = «{value}»",
                )

    for row in counterparties:
        inn = row.get("контрагент_инн", {}).get("value", "")
        if inn:
            audit.add(
                "counterparty_ids",
                len(digits(inn)) in {10, 12},
                f"ИНН контрагента «{inn}»",
            )
        kpp = row.get("контрагент_кпп", {}).get("value", "")
        if kpp:
            audit.add(
                "counterparty_ids",
                len(digits(kpp)) == 9,
                f"КПП «{kpp}»",
            )
        ogrn = row.get("контрагент_огрн_огрнип", {}).get("value", "")
        if ogrn:
            audit.add(
                "counterparty_ids",
                len(digits(ogrn)) in {13, 15},
                f"ОГРН/ОГРНИП «{ogrn}»",
            )
        phone = row.get("контрагент_телефон", {}).get("value", "")
        if phone:
            audit.add(
                "counterparty_ids",
                10 <= len(digits(phone)) <= 11,
                f"телефон контрагента «{phone}»",
            )

    # ---- Марка/тип ТС при наличии СТС ----
    if sts_docs:
        for index, row in enumerate(vehicles, start=1):
            brand = row.get("марка", {}).get("value", "")
            vehicle_type = row.get("тип", {}).get("value", "") or row.get(
                "тип_тс", {}
            ).get("value", "")
            brand_clean = (brand or "").strip()
            # Цифровая марка/модель с бланка — норма (например, 28188-0000010),
            # но не длинный номер документа из 9+ цифр подряд.
            brand_ok = (
                len(brand_clean) >= 2
                and brand_clean.casefold() not in {"е", "e"}
                and bool(re.search(r"[A-Za-zА-Яа-яЁё0-9]", brand_clean))
                and not (brand_clean.isdigit() and len(brand_clean) >= 9)
            )
            if brand and not brand_ok:
                audit.add(
                    "vehicle_brand_type",
                    False,
                    f"ТС №{index}: марка «{brand}» — мусор",
                )
            elif not brand:
                audit.add(
                    "vehicle_brand_type",
                    False,
                    f"ТС №{index}: марка не заполнена (при наличии СТС)",
                )
            else:
                audit.add("vehicle_brand_type", True)
            if not (brand and vehicle_type):
                audit.add(
                    "vehicle_brand_type",
                    False,
                    f"ТС №{index}: не заполнен тип ТС",
                )
            else:
                audit.add("vehicle_brand_type", True)

    # ---- Грузоподъёмность из СТС ----
    for doc in sts_docs:
        filename = doc.get("filename") or ""
        ocr_text = doc.get("ocr_text") or ""
        expected = _sts_capacity(ocr_text)
        if not expected:
            if re.search(r"снаряж", ocr_text, re.IGNORECASE) and re.search(
                r"допустимая", ocr_text, re.IGNORECASE
            ):
                audit.skip(
                    "sts_capacity",
                    f"СТС «{filename}»: массы в OCR есть, но числа не распознаны",
                )
            continue
        capacities = [
            to_tons(row.get("грузоподъемность", {}).get("value", ""))
            for row in vehicles
        ]
        capacities = [value for value in capacities if value is not None]
        expected_value = float(expected)
        ok = any(abs(value - expected_value) < 0.011 for value in capacities)
        audit.add(
            "sts_capacity",
            ok,
            f"СТС «{filename}»: ожидается {expected} т "
            f"(полная − снаряжённая), в полях ТС: "
            f"{[row.get('грузоподъемность', {}).get('value') for row in vehicles]}",
        )

    # ---- Дубли значений в несвязанных полях / разных записях ----
    seen: dict[str, list[tuple[str, str]]] = {}
    for tab_key, field_key, label in ID_FIELDS:
        for row in fields.get(tab_key, []):
            value = row.get(field_key, {}).get("value", "")
            key = normalized_id(field_key, value)
            if len(key) < 6:
                continue
            seen.setdefault(key, []).append((label, value))
    duplicate_keys = 0
    for _key, items in seen.items():
        if len(items) < 2:
            continue
        duplicate_keys += 1
        labels = {label for label, _value in items}
        if len(labels) == 1:
            audit.add(
                "no_duplicates",
                False,
                f"{items[0][0]} «{items[0][1]}» встречается в разных записях "
                f"{len(items)} раз",
            )
        elif labels == {"ИНН водителя", "ИНН контрагента"}:
            audit.add(
                "no_duplicates",
                False,
                f"ИНН «{items[0][1]}» совпадает у водителя и контрагента "
                "(допустимо, если это одно лицо)",
                warning=True,
            )
        else:
            pairs = ", ".join(f"{label} «{value}»" for label, value in items)
            audit.add("no_duplicates", False, f"одинаковое значение: {pairs}")
    if duplicate_keys == 0:
        # Всё уникально: фиксируем один успешный случай на сделку.
        audit.add("no_duplicates", True)

    # ---- Документы Паспорт/ВУ/СТС должны быть разложены в раздел ----
    for doc in documents:
        if (doc.get("doc_type") or "") in {"Паспорт", "ВУ", "СТС"}:
            audit.add(
                "document_tab",
                bool(doc.get("tab_key")),
                f"документ «{doc.get('filename')}» ({doc.get('doc_type')}) "
                "не попал в раздел (tab_key пуст)",
            )

    return {
        "folder": folder,
        "deal_id": deal_id,
        "documents_count": len(documents),
        "docs_by_type": dict(Counter(d.get("doc_type") for d in documents)),
        "audit": audit,
    }


def summarize_report(results: list[dict]) -> dict:
    """Свести аудит по всем сделкам в таблицу по проверкам."""
    totals: dict[str, dict] = {
        check_id: {
            "title": title,
            "total": 0,
            "passed": 0,
            "errors": [],
            "warnings": [],
        }
        for check_id, title in CHECKS
    }
    for result in results:
        audit: Audit = result.get("audit") or Audit()
        for check_id, check in audit.checks.items():
            target = totals[check_id]
            target["total"] += check["total"]
            target["passed"] += check["passed"]
            target["errors"].extend(check["errors"])
            target["warnings"].extend(check["warnings"])
    return totals


def print_summary(totals: dict[str, dict], header: str) -> None:
    print(f"\n=== {header} ===")
    print(f"{'Проверка':<58} {'Всего':>6} {'OK':>5} {'Ошиб':>5} {'OK%':>5}")
    for check_id, _title in CHECKS:
        item = totals[check_id]
        errors = len(item["errors"])
        total = item["total"]
        percent = round(item["passed"] / total * 100, 1) if total else 0.0
        title = item["title"]
        if len(title) > 56:
            title = title[:55] + "…"
        print(f"{title:<58} {total:>6} {item['passed']:>5} {errors:>5} {percent:>5}")


def parse_range(value: str) -> list[tuple[str, int]]:
    result = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            result.extend((f"#{number}", number) for number in range(int(start), int(end) + 1))
        else:
            result.append((f"#{part}", int(part)))
    return result


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--range",
        default="",
        help="Проверить номера сделок вместо файла прогона: 19-31 или 55,56",
    )
    args = parser.parse_args()
    token = login()

    if args.range:
        pairs = parse_range(args.range)
        label = f"Сделки {args.range}"
    else:
        if not RESULT_PATH.is_file():
            raise RuntimeError(f"Нет файла прогона: {RESULT_PATH}")
        payload = json.loads(RESULT_PATH.read_text(encoding="utf-8"))
        folders = payload.get("folders", {})
        pairs = []
        for folder, info in sorted(
            folders.items(),
            key=lambda item: int("".join(ch for ch in item[0] if ch.isdigit()) or 0),
        ):
            if info.get("deal_id"):
                pairs.append((folder, info["deal_id"]))
        label = f"Новые сделки ({len(pairs)})"

    results: list[dict] = []
    for folder, deal_id in pairs:
        result = audit_deal(token, folder, deal_id)
        results.append(result)
        audit: Audit = result["audit"]
        total = sum(c["total"] for c in audit.checks.values())
        passed = sum(c["passed"] for c in audit.checks.values())
        errors = sum(len(c["errors"]) for c in audit.checks.values())
        warnings = sum(len(c["warnings"]) for c in audit.checks.values())
        percent = round(passed / total * 100, 1) if total else 0.0
        print(
            f"{folder:>5} / сделка #{deal_id:<4} док.: {result.get('documents_count', 0):<3} "
            f"проверок: {total:<4} OK: {passed:<4} ошибок: {errors:<3} "
            f"предупр.: {warnings:<3} консистентность: {percent}%"
        )
        for check_id, _title in CHECKS:
            check = audit.checks[check_id]
            for message in check["errors"]:
                print(f"    [ОШИБКА:{check_id}] {message}")
            for message in check["warnings"]:
                print(f"    [WARN:{check_id}] {message}")

    totals = summarize_report(results)
    print_summary(totals, label)

    payload_out = {
        "mode": "range" if args.range else "file",
        "label": label,
        "deals": [
            {
                "folder": item["folder"],
                "deal_id": item["deal_id"],
                "documents_count": item.get("documents_count", 0),
                "checks": item["audit"].checks,
            }
            for item in results
        ],
        "summary": totals,
    }
    out_path = (
        REPORT_PATH.with_name(".consistency_report_old.json")
        if args.range
        else REPORT_PATH
    )
    out_path.write_text(
        json.dumps(payload_out, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nОтчёт сохранён: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
