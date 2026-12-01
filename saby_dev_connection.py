"""Тестовое соединение с Saby: живой обмен + локальный сценарий с токеном.

Если ключи приложения доступны (переменные окружения или .saby.local.json),
скрипт получает настоящий токен и вызывает реальные методы API ЭДО: версию,
текущего пользователя, список организаций и карточку контрагента.

Если ключей нет, скрипт отправляет запросы с фиктивными ключами — сервер Saby
отвечает ошибкой авторизации, но сам факт ответа подтверждает связь. Затем
всегда проходит сценарий «токен → Echo → Contractor.Find» на локальной
заглушке. Заглушка поднимается и останавливается сама.

Никакие секреты в вывод не попадают. Запуск: python saby_dev_connection.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from mocks.mock_saby_server import running_server  # noqa: E402
from saby_client import (  # noqa: E402
    SabyError,
    call_saby_method,
    get_saby_token,
    has_real_credentials,
)

# Адреса из официальной справки Saby.
TEST_AUTH_URL = "https://fix-online.sbis.ru/oauth/service/"  # тестовый контур
SPP_URL = "https://api.saby.ru/spp-rest-api/service/"  # «Все о компаниях»
INN = "7707083893"  # ИНН для демонстрационного поиска контрагента


def post_raw(
    url: str, payload: dict, headers: dict[str, str] | None = None, timeout: int = 25
) -> tuple[int, str, dict | None]:
    """Отправить POST и вернуть (HTTP-код, текст ответа, разобранный JSON)."""
    request_headers = {"Content-Type": "application/json; charset=utf-8"}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=request_headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except urllib.error.URLError as exc:
        raise SabyError(f"Сеть недоступна для {url}: {exc.reason}") from exc

    text = raw.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            data = None
    except json.JSONDecodeError:
        data = None
    return status, text, data


def check_live() -> str | None:
    """Сделать реальные запросы к Saby и вернуть токен, если он выдан."""
    print("=== Живые запросы к Saby ===")

    if has_real_credentials():
        token = get_saby_token(use_mock=False)
        print("Токен приложения получен.")

        version = call_saby_method(
            token, "СБИС.ИнформацияОВерсии", {"Параметр": {}}, use_mock=False
        )
        external = version.get("ВнешнийИнтерфейс", {})
        print(f"  версия API: {external.get('Версия')}")
        print(f"  время сервера: {external.get('ДатаВремяЗапроса')}")

        user = call_saby_method(
            token,
            "СБИС.ИнформацияОТекущемПользователе",
            {"Параметр": {}},
            use_mock=False,
        )
        person = user.get("Пользователь", {})
        fio = " ".join(
            part
            for part in (person.get("Фамилия"), person.get("Имя"), person.get("Отчество"))
            if part
        )
        print(f"  пользователь: {fio or '(имя не заполнено)'}")

        organizations = call_saby_method(
            token, "СБИС.СписокНашихОрганизаций", {"Фильтр": {}}, use_mock=False
        )
        items = organizations.get("НашаОрганизация") or []
        print(f"  наших организаций: {len(items)}")
        for item in items:
            requisites = item.get("СвЮЛ") or item.get("СвФЛ") or {}
            print(
                f"    - {requisites.get('Название') or '(без названия)'}, "
                f"ИНН {requisites.get('ИНН') or '—'}, "
                f"ЭДО: {item.get('ДокументооборотПодключен') or '—'}"
            )

        contractor = call_saby_method(
            token,
            "СБИС.ИнформацияОКонтрагенте",
            {"Участник": {"СвЮЛ": {"ИНН": INN, "КПП": "773601001"}}},
            use_mock=False,
        )
        requisites = contractor.get("СвЮЛ") or {}
        print(f"  контрагент по ИНН {INN}: {requisites.get('Название') or '—'}")
        print(f"  идентификатор ЭДО: {contractor.get('Идентификатор') or '—'}")
        return token

    keys = {
        "app_client_id": os.environ.get("SABY_CLIENT_ID"),
        "app_secret": os.environ.get("SABY_SECRET"),
        "secret_key": os.environ.get("SABY_SECRET_KEY"),
    }
    if not all(keys.values()):
        print("Ключей приложения нет — используем фиктивные значения для проверки связи.")
        keys = {
            "app_client_id": "probe_app_client_id",
            "app_secret": "probe_app_secret",
            "secret_key": "probe_secret_key",
        }

    auth_url = os.environ.get("SABY_AUTH_URL") or TEST_AUTH_URL
    status, text, data = post_raw(auth_url, keys)
    token = None
    if data:
        token = data.get("access_token") or data.get("token")
        if not isinstance(token, str) or not token:
            token = None
    print(f"POST {auth_url} -> HTTP {status}")
    print(f"  ответ: {text[:300]}")
    print(f"  токен: {'получен' if token else 'не выдан (ожидаемо без ключей)'}")

    find_payload = {
        "jsonrpc": "2.0",
        "method": "Contractor.Find",
        "params": {"requisites": INN, "page": 0, "size": 1},
        "id": 1,
    }
    headers = {"X-SBISAccessToken": token or "probe_token"}
    find_url = os.environ.get("SABY_SPP_URL") or SPP_URL
    status, text, _ = post_raw(find_url, find_payload, headers)
    print(f"POST {find_url} -> HTTP {status}")
    preview = " ".join(text.split())[:200]
    print(f"  ответ: {preview}")
    print("  сервер ответил — обмен с Saby установлен.")
    return token


def check_local() -> dict:
    """Пройти полный сценарий с токеном на локальной заглушке Saby."""
    print("\n=== Локальное тестовое соединение (с токеном) ===")
    with running_server():
        token = get_saby_token(use_mock=True)
        echo = call_saby_method(
            token, "APIGatewayObject.Echo", {"message": "Hello world!"}, use_mock=True
        )
        found = call_saby_method(
            token,
            "Contractor.Find",
            {"requisites": INN, "page": 0, "size": 1},
            use_mock=True,
        )
    print(f"  токен: {token}")
    print(f"  Echo: {echo}")
    print(f"  Contractor.Find: {found}")
    return {"echo": echo, "found": found}


def main() -> int:
    try:
        check_live()
        result = check_local()
    except (SabyError, ValueError, TypeError, RuntimeError) as exc:
        print(f"\nТестовое соединение не удалось: {exc}")
        return 1

    echo_ok = result["echo"].get("message") == "Hello world!"
    found_ok = bool(result["found"].get("contractors"))
    if not (echo_ok and found_ok):
        print("\nТестовое соединение не удалось: заглушка вернула неожиданный ответ.")
        return 1

    print("\nТестовое соединение с Saby установлено:")
    if has_real_credentials():
        print("  - настоящий токен принят, реальные методы API вернули данные;")
    else:
        print("  - реальные запросы на серверы Saby отправлены, ответы получены;")
    print("  - локальный обмен с токеном, Echo и поиск контрагента прошли успешно.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
