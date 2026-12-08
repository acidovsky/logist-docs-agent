"""Повторный OCR, классификация и заполнение полей уже загруженных сделок.

Файлы и сделки не удаляются и не загружаются заново. Ручные типы документов
(doc_type_manual=True) и ручные значения полей (source=manual) сохраняются.
Перед применением данные полей пересобираются заново из всех документов сделки,
поэтому не появляются дубли сущностей ни в одном разделе (контрагенты,
водители, транспорт, груз, маршрут, стоимость, события, перевозки). Строки из
вторых страниц одного документа (например, СТС) объединяются в одну запись.

По умолчанию показываются изменения (dry-run):
    .venv\\Scripts\\python.exe reocr_and_refill.py
Применение:
    .venv\\Scripts\\python.exe reocr_and_refill.py --apply

Можно ограничить сделки: --deals 23,24 или --deals 19-27.
"""

import argparse
import copy
from collections import defaultdict
from pathlib import Path
import sys
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlmodel import Session, select  # noqa: E402

from app.database import engine  # noqa: E402
from app.document_types import DOCUMENT_TYPES  # noqa: E402
from app.field_schema import FIELD_TABS, TAB_BY_KEY  # noqa: E402
from app.models import DealFields, Document  # noqa: E402
from app.services import deal_fields  # noqa: E402
from app.services.classifier import classify_document  # noqa: E402
from app.services.ocr import extract_text  # noqa: E402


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


def parse_deals(value: str) -> list[int]:
    """Разобрать список сделок вида '19-27' или '27,25,20'."""
    result: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            result.update(range(int(start), int(end) + 1))
        else:
            result.add(int(part))
    return sorted(result)


def _capture_manual(record: DealFields | None) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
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
        signature.update(f"set:{item}" for item in doc_sets if isinstance(item, str))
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--deals",
        default="19-27",
        help="Сделки для переобработки: 19-27 или 23,24",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Применить изменения. Без флага только показать результат.",
    )
    args = parser.parse_args()
    deal_ids = parse_deals(args.deals)

    with Session(engine) as session:
        documents = session.exec(
            select(Document)
            .where(Document.deal_id.in_(deal_ids))
            .order_by(Document.deal_id, Document.id)
        ).all()

        by_deal: dict[int, list[Document]] = defaultdict(list)
        for document in documents:
            by_deal[document.deal_id].append(document)

        print(
            f"Сделок: {len(by_deal)}, документов: {len(documents)}, "
            f"режим: {'ПРИМЕНЕНИЕ' if args.apply else 'dry-run'}"
        )
        print("-" * 116)
        print(
            f"{'Сделка':<7}{'Имя файла':<46}{'Тип было':<22}"
            f"{'Тип стало':<22}{'OCR было':>10}{'OCR стало':>10}"
        )
        print("-" * 116)

        ocr_changes = 0
        type_changes = 0
        skipped_manual = 0
        failed_ocr = 0
        plans: list[tuple[int, list[Document], dict[int, dict[str, Any]]]] = []

        for deal_id in sorted(by_deal):
            deal_docs = by_deal[deal_id]
            original_types = {d.id: d.doc_type for d in deal_docs}
            all_types = [t for t in original_types.values() if t]
            results: dict[int, dict[str, Any]] = {}

            for document in deal_docs:
                neighbors = [
                    original_types[d.id]
                    for d in deal_docs
                    if d.id != document.id
                    and d.tab_key == document.tab_key
                    and original_types[d.id]
                ]
                neighbors += [
                    t
                    for t in all_types
                    if t not in neighbors and t != original_types[document.id]
                ]

                try:
                    new_ocr = extract_text(Path(document.file_path))
                except Exception as exc:
                    failed_ocr += 1
                    new_ocr = document.ocr_text or ""
                    print(f"ОШИБКА OCR {document.filename}: {exc}", file=sys.stderr)

                if document.doc_type_manual:
                    skipped_manual += 1
                    new_type = document.doc_type
                    result = {
                        "type": new_type,
                        "confidence": document.confidence or 0.0,
                        "source": document.doc_type_source or "manual",
                    }
                else:
                    result = classify_document(
                        new_ocr,
                        DOCUMENT_TYPES,
                        filename=document.filename,
                        tab_key=document.tab_key,
                        neighbor_types=neighbors,
                        use_llm=False,
                    )
                    new_type = result["type"]

                results[document.id] = {
                    "ocr": new_ocr,
                    "type": new_type,
                    "confidence": result["confidence"],
                    "source": result["source"],
                }

                old_len = len(document.ocr_text or "")
                new_len = len(new_ocr)
                if new_ocr != (document.ocr_text or ""):
                    ocr_changes += 1
                if new_type != document.doc_type:
                    type_changes += 1
                if new_ocr != (document.ocr_text or "") or new_type != document.doc_type:
                    print(
                        f"{deal_id:<7}{document.filename[:45]:<46}"
                        f"{(document.doc_type or '—')[:21]:<22}{new_type[:21]:<22}"
                        f"{old_len:>10}{new_len:>10}"
                    )

            plans.append((deal_id, deal_docs, results))

        print("-" * 116)
        print(
            f"Изменения OCR: {ocr_changes}, типа: {type_changes}, "
            f"ошибки OCR: {failed_ocr}, ручные типы: {skipped_manual}"
        )

        if not args.apply:
            print("Это был dry-run. Поля сделок не пересобирались.")
            print("Чтобы применить, добавьте --apply.")
            return

        for deal_id, deal_docs, results in plans:
            record = session.get(DealFields, deal_id)
            captured = _capture_manual(record)

            # Пересобираем поля заново из всех документов, чтобы старые
            # распознанные значения не оставались в сделке и не дублировали
            # новые строки.
            fresh = deal_fields.empty_payload(deal_id)
            if record is None:
                record = DealFields(deal_id=deal_id, rows=fresh)
                session.add(record)
            else:
                record.rows = fresh
            session.add(record)
            session.commit()

            for document in deal_docs:
                planned = results[document.id]
                document.ocr_text = planned["ocr"] or None
                document.doc_type = planned["type"]
                document.confidence = planned["confidence"]
                if not document.doc_type_manual:
                    document.doc_type_source = planned["source"]
                session.add(document)
                if document.tab_key:
                    deal_fields.merge_document(
                        session, deal_id, document, document.tab_key
                    )

            restored = _restore_manual(session, deal_id, captured)
            counts = deal_fields.get_tab_counts(session, deal_id)
            print(f"Сделка {deal_id}: восстановлено ручных полей {restored}, записи {counts}")

        session.commit()
        print("Изменения сохранены. Сделки и файлы не удалялись.")


if __name__ == "__main__":
    main()
