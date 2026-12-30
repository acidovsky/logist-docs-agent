"""Загрузить документы из папок «тест дата» в новые сделки (как новую загрузку).

Скрипт создаёт по одной новой сделке на каждую папку т1..т13 с рабочего стола,
загружает в неё все файлы через API бэкенда (автораспределение по типу, как
при обычной загрузке в карточку заказа), ждёт OCR/классификацию/извлечение
полей и сохраняет карту «папка -> сделка» в JSON для последующей проверки.

Запуск (из каталога backend, при работающем backend):
    .venv\\Scripts\\python.exe scripts\\reload_test_data.py
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

BASE = "http://localhost:8000/api"
TEST_DATA_ROOT = Path(os.environ["USERPROFILE"]) / "Desktop" / "тест дата"
RESULT_PATH = Path(__file__).with_name(".reload_test_data_run.json")
COMPUTER_EMAIL = "computer@example.com"
COMPUTER_PASSWORD = "computer123"
ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".pdf", ".bmp", ".tif", ".tiff", ".webp",
    ".doc", ".docx",
}
PRINT_LOCK = threading.Lock()


def log(message: str) -> None:
    with PRINT_LOCK:
        print(message, flush=True)


def request(
    method: str,
    path: str,
    token: str | None = None,
    payload: dict | None = None,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 120,
) -> tuple[int, object]:
    all_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        all_headers["Content-Type"] = "application/json"
    if token:
        all_headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        BASE + path, data=data, headers=all_headers, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(body)
        except json.JSONDecodeError:
            pass
        return error.code, body


def login() -> str:
    """Войти служебным пользователем (создать его при первом запуске)."""
    status, _ = request(
        "POST",
        "/auth/register",
        payload={"email": COMPUTER_EMAIL, "password": COMPUTER_PASSWORD},
    )
    if status not in {201, 400}:
        raise RuntimeError(f"Не удалось создать пользователя: {status}")
    status, data = request(
        "POST",
        "/auth/login",
        payload={"email": COMPUTER_EMAIL, "password": COMPUTER_PASSWORD},
    )
    if status != 200:
        raise RuntimeError(f"Не удалось войти: {status} {data}")
    return data["access_token"]


def upload_file(token: str, deal_id: int, file_path: Path) -> tuple[int, object]:
    """Загрузить один файл в сделку с автораспределением по типу."""
    boundary = uuid.uuid4().hex
    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        (
            'Content-Disposition: form-data; name="files"; '
            f'filename="{file_path.name}"\r\n'
        ).encode("utf-8")
    )
    content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
    body.extend(file_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    return request(
        "POST",
        f"/deals/{deal_id}/documents",
        token,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        timeout=900,
    )


def process_folder(token: str, prefix: str, folder: Path) -> dict:
    """Создать сделку для папки и загрузить в неё все файлы."""
    title = f"{prefix} {folder.name}"
    started = time.time()
    deal_id = None
    # Ищем уже созданную ранее сделку с тем же названием: загрузка умеет
    # дозагружать недостающие файлы, не создавая дублей.
    existing_docs: list[dict] = []
    status, deals = request("GET", "/deals?mine=false&open=false", token)
    if status == 200 and isinstance(deals, list):
        for candidate in deals:
            if candidate.get("title") != title:
                continue
            docs_status, docs = request(
                "GET", f"/deals/{candidate['id']}/documents", token
            )
            if docs_status == 200 and isinstance(docs, list):
                deal_id = candidate["id"]
                existing_docs = docs
                break
    if deal_id is None:
        status, deal = request("POST", "/deals", token, {"title": title})
        if status != 201:
            return {
                "folder": folder.name,
                "title": title,
                "error": f"не удалось создать сделку: {status} {deal}",
            }
        deal_id = deal["id"]
    files = sorted(
        path
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in ALLOWED_EXTENSIONS
    )
    already = {doc.get("filename") for doc in existing_docs}
    pending = [path for path in files if path.name not in already]
    log(
        f"[{folder.name}] сделка #{deal_id} «{title}», файлов: {len(files)}, "
        f"уже загружено: {len(files) - len(pending)}, догружаем: {len(pending)}"
    )
    uploaded: list[dict] = [
        {
            "id": doc.get("id"),
            "filename": doc.get("filename"),
            "doc_type": doc.get("doc_type"),
            "tab_key": doc.get("tab_key"),
        }
        for doc in existing_docs
    ]
    errors: list[dict] = []
    for index, file_path in enumerate(pending, start=1):
        file_started = time.time()
        try:
            status, result = upload_file(token, deal_id, file_path)
        except Exception as exc:  # noqa: BLE001
            status, result = -1, str(exc)
        elapsed = round(time.time() - file_started, 1)
        if status == 201 and isinstance(result, list):
            for document in result:
                uploaded.append(
                    {
                        "id": document.get("id"),
                        "filename": document.get("filename"),
                        "doc_type": document.get("doc_type"),
                        "tab_key": document.get("tab_key"),
                        "ocr_len": len(document.get("ocr_text") or ""),
                    }
                )
            doc_summary = ", ".join(
                f"{item.get('doc_type')}/{item.get('tab_key') or '-'}"
                for item in result
            )
            log(
                f"[{folder.name}] {index}/{len(pending)} {file_path.name} "
                f"-> {doc_summary} ({elapsed}s)"
            )
        else:
            errors.append(
                {"filename": file_path.name, "status": status, "result": str(result)[:300]}
            )
            log(
                f"[{folder.name}] {index}/{len(pending)} {file_path.name} "
                f"ОШИБКА {status}: {str(result)[:200]} ({elapsed}s)"
            )
    return {
        "folder": folder.name,
        "title": title,
        "deal_id": deal_id,
        "files_total": len(files),
        "uploaded": uploaded,
        "errors": errors,
        "elapsed_seconds": round(time.time() - started, 1),
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prefix", default="Тест загрузки 5", help="Префикс названия новых сделок"
    )
    parser.add_argument(
        "--folders", default="", help="Список папок через запятую (по умолчанию все)"
    )
    parser.add_argument("--workers", type=int, default=3, help="Сколько папок параллельно")
    args = parser.parse_args()

    if not TEST_DATA_ROOT.is_dir():
        raise RuntimeError(f"Не найдена папка с тестовыми данными: {TEST_DATA_ROOT}")
    folders = sorted(
        (path for path in TEST_DATA_ROOT.iterdir() if path.is_dir()),
        key=lambda path: (
            int("".join(ch for ch in path.name if ch.isdigit()) or 0),
            path.name,
        ),
    )
    if args.folders:
        wanted = {item.strip() for item in args.folders.split(",") if item.strip()}
        folders = [path for path in folders if path.name in wanted]

    token = login()
    results: dict[str, dict] = {}
    if RESULT_PATH.is_file():
        try:
            previous = json.loads(RESULT_PATH.read_text(encoding="utf-8"))
            # Подхватываем прежние результаты только для того же префикса,
            # иначе в карте окажутся чужие (старые) сделки.
            if previous.get("prefix") == args.prefix:
                results = previous.get("folders", {})
        except Exception:  # noqa: BLE001
            results = {}

    started = time.time()

    def save_results() -> None:
        RESULT_PATH.write_text(
            json.dumps(
                {
                    "prefix": args.prefix,
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "folders": results,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {
            pool.submit(process_folder, token, args.prefix, folder): folder
            for folder in folders
        }
        # Сохраняем каждую завершённую папку сразу, а не в порядке запуска.
        for future in as_completed(futures):
            folder = futures[future]
            result = future.result()
            results[folder.name] = result
            save_results()
    total_uploaded = sum(len(item.get("uploaded", [])) for item in results.values())
    errors = sum(len(item.get("errors", [])) for item in results.values())
    log(
        f"ГОТОВО за {round(time.time() - started, 1)}s: папок {len(results)}, "
        f"документов загружено {total_uploaded}, ошибок {errors}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
