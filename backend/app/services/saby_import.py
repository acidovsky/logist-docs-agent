"""Импорт контрагентов из входящих документов Saby в поля сделки.

Модули saby_client и saby_incoming лежат в корне репозитория, поэтому
добавляем корень в sys.path: backend запускается из каталога backend.
"""

from __future__ import annotations

import datetime as dt
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from sqlmodel import Session

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from saby_client import SabyError, call_saby_method, get_saby_token, has_real_credentials  # noqa: E402
from saby_incoming import (  # noqa: E402
    DOCUMENT_TYPES,
    collect_counterparties,
    default_period,
    fetch_documents,
)

from . import deal_fields  # noqa: E402

TAB_KEY = "counterparties"
CACHE_TTL_SECONDS = 15 * 60
_cache: dict[str, Any] = {"key": None, "at": 0.0, "items": []}
_docs_cache: dict[str, Any] = {"key": None, "at": 0.0, "items": []}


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


def _fetch_documents(
    date_from: str,
    date_to: str,
    type_code: str | None = None,
) -> list[dict[str, Any]]:
    """Собрать документы Saby (все типы или один) за период."""
    types = DOCUMENT_TYPES if type_code is None else {type_code: DOCUMENT_TYPES.get(type_code, type_code)}
    return fetch_documents(
        get_saby_token(use_mock=False),
        date_from,
        date_to,
        document_types=types,
    )


def list_documents(
    date_from: str | None = None,
    date_to: str | None = None,
    type_code: str | None = None,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Документы Saby за период с коротким кэшем.

    Возвращает нормализованные записи: идентификатор, тип, номер, дата,
    состояние, название документа и контрагент (имя и ИНН).
    """
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")

    period = parse_period(date_from, date_to)
    key = "|".join(period) + "|" + (type_code or "*")
    fresh = (
        not refresh
        and _docs_cache["key"] == key
        and time.monotonic() - _docs_cache["at"] < CACHE_TTL_SECONDS
    )
    if fresh:
        return _docs_cache["items"]

    docs = _fetch_documents(period[0], period[1], type_code)
    items = []
    for doc in docs:
        party = doc.get("party") or {}
        items.append(
            {
                "id": doc.get("id", ""),
                "type": doc.get("type", ""),
                "type_name": doc.get("type_name", ""),
                "number": doc.get("number", ""),
                "date": doc.get("date", ""),
                "state": doc.get("state", ""),
                "name": (doc.get("raw") or {}).get("Название", "") or "",
                "party_name": party.get("name", ""),
                "party_inn": party.get("inn", ""),
            }
        )
    items.sort(key=lambda item: (item["date"], item["type_name"]), reverse=True)
    _docs_cache.update({"key": key, "at": time.monotonic(), "items": items})
    return items


def list_document_types(
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Типы документов Saby, доступные приложению, с количеством документов."""
    documents = list_documents(date_from, date_to, None, refresh)
    counts: dict[str, int] = {}
    for doc in documents:
        counts[doc["type"]] = counts.get(doc["type"], 0) + 1
    result = []
    for code, name in DOCUMENT_TYPES.items():
        result.append(
            {"code": code, "name": name, "documents_count": counts.get(code, 0)}
        )
    # Сортировка: сначала типы с документами, по убыванию количества.
    result.sort(key=lambda item: (-item["documents_count"], item["name"]))
    return result


def get_document_detail(document_id: str) -> dict[str, Any]:
    """Карточка документа Saby через СБИС.ПрочитатьДокумент."""
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")
    token = get_saby_token(use_mock=False)
    card = call_saby_method(
        token,
        "СБИС.ПрочитатьДокумент",
        {"Документ": {"Идентификатор": document_id}},
        use_mock=False,
    )
    party = (card.get("Контрагент") or {}).get("СвЮЛ") or (card.get("Контрагент") or {}).get("СвФЛ") or {}
    return {
        "id": card.get("Идентификатор") or document_id,
        "type": card.get("Тип") or "",
        "type_name": DOCUMENT_TYPES.get(card.get("Тип") or "", card.get("Тип") or ""),
        "number": card.get("Номер") or "",
        "date": card.get("Дата") or "",
        "state": (card.get("Состояние") or {}).get("Название", ""),
        "name": card.get("Название") or "",
        "pdf_url": card.get("СсылкаНаPDF") or "",
        "archive_url": card.get("СсылкаНаАрхив") or "",
        "party_name": party.get("Название") or party.get("НазваниеПолное") or "",
        "party_inn": party.get("ИНН") or "",
        "raw": card,
    }


def download_document_file(document_id: str, kind: str) -> tuple[bytes, str, str]:
    """Скачать файл документа Saby и вернуть (bytes, имя файла, медиатип).

    :param kind: ``pdf`` — PDF документа, ``archive`` — XML-архив.
    Ссылки Saby требуют заголовок ``X-SBISAccessToken``, поэтому файл
    скачивается на стороне backend и отдаётся клиенту как ответ.
    """
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")

    token = get_saby_token(use_mock=False)
    card = call_saby_method(
        token,
        "СБИС.ПрочитатьДокумент",
        {"Документ": {"Идентификатор": document_id}},
        use_mock=False,
    )
    field = "СсылкаНаPDF" if kind == "pdf" else "СсылкаНаАрхив"
    url = card.get(field) or ""
    if not url:
        raise SabyError(f"Для документа нет ссылки на {'PDF' if kind == 'pdf' else 'архив'}")

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "X-SBISAccessToken": token},
    )
    data = b""
    attempts = 6
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                data = response.read()
            break
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            if exc.code == 500 and "формиру" in body.lower():
                if attempt == attempts:
                    raise SabyError("Файл Saby всё ещё формируется") from exc
                time.sleep(3)
                continue
            raise SabyError(f"HTTP {exc.code} при скачивании файла: {body[:200]}") from exc
        except urllib.error.URLError as exc:
            raise SabyError(f"Не удалось скачать файл: {exc.reason}") from exc
    if not data:
        raise SabyError("Файл Saby пуст")

    number = _safe_name(card.get("Номер") or document_id)
    date = _safe_name(card.get("Дата") or "")
    if kind == "pdf":
        filename = f"Документ_{number}_{date}.pdf"
        media_type = "application/pdf"
    else:
        filename = f"Документ_{number}_{date}_xml.zip"
        media_type = "application/zip"
    return data, filename, media_type


def _safe_name(text: str) -> str:
    """Оставить в имени файла только безопасные символы."""
    return re.sub(r"[^0-9A-Za-zА-Яа-яЁё._-]+", "_", str(text)).strip("_")
