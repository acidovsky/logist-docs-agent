"""Повторная обработка документов сделки: OCR, тип и поля.

Сервис используют и CLI-скрипт переобработки, и админский тестовый прогон.
Документы не удаляются и не загружаются заново: для каждого файла заново
выполняется OCR, классификация типа и извлечение полей. Ручные типы документов
и ручные значения полей сохраняются.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from sqlmodel import Session, select

from ..database import engine
from ..document_types import DOCUMENT_TYPES
from ..field_schema import TAB_BY_KEY
from ..models import Deal, DealFields, Document
from . import deal_fields
from .classifier import classify_document
from .ocr import extract_text

logger = logging.getLogger(__name__)

# Поля, по которым узнаём строку после пересборки, чтобы вернуть ручные
# значения на место и не создать дубль.
IDENTITY_HINTS = (
    "Водитель_фио",
    "Водитель_инн",
    "ву_серия_номер",
    "паспорт_серия_номер",
    "госномер",
    "вин",
    "стс_машина",
    "марка",
)


@dataclass
class ProgressEvent:
    """Сообщение о текущем шаге длительной переобработки."""

    message: str
    document: Optional[str] = None
    index: Optional[int] = None
    total: Optional[int] = None
    stage: str = ""  # ocr | fields


ProgressCallback = Callable[[ProgressEvent], None]


@dataclass
class DocumentPlan:
    """Что нужно сделать с одним документом при пересборке."""

    document_id: int
    filename: str
    tab_key: Optional[str]
    old_type: Optional[str]
    new_type: Optional[str]
    old_ocr_len: int
    new_ocr: str
    new_ocr_len: int
    confidence: float
    source: str
    ocr_failed: bool = False
    ocr_error: Optional[str] = None


@dataclass
class DealPlan:
    """План переобработки одной сделки."""

    deal_id: int
    title: str
    documents: list[DocumentPlan] = field(default_factory=list)


def is_test_deal(title: str | None) -> bool:
    """Относится ли сделка к тестовым прогонам.

    Подходят названия «Тест загрузки …» и «Прогон … сделка …». Это ровно
    те сделки, которые администратор хочет переобрабатывать одной кнопкой.
    """
    text = (title or "").casefold()
    if "тест загрузки" in text:
        return True
    return "прогон" in text and "сделка" in text


def find_test_deals(session: Session) -> list[Deal]:
    """Найти сделки тестовых прогонов в порядке идентификаторов."""
    deals = session.exec(select(Deal).order_by(Deal.id)).all()
    return [deal for deal in deals if is_test_deal(deal.title)]


def _neighbors(
    item: dict[str, Any],
    snapshot: list[dict[str, Any]],
    original_types: dict[int, Optional[str]],
    all_types: list[str],
) -> list[str]:
    """Подсказки типов от соседних документов раздела (как в старом CLI)."""
    result = [
        original_types[other["id"]]
        for other in snapshot
        if other["id"] != item["id"]
        and other["tab_key"] == item["tab_key"]
        and original_types[other["id"]]
    ]
    result += [
        doc_type
        for doc_type in all_types
        if doc_type not in result and doc_type != original_types[item["id"]]
    ]
    return result


def collect_deal_plan(
    deal_id: int,
    progress: Optional[ProgressCallback] = None,
) -> DealPlan:
    """Выполнить OCR и классификацию документов, не меняя базу.

    Сессия БД закрывается до долгого OCR, чтобы не держать транзакцию, пока
    Tesseract обрабатывает страницы.
    """
    with Session(engine) as session:
        deal = session.get(Deal, deal_id)
        if deal is None:
            raise ValueError(f"Сделка {deal_id} не найдена")
        documents = session.exec(
            select(Document)
            .where(Document.deal_id == deal_id)
            .order_by(Document.id)
        ).all()
        snapshot = [
            {
                "id": document.id,
                "filename": document.filename,
                "file_path": document.file_path,
                "tab_key": document.tab_key,
                "doc_type": document.doc_type,
                "ocr_text": document.ocr_text or "",
                "doc_type_manual": document.doc_type_manual,
                "confidence": document.confidence or 0.0,
                "doc_type_source": document.doc_type_source,
            }
            for document in documents
        ]
        original_types = {document.id: document.doc_type for document in documents}
        all_types = [value for value in original_types.values() if value]
        title = deal.title

    plan = DealPlan(deal_id=deal_id, title=title)
    total = len(snapshot)
    for index, item in enumerate(snapshot, start=1):
        if progress is not None:
            progress(
                ProgressEvent(
                    message=f"OCR: {item['filename']}",
                    document=item["filename"],
                    index=index,
                    total=total,
                    stage="ocr",
                )
            )

        new_ocr = item["ocr_text"]
        ocr_failed = False
        ocr_error: Optional[str] = None
        try:
            new_ocr = extract_text(Path(item["file_path"]))
        except Exception as exc:  # noqa: BLE001 — один файл не должен рвать прогон
            ocr_failed = True
            ocr_error = str(exc)
            logger.exception("Ошибка OCR документа %s", item["filename"])

        if item["doc_type_manual"]:
            new_type = item["doc_type"]
            confidence = item["confidence"]
            source = item["doc_type_source"] or "manual"
        else:
            neighbors = _neighbors(item, snapshot, original_types, all_types)
            result = classify_document(
                new_ocr,
                DOCUMENT_TYPES,
                filename=item["filename"],
                tab_key=item["tab_key"],
                neighbor_types=neighbors,
                use_llm=False,
            )
            new_type = result["type"]
            confidence = result["confidence"]
            source = result["source"]

        plan.documents.append(
            DocumentPlan(
                document_id=item["id"],
                filename=item["filename"],
                tab_key=item["tab_key"],
                old_type=item["doc_type"],
                new_type=new_type,
                old_ocr_len=len(item["ocr_text"]),
                new_ocr=new_ocr,
                new_ocr_len=len(new_ocr),
                confidence=confidence,
                source=source,
                ocr_failed=ocr_failed,
                ocr_error=ocr_error,
            )
        )
    return plan


def _capture_manual(record: Optional[DealFields]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Собрать ручные значения полей до пересборки данных сделки."""
    captured: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    if record is None:
        return captured
    for tab_key, rows in (record.rows or {}).get("tabs", {}).items():
        if tab_key not in TAB_BY_KEY or not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            manual = {
                key: copy.deepcopy(entry)
                for key, entry in row.get("values", {}).items()
                if isinstance(entry, dict) and entry.get("source") == "manual"
            }
            if manual:
                captured.append((tab_key, copy.deepcopy(row), manual))
    return captured


