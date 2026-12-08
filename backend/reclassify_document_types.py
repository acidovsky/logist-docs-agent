"""Переклассификация уже загруженных документов без перезагрузки сделок.

По умолчанию только показывает, что изменится (dry-run). Применение:
    .venv\\Scripts\\python.exe reclassify_document_types.py --apply

Можно ограничить сделки: --deals 19-27 или --deals 27,25,20.
Ручные типы (doc_type_manual=True) не трогаются.
"""

import argparse
from collections import defaultdict
from pathlib import Path

# Скрипт запускается из каталога backend, как и uvicorn.
if str(Path(__file__).resolve().parent) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(Path(__file__).resolve().parent))

from sqlmodel import Session, select  # noqa: E402

from app.database import engine  # noqa: E402
from app.document_types import DOCUMENT_TYPES, OTHER_TYPE  # noqa: E402
from app.models import Document  # noqa: E402
from app.services.classifier import classify_document  # noqa: E402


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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--deals",
        default="19-27",
        help="Сделки для переклассификации: 19-27 или 27,25,20",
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
            .order_by(Document.deal_id, Document.filename)
        ).all()

        by_deal: dict[int, list[Document]] = defaultdict(list)
        for document in documents:
            by_deal[document.deal_id].append(document)

        changes = 0
        skipped_manual = 0
        other_before = sum(1 for d in documents if d.doc_type == OTHER_TYPE)
        other_after = 0

        print(
            f"Сделок: {len(deal_ids)}, документов: {len(documents)}, "
            f"режим: {'ПРИМЕНЕНИЕ' if args.apply else 'dry-run'}"
        )
        print("-" * 118)
        print(
            f"{'Сделка':<7}{'Имя файла':<48}{'Было':<24}"
            f"{'Стало':<24}{'Источник':<10}Уверенность"
        )
        print("-" * 118)

        for deal_id in sorted(by_deal):
            deal_docs = by_deal[deal_id]
            # Снимок типов до прогона: иначе результат зависит от порядка
            # документов, потому что соседи меняются прямо в цикле.
            original_types = {d.id: d.doc_type for d in deal_docs}
            all_types = [t for t in original_types.values() if t]

            for document in deal_docs:
                if document.doc_type_manual:
                    skipped_manual += 1
                    other_after += 1 if document.doc_type == OTHER_TYPE else 0
                    continue

                # Соседи из того же раздела важнее остальных документов сделки.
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

                result = classify_document(
                    document.ocr_text or "",
                    DOCUMENT_TYPES,
                    filename=document.filename,
                    tab_key=document.tab_key,
                    neighbor_types=neighbors,
                    use_llm=False,
                )
                new_type = result["type"]

                # Контекст раздела — это догадка для неопознанных документов,
                # а не повод перезаписывать уже определённый рабочий тип.
                if (
                    new_type != document.doc_type
                    and document.doc_type not in (None, OTHER_TYPE)
                    and result["source"] == "context"
                ):
                    new_type = document.doc_type

                other_after += 1 if new_type == OTHER_TYPE else 0

                if new_type != document.doc_type:
                    changes += 1
                    print(
                        f"{deal_id:<7}{document.filename[:47]:<48}"
                        f"{(document.doc_type or '—')[:23]:<24}{new_type[:23]:<24}"
                        f"{result['source']:<10}{result['confidence']:.2f}"
                    )

                if args.apply:
                    document.doc_type = new_type
                    document.confidence = result["confidence"]
                    document.doc_type_source = result["source"]
                    session.add(document)

        print("-" * 118)
        print(
            f"Изменений: {changes}, пропущено ручных: {skipped_manual}, "
            f"«Другое» было: {other_before}, стало: {other_after}"
        )
        if args.apply:
            session.commit()
            print("Изменения сохранены в базу. Сделки и файлы не удалялись.")
        else:
            print("Это был dry-run. Чтобы применить, добавьте --apply.")


if __name__ == "__main__":
    main()
