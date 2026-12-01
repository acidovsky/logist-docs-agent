"""Проверка интеграции с Saby: mock или реальный API.

По умолчанию режим выбирается автоматически: если доступны ключи приложения
(переменные SABY_CLIENT_ID, SABY_SECRET, SABY_SECRET_KEY или локальный файл
.saby.local.json) — используется реальный Saby, иначе поднимается локальный
mock-сервер. Принудительно режим задаётся флагами --real или --mock.

В mock-режиме проверяется метод APIGatewayObject.Echo. В реальном Saby этого
метода нет, поэтому проверяются настоящие методы API ЭДО: версия интерфейса и
список наших организаций. Секреты и токен в вывод не попадают.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from saby_client import (  # noqa: E402
    SabyError,
    call_saby_method,
    default_use_mock,
    get_saby_token,
    has_real_credentials,
)

MESSAGE = "Hello world!"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Проверка интеграции с Saby")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--real",
        action="store_true",
        help="принудительно использовать реальный Saby (нужны ключи приложения)",
    )
    group.add_argument(
        "--mock",
        action="store_true",
        help="принудительно использовать локальный mock-сервер",
    )
    return parser.parse_args(argv)


def check_mock() -> dict:
    """Полный сценарий на заглушке: токен и Echo."""
    from mocks.mock_saby_server import running_server

    with running_server():
        token = get_saby_token(use_mock=True)
        return call_saby_method(
            token,
            "APIGatewayObject.Echo",
            {"message": MESSAGE},
            use_mock=True,
        )


def check_real() -> dict:
    """Живой сценарий: токен и реальные методы API ЭДО."""
    token = get_saby_token(use_mock=False)
    version = call_saby_method(
        token, "СБИС.ИнформацияОВерсии", {"Параметр": {}}, use_mock=False
    )
    organizations = call_saby_method(
        token, "СБИС.СписокНашихОрганизаций", {"Фильтр": {}}, use_mock=False
    )
    return {"version": version, "organizations": organizations}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.real:
        use_mock = False
    elif args.mock:
        use_mock = True
    else:
        use_mock = default_use_mock()

    print(f"Режим: {'mock (127.0.0.1:8001)' if use_mock else 'реальный Saby'}")

    if not use_mock and not has_real_credentials():
        print(
            "Не заданы ключи приложения: SABY_CLIENT_ID, SABY_SECRET, SABY_SECRET_KEY.\n"
            "Положите их в .saby.local.json или в переменные окружения — "
            "см. раздел «Как переключиться на реальный Saby» в README.md."
        )
        return 2

    try:
        result = check_mock() if use_mock else check_real()
    except (SabyError, ValueError, TypeError, RuntimeError) as exc:
        print(f"Ошибка интеграции с Saby: {exc}")
        return 1

    print("Токен получен.")
    if use_mock:
        print(f"Ответ Echo: {result}")
        if result.get("message") != MESSAGE:
            print(
                f"Ожидалось сообщение {MESSAGE!r}, "
                f"получено {result.get('message')!r}."
            )
            return 1
    else:
        external = result["version"].get("ВнешнийИнтерфейс", {})
        print(f"Версия API: {external.get('Версия')}")
        print(f"Время сервера: {external.get('ДатаВремяЗапроса')}")
        organizations = result["organizations"].get("НашаОрганизация") or []
        print(f"Наших организаций: {len(organizations)}")
        for item in organizations:
            requisites = item.get("СвЮЛ") or item.get("СвФЛ") or {}
            print(f"  - {requisites.get('Название') or '(без названия)'}, ИНН {requisites.get('ИНН') or '—'}")
        if not external.get("Версия"):
            print("Сервер не вернул версию API.")
            return 1
    print("Проверка пройдена.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
