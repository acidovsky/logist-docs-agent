"""Клиент для сервисной авторизации и вызова методов Saby (СБИС).

По умолчанию работает с локальной mock-заглушкой (127.0.0.1:8001), чтобы
проверять интеграцию без реальных ключей. Переключение на настоящий Saby —
``use_mock=False``. Вне зависимости от режима используется только стандартная
библиотека Python; FastAPI нужен лишь самому mock-серверу.

Токен передаётся в заголовке ``X-SBISAccessToken``, а не в ``Authorization``.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_AUTH_URL = "https://online.sbis.ru/oauth/service/"
SABY_METHOD_URL = "https://online.sbis.ru/service/?srv=1"
DEFAULT_TIMEOUT = 30

# Адреса локальной заглушки. 127.0.0.1 вместо localhost, чтобы не попасть на IPv6 ::1.
MOCK_BASE_URL = "http://127.0.0.1:8001"
MOCK_AUTH_URL = MOCK_BASE_URL + "/oauth/service/"
MOCK_METHOD_URL = MOCK_BASE_URL + "/service/?srv=1"

CREDENTIAL_ENV_VARS = ("SABY_CLIENT_ID", "SABY_SECRET", "SABY_SECRET_KEY")
LOCAL_CREDENTIAL_FIELDS = ("app_client_id", "app_secret", "secret_key")

# Локальный файл с ключами приложения. В git не попадает (см. .gitignore).
LOCAL_CREDENTIALS_FILE = Path(__file__).resolve().parent / ".saby.local.json"


class SabyError(RuntimeError):
    """Ошибка при обмене данными с API Saby."""


def load_local_credentials() -> dict[str, str]:
    """Прочитать ключи приложения из локального JSON-файла, если он есть.

    Формат файла::

        {"app_client_id": "...", "app_secret": "...", "secret_key": "..."}

    Ошибки чтения не считаются фатальными: просто возвращается пустой словарь,
    а вызывающий код сообщит, каких ключей не хватает.
    """
    try:
        raw = LOCAL_CREDENTIALS_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        env_name: str(data[field])
        for env_name, field in zip(CREDENTIAL_ENV_VARS, LOCAL_CREDENTIAL_FIELDS)
        if data.get(field)
    }


def get_credentials() -> dict[str, str]:
    """Вернуть ключи приложения: переменные окружения важнее локального файла."""
    local = load_local_credentials()
    return {
        name: os.environ.get(name) or local.get(name, "")
        for name in CREDENTIAL_ENV_VARS
    }


def has_real_credentials() -> bool:
    """Проверить, что все три ключа реального приложения доступны."""
    return all(get_credentials().values())


def default_use_mock() -> bool:
    """Выбрать mock, если реальных ключей нет, и реальный Saby, если они есть."""
    return not has_real_credentials()


def _mock_urls(use_mock: bool) -> tuple[str, str]:
    """Вернуть пару адресов (авторизация, вызов методов) для выбранного режима."""
    if not use_mock:
        return (
            os.environ.get("SABY_AUTH_URL") or DEFAULT_AUTH_URL,
            os.environ.get("SABY_API_URL") or SABY_METHOD_URL,
        )
    base = os.environ.get("SABY_MOCK_BASE_URL") or MOCK_BASE_URL
    return base.rstrip("/") + "/oauth/service/", base.rstrip("/") + "/service/?srv=1"


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Отправить POST с JSON и вернуть разобранный JSON-объект ответа."""
    body = json.dumps(payload).encode("utf-8")
    request_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }
    if headers:
        request_headers.update(headers)

    request = urllib.request.Request(
        url, data=body, headers=request_headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace").strip()
        raise SabyError(f"HTTP {exc.code} от {url}: {details}") from exc
    except urllib.error.URLError as exc:
        raise SabyError(f"Не удалось обратиться к {url}: {exc.reason}") from exc

    if not raw:
        raise SabyError(f"Пустой ответ от {url}")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SabyError(
            f"Ответ от {url} не является корректным JSON: {raw[:500]!r}"
        ) from exc
    if not isinstance(data, dict):
        raise SabyError(
            f"Ожидался JSON-объект от {url}, получен {type(data).__name__}"
        )
    return data


def _check_api_error(data: dict[str, Any], context: str) -> None:
    """Saby может вернуть ошибку в теле даже при HTTP 200."""
    error = data.get("error")
    error_message = data.get("error_message")
    if not error and not error_message:
        return

    code = None
    if isinstance(error, dict):
        message = error.get("message") or error.get("description") or str(error)
        code = error.get("code")
    else:
        message = str(error) if error else str(error_message)
    if error_message and error_message != message:
        message = f"{message}: {error_message}"
    suffix = f" (код {code})" if code else ""
    raise SabyError(f"Ошибка Saby при {context}: {message}{suffix}")


def get_saby_token(
    auth_url: str | None = None,
    app_client_id: str | None = None,
    app_secret: str | None = None,
    secret_key: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    use_mock: bool = True,
) -> str:
    """Получить токен доступа через сервисную авторизацию Saby.

    :param auth_url: явный адрес авторизации; если не задан, берётся адрес
        mock-сервера либо реальный из ``SABY_AUTH_URL``/константы.
    :param app_client_id: идентификатор приложения (ID подключения).
    :param app_secret: секрет приложения.
    :param secret_key: сервисный ключ.
    :param timeout: таймаут HTTP-запроса в секундах.
    :param use_mock: ``True`` — локальный mock-сервер, ``False`` — реальный Saby.
    :return: токен доступа (поле ``access_token``, при его отсутствии ``token``).

    В mock-режиме реальные ключи не нужны: подставляются фиктивные значения,
    которые принимает заглушка.
    """
    default_auth_url, _ = _mock_urls(use_mock)
    url = auth_url or default_auth_url

    if use_mock:
        app_client_id = app_client_id or "mock_app_client_id"
        app_secret = app_secret or "mock_app_secret"
        secret_key = secret_key or "mock_secret_key"
    else:
        credentials = get_credentials()
        app_client_id = app_client_id or credentials["SABY_CLIENT_ID"]
        app_secret = app_secret or credentials["SABY_SECRET"]
        secret_key = secret_key or credentials["SABY_SECRET_KEY"]
        missing = [
            name
            for name, value in (
                ("app_client_id", app_client_id),
                ("app_secret", app_secret),
                ("secret_key", secret_key),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                "Не заданы параметры авторизации Saby: " + ", ".join(missing)
            )

    payload = {
        "app_client_id": app_client_id,
        "app_secret": app_secret,
        "secret_key": secret_key,
    }
    data = _post_json(url, payload, timeout=timeout)
    _check_api_error(data, "авторизации")

    # Официальный пример отдаёт оба поля; на некоторых контурах есть только token.
    token = data.get("access_token") or data.get("token")
    if not token or not isinstance(token, str):
        raise SabyError(
            "В ответе авторизации нет токена (access_token/token): "
            f"{list(data.keys())}"
        )
    return token


def call_saby_method(
    token: str,
    method_name: str,
    params: dict,
    endpoint: str | None = None,
    request_id: int = 1,
    timeout: float = DEFAULT_TIMEOUT,
    use_mock: bool = True,
) -> dict:
    """Вызвать метод Saby через JSON-RPC 2.0 и вернуть поле ``result``.

    :param token: токен, полученный из :func:`get_saby_token`.
    :param method_name: имя метода, например ``APIGatewayObject.Echo``.
    :param params: именованные параметры метода.
    :param endpoint: явный адрес вызова; если не задан, зависит от ``use_mock``.
    :param request_id: идентификатор запроса JSON-RPC.
    :param timeout: таймаут HTTP-запроса в секундах.
    :param use_mock: ``True`` — локальный mock-сервер, ``False`` — реальный Saby.
    :return: содержимое поля ``result`` ответа.
    """
    if not token:
        raise ValueError("Не задан токен доступа Saby")
    if not method_name:
        raise ValueError("Не задано имя метода Saby")
    if not isinstance(params, dict):
        raise TypeError("params должен быть словарём")

    _, default_endpoint = _mock_urls(use_mock)
    url = endpoint or default_endpoint

    payload = {
        "jsonrpc": "2.0",
        "method": method_name,
        "params": params,
        "id": request_id,
    }
    data = _post_json(
        url,
        payload,
        headers={"X-SBISAccessToken": token},
        timeout=timeout,
    )
    _check_api_error(data, f"вызове метода {method_name}")

    if "result" not in data:
        raise SabyError(
            f"В ответе метода {method_name} нет поля result: {list(data.keys())}"
        )
    result = data["result"]
    if not isinstance(result, dict):
        raise SabyError(
            f"Поле result метода {method_name} имеет тип {type(result).__name__}, "
            "ожидался объект"
        )
    return result
