"""Транспортные накладные из Saby: список и скачивание файлов.

Скрипт работает с реальным Saby по ключам приложения (окружение или
`.saby.local.json`) и не требует внешних библиотек.

Примеры:

    python saby_trn.py                        # последние ТрН за год
    python saby_trn.py --all                  # все ТрН из выборки
    python saby_trn.py --from 01.01.2026      # свой период
    python saby_trn.py --number 2             # найти по номеру
    python saby_trn.py --download 2           # скачать PDF, XML и карточку
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from xml.etree import ElementTree

from saby_client import (
    SabyError,
    call_saby_method,
    get_saby_token,
    has_real_credentials,
)

DOC_TYPE = "ConsignmentNote"
DEFAULT_OUT = "saby_docs"
# В архив Saby кладёт несколько XML: информацию грузоотправителя, перевозчика
# и грузополучателя. Основные реквизиты ТрН — в файле грузоотправителя.
MAIN_TRN_MARKER = "информация грузоотправителя"


def _date(value: dt.date) -> str:
    return value.strftime("%d.%m.%Y")


def list_trn(token: str, date_from: str, date_to: str, direction: str = "Входящий") -> list[dict]:
    """Возвращает документы типа «Транспортная накладная» за период."""
    result = call_saby_method(
        token,
        "СБИС.СписокДокументов",
        {
            "Фильтр": {
                "Тип": DOC_TYPE,
                "Направление": direction,
                "ДатаС": date_from,
                "ДатаПо": date_to,
            }
        },
        use_mock=False,
    )
    documents = result.get("Документ") or []
    if isinstance(documents, dict):
        documents = [documents]
    return documents


def _contractor_name(document: dict) -> str:
    contractor = document.get("Контрагент") or {}
    for key in ("СвЮЛ", "СвФЛ"):
        party = contractor.get(key) or {}
        if party.get("Название") or party.get("НазваниеПолное"):
            return party.get("Название") or party.get("НазваниеПолное")
    return "—"


def print_table(documents: list[dict], limit: int | None) -> None:
    """Печатает список ТрН в виде таблицы."""
    if not documents:
        print("Транспортных накладных за выбранный период не найдено.")
        return

    shown = documents if limit is None else documents[:limit]
    print(f"Найдено ТрН: {len(documents)}" + (f", показаны {len(shown)}" if len(shown) < len(documents) else ""))
    print()
    print(f"{'№':>4}  {'Номер':<14} {'Дата':<11} {'Состояние':<32} Контрагент")
    print("-" * 110)
    for index, document in enumerate(shown, 1):
        state = (document.get("Состояние") or {}).get("Название") or "—"
        print(
            f"{index:>4}  {str(document.get('Номер') or '—'):<14} "
            f"{str(document.get('Дата') or '—'):<11} {state[:32]:<32} {_contractor_name(document)}"
        )
    print()
    print("Скачать документ:  python saby_trn.py --download <номер>")


def select_documents(documents: list[dict], number: str | None) -> list[dict]:
    """Отбирает документы по номеру (точное совпадение, затем вхождение)."""
    if not number:
        return documents
    exact = [doc for doc in documents if str(doc.get("Номер")) == number]
    if exact:
        return exact
    partial = [doc for doc in documents if number in str(doc.get("Номер"))]
    return partial


def read_document(token: str, document_id: str) -> dict:
    """Возвращает полную карточку документа, включая ссылки на файлы."""
    return call_saby_method(
        token,
        "СБИС.ПрочитатьДокумент",
        {"Документ": {"Идентификатор": document_id}},
        use_mock=False,
    )


def _safe_name(text: str) -> str:
    return re.sub(r"[^0-9A-Za-zА-Яа-яЁё._-]+", "_", text).strip("_")


def download(url: str, token: str, path: str, attempts: int = 12, delay: float = 3.0) -> None:
    """Скачивает файл по ссылке Saby, дожидаясь готовности на стороне сервиса."""
    last_error = "не удалось скачать файл"
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0", "X-SBISAccessToken": token},
        )
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                data = response.read()
            with open(path, "wb") as handle:
                handle.write(data)
            print(f"  сохранено: {path} ({len(data)} байт)")
            return
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            last_error = f"HTTP {exc.code}: {body[:200]}"
            if exc.code == 500 and "формиру" in body.lower():
                print(f"  попытка {attempt}: файл ещё формируется, ждём {delay:.0f} с")
                time.sleep(delay)
                continue
            raise RuntimeError(last_error) from exc
    raise RuntimeError(last_error)


def _zip_text(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> str | None:
    """Читает XML из архива, подбирая кодировку по XML-заголовку."""
    raw = archive.read(info)
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def _party(element: ElementTree.Element | None) -> dict:
    """Достаёт ИНН, КПП и название из блока реквизитов участника."""
    if element is None:
        return {}
    for tag in ("СвЮЛУч", "СвФЛУч", "СвИП"):
        node = element.find(f".//{tag}")
        if node is None:
            continue
        name = node.get("НаимОрг") or " ".join(
            filter(None, [node.get("Фамилия"), node.get("Имя"), node.get("Отчество")])
        )
        return {
            "название": name,
            "ИНН": node.get("ИННЮЛ") or node.get("ИННФЛ") or node.get("ИНН"),
            "КПП": node.get("КПП"),
        }
    return {}


def _address(element: ElementTree.Element | None) -> str:
    if element is None:
        return ""
    address = element.find(".//АдрРФ")
    if address is None:
        address = element.find(".//Адрес")
    if address is None:
        return ""
    name = address.findtext("НаимОрг") or ""
    parts = [
        address.get("Индекс"),
        address.get("Район"),
        address.get("Город"),
        address.get("Улица"),
        f"д. {address.get('Дом')}" if address.get("Дом") else None,
        address.get("Кварт"),
    ]
    result = [part for part in [name] + parts if part]
    # В XML район часто записан как «город Воронеж», а город — «Воронеж».
    if len(result) > 2 and result[1].lower().endswith(result[2].lower()):
        del result[1]
    return ", ".join(result)


def print_trn_summary(archive_path: str) -> None:
    """Печатает ключевые реквизиты ТрН из скачанного XML-архива."""
    with zipfile.ZipFile(archive_path) as archive:
        main = None
        for info in archive.infolist():
            if not info.filename.lower().endswith(".xml"):
                continue
            text = _zip_text(archive, info)
            if text and MAIN_TRN_MARKER in text:
                main = text
                break
        if main is None:
            print("  в архиве не найден XML грузоотправителя")
            return
        root = ElementTree.fromstring(main)
        content = root.find("Документ/СодИнфГО")
        if content is None:
            print("  не удалось разобрать XML грузоотправителя")
            return

        print()
        print("Реквизиты из XML:")
        print(f"  ТрН: № {content.get('НомерТрН')} от {content.get('ДатаТрН')}")
        print(f"  заказ: № {content.get('НомЗак')} от {content.get('ДатаЗак')}")
        print(f"  УИД: {content.get('УИД_ТрН')}")

        for label, tag in (
            ("Грузоотправитель", "СвГО"),
            ("Грузополучатель", "СвГП"),
            ("Перевозчик", "СвПер"),
        ):
            block = content.find(tag)
            party = _party(block)
            if party.get("название") or party.get("ИНН"):
                inn = party.get("ИНН") or "—"
                kpp = f", КПП {party['КПП']}" if party.get("КПП") else ""
                print(f"  {label}: {party.get('название') or '—'} (ИНН {inn}{kpp})")
                address = _address(block)
                if address:
                    print(f"    адрес: {address}")

        vehicle = content.find("СвТС/ТС")
        if vehicle is not None:
            brand = vehicle.find("ПарТС")
            mark = brand.get("Марка") if brand is not None else ""
            kind = brand.get("Тип") if brand is not None else ""
            print(f"  транспорт: {vehicle.get('РегНомер') or '—'} {mark or ''} {kind or ''}".rstrip())

        # Сведения о водителе лежат в блоке «СвВодит» с вложенным «ФИО».
        driver = content.find("СвВодит")
        if driver is not None:
            person = driver.find("ФИО")
            if person is not None:
                name = " ".join(
                    filter(None, [person.get("Фамилия"), person.get("Имя"), person.get("Отчество")])
                )
                print(f"  водитель: {name} (ИНН {driver.get('ИННФЛ') or '—'})")

        cargo = content.find("СвГруз/ОпГруз")
        if cargo is not None:
            mass = cargo.find("ПлМасГруз")
            mass_value = mass.get("МасБрутЗнач") if mass is not None else None
            print(
                f"  груз: {cargo.get('НаимГруз') or '—'}, "
                f"мест {cargo.get('КолМестГр') or '—'}, "
                f"объём {cargo.get('Объем') or '—'} м³, "
                f"брутто {mass_value or '—'} кг"
            )


def download_trn(token: str, document: dict, out_dir: str) -> None:
    """Скачивает карточку, PDF и XML-архив одной транспортной накладной."""
    document_id = document.get("Идентификатор")
    if not document_id:
        raise RuntimeError("в документе нет идентификатора")

    print(f"Документ: {document.get('Название')} ({document_id})")
    card = read_document(token, document_id)
    number = card.get("Номер") or document.get("Номер") or "бн"
    date = card.get("Дата") or document.get("Дата") or "бд"
    base = _safe_name(f"ТрН_{number}_{date}")

    os.makedirs(out_dir, exist_ok=True)

    if card.get("СсылкаНаPDF"):
        print("PDF:")
        download(card["СсылкаНаPDF"], token, os.path.join(out_dir, base + ".pdf"))
    else:
        print("PDF: ссылка отсутствует")

    archive_path = os.path.join(out_dir, base + "_xml.zip")
    if card.get("СсылкаНаАрхив"):
        print("XML-архив:")
        download(card["СсылкаНаАрхив"], token, archive_path)
        try:
            print_trn_summary(archive_path)
        except Exception as exc:  # разбор XML не должен ломать скачивание
            print(f"  не удалось разобрать архив: {type(exc).__name__}: {exc}")
    else:
        print("XML-архив: ссылка отсутствует")

    card_path = os.path.join(out_dir, base + ".json")
    with open(card_path, "w", encoding="utf-8") as handle:
        json.dump(card, handle, ensure_ascii=False, indent=2)
    print(f"Карточка: {card_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Транспортные накладные из Saby")
    parser.add_argument("--from", dest="date_from", help="дата начала, ДД.ММ.ГГГГ")
    parser.add_argument("--to", dest="date_to", help="дата окончания, ДД.ММ.ГГГГ")
    parser.add_argument("--direction", default="Входящий", choices=["Входящий", "Исходящий"])
    parser.add_argument("--all", action="store_true", help="показать все документы выборки")
    parser.add_argument("--limit", type=int, default=10, help="сколько строк показать (по умолчанию 10)")
    parser.add_argument("--number", help="номер ТрН для поиска или скачивания")
    parser.add_argument("--download", metavar="НОМЕР", help="скачать ТрН с указанным номером")
    parser.add_argument("--out", default=DEFAULT_OUT, help=f"папка для файлов (по умолчанию {DEFAULT_OUT})")
    args = parser.parse_args()

    today = dt.date.today()
    date_from = args.date_from or _date(today - dt.timedelta(days=365))
    date_to = args.date_to or _date(today)

    if not has_real_credentials():
        print("Нет ключей Saby: заполните .saby.local.json или переменные окружения.")
        return 2

    try:
        token = get_saby_token(use_mock=False)
        documents = list_trn(token, date_from, date_to, args.direction)
    except SabyError as exc:
        print(f"Ошибка Saby: {exc}")
        return 1

    number = args.download or args.number
    selected = select_documents(documents, number)
    if number and not selected:
        print(f"ТрН с номером «{number}» за период {date_from} — {date_to} не найдена.")
        return 1

    if args.download:
        if len(selected) > 1:
            print(f"По номеру «{args.download}» найдено несколько документов:")
            print_table(selected, None)
            print("Уточните номер.")
            return 1
        try:
            download_trn(token, selected[0], args.out)
        except (SabyError, RuntimeError) as exc:
            print(f"Ошибка скачивания: {exc}")
            return 1
        return 0

    print(f"Период: {date_from} — {date_to}, направление: {args.direction}")
    print()
    print_table(selected, None if args.all else args.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
