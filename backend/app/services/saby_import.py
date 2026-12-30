"""Импорт контрагентов из входящих документов Saby в поля сделки.

Модули saby_client и saby_incoming лежат в папке saby/ корня репозитория,
поэтому добавляем её в sys.path: backend запускается из каталога backend.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

from sqlmodel import Session, select

REPO_ROOT = Path(__file__).resolve().parents[3]
SABY_DIR = REPO_ROOT / "saby"
if str(SABY_DIR) not in sys.path:
    sys.path.insert(0, str(SABY_DIR))

from saby_client import SabyError, call_saby_method, get_saby_token, has_real_credentials  # noqa: E402
from saby_incoming import (  # noqa: E402
    DOCUMENT_TYPES,
    collect_counterparties,
    default_period,
    enrich_party,
    fetch_documents,
)

from ..database import engine  # noqa: E402
from ..models import Deal, SabyCacheEntry, Status, SyncError, TransportDocument, utcnow  # noqa: E402
from ..transport_documents import TRANSPORT_DOC_LABELS  # noqa: E402
from . import deal_fields  # noqa: E402
from . import transport as transport_service  # noqa: E402
from .activity import log_activity  # noqa: E402
from .deal_access import ensure_saby_system_user  # noqa: E402

TAB_KEY = "counterparties"
# Кэш Saby считается свежим это время; старше — отдаём сразу из кэша
# и обновляем в фоне, чтобы страница не ждала ответов SBI.
CACHE_TTL_SECONDS = 15 * 60
_mem_cache: dict[str, tuple[float, Any]] = {}
_fetch_lock = threading.Lock()
_refresh_lock = threading.Lock()
_refreshing: set[str] = set()
# Проверка новых поручений экспедитору запускается при каждом заходе на
# страницу документов Saby (в т.ч. двумя вкладками) — сериализуем, чтобы
# параллельные запросы не создали два заказа по одному документу.
_forwarder_import_lock = threading.Lock()


def _age_seconds(value: Any) -> float:
    """Возраст отметки времени с учётом наивных дат SQLite."""
    if not isinstance(value, dt.datetime):
        return float("inf")
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return (utcnow() - value).total_seconds()


def _mem_get(key: str) -> Optional[Any]:
    """Свежая запись из кэша в памяти процесса."""
    item = _mem_cache.get(key)
    if item is None:
        return None
    at, payload = item
    if time.monotonic() - at >= CACHE_TTL_SECONDS:
        return None
    return payload


def _mem_put(key: str, payload: Any) -> None:
    """Положить ответ в кэш памяти."""
    _mem_cache[key] = (time.monotonic(), payload)


def _db_get(session: Session, key: str) -> Optional[tuple[Any, Any]]:
    """Запись из постоянного кэша БД: (payload, момент загрузки)."""
    entry = session.get(SabyCacheEntry, key)
    if entry is None:
        return None
    return entry.payload, entry.fetched_at


def _db_put(session: Session, key: str, payload: Any) -> None:
    """Сохранить ответ в постоянный кэш."""
    entry = session.get(SabyCacheEntry, key)
    if entry is None:
        entry = SabyCacheEntry(cache_key=key)
    entry.payload = payload
    entry.fetched_at = utcnow()
    session.add(entry)
    session.commit()


def _schedule_refresh(key: str, loader: Callable[[], Any]) -> None:
    """Запустить фоновое обновление кэша по ключу (один поток на ключ)."""
    with _refresh_lock:
        if key in _refreshing:
            return
        _refreshing.add(key)

    def run() -> None:
        try:
            with _fetch_lock:
                payload = loader()
                with Session(engine) as session:
                    _db_put(session, key, payload)
                _mem_put(key, payload)
        except Exception:  # noqa: BLE001 — старый кэш остаётся, обновим позже
            pass
        finally:
            with _refresh_lock:
                _refreshing.discard(key)

    threading.Thread(target=run, daemon=True).start()


def _cached(
    key: str,
    loader: Callable[[], Any],
    refresh: bool = False,
    session: Optional[Session] = None,
) -> Any:
    """Отдать ответ Saby из кэша или загрузить и сохранить.

    Порядок: свежий кэш в памяти → постоянный кэш БД. Если запись в БД
    устарела, возвращаем её сразу и обновляем в фоне. При отсутствии
    записи или явном refresh загружаем синхронно (один запрос на ключ,
    даже если несколько вкладок браузера спросили одновременно).
    """
    if session is None:
        with Session(engine) as own_session:
            return _cached(key, loader, refresh, own_session)

    if not refresh:
        memorized = _mem_get(key)
        if memorized is not None:
            return memorized
        stored = _db_get(session, key)
        if stored is not None:
            payload, fetched_at = stored
            _mem_put(key, payload)
            if _age_seconds(fetched_at) >= CACHE_TTL_SECONDS:
                _schedule_refresh(key, loader)
            return payload

    with _fetch_lock:
        if not refresh:
            # Пока ждали блокировку, другой запрос мог заполнить кэш.
            memorized = _mem_get(key)
            if memorized is not None:
                return memorized
            stored = _db_get(session, key)
            if stored is not None:
                payload, _ = stored
                _mem_put(key, payload)
                return payload
        payload = loader()
        _db_put(session, key, payload)
        _mem_put(key, payload)
        return payload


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


def _load_counterparties(period: tuple[str, str]) -> list[dict[str, Any]]:
    """Загрузить контрагентов из Saby без кэша."""
    token = get_saby_token(use_mock=False)
    return collect_counterparties(token, period[0], period[1], enrich=True)


def list_counterparties(
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
    session: Optional[Session] = None,
) -> list[dict[str, Any]]:
    """Получить контрагентов входящих документов (кэш БД, обновление в фоне)."""
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")

    period = parse_period(date_from, date_to)
    key = "counterparties|v2|" + "|".join(period)
    return _cached(key, lambda: _load_counterparties(period), refresh, session)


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
        # Импортировано из Saby — роутинг этого контрагента идёт через СБИС.
        "контрагент_оператор_эдо": "СБИС",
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

    candidates = list_counterparties(date_from, date_to, refresh, session=session)
    rows = [to_deal_row(party) for party in candidates if party.get("inn") in wanted]
    if not rows:
        return 0
    return deal_fields.merge_external_rows(session, deal_id, TAB_KEY, rows)


def _parse_saby_date(value: object) -> Optional[dt.datetime]:
    """Дата документа Saby (ДД.ММ.ГГГГ и варианты) в datetime или None."""
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in (
        "%d.%m.%Y",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%Y-%m-%d",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
    ):
        try:
            return dt.datetime.strptime(text[:19], fmt).replace(
                tzinfo=dt.timezone.utc
            )
        except ValueError:
            continue
    return None


def _saby_state_is_final(state: object) -> bool:
    """Состояние Saby означает принятый/завершённый документ."""
    lowered = str(state or "").casefold()
    return any(
        word in lowered for word in ("утвержд", "заверш", "выполнено успешно")
    )


def _nested_name(record: dict[str, Any], key: str) -> str:
    """Название вложенного объекта карточки Saby (Действие/Состояние)."""
    value = record.get(key)
    return str(value.get("Название") or "") if isinstance(value, dict) else ""


def _event_key(event: dict[str, Any]) -> str:
    """Стабильный ключ события хода документа для дедупликации."""
    executor = event.get("Исполнитель") if isinstance(event.get("Исполнитель"), dict) else {}
    parts = [
        str(event.get("Название") or ""),
        _nested_name(event, "Действие"),
        _nested_name(event, "Состояние"),
        str(event.get("ДатаВремя") or ""),
        " ".join(
            str((executor or {}).get(part) or "")
            for part in ("Фамилия", "Имя", "Отчество")
        ).strip(),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]


def _is_important_saby_event(event: dict[str, Any]) -> bool:
    """Осмысленное событие хода (не служебное) — зеркало фронтальной фильтрации."""
    if _nested_name(event, "Действие"):
        return True
    text = " ".join(
        [
            str(event.get("Название") or ""),
            _nested_name(event, "Действие"),
            _nested_name(event, "Состояние"),
            str(event.get("Комментарий") or ""),
        ]
    ).lower()
    return any(
        word in text
        for word in ("ошиб", "отклон", "отказ", "не обработан", "требуется", "не удалось")
    )


def _find_qr_url(node: object) -> str:
    """Найти ссылку на QR в карточке Saby по имени поля со словом qr.

    Значения-ссылки без проверки имени поля не подходят: в обычных ссылках
    на вложения (disk.sbis.ru, PDF) случайно встречаются буквы «qr».
    """
    if isinstance(node, dict):
        for key, value in node.items():
            if (
                "qr" in str(key).casefold()
                and isinstance(value, str)
                and value.startswith("http")
            ):
                return value
            found = _find_qr_url(value)
            if found:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_qr_url(value)
            if found:
                return found
    return ""


def import_application_deals(session: Session, importing_user) -> dict[str, Any]:
    """Импортировать заявки (TransportOrder) из Saby как новые заказы.

    Каждый новый документ Saby становится заказом: владелец — системный
    пользователь Saby, назначенного нет (бейджик NEW в интерфейсе),
    контрагент заявки заполняется автоматически, а сама заявка — она же
    внутренний документ ЭЗЗ этого заказа (одна сущность, без дублей).
    Уже импортированные документы при повторной проверке сравниваются
    со свежими из Saby: расхождения заводятся как конфликты (SyncError),
    которые пользователь разрешает в карточке (оставить/принять из Saby).
    """
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")
    period = parse_period(None, None)
    items = _load_documents(period, "TransportOrder")

    saby_user = ensure_saby_system_user(session)
    open_status = session.exec(
        select(Status).where(Status.code == "open")
    ).first()
    existing_deals = {
        deal.saby_doc_id: deal
        for deal in session.exec(
            select(Deal).where(Deal.saby_doc_id.is_not(None))
        ).all()
        if deal.saby_doc_id
    }

    token: Optional[str] = None

    def enriched_row(item: dict[str, Any]) -> dict[str, str]:
        """Строка контрагента-заказчика из свежей заявки (с обогащением)."""
        nonlocal token
        party = {
            "inn": str(item.get("party_inn") or ""),
            "kpp": str(item.get("party_kpp") or ""),
            "name": str(item.get("party_name") or ""),
            "full_name": str(item.get("party_name") or ""),
            "address": "",
            "kind": "ЮЛ" if item.get("party_kpp") else "",
            "edo_id": "",
        }
        try:
            if token is None:
                token = get_saby_token(use_mock=False)
            party = enrich_party(token, party)
        except Exception:
            pass  # реквизиты уточнить не удалось — оставляем как есть
        row = to_deal_row(party)
        row["контрагент_роль"] = "Заказчик"
        return row

    def stored_counterparty(deal_id: int) -> tuple[str, dict[str, str]]:
        """(id строки, значения) контрагента-заказчика из полей заказа."""
        record = deal_fields.get_or_create(session, deal_id)
        rows = ((record.rows or {}).get("tabs") or {}).get(TAB_KEY) or []
        fallback: tuple[str, dict[str, str]] = ("", {})
        for row in rows:
            if not isinstance(row, dict):
                continue
            values = {
                key: str(entry.get("value") or "")
                for key, entry in (row.get("values") or {}).items()
                if isinstance(entry, dict) and entry.get("value")
            }
            if not values:
                continue
            if values.get("контрагент_роль", "").strip().casefold() == "заказчик":
                return str(row.get("id") or ""), values
            if not fallback[1]:
                fallback = (str(row.get("id") or ""), values)
        return fallback

    created_ids: list[int] = []
    skipped = 0
    conflicts = 0
    for item in items:
        saby_doc_id = str(item.get("id") or "")
        number = str(item.get("number") or "")
        if not saby_doc_id:
            skipped += 1
            continue

        if saby_doc_id in existing_deals:
            # Повторная проверка: сравниваем свежее из Saby с сохранённым.
            skipped += 1
            deal = existing_deals[saby_doc_id]
            fresh = enriched_row(item)
            _row_id, stored = stored_counterparty(deal.id)
            if stored:
                checks = [
                    (
                        "контрагент_название"
                        if "контрагент_название" in stored
                        else "контрагент_фио",
                        fresh.get("контрагент_название")
                        or fresh.get("контрагент_фио")
                        or "",
                        stored.get("контрагент_название")
                        or stored.get("контрагент_фио")
                        or "",
                        "название контрагента",
                    ),
                    (
                        "контрагент_инн",
                        fresh.get("контрагент_инн") or "",
                        stored.get("контрагент_инн") or "",
                        "ИНН контрагента",
                    ),
                ]
                ezz_doc = session.exec(
                    select(TransportDocument).where(
                        TransportDocument.deal_id == deal.id,
                        TransportDocument.saby_doc_id == saby_doc_id,
                    )
                ).first()
                changed = False
                for field_key, fresh_value, stored_value, label in checks:
                    if not fresh_value or fresh_value == stored_value:
                        continue
                    for old in session.exec(
                        select(SyncError).where(
                            SyncError.deal_id == deal.id,
                            SyncError.field_key == field_key,
                            SyncError.resolved_at.is_(None),
                        )
                    ).all():
                        old.resolved_at = utcnow()
                        session.add(old)
                    session.add(
                        SyncError(
                            deal_id=deal.id,
                            transport_document_id=ezz_doc.id if ezz_doc else None,
                            doc_type="EZZ",
                            field_key=field_key,
                            message=(
                                f"Конфликт с Saby по полю «{label}»: "
                                f"в Saby — «{fresh_value}», в заказе — «{stored_value}». "
                                "Выберите ниже: оставить наше значение или принять из Saby."
                            ),
                        )
                    )
                    conflicts += 1
                    changed = True
                if changed:
                    session.commit()
            # Догрузить содержимое заявки тем, у кого импорт был до разбора
            # XML (идемпотентно, ручные правки не перетираются).
            try:
                pull_transport_order_fields(session, deal.id, saby_doc_id)
            except Exception:  # noqa: BLE001 — проверка не должна падать из-за XML
                pass
            for existing in session.exec(
                select(TransportDocument).where(
                    TransportDocument.deal_id == deal.id
                )
            ).all():
                transport_service.refresh_document_payload_snapshot(session, existing)
            session.commit()
            continue

        title = (
            f"Заявка Saby №{number}"
            if number
            else (str(item.get("name") or "").strip() or "Заявка Saby")
        )
        deal = Deal(
            title=title,
            owner_id=saby_user.id,
            assigned_to_id=None,
            status="open",
            status_id=open_status.id if open_status is not None else None,
            carrier_type="own",
            has_expeditor=False,
            takes_ownership=False,
            source="saby",
            saby_doc_id=saby_doc_id,
            created_at=_parse_saby_date(item.get("date")) or utcnow(),
        )
        session.add(deal)
        session.flush()

        party_inn = str(item.get("party_inn") or "")
        party_name = str(item.get("party_name") or "")
        if party_inn or party_name:
            deal_fields.merge_external_rows(
                session, deal.id, TAB_KEY, [enriched_row(item)]
            )

        # Заявка — она же внутренний документ ЭЗЗ этого заказа.
        ezz_document = transport_service.create_document(
            session,
            deal,
            doc_type="EZZ",
            author_user_id=importing_user.id if importing_user else None,
            number=number,
            carrier_name=party_name,
            payload={
                "saby": {
                    "id": saby_doc_id,
                    "number": number,
                    "date": item.get("date", ""),
                    "state": item.get("state", ""),
                    "type_name": item.get("type_name", ""),
                    "party_inn": party_inn,
                    "party_name": party_name,
                    "link": item.get("link", ""),
                }
            },
            status="sent_to_saby" if _saby_state_is_final(item.get("state")) else "created",
            event_title="Заказ-заявка (ЭЗЗ) получен из Saby",
            saby_doc_id=saby_doc_id,
        )

        # Содержимое заявки (груз, пункты, требуемый транспорт) — из XML
        # вложения: список документов эти поля не отдаёт.
        try:
            pull_transport_order_fields(session, deal.id, saby_doc_id)
        except Exception:  # noqa: BLE001 — импорт не должен падать из-за XML
            pass
        transport_service.refresh_document_payload_snapshot(session, ezz_document)

        log_activity(
            session,
            deal.id,
            importing_user,
            title=(
                f"Заказ создан из заявки Saby №{number}"
                if number
                else "Заказ создан из заявки Saby"
            ),
            description=(
                f"Документ Saby: {item.get('type_name', '')} · "
                f"состояние: {item.get('state', '')} · источник: Saby"
            ).strip(" ·"),
        )
        session.commit()
        created_ids.append(deal.id)
        existing_deals[saby_doc_id] = deal

    return {
        "found": len(items),
        "created": len(created_ids),
        "created_ids": created_ids,
        "skipped": skipped,
        "conflicts": conflicts,
    }


def _is_forwarder_order_item(item: dict[str, Any]) -> bool:
    """Это поручение экспедитору (а не расписка и не складской документ)."""
    text = f"{item.get('regulation', '')} {item.get('name', '')}".casefold()
    if "складск" in text:
        return False
    return "поручение" in text


def _forwarder_party_row(item: dict[str, Any], role: str) -> dict[str, str]:
    """Строка контрагента из карточки документа Saby (с обогащением)."""
    party = {
        "inn": str(item.get("party_inn") or ""),
        "kpp": str(item.get("party_kpp") or ""),
        "name": str(item.get("party_name") or ""),
        "full_name": str(item.get("party_name") or ""),
        "address": "",
        "kind": "ЮЛ" if item.get("party_kpp") else "",
        "edo_id": "",
    }
    try:
        party = enrich_party(get_saby_token(use_mock=False), party)
    except Exception:  # noqa: BLE001 — реквизиты уточнить не удалось
        pass
    row = to_deal_row(party)
    row["контрагент_роль"] = role
    return row


def import_forwarder_order_deals(session: Session, importing_user) -> dict[str, Any]:
    """Импортировать новые поручения экспедитору (ForwarderESD) как заказы.

    Проверяются оба направления Saby (входящие и исходящие). По каждому
    новому поручению экспедитору создаётся заказ (владелец — системный
    пользователь Saby, бейджик NEW), внутренний документ «Поручение
    экспедитору» с привязкой к Saby ID и заполняются поля из карточки и
    XML вложения (контрагент, груз, маршрут, требования к транспорту).
    Если заказ или документ с таким Saby ID уже есть — новый не создаётся.
    """
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")
    period = parse_period(None, None)
    with _forwarder_import_lock:
        items = [
            item
            for item in _load_documents(
                period, "ForwarderESD", ("Входящий", "Исходящий")
            )
            if _is_forwarder_order_item(item)
        ]
        saby_user = ensure_saby_system_user(session)
        open_status = session.exec(
            select(Status).where(Status.code == "open")
        ).first()
        existing_deals = {
            deal.saby_doc_id: deal
            for deal in session.exec(
                select(Deal).where(Deal.saby_doc_id.is_not(None))
            ).all()
            if deal.saby_doc_id
        }
        existing_docs = {
            document.saby_doc_id: document
            for document in session.exec(
                select(TransportDocument).where(
                    TransportDocument.saby_doc_id.is_not(None)
                )
            ).all()
            if document.saby_doc_id
        }

        created_ids: list[int] = []
        skipped = 0
        for item in items:
            saby_doc_id = str(item.get("id") or "")
            if not saby_doc_id:
                skipped += 1
                continue

            existing_deal = existing_deals.get(saby_doc_id)
            existing_doc = existing_docs.get(saby_doc_id)
            if existing_deal is not None or existing_doc is not None:
                skipped += 1
                deal_id = (
                    existing_deal.id
                    if existing_deal is not None
                    else existing_doc.deal_id
                )
                # Догрузить поля из XML (идемпотентно, ручные правки не
                # перетираются), если поручение уже было импортировано ранее.
                try:
                    pull_forwarder_order_fields(session, deal_id, saby_doc_id)
                except Exception:  # noqa: BLE001
                    pass
                for existing in session.exec(
                    select(TransportDocument).where(
                        TransportDocument.deal_id == deal_id
                    )
                ).all():
                    transport_service.refresh_document_payload_snapshot(
                        session, existing, overwrite=False
                    )
                session.commit()
                continue

            number = str(item.get("number") or "")
            direction = str(item.get("direction") or "")
            party_inn = str(item.get("party_inn") or "")
            party_name = str(item.get("party_name") or "")
            # Исходящее поручение мы отправляем внешнему экспедитору,
            # входящее — получаем от клиента (мы сами экспедитор).
            side = (
                "external"
                if direction == "Исходящий"
                else "us"
                if direction == "Входящий"
                else ""
            )
            title = (
                f"Поручение экспедитору Saby №{number}"
                if number
                else (
                    str(item.get("name") or "").strip()
                    or "Поручение экспедитору Saby"
                )
            )
            deal = Deal(
                title=title,
                owner_id=saby_user.id,
                assigned_to_id=None,
                status="open",
                status_id=open_status.id if open_status is not None else None,
                carrier_type="own",
                has_expeditor=True,
                expeditor_side=side,
                takes_ownership=False,
                source="saby",
                saby_doc_id=saby_doc_id,
                created_at=_parse_saby_date(item.get("date")) or utcnow(),
            )
            session.add(deal)
            session.flush()

            if party_inn or party_name:
                role = "Экспедитор" if direction == "Исходящий" else "Заказчик"
                deal_fields.merge_external_rows(
                    session,
                    deal.id,
                    TAB_KEY,
                    [_forwarder_party_row(item, role)],
                )

            document = transport_service.create_document(
                session,
                deal,
                doc_type="PE",
                author_user_id=importing_user.id if importing_user else None,
                number=number,
                carrier_name=party_name,
                payload={
                    "saby": {
                        "id": saby_doc_id,
                        "number": number,
                        "date": item.get("date", ""),
                        "state": item.get("state", ""),
                        "type_name": item.get("type_name", ""),
                        "regulation": item.get("regulation", ""),
                        "direction": direction,
                        "party_inn": party_inn,
                        "party_name": party_name,
                        "link": item.get("link", ""),
                    }
                },
                status=(
                    "sent_to_saby"
                    if _saby_state_is_final(item.get("state"))
                    else "created"
                ),
                event_title="Поручение экспедитору получено из Saby",
                saby_doc_id=saby_doc_id,
            )

            try:
                pull_forwarder_order_fields(session, deal.id, saby_doc_id)
            except Exception:  # noqa: BLE001 — импорт не должен падать из-за XML
                pass
            transport_service.refresh_document_payload_snapshot(session, document)

            log_activity(
                session,
                deal.id,
                importing_user,
                title=(
                    f"Заказ создан из поручения экспедитору Saby №{number}"
                    if number
                    else "Заказ создан из поручения экспедитору Saby"
                ),
                description=(
                    f"Документ Saby: {item.get('type_name', '')} · "
                    f"состояние: {item.get('state', '')} · источник: Saby"
                ).strip(" ·"),
            )
            session.commit()
            created_ids.append(deal.id)
            existing_deals[saby_doc_id] = deal
            existing_docs[saby_doc_id] = document

        return {
            "found": len(items),
            "created": len(created_ids),
            "created_ids": created_ids,
            "skipped": skipped,
        }


def refresh_document_from_saby(session: Session, document: TransportDocument) -> dict[str, Any]:
    """Обновить один транспортный документ из Saby: состояние, ход, QR.

    Новые события хода документа (подписания сторон и т.п.) дописываются
    в историю заказа один раз (дедупликация по ключу события в payload).
    Подтверждение заявки перевозчиком (ЭЗЗ) автоматически двигает заказ
    в статус «Перевозчик подтвердил», если он ещё на более раннем шаге.
    """
    if not document.saby_doc_id:
        raise ValueError("У документа нет Saby ID — обновлять нечего")
    detail = get_document_detail(document.saby_doc_id, refresh=True, session=session)
    raw = detail.get("raw") or {}
    events_raw = raw.get("Событие") if isinstance(raw, dict) else []
    if not isinstance(events_raw, list):
        events_raw = []

    label = TRANSPORT_DOC_LABELS.get(document.doc_type, document.doc_type)
    payload: dict[str, Any] = dict(document.payload or {})
    seen: list[str] = list(payload.get("saby_seen_events") or [])
    seen_set = set(seen)
    new_events: list[dict[str, Any]] = []
    for event in events_raw:
        if not isinstance(event, dict) or not _is_important_saby_event(event):
            continue
        key = _event_key(event)
        if key in seen_set:
            continue
        seen_set.add(key)
        seen.append(key)
        new_events.append(event)

    executor = ""
    for event in new_events:
        action = _nested_name(event, "Действие")
        title_text = str(event.get("Название") or "")
        exec_rec = event.get("Исполнитель") if isinstance(event.get("Исполнитель"), dict) else {}
        executor = " ".join(
            str((exec_rec or {}).get(part) or "")
            for part in ("Фамилия", "Имя", "Отчество")
        ).strip()
        comment = str(event.get("Комментарий") or "")
        description = " · ".join(
            part
            for part in (
                str(event.get("ДатаВремя") or ""),
                executor,
                _nested_name(event, "Состояние"),
                "" if comment.startswith("УИД ") else comment,
            )
            if part
        )
        log_activity(
            session,
            document.deal_id,
            None,
            title=f"{label} в Saby: {action or title_text or 'событие'}",
            description=description,
            event_type="saby_progress",
            transport_document_id=document.id,
            payload={"saby_event_key": _event_key(event), "executor": executor},
        )

    state = str(detail.get("state") or "")
    saby_info = dict(payload.get("saby") or {}) if isinstance(payload.get("saby"), dict) else {}
    card_link = (
        str(raw.get("СсылкаДляНашаОрганизация") or "").strip()
        if isinstance(raw, dict)
        else ""
    )
    saby_info.update(
        {
            "id": document.saby_doc_id,
            "number": detail.get("number") or saby_info.get("number", ""),
            "date": detail.get("date") or saby_info.get("date", ""),
            "state": state,
            "last_refresh_at": utcnow().isoformat(),
        }
    )
    if card_link:
        saby_info["link"] = card_link
    payload["saby"] = saby_info
    payload["saby_seen_events"] = seen

    if document.doc_type == "ETRN":
        try:
            from . import etrn_reconcile

            fresh_fields = etrn_reconcile.fetch_etrn_fields_from_detail(detail)
            if fresh_fields:
                saby_info["etrn_fields"] = fresh_fields
                payload["saby"] = saby_info
        except Exception:  # noqa: BLE001 — обновление карточки не должно падать
            pass

    if document.doc_type == "ETRN":
        qr_url = _find_qr_url(raw)
        if qr_url:
            document.saby_qr_url = qr_url
    else:
        # QR в Saby предусмотрен только для ЭТрН.
        document.saby_qr_url = ""

    if _saby_state_is_final(state):
        if document.status != "corrected":
            document.status = "sent_to_saby"
        else:
            payload["sent_to_saby"] = True
    if not transport_service.is_saby_draft_state(state):
        # Документ уже не редактируемый черновик — подсветка несохранённых
        # изменений больше не нужна.
        payload["saby_unsynced"] = False
    document.payload = payload
    session.add(document)

    # Автостатус: перевозчик подтвердил заявку ЭЗЗ — двигаем заказ вперёд.
    auto_moved_to: Optional[str] = None
    confirm_text = " ".join(
        " ".join(
            str(event.get(part) or "")
            for part in ("Название", "Комментарий")
        )
        + " "
        + _nested_name(event, "Действие")
        + " "
        + _nested_name(event, "Состояние")
        for event in new_events
    ).lower()
    if document.doc_type == "EZZ" and "подтвержд" in confirm_text:
        deal = session.get(Deal, document.deal_id)
        target = session.exec(
            select(Status).where(Status.code == "carrier_confirmed")
        ).first()
        current = (
            session.get(Status, deal.status_id)
            if deal is not None and deal.status_id is not None
            else None
        )

        if (
            deal is not None
            and target is not None
            and (current is None or current.sort_order < target.sort_order)
        ):
            deal.status_id = target.id
            deal.status = "open"
            deal.updated_at = utcnow()
            session.add(deal)
            log_activity(
                session,
                deal.id,
                None,
                title="Статус изменён автоматически по событию Saby",
                description="Перевозчик подтвердил заявку (ЭЗЗ).",
                event_type="saby_progress",
                transport_document_id=document.id,
            )
            auto_moved_to = "carrier_confirmed"

    session.commit()
    session.refresh(document)
    return {
        "document_id": document.id,
        "status": document.status,
        "state": state,
        "new_events": len(new_events),
        "auto_moved_to": auto_moved_to,
    }


def refresh_pending_documents(session: Session, limit: int = 10) -> int:
    """Фоново обновить документы Saby, которые ещё не завершены.

    В ожидании считаются документы с saby_doc_id, состояние которых в Saby
    не финальное (включая черновики «Документ редактируется» и записи без
    сохранённого состояния). Вызывается поллером раз в минуту: тянет свежий
    ход из Saby, новые события пишутся в историю заказа, принятые помечаются
    sent_to_saby, подтверждение ЭЗЗ перевозчиком может автоматически двинуть
    статус. Ошибки по одному документу не прерывают остальные.
    """
    candidates = session.exec(
        select(TransportDocument)
        .where(
            TransportDocument.saby_doc_id.is_not(None),
            TransportDocument.status != "corrected",
        )
        .order_by(TransportDocument.updated_at)
    ).all()
    pending: list[TransportDocument] = []
    for document in candidates:
        payload = document.payload if isinstance(document.payload, dict) else {}
        saby_info = payload.get("saby") if isinstance(payload.get("saby"), dict) else {}
        state = str(saby_info.get("state") or "").strip()
        if state and _saby_state_is_final(state):
            continue
        pending.append(document)
        if len(pending) >= limit:
            break
    for document in pending:
        try:
            refresh_document_from_saby(session, document)
        except Exception:
            continue
    # Возвращаем, сколько документов было в ожидании: поллер по этому
    # решает, как часто просыпаться (нет ожидающих — реже).
    return len(pending)


def _fetch_documents(
    date_from: str,
    date_to: str,
    type_code: str | None = None,
    directions: tuple[str, ...] = ("Входящий",),
) -> list[dict[str, Any]]:
    """Собрать документы Saby (все типы или один) за период."""
    types = DOCUMENT_TYPES if type_code is None else {type_code: DOCUMENT_TYPES.get(type_code, type_code)}
    return fetch_documents(
        get_saby_token(use_mock=False),
        date_from,
        date_to,
        direction=directions,
        document_types=types,
    )


def _load_documents(
    period: tuple[str, str],
    type_code: str | None = None,
    directions: tuple[str, ...] = ("Входящий",),
) -> list[dict[str, Any]]:
    """Загрузить и нормализовать документы Saby без кэша."""
    docs = _fetch_documents(period[0], period[1], type_code, directions)
    items = []
    seen: set[str] = set()
    for doc in docs:
        doc_id = str(doc.get("id", ""))
        if doc_id and doc_id in seen:
            continue
        seen.add(doc_id)
        party = doc.get("party") or {}
        raw = doc.get("raw") or {}
        regulation = raw.get("Регламент") or {}
        regulation_name = (
            regulation.get("Название", "") if isinstance(regulation, dict) else ""
        )
        type_name = doc.get("type_name", "")
        # У ForwarderESD один тип Saby на два регламента — показываем
        # конкретный документ: «Поручение экспедитору» или «Экспедиторская расписка».
        if doc.get("type") == "ForwarderESD" and regulation_name:
            type_name = regulation_name
        items.append(
            {
                "id": doc_id,
                "type": doc.get("type", ""),
                "type_name": type_name,
                "number": doc.get("number", ""),
                "date": doc.get("date", ""),
                "state": doc.get("state", ""),
                "name": raw.get("Название", "") or "",
                "party_name": party.get("name", ""),
                "party_inn": party.get("inn", ""),
                "party_kpp": party.get("kpp", ""),
                "direction": doc.get("direction", ""),
                "regulation": regulation_name,
                "link": str(raw.get("СсылкаДляНашаОрганизация") or ""),
            }
        )
    items.sort(key=lambda item: (item["date"], item["type_name"]), reverse=True)
    return items


def list_documents(
    date_from: str | None = None,
    date_to: str | None = None,
    type_code: str | None = None,
    refresh: bool = False,
    session: Optional[Session] = None,
) -> list[dict[str, Any]]:
    """Документы Saby за период: постоянный кэш, обновление в фоне.

    Возвращает нормализованные записи: идентификатор, тип, номер, дата,
    состояние, название документа и контрагент (имя и ИНН).
    """
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")

    period = parse_period(date_from, date_to)
    key = "documents|v4|" + "|".join(period) + "|" + (type_code or "*")
    return _cached(
        key,
        lambda: _load_documents(
            period, type_code, directions=("Входящий", "Исходящий")
        ),
        refresh,
        session,
    )


def list_document_types(
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
    session: Optional[Session] = None,
) -> list[dict[str, Any]]:
    """Типы документов Saby, доступные приложению, с количеством документов."""
    documents = list_documents(date_from, date_to, None, refresh, session=session)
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


def _load_document_detail(document_id: str) -> dict[str, Any]:
    """Прочитать карточку документа в Saby без кэша."""
    token = get_saby_token(use_mock=False)
    card = call_saby_method(
        token,
        "СБИС.ПрочитатьДокумент",
        {"Документ": {"Идентификатор": document_id}},
        use_mock=False,
    )
    party = (card.get("Контрагент") or {}).get("СвЮЛ") or (card.get("Контрагент") or {}).get("СвФЛ") or {}
    type_code = card.get("Тип") or ""
    type_name = DOCUMENT_TYPES.get(type_code, type_code)
    regulation = card.get("Регламент") or {}
    regulation_name = (
        regulation.get("Название", "") if isinstance(regulation, dict) else ""
    )
    if type_code == "ForwarderESD" and regulation_name:
        type_name = regulation_name
    return {
        "id": card.get("Идентификатор") or document_id,
        "type": type_code,
        "type_name": type_name,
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


def get_document_detail(
    document_id: str,
    refresh: bool = False,
    session: Optional[Session] = None,
) -> dict[str, Any]:
    """Карточка документа Saby: постоянный кэш, обновление в фоне."""
    if not has_real_credentials():
        raise SabyError("Нет ключей Saby: заполните .saby.local.json")
    key = f"detail|{document_id}"
    return _cached(key, lambda: _load_document_detail(document_id), refresh, session)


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


def _local_tag(tag: str) -> str:
    """Имя тега без пространства имён (для разбора XML вложений Saby)."""
    return tag.rsplit("}", 1)[-1]


def _first_element(root: ET.Element, name: str) -> Optional[ET.Element]:
    """Первый элемент с локальным именем name в дереве документа."""
    for element in root.iter():
        if _local_tag(element.tag) == name:
            return element
    return None


def _element_text_attr(element: Optional[ET.Element], name: str) -> str:
    """Атрибут элемента своей строкой или пустая строка."""
    if element is None:
        return ""
    return str(element.attrib.get(name) or "").strip()


def _point_address_and_coords(point: ET.Element) -> tuple[str, str, str]:
    """Адрес и координаты точки из АдрПункт/ПунктПод: текст, широта, долгота."""
    address = ""
    latitude = ""
    longitude = ""
    for element in point.iter():
        tag = _local_tag(element.tag)
        if tag == "АдрИнф" and not address:
            address = str(element.attrib.get("АдрТекст") or "").strip()
        elif tag == "Коорд":
            latitude = str(element.attrib.get("Широта") or "").strip()
            longitude = str(element.attrib.get("Долгота") or "").strip()
    return address, latitude, longitude


def parse_transport_order_xml(data: bytes) -> dict[str, dict[str, str]]:
    """Разобрать XML «ЗаказЗаявка» из Saby в строки полей заказа.

    Возвращает {ключ вкладки: {ключ поля: значение}} только с непустыми
    значениями: груз (наименование, объём, места, масса, габариты,
    состояние), маршрут (погрузка/выгрузка, дата и координаты) и требуемый
    транспорт (тип, кузов, грузоподъёмность, объём). Битый XML — {}.
    """
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return {}
    sod = _first_element(root, "СодИнфГО")
    if sod is None:
        return {}

    result: dict[str, dict[str, str]] = {}

    # --- Груз ---
    cargo: dict[str, str] = {}
    opis = _first_element(sod, "ОпГруз")
    if opis is not None:
        for xml_attr, field_key in (
            ("НаимГруз", "наименование"),
            ("Объем", "объем"),
            ("КолГрМест", "количество_мест"),
            ("СостГруз", "состояние_груза"),
            ("ВидТар", "вид_тары"),
            ("СпУпак", "способ_упаковки"),
        ):
            value = _element_text_attr(opis, xml_attr)
            if value:
                cargo[field_key] = value
        mass_value = _element_text_attr(_first_element(opis, "МасГруз"), "МасБрутЗнач")
        if mass_value:
            cargo["масса_брутто"] = mass_value
        size_el = _first_element(opis, "РазмерГрМест")
        if size_el is not None:
            parts = [
                _element_text_attr(size_el, attr)
                for attr in ("ДлЗнач", "ШирЗнач", "ВысЗнач")
            ]
            parts = [part for part in parts if part]
            if parts:
                cargo["габариты"] = " × ".join(parts)
    if cargo:
        result["cargo"] = cargo

    # --- Маршрут ---
    route: dict[str, str] = {}
    load_address = load_latitude = load_longitude = ""
    unload_address = unload_latitude = unload_longitude = ""
    for element in sod.iter():
        if _local_tag(element.tag) != "АдрПункт":
            continue
        operation = str(element.attrib.get("Опер") or "").casefold()
        address, latitude, longitude = _point_address_and_coords(element)
        if not address:
            continue
        if "погруз" in operation and not load_address:
            load_address, load_latitude, load_longitude = address, latitude, longitude
        elif ("выгруз" in operation or "разгруз" in operation) and not unload_address:
            unload_address, unload_latitude, unload_longitude = (
                address,
                latitude,
                longitude,
            )
    if not load_address:
        pod = _first_element(sod, "ПунктПод")
        if pod is not None:
            load_address, load_latitude, load_longitude = _point_address_and_coords(pod)
    if not unload_address:
        # Конечный пункт без отдельного элемента точки — атрибут документа.
        unload_address = _element_text_attr(sod, "КонПунктМрш")
    pod = _first_element(sod, "ПунктПод")
    load_datetime = _element_text_attr(pod, "ДатВрПод")
    load_date = ""
    if load_datetime:
        parsed = _parse_saby_date(load_datetime)
        load_date = parsed.strftime("%d.%m.%Y") if parsed else load_datetime.split("T")[0].strip()
    for field_key, value in (
        ("точка_загрузки", load_address),
        ("точка_выгрузки", unload_address),
        ("дата_погрузки", load_date),
        ("широта_загрузки", load_latitude),
        ("долгота_загрузки", load_longitude),
        ("широта_выгрузки", unload_latitude),
        ("долгота_выгрузки", unload_longitude),
    ):
        if value:
            route[field_key] = value
    if route:
        result["route"] = route

    # --- Требуемый транспорт: это требование из заявки, а НЕ фактическая
    # машина. Пишем в отдельную вкладку «Требования к транспорту», чтобы
    # назначение своего транспорта не смешивалось с требованием. ---
    vehicle_req: dict[str, str] = {}
    params = _first_element(sod, "ПарТСПрвз")
    if params is not None:
        for xml_attr, field_key in (
            ("Тип", "тип"),
            ("ТипКуз", "тип_тс"),
            ("Грузопод", "грузоподъемность"),
            ("Вместим", "объем_кузова"),
        ):
            value = _element_text_attr(params, xml_attr)
            if value:
                vehicle_req[field_key] = value
    if vehicle_req:
        result["vehicle_requirements"] = vehicle_req

    return result


def _download_transport_order_xml(document_id: str) -> Optional[bytes]:
    """Скачать XML вложения «ЗаказЗаявка» карточки документа Saby."""
    token = get_saby_token(use_mock=False)
    card = call_saby_method(
        token,
        "СБИС.ПрочитатьДокумент",
        {"Документ": {"Идентификатор": document_id}},
        use_mock=False,
    )
    attachments = card.get("Вложение") or []
    candidates = [
        item
        for item in attachments
        if isinstance(item, dict)
        and isinstance(item.get("Файл"), dict)
        and item["Файл"].get("Ссылка")
    ]
    if not candidates:
        return None
    attachment = next(
        (item for item in candidates if item.get("Тип") == "ЗаказЗаявка"),
        candidates[0],
    )
    url = str(attachment["Файл"].get("Ссылка") or "")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "X-SBISAccessToken": token},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        return response.read()


def pull_transport_order_fields(session: Session, deal_id: int, saby_doc_id: str) -> int:
    """Подтянуть груз/маршрут/транспорт из XML заявки Saby в поля заказа.

    Ручные значения не перетираются (merge_external_rows). Ошибки Saby или
    битый XML не прерывают импорт: возвращает 0. Идемпотентно — повторный
    вызов с теми же данными ничего не меняет.
    """
    try:
        data = _download_transport_order_xml(saby_doc_id)
    except Exception:  # noqa: BLE001 — подтягивание полей не должно ронять импорт
        return 0
    if not data:
        return 0
    parsed = parse_transport_order_xml(data)
    changed = 0
    for tab_key, row in parsed.items():
        changed += deal_fields.merge_external_rows(session, deal_id, tab_key, [row])
    return changed


_VEHICLE_KIND_CODES: dict[str, str] = {
    "1": "автомобильный",
    "2": "внутренний водный",
    "3": "воздушный",
    "4": "железнодорожный",
    "5": "морской",
}


def _xml_address_text(element: Optional[ET.Element]) -> str:
    """Человекочитаемый адрес из элемента XML (АдрИнф/АдрРФ/АдрГАР)."""
    if element is None:
        return ""
    for item in element.iter():
        for attr in ("АдрТекст", "ИныеСвед", "АдресТекст"):
            value = str(item.attrib.get(attr) or "").strip()
            if value:
                return value
        if _local_tag(item.tag) in ("АдрТекст", "ИныеСвед", "АдресТекст"):
            text = (item.text or "").strip()
            if text:
                return text
    for item in element.iter():
        value = str(item.attrib.get("АдрКоммент") or "").strip()
        if value:
            return value
    for item in element.iter():
        if _local_tag(item.tag) in ("АдрРФ", "АдрГАР"):
            parts = [
                str(item.attrib.get(attr) or "").strip()
                for attr in ("Индекс", "НаимРегион", "Город", "Улица", "Дом")
            ]
            parts = [part for part in parts if part]
            if parts:
                return ", ".join(parts)
            texts = [
                str(child.text or "").strip()
                for child in item.iter()
                if _local_tag(child.tag)
                in ("НаимРегион", "НаселенПункт", "Наим", "Улица", "Дом")
                and str(child.text or "").strip()
            ]
            if texts:
                return ", ".join(dict.fromkeys(texts))
    return ""


def _xml_coords(element: Optional[ET.Element]) -> tuple[str, str]:
    """Широта и долгота точки из XML (атрибуты или элементы Коорд)."""
    if element is None:
        return "", ""
    latitude = longitude = ""
    for item in element.iter():
        if not latitude:
            for attr in ("Широта", "Latitude", "ШиротаГр"):
                value = str(item.attrib.get(attr) or "").strip()
                if value:
                    latitude = value
                    break
        if not longitude:
            for attr in ("Долгота", "Longitude", "ДолготаГр"):
                value = str(item.attrib.get(attr) or "").strip()
                if value:
                    longitude = value
                    break
        tag = _local_tag(item.tag)
        if tag in ("Широта", "Latitude") and not latitude:
            latitude = str(item.text or "").strip()
        if tag in ("Долгота", "Longitude") and not longitude:
            longitude = str(item.text or "").strip()
    return latitude, longitude


def _xml_date_text(value: object) -> str:
    """Дата из XML в формате ДД.ММ.ГГГГ (как в полях заказа)."""
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = _parse_saby_date(text)
    return parsed.strftime("%d.%m.%Y") if parsed else text.split("T", 1)[0].strip()


_CAPACITY_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:тонн[а-я]*|т)(?![а-яa-z])", re.IGNORECASE
)
_VOLUME_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:м3|м³|куб\.?\s*м|кубометр[а-я]*)", re.IGNORECASE
)


def _number_text(value: str) -> str:
    """Число из строки без лишних нулей (1,50 → 1.5)."""
    try:
        number = float(str(value).replace(",", "."))
    except ValueError:
        return str(value).strip()
    return f"{number:.6f}".rstrip("0").rstrip(".")


def _xml_fio_text(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    fio = _first_element(element, "ФИО")
    candidates: list[str] = []
    if fio is not None:
        candidates.append(
            " ".join(
                part
                for part in (
                    _element_text_attr(fio, "Фамилия"),
                    _element_text_attr(fio, "Имя"),
                    _element_text_attr(fio, "Отчество"),
                )
                if part
            )
        )
        if fio.text:
            candidates.append(str(fio.text).strip())
    candidates.append(
        " ".join(
            part
            for part in (
                _element_text_attr(element, "Фамилия"),
                _element_text_attr(element, "Имя"),
                _element_text_attr(element, "Отчество"),
            )
            if part
        )
    )
    for candidate in candidates:
        if candidate and candidate.strip():
            return candidate.strip()
    return ""


def _xml_phone_text(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    for item in element.iter():
        if _local_tag(item.tag) not in ("Тлф", "Телефон", "Тел"):
            continue
        text = (
            str(item.text or "").strip()
            or str(item.attrib.get("value") or "").strip()
            or str(item.attrib.get("Номер") or "").strip()
        )
        if text and text != "-":
            return text
    return ""


def _xml_party_row(
    element: Optional[ET.Element], role: str
) -> dict[str, str]:
    """Строка вкладки «Контрагенты» из XML-блока участника перевозки."""
    if element is None:
        return {}
    row: dict[str, str] = {"контрагент_роль": role}
    legal = _first_element(element, "СвЮЛУч")
    person = _first_element(element, "СвФЛ") or _first_element(element, "СвИП")
    if legal is not None:
        name = _element_text_attr(legal, "НаимОрг") or _element_text_attr(
            legal, "СокрНаим"
        )
        inn = _element_text_attr(legal, "ИННЮЛ")
        kpp = _element_text_attr(legal, "КПП")
        ogrn = _element_text_attr(legal, "ОГРН")
        if name:
            row["контрагент_название"] = name
        if inn:
            row["контрагент_инн"] = inn
        if kpp:
            row["контрагент_кпп"] = kpp
        if ogrn:
            row["контрагент_огрн_огрнип"] = ogrn
        row["контрагент_тип_лица"] = "ЮЛ"
    if person is not None:
        fio = _xml_fio_text(person)
        if fio:
            row["контрагент_фио"] = fio
        inn = (
            _element_text_attr(person, "ИННФЛ")
            or _element_text_attr(person, "ИННЮЛ")
            or _element_text_attr(person, "ИНН")
            or _element_text_attr(person, "Идентиф")
        )
        if inn:
            row["контрагент_инн"] = inn
        if "контрагент_тип_лица" not in row:
            row["контрагент_тип_лица"] = (
                "ИП" if _local_tag(person.tag) == "СвИП" else "ФЛ"
            )
    short_name = _element_text_attr(element, "СокрНаим")
    if short_name:
        row["контрагент_название"] = short_name
        if "контрагент_тип_лица" not in row:
            row["контрагент_тип_лица"] = "ЮЛ"
    address = _xml_address_text(element)
    if address:
        row["контрагент_адрес"] = address
    phone = _xml_phone_text(element)
    if phone:
        row["контрагент_телефон"] = phone
    if not (
        row.get("контрагент_инн")
        or row.get("контрагент_название")
        or row.get("контрагент_фио")
    ):
        return {}
    return row


def parse_forwarder_order_xml(data: bytes) -> dict[str, list[dict[str, str]]]:
    """Разобрать XML поручения экспедитору (ПоручениеЭкспедитору, 5.01).

    Возвращает {ключ вкладки: [строки полей]}: контрагенты (заказчик,
    экспедитор, грузоотправитель/получатель), груз (все ОпГруз всех СвГруз),
    маршрут (приём/выдача, даты, координаты) и требования к транспорту
    (вид транспорта, тип кузова, грузоподъёмность и объём из описания).
    Битый XML — {}.
    """
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return {}
    sod = _first_element(root, "СодИнфКлнт")
    if sod is None:
        # Встречаются и вложения в структуре заявки — поддерживаем её же.
        legacy = parse_transport_order_xml(data)
        return {tab: [row] for tab, row in legacy.items() if row}

    cargo_rows: list[dict[str, str]] = []
    route: dict[str, str] = {}
    vehicle_req: dict[str, str] = {}
    party_rows: list[dict[str, str]] = []
    seen_party_inns: set[str] = set()
    gruz_blocks = [
        element for element in sod.iter() if _local_tag(element.tag) == "СвГруз"
    ]

    def add_party(element: Optional[ET.Element], role: str) -> None:
        row = _xml_party_row(element, role)
        if not row:
            return
        inn = "".join(
            ch for ch in str(row.get("контрагент_инн") or "") if ch.isdigit()
        )
        if inn and inn in seen_party_inns:
            return
        if inn:
            seen_party_inns.add(inn)
        party_rows.append(row)

    add_party(_first_element(sod, "СвКлнт"), "Заказчик")
    add_party(_first_element(sod, "СвЭксп"), "Экспедитор")
    if gruz_blocks:
        add_party(_first_element(gruz_blocks[0], "СвГО"), "Грузоотправитель")
        add_party(_first_element(gruz_blocks[0], "СвГП"), "Грузополучатель")

    for index, gruz in enumerate(gruz_blocks):
        opis_blocks = [
            child for child in gruz if _local_tag(child.tag) == "ОпГруз"
        ] or [
            element
            for element in gruz.iter()
            if _local_tag(element.tag) == "ОпГруз"
        ]
        for opis in opis_blocks:
            row: dict[str, str] = {}
            for xml_attr, field_key in (
                ("НаимГруз", "наименование"),
                ("КолМестГр", "количество_мест"),
                ("КолГрМест", "количество_мест"),
                ("Объем", "объем"),
                ("СостГруз", "состояние_груза"),
                ("ВидТар", "вид_тары"),
                ("СпУпак", "способ_упаковки"),
            ):
                value = _element_text_attr(opis, xml_attr)
                if value and field_key not in row:
                    row[field_key] = value
            ves = _first_element(opis, "ВесГруз")
            if ves is not None:
                for xml_attr, field_key in (
                    ("ВесБрутто", "масса_брутто"),
                    ("ВесНетто", "масса_нетто"),
                ):
                    value = _element_text_attr(ves, xml_attr)
                    if value:
                        row[field_key] = value
            if not row.get("масса_брутто"):
                mass_el = _first_element(opis, "ПлМасГруз") or _first_element(
                    opis, "МасГруз"
                )
                value = _element_text_attr(mass_el, "МасБрутЗнач")
                if value:
                    row["масса_брутто"] = value
            dims = (
                _first_element(opis, "ГабарУпак")
                or _first_element(opis, "РазмерГрМест")
                or _first_element(opis, "Габар")
            )
            if dims is not None:
                parts = [
                    _element_text_attr(dims, attr)
                    for attr in ("ДлЗнач", "ШирЗнач", "ВысЗнач")
                ]
                parts = [part for part in parts if part]
                if parts:
                    row["габариты"] = " × ".join(parts)
            if row:
                cargo_rows.append(row)

        if index == 0:
            load_date = _xml_date_text(
                _element_text_attr(gruz, "ДатОтгрС")
                or _element_text_attr(gruz, "ДатОтгрПо")
            )
            unload_date = _xml_date_text(
                _element_text_attr(gruz, "ДатДостГрС")
                or _element_text_attr(gruz, "ДатДостГрПо")
            )
            if load_date:
                route["дата_погрузки"] = load_date
            if unload_date:
                route["дата_выгрузки"] = unload_date
            load_el = _first_element(gruz, "АдрГруз")
            unload_el = _first_element(gruz, "АдрПунктНазн")
            load_addr = _xml_address_text(load_el)
            unload_addr = _xml_address_text(unload_el)
            if load_addr:
                route["точка_загрузки"] = load_addr
            if unload_addr:
                route["точка_выгрузки"] = unload_addr
            lat, lon = _xml_coords(load_el)
            if lat:
                route["широта_загрузки"] = lat
            if lon:
                route["долгота_загрузки"] = lon
            lat, lon = _xml_coords(unload_el)
            if lat:
                route["широта_выгрузки"] = lat
            if lon:
                route["долгота_выгрузки"] = lon

        for transport in [
            child for child in gruz if _local_tag(child.tag) == "СвТС"
        ]:
            kind = _element_text_attr(transport, "ВидТС")
            if kind and "тип" not in vehicle_req:
                mapped = _VEHICLE_KIND_CODES.get(kind)
                if mapped:
                    vehicle_req["тип"] = mapped
                elif not kind.isdigit():
                    vehicle_req["тип"] = kind
            for xml_attr, field_key in (
                ("ТипКузов", "тип_тс"),
                ("Тип", "тип_тс"),
                ("Грузопод", "грузоподъемность"),
                ("Вместим", "объем_кузова"),
            ):
                value = _element_text_attr(transport, xml_attr)
                if value and field_key not in vehicle_req:
                    vehicle_req[field_key] = value
                    if field_key == "тип_тс":
                        # В свободном описании кузова часто пишут
                        # «1т, 12м3, Закрытый кузов» — вытаскиваем числа
                        # в отдельные поля требования.
                        capacity = _CAPACITY_RE.search(value)
                        if capacity and "грузоподъемность" not in vehicle_req:
                            vehicle_req["грузоподъемность"] = _number_text(
                                capacity.group(1)
                            )
                        volume = _VOLUME_RE.search(value)
                        if volume and "объем_кузова" not in vehicle_req:
                            vehicle_req["объем_кузова"] = _number_text(
                                volume.group(1)
                            )

    if not cargo_rows and not route and not vehicle_req and not party_rows:
        legacy = parse_transport_order_xml(data)
        return {tab: [row] for tab, row in legacy.items() if row}

    result: dict[str, list[dict[str, str]]] = {}
    if party_rows:
        result["counterparties"] = party_rows
    if cargo_rows:
        result["cargo"] = cargo_rows
    if route:
        result["route"] = [route]
    if vehicle_req:
        result["vehicle_requirements"] = [vehicle_req]
    return result


def _download_forwarder_xml(document_id: str) -> Optional[bytes]:
    """Скачать XML вложения «ПоручениеЭкспедитору» из карточки Saby."""
    token = get_saby_token(use_mock=False)
    card = call_saby_method(
        token,
        "СБИС.ПрочитатьДокумент",
        {"Документ": {"Идентификатор": document_id}},
        use_mock=False,
    )
    attachments = card.get("Вложение") or []
    candidates = [
        item
        for item in attachments
        if isinstance(item, dict)
        and isinstance(item.get("Файл"), dict)
        and item["Файл"].get("Ссылка")
    ]
    if not candidates:
        return None

    def score(attachment: dict[str, Any]) -> int:
        type_name = str(attachment.get("Тип") or "")
        file_info = attachment.get("Файл") or {}
        filename = str(file_info.get("Имя") or "").casefold()
        if "поручени" in type_name.casefold():
            return 3
        if type_name in ("ForwarderESD", "ЭПД") or ".xml" in filename:
            return 2
        return 1

    attachment = max(candidates, key=score)
    url = str((attachment.get("Файл") or {}).get("Ссылка") or "")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "X-SBISAccessToken": token},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        raw = response.read()
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                names = [
                    name for name in archive.namelist() if name.lower().endswith(".xml")
                ]
                if not names:
                    return None
                return archive.read(names[0])
        except zipfile.BadZipFile:
            return None
    if raw.lstrip()[:1] == b"<":
        return raw
    return None


def pull_forwarder_order_fields(
    session: Session, deal_id: int, saby_doc_id: str
) -> int:
    """Подтянуть поля поручения экспедитору из XML вложения Saby.

    Заполняет груз, маршрут и требования к транспорту; ручные значения не
    перетираются (merge_external_rows), повторный вызов идемпотентен.
    """
    try:
        data = _download_forwarder_xml(saby_doc_id)
    except Exception:  # noqa: BLE001 — подтягивание полей не должно ронять импорт
        return 0
    if not data:
        return 0
    parsed = parse_forwarder_order_xml(data)
    changed = 0
    for tab_key, rows in parsed.items():
        if not rows:
            continue
        if tab_key == TAB_KEY:
            existing_rows = {
                str(row.get("контрагент_инн") or "").strip(): row
                for row in transport_service._tab_rows(session, deal_id, TAB_KEY)
            }
            adjusted: list[dict[str, str]] = []
            for row in rows:
                item = dict(row)
                old = existing_rows.get(
                    str(item.get("контрагент_инн") or "").strip()
                )
                if old:
                    # Короткое название/роль из карточки Saby важнее полного
                    # названия из XML; остальные реквизиты дополняем.
                    if old.get("контрагент_название") and item.get(
                        "контрагент_название"
                    ):
                        item.pop("контрагент_название", None)
                    if old.get("контрагент_фио") and item.get("контрагент_фио"):
                        item.pop("контрагент_фио", None)
                    if old.get("контрагент_роль"):
                        item.pop("контрагент_роль", None)
                adjusted.append(item)
            rows = adjusted
        changed += deal_fields.merge_external_rows(
            session, deal_id, tab_key, rows
        )
    if changed:
        # Обновляем снимок полей в документах заказа (ЭТрН только дополняем
        # недостающими ключами), чтобы JSON содержал свежие данные из ПЭ.
        documents = session.exec(
            select(TransportDocument).where(
                TransportDocument.deal_id == deal_id
            )
        ).all()
        for document in documents:
            transport_service.refresh_document_payload_snapshot(
                session, document
            )
        session.commit()
    return changed


def _safe_name(text: str) -> str:
    """Оставить в имени файла только безопасные символы."""
    return re.sub(r"[^0-9A-Za-zА-Яа-яЁё._-]+", "_", str(text)).strip("_")
