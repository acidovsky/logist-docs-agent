"""Проверка интеграции с Saby на mock-сервере, без реальных ключей.

Запускает заглушку в фоне, получает токен, вызывает APIGatewayObject.Echo
и проверяет, что вернулось сообщение "Hello world!". Сервер останавливается
даже при ошибке — благодаря контекстному менеджеру.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from mocks.mock_saby_server import running_server
from saby_client import SabyError, call_saby_method, get_saby_token

MESSAGE = "Hello world!"


def main() -> int:
    print("Запуск mock-сервера Saby на 127.0.0.1:8001 ...")
    try:
        with running_server():
            token = get_saby_token(use_mock=True)
            result = call_saby_method(
                token,
                "APIGatewayObject.Echo",
                {"message": MESSAGE},
                use_mock=True,
            )
    except (SabyError, ValueError, TypeError, RuntimeError) as exc:
        print(f"Mock-тест не пройден: {exc}")
        return 1

    if result.get("message") != MESSAGE:
        print(f"Mock-тест не пройден: ожидалось {MESSAGE!r}, получено {result!r}")
        return 1

    print(f"Ответ Echo: {result}")
    print("Mock-тест пройден успешно!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
