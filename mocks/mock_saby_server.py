"""Mock-сервер Saby (СБИС) для проверки интеграции без реальных ключей.

Поднимается на http://127.0.0.1:8001 и эмулирует два сервиса:
- POST /oauth/service/ — выдаёт фиктивный токен;
- POST /service/?srv=1 — отвечает на JSON-RPC-методы APIGatewayObject.Echo
  и Contractor.Find (поиск контрагента по реквизитам).

Запуск как отдельный процесс:  python mocks/mock_saby_server.py
Использование из теста:        with running_server(): ...
"""

from __future__ import annotations

import socket
import threading
import time
from contextlib import contextmanager

import uvicorn
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

HOST = "127.0.0.1"
PORT = 8001
BASE_URL = f"http://{HOST}:{PORT}"
MOCK_TOKEN = "mock_token_123"

app = FastAPI(title="Saby mock", docs_url=None, redoc_url=None)

_server: uvicorn.Server | None = None
_thread: threading.Thread | None = None


def _rpc_error(request_id: object, code: int, message: str) -> JSONResponse:
    """Сформировать ошибку JSON-RPC в формате Saby."""
    return JSONResponse(
        status_code=200,
        content={
            "jsonrpc": "2.0",
            "error": {"code": code, "message": message},
            "id": request_id,
        },
    )


@app.post("/oauth/service/")
async def oauth_service(request: Request) -> object:
    """Имитация сервисной авторизации: ключи любые, но обязательные поля есть."""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        return JSONResponse(status_code=400, content={"error": "Ожидается JSON-объект"})

    missing = [
        key
        for key in ("app_client_id", "app_secret", "secret_key")
        if not payload.get(key)
    ]
    if missing:
        return JSONResponse(
            status_code=400,
            content={"error": "Не заданы поля: " + ", ".join(missing)},
        )

    # Saby отдаёт и access_token, и token — эмулируем оба поля.
    return {
        "access_token": MOCK_TOKEN,
        "token": MOCK_TOKEN,
        "sid": "mock-session-id",
    }


@app.post("/service/")
async def service(
    request: Request,
    x_sbisaccesstoken: str | None = Header(default=None),
) -> object:
    """Имитация вызова методов Saby через JSON-RPC 2.0."""
    if x_sbisaccesstoken != MOCK_TOKEN:
        return JSONResponse(
            status_code=401,
            content={"error": "Неверный или отсутствующий X-SBISAccessToken"},
        )

    try:
        payload = await request.json()
    except Exception:
        return _rpc_error(None, -32700, "Ошибка разбора JSON")

    if not isinstance(payload, dict):
        return _rpc_error(None, -32600, "Ожидается JSON-объект")
    request_id = payload.get("id", 1)
    if payload.get("jsonrpc") != "2.0":
        return _rpc_error(request_id, -32600, "Неверная версия JSON-RPC")
    method = payload.get("method")
    params = payload.get("params")
    if not isinstance(params, dict):
        return _rpc_error(request_id, -32602, "Параметры должны быть объектом")

    if method == "APIGatewayObject.Echo":
        if "message" not in params:
            return _rpc_error(request_id, -32602, "Не задан параметр message")
        return {
            "jsonrpc": "2.0",
            "result": {"message": params["message"]},
            "id": request_id,
        }

    if method == "Contractor.Find":
        requisites = str(params.get("requisites", "")).strip()
        if not requisites:
            return _rpc_error(request_id, -32602, "Не заданы реквизиты поиска")
        # Демо-ответ в структуре, близкой к ответу сервиса «Все о компаниях».
        return {
            "jsonrpc": "2.0",
            "result": {
                "contractors": [
                    {
                        "ИНН": "7707083893",
                        "КПП": "770702001",
                        "Name": "ПАО Сбербанк",
                        "OGRN": "1027700132195",
                        "State": "1",
                    }
                ],
                "query": requisites,
            },
            "id": request_id,
        }

    return _rpc_error(request_id, -32601, "Метод не найден")


def _wait_until_ready(timeout: float = 10.0) -> None:
    """Дождаться, пока сервер начнёт принимать соединения."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((HOST, PORT), timeout=0.2):
                return
        except OSError:
            if _thread is not None and not _thread.is_alive():
                break
            time.sleep(0.05)
    raise RuntimeError("Не удалось запустить mock-сервер Saby на порту 8001")


def start_server() -> None:
    """Запустить mock-сервер в фоновом потоке текущего процесса."""
    global _server, _thread
    if _server is not None and _thread is not None and _thread.is_alive():
        return

    config = uvicorn.Config(
        app,
        host=HOST,
        port=PORT,
        log_level="warning",
        access_log=False,
    )
    _server = uvicorn.Server(config)
    _thread = threading.Thread(target=_server.run, name="mock-saby", daemon=True)
    _thread.start()
    _wait_until_ready()


def stop_server() -> None:
    """Остановить фоновый mock-сервер."""
    global _server, _thread
    if _server is None:
        return
    _server.should_exit = True
    if _thread is not None:
        _thread.join(timeout=5)
    _server = None
    _thread = None


@contextmanager
def running_server():
    """Контекстный менеджер: запустить сервер и гарантированно остановить."""
    start_server()
    try:
        yield BASE_URL
    finally:
        stop_server()


if __name__ == "__main__":
    print(f"Mock-сервер Saby: {BASE_URL}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