def _ocr_value_count(payload: dict[str, Any] | None) -> int:
    """Сколько значений в наборе получено распознаванием, а не вручную."""
    if not payload:
        return 0
    count = 0
    for rows in payload.get("tabs", {}).values():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            values = row.get("values", {})
            if not isinstance(values, dict):
                continue
            count += sum(
                1
                for entry in values.values()
                if isinstance(entry, dict)
                and entry.get("source") == "ocr"
                and isinstance(entry.get("value"), str)
                and entry["value"].strip()
            )
    return count


def _signature(tab_key: str, row: dict[str, Any]) -> set[str]:
    """Признаки строки, по которым можно найти её после пересборки."""
    signature: set[str] = set()
    values = row.get("values", {})
    if isinstance(values, dict):
        keys = [TAB_BY_KEY[tab_key]["identity_field"], *IDENTITY_HINTS]
        for key in keys:
            entry = values.get(key)
            if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                value = entry["value"].strip().casefold()
                if value:
                    signature.add(f"{key}:{value}")
    doc_sets = row.get("doc_sets")
    if isinstance(doc_sets, list):
        signature.update(
            f"set:{item}" for item in doc_sets if isinstance(item, str)
        )
    return signature


def _restore_manual(
    session: Session,
    deal_id: int,
    captured: list[tuple[str, dict[str, Any], dict[str, Any]]],
) -> int:
    """Вернуть ручные значения в пересобранные строки, не создавая дубли."""
    if not captured:
        return 0
    record = deal_fields.get_or_create(session, deal_id)
    payload = deal_fields._normalize_payload(copy.deepcopy(record.rows), deal_id)
    restored = 0
    for tab_key, old_row, manual in captured:
        rows = payload["tabs"].setdefault(tab_key, [])
        old_signature = _signature(tab_key, old_row)
        candidates = [
            (len(old_signature & _signature(tab_key, row)), row)
            for row in rows
        ]
        candidates.sort(key=lambda item: item[0], reverse=True)
        target = candidates[0][1] if candidates and candidates[0][0] else None
        if target is None:
            target = deal_fields._new_row(deal_id)
            target["doc_sets"] = list(old_row.get("doc_sets") or [])
            rows.append(target)
        for key, entry in manual.items():
            target["values"][key] = entry
            restored += 1
    record.rows = payload
    record.updated_at = deal_fields.utcnow()
    session.add(record)
    session.commit()
    return restored


