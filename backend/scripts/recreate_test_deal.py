"""Создать новую тестовую сделку из документов сделки «вот и на 123».

Использование (из каталога backend):

    .venv\\Scripts\\python.exe scripts\\recreate_test_deal.py

Скрипт:
1. Создаёт/использует служебного пользователя computer@example.com.
2. Придумывает новое название: «вот и на 123» -> «вот и на 1234» -> ...
3. Копирует все документы исходной сделки в новую, распределяя их:
   СТС -> «Транспорт», паспорта и водительские удостоверения -> «Водители».
4. Проверяет распознанные поля, объединение записей водителя и транспорта, чек-лист.

Для работы нужны запущенный backend и заданный DEEPSEEK_API_KEY.
"""

import json
import re
import sys
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000/api"
BACKEND_ROOT = Path(__file__).resolve().parents[1]
TITLE_STATE = Path(__file__).with_name(".recreate_test_deal_title.json")

COMPUTER_EMAIL = "computer@example.com"
COMPUTER_PASSWORD = "computer123"
SOURCE_TITLE = "вот и на 123"


def request(
    method: str,
    path: str,
    token: str | None = None,
    payload: dict | None = None,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, object]:
    """Выполнить API-запрос и вернуть статус и разобранный ответ."""
    all_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        all_headers["Content-Type"] = "application/json"
    if token:
        all_headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(BASE + path, data=data, headers=all_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8")
        try:
            body = json.loads(body)
        except json.JSONDecodeError:
            pass
        return error.code, body


def ensure_computer_user() -> str:
    """Зарегистрировать служебного пользователя, если его ещё нет, и войти."""
    status, _ = request(
        "POST",
        "/auth/register",
        payload={"email": COMPUTER_EMAIL, "password": COMPUTER_PASSWORD},
    )
    if status not in {201, 400}:
        raise RuntimeError(f"Не удалось создать пользователя: {status}")

    status, data = request(
        "POST",
        "/auth/login",
        payload={"email": COMPUTER_EMAIL, "password": COMPUTER_PASSWORD},
    )
    if status != 200:
        raise RuntimeError(f"Не удалось войти: {status} {data}")
    return data["access_token"]


def next_title(deals: list[dict]) -> str:
    """Продлить числовой суффикс: 123 -> 1234 -> 12345 ...

    Используем ещё и файл состояния: если предыдущую сделку удалили,
    нумерация всё равно продолжается, а не начинается заново.
    """
    suffixes = [
        match.group(1)
        for deal in deals
        if (match := re.fullmatch(r"вот и на (\d+)", deal["title"]))
    ]
    if TITLE_STATE.is_file():
        try:
            saved = json.loads(TITLE_STATE.read_text(encoding="utf-8")).get("title", "")
            if (match := re.fullmatch(r"вот и на (\d+)", saved)):
                suffixes.append(match.group(1))
        except (ValueError, OSError):
            pass
    if not suffixes:
        return "вот и на 1234"
    longest = max(suffixes, key=len)
    return f"вот и на {longest}{len(longest) + 1}"


def save_title(title: str) -> None:
    """Запомнить последний использованный заголовок."""
    TITLE_STATE.write_text(
        json.dumps({"title": title}, ensure_ascii=False), encoding="utf-8"
    )


def tab_for(filename: str) -> str:
    """Раздел по названию файла."""
    lowered = filename.casefold()
    if "стс" in lowered:
        return "vehicles"
    if "ву" in lowered or "водител" in lowered or "паспорт" in lowered:
        return "drivers"
    return "other"


def upload(token: str, deal_id: int, file_path: Path, tab: str) -> tuple[int, object]:
    """Загрузить один файл в выбранный раздел сделки."""
    boundary = uuid.uuid4().hex
    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="files"; filename="{file_path.name}"\r\n'.encode()
    )
    body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
    body.extend(file_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    query = urllib.parse.urlencode({"tab": tab})
    return request(
        "POST",
        f"/deals/{deal_id}/documents?{query}",
        token,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )


def ocr_values(fields: dict, tab_key: str) -> list[dict[str, str]]:
    """Показать только распознанные значения выбранного раздела."""
    tab = next(item for item in fields["tabs"] if item["key"] == tab_key)
    return [
        {
            field["key"]: field["value"]
            for field in row["values"]
            if field["source"] == "ocr" and field["value"]
        }
        for row in tab["rows"]
    ]


def main() -> int:
    token = ensure_computer_user()

    status, deals = request("GET", "/deals?mine=false&open=false", token)
    if status != 200:
        raise RuntimeError(f"Не удалось получить сделки: {status} {deals}")

    source = next((deal for deal in deals if deal["title"] == SOURCE_TITLE), None)
    if source is None:
        raise RuntimeError(f"Исходная сделка «{SOURCE_TITLE}» не найдена")

    title = next_title(deals)
    status, deal = request("POST", "/deals", token, {"title": title})
    if status != 201:
        raise RuntimeError(f"Не удалось создать сделку: {status} {deal}")
    deal_id = deal["id"]
    save_title(title)
    print(f"Создана сделка #{deal_id}: {title}")

    status, documents = request("GET", f"/deals/{source['id']}/documents", token)
    if status != 200:
        raise RuntimeError(f"Не удалось получить документы: {status} {documents}")

    uploaded: list[dict] = []
    for document in documents:
        file_path = BACKEND_ROOT / document["file_path"]
        if not file_path.is_file():
            print(f"ПРОПУСК (нет файла): {file_path}", file=sys.stderr)
            continue
        tab = tab_for(document["filename"])
        status, result = upload(token, deal_id, file_path, tab)
        if status != 201:
            raise RuntimeError(f"Ошибка загрузки {file_path.name}: {status} {result}")
        uploaded.extend(result)
        print(f"  {document['filename']} -> {tab}")

    status, fields = request("GET", f"/deals/{deal_id}/fields", token)
    if status != 200:
        raise RuntimeError(f"Не удалось получить поля: {status} {fields}")
    status, checklist = request("GET", f"/deals/{deal_id}/checklist", token)
    if status != 200:
        raise RuntimeError(f"Не удалось получить чек-лист: {status} {checklist}")

    print("\nРаспознанные поля «Транспорт»:")
    print(json.dumps(ocr_values(fields, "vehicles"), ensure_ascii=False, indent=2))
    print("\nРаспознанные поля «Водители»:")
    print(json.dumps(ocr_values(fields, "drivers"), ensure_ascii=False, indent=2))
    print("\nЧек-лист:")
    print(
        json.dumps(
            {"present": checklist["present"], "missing": checklist["missing"]},
            ensure_ascii=False,
            indent=2,
        )
    )

    pdf_without_text = [
        doc["filename"] for doc in uploaded if doc["filename"].lower().endswith(".pdf") and not doc["ocr_text"]
    ]
    print(f"\nPDF без распознанного текста: {pdf_without_text or 'нет'}")

    def values(rows: list[dict[str, str]], key: str) -> list[str]:
        return [row[key] for row in rows if row.get(key)]

    vehicles = ocr_values(fields, "vehicles")
    drivers = ocr_values(fields, "drivers")
    problems: list[str] = []
    plates = values(vehicles, "госномер")
    if not any(
        re.fullmatch(r"[А-ЯA-Z]\d{3}[А-ЯA-Z]{2}\d{2}", plate.replace(" ", ""))
        for plate in plates
    ):
        problems.append(f"госномер не нормализован: {plates}")
    if not values(vehicles, "марка"):
        problems.append("не заполнена марка в «Транспорт»")
    if not values(vehicles, "вин"):
        problems.append("не заполнен VIN в «Транспорт»")
    if not values(vehicles, "тип"):
        problems.append("не заполнен тип в «Транспорт»")
    if len(vehicles) != 2:
        problems.append(
            f"документы по транспорту не сведены в два ТС: {len(vehicles)}"
        )
    for index, vehicle in enumerate(vehicles, 1):
        if not any(
            vehicle.get(key)
            for key in ("вин", "госномер", "стс_машина", "стс_прицеп")
        ):
            problems.append(
                f"запись транспорта {index} без VIN, госномера или номера СТС"
            )
    if not values(drivers, "Водитель_фио"):
        problems.append("не заполнено ФИО водителя в «Водители»")
    if not values(drivers, "Водитель_инн"):
        problems.append("не заполнен ИНН/личный код водителя в «Водители»")
    if len(drivers) != 1:
        problems.append(
            f"документы одного водителя не сведены в одну запись: {len(drivers)}"
        )
    if drivers:
        driver = drivers[0]
        expected_name = "Косарев Максим Юрьевич"
        if driver.get("Водитель_фио") != expected_name:
            problems.append(
                f"ФИО не нормализовано: {driver.get('Водитель_фио')!r}"
            )
        if not driver.get("ву_серия_номер"):
            problems.append("не заполнено поле 'ву_серия_номер' у водителя")
        if not driver.get("паспорт_серия_номер"):
            problems.append("не заполнены серия и номер паспорта водителя")
    if "vehicles" not in checklist["present_keys"]:
        problems.append("раздел «Транспорт» не засчитан чек-листом")
    if "drivers" not in checklist["present_keys"]:
        problems.append("раздел «Водители» не засчитан чек-листом")
    if pdf_without_text:
        problems.append(f"PDF без распознанного текста: {pdf_without_text}")

    if problems:
        print("\nПРОБЛЕМЫ:")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    print("\nТЕСТ ПРОЙДЕН")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
