"""Автомаршрутизация документов в разделы по распознанному типу.

Это вспомогательный инструмент для тестирования: вручную раскладывать каждый
документ по разделам при многократных прогонах неудобно. Сценарий берёт уже
сохранённый тип документа (ручные типы не перезаписываются) и переносит
документ в раздел по карте `TYPE_TO_TAB` из `doc_routing`. После переноса поля
сделки пересобираются из всех документов, ручные значения полей сохраняются.

Обычная загрузка через интерфейс не затрагивается: там раздел выбирает человек.

По умолчанию dry-run:
    .venv\\Scripts\\python.exe auto_route_documents.py
Применение (все сделки или выбранные):
    .venv\\Scripts\\python.exe auto_route_documents.py --apply
    .venv\\Scripts\\python.exe auto_route_documents.py --deals 19-27 --apply
"""

import argparse
import copy
import sys
from collections import defaultdict
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlmodel import Session, select  # noqa: E402

from app.database import engine  # noqa: E402
from app.field_schema import TAB_BY_KEY  # noqa: E402
from app.models import DealFields, Document  # noqa: E402
from app.services import deal_fields  # noqa: E402
from app.services.doc_routing import route_for_document  # noqa: E402
from app.services.manual_fields import capture_manual, restore_manual  # noqa: E402


def parse_deals(value: str | None) -> list[int] | None:
    """Разобрать список сделок вида '19-27' или '27,21'. None — все сделки."""
    if not value:
        return None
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", default=None, help="Сделки: 19-27 или 27,21")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Применить переносы. Без флага только показать результат.",
    )
    args = parser.parse_args()
    deal_ids = parse_deals(args.deals)

    with Session(engine) as session:
        statement = select(Document)
        if deal_ids is not None:
            statement = statement.where(Document.deal_id.in_(deal_ids))
        documents = session.exec(statement.order_by(Document.deal_id, Document.id)).all()

        moves: list[tuple[Document, str]] = []
        for document in documents:
            expected = route_for_document(document.doc_type, document.ocr_text)
            if expected and document.tab_key != expected:
                moves.append((document, expected))

        print(
            f"Документов: {len(documents)}, переносов: {len(moves)}, "
            f"режим: {'ПРИМЕНЕНИЕ' if args.apply else 'dry-run'}"
        )
        print("-" * 108)
        print(f"{'Сделка':<7}{'ID':>5}  {'Файл':<46}{'Тип':<12}{'Было':<16}{'Стало':<16}")
        print("-" * 108)
        for document, expected in moves:
            old = TAB_BY_KEY.get(document.tab_key or "", {}).get(
                "label", document.tab_key or "Другое"
            )
            new = TAB_BY_KEY[expected]["label"]
            print(
                f"{document.deal_id:<7}{document.id:>5}  {document.filename[:46]:<46}"
                f"{(document.doc_type or '—')[:11]:<12}{old:<16}{new:<16}"
            )
        print("-" * 108)

        if not moves:
            print("Переносов не требуется.")
            return
        if not args.apply:
            print("Это был dry-run. Чтобы применить, добавьте --apply.")
            return

        by_deal: dict[int, list[tuple[Document, str]]] = defaultdict(list)
        for document, expected in moves:
            by_deal[document.deal_id].append((document, expected))

        for deal_id in sorted(by_deal):
            record = session.get(DealFields, deal_id)
            captured = capture_manual(record)
            old_rows = copy.deepcopy(record.rows) if record else None
            old_counts = deal_fields.get_tab_counts(session, deal_id)

            fresh = deal_fields.empty_payload(deal_id)
            if record is None:
                record = DealFields(deal_id=deal_id, rows=fresh)
                session.add(record)
            else:
                record.rows = fresh
            session.add(record)
            session.commit()

            for document, expected in by_deal[deal_id]:
                document.tab_key = expected
                session.add(document)

            deal_docs = session.exec(
                select(Document)
                .where(Document.deal_id == deal_id)
                .order_by(Document.id)
            ).all()
            for document in deal_docs:
                if document.tab_key:
                    deal_fields.merge_document(
                        session, deal_id, document, document.tab_key
                    )

            restored = restore_manual(session, deal_id, captured)
            counts = deal_fields.get_tab_counts(session, deal_id)

            # Если извлечение недоступно (например, закончился баланс LLM),
            # не оставляем сделку с пустыми полями вместо прежних данных.
            if old_rows is not None and sum(old_counts.values()) > 0 and not any(
                counts.values()
            ):
                record = session.get(DealFields, deal_id)
                if record is not None:
                    record.rows = old_rows
                    session.add(record)
                    session.commit()
                counts = old_counts
                print(
                    f"Сделка {deal_id}: извлечение полей не удалось, "
                    f"прежние значения восстановлены"
                )

            print(
                f"Сделка {deal_id}: перенесено {len(by_deal[deal_id])}, "
                f"ручных полей восстановлено {restored}, записи {counts}"
            )

        session.commit()
        print("Разделы обновлены. Сделки и файлы не удалялись.")


if __name__ == "__main__":
    main()