def apply_deal_plan(
    plan: DealPlan,
    progress: Optional[ProgressCallback] = None,
) -> dict[str, Any]:
    """Записать результаты плана в базу, сохранив ручные значения.

    Если до прогона в сделке были распознанные поля, а заново извлечь не
    удалось ни одного, прежние поля возвращаются: сбой модели не должен
    обнулять карточку.
    """
    deal_id = plan.deal_id
    if not plan.documents:
        return {
            "deal_id": deal_id,
            "title": plan.title,
            "documents": 0,
            "documents_failed": 0,
            "type_changes": 0,
            "restored_manual": 0,
            "extracted_fields": 0,
            "rolled_back": False,
            "before": {},
            "after": {},
        }

    with Session(engine) as session:
        record = session.get(DealFields, deal_id)
        old_rows = copy.deepcopy(record.rows) if record is not None else None
        before = deal_fields.get_tab_counts(session, deal_id)
        before_ocr = _ocr_value_count(old_rows)
        captured = _capture_manual(record)

        fresh = deal_fields.empty_payload(deal_id)
        if record is None:
            record = DealFields(deal_id=deal_id, rows=fresh)
        else:
            record.rows = fresh
            record.updated_at = deal_fields.utcnow()
        session.add(record)
        session.commit()

        documents_failed = 0
        type_changes = 0
        total = len(plan.documents)
        for index, item in enumerate(plan.documents, start=1):
            document = session.get(Document, item.document_id)
            if document is None:
                continue
            if item.ocr_failed:
                documents_failed += 1
            if item.new_type != document.doc_type:
                type_changes += 1

            document.ocr_text = item.new_ocr or None
            document.doc_type = item.new_type
            document.confidence = item.confidence
            if not document.doc_type_manual:
                document.doc_type_source = item.source
            session.add(document)
            session.commit()

            if document.tab_key:
                if progress is not None:
                    progress(
                        ProgressEvent(
                            message=f"Поля: {document.filename}",
                            document=document.filename,
                            index=index,
                            total=total,
                            stage="fields",
                        )
                    )
                try:
                    deal_fields.merge_document(
                        session, deal_id, document, document.tab_key
                    )
                except Exception:  # noqa: BLE001
                    logger.exception(
                        "Не удалось извлечь поля из документа %s", document.id
                    )

        restored_manual = _restore_manual(session, deal_id, captured)
        after = deal_fields.get_tab_counts(session, deal_id)
        current = session.get(DealFields, deal_id)
        after_ocr = _ocr_value_count(current.rows if current is not None else None)
        rolled_back = False
        if before_ocr and not after_ocr and old_rows:
            # Ни одно значение не удалось извлечь заново: не теряем прежние
            # распознанные поля (например, при ошибке доступа к DeepSeek).
            record = session.get(DealFields, deal_id)
            if record is not None:
                record.rows = old_rows
                record.updated_at = deal_fields.utcnow()
                session.add(record)
                session.commit()
            after = deal_fields.get_tab_counts(session, deal_id)
            rolled_back = True
        extracted_fields = sum(after.values())

    return {
        "deal_id": deal_id,
        "title": plan.title,
        "documents": len(plan.documents),
        "documents_failed": documents_failed,
        "type_changes": type_changes,
        "restored_manual": restored_manual,
        "extracted_fields": extracted_fields,
        "rolled_back": rolled_back,
        "before": {key: value for key, value in before.items() if value},
        "after": {key: value for key, value in after.items() if value},
    }


def reprocess_deal(
    deal_id: int,
    progress: Optional[ProgressCallback] = None,
) -> dict[str, Any]:
    """Полный цикл переобработки одной сделки."""
    plan = collect_deal_plan(deal_id, progress)
    return apply_deal_plan(plan, progress)
