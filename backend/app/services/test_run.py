"""Фоновый тестовый прогон: повторная обработка тестовых сделок.

Запуск идёт в отдельном потоке процесса backend, поэтому запрос из браузера
возвращается сразу, а страница администратора опрашивает статус. Одновременно
может выполняться только один прогон.
"""

from __future__ import annotations

import copy
import logging
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, func, select

from ..models import Document
from . import field_extractor, reprocess

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    """Текущее время в UTC в виде строки для API."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TestRunDeal:
    """Состояние обработки одной сделки в прогоне."""

    id: int
    title: str
    document_count: int = 0
    state: str = "pending"  # pending | running | done | error
    documents: Optional[int] = None
    documents_failed: int = 0
    type_changes: int = 0
    restored_manual: int = 0
    extracted_fields: int = 0
    rolled_back: bool = False
    before: dict[str, int] = field(default_factory=dict)
    after: dict[str, int] = field(default_factory=dict)
    error: Optional[str] = None


@dataclass
class TestRunJob:
    """Текущее состояние фонового прогона."""

    status: str = "idle"  # idle | running | done | error
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    total_deals: int = 0
    processed_deals: int = 0
    current_deal_id: Optional[int] = None
    current_deal_title: str = ""
    current_message: str = ""
    current_stage: str = ""  # ocr | fields
    current_document: Optional[str] = None
    current_document_index: Optional[int] = None
    current_document_total: Optional[int] = None
    deals: list[TestRunDeal] = field(default_factory=list)
    error: Optional[str] = None


def list_targets(session: Session) -> list[dict[str, Any]]:
    """Сделки тестовых прогонов с числом документов в каждой."""
    deals = reprocess.find_test_deals(session)
    if not deals:
        return []
    ids = [deal.id for deal in deals]
    rows = session.exec(
        select(Document.deal_id, func.count(Document.id))
        .where(Document.deal_id.in_(ids))
        .group_by(Document.deal_id)
    ).all()
    counts = {deal_id: count for deal_id, count in rows}
    return [
        {
            "id": deal.id,
            "title": deal.title,
            "document_count": counts.get(deal.id, 0),
        }
        for deal in deals
    ]


def deepseek_status() -> dict[str, Any]:
    """Доступность модели извлечения полей для предупреждения в интерфейсе."""
    return {
        "configured": field_extractor.deepseek_configured(),
        "retry_in": field_extractor.deepseek_retry_in(),
        "ollama_enabled": field_extractor.OLLAMA_ENABLED,
    }


class TestRunManager:
    """Хранит состояние прогона и запускает его в фоновом потоке."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._job = TestRunJob()
        self._thread: Optional[threading.Thread] = None

    def snapshot(self) -> dict[str, Any]:
        """Снимок состояния для GET-запроса."""
        with self._lock:
            job = copy.deepcopy(asdict(self._job))
        return {"job": job, "deepseek": deepseek_status()}

    def start(self, targets: list[dict[str, Any]]) -> dict[str, Any]:
        """Запустить прогон. Повторный запуск во время работы запрещён."""
        with self._lock:
            if self._job.status == "running":
                raise RuntimeError("Тестовый прогон уже выполняется")
            deals = [
                TestRunDeal(
                    id=target["id"],
                    title=target["title"],
                    document_count=target.get("document_count", 0),
                )
                for target in targets
            ]
            self._job = TestRunJob(
                status="running",
                started_at=_now_iso(),
                total_deals=len(deals),
                deals=deals,
                current_message="Подготовка документов…",
            )
            thread = threading.Thread(
                target=self._run,
                name="test-run",
                daemon=True,
            )
            self._thread = thread
        thread.start()
        return self.snapshot()

    def _update(self, **changes: Any) -> None:
        """Обновить состояние задания под блокировкой."""
        with self._lock:
            for key, value in changes.items():
                setattr(self._job, key, value)

    def _update_deal(self, deal_id: int, **changes: Any) -> None:
        """Обновить состояние одной сделки в списке."""
        with self._lock:
            for deal in self._job.deals:
                if deal.id == deal_id:
                    for key, value in changes.items():
                        setattr(deal, key, value)
                    break

    def _progress(self, deal_id: int):
        """Создать callback, который пишет прогресс текущего документа."""

        def callback(event: reprocess.ProgressEvent) -> None:
            self._update(
                current_deal_id=deal_id,
                current_message=event.message,
                current_stage=event.stage,
                current_document=event.document,
                current_document_index=event.index,
                current_document_total=event.total,
            )

        return callback

    def _run(self, targets: list[dict[str, Any]]) -> None:
        """Поочерёдно переобработать все целевые сделки."""
        try:
            for target in targets:
                deal_id = target["id"]
                self._update(
                    current_deal_id=deal_id,
                    current_deal_title=target["title"],
                    current_message="Подготовка документов…",
                    current_stage="",
                    current_document=None,
                    current_document_index=None,
                    current_document_total=None,
                )
                self._update_deal(deal_id, state="running")
                try:
                    result = reprocess.reprocess_deal(
                        deal_id, progress=self._progress(deal_id)
                    )
                except Exception as exc:  # noqa: BLE001 — одна сделка не рвёт прогон
                    logger.exception("Ошибка прогона сделки %s", deal_id)
                    self._update_deal(
                        deal_id,
                        state="error",
                        error=str(exc),
                    )
                    with self._lock:
                        self._job.processed_deals += 1
                    continue

                self._update_deal(
                    deal_id,
                    state="done",
                    documents=result.get("documents"),
                    documents_failed=result.get("documents_failed", 0),
                    type_changes=result.get("type_changes", 0),
                    restored_manual=result.get("restored_manual", 0),
                    extracted_fields=result.get("extracted_fields", 0),
                    rolled_back=bool(result.get("rolled_back")),
                    before=result.get("before", {}),
                    after=result.get("after", {}),
                    error=None,
                )
                with self._lock:
                    self._job.processed_deals += 1

            errors = sum(1 for deal in self._job.deals if deal.state == "error")
            message = "Прогон завершён"
            if errors:
                message = f"Прогон завершён, сделок с ошибкой: {errors}"
            self._update(
                status="done",
                finished_at=_now_iso(),
                current_message=message,
                current_deal_id=None,
                current_deal_title="",
                current_stage="",
                current_document=None,
            )
        except Exception as exc:  # noqa: BLE001 — задание не должно зависать
            logger.exception("Тестовый прогон остановлен")
            self._update(
                status="error",
                finished_at=_now_iso(),
                error=str(exc),
                current_message=f"Прогон остановлен: {exc}",
            )


manager = TestRunManager()
