"""Дозаполнить поля сделок из документов, которые ещё не дали записей.

Скрипт не удаляет документы и не перезаписывает существующие значения.
Он находит документы с разделом, на которые не ссылается ни одна запись
полей, и прогоняет для них извлечение (DeepSeek; локальный резерв Ollama —
только если включён ``OLLAMA_ENABLED``).

По умолчанию показывает план (dry-run):
    .venv\\Scripts\\python.exe refill_missing_fields.py --deals 1-31
Применение:
    .venv\\Scripts\\python.exe refill_missing_fields.py --deals 1-31 --apply
"""

import argparse
import hashlib
import sys
from collections import defaultdict
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlmodel import Session, select  # noqa: E402

from app.database import engine  # noqa: E402
from app.models import DealFields, Document  # noqa: E402
from app.services import deal_fields  # noqa: E402


def parse_deals(value: str) -> list[int]:
    """Разобрать список сделок вида '1-31' или '10,11,31'."""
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


def referenced_documents(record: DealFields | None) -> set[int]:
    """Собрать id документов, на которые ссылаются записи полей."""
    ids: set[int] = set()
    if record is None:
        return ids
    for rows in ((record.rows or {}).get("tabs") or {}).values():
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            for entry in (row.get("values") or {}).values():
                if not isinstance(entry, dict):
                    continue
                document_id = entry.get("source_document_id")
                if isinstance(document_id, int):
                    ids.add(document_id)
    return ids


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", default="1-31", help="Сделки: 1-31 или 10,11")
    parser.add_argument("--min-chars", type=int, default=40)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Применить изменения. Без флага только показать план.",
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

        total_candidates = 0
        for deal_id in sorted(by_deal):
            deal_docs = by_deal[deal_id]
            record = session.get(DealFields, deal_id)
            referenced = referenced_documents(record)
            seen_texts: set[str] = set()
            candidates: list[Document] = []
            skipped_duplicates = 0
            skipped_short = 0
            for document in deal_docs:
                if not document.tab_key or document.id in referenced:
                    continue
                text = (document.ocr_text or "").strip()
                if len(text) < args.min_chars:
                    skipped_short += 1
                    continue
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                if digest in seen_texts:
                    skipped_duplicates += 1
                    continue
                seen_texts.add(digest)
                candidates.append(document)

            if not candidates:
                continue

            total_candidates += len(candidates)
            before = deal_fields.get_tab_counts(session, deal_id)
            print("-" * 100)
            print(
                f"Сделка {deal_id}: кандидатов {len(candidates)}, "
                f"короткий OCR {skipped_short}, копии {skipped_duplicates}, "
                f"было {({k: v for k, v in before.items() if v})}"
            )
            for document in candidates:
                print(
                    f"  doc {document.id}: {document.doc_type!r} "
                    f"-> {document.tab_key}, {len(document.ocr_text or '')} симв."
                )
                if not args.apply:
                    continue
                try:
                    deal_fields.merge_document(
                        session, deal_id, document, document.tab_key
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"    ОШИБКА: {exc}", file=sys.stderr)

            if args.apply:
                after = deal_fields.get_tab_counts(session, deal_id)
                print(
                    f"  стало {({k: v for k, v in after.items() if v})}"
                )
                if after == before:
                    print(
                        "  ПРЕДУПРЕЖДЕНИЕ: новых записей нет. Проверьте "
                        "доступность модели и баланс DeepSeek."
                    )

        print("=" * 100)
        print(f"Кандидатов всего: {total_candidates}")
        if not args.apply:
            print("Это был dry-run. Поля не изменялись.")
        else:
            print("Готово.")


if __name__ == "__main__":
    main()
