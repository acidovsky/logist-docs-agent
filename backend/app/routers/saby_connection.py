"""Роутер админ-страницы подключения организации к Saby."""

import os
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlmodel import Session

from ..auth import require_admin
from ..database import get_session
from ..models import User
from ..services import saby_import

router = APIRouter(prefix="/api/admin", tags=["admin-saby-connection"])

# Файл ключей рядом с saby_client (папка saby/ в корне репозитория).
_CREDENTIALS_FILE = (
    Path(__file__).resolve().parents[3] / "saby" / ".saby.local.json"
)
_ENV_NAMES = ("SABY_CLIENT_ID", "SABY_SECRET", "SABY_SECRET_KEY")


def _credentials_source() -> str:
    """Откуда берутся ключи: переменные окружения, файл, либо их нет."""
    if any(os.environ.get(name) for name in _ENV_NAMES):
        return "env"
    if _CREDENTIALS_FILE.is_file():
        return "file"
    return "none"


@router.get("/saby-connection")
def saby_connection_status(
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    """Статус подключения организации к Saby для админ-страницы."""
    _ = session, current_user
    return {
        "connected": saby_import.has_real_credentials(),
        "source": _credentials_source(),
        "credentials_file": "saby/.saby.local.json",
        "credentials_file_exists": _CREDENTIALS_FILE.is_file(),
        "env_names": list(_ENV_NAMES),
    }


@router.post("/saby-connection/check")
def check_saby_connection(
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    """Проверить соединение: запросить реальный токен Saby."""
    _ = session, current_user
    if not saby_import.has_real_credentials():
        return {
            "ok": False,
            "message": (
                "Нет ключей Saby: заполните saby/.saby.local.json "
                "или переменные окружения SABY_CLIENT_ID / SABY_SECRET / SABY_SECRET_KEY."
            ),
        }
    try:
        saby_import.get_saby_token(use_mock=False)
    except Exception as exc:  # SabyError и сетевые ошибки — текстом в интерфейс
        return {"ok": False, "message": f"Saby не отвечает: {exc}"}
    return {"ok": True, "message": "Соединение с Saby установлено, токен получен."}
