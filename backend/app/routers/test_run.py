"""Роутер админского тестового прогона тестовых сделок."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session

from ..auth import require_admin
from ..database import get_session
from ..models import User
from ..schemas import TestRunRead
from ..services import test_run

router = APIRouter(prefix="/api/admin/test-run", tags=["admin"])


def _build_response(session: Session) -> dict:
    """Собрать ответ: состояние задания, список сделок и статус DeepSeek."""
    targets = test_run.list_targets(session)
    snapshot = test_run.manager.snapshot()
    job = snapshot["job"]

    if job["deals"]:
        # В состояниях прогона уже есть результаты по каждой сделке.
        counts = {item["id"]: item["document_count"] for item in targets}
        for deal in job["deals"]:
            deal["document_count"] = counts.get(deal["id"], deal["document_count"])
        targets = job["deals"]
    else:
        targets = [{**item, "state": "pending"} for item in targets]

    return {
        "job": job,
        "targets": targets,
        "deepseek": snapshot["deepseek"],
    }


@router.get("", response_model=TestRunRead)
def get_test_run(
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    """Текущий статус прогона и список тестовых сделок."""
    return _build_response(session)


@router.post("", response_model=TestRunRead)
def start_test_run(
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    """Запустить полный прогон тестовых сделок в фоне."""
    targets = test_run.list_targets(session)
    if not targets:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Тестовые сделки не найдены",
        )

    model = test_run.deepseek_status()
    if not model["configured"] and not model["ollama_enabled"]:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Не задан DEEPSEEK_API_KEY: извлечение полей недоступно",
        )

    try:
        test_run.manager.start(targets)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return _build_response(session)
