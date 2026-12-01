"""Живая проверка интеграции с Saby (СБИС) по настоящим ключам приложения.

Скрипт получает токен сервисной авторизации и вызывает реальные методы API ЭДО:

1. ``СБИС.ИнформацияОВерсии`` — версия API и серверное время.
2. ``СБИС.ИнформацияОТекущемПользователе`` — кто авторизован.
3. ``СБИС.СписокНашихОрганизаций`` — организации аккаунта.
4. ``СБИС.ИнформацияОКонтрагенте`` — поиск контрагента по ИНН и КПП.

Ключи берутся из переменных окружения (SABY_CLIENT_ID, SABY_SECRET,
SABY_SECRET_KEY) или из локального файла ``.saby.local.json``. Секреты и токен
в вывод не попадают.

Запуск: python saby_real_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from saby_client import (  # noqa: E402
    SabyError,
    call_saby_method,
    get_saby_token,
    has_real_credentials,
)

# Сбербанк — удобный публичный пример для поиска контрагента.
CONTRACTOR_INN = "7707083893"
CONTRACTOR_KPP = "773601001"


def main() -> int:
    if not has_real_credentials():
        print("Не найдены ключи приложения Saby.")
        print("Задайте SABY_CLIENT_ID, SABY_SECRET, SABY_SECRET_KEY")
        print("или создайте .saby.local.json (см. README.md).")
        return 2

    try:
        token = get_saby_token(use_mock=False)
        print("Токен получен.\n")

        version = call_saby_method(
            token, "СБИС.ИнформацияОВерсии", {"Параметр": {}}, use_mock=False
        )
        external = version.get("ВнешнийИнтерфейс", {})
        print("=== Версия API ===")
        print(f"  версия: {external.get('Версия')}")
        print(f"  время сервера: {external.get('ДатаВремяЗапроса')}\n")

        user = call_saby_method(
            token,
            "СБИС.ИнформацияОТекущемПользователе",
            {"Параметр": {}},
            use_mock=False,
        )
        person = user.get("Пользователь", {})
        fio = " ".join(
            part for part in (person.get("Фамилия"), person.get("Имя"), person.get("Отчество")) if part
        )
        print("=== Текущий пользователь ===")
        print(f"  {fio or '(имя не заполнено)'}\n")

        organizations = call_saby_method(
            token, "СБИС.СписокНашихОрганизаций", {"Фильтр": {}}, use_mock=False
        )
        items = organizations.get("НашаОрганизация") or []
        print("=== Наши организации ===")
        if not items:
            print("  список пуст")
        for item in items:
            requisites = item.get("СвЮЛ") or item.get("СвФЛ") or {}
            name = requisites.get("Название") or "(без названия)"
            inn = requisites.get("ИНН") or "—"
            kpp = requisites.get("КПП") or "—"
            edo = item.get("ДокументооборотПодключен") or "—"
            print(f"  {name}: ИНН {inn}, КПП {kpp}, ЭДО: {edo}")
        print()

        contractor = call_saby_method(
            token,
            "СБИС.ИнформацияОКонтрагенте",
            {"Участник": {"СвЮЛ": {"ИНН": CONTRACTOR_INN, "КПП": CONTRACTOR_KPP}}},
            use_mock=False,
        )
        requisites = contractor.get("СвЮЛ") or {}
        print("=== Поиск контрагента ===")
        print(f"  запрос: ИНН {CONTRACTOR_INN}, КПП {CONTRACTOR_KPP}")
        print(f"  найдено: {requisites.get('Название') or '(без названия)'}")
        print(f"  полное название: {requisites.get('НазваниеПолное') or '—'}")
        print(f"  адрес: {requisites.get('АдресЮридический') or '—'}")
        print(f"  идентификатор ЭДО: {contractor.get('Идентификатор') or '—'}")
        print(f"  тип: {contractor.get('Тип') or '—'}")
    except (SabyError, ValueError, TypeError, RuntimeError) as exc:
        print(f"Живая проверка Saby не удалась: {exc}")
        return 1

    print("\nЖивая интеграция с Saby работает: токен принят, методы вернули данные.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
